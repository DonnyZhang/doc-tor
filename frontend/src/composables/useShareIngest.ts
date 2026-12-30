import { useRoute, useRouter } from "vue-router";
import { documentsApi } from "@/api/modules/documents";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";

const URL_EXTRACT_RE = /https?:\/\/[^\s"'<>]+/i;
const X_HOST_RE = /(?:^|\.)(?:x|twitter|fxtwitter|fixupx|vxtwitter|twittpr)\.com$/i;

function isXUrl(raw: string): boolean {
  try {
    return X_HOST_RE.test(new URL(raw).hostname);
  } catch {
    return false;
  }
}

export function useShareIngest(onIngested: () => Promise<void> | void) {
  const route = useRoute();
  const router = useRouter();
  const toast = useToast();
  const { pick } = useI18n();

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

    const matchedUrl = shareUrl || shareText.match(URL_EXTRACT_RE)?.[0] || "";
    try {
      if (matchedUrl) {
        const fromX = isXUrl(matchedUrl);
        toast.info(
          fromX
            ? pick("正在免登录收录 X 内容...", "Fetching X post without login...")
            : pick("正在收录分享的链接...", "Ingesting shared URL..."),
        );
        const res = await documentsApi.ingestUrl({
          url: matchedUrl,
          title: shareTitle || undefined,
          tags: fromX ? ["x-post", "shared"] : ["shared"],
        });
        toast.success(
          pick(`已收录「${res.title}」`, `Ingested '${res.title}'.`),
        );
      } else {
        const title = shareTitle || shareText.split(/\r?\n/)[0]?.slice(0, 48).trim() || "Shared Note";
        toast.info(pick("正在收录分享的文本...", "Ingesting shared text..."));
        const res = await documentsApi.ingestText({
          title,
          content: shareText,
          tags: ["x-article", "shared"],
        });
        toast.success(
          pick(`已收录「${res.title}」`, `Ingested '${res.title}'.`),
        );
      }
      await onIngested();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      toast.warning(msg);
    }
    return true;
  }

  return { consumeShareQuery };
}
