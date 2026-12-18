"""一键纠错 / 一键丰富：复用 lrcstudio.engine，不另写提示词或模型调用。"""
from __future__ import annotations

from lrcstudio.engine import ai as ai_mod
from lrcstudio.engine.enrich import CHUNK_CHARS, CHUNK_SEGMENTS
from lrcstudio.engine.enrich import enrich as enrich_rows
from lrcstudio.engine.global_plan_v2 import DEFAULT_BATCH_PAGES, adapt_layout
from lrcstudio.engine.lrc import Sentence, check_timeline

from . import store

DEFAULT_PARTS = ("zh", "words", "phrases", "grammar", "questions", "quiz", "summary")
MAX_UNIT_FAILURES = 5

# 生成教材时先在后台纠错；如果用户选择“保留现有译文”，用这版提示词只改英文。
PROMPT_FIX_KEEP_ZH = """你是一名专业的字幕校对编辑，负责清洗和纠错英文，但不要改动中文译文。

对输入的每一句：
1. 清洗：删除 uh、um、you know 这类口头禅、无意义重复、ASR 幻觉和 [Music] 这类非语音标注。
2. 纠错：修正拼写、大小写、标点；改正常见的同音误识；数字统一写成阿拉伯数字；保留专有名词。
3. 中文：原样返回输入里的 zh；输入 zh 为空就返回空字符串，不要补译。
4. 保真：不合并、不拆分句子，不增删意思。

硬性要求：
- 输出句数必须与输入完全相同，每句的 i 原样带回。
- 只输出 JSON 数组，不要 Markdown 代码块，不要任何解释文字。
- 格式：[{"i":0,"en":"纠错后的英文","zh":"原文中文"}]"""


def ai_config(model: str | None = None) -> dict:
    """读取 AI 配置；传入 model 时只覆盖本次调用，不写回配置文件。"""
    cfg = ai_mod.load_config()
    name = str(model or "").strip()
    if name:
        cfg["model"] = name
    return cfg


def rules_fix(rows: list[Sentence], duration: float = 0, *,
              keep_empty: bool = False) -> list[Sentence]:
    """确定性的时间轴修补：排序、补 end、去空行、夹到时长内。"""
    out = [Sentence(x.start, x.end, x.en, x.zh) for x in rows
           if keep_empty or not x.is_empty()]
    out.sort(key=lambda s: (s.start, s.end))
    for i, s in enumerate(out):
        s.start = max(0.0, float(s.start or 0))
        if duration > 0:
            s.start = min(s.start, max(0.0, duration - 0.05))
        end = float(s.end or 0)
        if i + 1 < len(out):
            nxt = max(0.0, float(out[i + 1].start or 0))
            if end <= s.start or end > nxt:
                end = max(s.start + 0.1, nxt - 0.01)
        elif duration > 0:
            if end <= s.start or end > duration:
                end = min(duration, s.start + 4.0)
        if end <= s.start:
            end = s.start + max(0.3, min(4.0, (duration - s.start) if duration else 2.0))
        s.end = round(end, 3)
        s.start = round(s.start, 3)
    return out


def fix_unit(cfg, sid: str, uid: str, pid: str = "main", *,
             mode: str = "rules", apply: bool = True, cancel=None,
             model: str | None = None, on_progress=None,
             keep_zh: bool = False, track_id: str | None = None,
             allow_drop: bool = True) -> dict:
    unit, track, pack, rows, path = store.get_subtitle(cfg, sid, uid, pid, track_id=track_id)
    duration = float(unit.get("duration") or 0)
    before = [s.to_dict() for s in rows]
    warnings: list[str] = []
    modes = {"rules", "ai"} if mode == "both" else ({mode} if mode in ("rules", "ai") else {"rules"})

    if "rules" in modes:
        rows = rules_fix(rows, duration, keep_empty=not allow_drop)
    if "ai" in modes:
        ai_cfg = ai_config(model)
        if keep_zh:
            ai_cfg["promptFix"] = PROMPT_FIX_KEEP_ZH
        if not allow_drop:
            base = str(ai_cfg.get("promptFix") or ai_mod.PROMPT_FIX)
            ai_cfg["promptFix"] = base + ("\n特别注意：本次调用禁止删除任何句子；"
                                          "即使是非语音标注也原样返回 en 和 zh，"
                                          "不要返回空字符串。")
        result = ai_mod.process(rows, ai_cfg, "fix", cancel=cancel,
                                on_progress=on_progress, allow_drop=allow_drop)
        rows = [Sentence.from_dict(x) for x in result.get("sentences") or []]
        # 即使用户选了“保留现有译文”，也以本地原文为准，避免模型擅自改写中文。
        if keep_zh and len(rows) == len(before):
            for s, b in zip(rows, before):
                s.zh = b.get("zh") or ""
        warnings = []
        if result.get("dropped"):
            warnings.append(f"AI 合并/丢弃：{result['dropped']} 句（索引 {result.get('droppedIndices')}）")
        if result.get("missing"):
            warnings.append(f"AI 漏返回：{result['missing']} 句，已保留原文（索引 {result.get('missingIndices')}）")
        if result.get("duplicates"):
            warnings.append(f"AI 重复返回：{result['duplicates']} 句，取首条（索引 {result.get('duplicateIndices')}）")
        # AI 之后再过一遍规则，保证时间轴闭合
        rows = rules_fix(rows, duration, keep_empty=not allow_drop)

    after = [s.to_dict() for s in rows]
    # 字幕最终存成 LRC，LRC 只有起点，没有终点；终点每次都会由下一句起点重建。
    # 因此比较时不能把 end 算成变更，否则每点一次规则纠错都会报告“全量变更”，
    # 而且即使没有任何实际修改也会生成一个新的字幕版本。
    changed = sum(1 for a, b in zip(before, after)
                  if a.get("start") != b.get("start")
                  or a.get("en") != b.get("en") or a.get("zh") != b.get("zh"))
    changed += abs(len(before) - len(after))
    saved = None
    if apply and rows and changed:
        saved = store.save_subtitle_rows(
            cfg, sid, uid, rows, pid=pid, label=pack.get("label") or "英中对照",
            source=f"fix-{mode}", note="一键纠错", track_id=track.get("id"))
    issues = check_timeline(rows, duration)
    return {
        "mode": mode,
        "before": len(before),
        "after": len(rows),
        "changed": changed,
        "warnings": warnings,
        "issues": issues,
        "sentences": [s.to_dict() for s in rows],
        "pack": saved,
    }


def fix_series(cfg, sid: str, mode: str = "rules", *,
               pid: str = "main", apply: bool = True,
               unit_ids: list[str] | None = None,
               on_progress=None, on_detail=None, on_unit=None, cancel=None,
               model: str | None = None) -> dict:
    """按单元顺序纠错；可只处理选中的单元。连续失败会熔断。"""
    series = store.load_series(cfg, sid)
    units = series.get("units") or []
    if unit_ids:
        wanted = {str(x) for x in unit_ids}
        units = [u for u in units if str(u.get("id") or "") in wanted]
    total = len(units)
    ok = failed = changed = 0
    fail_streak = 0
    aborted = ""
    details: list[dict] = []
    errors: list[dict] = []
    for i, summary in enumerate(units, 1):
        uid = summary.get("id") or ""
        title = summary.get("title") or uid
        if cancel is not None and cancel.is_set():
            aborted = "已取消"
            break
        if on_progress:
            on_progress(i - 1, total, title)
        if on_unit:
            on_unit(uid, {"status": "running", "stage": "fix"}, "开始单元")

        def sub(pct, note, _i=i, _title=title):
            if on_detail:
                on_detail(_i - 1 + max(0.0, min(100.0, float(pct))) / 100.0,
                          total, _title, note)

        try:
            result = fix_unit(cfg, sid, uid, pid, mode=mode, apply=apply,
                              cancel=cancel, model=model, on_progress=sub)
            ok += 1
            fail_streak = 0
            changed += int(result.get("changed") or 0)
            details.append({
                "unitId": uid,
                "title": title,
                "changed": result.get("changed"),
                "warnings": result.get("warnings") or [],
            })
            if on_unit:
                on_unit(uid, {"action": "result", "result": details[-1]}, "单元完成")
        except Exception as exc:
            failed += 1
            fail_streak += 1
            errors.append({"unitId": uid, "title": title, "error": str(exc)})
            if on_unit:
                on_unit(uid, {"action": "fail", "error": str(exc),
                              "stage": "fix"}, "单元失败")
            if fail_streak >= MAX_UNIT_FAILURES:
                aborted = f"连续 {fail_streak} 个单元失败，已中止"
                errors.append({"unitId": "", "title": "", "error": aborted})
                break
        if on_progress:
            on_progress(i, total, title)
    return {
        "seriesId": sid,
        "op": "fix",
        "mode": mode,
        "total": total,
        "ok": ok,
        "failed": failed,
        "changed": changed,
        "aborted": aborted,
        "units": details,
        "errors": errors,
    }


def enrich_series(cfg, sid: str, *, pid: str = "main", apply: bool = True,
                  parts: list[str] | str | None = None,
                  fix_mode: str = "both",
                  unit_ids: list[str] | None = None,
                  on_progress=None, on_detail=None, on_unit=None, cancel=None,
                  model: str | None = None) -> dict:
    """按单元顺序生成教材（默认先纠错）；可只处理选中的单元。"""
    series = store.load_series(cfg, sid)
    units = series.get("units") or []
    if unit_ids:
        wanted = {str(x) for x in unit_ids}
        units = [u for u in units if str(u.get("id") or "") in wanted]
    total = len(units)
    ok = failed = fixed = 0
    fail_streak = 0
    aborted = ""
    totals = {"words": 0, "phrases": 0, "grammar": 0,
              "questions": 0, "quiz": 0}
    details: list[dict] = []
    errors: list[dict] = []
    for i, summary in enumerate(units, 1):
        uid = summary.get("id") or ""
        title = summary.get("title") or uid
        if cancel is not None and cancel.is_set():
            aborted = "已取消"
            break
        if on_progress:
            on_progress(i - 1, total, title)
        if on_unit:
            on_unit(uid, {"status": "running", "stage": "enrich"}, "开始单元")

        def sub(pct, note, _i=i, _title=title):
            if on_detail:
                on_detail(_i - 1 + max(0.0, min(100.0, float(pct))) / 100.0,
                          total, _title, note)

        try:
            result = enrich_unit(cfg, sid, uid, pid, parts=parts, apply=apply,
                                 fix_mode=fix_mode, cancel=cancel, model=model,
                                 on_progress=sub)
            counts = result.get("counts") or {}
            for key in totals:
                totals[key] += int(counts.get(key) or 0)
            changed = int((result.get("fix") or {}).get("changed") or 0)
            fixed += changed
            ok += 1
            fail_streak = 0
            details.append({
                "unitId": uid,
                "title": title,
                "counts": counts,
                "fixChanged": changed,
                "warnings": result.get("warnings") or [],
            })
            if on_unit:
                on_unit(uid, {"action": "result", "result": details[-1]}, "单元完成")
        except Exception as exc:
            failed += 1
            fail_streak += 1
            errors.append({"unitId": uid, "title": title, "error": str(exc)})
            if on_unit:
                on_unit(uid, {"action": "fail", "error": str(exc),
                              "stage": "enrich"}, "单元失败")
            if fail_streak >= MAX_UNIT_FAILURES:
                aborted = f"连续 {fail_streak} 个单元失败，已中止"
                errors.append({"unitId": "", "title": "", "error": aborted})
                break
        if on_progress:
            on_progress(i, total, title)
    return {
        "seriesId": sid,
        "op": "enrich",
        "total": total,
        "ok": ok,
        "failed": failed,
        "fixed": fixed,
        "aborted": aborted,
        "counts": totals,
        "units": details,
        "errors": errors,
    }


def _merge_generated_content(existing: dict, generated: dict, wanted: set[str]) -> dict:
    """只覆盖本次选中的模块；未选中的教材块原样保留。

    engine 的 enrich 每次都返回一份完整 content（未生成的数组为空），
    直接保存会把“只生成译文”变成清空词表/短语/语法/题目。
    """
    merged = dict(existing or {})
    merged.update({k: v for k, v in (generated or {}).items()
                   if k in ("schemaVersion", "unitId", "title", "text")})
    for key in ("words", "phrases", "grammar", "questions", "quiz"):
        if key in wanted:
            merged[key] = (generated or {}).get(key) or []
    if "summary" in wanted:
        merged["lead"] = (generated or {}).get("lead") or {}
        merged["translation"] = (generated or {}).get("translation") or ""
    meta = dict((existing or {}).get("_meta") or {})
    ai_meta = dict(meta.get("ai") or {})
    ai_meta.update(((generated or {}).get("_meta") or {}).get("ai") or {})
    meta.update((generated or {}).get("_meta") or {})
    meta["ai"] = ai_meta
    merged["_meta"] = meta
    return merged


def _parts_set(parts: list[str] | str | set[str] | None) -> set[str]:
    if isinstance(parts, str):
        return {x.strip() for x in parts.replace("，", ",").split(",") if x.strip()}
    if parts:
        return set(parts)
    return set(DEFAULT_PARTS)


def enrich_unit(cfg, sid: str, uid: str, pid: str = "main", *,
                parts: list[str] | str | None = None,
                apply: bool = True, cancel=None,
                model: str | None = None, fix_mode: str = "both",
                on_progress=None, track_id: str | None = None) -> dict:
    unit, track, pack, rows, path = store.get_subtitle(cfg, sid, uid, pid, track_id=track_id)
    if not rows:
        raise RuntimeError("这个单元还没有字幕，无法生成教材")
    existing_content = store.load_content(cfg, sid, unit)
    wanted = _parts_set(parts)
    # “保留现有译文”在整课都没有译文时必须自动降级为重新生成译文，
    # 否则 u002/u003 这类只有英文字幕的单元会生成一份空的“英中对照”。
    if "zh" not in wanted:
        def _row_zh(row):
            if isinstance(row, dict):
                return row.get("zh") or ""
            return getattr(row, "zh", "") or ""

        if not any(str(_row_zh(x)).strip() for x in rows):
            wanted.add("zh")
    use_fix = fix_mode not in ("none", "", None)
    fix_info = None
    fix_warnings: list[str] = []
    if use_fix:
        def fix_sub(pct, note):
            if on_progress:
                on_progress(max(0.0, min(100.0, float(pct))) * 0.45,
                            "纠错 · " + note)

        fixed = fix_unit(cfg, sid, uid, pid, mode=fix_mode, apply=False,
                         cancel=cancel, model=model, on_progress=fix_sub,
                         keep_zh=("zh" not in wanted), track_id=track_id)
        rows = [Sentence.from_dict(x) for x in fixed.get("sentences") or []]
        fix_info = {"mode": fix_mode, "changed": fixed.get("changed") or 0}
        fix_warnings = fixed.get("warnings") or []

    base = 45.0 if use_fix else 0.0
    span = 55.0 if use_fix else 100.0

    def enrich_sub(pct, note):
        if on_progress:
            on_progress(base + max(0.0, min(100.0, float(pct))) * span / 100.0,
                        note)

    ai_cfg = ai_config(model)
    result = enrich_rows(rows, ai_cfg, parts=wanted,
                         title=unit.get("title") or uid, unit_id=uid,
                         cancel=cancel, on_progress=enrich_sub)
    content = _merge_generated_content(existing_content, result["content"], wanted)
    saved_pack = None
    if apply:
        content = store.save_content(cfg, sid, uid, content)
        # 要求重写译文，或刚才做了纠错时，都需要把新句子写回字幕。
        if "zh" in wanted or use_fix:
            new_rows = [Sentence.from_dict(x) for x in result.get("sentences") or []]
            if new_rows:
                saved_pack = store.save_subtitle_rows(
                    cfg, sid, uid, new_rows, pid=pid,
                    label=pack.get("label") or "英中对照",
                    source="ai-enrich", note="生成教材", track_id=track.get("id"))
    warnings = list(dict.fromkeys(fix_warnings + (result.get("warnings") or [])))
    return {
        "unitId": uid,
        "model": result.get("model"),
        "counts": result.get("counts"),
        "stats": result.get("stats"),
        "fix": fix_info,
        "warnings": warnings,
        "succeeded": result.get("succeeded"),
        "content": content,
        "pack": saved_pack,
    }


def _content_calls(rows: list[Sentence], ai_cfg: dict) -> int:
    """估算一次教材生成的 AI 调用数，与 orchestrator 的实际分发保持一致。"""
    if not rows:
        return 0
    texts = [(r.en or "") for r in rows]

    if not ai_cfg.get("orchestrator"):
        limit_seg, limit_chars = CHUNK_SEGMENTS, CHUNK_CHARS
        chunks = count = size = 0
        for text in texts:
            if count and (size + len(text) > limit_chars or count >= limit_seg):
                chunks += 1
                size = count = 0
            count += 1
            size += len(text)
        return chunks + (1 if count else 0)

    strategy = str(ai_cfg.get("genStrategy") or "global_plan").lower()
    if strategy == "legacy":
        # 旧编排：轻量规划 + 固定分块 worker + 复核
        try:
            limit_seg = max(8, min(96, int(ai_cfg.get("genChunkSentences") or 48)))
        except (TypeError, ValueError):
            limit_seg = 48
        limit_chars = ai_mod.chunk_params(ai_cfg)[1]
        chunks = count = size = 0
        for text in texts:
            if count and (size + len(text) > limit_chars or count >= limit_seg):
                chunks += 1
                size = count = 0
            count += 1
            size += len(text)
        return chunks + (1 if count else 0) + 2

    # 默认三阶段：1 次全局规划 + N 批生成 + 1 次整合复核。
    layout = adapt_layout(len(rows), str(ai_cfg.get("genLevel") or "ALL"))
    try:
        batch_pages = max(1, min(16, int(ai_cfg.get("genBatchPages") or DEFAULT_BATCH_PAGES)))
    except (TypeError, ValueError):
        batch_pages = DEFAULT_BATCH_PAGES
    batches = (layout["n_pages"] + batch_pages - 1) // batch_pages
    return 2 + batches


def estimate_calls(cfg, sid: str, *, op: str = "fix", mode: str = "rules",
                   fix: bool = True, unit_ids: list[str] | None = None,
                   stages: list[str] | None = None) -> dict:
    """纯本地估算 AI 请求数，不发起任何网络调用。"""
    series = store.load_series(cfg, sid)
    units = series.get("units") or []
    if unit_ids:
        wanted = {str(x) for x in unit_ids}
        units = [u for u in units if str(u.get("id") or "") in wanted]
    ai_cfg = ai_mod.load_config()
    tier_seg = ai_mod.chunk_params(ai_cfg)[0]
    try:
        batch = max(1, min(2000, int(ai_cfg.get("batchSize") or 2000)))
    except (TypeError, ValueError):
        batch = 2000
    calls = 0
    sentences = 0
    use_ai = op in ("enrich", "ads", "pipeline") or (op == "fix" and mode in ("ai", "both"))
    selected_stages = set(stages or [])
    content_stages = {"zh", "words", "phrases", "grammar", "questions", "quiz", "summary"}
    if use_ai:
        for summary in units:
            uid = summary.get("id") or ""
            try:
                _, _, _, rows, _ = store.get_subtitle(cfg, sid, uid)
            except Exception:
                rows = []
            n = len([r for r in rows if not r.is_empty()])
            sentences += n
            if op == "fix":
                calls += (n + batch - 1) // batch if n else 0
            elif op == "pipeline":
                if "fix" in selected_stages and n:
                    calls += (n + batch - 1) // batch
                for stage, chunk_size in (("merge", tier_seg), ("chapters", tier_seg)):
                    if stage in selected_stages and n:
                        calls += (n + chunk_size - 1) // chunk_size
                if selected_stages & content_stages:
                    calls += _content_calls(rows, ai_cfg)
            elif op == "ads":
                # 广告识别按 120 句一段送模型
                calls += (n + 119) // 120 if n else 0
            else:
                calls += _content_calls(rows, ai_cfg)
                if fix and n:
                    calls += (n + batch - 1) // batch
    return {
        "seriesId": sid,
        "op": op,
        "mode": mode,
        "fix": bool(fix),
        "units": len(units),
        "sentences": sentences,
        "batchSize": batch,
        "calls": calls,
    }
