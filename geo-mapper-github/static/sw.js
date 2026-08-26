/* DNS-GEO service worker — passthrough only (live data, nothing cached).
   Presence of a fetch handler is what makes the app installable. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(clients.claim()));
self.addEventListener("fetch", () => {});
