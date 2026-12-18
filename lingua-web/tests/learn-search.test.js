const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function createLearn({ units, episodes = {} } = {}) {
  const elements = new Map();
  const getElement = (selector) => {
    if (!elements.has(selector)) elements.set(selector, { innerHTML: '', textContent: '', classList: { contains() { return false; } } });
    return elements.get(selector);
  };
  const course = { id: 'c1', title: 'Course', units };
  const state = { settings: {}, units: {}, vocab: [], mistakes: [] };
  const calls = [];
  const context = {
    console,
    Promise,
    Blob,
    URL,
    setTimeout,
    clearTimeout,
    navigator: { onLine: true },
    location: { href: 'http://localhost/' },
    document: {
      querySelector: getElement,
      activeElement: null,
      addEventListener() {},
    },
    addEventListener() {},
    LCore: {
      state() { return state; },
      listCourses() { return Promise.resolve(['c1']); },
      getCourse() { return Promise.resolve({ pkg: course, base: 'http://localhost/' }); },
      normalizePackage(pkg) { return pkg; },
      getSubTracks(unit) { return unit.subtitleDefs || []; },
      loadMediaText() { return Promise.resolve(''); },
      saveMedia() { return Promise.resolve(); },
      toSegments(rows) { return rows; },
      parseSubtitle() { return []; },
    },
    LSync: {
      ensureEpisode(_course, unit) {
        calls.push(unit.id);
        const episode = episodes[unit.id];
        if (episode) unit.subtitleDefs = [{ segments: episode }];
        unit.lazy = false;
        return Promise.resolve(unit);
      },
    },
    LApp: {
      esc(value) { return String(value || ''); },
      fmt(value) { return String(value || ''); },
      toast() {},
      showView() {},
      ctx() { return {}; },
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/learn.js'), 'utf8'), context);
  return { learn: context.LLearn, calls, getElement };
}

test('full-text search loads lazy episode subtitles before indexing', async () => {
  const lazy = { id: 'u1', title: 'Lazy lesson', lazy: true, subtitleDefs: [] };
  const { learn, calls } = createLearn({
    units: [lazy],
    episodes: { u1: [{ start: 0, end: 1, en: 'A needle in the subtitle', zh: '' }] },
  });

  const results = await learn.search('needle', true);

  assert.deepEqual(calls, ['u1']);
  assert.equal(results.length, 1);
  assert.equal(results[0].kind, '字幕');
  assert.equal(results[0].uid, 'u1');
});

test('full-text search keeps non-lazy lessons offline and does not fetch episodes', async () => {
  const local = {
    id: 'u1',
    title: 'Local lesson',
    lazy: false,
    subtitleDefs: [{ segments: [{ start: 0, end: 1, en: 'Local needle', zh: '' }] }],
  };
  const { learn, calls } = createLearn({ units: [local] });

  const results = await learn.search('needle', true);

  assert.deepEqual(calls, []);
  assert.equal(results.length, 1);
});
