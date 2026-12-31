"""Keep realtime LLM requests tuned for brief spoken replies."""

import unittest
from unittest.mock import AsyncMock, Mock
from unittest.mock import patch

from voice_platform.managed_runtime import _vertex_completion, _vertex_generation_config


class FakeCredential:
    valid = True
    token = "test-token"


class VoiceLlmLatencyConfigTests(unittest.IsolatedAsyncioTestCase):
    def test_gemini_flash_lite_uses_short_output_and_provider_default_thinking(self):
        self.assertEqual(_vertex_generation_config("gemini-3.5-flash-lite"), {
            "maxOutputTokens": 96,
        })

    def test_other_vertex_models_keep_supported_generation_fields(self):
        self.assertEqual(_vertex_generation_config("gemini-3.8-flash"), {
            "temperature": 0.25,
            "maxOutputTokens": 96,
        })

    def test_vertex_completion_sends_latency_config(self):
        response = {
            "candidates": [{"content": {"parts": [{"text": "Hello."}]}}],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 3},
        }
        with patch("voice_platform.managed_runtime._vertex_workload_identity",
                   return_value=(FakeCredential(), "voice-test")), \
             patch("voice_platform.managed_runtime._llm_post_json", return_value=response) as post:
            result = _vertex_completion(
                "gemini-3.5-flash-lite",
                [{"role": "system", "content": "Be concise."},
                 {"role": "user", "content": "Say hello."}],
                {},
            )

        self.assertEqual(result.text, "Hello.")
        self.assertEqual(post.call_args.args[1]["generationConfig"], {
            "maxOutputTokens": 96,
        })

    async def test_managed_startup_greeting_does_not_wait_for_llm(self):
        from voice_platform.managed_runtime import ManagedRealtimeRuntime

        runtime = ManagedRealtimeRuntime(
            profile={"language": "ta-IN"}, llm_credentials={}, stt_credentials={}, tts_credentials={},
            stt_url="https://stt.example", tts_url="https://tts.example",
        )
        runtime._warm_stt = AsyncMock()
        runtime._synthesize = Mock(return_value=b"\x00\x00")
        runtime._generate_reply = AsyncMock(side_effect=AssertionError("startup must not call Gemini"))

        await runtime.configure("Be a helpful Tamil voice assistant.")
        await runtime.response_task

        self.assertEqual(runtime.startup_ready.result(), None)
        self.assertEqual(runtime._synthesize.call_args.args[0], "வணக்கம். நான் உங்களுக்கு எப்படி உதவலாம்?")
        runtime._generate_reply.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
