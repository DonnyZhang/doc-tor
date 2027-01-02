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
let setApiTokenFn: typeof import("@/api/client").setApiToken;
let setGatewayAuthModeFn: typeof import("@/api/client").setGatewayAuthMode;
let apiRequestFn: typeof import("@/api/client").apiRequest;
let mcpApiRef: typeof import("@/api/modules/mcp").mcpApi;
let firebaseAuthInstance: typeof import("@/firebase").auth;
let useAuthStoreFn: typeof import("@/stores/auth").useAuthStore;
let clearAllToastsFn: typeof import("@/composables/useToast").clearAllToasts;
let slotMountedCount = 0;

function mockWorkspaceJson(url: string): Response {
  if (url === "/health") return jsonResponse({ status: "ok", version: "0.5.2" });
  if (url === "/api/v1/presets") return jsonResponse({ llm: [], reranker: {} });
  if (url.startsWith("/api/v2/ontologies/summary")) {
    return jsonResponse({ ontology_revision: 1, domains: [] });
  }
  if (url.startsWith("/api/v2/ontologies/")) {
    return jsonResponse({ data: [] });
  }
  if (url.startsWith("/api/v1/drive/status")) {
    return jsonResponse({ counts: {} });
  }
  if (url.startsWith("/api/v1/drive/items")) {
    return jsonResponse({ data: [], counts: {} });
  }
  return jsonResponse([]);
}

function installCombinedEnv(): TestEnvController {
  const doc = domEnv.document;
  if (!Object.prototype.hasOwnProperty.call(doc, "visibilityState")) {
    Object.defineProperty(doc, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
  }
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
  const testEnv = installTestEnv();
  const winRecord = globalThis.window as unknown as Record<string, unknown>;
  const domGlobal = globalThis as unknown as Record<string, unknown>;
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
  const [piniaMod, vueMod, clientMod, mcpMod, fbMod, authMod, toastMod, shellMod] =
    await Promise.all([
      import("pinia"),
      import("vue"),
      import("@/api/client"),
      import("@/api/modules/mcp"),
      import("@/firebase"),
      import("@/stores/auth"),
      import("@/composables/useToast"),
      import("@/components/layout/AppShell.vue"),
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
  setApiTokenFn = clientMod.setApiToken;
  setGatewayAuthModeFn = clientMod.setGatewayAuthMode;
  apiRequestFn = clientMod.apiRequest;
  mcpApiRef = mcpMod.mcpApi;
  firebaseAuthInstance = fbMod.auth;
  useAuthStoreFn = authMod.useAuthStore;
  clearAllToastsFn = toastMod.clearAllToasts;
  AppShellComp = shellMod.default;
});

beforeEach(() => {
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
});
