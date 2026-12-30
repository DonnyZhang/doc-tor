/**
 * Centralized HTTP & SSE client (ONLY allowed fetch entrypoint across the entire app).
 */

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: BodyInit | Record<string, unknown> | null;
  headers?: Record<string, string>;
  params?: Record<string, string | number | boolean | undefined | null>;
  signal?: AbortSignal;
}

function buildUrl(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
): string {
  if (!params) return path;
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `${path}?${qs}` : path;
}

type ExtraHeaderProvider = () => Record<string, string>;

let driveContextHeaderProvider: ExtraHeaderProvider | null = null;
let llmContextHeaderProvider: ExtraHeaderProvider | null = null;

export function registerDriveContextProvider(provider: ExtraHeaderProvider | null): void {
  driveContextHeaderProvider = provider;
}

export function registerLlmContextProvider(provider: ExtraHeaderProvider | null): void {
  llmContextHeaderProvider = provider;
}

function getAuthHeaders(): Record<string, string> {
  const headers: Record<string, string> = {};
  const token = localStorage.getItem("doc-tor-api-token");
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (driveContextHeaderProvider) {
    const extra = driveContextHeaderProvider();
    for (const [k, v] of Object.entries(extra)) {
      if (v) headers[k] = v;
    }
  }
  if (llmContextHeaderProvider) {
    const llmExtra = llmContextHeaderProvider();
    for (const [k, v] of Object.entries(llmExtra)) {
      if (v) headers[k] = v;
    }
  }
  return headers;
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
    try {
      return JSON.stringify(detail);
    } catch {
      return String(detail);
    }
  }
  return String(detail);
}

async function extractErrorMessage(res: Response): Promise<string> {
  const fallback = `HTTP ${res.status}`;
  const contentType = res.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      const errJson = (await res.json()) as { detail?: unknown; message?: unknown };
      const formatted =
        formatErrorDetail(errJson?.detail) ?? formatErrorDetail(errJson?.message);
      if (formatted) return formatted;
    } catch {
      // Fallback to status string
    }
    return fallback;
  }

  try {
    const text = (await res.text()).trim();
    if (!text) return fallback;
    try {
      const errJson = JSON.parse(text) as { detail?: unknown; message?: unknown };
      const formatted =
        formatErrorDetail(errJson?.detail) ?? formatErrorDetail(errJson?.message);
      if (formatted) return formatted;
    } catch {
      if (!text.startsWith("<")) return text.slice(0, 300);
    }
  } catch {
    // Fallback to status string
  }
  return fallback;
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
  const headers: Record<string, string> = {
    ...getAuthHeaders(),
    ...(options.headers ?? {}),
  };

  let payload: BodyInit | undefined;
  if (options.body instanceof FormData || typeof options.body === "string") {
    payload = options.body;
  } else if (options.body && typeof options.body === "object") {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(options.body);
  }

  const res = await fetch(url, {
    method: options.method ?? "GET",
    headers,
    body: payload,
    signal: options.signal,
  });

  if (!res.ok) {
    throw new ApiError(await extractErrorMessage(res), res.status);
  }

  if (res.status === 204) return undefined as T;
  const contentType = res.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    return (await res.json()) as T;
  }
  return (await res.text()) as T;
}

export async function apiDownloadBlob(
  path: string,
  fallbackFilename: string,
  params?: RequestOptions["params"],
): Promise<void> {
  const url = buildUrl(path, params);
  const res = await fetch(url, {
    method: "GET",
    headers: {
      ...getAuthHeaders(),
    },
  });

  if (!res.ok) {
    throw new ApiError(await extractErrorMessage(res), res.status);
  }

  const filename =
    parseContentDispositionFilename(res.headers.get("content-disposition")) || fallbackFilename;
  const blob = await res.blob();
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
  const res = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...getAuthHeaders(),
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!res.ok) {
    throw new ApiError(await extractErrorMessage(res), res.status);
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
