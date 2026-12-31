"""Private, CPU-only IndicConformer STT endpoint for Cloud Run."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
import sherpa_onnx


MODEL_FILES = {
    "indicconformer-ta-ctc-int8": ("ta", "Tamil"),
    "parakeet-tdt-ctc-110m-en-int8": ("en", "English"),
}
MODEL_ROOT = Path("/models")
MAX_AUDIO_SECONDS = 15
THREADS = 2
_PROCESS_ID = uuid4().hex
_PROCESS_STARTED_AT = datetime.now(timezone.utc)
_PROCESS_STARTED_MONOTONIC = time.monotonic()


def _log_event(event: str, **fields: object) -> None:
    record = {
        "schema_version": 1,
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "service_name": os.getenv("K_SERVICE", "chiefvoice-sherpa-stt"),
        "revision_name": os.getenv("K_REVISION"),
        "instance_id": _PROCESS_ID,
        "process_started_at": _PROCESS_STARTED_AT.isoformat(timespec="milliseconds"),
        "process_uptime_ms": max(0, round((time.monotonic() - _PROCESS_STARTED_MONOTONIC) * 1000)),
        **fields,
    }
    print(json.dumps(record, separators=(",", ":")), flush=True)


class TranscriptionRequest(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    sample_rate: int = Field(ge=8_000, le=48_000)
    encoding: str = Field(default="pcm_s16le", max_length=32)
    audio_base64: str = Field(min_length=4, max_length=2_000_000)


def _load_recognizer(folder: str):
    model_dir = MODEL_ROOT / folder
    model_path = model_dir / "model.int8.onnx"
    tokens_path = model_dir / "tokens.txt"
    if not model_path.is_file() or not tokens_path.is_file():
        raise RuntimeError(f"Sherpa model files are missing for {folder}")
    return sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
        model=str(model_path),
        tokens=str(tokens_path),
        num_threads=THREADS,
        decoding_method="greedy_search",
        provider="cpu",
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    started = time.monotonic()
    _log_event("instance_startup_started")
    app.state.recognizers = {model_id: _load_recognizer(folder)
                             for model_id, (folder, _) in MODEL_FILES.items()}
    app.state.decode_locks = {model_id: asyncio.Lock() for model_id in MODEL_FILES}
    _log_event("instance_ready", startup_duration_ms=round((time.monotonic() - started) * 1000),
               model_count=len(app.state.recognizers))
    yield
    shutdown_started = time.monotonic()
    _log_event("instance_shutdown_started")
    app.state.recognizers.clear()
    app.state.decode_locks.clear()
    _log_event("instance_shutdown_completed",
               shutdown_duration_ms=round((time.monotonic() - shutdown_started) * 1000))


app = FastAPI(title="ChiefVoice Sherpa STT", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def log_http_request(request: Request, call_next):
    started = time.monotonic()
    supplied_id = request.headers.get("x-voice-request-id", "")
    request_id = supplied_id if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", supplied_id) else uuid4().hex
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        if request.url.path != "/api/health":
            route = request.scope.get("route")
            route_path = getattr(route, "path", "unmatched")
            _log_event(
                "http_request_completed", request_id=request_id, method=request.method,
                route=route_path, status_code=status_code,
                duration_ms=max(0, round((time.monotonic() - started) * 1000)),
            )


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "models": sorted(getattr(app.state, "recognizers", {}))}


@app.get("/api/models")
def models() -> dict:
    return {"models": [{"id": model_id, "language": label, "sample_rate": 16_000}
                        for model_id, (_, label) in MODEL_FILES.items()]}


def _decode(recognizer, pcm: bytes, sample_rate: int) -> str:
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    stream = recognizer.create_stream()
    # Sherpa ONNX resamples non-16 kHz inputs inside OfflineStream.accept_waveform.
    stream.accept_waveform(sample_rate, samples)
    recognizer.decode_stream(stream)
    return str(stream.result.text).strip()


@app.post("/api/transcribe")
async def transcribe(
    body: TranscriptionRequest,
    request_id: str | None = Header(default=None, alias="X-Voice-Request-ID"),
) -> dict:
    if body.model not in MODEL_FILES:
        raise HTTPException(422, "Choose a registered Tamil or English Sherpa model.")
    if body.encoding != "pcm_s16le":
        raise HTTPException(422, "Audio must use mono pcm_s16le encoding.")
    try:
        pcm = base64.b64decode(body.audio_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, "Audio payload is not valid base64.") from exc
    if not pcm or len(pcm) % 2:
        raise HTTPException(422, "Audio payload must contain complete PCM16 samples.")
    if len(pcm) > body.sample_rate * 2 * MAX_AUDIO_SECONDS:
        raise HTTPException(413, "Audio utterances are limited to 15 seconds.")
    recognizer = app.state.recognizers[body.model]
    lock = app.state.decode_locks[body.model]
    try:
        async with asyncio.timeout(45):
            async with lock:
                text = await asyncio.to_thread(_decode, recognizer, pcm, body.sample_rate)
    except TimeoutError as exc:
        _log_event("stt_transcription_failed", request_id=request_id, model=body.model,
                   status="timeout", error_type="TimeoutError")
        raise HTTPException(504, "Speech recognition timed out.") from exc
    except Exception as exc:
        _log_event("stt_transcription_failed", request_id=request_id, model=body.model,
                   status="error", error_type=type(exc).__name__)
        raise
    _log_event(
        "stt_transcription_completed", request_id=request_id,
        model=body.model, status="ok",
        audio_duration_ms=round(len(pcm) / (body.sample_rate * 2) * 1000),
    )
    return {"text": text, "model": body.model}
