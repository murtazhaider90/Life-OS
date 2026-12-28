// Keeps the app opening instantly, shows the last known day when the laptop is unreachable, and displays notifications.
const CACHE = 'life-os-2', DATA = 'life-os-data';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('life-os') && ![CACHE, DATA].includes(k)).map(k => caches.delete(k)))).then(() => clients.claim())));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  const keep = ['/api/home', '/api/shell'].includes(u.pathname);
  if (u.pathname.startsWith('/api') && !keep) return;
  // Always prefer the live copy; the saved one is only for when there is no connection.
  e.respondWith((async () => {
    const store = await caches.open(keep ? DATA : CACHE), key = u.pathname === '/' ? '/' : e.request;
    try {
      const r = await fetch(e.request, { signal: AbortSignal.timeout ? AbortSignal.timeout(u.pathname.includes('/vendor/') ? 60000 : 8000) : undefined });
      if (r.ok && !u.pathname.includes('/vendor/vision/')) store.put(key, r.clone());
      return r;
    } catch (err) {
      const old = await store.match(key);
      if (!old) throw err;
      if (!keep) return old;
      const h = new Headers(old.headers); h.set('X-Offline', '1');
      return new Response(await old.blob(), { status: 200, headers: h });
    }
  })());
});
self.addEventListener('push', e => {
  let d = {}; try { d = e.data.json(); } catch (_) { /* show the default */ }
  e.waitUntil(self.registration.showNotification(d.title || 'Life OS', { body: d.body || '', tag: d.tag, renotify: Boolean(d.tag), icon: '/static/icon-192.png', data: { url: d.url || '/' } }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || '/', location.origin).href;
  e.waitUntil(clients.matchAll({ type: 'window' }).then(ws => { const w = ws[0]; return w ? w.focus().then(() => w.navigate(url)).catch(() => clients.openWindow(url)) : clients.openWindow(url); }));
});
