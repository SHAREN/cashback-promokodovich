const CACHE = "cashback-promokodovich-v25";
const SHELL = [
  "./",
  "./index.html",
  "./styles.css",
  "./app.js",
  "./editor.js",
  "./planner.js",
  "./manifest.json",
  "./brand-mascot-v3.png",
  "./app-icon-192-v3.png",
  "./app-icon-512-v3.png",
  "./assets/banks/vtb.png",
  "./assets/banks/alfa.png",
  "./assets/banks/sber.png",
  "./assets/banks/ozon.png",
  "./assets/banks/ak-bars-bank.png",
  "./assets/banks/yandeks-pey.png",
  "./assets/banks/wildberries-bank.png",
  "./assets/banks/t-bank.png",
  "./assets/banks/apelsin-pay-alfa-bank.png",
  "./assets/banks/avito-koshelek.png"
];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)));
  self.skipWaiting();
});

// Keep only this app's offline snapshots when the shell is replaced. Do not
// clear caches belonging to other apps on this origin or copy private APIs.
self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    const next = await caches.open(CACHE);
    const previous = (await caches.keys()).filter(k =>
      /^cashback-promokodovich-v\d+$/.test(k) && k !== CACHE
    ).sort((a,b) => Number(b.split("-v").pop()) - Number(a.split("-v").pop()));
    const scope = new URL(self.registration.scope);
    for (const name of previous) {
      const old = await caches.open(name);
      for (const request of await old.keys()) {
        const url = new URL(request.url);
        if (url.origin !== scope.origin || ![scope.pathname+"data.json", scope.pathname+"api/month"].includes(url.pathname)) continue;
        if (!(await next.match(request))) {
          const snapshot = await old.match(request);
          if (snapshot?.ok) await next.put(request, snapshot);
        }
      }
      await caches.delete(name);
    }
    await self.clients.claim();
  })());
});

async function networkFirstData(request) {
  const cache = await caches.open(CACHE);
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      await cache.put("./data.json", response.clone());
    }
    return response;
  } catch (err) {
    const cached = await cache.match("./data.json");
    if (cached) {
      const headers = new Headers(cached.headers);
      headers.set("X-Cashback-Cache", "1");
      return new Response(await cached.blob(), {
        status: cached.status,
        statusText: cached.statusText,
        headers
      });
    }
    throw err;
  }
}

async function cachedPageFirst(request, event) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request, { ignoreSearch: true })
    || await cache.match("./index.html");

  const update = fetch(request).then(async response => {
    if (response && response.ok) {
      await cache.put(request, response.clone());
      await cache.put("./index.html", response.clone());
    }
    return response;
  }).catch(() => null);

  if (cached) {
    event.waitUntil(update);
    return cached;
  }

  const fresh = await update;
  if (fresh) return fresh;
  throw new Error("No cached page and network unavailable");
}

self.addEventListener("fetch", event => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);

  // Never cache login, session or write endpoints. Month snapshots are keyed by full URL.
  if (url.pathname.startsWith("/cashback/api/")) {
    if (url.pathname.endsWith("/month")) {
      event.respondWith((async () => {
        const cache = await caches.open(CACHE);
        try {
          const response = await fetch(event.request);
          if (response.ok) await cache.put(event.request, response.clone());
          return response;
        } catch (error) {
          const cached = await cache.match(event.request);
          if (cached) return cached;
          throw error;
        }
      })());
    } else {
      event.respondWith(fetch(event.request));
    }
    return;
  }

  if (url.pathname.endsWith("/data.json")) {
    event.respondWith(networkFirstData(event.request));
    return;
  }

  if (event.request.mode === "navigate") {
    event.respondWith(cachedPageFirst(event.request, event));
    return;
  }

  event.respondWith(
    caches.match(event.request, { ignoreSearch: true }).then(cached => {
      if (cached) return cached;
      return fetch(event.request).then(response => {
        if (response && response.ok && url.origin === self.location.origin) {
          const copy = response.clone();
          caches.open(CACHE).then(cache => cache.put(event.request, copy));
        }
        return response;
      });
    })
  );
});
