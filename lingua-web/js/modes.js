/* modes.js — 学习模式引擎（REA 自 VEL 学习页的六模式工作台）
   双语 / 仅原文 / 仅译文 / 挖空 / 盲听 / 跟读
   另含：屏内重点词、当前句大字幕、字号与字幕位置、句停与循环次数。
   不持有播放状态，只读写 LCore.state().settings 与 DOM。 */
(function (global) {
  'use strict';
  var C = global.LCore;
  var V = global.LVocabUI;

  var MODES = [
    { id: 'both', label: '双语', hint: '原文 + 译文' },
    { id: 'en', label: '仅原文', hint: '隐藏译文' },
    { id: 'zh', label: '仅译文', hint: '隐藏原文' },
    { id: 'cloze', label: '挖空', hint: '按比例遮住实词，点击揭示' },
    { id: 'blind', label: '盲听', hint: '隐藏全部文字，只靠耳朵' },
    { id: 'shadow', label: '跟读', hint: '逐句暂停，听一句说一句' }
  ];

  var M = {
    mode: 'both',
    revealed: {},          // 'seg:word' → true
    segRevealed: {},       // 盲听下单句揭示
    hook: null,
    lastSeg: -1,
    lastCueHtml: ''
  };

  function S() { return C.state().settings; }
  function hook() { return M.hook || {}; }

  /* 练习态（盲听 / 听写）：答案必须在渲染阶段就不进入 DOM，而不是靠 CSS 变透明。
     听写由 learn.js 通过 answersHidden 钩子并入，考试中“看答案”后才重新放行。 */
  function answersHidden() {
    if (M.mode === 'blind') return true;
    var h = hook().answersHidden;
    return !!(h && h());
  }

  function hash32(s) {
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function modeDef(id) {
    for (var i = 0; i < MODES.length; i++) if (MODES[i].id === id) return MODES[i];
    return MODES[0];
  }

  /* ---------- 初始化 ---------- */
  function init(h) {
    M.hook = h || {};
    M.mode = S().subMode || 'both';
    if (modeDef(M.mode).id !== M.mode) M.mode = 'both';
    applyChrome();
    applyPlayback();
  }

  function getMode() { return M.mode; }
  function listModes() { return MODES.slice(); }
  function def() { return modeDef(M.mode); }

  function setMode(id, opts) {
    if (!MODES.some(function (mode) { return mode.id === id; })) return M.mode;
    var prev = M.mode;
    M.mode = id;
    S().subMode = id;
    M.revealed = {}; M.segRevealed = {};
    if (id === 'shadow') S().pauseEach = true;
    else if (prev === 'shadow' && !(opts && opts.keepPause)) S().pauseEach = false;
    C.save();
    applyChrome();
    applyPlayback();
    hook().onModeChange && hook().onModeChange(id, prev);
    hook().rerender && hook().rerender();
    return id;
  }

  /* ---------- 样式开关 ---------- */
  function applyChrome() {
    var list = document.getElementById('seg-list');
    var body = document.body;
    if (list) {
      list.classList.remove('m-both', 'm-en', 'm-zh', 'm-cloze', 'm-blind', 'm-shadow');
      list.classList.add('m-' + M.mode);
    }
    if (body) {
      body.classList.remove('sub-inside', 'sub-below');
      body.classList.add('sub-' + (S().subPos === 'below' ? 'below' : 'inside'));
      body.classList.toggle('no-vocab', S().screenVocab === false);
    }
    var root = document.documentElement;
    root.style.setProperty('--sub-scale', String(S().subScale || 1));
  }

  /* 把设置同步到播放器（句停 / 循环 / 倍速由各自控件负责） */
  function applyPlayback() {
    var p = hook().player && hook().player();
    if (!p) return;
    p.setPauseEach(!!S().pauseEach);
    p.setLoopCount(S().loopCount === 0 ? 0 : (S().loopCount || 1));
    if (p.loop === 'sentence') p.setLoop('sentence');
  }

  /* ---------- 字幕装饰：挖空 / 重点词 ---------- */
  function normWord(s) {
    return String(s == null ? '' : s).toLowerCase().replace(/’/g, "'")
      .replace(/[^a-z0-9']/g, '').replace(/^'+|'+$/g, '');
  }

  function wordsOf(text) {
    return String(text == null ? '' : text).replace(/’/g, "'")
      .match(/[A-Za-z][A-Za-z'\-]*/g) || [];
  }

  var GRAMMAR_STOP = {
    a:1, an:1, and:1, are:1, as:1, at:1, be:1, but:1, by:1, can:1, could:1,
    did:1, do:1, does:1, for:1, had:1, has:1, have:1, he:1, her:1, here:1,
    him:1, his:1, i:1, if:1, in:1, is:1, it:1, its:1, me:1, my:1, no:1,
    not:1, of:1, on:1, or:1, our:1, she:1, should:1, so:1, that:1, the:1,
    their:1, them:1, then:1, there:1, these:1, they:1, this:1, those:1,
    to:1, us:1, was:1, we:1, were:1, will:1, with:1, would:1, you:1, your:1
  };
  function grammarWords(text) {
    var seen = {};
    return wordsOf(text).map(normWord).filter(function (w) {
      if (!w || GRAMMAR_STOP[w] || seen[w]) return false;
      seen[w] = 1; return true;
    });
  }

  function belongs(item, si, text) {
    if (!item) return false;
    var n = Number(item.seg != null ? item.seg : item.segment);
    if (isFinite(n) && n >= 0) return n === si;
    var key = String(item.phrase || item.structure || item.title || '').toLowerCase();
    return !!key && String(text || '').toLowerCase().indexOf(key) >= 0;
  }

  function unitWords(unit) {
    if (!unit) return [];
    var c = unit.resolvedContent || unit.content;
    return (unit.vocabulary && unit.vocabulary.length ? unit.vocabulary : (c && c.words)) || [];
  }

  function vocabSet(unit) {
    var set = Object.create(null);
    C.filterByLevel(unitWords(unit)).forEach(function (w) {
      var k = normWord(w.word);
      if (k) set[k] = w;
    });
    return set;
  }

  function isCloze(segIndex, wordIndex, word) {
    if (word.length < 4) return false;
    var level = Number(S().clozeLevel) || 2;
    var ratio = [0, 0.22, 0.42, 0.65][level] || 0.42;
    var h = hash32(segIndex + '|' + wordIndex + '|' + word.toLowerCase());
    return (h % 1000) / 1000 < ratio;
  }

  /* 词组/语法命中：只负责把 class 挂到词元上，返回是否命中。 */
  function paintPhrase(wEls, lows, p, pi) {
    var toks = wordsOf(p.phrase).map(normWord).filter(Boolean);
    if (!toks.length) return false;
    for (var i = 0; i <= lows.length - toks.length; i++) {
      var ok = true;
      for (var j = 0; j < toks.length; j++) {
        if (lows[i + j] !== toks[j]) { ok = false; break; }
      }
      if (!ok) continue;
      for (var k = 0; k < toks.length; k++) {
        var target = wEls[i + k];
        if (!target) continue;
        target.classList.add('ph');
        target.dataset.ref = 'phrases:' + pi;
        target.setAttribute('tabindex', '0');
        target.setAttribute('role', 'button');
        target.title = p.phrase + (p.usage ? '：' + p.usage : '');
      }
      return true;
    }
    return false;
  }

  function paintGrammar(wEls, lows, g, gi) {
    var mark = function (i) {
      var wEl = wEls[i];
      if (!wEl) return false;
      wEl.classList.add('gr');
      if (!wEl.dataset.ref) wEl.dataset.ref = 'grammar:' + gi;
      wEl.setAttribute('tabindex', '0');
      wEl.setAttribute('role', 'button');
      wEl.title = (wEl.title ? wEl.title + ' · ' : '') + (g.title || '语法');
      return true;
    };
    var a = Number(g.tokenStart), b = Number(g.tokenEnd);
    if (isFinite(a) && isFinite(b) && b > a) {
      var hit = false;
      for (var i = a; i < b && i < wEls.length; i++) hit = mark(i) || hit;
      return hit;
    }
    var candidates = [].concat(g.examples || [], [g.structure, g.title]);
    for (var ci = 0; ci < candidates.length; ci++) {
      var toks = grammarWords(candidates[ci]);
      if (!toks.length || toks.length > lows.length) continue;
      for (var s = 0; s <= lows.length - toks.length; s++) {
        var ok = true;
        for (var j = 0; j < toks.length; j++) {
          if (lows[s + j] !== toks[j]) { ok = false; break; }
        }
        if (!ok) continue;
        for (var k = 0; k < toks.length; k++) mark(s + k);
        return true;
      }
    }
    return false;
  }

  function markVocabWord(wEl, item) {
    if (item) wEl.classList.add('key');
    else wEl.classList.remove('key');
    var entry = V.normalizeEntry({ kind: 'words', item: item || {} }, null);
    var hasDefinition = entry.meanings.some(function (meaning) {
      return meaning.meaning || meaning.definitionEn;
    });
    if (item && hasDefinition) {
      wEl.setAttribute('tabindex', '0');
      wEl.setAttribute('role', 'button');
    } else {
      wEl.removeAttribute('tabindex');
      wEl.removeAttribute('role');
    }
  }

  /* 行内高亮：任何已经生成 .w 词元的容器都能复用（字幕列表 / 当前句卡片 / 视频字幕）。 */
  function annotate(root, si, text, unit) {
    if (!root) return;
    var wEls = Array.prototype.slice.call(root.querySelectorAll('.w'));
    if (!wEls.length) return;
    var lows = wEls.map(function (wEl) { return normWord(wEl.textContent); });
    var vs = vocabSet(unit);
    wEls.forEach(function (wEl, wi) {
      markVocabWord(wEl, vs[lows[wi]]);
    });
    var content = (unit && (unit.resolvedContent || unit.content)) || {};
    (content.phrases || []).map(function (p, i) { return { item: p, idx: i }; })
      .filter(function (x) { return C.levelEnabled(x.item.level); })
      .forEach(function (x) { if (belongs(x.item, si, text)) paintPhrase(wEls, lows, x.item, x.idx); });
    (content.grammar || []).map(function (g, i) { return { item: g, idx: i }; })
      .filter(function (x) { return C.levelEnabled(x.item.level); })
      .forEach(function (x) { if (belongs(x.item, si, text)) paintGrammar(wEls, lows, x.item, x.idx); });
  }

  /* 在 renderSegments 生成 DOM 后调用一次，给词加语义 class：
     重点词 = key，词组 = ph，语法 = gr，并在句末挂小标签。 */
  function decorate(listEl, segs, unit) {
    if (!listEl) return;
    var vs = vocabSet(unit);
    var content = (unit && (unit.resolvedContent || unit.content)) || {};
    var phrases = content.phrases || [];
    var grammar = content.grammar || [];
    Array.prototype.forEach.call(listEl.querySelectorAll('.seg'), function (el) {
      var si = parseInt(el.dataset.i, 10);
      var seg = segs && segs[si];
      if (!seg) return;
      var words = seg.words && seg.words.length ? seg.words : C.wordTokens(seg.en).map(function (t) { return { text: t }; });
      var wEls = Array.prototype.slice.call(el.querySelectorAll('.w'));
      var lows = wEls.map(function (wEl, i) {
        return normWord((words[i] && (words[i].text || words[i].word)) || wEl.textContent);
      });
      wEls.forEach(function (wEl, wi) {
        markVocabWord(wEl, vs[lows[wi]]);
        if (M.mode === 'cloze' && isCloze(si, wi, lows[wi]) && !M.revealed[si + ':' + wi]) wEl.classList.add('cz');
      });

      var tags = [];
      /* 保留原始下标：标签与词条高亮都要指到 content.phrases / content.grammar 的真实条目 */
      phrases.map(function (p, i) { return { item: p, idx: i }; })
        .filter(function (x) { return C.levelEnabled(x.item.level); })
        .filter(function (x) { return belongs(x.item, si, seg.en); })
        .forEach(function (x) {
          var p = x.item, pi = x.idx;
          var hit = paintPhrase(wEls, lows, p, pi);
          tags.push('<span class="seg-tag ph-tag" tabindex="0" role="button" data-seg="' + si + '" data-tag="phrases:' + pi +
            '" title="' + esc(p.usage || '') + '">' +
            (hit ? '' : '· ') + '词组 ' + esc(p.phrase) + '</span>');
        });

      grammar.map(function (g, i) { return { item: g, idx: i }; })
        .filter(function (x) { return C.levelEnabled(x.item.level); })
        .filter(function (x) { return belongs(x.item, si, seg.en); })
        .forEach(function (x) {
          var g = x.item, gi = x.idx;
          paintGrammar(wEls, lows, g, gi);
          tags.push('<span class="seg-tag gr-tag" tabindex="0" role="button" data-seg="' + si + '" data-tag="grammar:' + gi +
            '" title="' + esc([g.structure, g.definition].filter(Boolean).join(' · ')) + '">语法 ' +
            esc(g.title || '') + '</span>');
        });

      if (tags.length) {
        var old = el.querySelector('.seg-tags');
        if (old) old.parentNode.removeChild(old);
        var body = el.querySelector('.seg-body');
        var box = document.createElement('div');
        box.className = 'seg-tags';
        box.innerHTML = tags.join('');
        if (body) body.appendChild(box);
      }
    });
  }

  /* 把一句英文切成带 data-wi 的词元，字幕卡和视频字幕共用同一套索引。 */
  function wordsHtml(text) {
    var s = String(text == null ? '' : text), re = /[A-Za-z][A-Za-z'\-]*/g;
    var out = '', last = 0, m, k = 0;
    while ((m = re.exec(s)) !== null) {
      out += esc(s.slice(last, m.index)) + '<span class="w" data-wi="' + k + '">' + esc(m[0]) + '</span>';
      last = m.index + m[0].length; k++;
    }
    return out + esc(s.slice(last));
  }

  /* 点击被挖空的词：揭示而不是查词 */
  function handleWordClick(wEl, si) {
    if (!wEl) return false;
    if (M.mode === 'cloze' && wEl.classList.contains('cz')) {
      var wi = wEl.dataset.wi;
      M.revealed[si + ':' + wi] = true;
      wEl.classList.remove('cz');
      wEl.classList.add('cz-on');
      return true;
    }
    return false;
  }

  /* ---------- 当前句大字幕 ---------- */
  function cueHtml(seg, si) {
    if (!seg) return '';
    if (answersHidden()) {
      return '<span class="cue-blind">' + (M.mode === 'blind' ? '盲听中 · 先抓住声音' : '听写中 · 原文已隐藏') + '</span>';
    }
    if (M.mode === 'zh') return '<span class="cue-zh">' + esc(seg.zh || '（无译文）') + '</span>';
    var tag = '<span class="cue-en"' + (isFinite(si) ? ' data-seg="' + si + '"' : '') + '>';
    var html = tag + wordsHtml(seg.en || '') + '</span>';
    if (M.mode === 'both' && seg.zh) html += '<span class="cue-zh">' + esc(seg.zh) + '</span>';
    return html;
  }

  function cueChapterHtml(seg, si) {
    var find = hook().chapterForSegment;
    var c = find && find(si);
    if (!c || c.end - c.start < 2 || M.mode === 'blind') return cueHtml(seg, si);
    var player = hook().player && hook().player();
    var segs = player && player.segments || [];
    var html = '<span class="cue-chapter">';
    for (var i = c.start; i < c.end; i++) {
      if (!segs[i]) continue;
      html += '<span class="cue-chapter-line' + (i === si ? ' current' : '') + '" data-seg="' + i + '">'
        + cueHtml(segs[i], i) + '</span>';
    }
    return html + '</span>';
  }

  /* 渲染当前句并挂词级 class：字幕卡、视频字幕都走这里。 */
  function renderCue(root, seg, si, unit) {
    if (!root) return '';
    var html = cueChapterHtml(seg, si);
    root.innerHTML = html;
    var player = hook().player && hook().player();
    var segs = player && player.segments || [];
    Array.prototype.forEach.call(root.querySelectorAll('.cue-en'), function (en) {
      var index = parseInt(en.dataset.seg, 10);
      var item = segs[index];
      if (item) annotate(en, index, item.en, unit);
    });
    return html;
  }

  function onSegment(i, seg) {
    M.lastSeg = i;
    var el = document.getElementById('cue');
    if (!el) return;
    if (!seg) { el.innerHTML = ''; return; }
    var unit = hook().unit && hook().unit();
    var html = cueChapterHtml(seg, i);
    if (html !== M.lastCueHtml || M.mode === 'blind') {
      renderCue(el, seg, i, unit);
      M.lastCueHtml = html;
    }
    el.classList.toggle('on', true);
  }

  function clearCue() {
    var el = document.getElementById('cue');
    if (el) el.innerHTML = '';
    M.lastCueHtml = '';
    M.lastSeg = -1;
    M.revealed = {}; M.segRevealed = {};
  }

  /* ---------- 屏内重点词 ---------- */
  function renderVocab(box, unit, onSelect, focusSeg, focusText) {
    if (!box) return;
    if (answersHidden()) {
      box.innerHTML = '';
      box.style.display = 'none';
      return;
    }
    var content = (unit && (unit.resolvedContent || unit.content)) || {};
    var focus = Number(focusSeg);
    var text = String(focusText || '').toLowerCase();
    var tokens = text.match(/[a-z][a-z'\-]*/g) || [];
    var matchesText = function (raw) {
      var parts = wordsOf(raw).map(normWord);
      if (!parts.length) return false;
      for (var p = 0; p <= tokens.length - parts.length; p++) {
        var ok = true;
        for (var j = 0; j < parts.length; j++) {
          var forms = C.wordForms ? C.wordForms(parts[j]) : [parts[j]];
          if (forms.indexOf(tokens[p + j]) < 0) { ok = false; break; }
        }
        if (ok) return true;
      }
      return false;
    };
    var positionOf = function (raw) {
      var parts = wordsOf(raw).map(normWord);
      for (var p = 0; p <= tokens.length - parts.length; p++) {
        var ok = true;
        for (var j = 0; j < parts.length; j++) {
          if (parts[j] !== tokens[p + j]) { ok = false; break; }
        }
        if (ok) return p;
      }
      return 9999;
    };
    var groups = [
      { kind: 'words', items: unitWords(unit), label: function (it) { return it.word; }, candidates: function (it) { return [it.word]; } },
      { kind: 'phrases', items: content.phrases || [], label: function (it) { return it.phrase || it.title; }, candidates: function (it) { return [it.phrase, it.title]; } },
      { kind: 'grammar', items: content.grammar || [], label: function (it) { return it.title || it.structure; }, candidates: function (it) { return [it.title, it.structure].concat(it.examples || []).map(function (e) { return typeof e === 'string' ? e : e.en; }); } }
    ];
    var buckets = { words: [], phrases: [], grammar: [] };
    if (isFinite(focus) && focus >= 0) {
      groups.forEach(function (group) {
        group.items.forEach(function (it, index) {
          var seg = Number(it.seg != null ? it.seg : it.segment);
          var matched = seg === focus || ((!isFinite(seg) || seg < 0) && group.candidates(it).some(matchesText));
          if (!matched) return;
          var label = String(group.label(it) || '').trim();
          if (!label) return;
          var order = Number(it.tokenStart);
          buckets[group.kind].push({ kind: group.kind, item: it, index: index, label: label, order: isFinite(order) ? order : positionOf(label) });
        });
      });
    }
    var list = [], kinds = ['words', 'phrases', 'grammar'];
    while (list.length < 6) {
      var added = false;
      kinds.forEach(function (kind) {
        if (list.length < 6 && buckets[kind].length) { list.push(buckets[kind].shift()); added = true; }
      });
      if (!added) break;
    }
    list.sort(function (a, b) { return a.order - b.order || kinds.indexOf(a.kind) - kinds.indexOf(b.kind); });
    if (!list.length) {
      box.innerHTML = '';
      box.style.display = 'none';
      return;
    }
    box.innerHTML = list.map(function (entry) {
      var normalized = V.normalizeEntry(entry, null);
      var meaning = normalized.meanings[0] || {};
      var plainMean = entry.kind === 'grammar'
        ? [entry.item.structure, entry.item.definition].filter(Boolean).join(' · ')
        : (meaning.pos ? meaning.pos + ' ' : '') + (meaning.meaning || normalized.note || '');
      return '<button type="button" class="vocab-row" data-w="' + V.esc(normalized.title) +
        '" data-kind="' + entry.kind + '" data-vocab-index="' + entry.index + '" title="' + V.esc(plainMean) + '">' +
        V.renderScreen(normalized) + '</button>';
    }).join('');
    box.style.display = 'block';
    box.onclick = function (e) {
      var row = e.target.closest('.vocab-row');
      if (row && onSelect) {
        e.stopPropagation();
        onSelect(row.dataset.w, row.dataset.kind, row);
      }
    };
  }

  /* ---------- 控制项 ---------- */
  function cycleCloze() {
    S().clozeLevel = ((Number(S().clozeLevel) || 2) % 3) + 1;
    C.save();
    hook().rerender && hook().rerender();
    return S().clozeLevel;
  }

  function setSubScale(v) {
    S().subScale = Math.max(0.75, Math.min(1.8, Math.round(v * 100) / 100));
    C.save(); applyChrome();
    return S().subScale;
  }

  function setSubPos(pos) {
    S().subPos = pos === 'below' ? 'below' : 'inside';
    C.save(); applyChrome();
    return S().subPos;
  }

  function togglePauseEach(force) {
    S().pauseEach = typeof force === 'boolean' ? force : !S().pauseEach;
    C.save(); applyPlayback();
    return S().pauseEach;
  }

  function setLoopCount(n) {
    S().loopCount = Math.max(0, Math.min(99, Math.round(Number(n) || 0)));
    C.save(); applyPlayback();
    return S().loopCount;
  }

  function cycleLoopCount() {
    var seq = [1, 2, 3, 5, 0];
    var i = seq.indexOf(Number(S().loopCount));
    return setLoopCount(seq[(i + 1) % seq.length]);
  }

  function toggleScreenVocab(force) {
    S().screenVocab = typeof force === 'boolean' ? force : S().screenVocab === false;
    C.save(); applyChrome();
    return S().screenVocab;
  }

  /* 主题档位与 theme-warm.css 的变量表一一对应：warm（默认）/ paper。
     老版本存下来的 slate / midnight 在这里归一到 warm，不让页面上出现没有变量的档位。 */
  var THEMES = ['warm', 'paper'];
  var THEME_ALIAS = { slate: 'warm', default: 'warm', warm: 'warm', paper: 'paper' };

  function normalizeTheme(name) {
    var key = String(name || '').trim().toLowerCase();
    return THEME_ALIAS[key] || THEMES[0];
  }

  function setTheme(name) {
    S().theme = normalizeTheme(name);
    C.save();
    document.documentElement.setAttribute('data-theme', S().theme);
    return S().theme;
  }

  function nextTheme(name) {
    var list = THEMES;
    var i = list.indexOf(normalizeTheme(name));
    return list[(i + 1) % list.length];
  }

  /* ---------- 字幕悬浮讲解索引 ---------- */
  var ANN = {}, WMAP = Object.create(null), CUR = null, ANN_SEGMENTS = [];

  function annPush(seg, token, entry) {
    var k = seg + ':' + token;
    (ANN[k] || (ANN[k] = [])).push(entry);
  }

  function annotationIndex(unit, segs) {
    ANN = {}; WMAP = Object.create(null); CUR = unit || null; ANN_SEGMENTS = segs || [];
    var c = (unit && (unit.resolvedContent || unit.content)) || {};
    var groups = [
      { kind: 'words', items: C.filterByLevel(unitWords(unit)) },
      { kind: 'phrases', items: C.filterByLevel(c.phrases || []) },
      { kind: 'grammar', items: C.filterByLevel(c.grammar || []) }
    ];
    groups.forEach(function (group) {
      var kind = group.kind;
      group.items.forEach(function (it, i) {
        var seg = Number(it.seg != null ? it.seg : it.segment);
        if (!isFinite(seg) || seg < 0) return;
        var entry = { kind: kind, item: it, index: i, ref: kind + ':' + i };
        if (kind === 'words') {
          var w = normWord(it.word);
          if (w) WMAP[w] = entry;
          /* 词形兜底：hover 到 alternatives / carved 之类也能命中原条目 */
          (C.wordForms ? C.wordForms(it.word) : []).forEach(function (f) {
            if (f && !WMAP[f]) WMAP[f] = entry;
          });
        }
        var a = Number(it.tokenStart), b = Number(it.tokenEnd);
        if (isFinite(a) && isFinite(b) && b > a) {
          for (var t = a; t < b && t < 400; t++) annPush(seg, t, entry);
          return;
        }
        /* 旧教材没有 span：用词形在句内做一次确定性匹配 */
        var en = (segs && segs[seg] && segs[seg].en) || '';
        var toks = C.wordTokens(en).map(normWord);
        var candidates = kind === 'words' ? [it.word]
          : kind === 'phrases' ? [it.phrase]
            : [].concat(it.examples || [], [it.structure, it.title]);
        for (var ci = 0; ci < candidates.length; ci++) {
          var target = kind === 'grammar' ? grammarWords(candidates[ci])
            : wordsOf(candidates[ci]).map(normWord);
          if (!target.length || target.length > toks.length) continue;
          var matched = false;
          for (var s = 0; s <= toks.length - target.length; s++) {
            var ok = true;
            for (var j = 0; j < target.length; j++) {
              if (toks[s + j] !== target[j]) { ok = false; break; }
            }
            if (!ok) continue;
            for (var q = 0; q < target.length; q++) annPush(seg, s + q, entry);
            matched = true;
            break;
          }
          if (matched) break;
        }
      });
    });
    return ANN;
  }

  function lookupAnnotations(seg, wi) {
    return ANN[seg + ':' + wi] || [];
  }

  /* hover 优先词条：命中词表就只看词条，未命中才回退到本句的注解 */
  function explainAt(seg, wi, token) {
    var key = normWord(token);
    if (key) {
      var forms = C.wordForms ? C.wordForms(key) : [key];
      for (var i = 0; i < forms.length; i++) {
        var hit = WMAP[forms[i]];
        if (!hit) continue;
        var segNo = Number(hit.item.seg != null ? hit.item.seg : hit.item.segment);
        return [{ kind: 'words', item: hit.item, index: hit.index, ref: hit.ref, elsewhere: segNo !== seg }];
      }
    }
    return lookupAnnotations(seg, wi);
  }

  function annotationHtml(list, token) {
    if (!list || !list.length) {
      return '<div class="hl-pop-h"><b>' + esc(token || '') + '</b><i class="hl-pop-kind">本课未收录</i></div>' +
        '<div class="hl-pop-b">这个词不在本课重点词表里。可查看本课生词表或左侧词汇列表。</div>';
    }
    return list.slice(0, 3).map(function (a) {
      var seg = Number(a.item && (a.item.seg != null ? a.item.seg : a.item.segment));
      var segment = isFinite(seg) && seg >= 0 ? ANN_SEGMENTS[seg] : null;
      return '<div class="hl-pop-full">' +
        V.renderFull(V.normalizeEntry(a, segment), { alwaysIncludeContext: true }) +
        '</div>';
    }).join('');
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  global.LModes = {
    init: init, list: listModes, get: getMode, def: def, set: setMode,
    decorate: decorate, handleWordClick: handleWordClick,
    onSegment: onSegment, clearCue: clearCue, cueHtml: cueHtml, cueChapterHtml: cueChapterHtml, renderCue: renderCue,
    answersHidden: answersHidden,
    wordsHtml: wordsHtml, annotate: annotate,
    unitWords: unitWords,
    renderVocab: renderVocab, applyChrome: applyChrome, applyPlayback: applyPlayback,
    cycleCloze: cycleCloze, setSubScale: setSubScale, setSubPos: setSubPos,
    togglePauseEach: togglePauseEach, setLoopCount: setLoopCount, cycleLoopCount: cycleLoopCount,
    toggleScreenVocab: toggleScreenVocab, setTheme: setTheme,
    themes: THEMES.slice(), normalizeTheme: normalizeTheme, nextTheme: nextTheme,
    annotationIndex: annotationIndex, lookupAnnotations: lookupAnnotations,
    explainAt: explainAt, annotationHtml: annotationHtml
  };
})(window);
