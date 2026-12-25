"""Live audio transport for authenticated browser and mobile WebSocket clients.

Both sides send binary frames of raw signed little-endian PCM16 audio, mono
at 24 kHz. Frames must contain whole samples and at most 250 ms of audio.
There are no WAV headers or Base64 wrappers. Clients should send roughly
20 ms of audio per message for low latency.

The server can also send JSON text messages:
    {"type": "ready"}
    {"type": "checkpoint", "name": "<opaque checkpoint>"}
    {"type": "clear"}

The client must acknowledge with these JSON text messages:
    {"type": "checkpoint_reached", "name": "<same checkpoint>"}
    {"type": "audio_cleared"}

A checkpoint is acknowledged only when playback reaches the marked boundary,
not when the audio is received. On clear, the client stops and discards
buffered playback, then acknowledges it. Discarded checkpoints are not
acknowledged. The session endpoint owns authorization and socket acceptance.
"""

import json
import asyncio
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect

from .contracts import BYTES_PER_MS, AudioCleared, CallerAudio, MediaClosed, PlaybackMark, ProtocolError
from .telemetry import extract_link

MAX_AUDIO_BYTES = 250 * BYTES_PER_MS
MAX_CONTROL_CHARS = 1024
MAX_CHECKPOINT_CHARS = 128


def _validate_pcm(pcm: bytes) -> None:
    if not pcm or len(pcm) > MAX_AUDIO_BYTES or len(pcm) % 2:
        raise ProtocolError("direct_invalid_audio_frame_size")


def _checkpoint_name(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_CHECKPOINT_CHARS:
        raise ProtocolError("direct_invalid_checkpoint_name")
    return value


class DirectMedia:
    """Provider-neutral WebSocket implementation of the media adapter."""

    def __init__(self, socket: WebSocket):
        self.socket = socket
        self._pending_message: dict[str, Any] | None = None
        self.trace_link = None

    async def prepare_trace_context(self) -> None:
        """Read an optional first W3C context frame without trusting it as parent.

        Older browser/mobile clients can send audio immediately. Preserve that
        first message in `_pending_message`; context is only a link and never
        changes the server trace's parent or baggage.
        """
        if self._pending_message is not None or self.trace_link is not None:
            return
        try:
            message = await asyncio.wait_for(self.socket.receive(), timeout=0.15)
        except TimeoutError:
            return
        except (OSError, WebSocketDisconnect) as exc:
            raise MediaClosed("direct_media_disconnected") from exc
        if message.get("type") == "websocket.disconnect":
            raise MediaClosed("direct_media_disconnected")
        control = message.get("text")
        if message.get("type") == "websocket.receive" and message.get("bytes") is None and isinstance(control, str) and len(control) <= MAX_CONTROL_CHARS:
            try:
                event = json.loads(control)
            except (ValueError, RecursionError):
                event = None
            if isinstance(event, dict) and event.get("type") == "trace_context":
                traceparent = event.get("traceparent")
                tracestate = event.get("tracestate", "")
                if (set(event) <= {"type", "traceparent", "tracestate"}
                        and isinstance(traceparent, str) and isinstance(tracestate, str)
                        and len(traceparent) <= 128 and len(tracestate) <= 512):
                    self.trace_link = extract_link(traceparent, tracestate)
                return
        self._pending_message = message

    async def receive(self) -> CallerAudio | PlaybackMark | AudioCleared:
        while True:
            try:
                message = self._pending_message if self._pending_message is not None else await self.socket.receive()
                self._pending_message = None
            except (OSError, WebSocketDisconnect) as exc:
                raise MediaClosed("direct_media_disconnected") from exc
            if message.get("type") == "websocket.disconnect":
                raise MediaClosed("direct_media_disconnected")
            control = message.get("text")
            if message.get("type") == "websocket.receive" and message.get("bytes") is None and isinstance(control, str):
                try:
                    possible_context = json.loads(control)
                except (ValueError, RecursionError):
                    possible_context = None
                if isinstance(possible_context, dict) and possible_context.get("type") == "trace_context":
                    traceparent = possible_context.get("traceparent")
                    tracestate = possible_context.get("tracestate", "")
                    if (set(possible_context) <= {"type", "traceparent", "tracestate"}
                            and isinstance(traceparent, str) and isinstance(tracestate, str)
                            and len(traceparent) <= 128 and len(tracestate) <= 512):
                        self.trace_link = extract_link(traceparent, tracestate)
                    continue
            break

        if message.get("type") != "websocket.receive":
            raise ProtocolError("direct_invalid_media_message")

        pcm = message.get("bytes")
        control = message.get("text")
        if isinstance(pcm, bytes) and control is None:
            _validate_pcm(pcm)
            return CallerAudio(pcm)
        if pcm is not None or not isinstance(control, str) or len(control) > MAX_CONTROL_CHARS:
            raise ProtocolError("direct_invalid_media_message")

        try:
            event = json.loads(control)
        except (ValueError, RecursionError) as exc:
            raise ProtocolError("direct_invalid_control_message") from exc
        if not isinstance(event, dict):
            raise ProtocolError("direct_invalid_control_message")
        if event.get("type") == "checkpoint_reached":
            return PlaybackMark(_checkpoint_name(event.get("name")))
        if event.get("type") == "audio_cleared":
            return AudioCleared()
        raise ProtocolError("direct_unknown_control_message")

    async def send_audio(self, pcm: bytes) -> None:
        _validate_pcm(pcm)
        try:
            await self.socket.send_bytes(pcm)
        except (OSError, WebSocketDisconnect) as exc:
            raise MediaClosed("direct_media_disconnected") from exc

    async def checkpoint(self, name: str) -> None:
        await self._send_control({"type": "checkpoint", "name": _checkpoint_name(name)})

    async def clear(self) -> None:
        await self._send_control({"type": "clear"})

    async def send_ready(self) -> None:
        """Tell the client the configured runtime pipeline can accept live audio."""
        await self._send_control({"type": "ready"})

    async def _send_control(self, message: dict[str, str]) -> None:
        try:
            await self.socket.send_json(message)
        except (OSError, WebSocketDisconnect) as exc:
            raise MediaClosed("direct_media_disconnected") from exc
