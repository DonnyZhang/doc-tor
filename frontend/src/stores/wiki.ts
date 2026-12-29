import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { wikiApi } from "@/api/modules/wiki";
import type { WikiLintIssue, WikiPageSummary } from "@/types/api";

export const useWikiStore = defineStore("wiki", () => {
  const pages = ref<WikiPageSummary[]>([]);
  const lintIssues = ref<WikiLintIssue[]>([]);

  const errorCount = computed(
    () => lintIssues.value.filter((i) => i.severity === "error").length,
  );
  const warningCount = computed(
    () => lintIssues.value.filter((i) => i.severity !== "error").length,
  );

  async function fetchAll() {
    const [p, l] = await Promise.all([
      wikiApi.listPages().catch(() => []),
      wikiApi.lint().catch(() => []),
    ]);
    pages.value = p;
    lintIssues.value = l;
  }

  return {
    pages,
    lintIssues,
    errorCount,
    warningCount,
    fetchAll,
  };
});
