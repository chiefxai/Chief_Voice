import base64
import json
import unittest
from unittest.mock import patch

from voice_platform.speech_adapters import GoogleCloudSTTAdapter
from voice_platform.tts_preview import _gcp_preview


class FakeCredential:
    valid = False
    token = None

    def refresh(self, request):
        self.token = "adc-token"
        self.valid = True


class GoogleSpeechADCTests(unittest.TestCase):
    def test_gcp_stt_uses_adc_and_chirp_3_v2(self):
        credential = FakeCredential()
        response = {"results": [{"alternatives": [{"transcript": "வணக்கம்"}]}]}
        with patch("voice_platform.speech_adapters.google.auth.default",
                   return_value=(credential, "voice-test")), \
             patch("voice_platform.speech_adapters.post_json",
                   return_value=(200, json.dumps(response).encode())) as request:
            text = GoogleCloudSTTAdapter().transcribe(
                pcm=b"\x00\x00", model="chirp_3", service_url="", credentials={}, language="ta-IN",
            )

        self.assertEqual(text, "வணக்கம்")
        url, body, headers = request.call_args.args[:3]
        self.assertIn("asia-south1-speech.googleapis.com/v2/projects/voice-test", url)
        self.assertEqual(body["config"]["languageCodes"], ["ta-IN"])
        self.assertEqual(base64.b64decode(body["content"]), b"\x00\x00")
        self.assertEqual(headers["Authorization"], "Bearer adc-token")

    def test_gcp_tts_preview_uses_adc_without_saved_json(self):
        credential = FakeCredential()
        audio = b"test-wav"
        with patch("voice_platform.tts_preview.google.auth.default",
                   return_value=(credential, "voice-test")), \
             patch("voice_platform.tts_preview._request_json",
                   return_value={"audioContent": base64.b64encode(audio).decode()}) as request:
            preview = _gcp_preview("en-US-Chirp3-HD-Charon", "en-US-Chirp3-HD-Charon",
                                   "Hello", "en-US", {})

        self.assertEqual(preview.content, audio)
        self.assertEqual(request.call_args.args[2]["Authorization"], "Bearer adc-token")
        self.assertEqual(request.call_args.args[2]["x-goog-user-project"], "voice-test")

    def test_gcp_chirp3_preview_uses_locale_specific_voice_for_tamil(self):
        credential = FakeCredential()
        audio = b"test-wav"
        with patch("voice_platform.tts_preview.google.auth.default",
                   return_value=(credential, "voice-test")), \
             patch("voice_platform.tts_preview._request_json",
                   return_value={"audioContent": base64.b64encode(audio).decode()}) as request:
            _gcp_preview("en-US-Chirp3-HD-Charon", "en-US-Chirp3-HD-Charon",
                         "வணக்கம்", "ta-IN", {})

        self.assertEqual(request.call_args.args[1]["voice"], {
            "languageCode": "ta-IN", "name": "ta-IN-Chirp3-HD-Charon",
        })


if __name__ == "__main__":
    unittest.main()
