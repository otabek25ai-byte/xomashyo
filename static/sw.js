const V = "xom-v2", FILES = ["/", "/index.html", "/worker.html", "/common.js", "/common.css", "/manifest.json", "/icon.svg"];
self.addEventListener("install", e => { e.waitUntil(caches.open(V).then(c => c.addAll(FILES))); self.skipWaiting(); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== V).map(x => caches.delete(x))))); self.clients.claim(); });
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.pathname.startsWith("/api/")) return;
  // faqat o'z saytimiz fayllari keshlanadi; xato javoblar (404/500) keshga yozilmaydi
  const own = u.origin === location.origin;
  e.respondWith(fetch(e.request).then(r => {
    if (own && r.ok) { const cp = r.clone(); caches.open(V).then(c => c.put(e.request, cp)).catch(() => {}); }
    return r;
  }).catch(() => caches.match(e.request, { ignoreSearch: true }).then(r => r || (e.request.mode === "navigate" ? caches.match("/worker.html") : Response.error()))));
});
