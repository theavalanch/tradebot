// Network-first / pass-through Service Worker for Chrome PWA installability without stale asset caching
self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', () => {
  // Let browser handle all network requests directly so hashed Vite bundles are never stale
});
