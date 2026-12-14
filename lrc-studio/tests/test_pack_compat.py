"""课程包与 langstu 规范的契约测试。"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from lrcstudio.engine.lrc import Sentence
from lrcstudio.engine.pack import build_pack, safe_id, verify_pack
from lrcstudio.service.session import StudioSession


def _audio(dir_: Path, name: str = "a.mp3") -> Path:
    p = dir_ / name
    p.write_bytes(b"ID3fake-audio")
    return p


def _sentence(en: str = "hello", zh: str = "你好") -> Sentence:
    return Sentence(0.0, 1.0, en, zh)


class PackCompatTest(unittest.TestCase):
    def test_safe_id_matches_langstu(self):
        for raw, expect in (("Demo Course", "demo-course"),
                            ("001 Hello World!", "001-hello-world"),
                            ("__x__", "p__x__")):
            got = safe_id(raw)
            self.assertEqual(got, expect)
            self.assertRegex(got, r"^[a-z0-9][a-z0-9_-]*$")

    def test_single_and_series_kind(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "one"
            course = build_pack(
                [{"audio": _audio(td), "title": "A", "sentences": [_sentence()],
                  "duration": 1.0}],
                {"id": "one", "title": "One"}, out)
            self.assertEqual(course["kind"], "single")
            self.assertEqual(json.loads((out / "index.json").read_text("utf-8"))
                             ["albums"][0]["kind"], "single")
            self.assertTrue(verify_pack(out)["ok"])

            out2 = td / "two"
            course2 = build_pack(
                [{"audio": _audio(td, "a.mp3"), "title": "A", "sentences": [_sentence()]},
                 {"audio": _audio(td, "b.mp3"), "title": "B", "sentences": [_sentence("hi", "嗨")]}],
                {"id": "two", "title": "Two"}, out2)
            self.assertEqual(course2["kind"], "series")
            self.assertEqual(len(course2["units"]), 2)

    def test_content_is_langstu_shape(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            content = {
                "lead": {"question": "Q", "warmup": "W", "goals": ["g"],
                         "summary": "S", "tips": "T"},
                "text": [{"lines": [{"en": "a", "zh": "甲"}]}],
                "words": [{"word": "hello", "seg": 0}],
                "phrases": [{"phrase": "a lot", "seg": 0}],
                "grammar": [{"title": "g", "structure": "s"}],
                "questions": [{"kind": "listen", "q": "?", "a": "!"}] * 4,
                "quiz": [{"q": "?", "options": ["a", "b", "c", "d"], "answer": 0}] * 6,
            }
            course = build_pack(
                [{"audio": _audio(td), "title": "A", "sentences": [_sentence()],
                  "content": content}],
                {"id": "c", "title": "C"}, out)
            unit = course["units"][0]
            for key in ("lead", "text", "words", "phrases", "grammar",
                        "questions", "quiz"):
                self.assertIn(key, json.loads((out / unit["contentRef"]).read_text("utf-8")))
            self.assertEqual(unit["counts"]["w"], 1)
            self.assertEqual(unit["counts"]["ph"], 1)
            self.assertEqual(unit["counts"]["q"], 4)
            self.assertEqual(unit["counts"]["qz"], 6)
            self.assertTrue(unit["counts"]["hasLead"])
            self.assertEqual(unit["lessonLabel"], "")   # 不再塞时长

    def test_video_track(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            video = td / "v.mp4"
            video.write_bytes(b"fake-mp4")
            out = td / "out"
            course = build_pack(
                [{"audio": _audio(td), "video": video, "title": "V",
                  "sentences": [_sentence()], "duration": 1.0}],
                {"id": "v", "title": "V"}, out)
            unit = course["units"][0]
            kinds = [t["kind"] for t in unit["audio"]]
            self.assertEqual(kinds, ["audio", "video"])
            self.assertEqual(unit["mediaKind"], "mixed")
            self.assertTrue((out / unit["audio"][1]["url"]).is_file())
            report = verify_pack(out)
            self.assertTrue(report["ok"])
            self.assertEqual(report["videos"], 1)

    def test_v2_pack_preserves_subtitle_identity_and_segmentation(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            segmentation = {"mode": "manual", "paragraphs": [{"start": 0, "end": 1}]}
            subtitles = [{"id": "main", "label": "英中", "file": "subtitles/u001.lrc",
                          "version": 4, "sha256": "source-sha", "segmentation": segmentation}]
            course = build_pack(
                [{"audio": _audio(td), "title": "A",
                  "sentences": [_sentence(), _sentence("bye", "再见")],
                  "subtitles": subtitles, "segmentation": segmentation}],
                {"id": "v2", "title": "V2"}, out)
            self.assertEqual(2, course["schemaVersion"])
            track = course["units"][0]["audio"][0]
            self.assertEqual("subtitles/u001.lrc", track["lrc"])
            self.assertEqual(subtitles, track["subtitles"])
            self.assertTrue(verify_pack(out)["ok"])

    def test_session_export_forwards_segmentation(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            audio = _audio(td)
            session = StudioSession(td / "work", td / "output")
            segmentation = {"mode": "auto", "maxSentences": 3,
                            "maxDurationMs": 15000, "breakOnPauseMs": 800,
                            "breakOnSentenceEnd": False}
            session.export_pack({
                "meta": {"id": "studio-v2", "title": "Studio V2"},
                "units": [{"audio": str(audio), "title": "A", "duration": 2,
                           "sentences": [_sentence().to_dict(), _sentence("bye", "再见").to_dict()],
                           "segmentation": segmentation}],
            })
            course = json.loads((td / "output" / "studio-v2" / "course.json")
                                .read_text("utf-8"))
            self.assertEqual(2, course["schemaVersion"])
            self.assertEqual(segmentation,
                             course["units"][0]["audio"][0]["subtitles"][0]["segmentation"])

    def test_session_export_generates_auto_segmentation_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            session = StudioSession(td / "work", td / "output")
            session.export_pack({
                "meta": {"id": "studio-auto", "title": "Studio Auto"},
                "units": [{"audio": str(_audio(td)), "title": "A", "duration": 1,
                           "sentences": [_sentence().to_dict()]}],
            })
            course = json.loads((td / "output" / "studio-auto" / "course.json")
                                .read_text("utf-8"))
            self.assertEqual(2, course["schemaVersion"])
            self.assertEqual("auto",
                             course["units"][0]["audio"][0]["subtitles"][0]
                             ["segmentation"]["mode"])

    def test_old_generated_kind_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            build_pack([{"audio": _audio(td), "title": "A",
                         "sentences": [_sentence()]}],
                       {"id": "x", "title": "X"}, out)
            course = json.loads((out / "course.json").read_text("utf-8"))
            course["kind"] = "generated"
            (out / "course.json").write_text(json.dumps(course, ensure_ascii=False),
                                             encoding="utf-8")
            report = verify_pack(out)
            self.assertFalse(report["ok"])
            self.assertTrue(any("kind" in e for e in report["errors"]))

    def test_langstu_hard_rules(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            course = build_pack(
                [{"audio": _audio(td), "title": "A", "sentences": [_sentence()]}],
                {"id": "Abc Def", "title": "Title"}, out)
            self.assertRegex(course["id"], r"^[a-z0-9][a-z0-9_-]*$")
            self.assertIn(course["kind"], ("series", "single"))
            self.assertTrue(course["title"])
            self.assertTrue(course["units"])
            self.assertTrue(all(u.get("audio") for u in course["units"]))


if __name__ == "__main__":
    unittest.main()
