/* player.js — 媒体内核：音频 / 视频共用一套时间轴、循环、句停与锁屏导航。
   设计来源（REA）：VEL 学习页把「视频播放器 + 动态字幕 + 逐句控制」做成同一个对象，
   字幕轨、倍速、循环、句停、盲听、片段复读都挂在同一播放状态上，切换不重载媒体。 */
(function (global) {
  'use strict';
  var C = global.LCore;

  function fetchText(url, ms) {
    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctrl) ctrl.abort(); }, ms || 15000);
    return fetch(url, { credentials: 'same-origin', signal: ctrl ? ctrl.signal : undefined })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.text();
      })
      .finally(function () { clearTimeout(timer); });
  }

  function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }

  var MEDIA_EVENTS = ['timeupdate', 'play', 'pause', 'ended', 'loadedmetadata',
    'durationchange', 'error', 'seeking', 'waiting', 'canplay'];

  /* 兼容两种构造：new LPlayer(audioEl, hooks) 与 new LPlayer({audio,video}, hooks) */
  function LPlayer(opts, hooks) {
    if (opts && opts.nodeType) { opts = { audio: opts }; }
    opts = opts || {};
    this.h = hooks || {};
    this.audioEl = opts.audio || null;
    this.videoEl = opts.video || null;
    this.media = this.audioEl;          // 当前活动媒体元素
    this.audio = this.audioEl;          // 旧接口别名（learn.js 等仍读取）
    this.kind = 'audio';
    this._abort = null;

    this.segments = [];
    this.chapters = [];
    this.cur = -1;
    this.curWord = -1;
    this.loop = 'off';                  // off | sentence | ab | all
    this.loopA = 0; this.loopB = 0;
    this.loopCount = 0;                 // 0 = 无限循环当前句 / 当前章
    this.loopDone = 0;
    this._loopExhausted = -1;
    this._chapterDone = 0;
    this.pauseEach = false;
    this.oneShotEnd = -1;               // 点句试听的一次性停止点（与实验页/Studio 一致）
    this.rate = 1;
    this._seekGuard = 0;
    this._seeking = false;              // seek 未落位时冻结句级判定
    this._seekToken = 0;
    this._rangeToken = 0;
    this._posTick = 0;
    this._pausing = false;
    this._loadToken = 0;
    this._subToken = 0;
    this.course = null; this.unit = null;
    this.subTracks = []; this.subIndex = 0;
    this._rec = null; this._recDone = null; this._chunks = []; this._stream = null; this._echo = null;

    if (this.audioEl) this.bindMedia(this.audioEl);
    if (this.videoEl) this.bindMedia(this.videoEl);
    this.bindMediaSession();
  }

  /* 同一元素重复绑定是安全的：先断开旧监听再挂新的 */
  LPlayer.prototype.bindMedia = function (el) {
    if (!el) return;
    if (el._linguaBound) return;
    el._linguaBound = true;
    var self = this;
    MEDIA_EVENTS.forEach(function (name) {
      el.addEventListener(name, function (ev) { self.onMediaEvent(name, ev, el); });
    });
  };

  LPlayer.prototype.onMediaEvent = function (name, ev, el) {
    if (el !== this.media) return;        // 非活动元素的事件一律忽略
    var a = this.media;
    if (name === 'timeupdate') this.tick();
    else if (name === 'play') {
      this.h.onState && this.h.onState(true);
      this._pausing = false;
      this.syncPlaybackState();
      if (this.h.onPlayingChange) this.h.onPlayingChange(true);
    } else if (name === 'pause') {
      this.h.onState && this.h.onState(false);
      this.syncPlaybackState();
      if (this.h.onPlayingChange && !this._pausing) this.h.onPlayingChange(false);
    } else if (name === 'ended') this.onEnded();
    else if (name === 'loadedmetadata' || name === 'durationchange') {
      this.h.onDuration && this.h.onDuration(a.duration);
      this.fitMediaDuration();
      this.pushPosition(true);
    } else if (name === 'seeking' || name === 'waiting') {
      this.h.onBuffering && this.h.onBuffering(true);
    } else if (name === 'canplay') {
      this.h.onBuffering && this.h.onBuffering(false);
    } else if (name === 'error') {
      this.h.onError && this.h.onError('媒体加载失败，请检查链接或重新导入本地文件');
    }
  };

  /* 切换音频 / 视频：暂停旧元素，保留播放速度与循环设置 */
  LPlayer.prototype.setMedia = function (el, kind) {
    if (!el || el === this.media) { if (kind) this.kind = kind; return; }
    if (this.media && !this.media.paused) { try { this.media.pause(); } catch (e) {} }
    this.bindMedia(el);
    this.media = el;
    this.audio = el;
    this.kind = kind || (el.tagName === 'VIDEO' ? 'video' : 'audio');
    el.playbackRate = this.rate;
    if (this.h.onMediaChange) this.h.onMediaChange(this.kind, el);
  };

  /* 载入一课 / 一期：媒体 → 字幕 → 附加内容 */
  LPlayer.prototype.load = function (course, unit, trackIndex, subIndex) {
    var self = this;
    var loadToken = ++this._loadToken;
    ++this._subToken;
    this.course = course; this.unit = unit;
    if (typeof trackIndex === 'number') unit.trackIndex = trackIndex;
    var tr = unit.tracks[unit.trackIndex || 0] || unit.tracks[0];
    if (!tr) return Promise.reject(new Error('这一期没有可播放的媒体'));

    var kind = tr.kind || unit.mediaKind || 'audio';
    var el = kind === 'video' ? (this.videoEl || this.audioEl) : (this.audioEl || this.videoEl);
    this.setMedia(el, kind);
    if (kind === 'video') {
      this.media.poster = unit.poster ? C.abs(unit.poster, course.base || location.href) : '';
      this.media.setAttribute('playsinline', '');
      this.media.setAttribute('preload', 'metadata');
    }

    this.subTracks = C.getSubTracks(unit);
    if (typeof subIndex === 'number' && subIndex >= 0 && subIndex < this.subTracks.length) this.subIndex = subIndex;
    else this.subIndex = 0;

    return C.loadMediaUrl(tr.url).then(function (url) {
      if (loadToken !== self._loadToken) return null;
      if (!url) throw new Error('媒体地址为空');
      if (self.media.getAttribute('src') !== url) self.media.src = url;
      self.media.playbackRate = self.rate;
      self.loopDone = 0; self._loopExhausted = -1;
      return self.resolveSubtitle(self.subIndex).then(function (segs) {
        if (loadToken !== self._loadToken) return null;
        self.segments = segs || [];
        self.cur = -1; self.curWord = -1;
        var activeSub = self.subTracks[self.subIndex] || {};
        return self.resolveContent(unit).then(function (content) {
          if (loadToken !== self._loadToken) return null;
          unit.resolvedContent = content;
          self.h.onReady && self.h.onReady({
            segments: self.segments, content: content, track: tr,
            tracks: unit.tracks, trackIndex: unit.trackIndex || 0,
            subTracks: self.subTracks, subIndex: self.subIndex,
            segmentation: activeSub.segmentation || null, mediaKind: kind
          });
          self.updateMetadata();
          return true;
        });
      });
    });
  };

  LPlayer.prototype.fitMediaDuration = function () {
    var duration = this.media && this.media.duration;
    var last = this.segments && this.segments[this.segments.length - 1];
    if (!isFinite(duration) || !last || duration <= last.start + 0.2 || last.end === duration) return false;
    last.end = duration;
    var activeSub = this.subTracks[this.subIndex] || {};
    this.h.onReady && this.h.onReady({
      segments: this.segments, content: this.unit && this.unit.resolvedContent,
      track: this.unit && this.unit.tracks[this.unit.trackIndex || 0],
      tracks: this.unit && this.unit.tracks, trackIndex: this.unit && this.unit.trackIndex,
      subTracks: this.subTracks, subIndex: this.subIndex,
      segmentation: activeSub.segmentation || null, mediaKind: this.kind
    });
    return true;
  };

  /* 只解析字幕轨，不碰媒体 src / currentTime —— 切轨时媒体继续播放 */
  LPlayer.prototype.resolveSubtitle = function (index) {
    var self = this;
    var tracks = (this.subTracks && this.subTracks.length) ? this.subTracks : C.getSubTracks(this.unit);
    var t = tracks[index] || tracks[0];
    if (!t) return Promise.resolve([]);
    if (t.segments && t.segments.length) {
      if (!t.segments[0].words) C.attachWordTiming(t.segments);
      return Promise.resolve(t.segments);
    }
    if (!t.lrc) return Promise.resolve([]);
    var p = t.lrc.indexOf('idb:') === 0 ? C.loadMediaText(t.lrc) : fetchText(t.lrc);
    return p.then(function (text) {
      var segs = C.toSegments(C.parseSubtitle(text, t.lrc));
      self.fitSegmentsToMedia(segs);
      C.attachWordTiming(segs);
      t.segments = segs;
      return segs;
    }).catch(function (e) {
      self.h.onError && self.h.onError('字幕轨加载失败：' + e.message + '（可改用本地文件夹导入）');
      throw e;
    });
  };

  LPlayer.prototype.fitSegmentsToMedia = function (segs) {
    var duration = this.media && this.media.duration;
    var last = segs && segs[segs.length - 1];
    if (isFinite(duration) && last && duration > last.start + 0.2) last.end = duration;
  };

  LPlayer.prototype.resolveSegments = function () { return this.resolveSubtitle(this.subIndex || 0); };

  LPlayer.prototype.resolveContent = function (unit) {
    if (unit.content) return Promise.resolve(unit.content);
    if (!unit.contentRef) return Promise.resolve(null);
    if (unit.contentRef.indexOf('idb:') === 0) {
      return C.loadMediaText(unit.contentRef).then(function (t) { try { return JSON.parse(t); } catch (e) { return null; } });
    }
    return fetchText(unit.contentRef).then(function (t) {
      try { return JSON.parse(t); } catch (e) { return null; }
    }).catch(function () { return null; });
  };

  /* 每帧：定位当前句、词，处理循环 / 句停，同步系统进度 */
  LPlayer.prototype.tick = function () {
    var a = this.media, t = a.currentTime, d = a.duration || 0;
    if (!a) return;
    // seek 期间浏览器仍可能用旧位置发 timeupdate：此时只清掉旧词高亮，
    // 不回算 cur，也不做句停 / 单句循环 / A-B 判定，避免把刚点的句子又跳回去。
    if (this._seeking) {
      if (this.curWord !== -1) { this.curWord = -1; this.h.onWord && this.h.onWord(-1, null); }
      return;
    }
    if (this.h.onTime) this.h.onTime(t, d);

    var i = -1;
    var segs = this.segments;
    for (var k = 0; k < segs.length; k++) {
      if (segs[k].start <= t) i = k; else break;
    }
    if (i !== this.cur) {
      this.cur = i; this.curWord = -1;
      if (i !== this._loopExhausted) this._loopExhausted = -1;
      this.h.onSegment && this.h.onSegment(i, segs[i] || null);
      if (i >= 0) this.updateMetadata();
      this.h.onWord && this.h.onWord(-1, null);
    }
    // 词级：有 words[] 用精确值，无则 core.js 已按词长插值，始终可用
    var seg = segs[i], wi = -1, word = null;
    if (seg && seg.words && seg.words.length && C.state().settings.wordHighlight !== false) {
      var off = Number(C.state().settings.wordOffset) || 0;
      for (var w = 0; w < seg.words.length; w++) {
        if (seg.words[w].start + off <= t) wi = w; else break;
      }
      if (wi >= 0) word = seg.words[wi];
    }
    if (wi !== this.curWord) { this.curWord = wi; this.h.onWord && this.h.onWord(wi, word); }

    // 句停优先于普通循环；A-B 复读需要连续走完整个区间
    if (Date.now() - this._seekGuard > 140 && i >= 0 && !a.paused) {
      var end = this.segEnd(i);
      // 点句试听：只播这一句，播完即停；不影响主播放按钮的连续播放。
      if (this.oneShotEnd > 0 && t >= this.oneShotEnd - 0.04) {
        this.oneShotEnd = -1;
        this._pausing = true;
        this.pause();
        this._pausing = false;
        this.h.onOneShotEnd && this.h.onOneShotEnd(i, end);
        return;
      }
      if (this.pauseEach && this.loop !== 'ab' && this.loop !== 'chapter') {
        if (t >= end - 0.04) {
          this._pausing = true;
          var next = i + 1;
          var target = next < segs.length ? segs[next].start : end;
          this.pause();
          this.seekTo(target);
          this.cur = -1;
          this._pausing = false;
          this.h.onPauseEach && this.h.onPauseEach(i, next);
          return;
        }
      } else if (this.loop === 'sentence' && i !== this._loopExhausted) {
        if (t >= end) {
          this.loopDone++;
          if (this.loopCount > 0 && this.loopDone >= this.loopCount) {
            this._loopExhausted = i; this.loopDone = 0;
            this.h.onLoopDone && this.h.onLoopDone(i);
          } else {
            this.seekTo(this.segStart(i));
            this.h.onLoopTick && this.h.onLoopTick(i, this.loopDone, this.loopCount);
            return;
          }
        }
      } else if (this.loop === 'chapter' && this.chapters.length) {
        var chapter = this.chapterAt(i);
        // chapters 来自 core.buildChapters：{start, end} 为半开句索引，end 不含。
        if (chapter && t >= this.segEnd(chapter.end - 1) - 0.04) {
          this._chapterDone++;
          if (this.loopCount > 0 && this._chapterDone >= this.loopCount) {
            var index = this.chapters.indexOf(chapter);
            var next = index + 1 >= this.chapters.length ? 0 : index + 1;
            var nextSeg = this.chapters[next].start;
            this.cur = nextSeg;
            this._chapterDone = 0;
            this.h.onSegment && this.h.onSegment(nextSeg, this.segments[nextSeg]);
            this.updateMetadata();
            this.h.onNavigate && this.h.onNavigate(nextSeg);
            this.seekTo(this.segments[nextSeg].start);
          } else {
            this.seekTo(this.segStart(chapter.start));
          }
          return;
        }
      } else if (this.loop === 'ab' && t >= this.segEnd(this.loopB)) {
        this.seekTo(this.segStart(this.loopA)); return;
      }
    }
    if (Date.now() - this._posTick > 900) this.pushPosition(false);
  };

  LPlayer.prototype.onEnded = function () {
    var self = this;
    var proceed = this.h.onEnded && this.h.onEnded();
    if (proceed === false) return;
    if (this.loop === 'all') {
      var atStart = Math.abs(this.currentTime()) <= 0.01;
      var seeked = this.seekTo(0);
      // 已在起点时无需等待 seeked；否则等落位后再从头播放。
      if (atStart) this.play();
      else Promise.resolve(seeked).then(function () { self.play(); });
    } else {
      this.h.onState && this.h.onState(false);
    }
  };

  LPlayer.prototype.segStart = function (i) { return this.segments[i] ? this.segments[i].start : 0; };
  LPlayer.prototype.segEnd = function (i) {
    var s = this.segments[i];
    if (!s) return 0;
    if (i + 1 < this.segments.length) return this.segments[i + 1].start - 0.02;
    return Math.min(s.start + 4, (this.media.duration || 1e9) - 0.02);
  };

  /* 句子级导航：界面 / 键盘 / 锁屏媒体键 共用此函数 */
  LPlayer.prototype.goSentence = function (delta) {
    if (!this.segments.length) return;
    var base = this.cur < 0 ? 0 : this.cur;
    var i = clamp(base + delta, 0, this.segments.length - 1);
    this.exitABIfOutside(this.segments[i].start);
    // 先落实句状态，再写 currentTime；seek 期间的 timeupdate 由 _seeking 冻结。
    this.cur = i;
    this.loopDone = 0; this._loopExhausted = -1;
    this.h.onSegment && this.h.onSegment(i, this.segments[i]);
    this.updateMetadata();
    this.h.onNavigate && this.h.onNavigate(i);
    this.seekTo(this.segments[i].start);
  };

  LPlayer.prototype.setChapters = function (chapters) {
    this.chapters = Array.isArray(chapters) ? chapters : [];
    this._chapterDone = 0;
  };

  LPlayer.prototype.chapterAt = function (i) {
    for (var k = 0; k < this.chapters.length; k++) {
      var c = this.chapters[k];
      if (i >= c.start && i < c.end) return c;
    }
    return null;
  };

  /* 章节导航：首尾回绕，和 Android 章节循环保持一致。 */
  LPlayer.prototype.goChapter = function (delta) {
    if (!this.chapters.length || !this.segments.length) return false;
    var current = this.chapterAt(this.cur < 0 ? 0 : this.cur);
    var index = current ? this.chapters.indexOf(current) : 0;
    var target = index + delta;
    if (target < 0) target = this.chapters.length - 1;
    if (target >= this.chapters.length) target = 0;
    var seg = this.chapters[target].start;
    this.cur = seg;
    this._chapterDone = 0;
    this.loopDone = 0; this._loopExhausted = -1;
    this.h.onSegment && this.h.onSegment(seg, this.segments[seg]);
    this.updateMetadata();
    this.h.onNavigate && this.h.onNavigate(seg);
    this.seekTo(this.segments[seg].start);
    return true;
  };

  /* 上一句 / 下一句按钮与媒体键共用的路由：章节循环下切章。 */
  LPlayer.prototype.skipByNav = function (delta) {
    if (this.loop === 'chapter' && this.goChapter(delta)) return;
    this.goSentence(delta);
  };

  LPlayer.prototype.exitABIfOutside = function (t) {
    var range = this.abRange();
    if (!range) return false;
    if (t >= range.start && t < range.end) return false;
    this.setLoop('off');
    return true;
  };

  LPlayer.prototype.abRange = function () {
    if (this.loop !== 'ab' || !this.segments[this.loopA] || !this.segments[this.loopB]) return null;
    return { start: this.segStart(this.loopA), end: this.segEnd(this.loopB) };
  };

  /* 字幕轨热切换：只换时间轴，媒体 src / currentTime / 播放状态全部保持不变 */
  LPlayer.prototype.setSubtitleTrack = function (index) {
    var self = this;
    if (!this.unit) return Promise.resolve(false);
    var token = ++this._subToken;
    var course = this.course, unit = this.unit, tracks = this.subTracks;
    return this.resolveSubtitle(index).then(function (segs) {
      if (token !== self._subToken || course !== self.course || unit !== self.unit || tracks !== self.subTracks) return false;
      self.subIndex = index;
      self.segments = segs || [];
      self.cur = -1; self.curWord = -1;
      var tr = self.unit.tracks[self.unit.trackIndex || 0] || self.unit.tracks[0];
      var activeSub = self.subTracks[self.subIndex] || {};
      self.h.onReady && self.h.onReady({
        segments: self.segments, content: self.unit.resolvedContent, track: tr,
        tracks: self.unit.tracks, trackIndex: self.unit.trackIndex || 0,
        subTracks: self.subTracks, subIndex: self.subIndex,
        segmentation: activeSub.segmentation || null, mediaKind: self.kind
      });
      var t = self.media.currentTime, i = -1;
      for (var k = 0; k < self.segments.length; k++) {
        if (self.segments[k].start <= t) i = k; else break;
      }
      self.cur = i;
      self.h.onSegment && self.h.onSegment(i, self.segments[i] || null);
      self.updateMetadata();
      return true;
    });
  };

  /* 写 currentTime 后等 seeked 才 resolve；已在目标附近则立即 resolve。
     seek 未落位期间 _seeking=true，tick() 不会用旧位置覆盖句状态或触发循环。 */
  LPlayer.prototype.seekTo = function (t, userInitiated) {
    var self = this, a = this.media;
    if (!a) return Promise.resolve(false);
    t = Math.max(0, Math.min(t, isFinite(a.duration) ? Math.max(0, a.duration - 0.25) : t));
    var current = 0;
    try { current = Number(a.currentTime) || 0; } catch (e) {}
    var alreadyThere = Math.abs(current - t) <= 0.01;   // 10ms 内视为无需 seek
    if (userInitiated) this.exitABIfOutside(t);
    this.oneShotEnd = -1;               // 新 seek 取消上一次点句试听的停止点
    this._seekGuard = Date.now();
    try { a.currentTime = t; } catch (e) {}
    this.pushPosition(true);
    if (alreadyThere) return Promise.resolve(true);

    var token = ++this._seekToken;
    this._seeking = true;
    return new Promise(function (resolve) {
      var settled = false, timer = null;
      function settle(landed) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        a.removeEventListener('seeked', onSeeked);
        // 被更新的 seek 取代时，不替新 seek 清标志；但本 Promise 仍要 resolve。
        if (self._seekToken === token) self._seeking = false;
        resolve(!!landed);
      }
      function onSeeked() { settle(true); }
      timer = setTimeout(function () { settle(false); }, 2000);
      a.addEventListener('seeked', onSeeked);
    });
  };
  LPlayer.prototype.play = function () {
    var a = this.media, self = this;
    if (!a) return Promise.resolve();
    if (this.pauseEach) this._pausing = false;
    return a.play().catch(function (e) {
      self.h.onError && self.h.onError('播放失败：' + (e.message || '浏览器拒绝了播放请求'));
    });
  };
  LPlayer.prototype.pause = function () { if (this.media) { this._pausing = true; this.media.pause(); } };
  LPlayer.prototype.toggle = function () {
    if (!this.media) return;
    if (this.media.paused) { this.oneShotEnd = -1; this.play(); }
    else this.pause();
  };
  LPlayer.prototype.isPlaying = function () { return !!this.media && !this.media.paused; };
  LPlayer.prototype.currentTime = function () { return this.media ? this.media.currentTime : 0; };
  LPlayer.prototype.duration = function () { return this.media ? (this.media.duration || 0) : 0; };

  LPlayer.prototype.setRate = function (r) {
    this.rate = r;
    if (this.audioEl) this.audioEl.playbackRate = r;
    if (this.videoEl) this.videoEl.playbackRate = r;
    this.pushPosition(true);
  };
  LPlayer.prototype.setLoop = function (mode, a, b) {
    var previous = this.loop;
    this.loop = mode || 'off';
    if (typeof a === 'number') this.loopA = a;
    if (typeof b === 'number') this.loopB = b;
    this.loopDone = 0; this._loopExhausted = -1; this._chapterDone = 0;
    if (previous !== this.loop) this.h.onLoopChange && this.h.onLoopChange(this.loop, previous);
  };
  /* 循环次数：0 = 无限；>1 时当前句播满次数后自动往后走 */
  LPlayer.prototype.setLoopCount = function (n) {
    this.loopCount = Math.max(0, Math.round(Number(n) || 0));
    this.loopDone = 0; this._loopExhausted = -1; this._chapterDone = 0;
  };
  LPlayer.prototype.setPauseEach = function (on) {
    this.pauseEach = !!on;
    this._pausing = false;
  };

  /* ---------- Media Session：把「上一首/下一首」映射为「上一句/下一句」 ---------- */
  LPlayer.prototype.bindMediaSession = function () {
    if (!('mediaSession' in navigator)) return;
    var ms = navigator.mediaSession, self = this;
    function set(action, fn) {
      try { ms.setActionHandler(action, fn); } catch (e) { /* 平台不支持该 action */ }
    }
    set('play', function () { self.play(); });
    set('pause', function () { self.pause(); });
    set('previoustrack', function () { if (C.state().settings.mediaKeyNav !== false) self.skipByNav(-1); });
    set('nexttrack', function () { if (C.state().settings.mediaKeyNav !== false) self.skipByNav(1); });
    set('seekbackward', function (d) {
      var off = (d && d.seekOffset) || 5;
      self.seekTo(self.currentTime() - off, true);
    });
    set('seekforward', function (d) {
      var off = (d && d.seekOffset) || 5;
      self.seekTo(self.currentTime() + off, true);
    });
    set('seekto', function (d) { if (d && typeof d.seekTime === 'number') self.seekTo(d.seekTime, true); });
    set('stop', function () { self.pause(); self.seekTo(0, true); });
  };

  LPlayer.prototype.updateMetadata = function () {
    if (!('mediaSession' in navigator) || typeof MediaMetadata === 'undefined') return;
    var seg = this.segments[this.cur] || this.segments[0];
    if (!seg) return;
    var title = (seg.en || '').trim();
    if (title.length > 64) title = title.slice(0, 61) + '...';
    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: title || (this.course ? this.course.title : '英语学习'),
        artist: this.course ? this.course.title : '英语学习',
        album: this.unit ? (this.unit.lessonLabel || this.unit.title) : ''
      });
    } catch (e) {}
  };
  LPlayer.prototype.syncPlaybackState = function () {
    if (!('mediaSession' in navigator)) return;
    try { navigator.mediaSession.playbackState = this.media.paused ? 'paused' : 'playing'; } catch (e) {}
  };
  LPlayer.prototype.pushPosition = function (force) {
    if (!('mediaSession' in navigator) || !navigator.mediaSession.setPositionState) return;
    if (!force && Date.now() - this._posTick < 900) return;
    this._posTick = Date.now();
    var d = this.media && this.media.duration;
    if (!isFinite(d) || d <= 0) return;
    try {
      navigator.mediaSession.setPositionState({
        duration: d, position: Math.min(this.media.currentTime, d), playbackRate: this.rate
      });
    } catch (e) {}
  };

  /* ---------- 输出段：独立录音通道 + 回声跟读（只回放，不打分、不上传） ---------- */
  LPlayer.prototype.recordStart = function () {
    var self = this;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === 'undefined') {
      return Promise.reject(new Error('浏览器不支持录音，或不在 localhost / HTTPS 环境'));
    }
    return navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var opts = {};
      if (MediaRecorder.isTypeSupported) {
        ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg'].some(function (m) {
          if (MediaRecorder.isTypeSupported(m)) { opts.mimeType = m; return true; }
          return false;
        });
      }
      self._stream = stream; self._chunks = [];
      var rec = new MediaRecorder(stream, opts);
      self._rec = rec;
      rec.ondataavailable = function (e) { if (e.data && e.data.size) self._chunks.push(e.data); };
      self._recDone = new Promise(function (resolve) {
        rec.onstop = function () {
          var type = rec.mimeType || (self._chunks[0] && self._chunks[0].type) || 'audio/webm';
          resolve(self._chunks.length ? new Blob(self._chunks, { type: type }) : null);
        };
      });
      rec.start();
      return true;
    });
  };

  LPlayer.prototype.recordStop = function () {
    var self = this;
    if (!this._rec) return Promise.resolve(null);
    try { if (this._rec.state !== 'inactive') this._rec.stop(); } catch (e) {}
    var done = this._recDone || Promise.resolve(null);
    return done.then(function (blob) {
      if (self._stream) {
        self._stream.getTracks().forEach(function (t) { try { t.stop(); } catch (e) {} });
        self._stream = null;
      }
      self._rec = null; self._recDone = null; self._chunks = [];
      return blob;
    });
  };

  LPlayer.prototype.isRecording = function () { return !!this._rec && this._rec.state === 'recording'; };

  /* 录音回放走独立的 Audio 实例，完全不碰主播放器 */
  LPlayer.prototype.playBlob = function (url) {
    if (!url) return Promise.resolve(false);
    if (this._echo) { try { this._echo.pause(); } catch (e) {} }
    var a = new Audio();
    a.src = url; a.playbackRate = this.rate;
    this._echo = a;
    return a.play().then(function () { return true; }).catch(function () { return false; });
  };

  /* 播放 [from, to] 一次；结束后可接一段录音回放（回声对比）。循环设置会自动还原 */
  LPlayer.prototype.playRange = function (from, to, echoUrl, onEnd) {
    var self = this, a = this.media, oldLoop = this.loop, done = false, timer;
    if (!a) return Promise.resolve(false);
    if (this._rangeCancel) this._rangeCancel();
    var token = ++this._rangeToken;
    this.loop = 'off';
    function cleanup() {
      done = true; clearTimeout(timer);
      a.removeEventListener('timeupdate', onTick);
      // 过期区间不能停掉后来启动的复读
      if (self._rangeToken === token) {
        if (a === self.media) a.pause();
        self._rangeFinish = null; self._rangeCancel = null;
        self.loop = oldLoop;
      }
    }
    function finish() {
      if (done || token !== self._rangeToken) return;
      cleanup();
      self.h.onRangeEnd && self.h.onRangeEnd();
      if (typeof onEnd === 'function') onEnd();
      if (echoUrl) self.playBlob(echoUrl);
    }
    function cancel() { if (!done) cleanup(); }
    function onTick() { if (a.currentTime >= to - 0.03) finish(); }
    this._rangeFinish = finish; this._rangeCancel = cancel;
    // 必须等 seek 落位后再挂 onTick / 开播，否则旧位置会先触发终点判定。
    return Promise.resolve(this.seekTo(from)).then(function () {
      if (done || token !== self._rangeToken || a !== self.media) return false;
      a.addEventListener('timeupdate', onTick);
      timer = setTimeout(finish, Math.max(1500, (to - from) / self.rate * 1000 + 3000));
      return Promise.resolve(a.play()).then(function () { return true; }, function () {
        finish();
        return false;
      });
    });
  };

  LPlayer.prototype.destroy = function () {
    try { this.pause(); } catch (e) {}
    if (this._echo) { try { this._echo.pause(); } catch (e) {} }
  };

  global.LPlayer = LPlayer;
})(window);
