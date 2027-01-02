import { getCurrentInstance, onBeforeUnmount, reactive, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { documentsApi } from "@/api/modules/documents";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDocumentsStore } from "@/stores/documents";
import { useDriveStore } from "@/stores/drive";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import {
  type CaptureAndSyncSharedContentResponse,
  type CaptureWebviewReason,
  isTauriBridgeError,
  isTauriRuntime,
  tauriBridge,
} from "@/tauri/bridge";
import { hasConfiguredCloudApiBaseUrl } from "@/tauri/config";
import {
  formatImageSyncProgress,
  getArticleDeletedMessage,
  getAuthExpiredMessage,
  getCaptureCanceledMessage,
  getCaptureProgressMessage,
  getCaptureSuccessMessage,
  getDriveFolderUnboundMessage,
  getWebviewPromptMessage,
  mapCaptureErrorToUserMessage,
  type PickFn,
  type ShareActionHint,
} from "@/tauri/messages";
import type { CapturedIngestRequest, IngestDocumentResult } from "@/types/api";
import {
  cleanSharedUrl,
  extractCleanUrl,
  isGenericShareTitle,
  isWeChatUrl,
  isXUrl,
} from "@/utils/shareUrl";

const PENDING_SHARE_STORAGE_KEY = "doc-tor-pending-share";
const PENDING_SHARE_TTL_MS = 10 * 60 * 1000;
const AUTH_READY_TIMEOUT_MS = 4000;
const RECENT_FINISH_WINDOW_MS = 120_000;

export type ShareCaptureStatus = "idle" | "capturing" | "success" | "error";
export type ShareDriveReason = "unconfigured" | "token_expired" | "unauthenticated" | null;

export interface ShareCaptureState {
  status: ShareCaptureStatus;
  url: string;
  text: string;
  title: string;
  docId: string;
  stage: string;
  error: string | null;
  driveUploaded: boolean;
  driveFolderName: string;
  driveReason: ShareDriveReason;
  webviewReason: CaptureWebviewReason | null;
  actionHint: ShareActionHint;
}

export interface ShareIngestedEvent {
  id?: string;
  title?: string;
  autoOpen?: boolean;
}

export interface ShareCaptureAdapterInput {
  url: string;
  text: string;
  title: string;
  saveToDrive: boolean;
  onStage: (message: string) => void;
}

export type ShareCaptureAdapterOutcome =
  | {
      status: "handled";
      result: IngestDocumentResult & { images_saved?: number; images_failed?: number };
      imagesSaved?: number;
      imagesFailed?: number;
    }
  | { status: "deleted"; message?: string }
  | { status: "webview_required"; reason: CaptureWebviewReason; message?: string }
  | { status: "canceled"; message?: string }
  | { status: "folder_unbound"; message?: string }
  | { status: "auth_expired"; message?: string }
  | { status: "error"; message: string; actionHint?: ShareActionHint }
  | { status: "fallback" };

export type ShareCaptureAdapter = (
  input: ShareCaptureAdapterInput,
) => Promise<ShareCaptureAdapterOutcome>;

export interface ExternalSharePayload {
  url?: string;
  text?: string;
  title?: string;
}

interface PendingSharePayload {
  shareUrl: string;
  shareText: string;
  shareTitle: string;
  savedAt: number;
}

interface QueuedExternalShare {
  key: string;
  payload: PendingSharePayload;
  resolvers: Array<(ok: boolean) => void>;
}

type IngestedCallback = (event?: ShareIngestedEvent) => Promise<void> | void;

interface RefreshStoresDeps {
  docsStore: ReturnType<typeof useDocumentsStore>;
  driveStore: ReturnType<typeof useDriveStore>;
  ontologyStore: ReturnType<typeof useOntologyStore>;
  wikiStore: ReturnType<typeof useWikiStore>;
}

interface TauriAdapterDeps {
  authStore: ReturnType<typeof useAuthStore>;
  pick: PickFn;
  onWebviewReason: (reason: CaptureWebviewReason | null) => void;
}

let registeredCaptureAdapter: ShareCaptureAdapter | null = null;
let autoInstalledTauriAdapter = false;

const shareState = reactive<ShareCaptureState>({
  status: "idle",
  url: "",
  text: "",
  title: "",
  docId: "",
  stage: "",
  error: null,
  driveUploaded: false,
  driveFolderName: "",
  driveReason: null,
  webviewReason: null,
  actionHint: "none",
});

let inFlightKey: string | null = null;
const pendingShareQueue: QueuedExternalShare[] = [];
let lastPayload: PendingSharePayload | null = null;
let lastFinishedAt = 0;
let wasCapturingWhileHidden = false;
let captureSeq = 0;
let nativeConsumeInFlight = false;
let recheckNativeShareAfterCapture = false;
let visibilityListenerRefCount = 0;
let activeVisibilityHandler: (() => void) | null = null;

const ingestedListeners = new Set<IngestedCallback>();

/**
 * 预留端侧原生采集打包适配器注册入口（供阶段 2 Tauri 原生容器无缝挂载）。
 */
export function registerShareCaptureAdapter(adapter: ShareCaptureAdapter | null): void {
  registeredCaptureAdapter = adapter;
  autoInstalledTauriAdapter = false;
}

export function getShareCaptureAdapter(): ShareCaptureAdapter | null {
  return registeredCaptureAdapter;
}

export function submitCapturedBundle(
  bundle: CapturedIngestRequest,
): Promise<
  IngestDocumentResult & { images_saved: number; images_failed: number; canonical_url: string }
> {
  return documentsApi.ingestCaptured(bundle);
}

function resetShareStateFields(): void {
  shareState.status = "idle";
  shareState.url = "";
  shareState.text = "";
  shareState.title = "";
  shareState.docId = "";
  shareState.stage = "";
  shareState.error = null;
  shareState.driveUploaded = false;
  shareState.driveFolderName = "";
  shareState.driveReason = null;
  shareState.webviewReason = null;
  shareState.actionHint = "none";
}

export function resetShareIngestForTests(): void {
  registeredCaptureAdapter = null;
  autoInstalledTauriAdapter = false;
  inFlightKey = null;
  while (pendingShareQueue.length > 0) {
    const item = pendingShareQueue.shift();
    if (item) {
      for (const resolve of item.resolvers) {
        resolve(false);
      }
    }
  }
  lastPayload = null;
  lastFinishedAt = 0;
  wasCapturingWhileHidden = false;
  captureSeq += 1;
  nativeConsumeInFlight = false;
  recheckNativeShareAfterCapture = false;
  ingestedListeners.clear();
  if (typeof document !== "undefined" && activeVisibilityHandler) {
    document.removeEventListener("visibilitychange", activeVisibilityHandler);
  }
  activeVisibilityHandler = null;
  visibilityListenerRefCount = 0;
  resetShareStateFields();
  writePendingShare(null);
}

function buildShareKey(shareUrl: string, shareText: string, shareTitle: string): string {
  return `${shareUrl}\n${shareText}\n${shareTitle}`;
}

function readPendingShare(): PendingSharePayload | null {
  try {
    const raw = sessionStorage.getItem(PENDING_SHARE_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PendingSharePayload>;
    const savedAt = typeof parsed.savedAt === "number" ? parsed.savedAt : 0;
    const shareUrl = typeof parsed.shareUrl === "string" ? parsed.shareUrl.trim() : "";
    const shareText = typeof parsed.shareText === "string" ? parsed.shareText.trim() : "";
    const shareTitle = typeof parsed.shareTitle === "string" ? parsed.shareTitle.trim() : "";
    if ((!shareUrl && !shareText) || Date.now() - savedAt > PENDING_SHARE_TTL_MS) {
      sessionStorage.removeItem(PENDING_SHARE_STORAGE_KEY);
      return null;
    }
    return { shareUrl, shareText, shareTitle, savedAt };
  } catch {
    try {
      sessionStorage.removeItem(PENDING_SHARE_STORAGE_KEY);
    } catch {
      // 忽略受限存储环境异常
    }
    return null;
  }
}

function writePendingShare(payload: PendingSharePayload | null): void {
  try {
    if (!payload) {
      sessionStorage.removeItem(PENDING_SHARE_STORAGE_KEY);
    } else {
      sessionStorage.setItem(PENDING_SHARE_STORAGE_KEY, JSON.stringify(payload));
    }
  } catch {
    // 忽略受限存储环境异常
  }
}

async function waitForAuthReady(
  authStore: ReturnType<typeof useAuthStore>,
  timeoutMs = AUTH_READY_TIMEOUT_MS,
): Promise<void> {
  if (authStore.isDriveStorageReady || authStore.authReady) return;
  await new Promise<void>((resolve) => {
    const timer = setTimeout(() => {
      stop();
      resolve();
    }, timeoutMs);
    const stop = watch(
      () => authStore.isDriveStorageReady || authStore.authReady,
      (ready) => {
        if (ready) {
          clearTimeout(timer);
          stop();
          resolve();
        }
      },
      { immediate: true },
    );
  });
}

const WECHAT_VERIFY_URL_MARKERS = [
  "wappoc_appmsgcaptcha",
  "secitptpage",
  "appmsgcaptcha",
] as const;
const WECHAT_AUX_VERIFY_HOSTS = new Set([
  "weixin110.qq.com",
  "open.weixin.qq.com",
  "support.weixin.qq.com",
  "t.captcha.qq.com",
  "ssl.captcha.qq.com",
]);
const X_LOGIN_AUX_HOSTS = new Set(["accounts.google.com", "appleid.apple.com"]);
const WECHAT_ARTICLE_PATH_RE = /^\/s\/[A-Za-z0-9_-]+(?:\/|$)/;
const X_STATUS_PATH_RE = /^\/(?:i\/web|[A-Za-z0-9_]{1,32})\/status(?:es)?\/\d+(?:\/|$)/i;
const X_ARTICLE_PATH_RE = /^\/(?:i|[A-Za-z0-9_]{1,32})\/articles?\/\d+(?:\/|$)/i;

function resolveWebviewRetryUrl(
  targetUrl: string,
  finalUrl: string | undefined,
  reason: CaptureWebviewReason,
): string {
  const candidate = cleanSharedUrl(finalUrl ?? "");
  if (!candidate) return targetUrl;
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return targetUrl;
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return targetUrl;
  }

  const loweredFull = candidate.toLowerCase();
  if (WECHAT_VERIFY_URL_MARKERS.some((marker) => loweredFull.includes(marker))) {
    return targetUrl;
  }

  const host = parsed.hostname.toLowerCase().replace(/\.+$/, "");
  const path = parsed.pathname.toLowerCase();
  if (WECHAT_AUX_VERIFY_HOSTS.has(host) || X_LOGIN_AUX_HOSTS.has(host)) {
    return targetUrl;
  }
  if (
    path.includes("/i/flow/login") ||
    path === "/login" ||
    path.startsWith("/login/") ||
    path.startsWith("/account/access")
  ) {
    return targetUrl;
  }

  if (reason === "wechat_captcha") {
    const isWechatArticlePath =
      WECHAT_ARTICLE_PATH_RE.test(parsed.pathname) ||
      parsed.pathname === "/s" ||
      parsed.pathname === "/s/" ||
      parsed.pathname.startsWith("/mp/appmsg/show");
    return host === "mp.weixin.qq.com" && isWechatArticlePath ? candidate : targetUrl;
  }

  if (host === "t.co" || host === "www.t.co" || !isXUrl(candidate)) {
    return targetUrl;
  }
  if (X_STATUS_PATH_RE.test(parsed.pathname) || X_ARTICLE_PATH_RE.test(parsed.pathname)) {
    return candidate;
  }
  return targetUrl;
}

function inferWebviewReason(url: string, raw?: CaptureWebviewReason): CaptureWebviewReason {
  if (raw === "wechat_captcha" || raw === "x_login_or_article") {
    return raw;
  }
  return isWeChatUrl(url) ? "wechat_captcha" : "x_login_or_article";
}

function inferCaptureKind(url: string): "wechat" | "x" | "url" | "text" {
  if (!url) return "text";
  if (isXUrl(url)) return "x";
  if (isWeChatUrl(url)) return "wechat";
  return "url";
}

function prepareBundleForSubmit(
  bundle: CapturedIngestRequest,
  folderId: string,
  folderName: string,
): CapturedIngestRequest {
  return {
    ...bundle,
    save_to_drive: bundle.save_to_drive ?? true,
    drive_folder_id: bundle.drive_folder_id ?? folderId,
    ...(bundle.drive_folder_name || folderName
      ? { drive_folder_name: bundle.drive_folder_name ?? folderName }
      : {}),
    defer_ontology: bundle.defer_ontology ?? true,
  };
}

/**
 * 构建 Tauri 原生双源统一采集适配器（含单次 401 续期与最多 1 轮 WebView 兜底闭环）。
 */
export function createTauriShareCaptureAdapter(deps: TauriAdapterDeps): ShareCaptureAdapter {
  const { authStore, pick, onWebviewReason } = deps;

  async function invokeCaptureOnce(params: {
    url: string;
    text: string;
    title: string;
    folderId: string;
    accessToken: string;
    webviewHtmlOverride?: string;
  }): Promise<{
    res: CaptureAndSyncSharedContentResponse | null;
    accessToken: string;
    authExpired: boolean;
  }> {
    let activeToken = params.accessToken;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        const res = await tauriBridge.captureAndSyncSharedContent({
          ...(params.url ? { url: params.url } : {}),
          ...(params.text ? { text: params.text } : {}),
          ...(params.title ? { title: params.title } : {}),
          accessToken: activeToken,
          folderId: params.folderId,
          ...(params.webviewHtmlOverride !== undefined
            ? { webviewHtmlOverride: params.webviewHtmlOverride }
            : {}),
        });
        return { res, accessToken: activeToken, authExpired: false };
      } catch (err) {
        if (isTauriBridgeError(err) && err.code === "unauthorized" && attempt === 0) {
          const refreshed = await authStore.getNativeDriveAccessToken(true);
          if (!refreshed) {
            return { res: null, accessToken: activeToken, authExpired: true };
          }
          activeToken = refreshed;
          continue;
        }
        throw err;
      }
    }
    return { res: null, accessToken: activeToken, authExpired: true };
  }

  return async (input: ShareCaptureAdapterInput): Promise<ShareCaptureAdapterOutcome> => {
    const folderId = authStore.storageProfile?.driveFolderId?.trim() ?? "";
    const folderName = authStore.storageProfile?.driveFolderName?.trim() ?? "";
    const folderReady = Boolean(
      authStore.isDriveStorageBound &&
        folderId &&
        authStore.storageProfile?.driveStorageEnabled !== false,
    );

    if (!folderReady) {
      onWebviewReason(null);
      return {
        status: "folder_unbound",
        message: getDriveFolderUnboundMessage(pick),
      };
    }

    const initialToken = await authStore.getNativeDriveAccessToken(false);
    if (!initialToken) {
      onWebviewReason(null);
      return {
        status: "auth_expired",
        message: getAuthExpiredMessage(pick),
      };
    }

    try {
      const firstCall = await invokeCaptureOnce({
        url: input.url,
        text: input.text,
        title: input.title,
        folderId,
        accessToken: initialToken,
      });

      if (firstCall.authExpired || !firstCall.res) {
        onWebviewReason(null);
        return {
          status: "auth_expired",
          message: getAuthExpiredMessage(pick),
        };
      }

      let captureRes = firstCall.res;
      const activeToken = firstCall.accessToken;

      if (captureRes.status === "webview_required") {
        const targetUrl = captureRes.resolvedUrl || input.url;
        const reason = inferWebviewReason(targetUrl, captureRes.webviewReason);
        const promptMessage = getWebviewPromptMessage(reason, pick);
        onWebviewReason(reason);
        input.onStage(promptMessage);

        const webviewRes = await tauriBridge.openCaptureWebview({
          url: targetUrl,
          reason,
        });

        onWebviewReason(null);

        if (webviewRes.status === "canceled") {
          return {
            status: "canceled",
            message: getCaptureCanceledMessage(pick),
          };
        }

        const capturedHtml = webviewRes.html?.trim() ?? "";
        if (!capturedHtml) {
          return {
            status: "webview_required",
            reason,
            message: promptMessage,
          };
        }

        const retryUrl = resolveWebviewRetryUrl(targetUrl, webviewRes.finalUrl, reason);
        input.onStage(getCaptureProgressMessage(inferCaptureKind(retryUrl), pick));

        // 兜底重试严格限定为 1 轮，严禁再次唤起内置网页视图形成死循环。
        const secondCall = await invokeCaptureOnce({
          url: retryUrl,
          text: input.text,
          title: input.title,
          folderId,
          accessToken: activeToken,
          webviewHtmlOverride: webviewRes.html,
        });

        if (secondCall.authExpired || !secondCall.res) {
          return {
            status: "auth_expired",
            message: getAuthExpiredMessage(pick),
          };
        }

        captureRes = secondCall.res;
        if (captureRes.status === "webview_required") {
          const finalReason = inferWebviewReason(
            captureRes.resolvedUrl || retryUrl,
            captureRes.webviewReason ?? reason,
          );
          return {
            status: "webview_required",
            reason: finalReason,
            message: getWebviewPromptMessage(finalReason, pick),
          };
        }
      } else {
        onWebviewReason(null);
      }

      if (captureRes.status === "deleted") {
        return {
          status: "deleted",
          message: getArticleDeletedMessage(pick),
        };
      }

      if (!captureRes.bundle) {
        return {
          status: "error",
          ...mapCaptureErrorToUserMessage(new Error("Missing bundle payload"), pick),
        };
      }

      const preparedBundle = prepareBundleForSubmit(captureRes.bundle, folderId, folderName);
      const savedAssetCount = preparedBundle.image_assets?.length ?? 0;
      const failedAssetCount = preparedBundle.failed_image_urls?.length ?? 0;
      const totalAssets = savedAssetCount + failedAssetCount;
      if (totalAssets > 0) {
        input.onStage(formatImageSyncProgress(savedAssetCount, totalAssets, pick));
      }

      const result = await submitCapturedBundle(preparedBundle);
      const imagesSaved =
        typeof result.images_saved === "number" ? result.images_saved : savedAssetCount;
      const imagesFailed =
        typeof result.images_failed === "number" ? result.images_failed : failedAssetCount;

      return {
        status: "handled",
        result,
        imagesSaved,
        imagesFailed,
      };
    } catch (err) {
      onWebviewReason(null);
      const presentation = mapCaptureErrorToUserMessage(err, pick);
      return {
        status: "error",
        message: presentation.message,
        actionHint: presentation.actionHint,
      };
    }
  };
}

export function installTauriShareCaptureAdapter(deps: TauriAdapterDeps): ShareCaptureAdapter {
  const adapter = createTauriShareCaptureAdapter(deps);
  registeredCaptureAdapter = adapter;
  autoInstalledTauriAdapter = true;
  return adapter;
}

async function refreshStoresAfterIngest(deps: RefreshStoresDeps): Promise<void> {
  // 严格按规格书第 2.4 节顺序：先串行刷新文档列表，再并行刷新其余 5 项 Store。
  try {
    await deps.docsStore.fetchAll();
  } catch {
    // 次要刷新失败不覆盖已成功的入库提示
  }
  await Promise.allSettled([
    deps.driveStore.fetchStatus(),
    deps.driveStore.fetchWatches(),
    deps.driveStore.fetchItems(),
    deps.ontologyStore.fetchAll(),
    deps.wikiStore.fetchAll(),
  ]);
}

async function notifyIngestedListeners(event?: ShareIngestedEvent): Promise<void> {
  for (const listener of Array.from(ingestedListeners)) {
    try {
      await listener(event);
    } catch {
      // 忽略单个视图回调异常，保障其他监听与后续 Store 刷新照常完成
    }
  }
}

export function useShareIngest(onIngested?: IngestedCallback) {
  const route = useRoute();
  const router = useRouter();
  const toast = useToast();
  const { pick } = useI18n();
  const authStore = useAuthStore();
  const docsStore = useDocumentsStore();
  const driveStore = useDriveStore();
  const ontologyStore = useOntologyStore();
  const wikiStore = useWikiStore();

  const storeDeps: RefreshStoresDeps = {
    docsStore,
    driveStore,
    ontologyStore,
    wikiStore,
  };

  if (onIngested) {
    ingestedListeners.add(onIngested);
  }

  function ensureTauriAdapterInstalled(): void {
    if (isTauriRuntime() && !registeredCaptureAdapter) {
      installTauriShareCaptureAdapter({
        authStore,
        pick,
        onWebviewReason: (reason) => {
          shareState.webviewReason = reason;
        },
      });
    }
  }

  ensureTauriAdapterInstalled();

  function isBlockedByGateway(): boolean {
    if (isTauriRuntime() && !hasConfiguredCloudApiBaseUrl()) {
      return true;
    }
    if (
      authStore.authStatusFailed ||
      authStore.isGatewayForbidden ||
      authStore.gatewayReauthRequired
    ) {
      return true;
    }
    if (!authStore.authGateEnforced) {
      return false;
    }
    if (authStore.authStatusLoading || !authStore.authStatusLoaded) {
      return true;
    }
    return !authStore.canAccessWorkspace;
  }

  function refreshAllStores(): Promise<void> {
    if (isBlockedByGateway()) {
      return Promise.resolve();
    }
    return refreshStoresAfterIngest(storeDeps);
  }

  async function executeCapture(payload: PendingSharePayload, key: string): Promise<boolean> {
    const seq = ++captureSeq;
    const matchedUrl = cleanSharedUrl(payload.shareUrl) || extractCleanUrl(payload.shareText);
    const fromX = matchedUrl ? isXUrl(matchedUrl) : false;
    const fromWeChat = matchedUrl ? isWeChatUrl(matchedUrl) : false;
    const effectiveTitle = isGenericShareTitle(payload.shareTitle)
      ? ""
      : payload.shareTitle.trim();

    ensureTauriAdapterInstalled();

    lastPayload = payload;
    shareState.status = "capturing";
    shareState.url = matchedUrl;
    shareState.text = payload.shareText;
    shareState.title = effectiveTitle;
    shareState.docId = "";
    shareState.error = null;
    shareState.driveUploaded = false;
    shareState.driveFolderName = "";
    shareState.driveReason = null;
    shareState.webviewReason = null;
    shareState.actionHint = "none";
    shareState.stage = getCaptureProgressMessage(inferCaptureKind(matchedUrl), pick);

    try {
      await waitForAuthReady(authStore, AUTH_READY_TIMEOUT_MS);
      if (seq !== captureSeq) return false;

      const saveToDrive = authStore.isDriveStorageReady;
      let res: IngestDocumentResult | null = null;
      let imagesSaved = 0;
      let imagesFailed = 0;

      if (registeredCaptureAdapter) {
        const outcome = await registeredCaptureAdapter({
          url: matchedUrl,
          text: payload.shareText,
          title: effectiveTitle,
          saveToDrive,
          onStage: (message) => {
            if (seq === captureSeq) {
              shareState.stage = message;
            }
          },
        });
        if (seq !== captureSeq) return false;

        if (outcome.status === "canceled") {
          const canceledMsg = outcome.message || getCaptureCanceledMessage(pick);
          writePendingShare(null);
          lastPayload = null;
          resetShareStateFields();
          toast.info(canceledMsg);
          return true;
        }
        if (outcome.status === "deleted") {
          const deletedMsg = outcome.message || getArticleDeletedMessage(pick);
          writePendingShare(null);
          shareState.status = "error";
          shareState.error = deletedMsg;
          shareState.stage = pick("抓取失败", "Capture failed");
          shareState.webviewReason = null;
          shareState.actionHint = "acknowledge";
          toast.warning(deletedMsg);
          return true;
        }
        if (outcome.status === "folder_unbound") {
          const unboundMsg = outcome.message || getDriveFolderUnboundMessage(pick);
          shareState.status = "error";
          shareState.error = unboundMsg;
          shareState.stage = unboundMsg;
          shareState.driveReason = "unconfigured";
          shareState.webviewReason = null;
          shareState.actionHint = "bind_folder";
          toast.warning(unboundMsg);
          return true;
        }
        if (outcome.status === "auth_expired") {
          const expiredMsg = outcome.message || getAuthExpiredMessage(pick);
          shareState.status = "error";
          shareState.error = expiredMsg;
          shareState.stage = expiredMsg;
          shareState.driveReason = "token_expired";
          shareState.webviewReason = null;
          shareState.actionHint = "relogin";
          toast.warning(expiredMsg);
          return true;
        }
        if (outcome.status === "webview_required") {
          const verifyMsg = outcome.message || getWebviewPromptMessage(outcome.reason, pick);
          shareState.status = "error";
          shareState.error = verifyMsg;
          shareState.stage = verifyMsg;
          shareState.webviewReason = outcome.reason;
          shareState.actionHint = "retry";
          toast.warning(verifyMsg);
          return true;
        }
        if (outcome.status === "error") {
          shareState.status = "error";
          shareState.error = outcome.message;
          shareState.stage = pick("抓取失败", "Capture failed");
          shareState.webviewReason = null;
          shareState.actionHint = outcome.actionHint ?? "retry";
          toast.warning(outcome.message);
          return true;
        }
        if (outcome.status === "handled") {
          res = outcome.result;
          imagesSaved =
            outcome.imagesSaved ??
            (typeof outcome.result.images_saved === "number" ? outcome.result.images_saved : 0);
          imagesFailed =
            outcome.imagesFailed ??
            (typeof outcome.result.images_failed === "number" ? outcome.result.images_failed : 0);
        }
      }

      if (!res) {
        res = matchedUrl
          ? await documentsApi.ingestUrl({
              url: matchedUrl,
              title: effectiveTitle || undefined,
              tags: fromX
                ? ["x-post", "shared"]
                : fromWeChat
                  ? ["wechat-article", "shared"]
                  : ["shared"],
              saveToDrive,
              deferOntology: true,
            })
          : await documentsApi.ingestText({
              title:
                effectiveTitle ||
                payload.shareText.split(/\r?\n/)[0]?.slice(0, 48).trim() ||
                "Shared Note",
              content: payload.shareText,
              tags: ["shared"],
              saveToDrive,
              deferOntology: true,
            });
        if (seq !== captureSeq) return false;
      }

      const uploadedToDrive = Boolean(
        res.drive_sync?.uploaded || res.drive_sync?.reused || res.drive_file,
      );
      const rawDriveFolder =
        res.drive_sync?.folder_name ||
        (typeof res.drive_file?.folder_name === "string" ? res.drive_file.folder_name : "") ||
        authStore.storageProfile?.driveFolderName ||
        authStore.storageProfile?.driveFolderId ||
        "";
      const resolvedFolder = rawDriveFolder.trim();

      let driveReason: ShareDriveReason = null;
      if (!uploadedToDrive) {
        if (!authStore.isSignedIn) {
          driveReason = "unauthenticated";
        } else if (
          !authStore.isDriveStorageBound ||
          authStore.storageProfile?.driveStorageEnabled === false
        ) {
          driveReason = "unconfigured";
        } else if (!authStore.hasValidDriveToken) {
          driveReason = "token_expired";
        } else if (
          res.drive_sync?.reason === "unconfigured" ||
          res.drive_sync?.reason === "token_expired" ||
          res.drive_sync?.reason === "unauthenticated"
        ) {
          driveReason = res.drive_sync.reason;
        } else {
          driveReason = "unconfigured";
        }
      }

      const docTitle = res.title || payload.shareTitle || matchedUrl;
      const noticeMessage = getCaptureSuccessMessage(
        {
          title: docTitle,
          folderName: resolvedFolder,
          uploadedToDrive,
          deduplicated: Boolean(res.deduplicated),
          imagesSaved,
          imagesFailed,
        },
        pick,
      );

      shareState.title = docTitle;
      shareState.docId = res.document_id;
      shareState.error = null;
      shareState.status = "success";
      shareState.driveUploaded = uploadedToDrive;
      shareState.driveFolderName = uploadedToDrive ? resolvedFolder : "";
      shareState.driveReason = driveReason;
      shareState.webviewReason = null;
      shareState.actionHint = "none";
      shareState.stage = noticeMessage;

      toast.success(noticeMessage);

      writePendingShare(null);
      lastFinishedAt = Date.now();
      await notifyIngestedListeners({ id: res.document_id, title: res.title, autoOpen: true });
      await refreshAllStores();
      return true;
    } catch (err) {
      if (seq !== captureSeq) return false;
      const presentation = isTauriRuntime()
        ? mapCaptureErrorToUserMessage(err, pick)
        : {
            message:
              err instanceof Error
                ? err.message
                : pick("抓取失败，请稍后重试", "Capture failed. Please try again."),
            actionHint: "retry" as ShareActionHint,
          };
      shareState.status = "error";
      shareState.error = presentation.message;
      shareState.stage = pick("抓取失败", "Capture failed");
      shareState.webviewReason = null;
      shareState.actionHint = presentation.actionHint;
      toast.warning(presentation.message);
      return true;
    } finally {
      if (inFlightKey === key) {
        inFlightKey = null;
      }
      if (inFlightKey === null && pendingShareQueue.length > 0) {
        const next = pendingShareQueue.shift();
        if (next) {
          inFlightKey = next.key;
          writePendingShare(next.payload);
          void executeCapture(next.payload, next.key).then((ok) => {
            for (const resolve of next.resolvers) {
              resolve(ok);
            }
          });
        }
      } else if (inFlightKey === null && recheckNativeShareAfterCapture && isTauriRuntime()) {
        recheckNativeShareAfterCapture = false;
        void consumeNativePendingShare();
      }
    }
  }

  async function submitExternalShare(input: ExternalSharePayload): Promise<boolean> {
    const shareUrl = (input.url ?? "").trim();
    const shareText = (input.text ?? "").trim();
    const shareTitle = (input.title ?? "").trim();
    if (!shareUrl && !shareText) return false;
    const key = buildShareKey(shareUrl, shareText, shareTitle);
    if (inFlightKey === key) return true;
    const payload: PendingSharePayload = {
      shareUrl,
      shareText,
      shareTitle,
      savedAt: Date.now(),
    };
    if (inFlightKey !== null) {
      const existing = pendingShareQueue.find((item) => item.key === key);
      if (existing) {
        return new Promise<boolean>((resolve) => {
          existing.resolvers.push(resolve);
        });
      }
      return new Promise<boolean>((resolve) => {
        pendingShareQueue.push({ key, payload, resolvers: [resolve] });
      });
    }
    inFlightKey = key;
    writePendingShare(payload);
    return executeCapture(payload, key);
  }

  async function consumeNativePendingShare(): Promise<boolean> {
    if (!isTauriRuntime() || isBlockedByGateway()) return false;
    if (nativeConsumeInFlight) {
      recheckNativeShareAfterCapture = true;
      return false;
    }
    if (inFlightKey !== null) {
      recheckNativeShareAfterCapture = true;
      return false;
    }

    nativeConsumeInFlight = true;
    let capturePromise: Promise<boolean> | null = null;
    try {
      const pending = await tauriBridge.consumePendingShare();
      if (!pending) return false;
      const shareUrl = (pending.url ?? "").trim();
      const shareText = (pending.text ?? "").trim();
      const shareTitle = (pending.title ?? "").trim();
      if (!shareUrl && !shareText) return false;

      if (route.path !== "/documents") {
        try {
          await router.push({ name: "documents" });
        } catch {
          // 忽略重复导航异常，继续完成采集
        }
      }
      // 保持 nativeConsumeInFlight 直到已同步调用 submitExternalShare 完成占位或 FIFO 入队。
      capturePromise = submitExternalShare({
        url: shareUrl,
        text: shareText,
        title: shareTitle,
      });
    } catch {
      return false;
    } finally {
      nativeConsumeInFlight = false;
    }
    if (capturePromise) {
      return capturePromise;
    }
    return false;
  }

  async function consumeShareQuery(): Promise<boolean> {
    const shareUrl = typeof route.query.share_url === "string" ? route.query.share_url.trim() : "";
    const shareText =
      typeof route.query.share_text === "string" ? route.query.share_text.trim() : "";
    const shareTitle =
      typeof route.query.share_title === "string" ? route.query.share_title.trim() : "";

    if (shareUrl || shareText) {
      const key = buildShareKey(shareUrl, shareText, shareTitle);
      if (inFlightKey === key) return true;

      inFlightKey = key;
      const payload: PendingSharePayload = {
        shareUrl,
        shareText,
        shareTitle,
        savedAt: Date.now(),
      };
      // 在清理 URL 查询参数前先持久化，防止重载或 WebAPK 重启丢失分享载荷
      writePendingShare(payload);

      const matchedUrl = cleanSharedUrl(shareUrl) || extractCleanUrl(shareText);
      const effectiveTitle = isGenericShareTitle(shareTitle) ? "" : shareTitle;
      shareState.status = "capturing";
      shareState.url = matchedUrl;
      shareState.text = shareText;
      shareState.title = effectiveTitle;
      shareState.docId = "";
      shareState.error = null;
      shareState.driveUploaded = false;
      shareState.driveFolderName = "";
      shareState.driveReason = null;
      shareState.webviewReason = null;
      shareState.actionHint = "none";
      shareState.stage = getCaptureProgressMessage(inferCaptureKind(matchedUrl), pick);

      const nextQuery = { ...route.query };
      delete nextQuery.share_url;
      delete nextQuery.share_text;
      delete nextQuery.share_title;
      try {
        await router.replace({ query: nextQuery });
      } catch {
        // 忽略重复导航异常
      }
      return executeCapture(payload, key);
    }

    // 恢复页面重载前未完成的暂存分享
    if (inFlightKey === null && shareState.status === "idle") {
      const persisted = readPendingShare();
      if (persisted) {
        const key = buildShareKey(persisted.shareUrl, persisted.shareText, persisted.shareTitle);
        inFlightKey = key;
        return executeCapture(persisted, key);
      }
    }

    if (isTauriRuntime()) {
      return consumeNativePendingShare();
    }
    return false;
  }

  async function retryShare(): Promise<boolean> {
    const fallbackPayload: PendingSharePayload | null =
      shareState.url || shareState.text
        ? {
            shareUrl: shareState.url,
            shareText: shareState.text,
            shareTitle: shareState.title,
            savedAt: Date.now(),
          }
        : null;
    const payload = lastPayload ?? readPendingShare() ?? fallbackPayload;
    if (!payload) return false;

    const refreshed: PendingSharePayload = { ...payload, savedAt: Date.now() };
    const key = buildShareKey(refreshed.shareUrl, refreshed.shareText, refreshed.shareTitle);
    if (inFlightKey === key) return true;

    inFlightKey = key;
    writePendingShare(refreshed);
    return executeCapture(refreshed, key);
  }

  function cancelShare(): void {
    captureSeq += 1;
    inFlightKey = null;
    while (pendingShareQueue.length > 0) {
      const item = pendingShareQueue.shift();
      if (item) {
        for (const resolve of item.resolvers) {
          resolve(false);
        }
      }
    }
    recheckNativeShareAfterCapture = false;
    writePendingShare(null);
    lastPayload = null;
    resetShareStateFields();
    toast.info(getCaptureCanceledMessage(pick));
  }

  function dismissShare(): void {
    writePendingShare(null);
    lastPayload = null;
    resetShareStateFields();
  }

  function handleVisibilityChange(): void {
    if (typeof document === "undefined") return;
    if (document.visibilityState === "hidden") {
      if (shareState.status === "capturing" || inFlightKey !== null) {
        wasCapturingWhileHidden = true;
      }
      return;
    }
    if (document.visibilityState !== "visible") return;
    if (isBlockedByGateway()) return;

    if (isTauriRuntime()) {
      void consumeNativePendingShare();
    }

    // 采集进行中切回前台时不提前触发 6 项 Store 刷新，待入库完成后统一刷新。
    if (shareState.status === "capturing" || inFlightKey !== null) {
      return;
    }

    const recentlyFinished =
      lastFinishedAt > 0 && Date.now() - lastFinishedAt <= RECENT_FINISH_WINDOW_MS;
    if (wasCapturingWhileHidden || recentlyFinished) {
      wasCapturingWhileHidden = false;
      void notifyIngestedListeners();
      void refreshAllStores();
    }
  }

  if (typeof document !== "undefined") {
    if (visibilityListenerRefCount === 0) {
      activeVisibilityHandler = handleVisibilityChange;
      document.addEventListener("visibilitychange", activeVisibilityHandler);
    }
    visibilityListenerRefCount += 1;
  }

  function dispose(): void {
    if (onIngested) {
      ingestedListeners.delete(onIngested);
    }
    if (typeof document !== "undefined" && visibilityListenerRefCount > 0) {
      visibilityListenerRefCount -= 1;
      if (visibilityListenerRefCount === 0 && activeVisibilityHandler) {
        document.removeEventListener("visibilitychange", activeVisibilityHandler);
        activeVisibilityHandler = null;
      }
    }
    if (autoInstalledTauriAdapter && visibilityListenerRefCount === 0) {
      registeredCaptureAdapter = null;
      autoInstalledTauriAdapter = false;
    }
  }

  if (getCurrentInstance()) {
    onBeforeUnmount(dispose);
  }

  return {
    shareState,
    consumeShareQuery,
    consumeNativePendingShare,
    submitExternalShare,
    retryShare,
    cancelShare,
    dismissShare,
    dispose,
  };
}
