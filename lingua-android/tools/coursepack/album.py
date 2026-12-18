#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lingua 专辑管理：往同一个课程包里持续追加新的集，最后打成 zip。

术语对应 App：
  专辑 = 一个课程包 = course.json 的 `title`（导入后在「已安装课程」里显示）
  一集 = `units[]` 的一项（教材库里列出的每一课）

同一个专辑用**固定的 `id`**，以后加新集重新导入会覆盖更新；
收藏、播放进度都按 id 隔离，不会因为更新丢失。

用法：

    # 看专辑里有哪些集
    python album.py list --album "07-交付/课程库/技术听力"

    # 改专辑名 / id
    python album.py set --album "…/技术听力" --title "技术听力" --id tech-listening

    # 改某一集的标题
    python album.py set --album "…/技术听力" --unit 1 --unit-title "System Design 面试精讲"

    # 追加一集（来源可以是 LRC Studio 的输出目录，也可以是 zip）
    python album.py add --album "…/技术听力" --src "lrc-studio/output/xxx" \
        --title "新的一集" --zip

    # 只重新打包
    python album.py pack --album "…/技术听力"

zip 默认输出到专辑目录的同级同名文件（`课程库/技术听力.zip`），
这样资源站扫描时会把 zip 与目录识别成同一门课，列表里只留 zip（离线最稳）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus")


# --------------------------------------------------------------------------- 基础

def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def album_dir(value: str) -> Path:
    p = Path(value).resolve()
    if not (p / "course.json").is_file():
        raise SystemExit(f"不是专辑目录（找不到 course.json）：{p}")
    return p


def next_index(course: dict) -> int:
    return max((int(u.get("index") or 0) for u in course.get("units") or []), default=0) + 1


def next_uid(course: dict) -> str:
    used = {str(u.get("id") or "") for u in course.get("units") or []}
    i = next_index(course)
    while f"u{i:03d}" in used:
        i += 1
    return f"u{i:03d}"


def refresh_album(course: dict) -> dict:
    """重算 groups 的 range 与 index.json 里的统计。"""
    n = len(course.get("units") or [])
    for g in course.get("groups") or []:
        rng = g.get("range")
        if isinstance(rng, list) and len(rng) == 2:
            g["range"] = [1, n]
    course["version"] = course.get("version") or "1.0.0"
    return course


def write_index(album: Path, course: dict) -> None:
    units = course.get("units") or []
    sub = 0
    for u in units:
        if any((a.get("lrc") or "").strip() for a in (u.get("audio") or [])):
            sub += 1
    save(album / "index.json", {
        "schemaVersion": 1,
        "specVersion": "1.0",
        "type": "source-site",
        "id": f"{course.get('id')}-packs",
        "name": course.get("title") or "",
        "license": (course.get("source") or {}).get("license") or "",
        "albums": [{
            "id": course.get("id") or "",
            "title": course.get("title") or "",
            "kind": course.get("kind") or "generated",
            "unitCount": len(units),
            "subtitleTracks": sub,
            "timeline": "lrc",
            "version": course.get("version") or "1.0.0",
            "url": "course.json",
        }],
    })


def pack_zip(album: Path, target: Path | None = None) -> Path:
    target = target or album.with_suffix(".zip")
    files = [
        f for f in sorted(album.rglob("*"))
        if f.is_file()
        and f.suffix != ".zip"
        and f.resolve() != target.resolve()
        and not f.name.endswith(".part")
    ]
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(album).as_posix())
    size = target.stat().st_size
    print(f"打包 {len(files)} 个文件 -> {target}（{size / 1024 / 1024:.1f} MB）")
    return target


# --------------------------------------------------------------------------- 命令

def cmd_list(args) -> int:
    album = album_dir(args.album)
    course = load(album / "course.json")
    units = course.get("units") or []
    print(f"专辑：{course.get('title')}  (id={course.get('id')})")
    print(f"目录：{album}")
    print(f"共 {len(units)} 集")
    for u in units:
        sub = "有字幕" if any((a.get("lrc") or "").strip() for a in (u.get("audio") or [])) else "无字幕"
        print(f"  {u.get('index'):>2}. [{u.get('id')}] {u.get('title')}  —— {u.get('lessonLabel')}，{sub}")
    z = album.with_suffix(".zip")
    print(f"zip：{z}（{'存在' if z.is_file() else '还没打包'}）")
    return 0


def cmd_set(args) -> int:
    album = album_dir(args.album)
    course_path = album / "course.json"
    course = load(course_path)
    changed = []

    if args.title:
        course["title"] = args.title
        changed.append(f"专辑标题 -> {args.title}")
    if args.subtitle is not None:
        course["subtitle"] = args.subtitle
        changed.append(f"副标题 -> {args.subtitle}")
    if args.id:
        course["id"] = args.id
        changed.append(f"id -> {args.id}")

    if args.unit:
        target = None
        for u in course.get("units") or []:
            if int(u.get("index") or 0) == args.unit or str(u.get("id")) == f"u{args.unit:03d}":
                target = u
                break
        if target is None:
            print(f"找不到第 {args.unit} 集", file=sys.stderr)
            return 1
        if args.unit_title:
            target["title"] = args.unit_title
            changed.append(f"第 {args.unit} 集标题 -> {args.unit_title}")
            ref = target.get("contentRef")
            if ref and (album / ref).is_file():
                c = load(album / ref)
                c["title"] = args.unit_title
                save(album / ref, c)

    if not changed:
        print("没有要改的内容（用 --title / --id / --subtitle / --unit + --unit-title）")
        return 0

    refresh_album(course)
    save(course_path, course)
    write_index(album, course)
    for line in changed:
        print("已更新：" + line)
    print("提示：改完记得 python album.py pack --album \"…\" 重新打包，App 里重新导入才会生效")
    return 0


def collect_units(src: Path, work: Path) -> tuple[dict, Path]:
    """返回 (源 course.json, 源目录)；src 是 zip 时先解压。"""
    if src.is_dir():
        p = src / "course.json"
        if not p.is_file():
            raise SystemExit(f"源目录里没有 course.json：{src}")
        return load(p), src
    if src.suffix.lower() == ".zip":
        work.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(src) as z:
            z.extractall(work)
        p = work / "course.json"
        if not p.is_file():
            raise SystemExit(f"zip 里没有 course.json：{src}")
        return load(p), work
    raise SystemExit(f"--src 需要是目录或 zip：{src}")


def cmd_add(args) -> int:
    album = album_dir(args.album)
    course_path = album / "course.json"
    course = load(course_path)

    with tempfile.TemporaryDirectory(prefix="album-") as tmp:
        src_course, src_dir = collect_units(Path(args.src).resolve(), Path(tmp) / "src")
        src_units = src_course.get("units") or []
        if not src_units:
            print("源包里没有 units", file=sys.stderr)
            return 1

        added = []
        for su in src_units:
            uid = next_uid(course)
            idx = next_index(course)
            title = args.title or su.get("title") or uid

            new_audio = []
            for a in su.get("audio") or []:
                url = (a.get("url") or "").strip()
                lrc = (a.get("lrc") or "").strip()
                if not url:
                    continue
                src_file = (src_dir / url).resolve()
                if not src_file.is_file():
                    print(f"  跳过缺失音频：{url}", file=sys.stderr)
                    continue
                ext = src_file.suffix.lower()
                if ext not in AUDIO_EXTS:
                    ext = ".mp3"
                dst_audio = album / "media" / f"{uid}{ext}"
                dst_audio.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_audio)

                new_lrc = ""
                if lrc:
                    src_lrc = (src_dir / lrc).resolve()
                    if src_lrc.is_file():
                        dst_lrc = album / "subtitles" / f"{uid}.lrc"
                        dst_lrc.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_lrc, dst_lrc)
                        new_lrc = f"subtitles/{uid}.lrc"

                new_audio.append({
                    "variant": a.get("variant") or "main",
                    "label": a.get("label") or "原声",
                    "url": f"media/{uid}{ext}",
                    "lrc": new_lrc,
                })

            if not new_audio:
                print(f"  跳过（没有可用音频）：{su.get('title')}", file=sys.stderr)
                continue

            # content/*.json：沿用源的元信息，改成新的 unitId/title
            content = {}
            ref = su.get("contentRef")
            if ref and (src_dir / ref).is_file():
                try:
                    content = load(src_dir / ref)
                except Exception:
                    content = {}
            content.update({
                "unitId": uid,
                "title": title,
                "subtitleUrl": new_audio[0]["lrc"],
                "generatedAt": date.today().isoformat(),
            })
            content.pop("unitIndex", None)
            save(album / "content" / f"{uid}.json", content)

            course.setdefault("units", []).append({
                "id": uid,
                "index": idx,
                "title": title,
                "lessons": [idx],
                "lessonLabel": su.get("lessonLabel") or "",
                "audio": new_audio,
                "contentRef": f"content/{uid}.json",
                "counts": su.get("counts") or {"w": 0, "ph": 0, "g": 0, "p": 0, "ex": 0, "q": 0, "qz": 0},
            })
            added.append((idx, uid, title))

    if not added:
        print("没有追加成功任何一集", file=sys.stderr)
        return 1

    refresh_album(course)
    save(course_path, course)
    write_index(album, course)
    print(f"已向「{course.get('title')}」追加 {len(added)} 集：")
    for idx, uid, title in added:
        print(f"  {idx:>2}. [{uid}] {title}")
    print(f"现在共 {len(course.get('units') or [])} 集")

    if args.zip:
        pack_zip(album, Path(args.zip) if isinstance(args.zip, str) else None)
    return 0


def cmd_pack(args) -> int:
    album = album_dir(args.album)
    course = load(album / "course.json")
    refresh_album(course)
    save(album / "course.json", course)
    write_index(album, course)
    target = Path(args.zip) if args.zip else None
    pack_zip(album, target)
    print(f"共 {len(course.get('units') or [])} 集 / 专辑「{course.get('title')}」")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Lingua 专辑管理：追加课程、改标题、打 zip")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ls = sub.add_parser("list", help="列出专辑里的集")
    ls.add_argument("--album", required=True)
    ls.set_defaults(func=cmd_list)

    st = sub.add_parser("set", help="改专辑/某集的标题")
    st.add_argument("--album", required=True)
    st.add_argument("--title", default="", help="专辑标题（App 里显示为课程名）")
    st.add_argument("--subtitle", default=None, help="专辑副标题")
    st.add_argument("--id", default="", help="专辑 id（固定下来，以后覆盖更新用）")
    st.add_argument("--unit", type=int, default=0, help="第几集（从 1 开始）")
    st.add_argument("--unit-title", default="", help="这一集的标题")
    st.set_defaults(func=cmd_set)

    ad = sub.add_parser("add", help="追加集")
    ad.add_argument("--album", required=True)
    ad.add_argument("--src", required=True, help="来源目录或 zip（如 LRC Studio 的输出）")
    ad.add_argument("--title", default="", help="新集的标题；留空用源包里的")
    ad.add_argument("--zip", nargs="?", const=True, default=False,
                    help="追加后顺便打包；可指定输出路径")
    ad.set_defaults(func=cmd_add)

    pk = sub.add_parser("pack", help="重新打包 zip")
    pk.add_argument("--album", required=True)
    pk.add_argument("--zip", default="", help="输出路径；留空用同级同名 .zip")
    pk.set_defaults(func=cmd_pack)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
