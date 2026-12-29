<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { systemApi } from "@/api/modules/system";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { DoctorReport } from "@/types/api";

const { pick } = useI18n();
const toast = useToast();
const report = ref<DoctorReport | null>(null);

const fetchDoctorAction = useAsyncAction(async (checkNetwork: boolean) => {
  report.value = await systemApi.getDoctor(checkNetwork);
});

const reindexAction = useAsyncAction(async () => {
  const res = await systemApi.reindexVectors();
  toast.success(
    pick(
      `向量索引重建完成（${res.indexed ?? res.chunks ?? 0} 条）`,
      `Reindexed ${res.indexed ?? res.chunks ?? 0} vectors.`,
    ),
  );
  await fetchDoctorAction.run(false);
});

const checkColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("检查项", "Check"), width: "180px", nowrap: true },
  { key: "status", label: pick("状态", "Status"), width: "92px", nowrap: true },
  { key: "detail", label: pick("说明", "Details"), width: "minmax(220px, 2fr)" },
]);

const configColumns = computed<DataListColumn[]>(() => [
  { key: "key", label: pick("配置键", "Key"), width: "220px", nowrap: true },
  { key: "value", label: pick("当前值", "Value"), width: "minmax(200px, 2fr)" },
]);

const configRows = computed(() =>
  Object.entries(report.value?.config ?? {}).map(([key, val]) => ({
    id: key,
    key,
    value: val === null || val === undefined ? "-" : String(val),
  })),
);

function statusTone(status?: string): BadgeTone {
  if (status === "ok" || status === "ready") return "success";
  if (status === "warning" || status === "empty") return "warning";
  if (status === "error" || status === "mismatch") return "danger";
  return "neutral";
}

onMounted(() => {
  fetchDoctorAction.run(false);
});
</script>

<template>
  <div class="f-doctor-view">
    <div class="f-page-head">
      <div>
        <h1 class="f-page-title">{{ pick("系统状态", "System Status") }}</h1>
        <p class="f-page-subtitle">
          {{ pick("检查数据库、Embedding 维度一致性、LLM 连通性与运行参数", "Inspect database, vector dimensions, LLM connectivity, and runtime config") }}
        </p>
      </div>
      <div class="f-page-actions">
        <FluentButton :loading="fetchDoctorAction.loading.value" @click="fetchDoctorAction.run(true)">
          {{ pick("含网络探测刷新", "Check Network") }}
        </FluentButton>
        <FluentButton appearance="primary" :loading="reindexAction.loading.value" @click="reindexAction.run()">
          {{ pick("重建向量索引", "Reindex Vectors") }}
        </FluentButton>
      </div>
    </div>

    <!-- Borderless subtle tonal strip directly on canvas -->
    <div v-if="report?.embedding" class="f-emb-strip">
      <div>
        <div class="f-emb-title">{{ pick("向量索引状态", "Embedding Index") }}</div>
        <div class="f-emb-sub">
          {{ report.embedding.model || "-" }} · dim {{ report.embedding.dim ?? "-" }} ·
          {{ report.embedding.vector_count ?? 0 }} / {{ report.embedding.chunk_count ?? 0 }} chunks
        </div>
      </div>
      <FluentBadge :tone="statusTone(report.embedding.status)">
        {{ report.embedding.status || "ok" }}
      </FluentBadge>
    </div>

    <section class="f-doc-sec">
      <h2 class="f-sec-heading">{{ pick("诊断检查清单", "Diagnostics") }}</h2>
      <FluentDataList :items="report?.checks || []" :columns="checkColumns" row-key="name">
        <template #cell-name="{ item }">
          <strong>{{ item.name }}</strong>
        </template>
        <template #cell-status="{ item }">
          <FluentBadge :tone="statusTone(item.status)">{{ item.status }}</FluentBadge>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('正在获取诊断状态...', 'Loading diagnostics...')" />
        </template>
      </FluentDataList>
    </section>

    <section v-if="configRows.length" class="f-doc-sec">
      <h2 class="f-sec-heading">{{ pick("生效配置", "Runtime Config") }}</h2>
      <FluentDataList :items="configRows" :columns="configColumns" dense>
        <template #cell-key="{ item }"><code>{{ item.key }}</code></template>
        <template #cell-value="{ item }"><code>{{ item.value }}</code></template>
      </FluentDataList>
    </section>
  </div>
</template>

<style scoped>
.f-doctor-view,
.f-doc-sec {
  display: flex;
  flex-direction: column;
  gap: var(--space-xl);
}

.f-emb-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}

.f-emb-title {
  font-weight: var(--font-weight-semibold);
}

.f-emb-sub {
  margin-top: 2px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-sec-heading {
  margin: 0;
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
}
</style>
