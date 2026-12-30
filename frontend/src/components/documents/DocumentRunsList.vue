<script setup lang="ts">
import { computed } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type { ProcessingRunSummary } from "@/types/api";
import { formatDateTime, formatDurationMs } from "@/utils/format";

defineProps<{
  runs: readonly ProcessingRunSummary[];
  loading?: boolean;
}>();

const emit = defineEmits<{
  (e: "inspect", run: ProcessingRunSummary): void;
}>();

const { pick } = useI18n();

const columns = computed<DataListColumn[]>(() => [
  { key: "doc", label: pick("文档 / 来源", "Document / Source"), width: "minmax(200px, 1.8fr)" },
  { key: "status", label: pick("状态", "Status"), width: "92px", nowrap: true },
  { key: "duration", label: pick("耗时", "Duration"), width: "90px", align: "right", nowrap: true },
  { key: "started", label: pick("时间", "Time"), width: "145px", nowrap: true },
  { key: "actions", label: pick("明细", "Detail"), width: "86px", align: "right", nowrap: true },
]);

function runTitle(run: ProcessingRunSummary): string {
  const summaryTitle = typeof run.summary?.title === "string" ? run.summary.title.trim() : "";
  return summaryTitle || run.document_title || run.source_label || run.id || run.run_id || "-";
}

function runSubtitle(run: ProcessingRunSummary): string {
  const parts: string[] = [];
  const src = run.source_label || run.source || run.document_id;
  if (src) parts.push(src);
  if (run.trigger) parts.push(run.trigger);
  const count = run.log_count ?? run.event_count;
  if (typeof count === "number") {
    parts.push(pick(`${count} 条日志`, `${count} events`));
  }
  return parts.join(" · ") || "-";
}

function runDurationMs(run: ProcessingRunSummary): number | null {
  const raw = run.summary?.duration_ms ?? run.duration_ms;
  return typeof raw === "number" ? raw : null;
}
</script>

<template>
  <FluentDataList
    :items="runs"
    :columns="columns"
    :row-key="(r, i) => r.id || r.run_id || i"
    :aria-label="pick('处理运行日志列表', 'Recent processing runs')"
  >
    <template #cell-doc="{ item }">
      <div class="f-run-title">{{ runTitle(item) }}</div>
      <div class="f-run-sub f-truncate">{{ runSubtitle(item) }}</div>
    </template>
    <template #cell-status="{ item }">
      <FluentBadge :tone="item.status === 'completed' ? 'success' : item.status === 'failed' ? 'danger' : 'warning'">
        {{ item.status }}
      </FluentBadge>
    </template>
    <template #cell-duration="{ item }">
      <span class="f-num">{{ formatDurationMs(runDurationMs(item)) }}</span>
    </template>
    <template #cell-started="{ item }">
      <span class="f-num f-run-sub">{{ formatDateTime(item.started_at) }}</span>
    </template>
    <template #cell-actions="{ item }">
      <FluentButton size="sm" appearance="subtle" @click="emit('inspect', item)">
        {{ pick("详情", "Inspect") }}
      </FluentButton>
    </template>
    <template #empty>
      <FluentEmptyState
        :title="loading ? pick('加载处理记录...', 'Loading processing runs...') : pick('暂无处理流水线记录', 'No processing runs yet')"
      />
    </template>
  </FluentDataList>
</template>

<style scoped>
.f-run-title {
  font-weight: var(--font-weight-semibold);
}

.f-run-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
