#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prepare_episode.py · 把视频 / 音频 + 字幕做成「一期」学习资源

产出的目录可以直接交给 lingua-sync/server.py 提供服务，PWA 连上后按「系列 → 期」拉取。

单期：
  python prepare_episode.py --series demo --title "示例系列" \
    --media ep01.mp4 --subs ep01.srt --subs-zh ep01.zh.srt \
    --episode ep01 --index 1 --episode-title "第一集" --poster-auto --transcode

整目录批处理（同名媒体 + 字幕自动配对）：
  python prepare_episode.py --from-dir ./raw --series demo --title "示例系列" --transcode

字幕支持：
  .srt / .vtt            英文行与中文行自动分开（含 CJK 判为译文）
  -zh / .zh.srt          额外提供中文字幕，按时间就近合并
  .lrc                   [mm:ss.xx]English | 中文

重点词（可选）：
  --words words.json      [{word, phonetic, meanings:[{pos,meaning}], seg?}]
  --auto-words 20        从字幕里抽高频实词，自动标注首次出现句（无释义）
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

MEDIA_EXT = {".mp4", ".m4v", ".webm", ".mov", ".ogv", ".mkv",
             ".mp3", ".m4a", ".wav", ".aac", ".ogg", ".opus", ".flac"}
SUB_EXT = {".srt", ".vtt", ".lrc"}
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def log(msg):
    print("  " + msg)


def which(name):
    p = shutil.which(name)
    if not p:
        raise SystemExit("需要 %s 在 PATH 中（音视频处理用）" % name)
    return p


def run(cmd, quiet=True):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 and not quiet:
        sys.stderr.write(r.stderr.decode("utf-8", "ignore")[-2000:])
    return r


def probe_duration(path):
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            r = run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
            return round(float(r.stdout.decode().strip()), 3)
        except Exception:
            pass
    # 没有 ffprobe 时用 ffmpeg 的 Duration 行兜底
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return 0.0
    try:
        r = run([ffmpeg, "-hide_banner", "-i", path])
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr.decode("utf-8", "ignore"))
        if m:
            return round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 3)
    except Exception:
        pass
    return 0.0


def has_cjk(s):
    return bool(CJK.search(s or ""))


def to_sec(stamp):
    stamp = stamp.replace(",", ".").strip()
    parts = stamp.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(stamp)
    except ValueError:
        return 0.0


def parse_srt(text):
    text = text.replace("\r", "")
    text = re.sub(r"^WEBVTT[^\n]*\n", "", text)
    out = []
    for block in re.split(r"\n{2,}", text):
        lines = [l for l in block.strip().split("\n") if l.strip()]
        if not lines:
            continue
        tl = next((l for l in lines if "-->" in l), None)
        if not tl:
            continue
        m = re.search(r"([\d:.,]+)\s*-->\s*([\d:.,]+)", tl)
        if not m:
            continue
        body = lines[lines.index(tl) + 1:]
        en, zh = [], []
        for l in body:
            (zh if has_cjk(l) else en).append(l.strip())
        out.append({
            "start": round(to_sec(m.group(1)), 3),
            "end": round(to_sec(m.group(2)), 3),
            "en": " ".join(en).strip(),
            "zh": " ".join(zh).strip(),
        })
    return sorted(out, key=lambda x: x["start"])


def parse_lrc(text):
    tag = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
    out = []
    for line in text.replace("\r", "").split("\n"):
        stamps, last = [], 0
        for m in tag.finditer(line):
            frac = float("0." + m.group(3)) if m.group(3) else 0.0
            stamps.append(int(m.group(1)) * 60 + int(m.group(2)) + frac)
            last = m.end()
        if not stamps:
            continue
        body = line[last:].strip()
        if not body:
            continue
        parts = re.split(r"\s*\|\s*", body)
        en = parts[0].strip()
        zh = parts[1].strip() if len(parts) > 1 else ""
        if not zh and has_cjk(en):
            en, zh = "", en
        for t in stamps:
            out.append({"start": round(t, 3), "end": 0, "en": en, "zh": zh})
    out.sort(key=lambda x: x["start"])
    for i, s in enumerate(out):
        s["end"] = out[i + 1]["start"] if i + 1 < len(out) else round(s["start"] + 4, 3)
    return out


def read_sub(path):
    with open(path, "r", encoding="utf-8-sig", errors="ignore") as fp:
        text = fp.read()
    if path.lower().endswith(".lrc"):
        return parse_lrc(text)
    return parse_srt(text)


def merge_zh(segs, zh_segs):
    """按时间就近把中文字幕贴到英文句上（阈值 1.2s，找不到就按顺序补）。"""
    if not zh_segs:
        return segs
    used = set()
    for s in segs:
        if s.get("zh"):
            continue
        best, bestd = -1, 9e9
        for i, z in enumerate(zh_segs):
            if i in used:
                continue
            d = abs(z["start"] - s["start"])
            if d < bestd:
                best, bestd = i, d
        if best >= 0 and bestd <= 1.2:
            used.add(best)
            s["zh"] = zh_segs[best]["zh"] or zh_segs[best]["en"]
    return segs


def fill_end(segs, duration):
    segs = [s for s in segs if s["start"] is not None]
    segs.sort(key=lambda x: x["start"])
    for i, s in enumerate(segs):
        if i + 1 < len(segs):
            s["end"] = min(segs[i + 1]["start"] - 0.02, s["end"] or 9e9)
            if s["end"] <= s["start"]:
                s["end"] = segs[i + 1]["start"]
        else:
            s["end"] = duration if duration and duration > s["start"] else (s["end"] or s["start"] + 4)
    return [s for s in segs if s["end"] > s["start"]]


def auto_vocab(segs, limit):
    stop = set("""a an the and or but if so because of to in on at for with from by as is are was were be been being
    am do does did doing have has had having i you he she it we they me him her us them my your his its our their
    this that these those there here what which who whom whose when where why how not no yes just very too also
    can could will would shall should may might must about into over under again then than more most some any all
    out up down off now one two""".split())
    freq, first = {}, {}
    for idx, s in enumerate(segs):
        for w in re.findall(r"[A-Za-z][A-Za-z'\-]{2,}", s.get("en") or ""):
            k = w.lower()
            if k in stop:
                continue
            freq[k] = freq.get(k, 0) + 1
            first.setdefault(k, idx)
    words = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [{"word": k, "seg": first[k], "count": n} for k, n in words]


def load_words(path, segs):
    if not path:
        return []
    with open(path, "r", encoding="utf-8-sig") as fp:
        data = json.load(fp)
    if isinstance(data, dict):
        data = data.get("words") or data.get("vocabulary") or []
    out = []
    for w in data:
        if not isinstance(w, dict) or not w.get("word"):
            continue
        item = dict(w)
        if "seg" not in item:
            low = item["word"].lower()
            for i, s in enumerate(segs):
                if re.search(r"\b" + re.escape(low) + r"\b", (s.get("en") or "").lower()):
                    item["seg"] = i
                    break
        out.append(item)
    return out


def slug(s):
    s = unicodedata.normalize("NFKD", str(s))
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-._")
    return s.lower() or "item"


def media_kind(path):
    return "video" if os.path.splitext(path)[1].lower() in {".mp4", ".m4v", ".webm", ".mov", ".ogv", ".mkv"} else "audio"


def transcode(src, dst, kind):
    ffmpeg = which("ffmpeg")
    if kind == "video":
        cmd = [ffmpeg, "-y", "-i", src, "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
               "-movflags", "+faststart", dst]
    else:
        cmd = [ffmpeg, "-y", "-i", src, "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", dst]
    r = run(cmd, quiet=False)
    if r.returncode != 0 or not os.path.isfile(dst):
        raise RuntimeError("ffmpeg 转码失败：" + src)


def make_poster(src, dst, kind):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or kind != "video":
        return ""
    r = run([ffmpeg, "-y", "-ss", "2", "-i", src, "-frames:v", "1",
             "-vf", "scale=960:-2", "-q:v", "4", dst])
    return os.path.basename(dst) if r.returncode == 0 and os.path.isfile(dst) else ""


def pick_subs(media_path, subs, subs_zh):
    if subs:
        return subs, subs_zh
    base = os.path.splitext(media_path)[0]
    cand = None
    zh = None
    for ext in (".srt", ".vtt", ".lrc"):
        if os.path.isfile(base + ext):
            cand = base + ext
            break
    for ext in (".zh.srt", ".zh.vtt", ".cn.srt", ".zh.lrc", ".chs.srt"):
        if os.path.isfile(base + ext):
            zh = base + ext
            break
    return cand, zh


def build_episode(args, media_path, subs_path, subs_zh, index, sdir, sid, ep_id, title):
    kind = media_kind(media_path)
    ext = ".mp4" if kind == "video" else os.path.splitext(media_path)[1].lower()
    if ext not in {".mp4", ".webm", ".mp3", ".m4a", ".ogg", ".opus", ".wav"}:
        ext = ".mp4" if kind == "video" else ".m4a"
    media_dir = os.path.join(sdir, "media")
    os.makedirs(media_dir, exist_ok=True)
    out_media = os.path.join(media_dir, ep_id + ext)

    if args.transcode:
        log("转码 %s" % os.path.basename(media_path))
        transcode(media_path, out_media, kind)
    else:
        log("复制 %s" % os.path.basename(media_path))
        shutil.copy2(media_path, out_media)

    duration = probe_duration(out_media)
    poster_name = ""
    if args.poster_auto and kind == "video":
        poster_name = make_poster(out_media, os.path.join(media_dir, ep_id + ".jpg"), kind)
    elif args.poster and os.path.isfile(args.poster):
        poster_name = ep_id + os.path.splitext(args.poster)[1].lower()
        shutil.copy2(args.poster, os.path.join(media_dir, poster_name))

    url = "/library/%s/media/%s%s" % (sid, ep_id, ext)
    poster_url = ("/library/%s/media/%s" % (sid, poster_name)) if poster_name else ""

    segs = []
    if subs_path:
        log("解析字幕 %s" % os.path.basename(subs_path))
        segs = read_sub(subs_path)
        if subs_zh:
            segs = merge_zh(segs, read_sub(subs_zh))
    segs = fill_end(segs, duration)

    vocab = load_words(args.words, segs)
    if args.auto_words:
        have = {str(v.get("word", "")).lower() for v in vocab}
        vocab += [v for v in auto_vocab(segs, args.auto_words) if v["word"] not in have]

    ep = {
        "schemaVersion": 1,
        "kind": "lingua-episode",
        "id": ep_id,
        "seriesId": sid,
        "index": index,
        "title": title,
        "mediaKind": kind,
        "duration": duration,
        "poster": poster_url,
        "audio": [{
            "url": url,
            "label": args.media_label or "原声",
            "kind": kind,
            "poster": poster_url,
        }],
        "subtitles": ([{"label": args.sub_label or "双语", "segments": segs}] if segs else []),
        "vocabulary": vocab,
        "summary": args.summary or "",
        "methods": args.methods.split(",") if args.methods else [],
        "updatedAt": now_iso(),
    }
    if poster_url:
        ep["poster"] = poster_url

    episodes_dir = os.path.join(sdir, "episodes")
    os.makedirs(episodes_dir, exist_ok=True)
    with open(os.path.join(episodes_dir, ep_id + ".json"), "w", encoding="utf-8") as fp:
        json.dump(ep, fp, ensure_ascii=False, indent=2)
    log("写入 episodes/%s.json（%d 句，%d 词）" % (ep_id, len(segs), len(vocab)))
    return ep


def now_iso():
    import datetime
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def upsert_series(sdir, sid, title, subtitle, media_kind_value, cover, license_text, ep):
    path = os.path.join(sdir, "series.json")
    pkg = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as fp:
                pkg = json.load(fp)
        except Exception:
            pkg = {}
    pkg.update({
        "schemaVersion": 1,
        "kind": "lingua-series",
        "id": sid,
        "title": title or pkg.get("title") or sid,
        "subtitle": subtitle or pkg.get("subtitle") or "",
        "mediaKind": media_kind_value,
        "cover": cover or pkg.get("cover") or "",
        "license": license_text or pkg.get("license") or "",
        "source": {"license": license_text or pkg.get("license") or ""},
        "updatedAt": now_iso(),
        "methods": ["echo", "shadowing", "ls", "intensive"],
    })
    units = [u for u in (pkg.get("units") or []) if u.get("id") != ep["id"]]
    units.append({
        "id": ep["id"], "index": ep["index"], "title": ep["title"],
        "mediaKind": ep["mediaKind"], "poster": ep.get("poster") or "",
        "duration": ep["duration"], "summary": ep.get("summary") or "",
        "rev": "", "lazy": True,
        "audio": ep["audio"],
    })
    units.sort(key=lambda u: (u.get("index") or 0, u.get("id") or ""))
    pkg["units"] = units
    for i, u in enumerate(units, 1):
        u["index"] = i
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(pkg, fp, ensure_ascii=False, indent=2)
    log("更新 series.json（%d 期）" % len(units))
    return pkg


def main():
    ap = argparse.ArgumentParser(description="把视频/音频 + 字幕做成 lingua 学习期包")
    ap.add_argument("--library", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "library"))
    ap.add_argument("--series", required=True, help="系列 id（英文，用于目录名）")
    ap.add_argument("--title", default="", help="系列标题")
    ap.add_argument("--subtitle", default="", help="系列副标题")
    ap.add_argument("--license", default="", help="版权/授权说明")
    ap.add_argument("--cover", default="", help="系列封面（图片路径，会复制到 media/）")
    ap.add_argument("--from-dir", default="", help="批量：扫描该目录，媒体与同名字幕自动配对")
    ap.add_argument("--media", default="", help="单期：媒体文件")
    ap.add_argument("--subs", default="", help="单期：字幕（srt/vtt/lrc）")
    ap.add_argument("--subs-zh", default="", help="单期：中文字幕，按时间合并")
    ap.add_argument("--episode", default="", help="单期 id（默认 ep01 / 文件名）")
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--episode-title", default="")
    ap.add_argument("--summary", default="")
    ap.add_argument("--media-label", default="", help="媒体轨标签，如「原声」「慢速」")
    ap.add_argument("--sub-label", default="", help="字幕轨标签，如「双语」")
    ap.add_argument("--words", default="", help="重点词 JSON 路径")
    ap.add_argument("--auto-words", type=int, default=0, help="自动抽取 N 个高频词")
    ap.add_argument("--methods", default="", help="推荐练法，逗号分隔：echo,shadowing,ls,intensive")
    ap.add_argument("--poster", default="", help="自定义封面图")
    ap.add_argument("--poster-auto", action="store_true", help="视频自动抽帧做封面")
    ap.add_argument("--transcode", action="store_true", help="用 ffmpeg 转成浏览器友好的 H.264/AAC")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的期")
    args = ap.parse_args()

    sid = slug(args.series)
    sdir = os.path.abspath(os.path.join(args.library, sid))
    os.makedirs(sdir, exist_ok=True)
    log("系列目录：%s" % sdir)

    if args.cover and os.path.isfile(args.cover):
        mdir = os.path.join(sdir, "media")
        os.makedirs(mdir, exist_ok=True)
        cname = "cover" + os.path.splitext(args.cover)[1].lower()
        shutil.copy2(args.cover, os.path.join(mdir, cname))
        args.cover = "/library/%s/media/%s" % (sid, cname)

    jobs = []
    if args.from_dir:
        d = args.from_dir
        if not os.path.isdir(d):
            raise SystemExit("--from-dir 不是目录：" + d)
        media_files = sorted(f for f in os.listdir(d) if os.path.splitext(f)[1].lower() in MEDIA_EXT)
        for i, name in enumerate(media_files, 1):
            mp = os.path.join(d, name)
            subs, zh = pick_subs(mp, "", "")
            ep_id = args.episode if (args.episode and len(media_files) == 1) else ("ep%02d" % i)
            jobs.append((mp, subs, zh, i, ep_id, os.path.splitext(name)[0]))
        if not jobs:
            raise SystemExit("目录里没有找到音视频文件：" + d)
    else:
        if not args.media:
            raise SystemExit("需要 --media 或 --from-dir")
        if not os.path.isfile(args.media):
            raise SystemExit("媒体文件不存在：" + args.media)
        subs, zh = pick_subs(args.media, args.subs, args.subs_zh)
        ep_id = args.episode or slug(os.path.splitext(os.path.basename(args.media))[0])
        jobs.append((args.media, subs, zh, args.index or 1, ep_id,
                     args.episode_title or os.path.splitext(os.path.basename(args.media))[0]))

    last = None
    for mp, subs, zh, index, ep_id, title in jobs:
        ep_file = os.path.join(sdir, "episodes", ep_id + ".json")
        if os.path.isfile(ep_file) and not args.force:
            log("跳过已存在的 %s（--force 覆盖）" % ep_id)
            if os.path.isfile(ep_file):
                with open(ep_file, "r", encoding="utf-8") as fp:
                    last = json.load(fp)
            continue
        log("=== 第 %d 期 · %s ===" % (index, ep_id))
        last = build_episode(args, mp, subs, zh, index, sdir, sid, ep_id, title)

    if last:
        upsert_series(sdir, sid, args.title, args.subtitle, last["mediaKind"],
                      args.cover, args.license, last)
    print("\n完成。资源已自动纳入现有 Lingua 资源站，无需另起服务：")
    print("  http://langsync.local:31366/api/library")
    print("PWA「连接资源同步服务器」填 http://langsync.local:31366 即可。")


if __name__ == "__main__":
    main()
