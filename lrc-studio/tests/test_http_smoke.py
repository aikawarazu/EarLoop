"""无头 HTTP 壳的冒烟测试（不依赖 ffmpeg）。"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from lrcstudio.engine import media
from lrcstudio.transport.http import make_server


class HttpSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = make_server("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_allow_root_covers_new_files(self):
        with tempfile.TemporaryDirectory() as td:
            media.allow_root(td)
            target = Path(td) / "new.exact.m4a"
            target.write_bytes(b"x")
            self.assertTrue(media.is_allowed(str(target)))

    def post(self, name, payload):
        req = urllib.request.Request(
            f"{self.base}/api/{name}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read())

    def test_env_and_static(self):
        status, data = self.post("env", {})
        self.assertEqual(status, 200)
        self.assertIn(data.get("mode"), ("http", "desktop"))
        with urllib.request.urlopen(self.base + "/", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn(b"LRC Studio", resp.read())

    def test_read_subtitle_and_check(self):
        status, data = self.post("read_subtitle_text", {
            "name": "a.lrc", "text": "[00:00.00]hello | 你好\n[00:01.00]bye | 再见"})
        self.assertEqual(status, 200)
        self.assertEqual(len(data["sentences"]), 2)
        for row in data["sentences"]:
            self.assertGreater(row["end"], row["start"], "LRC 导入必须补齐终点")
        status, report = self.post("check", {
            "sentences": data["sentences"], "duration": 3.0})
        self.assertEqual(status, 200)
        self.assertIn("issues", report)

    def test_upload_and_range(self):
        raw = b"ID3demo-bytes"
        req = urllib.request.Request(
            self.base + "/api/upload", data=raw,
            headers={"X-File-Name": "demo.mp3"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            self.assertEqual(resp.status, 201)
            up = json.loads(resp.read())
        self.assertEqual(up["size"], len(raw))
        media.allow(up["path"])   # 正常流程由 load() 登记；这里只测 Range

        from urllib.parse import quote
        media_url = f"{self.base}/media?p={quote(up['path'])}"
        req = urllib.request.Request(media_url, headers={"Range": "bytes=0-3"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.read(), raw[:4])
            self.assertEqual(resp.headers.get("Content-Range"),
                             f"bytes 0-3/{len(raw)}")

    def test_unknown_method(self):
        req = urllib.request.Request(
            self.base + "/api/nope", data=b"{}",
            headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
