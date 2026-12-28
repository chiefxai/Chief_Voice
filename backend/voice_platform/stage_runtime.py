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
from collections.abc import Callable
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from .contracts import AgentAudio, AgentDone, AgentStarted, CallerStarted, ProtocolError, TranscriptFinal
from .speech_adapters import stt_adapter, synthesize_with_text_recovery, tts_adapter
from .stage_providers import (
    agent_model_languages, language_codes, select_tts_language, stage_model_languages,
    tts_recovery_text, unsupported_text_scripts,
)


_SILENCE_FRAMES = 40  # 800 ms at 20 ms per frame for responsive turn completion.
_PRE_ROLL_FRAMES = 10
_MAX_UTTERANCE_FRAMES = 750  # 15 seconds
_FRAME_BYTES = 960  # 20 ms, mono PCM16 at 24 kHz
_TTS_FRAME_BYTES = 960


def _pcm_rms(pcm: bytes) -> float:
    samples = struct.unpack("<" + "h" * (len(pcm) // 2), pcm)
    if not samples:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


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
        tts_model_languages: tuple[str, ...] | None = None,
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
        self.languages = language_codes(language)
        model_languages = (tts_model_languages if tts_model_languages is not None else
                           stage_model_languages("tts", tts_provider, tts_model))
        self.tts_languages = agent_model_languages(model_languages,
                                                   self.languages)
        self.stt_provider = "sherpa"
        self.use_sherpa = use_sherpa
        self.use_chiefvoice_tts = use_chiefvoice_tts
        self.stt_adapter = stt_adapter("sherpa") if use_sherpa else None
        self.tts_adapter = tts_adapter(tts_provider) if use_chiefvoice_tts else None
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
        if self.use_chiefvoice_tts:
            if not self.tts_languages:
                raise ProtocolError("runtime_tts_model_capabilities_unavailable")
            instructions = (
                instructions.rstrip() +
                "\n\nSpeech output rule: use only a language and writing system accepted by the selected TTS model. "
                "Use only the listed model languages in their native writing systems. Do not mix in an "
                "unsupported language or writing system."
            )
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
                            "silence_duration_ms": 800,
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
                    self.on_event("runtime_stage", stage=f"{self.stt_provider}.transcribe", provider=self.stt_provider,
                                  model=self.stt_model)
                if self.stt_adapter is None:
                    raise ProtocolError("runtime_stt_adapter_unavailable")
                text = await asyncio.to_thread(
                    self.stt_adapter.transcribe, pcm=pcm, model=self.stt_model,
                    service_url=self.stt_url, credentials={},
                )
                if self.on_event:
                    self.on_event("runtime_usage", category="stt", provider=self.stt_provider, model=self.stt_model,
                                  metric="audio_minute", quantity=len(pcm) / 2_880_000)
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
                        if self.tts_adapter is None:
                            raise ProtocolError("runtime_tts_adapter_unavailable")
                        if not self.tts_languages:
                            raise ProtocolError("runtime_tts_model_capabilities_unavailable")
                        spoken_text = text.strip()
                        if unsupported_text_scripts(spoken_text, self.tts_languages):
                            spoken_text = tts_recovery_text(self.tts_languages) or ""
                            if not spoken_text:
                                raise ProtocolError("runtime_tts_output_language_unsupported")
                            if self.on_event:
                                self.on_event("runtime_tts_language_recovery", provider=self.tts_provider,
                                              model=self.tts_model, outcome="fallback")
                        async def synthesize_candidate(candidate: str) -> bytes:
                            if self.on_event:
                                self.on_event(
                                    "runtime_stage", stage=f"{self.tts_provider}.synthesize",
                                    provider=self.tts_provider, model=self.tts_model,
                                )
                            return await asyncio.to_thread(
                                self.tts_adapter.synthesize, text=candidate[:1000], model=self.tts_model,
                                language=select_tts_language(candidate, self.tts_languages), voice=self.tts_voice,
                                service_url=self.tts_url, credentials={},
                            )

                        def report_tts_recovery() -> None:
                            if self.on_event:
                                self.on_event(
                                    "runtime_tts_provider_recovery", provider=self.tts_provider,
                                    model=self.tts_model, cause="provider_rejected_text", outcome="fallback",
                                )

                        pcm, spoken_text, _ = await synthesize_with_text_recovery(
                            spoken_text[:1000], tts_recovery_text(self.tts_languages),
                            synthesize_candidate, on_recovery=report_tts_recovery,
                        )
                        if self.on_event:
                            self.on_event("runtime_usage", category="tts", provider=self.tts_provider,
                                          model=self.tts_model, metric="characters_1000",
                                          quantity=len(spoken_text[:1000]) / 1000)
                        self.events.put_nowait(TranscriptFinal(
                            str(uuid.uuid4()), "assistant", spoken_text, response_id=response_id,
                        ))
                        for offset in range(0, len(pcm), _TTS_FRAME_BYTES):
                            frame = pcm[offset:offset + _TTS_FRAME_BYTES]
                            if len(frame) < _TTS_FRAME_BYTES:
                                frame += b"\x00" * (_TTS_FRAME_BYTES - len(frame))
                            self.pending_audio.append((response_id, frame))
                    else:
                        self._emit_tts_usage(response_id, text)
                    self.text_by_response[response_id] = spoken_text if self.use_chiefvoice_tts else text.strip()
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
