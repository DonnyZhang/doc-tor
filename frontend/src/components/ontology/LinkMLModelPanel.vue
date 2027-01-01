<script setup lang="ts">
import { computed, ref } from "vue";
import { apiDownloadBlob } from "@/api/client";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { LinkMLBuildResult } from "@/types/api";
import { copyToClipboard, formatPropertyValue } from "@/utils/format";

const props = defineProps<{
  model: LinkMLBuildResult;
  schemaDownloadUrl?: string;
  dataDownloadUrl?: string;
}>();

const { pick, t } = useI18n();
const toast = useToast();

const subView = ref<"schema" | "instances" | "data-yaml">("schema");
const downloadingKind = ref<"schema" | "data" | null>(null);

const instanceColumns = computed<DataListColumn[]>(() => [
  { key: "entity", label: pick("实例标识 / 名称", "Instance ID / Name"), width: "minmax(180px, 1.2fr)" },
  { key: "type", label: pick("LinkML 类", "Class"), width: "115px", nowrap: true },
  { key: "slots", label: pick("类型化属性与关系槽位", "Typed Slots & Links"), width: "minmax(220px, 2fr)" },
]);

const validationIssues = computed(() => props.model.validation_issues ?? []);

const RESERVED_KEYS = new Set(["id", "type", "name", "aliases", "summary", "source_document_id"]);

function extractSlots(rec: Record<string, unknown>): Array<[string, string]> {
  return Object.entries(rec)
    .filter(([k, v]) => !RESERVED_KEYS.has(k) && v !== null && v !== undefined && v !== "")
    .map(([k, v]) => [k, formatPropertyValue(v)]);
}

function triggerClientBlobDownload(content: string, filename: string) {
  const blob = new Blob([content], { type: "application/yaml;charset=utf-8" });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }
}

async function downloadYaml(kind: "schema" | "data") {
  downloadingKind.value = kind;
  const baseName = props.model.schema_name || "ontology";
  const filename = kind === "schema" ? `${baseName}.linkml.yaml` : `${baseName}.data.yaml`;
  const text = kind === "schema" ? props.model.yaml_text : props.model.data_yaml_text;
  try {
    if (text && text.trim()) {
      triggerClientBlobDownload(text, filename);
      return;
    }
    const url = kind === "schema" ? props.schemaDownloadUrl : props.dataDownloadUrl;
    if (url) {
      await apiDownloadBlob(url, filename);
    } else {
      toast.warning(pick("暂无可下载的 YAML 内容", "No YAML content available to download."));
    }
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    downloadingKind.value = null;
  }
}

async function copyCurrent() {
  const txt =
    subView.value === "schema"
      ? props.model.yaml_text
      : props.model.data_yaml_text;
  await copyToClipboard(txt);
  toast.success(t("copied"));
}
</script>

<template>
  <div class="f-linkml-panel">
    <!-- Flat tonal summary bar (no nested box borders) -->
    <div class="f-linkml-bar">
      <div class="f-linkml-meta">
        <div class="f-linkml-title-row">
          <FluentBadge :tone="model.valid ? 'success' : 'danger'">
            {{ model.valid ? pick("LinkML 校验通过", "Valid LinkML") : pick("校验告警", "Validation Issues") }}
          </FluentBadge>
          <FluentBadge
            v-if="model.schema_source === 'imported' || model.schema_source === 'generated'"
            :tone="model.schema_source === 'imported' ? 'info' : 'neutral'"
          >
            {{
              model.schema_source === "imported"
                ? pick("已导入原始 Schema", "Imported Schema")
                : pick("系统生成", "Generated")
            }}
          </FluentBadge>
          <code>{{ model.schema_name }}.linkml.yaml</code>
        </div>
        <div class="f-linkml-stats">
          <span>{{ pick("类", "Classes") }} <strong>{{ model.stats?.classes ?? 0 }}</strong></span>
          <span>{{ pick("槽位", "Slots") }} <strong>{{ model.stats?.slots ?? 0 }}</strong></span>
          <span>{{ pick("枚举", "Enums") }} <strong>{{ model.stats?.enums ?? 0 }}</strong></span>
          <span>{{ pick("规则", "Rules") }} <strong>{{ model.stats?.rules ?? 0 }}</strong></span>
          <span>{{ pick("数据实例", "Instances") }} <strong>{{ model.data_instances?.length ?? 0 }}</strong></span>
        </div>
      </div>

      <div class="f-linkml-actions">
        <FluentButton type="button" size="sm" appearance="subtle" @click="copyCurrent">
          {{ pick("复制 YAML", "Copy YAML") }}
        </FluentButton>
        <FluentButton
          type="button"
          size="sm"
          appearance="primary"
          :loading="downloadingKind === 'schema'"
          @click="downloadYaml('schema')"
        >
          {{ pick("下载 Schema", "Schema .yaml") }}
        </FluentButton>
        <FluentButton
          type="button"
          size="sm"
          appearance="secondary"
          :loading="downloadingKind === 'data'"
          @click="downloadYaml('data')"
        >
          {{ pick("下载数据示例", "Data .yaml") }}
        </FluentButton>
      </div>
    </div>

    <div
      v-if="!model.valid || validationIssues.length"
      class="f-linkml-issues"
      role="alert"
    >
      <div class="f-issues-head">
        <FluentBadge :tone="model.valid ? 'warning' : 'danger'">
          {{ pick(`LinkML 校验问题 (${validationIssues.length})`, `Validation Issues (${validationIssues.length})`) }}
        </FluentBadge>
      </div>
      <ul v-if="validationIssues.length" class="f-issues-list">
        <li v-for="(issue, idx) in validationIssues" :key="`${issue.path}-${idx}`" class="f-issue-row">
          <FluentBadge :tone="(issue.severity || '').toLowerCase() === 'error' ? 'danger' : 'warning'">
            {{ (issue.severity || "warning").toUpperCase() }}
          </FluentBadge>
          <code v-if="issue.path" class="f-issue-path">{{ issue.path }}</code>
          <span>{{ issue.message }}</span>
        </li>
      </ul>
      <p v-else class="f-muted">
        {{ pick("LinkML 校验未通过，未返回具体明细。", "LinkML validation failed without detailed issue entries.") }}
      </p>
    </div>

    <div class="f-chip-row">
      <button type="button" class="f-chip" :aria-pressed="subView === 'schema'" @click="subView = 'schema'">
        {{ pick("LinkML 定义 (.linkml.yaml)", "LinkML Schema") }}
      </button>
      <button type="button" class="f-chip" :aria-pressed="subView === 'instances'" @click="subView = 'instances'">
        {{ pick(`数据示例列表 (${model.data_instances?.length ?? 0})`, `Data Instances (${model.data_instances?.length ?? 0})`) }}
      </button>
      <button type="button" class="f-chip" :aria-pressed="subView === 'data-yaml'" @click="subView = 'data-yaml'">
        {{ pick("数据实例 YAML (.data.yaml)", "Data YAML") }}
      </button>
    </div>

    <pre v-if="subView === 'schema'" class="f-yaml-code"><code>{{ model.yaml_text }}</code></pre>

    <FluentDataList
      v-else-if="subView === 'instances'"
      :items="model.data_instances || []"
      :columns="instanceColumns"
      row-key="id"
      :aria-label="pick('LinkML 数据示例列表', 'LinkML data instances list')"
    >
      <template #cell-entity="{ item }">
        <div class="f-inst-name">{{ item.name }}</div>
        <code class="f-inst-id">{{ item.id }}</code>
      </template>
      <template #cell-type="{ item }">
        <FluentBadge tone="brand">{{ item.type }}</FluentBadge>
      </template>
      <template #cell-slots="{ item }">
        <div v-if="extractSlots(item).length" class="f-slot-inline">
          <span v-for="[k, v] in extractSlots(item)" :key="k" class="f-slot-pair">
            <span class="f-slot-k">{{ k }}:</span>
            <strong>{{ v }}</strong>
          </span>
        </div>
        <span v-else class="f-muted">{{ formatPropertyValue(item.summary) }}</span>
      </template>
      <template #empty>
        <FluentEmptyState :title="pick('暂无数据实例', 'No data instances')" />
      </template>
    </FluentDataList>

    <pre v-else class="f-yaml-code"><code>{{ model.data_yaml_text }}</code></pre>
  </div>
</template>

<style scoped>
.f-linkml-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-linkml-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}

.f-linkml-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-linkml-stats {
  margin-top: 5px;
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-linkml-stats strong {
  color: var(--color-neutral-foreground-1);
}

.f-linkml-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-linkml-issues {
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-status-warning-bg);
}

.f-issues-head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.f-issues-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: var(--font-size-200);
}

.f-issue-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-issue-path {
  font-size: var(--font-size-100);
}

.f-yaml-code {
  max-height: 520px;
  overflow: auto;
  font-size: var(--font-size-mono);
  line-height: 1.55;
}

.f-inst-name {
  font-weight: var(--font-weight-semibold);
}

.f-inst-id {
  font-size: var(--font-size-100);
}

.f-slot-inline {
  display: flex;
  flex-wrap: wrap;
  gap: 5px 14px;
  font-size: var(--font-size-200);
}

.f-slot-pair {
  display: inline-flex;
  gap: 4px;
  overflow-wrap: anywhere;
}

.f-slot-k,
.f-muted {
  color: var(--color-neutral-foreground-3);
  font-size: var(--font-size-200);
}
</style>
