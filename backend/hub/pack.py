"""发布产物：langstu course.json / index.json / zip。"""
from __future__ import annotations

import copy
import json
import shutil
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import quote

from lrcstudio.engine.pack import content_counts

from . import access, seekfix, store


def _abs(base: str, rel: str) -> str:
    if not rel or store.is_http_url(rel) or rel.startswith("idb:"):
        return rel
    return base.rstrip("/") + "/" + rel.lstrip("/")


def course_object_key(cfg, sid: str, rel: str) -> str:
    """课程相对路径 → OSS/存储对象键（相对 data 目录，如 courses/<sid>/media/x.mp3）。

    拒绝 .. 越界，确保客户端路径不能逃出该课程目录。
    """
    rel = str(rel or "").replace("\\", "/").lstrip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"非法资源路径：{rel!r}")
    sd = store.series_dir(cfg, sid)
    try:
        base = sd.resolve().relative_to(Path(cfg.data).resolve()).as_posix()
    except ValueError:
        base = f"courses/{store.safe_id(sid)}"
    return (base.rstrip("/") + "/" + "/".join(parts)) if parts else base


def media_base(cfg, fallback: str = "") -> str:
    """媒体地址根：mediaPublicBaseUrl（CDN/对象存储）优先，其次 publicBaseUrl。"""
    return str(cfg.media_public_base_url or cfg.public_base_url
               or fallback or "").rstrip("/")


def media_ref(cfg, sid: str, rel: str, fallback_base: str = "") -> str:
    """把课程包里的相对路径变成客户端可直接访问的地址。

    配置了 OSS 时：直接返回 OSS 预签名 GET 地址，浏览器/App 直连对象存储，
    不经过 Hub（真正「资源从 OSS 拉取」）。
    没配 OSS 时保持原行为：dev 返回 base + rel（Hub 静态服务），公网模式返回
    Hub 签名的 /media/ 绝对地址。
    """
    if not rel or store.is_http_url(rel) or str(rel).startswith("idb:"):
        return rel
    if getattr(cfg, "use_oss", False):
        try:
            url = cfg.store.presigned_url(course_object_key(cfg, sid, rel),
                                          int(cfg.media_ttl or 3600))
        except Exception:
            url = None
        if url:
            return url
    if not cfg.signed_media:
        return _abs(fallback_base, rel)
    return access.media_url(media_base(cfg, fallback_base), cfg.media_secret,
                            sid, str(rel), int(cfg.media_ttl))


def _relative_url(url: str) -> bool:
    return not store.is_http_url(url) and not str(url or "").startswith("idb:")


def course_json(cfg, sid: str, base: str = "", relative: bool = False) -> dict:
    series = copy.deepcopy(store.load_series(cfg, sid))
    sd = store.series_dir(cfg, sid)
    units = []
    # delivery 必须按改写前的相对地址判断：下面会把本地媒体拼成绝对 URL，
    # 拼完再看就全成了「外链」。
    local_refs = []

    for summary in series.get("units") or []:
        unit = copy.deepcopy(store.load_unit(cfg, sid, summary["id"]))
        seekfix.apply(unit, sd)
        local_refs.append({
            "audio": [dict(t) for t in unit.get("audio") or []],
            "video": dict(unit.get("video") or {}) or None,
        })
        content = None
        ref = unit.get("contentRef") or ""
        if ref and _relative_url(ref):
            try:
                with store._package_open(sd, ref) as (source, _):
                    content = json.loads(source.read().decode("utf-8-sig"))
            except (OSError, ValueError):
                content = None
            if isinstance(content, dict):
                unit["counts"] = content_counts(content)

        for track in unit.get("audio") or []:
            if not relative:
                track["url"] = media_ref(cfg, sid, track.get("url", ""), base)
                if track.get("lrc"):
                    track["lrc"] = media_ref(cfg, sid, track["lrc"], base)
                if track.get("poster"):
                    track["poster"] = media_ref(cfg, sid, track["poster"], base)
                for pack in track.get("subtitles") or []:
                    if pack.get("file"):
                        pack["file"] = media_ref(cfg, sid, pack["file"], base)
        if not relative:
            for pack in unit.get("subtitles") or []:
                if pack.get("file"):
                    pack["file"] = media_ref(cfg, sid, pack["file"], base)
        if unit.get("poster"):
            unit["poster"] = (media_ref(cfg, sid, unit["poster"], base)
                              if not relative else unit["poster"])
        if ref and not relative:
            unit["contentRef"] = media_ref(cfg, sid, ref, base)

        units.append(unit)

    series["schemaVersion"] = 2 if any(
        unit.get("subtitles") or any(track.get("subtitles") for track in unit.get("audio") or [])
        for unit in units
    ) else 1
    series["specVersion"] = "1.0"
    series["kind"] = "single" if len(units) == 1 else "series"
    # APK 用 seriesId 做折叠分组；一个系列就是一个 course.json
    series["seriesId"] = series.get("id") or sid
    series["seriesTitle"] = series.get("title") or series["seriesId"]
    series["version"] = str(series.get("version") or "1.0.0")
    series["units"] = units
    series.setdefault("lang", {"from": "en", "to": "zh"})
    series.setdefault("source", {"text": "Lingua Hub"})
    if not series.get("groups"):
        series["groups"] = [{"id": "all", "title": "全部",
                             "range": [1, len(units)]}]
    kinds = {u.get("mediaKind") for u in units}
    series["mediaKind"] = ("mixed" if "mixed" in kinds or {"audio", "video"} <= kinds
                           else "video" if "video" in kinds else "audio")
    series["generatedAt"] = date.today().isoformat()
    series["delivery"] = store.delivery_of_units(local_refs)
    series.pop("rev", None)
    return series


def _legacy_entries(cfg) -> list[dict]:
    out = []
    for i, root in enumerate(cfg.legacy_roots):
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in (".zip", ".json"):
                continue
            if "content" in p.parts or "subtitles" in p.parts:
                continue
            if p.name in ("index.json", "series.json"):
                continue
            rel = p.relative_to(root).as_posix()
            kind = "zip" if p.suffix.lower() == ".zip" else "json"
            title = p.stem
            units = 0
            if kind == "json":
                data = store.read_json(p)
                if isinstance(data, dict):
                    title = data.get("title") or title
                    units = len(data.get("units") or [])
                else:
                    continue
            out.append({
                "id": f"legacy-{i}-{store.sha1_text(str(p), 8)}",
                "title": title,
                "name": p.name,
                "rel": rel,
                "kind": kind,
                "path": f"legacy/{i}/{quote(rel)}",
                "size": p.stat().st_size,
                "units": units,
                "subtitleUnits": units,
                "subtitlePacks": 0,
                "delivery": "unknown",
                "legacy": True,
            })
    return out


def index_json(cfg, base: str = "", include_zip: bool = False) -> dict:
    snap = store.library_snapshot(cfg)
    courses = []
    for s in snap["series"]:
        courses.append({
            "id": s["id"],
            "title": s["title"],
            "name": s["title"],
            "rel": s["id"],
            "kind": "json",
            "path": f"api/v1/course/{s['id']}.json",
            "size": s["size"],
            "units": s["units"],
            "subtitleUnits": s["subtitleUnits"],
            "subtitlePacks": s["subtitleUnits"],
            "mediaKind": s["mediaKind"],
            "delivery": s.get("delivery") or "none",
            "rev": s["rev"],
            "updatedAt": s["updatedAt"],
        })
        if include_zip:
            courses.append({
                **courses[-1],
                "id": f"{s['id']}-zip",
                "kind": "zip",
                "path": f"api/v1/export/{s['id']}.zip",
                "name": f"{s['title']}.zip",
            })
    # 一旦资源中心已经有正式入库的系列，旧目录只作为迁移来源，不再混入
    # App 清单；否则 legacy 的 course.json、zip 和 episodes 会变成重复/空课程。
    # 删空所有正式系列后，legacy 仍会恢复，便于旧站兜底。
    if not snap["series"]:
        courses.extend(_legacy_entries(cfg))

    return {
        "schemaVersion": 1,
        "specVersion": "1.0",
        "type": "source-site",
        "kind": "lingua-lan-index",
        "id": "lingua-hub",
        "name": "Lingua 资源中心",
        "license": "素材由使用者自备，请自行确认版权",
        "revision": snap["revision"],
        "updatedAt": snap["updatedAt"],
        "dirs": [str(p) for p in cfg.legacy_roots],
        "courses": courses,
        "series": snap["series"],
    }


def courses_payload(cfg) -> dict:
    idx = index_json(cfg)
    return {
        "dirs": idx["dirs"],
        "courses": idx["courses"],
        "revision": idx["revision"],
        "series": idx["series"],
    }


def _drop_shadowed_media(_dir, names):
    """有精确副本的 mp3 不再进包：course.json 引用的是副本，原件只是占空间。"""
    drop = set()
    for name in names:
        if name.lower().endswith(".mp3"):
            stem = name[:-4]
            if f"{stem}.exact.m4a" in names:
                drop.add(name)
    return drop


def export_zip(cfg, sid: str) -> Path:
    series = store.load_series(cfg, sid)
    store.refresh_series(cfg, series)
    rev = series.get("rev") or "0"
    target = cfg.cache / "exports" / f"{sid}.{rev}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        return target

    stage = cfg.cache / "exports" / f".{sid}.{rev}"
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)
    sd = store.series_dir(cfg, sid)

    for sub in ("media", "subtitles", "content"):
        src = sd / sub
        if src.is_dir():
            shutil.copytree(src, stage / sub,
                            ignore=_drop_shadowed_media if sub == "media" else None)

    course = course_json(cfg, sid, relative=True)
    (stage / "course.json").write_text(
        json.dumps(course, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (stage / "index.json").write_text(json.dumps({
        "schemaVersion": 1,
        "specVersion": "1.0",
        "type": "source-site",
        "id": f"{sid}-packs",
        "name": series.get("title") or sid,
        "license": "素材由使用者自备，请自行确认版权",
        "albums": [{
            "id": sid,
            "title": series.get("title") or sid,
            "kind": course["kind"],
            "unitCount": len(course["units"]),
            "timeline": "lrc",
            "url": "course.json",
        }],
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    tmp = target.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(stage.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(stage).as_posix())
    tmp.replace(target)
    shutil.rmtree(stage, ignore_errors=True)
    return target


def content_for(cfg, sid: str, uid: str) -> dict:
    unit = store.load_unit(cfg, sid, uid)
    return store.load_content(cfg, sid, unit)


# ---------------------------------------------------------------- PWA 兼容
def pwa_library(cfg) -> dict:
    snap = store.library_snapshot(cfg)
    series = [{
        "id": s["id"],
        "title": s["title"],
        "subtitle": s.get("subtitle") or "",
        "mediaKind": s.get("mediaKind") or "audio",
        "delivery": s.get("delivery") or "none",
        "cover": s.get("cover") or "",
        "episodeCount": s.get("units") or 0,
        "revision": s.get("rev") or "",
        "updatedAt": s.get("updatedAt") or "",
        "license": s.get("license") or "",
        "origin": s.get("origin") or "library",
        "sourceText": s.get("sourceText") or "",
    } for s in snap["series"]]
    return {
        "schemaVersion": 1,
        "name": "Lingua 资源中心",
        "title": "Lingua 资源中心",
        "generatedAt": snap.get("updatedAt") or "",
        "series": series,
        "revision": snap["revision"],
    }


def pwa_series(cfg, sid: str) -> dict:
    series = store.refresh_series(cfg, store.load_series(cfg, sid))
    series["revision"] = series.get("rev") or ""
    series["origin"] = "sync"
    units = []
    for u in series.get("units") or []:
        item = dict(u)
        item["lazy"] = True
        if getattr(cfg, "use_oss", False) and item.get("poster"):
            item["poster"] = media_ref(cfg, sid, item["poster"])
        units.append(item)
    series["units"] = units
    series["episodeCount"] = len(units)
    return series


def pwa_sync(cfg, since: str = "") -> dict:
    lib = pwa_library(cfg)
    if since and since == lib["revision"]:
        return {"revision": lib["revision"], "changed": [], "full": False}
    return {
        "revision": lib["revision"],
        "changed": [s["id"] for s in lib["series"]],
        "series": lib["series"],
        "full": True,
    }
