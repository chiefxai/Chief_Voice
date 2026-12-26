"""Provider-neutral STT/TTS adapter contracts and runtime registry.

New speech providers implement one stage adapter and register it here. Runtime
code consumes normalized transcripts and 24 kHz mono PCM, never provider HTTP
payloads or provider-specific response shapes.
"""

from __future__ import annotations

import base64
import io
import json
import wave
from collections.abc import Awaitable, Callable
from functools import lru_cache
from threading import Lock
from typing import Protocol, cast
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.id_token import fetch_id_token_credentials

from .contracts import ProtocolError
from .tts_preview import synthesize_voice_preview


class STTAdapter(Protocol):
    provider_id: str

    def transcribe(self, *, pcm: bytes, model: str, service_url: str,
                   credentials: dict[str, str]) -> str: ...


class TTSAdapter(Protocol):
    provider_id: str

    def synthesize(self, *, text: str, model: str, voice: str, language: str,
                   service_url: str, credentials: dict[str, str]) -> bytes: ...


async def synthesize_with_text_recovery(
    text: str,
    recovery_text: str | None,
    synthesize: Callable[[str], Awaitable[bytes]],
    *,
    on_recovery: Callable[[], None] | None = None,
) -> tuple[bytes, str, bool]:
    """Retry rejected TTS input with a short phrase in a supported language.

    Provider adapters expose HTTP 422 as a ProtocolError ending in ``http_422``.
    This shared retry keeps provider input validation failures from terminating a
    live call, including when a future TTS provider is added to the registry.
    """
    try:
        return await synthesize(text), text, False
    except ProtocolError as exc:
        if not str(exc).endswith("http_422") or not recovery_text or recovery_text == text:
            raise
        if on_recovery:
            on_recovery()
        return await synthesize(recovery_text), recovery_text, True


def _service_endpoint(service_url: str, path: str) -> str:
    base = service_url.strip().rstrip("/")
    if not base.startswith("https://"):
        raise ProtocolError("speech_service_url_unavailable")
    return base + path


_speech_identity_lock = Lock()


@lru_cache(maxsize=16)
def _speech_identity(audience: str):
    return fetch_id_token_credentials(audience)


def _authorized_post(service_url: str, path: str, body: dict, *, timeout: float = 45,
                     response_is_audio: bool = False) -> bytes | dict:
    try:
        endpoint = _service_endpoint(service_url, path)
        headers = {"Content-Type": "application/json"}
        # Each service has its own audience. The library reuses fresh tokens
        # and refreshes them before expiry.
        with _speech_identity_lock:
            _speech_identity(service_url).before_request(GoogleAuthRequest(), "POST", endpoint, headers)
        request = Request(
            endpoint,
            data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
            headers=headers,
            method="POST",
        )
        with urlopen(request, timeout=timeout) as response:
            payload = response.read(8_000_001)
        if len(payload) > 8_000_000:
            raise ProtocolError("speech_provider_response_too_large")
        return payload if response_is_audio else json.loads(payload)
    except HTTPError as exc:
        raise ProtocolError(f"speech_service_http_{exc.code}") from exc
    except ProtocolError:
        raise
    except Exception as exc:
        raise ProtocolError("speech_service_request_failed") from exc


def wav_to_pcm24k(audio: bytes) -> bytes:
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != 24_000:
                raise ProtocolError("tts_audio_format_unsupported")
            pcm = wav.readframes(wav.getnframes())
    except ProtocolError:
        raise
    except (wave.Error, EOFError) as exc:
        raise ProtocolError("tts_audio_format_unsupported") from exc
    if not pcm or len(pcm) % 2:
        raise ProtocolError("tts_audio_format_unsupported")
    return pcm


class PrivateSherpaSTTAdapter:
    provider_id = "sherpa"

    def transcribe(self, *, pcm: bytes, model: str, service_url: str,
                   credentials: dict[str, str]) -> str:
        payload = _authorized_post(service_url, "/api/transcribe", {
            "model": model,
            "sample_rate": 24_000,
            "encoding": "pcm_s16le",
            "audio_base64": base64.b64encode(pcm).decode("ascii"),
        })
        if not isinstance(payload, dict):
            raise ProtocolError("stt_provider_invalid_response")
        text = payload.get("text")
        return text.strip() if isinstance(text, str) else ""


class PrivateChiefVoiceTTSAdapter:
    provider_id = "chiefvoice"

    def synthesize(self, *, text: str, model: str, voice: str, language: str,
                   service_url: str, credentials: dict[str, str]) -> bytes:
        audio = _authorized_post(service_url, "/api/tts", {
            "model": model,
            "text": text,
            "language": language.split("-", 1)[0],
            "voice": voice,
            "speed": 1.0,
        }, timeout=60, response_is_audio=True)
        if not isinstance(audio, bytes):
            raise ProtocolError("tts_provider_invalid_response")
        return wav_to_pcm24k(audio)


class CatalogTTSAdapter:
    """Adapter for providers already implemented by the voice preview client."""

    def __init__(self, provider_id: str) -> None:
        self.provider_id = provider_id

    def synthesize(self, *, text: str, model: str, voice: str, language: str,
                   service_url: str, credentials: dict[str, str]) -> bytes:
        try:
            audio = synthesize_voice_preview(
                self.provider_id, model, voice, text, language, service_url, credentials,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
            code = f"tts_provider_http_{status}" if isinstance(status, int) else "tts_provider_request_failed"
            raise ProtocolError(code) from exc
        return wav_to_pcm24k(audio.content)


class StageAdapterRegistry:
    """Runtime adapters keyed by (stage, provider ID), registered once at startup."""

    def __init__(self) -> None:
        self._adapters: dict[tuple[str, str], STTAdapter | TTSAdapter] = {}

    def register(self, stage: str, adapter: STTAdapter | TTSAdapter) -> None:
        provider_id = getattr(adapter, "provider_id", None)
        if stage not in {"stt", "tts"} or not isinstance(provider_id, str) or not provider_id.strip():
            raise ValueError("Speech adapters need an STT or TTS stage and a provider ID")
        operation = "transcribe" if stage == "stt" else "synthesize"
        if not callable(getattr(adapter, operation, None)):
            raise ValueError(f"The {stage.upper()} adapter must implement {operation}()")
        key = (stage, provider_id.strip().lower())
        if key in self._adapters:
            raise ValueError(f"A {stage.upper()} adapter is already registered for {provider_id}")
        self._adapters[key] = adapter

    def get(self, stage: str, provider_id: str) -> STTAdapter | TTSAdapter:
        adapter = self._adapters.get((stage, provider_id.strip().lower()))
        if adapter is None:
            raise ProtocolError(f"runtime_{stage}_adapter_unavailable")
        return adapter

    def get_stt(self, provider_id: str) -> STTAdapter:
        return cast(STTAdapter, self.get("stt", provider_id))

    def get_tts(self, provider_id: str) -> TTSAdapter:
        return cast(TTSAdapter, self.get("tts", provider_id))

    def supports(self, stage: str, provider_id: str) -> bool:
        return (stage, provider_id.strip().lower()) in self._adapters


STAGE_ADAPTERS = StageAdapterRegistry()
STAGE_ADAPTERS.register("stt", PrivateSherpaSTTAdapter())
STAGE_ADAPTERS.register("tts", PrivateChiefVoiceTTSAdapter())
STAGE_ADAPTERS.register("tts", CatalogTTSAdapter("sarvam"))
STAGE_ADAPTERS.register("tts", CatalogTTSAdapter("gcp"))


def stt_adapter(provider_id: str) -> STTAdapter:
    return STAGE_ADAPTERS.get_stt(provider_id)


def tts_adapter(provider_id: str) -> TTSAdapter:
    return STAGE_ADAPTERS.get_tts(provider_id)


def has_stage_adapter(stage: str, provider_id: str) -> bool:
    return STAGE_ADAPTERS.supports(stage, provider_id)
