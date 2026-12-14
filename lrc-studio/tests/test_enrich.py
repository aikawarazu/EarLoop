"""一键丰富的确定性校验测试（不访问网络）。"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine import ai
from lrcstudio.engine.enrich import (_clean_words, _repair_word_map, _word_in_text,
                                    _word_map, _word_tokens, enrich)
from lrcstudio.engine.lrc import Sentence


class EnrichTest(unittest.TestCase):
    def setUp(self):
        self.rows = [
            Sentence(0.0, 1.0, "The latency is high.", ""),
            Sentence(1.0, 2.0, "We should trade off accuracy.", ""),
            Sentence(2.0, 3.0, "Let us measure it again.", ""),
        ]
        self.reply = """
        {
          "translation": [
            {"i": 0, "zh": "延迟很高。"},
            {"i": 1, "zh": "我们需要权衡准确率。"},
            {"i": 2, "zh": "让我们再测一次。"}
          ],
          "summary": "讨论延迟与准确率的权衡。",
          "words": [
            {"word": "latency", "phonetic": "/ˈleɪtənsi/",
             "pronunciations": [{"accent": "us", "ipa": "/ˈleɪtənsi/"},
                                {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"}],
             "meanings": [{"pos": "n.", "definition_en": "delay before a response",
                           "meaning": "延迟",
                           "examples": [{"en": "High latency affects the user experience.",
                                         "zh": "高延迟会影响用户体验。"}]}],
             "seg": 0, "note": "常用搭配：low latency"},
            {"word": "banana", "meanings": [{"pos": "n.", "meaning": "香蕉"}], "seg": 0},
            {"word": "accuracy", "meanings": [{"pos": "n.", "meaning": "准确率"}], "seg": 99}
          ],
          "phrases": [
            {"phrase": "trade off", "usage": "权衡", "seg": 1},
            {"phrase": "not in text", "usage": "x", "seg": 1}
          ],
          "grammar": [
            {"title": "should", "structure": "should + 动词原形",
             "definition": "表示建议", "examples": ["You should rest."], "seg": 1}
          ],
          "questions": [
            {"kind": "listen", "q": "What is high?", "a": "Latency", "seg": 0},
            {"kind": "detail", "q": "What should we do?", "a": "Trade off", "seg": 1}
          ],
          "quiz": [
            {"q": "What is high?", "options": ["latency", "accuracy", "speed", "cost"],
             "answer": 0, "seg": 0},
            {"q": "Bad options", "options": ["a", "a", "b", "c"], "answer": 0, "seg": 0},
            {"q": "Bad answer", "options": ["a", "b", "c", "d"], "answer": 9, "seg": 0}
          ]
        }
        """

    def test_enrich_validates_and_fills_content(self):
        with mock.patch("lrcstudio.engine.enrich.ai.chat_messages", return_value=self.reply):
            result = enrich(self.rows, {"model": "mock"}, title="Demo", unit_id="u001")

        self.assertEqual(result["sentences"][0]["zh"], "延迟很高。")
        content = result["content"]
        self.assertEqual(content["unitId"], "u001")
        self.assertTrue(content["text"])
        self.assertEqual(content["text"][0]["lines"][0]["seg"], 0)
        self.assertEqual(content["translation"], "讨论延迟与准确率的权衡。")
        self.assertEqual([w["word"] for w in content["words"]], ["latency"])
        self.assertEqual(content["words"][0]["pronunciations"], [
            {"accent": "us", "ipa": "/ˈleɪtənsi/"},
            {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"}])
        self.assertEqual(content["words"][0]["meanings"], [{
            "pos": "n.", "definition_en": "delay before a response", "meaning": "延迟",
            "examples": [{"en": "High latency affects the user experience.",
                          "zh": "高延迟会影响用户体验。"}]}])
        self.assertEqual([p["phrase"] for p in content["phrases"]], ["trade off"])
        self.assertEqual(len(content["grammar"]), 1)
        self.assertEqual([q["kind"] for q in content["questions"]], ["listen", "detail"])
        self.assertEqual(len(content["quiz"]), 1)
        self.assertEqual(content["quiz"][0]["answer"], 0)
        self.assertTrue(any("banana" in w for w in result["warnings"]))
        self.assertTrue(any("accuracy" in w for w in result["warnings"]))
        self.assertEqual(result["counts"], {
            "words": 1, "phrases": 1, "grammar": 1, "questions": 2, "quiz": 1})

    def test_lemma_forms_match_source_words(self):
        pairs = [("alternative", "alternatives"), ("time", "times"),
                 ("style", "styles"), ("phrase", "phrases"),
                 ("study", "studies"), ("quiz", "quizzes"), ("run", "running"),
                 ("channel-surf", "channel-surfs"),
                 ("channel-surf", "channel surfs"),
                 ("state-of-the-art", "state-of-the-art design"),
                 ("well-known", "well-known writer")]
        self.assertTrue(_word_in_text("surf", _word_tokens("He channel-surfs")))
        for lemma, source in pairs:
            self.assertTrue(_word_in_text(lemma, _word_tokens(source)), f"{lemma}/{source}")
        self.assertFalse(_word_in_text("banana", _word_tokens("simple alternatives")))
        self.assertFalse(_word_in_text("this", {"these"}))

        warnings = []
        words = _clean_words([{
            "word": "alternative", "seg": 0,
            "meanings": [{"pos": "n.", "meaning": "替代方案"}],
        }], _word_tokens("some simple alternatives"), 0, 0, warnings)
        self.assertEqual([w["word"] for w in words], ["alternative"])
        self.assertFalse(any("原文没有" in w for w in warnings))

    def test_word_map_rescues_irregular_forms(self):
        warnings = []
        items = [{"word": "go", "seg": 0,
                  "meanings": [{"pos": "v.", "meaning": "去"}]}]
        data = {"wordMap": [{"word": "go", "source": "went", "seg": 0}]}
        words = _clean_words(items, _word_tokens("He went home."), 0, 0, warnings,
                             word_map=_word_map(data))
        self.assertEqual([w["word"] for w in words], ["go"])
        self.assertFalse(any("原文没有" in w for w in warnings))

        warnings = []
        data = {"wordMap": [{"word": "banana", "source": "not-in-source"}]}
        words = _clean_words(items, _word_tokens("He went home."), 0, 0, warnings,
                             word_map=_word_map(data))
        self.assertEqual(words, [])
        self.assertTrue(any("原文没有" in w for w in warnings))
        self.assertEqual(_word_map({"wordMap": [{"word": "go", "source": "go"}]}), {})

    def test_repair_round_trip_keeps_prefix(self):
        system, user = 'SYSTEM', 'USER'
        raw = '{"words":[{"word":"go","seg":0,"meanings":[{"pos":"v.","meaning":"去"}]}]}'
        captured = []

        def fake_chat_messages(cfg, messages, timeout=None):
            captured.append(messages)
            return '{"wordMap":[{"word":"go","source":"went"}]}'

        with mock.patch.object(ai, 'chat_messages', side_effect=fake_chat_messages):
            mapping = _repair_word_map({}, system, user, raw, ['go'],
                                       _word_tokens('He went home.'))
        self.assertEqual(captured[0][:2], [
            {"role": "system", "content": system},
            {"role": "user", "content": user}])
        self.assertEqual([m['role'] for m in captured[0]], ['system', 'user', 'assistant', 'user'])
        self.assertEqual(mapping, {'go': 'went'})

        warnings = []
        words = _clean_words([{"word": "go", "seg": 0,
                               "meanings": [{"pos": "v.", "meaning": "去"}]}],
                             _word_tokens('He went home.'), 0, 0, warnings,
                             word_map=mapping)
        self.assertEqual([w['word'] for w in words], ['go'])

    def test_clean_words_filters_pronunciations(self):
        items = [{
            "word": "latency", "seg": 0,
            "meanings": [{"pos": "n.", "meaning": "延迟"}],
            "pronunciations": [
                {"accent": "us", "ipa": "/ˈleɪtənsi/"},
                {"accent": "us", "ipa": "/duplicate/"},
                {"accent": "fr", "ipa": "/fʁɑ̃s/"},
                {"accent": "uk", "ipa": "  "},
                {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"},
                "not an object",
            ],
        }]

        words = _clean_words(items, _word_tokens("The latency is high."), 0, 0, [])

        self.assertEqual(words[0]["pronunciations"], [
            {"accent": "us", "ipa": "/ˈleɪtənsi/"},
            {"accent": "uk", "ipa": "/ˈleɪ.tən.si/"}])

    def test_clean_words_normalizes_examples_and_legacy_meanings(self):
        items = [
            {
                "word": "latency", "seg": 0,
                "meanings": [{
                    "pos": "n.", "definition_en": "delay before a response", "meaning": "延迟",
                    "examples": [
                        "Low latency is important.",
                        {"en": "The latency is high.", "zh": "延迟很高。"},
                        {"source": "Measure the latency.", "target": "测量延迟。"},
                        "   ",
                        "This fourth example is omitted.",
                        123,
                    ],
                }],
            },
            {"word": "accuracy", "seg": 1, "meanings": ["准确率"]},
        ]

        words = _clean_words(items, _word_tokens("Latency and accuracy matter."), 0, 1, [])

        self.assertEqual(words[0]["meanings"][0]["examples"], [
            {"en": "Low latency is important.", "zh": ""},
            {"en": "The latency is high.", "zh": "延迟很高。"},
            {"en": "Measure the latency.", "zh": "测量延迟。"},
        ])
        self.assertEqual(words[1]["meanings"], [{
            "pos": "", "definition_en": "", "meaning": "准确率", "examples": []}])

    def test_clean_words_discards_non_list_meanings_and_keeps_valid_entries(self):
        for malformed in (1, True, {"meaning": "延迟"}, "延迟"):
            with self.subTest(meanings=malformed):
                items = [
                    {"word": "latency", "seg": 0, "meanings": malformed},
                    {"word": "accuracy", "seg": 1, "meanings": ["准确率"]},
                ]
                warnings = []

                words = _clean_words(
                    items, _word_tokens("Latency and accuracy matter."), 0, 1, warnings)

                self.assertEqual([w["word"] for w in words], ["accuracy"])
                self.assertEqual(words[0]["meanings"], [{
                    "pos": "", "definition_en": "", "meaning": "准确率", "examples": []}])
                self.assertTrue(any("latency" in w and "没有释义" in w for w in warnings))

    def test_clean_words_discards_html_examples(self):
        items = [{
            "word": "latency", "seg": 0,
            "meanings": [{
                "pos": "n.", "meaning": "延迟",
                "examples": [
                    '<img src="x" onerror="alert(1)">',
                    {"en": '<script>alert("x")</script>', "zh": "恶意脚本"},
                    {"en": "Low latency is important.", "zh": "低延迟很重要。"},
                ],
            }],
        }]

        words = _clean_words(items, _word_tokens("The latency is high."), 0, 0, [])

        self.assertEqual(words[0]["meanings"][0]["examples"], [
            {"en": "Low latency is important.", "zh": "低延迟很重要。"},
        ])

    def test_bad_json_aborts_without_returning_unsaved_content(self):
        with mock.patch("lrcstudio.engine.enrich.ai.chat_messages", return_value="not json"):
            with self.assertRaisesRegex(RuntimeError, "全部失败"):
                enrich(self.rows, {"model": "mock"}, title="Demo")
        self.assertTrue(all(not row.zh for row in self.rows))


if __name__ == "__main__":
    unittest.main()
