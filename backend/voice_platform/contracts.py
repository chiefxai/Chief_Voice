"""Audio contracts shared by channel and agent adapters."""

from dataclasses import dataclass
from typing import Protocol

# The bridge carries signed mono PCM16 at 24 kHz, little endian.
BYTES_PER_MS = 48
FRAME_BYTES = BYTES_PER_MS * 20


class MediaClosed(Exception):
    pass


class ProtocolError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class CallerAudio:
    pcm: bytes


@dataclass(frozen=True, slots=True)
class PlaybackMark:
    name: str


@dataclass(frozen=True, slots=True)
class AudioCleared:
    pass


@dataclass(frozen=True, slots=True)
class AgentAudio:
    response_id: str
    pcm: bytes


@dataclass(frozen=True, slots=True)
class AgentStarted:
    response_id: str


@dataclass(frozen=True, slots=True)
class AgentDone:
    response_id: str
    status: str


@dataclass(frozen=True, slots=True)
class EndCallRequested:
    response_id: str


@dataclass(frozen=True, slots=True)
class CallerStarted:
    pass


@dataclass(frozen=True, slots=True)
class TranscriptFinal:
    event_id: str
    speaker: str
    text: str
    item_id: str | None = None
    response_id: str | None = None


class MediaAdapter(Protocol):
    async def receive(self) -> CallerAudio | PlaybackMark | AudioCleared: ...
    async def send_audio(self, pcm: bytes) -> None: ...
    async def checkpoint(self, name: str) -> None: ...
    async def clear(self) -> None: ...


class RuntimeAdapter(Protocol):
    async def configure(self, instructions: str) -> None: ...
    async def receive(self) -> AgentStarted | AgentAudio | AgentDone | EndCallRequested | CallerStarted | TranscriptFinal: ...
    async def send_audio(self, pcm: bytes) -> None: ...
