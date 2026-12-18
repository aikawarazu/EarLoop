"""Release 发布 / catalog / GC / 进度别名迁移单测（用本地伪 OSS，不连真网）。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.hub import catalog, progress, release, storage, store
from backend.hub.config import Config


class FakeOSS(storage.LocalBackend):
    name = "oss"
    remote = True

    def public_url(self, key):
        return "http://oss.test/bucket/" + key

    def ensure_bucket(self):
        pass


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = Config(data=self.root / "data", legacy_roots=[])
        self.cfg._storage = FakeOSS(self.root / "remote")
        oss = self.cfg.app.setdefault("oss", {})
        oss.update({"releaseRetention": 1, "keepSources": True,
                    "gcGraceSeconds": 0, "releasePublicRead": True})
        self.series = store.create_series(self.cfg, "Direct")
        self.sid = self.series["id"]
        audio = self.root / "lesson.m4a"
        audio.write_bytes(b"fake-m4a-audio" * 100)
        lrc = self.root / "lesson.lrc"
        lrc.write_text("[00:00.00]hello | 你好\n[00:01.00]bye | 再见\n", encoding="utf-8")
        units = store.add_units_from_files(self.cfg, self.sid, [audio, lrc])
        self.uid = units[0]["id"]
        store.save_content(self.cfg, self.sid, self.uid,
                           store.empty_content(self.uid, "Lesson"))

    def tearDown(self):
        self.td.cleanup()

    def _read_json_key(self, key):
        return json.loads(self.cfg.store.read_bytes(key).decode("utf-8"))

    def test_publish_builds_release_layout_and_catalog_pointer(self):
        res = release.publish_series(self.cfg, self.sid)
        self.assertTrue(res["changed"])
        rid = res["releaseId"]
        self.assertIn(f"courses/{self.sid}/releases/{rid}/entry.json", res["entryUrl"])

        entry = self._read_json_key(res["entryKey"])
        self.assertEqual(entry["seriesId"], self.sid)
        self.assertEqual(entry["releaseId"], rid)
        self.assertEqual(entry["id"], self.sid)
        self.assertEqual(len(entry["units"]), 1)
        summary = entry["units"][0]
        self.assertTrue(summary["entry"].startswith("http://oss.test/bucket/"))
        self.assertNotIn("audio", summary)  # entry 只放摘要 + 单元入口指针

        unit_key = summary["entry"].split("http://oss.test/bucket/", 1)[1]
        unit = self._read_json_key(unit_key)
        self.assertNotIn("content", unit)
        self.assertTrue(unit["audio"][0]["url"].startswith(
            f"http://oss.test/bucket/courses/{self.sid}/assets/"))
        self.assertTrue(unit["contentRef"].startswith(
            f"http://oss.test/bucket/courses/{self.sid}/assets/"))
        for pack in unit["audio"][0].get("subtitles") or []:
            if pack.get("file"):
                self.assertTrue(pack["file"].startswith("http://oss.test/bucket/"))

        ptr = catalog.get_entry(self.cfg, self.sid)
        self.assertEqual(ptr["releaseId"], rid)
        self.assertEqual(ptr["entryUrl"], res["entryUrl"])
        self.assertEqual(ptr["releases"], [rid])
        self.assertEqual(ptr["subtitleUnits"], 1)
        self.assertGreater(ptr["sizeBytes"], 0)
        payload = catalog.public_payload(self.cfg)
        self.assertEqual([s["seriesId"] for s in payload["series"]], [self.sid])
        self.assertEqual(payload["series"][0]["subtitleUnits"], 1)
        self.assertEqual(payload["series"][0]["sizeBytes"], ptr["sizeBytes"])
        self.assertTrue(payload["revision"])

    def test_publish_is_idempotent_when_content_unchanged(self):
        first = release.publish_series(self.cfg, self.sid)
        second = release.publish_series(self.cfg, self.sid)
        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(first["releaseId"], second["releaseId"])
        releases_dir = self.cfg.store.list(f"courses/{self.sid}/releases/", max_keys=1000)
        rids = {o.key.split("/")[3] for o in releases_dir}
        self.assertEqual(rids, {first["releaseId"]})

    def test_republish_backfills_missing_catalog_stats(self):
        first = release.publish_series(self.cfg, self.sid)
        catalog.mutate_series(self.cfg, self.sid, lambda cur: {
            k: v for k, v in (cur or {}).items() if k not in ("subtitleUnits", "sizeBytes")
        })
        stale = catalog.get_entry(self.cfg, self.sid)
        self.assertNotIn("subtitleUnits", stale)
        second = release.publish_series(self.cfg, self.sid)
        self.assertFalse(second["changed"])
        self.assertEqual(second["releaseId"], first["releaseId"])
        filled = catalog.get_entry(self.cfg, self.sid)
        self.assertEqual(filled["subtitleUnits"], 1)
        self.assertGreater(filled["sizeBytes"], 0)
        payload = catalog.public_payload(self.cfg)
        self.assertEqual(payload["series"][0]["subtitleUnits"], 1)
        self.assertGreater(payload["series"][0]["sizeBytes"], 0)

    def test_update_creates_new_release_and_gc_keeps_only_latest(self):
        first = release.publish_series(self.cfg, self.sid)
        old_rid = first["releaseId"]
        old_release_objs = [o.key for o in self.cfg.store.list(
            f"courses/{self.sid}/releases/{old_rid}/", max_keys=1000)]
        old_content = self._read_json_key(first["entryKey"])["units"][0]["entry"]
        old_unit_key = old_content.split("http://oss.test/bucket/", 1)[1]
        old_unit = self._read_json_key(old_unit_key)
        old_content_key = old_unit["contentRef"].split("http://oss.test/bucket/", 1)[1]

        # 修改原文内容 → 新指纹
        store.save_content(self.cfg, self.sid, self.uid,
                           {**store.empty_content(self.uid, "Lesson v2"),
                            "translation": "更新后的译文"})
        second = release.publish_series(self.cfg, self.sid)
        self.assertTrue(second["changed"])
        self.assertNotEqual(first["releaseId"], second["releaseId"])
        # 旧 release 对象已 GC（grace=0）
        for key in old_release_objs:
            self.assertFalse(self.cfg.store.exists(key), key)
        # 旧 content asset 被清理，新 content asset 存在
        self.assertFalse(self.cfg.store.exists(old_content_key))
        new_entry = self._read_json_key(second["entryKey"])
        new_unit_key = new_entry["units"][0]["entry"].split("http://oss.test/bucket/", 1)[1]
        new_unit = self._read_json_key(new_unit_key)
        self.assertTrue(self.cfg.store.exists(
            new_unit["contentRef"].split("http://oss.test/bucket/", 1)[1]))
        # 音频内容是共享 asset，跨 release 保留
        audio_key = new_unit["audio"][0]["url"].split("http://oss.test/bucket/", 1)[1]
        self.assertTrue(self.cfg.store.exists(audio_key))
        # catalog 只剩新 release
        self.assertEqual(catalog.get_entry(self.cfg, self.sid)["releases"],
                         [second["releaseId"]])

    def test_retention_two_keeps_previous_release(self):
        self.cfg.app["oss"]["releaseRetention"] = 2
        first = release.publish_series(self.cfg, self.sid)
        store.save_content(self.cfg, self.sid, self.uid,
                           {**store.empty_content(self.uid, "v2"), "translation": "x"})
        second = release.publish_series(self.cfg, self.sid)
        self.assertEqual(len(catalog.get_entry(self.cfg, self.sid)["releases"]), 2)
        self.assertTrue(self.cfg.store.exists(
            f"courses/{self.sid}/releases/{first['releaseId']}/entry.json"))
        self.assertTrue(self.cfg.store.exists(
            f"courses/{self.sid}/releases/{second['releaseId']}/entry.json"))

    def test_gc_protects_unreferenced_asset_within_grace(self):
        self.cfg.app["oss"]["gcGraceSeconds"] = 3600
        res = release.publish_series(self.cfg, self.sid, gc=False)
        # 写一个无人引用的孤儿 asset
        orphan = f"courses/{self.sid}/assets/orphan.bin"
        self.cfg.store.write_bytes(orphan, b"orphan")
        gc_res = release.gc_series(self.cfg, self.sid, grace_seconds=3600)
        self.assertTrue(self.cfg.store.exists(orphan))
        self.assertEqual(gc_res["deletedAssets"], 0)
        # 宽限期为 0 时可删除
        gc_res2 = release.gc_series(self.cfg, self.sid, grace_seconds=0)
        self.assertFalse(self.cfg.store.exists(orphan))
        self.assertEqual(gc_res2["deletedAssets"], 1)

    def test_mp3_without_exact_copy_refuses_publish(self):
        # 构造一个只有 mp3 的单元（没有 .exact.m4a）
        sid2 = store.create_series(self.cfg, "Mp3Only")["id"]
        sd = store.series_dir(self.cfg, sid2)
        (sd / "media").mkdir(parents=True, exist_ok=True)
        mp3 = sd / "media" / "t-audio.deadbeef.mp3"
        mp3.write_bytes(b"ID3" + b"\x00" * 1024)
        unit = {"id": "u001", "index": 1, "title": "Mp3", "mediaKind": "audio",
                "audio": [{"id": "t-audio", "kind": "audio",
                           "url": "media/t-audio.deadbeef.mp3", "subtitles": []}],
                "subtitles": []}
        store.save_unit(self.cfg, sid2, "u001", unit)
        with self.assertRaises(release.PublishError):
            release.publish_series(self.cfg, sid2)

    def test_original_source_kept_separately(self):
        # 构造 mp3 + 已有精确 m4a 的单元：成品进 assets，原始 mp3 进 sources
        sid2 = store.create_series(self.cfg, "WithSrc")["id"]
        sd = store.series_dir(self.cfg, sid2)
        (sd / "media").mkdir(parents=True, exist_ok=True)
        mp3 = sd / "media" / "t-audio.cafe0001.mp3"
        mp3.write_bytes(b"ID3" + b"m" * 2048)
        exact = mp3.with_name("t-audio.cafe0001.exact.m4a")
        exact.write_bytes(b"exact-audio" * 200)
        unit = {"id": "u001", "index": 1, "title": "Src", "mediaKind": "audio",
                "audio": [{"id": "t-audio", "kind": "audio",
                           "url": "media/t-audio.cafe0001.mp3", "subtitles": []}],
                "subtitles": []}
        store.save_unit(self.cfg, sid2, "u001", unit)
        res = release.publish_series(self.cfg, sid2)
        manifest = self._read_json_key(
            f"courses/{sid2}/releases/{res['releaseId']}/release.json")
        self.assertTrue(any(k.startswith(f"courses/{sid2}/sources/") for k in manifest["sourceKeys"]))
        self.assertTrue(any(k.startswith(f"courses/{sid2}/assets/") for k in manifest["assetKeys"]))
        for key in manifest["sourceKeys"]:
            self.assertTrue(self.cfg.store.exists(key))

    def test_serialization_does_not_mutate_store_data(self):
        # 发布改写只发生在内存拷贝里，本地原始 unit 的相对路径不被污染
        before = store.load_unit(self.cfg, self.sid, self.uid)
        release.publish_series(self.cfg, self.sid)
        after = store.load_unit(self.cfg, self.sid, self.uid)
        self.assertEqual(before["audio"][0]["url"], after["audio"][0]["url"])
        self.assertFalse(after["audio"][0]["url"].startswith("http://"))


class ProgressAliasTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = Config(data=self.root / "data", legacy_roots=[])
        self.cfg._storage = FakeOSS(self.root / "remote")

    def tearDown(self):
        self.td.cleanup()

    def test_progress_migrates_old_unit_id(self):
        sid = "s1"
        doc = {
            "version": 1,
            "units": {
                "s1|u001": {"seg": 2, "posMs": 1000, "posAt": 10,
                            "done": True, "doneAt": 5, "seconds": {"web": 30}},
            },
            "last": {"courseId": sid, "unitId": "u001", "seg": 2,
                     "posMs": 1000, "at": 10},
            "favorites": {"s1|u001|2": {"cid": sid, "uid": "u001", "seg": 2, "at": 5}},
            "plan": {"startDate": "2026-12-01", "units": ["s1|u001"],
                     "done": {"s1|u001|stage": 10}},
        }
        (self.cfg.data / "progress.json").write_text(json.dumps(doc), encoding="utf-8")
        catalog.upsert_entry(self.cfg, sid, {
            "seriesId": sid, "title": "T", "releaseId": "r1",
            "entryUrl": "http://oss.test/x/entry.json",
            "unitAliases": {"u001": "u002"},
        })

        loaded = progress.load(self.cfg)
        self.assertIn("s1|u002", loaded["units"])
        self.assertNotIn("s1|u001", loaded["units"])
        self.assertEqual(loaded["units"]["s1|u002"]["posMs"], 1000)
        self.assertEqual(loaded["last"]["unitId"], "u002")
        self.assertIn("s1|u002|2", loaded["favorites"])
        self.assertEqual(loaded["plan"]["units"], ["s1|u002"])
        self.assertIn("s1|u002|stage", loaded["plan"]["done"])

        # 旧设备仍上报旧 id：合并后落新 id，且与旧进度合并（pos 取更新）
        merged = progress.merge_save(self.cfg, {
            "units": {"s1|u001": {"seg": 5, "posMs": 2000, "posAt": 20}},
        })
        self.assertNotIn("s1|u001", merged["units"])
        self.assertEqual(merged["units"]["s1|u002"]["seg"], 5)
        self.assertEqual(merged["units"]["s1|u002"]["posMs"], 2000)
        self.assertTrue(merged["units"]["s1|u002"]["done"])  # 旧完成状态保留
        saved = json.loads((self.cfg.data / "progress.json").read_text(encoding="utf-8"))
        self.assertNotIn("s1|u001", saved["units"])
        self.assertIn("s1|u002", saved["units"])

    def test_chained_aliases_resolve_to_final(self):
        doc = {"units": {"s1|a": {"seg": 1, "posMs": 10, "posAt": 1}},
               "last": {"courseId": "s1", "unitId": "a", "at": 1}}
        (self.cfg.data / "progress.json").write_text(json.dumps(doc), encoding="utf-8")
        catalog.upsert_entry(self.cfg, "s1", {
            "seriesId": "s1", "title": "T", "releaseId": "r2",
            "entryUrl": "http://oss.test/x/entry.json",
            "unitAliases": {"a": "b", "b": "c"},
        })
        loaded = progress.load(self.cfg)
        self.assertIn("s1|c", loaded["units"])
        self.assertEqual(loaded["last"]["unitId"], "c")


if __name__ == "__main__":
    unittest.main()
