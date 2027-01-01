<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import ComplianceScorecard from "@/components/documents/ComplianceScorecard.vue";
import OntologyPagerBar from "@/components/ontology/OntologyPagerBar.vue";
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
  refreshKey?: number;
}>();

const { pick } = useI18n();

const PAGE_SIZE = 50;

const mode = ref<"constraints" | "rules" | "scorecard">("constraints");
const evalStatusFilter = ref("");
const modalityFilter = ref("");
const keyword = ref("");

const rulesRes = ref<PagedOntologyResponse<RuleQueryRecord> | null>(null);
const constraintsRes = ref<PagedOntologyResponse<ConstraintQueryRecord> | null>(null);
const complianceReport = ref<ComplianceReport | null>(null);

const currentPageToken = ref<string | null>(null);
const tokenHistory = ref<Array<string | null>>([]);
const loadError = ref<string | null>(null);
let reqSeq = 0;

function clearPagination() {
  currentPageToken.value = null;
  tokenHistory.value = [];
}

type PageTransition = "fresh" | "next" | "prev" | "refresh";

const loadAction = useAsyncAction(
  async (targetToken: string | null = null, transition: PageTransition = "fresh") => {
    const seq = ++reqSeq;
    const currentMode = mode.value;
    loadError.value = null;

    try {
      if (currentMode === "scorecard") {
        const report = await ontologyApi.evaluateGlobal(props.activeDomain || undefined);
        if (seq !== reqSeq || mode.value !== "scorecard") return;
        complianceReport.value = report;
        return;
      }

      if (currentMode === "rules") {
        const res = await ontologyApi.queryRules({
          domain: props.activeDomain || undefined,
          modalities: modalityFilter.value ? [modalityFilter.value] : undefined,
          query: keyword.value.trim() || undefined,
          page_size: PAGE_SIZE,
          page_token: targetToken || undefined,
        });
        if (seq !== reqSeq || mode.value !== "rules") return;
        rulesRes.value = res;
      } else {
        const res = await ontologyApi.queryConstraints({
          domain: props.activeDomain || undefined,
          evaluation_statuses: evalStatusFilter.value ? [evalStatusFilter.value] : undefined,
          query: keyword.value.trim() || undefined,
          page_size: PAGE_SIZE,
          page_token: targetToken || undefined,
        });
        if (seq !== reqSeq || mode.value !== "constraints") return;
        constraintsRes.value = res;
      }

      if (transition === "fresh") {
        tokenHistory.value = [];
        currentPageToken.value = null;
      } else if (transition === "next") {
        tokenHistory.value = [...tokenHistory.value, currentPageToken.value];
        currentPageToken.value = targetToken;
      } else if (transition === "prev") {
        tokenHistory.value = tokenHistory.value.slice(0, -1);
        currentPageToken.value = targetToken;
      }
    } catch (err) {
      if (seq === reqSeq) {
        loadError.value = err instanceof Error ? err.message : String(err);
      }
      throw err;
    }
  },
);

function submitFresh() {
  clearPagination();
  loadAction.run(null, "fresh");
}

function goNextPage() {
  const activeRes = mode.value === "rules" ? rulesRes.value : constraintsRes.value;
  const nextTok = activeRes?.next_page_token ?? null;
  if (!nextTok) return;
  loadAction.run(nextTok, "next");
}

function goPrevPage() {
  if (!tokenHistory.value.length) return;
  const prevTok = tokenHistory.value[tokenHistory.value.length - 1] ?? null;
  loadAction.run(prevTok, "prev");
}

watch([evalStatusFilter, modalityFilter, keyword], () => {
  clearPagination();
});

watch(
  () => [props.activeDomain, mode.value] as const,
  () => {
    clearPagination();
    if (mode.value === "scorecard") {
      complianceReport.value = null;
    }
    loadAction.run(null, "fresh");
  },
);

watch(
  () => props.refreshKey,
  (val, oldVal) => {
    if (val && val !== oldVal) {
      loadAction.run(currentPageToken.value, "refresh");
    }
  },
);

function evalTone(status?: string): "success" | "warning" | "danger" | "info" | "neutral" {
  const s = (status || "").toLowerCase();
  if (s === "pass") return "success";
  if (s === "warning") return "warning";
  if (s === "breach") return "danger";
  if (s === "info") return "info";
  return "neutral";
}

function severityTone(severity?: string): "danger" | "warning" | "neutral" {
  const s = (severity || "").toLowerCase();
  if (s === "hard" || s === "critical") return "danger";
  if (s === "soft" || s === "warning") return "warning";
  return "neutral";
}

function formatConstraintTitle(item: ConstraintQueryRecord): string {
  const ent = (item.target_entity || "").trim();
  const prop = (item.target_property || "").trim();
  const op = (item.operator || "").trim();
  const val = (item.value || "").trim();
  if (ent && prop) {
    return `${ent}.${prop}${op ? ` ${op}` : ""}${val ? ` ${val}` : ""}`;
  }
  if (ent && (op || val)) {
    return `${ent}${op ? ` ${op}` : ""}${val ? ` ${val}` : ""}`;
  }
  if (item.name?.trim()) return item.name.trim();
  if (item.expression?.trim()) return item.expression.trim();
  return ent || item.id;
}

const constraintColumns = computed<DataListColumn[]>(() => [
  { key: "target", label: pick("目标对象与约束表达式", "Constraint Expression"), width: "minmax(220px, 1.8fr)" },
  { key: "eval", label: pick("实时合规评估", "Live Evaluation"), width: "180px", nowrap: true },
  { key: "source", label: pick("来源文档", "Source"), width: "minmax(140px, 1fr)" },
]);

const ruleColumns = computed<DataListColumn[]>(() => [
  { key: "rule", label: pick("规则名称与条件/动作", "Rule & Condition/Action"), width: "minmax(260px, 2fr)" },
  { key: "modality", label: pick("模态", "Modality"), width: "130px", nowrap: true },
  { key: "source", label: pick("来源文档", "Source"), width: "minmax(140px, 1fr)" },
]);

onMounted(() => {
  loadAction.run(null, "fresh");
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
        <form class="f-logic-form" @submit.prevent="submitFresh">
          <select
            v-if="mode === 'constraints'"
            v-model="evalStatusFilter"
            :aria-label="pick('评估状态筛选', 'Evaluation status')"
            class="f-select f-select-sm"
          >
            <option value="">{{ pick("全部评估状态", "All Eval States") }}</option>
            <option value="breach">breach</option>
            <option value="warning">warning</option>
            <option value="pass">pass</option>
            <option value="info">info</option>
            <option value="missing">missing</option>
          </select>
          <select
            v-else
            v-model="modalityFilter"
            :aria-label="pick('规则模态筛选', 'Rule modality')"
            class="f-select f-select-sm"
          >
            <option value="">{{ pick("全部规则模态", "All Modalities") }}</option>
            <option value="must">MUST</option>
            <option value="should">SHOULD</option>
            <option value="if_then">IF_THEN</option>
            <option value="must_not">FORBIDDEN</option>
            <option value="may">MAY</option>
            <option value="state_transition">STATE_TRANSITION</option>
          </select>
          <input
            v-model="keyword"
            type="search"
            enterkeyhint="search"
            class="f-input f-input-sm"
            :aria-label="pick('关键词筛选', 'Filter logic keyword')"
            :placeholder="pick('关键词筛选...', 'Keyword...')"
          />
          <FluentButton type="submit" size="sm" :loading="loadAction.loading.value">
            {{ pick("查询", "Filter") }}
          </FluentButton>
        </form>
      </search>
    </div>

    <template v-if="mode === 'scorecard'">
      <div v-if="activeDomain" class="f-scope-row">
        <FluentBadge tone="info">{{ pick("当前域打分卡", "Domain Scorecard") }}: {{ activeDomain }}</FluentBadge>
      </div>
      <ComplianceScorecard v-if="complianceReport" :report="complianceReport" />
      <FluentEmptyState
        v-else-if="loadError"
        :title="pick('合规记分卡计算失败', 'Failed to evaluate compliance scorecard')"
        :description="loadError"
      >
        <template #action>
          <FluentButton type="button" appearance="primary" @click="submitFresh">
            {{ pick("重试", "Retry") }}
          </FluentButton>
        </template>
      </FluentEmptyState>
      <FluentEmptyState v-else :title="pick('正在计算合规打分卡...', 'Evaluating compliance scorecard...')" />
    </template>

    <template v-else-if="mode === 'constraints'">
      <div class="f-status-bar" role="status" aria-live="polite">
        <div class="f-status-badges">
          <span>{{ pick("命中约束", "Matched constraints") }}: <strong>{{ constraintsRes?.total_count ?? 0 }}</strong></span>
          <FluentBadge
            v-for="(cnt, st) in constraintsRes?.evaluation_counts ?? {}"
            :key="st"
            :tone="evalTone(String(st))"
          >
            {{ st }} · {{ cnt }}
          </FluentBadge>
        </div>
        <OntologyPagerBar
          :offset="constraintsRes?.offset ?? 0"
          :count="constraintsRes?.data?.length ?? 0"
          :total-count="constraintsRes?.total_count ?? 0"
          :has-prev="tokenHistory.length > 0"
          :has-next="Boolean(constraintsRes?.next_page_token)"
          :loading="loadAction.loading.value"
          @first="submitFresh"
          @prev="goPrevPage"
          @next="goNextPage"
        />
      </div>

      <FluentEmptyState
        v-if="loadError && !(constraintsRes?.data?.length)"
        :title="pick('约束查询失败', 'Failed to query constraints')"
        :description="loadError"
      >
        <template #action>
          <FluentButton type="button" appearance="primary" @click="submitFresh">
            {{ pick("重试", "Retry") }}
          </FluentButton>
        </template>
      </FluentEmptyState>

      <FluentDataList v-else :items="constraintsRes?.data ?? []" :columns="constraintColumns">
        <template #cell-target="{ item }">
          <div class="f-title-row">
            <span class="f-title">{{ formatConstraintTitle(item) }}</span>
            <FluentBadge v-if="item.severity" :tone="severityTone(item.severity)">
              {{ item.severity.toUpperCase() }}
            </FluentBadge>
          </div>
          <div class="f-sub">{{ item.evidence_excerpt || item.expression || "-" }}</div>
        </template>
        <template #cell-eval="{ item }">
          <div class="f-eval-cell">
            <FluentBadge :tone="evalTone(item.evaluation_status)">
              {{ (item.evaluation_status || "missing").toUpperCase() }}
            </FluentBadge>
            <div v-if="item.evaluation?.actual_value" class="f-sub">
              {{ pick("实测", "Actual") }}: {{ item.evaluation.actual_value }}
            </div>
            <div v-if="item.evaluation?.margin_display" class="f-sub">
              {{ pick("裕度", "Margin") }}: {{ item.evaluation.margin_display }}
            </div>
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
      <div class="f-status-bar" role="status" aria-live="polite">
        <div class="f-status-badges">
          <span>{{ pick("命中规则", "Matched rules") }}: <strong>{{ rulesRes?.total_count ?? 0 }}</strong></span>
          <FluentBadge
            v-for="(cnt, mod) in rulesRes?.modality_counts ?? {}"
            :key="mod"
            :tone="String(mod).toLowerCase() === 'must_not' ? 'danger' : 'brand'"
          >
            {{ String(mod).toUpperCase() }} · {{ cnt }}
          </FluentBadge>
        </div>
        <OntologyPagerBar
          :offset="rulesRes?.offset ?? 0"
          :count="rulesRes?.data?.length ?? 0"
          :total-count="rulesRes?.total_count ?? 0"
          :has-prev="tokenHistory.length > 0"
          :has-next="Boolean(rulesRes?.next_page_token)"
          :loading="loadAction.loading.value"
          @first="submitFresh"
          @prev="goPrevPage"
          @next="goNextPage"
        />
      </div>

      <FluentEmptyState
        v-if="loadError && !(rulesRes?.data?.length)"
        :title="pick('业务规则查询失败', 'Failed to query rules')"
        :description="loadError"
      >
        <template #action>
          <FluentButton type="button" appearance="primary" @click="submitFresh">
            {{ pick("重试", "Retry") }}
          </FluentButton>
        </template>
      </FluentEmptyState>

      <FluentDataList v-else :items="rulesRes?.data ?? []" :columns="ruleColumns">
        <template #cell-rule="{ item }">
          <div class="f-title">{{ item.name }}</div>
          <div class="f-sub">
            <span v-if="item.condition">IF {{ item.condition }} → </span>{{ item.action || item.evidence_excerpt }}
          </div>
        </template>
        <template #cell-modality="{ item }">
          <FluentBadge :tone="(item.modality || '').toLowerCase() === 'must_not' ? 'danger' : 'brand'">
            {{ (item.modality || "must").toUpperCase() }}
          </FluentBadge>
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
  min-width: 0;
}

.f-mode-bar,
.f-status-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  min-width: 0;
}

.f-logic-search {
  max-width: 100%;
  min-width: 0;
}

.f-status-bar {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-status-badges,
.f-scope-row,
.f-title-row,
.f-seg-group,
.f-logic-form {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  max-width: 100%;
}

.f-eval-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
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

@media (max-width: 640px) {
  .f-logic-search,
  .f-logic-form {
    display: flex;
    width: 100%;
  }

  .f-select-sm,
  .f-input-sm {
    min-inline-size: 0;
    width: 100%;
    flex: 1 1 100%;
  }
}
</style>
