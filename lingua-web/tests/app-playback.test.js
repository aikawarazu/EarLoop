const assert = require('node:assert/strict');
const { Blob } = require('node:buffer');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function createElement(id) {
  const classes = new Set();
  const listeners = new Map();
  return {
    id,
    _listeners: listeners,
    style: { setProperty() {} },
    dataset: {},
    attributes: new Map(),
    parentElement: null,
    parentNode: null,
    children: [],
    appendChild(child) {
      this.children.push(child);
      child.parentElement = this;
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      this.children = this.children.filter((element) => element !== child);
      child.parentElement = null;
      child.parentNode = null;
      return child;
    },
    hidden: false,
    value: '',
    innerHTML: '',
    textContent: '',
    focus() {
      if (this.onFocus) this.onFocus(this);
    },
    contains(target) {
      for (let element = target; element; element = element.parentElement) {
        if (element === this) return true;
      }
      return false;
    },
    classList: {
      add(...names) { names.forEach((name) => classes.add(name)); },
      remove(...names) { names.forEach((name) => classes.delete(name)); },
      contains(name) { return classes.has(name); },
      toggle(name, force) {
        const on = force === undefined ? !classes.has(name) : !!force;
        if (on) classes.add(name); else classes.delete(name);
        return on;
      },
    },
    addEventListener(name, fn) {
      if (!listeners.has(name)) listeners.set(name, []);
      listeners.get(name).push(fn);
    },
    dispatchEvent(event) {
      const handler = this['on' + event.type];
      if (handler) handler.call(this, event);
      for (const fn of listeners.get(event.type) || []) fn(event);
    },
    setAttribute(name, value) {
      this.attributes.set(name, String(value));
      if (name === 'data-theme') this.dataset.theme = value;
    },
    removeAttribute(name) { this.attributes.delete(name); },
    getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getBoundingClientRect() { return { left: 0, top: 0, width: 200, height: 10, right: 200, bottom: 10 }; },
    closest() { return null; },
    click() {
      this.dispatchEvent({ target: this, type: 'click' });
    },
  };
}

function vocabActionTarget(dataset, kind, detail) {
  return {
    dataset,
    closest(selector) {
      if (selector === '.vocab-detail' || selector === '[data-vocab-kind]') {
        return detail || (kind ? { dataset: { vocabKind: kind } } : null);
      }
      if (selector === '[data-vocab-action]' && this.dataset.vocabAction) return this;
      if (selector === '[data-speak]' && this.dataset.speak) return this;
      if (selector === '[data-addword]' && this.dataset.addword) return this;
      return null;
    },
  };
}

function bootSegmentedStudy(settings, segmentation, options = {}) {
  const sentence = createElement('granularity-sentence');
  sentence.dataset.granularity = 'sentence';
  const segment = createElement('granularity-segment');
  segment.dataset.granularity = 'chapter';
  const segments = options.segments || [
    { index: 0, start: 0, end: 1, en: 'One.', zh: '一。' },
    { index: 1, start: 1, end: 2, en: 'Two.', zh: '二。' },
    { index: 2, start: 2, end: 3, en: 'Three.', zh: '三。' },
    { index: 3, start: 3, end: 4, en: 'Four.', zh: '四。' },
  ];
  const unit = {
    id: 'u1', title: 'Lesson', tracks: [{ label: 'Audio', url: 'audio.mp3', kind: 'audio' }],
    trackIndex: 0, segments, content: options.unitContent || null, subtitleDefs: [{ label: 'Main', segmentation }],
  };
  const course = { id: 'c1', title: 'Course', base: 'http://localhost/', units: [unit] };
  return bootApp(settings, {
    locationHash: '#/study/c1/u1',
    loadStudyUI: options.loadStudyUI,
    queryAll: { '#view-study [data-granularity]': [sentence, segment], ...options.queryAll },
    setupContext(context) {
      context.LCore.getCourse = () => Promise.resolve({ pkg: course, base: course.base });
      context.LCore.normalizePackage = () => course;
      context.LCore.getSubTracks = (value) => value.subtitleDefs || [];
      context.LCore.buildChapters = (items, rules) => {
        if (rules && Array.isArray(rules.chapters) && rules.chapters.length) return rules.chapters;
        return items.map((_, index) => ({ start: index, end: index + 1, label: '第 ' + (index + 1) + ' 章' }));
      };
      context.LPlayer.prototype.load = function (value, currentUnit) {
        this.course = value;
        this.unit = currentUnit;
        this.segments = currentUnit.segments;
        this.cur = -1;
        this.h.onReady({
          segments: currentUnit.segments, content: currentUnit.content, track: currentUnit.tracks[0],
          tracks: currentUnit.tracks, trackIndex: 0, subTracks: currentUnit.subtitleDefs,
          subIndex: 0, segmentation: currentUnit.subtitleDefs[0].segmentation,
          mediaKind: 'audio',
        });
        return Promise.resolve(true);
      };
      options.setupContext && options.setupContext(context);
    },
  });
}

function bootApp(settings, options = {}) {
  const elements = new Map();
  if (options.elements) Object.keys(options.elements).forEach((id) => elements.set(id, options.elements[id]));
  const getElement = (id) => {
    if (!elements.has(id)) {
      const element = createElement(id || '');
      element.onFocus = () => { context.document.activeElement = element; };
      elements.set(id, element);
    }
    return elements.get(id);
  };
  const state = {
    settings: {
      rate: 1,
      subMode: 'both',
      loop: 'off',
      loopCount: 1,
      pauseEach: false,
      subPos: 'below',
      subScale: 1,
      screenVocab: false,
      autoNext: false,
      theme: 'slate',
      ...settings,
    },
    units: {},
    vocab: [],
    mistakes: [],
    sync: {},
  };
  const domReadyHandlers = [];
  const documentListeners = new Map();
  const windowListeners = new Map();
  let saved = 0;
  let printCalls = 0;
  let lastBlob = null;
  let reloads = 0;
  const redirects = [];
  const historyStates = [];
  let confirmed = true;
  let player;
  const context = {
    console,
    Promise,
    URLSearchParams,
    setTimeout() { return 0; },
    clearTimeout() {},
    setInterval() { return 0; },
    clearInterval() {},
    navigator: {},
    addEventListener(name, fn) {
      if (!windowListeners.has(name)) windowListeners.set(name, []);
      windowListeners.get(name).push(fn);
    },
    print() { printCalls++; },
    atob(value) { return Buffer.from(value, 'base64').toString('binary'); },
    Blob,
    URL: {
      createObjectURL(blob) { lastBlob = blob; return 'blob:lingua-test'; },
      revokeObjectURL() {},
    },
    confirm() { return confirmed; },
    requestAnimationFrame(fn) { fn(); },
    localStorage: { removeItem() {} },
    location: {
      hash: options.locationHash || '', href: 'http://localhost/', origin: 'http://localhost',
      protocol: 'http:', search: options.locationSearch || '',
      replace(url) { redirects.push(url); },
      reload() { reloads++; },
    },
    history: {
      replaceState(state, _title, url) { historyStates.push({ state, url }); },
    },
    document: {
      body: createElement('body'),
      documentElement: createElement('html'),
      hidden: false,
      visibilityState: 'visible',
      getElementById: getElement,
      createElement(tag) { return createElement(tag); },
      querySelector(selector) { return selector && selector[0] === '#' ? getElement(selector.slice(1)) : null; },
      querySelectorAll(selector) {
        if (selector === '.hl-pop[data-expanded="true"]') {
          return this.body.children.filter((element) => element.dataset.expanded === 'true');
        }
        return options.queryAll && options.queryAll[selector] || [];
      },
      addEventListener(name, fn) {
        if (!documentListeners.has(name)) documentListeners.set(name, []);
        documentListeners.get(name).push(fn);
        if (name === 'DOMContentLoaded') domReadyHandlers.push(fn);
      },
    },
    LCore: {
      state() { return state; },
      save() { saved++; },
      bump() {},
      listCourses() { return Promise.resolve([]); },
      unitState() { return { notes: {}, favorites: {} }; },
      progressState() { return { notes: {}, favorites: {}, pos: 0, seg: 0, lastAt: 0 }; },
      setProgressScope() {},
      getProgressScope() { return 'learn'; },
      findFavorite() { return null; },
      CEFR_LEVELS: ['A1', 'A2', 'B1', 'B2', 'C1', 'C2'],
      levelEnabled(level) {
        const lv = String(level == null ? '' : level).trim().toUpperCase();
        if (!lv || this.CEFR_LEVELS.indexOf(lv) < 0) return true;
        const picked = state.settings.levels;
        return !picked || picked[lv] !== false;
      },
      levelsEnabled() { return this.CEFR_LEVELS.filter((lv) => this.levelEnabled(lv)); },
      setLevelEnabled(level, on) {
        state.settings.levels = state.settings.levels || {};
        state.settings.levels[String(level).toUpperCase()] = !!on;
      },
      setLevels(values) { state.settings.levels = Object.assign({}, values); },
      filterByLevel(items) { return (items || []).filter((item) => item && this.levelEnabled(item.level)); },
      wordTokens(text) { return String(text || '').match(/[A-Za-z][A-Za-z'\-]*/g) || []; },
      wordForms(word) { return [String(word || '').toLowerCase()]; },
    },
    LPlayer: class {
      constructor(_opts, hooks) {
        this.h = hooks;
        this.loop = 'off';
        this.rate = 1;
        this.kind = 'audio';
        this.segments = [];
        this.cur = -1;
        this.chapters = [];
        this.currentTime = 0;
        this.navigations = [];
        this.toggles = 0;
        this.plays = 0;
        this.pauses = 0;
        player = this;
      }
      setRate(rate) { this.rate = rate; }
      setLoop(mode, a, b) { this.loop = mode; this.loopA = a; this.loopB = b; }
      abRange() {
        if (this.loop !== 'ab' || !this.segments[this.loopA] || !this.segments[this.loopB]) return null;
        var a = this.segments[this.loopA], b = this.segments[this.loopB];
        var end = this.loopB + 1 < this.segments.length
          ? this.segments[this.loopB + 1].start - 0.02
          : Math.min(b.start + 4, this.duration() - 0.02);
        return { start: a.start, end: end };
      }
      setLoopCount(count) { this.loopCount = count; }
      setPauseEach(on) { this.pauseEach = on; }
      setChapters(chapters) { this.chapters = Array.isArray(chapters) ? chapters : []; }
      goChapter(delta) { this.navigations.push('chapter:' + delta); }
      skipByNav(delta) {
        if (this.loop === 'chapter' && this.chapters.length) this.goChapter(delta);
        else this.goSentence(delta);
      }
      duration() { return 100; }
      segEnd(i) {
        var s = this.segments[i];
        if (!s) return 0;
        return i + 1 < this.segments.length ? this.segments[i + 1].start - 0.02 : s.start + 4;
      }
      seekTo(time) { this.currentTime = time; }
      goSentence(delta) { this.navigations.push(delta); }
      play() { this.plays++; return Promise.resolve(); }
      pause() { this.pauses++; }
      toggle() { this.toggles++; }
    },
  };
  context.window = context;
  context.global = context;
  context.document.activeElement = options.activeElement || context.document.body;
  elements.forEach((element) => {
    element.onFocus = () => { context.document.activeElement = element; };
  });
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/vocab-ui.js'), 'utf8'), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/modes.js'), 'utf8'), context);
  if (options.loadStudyUI) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/study-ui.js'), 'utf8'), context);
  }
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/app.js'), 'utf8'), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/collections.js'), 'utf8'), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/methods.js'), 'utf8'), context);
  if (options.setupContext) options.setupContext(context);
  domReadyHandlers.forEach((handler) => handler());
  return {
    context,
    state,
    getElement,
    get player() { return player; },
    get saved() { return saved; },
    get printCalls() { return printCalls; },
    get lastBlob() { return lastBlob; },
    get reloads() { return reloads; },
    get redirects() { return redirects; },
    get historyStates() { return historyStates; },
    setConfirmed(value) { confirmed = value; },
    keydown(key, target = { tagName: 'DIV' }, shiftKey = false) {
      const event = {
        type: 'keydown', key, target, shiftKey, defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
      };
      for (const fn of documentListeners.get('keydown') || []) fn(event);
      return event;
    },
    studyKeydown(key, target) {
      const event = {
        type: 'keydown', key, target, defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
        stopPropagation() {},
      };
      getElement('view-study').dispatchEvent(event);
      for (const fn of documentListeners.get('keydown') || []) fn(event);
      return event;
    },
    popstate(state) {
      const event = { state };
      for (const fn of windowListeners.get('popstate') || []) fn(event);
    },
    hashchange() {
      for (const fn of windowListeners.get('hashchange') || []) fn({});
    },
  };
}

function annotationTestContent() {
  return { content: {
    words: [{ word: 'early', seg: 0, meanings: [{ pos: 'adv.', meaning: '提前' }] }],
    phrases: [{ phrase: 'take off', seg: 0, usage: '起飞；脱下' }],
    grammar: [{ title: 'used to', seg: 0, structure: 'used to do', definition: '过去常常' }],
  } };
}

function duplicateWordLesson() {
  return {
    content: { words: [
      { word: 'bank', seg: 0, meanings: [{ meaning: '河岸' }] },
      { word: 'bank', seg: 1, meanings: [{ meaning: '银行' }] },
    ], phrases: [], grammar: [] },
    segments: [
      { index: 0, start: 10, end: 11, en: 'The bank.', zh: '河岸。' },
      { index: 1, start: 11, end: 12, en: 'The bank.', zh: '银行。' },
    ],
  };
}

async function bootDuplicateWordPreview() {
  const lesson = duplicateWordLesson();
  const app = await bootSegmentedStudy({}, null, {
    loadStudyUI: true, unitContent: lesson.content, segments: lesson.segments,
  });
  await new Promise(setImmediate);
  const unit = app.context.LApp.ctx().unit;
  const html = app.context.LModes.annotationHtml([
    { kind: 'words', item: unit.content.words[1], index: 1 },
  ], 'bank');
  const anchor = createElement('bank-anchor');
  anchor.textContent = 'bank';
  anchor.getBoundingClientRect = () => ({ left: 20, right: 60, top: 20, bottom: 40 });
  app.context.LStudyUI.popoverAt(anchor, html);
  const popup = app.context.document.body.children.at(-1);
  const detail = {
    dataset: { vocabKind: 'words', vocabIndex: '1' },
    querySelector(selector) { return selector === '.vw-title' ? { textContent: 'bank' } : null; },
  };
  return { app, popup, detail };
}

async function bootAnnotationStudy(settings = {}) {
  const app = bootSegmentedStudy({ screenVocab: true, ...settings }, { mode: 'segment' }, {
    loadStudyUI: true,
    unitContent: annotationTestContent().content,
    segments: [{ index: 0, start: 10, end: 11, en: 'We used to take off early.', zh: '我们过去常常提前起飞。' }],
  });
  await new Promise(setImmediate);
  return app;
}

function studyClickTarget(type, { text, wi = 0, tag = '', cloze = false } = {}) {
  const anchor = createElement(type + '-anchor');
  anchor.textContent = text;
  anchor.dataset.wi = String(wi);
  if (tag) anchor.dataset.tag = tag;
  if (cloze) anchor.classList.add('cz');
  const list = createElement('seg-list');
  const segment = createElement('seg');
  segment.dataset.i = '0';
  segment.closest = (selector) => selector === '#seg-list' ? list : null;
  anchor.closest = (selector) => {
    if (selector === '[data-seg-act]') return null;
    if (selector === '.seg-tag[data-tag]') return type === 'tag' ? anchor : null;
    if (selector === '.w') return type === 'word' ? anchor : null;
    if (selector === '.seg[data-i]' || selector === '.seg') return segment;
    if (selector.includes('[role="button"]')) return anchor;
    return null;
  };
  return { anchor, list, segment };
}

function clickStudy(app, target) {
  app.getElement('view-study').dispatchEvent({
    type: 'click', target, preventDefault() {}, stopPropagation() {},
  });
}

function anchoredPopup(app) {
  const popup = app.context.document.body.children.at(-1);
  assert.equal(popup.dataset.expanded, 'true');
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
  return popup;
}

function activateStudyAnchorOnClick(app, anchor) {
  let clicks = 0;
  anchor.click = () => { clicks++; clickStudy(app, anchor); };
  return () => clicks;
}

test('saved paragraph mode groups every transcript sentence by explicit ranges', async () => {
  const app = bootSegmentedStudy({ subGranularity: 'chapter' }, {
    chapters: [{ start: 0, end: 2 }, { start: 2, end: 4 }],
  });
  await new Promise(setImmediate);
  const html = app.getElement('seg-list').innerHTML;
  assert.equal((html.match(/class="seg-chapter"/g) || []).length, 2);
  assert.equal((html.match(/class="seg" data-i=/g) || []).length, 4);
  assert.match(html, /data-i="0"/);
  assert.match(html, /data-i="3"/);
});

test('subtitle cards lead with bilingual text and put the index, time and actions in bottom metadata', async () => {
  const app = bootSegmentedStudy({ subGranularity: 'chapter' }, {
    chapters: [{ start: 0, end: 2 }, { start: 2, end: 4 }],
  }, { segments: [
    { index: 0, start: 0, end: 1, en: 'One.', zh: '一。' },
    { index: 1, start: 65, end: 68, en: 'Two.', zh: '二。' },
    { index: 2, start: 68, end: 69, en: 'Three.', zh: '三。' },
    { index: 3, start: 69, end: 70, en: 'Four.', zh: '四。' },
  ] });
  await new Promise(setImmediate);
  const html = app.getElement('seg-list').innerHTML;
  const secondRow = html.slice(html.indexOf('<div class="seg" data-i="1">'));

  assert.ok(secondRow.startsWith('<div class="seg" data-i="1"><div class="seg-body">'), secondRow.slice(0, 200));
  assert.match(secondRow, /<div class="seg-en"><span class="w" data-wi="0">Two<\/span>\.<\/div><div class="seg-zh">二。<\/div><\/div><div class="seg-meta">/);
  assert.match(secondRow, /<span class="seg-index">#2<\/span>/);
  assert.match(secondRow, /<span class="seg-time">01:05\.000 - 01:08\.000<\/span>/);
  assert.match(secondRow, /<div class="seg-actions"><button type="button" data-seg-act="speak" data-i="1"/);
  assert.equal((secondRow.slice(0, secondRow.indexOf('</section>')).match(/<button\b/g) || []).length, 3);
  assert.doesNotMatch(html, /seg-side|seg-play|data-seg-act="play"|▶/);
  assert.equal((html.match(/class="seg-chapter"/g) || []).length, 2);
});

test('clicking a revised subtitle card still seeks to its sentence and starts playback', async () => {
  const app = bootSegmentedStudy({}, null, { segments: [
    { index: 0, start: 0, end: 10, en: 'One.', zh: '一。' },
    { index: 1, start: 10, end: 20, en: 'Two.', zh: '二。' },
  ] });
  await new Promise(setImmediate);
  const list = app.getElement('seg-list');
  const card = {
    dataset: { i: '1' },
    closest(selector) {
      if (selector === '.seg') return card;
      if (selector === '#seg-list') return list;
      return null;
    },
  };

  clickStudy(app, card);

  assert.equal(app.player.currentTime, 10);
  assert.equal(app.player.cur, 1);
  assert.equal(app.player.plays, 1);
});

test('chapter control lists chapters, jumps to a chapter, and toggles chapter loop', async () => {
  const app = bootSegmentedStudy({}, {
    chapters: [{ start: 0, end: 2, label: '开场' }, { start: 2, end: 4, label: '正文' }],
  });
  await new Promise(setImmediate);

  const button = app.getElement('btn-chapters');
  assert.equal(button.hidden, false);
  assert.match(app.getElement('chapter-current').textContent, /开场/);

  button.onclick();
  const body = app.getElement('modal-body');
  assert.match(body.innerHTML, /chapter-row/);
  assert.match(body.innerHTML, /开场/);
  assert.match(body.innerHTML, /正文/);

  const secondRow = { dataset: { chapter: '1' }, closest(selector) { return selector === '[data-chapter]' ? secondRow : null; } };
  body.dispatchEvent({ type: 'click', target: secondRow, stopPropagation() {} });
  assert.equal(app.player.currentTime, 2, 'chapter jump starts at the chapter first sentence');
  assert.equal(app.player.plays, 1);

  button.onclick();
  const loopButton = { dataset: { chapterLoop: '0' }, closest(selector) { return selector === '[data-chapter-loop]' ? loopButton : null; } };
  body.dispatchEvent({ type: 'click', target: loopButton, stopPropagation() {} });
  assert.equal(app.player.loop, 'chapter');
  assert.match(app.getElement('toast').textContent, /章节循环/);
});

test('revised subtitle icon actions speak, favorite and copy without seeking or playing', async () => {
  const app = bootSegmentedStudy({}, null, { segments: [
    { index: 0, start: 0, end: 10, en: 'One.', zh: '一。' },
    { index: 1, start: 10, end: 20, en: 'Two.', zh: '二。' },
  ] });
  await new Promise(setImmediate);
  const spoken = [];
  const copied = [];
  const favorites = [];
  app.context.SpeechSynthesisUtterance = function (text) { this.text = text; };
  app.context.speechSynthesis = { cancel() {}, speak(value) { spoken.push([value.text, value.lang]); } };
  app.context.isSecureContext = true;
  app.context.navigator.clipboard = { writeText(value) { copied.push(value); return Promise.resolve(); } };
  app.context.LCollections.toggleCurrent = (kind, index) => favorites.push([kind, index]);
  const activate = (segAct) => {
    const action = {
      dataset: { i: '1', segAct },
      closest(selector) { return selector === '[data-seg-act]' ? action : null; },
    };
    clickStudy(app, action);
  };

  activate('speak');
  activate('fav');
  activate('copy');
  await new Promise(setImmediate);

  assert.deepEqual(spoken, [['Two.', 'en-US']]);
  assert.deepEqual(favorites, [['seg', 1]]);
  assert.deepEqual(copied, ['Two.\n二。']);
  assert.match(app.getElement('toast').textContent, /已复制这句/);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.plays, 0);
});

test('paragraph switch defaults to sentences and persists the selected display mode', async () => {
  const app = bootSegmentedStudy({}, {
    chapters: [{ start: 0, end: 2 }, { start: 2, end: 4 }],
  });
  await new Promise(setImmediate);
  assert.doesNotMatch(app.getElement('seg-list').innerHTML, /class="seg-chapter"/);
  const buttons = app.context.document.querySelectorAll('#view-study [data-granularity]');
  buttons[1].click();
  assert.equal(app.state.settings.subGranularity, 'chapter');
  assert.match(app.getElement('seg-list').innerHTML, /class="seg-chapter"/);
  buttons[0].click();
  assert.equal(app.state.settings.subGranularity, 'sentence');
  assert.doesNotMatch(app.getElement('seg-list').innerHTML, /class="seg-chapter"/);
  assert.ok(app.saved >= 2);
});

test('paragraph mode shows the full semantic paragraph and emphasizes the current sentence', async () => {
  const app = bootSegmentedStudy({ subGranularity: 'chapter' }, {
    chapters: [{ start: 0, end: 3 }, { start: 3, end: 4 }],
  });
  await new Promise(setImmediate);
  app.player.h.onSegment(1, app.player.segments[1]);
  const html = app.getElement('cue').innerHTML;
  assert.match(html, /class="cue-chapter[^"]*"/);
  assert.match(html, /class="cue-chapter-line current"[^>]*data-seg="1"/);
  assert.match(html, />One</);
  assert.match(html, />Two</);
  assert.match(html, />Three</);
  assert.doesNotMatch(html, /Four\./);
  const buttons = app.context.document.querySelectorAll('#view-study [data-granularity]');
  buttons[0].click();
  assert.doesNotMatch(app.getElement('cue').innerHTML, /cue-chapter/);
  assert.doesNotMatch(app.getElement('cue').innerHTML, /One\./);
});

test('startup restores the saved sentence loop mode', () => {
  const app = bootApp({ loop: 'sentence' });
  assert.equal(app.player.loop, 'sentence');
});

test('startup normalizes invalid loop and subtitle modes', () => {
  const app = bootApp({ loop: 'invalid', subMode: 'invalid', rate: 1.5, loopCount: 0 });
  assert.equal(app.player.loop, 'off');
  assert.equal(app.context.LModes.get(), 'both');
  assert.equal(app.player.rate, 1.5);
  assert.equal(app.player.loopCount, 0);
});

test('loop control cycles through off, sentence, chapter, A-B, whole-course, and back', () => {
  const app = bootApp({ loop: 'off' });
  app.player.segments = [{ start: 0 }, { start: 10 }, { start: 20 }];
  app.player.h.onSegment(1, app.player.segments[1]);
  for (const mode of ['sentence', 'chapter', 'ab', 'all', 'off']) {
    app.getElement('btn-loop').click();
    assert.equal(app.player.loop, mode);
    assert.equal(app.state.settings.loop, mode);
  }
});


test('loop changes persist and continuous play cannot leave a stale cycle position', () => {
  const app = bootApp({ loop: 'off' });

  app.getElement('btn-loop').onclick();
  assert.equal(app.player.loop, 'sentence');
  assert.equal(app.state.settings.loop, 'sentence');

  app.getElement('btn-continuous').onclick();
  assert.equal(app.player.loop, 'off');
  assert.equal(app.state.settings.loop, 'off');
  assert.equal(app.state.settings.autoNext, true);

  app.getElement('btn-continuous').onclick();
  assert.equal(app.state.settings.autoNext, false);
  app.getElement('btn-loop').onclick();
  assert.equal(app.player.loop, 'sentence');
});

test('startup restores saved A-B endpoints', () => {
  const app = bootApp({ loop: 'ab', abA: 2, abB: 5 });
  assert.equal(app.player.loop, 'ab');
  assert.equal(app.player.loopA, 2);
  assert.equal(app.player.loopB, 5);
});

test('resuming a saved position refreshes the progress bar and time label', async () => {
  const app = bootSegmentedStudy({}, null, {
    setupContext(context) {
      // 暂停态 seek 落位后浏览器不会补发 timeupdate，界面必须自己按落位点重画
      context.LCore.progressState = () => ({ pos: 6.12, seg: 3, lastAt: 1, notes: {}, favorites: {} });
    },
  });
  await new Promise(setImmediate);
  assert.equal(app.player.currentTime, 6.12);
  assert.equal(app.getElement('time-cur').textContent, '00:06');
  assert.equal(app.getElement('seek').value, '61');
  assert.equal(app.getElement('seek-fill').style.width, '6.12%');
});

test('A-B mode uses the current sentence and persists its range', () => {
  const app = bootApp({ loop: 'off' });
  app.player.segments = [{ start: 0 }, { start: 10 }, { start: 20 }];
  app.player.h.onSegment(1, app.player.segments[1]);
  app.getElement('btn-loop').onclick();
  app.getElement('btn-loop').onclick();
  app.getElement('btn-loop').onclick();
  assert.equal(app.player.loop, 'ab');
  assert.equal(app.player.loopA, 1);
  assert.equal(app.player.loopB, 2);
  assert.equal(app.player.currentTime, 10);
  assert.equal(app.player.plays, 1);
  assert.equal(app.state.settings.loop, 'ab');
  assert.equal(app.state.settings.abA, 1);
  assert.equal(app.state.settings.abB, 2);
});

test('manual escape from A-B persists the loop change and clears active state', () => {
  const app = bootApp({ loop: 'ab', abA: 1, abB: 1 });
  assert.equal(typeof app.player.h.onLoopChange, 'function');
  app.player.loop = 'off';
  app.player.h.onLoopChange('off', 'ab');
  assert.equal(app.state.settings.loop, 'off');
  assert.equal(app.getElement('btn-ab').classList.contains('on'), false);
});

test('progress bar separates normal played, A-B range, and played A-B progress', () => {
  const app = bootApp({ loop: 'ab', abA: 0, abB: 1 });
  app.player.segments = [{ start: 0, end: 10 }, { start: 10, end: 20 }, { start: 20, end: 30 }];

  app.player.h.onTime(15, 30);

  assert.equal(app.getElement('seek-fill').style.width, '50%');
  assert.equal(app.getElement('ab-range').style.left, '0%');
  assert.ok(Math.abs(parseFloat(app.getElement('ab-range').style.width) - 66.6) < 0.01);
  assert.equal(app.getElement('ab-range-played').style.left, '0%');
  assert.equal(app.getElement('ab-range-played').style.width, '50%');
  assert.equal(app.getElement('ab-marker-a').style.left, '0%');
  assert.ok(Math.abs(parseFloat(app.getElement('ab-marker-b').style.left) - 66.6) < 0.01);
  assert.equal(app.getElement('ab-marker-a').style.display, '');
  assert.equal(app.getElement('ab-marker-b').style.display, '');

  app.player.h.onTime(25, 30);
  assert.ok(Math.abs(parseFloat(app.getElement('seek-fill').style.width) - 83.333) < 0.01);
  assert.ok(Math.abs(parseFloat(app.getElement('ab-range-played').style.width) - 66.6) < 0.01);
});

test('single-sentence A-B still displays a non-zero range and hides markers when disabled', () => {
  const app = bootApp({ loop: 'ab', abA: 1, abB: 1 });
  app.player.segments = [{ start: 0, end: 10 }, { start: 10, end: 20 }, { start: 20, end: 30 }];

  app.player.h.onTime(15, 30);
  assert.ok(parseFloat(app.getElement('ab-range').style.width) > 30);

  app.player.loop = 'off';
  app.player.h.onLoopChange('off', 'ab');
  app.player.h.onTime(15, 30);
  assert.equal(app.getElement('ab-range').style.display, 'none');
  assert.equal(app.getElement('ab-range-played').style.display, 'none');
  assert.equal(app.getElement('ab-marker-a').style.display, 'none');
  assert.equal(app.getElement('ab-marker-b').style.display, 'none');
});

test('rate control cycles through supported speeds and persists the selection', () => {
  const app = bootApp({ rate: 1 });
  const expected = [1.25, 1.5, 2, 0.75, 1];
  for (const rate of expected) {
    app.getElement('btn-rate').onclick();
    assert.equal(app.player.rate, rate);
    assert.equal(app.state.settings.rate, rate);
  }
});

test('sentence pause control updates settings and the player together', () => {
  const app = bootApp({ pauseEach: false });
  app.getElement('btn-pause-each').onclick();
  assert.equal(app.state.settings.pauseEach, true);
  assert.equal(app.player.pauseEach, true);
  app.getElement('btn-pause-each').onclick();
  assert.equal(app.state.settings.pauseEach, false);
  assert.equal(app.player.pauseEach, false);
});

test('study toolbar omits the auxiliary quick-learning row', () => {
  const html = fs.readFileSync(path.join(__dirname, '../index.html'), 'utf8');
  for (const id of [
    'extra-controls', 'btn-loop-count', 'btn-subpos', 'btn-font-dec', 'btn-fav-seg',
    'btn-cloze', 'mode-btns', 'ab-tools', 'btn-ab-a', 'btn-ab-b', 'ab-info',
  ]) assert.equal(html.includes('id="' + id + '"'), false, id);
  for (const id of ['btn-play', 'btn-prev', 'btn-next', 'btn-loop', 'btn-ab']) {
    assert.equal(html.includes('id="' + id + '"'), true, id);
  }
});

test('retained font control clamps at the supported maximum', () => {
  const app = bootApp({ subScale: 0.75 });
  for (let i = 0; i < 20; i++) app.getElement('btn-font-inc').onclick();
  assert.equal(app.state.settings.subScale, 1.8);
});

test('screen vocabulary control round-trips its state', () => {
  const app = bootApp({ screenVocab: false });
  app.getElement('btn-vocab-toggle').onclick();
  assert.equal(app.state.settings.screenVocab, true);
  app.getElement('btn-vocab-toggle').onclick();
  assert.equal(app.state.settings.screenVocab, false);
});

test('blind listening control updates the active learning mode', () => {
  const app = bootApp({ subMode: 'both' });
  app.getElement('btn-blind').onclick();
  assert.equal(app.state.settings.subMode, 'blind');
  app.getElement('btn-blind').onclick();
  assert.equal(app.state.settings.subMode, 'both');
});

test('blind mode removes the answer from transcript, cue and key-word DOM', async () => {
  const app = bootSegmentedStudy({ screenVocab: true }, null, {
    loadStudyUI: true,
    unitContent: { words: [{ word: 'Secret', seg: 0, meanings: [{ meaning: '秘密' }] }], phrases: [], grammar: [] },
    segments: [{ index: 0, start: 0, end: 1, en: 'Secret sentence.', zh: '秘密句子。' }],
  });
  await new Promise(setImmediate);
  assert.match(app.getElement('seg-list').innerHTML, /Secret/);
  assert.match(app.getElement('cue-card').innerHTML, /Secret/);
  assert.match(app.getElement('vocab-rail').innerHTML, /Secret/);

  app.getElement('btn-blind').click();
  assert.equal(app.context.LModes.get(), 'blind');
  assert.doesNotMatch(app.getElement('seg-list').innerHTML, /Secret|秘密/);
  assert.doesNotMatch(app.getElement('cue-card').innerHTML, /Secret|秘密/);
  assert.doesNotMatch(app.getElement('vocab-rail').innerHTML, /Secret/);

  app.getElement('btn-blind').click();
  assert.match(app.getElement('seg-list').innerHTML, /Secret/);
  assert.match(app.getElement('cue-card').innerHTML, /Secret/);
});

test('dictation tab removes the answer from transcript and cue DOM until switching out', async () => {
  const app = bootSegmentedStudy({}, null, {
    loadStudyUI: true,
    segments: [{ index: 0, start: 0, end: 1, en: 'Secret sentence.', zh: '秘密句子。' }],
  });
  await new Promise(setImmediate);
  assert.match(app.getElement('seg-list').innerHTML, /Secret/);

  app.context.LApp.setTab('dictation');
  assert.doesNotMatch(app.getElement('seg-list').innerHTML, /Secret|秘密/);
  assert.doesNotMatch(app.getElement('cue-card').innerHTML, /Secret|秘密/);

  app.context.LApp.setTab('text');
  assert.match(app.getElement('seg-list').innerHTML, /Secret/);
});

test('dictation answersHidden follows the LLearn hook instead of inverting it', async () => {
  // 生产环境 index.html 会加载 learn.js，LLearn.answersHidden() 在未揭晓时返回 true、
  // 揭晓后返回 false。app.js 曾把这个钩子取反，导致未揭晓时答案进 DOM、揭晓后反而遮住。
  // 直接断言注入到 LModes 的钩子输出，避免不完整 LLearn 测试桩绕过 app.js 的渲染。
  let revealed = false;
  const app = bootSegmentedStudy({}, null, {
    loadStudyUI: true,
    segments: [{ index: 0, start: 0, end: 1, en: 'Secret sentence.', zh: '秘密句子。' }],
    setupContext(context) {
      context.LLearn = {
        answersHidden: () => !revealed,
        leavePanel: () => {},
        renderPanel: () => {},
        renderHub: () => {},
      };
    },
  });
  await new Promise(setImmediate);

  const hidden = () => app.context.LModes.answersHidden();
  app.context.LApp.setTab('dictation');
  assert.equal(hidden(), true, '听写未揭晓时答案应隐藏');

  // 模拟「看答案」：LLearn 钩子翻转为 false
  revealed = true;
  assert.equal(hidden(), false, '揭晓后答案应放行');

  app.context.LApp.setTab('text');
  assert.equal(hidden(), false, '切出听写后不再隐藏答案');
});

test('theme control toggles and persists both themes', () => {
  // 老版本存下来的是 slate：先归一到 warm，再在 warm / paper 之间循环
  const app = bootApp({ theme: 'slate' });
  assert.equal(app.context.document.documentElement.getAttribute('data-theme'), 'warm');
  app.getElement('btn-theme').onclick();
  assert.equal(app.state.settings.theme, 'paper');
  assert.equal(app.context.document.documentElement.getAttribute('data-theme'), 'paper');
  app.getElement('btn-theme').onclick();
  assert.equal(app.state.settings.theme, 'warm');
  assert.equal(app.context.document.documentElement.getAttribute('data-theme'), 'warm');
});

test('seek slider maps its range to media duration', () => {
  const app = bootApp();
  const seek = app.getElement('seek');
  seek.value = '500';
  seek.oninput();
  assert.equal(app.player.currentTime, 50);
});

test('progress bar previews while dragging and seeks only on release', () => {
  const app = bootApp();
  const wrap = app.getElement('seek-wrap');
  const seek = app.getElement('seek');
  const fill = app.getElement('seek-fill');
  const thumb = app.getElement('seek-thumb');
  const pointer = (type, clientX) => ({ type, clientX, pointerId: 1, button: 0, preventDefault() {} });

  wrap.dispatchEvent(pointer('pointerdown', 50));
  assert.equal(fill.style.width, '25%');
  assert.equal(thumb.style.left, '25%');
  assert.equal(seek.value, '250');
  assert.equal(app.player.currentTime, 0, 'dragging must not seek on every move');

  wrap.dispatchEvent(pointer('pointermove', 150));
  assert.equal(fill.style.width, '75%');
  app.player.h.onTime(5, 100);
  assert.equal(fill.style.width, '75%', 'timeupdate must not overwrite the drag preview');

  wrap.dispatchEvent(pointer('pointerup', 150));
  assert.equal(app.player.currentTime, 75);
  assert.equal(wrap.classList.contains('scrubbing'), false);

  app.player.h.onTime(20, 100);
  assert.equal(fill.style.width, '20%', 'normal updates resume after release');
});

test('keyboard shortcuts navigate, toggle playback, blind mode, and sentence pause', () => {
  const app = bootApp({ subMode: 'both', pauseEach: false });
  app.getElement('view-study').classList.add('on');
  app.keydown('ArrowRight');
  app.keydown('ArrowLeft');
  app.keydown(' ');
  app.keydown('b');
  app.keydown('k');
  assert.deepEqual(app.player.navigations, [1, -1]);
  assert.equal(app.player.toggles, 1);
  assert.equal(app.state.settings.subMode, 'blind');
  assert.equal(app.state.settings.pauseEach, true);
});

test('keyboard shortcuts ignore editable fields', () => {
  const app = bootApp();
  app.getElement('view-study').classList.add('on');
  app.keydown('ArrowRight', { tagName: 'INPUT' });
  app.keydown(' ', { tagName: 'TEXTAREA' });
  assert.deepEqual(app.player.navigations, []);
  assert.equal(app.player.toggles, 0);
});

test('keyboard shortcuts leave vocabulary buttons to native activation', () => {
  const app = bootApp();
  app.getElement('view-study').classList.add('on');
  const button = { tagName: 'BUTTON', closest() { return this; } };
  app.keydown(' ', button);
  app.keydown('ArrowRight', button);
  assert.deepEqual(app.player.navigations, []);
  assert.equal(app.player.toggles, 0);
});

test('keyboard shortcuts open dictation and toggle shadow practice', () => {
  const app = bootApp({ subMode: 'both', pauseEach: false });
  app.getElement('view-study').classList.add('on');
  app.keydown('d');
  assert.equal(app.context.LApp.activeTab(), 'dictation');
  assert.equal(app.getElement('panel').classList.contains('show'), true);
  app.keydown('s');
  assert.equal(app.context.LApp.activeTab(), 'shadow');
  assert.equal(app.state.settings.subMode, 'shadow');
  assert.equal(app.state.settings.pauseEach, true);
  app.keydown('s');
  assert.equal(app.state.settings.subMode, 'both');
  assert.equal(app.getElement('panel').classList.contains('show'), false);
});

test('keyboard favorite and escape shortcuts preserve safe empty-context behavior', () => {
  const app = bootApp();
  app.getElement('view-study').classList.add('on');
  app.keydown('f');
  assert.equal(app.getElement('toast').textContent, '请先打开一课');
  app.getElement('modal').classList.add('show');
  app.getElement('word-pop').classList.add('show');
  app.keydown('Escape');
  assert.equal(app.getElement('modal').classList.contains('show'), false);
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
});


test('subtitle mode control cycles through every learning mode', () => {
  const app = bootApp({ subMode: 'both' });
  for (const mode of ['en', 'zh', 'cloze', 'blind', 'shadow', 'both']) {
    app.getElement('btn-submode').onclick();
    assert.equal(app.state.settings.subMode, mode);
  }
});

test('invalid subtitle modes are ignored instead of corrupting the learning state', () => {
  const app = bootApp({ subMode: 'zh' });
  assert.equal(app.context.LModes.set('not-a-mode'), 'zh');
  assert.equal(app.context.LModes.get(), 'zh');
  assert.equal(app.state.settings.subMode, 'zh');
  assert.equal(app.getElement('seg-list').classList.contains('m-zh'), true);
});

test('shadow mode enables sentence pause and leaving it restores normal playback', () => {
  const app = bootApp({ subMode: 'both', pauseEach: false });
  app.context.LModes.set('shadow');
  assert.equal(app.state.settings.pauseEach, true);
  assert.equal(app.player.pauseEach, true);
  app.context.LModes.set('both');
  assert.equal(app.state.settings.pauseEach, false);
  assert.equal(app.player.pauseEach, false);
});

test('shadow mode can preserve an explicitly requested sentence pause', () => {
  const app = bootApp({ subMode: 'shadow', pauseEach: true });
  app.context.LModes.set('both', { keepPause: true });
  assert.equal(app.state.settings.pauseEach, true);
  assert.equal(app.player.pauseEach, true);
});

test('screen vocabulary matches only the focused sentence and caps results at six', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  const unit = {
    vocabulary: [
      { word: 'alpha', seg: 2 },
      { word: 'beta', seg: 3 },
      { word: 'gamma' },
      { word: 'delta' },
      { word: 'epsilon' },
      { word: 'zeta' },
      { word: 'eta' },
      { word: 'theta' },
    ],
  };
  app.context.LModes.renderVocab(box, unit, () => {}, 2, 'Alpha gamma delta epsilon zeta eta theta');
  assert.equal((box.innerHTML.match(/class="vocab-row"/g) || []).length, 6);
  assert.match(box.innerHTML, /alpha/);
  assert.doesNotMatch(box.innerHTML, /beta/);
  assert.match(box.innerHTML, /eta/);
  assert.doesNotMatch(box.innerHTML, /theta/);
});

test('screen vocabulary hides when the focused sentence has no match', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  box.style.display = 'block';
  app.context.LModes.renderVocab(box, { vocabulary: [{ word: 'alpha', seg: 1 }] }, () => {}, 2, 'Nothing matches here');
  assert.equal(box.innerHTML, '');
  assert.equal(box.style.display, 'none');
});

test('screen vocabulary selection opens details without seeking or playing', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  const selected = [];
  app.context.LModes.renderVocab(box, { vocabulary: [{ word: 'alpha', seg: 2 }] }, (word) => selected.push(word), 2, 'Alpha');
  box.onclick({ target: { closest() { return { dataset: { w: 'alpha', kind: 'words', vocabIndex: '0' } }; } }, stopPropagation() {} });
  assert.deepEqual(selected, ['alpha']);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.toggles, 0);
});

test('screen vocabulary wraps phrasing-only screen spans in one native button per entry', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  const unit = { content: {
    words: [{ word: 'early', seg: 2, meanings: [{ pos: 'adv.', meaning: '提前' }] }],
    phrases: [{ phrase: 'take off', seg: 2, usage: '起飞' }],
    grammar: [{ title: 'used to', seg: 2, definition: '过去常常' }],
  } };

  app.context.LModes.renderVocab(box, unit, () => {}, 2, 'We used to take off early.');

  assert.match(box.innerHTML, /<button type="button" class="vocab-row" data-w="early" data-kind="words" data-vocab-index="0" title="adv\. 提前">/);
  assert.equal((box.innerHTML.match(/<button\b/g) || []).length, 3);
  assert.equal((box.innerHTML.match(/<span class="screen-vocab-row /g) || []).length, 3);
  assert.doesNotMatch(box.innerHTML, /vocab-ui-row|vw-category/);
  assert.equal((box.innerHTML.match(/data-vocab-index="0"/g) || []).length, 3);
  for (const opener of box.innerHTML.match(/<button type="button" class="vocab-row"[^>]*>[\s\S]*?<\/button>/g)) {
    const content = opener.slice(opener.indexOf('>') + 1, opener.lastIndexOf('</button>'));
    assert.match(content, /<span class="screen-vocab-row /);
    assert.doesNotMatch(content, /<button\b|<div\b|data-vocab-action/);
  }
});

test('screen vocabulary previews sentence zero before playback when no sentence is current', async () => {
  const app = await bootAnnotationStudy({ screenVocab: true });
  const box = app.getElement('vocab-rail');

  assert.equal(app.player.cur, -1);
  assert.equal(app.context.LApp.ctx().curSeg, -1);
  assert.equal(app.player.segments.length, 1);

  app.context.LApp.renderVocabRail();

  assert.equal(box.style.display, 'block');
  assert.equal((box.innerHTML.match(/<button\b/g) || []).length, 3);
  assert.equal((box.innerHTML.match(/<span class="screen-vocab-row /g) || []).length, 3);
  assert.match(box.innerHTML, /class="vocab-row" data-w="early" data-kind="words"/);
  assert.match(box.innerHTML, /class="vocab-row" data-w="take off" data-kind="phrases"/);
  assert.match(box.innerHTML, /class="vocab-row" data-w="used to" data-kind="grammar"/);
});

test('screen vocabulary includes words, phrases, and grammar from the focused sentence', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  const unit = {
    content: {
      words: [{ word: 'early', seg: 2, meanings: [{ meaning: '提前' }] }],
      phrases: [{ phrase: 'take off', seg: 2, usage: '起飞；脱下' }],
      grammar: [{ title: 'used to', seg: 2, structure: 'used to do', definition: '过去常常' }],
    },
  };

  app.context.LModes.renderVocab(box, unit, () => {}, 2, 'We used to take off early.');

  assert.equal((box.innerHTML.match(/class="vocab-row"/g) || []).length, 3);
  assert.match(box.innerHTML, /early/);
  assert.match(box.innerHTML, /take off/);
  assert.match(box.innerHTML, /used to/);
  assert.match(box.innerHTML, /起飞；脱下/);
  assert.match(box.innerHTML, /过去常常/);
});

test('screen vocabulary passes the explanation type when a phrase or grammar row is selected', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  const selected = [];
  const unit = {
    content: {
      phrases: [{ phrase: 'take off', seg: 2, usage: '起飞' }],
      grammar: [{ title: 'used to', seg: 2, definition: '过去常常' }],
    },
  };
  app.context.LModes.renderVocab(box, unit, (text, kind) => selected.push([text, kind]), 2, 'We used to take off.');

  box.onclick({ target: { closest() { return { dataset: { w: 'take off', kind: 'phrases', vocabIndex: '0' } }; } }, stopPropagation() {} });
  box.onclick({ target: { closest() { return { dataset: { w: 'used to', kind: 'grammar', vocabIndex: '0' } }; } }, stopPropagation() {} });

  assert.deepEqual(selected, [['take off', 'phrases'], ['used to', 'grammar']]);
});

test('word lookup uses a matching preferred index and otherwise preserves first-match and modal fallbacks', () => {
  const app = bootApp({}, { loadStudyUI: true });
  const unit = { content: { grammar: [
    { title: 'Conditionals', structure: 'If + present, will + verb', definition: '真实条件句' },
    { title: 'Conditionals', structure: 'If + past, would + verb', definition: '虚拟条件句' },
  ] } };
  const open = (anchor, raw = 'Conditionals', currentUnit = unit) => {
    app.context.LApp.openWord(raw, currentUnit, 'grammar', anchor);
    return app.getElement('word-pop-body').innerHTML;
  };

  const first = open(undefined);
  assert.match(first, /If \+ present, will \+ verb/);
  assert.doesNotMatch(first, /If \+ past, would \+ verb/);

  const anchor = createElement('conditional-anchor');
  anchor.dataset.vocabIndex = '1';
  anchor.getBoundingClientRect = () => ({ left: 20, right: 60, top: 20, bottom: 40 });
  app.context.LApp.openWord('Conditionals', unit, 'grammar', anchor);
  const popup = app.context.document.body.children.at(-1);
  assert.match(popup.innerHTML, /If \+ past, would \+ verb/);
  assert.doesNotMatch(popup.innerHTML, /If \+ present, will \+ verb/);
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);

  for (const index of ['9', '-1', '1.5', 'invalid', '']) {
    const fallback = open(undefined);
    assert.match(fallback, /If \+ present, will \+ verb/, `index ${index} falls back to the first match`);
    assert.doesNotMatch(fallback, /If \+ past, would \+ verb/);
  }
  const wrongTitle = open(undefined, 'Another conditional');
  assert.match(wrongTitle, /class="wp-word">Another conditional<\/div>/);
  assert.match(wrongTitle, /本课生词表未收录/);
  assert.doesNotMatch(wrongTitle, /<article/);
});

test('anchored lookup expands full details in the existing preview element and leaves the modal fallback intact', async () => {
  const lesson = duplicateWordLesson();
  const app = await bootSegmentedStudy({}, null, {
    loadStudyUI: true, unitContent: lesson.content, segments: lesson.segments,
  });
  await new Promise(setImmediate);
  const unit = app.context.LApp.ctx().unit;
  const anchor = createElement('bank-anchor');
  anchor.textContent = 'bank';
  anchor.dataset.vocabIndex = '1';
  anchor.getBoundingClientRect = () => ({ left: 20, right: 60, top: 20, bottom: 40 });
  app.context.LStudyUI.popoverAt(anchor, '<article>lightweight preview</article>');
  const popup = app.context.document.body.children.at(-1);

  app.context.LApp.openWord('bank', unit, 'words', anchor);

  assert.equal(app.context.document.body.children.at(-1), popup);
  assert.equal(popup.dataset.expanded, 'true');
  assert.match(popup.innerHTML, /class="vw-title">bank<\/h2>/);
  assert.match(popup.innerHTML, /class="vw-definition-zh">银行<\/div>/);
  assert.doesNotMatch(popup.innerHTML, /hl-pop-back/, 'redundant back button is removed');
  assert.doesNotMatch(popup.innerHTML, /河岸/);
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);

  app.context.LApp.openWord('bank', unit, 'words');
  assert.equal(app.getElement('word-pop').classList.contains('show'), true);
  assert.match(app.getElement('word-pop-body').innerHTML, /class="vw-definition-zh">河岸<\/div>/);
});

test('subtitle word and tag clicks stop propagation and preserve annotation indexes', async () => {
  const lesson = duplicateWordLesson();
  lesson.content.grammar = [
    { title: 'Conditionals', structure: 'If + present', definition: '真实条件句', seg: 1 },
    { title: 'Conditionals', structure: 'If + past', definition: '虚拟条件句', seg: 1 },
  ];
  const app = await bootSegmentedStudy({ screenVocab: true }, null, {
    loadStudyUI: true, unitContent: lesson.content, segments: lesson.segments,
  });
  await new Promise(setImmediate);
  const click = (target) => {
    let stopped = false;
    app.getElement('view-study').dispatchEvent({
      type: 'click', target, preventDefault() {},
      stopPropagation() { stopped = true; },
    });
    assert.equal(stopped, true);
    return app.context.document.body.children.at(-1);
  };

  const word = studyClickTarget('word', { text: 'bank', wi: 1 }).anchor;
  let popup = click(word);
  assert.match(popup.innerHTML, /class="vw-definition-zh">银行<\/div>/);
  assert.doesNotMatch(popup.innerHTML, /河岸/);

  const tag = studyClickTarget('tag', { text: '语法 Conditionals', tag: 'grammar:1' }).anchor;
  popup = click(tag);
  assert.match(popup.innerHTML, /If \+ past/);
  assert.match(popup.innerHTML, /虚拟条件句/);
  assert.doesNotMatch(popup.innerHTML, /If \+ present|真实条件句/);
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
});

test('screen vocabulary rows forward their anchor and exact duplicate index into an expanded popover', async () => {
  const lesson = duplicateWordLesson();
  const app = await bootSegmentedStudy({ screenVocab: true }, null, {
    loadStudyUI: true, unitContent: lesson.content, segments: lesson.segments,
  });
  await new Promise(setImmediate);
  const box = app.getElement('vocab-rail');
  app.player.cur = 1;
  app.context.LApp.renderVocabRail();
  const opening = box.innerHTML.match(/<button type="button" class="vocab-row"([^>]*)>/);
  assert.ok(opening);
  assert.match(opening[1], /data-vocab-index="1"/);
  const row = createElement('bank-row');
  row.dataset = Object.fromEntries([...opening[1].matchAll(/data-([\w-]+)="([^"]*)"/g)]
    .map((attribute) => [attribute[1].replace(/-([a-z])/g, (_, letter) => letter.toUpperCase()), attribute[2]]));
  row.getBoundingClientRect = () => ({ left: 20, right: 60, top: 20, bottom: 40 });
  let stopped = false;

  box.onclick({ target: { closest() { return row; } }, stopPropagation() { stopped = true; } });

  assert.equal(stopped, true);
  assert.equal(app.context.document.body.children.length, 1, app.getElement('toast').textContent);
  const popup = app.context.document.body.children.at(-1);
  assert.equal(popup.dataset.expanded, 'true');
  assert.match(popup.innerHTML, /class="vw-definition-zh">银行<\/div>/);
  assert.doesNotMatch(popup.innerHTML, /河岸/);
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
});

test('expanded anchored popovers block playback shortcuts and Escape preserves a drawer anchor', async () => {
  const app = await bootSegmentedStudy({ subMode: 'both', pauseEach: false }, null, {
    loadStudyUI: true,
    unitContent: { grammar: [
      { title: 'Conditionals', structure: 'If + past', definition: '虚拟条件句' },
    ] },
  });
  await new Promise(setImmediate);
  const drawer = app.getElement('study-drawer');
  drawer.querySelector = (selector) => selector === '#drawer-close' ? createElement('drawer-close') : null;
  app.context.LStudyUI.drawer('grammar');
  const card = createElement('grammar-card');
  card.dataset = { vocabKind: 'grammar', vocabIndex: '0', vocabTitle: 'Conditionals' };
  card.getBoundingClientRect = () => ({ left: 20, right: 60, top: 20, bottom: 40 });
  drawer.onclick({ target: { closest(selector) { return selector === '.vocab-card' ? card : null; } }, stopPropagation() {} });
  const popup = app.context.document.body.children.at(-1);
  assert.equal(popup.dataset.expanded, 'true');

  app.keydown('ArrowRight', popup);
  app.keydown(' ', popup);
  app.keydown('b', popup);
  app.keydown('d', popup);
  app.keydown('k', popup);

  assert.deepEqual(app.player.navigations, []);
  assert.equal(app.player.toggles, 0);
  assert.equal(app.context.LModes.get(), 'both');
  assert.equal(app.context.LApp.activeTab(), 'text');
  assert.equal(app.state.settings.pauseEach, false);

  app.keydown('Escape', popup);
  assert.equal(popup.classList.contains('show'), false);
  assert.equal(drawer.hidden, false);
  assert.match(drawer.innerHTML, /Conditionals/);
});

test('the second duplicate-title grammar drawer card expands its own structure in the anchored popover', async () => {
  const app = await bootSegmentedStudy({}, null, {
    loadStudyUI: true,
    unitContent: { grammar: [
      { title: 'Conditionals', structure: 'If + present, will + verb', definition: '真实条件句' },
      { title: 'Conditionals', structure: 'If + past, would + verb', definition: '虚拟条件句' },
    ] },
  });
  await new Promise(setImmediate);
  const drawer = app.getElement('study-drawer');
  drawer.querySelector = (selector) => selector === '#drawer-close' ? createElement('drawer-close') : null;
  app.context.LStudyUI.drawer('grammar');
  assert.ok(app.context.LApp.ctx().unit, app.getElement('toast').textContent);
  assert.equal(app.context.LApp.ctx().unit.content.grammar.length, 2);
  const cards = [...drawer.innerHTML.matchAll(/<div class="vocab-card"([^>]*)>/g)].map((match) => ({
    dataset: Object.fromEntries([...match[1].matchAll(/data-([\w-]+)="([^"]*)"/g)]
      .map((attribute) => [attribute[1].replace(/-([a-z])/g, (_, letter) => letter.toUpperCase()), attribute[2]])),
  }));
  assert.equal(cards.length, 2, drawer.innerHTML);

  drawer.onclick({ target: { closest(selector) { return selector === '.vocab-card' ? cards[1] : null; } }, stopPropagation() {} });

  const popup = app.context.document.body.children.at(-1);
  const html = popup.innerHTML;
  assert.equal(popup.dataset.expanded, 'true');
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
  assert.match(html, /class="vw-title">Conditionals<\/h2>/);
  assert.match(html, /class="vw-structure">If \+ past, would \+ verb<\/div>/);
  assert.match(html, /虚拟条件句/);
  assert.doesNotMatch(html, /If \+ present, will \+ verb|真实条件句/);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.plays, 0);
  assert.equal(app.player.toggles, 0);
});

test('second duplicate-title preview click opens its own definition and context', async () => {
  const { app, popup, detail } = await bootDuplicateWordPreview();

  popup.dispatchEvent({
    type: 'click', target: vocabActionTarget({}, null, detail),
    preventDefault() {}, stopPropagation() {},
  });

  assert.equal(app.context.document.body.children.at(-1), popup);
  assert.equal(popup.dataset.expanded, 'true');
  const html = popup.innerHTML;
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
  assert.match(html, /class="vw-title">bank<\/h2>/);
  assert.match(html, /class="vw-definition-zh">银行<\/div>/);
  assert.match(html, /class="vw-context-en vw-context-play" data-play-seg="[^"]+"[^>]*>The bank\./);
  assert.match(html, /class="vw-context-zh">银行。<\/div>/);
  assert.doesNotMatch(html, /河岸/);
});

test('second duplicate-title preview add saves its own definition and context', async () => {
  const { app, popup, detail } = await bootDuplicateWordPreview();

  popup.dispatchEvent({
    type: 'click',
    target: vocabActionTarget({ vocabAction: 'add', vocabTitle: 'bank' }, 'words', detail),
    preventDefault() {}, stopPropagation() {},
  });

  assert.equal(app.state.vocab.length, 1);
  assert.equal(app.state.vocab[0].word, 'bank');
  assert.equal(app.state.vocab[0].meaning, '银行');
  assert.equal(app.state.vocab[0].seg, 1);
  assert.equal(app.state.vocab[0].context.en, 'The bank.');
  assert.equal(app.state.vocab[0].context.zh, '银行。');
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
});

test('screen vocabulary opens phrase and grammar details instead of the missing-word fallback', () => {
  const app = bootApp();
  const unit = {
    content: {
      phrases: [{ phrase: 'take off', seg: 2, usage: '起飞；脱下', examples: [{ en: 'The plane will take off.', zh: '飞机将要起飞。' }] }],
      grammar: [{ title: 'used to', seg: 2, structure: 'used to do', definition: '过去常常', examples: [{ en: 'I used to walk.', zh: '我过去常走路。' }] }],
    },
  };
  app.context.LApp.ctx = () => ({ course: { id: 'c1' }, unit, player: app.player, curSeg: 2 });

  app.context.LApp.openWord('take off', unit, 'phrases');
  assert.match(app.getElement('word-pop-body').innerHTML, /表达/);
  assert.match(app.getElement('word-pop-body').innerHTML, /起飞；脱下/);
  assert.match(app.getElement('word-pop-body').innerHTML, /飞机将要起飞/);

  app.context.LApp.openWord('used to', unit, 'grammar');
  assert.match(app.getElement('word-pop-body').innerHTML, /其他/);
  assert.match(app.getElement('word-pop-body').innerHTML, /used to do/);
  assert.match(app.getElement('word-pop-body').innerHTML, /过去常常/);
  assert.match(app.getElement('word-pop-body').innerHTML, /我过去常走路/);
});

test('screen vocabulary keeps phrase and grammar representation within the six-row cap', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  const unit = {
    content: {
      words: ['one', 'two', 'three', 'four', 'five'].map((word) => ({ word, seg: 2, meaning: word })),
      phrases: [{ phrase: 'take off', seg: 2, usage: '起飞' }],
      grammar: [{ title: 'used to', seg: 2, definition: '过去常常' }],
    },
  };

  app.context.LModes.renderVocab(box, unit, () => {}, 2, 'one two three four five take off used to');

  assert.equal((box.innerHTML.match(/class="vocab-row"/g) || []).length, 6);
  assert.match(box.innerHTML, /take off/);
  assert.match(box.innerHTML, /used to/);
});

test('screen vocabulary matches unnumbered phrases and grammar but excludes other sentences', () => {
  const app = bootApp();
  const box = createElement('vocab-rail');
  const unit = {
    content: {
      phrases: [
        { phrase: 'take off', seg: 3, usage: '错误句' },
        { phrase: 'used to', usage: '过去常常' },
      ],
      grammar: [{ title: 'be delighted to', structure: 'be delighted to do', definition: '很高兴做某事' }],
    },
  };

  app.context.LModes.renderVocab(box, unit, () => {}, 2, 'We used to be delighted to take off.');

  assert.match(box.innerHTML, /used to/);
  assert.match(box.innerHTML, /be delighted to/);
  assert.doesNotMatch(box.innerHTML, /错误句/);
});

test('word details preserve notes and both string and object examples', () => {
  const app = bootApp();
  const unit = {
    vocabulary: [{
      word: 'delighted', seg: 2, meanings: [{ pos: 'adj.', meaning: '高兴的' }],
      note: 'be delighted to do sth', examples: ['I am delighted to meet you.', { en: 'She was delighted.', zh: '她很高兴。' }],
    }],
  };

  app.context.LApp.openWord('delighted', unit);

  const html = app.getElement('word-pop-body').innerHTML;
  assert.match(html, /be delighted to do sth/);
  assert.match(html, /I am delighted to meet you/);
  assert.match(html, /She was delighted/);
  assert.match(html, /她很高兴/);
});

test('clicked word details omit duplicate context when examples exist and keep it without examples', () => {
  const app = bootApp();
  const source = 'I am delighted to meet you.';
  const unit = { vocabulary: [
    { word: 'delighted', seg: 0, examples: [source] },
    { word: 'happy', seg: 0, meaning: '高兴的' },
  ] };
  app.player.segments = [{ en: source, zh: '我很高兴见到你。' }];

  app.context.LApp.openWord('delighted', unit);
  let html = app.getElement('word-pop-body').innerHTML;
  assert.equal((html.match(/class="vw-context"/g) || []).length, 0);
  assert.equal((html.match(/I am delighted to meet you\./g) || []).length, 1);

  app.context.LApp.openWord('happy', unit);
  html = app.getElement('word-pop-body').innerHTML;
  assert.equal((html.match(/class="vw-context"/g) || []).length, 1);
  assert.match(html, /class="vw-context-en vw-context-play" data-play-seg="[^"]+"[^>]*>I am delighted to meet you\./);
});

test('sentence annotations render full vocabulary, phrase, and grammar details with context', () => {
  const app = bootApp();
  const unit = {
    content: {
      words: [{ word: 'early', seg: 0, meanings: [{ pos: 'adv.', meaning: '提前' }] }],
      phrases: [{ phrase: 'take off', seg: 0, usage: '起飞；脱下' }],
      grammar: [{ title: 'used to', seg: 0, structure: 'used to do', definition: '过去常常' }],
    },
  };
  const segments = [{ en: 'We used to take off early.' }];
  app.context.LModes.annotationIndex(unit, segments);
  const details = [
    app.context.LModes.explainAt(0, 5, 'early'),
    app.context.LModes.explainAt(0, 3, 'off'),
    app.context.LModes.explainAt(0, 1, 'used'),
  ];
  const html = details.map((list) => app.context.LModes.annotationHtml(list, '')).join('');
  assert.equal((html.match(/<article class="vocab-detail /g) || []).length, 3);
  assert.match(html, /class="vw-category">词汇<\/span>/);
  assert.match(html, /class="vw-title">early<\/h2>/);
  assert.match(html, /class="vw-definition-zh">提前<\/div>/);
  assert.match(html, /class="vw-category">表达<\/span>/);
  assert.match(html, /class="vw-title">take off<\/h2>/);
  assert.match(html, /class="vw-note">起飞；脱下<\/div>/);
  assert.match(html, /class="vw-category">其他<\/span>/);
  assert.match(html, /class="vw-title">used to<\/h2>/);
  assert.match(html, /class="vw-structure">used to do<\/div>/);
  assert.match(html, /class="vw-note">过去常常<\/div>/);
  assert.match(html, /class="vw-context-en">We used to take off early\.<\/div>/);
});

test('word detail HTML escapes lesson-provided meanings', () => {
  const app = bootApp();
  const html = app.context.LModes.annotationHtml([
    { kind: 'words', item: { word: 'alpha', meanings: [{ meaning: '<img src=x onerror=alert(1)>' }] } },
  ], 'alpha');
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /&lt;img/);
});



test('subtitle annotations expose defined vocabulary words as keyboard anchors', () => {
  const app = bootApp();
  const words = ['early', 'placeholder', 'plain'].map((text) => {
    const element = createElement(text);
    element.textContent = text;
    return element;
  });
  const root = createElement('annotation-root');
  root.querySelectorAll = (selector) => selector === '.w' ? words : [];

  app.context.LModes.annotate(root, 0, 'Early placeholder plain', { vocabulary: [
    { word: 'early', meanings: [{ pos: 'adv.', meaning: '提前' }] },
    { word: 'placeholder' },
  ] });

  assert.equal(words[0].classList.contains('key'), true);
  assert.equal(words[0].getAttribute('tabindex'), '0');
  assert.equal(words[0].getAttribute('role'), 'button');
  assert.equal(words[1].classList.contains('key'), true);
  assert.equal(words[1].getAttribute('tabindex'), null);
  assert.equal(words[1].getAttribute('role'), null);
  assert.equal(words[2].classList.contains('key'), false);
  assert.equal(words[2].getAttribute('tabindex'), null);
});

test('subtitle decoration makes vocabulary words and sentence tags keyboard focusable', () => {
  const app = bootApp();
  const words = ['We', 'used', 'to', 'take', 'off', 'early'].map((text, index) => {
    const element = createElement('word-' + index);
    element.textContent = text;
    element.dataset.wi = String(index);
    return element;
  });
  const english = createElement('seg-en');
  const body = createElement('seg-body');
  let tags;
  body.appendChild = (element) => { tags = element; };
  const segment = createElement('seg');
  segment.dataset.i = '0';
  segment.querySelectorAll = (selector) => selector === '.w' ? words : [];
  segment.querySelector = (selector) => {
    if (selector === '.seg-en') return english;
    if (selector === '.seg-body') return body;
    return null;
  };
  const list = createElement('seg-list');
  list.querySelectorAll = (selector) => selector === '.seg' ? [segment] : [];
  app.context.document.createElement = () => createElement('seg-tags');
  const unit = { content: {
    words: [{ word: 'early', seg: 0, meanings: [{ meaning: '提前' }] }],
    phrases: [{ phrase: 'take off', seg: 0, usage: '起飞' }],
    grammar: [{ title: 'used to', seg: 0, definition: '过去常常' }],
  } };

  app.context.LModes.decorate(list, [{ en: 'We used to take off early' }], unit);

  assert.equal(words[5].getAttribute('tabindex'), '0');
  assert.equal(words[5].getAttribute('role'), 'button');
  for (const index of [1]) {
    assert.equal(words[index].classList.contains('gr'), true);
    assert.equal(words[index].getAttribute('tabindex'), '0');
    assert.equal(words[index].getAttribute('role'), 'button');
  }
  for (const index of [3, 4]) {
    assert.equal(words[index].classList.contains('ph'), true);
    assert.equal(words[index].getAttribute('tabindex'), '0');
    assert.equal(words[index].getAttribute('role'), 'button');
  }
  const tagOpenings = tags.innerHTML.match(/<span class="seg-tag[^"]*"[^>]*>/g) || [];
  assert.equal(tagOpenings.length, 2);
  for (const tag of tagOpenings) {
    assert.match(tag, /tabindex="0"/);
    assert.match(tag, /role="button"/);
  }
});

test('keyboard shortcuts do not navigate or play from a focusable subtitle anchor', () => {
  const app = bootApp();
  const word = createElement('early');
  word.textContent = 'early';
  const root = createElement('annotation-root');
  root.querySelectorAll = (selector) => selector === '.w' ? [word] : [];
  app.context.LModes.annotate(root, 0, 'Early', { vocabulary: [
    { word: 'early', meanings: [{ meaning: '提前' }] },
  ] });
  const target = {
    tagName: 'SPAN',
    closest(selector) {
      return selector.includes('[role="button"]') && word.getAttribute('role') === 'button' ? word : null;
    },
  };
  app.getElement('view-study').classList.add('on');

  app.keydown(' ', target);
  app.keydown('ArrowRight', target);
  app.keydown('ArrowLeft', target);

  assert.equal(app.player.toggles, 0);
  assert.deepEqual(app.player.navigations, []);
});

test('subtitle phrase tokens open the complete phrase annotation instead of the word fallback', async () => {
  const app = await bootAnnotationStudy();
  const { anchor } = studyClickTarget('word', { text: 'off', wi: 4 });

  clickStudy(app, anchor);

  const html = anchoredPopup(app).innerHTML;
  assert.match(html, /data-vocab-kind="phrases"/);
  assert.match(html, /class="vw-title">take off<\/h2>/);
  assert.match(html, /起飞；脱下/);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.plays, 0);
  assert.equal(app.player.toggles, 0);
});

test('subtitle grammar tokens open the complete grammar annotation instead of the word fallback', async () => {
  const app = await bootAnnotationStudy();
  const { anchor } = studyClickTarget('word', { text: 'used', wi: 1 });

  clickStudy(app, anchor);

  const html = anchoredPopup(app).innerHTML;
  assert.match(html, /data-vocab-kind="grammar"/);
  assert.match(html, /class="vw-title">used to<\/h2>/);
  assert.match(html, /过去常常/);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.plays, 0);
  assert.equal(app.player.toggles, 0);
});

test('unannotated subtitle tokens retain the local word lookup fallback', async () => {
  const app = await bootAnnotationStudy();
  const { anchor } = studyClickTarget('word', { text: 'missing', wi: 6 });

  clickStudy(app, anchor);

  assert.match(anchoredPopup(app).innerHTML, /class="wp-word">missing<\/div>/);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.plays, 0);
});

test('sentence phrase and grammar tags open their entries without seeking or playing', async () => {
  const app = await bootAnnotationStudy();
  const phrase = studyClickTarget('tag', { text: '词组 take off', tag: 'phrases:0' }).anchor;
  const grammar = studyClickTarget('tag', { text: '语法 used to', tag: 'grammar:0' }).anchor;

  clickStudy(app, phrase);
  let html = anchoredPopup(app).innerHTML;
  assert.match(html, /data-vocab-kind="phrases"/);
  assert.match(html, /class="vw-title">take off<\/h2>/);

  clickStudy(app, grammar);
  html = anchoredPopup(app).innerHTML;
  assert.match(html, /data-vocab-kind="grammar"/);
  assert.match(html, /class="vw-title">used to<\/h2>/);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.cur, -1);
  assert.equal(app.player.plays, 0);
  assert.equal(app.player.toggles, 0);
});

test('annotation clicks preserve no-vocab, cloze and blind protections', async () => {
  const app = await bootAnnotationStudy();
  const word = studyClickTarget('word', { text: 'early', wi: 5, cloze: true }).anchor;
  const tag = studyClickTarget('tag', { text: '词组 take off', tag: 'phrases:0' }).anchor;
  const popup = app.getElement('word-pop');

  app.context.document.body.classList.add('no-vocab');
  clickStudy(app, word);
  clickStudy(app, tag);
  assert.equal(popup.classList.contains('show'), false);
  assert.equal(word.classList.contains('cz-on'), false);

  app.context.document.body.classList.remove('no-vocab');
  app.context.LModes.set('cloze');
  clickStudy(app, word);
  assert.equal(word.classList.contains('cz-on'), true);
  assert.equal(popup.classList.contains('show'), false);

  const list = app.getElement('seg-list');
  const blindSegment = { dataset: { i: '0' }, closest() { return null; } };
  list.classList.add('m-blind');
  word.closest = (selector) => {
    if (selector === '.w') return word;
    if (selector === '.seg[data-i]' || selector === '.seg') return blindSegment;
    if (selector === '#seg-list') return list;
    return null;
  };
  tag.closest = (selector) => {
    if (selector === '.seg-tag[data-tag]') return tag;
    if (selector === '.seg' || selector === '.seg[data-i]') return blindSegment;
    if (selector === '#seg-list') return list;
    return null;
  };
  clickStudy(app, word);
  clickStudy(app, tag);
  assert.equal(popup.classList.contains('show'), false);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.plays, 0);
  assert.equal(app.player.toggles, 0);
});

test('Enter and Space activate role-button subtitle tokens without global playback or navigation', async () => {
  const app = await bootAnnotationStudy();
  const { anchor } = studyClickTarget('word', { text: 'off', wi: 4 });
  anchor.setAttribute('role', 'button');
  anchor.setAttribute('tabindex', '0');
  const clicks = activateStudyAnchorOnClick(app, anchor);

  const enter = app.studyKeydown('Enter', anchor);
  const space = app.studyKeydown(' ', anchor);

  assert.equal(clicks(), 2);
  assert.equal(enter.defaultPrevented, true);
  assert.equal(space.defaultPrevented, true);
  assert.match(anchoredPopup(app).innerHTML, /data-vocab-kind="phrases"/);
  assert.deepEqual(app.player.navigations, []);
  assert.equal(app.player.toggles, 0);
  assert.equal(app.player.plays, 0);
});

test('Enter and Space activate role-button sentence tags without global playback or navigation', async () => {
  const app = await bootAnnotationStudy();
  const { anchor } = studyClickTarget('tag', { text: '语法 used to', tag: 'grammar:0' });
  anchor.setAttribute('role', 'button');
  anchor.setAttribute('tabindex', '0');
  const clicks = activateStudyAnchorOnClick(app, anchor);

  const enter = app.studyKeydown('Enter', anchor);
  const space = app.studyKeydown(' ', anchor);

  assert.equal(clicks(), 2);
  assert.equal(enter.defaultPrevented, true);
  assert.equal(space.defaultPrevented, true);
  assert.match(anchoredPopup(app).innerHTML, /data-vocab-kind="grammar"/);
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.cur, -1);
  assert.deepEqual(app.player.navigations, []);
  assert.equal(app.player.toggles, 0);
  assert.equal(app.player.plays, 0);
});

test('annotations keep global indexes and render at most three escaped full details', () => {
  const app = bootApp();
  const unit = { content: { words: [
    { word: 'one', seg: 0, meanings: [{ meaning: '一' }] },
    { word: 'two', seg: 0, meanings: [{ meaning: '二' }] },
    { word: 'three', seg: 0, meanings: [{ meaning: '三' }] },
    { word: '<img src=x onerror=alert(1)>', seg: 0 },
  ] } };
  const segments = [{ en: 'One two three.', zh: '一二三。' }];
  app.context.LModes.annotationIndex(unit, segments);
  const entries = unit.content.words.map((item, index) => ({ kind: 'words', item, index }));

  assert.equal(app.context.LModes.lookupAnnotations(0, 0)[0].index, 0);
  assert.equal(app.context.LModes.explainAt(0, 2, 'three')[0].index, 2);
  assert.equal(entries[3].index, 3);
  const html = app.context.LModes.annotationHtml(entries, 'One');
  assert.equal((html.match(/<article class="vocab-detail /g) || []).length, 3);
  assert.match(html, /class="vw-context-en">One two three\.<\/div>/);
  assert.doesNotMatch(html, /<img/);
  assert.doesNotMatch(app.context.LModes.annotationHtml([], 'missing'), /外部词典|Google|http/);
  assert.match(app.context.LModes.annotationHtml([], 'missing'), /本课未收录/);
});

test('hover annotations show complete details by default while clicked details stay pinned', () => {
  const app = bootApp();
  const unit = { vocabulary: [{
    word: 'early', seg: 0,
    pronunciations: [{ accent: 'us', ipa: '/ˈɜːli/' }, { accent: 'uk', ipa: '/ˈɜːliː/' }],
    meanings: [
      { pos: 'adv.', definition_en: 'before the expected time', meaning: '提前',
        examples: [{ en: 'We arrived early.', zh: '我们提前到达。' }] },
      { pos: 'adj.', definition_en: 'arriving before others', meaning: '早的' },
    ],
    note: 'local note',
  }] };
  const segments = [{ en: 'We left early.', zh: '我们提前离开了。' }];
  app.player.segments = segments;
  app.context.LModes.annotationIndex(unit, segments);
  const preview = app.context.LModes.annotationHtml(app.context.LModes.explainAt(0, 5, 'early'), 'early');

  assert.match(preview, /^<div class="hl-pop-full"><article class="vocab-detail /);
  assert.match(preview, /class="vw-title">early<\/h2>/);
  assert.match(preview, /class="vw-pos-list"/);
  assert.equal((preview.match(/class="vw-pron"/g) || []).length, 2);
  assert.match(preview, /class="vw-accent">US<\/span>/);
  assert.match(preview, /data-accent="en-US"/);
  assert.match(preview, /data-accent="en-GB"/);
  assert.match(preview, /class="vw-definition-zh">提前<\/div>/);
  assert.match(preview, /class="vw-definition-zh">早的<\/div>/);
  assert.match(preview, /before the expected time/);
  assert.match(preview, /arriving before others/);
  assert.match(preview, /local note/);
  assert.match(preview, /class="vw-example-en">We arrived early\.<\/div>/);
  assert.match(preview, /class="vw-context-en vw-context-play" data-play-seg="[^"]+"[^>]*>We left early\./);
  assert.match(preview, /data-vocab-action="speak"/);
  assert.match(preview, /data-vocab-action="add"/);
  assert.match(preview, /data-vocab-action="copy"/);
  const phrasePreview = app.context.LModes.annotationHtml([{
    kind: 'phrases', item: { phrase: 'take off', usage: '起飞', structure: 'take + off' },
  }], 'take off');
  assert.match(phrasePreview, /^<div class="hl-pop-full"><article class="vocab-detail /);
  assert.match(phrasePreview, /class="vw-title">take off<\/h2>/);
  assert.match(phrasePreview, /class="vw-note">起飞<\/div>/);
  assert.match(phrasePreview, /class="vw-structure">take \+ off<\/div>/);

  app.context.LApp.openWord('early', unit, 'words');
  const detail = app.getElement('word-pop-body').innerHTML;
  assert.doesNotMatch(detail, /hl-pop-preview/);
  assert.doesNotMatch(detail, /class="vw-context"/);
  assert.match(detail, /arriving before others/);
  assert.match(detail, /local note/);
  assert.match(detail, /data-vocab-action="copy"/);
});

test('lookup renders rich local details for every category and never links to an external dictionary', () => {
  const app = bootApp();
  const unit = { id: 'u1', content: {
    words: [{
      word: 'early', seg: 0,
      pronunciations: [{ accent: 'us', ipa: '/ˈɜːli/' }, { accent: 'uk', ipa: '/ˈɜːli/' }],
      meanings: [{ pos: 'adv.', definition_en: 'before the expected time', meaning: '提前' }],
      note: 'local note',
    }],
    phrases: [{ phrase: 'take off', seg: 0, usage: '起飞', examples: [{ en: 'The plane will take off.', zh: '飞机将要起飞。' }] }],
    grammar: [{ title: 'used to', seg: 0, structure: 'used to do', definition: '过去常常' }],
  } };
  app.context.LApp.ctx = () => ({ course: { id: 'c1' }, unit, player: app.player, curSeg: 0 });
  app.player.segments = [{ en: 'We used to take off early.', zh: '我们过去常常提前起飞。' }];

  app.context.LApp.openWord('early', unit, 'words');
  let html = app.getElement('word-pop-body').innerHTML;
  assert.match(html, /^<article class="vocab-detail /);
  assert.match(html, /data-accent="en-US"/);
  assert.match(html, /data-accent="en-GB"/);
  assert.match(html, /before the expected time/);
  assert.match(html, /提前/);
  assert.match(html, /We used to take off early\./);
  assert.match(html, /local note/);
  assert.match(html, /data-vocab-action="copy"/);

  app.context.LApp.openWord('take off', unit, 'phrases');
  html = app.getElement('word-pop-body').innerHTML;
  assert.match(html, /表达/);
  assert.match(html, /飞机将要起飞/);

  app.context.LApp.openWord('used to', unit, 'grammar');
  html = app.getElement('word-pop-body').innerHTML;
  assert.match(html, /其他/);
  assert.match(html, /used to do/);
  assert.doesNotMatch(html, /google|外部词典|href="http/i);

  app.context.LApp.openWord('missing', unit, 'words');
  html = app.getElement('word-pop-body').innerHTML;
  assert.match(html, /本课.*未收录/);
  assert.doesNotMatch(html, /google|外部词典|href="http|<article/i);
});

test('vocabulary snapshots retain rich source data, context and kind while deduplicating word plus kind', () => {
  const app = bootApp();
  const segment = { en: 'Take off early.', zh: '提前起飞。' };
  const hit = {
    phrase: 'take off', seg: 0, usage: '起飞',
    pronunciations: [{ accent: 'uk', ipa: '/teɪk ɒf/' }],
    meanings: [{ pos: 'phr.', definition_en: 'leave the ground', meaning: '起飞' }],
    examples: [{ en: 'The plane will take off.', zh: '飞机将要起飞。' }],
    note: 'local phrase',
  };
  app.context.LApp.ctx = () => ({ course: { id: 'c1' }, unit: { id: 'u1' }, player: app.player, curSeg: 0 });
  app.player.segments = [segment];

  app.context.LApp.addWord('take off', hit, 'phrases');
  app.context.LApp.addWord('take off', hit, 'phrases');
  app.context.LApp.addWord('take off', hit, 'words');

  assert.equal(app.state.vocab.length, 2);
  const saved = app.state.vocab[0];
  assert.equal(saved.word, 'take off');
  assert.equal(saved.kind, 'phrases');
  assert.equal(saved.meaning, '起飞');
  assert.deepEqual(JSON.parse(JSON.stringify(saved.pronunciations)), hit.pronunciations);
  assert.deepEqual(JSON.parse(JSON.stringify(saved.meanings)), hit.meanings);
  assert.deepEqual(JSON.parse(JSON.stringify(saved.examples)), hit.examples);
  assert.equal(saved.note, 'local phrase');
  assert.equal(saved.course, 'c1');
  assert.equal(saved.unit, 'u1');
  assert.equal(saved.seg, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(saved.context)), segment);
  assert.equal(Number.isFinite(saved.at), true);
});

test('word popup restores the opener focus after close button, backdrop, and Escape', () => {
  for (const method of ['close-button', 'backdrop', 'escape']) {
    const anchor = createElement('word-anchor');
    const popup = createElement('word-pop');
    const close = createElement('word-pop-close');
    const body = createElement('word-pop-body');
    close.closest = (selector) => selector.split(',').map((part) => part.trim()).includes('button') ? close : null;
    close.parentElement = popup;
    body.parentElement = popup;
    const app = bootApp({}, { elements: {
      'word-anchor': anchor, 'word-pop': popup, 'word-pop-close': close, 'word-pop-body': body,
    } });
    let focusCalls = 0;
    const trackFocus = anchor.onFocus;
    anchor.onFocus = (element) => { focusCalls++; trackFocus(element); };
    app.context.document.activeElement = anchor;
    app.context.LApp.openWord('apple', { vocabulary: [{ word: 'apple', meaning: '苹果' }] });
    assert.equal(app.context.document.activeElement, close, `${method}: opening moves focus to the close control`);
    app.context.document.activeElement = method === 'close-button' ? close : body;

    if (method === 'close-button') close.click();
    else if (method === 'backdrop') popup.onclick({ target: popup });
    else {
      app.getElement('view-study').classList.add('on');
      app.keydown('Escape', close);
    }

    assert.equal(popup.classList.contains('show'), false, method);
    assert.equal(app.context.document.activeElement, anchor, method);
    assert.equal(focusCalls, 1, method);
  }
});

test('word popup restores the opener focus when nonfocusable interaction leaves focus on body', () => {
  for (const method of ['close-button', 'backdrop', 'escape']) {
    const anchor = createElement('word-anchor');
    const popup = createElement('word-pop');
    const close = createElement('word-pop-close');
    const body = createElement('word-pop-body');
    body.parentElement = popup;
    const app = bootApp({}, { elements: {
      'word-anchor': anchor, 'word-pop': popup, 'word-pop-close': close, 'word-pop-body': body,
    } });
    let focusCalls = 0;
    const trackFocus = anchor.onFocus;
    anchor.onFocus = (element) => { focusCalls++; trackFocus(element); };
    app.context.document.activeElement = anchor;
    app.context.LApp.openWord('apple', { vocabulary: [{ word: 'apple', meaning: '苹果' }] });
    assert.equal(app.context.document.activeElement, close, `${method}: opening moves focus to the close control`);
    app.context.document.activeElement = app.context.document.body;

    if (method === 'close-button') close.click();
    else if (method === 'backdrop') popup.onclick({ target: popup });
    else {
      app.getElement('view-study').classList.add('on');
      app.keydown('Escape', app.context.document.body);
    }

    assert.equal(popup.classList.contains('show'), false, method);
    assert.equal(app.context.document.activeElement, anchor, method);
    assert.equal(focusCalls, 1, method);
  }
});

test('word popup keeps Tab and Shift+Tab within its visible focusable controls', () => {
  const popup = createElement('word-pop');
  const close = createElement('word-pop-close');
  const action = createElement('word-action');
  const hidden = createElement('word-hidden');
  const disabled = createElement('word-disabled');
  const skipped = createElement('word-skipped');
  hidden.hidden = true;
  disabled.disabled = true;
  skipped.setAttribute('tabindex', '-1');
  for (const element of [close, action, hidden, disabled, skipped]) element.parentElement = popup;
  const focusable = [close, action, hidden, disabled];
  popup.querySelectorAll = (selector) => selector.includes('button:not([disabled])') ? focusable : [];
  const outside = createElement('outside-control');
  const app = bootApp({}, { elements: { 'word-pop': popup, 'word-pop-close': close, 'word-action': action } });
  app.context.LApp.openWord('apple', { vocabulary: [{ word: 'apple', meaning: '苹果' }] });
  const tab = (shiftKey, target) => {
    app.context.document.activeElement = target;
    return app.keydown('Tab', target, shiftKey);
  };
  const tabFromOutside = (shiftKey) => tab(shiftKey, outside);

  assert.equal(tab(false, action).defaultPrevented, true);
  assert.equal(app.context.document.activeElement, close);
  assert.equal(tab(true, close).defaultPrevented, true);
  assert.equal(app.context.document.activeElement, action);
  assert.equal(tab(false, close).defaultPrevented, false);
  assert.equal(tab(true, action).defaultPrevented, false);
  assert.equal(tabFromOutside(false).defaultPrevented, true);
  assert.equal(app.context.document.activeElement, close);
  assert.equal(tabFromOutside(true).defaultPrevented, true);
  assert.equal(app.context.document.activeElement, action);

  close.click();
  assert.equal(tabFromOutside(false).defaultPrevented, false);
  assert.equal(app.context.document.activeElement, outside);
  assert.equal(tabFromOutside(true).defaultPrevented, false);
  assert.equal(app.context.document.activeElement, outside);
});

test('word popup blocks global playback shortcuts but keeps inner actions usable', () => {
  const app = bootApp({ subMode: 'both', pauseEach: false });
  app.getElement('view-study').classList.add('on');
  app.context.LApp.openWord('apple', { vocabulary: [{ word: 'apple', meaning: '苹果' }] });
  app.context.document.activeElement = app.getElement('word-pop-body');

  app.keydown('ArrowRight', app.getElement('word-pop-body'));
  app.keydown(' ', app.getElement('word-pop-body'));
  app.keydown('b', app.getElement('word-pop-body'));
  app.keydown('d', app.getElement('word-pop-body'));
  app.keydown('k', app.getElement('word-pop-body'));

  assert.deepEqual(app.player.navigations, []);
  assert.equal(app.player.toggles, 0);
  assert.equal(app.context.LModes.get(), 'both');
  assert.equal(app.context.LApp.activeTab(), 'text');
  assert.equal(app.state.settings.pauseEach, false);
  const enter = {
    type: 'keydown', key: 'Enter', target: createElement('word-action'), defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
  };
  app.getElement('word-pop').dispatchEvent(enter);
  assert.equal(enter.defaultPrevented, false);
});

test('word popup does not steal focus when it moved outside before closing', () => {
  const anchor = createElement('word-anchor');
  const popup = createElement('word-pop');
  const body = createElement('word-pop-body');
  const outside = createElement('outside-control');
  body.parentElement = popup;
  const app = bootApp({}, { elements: {
    'word-anchor': anchor, 'word-pop': popup, 'word-pop-body': body,
  } });
  let anchorFocusCalls = 0;
  const trackFocus = anchor.onFocus;
  anchor.onFocus = (element) => { anchorFocusCalls++; trackFocus(element); };
  app.context.document.activeElement = anchor;
  app.context.LApp.openWord('apple', { vocabulary: [{ word: 'apple', meaning: '苹果' }] });
  app.context.document.activeElement = outside;

  app.getElement('word-pop-close').click();

  assert.equal(popup.classList.contains('show'), false);
  assert.equal(app.context.document.activeElement, outside);
  assert.equal(anchorFocusCalls, 0);
});

test('word popup speech reports constructor, cancel and speak exceptions through a readable toast', () => {
  const failures = {
    constructor(app) {
      app.context.SpeechSynthesisUtterance = function () { throw new Error('constructor failed'); };
      app.context.speechSynthesis = { cancel() {}, speak() {} };
    },
    cancel(app) {
      app.context.SpeechSynthesisUtterance = function (text) { this.text = text; };
      app.context.speechSynthesis = { cancel() { throw new Error('cancel failed'); }, speak() {} };
    },
    speak(app) {
      app.context.SpeechSynthesisUtterance = function (text) { this.text = text; };
      app.context.speechSynthesis = { cancel() {}, speak() { throw new Error('speak failed'); } };
    },
  };
  for (const [name, arrange] of Object.entries(failures)) {
    const app = bootApp();
    arrange(app);
    app.context.LApp.openWord('apple', { vocabulary: [{ word: 'apple', meaning: '苹果' }] });

    assert.doesNotThrow(() => app.getElement('word-pop-body').onclick({
      target: vocabActionTarget({ speak: 'apple' }, 'words'),
    }), name);
    assert.match(app.getElement('toast').textContent, /朗读失败/, name);
    assert.equal(app.getElement('word-pop').classList.contains('show'), true, name);
  }
});

test('word popup speech reports asynchronous utterance errors through a readable toast', () => {
  const app = bootApp();
  let utterance;
  app.context.SpeechSynthesisUtterance = function (text) { this.text = text; };
  app.context.speechSynthesis = { cancel() {}, speak(value) { utterance = value; } };
  app.context.LApp.openWord('apple', { vocabulary: [{ word: 'apple', meaning: '苹果' }] });
  app.getElement('word-pop-body').onclick({
    target: vocabActionTarget({ speak: 'apple' }, 'words'),
  });
  assert.equal(app.getElement('toast').textContent, '');

  utterance.onerror({ error: 'synthesis-failed' });

  assert.match(app.getElement('toast').textContent, /朗读失败/);
  assert.equal(app.getElement('word-pop').classList.contains('show'), true);
});

test('word popup delegates rich speak, add and clipboard actions without opening another card', async () => {
  const app = bootApp();
  const unit = { vocabulary: [{ word: 'apple', meaning: '苹果', seg: 0 }] };
  app.context.LApp.ctx = () => ({ course: { id: 'c1' }, unit, player: app.player, curSeg: 0 });
  app.player.segments = [{ en: 'An apple.', zh: '一个苹果。' }];
  app.context.LApp.openWord('apple', unit, 'words');
  const popup = app.getElement('word-pop');
  const body = app.getElement('word-pop-body');
  const spoken = [];
  const copied = [];
  app.context.SpeechSynthesisUtterance = function (text) { this.text = text; };
  app.context.speechSynthesis = {
    cancel() { spoken.push('cancel'); },
    speak(value) { spoken.push([value.text, value.lang]); },
  };
  app.context.navigator.clipboard = { writeText(value) { copied.push(value); return Promise.resolve(); } };

  body.onclick({ target: vocabActionTarget({ speak: 'apple', accent: 'en-GB' }, 'words') });
  assert.deepEqual(spoken, ['cancel', ['apple', 'en-GB']]);
  assert.equal(popup.classList.contains('show'), true);

  body.onclick({ target: vocabActionTarget({ vocabAction: 'copy', vocabTitle: 'apple' }, 'words') });
  await Promise.resolve();
  assert.deepEqual(copied, ['apple']);
  assert.equal(popup.classList.contains('show'), true);

  body.onclick({ target: vocabActionTarget({ vocabAction: 'add', vocabTitle: 'apple' }, 'words') });
  assert.equal(app.state.vocab.length, 1);
  assert.equal(app.state.vocab[0].word, 'apple');
  assert.equal(popup.classList.contains('show'), false);
});

test('words panel uses shared rich cards and handles both rich and legacy add actions', async () => {
  const app = bootSegmentedStudy({});
  await new Promise(setImmediate);
  const current = app.context.LApp.ctx();
  current.unit.resolvedContent = { words: [{
    word: 'early', seg: 0, meanings: [{ pos: 'adv.', definition_en: 'before expected time', meaning: '提前' }],
  }] };
  app.context.LApp.setTab('words');
  const panel = app.getElement('panel');

  assert.match(panel.innerHTML, /<article class="vocab-detail /);
  assert.match(panel.innerHTML, /before expected time/);
  assert.match(panel.innerHTML, /data-vocab-action="add"/);
  panel.onclick({ target: vocabActionTarget({ vocabAction: 'add', vocabTitle: 'early' }, 'words') });
  assert.equal(app.state.vocab[0].word, 'early');
  panel.onclick({ target: vocabActionTarget({ addword: 'early' }) });
  assert.equal(app.state.vocab.length, 1);
});

test('words panel add uses the indexed second duplicate-title entry', async () => {
  const lesson = duplicateWordLesson();
  const app = await bootSegmentedStudy({}, null, {
    unitContent: lesson.content, segments: lesson.segments,
  });
  await new Promise(setImmediate);
  app.context.LApp.ctx().unit.resolvedContent = lesson.content;
  app.context.LApp.setTab('words');
  const detail = { dataset: { vocabKind: 'words', vocabIndex: '1' } };

  app.getElement('panel').onclick({
    target: vocabActionTarget({ vocabAction: 'add', vocabTitle: 'bank' }, 'words', detail),
  });

  assert.equal(app.state.vocab.length, 1);
  assert.equal(app.state.vocab[0].meaning, '银行');
  assert.equal(app.state.vocab[0].seg, 1);
  assert.equal(app.state.vocab[0].context.en, 'The bank.');
  assert.equal(app.state.vocab[0].context.zh, '银行。');
});

test('fullscreen control reports unsupported browsers instead of failing silently', () => {
  const app = bootApp();
  app.getElement('btn-fullscreen').onclick();
  assert.equal(app.getElement('toast').textContent, '当前浏览器不支持全屏');
});

test('fullscreen control enters and exits fullscreen', async () => {
  const app = bootApp();
  const calls = [];
  app.context.document.fullscreenElement = null;
  app.context.document.documentElement.requestFullscreen = () => { calls.push('enter'); return Promise.resolve(); };
  app.context.document.exitFullscreen = () => { calls.push('exit'); return Promise.resolve(); };
  app.getElement('btn-fullscreen').onclick();
  app.context.document.fullscreenElement = app.context.document.documentElement;
  app.getElement('btn-fullscreen').onclick();
  await Promise.resolve();
  assert.deepEqual(calls, ['enter', 'exit']);
});

test('fullscreen control reports a rejected fullscreen request', async () => {
  const app = bootApp();
  app.context.document.fullscreenElement = null;
  app.context.document.documentElement.requestFullscreen = () => Promise.reject(new Error('denied'));
  app.getElement('btn-fullscreen').onclick();
  await Promise.resolve();
  assert.equal(app.getElement('toast').textContent, '当前浏览器不允许全屏');
});

test('picture-in-picture is rejected for audio even when the video element has a stale source', async () => {
  const app = bootApp();
  let requests = 0;
  const video = app.getElement('video');
  video.src = 'old-video.mp4';
  video.requestPictureInPicture = () => { requests++; return Promise.resolve(); };
  app.player.kind = 'audio';
  app.getElement('btn-pip').onclick();
  await Promise.resolve();
  assert.equal(requests, 0);
  assert.equal(app.getElement('toast').textContent, '这一期是音频，没有小窗');
});

test('picture-in-picture enters for video and exits when already active', async () => {
  const app = bootApp();
  const calls = [];
  const video = app.getElement('video');
  video.src = 'video.mp4';
  video.requestPictureInPicture = () => { calls.push('enter'); return Promise.resolve(); };
  app.context.document.pictureInPictureElement = null;
  app.context.document.exitPictureInPicture = () => { calls.push('exit'); return Promise.resolve(); };
  app.player.kind = 'video';
  app.getElement('btn-pip').onclick();
  app.context.document.pictureInPictureElement = video;
  app.getElement('btn-pip').onclick();
  await Promise.resolve();
  assert.deepEqual(calls, ['enter', 'exit']);
});

test('picture-in-picture reports unsupported browsers', () => {
  const app = bootApp();
  const video = app.getElement('video');
  video.src = 'video.mp4';
  app.player.kind = 'video';
  app.getElement('btn-pip').onclick();
  assert.equal(app.getElement('toast').textContent, '当前浏览器不支持画中画');
});

test('picture-in-picture reports rejected requests', async () => {
  const app = bootApp();
  const video = app.getElement('video');
  video.src = 'video.mp4';
  video.requestPictureInPicture = () => Promise.reject(new Error('denied'));
  app.player.kind = 'video';
  app.getElement('btn-pip').onclick();
  await Promise.resolve();
  assert.equal(app.getElement('toast').textContent, '无法进入画中画');
});

test('seek slider ignores zero and non-finite media durations', () => {
  const app = bootApp();
  const seek = app.getElement('seek');
  seek.value = '500';
  app.player.duration = () => 0;
  seek.oninput();
  assert.equal(app.player.currentTime, 0);
  app.player.duration = () => NaN;
  seek.oninput();
  assert.equal(app.player.currentTime, 0);
});


test('PDF control exports a two-column handout with colors and page notes', async () => {
  const jpeg = Buffer.from([0xff, 0xd8, 0xff, 0xd9]).toString('base64');
  const texts = [];
  const rects = [];
  function makeCanvas() {
    const ctx = {
      fillStyle: '', strokeStyle: '', font: '', textAlign: 'left',
      fillRect(x, y, w, h) { rects.push({ color: this.fillStyle, x, y, w, h }); },
      fillText(text, x, y) { texts.push({ text: String(text), x, y, color: this.fillStyle }); },
      beginPath() {}, moveTo() {}, lineTo() {}, stroke() {},
      measureText(text) { return { width: String(text).length * 12 }; },
    };
    return {
      width: 0, height: 0,
      getContext() { return ctx; },
      toDataURL() { return 'data:image/jpeg;base64,' + jpeg; },
    };
  }
  const app = bootSegmentedStudy({}, null, {
    segments: [{ index: 0, start: 0, end: 5, en: 'Hello world', zh: '你好，世界' }],
    unitContent: {
      words: [{
        word: 'Hello', phonetic: '/həˈloʊ/', seg: 0,
        meanings: [{ pos: 'int.', meaning: '你好' }], note: '常用问候语',
      }],
      phrases: [], grammar: [], text: [],
    },
    setupContext(context) {
      context.document.createElement = (tag) => tag === 'canvas' ? makeCanvas() : createElement(tag);
      context.LCore.setProgressScope = () => {};
      context.LCore.getProgressScope = () => 'learn';
    },
  });
  await new Promise(setImmediate);
  app.getElement('btn-pdf').onclick();
  assert.match(app.getElement('modal-title').textContent, /导出 PDF/);
  app.getElement('pdf-opt-run').onclick();

  assert.equal(app.printCalls, 0, 'PDF export must not depend on the print dialog');
  const blob = app.lastBlob;
  assert.ok(blob, 'a PDF blob should be downloaded');
  assert.equal(blob.type, 'application/pdf');
  const bytes = Buffer.from(await blob.arrayBuffer());
  assert.match(bytes.subarray(0, 16).toString('latin1'), /^%PDF-1\.4/);
  assert.equal(bytes.subarray(-16).toString('latin1').includes('%%EOF'), true);
  assert.match(app.getElement('toast').textContent, /双栏讲义/);

  const en = texts.find((item) => item.text === 'Hello');
  const zh = texts.find((item) => item.text.startsWith('你好，世界'));
  assert.ok(en && zh, 'both columns should be rendered');
  assert.ok(zh.x > en.x + 300, 'Chinese translation should sit in the right column');
  assert.ok(rects.some((item) => item.color === '#FDEBD2'), 'word annotations should get a highlight background');
  assert.ok(texts.some((item) => item.text === '本页讲解'), 'page notes should be rendered');
  assert.ok(texts.some((item) => item.text.includes('你好')), 'word meaning should be listed in page notes');
  assert.ok(rects.some((item) => item.color === '#FCE9CE'), 'header should be on by default');
  assert.ok(texts.some((item) => item.text === 'Course'), 'footer should show the course name');

  const bands = rects.filter((item) => item.color === '#FCE9CE').length;
  app.getElement('btn-pdf').onclick();
  app.getElement('pdf-opt-header').checked = false;
  app.getElement('pdf-opt-run').onclick();
  assert.equal(rects.filter((item) => item.color === '#FCE9CE').length, bands + 1,
    'unchecking the header option keeps the first-page title band');
});

test('study toolbar opens the CEFR filter with all levels checked', async () => {
  const app = bootSegmentedStudy({});
  await new Promise(setImmediate);
  app.getElement('btn-level').onclick();
  assert.match(app.getElement('modal-title').textContent, /难度筛选/);
  const html = app.getElement('modal-body').innerHTML;
  for (const lv of ['A1', 'A2', 'B1', 'B2', 'C1', 'C2']) {
    assert.match(html, new RegExp('id="study-level-' + lv + '"[^>]*checked'));
  }
});

test('words panel respects CEFR level selection', async () => {
  const app = bootSegmentedStudy({});
  await new Promise(setImmediate);
  const current = app.context.LApp.ctx();
  current.unit.resolvedContent = { words: [
    { word: 'basic', level: 'A1', seg: 0, meanings: [{ pos: 'adj.', meaning: '基础' }] },
    { word: 'advanced', level: 'C1', seg: 0, meanings: [{ pos: 'adj.', meaning: '高级' }] },
  ] };
  app.state.settings.levels = { A1: false, A2: false, B1: false, B2: false, C1: true, C2: false };
  app.context.LApp.setTab('words');
  const html = app.getElement('panel').innerHTML;
  assert.match(html, /advanced/);
  assert.doesNotMatch(html, /basic/);
});

test('PDF level picker filters annotated explanations', async () => {
  const jpeg = Buffer.from([0xff, 0xd8, 0xff, 0xd9]).toString('base64');
  const texts = [];
  function makeCanvas() {
    const ctx = {
      fillStyle: '', strokeStyle: '', font: '', textAlign: 'left',
      fillRect() {}, fillText(text) { texts.push(String(text)); },
      beginPath() {}, moveTo() {}, lineTo() {}, stroke() {},
      measureText(text) { return { width: String(text).length * 12 }; },
    };
    return { width: 0, height: 0, getContext() { return ctx; },
      toDataURL() { return 'data:image/jpeg;base64,' + jpeg; } };
  }
  const app = bootSegmentedStudy({}, null, {
    segments: [{ index: 0, start: 0, end: 5, en: 'Basic and advanced ideas', zh: '基础与高级' }],
    unitContent: {
      words: [
        { word: 'basic', level: 'A1', seg: 0, meanings: [{ pos: 'adj.', meaning: '基础释义' }] },
        { word: 'advanced', level: 'C1', seg: 0, meanings: [{ pos: 'adj.', meaning: '高级释义' }] },
      ],
      phrases: [], grammar: [], text: [],
    },
    setupContext(context) {
      context.document.createElement = (tag) => tag === 'canvas' ? makeCanvas() : createElement(tag);
    },
  });
  await new Promise(setImmediate);

  app.getElement('btn-pdf').onclick();
  app.getElement('pdf-opt-run').onclick();
  assert.ok(texts.some((t) => t.includes('基础释义')), 'default selection exports all levels');
  assert.ok(texts.some((t) => t.includes('高级释义')), 'default selection exports all levels');

  texts.length = 0;
  app.getElement('btn-pdf').onclick();
  app.getElement('pdf-level-C1').checked = false;
  app.getElement('pdf-opt-run').onclick();
  assert.ok(texts.some((t) => t.includes('基础释义')));
  assert.ok(!texts.some((t) => t.includes('高级释义')), 'unchecked level must be excluded from PDF');
});

test('sentence add control delegates to the lesson cache action', () => {
  const app = bootApp();
  let cacheCalls = 0;
  app.getElement('btn-download-unit').onclick = () => { cacheCalls++; };
  app.getElement('btn-add-seg').click();
  assert.equal(cacheCalls, 1);
});

test('words control opens the words drawer without starting playback', () => {
  const app = bootApp();
  const calls = [];
  app.context.LStudyUI = { drawer(name) { calls.push(name); } };
  app.getElement('btn-words').click();
  assert.deepEqual(calls, ['words']);
  assert.equal(app.player.toggles, 0);
});

test('practice tabs leave the word panel and shadow tab enables shadowing', () => {
  const dictation = createElement('tab-dictation');
  dictation.dataset.tab = 'dictation';
  const shadow = createElement('tab-shadow');
  shadow.dataset.tab = 'shadow';
  const selector = '#view-study .tabs .tab, #view-study [data-tab]';
  const app = bootApp({ subMode: 'both' }, { queryAll: { [selector]: [dictation, shadow] } });
  const events = [];
  app.context.LLearn = {
    leavePanel() { events.push('leave'); },
    renderPanel() { events.push('render:' + app.context.LApp.ctx().tab); },
  };
  dictation.click();
  assert.equal(app.context.LApp.ctx().tab, 'dictation');
  shadow.click();
  assert.equal(app.context.LApp.ctx().tab, 'shadow');
  assert.equal(app.state.settings.subMode, 'shadow');
  assert.deepEqual(events, ['leave', 'render:dictation', 'leave', 'render:shadow']);
  assert.equal(app.getElement('panel').classList.contains('show'), true);
});

test('main A-B button arms the A point without starting repeat', () => {
  const app = bootApp({ loop: 'off' });
  app.player.segments = [{ start: 0 }, { start: 10 }, { start: 20 }, { start: 30 }];
  app.player.h.onSegment(1, app.player.segments[1]);
  app.getElement('btn-ab').click();
  assert.equal(app.player.loop, 'off');
  assert.equal(app.state.settings.loop, 'off');
  assert.equal(app.getElement('btn-ab').classList.contains('pending'), true);
  assert.equal(app.getElement('btn-ab').classList.contains('on'), false);
  assert.equal(app.getElement('ab-label').textContent, '选 B');
  assert.match(app.getElement('toast').textContent, /A 点已设/);
  assert.match(app.getElement('toast').textContent, /再点 AB 设 B 点/);
  assert.equal(app.getElement('ab-marker-a').style.display, '');
  assert.equal(app.getElement('ab-marker-b').style.display, 'none');
  assert.equal(app.player.plays, 0);
});

test('second A-B press at the end sentence starts the selected range from A', () => {
  const app = bootApp({ loop: 'off' });
  app.player.segments = [{ start: 0 }, { start: 10 }, { start: 20 }, { start: 30 }];
  app.player.h.onSegment(1, app.player.segments[1]);
  const button = app.getElement('btn-ab');
  button.click();
  app.player.h.onSegment(3, app.player.segments[3]);
  app.player.currentTime = 34;
  button.click();
  assert.equal(app.player.loop, 'ab');
  assert.equal(app.player.loopA, 1);
  assert.equal(app.player.loopB, 3);
  assert.equal(app.state.settings.loop, 'ab');
  assert.equal(app.state.settings.abA, 1);
  assert.equal(app.state.settings.abB, 3);
  assert.equal(app.player.currentTime, 10);
  assert.equal(app.player.plays, 1);
  assert.equal(button.classList.contains('on'), true);
  assert.equal(button.classList.contains('pending'), false);
  assert.equal(app.getElement('ab-label').textContent, 'AB');
  assert.match(app.getElement('toast').textContent, /第 2 句到第 4 句/);
});

test('second A-B press normalizes the range when B is before A', () => {
  const app = bootApp({ loop: 'off' });
  app.player.segments = [{ start: 0 }, { start: 10 }, { start: 20 }, { start: 30 }];
  app.player.h.onSegment(3, app.player.segments[3]);
  const button = app.getElement('btn-ab');
  button.click();
  app.player.h.onSegment(1, app.player.segments[1]);
  button.click();
  assert.equal(app.player.loopA, 1);
  assert.equal(app.player.loopB, 3);
  assert.equal(app.player.currentTime, 10);
});

test('second A-B press on the same sentence cancels the A point', () => {
  const app = bootApp({ loop: 'off' });
  app.player.segments = [{ start: 0 }, { start: 10 }, { start: 20 }];
  app.player.h.onSegment(1, app.player.segments[1]);
  const button = app.getElement('btn-ab');
  button.click();
  button.click();
  assert.equal(app.player.loop, 'off');
  assert.equal(button.classList.contains('pending'), false);
  assert.equal(app.getElement('ab-label').textContent, 'AB');
  assert.equal(app.getElement('toast').textContent, '已取消 A 点选择');
});

test('main A-B button cancels repeat and clears its active state', () => {
  const app = bootApp({ loop: 'ab', abA: 1, abB: 2 });
  app.getElement('btn-ab').click();
  assert.equal(app.player.loop, 'off');
  assert.equal(app.state.settings.loop, 'off');
  assert.equal(app.getElement('btn-ab').classList.contains('on'), false);
});

test('main A-B button requires a lesson with subtitles', () => {
  const app = bootApp({ loop: 'off' });
  app.getElement('btn-ab').click();
  assert.equal(app.player.loop, 'off');
  assert.equal(app.getElement('toast').textContent, '请先打开有字幕的一课');
});

test('transport controls navigate and toggle playback', () => {
  const app = bootApp();
  app.getElement('btn-prev').click();
  app.getElement('btn-next').click();
  app.getElement('btn-play').click();
  app.getElement('btn-stage-big').click();
  assert.deepEqual(app.player.navigations, [-1, 1]);
  assert.equal(app.player.toggles, 2);
});

test('stage background toggles playback while interactive overlays do not', () => {
  const app = bootApp();
  const stage = app.getElement('stage');
  stage.dispatchEvent({ target: { closest() { return null; } }, type: 'click' });
  for (const selector of ['.stage-big', '.w', '.cue', '#vocab-rail']) {
    stage.dispatchEvent({ target: { closest(value) { return value === selector ? {} : null; } }, type: 'click' });
  }
  assert.equal(app.player.toggles, 1);
});

test('leaving the study view pauses playback', () => {
  const views = ['library', 'study', 'units'].map((id) => createElement('view-' + id));
  const app = bootApp({}, {
    elements: { 'view-library': views[0], 'view-study': views[1], 'view-units': views[2] },
    queryAll: { '.view': views, '.view.on': [views[1]] },
  });
  views[1].classList.add('on');
  app.context.LCollections.isQueueActive = () => false;
  app.context.LApp.showView('library');
  assert.equal(app.player.pauses, 1);
  assert.equal(views[0].classList.contains('on'), true);
});

test('leaving the study view stops an active playlist queue', () => {
  const views = ['library', 'study', 'units'].map((id) => createElement('view-' + id));
  const app = bootApp({}, {
    elements: { 'view-library': views[0], 'view-study': views[1], 'view-units': views[2] },
    queryAll: { '.view': views, '.view.on': [views[1]] },
  });
  views[1].classList.add('on');
  let stops = 0;
  app.context.LCollections.isQueueActive = () => true;
  app.context.LCollections.stopQueue = (silent) => { assert.equal(silent, true); stops++; };
  app.context.LApp.showView('library');
  assert.equal(stops, 1);
});

test('browser back to the library pauses study playback', () => {
  const views = ['library', 'study', 'units'].map((id) => createElement('view-' + id));
  const app = bootApp({}, {
    elements: { 'view-library': views[0], 'view-study': views[1], 'view-units': views[2] },
    queryAll: { '.view': views, '.view.on': [views[1]] },
  });
  views[1].classList.add('on');
  app.context.LCollections.isQueueActive = () => false;
  app.popstate({ view: 'library' });
  assert.equal(app.player.pauses, 1);
  assert.equal(views[0].classList.contains('on'), true);
});

test('clicking a transcript favorite targets that sentence without seeking or playing', () => {
  const app = bootApp();
  app.player.segments = [{ start: 0 }, { start: 10 }, { start: 20 }];
  app.player.currentTime = 5;
  app.context.LApp.active = { id: 'course-1' };
  app.context.LApp.unit = { id: 'unit-1', title: '第一课' };
  app.context.LApp.ctx = () => ({ course: app.context.LApp.active, unit: app.context.LApp.unit, player: app.player, curSeg: 0 });
  app.context.LCore.findFavorite = () => null;
  const calls = [];
  app.context.LCollections.toggleCurrent = (kind, index) => calls.push([kind, index]);
  const action = { dataset: { i: '2', segAct: 'fav' } };
  try {
    app.getElement('view-study').dispatchEvent({
      target: { closest(selector) { return selector === '[data-seg-act]' ? action : null; } },
      stopPropagation() {},
      type: 'click',
    });
  } catch (error) {
    assert.match(error.message, /null/);
  }
  assert.deepEqual(calls, [['seg', 2]]);
  assert.equal(app.player.currentTime, 5);
  assert.equal(app.player.toggles, 0);
});

test('sentence favorite can target a non-current sentence without changing playback position', () => {
  const app = bootApp();
  const calls = [];
  let favorite = false;
  app.player.segments = [{ en: 'First' }, { en: 'Second' }];
  app.context.LApp.ctx = () => ({
    course: { id: 'course-1' },
    unit: { id: 'unit-1', title: '第一课' },
    player: app.player,
    curSeg: 0,
  });
  app.context.LCore.toggleFavorite = (item) => { calls.push(item); favorite = !favorite; return favorite; };
  app.context.LCore.findFavorite = () => favorite ? { cid: 'course-1', uid: 'unit-1', seg: 1 } : null;
  app.context.LCollections.toggleCurrent('seg', 1);
  assert.equal(calls[0].seg, 1);
  assert.equal(calls[0].en, 'Second');
  assert.equal(app.player.currentTime, 0);
  assert.equal(app.player.toggles, 0);
});

test('clearing cached media uses complete storage cleanup and reloads', async () => {
  const app = bootApp();
  let clears = 0;
  app.context.LCore.clearMediaCache = () => { clears++; return Promise.resolve(); };
  app.getElement('btn-settings').click();
  app.getElement('set-clearcache').click();
  await new Promise(setImmediate);
  assert.equal(clears, 1);
  assert.equal(app.reloads, 1);
});

test('canceling cached media cleanup leaves storage untouched', () => {
  const app = bootApp();
  let clears = 0;
  app.context.LCore.clearMediaCache = () => { clears++; return Promise.resolve(); };
  app.setConfirmed(false);
  app.getElement('btn-settings').click();
  app.getElement('set-clearcache').click();
  assert.equal(clears, 0);
  assert.equal(app.reloads, 0);
});

test('clearing all data deletes the database before reloading', async () => {
  const app = bootApp();
  let deletes = 0;
  app.context.LCore.clearAllData = () => { deletes++; return Promise.resolve(); };
  app.getElement('btn-settings').click();
  app.getElement('set-clear').click();
  await new Promise(setImmediate);
  assert.equal(deletes, 1);
  assert.equal(app.reloads, 1);
});

test('word highlight setting persists and initializes from saved preferences', () => {
  const app = bootApp({ wordHighlight: true });
  app.getElement('btn-settings').click();
  const toggle = app.getElement('set-wordhighlight');
  assert.equal(toggle.checked, true);
  toggle.checked = false;
  toggle.dispatchEvent({ type: 'change', target: toggle });
  assert.equal(app.state.settings.wordHighlight, false);
});

test('applying a learning method persists its playback loop mode', () => {
  const app = bootApp({ loop: 'off' });
  app.context.LApp.ctx = () => ({ unit: { id: 'u1' }, player: app.player, curSeg: 0 });

  app.context.LMethods.apply('echo');

  assert.equal(app.state.settings.loop, 'sentence');
  assert.equal(app.player.loop, 'sentence');
  assert.equal(app.state.settings.pauseEach, true);
  assert.equal(app.state.settings.loopCount, 2);
  assert.equal(app.saved > 0, true);
});

test('applying an unknown learning method leaves playback settings unchanged', () => {
  const app = bootApp({ loop: 'ab', loopCount: 3 });
  app.context.LApp.ctx = () => ({ unit: { id: 'u1' }, player: app.player, curSeg: 0 });

  app.context.LMethods.apply('missing');

  assert.equal(app.state.settings.loop, 'ab');
  assert.equal(app.state.settings.loopCount, 3);
  assert.equal(app.player.loop, 'ab');
});

test('backend vocabulary opens details and saves its meaning to the vocabulary book', () => {
  const app = bootApp();
  const unit = { id: 'u1', vocabulary: [{ word: 'apple', meaning: '苹果', seg: 0 }], content: null };
  app.context.LApp.ctx = () => ({ course: { id: 'c1' }, unit, player: app.player, curSeg: 0 });

  app.context.LApp.openWord('apple', unit);
  assert.match(app.getElement('word-pop-body').innerHTML, /苹果/);
  app.getElement('word-pop-body').onclick({
    target: vocabActionTarget({ vocabAction: 'add', vocabTitle: 'apple' }, 'words'),
  });

  assert.equal(app.state.vocab.length, 1);
  assert.equal(app.state.vocab[0].word, 'apple');
  assert.equal(app.state.vocab[0].meaning, '苹果');
});

test('annotation lookup ignores inherited object keys and still resolves real same-named words', () => {
  const app = bootApp();
  for (const word of ['constructor', '__proto__', 'toString']) {
    for (const known of [false, true]) {
      const words = known ? [{ word, seg: 0, meaning: '真实词条' }] : [{ word: 'apple', seg: 0 }];
      const unit = { content: { words } };
      app.context.LModes.annotationIndex(unit, [{ en: word }]);

      let hits;
      assert.doesNotThrow(() => { hits = app.context.LModes.explainAt(0, 0, word); }, `${word}, known=${known}`);
      assert.equal(hits.length, known ? 1 : 0, `${word}, known=${known}`);
      if (known) assert.equal(hits[0].item, words[0]);
    }
  }
});

test('vocabulary annotation and decoration ignore inherited keys and still resolve real same-named words', () => {
  const app = bootApp();
  for (const method of ['annotate', 'decorate']) {
    for (const word of ['constructor', '__proto__', 'toString']) {
      for (const known of [false, true]) {
        const token = createElement('vocab-token');
        token.textContent = word;
        const unit = { vocabulary: known
          ? [{ word, seg: 0, meaning: '真实词条' }]
          : [{ word: 'apple', seg: 0 }] };

        if (method === 'annotate') {
          const root = createElement('annotation-root');
          root.querySelectorAll = (selector) => selector === '.w' ? [token] : [];
          app.context.LModes.annotate(root, 0, word, unit);
        } else {
          const segment = createElement('seg');
          segment.dataset.i = '0';
          segment.querySelectorAll = (selector) => selector === '.w' ? [token] : [];
          const list = createElement('seg-list');
          list.querySelectorAll = (selector) => selector === '.seg' ? [segment] : [];
          app.context.LModes.decorate(list, [{ en: word }], unit);
        }

        assert.equal(token.classList.contains('key'), known, `${method}: ${word}, known=${known}`);
      }
    }
  }
});

test('annotation lookup includes backend vocabulary without content words', () => {
  const app = bootApp();
  const unit = { id: 'u1', vocabulary: [{ word: 'apple', meaning: '苹果', seg: 0 }], content: null };
  const segments = [{ start: 0, end: 1, en: 'An apple' }];

  app.context.LModes.annotationIndex(unit, segments);
  const annotations = app.context.LModes.explainAt(0, 1, 'apple');

  assert.equal(annotations.length, 1);
  assert.equal(annotations[0].item.meaning, '苹果');
});

function bootVocabLedger(vocab) {
  const elements = new Map();
  const getElement = (selector) => {
    if (!elements.has(selector)) elements.set(selector, createElement(selector));
    return elements.get(selector);
  };
  const state = { settings: {}, units: {}, vocab, mistakes: [] };
  const toasts = [];
  const spoken = [];
  const copied = [];
  const context = {
    console, Promise,
    navigator: { clipboard: { writeText(value) { copied.push(value); return Promise.resolve(); } } },
    location: { href: 'http://localhost/' },
    addEventListener() {},
    SpeechSynthesisUtterance: function (text) { this.text = text; },
    speechSynthesis: { cancel() {}, speak(value) { spoken.push([value.text, value.lang]); } },
    document: {
      querySelector: getElement,
      activeElement: null,
      addEventListener(name, fn) {
        if (name === 'DOMContentLoaded') fn();
      },
    },
    LCore: {
      state() { return state; },
      save() {},
      listCourses() { return Promise.resolve([]); },
    },
    LApp: {
      esc(value) { return String(value == null ? '' : value).replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character])); },
      fmt: String,
      toast(message) { toasts.push(message); },
      showView() {},
      ctx() { return {}; },
      goTo() { return Promise.resolve(); },
    },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/vocab-ui.js'), 'utf8'), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/learn.js'), 'utf8'), context);
  return {
    learn: context.LLearn, context, state, toasts, spoken, copied,
    getElement(id) { return getElement(id[0] === '#' ? id : '#' + id); },
  };
}

test('saved vocabulary speech reports constructor, cancel and speak exceptions through a readable toast', () => {
  const failures = {
    constructor(app) {
      app.context.SpeechSynthesisUtterance = function () { throw new Error('constructor failed'); };
    },
    cancel(app) {
      app.context.speechSynthesis.cancel = function () { throw new Error('cancel failed'); };
    },
    speak(app) {
      app.context.speechSynthesis.speak = function () { throw new Error('speak failed'); };
    },
  };
  for (const [name, arrange] of Object.entries(failures)) {
    const app = bootVocabLedger([]);
    arrange(app);
    const list = app.getElement('vocab-modal-list');
    app.learn.bindVocabModal({
      querySelector(selector) {
        if (selector === '#vocab-modal-q') return { value: '' };
        if (selector === '#vocab-modal-only') return { checked: false };
        if (selector === '#vocab-modal-list') return list;
        return null;
      },
    });

    assert.doesNotThrow(() => list.onclick({
      target: vocabActionTarget({ speak: 'early' }, 'words'),
    }), name);
    assert.match(app.toasts.at(-1), /朗读失败/, name);
  }
});

test('saved vocabulary speech reports asynchronous utterance errors through a readable toast', () => {
  const app = bootVocabLedger([]);
  let utterance;
  app.context.speechSynthesis.speak = (value) => { utterance = value; };
  const list = app.getElement('vocab-modal-list');
  app.learn.bindVocabModal({
    querySelector(selector) {
      if (selector === '#vocab-modal-q') return { value: '' };
      if (selector === '#vocab-modal-only') return { checked: false };
      if (selector === '#vocab-modal-list') return list;
      return null;
    },
  });
  list.onclick({ target: vocabActionTarget({ speak: 'early' }, 'words') });
  assert.deepEqual(app.toasts, []);

  utterance.onerror({ error: 'synthesis-failed' });

  assert.match(app.toasts.at(-1), /朗读失败/);
});

test('vocabulary ledger and study modal render rich snapshots while retaining source and mastery actions', async () => {
  const rich = {
    word: 'early', kind: 'words', meaning: '提前', seg: 0, course: 'c1', unit: 'u1',
    pronunciations: [{ accent: 'us', ipa: '/ˈɜːli/' }, { accent: 'uk', ipa: '/ˈɜːli/' }],
    meanings: [{ pos: 'adv.', definition_en: 'before expected time', meaning: '提前' }],
    context: { en: 'We left early.', zh: '我们提前离开了。' },
  };
  const app = bootVocabLedger([rich, { word: 'legacy', meaning: '旧释义', context: 'Legacy context.' }]);
  const hubTabs = app.getElement('hub-tabs');
  hubTabs.querySelectorAll = () => [];
  app.getElement('hub-list');
  app.getElement('hub-tabs').dispatchEvent({
    type: 'click', target: { closest() { return { dataset: { hub: 'vocab' } }; } },
  });
  await Promise.resolve();

  assert.match(app.getElement('hub-panel').innerHTML, /id="vocab-q"/);
  const ledger = app.getElement('hub-list').innerHTML;
  assert.match(ledger, /^<div class="hub-list"><div class="vocab-card" data-vocab-kind="words" data-vocab-index="0">/);
  assert.match(ledger, /data-vocab-kind="words"/);
  assert.match(ledger, /data-accent="en-US"/);
  assert.match(ledger, /data-accent="en-GB"/);
  assert.match(ledger, /before expected time/);
  assert.match(ledger, /We left early\./);
  assert.match(ledger, /旧释义/);
  assert.match(ledger, /Legacy context\./);
  assert.match(ledger, /来源：/);
  assert.match(ledger, /data-act="jump"/);
  assert.match(ledger, /data-act="vmaster"/);
  assert.match(ledger, /data-act="vdel"/);
  assert.doesNotMatch(ledger, /class="hub-row/);

  const modal = {
    querySelector(selector) {
      if (selector === '#vocab-modal-q') return { value: '' };
      if (selector === '#vocab-modal-only') return { checked: false };
      if (selector === '#vocab-modal-list') return app.getElement('vocab-modal-list');
      return null;
    },
  };
  app.learn.bindVocabModal(modal);
  const modalHtml = app.getElement('vocab-modal-list').innerHTML;
  assert.match(modalHtml, /<article class="vocab-detail /);
  assert.match(modalHtml, /data-vocab-action="speak"/);
  assert.match(modalHtml, /data-vocab-action="copy"/);
  assert.match(modalHtml, /data-act="vmaster"/);

  app.getElement('vocab-modal-list').onclick({
    target: vocabActionTarget({ speak: 'early', accent: 'en-GB' }, 'words'),
  });
  assert.deepEqual(app.spoken, [['early', 'en-GB']]);
  app.getElement('vocab-modal-list').onclick({
    target: vocabActionTarget({ vocabAction: 'copy', vocabTitle: 'early' }, 'words'),
  });
  await Promise.resolve();
  assert.deepEqual(app.copied, ['early']);
  app.getElement('vocab-modal-list').onclick({
    target: vocabActionTarget({ vocabAction: 'add', vocabTitle: 'early' }, 'words'),
  });
  assert.match(app.toasts.at(-1), /已在生词本/);
});

test('startup redirects the removed studio route to the admin console', async () => {
  const app = bootApp({}, { locationHash: '#/studio/c1/u1' });
  await new Promise(setImmediate);

  assert.deepEqual(app.redirects, ['/admin/']);
});

test('hash navigation redirects the removed studio route to the admin console', async () => {
  const app = bootApp();
  app.context.location.hash = '#/studio';

  app.hashchange();
  await new Promise(setImmediate);

  assert.deepEqual(app.redirects, ['/admin/']);
});

test('help directs course import and creation to the admin console', () => {
  const app = bootApp();

  app.getElement('btn-help').click();

  const help = app.getElement('modal-body').innerHTML;
  assert.match(help, /管理台/);
  assert.doesNotMatch(help, /也可导入本地课程包/);
});

test('startup restores a methods hash without a course destination', async () => {
  const app = bootApp({}, { locationHash: '#/methods' });
  await new Promise(setImmediate);

  assert.equal(app.getElement('view-methods').classList.contains('on'), true);
});

test('browser back reactivates the hub renderer for auxiliary views', async () => {
  const app = bootApp();
  let hubOpens = 0;
  app.context.LLearn = { openHub() { hubOpens++; app.context.LApp.showView('hub'); } };

  app.popstate({ view: 'hub', cid: '', uid: '' });
  await new Promise(setImmediate);

  assert.equal(hubOpens, 1);
  assert.equal(app.getElement('view-hub').classList.contains('on'), true);
});

test('same-document hash navigation activates the requested auxiliary view', async () => {
  const app = bootApp();
  let hubOpens = 0;
  app.context.LLearn = { openHub() { hubOpens++; app.context.LApp.showView('hub'); } };
  app.context.location.hash = '#/hub';

  app.hashchange();
  await new Promise(setImmediate);

  assert.equal(hubOpens, 1);
  assert.equal(app.getElement('view-hub').classList.contains('on'), true);
});

test('brand returns to the library and replaces the deep-link history entry', () => {
  const app = bootApp();
  app.context.LApp.showView('units');
  assert.equal(app.getElement('view-units').classList.contains('on'), true);

  app.getElement('btn-brand').click();

  assert.equal(app.getElement('view-library').classList.contains('on'), true);
  const last = app.historyStates[app.historyStates.length - 1];
  assert.equal(last.state.view, 'library');
  assert.equal(last.state.cid, '');
  assert.equal(last.state.uid, '');
  assert.equal(last.url, '#/library');
});

test('study topbar brand returns to the library without pushing a history entry', () => {
  const app = bootApp();
  app.context.LApp.showView('study');
  assert.equal(app.getElement('view-study').classList.contains('on'), true);

  app.getElement('btn-brand-study').click();

  assert.equal(app.getElement('view-library').classList.contains('on'), true);
  const last = app.historyStates[app.historyStates.length - 1];
  assert.equal(last.state.view, 'library');
  assert.equal(last.url, '#/library');
});

test('redundant back and home buttons are gone; brand is the only home entry', () => {
  const html = fs.readFileSync(path.join(__dirname, '../index.html'), 'utf8');
  const header = html.slice(html.indexOf('<header class="topbar">'), html.indexOf('</header>'));
  const studyHeader = html.slice(html.indexOf('study-head study-topbar'),
    html.indexOf('study-body'));

  // 顶栏第一个可点元素就是品牌字标，且带可访问性标签
  assert.match(header, /id="btn-brand"[^>]*aria-label="EarLoop 影音精听，返回首页"/);
  assert.equal(header.includes('id="btn-home"'), false);
  assert.equal(header.includes('id="nav-back"'), false);

  // 学习页顶栏同样没有返回箭头与「首页」按钮，品牌字标承担回首页
  assert.match(studyHeader, /id="btn-brand-study"[^>]*aria-label="EarLoop 影音精听，返回首页"/);
  assert.equal(studyHeader.includes('id="btn-study-home"'), false);
  assert.equal(studyHeader.includes('id="btn-study-back"'), false);
});

test('secondary navigation keeps admin out of the primary top bar', () => {
  const html = fs.readFileSync(path.join(__dirname, '../index.html'), 'utf8');
  const header = html.slice(html.indexOf('<header class="topbar">'), html.indexOf('</header>'));

  assert.match(header, /id="btn-brand"/);
  assert.match(header, /id="btn-nav-more"/);
  assert.equal(header.includes('id="btn-admin"'), false);
  assert.match(html, /id="nav-more-panel"[\s\S]*?id="btn-admin"/);
  assert.match(html, /id="btn-sync-materials"/);
  assert.match(html, /id="btn-sync-series"/);
});

test('material sync applies only local updates, clears their cache and commits revision', async () => {
  const app = bootApp();
  app.state.sync.base = 'http://langsync.local:31366';
  app.state.sync.revision = 'r0';
  const imported = [];
  const deleted = [];
  app.context.LSync = {
    base() { return app.state.sync.base; },
    checkUpdates() { return Promise.resolve({ revision: 'r1', changed: ['s1', 'remote-only'], full: false }); },
    importSeries(id) { imported.push(id); return Promise.resolve({ id, title: 'Course ' + id }); },
  };
  app.context.LCore.listCourses = () => Promise.resolve(['s1']);
  app.context.LCore.getCourse = () => Promise.resolve({ origin: 'sync' });
  app.context.LCore.listEpisodeKeys = () => Promise.resolve(['s1::u1', 'other::u1']);
  app.context.LCore.deleteEpisode = (sid, uid) => {
    deleted.push(sid + '::' + uid);
    return Promise.resolve();
  };

  app.getElement('btn-sync-materials').click();
  await new Promise(setImmediate);
  await new Promise(setImmediate);

  assert.deepEqual(imported, ['s1']);
  assert.deepEqual(deleted, ['s1::u1']);
  assert.equal(app.state.sync.revision, 'r1');
});

test('automatic material updates can be disabled in settings', () => {
  const app = bootApp();
  app.state.sync.base = 'http://langsync.local:31366';
  app.getElement('btn-settings').click();
  const toggle = app.getElement('set-auto-sync');
  assert.equal(toggle.checked, true);

  toggle.checked = false;
  toggle.dispatchEvent({ type: 'change', target: toggle });

  assert.equal(app.state.sync.autoUpdate, false);
  assert.match(app.getElement('sync-strip').innerHTML, /自动检查：关/);
});

test('failed material sync reports a failed badge instead of a green connection', async () => {
  const app = bootApp();
  app.state.sync.base = 'http://langsync.local:31366';
  app.state.sync.revision = 'r0';
  app.state.sync.lastSync = 0;
  app.context.LSync = {
    base() { return app.state.sync.base; },
    checkUpdates() { return Promise.reject(new Error('网络不可达')); },
    importSeries() { return Promise.resolve(); },
  };
  app.context.LCore.listCourses = () => Promise.resolve(['s1']);
  app.context.LCore.getCourse = () => Promise.resolve({ origin: 'sync' });

  app.getElement('btn-sync-materials').click();
  await new Promise(setImmediate);
  await new Promise(setImmediate);

  const html = app.getElement('sync-strip').innerHTML;
  assert.doesNotMatch(html, /dot ok/);
  assert.match(html, /连接失败/);
  assert.equal(app.state.sync.lastSync, 0);
  assert.equal(app.state.sync.revision, 'r0');
});

test('successful material check clears the failed badge and records the sync time', async () => {
  const app = bootApp();
  app.state.sync.base = 'http://langsync.local:31366';
  app.state.sync.lastSync = 0;
  app.state.sync.lastSyncError = '网络不可达';
  app.state.sync.lastSyncErrorAt = Date.now();
  app.context.LSync = {
    base() { return app.state.sync.base; },
    checkUpdates() { return Promise.resolve({ revision: 'r1', changed: [], full: false }); },
  };
  app.context.LCore.listCourses = () => Promise.resolve([]);

  app.getElement('btn-sync-materials').click();
  await new Promise(setImmediate);
  await new Promise(setImmediate);

  const html = app.getElement('sync-strip').innerHTML;
  assert.match(html, /dot ok/);
  assert.match(html, /已连接/);
  assert.doesNotMatch(html, /连接失败/);
  assert.ok(app.state.sync.lastSync > 0);
});

test('saving a resource address reports the real request result', async () => {
  const app = bootApp();
  let fail = false;
  app.context.LSync = {
    base() { return app.state.sync.base || ''; },
    setBase(url) { app.state.sync.base = url; return url; },
    listBackendCourses() {
      return fail ? Promise.reject(new Error('HTTP 502')) : Promise.resolve([]);
    },
  };

  app.getElement('btn-sync').click();
  app.getElement('sync-base').value = 'http://hub.local:31366';
  app.getElement('sync-save').click();
  await new Promise(setImmediate);
  await new Promise(setImmediate);
  assert.match(app.getElement('sync-status').innerHTML, /已连接/);

  fail = true;
  app.getElement('sync-base').value = 'http://hub.local:31366';
  app.getElement('sync-save').click();
  await new Promise(setImmediate);
  await new Promise(setImmediate);
  assert.match(app.getElement('sync-status').innerHTML, /读取失败/);
});





test('multi-word vocab entry opens its detail instead of reporting not collected', async () => {
  // 真实 wordForms 会去掉空格（clean up -> cleanup）；词卡标题含空格时必须仍可命中。
  const lesson = {
    content: { words: [
      { word: 'clean up', seg: 0, meanings: [{ meaning: '清理；收拾' }] },
    ], phrases: [], grammar: [] },
    segments: [
      { index: 0, start: 10, end: 11, en: 'I hate to leave you with the clean up.', zh: '收拾残局。' },
    ],
  };
  const app = await bootSegmentedStudy({}, null, {
    loadStudyUI: false, unitContent: lesson.content, segments: lesson.segments,
    setupContext(context) {
      context.LCore.wordForms = (word) => [String(word || '').toLowerCase().replace(/[^a-z'\-]/g, '')];
    },
  });
  await new Promise(setImmediate);
  const unit = app.context.LApp.ctx().unit;
  app.context.LApp.openWord('clean up', unit, 'words');
  const html = app.getElement('word-pop-body').innerHTML;
  assert.doesNotMatch(html, /本课生词表未收录/);
  assert.match(html, /清理；收拾/);
});

test('clicking a quoted example in the word popover jumps to and plays that segment', async () => {
  const lesson = {
    content: { words: [
      { word: 'clean up', seg: 0, meanings: [{ meaning: '收拾', examples: [
        { en: 'I hate to leave you with the clean up.', zh: '留给你收拾。' },
      ] }] },
    ], phrases: [], grammar: [] },
    segments: [
      { index: 0, start: 4, end: 5, en: 'I hate to leave you with the clean up.', zh: '留给你收拾。' },
      { index: 1, start: 5, end: 6, en: 'Another sentence.', zh: '另一句。' },
    ],
  };
  const app = await bootSegmentedStudy({}, null, {
    loadStudyUI: true, unitContent: lesson.content, segments: lesson.segments,
  });
  await new Promise(setImmediate);
  const unit = app.context.LApp.ctx().unit;
  app.context.LApp.openWord('clean up', unit, 'words');
  const html = app.getElement('word-pop-body').innerHTML;
  assert.match(html, /class="vw-example-en vw-example-play" data-play-seg="0"/);

  // 模拟点击例句按钮：word-pop 关闭并跳到该句。
  const target = {
    closest(selector) { return selector === '[data-play-seg]' ? { dataset: { playSeg: '0' } } : null; },
  };
  app.getElement('word-pop-body').onclick({ target });
  assert.equal(app.getElement('word-pop').classList.contains('show'), false);
  assert.equal(app.player.currentTime, 4);
  assert.ok(app.player.plays > 0);
});
