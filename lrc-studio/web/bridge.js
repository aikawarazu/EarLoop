/* 传输适配层：桌面走 pywebview.api，浏览器走 /api/*。
   让同一套编辑器 UI 既能在桌面窗口里用，也能在 /studio/ 里用。 */
(function () {
  'use strict';

  var params = new URLSearchParams(location.search || '');
  var forced = params.get('mode');            // desktop | http | null
  var isDesktop = forced === 'desktop' ||
    (forced !== 'http' && !!(window.pywebview && window.pywebview.api));
  // 桌面/独立服务在根路径用 /api；挂到 Lingua Hub 的 /studio/ 下用 /studio-api
  var apiBase = location.pathname.indexOf('/studio') === 0 ? '/studio-api' : '/api';

  async function postJSON(method, payload) {
    var r = await fetch(apiBase + '/' + method, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {})
    });
    var data = {};
    try { data = await r.json(); } catch (e) { data = {}; }
    if (!r.ok) {
      var msg = (data.error && data.error.message) || data.message || ('HTTP ' + r.status);
      throw new Error(msg);
    }
    return data;
  }

  function upload(file) {
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      xhr.open('POST', apiBase + '/upload');
      xhr.setRequestHeader('X-File-Name', encodeURIComponent(file.name));
      xhr.onload = function () {
        var data = {};
        try { data = JSON.parse(xhr.responseText || '{}'); } catch (e) { data = {}; }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error((data.error && data.error.message) || data.message ||
          ('HTTP ' + xhr.status)));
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
      var settled = false;
      function done(paths) {
        if (settled) return;
        settled = true;
        input.remove();
        resolve(paths);
      }
      input.addEventListener('change', async function () {
        var paths = [];
        try {
          for (var i = 0; i < input.files.length; i++) {
            var up = await upload(input.files[i]);
            if (up && up.path) paths.push(up.path);
          }
        } catch (e) {
          if (window.__onEvent) {
            window.__onEvent('error', { message: String(e.message || e) });
          }
        }
        done(paths);
      });
      input.addEventListener('cancel', function () { done([]); });
      // 用户点了取消：部分浏览器不触发 change，用窗口重新获得焦点兜底
      var onFocus = function () {
        setTimeout(function () {
          if (!settled && (!input.files || !input.files.length)) done([]);
        }, 500);
        window.removeEventListener('focus', onFocus);
      };
      window.addEventListener('focus', onFocus);
      input.click();
    });
  }

  function download(name, text) {
    var blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
    return name;
  }

  var proxy = {
    env: function () { return postJSON('env'); },
    load: function (path) { return postJSON('load', { path: path }); },
    read_subtitle: function (path) { return postJSON('read_subtitle', { path: path }); },
    read_subtitle_text: function (text, name) {
      return postJSON('read_subtitle_text', { text: text, name: name });
    },
    align: function (path, opts) {
      return postJSON('align', Object.assign({ path: path }, opts || {}));
    },
    cancel_align: function () { return postJSON('cancel_align'); },
    probe: function (path) { return postJSON('probe', { path: path }); },
    ai_config: function () { return postJSON('ai_config'); },
    ai_save: function (patch) { return postJSON('ai_save', patch || {}); },
    ai_reset_prompts: function () { return postJSON('ai_reset_prompts'); },
    ai_models: function (baseUrl, apiKey) {
      return postJSON('ai_models', { baseUrl: baseUrl, apiKey: apiKey });
    },
    ai_test: function (patch) { return postJSON('ai_test', patch || {}); },
    ai_parse: function (payload) { return postJSON('ai_parse', payload || {}); },
    enrich: function (payload) { return postJSON('enrich', payload || {}); },
    ai_cancel: function () { return postJSON('ai_cancel'); },
    check: function (payload) { return postJSON('check', payload || {}); },
    export_pack: function (payload) { return postJSON('export_pack', payload || {}); },
    verify_dir: function (path) { return postJSON('verify_dir', { path: path }); },

    export_text: async function (payload) {
      var data = await postJSON('export_text', payload || {});
      if (data && data.text) {
        var name = (payload.name || 'subtitle') + '.' + (data.kind || payload.kind || 'lrc');
        download(name, data.text);
        return { cancelled: false, path: name, sentences: data.sentences, kind: data.kind };
      }
      return data;
    },

    pick_audio: function () {
      return pickFiles('audio/*,video/*,.mp3,.m4a,.wav,.flac,.ogg,.opus,.aac,.wma,' +
        '.mp4,.mkv,.mov,.avi,.webm,.m4v,.flv,.ts,.lrc,.srt,.vtt', true);
    },
    pick_subtitle: function () { return pickFiles('.lrc,.srt,.vtt', false); },
    pick_text: function () { return pickFiles('.txt,.md,.csv', false); },
    reveal: function () { return Promise.resolve(false); },
    upload: upload
  };

  function waitDesktop() {
    return new Promise(function (resolve) {
      if (window.pywebview && window.pywebview.api) return resolve(window.pywebview.api);
      var n = 0;
      var timer = setInterval(function () {
        if (window.pywebview && window.pywebview.api) {
          clearInterval(timer);
          resolve(window.pywebview.api);
        } else if (++n > 150) {
          clearInterval(timer);
          resolve(null);
        }
      }, 100);
      window.addEventListener('pywebviewready', function () {
        clearInterval(timer);
        resolve(window.pywebview.api);
      }, { once: true });
    });
  }

  function ready() {
    return isDesktop ? waitDesktop() : Promise.resolve(proxy);
  }

  function listenEvents() {
    if (isDesktop || typeof EventSource === 'undefined') return;
    try {
      var es = new EventSource(apiBase + '/events');
      ['progress', 'error', 'toast'].forEach(function (name) {
        es.addEventListener(name, function (e) {
          if (!window.__onEvent) return;
          var payload = {};
          try { payload = JSON.parse(e.data); } catch (err) { payload = {}; }
          window.__onEvent(name, payload);
        });
      });
    } catch (e) { /* 没有 SSE 也不影响主流程 */ }
  }

  window.LrcBridge = {
    isDesktop: isDesktop,
    ready: ready,
    proxy: proxy,
    upload: upload
  };

  if (!isDesktop) listenEvents();
})();
