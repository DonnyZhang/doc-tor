/**
 * Centralized HTTP & SSE client (ONLY allowed fetch entrypoint across the entire app).
 */

export const API_BASE_URL_STORAGE_KEY = "doc-tor-api-base-url";
export const API_TOKEN_STORAGE_KEY = "doc-tor-api-token";
export const AUTH_ERROR_HEADER = "X-DocTor-Auth-Error";

export const AUTH_ERROR_CODES = {
  apiAuthRequired: "api_auth_required",
  firebaseTokenExpired: "firebase_token_expired",
  firebaseUserForbidden: "firebase_user_forbidden",
  driveAuthRequired: "drive_auth_required",
} as const;

export type GatewayAuthMode = "open_local" | "api_token" | "firebase_id_token";

export interface GatewayAuthStatus {
  auth_mode: GatewayAuthMode;
  auth_required: boolean;
  methods: GatewayAuthMode[];
}

export type ApiAuthFailureReason =
  | "refresh_failed"
  | "reauth_required"
  | "api_auth_required";

export type ApiAuthTokenProvider = (
  forceRefresh?: boolean,
) => Promise<string | null> | string | null;

export interface ApiAuthProviderRegistration {
  getToken: ApiAuthTokenProvider;
  onAuthFailure?: (reason: ApiAuthFailureReason) => void;
  onForbidden?: (message: string) => void;
}

export const GATEWAY_FORBIDDEN_MESSAGE_ZH =
  "当前 Google 账号邮箱未通过验证，或不在本实例允许访问的白名单内，请切换授权账号后重试。";
const GATEWAY_REAUTH_MESSAGE_ZH =
  "当前登录会话已失效，请重新使用 Google 账号登录后继续访问。";
const GATEWAY_API_AUTH_REQUIRED_MESSAGE_ZH =
  "当前服务需要身份认证后方可访问，请先登录或填写有效的接口访问令牌。";
const GATEWAY_TOKEN_INVALID_MESSAGE_ZH =
  "接口访问令牌无效或已过期，请重新输入有效的接口访问令牌。";
const GATEWAY_DRIVE_AUTH_REQUIRED_MESSAGE_ZH =
  "Google Drive 授权已失效，请重新授权 Google Drive 后重试。";

function isJsonContentType(contentType: string): boolean {
  return contentType.toLowerCase().includes("json");
}

const VALID_AUTH_MODES: ReadonlySet<string> = new Set<GatewayAuthMode>([
  "open_local",
  "api_token",
  "firebase_id_token",
]);

export function getApiToken(): string {
  try {
    return (localStorage.getItem(API_TOKEN_STORAGE_KEY) ?? "").trim();
  } catch {
    return "";
  }
}

export function setApiToken(raw: string): string {
  const normalized = raw.trim();
  try {
    if (!normalized) {
      localStorage.removeItem(API_TOKEN_STORAGE_KEY);
    } else {
      localStorage.setItem(API_TOKEN_STORAGE_KEY, normalized);
    }
  } catch {
    // 忽略受限存储环境异常
  }
  return normalized;
}

export function clearApiToken(): void {
  try {
    localStorage.removeItem(API_TOKEN_STORAGE_KEY);
  } catch {
    // 忽略受限存储环境异常
  }
}

export function hasApiToken(): boolean {
  return Boolean(getApiToken());
}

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

export async function fetchAuthStatus(
  overrideBaseUrl?: string,
  signal?: AbortSignal,
): Promise<GatewayAuthStatus> {
  const url = resolveApiUrl("/api/v1/auth/status", overrideBaseUrl);
  const controller = signal ? null : new AbortController();
  const timer = controller
    ? globalThis.setTimeout(() => controller.abort(), 8000)
    : null;
  try {
    const res = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: signal ?? controller?.signal,
    });
    if (!res.ok) {
      throw new ApiError(`HTTP ${res.status}`, res.status);
    }
    const contentType = res.headers.get("content-type") ?? "";
    if (!isJsonContentType(contentType)) {
      throw new Error("服务端鉴权状态响应格式异常。");
    }
    const parsed: unknown = await res.json();
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("服务端鉴权状态响应结构无效。");
    }
    const raw = parsed as Record<string, unknown>;
    if (typeof raw.auth_mode !== "string" || !VALID_AUTH_MODES.has(raw.auth_mode)) {
      throw new Error("服务端鉴权模式字段无效。");
    }
    if (typeof raw.auth_required !== "boolean") {
      throw new Error("服务端鉴权开关字段无效。");
    }
    if (!Array.isArray(raw.methods)) {
      throw new Error("服务端鉴权方式列表字段无效。");
    }
    const authMode = raw.auth_mode as GatewayAuthMode;
    const authRequired = raw.auth_required;
    const methods = raw.methods.filter(
      (item): item is GatewayAuthMode =>
        typeof item === "string" && VALID_AUTH_MODES.has(item),
    );
    if (authRequired && methods.length === 0) {
      throw new Error("服务端鉴权方式列表为空。");
    }
    return {
      auth_mode: authMode,
      auth_required: authRequired,
      methods,
    };
  } finally {
    if (timer !== null) {
      globalThis.clearTimeout(timer);
    }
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
  onAuthRequired?: () => void;
  priority?: DriveContextProviderPriority;
}

let driveContextHeaderProvider: ExtraHeaderProvider | null = null;
let driveForceRefreshHandler: ForceRefreshHandler | null = null;
let driveAuthRequiredHandler: (() => void) | null = null;
let driveContextProviderPriority: DriveContextProviderPriority | null = null;
let inFlightForceRefresh: Promise<boolean> | null = null;

let currentGatewayAuthMode: GatewayAuthMode | null = null;
let apiAuthTokenProvider: ApiAuthTokenProvider | null = null;
let apiAuthFailureHandler: ((reason: ApiAuthFailureReason) => void) | null = null;
let apiAuthForbiddenHandler: ((message: string) => void) | null = null;
let inFlightApiAuthRefresh: Promise<string | null> | null = null;
let lastRefreshedApiToken: string | null = null;
let apiAuthRefreshGeneration = 0;

export function setGatewayAuthMode(mode: GatewayAuthMode | null): void {
  currentGatewayAuthMode = mode;
}

export function getGatewayAuthMode(): GatewayAuthMode | null {
  return currentGatewayAuthMode;
}

export function resetApiAuthRefreshCache(): void {
  lastRefreshedApiToken = null;
  inFlightApiAuthRefresh = null;
  apiAuthRefreshGeneration += 1;
}

export function registerApiAuthProvider(
  provider: ApiAuthTokenProvider | ApiAuthProviderRegistration | null,
): void {
  if (!provider) {
    apiAuthTokenProvider = null;
    apiAuthFailureHandler = null;
    apiAuthForbiddenHandler = null;
    resetApiAuthRefreshCache();
    return;
  }
  if (typeof provider === "function") {
    apiAuthTokenProvider = provider;
    apiAuthFailureHandler = null;
    apiAuthForbiddenHandler = null;
    return;
  }
  apiAuthTokenProvider = provider.getToken;
  apiAuthFailureHandler = provider.onAuthFailure ?? null;
  apiAuthForbiddenHandler = provider.onForbidden ?? null;
}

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

async function runSingleFlightApiAuthRefresh(
  observedGeneration: number,
  usedToken: string | null,
): Promise<string | null> {
  if (!apiAuthTokenProvider) return null;
  if (
    apiAuthRefreshGeneration > observedGeneration &&
    lastRefreshedApiToken &&
    lastRefreshedApiToken !== usedToken
  ) {
    return lastRefreshedApiToken;
  }
  if (inFlightApiAuthRefresh) {
    return inFlightApiAuthRefresh;
  }
  const provider = apiAuthTokenProvider;
  const startGeneration = apiAuthRefreshGeneration;
  const pending = (async (): Promise<string | null> => {
    try {
      const raw = await provider(true);
      const nextToken = typeof raw === "string" ? raw.trim() : "";
      if (!nextToken) {
        return null;
      }
      if (apiAuthRefreshGeneration !== startGeneration) {
        return null;
      }
      lastRefreshedApiToken = nextToken;
      apiAuthRefreshGeneration += 1;
      return nextToken;
    } catch {
      return null;
    }
  })();
  inFlightApiAuthRefresh = pending;
  try {
    return await pending;
  } finally {
    if (inFlightApiAuthRefresh === pending) {
      inFlightApiAuthRefresh = null;
    }
  }
}

export function registerDriveContextProvider(
  provider: ExtraHeaderProvider | DriveContextProviderRegistration | null,
): void {
  if (!provider) {
    driveContextHeaderProvider = null;
    driveForceRefreshHandler = null;
    driveAuthRequiredHandler = null;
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
  driveAuthRequiredHandler = provider.onAuthRequired ?? null;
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

export function registerDriveAuthRequiredHandler(
  handler: (() => void) | null,
  priority: DriveContextProviderPriority = "web",
): void {
  if (driveContextProviderPriority === "native" && priority !== "native") {
    return;
  }
  driveAuthRequiredHandler = handler;
}

type RequestTargetKind = "public" | "mcp" | "gateway_api" | "other_internal" | "external";

interface ClassifiedRequestTarget {
  kind: RequestTargetKind;
  pathname: string;
}

interface TrustedOriginAndPrefix {
  origin: string;
  basePrefix: string;
}

function getTrustedOriginAndPrefix(): TrustedOriginAndPrefix | null {
  const configuredBase = getApiBaseUrl();
  if (configuredBase) {
    try {
      const parsed = new URL(configuredBase);
      return {
        origin: parsed.origin,
        basePrefix: parsed.pathname.replace(/\/+$/, ""),
      };
    } catch {
      return null;
    }
  }
  if (typeof window !== "undefined" && window.location) {
    const rawOrigin = window.location.origin;
    if (typeof rawOrigin === "string" && rawOrigin && rawOrigin !== "null") {
      return { origin: rawOrigin, basePrefix: "" };
    }
    if (typeof window.location.href === "string" && window.location.href) {
      try {
        const parsed = new URL(window.location.href);
        if (parsed.origin && parsed.origin !== "null") {
          return { origin: parsed.origin, basePrefix: "" };
        }
      } catch {
        return null;
      }
    }
  }
  return null;
}

const ENCODED_SLASH_RE = /%(?:25)*(?:2f|5c)/i;

function normalizePathSegments(rawPath: string): string | null {
  if (rawPath.includes("\\") || rawPath.includes("\0")) {
    return null;
  }
  const withoutHash = rawPath.split("#", 1)[0] ?? rawPath;
  const withoutQuery = withoutHash.split("?", 1)[0] ?? withoutHash;
  const collapsed = withoutQuery.replace(/\/{2,}/g, "/");
  const withLeadingSlash = collapsed.startsWith("/") ? collapsed : `/${collapsed}`;
  if (/^[/\\]{2}/.test(withLeadingSlash)) {
    return null;
  }
  let resolvedPath = withLeadingSlash;
  try {
    const parsed = new URL(withLeadingSlash, "http://local.invalid");
    if (
      parsed.origin !== "http://local.invalid" ||
      parsed.username ||
      parsed.password
    ) {
      return null;
    }
    resolvedPath = parsed.pathname;
  } catch {
    return null;
  }
  const normalized = resolvedPath.replace(/\/{2,}/g, "/").toLowerCase();
  if (normalized.length > 1) {
    return normalized.replace(/\/+$/, "") || "/";
  }
  return normalized || "/";
}

function classifyRelativePathname(relativePath: string): RequestTargetKind {
  if (
    relativePath === "/health" ||
    relativePath === "/api/v1/auth/status" ||
    relativePath === "/api/v1/drive/oauth/callback"
  ) {
    return "public";
  }
  if (relativePath === "/mcp" || relativePath.startsWith("/mcp/")) {
    return "mcp";
  }
  if (
    relativePath === "/api/v1" ||
    relativePath.startsWith("/api/v1/") ||
    relativePath === "/api/v2" ||
    relativePath.startsWith("/api/v2/")
  ) {
    return "gateway_api";
  }
  return "other_internal";
}

function hasUnsafeEncodedTraversal(
  relativePath: string,
  initialKind: RequestTargetKind,
): boolean {
  if (!ENCODED_SLASH_RE.test(relativePath)) {
    return false;
  }
  let decoded = relativePath;
  for (let round = 0; round < 3; round += 1) {
    let next: string;
    try {
      next = decodeURIComponent(decoded);
    } catch {
      return true;
    }
    if (next === decoded) break;
    decoded = next;
    if (!ENCODED_SLASH_RE.test(decoded)) break;
  }
  if (ENCODED_SLASH_RE.test(decoded) || decoded.includes("\0") || /^[/\\]{2}/.test(decoded)) {
    return true;
  }
  const unified = decoded.replace(/\\/g, "/");
  const renormalized = normalizePathSegments(unified);
  if (!renormalized) {
    return true;
  }
  return classifyRelativePathname(renormalized) !== initialKind;
}

function classifyRequestTarget(pathOrUrl: string): ClassifiedRequestTarget {
  const trimmed = pathOrUrl.trim();
  if (!trimmed || /^[/\\]{2}/.test(trimmed) || trimmed.includes("\\")) {
    return { kind: "external", pathname: "/" };
  }

  let relativePath = "";

  if (/^https?:\/\//i.test(trimmed)) {
    let parsed: URL;
    try {
      parsed = new URL(trimmed);
    } catch {
      return { kind: "external", pathname: "/" };
    }
    if (parsed.username || parsed.password) {
      return { kind: "external", pathname: "/" };
    }
    const trusted = getTrustedOriginAndPrefix();
    if (!trusted || parsed.origin !== trusted.origin) {
      return { kind: "external", pathname: "/" };
    }
    const normalizedFull = normalizePathSegments(parsed.pathname);
    if (!normalizedFull) {
      return { kind: "external", pathname: "/" };
    }
    if (trusted.basePrefix) {
      const normalizedPrefix = normalizePathSegments(trusted.basePrefix);
      if (!normalizedPrefix) {
        return { kind: "external", pathname: "/" };
      }
      if (normalizedFull === normalizedPrefix) {
        relativePath = "/";
      } else if (normalizedFull.startsWith(`${normalizedPrefix}/`)) {
        relativePath = normalizedFull.slice(normalizedPrefix.length) || "/";
      } else {
        return { kind: "external", pathname: normalizedFull };
      }
    } else {
      relativePath = normalizedFull;
    }
  } else if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed)) {
    return { kind: "external", pathname: "/" };
  } else {
    const trusted = getTrustedOriginAndPrefix();
    let candidatePath = trimmed;
    if (trusted) {
      try {
        const parsedRel = new URL(trimmed, `${trusted.origin}/`);
        if (
          parsedRel.origin !== trusted.origin ||
          parsedRel.username ||
          parsedRel.password
        ) {
          return { kind: "external", pathname: "/" };
        }
        candidatePath = parsedRel.pathname;
      } catch {
        return { kind: "external", pathname: "/" };
      }
    }
    const normalizedRel = normalizePathSegments(candidatePath);
    if (!normalizedRel) {
      return { kind: "external", pathname: "/" };
    }
    relativePath = normalizedRel;
  }

  const kind = classifyRelativePathname(relativePath);
  if (hasUnsafeEncodedTraversal(relativePath, kind)) {
    return { kind: "external", pathname: "/" };
  }
  return { kind, pathname: relativePath };
}

function isPassThroughBody(body: unknown): body is BodyInit {
  if (typeof body === "string") return true;
  if (typeof FormData !== "undefined" && body instanceof FormData) return true;
  if (typeof Blob !== "undefined" && body instanceof Blob) return true;
  if (typeof URLSearchParams !== "undefined" && body instanceof URLSearchParams) return true;
  if (typeof ArrayBuffer !== "undefined" && (body instanceof ArrayBuffer || ArrayBuffer.isView(body))) {
    return true;
  }
  if (typeof ReadableStream !== "undefined" && body instanceof ReadableStream) return true;
  return false;
}

function isNonReplayableBody(body: BodyInit | null | undefined): boolean {
  return typeof ReadableStream !== "undefined" && body instanceof ReadableStream;
}

type BearerSource = "none" | "static_api_token" | "firebase_id_token";

interface BuiltAuthHeaders {
  headers: Record<string, string>;
  bearerSource: BearerSource;
  bearerToken: string | null;
}

async function resolveFirebaseBearerToken(): Promise<string> {
  if (!apiAuthTokenProvider) return "";
  try {
    const raw = await apiAuthTokenProvider(false);
    return typeof raw === "string" ? raw.trim() : "";
  } catch {
    return "";
  }
}

async function buildAuthHeaders(
  target: ClassifiedRequestTarget,
  overrideGatewayBearer?: string,
): Promise<BuiltAuthHeaders> {
  if (target.kind === "public" || target.kind === "other_internal" || target.kind === "external") {
    return { headers: {}, bearerSource: "none", bearerToken: null };
  }

  const headers: Record<string, string> = {};
  let bearerSource: BearerSource = "none";
  let bearerToken: string | null = null;

  if (target.kind === "mcp") {
    // MCP 边界严格独立，严禁注入 Firebase ID Token 或 Drive 上下文请求头
    const staticToken = getApiToken();
    if (staticToken) {
      headers.Authorization = `Bearer ${staticToken}`;
      bearerSource = "static_api_token";
      bearerToken = staticToken;
    }
    return { headers, bearerSource, bearerToken };
  }

  if (overrideGatewayBearer) {
    headers.Authorization = `Bearer ${overrideGatewayBearer}`;
    bearerSource = "firebase_id_token";
    bearerToken = overrideGatewayBearer;
  } else if (currentGatewayAuthMode === "firebase_id_token") {
    const fbToken = await resolveFirebaseBearerToken();
    if (fbToken) {
      headers.Authorization = `Bearer ${fbToken}`;
      bearerSource = "firebase_id_token";
      bearerToken = fbToken;
    }
  } else if (currentGatewayAuthMode === "api_token") {
    const staticToken = getApiToken();
    if (staticToken) {
      headers.Authorization = `Bearer ${staticToken}`;
      bearerSource = "static_api_token";
      bearerToken = staticToken;
    }
  } else if (currentGatewayAuthMode === "open_local") {
    // 本地免鉴权模式不注入 Firebase ID Token
  } else {
    const fbToken = await resolveFirebaseBearerToken();
    if (fbToken) {
      headers.Authorization = `Bearer ${fbToken}`;
      bearerSource = "firebase_id_token";
      bearerToken = fbToken;
    } else {
      const staticToken = getApiToken();
      if (staticToken) {
        headers.Authorization = `Bearer ${staticToken}`;
        bearerSource = "static_api_token";
        bearerToken = staticToken;
      }
    }
  }

  if (driveContextHeaderProvider) {
    const extra = await driveContextHeaderProvider();
    for (const [k, v] of Object.entries(extra)) {
      if (v) headers[k] = v;
    }
  }

  return { headers, bearerSource, bearerToken };
}

async function readAuthErrorCode(res: Response): Promise<string> {
  const headerCode = res.headers.get(AUTH_ERROR_HEADER)?.trim().toLowerCase();
  if (headerCode) return headerCode;
  const contentType = res.headers.get("content-type") ?? "";
  if (!isJsonContentType(contentType) || typeof res.clone !== "function") {
    return "";
  }
  try {
    const errJson = (await res.clone().json()) as { detail?: unknown; code?: unknown };
    const detailCode = extractErrorCode(errJson?.detail);
    if (detailCode) return detailCode.toLowerCase();
    if (typeof errJson?.code === "string" && errJson.code.trim()) {
      return errJson.code.trim().toLowerCase();
    }
  } catch {
    // 忽略异常响应体解析错误
  }
  return "";
}

async function fetchWithAuthRetry(
  url: string,
  initFactory: (authHeaders: Record<string, string>) => RequestInit,
): Promise<Response> {
  const target = classifyRequestTarget(url);
  if (target.kind === "public" || target.kind === "other_internal" || target.kind === "external") {
    return fetch(url, initFactory({}));
  }

  const apiAuthGenBefore = apiAuthRefreshGeneration;
  const initial = await buildAuthHeaders(target);
  const firstInit = initFactory(initial.headers);
  const canReplay = !isNonReplayableBody(firstInit.body);
  const firstRes = await fetch(url, firstInit);

  if (target.kind === "mcp") {
    return firstRes;
  }

  if (firstRes.status === 403) {
    const code = await readAuthErrorCode(firstRes);
    if (code === AUTH_ERROR_CODES.firebaseUserForbidden) {
      apiAuthForbiddenHandler?.(GATEWAY_FORBIDDEN_MESSAGE_ZH);
    }
    return firstRes;
  }

  if (firstRes.status !== 401) {
    return firstRes;
  }

  const authCode = await readAuthErrorCode(firstRes);

  // Google Drive 授权失效：严禁触发 Firebase ID Token 刷新
  if (authCode === AUTH_ERROR_CODES.driveAuthRequired) {
    if (!driveForceRefreshHandler) {
      driveAuthRequiredHandler?.();
      return firstRes;
    }
    const refreshed = await runSingleFlightForceRefresh();
    if (!refreshed) {
      driveAuthRequiredHandler?.();
      return firstRes;
    }
    if (!canReplay) {
      return firstRes;
    }
    const retryDrive = await buildAuthHeaders(target);
    const retryRes = await fetch(url, initFactory(retryDrive.headers));
    if (retryRes.status === 401) {
      const retryCode = await readAuthErrorCode(retryRes);
      if (retryCode === AUTH_ERROR_CODES.driveAuthRequired || !retryCode) {
        driveAuthRequiredHandler?.();
      }
    }
    return retryRes;
  }

  // Firebase ID Token 失效或 firebase_id_token 模式缺失/失效：单飞强制刷新并至多重试 1 次
  const shouldRefreshFirebase =
    Boolean(apiAuthTokenProvider) &&
    (authCode === AUTH_ERROR_CODES.firebaseTokenExpired ||
      (authCode === AUTH_ERROR_CODES.apiAuthRequired &&
        (currentGatewayAuthMode === "firebase_id_token" ||
          initial.bearerSource === "firebase_id_token")));

  if (shouldRefreshFirebase) {
    const refreshedToken = await runSingleFlightApiAuthRefresh(
      apiAuthGenBefore,
      initial.bearerToken,
    );
    if (!refreshedToken) {
      apiAuthFailureHandler?.("refresh_failed");
      return firstRes;
    }
    if (!canReplay) {
      return firstRes;
    }
    const retryAuth = await buildAuthHeaders(target, refreshedToken);
    const retryRes = await fetch(url, initFactory(retryAuth.headers));
    if (retryRes.status === 403) {
      const retryCode = await readAuthErrorCode(retryRes);
      if (retryCode === AUTH_ERROR_CODES.firebaseUserForbidden) {
        apiAuthForbiddenHandler?.(GATEWAY_FORBIDDEN_MESSAGE_ZH);
      }
    } else if (retryRes.status === 401) {
      const retryCode = await readAuthErrorCode(retryRes);
      if (retryCode === AUTH_ERROR_CODES.driveAuthRequired) {
        driveAuthRequiredHandler?.();
      } else {
        lastRefreshedApiToken = null;
        apiAuthFailureHandler?.("reauth_required");
      }
    }
    return retryRes;
  }

  if (
    authCode === AUTH_ERROR_CODES.apiAuthRequired ||
    authCode === AUTH_ERROR_CODES.firebaseTokenExpired
  ) {
    apiAuthFailureHandler?.(
      authCode === AUTH_ERROR_CODES.firebaseTokenExpired
        ? "reauth_required"
        : "api_auth_required",
    );
    return firstRes;
  }

  // 兼容未携带标准 X-DocTor-Auth-Error 与错误码的既有 Drive 401 响应
  if (!driveForceRefreshHandler) {
    return firstRes;
  }
  const refreshed = await runSingleFlightForceRefresh();
  if (!refreshed || !canReplay) {
    return firstRes;
  }
  const retryHeaders = await buildAuthHeaders(target);
  return fetch(url, initFactory(retryHeaders.headers));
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

function mapGatewayAuthErrorMessage(
  status: number,
  code: string | undefined,
): string | null {
  const normalized = code?.trim().toLowerCase() ?? "";
  if (status === 403 && normalized === AUTH_ERROR_CODES.firebaseUserForbidden) {
    return GATEWAY_FORBIDDEN_MESSAGE_ZH;
  }
  if (status === 401 && normalized === AUTH_ERROR_CODES.firebaseTokenExpired) {
    return GATEWAY_REAUTH_MESSAGE_ZH;
  }
  if (status === 401 && normalized === AUTH_ERROR_CODES.apiAuthRequired) {
    if (currentGatewayAuthMode === "api_token") {
      return GATEWAY_TOKEN_INVALID_MESSAGE_ZH;
    }
    if (currentGatewayAuthMode === "firebase_id_token") {
      return GATEWAY_REAUTH_MESSAGE_ZH;
    }
    return GATEWAY_API_AUTH_REQUIRED_MESSAGE_ZH;
  }
  if (status === 401 && normalized === AUTH_ERROR_CODES.driveAuthRequired) {
    return GATEWAY_DRIVE_AUTH_REQUIRED_MESSAGE_ZH;
  }
  return null;
}

async function extractErrorInfo(
  res: Response,
): Promise<{ message: string; code?: string; detail?: unknown }> {
  const fallback = `HTTP ${res.status}`;
  const headerCode = res.headers.get(AUTH_ERROR_HEADER)?.trim() || undefined;
  const contentType = res.headers.get("content-type") ?? "";
  if (isJsonContentType(contentType)) {
    try {
      const errJson = (await res.json()) as { detail?: unknown; message?: unknown; code?: unknown };
      const detail = errJson?.detail;
      const formatted = formatErrorDetail(detail) ?? formatErrorDetail(errJson?.message);
      const code =
        extractErrorCode(detail) ??
        (typeof errJson?.code === "string" && errJson.code.trim() ? errJson.code.trim() : undefined) ??
        headerCode;
      const mapped = mapGatewayAuthErrorMessage(res.status, code);
      if (mapped) return { message: mapped, code, detail };
      if (formatted) return { message: formatted, code, detail };
      return { message: fallback, code, detail };
    } catch {
      const mapped = mapGatewayAuthErrorMessage(res.status, headerCode);
      return { message: mapped ?? fallback, code: headerCode };
    }
  }

  try {
    const text = (await res.text()).trim();
    if (!text) {
      const mapped = mapGatewayAuthErrorMessage(res.status, headerCode);
      return { message: mapped ?? fallback, code: headerCode };
    }
    try {
      const errJson = JSON.parse(text) as { detail?: unknown; message?: unknown; code?: unknown };
      const detail = errJson?.detail;
      const formatted = formatErrorDetail(detail) ?? formatErrorDetail(errJson?.message);
      const code =
        extractErrorCode(detail) ??
        (typeof errJson?.code === "string" && errJson.code.trim() ? errJson.code.trim() : undefined) ??
        headerCode;
      const mapped = mapGatewayAuthErrorMessage(res.status, code);
      if (mapped) return { message: mapped, code, detail };
      if (formatted) return { message: formatted, code, detail };
      return { message: fallback, code, detail };
    } catch {
      const mapped = mapGatewayAuthErrorMessage(res.status, headerCode);
      if (mapped) return { message: mapped, code: headerCode };
      if (!text.startsWith("<")) return { message: text.slice(0, 300), code: headerCode };
    }
  } catch {
    // Fallback to status string
  }
  const mapped = mapGatewayAuthErrorMessage(res.status, headerCode);
  return { message: mapped ?? fallback, code: headerCode };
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
  if (isPassThroughBody(options.body)) {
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
  if (isJsonContentType(contentType)) {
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
