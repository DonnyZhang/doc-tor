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
  if (checkNetwork) {
    toast.success(pick("网络探测已完成", "Network probes completed."));
  }
});

const reindexAction = useAsyncAction(async () => {
  const res = await systemApi.reindexVectors();
  const chunks = res.chunks ?? res.indexed ?? 0;
  toast.success(
    pick(
      `向量索引重建完成（${res.documents ?? 0} 篇文档 · ${chunks} 个分块）`,
      `Reindexed ${chunks} chunks across ${res.documents ?? 0} docs.`,
    ),
  );
  await fetchDoctorAction.run(false);
});

const checkColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("检查项", "Check"), width: "220px", nowrap: true },
  { key: "status", label: pick("状态", "Status"), width: "92px", nowrap: true },
  { key: "detail", label: pick("说明", "Details"), width: "minmax(200px, 2fr)" },
]);

const configColumns = computed<DataListColumn[]>(() => [
  { key: "key", label: pick("配置键", "Key"), width: "210px", nowrap: true },
  { key: "value", label: pick("当前值", "Value"), width: "minmax(200px, 2fr)" },
]);

interface DiagRow {
  id: string;
  name: string;
  status: string;
  detail: string;
}

const embeddingSummary = computed(() => {
  const emb = report.value?.embedding;
  if (!emb) return null;
  const model = emb.current?.model || emb.model || "-";
  const provider = emb.current?.provider || report.value?.providers?.embedding_provider || "-";
  const dim = emb.current?.dim ?? emb.dim ?? "-";
  const chunks = report.value?.counts?.chunks ?? emb.chunk_count ?? 0;
  const docs = report.value?.counts?.documents ?? 0;
  return {
    model,
    provider,
    dim,
    chunks,
    docs,
    status: emb.status || "ok",
    reason: emb.reason || emb.detail || null,
  };
});

const diagnosticRows = computed<DiagRow[]>(() => {
  const r = report.value;
  if (!r) return [];
  const rows: DiagRow[] = [];

  if (r.counts) {
    const c = r.counts;
    rows.push({
      id: "counts",
      name: pick("知识库统计", "Knowledge Base"),
      status: c.documents > 0 || c.chunks > 0 ? "ok" : "empty",
      detail: pick(
        `${c.documents} 篇文档 · ${c.chunks} 分块 · ${c.entities} 实体 · ${c.links} 关系 · ${c.wiki_pages} Wiki 页面`,
        `${c.documents} docs · ${c.chunks} chunks · ${c.entities} entities · ${c.links} links · ${c.wiki_pages} Wiki pages`,
      ),
    });
  }

  if (r.wiki_lint) {
    const wl = r.wiki_lint;
    const status = wl.errors > 0 ? "error" : wl.warnings > 0 ? "warning" : "ok";
    rows.push({
      id: "wiki_lint",
      name: pick("Wiki 治理校验", "Wiki Lint"),
      status,
      detail:
        wl.total === 0
          ? pick("全部规则通过，无异常", "All governance checks passed")
          : pick(
              `${wl.errors} 项错误 · ${wl.warnings} 项警告（共 ${wl.total} 项）`,
              `${wl.errors} errors · ${wl.warnings} warnings (${wl.total} total)`,
            ),
    });
  }

  if (r.embedding) {
    const cur = r.embedding.current;
    const storedDims = r.embedding.stored?.dims?.length ? ` · stored dims [${r.embedding.stored.dims.join(", ")}]` : "";
    rows.push({
      id: "embedding",
      name: pick("向量索引指纹", "Embedding Fingerprint"),
      status: r.embedding.status || "ok",
      detail:
        r.embedding.reason ||
        pick(
          `当前 ${cur?.provider || "-"} / ${cur?.model || "-"}（dim ${cur?.dim ?? "-"}）${storedDims}`,
          `Current ${cur?.provider || "-"} / ${cur?.model || "-"} (dim ${cur?.dim ?? "-"})${storedDims}`,
        ),
    });
  }

  for (const [extra, installed] of Object.entries(r.optional_extras ?? {})) {
    rows.push({
      id: `extra:${extra}`,
      name: `${pick("可选依赖", "Extra")} · ${extra}`,
      status: installed ? "ok" : "missing",
      detail: installed
        ? pick("已安装可用", "Installed and available")
        : pick("未安装（可选扩展）", "Not installed (optional)"),
    });
  }

  for (const [target, probe] of Object.entries(r.network ?? {})) {
    rows.push({
      id: `network:${target}`,
      name: `${pick("网络探测", "Network")} · ${target}`,
      status: probe.ok ? "ok" : "error",
      detail: probe.ok
        ? `${probe.url} (HTTP ${probe.status ?? 200})`
        : `${probe.url} — ${probe.error || (probe.status ? `HTTP ${probe.status}` : pick("连接失败", "Unreachable"))}`,
    });
  }

  return rows;
});

const configRows = computed(() => {
  const r = report.value;
  if (!r) return [];
  const entries: Array<[string, unknown]> = [];
  if (r.data_dir !== undefined) entries.push(["data_dir", r.data_dir]);
  if (r.db_path !== undefined) entries.push(["db_path", r.db_path]);
  if (r.wiki_dir !== undefined) entries.push(["wiki_dir", r.wiki_dir]);
  for (const [k, v] of Object.entries(r.providers ?? {})) entries.push([k, v]);
  for (const [k, v] of Object.entries(r.config ?? {})) {
    if (!entries.some(([key]) => key === k)) entries.push([k, v]);
  }
  return entries.map(([key, val]) => ({
    id: key,
    key,
    value:
      val === null || val === undefined || val === ""
        ? "-"
        : typeof val === "boolean"
          ? val
            ? pick("是 (true)", "true")
            : pick("否 (false)", "false")
          : String(val),
  }));
});

function statusTone(status?: string): BadgeTone {
  if (status === "ok" || status === "ready") return "success";
  if (status === "warning" || status === "empty") return "warning";
  if (status === "error" || status === "mismatch") return "danger";
  return "neutral";
}

function statusLabel(status?: string): string {
  const map: Record<string, [string, string]> = {
    ok: ["正常", "ok"],
    ready: ["就绪", "ready"],
    empty: ["未索引", "empty"],
    warning: ["警告", "warning"],
    error: ["异常", "error"],
    mismatch: ["不匹配", "mismatch"],
    missing: ["未安装", "missing"],
  };
  const pair = status ? map[status] : undefined;
  return pair ? pick(pair[0], pair[1]) : status || "ok";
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

    <div v-if="embeddingSummary" class="f-emb-strip">
      <div class="f-emb-meta">
        <div class="f-emb-title">{{ pick("向量索引状态", "Embedding Index") }}</div>
        <div class="f-emb-sub">
          {{ embeddingSummary.model }} ({{ embeddingSummary.provider }}) · dim {{ embeddingSummary.dim }} ·
          {{ embeddingSummary.chunks }} {{ pick("分块", "chunks") }} / {{ embeddingSummary.docs }} {{ pick("文档", "docs") }}
        </div>
        <div v-if="embeddingSummary.reason" class="f-emb-reason">
          {{ pick("诊断说明：", "Reason: ") }}{{ embeddingSummary.reason }}
        </div>
      </div>
      <FluentBadge :tone="statusTone(embeddingSummary.status)">
        {{ statusLabel(embeddingSummary.status) }}
      </FluentBadge>
    </div>

    <section class="f-doc-sec">
      <h2 class="f-sec-heading">{{ pick("诊断检查清单", "Diagnostics") }}</h2>
      <FluentDataList :items="diagnosticRows" :columns="checkColumns" row-key="id">
        <template #cell-name="{ item }">
          <strong>{{ item.name }}</strong>
        </template>
        <template #cell-status="{ item }">
          <FluentBadge :tone="statusTone(item.status)">{{ statusLabel(item.status) }}</FluentBadge>
        </template>
        <template #empty>
          <FluentEmptyState
            v-if="fetchDoctorAction.loading.value"
            :title="pick('正在获取诊断状态...', 'Loading diagnostics...')"
          />
          <FluentEmptyState
            v-else-if="fetchDoctorAction.error.value"
            :title="pick('诊断状态获取失败', 'Failed to load diagnostics')"
            :description="fetchDoctorAction.error.value"
          >
            <template #action>
              <FluentButton appearance="primary" @click="fetchDoctorAction.run(false)">
                {{ pick("重试", "Retry") }}
              </FluentButton>
            </template>
          </FluentEmptyState>
          <FluentEmptyState v-else :title="pick('暂无诊断数据', 'No diagnostics available')">
            <template #action>
              <FluentButton @click="fetchDoctorAction.run(false)">{{ pick("刷新", "Refresh") }}</FluentButton>
            </template>
          </FluentEmptyState>
        </template>
      </FluentDataList>
    </section>

    <section v-if="configRows.length" class="f-doc-sec">
      <h2 class="f-sec-heading">{{ pick("生效配置", "Runtime Config") }}</h2>
      <FluentDataList :items="configRows" :columns="configColumns" row-key="id" dense>
        <template #cell-key="{ item }"><code>{{ item.key }}</code></template>
        <template #cell-value="{ item }"><code>{{ item.value }}</code></template>
      </FluentDataList>
    </section>
  </div>
</template>

<style scoped>
.f-doctor-view, .f-doc-sec { display: flex; flex-direction: column; gap: var(--space-xl); min-width: 0; }
.f-emb-strip {
  display: flex; align-items: center; justify-content: space-between; gap: var(--space-m);
  flex-wrap: wrap; padding: var(--space-m) var(--space-l); border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}
.f-emb-meta { min-width: 0; flex: 1 1 240px; }
.f-emb-title { font-weight: var(--font-weight-semibold); }
.f-emb-sub { margin-top: 2px; font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); overflow-wrap: anywhere; }
.f-emb-reason { margin-top: 4px; font-size: var(--font-size-200); color: var(--color-status-danger-fg); overflow-wrap: anywhere; }
.f-sec-heading { margin: 0; font-size: var(--font-size-400); font-weight: var(--font-weight-semibold); }
</style>
