<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { ontologyApi, type ObjectQueryPayload } from "@/api/modules/ontology";
import OntologyPagerBar from "@/components/ontology/OntologyPagerBar.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type {
  LinkTypeView,
  ObjectSetPipelineResponse,
  ObjectSetStep,
  ObjectTypeView,
  OntologyObjectRecord,
  WhereFilterNode,
} from "@/types/api";
import { formatPropertyValue } from "@/utils/format";

const props = defineProps<{
  activeDomain: string;
  objectTypes: ObjectTypeView[];
  linkTypes: LinkTypeView[];
}>();

const emit = defineEmits<{
  (e: "select-object", obj: OntologyObjectRecord): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const uid = useId();
const PAGE_SIZE = 50;

type StepOp = "search_around" | "filter" | "union" | "intersect" | "subtract";

interface PipelineStepDraft {
  id: number;
  op: StepOp;
  linkType: string;
  linkStatus: string;
  direction: "both" | "outgoing" | "incoming";
  depth: number;
  targetObjectType: string;
  objectType: string;
  whereField: string;
  whereOp: string;
  whereValue: string;
  keyword: string;
  period: string;
}

let nextStepUid = 1;
function createStepDraft(op: StepOp = "search_around"): PipelineStepDraft {
  return {
    id: nextStepUid++,
    op,
    linkType: "",
    linkStatus: "",
    direction: "both",
    depth: 1,
    targetObjectType: "",
    objectType: "",
    whereField: "",
    whereOp: "gte",
    whereValue: "",
    keyword: "",
    period: "",
  };
}

const baseType = ref("");
const basePeriod = ref("");
const baseWhereField = ref("");
const baseWhereOp = ref("gte");
const baseWhereVal = ref("");
const baseKeyword = ref("");
const steps = ref<PipelineStepDraft[]>([createStepDraft("search_around")]);

const pipeResult = ref<ObjectSetPipelineResponse | null>(null);
const currentPageToken = ref<string | null>(null);
const tokenHistory = ref<Array<string | null>>([]);
let pipeSeq = 0;

function clearPagination() {
  currentPageToken.value = null;
  tokenHistory.value = [];
}

watch(baseWhereOp, (op) => {
  if (op === "exists") {
    if (baseWhereVal.value !== "true" && baseWhereVal.value !== "false") {
      baseWhereVal.value = "true";
    }
  } else if (baseWhereVal.value === "true" || baseWhereVal.value === "false") {
    baseWhereVal.value = "";
  }
});

watch(
  [baseType, basePeriod, baseWhereField, baseWhereOp, baseWhereVal, baseKeyword, steps],
  () => {
    clearPagination();
  },
  { deep: true },
);

watch(
  () => props.activeDomain,
  () => {
    clearPagination();
  },
);

function onStepWhereOpChange(step: PipelineStepDraft) {
  if (step.whereOp === "exists") {
    if (step.whereValue !== "true" && step.whereValue !== "false") {
      step.whereValue = "true";
    }
  } else if (step.whereValue === "true" || step.whereValue === "false") {
    step.whereValue = "";
  }
}

function addStep(op: StepOp = "search_around") {
  steps.value.push(createStepDraft(op));
}

function removeStep(idx: number) {
  steps.value.splice(idx, 1);
}

function buildWhereNode(
  fieldRaw: string,
  op: string,
  valueRaw: string,
  labelPrefix: string,
): { ok: true; node: WhereFilterNode | null } | { ok: false } {
  const field = fieldRaw.trim();
  if (!field) return { ok: true, node: null };

  const val = valueRaw.trim();
  if (op === "exists") {
    return {
      ok: true,
      node: { field, op, value: val.toLowerCase() !== "false" },
    };
  }
  if (!val) {
    toast.warning(
      pick(
        `${labelPrefix}：请填写 Where 目标值，或清空属性字段`,
        `${labelPrefix}: Enter a Where value or clear the Where field.`,
      ),
    );
    return { ok: false };
  }
  if (op === "in") {
    const arr = val
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!arr.length) {
      toast.warning(
        pick(
          `${labelPrefix}：in 运算符至少需要一个非空值`,
          `${labelPrefix}: Provide at least one value for 'in'.`,
        ),
      );
      return { ok: false };
    }
    return { ok: true, node: { field, op, value: arr } };
  }
  return { ok: true, node: { field, op, value: val } };
}

type PageTransition = "fresh" | "next" | "prev";

const runPipelineAction = useAsyncAction(
  async (targetToken: string | null = null, transition: PageTransition = "fresh") => {
    const baseWhereRes = buildWhereNode(
      baseWhereField.value,
      baseWhereOp.value,
      baseWhereVal.value,
      pick("初始过滤", "Base Filter"),
    );
    if (!baseWhereRes.ok) return;

    const compiledSteps: ObjectSetStep[] = [];
    for (let i = 0; i < steps.value.length; i += 1) {
      const st = steps.value[i];
      if (st.op === "search_around") {
        compiledSteps.push({
          op: "search_around",
          link_types: st.linkType ? [st.linkType] : [],
          statuses: st.linkStatus ? [st.linkStatus] : [],
          direction: st.direction,
          depth: st.depth,
          target_object_types: st.targetObjectType ? [st.targetObjectType] : [],
        });
      } else {
        const w = buildWhereNode(
          st.whereField,
          st.whereOp,
          st.whereValue,
          `Step ${i + 1} (${st.op})`,
        );
        if (!w.ok) return;
        compiledSteps.push({
          op: st.op,
          domain: props.activeDomain || undefined,
          object_types: st.objectType ? [st.objectType] : [],
          query: st.keyword.trim() || undefined,
          period: st.period.trim() || undefined,
          where: w.node,
        });
      }
    }

    const base: ObjectQueryPayload = {
      domain: props.activeDomain || undefined,
      object_types: baseType.value ? [baseType.value] : undefined,
      period: basePeriod.value.trim() || undefined,
      query: baseKeyword.value.trim() || undefined,
      where: baseWhereRes.node,
    };

    const seq = ++pipeSeq;
    const resp = await ontologyApi.queryObjectSet({
      base,
      steps: compiledSteps,
      include: ["facts"],
      page_size: PAGE_SIZE,
      page_token: targetToken || undefined,
    });
    if (seq !== pipeSeq) return;
    pipeResult.value = resp;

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
  },
);

function submitFresh() {
  clearPagination();
  runPipelineAction.run(null, "fresh");
}

function goNext() {
  const nextTok = pipeResult.value?.next_page_token ?? null;
  if (!nextTok) return;
  runPipelineAction.run(nextTok, "next");
}

function goPrev() {
  if (!tokenHistory.value.length) return;
  const prevTok = tokenHistory.value[tokenHistory.value.length - 1] ?? null;
  runPipelineAction.run(prevTok, "prev");
}

function resetPipeline() {
  baseType.value = "";
  basePeriod.value = "";
  baseWhereField.value = "";
  baseWhereOp.value = "gte";
  baseWhereVal.value = "";
  baseKeyword.value = "";
  steps.value = [createStepDraft("search_around")];
  pipeResult.value = null;
  clearPagination();
}

const pipeColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("触达实体与跳数", "Reached Object"), width: "minmax(220px, 1.7fr)" },
  { key: "type", label: pick("类型与业务域", "Type & Domains"), width: "minmax(150px, 1fr)" },
  { key: "props", label: pick("属性预览", "Properties"), width: "minmax(190px, 1.3fr)" },
]);

function previewProps(propsMap: Record<string, unknown>): Array<[string, string]> {
  return Object.entries(propsMap || {})
    .slice(0, 3)
    .map(([k, v]) => [k, formatPropertyValue(v)]);
}
</script>

<template>
  <div class="f-pipe-subpanel">
    <search>
      <form class="f-tonal-form" @submit.prevent="submitFresh">
        <div class="f-step-head">
          <span class="f-step-label">{{ pick("Step 0 · 初始集合 (Base ObjectSet)", "Step 0 · Base ObjectSet") }}</span>
        </div>
        <div class="f-query-row">
          <div class="f-field">
            <label :for="`${uid}-base-type`" class="f-label">{{ pick("对象类型", "ObjectType") }}</label>
            <select :id="`${uid}-base-type`" v-model="baseType" name="base_object_type" class="f-select">
              <option value="">{{ pick("全部类型", "All Types") }}</option>
              <option v-for="ot in objectTypes" :key="ot.name" :value="ot.name">
                {{ ot.name }} ({{ ot.instance_count }})
              </option>
            </select>
          </div>

          <div class="f-field f-field-sm">
            <label :for="`${uid}-base-period`" class="f-label">{{ pick("报告期", "Period") }}</label>
            <input
              :id="`${uid}-base-period`"
              v-model="basePeriod"
              name="base_period"
              type="text"
              class="f-input"
              placeholder="2026-Q3"
            />
          </div>

          <div class="f-field">
            <label :for="`${uid}-base-wf`" class="f-label">{{ pick("属性字段 (Where)", "Where Field") }}</label>
            <input
              :id="`${uid}-base-wf`"
              v-model="baseWhereField"
              name="where_field"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              placeholder="cet1_ratio"
            />
          </div>

          <div class="f-field f-field-sm">
            <label :for="`${uid}-base-wo`" class="f-label">{{ pick("运算符", "Op") }}</label>
            <select :id="`${uid}-base-wo`" v-model="baseWhereOp" name="where_op" class="f-select">
              <option value="gte">&gt;=</option>
              <option value="lte">&lt;=</option>
              <option value="gt">&gt;</option>
              <option value="lt">&lt;</option>
              <option value="eq">=</option>
              <option value="neq">!=</option>
              <option value="contains">contains</option>
              <option value="in">in</option>
              <option value="exists">exists</option>
            </select>
          </div>

          <div class="f-field">
            <label :for="`${uid}-base-wv`" class="f-label">{{ pick("目标值", "Value") }}</label>
            <select
              v-if="baseWhereOp === 'exists'"
              :id="`${uid}-base-wv`"
              v-model="baseWhereVal"
              name="where_val"
              class="f-select"
            >
              <option value="true">true ({{ pick("存在", "Exists") }})</option>
              <option value="false">false ({{ pick("不存在", "Missing") }})</option>
            </select>
            <input
              v-else
              :id="`${uid}-base-wv`"
              v-model="baseWhereVal"
              name="where_val"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="baseWhereOp === 'in' ? 'A, B' : '15'"
            />
          </div>

          <div class="f-field">
            <label :for="`${uid}-base-q`" class="f-label">{{ pick("关键词", "Keyword") }}</label>
            <input
              :id="`${uid}-base-q`"
              v-model="baseKeyword"
              name="base_query"
              type="search"
              class="f-input"
              :placeholder="pick('名称或属性...', 'Name or property...')"
            />
          </div>
        </div>

        <!-- Composable Pipeline Steps -->
        <div
          v-for="(step, idx) in steps"
          :key="step.id"
          class="f-step-card"
        >
          <div class="f-step-head">
            <div class="f-step-title-group">
              <span class="f-step-label">Step {{ idx + 1 }}</span>
              <select
                v-model="step.op"
                :aria-label="pick(`步骤 ${idx + 1} 算子`, `Step ${idx + 1} operation`)"
                class="f-select f-select-inline"
              >
                <option value="search_around">search_around ({{ pick("关系穿透", "Traverse") }})</option>
                <option value="filter">filter ({{ pick("再过滤", "Filter") }})</option>
                <option value="union">union ({{ pick("并集", "Union") }})</option>
                <option value="intersect">intersect ({{ pick("交集", "Intersect") }})</option>
                <option value="subtract">subtract ({{ pick("差集", "Subtract") }})</option>
              </select>
            </div>
            <FluentButton type="button" size="sm" appearance="subtle" @click="removeStep(idx)">
              {{ pick("移除步骤", "Remove") }}
            </FluentButton>
          </div>

          <div v-if="step.op === 'search_around'" class="f-query-row">
            <div class="f-field">
              <label :for="`${uid}-s${step.id}-lt`" class="f-label">{{ pick("关系类型", "LinkType") }}</label>
              <select :id="`${uid}-s${step.id}-lt`" v-model="step.linkType" class="f-select">
                <option value="">{{ pick("全部关系类型", "All LinkTypes") }}</option>
                <option v-for="lt in linkTypes" :key="lt.api_name" :value="lt.api_name">
                  {{ lt.api_name }} ({{ lt.link_count }})
                </option>
              </select>
            </div>

            <div class="f-field">
              <label :for="`${uid}-s${step.id}-st`" class="f-label">{{ pick("边状态", "Link Status") }}</label>
              <select :id="`${uid}-s${step.id}-st`" v-model="step.linkStatus" class="f-select">
                <option value="">{{ pick("全部状态", "All Statuses") }}</option>
                <option value="required">required</option>
                <option value="conditional">conditional</option>
                <option value="prohibited">prohibited</option>
                <option value="active">active</option>
                <option value="deprecated">deprecated</option>
                <option value="planned">planned</option>
                <option value="inactive">inactive</option>
                <option value="unknown">unknown</option>
              </select>
            </div>

            <div class="f-field f-field-sm">
              <label :for="`${uid}-s${step.id}-dir`" class="f-label">{{ pick("方向", "Direction") }}</label>
              <select :id="`${uid}-s${step.id}-dir`" v-model="step.direction" class="f-select">
                <option value="both">{{ pick("双向", "Both") }}</option>
                <option value="outgoing">{{ pick("出边", "Outgoing") }}</option>
                <option value="incoming">{{ pick("入边", "Incoming") }}</option>
              </select>
            </div>

            <div class="f-field f-field-sm">
              <label :for="`${uid}-s${step.id}-depth`" class="f-label">{{ pick("跳数", "Depth") }}</label>
              <select :id="`${uid}-s${step.id}-depth`" v-model.number="step.depth" class="f-select">
                <option :value="1">1</option>
                <option :value="2">2</option>
                <option :value="3">3</option>
                <option :value="4">4</option>
                <option :value="5">5</option>
                <option :value="6">6</option>
              </select>
            </div>

            <div class="f-field">
              <label :for="`${uid}-s${step.id}-tgt`" class="f-label">{{ pick("目标对象类型", "Target Type") }}</label>
              <select :id="`${uid}-s${step.id}-tgt`" v-model="step.targetObjectType" class="f-select">
                <option value="">{{ pick("不限类型", "Any Type") }}</option>
                <option v-for="ot in objectTypes" :key="ot.name" :value="ot.name">{{ ot.name }}</option>
              </select>
            </div>
          </div>

          <div v-else class="f-query-row">
            <div class="f-field">
              <label :for="`${uid}-s${step.id}-ot`" class="f-label">{{ pick("对象类型", "ObjectType") }}</label>
              <select :id="`${uid}-s${step.id}-ot`" v-model="step.objectType" class="f-select">
                <option value="">{{ pick("全部类型", "All Types") }}</option>
                <option v-for="ot in objectTypes" :key="ot.name" :value="ot.name">{{ ot.name }}</option>
              </select>
            </div>

            <div class="f-field">
              <label :for="`${uid}-s${step.id}-wf`" class="f-label">{{ pick("属性字段 (Where)", "Where Field") }}</label>
              <input :id="`${uid}-s${step.id}-wf`" v-model="step.whereField" type="text" class="f-input" placeholder="status" />
            </div>

            <div class="f-field f-field-sm">
              <label :for="`${uid}-s${step.id}-wo`" class="f-label">{{ pick("运算符", "Op") }}</label>
              <select
                :id="`${uid}-s${step.id}-wo`"
                v-model="step.whereOp"
                class="f-select"
                @change="onStepWhereOpChange(step)"
              >
                <option value="gte">&gt;=</option>
                <option value="lte">&lt;=</option>
                <option value="gt">&gt;</option>
                <option value="lt">&lt;</option>
                <option value="eq">=</option>
                <option value="neq">!=</option>
                <option value="contains">contains</option>
                <option value="in">in</option>
                <option value="exists">exists</option>
              </select>
            </div>

            <div class="f-field">
              <label :for="`${uid}-s${step.id}-wv`" class="f-label">{{ pick("目标值", "Value") }}</label>
              <select
                v-if="step.whereOp === 'exists'"
                :id="`${uid}-s${step.id}-wv`"
                v-model="step.whereValue"
                class="f-select"
              >
                <option value="true">true</option>
                <option value="false">false</option>
              </select>
              <input
                v-else
                :id="`${uid}-s${step.id}-wv`"
                v-model="step.whereValue"
                type="text"
                class="f-input"
                :placeholder="step.whereOp === 'in' ? 'A, B' : ''"
              />
            </div>

            <div class="f-field">
              <label :for="`${uid}-s${step.id}-q`" class="f-label">{{ pick("关键词", "Keyword") }}</label>
              <input :id="`${uid}-s${step.id}-q`" v-model="step.keyword" type="search" class="f-input" />
            </div>
          </div>
        </div>

        <div class="f-pipe-footer">
          <div class="f-add-btns">
            <FluentButton type="button" size="sm" appearance="subtle" @click="addStep('search_around')">
              + SearchAround
            </FluentButton>
            <FluentButton type="button" size="sm" appearance="subtle" @click="addStep('filter')">
              + Filter
            </FluentButton>
            <FluentButton type="button" size="sm" appearance="subtle" @click="addStep('union')">
              + Union
            </FluentButton>
            <FluentButton type="button" size="sm" appearance="subtle" @click="addStep('intersect')">
              + Intersect
            </FluentButton>
            <FluentButton type="button" size="sm" appearance="subtle" @click="addStep('subtract')">
              + Subtract
            </FluentButton>
          </div>

          <div class="f-form-btns">
            <FluentButton type="button" appearance="subtle" @click="resetPipeline">
              {{ pick("重置", "Reset") }}
            </FluentButton>
            <FluentButton type="submit" appearance="primary" :loading="runPipelineAction.loading.value">
              {{ pick("运行管道", "Run Pipeline") }}
            </FluentButton>
          </div>
        </div>
      </form>
    </search>

    <template v-if="pipeResult">
      <div class="f-trace-strip" role="status" aria-live="polite">
        <div class="f-chip-row">
          <span>
            {{ pick("管道输出对象", "Pipeline Output") }}:
            <strong class="f-num">{{ pipeResult.total_count }}</strong>
          </span>
          <FluentBadge
            v-for="tr in pipeResult.step_trace"
            :key="tr.step"
            :tone="tr.step === 0 ? 'neutral' : 'info'"
          >
            Step {{ tr.step }} · {{ tr.op }} ({{ tr.input_count }} → {{ tr.output_count }})
          </FluentBadge>
        </div>
        <OntologyPagerBar
          :offset="pipeResult.offset ?? 0"
          :count="pipeResult.data.length"
          :total-count="pipeResult.total_count"
          :has-prev="tokenHistory.length > 0"
          :has-next="Boolean(pipeResult.next_page_token)"
          :loading="runPipelineAction.loading.value"
          @first="submitFresh"
          @prev="goPrev"
          @next="goNext"
        />
      </div>

      <FluentDataList
        :items="pipeResult.data"
        :columns="pipeColumns"
        clickable
        @select="(item) => emit('select-object', item)"
      >
        <template #cell-name="{ item }">
          <div class="f-chip-row">
            <span class="f-title">{{ item.name }}</span>
            <FluentBadge v-if="item.hop_distance !== undefined" tone="info">
              H{{ item.hop_distance }}
            </FluentBadge>
          </div>
          <div class="f-sub">{{ item.summary || item.rid }}</div>
        </template>
        <template #cell-type="{ item }">
          <div class="f-chip-row">
            <FluentBadge tone="brand">{{ item.object_type }}</FluentBadge>
            <FluentBadge v-for="d in item.domains.slice(0, 2)" :key="d" tone="neutral">{{ d }}</FluentBadge>
          </div>
        </template>
        <template #cell-props="{ item }">
          <div class="f-chip-row">
            <code v-for="[k, v] in previewProps(item.properties)" :key="k" class="f-prop-kv">
              {{ k }}={{ v }}
            </code>
            <span v-if="!Object.keys(item.properties || {}).length" class="f-sub">-</span>
          </div>
        </template>
        <template #empty>
          <FluentEmptyState
            :title="pick('管道未触达任何目标实体', 'No objects reached by pipeline')"
            :description="pick('调整初始过滤条件或步骤算子后重试。', 'Adjust base filter or pipeline steps and run again.')"
          />
        </template>
      </FluentDataList>
    </template>
  </div>
</template>

<style scoped>
.f-pipe-subpanel {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-tonal-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}

.f-step-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
  padding: var(--space-s);
  border-radius: var(--radius-medium);
  background: var(--color-neutral-background-1);
}

.f-step-head,
.f-pipe-footer,
.f-trace-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-step-title-group,
.f-add-btns,
.f-form-btns,
.f-chip-row {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-step-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-brand-foreground-1);
}

.f-query-row {
  display: flex;
  align-items: flex-end;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-inline-size: 130px;
  flex: 1 1 150px;
}

.f-field-sm {
  flex: 0 0 105px;
  min-inline-size: 92px;
}

.f-select-inline {
  width: auto;
  max-width: 100%;
  min-inline-size: 170px;
  min-block-size: 28px;
  padding-block: 3px;
  font-size: var(--font-size-200);
}

.f-trace-strip {
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}

.f-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-title {
  font-weight: var(--font-weight-semibold);
}

.f-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-num {
  font-variant-numeric: tabular-nums;
}

.f-prop-kv {
  font-size: var(--font-size-200);
  padding: 1px 6px;
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-3);
  color: var(--color-neutral-foreground-2);
}

@media (max-width: 640px) {
  .f-select-inline {
    width: 100%;
    min-inline-size: 0;
  }

  .f-field,
  .f-field-sm {
    min-inline-size: 0;
    flex: 1 1 100%;
  }
}
</style>
