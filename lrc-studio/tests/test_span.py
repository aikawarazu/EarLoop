import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine.span import attach_spans, locate_span


class Row:
    def __init__(self, en):
        self.en = en


class SpanTest(unittest.TestCase):
    def test_phrase_match(self):
        en = "And I had to create a protective layer for myself."
        got = locate_span(en, "protective layer")
        self.assertIsNotNone(got)
        self.assertEqual(en[got[0]:got[1]], "protective layer")
        self.assertEqual((got[2], got[3]), (6, 8))

    def test_case_and_punctuation(self):
        en = "He said, “Get started!” and left."
        got = locate_span(en, "get started")
        self.assertIsNotNone(got)
        self.assertEqual((got[2], got[3]), (2, 4))

    def test_hyphenated_phrase(self):
        got = locate_span("It is a well-known problem.", "well-known")
        self.assertIsNotNone(got)
        self.assertEqual((got[2], got[3]), (3, 4))

    def test_alphanumeric_token(self):
        # 词内数字（A1 / S05E09）不能被拆开，否则整句例句定位失败。
        got = locate_span("Please have an A1 day.", "have an A1 day")
        self.assertIsNotNone(got)
        self.assertEqual(got[2], 1)
        self.assertEqual(got[3], 5)
        self.assertIsNotNone(locate_span("Breaking Bad S05E09 aired.", "Bad S05E09"))

    def test_missing_returns_none(self):
        self.assertIsNone(locate_span("Hello world.", "not here"))

    def test_grammar_span_uses_original_example_first(self):
        content = {"grammar": [{
            "title": "go home",
            "examples": ["But we can go home."],
            "seg": 0,
        }]}
        rows = [Row("But we can go home.")]
        self.assertEqual(attach_spans(content, rows), 1)
        self.assertEqual(content["grammar"][0]["tokenStart"], 0)
        self.assertEqual(content["grammar"][0]["tokenEnd"], 5)

    def test_grammar_span_punctuated_full_sentence(self):
        content = {"grammar": [{
            "title": "一般现在时",
            "examples": ["The app is fast."],
            "seg": 0,
        }]}
        rows = [Row("The app is fast.")]
        self.assertEqual(attach_spans(content, rows), 1)
        self.assertEqual((content["grammar"][0]["tokenStart"],
                          content["grammar"][0]["tokenEnd"]), (0, 4))

    def test_attach_spans_grammar_fallback(self):
        content = {"grammar": [{"title": "一般现在时", "structure": "主语 + swings open",
                                "examples": ["This example is not in the sentence."], "seg": 0}]}
        rows = [Row("Driver's door swings open and work boots plant the blacktop.")]
        self.assertEqual(attach_spans(content, rows), 1)
        self.assertEqual(content["grammar"][0]["tokenStart"], 2)


if __name__ == "__main__":
    unittest.main()
