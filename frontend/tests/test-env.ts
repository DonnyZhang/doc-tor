/**
 * 离线前端单元测试公共夹具（零 `any`、完全隔离存储/网络/Tauri/Firebase/Router）。
 */

export interface MockStorageRecord {
  reads: string[];
  writes: Array<{ key: string; value: string }>;
  removes: string[];
  store: Map<string, string>;
  api: Storage;
}

export interface RecordedInvokeCall {
  command: string;
  args: Record<string, unknown>;
}

export interface RecordedFetchCall {
  url: string;
  init: RequestInit | undefined;
}

export interface MockFirebaseUser {
  uid: string;
  displayName: string | null;
  email: string | null;
  photoURL: string | null;
}

export interface MockCredential {
  providerId: string;
  idToken: string | null;
  accessToken: string | null;
}

export interface MockDocSnapshot {
  exists: () => boolean;
  data: () => Record<string, unknown> | undefined;
}

export interface TestHarnessState {
  invoke: (command: string, args: Record<string, unknown>) => Promise<unknown>;
  firebase: {
    auth: { currentUser: MockFirebaseUser | null };
    onAuthStateChanged: (callback: (user: MockFirebaseUser | null) => void | Promise<void>) => () => void;
    signInWithCredential: (credential: MockCredential) => Promise<{ user: MockFirebaseUser }>;
    signInWithPopup: (provider: unknown) => Promise<{
      user: MockFirebaseUser;
      credential: { accessToken: string | null } | null;
    }>;
    reauthenticateWithPopup: (user: MockFirebaseUser, provider: unknown) => Promise<{
      user: MockFirebaseUser;
      credential: { accessToken: string | null } | null;
    }>;
    signOut: () => Promise<void>;
  };
  firestore: {
    getDoc: (ref: { path: string }) => Promise<MockDocSnapshot>;
    setDoc: (ref: { path: string }, data: Record<string, unknown>) => Promise<void>;
    updateDoc: (ref: { path: string }, data: Record<string, unknown>) => Promise<void>;
  };
  router: {
    route: { path: string; query: Record<string, string | undefined> };
    instance: {
      push: (target: { name?: string; path?: string; query?: Record<string, string | undefined> }) => Promise<void>;
      replace: (target: { query?: Record<string, string | undefined> }) => Promise<void>;
    };
  };
}

export interface TestEnvController {
  localStorage: MockStorageRecord;
  sessionStorage: MockStorageRecord;
  invokeCalls: RecordedInvokeCall[];
  fetchCalls: RecordedFetchCall[];
  routerPushCalls: Array<{ name?: string; path?: string; query?: Record<string, string | undefined> }>;
  routerReplaceCalls: Array<{ query?: Record<string, string | undefined> }>;
  firestoreDocs: Map<string, Record<string, unknown>>;
  setTauriRuntime: (enabled: boolean) => void;
  setEnv: (env: Record<string, string | undefined>) => void;
  setVisibilityState: (state: "visible" | "hidden") => void;
  emitVisibilityChange: () => void;
  setInvokeHandler: (handler: (command: string, args: Record<string, unknown>) => Promise<unknown>) => void;
  setFetchHandler: (handler: (url: string, init?: RequestInit) => Promise<Response>) => void;
  emitAuthState: (user: MockFirebaseUser | null) => Promise<void>;
  setFirebaseCredentialHandler: (
    handler: (credential: MockCredential) => Promise<{ user: MockFirebaseUser }>,
  ) => void;
  setFirebasePopupHandler: (
    handler: () => Promise<{
      user: MockFirebaseUser;
      credential: { accessToken: string | null } | null;
    }>,
  ) => void;
  setFirebaseSignOutHandler: (handler: () => Promise<void>) => void;
  setRoute: (path: string, query?: Record<string, string | undefined>) => void;
  setRouterPushHandler: (
    handler: (
      target: { name?: string; path?: string; query?: Record<string, string | undefined> },
      defaultPush: () => Promise<void>,
    ) => Promise<void>,
  ) => void;
  lastCredential: () => MockCredential | null;
  signOutCount: () => number;
  resetCounters: () => void;
}

interface GlobalWithTestState {
  __DOC_TOR_TEST_ENV__?: Record<string, string | undefined>;
  __DOC_TOR_TEST_HARNESS__?: TestHarnessState;
  window?: Record<string, unknown>;
  document?: Record<string, unknown>;
  localStorage?: Storage;
  sessionStorage?: Storage;
  fetch?: typeof fetch;
}

function createMockStorage(): MockStorageRecord {
  const store = new Map<string, string>();
  const reads: string[] = [];
  const writes: Array<{ key: string; value: string }> = [];
  const removes: string[] = [];
  const api: Storage = {
    get length(): number {
      return store.size;
    },
    clear(): void {
      store.clear();
    },
    getItem(key: string): string | null {
      reads.push(key);
      return store.has(key) ? (store.get(key) ?? null) : null;
    },
    key(index: number): string | null {
      const keys = Array.from(store.keys());
      return keys[index] ?? null;
    },
    removeItem(key: string): void {
      removes.push(key);
      store.delete(key);
    },
    setItem(key: string, value: string): void {
      writes.push({ key, value });
      store.set(key, value);
    },
  };
  return { reads, writes, removes, store, api };
}

const g = globalThis as unknown as GlobalWithTestState;

const INTERNAL_LEAK_TOKENS = [
  "not_implemented",
  "oauth_error",
  "unsupported_platform",
  "share_error",
  "webview_error",
  "wechat_captcha",
  "wechat_captcha_required",
  "wechat_article_deleted",
  "x_login_or_article",
  "x_login_wall_required",
  "invalid_argument",
  "native_bridge_unavailable",
  "runtime_unavailable",
  "capture_and_sync_shared_content",
  "oauth_sign_in_google",
  "oauth_get_valid_access_token",
  "oauth_sign_out_google",
  "consume_pending_share",
  "open_capture_webview",
  "drive_file_id",
  "api_auth_required",
  "firebase_token_expired",
  "firebase_user_forbidden",
  "drive_auth_required",
  "Unauthorized",
  "Forbidden",
  "auth/",
  "VITE_",
  "ya29.",
  "Bearer ",
] as const;

export function assertNoInternalCodeLeak(message: string): void {
  for (const token of INTERNAL_LEAK_TOKENS) {
    if (message.includes(token)) {
      throw new Error(`面向用户的文案泄露了内部标识 "${token}"：${message}`);
    }
  }
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

export function installTestEnv(): TestEnvController {
  const localStorageRecord = createMockStorage();
  const sessionStorageRecord = createMockStorage();
  const invokeCalls: RecordedInvokeCall[] = [];
  const fetchCalls: RecordedFetchCall[] = [];
  const routerPushCalls: Array<{
    name?: string;
    path?: string;
    query?: Record<string, string | undefined>;
  }> = [];
  const routerReplaceCalls: Array<{ query?: Record<string, string | undefined> }> = [];
  const firestoreDocs = new Map<string, Record<string, unknown>>();

  const docListeners = new Map<string, Set<() => void>>();
  let visibilityState: "visible" | "hidden" = "visible";
  let authCallback: ((user: MockFirebaseUser | null) => void | Promise<void>) | null = null;
  let recordedLastCredential: MockCredential | null = null;
  let recordedSignOutCount = 0;

  let invokeImpl: (command: string, args: Record<string, unknown>) => Promise<unknown> =
    async (command) => {
      throw { code: "not_implemented", message: `未模拟命令 ${command}`, command };
    };
  let fetchImpl: (url: string, init?: RequestInit) => Promise<Response> = async () =>
    jsonResponse({});
  let signInWithCredentialImpl: (
    credential: MockCredential,
  ) => Promise<{ user: MockFirebaseUser }> = async () => ({
    user: {
      uid: "uid-native-1",
      displayName: "测试用户",
      email: "tester@example.com",
      photoURL: "",
    },
  });
  let signInWithPopupImpl: () => Promise<{
    user: MockFirebaseUser;
    credential: { accessToken: string | null } | null;
  }> = async () => ({
    user: {
      uid: "uid-web-1",
      displayName: "网页用户",
      email: "web@example.com",
      photoURL: "",
    },
    credential: { accessToken: "web-oauth-token-1" },
  });
  let signOutImpl: () => Promise<void> = async () => undefined;
  let routerPushImpl: (
    target: { name?: string; path?: string; query?: Record<string, string | undefined> },
    defaultPush: () => Promise<void>,
  ) => Promise<void> = async (_target, defaultPush) => {
    await defaultPush();
  };

  const mockDocument: Record<string, unknown> = {
    lang: "zh-CN",
    title: "",
    documentElement: { dataset: {} as Record<string, string>, lang: "zh-CN" },
    head: { appendChild: () => undefined },
    querySelector: () => null,
    createElement: () => ({ name: "", content: "" }),
    get visibilityState(): "visible" | "hidden" {
      return visibilityState;
    },
    addEventListener(event: string, cb: () => void): void {
      const set = docListeners.get(event) ?? new Set<() => void>();
      set.add(cb);
      docListeners.set(event, set);
    },
    removeEventListener(event: string, cb: () => void): void {
      docListeners.get(event)?.delete(cb);
    },
  };

  const mockWindow: Record<string, unknown> = {
    location: {
      href: "http://localhost/",
      protocol: "http:",
      hostname: "localhost",
      replace: () => undefined,
    },
    self: null as unknown,
    top: null as unknown,
  };
  mockWindow.self = mockWindow;
  mockWindow.top = mockWindow;

  const routerState = {
    path: "/documents",
    query: {} as Record<string, string | undefined>,
  };

  const harness: TestHarnessState = {
    invoke: async (command, args) => {
      invokeCalls.push({ command, args });
      return invokeImpl(command, args);
    },
    firebase: {
      auth: { currentUser: null },
      onAuthStateChanged: (callback) => {
        authCallback = callback;
        return () => {
          if (authCallback === callback) {
            authCallback = null;
          }
        };
      },
      signInWithCredential: async (credential) => {
        recordedLastCredential = credential;
        const result = await signInWithCredentialImpl(credential);
        harness.firebase.auth.currentUser = result.user;
        return result;
      },
      signInWithPopup: async () => {
        const result = await signInWithPopupImpl();
        harness.firebase.auth.currentUser = result.user;
        return result;
      },
      reauthenticateWithPopup: async () => {
        const result = await signInWithPopupImpl();
        harness.firebase.auth.currentUser = result.user;
        return result;
      },
      signOut: async () => {
        recordedSignOutCount += 1;
        harness.firebase.auth.currentUser = null;
        await signOutImpl();
      },
    },
    firestore: {
      getDoc: async (ref) => {
        const existing = firestoreDocs.get(ref.path);
        return {
          exists: () => existing !== undefined,
          data: () => existing,
        };
      },
      setDoc: async (ref, data) => {
        firestoreDocs.set(ref.path, { ...data });
      },
      updateDoc: async (ref, data) => {
        const existing = firestoreDocs.get(ref.path) ?? {};
        firestoreDocs.set(ref.path, { ...existing, ...data });
      },
    },
    router: {
      route: routerState,
      instance: {
        push: async (target) => {
          routerPushCalls.push(target);
          const defaultPush = async (): Promise<void> => {
            if (target.path) {
              routerState.path = target.path;
            } else if (target.name === "documents") {
              routerState.path = "/documents";
            }
            if (target.query) {
              routerState.query = { ...target.query };
            }
          };
          await routerPushImpl(target, defaultPush);
        },
        replace: async (target) => {
          routerReplaceCalls.push(target);
          if (target.query) {
            routerState.query = { ...target.query };
          }
        },
      },
    },
  };

  g.__DOC_TOR_TEST_ENV__ = {};
  g.__DOC_TOR_TEST_HARNESS__ = harness;
  g.window = mockWindow;
  g.document = mockDocument;
  g.localStorage = localStorageRecord.api;
  g.sessionStorage = sessionStorageRecord.api;
  g.fetch = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    fetchCalls.push({ url, init });
    return fetchImpl(url, init);
  }) as typeof fetch;

  return {
    localStorage: localStorageRecord,
    sessionStorage: sessionStorageRecord,
    invokeCalls,
    fetchCalls,
    routerPushCalls,
    routerReplaceCalls,
    firestoreDocs,
    setTauriRuntime(enabled: boolean): void {
      if (enabled) {
        mockWindow.__TAURI_INTERNALS__ = { mock: true };
      } else {
        delete mockWindow.__TAURI_INTERNALS__;
        delete mockWindow.__TAURI__;
      }
    },
    setEnv(env: Record<string, string | undefined>): void {
      g.__DOC_TOR_TEST_ENV__ = { ...env };
    },
    setVisibilityState(state: "visible" | "hidden"): void {
      visibilityState = state;
    },
    emitVisibilityChange(): void {
      const listeners = docListeners.get("visibilitychange");
      if (!listeners) return;
      for (const cb of Array.from(listeners)) {
        cb();
      }
    },
    setInvokeHandler(handler): void {
      invokeImpl = handler;
    },
    setFetchHandler(handler): void {
      fetchImpl = handler;
    },
    async emitAuthState(user: MockFirebaseUser | null): Promise<void> {
      harness.firebase.auth.currentUser = user;
      if (authCallback) {
        await authCallback(user);
      }
    },
    setFirebaseCredentialHandler(handler): void {
      signInWithCredentialImpl = handler;
    },
    setFirebasePopupHandler(handler): void {
      signInWithPopupImpl = handler;
    },
    setFirebaseSignOutHandler(handler): void {
      signOutImpl = handler;
    },
    setRoute(path: string, query: Record<string, string | undefined> = {}): void {
      routerState.path = path;
      routerState.query = { ...query };
    },
    setRouterPushHandler(handler): void {
      routerPushImpl = handler;
    },
    lastCredential(): MockCredential | null {
      return recordedLastCredential;
    },
    signOutCount(): number {
      return recordedSignOutCount;
    },
    resetCounters(): void {
      localStorageRecord.reads.length = 0;
      localStorageRecord.writes.length = 0;
      localStorageRecord.removes.length = 0;
      sessionStorageRecord.reads.length = 0;
      sessionStorageRecord.writes.length = 0;
      sessionStorageRecord.removes.length = 0;
      invokeCalls.length = 0;
      fetchCalls.length = 0;
      routerPushCalls.length = 0;
      routerReplaceCalls.length = 0;
      recordedLastCredential = null;
      recordedSignOutCount = 0;
    },
  };
}

export function createZhPick(): (zh: string, en: string) => string {
  return (zh: string) => zh;
}
