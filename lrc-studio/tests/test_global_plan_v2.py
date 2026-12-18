"""三阶段生成：默认全难度、逐点标注 level 的确定性校验（不访问网络）。"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine import ai, global_plan_v2 as g
from lrcstudio.engine.lrc import Sentence


def make_plan(n: int) -> dict:
    layout = g.adapt_layout(n, "ALL")
    rows = layout["pages"]
    roadmap = []
    for i, (lo, hi) in enumerate(rows):
        roadmap.append({"page": i, "lo": lo, "hi": hi, "theme": "条件句 if+现在时",
                        "words": [{"word": "caches", "seg": lo}]})
    data = {
        "genre": "lecture",
        "glossary": [
            {"en": "caches", "zh": "缓存", "level": "A2", "example_seg": 0},
            {"en": "balances", "zh": "均衡", "level": "B2", "example_seg": 0},
            {"en": "trade-off", "zh": "权衡", "level": "C1", "example_seg": 0},
        ],
        "grammar_themes": [{"theme": "条件句 if+现在时", "level": "B1", "evidence_seg": 0}],
        "roadmap": roadmap,
    }
    plan = g._validate_plan(data, rows, layout)
    assert plan is not None
    return plan


class AllLevelsGenerationTest(unittest.TestCase):
    def test_default_is_all_levels(self):
        self.assertEqual(ai.default_config()["genLevel"], "ALL")
        layout = g.adapt_layout(24, "ALL")
        self.assertEqual(layout["level"], "ALL")
        self.assertGreaterEqual(layout["words_per_page"], 5)

    def test_plan_preserves_each_point_level(self):
        plan = make_plan(8)
        self.assertEqual(plan["glossary"]["caches"]["level"], "A2")
        self.assertEqual(plan["glossary"]["balances"]["level"], "B2")
        self.assertEqual(plan["glossary"]["trade-off"]["level"], "C1")
        self.assertEqual(plan["grammar_themes"][0]["level"], "B1")
        self.assertEqual(plan["roadmap"][0]["level"], "B1")

    def test_label_levels_fills_every_kind(self):
        assembled = {
            "words": [{"word": "caches"}],
            "phrases": [{"phrase": "load balancer"}],
            "grammar": [{"theme": "虚拟语气"}],
            "questions": [{"q": "What is caching?"}],
            "quiz": [{"q": "Pick one"}],
        }
        g._label_levels(assembled)
        for items in assembled.values():
            for item in items:
                self.assertIn(item["level"], g.LEVELS)

    def test_run_global_outputs_level_on_every_point(self):
        rows = [Sentence(float(i), float(i) + 1, "If the cache is cold, latency rises.", "")
                for i in range(8)]
        plan = make_plan(len(rows))
        worker = {"words": [{"word": "caches", "seg": 0}],
                  "phrases": [{"phrase": "cache is cold", "seg": 0}],
                  "grammar": [{"title": "条件句 if+现在时", "examples": ["If the cache is cold, latency rises."],
                               "seg": 0}],
                  "questions": [{"q": "What rises?", "seg": 0}],
                  "quiz": [{"q": "Pick one", "seg": 0}]}
        cfg = {"genLevel": "ALL", "genBatchPages": 4, "genConcurrency": 1}
        with mock.patch.object(g, "_global_plan", return_value=plan), \
                mock.patch.object(g, "_batch_worker", return_value=worker), \
                mock.patch.object(g.ai, "chat", return_value="{}"), \
                mock.patch.object(g.ai, "resolve_model", return_value="test-model"):
            result = g.run_global(cfg, rows, title="Demo", unit_id="u001")
        content = result["content"]
        self.assertEqual(content["level"], "ALL")
        for key in ("words", "phrases", "grammar", "questions", "quiz"):
            self.assertTrue(content[key], key)
            for item in content[key]:
                self.assertIn(item.get("level"), g.LEVELS, (key, item))


class SegAlignmentTest(unittest.TestCase):
    """页锚点只负责铺满页面，seg 必须指向词条真实出现的句子。"""

    def test_resolve_seg_finds_true_occurrence_in_page(self):
        rows = [Sentence(float(i), float(i) + 1, "Ordinary filler line %d." % i, "")
                for i in range(24)]
        rows[13] = Sentence(13.0, 14.0,
                            "Even with all the cards on the table, Walt waits.", "")
        # 锚点 16 不在真实句 13；同页内应校正到 13
        self.assertEqual(g._resolve_seg("all the cards on the table", 16, rows, 10, 19), 13)
        # 本页根本没有该词时保留锚点
        self.assertEqual(g._resolve_seg("no such phrase", 16, rows, 10, 19), 16)

    def test_enforce_plan_phrase_and_word_seg_are_true_positions(self):
        rows = [Sentence(float(i), float(i) + 1, "Ordinary filler line %d." % i, "")
                for i in range(24)]
        rows[13] = Sentence(13.0, 14.0,
                            "Even with all the cards on the table, Walt waits.", "")
        layout = g.adapt_layout(24, "ALL")
        plan = {
            "roadmap": [{
                "page": 1, "lo": 10, "hi": 19,
                "theme": "Test", "theme_structure": "S", "explanation": "e",
                "level": "B1", "evidence_seg": 13,
                "words": [{"word": "cards", "seg": 10}],
                "_anchors": g._page_anchors(10, 19, 1),
            }],
            "glossary": {"cards": {"en": "cards", "zh": "牌",
                                   "level": "B1", "example_seg": 13}},
        }
        collected = [{
            "phrases": [{"phrase": "all the cards on the table", "seg": 13,
                         "usage": "摊牌"}],
            "words": [{"word": "cards", "seg": 13}],
        }]
        out = g._enforce_plan(collected, plan, rows, g._caps(24, layout))
        phrase = next(x for x in out["phrases"]
                      if x["phrase"] == "all the cards on the table")
        word = next(x for x in out["words"] if x["word"] == "cards")
        self.assertEqual(phrase["seg"], 13, phrase)
        self.assertEqual(word["seg"], 13, word)

        from lrcstudio.engine.span import attach_spans
        content = dict(out)
        self.assertGreaterEqual(attach_spans(content, rows), 2)


class GrammarEvidenceAlignmentTest(unittest.TestCase):
    """讲解卡 seg 必须指向例句真实所在句；跨页 evidence_seg 不得造成错位。"""

    def test_grammar_example_lives_at_seg_even_with_cross_page_evidence(self):
        # 24 句 / 每页 8 句。P1 的锚点是 4，但 LLM 把证据句错标成了 P2 的 13。
        rows = [Sentence(float(i), float(i) + 1, "Ordinary filler line %d." % i, "")
                for i in range(24)]
        rows[13] = Sentence(13.0, 14.0,
                            "There's a large purple tote bag on the counter.", "")
        layout = g.adapt_layout(24, "ALL")
        plan = {
            "roadmap": [{
                "page": 0, "lo": 0, "hi": 7,
                "theme": "There be 存在句", "theme_structure": "There + be + NP",
                "explanation": "存在句用来引入新信息", "level": "A2",
                "evidence_seg": 13,  # 故意跨页，复现 There be 错位
                "words": [], "_anchors": g._page_anchors(0, 7, 0),
            }],
            "glossary": {},
        }
        collected = [{"grammar": [{"seg": 4,
                                   "examples": ["There's a large purple tote bag on the counter."],
                                   "definition": "存在句"}]}]
        out = g._enforce_plan(collected, plan, rows, g._caps(24, layout))
        item = next(x for x in out["grammar"] if x["theme"] == "There be 存在句")
        # 跨页证据不得把例句带出本页：seg/evidence_seg/例句必须同指本页一句。
        self.assertTrue(0 <= item["seg"] <= 7, item)
        self.assertEqual(item["evidence_seg"], item["seg"], item)
        self.assertEqual(item["examples"], [rows[item["seg"]].en], item)
        self.assertEqual(item["example_zh"], rows[item["seg"]].zh, item)

        from lrcstudio.engine.span import attach_spans
        content = dict(out)
        self.assertGreaterEqual(attach_spans(content, rows), 1)
        self.assertIsInstance(item.get("tokenStart"), int, item)

    def test_grammar_uses_in_page_evidence_sentence(self):
        rows = [Sentence(float(i), float(i) + 1, "Filler sentence %d." % i, "填充 %d" % i)
                for i in range(24)]
        rows[3] = Sentence(3.0, 4.0, "There are three kids skateboarding.", "有三个孩子在滑板。")
        layout = g.adapt_layout(24, "ALL")
        plan = {
            "roadmap": [{
                "page": 0, "lo": 0, "hi": 7,
                "theme": "There be 存在句", "theme_structure": "There + be + NP",
                "explanation": "存在句", "level": "A2",
                "evidence_seg": 3, "words": [],
                "_anchors": g._page_anchors(0, 7, 0),
            }],
            "glossary": {},
        }
        out = g._enforce_plan([], plan, rows, g._caps(24, layout))
        item = out["grammar"][0]
        self.assertEqual(item["seg"], 3, item)
        self.assertEqual(item["examples"], ["There are three kids skateboarding."], item)
        self.assertEqual(item["example_zh"], "有三个孩子在滑板。", item)


if __name__ == "__main__":
    unittest.main()
