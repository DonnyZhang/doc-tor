<script setup lang="ts">
import FluentBadge from "@/components/ui/FluentBadge.vue";
import { useI18n } from "@/composables/useI18n";
import type { RagAnswer, RagCitation } from "@/types/api";
import { formatPropertyValue, renderMarkdown } from "@/utils/format";

const props = defineProps<{
  result: RagAnswer;
}>();

const { pick } = useI18n();

function citationHeading(c: RagCitation): string {
  const withPath = c as RagCitation & { heading_path?: string[] };
  if (Array.isArray(withPath.heading_path) && withPath.heading_path.length) {
    return withPath.heading_path.join(" > ");
  }
  if (c.heading) return c.heading;
  const matchedHit = props.result.hits?.find((h) => h.chunk_id === c.chunk_id);
  if (matchedHit?.heading_path?.length) return matchedHit.heading_path.join(" > ");
  if (matchedHit?.heading) return matchedHit.heading;
  return "";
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
  <article class="f-rag-article">
    <div class="f-rag-status">
      <FluentBadge v-if="result.streaming" tone="info">
        <span class="f-stream-dot" /> {{ pick("正在生成...", "Generating...") }}
      </FluentBadge>
      <FluentBadge v-else-if="result.error" tone="danger">
        {{ pick("生成失败", "Error") }}
      </FluentBadge>
      <FluentBadge v-else-if="result.abstained" tone="warning">
        {{ pick("证据不足拒答", "Abstained") }}
      </FluentBadge>
      <FluentBadge v-else-if="result.invalid_citations?.length" tone="danger">
        {{
          pick(
            `越界引用: ${result.invalid_citations.join(", ")}`,
            `Invalid citations: ${result.invalid_citations.join(", ")}`,
          )
        }}
      </FluentBadge>
      <FluentBadge v-else-if="result.grounded" tone="success">
        {{ pick("✓ 已溯源", "✓ Grounded") }}
      </FluentBadge>
    </div>

    <p v-if="result.error" class="f-rag-error" role="alert">{{ result.error }}</p>

    <div v-if="result.answer" class="f-prose" v-html="renderMarkdown(result.answer)" />

    <div v-if="result.citations?.length" class="f-cites">
      <div class="f-cites-title">{{ pick("参考溯源", "Citations") }} ({{ result.citations.length }})</div>
      <div class="f-cite-list" role="list">
        <div v-for="(c, idx) in result.citations" :key="c.chunk_id || idx" class="f-cite-row" role="listitem">
          <FluentBadge tone="brand">[{{ c.index ?? idx + 1 }}]</FluentBadge>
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

.f-rag-error {
  margin: 0;
  font-size: var(--font-size-200);
  color: var(--color-status-danger-fg);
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

.f-cite-body {
  min-width: 0;
  overflow-wrap: anywhere;
}

.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
