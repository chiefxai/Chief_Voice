"""Capture the two directions of bridge audio without writing on the media loop."""

import asyncio
import os
import tempfile
import wave
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

SAMPLE_RATE = 24_000
GAP_SAMPLES = SAMPLE_RATE * 60 // 1000
BLOCK_SAMPLES = 8192
CAPTURE_BATCH_SAMPLES = SAMPLE_RATE // 10
CAPTURE_BATCH_BYTES = CAPTURE_BATCH_SAMPLES * 2


def recording_path(directory: Path, session_id: str) -> Path:
    return directory / f"{UUID(session_id)}.wav"


class _StereoWriter:
    def __init__(self, tracks: tuple[BinaryIO, BinaryIO], max_frames: int):
        self.tracks = tracks
        self.max_frames = min(max_frames, (2**32 - 100) // 4)
        self.positions = [0, 0]

    def add(self, samples: list[tuple[int, int, bytes]]) -> None:
        for channel, position, pcm in samples:
            previous = self.positions[channel]
            if position - previous <= GAP_SAMPLES and previous:
                position = previous
            position = max(position, previous)
            end = position + len(pcm) // 2
            if end > self.max_frames:
                raise ValueError("capture_length_limit")
            track = self.tracks[channel]
            track.seek(position * 2)
            track.write(pcm)
            self.positions[channel] = end

    def publish(self, destination: Path) -> int:
        frames = max(self.positions)
        if frames == 0:
            return 0
        fd, temp = tempfile.mkstemp(dir=destination.parent, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as output, wave.open(output, "wb") as wav:
                wav.setparams((2, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
                for track in self.tracks:
                    track.seek(0)
                for start in range(0, frames, BLOCK_SAMPLES):
                    length = min(BLOCK_SAMPLES, frames - start)
                    size = length * 2
                    left, right = (track.read(size).ljust(size, b"\x00") for track in self.tracks)
                    stereo = bytearray(length * 4)
                    stereo[0::4], stereo[1::4] = left[0::2], left[1::2]
                    stereo[2::4], stereo[3::4] = right[0::2], right[1::2]
                    wav.writeframesraw(stereo)
            os.replace(temp, destination)
        finally:
            Path(temp).unlink(missing_ok=True)
        return max(1, frames * 1000 // SAMPLE_RATE)


class PlatformRecording:
    def __init__(self, destination: Path, max_seconds: int):
        self.destination = destination
        self.max_frames = (max_seconds + 10) * SAMPLE_RATE
        self.loop = asyncio.get_running_loop()
        self.started = self.loop.time()
        self.queue: asyncio.Queue[tuple[int, int, bytes] | None] = asyncio.Queue(maxsize=100)
        self.failure: str | None = None
        self.pending_pcm = [bytearray(), bytearray()]
        self.pending_positions: list[int | None] = [None, None]
        self.worker = asyncio.create_task(self._run())

    def capture(self, direction: str, pcm: bytes) -> None:
        if self.failure is not None:
            return
        inbound = direction == "caller"
        channel = 0 if inbound else 1
        position = round((self.loop.time() - self.started) * SAMPLE_RATE)
        if inbound:
            position = max(0, position - len(pcm) // 2)
        pending = self.pending_pcm[channel]
        pending_position = self.pending_positions[channel]
        if pending and pending_position is not None:
            pending_end = pending_position + len(pending) // 2
            if position - pending_end > GAP_SAMPLES:
                self._flush_pending(channel)
                if self.failure is not None:
                    return
                pending_position = None
        if not pending:
            self.pending_positions[channel] = position
        pending.extend(pcm)
        while len(pending) >= CAPTURE_BATCH_BYTES and self.failure is None:
            batch = bytes(pending[:CAPTURE_BATCH_BYTES])
            self._enqueue(channel, self.pending_positions[channel], batch)
            del pending[:CAPTURE_BATCH_BYTES]
            if self.pending_positions[channel] is not None:
                self.pending_positions[channel] += CAPTURE_BATCH_SAMPLES
        if not pending:
            self.pending_positions[channel] = None

    def _enqueue(self, channel: int, position: int | None, pcm: bytes) -> None:
        if position is None:
            return
        try:
            self.queue.put_nowait((channel, position, pcm))
        except asyncio.QueueFull:
            self.failure = "capture_queue_full"

    def _flush_pending(self, channel: int) -> None:
        pending = self.pending_pcm[channel]
        if pending:
            self._enqueue(channel, self.pending_positions[channel], bytes(pending))
            pending.clear()
            self.pending_positions[channel] = None

    async def finish(self) -> tuple[int | None, str | None]:
        # Only the producer closes the queue, after both media directions stop.
        if self.failure is None:
            self._flush_pending(0)
            self._flush_pending(1)
        if not self.worker.done():
            enqueue = asyncio.create_task(self.queue.put(None))
            try:
                await asyncio.wait({enqueue, self.worker}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                if not enqueue.done():
                    enqueue.cancel()
                    await asyncio.gather(enqueue, return_exceptions=True)
        return await self.worker

    async def _run(self) -> tuple[int | None, str | None]:
        try:
            with (
                tempfile.TemporaryFile(dir=self.destination.parent) as left,
                tempfile.TemporaryFile(dir=self.destination.parent) as right,
            ):
                writer = _StereoWriter((left, right), self.max_frames)
                done = False
                while not done and self.failure is None:
                    item = await self.queue.get()
                    batch = []
                    while item is not None:
                        batch.append(item)
                        if len(batch) == 32 or self.queue.empty():
                            break
                        item = self.queue.get_nowait()
                    done = item is None
                    if batch:
                        await asyncio.to_thread(writer.add, batch)
                if self.failure is not None:
                    return None, self.failure
                duration = await asyncio.to_thread(writer.publish, self.destination)
                return (duration, None) if duration else (None, "no_audio_captured")
        except (OSError, ValueError, wave.Error):
            self.failure = "capture_storage_error"
            return None, self.failure
