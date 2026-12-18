"""StudioSession：把引擎编排成一次「打开素材 → 对齐 → 编辑 → 导出」的会话。

桌面壳（pywebview）与 HTTP 壳都只依赖本类，不各自实现业务逻辑。
"""
from __future__ import annotations

import hashlib
import re
import shutil
import sys
import threading
import uuid
from pathlib import Path
from typing import Callable, Iterable

from lrcstudio import __version__
from lrcstudio.engine import ai as ai_mod
from lrcstudio.engine.align import (AUDIO_EXTS, MEDIA_EXTS, SUB_EXTS, align_audio,
                                    backend_status, extract_audio, is_video,
                                    probe_duration, waveform)
from lrcstudio.engine.enrich import enrich as enrich_rows
from lrcstudio.engine.env import hf_home, model_options
from lrcstudio.engine.lrc import (Sentence, check_timeline, finish, parse_any,
                                  stats, to_lrc, to_srt, to_vtt)
from lrcstudio.engine.pack import build_pack, safe_id, verify_pack, zip_pack

Emit = Callable[[str, object], None]
MediaUrl = Callable[[object], str]


def _sentences(raw) -> list[Sentence]:
    return [Sentence.from_dict(x) for x in (raw or [])]


def _safe_name(name: str, fallback: str = "upload") -> str:
    name = Path(name or "").name.strip().replace("\x00", "")
    return name or fallback


def _float_or_none(value) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


class StudioSession:
    """一个会话对应一个工作目录/输出目录；HTTP 下每个进程一个，桌面下一个窗口一个。"""

    def __init__(self, work: Path, output: Path, *, emit: Emit | None = None,
                 media_url: MediaUrl | None = None, allow_any_path: bool = True) -> None:
        self.work = Path(work).resolve()
        self.output = Path(output).resolve()
        self.media_url: MediaUrl = media_url or (lambda p: "")
        self.allow_any_path = allow_any_path
        self._emit_cb = emit or (lambda name, payload: None)
        self._cancel = threading.Event()
        self._ai_cancel = threading.Event()
        self._align_lock = threading.Lock()
        self.uploads = self.work / "uploads"
        self.work.mkdir(parents=True, exist_ok=True)
        self.output.mkdir(parents=True, exist_ok=True)
        self.uploads.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ 基础
    def emit(self, name: str, payload) -> None:
        try:
            self._emit_cb(name, payload)
        except Exception:
            pass

    def _guard(self, path: str | Path) -> Path:
        p = Path(path).expanduser()
        if not self.allow_any_path:
            root = self.work.resolve()
            try:
                p.resolve().relative_to(root)
            except Exception as exc:
                raise PermissionError("HTTP 模式只允许访问本次会话的工作目录") from exc
        return p

    def env(self) -> dict:
        return {
            "version": __version__,
            "backends": backend_status(),
            "models": model_options(),
            "hfHome": str(hf_home()),
            "root": str(self.work.parent),
            "output": str(self.output),
            "platform": sys.platform,
            "mode": "http" if not self.allow_any_path else "desktop",
        }

    # ------------------------------------------------------------ 上传
    def upload(self, name: str, stream: Iterable[bytes], *, limit: int = 4 * 1024 ** 3) -> dict:
        """流式落盘到 work/uploads，返回 {path,name,size,sha256,ext}。"""
        display = _safe_name(name)
        ext = Path(display).suffix.lower()
        uid = uuid.uuid4().hex[:8]
        # 每次上传独立目录，保留原始文件名：音频与同名 .lrc 才能按 stem 自动配对
        folder = self.uploads / uid
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / display
        digest = hashlib.sha256()
        size = 0
        with target.open("wb") as fh:
            for chunk in stream:
                if not chunk:
                    continue
                size += len(chunk)
                if size > limit:
                    fh.close()
                    target.unlink(missing_ok=True)
                    raise ValueError(f"文件超过上限：{limit // (1024 ** 3)} GB")
                digest.update(chunk)
                fh.write(chunk)
        if not size:
            target.unlink(missing_ok=True)
            raise ValueError("空文件")
        return {
            "path": str(target),
            "name": display,
            "size": size,
            "sha256": digest.hexdigest(),
            "ext": ext.lstrip("."),
        }

    # ------------------------------------------------------------ 读取素材
    def load(self, path: str) -> dict:
        p = self._guard(path)
        if not p.is_file():
            raise RuntimeError(f"文件不存在：{p}")

        video = is_video(p)
        if video:
            self.emit("progress", {"value": 3, "note": "提取音轨…"})
            try:
                audio_path = extract_audio(p, self.work)
            except Exception:
                self.emit("progress", {"value": 0, "note": ""})
                raise
        else:
            audio_path = p

        self.emit("progress", {"value": 6, "note": "读取波形…"})
        try:
            duration = probe_duration(audio_path)
            wf = waveform(audio_path)
        finally:
            self.emit("progress", {"value": 0, "note": ""})

        return {
            "path": str(audio_path),
            "source": str(p),
            "name": p.name,
            "stem": p.stem,
            "ext": p.suffix.lower().lstrip("."),
            "fileUrl": self.media_url(audio_path),
            "sourceUrl": self.media_url(p),
            "duration": duration,
            "waveform": wf,
            "size": audio_path.stat().st_size,
            "isVideo": video,
        }

    def read_subtitle(self, path: str) -> dict:
        p = self._guard(path)
        if not p.is_file():
            raise RuntimeError(f"字幕文件不存在：{p}")
        return self.read_subtitle_text(
            p.read_text(encoding="utf-8-sig", errors="replace"), p.name)

    def read_subtitle_text(self, text: str, name: str = "subtitle") -> dict:
        rows = finish(parse_any(text or "", name))
        if not rows:
            raise RuntimeError(f"{name} 里没解析出句子")
        return {
            "name": name,
            "sentences": [s.to_dict() for s in rows],
            "stats": stats(rows),
        }

    # ------------------------------------------------------------ 对齐
    def align(self, audio_path: str, opts: dict | None = None, *,
              on_progress=None, cancel=None) -> dict:
        opts = opts or {}
        p = self._guard(audio_path)
        last = [0.0]

        def int_opt(key: str, default: int) -> int:
            value = opts.get(key)
            return default if value in (None, "") else int(value)

        def progress(value, note=""):
            if self._cancel.is_set() or (cancel is not None and cancel.is_set()):
                raise RuntimeError("已取消")
            if value - last[0] >= 0.5:
                last[0] = value
                self.emit("progress", {"value": round(value, 1), "note": note})
            if on_progress is not None:
                on_progress(value, note)

        with self._align_lock:
            self._cancel.clear()
            try:
                rows = align_audio(
                    p,
                    opts.get("backend") or "srt",
                    self.work,
                    subtitle=self._guard(opts["subtitle"]) if opts.get("subtitle") else None,
                    text_file=self._guard(opts["text"]) if opts.get("text") else None,
                    model=opts.get("model") or "tiny.en",
                    lang=opts.get("lang") or "",
                    funasr_model=opts.get("funasrModel") or "paraformer-en",
                    funasr_speaker=bool(opts.get("funasrSpeaker", True)),
                    noise_db=str(opts.get("noiseDb") or "-35"),
                    min_silence=float(opts.get("minSilence") or 0.35),
                    min_seg=float(opts.get("minSeg") or 0.8),
                    max_seg=float(opts.get("maxSeg") or 18.0),
                    beam_size=int(opts.get("beamSize") or 5),
                    cpu_threads=int(opts.get("cpuThreads") or 0),
                    word_timestamps=bool(opts.get("wordTimestamps", True)),
                    merge_fragments=bool(opts.get("mergeFragments", True)),
                    vad_min_silence_ms=int_opt("vadMinSilenceMs", 300),
                    vad_speech_pad_ms=int_opt("vadSpeechPadMs", 100),
                    log_prob_threshold=_float_or_none(opts.get("logProbThreshold")),
                    condition_on_previous_text=bool(
                        opts.get("conditionOnPreviousText", True)),
                    on_progress=progress,
                )
            finally:
                self.emit("progress", {"value": 0, "note": ""})
        return {
            "sentences": [s.to_dict() for s in rows],
            "duration": probe_duration(p),
            "backend": opts.get("backend") or "srt",
            "stats": stats(rows),
        }

    def cancel_align(self) -> bool:
        self._cancel.set()
        return True

    def probe(self, path: str) -> dict:
        p = self._guard(path)
        return {
            "duration": probe_duration(p),
            "isVideo": is_video(p),
            "ext": p.suffix.lower().lstrip("."),
        }

    # ------------------------------------------------------------ AI
    def ai_config(self) -> dict:
        cfg = ai_mod.load_config()
        cfg["models"] = []
        cfg["resolvedModel"] = ""
        return cfg

    def ai_save(self, patch: dict | None = None) -> dict:
        return ai_mod.save_config(patch or {})

    def ai_reset_prompts(self) -> dict:
        return ai_mod.reset_prompts()

    def ai_models(self, base_url: str = "", api_key: str = "") -> dict:
        cfg = ai_mod.load_config()
        url = (base_url or cfg.get("baseUrl") or "").strip()
        key = api_key if api_key else (cfg.get("apiKey") or "")
        model = (cfg.get("model") or "").strip()
        models = ai_mod.list_models(url, key, force=True)
        return {
            "baseUrl": url,
            "models": models,
            "configured": model,
            "resolved": ai_mod.resolve_model({**cfg, "baseUrl": url, "model": model}),
        }

    def ai_test(self, patch: dict | None = None) -> dict:
        cfg = ai_mod.load_config()
        for k, v in (patch or {}).items():
            if v not in (None, ""):
                cfg[k] = v
        return ai_mod.test_connection(cfg)

    def ai_parse(self, payload: dict | None = None) -> dict:
        payload = payload or {}
        rows = _sentences(payload.get("sentences"))
        if not rows:
            raise RuntimeError("当前没有句子可解析")

        cfg = ai_mod.load_config()
        for key in ("baseUrl", "model", "apiKey", "promptFix", "promptReseg",
                    "batchSize", "temperature"):
            if payload.get(key) not in (None, ""):
                cfg[key] = payload[key]

        cancel = threading.Event()
        self._ai_cancel = cancel
        last = [0.0]

        def progress(value, note=""):
            if cancel.is_set():
                raise RuntimeError("已取消")
            if value - last[0] >= 2 or value >= 100:
                last[0] = value
                self.emit("progress", {"value": round(value, 1), "note": note})

        try:
            result = ai_mod.process(
                rows, cfg, payload.get("mode") or cfg.get("mode") or "fix",
                on_progress=progress, cancel=cancel)
        finally:
            self.emit("progress", {"value": 0, "note": ""})

        if payload.get("saveConfig", True):
            ai_mod.save_config({k: cfg[k] for k in
                                ("baseUrl", "model", "apiKey", "promptFix",
                                 "promptReseg", "batchSize", "temperature",
                                 "mode") if k in cfg})
        return result

    def ai_cancel(self) -> bool:
        self._ai_cancel.set()
        return True

    def enrich(self, payload: dict | None = None) -> dict:
        payload = payload or {}
        rows = _sentences(payload.get("sentences"))
        parts = payload.get("parts")
        if isinstance(parts, str):
            parts = {x.strip() for x in re.split(r"[,，]", parts) if x.strip()}
        elif parts:
            parts = set(parts)
        else:
            parts = None

        cfg = ai_mod.load_config()
        for key in ("baseUrl", "model", "apiKey", "temperature"):
            if payload.get(key) not in (None, ""):
                cfg[key] = payload[key]

        cancel = threading.Event()
        self._ai_cancel = cancel
        last = [0.0]

        def progress(value, note=""):
            if cancel.is_set():
                raise RuntimeError("已取消")
            if value - last[0] >= 2 or value >= 100:
                last[0] = value
                self.emit("progress", {"value": round(value, 1), "note": note})

        try:
            return enrich_rows(
                rows, cfg, parts=parts,
                title=payload.get("title") or "",
                unit_id=payload.get("unitId") or "",
                on_progress=progress, cancel=cancel)
        finally:
            self.emit("progress", {"value": 0, "note": ""})

    # ------------------------------------------------------------ 体检
    def check(self, payload: dict) -> dict:
        rows = _sentences(payload.get("sentences"))
        duration = float(payload.get("duration") or 0)
        return {"issues": check_timeline(rows, duration), "stats": stats(rows)}

    # ------------------------------------------------------------ 导出文本
    def export_text(self, payload: dict, target: str | Path | None = None) -> dict:
        kind = (payload.get("kind") or "lrc").lower()
        rows = _sentences(payload.get("sentences"))
        if not rows:
            raise RuntimeError("没有句子可导出")
        fmt = {"lrc": to_lrc, "srt": to_srt, "vtt": to_vtt}.get(kind)
        if not fmt:
            raise RuntimeError(f"不支持的格式：{kind}")
        text = fmt(rows)
        if target is None:
            return {"cancelled": False, "text": text, "sentences": len(rows), "kind": kind}
        out = Path(target)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        return {"cancelled": False, "path": str(out), "sentences": len(rows), "kind": kind}

    # ------------------------------------------------------------ 导出课程包
    def export_pack(self, payload: dict, out_dir: str | Path | None = None) -> dict:
        units_raw = payload.get("units") or []
        if not units_raw:
            raise RuntimeError("没有可打包的音频")
        meta = dict(payload.get("meta") or {})
        title = (meta.get("title") or "未命名课程").strip()
        course_id = safe_id(meta.get("id") or title)
        root = Path(out_dir or self.output)
        out = root / course_id
        if out.exists():
            shutil.rmtree(out, ignore_errors=True)

        units = []
        for u in units_raw:
            rows = _sentences(u.get("sentences"))
            audio = Path(u["audio"]) if u.get("audio") else None
            video = Path(u["video"]) if u.get("video") else None
            if not rows and not video:
                continue
            units.append({
                "audio": audio,
                "video": video,
                "title": u.get("title") or (audio or video or Path("unit")).stem,
                "sentences": rows,
                "duration": float(u.get("duration") or 0),
                "kind": "video" if (video and not audio) else "audio",
                "poster": Path(u["poster"]) if u.get("poster") else None,
                "content": u.get("content") or None,
                "external_video": u.get("externalVideo") or None,
                "lessons": u.get("lessons") or None,
                "subtitles": u.get("subtitles") or None,
                "segmentation": u.get("segmentation") or {"mode": "auto"},
            })
        if not units:
            raise RuntimeError("所有素材都没有句子或视频，无法打包")

        self.emit("progress", {"value": 1, "note": "打包中…"})
        try:
            course = build_pack(units, {
                "id": course_id,
                "title": title,
                "subtitle": meta.get("subtitle") or "",
                "lang_from": meta.get("langFrom") or "auto",
                "lang_to": meta.get("langTo") or "zh",
                "backend": meta.get("backend") or "srt",
                "notes": meta.get("notes") or "",
                "level": meta.get("level") or "",
                "tags": meta.get("tags") or [],
                "license": meta.get("license") or "",
                "source": meta.get("source") or {},
                "media": meta.get("media") or {},
                "lesson_video_map": meta.get("lessonVideoMap") or {},
            }, out, on_progress=lambda p, n: self.emit(
                "progress", {"value": p, "note": n}))
        finally:
            self.emit("progress", {"value": 0, "note": ""})

        report = verify_pack(out)
        zip_path = None
        if payload.get("zip"):
            zip_path = str(zip_pack(out, root / f"{course_id}.zip"))

        return {
            "path": str(out),
            "zip": zip_path,
            "title": course.get("title", ""),
            "kind": course.get("kind", ""),
            "units": len(course.get("units") or []),
            "sentences": sum(len(u["sentences"]) for u in units),
            "verify": report,
        }

    def verify_dir(self, path: str) -> dict:
        return verify_pack(Path(path))
