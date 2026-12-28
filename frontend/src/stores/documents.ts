import { defineStore } from "pinia";
import { ref } from "vue";
import { documentsApi } from "@/api/modules/documents";
import type { DocumentItem, DocumentTagCount } from "@/types/api";

export const useDocumentsStore = defineStore("documents", () => {
  const items = ref<DocumentItem[]>([]);
  const tags = ref<DocumentTagCount[]>([]);

  async function fetchAll() {
    const [docs, tagList] = await Promise.all([
      documentsApi.list().catch(() => []),
      documentsApi.listTags().catch(() => []),
    ]);
    items.value = docs;
    tags.value = tagList;
  }

  return {
    items,
    tags,
    fetchAll,
  };
});
