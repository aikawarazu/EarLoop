"""对齐后端：把音频变成句级时间轴。四种方式，全部在本机执行，不联网、不上传。

  srt      已有 LRC / SRT / VTT，直接解析，不需要模型
  vad      ffmpeg silencedetect 按静音切边界，可配逐行文稿
  whisper  faster-whisper，英文推荐
  funasr   FunASR Paraformer，中文 / 中英混讲推荐

所有后端统一返回 list[Sentence]，交给 core.lrc.finish 规范化。
"""
from __future__ import annotations

import array
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from .env import FUNASR_MODELS, cached_models, ensure_deps_on_path, hf_home, model_options
from .lrc import Sentence, clean_text, finish, parse_any, read_lines

AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma")
VIDEO_EXTS = (".mp4", ".m4v", ".mkv", ".mov", ".avi", ".webm", ".flv",
              ".wmv", ".ts", ".mpg", ".mpeg", ".rmvb")
MEDIA_EXTS = AUDIO_EXTS + VIDEO_EXTS
SUB_EXTS = (".lrc", ".srt", ".vtt")
WAVE_BUCKETS = 1400
WAVE_RATE = 2000
_whisper_model = None
_whisper_model_key = None
_whisper_lock = threading.Lock()


def ffmpeg_bin() -> str:
    return os.environ.get("LRC_STUDIO_FFMPEG") or (shutil.which("ffmpeg") or "ffmpeg")


def has_ffmpeg() -> bool:
    return shutil.which(ffmpeg_bin()) is not None


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    """ffmpeg 输出先落临时文件再解码：避开 Windows 下 PIPE 按 GBK 解码崩溃。"""
    fd, name = tempfile.mkstemp(prefix="lrcstudio-", suffix=".log")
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
        raise RuntimeError(
            f"ffmpeg 转码失败：{src.name} → {dst.name}"
            f"（rc={r.returncode}，bin={ffmpeg_bin()}，stderr {len(r.stderr)} 字节）"
            f"\n{r.stderr[-400:]}")
    return dst


def probe_duration(path) -> float:
    """只读时长，不解码。ffmpeg -i 的输出走临时文件，规避编码问题。"""
    p = Path(path)
    if not p.is_file():
        return 0.0
    r = run([ffmpeg_bin(), "-i", str(p)])
    m = re.search(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", r.stderr)
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def is_video(path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTS


def extract_audio(src, work) -> Path:
    """从视频里抽出音轨，产出可直接播放的 m4a。

    优先直接复制音频流——几秒完成且无损；容器不兼容时（AC3 / DTS 等）
    才回退成 AAC 重编码。结果按源路径哈希缓存，重复载入不重复抽。
    """
    src, work = Path(src), Path(work)
    key = hashlib.md5(str(src.resolve()).encode("utf-8")).hexdigest()[:8]
    dst = work / f"{src.stem}-{key}.m4a"
    if dst.is_file() and dst.stat().st_size > 1024 and dst.stat().st_mtime >= src.stat().st_mtime:
        return dst

    dst.parent.mkdir(parents=True, exist_ok=True)
    r = run([ffmpeg_bin(), "-y", "-i", str(src), "-vn", "-c:a", "copy",
             "-movflags", "+faststart", str(dst)])
    if r.returncode == 0 and dst.is_file() and dst.stat().st_size > 1024:
        return dst

    r = run([ffmpeg_bin(), "-y", "-i", str(src), "-vn", "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(dst)])
    if r.returncode != 0 or not dst.is_file() or dst.stat().st_size <= 1024:
        raise RuntimeError(f"无法从视频中提取音轨：{src.name}\n{r.stderr[-400:]}")
    return dst


def waveform(path, buckets: int = WAVE_BUCKETS) -> list[float]:
    """抽峰值波形给界面画图。返回 0..1 的数组，长度不超过 buckets。"""
    p = Path(path)
    if not p.is_file():
        return []
    r = subprocess.run(
        [ffmpeg_bin(), "-v", "error", "-i", str(p), "-ac", "1", "-ar", str(WAVE_RATE),
         "-f", "s16le", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    raw = r.stdout or b""
    if len(raw) < 4:
        return []
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    n = len(samples)
    step = max(1, n // buckets)
    out: list[float] = []
    for i in range(0, n, step):
        chunk = samples[i:i + step]
        if not chunk:
            continue
        out.append(min(1.0, max(max(chunk), -min(chunk)) / 32768.0))
    return out[:buckets]


# --------------------------------------------------------------------- 后端

def backend_status() -> list[dict]:
    """探测各后端可用性，供界面显示。用 find_spec 只看装没装，不实际导入。"""
    have_ffmpeg = has_ffmpeg()
    ensure_deps_on_path()
    whisper = importlib.util.find_spec("faster_whisper") is not None
    cached = cached_models()
    if whisper:
        hint = ("本地 CPU 运行 · 已缓存 " + " / ".join(cached)) if cached \
            else "本地 CPU 运行 · 首次使用需下载模型"
    else:
        hint = "未找到 faster-whisper，见 requirements.txt"
    funasr_py = funasr_worker_python()
    if funasr_py is not None:
        funasr_hint = f"本地 CPU 运行 · {funasr_py.parent.parent.name} · 英文实测弱于 Whisper"
    elif importlib.util.find_spec("funasr") is not None:
        funasr_hint = "本地 CPU 运行 · 直接导入 funasr"
    else:
        funasr_hint = "未找到 FunASR 环境，见 .toolchain/funasr-venv"
    return [
        {"id": "srt", "name": "套用已有字幕", "ready": True,
         "hint": "LRC / SRT / VTT 直接解析，不需要模型"},
        {"id": "vad", "name": "静音切句（只出边界）", "ready": have_ffmpeg,
         "hint": "ffmpeg 按静音切分，只出边界；可配逐行文稿" if have_ffmpeg
         else "找不到 ffmpeg，请先安装并加入 PATH"},
        {"id": "funasr", "name": "FunASR 转写（话者分离）", "ready": funasr_py is not None
         or importlib.util.find_spec("funasr") is not None, "hint": funasr_hint},
        {"id": "whisper", "name": "Whisper 转写（生成字幕）", "ready": whisper,
         "hint": hint},
    ]


def align_subtitle(text: str, name: str) -> list[Sentence]:
    rows = parse_any(text, name)
    if not rows:
        raise RuntimeError(f"{name} 里没有解析出任何句子")
    return finish(rows)


def _assign_texts(bounds: list[tuple[float, float]], texts: list[str] | None,
                  duration: float) -> list[Sentence]:
    """把逐行文稿分配到切好的时间区间。

    行数与段数相等时一一对应；否则按累计字符比例映射到时间轴，
    再按区间取行——比单纯按序号填更稳，不会因为切句多一段就整体错位。
    """
    if not texts:
        return [Sentence(a, b, "", "") for a, b in bounds]
    clean = [clean_text(t) for t in texts]
    if len(clean) == len(bounds):
        return [Sentence(a, b, t, "") for (a, b), t in zip(bounds, clean)]

    total = sum(max(1, len(t)) for t in clean) or 1
    stamps: list[float] = []
    acc = 0
    for t in clean:
        stamps.append(acc / total * duration)
        acc += max(1, len(t))

    out: list[Sentence] = []
    for i, (a, b) in enumerate(bounds):
        last = i == len(bounds) - 1
        picked = [t for t, s in zip(clean, stamps)
                  if a - 0.001 <= s < b - 0.001 or (last and s >= a - 0.001)]
        out.append(Sentence(a, b, " ".join(x for x in picked if x), ""))
    return out


def align_vad(wav: Path, noise_db: str = "-35", min_silence: float = 0.35,
              min_seg: float = 0.8, max_seg: float = 18.0,
              texts: list[str] | None = None) -> list[Sentence]:
    """无模型兜底：按静音切句。"""
    r = run([ffmpeg_bin(), "-i", str(wav), "-af",
             f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"])
    log = r.stderr
    starts = [float(x) for x in re.findall(r"silence_start:\s*([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", log)]
    duration = probe_duration(wav)

    bounds: list[tuple[float, float]] = []
    cursor = 0.0
    for s in starts:
        e = next((x for x in ends if x > s), None)
        if s - cursor >= min_seg:
            bounds.append((cursor, s))
        cursor = e if e is not None else s
    if duration - cursor >= min_seg:
        bounds.append((cursor, duration))
    if not bounds:
        bounds = [(0.0, duration)]

    split: list[tuple[float, float]] = []
    for a, b in bounds:
        t = a
        while b - t > max_seg:
            split.append((t, t + max_seg))
            t += max_seg
        if b - t >= min_seg:
            split.append((t, b))
    if not split:
        split = bounds
    return _assign_texts(split, texts, duration or split[-1][1])


def _valid_stamp(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _terminal(text: str) -> bool:
    return bool(re.search(r"[.!?。！？…][\"'”’」』）)]*$", text.strip()))


_SENTENCE_END = re.compile(r"[.!?。！？…][\"'”’」』）)]*$")
_ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.",
                  "st.", "vs.", "etc.", "e.g.", "i.e."}


def _join_words(words) -> str:
    parts: list[str] = []
    for word in words:
        token = str(getattr(word, "word", "") or "")
        if not token:
            continue
        if (parts and not token[0].isspace() and parts[-1][-1:].isalnum()
                and token[0].isalnum()):
            parts.append(" ")
        parts.append(token)
    return clean_text("".join(parts))


def _word_sentences(text: str, words) -> list[Sentence] | None:
    joined = _join_words(words)
    if re.sub(r"\s+", "", joined).casefold() != re.sub(r"\s+", "", text).casefold():
        return None
    groups: list[list] = []
    current: list = []
    for word in words:
        current.append(word)
        token = str(getattr(word, "word", "") or "").strip()
        if _SENTENCE_END.search(token) and token.casefold() not in _ABBREVIATIONS:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    rows: list[Sentence] = []
    for group in groups:
        value = _join_words(group)
        if value:
            rows.append(Sentence(float(group[0].start), float(group[-1].end), value, ""))
    return rows


def _join_fragment(left: Sentence, right: Sentence) -> str:
    if left.en.endswith("-"):
        return left.en + right.en.lstrip()
    return left.en + " " + right.en.lstrip()


def _should_merge(left: Sentence, right: Sentence) -> bool:
    if _terminal(left.en) or not re.match(r"[a-z]", right.en.lstrip()):
        return False
    if len(right.en.split()) > 3 or not (_terminal(right.en) or left.en.endswith("-")):
        return False
    if right.start - left.end > 1.5:
        return False
    combined = _join_fragment(left, right)
    return (right.end - left.start <= 20.0
            and len(combined.split()) <= 60
            and bool(combined.strip()))


def repair_whisper_segments(segments, *, correct_boundaries: bool = True,
                            merge_fragments: bool = True) -> list[Sentence]:
    rows: list[Sentence] = []
    for item in segments:
        text = clean_text(getattr(item, "text", "") or "")
        if not text:
            continue
        start, end = float(item.start), float(item.end)
        words = list(getattr(item, "words", None) or [])
        words = [w for w in words
                 if _valid_stamp(getattr(w, "start", None))
                 and _valid_stamp(getattr(w, "end", None))]
        if correct_boundaries and words:
            split_rows = _word_sentences(text, words)
            if split_rows:
                rows.extend(split_rows)
                continue
            first_start = float(words[0].start)
            last_end = float(words[-1].end)
            if start - 2.0 <= first_start <= end + 1.0:
                start = first_start
            if last_end >= start and last_end <= end + 2.0:
                end = last_end
        if end <= start + 0.02:
            end = start + 0.05
        rows.append(Sentence(start, end, text, ""))

    rows.sort(key=lambda row: row.start)
    if correct_boundaries:
        for i in range(len(rows) - 1):
            cap = rows[i + 1].start - 0.02
            if rows[i].end > cap:
                rows[i].end = max(rows[i].start + 0.01, cap)

    if not merge_fragments:
        return rows
    merged: list[Sentence] = []
    for row in rows:
        if merged and _should_merge(merged[-1], row):
            previous = merged[-1]
            previous.en = _join_fragment(previous, row)
            previous.end = row.end
            if row.zh:
                previous.zh = previous.zh + row.zh
        else:
            merged.append(row)
    return merged


# 句界音频能量对齐：Whisper 的 word timestamps 通常有几十毫秒误差，
# 在连读处会把上一句尾音带进下一句。这里不依赖任何课程/语言数据，
# 只用 16k mono PCM16 的短时 RMS 谷值微调相邻句边界。
BOUNDARY_SNAP_STEP_MS = 5
BOUNDARY_SNAP_SEARCH_MS = 50
BOUNDARY_SNAP_CONTEXT_MS = 60
BOUNDARY_SNAP_RATIO = 0.5
BOUNDARY_SNAP_GAP_S = 0.02


def _pcm16_samples(wav: Path) -> array.array | None:
    """读取 16kHz/mono/PCM16；格式不符时返回 None，让调用方安全跳过对齐。"""
    import wave
    try:
        with wave.open(str(wav), "rb") as handle:
            if handle.getframerate() != 16000 or handle.getnchannels() != 1:
                return None
            if handle.getsampwidth() != 2:
                return None
            data = handle.readframes(handle.getnframes())
    except (OSError, EOFError, wave.Error):
        return None
    samples = array.array("h")
    if samples.itemsize != 2:
        return None
    samples.frombytes(data)
    return samples


def _rms_envelope(samples: array.array, step_ms: int) -> list[float]:
    hop = max(1, int(16000 * step_ms / 1000))
    envelope: list[float] = []
    for start in range(0, len(samples) - hop + 1, hop):
        total = 0
        for value in samples[start:start + hop]:
            total += value * value
        envelope.append(math.sqrt(total / hop))
    return envelope


def snap_sentence_boundaries(
    sentences: list[Sentence], wav: Path, *, enabled: bool = True,
    step_ms: int = BOUNDARY_SNAP_STEP_MS,
    search_ms: int = BOUNDARY_SNAP_SEARCH_MS,
    context_ms: int = BOUNDARY_SNAP_CONTEXT_MS,
    ratio_limit: float = BOUNDARY_SNAP_RATIO,
    gap_s: float = BOUNDARY_SNAP_GAP_S,
) -> list[Sentence]:
    """把句界微调到附近的短时能量谷值；无明确谷值时不改。"""
    rows = list(sentences)
    if not enabled or len(rows) < 2:
        return rows

    samples = _pcm16_samples(Path(wav))
    if samples is None:
        return rows
    envelope = _rms_envelope(samples, step_ms)
    if not envelope:
        return rows

    search = max(1, int(search_ms / step_ms))
    context = max(1, int(context_ms / step_ms))
    min_shift_s = step_ms / 1000.0
    max_shift_s = search_ms / 1000.0

    for index in range(len(rows) - 1):
        boundary = float(rows[index + 1].start)
        center = int(round(boundary * 1000 / step_ms))
        low = max(0, center - search)
        high = min(len(envelope), center + search + 1)
        candidate = low + min(range(high - low), key=lambda offset: envelope[low + offset])

        left_from = max(0, candidate - context)
        right_to = min(len(envelope), candidate + context + 1)
        left = max(envelope[left_from:candidate], default=0.0)
        right = max(envelope[candidate + 1:right_to], default=0.0)
        ratio = envelope[candidate] / max(1.0, min(left, right))
        snapped = candidate * step_ms / 1000.0

        shift = abs(snapped - boundary)
        if ratio > ratio_limit or not min_shift_s <= shift <= max_shift_s:
            continue
        if snapped <= float(rows[index].start) + 0.1:
            continue
        if snapped >= float(rows[index + 1].end) - 0.1:
            continue

        rows[index + 1].start = round(snapped, 3)
        rows[index].end = round(max(float(rows[index].start) + 0.01, snapped - gap_s), 3)

    return rows


def align_whisper(wav: Path, model: str = "tiny.en", lang: str = "",
                  on_progress=None, *, beam_size: int = 5, cpu_threads: int = 0,
                  word_timestamps: bool = True,
                  merge_fragments: bool = True,
                  snap_boundaries: bool = True,
                  vad_min_silence_ms: int = 300,
                  vad_speech_pad_ms: int = 100,
                  log_prob_threshold: float | None = None,
                  condition_on_previous_text: bool = True) -> list[Sentence]:
    global _whisper_model, _whisper_model_key
    ensure_deps_on_path()
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError(
            "找不到 faster-whisper。安装：python -m pip install faster-whisper") from e

    root = hf_home()
    known = cached_models()
    if model not in known and on_progress:
        on_progress(1.0, f"首次使用，正在下载 {model} …")
    if on_progress:
        on_progress(3.0, "加载模型")

    threads = max(0, int(cpu_threads or 0))
    key = (model, threads)
    kwargs: dict = {
        "vad_filter": True,
        "vad_parameters": {
            "min_silence_duration_ms": max(0, int(vad_min_silence_ms)),
            "speech_pad_ms": max(0, int(vad_speech_pad_ms)),
        },
        "beam_size": max(1, int(beam_size or 5)),
        "word_timestamps": bool(word_timestamps),
        "condition_on_previous_text": bool(condition_on_previous_text),
    }
    # 默认不传 log_prob_threshold，保持 faster-whisper 自带默认值（-1.0）。
    if log_prob_threshold is not None:
        kwargs["log_prob_threshold"] = float(log_prob_threshold)
    if lang:
        kwargs["language"] = lang
    if on_progress:
        on_progress(6.0, "转写中")

    raw = []
    with _whisper_lock:
        if _whisper_model is None or _whisper_model_key != key:
            _whisper_model = WhisperModel(
                model, device="cpu", compute_type="int8",
                download_root=str(root), cpu_threads=threads, num_workers=1)
            _whisper_model_key = key
        segments, info = _whisper_model.transcribe(str(wav), **kwargs)
        total = float(getattr(info, "duration", 0) or 0)
        for item in segments:
            if not clean_text(getattr(item, "text", "") or ""):
                continue
            raw.append(item)
            if on_progress and total > 0:
                on_progress(max(6.0, min(99.0, float(item.end) / total * 100.0)),
                            f"{len(raw)} 句")
    rows = repair_whisper_segments(
        raw, correct_boundaries=word_timestamps, merge_fragments=merge_fragments)
    return snap_sentence_boundaries(rows, wav, enabled=snap_boundaries)


def funasr_worker_python() -> Path | None:
    """独立的 FunASR 环境；找不到时返回 None，调用方可退回进程内导入。"""
    raw = os.environ.get("LRC_STUDIO_FUNASR_PYTHON")
    base = Path(__file__).resolve().parents[3] / ".toolchain" / "funasr-venv"
    candidates = []
    if raw:
        candidates.append(Path(raw))
    candidates += [base / "Scripts" / "python.exe", base / "bin" / "python"]
    for item in candidates:
        if item.is_file():
            return item
    return None


def _funasr_sentences(data: dict) -> list[Sentence]:
    """把 FunASR 的 sentence_info 转成 Sentence，并保留话者标签。"""
    rows: list[Sentence] = []
    for item in data.get("sentence_info") or []:
        text = clean_text(item.get("text") or "")
        if not text:
            continue
        start = float(item.get("start") or 0.0) / 1000.0
        end = float(item.get("end") or 0.0) / 1000.0
        spk = item.get("spk")
        speaker = f"S{int(spk) + 1}" if isinstance(spk, int) else (str(spk) if spk is not None else "")
        rows.append(Sentence(start, max(end, start + 0.05), text, "", speaker))
    return rows


def align_funasr(wav: Path, model: str = "paraformer-en", speaker: bool = True,
                 lang: str = "", threads: int = 0, on_progress=None) -> list[Sentence]:
    """FunASR Paraformer：句级时间戳 + cam++ 话者分离。

    优先在独立 venv 里跑 worker，避免 torch / numpy 与 faster-whisper 的
    依赖目录冲突；找不到独立环境时退回进程内导入（旧行为）。
    """
    python = funasr_worker_python()
    if python is None:
        return _align_funasr_inprocess(wav, model, speaker, on_progress)

    if on_progress:
        on_progress(5.0, "加载 FunASR")
    worker = Path(__file__).with_name("funasr_worker.py")
    with tempfile.TemporaryDirectory(prefix="lrcstudio-funasr-") as tmp:
        out = Path(tmp) / "result.json"
        cmd = [
            str(python), str(worker), "--wav", str(wav), "--out", str(out),
            "--model", model, "--lang", lang or "",
            "--threads", str(max(1, int(threads or 4))),
        ]
        if speaker:
            cmd.append("--speaker")
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("MODELSCOPE_CACHE", str(Path.home() / ".cache" / "modelscope"))
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not out.is_file():
            detail = (r.stderr or r.stdout or "").strip()
            raise RuntimeError(
                f"FunASR 转写失败（rc={r.returncode}，模型 {model}）"
                + (f"\n{detail[-800:]}" if detail else ""))
        data = json.loads(out.read_text(encoding="utf-8"))
    rows = [Sentence(float(x["start"]), float(x["end"]), clean_text(x.get("text", "")),
                     "", str(x.get("speaker") or ""))
            for x in data.get("sentences") or [] if clean_text(x.get("text", ""))]
    if on_progress:
        on_progress(98.0, f"{len(rows)} 句")
    if not rows:
        raise RuntimeError("FunASR 没有识别出字幕")
    return rows


def _align_funasr_inprocess(wav: Path, model: str, speaker: bool,
                            on_progress=None) -> list[Sentence]:
    try:
        from funasr import AutoModel
    except ImportError as e:
        raise RuntimeError(
            "未找到 FunASR。请创建 .toolchain/funasr-venv 并安装 torch / funasr，"
            "或设置 LRC_STUDIO_FUNASR_PYTHON") from e
    if on_progress:
        on_progress(5.0, "加载模型")
    model_name = "iic/SenseVoiceSmall" if model in ("sensevoice", "sensevoice-small") else model
    kwargs = {"model": model_name, "vad_model": "fsmn-vad",
              "hub": "ms", "disable_update": True,
              "vad_kwargs": {"max_single_segment_time": 8000}}
    if model_name.endswith(("paraformer-en", "paraformer-zh")) or model.startswith("paraformer"):
        kwargs["punc_model"] = "ct-punc"
    if speaker:
        kwargs.update({"spk_model": "cam++", "spk_mode": "vad_segment",
                       "max_num_spks": 8})
    m = AutoModel(**kwargs)
    if on_progress:
        on_progress(25.0, "转写中")
    res = m.generate(input=str(wav), sentence_timestamp=True,
                     output_timestamp=True, return_spk_res=speaker,
                     use_itn=True, disable_pbar=True)
    data = res[0] if res else {}
    rows = _funasr_sentences(data)
    if rows:
        return rows

    text = clean_text(data.get("text", ""))
    stamps = data.get("timestamp") or []
    if not text or not stamps:
        return []
    out: list[Sentence] = []
    buf, start = "", None
    for i, ch in enumerate(re.sub(r"\s+", "", text)):
        pair = stamps[min(i, len(stamps) - 1)]
        ms = float(pair[0]) if isinstance(pair, (list, tuple)) and pair else 0.0
        if start is None:
            start = ms / 1000.0
        buf += ch
        if ch in "。！？.!?" or len(buf) >= 24:
            out.append(Sentence(start, ms / 1000.0 + 0.3, buf, ""))
            buf, start = "", None
    if buf:
        last = stamps[-1]
        last_ms = float(last[0]) if isinstance(last, (list, tuple)) and last else 0.0
        out.append(Sentence(start or 0.0, last_ms / 1000.0 + 0.3, buf, ""))
    return out


def find_subtitle_for(audio: Path) -> Path | None:
    """同名字幕自动匹配：001.mp3 -> 001.lrc / 001.srt / 001.vtt"""
    for ext in SUB_EXTS:
        cand = audio.with_suffix(ext)
        if cand.is_file():
            return cand
    return None


def align_audio(audio: Path, backend: str, work: Path, index: int = 1,
                subtitle: Path | None = None, text_file: Path | None = None,
                model: str = "tiny.en", lang: str = "", funasr_model: str = "paraformer-en",
                funasr_speaker: bool = True,
                noise_db: str = "-35", min_silence: float = 0.35,
                min_seg: float = 0.8, max_seg: float = 18.0,
                on_progress=None, *, beam_size: int = 5, cpu_threads: int = 0,
                word_timestamps: bool = True,
                merge_fragments: bool = True,
                snap_boundaries: bool = True,
                vad_min_silence_ms: int = 300,
                vad_speech_pad_ms: int = 100,
                log_prob_threshold: float | None = None,
                condition_on_previous_text: bool = True) -> list[Sentence]:
    """统一入口：音频 + 后端参数 -> 句子列表。"""
    a = Path(audio)
    if not a.is_file():
        raise RuntimeError(f"找不到音频：{a}")

    if backend == "srt":
        src = Path(subtitle) if subtitle else find_subtitle_for(a)
        if not src or not Path(src).is_file():
            raise RuntimeError(f"{a.name} 找不到同名字幕，请手动指定")
        return align_subtitle(Path(src).read_text(encoding="utf-8-sig", errors="replace"),
                              Path(src).name)

    wav = to_wav(a, Path(work) / f"{index:03d}.wav")
    if backend == "vad":
        return align_vad(wav, noise_db, min_silence, min_seg, max_seg,
                         read_lines(str(text_file) if text_file else None))
    if backend == "whisper":
        return align_whisper(
            wav, model=model, lang=lang, on_progress=on_progress,
            beam_size=beam_size, cpu_threads=cpu_threads,
            word_timestamps=word_timestamps, merge_fragments=merge_fragments,
            snap_boundaries=snap_boundaries,
            vad_min_silence_ms=vad_min_silence_ms,
            vad_speech_pad_ms=vad_speech_pad_ms,
            log_prob_threshold=log_prob_threshold,
            condition_on_previous_text=condition_on_previous_text)
    if backend == "funasr":
        return align_funasr(wav, model=funasr_model, speaker=funasr_speaker,
                            lang=lang, threads=cpu_threads, on_progress=on_progress)
    raise RuntimeError(f"未知后端：{backend}")
