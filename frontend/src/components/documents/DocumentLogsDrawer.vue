<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { documentsApi } from "@/api/modules/documents";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import type { ProcessingLogEntry, ProcessingRunSummary } from "@/types/api";
import { formatDateTime, formatDurationMs } from "@/utils/format";

const props = defineProps<{
  open: boolean;
  documentId?: string | null;
  runId?: string | null;
  title?: string;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
}>();

const { pick } = useI18n();
const runs = ref<ProcessingRunSummary[]>([]);
const filterMode = ref<"all" | "ontology" | "issues">("all");

const loadAction = useAsyncAction(async () => {
  if (props.runId) {
    const detail = await documentsApi.getRunDetail(props.runId);
    runs.value = detail ? [detail] : [];
  } else if (props.documentId) {
    const res = await documentsApi.getLogs(props.documentId);
    runs.value = res.runs ?? [];
  }
});

watch(
  () => [props.open, props.documentId, props.runId] as const,
  ([isOpen]) => {
    if (isOpen) {
      filterMode.value = "all";
      runs.value = [];
      loadAction.error.value = null;
      loadAction.run();
    }
  },
);

const activeLogs = computed<ProcessingLogEntry[]>(() => {
  const list = runs.value.flatMap((r) => r.logs ?? []);
  if (filterMode.value === "ontology") {
    return list.filter((e) => e.stage === "ontology_extract" || e.stage.includes("ontology"));
  }
  if (filterMode.value === "issues") {
    return list.filter((e) => e.level === "warning" || e.level === "error");
  }
  return list;
});

const columns = computed<DataListColumn[]>(() => [
  { key: "stage", label: pick("阶段", "Stage"), width: "130px", nowrap: true },
  { key: "level", label: pick("级别", "Level"), width: "78px", nowrap: true },
  { key: "message", label: pick("事件明细", "Message"), width: "minmax(200px, 2fr)" },
  { key: "duration", label: pick("耗时", "Duration"), width: "80px", align: "right", nowrap: true },
]);

function levelTone(level: string): BadgeTone {
  if (level === "error") return "danger";
  if (level === "warning") return "warning";
  return "info";
}

function logDurationMs(item: ProcessingLogEntry): number | null {
  const raw = item.details?.duration_ms ?? item.duration_ms;
  return typeof raw === "number" ? raw : null;
}
</script>

<template>
  <FluentDrawer
    :open="open"
    size="md"
    :title="title || pick('处理日志', 'Processing Logs')"
    :subtitle="runs[0]?.started_at ? `${pick('执行时间', 'Started')}: ${formatDateTime(runs[0].started_at)}` : undefined"
    @update:open="emit('update:open', $event)"
  >
    <div class="f-logs-body">
      <div class="f-chip-row">
        <button
          type="button"
          class="f-chip"
          :aria-pressed="filterMode === 'all'"
          @click="filterMode = 'all'"
        >
          {{ pick("全部阶段", "All") }}
        </button>
        <button
          type="button"
          class="f-chip"
          :aria-pressed="filterMode === 'ontology'"
          @click="filterMode = 'ontology'"
        >
          {{ pick("本体抽取 (ontology_extract)", "Ontology") }}
        </button>
        <button
          type="button"
          class="f-chip"
          :aria-pressed="filterMode === 'issues'"
          @click="filterMode = 'issues'"
        >
          {{ pick("仅告警/错误", "Warnings & Errors") }}
        </button>
      </div>

      <FluentDataList
        :items="activeLogs"
        :columns="columns"
        :row-key="(e, i) => e.id ?? `${e.stage}-${i}`"
        dense
      >
        <template #cell-stage="{ item }">
          <code>{{ item.stage }}</code>
        </template>
        <template #cell-level="{ item }">
          <FluentBadge :tone="levelTone(item.level)">{{ item.level }}</FluentBadge>
        </template>
        <template #cell-message="{ item }">
          <div>{{ item.message }}</div>
          <code v-if="item.details && Object.keys(item.details).length" class="f-log-json">
            {{ JSON.stringify(item.details) }}
          </code>
        </template>
        <template #cell-duration="{ item }">
          <span class="f-num">{{ formatDurationMs(logDurationMs(item)) }}</span>
        </template>
        <template #empty>
          <FluentEmptyState
            v-if="loadAction.error.value"
            :title="pick('加载处理日志失败', 'Failed to load processing logs')"
            :description="loadAction.error.value"
          >
            <template #action>
              <FluentButton appearance="primary" @click="loadAction.run()">
                {{ pick("重试", "Retry") }}
              </FluentButton>
            </template>
          </FluentEmptyState>
          <FluentEmptyState
            v-else
            :title="loadAction.loading.value ? pick('加载处理日志...', 'Loading logs...') : pick('暂无处理日志', 'No processing logs')"
          />
        </template>
      </FluentDataList>
    </div>
  </FluentDrawer>
</template>

<style scoped>
.f-logs-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-log-json {
  display: inline-block;
  margin-top: 4px;
  font-size: 11px;
  max-width: 100%;
  word-break: break-all;
}
</style>
