<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { DocumentItem, OntologyDiffReport, PropertyDelta } from "@/types/api";

const props = defineProps<{
  documents: readonly DocumentItem[];
}>();

const { pick } = useI18n();
const toast = useToast();

const baseDocId = ref("");
const targetDocId = ref("");
const report = ref<OntologyDiffReport | null>(null);

watch(
  () => props.documents,
  (docs) => {
    const validIds = new Set(docs.map((d) => d.id));
    if (baseDocId.value && !validIds.has(baseDocId.value)) {
      baseDocId.value = "";
    }
    if (targetDocId.value && !validIds.has(targetDocId.value)) {
      targetDocId.value = "";
    }
    if (docs.length >= 2) {
      if (!targetDocId.value) {
        targetDocId.value = docs.find((d) => d.id !== baseDocId.value)?.id ?? docs[0].id;
      }
      if (!baseDocId.value) {
        baseDocId.value =
          [...docs].reverse().find((d) => d.id !== targetDocId.value)?.id ??
          docs[docs.length - 1].id;
      }
    } else {
      report.value = null;
    }
    if (
      report.value &&
      (!validIds.has(report.value.base_document_id) ||
        !validIds.has(report.value.target_document_id))
    ) {
      report.value = null;
    }
  },
  { immediate: true },
);

function replayTrendAlerts(rep: OntologyDiffReport | null) {
  const alerts = rep?.trend_alerts ?? [];
  if (!alerts.length) {
    toast.success(pick("本次跨期对比未发现风险预警", "No downward risk alerts detected."));
    return;
  }
  alerts.slice(0, 4).forEach((al) => {
    toast.warning(al.message, pick("跨期趋势预警", "Cross-Period Risk Alert"));
  });
}

const runDiffAction = useAsyncAction(async () => {
  if (!baseDocId.value || !targetDocId.value || baseDocId.value === targetDocId.value) {
    toast.warning(pick("请选择两篇不同的文档进行跨期对比", "Select two different documents."));
    return null;
  }
  const res = await ontologyApi.diffDocuments(baseDocId.value, targetDocId.value);
  report.value = res;
  if (res.trend_alerts?.length) {
    replayTrendAlerts(res);
  } else {
    toast.success(
      pick(
        `跨期对比完成：检测到 ${res.summary?.properties_changed ?? 0} 项属性变更`,
        `Diff completed: ${res.summary?.properties_changed ?? 0} property changes`,
      ),
    );
  }
  return res;
});

const propColumns = computed<DataListColumn[]>(() => [
  { key: "change", label: pick("变更", "Change"), width: "82px", nowrap: true },
  { key: "entity", label: pick("实体 / 属性", "Entity / Property"), width: "minmax(160px, 1.4fr)" },
  { key: "base", label: pick("基期值", "Baseline"), width: "minmax(120px, 1fr)" },
  { key: "target", label: pick("当期值", "Target"), width: "minmax(120px, 1fr)" },
  { key: "delta", label: pick("变动 / 趋势", "Delta / Trend"), width: "130px", align: "right", nowrap: true },
]);

const linkColumns = computed<DataListColumn[]>(() => [
  { key: "change", label: pick("类型", "Type"), width: "110px", nowrap: true },
  { key: "relation", label: pick("实体关系 Link", "Relation Link"), width: "minmax(220px, 2fr)" },
  { key: "status", label: pick("状态变更", "Status"), width: "160px", align: "right", nowrap: true },
]);

const ruleColumns = computed<DataListColumn[]>(() => [
  { key: "change", label: pick("类型", "Type"), width: "96px", nowrap: true },
  { key: "rule", label: pick("业务规则与内容", "Rule & Summary"), width: "minmax(220px, 2fr)" },
  { key: "modality", label: pick("模态", "Modality"), width: "110px", align: "right", nowrap: true },
]);

const constraintColumns = computed<DataListColumn[]>(() => [
  { key: "change", label: pick("类型", "Type"), width: "96px", nowrap: true },
  { key: "target", label: pick("约束指标", "Constraint"), width: "minmax(180px, 1.5fr)" },
  { key: "transition", label: pick("红线阈值变化", "Threshold Shift"), width: "180px", align: "right", nowrap: true },
]);

function changeTone(t: string): BadgeTone {
  if (t === "added") return "success";
  if (t === "removed") return "danger";
  if (t === "status_changed" || t === "modified") return "warning";
  return "brand";
}

function ruleModalityTone(modality?: string): BadgeTone {
  if (modality === "must_not" || modality === "FORBIDDEN") return "danger";
  return "brand";
}

function deltaToneClass(d: PropertyDelta): string {
  if (d.alert) return "is-danger";
  if (d.trend === "up") return "is-success";
  if (d.trend === "down") return "is-warning";
  return "";
}
</script>

<template>
  <div class="f-diff-panel">
    <FluentEmptyState
      v-if="documents.length < 2"
      :title="pick('至少需要 2 篇文档才能跨期对比', 'Need at least 2 documents to compare')"
      :description="pick('上传两期财报或不同版本规范后，即可自动识别指标变动、红线收紧与状态跃迁。', 'Ingest two periods or revisions to detect KPI deltas and state transitions.')"
    />

    <template v-else>
      <!-- Flat command bar directly on canvas — zero outer box -->
      <div class="f-diff-picker">
        <label class="f-field f-diff-field">
          <span class="f-label">{{ pick("基期文档（旧）", "Baseline (Older)") }}</span>
          <select v-model="baseDocId" class="f-select">
            <option v-for="doc in documents" :key="doc.id" :value="doc.id">
              {{ doc.title }} ({{ doc.format }})
            </option>
          </select>
        </label>

        <label class="f-field f-diff-field">
          <span class="f-label">{{ pick("当期文档（新）", "Target (Newer)") }}</span>
          <select v-model="targetDocId" class="f-select">
            <option v-for="doc in documents" :key="doc.id" :value="doc.id">
              {{ doc.title }} ({{ doc.format }})
            </option>
          </select>
        </label>

        <FluentButton
          appearance="primary"
          :loading="runDiffAction.loading.value"
          @click="runDiffAction.run()"
        >
          {{ pick("开始跨期对比", "Run Diff") }}
        </FluentButton>
      </div>

      <template v-if="report">
        <!-- Subtle borderless tonal summary strip -->
        <div class="f-diff-summary">
          <div class="f-diff-summary-head">
            <div class="f-diff-title">
              {{ report.base_title }} → {{ report.target_title }}
            </div>
            <div class="f-diff-sub">
              {{ pick("内存隔离单文档快照对比，不污染数据库实体属性", "Isolated per-document snapshot comparison") }}
            </div>
          </div>
          <div class="f-diff-pills">
            <FluentBadge tone="brand">
              {{ pick("属性变更", "Props") }} {{ report.summary?.properties_changed ?? 0 }}
            </FluentBadge>
            <FluentBadge tone="info">
              {{ pick("状态跃迁", "Links") }} {{ report.summary?.links_status_changed ?? 0 }}
            </FluentBadge>
            <FluentBadge tone="neutral">
              {{ pick("规则", "Rules") }} +{{ report.summary?.rules_added ?? 0 }}/-{{ report.summary?.rules_removed ?? 0 }}
            </FluentBadge>
            <FluentBadge :tone="(report.summary?.constraints_modified ?? 0) > 0 ? 'warning' : 'neutral'">
              {{ pick("约束调整", "Constraints") }} {{ report.summary?.constraints_modified ?? 0 }}
            </FluentBadge>
            <FluentButton
              v-if="report.trend_alerts?.length"
              size="sm"
              appearance="danger"
              @click="replayTrendAlerts(report)"
            >
              {{ pick(`弹出 ${report.trend_alerts.length} 条预警`, `Show ${report.trend_alerts.length} Alerts`) }}
            </FluentButton>
          </div>
        </div>

        <section class="f-diff-section">
          <h3 class="f-section-title">
            {{ pick("实体属性跨期变动", "Property Deltas") }} ({{ report.property_deltas.length }})
          </h3>
          <FluentDataList
            :items="report.property_deltas"
            :columns="propColumns"
            :row-key="(d, i) => `${d.entity_name}-${d.property_key}-${i}`"
            :aria-label="pick('跨期属性差异数据列表', 'Property deltas data list')"
          >
            <template #cell-change="{ item }">
              <FluentBadge :tone="changeTone(item.change_type)">{{ item.change_type }}</FluentBadge>
            </template>
            <template #cell-entity="{ item }">
              <div class="f-cell-primary">{{ item.property_key }}</div>
              <div class="f-cell-secondary">{{ item.entity_name }}</div>
            </template>
            <template #cell-base="{ item }">
              <span class="f-val-text">{{ item.base_value || "-" }}</span>
            </template>
            <template #cell-target="{ item }">
              <span class="f-val-text">{{ item.target_value || "-" }}</span>
            </template>
            <template #cell-delta="{ item }">
              <div class="f-delta-cell" :class="deltaToneClass(item)">
                <span class="f-num">{{ item.delta_display || "-" }}</span>
                <span v-if="item.pct_change !== null && item.pct_change !== undefined" class="f-delta-pct f-num">
                  ({{ item.pct_change >= 0 ? "+" : "" }}{{ item.pct_change }}%)
                </span>
              </div>
            </template>
            <template #empty>
              <FluentEmptyState :title="pick('两期文档属性无差异', 'No property differences')" />
            </template>
          </FluentDataList>
        </section>

        <section v-if="report.link_changes.length" class="f-diff-section">
          <h3 class="f-section-title">
            {{ pick("Link 状态跃迁与关系变动", "Link State Changes") }} ({{ report.link_changes.length }})
          </h3>
          <FluentDataList
            :items="report.link_changes"
            :columns="linkColumns"
            :row-key="(l, i) => `${l.source}-${l.relation_type}-${l.target}-${i}`"
            dense
          >
            <template #cell-change="{ item }">
              <FluentBadge :tone="changeTone(item.change_type)">{{ item.change_type }}</FluentBadge>
            </template>
            <template #cell-relation="{ item }">
              <div>
                <strong>{{ item.source }}</strong>
                <code class="f-rel-code">{{ item.relation_type }}</code>
                <strong>{{ item.target }}</strong>
              </div>
              <div
                v-if="(item.base_condition || item.target_condition) && item.base_condition !== item.target_condition"
                class="f-cell-secondary"
              >
                {{ pick("条件", "Condition") }}: {{ item.base_condition || pick("无", "none") }} → {{ item.target_condition || pick("无", "none") }}
              </div>
              <div v-else-if="item.target_condition || item.base_condition" class="f-cell-secondary">
                IF ({{ item.target_condition || item.base_condition }})
              </div>
            </template>
            <template #cell-status="{ item }">
              <span v-if="item.change_type === 'status_changed'" class="f-num">
                {{ item.base_status }} → <strong>{{ item.target_status }}</strong>
              </span>
              <FluentBadge v-else tone="neutral">{{ item.target_status || item.base_status || "active" }}</FluentBadge>
            </template>
          </FluentDataList>
        </section>

        <section v-if="report.rule_changes?.length" class="f-diff-section">
          <h3 class="f-section-title">
            {{ pick("业务规则变更", "Rule Changes") }} ({{ report.rule_changes.length }})
          </h3>
          <FluentDataList
            :items="report.rule_changes"
            :columns="ruleColumns"
            :row-key="(r, i) => `${r.change_type}-${r.name}-${i}`"
            :aria-label="pick('业务规则变更列表', 'Rule changes data list')"
            dense
          >
            <template #cell-change="{ item }">
              <FluentBadge :tone="changeTone(item.change_type)">{{ item.change_type }}</FluentBadge>
            </template>
            <template #cell-rule="{ item }">
              <div class="f-cell-primary">{{ item.name }}</div>
              <div class="f-cell-secondary">
                <template v-if="item.base_summary && item.target_summary && item.base_summary !== item.target_summary">
                  {{ item.base_summary }} → {{ item.target_summary }}
                </template>
                <template v-else>
                  {{ item.target_summary || item.base_summary || "-" }}
                </template>
              </div>
            </template>
            <template #cell-modality="{ item }">
              <FluentBadge v-if="item.modality" :tone="ruleModalityTone(item.modality)">
                {{ item.modality }}
              </FluentBadge>
              <span v-else class="f-cell-secondary">{{ item.rule_type || "-" }}</span>
            </template>
          </FluentDataList>
        </section>

        <section v-if="report.constraint_changes.length" class="f-diff-section">
          <h3 class="f-section-title">
            {{ pick("监管与约束红线变化", "Constraint Threshold Changes") }} ({{ report.constraint_changes.length }})
          </h3>
          <FluentDataList
            :items="report.constraint_changes"
            :columns="constraintColumns"
            :row-key="(c, i) => `${c.entity}-${c.property_name}-${i}`"
            dense
          >
            <template #cell-change="{ item }">
              <FluentBadge :tone="changeTone(item.change_type)">{{ item.change_type }}</FluentBadge>
            </template>
            <template #cell-target="{ item }">
              <div class="f-cell-primary">{{ item.property_name }} <code>{{ item.operator }}</code></div>
              <div class="f-cell-secondary">{{ item.entity }}</div>
            </template>
            <template #cell-transition="{ item }">
              <code class="f-num">{{ item.base_value || "-" }} → {{ item.target_value || "-" }}</code>
            </template>
          </FluentDataList>
        </section>
      </template>

      <FluentEmptyState
        v-else
        :title="pick('准备就绪', 'Ready to compare')"
        :description="pick('选择基期与当期文档，点击「开始跨期对比」自动生成属性变动列表与风险 Toast 预警。', 'Pick baseline and target documents, then click Run Diff.')"
      />
    </template>
  </div>
</template>

<style scoped>
.f-diff-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-xl);
}

.f-diff-picker {
  display: flex;
  align-items: flex-end;
  gap: var(--space-m);
  flex-wrap: wrap;
  padding-bottom: var(--space-l);
  border-bottom: 1px solid var(--color-neutral-stroke-3);
}

.f-diff-field {
  flex: 1 1 240px;
}

.f-diff-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-l);
  flex-wrap: wrap;
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}

.f-diff-title {
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
}

.f-diff-sub {
  margin-top: 2px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-diff-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-diff-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-section-title {
  margin: 0;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-cell-primary {
  font-weight: var(--font-weight-semibold);
}

.f-cell-secondary {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-val-text {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}

.f-delta-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  font-weight: var(--font-weight-bold);
}

.f-delta-pct {
  font-size: var(--font-size-100);
  font-weight: var(--font-weight-medium);
}

.f-delta-cell.is-success {
  color: var(--color-status-success-fg);
}

.f-delta-cell.is-warning {
  color: var(--color-status-warning-fg);
}

.f-delta-cell.is-danger {
  color: var(--color-status-danger-fg);
}

.f-rel-code {
  margin-inline: 6px;
}
</style>
