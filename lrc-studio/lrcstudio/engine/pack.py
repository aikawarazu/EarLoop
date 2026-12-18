"""课程包：把「音频/视频 + 时间轴 + 元数据」组装成 langstu 兼容的目录或 zip。

关键约束（来自 langstu 官方 course-package-spec）：
  - schemaVersion = 1，kind ∈ {series, single}
  - units[].audio[] 至少一条；本地视频作为 kind:video 的扩展轨
  - contentRef → langstu 的 lead/text/words/phrases/... 结构
  - index.json 的 albums[].kind 与 course.kind 一致

Lingua 扩展字段（kind/poster/duration/mediaKind）langstu 会忽略，不破坏校验。
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
import zipfile
from datetime import date
from pathlib import Path

from .align import ffmpeg_bin, run
from .lrc import Sentence, to_lrc

LICENSE = ("素材由使用者自备，请自行确认版权；本工具只做本地转写与时间轴生成，"
           "不上传任何音频")
AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma")
VIDEO_EXTS = (".mp4", ".m4v", ".webm", ".mkv", ".mov")
CONTENT_BLOCKS = ("lead", "text", "words", "phrases", "grammar", "patterns",
                  "exercises", "questions", "translation", "quiz")


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def safe_id(raw: str) -> str:
    """langstu 要求 ^[a-z0-9][a-z0-9_-]*$；同时避免 Windows 非法路径字符。"""
    s = re.sub(r"[^0-9a-zA-Z_-]+", "-", (raw or "").strip())
    s = re.sub(r"-{2,}", "-", s).strip("-").lower()
    if not s or not s[0].isalnum():
        s = "p" + s
    return s[:64] or "studio"


def hhmm(seconds: float) -> str:
    sec = max(0, int(seconds))
    return f"{sec // 60}:{sec % 60:02d}"


def mime_of(path: Path) -> str:
    ext = path.suffix.lower()
    known = {
        ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav",
        ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg",
        ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
        ".mkv": "video/x-matroska", ".mov": "video/quicktime",
    }
    return known.get(ext) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def to_mp3(src: Path, dst: Path) -> None:
    """把任意音频容器统一成 mp3（语音内容 128k 足够）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = run([ffmpeg_bin(), "-y", "-i", str(src), "-vn", "-c:a", "libmp3lame",
             "-b:a", "128k", "-ar", "44100", str(dst)])
    if r.returncode != 0 or not dst.is_file():
        raise RuntimeError(f"转 mp3 失败：{src.name}\n{r.stderr[-300:]}")


def poster_of(video: Path, dst: Path, duration: float = 0) -> bool:
    """抽一帧做封面；失败不阻断打包。"""
    at = 1.0 if duration <= 0 else min(1.0, max(0.0, duration / 10))
    for ts in (at, 0):
        try:
            r = run([ffmpeg_bin(), "-y", "-ss", f"{ts:.2f}", "-i", str(video),
                     "-frames:v", "1", "-q:v", "3", str(dst)])
        except Exception:
            return False
        if r.returncode == 0 and dst.is_file() and dst.stat().st_size:
            return True
    dst.unlink(missing_ok=True)
    return False


def empty_content(uid: str, title: str) -> dict:
    return {
        "schemaVersion": 1,
        "unitId": uid,
        "title": title,
        "subtitle": "",
        "lead": {"question": "", "warmup": "", "goals": [], "summary": "", "tips": ""},
        "text": [],
        "words": [],
        "phrases": [],
        "grammar": [],
        "patterns": [],
        "exercises": [],
        "questions": [],
        "translation": "",
        "quiz": [],
    }


def merge_content(base: dict, extra: dict | None) -> dict:
    if not extra:
        return base
    for key, value in extra.items():
        if key == "lead" and isinstance(value, dict) and isinstance(base.get("lead"), dict):
            base["lead"].update(value)
        elif key in CONTENT_BLOCKS or key in ("subtitle", "unitId", "title", "schemaVersion"):
            base[key] = value
    return base


def content_counts(content: dict) -> dict:
    return {
        "w": len(content.get("words") or []),
        "ph": len(content.get("phrases") or []),
        "g": len(content.get("grammar") or []),
        "p": len(content.get("patterns") or []),
        "ex": len(content.get("exercises") or []),
        "q": len(content.get("questions") or []),
        "qz": len(content.get("quiz") or []),
        "hasLead": bool(isinstance(content.get("lead"), dict) and
                        any(v for v in content["lead"].values())),
        "hasText": bool(content.get("text")),
        # 逐句译文与中文摘要是两回事：学习页字幕只看逐句 zh。
        "hasZh": any(str(line.get("zh") or "").strip()
                     for block in (content.get("text") or []) if isinstance(block, dict)
                     for line in (block.get("lines") or []) if isinstance(line, dict)),
        "hasZhSummary": bool(str(content.get("translation") or "").strip()),
    }


def _lang_label(lessons: list[int] | None) -> str:
    if not lessons:
        return ""
    if len(lessons) == 1:
        return f"Lesson {lessons[0]}"
    return "Lesson " + " & ".join(str(x) for x in lessons)


def build_pack(units: list[dict], meta: dict, out, on_progress=None) -> dict:
    """生成课程包目录。

    units: [{
        "audio": Path|None, "video": Path|None, "poster": Path|None,
        "title": str, "sentences": [Sentence], "duration": float,
        "content": dict|None, "external_video": dict|None, "lessons": [int]|None
    }]
    meta:  {"id","title","subtitle","lang_from","lang_to","backend","notes",
            "level","tags","license","source","media","lesson_video_map"}
    """
    out = Path(out)
    media, subs, content_dir = out / "media", out / "subtitles", out / "content"
    for d in (media, subs, content_dir):
        d.mkdir(parents=True, exist_ok=True)

    course_id = safe_id(meta.get("id") or meta.get("title") or "studio")
    backend = meta.get("backend") or "srt"
    built: list[dict] = []
    total = max(1, len(units))

    for i, u in enumerate(units, 1):
        uid = f"u{i:03d}"
        audio = Path(u["audio"]) if u.get("audio") else None
        video = Path(u["video"]) if u.get("video") else None
        has_audio = bool(audio and audio.is_file())
        has_video = bool(video and video.is_file())
        if not has_audio and not has_video:
            continue

        label = f"{(i - 1) / total * 100:.1f}"
        if on_progress:
            name = (video if has_video else audio).name
            on_progress(float(label), f"处理 {name}")

        tracks: list[dict] = []
        duration = float(u.get("duration") or 0)

        if has_audio:
            dst_audio = media / f"{uid}.mp3"
            if audio.suffix.lower() == ".mp3":
                shutil.copy2(audio, dst_audio)
            else:
                to_mp3(audio, dst_audio)
            sentences: list[Sentence] = u.get("sentences") or []
            lrc_rel = ""
            if sentences:
                lrc_path = subs / f"{uid}.lrc"
                lrc_path.write_text(to_lrc(sentences), encoding="utf-8")
                lrc_rel = f"subtitles/{uid}.lrc"
            audio_track = {
                "id": f"t-audio",
                "variant": "main",
                "label": "原声",
                "kind": "audio",
                "url": f"media/{uid}.mp3",
                "mime": "audio/mpeg",
                "size": dst_audio.stat().st_size,
                "duration": duration,
                **({"lrc": lrc_rel} if lrc_rel else {}),
            }
            if lrc_rel and (u.get("subtitles") or u.get("segmentation") is not None):
                packs = []
                for raw_pack in u.get("subtitles") or []:
                    pack = dict(raw_pack)
                    pack.setdefault("file", lrc_rel)
                    if u.get("segmentation") is not None:
                        pack.setdefault("segmentation", u["segmentation"])
                    packs.append(pack)
                if not packs:
                    packs = [{
                        "id": "main", "label": "原声", "file": lrc_rel,
                        "version": 1,
                        "sha256": hashlib.sha256(lrc_path.read_bytes()).hexdigest(),
                        "segmentation": u.get("segmentation") or {"mode": "auto"},
                    }]
                audio_track["subtitles"] = packs
            tracks.append(audio_track)
        else:
            sentences = []

        if has_video:
            dst_video = media / f"{uid}{video.suffix.lower()}"
            shutil.copy2(video, dst_video)
            poster = u.get("poster")
            poster_rel = ""
            if poster and Path(poster).is_file():
                dst_poster = media / f"{uid}.poster{Path(poster).suffix.lower()}"
                shutil.copy2(poster, dst_poster)
                poster_rel = f"media/{dst_poster.name}"
            elif poster_of(dst_video, media / f"{uid}.poster.jpg", duration):
                poster_rel = f"media/{uid}.poster.jpg"
            tracks.append({
                "id": f"t-video",
                "variant": "video",
                "label": "讲解视频",
                "kind": "video",
                "url": f"media/{dst_video.name}",
                "mime": mime_of(dst_video),
                "size": dst_video.stat().st_size,
                "duration": duration,
                **({"poster": poster_rel} if poster_rel else {}),
            })

        title = (u.get("title") or (audio or video).stem)[:80]
        content = empty_content(uid, title)
        merge_content(content, u.get("content"))
        content["_meta"] = {
            "durationMs": int(duration * 1000),
            "sourceFile": (video if has_video else audio).name,
            "backend": backend,
            "generatedAt": date.today().isoformat(),
            "sentenceCount": len(sentences),
            "tracks": [{"kind": t["kind"], "url": t["url"]} for t in tracks],
        }
        _write_json(content_dir / f"{uid}.json", content)

        lessons = u.get("lessons")
        unit = {
            "id": uid,
            "index": i,
            "title": title,
            "lessons": lessons or [i],
            "lessonLabel": _lang_label(lessons),
            "audio": tracks,
            "contentRef": f"content/{uid}.json",
            "counts": content_counts(content),
            "duration": duration,
            "sentenceCount": len(sentences),
            "mediaKind": ("mixed" if has_audio and has_video
                          else "video" if has_video else "audio"),
        }
        if u.get("group"):
            unit["group"] = u["group"]
        if u.get("external_video"):
            unit["video"] = u["external_video"]
        built.append(unit)

    if not built:
        raise RuntimeError("没有可打包的音频或视频")

    kind = "single" if len(built) == 1 else "series"
    meta_source = dict(meta.get("source") or {})
    source = {
        "text": meta_source.get("text") or f"LRC Studio 本地制作（{backend}）",
        "audio": meta_source.get("audio") or "包内 media/ 相对路径（离线）",
        "video": meta_source.get("video") or ("包内 media/ 本地视频 + 可选外链" if any(
            t["kind"] == "video" for u in built for t in u["audio"]) else ""),
        "notes": meta_source.get("notes") or meta.get("notes") or
                 f"由 LRC Studio 本地生成（后端 {backend}）；音频、视频与 LRC 都在包内。",
        "license": meta_source.get("license") or meta.get("license") or LICENSE,
        "homepage": meta_source.get("homepage") or "",
    }
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [x.strip() for x in re.split(r"[,，]", tags) if x.strip()]
    course = {
        "schemaVersion": 2 if any(
            track.get("subtitles") for unit in built for track in unit.get("audio") or []
        ) else 1,
        "specVersion": "1.0",
        "version": str(meta.get("version") or "1.0.0"),
        "id": course_id,
        "kind": kind,
        "title": meta.get("title") or "未命名课程",
        "subtitle": meta.get("subtitle") or f"LRC Studio · {backend}",
        "lang": {"from": meta.get("lang_from") or "auto",
                 "to": meta.get("lang_to") or "zh"},
        "level": meta.get("level") or "",
        "tags": list(dict.fromkeys(tags + ["LRC Studio", "逐句", backend])),
        "source": source,
        "groups": meta.get("groups") or [
            {"id": "all", "title": "全部", "range": [1, len(built)]}],
        "units": built,
    }
    if meta.get("media"):
        course["media"] = meta["media"]
    if meta.get("lesson_video_map"):
        course["media"] = {**(course.get("media") or {}),
                           "lessonVideoMap": meta["lesson_video_map"]}
    _write_json(out / "course.json", course)

    pkg_bytes = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    _write_json(out / "index.json", {
        "schemaVersion": 1,
        "specVersion": "1.0",
        "type": "source-site",
        "id": f"{course_id}-packs",
        "name": course["title"],
        "license": source["license"],
        "albums": [{
            "id": course_id,
            "title": course["title"],
            "subtitle": course.get("subtitle") or "",
            "kind": kind,
            "unitCount": len(built),
            "subtitleTracks": sum(1 for u in built for t in u["audio"] if t.get("lrc")),
            "videoTracks": sum(1 for u in built for t in u["audio"] if t.get("kind") == "video"),
            "timeline": "lrc",
            "version": course["version"],
            "url": "course.json",
            "bytes": {"pkg": pkg_bytes},
        }],
    })
    return course


def _is_remote(url: str) -> bool:
    return url.startswith(("http://", "https://", "idb:"))


def verify_pack(out) -> dict:
    """导出前体检：结构、langstu 校验、文件存在性、视频/字幕完整性。"""
    out = Path(out)
    errors: list[str] = []
    warnings: list[str] = []
    course_file = out / "course.json"
    if not course_file.is_file():
        return {"ok": False, "errors": [f"缺少 {course_file}"], "warnings": [],
                "units": 0, "tracks": 0, "subtitles": 0, "videos": 0, "kind": ""}

    try:
        course = json.loads(course_file.read_text(encoding="utf-8-sig"))
    except Exception as e:
        return {"ok": False, "errors": [f"course.json 解析失败：{e}"], "warnings": [],
                "units": 0, "tracks": 0, "subtitles": 0, "videos": 0, "kind": ""}

    kind = course.get("kind") or ""
    if course.get("schemaVersion") not in (1, 2):
        errors.append("schemaVersion 必须为 1 或 2")
    if kind not in ("series", "single"):
        errors.append('kind 必须是 "series" 或 "single"')
    if not course.get("id") or not re.match(r"^[a-z0-9][a-z0-9_-]*$", str(course["id"]), re.I):
        errors.append("id 缺失或不符合 langstu 规则")
    if not course.get("title"):
        errors.append("缺少 title")

    units = course.get("units") or []
    if not units:
        errors.append("units 为空")

    seen: set[str] = set()
    for u in units:
        uid = u.get("id") or "<无 id>"
        if uid in seen:
            errors.append(f"重复单元 id：{uid}")
        seen.add(uid)

        tracks = u.get("audio") or []
        if not tracks and not u.get("video"):
            errors.append(f"{uid}：没有音轨，也没有外链视频")

        for t in tracks:
            tkind = t.get("kind") or "audio"
            url = t.get("url") or ""
            if not url:
                errors.append(f"{uid}：轨道 url 为空")
            elif not _is_remote(url) and not (out / url).exists():
                errors.append(f"{uid}：轨道文件不存在 {url}")
            lrc = t.get("lrc") or ""
            if tkind == "audio":
                if lrc and not _is_remote(lrc) and not (out / lrc).exists():
                    errors.append(f"{uid}：字幕文件不存在 {lrc}")
                elif not lrc:
                    warnings.append(f"{uid}：没有 LRC，逐句功能不可用")
            if tkind == "video":
                poster = t.get("poster") or ""
                if poster and not _is_remote(poster) and not (out / poster).exists():
                    warnings.append(f"{uid}：视频封面不存在 {poster}")
                elif not poster:
                    warnings.append(f"{uid}：视频没有封面")

        ref = u.get("contentRef") or ""
        if ref and not _is_remote(ref) and not (out / ref).exists():
            errors.append(f"{uid}：讲义文件不存在 {ref}")
        elif ref and not _is_remote(ref):
            try:
                content = json.loads((out / ref).read_text(encoding="utf-8-sig"))
                if not any(content.get(k) for k in CONTENT_BLOCKS):
                    warnings.append(f"{uid}：讲义只有元信息，正文/词表为空")
                counts = u.get("counts") or {}
                real = content_counts(content)
                if counts and any(counts.get(k) != real.get(k) for k in ("w", "ph", "g", "q", "qz")):
                    warnings.append(f"{uid}：counts 与讲义不一致")
            except Exception as e:
                errors.append(f"{uid}：讲义解析失败：{e}")

    index_file = out / "index.json"
    if not index_file.is_file():
        errors.append("缺少 index.json")
    else:
        try:
            index = json.loads(index_file.read_text(encoding="utf-8-sig"))
            albums = index.get("albums") or []
            if not albums:
                errors.append("index.json 没有 albums")
            elif albums[0].get("kind") not in ("series", "single"):
                errors.append("index.json albums[].kind 必须是 series 或 single")
        except Exception as e:
            errors.append(f"index.json 解析失败：{e}")

    tracks = [t for u in units for t in (u.get("audio") or [])]
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "kind": kind,
        "units": len(units),
        "tracks": len(tracks),
        "subtitles": sum(1 for t in tracks if t.get("lrc")),
        "videos": sum(1 for t in tracks if (t.get("kind") or "audio") == "video"),
    }


def zip_pack(out, target, with_media: bool = True) -> Path:
    out, target = Path(out), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    files = []
    for f in sorted(out.rglob("*")):
        if not f.is_file() or f.resolve() == target.resolve() or f.suffix == ".zip":
            continue
        rel = f.relative_to(out)
        if rel.parts[0] in ("incoming", "_work"):
            continue
        if not with_media and rel.parts[0] == "media":
            continue
        files.append(f)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(out).as_posix())
    return target
