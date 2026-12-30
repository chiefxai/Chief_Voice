import tempfile
import unittest
import wave
from pathlib import Path

from voice_platform.recording import PlatformRecording


class PlatformRecordingCaptureTests(unittest.IsolatedAsyncioTestCase):
    async def test_short_media_frames_are_batched_and_flushed_on_finish(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "recording.wav"
            recorder = PlatformRecording(destination, max_seconds=60)
            frame = b"\x01\x00" * 480  # 20 ms at 24 kHz, as delivered by Vobiz.

            # No event-loop yield here: model both directions arriving faster
            # than the disk worker can run. 402 individual frames should become
            # 82 queued 100 ms blocks plus two pending tails.
            for _ in range(201):
                recorder.capture("caller", frame)
                recorder.capture("agent", frame)

            self.assertEqual(recorder.queue.qsize(), 80)
            self.assertIsNone(recorder.failure)

            duration_ms, failure = await recorder.finish()

            self.assertIsNone(failure)
            self.assertEqual(duration_ms, 4020)
            with wave.open(str(destination), "rb") as recording:
                self.assertEqual(recording.getnchannels(), 2)
                self.assertEqual(recording.getframerate(), 24_000)
                self.assertAlmostEqual(recording.getnframes(), 96_480, delta=240)


if __name__ == "__main__":
    unittest.main()
