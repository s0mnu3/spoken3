// Minimal Service Worker to enable Android Chrome "Add to Home Screen" PWA install
const CACHE_NAME = "spoken-v1";

self.addEventListener("install", (event) => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  // Always go to network so live API/WS and rapid local updates stay fresh
  if (event.request.method !== "GET") return;
  event.respondWith(fetch(event.request));
});
