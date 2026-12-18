#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lingua CourseForge：把「裸音频 / 链接」自动对齐成可逐句学习的课程包。

产出与 NCE1 相同的 schemaVersion:1 契约，App 用「导入课程 → 选 zip」即可逐句播放：
  course.json            units[].audio[] 指向包内 media/ 与 subtitles/（完全离线）
  media/<uid><ext>       音频本体（原样复制）
  subtitles/<uid>.lrc    [mm:ss.xx]英文 | 中文 句级时间轴
  content/<uid>.json     来源 / 时长 / 生成方式
  index.json             资源站清单

四个对齐后端（--backend）：
  whisper  faster-whisper（英文推荐）：ASR 出句级时间戳 + 文本，模型走 hf-mirror
  funasr   FunASR Paraformer（中文/中英混讲推荐）：sentence_timestamp 出句级时间戳
  srt      已有 SRT / WebVTT / LRC：直接转成 App 的 LRC，无需任何模型
  vad      无模型兜底：ffmpeg silencedetect 切出句边界（文本为占位或 --text 提供）

命令：
  doctor                                   检查 ffmpeg / 依赖 / 模型源
  fetch    --url U [--rss R] --out DIR      下载直链音频或 RSS 播客 enclosure
  align    --input F/DIR --backend B --out DIR   只生成 LRC（不打包）
  pack     --audio F/DIR --lrc DIR --out DIR    把已有音频 + LRC 组装成课程包
  pipeline --input F/DIR/URL --backend B --out DIR [--zip]  下载→对齐→打包 一条龙
  feiyan   --isbn ISBN --out DIR --limit N [--zip]          飞岩播客频道批量下载并对齐

示例（无需模型，可直接验证）：
  python forge.py pipeline --input 001.mp3 --backend srt --srt 001.lrc --out OUT --zip
  python forge.py pipeline --input 001.mp3 --backend vad --out OUT2 --zip
  python forge.py pipeline --input 001.mp3 --backend whisper --model tiny.en --out OUT3 --zip

环境变量：
  LINGUA_DEPS   额外 Python 依赖目录（--target 安装的位置），默认 ~/.cache/lingua-forge/deps
  LINGUA_FFMPEG ffmpeg 可执行文件，默认从 PATH 找
  HF_ENDPOINT   模型镜像，默认 https://hf-mirror.com（HuggingFace 官方常被墙）
  HF_HOME       模型缓存目录，默认 ~/.cache/lingua-forge/hf
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import wave
import xml.etree.ElementTree as ET
import zipfile
from datetime import date
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
WORKSPACE = Path(__file__).resolve().parents[3]
DEPS = Path(os.environ.get("LINGUA_DEPS") or (Path.home() / ".cache" / "lingua-forge" / "deps"))
HF_HOME = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "lingua-forge" / "hf"))
DEPS.mkdir(parents=True, exist_ok=True)
HF_HOME.mkdir(parents=True, exist_ok=True)
if str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))
os.environ["HF_HOME"] = str(HF_HOME)

AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma")
SUB_EXTS = (".lrc", ".srt", ".vtt")
SRT_TIME = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})"
)
VTT_TIME = re.compile(
    r"(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2})[.,](\d{1,3})"
)
LICENSE = "素材由使用者自备，请自行确认版权；本工具只做本地转写与时间轴生成，不上传任何音频"


# --------------------------------------------------------------------------- 基础

def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def clean_text(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))).strip()


def hhmm(ms: int) -> str:
    sec = max(0, int(ms)) // 1000
    return f"{sec // 60}:{sec % 60:02d}"


def ffmpeg_bin() -> str:
    return os.environ.get("LINGUA_FFMPEG") or (shutil.which("ffmpeg") or "ffmpeg")


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    """ffmpeg 输出重定向到临时文件再解码：避开 Windows 下 PIPE reader 线程按 GBK 解码崩溃。"""
    import tempfile
    fd, name = tempfile.mkstemp(prefix="forge-", suffix=".log")
    os.close(fd)
    log = Path(name)
    try:
        with open(log, "wb") as sink:
            r = subprocess.run(cmd, stdout=sink, stderr=sink)
        text = log.read_bytes().decode("utf-8", errors="replace")
        return subprocess.CompletedProcess(r.args, r.returncode, stdout="", stderr=text)
    finally:
        log.unlink(missing_ok=True)


def to_wav(src: Path, dst: Path) -> Path:
    """统一成 16k 单声道 WAV：whisper / funasr / silencedetect 都能直接吃。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = run([ffmpeg_bin(), "-y", "-i", str(src), "-ar", "16000", "-ac", "1", "-vn", str(dst)])
    if r.returncode != 0 or not dst.is_file():
        raise RuntimeError(f"ffmpeg 转码失败：{src}\n{r.stderr[-500:]}")
    return dst


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def collect_inputs(values: list[str]) -> list[Path]:
    out: list[Path] = []
    for v in values:
        p = Path(v)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS)
        elif p.is_file():
            out.append(p)
        else:
            print(f"  跳过（不是本地文件）：{v}")
    return out


def rows_to_lrc(rows: list[tuple[float, float, str]], zh_lines: list[str] | None = None) -> str:
    """rows = [(start_s, end_s, text)]；zh_lines 可选，逐句拼成「英文 | 中文」。"""
    lines = []
    for i, (start, _end, text) in enumerate(rows):
        text = clean_text(text)
        if not text:
            continue
        if zh_lines and i < len(zh_lines) and zh_lines[i].strip():
            text = f"{text} | {clean_text(zh_lines[i])}"
        total = max(0, int(start * 1000))
        minutes, rest = divmod(total, 60_000)
        seconds, ms = divmod(rest, 1000)
        lines.append(f"[{minutes:02d}:{seconds:02d}.{ms // 10:02d}]{text}")
    return "\n".join(lines) + ("\n" if lines else "")


def read_lines(path: str | None) -> list[str] | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        raise RuntimeError(f"找不到文本文件：{p}")
    return p.read_text(encoding="utf-8-sig").splitlines()


# --------------------------------------------------------------------------- 后端

def align_srt(src: Path) -> list[tuple[float, float, str]]:
    """SRT / WebVTT / LRC -> 句级 rows；LRC 只有起点，end 用下一句或 +4s 兜底。"""
    raw = src.read_text(encoding="utf-8-sig")
    if src.suffix.lower() == ".lrc":
        rows = []
        for line in raw.splitlines():
            m = re.match(r"\[(\d{1,3}):(\d{2})[.:](\d{1,3})\](.*)", line.strip())
            if not m:
                continue
            frac = m.group(3)
            ms = int(frac) * (100 if len(frac) == 1 else 10 if len(frac) == 2 else 1)
            start = int(m.group(1)) * 60 + int(m.group(2)) + ms / 1000
            body = clean_text(m.group(4))
            if body:
                rows.append([start, start + 4.0, body])
        for i in range(len(rows) - 1):
            rows[i][1] = max(rows[i][0] + 0.2, rows[i + 1][0])
        return [(a, b, c) for a, b, c in rows]

    lines = raw.replace("\r\n", "\n").split("\n")
    out: list[tuple[float, float, str]] = []
    i = 0
    while i < len(lines):
        m = SRT_TIME.search(lines[i]) or VTT_TIME.search(lines[i])
        if not m:
            i += 1
            continue
        g = m.groups()
        if len(g) == 8:
            start_ms = (int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2])) * 1000 + int(g[3].ljust(3, "0")[:3])
            end_ms = (int(g[4]) * 3600 + int(g[5]) * 60 + int(g[6])) * 1000 + int(g[7].ljust(3, "0")[:3])
        else:
            start_ms = (int(g[0]) * 60 + int(g[1])) * 1000 + int(g[2].ljust(3, "0")[:3])
            end_ms = (int(g[3]) * 60 + int(g[4])) * 1000 + int(g[5].ljust(3, "0")[:3])
        j = i + 1
        buf = []
        while j < len(lines) and lines[j].strip():
            buf.append(clean_text(lines[j]))
            j += 1
        text = " ".join(x for x in buf if x).strip()
        if text:
            out.append((start_ms / 1000, end_ms / 1000, text))
        i = j
    return out


def align_vad(wav: Path, args) -> list[tuple[float, float, str]]:
    """无模型兜底：按静音切句。--text 提供文稿时按顺序填，否则用占位文本。"""
    r = run([ffmpeg_bin(), "-i", str(wav), "-af",
             f"silencedetect=noise={args.noise_db}dB:d={args.min_silence}", "-f", "null", "-"])
    log = r.stderr
    starts = [float(x) for x in re.findall(r"silence_start:\s*([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", log)]
    duration = wav_duration(wav)
    bounds: list[tuple[float, float]] = []
    cursor = 0.0
    for s in starts:
        e = next((x for x in ends if x > s), None)
        if s - cursor >= args.min_seg:
            bounds.append((cursor, s))
        cursor = e if e is not None else s
    if duration - cursor >= args.min_seg:
        bounds.append((cursor, duration))
    if not bounds:
        bounds = [(0.0, duration)]

    # 过长的段按 max_seg 再切，避免一句话覆盖半集播客
    split: list[tuple[float, float]] = []
    for a, b in bounds:
        t = a
        while b - t > args.max_seg:
            split.append((t, t + args.max_seg))
            t += args.max_seg
        if b - t >= args.min_seg:
            split.append((t, b))

    texts = read_lines(args.text)
    return [(a, b, texts[i].strip() if texts and i < len(texts) and texts[i].strip()
             else f"Segment {i + 1}") for i, (a, b) in enumerate(split)]


def align_whisper(wav: Path, args) -> list[tuple[float, float, str]]:
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("缺少 faster-whisper：先跑 `python -m pip install -r requirements.txt`（或 doctor 查看）") from e
    model = WhisperModel(args.model, device="cpu", compute_type="int8",
                         download_root=str(HF_HOME))
    kwargs = {"vad_filter": True, "beam_size": 5}
    if args.lang:
        kwargs["language"] = args.lang
    segments, _info = model.transcribe(str(wav), **kwargs)
    return [(s.start, s.end, s.text.strip()) for s in segments if s.text.strip()]


def align_funasr(wav: Path, args) -> list[tuple[float, float, str]]:
    try:
        from funasr import AutoModel
    except ImportError as e:
        raise RuntimeError("缺少 funasr / torch：先装 torch torchaudio，再 `pip install funasr modelscope`") from e
    model = AutoModel(model=args.funasr_model, vad_model="fsmn-vad", punc_model="ct-punc",
                      hub="ms", disable_update=True)
    res = model.generate(input=str(wav), sentence_timestamp=True)
    data = res[0] if res else {}
    sentences = data.get("sentence_info") or []
    if sentences:
        return [(float(x["start"]) / 1000, float(x["end"]) / 1000, clean_text(x.get("text", "")))
                for x in sentences if clean_text(x.get("text", ""))]
    # 老版本没有句级结果时，把字级时间戳按标点/固定长度聚成句
    text = clean_text(data.get("text", ""))
    stamps = data.get("timestamp") or []
    if not text or not stamps:
        return []
    chars = list(re.sub(r"\s+", "", text))
    out, buf, start = [], "", None
    for i, ch in enumerate(chars):
        pair = stamps[min(i, len(stamps) - 1)]
        ms = float(pair[0]) if isinstance(pair, (list, tuple)) and pair else 0.0
        if start is None:
            start = ms / 1000
        buf += ch
        if ch in "。！？.!?" or len(buf) >= args.funasr_chars:
            out.append((start, ms / 1000 + 0.3, buf))
            buf, start = "", None
    if buf:
        last = stamps[-1]
        last_ms = float(last[0]) if isinstance(last, (list, tuple)) and last else 0.0
        out.append((start or 0.0, last_ms / 1000 + 0.3, buf))
    return out


def align_one(audio: Path, args, index: int, work: Path) -> tuple[Path, list[tuple[float, float, str]]]:
    backend = args.backend
    if backend == "srt":
        subs = collect_sub_inputs([args.srt] if args.srt else [])
        src = subs[index] if index < len(subs) else None
        if src is None:
            # 单文件场景也支持同名自动匹配
            for ext in SUB_EXTS:
                cand = audio.with_suffix(ext)
                if cand.is_file():
                    src = cand
                    break
        if src is None:
            raise RuntimeError(f"{audio.name} 找不到对应字幕文件（--srt）")
        wav = to_wav(audio, work / f"{index:03d}.wav")
        rows = align_srt(src)
    else:
        wav = to_wav(audio, work / f"{index:03d}.wav")
        if backend == "vad":
            rows = align_vad(wav, args)
        elif backend == "whisper":
            rows = align_whisper(wav, args)
        elif backend == "funasr":
            rows = align_funasr(wav, args)
        else:
            raise RuntimeError(f"未知后端 {backend}")
    if not rows:
        raise RuntimeError(f"{audio.name} 没有对齐出任何句子")
    return wav, rows


def collect_sub_inputs(values: list[str]) -> list[Path]:
    out: list[Path] = []
    for v in values:
        p = Path(v)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in SUB_EXTS)
        elif p.is_file():
            out.append(p)
    return out


# --------------------------------------------------------------------------- 下载

def is_audio_url(url: str) -> bool:
    path = url.split("?", 1)[0].lower()
    return path.endswith(AUDIO_EXTS)


def download(url: str, dest: Path, timeout: int = 120) -> None:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (LinguaForge)",
        "Referer": "https://www.feiyanpod.com/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f, 1024 * 256)
    if dest.stat().st_size == 0:
        raise RuntimeError(f"下载为空：{url}")


def rss_enclosures(feed_url: str) -> list[str]:
    req = urllib.request.Request(feed_url, headers={"User-Agent": "LinguaForge/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    urls = []
    for node in root.iter():
        if node.tag.endswith("enclosure") and node.get("url"):
            urls.append(node.get("url"))
        elif node.tag.endswith("link") and node.get("rel") == "enclosure" and node.get("href"):
            urls.append(node.get("href"))
    return list(dict.fromkeys(urls))


def try_ytdlp(url: str, out: Path) -> bool:
    """可选：装了 yt-dlp 就能吃视频站/播客页；没装就跳过，不硬依赖。"""
    try:
        import yt_dlp
    except ImportError:
        return False
    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(out / "%(title).80s.%(ext)s"),
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}],
        "quiet": True,
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        return True
    except Exception as e:
        print(f"  yt-dlp 失败：{str(e)[:120]}")
        return False


def cmd_fetch(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    urls: list[str] = list(args.url or [])
    for feed in args.rss or []:
        try:
            found = rss_enclosures(feed)
            print(f"RSS {feed} -> {len(found)} 个音频")
            urls += found
        except Exception as e:
            print(f"  RSS 读取失败：{str(e)[:120]}")
    urls = list(dict.fromkeys(urls))[:args.limit]
    ok = 0
    for i, url in enumerate(urls, 1):
        if not is_audio_url(url):
            if try_ytdlp(url, out):
                ok += 1
                continue
            print(f"  跳过非直链（需 yt-dlp）：{url}")
            continue
        name = os.path.basename(url.split("?", 1)[0]) or f"audio{i:03d}.mp3"
        dest = out / name
        try:
            download(url, dest)
            print(f"  [{i}/{len(urls)}] {name} {dest.stat().st_size} bytes")
            ok += 1
        except Exception as e:
            print(f"  下载失败 {url}: {str(e)[:120]}")
    print(f"下载完成 {ok}/{len(urls)} -> {out}")
    return 0 if ok else 1


# --------------------------------------------------------------------------- 打包

def build_pack(audios: list[Path], rows_list: list[list[tuple[float, float, str]]],
               durations: list[float], args, out: Path, titles: list[str] | None = None) -> int:
    media = out / "media"
    subs = out / "subtitles"
    content = out / "content"
    for d in (media, subs, content):
        d.mkdir(parents=True, exist_ok=True)
    units = []
    zh_lines = read_lines(args.zh)
    for i, (audio, rows, dur) in enumerate(zip(audios, rows_list, durations), 1):
        uid = f"u{i:03d}"
        ext = audio.suffix.lower() if audio.suffix.lower() in AUDIO_EXTS else ".mp3"
        shutil.copy2(audio, media / f"{uid}{ext}")
        lrc = rows_to_lrc(rows, zh_lines)
        (subs / f"{uid}.lrc").write_text(lrc, encoding="utf-8")
        title = (titles[i - 1] if titles and i - 1 < len(titles) else audio.stem)[:80]
        write_json(content / f"{uid}.json", {
            "unitId": uid,
            "title": title,
            "durationMs": int(dur * 1000),
            "sourceFile": audio.name,
            "backend": args.backend,
            "generatedAt": date.today().isoformat(),
            "sentenceCount": len(rows),
            "subtitleUrl": f"subtitles/{uid}.lrc",
        })
        units.append({
            "id": uid,
            "index": i,
            "title": title,
            "lessons": [i],
            "lessonLabel": f"{hhmm(int(dur * 1000))} · {len(rows)} 句",
            "audio": [{
                "variant": "main",
                "label": "原声",
                "url": f"media/{uid}{ext}",
                "lrc": f"subtitles/{uid}.lrc",
            }],
            "contentRef": f"content/{uid}.json",
            "counts": {"w": 0, "ph": 0, "g": 0, "p": 0, "ex": 0, "q": 0, "qz": 0},
        })
    notes = getattr(args, "source_note", None) or (
        f"由 CourseForge 本地自动生成（后端 {args.backend}）；音频与 LRC 都在包内，可完全离线逐句播放。"
        "中文翻译可选（--zh 逐句文本）；不上传任何素材。")
    course = {
        "schemaVersion": 1,
        "specVersion": "1.0",
        "version": "1.0.0",
        "id": args.id,
        "kind": "generated",
        "title": args.title,
        "subtitle": f"自动对齐 · {args.backend}",
        "lang": {"from": args.lang or "auto", "to": "zh"},
        "level": "",
        "tags": ["自动生成", "逐句", args.backend],
        "source": {
            "text": f"CourseForge 本地自动对齐（{args.backend}）",
            "audio": "包内 media/ 相对路径（离线）",
            "notes": notes,
            "license": LICENSE,
            "homepage": "",
        },
        "groups": [{"id": "all", "title": "全部", "range": [1, len(units)]}],
        "units": units,
    }
    write_json(out / "course.json", course)
    write_json(out / "index.json", {
        "schemaVersion": 1,
        "specVersion": "1.0",
        "type": "source-site",
        "id": f"{args.id}-packs",
        "name": args.title,
        "license": LICENSE,
        "albums": [{
            "id": args.id,
            "title": args.title,
            "kind": "generated",
            "unitCount": len(units),
            "subtitleTracks": len(units),
            "timeline": "lrc",
            "version": "1.0.0",
            "url": "course.json",
        }],
    })
    print(f"课程包 {len(units)} 单元 / {sum(len(r) for r in rows_list)} 句 -> {out / 'course.json'}")
    if args.zip:
        zip_pack(out, Path(args.zip) if args.zip is not True else out.with_suffix(".zip"))
    return 0


def zip_pack(out: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    files = [f for f in sorted(out.rglob("*"))
             if f.is_file() and f.resolve() != target.resolve() and f.suffix != ".zip"
             and f.relative_to(out).parts[0] not in ("incoming", "_work")]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(out).as_posix())
    print(f"打包 {len(files)} 个文件 -> {target} ({target.stat().st_size} bytes)")


# --------------------------------------------------------------------------- 命令

def cmd_align(args) -> int:
    audios = collect_inputs(args.input)
    if not audios:
        print("没有找到音频文件", file=sys.stderr)
        return 1
    work = Path(args.out) / "_work"
    out = Path(args.out) / "subtitles"
    out.mkdir(parents=True, exist_ok=True)
    zh_lines = read_lines(args.zh)
    for i, audio in enumerate(audios):
        try:
            wav, rows = align_one(audio, args, i, work)
            uid = f"u{i + 1:03d}"
            (out / f"{uid}.lrc").write_text(rows_to_lrc(rows, zh_lines), encoding="utf-8")
            print(f"  {audio.name} -> {len(rows)} 句 / {wav_duration(wav):.1f}s -> subtitles/{uid}.lrc")
        except Exception as e:
            print(f"  {audio.name} 对齐失败：{e}")
    return 0


def cmd_pack(args) -> int:
    audios = collect_inputs(args.audio)
    lrc_dir = Path(args.lrc)
    rows_list: list[list[tuple[float, float, str]]] = []
    for i, audio in enumerate(audios):
        candidates = [lrc_dir / f"u{i + 1:03d}.lrc", lrc_dir / f"{audio.stem}.lrc"]
        src = next((p for p in candidates if p.is_file()), None)
        if src is None:
            print(f"  跳过 {audio.name}：找不到 LRC", file=sys.stderr)
            continue
        rows_list.append(align_srt(src))
    if not rows_list:
        return 1
    durations = []
    for a in audios[:len(rows_list)]:
        try:
            wav = to_wav(a, Path(args.out) / "_work" / "probe.wav")
            durations.append(wav_duration(wav))
        except Exception:
            durations.append(0.0)
    return build_pack(audios[:len(rows_list)], rows_list, durations, args, Path(args.out))


def cmd_pipeline(args) -> int:
    inputs = list(args.input or [])
    remote = [v for v in inputs if v.startswith(("http://", "https://"))]
    local = collect_inputs([v for v in inputs if v not in remote])
    if remote:
        incoming = Path(args.out) / "incoming"
        fetch_args = argparse.Namespace(url=remote, rss=args.rss, out=str(incoming), limit=args.limit)
        if cmd_fetch(fetch_args) != 0:
            print("下载阶段没有拿到音频", file=sys.stderr)
            return 1
        local += collect_inputs([str(incoming)])
    if not local:
        print("没有可用音频", file=sys.stderr)
        return 1
    out = Path(args.out)
    work = out / "_work"
    rows_list, durations = [], []
    for i, audio in enumerate(local):
        try:
            wav, rows = align_one(audio, args, i, work)
            rows_list.append(rows)
            durations.append(wav_duration(wav))
            print(f"  {audio.name} -> {len(rows)} 句 / {durations[-1]:.1f}s")
        except Exception as e:
            print(f"  {audio.name} 对齐失败：{e}", file=sys.stderr)
            return 1
    shutil.rmtree(work, ignore_errors=True)
    return build_pack(local, rows_list, durations, args, out)


FEIYAN_API = "https://api.feiyanpod.com"


def http_get(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (LinguaForge)",
        "Referer": "https://www.feiyanpod.com/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def feiyan_episodes(isbn: str, limit: int, order: str = "") -> list[dict]:
    q = f"?limit={limit}" + (f"&order={order}" if order else "")
    data = json.loads(http_get(f"{FEIYAN_API}/channel/episodes/{isbn}{q}", timeout=40))
    return data.get("episodes") or []


def cmd_feiyan(args) -> int:
    """飞岩播客频道：逐集取签名地址 -> 下载 -> ASR 对齐 -> 课程包。"""
    out = Path(args.out)
    try:
        eps = feiyan_episodes(args.isbn, args.limit, args.order)
    except Exception as e:
        print(f"取剧集失败：{str(e)[:160]}", file=sys.stderr)
        return 1
    if not eps:
        print("没有取到剧集", file=sys.stderr)
        return 1
    incoming = out / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    work = out / "_work"
    audios, titles, rows_list, durations = [], [], [], []
    for i, ep in enumerate(eps, 1):
        dest = incoming / f"{i:03d}.mp3"
        try:
            if not dest.exists() or dest.stat().st_size < 4096:
                signed = http_get(
                    f"{FEIYAN_API}/episodes/play_auth/key/{ep.get('unique_key')}", timeout=20
                ).strip()
                if not signed.startswith("http"):
                    raise RuntimeError(f"未拿到播放地址：{signed[:80]}")
                download(signed, dest)
            wav, rows = align_one(dest, args, i - 1, work)
            audios.append(dest)
            titles.append(str(ep.get("name") or dest.stem))
            rows_list.append(rows)
            durations.append(wav_duration(wav))
            print(f"  [{i}/{len(eps)}] {str(ep.get('name'))[:42]} -> {len(rows)} 句 / {durations[-1]:.0f}s")
        except Exception as e:
            print(f"  [{i}/{len(eps)}] 失败：{str(e)[:160]}", file=sys.stderr)
            return 1
    shutil.rmtree(work, ignore_errors=True)
    args.source_note = getattr(args, "source_note", None) or (
        "音频来自 feiyanpod.com 公开接口，仅个人学习使用，请勿再分发；"
        "版权归 Coffee Break Languages / Radio Lingua。逐句字幕由本地 Whisper 自动对齐生成，可能有识别误差。")
    return build_pack(audios, rows_list, durations, args, out, titles=titles)


def cmd_doctor(_args) -> int:
    print(f"Python      : {sys.version.split()[0]}")
    print(f"ffmpeg      : {ffmpeg_bin()} -> {'OK' if run([ffmpeg_bin(), '-version']).returncode == 0 else '不可用'}")
    print(f"依赖目录    : {DEPS}")
    print(f"模型缓存    : {HF_HOME} (HF_ENDPOINT={os.environ['HF_ENDPOINT']})")
    for name, mod in [("faster-whisper", "faster_whisper"), ("FunASR", "funasr"),
                      ("torch", "torch"), ("yt-dlp", "yt_dlp")]:
        import importlib.util
        print(f"{name:<12}: {'已安装' if importlib.util.find_spec(mod) else '未安装（可选）'}")
    for label, url in [("hf-mirror", "https://hf-mirror.com"), ("ModelScope", "https://www.modelscope.cn"),
                       ("PyPI", "https://pypi.org/simple/")]:
        try:
            urllib.request.urlopen(urllib.request.Request(url, method="HEAD",
                                  headers={"User-Agent": "Mozilla/5.0"}), timeout=8).close()
            print(f"{label:<12}: 可达")
        except Exception:
            print(f"{label:<12}: 不可达")
    print("\n最快验证（无需模型）：")
    print("  python forge.py pipeline --input 001.mp3 --backend srt --srt 001.lrc --out OUT --zip")
    print("  python forge.py pipeline --input 001.mp3 --backend vad --out OUT2 --zip")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Lingua CourseForge · 音频/链接 -> 可逐句学习课程包")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="检查本机依赖与模型源")
    d.set_defaults(func=cmd_doctor)

    f = sub.add_parser("fetch", help="下载直链音频 / RSS 播客")
    f.add_argument("--url", action="append", default=[])
    f.add_argument("--rss", action="append", default=[])
    f.add_argument("--out", required=True)
    f.add_argument("--limit", type=int, default=50)
    f.set_defaults(func=cmd_fetch)

    def add_common(sp):
        sp.add_argument("--backend", choices=["whisper", "funasr", "srt", "vad"], default="whisper")
        sp.add_argument("--model", default="tiny.en", help="faster-whisper 模型名")
        sp.add_argument("--funasr-model", default="paraformer-zh")
        sp.add_argument("--funasr-chars", type=int, default=24)
        sp.add_argument("--lang", default="", help="ASR 语言，如 en / zh；留空自动判断")
        sp.add_argument("--srt", default="", help="backend=srt 时的字幕文件或目录")
        sp.add_argument("--text", default="", help="backend=vad 时的逐句文稿（每行一句）")
        sp.add_argument("--zh", default="", help="逐句中文译文（每行一句），拼成 英文 | 中文")
        sp.add_argument("--noise-db", default="-35")
        sp.add_argument("--min-silence", type=float, default=0.35)
        sp.add_argument("--min-seg", type=float, default=0.8)
        sp.add_argument("--max-seg", type=float, default=18.0)
        sp.add_argument("--title", default="自动对齐课程")
        sp.add_argument("--id", default="forge")
        sp.add_argument("--zip", nargs="?", const=True, default=False)

    a = sub.add_parser("align", help="只生成 LRC 时间轴")
    a.add_argument("--input", action="append", required=True)
    a.add_argument("--out", required=True)
    add_common(a)
    a.set_defaults(func=cmd_align)

    k = sub.add_parser("pack", help="把已有音频 + LRC 组装成课程包")
    k.add_argument("--audio", action="append", required=True)
    k.add_argument("--lrc", required=True)
    k.add_argument("--out", required=True)
    add_common(k)
    k.set_defaults(func=cmd_pack)

    pl = sub.add_parser("pipeline", help="下载 -> 自动对齐 -> 课程包")
    pl.add_argument("--input", action="append", default=[])
    pl.add_argument("--rss", action="append", default=[])
    pl.add_argument("--limit", type=int, default=50)
    pl.add_argument("--out", required=True)
    add_common(pl)
    pl.set_defaults(func=cmd_pipeline)

    fy = sub.add_parser("feiyan", help="从飞岩播客频道批量下载并自动对齐")
    fy.add_argument("--isbn", required=True, help="频道 isbn，例如 CBE 的 wkWmrjP1P5xMu1gVp6oiVD")
    fy.add_argument("--out", required=True)
    fy.add_argument("--limit", type=int, default=5)
    fy.add_argument("--order", default="", help="ascending / descending / 留空取最新")
    add_common(fy)
    fy.set_defaults(func=cmd_feiyan)

    args = p.parse_args()
    try:
        return args.func(args)
    except RuntimeError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
