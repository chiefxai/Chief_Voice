"""Composite realtime adapter for platform managed STT and TTS stages.

The selected Sherpa recognizer is an offline model, so caller audio is split
into short utterances locally before it is sent to the private transcription
service. The existing realtime runtime still owns conversation state and LLM
responses. Its audio output can be replaced by ChiefVoice Indic TTS.
"""

from __future__ import annotations

import asyncio
import base64
from collections import deque
import json
import math
import struct
import uuid
import wave
from collections.abc import Callable
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.id_token import fetch_id_token
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from .contracts import AgentAudio, AgentDone, AgentStarted, CallerStarted, ProtocolError, TranscriptFinal


_SILENCE_FRAMES = 250  # 5 seconds at 20 ms per frame, per the platform turn endpoint policy.
_PRE_ROLL_FRAMES = 10
_MAX_UTTERANCE_FRAMES = 750  # 15 seconds
_FRAME_BYTES = 960  # 20 ms, mono PCM16 at 24 kHz
_TTS_FRAME_BYTES = 960


def _safe_url(base: str, path: str) -> str:
    if not base.startswith("https://"):
        raise ProtocolError("speech_service_url_unavailable")
    return base.rstrip("/") + path


def _post_json(url: str, body: dict, audience: str, timeout: float = 35) -> dict:
    try:
        token = fetch_id_token(GoogleAuthRequest(), audience)
        request = Request(url, data=json.dumps(body, separators=(",", ":")).encode(), headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {token}",
        }, method="POST")
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read(8_000_000))
    except HTTPError as exc:
        # Keep the upstream status visible in structured stage logs without
        # recording the response body or any request credentials.
        raise ProtocolError(f"speech_service_http_{exc.code}") from exc
    except Exception as exc:
        raise ProtocolError("speech_service_request_failed") from exc


def _get_wav(url: str, body: dict, audience: str, timeout: float = 60) -> bytes:
    try:
        token = fetch_id_token(GoogleAuthRequest(), audience)
        request = Request(url, data=json.dumps(body, separators=(",", ":")).encode(), headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {token}",
        }, method="POST")
        with urlopen(request, timeout=timeout) as response:
            return response.read(8_000_000)
    except HTTPError as exc:
        raise ProtocolError(f"speech_service_http_{exc.code}") from exc
    except Exception as exc:
        raise ProtocolError("speech_service_request_failed") from exc


def _pcm_rms(pcm: bytes) -> float:
    samples = struct.unpack("<" + "h" * (len(pcm) // 2), pcm)
    if not samples:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


def _language_code(value: str) -> str:
    normalized = value.strip().lower().replace("_", "-")
    codes = {
        "english": "en", "hindi": "hi", "bengali": "bn", "tamil": "ta", "telugu": "te",
        "kannada": "kn", "malayalam": "ml", "marathi": "mr", "gujarati": "gu",
        "punjabi": "pa", "odia": "or", "oriya": "or", "assamese": "as",
    }
    if normalized in codes:
        return codes[normalized]
    code = normalized.split("-", 1)[0]
    return code if code in set(codes.values()) else "en"


def _language_codes(value: str | tuple[str, ...] | list[str]) -> tuple[str, ...]:
    values = [value] if isinstance(value, str) else value
    return tuple(dict.fromkeys(_language_code(item) for item in values if isinstance(item, str))) or ("en",)


def _tts_language(text: str, supported: tuple[str, ...]) -> str:
    # Prefer the matching script for the Tamil/English bilingual configuration.
    if "ta" in supported and any("\u0b80" <= char <= "\u0bff" for char in text):
        return "ta"
    if "en" in supported and any(char.isascii() and char.isalpha() for char in text):
        return "en"
    return supported[0]


class StageAwareRuntime:
    """Use Sherpa and/or ChiefVoice for selected per-agent speech stages."""

    def __init__(
        self,
        socket: ClientConnection,
        *,
        stt_url: str,
        tts_url: str,
        stt_model: str,
        tts_model: str,
        language: str | tuple[str, ...] | list[str],
        use_sherpa: bool,
        use_chiefvoice_tts: bool,
        llm_provider: str = "gcp",
        llm_model: str = "",
        tts_provider: str = "chiefvoice",
        tts_voice: str = "female",
        on_event: Callable[..., None] | None = None,
    ) -> None:
        self.socket = socket
        self.stt_url = stt_url
        self.tts_url = tts_url
        self.stt_model = stt_model
        self.tts_model = tts_model
        self.llm_provider = llm_provider
        self.llm_model = llm_model
        self.tts_provider = tts_provider
        self.tts_voice = tts_voice
        self.languages = _language_codes(language)
        self.use_sherpa = use_sherpa
        self.use_chiefvoice_tts = use_chiefvoice_tts
        self.on_event = on_event
        self.events: asyncio.Queue[object] = asyncio.Queue(maxsize=1024)
        self.utterances: asyncio.Queue[bytes] = asyncio.Queue(maxsize=4)
        self.pre_roll: deque[bytes] = deque(maxlen=_PRE_ROLL_FRAMES)
        self.segment = bytearray()
        self.silence_frames = 0
        self.segment_frames = 0
        self.pending_audio: deque[tuple[str, bytes]] = deque()
        self.text_by_response: dict[str, str] = {}
        self.tts_metered_responses: set[str] = set()
        self.reader_task: asyncio.Task | None = None
        self.stt_task: asyncio.Task | None = None
        self.duplicate_audio_events = 0

    async def configure(self, instructions: str) -> None:
        pcm = {"type": "audio/pcm", "rate": 24000}
        modalities = ["text"] if self.use_chiefvoice_tts else ["audio"]
        await self.socket.send(json.dumps({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "instructions": instructions,
                "modalities": modalities,
                "audio": {
                    "input": {
                        "format": pcm,
                        "turn_detection": {
                            "type": "server_vad",
                            "silence_duration_ms": 5_000,
                            "interrupt_response": True,
                            "create_response": not self.use_sherpa,
                        },
                    },
                    "output": {"format": pcm},
                },
            },
        }))
        while True:
            event = await self._read_socket()
            if event.get("type") == "session.updated":
                break
        self.reader_task = asyncio.create_task(self._reader())
        if self.use_sherpa:
            self.stt_task = asyncio.create_task(self._transcribe_worker())

    async def send_audio(self, pcm: bytes) -> None:
        if self.use_sherpa:
            await self._segment_audio(pcm)
        else:
            await self.socket.send(json.dumps({
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(pcm).decode("ascii"),
            }))

    async def _segment_audio(self, pcm: bytes) -> None:
        voiced = _pcm_rms(pcm) >= 420
        if voiced:
            if not self.segment:
                self.segment.extend(b"".join(self.pre_roll))
                self.events.put_nowait(CallerStarted())
            self.segment.extend(pcm)
            self.segment_frames = len(self.segment) // _FRAME_BYTES
            self.silence_frames = 0
            self.pre_roll.clear()
        elif self.segment:
            self.segment.extend(pcm)
            self.segment_frames = len(self.segment) // _FRAME_BYTES
            self.silence_frames += 1
        else:
            self.pre_roll.append(pcm)
            return

        if self.segment and (self.silence_frames >= _SILENCE_FRAMES or self.segment_frames >= _MAX_UTTERANCE_FRAMES):
            segment = bytes(self.segment)
            self.segment.clear()
            self.silence_frames = self.segment_frames = 0
            self.pre_roll.clear()
            try:
                self.utterances.put_nowait(segment)
            except asyncio.QueueFull as exc:
                raise ProtocolError("stt_utterance_queue_overflow") from exc

    async def _transcribe_worker(self) -> None:
        while True:
            pcm = await self.utterances.get()
            try:
                if self.on_event:
                    self.on_event("runtime_stage", stage="sherpa.transcribe", provider="sherpa",
                                  model=self.stt_model)
                result = await asyncio.to_thread(
                    _post_json,
                    _safe_url(self.stt_url, "/api/transcribe"),
                    {"model": self.stt_model, "sample_rate": 24000,
                     "encoding": "pcm_s16le", "audio_base64": base64.b64encode(pcm).decode("ascii")},
                    self.stt_url,
                )
                if self.on_event:
                    self.on_event("runtime_usage", category="stt", provider="sherpa", model=self.stt_model,
                                  metric="audio_minute", quantity=len(pcm) / 2_880_000)
                text = result.get("text") if isinstance(result, dict) else None
                if not isinstance(text, str) or not text.strip():
                    continue
                self.events.put_nowait(TranscriptFinal(str(uuid.uuid4()), "caller", text.strip()))
                await self.socket.send(json.dumps({
                    "type": "conversation.item.create",
                    "item": {"type": "message", "role": "user",
                             "content": [{"type": "input_text", "text": text.strip()}]},
                }))
                await self.socket.send(json.dumps({
                    "type": "response.create",
                    "response": {"modalities": ["text"] if self.use_chiefvoice_tts else ["audio"]},
                }))
            except asyncio.CancelledError:
                raise
            except ProtocolError as exc:
                self.events.put_nowait(exc)
            except Exception as exc:
                self.events.put_nowait(ProtocolError("stt_transcription_failed"))
            finally:
                self.utterances.task_done()

    async def _reader(self) -> None:
        try:
            while True:
                self.events.put_nowait(await self._read_socket())
        except asyncio.CancelledError:
            raise
        except Exception:
            self.events.put_nowait(ProtocolError("runtime_disconnected"))

    async def receive(self) -> AgentStarted | AgentAudio | AgentDone | CallerStarted | TranscriptFinal:
        while True:
            if self.pending_audio:
                response_id, pcm = self.pending_audio.popleft()
                await asyncio.sleep(0.015)
                return AgentAudio(response_id, pcm)
            event = await self.events.get()
            if isinstance(event, ProtocolError):
                raise event
            if isinstance(event, (AgentStarted, AgentAudio, AgentDone, CallerStarted, TranscriptFinal)):
                return event
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "input_audio_buffer.speech_started":
                return CallerStarted()
            if kind in {"conversation.item.input_audio_transcription.completed", "response.output_audio_transcript.done"}:
                text = event.get("transcript")
                identity = event.get("item_id") or event.get("event_id") or str(uuid.uuid4())
                if isinstance(text, str) and text.strip():
                    response_id = event.get("response_id")
                    if (kind == "response.output_audio_transcript.done" and not self.use_chiefvoice_tts
                            and self.on_event and isinstance(self.tts_provider, str)):
                        self._emit_tts_usage(str(response_id or identity), text)
                    return TranscriptFinal(str(identity), "caller" if kind.startswith("conversation.") else "assistant", text)
            if kind in {"response.created", "response.done"}:
                response = event.get("response")
                response_id = response.get("id") if isinstance(response, dict) else None
                if not isinstance(response_id, str):
                    raise ProtocolError("invalid_runtime_response_status")
                if kind == "response.created":
                    self.text_by_response[response_id] = ""
                    return AgentStarted(response_id)
                usage = response.get("usage") if isinstance(response, dict) else None
                if self.on_event:
                    usage = usage if isinstance(usage, dict) else {}
                    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
                    output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
                    if isinstance(input_tokens, int) and not isinstance(input_tokens, bool) and input_tokens >= 0:
                        self.on_event("runtime_usage", category="llm", provider=self.llm_provider,
                                      model=self.llm_model, metric="input_tokens_1m", quantity=input_tokens)
                    else:
                        self.on_event("runtime_usage_unavailable", category="llm", provider=self.llm_provider,
                                      model=self.llm_model, metric="input_tokens_1m")
                    if isinstance(output_tokens, int) and not isinstance(output_tokens, bool) and output_tokens >= 0:
                        self.on_event("runtime_usage", category="llm", provider=self.llm_provider,
                                      model=self.llm_model, metric="output_tokens_1m", quantity=output_tokens)
                    else:
                        self.on_event("runtime_usage_unavailable", category="llm", provider=self.llm_provider,
                                      model=self.llm_model, metric="output_tokens_1m")
                self.text_by_response.pop(response_id, None)
                return AgentDone(response_id, str(response.get("status", "unknown")))
            if kind == "response.output_text.delta":
                response_id = event.get("response_id")
                delta = event.get("delta")
                if isinstance(response_id, str) and isinstance(delta, str):
                    self.text_by_response[response_id] = self.text_by_response.get(response_id, "") + delta
                continue
            if kind == "response.output_text.done":
                response_id = event.get("response_id")
                text = event.get("text")
                if not isinstance(response_id, str):
                    continue
                if not isinstance(text, str) or not text.strip():
                    text = self.text_by_response.get(response_id, "")
                if text.strip():
                    if self.use_chiefvoice_tts:
                        self.events.put_nowait(TranscriptFinal(
                            str(uuid.uuid4()), "assistant", text.strip(), response_id=response_id,
                        ))
                        if self.on_event:
                            self.on_event("runtime_stage", stage="chiefvoice.synthesize", provider="chiefvoice",
                                          model=self.tts_model)
                        audio = await asyncio.to_thread(
                            _get_wav, _safe_url(self.tts_url, "/api/tts"),
                            {"model": self.tts_model, "text": text.strip()[:1000],
                             "language": _tts_language(text, self.languages),
                             "voice": self.tts_voice, "speed": 1.0}, self.tts_url,
                        )
                        if self.on_event:
                            self.on_event("runtime_usage", category="tts", provider="chiefvoice",
                                          model=self.tts_model, metric="characters_1000",
                                          quantity=len(text.strip()[:1000]) / 1000)
                        try:
                            with wave.open(BytesIO(audio), "rb") as wav:
                                if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != 24000:
                                    raise ProtocolError("tts_audio_format_unsupported")
                                pcm = wav.readframes(wav.getnframes())
                        except (wave.Error, EOFError) as exc:
                            raise ProtocolError("tts_audio_format_unsupported") from exc
                        for offset in range(0, len(pcm), _TTS_FRAME_BYTES):
                            frame = pcm[offset:offset + _TTS_FRAME_BYTES]
                            if len(frame) < _TTS_FRAME_BYTES:
                                frame += b"\x00" * (_TTS_FRAME_BYTES - len(frame))
                            self.pending_audio.append((response_id, frame))
                    else:
                        self._emit_tts_usage(response_id, text)
                    self.text_by_response[response_id] = text.strip()
                continue
            if kind == "response.output_audio.delta" and not self.use_chiefvoice_tts:
                response_id = event.get("response_id")
                delta = event.get("delta")
                if not isinstance(response_id, str) or not isinstance(delta, str):
                    raise ProtocolError("invalid_runtime_audio")
                try:
                    pcm = base64.b64decode(delta, validate=True)
                except ValueError as exc:
                    raise ProtocolError("invalid_runtime_audio") from exc
                if pcm and len(pcm) % 2 == 0:
                    return AgentAudio(response_id, pcm)
            if kind == "error":
                raise ProtocolError("runtime_reported_error")

    async def _read_socket(self) -> dict:
        try:
            event = json.loads(await self.socket.recv())
        except ConnectionClosed as exc:
            raise ProtocolError("runtime_disconnected") from exc
        except (ValueError, TypeError) as exc:
            raise ProtocolError("invalid_runtime_event") from exc
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise ProtocolError("invalid_runtime_event")
        return event

    def _emit_tts_usage(self, response_id: str, text: str) -> None:
        if response_id in self.tts_metered_responses or not text.strip() or not self.on_event:
            return
        self.tts_metered_responses.add(response_id)
        self.on_event("runtime_usage", category="tts", provider=self.tts_provider, model=self.tts_model,
                      metric="characters_1000", quantity=len(text.strip()) / 1000)

    async def aclose(self) -> None:
        for task in (self.reader_task, self.stt_task):
            if task:
                task.cancel()
        await asyncio.gather(*(task for task in (self.reader_task, self.stt_task) if task), return_exceptions=True)
