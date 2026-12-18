const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class FakeMedia {
  constructor({ duration = 100, paused = true } = {}) {
    this.duration = duration;
    this.paused = paused;
    this.currentTime = 0;
    this.playbackRate = 1;
    this.tagName = 'AUDIO';
    this.listeners = new Map();
    this.playCalls = 0;
    this.pauseCalls = 0;
  }
  addEventListener(name, fn) {
    if (!this.listeners.has(name)) this.listeners.set(name, new Set());
    this.listeners.get(name).add(fn);
  }
  removeEventListener(name, fn) { this.listeners.get(name)?.delete(fn); }
  emit(name) { for (const fn of this.listeners.get(name) || []) fn({ target: this }); }
  getAttribute() { return null; }
  setAttribute() {}
  play() { this.playCalls++; this.paused = false; this.emit('play'); return Promise.resolve(); }
  pause() { this.pauseCalls++; if (!this.paused) { this.paused = true; this.emit('pause'); } }
}

function createPlayer({ audio, video, hooks = {}, navigator = {}, settings = {}, core = {} } = {}) {
  const context = {
    console,
    setTimeout,
    clearTimeout,
    navigator,
    LCore: {
      state() { return { settings }; },
      attachWordTiming() {},
      ...core,
    },
  };
  context.global = context;
  context.window = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../js/player.js'), 'utf8'), context);
  return new context.LPlayer({ audio, video }, hooks);
}

function playbackSegments() {
  return [
    { start: 0, end: 1, en: 'One', words: [] },
    { start: 10, end: 11, en: 'Two', words: [] },
    { start: 20, end: 21, en: 'Three', words: [] },
  ];
}

test('play reports media rejection through the error hook without throwing', async () => {
  const errors = [];
  const media = new FakeMedia();
  media.play = () => Promise.reject(new Error('blocked'));
  const player = createPlayer({ audio: media, hooks: { onError: (message) => errors.push(message) } });

  await assert.doesNotReject(player.play());
  assert.deepEqual(errors, ['播放失败：blocked']);
});

test('play uses a readable fallback when rejection has no message', async () => {
  const errors = [];
  const media = new FakeMedia();
  media.play = () => Promise.reject({});
  const player = createPlayer({ audio: media, hooks: { onError: (message) => errors.push(message) } });

  await player.play();
  assert.deepEqual(errors, ['播放失败：浏览器拒绝了播放请求']);
});

test('play without media resolves and resets the sentence-pause guard', async () => {
  const empty = createPlayer();
  await assert.doesNotReject(empty.play());

  const media = new FakeMedia();
  const player = createPlayer({ audio: media });
  player.pauseEach = true;
  player._pausing = true;
  await player.play();
  assert.equal(media.playCalls, 1);
  assert.equal(player._pausing, false);
});

test('rate changes apply to both audio and video elements', () => {
  const audio = new FakeMedia();
  const video = new FakeMedia();
  video.tagName = 'VIDEO';
  const player = createPlayer({ audio, video });

  player.setRate(1.5);
  assert.equal(player.rate, 1.5);
  assert.equal(audio.playbackRate, 1.5);
  assert.equal(video.playbackRate, 1.5);
});

test('loop changes reset completed and exhausted counters', () => {
  const player = createPlayer({ audio: new FakeMedia() });
  player.loopDone = 3;
  player._loopExhausted = 2;

  player.setLoop('ab', 1, 2);
  assert.equal(player.loop, 'ab');
  assert.equal(player.loopA, 1);
  assert.equal(player.loopB, 2);
  assert.equal(player.loopDone, 0);
  assert.equal(player._loopExhausted, -1);
});

test('loop count accepts zero, rounds decimals, and clamps invalid values', () => {
  const player = createPlayer({ audio: new FakeMedia() });
  for (const [input, expected] of [[0, 0], [-4, 0], [2.6, 3], ['4', 4], ['bad', 0]]) {
    player.setLoopCount(input);
    assert.equal(player.loopCount, expected);
  }
});

test('sentence navigation clamps at both ends and resets loop progress', () => {
  const media = new FakeMedia();
  const visited = [];
  const player = createPlayer({ audio: media, hooks: { onNavigate: (index) => visited.push(index) } });
  player.segments = playbackSegments();
  player.cur = 1;
  player.loopDone = 2;

  player.goSentence(1);
  assert.equal(player.cur, 2);
  assert.equal(media.currentTime, 20);
  player.goSentence(1);
  assert.equal(player.cur, 2);
  player.goSentence(-9);
  assert.equal(player.cur, 0);
  assert.equal(media.currentTime, 0);
  assert.equal(player.loopDone, 0);
  assert.deepEqual(visited, [2, 2, 0]);
});

test('sentence navigation is a no-op without subtitles', () => {
  const media = new FakeMedia();
  const player = createPlayer({ audio: media });
  player.goSentence(1);
  assert.equal(media.currentTime, 0);
  assert.equal(player.cur, -1);
});

test('seek clamps to the media duration and accepts zero', () => {
  const media = new FakeMedia({ duration: 10 });
  const player = createPlayer({ audio: media });
  player.seekTo(20);
  assert.equal(media.currentTime, 9.75);
  player.seekTo(-5);
  assert.equal(media.currentTime, 0);
});

test('sentence loop restarts the current sentence and counts repetitions', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const ticks = [];
  const player = createPlayer({ audio: media, hooks: { onLoopTick: (...args) => ticks.push(args) } });
  player.segments = playbackSegments();
  player.setLoop('sentence');
  player.setLoopCount(3);
  media.currentTime = 9.99;

  player.tick();
  assert.equal(media.currentTime, 0);
  assert.equal(player.loopDone, 1);
  assert.deepEqual(ticks, [[0, 1, 3]]);
});

test('sentence loop advances after the configured repetition count', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const done = [];
  const player = createPlayer({ audio: media, hooks: { onLoopDone: (index) => done.push(index) } });
  player.segments = playbackSegments();
  player.setLoop('sentence');
  player.setLoopCount(1);
  media.currentTime = 9.99;

  player.tick();
  assert.equal(player._loopExhausted, 0);
  assert.equal(player.loopDone, 0);
  assert.deepEqual(done, [0]);
});

test('sentence pause moves to the next sentence and emits the pause event', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const pauses = [];
  const player = createPlayer({ audio: media, hooks: { onPauseEach: (...args) => pauses.push(args) } });
  player.segments = playbackSegments();
  player.setPauseEach(true);
  media.currentTime = 9.99;

  player.tick();
  assert.equal(media.paused, true);
  assert.equal(media.currentTime, 10);
  assert.equal(player.cur, -1);
  assert.deepEqual(pauses, [[0, 1]]);
});

test('A-B loop returns to the A sentence at the B boundary', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const player = createPlayer({ audio: media });
  player.segments = playbackSegments();
  player.setLoop('ab', 0, 1);
  media.currentTime = 19.99;

  player.tick();
  assert.equal(media.currentTime, 0);
});

test('A-B loop does not sentence-pause at the A boundary', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const player = createPlayer({ audio: media });
  player.segments = playbackSegments();
  player.setPauseEach(true);
  player.setLoop('ab', 0, 1);
  media.currentTime = 9.99;

  player.tick();

  assert.equal(media.paused, false);
  assert.equal(media.currentTime, 9.99);
});

test('A-B loop repeats at the B boundary even when sentence pause is enabled', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const player = createPlayer({ audio: media });
  player.segments = playbackSegments();
  player.setPauseEach(true);
  player.setLoop('ab', 0, 1);
  media.currentTime = 19.99;

  player.tick();

  assert.equal(media.paused, false);
  assert.equal(media.currentTime, 0);
});

test('manual next outside A-B ends the loop instead of snapping back', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const player = createPlayer({ audio: media });
  player.segments = playbackSegments();
  player.setLoop('ab', 1, 1);
  player.cur = 1;

  player.goSentence(1);
  player._seekGuard = 0;
  player.tick();

  assert.equal(player.loop, 'off');
  assert.equal(player.cur, 2);
  assert.equal(media.currentTime, 20);
});

test('manual previous outside A-B ends the loop instead of snapping back', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const player = createPlayer({ audio: media });
  player.segments = playbackSegments();
  player.setLoop('ab', 1, 2);
  player.cur = 1;

  player.goSentence(-1);
  player._seekGuard = 0;
  player.tick();

  assert.equal(player.loop, 'off');
  assert.equal(player.cur, 0);
  assert.equal(media.currentTime, 0);
});

test('manual navigation inside A-B keeps the selected loop range', () => {
  const player = createPlayer({ audio: new FakeMedia({ duration: 30 }) });
  player.segments = playbackSegments();
  player.setLoop('ab', 0, 2);
  player.cur = 0;

  player.goSentence(1);

  assert.equal(player.loop, 'ab');
  assert.equal(player.loopA, 0);
  assert.equal(player.loopB, 2);
  assert.equal(player.cur, 1);
});

test('manual seek outside A-B ends the loop', () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  const player = createPlayer({ audio: media });
  player.segments = playbackSegments();
  player.setLoop('ab', 0, 1);

  player.seekTo(20, true);
  player._seekGuard = 0;
  player.tick();

  assert.equal(player.loop, 'off');
  assert.equal(media.currentTime, 20);
});

test('whole-course loop restarts playback when media ends', () => {
  const media = new FakeMedia({ duration: 30 });
  const player = createPlayer({ audio: media });
  player.setLoop('all');

  media.emit('ended');
  assert.equal(media.currentTime, 0);
  assert.equal(media.paused, false);
});

test('ended hook can suppress whole-course looping for auto-next', () => {
  const media = new FakeMedia({ duration: 30 });
  const player = createPlayer({ audio: media, hooks: { onEnded: () => false } });
  player.setLoop('all');

  media.emit('ended');
  assert.equal(media.currentTime, 0);
  assert.equal(media.paused, true);
});

test('subtitle track hot-swap preserves media source, time, and play state', async () => {
  const media = new FakeMedia({ duration: 30, paused: false });
  media.currentTime = 15;
  media.src = 'lesson.mp4';
  const ready = [];
  const player = createPlayer({ audio: media, hooks: { onReady: (data) => ready.push(data) } });
  player.unit = { tracks: [{}], trackIndex: 0, resolvedContent: {} };
  const segmentation = { mode: 'explicit', paragraphs: [{ start: 0, end: 1 }] };
  player.subTracks = [
    { segments: [{ start: 0, end: 30, en: 'Old', words: [] }] },
    { segments: [{ start: 0, end: 30, en: 'New', words: [] }], segmentation },
  ];

  await player.setSubtitleTrack(1);
  assert.equal(player.subIndex, 1);
  assert.equal(player.segments[0].en, 'New');
  assert.equal(player.cur, 0);
  assert.equal(media.src, 'lesson.mp4');
  assert.equal(media.currentTime, 15);
  assert.equal(media.paused, false);
  assert.equal(ready.length, 1);
  assert.equal(ready[0].segmentation, segmentation);
});

test('loading another audio track resets the subtitle choice for that track', async () => {
  const media = new FakeMedia();
  const player = createPlayer({
    audio: media,
    core: {
      getSubTracks(unit) { return unit.tracks[unit.trackIndex].subs; },
      loadMediaUrl() { return Promise.resolve('lesson.mp3'); },
    },
  });
  player.subIndex = 1;
  const course = { base: 'http://localhost/' };
  const unit = { tracks: [{ subs: [{ lrc: 'a.lrc' }] }, { subs: [{ lrc: 'b.lrc' }, { lrc: 'b2.lrc' }] }], trackIndex: 0, resolvedContent: null };
  player.resolveContent = () => Promise.resolve(null);
  player.resolveSubtitle = () => Promise.resolve([]);
  player.cacheContent = () => {};

  await player.load(course, unit, 1);

  assert.equal(player.subIndex, 0);
  assert.equal(player.subTracks[0].lrc, 'b.lrc');
});

test('known media duration replaces the fallback last sentence end', async () => {
  const media = new FakeMedia({ duration: 30 });
  const ready = [];
  const player = createPlayer({ audio: media, hooks: { onReady: (data) => ready.push(data) } });
  player.unit = { tracks: [{}], trackIndex: 0, resolvedContent: null };
  player.subTracks = [{ segments: [{ start: 0, end: 1, en: 'One', words: [] }, { start: 1, end: 5, en: 'Two', words: [] }] }];
  player.segments = player.subTracks[0].segments;

  media.emit('loadedmetadata');

  assert.equal(player.segments[1].end, 30);
  assert.equal(ready.length, 1);
  assert.equal(ready[0].segments[1].end, 30);
});

test('a slower subtitle request cannot overwrite a newer selection', async () => {
  const player = createPlayer({ audio: new FakeMedia() });
  const pending = {};
  player.unit = { tracks: [{}], trackIndex: 0, resolvedContent: null };
  player.subTracks = [{ id: 'old', lrc: 'old.lrc' }, { id: 'new', lrc: 'new.lrc' }];
  player.resolveSubtitle = (index) => new Promise((resolve) => { pending[index] = resolve; });

  const oldRequest = player.setSubtitleTrack(0);
  const newRequest = player.setSubtitleTrack(1);
  pending[1]([{ start: 0, end: 1, en: 'New', words: [] }]);
  await newRequest;
  pending[0]([{ start: 0, end: 1, en: 'Old', words: [] }]);
  await oldRequest;

  assert.equal(player.subIndex, 1);
  assert.equal(player.segments[0].en, 'New');
});

test('word timing respects the configured highlight offset', () => {
  const media = new FakeMedia();
  media.currentTime = 2.5;
  const words = [];
  const settings = { wordHighlight: true, wordOffset: 0.75 };
  const player = createPlayer({ audio: media, settings, hooks: { onWord: (index) => words.push(index) } });
  player.segments = [{ start: 0, end: 3, en: 'One two three', words: [{ start: 0 }, { start: 1 }, { start: 2 }] }];
  player.cur = 0;

  player.tick();

  assert.equal(player.curWord, 1);
  assert.deepEqual(words, [1]);
});

test('disabled word highlighting emits no active word', () => {
  const media = new FakeMedia();
  media.currentTime = 1.5;
  const words = [];
  const settings = { wordHighlight: false, wordOffset: 0 };
  const player = createPlayer({ audio: media, settings, hooks: { onWord: (index) => words.push(index) } });
  player.segments = [{ start: 0, end: 3, en: 'One two three', words: [{ start: 0 }, { start: 1 }, { start: 2 }] }];
  player.cur = 0;

  player.tick();

  assert.equal(player.curWord, -1);
  assert.deepEqual(words, []);
});

test('media session previous and next track follow the navigation setting', () => {
  const actions = new Map();
  const navigator = {
    mediaSession: { setActionHandler(name, fn) { actions.set(name, fn); } },
  };
  const settings = { mediaKeyNav: true };
  const media = new FakeMedia();
  const player = createPlayer({ audio: media, navigator, settings });
  player.segments = playbackSegments();
  player.cur = 1;

  actions.get('previoustrack')();
  assert.equal(media.currentTime, 0);
  actions.get('nexttrack')();
  assert.equal(media.currentTime, 10);

  settings.mediaKeyNav = false;
  actions.get('nexttrack')();
  assert.equal(media.currentTime, 10);
});

test('chapter loop advances at the chapter boundary, not on every timeupdate', () => {
  const media = new FakeMedia({ paused: false });
  const navigated = [];
  const player = createPlayer({ audio: media, hooks: { onNavigate: (i) => navigated.push(i) } });
  player.segments = playbackSegments();
  player.setChapters([{ start: 0, end: 2, label: 'A' }, { start: 2, end: 3, label: 'B' }]);
  player.setLoop('chapter');
  player.setLoopCount(1);
  player.cur = 0;
  player._seekGuard = 0;

  media.currentTime = 5;
  player.tick();
  assert.deepEqual(navigated, [], 'mid-chapter playback must not trigger chapter completion');

  player.cur = 1;
  media.currentTime = 19.99;
  player.tick();
  assert.deepEqual(navigated, [2], 'chapter completion moves to the first sentence of the next chapter');
});
