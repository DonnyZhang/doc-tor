import { defineStore } from "pinia";
import { ref } from "vue";
import { retrievalApi } from "@/api/modules/retrieval";
import type { ConversationSummary } from "@/types/api";

export const useConversationsStore = defineStore("conversations", () => {
  const items = ref<ConversationSummary[]>([]);

  async function fetchAll() {
    items.value = await retrievalApi.listConversations().catch(() => []);
  }

  return {
    items,
    fetchAll,
  };
});
