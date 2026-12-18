"""运行时配置：路径、监听地址、访问模式、资源根与令牌。

访问模式由三件事共同决定（见 docs/deployment/public-access.md）：
  - `profile = public` 或显式 `--public`：公网模式；
  - 公网模式必须有全局访问令牌：`--token` / `LINGUA_ACCESS_TOKEN` /
    `data/access-token.txt`（首次启动自动生成，权限 0600）；
  - `--bind` 默认 127.0.0.1：正式暴露交给 Cloudflare 隧道 / Caddy 等反代，
    Hub 自身不直接对外监听。
"""
from __future__ import annotations

import argparse
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from . import REPO, access, appconfig, storage

DEFAULT_HOST = "127.0.0.1"
DEFAULT_MEDIA_TTL = 3600
DEFAULT_SESSION_TTL = 7 * 24 * 3600
PUBLIC_RATE_LIMIT = 600
PUBLIC_RATE_BURST = 120
TOKEN_FILE_NAME = "access-token.txt"


def _apk_dirs() -> list[Path]:
    out = []
    for base in (REPO / "lingua-android", REPO / "英语学习App项目-交接包" / "07-交付"):
        if base.is_dir():
            out.append(base)
    return out


def find_apk() -> Path | None:
    best = None
    for base in _apk_dirs():
        for p in base.rglob("*.apk"):
            if p.is_file() and "debug" not in p.name.lower():
                if best is None or p.stat().st_mtime > best.stat().st_mtime:
                    best = p
    return best


def default_legacy_roots() -> list[Path]:
    cands = [
        REPO / "英语学习App项目-交接包" / "07-交付" / "课程库",
        REPO / "lingua-sync" / "library",
        REPO / "lrc-studio" / "output",
    ]
    return [p for p in cands if p.is_dir()]


def _clean_url(value) -> str:
    return str(value or "").strip().rstrip("/")


@dataclass
class Config:
    data: Path
    host: str = DEFAULT_HOST
    port: int = 31366
    token: str = ""
    web: Path = REPO / "lingua-web"
    admin: Path = REPO / "backend" / "hub" / "admin"
    lrc_studio: Path = REPO / "lrc-studio"
    app_dir: Path | None = None
    legacy_roots: list[Path] = field(default_factory=list)
    mdns_name: str = "langsync"
    no_mdns: bool = False
    app: dict = field(default_factory=appconfig.load)
    # ---- 公网访问模式 ----
    token_file: Path | None = None
    public_base_url: str = ""
    media_public_base_url: str = ""
    trust_proxy: bool | None = None
    force_public: bool = False
    enable_studio: bool = False
    rate_limit: int | None = None
    rate_burst: int | None = None
    media_ttl: int | None = None
    session_ttl: int | None = None
    token_generated: bool = False
    token_source: str = ""
    _storage: storage.StorageBackend | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.data = Path(self.data).resolve()
        self.courses = self.data / "courses"
        self.inbox = self.data / "inbox"
        self.cache = self.data / "cache"
        self.trash = self.data / "trash"
        self.logs = self.data / "logs"
        self.work = self.data / "work"
        for d in (self.courses, self.inbox, self.cache, self.trash,
                  self.logs, self.work):
            d.mkdir(parents=True, exist_ok=True)
        self.legacy_roots = [Path(p).resolve() for p in self.legacy_roots if Path(p).is_dir()]
        if self.app_dir is not None:
            self.app_dir = Path(self.app_dir)
        self._resolve_access()

    # ------------------------------------------------------------ 访问模式
    def _resolve_access(self) -> None:
        conf = self.app or {}
        access_conf = conf.get("access") or {}
        self.public_base_url = _clean_url(self.public_base_url or
                                          conf.get("publicBaseUrl") or "")
        self.media_public_base_url = _clean_url(self.media_public_base_url or
                                                conf.get("mediaPublicBaseUrl") or "")
        if self.trust_proxy is None:
            self.trust_proxy = bool(conf.get("trustProxy"))
        if self.media_ttl is None:
            self.media_ttl = int(access_conf.get("mediaTtl") or DEFAULT_MEDIA_TTL)
        if self.session_ttl is None:
            self.session_ttl = int(access_conf.get("sessionTtl") or DEFAULT_SESSION_TTL)
        if self.rate_limit is None:
            self.rate_limit = int(access_conf.get("rateLimit") or 0)
        if self.rate_burst is None:
            self.rate_burst = int(access_conf.get("rateBurst") or 0)
        if self.public_mode and not self.rate_limit:
            self.rate_limit = PUBLIC_RATE_LIMIT
            self.rate_burst = self.rate_burst or PUBLIC_RATE_BURST
        self.token = str(self.token or "").strip()
        if self.token:
            self.token_source = "启动参数 --token"
        if not self.token:
            self.token = str(os.environ.get("LINGUA_ACCESS_TOKEN") or "").strip()
            if self.token:
                self.token_source = "环境变量 LINGUA_ACCESS_TOKEN"
        if not self.token and self.public_mode:
            self.token = self._load_or_create_token()
            self.token_source = f"令牌文件 {self.token_path()}"

    def token_path(self) -> Path:
        return Path(self.token_file) if self.token_file else self.data / TOKEN_FILE_NAME

    def _load_or_create_token(self) -> str:
        """公网模式绝不允许空令牌：优先复用已有文件，否则生成并落盘 0600。"""
        path = self.token_path()
        try:
            if path.is_file():
                saved = path.read_text(encoding="utf-8").strip()
                if saved:
                    return saved
        except OSError:
            pass
        token = secrets.token_urlsafe(32)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(token + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
            self.token_generated = True
        except OSError:
            # 目录只读时仍然带着临时令牌启动，但控制台会打印出来供手工固���
            self.token_generated = True
        return token

    @property
    def profile(self) -> str:
        return str(self.app.get("profile") or "dev")

    @property
    def site(self) -> dict:
        return self.app.get("site") or {}

    @property
    def public_mode(self) -> bool:
        return bool(self.force_public or self.profile == "public")

    @property
    def features(self) -> dict:
        """生效的功能开关：公网模式默认关闭 Studio，需 --enable-studio 或 public profile 显式开启。"""
        feats = dict(self.app.get("features") or {})
        if self.public_mode:
            # 只有 public profile 里显式写了 studio=true 才算「配置开启」；
            # --public 覆盖 dev 配置时不应把 dev 的默认全开带进公网。
            explicit = self.profile == "public" and bool(feats.get("studio"))
            feats["studio"] = bool(self.enable_studio or explicit)
        return feats

    @property
    def token_required(self) -> bool:
        return bool(self.token)

    @property
    def signed_media(self) -> bool:
        return self.public_mode

    @property
    def media_secret(self) -> bytes:
        return access.derive(self.token, access.MEDIA_LABEL)

    @property
    def session_secret(self) -> bytes:
        return access.derive(self.token, access.SESSION_LABEL)

    def external_base(self) -> str:
        """对外绝对地址：显式配置优先，否则回落到请求的 Host。"""
        if self.public_base_url:
            return self.public_base_url
        return ""

    def mode_label(self) -> str:
        if self.public_mode:
            return "公网（令牌 + 签名 Cookie + 签名媒体）"
        if self.token:
            return "局域网（令牌保护）"
        return "局域网（同网段无账号）"

    def is_loopback_bind(self) -> bool:
        return str(self.host or "").strip() in ("127.0.0.1", "localhost", "::1")

    def validate_access(self) -> list[str]:
        """启动前自检；返回错误列表，空表示可用。"""
        errors: list[str] = []
        for label, value in (("publicBaseUrl", self.public_base_url),
                             ("mediaPublicBaseUrl", self.media_public_base_url)):
            if not value:
                continue
            if not value.startswith(("http://", "https://")):
                errors.append(f"{label} 必须是 http:// 或 https:// 地址")
            elif ":8080" in value:
                errors.append(f"{label} 不能使用 8080，本项目端口固定为 31366")
        if self.public_mode and not self.token:
            errors.append("公网模式必须有全局访问令牌（--token 或 LINGUA_ACCESS_TOKEN）")
        if self.public_mode and str(self.port) == "8080":
            errors.append("端口固定为 31366，不能使用 8080")
        if int(self.rate_limit or 0) < 0:
            errors.append("rateLimit 不能为负数")
        if int(self.media_ttl or 0) <= 0:
            errors.append("mediaTtl 必须大于 0")
        if int(self.session_ttl or 0) <= 0:
            errors.append("sessionTtl 必须大于 0")
        return errors

    def warnings(self) -> list[str]:
        """不阻止启动、但需要在控制台明确提示的风险。"""
        out: list[str] = []
        if self.public_mode and not self.is_loopback_bind():
            out.append(f"公网模式下监听 {self.host}：请确认防火墙只放行反代，"
                       "或改用 --bind 127.0.0.1 由反代终止 TLS")
        if self.public_mode and not self.public_base_url:
            out.append("未配置 publicBaseUrl：对外地址将取自 Host 头，"
                       "请确认反代转发 Host 或设置了 publicBaseUrl")
        if self.public_mode and self.public_base_url.startswith("http://"):
            out.append("publicBaseUrl 仍是 http://：正式环境应为 https://")
        if self.public_mode and self.features.get("admin"):
            out.append("公网模式下管理台仍开启：建议在 Access/反代后面再加一层认证，"
                       "或把 features.admin 设为 false")
        if self.public_mode and self.features.get("studio"):
            out.append("公网模式下字幕工作台已开启：它没有独立的账号体系，"
                       "请确认外层（Cloudflare Access / basicauth）确实生效")
        if self.public_mode and len(self.token) < 16:
            out.append(f"访问令牌只有 {len(self.token)} 个字符：公网模式建议 ≥ 32 位随机值"
                       "（删掉 data/access-token.txt 重启可自动生成）")
        if self.public_mode and self.token and self.token_source.startswith("启动参数"):
            out.append("令牌来自 --token：它会出现在进程列表与 shell 历史里，"
                       "建议改用 data/access-token.txt 或 LINGUA_ACCESS_TOKEN")
        return out

    @property
    def db_path(self) -> Path:
        # 目前留作后续 SQLite 索引；当前用内存 + 目录扫描
        return self.data / "index.sqlite"

    # ------------------------------------------------------------ 存储抽象
    @property
    def store(self) -> storage.StorageBackend:
        """课程资源存储后端：配置了 OSS 就走 OSS，否则退回本地磁盘。

        延迟构造并缓存，避免每次请求都读环境变量/建目录。
        """
        if self._storage is None:
            self._storage = storage.get_storage(self)
            self._storage.ensure_bucket()
        return self._storage

    @property
    def oss_settings(self) -> storage.OSSSettings:
        return storage.OSSSettings.from_conf(self.app or {}, self.data)

    @property
    def use_oss(self) -> bool:
        return bool(getattr(self.store, "remote", False))

    @property
    def oss_conf(self) -> dict:
        return (self.app or {}).get("oss") or {}

    @property
    def oss_legacy_mirror(self) -> bool:
        """旧的 flat 数据镜像同步开关（默认关；新架构以 release 发布为准）。"""
        return bool(self.oss_conf.get("legacyMirror", False))

    @classmethod
    def from_args(cls, argv: list[str] | None = None) -> "Config":
        ap = argparse.ArgumentParser(description="EarLoop Hub 资源中心")
        ap.add_argument("--data", default=str(REPO / "data"), help="数据目录")
        ap.add_argument("--bind", "--host", dest="host", default=DEFAULT_HOST,
                        help="监听地址（默认 127.0.0.1；局域网直连用 0.0.0.0）")
        ap.add_argument("--port", type=int, default=31366)
        ap.add_argument("--token", default=os.environ.get("LINGUA_TOKEN", ""),
                        help="全局访问令牌（也可用 LINGUA_ACCESS_TOKEN）")
        ap.add_argument("--token-file", default="",
                        help=f"令牌文件（默认 <data>/{TOKEN_FILE_NAME}）")
        ap.add_argument("--web", default="", help="PWA 目录（默认 lingua-web）")
        ap.add_argument("--app", default="", help="APK 所在目录（默认自动探测）")
        ap.add_argument("--lrc-studio", default="", help="lrc-studio 目录")
        ap.add_argument("--root", action="append", default=[],
                        help="额外的旧资源根，可重复")
        ap.add_argument("--mdns-name", default="langsync")
        ap.add_argument("--no-mdns", action="store_true")
        ap.add_argument("--config", default="", help="产品配置文件（默认 lingua.config.json）")
        ap.add_argument("--profile", default="", help="部署 profile：dev / public")
        ap.add_argument("--public", action="store_true", dest="force_public",
                        help="强制公网访问模式（等价 profile=public）")
        ap.add_argument("--public-base-url", default="",
                        help="反代后的对外地址，如 https://learn.example.com")
        ap.add_argument("--media-public-base-url", default="",
                        help="媒体/CDN 地址；留空则与 publicBaseUrl 相同")
        ap.add_argument("--trust-proxy", action="store_true", default=None,
                        help="信任 X-Forwarded-Proto/Host/For（仅反代后面开启）")
        ap.add_argument("--enable-studio", action="store_true",
                        help="公网模式下也开放字幕工作台（默认关闭）")
        ap.add_argument("--rate-limit", type=int, default=None,
                        help="每 IP+令牌每分钟请求数，0 关闭")
        ap.add_argument("--rate-burst", type=int, default=None, help="限流桶容量")
        ap.add_argument("--media-ttl", type=int, default=None,
                        help="媒体签名有效期（秒），默认 3600")
        ap.add_argument("--session-ttl", type=int, default=None,
                        help="登录 Cookie 有效期（秒），默认 7 天")
        args = ap.parse_args(argv)

        app_conf = appconfig.load(args.config or None, args.profile or None)
        legacy = [Path(x) for x in args.root] or default_legacy_roots()
        app_dir = Path(args.app) if args.app else (find_apk().parent if find_apk() else None)
        return cls(
            data=Path(args.data),
            host=args.host,
            port=args.port,
            token=args.token,
            token_file=Path(args.token_file) if args.token_file else None,
            web=Path(args.web) if args.web else REPO / "lingua-web",
            lrc_studio=Path(args.lrc_studio) if args.lrc_studio else REPO / "lrc-studio",
            app_dir=app_dir,
            legacy_roots=legacy,
            mdns_name=args.mdns_name,
            no_mdns=args.no_mdns,
            app=app_conf,
            public_base_url=args.public_base_url,
            media_public_base_url=args.media_public_base_url,
            trust_proxy=args.trust_proxy,
            force_public=args.force_public,
            enable_studio=args.enable_studio,
            rate_limit=args.rate_limit,
            rate_burst=args.rate_burst,
            media_ttl=args.media_ttl,
            session_ttl=args.session_ttl,
        )
