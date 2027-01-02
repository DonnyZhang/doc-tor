// 文档工作台 PWA Service Worker：通过缓存版本化与按类型分流策略，避免陈旧 HTML 引用已失效的哈希分块。
const CACHE_NAME = "doc-tor-pwa-v2";

const PASSTHROUGH_EXACT_PATHS = new Set([
  "/sw.js",
  "/mcp",
  "/share",
  "/health",
  "/docs",
  "/redoc",
  "/openapi.json",
]);

const PASSTHROUGH_PREFIXES = ["/api/", "/mcp/"];

const NETWORK_FIRST_PATHS = new Set([
  "/",
  "/index.html",
  "/manifest.webmanifest",
  "/static/manifest.webmanifest",
]);

const CACHE_FIRST_EXACT_PATHS = new Set([
  "/static/icon-192.png",
  "/static/icon-512.png",
]);

function shouldBypass(url) {
  if (PASSTHROUGH_EXACT_PATHS.has(url.pathname)) {
    return true;
  }
  return PASSTHROUGH_PREFIXES.some((prefix) => url.pathname.startsWith(prefix));
}

function isCacheableResponse(response) {
  return Boolean(response && response.ok && response.status === 200 && response.type === "basic");
}

function isHashedStaticAsset(pathname) {
  return (
    pathname.startsWith("/static/assets/") &&
    (pathname.endsWith(".js") || pathname.endsWith(".css"))
  );
}

function putInCache(request, response) {
  if (!isCacheableResponse(response)) {
    return;
  }
  const cloned = response.clone();
  caches
    .open(CACHE_NAME)
    .then((cache) => cache.put(request, cloned))
    .catch(() => {
      // 缓存写入受限时忽略错误，避免影响正常网络响应。
    });
}

async function networkFirst(request, fallbackPath) {
  try {
    const response = await fetch(request);
    putInCache(request, response);
    return response;
  } catch (error) {
    const cached = await caches.match(request);
    if (cached) {
      return cached;
    }
    if (fallbackPath) {
      const fallback = await caches.match(fallbackPath);
      if (fallback) {
        return fallback;
      }
    }
    throw error;
  }
}

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) {
    return cached;
  }
  const response = await fetch(request);
  putInCache(request, response);
  return response;
}

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") {
    return;
  }
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) {
    return;
  }
  if (shouldBypass(url)) {
    return;
  }
  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request, "/"));
    return;
  }
  if (NETWORK_FIRST_PATHS.has(url.pathname)) {
    event.respondWith(networkFirst(request, null));
    return;
  }
  if (isHashedStaticAsset(url.pathname) || CACHE_FIRST_EXACT_PATHS.has(url.pathname)) {
    event.respondWith(cacheFirst(request));
  }
});
