# 教材生成编排优化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把教材生成从固定 24 句/块的串行流程，升级为可配置的「规划 → 并行分块 → 汇总复核」流水线，并为词条/短语/语法写入句内 span，支撑前端悬浮讲解。

**Architecture:** 保持 `ai.chat` 与 hub job 队列不变；新增 `span.py` 做确定性文本定位、新增 `orchestrator.py` 编排三个阶段；`enrich.py` 在配置开启时委托给 orchestrator，关闭时仍走原路径。配置存于 `lrc-studio/ai_config.json`。

**Tech Stack:** Python 3 标准库、`concurrent.futures.ThreadPoolExecutor`、`unittest`。

**说明:** 仓库没有 git 提交历史，按用户要求不执行 `git commit`；每个 Task 以验证步骤结束。

---

### Task 1: 新增生成配置项

**Files:**
- Modify: `lrc-studio/lrcstudio/engine/ai.py`（`default_config()`，约 86–114 行）
- Modify: `lrc-studio/ai_config.json`（顶层键）

- [ ] **Step 1: default_config 增加字段**

在 `default_config()` 返回字典的 `"timeout": DEFAULT_TIMEOUT,` 之后插入：

```python
        "orchestrator": True,
        "genConcurrency": 2,
        "genChunkSentences": 48,
        "genChunkChars": 6000,
```

- [ ] **Step 2: 配置文件写入同样字段**

在 `lrc-studio/ai_config.json` 的 `"timeout": 180,` 之后插入：

```json
  "orchestrator": true,
  "genConcurrency": 2,
  "genChunkSentences": 48,
  "genChunkChars": 6000,
```

- [ ] **Step 3: 验证读取**

Run: `cd c:/Users/<user>/workspaces/langua && python -c "import sys;sys.path.insert(0,'lrc-studio');from lrcstudio.engine.ai import load_config;c=load_config();print(c['orchestrator'],c['genConcurrency'],c['genChunkSentences'],c['genChunkChars'])"`

Expected: `True 2 48 6000`

---

### Task 2: 句内 span 定位器与测试

**Files:**
- Create: `lrc-studio/lrcstudio/engine/span.py`
- Create: `lrc-studio/tests/test_span.py`

- [ ] **Step 1: 写失败测试**

```python
# lrc-studio/tests/test_span.py
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine.span import locate_span


class SpanTest(unittest.TestCase):
    def test_phrase_match(self):
        en = "And I had to create a protective layer for myself."
        got = locate_span(en, "protective layer")
        self.assertIsNotNone(got)
        self.assertEqual(en[got[0]:got[1]], "protective layer")
        self.assertEqual((got[2], got[3]), (6, 8))

    def test_case_and_punctuation(self):
        en = "He said, “Get started!” and left."
        got = locate_span(en, "get started")
        self.assertIsNotNone(got)
        self.assertEqual((got[2], got[3]), (3, 5))

    def test_missing_returns_none(self):
        self.assertIsNone(locate_span("Hello world.", "not here"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd c:/Users/<user>/workspaces/langua && python -m unittest lrc-studio.tests.test_span -v`

Expected: FAIL，`ModuleNotFoundError: No module named 'lrcstudio.engine.span'`。

- [ ] **Step 3: 实现 span.py**

```python
"""把教材条目里的词/短语/语法例句，确定性地定位到字幕句的字符与词元区间。"""
from __future__ import annotations

import re

_TOKEN = re.compile(r"[A-Za-z][A-Za-z'\-]*")
_ALLOWED = re.compile(r"[A-Za-z0-9'\-\s]")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("’", "'")).strip().lower()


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
    target = [t for t in re.findall(r"[a-z0-9']+", needle) if t]
    if not target or len(target) > len(words):
        return None
    for i in range(0, len(words) - len(target) + 1):
        if words[i:i + len(target)] != target:
            continue
        start = cleaned[i][1]
        end = cleaned[i + len(target) - 1][2]
        # 校验原文区间确实包含目标（去掉标点后一致）
        chunk = _norm(_ALLOWED.sub(" ", source[start:end]))
        if " ".join(target) not in chunk and needle not in chunk:
            continue
        return start, end, i, i + len(target)
    return None
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd c:/Users/<user>/workspaces/langua && python -m unittest lrc-studio.tests.test_span -v`

Expected: 3 个测试 PASS。

---

### Task 3: 编排器实现

**Files:**
- Create: `lrc-studio/lrcstudio/engine/orchestrator.py`

- [ ] **Step 1: 实现规划、并行、复核**

```python
"""教材生成编排：规划 → 并行分块 → 汇总复核。返回与 enrich.enrich 相同的结果结构。"""
from __future__ import annotations

import concurrent.futures
import copy
import json
import re
import time

from . import ai
from .span import locate_span
from .enrich import SYSTEM, _prompt, _json_object, empty_content

_PLAN_SYSTEM = """你是课程教材生成的总编。只输出 JSON 对象，不要解释。
字段：{"genre":"narration|dialogue|lecture","chunkSentences":number,"glossary":[{"en":"原文词或短语","zh":"统一译法"}]}
glossary 不超过 30 条，优先本课反复出现、容易译错的术语。"""

_REVIEW_SYSTEM = """你是教材终审。只输出 JSON 对象，不要解释。
字段：{"summary":"中文课程摘要（120 字内）","goals":["中文学习目标"],"tips":["中文练习建议"]}
不得编造课程内容；信息不足时给通用的精听建议。"""


def _plan(cfg: dict, rows: list) -> dict:
    default = {"genre": "dialogue", "chunkSentences": int(cfg.get("genChunkSentences") or 48),
               "glossary": []}
    sample = rows[:100]
    if not sample:
        return default
    user = "课程标题：" + str(getattr(rows[0], "title", "") or "") + "\n前几句：\n" + \
        "\n".join(f"[{i}] {s.en}" for i, s in enumerate(sample[:12]))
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
    default["chunkSentences"] = max(12, min(96, n))
    default["genre"] = str(data.get("genre") or default["genre"])
    glossary = data.get("glossary") or []
    default["glossary"] = [g for g in glossary if isinstance(g, dict) and g.get("en") and g.get("zh")][:30]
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


def _worker(cfg: dict, chunk: list, number: int, total: int, parts: set, glossary: list) -> dict:
    lines = "\n".join(f"[{i}] {(s.en or '').strip()} || {(s.zh or '').strip()}" for i, s in chunk)
    extra = ""
    if glossary:
        extra = "\n统一术语表（优先采用）：\n" + "\n".join(
            f"- {g['en']} = {g['zh']}" for g in glossary)
    user = (f"第 {number}/{total} 段。请只产出这些块：{', '.join(sorted(parts))}。\n"
            f"体裁：{cfg.get('_genre') or 'dialogue'}{extra}\n句子（全局句号从 0 开始）：\n{lines}")
    return _json_object(ai.chat(cfg, SYSTEM, user, timeout=cfg.get("timeout")))


def _review(cfg: dict, rows: list, words: list, phrases: list, grammar: list) -> dict:
    sample = "；".join((s.en or "") for s in rows[:6])
    items = [w.get("word") for w in words[:20]] + [p.get("phrase") for p in phrases[:20]] + \
        [g.get("title") for g in grammar[:10]]
    user = "课程前几句：" + sample + "\n已生成条目：" + "、".join(str(x) for x in items)
    try:
        data = _json_object(ai.chat(cfg, _REVIEW_SYSTEM, user, timeout=90))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def run(cfg: dict, rows: list, *, parts: set | None = None, title: str = "", unit_id: str = "",
        on_progress=None, cancel=None, max_failures: int = 3) -> dict:
    parts = parts or {"zh", "words", "phrases", "grammar", "questions", "quiz", "summary"}
    started = time.time()
    on_progress and on_progress(2, "规划中")
    plan = _plan(cfg, rows)
    size = plan["chunkSentences"]
    chars = int(cfg.get("genChunkChars") or 6000)
    chunks = _chunks(rows, size, chars)
    on_progress and on_progress(5, f"{len(chunks)} 段 · {plan['genre']}")

    worker_cfg = dict(cfg)
    worker_cfg["_genre"] = plan["genre"]
    concurrency = max(1, min(4, int(cfg.get("genConcurrency") or 2)))
    results: list[dict | None] = [None] * len(chunks)
    failed_streak, warnings, succeeded = 0, [], 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {}
        for n, chunk in enumerate(chunks, 1):
            if cancel is not None and cancel.is_set():
                break
            futures[pool.submit(_worker, worker_cfg, chunk, n, len(chunks), parts,
                                plan["glossary"])] = n - 1
        for future in concurrent.futures.as_completed(futures):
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
            on_progress and on_progress(5 + 85 * (succeeded + len(warnings)) / max(1, len(chunks)),
                                        f"生成 {idx + 1}/{len(chunks)}")

    words, phrases, grammar, questions, quiz = [], [], [], [], []
    by_seg = {}
    for n, chunk in enumerate(chunks):
        data = results[n] or {}
        lo, hi = chunk[0][0], chunk[-1][0]
        for item in data.get("words") or []:
            seg = item.get("seg")
            if isinstance(seg, int) and lo <= seg <= hi and item.get("word") and item.get("meanings"):
                words.append({"word": item["word"], "phonetic": item.get("phonetic", ""),
                              "meanings": item["meanings"], "seg": seg, "note": item.get("note", "")})
        for item in data.get("phrases") or []:
            seg = item.get("seg")
            phrase = str(item.get("phrase") or "")
            if isinstance(seg, int) and lo <= seg <= hi and phrase and locate_span(
                    (rows[seg].en if seg < len(rows) else ""), phrase):
                phrases.append({"phrase": phrase, "usage": str(item.get("usage") or ""), "seg": seg})
        for item in data.get("grammar") or []:
            seg = item.get("seg")
            if isinstance(seg, int) and lo <= seg <= hi and item.get("title"):
                grammar.append({"title": item["title"],
                                "structure": str(item.get("structure") or ""),
                                "definition": str(item.get("definition") or ""),
                                "examples": [str(x) for x in (item.get("examples") or []) if str(x).strip()],
                                "seg": seg})
        for key, out in (("questions", questions), ("quiz", quiz)):
            for item in data.get(key) or []:
                seg = item.get("seg")
                if isinstance(seg, int) and lo <= seg <= hi and item.get("q"):
                    out.append({k: v for k, v in item.items() if k in (
                        "kind", "q", "a", "options", "answer", "explain", "note", "seg")})

    def dedupe(items, keyfn, cap):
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

    words = dedupe(words, lambda x: x["word"].lower(), 200)
    phrases = dedupe(phrases, lambda x: x["phrase"].lower(), 80)
    grammar = dedupe(grammar, lambda x: (x["title"], x["structure"]), 40)
    questions = dedupe(questions, lambda x: x["q"].strip().lower(), 40)
    quiz = dedupe(quiz, lambda x: x["q"].strip().lower(), 30)

    on_progress and on_progress(93, "复核中")
    review = _review(cfg, rows, words, phrases, grammar)
    summary = str(review.get("summary") or "").strip()[:200]
    if not summary:
        summary = "；".join((rows[i].zh or rows[i].en or "") for i in range(min(3, len(rows))))[:160]

    content = empty_content(unit_id or "u001", title or "")
    content["translation"] = summary
    content["lead"]["summary"] = summary
    content["lead"]["goals"] = [str(x) for x in (review.get("goals") or []) if str(x).strip()][:8]
    content["lead"]["tips"] = [str(x) for x in (review.get("tips") or []) if str(x).strip()][:8]
    content["text"] = [{"title": "", "lines": [
        {"en": s.en, "zh": s.zh} for s in rows[i:i + 12]]} for i in range(0, len(rows), 12)]
    content["words"], content["phrases"], content["grammar"] = words, phrases, grammar
    content["questions"], content["quiz"] = questions, quiz
    from .span import attach_spans
    attach_spans(content, rows)
    content["_meta"] = {"backend": "ai-orchestrator", "genre": plan["genre"],
                        "ai": {"model": ai.resolve_model(cfg), "parts": sorted(parts)},
                        "sentenceCount": len(rows), "elapsedSec": round(time.time() - started, 1)}

    on_progress and on_progress(100, "完成")
    return {"content": content, "sentences": [s.to_dict() for s in rows],
            "warnings": warnings[:80], "model": ai.resolve_model(cfg),
            "chunks": len(chunks), "succeeded": succeeded,
            "counts": {"words": len(words), "phrases": len(phrases), "grammar": len(grammar),
                       "questions": len(questions), "quiz": len(quiz)}}
```

- [ ] **Step 2: 语法检查**

Run: `cd c:/Users/<user>/workspaces/langua && python -m py_compile lrc-studio/lrcstudio/engine/orchestrator.py`

Expected: 无输出，退出码 0。

---

### Task 4: span 写入与 enrich 接入

**Files:**
- Modify: `lrc-studio/lrcstudio/engine/span.py`（追加 `attach_spans`）
- Modify: `lrc-studio/lrcstudio/engine/enrich.py`（`enrich()` 开头委托）

- [ ] **Step 1: attach_spans**

追加到 `span.py`：

```python
def attach_spans(content: dict, rows: list) -> int:
    """给 words/phrases/grammar 写入 char/token 区间；返回成功写入条数。返回 None 的条目保留但不带 span。"""
    count = 0
    for key, text_key in (("words", "word"), ("phrases", "phrase"), ("grammar", "examples")):
        for item in content.get(key) or []:
            seg = item.get("seg")
            if not isinstance(seg, int) or seg < 0 or seg >= len(rows):
                continue
            if key == "grammar":
                examples = item.get("examples") or []
                text = str(examples[0]) if examples else str(item.get("structure") or "")
            else:
                text = str(item.get(text_key) or "")
            found = locate_span(rows[seg].en, text)
            if not found:
                continue
            item["start"], item["end"], item["tokenStart"], item["tokenEnd"] = found
            count += 1
    return count
```

- [ ] **Step 2: enrich 委托**

在 `enrich.py` 的 `enrich()` 函数体内、任何处理之前插入：

```python
    if cfg.get("orchestrator"):
        from . import orchestrator
        return orchestrator.run(cfg, rows, parts=parts, title=title, unit_id=unit_id,
                                on_progress=on_progress, cancel=cancel, max_failures=max_failures)
```

- [ ] **Step 3: 兼容路径也写 span**

在 `enrich.py` 的 `content["quiz"] = quiz`（约 337 行）之后插入：

```python
    from .span import attach_spans
    attach_spans(content, rows)
```

- [ ] **Step 4: 验证**

Run: `cd c:/Users/<user>/workspaces/langua && python -m py_compile lrc-studio/lrcstudio/engine/span.py lrc-studio/lrcstudio/engine/enrich.py && python -m unittest lrc-studio.tests.test_span -v`

Expected: 无编译错误，3 个测试 PASS。

---

### Task 5: breaking-bad-se01 生成实验与验收

**Files:**
- 无永久改动；使用临时脚本 `c:/Users/<user>/workspaces/langua/_verify_enrich.py`，验证后删除。

- [ ] **Step 1: 本地估算调用量**

Run: `cd c:/Users/<user>/workspaces/langua && python -c "from backend.hub import ai_ops; from backend.hub.config import Config; c=Config(data='c:/Users/<user>/workspaces/langua/data',legacy_roots=[]); print('calls=', ai_ops.estimate_calls(c,'series-ae07dbfe',op='enrich',fix=False))"`

Expected: 输出一个正整数；新编排下应接近 1194/48 + 2 ≈ 27（旧实现约 50）。

- [ ] **Step 2: 小样本 dry-run**

写入临时脚本并执行：

```python
import copy
import sys

sys.path.insert(0, 'lrc-studio')
from backend.hub import store
from backend.hub.config import Config
from lrcstudio.engine import ai, enrich

cfg = Config(data='c:/Users/<user>/workspaces/langua/data', legacy_roots=[])
_, _, _, rows, _ = store.get_subtitle(cfg, 'series-ae07dbfe', 'u001', 'main')
c = ai.load_config()
c['orchestrator'] = True
r = enrich.enrich([copy.copy(s) for s in rows[:48]], c,
                  parts={'words', 'phrases', 'grammar', 'summary'},
                  title='breaking-bad-se01', unit_id='u001')
content = r['content']
print('chunks', r['chunks'], 'counts', r['counts'], 'warnings', r['warnings'][:5])
for key in ('words', 'phrases', 'grammar'):
    hit = sum(1 for it in content[key] if 'tokenStart' in it)
    print(key, 'span_hits', hit, '/', len(content[key]))
```

Run: `cd c:/Users/<user>/workspaces/langua && python _verify_enrich.py`

Expected: `chunks` 约 1；每类 span_hits 接近总数；无连续失败异常。

- [ ] **Step 3: 全课生成（写回）**

把 `_verify_enrich.py` 内容完整替换为：

```python
import sys

sys.path.insert(0, 'lrc-studio')
from backend.hub import ai_ops
from backend.hub.config import Config

cfg = Config(data='c:/Users/<user>/workspaces/langua/data', legacy_roots=[])
result = ai_ops.enrich_unit(
    cfg, 'series-ae07dbfe', 'u001', pid='main',
    fix_mode='none', apply=True,
    parts=['zh', 'summary', 'words', 'phrases', 'grammar', 'questions', 'quiz'],
    on_progress=lambda p, n: print(f'{p:.1f}% {n}', flush=True))
print('counts=', result['counts'], 'model=', result['model'])
print('warnings=', result['warnings'][:10])
```

Run: `cd c:/Users/<user>/workspaces/langua && python _verify_enrich.py`

Expected: 返回 `counts` 非零、`apply=True` 后 `data/courses/series-ae07dbfe/content/u001.json` 中 `words/phrases/grammar` 非空且带 `start/end/tokenStart/tokenEnd`。

- [ ] **Step 4: 抽查 span 正确性**

Run: `cd c:/Users/<user>/workspaces/langua && python -c "import json;d=json.load(open('data/courses/series-ae07dbfe/content/u001.json',encoding='utf-8'));print({k:len(d[k]) for k in ('words','phrases','grammar')});print('with_span',{k:sum(1 for x in d[k] if 'tokenStart' in x) for k in ('words','phrases','grammar')})"`

Expected: 三个类别数量与 `with_span` 数量接近；若为 0 说明 span 写入失败，需回到 Task 4 修复。

- [ ] **Step 5: 清理临时文件并回归**

Run: `cd c:/Users/<user>/workspaces/langua && Remove-Item _verify_enrich.py -ErrorAction SilentlyContinue; python -m py_compile lrc-studio/lrcstudio/engine/ai.py backend/hub/api_v1.py; node --check backend/hub/admin/app.js`

Expected: 无错误输出。
