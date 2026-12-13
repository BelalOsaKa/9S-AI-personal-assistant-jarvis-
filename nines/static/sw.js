// Minimal service worker so 9S can be installed as an app on phones and PCs.
// It caches the app shell only; chats always go to the server.
const CACHE = "nines-shell-v1";
const SHELL = ["/", "/static/manifest.json", "/static/icon.svg"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
  );
  self.clients.claim();
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  // Network first, cache as offline fallback.
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
