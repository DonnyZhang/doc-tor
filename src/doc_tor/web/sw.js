// Minimal pass-through Service Worker so Android Chrome enables PWA install & Share Target.
self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", () => {
  // Intentionally pass through to network so API calls and updates stay fresh.
});
