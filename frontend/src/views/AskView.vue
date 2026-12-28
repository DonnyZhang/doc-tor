<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { retrievalApi } from "@/api/modules/retrieval";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentCard from "@/components/ui/FluentCard.vue";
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
import { formatDateTime, renderMarkdown } from "@/utils/format";

const { pick } = useI18n();
const toast = useToast();
const docsStore = useDocumentsStore();
const convStore = useConversationsStore();
const wikiStore = useWikiStore();

const mode = ref<"rag" | "search">("rag");
const channel = ref("hybrid");
const useReranker = ref(true);
const saveToWiki = ref(false);
const selectedTag = ref("");
const queryInput = ref("");

const ragResult = ref<RagAnswer | null>(null);
const searchHits = ref<SearchHit[]>([]);
const activeConversation = ref<ConversationDetail | null>(null);
const convDrawerOpen = ref(false);

const hitColumns = computed<DataListColumn[]>(() => [
  { key: "doc", label: pick("文档与片段", "Document & Excerpt"), width: "minmax(260px, 2fr)" },
  { key: "channel", label: pick("通道", "Channel"), width: "100px", nowrap: true },
  { key: "score", label: pick("相关度", "Score"), width: "86px", align: "right", nowrap: true },
]);

const convColumns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("会话标题", "Conversation"), width: "minmax(180px, 1.6fr)" },
  { key: "updated", label: pick("更新时间", "Updated"), width: "135px", nowrap: true },
  { key: "actions", label: pick("操作", "Action"), width: "74px", align: "right", nowrap: true },
]);

const openConvAction = useAsyncAction(async (convId: string) => {
  activeConversation.value = await retrievalApi.getConversation(convId);
  convDrawerOpen.value = false;
});

const newConvAction = useAsyncAction(async () => {
  const created = await retrievalApi.createConversation();
  activeConversation.value = { ...created, messages: [] };
  await convStore.fetchAll();
  convDrawerOpen.value = false;
  toast.info(pick("已开启新多轮会话", "Started a new conversation."));
});

const deleteConvAction = useAsyncAction(async (convId: string) => {
  await retrievalApi.deleteConversation(convId);
  if (activeConversation.value?.id === convId) activeConversation.value = null;
  await convStore.fetchAll();
  toast.success(pick("已删除对话", "Conversation deleted."));
});

const submitAction = useAsyncAction(async () => {
  const q = queryInput.value.trim();
  if (!q) return;

  if (mode.value === "search") {
    ragResult.value = null;
    searchHits.value = await retrievalApi.search({
      query: q,
      channel: channel.value,
      top_k: 8,
      use_reranker: useReranker.value,
      tag: selectedTag.value || undefined,
    });
    return;
  }

  searchHits.value = [];
  ragResult.value = {
    query: q,
    answer: "",
    citations: [],
    streaming: true,
    error: null,
  };

  const payload = {
    query: q,
    channel: channel.value,
    top_k: 6,
    use_reranker: useReranker.value,
    save_to_wiki: saveToWiki.value,
    conversation_id: activeConversation.value?.id ?? undefined,
    tag: selectedTag.value || undefined,
  };

  try {
    await retrievalApi.askStream(payload, (evt) => {
      if (!ragResult.value) return;
      const d = (evt.data ?? {}) as Record<string, unknown>;
      if (evt.event === "token" && typeof d.token === "string") {
        ragResult.value.answer += d.token;
      } else if (evt.event === "citations" && Array.isArray(d.citations)) {
        ragResult.value.citations = d.citations as RagAnswer["citations"];
      } else if (evt.event === "done") {
        ragResult.value = {
          ...ragResult.value,
          ...(d as Partial<RagAnswer>),
          streaming: false,
        };
      } else if (evt.event === "error") {
        throw new Error(String(d.detail || "Stream error"));
      }
    });
  } catch {
    const fallback = await retrievalApi.ask(payload);
    ragResult.value = { ...fallback, streaming: false };
  }

  if (ragResult.value?.saved_wiki_slug) {
    toast.success(pick("已保存为笔记", "Saved as note."));
    wikiStore.fetchAll();
  }
  if (ragResult.value?.conversation_id) {
    activeConversation.value = await retrievalApi
      .getConversation(ragResult.value.conversation_id)
      .catch(() => activeConversation.value);
    convStore.fetchAll();
  }
});

onMounted(() => {
  convStore.fetchAll();
});
</script>

<template>
  <div class="f-ask-view">
    <div class="f-page-head">
      <div>
        <h1 class="f-page-title">{{ pick("问答与混合检索", "Ask & Hybrid Search") }}</h1>
        <p class="f-page-subtitle">
          {{ pick("结合 FTS5、向量与知识图谱三路检索，自动进行引用溯源与证据校验", "Hybrid FTS5 + vector + graph retrieval with grounded citation checks") }}
        </p>
      </div>
      <div class="f-page-actions">
        <FluentButton @click="convDrawerOpen = true">
          {{ pick(`历史会话 (${convStore.items.length})`, `History (${convStore.items.length})`) }}
        </FluentButton>
        <FluentButton appearance="subtle" @click="newConvAction.run()">
          + {{ pick("新会话", "New Chat") }}
        </FluentButton>
      </div>
    </div>

    <form class="composer" @submit.prevent="submitAction.run()">
      <textarea
        v-model="queryInput"
        class="f-textarea f-ask-input"
        rows="3"
        :placeholder="pick('输入你的问题，例如：香港汇丰 2026 年 CET1 比率与 HKMA 监管红线对比如何？', 'Ask anything about your documents...')"
        @keydown.ctrl.enter.prevent="submitAction.run()"
        @keydown.meta.enter.prevent="submitAction.run()"
      />
      <div class="f-ask-bar">
        <div class="f-chip-row">
          <button type="button" class="f-chip" :aria-pressed="mode === 'rag'" @click="mode = 'rag'">
            {{ pick("AI 问答", "RAG Ask") }}
          </button>
          <button type="button" class="f-chip" :aria-pressed="mode === 'search'" @click="mode = 'search'">
            {{ pick("仅检索", "Search Only") }}
          </button>
          <select v-model="channel" class="f-select f-compact-select" aria-label="Channel">
            <option value="hybrid">Hybrid</option>
            <option value="fts">FTS5</option>
            <option value="vector">Vector</option>
            <option value="graph">Graph</option>
          </select>
          <select v-if="docsStore.tags.length" v-model="selectedTag" class="f-select f-compact-select" aria-label="Tag">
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

        <FluentButton type="submit" appearance="primary" :loading="submitAction.loading.value">
          {{ mode === "rag" ? pick("发送提问", "Ask") : pick("开始检索", "Search") }}
        </FluentButton>
      </div>
    </form>

    <FluentCard v-if="ragResult" padding="lg">
      <div class="f-rag-status">
        <FluentBadge v-if="ragResult.streaming" tone="info">
          <span class="f-stream-dot" /> {{ pick("正在生成...", "Generating...") }}
        </FluentBadge>
        <FluentBadge v-else-if="ragResult.abstained" tone="warning">
          {{ pick("证据不足拒答", "Abstained") }}
        </FluentBadge>
        <FluentBadge v-else-if="ragResult.invalid_citations?.length" tone="danger">
          {{ pick(`越界引用: ${ragResult.invalid_citations.join(", ")}`, `Invalid citations`) }}
        </FluentBadge>
        <FluentBadge v-else-if="ragResult.grounded" tone="success">
          {{ pick("✓ 已溯源", "✓ Grounded") }}
        </FluentBadge>
      </div>

      <div class="f-prose" v-html="renderMarkdown(ragResult.answer || '')" />

      <div v-if="ragResult.citations?.length" class="f-cites">
        <div class="f-cites-title">{{ pick("参考溯源", "Citations") }} ({{ ragResult.citations.length }})</div>
        <div class="f-cite-list" role="list">
          <div v-for="(c, idx) in ragResult.citations" :key="idx" class="f-cite-row" role="listitem">
            <FluentBadge tone="brand">[{{ c.index ?? idx + 1 }}]</FluentBadge>
            <div class="f-cite-body">
              <strong>{{ c.document_title || c.document_id }}</strong>
              <span v-if="c.heading" class="f-muted"> · {{ c.heading }}</span>
              <div v-if="c.excerpt" class="f-muted">{{ c.excerpt }}</div>
            </div>
          </div>
        </div>
      </div>
    </FluentCard>

    <FluentDataList
      v-else-if="mode === 'search' && searchHits.length"
      :items="searchHits"
      :columns="hitColumns"
      row-key="chunk_id"
    >
      <template #cell-doc="{ item }">
        <div class="f-hit-title">{{ item.document_title || item.document_id }}</div>
        <div class="f-hit-excerpt">{{ item.content.slice(0, 220) }}</div>
      </template>
      <template #cell-channel="{ item }">
        <FluentBadge tone="info">{{ item.channel || (item.channels || []).join("+") || "hybrid" }}</FluentBadge>
      </template>
      <template #cell-score="{ item }">
        <span class="f-num">{{ Number(item.score ?? 0).toFixed(3) }}</span>
      </template>
    </FluentDataList>

    <FluentEmptyState
      v-else
      :title="pick('向你的本地知识库提问', 'Ask your knowledge base')"
      :description="pick('已索引文档会自动参与 FTS5 + 向量 + 本体图谱融合检索，回答严格附带出处校验。', 'Indexed documents power grounded hybrid RAG answers.')"
    />

    <FluentDrawer
      v-model:open="convDrawerOpen"
      size="sm"
      :title="pick('多轮对话历史', 'Conversations')"
    >
      <FluentDataList
        :items="convStore.items"
        :columns="convColumns"
        clickable
        dense
        @select="(c) => openConvAction.run(c.id)"
      >
        <template #cell-title="{ item }">
          <strong>{{ item.title || item.id }}</strong>
        </template>
        <template #cell-updated="{ item }">
          <span class="f-num f-muted">{{ formatDateTime(item.updated_at || item.created_at) }}</span>
        </template>
        <template #cell-actions="{ item }">
          <FluentButton size="sm" appearance="danger" @click.stop="deleteConvAction.run(item.id)">
            {{ pick("删除", "Del") }}
          </FluentButton>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('暂无历史会话', 'No conversations yet')" />
        </template>
      </FluentDataList>
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-ask-view {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-ask-input {
  border: none;
  padding: 4px;
  min-height: 76px;
}

.f-ask-input:focus {
  border: none;
  padding: 4px;
}

.f-ask-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  padding-top: var(--space-s);
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-compact-select {
  width: auto;
  min-height: 28px;
  padding: 2px 8px;
  font-size: var(--font-size-200);
}

.f-check-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
}

.f-rag-status {
  margin-bottom: var(--space-m);
}

.f-cites {
  margin-top: var(--space-l);
  padding-top: var(--space-m);
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-cites-title {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
  margin-bottom: var(--space-s);
}

.f-cite-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.f-cite-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: var(--font-size-200);
}

.f-hit-title {
  font-weight: var(--font-weight-semibold);
  margin-bottom: 4px;
}

.f-hit-excerpt,
.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
