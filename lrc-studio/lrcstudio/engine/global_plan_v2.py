"""三阶段教材生成 v2：全局规划 → 批次并行 → 本地整合。

v2 相对 v1 的三项升级（P0/P1/P2）：
  P0 语义真实化：规划阶段让模型产出真实释义/词性/例句证据的术语表 +
                 从材料归纳的语法主题（带 evidence_seg）；批次阶段强制复用，
                 整合阶段用 evidence_seg 原文做语法例句 → 主题与例句语义一致。
  P1 难度分级：词条/语法/内容带 CEFR level 字段；规划按目标级别选词，
                 支持一次生成多级别版本（A2/B1/B2/C1）。
  P2 自适应布局：每页句数、每页词条数按材料长度与目标级别动态调整。

架构骨架（分布保证）不变：全局规划态显式注入、批次并行、整合层强制对齐。
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import time

from . import ai
from .enrich import (_json_object, _repair_word_map,
                     _unmatched_words, _word_map, _word_tokens)
from .pack import empty_content
from .span import attach_spans, locate_span

# ---------------------------------------------------------------- 常量
PAGE = 12
DEFAULT_BATCH_PAGES = 4
LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")
# 默认一次生成全部难度：不在生成期筛掉任何级别，只给每个知识点标注 level，
# 由学习端 / PDF 导出端按需勾选。显式设置 genLevel=A2 等仍保留旧的目标级别行为。
DEFAULT_LEVEL = "ALL"

# P1：不同级别的词汇密度与语法复杂度取向（供 prompt 与布局使用）
LEVEL_PROFILE = {
    "ALL": {"words_per_page": 5,
            "grammar": "覆盖 A1-C2 各档真实出现的语法现象，从基础句型到高阶结构都要保留",
            "note": "保留全部领域词与低频表达，逐条标注 CEFR 难度，不按单一级别删减"},
    "A1": {"words_per_page": 2, "grammar": "仅限最基础句型（主谓宾、be 动词、一般现在时）", "note": "只用高频短句，忽略超纲领域词"},
    "A2": {"words_per_page": 2, "grammar": "基础句型 + 常见时态 + 简单连词", "note": "可保留核心领域词的简单释义"},
    "B1": {"words_per_page": 3, "grammar": "常见从句、条件句、被动语态", "note": "保留主要领域词"},
    "B2": {"words_per_page": 3, "grammar": "复杂从句、虚拟/推断、非谓语、学术表达", "note": "完整保留领域词与搭配"},
    "C1": {"words_per_page": 4, "grammar": "高阶结构、惯用搭配、语域与修辞", "note": "保留全部领域词与低频表达"},
    "C2": {"words_per_page": 4, "grammar": "接近母语者的细微语用与风格", "note": "保留全部"},
}

_STOP = set("""a an the and or but if then than that this these those to of in on at by for with
as is are was were be been being do does did done have has had having will would can could
should may might must not no nor so very just also only even still yet about into over under
out up down off again more most much many some any all each every both few other another own
same such it its they them their he him his she her we us our you your i me my who whom whose
which what when where why how there here from during before after while because although though
""".split())

# 泛化：播客/视频字幕常含广告、赞助、版权声明、片尾促销。这些不是教学内容，
# 用通用模式识别并在词条例句/短语/语法例句中跳过，避免把 "Copyright ... Limited"
# 或 "Not valid with other offers" 教成英语知识点。
_PROMO_RE = re.compile(
    r"(copyright|all rights reserved|rights reserved|®|™|"
    r"sponsored by|brought to you by|this episode is brought|"
    r"follow us on|subscribe to|link in the description|in the description below|"
    r"check out our|sign up for|use code|promo code|discount code|"
    r"offer ends|plus tax|no purchase necessary|terms and conditions|"
    r"see dealer|must present|valid with other offers|not valid with|"
    r"customer service|limited time|call now|learn more at|visit us at|"
    r"you have been listening to|you've been listening to|production for the|"
    r"thanks for (joining|listening)|until next time|see you next time)",
    re.I)


def _is_promo(en: str) -> bool:
    return bool(_PROMO_RE.search(en or ""))


def _norm_level(value, fallback: str = "B1") -> str:
    """把模型给的 level 规整到 LEVELS；缺失/错误时按文本估计。"""
    lv = str(value or "").strip().upper()
    if lv in LEVELS:
        return lv
    return fallback if fallback in LEVELS else "B1"


# ---------------------------------------------------------------- P2 自适应布局
def adapt_layout(n: int, level: str = DEFAULT_LEVEL) -> dict:
    """P2：按材料长度与目标级别，自适应每页句数与每页词条数。"""
    level = level if level in LEVEL_PROFILE else DEFAULT_LEVEL
    if n < 60:
        page = 8
    elif n < 200:
        page = 10
    elif n < 1500:
        page = 12
    else:
        page = 16
    words_per_page = LEVEL_PROFILE[level]["words_per_page"]
    pages = [(s, min(s + page - 1, n - 1)) for s in range(0, n, page)]
    return {"page_size": page, "words_per_page": words_per_page,
            "pages": pages, "n_pages": len(pages), "level": level}


def _caps(n: int, layout: dict) -> dict[str, int]:
    npages = layout["n_pages"]
    return {
        "words": min(600, max(16, npages * layout["words_per_page"])),
        "phrases": min(240, max(8, npages)),
        "grammar": min(240, max(5, npages)),
        "questions": min(200, max(8, n // 10)),
        "quiz": min(160, max(6, n // 14)),
    }


def _anchor(lo: int, hi: int, ratio: float) -> int:
    return lo + round(max(0.0, min(1.0, ratio)) * (hi - lo))


def _page_anchors(lo: int, hi: int, n_words: int) -> dict[str, list[int]]:
    """页内锚点：词均匀分布在 15%~85%，语法中段，短语后段。"""
    wr = [0.15 + 0.7 * (i / max(1, n_words - 1)) for i in range(n_words)]
    return {"words": [_anchor(lo, hi, r) for r in wr],
            "grammar": [_anchor(lo, hi, 0.5)],
            "phrases": [_anchor(lo, hi, 0.7)]}


def _resolve_seg(text: str, seg: int, rows: list, lo: int, hi: int) -> int:
    """把页锚点 seg 校正到 text 在本页真实出现的句子；找不到则保留锚点。

    页锚点只保证"每页都有词/短语"，并不等于词条的真实出现位置。若直接用锚点
    当 seg，前端 chip 按 seg 挂到锚点句、下划线却按文本命中真实句，出现错位；
    attach_spans 也因锚点句不含该词而写不进 span。这里在本页内按距锚点由近及远
    找真实出现句，让 seg 既能定位，又不破坏分页分布。
    """
    if not text:
        return seg
    end = min(hi, len(rows) - 1)
    if lo > end:
        return seg
    for s in sorted(range(lo, end + 1), key=lambda x: abs(x - seg)):
        if locate_span(rows[s].en, text):
            return s
    return seg


# ---------------------------------------------------------------- P0 提示词
PLAN_SYSTEM = '''你是英语教材总编。请先通读全部字幕，再只输出一个 JSON 对象，不要解释、不要 Markdown。

目标级别：__LEVEL__。__LEVEL_NOTE__。语法取向：__GRAMMAR_FOCUS__。

字段：
{
 "genre": "narration|dialogue|lecture",
 "glossary": [
   {"en":"原文中值得教的词或短语","zh":"准确中文释义","en_def":"简明英文释义",
    "ipa":"/音标/","pos":"词性缩写","level":"A1|A2|B1|B2|C1|C2",
    "example_seg":例句的全局句号,"note":"可选搭配/辨析"}
 ],
 "grammar_themes": [
   {"theme":"从本课真实出现的语法现象归纳的语法点名称",
    "structure":"结构公式","explanation":"中文讲解","level":"A1|A2|B1|B2|C1|C2",
    "evidence_seg":证明该语法点确实出现的句子全局句号}
 ],
 "roadmap": [
   {"page":0,"lo":0,"hi":11,"theme":"本页主讲语法点(取自grammar_themes)",
    "words":[{"word":"词条(取自glossary的en)","seg":0}]}
 ]
}

硬性要求：
1. 术语优先选本课核心领域词（如 load balancer、caching、sharding、trade-off、TTL），
   不要选 video、honestly、ultimately、let's 这类泛词或功能词；宁可少而准。
2. glossary 每个词的 level 按 CEFR 认真估计；example_seg 必须是该词真实出现的句子。
3. grammar_themes 必须从字幕里真实出现的语法现象归纳，每个都要给 evidence_seg 证据句，
   不要套用通用语法清单；theme 名称要具体（如"第一条件句 if+现在时"而非"条件句"）。
   证据句里必须真的出现该语法结构：例如标"第二条件句"的句子里必须有 if+过去时+would，
   标"被动语态"的句子里必须有 be+过去分词；证据句里没有该结构就不要归纳这个主题。
   每个主题必须按真实复杂度标注 level（A1-C2），不要全部标成同一档。
4. roadmap 必须恰好 __PAGES__ 页，page 从 0 递增，lo/hi 用给定页区间；
   每页 theme 从 grammar_themes 里选并在全书轮换、相邻页不同；
   words 的 word 必须来自 glossary，seg 必须落在本页 lo~hi 内，同一页内互不相同。
5. __LEVEL_RULE__
6. 字幕常含【非教学段落】：广告（卖车/促销/优惠券）、版权声明、片头片尾、频道推广、
   "check out our.../link in the description/see dealer" 等。这些段落的词句一律不得选入
   glossary、grammar_themes 或 roadmap；它们是噪声，不是本课要教的内容。只从教学正文里选材。'''


BATCH_SYSTEM = '''你是英语精读编辑。严格按给定的【全局规划态】为若干页产出可直接用于学习 App 的精读资料。
只输出一个 JSON 对象，不要 Markdown，不要解释。只产出这些块：__PARTS__

JSON 结构（按需输出对应字段）：
{
 "translation":[{"i":全局句号,"zh":"准确口语化中文"}],
 "summary":"100-160 字中文摘要",
 "words":[{"word":"必须与规划态一致","phonetic":"音标","pronunciations":[{"accent":"us|uk","ipa":"/音标/"}],
           "meanings":[{"pos":"词性","definition_en":"英文释义","meaning":"中文释义",
                        "examples":[{"en":"取自原文例句","zh":"中文翻译"}]}],
           "seg":全局句号,"note":"搭配/辨析"}],
 "phrases":[{"phrase":"原文连续搭配","usage":"中文用法","seg":全局句号}],
 "grammar":[{"title":"必须与本页 theme 一致","structure":"必须与本页 theme_structure 一致",
             "definition":"中文讲解","examples":["必须取自 evidence_seg 对应的原文句子"],"seg":全局句号}],
 "questions":[{"kind":"listen|detail|infer|main","q":"问题","a":"参考答案","seg":全局句号}],
 "quiz":[{"q":"题干","options":["A","B","C","D"],"answer":0,"seg":全局句号,"explain":"可选"}],
 "wordMap":[{"word":"词典形式","source":"原文实际词形","seg":全局句号}]
}

硬性要求（违反会导致条目被程序丢弃）：
1. words 必须逐条采用【本页 words】分配的 word 与 seg，不得新增、改词、改 seg；
   中文释义采用规划态 glossary 里的 zh，英文释义用 en_def，音标用 ipa；
   每条 meanings.examples 至少 1 条，en 必须取自 example_seg 那句原文。
2. grammar 每页恰好 1 条：title=本页 theme，structure=本页 theme_structure，
   definition=本页 explanation，examples 必须是 evidence_seg 对应句子【逐字原文】。
   绝不要自己编例句或套通用语法——例句和语法点语义必须一致。
3. phrases 每页 1 条，取本页后段的原文连续搭配（有意义的多词组合，不要 "This video"、
   "steps We" 这种跨句或无意义片段），seg 落在本页区间内。禁止从广告/版权声明/片头片尾
   （如 Copyright、offer、plus tax、see dealer、link in the description）里抽短语。
4. 所有 seg 必须是给定的全局句号且落在本页 lo~hi 内。
5. translation 覆盖本批所有句子；questions 每段 2-4 个且首个为 listen；quiz 每段最多 3 个。'''


INTEGRATE_SYSTEM = '''你是教材终审整合器。输入全书词条/短语/语法与规划态，只输出一个 JSON 对象，不要解释。
字段：{"summary":"中文课程摘要（120字内）","goals":["中文学习目标"],"tips":["中文练习建议"],
       "gaps":["明显缺漏的讲解点"],"terms":[{"en":"术语","zh":"统一译法"}]}
任务：核对实际释义与术语表是否一致、指出跨页重复的主题、列出仍明显缺漏的讲解点。
gaps 不超过 5 条，terms 不超过 20 条。不得编造课程内容；信息不足时给通用的精听建议。'''


# ---------------------------------------------------------------- 工具
def _content_words(en: str) -> list[str]:
    return [t for t in re.findall(r"[A-Za-z][A-Za-z'\-]*", en or "")
            if len(t) > 3 and t.lower() not in _STOP and not t.isdigit()]


def _content_pairs(en: str) -> list[str]:
    toks = re.findall(r"[A-Za-z][A-Za-z'\-]*", en or "")
    out = []
    for n in (3, 2):
        for i in range(len(toks) - n + 1):
            part = toks[i:i + n]
            if sum(1 for t in part if t.lower() in _STOP) >= n - 1:
                continue
            out.append(" ".join(part))
    return out


def _validate_plan(data: dict, pages: list, layout: dict) -> dict | None:
    """校验并规范化 LLM 规划：要求 glossary 有真实释义、grammar_themes 有证据句。"""
    if not isinstance(data, dict):
        return None
    roadmap = data.get("roadmap")
    if not isinstance(roadmap, list) or len(roadmap) != len(pages):
        return None
    glossary: dict[str, dict] = {}
    for g in (data.get("glossary") or []):
        if not isinstance(g, dict):
            continue
        en, zh = str(g.get("en") or "").strip(), str(g.get("zh") or "").strip()
        if not en or not zh:
            continue
        lv = _norm_level(g.get("level"), _estimate_level(en))
        glossary[en.lower()] = {
            "en": en, "zh": zh,
            "en_def": str(g.get("en_def") or "").strip(),
            "ipa": str(g.get("ipa") or "").strip(),
            "pos": str(g.get("pos") or "").strip(),
            "level": lv,
            "example_seg": g.get("example_seg") if isinstance(g.get("example_seg"), int) else None,
            "note": str(g.get("note") or "").strip(),
        }
    if len(glossary) < 3:
        return None
    themes = []
    for t in (data.get("grammar_themes") or []):
        if not isinstance(t, dict) or not str(t.get("theme") or "").strip():
            continue
        ev = t.get("evidence_seg")
        theme = str(t["theme"]).strip()
        themes.append({"theme": theme,
                       "structure": str(t.get("structure") or "").strip(),
                       "explanation": str(t.get("explanation") or "").strip(),
                       "level": _norm_level(t.get("level"), _estimate_level(theme)),
                       "evidence_seg": ev if isinstance(ev, int) else None})
    if not themes:
        return None
    # ---- 主题：从 LLM 的 roadmap 取，缺失则轮转 ----
    # 主题自带 evidence_seg（全局句号）。同一主题被轮转到多页时，若仍沿用原
    # evidence，例句就来自别页，讲解卡与本页原文分家（There be 错位根因）。
    # 规则：优先取 LLM 本页标注且证据在本页的主题；否则取任一证据在本页且
    # 本页尚未用过的主题；确实没有才轮转，并由 _enforce_plan 把例句改成本页句。
    def _theme_in_page(t, lo, hi) -> bool:
        ev = t.get("evidence_seg")
        return isinstance(ev, int) and lo <= ev <= hi

    page_themes = []
    used: set[int] = set()
    for pi, (lo, hi) in enumerate(pages):
        e = roadmap[pi]
        theme = str(e.get("theme") or "").strip() if isinstance(e, dict) else ""
        match = next((t for t in themes if t["theme"] == theme
                      and _theme_in_page(t, lo, hi)), None)
        if match is None:
            match = next((t for i, t in enumerate(themes)
                          if i not in used and _theme_in_page(t, lo, hi)), None)
        if match is None:
            match = next((t for i, t in enumerate(themes) if i not in used), None) \
                or themes[pi % len(themes)]
        used.add(themes.index(match))
        page_themes.append(match)

    # ---- 词条到页的分配：不信 LLM 给的 seg（实测它把核心词全堆在前几页）。
    #      按真实出现位置尽量归页，然后把词表【轮转铺满】每一页。
    #      词可跨页复用（同一词在不同页复习合理），这是保证"每页都有词"的最稳方式。 ----
    wpp = layout["words_per_page"]
    npages = len(pages)
    pool = list(glossary.keys())
    if not pool:
        return None
    # 泛化：短材料词表可能小于总槽位（如 20 词 vs 7页×3=21槽）。此时强行轮转会
    # 造成大量跨页重复。按词表容量下调每页词数，宁可每页少而精，也不硬凑重复。
    if len(pool) < npages * wpp:
        wpp = max(1, len(pool) // npages)
        layout = dict(layout)
        layout["words_per_page"] = wpp

    def _page_of_seg(seg):
        if not isinstance(seg, int):
            return None
        for pi, (lo, hi) in enumerate(pages):
            if lo <= seg <= hi:
                return pi
        return None

    assigned: dict[int, list[str]] = {i: [] for i in range(npages)}
    # 一轮：每个词优先放到它真实出现的页（每页最多 wpp 个）
    for word, g in glossary.items():
        pi = _page_of_seg(g.get("example_seg"))
        if pi is not None and len(assigned[pi]) < wpp and word not in assigned[pi]:
            assigned[pi].append(word)
    # 二轮：按全局轮转索引，把每页补满到 wpp（允许跨页复用）
    # 用 (page_i + slot_j) 做起始偏移，保证相邻页词不同、全书铺开。
    for pi in range(npages):
        for slot in range(wpp):
            if len(assigned[pi]) >= wpp:
                break
            cand = pool[(pi + slot * max(1, npages // max(1, wpp))) % len(pool)]
            if cand not in assigned[pi]:
                assigned[pi].append(cand)
            else:
                # 该词已在本页，换下一个
                cand = pool[(pool.index(cand) + 1) % len(pool)]
                if cand not in assigned[pi]:
                    assigned[pi].append(cand)

    cleaned = []
    for pi, (lo, hi) in enumerate(pages):
        match = page_themes[pi]
        words = [{"word": w, "seg": lo} for w in assigned[pi]]  # seg 占位，整合层按锚点覆盖
        cleaned.append({"page": pi, "lo": lo, "hi": hi,
                        "theme": match["theme"], "theme_structure": match["structure"],
                        "explanation": match["explanation"], "level": match["level"],
                        "evidence_seg": match["evidence_seg"],
                        "words": words,
                        "_anchors": _page_anchors(lo, hi, len(words))})
    genre = str(data.get("genre") or "lecture")
    if genre not in ("narration", "dialogue", "lecture"):
        genre = "lecture"
    return {"genre": genre, "glossary": glossary, "grammar_themes": themes,
            "roadmap": cleaned, "words_per_page": wpp}


def _deterministic_plan(rows: list, layout: dict) -> dict:
    """LLM 规划失败时的兜底（v1 规则）：真实抽词 + 主干句型。"""
    pages = layout["pages"]
    target_level = layout.get("level") or DEFAULT_LEVEL
    glossary: dict[str, dict] = {}
    used: set[str] = set()
    roadmap = []
    theme_level = (_estimate_level("主干句型") if target_level == "ALL"
                   else _norm_level(target_level, "B1"))
    for pi, (lo, hi) in enumerate(pages):
        anchors = _page_anchors(lo, hi, layout["words_per_page"])
        words = []
        for seg in anchors["words"]:
            cand = _content_words(rows[seg].en if seg < len(rows) else "")
            pick = next((w for w in cand if w.lower() not in used), None)
            if not pick:
                for s in range(lo, hi + 1):
                    pick = next((w for w in _content_words(rows[s].en)
                                 if w.lower() not in used), None)
                    if pick:
                        seg = s
                        break
            if not pick:
                continue
            used.add(pick.lower())
            fallback_level = (_estimate_level(pick) if target_level == "ALL"
                              else _norm_level(target_level, "B1"))
            glossary.setdefault(pick.lower(), {
                "en": pick, "zh": f"（本课词）{pick}", "en_def": "", "ipa": "",
                "pos": "", "level": fallback_level, "example_seg": seg, "note": ""})
            words.append({"word": pick, "seg": seg})
        roadmap.append({"page": pi, "lo": lo, "hi": hi, "theme": "主干句型",
                        "theme_structure": "主语 + 谓语 + 宾语", "explanation": "基本陈述结构",
                        "level": theme_level, "evidence_seg": lo,
                        "words": words, "_anchors": anchors})
    return {"genre": "lecture", "glossary": glossary,
            "grammar_themes": [{"theme": "主干句型", "structure": "主语 + 谓语 + 宾语",
                                "explanation": "基本陈述结构", "level": theme_level,
                                "evidence_seg": 0}],
            "roadmap": roadmap, "_fallback": True}


def _global_plan(cfg: dict, rows: list, title: str, layout: dict) -> dict:
    """阶段 1：一次调用读入全文，产出语义规划态；失败则确定性兜底。"""
    pages, level = layout["pages"], layout["level"]
    profile = LEVEL_PROFILE[level]
    fallback = _deterministic_plan(rows, layout)
    level_rule = ("目标级别为 ALL：不要按单一难度删减；A1-C2 各档真实出现的词句都要保留，"
                  "glossary 与 grammar_themes 必须逐条标注 level，供学习端按需筛选。"
                  if level == "ALL" else
                  f"目标级别为 {level}：只侧重该难度；超出该级别的领域词可保留但要在 note 标注“（超纲扩展）”。")
    user = ("这是课程全部字幕，每句带全局句号：\n"
            + "\n".join(f"[{i}] {r.en}" for i, r in enumerate(rows))
            + f"\n\n课程标题：{title or '（无）'}"
            + f"\n请按目标级别 {level} 输出覆盖全部 {len(pages)} 页的规划态 JSON，并为每个知识点标注 level。")
    system = (PLAN_SYSTEM.replace("__LEVEL__", level)
              .replace("__LEVEL_NOTE__", profile["note"])
              .replace("__GRAMMAR_FOCUS__", profile["grammar"])
              .replace("__LEVEL_RULE__", level_rule)
              .replace("__PAGES__", str(len(pages))))
    try:
        raw = ai.chat(cfg, system, user, timeout=cfg.get("timeout"))
        data = _validate_plan(_json_object(raw), pages, layout)
        if data:
            return data
    except Exception:
        pass
    return fallback


def _batch_worker(cfg: dict, entries: list, plan: dict, rows: list,
                  parts: set, number: int, total: int) -> dict:
    """阶段 2：单批生成，注入规划态。"""
    lo, hi = entries[0]["lo"], entries[-1]["hi"]
    lines = "\n".join(
        f"[{i}] {(rows[i].en or '').strip()} || {(rows[i].zh or '').strip()}"
        for i in range(lo, hi + 1))
    pi_first, pi_last = entries[0]["page"], entries[-1]["page"]
    themes_before = [e["theme"] for e in plan["roadmap"] if e["page"] < pi_first][-2:]
    themes_after = [e["theme"] for e in plan["roadmap"] if e["page"] > pi_last][:2]
    need_words = {w["word"].lower() for e in entries for w in e["words"]}
    glossary = {k: v for k, v in plan["glossary"].items() if k in need_words}
    payload = {
        "roadmap": [{k: e[k] for k in ("page", "lo", "hi", "theme", "theme_structure",
                                       "explanation", "evidence_seg", "words")}
                    for e in entries],
        "glossary": glossary,
        "themes_before": themes_before,
        "themes_after": themes_after,
    }
    user = (f"批次 {number}/{total}。本批页区间 [{lo},{hi}]。\n"
            f"【全局规划态】\n{json.dumps(payload, ensure_ascii=False)}\n"
            f"句子（全局句号从 0 开始）：\n{lines}")
    system = BATCH_SYSTEM.replace("__PARTS__", ", ".join(sorted(parts)))
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    raw = ai.chat_messages(cfg, messages, timeout=cfg.get("timeout"))
    data = _json_object(raw)
    if "words" in parts:
        tokens = _word_tokens(" ".join(rows[i].en or "" for i in range(lo, hi + 1)))
        mapping = _word_map(data)
        missing = _unmatched_words(data.get("words"), tokens, mapping)
        if missing:
            mapping.update(_repair_word_map(cfg, system, user, raw, missing, tokens,
                                            timeout=cfg.get("timeout")))
        if mapping:
            data["wordMap"] = [{"word": k, "source": v} for k, v in mapping.items()]
    return data


def _batch_safe(cfg, entries, plan, rows, parts, number, total) -> dict:
    """单批容错：网络/限流失败先重试；输出截断则对半拆分。"""
    import time
    last_exc = None
    for attempt in range(3):  # 偶发 404/限流/超时，退避重试
        try:
            return _batch_worker(cfg, entries, plan, rows, parts, number, total)
        except Exception as exc:
            last_exc = exc
            msg = str(exc)
            trunc = any(k in msg for k in
                        ("JSON", "json", "Expecting", "截断", "truncat", "length"))
            if not trunc:
                time.sleep(1.5 * (attempt + 1))  # 退避后重试
                continue
            if len(entries) <= 1:
                raise
            mid = len(entries) // 2
            a = _batch_safe(cfg, entries[:mid], plan, rows, parts, number, total)
            b = _batch_safe(cfg, entries[mid:], plan, rows, parts, number, total)
            out = {}
            for key in set(a) | set(b):
                va, vb = a.get(key), b.get(key)
                out[key] = (va or []) + (vb or []) \
                    if isinstance(va, list) or isinstance(vb, list) else (va or vb)
            return out
    raise last_exc  # type: ignore[misc]


# ---------------------------------------------------------------- 整合（P0 核心）
def _enforce_plan(collected: list, plan: dict, rows: list, caps: dict) -> dict:
    """整合层：用规划态强制对齐 seg/释义/主题，例句用 evidence_seg 原文。"""
    roadmap = plan["roadmap"]
    glossary = plan["glossary"]
    words_model: dict[str, dict] = {}
    phrases, questions, quiz, summaries, translations = [], [], [], [], []
    for data in collected:
        for it in data.get("translation") or []:
            if isinstance(it, dict):
                i, zh = it.get("i"), str(it.get("zh") or "").strip()
                if isinstance(i, int) and 0 <= i < len(rows) and zh:
                    translations.append({"i": i, "zh": zh})
        if str(data.get("summary") or "").strip():
            summaries.append(str(data["summary"]).strip())
        for it in data.get("words") or []:
            if isinstance(it, dict) and it.get("word"):
                words_model.setdefault(str(it["word"]).lower(), it)
        for it in data.get("phrases") or []:
            if isinstance(it, dict) and str(it.get("phrase") or "").strip():
                phrases.append(it)
        for key, out in (("questions", questions), ("quiz", quiz)):
            for it in data.get(key) or []:
                if isinstance(it, dict) and it.get("q"):
                    out.append({k: v for k, v in it.items()
                                if k in ("kind", "q", "a", "options", "answer",
                                         "explain", "note", "seg")})

    # 词：seg 强制对齐，释义优先模型真实产出，兜底用 glossary
    final_words = []
    for e in roadmap:
        for anchor_seg, pw in zip(e["_anchors"]["words"], e["words"]):
            word, g = pw["word"], glossary.get(pw["word"].lower(), {})
            seg = anchor_seg if isinstance(anchor_seg, int) else pw["seg"]
            seg = min(max(seg, e["lo"]), e["hi"])
            # 锚点只负责铺满页面，seg 必须指向词真实出现的句子，
            # 否则前端 chip 与高亮分家，attach_spans 也写不进 span。
            seg = _resolve_seg(word, seg, rows, e["lo"], e["hi"])
            src = words_model.get(word.lower(), {})
            meanings = src.get("meanings") if isinstance(src.get("meanings"), list) else []
            if not meanings:
                ex_seg = g.get("example_seg")
                ex_seg = ex_seg if isinstance(ex_seg, int) and 0 <= ex_seg < len(rows) else seg
                meanings = [{"pos": g.get("pos", ""), "definition_en": g.get("en_def", ""),
                             "meaning": g.get("zh", ""),
                             "examples": [{"en": (rows[ex_seg].en or "").strip()[:200],
                                           "zh": (rows[ex_seg].zh or "").strip()[:200]}]}]
            meanings = [m for m in meanings if isinstance(m, dict)][:3]
            final_words.append({
                "word": word,
                "phonetic": str(src.get("phonetic") or g.get("ipa") or ""),
                "pronunciations": src.get("pronunciations") or (
                    [{"accent": "us", "ipa": g["ipa"]}] if g.get("ipa") else []),
                "meanings": meanings,
                "seg": seg,
                "note": str(src.get("note") or g.get("note") or ""),
                "level": _norm_level(g.get("level"), _estimate_level(word)),
            })
    # 不按单词全局去重：同一词在不同页复习是合理的，且全局去重会砍掉
    # 铺到后段页的词，重新造成"前重后轻"。只允许 (词, 页内seg) 精确重复。
    final_words = _dedupe(final_words, lambda x: (x["word"].lower(), x["seg"]), caps["words"])

    # 短语：按页归位，缺失用真实搭配回填
    phrase_by_page: dict[int, dict] = {}
    for it in phrases:
        seg, phrase = it.get("seg"), str(it.get("phrase") or "").strip()
        pi = next((e["page"] for e in roadmap
                   if isinstance(seg, int) and e["lo"] <= seg <= e["hi"]), None)
        if pi is not None:
            phrase_by_page.setdefault(pi, it)
    def _clean_phrase_seg(start: int, e: dict) -> tuple[int | None, list[str]]:
        """从锚点起在本页内找第一个非广告句，返回 (seg, 该句搭配)。"""
        candidates = [start] + [s for s in range(e["lo"], e["hi"] + 1) if s != start]
        for s in candidates:
            if s >= len(rows):
                continue
            if _is_promo(rows[s].en):
                continue
            pairs = _content_pairs(rows[s].en)
            if pairs:
                return s, pairs
        return None, []

    final_phrases = []
    for e in roadmap:
        pi = e["page"]
        seg = e["_anchors"]["phrases"][0]
        it = phrase_by_page.get(pi)
        # 模型给的短语若来自广告句或本身是广告文本 → 丢弃，走回填
        phrase_text = str(it.get("phrase") or "").strip() if it else ""
        if it and (_is_promo(phrase_text) or _is_promo(rows[it["seg"]].en if isinstance(it.get("seg"), int) and it["seg"] < len(rows) else "")):
            it = None
        if it:
            item = dict(it)
            # 同上：短语 chip 必须挂在它真实出现的句子，不能停在页锚点。
            item["seg"] = _resolve_seg(phrase_text, seg, rows, e["lo"], e["hi"])
            item["phrase"] = phrase_text
            item["usage"] = str(item.get("usage") or "")
            if _is_promo(item["usage"]):
                item["usage"] = ""
        else:
            clean_seg, pairs = _clean_phrase_seg(seg, e)
            if clean_seg is None:
                continue
            item = {"phrase": pairs[0], "usage": "", "seg": clean_seg}
        # usage 兜底：用中文译文里对应的搭配说明，而非占位符
        if not item.get("usage"):
            seg_i = item["seg"]
            zh = (rows[seg_i].zh or "").strip() if seg_i < len(rows) else ""
            item["usage"] = (zh[:60] + "（见本句）") if zh else "本课原文搭配"
        item["level"] = _norm_level(item.get("level"), _estimate_level(item["phrase"]))
        final_phrases.append(item)
    final_phrases = _dedupe(final_phrases, lambda x: x["phrase"].lower(), caps["phrases"])

    # 语法：每页 1 条。主题/结构/讲解取规划态；例句优先用模型在本页产出的
    # （它读过本页原文，例句与主题语义相关且多样），兜底用本页证据句。
    final_grammar = []
    model_grammar: dict[int, dict] = {}
    for d in collected:
        for it in d.get("grammar") or []:
            if not isinstance(it, dict):
                continue
            seg = it.get("seg")
            pi = next((e["page"] for e in roadmap
                       if isinstance(seg, int) and e["lo"] <= seg <= e["hi"]), None)
            if pi is not None and it.get("examples"):
                model_grammar.setdefault(pi, it)
    for e in roadmap:
        pi = e["page"]
        anchor = min(e["_anchors"]["grammar"][0], e["hi"])
        lo, hi = e["lo"], min(e["hi"], len(rows) - 1)
        src = model_grammar.get(pi, {})
        # 讲解卡、例句高亮、点读必须落在同一句原文上。evidence_seg 是 LLM 给的
        # 全局句号，主题轮转后会指向别的页（实测 There be 同时挂到 P2/P32/P62，
        # 三条例句都来自第 32 句），seg 却停在页锚点 → 无法定位原文。
        # 这里强制 evidence 落在本页：跨页证据退回本页模型例句，再退回锚点句。
        ev = e.get("evidence_seg")
        example_seg = None
        if isinstance(ev, int) and lo <= ev <= hi and not _is_promo(rows[ev].en):
            example_seg = ev
        else:
            for x in (str(x) for x in (src.get("examples") or []) if str(x).strip()):
                if _is_promo(x):
                    continue
                example_seg = next((s for s in range(lo, hi + 1)
                                    if locate_span(rows[s].en, x)), None)
                if example_seg is not None:
                    break
        if example_seg is None:
            example_seg = anchor if lo <= anchor <= hi and not _is_promo(rows[anchor].en) else next(
                (s for s in range(lo, hi + 1) if s < len(rows) and not _is_promo(rows[s].en)), None)
        if example_seg is None:
            continue
        seg = example_seg
        # 例句一律取该句原文；span 定位与例句逐词相等，前端才能高亮并点读。
        examples = [(rows[seg].en or "").strip()[:240]]
        examples = [x for x in examples if x]
        definition = str(src.get("definition") or e.get("explanation") or "").strip() \
            or f"本课第 {pi + 1} 页聚焦{e['theme']}。"
        final_grammar.append({
            "title": f"{e['theme']}·P{pi + 1}",  # 标题带页号，保证每页一条不被误去重
            "theme": e["theme"],
            "structure": e["theme_structure"],
            "definition": definition,
            "examples": examples,
            "example_zh": (rows[seg].zh or "").strip()[:240],
            "seg": seg, "evidence_seg": seg,
            "level": _norm_level(e.get("level"), _estimate_level(e["theme"])),
        })
    final_grammar = _dedupe(final_grammar, lambda x: (x["title"], x["seg"]), caps["grammar"])

    # 词条允许跨页复现（同一词在不同页复习是合理的教学行为），
    # 去重 key 用 (word, seg) 而非 word，否则全局去重会把铺到各页的词砍掉，
    # 导致后段页面无词——这正是最初要解决的"前重后轻"。
    return {
        "words": _dedupe(final_words, lambda x: (x["word"].lower(), x["seg"]), caps["words"]),
        "phrases": final_phrases, "grammar": final_grammar,
        "questions": _dedupe(questions, lambda x: x["q"].strip().lower(), caps["questions"]),
        "quiz": _dedupe(quiz, lambda x: x["q"].strip().lower(), caps["quiz"]),
        "translations": translations, "summaries": summaries,
    }


def _estimate_level(text: str) -> str:
    t = (text or "").lower()
    advanced = ("non-functional", "trade-off", "invalidation", "asynchronous",
                "denormal", "idempot", "consisten", "sharding", "replication",
                "virtual", "subjunctive", "participle", "inversion", "nominal")
    if any(k in t for k in advanced):
        return "C1"
    if len(t.split()) >= 4 or any(k in t for k in ("condition", "passive", "clause", "design")):
        return "B2"
    return "B1" if len(t.split()) >= 2 else "A2"


def _dedupe(items: list, keyfn, cap: int) -> list:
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


def _label_levels(assembled: dict) -> None:
    """给所有可学习点补齐 level：生成端只做标注，不做难度筛选。"""
    text_keys = {
        "words": ("word",), "phrases": ("phrase",),
        "grammar": ("theme", "title"), "questions": ("q",), "quiz": ("q",),
    }
    for key, keys in text_keys.items():
        for item in assembled.get(key) or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("level") or "").strip().upper() in LEVELS:
                continue
            text = " ".join(str(item.get(k) or "") for k in keys)
            item["level"] = _estimate_level(text)


def _warning_stats(warnings: list[str]) -> dict[str, int]:
    codes = (("丢弃词条（原文没有）", "word_not_in_source"),
             ("丢弃词条（seg 越界）", "word_seg_out_of_range"),
             ("丢弃词条（没有释义）", "word_no_meaning"),
             ("丢弃短语", "phrase_not_in_source"))
    out: dict[str, int] = {}
    for w in warnings:
        code = next((c for n, c in codes if n in str(w)), "other")
        out[code] = out.get(code, 0) + 1
    return out


def _apply_translations(data: dict, rows: list) -> None:
    for item in data.get("translation") or []:
        if not isinstance(item, dict):
            continue
        i, zh = item.get("i"), str(item.get("zh") or "").strip()
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(rows) and zh:
            rows[i].zh = zh


def _integrate_review(cfg: dict, rows: list, assembled: dict, plan: dict,
                      title: str, gaps_fallback: list[str]) -> dict:
    items = ([w["word"] for w in assembled["words"][:20]]
             + [p["phrase"] for p in assembled["phrases"][:20]]
             + [g["title"] for g in assembled["grammar"][:10]])
    user = ("课程前几句：" + "；".join(s.en or "" for s in rows[:6]) + "\n"
            + "已生成条目：" + "、".join(str(x) for x in items)
            + ("\n课程标题：" + title if title else ""))
    try:
        data = _json_object(ai.chat(cfg, INTEGRATE_SYSTEM, user, timeout=cfg.get("timeout")))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"summary": "", "goals": [], "tips": [], "gaps": gaps_fallback, "terms": []}


# ---------------------------------------------------------------- 主入口
def run_global(cfg: dict, rows: list, *, parts: set | None = None, title: str = "",
               unit_id: str = "", on_progress=None, cancel=None,
               max_failures: int = 3, level: str | None = None) -> dict:
    """三阶段主入口，返回结构与 orchestrator.run() 一致，额外携带 level 字段。"""
    parts = parts or {"zh", "words", "phrases", "grammar", "questions", "quiz", "summary"}
    level = (level or cfg.get("genLevel") or DEFAULT_LEVEL).upper()
    if level not in LEVEL_PROFILE:
        level = DEFAULT_LEVEL
    layout = adapt_layout(len(rows), level)
    caps = _caps(len(rows), layout)
    started = time.time()
    warnings: list[str] = []
    worker_cfg = dict(cfg)
    worker_cfg["model"] = cfg.get("genWorkerModel") or "deepseek-v4.1-flash-economy"
    review_cfg = dict(cfg)
    review_cfg["model"] = cfg.get("genReviewModel") or "deepseek-v4.1-flash"

    on_progress and on_progress(2, f"全局规划（{level}）中")
    try:
        batch_pages = max(1, min(16, int(cfg.get("genBatchPages") or DEFAULT_BATCH_PAGES)))
    except (TypeError, ValueError):
        batch_pages = DEFAULT_BATCH_PAGES
    plan = _global_plan(worker_cfg, rows, title, layout)
    groups = [plan["roadmap"][i:i + batch_pages]
              for i in range(0, len(plan["roadmap"]), batch_pages)]
    on_progress and on_progress(6, f"{layout['n_pages']} 页 · {len(groups)} 批 · {level}")

    try:
        concurrency = max(1, min(8, int(cfg.get("genConcurrency") or 2)))
    except (TypeError, ValueError):
        concurrency = 2
    results: list[dict | None] = [None] * len(groups)
    succeeded, failed_streak = 0, 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {}
        for n, entries in enumerate(groups, 1):
            if cancel is not None and cancel.is_set():
                break
            futures[pool.submit(_batch_safe, worker_cfg, entries, plan, rows,
                                parts, n, len(groups))] = n - 1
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
                warnings.append(f"第 {idx + 1} 批失败：{exc}")
                failed_streak += 1
                if max_failures > 0 and failed_streak >= max_failures:
                    for f in futures:
                        f.cancel()
                    raise RuntimeError(f"连续 {failed_streak} 批失败，已中止") from None
            on_progress and on_progress(
                6 + 84 * (succeeded + len(warnings)) / max(1, len(groups)),
                f"批次 {idx + 1}/{len(groups)}")

    collected = [r or {} for r in results]
    if "zh" in parts:
        for data in collected:
            _apply_translations(data, rows)
    assembled = _enforce_plan(collected, plan, rows, caps)
    _label_levels(assembled)

    on_progress and on_progress(92, "整合校核中")
    theme_counts: dict[str, int] = {}
    for e in plan["roadmap"]:
        theme_counts[e["theme"]] = theme_counts.get(e["theme"], 0) + 1
    gaps = [f"主题「{t}」覆盖 {c} 页，可补充变体" for t, c in theme_counts.items()
            if c > layout["n_pages"] * 0.4]
    review = _integrate_review(review_cfg, rows, assembled, plan, title, gaps)
    summary = str(review.get("summary") or "").strip()[:200]
    if not summary and assembled["summaries"]:
        summary = "；".join(assembled["summaries"][:4])[:200]
    if not summary:
        summary = "；".join((rows[i].zh or rows[i].en or "")
                            for i in range(min(3, len(rows))))[:160]

    page_size = layout["page_size"]
    content = empty_content(unit_id or "u001", title or "")
    content["level"] = level
    content["translation"] = summary
    content["lead"]["summary"] = summary
    content["lead"]["goals"] = [str(x) for x in (review.get("goals") or []) if str(x).strip()][:8]
    content["lead"]["tips"] = [str(x) for x in (review.get("tips") or []) if str(x).strip()][:8]
    content["review"] = {"gaps": [str(x) for x in (review.get("gaps") or []) if str(x).strip()][:5],
                         "terms": [x for x in (review.get("terms") or [])
                                   if isinstance(x, dict) and x.get("en") and x.get("zh")][:20]}
    content["text"] = [{"title": "", "lines": [
        {"en": s.en, "zh": s.zh, "seg": idx}
        for idx, s in enumerate(rows[i:i + page_size], start=i)]}
        for i in range(0, len(rows), page_size)]
    content["words"] = assembled["words"]
    content["phrases"] = assembled["phrases"]
    content["grammar"] = assembled["grammar"]
    content["questions"] = assembled["questions"]
    content["quiz"] = assembled["quiz"]
    attach_spans(content, rows)
    content["_meta"] = {
        "backend": "ai-global-plan-v2", "genre": plan["genre"], "level": level,
        "ai": {"model": ai.resolve_model(cfg), "parts": sorted(parts)},
        "sentenceCount": len(rows), "elapsedSec": round(time.time() - started, 1),
        "pages": layout["n_pages"], "batches": len(groups),
        "pageSize": page_size, "wordsPerPage": layout["words_per_page"],
        "calls": 1 + len(groups) + 1,
        "planFallback": bool(plan.get("_fallback")),
        "grammar_themes": [t["theme"] for t in plan["grammar_themes"]],
    }

    on_progress and on_progress(100, "完成")
    generated_words = sum(len(d.get("words") or []) for d in collected)
    return {
        "content": content,
        "sentences": [s.to_dict() for s in rows],
        "warnings": warnings[:80],
        "model": ai.resolve_model(cfg),
        "chunks": len(groups), "succeeded": succeeded, "level": level,
        "counts": {
            "words": len(assembled["words"]), "phrases": len(assembled["phrases"]),
            "grammar": len(assembled["grammar"]), "questions": len(assembled["questions"]),
            "quiz": len(assembled["quiz"]),
        },
        "stats": {"words": {"generated": generated_words, "kept": len(assembled["words"]),
                            "droppedByReason": _warning_stats(warnings)}},
    }
