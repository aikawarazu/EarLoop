const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function fakeElement() {
  const classes = new Set();
  const listeners = new Map();
  return {
    _listeners: listeners,
    dataset: {}, hidden: false, innerHTML: '', textContent: '', value: '', style: {},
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
      for (const fn of listeners.get(event.type) || []) fn(event);
    },
    focus() { this.focused = true; },
    setAttribute(name, value) { this.dataset[name.replace(/^data-/, '').replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = value; },
    getAttribute(name) {
      const key = name.replace(/^data-/, '').replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
      return this.dataset[key] == null ? null : String(this.dataset[key]);
    },
    removeAttribute(name) { delete this.dataset[name.replace(/^data-/, '').replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())]; },
    contains(element) { return element === this.activeElement; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
  };
}

function bootStudyUI(options = {}) {
  const noteInput = { value: '' };
  const saveButton = {};
  const closeButton = {};
  const noteList = { innerHTML: '' };
  const cueBox = { innerHTML: '', querySelector() { return null; }, querySelectorAll() { return []; } };
  const box = Object.assign(fakeElement(), {
    hidden: true,
    tabs: [],
    cards: [],
    querySelector(selector) {
      if (selector === '#drawer-note') return noteInput;
      if (selector === '#drawer-note-save') return saveButton;
      if (selector === '#drawer-note-close') return closeButton;
      if (selector === '#drawer-close') return closeButton;
      if (selector === '#drawer-note-list') return noteList;
      return null;
    },
    querySelectorAll(selector) {
      if (selector === '[data-vocab-tab]') return box.tabs;
      if (selector === '.vocab-card') return box.cards;
      return [];
    },
  });
  const documentListeners = new Map();
  const windowListeners = new Map();
  const calls = { saved: [], toasts: [], opened: [], anchors: [], openFocus: [], added: [], addedAnchors: [], copied: [], spoken: [] };
  let listHtml = '<b>existing</b>';
  const unit = { id: 'u1', content: { words: [], phrases: [], grammar: [] } };
  const popup = fakeElement();
  const wordPop = fakeElement();
  const createdPopups = [];
  const body = fakeElement();
  body.appendChild = (element) => { element.parentNode = body; };
  body.removeChild = (element) => { element.parentNode = null; };
  const context = {
    console, Promise,
    setTimeout: options.setTimeout || function () { return 0; },
    clearTimeout: options.clearTimeout || function () {},
    requestAnimationFrame(fn) { fn(); },
    SpeechSynthesisUtterance: function (text) { this.text = text; },
    speechSynthesis: {
      cancel() { calls.spoken.push('cancel'); },
      speak(value) { calls.spoken.push([value.text, value.lang]); },
    },
    navigator: { clipboard: { writeText(value) { calls.copied.push(value); return Promise.resolve(); } } },
    document: {
      body,
      activeElement: null,
      createElement() {
        if (!options.uniquePopups) {
          popup._listeners.clear();
          return popup;
        }
        const element = fakeElement();
        createdPopups.push(element);
        return element;
      },
      querySelector(selector) {
        if (selector === '#study-drawer') return box;
        if (selector === '#word-pop') return wordPop;
        if (selector === '#cue-card') return cueBox;
        return null;
      },
      querySelectorAll() { return []; },
      addEventListener(name, fn) { documentListeners.set(name, fn); },
    },
    addEventListener(name, fn, capture) { windowListeners.set(name, { fn, capture }); },
  };
  context.window = context;
  context.LCore = { filterByLevel(items) { return items || []; } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/vocab-ui.js'), 'utf8'), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/study-ui.js'), 'utf8'), context);
  context.LStudyUI.init({
    unit() { return unit; },
    currentTime() { return '00:01'; },
    noteForCurrent() { return '<script>alert(1)</script>'; },
    noteListHtml() { return listHtml; },
    saveCurrentNote(value) { calls.saved.push(value); listHtml = '<b>updated</b>'; return true; },
    openWord(text, currentUnit, kind, anchor) {
      calls.openFocus.push(context.document.activeElement);
      calls.opened.push([text, currentUnit && currentUnit.id, kind]);
      calls.anchors.push(anchor);
    },
    addWord(text, kind, anchor) {
      calls.added.push([text, kind]);
      calls.addedAnchors.push(anchor);
    },
    toast(message) { calls.toasts.push(message); },
  });
  return { ui: context.LStudyUI, context, box, cueBox, noteInput, saveButton, noteList, calls, documentListeners, windowListeners, unit, popup, wordPop, body, createdPopups };
}

function bootModes() {
  const context = { console, document: fakeElement() };
  context.window = context;
  context.LCore = {
    state() { return { settings: {} }; },
    save() {},
    CEFR_LEVELS: ['A1', 'A2', 'B1', 'B2', 'C1', 'C2'],
    levelEnabled() { return true; },
    filterByLevel(items) { return items || []; },
    wordTokens(text) { return String(text || '').match(/[A-Za-z][A-Za-z'\-]*/g) || []; },
    wordForms(word) { return [String(word || '').toLowerCase()]; },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/vocab-ui.js'), 'utf8'), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/modes.js'), 'utf8'), context);
  return { context, modes: context.LModes };
}

function indexedPreviewTarget(detail, dataset = {}) {
  return {
    dataset,
    closest(selector) {
      if (selector === '[data-vocab-action]' && this.dataset.vocabAction) return this;
      if (selector === '[data-speak]' && this.dataset.speak) return this;
      if (selector === '.vocab-detail' || selector === '[data-vocab-kind]') return detail;
      return null;
    },
  };
}

test('screen vocabulary keeps the native row button and renders simple non-interactive content', () => {
  const { modes } = bootModes();
  const box = fakeElement();
  const unit = { content: { words: [{
    word: 'early', seg: 0, tokenStart: 2, phonetic: '/ˈɜːli/',
    meanings: [{ pos: 'adv.', meaning: '提前' }, { pos: 'adj.', meaning: '早的' }],
    note: 'A screen note.', examples: ['We arrived early.'],
  }] } };
  const selections = [];
  const row = { dataset: { w: 'early', kind: 'words', vocabIndex: '0' } };

  modes.renderVocab(box, unit, (title, kind, anchor) => selections.push([title, kind, anchor]), 0, 'We left early.');

  assert.match(box.innerHTML, /^<button type="button" class="vocab-row" data-w="early" data-kind="words" data-vocab-index="0"/);
  assert.match(box.innerHTML, /<span class="screen-vocab-row /);
  assert.match(box.innerHTML, /class="vw-title">early<\/b>/);
  assert.match(box.innerHTML, /class="vw-ph">\/ˈɜːli\/<\/span>/);
  assert.match(box.innerHTML, /class="vw-m"><i class="vw-pos">adv\.<\/i>提前<\/span>/);
  assert.doesNotMatch(box.innerHTML, /vocab-ui-row|vocab-detail|vw-category|A screen note|We arrived early|早的/);
  assert.equal((box.innerHTML.match(/<button\b/g) || []).length, 1);
  assert.equal(box.style.display, 'block');

  box.onclick({ target: { closest(selector) {
    return selector === '.vocab-row' ? row : null;
  } }, stopPropagation() {} });
  assert.deepEqual(selections, [['early', 'words', row]]);
});

test('hover annotations show the complete detail card by default', () => {
  const { modes } = bootModes();
  const unit = { vocabulary: [{
    word: 'early', seg: 0,
    pronunciations: [{ accent: 'us', ipa: '/ˈɜːli/' }, { accent: 'uk', ipa: '/ˈɜːliː/' }],
    meanings: [
      { pos: 'adv.', meaning: '提前', examples: [{ en: 'We arrived early.', zh: '我们提前到达。' }] },
      { pos: 'adj.', meaning: '早的' },
    ],
    note: 'A full-detail note.',
  }] };
  const segments = [{ en: 'We left early.', zh: '我们提前离开了。' }];
  modes.annotationIndex(unit, segments);

  const html = modes.annotationHtml(modes.explainAt(0, 2, 'early'), 'early');

  assert.match(html, /^<div class="hl-pop-full"><article class="vocab-detail /);
  assert.match(html, /class="vw-title">early<\/h2>/);
  assert.match(html, /class="vw-pos-list"/);
  assert.match(html, /class="vw-definition-zh">提前<\/div>/);
  assert.match(html, /class="vw-definition-zh">早的<\/div>/);
  assert.equal((html.match(/class="vw-pron"/g) || []).length, 2);
  assert.match(html, /class="vw-ipa">\/ˈɜːli\/<\/span>/);
  assert.match(html, /\/ˈɜːliː\//);
  assert.match(html, /A full-detail note/);
  assert.match(html, /class="vw-context-en">We left early\.<\/div>/);
  assert.match(html, /data-vocab-action="copy"/);
  assert.match(html, /data-vocab-action="speak"/);
  assert.match(html, /data-vocab-action="add"/);
  assert.match(modes.annotationHtml([], 'missing'), /本课未收录/);
});

test('current sentence card uses the chapter-aware subtitle renderer', () => {
  const app = bootStudyUI();
  app.context.LModes = {
    cueChapterHtml() { return '<span class="cue-chapter"><span class="cue-chapter-line current">One. Two.</span></span>'; },
  };

  app.ui.cueCard({ en: 'Two.' }, '00:01 - 00:02', 1);

  assert.match(app.cueBox.innerHTML, /class="cue-chapter"/);
  assert.match(app.cueBox.innerHTML, /One\. Two\./);
  assert.match(app.cueBox.innerHTML, /00:01 - 00:02/);
});

test('word drawer renders all rich categories with real counts and filters cards through accessible tabs', () => {
  const app = bootStudyUI();
  app.unit.content = {
    words: [{ word: 'early', meanings: [{ meaning: '提前' }] }],
    phrases: [{ phrase: 'take off', usage: '起飞' }],
    grammar: [{ title: 'used to', definition: '过去常常' }],
  };
  app.box.tabs = [
    Object.assign(fakeElement(), { dataset: { vocabTab: 'all' } }),
    Object.assign(fakeElement(), { dataset: { vocabTab: 'words' } }),
    Object.assign(fakeElement(), { dataset: { vocabTab: 'phrases' } }),
    Object.assign(fakeElement(), { dataset: { vocabTab: 'other' } }),
  ];
  app.box.cards = ['words', 'phrases', 'grammar'].map((kind) => ({
    dataset: { vocabKind: kind }, hidden: false,
  }));

  app.ui.drawer('words');

  assert.match(app.box.innerHTML, /<div class="drawer-head"><b>语言点<\/b>/);
  assert.match(app.box.innerHTML, /全部 <span>3<\/span>/);
  assert.match(app.box.innerHTML, /词汇 <span>1<\/span>/);
  assert.match(app.box.innerHTML, /表达 <span>1<\/span>/);
  assert.match(app.box.innerHTML, /其他 <span>1<\/span>/);
  assert.match(app.box.innerHTML, /data-vocab-tab="all"[^>]*aria-selected="true"/);
  assert.equal((app.box.innerHTML.match(/<div class="vocab-list-row /g) || []).length, 3);
  assert.doesNotMatch(app.box.innerHTML, /<article class="vocab-detail /);
  assert.doesNotMatch(app.box.innerHTML, /查看详情/);
  assert.match(app.box.innerHTML, /data-vocab-kind="phrases"/);
  assert.match(app.box.innerHTML, /data-vocab-kind="grammar"/);

  app.box.onclick({ target: { closest(selector) {
    return selector === '[data-vocab-tab]' ? app.box.tabs[1] : null;
  } } });
  assert.deepEqual(app.box.cards.map((card) => card.hidden), [false, true, true]);
  assert.equal(app.box.tabs[0].getAttribute('aria-selected'), 'false');
  assert.equal(app.box.tabs[1].getAttribute('aria-selected'), 'true');
  assert.equal(app.box.tabs[1].classList.contains('on'), true);
  assert.equal(app.box.tabs[0].classList.contains('on'), false);
});

test('drawer cards are plain containers with native openers and forward each card as the anchor', () => {
  const app = bootStudyUI();
  app.unit.content = {
    words: [{ word: 'early', meanings: [{ meaning: '提前' }] }],
    phrases: [{ phrase: 'take off', usage: '起飞' }],
    grammar: [{ title: 'used to', definition: '过去常常' }],
  };
  app.ui.drawer('words');

  assert.equal((app.box.innerHTML.match(/<div class="vocab-card"/g) || []).length, 3);
  const cardTags = app.box.innerHTML.match(/<div class="vocab-card"[^>]*>/g) || [];
  assert.match(cardTags[0], /^<div class="vocab-card" data-vocab-kind="words" data-vocab-index="0" data-vocab-title="early">$/);
  assert.match(cardTags[1], /data-vocab-kind="phrases" data-vocab-index="0" data-vocab-title="take off"/);
  assert.match(cardTags[2], /data-vocab-kind="grammar" data-vocab-index="0" data-vocab-title="used to"/);
  for (const tag of cardTags) assert.doesNotMatch(tag, /\srole=|\stabindex=/);
  assert.equal((app.box.innerHTML.match(/<div class="vocab-list-row /g) || []).length, 3);
  assert.equal((app.box.innerHTML.match(/<button type="button" class="vocab-row-open">/g) || []).length, 3);
  assert.equal((app.box.innerHTML.match(/<span class="vw-row-actions">/g) || []).length, 3);
  const opener = app.box.innerHTML.match(/<button type="button" class="vocab-row-open">[\s\S]*?<\/button>/)[0];
  const openerContent = opener.slice(opener.indexOf('>') + 1, opener.lastIndexOf('</button>'));
  assert.doesNotMatch(openerContent, /<button\b|<div\b|data-vocab-action/);
  assert.doesNotMatch(app.box.innerHTML, /<article class="vocab-detail |data-vocab-open|查看详情/);
  const entries = [
    ['words', 'early'], ['phrases', 'take off'], ['grammar', 'used to'],
  ];
  const cards = entries.map(([kind, title], index) => ({
    dataset: { vocabKind: kind, vocabTitle: title, vocabIndex: String(index) },
  }));
  cards.forEach((card) => {
    app.box.onclick({ target: { closest(selector) {
      return selector === '.vocab-card' ? card : null;
    } }, stopPropagation() {} });
  });

  assert.deepEqual(app.calls.opened, entries.map(([kind, title]) => [title, 'u1', kind]));
  assert.deepEqual(app.calls.anchors, cards, 'the exact clicked card is available for indexed lookup');
});

test('drawer relies on native opener keyboard behavior without a custom card keydown handler', () => {
  const app = bootStudyUI();
  app.unit.content = { words: [{ word: 'early', meanings: [{ meaning: '提前' }] }] };
  app.ui.drawer('words');

  assert.match(app.box.innerHTML, /<button type="button" class="vocab-row-open">/);
  assert.equal(typeof app.box.onclick, 'function');
  assert.equal(app.box.onkeydown, undefined);
  assert.doesNotMatch(app.box.innerHTML, /<div class="vocab-card"[^>]*\s(?:role|tabindex)=/);
});

test('drawer row speak/add actions keep working without opening the card', () => {
  const app = bootStudyUI();
  app.unit.content = { words: [{ word: 'early', meanings: [{ meaning: '提前' }] }] };
  app.ui.drawer('words');
  const card = {
    dataset: { vocabKind: 'phrases', vocabTitle: 'take off', vocabIndex: '0' },
  };
  const target = (dataset, kind = 'words') => ({
    dataset,
    closest(selector) {
      if (selector === '[data-vocab-action]' && this.dataset.vocabAction) return this;
      if (selector === '[data-speak]' && this.dataset.speak) return this;
      if (selector === '[data-vocab-kind]') return { dataset: { vocabKind: kind } };
      if (selector === '.vocab-card') return card;
      return null;
    },
  });

  app.box.onclick({ target: target({ speak: 'early', accent: 'en-GB' }), stopPropagation() {} });
  assert.deepEqual(app.calls.spoken, ['cancel', ['early', 'en-GB']]);
  app.box.onclick({ target: target({ vocabAction: 'add', vocabTitle: 'take off' }, 'phrases'), stopPropagation() {} });
  assert.deepEqual(app.calls.added, [['take off', 'phrases']]);
  assert.deepEqual(app.calls.opened, []);
  assert.deepEqual(app.calls.anchors, []);

  app.box.onclick({ target: { closest(selector) { return selector === '.vocab-card' ? card : null; } }, stopPropagation() {} });
  assert.deepEqual(app.calls.opened, [['take off', 'u1', 'phrases']]);
  assert.equal(app.calls.anchors[0], card);
});

test('drawer add forwards the indexed row for a second duplicate-title entry', () => {
  const app = bootStudyUI();
  app.unit.content.words = [
    { word: 'bank', meanings: [{ meaning: '河岸' }] },
    { word: 'bank', meanings: [{ meaning: '银行' }] },
  ];
  app.ui.drawer('words');
  const row = { dataset: { vocabKind: 'words', vocabIndex: '1' } };
  const target = indexedPreviewTarget(row, { vocabAction: 'add', vocabTitle: 'bank' });

  app.box.onclick({ target, stopPropagation() {} });

  assert.deepEqual(app.calls.added, [['bank', 'words']]);
  assert.deepEqual(app.calls.addedAnchors, [row]);
  assert.deepEqual(app.calls.opened, []);
});

test('rapid popover replacement removes the old layer after its own delay and keeps the new layer', () => {
  let now = 0;
  let nextId = 0;
  const timers = new Map();
  const schedule = (fn, delay = 0) => {
    const id = ++nextId;
    timers.set(id, { fn, due: now + delay });
    return id;
  };
  const clear = (id) => timers.delete(id);
  const advance = (milliseconds) => {
    const end = now + milliseconds;
    while (true) {
      const due = [...timers.entries()]
        .filter(([, timer]) => timer.due <= end)
        .sort((a, b) => a[1].due - b[1].due)[0];
      if (!due) break;
      const [id, timer] = due;
      now = timer.due;
      timers.delete(id);
      timer.fn();
    }
    now = end;
  };
  const app = bootStudyUI({ uniquePopups: true, setTimeout: schedule, clearTimeout: clear });
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };

  app.ui.popoverAt(anchor, '<article>first</article>');
  const first = app.createdPopups[0];
  app.ui.closePopover(0);
  advance(100);
  app.ui.popoverAt(anchor, '<article>second</article>');
  const second = app.createdPopups[1];

  advance(79);
  assert.equal(first.parentNode, app.body, 'old layer remains visible during its removal delay');
  assert.equal(second.parentNode, app.body);
  assert.equal(second.classList.contains('show'), true);
  advance(1);
  assert.equal(first.parentNode, null, 'old layer finishes its independent removal');
  assert.equal(second.parentNode, app.body, 'new layer is not removed with the old layer');
  assert.equal(second.classList.contains('show'), true);
});

test('expanded details reuse the preview layer and close without a redundant back button', () => {
  const app = bootStudyUI({ uniquePopups: true });
  const anchor = {
    dataset: { vocabKind: 'words', vocabIndex: '1' }, textContent: 'bank',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
    focus() { this.focused = true; },
  };
  const preview = '<article class="vocab-preview">preview</article>';
  const full = '<article class="vocab-detail">full details</article>';
  app.ui.popoverAt(anchor, preview);
  const popup = app.createdPopups[0];

  app.ui.popoverAt(anchor, full, { expanded: true, label: 'bank details' });

  assert.equal(app.createdPopups.length, 1);
  assert.equal(popup.dataset.expanded, 'true');
  assert.equal(popup.getAttribute('role'), 'dialog');
  assert.equal(popup.getAttribute('aria-modal'), 'false');
  assert.equal(popup.getAttribute('aria-label'), 'bank details');
  assert.match(popup.innerHTML, /full details/);
  assert.doesNotMatch(popup.innerHTML, />preview</);
  assert.match(popup.innerHTML, /class="hl-pop-close"/);
  assert.doesNotMatch(popup.innerHTML, /hl-pop-back/, 'back button just replayed the same preview and is removed');

  popup.dispatchEvent({
    type: 'click',
    target: { closest(selector) { return selector === '.hl-pop-close' ? this : null; } },
    preventDefault() {}, stopPropagation() {},
  });
  assert.equal(popup.classList.contains('show'), false);
});

test('expanded popovers stay pinned and ignore hover previews and leave events', () => {
  const app = bootStudyUI({ uniquePopups: true });
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  app.ui.popoverAt(anchor, '<article>preview</article>');
  app.ui.popoverAt(anchor, '<article>full details</article>', { expanded: true });
  const popup = app.createdPopups[0];

  popup.dispatchEvent({ type: 'mouseleave' });
  app.ui.closePopover(150);
  app.ui.popoverAt(anchor, '<article>replacement preview</article>');

  assert.equal(app.createdPopups.length, 1);
  assert.equal(popup.dataset.expanded, 'true');
  assert.match(popup.innerHTML, /full details/);
  assert.doesNotMatch(popup.innerHTML, /replacement preview/);
  assert.equal(popup.classList.contains('show'), true);
});

test('expanded popover focuses its close control and contains Tab and Shift+Tab', () => {
  const app = bootStudyUI({ uniquePopups: true });
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  app.ui.popoverAt(anchor, '<article>full details</article>', { expanded: true });
  const popup = app.createdPopups[0];
  const close = Object.assign(fakeElement(), { dataset: {}, closest(selector) { return selector === '.hl-pop-close' ? this : null; } });
  const action = fakeElement();
  popup.querySelector = (selector) => selector === '.hl-pop-close' ? close : null;
  popup.querySelectorAll = (selector) => selector.includes('button:not([disabled])') ? [close, action] : [];

  app.ui.popoverAt(anchor, '<article>full details</article>', { expanded: true });
  assert.equal(close.focused, true);
  const tab = (shiftKey, target) => {
    app.context.document.activeElement = target;
    popup.activeElement = target;
    let prevented = false;
    app.documentListeners.get('keydown')({
      key: 'Tab', shiftKey, target, preventDefault() { prevented = true; },
    });
    return prevented;
  };

  assert.equal(tab(false, action), true);
  assert.equal(close.focused, true);
  assert.equal(tab(true, close), true);
  assert.equal(action.focused, true);
  assert.equal(tab(false, close), false);
  assert.equal(tab(true, action), false);
});

test('expanded popover outside click, Escape, resize and external scroll restore focus and close', () => {
  const app = bootStudyUI({ uniquePopups: true });
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
    focus() { this.focused = true; },
  };
  const open = () => {
    app.ui.popoverAt(anchor, '<article>full details</article>', { expanded: true });
    const popup = app.createdPopups.at(-1);
    app.context.document.activeElement = popup;
    popup.activeElement = popup;
    return popup;
  };
  let popup = open();
  app.documentListeners.get('click')({ target: { closest() { return null; } } });
  assert.equal(popup.classList.contains('show'), false);
  assert.equal(anchor.focused, true);

  popup = open();
  app.documentListeners.get('keydown')({ key: 'Escape' });
  assert.equal(popup.classList.contains('show'), false);

  popup = open();
  app.windowListeners.get('resize').fn();
  assert.equal(popup.classList.contains('show'), false);

  popup = open();
  app.windowListeners.get('scroll').fn({ target: { closest() { return null; } } });
  assert.equal(popup.classList.contains('show'), false);
});

test('study speech reports constructor, cancel and speak exceptions through a readable toast', () => {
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
    const app = bootStudyUI();
    arrange(app);
    const anchor = {
      textContent: 'early',
      getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
    };
    app.ui.popoverAt(anchor, '<button data-speak="early">朗读</button>');
    const target = {
      dataset: { speak: 'early' },
      closest(selector) { return selector === '[data-speak]' ? this : null; },
    };

    assert.doesNotThrow(() => app.popup.dispatchEvent({
      type: 'click', target, preventDefault() {}, stopPropagation() {},
    }), name);
    assert.match(app.calls.toasts.at(-1), /朗读失败/, name);
  }
});

test('study speech reports asynchronous utterance errors through a readable toast', () => {
  const app = bootStudyUI();
  let utterance;
  app.context.speechSynthesis.speak = (value) => { utterance = value; };
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  app.ui.popoverAt(anchor, '<button data-speak="early">朗读</button>');
  const target = {
    dataset: { speak: 'early' },
    closest(selector) { return selector === '[data-speak]' ? this : null; },
  };
  app.popup.dispatchEvent({ type: 'click', target, preventDefault() {}, stopPropagation() {} });
  assert.deepEqual(app.calls.toasts, []);

  utterance.onerror({ error: 'synthesis-failed' });

  assert.match(app.calls.toasts.at(-1), /朗读失败/);
});

test('popover preview actions use accent-aware speech and kind-aware add without triggering word details', () => {
  const app = bootStudyUI();
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
    focus() { this.focused = true; },
  };
  const html = app.context.LVocabUI.renderPreview(app.context.LVocabUI.normalizeEntry({
    kind: 'words', item: { word: 'early' },
  }));
  assert.doesNotMatch(html, /data-vocab-action="copy"/);
  app.ui.popoverAt(anchor, html);
  const target = (dataset) => ({
    dataset,
    closest(selector) {
      if (selector === '[data-vocab-action]' && this.dataset.vocabAction) return this;
      if (selector === '[data-speak]' && this.dataset.speak) return this;
      if (selector === '[data-vocab-kind]') return { dataset: { vocabKind: 'words' } };
      return null;
    },
  });
  const click = (dataset) => app.popup.dispatchEvent({
    type: 'click', target: target(dataset), preventDefault() {}, stopPropagation() {},
  });

  click({ speak: 'early' });
  click({ speak: 'early', accent: 'en-GB' });
  assert.deepEqual(app.calls.spoken, ['cancel', ['early', 'en-US'], 'cancel', ['early', 'en-GB']]);
  app.popup.activeElement = app.popup;
  app.context.document.activeElement = app.popup;
  click({ vocabAction: 'add', vocabTitle: 'early' });
  assert.deepEqual(app.calls.added, [['early', 'words']]);
  assert.equal(app.popup.classList.contains('show'), false);
  assert.equal(anchor.focused, true);
  assert.deepEqual(app.calls.opened, []);
});

test('popover preview click forwards the indexed second duplicate-title detail', () => {
  const app = bootStudyUI();
  app.unit.content.words = [
    { word: 'bank', meanings: [{ meaning: '河岸' }] },
    { word: 'bank', meanings: [{ meaning: '银行' }] },
  ];
  const anchor = {
    textContent: 'bank',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  const html = app.context.LVocabUI.renderPreview(app.context.LVocabUI.normalizeEntry({
    kind: 'words', index: 1, item: app.unit.content.words[1],
  }));
  const detail = {
    dataset: { vocabKind: 'words', vocabIndex: '1' },
    querySelector(selector) { return selector === '.vw-title' ? { textContent: 'bank' } : null; },
  };
  app.ui.popoverAt(anchor, html);

  app.popup.dispatchEvent({
    type: 'click', target: indexedPreviewTarget(detail), preventDefault() {}, stopPropagation() {},
  });

  assert.deepEqual(app.calls.opened, [['bank', 'u1', 'words']]);
  assert.deepEqual(app.calls.anchors, [anchor], 'the positioned anchor is retained for same-layer expansion');
  assert.equal(app.popup.classList.contains('show'), true);
});

test('popover preview add forwards the indexed second duplicate-title detail', () => {
  const app = bootStudyUI();
  app.unit.content.words = [
    { word: 'bank', meanings: [{ meaning: '河岸' }] },
    { word: 'bank', meanings: [{ meaning: '银行' }] },
  ];
  const anchor = {
    textContent: 'bank',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  const html = app.context.LVocabUI.renderPreview(app.context.LVocabUI.normalizeEntry({
    kind: 'words', index: 1, item: app.unit.content.words[1],
  }));
  const detail = { dataset: { vocabKind: 'words', vocabIndex: '1' } };
  app.ui.popoverAt(anchor, html);

  app.popup.dispatchEvent({
    type: 'click',
    target: indexedPreviewTarget(detail, { vocabAction: 'add', vocabTitle: 'bank' }),
    preventDefault() {}, stopPropagation() {},
  });

  assert.deepEqual(app.calls.added, [['bank', 'words']]);
  assert.deepEqual(app.calls.addedAnchors, [detail]);
  assert.deepEqual(app.calls.opened, []);
  assert.equal(app.popup.classList.contains('show'), false);
});

test('popover legacy copy controls still report clipboard failures and unavailable support', async () => {
  const app = bootStudyUI();
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  const html = '<button type="button" data-vocab-action="copy" data-vocab-title="early">复制</button>';
  const target = {
    dataset: { vocabAction: 'copy', vocabTitle: 'early' },
    closest(selector) { return selector === '[data-vocab-action]' ? this : null; },
  };
  const click = () => app.popup.dispatchEvent({
    type: 'click', target, preventDefault() {}, stopPropagation() {},
  });

  app.ui.popoverAt(anchor, html);
  click();
  await new Promise(setImmediate);
  assert.deepEqual(app.calls.copied, ['early']);
  assert.deepEqual(app.calls.opened, []);
  app.ui.closePopover(0);

  app.context.navigator.clipboard.writeText = () => Promise.reject(new Error('denied'));
  app.ui.popoverAt(anchor, html);
  click();
  await new Promise(setImmediate);
  assert.match(app.calls.toasts.at(-1), /复制失败/);
  app.ui.closePopover(0);

  delete app.context.navigator.clipboard;
  app.ui.popoverAt(anchor, html);
  click();
  assert.match(app.calls.toasts.at(-1), /手动复制/);
  app.ui.closePopover(0);
});

test('popover ignores internal scrolls but closes on page and document scrolls', () => {
  const app = bootStudyUI();
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  const listener = app.windowListeners.get('scroll');
  assert.ok(listener);
  assert.equal(listener.capture, true);
  const scroll = (target) => listener.fn({ target });
  const scrollTarget = (selector) => ({
    closest(query) { return query === selector ? this : null; },
  });

  for (const selector of ['.hl-pop', '#word-pop-body']) {
    app.ui.popoverAt(anchor, '<article class="vocab-detail">early</article>');
    scroll(scrollTarget(selector));
    assert.equal(app.popup.classList.contains('show'), true, `${selector} scroll should keep the popover open`);
  }

  for (const target of [app.body, app.context.document]) {
    app.ui.popoverAt(anchor, '<article class="vocab-detail">early</article>');
    scroll(target);
    assert.equal(app.popup.classList.contains('show'), false, 'page and document scrolls should close the popover');
  }
});

test('popover non-action clicks request details without closing and Escape or outside clicks restore anchor focus', () => {
  const app = bootStudyUI();
  const anchor = {
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
    focus() { this.focused = true; },
  };
  app.ui.popoverAt(anchor, '<article class="vocab-detail" data-vocab-kind="words">early</article>');
  app.popup.dispatchEvent({
    type: 'click',
    target: { closest() { return null; } },
    preventDefault() {}, stopPropagation() {},
  });
  assert.deepEqual(app.calls.opened, [['early', 'u1', 'words']]);
  assert.equal(app.popup.classList.contains('show'), true);

  app.ui.popoverAt(anchor, '<article class="vocab-detail">early</article>');
  app.popup.activeElement = app.popup;
  app.context.document.activeElement = app.popup;
  app.documentListeners.get('keydown')({ key: 'Escape' });
  assert.equal(app.popup.classList.contains('show'), false);
  assert.equal(anchor.focused, true);

  app.ui.popoverAt(anchor, '<article class="vocab-detail">early</article>');
  app.popup.activeElement = app.popup;
  app.context.document.activeElement = app.popup;
  app.documentListeners.get('click')({ target: { closest() { return null; } } });
  assert.equal(app.popup.classList.contains('show'), false);
  assert.equal(anchor.focused, true);
});

test('popover click focuses the anchor before opening details and Escape returns to it', () => {
  const app = bootStudyUI();
  const anchor = {
    dataset: { w: 'early' },
    textContent: 'early',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
    focus() { this.focused = true; app.context.document.activeElement = this; },
  };
  // A real mouse click on a non-focusable card body blurs the previously focused word.
  app.context.document.activeElement = app.body;
  app.ui.popoverAt(anchor, '<article class="vocab-detail" data-vocab-kind="words">early</article>');
  app.popup.dispatchEvent({
    type: 'click',
    target: { closest() { return null; } },
    preventDefault() {}, stopPropagation() {},
  });

  assert.deepEqual(app.calls.openFocus, [anchor]);
  assert.equal(anchor.focused, true);
  assert.equal(app.popup.classList.contains('show'), true);

  app.ui.popoverAt(anchor, '<article class="vocab-detail">early</article>');
  app.popup.activeElement = app.popup;
  app.context.document.activeElement = app.popup;
  app.documentListeners.get('keydown')({ key: 'Escape' });
  assert.equal(app.popup.classList.contains('show'), false);
  assert.equal(app.context.document.activeElement, anchor);
});

test('Escape preserves the drawer while a word popup is shown and closes it after the popup closes', () => {
  const app = bootStudyUI();
  const escape = () => app.documentListeners.get('keydown')({ key: 'Escape' });
  app.ui.drawer('words');
  const drawerHtml = app.box.innerHTML;
  app.wordPop.classList.add('show');

  escape();

  assert.equal(app.wordPop.classList.contains('show'), true, 'the later app listener owns closing the word popup');
  assert.equal(app.box.hidden, false, 'the drawer keeps the word popup return-focus anchor mounted');
  assert.equal(app.box.dataset.kind, 'words');
  assert.equal(app.box.innerHTML, drawerHtml);

  app.wordPop.classList.remove('show');
  escape();

  assert.equal(app.box.hidden, true, 'Escape still closes the drawer when no word popup is shown');
  assert.equal(app.box.innerHTML, '');
});

test('popover card clicks open the selected rich title and category', () => {
  const app = bootStudyUI();
  const anchor = {
    textContent: 'used',
    getBoundingClientRect() { return { left: 20, right: 60, top: 20, bottom: 40 }; },
  };
  app.ui.popoverAt(anchor, '<article class="vocab-detail">used to</article>');
  const detail = {
    dataset: { vocabKind: 'grammar' },
    querySelector(selector) { return selector === '.vw-title' ? { textContent: 'used to' } : null; },
  };
  app.popup.dispatchEvent({
    type: 'click',
    target: { closest(selector) { return selector === '.vocab-detail' ? detail : null; } },
    preventDefault() {}, stopPropagation() {},
  });

  assert.deepEqual(app.calls.opened, [['used to', 'u1', 'grammar']]);
});

test('notes drawer opens through delegated controls and toggles closed', () => {
  const app = bootStudyUI();
  const target = {
    closest(selector) {
      return selector === '[data-drawer]' ? { dataset: { drawer: 'notes' } } : null;
    },
  };

  app.documentListeners.get('click')({ target });

  assert.equal(app.box.hidden, false);
  assert.equal(app.box.dataset.kind, 'notes');
  assert.match(app.box.innerHTML, /本课笔记/);
  assert.match(app.box.innerHTML, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.doesNotMatch(app.box.innerHTML, /<script>/);

  app.ui.drawer('notes');
  assert.equal(app.box.hidden, true);
  assert.equal(app.box.innerHTML, '');
  assert.equal(app.box.dataset.kind, undefined, 'closing clears the kind so CSS cannot keep the drawer visible');
});

test('notes drawer saves the current sentence and refreshes its list', () => {
  const app = bootStudyUI();
  app.ui.drawer('notes');
  app.noteInput.value = 'New note';
  app.noteList.innerHTML = '<b>existing</b>';

  app.saveButton.onclick();

  assert.deepEqual(app.calls.saved, ['New note']);
  assert.equal(app.noteList.innerHTML, '<b>updated</b>');
  assert.deepEqual(app.calls.toasts, ['笔记已保存']);
});
