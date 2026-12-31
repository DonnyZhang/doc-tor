import {
  GoogleAuthProvider,
  onAuthStateChanged,
  reauthenticateWithPopup,
  signInWithPopup,
  signOut,
  type User,
} from "firebase/auth";
import { doc, getDoc, serverTimestamp, setDoc, updateDoc } from "firebase/firestore";
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { registerDriveContextProvider } from "@/api/client";
import { driveApi } from "@/api/modules/drive";
import { useByokStore } from "@/stores/byok";
import {
  auth,
  buildGoogleDriveProvider,
  db,
  type DriveScopeMode,
  FirestoreOperationType,
  getStandaloneBrowserUrl,
  handleFirestoreError,
  isEmbeddedIframe,
  redirect127ToLocalhostIfNeeded,
} from "@/firebase";
import type {
  DriveEnqueuePendingResponse,
  DriveStorageAboutResponse,
  DriveStorageSetupResponse,
  DriveStorageSyncResponse,
  UserDriveStorageProfile,
} from "@/types/api";

const DRIVE_TOKEN_SESSION_KEY = "doc-tor-gdrive-oauth-session";
const DRIVE_FOLDER_CACHE_KEY = "doc_tor_drive_folder_cache_v1";
const OFFLINE_AGENT_QUEUE_KEY = "doc-tor-offline-agent-queue-mode";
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

function readOfflineAgentQueuePref(): boolean | null {
  try {
    const raw = localStorage.getItem(OFFLINE_AGENT_QUEUE_KEY);
    if (raw === "true" || raw === "1") return true;
    if (raw === "false" || raw === "0") return false;
  } catch {
    // Ignore storage access errors in restricted browsers
  }
  return null;
}

function writeOfflineAgentQueuePref(enabled: boolean): void {
  try {
    localStorage.setItem(OFFLINE_AGENT_QUEUE_KEY, enabled ? "true" : "false");
  } catch {
    // Ignore storage access errors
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

function toUserSummary(fbUser: User): AuthUserSummary {
  const displayName = (fbUser.displayName || fbUser.email?.split("@")[0] || "Google User")
    .trim()
    .slice(0, 100);
  return {
    uid: fbUser.uid,
    displayName: displayName || "Google User",
    email: fbUser.email || "",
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
  const offlineAgentQueuePref = ref<boolean | null>(readOfflineAgentQueuePref());

  let initialized = false;
  let unsubscribeAuth: (() => void) | null = null;
  let userDocExistsInFirestore = false;

  const isSignedIn = computed(() => Boolean(user.value));
  const hasValidDriveToken = computed(
    () => Boolean(driveAccessToken.value && Date.now() < tokenExpiresAt.value),
  );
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

  function setOfflineAgentQueueMode(enabled: boolean): void {
    const next = Boolean(enabled);
    offlineAgentQueuePref.value = next;
    writeOfflineAgentQueuePref(next);
  }

  const offlineAgentQueueMode = computed<boolean>({
    get() {
      if (offlineAgentQueuePref.value !== null) {
        return offlineAgentQueuePref.value;
      }
      return true;
    },
    set(val: boolean) {
      setOfflineAgentQueueMode(val);
    },
  });

  // Register centralized Drive OAuth header provider for all backend API requests
  // Note: Use X-DocTor-Drive-* (not X-Google-*) because Google Frontend (GFE) on Cloud Run strips X-Google-* headers.
  registerDriveContextProvider(() => {
    const headers: Record<string, string> = {};
    if (driveAccessToken.value) {
      if (Date.now() < tokenExpiresAt.value) {
        headers["X-DocTor-Drive-Token"] = driveAccessToken.value;
      } else {
        writeSessionToken(null);
      }
    }
    if (isDriveStorageActive.value && storageProfile.value?.driveFolderId) {
      headers["X-DocTor-Drive-Folder-Id"] = storageProfile.value.driveFolderId;
      if (storageProfile.value.driveFolderName) {
        headers["X-DocTor-Drive-Folder-Name"] = encodeURIComponent(
          storageProfile.value.driveFolderName,
        );
      }
    }
    return headers;
  });

  function setDriveToken(uid: string, token: string | null, scopeMode: DriveScopeMode = "drive.file") {
    if (!token) {
      driveAccessToken.value = null;
      tokenExpiresAt.value = 0;
      writeSessionToken(null);
      return;
    }
    const expiresAt = Date.now() + TOKEN_TTL_MS;
    driveAccessToken.value = token;
    tokenExpiresAt.value = expiresAt;
    driveScopeMode.value = scopeMode;
    writeSessionToken({ uid, token, scopeMode, expiresAt });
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

  let pendingFlushPromise: Promise<DriveEnqueuePendingResponse | null> | null = null;

  async function flushPendingDriveQueue(): Promise<DriveEnqueuePendingResponse | null> {
    if (!isDriveStorageReady.value || !storageProfile.value?.driveFolderId) {
      return null;
    }
    if (pendingFlushPromise) {
      return pendingFlushPromise;
    }
    const folderId = storageProfile.value.driveFolderId;
    const folderName = storageProfile.value.driveFolderName || undefined;
    pendingFlushPromise = driveApi
      .enqueuePending({
        folder_id: folderId,
        folder_name: folderName,
      })
      .catch(() => null)
      .finally(() => {
        pendingFlushPromise = null;
      });
    return pendingFlushPromise;
  }

  function init(): void {
    if (initialized) return;
    initialized = true;
    const byokStore = useByokStore();
    unsubscribeAuth = onAuthStateChanged(auth, async (fbUser) => {
      if (!fbUser) {
        user.value = null;
        storageProfile.value = null;
        driveAbout.value = null;
        userDocExistsInFirestore = false;
        setDriveToken("", null);
        byokStore.setScope(null);
        onboardingOpen.value = false;
        authReady.value = true;
        return;
      }
      const summary = toUserSummary(fbUser);
      user.value = summary;
      authError.value = null;
      byokStore.setScope(summary.uid);

      // Restore ephemeral same-tab Drive OAuth token if still valid
      if (!hasValidDriveToken.value) {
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

      if (hasValidDriveToken.value) {
        void fetchDriveAbout();
      }

      // First-time onboarding trigger: guide new Google users to bind Google Drive storage
      if (!profile.driveStorageConfigured && !profile.driveOnboardingSkipped) {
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
      const summary = toUserSummary(result.user);
      user.value = summary;
      if (accessToken) {
        setDriveToken(summary.uid, accessToken, scopeMode);
      }
      const profile = await loadUserProfile(summary);
      if (accessToken) {
        await fetchDriveAbout();
      }
      if (!profile.driveStorageConfigured && !profile.driveOnboardingSkipped) {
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
      authError.value = err instanceof Error ? err.message : String(err);
      return false;
    } finally {
      authBusy.value = false;
    }
  }

  async function reconnectDrive(
    scopeMode: DriveScopeMode = "drive",
    options?: { autoFlushPending?: boolean },
  ): Promise<boolean> {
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
      const summary = toUserSummary(result.user);
      user.value = summary;
      if (!accessToken) {
        throw new Error("Google did not return a Drive access token. Please allow Google Drive permission.");
      }
      setDriveToken(summary.uid, accessToken, targetScope);
      if (storageProfile.value && storageProfile.value.driveScopeMode !== targetScope) {
        await persistProfilePatch({ driveScopeMode: targetScope });
      }
      await fetchDriveAbout();
      if (options?.autoFlushPending !== false) {
        void flushPendingDriveQueue();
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
      authError.value = err instanceof Error ? err.message : String(err);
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
    const folderId = options.folderId.trim();
    if (!folderId) return;
    const folderName = (options.folderName ?? "").trim() || folderId;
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
    void flushPendingDriveQueue();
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
    await signOut(auth);
    user.value = null;
    storageProfile.value = null;
    driveAbout.value = null;
    setDriveToken("", null);
    writeCachedDriveFolder(null);
    useByokStore().clearOnSignOut();
    accountDrawerOpen.value = false;
    onboardingOpen.value = false;
    popupFallbackUrl.value = null;
    authError.value = null;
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
    isSignedIn,
    hasValidDriveToken,
    isDriveStorageBound,
    isDriveStorageActive,
    isDriveStorageReady,
    offlineAgentQueueMode,
    init,
    dispose,
    signInWithGoogle,
    reconnectDrive,
    bindDriveFolderSelection,
    setupDriveStorage,
    setDriveStorageEnabled,
    setOfflineAgentQueueMode,
    skipOnboarding,
    syncFromDrive,
    fetchDriveAbout,
    flushPendingDriveQueue,
    signOutUser,
    openOnboarding,
  };
});
