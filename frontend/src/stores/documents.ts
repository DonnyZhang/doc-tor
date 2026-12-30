import { defineStore } from "pinia";
import { ref } from "vue";
import { documentsApi } from "@/api/modules/documents";
import type { DocumentItem, DocumentTagCount } from "@/types/api";
import { getDocTags } from "@/utils/format";

export const useDocumentsStore = defineStore("documents", () => {
  const items = ref<DocumentItem[]>([]);
  const tags = ref<DocumentTagCount[]>([]);

  async function fetchAll() {
    const [docs, tagList] = await Promise.all([
      documentsApi.list().catch(() => []),
      documentsApi.listTags().catch(() => []),
    ]);
    items.value = docs.map((doc) => ({
      ...doc,
      tags: getDocTags(doc),
    }));
    tags.value = tagList;
  }

  return {
    items,
    tags,
    fetchAll,
  };
});
