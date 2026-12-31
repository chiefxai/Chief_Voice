"""CPU friendly voice runtime that composes platform STT, chat, and TTS stages."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import os
import re
import struct
import time
import uuid
from collections.abc import Callable
from threading import Lock
from urllib.parse import quote

import google.auth
import numpy as np
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import service_account

from .contracts import (
    BYTES_PER_MS,
    AgentAudio, AgentDone, AgentStarted, CallerStarted, EndCallRequested, ProtocolError, TranscriptFinal,
)
from .provider_http import post_json
from .speech_adapters import stt_adapter, synthesize_with_text_recovery, tts_adapter
from .stage_providers import (
    agent_model_languages, language_codes, language_label, select_tts_language,
    render_mixed_tamil_for_tts, stage_model_languages, tts_recovery_text,
    unsupported_agent_languages, unsupported_text_scripts,
)


_TURN_SILENCE_MS = 640
_SHORT_TURN_SILENCE_MS = 520
_FAST_SHORT_TURN_SILENCE_MS = 380
_SHORT_TURN_SPEECH_MS = 1_200
_STT_TAIL_MS = 160
_EARLY_STT_MS = _STT_TAIL_MS
_MAX_EARLY_STT_ATTEMPTS = 2
_LAST_STT_PREVIEW_MS = 320
_NO_INPUT_TIMEOUT_MS = 5_000
_NO_INPUT_TIMEOUT_SECONDS = _NO_INPUT_TIMEOUT_MS / 1_000
_NO_INPUT_MAX_REMINDERS = 3
_PRE_ROLL_FRAMES = 10
_MAX_UTTERANCE_FRAMES = 750
_AUDIO_FRAME_BYTES = 960
_TTS_FRAME_BYTES = 960
_MANAGED_STARTUP_RETRY_DELAYS = (0.25, 0.5)
_MAX_HISTORY_MESSAGES = 10
_VAD_RMS_THRESHOLD = 420
# Require 100 ms of sustained energy before treating input as speech. The
# pre-roll still preserves the first syllable while filtering brief transients.
_VAD_ONSET_CONFIRMATION_FRAMES = 5
_TTS_TARGET_RMS = 2600
_TTS_MAX_GAIN = 2.0
_TTS_PEAK_LIMIT = 30000
_AUDIO_AVAILABLE = object()

_OPENING_GREETINGS = {
    "en": "Hello, how can I help you today?",
    "ta": "வணக்கம். நான் உங்களுக்கு எப்படி உதவலாம்?",
    "hi": "नमस्ते, मैं आपकी कैसे मदद कर सकता हूँ?",
    "te": "నమస్కారం, నేను మీకు ఎలా సహాయం చేయగలను?",
    "kn": "ನಮಸ್ಕಾರ, ನಾನು ನಿಮಗೆ ಹೇಗೆ ಸಹಾಯ ಮಾಡಬಹುದು?",
    "ml": "നമസ്കാരം, ഞാൻ നിങ്ങളെ എങ്ങനെ സഹായിക്കണം?",
    "bn": "নমস্কার, আমি আপনাকে কীভাবে সাহায্য করতে পারি?",
    "mr": "नमस्कार, मी तुम्हाला कशी मदत करू शकते?",
    "gu": "નમસ્તે, હું તમારી કેવી રીતે મદદ કરી શકું?",
    "pa": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੈਂ ਤੁਹਾਡੀ ਕਿਵੇਂ ਮਦਦ ਕਰ ਸਕਦਾ ਹਾਂ?",
    "od": "ନମସ୍କାର, ମୁଁ ଆପଣଙ୍କୁ କିପରି ସାହାଯ୍ୟ କରିପାରିବି?",
}

_VOICE_REPLY_GUIDANCE = (
    "For spoken replies, be concise: usually one or two short sentences. Do not restate the caller's "
    "message, and do not repeat a sentence or question within the same reply."
)


def _deduplicate_adjacent_sentences(text: str) -> str:
    """Drop exact consecutive sentence repeats before sending text to speech."""
    sentences = re.split(r"(?<=[.!?।])\s+", text.strip())
    if len(sentences) < 2:
        return text.strip()

    kept: list[str] = []
    previous_key = ""
    for sentence in sentences:
        key = re.sub(r"[^\w]+", " ", sentence.casefold(), flags=re.UNICODE).strip()
        if key and key == previous_key:
            continue
        kept.append(sentence)
        if key:
            previous_key = key
    return " ".join(kept)


def _spoken_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Add voice-specific brevity guidance without changing stored history."""
    prepared = [dict(message) for message in messages]
    system_message = next((message for message in prepared if message.get("role") == "system"), None)
    if system_message is None:
        prepared.insert(0, {"role": "system", "content": _VOICE_REPLY_GUIDANCE})
    else:
        system_message["content"] = f"{system_message.get('content', '').strip()}\n\n{_VOICE_REPLY_GUIDANCE}"
    return prepared


def _split_spoken_reply(text: str) -> tuple[str, str]:
    # Single sentences keep the existing synthesis path. For longer replies,
    # use a full opening sentence so the next request can run during playback.
    if len(text) >= 100:
        boundary = re.search(r"[.!?।][ \t\n]+", text[:105])
        if boundary and 24 <= boundary.start() and len(text) - boundary.end() >= 24:
            return text[:boundary.start() + 1], text[boundary.end():]
    return text, ""

_END_CALL_TOOL = {
    "name": "end_call",
    "description": (
        "End the current phone or browser voice conversation after the caller clearly asks to end it, "
        "or after the task is fully complete and you have said a brief goodbye in the caller's language. "
        "Do not call this tool to pause or while waiting for an answer."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "farewell_text": {
                "type": "string",
                "description": "A short final sentence to speak before ending the call, in the caller's language.",
            },
        },
        "required": ["farewell_text"],
        "additionalProperties": False,
    },
}


@dataclass(frozen=True, slots=True)
class CompletionResult:
    text: str
    end_call: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(slots=True)
class ReplyDraft:
    messages: list[dict[str, str]]
    task: asyncio.Task[CompletionResult | None]


def _token_count(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        count = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return count if count >= 0 else None


def _end_call_result(arguments: object, *, input_tokens: int | None = None,
                     output_tokens: int | None = None) -> CompletionResult:
    if not isinstance(arguments, dict):
        raise ProtocolError("runtime_end_call_arguments_invalid")
    farewell = arguments.get("farewell_text")
    if not isinstance(farewell, str) or not farewell.strip() or len(farewell) > 1200:
        raise ProtocolError("runtime_end_call_farewell_invalid")
    return CompletionResult(farewell.strip(), True, input_tokens, output_tokens)


def _llm_post_json(url: str, payload: dict, headers: dict[str, str], timeout: float = 35) -> dict:
    try:
        status, body = post_json(url, payload, {"Accept": "application/json", **headers},
                                 timeout=timeout, max_bytes=2_000_000)
        if not 200 <= status < 300 or len(body) > 2_000_000:
            raise ProtocolError("runtime_llm_request_failed")
        result = json.loads(body)
    except ProtocolError:
        raise
    except Exception as exc:
        raise ProtocolError("runtime_llm_request_failed") from exc
    if not isinstance(result, dict):
        raise ProtocolError("runtime_llm_invalid_response")
    return result


def _vertex_generation_config(model: str) -> dict[str, object]:
    # Keep spoken replies short to reduce generation and audio playback time.
    config: dict[str, object] = {"maxOutputTokens": 96}
    if model.lower().startswith("gemini-3.5-flash-lite"):
        # Flash-Lite defaults to minimal thinking; it ignores temperature.
        return config
    config["temperature"] = 0.25
    return config


_VERTEX_SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
_vertex_identity_lock = Lock()


@lru_cache(maxsize=1)
def _vertex_workload_identity():
    return google.auth.default(scopes=_VERTEX_SCOPES)


def _vertex_completion(model: str, messages: list[dict[str, str]], credentials: dict[str, str], *,
                       allow_end_call: bool = True, region: str = "asia-south1") -> CompletionResult:
    raw = credentials.get("service_account_json", "").strip()
    try:
        if raw:
            info = json.loads(raw)
            project = info.get("project_id") if isinstance(info, dict) else None
            if not isinstance(project, str) or not project:
                raise ValueError("project missing")
            credential = service_account.Credentials.from_service_account_info(info, scopes=_VERTEX_SCOPES)
            credential.refresh(GoogleAuthRequest())
            token = credential.token
        else:
            # Cloud Run already provides an attached workload identity. Prefer
            # it when the platform credential registry has no explicit key.
            with _vertex_identity_lock:
                credential, project = _vertex_workload_identity()
                if not credential.valid:
                    credential.refresh(GoogleAuthRequest())
                token = credential.token
            project = project or os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCLOUD_PROJECT")
            if not isinstance(project, str) or not project:
                raise ValueError("project missing")
        system = next((message["content"] for message in messages if message["role"] == "system"), "")
        contents = [
            {"role": "model" if message["role"] == "assistant" else "user",
             "parts": [{"text": message["content"]}]}
            for message in messages if message["role"] in {"user", "assistant"}
        ]
        location = region
        host = "aiplatform.googleapis.com" if location == "global" else f"{location}-aiplatform.googleapis.com"
        endpoint = (f"https://{host}/v1/projects/{quote(project, safe='')}/"
                    f"locations/{location}/publishers/google/models/{quote(model, safe='-._')}:generateContent")
        payload = {
            "contents": contents,
            "generationConfig": _vertex_generation_config(model),
            "tools": [{"functionDeclarations": [{
                "name": _END_CALL_TOOL["name"],
                "description": _END_CALL_TOOL["description"],
                "parameters": _END_CALL_TOOL["parameters"],
            }]}],
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if not allow_end_call:
            del payload["tools"]
        response = _llm_post_json(endpoint, payload, {"Authorization": f"Bearer {token}"}, timeout=35)
        usage = response.get("usageMetadata") if isinstance(response.get("usageMetadata"), dict) else {}
        input_tokens = _token_count(usage.get("promptTokenCount"))
        output_tokens = _token_count(usage.get("candidatesTokenCount"))
        parts = response.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        function_call = next((part.get("functionCall") for part in parts
                              if isinstance(part, dict) and isinstance(part.get("functionCall"), dict)), None)
        if function_call is not None:
            if function_call.get("name") != "end_call":
                raise ProtocolError("runtime_llm_tool_unsupported")
            return _end_call_result(function_call.get("args"), input_tokens=input_tokens,
                                    output_tokens=output_tokens)
        text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    except ProtocolError:
        raise
    except Exception as exc:
        raise ProtocolError("runtime_llm_credentials_or_response_invalid") from exc
    if not text.strip():
        raise ProtocolError("runtime_llm_empty_response")
    return CompletionResult(text.strip(), False, input_tokens, output_tokens)


def _sarvam_completion(model: str, messages: list[dict[str, str]], credentials: dict[str, str], *,
                       allow_end_call: bool = True) -> CompletionResult:
    api_key = credentials.get("api_key", "").strip()
    if not api_key:
        raise ProtocolError("runtime_llm_credentials_unavailable")
    payload = {
        "model": model, "messages": messages, "temperature": 0.25, "max_tokens": 96,
    }
    if allow_end_call:
        payload.update(tools=[{"type": "function", "function": _END_CALL_TOOL}], tool_choice="auto")
    response = _llm_post_json("https://api.sarvam.ai/v2/chat/completions", payload,
                              {"api-subscription-key": api_key}, timeout=35)
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
    input_tokens = _token_count(usage.get("prompt_tokens", usage.get("input_tokens")))
    output_tokens = _token_count(usage.get("completion_tokens", usage.get("output_tokens")))
    try:
        message = response["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProtocolError("runtime_llm_invalid_response") from exc
    tool_calls = message.get("tool_calls") if isinstance(message, dict) else None
    if isinstance(tool_calls, list) and tool_calls:
        if len(tool_calls) != 1 or not isinstance(tool_calls[0], dict):
            raise ProtocolError("runtime_llm_tool_unsupported")
        function = tool_calls[0].get("function")
        if not isinstance(function, dict) or function.get("name") != "end_call":
            raise ProtocolError("runtime_llm_tool_unsupported")
        try:
            arguments = json.loads(function.get("arguments", ""))
        except (TypeError, ValueError) as exc:
            raise ProtocolError("runtime_end_call_arguments_invalid") from exc
        return _end_call_result(arguments, input_tokens=input_tokens, output_tokens=output_tokens)
    text = message.get("content") if isinstance(message, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise ProtocolError("runtime_llm_empty_response")
    return CompletionResult(text.strip(), False, input_tokens, output_tokens)


class ManagedRealtimeRuntime:
    """Run turn based dialogue using the agent's configured speech/model providers."""

    configure_timeout_seconds = 105

    def __init__(self, *, profile: dict, llm_credentials: dict[str, str],
                 stt_credentials: dict[str, str], tts_credentials: dict[str, str],
                 stt_url: str, tts_url: str, on_event: Callable[..., None] | None = None,
                 stt_model_languages: tuple[str, ...] | None = None,
                 tts_model_languages: tuple[str, ...] | None = None) -> None:
        self.profile = profile
        self.llm_credentials = llm_credentials
        self.stt_credentials = stt_credentials
        self.tts_credentials = tts_credentials
        self.stt_url = stt_url
        self.tts_url = tts_url
        self.on_event = on_event
        self.languages = language_codes(profile.get("languages") or profile.get("language") or "en")
        self.stt_provider = str(profile.get("stt_provider") or "sherpa").lower()
        self.tts_provider = str(profile.get("tts_provider") or "chiefvoice").lower()
        self.stt_model = str(profile.get("stt_model") or "indicconformer-ta-ctc-int8")
        self.tts_model = str(profile.get("tts_model") or "chiefvoice-indic-onnx-v1")
        self.stt_adapter = None
        self.tts_adapter = None
        self.stt_model_languages = (stt_model_languages if stt_model_languages is not None else
                                    stage_model_languages("stt", self.stt_provider, self.stt_model))
        self.stt_languages = agent_model_languages(self.stt_model_languages, self.languages)
        self.tts_model_languages = (tts_model_languages if tts_model_languages is not None else
                                    stage_model_languages("tts", self.tts_provider, self.tts_model))
        self.tts_languages = agent_model_languages(self.tts_model_languages, self.languages)
        self.events: asyncio.Queue[object] = asyncio.Queue(maxsize=2048)
        self.utterances: asyncio.Queue[
            tuple[bytes, asyncio.Task[str | None] | None, ReplyDraft | None]
        ] = asyncio.Queue(maxsize=4)
        self.early_stt: asyncio.Task[str | None] | None = None
        self.early_reply: ReplyDraft | None = None
        self.early_stt_usable = False
        self.early_stt_attempts = 0
        self.pre_roll: deque[bytes] = deque(maxlen=_PRE_ROLL_FRAMES)
        self.vad_onset_frames: deque[bytes] = deque(maxlen=_VAD_ONSET_CONFIRMATION_FRAMES)
        self.pending_audio: deque[tuple[str, bytes]] = deque()
        self.pending_response_id: str | None = None
        self.pending_audio_complete = True
        self.segment = bytearray()
        self.silence_bytes = 0
        self.segment_frames = 0
        self.messages: list[dict[str, str]] = []
        self.empty_transcript_turns = 0
        self.worker: asyncio.Task | None = None
        self.response_task: asyncio.Task | None = None
        self.startup_ready: asyncio.Future[None] | None = None
        self.response_generation = 0
        self.closing = False
        self.end_call_response_id: str | None = None
        self.end_call_event_ready = False
        self.no_input_task: asyncio.Task | None = None
        self.no_input_reminders = 0

    async def configure(self, instructions: str) -> None:
        llm_provider = str(self.profile.get("llm_provider") or "gcp").lower()
        if llm_provider not in {"gcp", "sarvam"}:
            raise ProtocolError("runtime_llm_provider_unsupported")
        self.stt_adapter = stt_adapter(self.stt_provider)
        self.tts_adapter = tts_adapter(self.tts_provider)
        if self.stt_model_languages is None:
            raise ProtocolError("runtime_stt_model_capabilities_unavailable")
        if not self.stt_languages:
            raise ProtocolError("runtime_stt_language_unsupported")
        if self.tts_model_languages is None:
            raise ProtocolError("runtime_tts_model_capabilities_unavailable")
        unsupported_stt = unsupported_agent_languages(
            "stt", self.stt_provider, self.stt_model, self.profile.get("languages") or [self.profile.get("language", "")],
        )
        unsupported_tts = unsupported_agent_languages(
            "tts", self.tts_provider, self.tts_model, self.profile.get("languages") or [self.profile.get("language", "")],
        )
        if unsupported_stt:
            raise ProtocolError("runtime_stt_model_language_mismatch")
        if unsupported_tts:
            raise ProtocolError("runtime_tts_model_language_mismatch")
        if not self.tts_languages:
            raise ProtocolError("runtime_tts_agent_language_unsupported")
        if not self.stt_url:
            raise ProtocolError("speech_service_url_unavailable")
        if llm_provider == "sarvam" and not self.llm_credentials.get("api_key"):
            raise ProtocolError("runtime_llm_credentials_unavailable")
        language_names = ", ".join(language_label(code) for code in self.tts_languages)
        speech_instructions = (
            f"\n\nSpeech output compatibility: the selected TTS model accepts {language_names}. "
            "Use only those languages and their native writing systems in spoken replies. "
            "Write names and borrowed words phonetically in an accepted script when needed. "
            "Treat mixed-language speech as one turn. Carry forward the caller's details and the terms "
            "they are discussing across turns, even when they switch languages mid-sentence. "
            "For routine turns, speak one short sentence and pause for the caller. "
            "Start with the answer or next question. Keep required details and confirmations."
        )
        tool_instructions = (
            "\n\nCall the end_call tool only when the caller clearly wants to end the conversation, "
            "or the task is fully complete and you have a brief final goodbye ready. The tool speaks "
            "its farewell_text before disconnecting. Never call it to wait, pause, or ask another question."
        )
        self.messages = [{"role": "system", "content": instructions.strip() + speech_instructions + tool_instructions}]
        self.worker = asyncio.create_task(self._transcribe_worker())
        self.startup_ready = asyncio.get_running_loop().create_future()
        stt_warmup = asyncio.create_task(self._warm_stt())
        # Keep Gemini off the call-acceptance path: synthesize a localized opening line directly.
        greeting = self._opening_greeting()
        self._emit_event("runtime_opening_greeting", outcome="static", language=self.languages[0])
        self.response_task = asyncio.create_task(self._respond(
            add_to_history=False,
            retry_managed_speech=True,
            direct_text=greeting,
        ))
        try:
            await asyncio.gather(stt_warmup, self.startup_ready)
        except BaseException:
            if not stt_warmup.done():
                stt_warmup.cancel()
            self._interrupt_response()
            if self.startup_ready and not self.startup_ready.done():
                self.startup_ready.cancel()
            await asyncio.gather(stt_warmup, return_exceptions=True)
            raise

    def _opening_greeting(self) -> str:
        return _OPENING_GREETINGS.get(self.languages[0], _OPENING_GREETINGS["en"])

    async def _warm_stt(self) -> None:
        model = self.stt_model
        silence = bytes(24_000)  # 500 ms of mono PCM16 at 24 kHz.
        if self.stt_adapter is None:
            raise ProtocolError("runtime_stt_adapter_unavailable")
        result = await self._run_managed_startup_stage(
            f"{self.stt_provider}.ready_check", self.stt_provider, model,
            lambda: self.stt_adapter.transcribe(
                pcm=silence, model=model, service_url=self.stt_url, credentials=self.stt_credentials,
                language=self.stt_languages[0],
            ),
            input_duration_ms=500, **self._pcm_metrics(silence),
        )
        if not isinstance(result, str):
            raise ProtocolError("runtime_stt_warmup_invalid_response")
        self._emit_event("runtime_stage_result", stage=f"{self.stt_provider}.ready_check", provider=self.stt_provider,
                         model=model, outcome="ready")

    async def send_audio(self, pcm: bytes) -> None:
        if self.closing or not pcm:
            return
        voiced = self._pcm_rms(pcm) >= _VAD_RMS_THRESHOLD
        if not self.segment:
            self.pre_roll.append(pcm)
            if not voiced:
                self.vad_onset_frames.clear()
                return
            # A brief mic transient or residual speaker echo must not cancel
            # the greeting. Confirm speech across three consecutive 20 ms
            # frames, while retaining the existing pre-roll for its onset.
            self.vad_onset_frames.append(pcm)
            if len(self.vad_onset_frames) < _VAD_ONSET_CONFIRMATION_FRAMES:
                return
            self._cancel_no_input_watchdog(reset_reminders=True)
            onset_pcm = b"".join(self.vad_onset_frames)
            self.segment.extend(b"".join(self.pre_roll))
            self.pre_roll.clear()
            # The pre-roll is part of the submitted utterance too. Count the
            # complete payload so the 15-second client cap matches Sherpa's
            # request limit instead of overrunning it by the pre-roll length.
            self.segment_frames = len(self.segment) // _AUDIO_FRAME_BYTES
            self.vad_onset_frames.clear()
            self._emit_event("speech_segment_started", vad_threshold=_VAD_RMS_THRESHOLD,
                             vad_onset_frames=_VAD_ONSET_CONFIRMATION_FRAMES,
                             **self._pcm_metrics(onset_pcm))
            self._interrupt_response()
            self._emit(CallerStarted())
            self.silence_bytes = 0
        else:
            self.segment.extend(pcm)
            self.segment_frames += 1
            if voiced:
                self.silence_bytes = 0
                self.early_stt_usable = False
                if self.early_reply is not None:
                    self.early_reply.task.cancel()
                    self.early_reply = None
            else:
                self.silence_bytes += len(pcm)
                if (
                    self.silence_bytes >= _EARLY_STT_MS * BYTES_PER_MS
                    and (
                        self.early_stt_attempts < _MAX_EARLY_STT_ATTEMPTS
                        or (self.early_stt_attempts == _MAX_EARLY_STT_ATTEMPTS
                            and self.silence_bytes >= _LAST_STT_PREVIEW_MS * BYTES_PER_MS)
                    )
                    and not self.early_stt_usable
                    and (self.early_stt is None or self.early_stt.done())
                    and self.stt_adapter is not None
                    and self.utterances.empty()
                    and self.segment_frames < _MAX_UTTERANCE_FRAMES
                ):
                    # Start decoding during the endpoint wait. The decoder
                    # receives the same samples as the finalized turn if the
                    # caller stays quiet. A resumed turn invalidates this result.
                    end = len(self.segment) - self.silence_bytes + _STT_TAIL_MS * BYTES_PER_MS
                    self.early_stt = asyncio.create_task(self._preview_transcription(bytes(self.segment[:end])))
                    self.early_stt_usable = True
                    self.early_stt_attempts += 1
        endpoint_ms = _TURN_SILENCE_MS
        short_turn = len(self.segment) - self.silence_bytes <= _SHORT_TURN_SPEECH_MS * BYTES_PER_MS
        if self.early_stt_usable and short_turn:
            confirmed_text = (self.early_stt.result() if self.early_stt is not None
                              and self.early_stt.done() and not self.early_stt.cancelled() else None)
            endpoint_ms = _FAST_SHORT_TURN_SILENCE_MS if confirmed_text else _SHORT_TURN_SILENCE_MS
        if (
            self.early_stt_usable and self.early_reply is None
            and self.early_stt is not None and self.early_stt.done() and not self.early_stt.cancelled()
            and self.silence_bytes < endpoint_ms * BYTES_PER_MS and self.utterances.empty() and self.messages
        ):
            text = self.early_stt.result()
            if text:
                # Only model work is provisional. The worker must confirm
                # the turn and conversation history before using the result.
                recent_turns = self.messages[1:][1 - _MAX_HISTORY_MESSAGES:]
                messages = [self.messages[0], *recent_turns, {"role": "user", "content": text}]
                self.early_reply = ReplyDraft(messages, asyncio.create_task(self._draft_reply(messages)))
        if self.segment and (
            self.silence_bytes >= endpoint_ms * BYTES_PER_MS or self.segment_frames >= _MAX_UTTERANCE_FRAMES
        ):
            # The silence used to detect the turn end need not all go through
            # the recognizer. Keep a short tail for quiet final sounds.
            trimmed_bytes = max(0, self.silence_bytes - _STT_TAIL_MS * BYTES_PER_MS)
            end = len(self.segment) - trimmed_bytes
            utterance = bytes(self.segment[:end])
            silence_ms = round(self.silence_bytes / BYTES_PER_MS)
            self.segment.clear()
            self.silence_bytes = self.segment_frames = 0
            self.pre_roll.clear()
            self._emit_event("speech_segment_queued", input_duration_ms=round(len(utterance) / 48),
                             elapsed_ms=silence_ms, outcome="early_stt" if self.early_stt_usable else "full_stt",
                             vad_threshold=_VAD_RMS_THRESHOLD, **self._pcm_metrics(utterance))
            try:
                self.utterances.put_nowait((
                    utterance, self.early_stt if self.early_stt_usable else None, self.early_reply,
                ))
            except asyncio.QueueFull as exc:
                if self.early_reply is not None:
                    self.early_reply.task.cancel()
                raise ProtocolError("stt_utterance_queue_overflow") from exc
            finally:
                self.early_stt = None
                self.early_reply = None
                self.early_stt_usable = False
                self.early_stt_attempts = 0

    async def receive(self) -> AgentStarted | AgentAudio | AgentDone | EndCallRequested | CallerStarted | TranscriptFinal:
        while True:
            if self.end_call_event_ready and self.end_call_response_id:
                response_id = self.end_call_response_id
                self.end_call_event_ready = False
                self.end_call_response_id = None
                return EndCallRequested(response_id)
            try:
                event = self.events.get_nowait()
            except asyncio.QueueEmpty:
                event = None
            if event is None:
                if self.pending_audio:
                    generation = self.response_generation
                    response_id, pcm = self.pending_audio.popleft()
                    await asyncio.sleep(0.02)
                    if generation != self.response_generation or self.pending_response_id != response_id:
                        continue
                    if not self.pending_audio and self.pending_audio_complete:
                        self.pending_response_id = None
                        self._emit(AgentDone(response_id, "completed"))
                    return AgentAudio(response_id, pcm)
                event = await self.events.get()
            if isinstance(event, ProtocolError):
                raise event
            if isinstance(event, (AgentStarted, AgentAudio, AgentDone, CallerStarted, TranscriptFinal)):
                if isinstance(event, AgentDone) and event.status == "completed":
                    if event.response_id == self.end_call_response_id:
                        self.end_call_event_ready = True
                    else:
                        self._schedule_no_input_watchdog()
                return event

    async def _transcribe(self, pcm: bytes) -> str:
        model = self.stt_model
        adapter = self.stt_adapter
        if adapter is None:
            raise ProtocolError("runtime_stt_adapter_unavailable")
        result = await self._run_stage(
            f"{self.stt_provider}.transcribe", self.stt_provider, model,
            lambda: adapter.transcribe(
                pcm=pcm, model=model, service_url=self.stt_url, credentials=self.stt_credentials,
                language=self.stt_languages[0],
            ),
            input_duration_ms=round(len(pcm) / BYTES_PER_MS), **self._pcm_metrics(pcm),
        )
        self._emit_usage("stt", self.stt_provider, model, "audio_minute", len(pcm) / 2_880_000)
        return result.strip() if isinstance(result, str) else ""

    async def _preview_transcription(self, pcm: bytes) -> str | None:
        try:
            return await self._transcribe(pcm)
        except Exception:
            # The finalized turn can retry through the normal STT path.
            return None

    async def _transcribe_worker(self) -> None:
        while True:
            pcm, preview, draft = await self.utterances.get()
            try:
                model = self.stt_model
                text = await preview if preview is not None else None
                if text is None:
                    text = await self._transcribe(pcm)
                if not text:
                    self.empty_transcript_turns += 1
                    self._emit_event("runtime_stage_result", stage=f"{self.stt_provider}.transcribe", provider=self.stt_provider,
                                     model=model, outcome="empty")
                    self._emit_event(
                        "runtime_turn_recovery", reason="empty_transcript",
                        attempt=self.empty_transcript_turns,
                        recovery="ask_repeat",
                        input_duration_ms=round(len(pcm) / 48), **self._pcm_metrics(pcm),
                    )
                    repeat_instruction = (
                        "The caller spoke, but their last answer could not be understood. "
                        "Briefly ask them to repeat it in the same language. Do not mention "
                        "speech recognition or a technical problem."
                        if self.empty_transcript_turns == 1 else
                        "The caller is speaking, but their last answer is still unclear. "
                        "Apologize briefly and ask them to say it again a little more slowly. "
                        "Keep the conversation open. Do not mention speech recognition, "
                        "technical problems, or end the call."
                    )
                    self._start_response(
                        repeat_instruction,
                        add_to_history=False,
                    )
                    continue
                text = text.strip()
                self.empty_transcript_turns = 0
                self._emit_event("runtime_stage_result", stage=f"{self.stt_provider}.transcribe", provider=self.stt_provider,
                                 model=model, outcome="recognized", text_characters=len(text))
                self._emit(TranscriptFinal(str(uuid.uuid4()), "caller", text))
                self.messages.append({"role": "user", "content": text})
                self.messages = [self.messages[0], *self.messages[1:][-_MAX_HISTORY_MESSAGES:]]
                if draft is not None and draft.messages == self.messages:
                    self._start_response(draft=draft)
                    draft = None  # The response now owns cancellation.
                else:
                    self._start_response()
            except asyncio.CancelledError:
                raise
            except ProtocolError as exc:
                self._emit(exc)
            except Exception as exc:
                self._emit(ProtocolError("stt_transcription_failed"))
            finally:
                if draft is not None:
                    draft.task.cancel()
                self.utterances.task_done()

    def _start_response(self, initial_instruction: str | None = None, *,
                        add_to_history: bool = True,
                        end_call_after_response: bool = False,
                        draft: ReplyDraft | None = None) -> None:
        self._interrupt_response()
        self.response_task = asyncio.create_task(
            self._respond(
                initial_instruction,
                add_to_history=add_to_history,
                end_call_after_response=end_call_after_response,
                draft=draft,
            )
        )
        if draft is not None:
            self.response_task.add_done_callback(lambda _: draft.task.cancel())

    def _cancel_no_input_watchdog(self, *, reset_reminders: bool = False) -> None:
        task = self.no_input_task
        self.no_input_task = None
        if task and task is not asyncio.current_task():
            task.cancel()
        if reset_reminders:
            self.no_input_reminders = 0

    def _schedule_no_input_watchdog(self) -> None:
        self._cancel_no_input_watchdog()
        self.no_input_task = asyncio.create_task(self._handle_no_input())

    async def _handle_no_input(self) -> None:
        try:
            await asyncio.sleep(_NO_INPUT_TIMEOUT_SECONDS)
            if self.closing or self.segment or self.pending_response_id:
                return
            if self.response_task and not self.response_task.done():
                return
            self.no_input_reminders += 1
            end_call = self.no_input_reminders > _NO_INPUT_MAX_REMINDERS
            self._emit_event(
                "runtime_turn_recovery", reason="no_caller_audio", attempt=self.no_input_reminders,
                recovery="end_call" if end_call else "ask_repeat", timeout_ms=_NO_INPUT_TIMEOUT_MS,
            )
            instruction = (
                "The caller remained silent for five seconds after three reminders. In the current "
                "conversation language, say a brief polite goodbye, then end the call. Do not ask "
                "another question."
                if end_call else
                "The caller has been silent and no speech has been heard for five seconds after your "
                "last response. Say one brief, natural sentence in the same language you have been "
                "using that means, I cannot hear you, please speak when you are ready. Do not mention "
                "silence detection, a timeout, or technical problems. Do not repeat a new attendance "
                "question yet."
            )
            self._start_response(instruction, add_to_history=False, end_call_after_response=end_call)
        except asyncio.CancelledError:
            return
        finally:
            if self.no_input_task is asyncio.current_task():
                self.no_input_task = None

    def _interrupt_response(self) -> None:
        self.response_generation += 1
        if self.response_task and not self.response_task.done():
            self.response_task.cancel()
        response_id = self.pending_response_id
        self.end_call_response_id = None
        self.end_call_event_ready = False
        if response_id:
            self.pending_response_id = None
            self.pending_audio.clear()
            self._emit_event("runtime_response_cancelled", response_id=response_id,
                             reason="caller_interruption")
            self._emit(AgentDone(response_id, "cancelled"))

    async def _generate_reply(self, messages: list[dict[str, str]]) -> CompletionResult:
        provider = str(self.profile.get("llm_provider") or "gcp").lower()
        model = str(self.profile.get("llm_model") or "")
        complete = _vertex_completion if provider == "gcp" else _sarvam_completion
        voice_messages = _spoken_messages(messages)
        result = await self._run_stage(
            "llm.generate", provider, model,
            lambda: complete(model, voice_messages, self.llm_credentials),
        )
        if not isinstance(result, CompletionResult) or not result.text.strip():
            raise ProtocolError("runtime_llm_invalid_response")
        self._record_llm_usage(result, provider, model)
        return result

    async def _draft_reply(self, messages: list[dict[str, str]]) -> CompletionResult | None:
        try:
            return await self._generate_reply(messages)
        except Exception:
            return None  # A confirmed turn can use the normal generation path.

    async def _respond(self, initial_instruction: str | None = None, *,
                       add_to_history: bool = True,
                       end_call_after_response: bool = False,
                       draft: ReplyDraft | None = None,
                       retry_managed_speech: bool = False,
                       direct_text: str | None = None) -> None:
        generation = self.response_generation
        response_id = str(uuid.uuid4())
        llm_provider = str(self.profile.get("llm_provider") or "gcp").lower()
        messages = list(self.messages)
        if initial_instruction:
            messages.append({"role": "user", "content": initial_instruction})
        try:
            complete = _vertex_completion if llm_provider == "gcp" else _sarvam_completion
            llm_model = str(self.profile.get("llm_model") or "")
            if direct_text is not None:
                result = CompletionResult(direct_text)
            else:
                result = await draft.task if draft is not None else None
                if result is None:
                    result = await self._generate_reply(messages)
                else:
                    self._emit_event("runtime_reply_draft_reused", stage="llm.generate", outcome="success")
            end_call = result.end_call
            original_text = _deduplicate_adjacent_sentences(result.text)
            text = original_text
            unsupported_scripts = unsupported_text_scripts(text, self.tts_languages)
            if unsupported_scripts:
                self._emit_event("runtime_tts_language_recovery", provider=self.tts_provider,
                                 model=self.tts_model, unsupported_scripts=unsupported_scripts, attempt=1)
                supported_names = ", ".join(language_label(code) for code in self.tts_languages)
                recovery_messages = [
                    {"role": "system", "content": "Rewrite spoken text. Preserve its meaning and names."},
                    {"role": "user", "content": (
                        f"Rewrite the quoted text using only {supported_names} "
                        "and the native writing systems accepted by the selected speech voice. Preserve every "
                        "answer, name, quoted term, and follow-up question. When an English term is being "
                        "discussed in Tamil, retain the term phonetically in Tamil letters, for example "
                        "live as லைவ் in live broadcast. Never replace a valid answer with a request "
                        "to repeat. Return only the revised spoken response.\n"
                        f"Text: {json.dumps(text, ensure_ascii=False)}"
                    )},
                ]
                original_rendering = render_mixed_tamil_for_tts(original_text, self.tts_languages)
                try:
                    result = await self._run_stage(
                        "llm.rewrite_for_tts_language", llm_provider, llm_model,
                        lambda: complete(llm_model, recovery_messages, self.llm_credentials, allow_end_call=False),
                    )
                    if not isinstance(result, CompletionResult) or not result.text.strip():
                        raise ProtocolError("runtime_llm_invalid_response")
                except Exception:
                    if unsupported_text_scripts(original_rendering, self.tts_languages):
                        raise
                    text = original_rendering
                else:
                    self._record_llm_usage(result, llm_provider, llm_model)
                    text = _deduplicate_adjacent_sentences(
                        render_mixed_tamil_for_tts(result.text.strip(), self.tts_languages)
                    )
                    if (unsupported_text_scripts(text, self.tts_languages)
                            and not unsupported_text_scripts(original_rendering, self.tts_languages)):
                        text = original_rendering
                unsupported_scripts = unsupported_text_scripts(text, self.tts_languages)
                if unsupported_scripts:
                    recovery_text = tts_recovery_text(
                        self.tts_languages, goodbye=end_call or end_call_after_response,
                    )
                    self._emit_event("runtime_tts_language_recovery", provider=self.tts_provider,
                                     model=self.tts_model, unsupported_scripts=unsupported_scripts,
                                     attempt=2, outcome="fallback" if recovery_text else "failed")
                    if not recovery_text:
                        raise ProtocolError("runtime_tts_output_language_unsupported")
                    text = recovery_text
                else:
                    self._emit_event("runtime_tts_language_recovery", provider=self.tts_provider,
                                     model=self.tts_model, attempt=1,
                                     outcome="phonetic" if text == original_rendering else "rewritten")
            if generation != self.response_generation or self.closing:
                return
            if end_call or end_call_after_response:
                self.end_call_response_id = response_id
            tts_provider = self.tts_provider
            tts_model = self.tts_model
            recovery_text = tts_recovery_text(
                self.tts_languages, goodbye=end_call or end_call_after_response,
            )

            async def synthesize_candidate(candidate: str) -> bytes:
                operation = lambda: self._synthesize(candidate)
                if retry_managed_speech:
                    return await self._run_managed_startup_stage(
                        f"{tts_provider}.synthesize", tts_provider, tts_model, operation,
                    )
                return await self._run_stage(
                    f"{tts_provider}.synthesize", tts_provider, tts_model, operation,
                )

            def report_tts_recovery() -> None:
                self._emit_event("runtime_tts_provider_recovery", provider=tts_provider,
                                 model=tts_model, cause="provider_rejected_text", outcome="fallback")

            history_text = original_text if not unsupported_scripts and len(text) <= 1800 else None
            first, remaining = _split_spoken_reply(text[:1800])
            audio, text, recovered = await synthesize_with_text_recovery(
                first, recovery_text, synthesize_candidate, on_recovery=report_tts_recovery,
            )
            if recovered:
                remaining = ""
                history_text = None
            self._emit_usage("tts", tts_provider, tts_model, "characters_1000", len(text[:1800]) / 1000)
            if generation != self.response_generation or self.closing:
                return
            processing_started = time.perf_counter()
            audio, applied_gain, source_audio_metrics, output_metrics = await asyncio.to_thread(
                self._prepare_tts_audio, audio,
            )
            if generation != self.response_generation or self.closing:
                return
            if add_to_history:
                self.messages.append({"role": "assistant", "content": (history_text or text) if not remaining else text})
                self.messages = [self.messages[0], *self.messages[1:][-_MAX_HISTORY_MESSAGES:]]
            self._emit(TranscriptFinal(str(uuid.uuid4()), "assistant", text, response_id=response_id))
            self._emit_event("tts_audio_quality", stage="tts.audio_output", provider=tts_provider,
                             model=tts_model, response_id=response_id,
                             duration_ms=round((time.perf_counter() - processing_started) * 1_000),
                             audio_duration_ms=round(len(audio) / 48), applied_gain=round(applied_gain, 3),
                             source_audio_rms=source_audio_metrics["audio_rms"],
                             source_audio_peak=source_audio_metrics["audio_peak"],
                             **output_metrics)
            self._emit(AgentStarted(response_id))
            self.pending_response_id = response_id
            self.pending_audio_complete = not remaining
            self._queue_audio(response_id, audio)
            if not self.pending_audio:
                self.pending_response_id = None
                self._emit(AgentDone(response_id, "completed"))
                if self.startup_ready and not self.startup_ready.done():
                    self.startup_ready.set_exception(ProtocolError("runtime_tts_empty_audio"))
            elif self.startup_ready and not self.startup_ready.done():
                self.startup_ready.set_result(None)
            if remaining:
                audio, continuation, continuation_recovered = await synthesize_with_text_recovery(
                    remaining, recovery_text, synthesize_candidate, on_recovery=report_tts_recovery,
                )
                self._emit_usage("tts", tts_provider, tts_model, "characters_1000", len(continuation) / 1000)
                audio, _, _, _ = await asyncio.to_thread(self._prepare_tts_audio, audio)
                if generation != self.response_generation or self.closing:
                    return
                if add_to_history:
                    if history_text and not continuation_recovered:
                        self.messages[-1]["content"] = history_text
                    else:
                        self.messages[-1]["content"] += " " + continuation
                self._emit(TranscriptFinal(str(uuid.uuid4()), "assistant", continuation, response_id=response_id))
                self.pending_audio_complete = True
                self._queue_audio(response_id, audio)
                self._emit(_AUDIO_AVAILABLE)
        except asyncio.CancelledError:
            if self.pending_response_id == response_id:
                self.pending_response_id = None
                self.pending_audio = deque(
                    (queued_response_id, pcm) for queued_response_id, pcm in self.pending_audio
                    if queued_response_id != response_id
                )
                self._emit_event("runtime_response_cancelled", response_id=response_id,
                                 reason="response_task_cancelled")
                self._emit(AgentDone(response_id, "cancelled"))
            if self.startup_ready and not self.startup_ready.done():
                self.startup_ready.cancel()
            return
        except ProtocolError as exc:
            if self.startup_ready and not self.startup_ready.done():
                self.startup_ready.set_exception(exc)
            else:
                self._emit(exc)
        except Exception as exc:
            error = ProtocolError("runtime_response_failed")
            if self.startup_ready and not self.startup_ready.done():
                self.startup_ready.set_exception(error)
            else:
                self._emit(error)

    def _queue_audio(self, response_id: str, audio: bytes) -> None:
        for offset in range(0, len(audio), _TTS_FRAME_BYTES):
            frame = audio[offset:offset + _TTS_FRAME_BYTES].ljust(_TTS_FRAME_BYTES, b"\x00")
            self.pending_audio.append((response_id, frame))

    def _record_llm_usage(self, result: CompletionResult, provider: str, model: str) -> None:
        for metric, quantity in (("input_tokens_1m", result.input_tokens),
                                 ("output_tokens_1m", result.output_tokens)):
            if quantity is None:
                self._emit_event("runtime_usage_unavailable", category="llm", provider=provider,
                                 model=model, metric=metric)
            else:
                self._emit_usage("llm", provider, model, metric, quantity)

    def _synthesize(self, text: str) -> bytes:
        voice = str(self.profile.get("tts_voice") or "female")
        if self.tts_adapter is None:
            raise ProtocolError("runtime_tts_adapter_unavailable")
        return self.tts_adapter.synthesize(
            text=text[:1800], model=self.tts_model, voice=voice,
            language=select_tts_language(text, self.tts_languages or ()),
            service_url=self.tts_url, credentials=self.tts_credentials,
        )

    @staticmethod
    def _pcm_rms(pcm: bytes) -> float:
        samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
        return math.sqrt(sum(sample * sample for sample in samples) / len(samples)) if samples else 0.0

    @staticmethod
    def _pcm_metrics(pcm: bytes) -> dict[str, int | float]:
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.int32)
        if not samples.size:
            return {"audio_sample_count": 0, "audio_rms": 0.0, "audio_peak": 0, "audio_clip_samples": 0}
        magnitude = np.abs(samples)
        return {
            "audio_sample_count": samples.size,
            "audio_rms": round(math.sqrt(float(np.mean(samples * samples, dtype=np.float64))), 1),
            "audio_peak": int(magnitude.max()),
            "audio_clip_samples": int(np.count_nonzero(magnitude >= 32760)),
        }

    @classmethod
    def _prepare_tts_audio(cls, pcm: bytes) -> tuple[bytes, float, dict[str, int | float], dict[str, int | float]]:
        source_metrics = cls._pcm_metrics(pcm)
        audio, gain = cls._normalize_tts_audio(pcm, source_metrics)
        return audio, gain, source_metrics, source_metrics if audio is pcm else cls._pcm_metrics(audio)

    @staticmethod
    def _normalize_tts_audio(pcm: bytes, metrics: dict[str, int | float]) -> tuple[bytes, float]:
        """Raise quiet generated speech while keeping PCM headroom and dynamics."""
        rms = float(metrics["audio_rms"])
        peak = int(metrics["audio_peak"])
        if rms <= 0 or peak <= 0:
            return pcm, 1.0
        gain = min(_TTS_MAX_GAIN, _TTS_TARGET_RMS / rms, _TTS_PEAK_LIMIT / peak)
        if abs(gain - 1.0) < 0.001:
            return pcm, 1.0
        samples = np.frombuffer(pcm, dtype="<i2")
        # The gain cap above guarantees that every rounded sample fits.
        return np.rint(samples * gain).astype("<i2").tobytes(), gain

    def _emit_event(self, event: str, **fields: object) -> None:
        if self.on_event:
            self.on_event(event, **fields)

    def _emit_usage(self, category: str, provider: str, model: str, metric: str, quantity: int | float) -> None:
        if quantity > 0:
            self._emit_event("runtime_usage", category=category, provider=provider, model=model,
                             metric=metric, quantity=quantity)

    async def _run_stage(self, stage: str, provider: str, model: str, operation: Callable[[], object],
                         **start_fields: object):
        self._emit_event("runtime_stage", stage=stage, provider=provider, model=model,
                         outcome="started", **start_fields)
        started = time.perf_counter()
        outcome = "success"
        extra: dict[str, object] = {}
        try:
            return await asyncio.to_thread(operation)
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except ProtocolError as exc:
            outcome = "error"
            extra["error_code"] = str(exc)
            raise
        except Exception as exc:
            outcome = "error"
            extra["error_type"] = type(exc).__name__
            raise
        finally:
            self._emit_event("runtime_stage_completed", stage=stage, provider=provider, model=model,
                             duration_ms=max(0, round((time.perf_counter() - started) * 1000)),
                             outcome=outcome, **extra)

    async def _run_managed_startup_stage(self, stage: str, provider: str, model: str,
                                         operation: Callable[[], object], **start_fields: object):
        """Retry only our managed speech services during initial readiness."""
        if provider not in {"sherpa", "chiefvoice"}:
            return await self._run_stage(stage, provider, model, operation, **start_fields)
        retry_delays = _MANAGED_STARTUP_RETRY_DELAYS
        attempts = len(retry_delays) + 1
        for attempt in range(1, attempts + 1):
            try:
                return await self._run_stage(stage, provider, model, operation,
                                             attempt=attempt, **start_fields)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                exhausted = attempt == attempts
                self._emit_event(
                    "runtime_stage_retry_exhausted" if exhausted else "runtime_stage_retry",
                    stage=stage, provider=provider, model=model, attempt=attempt,
                    error_type=type(exc).__name__, outcome="exhausted" if exhausted else "retrying",
                )
                if exhausted:
                    raise
                await asyncio.sleep(retry_delays[attempt - 1])

    def _emit(self, event: object) -> None:
        try:
            self.events.put_nowait(event)
        except asyncio.QueueFull as exc:
            raise ProtocolError("runtime_event_queue_overflow") from exc

    async def aclose(self) -> None:
        self.closing = True
        self._cancel_no_input_watchdog()
        self._interrupt_response()
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        if self.early_stt:
            self.early_stt.cancel()
        if self.early_reply:
            self.early_reply.task.cancel()
        while not self.utterances.empty():
            _, preview, draft = self.utterances.get_nowait()
            if preview is not None:
                preview.cancel()
            if draft is not None:
                draft.task.cancel()
            self.utterances.task_done()
