# 学习页底栏与词条浮层 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把学习页底栏改成源站式「图标 + 说明」并补上屏词按钮，同时让 hover 单词优先显示词条、后端语法 span 不再把功能词挂成语法点。

**Architecture:** 纯前端结构调整（HTML/CSS + 两个小函数）加后端注解生成规则修正；不改 content schema、不改 Hub API、不改现有按钮的 id 与事件绑定。后端提供对已有 content 重刷 span 的显式命令，但默认不执行。

**Tech Stack:** 原生 JavaScript（ES5 风格）、CSS、Python 3.12、`unittest`。

> 本仓库按协作约定不自动提交 git，计划中的“提交”步骤省略。

---

### Task 1: 后端语法 span 排除功能词

**Files:**
- Modify: `lrc-studio/lrcstudio/engine/span.py:9-62`
- Test: `lrc-studio/tests/test_span.py:34-46`

- [ ] **Step 1: 写失败测试**

在 `lrc-studio/tests/test_span.py` 的 `SpanTest` 类中，`test_missing_returns_none` 之后、`test_attach_spans_grammar_fallback` 之前加入：

```python
    def test_grammar_span_skips_function_words(self):
        content = {"grammar": [{
            "title": "go home",
            "examples": ["But we can go."],
            "seg": 0,
        }]}
        rows = [Row("But we can go home.")]
        self.assertEqual(attach_spans(content, rows), 1)
        self.assertEqual(content["grammar"][0]["tokenStart"], 3)
        self.assertEqual(content["grammar"][0]["tokenEnd"], 4)
```

- [ ] **Step 2: 运行并确认失败**

```powershell
cd c:/Users/<user>/workspaces/langua/lrc-studio
python -m unittest tests.test_span.SpanTest.test_grammar_span_skips_function_words -v
```
Expected: `FAIL`，`tokenStart` 实际为 `0`（`But` 被挂进语法 span）。

- [ ] **Step 3: 实现过滤**

在 `lrc-studio/lrcstudio/engine/span.py` 的 `_norm()` 之后加入：

```python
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
    return " ".join(w for w in words if _norm(w) not in _FUNCTION_WORDS)
```

把 `attach_spans()` 中 `if key == "grammar":` 分支替换为：

```python
            if key == "grammar":
                candidates = [_content_text(x) for x in (item.get("examples") or [])]
                candidates += [_content_text(item.get("structure") or ""),
                               _content_text(item.get("title") or "")]
                candidates = [x for x in candidates if x]
```

其余代码不变。

- [ ] **Step 4: 运行测试确认通过**

```powershell
cd c:/Users/<user>/workspaces/langua/lrc-studio
python -m unittest tests.test_span -v
```
Expected: 全部 `ok`，包括原有 `test_attach_spans_grammar_fallback`（`swings` / `open` 不在停用词表中，仍命中 token 2）。

- [ ] **Step 5: 提供重刷已有 content 的显式入口**

在 `lrc-studio/lrcstudio/engine/span.py` 末尾加入：

```python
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
```

该命令只在显式调用时执行；实施结束后先 dry-run 输出变更条目数，再询问用户是否对现有数据实际落盘。

---

### Task 2: hover 词条优先

**Files:**
- Modify: `lingua-web/js/modes.js:484-498`

- [ ] **Step 1: 替换 `explainAt()`**

`app.js:1627` 的调用点不变，仍是 `var list = window.LModes.explainAt(si, wi, w.textContent);`。把 `modes.js` 中 `explainAt` 整个函数替换为：

```javascript
  /* hover 优先词条：命中词表就只看词条，未命中才回退到本句的注解 */
  function explainAt(seg, wi, token) {
    var key = normWord(token);
    if (key) {
      var forms = C.wordForms ? C.wordForms(key) : [key];
      for (var i = 0; i < forms.length; i++) {
        var hit = WMAP[forms[i]];
        if (!hit) continue;
        var segNo = Number(hit.item.seg != null ? hit.item.seg : hit.item.segment);
        return [{ kind: 'words', item: hit.item, ref: hit.ref, elsewhere: segNo !== seg }];
      }
    }
    return lookupAnnotations(seg, wi);
  }
```

- [ ] **Step 2: 浏览器手动验证**

打开学习页，悬浮 `but`：若词表有 `but` 则只出现词条卡；若词表没有，则出现语法回退卡或不出卡。悬浮一个已知重点词，必须只出现词条卡。控制台无报错。

---

### Task 3: 底栏 HTML 重排

**Files:**
- Modify: `lingua-web/index.html:135-172`

- [ ] **Step 1: 替换 footer**

把 `<footer class="player-controls"> ... </footer>` 整段替换为：

```html
    <footer class="player-controls">
      <div class="progress-wrap"><input id="seek" type="range" min="0" max="1000" value="0" aria-label="进度"></div>
      <div class="progress-meta"><span id="time-cur" class="tm">00:00</span><span id="time-dur" class="tm">00:00</span></div>
      <div class="controls-row">
        <div class="ctrl-group ctrl-left">
          <button id="btn-submode" class="chip" data-cap="字幕" title="字幕模式：双语 / 原文 / 译文">双</button>
          <button id="btn-pause-each" class="chip" data-cap="句停" title="每句播完自动暂停">停</button>
          <button id="btn-loop" class="chip" data-cap="循环" title="循环模式">不循环</button>
          <button id="btn-rate" class="chip" data-cap="倍速" title="倍速">1×</button>
        </div>
        <div class="ctrl-group ctrl-center">
          <button id="btn-prev" class="pbtn" data-cap="上句" title="上一句（←）">⏮</button>
          <button id="btn-play" class="pbtn main" data-cap="播放" title="播放/暂停（空格）">▶</button>
          <button id="btn-next" class="pbtn" data-cap="下句" title="下一句（→）">⏭</button>
        </div>
        <div class="ctrl-group ctrl-right">
          <button id="btn-vocab-toggle" class="chip" data-cap="屏词" title="屏内词汇开关">词</button>
          <button id="btn-font-dec" class="chip" data-cap="字号−" title="字幕缩小">A−</button>
          <button id="btn-font-inc" class="chip" data-cap="字号+" title="字幕放大">A+</button>
          <button id="btn-more" class="chip" data-cap="更多" title="更多练习工具">…</button>
        </div>
      </div>
      <div id="more-tools" hidden>
        <div class="mb-group" id="mode-btns" role="tablist" aria-label="练习模式"></div>
        <button id="btn-fav-seg" class="chip">☆ 收藏本句</button>
        <button id="btn-add-seg" class="chip">+ 播单</button>
        <button id="btn-cloze" class="chip" title="挖空比例">挖空 2</button>
        <button id="btn-loop-count" class="chip" title="当前句循环次数">1×</button>
        <button id="btn-subpos" class="chip" title="字幕位置">字幕：画面内</button>
        <button data-tab="dictation" class="chip" data-cap="听写" title="听写练习">写</button>
        <button data-tab="shadow" class="chip" data-cap="跟读" title="跟读练习">读</button>
        <button data-drawer="notes" class="chip" data-cap="笔记" title="本课笔记">记</button>
        <button id="btn-pip" class="chip" data-cap="画中画" title="画中画">窗</button>
        <span id="ab-tools" style="display:none">
          <button id="btn-ab-a" class="chip">设 A</button>
          <button id="btn-ab-b" class="chip">设 B</button>
          <span id="ab-info" class="ab-info"></span>
        </span>
      </div>
      <span id="nav-hint" class="nav-hint">← → 切句 · 锁屏媒体键同效</span>
    </footer>
```

所有 `id`、`data-tab`、`data-drawer` 保持原值；`ab-tools` 必须保留，因为 `updateControls()` 会写它的 `style.display`。

---

### Task 4: 底栏 CSS 覆盖与「更多」抽屉

**Files:**
- Modify: `lingua-web/css/study.css:394-436`

- [ ] **Step 1: 给 dock 加定位**

把 `#view-study .player-controls {` 规则改为：

```css
#view-study .player-controls {
  position:relative;
  flex:0 0 98px; width:100%; max-width:none; margin:0 0 8px;
  border:1px solid var(--line); border-radius:24px; background:var(--panel);
  box-shadow:0 10px 32px rgba(60,40,20,.12); padding:9px 18px 5px;
}
```

- [ ] **Step 2: 覆盖 app.css 的学习页隐藏规则并加抽屉样式**

在 `#view-study .nav-hint { display:none; }` 之后插入：

```css
/* 学习页底栏需要的按钮：覆盖 app.css:101 的 !important 隐藏 */
#view-study #btn-vocab-toggle,
#view-study #btn-font-dec,
#view-study #btn-font-inc,
#view-study #btn-loop-count,
#view-study #more-tools #btn-fav-seg,
#view-study #more-tools #btn-add-seg,
#view-study #more-tools #btn-cloze,
#view-study #more-tools #btn-subpos {
  display:inline-flex !important;
}

#view-study #more-tools {
  position:absolute; right:12px; bottom:calc(100% + 6px);
  display:flex; gap:8px; flex-wrap:wrap; max-width:460px;
  padding:10px; background:var(--panel); border:1px solid var(--line);
  border-radius:14px; box-shadow:0 8px 24px rgba(0,0,0,.28); z-index:20;
}
#view-study #more-tools[hidden] { display:none !important; }
#view-study #more-tools .chip {
  width:auto; min-width:38px; padding:0 10px; border-radius:19px;
  height:34px; margin-bottom:0; font-size:13px;
}
#view-study #more-tools .chip::after { display:none; }
```

- [ ] **Step 3: 浏览器核对**

底栏显示 4 个左组按钮、中央播放键、右侧「词 / A− / A+ / …」；图标为圆形、说明在下方；窄屏不换行挤压。

---

### Task 5: 「更多」按钮绑定

**Files:**
- Modify: `lingua-web/js/app.js:1524-1528`

- [ ] **Step 1: 增加点击处理**

在 `$('#btn-vocab-toggle').onclick = function () { ... };` 之后插入：

```javascript
    var moreBtn = $('#btn-more');
    if (moreBtn) moreBtn.onclick = function () {
      var box = $('#more-tools');
      if (!box) return;
      box.hidden = !box.hidden;
      this.classList.toggle('on', !box.hidden);
    };
```

- [ ] **Step 2: 验证全部保留功能**

逐个点：字幕、句停、循环、倍速、上句/播放/下句、屏词、字号±、更多抽屉里的模式/收藏/播单/挖空/听写/跟读/笔记/画中画。确认 `updateControls()` 无 JS 报错，屏词按钮能切换屏内词汇栏。

---

### Task 6: 端到端验证与重刷决策

**Files:**
- No code changes.

- [ ] **Step 1: 跑后端测试**

```powershell
cd c:/Users/<user>/workspaces/langua/lrc-studio
python -m unittest discover -s tests -v
```
Expected: `test_span` 全通过；`test_enrich.EnrichTest.test_bad_json_is_reported_not_raised` 是既有失败，与本改动无关。

- [ ] **Step 2: 浏览器截图核对**

打开 `http://langsync.local:31366/`，进入学习页，对照 `docs/mockups/player-bar-options-v2.html` 的源站参考，确认底栏一致；hover `but` 与重点词确认浮层优先级。

- [ ] **Step 3: 重刷已有 content 的决策**

用 `reattach_content_file(path, rows, dry_run=True)` 对目标 content 文件跑一次，报告 `changed` 与 `spans`。询问用户是否实际落盘；未明确同意前不执行 `dry_run=False`。
