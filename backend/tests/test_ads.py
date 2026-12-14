from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.hub import ads, store
from backend.hub.config import Config
from lrcstudio.engine.pack import empty_content


class AdCutTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = Config(data=self.root / "data", legacy_roots=[])
        self.sid = store.create_series(self.cfg, "去广告测试")["id"]
        audio = self.root / "a.mp3"
        audio.write_bytes(b"ID3fake")
        lrc = self.root / "a.lrc"
        lrc.write_text(
            "[00:00.00]This episode is sponsored by Carvana. | 本节目由 Carvana 赞助。\n"
            "[00:02.00]Sell your car today on Carvana. | 今天就在 Carvana 卖车。\n"
            "[00:04.00]Hello and welcome to Coffee Break English. | 欢迎来到咖啡英语。\n"
            "[00:06.00]Today we learn a useful word. | 今天我们学一个有用的词。\n"
            "[00:09.00]See you next time. | 下次见。\n",
            encoding="utf-8")
        store.add_units_from_files(self.cfg, self.sid, [audio, lrc])
        unit = store.load_unit(self.cfg, self.sid, "u001")
        unit["duration"] = 10.0
        for track in unit.get("audio") or []:
            track["duration"] = 10.0
        store.save_unit(self.cfg, self.sid, "u001", unit)
        content = empty_content("u001", "去广告测试")
        content["words"] = [
            {"word": "sponsor", "meanings": [{"pos": "n.", "meaning": "赞助"}], "seg": 0},
            {"word": "welcome", "meanings": [{"pos": "v.", "meaning": "欢迎"}], "seg": 2},
        ]
        store.save_content(self.cfg, self.sid, "u001", content)

    def tearDown(self):
        self.td.cleanup()

    def _patch_ai(self, payload: str):
        return patch("backend.hub.ads.chat", return_value=payload)

    def test_detect_returns_time_range(self):
        payload = '{"ads":[{"from":0,"to":1,"kind":"sponsor","reason":"赞助口播"}]}'
        with self._patch_ai(payload), \
                patch("backend.hub.ads._model_name", return_value="fake"):
            found = ads.detect_unit_ads(self.cfg, self.sid, "u001")
        self.assertEqual(found["model"], "fake")
        self.assertEqual(len(found["segments"]), 1)
        seg = found["segments"][0]
        self.assertEqual((seg["start"], seg["end"]), (0.0, 4.0))
        self.assertEqual(found["removedSec"], 4.0)
        self.assertFalse(found["tooMuch"])

    def test_cut_removes_rows_and_remaps_content(self):
        def fake_cut(src, dst, keep, video):
            Path(dst).write_bytes(b"ID3new")

        payload = '{"ads":[{"from":0,"to":1,"kind":"sponsor","reason":"赞助口播"}]}'
        with self._patch_ai(payload), \
                patch("backend.hub.ads._model_name", return_value="fake"), \
                patch("backend.hub.ads._cut_media", side_effect=fake_cut), \
                patch("backend.hub.ads.probe_duration", return_value=6.0):
            result = ads.cut_unit_ads(self.cfg, self.sid, "u001")

        self.assertTrue(result["applied"])
        self.assertEqual(result["before"], 5)
        self.assertEqual(result["after"], 3)
        self.assertEqual(result["removedSec"], 4.0)
        self.assertEqual(result["duration"], 6.0)

        _, _, _, rows, _ = store.get_subtitle(self.cfg, self.sid, "u001")
        self.assertEqual(len(rows), 3)
        self.assertAlmostEqual(rows[0].start, 0.0, places=2)
        self.assertTrue(rows[0].en.startswith("Hello and welcome"))

        unit = store.load_unit(self.cfg, self.sid, "u001")
        self.assertTrue((unit.get("audio") or [])[0]["url"].endswith(".mp3"))
        self.assertIn("adCut", unit)
        content = store.load_content(self.cfg, self.sid, unit)
        self.assertEqual([w["word"] for w in content["words"]], ["welcome"])
        self.assertEqual(content["words"][0]["seg"], 0)
        self.assertEqual(len(content["text"]), 1)
        self.assertEqual([line["seg"] for line in content["text"][0]["lines"]], [0, 1, 2])
        self.assertTrue(unit["lessonLabel"].endswith("3 句"))

    def test_series_batch_cuts_all_kinds_by_default(self):
        segs = [
            {"start": 0, "end": 2, "duration": 2, "kind": "sponsor"},
            {"start": 4, "end": 6, "duration": 2, "kind": "selfpromo"},
        ]
        calls = []

        def fake_cut(cfg, sid, uid, *, segments=None, **kwargs):
            calls.append(segments)
            return {"removedSec": sum(s.get("duration", 0) for s in segments or []),
                    "warnings": []}

        with patch("backend.hub.ads.detect_unit_ads", return_value={
                "segments": segs, "removedSec": 4.0,
                "tooMuch": False, "warnings": []}), \
                patch("backend.hub.ads.cut_unit_ads", side_effect=fake_cut):
            result = ads.ads_series(self.cfg, self.sid, apply=True)

        self.assertEqual(len(calls), 1)
        self.assertEqual([s["kind"] for s in calls[0]], ["sponsor", "selfpromo"])
        self.assertEqual(result["skippedKinds"], 0)
        self.assertEqual(result["removedSec"], 4.0)

    def test_series_batch_respects_kind_selection(self):
        segs = [
            {"start": 0, "end": 2, "duration": 2, "kind": "sponsor"},
            {"start": 4, "end": 6, "duration": 2, "kind": "selfpromo"},
        ]
        calls = []

        def fake_cut(cfg, sid, uid, *, segments=None, **kwargs):
            calls.append(segments)
            return {"removedSec": 2.0, "warnings": []}

        with patch("backend.hub.ads.detect_unit_ads", return_value={
                "segments": segs, "removedSec": 4.0,
                "tooMuch": False, "warnings": []}), \
                patch("backend.hub.ads.cut_unit_ads", side_effect=fake_cut):
            result = ads.ads_series(self.cfg, self.sid, apply=True,
                                    kinds=["sponsor"])

        self.assertEqual(len(calls), 1)
        self.assertEqual([s["kind"] for s in calls[0]], ["sponsor"])
        self.assertEqual(result["skippedKinds"], 1)
        self.assertEqual(result["removedSec"], 2.0)

    def test_cut_refuses_when_detection_covers_most_audio(self):
        payload = '{"ads":[{"from":0,"to":4,"kind":"sponsor","reason":"全部"}]}'
        with self._patch_ai(payload), \
                patch("backend.hub.ads._model_name", return_value="fake"):
            found = ads.detect_unit_ads(self.cfg, self.sid, "u001")
        self.assertTrue(found["tooMuch"])
        with self.assertRaises(ValueError):
            ads.cut_unit_ads(self.cfg, self.sid, "u001",
                             segments=found["segments"])


if __name__ == "__main__":
    unittest.main()
