"""时间轴核心：Sentence 数据结构，以及 LRC / SRT / VTT 的解析与导出。

整个程序只有一种中间表示：list[Sentence]。所有入口（导入字幕、ASR 转写、
静音切句、手动打点）都归一化到这里，所有出口（LRC / SRT / VTT / 课程包）
都从这里渲染。要改时间轴，只需要改这一处。

LRC 输出与 Lingua CourseForge 保持一致：[mm:ss.xx]英文 | 中文
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")

_LRC_TAG = re.compile(r"\[(\d{1,4}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_LRC_META = re.compile(r"^\[(?:ti|ar|al|by|offset|re|ve|au|length|tool):", re.I)
_SRT_TIME = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})"
)
_VTT_TIME = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{1,3})"
)


@dataclass
class Sentence:
    """一句：起点、终点（秒），英文原文，中文译文。"""

    start: float
    end: float
    en: str = ""
    zh: str = ""
    speaker: str = ""

    def is_empty(self) -> bool:
        return not (self.en.strip() or self.zh.strip())

    def to_dict(self) -> dict:
        data = {
            "start": round(float(self.start), 3),
            "end": round(float(self.end), 3),
            "en": self.en,
            "zh": self.zh,
        }
        if self.speaker:
            data["speaker"] = self.speaker
        return data

    @staticmethod
    def from_dict(d) -> "Sentence":
        return Sentence(
            float(d.get("start") or 0.0),
            float(d.get("end") or 0.0),
            str(d.get("en") or ""),
            str(d.get("zh") or ""),
            str(d.get("speaker") or d.get("spk") or ""),
        )


# --------------------------------------------------------------------- 文本工具

def clean_text(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))).strip()


def is_cjk_text(s: str) -> bool:
    """粗略判断是否以中文为主：CJK 字符占比超过 30%。"""
    t = re.sub(r"\s+", "", s or "")
    if not t:
        return False
    return len(CJK.findall(t)) / len(t) > 0.3


def split_bilingual(body: str) -> tuple[str, str]:
    """把「英文 | 中文」拆成两段。只在第一个 ' | ' 处切，避免正文里的竖线误伤。"""
    body = clean_text(body)
    if " | " in body:
        en, zh = body.split(" | ", 1)
        return en.strip(), zh.strip()
    return body, ""


def read_text(path) -> str:
    p = path if hasattr(path, "read_text") else None
    if p is None:
        from pathlib import Path

        p = Path(path)
    return p.read_text(encoding="utf-8-sig", errors="replace")


def read_lines(path) -> list[str] | None:
    """逐行文稿：一行一句。空文件返回 None。"""
    if not path:
        return None
    from pathlib import Path

    p = Path(path)
    if not p.is_file():
        raise RuntimeError(f"找不到文本文件：{p}")
    lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    return lines or None


# --------------------------------------------------------------------- 时间格式

def fmt_lrc_time(t: float) -> str:
    """LRC 时间戳：mm:ss.xx（百分秒），与 CourseForge / App 契约一致。"""
    total = max(0, int(round(float(t) * 1000)))
    m, rest = divmod(total, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{m:02d}:{s:02d}.{ms // 10:02d}"


def fmt_srt_time(t: float) -> str:
    total = max(0, int(round(float(t) * 1000)))
    h, rest = divmod(total, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def fmt_clock(t: float) -> str:
    total = max(0, int(round(float(t) * 1000)))
    m, rest = divmod(total, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{m:02d}:{s:02d}.{ms // 100:01d}"


def _lrc_seconds(m: re.Match) -> float:
    mm, ss, frac = m.group(1), m.group(2), m.group(3) or ""
    if frac:
        ms = int(frac) * (100 if len(frac) == 1 else 10 if len(frac) == 2 else 1)
    else:
        ms = 0
    return int(mm) * 60 + int(ss) + ms / 1000.0


def _ms4(h, m, s, frac) -> float:
    return (int(h or 0) * 3600 + int(m) * 60 + int(s)
            + int(str(frac).ljust(3, "0")[:3]) / 1000.0)


# --------------------------------------------------------------------- 解析

def parse_lrc(text: str) -> list[Sentence]:
    out: list[Sentence] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if not s or _LRC_META.match(s):
            continue
        tags = list(_LRC_TAG.finditer(s))
        if not tags:
            continue
        en, zh = split_bilingual(s[tags[-1].end():])
        if not (en or zh):
            continue
        for m in tags:
            out.append(Sentence(_lrc_seconds(m), 0.0, en, zh))
    return out


def _collect_blocks(text: str, time_re: re.Pattern) -> list[Sentence]:
    out: list[Sentence] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        m = time_re.search(lines[i])
        if not m:
            i += 1
            continue
        g = m.groups()
        if len(g) == 8:
            start, end = _ms4(g[0], g[1], g[2], g[3]), _ms4(g[4], g[5], g[6], g[7])
        else:
            start, end = _ms4(0, g[0], g[1], g[2]), _ms4(0, g[3], g[4], g[5])
        i += 1
        buf: list[str] = []
        while i < len(lines) and lines[i].strip():
            buf.append(clean_text(lines[i]))
            i += 1
        en, zh = _split_multiline([x for x in buf if x])
        if en or zh:
            out.append(Sentence(start, end, en, zh))
    return out


def _split_multiline(buf: list[str]) -> tuple[str, str]:
    """双语字幕常见「英文一行 + 中文一行」。按中文占比判断，不做无端猜测。"""
    if not buf:
        return "", ""
    if len(buf) == 1:
        return split_bilingual(buf[0])
    head = buf[0]
    tail = buf[1:]
    if not is_cjk_text(head) and all(is_cjk_text(t) for t in tail):
        return clean_text(" ".join([head])), clean_text(" ".join(tail))
    joined = clean_text(" ".join(buf))
    return split_bilingual(joined)


def parse_srt(text: str) -> list[Sentence]:
    return _collect_blocks(text, _SRT_TIME)


def parse_vtt(text: str) -> list[Sentence]:
    body = re.sub(r"(?m)^(WEBVTT|NOTE|STYLE|REGION)\b.*$", "", text)
    return _collect_blocks(body, _VTT_TIME)


def parse_any(text: str, name: str = "") -> list[Sentence]:
    """按扩展名分派；扩展名不可靠时退回内容嗅探。"""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext == "lrc":
        return parse_lrc(text)
    if ext == "srt":
        return parse_srt(text)
    if ext == "vtt":
        return parse_vtt(text)
    if "-->" in text:
        if re.search(r"\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}\s*-->", text):
            return parse_srt(text)
        return parse_vtt(text)
    return parse_lrc(text)


# --------------------------------------------------------------------- 规范化

def finish(sentences: list[Sentence], duration: float | None = None) -> list[Sentence]:
    """丢弃空行、按起点排序、补齐终点、消除重叠与倒挂。"""
    arr = [s for s in sentences if not s.is_empty()]
    arr.sort(key=lambda s: (float(s.start), float(s.end)))
    for i, s in enumerate(arr):
        if s.start < 0:
            s.start = 0.0
        nxt = arr[i + 1] if i + 1 < len(arr) else None
        cap = nxt.start if nxt else (duration if duration and duration > s.start else 0.0)
        if cap and cap > s.start:
            if s.end <= s.start + 0.02 or s.end > cap:
                s.end = max(s.start + 0.05, cap - 0.02)
        if s.end <= s.start + 0.02:
            s.end = s.start + 0.2
        if duration and s.end > duration:
            s.end = max(s.start + 0.05, duration)
    return arr


def check_timeline(sentences: list[Sentence], duration: float = 0.0) -> list[dict]:
    """时间轴体检。返回 [{level, index, msg}]，level 为 error / warn / info。"""
    issues: list[dict] = []
    for i, s in enumerate(sentences):
        tag = f"第 {i + 1} 句"
        if s.start < 0:
            issues.append({"level": "error", "index": i, "msg": f"{tag}：起点为负"})
        if s.end <= s.start:
            issues.append({"level": "error", "index": i, "msg": f"{tag}：终点不大于起点"})
        if s.is_empty():
            issues.append({"level": "error", "index": i, "msg": f"{tag}：没有任何文本"})
        elif not s.en.strip():
            issues.append({"level": "error", "index": i,
                           "msg": f"{tag}：缺英文原文，App 会直接跳过这句"})
        span = s.end - s.start
        if 0 < span < 0.3:
            issues.append({"level": "warn", "index": i, "msg": f"{tag}：只有 {span:.2f} 秒，可能太短"})
        if span > 25:
            issues.append({"level": "warn", "index": i, "msg": f"{tag}：长达 {span:.1f} 秒，建议拆分"})
        if duration and s.end > duration + 0.5:
            issues.append({"level": "error", "index": i,
                           "msg": f"{tag}：超出音频时长 {duration:.1f} 秒"})
        if i:
            prev = sentences[i - 1]
            if s.start < prev.start:
                issues.append({"level": "error", "index": i, "msg": f"{tag}：起点早于上一句"})
            elif s.start < prev.end - 0.01:
                issues.append({"level": "warn", "index": i,
                               "msg": f"{tag}：与上一句重叠 {prev.end - s.start:.2f} 秒"})
    return issues


# --------------------------------------------------------------------- 编辑操作

def _join_text(a: str, b: str) -> str:
    a, b = (a or "").strip(), (b or "").strip()
    if not a:
        return b
    if not b:
        return a
    if is_cjk_text(a[-1:]) or is_cjk_text(b[:1]):
        return a + b
    return a + " " + b


def merge_pair(a: Sentence, b: Sentence) -> Sentence:
    return Sentence(min(a.start, b.start), max(a.end, b.end),
                    _join_text(a.en, b.en), _join_text(a.zh, b.zh))


def _cut_text(text: str, ratio: float) -> tuple[str, str]:
    if not text:
        return "", ""
    cut = int(round(len(text) * max(0.0, min(1.0, ratio))))
    if 0 < cut < len(text) and text[cut - 1] != " " and text[cut] != " ":
        sp = text.rfind(" ", 0, cut)
        if sp > 0:
            cut = sp + 1
    return text[:cut].strip(), text[cut:].strip()


def split_sentence(s: Sentence, t: float) -> tuple[Sentence, Sentence]:
    """在 t 秒处把一句切成两句；文本按时间比例在词边界分配。"""
    span = max(0.01, s.end - s.start)
    ratio = max(0.02, min(0.98, (t - s.start) / span))
    a_en, b_en = _cut_text(s.en, ratio)
    a_zh, b_zh = _cut_text(s.zh, ratio)
    return Sentence(s.start, t, a_en, a_zh), Sentence(t, s.end, b_en, b_zh)


# --------------------------------------------------------------------- 导出

def to_lrc(sentences: list[Sentence], sep: str = " | ") -> str:
    lines: list[str] = []
    for s in sentences:
        en, zh = clean_text(s.en), clean_text(s.zh)
        if not (en or zh):
            continue
        body = f"{en}{sep}{zh}" if (en and zh) else (en or zh)
        lines.append(f"[{fmt_lrc_time(s.start)}]{body}")
    return "\n".join(lines) + ("\n" if lines else "")


def to_srt(sentences: list[Sentence]) -> str:
    blocks: list[str] = []
    n = 0
    for s in sentences:
        en, zh = clean_text(s.en), clean_text(s.zh)
        if not (en or zh):
            continue
        n += 1
        body = "\n".join(x for x in (en, zh) if x)
        blocks.append(f"{n}\n{fmt_srt_time(s.start)} --> {fmt_srt_time(s.end)}\n{body}\n")
    return "\n".join(blocks)


def to_vtt(sentences: list[Sentence]) -> str:
    blocks: list[str] = ["WEBVTT", ""]
    for s in sentences:
        en, zh = clean_text(s.en), clean_text(s.zh)
        if not (en or zh):
            continue
        body = "\n".join(x for x in (en, zh) if x)
        blocks.append(f"{fmt_srt_time(s.start).replace(',', '.')} --> "
                      f"{fmt_srt_time(s.end).replace(',', '.')}\n{body}\n")
    return "\n".join(blocks)


def stats(sentences: list[Sentence]) -> dict:
    """给界面看的概览。"""
    total = len(sentences)
    words = sum(len(re.findall(r"[A-Za-z']+", s.en)) for s in sentences)
    zh = sum(1 for s in sentences if s.zh.strip())
    end = max((s.end for s in sentences), default=0.0)
    return {"count": total, "words": words, "zhCount": zh, "lastEnd": round(end, 2)}
