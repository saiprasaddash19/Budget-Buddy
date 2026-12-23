// Makes the site installable and lets it open without a connection.
// Only the page itself is kept. Receipts and everything else under /api are never cached.
const CACHE = 'budget-buddy-8';
const SHELL = ['/', '/css/styles.css', '/js/theme.js', '/js/app.js', '/js/chat.js', '/js/year.js', '/js/goals.js', '/js/extras.js', '/js/dynamic.js', '/manifest.webmanifest', '/icons/icon-192.png'];

self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));

// The server comes first, so a new version shows at once. The copy is only for when it can't be reached.
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin || !SHELL.includes(url.pathname)) return;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok) { const copy = r.clone(); e.waitUntil(caches.open(CACHE).then(c => c.put(url.pathname, copy))) }
    return r;
  }).catch(() => caches.match(url.pathname).then(r => r || Response.error())));
});

// The reminder to add spending (see nudges.py).
self.addEventListener('push', e => {
  let d = {}; try { d = e.data.json() } catch(x){}
  e.waitUntil(self.registration.showNotification(d.title || 'Budget Buddy', { body: d.body || '', icon: '/icons/icon-192.png', tag: 'spend', renotify: true }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then(open =>
    open.length ? open[0].focus().then(c => c.postMessage('add-spend')) : self.clients.openWindow('/?add=spend')));
});
