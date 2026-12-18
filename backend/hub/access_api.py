"""公网访问模式的 HTTP 动作：/auth、/media/<sid>/<rel>、/api/v1/access。

  /auth            浏览器入口：?token=… 换签名 Cookie 后 302 到干净地址
  /auth/login      JSON 登录（网页登录框 / 脚本用）
  /auth/logout     清除 Cookie
  /media/<sid>/…   签名媒体；Range/ETag/长缓存由 transport.send_file 负责
  /api/v1/access   当前访问模式与登录态，供客户端决定是否提示登录
"""
from __future__ import annotations

import hmac
from http.cookies import SimpleCookie
from urllib.parse import quote

from . import access, pack, store
from .transport import safe_join, send_file

MEDIA_CACHE = "public, max-age=31536000, immutable"


def _token_equal(got: str, want: str) -> bool:
    return bool(got) and bool(want) and hmac.compare_digest(str(got), str(want))


class AccessApi:
    # ------------------------------------------------------------ 工具
    def _safe_next(self, raw: str) -> str:
        """只允许站内相对地址，避免 ?next= 被当成开放重定向。"""
        text = str(raw or "").strip()
        if not text.startswith("/") or text.startswith("//") or text.startswith("/\\"):
            return "/web/"
        return text

    def _wants_html(self) -> bool:
        return "text/html" in (self.headers.get("Accept") or "").lower()

    def _cookie_secure(self) -> bool:
        return self._meta()["scheme"] == "https"

    def _session_cookie(self) -> str:
        cfg = self.server.cfg
        jar = SimpleCookie()
        jar[access.SESSION_COOKIE] = access.issue_session(
            cfg.session_secret, int(cfg.session_ttl))
        morsel = jar[access.SESSION_COOKIE]
        morsel["path"] = "/"
        morsel["httponly"] = True
        morsel["samesite"] = "Lax"
        morsel["max-age"] = int(cfg.session_ttl)
        if self._cookie_secure():
            morsel["secure"] = True
        return morsel.OutputString()

    def _legacy_cookie(self) -> str:
        """dev 模式的旧行为：直接把访问令牌写进 HttpOnly Cookie。"""
        jar = SimpleCookie()
        jar[access.TOKEN_COOKIE] = str(self.server.cfg.token)
        morsel = jar[access.TOKEN_COOKIE]
        morsel["path"] = "/"
        morsel["httponly"] = True
        morsel["samesite"] = "Strict"
        morsel["max-age"] = 7 * 24 * 3600
        return morsel.OutputString()

    def _send_auth_cookie(self, location: str = "") -> None:
        cfg = self.server.cfg
        cookie = self._session_cookie() if cfg.public_mode else self._legacy_cookie()
        if location:
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Set-Cookie", cookie)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = ('{"ok":true,"public":%s}' % ("true" if cfg.public_mode else "false")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Set-Cookie", cookie)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # ------------------------------------------------------------ /auth
    def auth_page(self, m, q):
        cfg = self.server.cfg
        nxt = self._safe_next((q.get("next") or ["/web/"])[0])
        supplied = (q.get("token") or [""])[0]
        if supplied and _token_equal(supplied, cfg.token):
            return self._send_auth_cookie(nxt)
        if supplied:
            return self._auth_page(401, nxt, error="访问令牌不正确")
        if self._authenticated():
            return self._send_auth_cookie(nxt)
        return self._auth_page(401, nxt)

    def auth_login(self, m, q):
        cfg = self.server.cfg
        try:
            payload = self._body()
        except ValueError:
            payload = {}
        supplied = str(payload.get("token") or (q.get("token") or [""])[0] or "")
        if not cfg.token or _token_equal(supplied, cfg.token):
            return self._send_auth_cookie("")
        return self._json(401, {"ok": False, "error": "访问令牌不正确",
                                "message": "访问令牌不正确"})

    def auth_logout(self, m, q):
        self._body()
        jar = SimpleCookie()
        for name in (access.SESSION_COOKIE, access.TOKEN_COOKIE):
            jar[name] = ""
            jar[name]["path"] = "/"
            jar[name]["max-age"] = 0
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        for morsel in jar.values():
            self.send_header("Set-Cookie", morsel.OutputString())
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _auth_page(self, status: int, nxt: str, error: str = "") -> None:
        """无令牌时的最小登录页：不引入任何前端文件，也不把令牌写进 JS。"""
        cfg = self.server.cfg
        self._csp = self.CSP_AUTH  # 这一页的内联脚本/样式单独放行
        if not self._wants_html():
            return self._json(status, {
                "error": {"code": "unauthorized", "message": error or "需要访问令牌"},
                "message": error or "需要访问令牌：在地址后加 ?token=… 或带 X-Lingua-Token",
                "login": "/auth?token=…",
            })
        target = quote(nxt, safe="/")
        notice = (f'<p class="err">{error}</p>' if error else
                  "<p>这是一台已开启公网访问模式的 EarLoop Hub。"
                  "请输入访问令牌，或直接打开 <code>/auth?token=…</code>。</p>")
        body = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EarLoop · 需要访问令牌</title>
<style>
 body{{margin:0;font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;
   background:#12100e;color:#efe7dc;display:flex;min-height:100vh;
   align-items:center;justify-content:center}}
 .card{{max-width:420px;padding:28px;border-radius:14px;background:#1d1a17;
   box-shadow:0 10px 40px #0008}}
 h1{{font-size:18px;margin:0 0 12px}} code{{background:#2b2621;padding:1px 5px;border-radius:4px}}
 input{{width:100%;padding:10px 12px;margin:10px 0;border-radius:8px;
   border:1px solid #3a342d;background:#141210;color:#efe7dc;box-sizing:border-box}}
 button{{width:100%;padding:10px;border:0;border-radius:8px;background:#d98b3a;
   color:#1a1309;font-weight:600;cursor:pointer}}
 .err{{color:#ef8f7a}} .hint{{color:#a89d8f;font-size:13px}}
</style></head><body><div class="card">
<h1>EarLoop 需要访问令牌</h1>
{notice}
<form id="f"><input id="t" type="password" autocomplete="current-password"
 placeholder="访问令牌" autofocus><button>进入</button></form>
<p class="hint">令牌在服务端 <code>data/access-token.txt</code>，
或用启动参数 <code>--token</code> 指定。登录状态会保存在 HttpOnly Cookie 中。</p>
<script>
document.getElementById('f').addEventListener('submit',function(e){{
  e.preventDefault();
  fetch('/auth/login',{{method:'POST',credentials:'same-origin',
    headers:{{'Content-Type':'application/json','Accept':'application/json'}},
    body:JSON.stringify({{token:document.getElementById('t').value}})
  }}).then(function(r){{
    if(r.ok){{location.href={nxt!r};}}else{{alert('令牌不正确');}}
  }}).catch(function(){{alert('登录失败，请重试');}});
}});
</script></div></body></html>"""
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    # ------------------------------------------------------------ 媒体
    def media_file(self, m, q):
        cfg = self.server.cfg
        sid = m.group("sid")
        rel = m.group("rel")
        expires = (q.get("exp") or [""])[0]
        sig = (q.get("sig") or [""])[0]
        reason = access.check_media(cfg.media_secret, sid, rel, expires, sig)
        if reason:
            return self._error(403, reason, "media_forbidden")
        # OSS 模式：校验签名后直接 302 到 OSS 预签名地址，字节不经 Hub 中转
        if getattr(cfg, "use_oss", False):
            try:
                key = pack.course_object_key(cfg, sid, rel)
                url = cfg.store.presigned_url(key, int(cfg.media_ttl or 3600))
            except Exception:
                url = None
            if url:
                self.send_response(302)
                self.send_header("Location", url)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        try:
            target = safe_join(store.series_dir(cfg, sid), rel)
        except PermissionError:
            return self._error(403, "路径越界", "forbidden")
        origin = (self.headers.get("Origin") or "").strip()
        allowed = origin if origin and self._origin_allowed(origin) else ""
        return send_file(self, target, cache=MEDIA_CACHE, cors_origin=allowed)

    # ------------------------------------------------------------ 状态
    def v1_access(self, m, q):
        cfg = self.server.cfg
        media_base = (cfg.media_public_base_url or cfg.public_base_url
                      or self._base()).rstrip("/")
        return self._json(200, {
            "ok": True,
            "profile": cfg.profile,
            "mode": "public" if cfg.public_mode else "lan",
            "label": cfg.mode_label(),
            "public": cfg.public_mode,
            "tokenRequired": cfg.token_required,
            "authenticated": self._authenticated(),
            "signedMedia": cfg.signed_media,
            "mediaTtl": int(cfg.media_ttl),
            "sessionTtl": int(cfg.session_ttl),
            "rateLimit": int(cfg.rate_limit or 0),
            "mediaBase": media_base,
            "studio": bool(cfg.features.get("studio")),
            "login": "/auth?token=…",
        })
