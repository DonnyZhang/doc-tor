/**
 * Centralized HTTP & SSE client (ONLY allowed fetch entrypoint across the entire app).
 */

export const API_BASE_URL_STORAGE_KEY = "doc-tor-api-base-url";

export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly detail?: unknown;

  constructor(message: string, status: number, options?: { code?: string; detail?: unknown }) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = options?.code;
    this.detail = options?.detail;
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: BodyInit | Record<string, unknown> | null;
  headers?: Record<string, string>;
  params?: Record<string, string | number | boolean | undefined | null>;
  signal?: AbortSignal;
}

export function validateApiBaseUrl(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error("云端服务地址格式无效，请输入完整的 http 或 https 访问地址。");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("云端服务地址仅支持 http 或 https 协议。");
  }
  if (parsed.search || parsed.hash) {
    throw new Error("云端服务地址不应包含查询参数或锚点片段。");
  }
  const cleanPath = parsed.pathname.replace(/\/+$/, "");
  return `${parsed.origin}${cleanPath}`;
}

function readStoredApiBaseUrl(): string {
  try {
    const raw = localStorage.getItem(API_BASE_URL_STORAGE_KEY);
    if (!raw) return "";
    return validateApiBaseUrl(raw);
  } catch {
    return "";
  }
}

function readEnvApiBaseUrl(): string {
  const raw = typeof import.meta.env?.VITE_API_BASE_URL === "string"
    ? import.meta.env.VITE_API_BASE_URL
    : "";
  if (!raw.trim()) return "";
  try {
    return validateApiBaseUrl(raw);
  } catch {
    return "";
  }
}

export function getApiBaseUrl(): string {
  return readStoredApiBaseUrl() || readEnvApiBaseUrl();
}

export function setApiBaseUrl(raw: string): string {
  const normalized = validateApiBaseUrl(raw);
  if (!normalized) {
    localStorage.removeItem(API_BASE_URL_STORAGE_KEY);
  } else {
    localStorage.setItem(API_BASE_URL_STORAGE_KEY, normalized);
  }
  return normalized;
}

export function resetApiBaseUrl(): void {
  localStorage.removeItem(API_BASE_URL_STORAGE_KEY);
}

export function resolveApiUrl(
  path: string,
  overrideBaseUrl?: string,
): string {
  if (/^https?:\/\//i.test(path)) return path;
  const base =
    overrideBaseUrl !== undefined ? validateApiBaseUrl(overrideBaseUrl) : getApiBaseUrl();
  if (!base) return path;
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${base}${normalizedPath}`;
}

export async function probeServerHealth(baseUrl: string): Promise<{ status: string; version: string }> {
  const normalized = validateApiBaseUrl(baseUrl);
  const url = resolveApiUrl("/health", normalized);
  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(), 8000);
  try {
    const res = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new ApiError(`HTTP ${res.status}`, res.status);
    }
    const data = (await res.json()) as { status?: unknown; version?: unknown };
    if (data?.status !== "ok") {
      throw new Error("Health check failed");
    }
    return {
      status: "ok",
      version: typeof data.version === "string" ? data.version : "",
    };
  } finally {
    globalThis.clearTimeout(timer);
  }
}

function buildUrl(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
): string {
  const resolved = resolveApiUrl(path);
  if (!params) return resolved;
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `${resolved}?${qs}` : resolved;
}

type ExtraHeaderMap = Record<string, string>;
type ExtraHeaderProvider = () => ExtraHeaderMap | Promise<ExtraHeaderMap>;
type ForceRefreshHandler = () => Promise<boolean>;

export type DriveContextProviderPriority = "web" | "native";

export interface DriveContextProviderRegistration {
  getHeaders: ExtraHeaderProvider;
  forceRefresh?: ForceRefreshHandler;
  priority?: DriveContextProviderPriority;
}

let driveContextHeaderProvider: ExtraHeaderProvider | null = null;
let driveForceRefreshHandler: ForceRefreshHandler | null = null;
let driveContextProviderPriority: DriveContextProviderPriority | null = null;
let inFlightForceRefresh: Promise<boolean> | null = null;

function runSingleFlightForceRefresh(): Promise<boolean> {
  if (!driveForceRefreshHandler) return Promise.resolve(false);
  if (inFlightForceRefresh) return inFlightForceRefresh;
  const handler = driveForceRefreshHandler;
  const pending = (async () => {
    try {
      return await handler();
    } catch {
      return false;
    }
  })();
  inFlightForceRefresh = pending;
  void pending.finally(() => {
    if (inFlightForceRefresh === pending) {
      inFlightForceRefresh = null;
    }
  });
  return pending;
}

export function registerDriveContextProvider(
  provider: ExtraHeaderProvider | DriveContextProviderRegistration | null,
): void {
  if (!provider) {
    driveContextHeaderProvider = null;
    driveForceRefreshHandler = null;
    driveContextProviderPriority = null;
    inFlightForceRefresh = null;
    return;
  }
  if (typeof provider === "function") {
    // 若已锁定原生提供器，禁止后续 Web 逻辑将其覆盖。
    if (driveContextProviderPriority === "native") {
      return;
    }
    driveContextHeaderProvider = provider;
    driveContextProviderPriority = "web";
    return;
  }
  const nextPriority: DriveContextProviderPriority = provider.priority ?? "web";
  if (driveContextProviderPriority === "native" && nextPriority !== "native") {
    return;
  }
  driveContextHeaderProvider = provider.getHeaders;
  driveForceRefreshHandler = provider.forceRefresh ?? null;
  driveContextProviderPriority = nextPriority;
}

export function registerDriveForceRefreshHandler(
  handler: ForceRefreshHandler | null,
  priority: DriveContextProviderPriority = "web",
): void {
  // 若已锁定原生提供器，禁止后续低优先级逻辑覆盖或清空 401 强制续期处理器。
  if (driveContextProviderPriority === "native" && priority !== "native") {
    return;
  }
  driveForceRefreshHandler = handler;
}

async function getAuthHeaders(): Promise<Record<string, string>> {
  const headers: Record<string, string> = {};
  const token = localStorage.getItem("doc-tor-api-token");
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (driveContextHeaderProvider) {
    const extra = await driveContextHeaderProvider();
    for (const [k, v] of Object.entries(extra)) {
      if (v) headers[k] = v;
    }
  }
  return headers;
}

async function fetchWithAuthRetry(
  url: string,
  initFactory: (authHeaders: Record<string, string>) => RequestInit,
): Promise<Response> {
  const initialHeaders = await getAuthHeaders();
  const firstRes = await fetch(url, initFactory(initialHeaders));
  if (firstRes.status !== 401 || !driveForceRefreshHandler) {
    return firstRes;
  }
  const refreshed = await runSingleFlightForceRefresh();
  if (!refreshed) {
    return firstRes;
  }
  const retryHeaders = await getAuthHeaders();
  return fetch(url, initFactory(retryHeaders));
}

function formatErrorDetail(detail: unknown): string | null {
  if (detail === null || detail === undefined) return null;
  if (typeof detail === "string") {
    const trimmed = detail.trim();
    return trimmed || null;
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (item && typeof item === "object") {
          const rec = item as Record<string, unknown>;
          const msg = typeof rec.msg === "string" ? rec.msg.trim() : "";
          if (msg) {
            const loc = Array.isArray(rec.loc)
              ? rec.loc
                  .slice(1)
                  .map((segment) => String(segment))
                  .filter(Boolean)
                  .join(".")
              : "";
            return loc ? `${loc}: ${msg}` : msg;
          }
          try {
            return JSON.stringify(item);
          } catch {
            return String(item);
          }
        }
        return String(item);
      })
      .filter(Boolean);
    return parts.length ? parts.join("; ") : null;
  }
  if (typeof detail === "object") {
    const rec = detail as Record<string, unknown>;
    if (typeof rec.message === "string" && rec.message.trim()) {
      return rec.message.trim();
    }
    try {
      return JSON.stringify(detail);
    } catch {
      return String(detail);
    }
  }
  return String(detail);
}

function extractErrorCode(detail: unknown): string | undefined {
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const code = (detail as Record<string, unknown>).code;
    if (typeof code === "string" && code.trim()) return code.trim();
  }
  return undefined;
}

async function extractErrorInfo(
  res: Response,
): Promise<{ message: string; code?: string; detail?: unknown }> {
  const fallback = `HTTP ${res.status}`;
  const contentType = res.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      const errJson = (await res.json()) as { detail?: unknown; message?: unknown; code?: unknown };
      const detail = errJson?.detail;
      const formatted = formatErrorDetail(detail) ?? formatErrorDetail(errJson?.message);
      const code =
        extractErrorCode(detail) ??
        (typeof errJson?.code === "string" && errJson.code.trim() ? errJson.code.trim() : undefined);
      if (formatted) return { message: formatted, code, detail };
    } catch {
      // Fallback to status string
    }
    return { message: fallback };
  }

  try {
    const text = (await res.text()).trim();
    if (!text) return { message: fallback };
    try {
      const errJson = JSON.parse(text) as { detail?: unknown; message?: unknown; code?: unknown };
      const detail = errJson?.detail;
      const formatted = formatErrorDetail(detail) ?? formatErrorDetail(errJson?.message);
      const code =
        extractErrorCode(detail) ??
        (typeof errJson?.code === "string" && errJson.code.trim() ? errJson.code.trim() : undefined);
      if (formatted) return { message: formatted, code, detail };
    } catch {
      if (!text.startsWith("<")) return { message: text.slice(0, 300) };
    }
  } catch {
    // Fallback to status string
  }
  return { message: fallback };
}

function parseContentDispositionFilename(header: string | null): string | null {
  if (!header) return null;
  const utf8Match = header.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim().replace(/^"|"$/g, ""));
    } catch {
      return utf8Match[1].trim().replace(/^"|"$/g, "");
    }
  }
  const plainMatch = header.match(/filename\s*=\s*(?:"([^"]+)"|([^;\s]+))/i);
  const raw = plainMatch?.[1] ?? plainMatch?.[2];
  return raw ? raw.trim() : null;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const url = buildUrl(path, options.params);
  let payload: BodyInit | undefined;
  let isJsonBody = false;
  if (options.body instanceof FormData || typeof options.body === "string") {
    payload = options.body;
  } else if (options.body && typeof options.body === "object") {
    isJsonBody = true;
    payload = JSON.stringify(options.body);
  }

  const res = await fetchWithAuthRetry(url, (authHeaders) => {
    const headers: Record<string, string> = {
      ...authHeaders,
      ...(options.headers ?? {}),
    };
    if (isJsonBody) {
      headers["Content-Type"] = "application/json";
    }
    return {
      method: options.method ?? "GET",
      headers,
      body: payload,
      signal: options.signal,
    };
  });

  if (!res.ok) {
    const info = await extractErrorInfo(res);
    throw new ApiError(info.message, res.status, { code: info.code, detail: info.detail });
  }

  if (res.status === 204) return undefined as T;
  const contentType = res.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    return (await res.json()) as T;
  }
  return (await res.text()) as T;
}

export interface BlobFetchResult {
  blob: Blob;
  filename: string;
  contentType: string;
}

export interface DownloadBlobOptions {
  triggerDownload?: boolean;
  signal?: AbortSignal;
}

export async function apiDownloadBlob(
  path: string,
  fallbackFilename: string,
  params: RequestOptions["params"] | undefined,
  options: { triggerDownload: false; signal?: AbortSignal },
): Promise<BlobFetchResult>;
export async function apiDownloadBlob(
  path: string,
  fallbackFilename: string,
  params?: RequestOptions["params"],
  options?: { triggerDownload?: true; signal?: AbortSignal },
): Promise<void>;
export async function apiDownloadBlob(
  path: string,
  fallbackFilename: string,
  params?: RequestOptions["params"],
  options?: DownloadBlobOptions,
): Promise<void | BlobFetchResult> {
  const url = buildUrl(path, params);
  const res = await fetchWithAuthRetry(url, (authHeaders) => ({
    method: "GET",
    headers: {
      ...authHeaders,
    },
    signal: options?.signal,
  }));

  if (!res.ok) {
    const info = await extractErrorInfo(res);
    throw new ApiError(info.message, res.status, { code: info.code, detail: info.detail });
  }

  const filename =
    parseContentDispositionFilename(res.headers.get("content-disposition")) || fallbackFilename;
  const contentType = res.headers.get("content-type") ?? "application/octet-stream";
  const blob = await res.blob();
  if (options?.triggerDownload === false) {
    return { blob, filename, contentType };
  }
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }
}

export interface TextFetchResult {
  filename: string;
  content: string;
  contentType: string;
}

export async function apiFetchText(
  path: string,
  fallbackFilename = "artifact.yaml",
  params?: RequestOptions["params"],
): Promise<TextFetchResult> {
  const url = buildUrl(path, params);
  const res = await fetchWithAuthRetry(url, (authHeaders) => ({
    method: "GET",
    headers: {
      ...authHeaders,
    },
  }));

  if (!res.ok) {
    const info = await extractErrorInfo(res);
    throw new ApiError(info.message, res.status, { code: info.code, detail: info.detail });
  }

  const filename =
    parseContentDispositionFilename(res.headers.get("content-disposition")) || fallbackFilename;
  const contentType = res.headers.get("content-type") ?? "text/plain; charset=utf-8";
  const content = await res.text();
  return { filename, content, contentType };
}

export interface SseEvent {
  event: string;
  data: unknown;
}

export async function apiStreamSse(
  path: string,
  body: Record<string, unknown>,
  onEvent: (evt: SseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const url = resolveApiUrl(path);
  const res = await fetchWithAuthRetry(url, (authHeaders) => ({
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...authHeaders,
    },
    body: JSON.stringify(body),
    signal,
  }));

  if (!res.ok) {
    const info = await extractErrorInfo(res);
    throw new ApiError(info.message, res.status, { code: info.code, detail: info.detail });
  }
  if (!res.body) {
    throw new ApiError(`HTTP ${res.status}`, res.status);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const flushChunk = (rawBlock: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of rawBlock.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!dataLines.length) return;
    const rawData = dataLines.join("\n");
    try {
      onEvent({ event: eventName, data: JSON.parse(rawData) });
    } catch {
      onEvent({ event: eventName, data: rawData });
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx = buffer.indexOf("\n\n");
    while (idx !== -1) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      flushChunk(block);
      idx = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) {
    flushChunk(buffer);
  }
}
