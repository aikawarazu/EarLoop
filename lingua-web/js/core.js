/* core.js — 解析、归一化、持久化。无任何构建依赖。
   设计依据：langstu 课程包规范 v1 + LRC 实测格式 [mm:ss.xx]en | zh */
(function (global) {
  'use strict';

  var CEFR_LEVELS = ['A1', 'A2', 'B1', 'B2', 'C1', 'C2'];

  /* ---------- URL ---------- */
  function abs(ref, base) {
    if (!ref) return '';
    if (/^[a-z][a-z0-9+.-]*:/i.test(ref)) return ref;
    try { return new URL(ref, base || location.href).href; } catch (e) { return ref; }
  }

  /* ---------- LRC ---------- */
  // 支持 [mm:ss.xx]、[mm:ss:xx]、[mm:ss.xxx]，一行多标签，元数据行跳过
  function parseLrc(text) {
    if (!text) return [];
    var tagRe = /\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/g;
    var out = [];
    String(text).replace(/\r/g, '').split('\n').forEach(function (line) {
      tagRe.lastIndex = 0;
      var ms = [], m;
      while ((m = tagRe.exec(line)) !== null) {
        var frac = m[3] ? Number('0.' + m[3]) : 0;
        ms.push({ t: (+m[1]) * 60 + (+m[2]) + frac, end: m.index + m[0].length });
      }
      if (!ms.length) return;
      var body = line.slice(ms[ms.length - 1].end).trim();
      if (!body) return;
      var en = body, zh = '';
      var parts = body.split(/\s*\|\s*/);
      if (parts.length >= 2) { en = parts[0].trim(); zh = parts.slice(1).join(' | ').trim(); }
      ms.forEach(function (x) { out.push({ start: x.t, en: en, zh: zh }); });
    });
    out.sort(function (a, b) { return a.start - b.start; });
    return out;
  }

  /* ---------- SRT / VTT ---------- */
  function parseSrt(text) {
    if (!text) return [];
    var blocks = String(text).replace(/\r/g, '').replace(/^WEBVTT[^\n]*\n/, '').split(/\n{2,}/);
    var out = [];
    function toSec(s) {
      var p = s.replace(',', '.').split(':');
      return (+p[0]) * 3600 + (+p[1]) * 60 + (+p[2]);
    }
    blocks.forEach(function (b) {
      var lines = b.trim().split('\n').filter(Boolean);
      var tl = lines.find(function (l) { return l.indexOf('-->') >= 0; });
      if (!tl) return;
      var mm = tl.match(/([\d:.,]+)\s*-->\s*([\d:.,]+)/);
      if (!mm) return;
      var body = lines.slice(lines.indexOf(tl) + 1);
      if (!body.length) return;
      out.push({
        start: toSec(mm[1]), end: toSec(mm[2]),
        en: body[0], zh: body.length > 1 ? body.slice(1).join(' ') : ''
      });
    });
    out.sort(function (a, b) { return a.start - b.start; });
    return out;
  }

  function parseSubtitle(text, name) {
    var n = (name || '').toLowerCase();
    if (/\.(srt|vtt)$/.test(n)) return parseSrt(text);
    return parseLrc(text);
  }

  /* 把解析结果补成统一 segments：end 取下一句起点 - 0.02（langstu 已验证做法） */
  function toSegments(parsed) {
    return (parsed || []).map(function (r, i, arr) {
      var next = arr[i + 1];
      var end = r.end != null ? r.end : (next ? next.start - 0.02 : r.start + 4);
      return {
        index: i, start: r.start, end: end,
        en: r.en || '', zh: r.zh || '',
        speaker: r.speaker || '',
        words: r.words || null,
        segId: r.segId || null
      };
    }).filter(function (s) { return s.end > s.start; }).map(function (s, i) {
      s.index = i;
      s.segId = s.segId || ('s' + i);
      return s;
    });
  }

  function validChapters(chapters, count) {
    if (!Array.isArray(chapters) || !chapters.length || !count) return false;
    var cursor = 0;
    for (var i = 0; i < chapters.length; i++) {
      var c = chapters[i] || {};
      if (typeof c.start !== 'number' || typeof c.end !== 'number') return false;
      var start = c.start, end = c.end;
      if (!isFinite(start) || !isFinite(end) || start !== Math.floor(start) ||
          end !== Math.floor(end) || start !== cursor || end <= start || end > count) return false;
      cursor = end;
    }
    return cursor === count;
  }

  function autoChapters(segs, options) {
    if (!segs || !segs.length) return [];
    var minutes = Math.max(1, Math.min(60, Number(options && options.chapterMinutes) || 5));
    var targetMs = minutes * 60_000;
    var out = [], start = 0;
    for (var i = 1; i < segs.length; i++) {
      var prev = segs[i - 1], first = segs[start];
      var duration = Math.max(0, (prev.end != null ? prev.end : prev.start) - first.start) * 1000;
      var gap = Math.max(0, segs[i].start - (prev.end != null ? prev.end : prev.start)) * 1000;
      var atBoundary = gap > 0 || /[.!?。！？…]/.test(String(prev.en || ''));
      if ((duration >= targetMs && atBoundary) || duration >= targetMs * 1.5) {
        out.push({ start: start, end: i, label: '第 ' + (out.length + 1) + ' 章' });
        start = i;
      }
    }
    out.push({ start: start, end: segs.length, label: '第 ' + (out.length + 1) + ' 章' });
    return out;
  }

  function buildChapters(segs, segmentation) {
    segs = segs || [];
    if (!segs.length) return [];
    var chapters = segmentation && segmentation.chapters;
    if (validChapters(chapters, segs.length)) {
      return chapters.map(function (c, i) {
        return { start: Number(c.start), end: Number(c.end),
                 label: String(c.label || '').trim() || '第 ' + (i + 1) + ' 章' };
      });
    }
    return autoChapters(segs, segmentation || {});
  }

  /* ---------- 课程包归一化 ----------
     兼容两种来源：
       1) langstu 原生：units[].audio[].{url,lrc} + content / contentRef
       2) v2 扩展：units[].audio[].subtitles[] / units[].subtitles[] */
  function normalizePackage(pkg, base) {
    base = base || location.href;
    var units = (pkg.units || []).map(function (u, i) {
      var tracks = (u.audio || []).map(function (a, k) {
        return {
          variant: a.variant || ('t' + k),
          label: a.label || a.variant || ('音轨 ' + (k + 1)),
          url: abs(a.url, base),
          /* 离线化后 url 是 idb: 引用；srcUrl 记住原始网络地址，
             供 sync.js 合并单期时判断这份 Blob 是否还对应同一期媒体。 */
          srcUrl: a.srcUrl || '',
          lrc: abs(a.lrc, base),
          kind: a.kind || u.mediaKind || pkg.mediaKind || (/\.(mp4|webm|m4v|mov|ogv)(\?|$)/i.test(a.url || '') ? 'video' : 'audio'),
          poster: abs(a.poster || u.poster, base),
          mime: a.mime || ''
        };
      });
      var subDefs = [];
      (u.subtitles || pkg.subtitles || []).forEach(function (st, k) {
        subDefs.push({
          id: st.id || '', label: st.label || st.variant || ('字幕轨 ' + (k + 1)),
          segments: st.segments || null, lrc: abs(st.file || st.lrc, base),
          version: st.version || '', sha256: st.sha256 || '',
          segmentation: st.segmentation || null,
          audioIndex: typeof st.audioIndex === 'number' ? st.audioIndex : -1
        });
      });
      (u.audio || []).forEach(function (a, audioIndex) {
        (a.subtitles || []).forEach(function (st, k) {
          subDefs.push({
            id: st.id || '', label: st.label || st.variant || ('字幕轨 ' + (k + 1)),
            segments: st.segments || null, lrc: abs(st.file || st.lrc, base),
            version: st.version || '', sha256: st.sha256 || '',
            segmentation: st.segmentation || null, audioIndex: audioIndex
          });
        });
      });
      var inline = null;
      if (subDefs.length && subDefs[0].segments && subDefs[0].segments.length) {
        inline = toSegments(subDefs[0].segments);
      }
      return {
        id: u.id || ('u' + (i + 1)),
        index: u.index || (i + 1),
        title: u.title || ('Unit ' + (i + 1)),
        lessonLabel: u.lessonLabel || '',
        tracks: tracks,
        trackIndex: 0,
        segments: inline,
        subtitleDefs: subDefs,
        content: u.content || null,
        contentRef: abs(u.contentRef, base),
        mediaKind: u.mediaKind || pkg.mediaKind || (tracks[0] && tracks[0].kind) || 'audio',
        poster: abs(u.poster || (tracks[0] && tracks[0].poster), base),
        vocabulary: u.vocabulary || (u.content && u.content.words) || [],
        duration: Number(u.duration) || 0,
        lazy: !!u.lazy,
        entryUrl: u.entry || '',
        rev: u.rev || '',
        counts: u.counts || null,
        updatedAt: u.updatedAt || '',
        summary: u.summary || u.description || '',
        methods: u.methods || pkg.methods || [],
        raw: u
      };
    });
    return {
      id: pkg.id || ('pkg-' + Date.now()),
      title: pkg.title || '未命名课程',
      subtitle: pkg.subtitle || '',
      kind: pkg.kind || 'single',
      lang: pkg.lang || { from: 'en', to: 'zh' },
      source: pkg.source || null,
      groups: pkg.groups || [],
      mediaKind: pkg.mediaKind || 'audio',
      delivery: pkg.delivery || '',
      cover: abs(pkg.cover, base),
      revision: pkg.revision || '',
      updatedAt: pkg.updatedAt || '',
      methods: pkg.methods || [],
      units: units,
      origin: pkg.origin || 'import',
      base: base
    };
  }

  /* ---------- IndexedDB：课程包原文 + 本地媒体 Blob + 同步期缓存 ---------- */
  var DB_NAME = 'lingua-pwa-v1', STORE_MEDIA = 'media', STORE_COURSE = 'courses';
  var STORE_EPISODE = 'episodes', STORE_META = 'meta';
  var _db = null;
  function openDB() {
    if (_db) return Promise.resolve(_db);
    return new Promise(function (resolve, reject) {
      var req = indexedDB.open(DB_NAME, 2);
      req.onupgradeneeded = function () {
        var d = req.result;
        if (!d.objectStoreNames.contains(STORE_MEDIA)) d.createObjectStore(STORE_MEDIA);
        if (!d.objectStoreNames.contains(STORE_COURSE)) d.createObjectStore(STORE_COURSE);
        if (!d.objectStoreNames.contains(STORE_EPISODE)) d.createObjectStore(STORE_EPISODE);
        if (!d.objectStoreNames.contains(STORE_META)) d.createObjectStore(STORE_META);
      };
      req.onsuccess = function () { _db = req.result; resolve(_db); };
      req.onerror = function () { reject(req.error); };
    });
  }
  function idbPut(store, key, val) {
    return openDB().then(function (d) {
      return new Promise(function (res, rej) {
        var tx = d.transaction(store, 'readwrite');
        tx.objectStore(store).put(val, key);
        tx.oncomplete = function () { res(true); };
        tx.onerror = function () { rej(tx.error); };
      });
    });
  }
  function idbGet(store, key) {
    return openDB().then(function (d) {
      return new Promise(function (res, rej) {
        var tx = d.transaction(store, 'readonly');
        var r = tx.objectStore(store).get(key);
        r.onsuccess = function () { res(r.result); };
        r.onerror = function () { rej(r.error); };
      });
    });
  }
  function idbKeys(store) {
    return openDB().then(function (d) {
      return new Promise(function (res, rej) {
        var tx = d.transaction(store, 'readonly');
        var r = tx.objectStore(store).getAllKeys();
        r.onsuccess = function () { res(r.result || []); };
        r.onerror = function () { rej(r.error); };
      });
    });
  }
  function idbDelete(store, key) {
    return openDB().then(function (d) {
      return new Promise(function (res, rej) {
        var tx = d.transaction(store, 'readwrite');
        tx.objectStore(store).delete(key);
        tx.oncomplete = function () { res(true); };
        tx.onerror = function () { rej(tx.error); };
      });
    });
  }

  function idbClear(store) {
    return openDB().then(function (d) {
      return new Promise(function (res, rej) {
        var tx = d.transaction(store, 'readwrite');
        tx.objectStore(store).clear();
        tx.oncomplete = function () { res(true); };
        tx.onerror = function () { rej(tx.error); };
      });
    });
  }
  function clearMediaCache() {
    return Promise.all([idbClear(STORE_MEDIA), idbClear(STORE_EPISODE)]);
  }
  function clearAllData() {
    _cache = null;
    if (_db) { _db.close(); _db = null; }
    return new Promise(function (resolve, reject) {
      var req = indexedDB.deleteDatabase(DB_NAME);
      req.onsuccess = function () { resolve(true); };
      req.onerror = function () { reject(req.error); };
    });
  }

  /* 本地媒体 URL：把 blob 存库，返回 idb: 引用；取用时再 createObjectURL */
  function saveMedia(key, blob) { return idbPut(STORE_MEDIA, key, blob); }
  function loadMediaUrl(key) {
    if (!key || key.indexOf('idb:') !== 0) return Promise.resolve(key || '');
    return idbGet(STORE_MEDIA, key.slice(4)).then(function (blob) {
      return blob ? URL.createObjectURL(blob) : '';
    });
  }
  function loadMediaText(key) {
    if (!key || key.indexOf('idb:') !== 0) return Promise.resolve('');
    return idbGet(STORE_MEDIA, key.slice(4)).then(function (blob) { return blob ? blob.text() : ''; });
  }
  function saveCourse(id, pkg) { return idbPut(STORE_COURSE, id, pkg); }
  function listCourses() { return idbKeys(STORE_COURSE); }
  function getCourse(id) { return idbGet(STORE_COURSE, id); }
  function deleteCourse(id) { return idbDelete(STORE_COURSE, id); }

  /* 同步期缓存：与课程包共用一套字段，只是按 series/episode 维度单独存一份，
     这样「只拉一期的字幕」不会反复读写整门课的大对象。 */
  function saveEpisode(seriesId, episodeId, data) {
    return idbPut(STORE_EPISODE, seriesId + '::' + episodeId, data);
  }
  function getEpisode(seriesId, episodeId) {
    return idbGet(STORE_EPISODE, seriesId + '::' + episodeId);
  }
  function listEpisodeKeys() { return idbKeys(STORE_EPISODE); }
  function deleteEpisode(seriesId, episodeId) {
    return idbDelete(STORE_EPISODE, seriesId + '::' + episodeId);
  }
  function saveMeta(key, val) { return idbPut(STORE_META, key, val); }
  function getMeta(key) { return idbGet(STORE_META, key); }

  /* ---------- 学习数据（localStorage，可整体导出） ---------- */
  var LS_KEY = 'lingua.v1';
  function defaults() {
    return {
      version: 3, activeCourse: '', activeUnit: '',
      settings: {
        rate: 1, subMode: 'both', loop: 'off', mediaKeyNav: true, wordHighlight: false,
        pauseEach: false, loopCount: 1, subPos: 'below', subScale: 1,
        wordOffset: 0, screenVocab: false, autoNext: false, clozeLevel: 2,
        subGranularity: 'sentence', syncBase: 'http://langsync.local:31366', theme: 'warm',
        /* CEFR 难度勾选：默认全选；旧教材未标注 level 的条目始终显示 */
        levels: { A1: true, A2: true, B1: true, B2: true, C1: true, C2: true }
      },
      sync: { base: 'http://langsync.local:31366', revision: '', lastSync: 0, lastProgressSync: 0, lastSyncError: '', lastSyncErrorAt: 0, libraryTitle: '', autoUpdate: true, lastAutoCheck: 0 },
      units: {}, vocab: [], notes: {},
      stats: { goal: 15, goalAt: 0, days: {} },
      remoteDays: {},
      /* 收藏 / 播单的删除墓碑：跨端同步时告诉另一端「这条是删掉的，别再复活」 */
      favDeleted: {}, playlistDeleted: {}, playlistRefDeleted: {},
      mistakes: [], dictation: {}, shadow: {},
      favorites: [], playlists: [],
      /* 每日计划：与 Android 端同一份结构，跨端走 progress 文档的 plan 字段 */
      plan: null, planClearedAt: 0, planDailyNew: 3, planPreset: 1,
      /* 播单自己的播放位置：scope（pl:<id>）-> "cid::uid" -> {pos, seg, lastAt}。不进同步。 */
      playlistProgress: {}
    };
  }
  var _cache = null;
  function state() {
    if (_cache) return _cache;
    try { _cache = JSON.parse(localStorage.getItem(LS_KEY)) || defaults(); }
    catch (e) { _cache = defaults(); }
    if (!_cache || typeof _cache !== 'object') _cache = defaults();
    var d = defaults();
    for (var k in d) if (_cache[k] === undefined) _cache[k] = d[k];
    if (!_cache.units) _cache.units = {};
    if (!_cache.settings) _cache.settings = d.settings;
    for (var sk in d.settings) if (_cache.settings[sk] === undefined) _cache.settings[sk] = d.settings[sk];
    if (!_cache.settings.levels || typeof _cache.settings.levels !== 'object') {
      _cache.settings.levels = d.settings.levels;
    } else {
      CEFR_LEVELS.forEach(function (lv) {
        if (typeof _cache.settings.levels[lv] !== 'boolean') _cache.settings.levels[lv] = true;
      });
    }
    if (!_cache.sync) _cache.sync = d.sync;
    for (var yk in d.sync) if (_cache.sync[yk] === undefined) _cache.sync[yk] = d.sync[yk];
    if (!_cache.vocab) _cache.vocab = [];
    if (!_cache.notes) _cache.notes = {};
    if (!_cache.stats || typeof _cache.stats !== 'object') _cache.stats = d.stats;
    if (!_cache.stats.days) _cache.stats.days = {};
    if (typeof _cache.stats.goal !== 'number' || _cache.stats.goal < 1) _cache.stats.goal = 15;
    if (!_cache.mistakes) _cache.mistakes = [];
    if (!_cache.dictation) _cache.dictation = {};
    if (!_cache.shadow) _cache.shadow = {};
    if (!_cache.favorites) _cache.favorites = [];
    if (!_cache.playlists) _cache.playlists = [];
    if (_cache.plan === undefined) _cache.plan = null;
    if (typeof _cache.planClearedAt !== 'number') _cache.planClearedAt = 0;
    if (typeof _cache.planDailyNew !== 'number') _cache.planDailyNew = 3;
    if (typeof _cache.planPreset !== 'number') _cache.planPreset = 1;
    if (!_cache.playlistProgress) _cache.playlistProgress = {};
    if (!_cache.remoteDays) _cache.remoteDays = {};
    if (!_cache.favDeleted) _cache.favDeleted = {};
    if (!_cache.playlistDeleted) _cache.playlistDeleted = {};
    if (!_cache.playlistRefDeleted) _cache.playlistRefDeleted = {};
    if (typeof _cache.stats.goalAt !== 'number') _cache.stats.goalAt = 0;
    return _cache;
  }
  function save() { try { localStorage.setItem(LS_KEY, JSON.stringify(state())); } catch (e) {} }

  /* ---------- CEFR 难度筛选 ---------- */
  function levelEnabled(level) {
    var lv = String(level == null ? '' : level).trim().toUpperCase();
    if (!lv || CEFR_LEVELS.indexOf(lv) < 0) return true; // 未标注的旧条目一律保留
    var picked = state().settings.levels;
    return !picked || picked[lv] !== false;
  }
  function levelsEnabled() { return CEFR_LEVELS.filter(levelEnabled); }
  function setLevelEnabled(level, on) {
    var lv = String(level == null ? '' : level).trim().toUpperCase();
    if (CEFR_LEVELS.indexOf(lv) < 0) return;
    state().settings.levels[lv] = !!on;
    save();
  }
  function setLevels(values) {
    var picked = {};
    CEFR_LEVELS.forEach(function (lv) { picked[lv] = values[lv] !== false; });
    state().settings.levels = picked;
    save();
  }
  function filterByLevel(items) {
    return (items || []).filter(function (item) { return !!item && levelEnabled(item.level); });
  }

  function unitState(cid, uid) {
    var key = cid + '::' + uid;
    if (!state().units[key]) state().units[key] = { pos: 0, done: false, lastAt: 0, notes: {}, vocab: [], seconds: 0 };
    return state().units[key];
  }

  /* ---------- 播放位置分份 ----------
     learn = 全局学习进度；pl:<播单id> = 某个播单自己的进度。
     从播单听不回写全局（和 Android 端一致），笔记 / 生词 / 学完标记仍然是全局的。 */
  var progressScope = 'learn';
  function setProgressScope(scope) { progressScope = scope || 'learn'; }
  function getProgressScope() { return progressScope; }
  function playlistProgressOf(scope) {
    var s = state();
    if (!s.playlistProgress) s.playlistProgress = {};
    return s.playlistProgress[scope] || (s.playlistProgress[scope] = {});
  }
  function progressState(cid, uid) {
    if (progressScope === 'learn') return unitState(cid, uid);
    var m = playlistProgressOf(progressScope);
    var key = cid + '::' + uid;
    if (!m[key]) m[key] = { pos: 0, seg: 0, lastAt: 0 };
    return m[key];
  }

  /* ---------- 承诺段：本地学习统计（今日时长 / 连续天数 / 完成课数 / 本周曲线） ---------- */
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function dayKey(date) {
    var d = date ? new Date(date) : new Date();
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }
  function blankDay() { return { seconds: 0, dictation: 0, shadow: 0, vocab: 0, units: 0 }; }
  function dayStats(key) {
    var s = state().stats;
    key = key || dayKey();
    if (!s.days[key]) s.days[key] = blankDay();
    var d = s.days[key], b = blankDay();
    for (var k in b) if (typeof d[k] !== 'number') d[k] = 0;
    return d;
  }
  var _lastFlush = 0;
  function addStudy(seconds) {
    if (!(seconds > 0)) return;
    dayStats().seconds += seconds;
    if (Date.now() - _lastFlush > 5000) { _lastFlush = Date.now(); save(); }
  }
  function bump(kind, n) {
    var d = dayStats();
    if (typeof d[kind] !== 'number') d[kind] = 0;
    d[kind] += (typeof n === 'number' ? n : 1);
    save();
  }
  function activeDay(d) {
    return !!d && (d.seconds >= 1 || d.dictation > 0 || d.shadow > 0 || d.vocab > 0 || d.units > 0);
  }
  /* 本机贡献 + 其他设备同步过来的秒数，展示时相加；上传时只传本机 */
  function mergedDay(days, remote, key) {
    var d = days[key];
    var extra = Number((remote || {})[key] || 0);
    if (!extra) return d || blankDay();
    var out = {};
    for (var k in (d || {})) out[k] = d[k];
    out.seconds = (Number(out.seconds) || 0) + extra;
    return out;
  }
  function statsSummary() {
    var s = state(), days = s.stats.days || {}, remote = s.remoteDays || {}, today = dayKey();
    var week = [];
    for (var i = 6; i >= 0; i--) {
      var dt = new Date(); dt.setDate(dt.getDate() - i);
      var key = dayKey(dt);
      var dd = mergedDay(days, remote, key);
      week.push({ key: key, label: (dt.getMonth() + 1) + '/' + dt.getDate(), seconds: dd.seconds || 0, active: activeDay(dd) });
    }
    var cur = new Date();
    if (!activeDay(mergedDay(days, remote, dayKey(cur)))) cur.setDate(cur.getDate() - 1);
    var streak = 0;
    while (activeDay(mergedDay(days, remote, dayKey(cur))) && streak < 3650) {
      streak++; cur.setDate(cur.getDate() - 1);
    }
    var done = 0;
    Object.keys(s.units || {}).forEach(function (k) { if (s.units[k] && s.units[k].done) done++; });
    var openMistakes = (s.mistakes || []).filter(function (m) { return !m.mastered; }).length;
    var td = mergedDay(days, remote, today);
    return {
      today: td, week: week, streak: streak, done: done,
      goal: s.stats.goal, openMistakes: openMistakes,
      vocab: (s.vocab || []).length,
      reached: (td.seconds || 0) >= s.stats.goal * 60
    };
  }
  function setGoal(minutes) {
    var g = Math.max(1, Math.min(240, Math.round(Number(minutes) || 15)));
    var s = state();
    s.stats.goal = g;
    s.stats.goalAt = Date.now();
    save(); return g;
  }

  /* ---------- 巩固段：听写错词自动沉淀为错题集 ---------- */
  function mistakeKey(word, ctx) {
    return String(word).toLowerCase() + '::' + (ctx.course || '') + '::' + (ctx.unit || '') + '::' + (ctx.seg == null ? '' : ctx.seg);
  }
  function addMistake(word, ctx) {
    ctx = ctx || {};
    var w = String(word || '').trim();
    if (!w) return null;
    var arr = state().mistakes, key = mistakeKey(w, ctx), hit = null;
    arr.forEach(function (m) { if (mistakeKey(m.word, m) === key) hit = m; });
    if (hit) {
      hit.count++; hit.at = Date.now(); hit.mastered = false;
      if (ctx.typed) hit.typed = ctx.typed;
    } else {
      hit = {
        word: w, typed: ctx.typed || '', sentence: ctx.sentence || '',
        course: ctx.course || '', unit: ctx.unit || '', seg: ctx.seg == null ? 0 : ctx.seg,
        count: 1, at: Date.now(), mastered: false
      };
      arr.push(hit);
    }
    save(); return hit;
  }
  function masterMistake(i, val) {
    var m = state().mistakes[i]; if (!m) return;
    m.mastered = val !== false; save();
  }
  function removeMistake(i) { state().mistakes.splice(i, 1); save(); }
  function clearMasteredMistakes() {
    var s = state(); s.mistakes = s.mistakes.filter(function (m) { return !m.mastered; }); save();
  }
  function saveDictation(key, seg, rec) {
    var s = state();
    if (!s.dictation[key]) s.dictation[key] = {};
    s.dictation[key][seg] = rec; save();
  }
  function getDictation(key) { return state().dictation[key] || {}; }
  function markShadow(key) { state().shadow[key] = Date.now(); save(); }
  function getShadow(key) { return state().shadow[key] || 0; }
  function deleteMedia(key) { return idbDelete(STORE_MEDIA, key); }

  /* ---------- 收藏夹 / 播单（学习资产层） ----------
     统一条目：{ cid, uid, seg, title, en, zh, at }
     seg = -1 表示整课；否则表示那一句。与生词本 / 错题集一样带来源，可回原文。
     参照：APK 把「收藏夹」归入学习资产层，通知栏有独立收藏按钮；
     langstu 的收藏即带来源的生词本。播放列表在静态分析里无直接证据，按同一引用模型自建。 */
  function favKey(cid, uid, seg) { return cid + '::' + uid + '::' + seg; }
  function makeId(prefix) {
    return prefix + '-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 7);
  }
  function normalizeItem(o) {
    o = o || {};
    return {
      cid: String(o.cid || ''), uid: String(o.uid || ''),
      seg: (typeof o.seg === 'number' && o.seg >= 0) ? o.seg : -1,
      title: String(o.title || ''), en: String(o.en || ''), zh: String(o.zh || ''),
      at: Number(o.at) || Date.now()
    };
  }
  function findFavorite(cid, uid, seg) {
    var key = favKey(cid, uid, seg), arr = state().favorites, hit = null;
    arr.forEach(function (x) { if (favKey(x.cid, x.uid, x.seg) === key) hit = x; });
    return hit;
  }
  function toggleFavorite(o) {
    var s = state(), it = normalizeItem(o), arr = s.favorites;
    var key = favKey(it.cid, it.uid, it.seg), idx = -1;
    arr.forEach(function (x, i) { if (favKey(x.cid, x.uid, x.seg) === key) idx = i; });
    if (idx >= 0) {
      arr.splice(idx, 1);
      s.favDeleted[key] = Date.now();
      save(); return false;
    }
    arr.unshift(it);
    delete s.favDeleted[key];
    save(); return true;
  }
  function removeFavorite(cid, uid, seg) {
    var s = state(), key = favKey(cid, uid, seg);
    s.favorites = s.favorites.filter(function (x) { return favKey(x.cid, x.uid, x.seg) !== key; });
    s.favDeleted[key] = Date.now();
    save();
  }
  function listFavorites(kind) {
    return state().favorites.filter(function (x) {
      return !kind || (kind === 'unit' ? x.seg < 0 : x.seg >= 0);
    });
  }
  function listPlaylists() { return state().playlists; }
  function getPlaylist(id) {
    var hit = null;
    state().playlists.forEach(function (p) { if (p.id === id) hit = p; });
    return hit;
  }
  function createPlaylist(title, desc) {
    var p = {
      id: makeId('pl'), title: String(title || '新播单').slice(0, 60),
      desc: String(desc || '').slice(0, 200),
      items: [], repeat: 'off', createdAt: Date.now(), updatedAt: Date.now()
    };
    state().playlists.unshift(p); save(); return p;
  }
  function renamePlaylist(id, title) {
    var p = getPlaylist(id); if (!p) return null;
    p.title = String(title || '').slice(0, 60) || p.title; p.updatedAt = Date.now(); save(); return p;
  }
  function deletePlaylist(id) {
    var s = state();
    s.playlists = s.playlists.filter(function (p) { return p.id !== id; });
    s.playlistDeleted[id] = Date.now();
    save();
  }
  function addPlaylistItem(id, o) {
    var p = getPlaylist(id);
    if (!p) return { ok: false, reason: '播单不存在' };
    var it = normalizeItem(o);
    if (!it.cid || !it.uid) return { ok: false, reason: '条目缺少来源课程' };
    var dup = p.items.some(function (x) {
      return favKey(x.cid, x.uid, x.seg) === favKey(it.cid, it.uid, it.seg);
    });
    if (dup) return { ok: false, reason: '这一句已在该播单中' };
    p.items.push(it); p.updatedAt = Date.now(); save();
    return { ok: true, item: it };
  }
  function removePlaylistItem(id, index) {
    var s = state(), p = getPlaylist(id); if (!p) return;
    var it = p.items[index];
    p.items.splice(index, 1); p.updatedAt = Date.now();
    if (it) s.playlistRefDeleted[id + '@' + favKey(it.cid, it.uid, it.seg)] = Date.now();
    save();
  }
  function movePlaylistItem(id, index, delta) {
    var p = getPlaylist(id); if (!p) return false;
    var j = index + delta;
    if (j < 0 || j >= p.items.length) return false;
    var t = p.items[index]; p.items[index] = p.items[j]; p.items[j] = t;
    p.updatedAt = Date.now(); save(); return true;
  }
  function setPlaylistRepeat(id, mode) {
    var p = getPlaylist(id); if (!p) return;
    p.repeat = (mode === 'all' ? 'all' : 'off'); p.updatedAt = Date.now(); save();
  }
  function exportPlaylist(id) {
    var p = getPlaylist(id); if (!p) return '';
    return JSON.stringify({
      schemaVersion: 1, kind: 'lingua-playlist', exportedAt: new Date().toISOString(),
      title: p.title, desc: p.desc, repeat: p.repeat, items: p.items
    }, null, 2);
  }
  function importPlaylist(text) {
    var o = JSON.parse(text);
    if (!o || !Array.isArray(o.items)) throw new Error('不是有效的播单 JSON（缺 items）');
    var p = createPlaylist(o.title || '导入的播单', o.desc || '');
    o.items.forEach(function (it) { addPlaylistItem(p.id, it); });
    if (o.repeat === 'all') setPlaylistRepeat(p.id, 'all');
    return p;
  }

  function exportState() { return JSON.stringify(state(), null, 2); }
  function importState(text) {
    var o = JSON.parse(text);
    if (!o || typeof o !== 'object') throw new Error('数据格式不正确');
    _cache = o; state(); save(); return true;
  }

  /* ---------- 词形还原（极简，用于点词查义） ---------- */
  function wordForms(w) {
    var s = String(w || '').toLowerCase().replace(/[^a-z'\-]/g, '').replace(/^'+|'+$/g, '');
    if (!s) return [];
    var out = [s];
    if (/ies$/.test(s)) out.push(s.slice(0, -3) + 'y');
    if (/(ches|shes|sses|xes|zes)$/.test(s)) out.push(s.slice(0, -2));
    if (/s$/.test(s) && !/(ss|us|is)$/.test(s)) out.push(s.slice(0, -1));
    if (/ed$/.test(s)) { out.push(s.slice(0, -2)); out.push(s.slice(0, -1)); }
    if (/ing$/.test(s)) { out.push(s.slice(0, -3)); out.push(s.slice(0, -3) + 'e'); }
    if (/ly$/.test(s)) out.push(s.slice(0, -2));
    return out;
  }

  /* ---------- 词级时间轴：有 words[] 用精确值，无则按词长句内均分插值 ---------- */
  function wordTokens(en) {
    return String(en || '').match(/[A-Za-z][A-Za-z'\-]*/g) || [];
  }
  function attachWordTiming(segs) {
    (segs || []).forEach(function (s) {
      if (s.words && s.words.length) {
        s.wordTiming = 'exact';
        var original = s.words;
        s.words = original.map(function (w, i) {
          var start = Number(w.start != null ? w.start : (w.time != null ? w.time : s.start));
          if (!isFinite(start)) start = s.start;
          var next = original[i + 1];
          var rawEnd = w.end != null ? w.end : (w.next_start != null ? w.next_start : (next ? next.start : s.end));
          var end = Number(rawEnd);
          if (!isFinite(end) || end <= start) end = s.end;
          return { start: start, end: Math.max(start, end), text: w.text || w.word || '' };
        });
        return;
      }
      var toks = wordTokens(s.en), total = 0;
      toks.forEach(function (t) { total += t.length + 1; });
      if (!total) { s.words = []; s.wordTiming = 'none'; return; }
      var span = Math.max(0.1, (s.end || s.start + 4) - s.start), cur = s.start;
      s.words = toks.map(function (t) {
        var dur = span * (t.length + 1) / total;
        var w = { start: cur, end: cur + dur, text: t };
        cur += dur; return w;
      });
      s.wordTiming = 'interpolated';
    });
    return segs;
  }

  /* ---------- 字幕轨：内联多轨 + 音轨 LRC 统一登记 ---------- */
  function getSubTracks(unit, trackIndex) {
    if (!unit) return [];
    var activeTrack = typeof trackIndex === 'number' ? trackIndex : (unit.trackIndex || 0);
    var cacheKey = '_subTracks' + activeTrack;
    if (unit[cacheKey]) return unit[cacheKey];
    var list = [];
    (unit.subtitleDefs || []).forEach(function (st) {
      var owner = typeof st.audioIndex === 'number' ? st.audioIndex : -1;
      if (owner !== -1 && owner !== activeTrack) return;
      var entry = {
        id: st.id || '', label: st.label, audioIndex: owner,
        version: st.version || '', sha256: st.sha256 || '', segmentation: st.segmentation || null
      };
      if (st.segments && st.segments.length) {
        entry.segments = attachWordTiming(toSegments(st.segments)); entry.lrc = '';
      } else { entry.segments = null; entry.lrc = st.lrc || ''; }
      list.push(entry);
    });
    if (!list.length && unit.segments && unit.segments.length) {
      list.push({ label: '内联字幕', segments: attachWordTiming(unit.segments), lrc: '' });
    }
    var tr = (unit.tracks || [])[activeTrack];
    if (tr && tr.lrc) list.push({ label: (tr.label || ('音轨 ' + (activeTrack + 1))) + ' · 字幕', segments: null, lrc: tr.lrc, audioIndex: activeTrack });
    if (!list.length) list.push({ label: '无字幕', segments: [], lrc: '' });
    unit[cacheKey] = list;
    return list;
  }

  /* ---------- 听写比对：词级 LCS 对齐，差异词标红 ---------- */
  function dictTokens(s) {
    return String(s || '').toLowerCase().replace(/[^a-z0-9'\- ]/g, ' ').trim().split(/\s+/).filter(Boolean);
  }
  function diffWords(expected, typed) {
    var a = dictTokens(expected), b = dictTokens(typed);
    var n = a.length, m = b.length, i, j, dp = [];
    for (i = 0; i <= n; i++) dp.push(new Array(m + 1).fill(0));
    for (i = n - 1; i >= 0; i--) {
      for (j = m - 1; j >= 0; j--) {
        dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    var ops = [];
    i = 0; j = 0;
    while (i < n || j < m) {
      if (i < n && j < m && a[i] === b[j]) { ops.push({ type: 'ok', expected: a[i], typed: b[j] }); i++; j++; }
      else if (j < m && (i >= n || dp[i][j + 1] >= dp[i + 1][j])) { ops.push({ type: 'extra', expected: '', typed: b[j] }); j++; }
      else { ops.push({ type: 'missing', expected: a[i], typed: '' }); i++; }
    }
    var merged = [];
    for (i = 0; i < ops.length; i++) {
      var o = ops[i], nx = ops[i + 1];
      if (o.type === 'missing' && nx && nx.type === 'extra') {
        merged.push({ type: 'wrong', expected: o.expected, typed: nx.typed }); i++;
      } else if (o.type === 'extra' && nx && nx.type === 'missing') {
        merged.push({ type: 'wrong', expected: nx.expected, typed: o.typed }); i++;
      } else merged.push(o);
    }
    var correct = merged.filter(function (o) { return o.type === 'ok'; }).length;
    var wrongWords = merged.filter(function (o) { return o.type !== 'ok' && o.type !== 'extra'; })
      .map(function (o) { return o.expected; });
    return {
      ops: merged, correct: correct, total: n,
      accuracy: n ? Math.round(correct / n * 100) : 100,
      perfect: n > 0 && correct === n && merged.length === n,
      wrongWords: wrongWords
    };
  }

  global.LCore = {
    abs: abs, parseLrc: parseLrc, parseSrt: parseSrt, parseSubtitle: parseSubtitle,
    toSegments: toSegments, normalizePackage: normalizePackage, getSubTracks: getSubTracks,
    buildChapters: buildChapters,
    wordTokens: wordTokens, attachWordTiming: attachWordTiming, diffWords: diffWords,
    saveMedia: saveMedia, loadMediaUrl: loadMediaUrl, loadMediaText: loadMediaText,
    deleteMedia: deleteMedia,
    saveCourse: saveCourse, listCourses: listCourses, getCourse: getCourse, deleteCourse: deleteCourse,
    saveEpisode: saveEpisode, getEpisode: getEpisode, listEpisodeKeys: listEpisodeKeys,
    deleteEpisode: deleteEpisode, saveMeta: saveMeta, getMeta: getMeta,
    clearMediaCache: clearMediaCache, clearAllData: clearAllData,
    state: state, save: save, unitState: unitState,
    CEFR_LEVELS: CEFR_LEVELS, levelEnabled: levelEnabled, levelsEnabled: levelsEnabled,
    setLevelEnabled: setLevelEnabled, setLevels: setLevels, filterByLevel: filterByLevel,
    progressState: progressState, setProgressScope: setProgressScope, getProgressScope: getProgressScope,
    dayKey: dayKey, dayStats: dayStats, addStudy: addStudy, bump: bump,
    statsSummary: statsSummary, setGoal: setGoal,
    addMistake: addMistake, masterMistake: masterMistake, removeMistake: removeMistake,
    clearMasteredMistakes: clearMasteredMistakes,
    saveDictation: saveDictation, getDictation: getDictation,
    markShadow: markShadow, getShadow: getShadow,
    favKey: favKey, makeId: makeId, normalizeItem: normalizeItem,
    findFavorite: findFavorite, toggleFavorite: toggleFavorite,
    removeFavorite: removeFavorite, listFavorites: listFavorites,
    listPlaylists: listPlaylists, getPlaylist: getPlaylist,
    createPlaylist: createPlaylist, renamePlaylist: renamePlaylist,
    deletePlaylist: deletePlaylist, addPlaylistItem: addPlaylistItem,
    removePlaylistItem: removePlaylistItem, movePlaylistItem: movePlaylistItem,
    setPlaylistRepeat: setPlaylistRepeat,
    exportPlaylist: exportPlaylist, importPlaylist: importPlaylist,
    exportState: exportState, importState: importState, wordForms: wordForms
  };
})(window);
