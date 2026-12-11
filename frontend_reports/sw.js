/* Only the public, fixed app shell is cached. Existing report/auth/API
   responses, URLs with keys, downloads and third-party requests never are. */
const CACHE = 'developaid-reports-' + __REPORTS_BUILD__;
const SHELL = ['/reports/', '/reports/assets/app.js', '/reports/assets/app.css',
  '/reports/assets/workspace.css',
  '/reports/assets/executive.js', '/reports/assets/executive.css',
  '/reports/assets/budget.js', '/reports/assets/budget.css',
  '/reports/assets/offline.html', '/reports/manifest.webmanifest',
  '/reports/icons/reports-v1-180.png', '/reports/icons/reports-v1-192.png', '/reports/icons/reports-v1-512.png'];
const PAGES = new Set(['/reports', '/reports/', '/report', '/monitor', '/cabinet/sales', '/cabinet/market']);

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then(async (cache) => {
    await Promise.all(SHELL.map(async (url) => {
      const response = await fetch(url, {cache: 'reload'});
      if (!response.ok || response.redirected) throw new Error('App shell unavailable');
      await cache.put(url, response);
    }));
    await self.skipWaiting();
  }));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((names) => Promise.all(names
    .filter((name) => name.startsWith('developaid-reports-') && name !== CACHE)
    .map((name) => caches.delete(name)))).then(() => self.clients.claim()));
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  const publicShell = url.search === '' && SHELL.includes(url.pathname);
  const privatePage = request.mode === 'navigate' && PAGES.has(url.pathname);
  // Other routes pass through unchanged, even though the worker has root scope.
  if (!publicShell && !privatePage) return;
  event.respondWith((async () => {
    try {
      // Private page responses are network-only, including refusals. A network
      // failure opens a generic explanation, never a previously fetched report.
      const response = await fetch(request, {cache: 'no-store'});
      if (publicShell && response.ok && !response.redirected) {
        const cache = await caches.open(CACHE);
        await cache.put(url.pathname, response.clone());
      }
      return response;
    } catch (error) {
      const cache = await caches.open(CACHE);
      const cached = publicShell ? await cache.match(url.pathname) : undefined;
      if (cached) return cached;
      if (request.mode === 'navigate') {
        const offline = await cache.match('/reports/assets/offline.html');
        if (offline) return new Response(await offline.text(), {
          status: 503, headers: {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'},
        });
      }
      throw error;
    }
  })());
});
