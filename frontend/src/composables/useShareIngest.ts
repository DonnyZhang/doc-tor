import { onBeforeUnmount, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { documentsApi } from "@/api/modules/documents";
import { driveApi } from "@/api/modules/drive";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import type { DriveEnqueuePendingResponse } from "@/types/api";

const URL_EXTRACT_RE = /https?:\/\/[^\s"'<>]+/i;
const X_HOST_RE = /(?:^|\.)(?:x|twitter|fxtwitter|fixupx|vxtwitter|twittpr)\.com$/i;
const PENDING_SHARE_STORAGE_KEY = "doc-tor-pending-share";
const PENDING_SHARE_TTL_MS = 10 * 60 * 1000;
const AUTH_READY_TIMEOUT_MS = 1500;
const RECENT_FINISH_WINDOW_MS = 120_000;

export type ShareCaptureStatus = "idle" | "capturing" | "success" | "pending_drive" | "error";

export interface ShareCaptureState {
  status: ShareCaptureStatus;
  url: string;
  text: string;
  title: string;
  docId: string;
  stage: string;
  error: string | null;
}

export interface ShareIngestedEvent {
  id?: string;
  title?: string;
  autoOpen?: boolean;
}

interface PendingSharePayload {
  shareUrl: string;
  shareText: string;
  shareTitle: string;
  savedAt: number;
}

function isXUrl(raw: string): boolean {
  try {
    return X_HOST_RE.test(new URL(raw).hostname);
  } catch {
    return false;
  }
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
  if (authStore.authReady) return;
  await new Promise<void>((resolve) => {
    const timer = setTimeout(() => {
      stop();
      resolve();
    }, timeoutMs);
    const stop = watch(
      () => authStore.authReady,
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

  const shareState = reactive<ShareCaptureState>({
    status: "idle",
    url: "",
    text: "",
    title: "",
    docId: "",
    stage: "",
    error: null,
  });

  const pushingToDrive = ref(false);

  let inFlightKey: string | null = null;
  let lastPayload: PendingSharePayload | null = null;
  let lastFinishedAt = 0;
  let wasCapturingWhileHidden = false;

  async function executeCapture(payload: PendingSharePayload, key: string): Promise<boolean> {
    const matchedUrl = payload.shareUrl || payload.shareText.match(URL_EXTRACT_RE)?.[0] || "";
    const fromX = matchedUrl ? isXUrl(matchedUrl) : false;

    lastPayload = payload;
    shareState.status = "capturing";
    shareState.url = matchedUrl;
    shareState.text = payload.shareText;
    shareState.title = payload.shareTitle;
    shareState.docId = "";
    shareState.error = null;
    shareState.stage = matchedUrl
      ? fromX
        ? pick("正在免登录抓取分享全文...", "Fetching shared X post without login...")
        : pick("正在免登录抓取分享全文...", "Fetching shared link content...")
      : pick("正在保存分享文本...", "Saving shared text...");

    try {
      await waitForAuthReady(authStore, AUTH_READY_TIMEOUT_MS);
      const useFastOfflineQueue = authStore.offlineAgentQueueMode;
      const queueOpts = useFastOfflineQueue
        ? {
            deferOntology: true,
            queueForAgent: true,
            saveToDrive: true,
            fallbackLocalIfNoDriveToken: true,
          }
        : {};

      const res = matchedUrl
        ? await documentsApi.ingestUrl({
            url: matchedUrl,
            title: payload.shareTitle || undefined,
            tags: fromX ? ["x-post", "shared"] : ["shared"],
            ...queueOpts,
          })
        : await documentsApi.ingestText({
            title:
              payload.shareTitle ||
              payload.shareText.split(/\r?\n/)[0]?.slice(0, 48).trim() ||
              "Shared Note",
            content: payload.shareText,
            tags: ["x-article", "shared"],
            ...queueOpts,
          });

      shareState.title = res.title || payload.shareTitle || matchedUrl;
      shareState.docId = res.document_id;
      shareState.error = null;

      if (res.drive_queued) {
        shareState.status = "success";
        shareState.stage = pick("已存入 Drive 离线 Agent 队列", "Queued in Google Drive offline Agent queue");
        toast.success(
          pick(
            `已将「${res.title}」存入 Drive 离线 Agent 队列`,
            `Queued '${res.title}' in Google Drive offline Agent queue.`,
          ),
        );
      } else if (res.pending_drive_queue || (!res.drive_queued && useFastOfflineQueue)) {
        shareState.status = "pending_drive";
        shareState.stage = pick(
          "已秒级抓取全文并保存到文档源，授权 Drive 后可一键推送至离线队列",
          "Captured full text to Sources; authorize Drive to push to the offline queue.",
        );
        toast.info(
          pick(
            "已秒级抓取全文并保存到文档源，授权 Drive 后可一键推送至离线队列",
            "Captured full text to Sources; authorize Drive to push to the offline Agent queue.",
          ),
        );
      } else {
        shareState.status = "success";
        shareState.stage = pick("已收录到文档源", "Ingested to Sources");
        toast.success(pick(`已收录「${res.title}」`, `Ingested '${res.title}'.`));
      }

      writePendingShare(null);
      lastFinishedAt = Date.now();
      await onIngested({ id: res.document_id, title: res.title, autoOpen: true });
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

      const matchedUrl = shareUrl || shareText.match(URL_EXTRACT_RE)?.[0] || "";
      shareState.status = "capturing";
      shareState.url = matchedUrl;
      shareState.text = shareText;
      shareState.title = shareTitle;
      shareState.docId = "";
      shareState.error = null;
      shareState.stage = pick("正在免登录抓取分享全文...", "Fetching shared content...");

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
  }

  async function pushPendingToDrive(): Promise<DriveEnqueuePendingResponse | null> {
    if (pushingToDrive.value) return null;
    pushingToDrive.value = true;
    try {
      if (!authStore.isSignedIn) {
        const ok = await authStore.signInWithGoogle("drive");
        if (!ok) {
          if (authStore.authError) toast.warning(authStore.authError);
          return null;
        }
        if (!authStore.isDriveStorageBound) {
          toast.info(
            pick(
              "请先绑定 Google Drive 存储目录，绑定完成后即可推送离线队列",
              "Please bind a Google Drive folder to push pending documents.",
            ),
          );
          authStore.openOnboarding();
          return null;
        }
      } else if (!authStore.isDriveStorageBound) {
        toast.info(
          pick(
            "请先绑定 Google Drive 存储目录，绑定完成后即可推送离线队列",
            "Please bind a Google Drive folder to push pending documents.",
          ),
        );
        authStore.openOnboarding();
        return null;
      }

      if (!authStore.hasValidDriveToken) {
        const ok = await authStore.reconnectDrive("drive", { autoFlushPending: false });
        if (!ok) {
          toast.warning(
            authStore.authError ||
              pick(
                "请先完成 Google Drive 授权后再推送至离线队列",
                "Please authorize Google Drive before pushing to the offline queue.",
              ),
          );
          return null;
        }
      }

      const res = await driveApi.enqueuePending({
        folder_id: authStore.storageProfile?.driveFolderId || undefined,
        folder_name: authStore.storageProfile?.driveFolderName || undefined,
      });

      if (res.enqueued_count > 0 && res.failed_count === 0) {
        toast.success(
          pick(
            `已将 ${res.enqueued_count} 篇待推送文档加入 Drive 离线 Agent 队列`,
            `Pushed ${res.enqueued_count} document(s) to the Drive offline Agent queue.`,
          ),
        );
        if (shareState.status === "pending_drive") {
          shareState.status = "success";
          shareState.stage = pick(
            "已收录并加入 Drive 离线队列",
            "Captured and queued in Google Drive",
          );
        }
      } else if (res.enqueued_count > 0 && res.failed_count > 0) {
        toast.warning(
          pick(
            `已推送 ${res.enqueued_count} 篇，${res.failed_count} 篇推送失败`,
            `Pushed ${res.enqueued_count} document(s), ${res.failed_count} failed.`,
          ),
        );
      } else if (res.failed_count > 0) {
        const firstErr = res.results.find((r) => r.error)?.error || "";
        toast.error(
          pick(
            `推送至 Drive 失败（${res.failed_count} 篇）${firstErr ? `：${firstErr}` : ""}`,
            `Failed to push ${res.failed_count} document(s) to Drive${firstErr ? `: ${firstErr}` : ""}`,
          ),
        );
      } else {
        toast.info(
          pick("暂无待推送至 Drive 离线队列的文档", "No documents are pending Drive queue push."),
        );
        if (shareState.status === "pending_drive") {
          shareState.status = "success";
          shareState.stage = pick(
            "已收录并加入 Drive 离线队列",
            "Captured and queued in Google Drive",
          );
        }
      }

      lastFinishedAt = Date.now();
      await onIngested();
      return res;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      toast.error(msg);
      return null;
    } finally {
      pushingToDrive.value = false;
    }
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

  return {
    shareState,
    pushingToDrive,
    consumeShareQuery,
    retryShare,
    dismissShare,
    pushPendingToDrive,
  };
}
