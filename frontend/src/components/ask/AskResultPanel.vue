<script setup lang="ts">
import FluentBadge from "@/components/ui/FluentBadge.vue";
import { useI18n } from "@/composables/useI18n";
import type { RagAnswer } from "@/types/api";
import { renderMarkdown } from "@/utils/format";

defineProps<{
  result: RagAnswer;
}>();

const { pick } = useI18n();
</script>

<template>
  <article class="f-rag-article">
    <div class="f-rag-status">
      <FluentBadge v-if="result.streaming" tone="info">
        <span class="f-stream-dot" /> {{ pick("正在生成...", "Generating...") }}
      </FluentBadge>
      <FluentBadge v-else-if="result.abstained" tone="warning">
        {{ pick("证据不足拒答", "Abstained") }}
      </FluentBadge>
      <FluentBadge v-else-if="result.invalid_citations?.length" tone="danger">
        {{ pick(`越界引用: ${result.invalid_citations.join(", ")}`, "Invalid citations") }}
      </FluentBadge>
      <FluentBadge v-else-if="result.grounded" tone="success">
        {{ pick("✓ 已溯源", "✓ Grounded") }}
      </FluentBadge>
    </div>

    <div class="f-prose" v-html="renderMarkdown(result.answer || '')" />

    <div v-if="result.citations?.length" class="f-cites">
      <div class="f-cites-title">{{ pick("参考溯源", "Citations") }} ({{ result.citations.length }})</div>
      <div class="f-cite-list" role="list">
        <div v-for="(c, idx) in result.citations" :key="idx" class="f-cite-row" role="listitem">
          <FluentBadge tone="brand">[{{ c.index ?? idx + 1 }}]</FluentBadge>
          <div class="f-cite-body">
            <strong>{{ c.document_title || c.document_id }}</strong>
            <span v-if="c.heading" class="f-muted"> · {{ c.heading }}</span>
            <div v-if="c.excerpt" class="f-muted">{{ c.excerpt }}</div>
          </div>
        </div>
      </div>
    </div>
  </article>
</template>

<style scoped>
/* Flat article directly on canvas — zero outer box */
.f-rag-article {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
  padding-top: var(--space-m);
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-cites {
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

.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
