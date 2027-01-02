/**
 * 运行环境识别工具函数，用于区分普通 Web/PWA 环境与 Tauri 原生容器环境。
 */

interface TauriWindow extends Window {
  __TAURI_INTERNALS__?: unknown;
  __TAURI__?: unknown;
}

export function isTauriRuntime(): boolean {
  if (typeof window === "undefined") return false;
  const win = window as TauriWindow;
  if (win.__TAURI_INTERNALS__ !== undefined || win.__TAURI__ !== undefined) {
    return true;
  }
  const { protocol, hostname } = window.location;
  return protocol === "tauri:" || hostname === "tauri.localhost";
}
