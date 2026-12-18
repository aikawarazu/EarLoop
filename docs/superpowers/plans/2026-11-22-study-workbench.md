# 学习页全屏工作台 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 lingua-web 学习页改成参考站式的全屏双栏工作台：播放器在左、字幕独立滚动在右、控件集中在底部播放键周围、笔记等辅助功能走左侧抽屉，并支持字幕词/短语/语法悬浮讲解。

**Architecture:** 纯原生 HTML/CSS/JS，不引入构建工具。保留 `app.js` 的播放器与渲染接口，新增 `js/study-ui.js` 负责全屏 shell 类、抽屉和悬浮弹层，`js/modes.js` 增加注解索引。布局用 flex + grid，`100dvh` + `overflow:hidden` 做滚动隔离。

**Tech Stack:** HTML5、CSS Grid/Flex、原生 DOM 事件、现有 LPlayer/LModes 模块。

**说明:** 仓库当前没有 git 提交历史，按用户要求不执行 `git commit`；每个 Task 以验证步骤结束。

---

### Task 1: 学习页 DOM 改成全屏 shell

**Files:**
- Modify: `lingua-web/index.html`（`#view-study` 内 `.study-body` 整块，约 76–165 行）
- Modify: `lingua-web/index.html`（head，约 12–15 行，新增脚本）

- [ ] **Step 1: 替换学习页结构**

把 `#view-study` 中 `<div class="study-body"> ... </div>` 整块替换为：

```html
    <div class="study-body">
      <aside class="study-rail" aria-label="学习工具">
        <button class="rail-btn on" data-drawer="words" title="重点词"><span class="rail-ic">词</span><span>重点词</span></button>
        <button class="rail-btn" data-drawer="phrases" title="词组"><span class="rail-ic">组</span><span>词组</span></button>
        <button class="rail-btn" data-drawer="grammar" title="语法"><span class="rail-ic">法</span><span>语法</span></button>
        <button class="rail-btn" data-drawer="notes" title="笔记"><span class="rail-ic">记</span><span>笔记</span></button>
        <button class="rail-btn" data-drawer="vocab" title="生词本"><span class="rail-ic">本</span><span>生词本</span></button>
        <button class="rail-btn" data-drawer="catalog" title="目录"><span class="rail-ic">录</span><span>目录</span></button>
      </aside>
      <div class="study-workspace">
        <header class="study-topbar">
          <div class="st-title"><b id="study-title">—</b><span id="study-sub"></span></div>
          <div class="st-tools">
            <select id="sub-sel" class="sel" aria-label="字幕轨"></select>
            <select id="track-sel" class="sel" aria-label="媒体轨"></select>
            <button id="btn-fav-unit" class="chip">☆ 收藏</button>
            <button id="btn-font-dec" class="chip" title="字幕缩小">A−</button>
            <button id="btn-font-inc" class="chip" title="字幕放大">A+</button>
          </div>
        </header>
        <div class="study-split">
          <section class="col-player" aria-label="音视频播放">
            <div id="stage" class="study-stage">
              <video id="video" playsinline preload="metadata"></video>
              <div id="audio-visual" class="audio-visual">
                <div class="av-cover" id="av-cover"></div>
                <div class="av-bars" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
                <div class="av-label" id="av-label">音频模式 · 逐句精听</div>
              </div>
              <button id="btn-stage-big" class="stage-big" aria-label="播放 / 暂停">▶</button>
              <div id="cue" class="cue" aria-live="polite"></div>
            </div>
            <div class="cue-card" id="cue-card" aria-live="polite"></div>
            <div id="queue-bar" class="queue-bar" style="display:none"></div>
          </section>
          <section class="col-transcript" aria-label="滚动字幕">
            <div class="transcript-tabs">
              <button class="ttab on" data-submode="both">双语</button>
              <button class="ttab" data-submode="en">原文</button>
              <button class="ttab" data-submode="zh">译文</button>
              <span class="spacer"></span>
              <span class="tt-hint">字幕可独立滚动</span>
            </div>
            <div id="seg-list" class="seg-list"></div>
          </section>
        </div>
        <footer class="player-controls">
          <div class="progress-wrap"><input id="seek" type="range" min="0" max="1000" value="0" aria-label="进度"></div>
          <div class="progress-meta"><span id="time-cur" class="tm">00:00</span><span id="time-dur" class="tm">00:00</span></div>
          <div class="controls-row">
            <div class="ctrl-group ctrl-left">
              <button id="btn-submode" class="chip">双语</button>
              <button id="btn-pause-each" class="chip" title="每句播完自动暂停">句停</button>
              <button id="btn-loop" class="chip" title="循环模式">不循环</button>
              <button id="btn-loop-count" class="chip" title="当前句循环次数">1×</button>
              <button id="btn-rate" class="chip" title="倍速">1×</button>
              <span id="ab-tools" style="display:none">
                <button id="btn-ab-a" class="chip">设 A</button>
                <button id="btn-ab-b" class="chip">设 B</button>
              </span>
              <button id="btn-subpos" class="chip" title="字幕位置">字幕：画面内</button>
              <button id="btn-vocab-toggle" class="chip" title="屏内词汇开关">屏内词</button>
            </div>
            <div class="ctrl-group ctrl-center">
              <button id="btn-prev" class="pbtn" title="上一句（←）">⏮</button>
              <button id="btn-play" class="pbtn main" title="播放/暂停（空格）">▶</button>
              <button id="btn-next" class="pbtn" title="下一句（→）">⏭</button>
            </div>
            <div class="ctrl-group ctrl-right">
              <div class="mb-group" id="mode-btns" role="tablist" aria-label="练习模式"></div>
              <button id="btn-fav-seg" class="chip">☆ 收藏本句</button>
              <button id="btn-add-seg" class="chip">+ 播单</button>
              <button id="btn-cloze" class="chip" title="挖空比例">挖空 2</button>
              <button data-tab="dictation" class="chip">听写</button>
              <button data-tab="shadow" class="chip">跟读</button>
              <button data-drawer="notes" class="chip">笔记</button>
              <button id="btn-pip" class="chip" title="画中画">小窗</button>
            </div>
          </div>
        </footer>
        <div id="study-drawer" class="study-drawer" hidden></div>
        <div id="vocab-rail" class="vocab-rail" hidden></div>
        <div id="panel" class="panel" hidden></div>
      </div>
    </div>
```

- [ ] **Step 2: 引入新模块脚本**

在 `index.html` 的 `<link rel="stylesheet" href="css/theme-warm.css">` 之后加入：

```html
<script src="js/study-ui.js" defer></script>
```

- [ ] **Step 3: 验证结构**

Run: `python -c "from html.parser import HTMLParser; HTMLParser().feed(open('lingua-web/index.html',encoding='utf-8').read()); print('ok')"`

Expected: 输出 `ok`，无异常。

---

### Task 2: 全屏布局与独立滚动 CSS

**Files:**
- Modify: `lingua-web/css/app.css`（替换现有 `.study-split` 相关块，约 86–110 行）
- Modify: `lingua-web/css/study.css`（追加工作台规则）
- Modify: `lingua-web/css/theme-warm.css`（追加暖色主题覆盖）

- [ ] **Step 1: app.css 中的 shell 与分栏**

把现有 `.study-split` 起的整段布局规则替换为：

```css
/* 全屏工作台 */
#view-study.on { height:100dvh; overflow:hidden; }
#view-study .study-body { display:flex; height:100%; gap:0; }
#view-study .study-rail { flex:0 0 60px; width:60px; height:100%; overflow-y:auto; background:var(--panel); border-right:1px solid var(--line); }
#view-study .study-workspace { flex:1; min-width:0; height:100%; display:flex; flex-direction:column; overflow:hidden; }
.study-topbar { flex:0 0 42px; display:flex; align-items:center; gap:12px; padding:0 12px; border-bottom:1px solid var(--line); background:var(--panel); }
.st-title { display:flex; align-items:baseline; gap:10px; min-width:0; flex:1; }
.st-title b { font-size:14px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.st-title span { font-size:11.5px; color:var(--tx3); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.st-tools { display:flex; align-items:center; gap:7px; flex-shrink:0; }
.study-split { flex:1; min-height:0; display:grid; grid-template-columns:minmax(0,1.12fr) minmax(0,.88fr); gap:8px; padding:6px 8px; }
.col-player { display:flex; flex-direction:column; gap:8px; min-width:0; min-height:0; }
.col-transcript { display:flex; flex-direction:column; min-width:0; min-height:0; overflow:hidden; background:var(--panel); border:1px solid var(--line); border-radius:12px; }
.transcript-tabs { flex:0 0 36px; display:flex; align-items:center; gap:6px; padding:0 10px; border-bottom:1px solid var(--line); background:var(--panel); z-index:2; }
.tt-hint { font-size:11px; color:var(--tx3); }
.seg-list { flex:1; min-height:0; overflow-y:auto; overscroll-behavior:contain; padding:6px 8px 12px; scroll-behavior:smooth; }
.player-controls { flex:0 0 62px; border-top:1px solid var(--line); background:var(--panel); position:relative; }
.progress-wrap { position:absolute; left:0; right:0; top:-3px; height:5px; }
.progress-wrap #seek { width:100%; height:5px; accent-color:var(--a2); }
.progress-meta { display:flex; justify-content:space-between; padding:3px 12px 0; }
.controls-row { display:flex; align-items:center; justify-content:space-between; height:48px; padding:0 10px; }
.ctrl-group { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
.ctrl-center { position:absolute; left:50%; transform:translateX(-50%); gap:10px; }
.ctrl-center .pbtn.main { background:var(--a2); color:#1b1b1b; border-color:var(--a2); border-radius:50%; width:40px; height:40px; }
.study-drawer { position:absolute; left:60px; top:42px; bottom:62px; width:min(360px,80vw); z-index:25; background:var(--panel); border-right:1px solid var(--line); box-shadow:8px 0 28px rgba(0,0,0,.28); padding:12px 14px; overflow-y:auto; }
@media(max-width:960px){ .study-split{grid-template-columns:1fr;grid-template-rows:minmax(180px,42%) minmax(0,1fr);} .ctrl-group{flex-wrap:nowrap;overflow-x:auto;} .ctrl-center{position:static;transform:none;} }
```

- [ ] **Step 2: study.css 播放器与字幕卡**

追加到 `css/study.css` 末尾：

```css
/* 全屏工作台：播放器铺满左栏 */
.study-split .study-stage { flex:1; min-height:0; margin-bottom:0; }
.study-split #video { width:100%; height:100%; max-height:none; object-fit:contain; }
.study-split .audio-visual { height:100%; min-height:0; }
.cue-card { flex:0 0 auto; min-height:82px; max-height:30%; overflow:auto; padding:10px 14px; border:1px solid var(--line); border-radius:12px; background:var(--panel); text-align:center; }
.cue-card .cue-en { font-size:calc(15px * var(--sub-scale)); line-height:1.55; font-weight:600; }
.cue-card .cue-zh { font-size:calc(12.5px * var(--sub-scale)); color:var(--tx2); margin-top:3px; }
.cue-card .cue-time { font-size:10.5px; color:var(--tx3); margin-top:4px; }
.transcript-tabs .ttab { background:none; border:none; border-bottom:2px solid transparent; padding:6px 12px; color:var(--tx2); font-size:12.5px; }
.transcript-tabs .ttab.on { color:var(--a); border-bottom-color:var(--a); }
.seg-list .seg { position:relative; }
.seg-actions { position:absolute; right:6px; bottom:4px; display:flex; gap:3px; opacity:.28; transition:opacity .15s; }
.seg:hover .seg-actions, .seg.active .seg-actions { opacity:1; }
.seg-actions button { background:none; border:none; color:var(--tx3); font-size:12px; cursor:pointer; padding:1px 4px; border-radius:4px; }
.seg-actions button:hover { background:var(--panel2); color:var(--a2); }
```

- [ ] **Step 3: theme-warm.css 覆盖**

追加到 `css/theme-warm.css` 末尾：

```css
/* 全屏工作台暖色覆盖 */
.study-topbar, .player-controls { background:var(--panel); }
.cue-card { background:var(--panel); border-radius:14px; box-shadow:var(--sh-sm); }
.ctrl-center .pbtn.main { background:linear-gradient(135deg,#e89a3c,#c96b17); color:#fff; border-color:#b86212; }
.transcript-tabs .ttab.on { color:var(--a2); border-bottom-color:var(--a2); }
.study-drawer { background:var(--panel); box-shadow:8px 0 30px rgba(120,80,30,.18); }
```

- [ ] **Step 4: 验证 CSS 无语法错误**

Run: `python -c "s=open('lingua-web/css/app.css',encoding='utf-8').read(); print('braces',s.count('{'),s.count('}')); assert s.count('{')==s.count('}')"`

Expected: 输出相等的左右花括号数量。对 `study.css`、`theme-warm.css` 同样执行一次。

---

### Task 3: 抽屉与控件绑定

**Files:**
- Create: `lingua-web/js/study-ui.js`
- Modify: `lingua-web/js/app.js`（boot 中调用 `LStudyUI.init`；原 `#seg-list` 点击逻辑保留）

- [ ] **Step 1: 新建 study-ui.js**

```js
/* study-ui.js — 全屏工作台外壳、左侧抽屉、当前句卡片、悬浮讲解弹层 */
(function (global) {
  'use strict';
  var C = global.LCore, M = global.LModes;
  var HOOK = null, curPop = null;

  function $(s, r) { return (r || document).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function setView(on) {
    document.body.classList.toggle('study-active', !!on);
  }

  function drawer(kind) {
    var box = $('#study-drawer');
    if (!box) return;
    if (!kind || box.dataset.kind === kind && !box.hidden) {
      box.hidden = true; box.innerHTML = ''; return;
    }
    box.dataset.kind = kind; box.hidden = false;
    var title = { words: '重点词', phrases: '词组', grammar: '语法', notes: '本课笔记', vocab: '生词本', catalog: '目录' }[kind] || kind;
    var body = '';
    var unit = HOOK && HOOK.unit && HOOK.unit();
    var content = unit && (unit.resolvedContent || unit.content);
    if (kind === 'notes' && HOOK) {
      var note = HOOK.noteForCurrent();
      body = '<div class="note-editor"><label>当前句笔记（' + esc(HOOK.currentTime()) + '）</label>' +
        '<textarea id="drawer-note" class="input" rows="6">' + esc(note) + '</textarea>' +
        '<button id="drawer-note-save" class="btn primary">保存笔记</button></div>' +
        '<div id="drawer-note-list" class="note-list">' + HOOK.noteListHtml() + '</div>';
    } else if ((kind === 'words' || kind === 'phrases' || kind === 'grammar') && content) {
      var items = content[kind] || [];
      body = items.length ? items.map(function (it) {
        var head = it.word || it.phrase || it.title || '';
        var detail = it.usage || it.definition || (it.meanings || []).map(function (m) {
          return (m.pos ? '<i>' + esc(m.pos) + '</i> ' : '') + esc(m.meaning);
        }).join('；');
        return '<div class="note-row"><b>' + esc(head) + '</b><div class="e-b">' + detail + '</div></div>';
      }).join('') : '<div class="empty sm">这一课还没有' + esc(title) + '。</div>';
    } else {
      body = '<div class="empty sm">内容会在打开课程后显示。</div>';
    }
    box.innerHTML = '<div class="drawer-head"><b>' + esc(title) + '</b><button class="btn xs ghost" id="drawer-close">关闭</button></div>' + body;
    $('#drawer-close', box).onclick = function () { drawer(null); };
    var save = $('#drawer-note-save', box);
    if (save) save.onclick = function () {
      HOOK.saveCurrentNote($('#drawer-note', box).value);
      $('#drawer-note-list', box).innerHTML = HOOK.noteListHtml();
      HOOK.toast('笔记已保存');
    };
  }

  function cueCard(seg, timeText) {
    var box = $('#cue-card');
    if (!box || !seg) { if (box) box.innerHTML = ''; return; }
    var html = M && M.cueHtml ? M.cueHtml(seg) : esc(seg.en || '');
    box.innerHTML = html + '<div class="cue-time">' + esc(timeText || '') + '</div>';
  }

  function popover(x, y, html) {
    closePopover();
    var el = document.createElement('div');
    el.className = 'hl-pop';
    el.innerHTML = html;
    document.body.appendChild(el);
    var w = el.offsetWidth, h = el.offsetHeight;
    el.style.left = Math.max(8, Math.min(x + 12, window.innerWidth - w - 8)) + 'px';
    el.style.top = Math.max(8, Math.min(y + 12, window.innerHeight - h - 8)) + 'px';
    curPop = el;
  }

  function closePopover() {
    if (curPop && curPop.parentNode) curPop.parentNode.removeChild(curPop);
    curPop = null;
  }

  function init(hook) {
    HOOK = hook || {};
    document.addEventListener('click', function (e) {
      var rail = e.target.closest('[data-drawer]');
      if (rail) { drawer(rail.dataset.drawer); return; }
      if (!e.target.closest('.hl-pop')) closePopover();
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closePopover(); });
    $$('.ttab').forEach(function (b) {
      b.onclick = function () {
        $$('.ttab').forEach(function (x) { x.classList.toggle('on', x === b); });
        HOOK.setSubMode && HOOK.setSubMode(b.dataset.submode);
      };
    });
  }

  global.LStudyUI = {
    init: init, drawer: drawer, cueCard: cueCard,
    popover: popover, closePopover: closePopover, setView: setView,
    esc: esc
  };
})(window);
```

在 `app.js` 的 `boot()` 里、`await loadLibrary()` 之前加入：

```js
    if (window.LStudyUI) window.LStudyUI.init({
      unit: function () { return App.unit; },
      noteForCurrent: function () {
        if (!App.active || !App.unit) return '';
        return (C.unitState(App.active.id, App.unit.id).notes || {})['s' + App.curSeg] || '';
      },
      currentTime: function () {
        if (!App.unit || !App.player.segments[App.curSeg]) return '';
        var s = App.player.segments[App.curSeg];
        return fmt(s.start) + ' - ' + fmt(s.end);
      },
      noteListHtml: function () {
        if (!App.active || !App.unit) return '';
        var n = C.unitState(App.active.id, App.unit.id).notes || {};
        return Object.keys(n).map(function (k) {
          return '<div class="note-row"><b>#' + esc(k.slice(1)) + '</b> ' + esc(n[k]) + '</div>';
        }).join('');
      },
      saveCurrentNote: function (text) {
        if (!App.active || !App.unit || App.curSeg < 0) return;
        var st = C.unitState(App.active.id, App.unit.id);
        st.notes['s' + App.curSeg] = text;
        C.save();
        renderSegments(App.player.segments, App.unit.resolvedContent);
      },
      setSubMode: function (id) { if (window.LModes) window.LModes.set(id); },
      toast: toast
    });
```

- [ ] **Step 2: 语法检查**

Run: `node --check lingua-web/js/study-ui.js && node --check lingua-web/js/app.js`

Expected: 无输出，退出码 0。

---

### Task 4: 字幕悬浮讲解与注解索引

**Files:**
- Modify: `lingua-web/js/modes.js`（`decorate` 之后追加索引与弹层查询）
- Modify: `lingua-web/css/app.css`（弹层样式）

- [ ] **Step 1: modes.js 增加注解索引**

在 `decorate` 函数结束之后插入：

```js
  var ANN = {};

  function annotationIndex(unit) {
    ANN = {};
    var c = unit && (unit.resolvedContent || unit.content);
    if (!c) return ANN;
    ['words', 'phrases', 'grammar'].forEach(function (kind) {
      (c[kind] || []).forEach(function (it, i) {
        var seg = Number(it.seg != null ? it.seg : it.segment);
        if (!isFinite(seg) || seg < 0) return;
        var key = seg + ':' + i;
        ANN[key] = { kind: kind, item: it, ref: kind + ':' + i };
        var a = Number(it.tokenStart), b = Number(it.tokenEnd);
        if (!isFinite(a) || !isFinite(b)) return;
        for (var t = a; t < b && t < 400; t++) {
          var k = seg + ':' + t;
          (ANN[k] || (ANN[k] = [])).push(ANN[key]);
        }
      });
    });
    return ANN;
  }

  function lookupAnnotations(seg, wi) {
    return ANN[seg + ':' + wi] || [];
  }

  function annotationHtml(list) {
    if (!list || !list.length) return '<div class="hl-pop-empty">本课未收录该讲解</div>';
    return list.map(function (a) {
      var it = a.item;
      if (a.kind === 'words') {
        var mean = (it.meanings || []).map(function (m) {
          return (m.pos ? '<i>' + esc(m.pos) + '</i> ' : '') + esc(m.meaning);
        }).join('；');
        return '<div class="hl-pop-h"><b>' + esc(it.word) + '</b> <span>' + esc(it.phonetic || '') + '</span></div>' +
          '<div class="hl-pop-b">' + mean + '</div>' + (it.note ? '<div class="hl-pop-x">' + esc(it.note) + '</div>' : '');
      }
      if (a.kind === 'phrases') {
        return '<div class="hl-pop-h"><b>词组 · ' + esc(it.phrase) + '</b></div><div class="hl-pop-b">' + esc(it.usage || '') + '</div>';
      }
      return '<div class="hl-pop-h"><b>语法 · ' + esc(it.title || '') + '</b></div>' +
        '<div class="hl-pop-b">' + esc(it.structure || '') + ' ' + esc(it.definition || '') + '</div>' +
        (it.examples && it.examples.length ? '<div class="hl-pop-x">' + esc(it.examples[0]) + '</div>' : '');
    }).join('');
  }
```

在 `LModes` 导出的对象中加入 `annotationIndex: annotationIndex`、`lookupAnnotations: lookupAnnotations`、`annotationHtml: annotationHtml`（找到文件末尾的 `global.LModes = {...}` 并追加这三个键）。

- [ ] **Step 2: app.js 绑定 hover 事件**

在 `app.js` 的初始化绑定处（`#seg-list` 的 `onclick` 附近）加入：

```js
    $('#seg-list').addEventListener('pointerover', function (e) {
      var w = e.target.closest('.w');
      if (!w || !window.LModes || !window.LStudyUI) return;
      var seg = parseInt(w.closest('.seg').dataset.i, 10);
      var wi = parseInt(w.dataset.wi, 10);
      var list = window.LModes.lookupAnnotations(seg, wi);
      if (!list.length) return;
      window.LStudyUI.popover(e.clientX, e.clientY, window.LModes.annotationHtml(list));
    });
```

并在 `renderSegments()` 的 `decorate` 调用之后加入：

```js
    if (window.LModes && window.LModes.annotationIndex) window.LModes.annotationIndex(App.unit);
```

- [ ] **Step 3: 弹层样式**

追加到 `css/app.css` 末尾：

```css
.hl-pop { position:fixed; z-index:60; width:280px; max-width:80vw; max-height:50vh; overflow:auto; padding:10px 12px; border:1px solid var(--line); border-radius:10px; background:var(--panel); box-shadow:0 12px 34px rgba(0,0,0,.35); font-size:12.5px; pointer-events:none; }
.hl-pop-h { font-size:13.5px; margin-bottom:5px; }
.hl-pop-h span { color:var(--tx3); font-size:11px; }
.hl-pop-b { color:var(--tx2); line-height:1.6; }
.hl-pop-x { margin-top:6px; padding-top:6px; border-top:1px solid var(--line); color:var(--tx3); }
.hl-pop-empty { color:var(--tx3); }
```

- [ ] **Step 4: 验证**

Run: `node --check lingua-web/js/modes.js && node --check lingua-web/js/app.js`

Expected: 无输出，退出码 0。

---

### Task 5: 当前句卡片与测试清单

**Files:**
- Modify: `lingua-web/js/app.js`（`onSegment` / `onReady` 中调用 cueCard 与 setView）

- [ ] **Step 1: 接线当前句卡片**

在 `app.js` 的 `onSegment(i)` 内、`App.curSeg = i;` 之后加入：

```js
    if (window.LStudyUI && App.player.segments[i]) {
      var sg = App.player.segments[i];
      window.LStudyUI.cueCard(sg, fmt(sg.start) + ' - ' + fmt(sg.end));
    }
```

在 `showView('study')` 调用之后加入 `if (window.LStudyUI) window.LStudyUI.setView(true);`，在 `showView` 切到其他视图处加入 `window.LStudyUI.setView(false);`。

- [ ] **Step 2: 手工验收清单**

- 1440×900 打开学习页：页面无整页滚动条；滚轮在字幕区只滚动字幕。
- 点击左侧「笔记」：抽屉出现，可直接编辑当前句笔记，字幕仍可见。
- 悬浮有重点词/词组的字幕：出现讲解弹层，窗口边缘不溢出。
- 播放/切句：当前句卡片与字幕高亮同步；底部播放键居中突出。

- [ ] **Step 3: 静态检查**

Run: `node --check lingua-web/js/app.js && python -c "from html.parser import HTMLParser; HTMLParser().feed(open('lingua-web/index.html',encoding='utf-8').read()); print('ok')"`

Expected: 输出 `ok`。
