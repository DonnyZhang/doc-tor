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
</script>

<template>
  <FluentDataList
    :items="runs"
    :columns="columns"
    row-key="run_id"
    :aria-label="pick('处理运行日志列表', 'Recent processing runs')"
  >
    <template #cell-doc="{ item }">
      <div class="f-run-title">{{ item.document_title || item.run_id }}</div>
      <div class="f-run-sub f-truncate">{{ item.source || item.document_id || "-" }}</div>
    </template>
    <template #cell-status="{ item }">
      <FluentBadge :tone="item.status === 'completed' ? 'success' : item.status === 'failed' ? 'danger' : 'warning'">
        {{ item.status }}
      </FluentBadge>
    </template>
    <template #cell-duration="{ item }">
      <span class="f-num">{{ formatDurationMs(item.duration_ms) }}</span>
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
      <FluentEmptyState :title="pick('暂无处理流水线记录', 'No processing runs yet')" />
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
