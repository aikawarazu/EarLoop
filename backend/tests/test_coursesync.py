"""课程资源同步层单测：用 Local 后端模拟 OSS（manifest 增量语义一致）。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.hub import coursesync, storage


class FakeCfg:
    """让 cfg.store 指向一个独立的 Local 后端（模拟远端），data 指向本地工作视图。"""

    def __init__(self, data: Path, remote_root: Path):
        self.data = Path(data).resolve()
        self.cache = self.data / "cache"
        self.courses = self.data / "courses"
        for d in (self.data, self.cache, self.courses):
            d.mkdir(parents=True, exist_ok=True)
        self.app = {}
        self._store = storage.LocalBackend(remote_root)

    @property
    def store(self):
        return self._store

    @property
    def use_oss(self):
        return True  # 强制开启同步逻辑


class CoursesyncTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.cfg = FakeCfg(root / "local", root / "remote")

    def tearDown(self):
        self.td.cleanup()

    def local_write(self, rel: str, data: bytes):
        p = self.cfg.data / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def test_push_uploads_new_files(self):
        self.local_write("courses/s1/series.json", b'{"id":"s1"}')
        self.local_write("courses/s1/media/a.m4a", b"audio")
        r = coursesync.push(self.cfg)
        self.assertEqual(r.pushed, 2)
        self.assertEqual(self.cfg.store.read_bytes("courses/s1/series.json"), b'{"id":"s1"}')
        self.assertEqual(r.errors, [])

    def test_push_is_incremental(self):
        self.local_write("courses/s1/series.json", b"v1")
        coursesync.push(self.cfg)
        r = coursesync.push(self.cfg)  # 未变
        self.assertEqual(r.pushed, 0)
        self.assertGreaterEqual(r.skipped, 1)

    def test_push_detects_modified(self):
        self.local_write("courses/s1/content/u001.json", b"v1")
        coursesync.push(self.cfg)
        self.local_write("courses/s1/content/u001.json", b"v2-longer")
        r = coursesync.push(self.cfg)
        self.assertEqual(r.pushed, 1)
        self.assertEqual(self.cfg.store.read_bytes("courses/s1/content/u001.json"), b"v2-longer")

    def test_push_detects_delete(self):
        self.local_write("courses/s1/episodes/u001.json", b"{}")
        coursesync.push(self.cfg)
        (self.cfg.data / "courses/s1/episodes/u001.json").unlink()
        r = coursesync.push(self.cfg)
        self.assertEqual(r.deleted, 1)
        self.assertFalse(self.cfg.store.exists("courses/s1/episodes/u001.json"))

    def test_pull_downloads_to_local(self):
        # 远端已有对象，本地没有
        self.cfg.store.write_bytes("courses/s2/series.json", b'{"id":"s2"}')
        self.cfg.store.write_bytes("courses/s2/media/b.mp3", b"mp3")
        r = coursesync.pull(self.cfg)
        self.assertEqual(r.pulled, 2)
        self.assertEqual((self.cfg.data / "courses/s2/series.json").read_bytes(), b'{"id":"s2"}')

    def test_pull_skips_unchanged(self):
        self.cfg.store.write_bytes("courses/s2/series.json", b"v1")
        coursesync.pull(self.cfg)
        r = coursesync.pull(self.cfg)
        self.assertEqual(r.pulled, 0)
        self.assertGreaterEqual(r.skipped, 1)

    def test_sync_once_roundtrip(self):
        self.local_write("courses/s3/series.json", b"local")
        self.cfg.store.write_bytes("courses/s4/series.json", b"remote")
        r = coursesync.sync_once(self.cfg)
        self.assertEqual(self.cfg.store.read_bytes("courses/s3/series.json"), b"local")
        self.assertEqual((self.cfg.data / "courses/s4/series.json").read_bytes(), b"remote")

    def test_skips_tmp_files(self):
        self.local_write("courses/s1/media/a.tmp-123", b"partial")
        r = coursesync.push(self.cfg)
        self.assertEqual(r.pushed, 0)


class NoOssTest(unittest.TestCase):
    def test_no_oss_is_noop(self):
        class Cfg:
            use_oss = False
        self.assertEqual(coursesync.sync_once(Cfg()), {})
        self.assertEqual(coursesync.push(Cfg()).as_dict()["pushed"], 0)


if __name__ == "__main__":
    unittest.main()
