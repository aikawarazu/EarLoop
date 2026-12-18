/* sync.js — 资源同步客户端：连自建同步服务器，按「系列 → 期」拉取每一期的媒体与字幕。
   三件事：
   1) 目录同步：/api/library 拿到系列与期清单（含 revision，用于判断哪些期变了）
   2) 按期懒加载：/api/episode/{series}/{ep}，命中 IndexedDB 就先离线可用，再后台刷新
   3) 离线化：把媒体 Blob 存进 IndexedDB，URL 改写成 idb:，断网也能播

   服务端契约（Lingua Hub，backend/hub/http.py）：
     GET /api/library                      → { revision, series: [...] }
     GET /api/series/{id}                  → 课程包（units 为轻量元信息）
     GET /api/episode/{id}/{ep}            → 单期完整数据（媒体 URL + 字幕段 + 重点词）
     GET /api/sync?since={revision}        → { revision, changed: [系列id] } */
(function (global) {
  'use strict';
  var C = global.LCore;
  var S = { inflight: {}, lastError: '' };

  function base() {
    var s = C.state();
    return String((s.sync && s.sync.base) || (s.settings && s.settings.syncBase) || '').replace(/\/+$/, '');
  }

  function setBase(url) {
    var b = String(url || '').trim().replace(/\/+$/, '');
    var s = C.state();
    s.sync.base = b;
    s.settings.syncBase = b;
    C.save();
    return b;
  }

  /* ---------- 部署 profile：资源面 / 个人面分离 ----------
     base() 始终指个人数据权威（NAS 上的 Hub）。
     resourceBase() 指公开资源站；未配置时回落到 base()，保持旧部署行为不变。 */
  function resourceBase() {
    var s = C.state();
    return String((s.sync && s.sync.resourceBase) || base() || '').replace(/\/+$/, '');
  }

  function runtimeConfig() {
    var s = C.state();
    return {
      profile: (s.sync && s.sync.profile) || 'dev',
      resourceBase: resourceBase(),
      personalBase: base(),
      storageBackend: (s.sync && s.sync.storageBackend) || '',
      features: (s.sync && s.sync.features) || {}
    };
  }

  function loadRuntimeConfig(url) {
    var root = String(url || base() || '').replace(/\/+$/, '');
    var origin = (typeof location !== 'undefined' && /^https?:$/.test(location.protocol))
      ? String(location.origin || '').replace(/\/+$/, '') : '';
    if (!root) {
      if (!origin) return Promise.resolve(runtimeConfig());
      root = origin;
    }
    function probe(target) {
      return requestJSON(target + '/api/v1/health', { timeout: 6000 });
    }
    function adopt(h, usedRoot) {
      var s = C.state();
      var site = (h && h.site) || {};
      if (site.resourceBase) s.sync.resourceBase = String(site.resourceBase).replace(/\/+$/, '');
      s.sync.profile = (h && h.profile) || 'dev';
      s.sync.features = (h && h.features) || {};
      s.sync.storageBackend = String((h && h.storage && h.storage.backend) || '');
      // 页面由 Hub 托管（/web/）但默认 base 仍是 langsync.local 且不可达时，
      // 回退同源 Hub 并把 base 校正过去，避免经 127.0.0.1 / 局域网 IP 打开时
      // 拿不到 storage.backend、退化成旧接口。
      if (usedRoot && origin && usedRoot === origin && root !== origin
          && (!base() || /langsync\.local/i.test(base()))) {
        setBase(origin);
      }
      if (typeof C.save === 'function') C.save();
      return runtimeConfig();
    }
    var p = probe(root);
    var canFallback = !url && origin && origin !== root
      && (!root || /langsync\.local/i.test(root));
    if (canFallback) {
      p = p.catch(function () {
        return probe(origin).then(function (h) {
          return { health: h, usedRoot: origin };
        });
      });
    }
    return p.then(function (res) {
      if (res && res.health) return adopt(res.health, res.usedRoot);
      return adopt(res, root);
    }).catch(function () { return runtimeConfig(); });
  }

  /* 有 OSS 时走「catalog 指针 → 直取 OSS entry/units」；无 OSS 保持旧的后端接口 */
  function usingCatalog() {
    var s = C.state();
    return String((s.sync && s.sync.storageBackend) || '').toLowerCase() === 'oss';
  }

  function apiUrl(path) {
    var b = base();
    if (!b) return '';
    return b + (path.charAt(0) === '/' ? path : '/' + path);
  }

  function requestJSON(url, opts) {
    if (!url) return Promise.reject(new Error('还没有配置同步服务器地址'));
    var o = opts || {};
    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctrl) ctrl.abort(); }, o.timeout || 15000);
    return fetch(url, {
      credentials: 'same-origin',
      cache: 'no-store',
      signal: ctrl ? ctrl.signal : undefined,
      headers: { 'Accept': 'application/json' }
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status + ' · ' + url);
      return r.json();
    }).finally(function () { clearTimeout(timer); });
  }

  function fetchBlobWithProgress(url, onProgress) {
    return fetch(url, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      var total = Number(r.headers.get('content-length')) || 0;
      if (!r.body || !r.body.getReader || !total) {
        return r.blob().then(function (b) {
          onProgress && onProgress(1, b.size, b.size);
          return b;
        });
      }
      var reader = r.body.getReader();
      var chunks = [], received = 0;
      return new Promise(function (resolve, reject) {
        function pump() {
          reader.read().then(function (res) {
            if (res.done) {
              onProgress && onProgress(1, received, received);
              resolve(new Blob(chunks, { type: r.headers.get('content-type') || '' }));
              return;
            }
            chunks.push(res.value);
            received += res.value.length;
            onProgress && onProgress(total ? received / total : 0, received, total);
            pump();
          }).catch(reject);
        }
        pump();
      });
    });
  }

  /* ---------- 目录同步 ---------- */
  function catalogPayload(opts, root) {
    var url = root
      ? String(root).replace(/\/+$/, '') + '/api/v1/catalog'
      : apiUrl('/api/v1/catalog');
    return requestJSON(url, opts).then(function (cat) {
      return {
        revision: (cat && cat.revision) || '',
        title: '课程目录',
        series: (cat && cat.series) || []
      };
    });
  }

  function pullLibrary(opts) {
    if (!base()) return Promise.reject(new Error('还没有配置同步服务器地址'));
    var p = usingCatalog()
      ? catalogPayload(opts, base()).then(function (cat) {
          return {
            revision: cat.revision,
            title: 'Lingua 资源中心',
            series: cat.series.map(function (s) {
              return {
                id: s.seriesId, title: s.title, subtitle: s.subtitle || '',
                mediaKind: s.mediaKind || 'audio', delivery: 'local',
                episodeCount: s.episodeCount || 0, units: s.episodeCount || 0,
                revision: s.rev || '', rev: s.rev || '',
                updatedAt: s.updatedAt || '', license: s.license || '',
                entryUrl: s.entryUrl || ''
              };
            })
          };
        })
      : requestJSON(apiUrl('/api/library'), opts);
    return p.then(function (lib) {
      var s = C.state();
      s.sync.revision = lib.revision || '';
      s.sync.lastSync = Date.now();
      s.sync.libraryTitle = lib.title || '';
      C.save();
      return lib;
    });
  }

  function checkUpdates() {
    var since = (C.state().sync && C.state().sync.revision) || '';
    if (usingCatalog()) {
      return catalogPayload(null, base()).then(function (cat) {
        if (since && since === cat.revision) {
          return { revision: cat.revision, changed: [], full: false };
        }
        return {
          revision: cat.revision,
          changed: cat.series.map(function (s) { return s.seriesId; }),
          full: true
        };
      });
    }
    return requestJSON(apiUrl('/api/sync?since=' + encodeURIComponent(since))).then(function (r) {
      return { revision: r.revision || '', changed: r.changed || [], full: !!r.full };
    });
  }

  /* ---------- 系列 → 课程 ---------- */
  function normalizeSeries(pkg, b) {
    // /api/series 里的 media/xxx、subtitles/xxx 与课程包一样，
    // 都挂在 /library/<seriesId>/ 下；不能按站点根解析。
    var root = b || (base() + '/library/' + encodeURIComponent(pkg.id) + '/');
    if (root.charAt(root.length - 1) !== '/') root += '/';
    var course = C.normalizePackage(pkg, root);
    course.origin = 'sync';
    course.id = pkg.id;
    course.syncBase = root;
    course.units.forEach(function (u) {
      u.lazy = u.lazy !== false && !(u.subtitleDefs && u.subtitleDefs.length);
    });
    return course;
  }

  /* OSS catalog 模式的单元别名迁移：本地进度键是 cid::uid，改名后保留进度 */
  function applyUnitAliases(courseId, aliases) {
    if (!aliases || typeof aliases !== 'object') return;
    var s = C.state();
    var units = s.units || {};
    var changed = false;
    Object.keys(units).forEach(function (key) {
      var parts = String(key).split('::');
      if (parts.length !== 2 || parts[0] !== courseId) return;
      var nu = aliases[parts[1]];
      if (!nu || nu === parts[1]) return;
      var nk = courseId + '::' + nu;
      var old = units[key] || {};
      var cur = units[nk];
      if (cur) {
        if (old.done) cur.done = true;
        if (Number(old.pos || 0) > 0 && (Number(old.lastAt) || 0) >= (Number(cur.lastAt) || 0)) {
          cur.pos = old.pos; cur.lastAt = old.lastAt;
        }
        if (old.seg != null) cur.seg = old.seg;
        if (old.doneAt && (!cur.doneAt || old.doneAt < cur.doneAt)) cur.doneAt = old.doneAt;
      } else {
        units[nk] = old;
      }
      delete units[key];
      changed = true;
    });
    if (changed) C.save();
  }

  function catalogFetch(root, opts) {
    var url = (root ? String(root).replace(/\/+$/, '') : base()) + '/api/v1/catalog';
    return requestJSON(url, opts);
  }

  function normalizeCatalogEntry(entry, pointer) {
    var pkg = Object.assign({}, entry);
    pkg.id = pkg.seriesId || pkg.id || (pointer && pointer.seriesId) || '';
    pkg.title = pkg.title || (pointer && pointer.title) || pkg.id;
    pkg.units = entry.units || [];
    var entryUrl = entry.entryUrl || (pointer && pointer.entryUrl) || '';
    pkg.id = pkg.seriesId || pkg.id;
    var root = entryUrl ? entryUrl.replace(/[^/]*$/, '') : (base() + '/');
    var course = C.normalizePackage(pkg, root);
    course.origin = 'sync';
    course.id = pkg.id;
    course.syncBase = root;
    course.entryUrl = entryUrl;
    course.releaseId = entry.releaseId || (pointer && pointer.releaseId) || '';
    course.revision = entry.rev || (pointer && pointer.rev) || '';
    course.units.forEach(function (u) {
      u.lazy = u.lazy !== false && !(u.subtitleDefs && u.subtitleDefs.length);
    });
    return { pkg: pkg, course: course };
  }

  /* 把系列清单落成本地课程（不会自动下载媒体）
     opts.base：显式指定 Hub（添加课程流程使用，避免页面由 Hub 托管时
     仍去打默认的 langsync.local）。
     有 OSS 时：拿 catalog 指针 → 直接去 OSS 取 entry.json；没 OSS 保持旧接口。 */
  function importSeries(seriesOrId, opts) {
    var o = opts || {};
    var root = String(o.base || '').replace(/\/+$/, '');
    if (usingCatalog()) {
      var sid = typeof seriesOrId === 'string'
        ? seriesOrId
        : (seriesOrId && (seriesOrId.seriesId || seriesOrId.id)) || '';
      if (!sid) return Promise.reject(new Error('系列缺少 id'));
      return catalogFetch(root, o).then(function (cat) {
        var pointer = ((cat && cat.series) || []).filter(function (s) {
          return s.seriesId === sid;
        })[0];
        if (!pointer || !pointer.entryUrl) throw new Error('课程尚未发布到 OSS：' + sid);
        return requestJSON(pointer.entryUrl, o).then(function (entry) {
          applyUnitAliases(sid, entry.unitAliases || pointer.unitAliases || {});
          var built = normalizeCatalogEntry(entry, pointer);
          var course = built.course;
          return C.saveCourse(course.id, {
            pkg: built.pkg, base: course.syncBase, origin: 'sync',
            seriesId: course.id, revision: course.revision || '',
            releaseId: course.releaseId || ''
          }).then(function () { return course; });
        });
      });
    }
    var p = typeof seriesOrId === 'string'
      ? requestJSON(root
        ? root + '/api/series/' + encodeURIComponent(seriesOrId)
        : apiUrl('/api/series/' + encodeURIComponent(seriesOrId)))
      : Promise.resolve(seriesOrId);
    return p.then(function (pkg) {
      if (!pkg || !pkg.id) throw new Error('系列数据缺少 id');
      var mediaBase = root ? root + '/library/' + encodeURIComponent(pkg.id) + '/' : '';
      var course = normalizeSeries(pkg, mediaBase || undefined);
      return C.saveCourse(course.id, {
        pkg: pkg, base: course.syncBase, origin: 'sync',
        seriesId: course.id, revision: pkg.revision || ''
      }).then(function () { return course; });
    });
  }

  /* ---------- 单期加载 ---------- */
  function episodeUrl(seriesId, epId) {
    return apiUrl('/api/episode/' + encodeURIComponent(seriesId) + '/' + encodeURIComponent(epId));
  }

  function mergeEpisode(course, unit, ep) {
    if (!ep) return unit;
    var baseUrl = (course && (course.syncBase || course.base)) || base() + '/';
    var norm = C.normalizePackage({
      id: (course && course.id) || ep.seriesId || '',
      title: (course && course.title) || '',
      mediaKind: ep.mediaKind,
      units: [{
        id: ep.id || unit.id,
        index: ep.index || unit.index,
        title: ep.title || unit.title,
        lessonLabel: ep.lessonLabel || unit.lessonLabel,
        mediaKind: ep.mediaKind || unit.mediaKind,
        poster: ep.poster || unit.poster,
        duration: ep.duration || unit.duration,
        audio: ep.audio || (ep.media ? [{ url: ep.media.src, label: ep.media.label || '原声', kind: ep.mediaKind, poster: ep.poster }] : []),
        subtitles: ep.subtitles || [],
        content: ep.content || null,
        contentRef: ep.contentRef || '',
        entry: ep.entry || '',
        vocabulary: ep.vocabulary || [],
        summary: ep.summary || unit.summary,
        methods: ep.methods || unit.methods
      }]
    }, baseUrl);
    var nu = norm.units[0];
    if (!nu) return unit;
    /* 已离线化的媒体：episode 里的网络地址会把 idb: 引用冲掉，
       于是刚缓存好的一期在断网刷新后又变回一个 404 的 http 地址。
       这里按轨道顺序把本地 idb: 引用（以及缓存的源地址）保留下来。 */
    var previous = unit.tracks || [];
    var merged = nu.tracks.length ? nu.tracks : unit.tracks;
    merged.forEach(function (tr, i) {
      var old = previous[i];
      if (!old || String(old.url || '').indexOf('idb:') !== 0) return;
      if (old.srcUrl && old.srcUrl !== tr.url) return;   // 源地址变了：旧 Blob 不再代表这一期
      tr.url = old.url;
      tr.cached = true;
      tr.srcUrl = old.srcUrl || '';
      if (old.size) tr.size = old.size;
    });
    /* 就地替换字段，保持 App 持有的 unit 引用不变 */
    unit.tracks = merged;
    unit.trackIndex = 0;
    unit.subtitleDefs = nu.subtitleDefs;
    unit.segments = null;
    unit._subTracks = null;
    unit.content = nu.content;
    unit.contentRef = nu.contentRef;
    unit.resolvedContent = null;
    unit.vocabulary = nu.vocabulary;
    unit.mediaKind = nu.mediaKind || unit.mediaKind;
    unit.lessonLabel = nu.lessonLabel || unit.lessonLabel;
    unit.poster = nu.poster || unit.poster;
    unit.duration = nu.duration || unit.duration;
    unit.summary = nu.summary || unit.summary;
    unit.methods = nu.methods || unit.methods;
    unit.entryUrl = nu.entryUrl || unit.entryUrl || ep.entry || '';
    unit.lazy = false;
    unit.rev = ep.rev || unit.rev;
    unit._ep = ep;
    return unit;
  }

  /* 先读本地缓存（离线可用），没有才走网络；网络失败时退回缓存 */
  function ensureEpisode(course, unit, opts) {
    var o = opts || {};
    var key = course.id + '::' + unit.id;
    if (S.inflight[key]) return S.inflight[key];
    var canNetwork = course.origin === 'sync' || course.origin === 'backend' || !!course.syncBase;
    var local = (o.force || !canNetwork) ? Promise.resolve(null) : C.getEpisode(course.id, unit.id);
    var p = local.then(function (rec) {
      if (rec && rec.episode) mergeEpisode(course, unit, rec.episode);
      if (!canNetwork) return unit;
      var entryOfUnit = unit.entryUrl || (unit.raw && unit.raw.entry)
        || (unit._ep && unit._ep.entry) || '';
      var target = entryOfUnit || episodeUrl(course.id, unit.id);
      return requestJSON(target, o).then(function (ep) {
        var freshRev = ep.rev || ep.revision || '';
        var cachedRev = rec && (rec.rev || (rec.episode && (rec.episode.rev || rec.episode.revision)) || '');
        // 管理台改过字幕 / 教材后 rev 会变：旧缓存必须失效，否则学习页永远看到旧内容。
        if (rec && rec.episode && freshRev && cachedRev === freshRev) return unit;
        mergeEpisode(course, unit, ep);
        return C.saveEpisode(course.id, unit.id, { episode: ep, rev: freshRev, at: Date.now() })
          .then(function () { return unit; });
      }).catch(function (err) {
        if (rec && rec.episode) { mergeEpisode(course, unit, rec.episode); return unit; }
        throw err;
      });
    });
    S.inflight[key] = p;
    p.then(function () { delete S.inflight[key]; }, function () { delete S.inflight[key]; });
    return p;
  }

  /* ---------- 离线化：媒体落 IndexedDB ---------- */
  function mediaKey(course, unit, url) {
    var name = String(url || '').split('#')[0].split('?')[0].split('/').pop() || 'media';
    return 'sync:' + course.id + '/' + unit.id + '/' + name;
  }

  function downloadMedia(course, unit, onProgress) {
    var tr = (unit.tracks || [])[unit.trackIndex || 0] || (unit.tracks || [])[0];
    if (!tr) return Promise.reject(new Error('这一期没有媒体'));
    if (tr.url.indexOf('idb:') === 0) return Promise.resolve(tr.url);
    var url = C.abs(tr.url, course.syncBase || course.base || base() + '/');
    var key = mediaKey(course, unit, url);
    return fetchBlobWithProgress(url, onProgress).then(function (blob) {
      return C.saveMedia(key, blob).then(function () {
        tr.url = 'idb:' + key;
        tr.cached = true;
        tr.srcUrl = url;      // 记住原始网络地址，episode 合并时才知道 Blob 是否还对应这一期
        tr.size = blob.size;
        unit.tracks[unit.trackIndex || 0] = tr;
        return 'idb:' + key;
      });
    });
  }

  function downloadEpisode(course, unit, onProgress) {
    var steps = 2, done = 0;
    function tick(label) {
      done++;
      onProgress && onProgress({ phase: label, ratio: done / steps });
    }
    return ensureEpisode(course, unit, { force: true })
      .then(function () { tick('字幕'); return downloadMedia(course, unit, function (r) {
        onProgress && onProgress({ phase: '媒体', ratio: (1 + r) / steps });
      }); })
      .then(function () { tick('完成'); return persistCourse(course); });
  }

  function downloadSeries(course, onProgress) {
    var list = (course.units || []).slice();
    var i = 0, succeeded = 0, errors = [];
    function next() {
      if (i >= list.length) return Promise.resolve({ total: list.length, succeeded: succeeded, failed: errors.length, errors: errors });
      var u = list[i];
      var n = i;
      i++;
      return ensureEpisode(course, u, { force: false }).then(function () {
        return downloadMedia(course, u, function (r) {
          onProgress && onProgress({ index: n + 1, total: list.length, unit: u, ratio: r });
        });
      }).then(function () {
        succeeded++;
      }).catch(function (e) {
        errors.push({ index: n + 1, unit: u, message: e.message || String(e) });
        onProgress && onProgress({ index: n + 1, total: list.length, unit: u, error: e.message });
      }).then(next);
    }
    return next().then(function (result) {
      return persistCourse(course).then(function () { return result; });
    });
  }

  function subtitlePack(st) {
    return {
      id: st.id || '', label: st.label, segments: st.segments || null,
      lrc: st.lrc || '', audioIndex: st.audioIndex,
      version: st.version || '', sha256: st.sha256 || '',
      segmentation: st.segmentation || null
    };
  }

  function persistCourse(course) {
    var hasSubtitles = (course.units || []).some(function (u) {
      return !!(u.subtitleDefs && u.subtitleDefs.length);
    });
    var pkg = {
      schemaVersion: hasSubtitles ? 2 : 1, kind: 'lingua-series',
      id: course.id, title: course.title, subtitle: course.subtitle,
      mediaKind: course.mediaKind, cover: course.cover,
      delivery: course.delivery || '',
      source: course.source || null, groups: course.groups || [],
      revision: course.revision, updatedAt: course.updatedAt,
      methods: course.methods,
      units: (course.units || []).map(function (u) {
        return {
          id: u.id, index: u.index, title: u.title, lessonLabel: u.lessonLabel,
          mediaKind: u.mediaKind, poster: u.poster, duration: u.duration,
          summary: u.summary, methods: u.methods, rev: u.rev,
          entry: u.entryUrl || '',
          contentRef: u.contentRef || '',
          audio: (u.tracks || []).map(function (t, audioIndex) {
            return {
              url: t.url, label: t.label, kind: t.kind || u.mediaKind,
              srcUrl: t.srcUrl || '',
              poster: t.poster || u.poster, lrc: t.lrc || '',
              subtitles: (u.subtitleDefs || []).filter(function (st) {
                return st.audioIndex === audioIndex;
              }).map(subtitlePack)
            };
          }),
          subtitles: (u.subtitleDefs || []).filter(function (st) {
            return st.audioIndex == null || st.audioIndex < 0;
          }).map(subtitlePack),
          content: u.content || null,
          vocabulary: u.vocabulary || [],
          lazy: !!u.lazy
        };
      })
    };
    return C.saveCourse(course.id, {
      pkg: pkg, base: course.syncBase || base() + '/', origin: 'sync',
      seriesId: course.id, revision: course.revision || '',
      releaseId: course.releaseId || ''
    });
  }

  function clearCache(seriesId) {
    return C.listEpisodeKeys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return !seriesId || k.indexOf(seriesId + '::') === 0; })
        .map(function (k) {
          var parts = k.split('::');
          return C.deleteEpisode(parts[0], parts.slice(1).join('::'));
        }));
    });
  }

  /* 探测服务器：/api/health */
  function ping(url) {
    var b = String(url || base()).replace(/\/+$/, '');
    if (!b) return Promise.reject(new Error('请填写服务器地址'));
    return requestJSON(b + '/api/health', { timeout: 6000 }).then(function (h) {
      if (h && h.storage && h.storage.backend) {
        var s = C.state();
        s.sync.storageBackend = String(h.storage.backend || '');
        if (typeof C.save === 'function') C.save();
      }
      return { ok: true, info: h, base: b };
    }).catch(function (e) {
      S.lastError = e.message;
      return { ok: false, error: e.message, base: b };
    });
  }

  /* ---------- 资源站课程列表 / 载入 ----------
     有 OSS：列表来自 catalog 指针，载入时直接去 OSS 取 entry.json；
     无 OSS：保留旧的 /api/courses → /api/course 接口。 */
  function listBackendCourses(opts) {
    var o = opts || {};
    var root = o.base ? String(o.base).replace(/\/+$/, '') : base();
    if (usingCatalog()) {
      return catalogFetch(root, o).then(function (cat) {
        return ((cat && cat.series) || []).map(function (s) {
          return {
            id: s.seriesId, title: s.title || s.seriesId,
            name: s.title || s.seriesId, rel: s.seriesId,
            kind: 'json', path: s.entryUrl || '',
            units: Number(s.episodeCount) || 0,
            subtitleUnits: typeof s.subtitleUnits === 'number' ? s.subtitleUnits : null,
            subtitlePacks: typeof s.subtitleUnits === 'number' ? s.subtitleUnits : null,
            size: typeof s.sizeBytes === 'number' ? s.sizeBytes : null,
            mediaKind: s.mediaKind || 'audio', delivery: 'local',
            rev: s.rev || '', updatedAt: s.updatedAt || '',
            displayPath: s.releaseId ? ('release ' + s.releaseId) : s.seriesId,
            catalog: true
          };
        });
      });
    }
    return requestJSON(root + '/api/courses', o).then(function (data) {
      return (data && data.courses) || [];
    });
  }

  function importBackendCourse(coursePath, opts) {
    var o = opts || {};
    var root = o.base ? String(o.base).replace(/\/+$/, '') : base();
    var isEntryUrl = /^https?:\/\//i.test(String(coursePath || ''));
    if (usingCatalog() || isEntryUrl) {
      if (!isEntryUrl) throw new Error('课程入口地址无效');
      return requestJSON(coursePath, o).then(function (entry) {
        if (!entry || !entry.seriesId || !Array.isArray(entry.units)) {
          throw new Error('课程入口 JSON 缺少 units');
        }
        applyUnitAliases(entry.seriesId, entry.unitAliases || {});
        var built = normalizeCatalogEntry(entry, null);
        var course = built.course;
        return C.saveCourse(course.id, {
          pkg: built.pkg, base: course.syncBase, origin: 'sync',
          seriesId: course.id, revision: course.revision || '',
          releaseId: course.releaseId || '', backendPath: coursePath
        }).then(function () { return course; });
      });
    }
    var url = root + '/api/course?path=' + encodeURIComponent(coursePath);
    return requestJSON(url, o).then(function (pkg) {
      if (!pkg || !pkg.id || !Array.isArray(pkg.units)) throw new Error('课程包缺少 units');
      // 后端课程包里的 media/xxx、subtitles/xxx、content/xxx 都是相对
      // /library/<seriesId>/ 的路径，直接挂在站点根下会 404（字幕永远为空）。
      var b = root + '/library/' + encodeURIComponent(pkg.id) + '/';
      var course = C.normalizePackage(pkg, b);
      course.origin = 'backend';
      course.backendPath = coursePath;
      course.syncBase = b;
      course.revision = pkg.revision || '';
      return C.saveCourse(course.id, {
        pkg: pkg, base: b, origin: 'backend',
        backendPath: coursePath, revision: pkg.revision || ''
      }).then(function () { return course; });
    });
  }

  /* ---------- 学习进度：与后端 progress.json 双向合并 ----------
     一次 push 即完成「上传 → 服务端合并 → 回写本地」，
     服务端是合并权威，网页只负责把自己的贡献（本设备时长/完成/收藏）交上去。 */
  var DEVICE_KEY = 'lingua.device';
  function progressDevice() {
    var id = '';
    try { id = localStorage.getItem(DEVICE_KEY) || ''; } catch (e) {}
    if (!id) {
      id = 'web-' + Math.random().toString(36).slice(2, 10);
      try { localStorage.setItem(DEVICE_KEY, id); } catch (e) {}
    }
    return id;
  }

  function buildProgressDoc() {
    var s = C.state(), did = progressDevice();
    var doc = { days: {}, units: {}, favorites: {}, playlists: {} };

    var days = (s.stats && s.stats.days) || {};
    Object.keys(days).forEach(function (date) {
      var sec = Number(days[date] && days[date].seconds) || 0;
      if (sec > 0) {
        doc.days[date] = {};
        doc.days[date][did] = Math.round(sec);
      }
    });

    var last = null;
    Object.keys(s.units || {}).forEach(function (key) {
      var u = s.units[key] || {};
      var parts = key.split('::');
      if (parts.length < 2) return;
      var item = {};
      if (u.done) item.done = true;
      if (Number(u.pos) > 0) {
        item.posMs = Math.round(Number(u.pos) * 1000);
        item.posAt = Number(u.lastAt) || 0;
        item.seg = Math.max(0, Math.round(Number(u.seg) || 0));
      }
      if (item.done || item.posMs) doc.units[parts[0] + '|' + parts[1]] = item;
      if (u.lastAt && (!last || Number(u.lastAt) > Number(last.at))) {
        last = {
          courseId: parts[0], unitId: parts[1],
          seg: Math.max(0, Math.round(Number(u.seg) || 0)),
          posMs: Math.max(0, Math.round(Number(u.pos) * 1000) || 0),
          at: Number(u.lastAt)
        };
      }
    });
    if (last) doc.last = last;

    (s.favorites || []).forEach(function (x) {
      doc.favorites[x.cid + '|' + x.uid + '|' + x.seg] = {
        cid: x.cid, uid: x.uid, seg: x.seg,
        title: x.title || '', en: x.en || '', zh: x.zh || '',
        at: Number(x.at) || 1, deletedAt: 0
      };
    });
    Object.keys(s.favDeleted || {}).forEach(function (key) {
      var p = key.split('::');
      if (p.length < 3) return;
      var dk = p[0] + '|' + p[1] + '|' + p[2];
      if (doc.favorites[dk]) return;
      doc.favorites[dk] = {
        cid: p[0], uid: p[1], seg: Number(p[2]),
        at: Number(s.favDeleted[key]) || 1,
        deletedAt: Number(s.favDeleted[key]) || 1
      };
    });

    (s.playlists || []).forEach(function (pl) {
      var refs = {};
      (pl.items || []).forEach(function (x) {
        refs[x.cid + '|' + x.uid + '|' + x.seg] = {
          cid: x.cid, uid: x.uid, seg: x.seg,
          title: x.title || '', en: x.en || '', zh: x.zh || '',
          at: Number(x.at) || 1, deletedAt: 0
        };
      });
      doc.playlists[pl.id] = {
        name: pl.title || '', at: Number(pl.updatedAt) || 1, deletedAt: 0, refs: refs
      };
    });
    Object.keys(s.playlistDeleted || {}).forEach(function (id) {
      if (doc.playlists[id]) return;
      doc.playlists[id] = {
        name: '', at: Number(s.playlistDeleted[id]) || 1,
        deletedAt: Number(s.playlistDeleted[id]) || 1, refs: {}
      };
    });
    Object.keys(s.playlistRefDeleted || {}).forEach(function (key) {
      var at = key.indexOf('@');
      if (at < 0) return;
      var pid = key.slice(0, at);
      var target = doc.playlists[pid];
      if (!target) return;
      var p = key.slice(at + 1).split('::');
      if (p.length < 3) return;
      var dk = p[0] + '|' + p[1] + '|' + p[2];
      if (target.refs[dk]) return;
      target.refs[dk] = {
        cid: p[0], uid: p[1], seg: Number(p[2]),
        at: Number(s.playlistRefDeleted[key]) || 1,
        deletedAt: Number(s.playlistRefDeleted[key]) || 1
      };
    });

    if (s.stats && s.stats.goal) {
      doc.settings = {
        goalMinutes: Number(s.stats.goal) || 15,
        at: Number(s.stats.goalAt) || 0
      };
    }

    /* 每日计划：与 Android 端同一份结构。服务端对参数组（units / removed）整体 LWW，
       done 取并集，skipped 逐条 LWW —— 撤销跳过也要能传回去，所以 on=false 的 key 要保留。 */
    if (s.plan) {
      var p = s.plan;
      doc.plan = {
        startDate: p.startDate,
        dailyNew: Number(p.dailyNew) || 3,
        intervals: (p.intervals || []).slice(),
        maxDaily: Number(p.maxDaily) || 12,
        units: (p.units || []).slice(),
        removed: (p.removed || []).slice(),
        done: p.done || {},
        skipped: p.skipped || {},
        createdAt: Number(p.createdAt) || 0,
        at: Number(p.updatedAt) || 0
      };
    } else if (Number(s.planClearedAt) > 0) {
      doc.plan = { cleared: true, at: Number(s.planClearedAt) };
    }
    return doc;
  }

  function applyProgressDoc(doc) {
    if (!doc) return;
    var s = C.state(), did = progressDevice();

    if (doc.days) {
      s.remoteDays = s.remoteDays || {};
      Object.keys(doc.days).forEach(function (date) {
        var per = doc.days[date] || {};
        var mine = Number(per[did] || 0), others = 0;
        Object.keys(per).forEach(function (d) { if (d !== did) others += Number(per[d] || 0); });
        if (mine > 0) {
          var ds = C.dayStats(date);
          if (mine > Number(ds.seconds || 0)) ds.seconds = mine;
        }
        if (others > 0) s.remoteDays[date] = others;
        else delete s.remoteDays[date];
      });
    }

    var lastRemote = null;
    if (doc.units) {
      Object.keys(doc.units).forEach(function (key) {
        var u = doc.units[key] || {};
        var p = key.split('|');
        if (p.length < 2) return;
        var us = C.unitState(p[0], p[1]);
        if (u.done) us.done = true;
        var at = Number(u.posAt) || 0;
        if (at >= (Number(us.posAt) || 0)) {
          /* 服务端显式带 posMs、且 posAt 有效（>0，说明真有一次位置事件）时才改写秒级位置。
             posMs=0 是 Android 播完后的归零上报：另一端的续播也必须跟着归零，不能用 >0
             把它滤掉。旧载荷缺 posMs 字段时保留本机进度；posAt<=0 的完成占位条目没有
             位置语义，同样不动本机位置。句索引（seg）不走这个限制。 */
          if (at > 0 && u.posMs != null && Number(u.posMs) >= 0) {
            us.pos = Number(u.posMs) / 1000;
          }
          us.posAt = at;
          us.lastAt = at;
          if (u.seg != null) us.seg = Math.max(0, Math.round(Number(u.seg) || 0));
        }
        if (at && (!lastRemote || at > lastRemote.at)) {
          lastRemote = {
            courseId: p[0], unitId: p[1],
            seg: Math.max(0, Math.round(Number(u.seg) || 0)),
            posMs: Math.max(0, Math.round(Number(u.posMs) || 0)),
            at: at
          };
        }
      });
    }
    if (doc.last && Number(doc.last.at) > (lastRemote ? lastRemote.at : 0)) {
      lastRemote = {
        courseId: doc.last.courseId, unitId: doc.last.unitId,
        seg: Number(doc.last.seg) || 0,
        // 服务端 last 也带 posMs；旧版 Hub 没有这个字段时按 0 处理（不参与续播）。
        posMs: Math.max(0, Math.round(Number(doc.last.posMs) || 0)),
        at: Number(doc.last.at)
      };
    }
    if (lastRemote) s.sync = Object.assign({}, s.sync, { last: lastRemote });

    if (doc.favorites) {
      var arr = [];
      s.favDeleted = s.favDeleted || {};
      Object.keys(doc.favorites).forEach(function (key) {
        var o = doc.favorites[key] || {};
        var ck = o.cid + '::' + o.uid + '::' + o.seg;
        if (Number(o.deletedAt) > 0) { s.favDeleted[ck] = Number(o.deletedAt); return; }
        arr.push({
          cid: o.cid, uid: o.uid, seg: Number(o.seg),
          title: o.title || '', en: o.en || '', zh: o.zh || '', at: Number(o.at) || 1
        });
      });
      s.favorites = arr;
    }

    if (doc.playlists) {
      var lists = [];
      s.playlistDeleted = s.playlistDeleted || {};
      s.playlistRefDeleted = s.playlistRefDeleted || {};
      Object.keys(doc.playlists).forEach(function (pid) {
        var p = doc.playlists[pid] || {};
        if (Number(p.deletedAt) > 0) { s.playlistDeleted[pid] = Number(p.deletedAt); return; }
        var items = [];
        Object.keys(p.refs || {}).forEach(function (rk) {
          var o = p.refs[rk] || {};
          if (Number(o.deletedAt) > 0) {
            s.playlistRefDeleted[pid + '@' + o.cid + '::' + o.uid + '::' + o.seg] = Number(o.deletedAt);
            return;
          }
          items.push({
            cid: o.cid, uid: o.uid, seg: Number(o.seg),
            title: o.title || '', en: o.en || '', zh: o.zh || '', at: Number(o.at) || 1
          });
        });
        lists.push({
          id: pid, title: p.name || '播单', desc: '', items: items, repeat: 'off',
          createdAt: Number(p.at) || Date.now(), updatedAt: Number(p.at) || Date.now()
        });
      });
      // 同步窗口内刚建的播单别被覆盖
      (s.playlists || []).forEach(function (lp) {
        if (!lists.some(function (x) { return x.id === lp.id; })) lists.push(lp);
      });
      s.playlists = lists;
    }

    var rs = doc.settings || {};
    var goal = Number(rs.goalMinutes || 0);
    if (goal > 0 && Number(rs.at || 0) >= Number(s.stats.goalAt || 0)) {
      s.stats.goal = goal;
      s.stats.goalAt = Number(rs.at) || Date.now();
    }

    /* 每日计划：服务端是合并权威，本地整体替换（done 已在服务端取过并集）。
       本机在本地做的改动在 push 时已经带上去了，所以这里直接覆盖不会丢。 */
    if (doc.plan === null) {
      s.plan = null;
    } else if (doc.plan && doc.plan.cleared) {
      if (Number(doc.plan.at || 0) >= Number(s.planClearedAt || 0)) {
        s.plan = null;
        s.planClearedAt = Number(doc.plan.at) || 0;
      }
    } else if (doc.plan && doc.plan.startDate) {
      var rp = doc.plan;
      var local = s.plan || {};
      s.plan = {
        startDate: rp.startDate,
        dailyNew: Number(rp.dailyNew) || 3,
        intervals: (rp.intervals || []).slice(),
        maxDaily: Number(rp.maxDaily) || 12,
        units: (rp.units || []).slice(),
        // 服务端没带这两个字段（旧版本 Hub）时保留本地值，别把本机的移出/跳过记录抹掉
        removed: rp.removed !== undefined ? rp.removed.slice() : (local.removed || []).slice(),
        done: rp.done || {},
        skipped: rp.skipped !== undefined ? rp.skipped : (local.skipped || {}),
        createdAt: Number(rp.createdAt) || 0,
        updatedAt: Number(rp.at) || 0,
        // 当天清单是本机快照，不从服务端同步
        todayDate: '',
        todayTaskKeys: []
      };
      s.planClearedAt = 0;
    }
    C.save();
  }

  function pushProgress() {
    var url = apiUrl('/api/v1/progress');
    if (!url) return Promise.reject(new Error('还没有配置同步服务器地址'));
    var body = {
      device: { id: progressDevice(), name: 'Web · ' + (navigator.platform || 'browser') },
      doc: buildProgressDoc()
    };
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function (resp) {
      applyProgressDoc(resp.doc);
      var s = C.state();
      // 学习进度与「教材同步」是两件事：记录各自的成功时间，避免课程横幅把进度上报当成教材同步成功。
      s.sync = Object.assign({}, s.sync, { lastProgressSync: Date.now(), pending: 0 });
      C.save();
      return resp;
    });
  }

  /* ---------- 资源地址订阅（manifest URL） ---------- */
  function importManifest(url) {
    var target = String(url || '').trim();
    if (!target) return Promise.reject(new Error('资源地址不能为空'));
    return requestJSON(target, { timeout: 12000 }).then(function (m) {
      if (!m || m.kind !== 'lingua-resource' || !Array.isArray(m.files)) {
        throw new Error('不是有效的 Lingua 资源清单');
      }
      var s = C.state();
      if (!s.sync.sources) s.sync.sources = {};
      s.sync.sources[target] = {
        url: target, id: m.id || '', title: m.title || m.id || '',
        version: m.version || '', rev: m.rev || '', addedAt: Date.now()
      };
      if (typeof C.save === 'function') C.save();
      return {
        id: m.id || '', title: m.title || m.id || '', unitCount: m.unitCount || 0,
        version: m.version || '', rev: m.rev || '', bytes: m.bytes || 0,
        files: m.files.length, url: target
      };
    });
  }

  function listSources() {
    var s = C.state();
    var all = (s.sync && s.sync.sources) || {};
    return Object.keys(all).map(function (key) { return all[key]; });
  }

  /* ---------- 离线待同步计数 ---------- */
  function markPending() {
    var s = C.state();
    s.sync.pending = (Number(s.sync.pending) || 0) + 1;
    if (typeof C.save === 'function') C.save();
    return s.sync.pending;
  }

  function clearPending() {
    var s = C.state();
    s.sync.pending = 0;
    if (typeof C.save === 'function') C.save();
  }

  global.LSync = {
    base: base, setBase: setBase, apiUrl: apiUrl,
    resourceBase: resourceBase, runtimeConfig: runtimeConfig, loadRuntimeConfig: loadRuntimeConfig,
    listBackendCourses: listBackendCourses, importBackendCourse: importBackendCourse,
    pullLibrary: pullLibrary, checkUpdates: checkUpdates,
    importSeries: importSeries, ensureEpisode: ensureEpisode,
    downloadEpisode: downloadEpisode, downloadSeries: downloadSeries,
    persistCourse: persistCourse, downloadMedia: downloadMedia,
    clearCache: clearCache, ping: ping,
    mergeEpisode: mergeEpisode,
    progressDevice: progressDevice, buildProgressDoc: buildProgressDoc,
    applyProgressDoc: applyProgressDoc, pushProgress: pushProgress,
    importManifest: importManifest, listSources: listSources,
    markPending: markPending, clearPending: clearPending
  };
})(window);
