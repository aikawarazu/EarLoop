const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const CODE = fs.readFileSync(path.join(__dirname, '../js/ingest.js'), 'utf8');

function loadIngest(overrides = {}) {
  const store = {};
  const context = {
    console,
    Promise,
    setTimeout,
    clearTimeout,
    URLSearchParams,
    location: {
      protocol: 'http:',
      origin: 'http://localhost:31366',
      href: 'http://localhost:31366/web/',
      hash: '',
    },
    navigator: { userAgent: 'Mozilla/5.0 (Windows NT 10.0) Chrome/120' },
    document: {
      readyState: 'loading',
      addEventListener() {},
      querySelector() { return null; },
      querySelectorAll() { return []; },
    },
    localStorage: {
      getItem(key) { return store[key] === undefined ? null : store[key]; },
      setItem(key, value) { store[key] = String(value); },
    },
    fetch: () => Promise.reject(new Error('offline')),
    LSync: {
      base() { return 'http://hub.local:31366'; },
      progressDevice() { return 'dev-1'; },
      importSeries() { return Promise.resolve({ id: 's1', units: [] }); },
    },
    LApp: {},
    ...overrides,
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(CODE, context);
  return context.LIngest;
}

function jsonResponse(data, ok = true) {
  return Promise.resolve({ ok, json: () => Promise.resolve(data) });
}

test('status labels and job details are user facing', () => {
  const api = loadIngest();
  assert.equal(api.statusText({ status: 'running', percent: 42.6 }), '处理中 43%');
  assert.equal(api.statusText({ status: 'queued' }), '排队中');
  assert.equal(api.statusText({ status: 'done', warningCount: 2 }), '完成 · 有提示');
  assert.equal(api.statusText({ status: 'failed' }), '失败');
  assert.equal(api.displayTitle({ name: '添加课程：我的视频' }), '我的视频');
  assert.equal(api.displayTitle({ result: { title: '结果标题' } }), '结果标题');
  assert.equal(api.errorText({ error: 'IngestError: 缺少 ffmpeg' }), '缺少 ffmpeg');
  assert.equal(api.fmtBytes(5 * 1024 * 1024), '5.0 MB');
  assert.equal(api.fmtBytes(900), '900 B');
});

test('task card stop action is labelled differently from the form cancel', () => {
  assert.match(CODE, /data-ingest-act="cancel"[^>]*>停止任务<\/button>/);
  assert.doesNotMatch(CODE, /data-ingest-act="cancel"[^>]*>取消<\/button>/);
  assert.match(CODE, /id="ingest-url-cancel"[^>]*>取消<\/button>/);
  assert.match(CODE, /id="ingest-file-cancel"[^>]*>取消<\/button>/);
});

test('warnings from result and unit states are deduplicated', () => {
  const api = loadIngest();
  const warnings = api.jobWarnings({
    result: { warnings: ['同一条', '第二条'] },
    unitStates: [{ warnings: [{ message: '同一条' }, { message: '第三条' }] }],
  });
  assert.deepEqual(Array.from(warnings), ['同一条', '第二条', '第三条']);
});

test('submit talks to the Hub serving the page and carries the device', async () => {
  const calls = [];
  const api = loadIngest({
    fetch(url, opts) {
      calls.push({ url, opts });
      if (url.endsWith('/api/v1/health')) return jsonResponse({ ok: true });
      return jsonResponse({ jobId: 'job-1', warnings: [] });
    },
  });

  const result = await api.submit({ url: 'https://example.com/clip.mp4', device: api.device() });

  assert.equal(result.jobId, 'job-1');
  assert.equal(calls[0].url, 'http://localhost:31366/api/v1/health');
  assert.equal(calls[1].url, 'http://localhost:31366/api/v1/ingest');
  assert.equal(calls[1].opts.method, 'POST');
  const body = JSON.parse(calls[1].opts.body);
  assert.equal(body.url, 'https://example.com/clip.mp4');
  assert.equal(body.device.id, 'dev-1');
  assert.match(body.device.name, /Windows/);
});

test('falls back to the configured Hub when same-origin health fails', async () => {
  const calls = [];
  const api = loadIngest({
    fetch(url, opts) {
      calls.push({ url, opts });
      if (url.endsWith('/api/v1/health')) return jsonResponse({}, false);
      return jsonResponse({ jobId: 'job-2' });
    },
  });

  assert.equal(await api.hubBase(), 'http://hub.local:31366');
  await api.submit({ url: 'https://example.com/a.mp4' });
  assert.equal(calls[1].url, 'http://hub.local:31366/api/v1/ingest');
});

test('upload uses XHR with file name and reports progress', async () => {
  const progress = [];
  let seenUrl = '';
  let seenName = '';
  let sent = null;

  class FakeXHR {
    constructor() { this.upload = {}; }
    open(method, url) { this.method = method; seenUrl = url; }
    setRequestHeader(key, value) { if (key === 'X-File-Name') seenName = value; }
    send(file) {
      sent = file;
      this.upload.onprogress({ lengthComputable: true, loaded: 5, total: 10 });
      this.status = 201;
      this.responseText = JSON.stringify({ fileId: 'inbox/x/clip.mp4' });
      this.onload();
    }
  }

  const api = loadIngest({
    XMLHttpRequest: FakeXHR,
    fetch(url) {
      if (url.endsWith('/api/v1/health')) return jsonResponse({ ok: true });
      return jsonResponse({});
    },
  });

  const file = { name: 'clip.mp4', size: 1024 };
  const result = await api.uploadFile(file, (ratio) => progress.push(ratio));

  assert.equal(result.fileId, 'inbox/x/clip.mp4');
  assert.equal(seenUrl, 'http://localhost:31366/api/v1/upload');
  assert.equal(seenName, 'clip.mp4');
  assert.equal(sent, file);
  assert.deepEqual(progress, [0.5]);
});

test('adopts the Hub origin for the personal base when served by the Hub', async () => {
  let setTo = '';
  let pushed = false;
  const api = loadIngest({
    setTimeout: () => 0,
    clearTimeout: () => {},
    LSync: {
      base() { return 'http://langsync.local:31366'; },
      setBase(url) { setTo = url; return url; },
      pushProgress() { pushed = true; return Promise.resolve(); },
      progressDevice() { return 'dev-1'; },
    },
    fetch(url) {
      if (url.endsWith('/api/v1/health')) return jsonResponse({ ok: true });
      if (url.includes('/api/v1/jobs?op=ingest')) return jsonResponse({ jobs: [] });
      return jsonResponse({});
    },
  });

  api.init();
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(setTo, 'http://localhost:31366');
  assert.equal(pushed, true);
});

test('hub token from the page URL is sent with ingest requests', async () => {
  const calls = [];
  const api = loadIngest({
    location: {
      protocol: 'http:', origin: 'http://localhost:31366',
      href: 'http://localhost:31366/web/?token=abc', search: '?token=abc', hash: '',
    },
    fetch(url, opts) {
      calls.push({ url, opts });
      if (url.endsWith('/api/v1/health')) return jsonResponse({ ok: true });
      return jsonResponse({ jobId: 'j1', status: 'queued', ok: true });
    },
  });

  await api.submit({ url: 'http://example.com/a.mp4' });

  const req = calls.find((c) => c.url.endsWith('/api/v1/ingest'));
  assert.ok(req);
  assert.equal(req.opts.headers['X-Lingua-Token'], 'abc');
});

test('HTTP errors surface the server message', async () => {
  const api = loadIngest({
    fetch(url) {
      if (url.endsWith('/api/v1/health')) return jsonResponse({ ok: true });
      return jsonResponse({ error: { message: '缺少 yt-dlp' } }, false);
    },
  });
  await assert.rejects(() => api.submit({ url: 'https://example.com/page' }), /缺少 yt-dlp/);
});

test('a stalled Hub times out instead of spinning on「正在提交…」', async () => {
  const api = loadIngest({
    AbortController,
    fetch(url, opts) {
      if (url.endsWith('/api/v1/health')) return jsonResponse({ ok: true });
      // 弱网：请求一直不返回，只能靠超时兜底
      return new Promise((resolve, reject) => {
        opts.signal.addEventListener('abort', () => {
          const err = new Error('aborted');
          err.name = 'AbortError';
          reject(err);
        });
      });
    },
  });
  await assert.rejects(
    () => api.requestJSON('/api/v1/ingest', { method: 'POST', body: {}, timeout: 1200 }),
    /Hub 1 秒没有响应/
  );
});

test('a cancelled request stops waiting right away', async () => {
  const api = loadIngest({
    AbortController,
    fetch(url, opts) {
      if (url.endsWith('/api/v1/health')) return jsonResponse({ ok: true });
      return new Promise((resolve, reject) => {
        opts.signal.addEventListener('abort', () => {
          const err = new Error('aborted');
          err.name = 'AbortError';
          reject(err);
        });
      });
    },
  });
  const controller = new AbortController();
  const pending = api.requestJSON('/api/v1/ingest', { body: {}, signal: controller.signal });
  await new Promise((resolve) => setImmediate(resolve));
  controller.abort();
  await assert.rejects(() => pending, /已取消/);
});

test('leaving the page while a submit is running asks for confirmation', () => {
  const listeners = {};
  const api = loadIngest({
    // init 会挂任务轮询；这里把定时器打桩，避免测试进程被轮询句柄挂住
    setTimeout: () => 0,
    clearTimeout: () => {},
    addEventListener(type, fn) { listeners[type] = fn; },
    fetch() { return jsonResponse({ jobs: [] }); },
  });
  api.init();
  const guard = listeners.beforeunload;
  assert.equal(typeof guard, 'function');
  // 没有进行中的提交时不管
  assert.equal(guard({ preventDefault() {}, returnValue: '' }), undefined);

  const st = api._state();
  st.flow = { kind: 'file', stopped: false };
  try {
    const event = { preventDefault() {}, returnValue: '' };
    const text = guard(event);
    assert.match(String(text), /离开/);
    assert.equal(event.returnValue, text);
  } finally {
    st.flow = null;
  }
});

test('cancelled jobs stop claiming the last running step', () => {
  const api = loadIngest();
  // 旧的 job.detail 还停在最后一步，不能继续展示
  const cancelled = api.jobDetail({
    status: 'cancelled', detail: '正在读取时长与音轨…', summary: '',
  });
  assert.doesNotMatch(cancelled, /正在读取时长与音轨/);
  assert.match(cancelled, /已取消/);
  assert.match(api.jobDetail({ status: 'cancelling', detail: '正在读取时长与音轨…' }), /停止/);
  assert.match(api.jobDetail({ status: 'interrupted' }), /中断/);
  assert.match(api.jobDetail({ status: 'running', detail: '正在读取时长与音轨…' }), /正在读取时长与音轨/);
});
