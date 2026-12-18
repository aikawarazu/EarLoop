"""页面与静态资源：/admin /studio /web /library /app /legacy /index.json。

只做「URL → 磁盘文件」的映射，不涉及业务逻辑。
"""
from __future__ import annotations

from pathlib import Path

from . import pack, store
from .transport import safe_join, send_file


class SiteRoutes:
    def page_root(self, m, q):
        # 管理台被 profile 关掉时（如 public），根地址仍然要能进学习页
        admin_on = bool(self.server.cfg.features.get("admin", True))
        self.send_response(302)
        self.send_header("Location", "/admin/" if admin_on else "/web/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def page_favicon(self, m, q):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def page_redirect(self, m, q):
        self.send_response(301)
        self.send_header("Location", "/" + m.group("site") + "/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def site_admin_index(self, m, q):
        return self._static(self.server.cfg.admin / "index.html")

    def site_admin_file(self, m, q):
        return self._static(safe_join(self.server.cfg.admin, m.group("rel")))

    def studio_index(self, m, q):
        return self._static(safe_join(self.server.cfg.lrc_studio / "web", "index.html"))

    def studio_file(self, m, q):
        return self._static(safe_join(self.server.cfg.lrc_studio / "web", m.group("rel")))

    def web_index(self, m, q):
        return self._static(self.server.cfg.web / "index.html")

    def web_file(self, m, q):
        return self._static(safe_join(self.server.cfg.web, m.group("rel")))

    def app_file(self, m, q):
        cfg = self.server.cfg
        if not cfg.app_dir:
            raise FileNotFoundError("没有配置 APK 目录")
        return send_file(self, safe_join(cfg.app_dir, m.group("rel")),
                         cache="public, max-age=3600")

    def library_file(self, m, q):
        cfg = self.server.cfg
        sid = m.group("sid")
        rel = m.group("rel") or ""
        # OSS 模式：旧缓存/相对路径请求直接跳转到 OSS 预签名直链，不在 Hub 中转字节
        if getattr(cfg, "use_oss", False) and rel:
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
        target = safe_join(store.series_dir(cfg, sid), rel)
        cache = ("public, max-age=31536000, immutable"
                 if rel.startswith(("media/", "content/", "subtitles/"))
                 else "no-store")
        return send_file(self, target, cache=cache)

    def legacy_file(self, m, q):
        cfg = self.server.cfg
        try:
            root = cfg.legacy_roots[int(m.group("idx"))]
        except (ValueError, IndexError) as exc:
            raise FileNotFoundError("旧资源根不存在") from exc
        return send_file(self, safe_join(root, m.group("rel")),
                         cache="public, max-age=3600")

    def pack_index(self, m, q):
        return self._json(200, pack.index_json(self.server.cfg, self._base()))

    def _static(self, path: Path, cache: str = "no-store"):
        if not path.is_file():
            raise FileNotFoundError(str(path))
        if path.suffix.lower() == ".html":
            self._csp = self.CSP_PAGE
        return send_file(self, path, cache=cache)
