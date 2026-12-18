"""一键丰富：译文 / 词表 / 短语 / 语法 / 理解题 / 测验 / 摘要。

输出严格对齐 langstu 的 content 结构；所有条目做确定性校验，
模型返回的越界下标、原文里不存在的词、非法选项一律丢弃并记 warning。
"""
from __future__ import annotations

import json
import re
from typing import Callable

from . import ai
from .lrc import Sentence
from .pack import empty_content

SYSTEM = """你是英语精读课程编辑。根据给定的逐句英文/中文，产出可直接用于学习 App 的精读资料。
只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。

JSON 结构：
{
  "translation": [{"i": 全局句号, "zh": "准确、口语化的中文"}],
  "summary": "80-160 字的中文摘要",
  "words": [{"word": "原文中的词", "phonetic": "/音标/",
             "pronunciations": [{"accent": "us|uk", "ipa": "/音标/"}],
             "meanings": [{"pos": "n.", "definition_en": "English definition", "meaning": "中文释义",
                           "examples": [{"en": "英文例句", "zh": "中文翻译"}]}],
             "seg": 全局句号, "note": "可选，搭配/辨析"}],
  "phrases": [{"phrase": "原文中的短语", "usage": "中文用法", "seg": 全局句号}],
  "grammar": [{"title": "语法点", "structure": "结构", "definition": "中文说明",
               "examples": ["例句"], "seg": 全局句号}],
  "questions": [{"kind": "listen|detail|infer|main", "q": "英文或中文问题",
                 "a": "参考答案", "seg": 全局句号}],
  "quiz": [{"q": "题干", "options": ["A", "B", "C", "D"], "answer": 0,
            "seg": 全局句号, "explain": "可选"}],
  "wordMap": [{"word": "词条采用的词典形式", "source": "原文中对应的实际词形", "seg": 全局句号}]
}

硬性要求：
- 词条可以使用原文单词的词典形式（如 alternatives 写成 alternative，times 写成 time），但必须与原文某个词形对应；连字符复合词要保留连字符，并允许屈折变化（原文 channel-surfs 可写 channel-surf，不要写成 surf 或 channel surfing）；phrases 必须逐字来自原文；不要编造。
- 只要 word 与原文词形不完全一致，就必须在 wordMap 里给出 {"word": 词条, "source": 原文里的实际词形, "seg": 全局句号}；不规则变化（如 went→go、mice→mouse、children→child）也这样写。source 必须真的出现在原文中，否则整条会被丢弃。
- words 每 10 句最多 2 个，优先高频/易错/搭配强的词；总数由本单元句数决定，不要凑数。
- phrases 每个分块尽量给 2-6 条、grammar 每个分块尽量给 1-3 条，并分散在整块不同位置；原文确实没有就省略，不要只集中在块首几句。
- questions 每段 2-4 个，第一个必须是 kind=listen（听音理解）。
- quiz 每段最多 3 个，options 必须 4 个且互不相同，answer 是 0-3 的整数。
- 所有 seg 必须是给定的全局句号，不能越界。
- words 的 pronunciations 中 accent 只能是 us 或 uk，每种口音最多一条，ipa 必须非空。
- 每个 meaning 尽量提供 definition_en（英文释义）和 examples（最多 3 条双语例句）；examples 必须是 {"en": "英文", "zh": "中文"} 结构。
- 不要输出音频地址、HTML 或 Markdown；没有把握的字段或条目直接省略，不要凑数。"""

CHUNK_CHARS = 80000
CHUNK_SEGMENTS = 2000
# 上限按课文长度伸缩，避免长短不一的单元最后都卡在同一组固定数字上。
# 上限放宽到长课文也基本不会顶到，让实际数量由模型从原文里挑出来的条目决定。
MAX_WORDS = 400
MAX_PHRASES = 200
MAX_GRAMMAR = 120
MAX_QUESTIONS = 160
MAX_QUIZ = 120
MIN_WORDS = 16
MIN_PHRASES = 8
MIN_GRAMMAR = 5
MIN_QUESTIONS = 8
MIN_QUIZ = 6


def content_caps(n_sentences: int) -> dict[str, int]:
    """按实际句数给出各模块数量上限，只作为防御性天花板。

    正常课文的命中数会低于这些上限，因此各单元的数量会随原文长度变化，
    而不是全部停在同一组固定值。
    """
    n = max(0, int(n_sentences or 0))
    return {
        "words": min(MAX_WORDS, max(MIN_WORDS, round(n / 4))),
        "phrases": min(MAX_PHRASES, max(MIN_PHRASES, round(n / 12))),
        # 与每 12 句一页、每页 1 个语法点对齐：n/20 覆盖不了 80 页。
        "grammar": min(MAX_GRAMMAR, max(MIN_GRAMMAR, round(n / 12))),
        "questions": min(MAX_QUESTIONS, max(MIN_QUESTIONS, round(n / 10))),
        "quiz": min(MAX_QUIZ, max(MIN_QUIZ, round(n / 14))),
    }


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("’", "'")).strip()


def _contains(haystack: str, needle: str) -> bool:
    n = _norm(needle).lower()
    if not n:
        return False
    return re.search(r"(?<![a-z])" + re.escape(n) + r"(?![a-z])",
                     _norm(haystack).lower()) is not None


_VOWELS = "aeiou"


def _word_forms(word: str) -> set[str]:
    """枚举常见屈折形式；词典词条与原文词形双向匹配，避免 alternatives → alternative 被误删。"""
    w = _norm(word).lower()
    if not w:
        return set()
    forms = {w}
    if w.endswith("ies") and len(w) >= 5:
        forms.add(w[:-3] + "y")
    if w.endswith("es") and len(w) >= 5:
        forms.add(w[:-1])
        forms.add(w[:-2])
    if w.endswith("s") and len(w) >= 4 and not w.endswith(("ss", "us", "is")):
        forms.add(w[:-1])
    if w.endswith("ed") and len(w) >= 5:
        forms.add(w[:-2])
        forms.add(w[:-1])
    if w.endswith("ing") and len(w) >= 6:
        forms.add(w[:-3])
        forms.add(w[:-3] + "e")
    if w.endswith("ly") and len(w) >= 5:
        forms.add(w[:-2])
    forms.add(w + "s")
    if w.endswith(("s", "x", "z", "ch", "sh")):
        forms.add(w + "es")
    if w.endswith("y") and len(w) >= 3 and w[-2] not in _VOWELS:
        forms.add(w[:-1] + "ies")
    if w.endswith("e"):
        forms.add(w + "d")
        forms.add(w[:-1] + "ing")
    else:
        forms.add(w + "ed")
        forms.add(w + "ing")
    if len(w) >= 3 and w[-1] not in _VOWELS and w[-2] in _VOWELS:
        forms.add(w + w[-1] + "es")
        forms.add(w + w[-1] + "ed")
        forms.add(w + w[-1] + "ing")
    return {f for f in forms if len(f) >= 2}


def _word_tokens(text: str) -> set[str]:
    # 连字符复合词整体保留，同时保留各组成部分，兼容模型给复合词或单词的各种写法。
    tokens = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", _norm(text).lower()))
    for token in list(tokens):
        if "-" in token:
            tokens.update(token.split("-"))
    return tokens


def _word_in_text(word: str, tokens: set[str]) -> bool:
    w = _norm(word).lower()
    if not w:
        return False
    variants = {w}
    # 连字符 / 空格 / 连写都视为同一个词的候选写法。
    if "-" in w:
        variants.update((w.replace("-", " "), w.replace("-", "")))
    if " " in w:
        variants.update((w.replace(" ", "-"), w.replace(" ", "")))
    for variant in variants:
        if variant in tokens or (_word_forms(variant) & tokens):
            return True
    # 复合词逐段匹配：channel-surf 可由原文的 channel + surfs 组成。
    parts = [p for p in re.split(r"[- ]+", w) if p]
    if len(parts) > 1 and all(_word_in_text(part, tokens) for part in parts):
        return True
    return False


def _json_object(text: str) -> dict:
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
    if fence:
        raw = fence.group(1).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        raw = raw[start:end + 1]
    try:
        data = json.loads(raw)
    except Exception as exc:
        raise RuntimeError(f"模型没有返回 JSON 对象：{str(text)[:200]}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("模型返回的 JSON 不是对象")
    return data


def _chunks(rows: list[Sentence]):
    chunk: list[tuple[int, Sentence]] = []
    size = 0
    for i, s in enumerate(rows):
        text = s.en or ""
        if chunk and (size + len(text) > CHUNK_CHARS or len(chunk) >= CHUNK_SEGMENTS):
            yield chunk
            chunk, size = [], 0
        chunk.append((i, s))
        size += len(text)
    if chunk:
        yield chunk


def _prompt(chunk: list[tuple[int, Sentence]], part: int, total: int, parts: set[str]) -> str:
    lines = []
    for i, s in chunk:
        lines.append(f"[{i}] {_norm(s.en)} || {_norm(s.zh)}")
    want = []
    if "zh" in parts:
        want.append("translation")
    if "summary" in parts:
        want.append("summary")
    if "words" in parts:
        want.append("words")
    if "phrases" in parts:
        want.append("phrases")
    if "grammar" in parts:
        want.append("grammar")
    if "questions" in parts:
        want.append("questions")
    if "quiz" in parts:
        want.append("quiz")
    return (f"第 {part}/{total} 段。请只产出这些块：{', '.join(want)}。\n"
            f"句子（全局句号从 0 开始）：\n" + "\n".join(lines))


def _clean_pronunciations(items) -> list[dict]:
    """保留有效的美/英音标，每种口音最多一条。"""
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        accent = str(item.get("accent") or "").strip().lower()
        ipa = str(item.get("ipa") or "").strip()
        if accent not in ("us", "uk") or not ipa or accent in seen:
            continue
        seen.add(accent)
        out.append({"accent": accent, "ipa": ipa})
    return out


def _clean_examples(items) -> list[dict]:
    """把字符串或双语对象统一为 {en, zh}，最多保留 3 条。"""
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    for item in items:
        if isinstance(item, str):
            en, zh = item.strip(), ""
        elif isinstance(item, dict):
            en = str(item.get("en") or item.get("source") or "").strip()
            zh = str(item.get("zh") or item.get("target") or "").strip()
        else:
            continue
        if not en or "<" in en or ">" in en:
            continue
        out.append({"en": en, "zh": zh})
        if len(out) >= 3:
            break
    return out


def _word_map(data: dict | None) -> dict[str, str]:
    """读取模型给出的词典形式 → 原文词形映射，兼容对象和列表两种写法。"""
    out: dict[str, str] = {}
    raw = (data or {}).get("wordMap") or {}
    if isinstance(raw, dict):
        pairs = list(raw.items())
    else:
        pairs = []
        for item in raw:
            if isinstance(item, dict):
                pairs.append((item.get("word"), item.get("source")))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                pairs.append((item[0], item[1]))
    for word, source in pairs:
        key = _norm(str(word or "")).lower()
        value = _norm(str(source or ""))
        # 只有词形确实变化时才需要映射，原文照抄的词不必占位置。
        if key and value and key != value.lower():
            out[key] = value
    return out


def _unmatched_words(items, tokens: set[str], mapping: dict[str, str]) -> list[str]:
    """找出既不匹配原文、也没有有效映射的词条。"""
    out: list[str] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        word = _norm(str(it.get("word") or ""))
        if not word:
            continue
        source = _norm(str(it.get("source") or "")) or mapping.get(word.lower(), "")
        if not (_word_in_text(word, tokens) or (source and _word_in_text(source, tokens))):
            out.append(word)
    return out


def _repair_word_map(cfg, system: str, user: str, assistant_content: str,
                     missing: list[str], tokens: set[str],
                     timeout: int | None = None) -> dict[str, str]:
    """多轮补救：复用完全相同的 system/user 前缀，再追问没对上的词对应哪句原文。"""
    if not missing:
        return {}
    ask = ("上一轮有词条没能在原文中对应上：" + json.dumps(missing[:20], ensure_ascii=False) +
           "\n请只输出 JSON 对象，格式 {\"wordMap\":[{\"word\":\"原词条\",\"source\":\"原文里实际出现的词形\"}]}。"
           "source 必须逐字出现在原文中；确实没有对应就省略该条。不要输出其他内容。")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
        {"role": "assistant", "content": assistant_content},
        {"role": "user", "content": ask},
    ]
    try:
        data = _json_object(ai.chat_messages(cfg, messages, timeout=timeout))
    except Exception:
        return {}
    wanted = {str(w).lower() for w in missing}
    return {word: source for word, source in _word_map(data).items()
            if word.lower() in wanted and _word_in_text(source, tokens)}


def _clean_words(items, tokens: set[str], lo: int, hi: int, warnings: list[str],
                 cap: int = MAX_WORDS, word_map: dict[str, str] | None = None) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    mapping = word_map or {}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        word = _norm(str(it.get("word") or ""))
        seg = it.get("seg")
        source = _norm(str(it.get("source") or "")) or mapping.get(word.lower(), "")
        matched = _word_in_text(word, tokens) or (source and _word_in_text(source, tokens))
        if not word or not matched:
            warnings.append(f"丢弃词条（原文没有）：{word[:30]}")
            continue
        if not isinstance(seg, int) or not (lo <= seg <= hi):
            warnings.append(f"丢弃词条（seg 越界）：{word[:30]}")
            continue
        key = word.lower()
        if key in seen:
            continue
        seen.add(key)
        meanings = []
        raw_meanings = it.get("meanings")
        if not isinstance(raw_meanings, list):
            raw_meanings = []
        for m in raw_meanings:
            if isinstance(m, dict) and (m.get("meaning") or m.get("pos")):
                meanings.append({"pos": str(m.get("pos") or "").strip(),
                                 "definition_en": str(m.get("definition_en") or "").strip(),
                                 "meaning": str(m.get("meaning") or "").strip(),
                                 "examples": _clean_examples(m.get("examples"))})
            elif isinstance(m, str) and m.strip():
                meanings.append({"pos": "", "definition_en": "", "meaning": m.strip(),
                                 "examples": []})
        if not meanings:
            warnings.append(f"丢弃词条（没有释义）：{word[:30]}")
            continue
        out.append({
            "word": word,
            "phonetic": str(it.get("phonetic") or ""),
            "pronunciations": _clean_pronunciations(it.get("pronunciations")),
            "meanings": meanings,
            "seg": seg,
            "note": str(it.get("note") or ""),
        })
        if len(out) >= cap:
            break
    return out


def enrich(sentences: list[Sentence], cfg: dict, *, parts: set[str] | None = None,
           title: str = "", unit_id: str = "",
           on_progress: Callable[[float, str], None] | None = None,
           cancel=None, max_failures: int = 3) -> dict:
    """返回 {content, sentences, warnings, model, chunks}。

    连续 max_failures 段失败即中止；全部段失败时不返回内容，调用方不应保存。
    """
    rows = list(sentences or [])
    if not rows:
        raise RuntimeError("当前没有句子可丰富")

    if cfg.get("orchestrator"):
        from . import orchestrator
        return orchestrator.run(cfg, rows, parts=parts, title=title, unit_id=unit_id,
                                on_progress=on_progress, cancel=cancel,
                                max_failures=max_failures)

    parts = set(parts or {"zh", "words", "phrases", "grammar",
                          "questions", "quiz", "summary"})
    caps = content_caps(len(rows))
    chunks = list(_chunks(rows))
    total = len(chunks)
    warnings: list[str] = []
    words: list[dict] = []
    phrases: list[dict] = []
    grammar: list[dict] = []
    questions: list[dict] = []
    quiz: list[dict] = []
    summary = ""
    failed_streak = 0
    succeeded = 0

    for n, chunk in enumerate(chunks, 1):
        if cancel is not None and cancel.is_set():
            raise RuntimeError("已取消")
        if on_progress:
            on_progress((n - 1) / total * 100, f"丰富第 {n}/{total} 段…")
        text = "\n".join(f"{s.en} || {s.zh}" for _, s in chunk)
        tokens = _word_tokens(text)
        lo, hi = chunk[0][0], chunk[-1][0]
        system = SYSTEM
        user = _prompt(chunk, n, total, parts)
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": user}]
        try:
            raw = ai.chat_messages(cfg, messages)
            data = _json_object(raw)
        except RuntimeError as exc:
            warnings.append(f"第 {n} 段失败：{exc}")
            failed_streak += 1
            if max_failures > 0 and failed_streak >= max_failures:
                raise RuntimeError(
                    f"连续 {failed_streak} 段失败，已中止以避免继续消耗 AI 调用") from None
            continue
        failed_streak = 0
        succeeded += 1

        if "zh" in parts:
            for item in data.get("translation") or []:
                if not isinstance(item, dict):
                    continue
                idx, zh = item.get("i"), str(item.get("zh") or "").strip()
                if isinstance(idx, int) and lo <= idx <= hi and zh:
                    rows[idx].zh = zh

        if "summary" in parts and str(data.get("summary") or "").strip():
            summary = str(data["summary"]).strip()

        if "words" in parts:
            mapping = _word_map(data)
            missing = _unmatched_words(data.get("words"), tokens, mapping)
            if missing:
                mapping.update(_repair_word_map(cfg, system, user, raw, missing, tokens))
            words.extend(_clean_words(data.get("words"), tokens, lo, hi, warnings,
                                      cap=caps["words"], word_map=mapping))
        if "phrases" in parts:
            for it in data.get("phrases") or []:
                phrase = _norm(str((it or {}).get("phrase") or ""))
                seg = (it or {}).get("seg")
                if phrase and _contains(text, phrase) and isinstance(seg, int) and lo <= seg <= hi:
                    phrases.append({"phrase": phrase,
                                    "usage": str(it.get("usage") or ""), "seg": seg})
                elif phrase:
                    warnings.append(f"丢弃短语：{phrase[:30]}")
        if "grammar" in parts:
            for it in data.get("grammar") or []:
                if not isinstance(it, dict):
                    continue
                seg = it.get("seg")
                if not (isinstance(seg, int) and lo <= seg <= hi):
                    continue
                examples = [str(x) for x in (it.get("examples") or []) if str(x).strip()]
                grammar.append({
                    "title": str(it.get("title") or ""),
                    "structure": str(it.get("structure") or ""),
                    "definition": str(it.get("definition") or ""),
                    "examples": examples[:4],
                    "seg": seg,
                })
        if "questions" in parts:
            for it in data.get("questions") or []:
                if not isinstance(it, dict):
                    continue
                q = str(it.get("q") or "").strip()
                seg = it.get("seg")
                if not q or not (isinstance(seg, int) and lo <= seg <= hi):
                    continue
                kind = str(it.get("kind") or "detail")
                if kind not in ("listen", "detail", "infer", "main"):
                    kind = "detail"
                questions.append({"kind": kind, "q": q,
                                  "a": str(it.get("a") or ""), "seg": seg})
        if "quiz" in parts:
            for it in data.get("quiz") or []:
                if not isinstance(it, dict):
                    continue
                opts = [str(x).strip() for x in (it.get("options") or [])]
                ans = it.get("answer")
                seg = it.get("seg")
                if len(opts) != 4 or len(set(opts)) != 4:
                    warnings.append("丢弃测验题（选项不是 4 个唯一值）")
                    continue
                if not isinstance(ans, int) or not (0 <= ans < 4):
                    warnings.append("丢弃测验题（answer 非法）")
                    continue
                if not isinstance(seg, int) or not (lo <= seg <= hi):
                    continue
                quiz.append({"q": str(it.get("q") or ""), "options": opts,
                             "answer": ans, "seg": seg,
                             "explain": str(it.get("explain") or "")})

    if succeeded == 0:
        raise RuntimeError(f"{total} 段全部失败，未生成任何内容")

    # 全局去重与上限
    def dedupe(items, key_fn, cap):
        out, seen = [], set()
        for it in items:
            k = key_fn(it)
            if k in seen:
                continue
            seen.add(k)
            out.append(it)
        return out[:cap]

    words = dedupe(words, lambda x: x["word"].lower(), caps["words"])
    phrases = dedupe(phrases, lambda x: x["phrase"].lower(), caps["phrases"])
    grammar = dedupe(grammar, lambda x: (x["title"], x["structure"]), caps["grammar"])
    questions = dedupe(questions, lambda x: x["q"].strip().lower(), caps["questions"])
    quiz = dedupe(quiz, lambda x: x["q"].strip().lower(), caps["quiz"])

    if not summary:
        summary = "；".join(s.zh for s in rows[:3] if s.zh)[:160]

    content = empty_content(unit_id or "u001", title or "")
    content["translation"] = summary
    content["lead"]["summary"] = summary
    content["text"] = [
        {"title": "", "lines": [
            {"en": s.en, "zh": s.zh, "seg": idx}
            for idx, s in enumerate(rows[i:i + 12], start=i)]}
        for i in range(0, len(rows), 12)
    ]
    content["words"] = words
    content["phrases"] = phrases
    content["grammar"] = grammar
    content["questions"] = questions
    content["quiz"] = quiz
    from .span import attach_spans
    attach_spans(content, rows)
    content["_meta"] = {
        "backend": "ai-enrich",
        "ai": {"model": ai.resolve_model(cfg), "parts": sorted(parts)},
        "sentenceCount": len(rows),
    }

    if on_progress:
        on_progress(100, "完成")
    return {
        "content": content,
        "sentences": [s.to_dict() for s in rows],
        "warnings": warnings[:80],
        "model": ai.resolve_model(cfg),
        "chunks": total,
        "succeeded": succeeded,
        "counts": {
            "words": len(words),
            "phrases": len(phrases),
            "grammar": len(grammar),
            "questions": len(questions),
            "quiz": len(quiz),
        },
    }
