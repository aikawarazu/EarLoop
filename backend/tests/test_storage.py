"""存储抽象层单测：Local 后端完全离线可跑；OSS 逻辑用 fake 传输验证。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.hub import storage


class LocalBackendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.b = storage.LocalBackend(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_read_stat(self):
        self.b.write_bytes("courses/s1/series.json", b'{"a":1}', content_type="application/json")
        self.assertEqual(self.b.read_bytes("courses/s1/series.json"), b'{"a":1}')
        info = self.b.stat("courses/s1/series.json")
        self.assertEqual(info.size, 7)
        self.assertTrue(info.etag.startswith('"'))
        self.assertTrue(self.b.exists("courses/s1/series.json"))

    def test_missing_key(self):
        self.assertFalse(self.b.exists("nope"))
        with self.assertRaises(storage.KeyNotFound):
            self.b.read_bytes("nope")

    def test_write_file_and_delete(self):
        src = Path(self.tmp.name) / "src.bin"
        src.write_bytes(b"hello")
        self.b.write_file("courses/s1/media/a.mp3", src)
        self.assertEqual(self.b.read_bytes("courses/s1/media/a.mp3"), b"hello")
        self.b.delete("courses/s1/media/a.mp3")
        self.assertFalse(self.b.exists("courses/s1/media/a.mp3"))

    def test_list_and_versions(self):
        self.b.write_bytes("courses/s1/episodes/u001.json", b"1")
        self.b.write_bytes("courses/s1/episodes/u002.json", b"2")
        self.b.write_bytes("courses/s1/series.json", b"3")
        keys = {o.key for o in self.b.list("courses/s1/episodes/")}
        self.assertEqual(keys, {"courses/s1/episodes/u001.json", "courses/s1/episodes/u002.json"})
        self.assertEqual(len(self.b.versions("courses/s1/episodes/u001.json")), 1)

    def test_local_path(self):
        self.b.write_bytes("courses/s1/media/a.m4a", b"audio")
        p = self.b.local_path("courses/s1/media/a.m4a")
        self.assertEqual(p.read_bytes(), b"audio")

    def test_rejects_traversal(self):
        with self.assertRaises(storage.StorageError):
            self.b.read_bytes("../escape")
        with self.assertRaises(storage.StorageError):
            self.b.write_bytes("a/../../escape", b"x")
        # 前导斜杠被规范化为相对键，不是越界。
        self.b.write_bytes("/abs/path", b"x")
        self.assertEqual(self.b.read_bytes("abs/path"), b"x")

    def test_overwrite_is_idempotent(self):
        self.b.write_bytes("courses/s1/content/u001.json", b"v1")
        self.b.write_bytes("courses/s1/content/u001.json", b"v2")
        self.assertEqual(self.b.read_bytes("courses/s1/content/u001.json"), b"v2")


class OSSSettingsTest(unittest.TestCase):
    def test_from_conf_env_takes_priority(self):
        conf = {"oss": {"endpoint": "conf-host:1", "bucket": "conf-b", "versioning": False}}
        with patch.dict(os.environ, {
            "OSS_ENDPOINT": "env-host:2", "OSS_BUCKET": "env-b",
            "OSS_ACCESS_KEY_ID": "ak", "OSS_SECRET_ACCESS_KEY": "sk",
        }, clear=True):
            s = storage.OSSSettings.from_conf(conf, Path("data"))
        self.assertEqual(s.endpoint, "env-host:2")
        self.assertEqual(s.bucket, "env-b")
        self.assertEqual(s.access_key_id, "ak")
        self.assertFalse(s.versioning)  # 环境没有 OSS_VERSIONING 时用配置值
        self.assertTrue(s.configured)

    def test_not_configured(self):
        with patch.dict(os.environ, {}, clear=True):
            s = storage.OSSSettings.from_conf({}, Path("data"))
        self.assertFalse(s.configured)

    def test_object_key_with_prefix(self):
        s = storage.OSSSettings(prefix="my/prefix")
        self.assertEqual(s.object_key("courses/s1/series.json"),
                         "my/prefix/courses/s1/series.json")


class OSSSigV4Test(unittest.TestCase):
    """不连网，验证签名路径/规范查询符合 S3 规则。"""

    def make_backend(self):
        s = storage.OSSSettings(
            endpoint="192.0.2.1:9000", bucket="earloop-courses", region="us-east-1",
            access_key_id="AK", secret_access_key="SK", cache_dir=Path(tempfile.gettempdir()) / "oss-cache",
        )
        return storage.OSSBackend(s)

    def test_path_style_addressing(self):
        b = self.make_backend()
        self.assertEqual(b._path("courses/s1/media/a.mp3"),
                         "/earloop-courses/courses/s1/media/a.mp3")
        self.assertEqual(b._path(""), "/earloop-courses")

    def test_canonical_query_sorted_and_encoded(self):
        self.assertEqual(storage._canonical_query({"b": "a/c", "a": "1 2"}),
                         "a=1%202&b=a%2Fc")

    def test_presigned_url_shape(self):
        b = self.make_backend()
        url = b.presigned_url("courses/s1/media/a.mp3", 600)
        self.assertIn("X-Amz-Signature=", url)
        self.assertIn("X-Amz-Expires=600", url)
        self.assertIn("/earloop-courses/courses/s1/media/a.mp3?", url)


class FactoryTest(unittest.TestCase):
    def test_no_oss_config_falls_back_to_local(self):
        class Cfg:
            data = Path(tempfile.gettempdir()) / "factory-data"
            app = {}
        with patch.dict(os.environ, {}, clear=True):
            b = storage.get_storage(Cfg())
        self.assertIsInstance(b, storage.LocalBackend)
        self.assertEqual(storage.describe(b)["backend"], "local")

    def test_oss_config_selects_oss(self):
        class Cfg:
            data = Path(tempfile.gettempdir()) / "factory-data"
            app = {}
        with patch.dict(os.environ, {
            "OSS_ENDPOINT": "192.0.2.1:9000", "OSS_BUCKET": "b",
            "OSS_ACCESS_KEY_ID": "ak", "OSS_SECRET_ACCESS_KEY": "sk",
        }, clear=True):
            b = storage.get_storage(Cfg())
        self.assertIsInstance(b, storage.OSSBackend)
        d = storage.describe(b)
        self.assertEqual(d["backend"], "oss")
        self.assertTrue(d["remote"])


if __name__ == "__main__":
    unittest.main()
