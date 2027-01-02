// 文档工作台 PWA Service Worker：通过缓存版本化、路径边界放行与响应头纵深校验，避免拦截后端敏感端点或缓存陈旧入口页面。
const CACHE_NAME = "doc-tor-pwa-v2";

const PASSTHROUGH_PATHS = [
  "/sw.js",
  "/api",
  "/mcp",
  "/.well-known",
  "/oauth",
  "/share",
  "/health",
  "/docs",
  "/redoc",
  "/openapi.json",
];

const SPA_DOCUMENT_PATHS = new Set(["/", "/index.html"]);

const MANIFEST_PATHS = new Set([
  "/manifest.webmanifest",
  "/static/manifest.webmanifest",
]);

const CACHE_FIRST_EXACT_PATHS = new Set([
  "/static/icon-192.png",
  "/static/icon-512.png",
]);

const NO_STORE_RE = /\bno-store\b/i;

function normalizePathname(pathname) {
  if (!pathname) {
    return "/";
  }
  return pathname.replace(/\/+$/, "") || "/";
}

function matchesPathBoundary(normalizedPathname, targetPath) {
  return normalizedPathname === targetPath || normalizedPathname.startsWith(`${targetPath}/`);
}

function shouldBypass(url) {
  const normalized = normalizePathname(url.pathname);
  return PASSTHROUGH_PATHS.some((targetPath) => matchesPathBoundary(normalized, targetPath));
}

function isCacheableResponse(response) {
  if (
    !response ||
    !response.ok ||
    response.status !== 200 ||
    response.type !== "basic" ||
    response.redirected === true
  ) {
    return false;
  }
  const cacheControl =
    response.headers && typeof response.headers.get === "function"
      ? response.headers.get("cache-control") || ""
      : "";
  if (NO_STORE_RE.test(cacheControl)) {
    return false;
  }
  return true;
}

function isHashedStaticAsset(pathname) {
  return (
    pathname.startsWith("/static/assets/") &&
    (pathname.endsWith(".js") || pathname.endsWith(".css"))
  );
}

function matchInCurrentCache(request) {
  return caches.open(CACHE_NAME).then((cache) => cache.match(request));
}

function putInCache(request, response) {
  const cloned = response.clone();
  return caches
    .open(CACHE_NAME)
    .then((cache) => cache.put(request, cloned))
    .catch(() => {
      // 缓存写入受限时忽略错误，避免影响正常网络响应。
    });
}

async function networkFirst(request, fallbackPath, scheduleWrite) {
  try {
    const response = await fetch(request);
    if (isCacheableResponse(response)) {
      scheduleWrite(putInCache(request, response));
    }
    return response;
  } catch (error) {
    const cached = await matchInCurrentCache(request);
    if (cached) {
      return cached;
    }
    if (fallbackPath) {
      const fallback = await matchInCurrentCache(fallbackPath);
      if (fallback) {
        return fallback;
      }
    }
    throw error;
  }
}

async function cacheFirst(request, scheduleWrite) {
  const cached = await matchInCurrentCache(request);
  if (cached) {
    return cached;
  }
  const response = await fetch(request);
  if (isCacheableResponse(response)) {
    scheduleWrite(putInCache(request, response));
  }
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
  const normalized = normalizePathname(url.pathname);
  const scheduleWrite = (promise) => {
    if (typeof event.waitUntil === "function") {
      event.waitUntil(promise);
    }
  };
  if (SPA_DOCUMENT_PATHS.has(normalized)) {
    event.respondWith(networkFirst(request, "/", scheduleWrite));
    return;
  }
  if (MANIFEST_PATHS.has(normalized)) {
    event.respondWith(networkFirst(request, null, scheduleWrite));
    return;
  }
  if (isHashedStaticAsset(url.pathname) || CACHE_FIRST_EXACT_PATHS.has(url.pathname)) {
    event.respondWith(cacheFirst(request, scheduleWrite));
  }
});
