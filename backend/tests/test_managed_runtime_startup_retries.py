"""Managed STT and TTS startup retries are bounded and provider-specific."""

import unittest
from unittest.mock import AsyncMock, patch

from voice_platform.contracts import ProtocolError
from voice_platform.managed_runtime import ManagedRealtimeRuntime


class ManagedRuntimeStartupRetryTests(unittest.IsolatedAsyncioTestCase):
    def make_runtime(self):
        events = []
        runtime = ManagedRealtimeRuntime(
            profile={}, llm_credentials={}, stt_credentials={}, tts_credentials={},
            stt_url="https://stt.example", tts_url="https://tts.example",
            on_event=lambda event, **fields: events.append((event, fields)),
        )
        return runtime, events

    async def test_managed_stage_retries_then_succeeds(self):
        runtime, events = self.make_runtime()
        calls = 0

        async def stage(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ProtocolError("speech_service_request_failed")
            return "ready"

        runtime._run_stage = stage
        with patch("voice_platform.managed_runtime.asyncio.sleep", new=AsyncMock()):
            result = await runtime._run_managed_startup_stage(
                "sherpa.ready_check", "sherpa", "model", lambda: None,
            )

        self.assertEqual(result, "ready")
        self.assertEqual(calls, 2)
        retry_events = [event for event, _ in events if event == "runtime_stage_retry"]
        self.assertEqual(len(retry_events), 1)

    async def test_managed_stage_stops_after_retry_budget(self):
        runtime, events = self.make_runtime()
        calls = 0

        async def stage(*args, **kwargs):
            nonlocal calls
            calls += 1
            raise ProtocolError("speech_service_request_failed")

        runtime._run_stage = stage
        with patch("voice_platform.managed_runtime.asyncio.sleep", new=AsyncMock()):
            with self.assertRaises(ProtocolError):
                await runtime._run_managed_startup_stage(
                    "chiefvoice.synthesize", "chiefvoice", "model", lambda: None,
                )

        self.assertEqual(calls, 3)
        self.assertEqual(sum(event == "runtime_stage_retry" for event, _ in events), 2)
        self.assertEqual(sum(event == "runtime_stage_retry_exhausted" for event, _ in events), 1)

    async def test_external_stage_is_not_retried(self):
        runtime, events = self.make_runtime()
        calls = 0

        async def stage(*args, **kwargs):
            nonlocal calls
            calls += 1
            raise ProtocolError("external_provider_unavailable")

        runtime._run_stage = stage
        with self.assertRaises(ProtocolError):
            await runtime._run_managed_startup_stage("llm.generate", "gcp", "model", lambda: None)

        self.assertEqual(calls, 1)
        self.assertFalse(any(event.startswith("runtime_stage_retry") for event, _ in events))


if __name__ == "__main__":
    unittest.main()
