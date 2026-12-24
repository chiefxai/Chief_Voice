"""Customer-scoped call notifications with Redis fanout across Cloud Run services."""

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect
from .telemetry import count, extract_link, span


class LiveEvents:
    """Fan out refresh hints locally and across API/media processes through Redis."""

    def __init__(self, redis_url: str | None = None, namespace: str = "voice-platform") -> None:
        self.subscribers: dict[str, set[asyncio.Queue]] = {}
        self.seen: OrderedDict[tuple[str, str], None] = OrderedDict()
        self.client = None
        self.pubsub = None
        self.listener: asyncio.Task | None = None
        self.channel = f"{namespace}:live-events"
        if redis_url:
            try:
                import redis
            except ImportError as exc:  # pragma: no cover - selected only with Redis configured
                raise RuntimeError("Install redis to use cross-service live events") from exc
            self.client = redis.Redis.from_url(
                redis_url, decode_responses=True, socket_connect_timeout=2,
                socket_timeout=2, health_check_interval=30,
            )

    async def start(self) -> None:
        if self.client is None or self.listener is not None:
            return
        self.pubsub = self.client.pubsub()
        await asyncio.to_thread(self.pubsub.subscribe, self.channel)
        self.listener = asyncio.create_task(self._listen())

    async def close(self) -> None:
        if self.listener is not None:
            self.listener.cancel()
            await asyncio.gather(self.listener, return_exceptions=True)
            self.listener = None
        if self.pubsub is not None:
            await asyncio.to_thread(self.pubsub.close)
            self.pubsub = None
        if self.client is not None:
            await asyncio.to_thread(self.client.close)
            self.client = None

    async def _listen(self) -> None:
        while self.pubsub is not None:
            try:
                message = await asyncio.to_thread(
                    self.pubsub.get_message, ignore_subscribe_messages=True, timeout=1,
                )
                if not message or message.get("type") != "message":
                    continue
                payload = json.loads(message.get("data", ""))
                if (isinstance(payload, dict) and isinstance(payload.get("customer_id"), str)
                        and isinstance(payload.get("event"), dict)):
                    self._dispatch(payload["customer_id"], payload["event"])
            except asyncio.CancelledError:
                raise
            except Exception:
                count("voice.live_events.redis.errors")
                await asyncio.sleep(1)

    @asynccontextmanager
    async def subscribe(self, customer_id: str):
        queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        subscribers = self.subscribers.setdefault(customer_id, set())
        subscribers.add(queue)
        try:
            yield queue
        finally:
            subscribers.discard(queue)
            if not subscribers:
                self.subscribers.pop(customer_id, None)

    def _dispatch(self, customer_id: str, event: dict) -> None:
        key = (event.get("session_id", ""), event.get("type", ""))
        if key in self.seen:
            return
        self.seen[key] = None
        if len(self.seen) > 10000:
            self.seen.popitem(last=False)
        for queue in self.subscribers.get(customer_id, ()):
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait({"type": "resync"})
            else:
                queue.put_nowait(event)

    async def _publish_remote(self, customer_id: str, event: dict) -> None:
        if self.client is None:
            return
        try:
            payload = json.dumps({"customer_id": customer_id, "event": event}, separators=(",", ":"))
            await asyncio.to_thread(self.client.publish, self.channel, payload)
        except Exception:
            count("voice.live_events.redis.errors")

    def publish(self, customer_id: str, kind: str, session_id: str) -> None:
        event = {
            "type": kind, "event_id": str(uuid4()), "session_id": session_id,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        }
        self._dispatch(customer_id, event)
        if self.client is not None:
            try:
                asyncio.get_running_loop().create_task(self._publish_remote(customer_id, event))
            except RuntimeError:
                count("voice.live_events.redis.errors")


async def stream_events(socket: WebSocket, events: LiveEvents, customer_id: str) -> None:
    await socket.accept()
    link = None
    try:
        initial = await asyncio.wait_for(socket.receive(), timeout=0.15)
    except TimeoutError:
        initial = None
    except (WebSocketDisconnect, OSError):
        return
    if initial and initial.get("type") == "websocket.disconnect":
        return
    if initial and initial.get("type") == "websocket.receive" and initial.get("bytes") is None:
        control = initial.get("text")
        if isinstance(control, str) and len(control) <= 1024:
            try:
                message = json.loads(control)
            except (ValueError, RecursionError):
                message = None
            if (isinstance(message, dict) and message.get("type") == "trace_context"
                    and set(message) <= {"type", "traceparent", "tracestate"}
                    and isinstance(message.get("traceparent"), str)
                    and isinstance(message.get("tracestate", ""), str)):
                link = extract_link(message["traceparent"], message.get("tracestate", ""))

    count("voice.websocket.connections", attributes={"voice.websocket.type": "events", "voice.outcome": "connected"})
    with span("voice.websocket.events", {"voice.websocket.type": "events"}, links=[link] if link else None):
        async with events.subscribe(customer_id) as queue:
            async def send_events():
                await socket.send_json({"type": "ready"})
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=20)
                    except TimeoutError:
                        event = {"type": "heartbeat"}
                    await socket.send_json(event)

            async def watch_disconnect():
                while True:
                    message = await socket.receive()
                    if message["type"] == "websocket.disconnect":
                        return

            tasks = {asyncio.create_task(send_events()), asyncio.create_task(watch_disconnect())}
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            except (WebSocketDisconnect, OSError, RuntimeError):
                pass
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                count("voice.websocket.connections", attributes={"voice.websocket.type": "events", "voice.outcome": "closed"})
