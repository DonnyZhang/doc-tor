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
const collapsedRunIds = ref<string[]>([]);

const loadAction = useAsyncAction(async () => {
  if (props.documentId && props.runId) {
    // 同时提供文档 ID 与运行 ID 时调用精确查询接口
    const res = await documentsApi.getLogs(props.documentId, props.runId);
    runs.value = res.runs ?? [];
  } else if (props.runId) {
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
      collapsedRunIds.value = [];
      loadAction.error.value = null;
      loadAction.run();
    }
  },
);

function filterLogs(list: ProcessingLogEntry[]): ProcessingLogEntry[] {
  if (filterMode.value === "ontology") {
    return list.filter((e) => e.stage === "ontology_extract" || e.stage.includes("ontology"));
  }
  if (filterMode.value === "issues") {
    return list.filter((e) => e.level === "warning" || e.level === "error");
  }
  return list;
}

const groupedRuns = computed(() =>
  runs.value.map((run, idx) => {
    const key = run.id || run.run_id || `run-${idx}`;
    const logs = filterLogs(run.logs ?? []);
    return { key, run, logs };
  }),
);

const totalFilteredLogs = computed(() =>
  groupedRuns.value.reduce((acc, g) => acc + g.logs.length, 0),
);

const drawerSubtitle = computed(() => {
  if (!runs.value.length) return undefined;
  if (runs.value.length === 1 && runs.value[0]?.started_at) {
    return `${pick("执行时间", "Started")}: ${formatDateTime(runs.value[0].started_at)}`;
  }
  return pick(`共 ${runs.value.length} 次运行记录`, `${runs.value.length} processing runs`);
});

function isRunCollapsed(key: string): boolean {
  return collapsedRunIds.value.includes(key);
}

function toggleRunCollapse(key: string) {
  if (isRunCollapsed(key)) {
    collapsedRunIds.value = collapsedRunIds.value.filter((k) => k !== key);
  } else {
    collapsedRunIds.value = [...collapsedRunIds.value, key];
  }
}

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

function runStatusTone(status?: string): BadgeTone {
  if (status === "completed" || status === "succeeded") return "success";
  if (status === "failed" || status === "error") return "danger";
  if (status === "running") return "brand";
  return "neutral";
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
    :subtitle="drawerSubtitle"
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
          {{ pick("本体抽取", "Ontology") }}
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
        v-else-if="loadAction.loading.value && !groupedRuns.length"
        :title="pick('加载处理日志...', 'Loading logs...')"
      />

      <FluentEmptyState
        v-else-if="!groupedRuns.length || totalFilteredLogs === 0"
        :title="pick('暂无匹配的处理日志', 'No matching processing logs')"
      />

      <div v-else class="f-run-groups">
        <section v-for="group in groupedRuns" :key="group.key" class="f-run-group">
          <button
            type="button"
            class="f-run-header"
            :aria-expanded="!isRunCollapsed(group.key)"
            @click="toggleRunCollapse(group.key)"
          >
            <div class="f-run-header-left">
              <span class="f-run-caret" :class="{ 'is-open': !isRunCollapsed(group.key) }" aria-hidden="true">▸</span>
              <code class="f-run-id">{{ group.key }}</code>
              <FluentBadge :tone="runStatusTone(group.run.status)">
                {{ group.run.status || "-" }}
              </FluentBadge>
              <span v-if="group.run.trigger || group.run.source" class="f-run-meta">
                {{ group.run.trigger || group.run.source }}
              </span>
            </div>
            <div class="f-run-header-right">
              <span v-if="group.run.started_at" class="f-run-meta f-num">
                {{ formatDateTime(group.run.started_at) }}
              </span>
              <span class="f-run-meta f-num">
                {{ group.logs.length }} {{ pick("条", "entries") }}
              </span>
            </div>
          </button>

          <FluentDataList
            v-if="!isRunCollapsed(group.key)"
            :items="group.logs"
            :columns="columns"
            :row-key="(e, i) => e.id ?? `${group.key}-${e.stage}-${i}`"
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
              <FluentEmptyState :title="pick('该轮次暂无符合筛选条件的日志', 'No logs match filter for this run')" />
            </template>
          </FluentDataList>
        </section>
      </div>
    </div>
  </FluentDrawer>
</template>

<style scoped>
.f-logs-body,
.f-run-groups {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-run-group {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-s);
  border-radius: var(--radius-large);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
}

.f-run-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
  padding: 4px 6px;
  border: none;
  background: transparent;
  color: var(--color-neutral-foreground-1);
  font: inherit;
  cursor: pointer;
}

.f-run-header-left,
.f-run-header-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-run-caret {
  display: inline-block;
  font-size: var(--font-size-100);
  color: var(--color-neutral-foreground-3);
  transition: transform 0.15s ease;
}

.f-run-caret.is-open {
  transform: rotate(90deg);
}

.f-run-id {
  font-size: var(--font-size-200);
}

.f-run-meta {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-log-json {
  display: inline-block;
  margin-top: 4px;
  font-size: var(--font-size-100);
  max-width: 100%;
  word-break: break-all;
}
</style>
