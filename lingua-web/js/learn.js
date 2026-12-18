/* learn.js — 学习闭环：听写（输出）、跟读回放（输出）、生词本/错题集（巩固）、
   今日台账（承诺）、全文搜索（资产聚合）。零框架、零后端、零 AI，数据全部留在本机。
   依赖：core.js 的统计/错题 API、player.js 的 playRange/录音通道、app.js 的 LApp 窄接口。 */
(function () {
  'use strict';
  var C = window.LCore;
  var V = window.LVocabUI;

  function $(s) { return document.querySelector(s); }
  function A() { return window.LApp; }
  function esc(s) { return A().esc(s); }
  function fmt(t) { return A().fmt(t); }
  function toast(m, ms) { A().toast(m, ms); }
  function ctx() { return A().ctx(); }
  function segList() { var p = ctx().player; return p ? (p.segments || []) : []; }
  function segAttr(v) { var n = parseInt(v, 10); return isFinite(n) ? n : -1; }
  function unitKey() {
    var c = ctx();
    return (c.course && c.unit) ? (c.course.id + '::' + c.unit.id) : '';
  }
  function segIndex(which) {
    var c = ctx(), segs = segList();
    if (!segs.length) return -1;
    var i = which === 'shadow' ? S.shadowSeg : S.dictSeg;
    if (!(i >= 0)) i = c.curSeg >= 0 ? c.curSeg : 0;
    return Math.min(i, segs.length - 1);
  }

  var S = {
    hubTab: 'today',
    vocabQuery: '', vocabOnlyOpen: true,
    mistakeQuery: '', mistakeOnlyOpen: true,
    searchQuery: '', searchResults: [], searchRunning: false, searchToken: 0,
    dictSeg: -1, dictInput: '', dictResult: null, dictHint: false, dictReveal: false,
    dictMaskReveal: null,
    shadowSeg: -1, shadowPhase: '', shadowUrl: '', shadowAt: 0, shadowTimer: null,
    lastT: null, accSec: 0
  };
  var courseCache = {}, indexCache = {};

  /* ================= 播放时长 → 今日统计 ================= */
  function onTime(t, d, rate, playing) {
    if (!playing) { S.lastT = null; return; }
    if (S.lastT != null && t > S.lastT && t - S.lastT < 2) {
      S.accSec += (t - S.lastT) / (rate || 1);   // 倍速下按真实时间计
      if (S.accSec >= 1) {
        var whole = Math.floor(S.accSec);
        S.accSec -= whole; C.addStudy(whole);
      }
    }
    S.lastT = t;
  }

  /* ================= 句子切换 → 听写 / 跟读面板跟随 ================= */
  function onSegment(i) {
    if (!A()) return;
    var tab = A().activeTab(), visible = $('#view-study').classList.contains('on');
    if (tab === 'dictation' && i >= 0) {
      S.dictSeg = i; S.dictInput = ''; S.dictResult = null;
      S.dictHint = false; S.dictReveal = false;
      if (visible) { applyDictMask(); renderDictation($('#panel')); }
    } else if (tab === 'shadow' && i >= 0) {
      if (i !== S.shadowSeg) { S.shadowSeg = i; S.shadowUrl = ''; loadShadowUrl(i); }
      if (visible) renderShadow($('#panel'));
    }
  }

  function onReady() {
    S.dictSeg = -1; S.dictInput = ''; S.dictResult = null; S.dictHint = false; S.dictReveal = false;
    S.dictMaskReveal = null;
    S.shadowSeg = -1; S.shadowUrl = '';
  }

  /* ================= 面板入口 ================= */
  function renderPanel(tab, box) {
    if (tab === 'dictation') {
      var c = ctx();
      if (S.dictSeg < 0) {
        S.dictSeg = c.curSeg >= 0 ? c.curSeg : 0;
        S.dictInput = ''; S.dictResult = null; S.dictHint = false; S.dictReveal = false;
      }
      applyDictMask();
      renderDictation(box);
    } else if (tab === 'shadow') {
      S.dictSeg = -1; leaveDictMask();
      if (!(S.shadowSeg >= 0) || S.shadowSeg >= segList().length) {
        S.shadowSeg = ctx().curSeg >= 0 ? ctx().curSeg : 0;
        loadShadowUrl(S.shadowSeg);
      }
      renderShadow(box);
    }
  }

  function leavePanel() {
    leaveDictMask();
    S.dictReveal = false; S.dictHint = false;
    if (S.shadowTimer) { clearTimeout(S.shadowTimer); S.shadowTimer = null; }
    if (S.shadowPhase === 'recording') {
      var p = ctx().player;
      if (p && p.isRecording && p.isRecording()) p.recordStop();
    }
    S.shadowPhase = '';
  }

  function applyDictMask() {
    var box = $('#seg-list');
    // 听写中原文不进 DOM：只有「看答案」/ 提交后才允许重建出句子。
    var reveal = !!S.dictReveal;
    if (S.dictMaskReveal !== reveal) {
      S.dictMaskReveal = reveal;
      A().renderSegments();
    }
    box.classList.add('m-dict');
    box.classList.toggle('m-dict-reveal', reveal);
    var i = segIndex('dict');
    box.querySelectorAll('.seg.dc-target').forEach(function (el) { el.classList.remove('dc-target'); });
    var el = box.querySelector('.seg[data-i="' + i + '"]');
    if (el) el.classList.add('dc-target');
  }
  function leaveDictMask() {
    S.dictMaskReveal = null;
    var box = $('#seg-list');
    box.classList.remove('m-dict', 'm-dict-reveal');
    box.querySelectorAll('.seg.dc-target').forEach(function (el) { el.classList.remove('dc-target'); });
  }

  /* ================= 听写 ================= */
  function hintPattern(en) {
    return C.wordTokens(en).map(function (w) {
      return w.charAt(0) + new Array(Math.max(2, Math.min(7, w.length))).join('·');
    }).join(' ');
  }

  function renderDictation(box) {
    var segs = segList(), i = segIndex('dict'), seg = segs[i];
    if (!seg) {
      box.innerHTML = '<div class="empty sm">这一课没有字幕时间轴，无法听写。请导入带 LRC/SRT 的教材。</div>';
      return;
    }
    var hist = C.getDictation(unitKey());
    var dots = segs.map(function (_, k) {
      var r = hist[k], cls = r ? (r.score >= 80 ? 'pass' : 'fail') : '';
      if (k === i) cls += ' cur';
      return '<i class="' + cls + '" title="第 ' + (k + 1) + ' 句' + (r ? ' · ' + r.score + '%' : '') + '"></i>';
    }).join('');
    box.innerHTML = '<div class="dc-head"><b>逐句听写</b>'
      + '<span class="muted sm">第 ' + (i + 1) + ' / ' + segs.length + ' 句</span>'
      + '<span class="tag">原文已隐藏</span></div>'
      + '<div class="dc-tools">'
      + '<button class="btn sm primary" data-act="dc-play">▶ 播放本句</button>'
      + '<button class="btn sm" data-act="dc-hint">提示</button>'
      + '<button class="btn sm ghost" data-act="dc-reveal">看答案</button></div>'
      + (S.dictHint ? '<div class="dc-hint">提示：' + esc(seg.zh || hintPattern(seg.en)) + '</div>' : '')
      + '<textarea id="dc-input" class="dc-input" spellcheck="false" placeholder="把听到的英文写在这里；大小写与标点不影响比对。Ctrl/⌘ + Enter 提交。">' + esc(S.dictInput) + '</textarea>'
      + '<div class="dc-tools">'
      + '<button class="btn sm primary" data-act="dc-submit">提交比对</button>'
      + '<button class="btn sm" data-act="dc-next">下一句 →</button>'
      + '<button class="btn sm ghost" data-act="dc-clear">清空</button></div>'
      + (S.dictResult ? resultHtml(S.dictResult) : '')
      + '<div class="dc-dots">' + dots + '</div>'
      + '<p class="muted sm" style="margin-top:10px">错词自动沉淀到「学习台账 → 错题集」，可一键回原文重听。</p>';
  }

  function resultHtml(r) {
    var chips = r.ops.map(function (o) {
      if (o.type === 'ok') return '<span class="dw ok">' + esc(o.expected) + '</span>';
      if (o.type === 'missing') return '<span class="dw missing">' + esc(o.expected) + '<small>漏写</small></span>';
      if (o.type === 'wrong') return '<span class="dw wrong">' + esc(o.expected) + '<small>写成 ' + esc(o.typed) + '</small></span>';
      return '<span class="dw extra">' + esc(o.typed) + '<small>多写</small></span>';
    }).join('');
    return '<div class="dc-result"><div class="dc-score"><b>' + r.accuracy + '%</b> '
      + '正确 ' + r.correct + ' / ' + r.total + ' 词'
      + (r.perfect ? ' · 全对 ✓' : ' · 已沉淀 ' + r.wrongWords.length + ' 个错词') + '</div>'
      + '<div class="dc-diff">' + chips + '</div>'
      + '<div class="hr-sent">原文：' + esc(r.expectedText || '') + '</div></div>';
  }

  function submitDictation() {
    var segs = segList(), i = segIndex('dict'), seg = segs[i];
    if (!seg) return;
    var input = $('#dc-input') ? $('#dc-input').value : S.dictInput;
    S.dictInput = input;
    var r = C.diffWords(seg.en, input);
    r.expectedText = seg.en;
    S.dictResult = r; S.dictReveal = true;
    var c = ctx();
    C.saveDictation(unitKey(), i, { score: r.accuracy, at: Date.now(), wrong: r.wrongWords });
    r.wrongWords.forEach(function (w) {
      C.addMistake(w, {
        typed: input, sentence: seg.en,
        course: c.course ? c.course.id : '', unit: c.unit ? c.unit.id : '', seg: i
      });
    });
    C.bump('dictation');
    toast(r.perfect ? '✓ 全对，下一句继续' : '已比对，错词已进错题集');
    applyDictMask(); renderDictation($('#panel'));
  }

  function dictNext() {
    var segs = segList(), i = segIndex('dict');
    var n = Math.min(i + 1, segs.length - 1);
    S.dictInput = ''; S.dictResult = null; S.dictHint = false; S.dictReveal = false; S.dictSeg = n;
    var p = ctx().player;
    if (p && segs[n]) p.seekTo(segs[n].start);
    applyDictMask(); renderDictation($('#panel'));
  }

  /* ================= 跟读回放 ================= */
  function shadowKey(i) {
    var c = ctx();
    return 'rec:' + (c.course ? c.course.id : 'none') + '/' + (c.unit ? c.unit.id : 'none') + '/' + i;
  }
  function loadShadowUrl(i) {
    var key = shadowKey(i);
    C.loadMediaUrl('idb:' + key).then(function (url) {
      if (S.shadowSeg !== i) return;
      if (S.shadowUrl && S.shadowUrl.indexOf('blob:') === 0) URL.revokeObjectURL(S.shadowUrl);
      S.shadowUrl = url || '';
      if (A().activeTab() === 'shadow' && $('#view-study').classList.contains('on')) renderShadow($('#panel'));
    }).catch(function () { S.shadowUrl = ''; });
  }
  function renderShadow(box) {
    var segs = segList(), i = segIndex('shadow'), seg = segs[i];
    if (!seg) {
      box.innerHTML = '<div class="empty sm">这一课没有字幕时间轴，无法按句跟读。</div>';
      return;
    }
    var at = C.getShadow(shadowKey(i));
    var status = S.shadowPhase === 'listening' ? '正在播放原句，听完后自动开始录音…'
      : S.shadowPhase === 'recording' ? '● 录音中…跟着读一遍，或点「停止录音」'
        : S.shadowPhase === 'saving' ? '正在保存录音…'
          : (S.shadowUrl ? '已保存一份跟读录音（' + new Date(at || Date.now()).toLocaleString() + '），可回放对比。'
            : '还没有这一句的录音。点「开始跟读」：先听原句，再录自己的声音。');
    box.innerHTML = '<div class="dc-head"><b>回声跟读</b><span class="muted sm">第 ' + (i + 1) + ' / ' + segs.length + ' 句</span>'
      + '<span class="tag">只回放 · 不打分</span></div>'
      + '<div class="sh-sent"><div class="en">' + esc(seg.en) + '</div>'
      + (seg.zh ? '<div class="zh">' + esc(seg.zh) + '</div>' : '') + '</div>'
      + '<div class="sh-tools">'
      + '<button class="btn sm" data-act="sh-play">▶ 听原句</button>'
      + '<button class="btn sm primary" data-act="sh-rec">● 开始跟读</button>'
      + '<button class="btn sm" data-act="sh-stop">■ 停止录音</button>'
      + '<button class="btn sm" data-act="sh-mine">▶ 我的录音</button>'
      + '<button class="btn sm" data-act="sh-echo">▶ 回声对比</button>'
      + '<button class="btn sm ghost danger" data-act="sh-clear">清除录音</button></div>'
      + '<div class="sh-status' + (S.shadowPhase === 'recording' ? ' rec' : '') + '">' + esc(status) + '</div>'
      + '<p class="muted sm">录音通过浏览器 MediaRecorder 生成，用独立的 Audio 实例回放，不影响主播放器；'
      + '只保存在本机 IndexedDB，不上传、不做 ASR、不做打分。无麦克风权限时其余功能照常可用。</p>';
  }
  function startShadow() {
    var p = ctx().player, segs = segList(), i = segIndex('shadow');
    if (!segs[i] || S.shadowPhase) return;
    S.shadowPhase = 'listening'; renderShadow($('#panel'));
    var from = p.segStart(i), to = p.segEnd(i);
    p.playRange(from, to, null, function () {
      if (S.shadowPhase !== 'listening') return;
      p.recordStart().then(function () {
        S.shadowPhase = 'recording'; S.shadowAt = Date.now();
        renderShadow($('#panel'));
        var dur = Math.min(15000, Math.max(2200, (to - from) / p.rate * 1000 + 1600));
        S.shadowTimer = setTimeout(stopShadow, dur);
      }).catch(function (e) {
        S.shadowPhase = ''; toast('无法开始录音：' + e.message, 4200);
        renderShadow($('#panel'));
      });
    });
  }
  function stopShadow() {
    if (S.shadowTimer) { clearTimeout(S.shadowTimer); S.shadowTimer = null; }
    if (S.shadowPhase !== 'recording') return;
    S.shadowPhase = 'saving'; renderShadow($('#panel'));
    var i = S.shadowSeg >= 0 ? S.shadowSeg : segIndex('shadow');
    var key = shadowKey(i);
    ctx().player.recordStop().then(function (blob) {
      S.shadowPhase = '';
      if (!blob) { renderShadow($('#panel')); return; }
      return C.saveMedia(key, blob).then(function () {
        if (S.shadowUrl && S.shadowUrl.indexOf('blob:') === 0) URL.revokeObjectURL(S.shadowUrl);
        S.shadowUrl = URL.createObjectURL(blob);
        C.markShadow(key); C.bump('shadow');
        toast('跟读已保存，可回放或做回声对比');
        renderShadow($('#panel'));
      });
    }).catch(function (e) {
      S.shadowPhase = ''; toast('保存录音失败：' + e.message, 4200); renderShadow($('#panel'));
    });
  }

  /* ================= 学习台账 ================= */
  function openHub() {
    A().showView('hub');
    renderHub();
    // 课程标题缓存补齐后刷新来源标签；若用户正在输入，不重建面板以免丢值
    ensureCourses().then(function () {
      if (!$('#view-hub').classList.contains('on')) return;
      var ae = document.activeElement;
      if (ae && ae.closest && ae.closest('#hub-panel') && /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName)) return;
      renderHub();
    });
  }
  function renderHub() {
    $('#hub-tabs').querySelectorAll('.tab').forEach(function (b) {
      b.classList.toggle('on', b.dataset.hub === S.hubTab);
    });
    if (S.hubTab === 'today') renderToday();
    else if (S.hubTab === 'plan' && window.LPlanUI) window.LPlanUI.renderPlan($('#hub-panel'));
    else if (S.hubTab === 'vocab') renderVocab();
    else if (S.hubTab === 'mistakes') renderMistakes();
    else if (S.hubTab === 'search') renderSearch();
    else if (!(window.LCollections && window.LCollections.renderHubTab(S.hubTab, $('#hub-panel')))) renderSearch();
  }

  function statCard(k, v, extra, ok) {
    return '<div class="stat-card' + (ok ? ' ok' : '') + '"><div class="k">' + esc(k) + '</div>'
      + '<div class="v">' + esc(v) + (extra ? '<small>' + esc(extra) + '</small>' : '') + '</div></div>';
  }
  function renderToday() {
    var st = C.statsSummary(), box = $('#hub-panel');
    var pct = Math.min(100, Math.round(st.today.seconds / (st.goal * 60) * 100));
    var grid = (window.LPlanUI && window.LPlanUI.gridHtml) ? window.LPlanUI.gridHtml() : '';
    box.innerHTML = '<div class="stat-grid">'
      + statCard('今日时长', fmt(st.today.seconds), '分:秒', st.reached)
      + statCard('连续天数', String(st.streak), '天', st.streak > 0)
      + statCard('完成课数', String(st.done), '课')
      + statCard('待复习错词', String(st.openMistakes), '个')
      + statCard('生词本', String(st.vocab), '词') + '</div>'
      + '<div class="goal-row"><span>今日目标</span>'
      + '<input id="goal-input" class="input" type="number" min="1" max="240" value="' + st.goal + '">'
      + '<span>分钟</span><div class="bar"><i style="width:' + pct + '%"></i></div>'
      + '<span>' + pct + '%' + (st.reached ? ' · 已达标 ✓' : '') + '</span></div>'
      + '<div class="hub-sec">学习记录</div>' + grid
      + '<div class="hub-sec">今日练习明细</div><div class="mini-grid">'
      + '<div class="mini"><b>' + (st.today.dictation || 0) + '</b>听写句</div>'
      + '<div class="mini"><b>' + (st.today.shadow || 0) + '</b>跟读次</div>'
      + '<div class="mini"><b>' + (st.today.vocab || 0) + '</b>新增生词</div>'
      + '<div class="mini"><b>' + (st.today.units || 0) + '</b>完成课</div></div>';
  }

  function sourceLabel(cid, uid, seg) {
    var c = courseCache[cid];
    var title = c ? c.title : (cid || '已移除的课程');
    var u = c && (c.units || []).filter(function (x) { return x.id === uid; })[0];
    return esc(title) + (u ? ' · ' + esc(u.title) : '')
      + (segAttr(seg) >= 0 ? ' · 句 ' + (segAttr(seg) + 1) : '');
  }

  function savedContext(value) {
    if (typeof value === 'string') return { en: value, zh: '' };
    return value && typeof value === 'object' ? value : null;
  }

  function vocabCardHtml(x, index) {
    var detail = V.renderFull(V.normalizeEntry({ kind: x.kind || 'words', item: x, index: index }, savedContext(x.context)));
    return '<div class="vocab-card' + (x.mastered ? ' done' : '') + '" data-vocab-kind="' + esc(x.kind || 'words') + '" data-vocab-index="' + index + '">' +
      detail + '<div class="hr-meta">来源：' + sourceLabel(x.course, x.unit, x.seg) + '</div>' +
      '<div class="hr-actions">' +
      '<button class="btn xs primary" data-act="jump" data-cid="' + esc(x.course || '') + '" data-uid="' + esc(x.unit || '') + '" data-seg="' + segAttr(x.seg) + '">回原文</button>' +
      '<button class="btn xs" data-act="vmaster" data-i="' + index + '">' + (x.mastered ? '重新复习' : '标记掌握') + '</button>' +
      '<button class="btn xs ghost danger" data-act="vdel" data-i="' + index + '">移除</button></div></div>';
  }

  function savedVocabAction(target) {
    var pronunciation = target.closest('[data-speak]');
    if (pronunciation) {
      if (window.speechSynthesis && window.SpeechSynthesisUtterance) {
        try {
          var utterance = new SpeechSynthesisUtterance(pronunciation.dataset.speak);
          utterance.lang = pronunciation.dataset.accent || 'en-US';
          utterance.onerror = function () { toast('朗读失败，请重试'); };
          window.speechSynthesis.cancel();
          window.speechSynthesis.speak(utterance);
        } catch (e) {
          toast('朗读失败，请重试');
        }
      } else {
        toast('当前浏览器不支持朗读');
      }
      return true;
    }
    var action = target.closest('[data-vocab-action]');
    if (!action) return false;
    if (action.dataset.vocabAction === 'add') {
      toast('已在生词本');
      return true;
    }
    if (action.dataset.vocabAction === 'copy') {
      var title = action.dataset.vocabTitle || action.textContent;
      if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
        toast('当前浏览器不支持复制，请手动复制');
        return true;
      }
      try {
        Promise.resolve(navigator.clipboard.writeText(title)).then(function () {
          toast('已复制');
        }).catch(function () {
          toast('复制失败，请手动复制');
        });
      } catch (e) {
        toast('复制失败，请手动复制');
      }
      return true;
    }
    return false;
  }

  function renderVocab() {
    $('#hub-panel').innerHTML = '<div class="hub-tools">'
      + '<input id="vocab-q" class="input" placeholder="筛选单词或释义" value="' + esc(S.vocabQuery) + '">'
      + '<label><input type="checkbox" id="v-only"' + (S.vocabOnlyOpen ? ' checked' : '') + '> 只看未掌握</label>'
      + '<span class="muted sm">共 ' + (C.state().vocab || []).length + ' 词</span></div>'
      + '<div id="hub-list"></div>';
    renderVocabList();
  }
  function renderVocabList() {
    var el = $('#hub-list'); if (!el) return;
    var v = C.state().vocab || [], q = S.vocabQuery.trim().toLowerCase();
    var rows = v.map(function (x, i) { return { x: x, i: i }; }).filter(function (o) {
      if (S.vocabOnlyOpen && o.x.mastered) return false;
      return !q || (String(o.x.word) + ' ' + String(o.x.meaning || '')).toLowerCase().indexOf(q) >= 0;
    });
    el.innerHTML = rows.length ? '<div class="hub-list">' + rows.map(function (o) {
      return vocabCardHtml(o.x, o.i);
    }).join('') + '</div>' : '<div class="empty sm">没有匹配的生词。在学习页点字幕中的单词，或在「生词」面板点「+ 生词本」即可添加。</div>';
  }

  /* 学习页内直接弹出生词本，不切到台账视图 */
  function vocabHtmlForModal() {
    var n = (C.state().vocab || []).length;
    return '<div class="hub-tools">'
      + '<input id="vocab-modal-q" class="input" placeholder="筛选单词或释义">'
      + '<label><input type="checkbox" id="vocab-modal-only"> 只看未掌握</label>'
      + '<span class="muted sm">共 ' + n + ' 词</span></div>'
      + '<div id="vocab-modal-list"></div>';
  }

  function bindVocabModal(root) {
    var list = root.querySelector('#vocab-modal-list');
    var qEl = root.querySelector('#vocab-modal-q');
    var onlyEl = root.querySelector('#vocab-modal-only');
    if (!list || !qEl || !onlyEl) return;
    function paint() {
      var v = C.state().vocab || [], q = qEl.value.trim().toLowerCase();
      var rows = v.map(function (x, i) { return { x: x, i: i }; }).filter(function (o) {
        if (onlyEl.checked && o.x.mastered) return false;
        return !q || (String(o.x.word) + ' ' + String(o.x.meaning || '')).toLowerCase().indexOf(q) >= 0;
      });
      list.innerHTML = rows.length ? '<div class="hub-list">' + rows.map(function (o) {
        return vocabCardHtml(o.x, o.i);
      }).join('') + '</div>' : '<div class="empty sm">生词本里还没有匹配的词。</div>';
    }
    qEl.oninput = paint;
    onlyEl.onchange = paint;
    list.onclick = function (e) {
      if (savedVocabAction(e.target)) return;
      var b = e.target.closest('[data-act]'); if (!b) return;
      var v = C.state().vocab || [], i = parseInt(b.dataset.i, 10);
      if (b.dataset.act === 'jump') {
        if (!b.dataset.cid) { toast('这条生词没有关联课程'); return; }
        var modal = document.querySelector('#modal');
        if (modal) modal.classList.remove('show');
        A().goTo(b.dataset.cid, b.dataset.uid, segAttr(b.dataset.seg));
      } else if (b.dataset.act === 'vmaster' && v[i]) {
        v[i].mastered = !v[i].mastered; C.save(); paint();
      } else if (b.dataset.act === 'vdel' && v[i]) {
        v.splice(i, 1); C.save(); paint();
      }
    };
    paint();
  }

  function renderMistakes() {
    var all = C.state().mistakes || [];
    var open = all.filter(function (m) { return !m.mastered; }).length;
    $('#hub-panel').innerHTML = '<div class="hub-tools">'
      + '<input id="mist-q" class="input" placeholder="筛选错词或原句" value="' + esc(S.mistakeQuery) + '">'
      + '<label><input type="checkbox" id="m-only"' + (S.mistakeOnlyOpen ? ' checked' : '') + '> 只看未掌握</label>'
      + '<span class="muted sm">待复习 ' + open + ' 个</span>'
      + '<button class="btn sm ghost" data-act="mclear">清空已掌握</button></div>'
      + '<div id="hub-list"></div>';
    renderMistakeList();
  }
  function renderMistakeList() {
    var el = $('#hub-list'); if (!el) return;
    var all = C.state().mistakes || [], q = S.mistakeQuery.trim().toLowerCase();
    var rows = all.map(function (x, i) { return { x: x, i: i }; }).filter(function (o) {
      if (S.mistakeOnlyOpen && o.x.mastered) return false;
      return !q || (String(o.x.word) + ' ' + String(o.x.typed || '') + ' ' + String(o.x.sentence || '')).toLowerCase().indexOf(q) >= 0;
    });
    el.innerHTML = rows.length ? '<div class="hub-list">' + rows.map(function (o) {
      var x = o.x;
      return '<div class="hub-row' + (x.mastered ? ' done' : '') + '">'
        + '<div class="hr-top"><span class="hr-word">' + esc(x.word) + '</span>'
        + '<span class="tag bad">错 ' + (x.count || 1) + ' 次</span>'
        + (x.mastered ? '<span class="tag ok">已掌握</span>' : '') + '</div>'
        + (x.typed ? '<div class="hr-meta">你写的是：' + esc(x.typed) + '</div>' : '')
        + (x.sentence ? '<div class="hr-sent">' + esc(x.sentence) + '</div>' : '')
        + '<div class="hr-meta">来源：' + sourceLabel(x.course, x.unit, x.seg) + '</div>'
        + '<div class="hr-actions">'
        + '<button class="btn xs primary" data-act="jump" data-cid="' + esc(x.course || '') + '" data-uid="' + esc(x.unit || '') + '" data-seg="' + segAttr(x.seg) + '">回原文重听</button>'
        + '<button class="btn xs" data-act="mmaster" data-i="' + o.i + '">' + (x.mastered ? '重新复习' : '标记掌握') + '</button>'
        + '<button class="btn xs ghost danger" data-act="mdel" data-i="' + o.i + '">删除</button></div></div>';
    }).join('') + '</div>' : '<div class="empty sm">错题集是空的。去学习页「听写」写错几个词，它们会自动沉淀到这里。</div>';
  }

  /* ---------- 全文搜索：笔记 / 生词 / 错词 / 字幕 / 课文标题 ---------- */
  function fetchText(url) {
    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctrl) ctrl.abort(); }, 6000);
    return fetch(url, { credentials: 'same-origin', signal: ctrl ? ctrl.signal : undefined })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.text(); })
      .finally(function () { clearTimeout(timer); });
  }
  function ensureCourses() {
    return C.listCourses().then(function (ids) {
      return Promise.all(ids.map(function (id) {
        if (courseCache[id]) return Promise.resolve();
        return C.getCourse(id).then(function (rec) {
          if (!rec) return;
          var c = (rec.bound && rec.boundPkg) ? rec.boundPkg : C.normalizePackage(rec.pkg, rec.base || location.href);
          c.id = c.id || id;
          courseCache[id] = c;
        }).catch(function () {});
      }));
    }).catch(function () { return null; });
  }
  function unitSegments(cid, u, force) {
    var key = 'idx:' + cid + '/' + u.id;
    return (force ? Promise.resolve('') : C.loadMediaText('idb:' + key)).then(function (txt) {
      if (txt) {
        try { var cached = JSON.parse(txt); if (cached && cached.length) return cached; } catch (e) {}
      }
      var t = C.getSubTracks(u)[0];
      if (!t) return [];
      if (t.segments && t.segments.length) return t.segments;
      if (!t.lrc) return [];
      if (t.lrc.indexOf('http') === 0 && navigator.onLine === false) return [];
      var p = t.lrc.indexOf('idb:') === 0 ? C.loadMediaText(t.lrc) : fetchText(t.lrc);
      return p.then(function (text) {
        var segs = C.toSegments(C.parseSubtitle(text, t.lrc));
        if (segs.length) C.saveMedia(key, new Blob([JSON.stringify(segs)], { type: 'application/json' }));
        return segs;
      }).catch(function () { return []; });
    }).catch(function () { return []; });
  }
  function batch(jobs, n) {
    var out = new Array(jobs.length), cursor = 0, runners = [], k;
    function worker() {
      if (cursor >= jobs.length) return Promise.resolve();
      var i = cursor++;
      return jobs[i]().then(function (v) { out[i] = v; return worker(); })
        .catch(function () { out[i] = null; return worker(); });
    }
    for (k = 0; k < Math.min(n, jobs.length); k++) runners.push(worker());
    return Promise.all(runners).then(function () { return out; });
  }
  function courseIndex(cid, force) {
    if (indexCache[cid] && !force) return Promise.resolve(indexCache[cid]);
    var c = courseCache[cid];
    if (!c) return Promise.resolve(null);
    var jobs = (c.units || []).map(function (u) {
      return function () {
        var ready = u.lazy && window.LSync && window.LSync.ensureEpisode
          ? window.LSync.ensureEpisode(c, u).catch(function () { return u; })
          : Promise.resolve(u);
        return ready.then(function () {
          return unitSegments(cid, u, force);
        }).then(function (segs) { return { u: u, segs: segs }; });
      };
    });
    return batch(jobs, 5).then(function (rows) {
      var idx = { course: c, rows: rows.filter(Boolean) };
      indexCache[cid] = idx;
      return idx;
    });
  }
  function buildIndexes(force) {
    var ids = Object.keys(courseCache), i = 0;
    function next() {
      if (i >= ids.length) return Promise.resolve();
      return courseIndex(ids[i++], force).then(next);
    }
    return next();
  }
  function snippet(text, q) {
    var s = String(text || ''), low = s.toLowerCase(), at = low.indexOf(q);
    if (at < 0) return esc(s.slice(0, 140));
    var from = Math.max(0, at - 45), to = Math.min(s.length, at + q.length + 75);
    return esc((from ? '…' : '') + s.slice(from, at))
      + '<mark>' + esc(s.slice(at, at + q.length)) + '</mark>'
      + esc(s.slice(at + q.length, to) + (to < s.length ? '…' : ''));
  }
  function collectResults(q) {
    var res = [];
    function push(kind, cid, uid, seg, text) {
      if (String(text || '').toLowerCase().indexOf(q) < 0) return;
      if (res.length >= 80) return;
      res.push({ kind: kind, cid: cid, uid: uid, seg: seg, text: String(text) });
    }
    Object.keys(C.state().units || {}).forEach(function (k) {
      var parts = k.split('::'), cid = parts[0], uid = parts.slice(1).join('::');
      var notes = (C.state().units[k] || {}).notes || {};
      Object.keys(notes).forEach(function (nk) {
        push('笔记', cid, uid, parseInt(nk.slice(1), 10), notes[nk]);
      });
    });
    (C.state().vocab || []).forEach(function (v) {
      push('生词', v.course, v.unit, v.seg, v.word + ' ' + (v.meaning || ''));
    });
    (C.state().mistakes || []).forEach(function (m) {
      push('错词', m.course, m.unit, m.seg, m.word + ' ' + (m.typed || '') + ' ' + (m.sentence || ''));
    });
    Object.keys(indexCache).forEach(function (cid) {
      var idx = indexCache[cid];
      if (!idx) return;
      push('课程', cid, (idx.rows[0] || {}).u ? idx.rows[0].u.id : '', -1, idx.course.title || '');
      idx.rows.forEach(function (row) {
        push('课文', cid, row.u.id, -1, row.u.title || '');
        (row.segs || []).forEach(function (s, i) {
          push('字幕', cid, row.u.id, i, (s.en || '') + ' ' + (s.zh || ''));
        });
      });
    });
    return res;
  }
  function renderSearch() {
    $('#hub-panel').innerHTML = '<div class="hub-tools">'
      + '<input id="search-q" class="input" placeholder="搜单词、句子、笔记…（回车搜索）" value="' + esc(S.searchQuery) + '">'
      + '<button class="btn sm primary" data-act="s-go">搜索</button>'
      + '<button class="btn sm ghost" data-act="s-rebuild">重建字幕索引</button></div>'
      + '<p class="muted sm">范围：全部课程的笔记、生词、错词、课文标题与字幕。字幕索引首次建立后缓存在本机，之后可离线搜索。</p>'
      + '<div id="search-out"></div>';
    renderSearchResults();
  }
  function renderSearchResults() {
    var out = $('#search-out'); if (!out) return;
    var q = S.searchQuery.trim().toLowerCase();
    if (!q) { out.innerHTML = '<div class="empty sm">输入关键词，回车或点「搜索」。</div>'; return; }
    if (S.searchRunning) { out.innerHTML = '<div class="loading">正在建立字幕索引并搜索…</div>'; return; }
    if (!S.searchResults.length) { out.innerHTML = '<div class="empty sm">没有找到「' + esc(S.searchQuery.trim()) + '」。</div>'; return; }
    out.innerHTML = '<div class="hub-sec">找到 ' + S.searchResults.length + ' 条</div><div class="hub-list">'
      + S.searchResults.map(function (r) {
        return '<div class="hub-row"><div class="hr-top"><span class="res-kind">' + esc(r.kind) + '</span>'
          + '<span class="tag">' + sourceLabel(r.cid, r.uid, r.seg) + '</span></div>'
          + '<div class="hr-snippet">' + snippet(r.text, q) + '</div>'
          + '<div class="hr-actions"><button class="btn xs primary" data-act="jump"'
          + ' data-cid="' + esc(r.cid || '') + '" data-uid="' + esc(r.uid || '') + '"'
          + ' data-seg="' + segAttr(r.seg) + '">回原文</button></div></div>';
      }).join('') + '</div>';
  }
  function runSearch(force) {
    var q = S.searchQuery.trim().toLowerCase();
    if (!q) { S.searchResults = []; renderSearchResults(); return Promise.resolve(S.searchResults); }
    S.searchRunning = true;
    var token = ++S.searchToken;
    renderSearchResults();
    return ensureCourses().then(function () {
      if (force) indexCache = {};
      return buildIndexes(!!force);
    }).then(function () {
      if (token !== S.searchToken) return S.searchResults;
      S.searchResults = collectResults(q);
      S.searchRunning = false;
      renderSearchResults();
      return S.searchResults;
    }).catch(function () {
      if (token !== S.searchToken) return S.searchResults;
      S.searchRunning = false;
      S.searchResults = collectResults(q);     // 索引失败时仍能搜笔记 / 生词 / 错词
      renderSearchResults();
      return S.searchResults;
    });
  }

  /* ================= 事件 ================= */
  function onPanelClick(e) {
    var b = e.target.closest('[data-act]'); if (!b) return;
    var act = b.dataset.act, p = ctx().player, segs = segList();
    if (act.indexOf('dc-') === 0) {
      var i = segIndex('dict');
      if (act === 'dc-play' && segs[i]) p.playRange(p.segStart(i), p.segEnd(i));
      else if (act === 'dc-hint') { S.dictHint = true; renderDictation($('#panel')); }
      else if (act === 'dc-reveal') { S.dictReveal = true; applyDictMask(); renderDictation($('#panel')); }
      else if (act === 'dc-submit') submitDictation();
      else if (act === 'dc-next') dictNext();
      else if (act === 'dc-clear') {
        S.dictInput = ''; S.dictResult = null; S.dictHint = false; S.dictReveal = false;
        applyDictMask(); renderDictation($('#panel'));
      }
      return;
    }
    if (act.indexOf('sh-') === 0) {
      var j = segIndex('shadow');
      if (act === 'sh-play' && segs[j]) p.playRange(p.segStart(j), p.segEnd(j));
      else if (act === 'sh-rec') startShadow();
      else if (act === 'sh-stop') stopShadow();
      else if (act === 'sh-mine') { if (S.shadowUrl) p.playBlob(S.shadowUrl); else toast('这一句还没有录音'); }
      else if (act === 'sh-echo' && segs[j]) {
        if (!S.shadowUrl) toast('还没有录音，先点「开始跟读」');
        p.playRange(p.segStart(j), p.segEnd(j), S.shadowUrl);
      } else if (act === 'sh-clear') {
        C.deleteMedia(shadowKey(j)).then(function () {
          if (S.shadowUrl && S.shadowUrl.indexOf('blob:') === 0) URL.revokeObjectURL(S.shadowUrl);
          S.shadowUrl = ''; toast('已清除这一句的录音'); renderShadow($('#panel'));
        }).catch(function () { toast('清除失败'); });
      }
    }
  }
  function onPanelInput(e) {
    if (e.target.id === 'dc-input') S.dictInput = e.target.value;
  }
  function onPanelKeydown(e) {
    if (e.target.id === 'dc-input' && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault(); submitDictation();
    }
  }
  function onHubTabClick(e) {
    var b = e.target.closest('[data-hub]'); if (!b) return;
    S.hubTab = b.dataset.hub; renderHub();
  }
  function onHubClick(e) {
    if (window.LPlanUI && window.LPlanUI.onClick(e.target)) return;
    if (savedVocabAction(e.target)) return;
    var b = e.target.closest('[data-act]'); if (!b) return;
    var act = b.dataset.act, i = parseInt(b.dataset.i, 10), v = C.state().vocab, m = C.state().mistakes;
    if (act === 'jump') {
      var cid = b.dataset.cid, uid = b.dataset.uid, seg = parseInt(b.dataset.seg, 10);
      if (!cid) { toast('这条结果没有关联课程'); return; }
      A().goTo(cid, uid, isFinite(seg) && seg >= 0 ? seg : undefined)
        .then(function () { toast('已回跳到原文'); });
    } else if (act === 'vmaster' && v[i]) {
      v[i].mastered = !v[i].mastered; C.save(); renderVocabList();
    } else if (act === 'vdel' && v[i]) {
      v.splice(i, 1); C.save(); renderVocab();
    } else if (act === 'mmaster' && m[i]) {
      m[i].mastered = !m[i].mastered; C.save(); renderMistakes();
    } else if (act === 'mdel' && m[i]) {
      m.splice(i, 1); C.save(); renderMistakes();
    } else if (act === 'mclear') {
      C.clearMasteredMistakes(); renderMistakes(); toast('已清空已掌握错词');
    } else if (act === 's-go') {
      var q = $('#search-q'); S.searchQuery = q ? q.value : S.searchQuery;
      S.searchResults = []; runSearch(false);
    } else if (act === 's-rebuild') {
      var q2 = $('#search-q'); S.searchQuery = q2 ? q2.value : S.searchQuery;
      S.searchResults = []; runSearch(true);
    }
  }
  function onHubChange(e) {
    if (window.LPlanUI && window.LPlanUI.onInput(e.target)) { return; }
    if (e.target.id === 'goal-input') { C.setGoal(e.target.value); renderToday(); toast('今日目标已更新'); }
    else if (e.target.id === 'v-only') { S.vocabOnlyOpen = e.target.checked; renderVocabList(); }
    else if (e.target.id === 'm-only') { S.mistakeOnlyOpen = e.target.checked; renderMistakeList(); }
  }
  function onHubInput(e) {
    if (e.target.id === 'vocab-q') { S.vocabQuery = e.target.value; renderVocabList(); }
    else if (e.target.id === 'mist-q') { S.mistakeQuery = e.target.value; renderMistakeList(); }
    else if (e.target.id === 'search-q') S.searchQuery = e.target.value;
    // 边输入边落盘，避免面板重绘导致 change 事件丢失
    else if (e.target.id === 'goal-input') C.setGoal(e.target.value);
  }
  function onHubKeydown(e) {
    if (e.target.id === 'search-q' && e.key === 'Enter') {
      e.preventDefault(); S.searchQuery = e.target.value; S.searchResults = []; runSearch(false);
    }
  }

  function init() {
    var panel = $('#panel');
    panel.addEventListener('click', onPanelClick);
    panel.addEventListener('input', onPanelInput);
    panel.addEventListener('keydown', onPanelKeydown);
    var hub = $('#hub-panel');
    hub.addEventListener('click', onHubClick);
    hub.addEventListener('change', onHubChange);
    hub.addEventListener('input', onHubInput);
    hub.addEventListener('keydown', onHubKeydown);
    $('#hub-tabs').addEventListener('click', onHubTabClick);
    window.addEventListener('beforeunload', function () { C.save(); });
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') C.save();
    });
    ensureCourses();
  }

  window.LLearn = {
    onTime: onTime, onSegment: onSegment, onReady: onReady,
    renderPanel: renderPanel, leavePanel: leavePanel, openHub: openHub,
    // 听写未揭晓答案时，字幕列表与大字幕都不应包含原文
    answersHidden: function () { return !S.dictReveal; },
    renderHub: renderHub, sourceLabel: sourceLabel,
    vocabHtmlForModal: vocabHtmlForModal, bindVocabModal: bindVocabModal,
    search: function (query, force) { S.searchQuery = String(query || ''); return runSearch(!!force); }
  };
  document.addEventListener('DOMContentLoaded', init);
})();
