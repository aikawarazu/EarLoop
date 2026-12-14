"""把教材条目里的词/短语/语法例句，确定性地定位到字幕句的字符与词元区间。"""
from __future__ import annotations

import re

# 允许词内数字（如 A1、S05E09）：归一化目标串也保留 0-9，两侧必须一致，
# 否则 "have an A1 day" 这类例句会被拆成 a / 1 而定位失败。
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9'\-]*")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("’", "'")).strip().lower()


_FUNCTION_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could",
    "did", "do", "does", "for", "had", "has", "have", "he", "her", "here",
    "him", "his", "i", "if", "in", "is", "it", "its", "me", "my", "no", "not",
    "of", "on", "or", "our", "she", "should", "so", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "those", "to", "us",
    "was", "we", "were", "will", "with", "would", "you", "your",
}


def _content_text(text: str) -> str:
    words = re.findall(r"[A-Za-z][A-Za-z'\-]*", str(text or ""))
    seen = set()
    out = []
    for w in words:
        n = _norm(w)
        if n in _FUNCTION_WORDS or n in seen:
            continue
        seen.add(n)
        out.append(w)
    return " ".join(out)


def locate_span(en: str, text: str) -> tuple[int, int, int, int] | None:
    """返回 (char_start, char_end, token_start, token_end)；找不到返回 None。"""
    source = str(en or "")
    needle = _norm(text)
    if not needle:
        return None
    tokens = list(_TOKEN.finditer(source))
    cleaned = []
    for m in tokens:
        raw = m.group(0).replace("’", "'")
        cleaned.append((_norm(raw), m.start(), m.end()))
    words = [x[0] for x in cleaned]
    target = [t for t in re.findall(r"[a-z0-9'\-]+", needle) if t]
    if not target or len(target) > len(words):
        return None
    for i in range(0, len(words) - len(target) + 1):
        if words[i:i + len(target)] != target:
            continue
        start = cleaned[i][1]
        end = cleaned[i + len(target) - 1][2]
        # token 序列已逐词相等；原实现用带标点的原始字符串复核，
        # 导致整句末尾的句号/问号使匹配失败。
        return start, end, i, i + len(target)
    return None


def attach_spans(content: dict, rows: list) -> int:
    """给 words/phrases/grammar 写入 char/token 区间；返回成功写入条数。"""
    count = 0
    for key, text_key in (("words", "word"), ("phrases", "phrase"), ("grammar", "examples")):
        for item in content.get(key) or []:
            seg = item.get("seg")
            if not isinstance(seg, int) or seg < 0 or seg >= len(rows):
                continue
            if key == "grammar":
                # 例句先用原文原样定位；_content_text 会去掉停用词，
                # 破坏 "the app is fast" 这类 token 连续性。
                candidates = [str(x) for x in (item.get("examples") or [])]
                candidates += [str(item.get("structure") or ""),
                               str(item.get("title") or "")]
                candidates += [_content_text(x) for x in (item.get("examples") or [])]
                candidates = [x for x in candidates if x]
            else:
                candidates = [str(item.get(text_key) or "")]
            found = None
            for text in candidates:
                found = locate_span(rows[seg].en, text)
                if found:
                    break
            if not found:
                continue
            item["start"], item["end"], item["tokenStart"], item["tokenEnd"] = found
            count += 1
    return count


def reattach_content_file(path: str, rows: list, dry_run: bool = True) -> dict:
    """对单个 content JSON 按新规则重算 span；dry_run 时只统计不落盘。"""
    import json
    from pathlib import Path

    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    before = json.dumps(data.get("grammar") or [], ensure_ascii=False, sort_keys=True)
    count = attach_spans(data, rows)
    after = json.dumps(data.get("grammar") or [], ensure_ascii=False, sort_keys=True)
    if not dry_run:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"path": str(p), "spans": count, "changed": before != after, "dry_run": dry_run}
