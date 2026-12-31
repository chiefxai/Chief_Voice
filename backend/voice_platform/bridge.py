"""Bounded, paced media relay with one owner for interruption decisions."""

import asyncio
import json
import logging
import os
import re
import time
from contextvars import ContextVar
from collections.abc import Callable
from datetime import datetime, timezone
from collections import deque
from dataclasses import dataclass
from uuid import uuid4

from .contracts import (
    BYTES_PER_MS,
    FRAME_BYTES,
    AgentAudio,
    AgentDone,
    AgentStarted,
    AudioCleared,
    CallerAudio,
    EndCallRequested,
    MediaAdapter,
    MediaClosed,
    PlaybackMark,
    ProtocolError,
    RuntimeAdapter,
    TranscriptFinal,
)
from .telemetry import count, current_trace_fields, observe, span

logger = logging.getLogger("voice.bridge")
_PROCESS_INSTANCE_ID = str(uuid4())
_PROCESS_STARTED_AT = datetime.now(timezone.utc)
_PROCESS_STARTED_MONOTONIC = time.monotonic()
_REQUEST_ID: ContextVar[str | None] = ContextVar("voice_request_id", default=None)


def current_request_id() -> str | None:
    return _REQUEST_ID.get()


def set_request_id(value: str | None):
    return _REQUEST_ID.set(value)


def reset_request_id(token: object) -> None:
    _REQUEST_ID.reset(token)

_SAFE_LOG_FIELDS = {
    "session_id", "job_id", "event_no", "attempt", "mcp_server_count", "status", "reason",
    "account_ref", "number_count", "agent_count",
    "error_type", "error_code", "scope", "source", "stage", "model", "provider", "duration_ms", "duration_seconds",
    "bill_duration_seconds", "elapsed_ms", "queue_ms", "gap_ms", "caller_frames_forwarded",
    "agent_frames_sent", "interruptions", "pending_checkpoints", "duplicate_runtime_events",
    "codec", "sample_rate", "channel", "field", "failure", "storage", "outcome",
    "response_id", "active_response_count", "input_duration_ms", "audio_duration_ms",
    "audio_rms", "audio_peak", "audio_clip_samples", "audio_sample_count", "vad_threshold",
    "text_characters", "input_buffer_ms", "incoming_audio_ms", "queued_audio_ms",
    "dropped_audio_ms", "dropped_audio_frames", "queue_depth", "audio_age_ms",
    "instance_id", "service_name", "revision_name", "configuration_name", "service_role",
    "process_started_at", "process_uptime_ms", "startup_duration_ms", "shutdown_duration_ms",
    "request_id", "method", "route", "status_code", "in_flight_requests",
    "peak_in_flight_requests", "model_count",
}
_SAFE_LOG_VALUE = re.compile(r"^[A-Za-z0-9_.:/{}*-]{1,128}$")


def log_event(event: str, **fields: object) -> None:
    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    trace_fields = current_trace_fields()
    safe_fields: dict[str, object] = {}
    for key, value in fields.items():
        if key not in _SAFE_LOG_FIELDS:
            continue
        if isinstance(value, bool) or (isinstance(value, int) and not isinstance(value, bool)):
            safe_fields[key] = value
        elif isinstance(value, float) and value == value and abs(value) < 1e12:
            safe_fields[key] = value
        elif isinstance(value, str) and _SAFE_LOG_VALUE.fullmatch(value):
            safe_fields[key] = value
    trace_id = trace_fields["otel_trace_id"]
    process_context = {
        "instance_id": _PROCESS_INSTANCE_ID,
        "process_started_at": _PROCESS_STARTED_AT.isoformat(timespec="milliseconds"),
        "process_uptime_ms": max(0, round((time.monotonic() - _PROCESS_STARTED_MONOTONIC) * 1000)),
    }
    for field, env_name in (
        ("service_name", "K_SERVICE"),
        ("revision_name", "K_REVISION"),
        ("configuration_name", "K_CONFIGURATION"),
        ("service_role", "VOICE_SERVICE_ROLE"),
    ):
        value = os.getenv(env_name) or (os.getenv("OTEL_SERVICE_NAME") if field == "service_name" else None)
        if value:
            process_context[field] = value
    if current_request_id():
        process_context["request_id"] = current_request_id()
    envelope = {
        "schema_version": 1,
        "event_id": str(uuid4()),
        "event": event,
        "timestamp": timestamp,
        "trace_id": trace_id,
        **trace_fields,
        "source_component": "voice_platform",
        **safe_fields,
        **process_context,
    }
    logger.info(json.dumps(envelope, separators=(",", ":")))


@dataclass(frozen=True, slots=True)
class Outbound:
    response_id: str
    pcm: bytes = b""
    checkpoint: str | None = None
    queued_at: float = 0.0


class Bridge:
    def __init__(
        self,
        session_id: str,
        media: MediaAdapter,
        runtime: RuntimeAdapter,
        *,
        input_buffer_ms: int = 5_000,
        output_buffer_ms: int = 3000,
        capture: Callable[[str, bytes], None] | None = None,
        transcript: Callable[[TranscriptFinal], None] | None = None,
        trace_links: list[object] | None = None,
        channel: str = "unknown",
        provider: str = "unknown",
    ):
        self.session_id = session_id
        self.media = media
        self.runtime = runtime
        self.capture = capture
        self.transcript = transcript
        self.trace_links = trace_links or []
        self.channel = channel
        self.provider = provider
        self.input_limit = input_buffer_ms * BYTES_PER_MS
        self.output_limit = output_buffer_ms * BYTES_PER_MS
        self.inbound: asyncio.Queue[tuple[bytes, float]] = asyncio.Queue(maxsize=512)
        self.outbound: asyncio.Queue[Outbound] = asyncio.Queue(maxsize=512)
        self.input_bytes = 0
        self.output_bytes = 0
        self.max_input_bytes = self.max_output_bytes = 0
        self.input_frames = self.output_frames = self.interruptions = 0
        self.dropped_input_frames = 0
        self.dropped_input_ms = 0
        self.tail = bytearray()
        self.response_id: str | None = None
        self.sent_response_id: str | None = None
        self.closed_responses: deque[str] = deque(maxlen=512)
        self.interrupted_responses: deque[str] = deque(maxlen=512)
        self.event_no = 0
        self.checkpoints: dict[str, float] = {}
        self.checkpoint_acks: dict[str, asyncio.Event] = {}
        self.checkpoint_ack_results: dict[str, bool] = {}
        self.end_call_requested = False
        self.clear_sent: float | None = None
        self.progress: dict[str, float] = {}
        self.clear_ready = asyncio.Event()
        self.clear_ready.set()
        self.writer_lock = asyncio.Lock()
        self.clock = asyncio.get_running_loop().time
        self.started_at = self.clock()
        self.first_caller_frame_at: float | None = None
        self.max_inbound_queue_depth = 0
        self.max_caller_forward_ms = 0.0

    def event(self, name: str, **fields: object) -> None:
        self.event_no += 1
        log_event(name, session_id=self.session_id, event_no=self.event_no, **fields)

    async def run(self) -> str:
        started = self.clock()
        reason_class = "cancelled"
        try:
            with span("voice.media.bridge", {
                "voice.session.id": self.session_id,
                "voice.channel": self.channel,
                "voice.provider": self.provider,
            }, links=self.trace_links):
                result = await self._run()
            reason_class = "completed" if self.end_call_requested else (
                "protocol_error" if result.startswith(("caller_", "agent_", "playback_", "direct_", "vobiz_", "runtime_"))
                else "disconnect" if "closed" in result or "disconnect" in result
                else "cancelled" if "cancel" in result
                else "timeout" if "timeout" in result or "old" in result or "limit" in result
                else "completed"
            )
            return result
        finally:
            elapsed_ms = max(0, (self.clock() - started) * 1000)
            metric_attributes = {"voice.channel": self.channel, "voice.provider": self.provider,
                                 "voice.outcome": reason_class}
            observe("voice.bridge.duration", elapsed_ms, attributes=metric_attributes)
            count("voice.bridge.interruptions", self.interruptions, attributes={
                "voice.channel": self.channel, "voice.provider": self.provider,
            })
            observe("voice.bridge.input_buffer.max", self.max_input_bytes / BYTES_PER_MS, unit="ms",
                    attributes=metric_attributes)
            observe("voice.bridge.output_buffer.max", self.max_output_bytes / BYTES_PER_MS, unit="ms",
                    attributes=metric_attributes)
            count("voice.bridge.duplicate_runtime_events", getattr(self.runtime, "duplicate_audio_events", 0),
                  attributes=metric_attributes)
            count("voice.bridge.sessions", attributes=metric_attributes)

    async def _run(self) -> str:
        tasks = {
            asyncio.create_task(reader())
            for reader in (
                self._read_caller,
                self._forward_caller,
                self._read_agent,
                self._play,
                self._check_acknowledgements,
            )
        }
        reason = "worker_stopped"
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            errors = [task.exception() for task in done]
            fault = next((exc for exc in errors if exc and not isinstance(exc, MediaClosed)), None)
            if fault:
                raise fault
            reason = "media_closed"
        except ProtocolError as exc:
            reason = str(exc)
        except TimeoutError:
            reason = "media_send_timeout"
        except asyncio.CancelledError:
            reason = "bridge_cancelled"
            raise
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.event(
                "bridge_ended",
                reason=reason,
                caller_frames_forwarded=self.input_frames,
                dropped_audio_frames=self.dropped_input_frames,
                dropped_audio_ms=self.dropped_input_ms,
                input_buffer_ms=round(self.max_input_bytes / BYTES_PER_MS),
                agent_frames_sent=self.output_frames,
                interruptions=self.interruptions,
                pending_checkpoints=len(self.checkpoints),
                duplicate_runtime_events=getattr(self.runtime, "duplicate_audio_events", 0),
                queue_depth=self.max_inbound_queue_depth,
                duration_ms=round(self.max_caller_forward_ms),
            )
        return reason

    async def _read_caller(self) -> None:
        while True:
            event = await self.media.receive()
            if isinstance(event, CallerAudio):
                if self.first_caller_frame_at is None:
                    self.first_caller_frame_at = self.clock()
                    elapsed_ms = max(0, round((self.first_caller_frame_at - self.started_at) * 1000))
                    self.event("first_caller_frame_received", elapsed_ms=elapsed_ms)
                    observe("voice.media.first_frame.duration", elapsed_ms, attributes={
                        "voice.channel": self.channel, "voice.audio.direction": "caller_to_agent",
                    })
                if self.capture is not None:
                    self.capture("caller", event.pcm)
                incoming_ms = max(1, round(len(event.pcm) / BYTES_PER_MS))
                if len(event.pcm) > self.input_limit:
                    self._log_dropped_input(len(event.pcm), 1, reason="frame_over_capacity",
                                            incoming_audio_ms=incoming_ms)
                    continue
                dropped_frames = 0
                dropped_bytes = 0
                while self.input_bytes + len(event.pcm) > self.input_limit or self.inbound.full():
                    try:
                        stale_pcm, _ = self.inbound.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    self.input_bytes -= len(stale_pcm)
                    dropped_frames += 1
                    dropped_bytes += len(stale_pcm)
                if dropped_frames:
                    self._log_dropped_input(
                        dropped_bytes, dropped_frames, reason="buffer_capacity",
                        incoming_audio_ms=incoming_ms,
                    )
                self.input_bytes += len(event.pcm)
                self.max_input_bytes = max(self.max_input_bytes, self.input_bytes)
                self.inbound.put_nowait((event.pcm, self.clock()))
                self.max_inbound_queue_depth = max(self.max_inbound_queue_depth, self.inbound.qsize())
            elif isinstance(event, PlaybackMark):
                started = self.checkpoints.pop(event.name, None)
                if started is not None:
                    self.checkpoint_ack_results[event.name] = True
                    self.checkpoint_acks.setdefault(event.name, asyncio.Event()).set()
                    elapsed_ms = max(0, round((self.clock() - started) * 1000))
                    self.event("playback_checkpoint_reached", elapsed_ms=elapsed_ms)
                    observe("voice.playback.ack.duration", elapsed_ms, attributes={
                        "voice.channel": self.channel, "voice.ack_type": "checkpoint",
                    })
                    if event.name == self.sent_response_id:
                        self.sent_response_id = None
            elif isinstance(event, AudioCleared) and self.clear_sent is not None:
                elapsed_ms = max(0, round((self.clock() - self.clear_sent) * 1000))
                self.event("playback_clear_acknowledged", elapsed_ms=elapsed_ms)
                observe("voice.playback.ack.duration", elapsed_ms, attributes={
                    "voice.channel": self.channel, "voice.ack_type": "clear",
                })
                self.clear_sent = None
                self.clear_ready.set()

    async def _forward_caller(self) -> None:
        while True:
            pcm, queued_at = await self.inbound.get()
            self.input_bytes -= len(pcm)
            audio_age_ms = round((self.clock() - queued_at) * 1000)
            if audio_age_ms > self.input_limit / BYTES_PER_MS:
                self._log_dropped_input(len(pcm), 1, reason="stale_frame", audio_age_ms=audio_age_ms)
                continue
            forward_started = self.clock()
            async with asyncio.timeout(1):
                await self.runtime.send_audio(pcm)
            forward_ms = max(0, (self.clock() - forward_started) * 1000)
            self.max_caller_forward_ms = max(self.max_caller_forward_ms, forward_ms)
            observe("voice.bridge.caller_forward.duration", forward_ms, attributes={
                "voice.channel": self.channel, "voice.provider": self.provider,
            })
            self.input_frames += 1
            if self.input_frames == 1:
                self.event("first_caller_audio_forwarded")
                observe("voice.media.first_audio.duration", max(0, (self.clock() - self.started_at) * 1000),
                        attributes={"voice.channel": self.channel, "voice.audio.direction": "caller_to_agent"})

    def _log_dropped_input(self, dropped_bytes: int, dropped_frames: int, *, reason: str,
                           incoming_audio_ms: int | None = None, audio_age_ms: int | None = None) -> None:
        dropped_ms = max(1, round(dropped_bytes / BYTES_PER_MS))
        self.dropped_input_frames += dropped_frames
        self.dropped_input_ms += dropped_ms
        fields: dict[str, object] = {
            "reason": reason,
            "dropped_audio_frames": dropped_frames,
            "dropped_audio_ms": dropped_ms,
            "queued_audio_ms": round(self.input_bytes / BYTES_PER_MS),
            "queue_depth": self.inbound.qsize(),
        }
        if incoming_audio_ms is not None:
            fields["incoming_audio_ms"] = incoming_audio_ms
        if audio_age_ms is not None:
            fields["audio_age_ms"] = audio_age_ms
        self.event("caller_audio_buffer_recovered", **fields)
        count("voice.bridge.input_audio.dropped_frames", dropped_frames, attributes={
            "voice.channel": self.channel, "voice.provider": self.provider,
        })

    async def _read_agent(self) -> None:
        while True:
            event = await self.runtime.receive()
            if isinstance(event, TranscriptFinal):
                if self.transcript is not None:
                    self.transcript(event)
            elif isinstance(event, AgentStarted):
                if event.response_id in self.closed_responses or event.response_id in self.interrupted_responses:
                    self.event("agent_response_start_ignored", response_id=event.response_id,
                               reason="response_already_closed")
                    continue
                if event.response_id in self.progress:
                    self.event("agent_response_start_ignored", response_id=event.response_id,
                               reason="duplicate_active_response_start")
                    continue
                if self.progress:
                    active_response_ids = tuple(self.progress)
                    self.event("agent_response_overlap_recovered", response_id=event.response_id,
                               active_response_count=len(active_response_ids), reason="preempted_by_new_response")
                    await self._interrupt()
                    for active_response_id in active_response_ids:
                        self.progress.pop(active_response_id, None)
                        self.closed_responses.append(active_response_id)
                self.progress[event.response_id] = self.clock()
                self.event("agent_response_started", response_id=event.response_id)
            elif isinstance(event, AgentAudio):
                self._queue_audio(event)
            elif isinstance(event, AgentDone):
                self.progress.pop(event.response_id, None)
                if event.status == "cancelled":
                    if event.response_id in {self.response_id, self.sent_response_id}:
                        await self._interrupt()
                    self.closed_responses.append(event.response_id)
                    self.event("agent_response_ended", response_id=event.response_id, status="cancelled")
                else:
                    self._finish_response(event)
            elif isinstance(event, EndCallRequested):
                self.end_call_requested = True
                self.event("agent_requested_call_end", response_id=event.response_id)
                checkpoint_ack = self.checkpoint_acks.setdefault(event.response_id, asyncio.Event())
                try:
                    await asyncio.wait_for(checkpoint_ack.wait(), timeout=5.5)
                except TimeoutError:
                    self.event("agent_end_call_playback_ack_timed_out", response_id=event.response_id)
                if not self.checkpoint_ack_results.get(event.response_id, False):
                    self.event("agent_end_call_playback_unconfirmed", response_id=event.response_id)
                raise MediaClosed()
            else:
                self.event("caller_speech_started")
                await self._interrupt()

    def _queue_audio(self, event: AgentAudio) -> None:
        if event.response_id in self.closed_responses or event.response_id in self.interrupted_responses:
            return
        self.progress[event.response_id] = self.clock()
        if self.response_id is None:
            self.response_id = event.response_id
            self.event("agent_output_started", response_id=event.response_id)
        if self.response_id != event.response_id:
            raise ProtocolError("overlapping_agent_responses")
        if self.output_bytes + len(self.tail) + len(event.pcm) > self.output_limit:
            raise ProtocolError("agent_audio_buffer_overflow")
        self.tail.extend(event.pcm)
        now = self.clock()
        whole = len(self.tail) // FRAME_BYTES * FRAME_BYTES
        for offset in range(0, whole, FRAME_BYTES):
            pcm = bytes(self.tail[offset : offset + FRAME_BYTES])
            self._enqueue(Outbound(event.response_id, pcm, queued_at=now))
        del self.tail[:whole]

    def _enqueue(self, item: Outbound) -> None:
        if self.outbound.full():
            raise ProtocolError("playback_queue_overflow")
        self.output_bytes += len(item.pcm)
        self.max_output_bytes = max(self.max_output_bytes, self.output_bytes)
        self.outbound.put_nowait(item)

    def _finish_response(self, event: AgentDone) -> None:
        self.progress.pop(event.response_id, None)
        self.closed_responses.append(event.response_id)
        self.event("agent_response_ended", response_id=event.response_id, status=event.status if event.status in {
            "completed", "cancelled", "failed", "incomplete",
        } else "unknown")
        if event.status != "completed":
            raise ProtocolError("agent_response_ended_early")
        if event.response_id != self.response_id:
            return
        now = self.clock()
        if self.tail:
            self._enqueue(Outbound(event.response_id, bytes(self.tail), queued_at=now))
        self._enqueue(Outbound(event.response_id, checkpoint=event.response_id, queued_at=now))
        self.checkpoint_acks.setdefault(event.response_id, asyncio.Event())
        self.tail.clear()
        self.response_id = None

    async def _interrupt(self) -> None:
        if self.response_id is None and self.outbound.empty() and self.sent_response_id is None and self.output_bytes == 0:
            return
        async with self.writer_lock:
            interrupted_response_id = self.response_id or self.sent_response_id
            if self.response_id is not None:
                self.interrupted_responses.append(self.response_id)
            if self.sent_response_id is not None:
                self.interrupted_responses.append(self.sent_response_id)
            while not self.outbound.empty():
                item = self.outbound.get_nowait()
                self.interrupted_responses.append(item.response_id)
                self.output_bytes -= len(item.pcm)
            self.tail.clear()
            self.response_id = None
            self.sent_response_id = None
            self.checkpoints.clear()
            self.interruptions += 1
            self.event("agent_playback_interrupted", response_id=interrupted_response_id,
                       interruptions=self.interruptions)
            if self.clear_sent is None:
                self.clear_sent = self.clock()
                self.clear_ready.clear()
                async with asyncio.timeout(1):
                    await self.media.clear()
                self.event("playback_clear_requested")

    async def _play(self) -> None:
        next_send = 0.0
        previous_response = None
        paced_generation = 0
        while True:
            item = await self.outbound.get()
            # The writer can be sleeping with a frame removed from the queue. A
            # separate generation counter fences that frame when the caller barges in.
            generation = self.interruptions
            if generation != paced_generation:
                next_send = 0.0
                paced_generation = generation
            if item.pcm:
                await asyncio.sleep(max(0, next_send - self.clock()))
            await self.clear_ready.wait()
            async with self.writer_lock:
                self.output_bytes -= len(item.pcm)
                if generation != self.interruptions or item.response_id in self.interrupted_responses:
                    continue
                if (self.clock() - item.queued_at) * 1000 > self.output_limit / BYTES_PER_MS:
                    raise ProtocolError("agent_audio_too_old")
                started = self.clock()
                async with asyncio.timeout(1):
                    if item.checkpoint is not None:
                        self.checkpoints[item.checkpoint] = started
                        await self.media.checkpoint(item.checkpoint)
                    else:
                        if item.response_id == previous_response and next_send and started - next_send > 0.06:
                            gap_ms = max(0, round((started - next_send) * 1000))
                            self.event("playback_pacing_gap", gap_ms=gap_ms)
                            count("voice.playback.pacing_gaps", attributes={"voice.channel": self.channel})
                            observe("voice.playback.pacing_gap.duration", gap_ms,
                                    attributes={"voice.channel": self.channel})
                        self.sent_response_id = item.response_id
                        await self.media.send_audio(item.pcm)
                        if self.capture is not None:
                            self.capture("agent", item.pcm)
                        self.output_frames += 1
                        if item.response_id != previous_response:
                            self.event("first_agent_audio_sent", response_id=item.response_id,
                                       queue_ms=round((started - item.queued_at) * 1000))
                            observe("voice.media.first_audio.duration", max(0, (started - self.started_at) * 1000),
                                    attributes={"voice.channel": self.channel,
                                                "voice.audio.direction": "agent_to_caller"})
                            previous_response = item.response_id
                        next_send = started + len(item.pcm) / (1000 * BYTES_PER_MS)

    async def _check_acknowledgements(self) -> None:
        while True:
            await asyncio.sleep(0.2)
            now = self.clock()
            if any(now - last_progress > 20 for last_progress in self.progress.values()):
                raise ProtocolError("agent_audio_progress_timed_out")
            if self.clear_sent is not None and now - self.clear_sent > 2:
                self.event("playback_clear_timed_out")
                count("voice.playback.ack_timeouts", attributes={"voice.channel": self.channel,
                                                                  "voice.ack_type": "clear"})
                raise ProtocolError("playback_clear_timed_out")
            for name, started in list(self.checkpoints.items()):
                if now - started > 5:
                    self.checkpoints.pop(name, None)
                    self.checkpoint_ack_results[name] = False
                    self.checkpoint_acks.setdefault(name, asyncio.Event()).set()
                    self.event("playback_checkpoint_timed_out")
                    count("voice.playback.ack_timeouts", attributes={"voice.channel": self.channel,
                                                                      "voice.ack_type": "checkpoint"})
