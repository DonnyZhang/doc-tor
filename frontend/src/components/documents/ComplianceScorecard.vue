<script setup lang="ts">
import { computed, watch } from "vue";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { ComplianceReport, ConstraintCheckResult } from "@/types/api";

const props = withDefaults(
  defineProps<{
    report: ComplianceReport;
    notifyAlerts?: boolean;
  }>(),
  {
    notifyAlerts: true,
  },
);

const { pick } = useI18n();
const toast = useToast();

const gradeTone = computed<BadgeTone>(() => {
  if (props.report.grade === "N/A") return "neutral";
  if (props.report.score >= 85) return "success";
  if (props.report.score >= 65) return "warning";
  return "danger";
});

const columns = computed<DataListColumn[]>(() => [
  { key: "status", label: pick("状态", "Status"), width: "74px", nowrap: true },
  { key: "metric", label: pick("指标 / 实体", "Metric / Entity"), width: "minmax(150px, 1.35fr)" },
  { key: "threshold", label: pick("红线", "Rule"), width: "112px", nowrap: true },
  { key: "actual", label: pick("实测值", "Actual"), width: "84px", align: "right", nowrap: true },
  { key: "margin", label: pick("安全垫", "Margin"), width: "90px", align: "right", nowrap: true },
  { key: "message", label: pick("说明", "Details"), width: "minmax(180px, 1.6fr)" },
]);

function statusTone(status: string): BadgeTone {
  if (status === "pass") return "success";
  if (status === "breach") return "danger";
  if (status === "warning") return "warning";
  return "neutral";
}

function marginClass(chk: ConstraintCheckResult): string {
  if (chk.status === "breach") return "is-danger";
  if (chk.status === "warning") return "is-warning";
  return chk.margin_display ? "is-success" : "";
}

function surfaceAlertsAsToasts() {
  const alerts = props.report.alerts ?? [];
  if (!alerts.length) {
    toast.success(pick("当前评估无合规红线预警", "No compliance red-line alerts."));
    return;
  }
  alerts.slice(0, 4).forEach((al) => {
    const severity = al.level === "critical" ? "error" : "warning";
    const prefix = al.entity ? `${al.entity}.${al.property ?? ""}` : pick("合规预警", "Alert");
    toast.push(al.message, { severity, title: prefix });
  });
}

watch(
  () => props.report,
  (rep) => {
    if (props.notifyAlerts && rep?.alerts?.length) {
      surfaceAlertsAsToasts();
    }
  },
  { immediate: true },
);
</script>

<template>
  <div class="f-scorecard">
    <div class="f-score-hero">
      <div class="f-score-ring" :class="`is-${gradeTone}`">
        <span class="f-score-grade">{{ report.grade }}</span>
      </div>
      <div class="f-score-meta">
        <div class="f-score-headline">
          {{ pick("综合合规得分", "Compliance Score") }}：
          <span class="f-num">{{ Number(report.score ?? 0).toFixed(1) }}</span> / 100
        </div>
        <div class="f-score-sub">
          {{ report.title || pick("约束合规与安全垫评估", "Constraint compliance & safety margins") }}
        </div>
      </div>
      <div class="f-score-stats">
        <FluentBadge tone="success">{{ pick("通过", "Pass") }} {{ report.counts?.pass ?? 0 }}</FluentBadge>
        <FluentBadge :tone="(report.counts?.warning ?? 0) > 0 ? 'warning' : 'neutral'">
          {{ pick("预警", "Warn") }} {{ report.counts?.warning ?? 0 }}
        </FluentBadge>
        <FluentBadge :tone="(report.counts?.breach ?? 0) > 0 ? 'danger' : 'neutral'">
          {{ pick("违约", "Breach") }} {{ report.counts?.breach ?? 0 }}
        </FluentBadge>
        <FluentBadge tone="neutral">{{ pick("缺失", "Missing") }} {{ report.counts?.missing ?? 0 }}</FluentBadge>
        <FluentButton
          v-if="report.alerts?.length"
          size="sm"
          appearance="subtle"
          @click="surfaceAlertsAsToasts"
        >
          {{ pick(`通知预警 (${report.alerts.length})`, `Alerts (${report.alerts.length})`) }}
        </FluentButton>
      </div>
    </div>

    <FluentDataList
      :items="report.checks || []"
      :columns="columns"
      :row-key="(c, i) => c.constraint_id || `${c.target_entity}-${c.target_property}-${i}`"
      :aria-label="pick('约束校验数据列表', 'Compliance checks data list')"
    >
      <template #cell-status="{ item }">
        <FluentBadge :tone="statusTone(item.status)">{{ item.status }}</FluentBadge>
      </template>

      <template #cell-metric="{ item }">
        <div class="f-cell-primary">{{ item.matched_property || item.target_property || item.constraint_name || "-" }}</div>
        <div class="f-cell-secondary">{{ item.matched_entity || item.target_entity || "-" }}</div>
      </template>

      <template #cell-threshold="{ item }">
        <code class="f-num">{{ item.operator }} {{ item.expected_value || "-" }}</code>
      </template>

      <template #cell-actual="{ item }">
        <span class="f-num f-actual-val">{{ item.actual_value || "-" }}</span>
      </template>

      <template #cell-margin="{ item }">
        <span class="f-num f-margin-val" :class="marginClass(item)">
          {{ item.margin_display || "-" }}
        </span>
      </template>

      <template #cell-message="{ item }">
        <span class="f-cell-note">{{ item.explanation || "-" }}</span>
      </template>

      <template #empty>
        <FluentEmptyState
          :title="pick('暂无可评估的数值约束', 'No numeric constraints to evaluate')"
          :description="pick('上传包含合规指标与红线条款的文档后将自动生成安全垫评估。', 'Ingest documents with thresholds to compute safety margins.')"
        />
      </template>
    </FluentDataList>
  </div>
</template>

<style scoped>
.f-scorecard {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

/* Flat tonal summary strip — zero outer card border or shadow */
.f-score-hero {
  display: flex;
  align-items: center;
  gap: var(--space-l);
  flex-wrap: wrap;
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}

.f-score-ring {
  width: 52px;
  height: 52px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  border: 2.5px solid var(--color-neutral-stroke-1);
  background: var(--color-neutral-background-1);
  flex-shrink: 0;
}

.f-score-ring.is-success {
  border-color: var(--color-status-success-fg);
  background: var(--color-status-success-bg);
  color: var(--color-status-success-fg);
}

.f-score-ring.is-warning {
  border-color: var(--color-status-warning-fg);
  background: var(--color-status-warning-bg);
  color: var(--color-status-warning-fg);
}

.f-score-ring.is-danger {
  border-color: var(--color-status-danger-fg);
  background: var(--color-status-danger-bg);
  color: var(--color-status-danger-fg);
}

.f-score-grade {
  font-size: var(--font-size-500);
  font-weight: var(--font-weight-bold);
}

.f-score-meta {
  flex: 1;
  min-width: 180px;
}

.f-score-headline {
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
}

.f-score-sub {
  margin-top: 2px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-score-stats {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-cell-primary {
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
}

.f-cell-secondary {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-actual-val {
  font-weight: var(--font-weight-semibold);
}

.f-margin-val {
  font-weight: var(--font-weight-bold);
}

.f-margin-val.is-success {
  color: var(--color-status-success-fg);
}

.f-margin-val.is-warning {
  color: var(--color-status-warning-fg);
}

.f-margin-val.is-danger {
  color: var(--color-status-danger-fg);
}

.f-cell-note {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  line-height: 1.45;
}
</style>
