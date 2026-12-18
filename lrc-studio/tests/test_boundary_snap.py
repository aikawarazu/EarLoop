import array
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine.align import snap_sentence_boundaries
from lrcstudio.engine.lrc import Sentence


RATE = 16000


def write_wav(path: Path, samples):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(array.array("h", samples).tobytes())


class BoundarySnapTest(unittest.TestCase):
    def test_snaps_boundary_to_energy_valley_and_keeps_text(self):
        loud = [8000] * int(RATE * 1.03)
        silence = [0] * int(RATE * 0.04)
        tail = [8000] * int(RATE * 0.5)
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "valley.wav"
            write_wav(wav, loud + silence + tail)
            rows = [
                Sentence(0.0, 1.0, "First."),
                Sentence(1.0, 1.6, "Second."),
            ]
            result = snap_sentence_boundaries(rows, wav)

        self.assertEqual([row.en for row in result], ["First.", "Second."])
        self.assertAlmostEqual(result[1].start, 1.03, places=3)
        self.assertAlmostEqual(result[0].end, 1.01, places=3)

    def test_keeps_boundary_when_energy_is_continuous(self):
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "continuous.wav"
            write_wav(wav, [8000] * int(RATE * 2.0))
            rows = [
                Sentence(0.0, 1.0, "First."),
                Sentence(1.0, 2.0, "Second."),
            ]
            result = snap_sentence_boundaries(rows, wav)

        self.assertEqual([(row.start, row.end) for row in result],
                         [(0.0, 1.0), (1.0, 2.0)])

    def test_never_snaps_outside_search_window(self):
        samples = [8000] * int(RATE * 1.2) + [0] * int(RATE * 0.04) + [8000] * int(RATE * 0.4)
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "far.wav"
            write_wav(wav, samples)
            rows = [
                Sentence(0.0, 1.0, "First."),
                Sentence(1.0, 1.7, "Second."),
            ]
            result = snap_sentence_boundaries(rows, wav)

        self.assertAlmostEqual(result[1].start, 1.0, places=3)

    def test_invalid_wav_leaves_rows_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "broken.wav"
            wav.write_bytes(b"not a wav")
            rows = [Sentence(0.0, 1.0, "First."), Sentence(1.0, 2.0, "Second.")]
            result = snap_sentence_boundaries(rows, wav)

        self.assertEqual([(row.start, row.end) for row in result],
                         [(0.0, 1.0), (1.0, 2.0)])

    def test_disabled_leaves_rows_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "valley.wav"
            write_wav(wav, [8000] * int(RATE * 1.03) + [0] * int(RATE * 0.04)
                      + [8000] * int(RATE * 0.5))
            rows = [Sentence(0.0, 1.0, "First."), Sentence(1.0, 1.6, "Second.")]
            result = snap_sentence_boundaries(rows, wav, enabled=False)

        self.assertEqual([(row.start, row.end) for row in result],
                         [(0.0, 1.0), (1.0, 1.6)])


if __name__ == "__main__":
    unittest.main()
