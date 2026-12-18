"""公网访问模式：鉴权、签名媒体、Range/ETag、限流、Origin 校验与 Studio 开关。"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from backend.hub import access, store
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer

PUBLIC = "https://learn.example.com"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _app(profile="public", admin=False, studio=False) -> dict:
    return {
        "schemaVersion": 1,
        "profile": profile,
        "site": {"name": "EarLoop",
                 "resourceBase": PUBLIC,
                 "personalBase": PUBLIC},
        "features": {"admin": admin, "studio": studio, "plan": True, "playlist": True},
    }


def make_course(cfg, body: bytes = b"0123456789abcdef") -> str:
    """建一门带真实媒体文件的课程，用于签名/Range/ETag 验证。"""
    series = store.create_series(cfg, "Public Course")
    sid = series["id"]
    sd = store.series_dir(cfg, sid)
    media = sd / "media" / "a.exact.m4a"
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_bytes(body)
    store.save_unit(cfg, sid, "u001", {
        "id": "u001", "index": 1, "title": "Unit 1", "mediaKind": "audio",
        "duration": 1.0, "poster": "", "contentRef": "",
        "audio": [{"id": "t-audio", "variant": "main", "label": "原声",
                   "kind": "audio", "url": "media/a.exact.m4a",
                   "size": len(body), "subtitles": []}],
        "subtitles": [],
    })
    store.invalidate()
    return sid


class _ServerCase(unittest.TestCase):
    app = None

    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.root = Path(self.td)
        self.srv = None

    def tearDown(self):
        if self.srv is not None:
            self.srv.shutdown()
            self.srv.server_close()
        shutil.rmtree(self.td, ignore_errors=True)

    def start(self, **kwargs):
        params = dict(data=self.root / "data", legacy_roots=[], host="127.0.0.1",
                      port=0, token="pubtoken",
                      public_base_url=PUBLIC, trust_proxy=True)
        params.update(kwargs)
        params.setdefault("app", self.app or _app())
        self.cfg = Config(**params)
        self.srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self.cfg

    def request(self, path, headers=None, method=None, data=None):
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=headers or {}, method=method)
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=20) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def get(self, path, headers=None):
        return self.request(path, headers)

    def post(self, path, obj=None, headers=None):
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        return self.request(path, h, "POST", json.dumps(obj or {}).encode())

    def login(self) -> str:
        """走 ?token= 换签名 Cookie，返回可直接放进 Cookie 头的值。"""
        code, headers, _ = self.get("/auth?token=pubtoken")
        self.assertEqual(code, 302)
        raw = headers.get("Set-Cookie") or ""
        self.assertIn(access.SESSION_COOKIE + "=", raw)
        return raw.split(";", 1)[0]

    def authed(self, extra=None) -> dict:
        headers = {"Cookie": self.login()}
        headers.update(extra or {})
        return headers


class PublicAuthTest(_ServerCase):
    def test_health_is_open_and_describes_access_mode(self):
        self.start()
        code, _, body = self.get("/api/v1/health")
        self.assertEqual(code, 200)
        health = json.loads(body)
        self.assertEqual(health["access"]["mode"], "public")
        self.assertTrue(health["access"]["tokenRequired"])
        self.assertTrue(health["access"]["signedMedia"])
        self.assertFalse(health["features"]["studio"])

    def test_library_requires_login(self):
        self.start()
        code, _, body = self.get("/api/v1/library")
        self.assertEqual(code, 401)
        self.assertEqual(json.loads(body)["error"]["code"], "unauthorized")
        code, _, _ = self.get("/api/v1/library", self.authed())
        self.assertEqual(code, 200)
        # 学习页外壳不拦截，登录后才能取数据
        self.assertEqual(self.get("/web/")[0], 200)

    def test_token_exchange_sets_signed_cookie(self):
        self.start()
        code, headers, _ = self.get("/auth?token=wrong")
        self.assertEqual(code, 401)
        self.assertNotIn("Set-Cookie", headers)
        code, headers, _ = self.get("/auth?token=pubtoken&next=/web/")
        self.assertEqual(code, 302)
        self.assertEqual(headers.get("Location"), "/web/")
        cookie = headers.get("Set-Cookie") or ""
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        # Cookie 里必须是签名载荷，而不是明文令牌
        self.assertNotIn("pubtoken", cookie)
        self.assertIn(access.SESSION_COOKIE, cookie)

    def test_header_and_query_token_are_accepted(self):
        self.start()
        self.assertEqual(self.get("/api/v1/library",
                                  {"X-Lingua-Token": "pubtoken"})[0], 200)
        self.assertEqual(self.get("/api/v1/library",
                                  {"Authorization": "Bearer pubtoken"})[0], 200)
        self.assertEqual(self.get("/api/v1/library?token=pubtoken")[0], 200)
        self.assertEqual(self.get("/api/v1/library?token=nope")[0], 401)

    def test_expired_session_cookie_is_rejected(self):
        self.start()
        expired = access.issue_session(self.cfg.session_secret, -5)
        code, _, _ = self.get("/api/v1/library",
                              {"Cookie": f"{access.SESSION_COOKIE}={expired}"})
        self.assertEqual(code, 401)
        forged = access.issue_session(b"another-secret", 600)
        self.assertEqual(self.get("/api/v1/library",
                                  {"Cookie": f"{access.SESSION_COOKIE}={forged}"})[0], 401)

    def test_login_and_logout_endpoints(self):
        self.start()
        code, headers, _ = self.post("/auth/login", {"token": "pubtoken"})
        self.assertEqual(code, 200)
        self.assertIn(access.SESSION_COOKIE, headers.get("Set-Cookie") or "")
        code, headers, _ = self.post("/auth/login", {"token": "bad"})
        self.assertEqual(code, 401)
        code, headers, _ = self.post("/auth/logout", {})
        self.assertEqual(code, 200)
        self.assertIn("Max-Age=0", headers.get("Set-Cookie") or "")

    def test_access_endpoint_reports_login_state(self):
        self.start()
        code, _, body = self.get("/api/v1/access")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertFalse(data["authenticated"])
        self.assertTrue(data["tokenRequired"])
        self.assertEqual(data["mediaBase"], PUBLIC)
        code, _, body = self.get("/api/v1/access", self.authed())
        self.assertTrue(json.loads(body)["authenticated"])

    def test_unsigned_library_media_is_gated(self):
        self.start()
        sid = make_course(self.cfg)
        path = f"/library/{sid}/media/a.exact.m4a"
        self.assertEqual(self.get(path)[0], 401)
        code, _, body = self.get(path, self.authed())
        self.assertEqual(code, 200)
        self.assertEqual(body, b"0123456789abcdef")

    def test_browser_navigation_redirects_to_login_page(self):
        self.start()
        code, headers, _ = self.get("/admin/", {"Accept": "text/html"})
        self.assertEqual(code, 302)
        self.assertTrue(headers.get("Location", "").startswith("/auth?next="))
        code, _, body = self.get("/auth")
        self.assertEqual(code, 401)
        self.assertIn("访问令牌", body.decode("utf-8"))


class PublicMediaTest(_ServerCase):
    def signed_url(self, sid: str) -> str:
        code, _, body = self.get(f"/api/v1/course/{sid}.json", self.authed())
        self.assertEqual(code, 200)
        course = json.loads(body)
        url = course["units"][0]["audio"][0]["url"]
        self.assertTrue(url.startswith(PUBLIC + f"/media/{sid}/media/"), url)
        self.assertIn("exp=", url)
        self.assertIn("sig=", url)
        return url

    def test_course_json_uses_signed_media_urls(self):
        self.start()
        sid = make_course(self.cfg)
        url = self.signed_url(sid)
        parts = urllib.parse.urlsplit(url)
        code, headers, body = self.get(parts.path + "?" + parts.query)
        self.assertEqual(code, 200)
        self.assertEqual(body, b"0123456789abcdef")
        self.assertIn("immutable", headers.get("Cache-Control") or "")
        self.assertTrue(headers.get("ETag"))

    def test_media_public_base_url_overrides_host(self):
        self.start(media_public_base_url="https://cdn.example.com")
        sid = make_course(self.cfg)
        code, _, body = self.get(f"/api/v1/course/{sid}.json", self.authed())
        url = json.loads(body)["units"][0]["audio"][0]["url"]
        self.assertTrue(url.startswith("https://cdn.example.com/media/"), url)
        # 签名仍然由 Hub 校验：把同一路径打回 Hub 必须能取到
        parts = urllib.parse.urlsplit(url)
        self.assertEqual(self.get(parts.path + "?" + parts.query)[0], 200)

    def test_media_cors_allows_cdn_origin_and_exposes_range_headers(self):
        """CDN 域名是配置里声明过的来源：媒体响应要能被跨域 fetch 读取。"""
        self.start(media_public_base_url="https://cdn.example.com")
        sid = make_course(self.cfg)
        code, _, body = self.get(f"/api/v1/course/{sid}.json", self.authed())
        url = json.loads(body)["units"][0]["audio"][0]["url"]
        parts = urllib.parse.urlsplit(url)
        target = parts.path + "?" + parts.query

        code, headers, _ = self.get(target, {"Origin": "https://cdn.example.com"})
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"),
                         "https://cdn.example.com")
        self.assertIn("Content-Range", headers.get("Access-Control-Expose-Headers") or "")
        self.assertIn("ETag", headers.get("Access-Control-Expose-Headers") or "")

        code, headers, _ = self.get(target, {"Origin": "https://cdn.example.com",
                                            "Range": "bytes=0-3"})
        self.assertEqual(code, 206)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"),
                         "https://cdn.example.com")

        code, headers, _ = self.get(target, {"Origin": "https://evil.example",
                                            "Range": "bytes=0-3"})
        self.assertEqual(code, 206)
        self.assertFalse(headers.get("Access-Control-Allow-Origin"))

        code, headers, _ = self.request("/media/" + sid + "/media/a.exact.m4a",
                                       {"Origin": "https://cdn.example.com"},
                                       "OPTIONS")
        self.assertEqual(code, 204)
        self.assertIn("If-Range", headers.get("Access-Control-Allow-Headers") or "")

    def test_tampered_signature_and_expiry_are_rejected(self):
        self.start()
        sid = make_course(self.cfg)
        parts = urllib.parse.urlsplit(self.signed_url(sid))
        query = dict(urllib.parse.parse_qsl(parts.query))

        bad = parts.path + "?" + urllib.parse.urlencode(
            {"exp": query["exp"], "sig": query["sig"][:-2] + "xx"})
        code, _, body = self.get(bad)
        self.assertEqual(code, 403)
        self.assertIn("签名无效", json.loads(body)["message"])

        expired = int(time.time()) - 30
        sig = access.sign_media(self.cfg.media_secret, sid,
                                "media/a.exact.m4a", expired)
        code, _, body = self.get(f"/media/{sid}/media/a.exact.m4a?exp={expired}&sig={sig}")
        self.assertEqual(code, 403)
        self.assertIn("过期", json.loads(body)["message"])

    def test_signature_is_bound_to_the_file(self):
        self.start()
        sid = make_course(self.cfg)
        (store.series_dir(self.cfg, sid) / "media" / "b.exact.m4a").write_bytes(b"OTHER")
        parts = urllib.parse.urlsplit(self.signed_url(sid))
        query = dict(urllib.parse.parse_qsl(parts.query))
        swapped = (f"/media/{sid}/media/b.exact.m4a?"
                   + urllib.parse.urlencode(query))
        self.assertEqual(self.get(swapped)[0], 403)

    def test_missing_signature_is_rejected(self):
        self.start()
        sid = make_course(self.cfg)
        code, _, _ = self.get(f"/media/{sid}/media/a.exact.m4a")
        self.assertEqual(code, 403)

    def test_media_path_traversal_is_rejected(self):
        self.start()
        sid = make_course(self.cfg)
        secret = self.root / "secret.txt"
        secret.write_text("TOP-SECRET", encoding="utf-8")
        exp = int(time.time()) + 600
        rel = "../../secret.txt"
        sig = access.sign_media(self.cfg.media_secret, sid, rel, exp)
        code, _, body = self.get(f"/media/{sid}/{rel}?exp={exp}&sig={sig}")
        self.assertEqual(code, 403)
        self.assertNotIn(b"TOP-SECRET", body)

    def test_range_etag_and_if_range(self):
        self.start()
        sid = make_course(self.cfg)
        parts = urllib.parse.urlsplit(self.signed_url(sid))
        target = parts.path + "?" + parts.query

        code, headers, body = self.get(target, {"Range": "bytes=0-3"})
        self.assertEqual(code, 206)
        self.assertEqual(body, b"0123")
        self.assertEqual(headers.get("Content-Range"), "bytes 0-3/16")
        self.assertEqual(headers.get("Accept-Ranges"), "bytes")
        etag = headers.get("ETag")
        self.assertTrue(etag)

        code, headers, body = self.get(target, {"Range": "bytes=-4"})
        self.assertEqual(code, 206)
        self.assertEqual(body, b"cdef")

        code, headers, _ = self.get(target, {"If-None-Match": etag})
        self.assertEqual(code, 304)
        self.assertEqual(headers.get("ETag"), etag)

        code, _, body = self.get(target, {"If-Range": '"stale"', "Range": "bytes=0-3"})
        self.assertEqual(code, 200)
        self.assertEqual(body, b"0123456789abcdef")

        code, _, body = self.get(target, {"If-Range": etag, "Range": "bytes=4-7"})
        self.assertEqual(code, 206)
        self.assertEqual(body, b"4567")

        code, headers, _ = self.get(target, {"Range": "bytes=99-120"})
        self.assertEqual(code, 416)
        self.assertEqual(headers.get("Content-Range"), "bytes */16")


class PublicWriteTest(_ServerCase):
    def test_cross_site_origin_is_rejected_for_writes(self):
        self.start()
        headers = self.authed({"Origin": "https://evil.example",
                               "Sec-Fetch-Site": "cross-site"})
        code, _, _ = self.post("/api/v1/progress", {"doc": {}}, headers)
        self.assertEqual(code, 403)
        code, _, _ = self.post("/api/v1/progress", {"doc": {}},
                               self.authed({"Sec-Fetch-Site": "cross-site"}))
        self.assertEqual(code, 403)

    def test_same_origin_write_is_allowed(self):
        self.start()
        code, _, body = self.post("/api/v1/progress", {"doc": {}},
                                  self.authed({"Origin": PUBLIC,
                                               "Sec-Fetch-Site": "same-origin"}))
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_trusted_proxy_headers_define_the_origin(self):
        self.start(public_base_url="")
        code, _, _ = self.post("/api/v1/progress", {"doc": {}}, self.authed({
            "Origin": "https://other.example", "Sec-Fetch-Site": "same-origin"}))
        self.assertEqual(code, 403)
        code, _, _ = self.post("/api/v1/progress", {"doc": {}}, self.authed({
            "Origin": "https://tunnel.example",
            "X-Forwarded-Proto": "https", "X-Forwarded-Host": "tunnel.example"}))
        self.assertEqual(code, 200)

    def test_untrusted_forwarded_headers_are_ignored(self):
        self.start(trust_proxy=False, public_base_url="")
        code, _, _ = self.post("/api/v1/progress", {"doc": {}}, self.authed({
            "Origin": "https://spoof.example",
            "X-Forwarded-Proto": "https", "X-Forwarded-Host": "spoof.example"}))
        self.assertEqual(code, 403)


class RateLimitTest(_ServerCase):
    def test_rate_limit_returns_429_with_retry_after(self):
        self.start(rate_limit=3, rate_burst=3)
        codes = [self.get("/api/v1/health")[0] for _ in range(3)]
        self.assertEqual(codes, [200, 200, 200])
        code, headers, body = self.get("/api/v1/health")
        self.assertEqual(code, 429)
        self.assertTrue(headers.get("Retry-After"))
        self.assertGreaterEqual(int(headers["Retry-After"]), 1)
        self.assertEqual(json.loads(body)["error"]["code"], "rate_limited")

    def test_rate_limiter_refills_over_time(self):
        limiter = access.RateLimiter(60, 1)
        self.assertTrue(limiter.hit("k", now=1000.0)[0])
        ok, retry = limiter.hit("k", now=1000.0)
        self.assertFalse(ok)
        self.assertGreater(retry, 0)
        self.assertTrue(limiter.hit("k", now=1001.1)[0])


class StudioToggleTest(_ServerCase):
    def test_studio_is_closed_in_public_mode_by_default(self):
        self.start()
        self.assertEqual(self.get("/studio/", self.authed())[0], 404)
        self.assertEqual(self.post("/studio-api/env", {}, self.authed())[0], 404)

    def test_studio_can_be_opened_explicitly(self):
        self.start(enable_studio=True)
        self.assertEqual(self.get("/studio/", self.authed())[0], 200)


class AccessConfigTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.root = Path(self.td)

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def args(self, *extra):
        return ["--data", str(self.root / "data"), "--port", "0", *extra]

    def test_bind_defaults_to_loopback(self):
        cfg = Config.from_args(self.args())
        self.assertEqual(cfg.host, "127.0.0.1")
        self.assertFalse(cfg.public_mode)
        self.assertEqual(cfg.rate_limit, 0)
        self.assertFalse(cfg.signed_media)

    def test_bind_can_be_opened_for_lan(self):
        cfg = Config.from_args(self.args("--bind", "0.0.0.0"))
        self.assertEqual(cfg.host, "0.0.0.0")

    def test_public_mode_generates_and_persists_token(self):
        cfg = Config.from_args(self.args("--public",
                                         "--public-base-url", PUBLIC))
        self.assertTrue(cfg.public_mode)
        self.assertTrue(cfg.token)
        self.assertTrue(cfg.token_generated)
        self.assertEqual(cfg.token_path().read_text(encoding="utf-8").strip(), cfg.token)
        self.assertEqual(cfg.token_path().stat().st_mode & 0o777, 0o600)
        self.assertTrue(cfg.signed_media)
        self.assertFalse(cfg.features["studio"])
        self.assertEqual(cfg.validate_access(), [])
        again = Config.from_args(self.args("--public"))
        self.assertEqual(again.token, cfg.token)
        self.assertFalse(again.token_generated)

    def test_public_base_url_is_validated(self):
        cfg = Config.from_args(self.args("--public",
                                         "--public-base-url", "ftp://x"))
        self.assertIn("publicBaseUrl 必须是 http:// 或 https:// 地址",
                      cfg.validate_access())
        cfg = Config.from_args(self.args("--public-base-url",
                                         "https://x.example:8080"))
        self.assertTrue(any("8080" in e for e in cfg.validate_access()))

    def test_public_mode_warns_about_direct_listen(self):
        cfg = Config.from_args(self.args("--public", "--bind", "0.0.0.0",
                                         "--token", "t"))
        warnings = " ".join(cfg.warnings())
        self.assertIn("127.0.0.1", warnings)

    def test_env_token_is_used_in_public_mode(self):
        import os
        old = os.environ.get("LINGUA_ACCESS_TOKEN")
        os.environ["LINGUA_ACCESS_TOKEN"] = "env-token"
        try:
            cfg = Config.from_args(self.args("--public"))
            self.assertEqual(cfg.token, "env-token")
            self.assertFalse(cfg.token_generated)
        finally:
            if old is None:
                os.environ.pop("LINGUA_ACCESS_TOKEN", None)
            else:
                os.environ["LINGUA_ACCESS_TOKEN"] = old


if __name__ == "__main__":
    unittest.main()
