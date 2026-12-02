const CACHE_NAME = "hydropulse-mobile-v5";
const APP_SHELL = [
  "./?v=5",
  "./index.html?v=5",
  "./app.js?v=5",
  "./app.css?v=5",
  "./manifest.json?v=5",
  "./icon.svg?v=5",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith("hydropulse-mobile-") && key !== CACHE_NAME)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const requestUrl = new URL(event.request.url);
  if (
    event.request.method !== "GET" ||
    requestUrl.origin !== self.location.origin ||
    !requestUrl.pathname.startsWith(new URL("./", self.location).pathname)
  ) {
    return;
  }
  event.respondWith(
    caches.match(event.request).then(async (cached) => {
      if (cached) return cached;
      try {
        const response = await fetch(event.request);
        if (response.ok) {
          const cache = await caches.open(CACHE_NAME);
          await cache.put(event.request, response.clone());
        }
        return response;
      } catch (error) {
        if (event.request.mode === "navigate") {
          const appShell = await caches.match("./index.html?v=5");
          if (appShell) return appShell;
        }
        throw error;
      }
    }),
  );
});

self.addEventListener("push", (event) => {
  const payload = event.data ? event.data.json() : {};
  const notificationOptions = {
    body: payload.body || "Your hydration reminder is ready.",
    icon: "./icon.svg",
    data: { url: payload.url || "./" },
  };
  event.waitUntil(
    self.registration.showNotification(
      payload.title || "HydroPulse hydration reminder",
      notificationOptions,
    ),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = new URL(
    event.notification.data?.url || "./",
    self.registration.scope,
  ).href;
  event.waitUntil(
    clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      const existing = windows.find((client) => client.url === targetUrl);
      if (existing) return existing.focus();
      return clients.openWindow(targetUrl);
    }),
  );
});
