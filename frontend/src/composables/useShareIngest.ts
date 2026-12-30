import { watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { documentsApi } from "@/api/modules/documents";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";

const URL_EXTRACT_RE = /https?:\/\/[^\s"'<>]+/i;
const X_HOST_RE = /(?:^|\.)(?:x|twitter|fxtwitter|fixupx|vxtwitter|twittpr)\.com$/i;

function isXUrl(raw: string): boolean {
  try {
    return X_HOST_RE.test(new URL(raw).hostname);
  } catch {
    return false;
  }
}

async function waitForAuthReady(
  authStore: ReturnType<typeof useAuthStore>,
  timeoutMs = 2500,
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

export function useShareIngest(onIngested: () => Promise<void> | void) {
  const route = useRoute();
  const router = useRouter();
  const toast = useToast();
  const { pick } = useI18n();
  const authStore = useAuthStore();

  async function consumeShareQuery(): Promise<boolean> {
    const shareUrl = typeof route.query.share_url === "string" ? route.query.share_url.trim() : "";
    const shareText = typeof route.query.share_text === "string" ? route.query.share_text.trim() : "";
    const shareTitle = typeof route.query.share_title === "string" ? route.query.share_title.trim() : "";
    if (!shareUrl && !shareText) return false;

    const nextQuery = { ...route.query };
    delete nextQuery.share_url;
    delete nextQuery.share_text;
    delete nextQuery.share_title;
    await router.replace({ query: nextQuery });

    await waitForAuthReady(authStore);
    const useOfflineQueue = authStore.isDriveStorageActive && authStore.offlineAgentQueueMode;
    const queueOpts = useOfflineQueue
      ? { saveToDrive: true, queueForAgent: true, deferOntology: true }
      : {};

    const matchedUrl = shareUrl || shareText.match(URL_EXTRACT_RE)?.[0] || "";
    try {
      if (matchedUrl) {
        const fromX = isXUrl(matchedUrl);
        if (useOfflineQueue) {
          toast.info(
            fromX
              ? pick(
                  "正在免登录抓取 X 全文并存入 Drive 离线 Agent 队列...",
                  "Fetching X post and queueing to Google Drive for offline Agent...",
                )
              : pick(
                  "正在抓取链接全文并存入 Drive 离线 Agent 队列...",
                  "Fetching URL and queueing to Google Drive for offline Agent...",
                ),
          );
        } else {
          toast.info(
            fromX
              ? pick("正在免登录收录 X 内容...", "Fetching X post without login...")
              : pick("正在收录分享的链接...", "Ingesting shared URL..."),
          );
        }
        const res = await documentsApi.ingestUrl({
          url: matchedUrl,
          title: shareTitle || undefined,
          tags: fromX ? ["x-post", "shared"] : ["shared"],
          ...queueOpts,
        });
        if (res.ontology_deferred || useOfflineQueue) {
          toast.success(
            pick(
              `已将「${res.title}」存入 Drive 离线 Agent 队列（待 LinkML 回传，已跳过在线 LLM）`,
              `Queued '${res.title}' in Google Drive offline Agent queue (LLM skipped, awaiting LinkML return).`,
            ),
          );
        } else {
          toast.success(pick(`已收录「${res.title}」`, `Ingested '${res.title}'.`));
        }
      } else {
        const title = shareTitle || shareText.split(/\r?\n/)[0]?.slice(0, 48).trim() || "Shared Note";
        toast.info(
          useOfflineQueue
            ? pick(
                "正在将分享文本存入 Drive 离线 Agent 队列...",
                "Queueing shared text to Google Drive for offline Agent...",
              )
            : pick("正在收录分享的文本...", "Ingesting shared text..."),
        );
        const res = await documentsApi.ingestText({
          title,
          content: shareText,
          tags: ["x-article", "shared"],
          ...queueOpts,
        });
        if (res.ontology_deferred || useOfflineQueue) {
          toast.success(
            pick(
              `已将「${res.title}」存入 Drive 离线 Agent 队列（待 LinkML 回传，已跳过在线 LLM）`,
              `Queued '${res.title}' in Google Drive offline Agent queue (LLM skipped, awaiting LinkML return).`,
            ),
          );
        } else {
          toast.success(pick(`已收录「${res.title}」`, `Ingested '${res.title}'.`));
        }
      }
      await onIngested();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (useOfflineQueue && !authStore.hasValidDriveToken) {
        toast.warning(
          pick(
            `无法写入 Drive 离线队列（请先重新授权 Google Drive）：${msg}`,
            `Unable to queue to Drive (please reconnect Google Drive first): ${msg}`,
          ),
        );
      } else {
        toast.warning(msg);
      }
    }
    return true;
  }

  return { consumeShareQuery };
}
