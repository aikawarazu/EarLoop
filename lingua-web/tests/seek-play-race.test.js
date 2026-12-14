const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class FakeMedia {
  constructor({ duration = 100, paused = false, currentTime = 0 } = {}) {
    this.duration = duration;
    this.paused = paused;
    this.currentTime = currentTime;
    this.playbackRate = 1;
    this.tagName = 'AUDIO';
    this.listeners = new Map();
    this.playCalls = 0;
  }
  addEventListener(name, fn) {
    if (!this.listeners.has(name)) this.listeners.set(name, new Set());
    this.listeners.get(name).add(fn);
  }
  removeEventListener(name, fn) { this.listeners.get(name)?.delete(fn); }
  emit(name) { for (const fn of [...(this.listeners.get(name) || [])]) fn(); }
  listenerCount(name) { return this.listeners.get(name)?.size || 0; }
  getAttribute() { return null; }
  setAttribute() {}
  play() { this.playCalls++; this.paused = false; this.emit('play'); return Promise.resolve(); }
  pause() { this.paused = true; this.emit('pause'); }
}

function fakeTimers() {
  const pending = new Map();
  let nextId = 0;
  return {
    set(fn, ms) { const id = ++nextId; pending.set(id, { fn, ms }); return id; },
    clear(id) { pending.delete(id); },
    count() { return pending.size; },
    fireAll() {
      const callbacks = [...pending.values()];
      pending.clear();
      callbacks.forEach((entry) => entry.fn());
    },
  };
}

function createPlayer(media, hooks = {}, timers = null) {
  const context = {
    console,
    navigator: {},
    setTimeout: timers ? timers.set : setTimeout,
    clearTimeout: timers ? timers.clear : clearTimeout,
    LCore: { state() { return { settings: {} }; }, attachWordTiming() {} },
  };
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/player.js'), 'utf8'), context);
  return new context.LPlayer({ audio: media }, hooks);
}

test('seekTo resolves on seeked and freezes tick until the new position lands', async () => {
  const media = new FakeMedia({ currentTime: 5 });
  const segments = [{ start: 0, end: 10, en: 'Old', words: [] }, { start: 20, end: 30, en: 'New', words: [] }];
  const sawSegments = [];
  const pauses = [];
  const player = createPlayer(media, {
    onSegment: (i) => sawSegments.push(i),
    onPauseEach: (i, next) => pauses.push([i, next]),
  }, fakeTimers());
  player.segments = segments;
  player.cur = 1; // 界面已先切到目标句
  player.setPauseEach(true);

  const seeks = player.seekTo(20);
  assert.equal(player._seeking, true);

  // 落位前的 timeupdate 仍带旧时间：不能回算 cur、不能触发句停
  media.currentTime = 9.99;
  player.tick();
  assert.equal(player.cur, 1);
  assert.deepEqual(pauses, []);
  assert.deepEqual(sawSegments, []);

  media.currentTime = 20;
  media.emit('seeked');
  assert.equal(await seeks, true);
  assert.equal(player._seeking, false);

  player.tick();
  assert.equal(player.cur, 1);
  assert.deepEqual(pauses, []);
});

test('seekTo resolves immediately when already within ten milliseconds of the target', async () => {
  const media = new FakeMedia({ currentTime: 20.005 });
  const player = createPlayer(media);

  const seeks = player.seekTo(20);
  assert.equal(await seeks, true);
  assert.equal(player._seeking, false);
  assert.equal(media.listenerCount('seeked'), 0);
});

test('seekTo also resolves and unfreezes on timeout when seeked never arrives', async () => {
  const timers = fakeTimers();
  const media = new FakeMedia({ currentTime: 5 });
  const player = createPlayer(media, {}, timers);

  let settled = false;
  const seeks = player.seekTo(30).then((value) => { settled = value; });
  assert.equal(player._seeking, true);
  assert.equal(timers.count(), 1);

  timers.fireAll();
  await seeks;
  assert.equal(settled, false);
  assert.equal(player._seeking, false);
});

test('playRange registers onTick and plays only after the seek lands', async () => {
  const media = new FakeMedia({ currentTime: 0 });
  let ended = 0;
  const player = createPlayer(media, {}, fakeTimers());
  player.setLoop('sentence');
  const baseTicks = media.listenerCount('timeupdate'); // 播放器自身绑定的 timeupdate

  const seeking = player.playRange(20, 25, null, () => { ended++; });
  assert.equal(media.listenerCount('timeupdate'), baseTicks);
  assert.equal(media.playCalls, 0);
  assert.equal(player.loop, 'off');

  media.currentTime = 20;
  media.emit('seeked');
  assert.equal(await seeking, true);
  assert.equal(media.listenerCount('timeupdate'), baseTicks + 1);
  assert.equal(media.playCalls, 1);

  media.currentTime = 25;
  media.emit('timeupdate');
  assert.equal(ended, 1);
  assert.equal(media.listenerCount('timeupdate'), baseTicks);
  assert.equal(player.loop, 'sentence');
});

test('cancelling playRange during a pending seek prevents a later play', async () => {
  const media = new FakeMedia({ currentTime: 0 });
  const player = createPlayer(media, {}, fakeTimers());
  player.setLoop('ab', 0, 1);
  const baseTicks = media.listenerCount('timeupdate');

  const seeking = player.playRange(20, 25);
  player._rangeCancel();
  media.currentTime = 20;
  media.emit('seeked');
  await seeking;

  assert.equal(media.playCalls, 0);
  assert.equal(media.listenerCount('timeupdate'), baseTicks);
  assert.equal(player.loop, 'ab');
});

test('whole-course loop waits for the rewind to land before playing again', async () => {
  const media = new FakeMedia({ currentTime: 100 });
  const player = createPlayer(media, {}, fakeTimers());
  player.setLoop('all');

  media.emit('ended');
  assert.equal(media.playCalls, 0);
  media.emit('seeked');
  await new Promise(setImmediate);
  assert.equal(media.playCalls, 1);
});

test('clicking a segment stops at that sentence end without changing pauseEach', async () => {
  const media = new FakeMedia({ currentTime: 0, paused: true });
  const player = createPlayer(media);
  player.segments = [
    { start: 10, end: 19, en: 'First', words: [] },
    { start: 20, end: 30, en: 'Second', words: [] },
  ];
  player.oneShotEnd = player.segEnd(0);
  player.cur = 0;
  player._seekGuard = 0;
  player.play();

  media.currentTime = 15;
  media.emit('timeupdate');
  assert.equal(media.paused, false, 'still playing inside the sentence');

  media.currentTime = 19.98; // next start 20 - 0.02
  media.emit('timeupdate');
  assert.equal(media.paused, true, 'stops at the clicked sentence end');
  assert.equal(player.oneShotEnd, -1, 'one-shot mark cleared');
  assert.equal(player.pauseEach, false, 'global pauseEach setting untouched');
});

test('main play button clears a pending one-shot stop', () => {
  const media = new FakeMedia({ currentTime: 0, paused: true });
  const player = createPlayer(media);
  player.oneShotEnd = 19.98;
  player.toggle();
  assert.equal(player.oneShotEnd, -1);
  assert.equal(media.paused, false);
});
