const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function loadSync(coreOverrides = {}) {
  const context = {
    console,
    Promise,
    setTimeout,
    clearTimeout,
    location: { href: 'http://localhost/' },
    LCore: {
      state() { return { sync: {}, settings: {} }; },
      getEpisode() { return Promise.resolve(null); },
      saveCourse() { return Promise.resolve(); },
      ...coreOverrides,
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);
  return context.LSync;
}

function unit(id, tracks) {
  return { id, index: 1, title: id, tracks, subtitleDefs: [] };
}

test('backend course listing uses the explicitly tested server address', async () => {
  const urls = [];
  const context = {
    console,
    Promise,
    setTimeout,
    clearTimeout,
    location: { href: 'http://localhost/' },
    fetch(url) {
      urls.push(url);
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ courses: [] }) });
    },
    LCore: { state() { return { sync: { base: 'http://old.local' }, settings: {} }; } },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  await context.LSync.listBackendCourses({ base: 'http://new.local/' });

  assert.deepEqual(urls, ['http://new.local/api/courses']);
});

test('series import can target the Hub serving the page', async () => {
  const urls = [];
  const normalized = [];
  const saved = [];
  const context = {
    console,
    Promise,
    setTimeout,
    clearTimeout,
    location: { href: 'http://localhost/' },
    fetch(url) {
      urls.push(url);
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ id: 's1', title: 'S1', units: [] }) });
    },
    LCore: {
      state() { return { sync: { base: 'http://old.local' }, settings: {} }; },
      normalizePackage(pkg, base) { normalized.push(base); return { ...pkg, units: [], syncBase: base }; },
      saveCourse(id, payload) { saved.push([id, payload.base]); return Promise.resolve(); },
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  await context.LSync.importSeries('s1', { base: 'http://127.0.0.1:31366/' });

  assert.deepEqual(urls, ['http://127.0.0.1:31366/api/series/s1']);
  assert.deepEqual(normalized, ['http://127.0.0.1:31366/library/s1/']);
  assert.deepEqual(saved, [['s1', 'http://127.0.0.1:31366/library/s1/']]);
});

test('backend course import uses the tested server for requests and relative assets', async () => {
  const urls = [];
  const normalized = [];
  const context = {
    console,
    Promise,
    setTimeout,
    clearTimeout,
    location: { href: 'http://localhost/' },
    fetch(url) {
      urls.push(url);
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ id: 'course', units: [] }) });
    },
    LCore: {
      state() { return { sync: { base: 'http://old.local' }, settings: {} }; },
      normalizePackage(pkg, base) { normalized.push(base); return { ...pkg, units: [] }; },
      saveCourse() { return Promise.resolve(); },
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  await context.LSync.importBackendCourse('folder/course.json', { base: 'http://new.local/' });

  assert.deepEqual(urls, ['http://new.local/api/course?path=folder%2Fcourse.json']);
  assert.deepEqual(normalized, ['http://new.local/library/course/']);
});

test('persisted series keeps delivery metadata', async () => {
  let saved = null;
  const sync = loadSync({
    saveCourse(id, payload) { saved = payload; return Promise.resolve(); },
  });
  await sync.persistCourse({
    id: 's1', title: 'S1', subtitle: '', mediaKind: 'audio',
    cover: '', delivery: 'external', source: null, groups: [],
    revision: 'r1', updatedAt: '', methods: [], units: [],
  });
  assert.equal(saved.pkg.delivery, 'external');
});

test('series download reports partial failures instead of only a total count', async () => {
  const sync = loadSync();
  const progress = [];
  const course = {
    id: 'series',
    origin: 'import',
    units: [unit('good', [{ url: 'idb:sync:series/good/a.mp3' }]), unit('bad', [])],
  };

  const result = await sync.downloadSeries(course, (event) => progress.push(event));

  assert.equal(result.total, 2);
  assert.equal(result.succeeded, 1);
  assert.equal(result.failed, 1);
  assert.match(result.errors[0].message, /没有媒体/);
  assert.equal(progress.some((event) => event.error), true);
});

test('offline course rewrite preserves subtitle pack ownership and metadata', async () => {
  let saved;
  const sync = loadSync({ saveCourse(_id, record) { saved = record; return Promise.resolve(); } });
  const segmentation = { mode: 'manual', paragraphs: [{ start: 0, end: 2 }] };
  const subtitle = {
    id: 'explained', label: '讲解字幕', lrc: 'subtitles/u001.lrc', audioIndex: 1,
    version: 4, sha256: 'source-sha', segmentation,
  };
  const course = {
    id: 'series',
    origin: 'import',
    units: [{
      ...unit('one', [
        { url: 'idb:sync:series/one/a.mp3', lrc: 'a.lrc' },
        { url: 'idb:sync:series/one/b.mp3', lrc: 'b.lrc' },
      ]),
      subtitleDefs: [subtitle, { id: 'first', label: '第一轨', lrc: 'first.lrc', audioIndex: 0 }],
    }],
  };

  await sync.downloadSeries(course);

  assert.equal(saved.pkg.schemaVersion, 2);
  assert.equal(saved.pkg.units[0].subtitles.length, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(saved.pkg.units[0].audio[0].subtitles[0])), {
    id: 'first', label: '第一轨', lrc: 'first.lrc', audioIndex: 0,
    version: '', sha256: '', segmentation: null, segments: null,
  });
  assert.deepEqual(JSON.parse(JSON.stringify(saved.pkg.units[0].audio[1].subtitles[0])), {
    ...subtitle, segments: null,
  });
});

test('series download reports complete success when every episode is cached', async () => {
  const sync = loadSync();
  const course = {
    id: 'series',
    origin: 'import',
    units: [unit('one', [{ url: 'idb:sync:series/one/a.mp3' }]), unit('two', [{ url: 'idb:sync:series/two/a.mp3' }])],
  };

  const result = await sync.downloadSeries(course);

  assert.equal(result.total, 2);
  assert.equal(result.succeeded, 2);
  assert.equal(result.failed, 0);
  assert.equal(result.errors.length, 0);
});


test('manifest import stores a subscription and pending counter works', async () => {
  const st = { sync: { base: 'http://nas.local:31366' }, settings: {} };
  let saved = 0;
  const manifest = { kind: 'lingua-resource', id: 'demo', title: 'Demo', unitCount: 2,
                     version: '1.0.0', rev: 'abc', bytes: 10, files: [{ path: 'a.json' }] };
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: { href: 'http://localhost/' },
    fetch() { return Promise.resolve({ ok: true, json: () => Promise.resolve(manifest) }); },
    LCore: {
      state() { return st; },
      save() { saved += 1; },
      getEpisode() { return Promise.resolve(null); },
      saveCourse() { return Promise.resolve(); },
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);
  const sync = context.LSync;
  const result = await sync.importManifest('https://cdn.example/demo/manifest.json');
  assert.equal(result.title, 'Demo');
  assert.equal(result.files, 1);
  assert.equal(sync.listSources().length, 1);
  assert.ok(saved > 0);
  sync.markPending();
  sync.markPending();
  assert.equal(st.sync.pending, 2);
  sync.clearPending();
  assert.equal(st.sync.pending, 0);
});

test('resourceBase falls back to personal base and loads runtime config', async () => {  const st = { sync: { base: 'http://nas.local:31366/' }, settings: {} };
  const urls = [];
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: { href: 'http://localhost/' },
    fetch(url) {
      urls.push(url);
      return Promise.resolve({ ok: true, json: () => Promise.resolve({
        profile: 'public',
        site: { resourceBase: 'https://cdn.example/' },
        features: { admin: false }
      }) });
    },
    LCore: {
      state() { return st; },
      save() {},
      getEpisode() { return Promise.resolve(null); },
      saveCourse() { return Promise.resolve(); }
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);
  const sync = context.LSync;
  assert.equal(sync.resourceBase(), 'http://nas.local:31366');
  const conf = await sync.loadRuntimeConfig();
  assert.deepEqual(urls, ['http://nas.local:31366/api/v1/health']);
  assert.equal(conf.profile, 'public');
  assert.equal(conf.resourceBase, 'https://cdn.example');
  assert.equal(conf.personalBase, 'http://nas.local:31366');
  assert.equal(conf.features.admin, false);
});

test('progress push records its own timestamp instead of faking a material sync', async () => {
  const st = {
    sync: { base: 'http://nas.local:31366', lastSync: 0 }, settings: {},
    units: {}, stats: { days: {} }, favorites: [], playlists: [],
    favDeleted: {}, playlistDeleted: {}, playlistRefDeleted: {},
  };
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: { href: 'http://localhost/' },
    navigator: { platform: 'test' },
    localStorage: { getItem() { return 'web-test'; }, setItem() {} },
    fetch() { return Promise.resolve({ ok: true, json: () => Promise.resolve({ doc: {} }) }); },
    LCore: {
      state() { return st; },
      save() {},
      dayStats() { return {}; },
      unitState() { return {}; },
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  await context.LSync.pushProgress();

  assert.equal(st.sync.lastSync, 0);
  assert.ok(st.sync.lastProgressSync > 0);
});

/* ---------- 跨端进度：posMs 必须与 posAt 一起走 ---------- */

function loadProgressSync(st) {
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: { href: 'http://localhost/' },
    navigator: { platform: 'test' },
    localStorage: { getItem() { return 'web-test'; }, setItem() {} },
    fetch() { return Promise.resolve({ ok: true, json: () => Promise.resolve({ doc: {} }) }); },
    LCore: {
      state() { return st; },
      save() {},
      dayStats() { return {}; },
      unitState(cid, uid) {
        st.units = st.units || {};
        const key = cid + '::' + uid;
        if (!st.units[key]) st.units[key] = { pos: 0, done: false, lastAt: 0, notes: {}, vocab: [], seconds: 0 };
        return st.units[key];
      },
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);
  return context.LSync;
}

test('progress payload carries posMs for both units and last', () => {
  const st = {
    sync: {}, settings: {}, stats: { days: {} },
    favorites: [], playlists: [], favDeleted: {}, playlistDeleted: {}, playlistRefDeleted: {},
    units: {
      'nce1::u006': { pos: 5.754, seg: 3, done: false, lastAt: 1700000000000 }
    },
  };
  const sync = loadProgressSync(st);
  const doc = sync.buildProgressDoc();
  assert.equal(doc.units['nce1|u006'].posMs, 5754);
  assert.equal(doc.units['nce1|u006'].posAt, 1700000000000);
  // last 也要带位置：只带 seg 时手机只能回到句首
  assert.equal(doc.last.posMs, 5754);
  assert.equal(doc.last.seg, 3);
});

test('legacy document without posMs keeps the local resume position', () => {
  const st = {
    sync: {}, settings: {}, stats: { days: {} },
    favorites: [], playlists: [], favDeleted: {}, playlistDeleted: {}, playlistRefDeleted: {},
    units: { 'nce1::u006': { pos: 5.754, seg: 3, done: false, lastAt: 100 } },
  };
  const sync = loadProgressSync(st);
  // Android v0.2.0 的载荷：只有 seg + posAt
  sync.applyProgressDoc({
    units: { 'nce1|u006': { seg: 4, posAt: 200 } },
    last: { courseId: 'nce1', unitId: 'u006', seg: 4, at: 200 },
  });
  assert.equal(st.units['nce1::u006'].pos, 5.754);
  assert.equal(st.units['nce1::u006'].seg, 4);
});

test('explicit zero posMs from the server resets the local resume position', () => {
  // Android 播完一课后显式上报 posMs=0（posAt 有效），另一端的续播也要归零
  const st = {
    sync: {}, settings: {}, stats: { days: {} },
    favorites: [], playlists: [], favDeleted: {}, playlistDeleted: {}, playlistRefDeleted: {},
    units: { 'nce1::u006': { pos: 5.754, seg: 3, done: false, lastAt: 100 } },
  };
  const sync = loadProgressSync(st);
  sync.applyProgressDoc({
    units: { 'nce1|u006': { seg: 4, posMs: 0, posAt: 200 } },
  });
  assert.equal(st.units['nce1::u006'].pos, 0);
  assert.equal(st.units['nce1::u006'].posAt, 200);
});

test('server posMs restores second-level resume and last position', () => {
  const st = {
    sync: {}, settings: {}, stats: { days: {} },
    favorites: [], playlists: [], favDeleted: {}, playlistDeleted: {}, playlistRefDeleted: {},
    units: {},
  };
  const sync = loadProgressSync(st);
  sync.applyProgressDoc({
    units: { 'nce1|u007': { seg: 5, posMs: 6120, posAt: 300 } },
    last: { courseId: 'nce1', unitId: 'u007', seg: 5, posMs: 6120, at: 300 },
  });
  assert.equal(st.units['nce1::u007'].pos, 6.12);
  assert.equal(st.units['nce1::u007'].posAt, 300);
  // vm 里创建的对象与宿主持有不同原型，逐字段比较
  const last = st.sync.last;
  assert.deepEqual(
    { courseId: last.courseId, unitId: last.unitId, seg: last.seg, posMs: last.posMs, at: last.at },
    { courseId: 'nce1', unitId: 'u007', seg: 5, posMs: 6120, at: 300 }
  );
});


test('merging a fresh episode keeps the offline idb: media reference', () => {
  const LSync = loadSync({
    normalizePackage(pkg) {
      return {
        units: (pkg.units || []).map((u) => ({
          id: u.id,
          tracks: (u.audio || []).map((a) => ({ url: a.url, label: a.label, srcUrl: a.srcUrl || '' })),
          subtitleDefs: [], segments: null,
        })),
      };
    },
  });
  const course = { id: 'c1', syncBase: 'http://hub/library/c1/' };
  const media = 'http://hub/library/c1/media/lesson.mp4';
  const u = unit('u1', [{ url: 'idb:sync:c1/u1/lesson.mp4', cached: true, srcUrl: media }]);

  LSync.mergeEpisode(course, u, { id: 'u1', audio: [{ url: media, label: '原声' }], subtitles: [] });
  assert.equal(u.tracks[0].url, 'idb:sync:c1/u1/lesson.mp4',
    '断网刷新时不能把已缓存的 idb: 引用覆盖成网络地址');
  assert.equal(u.tracks[0].cached, true);
});

test('a changed episode media url drops the stale offline blob', () => {
  const LSync = loadSync({
    normalizePackage(pkg) {
      return {
        units: (pkg.units || []).map((u) => ({
          id: u.id,
          tracks: (u.audio || []).map((a) => ({ url: a.url, label: a.label, srcUrl: a.srcUrl || '' })),
          subtitleDefs: [], segments: null,
        })),
      };
    },
  });
  const course = { id: 'c1', syncBase: 'http://hub/library/c1/' };
  const u = unit('u1', [{
    url: 'idb:sync:c1/u1/lesson.mp4', cached: true,
    srcUrl: 'http://hub/library/c1/media/lesson.mp4',
  }]);

  LSync.mergeEpisode(course, u, {
    id: 'u1',
    audio: [{ url: 'http://hub/library/c1/media/lesson-v2.mp4', label: '原声' }],
    subtitles: [],
  });
  assert.equal(u.tracks[0].url, 'http://hub/library/c1/media/lesson-v2.mp4');
  assert.notEqual(u.tracks[0].cached, true);
});

test('catalog listing maps subtitleUnits and sizeBytes when present', async () => {
  const state = { sync: { base: 'http://hub.local', storageBackend: 'oss' }, settings: {} };
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: { href: 'http://localhost/' },
    fetch(url) {
      if (url.endsWith('/api/v1/catalog')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({
          revision: 'r', series: [{
            seriesId: 's1', title: 'S1', episodeCount: 3, subtitleUnits: 2,
            sizeBytes: 2097152, rev: 'rev1', releaseId: 'rel9',
            entryUrl: 'http://oss.example/courses/s1/releases/rel9/entry.json',
          }],
        }) });
      }
      return Promise.reject(new Error('unexpected ' + url));
    },
    LCore: { state() { return state; }, save() {} },
  };
  context.window = context; context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  const list = await context.LSync.listBackendCourses();
  assert.equal(list[0].subtitleUnits, 2);
  assert.equal(list[0].size, 2097152);
  assert.equal(list[0].units, 3);
});

test('runtime config falls back to same-origin hub when langsync.local is unreachable', async () => {
  const state = {
    sync: { base: 'http://langsync.local:31366' },
    settings: { syncBase: 'http://langsync.local:31366' },
  };
  const urls = [];
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: {
      protocol: 'http:',
      origin: 'http://127.0.0.1:31477',
      href: 'http://127.0.0.1:31477/web/',
    },
    fetch(url) {
      urls.push(url);
      if (url.startsWith('http://langsync.local')) return Promise.reject(new Error('blocked'));
      return Promise.resolve({ ok: true, json: () => Promise.resolve({
        profile: 'dev',
        site: { resourceBase: 'http://127.0.0.1:31477' },
        storage: { backend: 'oss' },
        features: {},
      }) });
    },
    LCore: {
      state() { return state; },
      save() {},
    },
  };
  context.window = context; context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  const conf = await context.LSync.loadRuntimeConfig();
  assert.deepEqual(urls, [
    'http://langsync.local:31366/api/v1/health',
    'http://127.0.0.1:31477/api/v1/health',
  ]);
  assert.equal(conf.storageBackend, 'oss');
  assert.equal(state.sync.base, 'http://127.0.0.1:31477');
  assert.equal(state.settings.syncBase, 'http://127.0.0.1:31477');
});

test('catalog mode lists pointers and imports entry JSON straight from OSS', async () => {
  const state = { sync: { base: 'http://hub.local', storageBackend: 'oss' }, settings: {} };
  const urls = [];
  const saved = [];
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: { href: 'http://localhost/' },
    fetch(url) {
      urls.push(url);
      if (url.endsWith('/api/v1/catalog')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({
          revision: 'cat-rev', series: [{
            seriesId: 's1', title: 'S1', episodeCount: 1, rev: 'r1',
            releaseId: 'rel1', entryUrl: 'http://oss.example/courses/s1/releases/rel1/entry.json',
          }],
        }) });
      }
      if (url === 'http://oss.example/courses/s1/releases/rel1/entry.json') {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({
          schemaVersion: 3, seriesId: 's1', releaseId: 'rel1', rev: 'r1',
          title: 'S1', units: [{ id: 'u1', entry: 'http://oss.example/courses/s1/releases/rel1/units/u1.json' }],
        }) });
      }
      return Promise.reject(new Error('unexpected ' + url));
    },
    LCore: {
      state() { return state; },
      save() {},
      normalizePackage(pkg, base) {
        return {
          id: pkg.id, title: pkg.title, syncBase: base, units: (pkg.units || []).map((u) => ({
            id: u.id, entryUrl: u.entry || '', tracks: [], subtitleDefs: [], lazy: true,
          })),
        };
      },
      saveCourse(id, payload) { saved.push([id, payload.base, payload.releaseId]); return Promise.resolve(); },
    },
  };
  context.window = context; context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  const list = await context.LSync.listBackendCourses();
  assert.deepEqual(urls, ['http://hub.local/api/v1/catalog']);
  assert.equal(list[0].id, 's1');
  assert.equal(list[0].path, 'http://oss.example/courses/s1/releases/rel1/entry.json');
  assert.equal(list[0].displayPath, 'release rel1');
  // 旧 catalog 条目没有统计字段时保持 null，界面不能显示成「逐句 0 · 0.0 MB」
  assert.equal(list[0].subtitleUnits, null);
  assert.equal(list[0].size, null);

  const course = await context.LSync.importSeries('s1');
  assert.deepEqual(urls, [
    'http://hub.local/api/v1/catalog',
    'http://hub.local/api/v1/catalog',
    'http://oss.example/courses/s1/releases/rel1/entry.json',
  ]);
  assert.equal(course.units[0].entryUrl, 'http://oss.example/courses/s1/releases/rel1/units/u1.json');
  assert.deepEqual(saved, [[
    's1', 'http://oss.example/courses/s1/releases/rel1/', 'rel1',
  ]]);
});

test('catalog episode fetch reads unit JSON directly from OSS entry URL', async () => {
  const state = { sync: { base: 'http://hub.local', storageBackend: 'oss' }, settings: {} };
  const urls = [];
  const context = {
    console, Promise, setTimeout, clearTimeout,
    location: { href: 'http://localhost/' },
    fetch(url) {
      urls.push(url);
      if (url === 'http://oss.example/courses/s1/releases/rel1/units/u1.json') {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({
          id: 'u1', rev: 'r1', audio: [{ url: 'http://oss.example/assets/a.m4a', label: '原声' }],
          subtitles: [], contentRef: 'http://oss.example/assets/c.json',
        }) });
      }
      return Promise.reject(new Error('unexpected ' + url));
    },
    LCore: {
      state() { return state; },
      save() {},
      getEpisode() { return Promise.resolve(null); },
      saveEpisode() { return Promise.resolve(); },
      normalizePackage(pkg, base) {
        const u = pkg.units[0];
        return {
          units: [{
            id: u.id,
            tracks: (u.audio || []).map((a) => ({ url: a.url, lrc: '', srcUrl: '' })),
            subtitleDefs: [], segments: null,
            entryUrl: u.entry || '',
            contentRef: u.contentRef || '',
            content: u.content || null,
          }],
        };
      },
    },
  };
  context.window = context; context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/sync.js'), 'utf8'), context);

  const course = { id: 's1', syncBase: 'http://oss.example/courses/s1/releases/rel1/' };
  const u = {
    id: 'u1', tracks: [], subtitleDefs: [],
    entryUrl: 'http://oss.example/courses/s1/releases/rel1/units/u1.json',
  };
  await context.LSync.ensureEpisode(course, u);
  assert.deepEqual(urls, ['http://oss.example/courses/s1/releases/rel1/units/u1.json']);
  assert.equal(u.tracks[0].url, 'http://oss.example/assets/a.m4a');
  assert.equal(u.contentRef, 'http://oss.example/assets/c.json');
});
