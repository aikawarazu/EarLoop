"""批量 Whisper 重识别：复用 Studio 会话，逐单元版本化保存。"""
from __future__ import annotations

import re
from pathlib import Path

from lrcstudio.engine.lrc import Sentence, parse_any

from . import store

MAX_UNIT_FAILURES = 5


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip()).casefold()


def _shape(rows: list[Sentence]) -> list[str]:
    return [_norm(row.en) for row in rows]


def _local_file(sd: Path, rel: str) -> Path | None:
    rel = str(rel or "")
    if not rel or rel.startswith(("http://", "https://")):
        return None
    path = (sd / rel).resolve()
    try:
        path.relative_to(sd.resolve())
    except ValueError:
        return None
    return path if path.is_file() else None


def _target(cfg, sid: str, uid: str):
    unit = store.load_unit(cfg, sid, uid)
    sd = store.series_dir(cfg, sid)
    chosen = None
    video = None
    for track in unit.get("audio") or []:
        path = _local_file(sd, track.get("url"))
        if path is None:
            continue
        item = (track, path)
        if track.get("kind") == "video":
            if video is None:
                video = item
        else:
            chosen = item
            break
    chosen = chosen or video
    if chosen is None:
        raise RuntimeError("没有可识别的本地音频或视频")
    track, media = chosen
    pack = None
    rows: list[Sentence] = []
    for candidate in track.get("subtitles") or []:
        if candidate.get("id") == "main":
            pack = candidate
            break
    if pack is None:
        pack = next((p for p in track.get("subtitles") or [] if p.get("file")), None)
    if pack is not None:
        path = _local_file(sd, pack.get("file"))
        if path is not None:
            rows = parse_any(path.read_text(encoding="utf-8-sig", errors="replace"), path.name)
    return unit, track, pack, rows, media


def _reuse_translations(old: list[Sentence], new: list[Sentence]) -> None:
    translations: dict[str, set[str]] = {}
    for row in old:
        if row.zh:
            translations.setdefault(_norm(row.en), set()).add(row.zh)
    for row in new:
        matches = translations.get(_norm(row.en)) or set()
        if not row.zh and len(matches) == 1:
            row.zh = next(iter(matches))


def _changed(before: list[Sentence], after: list[Sentence]) -> int:
    count = abs(len(before) - len(after))
    for left, right in zip(before, after):
        if (round(left.start, 2), left.en, left.zh) != (round(right.start, 2), right.en, right.zh):
            count += 1
    return count


def asr_unit(cfg, sid: str, uid: str, studio, *, backend: str = "whisper",
             model: str = "large-v3", funasr_model: str = "paraformer-en",
             funasr_speaker: bool = True,
             lang: str = "", beam_size: int = 5, cpu_threads: int = 8,
             word_timestamps: bool = True, merge_fragments: bool = True,
             vad_min_silence_ms: int = 300, vad_speech_pad_ms: int = 100,
             log_prob_threshold: float | None = None,
             condition_on_previous_text: bool = True,
             apply: bool = True, force_save: bool = False,
             on_progress=None, cancel=None) -> dict:
    unit, track, pack, before, media = _target(cfg, sid, uid)
    opts = {"backend": backend, "lang": lang, "cpuThreads": cpu_threads}
    if backend == "funasr":
        opts.update({"funasrModel": funasr_model, "funasrSpeaker": funasr_speaker})
    else:
        opts.update({
            "model": model,
            "beamSize": beam_size,
            "wordTimestamps": word_timestamps,
            "mergeFragments": merge_fragments,
            "vadMinSilenceMs": vad_min_silence_ms,
            "vadSpeechPadMs": vad_speech_pad_ms,
            "logProbThreshold": log_prob_threshold,
            "conditionOnPreviousText": condition_on_previous_text,
        })
    result = studio.align(
        str(media),
        opts,
        on_progress=on_progress,
        cancel=cancel,
    )
    after = [Sentence.from_dict(x) for x in (result.get("sentences") or [])]
    if not after:
        raise RuntimeError(("FunASR" if backend == "funasr" else "Whisper") + " 没有识别出字幕")
    _reuse_translations(before, after)
    shape_changed = _shape(before) != _shape(after)
    changed = _changed(before, after)
    saved = None
    if apply and (changed or force_save):
        origin = (pack or {}).get("asrOriginal") or {
            "file": (pack or {}).get("file") or "",
            "version": (pack or {}).get("version") or 0,
            "sha256": (pack or {}).get("sha256") or "",
            "source": (pack or {}).get("source") or "",
        }
        saved = store.save_subtitle_rows(
            cfg, sid, uid, after, pid=(pack or {}).get("id") or "main",
            label=(pack or {}).get("label") or "英中对照",
            source=("funasr-asr" if backend == "funasr" else "whisper-asr"),
            note=(f"FunASR {funasr_model} · {cpu_threads or 'auto'} threads"
                  + (" · 话者分离" if funasr_speaker else "")
                  if backend == "funasr" else
                  f"Whisper {model} · beam {beam_size} · {cpu_threads or 'auto'} threads"
                  f" · VAD {vad_min_silence_ms}/{vad_speech_pad_ms}ms"
                  + (f" · log_prob {log_prob_threshold}"
                     if log_prob_threshold is not None else "")
                  + ("" if condition_on_previous_text else " · 关闭跨段上下文")),
            track_id=track.get("id"), deactivate_content=shape_changed,
            metadata={"asrOriginal": origin, "merge": None})
    warnings = []
    content_deactivated = bool(apply and shape_changed and unit.get("contentRef"))
    if content_deactivated:
        warnings.append("句序或文本已变化，旧教材已停用并保留原文件，请重新生成教材")
    return {
        "before": len(before),
        "after": len(after),
        "changed": changed,
        "shapeChanged": shape_changed,
        "contentDeactivated": content_deactivated,
        "warnings": warnings,
        "pack": saved,
    }


def asr_series(cfg, sid: str, studio, *, backend: str = "whisper",
               model: str = "large-v3", funasr_model: str = "paraformer-en",
               funasr_speaker: bool = True, lang: str = "",
               beam_size: int = 5, cpu_threads: int = 8,
               word_timestamps: bool = True, merge_fragments: bool = True,
               vad_min_silence_ms: int = 300, vad_speech_pad_ms: int = 100,
               log_prob_threshold: float | None = None,
               condition_on_previous_text: bool = True,
               apply: bool = True, unit_ids: list[str] | None = None,
               on_progress=None, on_detail=None, on_unit=None, cancel=None) -> dict:
    series = store.load_series(cfg, sid)
    units = series.get("units") or []
    if unit_ids:
        wanted = {str(x) for x in unit_ids}
        units = [unit for unit in units if str(unit.get("id") or "") in wanted]
    total = len(units)
    ok = failed = changed = before_count = after_count = deactivated = 0
    fail_streak = 0
    aborted = ""
    details: list[dict] = []
    errors: list[dict] = []
    for index, summary in enumerate(units, 1):
        uid = summary.get("id") or ""
        title = summary.get("title") or uid
        if cancel is not None and cancel.is_set():
            aborted = "已取消"
            break
        if on_progress:
            on_progress(index - 1, total, title)
        if on_unit:
            on_unit(uid, {"status": "running", "stage": "asr"}, "开始单元")

        def sub(pct, note, _index=index, _title=title):
            if on_detail:
                on_detail(_index - 1 + max(0.0, min(100.0, float(pct))) / 100.0,
                          total, _title, note)

        try:
            result = asr_unit(
                cfg, sid, uid, studio, backend=backend, model=model,
                funasr_model=funasr_model, funasr_speaker=funasr_speaker,
                lang=lang, beam_size=beam_size, cpu_threads=cpu_threads,
                word_timestamps=word_timestamps, merge_fragments=merge_fragments,
                vad_min_silence_ms=vad_min_silence_ms,
                vad_speech_pad_ms=vad_speech_pad_ms,
                log_prob_threshold=log_prob_threshold,
                condition_on_previous_text=condition_on_previous_text,
                apply=apply, on_progress=sub, cancel=cancel)
            ok += 1
            fail_streak = 0
            changed += int(result.get("changed") or 0)
            before_count += int(result.get("before") or 0)
            after_count += int(result.get("after") or 0)
            deactivated += int(bool(result.get("contentDeactivated")))
            details.append({
                "unitId": uid,
                "title": title,
                "before": result.get("before"),
                "after": result.get("after"),
                "changed": result.get("changed"),
                "contentDeactivated": result.get("contentDeactivated"),
                "warnings": result.get("warnings") or [],
            })
            if on_unit:
                on_unit(uid, {"action": "result", "result": details[-1]}, "单元完成")
        except Exception as exc:
            if cancel is not None and cancel.is_set():
                aborted = "已取消"
                break
            failed += 1
            fail_streak += 1
            errors.append({"unitId": uid, "title": title, "error": str(exc)})
            if on_unit:
                on_unit(uid, {"action": "fail", "error": str(exc),
                              "stage": "asr"}, "单元失败")
            if fail_streak >= MAX_UNIT_FAILURES:
                aborted = f"连续 {fail_streak} 个单元失败，已中止"
                errors.append({"unitId": "", "title": "", "error": aborted})
                break
        if on_progress:
            on_progress(index, total, title)
    return {
        "seriesId": sid,
        "op": "asr",
        "backend": backend,
        "model": funasr_model if backend == "funasr" else model,
        "total": total,
        "ok": ok,
        "failed": failed,
        "changed": changed,
        "sentencesBefore": before_count,
        "sentencesAfter": after_count,
        "contentDeactivated": deactivated,
        "aborted": aborted,
        "units": details,
        "errors": errors,
    }
