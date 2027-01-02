import { onBeforeUnmount, reactive, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { documentsApi } from "@/api/modules/documents";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDocumentsStore } from "@/stores/documents";
import { useDriveStore } from "@/stores/drive";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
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
  | { status: "webview_required"; reason: "wechat_captcha" | "x_login_or_article"; message?: string }
  | { status: "fallback" };

export type ShareCaptureAdapter = (
  input: ShareCaptureAdapterInput,
) => Promise<ShareCaptureAdapterOutcome>;

export interface ExternalSharePayload {
  url?: string;
  text?: string;
  title?: string;
}

let registeredCaptureAdapter: ShareCaptureAdapter | null = null;

/**
 * 预留端侧原生采集打包适配器注册入口（供阶段 2 Tauri 原生容器无缝挂载）。
 */
export function registerShareCaptureAdapter(adapter: ShareCaptureAdapter | null): void {
  registeredCaptureAdapter = adapter;
}

export function getShareCaptureAdapter(): ShareCaptureAdapter | null {
  return registeredCaptureAdapter;
}

export function submitCapturedBundle(
  bundle: CapturedIngestRequest,
): Promise<IngestDocumentResult & { images_saved: number; images_failed: number; canonical_url: string }> {
  return documentsApi.ingestCaptured(bundle);
}

interface PendingSharePayload {
  shareUrl: string;
  shareText: string;
  shareTitle: string;
  savedAt: number;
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
      // Ignore restricted storage environments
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
    // Ignore restricted storage environments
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

export function useShareIngest(
  onIngested: (event?: ShareIngestedEvent) => Promise<void> | void,
) {
  const route = useRoute();
  const router = useRouter();
  const toast = useToast();
  const { pick } = useI18n();
  const authStore = useAuthStore();
  const docsStore = useDocumentsStore();
  const driveStore = useDriveStore();
  const ontologyStore = useOntologyStore();
  const wikiStore = useWikiStore();

  async function refreshStoresAfterIngest(): Promise<void> {
    await docsStore.fetchAll();
    await Promise.all([
      driveStore.fetchStatus(),
      driveStore.fetchWatches(),
      driveStore.fetchItems(),
      ontologyStore.fetchAll(),
      wikiStore.fetchAll(),
    ]);
  }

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
  });

  let inFlightKey: string | null = null;
  let lastPayload: PendingSharePayload | null = null;
  let lastFinishedAt = 0;
  let wasCapturingWhileHidden = false;

  async function executeCapture(payload: PendingSharePayload, key: string): Promise<boolean> {
    const matchedUrl = cleanSharedUrl(payload.shareUrl) || extractCleanUrl(payload.shareText);
    const fromX = matchedUrl ? isXUrl(matchedUrl) : false;
    const fromWeChat = matchedUrl ? isWeChatUrl(matchedUrl) : false;
    const effectiveTitle = isGenericShareTitle(payload.shareTitle) ? "" : payload.shareTitle.trim();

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
    shareState.stage = matchedUrl
      ? fromX
        ? pick("正在本机获取 X 文章与图片...", "Capturing X article and images...")
        : fromWeChat
          ? pick(
              "正在本机获取微信公众号文章与图片...",
              "Capturing WeChat Official Account article and images...",
            )
          : pick("正在免登录抓取分享全文...", "Fetching shared link content...")
      : pick("正在保存分享文本...", "Saving shared text...");

    try {
      await waitForAuthReady(authStore, AUTH_READY_TIMEOUT_MS);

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
            shareState.stage = message;
          },
        });
        if (outcome.status === "deleted") {
          const deletedMsg =
            outcome.message ||
            pick(
              "该文章已被删除或暂不可访问，无法完成收录",
              "This article has been deleted or is currently unavailable.",
            );
          writePendingShare(null);
          shareState.status = "error";
          shareState.error = deletedMsg;
          shareState.stage = pick("抓取失败", "Capture failed");
          toast.warning(deletedMsg);
          return true;
        }
        if (outcome.status === "webview_required") {
          const verifyMsg =
            outcome.message ||
            (outcome.reason === "wechat_captcha"
              ? pick(
                  "微信需要短暂安全验证，请在下方页面完成验证后自动继续收录",
                  "Please complete the quick verification below to continue saving.",
                )
              : pick(
                  "该 X 文章需要在页面中完成加载或登录，请在下方页面打开正文后自动继续收录",
                  "Please finish loading or signing in below to continue saving.",
                ));
          shareState.status = "error";
          shareState.error = verifyMsg;
          shareState.stage = verifyMsg;
          toast.warning(verifyMsg);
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
      }

      const uploadedToDrive = Boolean(res.drive_sync?.uploaded ?? res.drive_sync?.reused ?? res.drive_file);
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
      shareState.title = docTitle;
      shareState.docId = res.document_id;
      shareState.error = null;
      shareState.status = "success";
      shareState.driveUploaded = uploadedToDrive;
      shareState.driveFolderName = uploadedToDrive ? resolvedFolder : "";
      shareState.driveReason = driveReason;

      let noticeMessage: string;
      if (res.deduplicated) {
        noticeMessage = pick(
          `文章「${docTitle}」此前已收录，未重复保存`,
          `'${docTitle}' was already saved and was not duplicated.`,
        );
      } else if (imagesFailed > 0) {
        const totalImages = imagesSaved + imagesFailed;
        noticeMessage = pick(
          `已收录「${docTitle}」（已转存 ${imagesSaved}/${totalImages} 张图片，另有 ${imagesFailed} 张未能保存）`,
          `Saved '${docTitle}' (${imagesSaved}/${totalImages} images saved, ${imagesFailed} failed).`,
        );
      } else if (uploadedToDrive && resolvedFolder && imagesSaved > 0) {
        noticeMessage = pick(
          `已收录「${docTitle}」，并同步保存正文及 ${imagesSaved} 张图片至 Google Drive「${resolvedFolder}」`,
          `Saved '${docTitle}' and ${imagesSaved} images to Google Drive '${resolvedFolder}'.`,
        );
      } else if (uploadedToDrive && resolvedFolder) {
        noticeMessage = pick(
          `已收录「${docTitle}」，并同步保存至 Google Drive「${resolvedFolder}」`,
          `Saved '${docTitle}' to Google Drive '${resolvedFolder}'.`,
        );
      } else {
        noticeMessage = pick(`已收录「${docTitle}」`, `Ingested '${docTitle}'.`);
      }

      shareState.stage = res.deduplicated
        ? noticeMessage
        : uploadedToDrive
          ? resolvedFolder
            ? pick(`已上传至 Drive「${resolvedFolder}」`, `Uploaded to Drive '${resolvedFolder}'`)
            : pick("已上传至 Google Drive", "Uploaded to Google Drive")
          : pick("已收录到本地文档源", "Ingested locally");

      toast.success(noticeMessage);

      writePendingShare(null);
      lastFinishedAt = Date.now();
      await onIngested({ id: res.document_id, title: res.title, autoOpen: true });
      await refreshStoresAfterIngest();
      return true;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      shareState.status = "error";
      shareState.error = msg;
      shareState.stage = pick("抓取失败", "Capture failed");
      toast.warning(msg);
      return true;
    } finally {
      if (inFlightKey === key) {
        inFlightKey = null;
      }
    }
  }

  async function consumeShareQuery(): Promise<boolean> {
    const shareUrl = typeof route.query.share_url === "string" ? route.query.share_url.trim() : "";
    const shareText = typeof route.query.share_text === "string" ? route.query.share_text.trim() : "";
    const shareTitle = typeof route.query.share_title === "string" ? route.query.share_title.trim() : "";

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
      // Persist BEFORE stripping URL query params so a reload or WebAPK restart never loses the share
      writePendingShare(payload);

      const matchedUrl = cleanSharedUrl(shareUrl) || extractCleanUrl(shareText);
      const effectiveTitle = isGenericShareTitle(shareTitle) ? "" : shareTitle;
      const fromWeChat = matchedUrl ? isWeChatUrl(matchedUrl) : false;
      shareState.status = "capturing";
      shareState.url = matchedUrl;
      shareState.text = shareText;
      shareState.title = effectiveTitle;
      shareState.docId = "";
      shareState.error = null;
      shareState.driveUploaded = false;
      shareState.driveFolderName = "";
      shareState.driveReason = null;
      shareState.stage = fromWeChat
        ? pick("正在免登录抓取微信公众号文章...", "Fetching WeChat Official Account article...")
        : pick("正在免登录抓取分享全文...", "Fetching shared content...");

      const nextQuery = { ...route.query };
      delete nextQuery.share_url;
      delete nextQuery.share_text;
      delete nextQuery.share_title;
      try {
        await router.replace({ query: nextQuery });
      } catch {
        // Ignore duplicate navigation errors
      }
      return executeCapture(payload, key);
    }

    // Recover an unfinished share persisted before a page reload
    if (inFlightKey !== null || shareState.status !== "idle") {
      return false;
    }
    const persisted = readPendingShare();
    if (!persisted) return false;
    const key = buildShareKey(persisted.shareUrl, persisted.shareText, persisted.shareTitle);
    inFlightKey = key;
    return executeCapture(persisted, key);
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

  function dismissShare(): void {
    writePendingShare(null);
    lastPayload = null;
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
  }

  function handleVisibilityChange(): void {
    if (document.visibilityState === "hidden") {
      if (shareState.status === "capturing" || inFlightKey !== null) {
        wasCapturingWhileHidden = true;
      }
      return;
    }
    if (document.visibilityState !== "visible") return;
    const recentlyFinished =
      lastFinishedAt > 0 && Date.now() - lastFinishedAt <= RECENT_FINISH_WINDOW_MS;
    if (
      wasCapturingWhileHidden ||
      shareState.status === "capturing" ||
      inFlightKey !== null ||
      recentlyFinished
    ) {
      wasCapturingWhileHidden = false;
      void onIngested();
      void refreshStoresAfterIngest();
    }
  }

  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", handleVisibilityChange);
  }

  onBeforeUnmount(() => {
    if (typeof document !== "undefined") {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    }
  });

  async function submitExternalShare(input: ExternalSharePayload): Promise<boolean> {
    const shareUrl = (input.url ?? "").trim();
    const shareText = (input.text ?? "").trim();
    const shareTitle = (input.title ?? "").trim();
    if (!shareUrl && !shareText) return false;
    const key = buildShareKey(shareUrl, shareText, shareTitle);
    if (inFlightKey === key) return true;
    inFlightKey = key;
    const payload: PendingSharePayload = {
      shareUrl,
      shareText,
      shareTitle,
      savedAt: Date.now(),
    };
    writePendingShare(payload);
    return executeCapture(payload, key);
  }

  return {
    shareState,
    consumeShareQuery,
    submitExternalShare,
    retryShare,
    dismissShare,
  };
}
