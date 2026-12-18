#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lingua 课程包生成器（离线 CLI，不进 App）。

产出与 NCE1 完全相同的 schemaVersion:1 课程包契约，App 可直接导入：
  course.json          课程包（units[].audio[].url 可以是 https 外链，也可以是包内相对路径）
  index.json           资源站清单（放到任意静态托管即可得到一个可填进 App 的链接）
  content/<uid>.json   每集讲义（标题 / 简介 / 时长 / 发布日期 / 官方链接）
  media/               可选：离线音频，由用户自备
  subtitles/           可选：离线 LRC 字幕，与音频同名

子命令：
  fetch   --out DIR                      从 iTunes Podcast API 抓 Coffee Break English 元数据
  build   --out DIR [--offline]          生成课程包（默认外链版；--offline 用包内文件）
  demo    --out DIR --audio MP3 --lrc LRC  用自备素材做一个完全离线、可立即验证的 1 课包
  lrc     --dir DIR --unit UID --from FILE [--url URL]  把 SRT/VTT/LRC 时间轴加入课程包
  verify  --dir DIR [--probe N]          校验结构与字幕轨数，可抽查外链音频可达性
  zip     --dir DIR --out FILE           打包成 App 可导入的 zip

外链版默认没有字幕时间轴：官方播客不提供字幕轨，course.json 的 lrc 为空，
因此只能整课播放 / 按课切换 / 整课与列表循环，不能逐句。要逐句需自备对齐好的
SRT/VTT/LRC，用 lrc 子命令加入并重新打包（或放 subtitles/ 后 --offline 重建）。

示例：
  python build_pack.py fetch --out OUT
  python build_pack.py build --out OUT
  python build_pack.py lrc --dir OUT --unit cbe001 --from ep1.srt
  python build_pack.py verify --dir OUT --probe 3
  python build_pack.py zip --dir OUT --out OUT/coffee-break-english.zip
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

ITUNES_LOOKUP = "https://itunes.apple.com/lookup?id={show}&entity=podcastEpisode&limit={limit}"
DEFAULT_SHOW_ID = "1500388439"          # Learn English with Coffee Break English
COURSE_ID = "cbe"
COURSE_TITLE = "Coffee Break English"
COURSE_SUBTITLE = "Learn English with Coffee Break English"
LICENSE = "音频版权归 Coffee Break Languages / Radio Lingua Ltd，仅供个人学习；资源包不自托管、不再分发音频本体"
AUDIO_NOTE = "sphinx.acast.com（官方播客音频外链，不自托管）"
HOMEPAGE = "https://coffeebreaklanguages.com/"
DEMO_NOTES = "演示包使用仓库测试素材验证离线导入链路，不是官方课程内容。"
OFFLINE_NOTES = "音频与 LRC 均来自包内 media/ 与 subtitles/，可完全离线逐句播放。"
EXTERNAL_NOTES = (
    "元数据来自 Apple iTunes Podcast API；音频按官方播客外链引用，资源包不含音频本体。"
    "官方播客没有字幕轨（iTunes closedCaptioning=none），因此 units[].audio[].lrc 为空："
    "本包只能整课泛听、按课切换、整课/列表循环，不支持逐句字幕、按句切曲、单句循环。"
    "若已有对齐好的 SRT/VTT/LRC，用 lrc 子命令加入后重新 zip；自备音频放进 media/ 再用 --offline 重建可完全离线。"
)

AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".wav")


# --------------------------------------------------------------------------- 工具

def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def clean_text(raw: str) -> str:
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", txt).strip()


def is_remote(url: str) -> bool:
    return url.startswith(("http://", "https://", "file://"))


def hhmm(ms: int) -> str:
    sec = max(0, int(ms)) // 1000
    return f"{sec // 60}:{sec % 60:02d}"


def find_local(folder: Path, uid: str, exts) -> str:
    # 1) 精确同名：cbe001.mp3
    for ext in exts:
        f = folder / f"{uid}{ext}"
        if f.exists() and f.stat().st_size > 0:
            return f"{folder.name}/{f.name}"
    # 2) 以单元 id 开头，方便用户保留原始文件名：cbe001-6-alternatives.mp3
    for f in sorted(folder.iterdir()):
        if f.is_file() and f.name.startswith(uid) and f.suffix.lower() in exts and f.stat().st_size > 0:
            return f"{folder.name}/{f.name}"
    return ""


def unit_id(i: int) -> str:
    return f"{COURSE_ID}{i:03d}"


# --------------------------------------------------------------------------- fetch

def fetch_episodes(show_id: str, limit: int) -> list[dict]:
    url = ITUNES_LOOKUP.format(show=show_id, limit=limit)
    req = urllib.request.Request(url, headers={"User-Agent": "LinguaCoursePack/1.0"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        data = json.load(resp)
    eps = [x for x in data.get("results", []) if x.get("wrapperType") == "podcastEpisode"]
    eps.sort(key=lambda e: e.get("releaseDate", ""))
    return eps


def cmd_fetch(args) -> int:
    out = Path(args.out)
    eps = fetch_episodes(args.show_id, args.limit)
    if not eps:
        print("没有取到剧集，请检查网络或 show id", file=sys.stderr)
        return 1
    write_json(out / "episodes.json", eps)
    print(f"已保存 {len(eps)} 集元数据 -> {out / 'episodes.json'}")
    return 0


# --------------------------------------------------------------------------- build

def build_course(episodes: list[dict], out: Path, offline: bool, demo: bool,
                 demo_audio: str | None, demo_lrc: str | None) -> dict:
    content_dir = out / "content"
    media_dir = out / "media"
    subs_dir = out / "subtitles"
    content_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)
    subs_dir.mkdir(parents=True, exist_ok=True)

    if demo:
        src_audio = Path(demo_audio) if demo_audio else None
        src_lrc = Path(demo_lrc) if demo_lrc else None
        if src_audio and src_audio.exists():
            (media_dir / "cbe001.mp3").write_bytes(src_audio.read_bytes())
        if src_lrc and src_lrc.exists():
            (subs_dir / "cbe001.lrc").write_bytes(src_lrc.read_bytes())
        episodes = [{
            "trackName": "离线导入演示课（样例音频，非 Coffee Break English 内容）",
            "trackTimeMillis": 30000,
            "releaseDate": "",
            "description": "用于验证「导入课程包 → 本地音频 + LRC → 逐句播放」链路。把 media/cbe001.mp3 换成你自己的音频即可。",
            "episodeUrl": "",
            "trackViewUrl": "",
            "artworkUrl160": "",
        }]

    units = []
    for i, ep in enumerate(episodes, 1):
        uid = unit_id(i)
        title = clean_text(ep.get("trackName") or f"Episode {i}")
        duration_ms = int(ep.get("trackTimeMillis") or 0)
        published = (ep.get("releaseDate") or "")[:10]
        description = clean_text(ep.get("description") or ep.get("shortDescription") or "")
        episode_url = ep.get("episodeUrl") or ep.get("previewUrl") or ""
        official = ep.get("trackViewUrl") or ""
        artwork = ep.get("artworkUrl160") or ep.get("artworkUrl600") or ""

        if offline or demo:
            audio_url = find_local(media_dir, uid, AUDIO_EXTS)
            lrc_url = find_local(subs_dir, uid, (".lrc", ".srt", ".vtt"))
        else:
            audio_url = episode_url
            lrc_url = ""

        lesson_label = f"{published} · {hhmm(duration_ms)}" if published else hhmm(duration_ms)
        units.append({
            "id": uid,
            "index": i,
            "title": title,
            "lessons": [i],
            "lessonLabel": lesson_label,
            "audio": [{
                "variant": "main",
                "label": "原声",
                "url": audio_url,
                "lrc": lrc_url,
            }],
            "contentRef": f"content/{uid}.json",
            "counts": {"w": 0, "ph": 0, "g": 0, "p": 0, "ex": 0, "q": 0, "qz": 0},
        })

        write_json(content_dir / f"{uid}.json", {
            "unitId": uid,
            "title": title,
            "publishedAt": published,
            "durationMs": duration_ms,
            "description": description,
            "officialUrl": official,
            "artwork": artwork,
            "audioUrl": audio_url,
            "subtitleUrl": lrc_url,
        })

    subtitle_tracks = sum(1 for u in units for t in u["audio"] if t.get("lrc"))
    title = "Lingua 离线导入演示" if demo else COURSE_TITLE
    subtitle = "离线包 · 1 课" if demo else COURSE_SUBTITLE
    course = {
        "schemaVersion": 1,
        "specVersion": "1.0",
        "version": "1.0.0",
        "id": "cbe-demo" if demo else COURSE_ID,
        "kind": "series",
        "title": title,
        "subtitle": subtitle,
        "lang": {"from": "en", "to": "zh"},
        "level": "A2-B2",
        "tags": ["英语", "播客", "Coffee Break English"],
        "source": {
            "text": "iTunes Podcast API / Coffee Break Languages",
            "audio": "包内 media/ 相对路径（离线）" if (offline or demo) else AUDIO_NOTE,
            "notes": DEMO_NOTES if demo else (OFFLINE_NOTES if offline else EXTERNAL_NOTES),
            "license": LICENSE,
            "homepage": HOMEPAGE,
        },
        "groups": [{
            "id": "all",
            "title": "全部剧集" if not demo else "演示",
            "range": [1, len(units)],
        }],
        "units": units,
    }
    write_json(out / "course.json", course)

    index = {
        "schemaVersion": 1,
        "specVersion": "1.0",
        "type": "source-site",
        "id": "lingua-course-packs",
        "name": "Lingua 课程包",
        "license": LICENSE,
        "albums": [{
            "id": course["id"],
            "title": title,
            "subtitle": subtitle,
            "kind": "series",
            "level": "A2-B2",
            "unitCount": len(units),
            "subtitleTracks": subtitle_tracks,
            "timeline": "lrc" if subtitle_tracks else "none",
            "version": "1.0.0",
            "url": "course.json",
            "bytes": {
                "pkg": (out / "course.json").stat().st_size,
                "content": sum(f.stat().st_size for f in content_dir.glob("*.json")),
                "audio": sum(f.stat().st_size for f in media_dir.iterdir() if f.is_file()),
            },
        }],
    }
    write_json(out / "index.json", index)
    return course


def cmd_build(args) -> int:
    out = Path(args.out)
    episodes_path = Path(args.episodes) if args.episodes else out / "episodes.json"
    if not episodes_path.exists():
        print(f"找不到元数据 {episodes_path}，先运行 fetch", file=sys.stderr)
        return 1
    episodes = read_json(episodes_path)
    course = build_course(episodes, out, args.offline, False, None, None)
    print(f"生成 {len(course['units'])} 单元 -> {out / 'course.json'}"
          f"（{'离线包' if args.offline else '外链版'}）")
    return 0


def cmd_demo(args) -> int:
    out = Path(args.out)
    course = build_course([], out, True, True, args.audio, args.lrc)
    print(f"生成离线演示包 {len(course['units'])} 单元 -> {out / 'course.json'}")
    return 0


# --------------------------------------------------------------------------- 时间轴制品

SRT_TIME = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})"
)
VTT_TIME = re.compile(
    r"(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2})[.,](\d{1,3})"
)


def to_lrc(src: Path) -> str:
    """SRT / WebVTT -> App 使用的 [mm:ss.xx]文本（可用 | 分双语）；LRC 原样返回。"""
    raw = src.read_text(encoding="utf-8-sig")
    if src.suffix.lower() == ".lrc":
        return raw.rstrip() + "\n"
    lines = raw.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = SRT_TIME.search(lines[i]) or VTT_TIME.search(lines[i])
        if not m:
            i += 1
            continue
        g = m.groups()
        if len(g) == 8:
            total_ms = (int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2])) * 1000 \
                + int(g[3].ljust(3, "0")[:3])
        else:
            total_ms = (int(g[0]) * 60 + int(g[1])) * 1000 \
                + int(g[2].ljust(3, "0")[:3])
        j = i + 1
        buf = []
        while j < len(lines) and lines[j].strip():
            buf.append(clean_text(lines[j]))
            j += 1
        text = " ".join(x for x in buf if x).strip()
        if text:
            minutes, rest = divmod(total_ms, 60_000)
            seconds, ms = divmod(rest, 1000)
            out.append(f"[{minutes:02d}:{seconds:02d}.{ms // 10:02d}]{text}")
        i = j
    return "\n".join(out) + ("\n" if out else "")


def cmd_lrc(args) -> int:
    """把用户自备的对齐字幕加入课程包，并回写 course.json / content/*.json。"""
    out = Path(args.dir)
    src = Path(args.src)
    course_file = out / "course.json"
    if not src.is_file() or not course_file.is_file():
        print("找不到字幕源或 course.json", file=sys.stderr)
        return 1
    course = read_json(course_file)
    unit = next((u for u in (course.get("units") or []) if u.get("id") == args.unit), None)
    if unit is None:
        print(f"找不到单元 {args.unit}", file=sys.stderr)
        return 1
    text = to_lrc(src)
    count = len([l for l in text.splitlines() if l.startswith("[")])
    if count == 0:
        print("字幕源里没有解析到时间轴（需要 SRT / WebVTT / LRC）", file=sys.stderr)
        return 1
    rel = f"subtitles/{args.unit}.lrc"
    dst = out / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")
    ref = (args.url or "").strip() or rel
    for t in (unit.get("audio") or []):
        t["lrc"] = ref
    write_json(course_file, course)
    content_file = out / "content" / f"{args.unit}.json"
    if content_file.is_file():
        content = read_json(content_file)
        content["subtitleUrl"] = ref
        write_json(content_file, content)
    print(f"已写入 {dst}（{count} 句），course.json 已指向 {ref}")
    if ref == rel:
        print("提示：包内相对路径请用 zip 本地导入；若走 URL 导入，请加 --url 填资源站上的绝对 LRC 地址")
    print("重新 zip 后导入 App，即可逐句播放 / 按句切曲 / 单句循环")
    return 0


# --------------------------------------------------------------------------- verify

def cmd_verify(args) -> int:
    out = Path(args.dir)
    course_file = out / "course.json"
    if not course_file.exists():
        print(f"缺少 {course_file}", file=sys.stderr)
        return 1
    course = read_json(course_file)
    errors = []
    if course.get("schemaVersion") != 1:
        errors.append("schemaVersion 必须为 1")
    if not course.get("id") or not course.get("title"):
        errors.append("缺少 id / title")
    units = course.get("units") or []
    if not units:
        errors.append("units 为空")
    seen = set()
    for u in units:
        uid = u.get("id") or "<无 id>"
        if uid in seen:
            errors.append(f"重复单元 id: {uid}")
        seen.add(uid)
        tracks = u.get("audio") or []
        if not tracks:
            errors.append(f"{uid}: 没有音轨")
        for t in tracks:
            url = t.get("url") or ""
            if not url:
                errors.append(f"{uid}: 音轨 url 为空（离线包请把音频放进 media/）")
            elif not is_remote(url) and not (out / url).exists():
                errors.append(f"{uid}: 本地文件不存在 {url}")
            lrc = t.get("lrc") or ""
            if lrc and not is_remote(lrc) and not (out / lrc).exists():
                errors.append(f"{uid}: 字幕文件不存在 {lrc}")
        ref = u.get("contentRef") or ""
        if ref and not is_remote(ref) and not (out / ref).exists():
            errors.append(f"{uid}: 讲义文件不存在 {ref}")
    if not (out / "index.json").exists():
        errors.append("缺少 index.json")

    tracks = [t for u in units for t in (u.get("audio") or [])]
    subtitle_tracks = sum(1 for t in tracks if (t.get("lrc") or ""))
    local_audio = sum(1 for t in tracks if (t.get("url") or "") and not is_remote(t["url"]))
    print(f"units={len(units)} audioTracks={len(tracks)} localAudio={local_audio} "
          f"subtitleTracks={subtitle_tracks} errors={len(errors)}")
    if not subtitle_tracks:
        print("  i 该课程包没有 LRC 时间轴：仅整课播放 / 按课切换，逐句功能不可用")
    probe = getattr(args, "probe", 0)
    if probe > 0:
        urls = [t["url"] for t in tracks if is_remote(t.get("url") or "")][:probe]
        ok = 0
        for u in urls:
            try:
                req = urllib.request.Request(
                    u, headers={"User-Agent": "LinguaCoursePack/1.0", "Range": "bytes=0-63"}
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    resp.read(64)
                    if 200 <= resp.status < 400:
                        ok += 1
            except Exception:
                pass
        print(f"  probe={ok}/{len(urls)} 外链可达（GET Range，单次超时 8s）")
    for e in errors[:20]:
        print("  !", e)
    return 1 if errors else 0


# --------------------------------------------------------------------------- zip

def cmd_zip(args) -> int:
    out = Path(args.dir)
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    files = [f for f in sorted(out.rglob("*"))
             if f.is_file() and f.resolve() != target.resolve() and f.suffix != ".zip"]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(out).as_posix())
    print(f"打包 {len(files)} 个文件 -> {target} ({target.stat().st_size} bytes)")
    return 0


# --------------------------------------------------------------------------- main

def main() -> int:
    p = argparse.ArgumentParser(description="Lingua 课程包生成器")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="从 iTunes API 抓剧集元数据")
    f.add_argument("--out", required=True)
    f.add_argument("--show-id", default=DEFAULT_SHOW_ID)
    f.add_argument("--limit", type=int, default=50)
    f.set_defaults(func=cmd_fetch)

    b = sub.add_parser("build", help="生成课程包")
    b.add_argument("--out", required=True)
    b.add_argument("--episodes")
    b.add_argument("--offline", action="store_true", help="使用包内 media/ 与 subtitles/")
    b.set_defaults(func=cmd_build)

    d = sub.add_parser("demo", help="生成 1 课的完全离线演示包")
    d.add_argument("--out", required=True)
    d.add_argument("--audio", required=True)
    d.add_argument("--lrc", required=True)
    d.set_defaults(func=cmd_demo)

    s = sub.add_parser("lrc", help="把 SRT/VTT/LRC 时间轴加入课程包")
    s.add_argument("--dir", required=True)
    s.add_argument("--unit", required=True)
    s.add_argument("--from", dest="src", required=True)
    s.add_argument("--url", default="", help="URL 导入时填资源站上该 LRC 的绝对地址")
    s.set_defaults(func=cmd_lrc)

    v = sub.add_parser("verify", help="校验课程包")
    v.add_argument("--dir", required=True)
    v.add_argument("--probe", type=int, default=0, help="抽查前 N 个外链音频是否可达")
    v.set_defaults(func=cmd_verify)

    z = sub.add_parser("zip", help="打包为 App 可导入的 zip")
    z.add_argument("--dir", required=True)
    z.add_argument("--out", required=True)
    z.set_defaults(func=cmd_zip)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
