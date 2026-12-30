/**
 * Firebase Auth (Google Sign-In + Drive OAuth scopes) & Firestore Enterprise initialization.
 * Strictly follows Firebase Web SDK integration guidelines:
 * - signInWithPopup only (never signInWithRedirect or raw GIS)
 * - explicit browserLocalPersistence so page refreshes preserve sign-in state
 * - 127.0.0.1 -> localhost guard + embedded webview fallback detection
 * - structured FirestoreErrorInfo logging on permission errors
 */

import { initializeApp } from "firebase/app";
import {
  browserLocalPersistence,
  getAuth,
  GoogleAuthProvider,
  setPersistence,
} from "firebase/auth";
import { getFirestore } from "firebase/firestore";
import firebaseConfig from "../../firebase-applet-config.json";

export type DriveScopeMode = "drive.file" | "drive";

export const DRIVE_SCOPE_URLS: Record<DriveScopeMode, string> = {
  "drive.file": "https://www.googleapis.com/auth/drive.file",
  drive: "https://www.googleapis.com/auth/drive",
};

const app = initializeApp(firebaseConfig);
export const auth = getAuth(app);
export const db = getFirestore(app, firebaseConfig.firestoreDatabaseId);

// Ensure auth state survives page refreshes reliably across desktop & mobile browsers
void setPersistence(auth, browserLocalPersistence).catch(() => {
  // Fallback to default SDK persistence in private browsing modes
});

export function buildGoogleDriveProvider(
  scopeMode: DriveScopeMode = "drive.file",
  forceConsent = false,
): GoogleAuthProvider {
  const provider = new GoogleAuthProvider();
  provider.addScope(DRIVE_SCOPE_URLS[scopeMode]);
  provider.setCustomParameters({
    prompt: forceConsent ? "consent select_account" : "select_account",
  });
  return provider;
}

export function isEmbeddedIframe(): boolean {
  try {
    return typeof window !== "undefined" && window.self !== window.top;
  } catch {
    return true;
  }
}

/**
 * Firebase Auth pre-authorizes `localhost`, not `127.0.0.1`.
 * Returns true if the page redirected to localhost (caller should return early).
 */
export function redirect127ToLocalhostIfNeeded(): boolean {
  if (typeof window === "undefined") return false;
  const standaloneUrl = new URL(window.location.href);
  if (standaloneUrl.hostname === "127.0.0.1") {
    standaloneUrl.hostname = "localhost";
    window.location.replace(standaloneUrl.toString());
    return true;
  }
  return false;
}

export function getStandaloneBrowserUrl(): string {
  if (typeof window === "undefined") return "";
  const url = new URL(window.location.href);
  if (url.hostname === "127.0.0.1") {
    url.hostname = "localhost";
  }
  return url.toString();
}

export enum FirestoreOperationType {
  CREATE = "create",
  UPDATE = "update",
  DELETE = "delete",
  LIST = "list",
  GET = "get",
  WRITE = "write",
}

export interface FirestoreErrorInfo {
  error: string;
  operationType: FirestoreOperationType;
  path: string | null;
  authInfo: {
    userId?: string | null;
    email?: string | null;
    emailVerified?: boolean | null;
    isAnonymous?: boolean | null;
    tenantId?: string | null;
    providerInfo?: Array<{ providerId?: string | null; email?: string | null }>;
  };
}

export function handleFirestoreError(
  error: unknown,
  operationType: FirestoreOperationType,
  path: string | null,
): never {
  const u = auth.currentUser;
  const errInfo: FirestoreErrorInfo = {
    error: error instanceof Error ? error.message : String(error),
    operationType,
    path,
    authInfo: {
      userId: u?.uid,
      email: u?.email,
      emailVerified: u?.emailVerified,
      isAnonymous: u?.isAnonymous,
      tenantId: u?.tenantId,
      providerInfo:
        u?.providerData?.map((p) => ({
          providerId: p.providerId,
          email: p.email,
        })) || [],
    },
  };
  console.error("Firestore Error: ", JSON.stringify(errInfo));
  throw new Error(JSON.stringify(errInfo));
}
