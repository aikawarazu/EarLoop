"""Release 发布与 OSS 生命周期管理（生产端与消费端解耦）。

设计要点（2026-12-17 定稿）：
  - 每次发布写一个不可变 release 目录：
      courses/<sid>/releases/<releaseId>/entry.json     入口 JSON（最后写，原子切换）
      courses/<sid>/releases/<releaseId>/units/<uid>.json
      courses/<sid>/releases/<releaseId>/release.json    清单（GC/校验）
    courses/<sid>/assets/<sha><ext>     内容寻址共享资源（音频/字幕/原文/封面）
    courses/<sid>/sources/<sha><ext>    当前原始源音频（只给重处理用，匿名不可读）
  - entry.json / units/*.json 里的资源引用使用 OSS 公开直链（发布产物只读公开），
    前端拿 catalog 指针后直接取 OSS，不经过 Hub。
  - 进度一致性：unit 的 id（逻辑身份）永不变；entry 带 rev（内容指纹）和
    unitAliases；rewrite 前的 unit_rev 写进 unit JSON，供前端缓存失效，不随
    releaseId/资源 URL 变化。
  - 默认 releaseRetention=1（只留 latest），GC 标记-清除：保留当前 release 清单
    引用的 assets + sources，其余超宽限期硬删（含所有版本）；旧 release 目录删除。
  - 只有发布产物会上传；上传原始、去广告、转码临时文件等中间产物绝不进 release。
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import time
from pathlib import Path
from typing import Iterable

from . import catalog, seekfix, storage, store
from lrcstudio.engine.pack import content_counts


class PublishError(RuntimeError):
    """发布失败：资源缺失、音频未转精确副本等。"""


# ---------------------------------------------------------------- 配置辅助

def _oss_conf(cfg) -> dict:
    raw = (getattr(cfg, "app", None) or {}).get("oss") or {}
    return raw if isinstance(raw, dict) else {}


def _retention(cfg) -> int:
    try:
        value = int(_oss_conf(cfg).get("releaseRetention", 1))
    except (TypeError, ValueError):
        value = 1
    return max(1, value)


def _keep_sources(cfg) -> bool:
    return bool(_oss_conf(cfg).get("keepSources", True))


def _grace_seconds(cfg, override=None) -> int:
    if override is not None:
        return max(0, int(override))
    try:
        return max(0, int(_oss_conf(cfg).get("gcGraceSeconds", 86400)))
    except (TypeError, ValueError):
        return 86400


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _content_type_for(path: Path | str) -> str:
    ext = Path(str(path)).suffix.lower()
    return {
        ".json": "application/json; charset=utf-8",
        ".lrc": "text/plain; charset=utf-8",
        ".txt": "text/plain; charset=utf-8",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".mp4": "video/mp4",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(ext, "application/octet-stream")


def _local_file(sd: Path, rel: str) -> Path | None:
    return store._package_file(sd, rel)


def _is_external(value) -> bool:
    return store.is_http_url(value) or str(value or "").startswith("idb:")


# ---------------------------------------------------------------- 资源收集

class _AssetRegistry:
    """收集一次发布用到的 assets / sources，去重并生成 OSS URL。"""

    def __init__(self, cfg, sid: str):
        self.cfg = cfg
        self.sid = sid
        self.assets: dict[str, dict] = {}   # key -> {path, size, sha, contentType}
        self.sources: dict[str, dict] = {}
        self.asset_shas: dict[tuple[str, str], str] = {}
        self._url_cache: dict[str, str] = {}

    def public(self, key: str) -> str:
        if key in self._url_cache:
            return self._url_cache[key]
        url = self.cfg.store.public_url(key)
        if not url:
            raise PublishError("当前存储后端不支持公开直链（需要 OSS 且开启 releasePublicRead）")
        self._url_cache[key] = url
        return url

    def add_asset(self, rel: str, sd: Path, *, required: bool = True) -> str:
        """把课程内相对路径登记为 content-addressed asset，返回其公开 URL。

        外链 / idb: / 空串原样返回；本地文件缺失按 required 决定报错还是返回空串。
        """
        if not rel or _is_external(rel):
            return rel
        path = _local_file(sd, rel)
        if path is None:
            if required:
                raise PublishError(f"发布缺少资源文件：{self.sid}/{rel}")
            return ""
        sha = _sha256_file(path)
        ext = path.suffix.lower() or ".bin"
        key = f"courses/{self.sid}/assets/{sha}{ext}"
        if key not in self.assets:
            rel_norm = str(rel).replace("\\", "/").lstrip("/")
            self.assets[key] = {
                "path": path, "size": path.stat().st_size,
                "sha": sha, "contentType": _content_type_for(path),
                "legacyKey": f"courses/{self.sid}/{rel_norm}",
            }
        self.asset_shas[(sha, ext)] = key
        return self.public(key)

    def add_source(self, rel: str, sd: Path) -> str:
        """登记原始源文件（如上传的原始 mp3）；与成品同内容时复用以避免重复存。"""
        if not rel or _is_external(rel):
            return ""
        path = _local_file(sd, rel)
        if path is None:
            return ""
        sha = _sha256_file(path)
        ext = path.suffix.lower() or ".bin"
        existing = self.asset_shas.get((sha, ext))
        if existing:
            return existing
        key = f"courses/{self.sid}/sources/{sha}{ext}"
        if key not in self.sources:
            rel_norm = str(rel).replace("\\", "/").lstrip("/")
            self.sources[key] = {
                "path": path, "size": path.stat().st_size,
                "sha": sha, "contentType": _content_type_for(path),
                "legacyKey": f"courses/{self.sid}/{rel_norm}",
            }
        return key


# ---------------------------------------------------------------- 构建 release

def _rewrite_subtitle_pack(reg: _AssetRegistry, sd: Path, pack: dict) -> None:
    for field in ("file", "lrc", "speakerFile"):
        value = pack.get(field)
        if value:
            url = reg.add_asset(value, sd, required=(field != "speakerFile"))
            if url or field == "speakerFile":
                pack[field] = url
            else:
                pack.pop(field, None)


def _rewrite_unit(reg: _AssetRegistry, cfg, sid: str, sd: Path, unit: dict) -> dict:
    """把 unit 里的相对资源路径改成 OSS 公开直链（只改内存拷贝）。"""
    raw = copy.deepcopy(unit)

    # 音频必须是精确副本（MP3 不得交付）：缺副本时同步尝试生成，失败报错。
    for track in raw.get("audio") or []:
        if (track.get("kind") or "audio") != "audio":
            continue
        url = str(track.get("url") or "")
        if not url or _is_external(url):
            continue
        src = _local_file(sd, url)
        if src is None:
            raise PublishError(f"发布缺少音频文件：{sid}/{url}")
        if url.lower().endswith(".mp3"):
            dst = seekfix.exact_path(src)
            if seekfix.ready(src) is None:
                built = seekfix.build(src)
                if built is None:
                    raise PublishError(
                        f"音频缺少精确副本（.exact.m4a）且转码失败：{sid}/{url}；"
                        "先运行 python backend/check_audio.py --fix")
    seekfix.apply(raw, sd, queue_missing=False)
    for track in raw.get("audio") or []:
        url = str(track.get("url") or "")
        if url.lower().endswith(".mp3") and not _is_external(url):
            raise PublishError(f"音频仍未生成 .exact.m4a：{sid}/{url}")

    # 封面
    if raw.get("poster"):
        raw["poster"] = reg.add_asset(raw["poster"], sd, required=False)

    # 音轨与字幕
    for track in raw.get("audio") or []:
        if track.get("url"):
            track["url"] = reg.add_asset(track["url"], sd, required=True)
        for field in ("lrc", "poster"):
            if track.get(field):
                track[field] = reg.add_asset(track[field], sd, required=False)
        for pack in track.get("subtitles") or []:
            _rewrite_subtitle_pack(reg, sd, pack)
    for pack in raw.get("subtitles") or []:
        _rewrite_subtitle_pack(reg, sd, pack)

    # 视频（本地相对路径才处理）
    video = raw.get("video")
    if isinstance(video, dict):
        if video.get("url") and not _is_external(video["url"]):
            video["url"] = reg.add_asset(video["url"], sd, required=False)
        if video.get("poster"):
            video["poster"] = reg.add_asset(video["poster"], sd, required=False)
        raw["video"] = video

    # 原文 content JSON：内容随 json 一起发到 assets，前端按 contentRef 直取
    ref = raw.get("contentRef") or ""
    content = None
    if ref and not _is_external(ref):
        path = _local_file(sd, ref)
        if path is None:
            raise PublishError(f"发布缺少原文内容文件：{sid}/{ref}")
        try:
            content = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise PublishError(f"原文内容 JSON 损坏：{sid}/{ref}") from exc
        if isinstance(content, dict):
            try:
                raw["counts"] = content_counts(content)
            except Exception:
                pass
        raw["contentRef"] = reg.add_asset(ref, sd, required=True)
    elif ref and _is_external(ref):
        raw["contentRef"] = ref
    else:
        raw["contentRef"] = ""

    # rev 用改写前的原始数据算（把 content 带进去），不随后续 URL 变化
    try:
        raw["rev"] = store.unit_rev(unit, content if isinstance(content, dict) else None)
        raw["revision"] = raw["rev"]
    except Exception:
        pass
    return raw


def _fingerprint(series_meta: dict, units: list[dict], aliases: dict) -> str:
    blob = json.dumps({
        "series": series_meta,
        "units": units,
        "unitAliases": aliases,
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _release_id(fingerprint: str) -> str:
    return time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + fingerprint[:8]


# ---------------------------------------------------------------- 发布入口

class _Result(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def build_release_data(cfg, sid: str, *, unit_aliases: dict | None = None,
                       keep_sources: bool | None = None) -> _Result:
    """在内存中收集一次发布所需的 entry / units / assets / sources（不写 OSS）。"""
    if not getattr(cfg, "use_oss", False):
        raise PublishError("未配置 OSS：release 发布需要可直连的 OSS 存储")
    settings = getattr(cfg.store, "s", None)
    if settings is not None and hasattr(settings, "public_read") and not settings.public_read:
        raise PublishError(
            "当前 OSS 配置关闭了公开只读（releasePublicRead=false），"
            "无法发布前端直连的 release；请开启 releasePublicRead 或改用旧接口模式")
    series = store.load_series(cfg, sid)
    sd = store.series_dir(cfg, sid)
    reg = _AssetRegistry(cfg, sid)
    keep_src = _keep_sources(cfg) if keep_sources is None else bool(keep_sources)

    aliases = {}
    if isinstance(unit_aliases, dict):
        aliases.update({str(k): str(v) for k, v in unit_aliases.items() if k and v})
    series_aliases = series.get("unitAliases")
    if isinstance(series_aliases, dict):
        for k, v in series_aliases.items():
            aliases.setdefault(str(k), str(v))

    # 第一遍：处理 units（登记 assets），同时记下原始源音频，等 asset 全部登记后再做
    # source 去重（与成品同内容的源直接复用 asset key，避免重复存）。
    processed_units: list[dict] = []
    summary_units: list[dict] = []
    source_rels: list[str] = []
    for summary in series.get("units") or []:
        uid = summary.get("id")
        if not uid:
            continue
        unit = store.load_unit(cfg, sid, uid)
        if keep_src:
            for track in unit.get("audio") or []:
                if (track.get("kind") or "audio") != "audio":
                    continue
                url = str(track.get("url") or "")
                if url and not _is_external(url):
                    source_rels.append(url)
        processed = _rewrite_unit(reg, cfg, sid, sd, unit)
        processed_units.append(processed)
    for rel in source_rels:
        reg.add_source(rel, sd)

    # 释放 asset URL 需要 releaseId 才能生成 unit 入口 URL；先算 content 指纹
    series_meta = {
        "id": sid,
        "title": series.get("title") or sid,
        "subtitle": series.get("subtitle") or "",
        "lang": series.get("lang") or {"from": "en", "to": "zh"},
        "level": series.get("level") or "",
        "tags": series.get("tags") or [],
        "source": series.get("source") or {"text": "Lingua Hub"},
        "groups": series.get("groups") or [],
        "version": str(series.get("version") or "1.0.0"),
    }
    cover = series.get("cover") or ""
    if cover and not _is_external(cover):
        cover = reg.add_asset(cover, sd, required=False)
    series_meta["cover"] = cover

    fp = _fingerprint(series_meta, processed_units, aliases)
    rid = _release_id(fp)

    for processed in processed_units:
        uid = processed.get("id") or ""
        unit_key = f"courses/{sid}/releases/{rid}/units/{uid}.json"
        processed["entry"] = reg.public(unit_key)
        summary = {
            "id": uid,
            "index": processed.get("index"),
            "title": processed.get("title") or uid,
            "lessonLabel": processed.get("lessonLabel") or "",
            "mediaKind": processed.get("mediaKind") or "audio",
            "duration": round(float(processed.get("duration") or 0), 3),
            "poster": processed.get("poster") or "",
            "sentenceCount": int(processed.get("sentenceCount") or 0),
            "rev": processed.get("rev") or "",
            "lazy": True,
            "entry": processed["entry"],
        }
        summary_units.append((uid, summary, processed))

    unit_ids = [uid for uid, _, _ in summary_units]
    kinds = {u.get("mediaKind") for _, _, u in summary_units}
    media_kind = ("mixed" if "mixed" in kinds or {"audio", "video"} <= kinds
                  else "video" if "video" in kinds else "audio")

    entry_key = f"courses/{sid}/releases/{rid}/entry.json"
    entry = {
        "schemaVersion": 3,
        "specVersion": "1.0",
        "kind": "single" if len(summary_units) == 1 else "series",
        "id": sid,
        "seriesId": sid,
        "seriesTitle": series_meta["title"],
        "title": series_meta["title"],
        "subtitle": series_meta["subtitle"],
        "version": series_meta["version"],
        "lang": series_meta["lang"],
        "level": series_meta["level"],
        "tags": series_meta["tags"],
        "source": series_meta["source"],
        "groups": series_meta["groups"] or [{"id": "all", "title": "全部",
                                             "range": [1, len(summary_units)]}],
        "cover": series_meta["cover"],
        "mediaKind": media_kind,
        "delivery": "local",
        "releaseId": rid,
        "rev": fp,
        "unitAliases": aliases,
        "units": [s for _, s, _ in summary_units],
        "generatedAt": _dt.date.today().isoformat(),
        "entryUrl": reg.public(entry_key),
    }

    assets = [
        {"key": key, **{k: v for k, v in meta.items() if k != "path"}, "path": meta["path"]}
        for key, meta in sorted(reg.assets.items())
    ]
    sources = [
        {"key": key, **{k: v for k, v in meta.items() if k != "path"}, "path": meta["path"]}
        for key, meta in sorted(reg.sources.items())
    ]
    manifest = {
        "schemaVersion": 1,
        "seriesId": sid,
        "releaseId": rid,
        "fingerprint": fp,
        "createdAt": _now_iso(),
        "entryKey": entry_key,
        "unitIds": unit_ids,
        "unitAliases": aliases,
        "assetKeys": [a["key"] for a in assets],
        "sourceKeys": [s["key"] for s in sources],
        "assets": [{k: a[k] for k in ("key", "sha", "size", "contentType")} for a in assets],
        "sources": [{k: s[k] for k in ("key", "sha", "size", "contentType")} for s in sources],
    }
    return _Result({
        "seriesId": sid, "releaseId": rid, "fingerprint": fp,
        "entryKey": entry_key, "entryUrl": entry["entryUrl"],
        "entry": entry, "units": summary_units, "assets": assets,
        "sources": sources, "manifest": manifest,
        "keepSources": keep_src,
    })


def _entry_stats(data: dict) -> dict:
    """catalog 列表页展示用的统计：有字幕的期数、发布产物总字节。"""
    units = data.get("units") or []
    assets = data.get("assets") or []
    return {
        "subtitleUnits": sum(1 for item in units
                              if int((item[1] if len(item) > 1 else {}).get("sentenceCount") or 0) > 0),
        "sizeBytes": sum(int(a.get("size") or 0) for a in assets),
    }


def publish_series(cfg, sid: str, *, unit_aliases: dict | None = None,
                   keep_sources: bool | None = None,
                   dry_run: bool = False, gc: bool = True,
                   gc_grace: int | None = None,
                   retention: int | None = None) -> _Result:
    """发布一个系列的 release 并切换 catalog 指针（内容未变则复用，幂等）。"""
    old = catalog.get_entry(cfg, sid) or {}
    merged_aliases: dict[str, str] = {}
    if isinstance(old.get("unitAliases"), dict):
        merged_aliases.update({str(k): str(v) for k, v in old["unitAliases"].items()})
    if isinstance(unit_aliases, dict):
        merged_aliases.update({str(k): str(v) for k, v in unit_aliases.items() if k and v})
    data = build_release_data(cfg, sid, unit_aliases=merged_aliases or None,
                              keep_sources=keep_sources)
    if old.get("fingerprint") == data["fingerprint"] and old.get("entryUrl"):
        # 内容指纹没变：不产生新 release，直接返回已有指针；
        # 顺手回填旧条目缺失的统计字段（列表页展示用）。
        stats = _entry_stats(data)
        if any(old.get(k) != v for k, v in stats.items()):
            def _fill(current):
                merged_fill = dict(current or {})
                merged_fill.update(stats)
                return merged_fill
            catalog.mutate_series(cfg, sid, _fill)
        return _Result({
            "seriesId": sid, "releaseId": old.get("releaseId", ""),
            "entryUrl": old.get("entryUrl", ""), "entry": data["entry"],
            "changed": False, "units": len(data["units"]),
            "assets": len(data["assets"]), "sources": len(data["sources"]),
            "gc": None,
        })

    if dry_run:
        return _Result({
            "seriesId": sid, "releaseId": data["releaseId"],
            "entryUrl": data["entryUrl"], "changed": True, "dryRun": True,
            "units": len(data["units"]), "assets": len(data["assets"]),
            "sources": len(data["sources"]),
        })

    backend = cfg.store
    backend.ensure_bucket()

    # 1) 上传 assets / sources（内容寻址，已存在则跳过）
    for item in data["assets"] + data["sources"]:
        key, path = item["key"], item["path"]
        try:
            if backend.exists(key):
                continue
        except Exception:
            pass
        # 存量 flat 布局迁移：老对象已在 OSS 同桶里时服务端复制，避免重传大文件
        legacy = item.get("legacyKey")
        if legacy:
            try:
                if backend.exists(legacy):
                    backend.copy_object(legacy, key)
                    continue
            except Exception:
                pass
        backend.write_file(key, path, content_type=item.get("contentType", ""))

    # 2) 写 units JSON
    for _uid, _summary, processed in data["units"]:
        key = f"courses/{sid}/releases/{data['releaseId']}/units/{processed['id']}.json"
        backend.write_bytes(key, _json_bytes(processed),
                            content_type="application/json; charset=utf-8")

    # 3) 写 release manifest（失败可被 GC 识别为孤儿）
    release_key = f"courses/{sid}/releases/{data['releaseId']}/release.json"
    backend.write_bytes(release_key, _json_bytes(data["manifest"]),
                        content_type="application/json; charset=utf-8")

    # 4) 最后写 entry.json
    backend.write_bytes(data["entryKey"], _json_bytes(data["entry"]),
                        content_type="application/json; charset=utf-8")

    # 5) 原子更新 catalog 指针
    keep_n = max(1, int(retention)) if retention is not None else _retention(cfg)
    previous_releases = [r for r in (old.get("releases") or []) if isinstance(r, str)]
    if old.get("releaseId") and old["releaseId"] not in previous_releases:
        previous_releases.insert(0, old["releaseId"])
    kept = [data["releaseId"]] + [r for r in previous_releases if r != data["releaseId"]]
    kept = kept[:keep_n]
    entry_info = {
        "seriesId": sid,
        "title": data["entry"]["title"],
        "subtitle": data["entry"].get("subtitle") or "",
        "mediaKind": data["entry"].get("mediaKind") or "audio",
        "license": (data["entry"].get("source") or {}).get("license") or "",
        "episodeCount": len(data["units"]),
        "units": len(data["units"]),
        **_entry_stats(data),
        "releaseId": data["releaseId"],
        "entryKey": data["entryKey"],
        "entryUrl": data["entryUrl"],
        "rev": data["entry"].get("rev") or data["fingerprint"],
        "fingerprint": data["fingerprint"],
        "updatedAt": _now_iso(),
        "unitAliases": data["entry"].get("unitAliases") or {},
        "releases": kept,
    }

    def _update(current):
        merged = dict(current or {})
        merged.update(entry_info)
        # unitAliases 不丢历史映射（旧进度可能需要多次改名）
        old_aliases = (current or {}).get("unitAliases") or {}
        if isinstance(old_aliases, dict):
            merged_aliases = {**old_aliases, **(entry_info.get("unitAliases") or {})}
            merged["unitAliases"] = merged_aliases
        return merged
    catalog.mutate_series(cfg, sid, _update)

    gc_res = None
    if gc:
        gc_res = gc_series(cfg, sid, retention=keep_n,
                           grace_seconds=_grace_seconds(cfg, gc_grace),
                           keep_entry_releases=kept)
    return _Result({
        "seriesId": sid, "releaseId": data["releaseId"],
        "entryUrl": data["entryUrl"], "entryKey": data["entryKey"],
        "changed": True, "units": len(data["units"]),
        "assets": len(data["assets"]), "sources": len(data["sources"]),
        "assetsUploaded": len(data["assets"]), "sourcesUploaded": len(data["sources"]),
        "gc": gc_res, "entry": data["entry"],
    })


def _json_bytes(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


# ---------------------------------------------------------------- GC

def _age_eligible(info: storage.ObjectInfo, grace_seconds: int, now: float) -> bool:
    if grace_seconds <= 0:
        return True
    lm = info.last_modified or ""
    if not lm:
        return False
    try:
        text = lm.replace("Z", "+00:00")
        dt = _dt.datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        age = now - dt.timestamp()
        return age >= grace_seconds
    except (ValueError, TypeError):
        return False


def _list_all(backend, prefix: str) -> list[storage.ObjectInfo]:
    try:
        return backend.list(prefix, max_keys=1_000_000)
    except Exception:
        return []


def gc_series(cfg, sid: str, *, retention: int | None = None,
              grace_seconds: int | None = None, dry_run: bool = False,
              keep_entry_releases: Iterable[str] | None = None) -> _Result:
    """标记-清除一个系列的历史 release 与未引用 assets/sources。"""
    backend = cfg.store
    grace = _grace_seconds(cfg, grace_seconds)
    now = time.time()
    errors: list[str] = []

    entry = catalog.get_entry(cfg, sid)
    if keep_entry_releases is not None:
        kept = set(keep_entry_releases)
    elif entry:
        kept = set(entry.get("releases") or [])
        if entry.get("releaseId"):
            kept.add(entry["releaseId"])
    else:
        kept = set()

    # 1) 读保留 release 的清单，得到 live 集合；清单损坏则拒绝删除该系列资产（安全）
    live_assets: set[str] = set()
    live_sources: set[str] = set()
    manifest_ok = True
    for rid in sorted(kept):
        key = f"courses/{sid}/releases/{rid}/release.json"
        try:
            raw = backend.read_bytes(key)
            manifest = json.loads(raw.decode("utf-8-sig"))
        except storage.KeyNotFound:
            errors.append(f"保留 release 清单缺失：{rid}")
            manifest_ok = False
            continue
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(f"release 清单损坏 {rid}: {exc}")
            manifest_ok = False
            continue
        for k in manifest.get("assetKeys") or []:
            if isinstance(k, str):
                live_assets.add(k)
        for k in manifest.get("sourceKeys") or []:
            if isinstance(k, str):
                # 源与成品同内容时会复用 asset key，两者都算 live
                live_sources.add(k)
                live_assets.add(k)

    # 2) 删除不在保留集里的 release 目录
    deleted_releases: list[str] = []
    deleted_release_objs = 0
    release_infos = _list_all(backend, f"courses/{sid}/releases/")
    rid_pattern = f"courses/{sid}/releases/"
    doomed_release_keys: list[storage.ObjectInfo] = []
    seen_rids: set[str] = set()
    for info in release_infos:
        rest = info.key[len(rid_pattern):] if info.key.startswith(rid_pattern) else ""
        rid = rest.split("/", 1)[0] if rest else ""
        if not rid:
            continue
        seen_rids.add(rid)
        if rid in kept:
            continue
        if _age_eligible(info, grace, now):
            doomed_release_keys.append(info)
    for info in doomed_release_keys:
        if dry_run:
            deleted_release_objs += 1
            continue
        try:
            backend.delete_all_versions(info.key)
            deleted_release_objs += 1
        except Exception as exc:
            errors.append(f"删除 release 对象失败 {info.key}: {exc}")
    deleted_releases = sorted(seen_rids - kept)

    # 3) 删除未引用 assets / sources
    deleted_assets = 0
    deleted_sources = 0
    if manifest_ok:
        for prefix, live, counter in (
            (f"courses/{sid}/assets/", live_assets, "assets"),
            (f"courses/{sid}/sources/", live_sources, "sources"),
        ):
            for info in _list_all(backend, prefix):
                if info.key in live:
                    continue
                if not _age_eligible(info, grace, now):
                    continue
                if dry_run:
                    if counter == "assets":
                        deleted_assets += 1
                    else:
                        deleted_sources += 1
                    continue
                try:
                    backend.delete_all_versions(info.key)
                    if counter == "assets":
                        deleted_assets += 1
                    else:
                        deleted_sources += 1
                except Exception as exc:
                    errors.append(f"删除未引用对象失败 {info.key}: {exc}")
    else:
        errors.append("保留 release 清单不完整，已跳过 assets/sources 清理")

    return _Result({
        "seriesId": sid, "keptReleases": sorted(kept),
        "deletedReleases": deleted_releases,
        "deletedReleaseObjects": deleted_release_objs,
        "deletedAssets": deleted_assets, "deletedSources": deleted_sources,
        "errors": errors, "dryRun": dry_run,
    })


def gc_all(cfg, *, retention: int | None = None, grace_seconds: int | None = None,
           dry_run: bool = False) -> _Result:
    """对所有已发布课程（以及 OSS 上存在 releases/assets 的孤儿课程）执行 GC。"""
    doc = catalog.load(cfg)
    known = set((doc.get("series") or {}).keys())
    # 扫描 OSS 上 courses/<sid>/ 目录，纳入已从 catalog 移除的孤儿系列
    sids = set(known)
    for info in _list_all(cfg.store, "courses/"):
        parts = info.key.split("/")
        if len(parts) >= 2 and parts[1]:
            sids.add(parts[1])
    results = []
    for sid in sorted(sids):
        results.append(gc_series(cfg, sid, retention=retention,
                                 grace_seconds=grace_seconds, dry_run=dry_run))
    return _Result({
        "series": results,
        "deletedReleases": sum(len(r["deletedReleases"]) for r in results),
        "deletedReleaseObjects": sum(r["deletedReleaseObjects"] for r in results),
        "deletedAssets": sum(r["deletedAssets"] for r in results),
        "deletedSources": sum(r["deletedSources"] for r in results),
        "errors": [e for r in results for e in r["errors"]],
        "dryRun": dry_run,
    })


def release_inventory(cfg, sid: str) -> _Result:
    """列出一个系列的 OSS 资源占用（供管理台/CLI 查看）。"""
    backend = cfg.store
    series_prefix = f"courses/{sid}/"
    releases: dict[str, dict] = {}
    assets: dict[str, dict] = {}
    sources: dict[str, dict] = {}
    other: dict[str, dict] = {}
    for info in _list_all(backend, series_prefix):
        key = info.key
        bucket_name = key[len(series_prefix):]
        if bucket_name.startswith("releases/"):
            rid = bucket_name.split("/", 1)[1].split("/", 1)[0]
            slot = releases.setdefault(rid or "unknown",
                                       {"releaseId": rid or "unknown", "bytes": 0, "objects": 0})
            slot["bytes"] += info.size
            slot["objects"] += 1
        elif bucket_name.startswith("assets/"):
            assets[key] = {"key": key, "size": info.size, "lastModified": info.last_modified}
        elif bucket_name.startswith("sources/"):
            sources[key] = {"key": key, "size": info.size, "lastModified": info.last_modified}
        else:
            other[key] = {"key": key, "size": info.size, "lastModified": info.last_modified}
    return _Result({
        "seriesId": sid,
        "releases": sorted(releases.values(), key=lambda x: x["releaseId"], reverse=True),
        "assets": {"count": len(assets), "bytes": sum(x["size"] for x in assets.values())},
        "sources": {"count": len(sources), "bytes": sum(x["size"] for x in sources.values())},
        "legacyFlat": {"count": len(other), "bytes": sum(x["size"] for x in other.values())},
    })


def cleanup_legacy_flat(cfg, sid: str, *, dry_run: bool = False) -> _Result:
    """删除旧 flat 布局对象（courses/<sid>/ 下除 releases/assets/sources 以外的键）。

    仅在 release 发布成功且验收后可调用；删除含历史版本，释放旧 5.4GB 占用的关键一步。
    """
    backend = cfg.store
    entry = catalog.get_entry(cfg, sid)
    if not entry or not entry.get("entryKey") or not backend.exists(entry["entryKey"]):
        return _Result({
            "seriesId": sid, "legacyKeys": 0, "legacyBytes": 0,
            "deleted": 0, "dryRun": dry_run,
            "errors": ["没有已发布的 release 入口，拒绝清理旧 flat 对象"],
        })
    prefix = f"courses/{sid}/"
    keep_roots = ("releases/", "assets/", "sources/")
    doomed: list[str] = []
    deleted = 0
    errors: list[str] = []
    total_bytes = 0
    for info in _list_all(backend, prefix):
        rest = info.key[len(prefix):] if info.key.startswith(prefix) else ""
        if not rest or rest == "catalog.json":
            continue
        if rest.startswith(keep_roots):
            continue
        doomed.append(info.key)
        total_bytes += info.size
    if not dry_run:
        for key in doomed:
            try:
                backend.delete_all_versions(key)
                deleted += 1
            except Exception as exc:
                errors.append(f"删除旧对象失败 {key}: {exc}")
    return _Result({
        "seriesId": sid, "legacyKeys": len(doomed),
        "legacyBytes": total_bytes, "deleted": deleted if not dry_run else 0,
        "dryRun": dry_run, "errors": errors,
    })


def prune_local_orphans(cfg, sid: str, *, dry_run: bool = False) -> _Result:
    """清理本地工作目录里未被当前课程元数据引用的文件（旧的替换媒体等）。"""
    sd = store.series_dir(cfg, sid)
    if not sd.is_dir():
        return _Result({"seriesId": sid, "removed": 0, "freedBytes": 0, "removedFiles": []})
    used: set[str] = set()

    def mark(rel):
        if not rel or _is_external(rel):
            return
        norm = str(rel).replace("\\", "/").lstrip("/")
        if not norm or norm.startswith("../") or "/../" in norm:
            return
        used.add(norm)
        low = norm.lower()
        if low.endswith(".mp3"):
            # 播放用的精确副本
            p = Path(norm)
            used.add((p.parent / (p.stem + ".exact.m4a")).as_posix())

    try:
        series = store.load_series(cfg, sid)
    except Exception:
        series = {}
    mark(series.get("cover") or "")
    for summary in series.get("units") or []:
        uid = summary.get("id")
        if not uid:
            continue
        try:
            unit = store.load_unit(cfg, sid, uid)
        except Exception:
            continue
        for field in ("poster", "contentRef", "contentBeforeAsr"):
            mark(unit.get(field) or "")
        for track in unit.get("audio") or []:
            for field in ("url", "lrc", "poster"):
                mark(track.get(field) or "")
            for pack in track.get("subtitles") or []:
                mark(pack.get("file") or "")
                mark(pack.get("lrc") or "")
                mark(pack.get("speakerFile") or "")
        for pack in unit.get("subtitles") or []:
            mark(pack.get("file") or "")
            mark(pack.get("lrc") or "")
            mark(pack.get("speakerFile") or "")

    removed: list[str] = []
    freed = 0
    for sub in ("media", "subtitles", "content"):
        folder = sd / sub
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(sd).as_posix()
            if rel in used:
                continue
            if ".tmp-" in path.name or path.name.endswith(".tmp"):
                pass
            freed += path.stat().st_size
            removed.append(rel)
            if not dry_run:
                try:
                    path.unlink()
                except OSError:
                    pass
    return _Result({"seriesId": sid, "removed": len(removed), "freedBytes": freed,
                    "removedFiles": removed[:50], "dryRun": dry_run})
