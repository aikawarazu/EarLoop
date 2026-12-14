/* 最小行为测试：lrc-studio 网页端试听句的 seek/play 竞态。无外部依赖，直接 node 运行。 */
'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const APP = path.join(__dirname, '..', 'web', 'app.js');

function makeElement() {
  return {
    addEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    classList: { add() {}, remove() {}, contains() { return false; } },
    style: {},
    dataset: {},
    textContent: '',
    innerHTML: '',
    hidden: false,
    value: '',
    offsetTop: 0,
    offsetHeight: 20,
    scrollTop: 0,
    clientHeight: 100,
    getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 100 }; },
    focus() {},
    select() {},
    setSelectionRange() {},
  };
}

function loadApp() {
  let source = fs.readFileSync(APP, 'utf8').replace(/\r\n/g, '\n');
  const syncMarker = '        syncCurRow();\n      }\n      scheduleDraw();';
  assert.ok(source.includes(syncMarker), 'timeupdate marker not found');
  source = source.replace(syncMarker, '        window.__test.syncCount++; syncCurRow();\n      }\n      scheduleDraw();');

  const bootMarker = "  document.addEventListener('DOMContentLoaded', boot);";
  assert.ok(source.includes(bootMarker), 'boot marker not found');
  source = source.replace(bootMarker, [
    '  window.__test = {',
    '    bind: bind,',
    '    setAudio: function (a) { audio = a; },',
    '    setUnit: function (u) { S.units = [u]; S.cur = 0; S.sel = -1; },',
    '    playRow: playRow,',
    '    getStopAt: function () { return stopAt; },',
    '    getPending: function () { return pendingRowSeek; },',
    '    getSel: function () { return S.sel; },',
    '    syncCount: 0',
    '  };',
  ].join('\n'));

  const timers = new Map();
  let timerId = 0;
  const sandbox = {
    console,
    URLSearchParams,
    Promise,
    location: { search: '' },
    setTimeout(fn, ms) { const id = ++timerId; timers.set(id, { fn, ms, cleared: false }); return id; },
    clearTimeout(id) { const rec = timers.get(id); if (rec) rec.cleared = true; },
    requestAnimationFrame() {},
    fetch() { throw new Error('no network in test'); },
    document: {
      addEventListener() {},
      querySelector() { return makeElement(); },
      querySelectorAll() { return []; },
    },
    window: { addEventListener() {} },
  };
  sandbox.window.window = sandbox.window;
  vm.runInNewContext(source, sandbox, { filename: APP });
  assert.ok(sandbox.window.__test, 'test hook not installed');
  return { t: sandbox.window.__test, timers };
}

function makeAudio(startTime, playImpl) {
  let current = startTime;
  const a = {
    paused: true,
    duration: 10,
    src: '',
    playbackRate: 1,
    listeners: {},
    log: [],
    playCount: 0,
    pauseCount: 0,
    addEventListener(type, fn) { (a.listeners[type] || (a.listeners[type] = [])).push(fn); },
    emit(type) { (a.listeners[type] || []).forEach(function (fn) { fn({ type }); }); },
    pause() { a.paused = true; a.pauseCount++; a.log.push('pause:' + current.toFixed(3)); },
    play() {
      a.paused = false; a.playCount++; a.log.push('play:' + current.toFixed(3));
      return playImpl ? playImpl(a) : Promise.resolve();
    },
  };
  Object.defineProperty(a, 'currentTime', {
    get() { return current; },
    set(v) { a.log.push('seek:' + Number(v).toFixed(3)); current = Number(v); },
  });
  return a;
}

const unit = {
  duration: 10,
  sentences: [
    { start: 0, end: 1.5, en: 'a', zh: '' },
    { start: 2, end: 4, en: 'b', zh: '' },
    { start: 5, end: 7, en: 'c', zh: '' },
  ],
};

function start(t, audio) {
  t.setAudio(audio);
  t.bind();
  t.setUnit(unit);
}

function testDelayedSeek() {
  const { t } = loadApp();
  const a = makeAudio(1.0);
  start(t, a);

  t.playRow(1);
  assert.strictEqual(t.getSel(), 1, 'selection updates immediately');
  assert.strictEqual(t.getStopAt(), -1, 'old stopAt cleared while seeking');
  assert.ok(t.getPending(), 'pending seek is marked');
  assert.strictEqual(a.playCount, 0, 'play waits for seeked');
  assert.deepStrictEqual(a.log.slice(0, 2), ['pause:1.000', 'seek:2.000']);

  a.currentTime = 1.2; // 旧位置触发的 seeked + timeupdate
  a.emit('seeked');
  assert.ok(t.getPending(), 'seeked at stale position ignored');
  assert.strictEqual(a.playCount, 0);

  a.emit('timeupdate');
  assert.strictEqual(t.syncCount, 0, 'syncCurRow skipped while pending');
  assert.strictEqual(a.pauseCount, 1, 'no stale stopAt pause while pending');
  assert.strictEqual(t.getStopAt(), -1);

  a.currentTime = 2;
  a.emit('seeked');
  assert.strictEqual(t.getPending(), null, 'pending cleared on seeked');
  assert.strictEqual(t.getStopAt(), 4, 'stopAt set only after seeked');
  assert.strictEqual(a.playCount, 1);
  assert.strictEqual(a.log[a.log.length - 1], 'play:2.000');

  a.currentTime = 3.9;
  a.emit('timeupdate');
  assert.strictEqual(t.syncCount, 1, 'syncCurRow resumes after landing');
  assert.strictEqual(a.pauseCount, 1, 'no early stop');

  a.currentTime = 4.01;
  a.emit('timeupdate');
  assert.strictEqual(a.pauseCount, 2, 'stops at sentence end');
  assert.strictEqual(t.getStopAt(), -1);
}

function testImmediatePlay() {
  const { t } = loadApp();
  const a = makeAudio(2.005);
  start(t, a);

  t.playRow(1);
  assert.strictEqual(t.getPending(), null, 'near target needs no seeked wait');
  assert.strictEqual(t.getStopAt(), 4);
  assert.strictEqual(a.playCount, 1);
  assert.deepStrictEqual(a.log.slice(0, 3), ['pause:2.005', 'seek:2.000', 'play:2.000']);

  a.emit('seeked');
  assert.strictEqual(a.playCount, 1, 'late seeked does not replay');
}

function testTimeoutFallback() {
  const { t, timers } = loadApp();
  const a = makeAudio(0);
  start(t, a);

  t.playRow(1);
  const pending = t.getPending();
  assert.ok(pending && pending.timer, 'timeout armed');
  assert.strictEqual(timers.get(pending.timer).ms, 2000);
  assert.strictEqual(a.playCount, 0);

  timers.get(pending.timer).fn();
  assert.strictEqual(t.getPending(), null);
  assert.strictEqual(t.getStopAt(), 4);
  assert.strictEqual(a.playCount, 1, 'timeout starts playback');
  assert.ok(timers.get(pending.timer).cleared, 'timeout cleared on completion');
}

async function testPlayRejection() {
  const { t } = loadApp();
  const a = makeAudio(2.005, function () { return Promise.reject(new Error('blocked')); });
  start(t, a);

  t.playRow(1);
  await new Promise(function (resolve) { setImmediate(resolve); });
  assert.strictEqual(t.getStopAt(), -1, 'failed play clears stopAt');
}

(async function main() {
  testDelayedSeek();
  testImmediatePlay();
  testTimeoutFallback();
  await testPlayRejection();
  console.log('row seek behavior: ok');
})().catch(function (e) {
  console.error(e);
  process.exitCode = 1;
});
