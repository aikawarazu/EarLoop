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

from backend.hub import store
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.mkdtemp()
        cls.root = Path(cls.td)
        cls.cfg = Config(data=cls.root / "data", legacy_roots=[],
                         host="127.0.0.1", port=0)
        cls.srv = HubServer(("127.0.0.1", 0), Handler, cls.cfg)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.td, ignore_errors=True)

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=20) as r:
            return r.status, json.loads(r.read())

    def post(self, path, obj=None, raw=None, headers=None):
        data = raw if raw is not None else json.dumps(obj or {}).encode()
        h = {"Content-Type": "application/json"} if raw is None else {}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())

    def patch(self, path, obj):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json"}, method="PATCH")
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())

    def delete(self, path):
        req = urllib.request.Request(self.base + path, method="DELETE")
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())

    def upload(self, name, data):
        return self.post("/api/v1/upload", raw=data,
                         headers={"X-File-Name": name})[1]

    def test_paths_does_not_return_files_outside_series_directory(self):
        series = store.create_series(self.cfg, "Path Boundary")
        sid = series["id"]
        outside = self.root / "outside-paths.mp3"
        outside.write_bytes(b"OUTSIDE-PATHS-SECRET")
        outside_content = self.root / "outside-paths.json"
        outside_content.write_text(json.dumps({"text": [{"text": "OUTSIDE-CONTENT-SECRET"}]}),
                                   encoding="utf-8")
        store.save_unit(self.cfg, sid, "u001", {
            "id": "u001", "index": 1, "title": "Boundary",
            "audio": [{"id": "t-audio", "kind": "audio", "url": str(outside)}],
            "contentRef": str(outside_content),
        })

        status, paths = self.get(f"/api/v1/series/{sid}/units/u001/paths")
        self.assertEqual(status, 200)
        self.assertEqual("", paths["audio"])
        self.assertEqual("", paths["lrc"])
        self.assertEqual([], paths["content"]["text"])
        self.assertNotIn("OUTSIDE-CONTENT-SECRET", json.dumps(paths))

    def test_subtitles_api_does_not_expose_outside_lrc(self):
        from unittest import mock

        series = store.create_series(self.cfg, "Subtitle API Boundary")
        sid = series["id"]
        outside = self.root / "outside-api-subtitle.lrc"
        outside.write_text("[00:00.00]OUTSIDE-SUBTITLE-API-SECRET | 你好\n", encoding="utf-8")
        store.save_unit(self.cfg, sid, "u001", {
            "id": "u001", "index": 1, "title": "Boundary",
            "audio": [{"id": "t-audio", "kind": "audio", "url": "",
                      "subtitles": [{"id": "main", "file": str(outside)}]}],
        })

        with mock.patch.object(store, "parse_any", wraps=store.parse_any) as parse:
            status, payload = self.get(f"/api/v1/series/{sid}/units/u001/subtitles")

        self.assertEqual(200, status)
        parse.assert_not_called()
        self.assertEqual([], payload["packs"][0]["sentences"])
        self.assertNotIn("OUTSIDE-SUBTITLE-API-SECRET", json.dumps(payload))

    def test_course_api_does_not_read_outside_content_ref_counts(self):
        series = store.create_series(self.cfg, "Course API Boundary")
        sid = series["id"]
        outside = self.root / "outside-api-content.json"
        outside.write_text(json.dumps({
            "text": [{"text": "OUTSIDE-COURSE-API-SECRET"}],
            "words": [{"word": f"secret-{i}"} for i in range(7)],
        }), encoding="utf-8")
        store.save_unit(self.cfg, sid, "u001", {
            "id": "u001", "index": 1, "title": "Boundary",
            "contentRef": str(outside), "counts": {"w": 3, "hasText": False},
        })

        status, course = self.get(f"/api/v1/course/{sid}.json")

        self.assertEqual(200, status)
        self.assertEqual({"w": 3, "hasText": False}, course["units"][0]["counts"])
        self.assertNotIn("OUTSIDE-COURSE-API-SECRET", json.dumps(course))

    def test_app_version_uses_gradle_metadata(self):
        root = self.root / "apk"
        root.mkdir()
        (root / "app-release.apk").write_bytes(b"APK")
        (root / "version.json").write_text(json.dumps({
            "versionCode": 20, "versionName": "1.5.0",
            "apk": "app-release.apk", "sha256": "abc", "notes": "n"
        }), encoding="utf-8")
        cfg = Config(data=self.root / "vdata", legacy_roots=[], app_dir=root)
        srv = HubServer(("127.0.0.1", 0), Handler, cfg)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{srv.server_address[1]}/api/app/version",
                timeout=10
            ) as r:
                payload = json.loads(r.read())
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(payload["versionCode"], 20)
        self.assertEqual(payload["versionName"], "1.5.0")
        self.assertEqual(payload["path"], "app/app-release.apk")
        self.assertEqual(payload["size"], 3)
        self.assertEqual(payload["sha256"], "abc")

    def test_fix_endpoint_targets_the_requested_subtitle_track(self):
        from backend.hub import store
        root = self.root / "api-multi-track"
        root.mkdir()
        for name in ("first", "second"):
            (root / f"{name}.mp3").write_bytes(b"ID3fake")
            text = f"[00:00.00]{name} | 中文\n"
            if name == "second":
                text = "[00:02.00]bye | 再见\n[00:00.00]hello | 你好\n"
            (root / f"{name}.lrc").write_text(text, encoding="utf-8")
        course = {
            "id": "api-multi-track", "title": "Multi", "kind": "single",
            "units": [{"id": "u001", "index": 1, "title": "Lesson", "audio": [
                {"id": "t1", "variant": "main", "url": "first.mp3", "lrc": "first.lrc",
                 "subtitles": [{"id": "main", "file": "first.lrc"}]},
                {"id": "t2", "variant": "other", "url": "second.mp3", "lrc": "second.lrc",
                 "subtitles": [{"id": "main", "file": "second.lrc"}]},
            ]}],
        }
        imported = store.import_package(self.cfg, root, course)
        sid = imported["id"]

        _, result = self.post(f"/api/v1/series/{sid}/units/u001/subtitles/main/fix", {
            "mode": "rules", "apply": True, "trackId": "t2",
        })

        first, second = store.load_unit(self.cfg, sid, "u001")["audio"]
        self.assertEqual([first["subtitles"][0]["version"], second["subtitles"][0]["version"]], [1, 2])
        self.assertEqual(result["pack"]["id"], "main")
        self.assertEqual(result["pack"]["file"], second["subtitles"][0]["file"])
        self.assertEqual(1, first["subtitles"][0]["version"])
        self.assertEqual(2, second["subtitles"][0]["version"])

    def test_pwa_episode_preserves_subtitle_metadata_and_track_ownership(self):
        from backend.hub import store

        root = self.root / "api-pwa-packs"
        root.mkdir()
        for name in ("audio", "shared"):
            (root / f"{name}.mp3").write_bytes(b"ID3fake")
            (root / f"{name}.lrc").write_text(
                f"[00:00.00]{name} | 中文\n", encoding="utf-8")
        segmentation = {"mode": "explicit", "paragraphs": [{"start": 0, "end": 1}]}
        course = {
            "id": "api-pwa-packs", "title": "PWA Packs", "kind": "single",
            "units": [{"id": "u001", "index": 1, "title": "Lesson", "audio": [
                {"id": "t1", "variant": "main", "url": "audio.mp3", "lrc": "audio.lrc",
                 "subtitles": [{"id": "main", "file": "audio.lrc", "version": 3,
                                "sha256": "audio-sha", "segmentation": segmentation}]},
            ], "subtitles": [
                {"id": "shared", "file": "shared.lrc", "version": 5,
                 "sha256": "shared-sha", "segmentation": segmentation},
            ]}],
        }
        imported = store.import_package(self.cfg, root, course)
        status, episode = self.get(f"/api/episode/{imported['id']}/u001")

        self.assertEqual(status, 200)
        owned, shared = episode["subtitles"]
        self.assertEqual("main", owned["id"])
        self.assertEqual(0, owned["audioIndex"])
        self.assertEqual(3, owned["version"])
        self.assertEqual("audio-sha", owned["sha256"])
        self.assertEqual(segmentation, owned["segmentation"])
        self.assertTrue(owned["lrc"].endswith(".lrc"))
        self.assertEqual("shared", shared["id"])
        self.assertEqual(-1, shared["audioIndex"])
        self.assertEqual(5, shared["version"])
        self.assertEqual("shared-sha", shared["sha256"])
        self.assertEqual(segmentation, shared["segmentation"])
        self.assertFalse(episode["audio"][0].get("subtitles"))

    def test_batch_fix_job(self):
        audio = b"ID3fake-audio"
        lrc = "[00:01.00]hello | 你好\n[00:00.00]bye | 再见\n".encode()
        up_a = self.upload("batch.mp3", audio)
        up_l = self.upload("batch.lrc", lrc)
        status, series = self.post("/api/v1/series", {
            "title": "批量纠错测试", "files": [up_a["fileId"], up_l["fileId"]]
        })
        self.assertEqual(status, 201)
        sid = series["id"]
        status, job = self.post(f"/api/v1/series/{sid}/batch", {
            "op": "fix", "mode": "rules", "apply": True
        })
        self.assertEqual(status, 202)
        self.assertEqual(job["total"], 1)
        payload = {}
        for _ in range(40):
            status, payload = self.get(f"/api/v1/jobs/{job['jobId']}")
            if payload["status"] in ("done", "failed"):
                break
            time.sleep(0.05)
        self.assertEqual(payload["status"], "done", payload)
        self.assertEqual(payload["result"]["ok"], 1, payload)
        self.assertEqual(payload["result"]["failed"], 0, payload)

    def test_ads_preview_and_jobs_list(self):
        from unittest.mock import patch
        lrc = ("[00:00.00]This episode is sponsored by Acme. | 本节目由 Acme 赞助。\n"
               "[00:02.00]Buy Acme today. | 今天就买 Acme。\n"
               "[00:04.00]Welcome to the lesson. | 欢迎来到课程。\n").encode()
        up_a = self.upload("ad.mp3", b"ID3fake-audio")
        up_l = self.upload("ad.lrc", lrc)
        _, series = self.post("/api/v1/series", {
            "title": "去广告预览", "files": [up_a["fileId"], up_l["fileId"]]
        })
        sid = series["id"]
        payload = '{"ads":[{"from":0,"to":1,"kind":"sponsor","reason":"赞助口播"}]}'
        with patch("backend.hub.ads.chat", return_value=payload), \
                patch("backend.hub.ads._model_name", return_value="fake"):
            status, found = self.post(
                f"/api/v1/series/{sid}/units/u001/ads", {"apply": False})
        self.assertEqual(status, 200, found)
        self.assertFalse(found["applied"])
        self.assertEqual(len(found["segments"]), 1)
        self.assertEqual(found["segments"][0]["start"], 0.0)
        self.assertEqual(found["segments"][0]["end"], 4.0)
        self.assertEqual(found["model"], "fake")

        status, jobs = self.get("/api/v1/jobs")
        self.assertEqual(status, 200)
        self.assertIn("jobs", jobs)

    def test_full_lifecycle(self):
        status, health = self.get("/api/v1/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])

        audio = b"ID3fake-audio"
        lrc = "[00:00.00]hello | 你好\n[00:01.00]bye | 再见\n".encode()
        up_a = self.upload("lesson1.mp3", audio)
        up_l = self.upload("lesson1.lrc", lrc)
        status, series = self.post("/api/v1/series", {
            "title": "生命周期测试", "files": [up_a["fileId"], up_l["fileId"]]
        })
        self.assertEqual(status, 201)
        self.assertEqual(len(series["units"]), 1)
        self.assertEqual(series["units"][0]["sentenceCount"], 2)
        sid = series["id"]

        status, lib = self.get("/api/v1/library")
        self.assertEqual(status, 200)
        self.assertTrue(any(s["id"] == sid for s in lib["series"]))
        self.assertIn("revision", lib)

        status, detail = self.get(f"/api/v1/series/{sid}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["units"][0]["mediaKind"], "audio")

        self.patch(f"/api/v1/series/{sid}", {"title": "改名后"})
        status, detail = self.get(f"/api/v1/series/{sid}")
        self.assertEqual(detail["title"], "改名后")

        status, course = self.get(f"/api/v1/course/{sid}.json")
        self.assertEqual(course["kind"], "single")
        self.assertEqual(course["seriesId"], sid)
        self.assertTrue(course["seriesTitle"])
        self.assertTrue(course["units"][0]["audio"][0]["url"].startswith(
            self.base + f"/library/{sid}/"))

        status, idx = self.get("/index.json")
        self.assertIn("courses", idx)
        self.assertTrue(any(c["id"] == sid for c in idx["courses"]))

        status, pwa = self.get("/api/library")
        self.assertTrue(any(s["id"] == sid for s in pwa["series"]))
        self.assertIn("episodeCount", pwa["series"][0])

        status, pwa_series = self.get(f"/api/series/{sid}")
        self.assertTrue(pwa_series.get("revision"))
        self.assertTrue(pwa_series["units"][0].get("lazy"))
        self.assertEqual(pwa_series.get("origin"), "sync")

        status, episode = self.get(f"/api/episode/{sid}/u001")
        self.assertIn("content", episode)
        self.assertEqual(episode["audio"][0]["kind"], "audio")
        self.assertTrue(episode["subtitles"])

        status, paths = self.get(f"/api/v1/series/{sid}/units/u001/paths")
        self.assertTrue(paths["audio"].endswith(".mp3"))
        self.assertTrue(paths["lrc"].endswith(".lrc"))
        self.assertEqual(paths["pid"], "main")

        status, sync = self.get("/api/sync")
        self.assertIn("revision", sync)
        status, nochange = self.get("/api/sync?since=" + sync["revision"])
        self.assertFalse(nochange["full"])
        self.assertEqual(nochange["changed"], [])

        status, fixed = self.post(
            f"/api/v1/series/{sid}/units/u001/subtitles/main/fix",
            {"mode": "rules", "apply": True})
        self.assertEqual(status, 200)
        self.assertEqual(fixed["before"], 2)
        # 这个 LRC 起点已经有序且文本没变；end 是 LRC 解析时重建的，
        # 不能因此生成新版本，否则每次点规则纠错都会报告全量变更。
        self.assertEqual(fixed["changed"], 0)
        self.assertIsNone(fixed["pack"])

        status, subs = self.get(f"/api/v1/series/{sid}/units/u001/subtitles")
        self.assertEqual(len(subs["packs"]), 1)
        self.assertEqual(len(subs["packs"][0]["sentences"]), 2)

        with urllib.request.urlopen(self.base + f"/api/v1/export/{sid}.zip", timeout=30) as r:
            blob = r.read()
        self.assertGreater(len(blob), 100)
        up_z = self.upload("pack.zip", blob)
        status, imported = self.post("/api/v1/import", {"fileId": up_z["fileId"]})
        self.assertEqual(status, 201)
        self.assertEqual(imported["title"], "改名后")
        self.assertEqual(len(imported["units"]), 1)
        self.assertNotEqual(imported["id"], sid)

        status, studio = self.post("/studio-api/env", {})
        self.assertEqual(status, 200)
        self.assertIn("version", studio)

        status, _ = self.delete(f"/api/v1/series/{sid}/units/u001")
        self.assertEqual(status, 200)
        status, detail = self.get(f"/api/v1/series/{sid}")
        self.assertEqual(detail["units"], [])

    def test_subtitle_api_preserves_track_identity(self):
        up_a = self.upload("tracked.mp3", b"ID3fake-audio")
        up_l = self.upload("tracked.lrc", "[00:00.00]first | 第一\n".encode())
        _, series = self.post("/api/v1/series", {
            "title": "多轨字幕", "files": [up_a["fileId"], up_l["fileId"]]
        })
        sid = series["id"]
        up_second = self.upload("explained.mp3", b"ID3fake-audio")
        status, unit = self.post(f"/api/v1/series/{sid}/units/u001/tracks", {
            "fileId": up_second["fileId"], "label": "讲解", "variant": "explained"
        })
        self.assertEqual(status, 201)
        second_id = next(t["id"] for t in unit["audio"] if t["label"] == "讲解")

        status, saved = self.post(f"/api/v1/series/{sid}/units/u001/subtitles", {
            "trackId": second_id, "pid": "main",
            "text": "[00:00.00]second | 第二\n"
        })
        self.assertEqual(status, 201)
        self.assertEqual(1, saved["version"])

        status, listed = self.get(f"/api/v1/series/{sid}/units/u001/subtitles")
        self.assertEqual(status, 200)
        self.assertEqual(2, len(listed["packs"]))
        by_track = {p["trackId"]: p for p in listed["packs"]}
        self.assertEqual({unit["audio"][0]["id"], second_id}, set(by_track))
        self.assertEqual(["first"], [s["en"] for s in by_track[unit["audio"][0]["id"]]["sentences"]])
        self.assertEqual(["second"], [s["en"] for s in by_track[second_id]["sentences"]])

    def test_unknown_route(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/v1/nope")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
