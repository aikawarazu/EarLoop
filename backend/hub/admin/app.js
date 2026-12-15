/* Lingua 资源中心管理台：零构建，原生 DOM + fetch。 */
(function () {
  'use strict';

  var S = { lib: null, series: null, unit: null, packs: [], busy: 0,
            ai: null, aiModels: [], jobs: [] };
  var DEFAULT_MODEL = 'deepseek-v4.1-flash-economy';
  var DEFAULT_PROVIDER = 'ark-plan';
  var ADS_KINDS = [
    { id: 'sponsor', label: '商业赞助', hint: '付费赞助、优惠码、促销口播' },
    { id: 'promo', label: '促销推广', hint: '商业广告、付费推广插入' },
    { id: 'selfpromo', label: '频道自我推广', hint: '自家课程、视频版、速查表、订阅/评论引导' },
    { id: 'intro', label: '片头广告', hint: '片头的广告或推广' },
    { id: 'outro', label: '片尾广告', hint: '片尾的广告或推广' },
    { id: 'ad', label: '其他广告', hint: '其他推销商品、服务或自家内容' }
  ];
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function fmtSize(n) {
    n = Number(n || 0);
    if (n >= 1024 * 1024 * 1024) return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
    if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
    if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
    return n + ' B';
  }
  function fmtDur(sec) {
    sec = Math.max(0, Math.round(Number(sec || 0)));
    var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return (h ? h + ':' : '') + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }
  function fmtDate(v) {
    if (!v) return '';
    var d = new Date(v);
    if (isNaN(d.getTime())) return String(v);
    var now = Date.now();
    var diff = (now - d.getTime()) / 1000;
    if (diff >= 0 && diff < 60) return '刚刚';
    if (diff >= 0 && diff < 3600) return Math.floor(diff / 60) + ' 分钟前';
    if (diff >= 0 && diff < 86400) return Math.floor(diff / 3600) + ' 小时前';
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' +
      String(d.getDate()).padStart(2, '0');
  }
  function kindLabel(k) {
    return { audio: '音频', video: '视频', mixed: '音视频' }[k] || '音频';
  }
  function badge(k) {
    k = k || 'audio';
    return '<span class="badge ' + k + '">' + kindLabel(k) + '</span>';
  }
  /* 只有「不能离线」的课程才需要额外提示；本机课程由媒体类型标签就够。 */
  function deliveryBadge(d) {
    if (d === 'external') return '<span class="badge warn" title="媒体不在本机，离线不可播放">外链</span>';
    if (d === 'mixed') return '<span class="badge warn" title="部分媒体在外链，离线只能播放已缓存部分">本地+外链</span>';
    if (d === 'none') return '<span class="badge">无媒体</span>';
    return '';
  }
  function contentBadges(u) {
    var st = u && u.contentStatus;
    if (!st) return '<span class="muted">—</span>';
    var parts = [];
    var title = [];
    function add(text, label) {
      parts.push('<span class="ctag">' + esc(text) + '</span>');
      title.push(label);
    }
    if (st.translation) add('译', '有逐句中文字幕');
    else if (st.translationSummary) add('摘', '只有中文摘要，字幕尚无逐句译文');
    if (st.lead) add('讲', '有讲解/导读');
    if (st.text) add('文', '有教材正文');
    if (st.words) add('词' + st.words, st.words + ' 个词语');
    if (st.phrases) add('短' + st.phrases, st.phrases + ' 个短语');
    if (st.grammar) add('法' + st.grammar, st.grammar + ' 条语法');
    if (st.patterns) add('句' + st.patterns, st.patterns + ' 个句型');
    if (st.exercises) add('练' + st.exercises, st.exercises + ' 个练习');
    if (st.questions) add('题' + st.questions, st.questions + ' 道理解题');
    if (st.quiz) add('测' + st.quiz, st.quiz + ' 道测验题');
    if (!parts.length) return '<span class="muted">空</span>';
    return '<span class="content-tags" title="' + esc(title.join(' · ')) + '">' +
      parts.join('') + '</span>';
  }

  function fmtEta(sec) {
    sec = Math.max(0, Math.round(Number(sec || 0)));
    if (!sec) return '';
    if (sec < 60) return sec + ' 秒';
    if (sec < 3600) return Math.round(sec / 60) + ' 分钟';
    return Math.floor(sec / 3600) + ' 小时 ' + Math.round(sec % 3600 / 60) + ' 分';
  }

  function jobActive(j) {
    return j && (j.status === 'running' || j.status === 'queued');
  }

  function jobStatusLabel(status) {
    return { queued: '排队中', running: '运行中', done: '已完成',
             failed: '失败', cancelled: '已取消',
             interrupted: '已中断' }[status] || status || '';
  }

  function jobStatusInfo(j) {
    var status = (j && j.status) || '';
    var active = status === 'queued' || status === 'running';
    var cancelling = !!(active && j && j.cancelRequested);
    var badgeClass = cancelling ? 'cancelling' : status || 'queued';
    return {
      label: cancelling ? '取消中' : jobStatusLabel(status),
      badgeClass: badgeClass,
      barStatus: cancelling ? 'cancelling' : status || 'queued',
      active: active
    };
  }

  function selectedUnits() {
    return $$('.unit-sel').filter(function (c) { return c.checked; })
      .map(function (c) { return c.value; });
  }

  function jobResultText(j) {
    var r = j.result || {};
    if (j.status === 'cancelled') return '已取消';
    if (j.status === 'interrupted') return j.error || '任务已中断';
    if (j.status === 'failed') return j.error || '未知错误';
    if (j.status !== 'done') return '';
    var text = '成功 ' + (r.ok || 0) + ' / ' + (r.total || j.total || 0) + ' 个单元';
    if (j.op === 'fix') text += '，' + (r.changed || 0) + ' 处变更';
    if (j.op === 'enrich') {
      var c = r.counts || {};
      text += '，纠错 ' + (r.fixed || 0) + ' 处，词 ' + (c.words || 0) +
        ' · 短语 ' + (c.phrases || 0) +
        ' · 题 ' + ((c.questions || 0) + (c.quiz || 0));
    }
    if (j.op === 'asr') {
      text += '，字幕 ' + (r.sentencesBefore || 0) + ' → ' + (r.sentencesAfter || 0) + ' 句';
      if (r.contentDeactivated) text += '，停用旧教材 ' + r.contentDeactivated + ' 个';
    }
    if (j.op === 'pipeline') {
      if (r.merged) text += '，合并 ' + r.merged + ' 句';
      if (r.contentDeactivated) text += '，停用旧教材 ' + r.contentDeactivated + ' 个';
      if (r.skipped) text += '，跳过失败阶段 ' + r.skipped + ' 个';
    }
    if (j.op === 'ads') {
      text += '，识别 ' + (r.detected || 0) + ' 段，剪掉 ' + fmtDur(r.removedSec || 0);
      if (r.skippedKinds) {
        text += '，按类型设置保留 ' + r.skippedKinds + ' 段';
      }
      if (Array.isArray(r.units)) {
        var stale = r.units.filter(function (u) {
          return (u.warnings || []).some(function (w) {
            return String(w).indexOf('摘要') >= 0;
          });
        }).length;
        if (stale) text += '；' + stale + ' 个单元的摘要待更新';
      }
    }
    if (r.failed) text += '；失败 ' + r.failed + ' 个' +
      (j.op === 'pipeline' ? '（见单元明细）' : '');
    if (r.aborted) text += '；' + r.aborted;
    return text;
  }

  function jobEventsHtml(j, innerOnly) {
    var ev = (j.events || []).slice(-8);
    if (!ev.length) return '';
    var body = ev.map(function (e) {
      var t = Math.round(Number(e.at || 0));
      var stage = e.stage ? (pipelineStageLabel(e.stage) || e.stage) : '';
      var pct = (e.pct === null || e.pct === undefined) ? NaN : Number(e.pct);
      return '<div class="je"><time>' + (t ? '+' + t + 's' : '—') + '</time>' +
        (stage ? '<b>' + esc(stage) + '</b>' : '') +
        (e.chunk ? '<i>' + esc(e.chunk) + '</i>' : '') +
        (isFinite(pct) ? '<em>' + Math.round(pct) + '%</em>' : '') +
        '<span>' + esc(e.detail || e.unit || '') + '</span></div>';
    }).join('');
    return innerOnly ? body : '<div class="job-events">' + body + '</div>';
  }

  function pipelineStageLabel(stage) {
    if (!stage) return '';
    if (stage === 'content') return '教材内容';
    var hit = (PIPELINE_STAGES || []).filter(function (x) { return x[0] === stage; })[0];
    return hit ? hit[1] : stage;
  }

  function jobErrorsHtml(j, open) {
    var r = j.result || {}, errors = [], warnings = [], summary = [];
    (r.warningSummary || []).forEach(function (x) {
      summary.push('警告分类：' + x.label + ' × ' + x.count);
    });
    (r.errors || []).forEach(function (x) {
      var stage = x.stageLabel || pipelineStageLabel(x.stage);
      errors.push((x.title || x.unitId || '单元') + '：' +
        (stage ? '[' + stage + '] ' : '') + (x.error || ''));
    });
    (r.units || []).forEach(function (u) {
      (u.warnings || []).forEach(function (w) {
        warnings.push((u.title || u.unitId || '单元') + '：' + String(w));
      });
    });
    if (!errors.length && !warnings.length && !summary.length) return '';
    var body = summary.concat(errors).map(function (x) {
      return '<span class="err">' + esc(x) + '</span>';
    }).concat(warnings.map(function (x) {
      return '<span class="warn">' + esc(x) + '</span>';
    })).join('<br>');
    return '<details class="job-errors" data-detail-key="errors"' + (open ? ' open' : '') +
      '><summary>错误 / 警告明细（' + (errors.length + warnings.length + summary.length) + '）</summary>' +
      '<div>' + body + '</div></details>';
  }

  function jobUnitsHtml(j, open) {
    if (j.op !== 'pipeline') return '';
    var r = j.result || {}, items = [];
    (r.units || []).forEach(function (u) {
      var stages = (u.stages || []).map(function (s) {
        return pipelineStageLabel(s.stage);
      }).filter(Boolean);
      var note = u.recovered
        ? '（已跳过阶段：' + pipelineStageLabel(u.skippedStage) + '）' : '';
      var words = (u.stats || {}).words || {};
      var recall = words.generated
        ? '（词条 ' + words.kept + '/' + words.generated + '）' : '';
      items.push((u.recovered ? '△ ' : '✓ ') + (u.title || u.unitId || '单元') + '：成功' +
        (stages.length ? '（已完成：' + stages.join('、') + '）' : '') + recall + note);
    });
    (r.errors || []).forEach(function (x) {
      if (!x.unitId) return;
      var stage = x.stageLabel || pipelineStageLabel(x.stage);
      items.push('✗ ' + (x.title || x.unitId || '单元') + '：失败' +
        (stage ? '（' + stage + '）' : '') + '：' + (x.error || ''));
    });
    if (!items.length) return '';
    return '<details class="job-errors" data-detail-key="units"' + (open ? ' open' : '') +
      '><summary>单元明细（成功 ' + (r.ok || 0) + ' · 失败 ' + (r.failed || 0) + '）</summary>' +
      '<div>' + items.map(function (x) { return esc(x); }).join('<br>') + '</div></details>';
  }

  function jobChip(label, value) {
    return '<span class="job-chip"><em>' + esc(label) + '</em>' + esc(value) + '</span>';
  }

  function jobMetaHtml(j) {
    var info = jobStatusInfo(j), parts = [];
    parts.push(jobChip('进度', (j.done || 0) + ' / ' + (j.total || 0)));
    if (j.current) parts.push(jobChip('当前', j.current));
    if (j.detail) parts.push(jobChip('阶段', j.detail));
    if (j.meta && j.meta.model) parts.push(jobChip('模型', j.meta.model));
    if (info.active && j.etaSec) parts.push(jobChip('剩余', fmtEta(j.etaSec)));
    if (!info.active) {
      var elapsed = fmtEta(j.elapsedSec);
      if (elapsed) parts.push(jobChip('用时', elapsed));
      var ts = Number(j.finishedAt || j.createdAt || 0);
      if (ts) parts.push(jobChip('完成于', fmtDate(new Date(ts * 1000).toISOString())));
    }
    return parts.join('');
  }

  function jobCard(j, openMap) {
    openMap = openMap || {};
    var key = j.id || '';
    var pct = Math.max(0, Math.min(100, Number(j.percent || 0)));
    var info = jobStatusInfo(j);
    var result = jobResultText(j);
    return '<article class="job-card ' + esc(j.status || '') + '" data-job-id="' + esc(key) + '">' +
      '<div class="job-head"><b>' + esc(j.name || j.op) + '</b>' +
      '<span class="badge ' + info.badgeClass + '">' +
      (info.active ? '<i class="spinner sm"></i>' : '<i class="status-dot"></i>') +
      esc(info.label) + (info.active ? ' ' + pct.toFixed(0) + '%' : '') + '</span></div>' +
      '<div class="progress tall" data-status="' + esc(info.barStatus) +
      '" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' +
      pct.toFixed(0) + '"><span style="width:' + pct + '%"></span></div>' +
      '<div class="job-meta">' + jobMetaHtml(j) + '</div>' +
      (result ? '<div class="job-result" data-status="' + esc(j.status || '') +
        '">' + esc(result) + '</div>' : '') +
      jobEventsHtml(j) + jobUnitsHtml(j, openMap[key + '|units']) +
      jobErrorsHtml(j, openMap[key + '|errors']) +
      '<div class="job-foot">' +
      (j.seriesId ? '<button class="btn sm ghost" data-job-series="' +
        esc(j.seriesId) + '">打开系列</button>' : '') +
      (info.active ? '<button class="btn sm danger" data-cancel="' +
        esc(j.id) + '"' + (j.cancelRequested ? ' disabled' : '') + '>取消任务</button>' : '') +
      '</div></article>';
  }

  async function api(path, opts) {
    opts = opts || {};
    var headers = Object.assign({}, opts.headers || {});
    if (opts.body && typeof opts.body === 'string') headers['Content-Type'] = 'application/json';
    var r = await fetch(path, Object.assign({}, opts, { headers: headers }));
    var data = {};
    try { data = await r.json(); } catch (e) { data = {}; }
    if (!r.ok) {
      var msg = (data.error && data.error.message) || data.message || ('HTTP ' + r.status);
      throw new Error(msg);
    }
    return data;
  }

  function upload(file, onProgress) {
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/v1/upload');
      xhr.setRequestHeader('X-File-Name', encodeURIComponent(file.name));
      if (xhr.upload && onProgress) {
        xhr.upload.onprogress = function (e) {
          if (e.lengthComputable) onProgress(e.loaded / e.total);
        };
      }
      xhr.onload = function () {
        var data = {};
        try { data = JSON.parse(xhr.responseText || '{}'); } catch (e) { data = {}; }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error((data.error && data.error.message) || data.message || ('HTTP ' + xhr.status)));
      };
      xhr.onerror = function () { reject(new Error('上传失败')); };
      xhr.send(file);
    });
  }

  function pickFiles(accept, multiple) {
    return new Promise(function (resolve) {
      var input = document.createElement('input');
      input.type = 'file';
      input.accept = accept || '';
      input.multiple = !!multiple;
      input.style.display = 'none';
      document.body.appendChild(input);
      input.addEventListener('change', function () {
        var files = Array.prototype.slice.call(input.files || []);
        input.remove();
        resolve(files);
      });
      input.addEventListener('cancel', function () { input.remove(); resolve([]); });
      input.click();
    });
  }

  function toast(msg, bad) {
    var el = $('#toast');
    el.textContent = msg;
    el.className = 'toast' + (bad ? ' bad' : '');
    el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.hidden = true; }, 3600);
  }

  function busy(on, text) {
    S.busy += on ? 1 : -1;
    if (S.busy < 0) S.busy = 0;
    $('#busy').hidden = S.busy === 0;
    if (text) $('#busy-text').textContent = text;
  }

  async function withBusy(text, fn) {
    busy(true, text);
    try { return await fn(); }
    catch (e) { toast(e.message || String(e), true); throw e; }
    finally { busy(false); }
  }

  function setServer(ok, text) {
    var el = $('#server-state');
    el.textContent = text;
    el.className = 'pill' + (ok ? '' : ' bad');
  }

  function navigate(hash) {
    if (location.hash === hash) route();
    else location.hash = hash;
  }

  async function loadLibrary() {
    try {
      var lib = await api('/api/v1/library');
      S.lib = lib;
      setServer(true, '在线 · rev ' + (lib.revision || '').slice(0, 8));
      return lib;
    } catch (e) {
      setServer(false, '连接失败');
      throw e;
    }
  }

  function aiModel() {
    var sel = $('#ai-model-sel');
    if (sel && sel.value) return sel.value;
    return (S.ai && S.ai.model) || DEFAULT_MODEL;
  }

  /* 服务端若还是旧版本，接口不会返回 providers；这里用内置元数据兜底，
     让下拉仍能看到两个服务商，切换时再明确提示需要重启。 */
  var BUILTIN_PROVIDERS = {
    'ark-plan': { label: '火山方舟 Agent Plan',
                  baseUrl: 'https://ark.cn-beijing.volces.com/api/plan/v3',
                  models: ['deepseek-v4.1-flash', 'deepseek-v4.1-flash-economy'] },
    local: { label: '本地网关', baseUrl: 'http://192.168.31.38:8787',
             models: ['hy4flash-free', 'deepseek-v4.1-flash', 'deepseek-v4-pro'] }
  };

  function aiProviders() {
    var fromServer = (S.ai && S.ai.providers) || {};
    var out = {};
    Object.keys(BUILTIN_PROVIDERS).forEach(function (id) {
      var base = BUILTIN_PROVIDERS[id];
      var extra = fromServer[id] || {};
      out[id] = {
        label: extra.label || base.label,
        baseUrl: extra.baseUrl || base.baseUrl,
        apiKey: extra.apiKey || '',
        models: (extra.models && extra.models.length) ? extra.models : base.models
      };
    });
    Object.keys(fromServer).forEach(function (id) {
      if (!out[id]) out[id] = fromServer[id];
    });
    return out;
  }

  function aiConfigOutdated() {
    return !!S.ai && !S.ai.providers;
  }

  function aiProvider() {
    var sel = $('#ai-provider-sel');
    if (sel && sel.value) return sel.value;
    return (S.ai && S.ai.provider) || DEFAULT_PROVIDER;
  }

  function aiProviderLabel(id) {
    var p = aiProviders()[id];
    return (p && p.label) || id;
  }

  function aiModelChoices() {
    var out = [];
    function add(v) {
      v = String(v || '').trim();
      if (v && out.indexOf(v) < 0) out.push(v);
    }
    var profile = aiProviders()[aiProvider()] || {};
    var allowed = profile.models || [];
    allowed.forEach(add);
    var current = (S.ai && S.ai.model) || '';
    if (current && (!allowed.length || allowed.indexOf(current) >= 0)) add(current);
    // 探测结果只放行属于当前服务商的模型，避免本地网关下拉混入火山 eco 模型。
    (S.aiModels || []).forEach(function (m) {
      if (!allowed.length || allowed.indexOf(m) >= 0) add(m);
    });
    if (!out.length) add(DEFAULT_MODEL);
    return out;
  }

  function adsKinds() {
    var raw = S.ai && S.ai.adsKinds;
    var all = ADS_KINDS.map(function (k) { return k.id; });
    if (!Array.isArray(raw) || !raw.length) return all;
    var picked = all.filter(function (id) { return raw.indexOf(id) >= 0; });
    return picked.length ? picked : all;
  }

  function adsKindLabel(id) {
    var found = ADS_KINDS.filter(function (k) { return k.id === id; })[0];
    return found ? found.label : id;
  }

  function adsKindsText() {
    var picked = adsKinds();
    if (picked.length === ADS_KINDS.length) return '全部类型';
    return picked.map(adsKindLabel).join('、');
  }

  function updateAdsKindBadge() {
    var el = $('#ads-kind-badge');
    if (!el) return;
    el.textContent = adsKinds().length === ADS_KINDS.length
      ? '全部' : adsKinds().length + ' 类';
  }

  async function loadAiConfig(force) {
    if (S.ai && !force) return S.ai;
    try {
      S.ai = await api('/api/v1/ai/config');
    } catch (e) {
      S.ai = S.ai || { model: DEFAULT_MODEL };
    }
    return S.ai;
  }

  async function loadAiModels(force) {
    try {
      var r = await api('/api/v1/ai/models' + (force ? '?force=1' : ''));
      S.aiModels = r.models || [];
      if (!S.ai) S.ai = { model: r.configured || r.default || DEFAULT_MODEL };
    } catch (e) {
      S.aiModels = S.aiModels || [];
    }
    return S.aiModels;
  }

  function fillAiModelSelect() {
    var psel = $('#ai-provider-sel');
    if (psel) {
      var ids = Object.keys(aiProviders());
      if (!ids.length) ids = [DEFAULT_PROVIDER];
      var pcur = aiProvider();
      psel.innerHTML = ids.map(function (id) {
        return '<option value="' + esc(id) + '"' + (id === pcur ? ' selected' : '') + '>' +
          esc(aiProviderLabel(id)) + '</option>';
      }).join('');
    }
    var tierSel = $('#ai-tier-sel');
    if (tierSel) tierSel.value = (S.ai && S.ai.chunkTier) || '80k';
    var ctxInput = $('#ai-context-chars');
    if (ctxInput) ctxInput.value = (S.ai && S.ai.contextChars) || 80000;

    var sel = $('#ai-model-sel');
    if (!sel) return;
    var current = (S.ai && S.ai.model) || DEFAULT_MODEL;
    var choices = aiModelChoices();
    if (!choices.length) choices = [current];
    if (choices.indexOf(current) < 0) current = choices[0];
    sel.innerHTML = choices.map(function (m) {
      return '<option value="' + esc(m) + '"' + (m === current ? ' selected' : '') + '>' +
        esc(m) + '</option>';
    }).join('');
    var hint = $('#ai-model-hint');
    if (hint) {
      var profile = aiProviders()[aiProvider()] || {};
      hint.textContent = '用于生成教材 / AI 纠错 / 去广告 · ' + aiProviderLabel(aiProvider()) +
        ' · ' + profile.baseUrl + (S.aiModels && S.aiModels.length
          ? ' · 服务返回 ' + S.aiModels.length + ' 个模型' : '') +
        (aiConfigOutdated() ? ' · 资源中心是旧版本，请重启后再切换服务商' : '');
    }
  }

  async function saveAiProvider() {
    var sel = $('#ai-provider-sel');
    if (!sel) return;
    var id = sel.value;
    var previous = (S.ai && S.ai.provider) || 'local';
    if (aiConfigOutdated()) {
      sel.value = previous;
      toast('资源中心仍在用旧配置，请重启服务后再切换服务商', true);
      return;
    }
    try {
      S.ai = await api('/api/v1/ai/config', {
        method: 'POST', body: JSON.stringify({ provider: id })
      });
      S.aiModels = [];
      try { await loadAiModels(true); } catch (e) { /* 服务商不提供模型列表时不影响使用 */ }
      fillAiModelSelect();
      toast('AI 服务商已切换到 ' + aiProviderLabel(id));
    } catch (e) {
      sel.value = previous;
      toast(e.message || String(e), true);
    }
  }

  async function saveAiModel() {
    var sel = $('#ai-model-sel');
    if (!sel) return;
    var name = sel.value.trim();
    if (!name) return;
    try {
      S.ai = await api('/api/v1/ai/config', {
        method: 'POST', body: JSON.stringify({ model: name })
      });
      toast('AI 模型已设为 ' + name + '（' + aiProviderLabel(aiProvider()) + '）');
    } catch (e) {
      toast(e.message || String(e), true);
    }
  }

  async function saveAiTuning() {
    var tierSel = $('#ai-tier-sel');
    var ctxInput = $('#ai-context-chars');
    if (!tierSel || !ctxInput) return;
    var tier = tierSel.value === '40k' ? '40k' : '80k';
    var contextChars = Math.max(0, parseInt(ctxInput.value, 10) || 0);
    try {
      S.ai = await api('/api/v1/ai/config', {
        method: 'POST', body: JSON.stringify({ chunkTier: tier, contextChars: contextChars })
      });
      toast('AI 分批 ' + tier + ' · 上下文 ' + contextChars + ' 字符/侧');
    } catch (e) {
      toast(e.message || String(e), true);
    }
  }

  async function adsKindsModal() {
    await loadAiConfig();
    var picked = adsKinds();
    var root = showModal(
      '<div class="modal-head"><h2>去广告类型</h2>' +
      '<button class="btn ghost" data-close="1">关闭</button></div>' +
      '<div class="modal-body">' +
      '<div class="hint">全课去广告和单集预览都按这里的勾选执行。<b>默认六类全选</b>，' +
      '包括推广自家 Coffee Break English 课程、视频版、速查表这类频道自我推广。</div>' +
      '<div class="ads-kind-list">' + ADS_KINDS.map(function (k) {
        return '<label class="ad-kind">' +
          '<input type="checkbox" data-kind="' + k.id + '"' +
          (picked.indexOf(k.id) >= 0 ? ' checked' : '') + '>' +
          '<span><b>' + esc(k.label) + '</b><small>' + esc(k.hint) + '</small></span>' +
          '</label>';
      }).join('') + '</div>' +
      '<div class="hint mt">识别只看字幕文本：字幕里没有的广告（纯音乐、无字幕口播）不会处理；' +
      '广告句和课程句混在同一行时，会整行剪掉。</div>' +
      '</div><div class="modal-foot">' +
      '<button class="btn ghost" id="ads-kind-all">全选</button>' +
      '<button class="btn ghost" data-close="1">取消</button>' +
      '<button class="btn primary" id="ads-kind-save">保存</button></div>');

    $('#ads-kind-all', root).onclick = function () {
      $$('input[data-kind]', root).forEach(function (box) { box.checked = true; });
    };
    $('#ads-kind-save', root).onclick = async function () {
      var chosen = $$('input[data-kind]', root)
        .filter(function (box) { return box.checked; })
        .map(function (box) { return box.dataset.kind; });
      if (!chosen.length) { toast('至少选一种广告类型', true); return; }
      try {
        S.ai = await api('/api/v1/ai/config', {
          method: 'POST', body: JSON.stringify({ adsKinds: chosen })
        });
        $('#modal-root').innerHTML = '';
        updateAdsKindBadge();
        toast('去广告类型已保存：' + adsKindsText());
      } catch (e) {
        toast(e.message || String(e), true);
      }
    };
  }

  function statsHtml(lib) {
    var units = (lib.series || []).reduce(function (a, s) { return a + (s.units || 0); }, 0);
    var dur = (lib.series || []).reduce(function (a, s) { return a + (s.duration || 0); }, 0);
    var size = (lib.series || []).reduce(function (a, s) { return a + (s.size || 0); }, 0);
    return '<div class="stats">' +
      '<div class="stat"><b>' + (lib.series || []).length + '</b><span>系列</span></div>' +
      '<div class="stat"><b>' + units + '</b><span>单元</span></div>' +
      '<div class="stat"><b>' + fmtDur(dur) + '</b><span>总时长</span></div>' +
      '<div class="stat"><b>' + fmtSize(size) + '</b><span>占用</span></div>' +
      '</div>';
  }

  function renderLibrary() {
    var lib = S.lib || { series: [] };
    var cards = (lib.series || []).map(function (s) {
      var cover = s.cover
        ? (s.cover.indexOf('http') === 0 ? s.cover : '/library/' + encodeURIComponent(s.id) + '/' + s.cover)
        : '';
      return '<article class="card">' +
        '<div class="card-cover">' + (cover ? '<img src="' + esc(cover) + '" alt="">' : esc((s.title || '?').slice(0, 1))) + '</div>' +
        '<h3><button class="btn link" data-open="' + esc(s.id) + '">' + esc(s.title) + '</button></h3>' +
        (s.subtitle ? '<div class="sub">' + esc(s.subtitle) + '</div>' : '') +
        '<div class="card-meta">' + badge(s.mediaKind) + deliveryBadge(s.delivery) +
        '<span class="badge">' + (s.units || 0) + ' 单元</span>' +
        '<span class="badge">' + (s.sentenceCount || 0) + ' 句</span>' +
        /* 来源：本机「添加课程」与导入/资源站系列必须能一眼分开 */
        '<span class="badge src-' + esc(s.origin || 'library') + '">' +
        (s.origin === 'ingest' ? '添加课程' : esc(s.sourceText || '导入')) + '</span></div>' +
        '<div class="card-foot"><span>' + fmtDur(s.duration) + ' · ' + fmtSize(s.size) + '</span>' +
        '<span>' + esc(fmtDate(s.updatedAt)) + '</span></div>' +
        '</article>';
    }).join('');

    $('#view').innerHTML =
      '<section class="hero"><div><h1>资源库</h1>' +
      '<p>音频、视频、字幕与精读内容都在这里；局域网内所有客户端读同一份。</p></div>' +
      statsHtml(lib) + '</section>' +
      '<div class="section-head"><h2>全部系列</h2><div class="actions">' +
      '<span class="muted">拖入一组音频会自动配对同名 .lrc / .srt / .vtt</span></div></div>' +
      (cards ? '<div class="grid">' + cards + '</div>'
        : '<div class="empty"><b>还没有系列</b>新建一个，或把一组音频/视频拖进来。</div>');

    $$('[data-open]').forEach(function (b) {
      b.onclick = function () { navigate('#/s/' + b.dataset.open); };
    });
  }

  async function openSeries(sid, silent) {
    if (!silent) busy(true, '读取系列…');
    try {
      var s = await api('/api/v1/series/' + encodeURIComponent(sid));
      S.series = s;
      S.unit = null;
      S.packs = [];
      renderSeries();
      return s;
    } finally {
      if (!silent) busy(false);
    }
  }

  function renderSeries() {
    var s = S.series;
    if (!s) { navigate('#/'); return; }
    var rows = (s.units || []).map(function (u, i) {
      return '<tr>' +
        '<td><input type="checkbox" class="unit-sel" value="' + esc(u.id) + '" aria-label="选择 ' + esc(u.title) + '"></td>' +
        '<td class="num">' + (i + 1) + '</td>' +
        '<td><button class="btn link" data-act="unit" data-uid="' + esc(u.id) + '">' + esc(u.title) + '</button></td>' +
        '<td>' + badge(u.mediaKind) + '</td>' +
        '<td>' + fmtDur(u.duration) + '</td>' +
        '<td>' + (u.sentenceCount || 0) + '</td>' +
        '<td>' + contentBadges(u) + '</td>' +
        '<td>' + ((u.audio || []).length) + '</td>' +
        '<td class="actions">' +
        '<button class="btn sm" data-act="studio" data-uid="' + esc(u.id) + '">编辑（Studio）</button>' +
        '<button class="btn sm" data-act="enrich" data-uid="' + esc(u.id) + '" title="选择生成阶段">生成教材</button>' +
        '<button class="btn sm danger" data-act="del-unit" data-uid="' + esc(u.id) + '">删除</button>' +
        '</td></tr>';
    }).join('');

    $('#view').innerHTML =
      '<div class="crumbs"><a href="#/">资源库</a><span>/</span><span>' + esc(s.title) + '</span></div>' +
      '<section class="series-head"><div><h1>' + esc(s.title) + ' <button class="btn sm ghost" data-act="edit-series">改名</button></h1>' +
      (s.subtitle ? '<div class="sub">' + esc(s.subtitle) + '</div>' : '') +
      '<div class="card-meta mt">' + badge(s.mediaKind) + deliveryBadge(s.delivery) +
      '<span class="badge">' + (s.units || []).length + ' 单元</span>' +
      '<span class="badge">' + (s.units || []).reduce(function (a, u) { return a + (u.sentenceCount || 0); }, 0) + ' 句</span>' +
      '<span class="badge">' + (s.units || []).filter(function (u) { return u.hasContent; }).length +
      ' 个有内容</span>' +
      '<span class="badge">rev ' + esc((s.rev || '').slice(0, 8)) + '</span></div></div>' +
      '<div class="series-actions">' +
      '<button class="btn" data-act="add-files">添加音视频</button>' +
      '<a class="btn ghost" href="/api/v1/course/' + encodeURIComponent(s.id) + '.json" target="_blank">course.json</a>' +
      '<a class="btn ghost" href="/api/v1/export/' + encodeURIComponent(s.id) + '.zip">导出 zip</a>' +
      '<button class="btn" data-act="batch-enrich">生成教材</button>' +
      '<button class="btn" data-act="batch-ads">全课去广告</button>' +
      '<button class="btn ghost" data-act="studio">在 Studio 打开…</button>' +
      '<button class="btn ghost" data-act="series-jobs">本课程任务</button>' +
      '<button class="btn danger" data-act="del-series">删除系列</button>' +
      '</div></section>' +
      '<div class="ai-strip">' +
      '<span class="ai-label">AI 服务商</span>' +
      '<select id="ai-provider-sel" class="sel sel-provider" aria-label="AI 服务商"></select>' +
      '<span class="ai-label">模型</span>' +
      '<select id="ai-model-sel" class="sel" aria-label="AI 模型"></select>' +
      '<button class="btn sm ghost" data-act="ai-reload">刷新模型</button>' +
      '<span class="ai-label">分批</span>' +
      '<select id="ai-tier-sel" class="sel" aria-label="分批档位" style="min-width:120px">' +
      '<option value="80k">80K 默认</option><option value="40k">40K 更稳</option></select>' +
      '<span class="ai-label">上下文</span>' +
      '<input id="ai-context-chars" class="ai-num" type="number" min="0" step="1000" aria-label="上下文字符数">' +
      '<span class="hint">字符 / 侧</span>' +
      '<button class="btn sm ghost" data-act="ads-kinds" title="设置要去掉的广告类型">' +
      '广告类型<span class="badge" id="ads-kind-badge">全部</span></button>' +
      '<span class="hint" id="ai-model-hint"></span>' +
      '</div>' +
      '<div class="section-head"><h2>单元</h2><div class="actions">' +
      '<span class="muted">同名音频/视频会合成一个单元；字幕自动挂到主音轨。</span></div></div>' +
      (rows ? '<div class="table-wrap"><table><thead><tr><th><input type="checkbox" id="sel-all-units" title="全选"></th><th class="num">#</th><th>标题</th><th>类型</th><th>时长</th><th>句数</th><th>内容</th><th>轨道</th><th></th></tr></thead><tbody>' + rows + '</tbody></table></div>'
        : '<div class="empty"><b>这个系列还没有单元</b>点「添加音视频」，一次选一组文件。</div>');

    $$('[data-act]', $('#view')).forEach(function (el) {
      el.onclick = function () { seriesAction(el.dataset.act, el.dataset.uid, el.dataset.mode); };
    });
    var selAll = $('#sel-all-units');
    if (selAll) selAll.onchange = function () {
      $$('.unit-sel').forEach(function (c) { c.checked = selAll.checked; });
    };
    var modelSel = $('#ai-model-sel');
    if (modelSel) modelSel.onchange = saveAiModel;
    var providerSel = $('#ai-provider-sel');
    if (providerSel) providerSel.onchange = saveAiProvider;
    var tierSel = $('#ai-tier-sel');
    if (tierSel) tierSel.onchange = saveAiTuning;
    var ctxInput = $('#ai-context-chars');
    if (ctxInput) ctxInput.onchange = saveAiTuning;
    fillAiModelSelect();
    updateAdsKindBadge();
    if (!S.ai || !(S.aiModels || []).length) {
      Promise.all([loadAiConfig(), loadAiModels()])
        .then(function () { fillAiModelSelect(); updateAdsKindBadge(); })
        .catch(function () { /* 模型列表读不到时不阻塞页面 */ });
    }
  }

  function openStudioPicker(s) {
    var units = s.units || [];
    if (!units.length) {
      window.open('/studio/', '_blank');
      return;
    }
    if (units.length === 1) {
      window.open('/studio/?sid=' + encodeURIComponent(s.id) +
        '&uid=' + encodeURIComponent(units[0].id), '_blank');
      return;
    }
    var root = showModal(
      '<div class="modal-head"><h2>选择 Studio 素材</h2>' +
      '<button class="btn ghost" data-close="1">关闭</button></div>' +
      '<div class="modal-body">' +
      '<div class="hint">Studio 一次编辑一个音视频；这里列出全课单元，选一个打开。</div>' +
      '<div class="field mt"><input id="studio-search" placeholder="搜索单元标题 / 编号"></div>' +
      '<div class="studio-picker" id="studio-list"></div></div>');
    var search = $('#studio-search', root);
    var list = $('#studio-list', root);
    function openUnit(uid) {
      $('#modal-root').innerHTML = '';
      window.open('/studio/?sid=' + encodeURIComponent(s.id) +
        '&uid=' + encodeURIComponent(uid), '_blank');
    }
    function render(q) {
      q = String(q || '').trim().toLowerCase();
      var hits = units.map(function (u, i) { return { u: u, i: i }; })
        .filter(function (x) {
          return !q || String(x.u.title || '').toLowerCase().indexOf(q) >= 0 ||
            String(x.i + 1) === q || String(x.u.id || '').toLowerCase().indexOf(q) >= 0;
        });
      list.innerHTML = hits.length ? hits.map(function (x) {
        var u = x.u;
        return '<button class="studio-item" data-uid="' + esc(u.id) + '">' +
          '<span class="studio-idx">' + (x.i + 1) + '</span>' +
          '<span class="studio-main"><b>' + esc(u.title || u.id) + '</b>' +
          '<span class="studio-meta">' + fmtDur(u.duration) + ' · ' +
          (u.sentenceCount || 0) + ' 句</span></span>' +
          contentBadges(u) + '</button>';
      }).join('') : '<div class="empty">没有匹配的单元</div>';
      $$('[data-uid]', list).forEach(function (el) {
        el.onclick = function () { openUnit(el.dataset.uid); };
      });
    }
    search.oninput = function () { render(search.value); };
    render('');
  }

  async function seriesAction(act, uid, mode) {
    var s = S.series;
    if (!s) return;
    if (act === 'unit') {
      navigate('#/s/' + s.id + '/u/' + uid);
      return;
    }
    if (act === 'edit-series') {
      var title = prompt('系列标题', s.title);
      if (!title || title === s.title) return;
      await withBusy('保存…', function () {
        return api('/api/v1/series/' + encodeURIComponent(s.id), {
          method: 'PATCH', body: JSON.stringify({ title: title })
        });
      });
      await openSeries(s.id);
      toast('已改名');
      return;
    }
    if (act === 'del-series') {
      if (!confirm('删除「' + s.title + '」？会移到回收站。')) return;
      await withBusy('删除…', function () {
        return api('/api/v1/series/' + encodeURIComponent(s.id), { method: 'DELETE' });
      });
      toast('已删除');
      navigate('#/');
      return;
    }
    if (act === 'studio') {
      if (uid) {
        window.open('/studio/?sid=' + encodeURIComponent(s.id) + '&uid=' + encodeURIComponent(uid), '_blank');
      } else {
        openStudioPicker(s);
      }
      return;
    }
    if (act === 'series-jobs') {
      navigate('#/jobs?sid=' + encodeURIComponent(s.id));
      return;
    }
    if (act === 'add-files') {
      var files = await pickFiles('audio/*,video/*,.mp3,.m4a,.wav,.flac,.ogg,.opus,.aac,.wma,.mp4,.mkv,.mov,.webm,.m4v,.lrc,.srt,.vtt', true);
      if (!files.length) return;
      await withBusy('上传 ' + files.length + ' 个文件…', async function () {
        var ids = [];
        for (var i = 0; i < files.length; i++) {
          var up = await upload(files[i]);
          ids.push(up.fileId);
        }
        await api('/api/v1/series/' + encodeURIComponent(s.id) + '/units', {
          method: 'POST', body: JSON.stringify({ files: ids })
        });
      });
      await openSeries(s.id);
      toast('已添加 ' + files.length + ' 个文件');
      return;
    }
    if (act === 'fix') {
      await startBatch(s.id, 'fix', mode || 'rules', [uid]);
      return;
    }
    if (act === 'enrich') {
      await startBatch(s.id, 'pipeline', 'rules', [uid], { uid: uid });
      return;
    }
    if (act === 'translate') {
      await startBatch(s.id, 'enrich', 'rules', [uid],
        { parts: ['zh'], fix: false, skipPick: true, label: '生成译文' });
      return;
    }
    if (act === 'batch-enrich') {
      await startBatch(s.id, 'pipeline', 'rules', selectedUnits());
      return;
    }
    if (act === 'batch-ads') {
      await startBatch(s.id, 'ads', 'rules', selectedUnits());
      return;
    }
    if (act === 'ads') {
      await adsUnit(s.id, uid);
      return;
    }
    if (act === 'ai-reload') {
      await loadAiConfig(true);
      await loadAiModels(true);
      fillAiModelSelect();
      updateAdsKindBadge();
      toast('模型列表已刷新');
      return;
    }
    if (act === 'ads-kinds') {
      await adsKindsModal();
      return;
    }
    if (act === 'del-unit') {
      if (!confirm('删除这个单元？媒体文件也会一起清理。')) return;
      await withBusy('删除单元…', function () {
        return api('/api/v1/series/' + encodeURIComponent(s.id) + '/units/' + encodeURIComponent(uid), { method: 'DELETE' });
      });
      await openSeries(s.id);
      toast('已删除单元');
    }
  }

  async function fixUnit(sid, uid, mode) {
    var labels = { rules: '规则纠错', ai: 'AI 纠错', both: '规则 + AI 纠错' };
    var wasOpen = !!(S.unit && S.unit.id === uid);
    var r = await withBusy(labels[mode] || '纠错中…', function () {
      return api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid) +
        '/subtitles/main/fix', { method: 'POST',
          body: JSON.stringify({ mode: mode, apply: true, model: aiModel() }) });
    });
    toast((labels[mode] || '纠错') + '完成：' + r.before + ' → ' + r.after + ' 句' +
      (r.changed ? '，' + r.changed + ' 处变更' : ''));
    await openSeries(sid, true);
    if (wasOpen) await openUnit(sid, uid, true);
  }

  var ENRICH_PARTS = ['zh', 'words', 'phrases', 'grammar', 'questions', 'quiz', 'summary'];

  var PIPELINE_STAGES = [
    ['asr', '重新识别字幕', '本机 Whisper 重识别，并保存原始 ASR 版本'],
    ['fix', '语义级纠错', '清洗英文、修正拼写，不改变句数和时间戳'],
    ['merge', '智能合并同句', '把被 ASR 拆开的同句合并成新字幕版本'],
    ['chapters', '生成章节', '按话题把整课划成约 5 分钟的大章并命名，供章节循环使用'],
    ['zh', '逐句中文译文', '写回主字幕的中文译文'],
    ['words', '重点词', '生成本课重点词汇'],
    ['phrases', '短语', '生成常用短语与用法'],
    ['grammar', '语法', '生成本课语法讲解'],
    ['questions', '理解题', '生成阅读理解题'],
    ['quiz', '测验', '生成课堂测验'],
    ['summary', '摘要 / 讲解', '生成课程摘要与讲解']
  ];

  async function pickPipelineOptions(sid, uid, initialUnitIds) {
    await loadAiConfig();
    var env = null;
    try { env = await api('/studio-api/env', { method: 'POST', body: '{}' }); } catch (e) { /* 用内置模型清单兜底 */ }
    var models = (env && env.models) || [];
    if (!models.length) {
      models = ['small.en', 'base.en', 'medium.en', 'tiny.en', 'large-v3'].map(function (name) {
        return { name: name, cached: false };
      });
    }
    var picked = (initialUnitIds || []).filter(Boolean);
    var defaultScope = uid ? 'current' : (picked.length ? 'selected' : 'all');
    var scopeOptions = '';
    if (uid) scopeOptions += '<option value="current">当前单元</option>';
    if (picked.length) scopeOptions += '<option value="selected">选中 ' + picked.length + ' 个单元</option>';
    scopeOptions += '<option value="all">全课</option>';
    var root = showModal(
      '<div class="modal-head"><h2>生成教材</h2>' +
      '<button class="btn ghost" data-close="1">取消</button></div>' +
      '<div class="modal-body">' +
      '<div class="row"><div class="field"><label>处理范围</label><select id="pipe-scope">' + scopeOptions + '</select></div>' +
      '<div class="field"><label>AI 模型</label><input value="' + esc(aiModel()) + '" readonly>' +
      '<div class="hint">在课程页顶部的 AI 模型选择器中修改。</div></div></div>' +
      '<details class="pipeline-asr">' +
      '<summary><b>ASR 设置</b><span class="hint">默认 Whisper large-v3；仅勾选「重新识别字幕」时生效</span></summary>' +
      '<p class="hint">英文课推荐 Whisper large-v3：u001/u061 实测文本与时间戳都明显优于本机 FunASR。FunASR 保留为可选引擎，在本机运行、不消耗 AI 请求。</p>' +
      '<div class="row"><div class="field"><label>识别引擎</label><select id="pipe-asr-backend">' +
      '<option value="whisper">Whisper large-v3（推荐）</option>' +
      '<option value="funasr">FunASR（可选 · 话者分离）</option></select></div>' +
      '<div class="field"><label>识别模型</label><select id="pipe-asr-model"></select>' +
      '<div class="hint">Whisper 可选已缓存模型；切到 FunASR 后可改 paraformer-en / sensevoice / zh。</div></div></div>' +
      '<div class="row"><div class="field"><label>语言</label><select id="pipe-asr-lang">' +
      '<option value="">自动检测</option><option value="en" selected>英语 en</option>' +
      '<option value="zh">中文 zh</option><option value="ja">日语 ja</option>' +
      '<option value="ko">韩语 ko</option><option value="fr">法语 fr</option>' +
      '<option value="de">德语 de</option><option value="es">西班牙语 es</option>' +
      '<option value="it">意大利语 it</option><option value="pt">葡萄牙语 pt</option>' +
      '<option value="ru">俄语 ru</option></select></div>' +
      '<div class="field"><label>CPU 线程</label><input id="pipe-asr-threads" type="number" min="0" max="64" value="8">' +
      '<div class="hint">0 = 自动；本机实测 8 线程较快。</div></div></div>' +
      '<div id="pipe-asr-whisper-opts">' +
      '<div class="row"><div class="field"><label>搜索模式</label><select id="pipe-asr-beam">' +
      '<option value="5">beam 5 · 质量优先</option>' +
      '<option value="1">beam 1 · 速度优先</option></select></div>' +
      '<div class="field"><label>提示</label><div class="hint">' +
      '参数只影响识别层，句界精修仍由词级切句与能量对齐完成。</div></div></div>' +
      '<div class="row"><div class="field"><label>VAD 最短静音 (ms)</label>' +
      '<input id="pipe-asr-vad-silence" type="number" min="0" max="10000" step="50" value="2000">' +
      '<div class="hint">停顿超过该值才断句；语速快、句间停顿短可降到 500–1000。</div></div>' +
      '<div class="field"><label>VAD 语音填充 (ms)</label>' +
      '<input id="pipe-asr-vad-pad" type="number" min="0" max="2000" step="50" value="400">' +
      '<div class="hint">每段语音前后保留的余量，避免吃掉首尾音。</div></div></div>' +
      '<div class="row"><div class="field"><label>log_prob 阈值</label>' +
      '<input id="pipe-asr-logprob" type="text" inputmode="decimal" value="-0.9">' +
      '<div class="hint">越接近 0 越严格；留空 = Whisper 默认 -1.0。</div></div>' +
      '<div class="field"><label>提示</label><div class="hint">' +
      '参数只影响识别层，句界精修仍由词级切句与能量对齐完成。</div></div></div>' +
      '</div>' +
      '<div class="stage-grid">' +
      '<label class="stage-row"><input id="pipe-asr-speaker" type="checkbox" checked><span>话者分离（FunASR）</span></label>' +
      '<label class="stage-row"><input id="pipe-asr-words" type="checkbox" checked><span>词级边界修正</span></label>' +
      '<label class="stage-row"><input id="pipe-asr-merge" type="checkbox" checked><span>合并明显残句</span></label>' +
      '<label class="stage-row"><input id="pipe-asr-cond" type="checkbox" checked><span>跨段上下文</span></label>' +
      '</div></details>' +
      '<div class="section-head pipeline-head"><h2>生成阶段</h2>' +
      '<span class="hint" id="pipe-estimate">正在估算…</span></div>' +
      '<div class="stage-tools">' +
      '<button class="btn sm" id="pipe-all">全选</button>' +
      '<button class="btn sm" id="pipe-none">全不选</button>' +
      '<button class="btn sm" id="pipe-invert">反选</button></div>' +
      '<div class="stage-grid pipeline-stages">' + PIPELINE_STAGES.map(function (x) {
        return '<label class="stage-row"><input type="checkbox" data-pipe-stage="' + x[0] +
          '" checked><span><b>' + esc(x[1]) + '</b><small>' + esc(x[2]) + '</small></span></label>';
      }).join('') + '</div>' +
      '<label class="stage-row mt"><input id="pipe-strict" type="checkbox">' +
      '<span><b>严格模式</b><small>阶段失败即中止该单元；默认跳过失败阶段并继续生成教材</small></span></label>' +
      '<p class="hint mt">任务会严格按上面顺序逐课执行。合并只生成新的主字幕版本；' +
      '段落只写分段信息；两者都不会改写 ASR 原文或时间戳。</p>' +
      '</div><div class="modal-foot">' +
      '<button class="btn ghost" id="pipe-cancel">取消</button>' +
      '<button class="btn primary" id="pipe-go">开始生成</button></div>');
    $('#pipe-scope', root).value = defaultScope;
    var funasrModels = [
      { name: 'paraformer-en', label: 'paraformer-en（英文·默认）' },
      { name: 'sensevoice', label: 'SenseVoice（中英日韩）' },
      { name: 'paraformer-zh', label: 'paraformer-zh（中文）' }
    ];
    function fillAsrModels(backend) {
      var sel = $('#pipe-asr-model', root);
      if (!sel) return;
      if (backend === 'funasr') {
        sel.innerHTML = funasrModels.map(function (m) {
          return '<option value="' + esc(m.name) + '">' + esc(m.label) + '</option>';
        }).join('');
        sel.value = 'paraformer-en';
      } else {
        sel.innerHTML = models.map(function (m) {
          return '<option value="' + esc(m.name) + '">' + esc(m.name) +
            (m.cached ? '（已缓存）' : '（需下载）') + '</option>';
        }).join('');
        var names = models.map(function (m) { return m.name; });
        sel.value = ['large-v3', 'small.en'].filter(function (n) {
          return names.indexOf(n) >= 0;
        })[0] || (models[0] && models[0].name) || '';
      }
    }
    function syncAsrBackend() {
      var backend = $('#pipe-asr-backend', root).value;
      fillAsrModels(backend);
      var old = $('#pipe-asr-whisper-opts', root);
      if (old) old.style.display = backend === 'whisper' ? '' : 'none';
      var spk = $('#pipe-asr-speaker', root);
      if (spk && spk.parentElement) {
        spk.parentElement.style.display = backend === 'funasr' ? '' : 'none';
      }
      ['#pipe-asr-words', '#pipe-asr-merge', '#pipe-asr-cond'].forEach(function (sel) {
        var box = $(sel, root);
        if (box && box.parentElement) {
          box.parentElement.style.display = backend === 'whisper' ? '' : 'none';
        }
      });
    }
    $('#pipe-asr-backend', root).onchange = syncAsrBackend;
    syncAsrBackend();

    function selectedStages() {
      return $$('[data-pipe-stage]', root).filter(function (c) { return c.checked; })
        .map(function (c) { return c.dataset.pipeStage; });
    }
    function unitIds() {
      var scope = $('#pipe-scope', root).value;
      return scope === 'current' ? [uid] : (scope === 'selected' ? picked : []);
    }
    var estimateSeq = 0;
    var lastEst = null;
    async function updateEstimate() {
      var seq = ++estimateSeq;
      var stages = selectedStages();
      var box = $('#pipe-estimate', root);
      if (!box) return;
      if (!stages.length) { box.textContent = '请选择阶段'; return; }
      box.textContent = '正在估算…';
      try {
        var url = '/api/v1/series/' + encodeURIComponent(sid) +
          '/estimate?op=pipeline&stages=' + encodeURIComponent(stages.join(','));
        var ids = unitIds();
        if (ids.length) url += '&units=' + encodeURIComponent(ids.join(','));
        var est = await api(url);
        lastEst = est;
        if (seq === estimateSeq && $('#pipe-estimate', root)) {
          $('#pipe-estimate', root).textContent = est.units + ' 个单元 · 预计 ' + est.calls + ' 次 AI 请求';
        }
      } catch (e) {
        if (seq === estimateSeq && $('#pipe-estimate', root)) {
          $('#pipe-estimate', root).textContent = '暂时无法估算';
        }
      }
    }
    function setStages(fn) {
      $$('[data-pipe-stage]', root).forEach(function (c) { c.checked = fn(c.checked); });
      updateEstimate();
    }
    $('#pipe-all', root).onclick = function () { setStages(function () { return true; }); };
    $('#pipe-none', root).onclick = function () { setStages(function () { return false; }); };
    $('#pipe-invert', root).onclick = function () { setStages(function (v) { return !v; }); };
    $('#pipe-scope', root).onchange = updateEstimate;
    $$('[data-pipe-stage]', root).forEach(function (c) { c.onchange = updateEstimate; });
    updateEstimate();

    return new Promise(function (resolve) {
      function done(value) { root.innerHTML = ''; resolve(value); }
      $$('[data-close]', root).forEach(function (btn) {
        btn.onclick = function (e) {
          if (btn.classList.contains('modal-mask') && e.target !== btn) return;
          done(null);
        };
      });
      $('#pipe-cancel', root).onclick = function () { done(null); };
      $('#pipe-go', root).onclick = function () {
        var stages = selectedStages();
        if (!stages.length) { toast('至少选择一个阶段', true); return; }
        var ids = unitIds();
        if ($('#pipe-scope', root).value === 'selected' && !ids.length) {
          toast('请先勾选单元', true); return;
        }
        var threads = Number($('#pipe-asr-threads', root).value);
        if (!Number.isInteger(threads) || threads < 0 || threads > 64) {
          toast('CPU 线程必须是 0–64 的整数', true); return;
        }
        var backend = $('#pipe-asr-backend', root).value;
        var vadSilence = Number($('#pipe-asr-vad-silence', root).value);
        var vadPad = Number($('#pipe-asr-vad-pad', root).value);
        var logprob = null;
        if (backend === 'whisper') {
          if (!Number.isInteger(vadSilence) || vadSilence < 0 || vadSilence > 10000) {
            toast('VAD 最短静音必须是 0–10000 的整数', true); return;
          }
          if (!Number.isInteger(vadPad) || vadPad < 0 || vadPad > 2000) {
            toast('VAD 语音填充必须是 0–2000 的整数', true); return;
          }
          var logprobText = String($('#pipe-asr-logprob', root).value || '').trim();
          if (logprobText !== '') {
            logprob = Number(logprobText);
            if (!isFinite(logprob) || logprob < -5 || logprob > 0) {
              toast('log_prob 阈值必须是 -5 到 0 之间的数字，或留空', true); return;
            }
          }
        }
        var asrModel = $('#pipe-asr-model', root).value;
        done({
          unitIds: ids,
          est: lastEst,
          stages: stages,
          asrBackend: backend,
          asrModel: asrModel,
          funasrModel: backend === 'funasr' ? asrModel : '',
          funasrSpeaker: backend === 'funasr' && $('#pipe-asr-speaker', root).checked,
          lang: $('#pipe-asr-lang', root).value,
          beamSize: Number($('#pipe-asr-beam', root).value),
          cpuThreads: threads,
          wordTimestamps: $('#pipe-asr-words', root).checked,
          mergeFragments: $('#pipe-asr-merge',root).checked,
          vadMinSilenceMs: vadSilence,
          vadSpeechPadMs: vadPad,
          logProbThreshold: logprob,
          conditionOnPreviousText: $('#pipe-asr-cond', root).checked,
          strict: $('#pipe-strict', root).checked
        });
      };
    });
  }

  async function enrichUnit(sid, uid) {
    var model = aiModel();
    if (!confirm('对这一课生成教材？服务商：' + aiProviderLabel(aiProvider()) + ' · 模型：' + model +
      '\n会先用同一模型纠错，再生成译文/词表/短语/语法/题目/摘要，可能需要 2–4 分钟。')) return;
    var keepZh = !confirm('允许 AI 重写本课中文译文？\n' +
      '确定 = 重写译文\n取消 = 保留现有译文，只纠错英文并生成词表 / 短语 / 语法 / 题目 / 摘要');
    var parts = ENRICH_PARTS.filter(function (x) { return keepZh || x !== 'zh'; });
    var wasOpen = !!(S.unit && S.unit.id === uid);
    var r = await withBusy('生成教材中…', function () {
      return api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid) + '/enrich',
        { method: 'POST', body: JSON.stringify({ apply: true, parts: parts,
          model: model, fix: true }) });
    });
    var c = r.counts || {};
    var fixed = (r.fix && r.fix.changed) || 0;
    toast('已生成：纠错 ' + fixed + ' 处 · 词 ' + (c.words || 0) +
      ' · 短语 ' + (c.phrases || 0) +
      ' · 题 ' + ((c.questions || 0) + (c.quiz || 0)) +
      (r.warnings && r.warnings.length ? '（丢弃 ' + r.warnings.length + ' 条）' : ''));
    await openSeries(sid, true);
    if (wasOpen) await openUnit(sid, uid, true);
  }

  async function adsUnit(sid, uid) {
    await loadAiConfig();
    var model = aiModel();
    var enabled = adsKinds();
    return withBusy('AI 正在识别广告…', function () {
      return api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' +
        encodeURIComponent(uid) + '/ads',
        { method: 'POST', body: JSON.stringify({ apply: false, model: model }) });
    }).then(function (found) {
      var segs = found.segments || [];
      if (!segs.length) {
        toast('没有识别到广告' + ((found.warnings && found.warnings.length)
          ? '（' + found.warnings.length + ' 条提示）' : ''));
        return;
      }
      var root = showModal(
        '<div class="modal-head"><h2>AI 识别到 ' + segs.length + ' 段广告</h2>' +
        '<button class="btn ghost" data-close="1">关闭</button></div>' +
        '<div class="modal-body">' +
        '<div class="hint">模型：' + esc(found.model || model) + ' · 原时长 ' +
        fmtDur(found.duration) + ' · 全部剪掉可省 ' + fmtDur(found.removedSec) + '</div>' +
        '<div class="hint">按「广告类型」设置预选：' + esc(adsKindsText()) +
        '；未勾选的类型默认不剪，可手动改。</div>' +
        (found.tooMuch ? '<div class="hint bad">识别结果超过全长的 60%，' +
          '默认不勾选，请逐条确认。</div>' : '') +
        '<div class="ad-list">' + segs.map(function (s, i) {
          return '<label class="ad-row">' +
            '<input type="checkbox" data-ad="' + i + '"' +
            ((found.tooMuch || enabled.indexOf(s.kind) < 0) ? '' : ' checked') + '>' +
            '<span class="ad-time">' + fmtDur(s.start) + '–' + fmtDur(s.end) + '</span>' +
            '<span class="badge">' + esc(adsKindLabel(s.kind || 'ad')) + '</span>' +
            '<span class="ad-body"><b>' + esc(s.reason || '广告') + '</b>' +
            '<span class="ad-text">' + esc(s.preview || '') + '</span></span>' +
            '</label>';
        }).join('') + '</div></div>' +
        '<div class="modal-foot">' +
        '<button class="btn ghost" data-close="1">取消</button>' +
        '<button class="btn primary" id="ads-cut">剪辑选中段</button></div>');

      $('#ads-cut', root).onclick = async function () {
        var picked = [];
        $$('[data-ad]', root).forEach(function (box) {
          if (box.checked) picked.push(segs[Number(box.dataset.ad)]);
        });
        if (!picked.length) { toast('先勾选要剪掉的段', true); return; }
        var total = picked.reduce(function (a, s) {
          return a + Number(s.duration || (s.end - s.start) || 0);
        }, 0);
        if (!confirm('剪掉 ' + picked.length + ' 段、约 ' + fmtDur(total) +
          '？\n会改写媒体文件并重排字幕与教材时间轴；原文件保留在 media 目录。')) return;
        var btn = this;
        btn.disabled = true;
        try {
          var r = await api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' +
            encodeURIComponent(uid) + '/ads',
            { method: 'POST', body: JSON.stringify({ apply: true, model: model, segments: picked }) });
          $('#modal-root').innerHTML = '';
          var msg = '已剪掉 ' + fmtDur(r.removedSec) + '，时长 ' +
            fmtDur(found.duration) + ' → ' + fmtDur(r.duration) +
            '；字幕 ' + r.before + ' → ' + r.after + ' 句';
          if (r.warnings && r.warnings.length) msg += '（' + r.warnings[0] + '）';
          toast(msg);
          await openSeries(sid, true);
          await openUnit(sid, uid, true);
        } catch (e) {
          btn.disabled = false;
          toast(e.message || String(e), true);
        }
      };
    });
  }

  async function startBatch(sid, op, mode, unitIds, preset) {
    mode = mode || 'rules';
    preset = preset || {};
    unitIds = (unitIds || []).filter(Boolean);
    var pipelinePick = null;
    var impactNotes = [];
    var model = aiModel();
    if (op === 'pipeline') {
      await loadAiConfig();
      model = aiModel();
      pipelinePick = await pickPipelineOptions(sid, preset.uid, unitIds);
      if (!pipelinePick) return;
      unitIds = pipelinePick.unitIds;
      preset = pipelinePick;
    }
    var scope = unitIds.length ? ('选中 ' + unitIds.length + ' 期') : '整门课';
    var stagePick = null;
    var isAi = op === 'pipeline' || op === 'enrich' || op === 'ads' || (op === 'fix' && mode !== 'rules');
    var est = pipelinePick ? pipelinePick.est : null;
    if (isAi && op !== 'pipeline') {
      await loadAiConfig();
      model = aiModel();
      try {
        var estUrl = '/api/v1/series/' + encodeURIComponent(sid) +
          '/estimate?op=' + encodeURIComponent(op) + '&mode=' + encodeURIComponent(mode);
        if (op === 'enrich') {
          estUrl += '&fix=' + (preset.skipPick && preset.fix === false ? '0' : '1');
        }
        if (unitIds.length) estUrl += '&units=' + encodeURIComponent(unitIds.join(','));
        est = await api(estUrl);
      } catch (e) { /* 估算失败仍允许继续，但提示未知 */ }
      var msg;
      if (op === 'ads') {
        msg = '用模型「' + model + '」扫描' + scope + '字幕，识别广告段并剪掉：' +
          (est ? est.units + ' 个单元 / ' + est.sentences + ' 句，预计 ' +
            est.calls + ' 次 AI 请求。' : '无法估算请求数。') +
          '\n\n当前会剪的类型：' + adsKindsText() +
          '（可在「广告类型」里修改，默认全部含频道自我推广）。' +
          '\n\n剪辑会重新编码媒体、删除广告句，并重排字幕与教材时间轴。' +
          '\n原媒体文件保留在 media 目录，误剪时可手工找回。' +
          '\n第一次建议先在一个单元上预览确认。';
      } else if (op !== 'enrich') {
        msg = '用模型「' + model + '」对' + scope + '做 AI 纠错：' +
          (est ? est.units + ' 个单元 / ' + est.sentences + ' 句，预计 ' +
            est.calls + ' 次 AI 请求。' : '无法估算请求数，请谨慎。') +
          '\n\n按 token 计费的服务会按实际用量扣费；任务在后台运行。';
        impactNotes.push(msg);
      }
      if (est && est.calls > 2000) {
        impactNotes.push('预计 ' + est.calls + ' 次请求超过单次上限 2000，将以强制模式提交。');
      }
    }
    var title = preset.label ? (scope + preset.label)
      : scope + (op === 'pipeline' ? '生成教材'
        : op === 'ads' ? '去广告'
        : op === 'asr' ? '重新识别字幕'
        : op === 'enrich' ? '生成教材'
          : mode === 'both' ? '规则 + AI 纠错'
            : '规则纠错');
    // 配置完成后进入独立的确认步骤，提交成功后跳转任务中心详情
    var parts = stagePick ? stagePick.parts : (preset.parts || ENRICH_PARTS);
    var doFix = stagePick ? stagePick.fix
      : (preset.fix === undefined ? true : preset.fix);
    var body;
    if (op === 'pipeline') {
      body = {
        op: 'pipeline', stages: preset.stages, apply: true,
        model: model, asrModel: preset.asrModel,
        asrBackend: preset.asrBackend,
        funasrModel: preset.funasrModel,
        funasrSpeaker: preset.funasrSpeaker,
        lang: preset.lang, beamSize: preset.beamSize,
        cpuThreads: preset.cpuThreads,
        wordTimestamps: preset.wordTimestamps,
        mergeFragments: preset.mergeFragments,
        vadMinSilenceMs: preset.vadMinSilenceMs,
        vadSpeechPadMs: preset.vadSpeechPadMs,
        logProbThreshold: preset.logProbThreshold,
        conditionOnPreviousText: preset.conditionOnPreviousText,
        units: unitIds, force: !!(est && est.calls > 2000),
        strict: !!preset.strict
      };
    } else {
      body = { op: op, mode: mode, apply: true, parts: parts,
        units: unitIds, force: est && est.calls > 2000 };
      if (isAi) body.model = model;
      if (op === 'enrich') body.fix = doFix;
      if (op === 'asr') {
        body.model = preset.model;
        body.asrBackend = preset.asrBackend || 'whisper';
        body.asrModel = preset.asrModel || preset.model;
        body.funasrModel = preset.funasrModel || '';
        body.funasrSpeaker = !!preset.funasrSpeaker;
        body.lang = preset.lang;
        body.beamSize = preset.beamSize;
        body.cpuThreads = preset.cpuThreads;
        body.wordTimestamps = preset.wordTimestamps;
        body.mergeFragments = preset.mergeFragments;
        body.vadMinSilenceMs = preset.vadMinSilenceMs;
        body.vadSpeechPadMs = preset.vadSpeechPadMs;
        body.logProbThreshold = preset.logProbThreshold;
        body.conditionOnPreviousText = preset.conditionOnPreviousText;
      }
    }
    var queuePos = 1;
    try {
      var activeJobs = await api('/api/v1/jobs?sid=' + encodeURIComponent(sid) +
        '&status=active&limit=20');
      if ((activeJobs.jobs || []).length) queuePos = 2;
    } catch (e) { /* 队列位置获取失败不影响提交 */ }
    var stageNames = {
      asr: '重新识别字幕', fix: '语义纠错', merge: '智能合并同句',
      chapters: '生成章节', zh: '生成译文', words: '重点词',
      phrases: '短语', grammar: '语法', questions: '理解题',
      quiz: '测验', summary: '摘要 / 讲解'
    };
    var stageText = op === 'pipeline'
      ? (preset.stages || []).map(function (s) { return stageNames[s] || s; }).join(' → ')
      : op === 'asr' ? '重新识别字幕'
        : op === 'ads' ? '广告识别 + 剪辑'
          : op === 'enrich' ? '生成教材部件'
            : op === 'fix' ? (mode === 'both' ? '规则纠错 + AI 纠错' : '规则纠错') : op;
    var callText = est && est.calls ? ('预计 ' + est.calls + ' 次 AI 请求') : '预计 AI 请求数未知';
    var isAsrOnly = op === 'asr' ||
      (op === 'pipeline' && (preset.stages || []).join(',') === 'asr');
    var impact = isAsrOnly
      ? '重新识别字幕会创建新字幕版本；英文完全相同的句子会复用旧译文；' +
        '文本或句序变化时旧教材会停用，但原文件保留。ASR-only 不会生成缺失译文。'
      : op === 'ads'
        ? '会重新编码媒体、删除广告句，并重排字幕与教材时间轴。原媒体文件保留在 media 目录。'
        : '会修改选中单元的字幕或教材；原始字幕版本与教材文件保留。';
    var scopeText = unitIds.length
      ? ('选中 ' + unitIds.length + ' 期 · ' + unitIds.slice(0, 8).join(', ') +
         (unitIds.length > 8 ? ' …' : ''))
      : '全课 ' + ((S.series && S.series.units) || []).length + ' 期';
    var paramText = op === 'asr' || op === 'pipeline'
      ? ((preset.asrBackend === 'funasr')
        ? ('FunASR ' + (preset.funasrModel || preset.asrModel || 'paraformer-en') +
           ' · ' + (preset.cpuThreads || 8) + ' 线程' +
           (preset.funasrSpeaker ? ' · 话者分离' : ''))
        : ((preset.asrModel || preset.model || 'large-v3') + ' · beam ' +
           (preset.beamSize || 5) + ' · ' + (preset.cpuThreads || 8) + ' 线程' +
           ' · VAD ' + (preset.vadMinSilenceMs == null ? 300 : preset.vadMinSilenceMs) +
           '/' + (preset.vadSpeechPadMs == null ? 100 : preset.vadSpeechPadMs) + 'ms' +
           (preset.logProbThreshold == null ? '' : ' · log_prob ' + preset.logProbThreshold)))
      : (model || '默认模型');
    var root = showModal(
      '<div class="modal-head"><h2>确认任务</h2>' +
      '<button class="btn ghost" data-close="1">返回</button></div>' +
      '<div class="modal-body"><div class="hint">请确认范围、阶段和参数；提交后进入任务中心。</div>' +
      '<table class="tc-table confirm-rows"><tbody>' +
      '<tr><th>任务</th><td>' + esc(title) + '</td></tr>' +
      '<tr><th>范围</th><td>' + esc(scopeText) + '</td></tr>' +
      '<tr><th>阶段顺序</th><td>' + esc(stageText) + '</td></tr>' +
      '<tr><th>模型 / 参数</th><td>' + esc(paramText) + '</td></tr>' +
      '<tr><th>请求量</th><td>' + esc(callText) + '</td></tr>' +
      '<tr><th>参考耗时</th><td>历史耗时估算未启用；运行中按当前速度显示剩余时间。</td></tr>' +
      '<tr><th>队列位置</th><td>' + (queuePos > 1
        ? '同课程已有任务，将加入队列（第 ' + queuePos + ' 位）' : '立即开始') + '</td></tr>' +
      '</tbody></table><div class="confirm-impact">' + esc(impact) + '</div>' +
      (impactNotes.length ? '<div class="confirm-impact">' +
        impactNotes.map(function (n) { return esc(n); }).join('<br>') + '</div>' : '') +
      '<div id="batch-error" class="hint bad"></div></div>' +
      '<div class="modal-foot"><button class="btn ghost" data-close="1">取消</button>' +
      '<button class="btn primary" id="confirm-go">' +
      (queuePos > 1 ? '加入队列' : '开始') + '</button></div>');
    $('#confirm-go', root).onclick = async function () {
      var btn = this;
      btn.disabled = true;
      try {
        var job = await api('/api/v1/series/' + encodeURIComponent(sid) + '/batch', {
          method: 'POST', body: JSON.stringify(body)
        });
        $('#modal-root').innerHTML = '';
        toast('任务已提交');
        navigate('#/jobs/' + encodeURIComponent(job.jobId));
      } catch (e) {
        $('#batch-error', root).textContent = '启动失败：' + (e.message || e);
        btn.disabled = false;
      }
    };
  }

  async function openUnit(sid, uid, silent) {
    if (!silent) busy(true, '读取单元…');
    try {
      var u = await api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid));
      var p = await api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid) + '/subtitles');
      S.unit = u;
      S.packs = p.packs || [];
      renderDrawer(sid, uid);
    } finally {
      if (!silent) busy(false);
    }
  }

  function toLrc(rows) {
    function ts(sec) {
      sec = Math.max(0, Number(sec || 0));
      var m = Math.floor(sec / 60), s = sec - m * 60;
      return String(m).padStart(2, '0') + ':' + s.toFixed(2).padStart(5, '0');
    }
    return (rows || []).map(function (s) {
      return '[' + ts(s.start) + ']' + (s.en || '') + (s.zh ? ' | ' + s.zh : '');
    }).join('\n');
  }

  function renderDrawer(sid, uid) {
    var u = S.unit;
    if (!u) return;
    var packs = S.packs || [];
    var pack = packs[0] || null;
    var rows = (pack && pack.sentences) || [];
    var tracks = (u.audio || []).map(function (t) {
      var poster = t.poster ? '/library/' + encodeURIComponent(sid) + '/' + t.poster : '';
      return '<div class="track"><div class="t-main"><b>' + esc(t.label || t.id) + '</b>' +
        '<span>' + esc(t.kind || 'audio') + ' · ' + fmtSize(t.size) + ' · ' + fmtDur(t.duration) +
        (t.mime ? ' · ' + esc(t.mime) : '') + '</span></div>' +
        '<div class="t-side">' + (poster ? '<img class="poster" src="' + esc(poster) + '" alt="">' : '') +
        '<button class="btn sm danger" data-act="del-track" data-tid="' + esc(t.id) + '">删除</button></div></div>';
    }).join('') || '<div class="hint">还没有轨道。</div>';

    var packOptions = packs.map(function (p, i) {
      return '<option value="' + esc(p.id) + '"' + (i === 0 ? ' selected' : '') + '>' +
        esc(p.label || p.id) + ' · v' + esc(p.version || 1) + ' · ' + (p.segments || 0) + ' 句</option>';
    }).join('');

    $('#drawer-root').innerHTML =
      '<div class="drawer-mask" data-close="1"></div><aside class="drawer">' +
      '<div class="drawer-head"><div><h2>' + esc(u.title) + '</h2>' +
      '<div class="hint">' + badge(u.mediaKind) + ' · ' + fmtDur(u.duration) + ' · rev ' + esc((u.rev || '').slice(0, 8)) + '</div></div>' +
      '<button class="btn ghost" data-close="1">关闭</button></div>' +
      '<div class="drawer-body">' +
      '<div class="field"><label>标题</label><input id="unit-title" value="' + esc(u.title) + '"></div>' +
      '<div class="section-head" style="margin-top:0"><h2>轨道</h2><div class="actions">' +
      '<button class="btn sm" data-act="add-track">添加轨道</button></div></div>' + tracks +
      '<div class="divider"></div>' +
      '<div class="section-head"><h2>字幕</h2><div class="actions">' +
      (packOptions ? '<select id="pack-select" class="btn sm">' + packOptions + '</select>' : '') +
      '</div></div>' +
      '<div class="field"><label>LRC（时间轴 / 英文 / 中文）</label>' +
      '<textarea id="lrc-text" placeholder="[00:00.00]hello | 你好">' + esc(toLrc(rows)) + '</textarea></div>' +
      '<div class="row mb">' +
      '<button class="btn primary" data-act="save-lrc">保存字幕</button>' +
      '<button class="btn" data-act="fix-rules">规则纠错</button>' +
      '<button class="btn" data-act="fix-ai">AI 纠错</button>' +
      '<button class="btn" data-act="fix-both">规则 + AI</button>' +
      '<button class="btn" data-act="enrich">生成教材</button>' +
      '<button class="btn" data-act="ads">AI 去广告</button>' +
      '</div>' +
      '<div class="hint">AI 模型由系列页顶部的下拉框选择（默认 ' + DEFAULT_MODEL +
      '）；生成教材会先用同一模型纠错，再写入译文、词表、短语、语法、理解题、测验与摘要；' +
      '去广告会按「广告类型」剪掉选中片段并重排时间轴。</div>' +
      '<div class="divider"></div>' +
      '<div class="row">' +
      '<button class="btn primary" data-act="studio">在 Studio 编辑（含预览）</button>' +
      '<button class="btn danger" data-act="del-unit">删除单元</button>' +
      '</div></div></aside>';

    $$('[data-close]').forEach(function (el) { el.onclick = closeDrawer; });
    $$('[data-act]', $('#drawer-root')).forEach(function (el) {
      el.onclick = async function () {
        var act = el.dataset.act;
        if (act === 'save-lrc') return saveLrc(sid, uid);
        if (act === 'fix-rules') return fixUnit(sid, uid, 'rules');
        if (act === 'fix-ai') return fixUnit(sid, uid, 'ai');
        if (act === 'fix-both') return fixUnit(sid, uid, 'both');
        if (act === 'enrich') return enrichUnit(sid, uid);
        if (act === 'ads') return adsUnit(sid, uid);
        if (act === 'add-track') return addTrack(sid, uid);
        if (act === 'del-unit') return deleteUnit(sid, uid);
        if (act === 'del-track') return deleteTrack(sid, uid, el.dataset.tid);
        if (act === 'studio') {
          window.open('/studio/?sid=' + encodeURIComponent(sid) + '&uid=' + encodeURIComponent(uid), '_blank');
        }
      };
    });
    var titleInput = $('#unit-title');
    if (titleInput) {
      titleInput.onchange = async function () {
        var v = titleInput.value.trim();
        if (!v || v === u.title) return;
        await withBusy('保存标题…', function () {
          return api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid),
            { method: 'PATCH', body: JSON.stringify({ title: v }) });
        });
        u.title = v;
        await openSeries(sid, true);
        toast('标题已保存');
      };
    }
    var sel = $('#pack-select');
    if (sel) {
      sel.onchange = function () {
        var p = packs.find(function (x) { return x.id === sel.value; });
        $('#lrc-text').value = toLrc((p && p.sentences) || []);
      };
    }
  }

  function closeDrawer() {
    $('#drawer-root').innerHTML = '';
    if (S.series) navigate('#/s/' + S.series.id);
  }

  async function saveLrc(sid, uid) {
    var text = $('#lrc-text').value;
    if (!text.trim()) { toast('字幕为空', true); return; }
    await withBusy('保存字幕…', function () {
      return api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid) + '/subtitles',
        { method: 'POST', body: JSON.stringify({ text: text, name: 'editor.lrc' }) });
    });
    toast('字幕已保存为新版本');
    await openSeries(sid, true);
    await openUnit(sid, uid, true);
  }

  async function addTrack(sid, uid) {
    var files = await pickFiles('audio/*,video/*,.mp3,.m4a,.wav,.flac,.ogg,.opus,.aac,.wma,.mp4,.mkv,.mov,.webm,.m4v', false);
    if (!files.length) return;
    await withBusy('上传轨道…', async function () {
      var up = await upload(files[0]);
      await api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid) + '/tracks',
        { method: 'POST', body: JSON.stringify({ fileId: up.fileId }) });
    });
    toast('已添加轨道');
    await openSeries(sid, true);
    await openUnit(sid, uid, true);
  }

  async function deleteUnit(sid, uid) {
    if (!confirm('删除这个单元？')) return;
    await withBusy('删除…', function () {
      return api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid), { method: 'DELETE' });
    });
    closeDrawer();
    await openSeries(sid);
    toast('已删除单元');
  }

  async function deleteTrack(sid, uid, tid) {
    if (!confirm('删除这条轨道？')) return;
    await withBusy('删除轨道…', function () {
      return api('/api/v1/series/' + encodeURIComponent(sid) + '/units/' + encodeURIComponent(uid) + '/tracks/' + encodeURIComponent(tid), { method: 'DELETE' });
    });
    await openSeries(sid, true);
    await openUnit(sid, uid, true);
    toast('已删除轨道');
  }

  // ------------------------------------------------------------ 后台任务
  async function fetchJobs() {
    var r = await api('/api/v1/jobs?limit=60');
    S.jobs = r.jobs || [];
    return S.jobs;
  }

  function updateJobBadge(jobs) {
    var btn = $('#btn-jobs');
    if (!btn) return;
    var all = jobs || [];
    var active = all.filter(jobActive);
    var localAcked = [];
    try {
      localAcked = JSON.parse(localStorage.getItem('lingua.jobs.ack.v1') || '[]') || [];
    } catch (e) { localAcked = []; }
    var attention = all.filter(function (j) {
      if (j.acknowledged || localAcked.indexOf(j.id) >= 0) return false;
      return typeof j.needsAttention === 'boolean'
        ? j.needsAttention
        : j.status === 'failed' || j.status === 'interrupted' ||
          (j.status === 'done' && (Number(j.warningCount || 0) > 0 ||
            Number(j.failedUnits || 0) > 0));
    });
    var count = $('#job-count');
    if (count) count.textContent = active.length ? String(active.length) : '';
    var attn = $('#job-attn');
    if (attn) attn.hidden = attention.length === 0;
    btn.classList.toggle('active', active.length > 0);
    btn.classList.toggle('attention', attention.length > 0);
    btn.title = active.length
      ? active.map(function (j) {
        return (j.name || j.op) + ' ' + Math.round(Number(j.percent || 0)) + '%';
      }).join('\n') + (attention.length ? '\n需要处理 ' + attention.length + ' 个' : '')
      : (attention.length ? '需要处理 ' + attention.length + ' 个任务' : '任务中心');
  }

  function showJobNotification(j) {
    var root = $('#notify-root');
    if (!root) return;
    var el = document.createElement('div');
    el.className = 'job-notify';
    el.innerHTML =
      '<b>' + esc(j.seriesTitle || j.seriesId || '') + ' · ' +
      esc(j.name || j.op || '任务') + '已完成</b>' +
      '<p>' + esc(j.done || 0) + ' / ' + esc(j.total || 0) + ' 个单元成功 · 用时 ' +
      esc(fmtEta(j.elapsedSec)) + '</p>' +
      '<div class="tc-row-actions"><button class="btn sm primary" data-view>查看任务</button>' +
      (j.seriesId ? '<button class="btn sm ghost" data-series>打开课程</button>' : '') +
      '<button class="btn sm ghost" data-dismiss>忽略</button></div>';
    root.appendChild(el);
    function close() { if (el.parentNode) el.parentNode.removeChild(el); }
    $('[data-view]', el).onclick = function () {
      navigate('#/jobs/' + encodeURIComponent(j.id)); close();
    };
    var seriesBtn = $('[data-series]', el);
    if (seriesBtn) seriesBtn.onclick = function () {
      navigate('#/s/' + encodeURIComponent(j.seriesId)); close();
    };
    $('[data-dismiss]', el).onclick = close;
    setTimeout(close, 20000);
  }

  async function watchJobs() {
    try {
      var prev = S.jobs || [];
      var jobs = await fetchJobs();
      updateJobBadge(jobs);
      var before = {};
      prev.forEach(function (j) { before[j.id] = j; });
      jobs.forEach(function (j) {
        var was = before[j.id];
        if (!was || !jobActive(was)) return;
        if (j.status === 'done' && j.notify && !Number(j.warningCount || 0)) {
          showJobNotification(j);
        }
        if (!jobActive(j) && was.seriesId && S.series && S.series.id === was.seriesId) {
          var hash = location.hash.replace(/^#\/?/, '').split('?')[0];
          if (hash === 's/' + was.seriesId || hash.indexOf('s/' + was.seriesId + '/') === 0) {
            openSeries(was.seriesId, true).catch(function () {});
          }
        }
      });
    } catch (e) { /* 服务重启或短暂断线时静默 */ }
    setTimeout(watchJobs, 2500);
  }

  async function cancelJob(id) {
    try {
      await api('/api/v1/jobs/' + encodeURIComponent(id) + '/cancel',
        { method: 'POST', body: '{}' });
      toast('已发送取消请求，等待当前单元结束…');
      return true;
    } catch (e) {
      toast(e.message || String(e), true);
      return false;
    }
  }

  function jobViewSignature(jobs) {
    return JSON.stringify((jobs || []).map(function (j) {
      var copy = {};
      Object.keys(j).forEach(function (k) {
        if (k !== 'etaSec' && k !== 'elapsedSec') copy[k] = j[k];
      });
      return copy;
    }));
  }

  function renderJobs(jobs, root) {
    var list = $('#jobs-list', root);
    if (!list) return false;
    var sig = jobViewSignature(jobs);
    if (list.dataset.sig === sig) return true;
    var openMap = {}, scrollMap = {};
    $$('details', list).forEach(function (d) {
      if (!d.open) return;
      var card = d.closest('[data-job-id]');
      var key = (card ? card.dataset.jobId : '') + '|' + (d.dataset.detailKey || 'errors');
      openMap[key] = true;
    });
    $$('.job-events', list).forEach(function (box) {
      if (!box.scrollTop) return;
      var card = box.closest('[data-job-id]');
      scrollMap[(card ? card.dataset.jobId : '') + '|events'] = box.scrollTop;
    });
    list.innerHTML = jobs.length
      ? jobs.map(function (j) { return jobCard(j, openMap); }).join('')
      : '<div class="empty">还没有任务。生成教材、纠错、去广告后会出现在这里；' +
        '任务记录保存在服务端，重启后仍可查看。</div>';
    list.dataset.sig = sig;
    $$('.job-events', list).forEach(function (box) {
      var card = box.closest('[data-job-id]');
      var top = scrollMap[(card ? card.dataset.jobId : '') + '|events'];
      if (top) box.scrollTop = top;
    });
    $$('[data-cancel]', list).forEach(function (b) {
      b.onclick = async function () {
        b.disabled = true;
        if (!await cancelJob(b.dataset.cancel)) b.disabled = false;
      };
    });
    $$('[data-job-series]', list).forEach(function (b) {
      b.onclick = function () {
        var sid = b.dataset.jobSeries;
        $('#modal-root').innerHTML = '';
        navigate('#/s/' + encodeURIComponent(sid));
      };
    });
    return true;
  }

  function jobsModal() {
    navigate('#/jobs');
  }

  // ------------------------------------------------------------ 弹窗
  function showModal(html) {
    var root = $('#modal-root');
    root.innerHTML = '<div class="modal-mask" data-close="1"><div class="modal">' + html + '</div></div>';
    $$('[data-close]', root).forEach(function (el) {
      el.onclick = function (e) { if (e.target === el) root.innerHTML = ''; };
    });
    return root;
  }

  function newSeriesModal() {
    var files = [];
    var root = showModal(
      '<div class="modal-head"><h2>新建系列</h2><button class="btn ghost" data-close="1">关闭</button></div>' +
      '<div class="modal-body">' +
      '<div class="field"><label>系列标题</label><input id="ns-title" placeholder="例如：技术听力 · 第一季"></div>' +
      '<div class="field"><label>副标题（可选）</label><input id="ns-subtitle" placeholder="例如：面试英语 / 30 课"></div>' +
      '<div class="field"><label>素材</label><div class="drop" id="ns-drop"><b>把音频、视频或字幕拖到这里</b>' +
      '<span>同名 .lrc / .srt / .vtt 会自动配对；也可以先建空系列</span><input id="ns-file" type="file" multiple hidden></div>' +
      '<div class="file-list" id="ns-list"></div><div class="progress" id="ns-progress" hidden><span></span></div></div>' +
      '</div><div class="modal-foot"><button class="btn ghost" data-close="1">取消</button>' +
      '<button class="btn primary" id="ns-create">创建</button></div>');

    function renderList() {
      $('#ns-list', root).innerHTML = files.map(function (f, i) {
        return '<div class="file-item"><b>' + esc(f.name) + '</b><span>' + fmtSize(f.size) +
          ' <button class="btn sm danger" data-rm="' + i + '">移除</button></span></div>';
      }).join('');
      $$('[data-rm]', root).forEach(function (b) {
        b.onclick = function () { files.splice(Number(b.dataset.rm), 1); renderList(); };
      });
    }
    var drop = $('#ns-drop', root), input = $('#ns-file', root);
    drop.onclick = function () { input.click(); };
    input.onchange = function () { files = files.concat(Array.prototype.slice.call(input.files)); renderList(); };
    ['dragover', 'dragenter'].forEach(function (n) {
      drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.add('over'); });
    });
    ['dragleave', 'drop'].forEach(function (n) {
      drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove('over'); });
    });
    drop.addEventListener('drop', function (e) {
      files = files.concat(Array.prototype.slice.call(e.dataTransfer.files || []));
      renderList();
    });
    $('#ns-create', root).onclick = async function () {
      var title = $('#ns-title', root).value.trim();
      if (!title) { toast('先填系列标题', true); return; }
      var btn = this;
      btn.disabled = true;
      await withBusy('创建系列…', async function () {
        var ids = [];
        var prog = $('#ns-progress', root);
        if (files.length) prog.hidden = false;
        for (var i = 0; i < files.length; i++) {
          var up = await upload(files[i], function (p) {
            prog.querySelector('span').style.width = Math.round(((i + p) / files.length) * 100) + '%';
          });
          ids.push(up.fileId);
        }
        var s = await api('/api/v1/series', {
          method: 'POST',
          body: JSON.stringify({
            title: title,
            subtitle: $('#ns-subtitle', root).value.trim(),
            files: ids
          })
        });
        $('#modal-root').innerHTML = '';
        S.lib = await loadLibrary();
        navigate('#/s/' + s.id);
        toast('系列已创建');
      }).catch(function () { btn.disabled = false; });
    };
  }

  function importModal() {
    var root = showModal(
      '<div class="modal-head"><h2>导入课程包</h2><button class="btn ghost" data-close="1">关闭</button></div>' +
      '<div class="modal-body"><div class="field"><label>选择 .zip 或 course.json</label>' +
      '<div class="drop" id="im-drop"><b>拖入 zip 课程包</b><span>会解包入库，媒体按内容寻址保存，后续可单文件更新</span></div>' +
      '<input id="im-file" type="file" accept=".zip,.json" hidden></div>' +
      '<div class="hint">兼容 langstu / LRC Studio 的 course.json + media/ + subtitles/ + content/ 结构。</div>' +
      '</div><div class="modal-foot"><button class="btn ghost" data-close="1">取消</button></div>');
    var drop = $('#im-drop', root), input = $('#im-file', root);
    async function doImport(file) {
      if (!file) return;
      await withBusy('导入 ' + file.name + '…', async function () {
        var up = await upload(file);
        var s = await api('/api/v1/import', {
          method: 'POST', body: JSON.stringify({ fileId: up.fileId })
        });
        $('#modal-root').innerHTML = '';
        S.lib = await loadLibrary();
        navigate('#/s/' + s.id);
        toast('已导入 ' + s.title);
      });
    }
    drop.onclick = function () { input.click(); };
    input.onchange = function () { doImport(input.files[0]); };
    drop.addEventListener('dragover', function (e) { e.preventDefault(); drop.classList.add('over'); });
    drop.addEventListener('dragleave', function () { drop.classList.remove('over'); });
    drop.addEventListener('drop', function (e) {
      e.preventDefault(); drop.classList.remove('over');
      doImport((e.dataTransfer.files || [])[0]);
    });
  }

  function langstuModal() {
    var defaultUrl = 'https://cdn.jsdelivr.net/gh/aikawarazu/langstu@data-v1.1.0/data/courses/index.json';
    var root = showModal(
      '<div class="modal-head"><h2>导入 Langstu 资源</h2><button class="btn ghost" data-close="1">关闭</button></div>' +
      '<div class="modal-body">' +
      '<div class="field"><label>Langstu 清单 / 课程包 URL</label>' +
      '<input id="ls-url" value="' + esc(defaultUrl) + '" placeholder="index.json 或 nce1.json 的地址"></div>' +
      '<div class="field"><label>或填这台电脑上的目录 / index.json 路径</label>' +
      '<input id="ls-path" placeholder="例如 D:\\langstu\\data\\courses 或 ...\\index.json">' +
      '<div class="hint">填目录时会自动找 index.json；适合已经下载了完整 langstu/data/courses 的离线环境。</div></div>' +
      '<div class="field"><label>或上传单个 index.json / course.json</label>' +
      '<div class="drop" id="ls-drop"><b>选择 Langstu 清单文件</b>' +
      '<span>只上传一个 JSON 时，它引用的同级 content/lrc 不会一起上传；完整目录请用上面的路径</span></div>' +
      '<input id="ls-file" type="file" accept=".json" hidden></div>' +
      '<label class="hint"><input id="ls-media" type="checkbox" style="width:auto;margin-right:6px">' +
      '把音频/视频也下载到本机（首次约 226 MB，较慢；不勾选则仍用 langstu 外链）</label>' +
      '<div class="hint" id="ls-msg" style="margin-top:10px;white-space:pre-line">' +
      '导入后每个专辑会成为 Hub 里的一个可管理系列；教材正文和 LRC 会保存到本机，' +
      '重复导入同一来源会自动跳过。</div>' +
      '</div><div class="modal-foot"><button class="btn ghost" data-close="1">取消</button>' +
      '<button class="btn primary" id="ls-go">开始导入</button></div>');
    var drop = $('#ls-drop', root), input = $('#ls-file', root);
    var selected = null;

    function showResult(result) {
      var msg = [];
      if (result.imported && result.imported.length) {
        msg.push('已导入：' + result.imported.map(function (x) {
          return x.title + '（' + x.units + ' 单元）';
        }).join('、'));
      }
      if (result.skipped && result.skipped.length) {
        msg.push('已存在，跳过：' + result.skipped.map(function (x) { return x.title; }).join('、'));
      }
      if (result.errors && result.errors.length) {
        msg.push('失败：' + result.errors.map(function (x) {
          return (x.title || x.id || '?') + '：' + x.error;
        }).join('；'));
      }
      if (result.warnings && result.warnings.length) {
        msg.push('提示：' + result.warnings.slice(0, 3).join('；'));
      }
      $('#ls-msg', root).textContent = msg.join('\n') || '没有可导入的专辑';
    }

    async function doImport() {
      var file = selected || (input.files && input.files[0]);
      var localPath = $('#ls-path', root).value.trim();
      var source = file ? null : $('#ls-url', root).value.trim();
      if (!file && !localPath && !source) {
        toast('请输入清单 URL、服务器路径或选择文件', true);
        return;
      }
      var label = localPath ? ('导入 ' + localPath + '…')
        : file ? ('导入 ' + file.name + '…') : '从 Langstu 导入…';
      await withBusy(label, async function () {
        var body = { downloadMedia: $('#ls-media', root).checked };
        if (localPath) {
          body.path = localPath;
        } else if (file) {
          var up = await upload(file);
          body.fileId = up.fileId;
        } else {
          body.url = source;
        }
        var result = await api('/api/v1/import/langstu', {
          method: 'POST', body: JSON.stringify(body)
        });
        if (!result.imported || !result.imported.length) {
          showResult(result);
          return;
        }
        S.lib = await loadLibrary();
        if (result.errors && result.errors.length) {
          showResult(result);
          toast('部分专辑导入失败，见弹窗中的原因', true);
          return;
        }
        $('#modal-root').innerHTML = '';
        navigate('#/s/' + encodeURIComponent(result.imported[0].id));
        toast('已导入 ' + result.imported.length + ' 个 Langstu 系列');
      });
    }

    drop.onclick = function () { input.click(); };
    input.onchange = function () { selected = input.files[0] || null; };
    drop.addEventListener('dragover', function (e) { e.preventDefault(); drop.classList.add('over'); });
    drop.addEventListener('dragleave', function () { drop.classList.remove('over'); });
    drop.addEventListener('drop', function (e) {
      e.preventDefault(); drop.classList.remove('over');
      selected = (e.dataTransfer.files || [])[0] || null;
    });
    $('#ls-go', root).onclick = doImport;
  }

  // ------------------------------------------------------------ 路由
  async function route() {
    var h = location.hash.replace(/^#\/?/, '');
    if (window.TaskCenter) window.TaskCenter.stop();
    if (!h) {
      if (!S.lib) await loadLibrary();
      renderLibrary();
      return;
    }
    var qPos = h.indexOf('?');
    var parts = (qPos >= 0 ? h.slice(0, qPos) : h).split('/');
    if (parts[0] === 'jobs' && window.TaskCenter) {
      window.TaskCenter.route(parts, h);
      return;
    }
    if (parts[0] === 's' && parts[1]) {
      var sid = decodeURIComponent(parts[1]);
      if (!S.series || S.series.id !== sid) {
        await openSeries(sid);
      } else {
        renderSeries();
      }
      if (parts[2] === 'u' && parts[3]) {
        await openUnit(sid, decodeURIComponent(parts[3]));
      }
      return;
    }
    navigate('#/');
  }

  async function boot() {
    $('#btn-new').onclick = newSeriesModal;
    $('#btn-import').onclick = importModal;
    $('#btn-langstu').onclick = langstuModal;
    $('#btn-jobs').onclick = jobsModal;
    $('#btn-refresh').onclick = async function () {
      await withBusy('重扫资源库…', async function () {
        await api('/api/v1/rescan', { method: 'POST', body: '{}' });
        S.lib = await loadLibrary();
      });
      route();
      toast('已刷新');
    };
    try {
      await loadLibrary();
      await route();
    } catch (e) {
      $('#view').innerHTML = '<div class="empty"><b>连不上资源中心</b>' + esc(e.message) + '</div>';
    }
    window.addEventListener('hashchange', route);
    watchJobs();
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        var modal = $('#modal-root');
        if (modal.innerHTML) modal.innerHTML = '';
        else closeDrawer();
      }
    });
  }

  window.LinguaAdmin = {
    api: api, esc: esc, toast: toast, navigate: navigate,
    fmtDate: fmtDate, fmtEta: fmtEta, jobStatusLabel: jobStatusLabel,
    getLibrary: function () { return S.lib; },
    getJobs: function () { return S.jobs || []; },
    setJobs: function (jobs) { S.jobs = jobs || []; },
    updateBadge: updateJobBadge,
    refreshSeries: function (sid) {
      if (sid && S.series && S.series.id === sid) return openSeries(sid, true);
      return Promise.resolve();
    }
  };
  if (window.TaskCenter) window.TaskCenter.init(window.LinguaAdmin);

  document.addEventListener('DOMContentLoaded', boot);
})();
