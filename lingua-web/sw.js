/* sw.js — 只缓存同源 app shell。
   SHELL 与 CACHE 不再手写：由 scripts/gen-sw-shell.js 从 index.html（以及 manifest 图标）
   生成，缓存名是清单内容的哈希，改代码或加文件都会自动换缓存名。
   改完前端跑一次 `node scripts/gen-sw-shell.js`；`node --test lingua-web/tests` 会校验一致性。
   同步服务器（跨域 /api、/library）一律不拦：期数据由 LSync 写 IndexedDB，媒体 Blob 也进 IndexedDB，
   这样换服务器地址后缓存不会指向旧主机。 */
/* sw-shell:begin · 由 scripts/gen-sw-shell.js 生成，勿手改 */
var CACHE = 'lingua-shell-f83e7a1e';
var SHELL = [
  './', './index.html', './manifest.webmanifest', './icons/icon-192.png', './css/app.css',
  './css/study.css', './css/theme-warm.css', './css/select-ui.css', './css/vel-unified.css',
  './css/source-dock.css', './css/vocab-ui.css', './css/ingest.css', './js/study-ui.js',
  './js/select-ui.js', './js/vocab-ui.js', './js/core.js', './js/plan.js', './js/player.js',
  './js/sync.js', './js/modes.js', './js/app.js', './js/ingest.js', './js/learn.js',
  './js/plan-ui.js', './js/collections.js', './js/methods.js', './icons/icon-512.png',
  './icons/icon-maskable-512.png'
];
/* sw-shell:end */

self.addEventListener('install', function (e) {
  e.waitUntil(
    caches.open(CACHE).then(function (c) { return c.addAll(SHELL); })
      .then(function () { return self.skipWaiting(); })
      .catch(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (e) {
  e.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return k !== CACHE; })
        .map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (e) {
  var req = e.request;
  if (req.method !== 'GET') return;
  var url;
  try { url = new URL(req.url); } catch (err) { return; }
  if (url.origin !== self.location.origin) return;
  // PWA 现在与资源站同源（/web/），但 /api 与 /library 绝不能进 SW 缓存：
  // 期数据靠 LSync + IndexedDB 管理，媒体是 Range 请求，缓存会让播放与更新出错。
  if (url.pathname.indexOf('/api/') === 0 || url.pathname.indexOf('/library/') === 0) return;
  if (url.pathname === '/index.json' || url.pathname === '/lingua.json') return;

  // 导航请求 network-first，保证发新版本后能拿到新入口
  if (req.mode === 'navigate') {
    e.respondWith(
      fetch(req).then(function (res) {
        if (res && res.ok) {
          var copy = res.clone();
          caches.open(CACHE).then(function (c) { c.put(req, copy); });
        }
        return res;
      }).catch(function () {
        return caches.match(req).then(function (r) { return r || caches.match('./index.html'); });
      })
    );
    return;
  }

  // 脚本/样式必须优先走网络：改完代码刷新即生效，断网才回退缓存。
  if (/\.(css|js|webmanifest)$/.test(url.pathname)) {
    e.respondWith(
      fetch(req).then(function (res) {
        if (res && res.ok) {
          var copy = res.clone();
          caches.open(CACHE).then(function (c) { c.put(req, copy); });
        }
        return res;
      }).catch(function () { return caches.match(req); })
    );
    return;
  }

  e.respondWith(
    caches.match(req).then(function (cached) {
      var network = fetch(req).then(function (res) {
        if (res && res.ok) {
          var copy = res.clone();
          caches.open(CACHE).then(function (c) { c.put(req, copy); });
        }
        return res;
      }).catch(function () { return cached; });
      return cached || network;
    })
  );
});
