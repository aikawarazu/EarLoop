from __future__ import annotations

import functools
import http.server
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from backend.hub import langstu, store
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


def _write_fixture(root: Path) -> Path:
    (root / "content").mkdir(parents=True)
    (root / "subs").mkdir()
    (root / "media").mkdir()
    (root / "media" / "u001.mp3").write_bytes(b"ID3fake-audio")
    (root / "subs" / "u001.lrc").write_text(
        "[00:00.00]hello | 你好\n[00:01.00]world | 世界\n",
        encoding="utf-8",
    )
    (root / "content" / "u001.json").write_text(json.dumps({
        "title": "Demo Lesson",
        "text": [{"lesson": 1, "lines": [{"en": "Hello world", "zh": "你好世界"}]}],
        "words": [{"word": "hello", "meanings": [{"meaning": "你好"}]}],
    }, ensure_ascii=False), encoding="utf-8")
    (root / "demo.json").write_text(json.dumps({
        "schemaVersion": 1,
        "specVersion": "1.0",
        "id": "demo",
        "kind": "single",
        "title": "Demo Langstu",
        "source": {"license": "test"},
        "units": [{
            "id": "u001",
            "index": 1,
            "title": "Hello",
            "lessonLabel": "Lesson 1",
            "audio": [{
                "variant": "main",
                "label": "原声",
                "url": "media/u001.mp3",
                "lrc": "subs/u001.lrc",
            }],
            "contentRef": "content/u001.json",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    (root / "index.json").write_text(json.dumps({
        "schemaVersion": 1,
        "specVersion": "1.0",
        "type": "source-site",
        "id": "demo-site",
        "name": "Demo Site",
        "license": "test",
        "albums": [{"id": "demo", "title": "Demo Langstu", "url": "demo.json"}],
    }, ensure_ascii=False), encoding="utf-8")
    return root / "index.json"


class LangstuImportTest(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.src = _write_fixture(self.td / "src")
        self.cfg = Config(data=self.td / "data", legacy_roots=[])

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def test_local_import_keeps_content_and_subtitles(self):
        result = langstu.import_source(self.cfg, self.src)
        self.assertEqual(len(result["imported"]), 1, result)
        sid = result["imported"][0]["id"]
        series = store.load_series(self.cfg, sid)
        self.assertEqual(series["title"], "Demo Langstu")
        self.assertEqual(series["source"]["langstu"]["id"], "demo")
        unit = store.load_unit(self.cfg, sid, "u001")
        self.assertTrue(unit["audio"][0]["url"].startswith("media/"))
        self.assertTrue(unit["audio"][0]["subtitles"])
        content = store.load_content(self.cfg, sid, unit)
        self.assertEqual(content["words"][0]["word"], "hello")
        self.assertEqual(content["text"][0]["lines"][0]["en"], "Hello world")

        # 同一来源再次导入应跳过，而不是生成 demo-2
        again = langstu.import_source(self.cfg, self.src)
        self.assertEqual(again["imported"], [])
        self.assertEqual(again["skipped"][0]["id"], sid)

    def test_directory_source_finds_index(self):
        result = langstu.import_source(self.cfg, self.src.parent)
        self.assertEqual(len(result["imported"]), 1, result)

    def test_http_source_downloads_content_and_lrc_without_media(self):
        handler = functools.partial(
            http.server.SimpleHTTPRequestHandler, directory=str(self.src.parent))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/index.json"
            result = langstu.import_source(self.cfg, url)
            self.assertEqual(len(result["imported"]), 1, result)
            sid = result["imported"][0]["id"]
            unit = store.load_unit(self.cfg, sid, "u001")
            self.assertTrue(unit["audio"][0]["url"].startswith("http://"))
            self.assertTrue(unit["audio"][0]["subtitles"])
            self.assertTrue(unit["audio"][0]["subtitles"][0]["file"].startswith("subtitles/"))
            self.assertEqual(
                store.load_content(self.cfg, sid, unit)["words"][0]["word"], "hello")
        finally:
            server.shutdown()
            server.server_close()

    def test_api_import(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            import urllib.request
            req = urllib.request.Request(
                f"http://127.0.0.1:{srv.server_address[1]}/api/v1/import/langstu",
                data=json.dumps({"url": str(self.src)}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                self.assertEqual(r.status, 201)
                payload = json.loads(r.read())
            self.assertEqual(len(payload["imported"]), 1, payload)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
