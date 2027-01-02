import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, test } from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const TESTS_DIR = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(TESTS_DIR, "..");
const REPO_ROOT = path.resolve(FRONTEND_DIR, "..");
const WEB_DIR = path.join(REPO_ROOT, "src", "doc_tor", "web");
const ASSETS_DIR = path.join(WEB_DIR, "assets");
const PUBLIC_SW_PATH = path.join(FRONTEND_DIR, "public", "sw.js");
const BUILT_SW_PATH = path.join(WEB_DIR, "sw.js");
const MAX_JS_CHUNK_BYTES = 500 * 1024;
const MIN_ASSET_JS_CHUNKS = 5;

function collectAttrUrls(html: string, tagName: string, attrName: string): string[] {
  const results: string[] = [];
  const tagRegex = new RegExp(`<${tagName}\\b[^>]*>`, "gi");
  const attrRegex = new RegExp(`\\b${attrName}\\s*=\\s*["']([^"']+)["']`, "i");
  for (const tagMatch of html.matchAll(tagRegex)) {
    const attrMatch = tagMatch[0].match(attrRegex);
    if (attrMatch && attrMatch[1]) {
      results.push(attrMatch[1]);
    }
  }
  return results;
}

function mapUrlToWebFile(urlPath: string): string {
  if (urlPath.startsWith("/static/")) {
    return path.join(WEB_DIR, urlPath.slice("/static/".length));
  }
  if (urlPath.startsWith("/")) {
    return path.join(WEB_DIR, urlPath.slice(1));
  }
  return path.join(WEB_DIR, urlPath);
}

function listJsFilesRecursively(dir: string): string[] {
  const collected: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      collected.push(...listJsFilesRecursively(fullPath));
    } else if (entry.isFile() && entry.name.endsWith(".js")) {
      collected.push(fullPath);
    }
  }
  return collected;
}

describe("前端拆包产物与静态资源完整性校验", () => {
  test("index.html 引用的全部脚本与样式链接在磁盘存在且非空", () => {
    const indexPath = path.join(WEB_DIR, "index.html");
    assert.ok(fs.existsSync(indexPath), "缺少 src/doc_tor/web/index.html");
    const html = fs.readFileSync(indexPath, "utf8");

    assert.equal(html.includes("/static/app.js"), false, "index.html 不得继续引用旧单块 /static/app.js");
    assert.equal(html.includes("/static/styles.css"), false, "index.html 不得继续引用旧固定 /static/styles.css");

    const scriptUrls = collectAttrUrls(html, "script", "src").filter((u) => !u.startsWith("data:"));
    const linkUrls = collectAttrUrls(html, "link", "href").filter((u) => !u.startsWith("data:"));
    assert.ok(scriptUrls.length > 0, "index.html 至少应引用一个脚本入口");
    assert.ok(
      linkUrls.some((u) => u.endsWith(".css")),
      "index.html 至少应引用一个 CSS 样式文件",
    );

    for (const refUrl of [...scriptUrls, ...linkUrls]) {
      const targetPath = mapUrlToWebFile(refUrl);
      assert.ok(fs.existsSync(targetPath), `引用资源不存在：${refUrl} -> ${targetPath}`);
      const stat = fs.statSync(targetPath);
      assert.ok(stat.isFile() && stat.size > 0, `引用资源为空文件：${refUrl}`);
    }
  });

  test("不存在旧孤立单块 app.js 或固定 styles.css 残留", () => {
    assert.equal(fs.existsSync(path.join(WEB_DIR, "app.js")), false, "发现旧单块残留 src/doc_tor/web/app.js");
    assert.equal(fs.existsSync(path.join(WEB_DIR, "styles.css")), false, "发现旧单文件残留 src/doc_tor/web/styles.css");
  });

  test("全部产出 JS 分块体积严格小于 500 KiB 且已有效拆包", () => {
    assert.ok(fs.existsSync(ASSETS_DIR), "缺少哈希资产目录 src/doc_tor/web/assets");
    const assetJsFiles = listJsFilesRecursively(ASSETS_DIR);
    assert.ok(
      assetJsFiles.length >= MIN_ASSET_JS_CHUNKS,
      `拆包后 JS 分块数量不足：实际 ${assetJsFiles.length}，期望至少 ${MIN_ASSET_JS_CHUNKS}`,
    );

    const allJsFiles = listJsFilesRecursively(WEB_DIR);
    assert.ok(allJsFiles.length > 0, "未找到任何 JS 构建产物");
    for (const filePath of allJsFiles) {
      const size = fs.statSync(filePath).size;
      const relPath = path.relative(WEB_DIR, filePath);
      assert.ok(size > 0, `JS 产物为空文件：${relPath}`);
      assert.ok(
        size < MAX_JS_CHUNK_BYTES,
        `JS 分块超出 500 KiB 上限：${relPath}（${size} 字节 >= ${MAX_JS_CHUNK_BYTES} 字节）`,
      );
    }
  });

  test("Service Worker 已版本化且移除过时单块硬编码引用", () => {
    assert.ok(fs.existsSync(PUBLIC_SW_PATH), "缺少 frontend/public/sw.js");
    assert.ok(fs.existsSync(BUILT_SW_PATH), "缺少 src/doc_tor/web/sw.js");
    const publicSw = fs.readFileSync(PUBLIC_SW_PATH, "utf8");
    const builtSw = fs.readFileSync(BUILT_SW_PATH, "utf8");

    assert.ok(builtSw.trim().length > 0, "src/doc_tor/web/sw.js 内容为空");
    assert.equal(builtSw, publicSw, "构建产物 sw.js 与源码 frontend/public/sw.js 不一致");
    assert.ok(builtSw.includes("CACHE_NAME"), "sw.js 应定义显式 CACHE_NAME 缓存版本");
    assert.equal(publicSw.includes("/static/app.js"), false, "frontend/public/sw.js 不得硬编码 /static/app.js");
    assert.equal(builtSw.includes("/static/app.js"), false, "src/doc_tor/web/sw.js 不得硬编码 /static/app.js");
    assert.equal(publicSw.includes("/static/styles.css"), false, "frontend/public/sw.js 不得硬编码 /static/styles.css");
    assert.equal(builtSw.includes("/static/styles.css"), false, "src/doc_tor/web/sw.js 不得硬编码 /static/styles.css");
  });
});

const TEST_ORIGIN = "https://doc-tor.local";
const EXPECTED_CACHE_NAME = "doc-tor-pwa-v2";

interface MockHeaders {
  get(name: string): string | null;
}

interface MockResponse {
  ok: boolean;
  status: number;
  type: string;
  redirected: boolean;
  headers: MockHeaders;
  body: string;
  clone(): MockResponse;
}

interface MockRequest {
  url: string;
  method: string;
  mode: string;
}

interface MockCache {
  entries: Map<string, MockResponse>;
  match(request: string | MockRequest): Promise<MockResponse | undefined>;
  put(request: string | MockRequest, response: MockResponse): Promise<void>;
}

interface SwHarness {
  stores: Map<string, MockCache>;
  fetchCalls: string[];
  globalMatchCalls: number;
  skipWaitingCalled(): boolean;
  clientsClaimCalled(): boolean;
  setFetchHandler(handler: (request: MockRequest) => Promise<MockResponse>): void;
  dispatchInstall(): void;
  dispatchActivate(): Promise<void>;
  dispatchFetch(request: MockRequest): Promise<{
    responded: boolean;
    response: MockResponse | undefined;
    waitUntilCount: number;
  }>;
}

function normalizeCacheKey(input: string | MockRequest): string {
  const raw = typeof input === "string" ? input : input.url;
  return new URL(raw, TEST_ORIGIN).href;
}

function createMockResponse(options: {
  status?: number;
  type?: string;
  redirected?: boolean;
  cacheControl?: string;
  body?: string;
}): MockResponse {
  const status = options.status ?? 200;
  const type = options.type ?? "basic";
  const redirected = options.redirected ?? false;
  const cacheControl = options.cacheControl ?? "";
  const body = options.body ?? "";
  const headerMap = new Map<string, string>();
  if (cacheControl) {
    headerMap.set("cache-control", cacheControl);
  }
  const makeClone = (): MockResponse => ({
    ok: status >= 200 && status < 300,
    status,
    type,
    redirected,
    body,
    headers: {
      get(name: string): string | null {
        return headerMap.get(name.toLowerCase()) ?? null;
      },
    },
    clone: makeClone,
  });
  return makeClone();
}

function createMockCache(): MockCache {
  const entries = new Map<string, MockResponse>();
  return {
    entries,
    async match(request: string | MockRequest): Promise<MockResponse | undefined> {
      const matched = entries.get(normalizeCacheKey(request));
      return matched ? matched.clone() : undefined;
    },
    async put(request: string | MockRequest, response: MockResponse): Promise<void> {
      entries.set(normalizeCacheKey(request), response.clone());
    },
  };
}

function loadSwHarness(swSource: string): SwHarness {
  const stores = new Map<string, MockCache>();
  const fetchCalls: string[] = [];
  let globalMatchCalls = 0;
  let skipWaitingCalled = false;
  let clientsClaimCalled = false;

  type ListenerFn = (event: object) => void;
  const listeners = new Map<string, ListenerFn>();

  let fetchHandler: (request: MockRequest) => Promise<MockResponse> = async () =>
    createMockResponse({ status: 200, body: "default-ok" });

  const cacheStorage = {
    async open(name: string): Promise<MockCache> {
      let existing = stores.get(name);
      if (!existing) {
        existing = createMockCache();
        stores.set(name, existing);
      }
      return existing;
    },
    async keys(): Promise<string[]> {
      return Array.from(stores.keys());
    },
    async delete(name: string): Promise<boolean> {
      return stores.delete(name);
    },
    async match(_request: string | MockRequest): Promise<MockResponse | undefined> {
      globalMatchCalls += 1;
      throw new Error("不得调用全局 caches.match，应限定于当前 CACHE_NAME 读取");
    },
  };

  const mockSelf = {
    location: { origin: TEST_ORIGIN },
    addEventListener(type: string, listener: ListenerFn): void {
      listeners.set(type, listener);
    },
    skipWaiting(): void {
      skipWaitingCalled = true;
    },
    clients: {
      claim(): Promise<void> {
        clientsClaimCalled = true;
        return Promise.resolve();
      },
    },
  };

  const sandbox = {
    self: mockSelf,
    caches: cacheStorage,
    fetch: async (request: MockRequest): Promise<MockResponse> => {
      fetchCalls.push(request.url);
      return fetchHandler(request);
    },
    URL,
    Set,
    Promise,
    RegExp,
    Boolean,
  };

  vm.runInNewContext(swSource, sandbox, { filename: "sw.js" });

  return {
    stores,
    fetchCalls,
    get globalMatchCalls(): number {
      return globalMatchCalls;
    },
    skipWaitingCalled: () => skipWaitingCalled,
    clientsClaimCalled: () => clientsClaimCalled,
    setFetchHandler(handler: (request: MockRequest) => Promise<MockResponse>): void {
      fetchHandler = handler;
    },
    dispatchInstall(): void {
      const listener = listeners.get("install");
      assert.ok(listener, "sw.js 应注册 install 事件监听");
      listener({});
    },
    async dispatchActivate(): Promise<void> {
      const listener = listeners.get("activate");
      assert.ok(listener, "sw.js 应注册 activate 事件监听");
      const pending: Promise<unknown>[] = [];
      listener({
        waitUntil(promise: Promise<unknown>): void {
          pending.push(promise);
        },
      });
      await Promise.all(pending);
    },
    async dispatchFetch(request: MockRequest): Promise<{
      responded: boolean;
      response: MockResponse | undefined;
      waitUntilCount: number;
    }> {
      const listener = listeners.get("fetch");
      assert.ok(listener, "sw.js 应注册 fetch 事件监听");
      let responded = false;
      let responsePromise: Promise<MockResponse> | undefined;
      const pending: Promise<unknown>[] = [];
      listener({
        request,
        respondWith(promise: Promise<MockResponse>): void {
          responded = true;
          responsePromise = promise;
        },
        waitUntil(promise: Promise<unknown>): void {
          pending.push(promise);
        },
      });
      const response = responsePromise ? await responsePromise : undefined;
      await Promise.all(pending);
      return {
        responded,
        response,
        waitUntilCount: pending.length,
      };
    },
  };
}

describe("Service Worker 运行时安全与缓存行为校验", () => {
  test("放行全部后端敏感端点、非 SPA 导航、非 GET 与跨域请求", async () => {
    const swSource = fs.readFileSync(BUILT_SW_PATH, "utf8");
    const harness = loadSwHarness(swSource);

    const bypassPaths = [
      "/api",
      "/api/v1/documents",
      "/mcp",
      "/mcp/",
      "/mcp/sub",
      "/.well-known/oauth-authorization-server",
      "/.well-known/oauth-protected-resource/mcp",
      "/.well-known/openid-configuration",
      "/oauth/authorize?client_id=test",
      "/oauth/token",
      "/share",
      "/share/",
      "/health",
      "/docs",
      "/docs/",
      "/redoc",
      "/redoc/",
      "/openapi.json",
      "/sw.js",
      "/unknown-backend-page",
    ];

    for (const reqPath of bypassPaths) {
      for (const mode of ["navigate", "cors"]) {
        const result = await harness.dispatchFetch({
          url: `${TEST_ORIGIN}${reqPath}`,
          method: "GET",
          mode,
        });
        assert.equal(
          result.responded,
          false,
          `放行路径不应调用 respondWith：${reqPath} (mode=${mode})`,
        );
      }
    }

    const postResult = await harness.dispatchFetch({
      url: `${TEST_ORIGIN}/`,
      method: "POST",
      mode: "cors",
    });
    assert.equal(postResult.responded, false, "非 GET 请求 POST / 不得拦截");

    const putResult = await harness.dispatchFetch({
      url: `${TEST_ORIGIN}/static/assets/sample.js`,
      method: "PUT",
      mode: "cors",
    });
    assert.equal(putResult.responded, false, "非 GET 请求 PUT 静态资源不得拦截");

    const crossOriginResult = await harness.dispatchFetch({
      url: "https://other.example/static/assets/sample.js",
      method: "GET",
      mode: "cors",
    });
    assert.equal(crossOriginResult.responded, false, "跨域请求不得拦截");
    assert.equal(harness.fetchCalls.length, 0, "全部放行请求均不得被 SW 截获调用 fetch");
  });

  test("拒绝缓存非 200、opaque、no-store（含大小写变体）与重定向响应", async () => {
    const swSource = fs.readFileSync(BUILT_SW_PATH, "utf8");
    const uncacheableCases: Array<{
      label: string;
      response: () => MockResponse;
    }> = [
      { label: "HTTP 500", response: () => createMockResponse({ status: 500, body: "err" }) },
      { label: "HTTP 204", response: () => createMockResponse({ status: 204, body: "" }) },
      { label: "opaque 响应", response: () => createMockResponse({ status: 200, type: "opaque" }) },
      {
        label: "no-store 小写",
        response: () => createMockResponse({ status: 200, cacheControl: "no-store" }),
      },
      {
        label: "NO-STORE 大写复合",
        response: () => createMockResponse({ status: 200, cacheControl: "NO-STORE, max-age=0" }),
      },
      {
        label: "No-Store 混合大小写",
        response: () => createMockResponse({ status: 200, cacheControl: "private, No-Store" }),
      },
      {
        label: "重定向响应",
        response: () => createMockResponse({ status: 200, redirected: true, body: "redir" }),
      },
    ];

    for (const targetUrl of [`${TEST_ORIGIN}/`, `${TEST_ORIGIN}/static/assets/sample.js`]) {
      for (const testCase of uncacheableCases) {
        const harness = loadSwHarness(swSource);
        harness.setFetchHandler(async () => testCase.response());
        const result = await harness.dispatchFetch({
          url: targetUrl,
          method: "GET",
          mode: targetUrl.endsWith("/") ? "navigate" : "cors",
        });
        assert.equal(result.responded, true, `${targetUrl} 应正常进入策略响应`);
        assert.equal(
          result.waitUntilCount,
          0,
          `${targetUrl} (${testCase.label}) 不得调用 waitUntil 写入缓存`,
        );
        const currentCache = harness.stores.get(EXPECTED_CACHE_NAME);
        assert.equal(
          currentCache ? currentCache.entries.size : 0,
          0,
          `${targetUrl} (${testCase.label}) 不得写入当前缓存`,
        );
      }
    }
  });

  test("入口文档网络优先、哈希资产缓存优先、写入托管至 waitUntil 且限定当前 CACHE_NAME", async () => {
    const swSource = fs.readFileSync(BUILT_SW_PATH, "utf8");
    const harness = loadSwHarness(swSource);

    // 预置旧缓存中的同名资源，确认不会跨旧缓存读取。
    const staleCache = createMockCache();
    await staleCache.put(
      `${TEST_ORIGIN}/static/assets/sample.js`,
      createMockResponse({ status: 200, body: "stale-v1" }),
    );
    harness.stores.set("doc-tor-pwa-v1", staleCache);

    harness.setFetchHandler(async (req) => {
      if (req.url === `${TEST_ORIGIN}/`) {
        return createMockResponse({ status: 200, body: "index-v2" });
      }
      if (req.url === `${TEST_ORIGIN}/index.html`) {
        return createMockResponse({ status: 200, body: "index-html-v2" });
      }
      if (req.url === `${TEST_ORIGIN}/static/assets/sample.js`) {
        return createMockResponse({ status: 200, body: "asset-v2" });
      }
      return createMockResponse({ status: 404, body: "not-found" });
    });

    const homeOnline = await harness.dispatchFetch({
      url: `${TEST_ORIGIN}/`,
      method: "GET",
      mode: "navigate",
    });
    assert.equal(homeOnline.responded, true);
    assert.equal(homeOnline.response?.body, "index-v2");
    assert.equal(homeOnline.waitUntilCount, 1, "入口文档写入必须通过 event.waitUntil 托管");

    const indexHtmlOnline = await harness.dispatchFetch({
      url: `${TEST_ORIGIN}/index.html`,
      method: "GET",
      mode: "navigate",
    });
    assert.equal(indexHtmlOnline.responded, true);
    assert.equal(indexHtmlOnline.response?.body, "index-html-v2");
    assert.equal(indexHtmlOnline.waitUntilCount, 1, "/index.html 写入必须通过 event.waitUntil 托管");

    const assetFirst = await harness.dispatchFetch({
      url: `${TEST_ORIGIN}/static/assets/sample.js`,
      method: "GET",
      mode: "cors",
    });
    assert.equal(assetFirst.responded, true);
    assert.equal(assetFirst.response?.body, "asset-v2", "不得跨旧版本缓存 doc-tor-pwa-v1 读取");
    assert.equal(assetFirst.waitUntilCount, 1, "静态资源缓存回填必须通过 event.waitUntil 托管");

    const fetchCountBeforeHit = harness.fetchCalls.length;
    const assetSecond = await harness.dispatchFetch({
      url: `${TEST_ORIGIN}/static/assets/sample.js`,
      method: "GET",
      mode: "cors",
    });
    assert.equal(assetSecond.responded, true);
    assert.equal(assetSecond.response?.body, "asset-v2");
    assert.equal(harness.fetchCalls.length, fetchCountBeforeHit, "二次请求哈希资产应直接命中缓存");

    // 模拟断网，验证入口文档回退至当前 CACHE_NAME 缓存。
    harness.setFetchHandler(async () => {
      throw new Error("offline");
    });
    const homeOffline = await harness.dispatchFetch({
      url: `${TEST_ORIGIN}/`,
      method: "GET",
      mode: "navigate",
    });
    assert.equal(homeOffline.responded, true);
    assert.equal(homeOffline.response?.body, "index-v2", "离线时入口文档应回退至当前版本缓存");
    assert.equal(harness.globalMatchCalls, 0, "不得调用全局 caches.match");
  });

  test("install 跳过等待且 activate 删除旧缓存并保留当前版本", async () => {
    const swSource = fs.readFileSync(BUILT_SW_PATH, "utf8");
    const harness = loadSwHarness(swSource);

    harness.stores.set("doc-tor-pwa-v1", createMockCache());
    harness.stores.set("legacy-cache-v0", createMockCache());
    harness.stores.set(EXPECTED_CACHE_NAME, createMockCache());

    harness.dispatchInstall();
    assert.equal(harness.skipWaitingCalled(), true, "install 事件应调用 skipWaiting");

    await harness.dispatchActivate();
    assert.equal(harness.stores.has("doc-tor-pwa-v1"), false, "应删除旧缓存 doc-tor-pwa-v1");
    assert.equal(harness.stores.has("legacy-cache-v0"), false, "应删除旧缓存 legacy-cache-v0");
    assert.equal(harness.stores.has(EXPECTED_CACHE_NAME), true, "应保留当前缓存版本");
    assert.equal(harness.clientsClaimCalled(), true, "activate 事件应调用 clients.claim");
  });
});
