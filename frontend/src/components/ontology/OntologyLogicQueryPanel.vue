<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import ComplianceScorecard from "@/components/documents/ComplianceScorecard.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import type {
  ComplianceReport,
  ConstraintQueryRecord,
  PagedOntologyResponse,
  RuleQueryRecord,
} from "@/types/api";

const props = defineProps<{
  activeDomain: string;
}>();

const { pick } = useI18n();

const mode = ref<"constraints" | "rules" | "scorecard">("constraints");
const evalStatusFilter = ref("");
const modalityFilter = ref("");
const keyword = ref("");
const rulesRes = ref<PagedOntologyResponse<RuleQueryRecord> | null>(null);
const constraintsRes = ref<PagedOntologyResponse<ConstraintQueryRecord> | null>(null);
const complianceReport = ref<ComplianceReport | null>(null);

const loadAction = useAsyncAction(async () => {
  if (mode.value === "scorecard") {
    complianceReport.value = await ontologyApi.evaluateGlobal();
    return;
  }
  if (mode.value === "rules") {
    rulesRes.value = await ontologyApi.queryRules({
      domain: props.activeDomain || undefined,
      modalities: modalityFilter.value ? [modalityFilter.value] : undefined,
      query: keyword.value.trim() || undefined,
      page_size: 80,
    });
    return;
  }
  constraintsRes.value = await ontologyApi.queryConstraints({
    domain: props.activeDomain || undefined,
    evaluation_statuses: evalStatusFilter.value ? [evalStatusFilter.value] : undefined,
    query: keyword.value.trim() || undefined,
    page_size: 80,
  });
});

watch(
  () => [props.activeDomain, mode.value],
  () => loadAction.run(),
);

function evalTone(status?: string): "success" | "warning" | "danger" | "neutral" {
  const s = (status || "").toLowerCase();
  if (s === "pass") return "success";
  if (s === "warning") return "warning";
  if (s === "breach") return "danger";
  return "neutral";
}

const constraintColumns = computed<DataListColumn[]>(() => [
  { key: "target", label: pick("目标对象与约束表达式", "Constraint Expression"), width: "minmax(220px, 1.8fr)" },
  { key: "eval", label: pick("实时合规评估", "Live Evaluation"), width: "160px", nowrap: true },
  { key: "source", label: pick("来源文档", "Source"), width: "minmax(150px, 1fr)" },
]);

const ruleColumns = computed<DataListColumn[]>(() => [
  { key: "rule", label: pick("规则名称与条件/动作", "Rule & Condition/Action"), width: "minmax(260px, 2fr)" },
  { key: "modality", label: pick("模态", "Modality"), width: "110px", nowrap: true },
  { key: "source", label: pick("来源文档", "Source"), width: "minmax(150px, 1fr)" },
]);

onMounted(() => {
  loadAction.run();
});
</script>

<template>
  <div class="f-logic-panel">
    <div class="f-mode-bar">
      <div class="f-seg-group" role="group" :aria-label="pick('逻辑视图切换', 'Logic query mode')">
        <FluentButton
          type="button"
          size="sm"
          :appearance="mode === 'constraints' ? 'primary' : 'subtle'"
          @click="mode = 'constraints'"
        >
          {{ pick("约束与实时核验", "Constraints") }}
        </FluentButton>
        <FluentButton
          type="button"
          size="sm"
          :appearance="mode === 'rules' ? 'primary' : 'subtle'"
          @click="mode = 'rules'"
        >
          {{ pick("业务规则", "Rules") }}
        </FluentButton>
        <FluentButton
          type="button"
          size="sm"
          :appearance="mode === 'scorecard' ? 'primary' : 'subtle'"
          @click="mode = 'scorecard'"
        >
          {{ pick("合规记分卡", "Scorecard") }}
        </FluentButton>
      </div>

      <search v-if="mode !== 'scorecard'" class="f-logic-search">
        <form class="f-logic-form" @submit.prevent="loadAction.run()">
          <select
            v-if="mode === 'constraints'"
            v-model="evalStatusFilter"
            aria-label="Evaluation status"
            class="f-select f-select-sm"
          >
            <option value="">{{ pick("全部评估状态", "All Eval States") }}</option>
            <option value="breach">breach</option>
            <option value="warning">warning</option>
            <option value="pass">pass</option>
            <option value="missing">missing</option>
          </select>
          <select
            v-else
            v-model="modalityFilter"
            aria-label="Rule modality"
            class="f-select f-select-sm"
          >
            <option value="">{{ pick("全部规则模态", "All Modalities") }}</option>
            <option value="must">MUST</option>
            <option value="should">SHOULD</option>
            <option value="if_then">IF_THEN</option>
            <option value="must_not">FORBIDDEN</option>
            <option value="may">MAY</option>
          </select>
          <input
            v-model="keyword"
            type="search"
            class="f-input f-input-sm"
            aria-label="Filter logic keyword"
            :placeholder="pick('关键词筛选...', 'Keyword...')"
          />
          <FluentButton type="submit" size="sm" :loading="loadAction.loading.value">
            {{ pick("查询", "Filter") }}
          </FluentButton>
        </form>
      </search>
    </div>

    <template v-if="mode === 'scorecard'">
      <ComplianceScorecard v-if="complianceReport" :report="complianceReport" />
      <FluentEmptyState v-else :title="pick('正在计算全库合规打分卡...', 'Evaluating scorecard...')" />
    </template>

    <template v-else-if="mode === 'constraints'">
      <div class="f-sub" role="status" aria-live="polite">
        {{ pick("命中约束", "Matched constraints") }}: <strong>{{ constraintsRes?.total_count ?? 0 }}</strong>
        <template v-for="(cnt, st) in constraintsRes?.evaluation_counts ?? {}" :key="st">
          · <FluentBadge :tone="evalTone(String(st))">{{ st }} {{ cnt }}</FluentBadge>
        </template>
      </div>
      <FluentDataList :items="constraintsRes?.data ?? []" :columns="constraintColumns">
        <template #cell-target="{ item }">
          <div class="f-title">{{ item.target_entity }}.{{ item.target_property }} {{ item.operator }} {{ item.value }}</div>
          <div class="f-sub">{{ item.evidence_excerpt || item.expression || "-" }}</div>
        </template>
        <template #cell-eval="{ item }">
          <FluentBadge :tone="evalTone(item.evaluation_status)">
            {{ (item.evaluation_status || "missing").toUpperCase() }}
          </FluentBadge>
          <div v-if="item.evaluation?.actual_value" class="f-sub">
            {{ pick("实测", "Actual") }}: {{ item.evaluation.actual_value }}
          </div>
        </template>
        <template #cell-source="{ item }">
          <div class="f-sub">{{ item.document_title || "-" }}</div>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('暂无匹配约束', 'No matching constraints')" />
        </template>
      </FluentDataList>
    </template>

    <template v-else>
      <div class="f-sub" role="status" aria-live="polite">
        {{ pick("命中规则", "Matched rules") }}: <strong>{{ rulesRes?.total_count ?? 0 }}</strong>
      </div>
      <FluentDataList :items="rulesRes?.data ?? []" :columns="ruleColumns">
        <template #cell-rule="{ item }">
          <div class="f-title">{{ item.name }}</div>
          <div class="f-sub">
            <span v-if="item.condition">IF {{ item.condition }} → </span>{{ item.action || item.evidence_excerpt }}
          </div>
        </template>
        <template #cell-modality="{ item }">
          <FluentBadge tone="brand">{{ (item.modality || "must").toUpperCase() }}</FluentBadge>
        </template>
        <template #cell-source="{ item }">
          <div class="f-sub">{{ item.document_title || "-" }}</div>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('暂无匹配规则', 'No matching rules')" />
        </template>
      </FluentDataList>
    </template>
  </div>
</template>

<style scoped>
.f-logic-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-mode-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-seg-group,
.f-logic-form {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-select-sm {
  min-inline-size: 130px;
}

.f-input-sm {
  min-inline-size: 160px;
}

.f-title {
  font-weight: var(--font-weight-semibold);
}

.f-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
