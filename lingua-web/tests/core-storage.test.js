const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function createStorage(storedSettings = {}) {
  const stores = new Map();
  let closeCalls = 0;
  let deleteCalls = 0;
  function getStore(name) {
    if (!stores.has(name)) stores.set(name, new Map());
    return stores.get(name);
  }
  const database = {
    close() { closeCalls++; },
    transaction(name) {
      const store = getStore(name);
      return {
        objectStore() {
          return {
            put(value, key) { store.set(key, value); },
            get(key) { return { set onsuccess(fn) { fn({ result: store.get(key) }); }, set onerror(_) {} }; },
            getAllKeys() { return { set onsuccess(fn) { fn({ result: [...store.keys()] }); }, set onerror(_) {} }; },
            delete(key) { store.delete(key); },
            clear() { store.clear(); },
          };
        },
        set oncomplete(fn) { fn(); },
        set onerror(_) {},
      };
    },
  };
  const indexedDB = {
    open() {
      const request = {
        result: database,
        set onsuccess(fn) { fn(); },
        set onerror(_) {},
        set onupgradeneeded(_) {},
      };
      return request;
    },
    deleteDatabase() {
      deleteCalls++;
      stores.clear();
      const request = { set onsuccess(fn) { fn(); }, set onerror(_) {} };
      return request;
    },
  };
  const context = {
    console, Promise, indexedDB, URL,
    localStorage: {
      getItem() { return JSON.stringify({ settings: storedSettings }); },
      setItem() {},
    },
    location: { href: 'http://localhost/' },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/core.js'), 'utf8'), context);
  return {
    core: context.LCore,
    stores,
    get closeCalls() { return closeCalls; },
    get deleteCalls() { return deleteCalls; },
  };
}

test('canonical LRC sentences expand multi-tag lines and drop zero-length duplicates', () => {
  const storage = createStorage();
  const expanded = storage.core.toSegments(storage.core.parseLrc(
    '[00:03.00][00:01.00]Repeat | 重复',
  ));
  const deduplicated = storage.core.toSegments(storage.core.parseLrc(
    '[00:01.00]First | 第一\n[00:01.00]Second | 第二\n[00:02.00]Third | 第三',
  ));
  const shortTimestamp = storage.core.toSegments(storage.core.parseLrc(
    '[01:2.5]Short timestamp | 短时间',
  ));

  assert.deepEqual(JSON.parse(JSON.stringify(expanded.map((s) => [s.index, s.start, s.end, s.en, s.zh]))), [
    [0, 1, 2.98, 'Repeat', '重复'],
    [1, 3, 7, 'Repeat', '重复'],
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(deduplicated.map((s) => [s.index, s.start, s.end, s.en]))), [
    [0, 1, 1.98, 'Second'],
    [1, 2, 6, 'Third'],
  ]);
  assert.equal(shortTimestamp[0].start, 62.5);
});

test('explicit chapter indexes reject coercible non-number values', () => {
  const storage = createStorage();
  const segments = Array.from({ length: 4 }, (_, i) => ({ start: i, end: i + 1 }));
  for (const value of [null, '', false, true, '1']) {
    const chapters = storage.core.buildChapters(segments, {
      chapters: [{ start: value, end: 2, label: '上' }, { start: 2, end: 4, label: '下' }],
    });
    assert.deepEqual(JSON.parse(JSON.stringify(chapters)), [
      { start: 0, end: 4, label: '第 1 章' },
    ]);
  }
});

test('saved word highlighting preference is preserved', () => {
  const storage = createStorage({ wordHighlight: true, wordOffset: 120 });

  assert.equal(storage.core.state().settings.wordHighlight, true);
  assert.equal(storage.core.state().settings.wordOffset, 120);
});

test('CEFR levels default to all and unlabeled entries stay visible', () => {
  const storage = createStorage();
  assert.deepEqual(Array.from(storage.core.levelsEnabled()), ['A1', 'A2', 'B1', 'B2', 'C1', 'C2']);
  assert.equal(storage.core.levelEnabled(''), true, 'legacy entries without level must show');
  storage.core.setLevelEnabled('C1', false);
  assert.equal(storage.core.levelEnabled('C1'), false);
  const items = [{ level: 'C1' }, { level: 'A1' }, {}, null];
  const filtered = Array.from(storage.core.filterByLevel(items));
  assert.equal(filtered.length, 2);
  assert.equal(filtered[0].level, 'A1');
  assert.deepEqual(filtered[1], {});
});

test('clearing cached data removes media and episode stores but preserves courses', async () => {
  const storage = createStorage();
  await storage.core.saveMedia('lesson.mp3', 'media');
  await storage.core.saveEpisode('series', 'u001', { subtitles: [] });
  await storage.core.saveCourse('series', { units: [] });

  await storage.core.clearMediaCache();

  assert.equal(storage.stores.get('media').size, 0);
  assert.equal(storage.stores.get('episodes').size, 0);
  assert.equal(storage.stores.get('courses').size, 1);
});

test('clearing all data closes and deletes the database', async () => {
  const storage = createStorage();
  await storage.core.saveCourse('series', { units: [] });

  await storage.core.clearAllData();

  assert.equal(storage.closeCalls, 1);
  assert.equal(storage.deleteCalls, 1);
  assert.equal(storage.stores.size, 0);
});

test('v2 audio subtitle packs preserve identity and segmentation metadata', () => {
  const storage = createStorage();
  const pkg = storage.core.normalizePackage({
    delivery: 'external',
    units: [{
      id: 'u1',
      audio: [{
        url: 'audio/u1.mp3',
        subtitles: [{
          id: 'main',
          label: '英中字幕',
          file: 'subtitles/u1.lrc',
          version: 3,
          sha256: 'abc123',
          segmentation: { mode: 'explicit', paragraphs: [{ start: 0, end: 2 }] },
        }],
      }],
    }],
  }, 'http://localhost/course/');

  const track = pkg.units[0].subtitleDefs[0];
  assert.equal(pkg.delivery, 'external');
  assert.equal(track.id, 'main');
  assert.equal(track.version, 3);
  assert.equal(track.sha256, 'abc123');
  assert.equal(track.lrc, 'http://localhost/course/subtitles/u1.lrc');
  assert.deepEqual(JSON.parse(JSON.stringify(track.segmentation)), {
    mode: 'explicit', paragraphs: [{ start: 0, end: 2 }],
  });
});

test('subtitle choices stay scoped to the active audio track and preserve ownership', () => {
  const storage = createStorage();
  const pkg = storage.core.normalizePackage({
    units: [{
      id: 'u1',
      audio: [
        { url: 'a.mp3', lrc: 'a.lrc', subtitles: [{ id: 'a-main', file: 'a-sub.lrc' }] },
        { url: 'b.mp3', lrc: 'b.lrc', subtitles: [{ id: 'b-main', file: 'b-sub.lrc', audioIndex: 99 }] },
      ],
      subtitles: [{ id: 'shared', file: 'shared.lrc' }],
    }],
  }, 'http://localhost/course/');
  const unit = pkg.units[0];

  assert.equal(unit.subtitleDefs.find((st) => st.id === 'b-main').audioIndex, 1);
  const first = storage.core.getSubTracks(unit, 0);
  const second = storage.core.getSubTracks(unit, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(first.map((st) => st.id || ''))), ['shared', 'a-main', '']);
  assert.deepEqual(JSON.parse(JSON.stringify(second.map((st) => st.id || ''))), ['shared', 'b-main', '']);
  assert.equal(first[2].lrc, 'http://localhost/course/a.lrc');
  assert.equal(second[2].lrc, 'http://localhost/course/b.lrc');
  assert.equal(storage.core.getSubTracks(unit, 1)[1].audioIndex, 1);
});

test('explicit chapters preserve complete half-open sentence ranges', () => {
  const storage = createStorage();
  const chapters = storage.core.buildChapters(
    [{ start: 0, end: 1 }, { start: 1, end: 2 }, { start: 2, end: 3 }, { start: 3, end: 4 }],
    { chapters: [{ start: 0, end: 2, label: '开场' }, { start: 2, end: 4, label: '主体' }] },
  );

  assert.deepEqual(JSON.parse(JSON.stringify(chapters)), [
    { start: 0, end: 2, label: '开场' },
    { start: 2, end: 4, label: '主体' },
  ]);
});

test('invalid explicit chapters fall back to automatic segmentation', () => {
  const storage = createStorage();
  const chapters = storage.core.buildChapters(
    [{ start: 0, end: 10 }, { start: 10, end: 20 }, { start: 20, end: 30 }],
    { chapters: [{ start: 0, end: 2, label: '上' }, { start: 1, end: 3, label: '下' }] },
  );

  assert.deepEqual(JSON.parse(JSON.stringify(chapters)), [{ start: 0, end: 3, label: '第 1 章' }]);
});

test('automatic chapters split by target minutes', () => {
  const storage = createStorage();
  const segments = [
    { start: 0, end: 60, en: 'One.' },
    { start: 60, end: 120, en: 'Two.' },
    { start: 120, end: 180, en: 'Three.' },
  ];
  const chapters = storage.core.buildChapters(segments, { chapterMinutes: 2 });

  assert.deepEqual(JSON.parse(JSON.stringify(chapters)), [
    { start: 0, end: 2, label: '第 1 章' },
    { start: 2, end: 3, label: '第 2 章' },
  ]);
});

test('invalid zero-length and fractional chapter indexes invalidate the whole set', () => {
  const storage = createStorage();
  const zero = storage.core.buildChapters(
    [{ start: 0, end: 1 }, { start: 1, end: 2 }, { start: 2, end: 3 }],
    { chapters: [{ start: 0, end: 1, label: 'A' }, { start: 1, end: 1, label: 'B' }] },
  );
  const fractional = storage.core.buildChapters(
    [{ start: 0, end: 1 }, { start: 1, end: 2 }],
    { chapters: [{ start: 0, end: 1.5, label: 'A' }] },
  );

  assert.deepEqual(JSON.parse(JSON.stringify(zero)), [{ start: 0, end: 3, label: '第 1 章' }]);
  assert.deepEqual(JSON.parse(JSON.stringify(fractional)), [{ start: 0, end: 2, label: '第 1 章' }]);
});

test('subtitle granularity defaults to sentences and restores a saved segment preference', () => {
  const sentenceStorage = createStorage();
  assert.equal(sentenceStorage.core.state().settings.subGranularity, 'sentence');

  const chapterStorage = createStorage({ subGranularity: 'chapter' });
  assert.equal(chapterStorage.core.state().settings.subGranularity, 'chapter');
});
