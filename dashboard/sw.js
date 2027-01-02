/* A股看板 Service Worker
   策略：
   - 页面导航(dashboard.html/index.html)：网络优先，拿不到用缓存（离线可开）
   - 静态资源(echarts/图标/manifest)：缓存优先
   - detail.json / detail.json.gz(带sharecode)：网络优先，成功则更新缓存，失败用缓存
*/
const CACHE = 'astock-board-v30';
/* 平台要求子资源带 sharecode，否则 403。注册 URL 携带 sharecode，
   SW 从自身 location.search 读取后给所有预缓存资源补参。 */
const SC = (self.location.search.match(/sharecode=([^&]+)/) || [])[1] || '';
const q = p => p + (SC ? (p.includes('?') ? '&' : '?') + 'sharecode=' + encodeURIComponent(SC) : '');
const SHELL = [
  './',
  q('./index.html'),
  q('./dashboard.html'),
  q('./leader.html'),
  q('./app.js'),
  q('./echarts.min.js'),
  q('./icon-192.png'),
  q('./icon-512.png'),
  q('./manifest.json'),
  q('./version.json')
];

self.addEventListener('install', e => {
  /* 预缓存：请求带 sharecode（否则 403），缓存 key 用不带参的规范路径，
     与 fetch handler 的 caches.match('./index.html') 等保持一致。逐个容错。 */
  const SHELL_KEYS = ['./', './index.html', './dashboard.html', './leader.html', './app.js', './echarts.min.js', './icon-192.png', './icon-512.png', './manifest.json', './version.json'];
  e.waitUntil(
    caches.open(CACHE).then(c => Promise.all(
      SHELL.map((u, i) =>
        fetch(new Request(u, {cache: 'reload'})).then(r => {
          if (r && r.ok) return c.put(SHELL_KEYS[i], r.clone());
          console.warn('[sw] 预缓存非OK(跳过):', u, r && r.status);
        }).catch(err => console.warn('[sw] 预缓存失败(容错跳过):', u, err))
      )
    )).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(k => k !== CACHE).map(k => caches.delete(k))
    )).then(() => self.clients.claim())
  );
});

function isDetail(url) { return url.pathname.endsWith('detail.json') || url.pathname.endsWith('detail.json.gz'); }
function isVersion(url) { return url.pathname.endsWith('version.json'); }
function isData(url) { return url.pathname.endsWith('data.json'); }
function isDoc(req, url) {
  return req.mode === 'navigate' || url.pathname.endsWith('.html') || url.pathname === '/' || url.pathname.endsWith('/');
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // 文档：网络优先（cache:reload 绕过HTTP缓存），仅 OK 响应可覆盖本地缓存，离线回退
  if (isDoc(req, url)) {
    const docKey = url.pathname.endsWith('leader.html') ? './leader.html' : './index.html';
    e.respondWith(
      fetch(req, {cache:'reload'}).then(resp => {
        if (resp && resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE).then(c => c.put(docKey, copy));
        }
        return resp;
      }).catch(() => caches.match(docKey).then(r => (r && r.ok) ? r :
        caches.match(docKey === './leader.html' ? './index.html' : './dashboard.html')))
    );
    return;
  }

  // version.json：网络优先，成功则更新缓存；离线回退上次版本，避免 .catch 永远取空
  if (isVersion(url)) {
    e.respondWith(
      fetch(req, {cache:'reload'}).then(resp => {
        if (resp && resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE).then(c => c.put('./version.json', copy));
        }
        return resp;
      }).catch(() => caches.match('./version.json').then(
        r => r || new Response(JSON.stringify({offline: true}), {
          status: 503, headers: {'Content-Type': 'application/json; charset=utf-8'}
        })
      ))
    );
    return;
  }

  // data.json：行情快照必须网络优先、绝不写入 Cache Storage
  // 否则自选股监控（每15分钟）即使带 no-store 也可能一直读到旧快照
  if (isData(url)) {
    e.respondWith(fetch(req, {cache:'reload'}));
    return;
  }

  // detail 数据：网络优先，成功更新缓存；缓存 key 不带 sharecode 且与请求文件名一致
  if (isDetail(url)) {
    const key = url.pathname.endsWith('detail.json.gz') ? './detail.json.gz' : './detail.json';
    e.respondWith(
      fetch(req, {cache:'reload'}).then(resp => {
        if (resp && resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE).then(c => c.put(key, copy));
        }
        return resp;
      }).catch(() => caches.match(key, {ignoreSearch:true}))
    );
    return;
  }

  // 其他静态资源：缓存优先
  e.respondWith(
    caches.match(req).then(cached => cached || fetch(req).then(resp => {
      if (resp && resp.ok) {
        const copy = resp.clone();
        caches.open(CACHE).then(c => c.put(req, copy));
      }
      return resp;
    }))
  );
});
