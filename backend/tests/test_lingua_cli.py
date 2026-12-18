import tempfile
import unittest
from pathlib import Path

from backend.hub import store
from backend.hub.config import Config
from tools.lingua import build_manifest


class TestResourceManifest(unittest.TestCase):
    def test_manifest_has_three_version_fields(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(data=Path(td))
            series = store.create_series(cfg, "测试", "demo")
            sid = series["id"]
            media = cfg.courses / sid / "media"
            media.mkdir(parents=True, exist_ok=True)
            (media / "t1.deadbeef.m4a").write_bytes(b"hello")
            m = build_manifest(cfg, sid, "1.2.3", "https://cdn.example/", "https://cdn.example")
            self.assertEqual(m["kind"], "lingua-resource")
            self.assertEqual(m["version"], "1.2.3")
            self.assertTrue(m["rev"])
            self.assertEqual(m["resourceBase"], "https://cdn.example")
            self.assertGreaterEqual(m["bytes"], 5)
            track = [f for f in m["files"] if f["path"].endswith(".m4a")][0]
            self.assertEqual(len(track["sha256"]), 64)
            self.assertEqual(track["mime"], "audio/mp4")


    def test_audio_errors_requires_exact_m4a(self):
        import json
        from tools.lingua import audio_errors
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(data=Path(td))
            series = store.create_series(cfg, "测试", "demo")
            sid = series["id"]
            (cfg.courses / sid / "episodes").mkdir(exist_ok=True)
            (cfg.courses / sid / "episodes" / "u001.json").write_text(
                json.dumps({"id": "u001", "audio": [{"url": "media/x.mp3"}]}), encoding="utf-8")
            series["units"] = [{"id": "u001", "index": 1, "title": "u"}]
            store.write_json(cfg.courses / sid / "series.json", series)
            self.assertEqual(len(audio_errors(cfg)), 1)
            (cfg.courses / sid / "media").mkdir(exist_ok=True)
            (cfg.courses / sid / "media" / "x.exact.m4a").write_bytes(b"x")
            self.assertEqual(audio_errors(cfg), [])

    def test_resource_card_is_metadata_only(self):
        from tools.lingua import resource_card_html
        html = resource_card_html(
            {"id": "demo", "title": "T&T", "subtitle": "s", "unitCount": 3,
             "bytes": 1048576, "version": "1.0.0", "rev": "abc", "license": "cc"},
            "https://cdn.example/demo/manifest.json", "https://cdn.example/web/")
        self.assertIn("T&amp;T", html)
        self.assertIn("manifest=https%3A%2F%2Fcdn.example%2Fdemo%2Fmanifest.json", html)
        self.assertIn("复制资源地址", html)

    def test_missing_series_raises(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(data=Path(td))
            with self.assertRaises(ValueError):
                build_manifest(cfg, "nope", "1.0.0", "https://cdn.example", "")


if __name__ == "__main__":
    unittest.main()
