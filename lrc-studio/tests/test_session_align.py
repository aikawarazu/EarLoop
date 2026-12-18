import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine.lrc import Sentence
from lrcstudio.service.session import StudioSession


class SessionAlignTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.audio = self.root / "a.mp3"
        self.audio.write_bytes(b"fake")
        self.session = StudioSession(self.root / "work", self.root / "out")

    def tearDown(self):
        self.td.cleanup()

    def test_forwards_whisper_options_and_external_progress(self):
        seen = []
        seen_kwargs = {}

        def fake_align(path, backend, work, **kwargs):
            seen_kwargs.update(kwargs)
            kwargs["on_progress"](12.0, "转写中")
            return [Sentence(0.0, 1.0, "Hello.", "")]

        with patch("lrcstudio.service.session.align_audio", side_effect=fake_align), \
                patch("lrcstudio.service.session.probe_duration", return_value=1.0):
            result = self.session.align(
                str(self.audio),
                {
                    "backend": "whisper", "model": "small.en", "lang": "en",
                    "beamSize": 1, "cpuThreads": 8, "wordTimestamps": True,
                    "mergeFragments": False,
                    "vadMinSilenceMs": 2000, "vadSpeechPadMs": 400,
                    "logProbThreshold": -0.9, "conditionOnPreviousText": False,
                },
                on_progress=lambda value, note: seen.append((value, note)),
            )

        self.assertEqual(result["sentences"][0]["en"], "Hello.")
        self.assertIn((12.0, "转写中"), seen)
        self.assertEqual(seen_kwargs["vad_min_silence_ms"], 2000)
        self.assertEqual(seen_kwargs["vad_speech_pad_ms"], 400)
        self.assertEqual(seen_kwargs["log_prob_threshold"], -0.9)
        self.assertFalse(seen_kwargs["condition_on_previous_text"])

    def test_external_cancel_stops_alignment(self):
        cancel = threading.Event()
        cancel.set()

        def fake_align(path, backend, work, **kwargs):
            kwargs["on_progress"](10.0, "转写中")
            return []

        with patch("lrcstudio.service.session.align_audio", side_effect=fake_align):
            with self.assertRaisesRegex(RuntimeError, "已取消"):
                self.session.align(
                    str(self.audio), {"backend": "whisper"}, cancel=cancel)


if __name__ == "__main__":
    unittest.main()
