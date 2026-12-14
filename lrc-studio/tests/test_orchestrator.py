import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine import orchestrator
from lrcstudio.engine.lrc import Sentence
from lrcstudio.engine.orchestrator import _apply_translations


class Row:
    def __init__(self, en):
        self.en = en
        self.zh = ""


class CleanWordsTest(unittest.TestCase):
    def test_rich_word_fields_are_preserved(self):
        items = [{
            "word": "latency", "phonetic": "/ˈleɪtənsi/", "seg": 0,
            "note": "low latency",
            "pronunciations": [
                {"accent": "us", "ipa": "/ˈleɪtənsi/"},
                {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"},
            ],
            "meanings": [{
                "pos": "n.", "definition_en": "delay before a response", "meaning": "延迟",
                "examples": [{"en": "The latency is high.", "zh": "延迟很高。"}],
            }],
        }]

        words = orchestrator._clean_words(
            items, orchestrator._word_tokens("The latency is high."), 0, 0, [])

        self.assertEqual(words, [{
            "word": "latency", "phonetic": "/ˈleɪtənsi/", "seg": 0,
            "note": "low latency",
            "pronunciations": [
                {"accent": "us", "ipa": "/ˈleɪtənsi/"},
                {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"},
            ],
            "meanings": [{
                "pos": "n.", "definition_en": "delay before a response", "meaning": "延迟",
                "examples": [{"en": "The latency is high.", "zh": "延迟很高。"}],
            }],
        }])

    def test_clean_words_filters_invalid_pronunciation_accents(self):
        items = [{
            "word": "latency", "seg": 0,
            "meanings": [{"pos": "n.", "meaning": "延迟"}],
            "pronunciations": [
                {"accent": "fr", "ipa": "/fʁɑ̃s/"},
                {"accent": "us", "ipa": "/ˈleɪtənsi/"},
                {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"},
            ],
        }]

        words = orchestrator._clean_words(
            items, orchestrator._word_tokens("The latency is high."), 0, 0, [])

        self.assertEqual(words[0]["pronunciations"], [
            {"accent": "us", "ipa": "/ˈleɪtənsi/"},
            {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"},
        ])

    def test_clean_words_discards_html_examples(self):
        items = [{
            "word": "latency", "seg": 0,
            "meanings": [{
                "pos": "n.", "meaning": "延迟",
                "examples": [
                    '<img src="x" onerror="alert(1)">',
                    {"en": '<script>alert("x")</script>', "zh": "恶意脚本"},
                    {"en": "Low latency is important.", "zh": "低延迟很重要。"},
                    {"en": "We measure latency.", "zh": "我们测量延迟。"},
                ],
            }],
        }]

        words = orchestrator._clean_words(
            items, orchestrator._word_tokens("The latency is high."), 0, 0, [])

        self.assertEqual(words[0]["meanings"][0]["examples"], [
            {"en": "Low latency is important.", "zh": "低延迟很重要。"},
            {"en": "We measure latency.", "zh": "我们测量延迟。"},
        ])

    def test_clean_words_discards_out_of_range_segments(self):
        items = [
            {"word": "latency", "seg": 0, "meanings": [{"pos": "n.", "meaning": "延迟"}]},
            {"word": "accuracy", "seg": 2, "meanings": [{"pos": "n.", "meaning": "准确率"}]},
        ]
        warnings = []

        words = orchestrator._clean_words(
            items, orchestrator._word_tokens("Latency and accuracy matter."), 0, 1, warnings)

        self.assertEqual([word["word"] for word in words], ["latency"])
        self.assertTrue(any("accuracy" in warning and "seg 越界" in warning
                            for warning in warnings))


class OrchestratorRunTest(unittest.TestCase):
    def test_run_preserves_rich_word_fields_and_uses_updated_worker_system(self):
        rows = [Sentence(0.0, 1.0, "The latency is high.", "")]
        word = {
            "word": "latency", "phonetic": "/ˈleɪtənsi/", "seg": 0,
            "note": "low latency",
            "pronunciations": [
                {"accent": "us", "ipa": "/ˈleɪtənsi/"},
                {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"},
            ],
            "meanings": [{
                "pos": "n.", "definition_en": "delay before a response", "meaning": "延迟",
                "examples": [{"en": "The latency is high.", "zh": "延迟很高。"}],
            }],
        }
        worker_reply = json.dumps({"words": [word]}, ensure_ascii=False)
        review_reply = json.dumps({"summary": "延迟与准确率的权衡。"}, ensure_ascii=False)
        plan = {"genre": "lecture", "chunkSentences": 48, "glossary": []}
        cfg = {
            "model": "deepseek-v4.1-flash",
            "genStrategy": "legacy",
            "genWorkerModel": "deepseek-v4.1-flash-economy",
            "genReviewModel": "deepseek-v4.1-flash",
            "genConcurrency": 1,
        }

        with mock.patch.object(orchestrator, "_plan", return_value=plan) as plan_mock, \
                mock.patch.object(orchestrator.ai, "chat_messages",
                                  return_value=worker_reply) as chat_mock, \
                mock.patch.object(orchestrator.ai, "chat", return_value=review_reply):
            result = orchestrator.run(cfg, rows, parts={"words"}, title="Demo", unit_id="u001")

        plan_mock.assert_called_once()
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual(result["counts"]["words"], 1)
        self.assertEqual(chat_mock.call_count, 1)
        worker_messages = chat_mock.call_args_list[0].args[1]
        self.assertEqual(worker_messages[0]["role"], "system")
        self.assertIn("pronunciations", worker_messages[0]["content"])
        self.assertIn("definition_en", worker_messages[0]["content"])
        self.assertIn("words", worker_messages[1]["content"])

        text_lines = [line for block in result["content"]["text"]
                      for line in block["lines"]]
        self.assertEqual([line["seg"] for line in text_lines], [0])

        words = result["content"]["words"]
        self.assertEqual([item["word"] for item in words], ["latency"])
        self.assertEqual(words[0]["pronunciations"], word["pronunciations"])
        self.assertEqual(words[0]["meanings"], word["meanings"])


    def test_plan_includes_title_without_overriding_source_requirement(self):
        rows = [Sentence(0.0, 1.0, "The latency is high.", "")]
        with mock.patch.object(orchestrator.ai, "chat",
                               return_value=json.dumps({"genre": "lecture"})) as chat:
            orchestrator._plan({"model": "m", "genChunkSentences": 48}, rows, "Demo Title")
        self.assertIn("Demo Title", chat.call_args.args[2])
        self.assertIn("术语必须来自正文", chat.call_args.args[2])

    def test_run_reports_word_recall_stats(self):
        rows = [Sentence(0.0, 1.0, "The latency is high.", "")]
        worker_reply = json.dumps({"words": [
            {"word": "latency", "seg": 0,
             "meanings": [{"pos": "n.", "meaning": "延迟"}]},
            {"word": "banana", "seg": 0,
             "meanings": [{"pos": "n.", "meaning": "香蕉"}]},
        ]}, ensure_ascii=False)
        cfg = {"model": "m", "genStrategy": "legacy", "genConcurrency": 1}
        with mock.patch.object(orchestrator, "_plan", return_value={
                "genre": "lecture", "chunkSentences": 48, "glossary": []}), \
                mock.patch.object(orchestrator.ai, "chat_messages", return_value=worker_reply), \
                mock.patch.object(orchestrator.ai, "chat", return_value="{}"):
            result = orchestrator.run(cfg, rows, parts={"words"}, title="Demo", unit_id="u001")

        stats = result["stats"]["words"]
        self.assertEqual(2, stats["generated"])
        self.assertEqual(1, stats["kept"])
        self.assertEqual(1, stats["droppedByReason"].get("word_not_in_source"))


    def test_plan_keeps_long_lessons_in_sane_chunks(self):
        rows = [Sentence(float(i), float(i) + 1, f"Sentence {i}", "") for i in range(958)]
        reply = json.dumps({"genre": "lecture", "chunkSentences": 96, "glossary": []})
        with mock.patch.object(orchestrator.ai, "chat", return_value=reply):
            plan = orchestrator._plan({"model": "m", "genChunkSentences": 2000}, rows, "Demo")
        self.assertLessEqual(plan["chunkSentences"], orchestrator._MAX_CHUNK_SENTENCES)
        chunks = orchestrator._chunks(rows, plan["chunkSentences"], 80000)
        self.assertGreaterEqual(len(chunks), 10)

    def test_plan_ignores_oversized_configured_chunk(self):
        rows = [Sentence(float(i), float(i) + 1, f"Sentence {i}", "") for i in range(120)]
        with mock.patch.object(orchestrator.ai, "chat", return_value="{}"):
            plan = orchestrator._plan({"model": "m", "genChunkSentences": 2000}, rows, "")
        self.assertEqual(plan["chunkSentences"], orchestrator._DEFAULT_CHUNK_SENTENCES)

    def test_oversized_context_is_capped_for_each_chunk(self):
        self.assertEqual(orchestrator._context_chars({"contextChars": 80000}),
                         orchestrator._MAX_CONTEXT_CHARS)
        self.assertEqual(orchestrator._context_chars({"contextChars": 1200}), 1200)


class StrategyDispatchTest(unittest.TestCase):
    def test_default_strategy_runs_global_plan(self):
        rows = [Sentence(float(i), float(i) + 1, f"Sentence {i}", "") for i in range(16)]
        plan = {"genre": "lecture", "glossary": {}, "grammar_themes": [],
                "roadmap": [], "_fallback": True}
        cfg = {"genLevel": "B1", "genBatchPages": 2}
        with mock.patch("lrcstudio.engine.global_plan_v2.run_global",
                        return_value={"content": {"level": "B1"}}) as run_global_mock:
            result = orchestrator.run(cfg, rows)
        run_global_mock.assert_called_once()
        self.assertEqual(result["content"]["level"], "B1")

    def test_default_config_exposes_strategy_fields(self):
        cfg = orchestrator.ai.default_config()
        self.assertEqual(cfg["genStrategy"], "global_plan")
        self.assertEqual(cfg["genLevel"], "ALL")
        self.assertEqual(cfg["genBatchPages"], 4)

    def test_content_caps_cover_more_grammar_pages(self):
        from lrcstudio.engine.enrich import content_caps
        self.assertEqual(content_caps(80)["grammar"], 7)


class ApplyTranslationsTest(unittest.TestCase):
    def test_translation_key(self):
        rows = [Row("a"), Row("b")]
        _apply_translations({"translation": [{"i": 1, "zh": "乙"}]},
                            [(0, rows[0]), (1, rows[1])], rows)
        self.assertEqual(rows[1].zh, "乙")

    def test_zh_key(self):
        rows = [Row("a"), Row("b")]
        _apply_translations({"zh": [{"i": 0, "zh": "甲"}]},
                            [(0, rows[0]), (1, rows[1])], rows)
        self.assertEqual(rows[0].zh, "甲")

    def test_plain_string_list(self):
        rows = [Row("a"), Row("b")]
        _apply_translations({"zh": ["甲", "乙"]},
                            [(0, rows[0]), (1, rows[1])], rows)
        self.assertEqual([r.zh for r in rows], ["甲", "乙"])


if __name__ == "__main__":
    unittest.main()
