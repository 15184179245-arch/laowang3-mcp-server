const CACHE = 'laowang3-v1';
const PRECACHE_URLS = [
  '/app/index.html',
  '/app/manifest.json',
  '/app/vendor/vue.global.prod.js',
  '/app/vendor/vue-router.global.prod.js',
  '/app/vendor/vant.css',
  '/app/vendor/vant.min.js'
];

self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(CACHE).then(c => c.addAll(PRECACHE_URLS)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
  );
});

self.addEventListener('fetch', e => {
  if (e.request.url.startsWith('http') && !e.request.url.includes('/api/')) {
    e.respondWith(
      caches.match(e.request).then(r => r || fetch(e.request).then(res => {
        if (res.ok && e.request.method === 'GET') {
          const clone = res.clone();
          caches.open(CACHE).then(c => c.put(e.request, clone));
        }
        return res;
      }))
    );
  }
});
