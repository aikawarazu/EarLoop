/* study-ui.js — 全屏工作台外壳、左侧抽屉、当前句卡片、悬浮讲解弹层 */
(function (global) {
  'use strict';
  var HOOK = null, curPop = null, curAnchor = null;
  var V = global.LVocabUI;
  var C = global.LCore;

  function $(s, r) { return (r || document).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function speak(title, accent) {
    if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
      if (HOOK && HOOK.toast) HOOK.toast('当前浏览器不支持朗读');
      return;
    }
    try {
      var utterance = new SpeechSynthesisUtterance(title);
      utterance.lang = accent || 'en-US';
      utterance.onerror = function () {
        if (HOOK && HOOK.toast) HOOK.toast('朗读失败，请重试');
      };
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utterance);
    } catch (e) {
      if (HOOK && HOOK.toast) HOOK.toast('朗读失败，请重试');
    }
  }

  function copyTitle(title) {
    if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
      if (HOOK && HOOK.toast) HOOK.toast('当前浏览器不支持复制，请手动复制');
      return;
    }
    try {
      Promise.resolve(navigator.clipboard.writeText(title)).then(function () {
        if (HOOK && HOOK.toast) HOOK.toast('已复制');
      }).catch(function () {
        if (HOOK && HOOK.toast) HOOK.toast('复制失败，请手动复制');
      });
    } catch (e) {
      if (HOOK && HOOK.toast) HOOK.toast('复制失败，请手动复制');
    }
  }

  function actionContext(target) {
    var detail = target.closest('[data-vocab-kind]');
    return { kind: detail && detail.dataset.vocabKind || 'words', anchor: detail || null };
  }

  function performVocabAction(target) {
    var examplePlay = target.closest('[data-play-seg]');
    if (examplePlay) {
      var seg = Number(examplePlay.dataset.playSeg);
      if (HOOK && HOOK.playSeg && isFinite(seg) && seg >= 0) {
        closePopover(0);
        HOOK.playSeg(seg);
      }
      return true;
    }
    var pronunciation = target.closest('[data-speak]');
    if (pronunciation) {
      speak(pronunciation.dataset.speak, pronunciation.dataset.accent);
      return true;
    }
    var action = target.closest('[data-vocab-action]');
    if (action && action.dataset.vocabAction === 'add') {
      var context = actionContext(target);
      if (HOOK && HOOK.addWord) HOOK.addWord(action.dataset.vocabTitle || action.textContent, context.kind, context.anchor);
      return true;
    }
    if (action && action.dataset.vocabAction === 'copy') {
      copyTitle(action.dataset.vocabTitle || action.textContent);
      return true;
    }
    var legacy = target.closest('[data-addword]');
    if (legacy) {
      var legacyContext = actionContext(target);
      if (HOOK && HOOK.addWord) HOOK.addWord(legacy.dataset.addword, legacyContext.kind, legacyContext.anchor);
      return true;
    }
    return false;
  }

  function setView(on) {
    document.body.classList.toggle('study-active', !!on);
  }

  function drawerContent(unit) {
    var raw = unit && (unit.resolvedContent || unit.content) || {};
    var words = global.LModes ? global.LModes.unitWords(unit) : (raw.words || []);
    return {
      words: C.filterByLevel(words),
      phrases: C.filterByLevel(raw.phrases || []),
      grammar: C.filterByLevel(raw.grammar || [])
    };
  }

  function vocabTabsHtml(counts) {
    var tabs = [
      { id: 'all', label: '全部', count: counts.all },
      { id: 'words', label: '词汇', count: counts.words },
      { id: 'phrases', label: '表达', count: counts.phrases },
      { id: 'other', label: '其他', count: counts.other }
    ];
    return '<div class="vocab-tabs" role="tablist" aria-label="语言点分类">' + tabs.map(function (tab, index) {
      return '<button type="button" role="tab" data-vocab-tab="' + tab.id + '"' +
        (index === 0 ? ' class="on" aria-selected="true"' : ' aria-selected="false"') + '>' +
        tab.label + ' <span>' + tab.count + '</span></button>';
    }).join('') + '</div>';
  }

  function vocabCardsHtml(content, unit) {
    var player = HOOK && HOOK.player && HOOK.player();
    var segments = player && player.segments || [];
    return ['words', 'phrases', 'grammar'].map(function (kind) {
      return (content[kind] || []).map(function (item, index) {
        var seg = Number(item.seg != null ? item.seg : item.segment);
        var context = isFinite(seg) && seg >= 0 ? segments[seg] : null;
        var entry = V.normalizeEntry({ kind: kind, item: item, index: index }, context);
        return '<div class="vocab-card" data-vocab-kind="' + esc(kind) +
          '" data-vocab-index="' + esc(index) + '" data-vocab-title="' + esc(entry.title) +
          '">' + V.renderRow(entry) + '</div>';
      }).join('');
    }).join('');
  }

  function openVocabCard(card, unit) {
    if (!card || !HOOK || !HOOK.openWord) return;
    var title = card.dataset.vocabTitle;
    if (!title && card.querySelector) {
      var heading = card.querySelector('.vw-title');
      title = heading && heading.textContent;
    }
    if (title) HOOK.openWord(title, unit, card.dataset.vocabKind, card);
  }

  function drawer(kind) {
    var box = $('#study-drawer');
    if (!box) return;
    // 目录和生词本不再先塞一屏说明再让人点第二次：直接弹窗，留在当前页。
    if (kind === 'catalog' && HOOK && HOOK.openCatalog) {
      drawer(null); HOOK.openCatalog(); return;
    }
    if (kind === 'vocab' && HOOK && (HOOK.openVocabModal || HOOK.openHubVocab)) {
      drawer(null);
      if (HOOK.openVocabModal) HOOK.openVocabModal(); else HOOK.openHubVocab();
      return;
    }
    if (!kind || (box.dataset.kind === kind && !box.hidden)) {
      box.hidden = true; box.innerHTML = '';
      box.removeAttribute('data-kind');
      $$('.rail-btn').forEach(function (b) { b.classList.remove('on'); });
      return;
    }
    $$('.rail-btn').forEach(function (b) { b.classList.toggle('on', b.dataset.drawer === kind); });
    box.dataset.kind = kind;
    box.hidden = false;
    var title = { words: '语言点', phrases: '语言点', grammar: '语言点',
                  notes: '本课笔记', vocab: '生词本', catalog: '目录' }[kind] || kind;
    var body = '';
    var unit = HOOK && HOOK.unit && HOOK.unit();
    var content = unit && (unit.resolvedContent || unit.content);
    var vocabulary = kind === 'words' || kind === 'phrases' || kind === 'grammar';
    var drawerVocab = vocabulary ? drawerContent(unit) : null;
    var counts = drawerVocab ? V.counts(drawerVocab) : null;
    if (kind === 'notes' && HOOK) {
      body = '<div class="note-editor"><label>当前句笔记（' + esc(HOOK.currentTime()) + '）</label>' +
        '<textarea id="drawer-note" class="input" rows="6">' + esc(HOOK.noteForCurrent()) + '</textarea>' +
        '<button id="drawer-note-save" class="btn primary">保存笔记</button></div>' +
        '<div id="drawer-note-list" class="note-list">' + HOOK.noteListHtml() + '</div>';
    } else if (kind === 'catalog' && HOOK) {
      body = HOOK.catalogHtml();
    } else if (kind === 'vocab' && HOOK) {
      body = HOOK.vocabHtml();
    } else if (vocabulary) {
      body = counts.all ? vocabTabsHtml(counts) + '<div class="vocab-list">' + vocabCardsHtml(drawerVocab, unit) + '</div>'
        : '<div class="empty sm">这一课还没有词汇、表达或其他内容。</div>';
    } else {
      body = '<div class="empty sm">内容会在打开课程后显示。</div>';
    }
    box.innerHTML = '<div class="drawer-head"><b>' + esc(title) +
      '</b><button class="btn xs ghost" id="drawer-close">关闭</button></div>' + body;
    box.onclick = function (e) {
      var tab = e.target.closest('[data-vocab-tab]');
      if (tab) {
        var filter = tab.dataset.vocabTab;
        $$('[data-vocab-tab]', box).forEach(function (button) {
          var on = button.dataset.vocabTab === filter;
          button.classList.toggle('on', on);
          button.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        $$('.vocab-card', box).forEach(function (card) {
          card.hidden = filter !== 'all' && card.dataset.vocabKind !== (filter === 'other' ? 'grammar' : filter);
        });
        return;
      }
      if (performVocabAction(e.target)) { e.stopPropagation(); return; }
      var card = e.target.closest('.vocab-card');
      if (card) {
        e.stopPropagation();
        openVocabCard(card, unit);
      }
    };
    $('#drawer-close', box).onclick = function () { drawer(null); };
    var save = $('#drawer-note-save', box);
    if (save) save.onclick = function () {
      var ok = HOOK.saveCurrentNote($('#drawer-note', box).value);
      $('#drawer-note-list', box).innerHTML = HOOK.noteListHtml();
      HOOK.toast(ok === false ? '请先选择一句字幕' : '笔记已保存');
    };
    var oc = $('#drawer-open-catalog', box);
    if (oc) oc.onclick = function () { HOOK.openCatalog && HOOK.openCatalog(); };
    var ov = $('#drawer-open-vocab', box);
    if (ov) ov.onclick = function () { HOOK.openHubVocab && HOOK.openHubVocab(); };
  }

  function cueCard(seg, timeText, segIndex) {
    var box = $('#cue-card');
    if (!box) return;
    if (!seg) { box.innerHTML = ''; return; }
    var M = global.LModes;
    var unit = HOOK && HOOK.unit && HOOK.unit();
    var html = M && (M.cueChapterHtml || M.cueHtml)
      ? (M.cueChapterHtml || M.cueHtml)(seg, segIndex) : esc(seg.en || '');
    box.innerHTML = html + '<div class="cue-time">' + esc(timeText || '') + '</div>';
    if (M && M.annotate) Array.prototype.forEach.call(box.querySelectorAll('.cue-en'), function (en) {
      var index = parseInt(en.dataset.seg, 10);
      var item = index === segIndex ? seg : null;
      var player = HOOK && HOOK.player && HOOK.player();
      item = item || (player && player.segments && player.segments[index]);
      if (item) M.annotate(en, index, item.en, unit);
    });
  }

  var hideTimer = null, removeTimer = null, curPreviewHtml = null;

  /* 原站做法：卡片锚在词下方，水平收敛，放不下就翻到上方，
     并且底部要避开固定控制条——不能压在鼠标刚经过的词上。 */
  function placePopover(el, anchor) {
    var r = anchor && anchor.getBoundingClientRect && anchor.getBoundingClientRect();
    if (!r) return;
    var menu = $('.player-controls');
    var bottom = menu ? menu.getBoundingClientRect().top - 10 : window.innerHeight - 12;
    var w = el.offsetWidth, h = el.offsetHeight;
    var left = Math.max(12, Math.min(r.left, window.innerWidth - w - 12));
    var top = r.bottom + 10;
    if (top + h > bottom) {
      var above = r.top - h - 10;
      top = above >= 12 ? above : Math.max(12, bottom - h);
    }
    el.style.left = Math.round(left) + 'px';
    el.style.top = Math.round(top) + 'px';
  }

  function renderPopover(el, anchor, html, options) {
    var expanded = !!(options && options.expanded);
    var anchorData = anchor && anchor.dataset || {};
    var token = String((anchorData.w || anchorData.vocabTitle || anchor && anchor.textContent) || '').trim();
    el.dataset.token = token;
    el.dataset.expanded = expanded ? 'true' : 'false';
    if (expanded) {
      el.setAttribute('role', 'dialog');
      el.setAttribute('aria-modal', 'false');
      el.setAttribute('aria-label', options.label || token || '词汇详情');
    } else {
      el.removeAttribute('role');
      el.removeAttribute('aria-modal');
      el.removeAttribute('aria-label');
    }
    el.innerHTML = html + '<div class="hl-pop-foot"><span>点击空白处或 Esc 关闭</span>' +
      '<button type="button" class="hl-pop-close" aria-label="关闭">关闭</button></div>';
    placePopover(el, anchor);
    if (expanded) {
      var close = el.querySelector('.hl-pop-close');
      if (close && close.focus) close.focus();
    }
  }

  function showPopover(anchor, html, options) {
    var expanded = !!(options && options.expanded);
    if (curPop && curPop.dataset.expanded === 'true' && !expanded) return;
    var el = curPop && curAnchor === anchor ? curPop : document.createElement('div');
    if (el === curPop) {
      clearTimeout(removeTimer);
    } else {
      closePopover(0);
      curAnchor = anchor || null;
      curPreviewHtml = null;
      el.className = 'hl-pop';
      el.addEventListener('mouseenter', function () { clearTimeout(hideTimer); });
      el.addEventListener('mouseleave', function () { closePopover(150); });
      el.addEventListener('click', function (e) {
        // 浮层是 body 的兄弟节点：必须吃掉点击，不能让事件落到下面的字幕词上
        e.preventDefault();
        e.stopPropagation();
        if (e.target.closest('.hl-pop-close')) { closePopover(0); return; }
        var action = e.target.closest('[data-vocab-action]');
        if (performVocabAction(e.target)) {
          if (action && action.dataset.vocabAction === 'add') closePopover(0);
          return;
        }
        if (el.dataset.expanded === 'true') return;
        var detail = e.target.closest('.vocab-detail');
        var title = detail && detail.querySelector('.vw-title');
        var kind = detail && detail.dataset.vocabKind || anchor && anchor.dataset && anchor.dataset.kind || 'words';
        var unit = HOOK && HOOK.unit && HOOK.unit();
        if (anchor && typeof anchor.focus === 'function') anchor.focus();
        var preferredIndex = detail && detail.dataset ? detail.dataset.vocabIndex : undefined;
        if (HOOK && HOOK.openWord && (title || tokenFromAnchor(anchor))) {
          HOOK.openWord(title ? title.textContent : tokenFromAnchor(anchor), unit, kind, anchor,
            { previewHtml: curPreviewHtml, preferredIndex: preferredIndex, label: title ? title.textContent : tokenFromAnchor(anchor) });
        }
      });
      document.body.appendChild(el);
      curPop = el;
    }
    if (!expanded) curPreviewHtml = html;
    else if (options.previewHtml) curPreviewHtml = options.previewHtml;
    renderPopover(el, anchor, html, options);
    requestAnimationFrame(function () {
      if (curPop !== el) return;
      placePopover(el, anchor);
      el.classList.add('show');
    });
  }

  function tokenFromAnchor(anchor) {
    var data = anchor && anchor.dataset || {};
    return String((data.w || data.vocabTitle || anchor && anchor.textContent) || '').trim();
  }

  /* 兼容旧调用：没有 anchor 时把坐标当成一个虚拟锚点 */
  function popover(x, y, html) {
    showPopover({ getBoundingClientRect: function () {
      return { left: x, right: x, top: y, bottom: y, width: 0, height: 0 };
    } }, html);
  }

  function popoverAt(anchor, html, options) { showPopover(anchor, html, options); }

  /* delay > 0 时给鼠标移入卡片留 150ms 宽限期（原站也是这个值） */
  function closePopover(delay) {
    clearTimeout(hideTimer);
    var el = curPop;
    if (!el) return;
    if (delay) {
      if (el.dataset.expanded !== 'true') hideTimer = setTimeout(function () { closePopover(0); }, delay);
      return;
    }
    var active = document.activeElement;
    var returnFocus = active && el.contains && el.contains(active);
    curPop = null;
    var anchor = curAnchor;
    curAnchor = null;
    curPreviewHtml = null;
    el.classList.remove('show');
    if (returnFocus && anchor && anchor.focus) anchor.focus();
    removeTimer = setTimeout(function () {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 180);
  }

  function init(hook) {
    HOOK = hook || {};
    document.addEventListener('click', function (e) {
      var rail = e.target.closest('[data-drawer]');
      if (rail) { drawer(rail.dataset.drawer); return; }
      if (!e.target.closest('.hl-pop')) closePopover(0);
    });
    document.addEventListener('keydown', function (e) {
      var expanded = curPop && curPop.dataset.expanded === 'true';
      if (e.key === 'Tab' && expanded) {
        var focusable = Array.prototype.filter.call(curPop.querySelectorAll(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        ), function (el) {
          return !el.hidden && !el.disabled && el.getAttribute('aria-hidden') !== 'true' &&
            el.style.display !== 'none' && (!el.getClientRects || el.getClientRects().length > 0);
        });
        if (!focusable.length) { e.preventDefault(); return; }
        var first = focusable[0], last = focusable[focusable.length - 1];
        var active = document.activeElement;
        if (!curPop.contains(active)) {
          e.preventDefault(); (e.shiftKey ? last : first).focus();
        } else if (!e.shiftKey && active === last) {
          e.preventDefault(); first.focus();
        } else if (e.shiftKey && active === first) {
          e.preventDefault(); last.focus();
        }
        return;
      }
      if (e.key !== 'Escape') return;
      closePopover(0);
      var panel = $('#panel');
      if (panel) panel.classList.remove('show');
      // 词卡由 app 的后置监听关闭；先保留抽屉，确保返回焦点锚点仍存在。
      var wordPop = $('#word-pop');
      if ((!wordPop || !wordPop.classList.contains('show')) && !expanded) drawer(null);
    });
    $$('.ttab').forEach(function (b) {
      b.onclick = function () {
        $$('.ttab').forEach(function (x) { x.classList.toggle('on', x === b); });
        HOOK.setSubMode && HOOK.setSubMode(b.dataset.submode);
      };
    });
    window.addEventListener('resize', function () { closePopover(0); });
    window.addEventListener('scroll', function (e) {
      if (e.target.closest && (e.target.closest('.hl-pop') || e.target.closest('#word-pop-body'))) return;
      closePopover(0);
    }, true);
    }

    global.LStudyUI = {
    init: init, drawer: drawer, cueCard: cueCard,
    popover: popover, popoverAt: popoverAt, closePopover: closePopover, setView: setView,
    esc: esc
    };
})(window);
