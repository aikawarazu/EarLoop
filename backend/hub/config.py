"""运行时配置：路径、端口、旧资源根、可选 Token。"""
from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import REPO, appconfig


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


@dataclass
class Config:
    data: Path
    host: str = "0.0.0.0"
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

    @property
    def profile(self) -> str:
        return str(self.app.get("profile") or "dev")

    @property
    def site(self) -> dict:
        return self.app.get("site") or {}

    @property
    def features(self) -> dict:
        return self.app.get("features") or {}

    @property
    def db_path(self) -> Path:
        # 目前留作后续 SQLite 索引；当前用内存 + 目录扫描
        return self.data / "index.sqlite"

    @classmethod
    def from_args(cls, argv: list[str] | None = None) -> "Config":
        ap = argparse.ArgumentParser(description="Lingua Hub 局域网资源中心")
        ap.add_argument("--data", default=str(REPO / "data"), help="数据目录")
        ap.add_argument("--host", default="0.0.0.0")
        ap.add_argument("--port", type=int, default=31366)
        ap.add_argument("--token", default=os.environ.get("LINGUA_TOKEN", ""))
        ap.add_argument("--web", default="", help="PWA 目录（默认 lingua-web）")
        ap.add_argument("--app", default="", help="APK 所在目录（默认自动探测）")
        ap.add_argument("--lrc-studio", default="", help="lrc-studio 目录")
        ap.add_argument("--root", action="append", default=[],
                        help="额外的旧资源根，可重复")
        ap.add_argument("--mdns-name", default="langsync")
        ap.add_argument("--no-mdns", action="store_true")
        ap.add_argument("--config", default="", help="产品配置文件（默认 lingua.config.json）")
        ap.add_argument("--profile", default="", help="部署 profile：dev / public")
        args = ap.parse_args(argv)

        app_conf = appconfig.load(args.config or None, args.profile or None)
        legacy = [Path(x) for x in args.root] or default_legacy_roots()
        app_dir = Path(args.app) if args.app else (find_apk().parent if find_apk() else None)
        return cls(
            data=Path(args.data),
            host=args.host,
            port=args.port,
            token=args.token,
            web=Path(args.web) if args.web else REPO / "lingua-web",
            lrc_studio=Path(args.lrc_studio) if args.lrc_studio else REPO / "lrc-studio",
            app_dir=app_dir,
            legacy_roots=legacy,
            mdns_name=args.mdns_name,
            no_mdns=args.no_mdns,
            app=app_conf,
        )
