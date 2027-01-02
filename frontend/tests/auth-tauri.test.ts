import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";
import { createPinia, setActivePinia } from "pinia";
import {
  apiRequest,
  registerDriveContextProvider,
  registerDriveForceRefreshHandler,
} from "@/api/client";
import { useAuthStore } from "@/stores/auth";
import {
  assertNoInternalCodeLeak,
  installTestEnv,
  jsonResponse,
  type TestEnvController,
} from "./test-env";

const VALID_CLIENT_ID = "1234567890-validclient.apps.googleusercontent.com";
const TOKEN_SESSION_KEY = "doc-tor-gdrive-oauth-session";

let env: TestEnvController;

beforeEach(() => {
  registerDriveContextProvider(null);
  env = installTestEnv();
  setActivePinia(createPinia());
});

describe("auth store 在 Tauri 原生容器下的零令牌落盘与续期机制", () => {
  it("原生登录、冷启动恢复与登出完全不读写 doc-tor-gdrive-oauth-session，且不泄露令牌至任何存储键", async () => {
    env.setTauriRuntime(true);
    env.setEnv({
      VITE_GOOGLE_ANDROID_OAUTH_CLIENT_ID: VALID_CLIENT_ID,
      VITE_API_BASE_URL: "https://cloudrun.example.com",
    });

    const authStore = useAuthStore();
    const secretAccess = "ya29.secret-native-access-token";
    const secretId = "eyJhbGciOiJSUzI1NiJ9.secret-id-token";

    env.setInvokeHandler(async (command) => {
      if (command === "oauth_sign_in_google") {
        return {
          accessToken: secretAccess,
          idToken: secretId,
          expiresAtMs: Date.now() + 3600_000,
          email: "native@example.com",
        };
      }
      if (command === "oauth_get_valid_access_token") {
        return {
          accessToken: secretAccess,
          expiresAtMs: Date.now() + 3600_000,
        };
      }
      if (command === "oauth_sign_out_google") {
        return { cleared: true };
      }
      throw { code: "unknown", message: command };
    });

    env.setFetchHandler(async () => jsonResponse({ quota: { unlimited: true, usage_bytes: 0 } }));

    env.firestoreDocs.set("users/uid-native-1", {
      uid: "uid-native-1",
      displayName: "测试用户",
      driveStorageConfigured: true,
      driveStorageEnabled: true,
      driveFolderId: "folder_abc123",
      driveFolderName: "我的云盘",
      driveScopeMode: "drive",
    });

    const signedIn = await authStore.signInWithGoogle("drive");
    assert.equal(signedIn, true);
    assert.equal(env.lastCredential()?.idToken, secretId);
    assert.equal(env.lastCredential()?.accessToken, secretAccess);
    assert.equal(authStore.user?.uid, "uid-native-1");
    assert.equal(authStore.storageProfile?.driveFolderId, "folder_abc123");

    authStore.init();
    await env.emitAuthState({
      uid: "uid-native-1",
      displayName: "测试用户",
      email: "native@example.com",
      photoURL: "",
    });

    await authStore.signOutUser();
    assert.equal(env.invokeCalls.some((c) => c.command === "oauth_sign_out_google"), true);
    assert.equal(env.signOutCount(), 1);
    assert.equal(authStore.user, null);
    assert.equal(authStore.driveAccessToken, null);

    // 断言令牌会话键零读零写
    assert.equal(env.localStorage.reads.includes(TOKEN_SESSION_KEY), false);
    assert.equal(
      env.localStorage.writes.some((w) => w.key === TOKEN_SESSION_KEY),
      false,
    );
    assert.equal(env.sessionStorage.reads.includes(TOKEN_SESSION_KEY), false);
    assert.equal(
      env.sessionStorage.writes.some((w) => w.key === TOKEN_SESSION_KEY),
      false,
    );

    // 断言所有存储写入均不含任何 OAuth 令牌
    const allStoredValues = [
      ...env.localStorage.writes.map((w) => w.value),
      ...env.sessionStorage.writes.map((w) => w.value),
    ].join("\n");
    assert.equal(allStoredValues.includes(secretAccess), false);
    assert.equal(allStoredValues.includes(secretId), false);
  });

  it("原生 DriveContextProvider 锁定注册后不会被 Web 逻辑覆盖", async () => {
    env.setTauriRuntime(true);
    env.setEnv({
      VITE_API_BASE_URL: "https://cloudrun.example.com",
    });

    useAuthStore();

    env.setInvokeHandler(async (command) => {
      if (command === "oauth_get_valid_access_token") {
        return {
          accessToken: "native-locked-token",
          expiresAtMs: Date.now() + 3600_000,
        };
      }
      throw { code: "unknown", message: command };
    });

    // 模拟既有 Web 逻辑在初始化后延迟覆盖
    registerDriveContextProvider(() => ({
      "X-DocTor-Drive-Token": "web-override-should-be-ignored",
    }));

    env.setFetchHandler(async () => jsonResponse({ ok: true }));
    await apiRequest("/api/v1/documents");

    assert.equal(env.fetchCalls.length, 1);
    const headers = env.fetchCalls[0]?.init?.headers as Record<string, string>;
    assert.equal(headers["X-DocTor-Drive-Token"], "native-locked-token");
  });

  it("401 响应触发单次 forceRefresh: true 静默续期并携带新令牌重试", async () => {
    env.setTauriRuntime(true);
    env.setEnv({
      VITE_API_BASE_URL: "https://cloudrun.example.com",
    });

    useAuthStore();
    const forceRefreshFlags: boolean[] = [];

    env.setInvokeHandler(async (command, args) => {
      if (command === "oauth_get_valid_access_token") {
        const force = Boolean(args.forceRefresh);
        forceRefreshFlags.push(force);
        return {
          accessToken: force ? "refreshed-token-v2" : "expired-token-v1",
          expiresAtMs: Date.now() + 3600_000,
        };
      }
      throw { code: "unknown", message: command };
    });

    let callCount = 0;
    env.setFetchHandler(async () => {
      callCount += 1;
      if (callCount === 1) {
        return jsonResponse({ detail: "expired" }, 401);
      }
      return jsonResponse({ items: [] }, 200);
    });

    const data = await apiRequest<{ items: unknown[] }>("/api/v1/documents");
    assert.deepEqual(data, { items: [] });
    assert.deepEqual(forceRefreshFlags, [false, true]);
    assert.equal(env.fetchCalls.length, 2);

    const firstHeaders = env.fetchCalls[0]?.init?.headers as Record<string, string>;
    const secondHeaders = env.fetchCalls[1]?.init?.headers as Record<string, string>;
    assert.equal(firstHeaders["X-DocTor-Drive-Token"], "expired-token-v1");
    assert.equal(secondHeaders["X-DocTor-Drive-Token"], "refreshed-token-v2");
  });

  it("未配置或占位 VITE_GOOGLE_ANDROID_OAUTH_CLIENT_ID 时不发 IPC 且给出纯中文引导", async () => {
    env.setTauriRuntime(true);
    env.setEnv({
      VITE_GOOGLE_ANDROID_OAUTH_CLIENT_ID: "YOUR_PLACEHOLDER.apps.googleusercontent.com",
    });

    const authStore = useAuthStore();
    const ok = await authStore.signInWithGoogle("drive");

    assert.equal(ok, false);
    assert.equal(env.invokeCalls.length, 0);
    const errorText = authStore.authError;
    assert.ok(errorText !== null && errorText.length > 0);
    assert.ok(errorText.includes("尚未配置"));
    assertNoInternalCodeLeak(errorText);
  });

  it("Web 端非 Tauri 环境下保持 signInWithPopup 与 localStorage 兼容", async () => {
    env.setTauriRuntime(false);
    env.setEnv({});

    const authStore = useAuthStore();
    env.setFetchHandler(async () => jsonResponse({ quota: { unlimited: true, usage_bytes: 0 } }));

    const ok = await authStore.signInWithGoogle("drive");
    assert.equal(ok, true);
    assert.equal(env.invokeCalls.length, 0);
    assert.equal(
      env.localStorage.writes.some((w) => w.key === TOKEN_SESSION_KEY),
      true,
    );
  });

  it("原生提供器锁定后 registerDriveForceRefreshHandler 不可覆写，且未登录态 401 不写入 authError", async () => {
    env.setTauriRuntime(true);
    env.setEnv({
      VITE_API_BASE_URL: "https://cloudrun.example.com",
    });

    const authStore = useAuthStore();
    assert.equal(authStore.user, null);

    // 尝试以默认 web 优先级覆写与清空原生 forceRefresh 处理器，应被拒绝。
    registerDriveForceRefreshHandler(async () => false);
    registerDriveForceRefreshHandler(null);

    const forceFlags: boolean[] = [];
    env.setInvokeHandler(async (command, args) => {
      if (command === "oauth_get_valid_access_token") {
        forceFlags.push(Boolean(args.forceRefresh));
        if (args.forceRefresh) {
          throw { code: "unauthorized", message: "not signed in" };
        }
        return { accessToken: "stale-tok", expiresAtMs: Date.now() + 3600_000 };
      }
      throw { code: "unknown", message: command };
    });

    env.setFetchHandler(async () => jsonResponse({ detail: "unauthorized" }, 401));

    await assert.rejects(() => apiRequest("/api/v1/documents"));
    assert.deepEqual(forceFlags, [false, true]);
    assert.equal(authStore.authError, null);
  });
});
