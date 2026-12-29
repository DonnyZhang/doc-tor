import { readonly, ref } from "vue";
import type { ToastSeverity } from "@/types/api";

export interface ToastItem {
  id: number;
  title?: string;
  message: string;
  severity: ToastSeverity;
  durationMs: number;
  persistent?: boolean;
}

const toasts = ref<ToastItem[]>([]);
const liveAnnouncement = ref("");
const timers = new Map<number, ReturnType<typeof setTimeout>>();
let seq = 1;

function announceForScreenReader(text: string): void {
  const nav = document as Document & { ariaNotify?: (msg: string) => void };
  if (typeof nav.ariaNotify === "function") {
    try {
      nav.ariaNotify(text);
      return;
    } catch {
      // Fallback to live region
    }
  }
  liveAnnouncement.value = "";
  queueMicrotask(() => {
    liveAnnouncement.value = text;
  });
}

function scheduleDismiss(item: ToastItem): void {
  if (item.persistent || item.durationMs <= 0) return;
  clearTimer(item.id);
  const handle = setTimeout(() => {
    dismissToast(item.id);
  }, item.durationMs);
  timers.set(item.id, handle);
}

function clearTimer(id: number): void {
  const existing = timers.get(id);
  if (existing) {
    clearTimeout(existing);
    timers.delete(id);
  }
}

export function dismissToast(id: number): void {
  clearTimer(id);
  toasts.value = toasts.value.filter((t) => t.id !== id);
}

export function pauseToast(id: number): void {
  clearTimer(id);
}

export function resumeToast(id: number): void {
  const found = toasts.value.find((t) => t.id === id);
  if (found) scheduleDismiss(found);
}

export interface PushToastOptions {
  title?: string;
  severity?: ToastSeverity;
  durationMs?: number;
  persistent?: boolean;
}

export function pushToast(message: string, options: PushToastOptions = {}): number {
  const severity = options.severity ?? "info";
  const defaultDuration =
    severity === "error" ? 6500 : severity === "warning" ? 5500 : 3200;
  const item: ToastItem = {
    id: seq++,
    title: options.title,
    message,
    severity,
    durationMs: options.durationMs ?? defaultDuration,
    persistent: options.persistent ?? false,
  };

  // Deduplicate identical active toast messages to avoid spam
  const duplicate = toasts.value.find(
    (t) => t.message === item.message && t.severity === item.severity,
  );
  if (duplicate) {
    scheduleDismiss(duplicate);
    return duplicate.id;
  }

  // Keep stack tidy (max 5 visible floating toasts)
  if (toasts.value.length >= 5) {
    const oldest = toasts.value[0];
    if (oldest) dismissToast(oldest.id);
  }

  toasts.value = [...toasts.value, item];
  announceForScreenReader(item.title ? `${item.title}: ${item.message}` : item.message);
  scheduleDismiss(item);
  return item.id;
}

export function clearAllToasts(): void {
  for (const id of Array.from(timers.keys())) {
    clearTimer(id);
  }
  toasts.value = [];
}

export function useToast() {
  return {
    toasts: readonly(toasts),
    liveAnnouncement: readonly(liveAnnouncement),
    push: pushToast,
    info: (msg: string, title?: string) => pushToast(msg, { severity: "info", title }),
    success: (msg: string, title?: string) => pushToast(msg, { severity: "success", title }),
    warning: (msg: string, title?: string) => pushToast(msg, { severity: "warning", title }),
    error: (msg: string, title?: string) => pushToast(msg, { severity: "error", title }),
    dismiss: dismissToast,
    pause: pauseToast,
    resume: resumeToast,
    clearAll: clearAllToasts,
  };
}
