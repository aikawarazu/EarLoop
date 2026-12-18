"""依赖自动获取单测：用本地文件源模拟官方下载，验证 local→OSS→多源回退。"""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.hub import deps, storage


class DepsCfg:
    def __init__(self, cache: Path, use_oss: bool = False, store=None):
        self.cache = cache
        self._use_oss = use_oss
        self._store = store

    @property
    def use_oss(self):
        return self._use_oss

    @property
    def store(self):
        return self._store


class DepsTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cache = self.root / "cache"
        self.cache.mkdir(parents=True)
        self.local = self.root / "artifacts" / "ffmpeg" / "ffmpeg.exe"

    def tearDown(self):
        self.td.cleanup()

    def make_source(self, name: str, data: bytes) -> str:
        p = self.root / name
        p.write_bytes(data)
        return p.as_uri()

    def test_local_hit_skips_download(self):
        self.local.parent.mkdir(parents=True)
        self.local.write_bytes(b"ffmpeg")
        dep = deps.Dep("ffmpeg", self.local, sources=["file:///nonexistent"])
        with patch.object(deps, "_download", side_effect=AssertionError("不应下载")):
            path, origin = deps.ensure(DepsCfg(self.cache), dep)
        self.assertEqual(path, self.local)
        self.assertEqual(origin, "local")

    def test_download_from_source_no_oss(self):
        data = b"binary-ffmpeg"
        src = self.make_source("ffmpeg.bin", data)
        sha = hashlib.sha256(data).hexdigest()
        dep = deps.Dep("ffmpeg", self.local, sources=[src], sha256=sha)
        path, origin = deps.ensure(DepsCfg(self.cache), dep)
        self.assertTrue(path.exists())
        self.assertEqual(path.read_bytes(), data)
        self.assertTrue(origin.startswith("download:"))

    def test_multi_source_fallback(self):
        data = b"ok-from-second"
        src1 = "file:///definitely/not/here.bin"
        src2 = self.make_source("second.bin", data)
        dep = deps.Dep("ffmpeg", self.local, sources=[src1, src2])
        path, origin = deps.ensure(DepsCfg(self.cache), dep)
        self.assertEqual(path.read_bytes(), data)
        self.assertIn(src2, origin)

    def test_sha256_mismatch_rejects(self):
        src = self.make_source("bad.bin", b"wrong")
        dep = deps.Dep("ffmpeg", self.local, sources=[src], sha256="0" * 64)
        with self.assertRaises(RuntimeError):
            deps.ensure(DepsCfg(self.cache), dep)

    def test_oss_cache_hit(self):
        remote_root = self.root / "remote"
        store = storage.LocalBackend(remote_root)
        dep = deps.Dep("ffmpeg", self.local, sources=[])
        store.write_bytes(dep.oss_key, b"cached-ffmpeg")
        cfg = DepsCfg(self.cache, use_oss=True, store=store)
        path, origin = deps.ensure(cfg, dep)
        self.assertEqual(path.read_bytes(), b"cached-ffmpeg")
        self.assertEqual(origin, "oss")

    def test_download_then_cache_to_oss(self):
        remote_root = self.root / "remote"
        store = storage.LocalBackend(remote_root)
        data = b"fresh-ffmpeg"
        src = self.make_source("fresh.bin", data)
        dep = deps.Dep("ffmpeg", self.local, sources=[src])
        cfg = DepsCfg(self.cache, use_oss=True, store=store)
        path, origin = deps.ensure(cfg, dep)
        self.assertEqual(path.read_bytes(), data)
        self.assertTrue(origin.startswith("download+oss:"))
        self.assertEqual(store.read_bytes(dep.oss_key), data)

    def test_zip_archive_install(self):
        import zipfile
        zpath = self.root / "model.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("weights.bin", b"weights")
        local_dir = self.root / "installed" / "model"
        dep = deps.Dep("whisper", local_dir, sources=[zpath.as_uri()], archive="zip")
        path, _ = deps.ensure(DepsCfg(self.cache), dep)
        self.assertTrue((path / "weights.bin").exists())


if __name__ == "__main__":
    unittest.main()
