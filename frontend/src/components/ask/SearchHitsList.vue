<script setup lang="ts">
import { computed } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type { SearchHit } from "@/types/api";

const props = defineProps<{
  hits: readonly SearchHit[];
  channel: string;
}>();

const { pick } = useI18n();

const hitColumns = computed<DataListColumn[]>(() => [
  { key: "doc", label: pick("文档与片段", "Document & Excerpt"), width: "minmax(260px, 2fr)" },
  { key: "channel", label: pick("通道", "Channel"), width: "110px", nowrap: true },
  { key: "score", label: pick("相关度", "Score"), width: "86px", align: "right", nowrap: true },
]);

function formatHitChannel(item: SearchHit): string {
  const keys = Object.keys(item.scores_by_channel ?? {});
  if (keys.length) return keys.join("+");
  if (item.channel) return item.channel;
  if (item.channels?.length) return item.channels.join("+");
  return props.channel || "hybrid";
}
</script>

<template>
  <FluentDataList
    :items="hits"
    :columns="hitColumns"
    row-key="chunk_id"
    :aria-label="pick('检索命中列表', 'Search results')"
  >
    <template #cell-doc="{ item }">
      <div class="f-hit-title">
        {{ item.document_title || item.document_id }}
        <span v-if="item.heading_path?.length || item.heading" class="f-muted">
          · {{ item.heading_path?.join(" > ") || item.heading }}
        </span>
      </div>
      <div class="f-hit-excerpt">{{ item.content.slice(0, 220) }}</div>
    </template>
    <template #cell-channel="{ item }">
      <FluentBadge tone="info">{{ formatHitChannel(item) }}</FluentBadge>
    </template>
    <template #cell-score="{ item }">
      <span class="f-num">{{ Number(item.score ?? 0).toFixed(3) }}</span>
    </template>
    <template #empty>
      <FluentEmptyState
        :title="pick('未找到匹配文档片段', 'No matching chunks found')"
        :description="pick('尝试更换关键词、检索通道或取消标签筛选。', 'Try different keywords, retrieval mode, or clear the tag filter.')"
      />
    </template>
  </FluentDataList>
</template>

<style scoped>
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
