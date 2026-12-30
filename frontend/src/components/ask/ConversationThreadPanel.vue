<script setup lang="ts">
import AskResultPanel from "@/components/ask/AskResultPanel.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type {
  ConversationDetail,
  ConversationMessage,
  RagAnswer,
  RagCitation,
} from "@/types/api";
import { formatDateTime, formatPropertyValue, renderMarkdown } from "@/utils/format";

defineProps<{
  conversation: ConversationDetail;
  pendingResult?: RagAnswer | null;
}>();

const emit = defineEmits<{
  (e: "exit"): void;
}>();

const { pick } = useI18n();

function invalidCitations(msg: ConversationMessage): number[] {
  const raw = msg.meta?.invalid_citations;
  return Array.isArray(raw) ? raw.map((n) => Number(n)).filter((n) => !Number.isNaN(n)) : [];
}

function citationHeading(c: RagCitation): string {
  const withPath = c as RagCitation & { heading_path?: string[] };
  if (Array.isArray(withPath.heading_path) && withPath.heading_path.length) {
    return withPath.heading_path.join(" > ");
  }
  return c.heading || "";
}

function citationLocation(c: RagCitation): string {
  if (!c.location || typeof c.location !== "object") return "";
  return Object.entries(c.location)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => `${k}: ${formatPropertyValue(v)}`)
    .join(" · ");
}
</script>

<template>
  <section class="f-conv-panel" :aria-label="pick('当前多轮会话', 'Active conversation')">
    <header class="f-conv-header">
      <div class="f-conv-title-wrap">
        <FluentBadge tone="brand">{{ pick("多轮会话", "Chat") }}</FluentBadge>
        <h2 class="f-conv-title">{{ conversation.title || conversation.id }}</h2>
        <span class="f-conv-count f-num">
          {{ pick(`${conversation.messages.length} 条消息`, `${conversation.messages.length} messages`) }}
        </span>
      </div>
      <FluentButton size="sm" appearance="subtle" @click="emit('exit')">
        {{ pick("退出会话", "Exit Chat") }}
      </FluentButton>
    </header>

    <FluentEmptyState
      v-if="!conversation.messages.length && !pendingResult"
      :title="pick('已开启多轮对话', 'Conversation ready')"
      :description="pick('在上方输入问题即可连续追问，历史上下文会自动参与检索与回答。', 'Ask a question above to start this multi-turn conversation.')"
    />

    <div v-else class="f-conv-thread" role="log" aria-live="polite">
      <article
        v-for="(msg, idx) in conversation.messages"
        :key="msg.id || `${msg.role}-${idx}`"
        class="f-conv-msg"
        :class="msg.role === 'user' ? 'is-user' : 'is-assistant'"
        :data-role="msg.role"
      >
        <div class="f-conv-msg-head">
          <div class="f-conv-msg-badges">
            <FluentBadge :tone="msg.role === 'user' ? 'neutral' : 'brand'">
              {{ msg.role === "user" ? pick("我", "You") : pick("助手", "Assistant") }}
            </FluentBadge>
            <template v-if="msg.role === 'assistant'">
              <FluentBadge v-if="msg.meta?.abstained === true" tone="warning">
                {{ pick("证据不足拒答", "Abstained") }}
              </FluentBadge>
              <FluentBadge v-else-if="invalidCitations(msg).length" tone="danger">
                {{
                  pick(
                    `越界引用: ${invalidCitations(msg).join(", ")}`,
                    `Invalid citations: ${invalidCitations(msg).join(", ")}`,
                  )
                }}
              </FluentBadge>
              <FluentBadge v-else-if="msg.meta?.grounded === true" tone="success">
                {{ pick("✓ 已溯源", "✓ Grounded") }}
              </FluentBadge>
            </template>
          </div>
          <span v-if="msg.created_at" class="f-num f-muted">
            {{ formatDateTime(msg.created_at) }}
          </span>
        </div>

        <div v-if="msg.role === 'user'" class="f-conv-user-body">{{ msg.content }}</div>
        <div v-else class="f-prose" v-html="renderMarkdown(msg.content || '')" />

        <div v-if="msg.role === 'assistant' && msg.citations?.length" class="f-conv-cites">
          <div class="f-cites-title">
            {{ pick("参考溯源", "Citations") }} ({{ msg.citations.length }})
          </div>
          <div class="f-cite-list" role="list">
            <div
              v-for="(c, cIdx) in msg.citations"
              :key="c.chunk_id || cIdx"
              class="f-cite-row"
              role="listitem"
            >
              <FluentBadge tone="brand">[{{ c.index ?? cIdx + 1 }}]</FluentBadge>
              <div class="f-cite-body">
                <strong>{{ c.document_title || c.document_id || "-" }}</strong>
                <span v-if="citationHeading(c)" class="f-muted"> · {{ citationHeading(c) }}</span>
                <span v-if="citationLocation(c)" class="f-muted"> ({{ citationLocation(c) }})</span>
                <div v-if="c.excerpt" class="f-muted">{{ formatPropertyValue(c.excerpt) }}</div>
              </div>
            </div>
          </div>
        </div>
      </article>

      <template v-if="pendingResult">
        <article
          v-if="pendingResult.question || pendingResult.query"
          class="f-conv-msg is-user"
          data-role="user"
        >
          <div class="f-conv-msg-head">
            <FluentBadge tone="neutral">{{ pick("我", "You") }}</FluentBadge>
          </div>
          <div class="f-conv-user-body">{{ pendingResult.question || pendingResult.query }}</div>
        </article>
        <AskResultPanel :result="pendingResult" />
      </template>
    </div>
  </section>
</template>

<style scoped>
.f-conv-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-conv-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}

.f-conv-title-wrap {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  min-width: 0;
  flex-wrap: wrap;
}

.f-conv-title {
  margin: 0;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  overflow-wrap: anywhere;
}

.f-conv-count,
.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-conv-thread {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-conv-msg {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m);
  border-radius: var(--radius-large);
  border: 1px solid var(--color-neutral-stroke-3);
  background: var(--color-neutral-background-1);
}

.f-conv-msg.is-user {
  background: var(--color-neutral-background-2);
  border-color: transparent;
}

.f-conv-msg-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-conv-msg-badges {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-conv-user-body {
  font-size: var(--font-size-300);
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.f-conv-cites {
  padding-top: var(--space-s);
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-cites-title {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
  margin-bottom: var(--space-xs);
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

.f-cite-body {
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
