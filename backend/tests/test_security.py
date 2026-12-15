"""admin / studio / studio-api 的鉴权、来源限制、CORS 与文件根目录守卫。"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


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


if __name__ == "__main__":
    unittest.main()
