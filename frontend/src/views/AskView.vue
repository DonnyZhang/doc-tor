<script setup lang="ts">
import { computed, onMounted, ref, useId } from "vue";
import { ApiError } from "@/api/client";
import { retrievalApi, type AskPayload } from "@/api/modules/retrieval";
import AskResultPanel from "@/components/ask/AskResultPanel.vue";
import ConversationThreadPanel from "@/components/ask/ConversationThreadPanel.vue";
import SearchHitsList from "@/components/ask/SearchHitsList.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useConversationsStore } from "@/stores/conversations";
import { useDocumentsStore } from "@/stores/documents";
import { useWikiStore } from "@/stores/wiki";
import type { ConversationDetail, RagAnswer, SearchHit } from "@/types/api";
import { formatDateTime } from "@/utils/format";

const { pick } = useI18n();
const toast = useToast();
const docsStore = useDocumentsStore();
const convStore = useConversationsStore();
const wikiStore = useWikiStore();
const composerId = `ask-composer-${useId()}`;

const mode = ref<"rag" | "search">("rag");
const channel = ref("hybrid");
const useReranker = ref(true);
const saveToWiki = ref(false);
const selectedTag = ref("");
const queryInput = ref("");

const ragResult = ref<RagAnswer | null>(null);
const searchHits = ref<SearchHit[]>([]);
const hasSearched = ref(false);
const activeConversation = ref<ConversationDetail | null>(null);
const convDrawerOpen = ref(false);

const convColumns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("会话标题", "Conversation"), width: "minmax(180px, 1.6fr)" },
  { key: "updated", label: pick("更新时间", "Updated"), width: "135px", nowrap: true },
  { key: "actions", label: pick("操作", "Action"), width: "74px", align: "right", nowrap: true },
]);

function exitConversation() {
  activeConversation.value = null;
  ragResult.value = null;
  searchHits.value = [];
  hasSearched.value = false;
}

const openConvAction = useAsyncAction(async (convId: string) => {
  activeConversation.value = await retrievalApi.getConversation(convId);
  ragResult.value = null;
  searchHits.value = [];
  hasSearched.value = false;
  mode.value = "rag";
  convDrawerOpen.value = false;
});

const newConvAction = useAsyncAction(async () => {
  const created = await retrievalApi.createConversation();
  activeConversation.value = { ...created, messages: [] };
  ragResult.value = null;
  searchHits.value = [];
  hasSearched.value = false;
  mode.value = "rag";
  await convStore.fetchAll();
  convDrawerOpen.value = false;
  toast.info(pick("已开启新多轮会话", "Started a new conversation."));
});

const deleteConvAction = useAsyncAction(async (convId: string) => {
  await retrievalApi.deleteConversation(convId);
  if (activeConversation.value?.id === convId) exitConversation();
  await convStore.fetchAll();
  toast.success(pick("已删除对话", "Conversation deleted."));
});

const submitAction = useAsyncAction(async () => {
  const q = queryInput.value.trim();
  if (!q) return;
  const tags = selectedTag.value ? [selectedTag.value] : undefined;

  if (mode.value === "search") {
    ragResult.value = null;
    searchHits.value = await retrievalApi.search({
      query: q,
      mode: channel.value,
      top_k: 8,
      rerank: useReranker.value,
      tags,
    });
    hasSearched.value = true;
    return;
  }

  searchHits.value = [];
  hasSearched.value = false;
  ragResult.value = { question: q, query: q, answer: "", citations: [], streaming: true, error: null };

  const payload: AskPayload = {
    question: q,
    mode: channel.value,
    top_k: 6,
    rerank: useReranker.value,
    save_to_wiki: saveToWiki.value,
    conversation_id: activeConversation.value?.id ?? undefined,
    tags,
  };

  let receivedAnyEvent = false;
  let streamErrorMsg: string | null = null;

  try {
    await retrievalApi.askStream(payload, (evt) => {
      receivedAnyEvent = true;
      if (!ragResult.value) return;
      const d = (evt.data ?? {}) as Record<string, unknown>;
      if (evt.event === "delta" && typeof d.text === "string") {
        ragResult.value.answer += d.text;
      } else if (evt.event === "citations") {
        if (Array.isArray(d.citations)) ragResult.value.citations = d.citations as RagAnswer["citations"];
        if (Array.isArray(d.hits)) ragResult.value.hits = d.hits as RagAnswer["hits"];
        if (Array.isArray(d.related_entities)) {
          ragResult.value.related_entities = d.related_entities as RagAnswer["related_entities"];
        }
      } else if (evt.event === "done") {
        ragResult.value = { ...ragResult.value, ...(d as Partial<RagAnswer>), streaming: false };
      } else if (evt.event === "error") {
        streamErrorMsg = String(d.detail || d.message || "Stream error");
        ragResult.value.error = streamErrorMsg;
        throw new Error(streamErrorMsg);
      }
    });
  } catch (err) {
    const isClientError = err instanceof ApiError && err.status >= 400 && err.status < 500;
    if (!receivedAnyEvent && !isClientError && !streamErrorMsg) {
      const fallback = await retrievalApi.ask(payload);
      ragResult.value = { ...fallback, streaming: false };
    } else {
      if (ragResult.value) {
        ragResult.value = { ...ragResult.value, streaming: false, error: err instanceof Error ? err.message : String(err) };
      }
      throw err;
    }
  } finally {
    if (ragResult.value) ragResult.value.streaming = false;
  }

  if (ragResult.value?.saved_wiki_slug || payload.save_to_wiki) {
    toast.success(pick("已保存为笔记", "Saved as note."));
    wikiStore.fetchAll();
  }
  const convId = ragResult.value?.conversation_id || payload.conversation_id;
  if (convId) {
    const reloaded = await retrievalApi.getConversation(convId).catch(() => null);
    if (reloaded) {
      activeConversation.value = reloaded;
      ragResult.value = null;
      queryInput.value = "";
    }
    convStore.fetchAll();
  }
});

function handleSubmit() {
  if (submitAction.loading.value) return;
  submitAction.run();
}

function handleComposerKeydown(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    if (e.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    handleSubmit();
  }
}

onMounted(() => {
  convStore.fetchAll();
  if (!docsStore.tags.length) docsStore.fetchAll();
});
</script>

<template>
  <div class="f-ask-view">
    <div class="f-page-head">
      <div><h1 class="f-page-title">{{ pick("问答", "Ask") }}</h1></div>
      <div class="f-page-actions">
        <FluentButton appearance="subtle" @click="convDrawerOpen = true">
          {{ pick(`历史会话 (${convStore.items.length})`, `History (${convStore.items.length})`) }}
        </FluentButton>
        <FluentButton appearance="subtle" @click="newConvAction.run()">
          + {{ pick("新会话", "New Chat") }}
        </FluentButton>
      </div>
    </div>

    <form class="composer" @submit.prevent="handleSubmit">
      <label :for="composerId" class="sr-only">{{ pick("输入问题或关键词", "Ask or search") }}</label>
      <textarea
        :id="composerId"
        v-model="queryInput"
        name="question"
        enterkeyhint="send"
        class="f-textarea f-ask-input"
        rows="3"
        :placeholder="pick('输入问题或关键词...', 'Ask or search...')"
        @keydown="handleComposerKeydown"
      />
      <div class="f-ask-bar">
        <div class="f-chip-row">
          <button type="button" class="f-chip" :aria-pressed="mode === 'rag'" @click="mode = 'rag'">
            {{ pick("问答", "Ask") }}
          </button>
          <button type="button" class="f-chip" :aria-pressed="mode === 'search'" @click="mode = 'search'">
            {{ pick("仅检索", "Search Only") }}
          </button>
          <select v-model="channel" name="mode" class="f-select f-compact-select" :aria-label="pick('检索通道', 'Channel')">
            <option value="hybrid">Hybrid</option>
            <option value="fulltext">FTS5</option>
            <option value="vector">Vector</option>
            <option value="graph">Graph</option>
          </select>
          <select
            v-if="docsStore.tags.length"
            v-model="selectedTag"
            name="tag"
            class="f-select f-compact-select"
            :aria-label="pick('标签筛选', 'Tag filter')"
          >
            <option value="">{{ pick("全部标签", "All tags") }}</option>
            <option v-for="tg in docsStore.tags" :key="tg.tag" :value="tg.tag">#{{ tg.tag }}</option>
          </select>
          <label class="f-check-label">
            <input v-model="useReranker" type="checkbox" />
            <span>{{ pick("启用 Reranker", "Reranker") }}</span>
          </label>
          <label v-if="mode === 'rag'" class="f-check-label">
            <input v-model="saveToWiki" type="checkbox" />
            <span>{{ pick("存为笔记", "Save to Wiki") }}</span>
          </label>
        </div>
        <FluentButton class="f-ask-submit" type="submit" appearance="primary" :loading="submitAction.loading.value">
          {{ mode === "rag" ? pick("发送提问", "Ask") : pick("开始检索", "Search") }}
        </FluentButton>
      </div>
    </form>

    <SearchHitsList v-if="mode === 'search' && hasSearched" :hits="searchHits" :channel="channel" />

    <ConversationThreadPanel
      v-else-if="activeConversation"
      :conversation="activeConversation"
      :pending-result="ragResult"
      @exit="exitConversation"
    />

    <AskResultPanel v-else-if="ragResult" :result="ragResult" />

    <FluentEmptyState
      v-else
      :title="pick('向你的本地知识库提问', 'Ask your knowledge base')"
      :description="pick('已索引文档会自动参与 FTS5 + 向量 + 本体图谱融合检索，回答严格附带出处校验。', 'Indexed documents power grounded hybrid RAG answers.')"
    />

    <FluentDrawer v-model:open="convDrawerOpen" size="sm" :title="pick('多轮对话历史', 'Conversations')">
      <FluentDataList :items="convStore.items" :columns="convColumns" clickable dense @select="(c) => openConvAction.run(c.id)">
        <template #cell-title="{ item }"><strong>{{ item.title || item.id }}</strong></template>
        <template #cell-updated="{ item }">
          <span class="f-num f-muted">{{ formatDateTime(item.updated_at || item.created_at) }}</span>
        </template>
        <template #cell-actions="{ item }">
          <FluentButton size="sm" appearance="subtle" @click.stop="deleteConvAction.run(item.id)">
            {{ pick("删除", "Del") }}
          </FluentButton>
        </template>
        <template #empty><FluentEmptyState :title="pick('暂无历史会话', 'No conversations yet')" /></template>
      </FluentDataList>
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-ask-view { display: flex; flex-direction: column; gap: var(--space-xl); min-width: 0; }
.f-ask-input { border: none; background: transparent; padding: 4px; min-height: 76px; }
.f-ask-input:focus { border: none; padding: 4px; }
.f-ask-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--space-m); flex-wrap: wrap; min-width: 0; max-width: 100%; padding-top: var(--space-s); border-top: 1px solid var(--color-neutral-stroke-3); }
.f-compact-select { width: auto; max-width: min(220px, 100%); min-width: 0; min-height: 28px; padding: 2px 8px; font-size: var(--font-size-200); }
.f-check-label { display: inline-flex; align-items: center; gap: 5px; font-size: var(--font-size-200); color: var(--color-neutral-foreground-2); cursor: pointer; }
.f-muted { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); }
@media (max-width: 640px) {
  .f-ask-view { gap: var(--space-l); }
  .f-compact-select { max-width: 100%; flex: 1 1 140px; }
  .f-ask-submit { width: 100%; }
}
</style>
