/* ingest.js — 「添加课程」：粘贴链接或上传文件，Hub 在后台下载、转码、
   生成字幕并入库。任务列表复用 Hub 的 /api/v1/jobs?op=ingest，局域网内
   所有设备都能看到提交者与进度；完成后可一键加入本机课程库并打开。 */
(function (global) {
  'use strict';

  var S = {
    jobs: [], caps: null, capsError: '', jobsError: '',
    loading: false, timer: null, picked: null, subtitlePicked: null,
    importing: {}, seen: null, basePromise: null,
    /* 正在进行的提交：上传（XHR）或创建任务（fetch）。离开页面前用它判断要不要提示。 */
    flow: null, leaveGuard: false
  };
  var SEEN_KEY = 'lingua.ingest.imported';
  /* 弱网保护：Hub 在局域网，十几秒还没回应基本就是断了，不能永远停在「正在提交…」。 */
  var REQUEST_TIMEOUT = 15000;
  var SUBMIT_TIMEOUT = 20000;
  var UPLOAD_STALL = 25000;

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }
  function esc(v) { return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  }); }
  function toast(msg, ms) {
    if (global.LApp && LApp.toast) return LApp.toast(msg, ms);
    return undefined;
  }

  /* ---------------- Hub 地址：页面由 Hub 托管时优先同源 ---------------- */
  function hubBase() {
    if (S.basePromise) return S.basePromise;
    var fallback = (global.LSync && LSync.base && LSync.base()) || '';
    var origin = /^https?:$/.test(location.protocol) ? location.origin : '';
    if (!origin) {
      S.basePromise = Promise.resolve(fallback);
      return S.basePromise;
    }
    S.basePromise = fetch(origin + '/api/v1/health', { cache: 'no-store' })
      .then(function (r) { return r.ok ? origin : (fallback || origin); })
      .catch(function () { return fallback || origin; });
    return S.basePromise;
  }

  function requestJSON(path, opts) {
    var o = opts || {};
    var timeout = o.timeout == null ? REQUEST_TIMEOUT : Number(o.timeout);
    return hubBase().then(function (base) {
      if (!base) throw new Error('还没有配置 Hub 地址');
      var headers = { Accept: 'application/json' };
      if (o.body) headers['Content-Type'] = 'application/json';
      var token = hubToken();
      if (token) headers['X-Lingua-Token'] = token;
      var ctrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
      var timedOut = false;
      var timer = 0;
      var relayAbort = function () { if (ctrl) ctrl.abort(); };
      if (ctrl && o.signal) {
        if (o.signal.aborted) relayAbort();
        else o.signal.addEventListener('abort', relayAbort);
      }
      if (ctrl && timeout > 0) {
        timer = setTimeout(function () { timedOut = true; ctrl.abort(); }, timeout);
      }
      var cleanup = function () {
        if (timer) { clearTimeout(timer); timer = 0; }
        if (ctrl && o.signal) o.signal.removeEventListener('abort', relayAbort);
      };
      return fetch(base + path, {
        method: o.method || 'GET',
        cache: 'no-store',
        headers: headers,
        signal: ctrl ? ctrl.signal : undefined,
        body: o.body ? JSON.stringify(o.body) : undefined
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          if (!r.ok) {
            var msg = (data.error && data.error.message) || data.message || ('HTTP ' + r.status);
            throw new Error(msg);
          }
          return data;
        });
      }).catch(function (e) {
        if (e && e.name === 'AbortError') {
          throw new Error(timedOut
            ? ('Hub ' + Math.round(timeout / 1000) + ' 秒没有响应，任务可能还没创建；请检查网络后重试')
            : '已取消');
        }
        throw e;
      }).then(function (data) { cleanup(); return data; },
        function (err) { cleanup(); throw err; });
    });
  }

  /* ---------------- 提交流程：可取消 + 离开提示 ---------------- */
  function flowActive() { return !!S.flow; }

  function syncFlowUi() {
    var flow = S.flow;
    var uc = $('#ingest-url-cancel'), fc = $('#ingest-file-cancel');
    if (uc) uc.hidden = !(flow && flow.kind === 'url');
    if (fc) fc.hidden = !(flow && flow.kind === 'file');
  }

  function startFlow(kind) {
    var ctrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    var flow = {
      kind: kind, ctrl: ctrl, stopped: false, reason: '', xhr: null,
      abort: function (reason) {
        if (flow.stopped) return;
        flow.stopped = true;
        flow.reason = reason || 'user';
        if (flow.xhr) { try { flow.xhr.abort(); } catch (e) {} }
        if (ctrl) ctrl.abort();
        if (S.flow === flow) S.flow = null;
        syncFlowUi();
      }
    };
    S.flow = flow;
    syncFlowUi();
    return flow;
  }

  function endFlow(flow) {
    if (S.flow === flow) S.flow = null;
    syncFlowUi();
  }

  function cancelActiveFlow() {
    var flow = S.flow;
    if (!flow) return false;
    flow.abort('user');
    // 只在当前这一栏提示，别把另一栏也写上过期的错误
    setError(flow.kind === 'file' ? '#ingest-file-error' : '#ingest-url-error',
      flow.kind === 'file' ? '已取消上传，Hub 上没有创建任务' : '已取消提交，Hub 上没有创建任务');
    toast('已取消，这次添加没有创建任务', 3600);
    return true;
  }

  function onBeforeUnload(e) {
    if (!flowActive()) return undefined;
    var text = '上传 / 提交还没完成，离开会丢失这次添加。确定离开吗？';
    e.preventDefault();
    e.returnValue = text;
    return text;
  }

  function installLeaveGuard() {
    if (S.leaveGuard) return;
    if (!global.addEventListener) return;
    S.leaveGuard = true;
    global.addEventListener('beforeunload', onBeforeUnload);
  }

  /* 弹层关闭按钮与遮罩点击由 app.js 处理；这里用捕获阶段先拦一道，
     正在上传时先确认，避免「关掉弹层 = 静默丢掉任务」。 */
  function guardModalClose() {
    var modal = $('#modal');
    if (!modal || modal.dataset.ingestGuard === '1') return;
    modal.dataset.ingestGuard = '1';
    modal.addEventListener('click', function (e) {
      if (!flowActive()) return;
      var target = e.target;
      if (!target) return;
      var closing = target.id === 'modal-close' || target.id === 'modal';
      if (!closing) return;
      e.preventDefault();
      e.stopPropagation();
      var ok = global.confirm
        ? global.confirm('上传 / 提交还没完成，关闭会丢失这次添加。要取消并关闭吗？')
        : true;
      if (!ok) return;
      cancelActiveFlow();
      if (global.LApp && LApp.closeModal) LApp.closeModal();
    }, true);
  }

  /* Hub 设置了访问令牌时，网页用 ?token=… 进入；存下来供后续请求与上传使用。 */
  var TOKEN_KEY = 'lingua.hubToken';
  function hubToken() {
    try {
      var fromUrl = new URLSearchParams((location && location.search) || '').get('token') || '';
      if (fromUrl) {
        localStorage.setItem(TOKEN_KEY, fromUrl);
        return fromUrl;
      }
      return localStorage.getItem(TOKEN_KEY) || '';
    } catch (e) { return ''; }
  }

  /* ---------------- 能力探测 ---------------- */
  function loadCapabilities(force) {
    return requestJSON('/api/v1/ingest/capabilities' + (force ? '?force=1' : ''))
      .then(function (caps) { S.caps = caps; S.capsError = ''; renderCaps(); return caps; })
      .catch(function (e) {
        S.capsError = e.message || String(e);
        renderCaps();
        return null;
      });
  }

  function capItem(label, ok, text) {
    return '<span class="ingest-cap ' + (ok ? 'ok' : 'bad') + '" title="' + esc(text || '') + '">'
      + esc(label) + '</span>';
  }

  function renderCaps() {
    var box = $('#ingest-caps');
    if (!box) return;
    if (S.capsError) {
      box.innerHTML = '<span class="ingest-cap bad">连不上 Hub</span>'
        + '<span class="muted sm">' + esc(S.capsError) + '</span>';
      return;
    }
    var c = S.caps;
    if (!c) { box.innerHTML = '<span class="muted sm">正在检查 Hub 能力…</span>'; return; }
    var asr = c.asr || {};
    var dl = c.downloader || {};
    var ff = c.ffmpeg || {};
    box.innerHTML = [
      capItem('音视频处理', !!ff.ready, ff.hint),
      capItem(dl.ready ? ('网页解析：' + (dl.name || '可用')) : '网页解析：未安装', !!dl.ready, dl.hint),
      capItem(asr.ready ? ('字幕转写：' + (asr.model || asr.backend)) : '字幕转写：未安装', !!asr.ready, asr.hint)
    ].join('') + '<span class="muted sm">Hub 后台处理，上传完成后可关掉页面</span>'
      + (!ff.ready ? '<p class="ingest-note bad">' + esc(ff.hint) + '</p>' : '')
      + (!dl.ready ? '<p class="ingest-note warn">网页视频需要 yt-dlp（直链与上传不受影响）。'
        + '安装：pip install yt-dlp 后重启 Hub。</p>' : '')
      + (!asr.ready ? '<p class="ingest-note warn">未安装本地转写：课程仍可入库，但'
        + '没有逐句字幕。可上传 .srt/.vtt/.lrc，或 pip install faster-whisper 后重试。</p>' : '');
  }

  /* ---------------- 设备 ---------------- */
  function device() {
    var id = '';
    try { id = (global.LSync && LSync.progressDevice) ? LSync.progressDevice() : ''; } catch (e) {}
    var ua = navigator.userAgent || '';
    var plat = '浏览器';
    if (/Android/i.test(ua)) plat = 'Android';
    else if (/iPhone/i.test(ua)) plat = 'iPhone';
    else if (/iPad/i.test(ua)) plat = 'iPad';
    else if (/Windows/i.test(ua)) plat = 'Windows';
    else if (/Macintosh|Mac OS/i.test(ua)) plat = 'Mac';
    else if (/Linux/i.test(ua)) plat = 'Linux';
    return { id: id || 'anonymous', name: '网页 · ' + plat };
  }

  /* ---------------- 任务列表 ---------------- */
  function active(job) { return job && (job.status === 'queued' || job.status === 'running'); }
  function hasActive() { return S.jobs.some(active); }

  function statusText(job) {
    var st = job.displayStatus || job.status || '';
    if (st === 'queued') return '排队中';
    if (st === 'running') return '处理中 ' + Math.round(Number(job.percent) || 0) + '%';
    if (st === 'cancelling') return '取消中';
    if (st === 'done') return (job.warningCount || job.failedUnits) ? '完成 · 有提示' : '已完成';
    if (st === 'failed') return '失败';
    if (st === 'interrupted') return '已中断';
    if (st === 'cancelled') return '已取消';
    return st || '未知';
  }

  function displayTitle(job) {
    var result = job.result || {};
    return String(result.title || job.seriesTitle || job.name || '新课程')
      .replace(/^添加课程：/, '');
  }

  function jobWarnings(job) {
    var out = [];
    var result = job.result || {};
    (result.warnings || []).forEach(function (w) { out.push(String(w)); });
    (job.unitStates || []).forEach(function (row) {
      (row.warnings || []).forEach(function (w) {
        var text = typeof w === 'string' ? w : (w.message || w.label || '');
        if (text) out.push(String(text));
      });
    });
    return out.filter(function (v, i, arr) { return v && arr.indexOf(v) === i; });
  }

  function errorText(job) {
    var text = String(job.error || '').replace(/^(IngestError|RuntimeError|ValueError|FileNotFoundError):\s*/, '');
    return text;
  }

  function metaLine(job) {
    var dev = (job.meta && job.meta.device) || {};
    var mine = device().id;
    var who = dev.name || '局域网设备';
    if (dev.id && dev.id === mine) who += '（本机）';
    var when = job.createdAt ? new Date(job.createdAt * 1000).toLocaleString() : '';
    return '提交者：' + who + (when ? ' · ' + when : '');
  }

  function actionsHTML(job) {
    var out = '';
    if (active(job) && job.status !== 'cancelling') {
      out += '<button class="btn xs ghost" data-ingest-act="cancel" data-job="' + esc(job.id) + '">停止任务</button>';
    }
    if (job.status === 'failed' || job.status === 'interrupted' || job.status === 'cancelled') {
      out += '<button class="btn xs" data-ingest-act="retry" data-job="' + esc(job.id) + '">重试</button>';
    }
    if (job.status === 'done' && job.result && job.result.seriesId) {
      out += '<button class="btn xs primary" data-ingest-act="open" data-job="' + esc(job.id) + '">打开课程</button>';
    }
    return out;
  }

  function jobDetail(job) {
    if (job.status === 'queued') return '等待前面的添加任务完成';
    if (job.status === 'done') return job.summary || '已加入课程库';
    // 取消 / 中断后不能继续显示最后一步的「正在读取时长与音轨…」：任务已经停了
    if (job.status === 'cancelled') return job.summary || '已取消，这次添加没有完成';
    if (job.status === 'cancelling') return '正在停止，已完成的步骤会保留';
    if (job.status === 'interrupted') return job.summary || '服务重启导致中断，可点重试重新处理';
    return job.detail || job.summary || '';
  }

  function jobCard(job) {
    var pct = Math.max(0, Math.min(100, Number(job.percent) || 0));
    if (job.status === 'done') pct = 100;
    var warnings = jobWarnings(job);
    var err = job.status === 'failed' ? errorText(job) : '';
    var detail = jobDetail(job);
    var kind = (job.meta && job.meta.source === 'upload') ? '传' : '链';
    return '<div class="ingest-card status-' + esc(job.status) + '">'
      + '<div class="ingest-kind" title="' + (kind === '传' ? '上传文件' : '链接导入') + '">' + kind + '</div>'
      + '<div class="ingest-main">'
      + '<div class="ingest-line"><b>' + esc(displayTitle(job)) + '</b>'
      + '<span class="ingest-state">' + esc(statusText(job)) + '</span></div>'
      + '<div class="ingest-meta">' + esc(metaLine(job)) + '</div>'
      + '<div class="ingest-bar"><i style="width:' + pct + '%"></i></div>'
      + '<div class="ingest-detail' + (err ? ' bad' : '') + '">' + esc(err || detail) + '</div>'
      + (warnings.length
        ? '<details class="ingest-warns"><summary>' + warnings.length + ' 条提示</summary><ul>'
          + warnings.slice(0, 8).map(function (w) { return '<li>' + esc(w) + '</li>'; }).join('')
          + '</ul></details>'
        : '')
      + '</div>'
      + '<div class="ingest-acts">' + actionsHTML(job) + '</div>'
      + '</div>';
  }

  function stripHTML() {
    if (S.jobsError) {
      return '<div class="ingest-head"><b>添加课程任务</b><span class="spacer"></span>'
        + '<span class="warn sm">' + esc(S.jobsError) + '</span>'
        + '<button class="btn xs ghost" id="ingest-refresh">重试</button></div>';
    }
    if (!S.jobs.length) return '';
    var shown = S.jobs.slice(0, 4);
    return '<div class="ingest-head"><b>添加课程任务</b>'
      + '<span class="muted sm">局域网内可见 · ' + S.jobs.length + ' 条</span>'
      + '<span class="spacer"></span>'
      + (hasActive() ? '<span class="ingest-live">处理中</span>' : '')
      + '<button class="btn xs ghost" id="ingest-refresh">刷新</button>'
      + '<button class="btn xs ghost" id="ingest-all">全部任务</button></div>'
      + '<div class="ingest-list">' + shown.map(jobCard).join('') + '</div>';
  }

  function renderStrip() {
    var box = $('#ingest-strip');
    if (!box) return;
    var html = stripHTML();
    box.innerHTML = html;
    box.hidden = !html;
  }

  function renderModalJobs() {
    var box = $('#ingest-modal-jobs');
    if (!box) return;
    if (S.jobsError) {
      box.innerHTML = '<p class="ingest-note bad">读取任务失败：' + esc(S.jobsError) + '</p>';
      return;
    }
    if (!S.jobs.length) {
      box.innerHTML = '<p class="muted sm">还没有添加任务。提交后这里会显示进度，局域网内其它设备也能看到。</p>';
      return;
    }
    box.innerHTML = '<div class="ingest-list">' + S.jobs.slice(0, 10).map(jobCard).join('') + '</div>';
  }

  function renderAll() { renderStrip(); renderModalJobs(); }

  function refreshJobs() {
    if (S.loading) return Promise.resolve(S.jobs);
    S.loading = true;
    return requestJSON('/api/v1/jobs?op=ingest&limit=20')
      .then(function (data) {
        S.jobs = data.jobs || [];
        S.jobsError = '';
        renderAll();
        autoImportMine();
        return S.jobs;
      })
      .catch(function (e) {
        S.jobsError = e.message || String(e);
        renderAll();
        return S.jobs;
      })
      .finally(function () {
        S.loading = false;
        schedule();
      });
  }

  function schedule() {
    clearTimeout(S.timer);
    S.timer = setTimeout(function () {
      refreshJobs();
    }, hasActive() ? 2000 : 10000);
  }

  /* ---------------- 本机自动收课：提交设备任务完成后自动加入课程库 ---------------- */
  function loadSeen() {
    if (S.seen) return S.seen;
    try { S.seen = JSON.parse(localStorage.getItem(SEEN_KEY) || '{}') || {}; }
    catch (e) { S.seen = {}; }
    return S.seen;
  }
  function saveSeen() {
    var keys = Object.keys(loadSeen());
    if (keys.length > 60) {
      var trimmed = {};
      keys.slice(-40).forEach(function (k) { trimmed[k] = 1; });
      S.seen = trimmed;
    }
    try { localStorage.setItem(SEEN_KEY, JSON.stringify(S.seen)); } catch (e) {}
  }

  function importSeries(sid) {
    if (!global.LSync || !LSync.importSeries) return Promise.reject(new Error('同步模块未就绪'));
    return hubBase().then(function (base) {
      return LSync.importSeries(sid, { base: base });
    }).then(function (course) {
      if (global.LApp && LApp.refreshLibrary) return LApp.refreshLibrary().then(function () { return course; });
      return course;
    });
  }

  function autoImportMine() {
    var mine = device().id;
    var seen = loadSeen();
    S.jobs.forEach(function (job) {
      var result = job.result || {};
      var sid = result.seriesId || '';
      var dev = (job.meta && job.meta.device) || {};
      if (job.status !== 'done' || !sid || seen[job.id] || S.importing[job.id]) return;
      if (!dev.id || dev.id !== mine) return;
      S.importing[job.id] = true;
      importSeries(sid).then(function () {
        seen[job.id] = 1; saveSeen();
        toast('课程已加入我的课程：' + displayTitle(job), 4000);
      }).catch(function () {
        /* 失败不记 seen，下次轮询还会再试；也可手动点「打开课程」 */
      }).finally(function () { S.importing[job.id] = false; });
    });
  }

  function openJob(jobId) {
    var job = S.jobs.filter(function (x) { return x.id === jobId; })[0];
    if (!job) return;
    var sid = (job.result && job.result.seriesId) || '';
    if (!sid) { toast('这个任务还没有生成课程'); return; }
    toast('正在加入我的课程…');
    importSeries(sid).then(function () {
      if (global.LApp && LApp.openCourse) LApp.openCourse(sid);
      else location.hash = '#/units/' + encodeURIComponent(sid);
      toast('已打开：' + displayTitle(job));
    }).catch(function (e) { toast('打开失败：' + e.message, 4200); });
  }

  function cancelJob(jobId) {
    requestJSON('/api/v1/jobs/' + encodeURIComponent(jobId) + '/cancel', { method: 'POST', body: {} })
      .then(function () { toast('已请求取消'); return refreshJobs(); })
      .catch(function (e) { toast('取消失败：' + e.message, 4200); });
  }

  function retryJob(jobId) {
    requestJSON('/api/v1/ingest/jobs/' + encodeURIComponent(jobId) + '/retry',
      { method: 'POST', body: { device: device() } })
      .then(function () { toast('已重新提交'); return refreshJobs(); })
      .catch(function (e) { toast('重试失败：' + e.message, 4600); });
  }

  function onListClick(e) {
    var btn = e.target.closest('[data-ingest-act]');
    if (btn) {
      e.preventDefault();
      var id = btn.dataset.job, act = btn.dataset.ingestAct;
      if (act === 'cancel') cancelJob(id);
      else if (act === 'retry') retryJob(id);
      else if (act === 'open') openJob(id);
      return;
    }
    if (e.target.id === 'ingest-refresh') refreshJobs();
    if (e.target.id === 'ingest-all') openPanel('tasks');
  }

  /* ---------------- 弹层 ---------------- */
  function panelHTML() {
    return '<div class="ingest-panel">'
      + '<p class="muted sm">粘贴视频链接，或上传本地视频/音频。Hub 会在后台完成下载、音轨处理、'
      + '字幕生成与课程入库；上传完成后可以关掉这个页面。</p>'
      + '<div id="ingest-caps" class="ingest-caps"></div>'
      + '<div class="tabs ingest-tabs">'
      + '<button class="tab on" data-ingest-tab="url">粘贴链接</button>'
      + '<button class="tab" data-ingest-tab="file">上传文件</button>'
      + '</div>'
      + '<div class="ingest-pane" data-ingest-pane="url">'
      + '<label class="ingest-label" for="ingest-url">视频链接</label>'
      + '<input id="ingest-url" class="input" placeholder="https://… 可以是 .mp4/.mp3 直链，或安装 yt-dlp 后解析网页视频">'
      + '<div class="ingest-row"><input id="ingest-title" class="input" placeholder="课程标题（可选，默认取文件名）" maxlength="80">'
      + '<input id="ingest-sub-url" class="input" placeholder="字幕地址（可选，.srt/.vtt/.lrc）"></div>'
      + '<label class="ingest-check"><input type="checkbox" id="ingest-transcribe" checked> 自动生成逐句字幕</label>'
      + '<p class="ingest-note muted">不填字幕时会用 Hub 的本地转写；没有安装转写也能入库，只是没有逐句字幕。</p>'
      + '<div class="ingest-actions"><button class="btn primary" id="ingest-url-submit">开始处理</button>'
      + '<button class="btn sm ghost" id="ingest-url-cancel" hidden>取消</button>'
      + '<span class="ingest-error" id="ingest-url-error"></span></div>'
      + '</div>'
      + '<div class="ingest-pane" data-ingest-pane="file" hidden>'
      + '<div class="ingest-drop" id="ingest-drop" tabindex="0" role="button">'
      + '<b>点击选择视频 / 音频</b><span>mp4 · mkv · mov · webm · mp3 · m4a · wav（大文件建议用 WiFi）</span></div>'
      + '<input type="file" id="ingest-file" hidden accept="video/*,audio/*,.mkv,.flv,.ts,.wma,.m4v">'
      + '<div id="ingest-file-meta" class="ingest-file-meta muted sm"></div>'
      + '<div class="ingest-row"><input id="ingest-file-title" class="input" placeholder="课程标题（可选）" maxlength="80">'
      + '<label class="btn sm ghost ingest-pick-sub">选择字幕文件（可选）'
      + '<input type="file" id="ingest-sub-file" hidden accept=".srt,.vtt,.lrc,.txt"></label></div>'
      + '<div id="ingest-sub-meta" class="muted sm"></div>'
      + '<label class="ingest-check"><input type="checkbox" id="ingest-file-transcribe" checked> 自动生成逐句字幕</label>'
      + '<div class="ingest-uploadbar" id="ingest-uploadbar" hidden><i id="ingest-uploadfill"></i></div>'
      + '<div class="ingest-actions"><button class="btn primary" id="ingest-file-submit">上传并开始处理</button>'
      + '<button class="btn sm ghost" id="ingest-file-cancel" hidden>取消</button>'
      + '<span class="ingest-error" id="ingest-file-error"></span></div>'
      + '</div>'
      + '<h4 class="ingest-h4">最近任务</h4>'
      + '<div id="ingest-modal-jobs" class="ingest-modal-jobs"></div>'
      + '</div>';
  }

  function setTab(name) {
    $$('.ingest-tabs .tab').forEach(function (tab) {
      tab.classList.toggle('on', tab.dataset.ingestTab === name);
    });
    $$('[data-ingest-pane]').forEach(function (pane) {
      pane.hidden = pane.dataset.ingestPane !== name;
    });
    var card = $('#modal .modal-card');
    if (card) card.scrollTop = 0;
  }

  function openPanel(focus) {
    if (!global.LApp || !LApp.openModal) {
      toast('页面还在加载，请稍后再试');
      return;
    }
    LApp.openModal('添加课程', panelHTML());
    var body = $('#modal-body');
    if (body) body.onclick = onListClick;
    $$('.ingest-tabs .tab').forEach(function (tab) {
      tab.onclick = function () { setTab(tab.dataset.ingestTab); };
    });
    loadCapabilities(true);
    renderCaps();
    renderModalJobs();
    refreshJobs();
    bindPanel();
    if (focus === 'tasks') {
      var target = $('#ingest-modal-jobs');
      if (target) target.scrollIntoView({ block: 'nearest' });
    }
  }

  function setError(sel, msg) {
    var box = $(sel);
    if (box) box.textContent = msg || '';
  }

  function bindPanel() {
    var drop = $('#ingest-drop'), fileInput = $('#ingest-file');
    if (drop && fileInput) {
      drop.onclick = function () { fileInput.click(); };
      drop.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); } };
      drop.ondragover = function (e) { e.preventDefault(); drop.classList.add('over'); };
      drop.ondragleave = function () { drop.classList.remove('over'); };
      drop.ondrop = function (e) {
        e.preventDefault(); drop.classList.remove('over');
        if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
          pickFile(e.dataTransfer.files[0]);
        }
      };
      fileInput.onchange = function () {
        if (fileInput.files && fileInput.files[0]) pickFile(fileInput.files[0]);
      };
    }
    var subFile = $('#ingest-sub-file');
    if (subFile) {
      subFile.onchange = function () {
        S.subtitlePicked = (subFile.files && subFile.files[0]) || null;
        var meta = $('#ingest-sub-meta');
        if (meta) meta.textContent = S.subtitlePicked ? ('字幕：' + S.subtitlePicked.name) : '';
      };
    }
    var urlBtn = $('#ingest-url-submit');
    if (urlBtn) urlBtn.onclick = submitUrlForm;
    var fileBtn = $('#ingest-file-submit');
    if (fileBtn) fileBtn.onclick = submitFileForm;
    var cancelBtn = $('#ingest-url-cancel');
    if (cancelBtn) cancelBtn.onclick = cancelActiveFlow;
    var fileCancelBtn = $('#ingest-file-cancel');
    if (fileCancelBtn) fileCancelBtn.onclick = cancelActiveFlow;
    var urlInput = $('#ingest-url');
    if (urlInput) urlInput.onkeydown = function (e) { if (e.key === 'Enter') submitUrlForm(); };
    syncFlowUi();
  }

  function pickFile(file) {
    S.picked = file || null;
    var meta = $('#ingest-file-meta');
    if (meta) {
      meta.textContent = S.picked
        ? (S.picked.name + ' · ' + fmtBytes(S.picked.size))
        : '';
    }
  }

  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(1) + ' GB';
    if (n >= 1024 ** 2) return (n / 1024 ** 2).toFixed(1) + ' MB';
    if (n >= 1024) return Math.round(n / 1024) + ' KB';
    return n + ' B';
  }

  function submitUrlForm() {
    var url = ($('#ingest-url') && $('#ingest-url').value || '').trim();
    if (!url) { setError('#ingest-url-error', '请先粘贴视频链接'); return; }
    if (!/^https?:\/\//i.test(url)) { setError('#ingest-url-error', '链接需要以 http:// 或 https:// 开头'); return; }
    if (flowActive()) { setError('#ingest-url-error', '上一次提交还在进行，请先等待或点「取消」'); return; }
    setError('#ingest-url-error', '');
    var btn = $('#ingest-url-submit');
    if (btn) { btn.disabled = true; btn.textContent = '正在提交…'; }
    var flow = startFlow('url');
    requestJSON('/api/v1/ingest', {
      method: 'POST',
      timeout: SUBMIT_TIMEOUT,
      signal: flow.ctrl ? flow.ctrl.signal : undefined,
      body: {
        url: url,
        title: ($('#ingest-title') && $('#ingest-title').value || '').trim(),
        subtitleUrl: ($('#ingest-sub-url') && $('#ingest-sub-url').value || '').trim(),
        transcribe: !!($('#ingest-transcribe') && $('#ingest-transcribe').checked),
        device: device()
      }
    }).then(function (res) {
      toast('已提交，Hub 正在后台处理', 3600);
      if (res.warnings && res.warnings.length) toast(String(res.warnings[0]), 6000);
      if (global.LApp && LApp.closeModal) LApp.closeModal();
      return refreshJobs();
    }).catch(function (e) {
      // 用户主动取消时不再报「失败」，也不用红色错误
      if (flow.stopped && flow.reason === 'user') return;
      setError('#ingest-url-error', e.message);
      toast('提交失败：' + e.message, 5000);
    }).then(function () {
      endFlow(flow);
      if (btn) { btn.disabled = false; btn.textContent = '开始处理'; }
    });
  }

  function uploadFile(file, onProgress, flow) {
    return hubBase().then(function (base) {
      if (!base) throw new Error('还没有配置 Hub 地址');
      return new Promise(function (resolve, reject) {
        if (flow && flow.stopped) { reject(new Error('已取消')); return; }
        var xhr = new XMLHttpRequest();
        if (flow) flow.xhr = xhr;
        /* 大文件可以慢慢传，但「完全没进展」要能停下来，否则弱网下永远停在 X%。 */
        var stallTimer = 0;
        var stalled = false;
        var armStall = function () {
          if (stallTimer) clearTimeout(stallTimer);
          stallTimer = setTimeout(function () {
            stalled = true;
            try { xhr.abort(); } catch (e) {}
          }, UPLOAD_STALL);
        };
        xhr.open('POST', base + '/api/v1/upload');
        xhr.setRequestHeader('X-File-Name', file.name || 'upload.bin');
        var token = hubToken();
        if (token) xhr.setRequestHeader('X-Lingua-Token', token);
        xhr.upload.onprogress = function (e) {
          if (stalled) return;
          armStall();
          if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total);
        };
        xhr.onload = function () {
          if (stallTimer) clearTimeout(stallTimer);
          if (flow) flow.xhr = null;
          var data = {};
          try { data = JSON.parse(xhr.responseText || '{}'); } catch (e) {}
          if (xhr.status >= 200 && xhr.status < 300) resolve(data);
          else reject(new Error((data.error && data.error.message) || ('上传失败 HTTP ' + xhr.status)));
        };
        xhr.onerror = function () {
          if (stallTimer) clearTimeout(stallTimer);
          reject(new Error(stalled ? '上传长时间没有进展，已停止；请换网络后重试'
            : '上传失败：连不上 Hub'));
        };
        xhr.onabort = function () {
          if (stallTimer) clearTimeout(stallTimer);
          if (flow) flow.xhr = null;
          reject(new Error(stalled ? '上传长时间没有进展，已停止；请换网络后重试' : '已取消上传'));
        };
        armStall();
        xhr.send(file);
      });
    });
  }

  function setUploadProgress(ratio) {
    var bar = $('#ingest-uploadbar'), fill = $('#ingest-uploadfill');
    if (!bar || !fill) return;
    bar.hidden = false;
    fill.style.width = Math.max(2, Math.round((ratio || 0) * 100)) + '%';
  }

  function submitFileForm() {
    if (!S.picked) { setError('#ingest-file-error', '请先选择一个视频或音频文件'); return; }
    if (flowActive()) { setError('#ingest-file-error', '上一次提交还在进行，请先等待或点「取消」'); return; }
    setError('#ingest-file-error', '');
    var btn = $('#ingest-file-submit');
    if (btn) { btn.disabled = true; btn.textContent = '上传中…'; }
    setUploadProgress(0);
    var title = ($('#ingest-file-title') && $('#ingest-file-title').value || '').trim();
    var transcribe = !!($('#ingest-file-transcribe') && $('#ingest-file-transcribe').checked);
    var subtitle = S.subtitlePicked;
    var flow = startFlow('file');
    uploadFile(S.picked, setUploadProgress, flow)
      .then(function (up) {
        if (flow.stopped) throw new Error('已取消');
        if (btn) btn.textContent = subtitle ? '上传字幕…' : '正在提交…';
        var subTask = subtitle
          ? uploadFile(subtitle, null, flow).catch(function (e) {
            if (flow.stopped) throw e;
            throw new Error('字幕上传失败：' + e.message);
          })
          : Promise.resolve(null);
        return subTask.then(function (sub) {
          if (flow.stopped) throw new Error('已取消');
          return requestJSON('/api/v1/ingest', {
            method: 'POST',
            timeout: SUBMIT_TIMEOUT,
            signal: flow.ctrl ? flow.ctrl.signal : undefined,
            body: {
              fileId: up.fileId,
              subtitleFileId: sub ? sub.fileId : '',
              title: title,
              transcribe: transcribe,
              device: device()
            }
          });
        });
      })
      .then(function (res) {
        toast('已提交，Hub 正在后台处理', 3600);
        if (res.warnings && res.warnings.length) toast(String(res.warnings[0]), 6000);
        if (global.LApp && LApp.closeModal) LApp.closeModal();
        S.picked = null; S.subtitlePicked = null;
        return refreshJobs();
      })
      .catch(function (e) {
        // 用户取消只提示「已取消」，不当作失败
        if (flow.stopped && flow.reason === 'user') return;
        setError('#ingest-file-error', e.message);
        toast('提交失败：' + e.message, 5000);
      })
      .then(function () {
        endFlow(flow);
        if (btn) { btn.disabled = false; btn.textContent = '上传并开始处理'; }
        var bar = $('#ingest-uploadbar');
        if (bar) bar.hidden = true;
      });
  }

  /* ---------------- 初始化 ---------------- */
  /* 页面由 Hub 托管时，把「个人数据权威」校正到同源 Hub。
     默认值 langsync.local 在部分网络（代理、DNS）下不可达，会让课程详情、
     媒体与进度同步失败；只改默认值，用户显式配置过其它 Hub 则不动。 */
  function adoptHubBase() {
    return hubBase().then(function (base) {
      if (!base || base !== location.origin) return false;
      if (!global.LSync || !LSync.setBase || !LSync.base) return false;
      var current = String(LSync.base() || '').replace(/\/+$/, '');
      if (current === base) return false;
      if (current && !/langsync\.local/i.test(current)) return false;
      LSync.setBase(base);
      if (LSync.pushProgress) LSync.pushProgress().catch(function () {});
      return true;
    }).catch(function () { return false; });
  }

  function init() {
    var btn = $('#btn-ingest');
    if (btn) btn.onclick = function () { openPanel('url'); };
    var strip = $('#ingest-strip');
    if (strip) strip.addEventListener('click', onListClick);
    installLeaveGuard();
    guardModalClose();
    loadSeen();
    adoptHubBase();
    refreshJobs();
    loadCapabilities(false);
    if (!S.timer) schedule();
  }

  global.LIngest = {
    init: init,
    open: openPanel,
    refresh: refreshJobs,
    refreshJobs: refreshJobs,
    capabilities: loadCapabilities,
    submit: function (payload) {
      return requestJSON('/api/v1/ingest', { method: 'POST', body: payload });
    },
    uploadFile: uploadFile,
    retry: retryJob,
    cancel: cancelJob,
    device: device,
    hubBase: hubBase,
    fmtBytes: fmtBytes,
    statusText: statusText,
    displayTitle: displayTitle,
    jobWarnings: jobWarnings,
    jobDetail: jobDetail,
    errorText: errorText,
    requestJSON: requestJSON,
    _state: function () { return S; }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
