"""Provider-neutral synthesis for authenticated text-to-speech previews."""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import google.auth
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import service_account
from google.oauth2.id_token import fetch_id_token


@dataclass(frozen=True, slots=True)
class PreviewAudio:
    content: bytes
    media_type: str


class VoicePreviewError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


_ENGLISH_SAMPLE = "Hello! I’m ready to help. How can I assist you today?"
_TAMIL_SAMPLE = "வணக்கம்! இன்று நான் உங்களுக்கு எப்படி உதவலாம்?"
_MIXED_SAMPLE = "Hello! I’m ready to help. வணக்கம்! இன்று நான் உங்களுக்கு எப்படி உதவலாம்?"
_LANGUAGE_CODES = {
    "english": "en-IN", "en": "en-IN", "tamil": "ta-IN", "ta": "ta-IN",
    "hindi": "hi-IN", "hi": "hi-IN", "bengali": "bn-IN", "bn": "bn-IN",
    "telugu": "te-IN", "te": "te-IN", "kannada": "kn-IN", "kn": "kn-IN",
    "malayalam": "ml-IN", "ml": "ml-IN", "marathi": "mr-IN", "mr": "mr-IN",
    "gujarati": "gu-IN", "gu": "gu-IN", "punjabi": "pa-IN", "pa": "pa-IN",
    "odia": "od-IN", "oriya": "od-IN", "od": "od-IN", "assamese": "as-IN", "as": "as-IN",
}
_GCP_CHIRP3_REGIONS = {"global", "us", "eu", "asia-southeast1"}


def normalize_preview_language(language: str) -> str:
    normalized = language.strip().lower()
    if normalized in _LANGUAGE_CODES:
        return _LANGUAGE_CODES[normalized]
    if re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}", language.strip()):
        return language.strip()
    raise VoicePreviewError(422, "Choose a language supported by the selected voice.")


def sample_tts_text(provider: str, model: str, languages: list[str]) -> tuple[str, str]:
    normalized = [item.strip().lower() for item in languages if isinstance(item, str) and item.strip()]
    has_tamil = any(item in {"tamil", "ta", "ta-in"} for item in normalized)
    has_english = any(item in {"english", "en", "en-in", "en-us"} for item in normalized) or not normalized
    if provider == "gcp":
        match = re.match(r"^([a-z]{2,3}-[A-Z]{2})-", model)
        locale = match.group(1) if match else "en-US"
        return (_TAMIL_SAMPLE if locale.lower().startswith("ta-") else _ENGLISH_SAMPLE), locale
    if has_tamil and has_english:
        return _MIXED_SAMPLE, "ta-IN"
    language = normalized[0] if normalized else "english"
    language_code = normalize_preview_language(language)
    return (_TAMIL_SAMPLE if language_code.startswith("ta-") else _ENGLISH_SAMPLE), language_code


def _request_json(url: str, body: dict, headers: dict[str, str], timeout: float = 35) -> dict:
    request_headers = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    request = Request(url, data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
                      headers=request_headers, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise VoicePreviewError(502, "The voice provider returned an oversized preview.")
            payload = json.loads(raw)
    except VoicePreviewError:
        raise
    except HTTPError as exc:
        status = 429 if exc.code == 429 else 503 if exc.code in {401, 403} else 422 if exc.code == 400 else 502
        message = "The voice provider rate limit was reached." if exc.code == 429 else (
            "Voice provider credentials or access are not configured." if exc.code in {401, 403}
            else "The selected voice or language is not supported by this model." if exc.code == 400
            else "The voice provider could not synthesize this preview."
        )
        raise VoicePreviewError(status, message) from exc
    except (TimeoutError, URLError, OSError, json.JSONDecodeError) as exc:
        raise VoicePreviewError(502, "The voice provider could not synthesize this preview.") from exc
    if not isinstance(payload, dict):
        raise VoicePreviewError(502, "The voice provider returned an invalid preview.")
    return payload


def _decode_audio(value: object, media_type: str) -> PreviewAudio:
    if not isinstance(value, str) or not value:
        raise VoicePreviewError(502, "The voice provider returned no preview audio.")
    try:
        audio = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise VoicePreviewError(502, "The voice provider returned invalid preview audio.") from exc
    if not audio or len(audio) > 8_000_000:
        raise VoicePreviewError(502, "The voice provider returned an invalid preview size.")
    return PreviewAudio(audio, media_type)


def _chiefvoice_preview(model: str, voice: str, text: str, language_code: str,
                        service_url: str) -> PreviewAudio:
    base = service_url.strip().rstrip("/")
    if not base.startswith("https://"):
        raise VoicePreviewError(503, "The self-hosted speech service is not configured.")
    try:
        token = fetch_id_token(GoogleAuthRequest(), base)
    except Exception as exc:
        raise VoicePreviewError(503, "The self-hosted speech service is not available to this backend.") from exc
    request = Request(base + "/api/tts", data=json.dumps({
        "model": model, "text": text[:1000], "language": language_code.split("-", 1)[0],
        "voice": voice, "speed": 1.0,
    }, ensure_ascii=False, separators=(",", ":")).encode(), headers={
        "Content-Type": "application/json", "Accept": "audio/wav", "Authorization": f"Bearer {token}",
    }, method="POST")
    try:
        with urlopen(request, timeout=45) as response:
            audio = response.read(8_000_001)
    except HTTPError as exc:
        raise VoicePreviewError(502, "The self-hosted speech service could not synthesize this preview.") from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise VoicePreviewError(502, "The self-hosted speech service could not synthesize this preview.") from exc
    if not audio or len(audio) > 8_000_000:
        raise VoicePreviewError(502, "The self-hosted speech service returned invalid preview audio.")
    return PreviewAudio(audio, "audio/wav")


def _sarvam_preview(model: str, voice: str, text: str, language_code: str,
                    credentials: dict[str, str]) -> PreviewAudio:
    api_key = credentials.get("api_key", "").strip()
    if not api_key:
        raise VoicePreviewError(503, "Sarvam TTS credentials are not configured by a platform admin.")
    payload = _request_json("https://api.sarvam.ai/text-to-speech", {
        "text": text, "language_code": language_code, "model": model, "speaker": voice,
        "speech_sample_rate": 24000, "output_audio_codec": "wav",
    }, {"api-subscription-key": api_key}, timeout=45)
    audios = payload.get("audios")
    first = audios[0] if isinstance(audios, list) and audios else None
    return _decode_audio(first, "audio/wav")


def _gcp_preview(model: str, voice: str, text: str, language_code: str,
                 credentials: dict[str, str], region: str = "global") -> PreviewAudio:
    if "-Chirp3-HD-" in model and region not in _GCP_CHIRP3_REGIONS:
        raise VoicePreviewError(
            422,
            "Google Chirp 3 HD is available only in Global, United States, Europe, and Singapore. "
            "Choose one of those regions for this model.",
        )
    secret = credentials.get("service_account_json", "").strip()
    try:
        scopes = ["https://www.googleapis.com/auth/cloud-platform"]
        if secret:
            info = json.loads(secret)
            if not isinstance(info, dict):
                raise ValueError("invalid service account")
            credential = service_account.Credentials.from_service_account_info(info, scopes=scopes)
            project_id = info.get("project_id")
        else:
            credential, project_id = google.auth.default(scopes=scopes)
        credential.refresh(GoogleAuthRequest())
    except Exception as exc:
        raise VoicePreviewError(503, "Google Cloud TTS identity is unavailable.") from exc
    headers = {"Authorization": f"Bearer {credential.token}"}
    if isinstance(project_id, str) and project_id:
        headers["x-goog-user-project"] = project_id
    host = "texttospeech.googleapis.com" if region == "global" else f"{region}-texttospeech.googleapis.com"
    voice_name = voice
    if "-Chirp3-HD-" in model and voice.startswith("en-US-Chirp3-HD-") and language_code != "en-US":
        # Chirp 3 publishes a locale-specific API voice name for each supported
        # language. Keep the platform's selected persona stable and request the
        # matching localized name when the agent chooses another locale.
        voice_name = f"{language_code}-{voice.removeprefix('en-US-')}"
    payload = _request_json(f"https://{host}/v1/text:synthesize", {
        "input": {"text": text},
        "voice": {"languageCode": language_code, "name": voice_name},
        "audioConfig": {"audioEncoding": "LINEAR16", "speakingRate": 1.0},
    }, headers, timeout=45)
    return _decode_audio(payload.get("audioContent"), "audio/wav")


def synthesize_voice_preview(provider: str, model: str, voice: str, text: str, language_code: str,
                             service_url: str, credentials: dict[str, str] | None = None,
                             region: str = "global") -> PreviewAudio:
    """Synthesize a short text sample with a selected provider, model, voice, and language."""
    if not text.strip() or len(text) > 2500 or any(ord(char) < 32 and char not in "\n\r\t" for char in text):
        raise VoicePreviewError(422, "Enter preview text up to 2,500 characters.")
    if provider == "chiefvoice":
        return _chiefvoice_preview(model, voice, text, language_code, service_url)
    if provider == "sarvam":
        return _sarvam_preview(model, voice, text, language_code, credentials or {})
    if provider == "gcp":
        return _gcp_preview(model, voice, text, language_code, credentials or {}, region)
    raise VoicePreviewError(422, "This text-to-speech provider does not support voice previews.")
