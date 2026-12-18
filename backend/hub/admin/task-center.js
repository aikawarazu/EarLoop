/* Lingua 任务中心：零构建，依赖 app.js 暴露的 LinguaAdmin 桥接。 */
(function () {
  'use strict';

  var A = null;
  var listTimer = null, detailTimer = null;
  var listKey = '', detailKey = '';
  var filters = { status: '', sid: '', op: '', q: '', from: '', to: '' };
  var listJobs = [], listTotal = 0, listConnected = true;
  var detailJob = null, detailConnected = true;
  var openNodes = {}, scrollNodes = {};
  var ACK_KEY = 'lingua.jobs.ack.v1';
  var localAcked = null;

  var STAGE_LABELS = {
    asr: '重新识别字幕', fix: '语义纠错', merge: '智能合并同句',
    chapters: '生成章节', zh: '生成译文', words: '重点词',
    phrases: '短语', grammar: '语法', questions: '理解题',
    quiz: '测验', summary: '摘要 / 讲解',
    resolve: '获取来源', prepare: '处理音轨', transcribe: '生成字幕',
    package: '入库'
  };
  var STATUS_LABELS = {
    queued: '排队中', running: '运行中', done: '已完成',
    failed: '失败', cancelled: '已取消', interrupted: '已中断',
    cancelling: '取消中'
  };
  var UNIT_LABELS = {
    pending: '待处理', running: '运行中', completed: '已完成',
    warning: '有警告', failed: '失败', skipped: '已跳过',
    interrupted: '已中断'
  };
  var CONTENT_LABELS = {
    deactivated: '已停用（原文件保留）', regenerated: '已重新生成',
    kept: '保留', active: '有效'
  };
  var CONFIG_FIELDS = [
    ['scope', '处理范围'], ['unitCount', '单元数量'], ['units', '单元 ID'],
    ['stages', '阶段顺序'], ['unitStages', '失败续跑阶段'],
    ['model', 'AI 模型'], ['asrBackend', 'ASR 引擎'],
    ['asrModel', 'ASR 模型'], ['funasrModel', 'FunASR 模型'],
    ['funasrSpeaker', '话者分离'],
    ['lang', '语言'], ['beamSize', 'beam'], ['cpuThreads', 'CPU 线程'],
    ['wordTimestamps', '词级时间戳'], ['mergeFragments', '合并碎片'],
    ['vadMinSilenceMs', 'VAD 最短静音 (ms)'], ['vadSpeechPadMs', 'VAD 语音填充 (ms)'],
    ['logProbThreshold', 'log_prob 阈值'], ['conditionOnPreviousText', '跨段上下文'],
    ['strict', '严格模式'], ['mode', '纠错模式'], ['parts', '教材部件'],
    ['fix', '生成前先纠错'], ['apply', '写入课程'], ['kinds', '广告类型'],
    ['estimatedCalls', '预计 AI 调用'], ['submittedAt', '提交时间'],
    ['source', '来源'], ['parentJobId', '恢复来源'],
    ['url', '来源链接'], ['fileId', '上传文件'], ['subtitleUrl', '字幕链接'],
    ['transcribe', '自动转写']
  ];
  var ASR_NOTE = '这个任务只重新识别字幕，不会生成缺失译文。' +
    '重新识别会创建新字幕版本；英文完全相同的句子会复用旧译文；' +
    '文本或句序变化时旧教材会停用，但原文件保留。';

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }
  function esc(v) { return A ? A.esc(v) : String(v == null ? '' : v); }
  function api(path, opts) { return A.api(path, opts); }
  function toast(msg, bad) { A.toast(msg, bad); }
  function navigate(hash) { A.navigate(hash); }

  function init(bridge) { A = bridge; }

  function stopTimers() {
    clearTimeout(listTimer); clearTimeout(detailTimer);
    listTimer = detailTimer = null;
  }

  function ackedIds() {
    if (localAcked) return localAcked;
    try {
      localAcked = JSON.parse(localStorage.getItem(ACK_KEY) || '[]') || [];
    } catch (e) { localAcked = []; }
    return localAcked;
  }

  function isAcked(j) {
    return !!(j && j.acknowledged) ||
      (!!j && ackedIds().indexOf(j.id) >= 0);
  }

  function statusInfo(j) {
    var status = String((j && j.displayStatus) || (j && j.status) || '');
    var active = status === 'running' || status === 'queued' || status === 'cancelling';
    var attention = isAcked(j) ? false
      : typeof (j && j.needsAttention) === 'boolean'
        ? j.needsAttention
        : status === 'failed' || status === 'interrupted' ||
          (status === 'done' && (Number(j && j.warningCount || 0) > 0 ||
            Number(j && j.failedUnits || 0) > 0));
    var cls = attention ? 'warn' : status === 'done' ? 'ok' :
      status === 'running' ? 'running' : status === 'failed' ? 'bad' : '';
    return { label: STATUS_LABELS[status] || status || '未知', active: active,
      attention: attention, cls: cls };
  }

  function recoveryCount(job, mode) {
    var wanted = mode === 'failed_only'
      ? ['failed']
      : ['pending', 'running', 'failed', 'interrupted'];
    return ((job && job.unitStates) || []).filter(function (s) {
      return wanted.indexOf(s.status) >= 0;
    }).length;
  }

  function resumedCount(job) {
    var stages = ((job && job.config && job.config.stages) || []);
    return ((job && job.unitStates) || []).filter(function (s) {
      var at = stages.indexOf(s.stage);
      return s.status === 'failed' && at > 0;
    }).length;
  }

  function stampDate(v) {
    var n = Number(v || 0);
    return n ? A.fmtDate(new Date(n * 1000).toISOString()) : '—';
  }

  function dayGroup(v) {
    var n = Number(v || 0);
    if (!n) return '更早';
    var d = new Date(n * 1000), today = new Date();
    var a = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    var b = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime();
    var days = Math.round((b - a) / 86400000);
    return days <= 0 ? '今天' : days === 1 ? '昨天' : '更早';
  }

  function queueText(j) {
    if (!j) return '';
    if (j.status === 'running') return '正在运行';
    if (j.status === 'queued') {
      var pos = Number(j.queuePosition || 1);
      return '同课程队列第 ' + pos + ' 位' + (pos > 1 ? '（前面 ' + (pos - 1) + ' 个）' : '');
    }
    return '';
  }

  function etaText(j) {
    var sec = Number(j && j.etaSec || 0);
    return sec > 0 ? '按当前速度预计剩余约 ' + A.fmtEta(sec) : '';
  }

  function listQuery() {
    var parts = [];
    Object.keys(filters).forEach(function (key) {
      if (filters[key]) parts.push(encodeURIComponent(key) + '=' + encodeURIComponent(filters[key]));
    });
    parts.push('limit=200');
    return parts.join('&');
  }

  function shellList() {
    var lib = A.getLibrary() || { series: [] };
    var series = lib.series || [];
    var sidOptions = ['<option value="">全部课程</option>'].concat(series.map(function (s) {
      return '<option value="' + esc(s.id) + '">' + esc(s.title || s.id) + '</option>';
    })).join('');
    $('#view').innerHTML =
      '<div class="tc-bar">' +
      '<div><h1>任务中心</h1><div class="hint">同课程按提交顺序排队，不同课程并行；' +
      '任务记录保存在服务端，重启后仍可查看。</div></div>' +
      '<div class="tc-bar-actions"><button class="btn" id="tc-refresh">刷新</button>' +
      '<button class="btn ghost" id="tc-ack-all" hidden>全部标记已处理</button>' +
      '<button class="btn ghost" id="tc-back">返回资源库</button></div></div>' +
      '<div class="tc-filters">' +
      '<select id="f-status" class="sel" aria-label="状态">' +
      '<option value="">全部状态</option><option value="active">运行 / 排队</option>' +
      '<option value="needs_attention">需要处理</option><option value="done">已完成</option>' +
      '<option value="failed">失败</option><option value="interrupted">已中断</option>' +
      '<option value="cancelled">已取消</option></select>' +
      '<select id="f-sid" class="sel" aria-label="课程">' + sidOptions + '</select>' +
      '<select id="f-op" class="sel" aria-label="类型">' +
      '<option value="">全部类型</option><option value="pipeline">生成教材</option>' +
      '<option value="ingest">添加课程</option>' +
      '<option value="asr">重新识别字幕</option><option value="fix">纠错</option>' +
      '<option value="enrich">生成教材内容</option><option value="ads">去广告</option></select>' +
      '<input id="f-q" class="input" placeholder="搜索任务名 / 课程 / ID">' +
      '<input id="f-from" class="input" type="date" aria-label="开始日期">' +
      '<input id="f-to" class="input" type="date" aria-label="结束日期">' +
      '<button class="btn sm ghost" id="f-clear">清除筛选</button></div>' +
      '<div id="tc-alert"></div><div id="tc-list" class="tc-list">读取中…</div>';
    bindList();
  }

  function bindList() {
    ['status', 'sid', 'op', 'q', 'from', 'to'].forEach(function (key) {
      var el = $('#f-' + key);
      if (!el) return;
      el.value = filters[key] || '';
      el.onchange = function () { filters[key] = el.value; refreshList(); };
      if (key === 'q') {
        el.oninput = function () {
          filters.q = el.value;
          clearTimeout(bindList._t);
          bindList._t = setTimeout(refreshList, 300);
        };
      }
    });
    $('#f-clear').onclick = function () {
      filters = { status: '', sid: '', op: '', q: '', from: '', to: '' };
      refreshList();
    };
    $('#tc-refresh').onclick = function () { refreshList(); };
    $('#tc-ack-all').onclick = async function () {
      var ids = listJobs.filter(function (j) { return statusInfo(j).attention; })
        .map(function (j) { return j.id; });
      if (!ids.length) return;
      var el = this;
      el.disabled = true;
      try {
        await acknowledge(ids);
        refreshList();
      } catch (e) { toast(e.message || String(e), true); el.disabled = false; }
    };
    $('#tc-back').onclick = function () { navigate('#/'); };
  }

  function rowHtml(j) {
    var info = statusInfo(j);
    var pct = Math.max(0, Math.min(100, Number(j.percent || 0)));
    var q = queueText(j);
    var meta = [
      esc(j.seriesTitle || j.seriesId || '未指定课程'),
      esc((j.currentStage || j.stage) || '—'),
      stampDate(j.startedAt || j.createdAt)
    ];
    if (q) meta.push(esc(q));
    if (j.status === 'done') {
      if (Number(j.failedUnits || 0) > 0) {
        meta.push('<span class="tc-warn-inline">' + esc(j.failedUnits) + ' 个单元失败</span>');
      }
      if (Number(j.warningCount || 0) > 0) {
        meta.push('<span class="tc-warn-inline">' + esc(j.warningCount) + ' 个单元有警告</span>');
      }
    }
    return '<article class="tc-row ' + esc(j.status || '') + '">' +
      '<div class="tc-row-main"><button class="btn link tc-name" data-open="' +
      esc(j.id) + '">' + esc(j.name || j.op || j.id) + '</button>' +
      '<span class="badge ' + info.cls + '">' + esc(info.label) + '</span></div>' +
      '<div class="tc-row-meta">' + meta.join('<span class="tc-sep">·</span>') + '</div>' +
      '<div class="progress tall" data-status="' + esc(info.active ? j.status : j.status) +
      '"><span style="width:' + pct.toFixed(1) + '%"></span></div>' +
      '<div class="tc-row-foot"><span>' + pct.toFixed(0) + '% · ' +
      esc(j.done || 0) + ' / ' + esc(j.total || 0) + ' 单元</span>' +
      '<span class="tc-row-actions">' +
      '<button class="btn sm ghost" data-open="' + esc(j.id) + '">详情</button>' +
      (j.seriesId ? '<button class="btn sm ghost" data-series="' + esc(j.seriesId) +
        '">打开课程</button>' : '') +
      (info.active ? '<button class="btn sm danger" data-cancel="' + esc(j.id) + '"' +
        (j.cancelRequested ? ' disabled' : '') + '>取消</button>' : '') +
      (info.attention ? '<button class="btn sm ghost" data-ack="' + esc(j.id) +
        '">标记已处理</button>' : '') +
      '</span></div></article>';
  }

  function renderList() {
    var root = $('#tc-list');
    if (!root) return;
    var body = listJobs.map(rowHtml).join('');
    var groups = { '今天': [], '昨天': [], '更早': [] };
    listJobs.forEach(function (j) { groups[dayGroup(j.createdAt)].push(j); });
    body = ['今天', '昨天', '更早'].map(function (name) {
      if (!groups[name].length) return '';
      return '<h2 class="tc-group">' + name + '<span class="tc-group-n">' +
        groups[name].length + '</span></h2>' + groups[name].map(rowHtml).join('');
    }).join('');

    if (!body) {
      var activeFilter = Object.keys(filters).some(function (k) { return !!filters[k]; });
      body = '<div class="empty">' +
        (activeFilter
          ? '<b>没有符合条件的任务</b>当前筛选：' +
            esc(Object.keys(filters).filter(function (k) { return filters[k]; })
              .map(function (k) { return k + '=' + filters[k]; }).join('，')) +
            '<div class="mt"><button class="btn sm" id="tc-clear-empty">清除筛选</button></div>'
          : '<b>还没有任务</b>在课程页执行「生成教材」「纠错」「重新识别字幕」或「去广告」后，' +
            '任务会出现在这里。' +
            '<div class="mt"><button class="btn sm" id="tc-open-lib">打开课程</button></div>') +
        '</div>';
    }
    root.innerHTML = body;
    var ackAll = $('#tc-ack-all');
    if (ackAll) {
      ackAll.hidden = !listJobs.some(function (j) { return statusInfo(j).attention; });
    }
    var clear = $('#tc-clear-empty');
    if (clear) clear.onclick = function () {
      filters = { status: '', sid: '', op: '', q: '', from: '', to: '' };
      bindList(); refreshList();
    };
    var openLib = $('#tc-open-lib');
    if (openLib) openLib.onclick = function () { navigate('#/'); };
    bindRowActions(root);
  }

  function bindRowActions(root) {
    $$('[data-open]', root).forEach(function (el) {
      el.onclick = function () { navigate('#/jobs/' + encodeURIComponent(el.dataset.open)); };
    });
    $$('[data-series]', root).forEach(function (el) {
      el.onclick = function () { navigate('#/s/' + encodeURIComponent(el.dataset.series)); };
    });
    $$('[data-cancel]', root).forEach(function (el) {
      el.onclick = async function () {
        el.disabled = true;
        try {
          await api('/api/v1/jobs/' + encodeURIComponent(el.dataset.cancel) + '/cancel',
            { method: 'POST', body: '{}' });
          toast('已发送取消请求');
          refreshList();
        } catch (e) { toast(e.message || String(e), true); el.disabled = false; }
      };
    });
    $$('[data-ack]', root).forEach(function (el) {
      el.onclick = async function () {
        el.disabled = true;
        try {
          await acknowledge([el.dataset.ack]);
          refreshList();
        } catch (e) { toast(e.message || String(e), true); el.disabled = false; }
      };
    });
  }

  function setAlert(text) {
    var box = $('#tc-alert');
    if (box) box.innerHTML = text ? '<div class="tc-alert">' + esc(text) + '</div>' : '';
  }

  async function acknowledge(ids, message) {
    var known = listJobs.concat(detailJob ? [detailJob] : []);
    for (var i = 0; i < ids.length; i++) {
      var job = known.filter(function (j) { return j.id === ids[i]; })[0];
      // 旧服务没有 /ack 接口，只记本地；服务更新后两端一起记
      if (job && job.ackSupported) {
        await api('/api/v1/jobs/' + encodeURIComponent(ids[i]) + '/ack',
          { method: 'POST', body: JSON.stringify({ acknowledged: true }) });
      }
    }
    var saved = ackedIds().slice();
    ids.forEach(function (id) { if (saved.indexOf(id) < 0) saved.push(id); });
    localAcked = saved;
    try { localStorage.setItem(ACK_KEY, JSON.stringify(saved)); } catch (e) {}
    toast(message || ('已标记 ' + ids.length + ' 个任务为已处理'));
  }

  async function refreshList() {
    if (!$('#tc-list')) return;
    try {
      var r = await api('/api/v1/jobs?' + listQuery());
      listJobs = r.jobs || []; listTotal = Number(r.total || listJobs.length);
      listConnected = true; setAlert('');
      renderList();
      A.setJobs(listJobs);
      A.updateBadge(listJobs);
    } catch (e) {
      listConnected = false;
      setAlert('连接失败，正在重试…' + (e.message || ''));
    }
    var active = listJobs.some(function (j) { return statusInfo(j).active; });
    clearTimeout(listTimer);
    listTimer = setTimeout(refreshList, active ? 1500 : 5000);
  }

  function renderListPage(query) {
    stopTimers();
    if (query) {
      query.split('&').forEach(function (pair) {
        var kv = pair.split('=');
        if (kv.length !== 2 || !Object.prototype.hasOwnProperty.call(filters, kv[0])) return;
        filters[kv[0]] = decodeURIComponent(kv[1]);
      });
    }
    if (!$('#tc-list')) shellList(); else bindList();
    refreshList();
  }

  // ------------------------------------------------------------ 详情

  function configRows(job) {
    var cfg = job.config || {};
    var meta = job.meta || {};
    var rows = CONFIG_FIELDS.map(function (pair) {
      var key = pair[0], label = pair[1];
      var v = cfg[key];
      if (v === undefined || v === null || v === '') return '';
      if (key === 'stages') {
        v = (v || []).map(function (s) { return STAGE_LABELS[s] || s; }).join(' → ');
        if (!v) v = job.op === 'fix' ? '规则 / AI 纠错' : job.op || '—';
      } else if (key === 'units') {
        v = Array.isArray(v) && v.length ? v.join(', ') : '全课（未指定单元 ID）';
      } else if (key === 'unitStages') {
        v = Object.keys(v).map(function (uid) {
          return uid + '：' + (v[uid] || []).join(' → ');
        }).join('；');
      } else if (typeof v === 'boolean') {
        v = v ? '是' : '否';
      } else if (key === 'submittedAt') {
        v = stampDate(v) + '（' + esc(v) + '）';
      } else if (Array.isArray(v)) {
        v = v.join(', ');
      }
      return '<tr><th>' + esc(label) + '</th><td>' + esc(v) + '</td></tr>';
    }).filter(Boolean).join('');
    if (!rows) {
      var fallback = Object.keys(meta).map(function (k) {
        return '<tr><th>' + esc(k) + '</th><td>' + esc(meta[k]) + '</td></tr>';
      }).join('');
      return '<div class="tc-degraded">历史任务未记录完整配置。以下仅展示当时保存的摘要信息。</div>' +
        (fallback ? '<table class="tc-table">' + fallback + '</table>' : '');
    }
    return '<table class="tc-table">' + rows + '</table>';
  }

  function stageResultsHtml(stages, row) {
    if (!stages || !stages.length) {
      if (row && row.stage) {
        var word = row.status === 'interrupted' ? '中断于' : '进行中';
        return '<div class="tc-stage">' + word + '：' +
          esc(STAGE_LABELS[row.stage] || row.stage) + '（无逐课明细）</div>';
      }
      return '<span class="muted">—</span>';
    }
    return stages.map(function (s) {
      var bits = [s.label || STAGE_LABELS[s.stage] || s.stage || '阶段'];
      ['before', 'after', 'changed', 'merged', 'segments', 'removedSec']
        .forEach(function (k) {
          if (s[k] !== undefined && s[k] !== null && s[k] !== '') bits.push(k + ' ' + s[k]);
        });
      if (s.counts) bits.push('内容 ' + Object.keys(s.counts).length + ' 类');
      if (s.error) bits.push('错误：' + s.error);
      return '<div class="tc-stage">' + esc(bits.join(' · ')) + '</div>';
    }).join('');
  }

  function unitRowHtml(row, key) {
    var status = UNIT_LABELS[row.status] || row.status || '待处理';
    var cls = row.status === 'failed' ? 'bad' : row.status === 'warning' ? 'warn' :
      row.status === 'completed' ? 'ok' : '';
    var change = Number(row.subtitleAfter || 0)
      ? esc(row.subtitleBefore || 0) + ' → ' + esc(row.subtitleAfter) : '—';
    var warnings = (row.warnings || []).length;
    return '<tr data-unit="' + esc(row.unitId) + '"><td><span class="badge ' + cls + '">' +
      esc(status) + '</span></td><td><b>' + esc(row.unitId) + '</b>' +
      (row.title && row.title !== row.unitId ? '<div class="hint">' + esc(row.title) + '</div>' : '') +
      '</td><td>' + stageResultsHtml(row.stageResults, row) + '</td><td>' + change + '</td>' +
      '<td>' + esc(CONTENT_LABELS[row.contentStatus] || row.contentStatus || '—') + '</td>' +
      '<td>' + (warnings ? '<span class="tc-warn-inline">' + warnings + ' 条</span>' : '—') + '</td>' +
      '<td><details data-detail-key="' + esc(key) + '"><summary>展开</summary>' +
      '<div class="tc-unit-detail">' +
      (row.note ? '<div class="hint">' + esc(row.note) + '</div>' : '') +
      (row.error ? '<div class="hint bad">错误：' + esc(row.error) + '</div>' : '') +
      (row.warnings || []).map(function (w) {
        return '<div class="tc-warn-line"><b>' + esc(w.label || '警告') + '</b> ' +
          esc(w.message || '') + '</div>';
      }).join('') +
      (row.translationAfter ? '<div class="hint">译文覆盖：' + esc(row.translationAfter) + ' 句</div>' : '') +
      '<button class="btn sm ghost" data-open-unit="' + esc(row.unitId) + '">打开单元</button>' +
      '</div></details></td></tr>';
  }

  function warningHtml(job) {
    var states = job.unitStates || [];
    var groups = {};
    states.forEach(function (s) {
      (s.warnings || []).forEach(function (w) {
        var code = w.code || 'other';
        if (!groups[code]) groups[code] = { label: w.label || '其他', units: [], messages: [] };
        if (groups[code].units.indexOf(s.unitId) < 0) groups[code].units.push(s.unitId);
        if (groups[code].messages.indexOf(w.message) < 0) groups[code].messages.push(w.message);
      });
    });
    var keys = Object.keys(groups);
    if (!keys.length) return '<div class="empty">没有警告。</div>';
    return keys.map(function (code) {
      var g = groups[code];
      return '<div class="tc-warning-group"><b>' + esc(g.label) + '</b> <span class="hint">' +
        esc(code) + ' · ' + g.units.length + ' 个单元</span>' +
        '<div class="hint">' + esc(g.units.join(', ')) + '</div>' +
        '<div class="hint">' + esc(g.messages.slice(0, 3).join('；')) + '</div></div>';
    }).join('');
  }

  function eventsHtml(job) {
    var events = job.events || [];
    var key = events.filter(function (e) { return e.kind === 'key'; });
    var raw = events.filter(function (e) { return e.kind !== 'key'; });
    function line(e) {
      return '<div class="tc-event"><span class="tc-event-at">' + esc(e.at || 0) + 's</span>' +
        '<span>' + esc(e.unit || '') + '</span><span>' + esc(e.stage || '') + '</span>' +
        '<span>' + esc(e.detail || '') + '</span></div>';
    }
    return (key.length ? key.map(line).join('') : '<div class="hint">暂无关键事件。</div>') +
      '<details class="tc-raw"><summary>原始进度（' + raw.length + ' 条）</summary>' +
      (raw.length ? raw.map(line).join('') : '<div class="hint">暂无原始事件。</div>') + '</details>';
  }

  function isAsrOnly(job) {
    var cfg = job.config || {};
    if (job.op === 'asr') return true;
    var stages = cfg.stages || [];
    return job.op === 'pipeline' && stages.length === 1 && stages[0] === 'asr';
  }

  function recoverable(job) {
    var states = job.unitStates || [];
    if (!job.config || !states.length) return false;
    return states.some(function (s) {
      return ['pending', 'running', 'failed', 'interrupted'].indexOf(s.status) >= 0;
    });
  }

  function renderDetail() {
    var job = detailJob;
    if (!job) return;
    var info = statusInfo(job);
    var pct = Math.max(0, Math.min(100, Number(job.percent || 0)));
    var counts = job.unitCounts || {};
    var cfg = job.config || {};
    var stages = cfg.stages || (job.result && job.result.stages) || [];
    var stateSig = (job.events || []).length;
    var key = job.id + '|' + job.status + '|' + pct + '|' + stateSig + '|' +
      (job.warningCount || 0) + '|' + (job.updatedKey || '');

    var html =
      '<div class="tc-bar"><div><div class="crumbs"><a href="#/jobs">任务中心</a>' +
      '<span>/</span><span>' + esc(job.id) + '</span></div>' +
      '<h1>' + esc(job.name || job.op || job.id) + '</h1>' +
      '<div class="tc-detail-meta"><span class="badge ' + info.cls + '">' +
      esc(info.label) + '</span>' +
      (job.acknowledged ? '<span class="badge ok">已处理</span>' : '') +
      '<span>' + esc(job.seriesTitle || job.seriesId || '') +
      '</span><span class="tc-sep">·</span><span>任务 ID ' + esc(job.id) +
      '</span><span class="tc-sep">·</span><span>提交于 ' + stampDate(job.createdAt) +
      '</span>' + (queueText(job) ? '<span class="tc-sep">·</span><span>' +
        esc(queueText(job)) + '</span>' : '') + '</div></div>' +
      '<div class="tc-bar-actions"><button class="btn ghost" id="tc-detail-back">返回列表</button>' +
      (job.seriesId ? '<button class="btn" id="tc-detail-series">打开课程</button>' : '') +
      (info.active ? '<button class="btn danger" id="tc-detail-cancel"' +
        (job.cancelRequested ? ' disabled' : '') + '>取消任务</button>' : '') +
      (info.attention ? '<button class="btn ghost" id="tc-detail-ack">标记已处理</button>' : '') +
      (recoveryCount(job, 'failed_only') ?
        '<button class="btn primary" id="tc-detail-recover-failed">只重试失败单元（从失败阶段继续）</button>' : '') +
      (recoverable(job) ? '<button class="btn ghost" id="tc-detail-recover">恢复失败和未完成单元</button>' : '') +
      '</div></div><div id="tc-alert"></div>' +
      '<section class="card tc-block"><div class="tc-section-head"><h2>概览</h2>' +
      '<span class="hint">提交于 ' + stampDate(job.createdAt) + ' · 开始 ' +
      stampDate(job.startedAt) + '</span></div>' +
      '<div class="tc-summary">' + esc(job.summary || A.jobStatusLabel(job.status) || '') + '</div>' +
      '<div class="progress tall" data-status="' + esc(job.status || '') + '"><span style="width:' +
      pct.toFixed(1) + '%"></span></div>' +
      '<div class="tc-progress-line">' + pct.toFixed(1) + '% · ' + esc(job.done || 0) +
      ' / ' + esc(job.total || 0) + ' 单元 · ' + esc(job.current || '等待中') + '</div>' +
      '<div class="tc-counters"><span class="chip">已完成 ' + esc(counts.completed || 0) +
      '</span><span class="chip">待处理 ' + esc(counts.pending || 0) +
      '</span><span class="chip">失败 ' + esc(counts.failed || 0) +
      '</span><span class="chip">已中断 ' + esc(counts.interrupted || 0) +
      '</span><span class="chip">有警告 ' + esc(counts.warning || 0) + '</span>' +
      '<span class="chip">当前阶段 ' + esc(STAGE_LABELS[job.currentStage || job.stage] ||
        (job.currentStage || job.stage) || '—') + '</span></div>' +
      (etaText(job) ? '<div class="hint mt">' + esc(etaText(job)) + '</div>' : '') +
      (isAsrOnly(job) ? '<div class="tc-note">' + esc(ASR_NOTE) + '</div>' : '') +
      ((job.unitStates || []).some(function (s) { return s.contentStatus === 'deactivated'; })
        ? '<div class="tc-note">部分单元字幕文本或句序变化，旧教材已停用（原文件保留）。' +
          '课程列表的「译」只表示至少一句有中文，不代表整课译文完整。</div>' : '') +
      '</section>' +
      '<section class="card tc-block"><div class="tc-section-head"><h2>完整配置</h2>' +
      '<span class="hint">' + (job.config ? '提交时快照，不受后续默认值影响' : '历史任务') +
      '</span></div>' + configRows(job) + '</section>' +
      '<section class="card tc-block"><div class="tc-section-head"><h2>课程明细矩阵</h2>' +
      '<span class="hint">' + esc((job.unitStates || []).length) + ' 个单元</span></div>' +
      ((job.unitStates || []).length
        ? '<div class="tc-table-wrap"><table class="tc-table tc-matrix"><thead><tr>' +
          '<th>状态</th><th>单元</th><th>阶段结果</th><th>字幕句数</th>' +
          '<th>教材</th><th>警告</th><th>操作</th></tr></thead><tbody>' +
          job.unitStates.map(function (r, i) { return unitRowHtml(r, key + '|u' + i); }).join('') +
          '</tbody></table></div>'
        : '<div class="empty">历史任务未记录逐课状态；仅展示现有结果摘要，不生成虚构矩阵。</div>') +
      '</section>' +
      '<section class="card tc-block"><div class="tc-section-head"><h2>警告</h2>' +
      '<span class="hint">按固定分类计数，关联到具体单元</span></div>' + warningHtml(job) + '</section>' +
      '<section class="card tc-block"><div class="tc-section-head"><h2>事件</h2>' +
      '<span class="hint">默认只显示关键事件，原始进度默认折叠</span></div>' + eventsHtml(job) + '</section>';

    if (detailKey === key && $('#tc-detail')) {
      // 保留展开状态与滚动位置，避免轮询时跳动
      $$('details', $('#tc-detail')).forEach(function (d) {
        var row = d.closest('[data-unit]');
        var k = (row ? row.dataset.unit : 'raw') + '|' + (d.dataset.detailKey || 'x');
        openNodes[k] = d.open;
      });
      var box = $('#tc-detail .tc-events');
      if (box) scrollNodes.events = box.scrollTop;
    }
    var view = $('#view');
    view.innerHTML = '<div id="tc-detail">' + html + '</div>';
    $$('details', view).forEach(function (d) {
      var row = d.closest('[data-unit]');
      var k = (row ? row.dataset.unit : 'raw') + '|' + (d.dataset.detailKey || 'x');
      if (openNodes[k]) d.open = true;
    });
    detailKey = key;
    bindDetailActions();
  }

  function bindDetailActions() {
    var back = $('#tc-detail-back'); if (back) back.onclick = function () { navigate('#/jobs'); };
    var series = $('#tc-detail-series');
    if (series) series.onclick = function () {
      navigate('#/s/' + encodeURIComponent(detailJob.seriesId));
    };
    var cancel = $('#tc-detail-cancel');
    if (cancel) cancel.onclick = async function () {
      cancel.disabled = true;
      try {
        await api('/api/v1/jobs/' + encodeURIComponent(detailJob.id) + '/cancel',
          { method: 'POST', body: '{}' });
        toast('已发送取消请求');
        await refreshDetail(true);
      } catch (e) { toast(e.message || String(e), true); cancel.disabled = false; }
    };
    var ack = $('#tc-detail-ack');
    if (ack) ack.onclick = async function () {
      ack.disabled = true;
      try {
        await acknowledge([detailJob.id]);
        await refreshDetail(true);
      } catch (e) { toast(e.message || String(e), true); ack.disabled = false; }
    };
    function bindRecover(button, mode) {
      if (!button) return;
      button.onclick = async function () {
        var total = (detailJob.unitStates || []).length;
        var n = recoveryCount(detailJob, mode);
        if (!n) return;
        var resumed = resumedCount(detailJob);
        var label = mode === 'failed_only' ? '失败单元' : '失败和未完成单元';
        var msg = '将恢复 ' + n + ' / ' + total + ' 个' + label + '（跳过已完成）';
        if (resumed) {
          msg += '；其中 ' + resumed + ' 个单元从失败阶段继续，不重跑前置阶段';
        }
        if (!window.confirm(msg + '，确认继续？')) return;
        button.disabled = true;
        try {
          var r = await api('/api/v1/jobs/' + encodeURIComponent(detailJob.id) + '/recover',
            { method: 'POST', body: JSON.stringify({ mode: mode }) });
          toast('已创建恢复任务：恢复 ' + (r.recoveredUnits || n) + ' / ' +
            (r.parentTotalUnits || total) + ' 个单元' +
            (r.resumedStageUnits ? '，' + r.resumedStageUnits + ' 个从失败阶段继续' : ''));
          navigate('#/jobs/' + encodeURIComponent(r.jobId));
        } catch (e) { toast(e.message || String(e), true); button.disabled = false; }
      };
    }
    bindRecover($('#tc-detail-recover-failed'), 'failed_only');
    bindRecover($('#tc-detail-recover'), 'failed_and_unfinished');
    $$('[data-open-unit]', $('#view')).forEach(function (el) {
      el.onclick = function () {
        navigate('#/s/' + encodeURIComponent(detailJob.seriesId) +
          '/u/' + encodeURIComponent(el.dataset.openUnit));
      };
    });
  }

  async function refreshDetail(force) {
    if (!detailJob || !$('#tc-detail')) return;
    try {
      var job = await api('/api/v1/jobs/' + encodeURIComponent(detailJob.id));
      detailJob = job; detailConnected = true;
      setAlert('');
      renderDetail();
      A.setJobs([job].concat(A.getJobs().filter(function (j) { return j.id !== job.id; })));
      A.updateBadge(A.getJobs());
      if (force) A.refreshSeries(job.seriesId);
    } catch (e) {
      detailConnected = false;
      setAlert('连接失败，正在重试…' + (e.message || ''));
    }
    var active = statusInfo(detailJob).active;
    clearTimeout(detailTimer);
    detailTimer = setTimeout(function () { refreshDetail(); }, active ? 1500 : 5000);
  }

  async function renderDetailPage(jobId) {
    stopTimers();
    detailKey = '';
    try {
      detailJob = await api('/api/v1/jobs/' + encodeURIComponent(jobId));
      detailKey = '';
      renderDetail();
      setAlert('');
    } catch (e) {
      if (!$('#tc-detail')) {
        $('#view').innerHTML = '<div class="empty"><b>任务不可用</b>' +
          esc(e.message || String(e)) + '<div class="mt"><button class="btn sm" ' +
          'id="tc-detail-back2">返回任务中心</button></div></div>';
        $('#tc-detail-back2').onclick = function () { navigate('#/jobs'); };
      } else {
        setAlert('连接失败，正在重试…');
      }
    }
    if (detailJob) refreshDetail();
  }

  function route(parts, raw) {
    var query = raw && raw.indexOf('?') >= 0 ? raw.slice(raw.indexOf('?') + 1) : '';
    if (parts[1]) renderDetailPage(decodeURIComponent(parts[1]));
    else renderListPage(query);
  }

  window.TaskCenter = {
    init: init,
    route: route,
    stop: stopTimers,
    refresh: function () {
      if ($('#tc-detail')) refreshDetail(true);
      else if ($('#tc-list')) refreshList();
    }
  };
})();
