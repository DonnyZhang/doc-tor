import {
  GoogleAuthProvider,
  onAuthStateChanged,
  reauthenticateWithPopup,
  signInWithCredential,
  signInWithPopup,
  signOut,
  type User,
} from "firebase/auth";
import { doc, getDoc, serverTimestamp, setDoc, updateDoc } from "firebase/firestore";
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import {
  clearApiToken,
  fetchAuthStatus,
  type GatewayAuthMode,
  type GatewayAuthStatus,
  hasApiToken,
  registerApiAuthProvider,
  registerDriveContextProvider,
  resetApiAuthRefreshCache,
  setApiToken,
  setGatewayAuthMode,
} from "@/api/client";
import { driveApi } from "@/api/modules/drive";
import { useI18n } from "@/composables/useI18n";
import {
  auth,
  buildGoogleDriveProvider,
  db,
  DRIVE_SCOPE_URLS,
  type DriveScopeMode,
  FirestoreOperationType,
  getStandaloneBrowserUrl,
  handleFirestoreError,
  isEmbeddedIframe,
  redirect127ToLocalhostIfNeeded,
} from "@/firebase";
import { isTauriBridgeError, isTauriRuntime, tauriBridge } from "@/tauri/bridge";
import {
  getAndroidOAuthClientId,
  hasConfiguredAndroidOAuthClientId,
  isValidAndroidOAuthClientId,
} from "@/tauri/config";
import {
  getAndroidOAuthConfigMissingMessage,
  getAuthExpiredMessage,
  getGatewayAuthProbeErrorMessage,
  getGatewayAuthRequiredMessage,
  getGatewayForbiddenMessage,
  getGatewayReauthMessage,
  getGatewayTokenInvalidMessage,
  mapAuthErrorToUserMessage,
} from "@/tauri/messages";
import type {
  DriveStorageAboutResponse,
  DriveStorageSetupResponse,
  DriveStorageSyncResponse,
  UserDriveStorageProfile,
} from "@/types/api";

const DRIVE_TOKEN_SESSION_KEY = "doc-tor-gdrive-oauth-session";
const DRIVE_FOLDER_CACHE_KEY = "doc_tor_drive_folder_cache_v1";
const TOKEN_TTL_MS = 50 * 60 * 1000; // 50 minutes conservative window for Google OAuth access tokens

interface CachedDriveToken {
  uid: string;
  token: string;
  scopeMode: DriveScopeMode;
  expiresAt: number;
}

interface CachedDriveFolderBinding {
  uid: string;
  driveStorageConfigured: boolean;
  driveStorageEnabled: boolean;
  driveOnboardingSkipped: boolean;
  driveFolderId: string;
  driveFolderName: string;
  driveFolderUrl: string;
  driveAutoSync: boolean;
  driveScopeMode?: DriveScopeMode;
  updatedAt: number;
}

function readCachedDriveFolder(uid: string): CachedDriveFolderBinding | null {
  if (!uid) return null;
  try {
    const raw = localStorage.getItem(DRIVE_FOLDER_CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<CachedDriveFolderBinding>;
    if (parsed.uid !== uid || typeof parsed.driveFolderId !== "string" || !parsed.driveFolderId.trim()) {
      return null;
    }
    return {
      uid: parsed.uid,
      driveStorageConfigured: parsed.driveStorageConfigured !== false,
      driveStorageEnabled: parsed.driveStorageEnabled !== false,
      driveOnboardingSkipped: Boolean(parsed.driveOnboardingSkipped),
      driveFolderId: parsed.driveFolderId.trim(),
      driveFolderName: typeof parsed.driveFolderName === "string" ? parsed.driveFolderName : "",
      driveFolderUrl: typeof parsed.driveFolderUrl === "string" ? parsed.driveFolderUrl : "",
      driveAutoSync: parsed.driveAutoSync !== false,
      driveScopeMode: parsed.driveScopeMode === "drive.file" ? "drive.file" : parsed.driveScopeMode === "drive" ? "drive" : undefined,
      updatedAt: typeof parsed.updatedAt === "number" ? parsed.updatedAt : Date.now(),
    };
  } catch {
    return null;
  }
}

function writeCachedDriveFolder(entry: CachedDriveFolderBinding | null): void {
  try {
    if (!entry || !entry.driveFolderId.trim()) {
      localStorage.removeItem(DRIVE_FOLDER_CACHE_KEY);
      return;
    }
    localStorage.setItem(DRIVE_FOLDER_CACHE_KEY, JSON.stringify(entry));
  } catch {
    // Ignore storage access errors in restricted browsers
  }
}

export interface AuthUserSummary {
  uid: string;
  displayName: string;
  email: string;
  photoURL: string;
}

function parseCachedToken(
  raw: string | null,
  uid: string,
): { entry: CachedDriveToken | null; shouldRemove: boolean } {
  if (!raw) return { entry: null, shouldRemove: false };
  try {
    const parsed = JSON.parse(raw) as Partial<CachedDriveToken>;
    if (typeof parsed.expiresAt !== "number" || Date.now() >= parsed.expiresAt) {
      return { entry: null, shouldRemove: true };
    }
    if (
      parsed.uid === uid &&
      typeof parsed.token === "string" &&
      parsed.token.trim()
    ) {
      return {
        entry: {
          uid: parsed.uid,
          token: parsed.token,
          scopeMode: parsed.scopeMode === "drive" ? "drive" : "drive.file",
          expiresAt: parsed.expiresAt,
        },
        shouldRemove: false,
      };
    }
    return { entry: null, shouldRemove: false };
  } catch {
    return { entry: null, shouldRemove: true };
  }
}

function readSessionToken(uid: string): CachedDriveToken | null {
  // Tauri 原生容器完全禁用浏览器存储中的 Google OAuth 令牌读写，由 Android Keystore 托管。
  if (isTauriRuntime()) {
    return null;
  }
  // Primary: localStorage so Android WebAPK /share intents inherit valid Drive OAuth tokens across contexts
  try {
    const raw = localStorage.getItem(DRIVE_TOKEN_SESSION_KEY);
    const { entry, shouldRemove } = parseCachedToken(raw, uid);
    if (entry) {
      try {
        sessionStorage.removeItem(DRIVE_TOKEN_SESSION_KEY);
      } catch {
        // Ignore storage errors
      }
      return entry;
    }
    if (shouldRemove) {
      localStorage.removeItem(DRIVE_TOKEN_SESSION_KEY);
    }
  } catch {
    // Ignore storage access errors in restricted browsers
  }

  // Fallback & clean migration from legacy sessionStorage
  try {
    const raw = sessionStorage.getItem(DRIVE_TOKEN_SESSION_KEY);
    const { entry, shouldRemove } = parseCachedToken(raw, uid);
    if (entry) {
      try {
        localStorage.setItem(DRIVE_TOKEN_SESSION_KEY, JSON.stringify(entry));
        sessionStorage.removeItem(DRIVE_TOKEN_SESSION_KEY);
      } catch {
        // Keep sessionStorage copy if localStorage is unavailable
      }
      return entry;
    }
    if (shouldRemove) {
      sessionStorage.removeItem(DRIVE_TOKEN_SESSION_KEY);
    }
  } catch {
    // Ignore storage access errors in restricted browsers
  }

  return null;
}

function writeSessionToken(entry: CachedDriveToken | null): void {
  // Tauri 原生容器完全禁用浏览器存储中的 Google OAuth 令牌读写，避免任何令牌落盘。
  if (isTauriRuntime()) {
    return;
  }
  if (!entry) {
    try {
      localStorage.removeItem(DRIVE_TOKEN_SESSION_KEY);
    } catch {
      // Ignore storage access errors
    }
    try {
      sessionStorage.removeItem(DRIVE_TOKEN_SESSION_KEY);
    } catch {
      // Ignore storage access errors
    }
    return;
  }

  const serialized = JSON.stringify(entry);
  let storedInLocal = false;
  try {
    localStorage.setItem(DRIVE_TOKEN_SESSION_KEY, serialized);
    storedInLocal = true;
  } catch {
    // Fallback to sessionStorage in restricted browsers
  }
  try {
    if (storedInLocal) {
      sessionStorage.removeItem(DRIVE_TOKEN_SESSION_KEY);
    } else {
      sessionStorage.setItem(DRIVE_TOKEN_SESSION_KEY, serialized);
    }
  } catch {
    // Ignore storage access errors
  }
}

function toUserSummary(fbUser: User, fallbackEmail = ""): AuthUserSummary {
  const resolvedEmail = fbUser.email || fallbackEmail || "";
  const displayName = (fbUser.displayName || resolvedEmail.split("@")[0] || "Google User")
    .trim()
    .slice(0, 100);
  return {
    uid: fbUser.uid,
    displayName: displayName || "Google User",
    email: resolvedEmail,
    photoURL: fbUser.photoURL || "",
  };
}

function defaultProfile(u: AuthUserSummary): UserDriveStorageProfile {
  return {
    uid: u.uid,
    displayName: u.displayName,
    photoURL: u.photoURL || "",
    driveStorageConfigured: false,
    driveStorageEnabled: true,
    driveOnboardingSkipped: false,
    driveFolderId: "",
    driveFolderName: "",
    driveFolderUrl: "",
    driveAutoSync: true,
    driveScopeMode: "drive",
  };
}

function parseProfileData(
  u: AuthUserSummary,
  raw: Record<string, unknown> | undefined,
): UserDriveStorageProfile {
  const base = defaultProfile(u);
  if (!raw) return base;
  return {
    uid: u.uid,
    displayName: typeof raw.displayName === "string" && raw.displayName.trim() ? raw.displayName : base.displayName,
    photoURL: typeof raw.photoURL === "string" ? raw.photoURL : base.photoURL,
    driveStorageConfigured: Boolean(raw.driveStorageConfigured),
    driveStorageEnabled: raw.driveStorageEnabled === undefined ? true : Boolean(raw.driveStorageEnabled),
    driveOnboardingSkipped: Boolean(raw.driveOnboardingSkipped),
    driveFolderId: typeof raw.driveFolderId === "string" ? raw.driveFolderId : "",
    driveFolderName: typeof raw.driveFolderName === "string" ? raw.driveFolderName : "",
    driveFolderUrl: typeof raw.driveFolderUrl === "string" ? raw.driveFolderUrl : "",
    driveAutoSync: raw.driveAutoSync === undefined ? true : Boolean(raw.driveAutoSync),
    driveScopeMode: raw.driveScopeMode === "drive.file" ? "drive.file" : "drive",
  };
}

function extractFirebaseAuthErrorCode(err: unknown): string {
  if (err && typeof err === "object" && "code" in err && typeof (err as { code?: unknown }).code === "string") {
    return (err as { code: string }).code;
  }
  return "";
}

export const useAuthStore = defineStore("auth", () => {
  const { pick } = useI18n();
  const user = ref<AuthUserSummary | null>(null);
  const authReady = ref(false);
  const authBusy = ref(false);
  const profileLoading = ref(false);
  const storageProfile = ref<UserDriveStorageProfile | null>(null);
  const driveAccessToken = ref<string | null>(null);
  const tokenExpiresAt = ref(0);
  const driveScopeMode = ref<DriveScopeMode>("drive");
  const driveAbout = ref<DriveStorageAboutResponse | null>(null);
  const onboardingOpen = ref(false);
  const accountDrawerOpen = ref(false);
  const popupFallbackUrl = ref<string | null>(null);
  const authError = ref<string | null>(null);

  const authMode = ref<GatewayAuthMode | null>(null);
  const authRequired = ref(false);
  const authMethods = ref<GatewayAuthMode[]>([]);
  const authStatusLoaded = ref(false);
  const authStatusLoading = ref(false);
  const authStatusFailed = ref(false);
  const authStatusError = ref<string | null>(null);
  const authGateEnforced = ref(false);
  const apiTokenConfigured = ref(hasApiToken());
  const gatewayForbiddenMessage = ref<string | null>(null);
  const gatewayAuthError = ref<string | null>(null);
  const gatewayReauthRequired = ref(false);

  let initialized = false;
  let unsubscribeAuth: (() => void) | null = null;
  let userDocExistsInFirestore = false;
  let probeSeq = 0;
  // 仅保存在内存中的单次 401 强制续期重试令牌，消费一次即清空。
  let pendingRetryNativeToken: string | null = null;
  // 同步缓存当前 Firebase User 对象，确保测试替身与跨会话场景下可安全读取 getIdToken。
  let currentFirebaseUser: User | null = null;

  const isSignedIn = computed(() => Boolean(user.value));
  const supportsFirebaseAuth = computed(
    () =>
      authStatusLoaded.value &&
      !authStatusFailed.value &&
      (authMethods.value.includes("firebase_id_token") || authMode.value === "firebase_id_token"),
  );
  const supportsApiTokenAuth = computed(
    () =>
      authStatusLoaded.value &&
      !authStatusFailed.value &&
      (authMethods.value.includes("api_token") || authMode.value === "api_token"),
  );
  const isGatewayForbidden = computed(() => Boolean(gatewayForbiddenMessage.value));
  const hasSatisfiedGatewayAuth = computed(() => {
    if (!authStatusLoaded.value || authStatusFailed.value) return false;
    if (!authRequired.value) return true;
    if (isGatewayForbidden.value || gatewayReauthRequired.value) return false;
    if (supportsFirebaseAuth.value && isSignedIn.value) return true;
    if (supportsApiTokenAuth.value && apiTokenConfigured.value) return true;
    return false;
  });
  const isGatewayChecking = computed(() => {
    if (authStatusLoading.value) return true;
    if (authStatusFailed.value) return false;
    if (!authStatusLoaded.value) return true;
    if (
      authRequired.value &&
      supportsFirebaseAuth.value &&
      !authReady.value &&
      !(supportsApiTokenAuth.value && apiTokenConfigured.value)
    ) {
      return true;
    }
    return false;
  });
  const isGatewayBlocked = computed(() => {
    if (authStatusFailed.value) return true;
    if (!authStatusLoaded.value) return true;
    if (isGatewayChecking.value) return true;
    if (isGatewayForbidden.value || gatewayReauthRequired.value) return true;
    return authRequired.value && !hasSatisfiedGatewayAuth.value;
  });
  const canAccessWorkspace = computed(
    () => authStatusLoaded.value && !authStatusFailed.value && !isGatewayBlocked.value,
  );
  const hasValidDriveToken = computed(
    () => Boolean(driveAccessToken.value && Date.now() < tokenExpiresAt.value),
  );
  const isTauriOAuthConfigured = computed(() => hasConfiguredAndroidOAuthClientId());
  const isDriveStorageBound = computed(
    () => Boolean(storageProfile.value?.driveStorageConfigured && storageProfile.value?.driveFolderId),
  );
  const isDriveStorageActive = computed(
    () =>
      isSignedIn.value &&
      isDriveStorageBound.value &&
      storageProfile.value?.driveStorageEnabled !== false,
  );
  const isDriveStorageReady = computed(
    () => isDriveStorageActive.value && hasValidDriveToken.value,
  );

  function setDriveToken(
    uid: string,
    token: string | null,
    scopeMode: DriveScopeMode = "drive.file",
    expiresAtMs?: number,
  ) {
    if (!token) {
      driveAccessToken.value = null;
      tokenExpiresAt.value = 0;
      if (!isTauriRuntime()) {
        writeSessionToken(null);
      }
      return;
    }
    const expiresAt =
      typeof expiresAtMs === "number" && expiresAtMs > 0
        ? expiresAtMs
        : Date.now() + TOKEN_TTL_MS;
    driveAccessToken.value = token;
    tokenExpiresAt.value = expiresAt;
    driveScopeMode.value = scopeMode;
    if (!isTauriRuntime()) {
      writeSessionToken({ uid, token, scopeMode, expiresAt });
    }
  }

  function buildDriveFolderHeaders(): Record<string, string> {
    const headers: Record<string, string> = {};
    if (isDriveStorageActive.value && storageProfile.value?.driveFolderId) {
      headers["X-DocTor-Drive-Folder-Id"] = storageProfile.value.driveFolderId;
      if (storageProfile.value.driveFolderName) {
        headers["X-DocTor-Drive-Folder-Name"] = encodeURIComponent(
          storageProfile.value.driveFolderName,
        );
      }
    }
    return headers;
  }

  function buildWebDriveHeaders(): Record<string, string> {
    const headers = buildDriveFolderHeaders();
    if (driveAccessToken.value) {
      if (Date.now() < tokenExpiresAt.value) {
        headers["X-DocTor-Drive-Token"] = driveAccessToken.value;
      } else {
        driveAccessToken.value = null;
        tokenExpiresAt.value = 0;
        writeSessionToken(null);
      }
    }
    return headers;
  }

  async function getNativeDriveAccessToken(forceRefresh = false): Promise<string | null> {
    if (!isTauriRuntime()) {
      return hasValidDriveToken.value ? driveAccessToken.value : null;
    }
    try {
      const res = await tauriBridge.oauthGetValidAccessToken({ forceRefresh });
      if (!res.accessToken || !res.accessToken.trim()) {
        driveAccessToken.value = null;
        tokenExpiresAt.value = 0;
        return null;
      }
      const nextToken = res.accessToken.trim();
      const nextExpiresAt =
        typeof res.expiresAtMs === "number" && res.expiresAtMs > 0
          ? res.expiresAtMs
          : Date.now() + TOKEN_TTL_MS;
      driveAccessToken.value = nextToken;
      tokenExpiresAt.value = nextExpiresAt;
      return nextToken;
    } catch (err) {
      if (isTauriBridgeError(err) && err.code === "unauthorized") {
        driveAccessToken.value = null;
        tokenExpiresAt.value = 0;
        if (isSignedIn.value) {
          authError.value = getAuthExpiredMessage(pick);
        }
      }
      return null;
    }
  }

  function clearGatewayErrorState(): void {
    gatewayForbiddenMessage.value = null;
    gatewayReauthRequired.value = false;
    gatewayAuthError.value = null;
  }

  function handleDriveAuthRequired(): void {
    driveAccessToken.value = null;
    tokenExpiresAt.value = 0;
    pendingRetryNativeToken = null;
    if (!isTauriRuntime()) {
      writeSessionToken(null);
    }
    if (isSignedIn.value) {
      authError.value = getAuthExpiredMessage(pick);
    }
  }

  function registerStoreApiAuthProvider(): void {
    registerApiAuthProvider({
      async getToken(forceRefresh = false): Promise<string | null> {
        const fbUser = auth.currentUser ?? currentFirebaseUser;
        if (!fbUser || typeof fbUser.getIdToken !== "function") {
          return null;
        }
        try {
          const idToken = await fbUser.getIdToken(Boolean(forceRefresh));
          return typeof idToken === "string" && idToken.trim() ? idToken.trim() : null;
        } catch {
          return null;
        }
      },
      onAuthFailure(): void {
        onboardingOpen.value = false;
        if (
          authMode.value === "api_token" ||
          (supportsApiTokenAuth.value && !supportsFirebaseAuth.value)
        ) {
          clearApiToken();
          resetApiAuthRefreshCache();
          apiTokenConfigured.value = false;
          gatewayAuthError.value = getGatewayTokenInvalidMessage(pick);
          return;
        }
        gatewayReauthRequired.value = true;
        gatewayAuthError.value = getGatewayReauthMessage(pick);
        authError.value = gatewayAuthError.value;
      },
      onForbidden(): void {
        onboardingOpen.value = false;
        const msg = getGatewayForbiddenMessage(pick);
        gatewayForbiddenMessage.value = msg;
        gatewayAuthError.value = msg;
      },
    });
  }

  // 注册集中式 Google Drive 授权请求头提供器。
  // 说明：使用 X-DocTor-Drive-*（而非 X-Google-*），避免 Cloud Run 前置网关剥离请求头。
  function registerStoreDriveContextProvider(): void {
    if (isTauriRuntime()) {
      registerDriveContextProvider({
        priority: "native",
        async getHeaders(): Promise<Record<string, string>> {
          const headers = buildDriveFolderHeaders();
          if (pendingRetryNativeToken) {
            const retryToken = pendingRetryNativeToken;
            pendingRetryNativeToken = null;
            headers["X-DocTor-Drive-Token"] = retryToken;
            return headers;
          }
          const token = await getNativeDriveAccessToken(false);
          if (token) {
            headers["X-DocTor-Drive-Token"] = token;
          }
          return headers;
        },
        async forceRefresh(): Promise<boolean> {
          const token = await getNativeDriveAccessToken(true);
          if (!token) {
            pendingRetryNativeToken = null;
            if (isSignedIn.value) {
              authError.value = getAuthExpiredMessage(pick);
            }
            return false;
          }
          pendingRetryNativeToken = token;
          return true;
        },
        onAuthRequired: handleDriveAuthRequired,
      });
      return;
    }
    registerDriveContextProvider({
      priority: "web",
      getHeaders: buildWebDriveHeaders,
      onAuthRequired: handleDriveAuthRequired,
    });
  }

  registerStoreApiAuthProvider();
  registerStoreDriveContextProvider();

  function enableGatewayGate(): void {
    authGateEnforced.value = true;
  }

  async function probeAuthStatus(overrideBaseUrl?: string): Promise<GatewayAuthStatus | null> {
    const currentSeq = ++probeSeq;
    authGateEnforced.value = true;
    authStatusLoading.value = true;
    authStatusLoaded.value = false;
    resetApiAuthRefreshCache();
    clearGatewayErrorState();
    if (overrideBaseUrl !== undefined) {
      authStatusFailed.value = false;
      authMode.value = null;
      authMethods.value = [];
      setGatewayAuthMode(null);
    }
    try {
      const status = await fetchAuthStatus(overrideBaseUrl);
      if (currentSeq !== probeSeq) {
        return null;
      }
      authMode.value = status.auth_mode;
      authRequired.value = status.auth_required;
      authMethods.value = status.methods;
      setGatewayAuthMode(status.auth_mode);
      authStatusError.value = null;
      authStatusFailed.value = false;
      authStatusLoaded.value = true;
      return status;
    } catch {
      if (currentSeq !== probeSeq) {
        return null;
      }
      authStatusFailed.value = true;
      authStatusLoaded.value = false;
      authMode.value = null;
      authRequired.value = true;
      authMethods.value = [];
      setGatewayAuthMode(null);
      authStatusError.value = getGatewayAuthProbeErrorMessage(pick);
      onboardingOpen.value = false;
      return null;
    } finally {
      if (currentSeq === probeSeq) {
        authStatusLoading.value = false;
      }
    }
  }

  function saveApiToken(raw: string): boolean {
    const saved = setApiToken(raw);
    if (!saved) {
      gatewayAuthError.value = getGatewayAuthRequiredMessage(pick);
      return false;
    }
    resetApiAuthRefreshCache();
    apiTokenConfigured.value = true;
    clearGatewayErrorState();
    return true;
  }

  function removeApiToken(): void {
    clearApiToken();
    resetApiAuthRefreshCache();
    apiTokenConfigured.value = false;
    if (authRequired.value && supportsApiTokenAuth.value && !supportsFirebaseAuth.value) {
      gatewayAuthError.value = null;
    }
  }

  async function loadUserProfile(summary: AuthUserSummary): Promise<UserDriveStorageProfile> {
    profileLoading.value = true;
    const path = `users/${summary.uid}`;
    const refDoc = doc(db, "users", summary.uid);
    try {
      const snap = await getDoc(refDoc);
      if (snap.exists()) {
        userDocExistsInFirestore = true;
        const parsed = parseProfileData(summary, snap.data() as Record<string, unknown>);
        storageProfile.value = parsed;
        driveScopeMode.value = parsed.driveScopeMode;
        if (parsed.driveStorageConfigured && parsed.driveFolderId) {
          writeCachedDriveFolder({
            uid: summary.uid,
            driveStorageConfigured: parsed.driveStorageConfigured,
            driveStorageEnabled: parsed.driveStorageEnabled,
            driveOnboardingSkipped: parsed.driveOnboardingSkipped,
            driveFolderId: parsed.driveFolderId,
            driveFolderName: parsed.driveFolderName,
            driveFolderUrl: parsed.driveFolderUrl,
            driveAutoSync: parsed.driveAutoSync,
            driveScopeMode: parsed.driveScopeMode,
            updatedAt: Date.now(),
          });
        } else if (!parsed.driveStorageConfigured && !parsed.driveFolderId) {
          writeCachedDriveFolder(null);
        }
        return parsed;
      }
      // First-time sign-in: create owner-only Firestore user profile
      userDocExistsInFirestore = false;
      const fresh = defaultProfile(summary);
      await setDoc(refDoc, {
        uid: summary.uid,
        displayName: summary.displayName,
        photoURL: summary.photoURL || "",
        driveStorageConfigured: false,
        driveStorageEnabled: true,
        driveOnboardingSkipped: false,
        driveFolderId: "",
        driveFolderName: "",
        driveFolderUrl: "",
        driveAutoSync: true,
        driveScopeMode: "drive",
        createdAt: serverTimestamp(),
        updatedAt: serverTimestamp(),
      });
      userDocExistsInFirestore = true;
      storageProfile.value = fresh;
      return fresh;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.toLowerCase().includes("missing or insufficient permissions")) {
        handleFirestoreError(err, FirestoreOperationType.GET, path);
      }
      // Offline / network fallback keeps profile usable (preferring localStorage cache)
      const cached = readCachedDriveFolder(summary.uid);
      const fallback = storageProfile.value ?? {
        ...defaultProfile(summary),
        ...(cached
          ? {
              driveStorageConfigured: cached.driveStorageConfigured,
              driveStorageEnabled: cached.driveStorageEnabled,
              driveOnboardingSkipped: cached.driveOnboardingSkipped,
              driveFolderId: cached.driveFolderId,
              driveFolderName: cached.driveFolderName,
              driveFolderUrl: cached.driveFolderUrl,
              driveAutoSync: cached.driveAutoSync,
              driveScopeMode: cached.driveScopeMode ?? "drive",
            }
          : {}),
      };
      storageProfile.value = fallback;
      return fallback;
    } finally {
      profileLoading.value = false;
    }
  }

  async function persistProfilePatch(patch: Partial<UserDriveStorageProfile>): Promise<void> {
    const u = user.value;
    if (!u) return;
    const merged: UserDriveStorageProfile = {
      ...(storageProfile.value ?? defaultProfile(u)),
      ...patch,
      uid: u.uid,
      displayName: u.displayName,
      photoURL: u.photoURL || "",
    };
    storageProfile.value = merged;

    if (merged.driveStorageConfigured && merged.driveFolderId) {
      writeCachedDriveFolder({
        uid: u.uid,
        driveStorageConfigured: merged.driveStorageConfigured,
        driveStorageEnabled: merged.driveStorageEnabled,
        driveOnboardingSkipped: merged.driveOnboardingSkipped,
        driveFolderId: merged.driveFolderId,
        driveFolderName: merged.driveFolderName,
        driveFolderUrl: merged.driveFolderUrl,
        driveAutoSync: merged.driveAutoSync,
        driveScopeMode: merged.driveScopeMode,
        updatedAt: Date.now(),
      });
    } else if (!merged.driveStorageConfigured && !merged.driveFolderId) {
      writeCachedDriveFolder(null);
    }

    const path = `users/${u.uid}`;
    const refDoc = doc(db, "users", u.uid);
    const payload = {
      uid: merged.uid,
      displayName: merged.displayName,
      photoURL: merged.photoURL || "",
      driveStorageConfigured: merged.driveStorageConfigured,
      driveStorageEnabled: merged.driveStorageEnabled,
      driveOnboardingSkipped: merged.driveOnboardingSkipped,
      driveFolderId: merged.driveFolderId,
      driveFolderName: merged.driveFolderName,
      driveFolderUrl: merged.driveFolderUrl,
      driveAutoSync: merged.driveAutoSync,
      driveScopeMode: merged.driveScopeMode,
      updatedAt: serverTimestamp(),
    };
    try {
      if (userDocExistsInFirestore) {
        await updateDoc(refDoc, payload);
      } else {
        await setDoc(refDoc, { ...payload, createdAt: serverTimestamp() });
        userDocExistsInFirestore = true;
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.toLowerCase().includes("missing or insufficient permissions")) {
        handleFirestoreError(err, FirestoreOperationType.WRITE, path);
      }
      throw err;
    }
  }

  async function fetchDriveAbout(): Promise<DriveStorageAboutResponse | null> {
    if (!hasValidDriveToken.value) return null;
    try {
      const res = await driveApi.getUserStorageAbout();
      driveAbout.value = res;
      return res;
    } catch {
      return null;
    }
  }

  function init(): void {
    if (initialized) return;
    initialized = true;
    registerStoreApiAuthProvider();
    registerStoreDriveContextProvider();
    unsubscribeAuth = onAuthStateChanged(auth, async (fbUser) => {
      if (!fbUser) {
        currentFirebaseUser = null;
        user.value = null;
        storageProfile.value = null;
        driveAbout.value = null;
        userDocExistsInFirestore = false;
        pendingRetryNativeToken = null;
        resetApiAuthRefreshCache();
        clearGatewayErrorState();
        setDriveToken("", null);
        onboardingOpen.value = false;
        authReady.value = true;
        return;
      }
      const prevUid = user.value?.uid ?? "";
      currentFirebaseUser = fbUser;
      const summary = toUserSummary(fbUser);
      if (prevUid !== summary.uid) {
        resetApiAuthRefreshCache();
        clearGatewayErrorState();
      }
      user.value = summary;
      if (!gatewayForbiddenMessage.value && !gatewayReauthRequired.value) {
        authError.value = null;
      }

      // 冷启动恢复访问令牌：Tauri 端仅从 Keystore 原生桥接获取至内存，Web 端沿用浏览器会话缓存。
      if (isTauriRuntime()) {
        await getNativeDriveAccessToken(false);
      } else if (!hasValidDriveToken.value) {
        const cached = readSessionToken(summary.uid);
        if (cached) {
          driveAccessToken.value = cached.token;
          tokenExpiresAt.value = cached.expiresAt;
          driveScopeMode.value = cached.scopeMode;
        }
      }

      // Immediately hydrate cached Drive folder binding on cold load before Firestore finishes
      if (!storageProfile.value?.driveFolderId) {
        const cachedFolder = readCachedDriveFolder(summary.uid);
        if (cachedFolder) {
          storageProfile.value = {
            ...defaultProfile(summary),
            driveStorageConfigured: cachedFolder.driveStorageConfigured,
            driveStorageEnabled: cachedFolder.driveStorageEnabled,
            driveOnboardingSkipped: cachedFolder.driveOnboardingSkipped,
            driveFolderId: cachedFolder.driveFolderId,
            driveFolderName: cachedFolder.driveFolderName,
            driveFolderUrl: cachedFolder.driveFolderUrl,
            driveAutoSync: cachedFolder.driveAutoSync,
            driveScopeMode: cachedFolder.driveScopeMode ?? driveScopeMode.value,
          };
        }
      }

      const profile = await loadUserProfile(summary);
      authReady.value = true;

      if (hasValidDriveToken.value && canAccessWorkspace.value) {
        void fetchDriveAbout();
      }

      // First-time onboarding trigger: guide new Google users to bind Google Drive storage
      if (canAccessWorkspace.value && !profile.driveStorageConfigured && !profile.driveOnboardingSkipped) {
        onboardingOpen.value = true;
      }
    });
  }

  function dispose(): void {
    unsubscribeAuth?.();
    unsubscribeAuth = null;
    initialized = false;
  }

  async function signInWithGoogle(
    scopeMode: DriveScopeMode = "drive",
    forceConsent = false,
  ): Promise<boolean> {
    if (isTauriRuntime()) {
      authError.value = null;
      popupFallbackUrl.value = null;

      const clientId = getAndroidOAuthClientId();
      if (!isValidAndroidOAuthClientId(clientId)) {
        authError.value = getAndroidOAuthConfigMissingMessage(pick);
        return false;
      }

      authBusy.value = true;
      try {
        registerStoreApiAuthProvider();
        registerStoreDriveContextProvider();
        const scope = `openid email profile ${DRIVE_SCOPE_URLS[scopeMode]}`;
        const nativeResult = await tauriBridge.oauthSignInGoogle({ clientId, scope });
        const credential = GoogleAuthProvider.credential(
          nativeResult.idToken || null,
          nativeResult.accessToken || null,
        );
        const result = await signInWithCredential(auth, credential);
        currentFirebaseUser = result.user;
        resetApiAuthRefreshCache();
        clearGatewayErrorState();
        const summary = toUserSummary(result.user, nativeResult.email);
        user.value = summary;
        pendingRetryNativeToken = null;
        if (nativeResult.accessToken) {
          setDriveToken(
            summary.uid,
            nativeResult.accessToken,
            scopeMode,
            nativeResult.expiresAtMs,
          );
        }
        const profile = await loadUserProfile(summary);
        authReady.value = true;
        if (nativeResult.accessToken && canAccessWorkspace.value) {
          await fetchDriveAbout();
        }
        if (canAccessWorkspace.value && !profile.driveStorageConfigured && !profile.driveOnboardingSkipped) {
          onboardingOpen.value = true;
        } else if (profile.driveScopeMode !== scopeMode && nativeResult.accessToken) {
          await persistProfilePatch({ driveScopeMode: scopeMode });
        }
        return true;
      } catch (err) {
        authError.value = mapAuthErrorToUserMessage(err, pick);
        return false;
      } finally {
        authBusy.value = false;
      }
    }

    if (redirect127ToLocalhostIfNeeded()) {
      return false;
    }
    authError.value = null;
    popupFallbackUrl.value = null;

    if (isEmbeddedIframe()) {
      popupFallbackUrl.value = getStandaloneBrowserUrl();
    }

    authBusy.value = true;
    try {
      const provider = buildGoogleDriveProvider(scopeMode, forceConsent);
      const result = await signInWithPopup(auth, provider);
      const cred = GoogleAuthProvider.credentialFromResult(result);
      const accessToken = cred?.accessToken || null;
      currentFirebaseUser = result.user;
      resetApiAuthRefreshCache();
      clearGatewayErrorState();
      const summary = toUserSummary(result.user);
      user.value = summary;
      if (accessToken) {
        setDriveToken(summary.uid, accessToken, scopeMode);
      }
      const profile = await loadUserProfile(summary);
      authReady.value = true;
      if (accessToken && canAccessWorkspace.value) {
        await fetchDriveAbout();
      }
      if (canAccessWorkspace.value && !profile.driveStorageConfigured && !profile.driveOnboardingSkipped) {
        onboardingOpen.value = true;
      } else if (profile.driveScopeMode !== scopeMode && accessToken) {
        await persistProfilePatch({ driveScopeMode: scopeMode });
      }
      return true;
    } catch (err) {
      const code = extractFirebaseAuthErrorCode(err);
      if (
        code === "auth/popup-blocked" ||
        code === "auth/popup-closed-by-user" ||
        code === "auth/cancelled-popup-request" ||
        code === "auth/unauthorized-domain"
      ) {
        popupFallbackUrl.value = getStandaloneBrowserUrl();
      }
      authError.value = mapAuthErrorToUserMessage(err, pick);
      return false;
    } finally {
      authBusy.value = false;
    }
  }

  async function reconnectDrive(
    scopeMode: DriveScopeMode = "drive",
  ): Promise<boolean> {
    if (isTauriRuntime()) {
      authError.value = null;
      popupFallbackUrl.value = null;
      if (user.value && scopeMode === driveScopeMode.value) {
        authBusy.value = true;
        try {
          const refreshed = await getNativeDriveAccessToken(true);
          if (refreshed) {
            await fetchDriveAbout();
            return true;
          }
        } finally {
          authBusy.value = false;
        }
      }
      return signInWithGoogle(scopeMode, true);
    }

    if (redirect127ToLocalhostIfNeeded()) {
      return false;
    }
    const targetScope: DriveScopeMode = scopeMode;
    authError.value = null;
    popupFallbackUrl.value = null;
    authBusy.value = true;
    try {
      const provider = buildGoogleDriveProvider(targetScope, true);
      const current = auth.currentUser;
      const result = current
        ? await reauthenticateWithPopup(current, provider)
        : await signInWithPopup(auth, provider);
      const cred = GoogleAuthProvider.credentialFromResult(result);
      const accessToken = cred?.accessToken || null;
      currentFirebaseUser = result.user;
      const summary = toUserSummary(result.user);
      user.value = summary;
      if (!accessToken) {
        authError.value = pick(
          "Google 未返回 Drive 访问令牌，请重新授权并允许 Google Drive 权限。",
          "Google did not return a Drive access token. Please allow Google Drive permission.",
        );
        return false;
      }
      setDriveToken(summary.uid, accessToken, targetScope);
      if (storageProfile.value && storageProfile.value.driveScopeMode !== targetScope) {
        await persistProfilePatch({ driveScopeMode: targetScope });
      }
      await fetchDriveAbout();
      return true;
    } catch (err) {
      const code = extractFirebaseAuthErrorCode(err);
      if (
        code === "auth/popup-blocked" ||
        code === "auth/popup-closed-by-user" ||
        code === "auth/cancelled-popup-request" ||
        code === "auth/unauthorized-domain"
      ) {
        popupFallbackUrl.value = getStandaloneBrowserUrl();
      }
      authError.value = mapAuthErrorToUserMessage(err, pick);
      return false;
    } finally {
      authBusy.value = false;
    }
  }

  async function bindDriveFolderSelection(options: {
    folderId: string;
    folderName?: string;
    folderUrl?: string;
    autoSync?: boolean;
  }): Promise<void> {
    const folderId = options.folderId.trim().slice(0, 200);
    if (!folderId) return;
    const folderName = ((options.folderName ?? "").trim() || folderId).slice(0, 200);
    const folderUrl =
      (options.folderUrl ?? "").trim() ||
      `https://drive.google.com/drive/folders/${encodeURIComponent(folderId)}`;
    const autoSync = options.autoSync ?? storageProfile.value?.driveAutoSync ?? true;

    const u = user.value;
    if (!u) {
      return;
    }
    writeCachedDriveFolder({
      uid: u.uid,
      driveStorageConfigured: true,
      driveStorageEnabled: true,
      driveOnboardingSkipped: false,
      driveFolderId: folderId,
      driveFolderName: folderName,
      driveFolderUrl: folderUrl,
      driveAutoSync: autoSync,
      driveScopeMode: storageProfile.value?.driveScopeMode ?? driveScopeMode.value,
      updatedAt: Date.now(),
    });
    await persistProfilePatch({
      driveStorageConfigured: true,
      driveStorageEnabled: true,
      driveOnboardingSkipped: false,
      driveFolderId: folderId,
      driveFolderName: folderName,
      driveFolderUrl: folderUrl,
      driveAutoSync: autoSync,
      driveScopeMode: storageProfile.value?.driveScopeMode ?? driveScopeMode.value,
    });
  }

  async function clearDriveFolderBinding(): Promise<void> {
    writeCachedDriveFolder(null);
    if (!user.value) {
      if (storageProfile.value) {
        storageProfile.value = {
          ...storageProfile.value,
          driveStorageConfigured: false,
          driveFolderId: "",
          driveFolderName: "",
          driveFolderUrl: "",
        };
      }
      return;
    }
    await persistProfilePatch({
      driveStorageConfigured: false,
      driveFolderId: "",
      driveFolderName: "",
      driveFolderUrl: "",
    });
  }

  async function setupDriveStorage(options: {
    mode: "create" | "bind";
    folderName?: string;
    folderRef?: string;
  }): Promise<DriveStorageSetupResponse> {
    if (!hasValidDriveToken.value) {
      const ok = await reconnectDrive();
      if (!ok) {
        throw new Error("请先完成 Google Drive 权限授权后再继续。");
      }
    }
    const res = await driveApi.setupUserStorage({
      mode: options.mode,
      folder_name: options.folderName,
      folder_ref: options.folderRef,
      auto_process_mode: "manual_confirm",
    });
    if (res.about) {
      driveAbout.value = res.about;
    }
    await bindDriveFolderSelection({
      folderId: res.folder_id,
      folderName: res.folder_name,
      folderUrl: res.folder_url,
      autoSync: true,
    });
    return res;
  }

  async function setDriveStorageEnabled(enabled: boolean): Promise<void> {
    await persistProfilePatch({ driveStorageEnabled: enabled });
  }

  async function skipOnboarding(): Promise<void> {
    onboardingOpen.value = false;
    if (user.value) {
      try {
        await persistProfilePatch({ driveOnboardingSkipped: true });
      } catch {
        // Keep drawer closed even if offline
      }
    }
  }

  async function syncFromDrive(autoProcess?: boolean): Promise<DriveStorageSyncResponse> {
    const profile = storageProfile.value;
    if (!profile?.driveFolderId) {
      throw new Error("尚未绑定 Google Drive 存储目录。");
    }
    if (!hasValidDriveToken.value) {
      const ok = await reconnectDrive();
      if (!ok) {
        throw new Error("请先重新授权 Google Drive 访问令牌。");
      }
    }
    return driveApi.syncUserStorage({
      folder_id: profile.driveFolderId,
      folder_name: profile.driveFolderName,
      folder_url: profile.driveFolderUrl,
      ...(autoProcess !== undefined ? { auto_process: autoProcess } : {}),
      wait: false,
    });
  }

  async function signOutUser(): Promise<void> {
    if (isTauriRuntime()) {
      try {
        await tauriBridge.oauthSignOutGoogle();
      } catch {
        // 原生退出失败不阻断清理内存会话状态
      }
      pendingRetryNativeToken = null;
    }
    try {
      await signOut(auth);
    } catch {
      // 离线场景仍保证本地状态清理完毕
    }
    currentFirebaseUser = null;
    resetApiAuthRefreshCache();
    clearGatewayErrorState();
    user.value = null;
    storageProfile.value = null;
    driveAbout.value = null;
    setDriveToken("", null);
    writeCachedDriveFolder(null);
    accountDrawerOpen.value = false;
    onboardingOpen.value = false;
    popupFallbackUrl.value = null;
    authError.value = null;
  }

  async function switchAccount(): Promise<boolean> {
    await signOutUser();
    return signInWithGoogle("drive", true);
  }

  function openOnboarding(): void {
    accountDrawerOpen.value = false;
    onboardingOpen.value = true;
  }

  return {
    user,
    authReady,
    authBusy,
    profileLoading,
    storageProfile,
    driveAccessToken,
    driveScopeMode,
    driveAbout,
    onboardingOpen,
    accountDrawerOpen,
    popupFallbackUrl,
    authError,
    authMode,
    authRequired,
    authMethods,
    authStatusLoaded,
    authStatusLoading,
    authStatusFailed,
    authStatusError,
    authGateEnforced,
    apiTokenConfigured,
    gatewayForbiddenMessage,
    gatewayAuthError,
    gatewayReauthRequired,
    isSignedIn,
    supportsFirebaseAuth,
    supportsApiTokenAuth,
    isGatewayForbidden,
    hasSatisfiedGatewayAuth,
    isGatewayChecking,
    isGatewayBlocked,
    canAccessWorkspace,
    hasValidDriveToken,
    isTauriOAuthConfigured,
    isDriveStorageBound,
    isDriveStorageActive,
    isDriveStorageReady,
    init,
    dispose,
    enableGatewayGate,
    probeAuthStatus,
    saveApiToken,
    removeApiToken,
    getNativeDriveAccessToken,
    signInWithGoogle,
    switchAccount,
    reconnectDrive,
    bindDriveFolderSelection,
    clearDriveFolderBinding,
    setupDriveStorage,
    setDriveStorageEnabled,
    skipOnboarding,
    syncFromDrive,
    fetchDriveAbout,
    signOutUser,
    openOnboarding,
  };
});
