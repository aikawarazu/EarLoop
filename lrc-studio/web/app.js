/* LRC Studio 前端：波形 + 句表 + 同步高亮。重活都在 Python 侧，这里只管交互与显示。 */
(function () {
  'use strict';

  var $ = function (s) { return document.querySelector(s); };
  var api = null;
  var audio = null;
  var stopAt = -1;
  var pendingRowSeek = null;  // 试听句 seek 尚未落位：{ target, end, timer }
  var rafPending = false;
  var checkTimer = null;
  var toastTimer = null;

  var S = { units: [], cur: -1, sel: -1, title: '', drag: null, follow: true };

  /* ---------------------------------------------------------- 工具 */

  var ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return ESC[c]; });
  }
  function pad(n) { return n < 10 ? '0' + n : '' + n; }
  function fmtClock(t) {
    t = Math.max(0, Number(t) || 0);
    var m = Math.floor(t / 60), s = t - m * 60;
    return pad(m) + ':' + (s < 10 ? '0' : '') + s.toFixed(1);
  }
  function baseName(p) { return String(p).replace(/\\/g, '/').split('/').pop(); }
  function stem(p) { return baseName(p).replace(/\.[^.]+$/, ''); }
  function curUnit() { return S.units[S.cur] || null; }

  function toast(msg, bad) {
    var el = $('#toast');
    el.textContent = msg;
    el.className = 'toast show' + (bad ? ' bad' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.className = 'toast'; }, bad ? 5200 : 2600);
  }
  function status(m) { $('#status').textContent = m; }
  function setProgress(v, note) {
    $('#prog-bar').style.width = Math.max(0, Math.min(100, v || 0)) + '%';
    $('#prog-note').textContent = note || (v > 0 ? Math.round(v) + '%' : '');
  }
  async function call(method) {
    var args = Array.prototype.slice.call(arguments, 1);
    try { return await api[method].apply(api, args); }
    catch (e) {
      toast(String((e && e.message) || e).replace(/^Error:\s*/, ''), true);
      throw e;
    }
  }

  /* ---------------------------------------------------------- 启动 */

  function whenReady() {
    if (window.LrcBridge) return window.LrcBridge.ready();
    return new Promise(function (resolve) {
      if (window.pywebview && window.pywebview.api) return resolve(window.pywebview.api);
      window.addEventListener('pywebviewready', function () { resolve(window.pywebview.api); }, { once: true });
      var n = 0, t = setInterval(function () {
        if (window.pywebview && window.pywebview.api) { clearInterval(t); resolve(window.pywebview.api); }
        else if (++n > 200) clearInterval(t);
      }, 50);
    });
  }

  async function boot() {
    audio = $('#audio');
    bind();
    recalc();            // 先把概览与体检铺成 0，避免等后端时右栏空一块
    scheduleDraw();
    api = await whenReady();
    if (!api) { toast('窗口桥接未就绪', true); return; }
    var env;
    try { env = await api.env(); } catch (e) { toast('读取环境失败', true); return; }
    var sel = $('#backend');
    sel.innerHTML = env.backends.map(function (b) {
      return '<option value="' + b.id + '"' + (b.ready ? '' : ' disabled') + '>' +
        esc(b.name) + (b.ready ? '' : ' · 未安装') + '</option>';
    }).join('');
    // 默认走「生成字幕」：优先 Whisper large-v3，其次 FunASR，最后才退回别的方式
    var readyMap = {};
    env.backends.forEach(function (b) { readyMap[b.id] = b.ready; });
    var prefer = ['whisper', 'funasr', 'vad', 'srt'].filter(function (id) { return readyMap[id]; });
    sel.value = prefer[0] || 'srt';

    var mdl = $('#model');
    var models = env.models || [];
    mdl.innerHTML = models.map(function (m) {
      return '<option value="' + m.name + '">' + m.name + (m.cached ? '' : ' · 需下载') + '</option>';
    }).join('');
    var order = ['large-v3', 'medium.en', 'medium', 'small.en', 'small',
      'base.en', 'base', 'tiny.en', 'tiny'];
    var cachedNames = models.filter(function (m) { return m.cached; }).map(function (m) { return m.name; });
    var pick = order.filter(function (n) { return cachedNames.indexOf(n) >= 0; })[0];
    if (pick) mdl.value = pick;
    syncBackend();

    S.output = env.output;
    var outName = String(env.output).replace(/\\/g, '/').split('/').filter(Boolean).pop();
    $('#env-hint').textContent = outName;
    $('#env-hint').title = env.output;
    status('就绪');
    recalc();
    scheduleDraw();
    await openFromHub();
  }

  // 从资源中心 /studio/?sid=&uid= 直接打开某一期：媒体路径由 hub 给出
  async function openFromHub() {
    var p = new URLSearchParams(location.search);
    var sid = p.get('sid'), uid = p.get('uid');
    if (!sid || !uid) return;
    try {
      var res = await fetch('/api/v1/series/' + encodeURIComponent(sid) +
        '/units/' + encodeURIComponent(uid) + '/paths');
      if (!res.ok) throw new Error('HTTP ' + res.status);
      var info = await res.json();
      var src = info.video || info.audio;
      if (!src) { toast('这一期没有本地媒体', true); return; }
      status('打开 ' + (info.name || '单元') + ' …');
      var u = await call('load', src);
      u.stem = info.name || u.stem;
      u.sentences = []; u.backend = ''; u.subName = '';
      u.content = info.content || null;
      u.pid = info.pid || 'main';
      if (info.lrc) {
        try {
          var data = await call('read_subtitle', info.lrc);
          u.sentences = data.sentences || [];
          u.backend = 'srt'; u.subName = data.name;
        } catch (e) { /* 没有字幕也能打开 */ }
      }
      u.name = info.name || u.name;
      S.units.push(u);
      renderUnits();
      selectUnit(0);
      var saveBtn = $('#btn-hub-save');
      if (saveBtn) saveBtn.hidden = false;
      toast('已从资源中心打开：' + (info.name || u.stem));
    } catch (e) {
      toast('打开资源中心单元失败：' + (e.message || e), true);
    }
  }

  function syncBackend() {
    var v = $('#backend').value;
    var w = v === 'whisper';
    var f = v === 'funasr';
    $('#model').hidden = !w;
    $('#funasr-model').hidden = !f;
    $('#funasr-speaker-wrap').hidden = !f;
    $('#lang').hidden = !(w || f);
    $('#btn-align').textContent = {
      whisper: '生成字幕',
      funasr: '生成字幕',
      vad: '静音切句',
      srt: '导入并套用',
    }[v] || '开始';
  }

  window.__onEvent = function (name, p) {
    if (name === 'progress') setProgress(p.value, p.note);
    else if (name === 'error') toast(p.message, true);
  };

  /* ---------------------------------------------------------- 素材 */

  async function addAudio() {
    var files = await api.pick_audio();
    if (!files || !files.length) return;
    var added = 0;
    for (var i = 0; i < files.length; i++) {
      var f = files[i];
      if (/\.(lrc|srt|vtt)$/i.test(f)) { await applySubtitle(f); continue; }
      if (S.units.some(function (u) { return u.path === f; })) continue;
      status('读取 ' + baseName(f) + ' …');
      var info = await call('load', f);
      info.sentences = []; info.backend = ''; info.subName = '';
      S.units.push(info);
      added++;
    }
    renderUnits();
    if (S.cur < 0 && S.units.length) selectUnit(0);
    status('就绪');
    if (added) toast('已导入 ' + added + ' 个素材');
  }

  async function importSub() {
    var files = await api.pick_subtitle();
    if (!files || !files.length) return;
    await applySubtitle(files[0]);
  }

  async function applySubtitle(path) {
    var data = await call('read_subtitle', path);
    var name = stem(path);
    var idx = S.units.findIndex(function (u) { return u.stem === name; });
    if (idx < 0) idx = S.cur;
    if (idx < 0) { toast('还没有素材，请先导入音视频', true); return; }
    var u = S.units[idx];
    u.sentences = data.sentences; u.backend = 'srt'; u.subName = data.name;
    if (S.cur !== idx) selectUnit(idx);
    else { renderRows(); recalc(); scheduleDraw(); }
    renderUnits();
    toast('已导入 ' + data.sentences.length + ' 句 · ' + data.name);
  }

  function removeUnit(i) {
    if (!S.units[i]) return;
    var wasCur = S.cur;
    S.units.splice(i, 1);
    S.sel = -1;

    if (!S.units.length) {
      S.cur = -1;
      audio.pause();
      audio.removeAttribute('src');
      try { audio.load(); } catch (e) { /* 忽略 */ }
      $('#time-total').textContent = '00:00.0';
      $('#time-now').textContent = '00:00.0';
      renderUnits(); renderRows(); recalc(); scheduleDraw();
      return;
    }
    var next = i < wasCur ? wasCur - 1 : (i === wasCur ? Math.min(i, S.units.length - 1) : wasCur);
    S.cur = -1;
    selectUnit(Math.max(0, next));
  }

  function selectUnit(i) {
    if (i === S.cur || !S.units[i]) return;
    S.cur = i; S.sel = -1;
    var u = S.units[i];
    audio.src = u.fileUrl;
    audio.load();
    audio.addEventListener('loadedmetadata', function () {
      if (!u.duration || u.duration <= 0) { u.duration = audio.duration || 0; renderUnits(); }
      $('#time-total').textContent = fmtClock(u.duration);
      scheduleDraw();
    }, { once: true });
    $('#time-total').textContent = fmtClock(u.duration || 0);
    $('#time-now').textContent = '00:00.0';
    renderUnits(); renderRows(); recalc(); renderContentEditor(); scheduleDraw();
  }

  function renderUnits() {
    var box = $('#unit-list');
    $('#unit-count').textContent = S.units.length;
    if (!S.units.length) {
      box.innerHTML = '<div class="empty">还没有素材。<br>点左上角「导入音视频」。</div>';
      return;
    }
    box.innerHTML = S.units.map(function (u, i) {
      var cls = 'unit' + (i === S.cur ? ' on' : '') + (u.sentences.length ? ' has-sub' : '');
      var tag = u.isVideo ? '<i class="u-tag">视频</i>' : '';
      return '<div class="' + cls + '" data-act="unit" data-i="' + i + '">' +
        '<div class="u-name" title="' + esc(u.source || u.name) + '">' + tag + esc(u.name) + '</div>' +
        '<span class="u-dot"></span>' +
        '<button class="u-x" data-act="unit-del" data-i="' + i + '" title="移除这个素材">&#10005;</button>' +
        '<div class="u-meta"><span>' + fmtClock(u.duration || 0) +
        '</span><span>' + u.sentences.length + ' 句</span></div></div>';
    }).join('');
  }

  /* ---------------------------------------------------------- 波形 */

  function scheduleDraw() {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(function () { rafPending = false; drawWave(); });
  }

  function rowAt(t) {
    var u = curUnit();
    if (!u || !u.sentences.length) return -1;
    var a = u.sentences, lo = 0, hi = a.length - 1, ans = -1;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      if (a[mid].start <= t + 0.001) { ans = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return ans;
  }

  var TICK_H = 14;

  function waveLayout(h) {
    var waveH = Math.max(24, (h - TICK_H - 10) * 0.66);
    var trackY = waveH + 8;
    return { waveH: waveH, trackY: trackY, trackH: Math.max(6, h - TICK_H - 6 - trackY) };
  }

  function niceStep(dur, width) {
    var steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200];
    var maxTicks = Math.max(2, Math.floor((width || 800) / 76));
    for (var i = 0; i < steps.length; i++) {
      if (dur / steps[i] <= maxTicks) return steps[i];
    }
    return 1800;
  }

  function fmtTick(t) {
    var m = Math.floor(t / 60), s = Math.round(t - m * 60);
    if (s === 60) { m += 1; s = 0; }
    return m + ':' + (s < 10 ? '0' + s : s);
  }

  function drawWave() {
    var cv = $('#wave');
    if (!cv) return;
    var r = $('#wave-wrap').getBoundingClientRect();
    var w = r.width, h = r.height;
    if (!w || !h) return;
    var dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    }
    var g = cv.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);

    var u = curUnit(), emp = $('#wave-empty');
    if (!u) { if (emp) emp.style.display = 'flex'; return; }
    if (emp) emp.style.display = 'none';

    var dur = u.duration || 1;
    var X = function (t) { return (t / dur) * w; };
    var lay = waveLayout(h);
    var waveH = lay.waveH, trackY = lay.trackY, trackH = lay.trackH;
    var step = niceStep(dur, w);

    for (var tt = 0; tt <= dur + 0.001; tt += step) {
      var tx = X(tt);
      g.fillStyle = tx === 0 ? 'rgba(255,255,255,0.09)' : 'rgba(255,255,255,0.042)';
      g.fillRect(Math.round(tx), 0, 1, waveH);
    }

    g.fillStyle = 'rgba(76,141,255,0.18)';
    for (var i = 0; i < u.sentences.length; i++) {
      var s0 = u.sentences[i];
      var bw = Math.max(1, X(s0.end) - X(s0.start) - 1);
      g.fillRect(X(s0.start), trackY, bw, trackH);
    }
    g.fillStyle = 'rgba(76,141,255,0.20)';
    g.fillRect(0, trackY, w, 1);

    var wf = u.waveform || [], n = wf.length;
    if (n) {
      var barW = Math.max(1, (w / n) * 0.82), mid = waveH / 2;
      g.fillStyle = '#2c3648';
      for (var k = 0; k < n; k++) {
        var bh = Math.max(1, wf[k] * waveH * 0.92);
        g.fillRect((k / n) * w, mid - bh / 2, barW, bh);
      }
    }

    var px = X(audio && isFinite(audio.currentTime) ? audio.currentTime : 0);
    g.fillStyle = 'rgba(76,141,255,0.13)';
    g.fillRect(0, 0, px, waveH);

    var ci = rowAt(audio ? audio.currentTime : 0);
    if (ci >= 0 && u.sentences[ci]) {
      var cs = u.sentences[ci], cw = Math.max(1, X(cs.end) - X(cs.start));
      g.fillStyle = 'rgba(255,165,61,0.24)';
      g.fillRect(X(cs.start), 0, cw, waveH);
      g.fillRect(X(cs.start), trackY, cw, trackH);
    }

    if (S.sel >= 0 && u.sentences[S.sel]) {
      var ss = u.sentences[S.sel], xs = X(ss.start), xe = X(ss.end);
      g.fillStyle = 'rgba(76,141,255,0.22)';
      g.fillRect(xs, 0, Math.max(1, xe - xs), waveH);
      g.fillStyle = '#4c8dff';
      g.fillRect(xs - 1, 0, 2.5, waveH); g.fillRect(xe - 1.5, 0, 2.5, waveH);
      g.fillRect(xs - 4, 0, 9, 5); g.fillRect(xe - 4.5, 0, 9, 5);
    }

    g.font = '9px ui-monospace, Consolas, monospace';
    g.textBaseline = 'bottom';
    for (var tb = 0; tb <= dur + 0.001; tb += step) {
      var bx = X(tb);
      g.fillStyle = '#4a5265';
      g.textAlign = bx < 16 ? 'left' : (bx > w - 24 ? 'right' : 'center');
      g.fillText(fmtTick(tb), bx, h - 2);
    }

    g.fillStyle = '#ff6161';
    g.fillRect(px - 0.75, 0, 1.5, h - TICK_H);
  }

  function seek(t) {
    var u = curUnit();
    if (!u) return;
    cancelRowSeek();
    t = Math.max(0, Math.min(u.duration || 0, t));
    audio.currentTime = t;
    $('#time-now').textContent = fmtClock(t);
    syncCurRow();
    scheduleDraw();
  }

  function onWaveDown(e) {
    var u = curUnit();
    if (!u) return;
    var r = $('#wave-wrap').getBoundingClientRect();
    var dur = u.duration || 1, x = e.clientX;

    if (S.sel >= 0 && u.sentences[S.sel]) {
      var s = u.sentences[S.sel];
      if (Math.abs(x - (r.left + (s.start / dur) * r.width)) <= 7) { S.drag = { type: 'start', i: S.sel }; return; }
      if (Math.abs(x - (r.left + (s.end / dur) * r.width)) <= 7) { S.drag = { type: 'end', i: S.sel }; return; }
    }
    if (e.clientY - r.top >= waveLayout(r.height).trackY) {
      var i = rowAt((x - r.left) / r.width * dur);
      if (i >= 0) { setSel(i); seek(u.sentences[i].start + 0.01); return; }
    }
    S.drag = { type: 'seek' };
    seek((x - r.left) / r.width * dur);
  }

  function onWaveMove(e) {
    var wrap = $('#wave-wrap');
    var u = curUnit();
    if (!S.drag) {
      if (u && S.sel >= 0 && u.sentences[S.sel]) {
        var b = wrap.getBoundingClientRect(), d = u.duration || 1, sg = u.sentences[S.sel];
        var ds = Math.abs(e.clientX - (b.left + (sg.start / d) * b.width));
        var de = Math.abs(e.clientX - (b.left + (sg.end / d) * b.width));
        wrap.style.cursor = (ds <= 7 || de <= 7) ? 'col-resize' : 'crosshair';
      }
      return;
    }
    if (!u) return;
    var rect = wrap.getBoundingClientRect(), dur = u.duration || 1;
    var t = Math.max(0, Math.min(dur, (e.clientX - rect.left) / rect.width * dur));
    if (S.drag.type === 'seek') { seek(t); return; }
    var s = u.sentences[S.drag.i];
    if (!s) return;
    if (S.drag.type === 'start') s.start = Math.min(t, s.end - 0.05);
    else s.end = Math.max(t, s.start + 0.05);
    var row = $('#rows').querySelector('.row[data-i="' + S.drag.i + '"]');
    if (row) {
      row.querySelector('.t-start').value = s.start.toFixed(2);
      row.querySelector('.dur').textContent = (s.end - s.start).toFixed(2);
    }
    scheduleDraw(); scheduleCheck();
  }

  function onWaveUp() {
    if (!S.drag) return;
    S.drag = null;
    $('#wave-wrap').style.cursor = 'crosshair';
  }

  /* ---------------------------------------------------------- 句表 */

  function renderRows() {
    var box = $('#rows'), u = curUnit();
    if (!u || !u.sentences.length) {
      box.innerHTML = '<div class="empty">还没有字幕。<br>' +
        '自动生成：选「FunASR 转写（话者分离）」或「Whisper 转写（生成字幕）」再点「生成字幕」。<br>' +
        '已有字幕：点「导入字幕」。也可以播放时按「打点」手动添加。</div>';
      $('#sel-info').textContent = '未选中';
      return;
    }
    var frag = document.createDocumentFragment();
    u.sentences.forEach(function (s, i) {
      var row = document.createElement('div');
      row.className = 'row' + (i === S.sel ? ' is-sel' : '');
      row.dataset.i = i;
      row.innerHTML =
        '<div class="idx"><span>' + (i + 1) + '</span>' +
        '<button class="mini" data-act="row-play" data-i="' + i + '" title="试听这一句">&#9654;</button></div>' +
        '<input class="t-start" data-i="' + i + '" inputmode="decimal" value="' + s.start.toFixed(2) + '">' +
        '<input class="t-en" data-i="' + i + '" value="' + esc(s.en) + '" placeholder="英文原文">' +
        '<input class="t-zh" data-i="' + i + '" value="' + esc(s.zh) + '" placeholder="中文（可留空）">' +
        '<span class="dur">' + (s.end - s.start).toFixed(2) + '</span>';
      frag.appendChild(row);
    });
    box.innerHTML = '';
    box.appendChild(frag);
    syncCurRow(true);
    setSel(S.sel);
  }

  function ensureVisible(row) {
    var box = $('#rows');
    var top = row.offsetTop, bottom = top + row.offsetHeight;
    if (top < box.scrollTop + 4) box.scrollTop = top - 4;
    else if (bottom > box.scrollTop + box.clientHeight - 4) box.scrollTop = bottom - box.clientHeight + 4;
  }

  function editingRows() {
    var box = $('#rows'), el = document.activeElement;
    return !!el && box.contains(el) && /^(INPUT|TEXTAREA)$/.test(el.tagName);
  }

  function syncCurRow(force) {
    var u = curUnit();
    if (!u || !u.sentences.length) return;
    var i = rowAt(audio ? audio.currentTime : 0);
    var box = $('#rows');
    var prev = box.querySelector('.row.cur');
    var next = i >= 0 ? box.querySelector('.row[data-i="' + i + '"]') : null;
    if (prev === next) return;
    if (prev) prev.classList.remove('cur');
    if (next) {
      next.classList.add('cur');
      // 正在改句子时不自动滚动：滚动会把输入框光标顶回开头，字就串了
      if (force || (S.follow && !audio.paused && !editingRows())) ensureVisible(next);
    }
  }

  function setSel(i, keepView) {
    S.sel = i;
    var box = $('#rows');
    box.querySelectorAll('.row.is-sel').forEach(function (r) { r.classList.remove('is-sel'); });
    var row = i >= 0 ? box.querySelector('.row[data-i="' + i + '"]') : null;
    if (row) {
      row.classList.add('is-sel');
      if (!keepView) ensureVisible(row);
    }
    $('#sel-info').textContent = (i >= 0 && curUnit()) ? '选中第 ' + (i + 1) + ' 句' : '未选中';
    scheduleDraw();
  }

  function focusRow(i, cls) {
    var row = $('#rows').querySelector('.row[data-i="' + i + '"]');
    if (!row) return;
    var el = row.querySelector('.' + cls);
    if (!el) return;
    el.focus();
    // 只有空句子才全选。对已有内容全选，用户一打字就把原句覆盖掉了
    if (!el.value) el.select();
    else el.setSelectionRange(el.value.length, el.value.length);
    ensureVisible(row);
  }

  /* ---------------------------------------------------------- 编辑 */

  function tap() {
    var u = curUnit();
    if (!u) { toast('先导入音视频', true); return; }
    if (!audio.paused) audio.pause();
    var t = +(audio.currentTime || 0).toFixed(2);
    var idx = u.sentences.findIndex(function (s) { return Math.abs(s.start - t) < 0.05; });
    if (idx < 0) {
      var dur = u.duration || 0;
      var end = dur > t + 0.3 ? Math.min(dur, t + 2) : t + 2;
      var seg = { start: t, end: +end.toFixed(2), en: '', zh: '' };
      u.sentences.push(seg);
      u.sentences.sort(function (a, b) { return a.start - b.start; });
      idx = u.sentences.indexOf(seg);
      renderRows(); renderUnits();
    }
    setSel(idx);
    focusRow(idx, 't-en');
    scheduleCheck();
  }

  var UNDO = [];

  function delRow() {
    var u = curUnit();
    if (!u || S.sel < 0 || !u.sentences[S.sel]) return;
    UNDO.push({ unit: u, index: S.sel, row: u.sentences[S.sel] });
    if (UNDO.length > 60) UNDO.shift();
    u.sentences.splice(S.sel, 1);
    if (S.sel >= u.sentences.length) S.sel = u.sentences.length - 1;
    renderRows(); renderUnits(); recalc(); scheduleDraw();
    toast('已删除一句 · Ctrl+Z 撤销');
  }

  function undoDelete() {
    var last = UNDO.pop();
    if (!last) { toast('没有可撤销的删除', true); return; }
    var idx = S.units.indexOf(last.unit);
    if (idx < 0) { toast('这个素材已经移除，撤销不了', true); return; }
    var at = Math.max(0, Math.min(last.index, last.unit.sentences.length));
    last.unit.sentences.splice(at, 0, last.row);
    if (S.cur !== idx) { S.cur = -1; selectUnit(idx); }
    else { renderRows(); renderUnits(); recalc(); scheduleDraw(); }
    setSel(at);
    toast('已撤销删除');
  }

  function mergeSel() {
    var u = curUnit();
    if (!u || S.sel < 0 || S.sel + 1 >= u.sentences.length) { toast('选一句，再合并它的下一句', true); return; }
    var a = u.sentences[S.sel], b = u.sentences[S.sel + 1];
    a.start = Math.min(a.start, b.start);
    a.end = Math.max(a.end, b.end);
    a.en = [a.en.trim(), b.en.trim()].filter(Boolean).join(' ');
    a.zh = [a.zh.trim(), b.zh.trim()].filter(Boolean).join(' ');
    u.sentences.splice(S.sel + 1, 1);
    renderRows(); renderUnits(); recalc(); scheduleDraw();
  }

  function splitSel() {
    var u = curUnit();
    if (!u || S.sel < 0 || !u.sentences[S.sel]) { toast('先选一句', true); return; }
    var s = u.sentences[S.sel];
    var t = +(audio.currentTime || 0).toFixed(2);
    if (t <= s.start + 0.1 || t >= s.end - 0.1) { toast('把播放头移到这句中间再拆', true); return; }
    var ratio = Math.max(0.03, Math.min(0.97, (t - s.start) / Math.max(0.01, s.end - s.start)));
    var cut = function (text) {
      if (!text) return ['', ''];
      var n = Math.round(text.length * ratio);
      var sp = text.lastIndexOf(' ', n);
      if (sp > 3 && sp < text.length - 3) n = sp;
      return [text.slice(0, n).trim(), text.slice(n).trim()];
    };
    var ce = cut(s.en), cz = cut(s.zh);
    if ((s.en && (!ce[0] || !ce[1])) || (s.zh && (!cz[0] || !cz[1]))) {
      toast('这句太短，拆不出两句', true); return;
    }
    var right = { start: t, end: s.end, en: ce[1], zh: cz[1] };
    s.en = ce[0]; s.zh = cz[0]; s.end = t;
    u.sentences.splice(S.sel + 1, 0, right);
    renderRows(); renderUnits(); recalc(); scheduleDraw();
  }

  function cancelRowSeek() {
    if (!pendingRowSeek) return;
    clearTimeout(pendingRowSeek.timer);
    pendingRowSeek = null;
  }

  function startAudioPlay(endMark) {
    var p = audio.play();
    if (p && typeof p.catch === 'function') {
      p.catch(function () { if (endMark != null && stopAt === endMark) stopAt = -1; });
    }
  }

  function finishRowSeek(pending) {
    if (pendingRowSeek !== pending) return;
    clearTimeout(pending.timer);
    pendingRowSeek = null;
    stopAt = pending.end;
    startAudioPlay(pending.end);
  }

  function playRow(i) {
    var u = curUnit();
    if (!u || !u.sentences[i]) return;
    var s = u.sentences[i];
    cancelRowSeek();
    stopAt = -1;
    audio.pause();
    setSel(i);  // 选中态立刻反馈，不等 seek
    var pending = { target: s.start, end: s.end, timer: null };
    pendingRowSeek = pending;
    var wasAt = audio.currentTime;
    pending.timer = setTimeout(function () {
      if (pendingRowSeek === pending) finishRowSeek(pending);
    }, 2000);
    audio.currentTime = pending.target;
    if (Math.abs(wasAt - pending.target) <= 0.01) finishRowSeek(pending);
  }

  function togglePlay() {
    if (!curUnit()) return;
    cancelRowSeek();
    if (audio.paused) { stopAt = -1; startAudioPlay(null); } else audio.pause();
  }

  /* ---------------------------------------------------------- 对齐 */

  async function runAlign() {
    var u = curUnit();
    if (!u) { toast('先导入音视频', true); return; }
    var backend = $('#backend').value;
    var opts = { backend: backend };

    if (backend === 'srt') {
      var subs = await api.pick_subtitle();
      if (!subs || !subs.length) return;
      opts.subtitle = subs[0];
    } else if (backend === 'vad') {
      var txt = await api.pick_text();
      if (txt && txt.length) opts.text = txt[0];
    } else if (backend === 'whisper') {
      opts.model = $('#model').value;
      opts.lang = $('#lang').value;
    } else if (backend === 'funasr') {
      opts.funasrModel = $('#funasr-model').value;
      opts.funasrSpeaker = $('#funasr-speaker').checked;
      opts.lang = $('#lang').value;
    }

    var busyText = {
      whisper: '转写中…',
      funasr: 'FunASR 转写中…',
      vad: '切分中…',
      srt: '解析字幕中…',
    }[backend] || '处理中…';
    $('#btn-align').disabled = true;
    $('#btn-cancel').hidden = false;
    status(busyText);
    try {
      var res = await call('align', u.path, opts);
      u.sentences = res.sentences;
      u.backend = res.backend;
      if (res.duration) u.duration = res.duration;
      renderRows(); renderUnits(); recalc(); scheduleDraw();
      toast('已得到 ' + res.sentences.length + ' 句 · ' + busyText.replace('中…', ''));
      status('就绪');
    } catch (e) {
      status('处理失败');
    } finally {
      $('#btn-align').disabled = false;
      $('#btn-cancel').hidden = true;
      setProgress(0, '');
    }
  }

  /* ---------------------------------------------------------- 体检 */

  function checkTimeline(rows, duration) {
    var out = [];
    for (var i = 0; i < rows.length; i++) {
      var s = rows[i], tag = '第 ' + (i + 1) + ' 句';
      if (s.start < 0) out.push({ level: 'error', index: i, msg: tag + '：起点为负' });
      if (s.end <= s.start) out.push({ level: 'error', index: i, msg: tag + '：终点不大于起点' });
      if (!(s.en || '').trim() && !(s.zh || '').trim()) {
        out.push({ level: 'error', index: i, msg: tag + '：没有任何文本' });
      } else if (!(s.en || '').trim()) {
        out.push({ level: 'error', index: i, msg: tag + '：缺英文原文，App 会跳过这句' });
      }
      var span = s.end - s.start;
      if (span > 0 && span < 0.3) out.push({ level: 'warn', index: i, msg: tag + '：只有 ' + span.toFixed(2) + ' 秒' });
      if (span > 25) out.push({ level: 'warn', index: i, msg: tag + '：长达 ' + span.toFixed(1) + ' 秒，建议拆分' });
      if (duration && s.end > duration + 0.5) {
        out.push({ level: 'error', index: i, msg: tag + '：超出总时长 ' + duration.toFixed(1) + ' 秒' });
      }
      if (i) {
        var p = rows[i - 1];
        if (s.start < p.start) out.push({ level: 'error', index: i, msg: tag + '：起点早于上一句' });
        else if (s.start < p.end - 0.01) {
          out.push({ level: 'warn', index: i, msg: tag + '：与上一句重叠 ' + (p.end - s.start).toFixed(2) + ' 秒' });
        }
      }
    }
    return out;
  }

  function scheduleCheck() {
    clearTimeout(checkTimer);
    checkTimer = setTimeout(recalc, 320);
  }

  function recalc() {
    var u = curUnit(), rows = u ? u.sentences : [];
    var issues = checkTimeline(rows, u ? u.duration : 0);
    var box = $('#issues');
    $('#issue-count').textContent = issues.length;
    if (!issues.length) {
      box.innerHTML = '<div class="empty sm">没有问题</div>';
    } else {
      var order = { error: 0, warn: 1, info: 2 };
      issues.sort(function (a, b) { return order[a.level] - order[b.level]; });
      box.innerHTML = issues.slice(0, 60).map(function (x) {
        return '<div class="issue ' + x.level + '" data-act="goto" data-i="' + x.index + '">' +
          '<span class="bar"></span><span>' + esc(x.msg) + '</span></div>';
      }).join('');
    }

    var zh = rows.filter(function (s) { return (s.zh || '').trim(); }).length;
    var words = 0;
    rows.forEach(function (s) {
      var m = (s.en || '').match(/[A-Za-z']+/g);
      if (m) words += m.length;
    });
    var end = rows.reduce(function (m, s) { return Math.max(m, s.end || 0); }, 0);
    $('#overview').innerHTML =
      '<div class="ov"><b>' + rows.length + '</b><span>句子</span></div>' +
      '<div class="ov"><b>' + words + '</b><span>英文词</span></div>' +
      '<div class="ov"><b>' + zh + '</b><span>有中文</span></div>' +
      '<div class="ov"><b>' + fmtClock(end) + '</b><span>时间轴长度</span></div>';
  }

  /* ---------------------------------------------------------- 导出 */

  function setExportOut(html) { $('#export-out').innerHTML = html; }

  async function exportText(kind) {
    var u = curUnit();
    if (!u || !u.sentences.length) { toast('没有句子可导出', true); return; }
    var res = await call('export_text', { kind: kind, name: u.stem, sentences: u.sentences });
    if (!res || res.cancelled) return;
    toast('已导出 ' + res.sentences + ' 句');
    setExportOut('已导出 <b>' + kind.toUpperCase() + '</b> · ' + res.sentences + ' 句' +
      '<span class="path">' + esc(res.path) + '</span>' +
      '<button class="btn sm" data-act="reveal" data-path="' + esc(res.path) + '">打开所在文件夹</button>');
  }

  async function aiEnrich() {
    if (AI.busy) { toast('AI 任务正在运行', true); return; }
    var u = curUnit();
    if (!u || !u.sentences.length) { toast('先有字幕再丰富', true); return; }
    var writeZh = !!$('#enrich-zh').checked;
    var parts = ['words', 'phrases', 'grammar', 'questions', 'quiz', 'summary'];
    if (writeZh) parts.push('zh');
    AI.busy = true;
    $('#btn-enrich').disabled = true;
    $('#btn-enrich-cancel').hidden = false;
    status('AI 丰富中…');
    try {
      var res = await call('enrich', {
        sentences: u.sentences,
        title: u.stem,
        unitId: u.stem,
        parts: parts
      });
      u.sentences = res.sentences || u.sentences;
      u.content = res.content;
      u.backend = 'ai-enrich';
      renderRows(); renderUnits(); recalc(); renderContentEditor(); scheduleDraw();
      var c = res.counts || {};
      var msg = '已丰富：词 ' + (c.words || 0) + ' · 短语 ' + (c.phrases || 0) +
        ' · 语法 ' + (c.grammar || 0) + ' · 题 ' + ((c.questions || 0) + (c.quiz || 0)) +
        (writeZh ? '' : '（译文未改动）');
      toast(msg);
      if (res.warnings && res.warnings.length) {
        status('完成，有 ' + res.warnings.length + ' 条被丢弃');
      } else {
        status('就绪');
      }
    } catch (e) {
      status(String((e && e.message) || e).replace(/^Error:\s*/, '') || '丰富失败');
    } finally {
      AI.busy = false;
      $('#btn-enrich').disabled = false;
      $('#btn-enrich-cancel').hidden = true;
      setProgress(0, '');
    }
  }

  function lrcText(rows) {
    function ts(t) {
      t = Math.max(0, Number(t) || 0);
      var m = Math.floor(t / 60), s = t - m * 60;
      return pad(m) + ':' + (s < 10 ? '0' : '') + s.toFixed(2);
    }
    return rows.map(function (s) {
      return '[' + ts(s.start) + ']' + (s.en || '') + (s.zh ? ' | ' + s.zh : '');
    }).join('\n');
  }

  async function saveToHub() {
    var p = new URLSearchParams(location.search);
    var sid = p.get('sid'), uid = p.get('uid');
    var u = curUnit();
    if (!sid || !uid || !u) { toast('不是从资源中心打开的单元', true); return; }
    if (!u.sentences.length) { toast('没有字幕可保存', true); return; }
    status('保存到资源中心…');
    try {
      var res = await fetch('/api/v1/series/' + encodeURIComponent(sid) +
        '/units/' + encodeURIComponent(uid) + '/subtitles', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          pid: u.pid || 'main',
          label: u.subName || '英中对照',
          text: lrcText(u.sentences),
          name: (u.stem || 'editor') + '.lrc'
        })
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      var pack = await res.json();
      if (u.content) {
        await fetch('/api/v1/series/' + encodeURIComponent(sid) +
          '/units/' + encodeURIComponent(uid) + '/content', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ content: u.content })
        });
      }
      toast('已写回资源中心 · v' + (pack.version || 1));
      status('就绪');
    } catch (e) {
      toast('写回失败：' + (e.message || e), true);
      status('写回失败');
    }
  }

  async function exportPack() {
    var list = S.units.filter(function (u) { return u.sentences.length || u.isVideo; });
    if (!list.length) { toast('没有可打包的素材', true); return; }
    var title = ($('#m-title').value || '').trim() || stem(list[0].path) || '未命名课程';
    var meta = {
      title: title,
      id: ($('#m-id').value || '').trim(),
      langFrom: ($('#m-lang').value || '').trim() || 'auto',
      backend: list[0].backend || 'srt',
    };
    status('打包中…');
    try {
      var res = await call('export_pack', {
        units: list.map(function (u) {
          return {
            audio: u.path,
            video: u.isVideo ? u.source : undefined,
            title: u.stem,
            sentences: u.sentences,
            duration: u.duration,
            content: u.content
          };
        }),
        meta: meta,
        zip: $('#opt-zip').checked,
      });
      var v = res.verify || {}, bad = (v.errors || []).length;
      setExportOut(
        '<b>' + (bad ? '已生成，但体检有 ' + bad + ' 个问题' : '课程包已生成') + '</b>' +
        '<span class="path">' + esc(res.path) + '</span>' +
        (res.zip ? '<span class="path">' + esc(res.zip) + '</span>' : '') +
        '<div>' + res.units + ' 课 · ' + res.sentences + ' 句</div>' +
        '<button class="btn sm" data-act="reveal" data-path="' + esc(res.path) + '">打开输出目录</button>');
      status('就绪');
      toast(bad ? '已生成，但体检有 ' + bad + ' 个问题' : '课程包已生成');
      if (bad) toast((v.errors || [])[0], true);
    } catch (e) {
      status('打包失败');
    }
  }

  /* ---------------------------------------------------------- AI 解析 */

  var AI = { cfg: null, busy: false, promptMode: 'fix' };

  function aiMode() {
    var r = document.querySelector('input[name="ai-mode"]:checked');
    return r ? r.value : 'fix';
  }

  function aiStashPrompt() {
    if (!AI.cfg) return;
    var v = $('#ai-prompt').value;
    if (AI.promptMode === 'reseg') AI.cfg.promptReseg = v;
    else AI.cfg.promptFix = v;
  }

  function aiSyncPrompt() {
    if (!AI.cfg) return;
    AI.promptMode = aiMode();
    $('#ai-prompt').value =
      (AI.promptMode === 'reseg' ? AI.cfg.promptReseg : AI.cfg.promptFix) || '';
  }

  function aiFillModels(models) {
    $('#ai-models').innerHTML = (models || []).map(function (m) {
      return '<option value="' + esc(m) + '"></option>';
    }).join('');
    $('#ai-hint').textContent = (models && models.length) ? models.length + ' 个模型可用' : '';
  }

  function aiFillForm(cfg) {
    $('#ai-url').value = cfg.baseUrl || '';
    $('#ai-model').value = cfg.model || '';
    $('#ai-key').value = cfg.apiKey || '';
    $('#ai-batch').value = cfg.batchSize || 30;
    var mode = cfg.mode === 'reseg' ? 'reseg' : 'fix';
    Array.prototype.forEach.call(document.querySelectorAll('input[name="ai-mode"]'), function (r) {
      r.checked = r.value === mode;
    });
    aiSyncPrompt();
    aiFillModels(cfg.models || []);
    var msg = $('#ai-msg');
    msg.className = 'ai-msg';
    msg.textContent = '';
  }

  async function aiLoadModels() {
    var msg = $('#ai-msg');
    msg.className = 'ai-msg';
    msg.textContent = '正在读取模型列表…';
    try {
      var r = await call('ai_models', $('#ai-url').value.trim(), $('#ai-key').value);
      aiFillModels(r.models);
      if (AI.cfg) AI.cfg.models = r.models;
      msg.className = 'ai-msg';
      if (r.configured && r.resolved && r.configured !== r.resolved) {
        msg.textContent = '服务上没有「' + r.configured + '」，会自动改用「' + r.resolved + '」';
      } else if (!r.models || !r.models.length) {
        msg.textContent = '模型列表为空，检查地址是否可访问';
      } else {
        msg.textContent = '';
      }
    } catch (e) {
      msg.className = 'ai-msg bad';
      msg.textContent = '读取模型列表失败：' +
        String((e && e.message) || e).replace(/^Error:\s*/, '');
    }
  }

  async function aiOpen() {
    $('#ai-mask').hidden = false;
    if (!AI.cfg) {
      var msg = $('#ai-msg');
      msg.className = 'ai-msg';
      msg.textContent = '正在读取配置…';
      try {
        AI.cfg = await call('ai_config');
      } catch (e) {
        msg.className = 'ai-msg bad';
        msg.textContent = '读取配置失败';
        return;
      }
    }
    aiFillForm(AI.cfg);
    aiLoadModels();
  }

  function aiClose() {
    if (AI.busy) return;
    $('#ai-mask').hidden = true;
  }

  function aiForm() {
    aiStashPrompt();
    var cfg = AI.cfg || {};
    return {
      baseUrl: $('#ai-url').value.trim(),
      model: $('#ai-model').value.trim(),
      apiKey: $('#ai-key').value,
      batchSize: parseInt($('#ai-batch').value, 10) || 30,
      mode: aiMode(),
      promptFix: cfg.promptFix || '',
      promptReseg: cfg.promptReseg || '',
    };
  }

  async function aiTest() {
    var msg = $('#ai-msg');
    msg.className = 'ai-msg';
    msg.textContent = '正在连接…';
    try {
      var r = await call('ai_test', aiForm());
      msg.className = 'ai-msg ok';
      msg.textContent = '连接成功 · 实际模型 ' + r.model + ' · 回复「' + r.reply + '」';
      aiFillModels(r.models);
      if (AI.cfg) AI.cfg.models = r.models;
    } catch (e) {
      msg.className = 'ai-msg bad';
      msg.textContent = String((e && e.message) || e).replace(/^Error:\s*/, '');
    }
  }

  async function aiResetPrompt() {
    try {
      AI.cfg = await call('ai_reset_prompts');
      aiSyncPrompt();
      var msg = $('#ai-msg');
      msg.className = 'ai-msg ok';
      msg.textContent = '提示词已恢复默认';
    } catch (e) { /* call 已经提示过 */ }
  }

  async function aiRun() {
    var u = curUnit();
    if (!u) { toast('先导入音视频', true); return; }
    if (!u.sentences.length) { toast('当前素材还没有句子，先生成或导入字幕', true); return; }
    var f = aiForm();
    if (!f.baseUrl || !f.model) { toast('填好服务地址和模型', true); return; }

    var msg = $('#ai-msg');
    msg.className = 'ai-msg';
    msg.textContent = '解析中…';
    AI.busy = true;
    $('#ai-run').disabled = true;
    $('#ai-cancel').hidden = false;
    status('AI 解析中…');
    try {
      var res = await call('ai_parse', {
        sentences: u.sentences, mode: f.mode,
        baseUrl: f.baseUrl, model: f.model, apiKey: f.apiKey,
        batchSize: f.batchSize,
        promptFix: f.promptFix, promptReseg: f.promptReseg,
        saveConfig: true,
      });
      u.sentences = res.sentences;
      u.backend = 'ai-' + res.mode;
      renderRows(); recalc(); scheduleDraw(); renderUnits();
      status('就绪');
      msg.className = 'ai-msg ok';
      msg.textContent = '完成：' + res.before + ' 句 → ' + res.after + ' 句，改动 ' +
        res.changed + ' 处' +
        (res.dropped ? '，删掉 ' + res.dropped + ' 句非语音标注' : '') +
        ' · 模型 ' + res.model;
      toast('AI 解析完成');
      if (AI.cfg) { AI.cfg.baseUrl = f.baseUrl; AI.cfg.model = f.model; }
    } catch (e) {
      status('AI 解析失败');
      msg.className = 'ai-msg bad';
      msg.textContent = String((e && e.message) || e).replace(/^Error:\s*/, '');
    } finally {
      AI.busy = false;
      $('#ai-run').disabled = false;
      $('#ai-cancel').hidden = true;
      setProgress(0, '');
    }
  }

  async function aiCancel() {
    try { await api.ai_cancel(); } catch (e) { /* 忽略 */ }
    $('#ai-msg').textContent = '正在取消…';
  }

  /* ---------------------------------------------------------- 内容编辑 */

  var CE_SECTIONS = {
    lead: { label: '讲解 / 导读', fields: [
      ['question', '引导问题', 'input'], ['warmup', '热身', 'input'],
      ['summary', '讲解正文', 'area'], ['goals', '学习目标（每行一条）', 'area'],
      ['tips', '学习提示（每行一条）', 'area']
    ]},
    words: { label: '重点词', fields: [
      ['word', '词', 'input'], ['phonetic', '音标', 'input'],
      ['meanings.0.pos', '词性', 'input'], ['meanings.0.meaning', '释义', 'area'],
      ['note', '备注', 'area'], ['seg', '句序', 'num'],
      ['start', '起点', 'num'], ['end', '终点', 'num']
    ]},
    phrases: { label: '短语', fields: [
      ['phrase', '短语', 'input'], ['usage', '用法 / 释义', 'area'],
      ['seg', '句序', 'num'], ['start', '起点', 'num'], ['end', '终点', 'num']
    ]},
    grammar: { label: '语法', fields: [
      ['title', '标题', 'input'], ['structure', '结构', 'input'],
      ['definition', '说明', 'area'], ['examples', '例句（每行一条）', 'area'],
      ['seg', '句序', 'num']
    ]},
    questions: { label: '理解题', fields: [
      ['kind', '类型', 'input'], ['q', '问题', 'area'],
      ['a', '答案', 'area'], ['seg', '句序', 'num']
    ]}
  };

  var CE_NEW = {
    words: { word: 'new word', meanings: [{ pos: '', meaning: '' }], note: '', seg: 0, start: 0, end: 0 },
    phrases: { phrase: 'new phrase', usage: '', seg: 0, start: 0, end: 0 },
    grammar: { title: '新语法点', structure: '', definition: '', examples: [], seg: 0 },
    questions: { kind: 'listen', q: '', a: '', seg: 0 }
  };

  function ceEnsure(u) {
    if (!u.content || typeof u.content !== 'object') {
      u.content = {
        schemaVersion: 2, unitId: u.stem || '', title: u.name || '',
        text: (u.sentences || []).map(function (s) {
          return { start: s.start, end: s.end, en: s.en, zh: s.zh };
        }),
        lead: {}, words: [], phrases: [], grammar: [], patterns: [], exercises: [],
        questions: [], translation: '', quiz: [], review: {}
      };
    }
    return u.content;
  }

  function ceGet(obj, path) {
    var parts = String(path).split('.');
    for (var i = 0; i < parts.length; i++) {
      if (obj == null) return '';
      obj = obj[parts[i]];
    }
    return obj == null ? '' : obj;
  }

  function ceSet(obj, path, val) {
    var parts = String(path).split('.');
    for (var i = 0; i < parts.length - 1; i++) {
      var k = parts[i];
      if (obj[k] == null || typeof obj[k] !== 'object') {
        obj[k] = /^\d+$/.test(parts[i + 1]) ? [] : {};
      }
      obj = obj[k];
    }
    obj[parts[parts.length - 1]] = val;
  }

  function ceFieldHtml(kind, idx, def) {
    var path = def[0], label = def[1], type = def[2] || 'input';
    var attr = 'data-kind="' + kind + '" data-i="' + idx + '" data-path="' + esc(path) + '"';
    var val = ceGet(CE_ITEM, path);
    if (Array.isArray(val)) val = val.join('\n');
    var id = 'ce-' + kind + '-' + idx + '-' + path.replace(/[^A-Za-z0-9]/g, '_');
    return '<label class="ce-f" for="' + id + '"><span>' + esc(label) + '</span>' +
      (type === 'area'
        ? '<textarea class="inp" id="' + id + '" ' + attr + '>' + esc(val) + '</textarea>'
        : '<input class="inp" id="' + id + '" type="' + (type === 'num' ? 'number' : 'text') +
          '" step="' + (type === 'num' ? '0.01' : '1') + '" value="' + esc(val) + '" ' + attr + '>') +
      '</label>';
  }

  var CE_ITEM = {};
  function ceItemHtml(kind, item, idx) {
    CE_ITEM = item;
    var defs = CE_SECTIONS[kind].fields;
    var del = kind === 'lead' ? '' :
      '<button class="btn sm ghost danger ce-del" data-act="ce-del" data-kind="' + kind +
      '" data-i="' + idx + '">删除</button>';
    return '<div class="ce-item">' + del + defs.map(function (d) {
      return ceFieldHtml(kind, idx, d);
    }).join('') + '</div>';
  }

  function ceSectionHtml(kind, items) {
    var cfg = CE_SECTIONS[kind];
    var isLead = kind === 'lead';
    var body = items.map(function (item, i) { return ceItemHtml(kind, item, isLead ? 0 : i); }).join('') ||
      '<div class="empty sm">还没有内容，点上方「+ ' + esc(cfg.label) + '」新增。</div>';
    return '<details class="ce-sec"' + (isLead || items.length <= 2 ? ' open' : '') + '>' +
      '<summary><b>' + esc(cfg.label) + '</b><span>' + items.length + '</span></summary>' +
      '<div class="ce-body">' + body + '</div></details>';
  }

  function renderContentEditor() {
    var box = $('#content-editor');
    if (!box) return;
    var u = curUnit();
    if (!u) {
      box.innerHTML = '<div class="empty sm">从资源中心打开单元后，可在这里直接编辑讲解、词、短语、语法和题目。</div>';
      if ($('#content-badge')) $('#content-badge').textContent = '0';
      return;
    }
    var c = ceEnsure(u);
    var keys = Object.keys(CE_SECTIONS);
    var out = '<div class="ce-bar">' + keys.map(function (k) {
      return '<button class="btn sm" data-act="ce-add" data-kind="' + k + '">+ ' +
        esc(CE_SECTIONS[k].label) + '</button>';
    }).join('') + '<button class="btn sm primary" data-act="ce-save">保存内容</button></div>';
    out += ceSectionHtml('lead', [c.lead || {}]);
    keys.filter(function (k) { return k !== 'lead'; }).forEach(function (k) {
      out += ceSectionHtml(k, Array.isArray(c[k]) ? c[k] : []);
    });
    box.innerHTML = out;
    var total = keys.filter(function (k) { return k !== 'lead'; })
      .reduce(function (n, k) { return n + (Array.isArray(c[k]) ? c[k].length : 0); }, 0);
    if ($('#content-badge')) $('#content-badge').textContent = total + (c.lead ? '+1' : '');
  }

  function ceApply(t) {
    var kind = t.dataset.kind, path = t.dataset.path, idx = parseInt(t.dataset.i, 10);
    if (!kind || !path || !CE_SECTIONS[kind]) return;
    var u = curUnit();
    if (!u) return;
    var c = ceEnsure(u);
    var target = kind === 'lead' ? (c.lead || (c.lead = {})) : (c[kind] || [])[idx];
    if (!target) return;
    var val = t.value;
    if (path === 'goals' || path === 'tips' || path === 'examples') {
      val = val.split('\n').map(function (x) { return x.trim(); }).filter(Boolean);
    } else if (/^(seg|start|end|tokenStart|tokenEnd)$/.test(path.split('.').pop())) {
      val = parseFloat(val) || 0;
    }
    ceSet(target, path, val);
  }

  function ceAdd(kind) {
    var u = curUnit();
    if (!u || !CE_SECTIONS[kind]) return;
    var c = ceEnsure(u);
    if (kind === 'lead') {
      c.lead = c.lead || {};
    } else {
      c[kind] = Array.isArray(c[kind]) ? c[kind] : [];
      c[kind].push(JSON.parse(JSON.stringify(CE_NEW[kind] || {})));
    }
    renderContentEditor();
  }

  function ceDel(kind, i) {
    var u = curUnit();
    if (!u || kind === 'lead') return;
    var c = ceEnsure(u);
    if (Array.isArray(c[kind])) c[kind].splice(i, 1);
    renderContentEditor();
  }

  async function saveContentOnly() {
    var p = new URLSearchParams(location.search);
    var sid = p.get('sid'), uid = p.get('uid'), u = curUnit();
    if (!sid || !uid || !u) { toast('不是从资源中心打开的单元', true); return; }
    var c = ceEnsure(u);
    status('保存内容…');
    try {
      var res = await fetch('/api/v1/series/' + encodeURIComponent(sid) +
        '/units/' + encodeURIComponent(uid) + '/content', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: c })
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      toast('讲解 / 词 / 语法等内容已写回资源中心');
      status('就绪');
    } catch (e) {
      toast('内容保存失败：' + (e.message || e), true);
      status('保存失败');
    }
  }

  /* ---------------------------------------------------------- 事件 */

  function bind() {
    document.addEventListener('click', function (e) {
      var el = e.target.closest('[data-act]');
      if (!el) return;
      var act = el.dataset.act;
      var i = el.dataset.i != null ? parseInt(el.dataset.i, 10) : -1;
      var map = {
        'add-audio': addAudio, 'import-sub': importSub, 'run-align': runAlign,
        'cancel-align': function () { api.cancel_align(); },
        'unit': function () { selectUnit(i); },
        'unit-del': function () { removeUnit(i); },
        'play': togglePlay,
        'back2': function () { seek((audio.currentTime || 0) - 2); },
        'fwd2': function () { seek((audio.currentTime || 0) + 2); },
        'tap': tap, 'merge': mergeSel, 'split': splitSel, 'del-row': delRow,
        'row-play': function () { playRow(i); },
        'goto': function () { setSel(i); focusRow(i, 't-en'); },
        'export-lrc': function () { exportText('lrc'); },
        'export-srt': function () { exportText('srt'); },
        'export-vtt': function () { exportText('vtt'); },
        'export-pack': exportPack,
        'hub-save': saveToHub,
        'ce-save': saveContentOnly,
        'ce-add': function () { ceAdd(el.dataset.kind); },
        'ce-del': function () { ceDel(el.dataset.kind, i); },
        'ai-enrich': aiEnrich,
        'enrich-cancel': function () {
          api.ai_cancel().catch(function () {});
          status('正在取消丰富…');
        },
        'reveal': function () { api.reveal(el.dataset.path); },
        'reveal-out': function () { if (S.output) api.reveal(S.output); },
        'ai-open': aiOpen, 'ai-close': aiClose, 'ai-test': aiTest,
        'ai-run': aiRun, 'ai-cancel': aiCancel, 'ai-reset-prompt': aiResetPrompt,
      };
      var fn = map[act];
      if (fn) fn();
    });

    $('#rows').addEventListener('input', function (e) {
      var t = e.target, i = parseInt(t.dataset.i, 10);
      var u = curUnit();
      if (!u || !(i >= 0) || !u.sentences[i]) return;
      var s = u.sentences[i];
      if (t.classList.contains('t-start')) {
        s.start = Math.max(0, parseFloat(t.value) || 0);
        if (s.start >= s.end - 0.05) s.end = Math.round((s.start + 0.2) * 100) / 100;
        var row = t.closest('.row');
        if (row) row.querySelector('.dur').textContent = (s.end - s.start).toFixed(2);
        scheduleDraw();
      } else if (t.classList.contains('t-en')) s.en = t.value;
      else if (t.classList.contains('t-zh')) s.zh = t.value;
      scheduleCheck();
    });

    var editor = $('#content-editor');
    if (editor) {
      editor.addEventListener('input', function (e) { ceApply(e.target); });
      editor.addEventListener('change', function (e) { ceApply(e.target); });
    }

    $('#rows').addEventListener('focusin', function (e) {
      var row = e.target.closest('.row');
      if (row) setSel(parseInt(row.dataset.i, 10), true);  // 点进来就已经可见，别再滚动
    });

    $('#wave-wrap').addEventListener('mousedown', onWaveDown);
    window.addEventListener('mousemove', onWaveMove);
    window.addEventListener('mouseup', onWaveUp);

    audio.addEventListener('timeupdate', function () {
      $('#time-now').textContent = fmtClock(audio.currentTime);
      if (!pendingRowSeek) {
        if (stopAt > 0 && audio.currentTime >= stopAt - 0.03) { stopAt = -1; audio.pause(); }
        syncCurRow();
      }
      scheduleDraw();
    });
    audio.addEventListener('seeked', function () {
      var pending = pendingRowSeek;
      if (pending && Math.abs(audio.currentTime - pending.target) <= 0.05) finishRowSeek(pending);
    });
    audio.addEventListener('play', function () { $('#btn-play').innerHTML = '&#10074;&#10074;'; });
    audio.addEventListener('pause', function () { $('#btn-play').innerHTML = '&#9654;'; });
    audio.addEventListener('error', function () { toast('无法播放：' + baseName(audio.src), true); });

    $('#backend').addEventListener('change', syncBackend);
    $('#rate').addEventListener('change', function () { audio.playbackRate = parseFloat(this.value) || 1; });
    $('#m-title').addEventListener('input', function () { S.title = this.value; });

    Array.prototype.forEach.call(document.querySelectorAll('input[name="ai-mode"]'), function (r) {
      r.addEventListener('change', function () { aiStashPrompt(); aiSyncPrompt(); });
    });
    $('#ai-mask').addEventListener('mousedown', function (e) {
      if (e.target === $('#ai-mask')) aiClose();
    });

    var box = $('#rows');
    box.addEventListener('scroll', function () {
      S.follow = false;
      clearTimeout(box._t);
      box._t = setTimeout(function () { S.follow = true; }, 1800);
    });

    window.addEventListener('keydown', onKey);
    window.addEventListener('resize', scheduleDraw);
  }

  function moveFocus(el, dir) {
    var row = el.closest('.row');
    if (!row) return;
    var cls = Array.prototype.slice.call(el.classList).filter(function (c) { return c.indexOf('t-') === 0; })[0];
    if (!cls) return;
    var next = $('#rows').querySelector('.row[data-i="' + (parseInt(row.dataset.i, 10) + dir) + '"] .' + cls);
    if (next) { next.focus(); next.select(); }
  }

  function onKey(e) {
    var tag = (e.target.tagName || '').toLowerCase();
    var editing = tag === 'input' || tag === 'textarea' || tag === 'select';
    var key = e.key;

    // 面板开着时只认 Esc，别让空格 / Delete 穿透到时间轴
    if (!$('#ai-mask').hidden) {
      if (key === 'Escape' && !AI.busy) { e.preventDefault(); aiClose(); }
      return;
    }

    if ((e.ctrlKey || e.metaKey) && key === 'Enter') { e.preventDefault(); tap(); return; }
    if (e.ctrlKey || e.metaKey) {
      var k = key.toLowerCase();
      if (k === 'z') { if (!editing) { e.preventDefault(); undoDelete(); } return; }
      if (k === 'm') { e.preventDefault(); mergeSel(); }
      else if (k === 'k') { e.preventDefault(); splitSel(); }
      else if (k === 'e') { e.preventDefault(); exportPack(); }
      return;
    }

    if (editing) {
      if (key === 'Enter') { e.preventDefault(); moveFocus(e.target, e.shiftKey ? -1 : 1); }
      else if (key === 'Escape') e.target.blur();
      return;
    }

    var u = curUnit();
    if (key === ' ') { e.preventDefault(); togglePlay(); }
    else if (key === 'Enter') { e.preventDefault(); tap(); }
    // 只认 Delete。Backspace 太容易在点完句子后误触，一句就没了
    else if (key === 'Delete') { e.preventDefault(); delRow(); }
    else if (key === 'ArrowDown' && u) { e.preventDefault(); setSel(Math.min(S.sel + 1, u.sentences.length - 1)); }
    else if (key === 'ArrowUp' && u) { e.preventDefault(); setSel(Math.max(0, S.sel - 1)); }
    else if (key === 'ArrowLeft') { e.preventDefault(); seek((audio.currentTime || 0) - 1); }
    else if (key === 'ArrowRight') { e.preventDefault(); seek((audio.currentTime || 0) + 1); }
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
