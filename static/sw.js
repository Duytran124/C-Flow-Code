// Service worker của C++ Flow: giúp cài thành app và mở nhanh. Chạy/debug code vẫn cần internet.
const CACHE = "cppflow-__VER__";
const OFFLINE_URL = "/static/offline.html";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll([OFFLINE_URL, "/static/icons/icon-192.png"])).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k.startsWith("cppflow-") && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

async function networkFirst(request, fallbackUrl) {
  const cache = await caches.open(CACHE);
  try {
    const res = await fetch(request);
    if (res && res.ok) cache.put(request, res.clone());
    return res;
  } catch (err) {
    return (await cache.match(request, {ignoreSearch: false})) || (fallbackUrl && (await cache.match(fallbackUrl))) || Response.error();
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  // API, thống kê, link chia sẻ: luôn đi thẳng lên mạng (không cache).
  if (url.pathname.startsWith("/api/") || url.pathname === "/stats" || url.pathname === "/sw.js") return;

  if (req.mode === "navigate") {
    // Trang chính: ưu tiên bản mới nhất; mất mạng thì mở bản đã lưu.
    event.respondWith(networkFirst(new Request("/"), OFFLINE_URL));
    return;
  }
  if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/favicon")) {
    if (url.searchParams.has("v")) {
      // File có số phiên bản (?v=...) không bao giờ đổi nội dung: lấy từ cache trước cho nhanh.
      event.respondWith(caches.open(CACHE).then(async (cache) => {
        const hit = await cache.match(req);
        if (hit) return hit;
        const res = await fetch(req);
        if (res && res.ok) cache.put(req, res.clone());
        return res;
      }));
    } else {
      event.respondWith(networkFirst(req));
    }
  }
});
