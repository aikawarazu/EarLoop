"""产品配置：部署 profile、资源/个人数据地址、功能开关。

本模块只描述"产品怎么部署"，不描述任何具体内容：
  - resourceBase：公开资源站（媒体、字幕、教材），任意网络可达
  - personalBase：个人数据权威（NAS 上的 Lingua Hub），局域网可达
  - publicBaseUrl / mediaPublicBaseUrl：反代/ CDN 后的对外绝对地址
  - trustProxy：是否信任 X-Forwarded-Proto/Host/For（仅反代后面开启）
  - access：媒体签名有效期、登录 Cookie 有效期、限流参数
  - features：界面开关，开发/自用态默认全开，生产态可关管理台

配置来源优先级：函数参数 > 环境变量 > lingua.config.json > 内置默认值。
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

from . import REPO

CONFIG_PATH = REPO / "lingua.config.json"
PROFILES = ("dev", "public")

DEFAULTS: dict = {
    "schemaVersion": 1,
    "profile": "dev",
    "site": {
        "name": "Lingua",
        "resourceBase": "http://langsync.local:31366",
        "personalBase": "http://langsync.local:31366",
    },
    # 公网访问模式：反代后的对外地址 / 媒体（CDN）地址；留空则取自请求 Host。
    "publicBaseUrl": "",
    "mediaPublicBaseUrl": "",
    # 只有部署在反代后面才可信；局域网直连时必须为 false。
    "trustProxy": False,
    "access": {
        "mediaTtl": 3600,          # 媒体签名有效期（秒）
        "sessionTtl": 604800,      # 登录 Cookie 有效期（秒）
        "rateLimit": 0,            # 每 IP+令牌每分钟请求数，0 关闭
        "rateBurst": 0,            # 令牌桶容量，0 表示等于 rateLimit
    },
    "features": {
        "admin": True,
        "studio": True,
        "plan": True,
        "playlist": True,
    },
    "profiles": {},
}


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = deepcopy(value)
    return out


def load(path: str | Path | None = None, profile: str | None = None) -> dict:
    """读取并解析出生效配置；文件不存在时返回内置默认值。"""
    target = Path(path or os.environ.get("LINGUA_CONFIG") or CONFIG_PATH)
    raw: dict = {}
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8-sig")) or {}
        except (OSError, ValueError):
            raw = {}
    name = str(profile or os.environ.get("LINGUA_PROFILE") or raw.get("profile") or "dev")
    conf = _merge(DEFAULTS, {k: v for k, v in raw.items() if k != "profiles"})
    conf = _merge(conf, (raw.get("profiles") or {}).get(name) or {})
    conf["profile"] = name
    return conf


def validate(conf: dict) -> list[str]:
    """返回人类可读的错误列表；空列表表示配置可用。"""
    errors: list[str] = []
    if conf.get("profile") not in PROFILES:
        errors.append(f"profile 必须是 {', '.join(PROFILES)} 之一")
    site = conf.get("site") or {}
    for key in ("resourceBase", "personalBase"):
        value = str(site.get(key) or "").strip()
        if not value:
            errors.append(f"site.{key} 不能为空")
        elif not value.startswith(("http://", "https://")):
            errors.append(f"site.{key} 必须是 http:// 或 https:// 地址")
        elif ":8080" in value:
            errors.append(f"site.{key} 不能使用 8080，本项目端口固定为 31366")
    for key in ("publicBaseUrl", "mediaPublicBaseUrl"):
        value = str(conf.get(key) or "").strip()
        if not value:
            continue
        if not value.startswith(("http://", "https://")):
            errors.append(f"{key} 必须是 http:// 或 https:// 地址")
        elif ":8080" in value:
            errors.append(f"{key} 不能使用 8080，本项目端口固定为 31366")
    if not isinstance(conf.get("trustProxy", False), bool):
        errors.append("trustProxy 必须是布尔值")
    access = conf.get("access") or {}
    if not isinstance(access, dict):
        errors.append("access 必须是对象")
    else:
        for key, low in (("mediaTtl", 1), ("sessionTtl", 1),
                         ("rateLimit", 0), ("rateBurst", 0)):
            if key not in access:
                continue
            value = access.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < low:
                errors.append(f"access.{key} 必须是大于等于 {low} 的整数")
    features = conf.get("features") or {}
    for key in ("admin", "studio", "plan", "playlist"):
        if not isinstance(features.get(key), bool):
            errors.append(f"features.{key} 必须是布尔值")
    return errors


def write_default(path: str | Path | None = None, force: bool = False) -> Path:
    """写一份默认配置；默认不覆盖已有文件。"""
    target = Path(path or CONFIG_PATH)
    if target.exists() and not force:
        raise FileExistsError(str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(DEFAULTS, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target
