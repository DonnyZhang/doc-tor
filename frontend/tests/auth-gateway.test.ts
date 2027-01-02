import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync } from "node:fs";
import { registerHooks } from "node:module";
import path from "node:path";
import { afterEach, before, beforeEach, describe, it } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";
import type { Component } from "vue";
import { compileScript, compileTemplate, parse } from "vue/compiler-sfc";
import {
  flushAsync,
  installDomEnvironment,
  TestEvent,
  type DomTestEnv,
  type TestElement,
} from "./dom-harness";
import {
  assertNoInternalCodeLeak,
  installTestEnv,
  jsonResponse,
  type MockFirebaseUser,
  type TestEnvController,
} from "./test-env";

const TESTS_DIR = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = path.resolve(TESTS_DIR, "..");
const SRC_DIR = path.join(FRONTEND_ROOT, "src");

let vueHooksInstalled = false;

function isExistingFile(filePath: string): boolean {
  try {
    return existsSync(filePath) && statSync(filePath).isFile();
  } catch {
    return false;
  }
}

function resolveVueFile(basePath: string): string | null {
  if (isExistingFile(basePath) && basePath.endsWith(".vue")) {
    return basePath;
  }
  const withExt = `${basePath}.vue`;
  if (isExistingFile(withExt)) {
    return withExt;
  }
  return null;
}

function installVueOverlayHooks(): void {
  if (vueHooksInstalled) return;
  vueHooksInstalled = true;

  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier.endsWith(".css")) {
        return {
          url: "data:text/javascript,export default {}",
          shortCircuit: true,
        };
      }
      if (specifier.startsWith("@/") && specifier.endsWith(".vue")) {
        const mapped = resolveVueFile(path.join(SRC_DIR, specifier.slice(2)));
        if (mapped) {
          return { url: pathToFileURL(mapped).href, shortCircuit: true };
        }
      }
      if (
        specifier.endsWith(".vue") &&
        (specifier.startsWith("./") || specifier.startsWith("../")) &&
        context.parentURL?.startsWith("file:")
      ) {
        const parentPath = fileURLToPath(new URL(context.parentURL));
        const mapped = resolveVueFile(path.resolve(path.dirname(parentPath), specifier));
        if (mapped) {
          return { url: pathToFileURL(mapped).href, shortCircuit: true };
        }
      }
      return nextResolve(specifier, context);
    },

    load(url, context, nextLoad) {
      if (url.startsWith("file:") && url.endsWith(".vue")) {
        const filePath = fileURLToPath(new URL(url));
        const source = readFileSync(filePath, "utf8");
        const { descriptor, errors } = parse(source, { filename: filePath });
        if (errors.length > 0) {
          throw new Error(
            `解析组件 ${path.basename(filePath)} 失败: ${errors.map((e) => e.message).join("; ")}`,
          );
        }
        const id = createHash("sha256").update(filePath).digest("hex").slice(0, 8);
        let compiledCode = "";
        if (descriptor.script || descriptor.scriptSetup) {
          const compiled = compileScript(descriptor, {
            id,
            inlineTemplate: true,
            templateOptions: { compilerOptions: { mode: "module" } },
          });
          compiledCode = compiled.content;
        } else {
          const tpl = compileTemplate({
            source: descriptor.template?.content ?? "",
            filename: filePath,
            id,
          });
          compiledCode = `${tpl.code}\nexport default { render };\n`;
        }
        const patched = compiledCode.replaceAll(
          "import.meta.env",
          "(globalThis.__DOC_TOR_TEST_ENV__ ?? {})",
        );
        const transpiled = ts.transpileModule(patched, {
          fileName: `${filePath}.ts`,
          compilerOptions: {
            module: ts.ModuleKind.ESNext,
            target: ts.ScriptTarget.ES2022,
            verbatimModuleSyntax: false,
            isolatedModules: true,
            sourceMap: false,
          },
        });
        return {
          format: "module",
          source: transpiled.outputText,
          shortCircuit: true,
        };
      }
      return nextLoad(url, context);
    },
  });
}

interface TokenCapableFirebaseUser extends MockFirebaseUser {
  getIdToken: (forceRefresh?: boolean) => Promise<string>;
}

function createTokenUser(
  uid: string,
  email: string,
  getIdToken: (forceRefresh?: boolean) => Promise<string>,
): TokenCapableFirebaseUser {
  return {
    uid,
    displayName: "测试成员",
    email,
    photoURL: "",
    getIdToken,
  };
}

function headerValue(headers: HeadersInit | undefined, name: string): string {
  if (!headers) return "";
  const lower = name.toLowerCase();
  if (headers instanceof Headers) {
    return headers.get(name) ?? "";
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

function authErrorResponse(
  status: number,
  errorCode: string,
  detail: unknown,
  withHeader = true,
): Response {
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (withHeader) {
    headers[AUTH_ERROR_HEADER_VAL] = errorCode;
  }
  return new Response(JSON.stringify(detail), { status, headers });
}

interface MountedShell {
  root: TestElement;
  unmount: () => Promise<void>;
}

let domEnv: DomTestEnv;
let env: TestEnvController;
let AppShellComp: Component;
let AccountStorageDrawerComp: Component;
let createPiniaFn: typeof import("pinia").createPinia;
let setActivePiniaFn: typeof import("pinia").setActivePinia;
let createAppFn: typeof import("vue").createApp;
let defineComponentFn: typeof import("vue").defineComponent;
let hFn: typeof import("vue").h;
let nextTickFn: typeof import("vue").nextTick;
let API_TOKEN_STORAGE_KEY = "";
let ApiErrorCtor: typeof import("@/api/client").ApiError;
let AUTH_ERROR_CODES_VAL: typeof import("@/api/client").AUTH_ERROR_CODES;
let AUTH_ERROR_HEADER_VAL = "";
let clearApiTokenFn: typeof import("@/api/client").clearApiToken;
let fetchAuthStatusFn: typeof import("@/api/client").fetchAuthStatus;
let getApiTokenFn: typeof import("@/api/client").getApiToken;
let hasApiTokenFn: typeof import("@/api/client").hasApiToken;
let registerApiAuthProviderFn: typeof import("@/api/client").registerApiAuthProvider;
let registerDriveContextProviderFn: typeof import("@/api/client").registerDriveContextProvider;
let resetApiAuthRefreshCacheFn: typeof import("@/api/client").resetApiAuthRefreshCache;
let setApiBaseUrlFn: typeof import("@/api/client").setApiBaseUrl;
let setApiTokenFn: typeof import("@/api/client").setApiToken;
let setGatewayAuthModeFn: typeof import("@/api/client").setGatewayAuthMode;
let apiRequestFn: typeof import("@/api/client").apiRequest;
let apiDownloadBlobFn: typeof import("@/api/client").apiDownloadBlob;
let apiFetchTextFn: typeof import("@/api/client").apiFetchText;
let apiStreamSseFn: typeof import("@/api/client").apiStreamSse;
let mcpApiRef: typeof import("@/api/modules/mcp").mcpApi;
let firebaseAuthInstance: typeof import("@/firebase").auth;
let useAuthStoreFn: typeof import("@/stores/auth").useAuthStore;
let useToastFn: typeof import("@/composables/useToast").useToast;
let clearAllToastsFn: typeof import("@/composables/useToast").clearAllToasts;
let resetShareIngestForTestsFn: typeof import("@/composables/useShareIngest").resetShareIngestForTests;
let mapCaptureErrorToUserMessageFn: typeof import("@/tauri/messages").mapCaptureErrorToUserMessage;
let slotMountedCount = 0;
let simulatedVisibilityState: "visible" | "hidden" = "visible";

function mockWorkspaceJson(url: string): Response {
  let pathname = url;
  if (/^https?:\/\//i.test(url)) {
    try {
      pathname = new URL(url).pathname;
    } catch {
      pathname = url;
    }
  }
  if (pathname === "/health") return jsonResponse({ status: "ok", version: "0.5.2" });
  if (pathname === "/api/v1/presets") return jsonResponse({ llm: [], reranker: {} });
  if (pathname.startsWith("/api/v2/ontologies/summary")) {
    return jsonResponse({ ontology_revision: 1, domains: [] });
  }
  if (pathname.startsWith("/api/v2/ontologies/")) {
    return jsonResponse({ data: [] });
  }
  if (pathname.startsWith("/api/v1/drive/status")) {
    return jsonResponse({ counts: {} });
  }
  if (pathname.startsWith("/api/v1/drive/items")) {
    return jsonResponse({ data: [], counts: {} });
  }
  return jsonResponse([]);
}

function installCombinedEnv(): TestEnvController {
  simulatedVisibilityState = "visible";
  const doc = domEnv.document;
  Object.defineProperty(doc, "visibilityState", {
    configurable: true,
    get: () => simulatedVisibilityState,
  });
  const elProto = (globalThis as unknown as { Element?: { prototype?: Record<string, unknown> } })
    .Element?.prototype;
  if (elProto && typeof elProto.getBoundingClientRect !== "function") {
    elProto.getBoundingClientRect = () => ({
      top: 0,
      left: 0,
      right: 0,
      bottom: 0,
      width: 0,
      height: 0,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
  }
  if (elProto && typeof elProto.getRootNode !== "function") {
    elProto.getRootNode = () => doc;
  }
  const sampleInputProto = Object.getPrototypeOf(doc.createElement("input")) as Record<string, unknown>;
  if (sampleInputProto && typeof sampleInputProto.getRootNode !== "function") {
    sampleInputProto.getRootNode = () => doc;
  }
  const sampleDivProto = Object.getPrototypeOf(doc.createElement("div")) as Record<string, unknown>;
  if (sampleDivProto && typeof sampleDivProto.getRootNode !== "function") {
    sampleDivProto.getRootNode = () => doc;
  }
  const nodeProto = sampleDivProto
    ? (Object.getPrototypeOf(sampleDivProto) as Record<string, unknown> | null)
    : null;
  if (nodeProto && typeof nodeProto.getRootNode !== "function") {
    nodeProto.getRootNode = () => doc;
  }
  const testEnv = installTestEnv();
  const winRecord = globalThis.window as unknown as Record<string, unknown>;
  const domGlobal = globalThis as unknown as Record<string, unknown>;
  if (typeof domGlobal.Document !== "function") {
    domGlobal.Document = doc.constructor;
  }
  if (typeof domGlobal.ShadowRoot !== "function") {
    domGlobal.ShadowRoot = class {};
  }
  winRecord.Document = domGlobal.Document;
  winRecord.ShadowRoot = domGlobal.ShadowRoot;
  const rafShim = (cb: (ts: number) => void): number =>
    Number(globalThis.setTimeout(() => cb(Date.now()), 0));
  const cafShim = (id: number): void => {
    globalThis.clearTimeout(id);
  };

  domGlobal.requestAnimationFrame = rafShim;
  domGlobal.cancelAnimationFrame = cafShim;
  domGlobal.document = doc;
  winRecord.document = doc;
  winRecord.localStorage = testEnv.localStorage.api;
  winRecord.CSS = { supports: () => false };
  winRecord.scrollTo = () => undefined;
  winRecord.addEventListener = () => undefined;
  winRecord.removeEventListener = () => undefined;
  winRecord.getComputedStyle = () => ({ display: "block" });
  winRecord.setTimeout = globalThis.setTimeout;
  winRecord.clearTimeout = globalThis.clearTimeout;
  winRecord.requestAnimationFrame = rafShim;
  winRecord.cancelAnimationFrame = cafShim;
  winRecord.URL = URL;
  winRecord.confirm = () => true;
  winRecord.Element = domGlobal.Element;
  winRecord.HTMLElement = domGlobal.HTMLElement;
  winRecord.SVGElement = domGlobal.SVGElement;
  winRecord.Node = domGlobal.Node;
  winRecord.DocumentFragment = domGlobal.DocumentFragment;
  return testEnv;
}

async function mountAppShell(): Promise<MountedShell> {
  const root = domEnv.createMountPoint();
  const pinia = createPiniaFn();
  setActivePiniaFn(pinia);
  slotMountedCount = 0;

  const DummyWorkspace = defineComponentFn({
    name: "DummyWorkspace",
    setup() {
      slotMountedCount += 1;
      return () => hFn("div", { "data-testid": "workspace-slot" }, "工作台已就绪");
    },
  });

  const app = createAppFn({
    render: () =>
      hFn(
        AppShellComp,
        null,
        {
          default: () => hFn(DummyWorkspace),
        },
      ),
  });
  app.use(pinia);
  app.mount(root as unknown as Element);
  await flushAsync(10, nextTickFn);

  return {
    root,
    async unmount() {
      app.unmount();
      await flushAsync(3, nextTickFn);
    },
  };
}

before(async () => {
  installVueOverlayHooks();
  domEnv = installDomEnvironment();
  const [
    piniaMod,
    vueMod,
    clientMod,
    mcpMod,
    fbMod,
    authMod,
    toastMod,
    shareMod,
    messagesMod,
    shellMod,
    drawerMod,
  ] =
    await Promise.all([
      import("pinia"),
      import("vue"),
      import("@/api/client"),
      import("@/api/modules/mcp"),
      import("@/firebase"),
      import("@/stores/auth"),
      import("@/composables/useToast"),
      import("@/composables/useShareIngest"),
      import("@/tauri/messages"),
      import("@/components/layout/AppShell.vue"),
      import("@/components/auth/AccountStorageDrawer.vue"),
    ]);
  createPiniaFn = piniaMod.createPinia;
  setActivePiniaFn = piniaMod.setActivePinia;
  createAppFn = vueMod.createApp;
  defineComponentFn = vueMod.defineComponent;
  hFn = vueMod.h;
  nextTickFn = vueMod.nextTick;
  API_TOKEN_STORAGE_KEY = clientMod.API_TOKEN_STORAGE_KEY;
  ApiErrorCtor = clientMod.ApiError;
  AUTH_ERROR_CODES_VAL = clientMod.AUTH_ERROR_CODES;
  AUTH_ERROR_HEADER_VAL = clientMod.AUTH_ERROR_HEADER;
  clearApiTokenFn = clientMod.clearApiToken;
  fetchAuthStatusFn = clientMod.fetchAuthStatus;
  getApiTokenFn = clientMod.getApiToken;
  hasApiTokenFn = clientMod.hasApiToken;
  registerApiAuthProviderFn = clientMod.registerApiAuthProvider;
  registerDriveContextProviderFn = clientMod.registerDriveContextProvider;
  resetApiAuthRefreshCacheFn = clientMod.resetApiAuthRefreshCache;
  setApiBaseUrlFn = clientMod.setApiBaseUrl;
  setApiTokenFn = clientMod.setApiToken;
  setGatewayAuthModeFn = clientMod.setGatewayAuthMode;
  apiRequestFn = clientMod.apiRequest;
  apiDownloadBlobFn = clientMod.apiDownloadBlob;
  apiFetchTextFn = clientMod.apiFetchText;
  apiStreamSseFn = clientMod.apiStreamSse;
  mcpApiRef = mcpMod.mcpApi;
  firebaseAuthInstance = fbMod.auth;
  useAuthStoreFn = authMod.useAuthStore;
  useToastFn = toastMod.useToast;
  clearAllToastsFn = toastMod.clearAllToasts;
  resetShareIngestForTestsFn = shareMod.resetShareIngestForTests;
  mapCaptureErrorToUserMessageFn = messagesMod.mapCaptureErrorToUserMessage;
  AppShellComp = shellMod.default;
  AccountStorageDrawerComp = drawerMod.default;
});

beforeEach(() => {
  resetShareIngestForTestsFn();
  clearAllToastsFn();
  setGatewayAuthModeFn(null);
  registerApiAuthProviderFn(null);
  registerDriveContextProviderFn(null);
  resetApiAuthRefreshCacheFn();
  (firebaseAuthInstance as unknown as { currentUser: MockFirebaseUser | null }).currentUser = null;
  env = installCombinedEnv();
  env.setTauriRuntime(false);
  env.setEnv({});
  setActivePiniaFn(createPiniaFn());
});

afterEach(() => {
  resetShareIngestForTestsFn();
  clearAllToastsFn();
  setGatewayAuthModeFn(null);
  registerApiAuthProviderFn(null);
  registerDriveContextProviderFn(null);
  resetApiAuthRefreshCacheFn();
  (firebaseAuthInstance as unknown as { currentUser: MockFirebaseUser | null }).currentUser = null;
});

describe("Issue #40 前端鉴权状态探测、门禁阻断与双层 401/403 分流", () => {
  it("场景 1：auth_required=true 且无身份或令牌时阻断首屏业务并发请求，并在认证后自动恢复", async () => {
    const requestedPaths: string[] = [];
    env.setFetchHandler(async (url) => {
      requestedPaths.push(url);
      if (url === "/api/v1/auth/status") {
        return jsonResponse({
          auth_mode: "firebase_id_token",
          auth_required: true,
          methods: ["firebase_id_token"],
        });
      }
      return mockWorkspaceJson(url);
    });

    const mounted = await mountAppShell();
    try {
      assert.deepEqual(requestedPaths, ["/api/v1/auth/status"]);
      assert.equal(slotMountedCount, 0, "未认证前严禁挂载工作台视图插槽");

      // Firebase Auth 完成初始状态回调且未登录：由核验态切换至登录门禁卡片，仍零业务请求
      await env.emitAuthState(null);
      await flushAsync(8, nextTickFn);
      assert.deepEqual(requestedPaths, ["/api/v1/auth/status"]);
      const gate = mounted.root.querySelector('[data-testid="auth-gateway-gate"]');
      assert.ok(gate, "应展示纯中文登录门禁卡片");
      assert.ok(gate.textContent.includes("请先完成身份验证"));
      assert.ok(gate.textContent.includes("使用 Google 账号登录"));
      assert.equal(
        requestedPaths.some((p) => p.includes("/api/v1/drive/oauth/status")),
        false,
        "未认证前严禁请求 Drive OAuth 状态端点",
      );

      // 完成登录后自动恢复工作台并发加载
      const authStore = useAuthStoreFn();
      await env.emitAuthState(
        createTokenUser("uid-ok-1", "owner@example.com", async () => "demo-id-token-v1"),
      );
      await flushAsync(10, nextTickFn);

      assert.equal(authStore.canAccessWorkspace, true);
      assert.equal(slotMountedCount, 1);
      assert.equal(
        requestedPaths.some((p) => p.startsWith("/api/v1/documents")),
        true,
      );
      assert.equal(
        requestedPaths.some((p) => p.startsWith("/api/v1/wiki/")),
        true,
      );
      assert.equal(
        requestedPaths.some((p) => p.startsWith("/api/v1/ontology/")),
        true,
      );
      assert.equal(
        requestedPaths.some((p) => p.startsWith("/api/v1/conversations")),
        true,
      );
    } finally {
      await mounted.unmount();
    }
  });

  it("场景 1b：api_token 模式无静态令牌时阻断业务请求，通过门禁表单保存后自动恢复", async () => {
    const requestedPaths: string[] = [];
    env.setFetchHandler(async (url, init) => {
      requestedPaths.push(url);
      if (url === "/api/v1/auth/status") {
        assert.equal(headerValue(init?.headers, "Authorization"), "");
        return jsonResponse({
          auth_mode: "api_token",
          auth_required: true,
          methods: ["api_token"],
        });
      }
      return mockWorkspaceJson(url);
    });

    const mounted = await mountAppShell();
    try {
      assert.deepEqual(requestedPaths, ["/api/v1/auth/status"]);
      assert.equal(slotMountedCount, 0);

      const input = mounted.root.querySelector('input[name="api_token"]');
      const form = mounted.root.querySelector("form.f-auth-gate-form");
      assert.ok(input && form, "api_token 模式应展示静态令牌录入表单");
      assert.equal(input.getAttribute("type"), "password");

      input.value = "<demo-static-token>";
      input.dispatchEvent(new TestEvent("input", { bubbles: true }));
      form.dispatchEvent(new TestEvent("submit", { bubbles: true, cancelable: true }));
      await flushAsync(10, nextTickFn);

      assert.equal(slotMountedCount, 1);
      assert.equal(getApiTokenFn(), "<demo-static-token>");
      const docCall = env.fetchCalls.find((c) => c.url.startsWith("/api/v1/documents"));
      assert.ok(docCall);
      assert.equal(
        headerValue(docCall.init?.headers, "Authorization"),
        "Bearer <demo-static-token>",
      );
    } finally {
      await mounted.unmount();
    }
  });

  it("场景 2：open_local（auth_required=false）零门禁直接放行并刷新工作台", async () => {
    const requestedPaths: string[] = [];
    env.setFetchHandler(async (url) => {
      requestedPaths.push(url);
      if (url === "/api/v1/auth/status") {
        return jsonResponse({
          auth_mode: "open_local",
          auth_required: false,
          methods: [],
        });
      }
      return mockWorkspaceJson(url);
    });

    const mounted = await mountAppShell();
    try {
      assert.equal(mounted.root.querySelector('[data-testid="auth-gateway-gate"]'), null);
      assert.equal(slotMountedCount, 1);
      assert.equal(requestedPaths[0], "/api/v1/auth/status");
      assert.equal(
        requestedPaths.some((p) => p.startsWith("/api/v1/documents")),
        true,
      );
      assert.equal(
        requestedPaths.some((p) => p.startsWith("/api/v1/ontology/")),
        true,
      );
    } finally {
      await mounted.unmount();
    }
  });

  it("场景 3：3 个并发请求同时遭遇 401 firebase_token_expired 时严格单飞刷新 1 次并各重试 1 次", async () => {
    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("firebase_id_token");

    let activeToken = "expired-id-tok";
    let forceRefreshCount = 0;

    await env.emitAuthState(
      createTokenUser("uid-sf-1", "owner@example.com", async (force) => {
        if (force) {
          forceRefreshCount += 1;
          await new Promise<void>((resolve) => setTimeout(resolve, 25));
          activeToken = "fresh-id-tok";
        }
        return activeToken;
      }),
    );

    const perPathCount = new Map<string, number>();
    env.setFetchHandler(async (url, init) => {
      const count = (perPathCount.get(url) ?? 0) + 1;
      perPathCount.set(url, count);
      const authHeader = headerValue(init?.headers, "Authorization");
      if (authHeader !== "Bearer fresh-id-tok") {
        return authErrorResponse(401, AUTH_ERROR_CODES_VAL.firebaseTokenExpired, {
          detail: "Unauthorized",
          code: AUTH_ERROR_CODES_VAL.firebaseTokenExpired,
        });
      }
      return jsonResponse({ ok: true, path: url });
    });

    const results = await Promise.all([
      apiRequestFn<{ ok: boolean; path: string }>("/api/v1/documents"),
      apiRequestFn<{ ok: boolean; path: string }>("/api/v1/wiki/pages"),
      apiRequestFn<{ ok: boolean; path: string }>("/api/v2/ontologies/summary"),
    ]);

    assert.equal(forceRefreshCount, 1, "3 个并发过期请求仅允许触发 1 次 forceRefresh=true");
    assert.deepEqual(
      results.map((r) => r.ok),
      [true, true, true],
    );
    assert.equal(perPathCount.get("/api/v1/documents"), 2);
    assert.equal(perPathCount.get("/api/v1/wiki/pages"), 2);
    assert.equal(perPathCount.get("/api/v2/ontologies/summary"), 2);
  });

  it("场景 4：刷新失败或重试仍 401 时立即中止、零无限重试并提示重新登录", async () => {
    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("firebase_id_token");
    authStore.authMode = "firebase_id_token";
    authStore.authRequired = true;
    authStore.authMethods = ["firebase_id_token"];
    authStore.authStatusLoaded = true;

    // 子场景 A：刷新抛错
    let refreshCallsA = 0;
    await env.emitAuthState(
      createTokenUser("uid-fail-a", "owner@example.com", async (force) => {
        if (force) {
          refreshCallsA += 1;
          throw new Error("network down");
        }
        return "stale-tok-a";
      }),
    );

    let fetchCountA = 0;
    env.setFetchHandler(async () => {
      fetchCountA += 1;
      return authErrorResponse(401, AUTH_ERROR_CODES_VAL.firebaseTokenExpired, {
        detail: "Unauthorized",
        code: AUTH_ERROR_CODES_VAL.firebaseTokenExpired,
      });
    });

    await assert.rejects(() => apiRequestFn("/api/v1/documents"), (err: unknown) => {
      assert.ok(err instanceof ApiErrorCtor);
      assert.equal(err.status, 401);
      assertNoInternalCodeLeak(err.message);
      return true;
    });
    assert.equal(refreshCallsA, 1);
    assert.equal(fetchCountA, 1);
    assert.equal(authStore.gatewayReauthRequired, true);
    assert.ok(authStore.gatewayAuthError && authStore.gatewayAuthError.includes("重新"));
    assertNoInternalCodeLeak(authStore.gatewayAuthError);

    // 子场景 B：刷新成功但重试仍返回 401
    let refreshCallsB = 0;
    await env.emitAuthState(
      createTokenUser("uid-fail-b", "owner-b@example.com", async (force) => {
        if (force) {
          refreshCallsB += 1;
          return "still-bad-tok-b";
        }
        return "stale-tok-b";
      }),
    );

    let fetchCountB = 0;
    env.setFetchHandler(async () => {
      fetchCountB += 1;
      return authErrorResponse(401, AUTH_ERROR_CODES_VAL.apiAuthRequired, {
        detail: "Unauthorized",
        code: AUTH_ERROR_CODES_VAL.apiAuthRequired,
      });
    });

    await assert.rejects(() => apiRequestFn("/api/v1/documents"), (err: unknown) => {
      assert.ok(err instanceof ApiErrorCtor);
      assert.equal(err.status, 401);
      assertNoInternalCodeLeak(err.message);
      return true;
    });
    assert.equal(refreshCallsB, 1);
    assert.equal(fetchCountB, 2, "重试仍失败时不得继续循环");
    assert.equal(authStore.gatewayReauthRequired, true);
    assert.ok(authStore.gatewayAuthError !== null);
    assertNoInternalCodeLeak(authStore.gatewayAuthError);
  });

  it("场景 5：401 drive_auth_required（含响应头与仅响应体）绝不触发 Firebase 刷新", async () => {
    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("firebase_id_token");
    authStore.authMode = "firebase_id_token";
    authStore.authRequired = true;
    authStore.authMethods = ["firebase_id_token"];
    authStore.authStatusLoaded = true;

    let firebaseForceRefreshCalls = 0;
    await env.emitAuthState(
      createTokenUser("uid-drv-1", "owner@example.com", async (force) => {
        if (force) firebaseForceRefreshCalls += 1;
        return "valid-firebase-id-tok";
      }),
    );
    authStore.driveAccessToken = "expired-drive-tok";

    env.setFetchHandler(async () =>
      authErrorResponse(
        401,
        AUTH_ERROR_CODES_VAL.driveAuthRequired,
        {
          detail: {
            code: AUTH_ERROR_CODES_VAL.driveAuthRequired,
            message: "请先授权 Google Drive",
          },
        },
        true,
      ),
    );

    await assert.rejects(() => apiRequestFn("/api/v1/drive/storage/about"), (err: unknown) => {
      assert.ok(err instanceof ApiErrorCtor);
      assert.equal(err.status, 401);
      assert.equal(err.code, AUTH_ERROR_CODES_VAL.driveAuthRequired);
      return true;
    });

    assert.equal(firebaseForceRefreshCalls, 0, "Drive 401 绝不得触发 Firebase ID Token 刷新");
    assert.equal(authStore.driveAccessToken, null, "应清理失效的 Drive 访问令牌");
    assert.equal(authStore.gatewayReauthRequired, false, "不得误锁 Firebase 登录态");
    assert.equal(authStore.isGatewayForbidden, false);
    assert.ok(authStore.authError && authStore.authError.includes("Google Drive"));

    // 仅 JSON body detail.code 语义且无自定义响应头时同样严禁刷新 Firebase
    authStore.driveAccessToken = "expired-drive-tok-2";
    env.setFetchHandler(async () =>
      authErrorResponse(
        401,
        AUTH_ERROR_CODES_VAL.driveAuthRequired,
        {
          detail: {
            code: AUTH_ERROR_CODES_VAL.driveAuthRequired,
            message: "请先授权 Google Drive",
          },
        },
        false,
      ),
    );

    await assert.rejects(() => apiRequestFn("/api/v1/drive/storage/about"));
    assert.equal(firebaseForceRefreshCalls, 0);
    assert.equal(authStore.driveAccessToken, null);
    assert.equal(authStore.gatewayReauthRequired, false);
  });

  it("场景 6：403 firebase_user_forbidden 不重试并展示禁止态纯中文提示与切换账号按钮", async () => {
    let fetchCount = 0;
    let refreshCalls = 0;
    env.setFetchHandler(async (url) => {
      if (url === "/api/v1/auth/status") {
        return jsonResponse({
          auth_mode: "firebase_id_token",
          auth_required: true,
          methods: ["firebase_id_token"],
        });
      }
      fetchCount += 1;
      return authErrorResponse(403, AUTH_ERROR_CODES_VAL.firebaseUserForbidden, {
        detail: "Forbidden",
        code: AUTH_ERROR_CODES_VAL.firebaseUserForbidden,
      });
    });

    const mounted = await mountAppShell();
    try {
      const authStore = useAuthStoreFn();
      await env.emitAuthState(
        createTokenUser("uid-denied-1", "guest@example.com", async (force) => {
          if (force) refreshCalls += 1;
          return "guest-id-tok";
        }),
      );
      await flushAsync(10, nextTickFn);

      fetchCount = 0;
      await assert.rejects(() => apiRequestFn("/api/v1/documents"), (err: unknown) => {
        assert.ok(err instanceof ApiErrorCtor);
        assert.equal(err.status, 403);
        assert.equal(err.code, AUTH_ERROR_CODES_VAL.firebaseUserForbidden);
        assertNoInternalCodeLeak(err.message);
        return true;
      });
      await flushAsync(6, nextTickFn);

      assert.equal(fetchCount, 1, "403 禁止态严禁重试");
      assert.equal(refreshCalls, 0, "403 禁止态严禁触发令牌刷新");
      assert.equal(authStore.isGatewayForbidden, true);
      assert.ok(authStore.gatewayForbiddenMessage !== null);
      assert.ok(authStore.gatewayForbiddenMessage.includes("白名单"));
      assertNoInternalCodeLeak(authStore.gatewayForbiddenMessage);

      const gate = mounted.root.querySelector('[data-testid="auth-gateway-gate"]');
      assert.ok(gate, "403 禁止态应重新呈现门禁卡片");
      assert.ok(gate.textContent.includes("当前账号无权访问此实例"));
      assert.ok(gate.textContent.includes("切换 Google 账号"));
      assert.ok(gate.textContent.includes("退出当前账号"));
      assert.ok(gate.textContent.includes("guest@example.com"));
    } finally {
      await mounted.unmount();
    }
  });

  it("场景 7：/mcp、/mcp/sub、/health 与 /api/v1/auth/status 绝不注入 Firebase ID Token", async () => {
    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("firebase_id_token");
    await env.emitAuthState(
      createTokenUser("uid-iso-1", "owner@example.com", async () => "firebase-secret-jwt"),
    );

    let mcpForceRefreshCalls = 0;
    registerApiAuthProviderFn({
      getToken: async (force) => {
        if (force) mcpForceRefreshCalls += 1;
        return "firebase-secret-jwt";
      },
      onAuthFailure: () => {
        throw new Error("/mcp 401 不得触发网关重新登录回调");
      },
      onForbidden: () => {
        throw new Error("/mcp 不得触发网关禁止态回调");
      },
    });

    env.setFetchHandler(async (url, init) => {
      assert.notEqual(
        headerValue(init?.headers, "Authorization"),
        "Bearer firebase-secret-jwt",
        `边界端点 ${url} 严禁注入 Firebase ID Token`,
      );
      if (url === "/api/v1/auth/status") {
        return jsonResponse({
          auth_mode: "firebase_id_token",
          auth_required: true,
          methods: ["firebase_id_token"],
        });
      }
      if (url === "/mcp") {
        return authErrorResponse(401, AUTH_ERROR_CODES_VAL.apiAuthRequired, {
          detail: "Unauthorized",
          code: AUTH_ERROR_CODES_VAL.apiAuthRequired,
        });
      }
      return jsonResponse({ status: "ok" });
    });

    await fetchAuthStatusFn();
    await apiRequestFn("/health");
    await apiRequestFn("/mcp/probe");
    await assert.rejects(() => mcpApiRef.callTool("ontology_query_domains", {}));

    assert.equal(mcpForceRefreshCalls, 0);
  });

  it("场景 8：静态 api_token 读写、持久化、失效清理与清除无明文残留", async () => {
    assert.equal(hasApiTokenFn(), false);
    assert.equal(getApiTokenFn(), "");

    const saved = setApiTokenFn("  <demo-token-value>  ");
    assert.equal(saved, "<demo-token-value>");
    assert.equal(hasApiTokenFn(), true);
    assert.equal(env.localStorage.store.get(API_TOKEN_STORAGE_KEY), "<demo-token-value>");

    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("api_token");
    authStore.authMode = "api_token";
    authStore.authRequired = true;
    authStore.authMethods = ["api_token"];
    authStore.authStatusLoaded = true;
    assert.equal(authStore.saveApiToken("  <demo-token-2>  "), true);
    assert.equal(authStore.apiTokenConfigured, true);
    assert.equal(getApiTokenFn(), "<demo-token-2>");

    env.setFetchHandler(async (_url, init) => {
      assert.equal(headerValue(init?.headers, "Authorization"), "Bearer <demo-token-2>");
      return authErrorResponse(401, AUTH_ERROR_CODES_VAL.apiAuthRequired, {
        detail: "Unauthorized",
        code: AUTH_ERROR_CODES_VAL.apiAuthRequired,
      });
    });

    await assert.rejects(() => apiRequestFn("/api/v1/documents"), (err: unknown) => {
      assert.ok(err instanceof ApiErrorCtor);
      assert.equal(err.message.includes("<demo-token-2>"), false);
      assertNoInternalCodeLeak(err.message);
      return true;
    });

    assert.equal(hasApiTokenFn(), false, "静态令牌 401 失效后应自动清理");
    assert.equal(authStore.apiTokenConfigured, false);
    assert.equal(env.localStorage.store.has(API_TOKEN_STORAGE_KEY), false);

    // 显式写入并清除验证无残留
    setApiTokenFn("<demo-token-3>");
    clearApiTokenFn();
    assert.equal(getApiTokenFn(), "");
    assert.equal(env.localStorage.store.has(API_TOKEN_STORAGE_KEY), false);
    authStore.saveApiToken("<demo-token-4>");
    authStore.removeApiToken();
    assert.equal(hasApiTokenFn(), false);
  });

  it("补充：Tauri Android 原生登录返回的 idToken 经 signInWithCredential 衔接 Firebase ID Token 注入", async () => {
    env.setTauriRuntime(true);
    env.setEnv({
      VITE_GOOGLE_ANDROID_OAUTH_CLIENT_ID: "1234567890-validclient.apps.googleusercontent.com",
      VITE_API_BASE_URL: "https://cloudrun.example.com",
    });

    env.setInvokeHandler(async (command) => {
      if (command === "oauth_sign_in_google") {
        return {
          accessToken: "mock-drive-access-token",
          idToken: "mock-google-id-token",
          expiresAtMs: Date.now() + 3600_000,
          email: "native@example.com",
        };
      }
      if (command === "oauth_get_valid_access_token") {
        return {
          accessToken: "mock-drive-access-token",
          expiresAtMs: Date.now() + 3600_000,
        };
      }
      throw { code: "unknown", message: command };
    });

    env.setFirebaseCredentialHandler(async () => ({
      user: createTokenUser("uid-tauri-fb-1", "native@example.com", async () => "tauri-firebase-jwt"),
    }));

    env.setFetchHandler(async () => jsonResponse({ items: [] }));

    const authStore = useAuthStoreFn();
    setGatewayAuthModeFn("firebase_id_token");
    authStore.authMode = "firebase_id_token";
    authStore.authRequired = true;
    authStore.authMethods = ["firebase_id_token"];
    authStore.authStatusLoaded = true;

    const ok = await authStore.signInWithGoogle("drive");
    assert.equal(ok, true);
    assert.equal(env.lastCredential()?.idToken, "mock-google-id-token");

    await apiRequestFn("/api/v1/documents");
    const docCall = env.fetchCalls.find((c) => c.url.endsWith("/api/v1/documents"));
    assert.ok(docCall);
    assert.equal(
      headerValue(docCall.init?.headers, "Authorization"),
      "Bearer tauri-firebase-jwt",
    );
    assert.equal(
      headerValue(docCall.init?.headers, "X-DocTor-Drive-Token"),
      "mock-drive-access-token",
    );
  });

  it("回归 1（P0-1）：auth/status 超时、断网、5xx、非 JSON 与畸形 JSON 严格 Fail-Closed 并支持重新探测恢复", async () => {
    const failureCases: Array<{ name: string; handler: () => Promise<Response> }> = [
      {
        name: "断网异常",
        handler: async () => {
          throw new TypeError("Failed to fetch");
        },
      },
      {
        name: "超时 AbortError",
        handler: async () => {
          const err = new Error("The operation was aborted.");
          err.name = "AbortError";
          throw err;
        },
      },
      {
        name: "HTTP 503",
        handler: async () => new Response("Service Unavailable", { status: 503 }),
      },
      {
        name: "HTTP 200 非 JSON HTML",
        handler: async () =>
          new Response("<html>gateway error</html>", {
            status: 200,
            headers: { "content-type": "text/html" },
          }),
      },
      {
        name: "畸形 JSON：未知 auth_mode",
        handler: async () =>
          jsonResponse({ auth_mode: "unknown_mode", auth_required: false, methods: [] }),
      },
      {
        name: "畸形 JSON：缺少 auth_required",
        handler: async () => jsonResponse({ auth_mode: "open_local", methods: [] }),
      },
      {
        name: "畸形 JSON：methods 非数组",
        handler: async () =>
          jsonResponse({ auth_mode: "api_token", auth_required: true, methods: "api_token" }),
      },
      {
        name: "畸形 JSON：auth_required=true 但 methods 为空",
        handler: async () =>
          jsonResponse({ auth_mode: "firebase_id_token", auth_required: true, methods: [] }),
      },
      {
        name: "畸形 JSON：顶层数组",
        handler: async () => jsonResponse([]),
      },
    ];

    for (const tc of failureCases) {
      env.setFetchHandler(tc.handler);
      await assert.rejects(() => fetchAuthStatusFn(), `${tc.name} 必须抛出异常（Fail-Closed）`);
    }

    // UI 端到端验证：503 探测失败阻断首屏并发请求，且账号抽屉不误显「本地免鉴权模式」
    const requestedPaths: string[] = [];
    let recover = false;
    env.setFetchHandler(async (url) => {
      requestedPaths.push(url);
      if (url === "/api/v1/auth/status") {
        if (!recover) {
          return new Response("Service Unavailable", { status: 503 });
        }
        return jsonResponse({
          auth_mode: "open_local",
          auth_required: false,
          methods: [],
        });
      }
      return mockWorkspaceJson(url);
    });

    const mounted = await mountAppShell();
    try {
      const authStore = useAuthStoreFn();
      assert.deepEqual(requestedPaths, ["/api/v1/auth/status"]);
      assert.equal(slotMountedCount, 0, "探测失败严禁挂载工作台视图");
      assert.equal(authStore.authStatusFailed, true);
      assert.equal(authStore.authStatusLoaded, false);
      assert.equal(authStore.authMode, null);
      assert.equal(authStore.isGatewayBlocked, true);
      assert.equal(authStore.canAccessWorkspace, false);

      const gate = mounted.root.querySelector('[data-testid="auth-gateway-gate"]');
      assert.ok(gate, "探测失败应展示门禁失败卡片");
      assert.ok(gate.textContent.includes("探测失败"));
      assert.ok(gate.textContent.includes("无法确认服务端鉴权状态"));
      assert.ok(gate.textContent.includes("重新探测"));
      assert.ok(gate.textContent.includes("检查云端服务地址与账号设置"));
      assertNoInternalCodeLeak(gate.textContent);

      // 验证抽屉徽章不误显「本地免鉴权模式」
      authStore.accountDrawerOpen = true;
      await flushAsync(6, nextTickFn);
      const badgeSection =
        domEnv.document.querySelector('[data-testid="gateway-auth-mode-section"]') ??
        mounted.root.querySelector('[data-testid="gateway-auth-mode-section"]');
      assert.ok(badgeSection, "账号抽屉应渲染服务端鉴权模式区块");
      assert.ok(badgeSection.textContent.includes("探测失败（状态未知）"));
      assert.equal(badgeSection.textContent.includes("本地免鉴权模式"), false);

      // 点击「重新探测」恢复服务后自动进入工作台
      recover = true;
      authStore.accountDrawerOpen = false;
      await flushAsync(4, nextTickFn);
      const retryBtn = Array.from(gate.querySelectorAll("button")).find((btn) =>
        btn.textContent.includes("重新探测"),
      );
      assert.ok(retryBtn, "门禁卡片应提供重新探测按钮");
      retryBtn.dispatchEvent(new TestEvent("click", { bubbles: true }));
      await flushAsync(10, nextTickFn);

      assert.equal(authStore.authStatusFailed, false);
      assert.equal(authStore.authStatusLoaded, true);
      assert.equal(authStore.canAccessWorkspace, true);
      assert.equal(slotMountedCount, 1);
      assert.equal(
        requestedPaths.some((p) => p.startsWith("/api/v1/documents")),
        true,
      );
    } finally {
      await mounted.unmount();
    }
  });

  it("回归 2（P0-2）：路径归一化、前缀/同源校验与严格白名单隔离（含 /mcp 变体与外部 URL）", async () => {
    env.setEnv({ VITE_API_BASE_URL: "https://gateway.example.com/doc-tor" });
    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("firebase_id_token");
    authStore.authMode = "firebase_id_token";
    authStore.authRequired = true;
    authStore.authMethods = ["firebase_id_token"];
    authStore.authStatusLoaded = true;

    let refreshCount = 0;
    let failureCount = 0;
    let forbiddenCount = 0;
    await env.emitAuthState(
      createTokenUser("uid-path-1", "owner@example.com", async (force) => {
        if (force) refreshCount += 1;
        return "firebase-path-jwt";
      }),
    );
    registerApiAuthProviderFn({
      getToken: async (force) => {
        if (force) refreshCount += 1;
        return "firebase-path-jwt";
      },
      onAuthFailure: () => {
        failureCount += 1;
      },
      onForbidden: () => {
        forbiddenCount += 1;
      },
    });
    registerDriveContextProviderFn({
      priority: "web",
      getHeaders: () => ({ "X-DocTor-Drive-Token": "drive-secret-token" }),
    });

    const isolatedPaths = [
      "//mcp",
      "/MCP",
      "https://gateway.example.com/doc-tor/mcp",
      "https://gateway.example.com/doc-tor//MCP/?a=1",
      "/health/",
      "/api/v1/auth/status/",
      "/api/v1/drive/oauth/callback/",
      "https://other.example.com/api/v1/documents",
      "https://gateway.example.com/other-app/api/v1/documents",
      "/static/app.js",
    ];
    const mcp401Paths = new Set([
      "//mcp",
      "/MCP",
      "https://gateway.example.com/doc-tor/mcp",
      "https://gateway.example.com/doc-tor//MCP/?a=1",
    ]);

    const observed = new Map<string, { auth: string; drive: string }>();
    env.setFetchHandler(async (url, init) => {
      observed.set(url, {
        auth: headerValue(init?.headers, "Authorization"),
        drive: headerValue(init?.headers, "X-DocTor-Drive-Token"),
      });
      if (url.toLowerCase().includes("/mcp")) {
        return authErrorResponse(401, AUTH_ERROR_CODES_VAL.apiAuthRequired, {
          detail: "Unauthorized",
          code: AUTH_ERROR_CODES_VAL.apiAuthRequired,
        });
      }
      return jsonResponse({ ok: true });
    });

    for (const p of isolatedPaths) {
      if (mcp401Paths.has(p)) {
        await assert.rejects(() => apiRequestFn(p));
      } else {
        await apiRequestFn(p);
      }
    }

    for (const call of env.fetchCalls) {
      assert.equal(
        headerValue(call.init?.headers, "Authorization"),
        "",
        `隔离或外部地址 ${call.url} 严禁注入 Authorization`,
      );
      assert.equal(
        headerValue(call.init?.headers, "X-DocTor-Drive-Token"),
        "",
        `隔离或外部地址 ${call.url} 严禁注入 X-DocTor-Drive-Token`,
      );
    }
    assert.equal(refreshCount, 0, "/mcp 变体 401 不得触发 Firebase 刷新");
    assert.equal(failureCount, 0, "/mcp 变体 401 不得锁定工作台");
    assert.equal(forbiddenCount, 0);

    // 验证同源同前缀合法 API 地址正常注入网关令牌与 Drive 头
    env.resetCounters();
    await apiRequestFn("https://gateway.example.com/doc-tor/api/v1/documents");
    await apiRequestFn("/api/v1/documents");
    assert.equal(env.fetchCalls.length, 2);
    for (const call of env.fetchCalls) {
      assert.equal(
        headerValue(call.init?.headers, "Authorization"),
        "Bearer firebase-path-jwt",
      );
      assert.equal(
        headerValue(call.init?.headers, "X-DocTor-Drive-Token"),
        "drive-secret-token",
      );
    }
    assert.ok(observed.size >= isolatedPaths.length);

    // 验证未配置 VITE_API_BASE_URL 时，裸协议相对地址一律按外部地址拦截，严禁注入令牌
    env.setEnv({});
    env.resetCounters();
    await apiRequestFn("//api/v1/documents");
    await apiRequestFn("//evil.example.com/api/v1/documents");
    assert.equal(env.fetchCalls.length, 2);
    for (const call of env.fetchCalls) {
      assert.equal(
        headerValue(call.init?.headers, "Authorization"),
        "",
        `协议相对地址 ${call.url} 严禁注入 Authorization`,
      );
      assert.equal(
        headerValue(call.init?.headers, "X-DocTor-Drive-Token"),
        "",
        `协议相对地址 ${call.url} 严禁注入 X-DocTor-Drive-Token`,
      );
    }
  });

  it("回归 3（P1-4 / P2-1）：全请求出口单飞刷新重试、BodyInit 透传与 ReadableStream 禁止重试", async () => {
    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("firebase_id_token");
    authStore.authMode = "firebase_id_token";
    authStore.authRequired = true;
    authStore.authMethods = ["firebase_id_token"];
    authStore.authStatusLoaded = true;

    let currentToken = "stale-multi-exit-tok";
    let forceRefreshCount = 0;
    await env.emitAuthState(
      createTokenUser("uid-exit-1", "owner@example.com", async (force) => {
        if (force) {
          forceRefreshCount += 1;
          await new Promise<void>((resolve) => setTimeout(resolve, 20));
          currentToken = "fresh-multi-exit-tok";
        }
        return currentToken;
      }),
    );

    const perUrlCount = new Map<string, number>();
    env.setFetchHandler(async (url, init) => {
      perUrlCount.set(url, (perUrlCount.get(url) ?? 0) + 1);
      if (headerValue(init?.headers, "Authorization") !== "Bearer fresh-multi-exit-tok") {
        return authErrorResponse(401, AUTH_ERROR_CODES_VAL.firebaseTokenExpired, {
          detail: "Unauthorized",
          code: AUTH_ERROR_CODES_VAL.firebaseTokenExpired,
        });
      }
      if (url === "/api/v1/chat/stream") {
        const encoder = new TextEncoder();
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(encoder.encode('event: done\ndata: {"ok":true}\n\n'));
            controller.close();
          },
        });
        return new Response(stream, {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        });
      }
      if (url === "/api/v1/export/archive") {
        return new Response("zip-bytes", {
          status: 200,
          headers: {
            "content-type": "application/zip",
            "content-disposition": 'attachment; filename="archive.zip"',
          },
        });
      }
      if (url === "/api/v1/export/yaml") {
        return new Response("name: demo\n", {
          status: 200,
          headers: {
            "content-type": "text/yaml; charset=utf-8",
            "content-disposition": 'attachment; filename="model.yaml"',
          },
        });
      }
      return jsonResponse({ ok: true });
    });

    const fd = new FormData();
    fd.append("title", "测试上传");
    const sseEvents: Array<{ event: string; data: unknown }> = [];

    const [, blobRes, textRes, uploadRes] = await Promise.all([
      apiStreamSseFn("/api/v1/chat/stream", { prompt: "你好" }, (evt) => sseEvents.push(evt)),
      apiDownloadBlobFn("/api/v1/export/archive", "fallback.zip", undefined, {
        triggerDownload: false,
      }),
      apiFetchTextFn("/api/v1/export/yaml", "fallback.yaml"),
      apiRequestFn<{ ok: boolean }>("/api/v1/documents/upload", { method: "POST", body: fd }),
    ]);

    assert.equal(forceRefreshCount, 1, "4 类不同出口并发过期应复用 1 次单飞刷新");
    assert.equal(sseEvents.length, 1);
    assert.equal(sseEvents[0]?.event, "done");
    assert.equal(blobRes.filename, "archive.zip");
    assert.equal(textRes.filename, "model.yaml");
    assert.equal(textRes.content, "name: demo\n");
    assert.equal(uploadRes.ok, true);
    assert.equal(perUrlCount.get("/api/v1/chat/stream"), 2);
    assert.equal(perUrlCount.get("/api/v1/export/archive"), 2);
    assert.equal(perUrlCount.get("/api/v1/export/yaml"), 2);
    assert.equal(perUrlCount.get("/api/v1/documents/upload"), 2);

    // 验证 P2-1：Blob、URLSearchParams、Uint8Array 直接透传，不误设 JSON Content-Type
    env.resetCounters();
    await apiRequestFn("/api/v1/upload/blob", {
      method: "POST",
      body: new Blob(["hello"], { type: "text/plain" }),
    });
    await apiRequestFn("/api/v1/upload/form-params", {
      method: "POST",
      body: new URLSearchParams({ a: "1" }),
    });
    await apiRequestFn("/api/v1/upload/bytes", {
      method: "POST",
      body: new Uint8Array([1, 2, 3]),
    });
    for (const call of env.fetchCalls) {
      assert.equal(headerValue(call.init?.headers, "Content-Type"), "");
      assert.equal(typeof call.init?.body === "string", false);
    }

    // 验证 P2-1：ReadableStream 请求体 401 仅刷新令牌但绝不重试二次 fetch
    env.resetCounters();
    currentToken = "stale-stream-tok";
    let streamFetchCount = 0;
    let streamRefreshCount = 0;
    registerApiAuthProviderFn({
      getToken: async (force) => {
        if (force) {
          streamRefreshCount += 1;
          currentToken = "refreshed-after-stream";
        }
        return currentToken;
      },
    });
    env.setFetchHandler(async () => {
      streamFetchCount += 1;
      return authErrorResponse(401, AUTH_ERROR_CODES_VAL.firebaseTokenExpired, {
        detail: "Unauthorized",
        code: AUTH_ERROR_CODES_VAL.firebaseTokenExpired,
      });
    });

    const uploadStream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new Uint8Array([1, 2, 3]));
        controller.close();
      },
    });
    await assert.rejects(
      () =>
        apiRequestFn("/api/v1/upload/stream", {
          method: "POST",
          body: uploadStream,
        }),
      (err: unknown) => err instanceof ApiErrorCtor && err.status === 401,
    );
    assert.equal(streamRefreshCount, 1);
    assert.equal(streamFetchCount, 1, "ReadableStream 请求体禁止二次重试");
  });

  it("回归 4（P1-1）：跨实例切换与重探彻底清除旧 403 锁死态与单飞缓存", async () => {
    env.setFetchHandler(async (url) => {
      if (url === "https://instance-a.example.com/api/v1/auth/status") {
        return jsonResponse({
          auth_mode: "firebase_id_token",
          auth_required: true,
          methods: ["firebase_id_token"],
        });
      }
      if (url === "https://instance-b.example.com/api/v1/auth/status") {
        return jsonResponse({
          auth_mode: "api_token",
          auth_required: true,
          methods: ["api_token"],
        });
      }
      if (url === "https://instance-c.example.com/api/v1/auth/status") {
        return new Response("Service Unavailable", { status: 503 });
      }
      if (url === "/api/v1/auth/status") {
        return jsonResponse({
          auth_mode: "firebase_id_token",
          auth_required: true,
          methods: ["firebase_id_token"],
        });
      }
      if (url.includes("/api/v1/documents") && !url.includes("instance-b")) {
        return authErrorResponse(403, AUTH_ERROR_CODES_VAL.firebaseUserForbidden, {
          detail: "Forbidden",
          code: AUTH_ERROR_CODES_VAL.firebaseUserForbidden,
        });
      }
      return mockWorkspaceJson(url);
    });

    const mounted = await mountAppShell();
    try {
      const authStore = useAuthStoreFn();
      await env.emitAuthState(
        createTokenUser("uid-switch-1", "guest@example.com", async () => "tok-inst-a"),
      );
      await flushAsync(8, nextTickFn);

      await assert.rejects(() => apiRequestFn("/api/v1/documents"));
      await flushAsync(6, nextTickFn);
      assert.equal(authStore.isGatewayForbidden, true);
      assert.equal(authStore.onboardingOpen, false);

      // 切换至 api_token 实例 B：旧 403 锁死态必须彻底清除，展示静态令牌输入框
      setApiBaseUrlFn("https://instance-b.example.com");
      await authStore.probeAuthStatus("https://instance-b.example.com");
      await flushAsync(8, nextTickFn);
      assert.equal(authStore.isGatewayForbidden, false);
      assert.equal(authStore.gatewayReauthRequired, false);
      assert.equal(authStore.gatewayAuthError, null);
      assert.equal(authStore.authMode, "api_token");
      assert.ok(mounted.root.querySelector('input[name="api_token"]'), "应展示静态令牌录入框");

      assert.equal(authStore.saveApiToken("<instance-b-token>"), true);
      await flushAsync(8, nextTickFn);
      assert.equal(authStore.canAccessWorkspace, true);
      assert.ok(mounted.root.querySelector('[data-testid="workspace-slot"]'));
      assert.equal(slotMountedCount, 2, "切换至实例 B 并保存令牌后应重新挂载工作台插槽");

      // 再切换至返回 503 的实例 C：严禁沿用旧实例可访问态
      setApiBaseUrlFn("https://instance-c.example.com");
      await authStore.probeAuthStatus("https://instance-c.example.com");
      await flushAsync(6, nextTickFn);
      assert.equal(authStore.authStatusFailed, true);
      assert.equal(authStore.authStatusLoaded, false);
      assert.equal(authStore.authMode, null);
      assert.equal(authStore.isGatewayBlocked, true);
      assert.equal(authStore.canAccessWorkspace, false);
    } finally {
      await mounted.unmount();
    }
  });

  it("回归 5（P1-2 / P1-3 / P2-2 / P2-3）：阻断期零偷跑、Web 登录错误中文映射、顶栏禁用与错误文案细分", async () => {
    // 5a. visibilitychange 回切在阻断态零 consume_pending_share 且零业务请求
    env.setTauriRuntime(true);
    env.setEnv({ VITE_API_BASE_URL: "https://cloudrun.example.com" });
    const reqUrls: string[] = [];
    env.setFetchHandler(async (url) => {
      reqUrls.push(url);
      if (url.endsWith("/api/v1/auth/status")) {
        return jsonResponse({
          auth_mode: "firebase_id_token",
          auth_required: true,
          methods: ["firebase_id_token"],
        });
      }
      return mockWorkspaceJson(url);
    });
    env.setInvokeHandler(async (cmd) => {
      if (cmd === "consume_pending_share") {
        return { url: "https://example.com/a", text: "", title: "A" };
      }
      throw { code: "not_implemented", message: cmd };
    });

    const mountedBlocked = await mountAppShell();
    try {
      await env.emitAuthState(null);
      await flushAsync(6, nextTickFn);
      const searchBtn = mountedBlocked.root.querySelector("button.f-search-trigger");
      assert.ok(searchBtn && searchBtn.disabled, "门禁阻断期顶栏搜索按钮应禁用");
      const addBtns = mountedBlocked.root.querySelectorAll('button[aria-label="添加文档"]');
      for (const btn of addBtns) {
        assert.equal(btn.disabled, true, "门禁阻断期移动端添加按钮应禁用");
      }

      simulatedVisibilityState = "hidden";
      domEnv.document.dispatchEvent(new TestEvent("visibilitychange"));
      simulatedVisibilityState = "visible";
      domEnv.document.dispatchEvent(new TestEvent("visibilitychange"));
      await flushAsync(8, nextTickFn);

      assert.equal(
        env.invokeCalls.some((c) => c.command === "consume_pending_share"),
        false,
        "阻断态切回前台严禁提前消费原生待处理分享",
      );
      assert.deepEqual(reqUrls, ["https://cloudrun.example.com/api/v1/auth/status"]);
    } finally {
      await mountedBlocked.unmount();
    }

    // 5b. Tauri 未配置云端服务地址时严禁挂载业务视图插槽
    env.resetCounters();
    env.setTauriRuntime(true);
    env.setEnv({});
    const unconfiguredPaths: string[] = [];
    env.setFetchHandler(async (url) => {
      unconfiguredPaths.push(url);
      return mockWorkspaceJson(url);
    });
    const mountedUnconfigured = await mountAppShell();
    try {
      assert.equal(slotMountedCount, 0, "Tauri 未配置云端地址时严禁挂载业务插槽");
      assert.deepEqual(unconfiguredPaths, []);
    } finally {
      await mountedUnconfigured.unmount();
    }

    // 5c. Web 端门禁登录失败不泄露 auth/ 英文异常码，并验证错误文案细分
    env.resetCounters();
    env.setTauriRuntime(false);
    env.setEnv({});
    const authStore = useAuthStoreFn();
    const errorCodes = [
      "auth/popup-closed-by-user",
      "auth/popup-blocked",
      "auth/network-request-failed",
    ];
    for (const code of errorCodes) {
      env.setFirebasePopupHandler(async () => {
        const err = new Error(`Firebase: Error (${code}).`) as Error & { code: string };
        err.code = code;
        throw err;
      });
      const ok = await authStore.signInWithGoogle("drive");
      assert.equal(ok, false);
      assert.ok(authStore.authError && authStore.authError.length > 0);
      assertNoInternalCodeLeak(authStore.authError);
    }

    // reconnectDrive 未返回 Drive 访问令牌时返回纯中文
    env.setFirebasePopupHandler(async () => ({
      user: {
        uid: "uid-no-drv",
        displayName: "测试成员",
        email: "owner@example.com",
        photoURL: "",
      },
      credential: { accessToken: null },
    }));
    const reconnected = await authStore.reconnectDrive("drive");
    assert.equal(reconnected, false);
    assert.ok(authStore.authError && authStore.authError.includes("Drive"));
    assertNoInternalCodeLeak(authStore.authError);

    // P2-3：api_token 模式下 api_auth_required 映射为令牌提示；drive_auth_required 中文兜底
    setGatewayAuthModeFn("api_token");
    env.setFetchHandler(async () =>
      authErrorResponse(401, AUTH_ERROR_CODES_VAL.apiAuthRequired, {
        detail: "Unauthorized",
        code: AUTH_ERROR_CODES_VAL.apiAuthRequired,
      }),
    );
    await assert.rejects(() => apiRequestFn("/api/v1/documents"), (err: unknown) => {
      assert.ok(err instanceof ApiErrorCtor);
      assert.ok(err.message.includes("接口访问令牌"));
      assertNoInternalCodeLeak(err.message);
      const presented = mapCaptureErrorToUserMessageFn(err, (zh) => zh);
      assert.ok(presented.message.includes("接口访问令牌"));
      assertNoInternalCodeLeak(presented.message);
      return true;
    });

    env.setFetchHandler(async () =>
      new Response(JSON.stringify({ detail: "Google Drive auth required" }), {
        status: 401,
        headers: {
          "content-type": "Application/Problem+JSON",
          [AUTH_ERROR_HEADER_VAL]: AUTH_ERROR_CODES_VAL.driveAuthRequired,
        },
      }),
    );
    await assert.rejects(() => apiRequestFn("/api/v1/drive/files"), (err: unknown) => {
      assert.ok(err instanceof ApiErrorCtor);
      assert.ok(err.message.includes("Google Drive"));
      assertNoInternalCodeLeak(err.message);
      return true;
    });
  });

  it("回归 6（NEW-P0-1）：反斜杠协议相对 URL、userinfo 与编码斜杠穿越全拦截且正常编码路径放行", async () => {
    const authStore = useAuthStoreFn();
    authStore.init();
    setGatewayAuthModeFn("firebase_id_token");
    authStore.authMode = "firebase_id_token";
    authStore.authRequired = true;
    authStore.authMethods = ["firebase_id_token"];
    authStore.authStatusLoaded = true;

    let refreshCount = 0;
    let failureCount = 0;
    let forbiddenCount = 0;

    registerApiAuthProviderFn({
      getToken: async (force) => {
        if (force) refreshCount += 1;
        return "firebase-guard-jwt";
      },
      onAuthFailure: () => {
        failureCount += 1;
      },
      onForbidden: () => {
        forbiddenCount += 1;
      },
    });
    registerDriveContextProviderFn({
      priority: "web",
      getHeaders: () => ({ "X-DocTor-Drive-Token": "drive-guard-token" }),
    });

    const blockedTargets = [
      "/\\evil.com/api/v1/documents",
      "\\/evil.com/api/v1/documents",
      "\\\\evil.com/api/v1/documents",
      "https://user:pass@app.example.com/api/v1/documents",
      "/api/v1/..%2f..%2fmcp",
      "https://app.example.com/api/v1/..%2f..%2fmcp",
      "/api/v1/..%5c..%5cmcp",
      "/api/v1/..%252f..%252fmcp",
    ];
    const allowedTargets = [
      "/api/v1/wiki/pages/%E6%A6%82%E8%A7%88",
      "/api/v1/documents/a%2Fb",
    ];

    const envModes: Array<{ name: string; env: Record<string, string | undefined> }> = [
      { name: "未配置基准地址", env: {} },
      { name: "已配置基准地址", env: { VITE_API_BASE_URL: "https://app.example.com" } },
    ];

    for (const mode of envModes) {
      env.setEnv(mode.env);
      env.resetCounters();
      env.setFetchHandler(async () =>
        authErrorResponse(401, AUTH_ERROR_CODES_VAL.apiAuthRequired, {
          detail: "Unauthorized",
          code: AUTH_ERROR_CODES_VAL.apiAuthRequired,
        }),
      );

      for (const target of blockedTargets) {
        await assert.rejects(() => apiRequestFn(target));
      }
      assert.equal(env.fetchCalls.length, blockedTargets.length, `${mode.name} 下应均无重试`);
      for (const call of env.fetchCalls) {
        assert.equal(
          headerValue(call.init?.headers, "Authorization"),
          "",
          `${mode.name} 下危险目标 ${call.url} 严禁注入 Authorization`,
        );
        assert.equal(
          headerValue(call.init?.headers, "X-DocTor-Drive-Token"),
          "",
          `${mode.name} 下危险目标 ${call.url} 严禁注入 X-DocTor-Drive-Token`,
        );
      }
      assert.equal(refreshCount, 0, `${mode.name} 下危险目标 401 不得触发刷新`);
      assert.equal(failureCount, 0, `${mode.name} 下危险目标 401 不得锁定工作台`);
      assert.equal(forbiddenCount, 0, `${mode.name} 下危险目标不得触发禁止态`);

      // 正向验证：正常编码中文与路径段内 %2F 仍属于合法业务接口并正常注入令牌
      env.resetCounters();
      env.setFetchHandler(async () => jsonResponse({ ok: true }));
      for (const target of allowedTargets) {
        await apiRequestFn(target);
      }
      assert.equal(env.fetchCalls.length, allowedTargets.length);
      for (const call of env.fetchCalls) {
        assert.equal(
          headerValue(call.init?.headers, "Authorization"),
          "Bearer firebase-guard-jwt",
          `${mode.name} 下合法目标 ${call.url} 应注入 Authorization`,
        );
        assert.equal(
          headerValue(call.init?.headers, "X-DocTor-Drive-Token"),
          "drive-guard-token",
          `${mode.name} 下合法目标 ${call.url} 应注入 Drive 头`,
        );
      }
    }
  });

  it("回归 7（NEW-P1-1）：配置 VITE_API_BASE_URL 时恢复默认地址探测真实默认地址并准确反馈成败", async () => {
    const defaultBase = "https://default.example.com";
    const customBase = "https://custom.example.com";
    env.setEnv({ VITE_API_BASE_URL: defaultBase });
    setApiBaseUrlFn(customBase);

    const probedUrls: string[] = [];
    let shouldFail = false;
    env.setFetchHandler(async (url) => {
      if (url.endsWith("/api/v1/auth/status")) {
        probedUrls.push(url);
        if (shouldFail) {
          return new Response("Service Unavailable", { status: 503 });
        }
        return jsonResponse({
          auth_mode: "open_local",
          auth_required: false,
          methods: [],
        });
      }
      return jsonResponse({ ok: true });
    });

    const root = domEnv.createMountPoint();
    const pinia = createPiniaFn();
    setActivePiniaFn(pinia);
    let syncedCount = 0;

    const app = createAppFn({
      render: () =>
        hFn(AccountStorageDrawerComp, {
          onSynced: () => {
            syncedCount += 1;
          },
        }),
    });
    app.use(pinia);
    app.mount(root as unknown as Element);

    try {
      const authStore = useAuthStoreFn();
      const toast = useToastFn();
      authStore.accountDrawerOpen = true;
      await flushAsync(8, nextTickFn);

      const urlInput =
        domEnv.document.querySelector("#cloud-api-base-url") ??
        root.querySelector("#cloud-api-base-url");
      assert.ok(urlInput, "抽屉应渲染云端服务地址输入框");
      assert.equal(urlInput.value, customBase);

      const findResetBtn = () =>
        Array.from(domEnv.document.querySelectorAll("button"))
          .concat(Array.from(root.querySelectorAll("button")))
          .find((btn) => btn.textContent.includes("恢复默认"));

      // 子场景 A：探测环境默认地址成功，输入框回填为 defaultBase 并触发 synced
      const resetBtnA = findResetBtn();
      assert.ok(resetBtnA, "应提供恢复默认按钮");
      resetBtnA.dispatchEvent(new TestEvent("click", { bubbles: true }));
      await flushAsync(10, nextTickFn);

      assert.deepEqual(probedUrls, [`${defaultBase}/api/v1/auth/status`]);
      assert.equal(urlInput.value, defaultBase);
      assert.equal(authStore.authStatusFailed, false);
      assert.equal(authStore.canAccessWorkspace, true);
      assert.equal(syncedCount, 1);
      assert.equal(
        toast.toasts.value.some((item) => item.severity === "info" && item.message.includes(defaultBase)),
        true,
      );

      // 子场景 B：再次写入自定义地址后恢复默认，但默认地址返回 503，应 Fail-Closed 且不触发 synced
      clearAllToastsFn();
      setApiBaseUrlFn(customBase);
      authStore.accountDrawerOpen = false;
      await flushAsync(4, nextTickFn);
      authStore.accountDrawerOpen = true;
      await flushAsync(6, nextTickFn);
      syncedCount = 0;
      probedUrls.length = 0;
      shouldFail = true;

      const resetBtnB = findResetBtn();
      assert.ok(resetBtnB);
      resetBtnB.dispatchEvent(new TestEvent("click", { bubbles: true }));
      await flushAsync(10, nextTickFn);

      assert.deepEqual(probedUrls, [`${defaultBase}/api/v1/auth/status`]);
      assert.equal(urlInput.value, defaultBase);
      assert.equal(authStore.authStatusFailed, true);
      assert.equal(authStore.canAccessWorkspace, false);
      assert.equal(syncedCount, 0, "默认地址探测失败严禁触发 synced");
      assert.equal(
        toast.toasts.value.some((item) => item.severity === "warning"),
        true,
        "默认地址探测失败应弹出 warning 提示",
      );
      for (const item of toast.toasts.value) {
        assertNoInternalCodeLeak(item.message);
      }
    } finally {
      app.unmount();
      await flushAsync(3, nextTickFn);
    }
  });

  it("回归 8（NEW-P2-1）：并发乱序 probeAuthStatus 丢弃过期结果，重探在途期间严禁瞬态放行", async () => {
    const authStore = useAuthStoreFn();
    authStore.init();

    // 子场景 A：并发乱序（慢请求 1 晚于快请求 2 返回成功与失败两种情况）
    let resolveSlow!: (res: Response) => void;
    let rejectSlowFail!: (err: Error) => void;
    let callIdx = 0;
    env.setFetchHandler(async () => {
      callIdx += 1;
      if (callIdx === 1) {
        return new Promise<Response>((resolve) => {
          resolveSlow = resolve;
        });
      }
      if (callIdx === 2) {
        return jsonResponse({
          auth_mode: "api_token",
          auth_required: true,
          methods: ["api_token"],
        });
      }
      if (callIdx === 3) {
        return new Promise<Response>((_resolve, reject) => {
          rejectSlowFail = reject;
        });
      }
      return jsonResponse({
        auth_mode: "open_local",
        auth_required: false,
        methods: [],
      });
    });

    const p1 = authStore.probeAuthStatus("https://slow.example.com");
    const p2 = authStore.probeAuthStatus("https://fast.example.com");
    const res2 = await p2;
    assert.ok(res2 && res2.auth_mode === "api_token");
    assert.equal(authStore.authMode, "api_token");
    assert.equal(authStore.authStatusLoading, false);

    resolveSlow(
      jsonResponse({
        auth_mode: "open_local",
        auth_required: false,
        methods: [],
      }),
    );
    const res1 = await p1;
    assert.equal(res1, null, "过期慢请求结果必须被丢弃");
    assert.equal(authStore.authMode, "api_token", "不得被过期慢响应覆盖");
    assert.equal(authStore.authRequired, true);

    const p3 = authStore.probeAuthStatus("https://slow-fail.example.com");
    const p4 = authStore.probeAuthStatus("https://fast-ok.example.com");
    const res4 = await p4;
    assert.ok(res4 && res4.auth_mode === "open_local");
    rejectSlowFail(new TypeError("stale failure"));
    const res3 = await p3;
    assert.equal(res3, null);
    assert.equal(authStore.authStatusFailed, false, "过期失败不得污染新状态");
    assert.equal(authStore.authMode, "open_local");

    // 子场景 B：403 态下发起无参 probeAuthStatus()，在途期间 canAccessWorkspace 全程为 false
    authStore.authMode = "firebase_id_token";
    authStore.authRequired = true;
    authStore.authMethods = ["firebase_id_token"];
    authStore.authStatusLoaded = true;
    authStore.gatewayForbiddenMessage = "无权访问";
    assert.equal(authStore.isGatewayForbidden, true);
    assert.equal(authStore.canAccessWorkspace, false);

    let releaseReprobe!: (res: Response) => void;
    env.setFetchHandler(
      async () =>
        new Promise<Response>((resolve) => {
          releaseReprobe = resolve;
        }),
    );

    const reprobePromise = authStore.probeAuthStatus();
    assert.equal(authStore.authStatusLoading, true);
    assert.equal(authStore.isGatewayChecking, true);
    assert.equal(authStore.canAccessWorkspace, false, "探测在途期间严禁瞬态放行");
    assert.equal(authStore.isGatewayBlocked, true);

    releaseReprobe(
      jsonResponse({
        auth_mode: "firebase_id_token",
        auth_required: true,
        methods: ["firebase_id_token"],
      }),
    );
    await reprobePromise;
    assert.equal(authStore.authStatusLoading, false);
    assert.equal(authStore.authStatusLoaded, true);
  });
});
