/* app.js — 界面、导入、渲染、学习数据。纯原生 JS，无框架无构建 */
(function () {
  'use strict';
  var C = window.LCore;
  var V = window.LVocabUI;

  function $(s) { return document.querySelector(s); }
  function $$(s) { return Array.prototype.slice.call(document.querySelectorAll(s)); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function fmt(t) {
    if (!isFinite(t) || t < 0) t = 0;
    var m = Math.floor(t / 60), s = Math.floor(t % 60);
    return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
  }
  /* 毫秒级时间轴显示：MM:SS.mmm，用于核对字幕时间戳精度 */
  function fmtMs(t) {
    if (!isFinite(t) || t < 0) t = 0;
    var total = Math.round(t * 1000);
    var m = Math.floor(total / 60000), s = Math.floor(total / 1000) % 60, ms = total % 1000;
    return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s + '.' + ('00' + ms).slice(-3);
  }
  /* seekTo 返回 Promise：落位后再执行回调；兼容返回 undefined 的同步桩。 */
  function afterSeek(t, fn, userInitiated) {
    var p = App.player.seekTo(t, userInitiated);
    if (typeof fn === 'function') {
      if (p && typeof p.then === 'function') p.then(fn);
      else fn();
    }
    return p;
  }
  /* 续播落位后浏览器不会再补发 timeupdate（暂停态尤其），
     进度条／填充／时间标签必须显式按落位点重画，否则一直停在 00:00。 */
  function refreshPlaybackPosition(t) {
    var d = App.player.duration();
    if (!isFinite(t) || t < 0) t = 0;
    var cur = $('#time-cur');
    if (cur) cur.textContent = fmt(t);
    var seek = $('#seek');
    if (seek && isFinite(d) && d > 0) seek.value = String(Math.round(t / d * 1000));
    renderSeekProgress(t, d);
  }
  function fmtDate(v) {
    if (!v) return '—';
    var d = new Date(v);
    if (isNaN(d.getTime())) return String(v).slice(0, 16);
    return (d.getMonth() + 1) + '/' + d.getDate() + ' ' +
      ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
  }
  function kindLabel(k) {
    return k === 'video' ? '视频' : (k === 'mixed' ? '视频 + 音频' : '音频');
  }
  function stem(p) { return String(p).replace(/\.[^.]+$/, ''); }
  var toastTimer;
  var wordPopReturnFocus = null;
  var seekScrubbing = false;
  var chaptersModalOpen = false;
  function toast(msg, ms) {
    var el = $('#toast'); el.textContent = msg; el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('show'); }, ms || 2600);
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(function () { return legacyCopy(text); });
    }
    return legacyCopy(text);
  }
  function legacyCopy(text) {
    return new Promise(function (resolve, reject) {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) {}
      document.body.removeChild(ta);
      if (ok) resolve();
      else reject(new Error('copy failed'));
    });
  }
  function speakVocab(title, accent) {
    if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
      toast('当前浏览器不支持朗读');
      return;
    }
    try {
      var utterance = new SpeechSynthesisUtterance(title);
      utterance.lang = accent || 'en-US';
      utterance.onerror = function () { toast('朗读失败，请重试'); };
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utterance);
    } catch (e) {
      toast('朗读失败，请重试');
    }
  }
  function copyVocabTitle(title) {
    if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
      toast('当前浏览器不支持复制，请手动复制');
      return;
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
  }
  function fetchJSON(url) {
    return fetch(url, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
  }

  var App = {
    library: [], active: null, unit: null, player: null,
    tab: 'text', subMode: 'both', subGranularity: 'sentence', subSegmentation: null, chapters: [],
    loopModes: ['off', 'sentence', 'chapter', 'ab', 'all'],
    loopNames: { off: '不循环', sentence: '单句循环', chapter: '章节循环', ab: 'A-B 复读', all: '整课循环' },
    rates: [0.75, 1, 1.25, 1.5, 2],
    abA: 0, abB: 0, abPendingA: -1, curSeg: -1, pendingText: '', openToken: 0
  };

  var MODE_SHORT = { both: '双', en: '原', zh: '译', cloze: '空', blind: '盲', shadow: '跟' };

  /* ================= 启动 ================= */
  function init() {
    if (isRemovedStudioRoute()) { location.replace('/admin/'); return; }
    // 词卡例句若逐字引用字幕，渲染成可点击按钮；点击时跳到该句并播放原声。
    if (window.LVocabUI && window.LVocabUI.setSegResolver) window.LVocabUI.setSegResolver(resolveExampleSeg);
    App.player = new window.LPlayer({ audio: $('#audio'), video: $('#video') }, {
      onReady: onReady,
      onSegment: onSegment,
      onWord: onWord,
      onTime: onTime,
      onDuration: function (d) { $('#time-dur').textContent = fmt(d); },
      onState: function (p) {
        var playPath = $('#play-icon-path');
        if (playPath) {
          playPath.setAttribute('d', p
            ? 'M7 5h3v14H7zM14 5h3v14h-3z'
            : 'M5.25 5.653c0-.856.917-1.398 1.667-.986l11.54 6.347a1.125 1.125 0 0 1 0 1.972l-11.54 6.347a1.125 1.125 0 0 1-1.667-.986V5.653Z');
        } else $('#btn-play').textContent = p ? '❚❚' : '▶';
        $('#btn-stage-big').textContent = p ? '❚❚' : '▶';
        $('#stage').classList.toggle('playing', !!p);
      },
      onNavigate: function () { flashNav(); },
      onLoopChange: function (mode, previous) {
        App.abPendingA = -1;
        if (previous === 'ab' && mode === 'off') toast('已跳出 A-B 复读区间');
        savePlaybackLoop(); updateABInfo(); updateControls(); updateChapterLabel();
        renderSeekProgress(App.player.media ? App.player.media.currentTime : 0, App.player.duration());
      },
      onMediaChange: onMediaChange,
      onPauseEach: function () { flashNav(); },
      onLoopDone: function () { toast('本句循环次数已完成，继续往下'); },
      onEnded: function () {
        var us = App.active && App.unit ? C.unitState(App.active.id, App.unit.id) : null;
        if (us && !us.done) {
          us.done = true;
          C.save();
          C.bump('units');
          toast('✓ 本课已学完');
        }
        if (C.state().settings.autoNext) {
          openAdjacent(1, true);
          return false;
        }
        return true;
      },
      onError: function (m) { toast(m, 4200); }
    });
    var st = C.state();
    App.player.setRate(st.settings.rate || 1);
    restorePlaybackLoop(st.settings);
    App.subMode = st.settings.subMode || 'both';
    App.subGranularity = st.settings.subGranularity === 'chapter' ? 'chapter' : 'sentence';
    updateGranularityUI();
    if (window.LModes) {
      window.LModes.init({
        player: function () { return App.player; },
        unit: function () { return App.unit; },
        rerender: function () { if (App.unit) renderSegments(App.player.segments, App.unit.resolvedContent); },
        answersHidden: function () {
          return App.tab === 'dictation' && !(window.LLearn && window.LLearn.answersHidden && window.LLearn.answersHidden());
        },
        onModeChange: function (id) {
          App.subMode = id;
          updateControls();
          var i = App.player.cur >= 0 ? App.player.cur : 0;
          var seg = App.player.segments[i];
          window.LModes.onSegment(i, seg || null);
          // 大字幕卡与屏内重点词不跟模式渲染，切换盲听后会残留原句答案。
          if (window.LStudyUI && seg) window.LStudyUI.cueCard(seg, fmtMs(seg.start) + ' - ' + fmtMs(seg.end), i);
          renderVocabRail();
        },
        onJumpSeg: function (i, word) { jumpToSeg(i, word); },
        chapterForSegment: function (i) {
          return App.subGranularity === 'chapter' ? chapterForSegment(i) : null;
        }
      });
      window.LModes.setTheme(st.settings.theme || 'warm');
    }
    if (window.LStudyUI) window.LStudyUI.init({
      unit: function () { return App.unit; },
      player: function () { return App.player; },
      noteForCurrent: function () {
        if (!App.active || !App.unit) return '';
        return (C.unitState(App.active.id, App.unit.id).notes || {})['s' + App.curSeg] || '';
      },
      currentTime: function () {
        var s = App.player.segments && App.player.segments[App.curSeg];
        return s ? fmtMs(s.start) + ' - ' + fmtMs(s.end) : '当前句';
      },
      noteListHtml: function () {
        if (!App.active || !App.unit) return '<p class="muted sm">还没有笔记。</p>';
        var n = C.unitState(App.active.id, App.unit.id).notes || {};
        var keys = Object.keys(n);
        return keys.length ? keys.map(function (k) {
          return '<div class="note-row"><b>句 ' + (parseInt(k.slice(1), 10) + 1) + '</b> ' + esc(n[k]) + '</div>';
        }).join('') : '<p class="muted sm">还没有笔记。</p>';
      },
      saveCurrentNote: function (text) {
        if (!App.active || !App.unit || App.curSeg < 0) return false;
        var us = C.unitState(App.active.id, App.unit.id);
        us.notes['s' + App.curSeg] = text;
        C.save();
        renderSegments(App.player.segments, App.unit.resolvedContent);
        return true;
      },
      catalogHtml: function () {
        return '<p class="muted sm">用目录切换本期或跳转其他单元。</p>' +
          '<button class="btn" id="drawer-open-catalog">打开目录</button>';
      },
      vocabHtml: function () {
        return '<p class="muted sm">生词本在学习台账中。</p>' +
          '<button class="btn" id="drawer-open-vocab">打开生词本</button>';
      },
      openCatalog: openCatalog,
      openVocabModal: function () {
        if (!window.LLearn || !window.LLearn.vocabHtmlForModal) return;
        openModal('生词本', window.LLearn.vocabHtmlForModal());
        window.LLearn.bindVocabModal($('#modal-body'));
      },
      openHubVocab: function () {
        if (!window.LLearn) return;
        window.LLearn.openHub();
        setTimeout(function () {
          var t = document.querySelector('[data-hub="vocab"]');
          if (t) t.click();
        }, 60);
      },
      setSubMode: function (id) { if (window.LModes) window.LModes.set(id); },
      playSeg: function (i) { if (isFinite(i) && i >= 0) jumpToSeg(i); },
      openWord: function (text, unit, kind, anchor, options) { lookupWord(text, unit, kind, anchor, options); },
      addWord: function (text, kind, anchor) {
        var preferredIndex = anchor && anchor.dataset ? anchor.dataset.vocabIndex : undefined;
        var found = findUnitEntry(text, App.unit, kind, preferredIndex);
        addVocab(text, found && found.item, kind);
      },
      toast: toast
    });
    bindUI();
    refreshLibrary();
    refreshBackendCourses();
    renderSyncStrip();
    if (window.LSync && window.LSync.loadRuntimeConfig) {
      window.LSync.loadRuntimeConfig().then(function () { renderSyncStrip(); });
    }
    handleManifestLink();

    // 学习进度：启动后推一次，之后每分钟一次；切到后台前再推一次
    function syncProgressQuietly() {
      if (!window.LSync || !window.LSync.pushProgress) return;
      window.LSync.pushProgress().catch(function () {
        if (window.LSync.markPending) window.LSync.markPending();
        renderSyncStrip();
      });
    }
    setTimeout(syncProgressQuietly, 1500);
    setInterval(syncProgressQuietly, 60000);
    // 教材更新自动探测：启动后查一次，之后每 5 分钟；回到页面时补查。
    setTimeout(function () { autoSyncMaterials(true); }, 2500);
    setInterval(function () { autoSyncMaterials(false); }, AUTO_SYNC_INTERVAL);
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') syncProgressQuietly();
      else autoSyncMaterials(false);
    });

    var parts = [], cid = '', uid = '', hashView = '';
    var initialState = { view: 'library', cid: '', uid: '' };
    try {
      parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean);
      hashView = parts[0] || '';
      cid = parts[1] ? decodeURIComponent(parts[1]) : '';
      uid = parts[2] ? decodeURIComponent(parts[2]) : '';
      if (hashView === 'study' && cid) {
        initialState = { view: 'study', cid: cid, uid: uid };
      } else if (hashView === 'units' && cid) {
        initialState = { view: 'units', cid: cid, uid: '' };
      } else if (isAuxView(hashView)) {
        initialState = { view: hashView, cid: cid, uid: uid };
      }
      // 深链接的首个历史项必须带上真实视图，否则返回键会落到假的 library 状态
      history.replaceState(initialState, '', location.href);
    } catch (e) {}
    restoringView = true;
    var restoreTask = Promise.resolve();
    try {
      var ensure = cid && window.LSync ? C.getCourse(cid).then(function (rec) {
        if (rec) return true;
        return window.LSync.listBackendCourses().then(function (list) {
          var b = list.filter(function (x) { return x.id === cid; })[0];
          return b ? window.LSync.importBackendCourse(b.path).then(function () { return true; }) : false;
        });
      }) : Promise.resolve(true);
      if (parts[0] === 'units' && cid) {
        restoreTask = ensure.then(function (ok) {
          if (!ok) return;
          return openCourse(cid, function () {
            renderUnitList(); showViewRaw('units');
            history.replaceState(viewState('units'), '', location.href);
          });
        }).catch(function () {});
      } else if (parts[0] === 'study' && cid) {
        restoreTask = ensure.then(function (ok) {
          if (!ok) return;
          return openCourse(cid, function () {
            renderUnitList();
            return openUnit(uid).then(function () {
              showViewRaw('study');
              history.replaceState(viewState('study'), '', location.href);
            });
          });
        }).catch(function () {});
      } else if (isAuxView(hashView)) {
        restoreTask = (cid ? ensure : Promise.resolve(true)).then(function (ok) {
          if (!ok) return;
          var ready = cid ? restoreAuxDestination(cid, uid) : Promise.resolve();
          return ready.then(function () { activateAuxView(hashView); });
        }).catch(function () {});
      }
    } catch (e) {}
    function finishRestore() {
      restoringView = false;
      if (isAuxView(hashView)) return;
      try {
        var q = new URLSearchParams(location.search).get('view');
        if (isAuxView(q)) activateAuxView(q);
      } catch (e) {}
    }
    restoreTask.then(finishRestore, finishRestore);
    // 深链接直达学习页时也要有完整课程列表，课程切换器才不会只有当前一门。
    refreshLibrary();
    if ('serviceWorker' in navigator && location.protocol.indexOf('http') === 0) {
      navigator.serviceWorker.register('sw.js').catch(function () {});
    }
  }

  /* ================= 教材库 ================= */
  function refreshLibrary() {
    var box = $('#lib-courses');
    // 首屏 IndexedDB 还没返回时先给一句加载态，避免「我的课程」下面一片空白
    if (box && !box.innerHTML.trim()) {
      box.innerHTML = '<div class="loading">正在读取本地课程…</div>';
    }
    return C.listCourses().then(function (ids) {
      return Promise.all(ids.map(function (id) {
        return C.getCourse(id).then(function (rec) {
          if (!rec) return null;
          var p = (rec.bound && rec.boundPkg) ? rec.boundPkg : (rec.pkg || {});
          var kinds = {};
          (p.units || []).forEach(function (u) { kinds[u.mediaKind || p.mediaKind || 'audio'] = 1; });
          return {
            id: id, title: p.title || id, subtitle: p.subtitle || '',
            unitCount: (p.units || []).length,
            license: (p.source && p.source.license) || '',
            ingested: !!(p.source && p.source.ingest),
            delivery: p.delivery || '',
            origin: rec.origin || p.origin || 'import',
            mediaKind: Object.keys(kinds).length > 1 ? 'mixed' : (Object.keys(kinds)[0] || 'audio'),
            cover: p.cover || '', revision: rec.revision || p.revision || ''
          };
        });
      }));
    }).then(function (list) {
      App.library = list.filter(Boolean);
      renderLibrary();
    }).catch(function (e) {
      toast('读取教材库失败：' + e.message, 4000);
      var box = $('#lib-courses');
      if (!box) return;
      box.innerHTML = '<div class="empty"><div class="empty-ic">!</div>'
        + '<h3>教材库没读出来</h3>'
        + '<p>' + esc(e.message || '本地数据库暂时不可用') + '。课程列表暂时不可用，'
        + '可先重试一次；仍失败时检查浏览器是否禁用了本站的本地存储（IndexedDB）。</p>'
        + '<p><button class="btn sm" id="lib-retry">重试</button></p></div>';
      var retry = $('#lib-retry');
      if (retry) retry.onclick = function () {
        box.innerHTML = '<div class="loading">重新读取本地课程…</div>';
        refreshLibrary();
      };
    });
  }

  function renderLibrary() {
    var box = $('#lib-courses');
    if (!App.library.length) {
      box.innerHTML = '<div class="empty"><div class="empty-ic">◉</div><h3>还没有课程</h3>'
        + '<p>点上方「添加课程」粘贴链接或上传文件，Hub 会在后台把它变成可学习的课程；'
        + '已有资源站时也可以点「从资源站添加」载入现成课程。</p></div>';
      return;
    }
    box.innerHTML = App.library.map(function (c) {
      var kindLabel = c.mediaKind === 'video' ? '视频' : (c.mediaKind === 'mixed' ? '视频 + 音频' : '音频');
      var deliveryLabel = c.delivery === 'external' ? '外链'
        : (c.delivery === 'mixed' ? '本地+外链' : (c.delivery === 'none' ? '无媒体' : ''));
      return '<div class="course-card' + (c.origin === 'sync' ? ' is-sync' : '') + '" data-id="' + esc(c.id) + '">'
        + '<div class="cc-main"><div class="cc-title">' + esc(c.title)
        + '<span class="badge">' + kindLabel + '</span>'
        + (deliveryLabel ? '<span class="badge">' + deliveryLabel + '</span>' : '')
        + ((c.origin === 'sync' || c.origin === 'backend')
          ? '<span class="badge">' + (c.ingested ? '添加课程' : '资源站') + '</span>' : '') + '</div>'
        + '<div class="cc-sub">' + esc(c.subtitle || '') + (c.subtitle ? ' · ' : '') + c.unitCount + ' 期</div>'
        + (c.license ? '<div class="cc-lic">' + esc(c.license) + '</div>' : '') + '</div>'
        + '<div class="cc-actions">'
        + '<button class="btn sm" data-act="open" data-id="' + esc(c.id) + '">打开</button>'
        + ((c.origin === 'sync' || c.origin === 'backend')
          ? '<button class="btn sm ghost" data-act="refresh" data-id="' + esc(c.id) + '" title="从 Hub 重新拉取这门课程">同步</button>' : '')
        + '<button class="btn sm ghost" data-act="del" data-id="' + esc(c.id) + '">移除</button></div></div>';
    }).join('');
  }

  /* 兼容早期缓存：那时课程包里的媒体 / 字幕被写成了站点根绝对路径
     （如 /subtitles/u001...lrc），而后端实际静态挂载点是 /library/<series>/。 */
  function fixLegacyLibraryPaths(course) {
    var rawRoot = String(course.syncBase || course.base || location.origin)
      .replace(/\/library\/[^/]+\/?$/, '').replace(/\/+$/, '');
    var root = rawRoot + '/';
    var lib = rawRoot + '/library/' + encodeURIComponent(course.id) + '/';
    function fix(v) {
      if (typeof v !== 'string' || v.indexOf(root) !== 0) return v;
      var rest = v.slice(root.length);
      return /^(subtitles|media|content)\//.test(rest) ? lib + rest : v;
    }
    function fixUnit(u) {
      if (!u) return;
      u.poster = fix(u.poster);
      u.contentRef = fix(u.contentRef);
      (u.tracks || []).forEach(function (t) {
        t.url = fix(t.url); t.poster = fix(t.poster); t.lrc = fix(t.lrc);
      });
      (u.subtitleDefs || []).forEach(function (s) {
        s.lrc = fix(s.lrc); s.file = fix(s.file);
        if (typeof s.segments === 'string') s.segments = fix(s.segments);
      });
      var ep = u._ep || {};
      (ep.audio || []).forEach(function (t) {
        t.url = fix(t.url); t.poster = fix(t.poster); t.lrc = fix(t.lrc);
        (t.subtitles || []).forEach(function (s) { s.file = fix(s.file); });
      });
      (ep.subtitles || []).forEach(function (s) { s.lrc = fix(s.lrc); s.file = fix(s.file); });
      ep.contentRef = fix(ep.contentRef);
    }
    course.poster = fix(course.poster);
    (course.units || []).forEach(fixUnit);
  }

  function openCourse(id, after) {
    return C.getCourse(id).then(function (rec) {
      if (!rec) throw new Error('课程记录不存在');
      var course;
      if (rec.bound && rec.boundPkg) {
        // 文件夹导入的包已绑定本地 Blob 与内联字幕，不可再归一化一次（会丢失音轨）
        course = rec.boundPkg;
        course.lang = course.lang || { from: 'en', to: 'zh' };
        course.groups = course.groups || [];
      } else {
        course = C.normalizePackage(rec.pkg, rec.base || location.href);
      }
      course.id = course.id || id;
      course.origin = rec.origin || 'import';
      if (rec.origin === 'sync' || rec.origin === 'backend') {
        // 两套读取链路都必须以 /library/<series>/ 为资源根。
        // 旧缓存里 base 仍是站点根时，合并单期会把字幕 / 内容解析成 404。
        var rawBase = String(rec.base || '').replace(/\/+$/, '');
        var root = rawBase.replace(/\/library\/[^/]+$/, '')
          || (window.LSync && window.LSync.base ? window.LSync.base() : location.origin);
        course.base = String(root).replace(/\/+$/, '') + '/library/'
          + encodeURIComponent(course.id) + '/';
        course.syncBase = course.base;
      }
      fixLegacyLibraryPaths(course);
      App.active = course;
      if (typeof after === 'function') return after();
      renderUnitList();
      showView('units');
    }).catch(function (e) { toast('打开失败：' + e.message, 4000); });
  }

  /* 从生词本 / 错题集 / 搜索结果回跳到「某课第 N 句」 */
  var pendingScope = null;
  function goTo(cid, uid, seg, scope) {
    // 播放位置按 scope 分份：播单传 'pl:<id>'，其它入口一律回到全局学习进度
    pendingScope = scope || 'learn';
    C.setProgressScope(pendingScope);
    return openCourse(cid, function () {
      renderUnitList();
      var u = App.active.units.filter(function (x) { return x.id === uid; })[0];
      if (!u) { showView('units'); return; }
      return openUnit(uid).then(function () {
        if (typeof seg === 'number' && seg >= 0 && App.player.segments[seg]) {
          var target = App.player.segments[seg];
          App.player.cur = seg;
          App.player.h.onSegment && App.player.h.onSegment(seg, target);
          // 此处只定位、不自动播放；等落位后再同步系统元数据。
          afterSeek(target.start, function () { App.player.updateMetadata(); });
        }
      });
    });
  }

  function contentTags(u) {
    var n = u.counts || {};
    var out = [];
    if (n.hasZh) out.push(['译', '有逐句中文字幕']);
    else if (n.hasZhSummary) out.push(['摘', '只有中文摘要，字幕无逐句译文']);
    if (n.hasLead) out.push(['讲', '含讲解']);
    if (n.hasText) out.push(['文', '含正文']);
    if (n.w) out.push(['词' + n.w, n.w + ' 个重点词']);
    if (n.ph) out.push(['短' + n.ph, n.ph + ' 个短语']);
    if (n.g) out.push(['法' + n.g, n.g + ' 条语法']);
    if (n.q) out.push(['题' + n.q, n.q + ' 道题']);
    if (n.qz) out.push(['测' + n.qz, n.qz + ' 个测验']);
    if (!out.length) return '';
    return '<span class="ctags">' + out.map(function (x) {
      return '<i title="' + esc(x[1]) + '">' + esc(x[0]) + '</i>';
    }).join('') + '</span>';
  }

  function renderUnitList() {
    var c = App.active;
    // 自建的「添加课程」也是从 Hub 读的，但它不是外部资源站的系列，标签要分开
    var ingested = !!(c.source && c.source.ingest);
    $('#units-title').textContent = c.title;
    $('#units-sub').textContent = (c.subtitle ? c.subtitle + ' · ' : '') + c.units.length + ' 期'
      + (c.origin === 'sync' ? (ingested ? ' · 本机添加' : ' · 资源同步') : '')
      + (c.source && c.source.license ? ' · ' + c.source.license : '');
    updateCourseSwitcher();
    var us = C.state().units;
    $('#unit-list').innerHTML = c.units.map(function (u) {
      var key = c.id + '::' + u.id, s = us[key] || {};
      var kind = u.mediaKind || c.mediaKind || 'audio';
      var isCurrent = !!(App.unit && App.unit.id === u.id);
      return '<div class="unit-row' + (s.done ? ' done' : '') + (isCurrent ? ' current' : '') + '" data-uid="' + esc(u.id)
        + '" tabindex="0" role="button" aria-label="打开第 ' + u.index + ' 期：' + esc(u.title) + '">'
        + '<span class="ur-no">' + (u.index < 10 ? '0' : '') + u.index + '</span>'
        + '<span class="ur-title">'
        + (isCurrent ? '<span class="badge rev">当前</span> ' : '')
        + esc(u.title) + (u.lessonLabel ? ' <small>' + esc(u.lessonLabel) + '</small>' : '')
        + contentTags(u)
        + (u.summary ? '<span class="ur-sum">' + esc(u.summary) + '</span>' : '') + '</span>'
        + '<span class="ur-meta">' + (s.done ? '✓ 已学' : (s.pos > 0 ? fmt(s.pos) : ''))
        + (u.updatedAt ? '<small title="内容更新时间">' + fmtDate(u.updatedAt) + '</small>' : '') + '</span>'
        + '<button class="ur-btn" data-act="fav" data-uid="' + esc(u.id) + '" title="收藏/取消收藏这一期">'
        + (C.findFavorite(c.id, u.id, -1) ? '★' : '☆') + '</button>'
        + '<button class="ur-btn" data-act="pl" data-uid="' + esc(u.id) + '" title="把整期加入播单">+</button>'
        + '<span class="ur-ic" title="' + (kind === 'video' ? '视频' : '音频') + '">' + (kind === 'video' ? '▶' : '♪') + '</span></div>';
    }).join('');
    var cached = c.units.filter(function (u) {
      return (u.tracks || []).some(function (t) {
        return String(t.url || '').indexOf('idb:') === 0 || t.cached;
      });
    }).length;
    var info = $('#series-cache-info');
    if (info) {
      info.textContent = c.origin === 'sync'
        ? '已缓存 ' + cached + '/' + c.units.length + ' 期 · 缓存后断网可播'
        : '本地课程包 · 不依赖同步服务器';
    }
    var dl = $('#btn-download-series');
    if (dl) dl.style.display = c.origin === 'sync' ? '' : 'none';
    var sy = $('#btn-sync-series');
    if (sy) sy.style.display = (c.origin === 'sync' || c.origin === 'backend') ? '' : 'none';
  }

  /* ================= 后端课程包（资源站现有接口） ================= */
  function refreshBackendCourses() {
    var box = $('#backend-courses');
    if (!box || !window.LSync) return Promise.resolve();
    box.innerHTML = '<div class="loading">读取资源站课程…</div>';
    return window.LSync.listBackendCourses().then(function (list) {
      if (!list.length) {
        box.innerHTML = '<div class="empty sm">资源站还没有课程包。把 .zip 放进服务目录后点管理页「重新扫描」。</div>';
        return;
      }
      box.innerHTML = list.map(function (c) {
        var size = (Number(c.size) || 0) / 1048576;
        var loaded = (App.library || []).filter(function (x) { return x.id === c.id; })[0];
        return '<div class="course-card backend" data-path="' + esc(c.path) + '">'
          + '<div class="cc-main"><div class="cc-title">' + esc(c.title)
          + '<span class="badge">' + kindLabel(c.mediaKind) + '</span>'
          + '<span class="badge">' + (c.units || 0) + ' 课</span>'
          + '<span class="badge">逐句 ' + (c.subtitleUnits || 0) + '</span>'
          + (c.rev ? '<span class="badge rev" title="资源站当前版本">rev ' + esc(String(c.rev).slice(0, 8)) + '</span>' : '')
          + (loaded ? '<span class="badge sync">已载入</span>' : '') + '</div>'
          + '<div class="cc-sub">' + esc(c.path) + ' · ' + size.toFixed(1) + ' MB'
          + ' · 更新 ' + fmtDate(c.updatedAt)
          + (loaded ? ' · 已缓存 ' + loaded.unitCount + ' 课' : '') + '</div></div>'
          + '<div class="cc-actions"><button class="btn sm primary" data-act="study" data-path="'
          + esc(c.path) + '">打开学习</button></div></div>';
      }).join('');
    }).catch(function (e) {
      box.innerHTML = '<div class="empty sm">读取失败：' + esc(e.message) + '</div>';
    });
  }

  function openBackendCourse(path, baseUrl) {
    toast('正在载入课程包…');
    return window.LSync.importBackendCourse(path, { base: baseUrl }).then(function (course) {
      return refreshLibrary().then(function () { return openCourse(course.id); });
    }).then(function () {
      refreshBackendCourses();
      toast('已打开课程包，选一课开始练');
    }).catch(function (e) { toast('载入失败：' + e.message, 4200); });
  }

  /* ================= 资源同步服务器 ================= */
  var AUTO_SYNC_INTERVAL = 5 * 60 * 1000;
  var syncInFlight = null;

  function syncBaseConfigured() {
    return !!(window.LSync && typeof window.LSync.base === 'function' && window.LSync.base())
      || !!(C.state().sync && C.state().sync.base);
  }

  function clearEpisodeCache(id) {
    if (!C.listEpisodeKeys || !C.deleteEpisode) return Promise.resolve();
    return C.listEpisodeKeys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return k.indexOf(id + '::') === 0; })
        .map(function (k) { return C.deleteEpisode(id, k.slice(id.length + 2)); }));
    });
  }

  function commitSyncRevision(rev) {
    var s = C.state();
    s.sync.revision = rev || '';
    s.sync.lastSync = Date.now();
    s.sync.lastAutoCheck = Date.now();
    s.sync.lastSyncError = '';
    s.sync.lastSyncErrorAt = 0;
    if (typeof C.save === 'function') C.save();
  }

  /* 连接徽标只认真实结果：失败要留下时间戳，成功要覆盖它，
     不能因为「配置过地址」就一直点亮绿灯。 */
  function markSyncFailure(message) {
    var s = C.state();
    s.sync.lastSyncError = String(message || '同步失败');
    s.sync.lastSyncErrorAt = Date.now();
    if (typeof C.save === 'function') C.save();
    renderSyncStrip();
  }

  function markSyncOk() {
    var s = C.state();
    s.sync.lastSync = Date.now();
    s.sync.lastSyncError = '';
    s.sync.lastSyncErrorAt = 0;
    if (typeof C.save === 'function') C.save();
    renderSyncStrip();
  }

  /* 只同步本地已有的资源站课程：首次 full 同步不能把服务器上所有系列
     悄悄塞进「我的课程」，添加新教材仍走「从资源站添加」。 */
  function localRemoteIds() {
    return C.listCourses().then(function (ids) {
      return Promise.all(ids.map(function (id) {
        return C.getCourse(id).then(function (rec) {
          return rec && (rec.origin === 'sync' || rec.origin === 'backend') ? id : null;
        }).catch(function () { return null; });
      }));
    }).then(function (ids) { return ids.filter(Boolean); });
  }

  /* 手动「同步教材」与后台自动探测共用同一条链路，revision 只在成功后落库。 */
  function syncMaterials(opts) {
    var o = opts || {};
    if (syncInFlight) return syncInFlight;
    if (!window.LSync || !window.LSync.checkUpdates || !syncBaseConfigured()) return Promise.resolve({ changed: [] });
    if (!o.quiet) toast('正在检查教材更新…');
    syncInFlight = localRemoteIds().then(function (localIds) {
      return window.LSync.checkUpdates().then(function (r) {
        var changed = (r.changed || []).filter(function (id) { return localIds.indexOf(id) >= 0; });
        if (!changed.length) {
          commitSyncRevision(r.revision);
          renderSyncStrip();
          if (!o.quiet) toast('已是最新');
          return { changed: [], revision: r.revision };
        }
        if (!o.quiet) toast('发现更新，正在同步…');
        var failed = 0;
        return Promise.all(changed.map(function (id) {
          return window.LSync.importSeries(id).catch(function () { failed++; return null; })
            .then(function () { return clearEpisodeCache(id); });
        })).then(function () {
          if (!failed) commitSyncRevision(r.revision);
          else markSyncFailure('部分教材同步失败');
          refreshLibrary(); renderSyncStrip();
          if (o.quiet) toast('已自动同步 ' + changed.length + ' 门教材');
          else toast(failed ? '已同步 ' + (changed.length - failed) + ' 门，' + failed + ' 门失败'
            : '已同步 ' + changed.length + ' 门教材，单期缓存已刷新', 4200);
          return { changed: changed, revision: r.revision, failed: failed };
        });
      });
    }).catch(function (e) {
      markSyncFailure(e.message || String(e));
      if (!o.quiet) toast('检查失败：' + e.message, 4200);
      return { changed: [], error: e };
    }).finally(function () { syncInFlight = null; });
    return syncInFlight;
  }

  function autoSyncMaterials(force) {
    var s = C.state();
    if (!s.sync || s.sync.autoUpdate === false) return Promise.resolve();
    if (!syncBaseConfigured()) return Promise.resolve();
    var last = Number(s.sync.lastAutoCheck) || 0;
    if (!force && Date.now() - last < AUTO_SYNC_INTERVAL) return Promise.resolve();
    s.sync.lastAutoCheck = Date.now();
    return syncMaterials({ quiet: true });
  }

  /* 单门教材重新拉取：课程卡片、单元页工具条共用。 */
  function syncSeries(id, quiet) {
    if (!id || !window.LSync || !window.LSync.importSeries) return Promise.resolve();
    if (!quiet) toast('正在同步：' + id);
    return window.LSync.importSeries(id).then(function (course) {
      return clearEpisodeCache(id).then(function () { return refreshLibrary(); }).then(function () {
        var on = $$('.view.on')[0];
        var v = on ? on.id.replace('view-', '') : '';
        if (v === 'units' && App.active && App.active.id === id) {
          return openCourse(id, function () { renderUnitList(); showViewRaw('units'); return course; });
        }
        return course;
      });
    }).then(function (course) {
      markSyncOk();
      if (!quiet) toast('已同步：' + ((course && course.title) || id));
      return course;
    }).catch(function (e) {
      markSyncFailure(e.message || String(e));
      if (!quiet) toast('同步失败：' + e.message, 4200);
    });
  }

  function renderSyncStrip() {
    var el = $('#sync-strip');
    if (!el) return;
    var st = C.state();
    var s = st.sync || {};
    var b = s.base || (st.settings && st.settings.syncBase) || '';
    if (!b) { el.style.display = 'none'; return; }
    el.style.display = '';
    var lastSync = Number(s.lastSync) || 0;
    var errAt = Number(s.lastSyncErrorAt) || 0;
    var errMsg = String(s.lastSyncError || '');
    // 失败时间晚于最近一次成功才算「当前失败」；成功后错误时间戳已被清掉。
    var failed = errAt > 0 && errAt >= lastSync;
    var dot = failed ? 'warn' : (lastSync > 0 ? 'ok' : 'idle');
    var stateText = failed ? '连接失败' : (lastSync > 0 ? '已连接' : '未检测');
    el.innerHTML = '<span class="dot ' + dot + '" title="' + esc(errMsg || stateText) + '"></span><b>' + esc(b) + '</b>'
      + '<span class="sync-state ' + (failed ? 'warn' : 'muted') + ' sm">' + stateText + '</span>'
      + (lastSync ? '<span class="muted sm">上次同步 ' + new Date(lastSync).toLocaleString() + ' · r' + esc(s.revision || '-') + '</span>' : '<span class="muted sm">尚未同步</span>')
      + (failed && errMsg ? '<span class="warn sm" title="' + esc(errMsg) + '">上次同步失败</span>' : '')
      + '<span class="muted sm">自动检查：' + (s.autoUpdate === false ? '关' : '开') + '</span>'
      + (Number(s.pending) > 0 ? '<span class="warn sm">待同步 ' + Number(s.pending) + ' 项</span>' : '')
      + '<span class="spacer"></span>'
      + '<button class="btn sm" id="sync-now">同步教材</button>'
      + '<button class="btn sm ghost" id="sync-open">资源地址</button>';
    var now = $('#sync-now'), op = $('#sync-open');
    if (now) now.onclick = function () { syncMaterials({ quiet: false }); };
    if (op) op.onclick = showSyncPanel;
  }

  function showSyncPanel() {
    var st = C.state();
    var b = (st.sync && st.sync.base) || (st.settings && st.settings.syncBase) || '';
    openModal('从资源站添加',
      '<p class="muted sm">服务器地址既用于读取课程，也用于保存学习记录；连不上时下面的状态会如实显示失败。</p>'
      + '<div class="set-row"><input id="sync-base" class="input" placeholder="http://langsync.local:31366" value="' + esc(b) + '">'
      + '<button class="btn sm" id="sync-save">保存</button>'
      + '<button class="btn sm ghost" id="sync-test">测试</button></div>'
      + '<div id="sync-status" class="sync-status muted sm">未连接</div>'
      + '<p class="muted sm">资源清单地址（manifest.json）只用于登记订阅，不会自动加入课程库。</p>'
      + '<div class="set-row"><input id="manifest-url" class="input" placeholder="https://.../manifest.json">'
      + '<button class="btn sm" id="manifest-import">登记资源地址</button></div>'
      + '<div id="sync-list" class="src-list"></div>');
    $('#sync-test').onclick = function () {
      var url = $('#sync-base').value.trim();
      $('#sync-status').textContent = '连接中…';
      window.LSync.ping(url).then(function (r) {
        $('#sync-status').innerHTML = r.ok
          ? '<span class="ok">✓ 已连接</span> · ' + esc((r.info && r.info.site) || (r.info && r.info.name) || 'Lingua 资源站')
          : '<span class="warn">✗ ' + esc(r.error) + '</span>';
        if (r.ok) loadSyncList(r.base);
      });
    };
    $('#sync-save').onclick = function () {
      var url = window.LSync.setBase($('#sync-base').value.trim());
      if (!url) {
        $('#sync-status').innerHTML = '<span class="warn">请填写服务器地址</span>';
        toast('请填写服务器地址');
        return;
      }
      $('#sync-status').textContent = '地址已保存 · 正在读取课程…';
      loadSyncList(url);
      refreshBackendCourses();
      renderSyncStrip();
    };
    var mi = $('#manifest-import');
    if (mi) mi.onclick = function () {
      var u = $('#manifest-url').value.trim();
      if (!u) { toast('请填写资源地址'); return; }
      $('#sync-status').textContent = '正在登记资源地址…';
      window.LSync.importManifest(u).then(function (r) {
        $('#sync-status').innerHTML = '<span class="ok">✓ 已登记资源地址：' + esc(r.title) + '</span> · '
          + r.unitCount + ' 期 · ' + r.files + ' 个文件';
        renderSyncStrip();
      }).catch(function (e) {
        $('#sync-status').innerHTML = '<span class="warn">✗ ' + esc(e.message) + '</span>';
      });
    };
    if (b) loadSyncList(b);
  }

  function handleManifestLink() {
    try {
      var q = String(location.search || '');
      var u = new URLSearchParams(q).get('manifest');
      if (!u || !window.LSync || !window.LSync.importManifest) return;
      toast('正在从资源地址导入…');
      window.LSync.importManifest(u).then(function (r) {
        toast('已加入资源：' + r.title + '（' + r.unitCount + ' 期）');
        renderSyncStrip();
        history.replaceState(null, '', location.pathname);
      }).catch(function (e) { toast('导入失败：' + e.message, 4200); });
    } catch (e) {}
  }

  /* 读取课程列表就是对该地址的一次真实探测：成功/失败都写回同一个状态行，
     不能停在「正在读取课程…」，也不能失败后还显示成功。 */
  function setSyncStatus(kind, text) {
    var el = $('#sync-status');
    if (!el) return;
    el.innerHTML = '<span class="' + (kind === 'ok' ? 'ok' : 'warn') + '">' + text + '</span>';
  }

  function loadSyncList(url) {
    var box = $('#sync-list');
    if (!box) return;
    box.innerHTML = '<p class="muted sm">读取中…</p>';
    window.LSync.listBackendCourses({ base: url }).then(function (list) {
      setSyncStatus('ok', list.length
        ? '✓ 已连接 · 资源站有 ' + list.length + ' 门课程包'
        : '✓ 已连接 · 资源站还没有课程包');
      if (!list.length) { box.innerHTML = '<p class="muted sm">资源站还没有课程包</p>'; return; }
      box.innerHTML = list.map(function (c) {
        return '<div class="src-row" data-path="' + esc(c.path) + '">'
          + '<div><b>' + esc(c.title) + '</b>'
          + '<div class="muted sm">' + (c.units || 0) + ' 课 · 逐句 ' + (c.subtitleUnits || 0)
          + ' · ' + ((Number(c.size) || 0) / 1048576).toFixed(1) + ' MB</div></div>'
          + '<button class="btn sm">添加到我的课程</button></div>';
      }).join('');
      box.onclick = function (e) {
        var row = e.target.closest('.src-row');
        if (!row) return;
        closeModal();
        openBackendCourse(row.dataset.path, url);
      };
      renderSyncStrip();
    }).catch(function (e) {
      setSyncStatus('warn', '✗ 读取失败：' + esc(e.message));
      box.innerHTML = '<p class="warn">读取失败：' + esc(e.message) + '</p>';
    });
  }

  function addSyncSeries(id) {
    toast('正在同步系列…');
    return window.LSync.importSeries(id).then(function (course) {
      return refreshLibrary().then(function () {
        toast('已添加：' + course.title + '（' + course.units.length + ' 期）');
        closeModal();
      });
    }).catch(function (e) { toast('同步失败：' + e.message, 4200); });
  }

  /* ================= 离线缓存 ================= */
  function downloadCurrentUnit() {
    if (!App.active || !App.unit || !window.LSync) return;
    if (App.active.origin !== 'sync') { toast('本地课程已在机器上，无需下载'); return; }
    toast('正在缓存本期…');
    window.LSync.downloadEpisode(App.active, App.unit, function (p) {
      if (p.phase) toast('缓存中：' + p.phase + ' ' + Math.round((p.ratio || 0) * 100) + '%', 1800);
    }).then(function () {
      toast('✓ 本期已缓存，断网可播');
      renderStageMeta();
      renderUnitList();
    }).catch(function (e) { toast('缓存失败：' + e.message, 4200); });
  }

  function downloadWholeSeries() {
    if (!App.active || !window.LSync) return;
    if (App.active.origin !== 'sync') { toast('仅同步系列支持批量缓存'); return; }
    var n = App.active.units.length;
    if (!confirm('缓存整季 ' + n + ' 期的媒体与字幕？视频会占用较多本机空间。')) return;
    toast('开始缓存整季…');
    window.LSync.downloadSeries(App.active, function (p) {
      if (p.error) toast('第 ' + p.index + ' 期失败：' + p.error, 3000);
      else toast('缓存 ' + p.index + '/' + p.total + ' 期…', 1600);
    }).then(function (result) {
      if (result.failed) toast('整季缓存完成 ' + result.succeeded + '/' + result.total + ' 期，' + result.failed + ' 期失败，可重试', 5000);
      else toast('✓ 整季缓存完成（' + result.total + ' 期）');
      renderUnitList();
    }).catch(function (e) { toast('缓存失败：' + e.message, 4200); });
  }

  /* ================= 期目录 / 画中画 / 学习方法 ================= */
  function openCourseSwitcher() {
    openModal('切换课程', '<div class="muted sm">正在读取课程列表…</div>');
    var loadLocal = (App.library && App.library.length) ? Promise.resolve() : refreshLibrary();
    Promise.all([
      loadLocal,
      window.LSync ? window.LSync.listBackendCourses().catch(function () { return []; })
        : Promise.resolve([])
    ]).then(function (r) {
      var local = App.library || [], backend = r[1] || [];
      var imported = {}, list = [];
      local.forEach(function (c) { imported[c.id] = true; list.push(c); });
      backend.forEach(function (b) {
        if (!imported[b.id]) {
          list.push({
            id: b.id, title: b.title || b.id, unitCount: b.unitCount || 0,
            mediaKind: b.mediaKind || 'audio', path: b.path, origin: 'backend', remote: true
          });
        }
      });
      if (!list.length) {
        openModal('切换课程', '<div class="empty sm">还没有可切换的课程。</div>');
        return;
      }
      openModal('切换课程',
        '<div class="catalog-list">' + list.map(function (c) {
          var kind = c.mediaKind === 'video' ? '▶' : (c.mediaKind === 'mixed' ? '◈' : '♪');
          var mark = c.id === (App.active && App.active.id) ? ' on' : '';
          return '<div class="cat-row' + mark + '" data-course="' + esc(c.id) +
            '" data-path="' + esc(c.path || '') + '">' +
            '<span class="cat-no">' + kind + '</span>' +
            '<span class="cat-title">' + esc(c.title || c.id) +
            '<small class="muted sm"> · ' + esc(c.id) + '</small></span>' +
            '<span class="cat-meta">' + (c.unitCount || '') + ' 期 · ' +
            (c.remote ? '资源站' : (c.origin === 'sync' ? (c.ingested ? '添加' : '同步') : '本地')) + '</span></div>';
        }).join('') + '</div>' +
        '<p class="muted sm">选择课程后会打开最近学习的一期；资源站课程会自动导入。</p>');
      $('#modal-body').onclick = function (e) {
        var row = e.target.closest('[data-course]');
        if (!row) return;
        var id = row.dataset.course, path = row.dataset.path;
        closeModal();
        if (path) {
          toast('正在从资源站导入课程…');
          window.LSync.importBackendCourse(path)
            .then(function () { return refreshLibrary(); })
            .then(function () { return switchCourse(id, false); })
            .catch(function (err) { toast('导入失败：' + err.message, 4200); });
        } else {
          switchCourse(id, false);
        }
      };
    }).catch(function (e) { toast('读取课程列表失败：' + e.message, 4200); });
  }

  function openCatalog() {
    if (!App.active) return;
    var cur = App.unit ? App.unit.id : '';
    var us = C.state().units;
    openModal(App.active.title + ' · 目录',
      '<div class="catalog-list">' + App.active.units.map(function (u) {
        var key = App.active.id + '::' + u.id, s = us[key] || {};
        return '<div class="cat-row' + (u.id === cur ? ' on' : '') + '" data-uid="' + esc(u.id) + '">'
          + '<span class="cat-no">' + (u.index < 10 ? '0' : '') + u.index + '</span>'
          + '<span class="cat-title">' + esc(u.title) + '</span>'
          + '<span class="cat-meta">' + (s.done ? '✓' : (u.duration ? fmt(u.duration) : '')) + '</span></div>';
      }).join('') + '</div>');
    $('#modal-body').onclick = function (e) {
      var row = e.target.closest('.cat-row');
      if (!row) return;
      closeModal();
      openUnit(row.dataset.uid);
    };
  }

  function togglePip() {
    var v = $('#video');
    if (!v || !v.src || !App.player || App.player.kind !== 'video') { toast('这一期是音频，没有小窗'); return; }
    if (document.pictureInPictureElement) {
      document.exitPictureInPicture().catch(function () {});
      return;
    }
    if (!v.requestPictureInPicture) { toast('当前浏览器不支持画中画'); return; }
    v.requestPictureInPicture().catch(function () { toast('无法进入画中画'); });
  }

  function showMethods() {
    showView('methods');
    if (window.LMethods) window.LMethods.render($('#methods-panel'));
  }

  function isRemovedStudioRoute() {
    return location.hash.replace(/^#\/?/, '').split('/')[0] === 'studio';
  }

  function isAuxView(v) { return v === 'methods' || v === 'hub'; }

  function activateAuxView(v) {
    showViewRaw(v);
    if (v === 'methods') {
      if (window.LMethods) window.LMethods.render($('#methods-panel'));
    } else if (v === 'hub' && window.LLearn) {
      window.LLearn.openHub();
    }
  }

  function restoreAuxDestination(cid, uid) {
    return openCourse(cid, function () {
      if (!uid) return;
      var unit = (App.active.units || []).filter(function (u) { return u.id === uid; })[0];
      if (!unit) return;
      App.unit = unit;
      App.curSeg = -1;
      var st = C.state();
      st.activeCourse = cid; st.activeUnit = uid; C.save();
    });
  }

  /* ================= 学习页 ================= */
  function openUnit(uid, opts) {
    // 单元列表 / 目录 / 搜索进来的都算全局学习进度；只有 goTo 带着 scope 进来才用播单进度
    C.setProgressScope(pendingScope || 'learn');
    pendingScope = null;
    var c = App.active;
    var o = opts || {};
    var u = c.units.filter(function (x) { return x.id === uid; })[0];
    if (!u) return Promise.resolve();
    var openToken = ++App.openToken;
    App.unit = u; App.curSeg = -1; App.abPendingA = -1; App.tab = 'text';
    var st = C.state(); st.activeCourse = c.id; st.activeUnit = u.id; C.save();
    $('#study-title').textContent = u.title;
    $('#study-sub').textContent = c.title + (u.lessonLabel ? ' · ' + u.lessonLabel : '')
      + (u.summary ? ' · ' + u.summary : '');
    if (window.LLearn) window.LLearn.leavePanel();
    if (window.LModes) { window.LModes.clearCue(); }
    var alreadyStudy = ($$('.view.on')[0] || {}).id === 'view-study';
    if (alreadyStudy) replaceView('study'); else showView('study');
    updateEpisodeNav();
    $('#seg-list').innerHTML = '<div class="loading">载入媒体与字幕…</div>';
    renderSubSelect([], 0);

    // 资源站导入的课程是 origin='backend'，但字幕同样放在 /api/episode 里；
    // 旧逻辑只对 'sync' 调 ensureEpisode，导致默认入口打开后一集字幕都没有。
    // 始终让 ensureEpisode 比较 rev；只在本地缓存命中时才跳过网络，
    // 否则字幕/教材更新后旧缓存会一直留在学习页。
    var needEp = (c.origin === 'sync' || c.origin === 'backend') && !!window.LSync;
    var prep = (needEp && window.LSync)
      ? window.LSync.ensureEpisode(c, u).then(function () { return window.LSync.persistCourse(c); })
        .catch(function (e) { toast('这期同步失败：' + e.message + '（可先看已缓存内容）', 4200); })
      : Promise.resolve();

    return prep.then(function () {
      if (openToken !== App.openToken) return null;
      $('#study-sub').textContent = c.title + (u.lessonLabel ? ' · ' + u.lessonLabel : '')
        + (u.summary ? ' · ' + u.summary : '');
      if (!u.tracks || !u.tracks.length) throw new Error('这一期没有可播放的媒体');
      $('#track-sel').innerHTML = u.tracks.map(function (t, i) {
        return '<option value="' + i + '">' + esc(t.label) + '</option>';
      }).join('');
      $('#track-sel').style.display = u.tracks.length > 1 ? '' : 'none';
      if (window.LSelect) window.LSelect.sync($('#track-sel'));
      renderSubSelect(C.getSubTracks(u), 0);
      return App.player.load(c, u, 0, 0);
    }).then(function (loaded) {
      if (!loaded || openToken !== App.openToken) return;
      var us = C.progressState(c.id, u.id);
      var d = App.player.duration();
      var restoreSeek = null;
      if (!o.noResume && us.pos > 0 && us.pos < (d || 1e9)) {
        restoreSeek = afterSeek(us.pos, function () {
          var landed = typeof App.player.currentTime === 'function' ? App.player.currentTime() : us.pos;
          refreshPlaybackPosition(landed);
          // 同步当前句／大字幕卡：暂停态下同样没有 timeupdate，靠这一拍补上
          if (typeof App.player.tick === 'function') App.player.tick();
        });
      }
      updateControls(); renderPanel();
      // 播放中切到下一期时延续播放状态；从目录进入则保持暂停。
      // 有恢复进度时先等 seek 落位，避免从旧位置续播。
      if (o.autoplay) {
        if (restoreSeek && typeof restoreSeek.then === 'function') {
          restoreSeek.then(function () { App.player.play(); });
        } else App.player.play();
      }
    }).catch(function (e) { toast('载入失败：' + e.message, 4200); });
  }

  /* ---------- 期导航 / 媒体舞台 ---------- */
  function episodeIndex() {
    if (!App.active || !App.unit) return -1;
    for (var i = 0; i < App.active.units.length; i++) {
      if (App.active.units[i].id === App.unit.id) return i;
    }
    return -1;
  }

  function updateEpisodeNav() {
    var i = episodeIndex();
    var n = App.active ? App.active.units.length : 0;
    $('#btn-prev-ep').disabled = i <= 0;
    $('#btn-next-ep').disabled = i < 0 || i >= n - 1;
    $('#btn-catalog').textContent = (i >= 0 ? (i + 1) + '/' + n : '目录');
    updateCourseSwitcher();
  }

  function updateCourseSwitcher() {
    var list = (App.library || []).slice();
    if (App.active && !list.some(function (c) { return c.id === App.active.id; })) {
      list.unshift({ id: App.active.id, title: App.active.title || App.active.id });
    }
    var options = (list.length
      ? list.map(function (c) {
        return '<option value="' + esc(c.id) + '">' + esc(c.title || c.id) + '</option>';
      }).join('')
      : '<option value="">暂无课程</option>')
      + (window.LSync ? '<option value="__sync__">＋ 从资源站添加…</option>' : '');
    var sel = $('#units-course-sel');
    if (sel) {
      sel.innerHTML = options;
      if (App.active) sel.value = App.active.id;
      sel.disabled = list.length < 2 && !window.LSync;
      if (window.LSelect) window.LSelect.sync(sel);
    }
  }

  function onCourseSelect(select, stayOnUnits) {
    if (!select) return;
    if (select.value === '__sync__') {
      showSyncPanel();
      updateCourseSwitcher();
      return;
    }
    switchCourse(select.value, stayOnUnits);
  }

  function switchCourse(id, stayOnUnits) {
    if (!id || (App.active && App.active.id === id)) return;
    if (window.LCollections && window.LCollections.isQueueActive()) {
      window.LCollections.stopQueue(true);
    }
    if (App.player) App.player.pause();
    return openCourse(id, function () {
      var course = App.active;
      var units = course.units || [];
      renderUnitList();
      if (!units.length) {
        showView('units');
        toast('这门课程还没有单元');
        return;
      }
      if (stayOnUnits) {
        showView('units');
        return;
      }
      var target = units[0], best = -1;
      units.forEach(function (u) {
        var at = Number(C.unitState(course.id, u.id).lastAt) || 0;
        if (at > best) { best = at; target = u; }
      });
      return openUnit(target.id);
    }).catch(function (e) { toast('切换课程失败：' + e.message, 4200); });
  }

  function openAdjacent(delta, forcePlay) {
    var i = episodeIndex();
    if (i < 0) return;
    var n = App.active.units.length;
    var j = i + delta;
    if (j < 0 || j >= n) return;
    var u = App.active.units[j];
    if (window.LCollections && window.LCollections.isQueueActive()) window.LCollections.stopQueue(true);
    var keepPlaying = !!forcePlay || !!(App.player && App.player.isPlaying());
    return openUnit(u.id, { noResume: true, autoplay: keepPlaying });
  }

  function onMediaChange(kind) {
    var isVideo = kind === 'video';
    var v = $('#video'), av = $('#audio-visual');
    if (v) { v.style.display = isVideo ? '' : 'none'; }
    if (av) { av.style.display = isVideo ? 'none' : ''; }
    $('#stage').classList.toggle('is-video', isVideo);
    $('#stage').classList.toggle('is-audio', !isVideo);
  }

  function renderStageMeta() {
    var u = App.unit;
    if (!u) return;
    var tr = (u.tracks && (u.tracks[u.trackIndex || 0] || u.tracks[0])) || null;
    var isVideo = tr && tr.kind ? tr.kind === 'video' : (u.mediaKind === 'video');
    onMediaChange(isVideo ? 'video' : 'audio');
    var metaEl = $('#study-media-meta');
    if (metaEl) metaEl.textContent = (isVideo ? '视频' : '音频')
      + (u.duration ? ' · ' + fmt(u.duration) : '')
      + ' · ' + ((u.tracks && u.tracks.length > 1) ? '多音轨' : '原声');
    var cover = u.poster || (App.active && App.active.cover) || '';
    var av = $('#av-cover');
    if (av) {
      av.style.backgroundImage = cover ? 'url("' + cover.replace(/"/g, '%22') + '")' : '';
      av.classList.toggle('empty', !cover);
    }
    var label = $('#av-label');
    if (label) {
      label.textContent = (App.active ? App.active.title : '') + (u.lessonLabel ? ' · ' + u.lessonLabel : '')
        + ' · ' + (u.tracks && u.tracks.length > 1 ? (u.tracks[u.trackIndex || 0] || {}).label : '原声');
    }
    if (window.LModes) {
      window.LModes.applyChrome();
      window.LModes.applyPlayback();
    }
    renderVocabRail();
  }

  function renderVocabRail() {
    var box = $('#vocab-rail');
    if (!box) return;
    var on = C.state().settings.screenVocab !== false;
    box.style.display = on ? 'block' : 'none';
    if (!on) return;
    if (window.LModes) {
      var segments = App.player.segments || [];
      var focus = App.curSeg >= 0 ? App.curSeg
        : App.player.cur >= 0 ? App.player.cur
        : segments.length ? 0 : -1;
      var current = segments[focus];
      window.LModes.renderVocab(box, App.unit, function (raw, kind, anchor) {
        lookupWord(raw, App.unit, kind, anchor);
      }, focus, current && (current.en || current.text));
    }
  }

  function jumpToSeg(i, word) {
    var seg = App.player.segments[i];
    if (!seg) return;
    // 先落实句状态，再 seek；seek 期间的 timeupdate 不会再改写 cur。
    App.player.cur = i;
    App.player.h.onSegment && App.player.h.onSegment(i, seg);
    if (word) {
      var el = $('#seg-list .seg[data-i="' + i + '"] .w');
      if (el) el.classList.add('flash');
      setTimeout(function () { if (el) el.classList.remove('flash'); }, 1200);
    }
    // 点句子即开始读：等 seek 落位后再播，避免先听到上一句尾巴 / 当前句被提前截断。
    // 与实验页/Studio 一致：播完这一句即停；seek 会清掉上一次的一次性停止点。
    afterSeek(seg.start, function () {
      App.player.oneShotEnd = App.player.segEnd(i);
      App.player.play();
    }, true);
  }

  function onReady(data) {
    if (App.player.loop === 'ab' && data.segments && data.segments.length) {
      var lastSeg = data.segments.length - 1;
      App.abA = Math.max(0, Math.min(App.abA, lastSeg));
      App.abB = Math.max(App.abA, Math.min(App.abB, lastSeg));
      App.player.setLoop('ab', App.abA, App.abB);
      savePlaybackLoop(); updateABInfo();
    }
    var subTrack = data.subTracks && data.subTracks[data.subIndex];
    App.subSegmentation = data.segmentation || (subTrack && subTrack.segmentation) || null;
    App.player.setChapters(C.buildChapters(data.segments, App.subSegmentation));
    updateChapterLabel();
    renderSegments(data.segments, data.content);
    // 未播放时先预览首句，避免大字幕区空白；不改变 player.cur，播放后由 onSegment 接管
    if (window.LModes && data.segments && data.segments.length) {
      var i0 = App.player.cur >= 0 ? App.player.cur : 0;
      var s0 = data.segments[i0];
      window.LModes.onSegment(i0, s0);
      if (window.LStudyUI && s0) window.LStudyUI.cueCard(s0, fmtMs(s0.start) + ' - ' + fmtMs(s0.end), i0);
    }
    $('#track-sel').value = data.trackIndex;
    if (window.LSelect) window.LSelect.sync($('#track-sel'));
    renderSubSelect(data.subTracks, data.subIndex);
    renderStageMeta();
    updateEpisodeNav();
    if (window.LLearn) window.LLearn.onReady(data);
    if (window.LCollections) window.LCollections.onContextChange();
  }

  function renderSubSelect(tracks, idx) {
    var sel = $('#sub-sel');
    tracks = tracks || [];
    sel.innerHTML = tracks.map(function (t, i) {
      return '<option value="' + i + '">' + esc(t.label || ('字幕轨 ' + (i + 1))) + '</option>';
    }).join('');
    sel.value = String(idx || 0);
    sel.style.display = tracks.length > 1 ? '' : 'none';
    if (window.LSelect) window.LSelect.sync(sel);
  }

  function renderSegments(segs, content) {
    var countEl = $('#transcript-count');
    var chaptered = App.subGranularity === 'chapter';
    App.chapters = C.buildChapters ? C.buildChapters(segs, App.subSegmentation) : [];
    var activeChapter = chapterForSegment(App.curSeg);
    updateChapterLabel();
    if (countEl) countEl.textContent = (segs && segs.length ? segs.length : 0) + ' 句'
      + (chaptered && App.chapters.length ? ' · ' + App.chapters.length + ' 章' : '');
    if (!segs || !segs.length) {
      $('#seg-list').innerHTML = '<div class="empty sm">这一期没有字幕时间轴。带 LRC/SRT/VTT 字幕的资源即可逐句跟随；仍可正常播放。</div>';
      return;
    }
    var notes = C.unitState(App.active.id, App.unit.id).notes || {};
    // 盲听 / 听写时答案不进 DOM：只渲染占位符，切回普通模式再整表重建。
    var hidden = !!(window.LModes && window.LModes.answersHidden && window.LModes.answersHidden());
    function row(s, i) {
      return '<div class="seg" data-i="' + i + '">'
        + '<div class="seg-body"><div class="seg-en' + (hidden ? ' seg-masked' : '') + '"' + (hidden ? ' aria-hidden="true"' : '') + '>'
        + (hidden ? '· · · · ·' : wordsHtml(s.en)) + '</div>'
        + (!hidden && s.zh ? '<div class="seg-zh">' + esc(s.zh) + '</div>' : '')
        + (!hidden && notes['s' + i] ? '<div class="seg-note">✎ ' + esc(notes['s' + i]) + '</div>' : '')
        + '</div>'
        + '<div class="seg-meta"><span class="seg-index">#' + (i + 1) + '</span>'
        + '<span class="seg-time">' + fmtMs(s.start) + ' - ' + fmtMs(s.end) + '</span>'
        + '<div class="seg-actions"><button type="button" data-seg-act="speak" data-i="' + i + '" title="朗读这句" aria-label="朗读这句">♪</button>'
        + '<button type="button" data-seg-act="fav" data-i="' + i + '" title="收藏这句" aria-label="收藏这句">☆</button>'
        + (hidden ? '' : '<button type="button" data-seg-act="copy" data-i="' + i + '" title="复制这句" aria-label="复制这句">⧉</button>')
        + '</div></div>'
        + '</div>';
    }
    function rows(start, end) {
      var html = '';
      for (var i = start; i < end; i++) html += row(segs[i], i);
      return html;
    }
    $('#seg-list').innerHTML = chaptered && App.chapters.length
      ? App.chapters.map(function (c, k) {
        return '<section class="seg-chapter' + (c === activeChapter ? ' active' : '') + '" data-start="' + c.start + '" data-end="' + c.end + '">'
          + '<div class="seg-chapter-head" data-chapter="' + k + '" title="跳到本章"><b>'
          + esc(chapterLabel(c, k)) + '</b>'
          + '<span>句 ' + (c.start + 1) + '–' + c.end + '</span></div>'
          + rows(c.start, c.end) + '</section>';
      }).join('')
      : rows(0, segs.length);
    $('#seg-list').classList.toggle('is-chaptered', chaptered);
    applySubMode();
    var activeSeg = $('#seg-list .seg[data-i="' + App.curSeg + '"]') || $('#seg-list .seg');
    if (activeSeg) activeSeg.classList.add('active');
    if (window.LModes) {
      // 隐藏答案时也不做词级装饰：title / 词组标签 / 语法标签同样会泄题。
      if (!hidden) {
        window.LModes.decorate($('#seg-list'), segs, App.unit);
        if (window.LModes.annotationIndex) window.LModes.annotationIndex(App.unit, segs);
      }
    }
  }

  /* 进出听写页时字幕列表与大字幕要一起重建：
     听写中答案不渲染进 DOM，离开后必须恢复原文。 */
  function refreshStudyAnswers(prevTab) {
    if (!App.unit) return;
    if ((prevTab === 'dictation') === (App.tab === 'dictation')) return;
    renderSegments(App.player.segments, App.unit.resolvedContent);
    if (window.LModes) {
      var i = App.player.cur >= 0 ? App.player.cur : 0;
      var seg = App.player.segments[i];
      window.LModes.onSegment(i, seg || null);
      if (window.LStudyUI && seg) window.LStudyUI.cueCard(seg, fmtMs(seg.start) + ' - ' + fmtMs(seg.end), i);
    }
    renderVocabRail();
  }

  function chapterForSegment(i) {
    for (var k = 0; k < App.chapters.length; k++) {
      var c = App.chapters[k];
      if (i >= c.start && i < c.end) return c;
    }
    return null;
  }

  /* 与 APP 对齐：章节入口、章节列表、当前章高亮、循环本章、点击跳转。 */
  function chapterLabel(c, k) { return c.label || ('第 ' + (k + 1) + ' 章'); }
  function currentSegmentIndex() {
    return App.player.cur >= 0 ? App.player.cur : (App.curSeg >= 0 ? App.curSeg : 0);
  }
  function highlightChapterHeads(i) {
    $$('#seg-list .seg-chapter').forEach(function (el) {
      el.classList.toggle('active', i >= Number(el.dataset.start) && i < Number(el.dataset.end));
    });
  }
  function highlightChapterRows() {
    if (!chaptersModalOpen) return;
    var c = chapterForSegment(currentSegmentIndex()), index = App.chapters.indexOf(c);
    $$('#modal-body .chapter-row').forEach(function (el) {
      var on = Number(el.dataset.chapter) === index;
      el.classList.toggle('on', on);
      var btn = el.querySelector && el.querySelector('[data-chapter-loop]');
      if (btn) btn.classList.toggle('on', on && App.player.loop === 'chapter');
    });
  }
  function updateChapterLabel() {
    var btn = $('#btn-chapters'), label = $('#chapter-current');
    if (!btn) return;
    btn.hidden = !(App.chapters && App.chapters.length);
    if (btn.hidden) return;
    var c = chapterForSegment(currentSegmentIndex()) || App.chapters[0];
    if (label) label.textContent = (App.player.loop === 'chapter' ? '章节循环 · ' : '章节 · ')
      + chapterLabel(c, App.chapters.indexOf(c));
    highlightChapterRows();
  }
  function jumpToChapter(k) {
    var c = App.chapters[k], segs = App.player.segments || [];
    if (!c || !segs.length) return;
    var i = Math.max(0, Math.min(c.start, segs.length - 1));
    App.player.cur = i;
    App.player.h.onSegment && App.player.h.onSegment(i, segs[i]);
    afterSeek(App.player.segStart ? App.player.segStart(i) : segs[i].start, function () {
      App.player.play();
    }, true);
    updateChapterLabel();
  }
  function toggleChapterLoop(k) {
    var c = App.chapters[k];
    if (!c) return;
    if (App.player.loop === 'chapter' && chapterForSegment(currentSegmentIndex()) === c) {
      App.player.setLoop('off');
      toast('已取消本章循环');
    } else {
      App.player.setLoop('chapter');
      jumpToChapter(k);
      toast('章节循环：' + chapterLabel(c, k));
    }
    savePlaybackLoop(); updateControls(); openChapters();
  }
  function openChapters() {
    var chapters = App.chapters || [];
    if (!chapters.length) { toast('本课没有章节'); return; }
    var segs = App.player.segments || [];
    var current = chapterForSegment(currentSegmentIndex());
    openModal('章节 · 共 ' + chapters.length + ' 章',
      '<p class="muted sm">点章节从第一句连续播放；点 ↻ 循环本章。</p>'
      + '<div class="catalog-list chapter-list">' + chapters.map(function (c, k) {
        var first = segs[c.start], last = segs[Math.min(c.end, segs.length) - 1];
        var time = fmt(first ? first.start : 0) + ' - ' + fmt(last ? last.end : 0);
        var loopOn = App.player.loop === 'chapter' && current === c;
        return '<div class="cat-row chapter-row' + (current === c ? ' on' : '') + '" data-chapter="' + k + '">'
          + '<button type="button" class="chapter-loop' + (loopOn ? ' on' : '') + '" data-chapter-loop="' + k + '" title="循环本章" aria-label="循环本章">↻</button>'
          + '<span class="cat-no">' + (k + 1) + '</span>'
          + '<span class="cat-title">' + esc(chapterLabel(c, k))
          + '<small class="muted sm"> · ' + (c.end - c.start) + ' 句</small></span>'
          + '<span class="cat-meta">' + time + '</span></div>';
      }).join('') + '</div>');
    chaptersModalOpen = true;
    $('#modal-body').onclick = function (e) {
      var loopBtn = e.target.closest && e.target.closest('[data-chapter-loop]');
      if (loopBtn) {
        e.stopPropagation();
        toggleChapterLoop(parseInt(loopBtn.dataset.chapterLoop, 10));
        return;
      }
      var row = e.target.closest && e.target.closest('[data-chapter]');
      if (!row) return;
      closeModal();
      jumpToChapter(parseInt(row.dataset.chapter, 10));
    };
  }

  function updateGranularityUI() {
    $$('#view-study [data-granularity]').forEach(function (b) {
      var on = b.dataset.granularity === App.subGranularity;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function setSubGranularity(mode) {
    if (mode !== 'sentence' && mode !== 'chapter') return;
    App.subGranularity = mode;
    C.state().settings.subGranularity = mode;
    C.save();
    updateGranularityUI();
    if (App.unit) renderSegments(App.player.segments, App.unit.resolvedContent);
    var i = App.player.cur >= 0 ? App.player.cur : 0;
    if (window.LModes && App.player.segments[i]) window.LModes.onSegment(i, App.player.segments[i]);
  }

  function wordsHtml(en) {
    if (window.LModes && window.LModes.wordsHtml) return window.LModes.wordsHtml(en);
    var s = String(en == null ? '' : en), re = /[A-Za-z][A-Za-z'\-]*/g;
    var out = '', last = 0, m, k = 0;
    while ((m = re.exec(s)) !== null) {
      out += esc(s.slice(last, m.index)) + '<span class="w" data-wi="' + k + '">' + esc(m[0]) + '</span>';
      last = m.index + m[0].length; k++;
    }
    return out + esc(s.slice(last));
  }

  /* 词元 → 句子索引：字幕列表用 .seg[data-i]，当前句卡/视频字幕用 .cue-en[data-seg] */
  function segIndexOfWord(w) {
    var host = w.closest('.seg[data-i]');
    if (host) return parseInt(host.dataset.i, 10);
    host = w.closest('[data-seg]');
    if (host) return parseInt(host.dataset.seg, 10);
    return -1;
  }

  function onSegment(i) {
    if (window.LLearn) window.LLearn.onSegment(i, App.player.segments[i] || null);
    if (window.LCollections) window.LCollections.onContextChange();
    if (i === App.curSeg) return;
    App.curSeg = i;
    updateChapterLabel();
    highlightChapterHeads(i);
    renderVocabRail();
    if (window.LStudyUI && App.player.segments[i]) {
      var sg = App.player.segments[i];
      window.LStudyUI.cueCard(sg, fmtMs(sg.start) + ' - ' + fmtMs(sg.end), i);
    }
    if (window.LModes) window.LModes.onSegment(i, App.player.segments[i] || null);
    $$('#seg-list .seg').forEach(function (el) { el.classList.remove('active'); });
    var el = $('#seg-list .seg[data-i="' + i + '"]');
    if (el) {
      el.classList.add('active');
      var box = $('#seg-list');
      var top = el.offsetTop - box.offsetTop;
      if (top < box.scrollTop || top + el.offsetHeight > box.scrollTop + box.clientHeight) {
        box.scrollTo({ top: Math.max(0, top - 60), behavior: 'smooth' });
      }
    }
    updateNoteHint();
  }

  function onWord(wi) {
    var list = $('#seg-list');
    if (!list) return;
    // 必须先清整张列表：只清 .seg.active 会漏掉刚失去 active 的上一句，
    // 导致每一行的最后一个词永远亮着。
    Array.prototype.forEach.call(list.querySelectorAll('.w.cur'), function (el) {
      el.classList.remove('cur');
    });
    if (wi < 0 || !App.unit || App.curSeg < 0) return;
    var el = list.querySelector('.seg[data-i="' + App.curSeg + '"] .w[data-wi="' + wi + '"]');
    if (el) el.classList.add('cur');
  }

  /* 进度条拖动：按下/移动只更新预览，松手才真正 seek。
     否则连续 input 会不断把 player 置于 _seeking，tick 冻结 onTime，可见进度条一动不动。 */
  function seekRatioFromEvent(e) {
    var wrap = $('#seek-wrap');
    if (!wrap || !wrap.getBoundingClientRect) return null;
    var box = wrap.getBoundingClientRect();
    if (!box || !box.width) return null;
    var x = typeof e.clientX === 'number' ? e.clientX
      : (e.touches && e.touches[0] && typeof e.touches[0].clientX === 'number' ? e.touches[0].clientX : NaN);
    if (!isFinite(x)) return null;
    return Math.min(1, Math.max(0, (x - box.left) / box.width));
  }
  function previewSeek(ratio) {
    var d = App.player.duration();
    if (!isFinite(d) || d <= 0) return;
    var t = d * ratio;
    var seek = $('#seek');
    if (seek) seek.value = String(Math.round(ratio * 1000));
    $('#time-cur').textContent = fmt(t);
    renderSeekProgress(t, d);
  }
  function endSeekScrub(commit) {
    if (!seekScrubbing) return;
    seekScrubbing = false;
    var wrap = $('#seek-wrap'), seek = $('#seek');
    if (wrap) wrap.classList.remove('scrubbing');
    if (seek) seek.classList.remove('scrubbing');
    var d = App.player.duration();
    if (!commit || !isFinite(d) || d <= 0) {
      var t = App.player.media && App.player.media.currentTime || 0;
      if (seek && isFinite(d) && d > 0) seek.value = String(Math.round(t / d * 1000));
      $('#time-cur').textContent = fmt(t);
      renderSeekProgress(t, d);
      return;
    }
    afterSeek(d * (+seek.value) / 1000, null, true);
  }

  function renderSeekProgress(t, d) {
    var valid = isFinite(d) && d > 0;
    var pct = valid ? Math.min(100, Math.max(0, t / d * 100)) : 0;
    var fill = $('#seek-fill'), thumb = $('#seek-thumb');
    if (fill) fill.style.width = pct + '%';
    if (thumb) thumb.style.left = pct + '%';

    var range = valid && App.player.abRange ? App.player.abRange() : null;
    var pendingSeg = App.abPendingA >= 0 ? App.player.segments[App.abPendingA] : null;
    var rangeBox = $('#ab-range'), playedBox = $('#ab-range-played');
    var markerA = $('#ab-marker-a'), markerB = $('#ab-marker-b');
    var visible = !!range && range.end > range.start;
    var pendingVisible = !visible && valid && !!pendingSeg;
    if (rangeBox) rangeBox.style.display = visible ? '' : 'none';
    if (playedBox) playedBox.style.display = visible ? '' : 'none';
    if (markerA) markerA.style.display = visible || pendingVisible ? '' : 'none';
    if (markerB) markerB.style.display = visible ? '' : 'none';
    if (!visible && !pendingVisible) return;

    if (pendingVisible) {
      markerA.style.left = Math.min(100, Math.max(0, pendingSeg.start / d * 100)) + '%';
      return;
    }

    var start = Math.min(100, Math.max(0, range.start / d * 100));
    var end = Math.min(100, Math.max(start, range.end / d * 100));
    var played = Math.min(end, Math.max(start, t / d * 100));
    rangeBox.style.left = start + '%';
    rangeBox.style.width = (end - start) + '%';
    playedBox.style.left = start + '%';
    playedBox.style.width = (played - start) + '%';
    markerA.style.left = start + '%';
    markerB.style.left = end + '%';
  }

  function onTime(t, d) {
    if (window.LLearn) window.LLearn.onTime(t, d, App.player.rate, !!(App.player.media && !App.player.media.paused));
    if (!seekScrubbing) {
      $('#time-cur').textContent = fmt(t);
      var seek = $('#seek');
      if (isFinite(d) && d > 0 && document.activeElement !== seek) seek.value = String(Math.round(t / d * 1000));
      renderSeekProgress(t, d);
    }
    var us = App.unit ? C.progressState(App.active.id, App.unit.id) : null;
    if (us) {
      us.pos = t; us.lastAt = Date.now();
      if (App.player && App.player.cur >= 0) us.seg = App.player.cur;
      if (!us._tick || Date.now() - us._tick > 5000) { us._tick = Date.now(); C.save(); }
    }
  }

  function flashNav() { var b = $('#nav-hint'); if (!b) return; b.classList.add('on'); setTimeout(function () { b.classList.remove('on'); }, 300); }

  /* ---------- 内容面板 ---------- */
  function renderPanel() {
    var u = App.unit, c = App.active;
    var content = u && u.resolvedContent;
    $$('#view-study .tabs .tab').forEach(function (b) { b.classList.toggle('on', b.dataset.tab === App.tab); });
    var box = $('#panel');
    if (window.LLearn && (App.tab === 'dictation' || App.tab === 'shadow')) {
      window.LLearn.renderPanel(App.tab, box); return;
    }
    if (!content && App.tab !== 'notes') {
      box.innerHTML = '<div class="empty sm">这一课没有教材内容（content）。音频与字幕仍可正常使用。</div>'; return;
    }
    var h = '';
    if (App.tab === 'text') {
      var lines = [];
      (content.text || []).forEach(function (t) { (t.lines || []).forEach(function (l) { lines.push(l); }); });
      h = lines.length ? lines.map(function (l, idx) {
        var seg = Number(l.seg != null ? l.seg : l.segment);
        if (!isFinite(seg) || seg < 0) seg = idx;
        return '<div class="line" data-seg="' + seg + '" data-en="' + esc(l.en) + '">'
          + (l.speaker ? '<span class="sp">' + esc(l.speaker) + '</span>' : '')
          + '<div><div class="l-en">' + esc(l.en) + '</div>'
          + (l.zh ? '<div class="l-zh">' + esc(l.zh) + '</div>' : '')
          + (l.note ? '<div class="l-note">' + esc(l.note) + '</div>' : '') + '</div></div>';
      }).join('') : '<p class="muted sm">无课文文本。</p>';
    } else if (App.tab === 'words') {
      var ws = C.filterByLevel(content.words || []);
      h = ws.length ? '<div class="vocab-list">' + ws.map(function (w, index) {
        var seg = Number(w.seg != null ? w.seg : w.segment);
        var context = App.player && isFinite(seg) && seg >= 0 ? App.player.segments[seg] : null;
        return V.renderFull(V.normalizeEntry({ kind: 'words', item: w, index: index }, context));
      }).join('') + '</div>' : '<p class="muted sm">本课没有生词表。</p>';
    } else if (App.tab === 'grammar') {
      var gs = C.filterByLevel((content.grammar || []).concat(content.phrases || []));
      h = gs.length ? gs.map(function (g) {
        return '<div class="entry"><div class="e-h"><b>' + esc(g.title || g.phrase) + '</b></div>'
          + '<div class="e-b">' + esc(g.definition || g.usage || g.structure || '') + '</div></div>';
      }).join('') : '<p class="muted sm">无语法/短语。</p>';
    } else if (App.tab === 'questions') {
      var qs = C.filterByLevel((content.questions || []).concat(content.quiz || []));
      h = qs.length ? qs.map(function (q) {
        return '<details class="entry"><summary>' + esc(q.q) + (q.zh ? ' <small class="muted">' + esc(q.zh) + '</small>' : '') + '</summary>'
          + '<div class="e-b">' + (q.options ? '选项：' + q.options.map(function (o) { return esc(o); }).join(' / ') + '<br>' : '')
          + '答案：' + esc(q.answer != null && q.options ? q.options[q.answer] : (q.a || '')) + (q.aZh ? ' <small>' + esc(q.aZh) + '</small>' : '')
          + (q.hint ? '<br><small class="muted">提示：' + esc(q.hint) + '</small>' : '') + '</div></details>';
      }).join('') : '<p class="muted sm">无提问。</p>';
    } else if (App.tab === 'notes') {
      var us = C.unitState(c.id, u.id), notes = us.notes || {};
      var keys = Object.keys(notes);
      h = '<div class="note-editor"><label>当前句笔记（第 ' + (App.curSeg + 1) + ' 句）</label>'
        + '<textarea id="note-input" class="input" rows="3" placeholder="记点什么…">' + esc(notes['s' + App.curSeg] || '') + '</textarea>'
        + '<button class="btn sm primary" id="note-save">保存笔记</button></div>'
        + '<div class="note-list">' + (keys.length ? keys.map(function (k) {
          var idx = parseInt(k.slice(1), 10);
          return '<div class="note-row"><span class="muted sm">句 ' + (idx + 1) + '</span> ' + esc(notes[k]) + '</div>';
        }).join('') : '<p class="muted sm">还没有笔记。</p>') + '</div>';
    }
    box.innerHTML = h;
  }

  function updateNoteHint() { if (App.tab === 'notes') renderPanel(); }

  /* ---------- 点词查义 ---------- */
  function findUnitEntry(raw, unit, kind, preferredIndex) {
    var content = (unit && (unit.resolvedContent || unit.content)) || {};
    var rawItems = kind === 'words' ? (window.LModes ? window.LModes.unitWords(unit || App.unit) : (content.words || []))
      : kind === 'phrases' ? (content.phrases || []) : (content.grammar || []);
    var items = C.filterByLevel(rawItems);
    var norm = function (v) { return String(v || '').toLowerCase().trim().replace(/\s+/g, ' '); };
    var key = norm(raw);
    var forms = C.wordForms(raw);
    var matches = function (item) {
      if (!item) return false;
      if (kind === 'words') {
        var word = norm(item.word);
        // wordForms 会去掉空格（clean up -> cleanup），多词词条无法靠词形匹配自身；
        // 先做保留空格的整词规范化匹配，否则点开词条会误报「本课生词表未收录」。
        return word === key || forms.indexOf(word) >= 0;
      }
      var values = kind === 'phrases' ? [item.phrase, item.title] : [item.title, item.structure];
      return values.some(function (value) { return norm(value) === key; });
    };
    var preferred = Number(preferredIndex);
    if (preferredIndex != null && String(preferredIndex).trim() !== '' && isFinite(preferred) &&
        preferred >= 0 && Math.floor(preferred) === preferred && matches(items[preferred])) {
      return { kind: kind, item: items[preferred], index: preferred };
    }
    for (var i = 0; i < items.length; i++) {
      if (matches(items[i])) return { kind: kind, item: items[i], index: i };
    }
    return null;
  }
  function findUnitWord(raw, unit) {
    var entry = findUnitEntry(raw, unit, 'words');
    return entry && entry.item || null;
  }
  function wordMeaning(hit) {
    if (!hit) return '';
    if (hit.meanings && hit.meanings.length) return hit.meanings.map(function (m) { return m.meaning; }).join('；');
    return String(hit.meaning || hit.usage || hit.definition || [hit.structure, hit.definition].filter(Boolean).join(' · ') || '');
  }
  function closeWordPop() {
    var popup = $('#word-pop');
    var active = document.activeElement;
    var returnFocus = active === document.body || (active && popup.contains && popup.contains(active));
    popup.classList.remove('show');
    if (returnFocus && wordPopReturnFocus && typeof wordPopReturnFocus.focus === 'function') {
      wordPopReturnFocus.focus();
    }
    wordPopReturnFocus = null;
  }
  function lookupWord(raw, unit, kind, anchor, options) {
    kind = kind === 'phrases' || kind === 'grammar' ? kind : 'words';
    var anchored = !!(anchor && window.LStudyUI);
    if (!anchored) wordPopReturnFocus = document.activeElement;
    var preferredIndex = options && options.preferredIndex != null ? options.preferredIndex
      : anchor && anchor.dataset ? anchor.dataset.vocabIndex : undefined;
    var found = findUnitEntry(raw, unit, kind, preferredIndex);
    var hit = found && found.item || null;
    var currentHit = hit, currentKind = kind;
    var body;
    if (found) {
      var seg = Number(hit.seg != null ? hit.seg : hit.segment);
      var context = App.player && isFinite(seg) && seg >= 0 ? App.player.segments[seg] : null;
      body = V.renderFull(V.normalizeEntry(found, context));
    } else {
      body = '<div class="wp-word">' + esc(raw) + '</div><p class="muted sm">本课生词表未收录。可查看左侧词汇列表或本课生词表。</p>';
    }
    if (anchored) {
      closeWordPop();
      window.LStudyUI.popoverAt(anchor, body, {
        expanded: true, label: raw, previewHtml: options && options.previewHtml,
      });
      return;
    }
    var bodyEl = $('#word-pop-body');
    bodyEl.innerHTML = body;
    bodyEl.onclick = function (e) {
      var examplePlay = e.target.closest('[data-play-seg]');
      if (examplePlay) {
        var segIndex = Number(examplePlay.dataset.playSeg);
        closeWordPop();
        if (isFinite(segIndex) && segIndex >= 0) jumpToSeg(segIndex);
        return;
      }
      var pronunciation = e.target.closest('[data-speak]');
      if (pronunciation) {
        speakVocab(pronunciation.dataset.speak, pronunciation.dataset.accent);
        return;
      }
      var action = e.target.closest('[data-vocab-action]');
      if (action && action.dataset.vocabAction === 'add') {
        addVocab(action.dataset.vocabTitle, currentHit, currentKind);
        closeWordPop();
        return;
      }
      if (action && action.dataset.vocabAction === 'copy') {
        copyVocabTitle(action.dataset.vocabTitle);
        return;
      }
      var legacy = e.target.closest('[data-addword]');
      if (legacy) {
        addVocab(legacy.dataset.addword, currentHit, currentKind);
        closeWordPop();
      }
    };
    $('#word-pop').classList.add('show');
    $('#word-pop-close').focus();
  }
  function addVocab(word, hit, kind) {
    if (typeof hit === 'string' && !kind) { kind = hit; hit = null; }
    kind = kind === 'phrases' || kind === 'grammar' ? kind : 'words';
    var v = C.state().vocab;
    if (v.some(function (x) { return x.word === word && (x.kind || 'words') === kind; })) { toast('已在生词本'); return; }
    hit = hit || (findUnitEntry(word, App.unit, kind) || {}).item || null;
    var current = window.LApp && window.LApp.ctx ? window.LApp.ctx() : {};
    var seg = hit && Number(hit.seg != null ? hit.seg : hit.segment);
    if (!isFinite(seg) || seg < 0) seg = current.curSeg != null ? current.curSeg : App.curSeg;
    var context = App.player && isFinite(seg) && seg >= 0 ? App.player.segments[seg] : null;
    context = context || hit && hit.context || null;
    var entry = Object.assign({}, hit || {}, {
      word: word, kind: kind,
      course: current.course ? current.course.id : (App.active ? App.active.id : ''),
      unit: current.unit ? current.unit.id : (App.unit ? App.unit.id : ''),
      seg: seg, context: context, at: Date.now()
    });
    entry.meaning = wordMeaning(hit) || entry.meaning || '';
    v.push(entry);
    C.save(); C.bump('vocab'); toast('已加入生词本（' + v.length + '）');
  }

  /* ---------- 控制条 ---------- */
  function updateControls() {
    var s = C.state().settings;
    var rateText = App.player.rate.toFixed(1) + 'x';
    var rateBtn = $('#btn-rate');
    var rateSpan = rateBtn.querySelector('.speed-text');
    if (rateSpan) rateSpan.textContent = rateText;
    else rateBtn.textContent = rateText;
    rateBtn.dataset.cap = rateText + ' 倍速';
    var rateLabel = $('#rate-label');
    if (rateLabel) rateLabel.textContent = App.player.rate.toFixed(1) + 'x';
    var loopName = App.loopNames[App.player.loop];
    $('#btn-loop').textContent = loopName.slice(0, 1);
    $('#btn-loop').dataset.cap = loopName;
    var chapterNav = App.player.loop === 'chapter' && (App.player.chapters || []).length;
    var prevLabel = $('#prev-label'), nextLabel = $('#next-label');
    if (prevLabel) prevLabel.textContent = chapterNav ? '上一章' : '上句';
    if (nextLabel) nextLabel.textContent = chapterNav ? '下一章' : '下句';
    var md = window.LModes ? window.LModes.def() : { id: 'both', label: '双语' };
    $('#btn-submode').textContent = MODE_SHORT[md.id] || md.label.slice(0, 1);
    $('#btn-submode').dataset.cap = md.label;
    var abPending = App.abPendingA >= 0 && App.player.loop !== 'ab';
    var abBtn = $('#btn-ab');
    abBtn.classList.toggle('on', App.player.loop === 'ab');
    abBtn.classList.toggle('pending', abPending);
    var abIcon = $('#ab-icon');
    if (abIcon) abIcon.textContent = abPending ? 'B' : 'AB';
    var abLabel = $('#ab-label');
    if (abLabel) abLabel.textContent = abPending ? '选 B' : 'AB';
    abBtn.dataset.cap = abPending ? '设置 B 点' : (App.player.loop === 'ab' ? 'AB 复读·开' : 'AB 复读');
    abBtn.title = abBtn.dataset.cap;
    if ($('#btn-pause-each')) {
      $('#btn-pause-each').textContent = '停';
      $('#btn-pause-each').dataset.cap = s.pauseEach ? '句停·开' : '句停';
      $('#btn-pause-each').classList.toggle('on', !!s.pauseEach);
      $('#btn-vocab-toggle').classList.toggle('on', s.screenVocab !== false);
      $('#btn-vocab-toggle').classList.toggle('btn-blue', s.screenVocab !== false);
      $('#btn-continuous').classList.toggle('on', !!s.autoNext);
      $('#btn-continuous').dataset.cap = s.autoNext ? '连播·开' : '连播';
    }
    var mk = $('#set-mediakey');           // 仅设置弹窗打开时存在
    if (mk) mk.checked = s.mediaKeyNav !== false;
  }

  function applySubMode() {
    App.subMode = window.LModes ? window.LModes.get() : App.subMode;
    if (window.LModes) window.LModes.applyChrome();
  }
  function restorePlaybackLoop(s) {
    var mode = App.loopModes.indexOf(s.loop) >= 0 ? s.loop : 'off';
    if (mode === 'ab') {
      App.abA = Math.max(0, Number(s.abA) || 0);
      App.abB = Math.max(App.abA, Number(s.abB) || 0);
      App.player.setLoop('ab', App.abA, App.abB);
    } else App.player.setLoop(mode);
  }
  function savePlaybackLoop() {
    var s = C.state().settings;
    s.loop = App.player.loop;
    if (App.player.loop === 'ab') { s.abA = App.abA; s.abB = App.abB; }
    C.save();
  }
  function cycleLoop() {
    var i = App.loopModes.indexOf(App.player.loop);
    var mode = App.loopModes[(i + 1) % App.loopModes.length];
    if (mode === 'ab') {
      var count = App.player.segments.length;
      App.abA = count ? Math.max(0, Math.min(App.curSeg, count - 1)) : 0;
      App.abB = count ? Math.min(count - 1, App.abA + 1) : 0;
      App.player.setLoop('ab', App.abA, App.abB);
      if (count) {
        afterSeek(App.player.segments[App.abA].start, function () { App.player.play(); });
      }
    } else App.player.setLoop(mode);
    savePlaybackLoop(); updateABInfo(); updateControls();
  }
  function updateABInfo() {
    if (App.player.loop !== 'ab') return;
    App.abA = App.player.loopA;
    App.abB = App.player.loopB;
  }
  function cycleRate() {
    var i = App.rates.indexOf(App.player.rate);
    var r = App.rates[(i + 1) % App.rates.length];
    App.player.setRate(r);
    C.state().settings.rate = r; C.save(); updateControls();
  }
  function cycleSubMode() {
    if (!window.LModes) return;
    var ids = window.LModes.list().map(function (m) { return m.id; });
    var cur = window.LModes.get();
    window.LModes.set(ids[(ids.indexOf(cur) + 1) % ids.length]);
    updateControls();
  }

  function exactMatchSegByText(en) {
    var segs = App.player.segments || [];
    var key = String(en).toLowerCase().replace(/[^a-z0-9 ]/g, '').trim();
    if (!key) return -1;
    for (var i = 0; i < segs.length; i++) {
      var s = String(segs[i].en).toLowerCase().replace(/[^a-z0-9 ]/g, '').trim();
      if (s === key) return i;
    }
    return -1;
  }

  function normSegText(en) {
    return String(en == null ? '' : en).toLowerCase().replace(/[^a-z0-9 ]/g, '').trim();
  }

  function resolveExampleSeg(en, hintSeg) {
    var segs = App.player.segments || [];
    var key = normSegText(en);
    if (!key) return -1;
    // 教材条目自带 seg 时先校验：只有该句确实包含这段引用才采信，
    // 避免音轨分段与教材不同步时把例句点到错误的句子上。
    var hint = Number(hintSeg);
    if (isFinite(hint) && hint >= 0 && hint < segs.length) {
      var h = normSegText(segs[hint].en);
      if (h === key || (key.length >= 40 && h.indexOf(key) === 0)
          || (h.length >= 40 && key.indexOf(h) === 0)) return hint;
    }
    var exact = exactMatchSegByText(en);
    if (exact >= 0) return exact;
    // 例句通常是原文整句；部分教材把长句截断到 200 字符，此时按前缀匹配。
    if (key.length < 40) return -1;
    for (var i = 0; i < segs.length; i++) {
      var s = normSegText(segs[i].en);
      if (s.indexOf(key) === 0) return i;
    }
    return -1;
  }

  function lineSegIndex(line) {
    var segs = App.player.segments || [];
    var en = String(line.dataset.en || '');
    var seg = Number(line.dataset.seg);
    if (isFinite(seg) && seg >= 0 && segs[seg]
        && String(segs[seg].en).trim() === en.trim()) return seg;
    var all = $$('#panel .line');
    var idx = all.indexOf(line);
    if (idx >= 0 && segs[idx] && String(segs[idx].en).trim() === en.trim()) return idx;
    return exactMatchSegByText(en);
  }

  /* ================= 难度勾选（学习页 / PDF 共用） ================= */
  function levelPickerHtml(prefix) {
    return '<div class="set-row level-picks">'
      + C.CEFR_LEVELS.map(function (lv) {
        return '<label><input type="checkbox" id="' + prefix + '-' + lv + '" data-level="' + lv + '"'
          + (C.levelEnabled(lv) ? ' checked' : '') + '> ' + lv + '</label>';
      }).join('') + '</div>';
  }
  function readLevelPicker(prefix) {
    var picked = {};
    C.CEFR_LEVELS.forEach(function (lv) {
      var box = $('#' + prefix + '-' + lv);
      picked[lv] = !box || box.checked !== false;
    });
    return picked;
  }
  function refreshAfterLevelChange() {
    if (App.unit) {
      renderSegments(App.player.segments, App.unit.resolvedContent);
      renderPanel();
    }
  }
  function openLevelFilter() {
    openModal('难度筛选',
      '<p class="muted sm">默认全选；取消勾选后，只显示所选难度的词条、短语与语法。未标注难度的旧教材仍会显示。</p>'
      + levelPickerHtml('study-level')
      + '<div class="set-row"><button class="btn primary" id="level-filter-done">完成</button></div>');
    $$('#modal .level-picks input[data-level]').forEach(function (box) {
      box.onchange = function () {
        C.setLevels(readLevelPicker('study-level'));
        refreshAfterLevelChange();
      };
    });
    $('#level-filter-done').onclick = closeModal;
  }

  /* ================= 设置 / 帮助 / 数据 ================= */
  function showSettings() {
    var s = C.state().settings;
    openModal('设置与数据',
      '<h4>播放</h4>'
      + '<div class="set-row"><label><input type="checkbox" id="set-mediakey"> 媒体键 / 锁屏「上一首·下一首」= 上一句·下一句</label></div>'
      + '<p class="muted sm">关闭后，锁屏的上一首/下一首交给系统默认行为。播放/暂停与进度条仍由本应用接管。</p>'
      + '<div class="set-row"><label><input type="checkbox" id="set-pauseeach"> 句停：每句播完自动暂停</label></div>'
      + '<div class="set-row"><label><input type="checkbox" id="set-autonext"> 一期播完自动进入下一期</label></div>'
      + '<h4>字幕</h4>'
      + '<div class="set-row"><label>字幕位置 <select class="sel" id="set-subpos">'
      + '<option value="inside"' + (s.subPos !== 'below' ? ' selected' : '') + '>画面内</option>'
      + '<option value="below"' + (s.subPos === 'below' ? ' selected' : '') + '>画面下方</option></select></label></div>'
      + '<div class="set-row"><label>字幕字号 <input type="range" id="set-subscale" min="75" max="180" step="5" value="' + Math.round((s.subScale || 1) * 100) + '"> <span id="set-subscale-v">' + Math.round((s.subScale || 1) * 100) + '%</span></label></div>'
      + '<div class="set-row"><label><input type="checkbox" id="set-wordhighlight"> 词级高亮（需要字幕带真实词级时间轴）</label></div>'
      + '<div class="set-row"><label>词高亮偏移 <input type="range" id="set-woffset" min="-500" max="500" step="20" value="' + Math.round((s.wordOffset || 0) * 1000) + '"> <span id="set-woffset-v">' + Math.round((s.wordOffset || 0) * 1000) + 'ms</span></label></div>'
      + '<p class="muted sm">词级时间轴与音轨有偏差时，用它整体前移/后移高亮。</p>'
      + '<h4>难度筛选</h4>'
      + '<p class="muted sm">默认全选；取消勾选后，学习页、字幕讲解与 PDF 导出都只显示所选难度。未标注难度的旧教材仍会显示。</p>'
      + levelPickerHtml('set-level')
      + '<h4>资源同步</h4>'
      + '<div class="set-row"><input id="set-syncbase" class="input" placeholder="http://langsync.local:31366" value="' + esc(s.syncBase || '') + '">'
      + '<button class="btn sm" id="set-syncsave">保存</button><button class="btn sm ghost" id="set-syncopen">浏览</button></div>'
      + '<div class="set-row"><label><input type="checkbox" id="set-auto-sync"> 自动检查教材更新（每 5 分钟；回到页面时也会检查）</label></div>'
      + '<div class="set-row"><button class="btn sm ghost" id="set-clearcache">清除已缓存期数据</button>'
      + '<button class="btn sm ghost" id="set-export">导出学习数据</button>'
      + '<button class="btn sm" id="set-import">导入学习数据</button>'
      + '<button class="btn sm ghost danger" id="set-clear">清空全部数据</button></div>'
      + '<p class="muted sm">学习数据（进度、笔记、生词、错题、统计、设置）保存在本机浏览器；课程包、同步期数据、媒体与录音保存在 IndexedDB。本应用无账号、无上传。</p>');
    updateControls();
    $('#set-wordhighlight').checked = s.wordHighlight === true;
    $('#set-mediakey').onchange = function () { C.state().settings.mediaKeyNav = this.checked; C.save(); };
    $('#set-pauseeach').onchange = function () {
      C.state().settings.pauseEach = this.checked; C.save();
      if (window.LModes) window.LModes.applyPlayback();
      updateControls();
    };
    $('#set-autonext').onchange = function () { C.state().settings.autoNext = this.checked; C.save(); };
    $('#set-wordhighlight').onchange = function () { C.state().settings.wordHighlight = this.checked; C.save(); };
    $('#set-subpos').onchange = function () {
      if (window.LModes) window.LModes.setSubPos(this.value);
      updateControls();
    };
    $('#set-subscale').oninput = function () {
      $('#set-subscale-v').textContent = this.value + '%';
      if (window.LModes) window.LModes.setSubScale(+this.value / 100);
    };
    $('#set-woffset').oninput = function () {
      $('#set-woffset-v').textContent = this.value + 'ms';
      C.state().settings.wordOffset = (+this.value) / 1000; C.save();
    };
    $$('#modal .level-picks input[data-level]').forEach(function (box) {
      box.onchange = function () {
        C.setLevelEnabled(box.dataset.level, box.checked);
        refreshAfterLevelChange();
      };
    });
    $('#set-syncsave').onclick = function () {
      window.LSync.setBase($('#set-syncbase').value.trim());
      renderSyncStrip();
      toast('同步地址已保存');
    };
    var autoBox = $('#set-auto-sync');
    autoBox.checked = (C.state().sync || {}).autoUpdate !== false;
    autoBox.onchange = function () {
      C.state().sync.autoUpdate = this.checked;
      C.save();
      renderSyncStrip();
      if (this.checked) autoSyncMaterials(true);
    };
    $('#set-syncopen').onclick = function () { closeModal(); showSyncPanel(); };
    $('#set-clearcache').onclick = function () {
      if (!confirm('清除已缓存的期数据（媒体与字幕）？学习进度保留。')) return;
      if (App.player) App.player.pause();
      C.clearMediaCache().then(function () { location.reload(); })
        .catch(function (e) { toast('清除失败：' + e.message, 4200); });
    };
    $('#set-export').onclick = function () { download('lingua-backup.json', C.exportState()); };
    $('#set-import').onclick = function () { $('#file-data').click(); };
    $('#set-clear').onclick = function () {
      if (!confirm('清空所有课程与学习数据？此操作不可撤销。')) return;
      if (App.player) App.player.pause();
      C.clearAllData().then(function () {
        localStorage.removeItem('lingua.v1');
        location.reload();
      }).catch(function (e) { toast('清空失败：' + e.message, 4200); });
    };
  }

  function showHelp() {
    openModal('关于与使用说明',
      '<h4>内容从哪来</h4><p class="muted sm">本应用<b>不内置、不托管、不分发任何教材</b>。推荐连自建「资源同步服务器」，按「系列 → 期」拉取；课程导入与制作请前往顶栏「⋯」里的「管理台」。所有内容版权归原作者，仅供个人学习使用。</p>'
      + '<h4>资源同步服务器</h4><ul class="sm muted">'
      + '<li>首页「资源站课程」直接列出后端已有课程包；「浏览资源站课程」打开同一列表。默认地址 <code>http://langsync.local:31366</code>。</li>'
      + '<li>每一期的字幕与重点词<b>按需拉取</b>，拉取后写进 IndexedDB；再点「缓存本期 / 缓存整季」，媒体也落到本机，断网可播。</li>'
      + '<li>无需另起服务：<code>python backend/run.py --port 31366 --mdns-name langsync</code> 已同时提供课程包与「系列 → 期」接口；预制作：<code>python lingua-sync/tools/prepare_episode.py --series xxx --media a.mp4 --subs a.srt</code>。</li>'
      + '<li>课程结构与字幕由 <code>/api/course?path=…</code> 给出，包内字幕与音频由 <code>/api/course-file?p=…&f=…</code> 读取（音频支持 Range）。学习网站不复制、不转换教材文件。</li></ul>'
      + '<h4>六种练习模式</h4><ul class="sm muted">'
      + '<li><b>双语 / 仅原文 / 仅译文</b>：逐步减少提示；大字幕可放在画面内或画面下方。</li>'
      + '<li><b>挖空</b>：按确定性比例遮住实词，点词揭示。工具栏「挖空 1/2/3」调比例。</li>'
      + '<li><b>盲听</b>：隐藏全部文字，只靠耳朵（快捷键 <code>B</code>）。</li>'
      + '<li><b>跟读</b>：自动开句停，听一句说一句；配合录音面板回听（快捷键 <code>S</code>）。</li></ul>'
      + '<h4>逐句控制</h4><ul class="sm muted">'
      + '<li><b>句停</b>：每句播完自动暂停在下一句起点（<code>K</code>）；<b>循环次数</b>：当前句播 N 次后自动往下，0 为无限。</li>'
      + '<li><b>A-B 复读</b>：循环模式里设 A/B 两句为区间；倍速 0.75–2×；词高亮偏移可校准时间轴误差。</li>'
      + '<li>界面按钮、键盘 ← →、锁屏/耳机媒体键都走同一个「上一句/下一句」；视频支持画中画。</li></ul>'
      + '<h4>学习闭环</h4><ul class="sm muted">'
      + '<li><b>听写</b>（<code>D</code>）：隐藏原文 → 输入比对 → 差异词标红，错词自动进错题集。</li>'
      + '<li><b>跟读回放</b>：录一遍，原声与自己的录音可分别回放或回声对比。<b>只回放，不打分、不上传</b>。</li>'
      + '<li><b>学习台账</b>：今日时长、连续天数、生词本、错题集、收藏夹、播单、全文搜索，都可回跳到那一句。</li>'
      + '<li><b>学习方法</b>：顶部入口给出 Echo / Shadowing / 100LS / 深度精听四套练法，点「开始练」自动套用对应模式与开关。</li></ul>'
      + '<p class="muted sm">PWA 可添加到主屏。课程包、逐期数据、媒体与录音保存在 IndexedDB；学习进度与偏好保存在 localStorage，无账号、无上传。</p>');
  }

  function downloadBlob(name, blob) {
    var a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name;
    a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
  }
  function download(name, text) {
    downloadBlob(name, new Blob([text], { type: 'application/json' }));
  }

  /* ---------- PDF 导出：纯前端生成图片式 PDF，不依赖打印对话框 ----------
     每页先画到 canvas（中文由系统字体渲染），再以 JPEG 嵌入手写 PDF 对象。
     这样无需外部库、无需联网，也不会被 WebView 禁用 window.print() 卡住。 */
  function pdfWrapText(ctx, text, maxWidth) {
    var tokens = String(text == null ? '' : text).match(/[\u3400-\u9fff\u3000-\u303f]|[^\s\u3400-\u9fff\u3000-\u303f]+|\s+/g) || [];
    var expanded = [];
    tokens.forEach(function (tok) {
      if (/^\s+$/.test(tok) || ctx.measureText(tok).width <= maxWidth) { expanded.push(tok); return; }
      for (var i = 0; i < tok.length; i++) expanded.push(tok.charAt(i));
    });
    var lines = [], line = '';
    expanded.forEach(function (tok) {
      if (/^\s+$/.test(tok) && !line) return;
      var next = line + tok;
      if (line && ctx.measureText(next).width > maxWidth) {
        lines.push(line.replace(/\s+$/, ''));
        line = /^\s+$/.test(tok) ? '' : tok;
      } else line = next;
    });
    if (line) lines.push(line.replace(/\s+$/, ''));
    return lines.length ? lines : [''];
  }

  /* 讲解配色：词 = 橙、短语 = 紫、语法 = 青绿；与学习页词高亮的语义一致。 */
  var PDF_ANN_STYLE = {
    words: { fg: '#B54708', bg: '#FDEBD2' },
    phrases: { fg: '#6D28D9', bg: '#EDE9FE' },
    grammar: { fg: '#0F766E', bg: '#D8F0EA' },
    note: { fg: '#9A3412', bg: '#FFE7D0' }
  };
  function pdfAnnotationColor(seg, wi, word) {
    if (!window.LModes || !window.LModes.explainAt) return null;
    var list;
    try { list = window.LModes.explainAt(seg, wi, word) || []; } catch (e) { return null; }
    if (!list.length) return null;
    return PDF_ANN_STYLE[list[0].kind] || PDF_ANN_STYLE.words;
  }
  /* 按 C.wordTokens 相同的词序切块，方便给命中讲解索引的单词上色。 */
  function pdfRichChunks(text, seg) {
    var s = String(text == null ? '' : text), re = /[A-Za-z][A-Za-z'\-]*/g;
    var chunks = [], last = 0, wi = 0, m;
    while ((m = re.exec(s)) !== null) {
      if (m.index > last) chunks.push({ text: s.slice(last, m.index), color: null });
      chunks.push({ text: m[0], color: pdfAnnotationColor(seg, wi, m[0]) });
      wi++; last = m.index + m[0].length;
    }
    if (last < s.length) chunks.push({ text: s.slice(last), color: null });
    return chunks;
  }
  function pdfRichLayout(ctx, chunks, maxWidth, font) {
    ctx.font = font;
    var lines = [], line = [], width = 0;
    chunks.forEach(function (chunk) {
      var w = ctx.measureText(chunk.text).width;
      if (line.length && width + w > maxWidth) { lines.push(line); line = []; width = 0; }
      line.push({ text: chunk.text, x: width, w: w, color: chunk.color });
      width += w;
    });
    if (line.length) lines.push(line);
    return lines;
  }
  function pdfDrawRich(ctx, lines, x, y, lineHeight, baseColor, font) {
    ctx.font = font;
    lines.forEach(function (line, row) {
      line.forEach(function (part) {
        if (part.color) {
          ctx.fillStyle = part.color.bg;
          ctx.fillRect(x + part.x - 2, y + row * lineHeight - 24, part.w + 4, 30);
          ctx.fillStyle = part.color.fg;
        } else ctx.fillStyle = baseColor;
        ctx.fillText(part.text, x + part.x, y + row * lineHeight);
      });
    });
  }
  /* 预先算好某页讲解框的高度，正文分页时按它让位，保证讲解当页完整呈现。 */
  function pdfExplainLayout(ctx, entries, innerWidth) {
    var rows = [], total = 56;
    (entries || []).forEach(function (e) {
      var head = String(e.title || '讲解').slice(0, 30) + '  ';
      ctx.font = '700 18px "Microsoft YaHei",sans-serif';
      var hw = ctx.measureText(head).width, inline = hw < 300;
      ctx.font = '400 17px "Microsoft YaHei",sans-serif';
      var detail = String(e.detail || '');
      if (detail.length > 110) detail = detail.slice(0, 110) + '…';
      var lines = pdfWrapText(ctx, detail, inline ? Math.max(160, innerWidth - 60 - hw) : innerWidth - 44);
      if (lines.length > 2) { lines = lines.slice(0, 2); lines[1] = lines[1].replace(/…?$/, '…'); }
      var count = inline ? Math.max(1, lines.length) : 1 + Math.max(1, lines.length);
      var height = count * 22 + 8;
      rows.push({
        head: head, headW: hw, inline: inline, lines: lines,
        color: PDF_ANN_STYLE[e.kind] || PDF_ANN_STYLE.note, height: height
      });
      total += height;
    });
    return { height: total, rows: rows };
  }
  function pdfEntryDetail(entry) {
    var e = V && V.normalizeEntry ? V.normalizeEntry(entry, null) : null;
    if (!e) return '';
    var parts = [], m = e.meanings && e.meanings[0];
    if (e.phonetic) parts.push(e.phonetic);
    if (m && m.pos) parts.push(m.pos);
    if (m && m.meaning) parts.push(m.meaning);
    else if (m && m.definitionEn) parts.push(m.definitionEn);
    if (e.structure && e.structure !== e.title) parts.push(e.structure);
    if (e.note && parts.indexOf(e.note) < 0) parts.push(e.note);
    return parts.join(' · ').replace(/\s+/g, ' ').trim();
  }
  function pdfCollectExplanations(segs, content) {
    var out = [], seen = Object.create(null);
    function add(seg, kind, title, detail) {
      if (!isFinite(seg) || seg < 0 || !detail) return;
      var key = kind + ':' + seg + ':' + title;
      if (seen[key]) return;
      seen[key] = true;
      out.push({ seg: seg, kind: kind, title: title, detail: String(detail) });
    }
    [['words', '词汇'], ['phrases', '短语'], ['grammar', '语法']].forEach(function (group) {
      C.filterByLevel(content && content[group[0]] || []).forEach(function (item, i) {
        if (!item) return;
        var seg = Number(item.seg != null ? item.seg : item.segment);
        var entry = { kind: group[0], item: item, index: i };
        var title = V.normalizeEntry ? V.normalizeEntry(entry, null).title : (item.word || item.phrase || item.title);
        add(seg, group[0], title || group[1], pdfEntryDetail(entry));
      });
    });
    (content && content.text || []).forEach(function (part) {
      (part.lines || []).forEach(function (l) {
        var seg = Number(l.seg != null ? l.seg : l.segment);
        if (l.note) add(seg, 'note', '讲解 · 第 ' + (seg + 1) + ' 句', l.note);
      });
    });
    var state = App.active && App.unit ? C.unitState(App.active.id, App.unit.id) : null;
    var notes = state && state.notes || {};
    Object.keys(notes).forEach(function (key) {
      if (key.charAt(0) !== 's' || !notes[key]) return;
      var seg = Number(key.slice(1));
      add(seg, 'note', '笔记 · 第 ' + (seg + 1) + ' 句', notes[key]);
    });
    return out;
  }
  function pdfJpeg(canvas) {
    var data = canvas.toDataURL('image/jpeg', 0.85);
    if (data.indexOf('data:image/jpeg') !== 0) throw new Error('画布编码失败');
    var bin = atob(data.slice(data.indexOf(',') + 1));
    var bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i) & 255;
    return { bytes: bytes, w: canvas.width, h: canvas.height };
  }
  function pdfBuild(images) {
    var chunks = [], size = 0, offsets = [];
    function ascii(s) {
      var b = new Uint8Array(s.length);
      for (var i = 0; i < s.length; i++) b[i] = s.charCodeAt(i) & 255;
      return b;
    }
    function put(v) {
      var b = typeof v === 'string' ? ascii(v) : v;
      chunks.push(b); size += b.length;
    }
    var pw = 595.28, ph = 841.89, n = images.length, i;
    put('%PDF-1.4\n%' + String.fromCharCode(226, 227, 207, 211) + '\n');
    offsets[1] = size;
    put('1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n');
    var kids = [];
    for (i = 0; i < n; i++) kids.push((3 + i * 3) + ' 0 R');
    offsets[2] = size;
    put('2 0 obj\n<< /Type /Pages /Kids [' + kids.join(' ') + '] /Count ' + n + ' >>\nendobj\n');
    for (i = 0; i < n; i++) {
      var img = images[i], pageId = 3 + i * 3, contentId = pageId + 1, imageId = pageId + 2;
      var content = 'q ' + pw + ' 0 0 ' + ph + ' 0 0 cm /Im0 Do Q\n';
      offsets[pageId] = size;
      put(pageId + ' 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ' + pw + ' ' + ph
        + '] /Resources << /XObject << /Im0 ' + imageId + ' 0 R >> >> /Contents ' + contentId + ' 0 R >>\nendobj\n');
      offsets[contentId] = size;
      put(contentId + ' 0 obj\n<< /Length ' + content.length + ' >>\nstream\n' + content + 'endstream\nendobj\n');
      offsets[imageId] = size;
      put(imageId + ' 0 obj\n<< /Type /XObject /Subtype /Image /Width ' + img.w + ' /Height ' + img.h
        + ' /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ' + img.bytes.length + ' >>\nstream\n');
      put(img.bytes);
      put('\nendstream\nendobj\n');
    }
    var total = 2 + 3 * n, xref = size;
    put('xref\n0 ' + (total + 1) + '\n0000000000 65535 f \n');
    for (i = 1; i <= total; i++) put(('0000000000' + offsets[i]).slice(-10) + ' 00000 n \n');
    put('trailer\n<< /Size ' + (total + 1) + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n');
    var out = new Uint8Array(size), at = 0;
    chunks.forEach(function (b) { out.set(b, at); at += b.length; });
    return out;
  }
  function openPdfOptions() {
    if (!App.active || !App.unit) { toast('请先打开一期课程'); return; }
    openModal('导出 PDF',
      '<p class="muted sm">生成左右双栏讲义，直接下载 PDF 文件；讲解会完整放在对应页面。</p>'
      + '<div class="set-row"><label><input type="checkbox" id="pdf-opt-header" checked> 每页显示表头（取消后仅保留第一页）</label></div>'
      + '<p class="muted sm">难度默认全选；取消勾选可只导出所选难度的词条、短语和语法讲解。</p>'
      + levelPickerHtml('pdf-level')
      + '<div class="set-row"><button class="btn primary" id="pdf-opt-run">导出 PDF</button></div>');
    $('#pdf-opt-run').onclick = function () {
      var box = $('#pdf-opt-header');
      C.setLevels(readLevelPicker('pdf-level'));
      closeModal();
      exportUnitPdf({ header: !box || box.checked !== false });
    };
  }
  function exportUnitPdf(options) {
    if (!App.active || !App.unit) { toast('请先打开一期课程'); return; }
    try {
      if (!window.Blob || !window.URL || !URL.createObjectURL) { toast('当前浏览器不支持直接导出 PDF'); return; }
      var showHeader = !options || options.header !== false;
      var W = 1240, H = 1754, M = 64, BAND = 132, INNER = W - 2 * M;
      var NUM_W = 46, GUTTER = 36, COL_W = (INNER - NUM_W - GUTTER) / 2;
      var LEFT_X = M + NUM_W, RIGHT_X = LEFT_X + COL_W + GUTTER;
      var PAGE_BOTTOM = H - 52;
      var pages = [], pageInfo = [], ctx, y, first = -1, last = -1;
      var pageEntries = [], pageExplain = { height: 0, rows: [] };
      var courseTitle = App.active.title || '课程', unitTitle = App.unit.title || '本期';
      var title = courseTitle + ' / ' + unitTitle;
      var content = App.unit.resolvedContent || App.unit.content || {};
      var segs = (App.player.segments || []).slice();
      if (!segs.length) {
        segs = (content.text || []).reduce(function (all, part) {
          (part.lines || []).forEach(function (l) {
            all.push({ start: 0, end: 0, en: l.en || '', zh: l.zh || '' });
          });
          return all;
        }, []);
      }
      if (window.LModes && window.LModes.annotationIndex) {
        try { window.LModes.annotationIndex(App.unit, segs); } catch (e) {}
      }
      var explanations = pdfCollectExplanations(segs, content);
      function entriesFor(seg) {
        return explanations.filter(function (e) { return e.seg === seg; });
      }
      function flushPage() {
        if (ctx && first >= 0) pageInfo.push({ start: first, end: last, layout: pageExplain });
      }
      function startPage() {
        flushPage();
        var withHeader = showHeader || pages.length === 0;
        var canvas = document.createElement('canvas');
        canvas.width = W; canvas.height = H;
        ctx = canvas.getContext && canvas.getContext('2d');
        if (!ctx || !ctx.fillText || !ctx.measureText || !canvas.toDataURL) throw new Error('无法创建 PDF 画布');
        ctx.fillStyle = '#FFFFFF'; ctx.fillRect(0, 0, W, H);
        if (withHeader) {
          ctx.fillStyle = '#FCE9CE'; ctx.fillRect(0, 0, W, BAND);
          ctx.fillStyle = '#9A6B2F';
          ctx.font = '600 17px "Microsoft YaHei","PingFang SC",Arial,sans-serif';
          if (ctx.textAlign) ctx.textAlign = 'center';
          ctx.fillText(courseTitle + ' · 学习笔记', W / 2, 38);
          var fs = 33, font = '700 ' + fs + 'px "Microsoft YaHei","PingFang SC",sans-serif';
          ctx.font = font;
          while (ctx.measureText(unitTitle).width > INNER - 60 && fs > 22) {
            fs--; font = '700 ' + fs + 'px "Microsoft YaHei","PingFang SC",sans-serif'; ctx.font = font;
          }
          ctx.fillStyle = '#262626'; ctx.fillText(unitTitle, W / 2, 88);
          if (ctx.textAlign) ctx.textAlign = 'left';
          ctx.fillStyle = '#E3BE83'; ctx.fillRect(M, BAND - 2, INNER, 2);
          ctx.fillStyle = '#8A6A45'; ctx.font = '500 16px "Microsoft YaHei",Arial,sans-serif';
          ctx.fillText('共 ' + segs.length + ' 句 · 双语对照', M, BAND + 28);
        }
        pages.push(canvas);
        y = withHeader ? BAND + 62 : M + 24;
        first = -1; last = -1;
        pageEntries = []; pageExplain = { height: 0, rows: [] };
      }
      function separator(at) {
        if (ctx.setLineDash) ctx.setLineDash([3, 6]);
        ctx.strokeStyle = '#E7E0D3'; ctx.beginPath();
        ctx.moveTo(M, at); ctx.lineTo(W - M, at); ctx.stroke();
        if (ctx.setLineDash) ctx.setLineDash([]);
      }
      function drawSeg(s, i) {
        var en = String(s.en || ''), zh = String(s.zh || '');
        var enFont = '400 24px "Microsoft YaHei",Arial,sans-serif';
        var enLines = pdfRichLayout(ctx, pdfRichChunks(en, i), COL_W, enFont);
        var zhFont = '400 21px "Microsoft YaHei","PingFang SC",sans-serif';
        ctx.font = zhFont;
        var zhLines = pdfWrapText(ctx, zh + (en ? '  (' + fmt(s.start) + ')' : ''), COL_W);
        var rowH = Math.max(enLines.length * 34, zhLines.length * 30) + 26;
        var candidate = pageEntries.concat(entriesFor(i).filter(function (e) { return pageEntries.indexOf(e) < 0; }));
        var layout = pdfExplainLayout(ctx, candidate, INNER);
        if (first >= 0 && y + rowH > PAGE_BOTTOM - layout.height - 18) startPage();
        if (first < 0) {
          pageEntries = entriesFor(i);
          pageExplain = pdfExplainLayout(ctx, pageEntries, INNER);
        } else {
          pageEntries = candidate;
          pageExplain = layout;
        }
        first = first < 0 ? i : first;
        last = i;
        ctx.fillStyle = '#C18536'; ctx.font = '700 18px Arial,sans-serif';
        ctx.fillText(String(i + 1), M, y + 25);
        pdfDrawRich(ctx, enLines, LEFT_X, y + 25, 34, '#24272E', enFont);
        ctx.font = zhFont; ctx.fillStyle = '#4B4B4B';
        zhLines.forEach(function (text, k) { ctx.fillText(text, RIGHT_X, y + 25 + k * 30); });
        separator(y + rowH - 12);
        y += rowH;
      }
      startPage();
      if (segs.length) segs.forEach(drawSeg);
      else {
        ctx.fillStyle = '#8A6A45'; ctx.font = '400 22px "Microsoft YaHei",sans-serif';
        ctx.fillText('本课暂无字幕与课文内容。', M, y + 30);
      }
      flushPage();
      pages.forEach(function (page, pi) {
        ctx = page.getContext && page.getContext('2d');
        if (!ctx) return;
        var layout = (pageInfo[pi] && pageInfo[pi].layout) || { height: 0, rows: [] };
        if (layout.rows.length) {
          var boxY = PAGE_BOTTOM - layout.height;
          ctx.fillStyle = '#FFF4E6'; ctx.fillRect(M, boxY, INNER, layout.height);
          ctx.fillStyle = '#E6A64B'; ctx.fillRect(M, boxY, 6, layout.height);
          ctx.fillStyle = '#8A5A20'; ctx.font = '700 20px "Microsoft YaHei",sans-serif';
          ctx.fillText('本页讲解', M + 22, boxY + 30);
          var yy = boxY + 56;
          layout.rows.forEach(function (row) {
            ctx.fillStyle = row.color.fg; ctx.font = '700 18px "Microsoft YaHei",sans-serif';
            ctx.fillText(row.head, M + 22, yy);
            ctx.fillStyle = '#5B4B3A'; ctx.font = '400 17px "Microsoft YaHei",sans-serif';
            var dx = row.inline ? M + 22 + row.headW : M + 22, dy = row.inline ? yy : yy + 22;
            row.lines.forEach(function (text, k) { ctx.fillText(text, dx, dy + k * 22); });
            yy += row.height;
          });
        }
        ctx.fillStyle = '#9A7A50';
        ctx.font = '400 15px "Microsoft YaHei",Arial,sans-serif';
        ctx.fillText(String(courseTitle).slice(0, 28), M, H - 22);
        if (ctx.textAlign) ctx.textAlign = 'center';
        ctx.fillText('第 ' + (pi + 1) + ' / ' + pages.length + ' 页', W / 2, H - 22);
        if (ctx.textAlign) ctx.textAlign = 'left';
        var lx = W - M - 244, labels = [['词汇', '#B54708'], ['短语', '#6D28D9'], ['语法', '#0F766E']];
        labels.forEach(function (pair, k) {
          ctx.fillStyle = pair[1]; ctx.fillRect(lx + k * 82, H - 34, 10, 10);
          ctx.fillStyle = '#8A7A65'; ctx.fillText(pair[0], lx + k * 82 + 14, H - 22);
        });
      });
      var images = pages.map(pdfJpeg);
      var pdf = pdfBuild(images);
      var name = (title + '.pdf').replace(/[\\/:*?"<>|]/g, '_');
      downloadBlob(name, new Blob([pdf], { type: 'application/pdf' }));
      toast('PDF 已导出：' + pages.length + ' 页 · 双栏讲义');
    } catch (err) {
      toast('PDF 导出失败：' + (err && err.message || err), 4200);
    }
  }

  /* ---------- 视图 / 弹窗 ---------- */
  var lastView = 'library';
  var viewHistoryDepth = 0;
  var restoringView = false;

  function showViewRaw(v) {
    var on = $$('.view.on')[0];
    if (on) lastView = on.id.replace('view-', '');
    if (lastView === 'study' && v !== 'study') {
      if (window.LCollections && window.LCollections.isQueueActive()) window.LCollections.stopQueue(true);
      else if (App.player) App.player.pause();
    }
    $$('.view').forEach(function (el) { el.classList.remove('on'); });
    $('#view-' + v).classList.add('on');
    if (window.LStudyUI) window.LStudyUI.setView(v === 'study');
    $('#nav-back').style.display = v === 'library' ? 'none' : '';
    var home = $('#btn-home');
    if (home) home.style.display = v === 'library' ? 'none' : '';
  }

  function viewState(v) {
    return {
      view: v,
      cid: (App.active && App.active.id) || '',
      uid: (App.unit && App.unit.id) || ''
    };
  }

  function viewHash(v) {
    var st = viewState(v);
    return '#/' + v + (st.cid ? '/' + encodeURIComponent(st.cid) : '')
      + (st.uid ? '/' + encodeURIComponent(st.uid) : '');
  }

  function showView(v) {
    showViewRaw(v);
    if (restoringView) return;
    try {
      var st = viewState(v);
      history.pushState(st, '', viewHash(v));
      viewHistoryDepth++;
    } catch (e) { /* 不支持 History 时退回页面内返回 */ }
  }

  /* 同一学习页内切集只替换当前历史项，否则返回键会一集一集往回退 */
  function replaceView(v) {
    showViewRaw(v);
    if (restoringView) return;
    try { history.replaceState(viewState(v), '', viewHash(v)); }
    catch (e) {}
  }

  function restoreView(st) {
    if (!st || !st.view || st.view === 'library') {
      showViewRaw('library');
      return;
    }
    if (st.view === 'units') {
      if (App.active && (!st.cid || App.active.id === st.cid)) {
        renderUnitList(); showViewRaw('units');
      } else {
        openCourse(st.cid, function () { renderUnitList(); showViewRaw('units'); });
      }
      return;
    }
    if (st.view === 'study') {
      var same = App.active && App.unit && (!st.cid || App.active.id === st.cid) &&
        (!st.uid || App.unit.id === st.uid);
      if (same) { showViewRaw('study'); return; }
      return openCourse(st.cid, function () {
        renderUnitList();
        return openUnit(st.uid).then(function () { showViewRaw('study'); });
      });
    }
    if (isAuxView(st.view)) {
      var ready = st.cid ? restoreAuxDestination(st.cid, st.uid) : Promise.resolve();
      return ready.then(function () { activateAuxView(st.view); });
    }
    showViewRaw(st.view);
  }

  window.addEventListener('popstate', function (e) {
    viewHistoryDepth = Math.max(0, viewHistoryDepth - 1);
    restoringView = true;
    var restored;
    try { restored = restoreView(e.state); }
    catch (error) { restored = null; }
    Promise.resolve(restored).catch(function () {}).finally(function () { restoringView = false; });
  });

  window.addEventListener('hashchange', function () {
    if (isRemovedStudioRoute()) { location.replace('/admin/'); return; }
    var st = { view: 'library', cid: '', uid: '' }, restored;
    try {
      var parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean);
      var view = parts[0] || 'library';
      var cid = parts[1] ? decodeURIComponent(parts[1]) : '';
      var uid = parts[2] ? decodeURIComponent(parts[2]) : '';
      if (view === 'study' || view === 'units' || isAuxView(view)) st = { view: view, cid: cid, uid: uid };
    } catch (error) {}
    restoringView = true;
    try { restored = restoreView(st); history.replaceState(st, '', location.href); }
    catch (error) { restored = null; }
    Promise.resolve(restored).catch(function () {}).finally(function () { restoringView = false; });
  });
  function openModal(title, body) {
    // 打开弹层时收掉词条弹窗与字幕词条的悬停浮层/屏词，避免它们残留在遮罩之上
    // （导出 PDF 的弹窗曾被屏词弹框挡在最前面）。
    closeWordPop();
    if (window.LStudyUI) window.LStudyUI.closePopover(0);
    $('#vocab-rail').classList.add('modal-muted');
    $('#modal-title').textContent = title;
    $('#modal-body').innerHTML = body;
    $('#modal').classList.add('show');
  }
  function closeModal() {
    $('#modal').classList.remove('show');
    $('#vocab-rail').classList.remove('modal-muted');
    chaptersModalOpen = false;
  }

  /* ================= 事件绑定 ================= */
  function bindUI() {
    $('#btn-chapters').onclick = openChapters;
    $('#btn-sync').onclick = showSyncPanel;
    $('#btn-sync-materials').onclick = function () { syncMaterials({ quiet: false }); };
    $('#btn-settings').onclick = showSettings;
    $('#btn-admin').onclick = function () { location.href = '/admin/'; };
    var navMoreBtn = $('#btn-nav-more'), morePanel = $('#nav-more-panel');
    if (navMoreBtn && morePanel) {
      navMoreBtn.onclick = function (e) {
        e.stopPropagation();
        morePanel.classList.toggle('open');
      };
      document.addEventListener('click', function (e) {
        if (!morePanel.classList.contains('open')) return;
        if (e.target && e.target.closest && e.target.closest('#nav-more-panel, #btn-nav-more')) return;
        morePanel.classList.remove('open');
      });
    }
    $('#btn-help').onclick = showHelp;
    $('#btn-methods').onclick = showMethods;
    $('#btn-hub').onclick = function () { if (window.LLearn) window.LLearn.openHub(); };
    $('#btn-prev-ep').onclick = function () { openAdjacent(-1); };
    $('#btn-next-ep').onclick = function () { openAdjacent(1); };
    $('#units-course-sel').onchange = function () { onCourseSelect(this, true); };
    $('#btn-switch-course').onclick = openCourseSwitcher;
    $('#btn-catalog').onclick = openCatalog;
    $('#btn-download-unit').onclick = downloadCurrentUnit;
    $('#btn-download-series').onclick = downloadWholeSeries;
    $('#btn-sync-series').onclick = function () { syncSeries(App.active && App.active.id, false); };
    $('#btn-pip').onclick = togglePip;
    $('#btn-stage-big').onclick = function () { App.player.toggle(); };
    // 源站交互：画面任意位置都能播放 / 暂停，不必瞄准中间的圆形按钮
    $('#stage').addEventListener('click', function (e) {
      if (e.target.closest('.stage-big') || e.target.closest('.w') || e.target.closest('.cue') || e.target.closest('#vocab-rail')) return;
      App.player.toggle();
    });
    $('#btn-pause-each').onclick = function () {
      if (window.LModes) window.LModes.togglePauseEach();
      updateControls();
      toast(C.state().settings.pauseEach ? '句停已开：每句播完自动暂停' : '句停已关：连续播放');
    };
    var fontInc = $('#btn-font-inc');
    if (fontInc) fontInc.onclick = function () {
      if (window.LModes) window.LModes.setSubScale(C.state().settings.subScale + 0.1);
      updateControls();
    };
    $('#btn-vocab-toggle').onclick = function () {
      if (window.LModes) window.LModes.toggleScreenVocab();
      renderVocabRail();
      updateControls();
    };
    var moreBtn = $('#btn-more');
    if (moreBtn) moreBtn.onclick = function () {
      var box = $('#more-tools');
      if (!box) return;
      box.hidden = !box.hidden;
      this.classList.toggle('on', !box.hidden);
    };
    $('#file-data').onchange = function (e) {
      var f = e.target.files[0]; if (!f) return;
      f.text().then(function (t) { C.importState(t); toast('学习数据已导入'); closeModal(); })
        .catch(function (err) { toast('导入失败：' + err.message); });
      e.target.value = '';
    };
    $('#modal-close').onclick = closeModal;
    $('#modal').onclick = function (e) { if (e.target.id === 'modal') closeModal(); };

    $('#lib-courses').onclick = function (e) {
      var b = e.target.closest('button[data-act]');
      var card = e.target.closest('.course-card');
      if (b && b.dataset.act === 'del') {
        if (!confirm('移除这门课程？（学习数据保留）')) return;
        C.deleteCourse(b.dataset.id).then(refreshLibrary); return;
      }
      if (b && b.dataset.act === 'refresh') {
        e.stopPropagation();
        syncSeries(b.dataset.id, false);
        return;
      }
      if (card) openCourse(card.dataset.id);
    };
    $('#unit-list').onclick = function (e) {
      var b = e.target.closest('[data-act]');
      if (b && window.LCollections) {
        if (b.dataset.act === 'fav' || b.dataset.act === 'pl') {
          window.LCollections.addFromUnitRow(b.dataset.uid, b.dataset.act);
          if (b.dataset.act === 'fav') renderUnitList();
          return;
        }
      }
      var row = e.target.closest('.unit-row'); if (row) openUnit(row.dataset.uid);
    };
    $('#unit-list').onkeydown = function (e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      var row = e.target.closest('.unit-row');
      if (!row) return;
      e.preventDefault(); openUnit(row.dataset.uid);
    };
    function goBack() {
      if (viewHistoryDepth > 0) { history.back(); return; }
      var on = $$('.view.on')[0];
      var v = on ? on.id.replace('view-', '') : 'library';
      if (v === 'study') {
        if (window.LCollections && window.LCollections.isQueueActive()) window.LCollections.stopQueue(true);
        App.player.pause(); showView('units'); renderUnitList();
      }
      else if (v === 'units') showView('library');
      else showView(lastView && lastView !== v ? lastView : 'library');
    }
    /* 显式回首页：深链进入的子页 viewHistoryDepth 为 0，返回键语义不可靠。
       这里直接替换历史项，避免按「返回」又被弹回刚离开的子页。 */
    function goHome() {
      var on = $$('.view.on')[0];
      var v = on ? on.id.replace('view-', '') : '';
      if (v === 'study') {
        if (window.LCollections && window.LCollections.isQueueActive()) window.LCollections.stopQueue(true);
        else if (App.player) App.player.pause();
        App.unit = null;
      }
      viewHistoryDepth = 0;
      lastView = 'library';
      showViewRaw('library');
      try { history.replaceState({ view: 'library', cid: '', uid: '' }, '', '#/library'); }
      catch (e) {}
    }
    // querySelector 的选择器列表只返回第一个元素：每个入口都要单独绑定
    var navBack = $('#nav-back'), studyBack = $('#btn-study-back');
    if (navBack) navBack.onclick = goBack;
    if (studyBack) studyBack.onclick = goBack;
    ['#btn-home', '#btn-brand', '#btn-study-home'].forEach(function (sel) {
      var el = $(sel);
      if (el) el.onclick = goHome;
    });
    $('#track-sel').onchange = function () {
      App.player.load(App.active, App.unit, parseInt(this.value, 10))
        .then(function () { renderPanel(); }).catch(function (e) { toast(e.message); });
    };
    $('#sub-sel').onchange = function () {
      App.player.setSubtitleTrack(parseInt(this.value, 10))
        .then(function () { renderPanel(); }).catch(function (e) { toast(e.message); });
    };

    $('#view-study').addEventListener('pointerover', function (e) {
      if (!window.LModes || !window.LStudyUI) return;
      /* 句末的“词组 / 语法”小标签本身也是词条入口，悬浮直接出对应讲解 */
      var tag = e.target.closest('.seg-tag[data-tag]');
      if (tag) {
        var parts = tag.dataset.tag.split(':');
        var content = App.unit && (App.unit.resolvedContent || App.unit.content);
        var item = content && content[parts[0]] && content[parts[0]][parseInt(parts[1], 10)];
        if (item) {
          window.LStudyUI.popoverAt(tag, window.LModes.annotationHtml(
            [{ kind: parts[0], item: item, index: parseInt(parts[1], 10), ref: tag.dataset.tag }], ''));
        } else {
          window.LStudyUI.closePopover(150);
        }
        return;
      }
      var w = e.target.closest('.w');
      if (!w) { window.LStudyUI.closePopover(150); return; }
      if (document.body.classList.contains('no-vocab')) { window.LStudyUI.closePopover(0); return; }
      // 挖空/盲听练习中不剧透：先让学习者自己回忆
      if (w.classList.contains('cz')) { window.LStudyUI.closePopover(0); return; }
      var listEl = $('#seg-list');
      if (listEl && listEl.classList.contains('m-blind') && w.closest('#seg-list')) {
        window.LStudyUI.closePopover(0); return;
      }
      var si = segIndexOfWord(w), wi = parseInt(w.dataset.wi, 10);
      if (!isFinite(si) || !isFinite(wi)) return;
      var list = window.LModes.explainAt(si, wi, w.textContent);
      // 与原站一致：只有词条（.entry-chip）才出悬浮卡，未收录词没有任何提示
      if (!list.length) { window.LStudyUI.closePopover(150); return; }
      // 用词的矩形定位，而不是鼠标位置：卡片落在词下方，必要时翻到上方，不遮住正在看的词
      window.LStudyUI.popoverAt(w, window.LModes.annotationHtml(list, w.textContent));
    });
    $('#view-study').addEventListener('pointerleave', function () {
      if (window.LStudyUI) window.LStudyUI.closePopover(150);
    });
    $('#seg-list').addEventListener('scroll', function () {
      if (window.LStudyUI) window.LStudyUI.closePopover(0);
    }, { passive: true });

    function openAnnotation(annotation, anchor) {
      if (!annotation || !annotation.item) return;
      var item = annotation.item, kind = annotation.kind;
      var label = kind === 'phrases' ? (item.phrase || item.title)
        : kind === 'grammar' ? (item.title || item.structure) : (item.word || item.title);
      if (anchor && anchor.dataset && annotation.index != null) {
        anchor.dataset.vocabKind = kind;
        anchor.dataset.vocabIndex = String(annotation.index);
      }
      if (label) lookupWord(label, App.unit, kind, anchor);
    }

    $('#view-study').addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      var anchor = e.target.closest && e.target.closest('.w[role="button"], .seg-tag[role="button"]');
      if (!anchor) return;
      e.preventDefault();
      e.stopPropagation();
      anchor.click();
    });

    $('#view-study').addEventListener('click', function (e) {
      var chapterHead = e.target.closest && e.target.closest('.seg-chapter-head[data-chapter]');
      if (chapterHead) {
        e.stopPropagation();
        jumpToChapter(parseInt(chapterHead.dataset.chapter, 10));
        return;
      }
      var act = e.target.closest('[data-seg-act]');
      if (act) {
        e.stopPropagation();
        var i = parseInt(act.dataset.i, 10);
        if (act.dataset.segAct === 'speak') {
          var s = App.player.segments[i];
          if (s && window.speechSynthesis) {
            var u = new SpeechSynthesisUtterance(s.en);
            u.lang = 'en-US';
            window.speechSynthesis.cancel();
            window.speechSynthesis.speak(u);
          }
        } else if (act.dataset.segAct === 'fav') {
          if (window.LCollections) window.LCollections.toggleCurrent('seg', i);
        } else if (act.dataset.segAct === 'copy') {
          var cs = App.player.segments[i];
          if (cs) {
            copyText(cs.en + (cs.zh ? '\n' + cs.zh : '')).then(function () {
              toast('已复制这句');
            }).catch(function () {
              toast('复制失败，请手动选择文本');
            });
          }
        }
        return;
      }
      var seg = e.target.closest('.seg');
      var tag = e.target.closest('.seg-tag[data-tag]');
      var w = e.target.closest('.w');
      if (tag || w) {
        if (document.body.classList.contains('no-vocab')) return;
        var listEl = $('#seg-list');
        if (listEl && listEl.classList.contains('m-blind') && (tag || w).closest('#seg-list')) return;
        e.stopPropagation();
        if (tag) {
          var parts = tag.dataset.tag.split(':');
          var content = App.unit && (App.unit.resolvedContent || App.unit.content);
          var item = content && content[parts[0]] && content[parts[0]][parseInt(parts[1], 10)];
          if (item) openAnnotation({ kind: parts[0], item: item, index: parseInt(parts[1], 10) }, tag);
          return;
        }
        var si = segIndexOfWord(w);
        if (window.LModes && window.LModes.handleWordClick(w, si)) return;
        var wi = parseInt(w.dataset.wi, 10);
        if (window.LModes && isFinite(si) && isFinite(wi)) {
          var annotations = window.LModes.explainAt(si, wi, w.textContent);
          if (annotations.length) {
            openAnnotation(annotations[0], w);
            return;
          }
        }
        lookupWord(w.textContent, App.unit, 'words', w);
        return;
      }
      if (seg && seg.closest('#seg-list')) jumpToSeg(parseInt(seg.dataset.i, 10));
    });
    $('#panel').onclick = function (e) {
      var examplePlay = e.target.closest('[data-play-seg]');
      if (examplePlay) {
        var segIndex = Number(examplePlay.dataset.playSeg);
        if (isFinite(segIndex) && segIndex >= 0) jumpToSeg(segIndex);
        return;
      }
      var pronunciation = e.target.closest('[data-speak]');
      if (pronunciation) {
        speakVocab(pronunciation.dataset.speak, pronunciation.dataset.accent);
        return;
      }
      var detail = e.target.closest('.vocab-detail');
      var kind = detail && detail.dataset.vocabKind || 'words';
      var action = e.target.closest('[data-vocab-action]');
      if (action && action.dataset.vocabAction === 'add') {
        var found = findUnitEntry(action.dataset.vocabTitle, App.unit, kind,
          detail && detail.dataset ? detail.dataset.vocabIndex : undefined);
        addVocab(action.dataset.vocabTitle, found && found.item, kind);
        return;
      }
      if (action && action.dataset.vocabAction === 'copy') {
        copyVocabTitle(action.dataset.vocabTitle);
        return;
      }
      var add = e.target.closest('[data-addword]');
      if (add) { addVocab(add.dataset.addword, null, kind); return; }
      var line = e.target.closest('.line');
      if (line) {
        var i = lineSegIndex(line);
        if (i >= 0) afterSeek(App.player.segments[i].start);
        else toast('这句在字幕时间轴里没有对应项');
      }
      if (e.target.id === 'note-save') {
        if (!App.active || !App.unit || App.curSeg < 0) { toast('请先选择一句字幕'); return; }
        var us = C.unitState(App.active.id, App.unit.id);
        us.notes['s' + App.curSeg] = $('#note-input').value.trim();
        C.save(); toast('笔记已保存'); renderSegments(App.player.segments, App.unit.resolvedContent); renderPanel();
      }
    };
    $$('#view-study [data-granularity]').forEach(function (b) {
      b.onclick = function () { setSubGranularity(b.dataset.granularity); };
    });
    $$('#view-study .tabs .tab, #view-study [data-tab]').forEach(function (b) {
      b.onclick = function () {
        if (window.LLearn) window.LLearn.leavePanel();
        var prevTab = App.tab;
        App.tab = b.dataset.tab;
        if (App.tab === 'shadow' && window.LModes) {
          window.LModes.set('shadow');
          updateControls();
        }
        renderPanel();
        var panel = $('#panel');
        if (panel) panel.classList.add('show');
        refreshStudyAnswers(prevTab);
      };
    });

    $('#btn-prev').onclick = function () { App.player.skipByNav(-1); };
    $('#btn-next').onclick = function () { App.player.skipByNav(1); };
    $('#btn-play').onclick = function () { App.player.toggle(); };
    $('#btn-rate').onclick = cycleRate;
    $('#btn-loop').onclick = cycleLoop;
    $('#btn-submode').onclick = cycleSubMode;
    $('#btn-fullscreen').onclick = function () {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(function () {});
      } else if (document.documentElement.requestFullscreen) {
        document.documentElement.requestFullscreen().catch(function () {
          toast('当前浏览器不允许全屏');
        });
      } else toast('当前浏览器不支持全屏');
    };
    $('#btn-ab').onclick = function () {
      if (App.player.loop === 'ab') {
        App.abPendingA = -1;
        App.player.setLoop('off');
        savePlaybackLoop();
        updateControls();
        renderSeekProgress(App.player.media ? App.player.media.currentTime : 0, App.player.duration());
        toast('AB 复读已取消');
        return;
      }
      var count = App.player.segments.length;
      if (!count) {
        toast('请先打开有字幕的一课');
        return;
      }
      var i = App.curSeg >= 0 ? App.curSeg : Math.max(0, App.player.cur || 0);
      i = Math.max(0, Math.min(i, count - 1));
      if (App.abPendingA >= 0) {
        var a = Math.max(0, Math.min(App.abPendingA, count - 1));
        if (a === i) {
          App.abPendingA = -1;
          updateControls();
          renderSeekProgress(App.player.media ? App.player.media.currentTime : 0, App.player.duration());
          toast('已取消 A 点选择');
          return;
        }
        App.abA = Math.min(a, i);
        App.abB = Math.max(a, i);
        App.abPendingA = -1;
        App.player.setLoop('ab', App.abA, App.abB);
        afterSeek(App.player.segments[App.abA].start, function () { App.player.play(); });
        savePlaybackLoop();
        updateABInfo();
        updateControls();
        renderSeekProgress(App.player.media ? App.player.media.currentTime : 0, App.player.duration());
        toast('AB 复读已开启：第 ' + (App.abA + 1) + ' 句到第 ' + (App.abB + 1) + ' 句');
        return;
      }
      App.abPendingA = i;
      updateControls();
      renderSeekProgress(App.player.media ? App.player.media.currentTime : 0, App.player.duration());
      toast('A 点已设：第 ' + (i + 1) + ' 句；到结束句后再点 AB 设 B 点');
    };
    $('#btn-blind').onclick = function () {
      if (!window.LModes) return;
      var on = window.LModes.get() === 'blind';
      window.LModes.set(on ? 'both' : 'blind');
      this.classList.toggle('on', !on);
      updateControls();
    };
    $('#btn-continuous').onclick = function () {
      var s = C.state().settings;
      s.autoNext = !s.autoNext;
      if (s.autoNext) App.player.setLoop('off');
      savePlaybackLoop();
      toast(s.autoNext ? '连播已开：本期结束后自动下一期' : '连播已关');
      updateControls();
    };
    $('#btn-words').onclick = function () {
      if (window.LStudyUI) window.LStudyUI.drawer('words');
    };
    $('#btn-theme').onclick = function () {
      if (!window.LModes) return;
      var next = window.LModes.nextTheme(document.documentElement.dataset.theme);
      window.LModes.setTheme(next);
      toast(next === 'paper' ? '主题：纸白' : '主题：暖色');
    };
    $('#btn-level').onclick = openLevelFilter;
    $('#btn-pdf').onclick = openPdfOptions;
    var seekWrap = $('#seek-wrap'), seekInput = $('#seek');
    if (seekWrap && seekInput && seekWrap.addEventListener) {
      seekWrap.addEventListener('pointerdown', function (e) {
        if (typeof e.button === 'number' && e.button !== 0) return;
        var ratio = seekRatioFromEvent(e);
        if (ratio === null) return;
        if (e.preventDefault) e.preventDefault();
        seekScrubbing = true;
        seekWrap.classList.add('scrubbing');
        seekInput.classList.add('scrubbing');
        if (seekInput.focus) seekInput.focus();
        if (e.pointerId !== undefined && seekWrap.setPointerCapture) {
          try { seekWrap.setPointerCapture(e.pointerId); } catch (err) {}
        }
        previewSeek(ratio);
      });
      seekWrap.addEventListener('pointermove', function (e) {
        if (!seekScrubbing) return;
        var ratio = seekRatioFromEvent(e);
        if (ratio === null) return;
        if (e.preventDefault) e.preventDefault();
        previewSeek(ratio);
      });
      ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(function (type) {
        seekWrap.addEventListener(type, function (e) {
          if (!seekScrubbing) return;
          if (e.preventDefault) e.preventDefault();
          if (e.pointerId !== undefined && seekWrap.hasPointerCapture && seekWrap.hasPointerCapture(e.pointerId)) {
            try { seekWrap.releasePointerCapture(e.pointerId); } catch (err) {}
          }
          endSeekScrub(type === 'pointerup');
        });
      });
    }
    $('#seek').oninput = function () {
      if (seekScrubbing) return;   // 拖动过程由 pointermove 预览，松手统一 seek
      var d = App.player.duration();
      if (isFinite(d) && d > 0) {
        var v = Math.max(0, Math.min(1000, +this.value || 0)), t = d * v / 1000;
        $('#time-cur').textContent = fmt(t);
        renderSeekProgress(t, d);
        afterSeek(t, null, true);
      }
    };
    $('#word-pop-close').onclick = closeWordPop;
    $('#word-pop').onclick = function (e) {
      if (e.target.id === 'word-pop') closeWordPop();
    };
    document.addEventListener('keydown', function (e) {
      var popup = $('#word-pop');
      if (e.key !== 'Tab' || !popup.classList.contains('show')) return;
      var focusable = Array.prototype.filter.call(popup.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      ), function (el) {
        return !el.hidden && !el.disabled && el.getAttribute('aria-hidden') !== 'true' &&
          el.style.display !== 'none' && (!el.getClientRects || el.getClientRects().length > 0);
      });
      if (!focusable.length) { e.preventDefault(); return; }
      var first = focusable[0], last = focusable[focusable.length - 1];
      var active = document.activeElement;
      if (!popup.contains(active)) {
        e.preventDefault(); (e.shiftKey ? last : first).focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault(); first.focus();
      } else if (e.shiftKey && active === first) {
        e.preventDefault(); last.focus();
      }
    });

    document.addEventListener('keydown', function (e) {
      if (document.querySelectorAll('.hl-pop[data-expanded="true"]').length) return;
      if ($('#word-pop').classList.contains('show')) {
        if (e.key === 'Escape') {
          closeModal();
          closeWordPop();
        }
        return;
      }
      if (!$('#view-study').classList.contains('on')) return;
      if (e.key === 'Escape') {
        closeModal();
        closeWordPop();
        return;
      }
      if (/input|textarea|select/i.test((e.target.tagName || ''))) return;
      if (e.target.closest && e.target.closest('button, a, [role="button"]')) return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); App.player.goSentence(-1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); App.player.goSentence(1); }
      else if (e.key === ' ') { e.preventDefault(); App.player.toggle(); }
      else if (e.key === 'f' || e.key === 'F') {
        e.preventDefault();
        if (window.LCollections) window.LCollections.toggleCurrent('seg');
      }
      else if (e.key === 'b' || e.key === 'B') {
        e.preventDefault();
        if (window.LModes) window.LModes.set(window.LModes.get() === 'blind' ? 'both' : 'blind');
        updateControls();
      }
      else if (e.key === 'd' || e.key === 'D') {
        e.preventDefault();
        LApp.setTab('dictation');
        applySubMode();
      }
      else if (e.key === 's' || e.key === 'S') {
        e.preventDefault();
        var shadowOn = window.LModes && window.LModes.get() === 'shadow';
        if (window.LModes) window.LModes.set(shadowOn ? 'both' : 'shadow');
        updateControls();
        if (!shadowOn) LApp.setTab('shadow');
        else {
          var panel = $('#panel');
          if (panel) panel.classList.remove('show');
        }
      }
      else if (e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        if (window.LModes) window.LModes.togglePauseEach();
        updateControls();
      }
    });
  }

  /* 供 learn.js 使用的窄接口：不暴露内部 App 对象，避免两个模块互相改写状态 */
  window.LApp = {
    ctx: function () {
      return { course: App.active, unit: App.unit, player: App.player, curSeg: App.curSeg, tab: App.tab, openToken: App.openToken };
    },
    showView: showView,
    goTo: goTo,
    openCourse: openCourse,
    openUnit: openUnit,
    openAdjacent: openAdjacent,
    updateControls: updateControls,
    renderVocabRail: renderVocabRail,
    refreshLibrary: refreshLibrary,
    renderPanel: renderPanel,
    activeTab: function () { return App.tab; },
    setTab: function (t) {
      if (window.LLearn) window.LLearn.leavePanel();
      var prev = App.tab;
      App.tab = t; renderPanel();
      var panel = $('#panel');
      if (panel) panel.classList.add('show');
      refreshStudyAnswers(prev);
    },
    renderSegments: function () {
      if (App.unit) renderSegments(App.player.segments, App.unit.resolvedContent);
    },
    applySubMode: applySubMode,
    toast: toast, esc: esc, fmt: fmt,
    openWord: lookupWord, addWord: function (text, hit, kind) { addVocab(text, hit, kind); },
    openModal: openModal, closeModal: closeModal
  };

  document.addEventListener('DOMContentLoaded', init);
})();
