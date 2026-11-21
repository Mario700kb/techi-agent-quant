// TECHI dashboard service worker: makes the dashboard installable as an app.
// It stores NO data: API calls, prices, positions and sign-in are never intercepted or cached.
// Page navigations always go to the network; only when the network is down is the static
// offline page shown. Everything else passes through untouched.
const CACHE = "techi-shell-v1";
const OFFLINE = "/offline.html";
const STATIC = [OFFLINE, "/favicon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(STATIC)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || request.mode !== "navigate") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  event.respondWith(fetch(request).catch(() => caches.match(OFFLINE).then((page) => page || Response.error())));
});
