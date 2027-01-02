/**
 * Tauri v2 强类型 IPC 桥接层（阶段 2 静态契约层）。
 *
 * 与 `src-tauri/src/commands.rs`、`src-tauri/src/models.rs` 以及 v3 规格书第 2.3 节严格对齐，
 * 复用 `@/types/api` 中的 `CapturedIngestRequest`，不重复定义冲突类型。
 */

import { invoke } from "@tauri-apps/api/core";
import type { CapturedIngestRequest } from "@/types/api";
import { isTauriRuntime } from "@/utils/runtime";

export { isTauriRuntime };

export const TAURI_COMMANDS = {
  oauthSignInGoogle: "oauth_sign_in_google",
  oauthGetValidAccessToken: "oauth_get_valid_access_token",
  oauthSignOutGoogle: "oauth_sign_out_google",
  consumePendingShare: "consume_pending_share",
  captureAndSyncSharedContent: "capture_and_sync_shared_content",
  openCaptureWebview: "open_capture_webview",
} as const;

export type TauriCommandName = (typeof TAURI_COMMANDS)[keyof typeof TAURI_COMMANDS];

export type TauriBridgeErrorCode =
  | "not_implemented"
  | "invalid_argument"
  | "unauthorized"
  | "network"
  | "native_bridge_unavailable"
  | "runtime_unavailable"
  | "unsupported_platform"
  | "oauth_error"
  | "share_error"
  | "webview_error"
  | "internal"
  | "unknown";

const KNOWN_ERROR_CODES: ReadonlySet<string> = new Set<TauriBridgeErrorCode>([
  "not_implemented",
  "invalid_argument",
  "unauthorized",
  "network",
  "native_bridge_unavailable",
  "runtime_unavailable",
  "unsupported_platform",
  "oauth_error",
  "share_error",
  "webview_error",
  "internal",
  "unknown",
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isTauriBridgeErrorCode(value: unknown): value is TauriBridgeErrorCode {
  return typeof value === "string" && KNOWN_ERROR_CODES.has(value);
}

export class TauriBridgeError extends Error {
  readonly code: TauriBridgeErrorCode;
  readonly command?: TauriCommandName;
  override readonly cause?: unknown;

  constructor(
    code: TauriBridgeErrorCode,
    message: string,
    options?: { command?: TauriCommandName; cause?: unknown },
  ) {
    super(message);
    this.name = "TauriBridgeError";
    this.code = code;
    this.command = options?.command;
    this.cause = options?.cause;
  }
}

export function isTauriBridgeError(value: unknown): value is TauriBridgeError {
  return value instanceof TauriBridgeError;
}

export function assertTauriRuntime(command?: TauriCommandName): void {
  if (!isTauriRuntime()) {
    throw new TauriBridgeError(
      "runtime_unavailable",
      "当前环境不是 Tauri 原生容器，无法调用原生桥接命令。",
      { command },
    );
  }
}

function normalizeBridgeError(command: TauriCommandName, raw: unknown): TauriBridgeError {
  if (raw instanceof TauriBridgeError) {
    return raw;
  }

  let candidate: unknown = raw;
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (trimmed.startsWith("{")) {
      try {
        candidate = JSON.parse(trimmed) as unknown;
      } catch {
        candidate = raw;
      }
    }
  }

  if (isRecord(candidate)) {
    const code = isTauriBridgeErrorCode(candidate.code) ? candidate.code : "unknown";
    const message =
      typeof candidate.message === "string" && candidate.message.trim()
        ? candidate.message
        : `调用原生命令 ${command} 失败。`;
    return new TauriBridgeError(code, message, {
      command,
      cause: raw,
    });
  }

  if (raw instanceof Error) {
    return new TauriBridgeError("unknown", raw.message || `调用原生命令 ${command} 失败。`, {
      command,
      cause: raw,
    });
  }

  if (typeof raw === "string" && raw.trim()) {
    return new TauriBridgeError("unknown", raw.trim(), { command, cause: raw });
  }

  return new TauriBridgeError("unknown", `调用原生命令 ${command} 失败。`, {
    command,
    cause: raw,
  });
}

async function invokeTauriCommand<TResult>(
  command: TauriCommandName,
  args: Record<string, unknown>,
): Promise<TResult> {
  assertTauriRuntime(command);
  try {
    return await invoke<TResult>(command, args);
  } catch (err: unknown) {
    throw normalizeBridgeError(command, err);
  }
}

export interface OAuthSignInGoogleRequest {
  clientId: string;
  scope: string;
}

export interface OAuthSignInGoogleResponse {
  accessToken: string;
  idToken: string;
  expiresAtMs: number;
  email: string;
}

export interface OAuthGetValidAccessTokenRequest {
  forceRefresh: boolean;
}

export interface OAuthGetValidAccessTokenResponse {
  accessToken: string;
  expiresAtMs: number;
}

export interface OAuthSignOutGoogleResponse {
  cleared: boolean;
}

export type ShareSourceAction = "view" | "send";

export interface PendingSharePayload {
  url?: string;
  text?: string;
  title?: string;
  sourceAction?: ShareSourceAction;
}

export type ConsumePendingShareResponse = PendingSharePayload | null;

export interface CaptureAndSyncSharedContentRequest {
  url?: string;
  text?: string;
  title?: string;
  accessToken: string;
  folderId: string;
  webviewHtmlOverride?: string;
}

export type CaptureSyncStatus = "ok" | "webview_required" | "deleted";

export type CaptureWebviewReason = "wechat_captcha" | "x_login_or_article";

export interface CaptureAndSyncSharedContentResponse {
  status: CaptureSyncStatus;
  webviewReason?: CaptureWebviewReason;
  resolvedUrl?: string;
  bundle?: CapturedIngestRequest;
}

export type CaptureWebviewStatus = "captured" | "canceled";

export interface OpenCaptureWebviewRequest {
  url: string;
  reason: "wechat_captcha" | "x_login_or_article";
}

export interface OpenCaptureWebviewResult {
  status: "captured" | "canceled";
  html?: string;
  finalUrl?: string;
}

export function oauthSignInGoogle(
  request: OAuthSignInGoogleRequest,
): Promise<OAuthSignInGoogleResponse> {
  return invokeTauriCommand<OAuthSignInGoogleResponse>(TAURI_COMMANDS.oauthSignInGoogle, {
    clientId: request.clientId,
    scope: request.scope,
  });
}

export function oauthGetValidAccessToken(
  request: OAuthGetValidAccessTokenRequest,
): Promise<OAuthGetValidAccessTokenResponse> {
  return invokeTauriCommand<OAuthGetValidAccessTokenResponse>(
    TAURI_COMMANDS.oauthGetValidAccessToken,
    {
      forceRefresh: request.forceRefresh,
    },
  );
}

export function oauthSignOutGoogle(): Promise<OAuthSignOutGoogleResponse> {
  return invokeTauriCommand<OAuthSignOutGoogleResponse>(TAURI_COMMANDS.oauthSignOutGoogle, {});
}

export function consumePendingShare(): Promise<ConsumePendingShareResponse> {
  return invokeTauriCommand<ConsumePendingShareResponse>(TAURI_COMMANDS.consumePendingShare, {});
}

export function captureAndSyncSharedContent(
  request: CaptureAndSyncSharedContentRequest,
): Promise<CaptureAndSyncSharedContentResponse> {
  const payload: Record<string, unknown> = {
    accessToken: request.accessToken,
    folderId: request.folderId,
  };
  if (request.url !== undefined) payload.url = request.url;
  if (request.text !== undefined) payload.text = request.text;
  if (request.title !== undefined) payload.title = request.title;
  if (request.webviewHtmlOverride !== undefined) {
    payload.webviewHtmlOverride = request.webviewHtmlOverride;
  }
  return invokeTauriCommand<CaptureAndSyncSharedContentResponse>(
    TAURI_COMMANDS.captureAndSyncSharedContent,
    payload,
  );
}

export function openCaptureWebview(
  request: OpenCaptureWebviewRequest,
): Promise<OpenCaptureWebviewResult> {
  return invokeTauriCommand<OpenCaptureWebviewResult>(TAURI_COMMANDS.openCaptureWebview, {
    url: request.url,
    reason: request.reason,
  });
}

export const tauriBridge = {
  isTauriRuntime,
  assertTauriRuntime,
  oauthSignInGoogle,
  oauthGetValidAccessToken,
  oauthSignOutGoogle,
  consumePendingShare,
  captureAndSyncSharedContent,
  openCaptureWebview,
} as const;
