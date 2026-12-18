from __future__ import annotations

import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine import ai as ai_mod
from lrcstudio.engine.lrc import Sentence


def row(index: int, text: str | None = None) -> Sentence:
    return Sentence(float(index * 2), float(index * 2 + 1), text or f"Line {index}.", f"译{index}")


class AiGroupingTest(unittest.TestCase):
    def setUp(self):
        self.cfg = ai_mod.default_config()

    def test_merge_groups_preserve_original_text_and_timestamps(self):
        rows = [row(0, "So remember with adjectives"), row(1, "like tired, expensive and difficult"),
                row(2, "you can use very or extremely"), row(3, "but this is another sentence.")]
        original = [(s.start, s.end, s.en, s.zh) for s in rows]

        with patch.object(ai_mod, "chat", return_value=json.dumps([[0, 1, 2], [3]])):
            result = ai_mod.merge_sentences(rows, self.cfg)

        self.assertEqual([[0, 1, 2], [3]], result["groups"])
        self.assertEqual(2, len(result["sentences"]))
        merged = result["sentences"][0]
        self.assertEqual(0.0, merged["start"])
        self.assertEqual(5.0, merged["end"])
        self.assertEqual(
            "So remember with adjectives like tired, expensive and difficult you can use very or extremely",
            merged["en"],
        )
        self.assertEqual("译0译1译2", merged["zh"])
        self.assertEqual(original, [(s.start, s.end, s.en, s.zh) for s in rows])

    def test_merge_rejects_gaps_and_reordered_indices(self):
        rows = [row(0), row(1), row(2), row(3)]
        with patch.object(ai_mod, "chat", return_value=json.dumps([[0, 2], [1, 3]])):
            with self.assertRaises(RuntimeError):
                ai_mod.merge_sentences(rows, self.cfg)

    def test_merge_rejects_incomplete_coverage(self):
        rows = [row(0), row(1), row(2)]
        with patch.object(ai_mod, "chat", return_value=json.dumps([[0, 1]])):
            with self.assertRaises(RuntimeError):
                ai_mod.merge_sentences(rows, self.cfg)

    def test_merge_reconciles_groups_across_overlapping_chunks(self):
        rows = [row(i) for i in range(6)]
        responses = [json.dumps([[0, 1], [2, 3]]), json.dumps([[2, 3, 4], [5]])]
        with patch.object(ai_mod, "chat", side_effect=responses):
            result = ai_mod.merge_sentences(
                rows, self.cfg, chunk_sentences=4, chunk_chars=1000, overlap=2)

        self.assertEqual([[0, 1], [2, 3, 4], [5]], result["groups"])

    def test_chapters_cover_all_rows_and_keep_labels(self):
        rows = [row(i) for i in range(7)]
        original = [(s.start, s.end, s.en, s.zh) for s in rows]
        reply = json.dumps([
            {"label": "开场", "start": 0, "end": 5},
            {"label": "结尾", "start": 5, "end": 7},
        ], ensure_ascii=False)

        with patch.object(ai_mod, "chat", return_value=reply):
            result = ai_mod.chapter_sentences(rows, self.cfg)

        self.assertEqual([
            {"label": "开场", "start": 0, "end": 5},
            {"label": "结尾", "start": 5, "end": 7},
        ], result["chapters"])
        self.assertEqual(7, result["before"])
        self.assertEqual(2, result["after"])
        self.assertEqual(original, [(s.start, s.end, s.en, s.zh) for s in rows])

    def test_chapters_reject_incomplete_coverage(self):
        rows = [row(0), row(1), row(2)]
        reply = json.dumps([{"label": "上半", "start": 0, "end": 2}], ensure_ascii=False)
        with patch.object(ai_mod, "chat", return_value=reply):
            with self.assertRaises(RuntimeError):
                ai_mod.chapter_sentences(rows, self.cfg)


    def test_fix_keeps_sentences_when_drop_disallowed(self):
        rows = [row(i) for i in range(3)]
        cfg = dict(self.cfg)
        cfg["batchSize"] = 3
        reply = json.dumps([
            {"i": 0, "en": "Line 0!", "zh": "译0"},
            {"i": 1, "en": "", "zh": ""},
            {"i": 2, "en": "Line 2!", "zh": "译2"},
        ])
        with patch.object(ai_mod, "chat", return_value=reply):
            kept = ai_mod.process(rows, cfg, "fix", allow_drop=False)
        self.assertEqual(3, kept["after"])
        self.assertEqual("Line 1.", kept["sentences"][1]["en"])
        self.assertEqual(0, kept["dropped"])

        with patch.object(ai_mod, "chat", return_value=reply):
            dropped = ai_mod.process(rows, cfg, "fix")
        self.assertEqual(2, dropped["after"])
        self.assertEqual([1], dropped["droppedIndices"])

    def test_fix_retries_missing_indices_in_smaller_batches(self):
        rows = [row(i) for i in range(4)]
        cfg = dict(self.cfg)
        cfg["batchSize"] = 4
        calls = []

        def fake_chat(_cfg, _system, user, **_kwargs):
            payload = json.loads(user)
            calls.append([x["i"] for x in payload])
            if len(payload) == 4:
                return json.dumps([{"i": 0, "en": "A0", "zh": "译0"},
                                   {"i": 1, "en": "A1", "zh": "译1"}])
            return json.dumps([
                {"i": x["i"], "en": f"A{x['i']}", "zh": f"译{x['i']}"} for x in payload
            ])

        with patch.object(ai_mod, "chat", side_effect=fake_chat):
            result = ai_mod.process(rows, cfg, "fix")
        self.assertEqual([[0, 1, 2, 3]], calls[:1])
        self.assertTrue(any(len(c) == 2 for c in calls[1:]))
        self.assertEqual([f"A{i}" for i in range(4)],
                         [s["en"] for s in result["sentences"]])
        self.assertEqual(0, result["missing"])


if __name__ == "__main__":
    unittest.main()
