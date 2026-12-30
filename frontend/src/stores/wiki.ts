import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { wikiApi } from "@/api/modules/wiki";
import type { WikiLintIssue, WikiPageSummary } from "@/types/api";

export const useWikiStore = defineStore("wiki", () => {
  const pages = ref<WikiPageSummary[]>([]);
  const lintIssues = ref<WikiLintIssue[]>([]);
  const loading = ref(false);
  const loadError = ref<string | null>(null);

  const errorCount = computed(
    () => lintIssues.value.filter((i) => i.severity === "error").length,
  );
  const warningCount = computed(
    () => lintIssues.value.filter((i) => i.severity !== "error").length,
  );

  async function fetchAll() {
    loading.value = true;
    const [pagesRes, lintRes] = await Promise.allSettled([
      wikiApi.listPages(),
      wikiApi.lint(),
    ]);
    const errors: string[] = [];

    if (pagesRes.status === "fulfilled") {
      pages.value = pagesRes.value;
    } else {
      errors.push(
        pagesRes.reason instanceof Error ? pagesRes.reason.message : String(pagesRes.reason),
      );
    }

    if (lintRes.status === "fulfilled") {
      lintIssues.value = lintRes.value;
    } else {
      errors.push(
        lintRes.reason instanceof Error ? lintRes.reason.message : String(lintRes.reason),
      );
    }

    loadError.value = errors.length ? errors.join("; ") : null;
    loading.value = false;
  }

  return {
    pages,
    lintIssues,
    loading,
    loadError,
    errorCount,
    warningCount,
    fetchAll,
  };
});
