# VEL 富词条与学习页组件统一实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 用户已明确要求直接执行且不再提问；本计划不创建 Git 提交。

**Goal:** 让第三课 `series-ae07dbfe/u003` 真正生成并展示源站密度的富词条，同时统一屏词、悬浮讲解、点击详情、左侧列表与右侧字幕。

**Architecture:** 扩展现有 content 词条模型，生成器与编排器共用确定性清洗；前端新增共享富词条视图模型和渲染器，所有入口复用；内容哈希进入单元 revision，保证新内容刷新客户端缓存。

**Tech Stack:** Python 3、unittest、Vanilla JavaScript、Node `node:test`、CSS custom properties、Playwright。

---

### Task 1: 扩展富词条生成模型

**Files:**
- Modify: `lrc-studio/lrcstudio/engine/enrich.py:16-41,172-210`
- Modify: `lrc-studio/lrcstudio/engine/orchestrator.py:205-227`
- Test: `lrc-studio/tests/test_enrich.py:26-71`
- Test: `lrc-studio/tests/test_orchestrator.py`

- [ ] **Step 1: 写失败测试**

在 `test_enrich.py` 的 mock 回复中，把 `latency` 改为：

```python
{"word": "latency", "phonetic": "/ˈleɪtənsi/",
 "pronunciations": [{"accent": "us", "ipa": "/ˈleɪtənsi/"},
                    {"accent": "uk", "ipa": "/ˈleɪtənsi/"}],
 "meanings": [{"pos": "n.", "definition_en": "the delay before a transfer of data begins",
               "meaning": "延迟",
               "examples": [{"en": "The latency is high.", "zh": "延迟很高。"}]}],
 "seg": 0, "note": "network latency"}
```

增加断言：

```python
word = content["words"][0]
self.assertEqual(word["pronunciations"], [
    {"accent": "us", "ipa": "/ˈleɪtənsi/"},
    {"accent": "uk", "ipa": "/ˈleɪtənsi/"},
])
self.assertEqual(word["meanings"][0]["definition_en"],
                 "the delay before a transfer of data begins")
self.assertEqual(word["meanings"][0]["examples"],
                 [{"en": "The latency is high.", "zh": "延迟很高。"}])
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest lrc-studio.tests.test_enrich -v`

Expected: 新断言失败，因为 `_clean_words()` 当前丢弃 `pronunciations / definition_en / examples`。

- [ ] **Step 3: 扩展提示词**

将 `enrich.py` 的 `SYSTEM` 中 words 示例替换为：

```python
"words": [{"word": "原文中的词", "phonetic": "/音标/",
           "pronunciations": [{"accent": "us|uk", "ipa": "/音标/"}],
           "meanings": [{"pos": "n.", "definition_en": "英文词典式释义",
                         "meaning": "中文释义",
                         "examples": [{"en": "英文例句", "zh": "中文翻译"}]}],
           "seg": 全局句号, "note": "可选，搭配/辨析"}]
```

在硬性要求中增加：

```text
- 每个义项尽量给出 definition_en；没有把握可省略，不要编造音标或词性。
- examples 必须是 {en, zh} 对象；例句要自然、简短，中文准确。
- pronunciations 只输出 us 或 uk；不输出音频地址、HTML、Markdown。
```

- [ ] **Step 4: 扩展确定性清洗**

在 `_clean_words()` 中新增内部函数：

```python
def _clean_pronunciations(value):
    out, seen = [], set()
    for p in value or []:
        if not isinstance(p, dict):
            continue
        accent = str(p.get("accent") or "").lower()
        ipa = str(p.get("ipa") or "").strip()
        if accent in {"us", "uk"} and ipa and accent not in seen:
            out.append({"accent": accent, "ipa": ipa})
            seen.add(accent)
    return out


def _clean_examples(value):
    out = []
    for e in value or []:
        if isinstance(e, str) and e.strip():
            out.append({"en": e.strip(), "zh": ""})
        elif isinstance(e, dict):
            en = str(e.get("en") or e.get("source") or "").strip()
            zh = str(e.get("zh") or e.get("target") or "").strip()
            if en:
                out.append({"en": en, "zh": zh})
    return out[:3]
```

将 meanings 清洗改为：

```python
meanings.append({
    "pos": str(m.get("pos") or ""),
    "definition_en": str(m.get("definition_en") or ""),
    "meaning": str(m.get("meaning") or ""),
    "examples": _clean_examples(m.get("examples")),
})
```

输出词条改为：

```python
out.append({
    "word": word,
    "phonetic": str(it.get("phonetic") or ""),
    "pronunciations": _clean_pronunciations(it.get("pronunciations")),
    "meanings": meanings,
    "seg": seg,
    "note": str(it.get("note") or ""),
})
```

- [ ] **Step 5: 让并行编排器复用同一清洗**

在 `orchestrator.py` 顶部从 `.enrich` 引入 `_clean_words`。将 205-212 行的 words 汇总替换为：

```python
cleaned = _clean_words(data.get("words") or [], _word_tokens(" ".join(
    rows[i].en for i in range(lo, hi + 1))), lo, hi, warnings,
    cap=caps["words"])
words.extend(cleaned)
```

需要从 `.enrich` 引入 `_word_tokens`。这保证串行和并行路径字段一致。

- [ ] **Step 6: 增加编排器字段保留测试**

在 `test_orchestrator.py` 增加一个直接测试：构造带富字段的 word，调用 `_clean_words()`，断言字段保留；非法 accent、HTML 例句、越界 seg 被丢弃或转义。

- [ ] **Step 7: 运行生成器测试**

Run: `python -m unittest lrc-studio.tests.test_enrich lrc-studio.tests.test_orchestrator -v`

Expected: 全部通过。

### Task 2: 内容哈希进入课程版本

**Files:**
- Modify: `backend/hub/store.py:118-160,470-485,530-545`
- Test: `backend/tests/test_store.py:280-310`

- [ ] **Step 1: 写失败测试**

在 `test_store.py` 增加：

```python
def test_unit_rev_changes_when_content_changes(self):
    unit = {"id": "u001", "index": 1, "title": "Lesson", "contentRef": "content/u001.json"}
    before = {"words": [{"word": "alpha", "meanings": [{"meaning": "甲"}]}]}
    after = {"words": [{"word": "alpha", "meanings": [
        {"meaning": "甲", "definition_en": "first"}]}]}
    self.assertNotEqual(store.unit_rev(unit, before), store.unit_rev(unit, after))
    self.assertEqual(store.unit_rev(unit, before), store.unit_rev(unit, before))
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m unittest backend.tests.test_store.StoreTest.test_unit_rev_changes_when_content_changes -v`

Expected: TypeError 或 revision 相同导致失败。

- [ ] **Step 3: 修改 revision 计算**

将 `unit_rev` 签名改为 `def unit_rev(unit: dict, content: dict | None = None) -> str:`，在函数末尾加入：

```python
if content is not None:
    h.update(b"content=")
    h.update(json.dumps(content, sort_keys=True, ensure_ascii=False,
                        separators=(",", ":")).encode("utf-8"))
```

`unit_summary(cfg, sid, unit)` 在调用前读取 `load_content(cfg, sid, unit)`，传入 `unit_rev(unit, content)`。保存 content 的路径在写盘后重新计算单元 revision，并调用 `refresh_series` 或等价逻辑同步 series unit rev。

- [ ] **Step 4: 运行后端测试**

Run: `python -m unittest backend.tests.test_store -v`

Expected: 全部通过。

### Task 3: 新增共享富词条视图模型

**Files:**
- Create: `lingua-web/js/vocab-ui.js`
- Modify: `lingua-web/index.html:238-247`
- Modify: `lingua-web/sw.js:4-12`
- Test: `lingua-web/tests/vocab-ui.test.js`

- [ ] **Step 1: 写失败测试**

新增 Node 测试，覆盖：

```js
const { normalizeEntry, renderCompact, renderFull, counts } = loadVocabUI();
const entry = normalizeEntry({ kind: 'words', item: {
  word: 'crazy', phonetic: '/ˈkreɪzi/',
  pronunciations: [{ accent: 'us', ipa: '/ˈkreɪzi/' }, { accent: 'uk', ipa: '/ˈkreɪzi/' }],
  meanings: [{ pos: 'adj.', definition_en: 'extremely unusual', meaning: '疯狂的',
    examples: [{ en: 'That is crazy.', zh: '太疯狂了。' }] }],
}, segment: { en: 'That is crazy.', zh: '太疯狂了。' } });
assert.equal(entry.title, 'crazy');
assert.equal(entry.category, '词汇');
assert.match(renderCompact(entry), /crazy/);
assert.match(renderFull(entry), /en-US/);
assert.match(renderFull(entry), /extremely unusual/);
assert.match(renderFull(entry), /That is crazy/);
assert.deepEqual(counts({ words: [{}], phrases: [{}], grammar: [{}] }),
  { all: 3, words: 1, phrases: 1, other: 1 });
```

增加 XSS 测试：meaning 为 `<img src=x onerror=alert(1)>`，渲染结果不得包含 `<img`。

- [ ] **Step 2: 运行确认失败**

Run: `node --test lingua-web/tests/vocab-ui.test.js`

Expected: 模块不存在导致失败。

- [ ] **Step 3: 实现 `vocab-ui.js`**

模块只负责纯数据转换和 HTML 字符串，不直接操作 DOM：

```js
(function (global) {
  'use strict';
  function esc(v) { return String(v == null ? '' : v).replace(/[&<>"']/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function examplesOf(value) { /* 支持 string / {en,zh} / {source,target} */ }
  function normalizeEntry(input, segment) {
    var kind = input.kind || 'words';
    var item = input.item || {};
    var title = item.word || item.phrase || item.title || '';
    var meanings = kind === 'words' ? (item.meanings || []).map(m => ({
      pos: m.pos || '', definitionEn: m.definition_en || '', meaning: m.meaning || '',
      examples: examplesOf(m.examples)
    })) : [];
    return {
      kind, item, title, category: kind === 'words' ? '词汇' : kind === 'phrases' ? '表达' : '其他',
      phonetic: item.phonetic || '',
      pronunciations: (item.pronunciations || []).filter(p => p.accent === 'us' || p.accent === 'uk'),
      meanings, note: item.note || item.usage || item.definition || '',
      structure: item.structure || '',
      examples: examplesOf(item.examples),
      context: segment ? { en: segment.en || '', zh: segment.zh || '' } : null
    };
  }
  function pronHtml(entry) { /* US/UK 按钮，data-speak 与 data-accent */ }
  function meaningHtml(entry) { /* definition_en + meaning + examples */ }
  function actionsHtml(entry) { /* 朗读、加入生词本、复制 */ }
  function renderCompact(entry) { return '<span class="vw-w">' + esc(entry.title) + '</span>'; }
  function renderFull(entry) {
    return '<section class="vocab-detail">' + pronHtml(entry) + meaningHtml(entry) +
      actionsHtml(entry) + '</section>';
  }
  function counts(content) {
    var w = (content.words || []).length, p = (content.phrases || []).length,
        g = (content.grammar || []).length;
    return { all: w + p + g, words: w, phrases: p, other: g };
  }
  global.LVocabUI = { esc, normalizeEntry, renderCompact, renderFull, counts };
})(window);
```

实现时必须补全注释处，不允许留下占位逻辑。`renderFull` 的朗读按钮使用 `data-speak="词条"` 与 `data-accent="en-US|en-GB"`；所有文本经过 `esc`。

- [ ] **Step 4: 接入 HTML 与缓存**

在 `index.html` 的 `js/modes.js` 之前加入 `<script src="js/vocab-ui.js"></script>`。在 `sw.js` 的 `lingua-shell-v11` 改为 `lingua-shell-v12`，并加入 `./js/vocab-ui.js` 与 `./css/vocab-ui.css`。

- [ ] **Step 5: 运行测试**

Run: `node --test lingua-web/tests/vocab-ui.test.js`

Expected: 全部通过。

### Task 4: 统一屏词、弹框与左侧列表

**Files:**
- Modify: `lingua-web/js/modes.js:380-470,591-645`
- Modify: `lingua-web/js/study-ui.js:28-88,108-169`
- Modify: `lingua-web/js/app.js:1210-1216,1269-1307`
- Modify: `lingua-web/js/learn.js:373-430`
- Create: `lingua-web/css/vocab-ui.css`
- Test: `lingua-web/tests/app-playback.test.js:553-745`
- Test: `lingua-web/tests/style-unification.test.js`

- [ ] **Step 1: 写展示回归测试**

在 `app-playback.test.js` 增加：

```js
test('rich word details render bilingual definitions, pronunciations and context', () => {
  const app = bootApp();
  const unit = { vocabulary: [{
    word: 'delighted', seg: 0,
    pronunciations: [{ accent: 'us', ipa: '/dɪˈlaɪtɪd/' }, { accent: 'uk', ipa: '/dɪˈlaɪtɪd/' }],
    meanings: [{ pos: 'adj.', definition_en: 'feeling great pleasure', meaning: '高兴的',
      examples: [{ en: 'I am delighted.', zh: '我很高兴。' }] }],
  }] };
  app.context.LApp.openWord('delighted', unit);
  const html = app.getElement('word-pop-body').innerHTML;
  assert.match(html, /en-US/);
  assert.match(html, /en-GB/);
  assert.match(html, /feeling great pleasure/);
  assert.match(html, /I am delighted/);
  assert.match(html, /我很高兴/);
});
```

在 `style-unification.test.js` 增加断言：`vocab-ui.css` 被加载；`.vocab-row` 有 `border:0` 与 `background:transparent`；`.seg-play` 有圆形按钮样式；`.hl-pop-act` 不再依赖未加载的 `refactor.css`。

- [ ] **Step 2: 运行确认失败**

Run: `node --test lingua-web/tests/app-playback.test.js lingua-web/tests/style-unification.test.js`

Expected: 富字段展示断言失败，样式断言失败。

- [ ] **Step 3: 屏词复用共享组件**

`modes.js` 的 `renderVocab()` 保留现有匹配、配额和六条上限，只把 443-463 行的 HTML 构造替换为：

```js
var V = global.LVocabUI;
return list.map(function (entry) {
  var normalized = V.normalizeEntry(entry, entry.item.seg != null
    ? { en: '', zh: '' } : null);
  return '<button type="button" class="vocab-row" data-w="' + V.esc(entry.label) +
    '" data-kind="' + entry.kind + '">' + V.renderCompact(normalized) + '</button>';
}).join('');
```

`renderCompact` 必须输出 `.vw-h / .vw-ph / .vw-m`，保留旧测试所需文本。

- [ ] **Step 4: 悬浮讲解复用富组件**

`modes.js` 的 `annotationHtml()` 对每个 entry 调用 `LVocabUI.normalizeEntry()` 与 `renderFull()`；`study-ui.js` 的点击处理增加：

```js
var speak = e.target.closest('[data-speak]');
if (speak && window.speechSynthesis) {
  var u = new SpeechSynthesisUtterance(speak.dataset.speak);
  u.lang = speak.dataset.accent || 'en-US';
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(u);
  return;
}
var copy = e.target.closest('[data-copy]');
if (copy && navigator.clipboard) {
  navigator.clipboard.writeText(copy.dataset.copy);
  return;
}
```

移除 `.hl-pop` 底部原生按钮依赖，所有操作按钮加 `.hl-pop-act`。

- [ ] **Step 5: 点击详情与左侧列表复用富组件**

`app.js` 的 `lookupWord()` 使用：

```js
var entry = window.LVocabUI.normalizeEntry({ kind: kind || 'words', item: hit },
  App.player.segments[hit.seg]);
$('#word-pop-body').innerHTML = window.LVocabUI.renderFull(entry);
```

未命中时显示本地提示，不再输出 Google 外链。`addVocab()` 保存完整快照：

```js
v.push(Object.assign({}, hit, {
  word, course: App.active ? App.active.id : '', unit: App.unit ? App.unit.id : '',
  seg: App.curSeg, at: Date.now()
}));
```

`study-ui.js` 的 words 抽屉改为：

```js
var V = global.LVocabUI, all = (content.words || []).concat(content.phrases || [], content.grammar || []);
var c = V.counts(content);
body = '<div class="vocab-tabs">' +
  [['all','全部',c.all],['words','词汇',c.words],['phrases','表达',c.phrases],['other','其他',c.other]]
    .map(x => '<button type="button" class="vocab-tab on" data-vtab="' + x[0] + '">' + x[1] + ' ' + x[2] + '</button>').join('') +
  '</div><div class="vocab-list">' + all.map(function (entry, i) {
    var kind = i < (content.words || []).length ? 'words'
      : i < (content.words || []).length + (content.phrases || []).length ? 'phrases' : 'grammar';
    return '<article class="vocab-card" data-vkind="' + kind + '">' +
      V.renderFull(V.normalizeEntry({ kind, item: entry }, null)) + '</article>';
  }).join('') + '</div>';
```

为 tab 增加点击过滤；卡片操作按钮委托到现有 `addVocab` / 朗读 / 复制逻辑。`learn.js` 的生词本列表也使用 `LVocabUI.renderFull()` 展示快照。

- [ ] **Step 6: 新增统一组件样式**

`vocab-ui.css` 至少包含：

```css
#view-study .vocab-row {
  display: block; width: 100%; padding: 9px 10px; border: 0;
  background: transparent; color: var(--tx); text-align: left;
  border-radius: 12px; cursor: pointer;
}
#view-study .vocab-row:hover { background: var(--a-soft); }
#view-study .vw-h { display: flex; align-items: baseline; gap: 7px; }
#view-study .vw-m { display: block; margin-top: 3px; color: var(--tx2); font-size: 12px; }
#view-study .hl-pop { width: min(420px, calc(100vw - 24px)); max-height: min(66vh, 560px);
  border-radius: 20px; background: var(--panel); box-shadow: var(--sh); }
#view-study .hl-pop-act, #view-study .vocab-action {
  display: inline-flex; align-items: center; justify-content: center; min-height: 30px;
  padding: 4px 10px; border: 1px solid var(--line); border-radius: 999px;
  background: var(--panel2); color: var(--tx2); cursor: pointer;
}
#view-study .hl-pop-act.primary, #view-study .vocab-action.primary {
  border-color: var(--a); background: var(--a); color: #fff;
}
#view-study .vocab-tabs { position: sticky; top: 0; z-index: 2; display: flex; gap: 6px;
  padding: 8px 0 12px; background: var(--panel); }
#view-study .vocab-tab { border: 1px solid var(--line); border-radius: 999px;
  padding: 6px 10px; background: var(--panel2); color: var(--tx2); }
#view-study .vocab-tab.on { border-color: var(--a); background: var(--a-soft); color: var(--a2); }
#view-study .vocab-card { margin-bottom: 10px; padding: 14px; border: 1px solid var(--line);
  border-radius: 18px; background: var(--panel2); box-shadow: var(--sh-sm); }
#view-study .vocab-sense + .vocab-sense { margin-top: 14px; padding-top: 14px;
  border-top: 1px solid var(--line); }
#view-study .vocab-definition { color: var(--tx2); font-size: 13px; line-height: 1.55; }
#view-study .vocab-meaning { margin-top: 3px; color: var(--tx); font-weight: 650; }
#view-study .vocab-example { margin-top: 8px; padding: 9px 11px; border-radius: 12px;
  background: var(--panel); color: var(--tx2); font-size: 13px; line-height: 1.55; }
#view-study .vocab-example small { display: block; margin-top: 3px; color: var(--tx3); }
#view-study .vocab-actions { display: flex; gap: 7px; margin-top: 12px; }
```

- [ ] **Step 7: 运行前端测试**

Run: `node --test lingua-web/tests/vocab-ui.test.js lingua-web/tests/app-playback.test.js lingua-web/tests/style-unification.test.js`

Expected: 全部通过。

### Task 5: 收敛右侧字幕卡片

**Files:**
- Modify: `lingua-web/css/vocab-ui.css`
- Modify: `lingua-web/css/vel-unified.css:221-234,333-336`
- Test: `lingua-web/tests/style-unification.test.js`

- [ ] **Step 1: 写失败样式测试**

增加断言：

```js
assert.match(studyCss, /\.seg-side\s*\{[^}]*display:flex/);
assert.match(studyCss, /\.seg-play\s*\{[^}]*border-radius:50%/);
assert.match(studyCss, /\.seg-paragraph\s*\{[^}]*border:0/);
```

- [ ] **Step 2: 实现字幕样式**

在 `vocab-ui.css` 增加：

```css
#view-study .seg-list .seg {
  min-height: 0; padding: 13px 14px; border-radius: 16px;
  display: flex; align-items: flex-start; gap: 11px;
}
#view-study .seg-side { flex: 0 0 48px; display: flex; flex-direction: column;
  align-items: center; gap: 5px; color: var(--tx3); font-size: 10px; }
#view-study .seg-play { width: 26px; height: 26px; display: inline-grid; place-items: center;
  padding: 0; border: 1px solid var(--line); border-radius: 50%;
  background: var(--panel); color: var(--a2); cursor: pointer; }
#view-study .seg.active .seg-play { border-color: var(--a); background: var(--a); color: #fff; }
#view-study .seg-body { min-width: 0; flex: 1; }
#view-study .seg-en { font-size: 16px; line-height: 1.55; }
#view-study .seg-zh { margin-top: 4px; color: var(--tx2); font-size: 14px; line-height: 1.55; }
#view-study .seg-actions { position: static; display: flex; justify-content: flex-end;
  gap: 5px; margin-top: 7px; opacity: 0; }
#view-study .seg:hover .seg-actions, #view-study .seg:focus-within .seg-actions,
#view-study .seg.active .seg-actions { opacity: 1; }
#view-study .seg-actions button { display: inline-grid; place-items: center; min-width: 24px;
  height: 24px; padding: 0 5px; border: 1px solid var(--line); border-radius: 8px;
  background: var(--panel); color: var(--tx3); }
#view-study .seg-actions button:hover { border-color: var(--a-line);
  background: var(--a-soft); color: var(--a2); }
#view-study .seg-list .seg-paragraph { margin: 0; padding: 0; border: 0; background: transparent; }
#view-study .seg-list .seg-paragraph + .seg-paragraph { margin-top: 14px; }
#view-study .seg-paragraph-label { margin: 0 0 6px; color: var(--tx3); font-size: 11px; }
```

删除 `vel-unified.css` 中把分段 active 内层再染成第二层卡片底色的规则，保留单层 active 样式。

- [ ] **Step 3: 运行样式测试**

Run: `node --test lingua-web/tests/style-unification.test.js`

Expected: 全部通过。

### Task 6: 生成第三课并验收

**Files:**
- Modify after successful generation only: `data/courses/series-ae07dbfe/content/u003.json`
- Modify after successful generation only: `data/courses/series-ae07dbfe/episodes/u003.json`
- Modify after successful generation only: `data/courses/series-ae07dbfe/series.json`
- Verify: `C:/Users/<user>/AppData/Local/Temp/vel-rich-vocab-20261129/verify_u003.py`

- [ ] **Step 1: 运行完整自动化**

Run:

```bash
node --check lingua-web/js/vocab-ui.js
node --check lingua-web/js/modes.js
node --check lingua-web/js/study-ui.js
node --check lingua-web/js/app.js
node --test lingua-web/tests/*.test.js
python -m unittest lrc-studio.tests.test_enrich lrc-studio.tests.test_orchestrator backend.tests.test_store -v
```

Expected: 全部通过。

- [ ] **Step 2: 使用现有 Hub 生成入口只重生成 u003**

通过现有 `backend.hub.ai_ops.enrich_unit(Config(...), 'series-ae07dbfe', 'u003', op='enrich', fix=False)` 或等价本地 API 调用执行；只传 `parts={'words','phrases','grammar'}`，避免无关模块变化。执行前备份三份目标 JSON 到临时目录，失败则恢复备份。

- [ ] **Step 3: 校验真实产物**

运行 Python 断言：

```python
content = json.loads(Path('data/courses/series-ae07dbfe/content/u003.json').read_text(encoding='utf-8'))
rich = [w for w in content['words'] if w.get('pronunciations') and
        any(m.get('definition_en') and m.get('examples') for m in w.get('meanings', []))]
assert len(rich) >= 10
assert all(p['accent'] in {'us', 'uk'} for w in content['words'] for p in w.get('pronunciations', []))
assert content['unitId'] == 'u003'
```

确认 `u001` 文件哈希未变化。

- [ ] **Step 4: 浏览器验收 u003**

使用本地 Chrome / Playwright 打开 `http://langsync.local:31366/web/#/study/series-ae07dbfe/u003`，验证：

1. 左侧“全部／词汇／表达／其他”数量正确，筛选可用。
2. 点击 `delighted` 等词条显示英美音标、英文释义、中文释义、例句和课文语境。
3. 屏词无原生按钮外观，当前句不超过 6 条。
4. 悬浮与点击详情视觉一致，浮层不超出视口。
5. 右侧字幕播放键为圆形，卡片单层，无横向溢出。
6. 所有请求仅 `http://langsync.local:31366`，无 VEL、无外部词典、无外部音频。
7. 桌面 1440×900 与手机 390×844 均通过。

- [ ] **Step 5: 记录结果**

将测试命令结果、真实富词条数量、浏览器检查结果写入任务说明；不创建 Git 提交。
