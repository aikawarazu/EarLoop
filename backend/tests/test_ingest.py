"""添加课程：上传 / 直链 URL → 课程入库的端到端测试。"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from backend.hub import ingest, seekfix, store
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer
from lrcstudio.engine import media as studio_media
from lrcstudio.engine.align import ffmpeg_bin, has_ffmpeg


def _make_audio(path: Path) -> None:
    subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
         "-c:a", "libmp3lame", "-b:a", "64k", str(path)],
        check=True, timeout=60)


def _make_video(path: Path) -> None:
    subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=320x240:rate=15:duration=1.2",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-shortest", str(path)],
        check=True, timeout=60)


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


@unittest.skipUnless(has_ffmpeg(), "需要 ffmpeg 才能验证真实音视频处理")
class IngestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.mkdtemp()
        cls.root = Path(cls.td)
        cls.cfg = Config(data=cls.root / "data", legacy_roots=[],
                         host="127.0.0.1", port=0)
        cls.srv = HubServer(("127.0.0.1", 0), Handler, cls.cfg)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

        cls.files = cls.root / "files"
        cls.files.mkdir()
        _make_audio(cls.files / "lesson.mp3")
        _make_video(cls.files / "clip.mp4")
        (cls.files / "clip.srt").write_text(
            "1\n00:00:00,000 --> 00:00:00,600\nHello there.\n你好。\n\n"
            "2\n00:00:00,600 --> 00:00:01,200\nThis is a test.\n这是一个测试。\n",
            encoding="utf-8")
        (cls.files / "page.html").write_text("<html>not media</html>", encoding="utf-8")

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                        lambda *a, **k: _QuietHandler(
                                            *a, directory=str(cls.files), **k))
        cls.media_base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.td, ignore_errors=True)

    # ------------------------------------------------------------ HTTP
    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, json.loads(response.read())

    def post(self, path, obj=None, raw=None, headers=None):
        data = raw if raw is not None else json.dumps(obj or {}).encode()
        h = {"Content-Type": "application/json"} if raw is None else {}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.loads(response.read())

    def upload(self, name, data):
        return self.post("/api/v1/upload", raw=data,
                         headers={"X-File-Name": name})[1]

    def wait_job(self, job_id, timeout=40):
        payload = {}
        end = time.time() + timeout
        while time.time() < end:
            _, payload = self.get(f"/api/v1/jobs/{job_id}")
            if payload["status"] in ("done", "failed", "cancelled"):
                return payload
            time.sleep(0.05)
        self.fail(f"任务未结束：{payload}")

    # ------------------------------------------------------------ 用例
    def test_capabilities_endpoint_reports_ffmpeg_and_optional_tools(self):
        status, caps = self.get("/api/v1/ingest/capabilities")
        self.assertEqual(200, status)
        self.assertTrue(caps["ffmpeg"]["ready"])
        self.assertIn("downloader", caps)
        self.assertIn("asr", caps)
        self.assertIn(".mp4", caps["mediaExts"])
        # 与 courseforge doctor 一致：ffmpeg / yt-dlp / 转写都返回 ready+hint，
        # 缺失能力必须带可执行的下一步，不能只给一个 false。
        for key in ("ffmpeg", "downloader", "asr"):
            self.assertIn("ready", caps[key])
            self.assertIn("hint", caps[key])
            if not caps[key]["ready"]:
                self.assertTrue(caps[key]["hint"], key)

    def test_ingest_endpoints_require_hub_token(self):
        old = self.srv.cfg.token
        self.srv.cfg.token = "secret"
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.get("/api/v1/ingest/capabilities")
            self.assertEqual(403, ctx.exception.code)
            status, caps = self.get(
                "/api/v1/ingest/capabilities",
                headers={"X-Lingua-Token": "secret"})
            self.assertEqual(200, status)
            self.assertTrue(caps["ffmpeg"]["ready"])
        finally:
            self.srv.cfg.token = old

    def test_upload_audio_with_subtitle_imports_playable_course(self):
        audio = self.upload("lesson.mp3", (self.files / "lesson.mp3").read_bytes())
        sub = self.upload("lesson.srt", (self.files / "clip.srt").read_bytes())
        status, submitted = self.post("/api/v1/ingest", {
            "fileId": audio["fileId"],
            "subtitleFileId": sub["fileId"],
            "title": "上传音频课",
            "transcribe": False,
            "device": {"id": "web-test", "name": "网页测试机"},
        })
        self.assertEqual(202, status, submitted)
        self.assertEqual("queued", submitted["status"])
        self.assertIs(True, submitted["ok"])
        self.assertIn("上传音频课", submitted["summary"])
        job = self.wait_job(submitted["jobId"])
        self.assertEqual("done", job["status"], job)
        self.assertIs(True, job["ok"])
        self.assertEqual("网页测试机", job["meta"]["device"]["name"])
        sid = job["result"]["seriesId"]
        self.assertEqual("local", job["result"]["delivery"])
        self.assertEqual("ok", job["result"]["status"])
        self.assertIs(True, job["result"]["ok"])
        self.assertIn("上传音频课", job["result"]["summary"])

        _, library = self.get("/api/v1/library")
        row = next(x for x in library["series"] if x["id"] == sid)
        self.assertEqual("local", row["delivery"])

        _, series = self.get(f"/api/v1/series/{sid}")
        self.assertEqual("local", series["delivery"])
        self.assertEqual(1, len(series["units"]))
        unit = series["units"][0]
        self.assertEqual("audio", unit["mediaKind"])
        self.assertGreaterEqual(unit["sentenceCount"], 2)
        self.assertTrue(unit["audio"][0]["subtitles"])

        sd = store.series_dir(self.cfg, sid)
        raw_unit = store.load_unit(self.cfg, sid, "u001")
        mp3 = sd / raw_unit["audio"][0]["url"]
        self.assertTrue(mp3.is_file())
        self.assertIsNotNone(seekfix.ready(mp3), "mp3 必须同步生成 .exact.m4a")
        # 新目录内的媒体必须登记进 Studio 媒体白名单，避免工作台 403
        self.assertTrue(studio_media.is_allowed(str((sd / raw_unit["audio"][0]["url"]).resolve())))

        # 学习端拿到的 course.json 必须指向精确副本，而不是裸 mp3
        _, course = self.get(f"/api/v1/course/{sid}.json")
        url = course["units"][0]["audio"][0]["url"]
        self.assertTrue(url.endswith(".exact.m4a"), url)

        _, paths = self.get(f"/api/v1/series/{sid}/units/u001/paths")
        self.assertTrue(Path(paths["audio"]).is_file())
        self.assertTrue(Path(paths["lrc"]).is_file())

    def test_direct_video_url_with_subtitle_url_imports_mixed_course(self):
        status, submitted = self.post("/api/v1/ingest", {
            "url": f"{self.media_base}/clip.mp4",
            "subtitleUrl": f"{self.media_base}/clip.srt",
            "title": "链接视频课",
            "transcribe": False,
            "device": {"id": "web-url", "name": "链接测试机"},
        })
        self.assertEqual(202, status, submitted)
        job = self.wait_job(submitted["jobId"])
        self.assertEqual("done", job["status"], job)
        result = job["result"]
        self.assertGreaterEqual(result["sentenceCount"], 2)
        sid = result["seriesId"]

        _, series = self.get(f"/api/v1/series/{sid}")
        unit = series["units"][0]
        self.assertEqual("mixed", unit["mediaKind"])
        kinds = {track["kind"] for track in unit["audio"]}
        self.assertEqual({"video", "audio"}, kinds)
        # 视频默认轨与音频副本都应挂上同一份字幕
        self.assertTrue(all(track.get("subtitles") for track in unit["audio"]))

        _, paths = self.get(f"/api/v1/series/{sid}/units/u001/paths")
        self.assertTrue(Path(paths["video"]).is_file())
        self.assertTrue(Path(paths["audio"]).is_file())
        self.assertTrue(Path(paths["lrc"]).is_file())

    def test_reimport_same_title_warns_instead_of_silent_duplicate(self):
        audio = self.upload("lesson.mp3", (self.files / "lesson.mp3").read_bytes())
        payload = {
            "fileId": audio["fileId"],
            "title": "重复导入课",
            "transcribe": False,
            "device": {"id": "web-test", "name": "网页测试机"},
        }
        status, first = self.post("/api/v1/ingest", payload)
        self.assertEqual(202, status, first)
        self.assertFalse(any("同名课程" in w for w in first.get("warnings") or []))
        job1 = self.wait_job(first["jobId"])
        self.assertEqual("done", job1["status"], job1)
        self.assertEqual("", job1["result"]["duplicateOf"])

        # 同名再导一次：提交阶段就要说明会另存，而不是静默生成 xxx-2
        status, second = self.post("/api/v1/ingest", payload)
        self.assertEqual(202, status, second)
        self.assertTrue(any("同名课程" in w for w in second.get("warnings") or []),
                        second.get("warnings"))
        job2 = self.wait_job(second["jobId"])
        self.assertEqual("done", job2["status"], job2)
        self.assertNotEqual(job1["result"]["seriesId"], job2["result"]["seriesId"])
        self.assertEqual(job1["result"]["seriesId"], job2["result"]["duplicateOf"])
        self.assertTrue(any("同名课程" in w for w in job2["result"]["warnings"]))

    def test_html_url_without_downloader_explains_next_step(self):
        with patch.object(ingest, "_downloader", return_value={
                "ready": False, "name": "", "path": "", "command": [],
                "hint": "安装 yt-dlp 后重试"}):
            req = urllib.request.Request(
                self.base + "/api/v1/ingest",
                data=json.dumps({"url": f"{self.media_base}/page.html"}).encode(),
                headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(req, timeout=20)
        body = json.loads(caught.exception.read())
        self.assertEqual(400, caught.exception.code)
        self.assertIn("yt-dlp", body["error"]["message"])

    def test_missing_asr_still_imports_and_reports_warning(self):
        audio = self.upload("lesson.mp3", (self.files / "lesson.mp3").read_bytes())
        with patch.object(ingest, "_asr_status", return_value={
                "ready": False, "backend": "", "model": "", "cached": False,
                "hint": "未找到本地转写能力，课程将没有逐句字幕"}):
            status, submitted = self.post("/api/v1/ingest", {
                "fileId": audio["fileId"],
                "title": "无字幕降级课",
                "transcribe": True,
                "device": {"name": "降级测试机"},
            })
            self.assertEqual(202, status, submitted)
            job = self.wait_job(submitted["jobId"])
        self.assertEqual("done", job["status"], job)
        self.assertEqual(0, job["result"]["sentenceCount"])
        self.assertTrue(any("转写" in text for text in job["result"]["warnings"]))
        self.assertGreater(job["warningCount"], 0)
        self.assertIn("无逐句字幕", job["summary"])

        _, series = self.get(f"/api/v1/series/{job['result']['seriesId']}")
        self.assertFalse(series["units"][0]["audio"][0].get("subtitles"))

    def test_local_asr_generates_subtitles(self):
        audio = self.upload("lesson.mp3", (self.files / "lesson.mp3").read_bytes())
        caps = {"ready": True, "backend": "whisper", "model": "tiny.en",
                "cached": True, "hint": "本地 Whisper"}

        def fake_align(path, opts=None, **kwargs):
            if kwargs.get("on_progress"):
                kwargs["on_progress"](60, "")
            return {"sentences": [
                {"start": 0.1, "end": 0.6, "en": "Hello there.", "zh": "你好。"},
                {"start": 0.7, "end": 1.1, "en": "This is a test.", "zh": "这是一个测试。"},
            ]}

        with patch.object(ingest, "_asr_status", return_value=caps), \
                patch.object(self.srv.studio, "align", new=fake_align):
            status, submitted = self.post("/api/v1/ingest", {
                "fileId": audio["fileId"],
                "title": "自动转写课",
                "transcribe": True,
                "device": {"name": "转写测试机"},
            })
            self.assertEqual(202, status, submitted)
            job = self.wait_job(submitted["jobId"])

        self.assertEqual("done", job["status"], job)
        self.assertEqual(2, job["result"]["sentenceCount"])
        self.assertTrue(job["result"]["transcribed"])
        self.assertEqual([], job["result"]["warnings"])
        _, series = self.get(f"/api/v1/series/{job['result']['seriesId']}")
        packs = series["units"][0]["audio"][0]["subtitles"]
        self.assertEqual(1, len(packs))
        self.assertEqual(2, packs[0]["segments"])

    def test_retry_keeps_source_and_returns_new_job(self):
        status, submitted = self.post("/api/v1/ingest", {
            "fileId": "inbox/not-there/missing.mp3",
            "title": "缺失文件重试",
            "transcribe": False,
        })
        self.assertEqual(202, status, submitted)
        first = self.wait_job(submitted["jobId"])
        self.assertEqual("failed", first["status"])
        self.assertIn("文件不存在", first["error"])

        status, again = self.post(
            f"/api/v1/ingest/jobs/{submitted['jobId']}/retry", {})
        self.assertEqual(202, status, again)
        self.assertNotEqual(submitted["jobId"], again["jobId"])
        second = self.wait_job(again["jobId"])
        self.assertEqual("failed", second["status"])

        _, jobs = self.get("/api/v1/jobs?op=ingest&limit=10")
        ids = [row["id"] for row in jobs["jobs"]]
        self.assertIn(submitted["jobId"], ids)
        self.assertIn(again["jobId"], ids)
        self.assertTrue(all(row["op"] == "ingest" for row in jobs["jobs"]))


if __name__ == "__main__":
    unittest.main()
