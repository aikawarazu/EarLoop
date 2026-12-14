/* plan.js 的单测。与 Android 端 PlanEngineFixtureTest.kt 读同一份夹具：
   lingua-android/app/src/test/resources/plan-fixtures.json
   运行：node lingua-web/tests/plan.test.js */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const PLAN_PATH = path.join(__dirname, '../js/plan.js');
const FIXTURE_PATH = path.join(
  __dirname, '../../lingua-android/app/src/test/resources/plan-fixtures.json'
);

function loadPlan() {
  const context = {};
  context.window = context;
  context.global = context;
  vm.runInNewContext(fs.readFileSync(PLAN_PATH, 'utf8'), context, { filename: PLAN_PATH });
  return context.LPlan;
}

/* plan.js 跑在独立的 vm realm 里，跨 realm 的原型不同，deepStrictEqual 会误报，先过一遍 JSON。 */
function plain(value) { return JSON.parse(JSON.stringify(value)); }

/* 夹具里的 atDate → 该日本地正午的毫秒数，保证断言与机器时区无关。 */
function localNoonMillis(text) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(text));
  assert.ok(m, 'atDate 必须是 yyyy-MM-dd：' + text);
  return new Date(+m[1], +m[2] - 1, +m[3], 12, 0, 0, 0).getTime();
}

function planOf(spec) {
  const plan = {
    startDate: spec.startDate,
    dailyNew: spec.dailyNew,
    intervals: spec.intervals,
    maxDaily: spec.maxDaily,
    units: spec.units,
    done: spec.done || {},
    removed: spec.removed || [],
    skipped: {},
    todayDate: spec.todayDate || '',
    todayTaskKeys: spec.todayTaskKeys || [],
  };
  const skipped = spec.skipped || {};
  for (const key of Object.keys(skipped)) {
    const entry = skipped[key] || {};
    const at = entry.atDate ? localNoonMillis(entry.atDate) : Number(entry.at || 0);
    plan.skipped[key] = { at, on: entry.on !== false };
  }
  return plan;
}

const LPlan = loadPlan();
const fixture = JSON.parse(fs.readFileSync(FIXTURE_PATH, 'utf8'));

/* ---------- 与 Android 端共用的夹具 ---------- */

for (const item of fixture.cases) {
  test('fixture: ' + item.name, () => {
    const plan = planOf(item.plan);
    const expect = item.expect;

    assert.deepStrictEqual(plain(LPlan.build(plan)), expect.build);
    assert.deepStrictEqual(plain(LPlan.stats(plan, item.today)), expect.stats);

    if (expect.today) {
      assert.deepStrictEqual(plain(LPlan.today(plan, item.today)), expect.today);
    }
    if (expect.upcoming) {
      const days = plain(LPlan.upcoming(plan, expect.upcoming.from, expect.upcoming.count));
      assert.deepStrictEqual(days, expect.upcoming.days);
      assert.deepStrictEqual(
        plain(LPlan.calendar(plan, expect.upcoming.from, expect.upcoming.count)),
        expect.upcoming.days
      );
    }
  });
}

/* ---------- 夹具之外的纯函数行为 ---------- */

test('LPlan 暴露了完整的 API', () => {
  const names = [
    'build', 'today', 'upcoming', 'calendar', 'stats', 'interleave', 'splitKey',
    'rollToNextDay', 'parseDate', 'unitKey', 'taskKey', 'isDone', 'isRemoved',
    'activeUnits', 'isSkippedOn', 'doneCount', 'historyDoneCount', 'totalTasks', 'withParams',
  ];
  for (const name of names) assert.equal(typeof LPlan[name], 'function', '缺少 ' + name);
  assert.equal(Array.isArray(LPlan.PRESETS), true);
});

test('PRESETS 与 Kotlin 的三档一致', () => {
  assert.deepStrictEqual(plain(LPlan.PRESETS), [
    { name: '轻量', desc: '1 / 3 / 7 天', intervals: [1, 3, 7] },
    { name: '标准', desc: '1 / 2 / 4 / 7 / 15 天', intervals: [1, 2, 4, 7, 15] },
    { name: '强化', desc: '1 / 2 / 4 / 7 / 15 / 30 天', intervals: [1, 2, 4, 7, 15, 30] },
  ]);
});

test('interleave 多门课交错排', () => {
  assert.deepStrictEqual(
    plain(LPlan.interleave([['nce', ['u1', 'u2', 'u3']], ['cbe', ['u1']]])),
    ['nce|u1', 'cbe|u1', 'nce|u2', 'nce|u3']
  );
  assert.deepStrictEqual(plain(LPlan.interleave([{ cid: 'a', units: ['u1'] }])), ['a|u1']);
  assert.deepStrictEqual(plain(LPlan.interleave([])), []);
});

test('splitKey 只认第一个竖线，两端都不能为空', () => {
  assert.deepStrictEqual(plain(LPlan.splitKey('a|u1')), { cid: 'a', uid: 'u1' });
  assert.deepStrictEqual(plain(LPlan.splitKey('a|b|c')), { cid: 'a', uid: 'b|c' });
  assert.equal(LPlan.splitKey('|u1'), null);
  assert.equal(LPlan.splitKey('a|'), null);
  assert.equal(LPlan.splitKey('abc'), null);
  assert.equal(LPlan.splitKey(null), null);
});

test('parseDate 解析失败回落到今天', () => {
  assert.equal(LPlan.parseDate('2026-12-01'), '2026-12-01');
  const now = new Date();
  const pad = (n) => (n < 10 ? '0' : '') + n;
  const todayText = now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate());
  assert.equal(LPlan.parseDate('2026-02-30'), todayText);
  assert.equal(LPlan.parseDate('nope'), todayText);
  assert.equal(LPlan.parseDate(null), todayText);
});

test('rollToNextDay 整体前移一天并清空当天快照', () => {
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [1, 2], maxDaily: 12,
    units: ['a|u1'], done: { 'a|u1|0': 1 }, removed: [], skipped: {},
    todayDate: '2026-12-01', todayTaskKeys: ['a|u1|0'],
  });
  const rolled = LPlan.rollToNextDay(plan);
  assert.equal(rolled.startDate, '2026-11-30');
  assert.equal(rolled.todayDate, '');
  assert.deepStrictEqual(plain(rolled.todayTaskKeys), []);
  assert.equal(rolled.units.length, 1);
  assert.equal(rolled.done['a|u1|0'], 1);
  // 原对象不被改写
  assert.equal(plan.startDate, '2026-12-01');
  assert.equal(plan.todayDate, '2026-12-01');
});

test('plan 辅助方法与 Kotlin Plan 一致', () => {
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [1, 2], maxDaily: 12,
    units: ['a|u1', 'a|u2', 'b|u1'], done: { 'a|u1|0': 1, 'a|u2|1': 2, 'b|u1|9': 3 },
    removed: ['a|u2'], skipped: {},
  });
  assert.equal(LPlan.unitKey('a', 'u1'), 'a|u1');
  assert.equal(LPlan.taskKey('a', 'u1', 2), 'a|u1|2');
  assert.equal(LPlan.isDone(plan, 'a', 'u1', 0), true);
  assert.equal(LPlan.isDone(plan, 'a', 'u1', 1), false);
  assert.equal(LPlan.isRemoved(plan, 'a', 'u2'), true);
  assert.equal(LPlan.isRemoved(plan, 'a', 'u1'), false);
  assert.deepStrictEqual(plain(LPlan.activeUnits(plan)), ['a|u1', 'b|u1']);
  assert.equal(LPlan.totalTasks(plan), 2 * (1 + 2));
  // a|u2 已移出、b|u1|9 超出轮次，都不计入进度
  assert.equal(LPlan.doneCount(plan), 1);
  assert.equal(LPlan.historyDoneCount(plan), 2);
});

test('withParams 只改参数并作废当天快照', () => {
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [1], maxDaily: 12,
    units: ['a|u1'], done: { 'a|u1|0': 1 }, removed: [], skipped: {},
    todayDate: '2026-12-01', todayTaskKeys: ['a|u1|0'],
  });
  const next = LPlan.withParams(plan, 0, 0, [1, 3]);
  assert.equal(next.dailyNew, 1); // coerceAtLeast(1)
  assert.equal(next.maxDaily, 1); // coerceAtLeast(dailyNew)
  assert.deepStrictEqual(plain(next.intervals), [1, 3]);
  assert.equal(next.todayDate, '');
  assert.deepStrictEqual(plain(next.todayTaskKeys), []);
  assert.equal(next.done['a|u1|0'], 1);
  assert.equal(plan.dailyNew, 1);
});

test('intervals 去重、丢弃非正数并升序', () => {
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [2, 0, 1, 2, -3], maxDaily: 12,
    units: ['a|u1'], done: {}, removed: [], skipped: {},
  });
  assert.deepStrictEqual(plain(LPlan.build(plan)), [
    { date: '2026-12-01', tasks: [{ date: '2026-12-01', cid: 'a', uid: 'u1', stage: 0 }] },
    { date: '2026-12-02', tasks: [{ date: '2026-12-02', cid: 'a', uid: 'u1', stage: 1 }] },
    { date: '2026-12-03', tasks: [{ date: '2026-12-03', cid: 'a', uid: 'u1', stage: 2 }] },
  ]);
  // totalTasks 用的是原始 intervals 长度（Kotlin 的既有行为：1 个单元 × (1 + 5 档)）
  assert.equal(LPlan.totalTasks(plan), 6);
});

test('upcoming / calendar 的边界', () => {
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [1], maxDaily: 12,
    units: ['a|u1'], done: {}, removed: [], skipped: {},
  });
  assert.deepStrictEqual(plain(LPlan.upcoming(plan, '2026-12-01', 0)), []);
  assert.deepStrictEqual(plain(LPlan.upcoming(plan, '2026-12-01', -3)), []);
  assert.equal(plain(LPlan.calendar(plan, '2026-12-01')).length, 7);
  assert.deepStrictEqual(plain(LPlan.today(plan, '2026-12-09')), []);
});

test('全部单元都被移出时仍保留一天空日程（与 Kotlin 同构）', () => {
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [1], maxDaily: 12,
    units: ['a|u1'], done: {}, removed: ['a|u1'], skipped: {},
  });
  assert.deepStrictEqual(plain(LPlan.build(plan)), [{ date: '2026-12-01', tasks: [] }]);
  const stats = plain(LPlan.stats(plan, '2026-12-01'));
  assert.equal(stats.totalUnits, 0);
  assert.equal(stats.totalTasks, 0);
  assert.equal(stats.endDate, null);
});

test('跳过的判定按本机日期，撤销后 key 仍在', () => {
  const at = localNoonMillis('2026-12-02');
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [1], maxDaily: 12,
    units: ['a|u1'], done: {}, removed: [],
    skipped: { 'a|u1|1': { at, on: true } },
  });
  assert.equal(LPlan.isSkippedOn(plan, 'a', 'u1', 1, '2026-12-02'), true);
  assert.equal(LPlan.isSkippedOn(plan, 'a', 'u1', 1, '2026-12-03'), false);
  assert.equal(LPlan.isSkippedOn(plan, 'a', 'u1', 0, '2026-12-02'), false);
  plan.skipped['a|u1|1'].on = false;
  assert.equal(LPlan.isSkippedOn(plan, 'a', 'u1', 1, '2026-12-02'), false);
  assert.equal(plan.skipped['a|u1|1'].at, at);
});

test('快照清单里今天被跳过的项也会被过滤', () => {
  const plan = planOf({
    startDate: '2026-12-01', dailyNew: 1, intervals: [1], maxDaily: 12,
    units: ['a|u1', 'a|u2'], done: {}, removed: [],
    skipped: { 'a|u1|1': { at: 0, on: true, atDate: '2026-12-02' } },
    todayDate: '2026-12-02', todayTaskKeys: ['a|u1|0', 'a|u2|0', 'a|u1|1'],
  });
  assert.deepStrictEqual(plain(LPlan.stats(plan, '2026-12-02').todayTasks), [
    { date: '2026-12-01', cid: 'a', uid: 'u1', stage: 0 },
    { date: '2026-12-02', cid: 'a', uid: 'u2', stage: 0 },
  ]);
});
