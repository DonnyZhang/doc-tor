/**
 * Tauri 移动端运行时配置读取与占位值校验工具。
 */

import { getApiBaseUrl } from "@/api/client";
import { isTauriRuntime } from "@/utils/runtime";

const ANDROID_OAUTH_CLIENT_ID_RE =
  /^[A-Za-z0-9][A-Za-z0-9_-]{7,}\.apps\.googleusercontent\.com$/;

const PLACEHOLDER_TOKENS = [
  "placeholder",
  "your_",
  "your-",
  "changeme",
  "replace",
  "example",
  "todo",
  "dummy",
  "fake",
  "sample",
  "xxxx",
  "00000000",
] as const;

export interface TauriSetupStatus {
  inTauri: boolean;
  apiBaseUrlConfigured: boolean;
  oauthClientConfigured: boolean;
}

export function getAndroidOAuthClientId(): string {
  const raw =
    typeof import.meta.env?.VITE_GOOGLE_ANDROID_OAUTH_CLIENT_ID === "string"
      ? import.meta.env.VITE_GOOGLE_ANDROID_OAUTH_CLIENT_ID
      : "";
  return raw.trim();
}

export function isValidAndroidOAuthClientId(raw?: string): boolean {
  const candidate = (raw ?? "").trim();
  if (!candidate) return false;
  if (candidate.includes("<") || candidate.includes(">")) return false;
  const lowered = candidate.toLowerCase();
  if (PLACEHOLDER_TOKENS.some((token) => lowered.includes(token))) {
    return false;
  }
  return ANDROID_OAUTH_CLIENT_ID_RE.test(candidate);
}

export function hasConfiguredAndroidOAuthClientId(): boolean {
  return isValidAndroidOAuthClientId(getAndroidOAuthClientId());
}

export function hasConfiguredCloudApiBaseUrl(): boolean {
  return Boolean(getApiBaseUrl());
}

export function getTauriSetupStatus(): TauriSetupStatus {
  return {
    inTauri: isTauriRuntime(),
    apiBaseUrlConfigured: hasConfiguredCloudApiBaseUrl(),
    oauthClientConfigured: hasConfiguredAndroidOAuthClientId(),
  };
}
