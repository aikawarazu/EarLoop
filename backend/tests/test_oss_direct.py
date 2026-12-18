"""OSS 直连改造测试：资源 URL 直接是 OSS 预签名地址，不经过 Hub 中转。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.hub import pack, store
from backend.hub.api_legacy import ApiLegacy
from backend.hub.config import Config


class FakeOSS:
    """满足 media_ref 所需的最小远端后端。"""

    name = "oss"
    remote = True

    def presigned_url(self, key, ttl=3600, *, method="GET", content_type=""):
        return f"http://oss.example/{key}?X-Amz-Expires={ttl}"

    def ensure_bucket(self):
        pass


class OssDirectTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = Config(data=self.root / "data", legacy_roots=[])
        self.cfg._storage = FakeOSS()
        self.series = store.create_series(self.cfg, "Direct")
        self.sid = self.series["id"]
        audio = self.root / "lesson.mp3"
        audio.write_bytes(b"ID3fake-audio")
        lrc = self.root / "lesson.lrc"
        lrc.write_text("[00:00.00]hello | 你好\n[00:01.00]bye | 再见\n", encoding="utf-8")
        units = store.add_units_from_files(self.cfg, self.sid, [audio, lrc])
        self.uid = units[0]["id"]
        store.save_content(self.cfg, self.sid, self.uid,
                           store.empty_content(self.uid, "Lesson"))

    def tearDown(self):
        self.td.cleanup()

    def test_use_oss_flag(self):
        self.assertTrue(self.cfg.use_oss)

    def test_media_ref_points_directly_to_oss(self):
        url = pack.media_ref(self.cfg, self.sid, "media/a.m4a")
        self.assertTrue(url.startswith("http://oss.example/courses/"), url)
        self.assertIn(f"/{self.sid}/media/a.m4a?", url)
        # 外链 / idb 原样保留
        self.assertEqual(pack.media_ref(self.cfg, self.sid, "https://cdn/x.mp3"),
                         "https://cdn/x.mp3")
        self.assertEqual(pack.media_ref(self.cfg, self.sid, "idb:abc"), "idb:abc")

    def test_course_object_key_rejects_traversal(self):
        with self.assertRaises(ValueError):
            pack.course_object_key(self.cfg, self.sid, "../../secret.txt")

    def test_course_json_urls_point_to_oss(self):
        course = pack.course_json(self.cfg, self.sid, "http://hub/library/")
        unit = course["units"][0]
        self.assertTrue(unit["audio"][0]["url"].startswith("http://oss.example/"))
        self.assertTrue(unit["contentRef"].startswith("http://oss.example/"))
        self.assertIn(f"/{self.sid}/content/{self.uid}.json?", unit["contentRef"])
        for pack_meta in unit["audio"][0].get("subtitles") or []:
            if pack_meta.get("file"):
                self.assertTrue(pack_meta["file"].startswith("http://oss.example/"))

    def test_pwa_series_poster_points_to_oss(self):
        unit = store.load_unit(self.cfg, self.sid, self.uid)
        unit["poster"] = "media/poster.jpg"
        store.save_unit(self.cfg, self.sid, self.uid, unit)
        series = pack.pwa_series(self.cfg, self.sid)
        self.assertTrue(series["units"][0]["poster"].startswith("http://oss.example/"))
        self.assertIn("media/poster.jpg", series["units"][0]["poster"])

    def test_episode_rewrite_direct_and_drops_inline_content(self):
        unit = {
            "poster": "media/p.jpg",
            "contentRef": "content/u001.json",
            "content": {"lead": {}},
            "audio": [{"id": "t-audio", "url": "media/a.m4a",
                       "lrc": "subtitles/a.lrc", "poster": "media/p.jpg"}],
            "subtitles": [{"file": "subtitles/a.lrc"}, {"lrc": "subtitles/b.lrc"}],
        }
        ApiLegacy._rewrite_episode_for_oss(self.cfg, self.sid, unit)
        self.assertNotIn("content", unit)
        self.assertTrue(unit["poster"].startswith("http://oss.example/"))
        self.assertTrue(unit["contentRef"].startswith("http://oss.example/"))
        track = unit["audio"][0]
        for field in ("url", "lrc", "poster"):
            self.assertTrue(track[field].startswith("http://oss.example/"), track[field])
        for sub in unit["subtitles"]:
            self.assertTrue(sub["file"].startswith("http://oss.example/"))
            self.assertTrue(sub["lrc"].startswith("http://oss.example/"))
            self.assertEqual(sub["file"], sub["lrc"])


if __name__ == "__main__":
    unittest.main()
