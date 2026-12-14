/* collections.js — 收藏夹、播单与队列连播。
   设计依据：交接报告把「收藏夹」归入 APK 的学习资产层（与生词本/错题并列），
   功能清单 P1 #14 要求「带来源课与 segId、可回跳」；langstu 的收藏即带来源的生词本。
   APK 静态分析没有播放列表的直接证据，因此播单按同一套来源引用模型自建：
   条目 = {cid, uid, seg}，seg=-1 表示整课；队列只做顺序/列表循环，不做推荐。 */
(function () {
  'use strict';
  var C = window.LCore;

  function $(s) { return document.querySelector(s); }
  function A() { return window.LApp; }
  function esc(s) { return A().esc(s); }
  function toast(m, ms) { A().toast(m, ms); }
  function label(cid, uid, seg) {
    return window.LLearn ? window.LLearn.sourceLabel(cid, uid, seg) : esc(cid || '');
  }
  function dl(name, text, mime) {
    var b = new Blob([text], { type: mime || 'application/json' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(b); a.download = name;
    a.style.display = 'none'; document.body.appendChild(a); a.click();
    setTimeout(function () { a.remove(); URL.revokeObjectURL(a.href); }, 2000);
  }

  var S = { favFilter: 'all', openList: '' };
  var Q = { active: false, id: '', items: [], index: 0, repeat: 'off', token: 0, cleanup: null };

  /* ================= 当前上下文 → 条目 ================= */
  function currentItem(kind, segIndex) {
    var c = A().ctx();
    if (!c.course || !c.unit) return null;
    var seg = kind === 'seg' ? (typeof segIndex === 'number' ? segIndex : (c.curSeg >= 0 ? c.curSeg : 0)) : -1;
    var s = (seg >= 0 && c.player && c.player.segments) ? c.player.segments[seg] : null;
    return {
      cid: c.course.id, uid: c.unit.id, seg: seg,
      title: c.unit.title + (seg >= 0 ? ' · 句 ' + (seg + 1) : ''),
      en: s ? s.en : '', zh: s ? s.zh : ''
    };
  }
  function itemFromUnitRow(uid) {
    var c = A().ctx();
    if (!c.course) return null;
    var u = c.course.units.filter(function (x) { return x.id === uid; })[0];
    if (!u) return null;
    return { cid: c.course.id, uid: uid, seg: -1, title: u.title, en: '', zh: '' };
  }
  function toggleCurrent(kind, segIndex) {
    var it = currentItem(kind, segIndex);
    if (!it) { toast('请先打开一课'); return; }
    var added = C.toggleFavorite(it);
    toast(added ? '☆ 已收藏' : '已取消收藏');
    refreshButtons(); refreshVisibleHub();
  }
  function addCurrent(kind) {
    var it = currentItem(kind);
    if (!it) { toast('请先打开一课'); return; }
    openAddDialog(it);
  }
  function refreshButtons() {
    var u = currentItem('unit');
    var bu = $('#btn-fav-unit');
    if (bu) {
      var fu = u ? C.findFavorite(u.cid, u.uid, -1) : null;
      bu.textContent = fu ? '★ 已收藏本课' : '☆ 收藏本课';
      bu.classList.toggle('on', !!fu);
    }
  }
  function onContextChange() {
    refreshButtons();
    if ($('#view-hub').classList.contains('on') && window.LLearn) window.LLearn.renderHub();
  }
  function refreshVisibleHub() {
    if ($('#view-hub').classList.contains('on') && window.LLearn) window.LLearn.renderHub();
  }

  /* ================= 加入播单弹层 ================= */
  function openAddDialog(item) {
    var lists = C.listPlaylists();
    var rows = lists.length ? lists.map(function (p) {
      return '<button class="src-row pl-row" data-pl="' + esc(p.id) + '">'
        + '<span><b>' + esc(p.title) + '</b> <span class="muted sm">' + p.items.length + ' 条</span></span>'
        + '<span class="tag">加入</span></button>';
    }).join('') : '<p class="muted sm">还没有播单，先在下面新建一个。</p>';
    A().openModal('加入播单',
      '<p class="muted sm">来源：' + label(item.cid, item.uid, item.seg)
      + (item.en ? '<br>句子：' + esc(item.en) : '') + '</p>'
      + '<div id="pl-choose" class="pl-choose">' + rows + '</div>'
      + '<div class="hub-sec">或新建</div>'
      + '<div class="hub-tools"><input id="pl-new-name" class="input" placeholder="播单名称，如「通勤精听」">'
      + '<button class="btn sm primary" id="pl-create">新建并加入</button></div>');
    $('#pl-choose').onclick = function (e) {
      var b = e.target.closest('[data-pl]'); if (!b) return;
      var r = C.addPlaylistItem(b.dataset.pl, item);
      toast(r.ok ? '已加入播单' : r.reason);
      A().closeModal(); refreshVisibleHub();
    };
    $('#pl-create').onclick = function () {
      var name = $('#pl-new-name').value.trim() || '新播单';
      var p = C.createPlaylist(name);
      C.addPlaylistItem(p.id, item);
      A().closeModal(); toast('已新建播单并加入'); refreshVisibleHub();
    };
  }

  /* ================= 队列连播 ================= */
  function startQueue(id, startIndex) {
    var p = C.getPlaylist(id);
    if (!p || !p.items.length) { toast('播单是空的，先加几条'); return; }
    stopQueue(true);
    Q.active = true; Q.id = id; Q.items = p.items.slice();
    Q.index = Math.max(0, Math.min(startIndex || 0, Q.items.length - 1));
    Q.repeat = p.repeat || 'off'; Q.token++;
    renderQueueBar();
    playCurrent();
  }
  function stopQueue(silent) {
    Q.active = false; Q.token++;
    // 播单停了，播放位置回到全局学习进度
    if (window.LCore && window.LCore.setProgressScope) window.LCore.setProgressScope('learn');
    if (Q.cleanup) { try { Q.cleanup(); } catch (e) {} Q.cleanup = null; }
    var p = A().ctx().player;
    if (p) {
      if (p._rangeCancel) p._rangeCancel();
      p.pause();
    }
    renderQueueBar();
    if (!silent) toast('已停止播单');
  }
  function advance(delta, token) {
    if (!Q.active || (token != null && token !== Q.token)) return;
    var next = Q.index + delta;
    if (next >= Q.items.length) {
      if (Q.repeat === 'all') next = 0;
      else { stopQueue(true); toast('播单播放完毕'); return; }
    }
    if (next < 0) next = Q.repeat === 'all' ? Q.items.length - 1 : 0;
    Q.index = next; playCurrent();
  }
  function playCurrent() {
    if (!Q.active) return;
    var token = Q.token, it = Q.items[Q.index];
    if (!it) { stopQueue(true); return; }
    renderQueueBar();
    A().goTo(it.cid, it.uid, it.seg >= 0 ? it.seg : undefined, 'pl:' + Q.id).then(function () {
      if (token !== Q.token || !Q.active) return;
      var p = A().ctx().player, a = p.media || $('#audio');
      if (it.seg >= 0 && p.segments && p.segments[it.seg]) {
        p.playRange(p.segStart(it.seg), p.segEnd(it.seg), null, function () { advance(1, token); });
      } else {
        p.seekTo(0);
        var done = false, timer;
        function cleanup() {
          if (done) return;
          done = true; clearTimeout(timer);
          a.removeEventListener('ended', onEnd);
          Q.cleanup = null;
        }
        function onEnd() { cleanup(); advance(1, token); }
        timer = setTimeout(onEnd, Math.max(8000, (isFinite(a.duration) ? a.duration : 60) * 1000 + 8000));
        a.addEventListener('ended', onEnd);
        Q.cleanup = cleanup;
        p.play();
      }
    }).catch(function (e) {
      if (token !== Q.token) return;
      toast('播单播放失败：' + e.message, 4200); stopQueue(true);
    });
  }
  function renderQueueBar() {
    var el = $('#queue-bar'); if (!el) return;
    if (!Q.active) { el.style.display = 'none'; el.innerHTML = ''; return; }
    var p = C.getPlaylist(Q.id), it = Q.items[Q.index];
    el.style.display = '';
    el.innerHTML = '<span class="qb-ic">▶</span>'
      + '<div class="qb-main"><div><b>' + esc(p ? p.title : '播单') + '</b>'
      + ' <span class="muted sm">' + (Q.index + 1) + ' / ' + Q.items.length + '</span></div>'
      + '<div class="qb-now">' + esc(it ? (it.en || it.title) : '') + '</div></div>'
      + '<div class="qb-actions"><button class="btn xs" data-q="prev" title="上一条">⏮</button>'
      + '<button class="btn xs" data-q="next" title="下一条">⏭</button>'
      + '<button class="btn xs ghost" data-q="stop">■ 停止</button>'
      + '<label class="qb-rep"><input type="checkbox" data-q="repeat"' + (Q.repeat === 'all' ? ' checked' : '') + '> 列表循环</label></div>';
  }

  /* ================= 台账：收藏夹 ================= */
  function renderFavorites(box) {
    var list = C.listFavorites(S.favFilter === 'all' ? '' : S.favFilter);
    box.innerHTML = '<div class="hub-tools">'
      + '<select id="fav-filter" class="sel"><option value="all">全部</option>'
      + '<option value="unit"' + (S.favFilter === 'unit' ? ' selected' : '') + '>整课</option>'
      + '<option value="seg"' + (S.favFilter === 'seg' ? ' selected' : '') + '>单句</option></select>'
      + '<span class="muted sm">共 ' + C.listFavorites().length + ' 条</span>'
      + '<button class="btn sm" data-cact="fav-all-to-pl">全部生成播单</button></div>'
      + '<div id="hub-list"></div>';
    renderFavoriteList();
  }
  function renderFavoriteList() {
    var el = $('#hub-list'); if (!el) return;
    var list = C.listFavorites(S.favFilter === 'all' ? '' : S.favFilter);
    el.innerHTML = list.length ? '<div class="hub-list">' + list.map(function (x) {
      return '<div class="hub-row"><div class="hr-top">'
        + '<span class="hr-word">' + esc(x.title || (x.seg < 0 ? '整课' : '第 ' + (x.seg + 1) + ' 句')) + '</span>'
        + '<span class="tag">' + (x.seg < 0 ? '整课' : '单句') + '</span></div>'
        + (x.en ? '<div class="hr-sent">' + esc(x.en) + (x.zh ? ' <span class="muted">/ ' + esc(x.zh) + '</span>' : '') + '</div>' : '')
        + '<div class="hr-meta">来源：' + label(x.cid, x.uid, x.seg) + ' · ' + new Date(x.at).toLocaleDateString() + '</div>'
        + '<div class="hr-actions">'
        + '<button class="btn xs primary" data-act="jump" data-cid="' + esc(x.cid) + '" data-uid="' + esc(x.uid) + '" data-seg="' + x.seg + '">回原文</button>'
        + '<button class="btn xs" data-cact="fav-to-pl" data-cid="' + esc(x.cid) + '" data-uid="' + esc(x.uid) + '" data-seg="' + x.seg + '">+ 播单</button>'
        + '<button class="btn xs ghost danger" data-cact="fav-del" data-cid="' + esc(x.cid) + '" data-uid="' + esc(x.uid) + '" data-seg="' + x.seg + '">取消收藏</button>'
        + '</div></div>';
    }).join('') + '</div>' : '<div class="empty sm">还没有收藏。在学习页点「☆ 收藏本句 / 收藏本课」，或在单元列表点 ☆。</div>';
  }

  /* ================= 台账：播单 ================= */
  function renderPlaylists(box) {
    var lists = C.listPlaylists();
    box.innerHTML = '<div class="hub-tools">'
      + '<input id="pl-name" class="input" placeholder="新播单名称">'
      + '<button class="btn sm primary" data-cact="pl-new">+ 新建播单</button>'
      + '<button class="btn sm" data-cact="pl-import">导入播单 JSON</button></div>'
      + '<p class="muted sm">播单按条目顺序连续播放：单句条目播完自动跳下一条，整课条目听完一课再继续。'
      + '可导出 JSON 备份 / 分享条目索引（不含任何教材内容）。</p>'
      + '<div id="hub-list"></div>';
    renderPlaylistList();
  }
  function renderPlaylistList() {
    var el = $('#hub-list'); if (!el) return;
    var lists = C.listPlaylists();
    el.innerHTML = lists.length ? '<div class="hub-list">' + lists.map(function (p) {
      var open = S.openList === p.id;
      var rows = open ? '<div class="pl-items">' + (p.items.length ? p.items.map(function (it, i) {
        return '<div class="pl-item"><span class="pl-no">' + (i + 1) + '</span>'
          + '<div class="pl-txt"><b>' + esc(it.en || it.title) + '</b>'
          + '<div class="muted sm">' + label(it.cid, it.uid, it.seg) + '</div></div>'
          + '<div class="hr-actions">'
          + '<button class="btn xs" data-cact="pl-play" data-id="' + esc(p.id) + '" data-i="' + i + '">▶ 从这条</button>'
          + '<button class="btn xs ghost" data-cact="pl-up" data-id="' + esc(p.id) + '" data-i="' + i + '">↑</button>'
          + '<button class="btn xs ghost" data-cact="pl-down" data-id="' + esc(p.id) + '" data-i="' + i + '">↓</button>'
          + '<button class="btn xs ghost danger" data-cact="pl-item-del" data-id="' + esc(p.id) + '" data-i="' + i + '">✕</button>'
          + '</div></div>';
      }).join('') : '<p class="muted sm">这个播单还是空的。在学习页点「+ 播单」加句子或整课。</p>') + '</div>' : '';
      return '<div class="hub-row"><div class="hr-top">'
        + '<span class="hr-word">' + esc(p.title) + '</span>'
        + '<span class="tag">' + p.items.length + ' 条</span>'
        + (p.repeat === 'all' ? '<span class="tag ok">列表循环</span>' : '')
        + (Q.active && Q.id === p.id ? '<span class="tag ok">播放中 ' + (Q.index + 1) + '/' + Q.items.length + '</span>' : '')
        + '</div>'
        + (p.desc ? '<div class="hr-meta">' + esc(p.desc) + '</div>' : '')
        + '<div class="hr-meta">创建于 ' + new Date(p.createdAt).toLocaleDateString() + '</div>'
        + '<div class="hr-actions">'
        + '<button class="btn xs primary" data-cact="pl-play" data-id="' + esc(p.id) + '" data-i="0"' + (p.items.length ? '' : ' disabled') + '>▶ 播放全部</button>'
        + '<button class="btn xs" data-cact="pl-expand" data-id="' + esc(p.id) + '">' + (open ? '收起' : '查看条目') + '</button>'
        + '<button class="btn xs ghost" data-cact="pl-rename" data-id="' + esc(p.id) + '">重命名</button>'
        + '<button class="btn xs ghost" data-cact="pl-loop" data-id="' + esc(p.id) + '">' + (p.repeat === 'all' ? '关闭循环' : '列表循环') + '</button>'
        + '<button class="btn xs ghost" data-cact="pl-export" data-id="' + esc(p.id) + '">导出 JSON</button>'
        + '<button class="btn xs ghost danger" data-cact="pl-del" data-id="' + esc(p.id) + '">删除</button>'
        + '</div>' + rows + '</div>';
    }).join('') + '</div>'
      : '<div class="empty sm">还没有播单。播单是「自己排的顺序」，可混排不同课程的句子与整课，一键连播。</div>';
  }

  function renderHubTab(tab, box) {
    if (tab === 'favorites') renderFavorites(box);
    else if (tab === 'playlists') renderPlaylists(box);
    else return false;
    return true;
  }

  /* ================= 事件 ================= */
  function onHubClick(e) {
    var b = e.target.closest('[data-cact]'); if (!b) return;
    var act = b.dataset.cact, id = b.dataset.id, i = parseInt(b.dataset.i, 10);
    if (act === 'fav-del') {
      C.removeFavorite(b.dataset.cid, b.dataset.uid, parseInt(b.dataset.seg, 10));
      renderFavoriteList(); refreshButtons(); toast('已取消收藏');
    } else if (act === 'fav-to-pl') {
      var f = C.findFavorite(b.dataset.cid, b.dataset.uid, parseInt(b.dataset.seg, 10));
      if (f) openAddDialog(f);
    } else if (act === 'fav-all-to-pl') {
      var list = C.listFavorites();
      if (!list.length) { toast('收藏夹是空的'); return; }
      var np = C.createPlaylist('收藏夹 · ' + new Date().toLocaleDateString());
      list.forEach(function (x) { C.addPlaylistItem(np.id, x); });
      toast('已生成播单「' + np.title + '」'); refreshVisibleHub();
    } else if (act === 'pl-new') {
      var name = ($('#pl-name') && $('#pl-name').value.trim()) || '新播单';
      var p = C.createPlaylist(name);
      S.openList = p.id; renderPlaylistList(); toast('已新建播单');
    } else if (act === 'pl-expand') {
      S.openList = S.openList === id ? '' : id; renderPlaylistList();
    } else if (act === 'pl-play') {
      startQueue(id, i || 0);
      A().showView('study');
      toast('开始连播');
    } else if (act === 'pl-up' || act === 'pl-down') {
      C.movePlaylistItem(id, i, act === 'pl-up' ? -1 : 1); renderPlaylistList();
    } else if (act === 'pl-item-del') {
      C.removePlaylistItem(id, i); renderPlaylistList();
    } else if (act === 'pl-rename') {
      var cur = C.getPlaylist(id);
      var name2 = window.prompt('播单名称', cur ? cur.title : '');
      if (name2 && name2.trim()) { C.renamePlaylist(id, name2.trim()); renderPlaylistList(); }
    } else if (act === 'pl-loop') {
      var pl = C.getPlaylist(id);
      C.setPlaylistRepeat(id, pl && pl.repeat === 'all' ? 'off' : 'all');
      if (Q.active && Q.id === id) Q.repeat = C.getPlaylist(id).repeat;
      renderPlaylistList();
    } else if (act === 'pl-export') {
      var text = C.exportPlaylist(id);
      if (text) dl((C.getPlaylist(id).title || 'playlist') + '.json', text);
    } else if (act === 'pl-del') {
      if (!window.confirm('删除这个播单？（收藏夹与学习数据不受影响）')) return;
      if (Q.active && Q.id === id) stopQueue(true);
      C.deletePlaylist(id); renderPlaylistList();
    } else if (act === 'pl-import') {
      $('#file-playlist').click();
    }
  }
  function onHubChange(e) {
    if (e.target.id === 'fav-filter') { S.favFilter = e.target.value; renderFavoriteList(); }
  }
  function onPlaylistFile(e) {
    var f = e.target.files[0]; if (!f) return;
    f.text().then(function (t) {
      var p = C.importPlaylist(t);
      S.openList = p.id; toast('已导入播单：' + p.title); refreshVisibleHub();
    }).catch(function (err) { toast('导入失败：' + err.message, 4200); });
    e.target.value = '';
  }
  function onQueueClick(e) {
    var b = e.target.closest('[data-q]'); if (!b) return;
    var act = b.dataset.q;
    if (act === 'prev') advance(-1, Q.token);
    else if (act === 'next') advance(1, Q.token);
    else if (act === 'stop') stopQueue(false);
  }
  function onQueueChange(e) {
    if (e.target.dataset.q === 'repeat') {
      Q.repeat = e.target.checked ? 'all' : 'off';
      C.setPlaylistRepeat(Q.id, Q.repeat);
      refreshVisibleHub();
    }
  }

  function bindStudyButtons() {
    var map = {
      '#btn-fav-unit': function () { toggleCurrent('unit'); },
      '#btn-add-unit': function () { addCurrent('unit'); },
      '#btn-add-seg': function () { $('#btn-download-unit').click(); }
    };
    Object.keys(map).forEach(function (sel) {
      var el = $(sel); if (el) el.addEventListener('click', map[sel]);
    });
    var qb = $('#queue-bar');
    qb.addEventListener('click', onQueueClick);
    qb.addEventListener('change', onQueueChange);
    var hub = $('#hub-panel');
    hub.addEventListener('click', onHubClick);
    hub.addEventListener('change', onHubChange);
    var fp = $('#file-playlist');
    if (fp) fp.addEventListener('change', onPlaylistFile);
  }

  function init() {
    bindStudyButtons();
    refreshButtons();
  }

  window.LCollections = {
    renderHubTab: renderHubTab,
    onContextChange: onContextChange,
    toggleCurrent: toggleCurrent,
    addCurrent: addCurrent,
    addFromUnitRow: function (uid, kind) {
      var it = itemFromUnitRow(uid); if (!it) return;
      if (kind === 'fav') {
        var added = C.toggleFavorite(it);
        toast(added ? '☆ 已收藏本课' : '已取消收藏');
      } else openAddDialog(it);
    },
    stopQueue: stopQueue,
    isQueueActive: function () { return Q.active; },
    queueInfo: function () { return { id: Q.id, index: Q.index, length: Q.items.length, repeat: Q.repeat }; }
  };
  document.addEventListener('DOMContentLoaded', init);
})();
