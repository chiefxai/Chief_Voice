"""Persist sparse final transcript events without waiting in the audio reader."""

import asyncio

from .contracts import TranscriptFinal
from .postcall import PostCallStore


class TranscriptCapture:
    def __init__(self, store: PostCallStore, customer_id: str, session_id: str):
        self.store = store
        self.customer_id = customer_id
        self.session_id = session_id
        self.queue: asyncio.Queue[TranscriptFinal | None] = asyncio.Queue(maxsize=128)
        self.failure: str | None = None
        self.worker = asyncio.create_task(self._run())

    def capture(self, event: TranscriptFinal) -> None:
        if self.failure:
            return
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            self.failure = "transcript_queue_full"

    async def _run(self) -> None:
        while True:
            event = await self.queue.get()
            if event is None:
                return
            try:
                await asyncio.to_thread(
                    self.store.append_transcript, self.customer_id, self.session_id,
                    event.event_id, event.speaker, event.text, event.item_id, event.response_id,
                )
            except Exception:
                self.failure = "transcript_storage_error"
                return

    async def finish(self) -> str | None:
        if not self.worker.done():
            enqueue = asyncio.create_task(self.queue.put(None))
            try:
                await asyncio.wait({enqueue, self.worker}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                if not enqueue.done():
                    enqueue.cancel()
                    await asyncio.gather(enqueue, return_exceptions=True)
        await self.worker
        return self.failure
