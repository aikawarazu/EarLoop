"""上传脚本 scripts/publish-media.py 的单元测试。

覆盖：SigV4 签名（AWS 官方示例向量）、路径编码、ETag 幂等跳过、503 重试、
403 明确的权限提示、dry-run 不写对象、>100MB 直传、对象键与签名 URL 路径一致、
mp3 不外发、按课程过滤。

全部用标准库在 127.0.0.1 上起一个假的 S3：它会真校验 Authorization 头，
签名不对就 403，因此「能传上去」本身就说明签名正确。
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qsl, urlsplit

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "publish-media.py"

SPEC = importlib.util.spec_from_file_location("publish_media", SCRIPT)
pm = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = pm          # dataclass 解析注解时需要能在 sys.modules 找到
SPEC.loader.exec_module(pm)

ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"
SECRET_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
REGION = "us-east-1"
BUCKET = "earloop-test"


# ---------------------------------------------------------------- 假 S3

class FakeS3:
    """按对象键存文件的最小 S3：校验 SigV4、支持 HEAD/PUT、可注入失败。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.objects: dict[str, bytes] = {}
        self.puts = 0
        self.attempts = 0
        self.fail_puts = 0          # 前 N 次 PUT 返回 503
        self.reject = False         # 一律 403（模拟权限不足）
        self.last_headers: dict[str, str] = {}
        self.headers_by_key: dict[str, dict] = {}
        self.sizes: dict[str, int] = {}
        self.last_etag = ""
        self.server = None
        self.thread = None

    # ---- 存储
    def _load(self, key: str) -> bytes | None:
        if key in self.objects:
            return self.objects[key]
        path = self.root / key
        if path.is_file():
            self.objects[key] = path.read_bytes()
            return self.objects[key]
        return None

    def _store(self, key: str, data: bytes) -> None:
        self.objects[key] = data
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    # ---- 生命周期
    def start(self) -> str:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        srv.daemon_threads = True
        srv.fake = self
        self.server = srv
        self.thread = threading.Thread(target=srv.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def fake(self) -> FakeS3:
        return self.server.fake

    def log_message(self, fmt, *args):
        return

    # ---- 响应
    def _plain(self, status: int, body: bytes = b"", headers: dict | None = None):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, str(value))
        if not any(k.lower() == "content-length" for k in (headers or {})):
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _key(self) -> str:
        path = urlsplit(self.path).path
        prefix = f"/{BUCKET}/"
        return path[len(prefix):] if path.startswith(prefix) else path.lstrip("/")

    # ---- 签名校验
    def _signature_ok(self) -> bool:
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith(pm.ALGORITHM + " "):
            return False
        try:
            fields = dict(
                part.strip().split("=", 1) for part in auth[len(pm.ALGORITHM) + 1:].split(","))
            signed = fields["SignedHeaders"].split(";")
            signature = fields["Signature"]
            key_id, date, region, service, _term = fields["Credential"].split("/")
        except (KeyError, ValueError):
            return False
        if key_id != ACCESS_KEY or region != REGION or service != pm.SERVICE:
            return False
        headers = {name: self.headers.get(name, "") for name in signed}
        payload_hash = self.headers.get("x-amz-content-sha256", pm.EMPTY_SHA256)
        canonical, _ = pm.canonical_request(self.command, urlsplit(self.path).path,
                                           dict(parse_qsl(urlsplit(self.path).query)),
                                           headers, payload_hash)
        want, _scope = pm.signature(canonical, SECRET_KEY, date, region,
                                    self.headers.get("x-amz-date", ""))
        return want == signature

    def _check(self) -> bool:
        fake = self.fake
        fake.attempts += 1
        if fake.reject:
            self._plain(403, b"<Error><Code>AccessDenied</Code></Error>")
            return False
        if not self._signature_ok():
            self._plain(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>")
            return False
        return True

    # ---- 方法
    def do_HEAD(self):
        if not self._check():
            return
        data = self.fake._load(self._key())
        if data is None:
            self._plain(404)
            return
        etag = '"%s"' % hashlib.md5(data).hexdigest()
        self._plain(200, b"", {"ETag": etag, "Content-Length": str(len(data)),
                               "Content-Type": "application/octet-stream"})

    def do_PUT(self):
        if not self._check():
            return
        fake = self.fake
        if fake.fail_puts > 0:
            fake.fail_puts -= 1
            self._plain(503, b"<Error><Code>SlowDown</Code></Error>")
            return
        length = int(self.headers.get("Content-Length") or 0)
        digest = hashlib.md5()
        chunks = []
        left = length
        while left > 0:
            chunk = self.rfile.read(min(1024 * 1024, left))
            if not chunk:
                break
            digest.update(chunk)
            if length <= 8 * 1024 * 1024:      # 小文件留在内存便于断言
                chunks.append(chunk)
            left -= len(chunk)
        etag = '"%s"' % digest.hexdigest()
        fake.puts += 1
        fake.last_etag = etag
        fake.last_headers = {k.lower(): v for k, v in self.headers.items()}
        fake.headers_by_key[self._key()] = dict(fake.last_headers)
        fake.sizes[self._key()] = length
        fake.last_key = self._key()
        fake.last_size = length
        if chunks:
            fake._store(self._key(), b"".join(chunks))
        else:
            path = fake.root / self._key()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")            # 只登记键，避免把 100MB 全读进内存
            fake.objects[self._key()] = b""
        self._plain(200, b"", {"ETag": etag})


# ---------------------------------------------------------------- 夹具

class _Base(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="publish-media-"))
        self.data = self.td / "data"
        self.fake = FakeS3(self.td / "bucket")
        self.endpoint = self.fake.start()
        self.addCleanup(self.fake.stop)
        self.addCleanup(shutil.rmtree, self.td, True)

    def course(self, sid: str = "demo") -> Path:
        root = self.data / "courses" / sid
        (root / "media").mkdir(parents=True, exist_ok=True)
        (root / "subtitles").mkdir(parents=True, exist_ok=True)
        return root

    def write(self, path: Path, data: bytes = b"0123456789abcdef") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def env(self, **extra) -> dict:
        env = {
            "S3_ENDPOINT": self.endpoint,
            "S3_BUCKET": BUCKET,
            "S3_REGION": REGION,
            "S3_ACCESS_KEY_ID": ACCESS_KEY,
            "S3_SECRET_ACCESS_KEY": SECRET_KEY,
            "S3_SESSION_TOKEN": "",
            "S3_PREFIX": "",
        }
        env.update(extra)
        return env

    def run_cli(self, *args, env: dict | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env if env is not None else self.env(),
                             clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = pm.main(["--data", str(self.data), *args])
        return code, out.getvalue(), err.getvalue()


# ---------------------------------------------------------------- 签名

class SignatureTest(unittest.TestCase):
    def test_matches_aws_documented_get_object_vector(self):
        """AWS S3 SigV4 文档里的 GET Object 示例，签名必须逐字节一致。"""
        headers = {
            "Host": "examplebucket.s3.amazonaws.com",
            "Range": "bytes=0-9",
            "x-amz-content-sha256": pm.EMPTY_SHA256,
            "x-amz-date": "20130524T000000Z",
        }
        canonical, signed = pm.canonical_request(
            "GET", "/test.txt", None, headers, pm.EMPTY_SHA256)
        digest, scope = pm.signature(canonical, SECRET_KEY, "20130524",
                                     "us-east-1", "20130524T000000Z")
        self.assertEqual(signed, "host;range;x-amz-content-sha256;x-amz-date")
        self.assertEqual(
            digest, "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")
        self.assertEqual(scope, "20130524/us-east-1/s3/aws4_request")

    def test_canonical_uri_encodes_once(self):
        self.assertEqual(pm.canonical_uri("/media/课程 01/a b.m4a"),
                         "/media/%E8%AF%BE%E7%A8%8B%2001/a%20b.m4a")
        self.assertEqual(pm.canonical_uri("/a~b_c-d.e"), "/a~b_c-d.e")
        # 已编码的 % 会被再编码成 %25，所以调用方必须传未编码路径（只编码一次）
        self.assertEqual(pm.canonical_uri("/a%20b"), "/a%2520b")

    def test_signed_headers_are_sorted_and_lowercase(self):
        headers = {"Host": "h", "X-Amz-Date": "d", "Content-Type": "audio/mp4"}
        _block, signed = pm.canonical_headers(headers)
        self.assertEqual(signed, "content-type;host;x-amz-date")

    def test_key_for_url_is_path_without_leading_slash(self):
        self.assertEqual(
            pm.key_for_url("https://cdn.example.com/media/demo/media/%E8%AF%BE%20a.m4a?exp=1"),
            "media/demo/media/课 a.m4a")


# ---------------------------------------------------------------- 配置

class ConfigTest(_Base):
    def test_missing_credentials_prints_hint_without_traceback(self):
        code, out, err = self.run_cli(env={})
        self.assertEqual(code, 2)
        self.assertIn("S3_ACCESS_KEY_ID", err)
        self.assertIn("环境变量", err)
        self.assertNotIn("Traceback", err + out)

    def test_prefix_must_match_media_public_base_url(self):
        self.write(self.course() / "media" / "a.12345678.m4a")
        code, _out, err = self.run_cli(
            "--prefix", "other", "--media-public-base-url", "https://cdn.example.com/earloop")
        self.assertEqual(code, 2)
        self.assertIn("前缀不一致", err)

    def test_prefix_is_taken_from_base_url_path(self):
        self.course()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            target = pm.resolve_target(pm.build_parser().parse_args(
                ["--endpoint", "https://s3.example.com", "--bucket", "b",
                 "--media-public-base-url", "https://cdn.example.com/earloop"]))
        self.assertEqual(target.prefix, "earloop")
        self.assertEqual(target.object_key("demo", "media/a.12345678.m4a"),
                         "earloop/media/demo/media/a.12345678.m4a")

    def test_keys_match_url_guards_origin_and_prefix(self):
        target = pm.Target(pm.Endpoint.parse("https://s3.example.com"), "b",
                           "auto", "earloop",
                           pm.Credentials(ACCESS_KEY, SECRET_KEY))
        base = "https://cdn.example.com/earloop"
        self.assertTrue(pm.keys_match(
            target, "demo", "media/a.12345678.m4a",
            "https://cdn.example.com/earloop/media/demo/media/a.12345678.m4a?exp=1&sig=x",
            base))
        self.assertFalse(pm.keys_match(
            target, "demo", "media/a.12345678.m4a",
            "https://evil.example.com/earloop/media/demo/media/a.12345678.m4a", base))
        self.assertFalse(pm.keys_match(
            target, "demo", "media/a.12345678.m4a",
            "https://cdn.example.com/media/demo/media/a.12345678.m4a", base))


# ---------------------------------------------------------------- 上传

class UploadTest(_Base):
    def test_upload_then_skip_by_etag(self):
        root = self.course()
        self.write(root / "media" / "t-audio.601a83b9.exact.m4a", b"audio-bytes")
        self.write(root / "subtitles" / "u001.main.v1.12345678.lrc", b"1\n")

        code, out, _err = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("上传 2", out)
        self.assertEqual(self.fake.puts, 2)
        self.assertIn("media/demo/media/t-audio.601a83b9.exact.m4a",
                      self.fake.objects)
        media_headers = self.fake.headers_by_key[
            "media/demo/media/t-audio.601a83b9.exact.m4a"]
        self.assertEqual(media_headers.get("cache-control"), pm.IMMUTABLE)
        self.assertIn("audio/mp4", media_headers.get("content-type", ""))
        lrc_headers = self.fake.headers_by_key[
            "media/demo/subtitles/u001.main.v1.12345678.lrc"]
        self.assertIn("text/plain", lrc_headers.get("content-type", ""))

        code, out, _err = self.run_cli("--verbose")
        self.assertEqual(code, 0)
        self.assertIn("跳过 2", out)
        self.assertEqual(self.fake.puts, 2, "第二次不应重复 PUT")

    def test_retries_on_503(self):
        self.write(self.course() / "media" / "a.601a83b9.exact.m4a", b"x" * 4096)
        self.fake.fail_puts = 2
        code, out, _err = self.run_cli("--retries", "4", "--verbose")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.puts, 1)
        self.assertEqual(self.fake.attempts, 4)   # HEAD + 2 次 503 + 成功 PUT

    def test_403_fails_fast_with_permission_hint(self):
        self.write(self.course() / "media" / "a.601a83b9.exact.m4a")
        self.fake.reject = True
        code, out, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("403", out + err)
        self.assertIn("权限", out + err)
        self.assertEqual(self.fake.puts, 0)

    def test_dry_run_does_not_put(self):
        self.write(self.course() / "media" / "a.601a83b9.exact.m4a")
        code, out, _err = self.run_cli("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("计划 1", out)
        self.assertEqual(self.fake.puts, 0)

    def test_dry_run_without_credentials_lists_keys(self):
        self.write(self.course() / "media" / "a.601a83b9.exact.m4a", b"12345678")
        code, out, _err = self.run_cli(
            "--dry-run", "--media-public-base-url", "https://cdn.example.com",
            env={})
        self.assertEqual(code, 0, out)
        self.assertIn("media/demo/media/a.601a83b9.exact.m4a", out)
        self.assertIn("键 ↔ URL", out)

    def test_large_file_over_100mb_is_uploaded_streaming(self):
        path = self.course() / "media" / "big.601a83b9.exact.m4a"
        size = 101 * 1024 * 1024
        with open(path, "wb") as f:
            f.truncate(size)                    # 稀疏文件，读起来是 0
        code, out, _err = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.puts, 1)
        self.assertEqual(self.fake.last_size, size)
        self.assertEqual(self.fake.last_headers.get("x-amz-content-sha256"),
                         pm.UNSIGNED_PAYLOAD)

    def test_course_filter(self):
        for sid in ("demo", "other"):
            root = self.course(sid)
            self.write(root / "media" / f"{sid}.601a83b9.exact.m4a", sid.encode())
        code, out, _err = self.run_cli("--course", "demo")
        self.assertEqual(code, 0, out)
        self.assertEqual(list(self.fake.objects), ["media/demo/media/demo.601a83b9.exact.m4a"])

    def test_mp3_is_never_exposed(self):
        root = self.course()
        self.write(root / "media" / "dup.601a83b9.exact.m4a", b"ok")
        self.write(root / "media" / "dup.601a83b9.mp3", b"shadowed")
        self.write(root / "media" / "bare.601a83b9.mp3", b"bare")
        code, out, _err = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(list(self.fake.objects),
                         ["media/demo/media/dup.601a83b9.exact.m4a"])
        self.assertIn("check_audio.py", out)


# ---------------------------------------------------------------- 校验命令

class VerifyTest(_Base):
    """用真 Hub 的输出核对「签名 URL 路径 == 对象键」。"""

    def _hub(self, media_base: str):
        from backend.hub import store
        from backend.hub.config import Config
        from backend.hub.http import Handler, HubServer

        cfg = Config(data=self.data, legacy_roots=[], host="127.0.0.1", port=0,
                     token="tok", public_base_url="https://learn.example.com",
                     media_public_base_url=media_base, trust_proxy=True,
                     app={"profile": "public",
                          "site": {"resourceBase": "https://learn.example.com",
                                   "personalBase": "https://learn.example.com"},
                          "features": {"admin": False, "studio": False}})
        series = store.create_series(cfg, "Demo")
        sid = series["id"]
        self.write(store.series_dir(cfg, sid) / "media"
                   / "t-audio.601a83b9.exact.m4a", b"0123456789")
        store.save_unit(cfg, sid, "u001", {
            "id": "u001", "index": 1, "title": "U1", "mediaKind": "audio",
            "duration": 1.0, "poster": "", "contentRef": "",
            "audio": [{"id": "t-audio", "variant": "main", "label": "原声",
                       "kind": "audio", "url": "media/t-audio.601a83b9.exact.m4a",
                       "size": 10, "subtitles": []}],
            "subtitles": [],
        })
        store.invalidate()
        srv = HubServer(("127.0.0.1", 0), Handler, cfg)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return sid, f"http://127.0.0.1:{srv.server_address[1]}"

    def test_verify_passes_when_objects_exist(self):
        media_base = "https://cdn.example.com"
        sid, hub = self._hub(media_base)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            target = pm.resolve_target(pm.build_parser().parse_args(
                ["--endpoint", self.endpoint, "--bucket", BUCKET,
                 "--media-public-base-url", media_base]))
        self.assertTrue(pm.keys_match(target, sid, "media/t-audio.601a83b9.exact.m4a",
                                      f"{media_base}/media/{sid}/media/"
                                      "t-audio.601a83b9.exact.m4a?exp=1&sig=x",
                                      media_base))
        code, out, err = self.run_cli(
            "--verify-only", "--verify", hub, "--token", "tok",
            "--media-public-base-url", media_base)
        self.assertEqual(code, 3, out + err)   # 桶里还没有对象
        self.assertIn("不存在", out)

        upload = pm.collect_assets(target, self.data, [], pm.DEFAULT_ASSETS, pm.Report())
        client = pm.S3Client(target)
        for asset in upload:
            pm.upload_one(client, asset, dry_run=False, verbose=False)
        code, out, err = self.run_cli(
            "--verify-only", "--verify", hub, "--token", "tok",
            "--media-public-base-url", media_base, "--verbose")
        self.assertEqual(code, 0, out + err)
        self.assertIn("全部命中", out)


if __name__ == "__main__":
    unittest.main()
