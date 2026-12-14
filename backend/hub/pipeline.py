"""生成教材流水线：ASR → 语义纠错 → 合并同句 → 语义分段 → 教材内容。"""
from __future__ import annotations

from lrcstudio.engine import ai as ai_mod
from lrcstudio.engine.lrc import Sentence

from . import ai_ops, asr, store

STAGES = (
    "asr", "fix", "merge", "chapters", "zh", "words", "phrases",
    "grammar", "questions", "quiz", "summary",
)
CONTENT_STAGES = ("zh", "words", "phrases", "grammar", "questions", "quiz", "summary")
STAGE_LABELS = {
    "asr": "重新识别字幕",
    "fix": "语义纠错",
    "merge": "智能合并同句",
    "chapters": "生成章节",
    "zh": "生成译文",
    "words": "重点词",
    "phrases": "短语",
    "grammar": "语法",
    "questions": "理解题",
    "quiz": "测验",
    "summary": "摘要 / 讲解",
}
MAX_UNIT_FAILURES = 5


class StageError(RuntimeError):
    """单元内某阶段失败，附带阶段信息供任务结果展示。"""

    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage


WARNING_RULES = (
    ("丢弃词条（原文没有）", "word_not_in_source", "词条词形不匹配"),
    ("丢弃词条（seg 越界）", "word_seg_out_of_range", "词条句号越界"),
    ("丢弃词条（没有释义）", "word_no_meaning", "词条缺释义"),
    ("丢弃短语", "phrase_not_in_source", "短语不在原文"),
    ("AI 漏返回", "fix_missing_indices", "纠错漏返回"),
    ("AI 重复返回", "fix_duplicate_indices", "纠错重复返回"),
    ("AI 合并/丢弃", "fix_dropped_sentences", "纠错删句"),
    ("已跳过失败阶段", "stage_skipped", "阶段已跳过"),
)


def warning_details(warnings) -> list[dict]:
    """把文本警告附上稳定 code，便于前端分类展示。"""
    out = []
    for warning in warnings or []:
        text = str(warning)
        code, label = "other", "其他"
        for needle, found_code, found_label in WARNING_RULES:
            if needle in text:
                code, label = found_code, found_label
                break
        out.append({"code": code, "label": label, "message": text})
    return out


def normalize_stages(value) -> list[str]:
    if isinstance(value, str):
        items = [x.strip() for x in value.split(",") if x.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(x).strip() for x in value if str(x).strip()]
    else:
        items = []
    unknown = [x for x in items if x not in STAGES]
    if unknown:
        raise ValueError("未知生成阶段：" + ", ".join(unknown))
    selected = set(items)
    ordered = [stage for stage in STAGES if stage in selected]
    if not ordered:
        raise ValueError("请至少选择一个生成阶段")
    return ordered


def _origin(pack: dict) -> dict:
    return pack.get("asrOriginal") or {
        "file": pack.get("file") or "",
        "version": pack.get("version") or 0,
        "sha256": pack.get("sha256") or "",
        "source": pack.get("source") or "",
    }


def pipeline_unit(cfg, sid: str, uid: str, studio, stages: list[str], *,
                  model: str | None = None, asr_model: str = "large-v3",
                  asr_backend: str = "whisper", funasr_model: str = "paraformer-en",
                  funasr_speaker: bool = True,
                  lang: str = "",
                  beam_size: int = 5, cpu_threads: int = 8,
                  word_timestamps: bool = True, merge_fragments: bool = True,
                  vad_min_silence_ms: int = 300, vad_speech_pad_ms: int = 100,
                  log_prob_threshold: float | None = None,
                  condition_on_previous_text: bool = True,
                  on_progress=None, on_unit=None, cancel=None) -> dict:
    stages = normalize_stages(stages)
    ai_cfg = ai_ops.ai_config(model)
    details: list[dict] = []
    warnings: list[str] = []
    content_deactivated = False
    merged = 0
    chapter_count = 0
    before_count = after_count = 0
    content_stats: dict = {}

    for stage_index, stage in enumerate(stages):
        if cancel is not None and cancel.is_set():
            raise RuntimeError("已取消")
        if on_unit:
            on_unit(uid, {"status": "running", "stage": stage},
                    "开始阶段：" + STAGE_LABELS[stage])

        def sub(pct, note, _stage=stage, _index=stage_index):
            if on_progress:
                value = (_index + max(0.0, min(100.0, float(pct))) / 100.0) / len(stages) * 100.0
                on_progress(value, STAGE_LABELS[_stage] + (" · " + note if note else ""))

        if stage == "asr":
            result = asr.asr_unit(
                cfg, sid, uid, studio, backend=asr_backend, model=asr_model,
                funasr_model=funasr_model, funasr_speaker=funasr_speaker,
                lang=lang, beam_size=beam_size, cpu_threads=cpu_threads,
                word_timestamps=word_timestamps, merge_fragments=merge_fragments,
                vad_min_silence_ms=vad_min_silence_ms,
                vad_speech_pad_ms=vad_speech_pad_ms,
                log_prob_threshold=log_prob_threshold,
                condition_on_previous_text=condition_on_previous_text,
                apply=True, force_save=True, on_progress=sub, cancel=cancel)
            details.append({"stage": stage, **result})
            warnings.extend(result.get("warnings") or [])
            content_deactivated = content_deactivated or bool(result.get("contentDeactivated"))
            continue

        unit, track, pack, rows, _path = store.get_subtitle(cfg, sid, uid, "main")
        if not rows:
            raise StageError(stage, "这个单元还没有字幕，无法继续生成")
        if stage_index == 0:
            before_count = len(rows)

        if stage == "fix":
            previous = len(rows)
            fixed = ai_ops.fix_unit(
                cfg, sid, uid, "main", mode="ai", apply=False,
                cancel=cancel, model=model, on_progress=sub,
                track_id=track.get("id"), allow_drop=False)
            rows = [Sentence.from_dict(x) for x in fixed.get("sentences") or []]
            if len(rows) != previous:
                raise StageError(
                    "fix",
                    f"语义纠错改变了句数（{previous} → {len(rows)} 句），"
                    "已拒绝写入；后续阶段未执行")
            if fixed.get("changed"):
                store.save_subtitle_rows(
                    cfg, sid, uid, rows, pid="main",
                    label=pack.get("label") or "英中对照",
                    source="ai-fix", note="语义纠错",
                    track_id=track.get("id"))
            details.append({"stage": stage, "changed": fixed.get("changed") or 0,
                            "warnings": fixed.get("warnings") or []})
            continue

        if stage == "merge":
            result = ai_mod.merge_sentences(rows, ai_cfg, on_progress=sub, cancel=cancel)
            merged_rows = [Sentence.from_dict(x) for x in result.get("sentences") or []]
            groups = result.get("groups") or []
            if not merged_rows or len(merged_rows) > len(rows):
                raise StageError("merge", "模型返回了无效的合并结果，未写入；后续阶段未执行")
            shape_changed = len(merged_rows) != len(rows)
            if shape_changed:
                store.save_subtitle_rows(
                    cfg, sid, uid, merged_rows, pid="main",
                    label=pack.get("label") or "英中对照",
                    source="ai-merge",
                    note=f"智能合并 {len(rows) - len(merged_rows)} 句",
                    track_id=track.get("id"),
                    deactivate_content=True,
                    preserve_segmentation=False,
                    metadata={"merge": {"baseFile": pack.get("file") or "",
                                        "baseVersion": pack.get("version") or 0,
                                        "groups": groups}})
                merged = len(rows) - len(merged_rows)
                content_deactivated = content_deactivated or bool(unit.get("contentRef"))
            details.append({"stage": stage, "before": len(rows),
                            "after": len(merged_rows), "merged": merged,
                            "groups": groups})
            continue

        if stage == "chapters":
            result = ai_mod.chapter_sentences(rows, ai_cfg, on_progress=sub, cancel=cancel)
            chapters = result.get("chapters") or []
            if not chapters:
                raise StageError("chapters", "模型没有返回有效的章节，未写入；后续阶段未执行")
            segmentation = dict(pack.get("segmentation") or {})
            segmentation["chapters"] = chapters
            segmentation["chapterMinutes"] = result.get("targetMinutes") or 5
            store.save_subtitle_segmentation(
                cfg, sid, uid, "main", segmentation,
                note=f"生成章节 {len(chapters)} 章", track_id=track.get("id"))
            chapter_count = len(chapters)
            details.append({"stage": stage, "chapters": chapter_count})
            continue

        if stage in CONTENT_STAGES:
            parts = [item for item in stages[stage_index:] if item in CONTENT_STAGES]
            result = ai_ops.enrich_unit(
                cfg, sid, uid, "main", parts=parts, fix_mode="none",
                apply=True, cancel=cancel, model=model, on_progress=sub,
                track_id=track.get("id"))
            content_stats = result.get("stats") or {}
            details.append({"stage": "content", "parts": parts,
                            "counts": result.get("counts") or {},
                            "stats": content_stats,
                            "warnings": result.get("warnings") or []})
            warnings.extend(result.get("warnings") or [])
            break

    _unit, _track, _pack, final_rows, _path = store.get_subtitle(cfg, sid, uid, "main")
    after_count = len(final_rows)
    return {
        "unitId": uid,
        "stages": details,
        "before": before_count or after_count,
        "after": after_count,
        "merged": merged,
        "chapters": chapter_count,
        "contentDeactivated": content_deactivated,
        "stats": content_stats,
        "warnings": list(dict.fromkeys(warnings)),
        "warningDetails": warning_details(list(dict.fromkeys(warnings))),
    }


def pipeline_series(cfg, sid: str, studio, stages: list[str], *,
                    model: str | None = None, asr_model: str = "large-v3",
                    asr_backend: str = "whisper", funasr_model: str = "paraformer-en",
                    funasr_speaker: bool = True,
                    lang: str = "",
                    beam_size: int = 5, cpu_threads: int = 8,
                    word_timestamps: bool = True, merge_fragments: bool = True,
                    vad_min_silence_ms: int = 300, vad_speech_pad_ms: int = 100,
                    log_prob_threshold: float | None = None,
                    condition_on_previous_text: bool = True,
                    unit_ids: list[str] | None = None, strict: bool = False,
                    unit_stages: dict[str, list[str]] | None = None,
                    on_progress=None, on_detail=None, on_unit=None, cancel=None) -> dict:
    stages = normalize_stages(stages)
    series = store.load_series(cfg, sid)
    units = series.get("units") or []
    if unit_ids:
        wanted = {str(x) for x in unit_ids}
        units = [unit for unit in units if str(unit.get("id") or "") in wanted]
    total = len(units)
    ok = failed = merged = chapters = deactivated = skipped = 0
    fail_streak = 0
    aborted = ""
    details: list[dict] = []
    errors: list[dict] = []
    for index, summary in enumerate(units, 1):
        uid = summary.get("id") or ""
        title = summary.get("title") or uid
        # 失败续跑：只跑该单元失败阶段及之后的阶段，未指定的单元沿用完整阶段
        active_stages = list((unit_stages or {}).get(uid) or stages)
        if not active_stages:
            active_stages = list(stages)
        if cancel is not None and cancel.is_set():
            aborted = "已取消"
            break
        if on_progress:
            on_progress(index - 1, total, title)
        if on_unit:
            on_unit(uid, {"status": "running", "stage": active_stages[0]},
                    "开始单元")

        def sub(pct, note, _index=index, _title=title):
            if on_detail:
                on_detail(_index - 1 + max(0.0, min(100.0, float(pct))) / 100.0,
                          total, _title, note)

        def record_ok(result):
            nonlocal ok, fail_streak, merged, chapters, deactivated
            ok += 1
            fail_streak = 0
            merged += int(result.get("merged") or 0)
            chapters += int(result.get("chapters") or 0)
            deactivated += int(bool(result.get("contentDeactivated")))
            details.append({"unitId": uid, "title": title, **result})
            if on_unit:
                on_unit(uid, {"action": "result", "result": details[-1]}, "单元完成")

        try:
            result = pipeline_unit(
                cfg, sid, uid, studio, active_stages,
                model=model, asr_model=asr_model,
                asr_backend=asr_backend, funasr_model=funasr_model,
                funasr_speaker=funasr_speaker,
                lang=lang, beam_size=beam_size, cpu_threads=cpu_threads,
                word_timestamps=word_timestamps, merge_fragments=merge_fragments,
                vad_min_silence_ms=vad_min_silence_ms,
                vad_speech_pad_ms=vad_speech_pad_ms,
                log_prob_threshold=log_prob_threshold,
                condition_on_previous_text=condition_on_previous_text,
                on_progress=sub, on_unit=on_unit, cancel=cancel)
            record_ok(result)
        except Exception as exc:
            if cancel is not None and cancel.is_set():
                aborted = "已取消"
                break
            stage = getattr(exc, "stage", "")
            # 默认降级：跳过失败阶段，用当前字幕继续后面的阶段，避免一个阶段毁掉整个单元。
            if not strict and stage in STAGES:
                rest = [s for s in active_stages
                        if STAGES.index(s) > STAGES.index(stage)]
                if rest:
                    try:
                        done_stages = (active_stages.index(stage)
                                       if stage in active_stages else 0)
                        base = done_stages / len(active_stages) * 100.0
                        span = len(rest) / len(active_stages)

                        def rest_progress(pct, note, _base=base, _span=span):
                            sub(_base + max(0.0, min(100.0, float(pct))) * _span, note)

                        partial = pipeline_unit(
                            cfg, sid, uid, studio, rest, model=model, asr_model=asr_model,
                            asr_backend=asr_backend, funasr_model=funasr_model,
                            funasr_speaker=funasr_speaker,
                            lang=lang, beam_size=beam_size, cpu_threads=cpu_threads,
                            word_timestamps=word_timestamps, merge_fragments=merge_fragments,
                            vad_min_silence_ms=vad_min_silence_ms,
                            vad_speech_pad_ms=vad_speech_pad_ms,
                            log_prob_threshold=log_prob_threshold,
                            condition_on_previous_text=condition_on_previous_text,
                            on_progress=rest_progress, on_unit=on_unit, cancel=cancel)
                        note = f"已跳过失败阶段：{STAGE_LABELS[stage]}（{exc}）"
                        partial["warnings"] = [note] + list(partial.get("warnings") or [])
                        partial["skippedStage"] = stage
                        partial["recovered"] = True
                        skipped += 1
                        record_ok(partial)
                        if on_progress:
                            on_progress(index, total, title)
                        continue
                    except Exception as exc2:
                        exc = exc2
                        if cancel is not None and cancel.is_set():
                            aborted = "已取消"
                            break
                        stage = getattr(exc, "stage", "") or stage
            failed += 1
            fail_streak += 1
            errors.append({
                "unitId": uid,
                "title": title,
                "error": str(exc),
                "stage": stage,
                "stageLabel": STAGE_LABELS.get(stage, "") if stage else "",
            })
            if on_unit:
                on_unit(uid, {"action": "fail", "error": str(exc),
                              "stage": stage}, "单元失败")
            if fail_streak >= MAX_UNIT_FAILURES:
                aborted = f"连续 {fail_streak} 个单元失败，已中止"
                errors.append({"unitId": "", "title": "", "error": aborted})
                break
        if on_progress:
            on_progress(index, total, title)

    all_warnings = []
    for unit in details:
        all_warnings.extend(unit.get("warnings") or [])
    counts, labels = {}, {}
    for item in warning_details(all_warnings):
        counts[item["code"]] = counts.get(item["code"], 0) + 1
        labels[item["code"]] = item["label"]
    warning_summary = [
        {"code": code, "label": labels[code], "count": count}
        for code, count in sorted(counts.items())
    ]
    return {
        "seriesId": sid,
        "op": "pipeline",
        "stages": stages,
        "total": total,
        "ok": ok,
        "failed": failed,
        "skipped": skipped,
        "merged": merged,
        "chapters": chapters,
        "contentDeactivated": deactivated,
        "aborted": aborted,
        "units": details,
        "errors": errors,
        "warningSummary": warning_summary,
    }
