import assert from "node:assert/strict";
import { after, afterEach, before, beforeEach, describe, test } from "node:test";
import type { Component } from "vue";
import { flushAsync as flushWithTick, installDomEnvironment, type DomTestEnv, type TestElement } from "./dom-harness.ts";
import { installVueTestLoader } from "./vue-loader.ts";

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
}

function createDeferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makePngResponse(label: string): Response {
  const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, label.length]);
  return new Response(new Blob([bytes], { type: "image/png" }), {
    status: 200,
    headers: { "Content-Type": "image/png" },
  });
}

function makeWebpResponse(): Response {
  return new Response(new Blob([new Uint8Array([0x52, 0x49, 0x46, 0x46])], { type: "image/webp" }), {
    status: 200,
    headers: { "Content-Type": "image/webp" },
  });
}

function makeJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function readHeader(headers: HeadersInit | undefined, targetName: string): string {
  if (!headers) return "";
  const lower = targetName.toLowerCase();
  if (headers instanceof Headers) {
    return headers.get(targetName) ?? "";
  }
  if (Array.isArray(headers)) {
    const found = headers.find(([k]) => k.toLowerCase() === lower);
    return found ? found[1] : "";
  }
  for (const [k, v] of Object.entries(headers)) {
    if (k.toLowerCase() === lower) return String(v);
  }
  return "";
}

function requestUrl(input: string | URL | Request): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  return input.url;
}

const EXPECTED_FALLBACK_ZH = "图片加载失败，请确认 Google Drive 授权有效后刷新重试";
const EXPECTED_RETRY_ZH = "重新加载";

const ORIGINAL_FETCH = globalThis.fetch;
const ORIGINAL_CONSOLE_ERROR = console.error;
const ORIGINAL_CONSOLE_WARN = console.warn;

let env: DomTestEnv;
let WikiViewComp: Component;
let DocsViewComp: Component;
let MarkdownViewerComp: Component;
let registerDriveContextProviderFn: typeof import("@/api/client").registerDriveContextProvider;
let clearAllToastsFn: typeof import("@/composables/useToast").clearAllToasts;
let createPiniaFn: typeof import("pinia").createPinia;
let setActivePiniaFn: typeof import("pinia").setActivePinia;
let createAppFn: typeof import("vue").createApp;
let hFn: typeof import("vue").h;
let nextTickFn: typeof import("vue").nextTick;
let createRouterFn: typeof import("vue-router").createRouter;
let createMemoryHistoryFn: typeof import("vue-router").createMemoryHistory;
let RouterViewComp: typeof import("vue-router").RouterView;

function flushAsync(turns = 6): Promise<void> {
  return flushWithTick(turns, nextTickFn);
}

let consoleErrors: unknown[][] = [];
let consoleWarnings: unknown[][] = [];

async function mountRouteView(
  initialPath: string,
): Promise<{
  root: TestElement;
  router: import("vue-router").Router;
  unmount: () => Promise<void>;
}> {
  const root = env.createMountPoint();
  const pinia = createPiniaFn();
  setActivePiniaFn(pinia);

  const router = createRouterFn({
    history: createMemoryHistoryFn(),
    routes: [
      { path: "/wiki", component: WikiViewComp },
      { path: "/docs/:page?", component: DocsViewComp },
    ],
  });

  await router.push(initialPath);
  await router.isReady();

  const app = createAppFn({
    render: () => hFn(RouterViewComp),
  });
  app.use(pinia);
  app.use(router);
  app.mount(root as unknown as Element);

  await flushAsync(8);

  return {
    root,
    router,
    async unmount() {
      app.unmount();
      await flushAsync(3);
    },
  };
}

describe("WikiView 与 DocsView 私有 Google Drive 图片渲染与生命周期", () => {
  before(async () => {
    installVueTestLoader();
    env = installDomEnvironment();

    const [
      wikiMod,
      docsMod,
      mdMod,
      clientMod,
      toastMod,
      piniaMod,
      vueMod,
      routerMod,
    ] = await Promise.all([
      import("@/views/WikiView.vue"),
      import("@/views/DocsView.vue"),
      import("@/components/ui/MarkdownViewer.vue"),
      import("@/api/client"),
      import("@/composables/useToast"),
      import("pinia"),
      import("vue"),
      import("vue-router"),
    ]);

    WikiViewComp = wikiMod.default;
    DocsViewComp = docsMod.default;
    MarkdownViewerComp = mdMod.default;
    registerDriveContextProviderFn = clientMod.registerDriveContextProvider;
    clearAllToastsFn = toastMod.clearAllToasts;
    createPiniaFn = piniaMod.createPinia;
    setActivePiniaFn = piniaMod.setActivePinia;
    createAppFn = vueMod.createApp;
    hFn = vueMod.h;
    nextTickFn = vueMod.nextTick;
    createRouterFn = routerMod.createRouter;
    createMemoryHistoryFn = routerMod.createMemoryHistory;
    RouterViewComp = routerMod.RouterView;
  });

  beforeEach(() => {
    env.localStorage.clear();
    env.objectUrls.reset();
    env.localStorage.setItem("doc-tor-api-token", "test-bearer-token");
    env.localStorage.setItem("doc-tor-lang", "zh-CN");
    registerDriveContextProviderFn({
      getHeaders: () => ({ "X-DocTor-Drive-Token": "test-drive-token" }),
    });
    consoleErrors = [];
    consoleWarnings = [];
    console.error = (...args: unknown[]) => {
      consoleErrors.push(args);
    };
    console.warn = (...args: unknown[]) => {
      consoleWarnings.push(args);
    };
  });

  afterEach(() => {
    clearAllToastsFn();
    registerDriveContextProviderFn(null);
    globalThis.fetch = ORIGINAL_FETCH;
    console.error = ORIGINAL_CONSOLE_ERROR;
    console.warn = ORIGINAL_CONSOLE_WARN;
    assert.equal(consoleErrors.length, 0, `存在未预期控制台错误: ${JSON.stringify(consoleErrors)}`);
    assert.equal(consoleWarnings.length, 0, `存在未预期控制台警告: ${JSON.stringify(consoleWarnings)}`);
  });

  after(() => {
    env.restore();
  });

  test("WikiView 经鉴权代理渲染私有图片并按 fileId 去重，保留公网图片原样", async () => {
    const driveCalls: Array<{ url: string; auth: string; driveToken: string }> = [];

    globalThis.fetch = async (input, init) => {
      const url = requestUrl(input);
      if (url === "/api/v1/wiki/pages") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/lint") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/pages/concepts/private-chart") {
        return makeJsonResponse({
          slug: "concepts/private-chart",
          title: "私有图表笔记",
          page_type: "concept",
          body: [
            "![图一](gdrive://file/wikiImgId0001)",
            "",
            "![图一重复](gdrive://file/wikiImgId0001)",
            "",
            "![图二](gdrive://file/wikiImgId0002)",
            "",
            "![公网图](https://example.com/public.png)",
          ].join("\n"),
        });
      }
      if (url.startsWith("/api/v1/drive/storage/files/")) {
        driveCalls.push({
          url,
          auth: readHeader(init?.headers, "Authorization"),
          driveToken: readHeader(init?.headers, "X-DocTor-Drive-Token"),
        });
        return makePngResponse(url);
      }
      throw new Error(`未预期请求: ${url}`);
    };

    const mounted = await mountRouteView("/wiki?slug=concepts%2Fprivate-chart");
    try {
      assert.ok(mounted.root.querySelector(".f-md-viewer"), "WikiView 应复用 MarkdownViewer");
      assert.equal(driveCalls.length, 2, "重复 fileId 不得发出多余下载请求");
      assert.deepEqual(
        driveCalls.map((c) => c.url),
        [
          "/api/v1/drive/storage/files/wikiImgId0001/download?inline=true",
          "/api/v1/drive/storage/files/wikiImgId0002/download?inline=true",
        ],
      );
      for (const call of driveCalls) {
        assert.equal(call.auth, "Bearer test-bearer-token");
        assert.equal(call.driveToken, "test-drive-token");
      }

      const privateImgs = mounted.root.querySelectorAll("img[data-gdrive-file-id]");
      assert.equal(privateImgs.length, 3);
      assert.ok(privateImgs[0].src.startsWith("blob:"));
      assert.equal(privateImgs[0].src, privateImgs[1].src, "重复引用应复用同一 ObjectURL");
      assert.notEqual(privateImgs[0].src, privateImgs[2].src);
      assert.equal(mounted.root.querySelectorAll(".f-gdrive-img-fallback").length, 0);

      const publicImg = mounted.root.querySelector('img[src="https://example.com/public.png"]');
      assert.ok(publicImg, "公网图片地址应保持不变");
      assert.equal(env.objectUrls.active.size, 2);
    } finally {
      await mounted.unmount();
    }

    assert.equal(env.objectUrls.active.size, 0);
  });

  test("WikiView 图片加载失败显示纯中文占位且防连点重试可恢复", async () => {
    let attempt = 0;
    const retryDeferred = createDeferred<Response>();

    globalThis.fetch = async (input) => {
      const url = requestUrl(input);
      if (url === "/api/v1/wiki/pages") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/lint") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/pages/concepts/retry-demo") {
        return makeJsonResponse({
          slug: "concepts/retry-demo",
          title: "重试测试页",
          page_type: "concept",
          body: "![失败图片](gdrive://file/retryImgId001)",
        });
      }
      if (url === "/api/v1/drive/storage/files/retryImgId001/download?inline=true") {
        attempt += 1;
        if (attempt === 1) {
          return makeJsonResponse(
            {
              detail: {
                code: "DRIVE_AUTH_EXPIRED",
                message: "Internal TokenExpiredException",
              },
            },
            403,
          );
        }
        return retryDeferred.promise;
      }
      throw new Error(`未预期请求: ${url}`);
    };

    const mounted = await mountRouteView("/wiki?slug=concepts%2Fretry-demo");
    try {
      const img = mounted.root.querySelector("img[data-gdrive-file-id]");
      const fallback = mounted.root.querySelector(".f-gdrive-img-fallback");
      const retryBtn = mounted.root.querySelector(".f-gdrive-img-retry-btn");
      assert.ok(img && fallback && retryBtn);
      assert.equal(img.hidden, true);
      assert.equal(img.getAttribute("src"), null);
      assert.equal(fallback.getAttribute("role"), "status");

      const text = fallback.textContent;
      assert.ok(text.includes(EXPECTED_FALLBACK_ZH));
      assert.equal(retryBtn.textContent, EXPECTED_RETRY_ZH);
      for (const forbidden of ["403", "DRIVE_AUTH_EXPIRED", "TokenExpiredException", "HTTP"]) {
        assert.equal(text.includes(forbidden), false, `占位提示不得泄露内部错误片段: ${forbidden}`);
      }

      // 连续点击两次重试按钮，验证防连点仅触发一次新请求
      retryBtn.click();
      assert.equal(retryBtn.disabled, true);
      retryBtn.click();
      await flushAsync(2);
      assert.equal(attempt, 2, "防连点应阻止重复请求");

      retryDeferred.resolve(makePngResponse("recovered"));
      await flushAsync(6);

      assert.equal(mounted.root.querySelectorAll(".f-gdrive-img-fallback").length, 0);
      assert.equal(img.hidden, false);
      assert.ok(img.src.startsWith("blob:"));
      assert.equal(env.objectUrls.active.size, 1);
    } finally {
      await mounted.unmount();
    }

    assert.equal(env.objectUrls.active.size, 0);
  });

  test("WikiView 拒绝不安全 MIME 与非法 fileId 且不泄露内部异常文本", async () => {
    const driveUrls: string[] = [];

    globalThis.fetch = async (input) => {
      const url = requestUrl(input);
      if (url === "/api/v1/wiki/pages") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/lint") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/pages/concepts/unsafe-media") {
        return makeJsonResponse({
          slug: "concepts/unsafe-media",
          title: "异常媒体测试",
          page_type: "concept",
          body: [
            "![矢量图](gdrive://file/unsafeSvgId001)",
            "",
            "![非法引用](gdrive://file/short)",
          ].join("\n"),
        });
      }
      if (url.startsWith("/api/v1/drive/storage/files/")) {
        driveUrls.push(url);
        return new Response(new Blob(["<svg></svg>"], { type: "image/svg+xml" }), {
          status: 200,
          headers: { "Content-Type": "image/svg+xml" },
        });
      }
      throw new Error(`未预期请求: ${url}`);
    };

    const mounted = await mountRouteView("/wiki?slug=concepts%2Funsafe-media");
    try {
      assert.deepEqual(
        driveUrls,
        ["/api/v1/drive/storage/files/unsafeSvgId001/download?inline=true"],
        "非法 fileId 不得发起代理请求",
      );
      assert.equal(env.objectUrls.created.length, 0, "不安全 MIME 不得创建 ObjectURL");
      const fallback = mounted.root.querySelector(".f-gdrive-img-fallback");
      assert.ok(fallback);
      assert.ok(fallback.textContent.includes(EXPECTED_FALLBACK_ZH));
      assert.equal(fallback.textContent.includes("Unsupported inline image type"), false);
    } finally {
      await mounted.unmount();
    }
  });

  test("WikiView 切换页面、切源码预览、关闭抽屉与卸载均彻底释放 ObjectURL 并中止在途请求", async () => {
    const abortSignals: AbortSignal[] = [];
    const deferredC = createDeferred<Response>();

    globalThis.fetch = async (input, init) => {
      const url = requestUrl(input);
      if (url === "/api/v1/wiki/pages") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/lint") return makeJsonResponse([]);
      if (url === "/api/v1/wiki/pages/concepts/page-a") {
        return makeJsonResponse({
          slug: "concepts/page-a",
          title: "页面甲",
          page_type: "concept",
          body: "![甲](gdrive://file/pageAImgId001)",
        });
      }
      if (url === "/api/v1/wiki/pages/concepts/page-b") {
        return makeJsonResponse({
          slug: "concepts/page-b",
          title: "页面乙",
          page_type: "concept",
          body: "![乙](gdrive://file/pageBImgId002)",
        });
      }
      if (url === "/api/v1/wiki/pages/concepts/page-c") {
        return makeJsonResponse({
          slug: "concepts/page-c",
          title: "页面丙",
          page_type: "concept",
          body: "![丙](gdrive://file/pageCImgId003)",
        });
      }
      if (url === "/api/v1/drive/storage/files/pageAImgId001/download?inline=true") {
        return makePngResponse("A");
      }
      if (url === "/api/v1/drive/storage/files/pageBImgId002/download?inline=true") {
        return makePngResponse("B");
      }
      if (url === "/api/v1/drive/storage/files/pageCImgId003/download?inline=true") {
        if (init?.signal) abortSignals.push(init.signal);
        return deferredC.promise;
      }
      throw new Error(`未预期请求: ${url}`);
    };

    const mounted = await mountRouteView("/wiki?slug=concepts%2Fpage-a");
    try {
      const firstUrl = env.objectUrls.created[0];
      assert.ok(firstUrl);
      assert.equal(env.objectUrls.active.size, 1);

      // 切换 Wiki 页面：旧 ObjectURL 必须立即撤销
      await mounted.router.push("/wiki?slug=concepts%2Fpage-b");
      await flushAsync(8);
      assert.ok(env.objectUrls.revoked.includes(firstUrl), "切换 Wiki 页面应撤销上一页 ObjectURL");
      assert.equal(env.objectUrls.active.size, 1);
      const secondUrl = Array.from(env.objectUrls.active)[0];

      // 切换源码视图：撤销当前 ObjectURL；切回预览：重新创建
      const tabs = mounted.root.querySelectorAll(".f-md-tab");
      const sourceTab = tabs.find((t) => t.textContent.trim() === "源码");
      const renderedTab = tabs.find((t) => t.textContent.trim() === "预览");
      assert.ok(sourceTab && renderedTab);

      sourceTab.click();
      await flushAsync(4);
      assert.ok(env.objectUrls.revoked.includes(secondUrl), "切换源码视图应撤销 ObjectURL");
      assert.equal(env.objectUrls.active.size, 0);

      renderedTab.click();
      await flushAsync(6);
      assert.equal(env.objectUrls.active.size, 1);

      // 关闭阅读抽屉：MarkdownViewer 立即卸载并释放 ObjectURL
      const closeBtn = mounted.root.querySelector(".f-drawer-close");
      assert.ok(closeBtn);
      closeBtn.click();
      await flushAsync(6);
      assert.equal(env.objectUrls.active.size, 0, "关闭抽屉应立即释放 ObjectURL");

      // 重新打开含挂起请求的页面并直接卸载组件
      await mounted.router.push("/wiki?slug=concepts%2Fpage-c");
      await flushAsync(4);
      assert.equal(abortSignals.length, 1);
      assert.equal(abortSignals[0].aborted, false);
    } finally {
      await mounted.unmount();
    }

    assert.equal(abortSignals[0].aborted, true, "卸载组件应中止在途图片请求");
    deferredC.resolve(makePngResponse("late-C"));
    await flushAsync(4);
    assert.equal(env.objectUrls.active.size, 0, "卸载后迟到响应不得泄漏 ObjectURL");
  });

  test("DocsView schema 页鉴权渲染私有图片，单图失败重试不撤销同页其他图片", async () => {
    let brokenAttempts = 0;
    const retryDeferred = createDeferred<Response>();

    globalThis.fetch = async (input, init) => {
      const url = requestUrl(input);
      if (url === "/health") return makeJsonResponse({ status: "ok", version: "0.5.2" });
      if (url === "/api/v1/presets") return makeJsonResponse({ llm: [], reranker: {} });
      if (url === "/api/v1/wiki/pages/schema") {
        return makeJsonResponse({
          slug: "schema",
          title: "治理规范",
          page_type: "schema",
          body: [
            "![正常图](gdrive://file/docsSchema01)",
            "",
            "![故障图](gdrive://file/docsBroken02)",
          ].join("\n"),
        });
      }
      if (url === "/api/v1/drive/storage/files/docsSchema01/download?inline=true") {
        assert.equal(readHeader(init?.headers, "Authorization"), "Bearer test-bearer-token");
        assert.equal(readHeader(init?.headers, "X-DocTor-Drive-Token"), "test-drive-token");
        return makeWebpResponse();
      }
      if (url === "/api/v1/drive/storage/files/docsBroken02/download?inline=true") {
        brokenAttempts += 1;
        if (brokenAttempts === 1) {
          return makeJsonResponse({ detail: "SQLITE_BUSY" }, 500);
        }
        return retryDeferred.promise;
      }
      throw new Error(`未预期请求: ${url}`);
    };

    const mounted = await mountRouteView("/docs/schema");
    try {
      assert.ok(mounted.root.querySelector(".f-md-viewer"), "DocsView 应复用 MarkdownViewer");
      const imgs = mounted.root.querySelectorAll("img[data-gdrive-file-id]");
      assert.equal(imgs.length, 2);
      const healthyUrl = imgs[0].src;
      assert.ok(healthyUrl.startsWith("blob:"));
      assert.equal(imgs[1].hidden, true);

      const fallback = mounted.root.querySelector(".f-gdrive-img-fallback");
      const retryBtn = mounted.root.querySelector(".f-gdrive-img-retry-btn");
      assert.ok(fallback && retryBtn);
      assert.ok(fallback.textContent.includes(EXPECTED_FALLBACK_ZH));
      assert.equal(fallback.textContent.includes("SQLITE_BUSY"), false);
      assert.equal(fallback.textContent.includes("500"), false);

      retryBtn.click();
      assert.equal(retryBtn.disabled, true);
      retryBtn.click();
      await flushAsync(2);
      assert.equal(brokenAttempts, 2);
      assert.equal(env.objectUrls.revoked.includes(healthyUrl), false, "单图重试不得撤销同页其他正常图片");

      retryDeferred.resolve(makePngResponse("docs-fixed"));
      await flushAsync(6);

      assert.equal(mounted.root.querySelectorAll(".f-gdrive-img-fallback").length, 0);
      assert.equal(imgs[0].src, healthyUrl);
      assert.equal(imgs[1].hidden, false);
      assert.ok(imgs[1].src.startsWith("blob:"));
      assert.equal(env.objectUrls.active.size, 2);
    } finally {
      await mounted.unmount();
    }

    assert.equal(env.objectUrls.active.size, 0);
  });

  test("DocsView 切换 schema、log、getting-started 标签与卸载均释放 ObjectURL", async () => {
    globalThis.fetch = async (input) => {
      const url = requestUrl(input);
      if (url === "/health") return makeJsonResponse({ status: "ok", version: "0.5.2" });
      if (url === "/api/v1/presets") return makeJsonResponse({ llm: [], reranker: {} });
      if (url === "/api/v1/wiki/pages/schema") {
        return makeJsonResponse({
          slug: "schema",
          title: "治理规范",
          page_type: "schema",
          body: "![规范图](gdrive://file/docsTabSch01)",
        });
      }
      if (url === "/api/v1/wiki/pages/log") {
        return makeJsonResponse({
          slug: "log",
          title: "变更日志",
          page_type: "log",
          body: "![日志图](gdrive://file/docsTabLog02)",
        });
      }
      if (url.startsWith("/api/v1/drive/storage/files/")) {
        return makePngResponse(url);
      }
      throw new Error(`未预期请求: ${url}`);
    };

    const mounted = await mountRouteView("/docs/schema");
    try {
      const schemaUrl = Array.from(env.objectUrls.active)[0];
      assert.ok(schemaUrl);
      assert.equal(env.objectUrls.active.size, 1);

      await mounted.router.push("/docs/log");
      await flushAsync(8);
      assert.ok(env.objectUrls.revoked.includes(schemaUrl), "切换至 log 应撤销 schema 的 ObjectURL");
      assert.equal(env.objectUrls.active.size, 1);
      const logUrl = Array.from(env.objectUrls.active)[0];

      await mounted.router.push("/docs/getting-started");
      await flushAsync(6);
      assert.ok(env.objectUrls.revoked.includes(logUrl), "切换至 getting-started 应撤销 log 的 ObjectURL");
      assert.equal(env.objectUrls.active.size, 0);

      await mounted.router.push("/docs/log");
      await flushAsync(8);
      assert.equal(env.objectUrls.active.size, 1);
    } finally {
      await mounted.unmount();
    }

    assert.equal(env.objectUrls.active.size, 0, "卸载 DocsView 应释放全部 ObjectURL");
  });

  test("MarkdownViewer 支持原生 setHTML Sanitizer 分支并保留 data-gdrive-file-id 属性", async () => {
    const capturedConfigs: Array<{ attributes?: string[] }> = [];
    const protoRecord = Element.prototype as unknown as Record<string, unknown>;
    const hadOwnSetHtml = Object.prototype.hasOwnProperty.call(protoRecord, "setHTML");
    const prevSetHtml = protoRecord.setHTML;

    Object.defineProperty(Element.prototype, "setHTML", {
      configurable: true,
      writable: true,
      value(this: TestElement, html: string, options?: { sanitizer?: { attributes?: string[] } }) {
        capturedConfigs.push(options?.sanitizer ?? {});
        this.innerHTML = html;
      },
    });

    globalThis.fetch = async (input) => {
      const url = requestUrl(input);
      if (url === "/api/v1/drive/storage/files/sanitizerImg1/download?inline=true") {
        return makePngResponse("sanitizer");
      }
      throw new Error(`未预期请求: ${url}`);
    };

    const root = env.createMountPoint();
    const pinia = createPiniaFn();
    setActivePiniaFn(pinia);
    const app = createAppFn(MarkdownViewerComp, {
      content: "![安全渲染图](gdrive://file/sanitizerImg1)",
      title: "Sanitizer 分支测试",
    });
    app.use(pinia);

    try {
      app.mount(root as unknown as Element);
      await flushAsync(6);

      assert.equal(capturedConfigs.length, 1);
      assert.ok(
        capturedConfigs[0].attributes?.includes("data-gdrive-file-id"),
        "Sanitizer 配置必须放行 data-gdrive-file-id",
      );
      const img = root.querySelector("img[data-gdrive-file-id]");
      assert.ok(img);
      assert.ok(img.src.startsWith("blob:"));
      assert.equal(env.objectUrls.active.size, 1);
    } finally {
      app.unmount();
      await flushAsync(2);
      if (hadOwnSetHtml) {
        Object.defineProperty(Element.prototype, "setHTML", {
          configurable: true,
          writable: true,
          value: prevSetHtml,
        });
      } else {
        Reflect.deleteProperty(protoRecord, "setHTML");
      }
    }

    assert.equal(env.objectUrls.active.size, 0);
  });
});
