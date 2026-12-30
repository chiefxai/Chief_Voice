"""Provider-neutral STT/TTS adapter contracts and runtime registry.

New speech providers implement one stage adapter and register it here. Runtime
code consumes normalized transcripts and 24 kHz mono PCM, never provider HTTP
payloads or provider-specific response shapes.
"""

from __future__ import annotations

import base64
import io
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import wave
from collections.abc import Awaitable, Callable
from functools import lru_cache
from threading import Lock
from typing import Protocol, cast

import google.auth
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.id_token import fetch_id_token_credentials
from google.oauth2 import service_account

from .contracts import ProtocolError
from .provider_http import post_json
from .tts_preview import synthesize_voice_preview


class STTAdapter(Protocol):
    provider_id: str

    def transcribe(self, *, pcm: bytes, model: str, service_url: str,
                   credentials: dict[str, str], language: str = "en-US") -> str: ...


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
        status, payload = post_json(endpoint, body, headers, timeout=timeout, max_bytes=8_000_000)
        if not 200 <= status < 300:
            raise ProtocolError(f"speech_service_http_{status}")
        if len(payload) > 8_000_000:
            raise ProtocolError("speech_provider_response_too_large")
        return payload if response_is_audio else json.loads(payload)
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
                   credentials: dict[str, str], language: str = "en-US") -> str:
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


class SarvamSTTAdapter:
    provider_id = "sarvam"

    def transcribe(self, *, pcm: bytes, model: str, service_url: str,
                   credentials: dict[str, str], language: str = "en-IN") -> str:
        api_key = credentials.get("api_key", "").strip()
        if not api_key:
            raise ProtocolError("stt_provider_credentials_unavailable")
        audio_file = io.BytesIO()
        with wave.open(audio_file, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24_000)
            wav.writeframes(pcm)
        boundary = "chiefvoice-" + os.urandom(12).hex()
        parts = []
        for field, value in (("model", model), ("mode", "transcribe"), ("language_code", language)):
            parts.append((f"--{boundary}\r\n"
                          f'Content-Disposition: form-data; name="{field}"\r\n\r\n'
                          f"{value}\r\n").encode("utf-8"))
        parts.extend((
            (f"--{boundary}\r\n"
             'Content-Disposition: form-data; name="file"; filename="playground.wav"\r\n'
             "Content-Type: audio/wav\r\n\r\n").encode("utf-8"),
            audio_file.getvalue(),
            f"\r\n--{boundary}--\r\n".encode("ascii"),
        ))
        request = Request(
            "https://api.sarvam.ai/speech-to-text", data=b"".join(parts),
            headers={"api-subscription-key": api_key,
                     "Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=35) as response:
                payload = json.loads(response.read(2_000_001))
        except HTTPError as exc:
            status = 429 if exc.code == 429 else 503 if exc.code in {401, 403} else 502
            raise ProtocolError(f"stt_provider_http_{status}") from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise ProtocolError("stt_provider_request_failed") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("transcript"), str):
            raise ProtocolError("stt_provider_invalid_response")
        return payload["transcript"].strip()


def _google_access_token(credentials: dict[str, str]) -> tuple[str, str]:
    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
    raw = credentials.get("service_account_json", "").strip()
    if raw:
        info = json.loads(raw)
        credential = service_account.Credentials.from_service_account_info(info, scopes=scopes)
        project = info.get("project_id", "")
    else:
        credential, project = google.auth.default(scopes=scopes)
    project = project or os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCLOUD_PROJECT") or ""
    with _speech_identity_lock:
        if not credential.valid:
            credential.refresh(GoogleAuthRequest())
    return credential.token, project


class GoogleCloudSTTAdapter:
    provider_id = "gcp"

    def transcribe(self, *, pcm: bytes, model: str, service_url: str,
                   credentials: dict[str, str], language: str = "en-US",
                   region: str | None = None) -> str:
        try:
            token, project = _google_access_token(credentials)
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            audio = base64.b64encode(pcm).decode("ascii")
            if model == "chirp_3":
                if not project:
                    raise ValueError("Google Cloud project is unavailable")
                location = region or "asia-south1"
                host = "speech.googleapis.com" if location == "global" else f"{location}-speech.googleapis.com"
                endpoint = (f"https://{host}/v2/projects/{project}/locations/{location}/recognizers/_:recognize")
                body = {
                    "config": {"explicitDecodingConfig": {
                                   "encoding": "LINEAR16", "sampleRateHertz": 24000,
                                   "audioChannelCount": 1,
                               }, "languageCodes": [language],
                               "model": "chirp_3", "features": {"enableAutomaticPunctuation": True}},
                    "content": audio,
                }
            else:
                location = region or "global"
                host = "speech.googleapis.com" if location == "global" else f"{location}-speech.googleapis.com"
                endpoint = f"https://{host}/v1/speech:recognize"
                body = {
                    "config": {"encoding": "LINEAR16", "sampleRateHertz": 24000,
                               "languageCode": language, "model": model,
                               "enableAutomaticPunctuation": True},
                    "audio": {"content": audio},
                }
            status, payload = post_json(endpoint, body, headers, timeout=35, max_bytes=2_000_000)
            if not 200 <= status < 300:
                raise ProtocolError(f"stt_provider_http_{status}")
            result = json.loads(payload)
            transcripts = []
            for item in result.get("results", []):
                alternatives = item.get("alternatives", []) if isinstance(item, dict) else []
                if alternatives and isinstance(alternatives[0], dict):
                    transcripts.append(alternatives[0].get("transcript", ""))
            return " ".join(value for value in transcripts if isinstance(value, str)).strip()
        except ProtocolError:
            raise
        except Exception as exc:
            raise ProtocolError("stt_provider_request_failed") from exc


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
STAGE_ADAPTERS.register("stt", SarvamSTTAdapter())
STAGE_ADAPTERS.register("stt", PrivateSherpaSTTAdapter())
STAGE_ADAPTERS.register("stt", GoogleCloudSTTAdapter())
STAGE_ADAPTERS.register("tts", PrivateChiefVoiceTTSAdapter())
STAGE_ADAPTERS.register("tts", CatalogTTSAdapter("sarvam"))
STAGE_ADAPTERS.register("tts", CatalogTTSAdapter("gcp"))


def stt_adapter(provider_id: str) -> STTAdapter:
    return STAGE_ADAPTERS.get_stt(provider_id)


def tts_adapter(provider_id: str) -> TTSAdapter:
    return STAGE_ADAPTERS.get_tts(provider_id)


def has_stage_adapter(stage: str, provider_id: str) -> bool:
    return STAGE_ADAPTERS.supports(stage, provider_id)
