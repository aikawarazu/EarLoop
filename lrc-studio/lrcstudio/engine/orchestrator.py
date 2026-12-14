"""教材生成编排：规划 → 并行分块 → 汇总复核。返回与 enrich.enrich 相同的结果结构。"""
from __future__ import annotations

import concurrent.futures
import time

from . import ai
from .enrich import (SYSTEM, _clean_words, _json_object, _repair_word_map,
                     _unmatched_words, _word_map, _word_tokens,
                     content_caps, empty_content)
from .span import attach_spans, locate_span

_PLAN_SYSTEM = """你是课程教材生成的总编。只输出 JSON 对象，不要解释。
字段：{"genre":"narration|dialogue|lecture","chunkSentences":number,"glossary":[{"en":"原文词或短语","zh":"统一译法"}]}
glossary 不超过 30 条，优先本课反复出现、容易译错的术语。"""

_REVIEW_SYSTEM = """你是教材终审。只输出 JSON 对象，不要解释。
字段：{"summary":"中文课程摘要（120 字内）","goals":["中文学习目标"],"tips":["中文练习建议"],"gaps":["明显缺漏的讲解点"],"terms":[{"en":"术语","zh":"统一译法"}]}
请检查术语译法是否一致、是否漏掉高频表达；gaps 不超过 5 条，terms 不超过 20 条。不得编造课程内容；信息不足时给通用的精听建议。"""

# 生成块必须足够小：整篇一次喂给模型时，词/短语/语法几乎都堆在开头，
# 后面只剩零星词条。历史配置里的 2000 句不能当作分块下限。
_DEFAULT_CHUNK_SENTENCES = 48
_MIN_CHUNK_SENTENCES = 8
_MAX_CHUNK_SENTENCES = 96
# 上下文只用于术语一致性，不需要把整篇课文再塞一遍；否则分块越多，重复输入越夸张。
_MAX_CONTEXT_CHARS = 4000


def _context_chars(cfg: dict) -> int:
    try:
        n = int((cfg or {}).get("contextChars") or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(n, _MAX_CONTEXT_CHARS))


def _configured_chunk_size(cfg: dict) -> int:
    try:
        n = int((cfg or {}).get("genChunkSentences"))
    except (TypeError, ValueError):
        return _DEFAULT_CHUNK_SENTENCES
    if n < _MIN_CHUNK_SENTENCES or n > _MAX_CHUNK_SENTENCES:
        return _DEFAULT_CHUNK_SENTENCES
    return n


def _plan(cfg: dict, rows: list, title: str = "") -> dict:
    default = {"genre": "dialogue", "chunkSentences": _configured_chunk_size(cfg),
               "glossary": []}
    sample = rows[:100]
    if not sample:
        return default
    user = "课程前几句：\n" + "\n".join(f"[{i}] {s.en}" for i, s in enumerate(sample[:12]))
    if title:
        user = "课程标题（仅用于理解主题，术语必须来自正文）：" + title + "\n" + user
    try:
        data = _json_object(ai.chat(cfg, _PLAN_SYSTEM, user, timeout=90))
    except Exception:
        return default
    if not isinstance(data, dict):
        return default
    try:
        n = int(data.get("chunkSentences") or default["chunkSentences"])
    except (TypeError, ValueError):
        n = default["chunkSentences"]
    # 模型建议只在 sane 区间内生效；无论如何不能退回整篇一块。
    n = min(_MAX_CHUNK_SENTENCES, max(_configured_chunk_size(cfg),
                                     min(_MAX_CHUNK_SENTENCES, max(_MIN_CHUNK_SENTENCES, n))))
    default["chunkSentences"] = n
    default["genre"] = str(data.get("genre") or default["genre"])
    glossary = data.get("glossary") or []
    default["glossary"] = [g for g in glossary
                           if isinstance(g, dict) and g.get("en") and g.get("zh")][:30]
    return default


def _chunks(rows: list, size: int, chars: int) -> list[list[tuple[int, object]]]:
    out, chunk, total = [], [], 0
    for i, s in enumerate(rows):
        text = s.en or ""
        if chunk and (total + len(text) > chars or len(chunk) >= size):
            out.append(chunk)
            chunk, total = [], 0
        chunk.append((i, s))
        total += len(text)
    if chunk:
        out.append(chunk)
    return out


def _worker(cfg: dict, chunk: list, number: int, total: int, parts: set, glossary: list,
            rows: list | None = None) -> dict:
    lines = "\n".join(f"[{i}] {(s.en or '').strip()} || {(s.zh or '').strip()}" for i, s in chunk)
    extra = ""
    if glossary:
        extra = "\n统一术语表（优先采用）：\n" + "\n".join(
            f"- {g['en']} = {g['zh']}" for g in glossary)
    user = (f"第 {number}/{total} 段。请只产出这些块：{', '.join(sorted(parts))}。\n"
            f"体裁：{cfg.get('_genre') or 'dialogue'}{extra}\n句子（全局句号从 0 开始）：\n{lines}")
    system = ai.with_context(SYSTEM, rows or [], chunk[0][0], chunk[-1][0] + 1,
                             _context_chars(cfg)) if rows else SYSTEM
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    raw = ai.chat_messages(cfg, messages, timeout=cfg.get("timeout"))
    data = _json_object(raw)
    if "words" in parts:
        tokens = _word_tokens(" ".join((s.en or "") for _, s in chunk))
        mapping = _word_map(data)
        missing = _unmatched_words(data.get("words"), tokens, mapping)
        if missing:
            mapping.update(_repair_word_map(cfg, system, user, raw, missing, tokens,
                                            timeout=cfg.get("timeout")))
        if mapping:
            data["wordMap"] = [{"word": k, "source": v} for k, v in mapping.items()]
    return data


def _merge_parts(a: dict, b: dict) -> dict:
    out = {}
    for key in set(a) | set(b):
        va, vb = a.get(key), b.get(key)
        if isinstance(va, list) and isinstance(vb, list):
            out[key] = va + vb
        else:
            out[key] = va if va else vb
    return out


def _worker_safe(cfg: dict, chunk: list, number: int, total: int, parts: set, glossary: list,
                 rows: list | None = None) -> dict:
    """大块输出被截断时自动对半重试，避免整段作废。"""
    try:
        return _worker(cfg, chunk, number, total, parts, glossary, rows)
    except Exception as exc:
        msg = str(exc)
        if len(chunk) <= 8 or not any(k in msg for k in ("JSON", "json", "Expecting", "截断", "truncat")):
            raise
        mid = len(chunk) // 2
        left = _worker_safe(cfg, chunk[:mid], number, total, parts, glossary, rows)
        right = _worker_safe(cfg, chunk[mid:], number, total, parts, glossary, rows)
        return _merge_parts(left, right)


def _apply_translations(data: dict, chunk: list, rows: list) -> None:
    """模型有时返回 translation:[{i,zh}]，有时返回 zh:[{i,zh}] 或按顺序的字符串数组。"""
    payload = data.get("translation") or data.get("zh")
    if not payload:
        return
    if isinstance(payload, dict):
        items = [{"i": k, "zh": v} for k, v in payload.items()]
    elif isinstance(payload, list):
        items = payload
    else:
        return
    for pos, item in enumerate(items):
        i = zh = None
        if isinstance(item, dict):
            i = item.get("i", item.get("index"))
            zh = item.get("zh", item.get("translation"))
        else:
            zh = item
        if i is None and pos < len(chunk):
            i = chunk[pos][0]
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        zh = str(zh or "").strip()
        if 0 <= i < len(rows) and chunk[0][0] <= i <= chunk[-1][0] and zh:
            rows[i].zh = zh


def _review(cfg: dict, rows: list, words: list, phrases: list, grammar: list,
            title: str = "") -> dict:
    sample = "；".join((s.en or "") for s in rows[:6])
    items = [w.get("word") for w in words[:20]] + [p.get("phrase") for p in phrases[:20]] + \
        [g.get("title") for g in grammar[:10]]
    user = "课程前几句：" + sample + "\n已生成条目：" + "、".join(str(x) for x in items)
    if title:
        user += "\n课程标题：" + title
    try:
        data = _json_object(ai.chat(cfg, _REVIEW_SYSTEM, user, timeout=90))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _dedupe(items, keyfn, cap):
    seen, out = set(), []
    for it in items:
        k = keyfn(it)
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
        if len(out) >= cap:
            break
    return out


_WARNING_CODES = (
    ("丢弃词条（原文没有）", "word_not_in_source"),
    ("丢弃词条（seg 越界）", "word_seg_out_of_range"),
    ("丢弃词条（没有释义）", "word_no_meaning"),
    ("丢弃短语", "phrase_not_in_source"),
)


def _warning_stats(warnings: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for warning in warnings:
        text = str(warning)
        code = next((code for needle, code in _WARNING_CODES if needle in text), "other")
        counts[code] = counts.get(code, 0) + 1
    return counts


def run(cfg: dict, rows: list, *, parts: set | None = None, title: str = "", unit_id: str = "",
        on_progress=None, cancel=None, max_failures: int = 3) -> dict:
    # 默认走三阶段生成；genStrategy=legacy 保留原有轻量编排用于回滚。
    if str((cfg or {}).get("genStrategy") or "global_plan").lower() != "legacy":
        from .global_plan_v2 import run_global
        return run_global(cfg, rows, parts=parts, title=title, unit_id=unit_id,
                          on_progress=on_progress, cancel=cancel,
                          max_failures=max_failures)

    parts = parts or {"zh", "words", "phrases", "grammar", "questions", "quiz", "summary"}
    caps = content_caps(len(rows))
    started = time.time()
    on_progress and on_progress(2, "规划中")
    worker_cfg = dict(cfg)
    worker_cfg["model"] = cfg.get("genWorkerModel") or "deepseek-v4.1-flash-economy"
    plan = _plan(worker_cfg, rows, title)
    size = plan["chunkSentences"]
    chars = ai.chunk_params(cfg)[1]
    chunks = _chunks(rows, size, chars)
    on_progress and on_progress(5, f"{len(chunks)} 段 · {plan['genre']}")

    worker_cfg["_genre"] = plan["genre"]
    concurrency = max(1, min(4, int(cfg.get("genConcurrency") or 2)))
    results: list[dict | None] = [None] * len(chunks)
    failed_streak, warnings, succeeded = 0, [], 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {}
        for n, chunk in enumerate(chunks, 1):
            if cancel is not None and cancel.is_set():
                break
            futures[pool.submit(_worker_safe, worker_cfg, chunk, n, len(chunks), parts,
                                plan["glossary"], rows)] = n - 1
        for future in concurrent.futures.as_completed(futures):
            if cancel is not None and cancel.is_set():
                for f in futures:
                    f.cancel()
                break
            idx = futures[future]
            try:
                results[idx] = future.result()
                succeeded += 1
                failed_streak = 0
            except Exception as exc:
                results[idx] = {}
                warnings.append(f"第 {idx + 1} 段失败：{exc}")
                failed_streak += 1
                if max_failures > 0 and failed_streak >= max_failures:
                    for f in futures:
                        f.cancel()
                    raise RuntimeError(f"连续 {failed_streak} 段失败，已中止") from None
            on_progress and on_progress(
                5 + 85 * (succeeded + len(warnings)) / max(1, len(chunks)),
                f"生成 {idx + 1}/{len(chunks)}")

    words, phrases, grammar, questions, quiz, summaries = [], [], [], [], [], []
    for n, chunk in enumerate(chunks):
        data = results[n] or {}
        lo, hi = chunk[0][0], chunk[-1][0]
        if "zh" in parts:
            _apply_translations(data, chunk, rows)
        if "summary" in parts and str(data.get("summary") or "").strip():
            summaries.append(str(data["summary"]).strip())
        if "words" in parts:
            text = " ".join((s.en or "") for _, s in chunk)
            words.extend(_clean_words(data.get("words"), _word_tokens(text), lo, hi,
                                      warnings, cap=caps["words"], word_map=_word_map(data)))
        for item in data.get("phrases") or []:
            seg = item.get("seg")
            phrase = str(item.get("phrase") or "")
            en = rows[seg].en if isinstance(seg, int) and seg < len(rows) else ""
            if isinstance(seg, int) and lo <= seg <= hi and phrase and locate_span(en, phrase):
                phrases.append({"phrase": phrase, "usage": str(item.get("usage") or ""), "seg": seg})
        for item in data.get("grammar") or []:
            seg = item.get("seg")
            if isinstance(seg, int) and lo <= seg <= hi and item.get("title"):
                grammar.append({"title": item["title"],
                                "structure": str(item.get("structure") or ""),
                                "definition": str(item.get("definition") or ""),
                                "examples": [str(x) for x in (item.get("examples") or [])
                                             if str(x).strip()],
                                "seg": seg})
        for key, out in (("questions", questions), ("quiz", quiz)):
            for item in data.get(key) or []:
                seg = item.get("seg")
                if isinstance(seg, int) and lo <= seg <= hi and item.get("q"):
                    out.append({k: v for k, v in item.items()
                                if k in ("kind", "q", "a", "options", "answer", "explain", "note", "seg")})

    generated_words = sum(len(data.get("words") or []) for data in results
                          if isinstance(data, dict))
    words = _dedupe(words, lambda x: x["word"].lower(), caps["words"])
    phrases = _dedupe(phrases, lambda x: x["phrase"].lower(), caps["phrases"])
    grammar = _dedupe(grammar, lambda x: (x["title"], x["structure"]), caps["grammar"])
    questions = _dedupe(questions, lambda x: x["q"].strip().lower(), caps["questions"])
    quiz = _dedupe(quiz, lambda x: x["q"].strip().lower(), caps["quiz"])

    on_progress and on_progress(93, "复核中")
    review_cfg = dict(cfg)
    review_cfg["model"] = cfg.get("genReviewModel") or "deepseek-v4.1-flash"
    review = _review(review_cfg, rows, words, phrases, grammar, title)
    summary = str(review.get("summary") or "").strip()[:200]
    if not summary and summaries:
        summary = "；".join(summaries[:4])[:200]
    if not summary:
        summary = "；".join((rows[i].zh or rows[i].en or "")
                            for i in range(min(3, len(rows))))[:160]

    content = empty_content(unit_id or "u001", title or "")
    content["translation"] = summary
    content["lead"]["summary"] = summary
    content["lead"]["goals"] = [str(x) for x in (review.get("goals") or []) if str(x).strip()][:8]
    content["lead"]["tips"] = [str(x) for x in (review.get("tips") or []) if str(x).strip()][:8]
    content["review"] = {"gaps": [str(x) for x in (review.get("gaps") or []) if str(x).strip()][:5],
                         "terms": [x for x in (review.get("terms") or [])
                                   if isinstance(x, dict) and x.get("en") and x.get("zh")][:20]}
    content["text"] = [{"title": "", "lines": [
        {"en": s.en, "zh": s.zh, "seg": idx}
        for idx, s in enumerate(rows[i:i + 12], start=i)]}
        for i in range(0, len(rows), 12)]
    content["words"], content["phrases"], content["grammar"] = words, phrases, grammar
    content["questions"], content["quiz"] = questions, quiz
    attach_spans(content, rows)
    content["_meta"] = {"backend": "ai-orchestrator", "genre": plan["genre"],
                        "ai": {"model": ai.resolve_model(cfg), "parts": sorted(parts)},
                        "sentenceCount": len(rows), "elapsedSec": round(time.time() - started, 1)}

    on_progress and on_progress(100, "完成")
    return {"content": content, "sentences": [s.to_dict() for s in rows],
            "warnings": warnings[:80], "model": ai.resolve_model(cfg),
            "chunks": len(chunks), "succeeded": succeeded,
            "counts": {"words": len(words), "phrases": len(phrases), "grammar": len(grammar),
                       "questions": len(questions), "quiz": len(quiz)},
            "stats": {"words": {"generated": generated_words, "kept": len(words),
                                "droppedByReason": _warning_stats(warnings)}}}
