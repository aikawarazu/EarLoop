import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine import align as align_mod


def word(text, start, end):
    return SimpleNamespace(word=text, start=start, end=end)


def segment(text, start, end, words=None):
    return SimpleNamespace(text=text, start=start, end=end, words=words or [])


class WhisperRepairTest(unittest.TestCase):
    def test_repairs_split_word_and_merges_continuation(self):
        segments = [
            segment(
                "German eventuell and Italian eventuale can refer to something possible or",
                282.68,
                290.80,
                [word("German", 282.68, 283.30), word("or", 290.11, 290.39)],
            ),
            segment("potential.", 290.80, 291.82,
                    [word("potential.", 290.39, 291.09)]),
        ]

        rows = align_mod.repair_whisper_segments(segments)

        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0].start, 282.68)
        self.assertAlmostEqual(rows[0].end, 291.09)
        self.assertEqual(
            rows[0].en,
            "German eventuell and Italian eventuale can refer to something possible or potential.",
        )

    def test_keeps_complete_sentences_separate(self):
        segments = [
            segment("Hello there.", 0.20, 1.40, [word("Hello", 0.20, 0.70)]),
            segment("How are you?", 2.00, 3.30, [word("How", 2.00, 2.40)]),
        ]

        rows = align_mod.repair_whisper_segments(segments)

        self.assertEqual([row.en for row in rows], ["Hello there.", "How are you?"])
        self.assertAlmostEqual(rows[0].start, 0.20)
        self.assertAlmostEqual(rows[1].start, 2.00)

    def test_splits_word_timed_segment_at_sentence_boundaries(self):
        segments = [
            segment("Hello there. Now let me go.", 0.0, 3.0, [
                word("Hello", 0.0, 0.5), word("there.", 0.5, 1.0),
                word("Now", 1.2, 1.5), word("let", 1.5, 1.7),
                word("me", 1.7, 1.9), word("go.", 1.9, 2.4),
            ]),
        ]

        rows = align_mod.repair_whisper_segments(segments)

        self.assertEqual([row.en for row in rows], ["Hello there.", "Now let me go."])
        self.assertAlmostEqual(rows[0].start, 0.0)
        self.assertAlmostEqual(rows[0].end, 1.0)
        self.assertAlmostEqual(rows[1].start, 1.2)
        self.assertAlmostEqual(rows[1].end, 2.4)

    def test_does_not_merge_short_nonterminal_fragment(self):
        segments = [
            segment("Hello there", 0.0, 1.0,
                    [word("Hello", 0.0, 0.4), word("there", 0.6, 1.0)]),
            segment("now,", 1.0, 1.4, [word("now,", 1.0, 1.4)]),
        ]

        rows = align_mod.repair_whisper_segments(segments)

        self.assertEqual(len(rows), 2)

    def test_does_not_merge_ordinary_lowercase_clause(self):
        segments = [
            segment("I went to the store", 0.0, 2.0,
                    [word("I", 0.0, 0.2), word("store", 1.6, 2.0)]),
            segment("and bought some milk for dinner", 2.0, 5.0,
                    [word("and", 2.0, 2.2)]),
        ]

        rows = align_mod.repair_whisper_segments(segments)

        self.assertEqual(len(rows), 2)

    def test_merges_split_word_but_keeps_following_clause(self):
        segments = [
            segment("German eventuell and Italian eventuale can refer to something possible or",
                    282.68, 290.80,
                    [word("German", 282.68, 283.30), word("or", 290.11, 290.39)]),
            segment("potential.", 290.80, 291.82,
                    [word("potential.", 290.39, 291.09)]),
            segment("now, let me know if my pronunciation is a bit off", 291.82, 297.0,
                    [word("now,", 291.82, 292.10)]),
        ]

        rows = align_mod.repair_whisper_segments(segments)

        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0].en.endswith("possible or potential."))
        self.assertEqual(rows[1].en, "now, let me know if my pronunciation is a bit off")

    def test_does_not_merge_overlong_fragment(self):
        segments = [
            segment("This is a long unfinished fragment", 0.0, 25.0,
                    [word("This", 0.0, 0.4)]),
            segment("that continues here.", 25.0, 27.0,
                    [word("that", 25.0, 25.4)]),
        ]

        rows = align_mod.repair_whisper_segments(segments)

        self.assertEqual(len(rows), 2)

    def test_can_keep_raw_segment_boundaries(self):
        segments = [
            segment("something possible or", 1.0, 2.0,
                    [word("or", 1.8, 2.1)]),
            segment("potential.", 2.0, 2.8,
                    [word("potential.", 1.9, 2.5)]),
        ]

        rows = align_mod.repair_whisper_segments(
            segments, correct_boundaries=False, merge_fragments=False)

        self.assertEqual([(row.start, row.end) for row in rows], [(1.0, 2.0), (2.0, 2.8)])


class WhisperOptionsTest(unittest.TestCase):
    def test_align_whisper_passes_options_and_reuses_model(self):
        created = []

        class FakeWhisperModel:
            def __init__(self, name, **kwargs):
                self.name = name
                self.kwargs = kwargs
                self.calls = []
                created.append(self)

            def transcribe(self, path, **kwargs):
                self.calls.append((path, kwargs))
                rows = [segment("Hello.", 0.2, 1.0,
                                [word("Hello.", 0.2, 1.0)])]
                return iter(rows), SimpleNamespace(duration=1.0)

        fake_module = SimpleNamespace(WhisperModel=FakeWhisperModel)
        with patch.dict(sys.modules, {"faster_whisper": fake_module}), \
                patch.object(align_mod, "cached_models", return_value=["small.en"]), \
                patch.object(align_mod, "_whisper_model", None, create=True), \
                patch.object(align_mod, "_whisper_model_key", None, create=True):
            align_mod.align_whisper(
                Path("a.wav"), model="small.en", lang="en", beam_size=1,
                cpu_threads=8, word_timestamps=True, merge_fragments=True)
            align_mod.align_whisper(
                Path("b.wav"), model="small.en", lang="en", beam_size=1,
                cpu_threads=8, word_timestamps=True, merge_fragments=True)

        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].name, "small.en")
        self.assertEqual(created[0].kwargs["device"], "cpu")
        self.assertEqual(created[0].kwargs["compute_type"], "int8")
        self.assertEqual(created[0].kwargs["cpu_threads"], 8)
        self.assertEqual(created[0].kwargs["num_workers"], 1)
        self.assertEqual(len(created[0].calls), 2)
        for _, kwargs in created[0].calls:
            self.assertTrue(kwargs["word_timestamps"])
            self.assertEqual(kwargs["beam_size"], 1)
            self.assertEqual(kwargs["language"], "en")
            self.assertEqual(
                kwargs["vad_parameters"],
                {"min_silence_duration_ms": 300, "speech_pad_ms": 100},
            )

    def test_align_whisper_forwards_vad_and_logprob_options(self):
        captured = []

        class FakeWhisperModel:
            def __init__(self, name, **kwargs):
                pass

            def transcribe(self, path, **kwargs):
                captured.append(kwargs)
                return iter([]), SimpleNamespace(duration=0.0)

        fake_module = SimpleNamespace(WhisperModel=FakeWhisperModel)
        with patch.dict(sys.modules, {"faster_whisper": fake_module}), \
                patch.object(align_mod, "cached_models", return_value=["small.en"]), \
                patch.object(align_mod, "_whisper_model", None, create=True), \
                patch.object(align_mod, "_whisper_model_key", None, create=True):
            align_mod.align_whisper(
                Path("a.wav"), model="small.en", lang="en",
                vad_min_silence_ms=2000, vad_speech_pad_ms=400,
                log_prob_threshold=-0.9, condition_on_previous_text=False)

        self.assertEqual(
            captured[0]["vad_parameters"],
            {"min_silence_duration_ms": 2000, "speech_pad_ms": 400},
        )
        self.assertEqual(captured[0]["log_prob_threshold"], -0.9)
        self.assertFalse(captured[0]["condition_on_previous_text"])

    def test_align_audio_forwards_whisper_options(self):
        with tempfile.TemporaryDirectory() as td:
            audio = Path(td) / "a.mp3"
            audio.write_bytes(b"fake")
            with patch.object(align_mod, "to_wav", return_value=Path("a.wav")), \
                    patch.object(align_mod, "align_whisper", return_value=[]) as mocked:
                align_mod.align_audio(
                    audio, "whisper", Path(td), model="small.en",
                    lang="en", beam_size=1, cpu_threads=8,
                    word_timestamps=True, merge_fragments=False,
                    vad_min_silence_ms=2000, vad_speech_pad_ms=400,
                    log_prob_threshold=-0.9, condition_on_previous_text=False)

        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.kwargs["model"], "small.en")
        self.assertEqual(mocked.call_args.kwargs["lang"], "en")
        self.assertEqual(mocked.call_args.kwargs["beam_size"], 1)
        self.assertEqual(mocked.call_args.kwargs["cpu_threads"], 8)
        self.assertTrue(mocked.call_args.kwargs["word_timestamps"])
        self.assertFalse(mocked.call_args.kwargs["merge_fragments"])
        self.assertEqual(mocked.call_args.kwargs["vad_min_silence_ms"], 2000)
        self.assertEqual(mocked.call_args.kwargs["vad_speech_pad_ms"], 400)
        self.assertEqual(mocked.call_args.kwargs["log_prob_threshold"], -0.9)
        self.assertFalse(mocked.call_args.kwargs["condition_on_previous_text"])


if __name__ == "__main__":
    unittest.main()
