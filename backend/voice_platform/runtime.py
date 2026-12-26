"""Hugging Face speech-to-speech Realtime WebSocket adapter."""

import base64
import binascii
import json
from collections import OrderedDict
from collections.abc import Callable

from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from .contracts import AgentAudio, AgentDone, AgentStarted, CallerStarted, ProtocolError, TranscriptFinal


class HuggingFaceRuntime:
    def __init__(self, socket: ClientConnection, on_event: Callable[..., None] | None = None):
        self.socket = socket
        self.on_event = on_event
        self.seen_audio_events: OrderedDict[str, None] = OrderedDict()
        self.duplicate_audio_events = 0

    async def configure(self, instructions: str) -> None:
        pcm = {"type": "audio/pcm", "rate": 24000}
        await self.socket.send(json.dumps({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "instructions": instructions,
                "audio": {
                    "input": {
                        "format": pcm,
                        "turn_detection": {
                            "type": "server_vad",
                            "silence_duration_ms": 5_000,
                            "interrupt_response": True,
                            "create_response": True,
                        },
                    },
                    "output": {"format": pcm},
                },
            },
        }))
        while True:
            if (await self._read())["type"] == "session.updated":
                return

    async def send_audio(self, pcm: bytes) -> None:
        await self.socket.send(json.dumps({
            "type": "input_audio_buffer.append",
            "audio": base64.b64encode(pcm).decode("ascii"),
        }))

    async def receive(self) -> AgentStarted | AgentAudio | AgentDone | CallerStarted | TranscriptFinal:
        while True:
            event = await self._read()
            kind = event["type"]
            if self.on_event and kind in {
                "input_audio_buffer.speech_stopped",
                "conversation.item.input_audio_transcription.completed",
                "conversation.item.input_audio_transcription.failed",
            }:
                self.on_event("runtime_stage", stage=kind)
            if kind == "input_audio_buffer.speech_started":
                # Server VAD already cancels generation. The bridge flushes carrier audio.
                return CallerStarted()
            if kind in {"conversation.item.input_audio_transcription.completed", "response.output_audio_transcript.done"}:
                transcript = event.get("transcript")
                item_id = event.get("item_id")
                response_id = event.get("response_id")
                identity = (
                    f"{kind}:{item_id}:{event.get('content_index', 0)}" if isinstance(item_id, str)
                    else event.get("event_id")
                )
                if isinstance(transcript, str) and transcript and isinstance(identity, str):
                    return TranscriptFinal(
                        identity, "caller" if kind.startswith("conversation.") else "assistant", transcript,
                        item_id if isinstance(item_id, str) else None,
                        response_id if isinstance(response_id, str) else None,
                    )
            if kind in {"response.created", "response.done"}:
                response = event.get("response")
                if not isinstance(response, dict) or not isinstance(response.get("id"), str):
                    raise ProtocolError("invalid_runtime_response_status")
                if kind == "response.created":
                    return AgentStarted(response["id"])
                return AgentDone(response["id"], str(response.get("status", "unknown")))
            if kind == "response.output_audio.delta":
                response_id = event.get("response_id")
                event_id = event.get("event_id")
                if not isinstance(response_id, str):
                    raise ProtocolError("missing_runtime_response_id")
                if isinstance(event_id, str):
                    if event_id in self.seen_audio_events:
                        self.duplicate_audio_events += 1
                        continue
                    self.seen_audio_events[event_id] = None
                    if len(self.seen_audio_events) > 4096:
                        self.seen_audio_events.popitem(last=False)
                try:
                    pcm = base64.b64decode(event["delta"], validate=True)
                except (KeyError, ValueError, TypeError, binascii.Error) as exc:
                    raise ProtocolError("invalid_runtime_audio") from exc
                if len(pcm) % 2:
                    raise ProtocolError("unaligned_runtime_audio")
                if pcm:
                    return AgentAudio(response_id, pcm)

    async def _read(self) -> dict:
        try:
            event = json.loads(await self.socket.recv())
        except ConnectionClosed as exc:
            raise ProtocolError("runtime_disconnected") from exc
        except (ValueError, TypeError) as exc:
            raise ProtocolError("invalid_runtime_event") from exc
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise ProtocolError("invalid_runtime_event")
        if event["type"] == "error":
            # Avoid logging upstream content, which may include customer input.
            raise ProtocolError("runtime_reported_error")
        return event
