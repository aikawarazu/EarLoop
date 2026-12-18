/* plan-ui.js — 台账「计划」页 + 学习记录格子。
   排程算法在 plan.js（LPlan，与 Android 端共用一份夹具）；
   数据在 core.js 的 state().plan，跨端同步走 sync.js 的 progress 文档。 */
(function () {
  'use strict';
  var C = window.LCore, P = window.LPlan;
  function $(s) { return document.querySelector(s); }
  function A() { return window.LApp; }
  function esc(s) { return A().esc(s); }
  function toast(m, ms) { A().toast(m, ms); }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function dayKey(d) { return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
  function todayText() { return dayKey(new Date()); }
  function parseDay(text) { var p = String(text).split('-'); return new Date(+p[0], +p[1] - 1, +p[2]); }
  function mdOf(text) { var d = parseDay(text); return (d.getMonth() + 1) + '月' + d.getDate() + '日'; }

  var courseCache = {};
  var selDay = null, selCell = null, pushTimer = null;

  /* ---------- 课程缓存 ---------- */
  function ensureCourses() {
    return C.listCourses().then(function (ids) {
      return Promise.all(ids.map(function (id) {
        if (courseCache[id]) return Promise.resolve();
        return C.getCourse(id).then(function (rec) {
          if (!rec) return;
          var c = (rec.bound && rec.boundPkg) ? rec.boundPkg : C.normalizePackage(rec.pkg, rec.base || location.href);
          c.id = c.id || id;
          courseCache[id] = c;
        }).catch(function () {});
      }));
    }).catch(function () { return null; });
  }
  function courseTitle(cid) { return (courseCache[cid] && courseCache[cid].title) || cid; }
  function unitTitle(cid, uid) {
    var c = courseCache[cid]; if (!c) return uid;
    var u = (c.units || []).filter(function (x) { return x.id === uid; })[0];
    return u ? u.title : uid;
  }

  /* ---------- 计划读写（与 Android 端 Store 的语义一一对应） ---------- */
  function st() { return C.state(); }
  function plan() { return st().plan || null; }
  function push() {
    if (!window.LSync || !window.LSync.pushProgress) return;
    clearTimeout(pushTimer);
    pushTimer = setTimeout(function () { window.LSync.pushProgress().catch(function () {}); }, 1500);
  }
  function save(p) { var s = st(); s.plan = p; s.planClearedAt = 0; C.save(); push(); }
  function clearPlan() { var s = st(); s.plan = null; s.planClearedAt = Date.now(); C.save(); push(); }

  function rebuildToday(p) {
    var today = todayText();
    var fresh = P.stats(Object.assign({}, p, { todayDate: '', todayTaskKeys: [] }), today);
    var done = p.done || {};
    var keys = (p.todayTaskKeys || []).filter(function (k) { return done[k] != null; })
      .concat(fresh.todayTasks.map(function (t) { return P.taskKey(t.cid, t.uid, t.stage); }));
    p.todayDate = today;
    p.todayTaskKeys = keys.filter(function (k, i) { return keys.indexOf(k) === i; });
    return p;
  }
  function touch(p) { p.updatedAt = Date.now(); return p; }
  function mutate(fn) {
    var p = plan(); if (!p) return;
    fn(p);
    save(rebuildToday(touch(p)));
  }
  /** 当天第一次进入时固定今日清单；之后只改 done，不再重排。 */
  function ensureToday() {
    var p = plan(); if (!p) return;
    var today = todayText();
    if (p.todayDate === today && p.todayTaskKeys && p.todayTaskKeys.length) return;
    var fresh = P.stats(p, today);
    p.todayDate = today;
    p.todayTaskKeys = fresh.todayTasks.map(function (t) { return P.taskKey(t.cid, t.uid, t.stage); });
    C.save();
  }

  function addCourse(cid) {
    mutate(function (p) {
      var keys = ((courseCache[cid] && courseCache[cid].units) || []).map(function (u) { return cid + '|' + u.id; });
      var fresh = keys.filter(function (k) { return p.units.indexOf(k) < 0; });
      if (!fresh.length) return;
      // 插队：插到「第一个还没首学的单元」之前，已首学单元的日程不动
      var at = p.units.length;
      for (var i = 0; i < p.units.length; i++) {
        var sp = P.splitKey(p.units[i]); if (!sp) continue;
        if (!P.isDone(p, sp[0], sp[1], 0)) { at = i; break; }
      }
      p.units = p.units.slice(0, at).concat(fresh, p.units.slice(at));
      p.removed = (p.removed || []).filter(function (k) { return fresh.indexOf(k) < 0; });
    });
  }
  function removeCourse(cid) {
    mutate(function (p) {
      var keys = p.units.filter(function (k) { return k.indexOf(cid + '|') === 0; });
      p.removed = (p.removed || []).concat(keys.filter(function (k) { return p.removed.indexOf(k) < 0; }));
    });
  }
  function restoreCourse(cid) {
    mutate(function (p) {
      p.removed = (p.removed || []).filter(function (k) { return k.indexOf(cid + '|') !== 0; });
    });
  }
  function removeUnit(cid, uid) {
    mutate(function (p) {
      var k = P.unitKey(cid, uid);
      if (p.removed.indexOf(k) < 0) p.removed = (p.removed || []).concat([k]);
    });
  }
  function skipTask(cid, uid, stage) {
    var p = plan(); if (!p) return;
    p.skipped = p.skipped || {};
    p.skipped[P.taskKey(cid, uid, stage)] = { at: Date.now(), on: true };
    save(touch(p));
  }
  function unskipTask(cid, uid, stage) {
    var p = plan(); if (!p) return;
    p.skipped = p.skipped || {};
    p.skipped[P.taskKey(cid, uid, stage)] = { at: Date.now(), on: false };
    save(touch(p));
  }
  function completeTask(cid, uid, stage) {
    var p = plan(); if (!p) return;
    p.done = p.done || {};
    var k = P.taskKey(cid, uid, stage);
    if (p.done[k] != null) delete p.done[k]; else p.done[k] = Date.now();
    save(touch(p));
  }

  function playTask(cid, uid, stage) {
    A().goTo(cid, uid).then(function () {
      var p = A().ctx().player; if (!p) return;
      p.play();
      var a = p.media || $('#audio');
      if (!a) return;
      var onEnd = function () { a.removeEventListener('ended', onEnd); completeTask(cid, uid, stage); render(); };
      a.addEventListener('ended', onEnd);
    }).catch(function (e) { toast('播放失败：' + (e && e.message || '')); });
  }

  /* ---------- 课程分组 ---------- */
  function planCourses(p) {
    var groups = {};
    p.units.forEach(function (k) {
      var cid = k.split('|')[0];
      (groups[cid] = groups[cid] || []).push(k);
    });
    return Object.keys(groups).map(function (cid) {
      var keys = groups[cid];
      var active = keys.filter(function (k) { return (p.removed || []).indexOf(k) < 0; });
      return {
        id: cid, title: courseTitle(cid),
        units: active.length,
        doneUnits: active.filter(function (k) { return (p.done || {})[k + '|0'] != null; }).length,
        removed: active.length === 0
      };
    });
  }

  /* ---------- 渲染 ---------- */
  /* 今天被跳过的任务。引擎把它们从今日清单里滤掉了（不播、不算逾期），
     但列表里得留着（灰掉）才有机会撤销，所以单独取出来画。 */
  function skippedTodayTasks(p, today) {
    var byKey = {};
    P.build(p).forEach(function (d) {
      d.tasks.forEach(function (t) { byKey[P.taskKey(t.cid, t.uid, t.stage)] = t; });
    });
    return Object.keys(p.skipped || {}).map(function (k) {
      var parts = k.split('|');
      if (parts.length < 3) return null;
      return P.isSkippedOn(p, parts[0], parts[1], +parts[2], today) ? byKey[k] : null;
    }).filter(Boolean);
  }

  function taskRowHtml(t, today, canSkip) {
    var p = plan();
    var done = P.isDone(p, t.cid, t.uid, t.stage);
    var skipped = P.isSkippedOn(p, t.cid, t.uid, t.stage, today);
    var key = t.cid + '|' + t.uid + '|' + t.stage;
    var tag = skipped ? '<span class="tag">已跳过</span>'
      : '<span class="tag">' + (t.stage === 0 ? '首学' : '复习 ' + t.stage) + '</span>';
    var sub = courseTitle(t.cid) + (t.date < today ? ' · 补 ' + mdOf(t.date) : '');
    var acts = skipped
      ? '<button class="btn xs" data-pact="unskip" data-k="' + key + '">撤销</button>'
      : '<button class="btn xs" data-pact="toggle" data-k="' + key + '">' + (done ? '✓ 已完成' : '标记完成') + '</button>' +
        (canSkip ? '<button class="btn xs ghost" data-pact="skip" data-k="' + key + '">跳过</button>' : '') +
        '<button class="btn xs ghost danger" data-pact="remove" data-k="' + key + '">移出</button>';
    return '<div class="hub-row" data-pact="play" data-k="' + key + '" style="cursor:pointer">' +
      '<div class="hr-top">' + tag +
      '<span class="hr-word"' + (done || skipped ? ' style="opacity:.55;text-decoration:' + (skipped ? 'line-through' : 'none') + '"' : '') + '>' +
      esc(unitTitle(t.cid, t.uid)) + '</span></div>' +
      '<div class="hr-meta">' + esc(sub) + '</div>' +
      '<div class="hr-actions">' + acts + '</div></div>';
  }

  function planHtml() {
    var p = plan();
    if (!p) return builderHtml();
    ensureToday();
    var today = todayText();
    var stats = P.stats(p, today);
    var pending = stats.todayTasks.filter(function (t) { return !P.isDone(p, t.cid, t.uid, t.stage); });
    var backCount = stats.todayTasks.filter(function (t) { return t.date < today; }).length;
    var total = Math.max(1, stats.totalTasks);
    var courses = planCourses(p);

    var h = '<div class="stat-grid">' +
      '<div class="stat-card ok"><div class="k">整体进度</div><div class="v">' + stats.doneTasks + ' / ' + stats.totalTasks + '</div></div>' +
      '<div class="stat-card"><div class="k">课程</div><div class="v">' + stats.totalUnits + '<small>课</small></div></div>' +
      '<div class="stat-card"><div class="k">首学天数</div><div class="v">' + stats.learnDays + '<small>天</small></div></div>' +
      '<div class="stat-card"><div class="k">结束于</div><div class="v">' + (stats.endDate ? mdOf(stats.endDate) : '—') + '</div></div>' +
      '</div>' +
      '<div class="bar" style="margin:10px 0"><i style="width:' + Math.round(stats.doneTasks / total * 100) + '%"></i></div>';

    h += '<div class="goal-row"><span>每日目标</span>' +
      '<input id="plan-goal" class="input" type="number" min="5" max="60" value="' + (st().stats.goal || 15) + '">' +
      '<span>分钟</span>' +
      '<span style="margin-left:16px">每天新学</span>' +
      '<button class="btn xs" data-pact="dn-1">−</button><b>' + p.dailyNew + '</b>' +
      '<button class="btn xs" data-pact="dn+1">＋</button>' +
      '<button class="btn xs ghost" style="margin-left:auto" data-pact="adjust">复习强度</button></div>';

    h += '<div class="hub-sec">今日任务 <button class="btn xs primary" style="margin-left:8px" data-pact="start">▶ 开始</button>' +
      (pending.length ? '' : '') + '</div>';
    var skippedToday = skippedTodayTasks(p, today);
    if (!stats.todayTasks.length && !skippedToday.length) h += '<div class="empty sm">今天没有安排</div>';
    else {
      h += '<div class="hub-list">' +
        stats.todayTasks.map(function (t) { return taskRowHtml(t, today, true); }).join('') +
        skippedToday.map(function (t) { return taskRowHtml(t, today, false); }).join('') +
        '</div>';
    }
    if (backCount || stats.deferred.length) {
      h += '<p class="muted sm">' + (backCount ? '补 ' + backCount + ' 项' : '') +
        (backCount && stats.deferred.length ? ' · ' : '') +
        (stats.deferred.length ? '+' + stats.deferred.length + ' 明天' : '') + '</p>';
    }

    h += '<div class="hub-sec">课程 <button class="btn xs" style="margin-left:8px" data-pact="add">＋ 加课程</button></div>';
    h += '<div class="hub-list">' + courses.filter(function (c) { return !c.removed; }).map(function (c) {
      return '<div class="hub-row"><div class="hr-top"><span class="hr-word">' + esc(c.title) + '</span>' +
        '<span class="muted sm">' + c.units + ' 课 · 已学 ' + c.doneUnits + '</span></div>' +
        '<div class="hr-actions"><button class="btn xs ghost danger" data-pact="rm-course" data-cid="' + c.id + '">移出</button></div></div>';
    }).join('') + '</div>';
    var removed = courses.filter(function (c) { return c.removed; });
    if (removed.length) {
      h += '<p class="muted sm">已移出</p><div class="hub-list">' + removed.map(function (c) {
        return '<div class="hub-row"><div class="hr-top"><span class="hr-word" style="opacity:.6">' + esc(c.title) + '</span>' +
          '<button class="btn xs" data-pact="restore-course" data-cid="' + c.id + '">恢复</button></div></div>';
      }).join('') + '</div>';
    }

    var days = P.calendar(p, today, 7);
    var pick = selDay || today;
    h += '<div class="hub-sec">接下来 7 天</div><div class="week">' + days.map(function (d) {
      var on = d.date === pick;
      return '<div class="week-col' + (on ? ' today' : '') + '" data-pact="day" data-day="' + d.date + '" style="cursor:pointer">' +
        '<div class="wc-bar" style="height:' + Math.min(88, d.tasks.length * 10 + 2) + 'px"></div>' +
        '<span>' + mdOf(d.date).replace('月', '/').replace('日', '') + '</span></div>';
    }).join('') + '</div>';
    var dayTasks = (days.filter(function (d) { return d.date === pick; })[0] || { tasks: [] }).tasks;
    h += '<div class="hub-sec">' + (pick === today ? '今天' : mdOf(pick)) + ' · ' + dayTasks.length + ' 项</div>';
    if (!dayTasks.length) h += '<div class="empty sm">这天没有安排</div>';
    else h += '<div class="hub-list">' + dayTasks.map(function (t) { return taskRowHtml(t, today, t.date <= today); }).join('') + '</div>';

    h += '<p class="muted sm" style="margin-top:14px"><button class="btn xs ghost danger" data-pact="clear">重新制定计划</button></p>';
    return h;
  }

  function builderHtml() {
    var ids = Object.keys(courseCache);
    if (!ids.length) return '<div class="empty sm">还没有课程，先去导入</div>';
    return '<div class="hub-sec">选课程</div><div class="hub-list">' + ids.map(function (cid) {
      return '<div class="hub-row"><div class="hr-top"><span class="hr-word">' + esc(courseTitle(cid)) + '</span>' +
        '<label class="muted sm"><input type="checkbox" data-pact="pick" data-cid="' + cid + '" checked> 排进计划</label></div>' +
        '<div class="hr-meta">' + ((courseCache[cid].units || []).length) + ' 课</div></div>';
    }).join('') + '</div>' +
      '<div class="goal-row"><span>每天新学</span><button class="btn xs" data-pact="bdn-1">−</button><b id="plan-bdn">' + (st().planDailyNew || 3) + '</b>' +
      '<button class="btn xs" data-pact="bdn+1">＋</button>' +
      '<span style="margin-left:16px">复习强度</span>' +
      P.PRESETS.map(function (pr, i) {
        return '<button class="btn xs' + (i === (st().planPreset || 1) ? ' primary' : '') + '" data-pact="preset" data-i="' + i + '">' + esc(pr.name) + '</button>';
      }).join('') + '</div>' +
      '<div class="hub-tools"><button class="btn primary" data-pact="create">生成计划</button></div>';
  }

  function createPlan() {
    var picked = Array.prototype.slice.call(document.querySelectorAll('[data-pact="pick"]:checked'))
      .map(function (n) { return n.dataset.cid; });
    if (!picked.length) { toast('先选至少一门课程'); return; }
    var units = P.interleave(picked.map(function (cid) {
      return [cid, ((courseCache[cid] && courseCache[cid].units) || []).map(function (u) { return u.id; })];
    }));
    if (!units.length) { toast('选中的课程没有单元'); return; }
    var s = st();
    var preset = P.PRESETS[s.planPreset || 1] || P.PRESETS[1];
    save({
      startDate: todayText(),
      dailyNew: s.planDailyNew || 3,
      intervals: preset.intervals,
      maxDaily: Math.max(12, (s.planDailyNew || 3) * 4),
      units: units, done: {}, removed: [], skipped: {},
      createdAt: Date.now(), updatedAt: Date.now(),
      todayDate: '', todayTaskKeys: []
    });
  }

  /* ---------- 学习记录格子（与 App「我的」同款） ---------- */
  function cellColor(sec, goalSec) {
    if (sec <= 0) return '#EEF0F6';
    var r = sec / Math.max(goalSec, 600);
    if (r >= 1) return '#4B50C8';
    if (r >= 2 / 3) return '#9EA3EC';
    if (r >= 1 / 3) return '#C4C8F5';
    return '#E3E5FA';
  }

  function gridHtml() {
    var s = st(), goalSec = Math.max(600, (s.stats.goal || 15) * 60);
    var days = s.stats.days || {}, remote = s.remoteDays || {};
    var weeks = 26, today = new Date();
    var dow = (today.getDay() + 6) % 7;
    var end = new Date(today.getFullYear(), today.getMonth(), today.getDate() + (6 - dow));
    var start = new Date(end.getFullYear(), end.getMonth(), end.getDate() - (weeks * 7 - 1));
    var todayKey = dayKey(today);
    var cells = [];
    for (var i = 0; i < weeks * 7; i++) {
      var d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
      var k = dayKey(d);
      var sec = ((days[k] && days[k].seconds) || 0) + (remote[k] || 0);
      cells.push({ date: d, key: k, sec: k > todayKey ? -1 : sec });
    }
    var h = '<div style="overflow-x:auto;padding-bottom:4px"><div style="display:inline-block">';
    h += '<div style="display:flex;gap:4px;margin-left:22px;height:14px">';
    var lastMon = -1;
    for (var w = 0; w < weeks; w++) {
      var m = cells[w * 7].date.getMonth();
      h += '<span style="width:18px;font-size:10px;color:#8A90A6;white-space:nowrap">' + (m !== lastMon ? (m + 1) + '月' : '') + '</span>';
      lastMon = m;
    }
    h += '</div><div style="display:flex;gap:4px;margin-top:2px">';
    h += '<div style="display:grid;grid-template-rows:repeat(7,18px);gap:4px;width:18px">' +
      ['一', '', '三', '', '五', '', '日'].map(function (x) {
        return '<span style="font-size:10px;color:#8A90A6;line-height:18px;text-align:right">' + x + '</span>';
      }).join('') + '</div>';
    for (var w2 = 0; w2 < weeks; w2++) {
      h += '<div style="display:grid;grid-template-rows:repeat(7,18px);gap:4px">';
      for (var dd = 0; dd < 7; dd++) {
        var c = cells[w2 * 7 + dd];
        var future = c.sec < 0;
        var isToday = c.key === todayKey;
        var isSel = selCell === c.key;
        var border = isToday ? 'box-shadow:0 0 0 2px #fff,0 0 0 3.5px #1B1E2B;'
          : (isSel ? 'box-shadow:0 0 0 2px #fff,0 0 0 3.5px #6365DA;' : '');
        h += '<i data-pcell="' + c.key + '" style="width:18px;height:18px;border-radius:5px;display:block;' +
          (future ? 'border:1px dashed #E3E5EE;' : 'background:' + cellColor(c.sec, goalSec) + ';cursor:pointer;') +
          border + '"></i>';
      }
      h += '</div>';
    }
    h += '</div></div></div>';
    var pick = selCell || todayKey;
    var pd = days[pick], pr = remote[pick] || 0;
    var psec = ((pd && pd.seconds) || 0) + pr;
    h += '<p class="muted sm" style="margin-top:10px">' + mdOf(pick) + ' · ' +
      (pick > todayKey ? '还没到' : psec > 0 ? Math.max(1, Math.round(psec / 60)) + ' 分钟' + (psec >= goalSec ? ' · 达标' : '') : '没学') +
      '</p>';
    return h;
  }

  /* ---------- 对外接口 ---------- */
  function render() {
    // 走 learn.js 的分发器：当前在哪个 tab 就重画哪个，不会把「今日」页顶掉
    if (window.LLearn && window.LLearn.renderHub) { window.LLearn.renderHub(); return; }
    var box = $('#hub-panel'); if (box) box.innerHTML = planHtml();
  }
  function renderPlan(box) { ensureCourses().then(function () { box.innerHTML = planHtml(); }); }

  function onClick(target) {
    var cell = target.closest('[data-pcell]');
    if (cell) { selCell = cell.dataset.pcell; render(); return true; }
    var n = target.closest('[data-pact]'); if (!n) return false;
    var act = n.dataset.pact, k = n.dataset.k, s = st();
    var parts = k ? k.split('|') : null;
    if (act === 'play') playTask(parts[0], parts[1], +parts[2]);
    else if (act === 'toggle') completeTask(parts[0], parts[1], +parts[2]);
    else if (act === 'skip') skipTask(parts[0], parts[1], +parts[2]);
    else if (act === 'unskip') unskipTask(parts[0], parts[1], +parts[2]);
    else if (act === 'remove') { removeUnit(parts[0], parts[1]); toast('已移出计划'); }
    else if (act === 'rm-course') { removeCourse(n.dataset.cid); toast('已移出，可在「已移出」里恢复'); }
    else if (act === 'restore-course') { restoreCourse(n.dataset.cid); toast('已恢复，进度还在'); }
    else if (act === 'add') {
      var have = planCourses(plan() || { units: [], removed: [], done: {} }).map(function (c) { return c.id; });
      var can = Object.keys(courseCache).filter(function (id) { return have.indexOf(id) < 0; });
      if (!can.length) { toast('已安装的课程都在计划里了'); return true; }
      A().openModal('加课程', '<p class="muted sm">新课程从今天这一批开始学；已首学的课程日程不动，还没首学的顺延。</p>' +
        can.map(function (id) {
          return '<div class="hub-row"><div class="hr-top"><span class="hr-word">' + esc(courseTitle(id)) + '</span>' +
            '<button class="btn xs primary" data-pact="add-pick" data-cid="' + id + '">加入</button></div></div>';
        }).join(''));
      return true;
    }
    else if (act === 'add-pick') { addCourse(n.dataset.cid); A().closeModal(); toast('已加入，排在今天这一批'); }
    else if (act === 'day') { selDay = n.dataset.day; }
    else if (act === 'dn-1' || act === 'dn+1') {
      var p = plan(); if (!p) return true;
      var v = Math.max(1, Math.min(10, p.dailyNew + (act === 'dn+1' ? 1 : -1)));
      save(touch(P.withParams(p, v, Math.max(p.maxDaily, v), p.intervals)));
    }
    else if (act === 'bdn-1' || act === 'bdn+1') {
      s.planDailyNew = Math.max(1, Math.min(10, (s.planDailyNew || 3) + (act === 'bdn+1' ? 1 : -1)));
      C.save();
    }
    else if (act === 'preset') { s.planPreset = +n.dataset.i; C.save(); }
    else if (act === 'create') { createPlan(); }
    else if (act === 'start') {
      var st2 = P.stats(plan(), todayText());
      var first = st2.todayTasks.filter(function (t) { return !P.isDone(plan(), t.cid, t.uid, t.stage); })[0];
      if (!first) { toast('今天的任务都听完了'); return true; }
      playTask(first.cid, first.uid, first.stage);
    }
    else if (act === 'adjust') {
      var pp = plan(); if (!pp) return true;
      A().openModal('复习强度', P.PRESETS.map(function (pr, i) {
        return '<div class="hub-row" style="cursor:pointer" data-pact="set-preset" data-i="' + i + '">' +
          '<div class="hr-top"><span class="hr-word">' + esc(pr.name) + '</span>' +
          '<span class="muted sm">' + esc(pr.desc) + '</span></div></div>';
      }).join(''));
      return true;
    }
    else if (act === 'set-preset') {
      var p3 = plan(); if (!p3) return true;
      var pr2 = P.PRESETS[+n.dataset.i] || P.PRESETS[1];
      save(touch(P.withParams(p3, p3.dailyNew, p3.maxDaily, pr2.intervals)));
      A().closeModal();
    }
    else if (act === 'clear') {
      A().openModal('重新制定计划', '<p class="muted sm">已完成的复习记录会被清空，日程按新参数重排。</p>' +
        '<div class="hub-tools"><button class="btn danger" data-pact="clear-yes">确认清空</button></div>');
      return true;
    }
    else if (act === 'clear-yes') { clearPlan(); A().closeModal(); }
    else return false;
    render();
    return true;
  }

  function onInput(target) {
    if (target && target.id === 'plan-goal') { C.setGoal(target.value); return true; }
    return false;
  }

  /* 弹层里的按钮不在 #hub-panel 里，单独挂一个委托 */
  document.addEventListener('DOMContentLoaded', function () {
    var modal = $('#modal');
    if (modal) modal.addEventListener('click', function (e) { onClick(e.target); });
  });

  window.LPlanUI = {
    renderPlan: renderPlan, gridHtml: gridHtml,
    onClick: onClick, onInput: onInput, render: render
  };
})();
