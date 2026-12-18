from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


class BatchAsrTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.root = Path(self.td)
        self.cfg = Config(data=self.root / "data", legacy_roots=[],
                          host="127.0.0.1", port=0)
        self.srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.td, ignore_errors=True)

    def post(self, path, obj=None, raw=None, headers=None):
        data = raw if raw is not None else json.dumps(obj or {}).encode()
        h = {"Content-Type": "application/json"} if raw is None else {}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.loads(response.read())

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=20) as response:
            return response.status, json.loads(response.read())

    def upload(self, name, data):
        return self.post(
            "/api/v1/upload", raw=data,
            headers={"X-File-Name": name})[1]

    def make_series(self, count=1):
        files = []
        for index in range(count):
            uid = f"u{index + 1:03d}"
            audio = self.upload(f"lesson{index + 1}.mp3", b"ID3fake-audio")
            lrc = self.upload(
                f"lesson{index + 1}.lrc",
                f"[00:00.00]Hello. | 你好\n[00:02.00]Bye. | 再见\n".encode())
            files.extend([audio["fileId"], lrc["fileId"]])
        _, series = self.post("/api/v1/series", {
            "title": "批量重识别测试", "files": files})
        return series["id"]

    def wait_job(self, job_id):
        payload = {}
        for _ in range(100):
            _, payload = self.get(f"/api/v1/jobs/{job_id}")
            if payload["status"] in ("done", "failed", "cancelled"):
                return payload
            time.sleep(0.05)
        self.fail(f"任务未结束：{payload}")

    def test_batch_asr_saves_version_and_deactivates_stale_content(self):
        from backend.hub import store
        from lrcstudio.engine.pack import empty_content

        sid = self.make_series()
        unit = store.load_unit(self.cfg, sid, "u001")
        store.save_content(self.cfg, sid, "u001", empty_content("u001", unit["title"]))
        calls = []

        def fake_align(path, opts, *, on_progress=None, cancel=None):
            calls.append((path, opts, cancel))
            if on_progress:
                on_progress(50.0, "1 句")
            return {"sentences": [
                {"start": 0.0, "end": 2.5, "en": "Hello. Bye.", "zh": ""}
            ]}

        with patch.object(self.srv.studio, "align", side_effect=fake_align):
            status, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "asr", "model": "small.en", "lang": "en",
                "beamSize": 1, "cpuThreads": 8,
                "wordTimestamps": True, "mergeFragments": True,
                "vadMinSilenceMs": 2000, "vadSpeechPadMs": 400,
                "logProbThreshold": -0.9, "conditionOnPreviousText": False,
            })
            self.assertEqual(status, 202)
            self.assertEqual(job["calls"], 0)
            payload = self.wait_job(job["jobId"])

        self.assertEqual(payload["status"], "done", payload)
        self.assertEqual(payload["result"]["ok"], 1, payload)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["model"], "small.en")
        self.assertEqual(calls[0][1]["beamSize"], 1)
        self.assertEqual(calls[0][1]["cpuThreads"], 8)
        self.assertEqual(calls[0][1]["vadMinSilenceMs"], 2000)
        self.assertEqual(calls[0][1]["vadSpeechPadMs"], 400)
        self.assertEqual(calls[0][1]["logProbThreshold"], -0.9)
        self.assertFalse(calls[0][1]["conditionOnPreviousText"])
        unit = store.load_unit(self.cfg, sid, "u001")
        pack = unit["audio"][0]["subtitles"][0]
        self.assertEqual(pack["version"], 2)
        self.assertEqual(pack["source"], "whisper-asr")
        self.assertEqual(unit["sentenceCount"], 1)
        self.assertEqual(unit["contentRef"], "")
        self.assertEqual(unit["contentBeforeAsr"], "content/u001.json")
        self.assertTrue((store.series_dir(self.cfg, sid) / unit["contentBeforeAsr"]).is_file())
        self.assertEqual(payload["result"]["units"][0]["contentDeactivated"], True)

    def test_batch_asr_keeps_content_when_sentence_shape_is_unchanged(self):
        from backend.hub import store
        from lrcstudio.engine.pack import empty_content

        sid = self.make_series()
        unit = store.load_unit(self.cfg, sid, "u001")
        store.save_content(self.cfg, sid, "u001", empty_content("u001", unit["title"]))

        def fake_align(path, opts, *, on_progress=None, cancel=None):
            return {"sentences": [
                {"start": 0.0, "end": 1.0, "en": "Hello.", "zh": "你好"},
                {"start": 2.0, "end": 3.0, "en": "Bye.", "zh": "再见"},
            ]}

        with patch.object(self.srv.studio, "align", side_effect=fake_align):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {"op": "asr"})
            payload = self.wait_job(job["jobId"])

        self.assertEqual(payload["status"], "done", payload)
        unit = store.load_unit(self.cfg, sid, "u001")
        self.assertEqual(unit["contentRef"], "content/u001.json")
        self.assertNotIn("contentBeforeAsr", unit)
        self.assertFalse(payload["result"]["units"][0]["contentDeactivated"])

    def test_batch_asr_continues_after_unit_failure(self):
        from backend.hub import store

        sid = self.make_series(2)
        calls = []

        def fake_align(path, opts, *, on_progress=None, cancel=None):
            calls.append(path)
            if len(calls) == 1:
                raise RuntimeError("识别失败")
            return {"sentences": [{"start": 0.0, "end": 1.0, "en": "OK.", "zh": ""}]}

        with patch.object(self.srv.studio, "align", side_effect=fake_align):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {"op": "asr"})
            payload = self.wait_job(job["jobId"])

        self.assertEqual(payload["status"], "done", payload)
        self.assertEqual(payload["result"]["ok"], 1, payload)
        self.assertEqual(payload["result"]["failed"], 1, payload)
        self.assertEqual(store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]["version"], 1)
        self.assertEqual(store.load_unit(self.cfg, sid, "u002")["audio"][0]["subtitles"][0]["version"], 2)

    def test_batch_asr_rejects_unknown_model(self):
        sid = self.make_series()
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post(f"/api/v1/series/{sid}/batch", {
                "op": "asr", "model": "../bad-model"})
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
