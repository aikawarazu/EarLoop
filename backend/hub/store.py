"""资源库存储：文件为真相，目录扫描 + 短期缓存，不依赖数据库。

布局：
  data/courses/<sid>/
    series.json                元数据 + 单元摘要
    episodes/<uid>.json        单元详情（轨道/字幕/内容）
    media/<tid>.<sha8>.<ext>
    subtitles/<uid>.<pid>.v<n>.<sha8>.lrc
    content/<uid>.json
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from lrcstudio.engine.align import MEDIA_EXTS, SUB_EXTS, is_video, probe_duration
from lrcstudio.engine.lrc import Sentence, parse_any, to_lrc
from lrcstudio.engine.pack import (content_counts, empty_content, mime_of,
                                   poster_of, safe_id)

from . import seekfix

SCHEMA = 2
_CACHE = {"at": 0.0, "snap": None}
TTL = 1.5


# ---------------------------------------------------------------- 基础

def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def write_json(path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8", errors="backslashreplace")
    os.replace(tmp, path)


def sha256_file(path, short: int = 0) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()[:short] if short else h.hexdigest()


def sha1_text(text: str, short: int = 8) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:short]


def is_http_url(value) -> bool:
    try:
        return urlsplit(str(value or "")).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def delivery_of_units(units: list[dict] | None) -> str:
    """按媒体地址判断课程交付形态：local / external / mixed / none。

    外链课不能因为「有本地缓存」就被标成本地包；这里只看课程实际引用的
    媒体：本地文件算 local，http(s) 音轨或外链视频算 external，两者都有
    算 mixed，没有任何媒体算 none。
    """
    local = external = 0
    for unit in units or []:
        for track in unit.get("audio") or []:
            url = str(track.get("url") or "")
            if not url:
                continue
            if is_http_url(url):
                external += 1
            else:
                local += 1
        video = unit.get("video")
        if isinstance(video, dict) and (video.get("provider") or video.get("url")):
            external += 1
    if local and external:
        return "mixed"
    if external:
        return "external"
    if local:
        return "local"
    return "none"


# 旧分支使用的名字；语义与 delivery_of_units 完全一致。
media_delivery = delivery_of_units


def natkey(text: str):
    return [int(x) if x.isdigit() else x.lower()
            for x in re.split(r"(\d+)", str(text or ""))]


def invalidate() -> None:
    _CACHE["at"] = 0.0
    _CACHE["snap"] = None


# ---------------------------------------------------------------- 路径

def series_dir(cfg, sid: str) -> Path:
    return cfg.courses / safe_id(sid)


def episodes_dir(sd: Path) -> Path:
    return sd / "episodes"


def media_dir(sd: Path) -> Path:
    return sd / "media"


def subs_dir(sd: Path) -> Path:
    return sd / "subtitles"


def content_dir(sd: Path) -> Path:
    return sd / "content"


def ensure_layout(sd: Path) -> None:
    for d in (episodes_dir(sd), media_dir(sd), subs_dir(sd), content_dir(sd)):
        d.mkdir(parents=True, exist_ok=True)


def resolve_inbox(cfg, file_id: str) -> Path:
    """fileId 形如 inbox/<uuid>/<name>，只允许 data/inbox 下的文件。"""
    p = (cfg.data / str(file_id)).resolve()
    root = cfg.inbox.resolve()
    try:
        p.relative_to(root)
    except Exception as exc:
        raise PermissionError("文件不在 inbox 目录") from exc
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在：{file_id}")
    return p


# ---------------------------------------------------------------- revision

def sync_sentence_label(unit: dict, count: int) -> None:
    """字幕句数变化后同步 lessonLabel 的「· N 句」后缀，保留原有时长前缀。"""
    label = re.sub(r"\s*·\s*\d+\s*句\s*$", "", str(unit.get("lessonLabel") or "")).strip()
    unit["lessonLabel"] = (label + f" · {int(count)} 句").strip(" ·")


def unit_rev(unit: dict, content: dict | None = None) -> str:
    h = hashlib.sha1()
    for k in ("id", "index", "title", "lessonLabel", "mediaKind", "duration",
              "poster", "contentRef", "summary", "sentenceCount"):
        h.update(f"{k}={unit.get(k)}|".encode())
    h.update(f"v={json.dumps(unit.get('video') or {}, sort_keys=True)}|".encode())
    for p in unit.get("subtitles") or []:
        h.update(f"us={p.get('id')}:{p.get('file')}:{p.get('version')}:{p.get('sha256')}|".encode())
        h.update(f"useg={json.dumps(p.get('segmentation') or {}, sort_keys=True)}|".encode())
    for t in unit.get("audio") or []:
        h.update(f"t={t.get('id')}:{t.get('url')}:{t.get('size')}:{t.get('poster')}|".encode())
        if t.get("lrc"):
            h.update(f"l={t.get('lrc')}|".encode())
        for p in t.get("subtitles") or []:
            h.update(f"s={p.get('id')}:{p.get('file')}:{p.get('version')}:{p.get('sha256')}|".encode())
            h.update(f"seg={json.dumps(p.get('segmentation') or {}, sort_keys=True)}|".encode())
    if content is not None:
        h.update(b"content=")
        encoder = json.JSONEncoder(sort_keys=True, ensure_ascii=True,
                                   separators=(",", ":"))
        for chunk in encoder.iterencode(content):
            h.update(chunk.encode("utf-8"))
    return h.hexdigest()[:16]


def series_rev(series: dict) -> str:
    h = hashlib.sha1()
    for k in ("id", "title", "subtitle", "mediaKind", "cover", "version"):
        h.update(f"{k}={series.get(k)}|".encode())
    for k in ("groups", "media", "source"):
        h.update(f"{k}={json.dumps(series.get(k) or {}, sort_keys=True)}|".encode())
    for u in series.get("units") or []:
        h.update(f"{u.get('id')}={u.get('rev')}|".encode())
    return h.hexdigest()[:16]


def _unit_summary(unit: dict, rev: str) -> dict:
    return {
        "id": unit.get("id"),
        "index": unit.get("index"),
        "title": unit.get("title") or unit.get("id"),
        "lessonLabel": unit.get("lessonLabel") or "",
        "mediaKind": unit.get("mediaKind") or "audio",
        "duration": round(float(unit.get("duration") or 0), 3),
        "poster": unit.get("poster") or "",
        "sentenceCount": int(unit.get("sentenceCount") or 0),
        "rev": rev,
        "lazy": True,
    }


def unit_summary(cfg, sid: str, unit: dict) -> dict:
    content = load_content(cfg, sid, unit)
    return _unit_summary(unit, unit_rev(unit, content))


def refresh_series(cfg, series: dict) -> dict:
    """把单元摘要与 episodes 对齐，并算好 rev。"""
    sd = series_dir(cfg, series["id"])
    units = []
    details = []
    for raw in series.get("units") or []:
        uid = raw.get("id")
        if not uid:
            continue
        detail = read_json(episodes_dir(sd) / f"{uid}.json")
        unit = detail or raw
        seekfix.apply(unit, sd)
        details.append(unit)
        units.append(unit_summary(cfg, series["id"], unit))
    series["units"] = units
    series["delivery"] = delivery_of_units(details)
    kinds = {u.get("mediaKind") for u in units}
    series["mediaKind"] = ("mixed" if "mixed" in kinds or
                           ("audio" in kinds and "video" in kinds)
                           else "video" if "video" in kinds
                           else "audio")
    series["rev"] = series_rev(series)
    return series


def _write_series(cfg, series: dict) -> None:
    """持久化系列前统一刷新 revision 与更新时间。"""
    kinds = {u.get("mediaKind") for u in series.get("units") or []}
    series["mediaKind"] = ("mixed" if "mixed" in kinds or
                           ("audio" in kinds and "video" in kinds)
                           else "video" if "video" in kinds
                           else "audio")
    series["rev"] = series_rev(series)
    series["updatedAt"] = now()
    write_json(series_dir(cfg, series["id"]) / "series.json", series)
    invalidate()


# ---------------------------------------------------------------- 读取

def list_series_dirs(cfg) -> list[Path]:
    cfg.courses.mkdir(parents=True, exist_ok=True)
    return [p for p in sorted(cfg.courses.iterdir())
            if p.is_dir() and (p / "series.json").is_file()]


def load_series(cfg, sid: str) -> dict:
    sd = series_dir(cfg, sid)
    data = read_json(sd / "series.json")
    if not isinstance(data, dict):
        raise FileNotFoundError(f"系列不存在：{sid}")
    data.setdefault("id", sd.name)
    data.setdefault("units", [])
    return data


def load_unit(cfg, sid: str, uid: str) -> dict:
    sd = series_dir(cfg, sid)
    data = read_json(episodes_dir(sd) / f"{safe_id(uid)}.json")
    if isinstance(data, dict):
        return data
    series = load_series(cfg, sid)
    for u in series.get("units") or []:
        if u.get("id") == uid:
            return u
    raise FileNotFoundError(f"单元不存在：{uid}")


def load_content(cfg, sid: str, unit: dict) -> dict:
    ref = unit.get("contentRef") or ""
    if ref and not is_http_url(ref):
        try:
            with _package_open(series_dir(cfg, sid), ref) as (source, _):
                data = json.loads(source.read().decode("utf-8-sig"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            return data
    return empty_content(unit.get("id") or "u001", unit.get("title") or "")


# ---------------------------------------------------------------- 写：系列

def find_series_by_title(cfg, title: str, exclude: str = "") -> str:
    """按课程标题找已有的系列 id（同名的才算，不看 safe_id）。

    纯中文标题经 safe_id 都退化成 "p"，只能靠标题本身判断重复，
    否则「自动转写课」会被误判成和「无字幕课」同名。
    """
    want = str(title or "").strip()
    if not want:
        return ""
    for row in library_snapshot(cfg).get("series", []):
        if exclude and row.get("id") == exclude:
            continue
        if str(row.get("title") or "").strip() == want:
            return str(row.get("id") or "")
    return ""


def base_sid(raw: str) -> str:
    """课程标题 → 首选系列 id（不含 -2 后缀）。

    纯中文标题经 safe_id 会退化成 "p"，必须用短哈希区分，
    否则一堆中文课都会变成 p / p-2 / p-3。
    """
    raw = str(raw or "series").strip()
    base = safe_id(raw)
    if not re.search(r"[a-zA-Z0-9]", raw):
        base = "series-" + sha1_text(raw, 8)
    return base


def unique_sid(cfg, raw: str) -> str:
    base = base_sid(raw)
    sid, n = base, 2
    while series_dir(cfg, sid).exists() or (cfg.trash / sid).exists():
        sid = f"{base}-{n}"
        n += 1
    return sid


def create_series(cfg, title: str, sid: str | None = None,
                  subtitle: str = "", lang: dict | None = None,
                  tags: list | None = None) -> dict:
    sid = unique_sid(cfg, sid or title)
    sd = series_dir(cfg, sid)
    ensure_layout(sd)
    series = {
        "schemaVersion": SCHEMA,
        "specVersion": "1.0",
        "kind": "series",
        "id": sid,
        "version": "1.0.0",
        "title": (title or sid).strip(),
        "subtitle": subtitle or "",
        "lang": lang or {"from": "en", "to": "zh"},
        "level": "",
        "tags": tags or [],
        "mediaKind": "audio",
        "cover": "",
        "source": {"text": "Lingua Hub", "audio": "", "video": "",
                   "notes": "", "license": ""},
        "groups": [{"id": "all", "title": "全部", "range": [1, 0]}],
        "units": [],
        "updatedAt": now(),
    }
    _write_series(cfg, series)
    return series


def update_series(cfg, sid: str, patch: dict) -> dict:
    series = load_series(cfg, sid)
    allowed = ("title", "subtitle", "lang", "level", "tags", "source",
               "media", "groups", "cover", "version")
    for key in allowed:
        if key in patch and patch[key] is not None:
            series[key] = patch[key]
    series = refresh_series(cfg, series)
    _write_series(cfg, series)
    return series


def delete_series(cfg, sid: str) -> dict:
    sd = series_dir(cfg, sid)
    if not sd.is_dir():
        raise FileNotFoundError(f"系列不存在：{sid}")
    target = cfg.trash / f"{sid}@{datetime.now().strftime('%Y%m%d%H%M%S')}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(sd), str(target))
    invalidate()
    return {"deleted": sid, "trash": str(target)}


def restore_series(cfg, sid: str) -> dict:
    matches = sorted(cfg.trash.glob(f"{sid}@*"))
    if not matches:
        raise FileNotFoundError(f"回收站里没有：{sid}")
    src = matches[-1]
    dst = series_dir(cfg, sid)
    if dst.exists():
        raise ValueError(f"同名系列已存在：{sid}")
    shutil.move(str(src), str(dst))
    invalidate()
    return load_series(cfg, sid)


# ---------------------------------------------------------------- 写：单元/轨道

def next_uid(series: dict) -> str:
    nums = []
    for u in series.get("units") or []:
        m = re.match(r"u(\d+)$", str(u.get("id") or ""))
        if m:
            nums.append(int(m.group(1)))
    return f"u{(max(nums) + 1 if nums else 1):03d}"


def ingest_media(sd: Path, src: Path, prefix: str) -> tuple[Path, str]:
    ext = src.suffix.lower()
    sha = sha256_file(src, 8)
    dst = media_dir(sd) / f"{prefix}.{sha}{ext}"
    if not dst.exists():
        shutil.copy2(src, dst)
    _note_media(dst)
    return dst, f"media/{dst.name}"


def _note_media(dst: Path) -> None:
    """新落地的音轨立刻排队生成精确副本（客户端只播样本表精确的音频）。"""
    if dst.suffix.lower() in (".mp3", ".ogg", ".wma", ".aac"):
        seekfix.enqueue(dst)


def _unique_track_id(unit: dict, base: str) -> str:
    used = {t.get("id") for t in unit.get("audio") or []}
    if base not in used:
        return base
    n = 2
    while f"{base}-{n}" in used:
        n += 1
    return f"{base}-{n}"


def attach_subtitle(sd: Path, unit: dict, rows: list[Sentence], *,
                    pid: str = "main", label: str = "英中对照",
                    lang: str = "en", translation: str = "zh",
                    source: str = "import", version: int = 1,
                    segmentation: dict | None = None,
                    sha256: str | None = None,
                    track_id: str | None = None) -> dict:
    uid = unit["id"]
    text = to_lrc(rows)
    sha = sha1_text(text)
    rel = f"subtitles/{uid}.{pid}.v{version}.{sha}.lrc"
    (sd / rel).parent.mkdir(parents=True, exist_ok=True)
    (sd / rel).write_text(text, encoding="utf-8")
    pack = {
        "id": pid, "label": label, "lang": lang, "translation": translation,
        "file": rel, "version": version, "sha256": sha256 or sha, "source": source,
        "segments": len(rows),
    }
    speakers = [{"start": round(float(row.start), 3), "end": round(float(row.end), 3),
                 "speaker": row.speaker}
                for row in rows if getattr(row, "speaker", "")]
    if speakers:
        spk_rel = f"subtitles/{uid}.{pid}.v{version}.{sha}.spk.json"
        (sd / spk_rel).parent.mkdir(parents=True, exist_ok=True)
        (sd / spk_rel).write_text(json.dumps({"speakers": speakers}, ensure_ascii=False),
                                  encoding="utf-8")
        pack["speakerFile"] = spk_rel
    if segmentation is not None:
        pack["segmentation"] = deepcopy(segmentation)
    tracks = unit.get("audio") or []
    if not tracks:
        tracks = [{"id": "t-audio", "variant": "main", "label": "原声",
                   "kind": "audio", "url": "", "subtitles": []}]
        unit["audio"] = tracks
    if track_id is not None:
        track = next((t for t in tracks if t.get("id") == track_id), None)
        if track is None:
            raise ValueError(f"音轨不存在：{track_id}")
    else:
        track = next((t for t in tracks if (t.get("kind") or "audio") == "audio"), tracks[0])
    track["lrc"] = rel
    packs = [p for p in (track.get("subtitles") or []) if p.get("id") != pid]
    packs.append(pack)
    track["subtitles"] = packs
    unit["sentenceCount"] = len(rows)
    sync_sentence_label(unit, len(rows))
    return pack


def add_units_from_files(cfg, sid: str, files: list[Path],
                         title: str | None = None) -> list[dict]:
    """按 stem 分组：同名音频/视频合成一个单元，同名字幕自动挂上。"""
    series = load_series(cfg, sid)
    sd = series_dir(cfg, sid)
    ensure_layout(sd)

    groups: dict[str, dict] = {}
    subs: dict[str, Path] = {}
    for p in files:
        p = Path(p)
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        stem = p.stem.lower()
        if ext in SUB_EXTS:
            subs[stem] = p
        elif ext in MEDIA_EXTS:
            groups.setdefault(stem, {"stem": p.stem, "media": [], "sub": None})
            groups[stem]["media"].append(p)

    created: list[dict] = []
    for key in sorted(groups, key=natkey):
        group = groups[key]
        group["sub"] = subs.get(key)
        media_files = sorted(group["media"], key=lambda x: (0 if not is_video(x) else 1, natkey(x.name)))
        if not media_files:
            continue

        uid = next_uid(series)
        idx = len(series.get("units") or []) + 1
        tracks: list[dict] = []
        max_dur = 0.0
        poster_rel = ""

        for p in media_files:
            kind = "video" if is_video(p) else "audio"
            base = "t-video" if kind == "video" else "t-audio"
            tid = _unique_track_id({"audio": tracks}, base)
            dst, rel = ingest_media(sd, p, tid)
            dur = float(probe_duration(dst) or 0)
            max_dur = max(max_dur, dur)
            track = {
                "id": tid,
                "variant": "video" if kind == "video" else "main",
                "label": "讲解视频" if kind == "video" else "原声",
                "kind": kind,
                "url": rel,
                "mime": mime_of(dst),
                "size": dst.stat().st_size,
                "duration": round(dur, 3),
            }
            if kind == "video":
                poster = media_dir(sd) / f"{tid}.poster.jpg"
                if poster_of(dst, poster, dur):
                    track["poster"] = f"media/{poster.name}"
                    poster_rel = track["poster"]
            tracks.append(track)

        unit = {
            "schemaVersion": SCHEMA,
            "kind": "lingua-episode",
            "id": uid,
            "seriesId": sid,
            "index": idx,
            "title": (title if title and len(groups) == 1 else group["stem"])[:80],
            "lessonLabel": "",
            "mediaKind": ("mixed" if {t["kind"] for t in tracks} == {"audio", "video"}
                          else "video" if tracks and tracks[0]["kind"] == "video"
                          else "audio"),
            "duration": round(max_dur, 3),
            "poster": poster_rel,
            "audio": tracks,
            "contentRef": f"content/{uid}.json",
            "summary": "",
            "sentenceCount": 0,
            "vocabulary": [],
            "updatedAt": now(),
        }

        content = empty_content(uid, unit["title"])
        content["_meta"] = {
            "durationMs": int(max_dur * 1000),
            "sourceFile": media_files[0].name,
            "backend": "import",
            "generatedAt": datetime.now().date().isoformat(),
            "sentenceCount": 0,
            "tracks": [{"kind": t["kind"], "url": t["url"]} for t in tracks],
        }

        if group["sub"]:
            try:
                text = group["sub"].read_text(encoding="utf-8-sig", errors="replace")
                rows = parse_any(text, group["sub"].name)
                if rows:
                    pack = attach_subtitle(sd, unit, rows, pid="main",
                                           source="import")
                    content["_meta"]["sentenceCount"] = len(rows)
                    content["_meta"]["backend"] = "srt"
            except Exception:
                pass

        unit["counts"] = content_counts(content)
        write_json(content_dir(sd) / f"{uid}.json", content)
        unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
        write_json(episodes_dir(sd) / f"{uid}.json", unit)
        series.setdefault("units", []).append(unit_summary(cfg, sid, unit))
        created.append(unit)

    series["units"] = sorted(series.get("units") or [], key=lambda x: x.get("index") or 0)
    for i, u in enumerate(series["units"], 1):
        u["index"] = i
    kinds = {u.get("mediaKind") for u in series["units"]}
    series["mediaKind"] = ("mixed" if "mixed" in kinds or
                           ("audio" in kinds and "video" in kinds)
                           else "video" if "video" in kinds else "audio")
    series["groups"] = [{"id": "all", "title": "全部", "range": [1, len(series["units"])]}]
    _write_series(cfg, series)
    return created


def save_subtitle_rows(cfg, sid: str, uid: str, rows: list[Sentence], *,
                       pid: str = "main", label: str = "英中对照",
                       source: str = "manual", note: str = "",
                       track_id: str | None = None,
                       deactivate_content: bool = False,
                       metadata: dict | None = None,
                       segmentation: dict | None = None,
                       preserve_segmentation: bool = True) -> dict:
    sd = series_dir(cfg, sid)
    unit = load_unit(cfg, sid, uid)
    if deactivate_content and unit.get("contentRef"):
        unit["contentBeforeAsr"] = unit["contentRef"]
        unit["contentRef"] = ""
        unit["counts"] = {}
    tracks = unit.get("audio") or []
    if track_id is not None:
        track = next((t for t in tracks if t.get("id") == track_id), None)
        if track is None:
            raise ValueError(f"音轨不存在：{track_id}")
        packs = [p for p in (track.get("subtitles") or []) if p.get("id") == pid]
    else:
        matches = [(t, p) for t in tracks for p in (t.get("subtitles") or [])
                   if p.get("id") == pid]
        if len(matches) > 1:
            raise ValueError("多条音轨包含同名字幕包，请指定 trackId")
        track, pack = matches[0] if matches else (None, None)
        packs = [pack] if pack else []
        track_id = track.get("id") if track else None
    current = packs[0] if packs else {}
    version = int(current.get("version") or 0) + 1
    if segmentation is None and preserve_segmentation:
        segmentation = current.get("segmentation")
    pack = attach_subtitle(sd, unit, rows, pid=pid, label=label,
                           source=source, version=version,
                           segmentation=segmentation,
                           track_id=track_id)
    inherited = {key: deepcopy(current[key]) for key in ("asrOriginal", "merge")
                 if key in current}
    if metadata:
        for key, value in metadata.items():
            if value is None:
                inherited.pop(key, None)
            else:
                inherited[key] = deepcopy(value)
    if inherited:
        pack.update(inherited)
    pack["note"] = note
    unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
    unit["updatedAt"] = now()
    write_json(episodes_dir(sd) / f"{uid}.json", unit)
    series = load_series(cfg, sid)
    for i, u in enumerate(series.get("units") or []):
        if u.get("id") == uid:
            series["units"][i] = unit_summary(cfg, sid, unit)
    _write_series(cfg, series)
    return pack


def save_subtitle_segmentation(cfg, sid: str, uid: str, pid: str = "main",
                               segmentation: dict | None = None, *, note: str = "",
                               track_id: str | None = None) -> dict:
    if not isinstance(segmentation, dict):
        raise ValueError("segmentation 必须是对象")
    unit = load_unit(cfg, sid, uid)
    track = None
    pack = None
    for candidate in unit.get("audio") or []:
        if track_id is not None and candidate.get("id") != track_id:
            continue
        for item in candidate.get("subtitles") or []:
            if item.get("id") == pid:
                track, pack = candidate, item
                break
        if pack is not None:
            break
    if track is None or pack is None:
        raise ValueError("字幕包不存在")
    pack["version"] = int(pack.get("version") or 0) + 1
    pack["segmentation"] = deepcopy(segmentation)
    if note:
        pack["note"] = note
    unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
    unit["updatedAt"] = now()
    write_json(episodes_dir(series_dir(cfg, sid)) / f"{uid}.json", unit)
    series = load_series(cfg, sid)
    for i, item in enumerate(series.get("units") or []):
        if item.get("id") == uid:
            series["units"][i] = unit_summary(cfg, sid, unit)
    _write_series(cfg, series)
    return pack


def get_subtitle(cfg, sid: str, uid: str, pid: str = "main",
                 track_id: str | None = None):
    unit = load_unit(cfg, sid, uid)
    for track in unit.get("audio") or []:
        if track_id is not None and track.get("id") != track_id:
            continue
        for pack in track.get("subtitles") or []:
            if pack.get("id") == pid:
                path = None
                rows = []
                try:
                    with _package_open(series_dir(cfg, sid), pack.get("file") or "") as (source, path):
                        text = source.read().decode("utf-8-sig", errors="replace")
                        rows = parse_any(text, path.name)
                except (OSError, ValueError):
                    pass
                spk_file = pack.get("speakerFile") or ""
                if spk_file and rows:
                    try:
                        data = json.loads((series_dir(cfg, sid) / spk_file)
                                          .read_text(encoding="utf-8"))
                        for row, item in zip(rows, data.get("speakers") or []):
                            row.speaker = str(item.get("speaker") or "")
                    except (OSError, ValueError):
                        pass
                return unit, track, pack, rows, path
    raise FileNotFoundError(f"字幕包不存在：{pid}")


def save_content(cfg, sid: str, uid: str, content: dict) -> dict:
    sd = series_dir(cfg, sid)
    unit = load_unit(cfg, sid, uid)
    content["unitId"] = uid
    content["title"] = content.get("title") or unit.get("title") or uid
    write_json(content_dir(sd) / f"{uid}.json", content)
    unit["contentRef"] = f"content/{uid}.json"
    unit["counts"] = content_counts(content)
    unit["rev"] = unit_rev(unit, content)
    unit["updatedAt"] = now()
    write_json(episodes_dir(sd) / f"{uid}.json", unit)
    series = load_series(cfg, sid)
    summary = _unit_summary(unit, unit["rev"])
    for i, u in enumerate(series.get("units") or []):
        if u.get("id") == uid:
            series["units"][i] = summary
            break
    else:
        series.setdefault("units", []).append(summary)
    _write_series(cfg, series)
    return content


def update_unit(cfg, sid: str, uid: str, patch: dict) -> dict:
    sd = series_dir(cfg, sid)
    unit = load_unit(cfg, sid, uid)
    for key in ("title", "lessonLabel", "summary", "duration", "poster"):
        if key in patch and patch[key] is not None:
            unit[key] = patch[key]
    unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
    unit["updatedAt"] = now()
    write_json(episodes_dir(sd) / f"{uid}.json", unit)
    series = load_series(cfg, sid)
    for i, u in enumerate(series.get("units") or []):
        if u.get("id") == uid:
            series["units"][i] = unit_summary(cfg, sid, unit)
    _write_series(cfg, series)
    return unit


def save_unit(cfg, sid: str, uid: str, unit: dict) -> dict:
    """整单元写回（含轨道增删改），并同步系列里的摘要。"""
    sd = series_dir(cfg, sid)
    unit["id"] = uid
    unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
    unit["updatedAt"] = now()
    write_json(episodes_dir(sd) / f"{uid}.json", unit)
    series = load_series(cfg, sid)
    summary = unit_summary(cfg, sid, unit)
    units = series.get("units") or []
    for i, u in enumerate(units):
        if u.get("id") == uid:
            units[i] = summary
            break
    else:
        units.append(summary)
    series["units"] = units
    _write_series(cfg, series)
    return summary


def _live_refs(sd: Path, skip_uid: str = "", skip_tid: str = "") -> set[str]:
    """其他单元/轨道仍在引用的文件；内容寻址后同一文件可能被多处复用。"""
    refs: set[str] = set()
    for ep in episodes_dir(sd).glob("*.json"):
        unit = read_json(ep) or {}
        uid = unit.get("id") or ep.stem
        if uid == skip_uid and not skip_tid:
            continue
        for track in unit.get("audio") or []:
            if uid == skip_uid and track.get("id") == skip_tid:
                continue
            for key in ("url", "poster"):
                rel = track.get(key)
                if rel and not str(rel).startswith("http"):
                    refs.add(str(rel))
            for pack in track.get("subtitles") or []:
                if pack.get("file"):
                    refs.add(str(pack["file"]))
        if uid != skip_uid or skip_tid:
            for pack in unit.get("subtitles") or []:
                if pack.get("file"):
                    refs.add(str(pack["file"]))
        if uid != skip_uid and unit.get("contentRef"):
            refs.add(str(unit["contentRef"]))
    return refs


def _remove_unused(sd: Path, rels, *, skip_uid: str = "",
                   skip_tid: str = "") -> None:
    refs = _live_refs(sd, skip_uid, skip_tid)
    for rel in rels:
        if not rel or str(rel).startswith("http"):
            continue
        if str(rel) not in refs:
            (sd / rel).unlink(missing_ok=True)


def delete_unit(cfg, sid: str, uid: str) -> dict:
    sd = series_dir(cfg, sid)
    unit = load_unit(cfg, sid, uid)
    rels = [unit.get("contentRef")]
    rels.extend(p.get("file") for p in unit.get("subtitles") or [])
    for track in unit.get("audio") or []:
        rels.extend([track.get("url"), track.get("poster")])
        rels.extend(p.get("file") for p in track.get("subtitles") or [])
    _remove_unused(sd, rels, skip_uid=uid)
    (episodes_dir(sd) / f"{uid}.json").unlink(missing_ok=True)
    series = load_series(cfg, sid)
    series["units"] = [u for u in series.get("units") or [] if u.get("id") != uid]
    for i, u in enumerate(series["units"], 1):
        u["index"] = i
    series["groups"] = [{"id": "all", "title": "全部", "range": [1, len(series["units"])]}]
    _write_series(cfg, series)
    return {"deleted": uid}


def add_track(cfg, sid: str, uid: str, src: Path, *, label: str = "",
              variant: str = "", kind: str = "") -> dict:
    sd = series_dir(cfg, sid)
    unit = load_unit(cfg, sid, uid)
    kind = kind or ("video" if is_video(src) else "audio")
    base = "t-video" if kind == "video" else "t-audio"
    tid = _unique_track_id(unit, base)
    dst, rel = ingest_media(sd, src, tid)
    dur = float(probe_duration(dst) or 0)
    track = {
        "id": tid,
        "variant": variant or ("video" if kind == "video" else "main"),
        "label": label or ("讲解视频" if kind == "video" else "原声"),
        "kind": kind,
        "url": rel,
        "mime": mime_of(dst),
        "size": dst.stat().st_size,
        "duration": round(dur, 3),
    }
    if kind == "video":
        poster = media_dir(sd) / f"{tid}.poster.jpg"
        if poster_of(dst, poster, dur):
            track["poster"] = f"media/{poster.name}"
            unit["poster"] = track["poster"]
    unit.setdefault("audio", []).append(track)
    kinds = {t.get("kind") for t in unit["audio"]}
    unit["mediaKind"] = ("mixed" if kinds == {"audio", "video"}
                         else "video" if "video" in kinds else "audio")
    unit["duration"] = max(float(unit.get("duration") or 0), dur)
    unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
    unit["updatedAt"] = now()
    write_json(episodes_dir(sd) / f"{uid}.json", unit)
    series = load_series(cfg, sid)
    for i, u in enumerate(series.get("units") or []):
        if u.get("id") == uid:
            series["units"][i] = unit_summary(cfg, sid, unit)
    _write_series(cfg, series)
    return unit


def delete_track(cfg, sid: str, uid: str, tid: str) -> dict:
    sd = series_dir(cfg, sid)
    unit = load_unit(cfg, sid, uid)
    keep = []
    removed = []
    for track in unit.get("audio") or []:
        if track.get("id") == tid:
            removed.extend([track.get("url"), track.get("poster")])
            removed.extend(p.get("file") for p in track.get("subtitles") or [])
            continue
        keep.append(track)
    unit["audio"] = keep
    kinds = {t.get("kind") for t in keep}
    unit["mediaKind"] = ("mixed" if kinds == {"audio", "video"}
                         else "video" if "video" in kinds else "audio")
    unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
    unit["updatedAt"] = now()
    _remove_unused(sd, removed, skip_uid=uid, skip_tid=tid)
    write_json(episodes_dir(sd) / f"{uid}.json", unit)
    series = load_series(cfg, sid)
    for i, u in enumerate(series.get("units") or []):
        if u.get("id") == uid:
            series["units"][i] = unit_summary(cfg, sid, unit)
    _write_series(cfg, series)
    return {"deleted": tid}


# ---------------------------------------------------------------- 汇总/同步

def series_size(sd: Path) -> int:
    total = 0
    for sub in ("media", "subtitles", "content", "episodes"):
        d = sd / sub
        if d.is_dir():
            total += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
    for name in ("series.json",):
        p = sd / name
        if p.is_file():
            total += p.stat().st_size
    return total


def library_snapshot(cfg, use_cache: bool = True) -> dict:
    if use_cache and _CACHE["snap"] and time.time() - _CACHE["at"] < TTL:
        return _CACHE["snap"]

    series_list = []
    for sd in list_series_dirs(cfg):
        series = read_json(sd / "series.json")
        if not isinstance(series, dict):
            continue
        series = refresh_series(cfg, series)
        units = series.get("units") or []
        series_list.append({
            "id": series["id"],
            "title": series.get("title") or series["id"],
            "subtitle": series.get("subtitle") or "",
            "mediaKind": series.get("mediaKind") or "audio",
            "cover": series.get("cover") or "",
            "rev": series.get("rev") or "",
            "units": len(units),
            "count": len(units),
            "duration": round(sum(float(u.get("duration") or 0) for u in units), 1),
            "sentenceCount": sum(int(u.get("sentenceCount") or 0) for u in units),
            "subtitleUnits": sum(1 for u in units if int(u.get("sentenceCount") or 0)),
            "delivery": series.get("delivery") or delivery_of_units(units),
            "size": series_size(sd),
            "license": (series.get("source") or {}).get("license") or series.get("license") or "",
            # 来源标记：管理台与网页都靠它区分「本机添加」与「资源站/导入的系列」
            "origin": "ingest" if isinstance((series.get("source") or {}).get("ingest"), dict)
                      else "library",
            "sourceText": (series.get("source") or {}).get("text") or "",
            "updatedAt": series.get("updatedAt") or "",
        })

    active_ids = {s["id"] for s in series_list}
    deleted = []
    for d in sorted(cfg.trash.iterdir()) if cfg.trash.is_dir() else []:
        if d.is_dir() and "@" in d.name:
            sid = d.name.split("@", 1)[0]
            # 同名课程已重新导入时，旧回收站副本不能继续告诉客户端“已删除”。
            if sid not in active_ids and sid not in deleted:
                deleted.append(sid)

    h = hashlib.sha1()
    for s in series_list:
        h.update(f"{s['id']}={s['rev']}|".encode())
    for sid in deleted:
        h.update(f"del={sid}|".encode())
    snap = {
        "revision": h.hexdigest()[:16],
        "series": series_list,
        "deleted": deleted,
        "updatedAt": now(),
    }
    _CACHE["at"] = time.time()
    _CACHE["snap"] = snap
    return snap


def manifest(cfg, sid: str) -> dict:
    sd = series_dir(cfg, sid)
    series = load_series(cfg, sid)
    files = []
    for f in sorted(sd.rglob("*")):
        if not f.is_file() or f.name.endswith(".tmp"):
            continue
        rel = f.relative_to(sd).as_posix()
        stat = f.stat()
        files.append({"path": rel, "size": stat.st_size, "mtime": int(stat.st_mtime)})
    return {"id": sid, "rev": series.get("rev") or series_rev(refresh_series(cfg, series)),
            "files": files}


# ---------------------------------------------------------------- 导入课程包

def _package_file(root: Path, ref) -> Path | None:
    """只返回解析后仍位于课程包根目录内的本地文件。"""
    try:
        root = root.resolve()
        path = (root / str(ref)).resolve()
        path.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return None
    return path if path.is_file() else None


def _opened_path(fd: int) -> Path:
    if os.name == "nt":
        import ctypes
        import msvcrt
        get_path = ctypes.windll.kernel32.GetFinalPathNameByHandleW
        get_path.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                             ctypes.c_uint32, ctypes.c_uint32]
        get_path.restype = ctypes.c_uint32
        handle = msvcrt.get_osfhandle(fd)
        buf = ctypes.create_unicode_buffer(32768)
        length = get_path(handle, buf, len(buf), 0)
        if not length or length >= len(buf):
            raise OSError("无法验证已打开文件的路径")
        raw = buf.value
        if raw.startswith("\\\\?\\UNC\\"):
            raw = "\\\\" + raw[8:]
        elif raw.startswith("\\\\?\\"):
            raw = raw[4:]
        return Path(raw)
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


@contextmanager
def _package_open(root: Path, ref):
    path = _package_file(root, ref)
    if path is None:
        raise FileNotFoundError(str(ref))
    root = root.resolve()
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        try:
            _opened_path(fd).resolve().relative_to(root)
        except (OSError, RuntimeError, ValueError):
            try:
                path.resolve().relative_to(root)
                same_file = os.path.samefile(fd, path)
            except (OSError, RuntimeError, ValueError):
                same_file = False
            if not same_file:
                raise ValueError("课程包文件在验证后被替换到目录外") from None
        with os.fdopen(fd, "rb") as source:
            fd = -1
            yield source, path
    finally:
        if fd >= 0:
            os.close(fd)


def _ingest_package_media(sd: Path, root: Path, ref, prefix: str) -> tuple[Path, str]:
    with _package_open(root, ref) as (source, path):
        fd, tmp_name = tempfile.mkstemp(prefix=f".{prefix}.", dir=media_dir(sd))
        sha = hashlib.sha256()
        try:
            with os.fdopen(fd, "wb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    sha.update(chunk)
                    target.write(chunk)
            dst = media_dir(sd) / f"{prefix}.{sha.hexdigest()[:8]}{path.suffix.lower()}"
            if not dst.exists():
                os.replace(tmp_name, dst)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        _note_media(dst)
        return dst, f"media/{dst.name}"


def _import_subtitle_pack(sd: Path, root: Path, uid: str, p: dict, j: int,
                          v2: bool, track: dict | None = None):
    if not isinstance(p, dict):
        return None, track
    lrc_rel = str(p.get("file") or p.get("lrc") or "")
    if not lrc_rel:
        return None, track
    is_v2 = v2 or any(k in p for k in ("version", "sha256", "segmentation"))
    # v1 的 lrc 兜底包统一叫 main；v2 包的身份与元数据必须原样保留。
    pid = (str(p.get("id") or f"p{j}") if is_v2 else
           "main" if j == 1 else safe_id(p.get("id") or f"p{j}"))
    target = track or {"id": "t-audio", "kind": "audio", "url": "", "subtitles": []}
    if is_http_url(lrc_rel):
        pack = deepcopy(p)
        pack.update({"id": pid, "file": lrc_rel,
                     "version": int(p.get("version") or 1),
                     "segments": int(p.get("segments") or 0)})
        target.setdefault("lrc", lrc_rel)
        return pack, target

    try:
        with _package_open(root, lrc_rel) as (source, lrc_src):
            text = source.read().decode("utf-8-sig", errors="replace")
    except (OSError, ValueError):
        return None, track
    rows = parse_any(text, lrc_src.name)
    if not rows:
        return None, track
    tmp_unit = {"id": uid, "audio": [target]}
    imported = attach_subtitle(
        sd, tmp_unit, rows, pid=pid, label=p.get("label") or "英中对照",
        lang=p.get("lang") or "en", translation=p.get("translation") or "zh",
        source=p.get("source") or "import", version=int(p.get("version") or 1),
        segmentation=p.get("segmentation"), sha256=str(p.get("sha256") or "") or None)
    pack = {**deepcopy(p), **imported, "id": pid, "file": imported["file"]}
    if "lrc" in p:
        pack["lrc"] = pack["file"]
    return pack, tmp_unit["audio"][0]


def _put_subtitle_pack(track: dict, pack: dict) -> None:
    packs = track.setdefault("subtitles", [])
    for i, current in enumerate(packs):
        if current.get("id") == pack["id"]:
            packs[i] = pack
            return
    packs.append(pack)


def import_package(cfg, root: Path, course: dict) -> dict:
    """把一个 langstu/LRC Studio 课程包导入 data/courses/<sid>/。

    先在新建的 sid 目录里构建，任一步失败就整个目录回收，避免留下半成品系列。
    """
    if not isinstance(course, dict) or not course.get("title"):
        raise ValueError("不是合法的课程包（缺 title）")
    root = Path(root)
    sid = unique_sid(cfg, course.get("id") or course.get("title"))
    sd = series_dir(cfg, sid)
    ensure_layout(sd)
    try:
        return _import_package_into(cfg, root, course, sid, sd)
    except Exception:
        shutil.rmtree(sd, ignore_errors=True)
        invalidate()
        raise


def _import_package_into(cfg, root: Path, course: dict, sid: str, sd: Path) -> dict:
    series = {
        "schemaVersion": SCHEMA,
        "specVersion": "1.0",
        "kind": "series",
        "id": sid,
        "version": str(course.get("version") or "1.0.0"),
        "title": course.get("title") or sid,
        "subtitle": course.get("subtitle") or "",
        "lang": course.get("lang") or {"from": "en", "to": "zh"},
        "level": course.get("level") or "",
        "tags": course.get("tags") or [],
        "mediaKind": "audio",
        "cover": "",
        "source": course.get("source") or {"text": "导入", "license": ""},
        "media": course.get("media") or {},
        "groups": course.get("groups") or [],
        "units": [],
        "updatedAt": now(),
    }

    units = course.get("units") or []
    v2 = int(course.get("schemaVersion") or 1) >= 2
    if not units and course.get("content"):
        units = [{"id": "u001", "index": 1, "title": course.get("title"),
                  "content": course["content"]}]
    details = []

    for i, raw in enumerate(units, 1):
        raw_id = str(raw.get("id") or "")
        uid = (raw_id if re.match(r"^[a-z0-9][a-z0-9_-]*$", raw_id, re.I)
               else f"u{i:03d}")
        tracks: list[dict] = []
        max_dur = 0.0
        poster_rel = ""

        for t in raw.get("audio") or []:
            url = str(t.get("url") or "")
            kind = t.get("kind") or ("video" if Path(url).suffix.lower() in
                                     (".mp4", ".m4v", ".webm", ".mkv", ".mov") else "audio")
            remote = is_http_url(url)
            tid = safe_id(t.get("id") or ("t-video" if kind == "video" else "t-audio"))
            track = {
                "id": tid,
                "variant": t.get("variant") or ("video" if kind == "video" else "main"),
                "label": t.get("label") or ("讲解视频" if kind == "video" else "原声"),
                "kind": kind,
                "url": url,
                "mime": t.get("mime") or "",
                "size": int(t.get("size") or 0),
                "duration": float(t.get("duration") or 0),
                "poster": t.get("poster") or "",
            }
            if not remote and url:
                try:
                    dst, rel = _ingest_package_media(sd, root, url, tid)
                except (OSError, ValueError):
                    track["url"] = ""
                else:
                    track["url"] = rel
                    track["mime"] = mime_of(dst)
                    track["size"] = dst.stat().st_size
                    track["duration"] = float(probe_duration(dst) or track["duration"])
                    if kind == "video" and not track.get("poster"):
                        poster = media_dir(sd) / f"{tid}.poster.jpg"
                        if poster_of(dst, poster, track["duration"]):
                            track["poster"] = f"media/{poster.name}"
                    poster_rel = track.get("poster") or poster_rel
            max_dur = max(max_dur, float(track.get("duration") or 0))

            packs = t.get("subtitles") or ([{"id": "main", "file": t.get("lrc")}]
                                           if t.get("lrc") else [])
            for j, p in enumerate(packs, 1):
                if isinstance(p, dict):
                    pid = str(p.get("id") or f"p{j}")
                    current = next((x for x in track.get("subtitles") or []
                                    if x.get("id") == pid), None)
                    # Langstu 会为 track.lrc 追加一个无元数据的 main 兜底包；
                    # 它不能覆盖已经导入的同名 v2 包。
                    if (current and not any(k in p for k in
                                            ("version", "sha256", "segmentation")) and
                            any(k in current for k in ("version", "sha256", "segmentation"))):
                        continue
                pack, track = _import_subtitle_pack(sd, root, uid, p, j, v2, track)
                if pack is not None:
                    _put_subtitle_pack(track, pack)
            tracks.append(track)

        unit_packs = []
        for j, p in enumerate(raw.get("subtitles") or [], 1):
            audio_index = p.get("audioIndex") if isinstance(p, dict) else None
            owner = (tracks[audio_index] if isinstance(audio_index, int) and
                     0 <= audio_index < len(tracks) else None)
            pack, _ = _import_subtitle_pack(
                sd, root, uid, p, j, True,
                owner or {"id": "t-audio", "kind": "audio", "url": "", "subtitles": []})
            if pack is None:
                continue
            if owner is None:
                unit_packs.append(pack)
            else:
                _put_subtitle_pack(owner, pack)

        # 外链/本地视频（unit.video）
        video = raw.get("video") or {}
        remote_video = (isinstance(video, dict) and not video.get("provider") and
                        is_http_url(video.get("url")))
        if (isinstance(video, dict) and video.get("url") and not video.get("provider")
                and not remote_video):
            if not any(t.get("kind") == "video" for t in tracks):
                try:
                    dst, rel = _ingest_package_media(sd, root, video["url"], "t-video")
                except (OSError, ValueError):
                    pass
                else:
                    dur = float(probe_duration(dst) or 0)
                    track = {"id": "t-video", "variant": "video", "label": video.get("label") or "讲解视频",
                             "kind": "video", "url": rel, "mime": mime_of(dst),
                             "size": dst.stat().st_size, "duration": dur}
                    poster = media_dir(sd) / "t-video.poster.jpg"
                    if poster_of(dst, poster, dur):
                        track["poster"] = f"media/{poster.name}"
                    tracks.append(track)
                    max_dur = max(max_dur, dur)

        sentence_count = sum(int(p.get("segments") or 0)
                             for t in tracks for p in (t.get("subtitles") or []))
        sentence_count += sum(int(p.get("segments") or 0) for p in unit_packs)
        content = empty_content(uid, raw.get("title") or uid)
        # langstu 导入器可能已经把远程 contentRef 取回来并内联在这里；
        # 本地 course.json 仍走原来的 contentRef 分支。
        inline = raw.get("content")
        if isinstance(inline, dict):
            for k in ("lead", "text", "words", "phrases", "grammar",
                      "patterns", "exercises", "questions",
                      "translation", "quiz", "subtitle"):
                if k in inline:
                    content[k] = inline[k]
        ref = raw.get("contentRef") or ""
        if ref and not isinstance(inline, dict) and not is_http_url(ref):
            try:
                with _package_open(root, ref) as (source, _):
                    loaded = json.loads(source.read().decode("utf-8-sig"))
            except (OSError, ValueError):
                loaded = None
            if isinstance(loaded, dict):
                for k in ("lead", "text", "words", "phrases", "grammar",
                          "patterns", "exercises", "questions",
                          "translation", "quiz", "subtitle"):
                    if k in loaded:
                        content[k] = loaded[k]
        content["unitId"] = uid
        content["title"] = raw.get("title") or content.get("title") or uid
        meta = content.get("_meta") if isinstance(content.get("_meta"), dict) else {}
        meta.update({
            "backend": "import",
            "generatedAt": datetime.now().date().isoformat(),
            "sentenceCount": int(raw.get("sentenceCount") or sentence_count),
        })
        content["_meta"] = meta
        write_json(content_dir(sd) / f"{uid}.json", content)

        external_video = video if isinstance(video, dict) and (video.get("provider") or remote_video) else None
        has_audio = any((t.get("kind") or "audio") == "audio" for t in tracks)
        has_video = any(t.get("kind") == "video" for t in tracks) or bool(external_video)
        unit = {
            "schemaVersion": SCHEMA,
            "kind": "lingua-episode",
            "id": uid,
            "seriesId": sid,
            "index": i,
            "title": raw.get("title") or uid,
            "lessonLabel": raw.get("lessonLabel") or "",
            "mediaKind": ("mixed" if has_audio and has_video
                          else "video" if has_video
                          else "audio"),
            "duration": round(max_dur or float(raw.get("duration") or 0), 3),
            "poster": poster_rel,
            "audio": tracks,
            "video": external_video,
            "contentRef": f"content/{uid}.json",
            "summary": raw.get("summary") or "",
            "sentenceCount": int(raw.get("sentenceCount") or sentence_count),
            "counts": content_counts(content),
            "updatedAt": now(),
        }
        if not unit["video"]:
            unit.pop("video")
        if unit_packs:
            unit["subtitles"] = unit_packs
        unit["rev"] = unit_rev(unit, load_content(cfg, sid, unit))
        write_json(episodes_dir(sd) / f"{uid}.json", unit)
        details.append(unit)
        series["units"].append(unit_summary(cfg, sid, unit))

    if not series["units"]:
        raise ValueError("课程包里没有可导入的单元")

    kinds = {u.get("mediaKind") for u in series["units"]}
    series["mediaKind"] = ("mixed" if "mixed" in kinds or
                           ("audio" in kinds and "video" in kinds)
                           else "video" if "video" in kinds else "audio")
    if not series["groups"]:
        series["groups"] = [{"id": "all", "title": "全部",
                             "range": [1, len(series["units"])]}]
    series["delivery"] = delivery_of_units(details)
    _write_series(cfg, series)
    return load_series(cfg, sid)
