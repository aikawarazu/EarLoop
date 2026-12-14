from __future__ import annotations

import functools
import http.server
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from backend.hub import langstu, pack, store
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


def _serve(directory: Path, *, fail_media: bool = False):
    """起一个本地静态服务，并记录被请求的媒体 URL。"""
    hits: list[str] = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path.lower().endswith(".mp3"):
                hits.append(self.path)
                if fail_media:
                    self.send_error(500, "media down")
                    return
            super().do_GET()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, hits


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

    def test_remote_import_keeps_external_media_and_marks_external_delivery(self):
        server, hits = _serve(self.src.parent)
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/index.json"
            result = langstu.import_source(self.cfg, url)
        finally:
            server.shutdown()
            server.server_close()

        self.assertEqual("imported", result["status"])
        self.assertTrue(result["ok"])
        row = result["imported"][0]
        self.assertEqual("external", row["delivery"])
        sid = row["id"]
        self.assertEqual("external", store.load_series(self.cfg, sid)["delivery"])
        unit = store.load_unit(self.cfg, sid, "u001")
        self.assertTrue(unit["audio"][0]["url"].startswith("http://"))
        media = store.series_dir(self.cfg, sid) / "media"
        self.assertEqual([], [p for p in media.rglob("*") if p.is_file()])
        self.assertEqual([], hits, "默认不应下载外链媒体")

        snapshot = store.library_snapshot(self.cfg, use_cache=False)
        self.assertEqual("external", snapshot["series"][0]["delivery"])
        courses = pack.courses_payload(self.cfg)["courses"]
        self.assertEqual("external", courses[0]["delivery"])
        detail = pack.course_json(self.cfg, sid, "http://hub/library/x/")
        self.assertEqual("external", detail["delivery"])
        self.assertEqual({"external": 1}, result["summary"]["delivery"])

    def test_local_package_is_marked_local(self):
        result = langstu.import_source(self.cfg, self.src)
        row = result["imported"][0]
        self.assertEqual("local", row["delivery"])
        self.assertEqual("local", store.load_series(self.cfg, row["id"])["delivery"])

    def test_download_media_true_materializes_media_and_marks_local(self):
        server, hits = _serve(self.src.parent)
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/index.json"
            result = langstu.import_source(self.cfg, url, download_media=True)
        finally:
            server.shutdown()
            server.server_close()

        self.assertEqual([], result["errors"], result)
        row = result["imported"][0]
        self.assertEqual("local", row["delivery"])
        unit = store.load_unit(self.cfg, row["id"], "u001")
        self.assertTrue(unit["audio"][0]["url"].startswith("media/"))
        self.assertTrue(hits, "download_media=True 应实际拉取媒体")

    def test_media_download_failure_rolls_back_album(self):
        server, _ = _serve(self.src.parent, fail_media=True)
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/index.json"
            result = langstu.import_source(self.cfg, url, download_media=True)
        finally:
            server.shutdown()
            server.server_close()

        self.assertEqual("failed", result["status"])
        self.assertEqual([], result["imported"])
        self.assertIn("音频", result["errors"][0]["error"])
        self.assertEqual([], store.list_series_dirs(self.cfg))
        self.assertEqual([], list(self.cfg.inbox.iterdir()))

    def test_media_budget_limit_reports_clear_error(self):
        server, _ = _serve(self.src.parent)
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/index.json"
            result = langstu.import_source(self.cfg, url, download_media=True,
                                           max_media_bytes=4)
        finally:
            server.shutdown()
            server.server_close()

        self.assertEqual("failed", result["status"])
        self.assertIn("上限", result["errors"][0]["error"])
        self.assertEqual([], store.list_series_dirs(self.cfg))

    def test_album_limit_truncates_and_marks_skipped(self):
        root = self.td / "multi"
        shutil.copytree(self.src.parent, root)
        second = json.loads((root / "demo.json").read_text(encoding="utf-8"))
        second["id"] = "demo2"
        second["title"] = "Demo Two"
        (root / "demo2.json").write_text(
            json.dumps(second, ensure_ascii=False), encoding="utf-8")
        (root / "index.json").write_text(json.dumps({
            "schemaVersion": 1, "specVersion": "1.0", "type": "source-site",
            "id": "multi", "name": "Multi", "license": "test",
            "albums": [
                {"id": "demo", "title": "Demo", "url": "demo.json"},
                {"id": "demo2", "title": "Demo 2", "url": "demo2.json"},
            ],
        }, ensure_ascii=False), encoding="utf-8")

        result = langstu.import_source(self.cfg, root / "index.json", max_albums=1)
        self.assertTrue(result["truncated"])
        self.assertEqual("partial", result["status"])
        self.assertEqual(1, len(result["imported"]))
        self.assertEqual(1, len(result["skipped"]))
        self.assertIn("上限", result["skipped"][0]["reason"])
        self.assertEqual(1, len(store.list_series_dirs(self.cfg)))

    def test_unit_limit_blocks_album(self):
        src = self.td / "big.json"
        src.write_text(json.dumps({
            "id": "big", "title": "Big",
            "units": [{"id": "u001", "title": "1"},
                      {"id": "u002", "title": "2"}],
        }, ensure_ascii=False), encoding="utf-8")

        result = langstu.import_source(self.cfg, src, max_units=1)
        self.assertEqual("failed", result["status"])
        self.assertIn("单元数", result["errors"][0]["error"])
        self.assertEqual([], store.list_series_dirs(self.cfg))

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
