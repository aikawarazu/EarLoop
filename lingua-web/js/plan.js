/* plan.js — 艾宾浩斯式「每日计划」排程，移植自 Android 端
   lingua-android/app/src/main/java/com/lingua/app/data/plan/PlanEngine.kt
   （Plan / Skipped 见 data/store/Store.kt）。

   纯函数、无构建依赖：日程完全由 plan 参数推算，不落库，
   因此改参数只会影响「还没发生的安排」，不会破坏已记录的完成状态。
   两端用同一份夹具对齐：lingua-android/app/src/test/resources/plan-fixtures.json

   Web 端的 plan 是纯 JSON（没有类），所以 Plan 的辅助方法统一挂在 LPlan 上，
   以 plan 作为第一个参数：LPlan.isDone(plan, cid, uid, stage)。 */
(function (global) {
  'use strict';

  var DEFAULT_INTERVALS = [1, 2, 4, 7, 15];
  var MS_PER_DAY = 86400000;

  /* ---------- 日期：内部用「纪元日序号」做算术，语义等同 LocalDate，不受夏令时影响 ---------- */

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function dayNumOf(y, m, d) {
    var dt = new Date(0);
    dt.setUTCFullYear(y, m - 1, d);
    dt.setUTCHours(0, 0, 0, 0);
    return Math.round(dt.getTime() / MS_PER_DAY);
  }

  function partsOfDayNum(n) {
    var dt = new Date(n * MS_PER_DAY);
    return { y: dt.getUTCFullYear(), m: dt.getUTCMonth() + 1, d: dt.getUTCDate() };
  }

  function fmtDay(n) {
    var p = partsOfDayNum(n);
    return p.y + '-' + pad2(p.m) + '-' + pad2(p.d);
  }

  /* 严格按 ISO yyyy-MM-dd 解析；非法值（格式不对、2026-02-30）返回 null，由调用方回落到今天。 */
  function strictDayNum(text) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(text == null ? '' : text));
    if (!m) return null;
    var y = +m[1], mo = +m[2], d = +m[3];
    if (mo < 1 || mo > 12 || d < 1 || d > 31) return null;
    var n = dayNumOf(y, mo, d);
    var p = partsOfDayNum(n);
    return (p.y === y && p.m === mo && p.d === d) ? n : null;
  }

  function todayNum() {
    var d = new Date();
    return dayNumOf(d.getFullYear(), d.getMonth() + 1, d.getDate());
  }

  /* 毫秒时间戳落在「本机时区的哪一天」。 */
  function localDayNum(ms) {
    var d = new Date(ms);
    return dayNumOf(d.getFullYear(), d.getMonth() + 1, d.getDate());
  }

  /* 入参可以是 'yyyy-MM-dd' / Date / 内部日序号；解析失败按 Kotlin 的 runCatching 回落今天。 */
  function dayNum(value) {
    if (typeof value === 'number' && isFinite(value)) return Math.round(value);
    if (value instanceof Date) return dayNumOf(value.getFullYear(), value.getMonth() + 1, value.getDate());
    var n = strictDayNum(value);
    return n === null ? todayNum() : n;
  }

  /** 对应 PlanEngine.parseDate：解析失败回落到今天，返回 'yyyy-MM-dd'。 */
  function parseDate(text) { return fmtDay(dayNum(text)); }

  /* ---------- 小工具 ---------- */

  function intOr(v, dflt) {
    if (v === null || v === undefined || v === '') return dflt;
    var n = Number(v);
    return isFinite(n) ? Math.trunc(n) : dflt;
  }

  function keysOf(obj) {
    if (!obj) return [];
    if (typeof obj.keys === 'function' && !Array.isArray(obj)) return Array.from(obj.keys());
    return Object.keys(obj);
  }

  function entryOf(obj, key) {
    if (!obj) return undefined;
    if (typeof obj.get === 'function') return obj.get(key);
    return Object.prototype.hasOwnProperty.call(obj, key) ? obj[key] : undefined;
  }

  /* 稳定排序（Kotlin 的 sortedBy / sortedWith 都是稳定的，JS 的 sort 也稳定，这里再兜一层）。 */
  function stableSort(list, keyFns) {
    var decorated = [];
    for (var i = 0; i < list.length; i++) decorated.push({ item: list[i], i: i });
    decorated.sort(function (a, b) {
      for (var k = 0; k < keyFns.length; k++) {
        var d = keyFns[k](a.item) - keyFns[k](b.item);
        if (d) return d;
      }
      return a.i - b.i;
    });
    var out = [];
    for (var j = 0; j < decorated.length; j++) out.push(decorated[j].item);
    return out;
  }

  function appendAll(target, list) {
    if (!list) return;
    for (var i = 0; i < list.length; i++) target.push(list[i]);
  }

  /* ---------- Plan 的字段读取（容忍同步过来的旧 JSON 缺字段） ---------- */

  function rawUnits(plan) { return Array.isArray(plan && plan.units) ? plan.units : []; }

  /* 注意：显式的空数组就是「不安排复习」，不能回落默认值（对齐 Plan(intervals = emptyList())）。 */
  function rawIntervals(plan) {
    var iv = plan && plan.intervals;
    return Array.isArray(iv) ? iv : DEFAULT_INTERVALS;
  }

  function scheduleIntervals(plan) {
    var seen = Object.create(null), out = [];
    var raw = rawIntervals(plan);
    for (var i = 0; i < raw.length; i++) {
      var n = intOr(raw[i], 0);
      if (n > 0 && !seen[n]) { seen[n] = true; out.push(n); }
    }
    out.sort(function (a, b) { return a - b; });
    return out;
  }

  function removedLookup(plan) {
    var out = Object.create(null);
    var r = plan && plan.removed;
    if (!r) return out;
    var list = Array.isArray(r) ? r : keysOf(r);
    for (var i = 0; i < list.length; i++) if (list[i] != null) out[String(list[i])] = true;
    return out;
  }

  /* ---------- Plan 的辅助方法 ---------- */

  function unitKey(courseId, unitId) { return courseId + '|' + unitId; }

  function taskKey(courseId, unitId, stage) { return courseId + '|' + unitId + '|' + stage; }

  function isDone(plan, courseId, unitId, stage) {
    return entryOf(plan && plan.done, taskKey(courseId, unitId, stage)) !== undefined;
  }

  function isRemoved(plan, courseId, unitId) {
    return !!removedLookup(plan)[unitKey(courseId, unitId)];
  }

  /** 还在计划里的单元（移出的不参与统计，但仍在 units 里占位）。 */
  function activeUnits(plan) {
    var removed = removedLookup(plan);
    return rawUnits(plan).filter(function (k) { return !removed[String(k)]; });
  }

  /** 这一项在 date 当天是否被跳过（on=false 是撤销，不是删除）。 */
  function isSkippedOn(plan, courseId, unitId, stage, date) {
    var s = entryOf(plan && plan.skipped, taskKey(courseId, unitId, stage));
    if (!s) return false;
    if (s.on === false) return false;
    var at = Number(s.at);
    if (!isFinite(at)) return false;
    return localDayNum(at) === dayNum(date);
  }

  function toIntOrNull(text) {
    return /^[+-]?\d+$/.test(String(text)) ? parseInt(String(text), 10) : null;
  }

  /** 只数「当前计划里还在的任务」；课程被移出或轮次缩短后，历史记录仍留在 done，但不计入进度。 */
  function doneCount(plan) {
    var units = rawUnits(plan);
    var removed = removedLookup(plan);
    var maxStage = rawIntervals(plan).length;
    return keysOf(plan && plan.done).filter(function (key) {
      var k = String(key);
      var parts = k.split('|');
      if (parts.length < 3) return false;
      var stage = toIntOrNull(parts[parts.length - 1]);
      if (stage === null) return false;
      if (stage > maxStage) return false;
      for (var i = 0; i < units.length; i++) {
        var u = String(units[i]);
        if (k.indexOf(u + '|') === 0 && !removed[u]) return true;
      }
      return false;
    }).length;
  }

  function historyDoneCount(plan) {
    return Math.max(0, keysOf(plan && plan.done).length - doneCount(plan));
  }

  function totalTasks(plan) {
    return activeUnits(plan).length * (1 + rawIntervals(plan).length);
  }

  function copyPlan(plan) {
    var out = {};
    var src = plan || {};
    for (var k in src) if (Object.prototype.hasOwnProperty.call(src, k)) out[k] = src[k];
    return out;
  }

  /** 只改参数、不动进度：done 按「课程|单元|第几次」存，与日期无关，换节奏后依然有效。 */
  function withParams(plan, dailyNew, maxDaily, intervals) {
    var out = copyPlan(plan);
    var dn = Math.max(1, intOr(dailyNew, 1));
    out.dailyNew = dn;
    out.maxDaily = Math.max(intOr(maxDaily, 0), dn);
    out.intervals = Array.isArray(intervals) ? intervals.slice() : [];
    // 参数变了，旧快照失效，下一次进入当天重新生成。
    out.todayDate = '';
    out.todayTaskKeys = [];
    return out;
  }

  /* ---------- 引擎 ---------- */

  /** 提前学：日程整体前移一天，把「明天」的安排落到今天；done 与日期无关，不受影响。 */
  function rollToNextDay(plan) {
    var out = copyPlan(plan);
    out.startDate = fmtDay(dayNum(plan && plan.startDate) - 1);
    out.todayDate = '';
    out.todayTaskKeys = [];
    return out;
  }

  /** 多门课交错排：每天拿到的都是不同课程的内容，避免先啃完一门再换。 */
  function interleave(courses) {
    var list = (Array.isArray(courses) ? courses : []).map(function (c) {
      if (Array.isArray(c)) return { cid: String(c[0]), units: Array.isArray(c[1]) ? c[1] : [] };
      var cid = c && (c.cid != null ? c.cid : (c.courseId != null ? c.courseId : c.id));
      var units = c && (Array.isArray(c.units) ? c.units : (Array.isArray(c.unitIds) ? c.unitIds : []));
      return { cid: String(cid), units: units };
    });
    var max = 0;
    for (var i = 0; i < list.length; i++) if (list[i].units.length > max) max = list[i].units.length;
    var out = [];
    for (var k = 0; k < max; k++) {
      for (var j = 0; j < list.length; j++) {
        var u = list[j].units[k];
        if (u !== undefined && u !== null) out.push(list[j].cid + '|' + u);
      }
    }
    return out;
  }

  function splitKey(key) {
    var s = key == null ? '' : String(key);
    var i = s.indexOf('|');
    if (i <= 0 || i >= s.length - 1) return null;
    return { cid: s.slice(0, i), uid: s.slice(i + 1) };
  }

  function rawTask(n, cid, uid, stage) { return { n: n, cid: cid, uid: uid, stage: stage }; }

  function pubTask(t) { return { date: fmtDay(t.n), cid: t.cid, uid: t.uid, stage: t.stage }; }

  function pubDay(d) {
    var tasks = [];
    for (var i = 0; i < d.tasks.length; i++) tasks.push(pubTask(d.tasks[i]));
    return { date: fmtDay(d.n), tasks: tasks };
  }

  function pushTo(map, n, task) {
    var k = String(n);
    if (!map[k]) map[k] = [];
    map[k].push(task);
  }

  /* 内部版：日期是日序号，方便比较；对外统一转成 'yyyy-MM-dd'。 */
  function buildRaw(plan) {
    var p = plan || {};
    var units = rawUnits(p);
    if (!units.length) return [];
    var start = dayNum(p.startDate);
    var perDay = Math.max(1, intOr(p.dailyNew, 3));
    var maxDaily = Math.max(intOr(p.maxDaily, 12), perDay);
    var intervals = scheduleIntervals(p);
    var removed = removedLookup(p);

    var learn = Object.create(null), review = Object.create(null);
    var lastDate = start;

    for (var i = 0; i < units.length; i++) {
      var key = units[i] == null ? '' : String(units[i]);
      var sk = splitKey(key);
      if (!sk) continue;
      // 移出的单元仍占着位置：跳过它，后面的单元才不会整体前移。
      if (removed[key]) continue;
      var day = start + Math.floor(i / perDay);
      pushTo(learn, day, rawTask(day, sk.cid, sk.uid, 0));
      for (var k = 0; k < intervals.length; k++) {
        var due = day + intervals[k];
        if (due > lastDate) lastDate = due;
        pushTo(review, due, rawTask(due, sk.cid, sk.uid, k + 1));
      }
    }

    var result = [], pending = [];
    var cursor = start, guard = 0;
    while ((cursor <= lastDate || pending.length) && guard++ < 6000) {
      var tasks = [];
      appendAll(tasks, learn[String(cursor)]);
      appendAll(tasks, pending);
      pending = [];
      appendAll(tasks, review[String(cursor)]);
      var sorted = stableSort(tasks, [function (t) { return t.stage; }]);
      if (sorted.length > maxDaily) {
        // 首学永不推迟（保证 perDay 节奏），只把超出的复习顺延到次日
        result.push({ n: cursor, tasks: sorted.slice(0, maxDaily) });
        for (var j = maxDaily; j < sorted.length; j++) {
          var t = sorted[j];
          pending.push(rawTask(cursor + 1, t.cid, t.uid, t.stage));
        }
      } else {
        result.push({ n: cursor, tasks: sorted });
      }
      cursor += 1;
    }
    return result;
  }

  /** 展开整份日程：[{date, tasks:[{date,cid,uid,stage}]}]，stage 0 = 首学，1..n = 第 n 次复习。 */
  function build(plan) { return buildRaw(plan).map(pubDay); }

  function today(plan, todayDate) {
    var n = dayNum(todayDate);
    var all = buildRaw(plan);
    for (var i = 0; i < all.length; i++) {
      if (all[i].n === n) return all[i].tasks.map(pubTask);
    }
    return [];
  }

  function upcoming(plan, from, count) {
    var all = buildRaw(plan);
    var c = intOr(count, 0);
    if (c <= 0) return [];
    var byDate = Object.create(null);
    for (var i = 0; i < all.length; i++) byDate[String(all[i].n)] = all[i];
    var startN = dayNum(from);
    var out = [];
    for (var d = 0; d < c; d++) {
      var n = startN + d;
      var hit = byDate[String(n)];
      out.push(hit ? pubDay(hit) : { date: fmtDay(n), tasks: [] });
    }
    return out;
  }

  /** 从今天起把 count 天铺成一行，用于首页 / 计划页的横向日程。 */
  function calendar(plan, todayDate, count) {
    return upcoming(plan, todayDate, count == null ? 7 : count);
  }

  function stats(plan, todayDate) {
    var p = plan || {};
    var all = buildRaw(p);
    var units = rawUnits(p);
    var active = activeUnits(p).length;
    var totalTasks = active * (1 + rawIntervals(p).length);
    var todayN = dayNum(todayDate);
    var todayStr = fmtDay(todayN);

    // 今天被跳过的项：今天不播、不算完成，也不算逾期（明天才会作为「补」项回来）。
    function skippedToday(t) { return isSkippedOn(p, t.cid, t.uid, t.stage, todayN); }
    function doneTask(t) { return isDone(p, t.cid, t.uid, t.stage); }

    var dueToday = [];
    for (var i = 0; i < all.length; i++) {
      if (all[i].n === todayN) { dueToday = all[i].tasks; break; }
    }

    // overdue 保持原算法，兼容现有调用方（例如「积压 N 项」的统计）。
    var overdue = [];
    for (var d = 0; d < all.length; d++) {
      if (all[d].n >= todayN) continue;
      for (var j = 0; j < all[d].tasks.length; j++) {
        var t = all[d].tasks[j];
        if (!doneTask(t) && !skippedToday(t)) overdue.push(t);
      }
    }

    // 当天已固定清单时直接按快照返回，听完只改 done，不再重排 / 补位。
    var byKey = Object.create(null);
    for (var a = 0; a < all.length; a++) {
      for (var b = 0; b < all[a].tasks.length; b++) {
        var tk = all[a].tasks[b];
        byKey[taskKey(tk.cid, tk.uid, tk.stage)] = tk;
      }
    }
    var snapshotKeys = Array.isArray(p.todayTaskKeys) ? p.todayTaskKeys : [];
    var snapshot = null;
    if (p.todayDate === todayStr && snapshotKeys.length) {
      snapshot = [];
      for (var s = 0; s < snapshotKeys.length; s++) {
        var hit = byKey[String(snapshotKeys[s])];
        if (hit && !skippedToday(hit)) snapshot.push(hit);
      }
    }

    // 首次进入当天：逾期项并入今天，逾期最久的排最前；已完成的不再出现。
    var dynamic = overdue.slice();
    for (var k = 0; k < dueToday.length; k++) {
      if (!doneTask(dueToday[k]) && !skippedToday(dueToday[k])) dynamic.push(dueToday[k]);
    }
    dynamic = stableSort(dynamic, [
      function (x) { return x.n; },
      function (x) { return x.stage; }
    ]);

    var max = Math.max(1, intOr(p.maxDaily, 12));
    var todayTasks = snapshot || dynamic.slice(0, max);

    var endDate = null;
    for (var e = all.length - 1; e >= 0; e--) {
      if (all[e].tasks.length) { endDate = fmtDay(all[e].n); break; }
    }

    // 首学天数按占位数算：移出课程不会让后面的单元前移，计划跨度不变。
    var dailyNew = Math.max(1, intOr(p.dailyNew, 3));

    return {
      totalUnits: active,
      totalTasks: totalTasks,
      doneTasks: Math.min(doneCount(p), totalTasks),
      learnDays: units.length ? Math.floor((units.length + dailyNew - 1) / dailyNew) : 0,
      startDate: fmtDay(dayNum(p.startDate)),
      endDate: endDate,
      todayTasks: todayTasks.map(pubTask),
      overdue: overdue.map(pubTask),
      // 合并逾期后超过 maxDaily 的部分：只顺延展示，不改动 build() 的日程。
      deferred: dynamic.slice(max).map(pubTask)
    };
  }

  /** 复习强度预设：首次学完后第 N 天各复习一次。 */
  var PRESETS = [
    { name: '轻量', desc: '1 / 3 / 7 天', intervals: [1, 3, 7] },
    { name: '标准', desc: '1 / 2 / 4 / 7 / 15 天', intervals: [1, 2, 4, 7, 15] },
    { name: '强化', desc: '1 / 2 / 4 / 7 / 15 / 30 天', intervals: [1, 2, 4, 7, 15, 30] }
  ];

  global.LPlan = {
    PRESETS: PRESETS,
    parseDate: parseDate,
    rollToNextDay: rollToNextDay,
    interleave: interleave,
    splitKey: splitKey,
    build: build,
    today: today,
    upcoming: upcoming,
    calendar: calendar,
    stats: stats,
    /* Plan 的辅助方法（Web 端 plan 是纯 JSON，所以以 plan 为首参） */
    unitKey: unitKey,
    taskKey: taskKey,
    isDone: isDone,
    isRemoved: isRemoved,
    activeUnits: activeUnits,
    isSkippedOn: isSkippedOn,
    doneCount: doneCount,
    historyDoneCount: historyDoneCount,
    totalTasks: totalTasks,
    withParams: withParams
  };
})(typeof window !== 'undefined' ? window : globalThis);
