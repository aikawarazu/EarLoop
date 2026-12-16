"""admin / studio / studio-api 的鉴权、来源限制、CORS 与文件根目录守卫。

后半部分（PublicExposure*）是公网暴露审计的回归：URL 导入 SSRF、安全响应头、
反代头信任、限流桶上限、500 信息泄露、zip 越界。
"""
from __future__ import annotations

import http.client
import io
import json
import shutil
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from backend.hub import access, importer, netguard
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer

PUBLIC = "https://learn.example.com"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _app(admin=True, studio=True, site=None) -> dict:
    return {
        "schemaVersion": 1,
        "profile": "dev",
        "site": site or {"name": "EarLoop",
                         "resourceBase": "http://langsync.local:31366",
                         "personalBase": "http://langsync.local:31366"},
        "features": {"admin": admin, "studio": studio, "plan": True, "playlist": True},
    }


class HubSecurityTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.root = Path(self.td)
        self.srv = None

    def tearDown(self):
        if self.srv is not None:
            self.srv.shutdown()
            self.srv.server_close()
        shutil.rmtree(self.td, ignore_errors=True)

    def start(self, *, token="", app=None, legacy_roots=None):
        cfg = Config(data=self.root / "data", legacy_roots=legacy_roots or [],
                     host="127.0.0.1", port=0, token=token, app=app or _app())
        self.cfg = cfg
        self.srv = HubServer(("127.0.0.1", 0), Handler, cfg)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.origin = self.base
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read()

    def open_no_redirect(self, path, headers=None):
        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with opener.open(req, timeout=20) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def post(self, path, obj=None, headers=None):
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path,
                                     data=json.dumps(obj or {}).encode(),
                                     headers=h)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def options(self, path, headers=None):
        req = urllib.request.Request(self.base + path, method="OPTIONS",
                                     headers=headers or {})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers)

    # ---------------------------------------------------------------- 鉴权
    def test_admin_requires_token_when_configured(self):
        self.start(token="s3cret")
        code, _, _ = self.open_no_redirect("/admin/")
        self.assertEqual(code, 401)
        code, _, _ = self.open_no_redirect("/admin/", {"X-Lingua-Token": "s3cret"})
        self.assertEqual(code, 200)
        code, _, _ = self.open_no_redirect("/admin/",
                                           {"Cookie": "lingua_token=s3cret"})
        self.assertEqual(code, 200)

    def test_query_token_sets_http_only_cookie_and_redirects(self):
        self.start(token="s3cret")
        code, headers, _ = self.open_no_redirect("/admin/?token=s3cret&tab=series")
        self.assertEqual(code, 302)
        self.assertEqual(headers.get("Location"), "/admin/?tab=series")
        cookie = headers.get("Set-Cookie") or ""
        self.assertIn("lingua_token=s3cret", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_token_does_not_gate_public_web_or_api(self):
        self.start(token="s3cret")
        self.assertEqual(self.open_no_redirect("/web/")[0], 200)
        self.assertEqual(self.open_no_redirect("/api/v1/health")[0], 200)

    def test_cross_site_origin_and_sec_fetch_are_rejected(self):
        self.start()
        code, _, _ = self.open_no_redirect("/admin/", {"Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        code, _, _ = self.open_no_redirect("/studio/", {"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(code, 403)
        code, _ = self.post("/studio-api/env", {},
                            {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(code, 403)

    def test_same_origin_browser_request_is_allowed(self):
        self.start()
        code, _, _ = self.open_no_redirect("/admin/", {
            "Origin": self.origin, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(code, 200)
        code, _ = self.post("/studio-api/env", {}, {
            "Origin": self.origin, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(code, 200)

    def test_features_disable_admin_and_studio(self):
        self.start(app=_app(admin=False, studio=False))
        self.assertEqual(self.open_no_redirect("/admin/")[0], 404)
        self.assertEqual(self.open_no_redirect("/studio/")[0], 404)
        self.assertEqual(self.open_no_redirect("/studio-api/events")[0], 404)
        self.assertEqual(self.post("/studio-api/env", {})[0], 404)
        code, headers, _ = self.open_no_redirect("/")
        self.assertEqual(code, 302)
        self.assertEqual(headers.get("Location"), "/web/")

    # ---------------------------------------------------------------- CORS
    def test_cors_is_not_wildcard(self):
        self.start()
        status, headers = self.options("/api/v1/health",
                                       {"Origin": "http://evil.example"})
        self.assertEqual(status, 204)
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(headers.get("Access-Control-Allow-Methods"), None)

        status, headers = self.options("/api/v1/health", {"Origin": self.origin})
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), self.origin)

        status, headers, _ = self.get("/api/v1/health", {"Origin": self.origin})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), self.origin)

        status, headers, _ = self.get("/api/v1/health", {"Origin": "http://evil.example"})
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_configured_site_origin_is_allowed(self):
        self.start()
        status, headers, _ = self.get("/api/v1/health",
                                      {"Origin": "http://langsync.local:31366"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"),
                         "http://langsync.local:31366")

    # ---------------------------------------------------------------- Studio 文件边界
    def test_studio_media_rejects_paths_outside_allowed_roots(self):
        self.start()
        outside = self.root / "secret.txt"
        outside.write_text("TOP-SECRET", encoding="utf-8")
        q = urllib.parse.quote(str(outside))
        code, _, body = self.open_no_redirect("/studio-api/media?p=" + q)
        self.assertEqual(code, 403)
        self.assertNotIn(b"TOP-SECRET", body)

        allowed = self.cfg.inbox / "ok.txt"
        allowed.write_bytes(b"INBOX-OK")
        q = urllib.parse.quote(str(allowed))
        code, headers, body = self.open_no_redirect("/studio-api/media?p=" + q)
        self.assertEqual(code, 200)
        self.assertEqual(body, b"INBOX-OK")

    def test_studio_call_rejects_paths_outside_allowed_roots(self):
        self.start()
        outside = self.root / "secret.mp3"
        outside.write_bytes(b"TOP-SECRET")
        status, body = self.post("/studio-api/load", {"path": str(outside)})
        self.assertEqual(status, 403)
        status, body = self.post("/studio-api/probe", {"path": "/etc/passwd"})
        self.assertEqual(status, 403)
        status, body = self.post("/studio-api/export_pack", {
            "units": [{"audio": "/etc/passwd", "sentences": []}],
        })
        self.assertEqual(status, 403)

    def test_studio_media_inside_course_media_is_served(self):
        self.start()
        media = self.cfg.courses / "sid" / "media"
        media.mkdir(parents=True)
        target = media / "a.mp3"
        target.write_bytes(b"COURSE-MEDIA")
        q = urllib.parse.quote(str(target))
        code, headers, body = self.open_no_redirect("/studio-api/media?p=" + q)
        self.assertEqual(code, 200)
        self.assertEqual(body, b"COURSE-MEDIA")


class _InnerServer:
    """模拟「内网里的另一个服务」：只记录有没有人打进来。"""

    def __init__(self) -> None:
        self.hits: list[str] = []
        outer = self

        class _H(BaseHTTPRequestHandler):
            def do_HEAD(self):
                outer.hits.append("HEAD " + self.path)
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                outer.hits.append("GET " + self.path)
                body = b"INTERNAL-ONLY"
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


class PublicExposureHardeningTest(unittest.TestCase):
    """公网模式下服务端出站、响应头与反代头信任的回归。"""

    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.root = Path(self.td)
        self.srv = None
        self.inner = None

    def tearDown(self):
        if self.inner is not None:
            self.inner.close()
        if self.srv is not None:
            self.srv.shutdown()
            self.srv.server_close()
        shutil.rmtree(self.td, ignore_errors=True)

    def start(self, **kwargs):
        params = dict(data=self.root / "data", legacy_roots=[],
                      host="127.0.0.1", port=0, token="pubtoken-audit-0000000000",
                      public_base_url=PUBLIC, trust_proxy=True,
                      app={"schemaVersion": 1, "profile": "public",
                           "site": {"name": "EarLoop", "resourceBase": PUBLIC,
                                    "personalBase": PUBLIC},
                           "features": {"admin": False, "studio": False,
                                        "plan": True, "playlist": True}})
        params.update(kwargs)
        self.cfg = Config(**params)
        self.srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self.cfg

    def request(self, method, path, headers=None, body=None, timeout=20):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=body,
                         headers=dict(headers or {}))
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def post_json(self, path, obj, headers=None):
        h = {"Content-Type": "application/json",
             "X-Lingua-Token": self.cfg.token}
        h.update(headers or {})
        return self.request("POST", path, h, json.dumps(obj).encode())

    # ------------------------------------------------------------ SSRF
    def test_url_import_cannot_reach_loopback(self):
        """URL 导入指向 127.0.0.1：内网服务一个包都收不到。"""
        self.inner = _InnerServer()
        self.start()
        url = f"http://127.0.0.1:{self.inner.port}/private.mp3"
        code, _, body = self.post_json("/api/v1/ingest", {"url": url})
        self.assertIn(code, (400, 202))
        deadline = threading.Event()
        deadline.wait(1.5)  # 给后台任务足够时间去「偷偷」出站
        self.assertEqual(self.inner.hits, [], f"内网收到了请求：{self.inner.hits}")
        job_id = ""
        try:
            job_id = json.loads(body).get("jobId") or ""
        except ValueError:
            pass
        if job_id:
            code, _, raw = self.request("GET", f"/api/v1/jobs/{job_id}",
                                        {"X-Lingua-Token": self.cfg.token})
            detail = raw.decode("utf-8")
            self.assertIn("不允许导入本机", detail)

    def test_url_import_rejects_cloud_metadata(self):
        self.start()
        for url in ("http://169.254.169.254/latest/meta-data/a.mp3",
                    "http://localhost:31366/api/v1/health.mp3",
                    "http://metadata.google.internal/x.mp3"):
            code, _, body = self.post_json("/api/v1/ingest", {"url": url})
            self.assertEqual(code, 400, f"{url} 应被拒绝：{body[:120]!r}")
            self.assertIn("不允许导入", body.decode("utf-8"))

    def test_non_http_scheme_is_rejected(self):
        self.start()
        code, _, body = self.post_json("/api/v1/ingest", {"url": "file:///etc/passwd"})
        self.assertEqual(code, 400)
        self.assertIn("http", body.decode("utf-8"))

    def test_netguard_policy_is_scope_driven(self):
        """dev / 局域网模式保持原行为：可以从本机服务导入。"""
        target = "http://127.0.0.1:9/x.mp3"
        with netguard.local_allowed_scope(True):
            self.assertEqual(netguard.check(target), target)
        with netguard.local_allowed_scope(False):
            with self.assertRaises(netguard.UrlBlocked):
                netguard.check(target)
            with self.assertRaises(netguard.UrlBlocked):
                netguard.check("http://[::1]/x.mp3")
            with self.assertRaises(netguard.UrlBlocked):
                netguard.check("http://[::ffff:127.0.0.1]/x.mp3")
            with self.assertRaises(netguard.UrlBlocked):
                netguard.check("http://0.0.0.0/x.mp3")
            with self.assertRaises(netguard.UrlBlocked):
                netguard.check("http://[fd00:ec2::254]/x.mp3")
            # 家庭 NAS 是最常见的合法来源，私网段必须放行
            self.assertEqual(netguard.check("http://192.168.1.9/x.mp3"),
                             "http://192.168.1.9/x.mp3")

    def test_redirect_to_loopback_is_reblocked(self):
        handler = netguard._GuardedRedirect()
        with netguard.local_allowed_scope(False):
            with self.assertRaises(netguard.UrlBlocked):
                handler.redirect_request(
                    mock.MagicMock(), None, 302, "Found", {},
                    "http://127.0.0.1:31366/api/v1/library")

    # ------------------------------------------------------------ 安全响应头
    def test_security_headers_on_pages_and_api(self):
        self.start()
        code, headers, _ = self.request("GET", "/web/")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(headers.get("X-Frame-Options"), "SAMEORIGIN")
        csp = headers.get("Content-Security-Policy") or ""
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertNotIn("unsafe-inline'; script-src", csp)

        code, headers, _ = self.request("GET", "/api/v1/health")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertNotIn("Content-Security-Policy", headers)

        code, headers, _ = self.request("GET", "/auth")
        self.assertEqual(headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertIn("script-src 'unsafe-inline'",
                      headers.get("Content-Security-Policy") or "")

    # ------------------------------------------------------------ 反代头信任
    def test_forwarded_for_uses_nearest_hop(self):
        """客户端自带的 XFF 不能被当成客户端 IP（否则限流分桶可自定义）。"""
        meta = access.request_meta(
            {"X-Forwarded-For": "1.2.3.4, 203.0.113.9"},
            "127.0.0.1", trust_proxy=True)
        self.assertEqual(meta["client_ip"], "203.0.113.9")
        # 关闭信任时完全不读
        meta = access.request_meta({"X-Forwarded-For": "1.2.3.4"},
                                   "10.0.0.5", trust_proxy=False)
        self.assertEqual(meta["client_ip"], "10.0.0.5")

    def test_rate_limiter_bucket_count_is_capped(self):
        limiter = access.RateLimiter(60, 60)
        limiter.MAX_BUCKETS = 32
        for i in range(200):
            limiter.hit(f"10.0.0.{i}|anon", now=1000.0 + i * 0.001)
        self.assertLessEqual(len(limiter._buckets), 32)

    def test_origin_is_anchored_to_public_base_url(self):
        """反代透传伪造的 X-Forwarded-Host 不能变成「同源」。"""
        self.start()
        token = {"X-Lingua-Token": self.cfg.token}
        code, _, _ = self.post_json("/api/v1/rescan", {}, {
            **token, "Origin": "https://evil.example",
            "X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.example"})
        self.assertEqual(code, 403)

        code, _, _ = self.post_json("/api/v1/rescan", {}, {
            **token, "Origin": PUBLIC,
            "X-Forwarded-Proto": "https", "X-Forwarded-Host": "learn.example.com"})
        self.assertEqual(code, 200)

    # ------------------------------------------------------------ 错误信息
    def test_internal_error_does_not_leak_details(self):
        self.start()
        with mock.patch.object(Handler, "v1_health",
                               side_effect=OSError("SQLITE_CORRUPT at /srv/secret.db")):
            code, _, body = self.request("GET", "/api/v1/health")
        self.assertEqual(code, 500)
        text = body.decode("utf-8")
        self.assertNotIn("SQLITE_CORRUPT", text)
        self.assertNotIn("OSError", text)
        self.assertNotIn("/srv/secret.db", text)

    # ------------------------------------------------------------ 上传 / 导入
    def test_oversize_declared_upload_closes_connection(self):
        """声明 5GB 的请求体：立刻 400，并且不再复用这条连接。"""
        self.start()
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        try:
            sock.sendall(
                b"POST /api/v1/upload HTTP/1.1\r\nHost: x\r\n"
                + b"X-Lingua-Token: " + self.cfg.token.encode() + b"\r\n"
                + b"X-File-Name: a.bin\r\nContent-Length: 5000000000\r\n\r\n")
            head = sock.recv(4096)
            self.assertIn(b"400", head.split(b"\r\n", 1)[0])
            sock.settimeout(5)
            rest = head
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                rest += chunk
            self.assertIn(b'"error"', rest, "400 应该带回 JSON 错误体")
        finally:
            sock.close()

    def test_upload_file_name_cannot_escape_inbox(self):
        self.start()
        code, _, body = self.request(
            "POST", "/api/v1/upload",
            {"X-Lingua-Token": self.cfg.token, "X-File-Name": "../../etc/evil.sh"},
            body=b"MZ")
        self.assertEqual(code, 201)
        info = json.loads(body)
        self.assertEqual(info["name"], "evil.sh")
        self.assertTrue(info["path"].startswith(str(self.cfg.inbox)))
        self.assertNotIn("..", info["fileId"])

        code, _, body = self.request(
            "POST", "/api/v1/upload",
            {"X-Lingua-Token": self.cfg.token, "X-File-Name": ".."}, body=b"MZ")
        self.assertEqual(code, 201)
        self.assertEqual(json.loads(body)["name"], "upload.bin")

    def test_zip_slip_entry_is_rejected(self):
        src = self.root / "pack.zip"
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("../escape.json", json.dumps({"units": []}))
        cfg = Config(data=self.root / "data", legacy_roots=[], token="")
        with self.assertRaises(ValueError) as ctx:
            importer.import_package(cfg, src)
        self.assertIn("越界", str(ctx.exception))
        self.assertFalse((self.root / "escape.json").exists())


if __name__ == "__main__":
    unittest.main()
