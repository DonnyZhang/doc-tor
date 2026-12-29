<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ontologyApi, type ObjectQueryPayload } from "@/api/modules/ontology";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useOntologyStore } from "@/stores/ontology";
import type {
  EntityDuplicateCandidate,
  EntityDuplicatesResponse,
  LinkTypeView,
  ObjectSetPipelineResponse,
  ObjectSetStep,
  ObjectTypeView,
  OntologyObjectRecord,
  SimulateChangeResponse,
  SimulateLinkChange,
  WhereFilterNode,
} from "@/types/api";

const props = defineProps<{
  activeDomain: string;
  objectTypes: ObjectTypeView[];
  linkTypes: LinkTypeView[];
}>();

const emit = defineEmits<{
  (e: "select-object", obj: OntologyObjectRecord): void;
  (e: "merged"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const ontologyStore = useOntologyStore();

const mode = ref<"simulate" | "pipeline" | "duplicates">("simulate");

/* ---------- 1. Kinetic What-If Guardrail Simulation ---------- */
const simEntity = ref("");
const simPropsInput = ref("");
const simAddLinksInput = ref("");
const simRemoveLinksInput = ref("");
const simResult = ref<SimulateChangeResponse | null>(null);

function parseSimProperties(raw: string): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  const chunks = raw.split(/\r?\n|[,，;；](?=\s*[^=,，;；\n]+?=)/);
  for (const chunk of chunks) {
    const trimmed = chunk.trim();
    if (!trimmed) continue;
    const eqIdx = trimmed.indexOf("=");
    const sepIdx = eqIdx >= 0 ? eqIdx : trimmed.indexOf(":");
    if (sepIdx <= 0) continue;
    const key = trimmed.slice(0, sepIdx).trim();
    const val = trimmed.slice(sepIdx + 1).trim();
    if (key) out[key] = val;
  }
  return out;
}

function parseSimLinks(raw: string): SimulateLinkChange[] {
  const out: SimulateLinkChange[] = [];
  for (const token of raw.split(/[\r\n,，;；]+/)) {
    const cleaned = token.trim();
    if (!cleaned) continue;
    const arrowParts = cleaned.split("->").map((p) => p.trim());
    if (arrowParts.length === 2 && !cleaned.includes(":")) {
      if (arrowParts[0] && arrowParts[1]) {
        out.push({ relation_type: arrowParts[0].toUpperCase(), target: arrowParts[1] });
      }
      continue;
    }
    const parts = cleaned.split(":").map((p) => p.trim()).filter(Boolean);
    if (parts.length === 2 && parts[0] && parts[1]) {
      out.push({ relation_type: parts[0].toUpperCase(), target: parts[1] });
    } else if (parts.length >= 3 && parts[0] && parts[1]) {
      out.push({
        source: parts[0],
        relation_type: parts[1].toUpperCase(),
        target: parts.slice(2).join(":"),
      });
    }
  }
  return out;
}

const runSimAction = useAsyncAction(async () => {
  const setProps = parseSimProperties(simPropsInput.value);
  const addLinks = parseSimLinks(simAddLinksInput.value);
  const removeLinks = parseSimLinks(simRemoveLinksInput.value);
  if (!simEntity.value.trim() && !Object.keys(setProps).length && !addLinks.length && !removeLinks.length) {
    toast.warning(pick("请输入目标实体或假设变更条件", "Enter a target entity or hypothetical change"));
    return;
  }
  simResult.value = await ontologyApi.simulateChange({
    entity: simEntity.value.trim() || undefined,
    domain: props.activeDomain || undefined,
    set_properties: setProps,
    add_links: addLinks,
    remove_links: removeLinks,
  });
});

function resetSimulation() {
  simEntity.value = "";
  simPropsInput.value = "";
  simAddLinksInput.value = "";
  simRemoveLinksInput.value = "";
  simResult.value = null;
}

function verdictTone(verdict: string): "success" | "warning" | "danger" | "neutral" {
  const v = (verdict || "").toLowerCase();
  if (v === "allow") return "success";
  if (v === "warn") return "warning";
  if (v === "block") return "danger";
  return "neutral";
}

function verdictText(verdict: string): string {
  const v = (verdict || "allow").toLowerCase();
  if (v === "block") return pick("阻断 · block", "BLOCK");
  if (v === "warn") return pick("告警 · warn", "WARN");
  return pick("放行 · allow", "ALLOW");
}

const simBaseScore = computed(
  () => simResult.value?.baseline_compliance?.score ?? simResult.value?.baseline_score ?? 0,
);
const simAfterScore = computed(
  () => simResult.value?.simulated_compliance?.score ?? simResult.value?.simulated_score ?? 0,
);

interface SimFindingRow {
  id: string;
  categoryLabel: string;
  categoryTone: "danger" | "warning" | "info" | "brand";
  subBadge?: string;
  title: string;
  detail: string;
  evidence: string;
}

const simFindings = computed<SimFindingRow[]>(() => {
  const res = simResult.value;
  if (!res) return [];
  const rows: SimFindingRow[] = [];
  const newlyIds = new Set(
    (res.newly_breached_constraints || []).map((c) => c.constraint_id).filter(Boolean),
  );
  const breaches = res.all_breached_constraints?.length
    ? res.all_breached_constraints
    : res.newly_breached_constraints || [];
  const seenConstraintIds = new Set<string>();

  breaches.forEach((c, idx) => {
    const cid = c.constraint_id || `breach-${idx}`;
    seenConstraintIds.add(cid);
    const ent = c.matched_entity || c.target_entity || "-";
    const prop = c.matched_property || c.target_property || "-";
    const isHard = (c.severity || "hard").toLowerCase() === "hard";
    const basePart = c.baseline_actual_value
      ? ` · ${pick("基线", "Baseline")}: ${c.baseline_actual_value}`
      : "";
    rows.push({
      id: `c-${cid}`,
      categoryLabel: pick("约束违约", "Constraint Breach"),
      categoryTone: isHard ? "danger" : "warning",
      subBadge: newlyIds.has(c.constraint_id) ? "NEW" : (c.severity || "hard").toUpperCase(),
      title: `${ent}.${prop} ${c.operator} ${c.expected_value ?? ""}`,
      detail: `${pick("推演值", "Simulated")}: ${c.actual_value ?? "-"}${basePart}`,
      evidence: c.evidence_excerpt || c.explanation || "-",
    });
  });

  (res.prohibited_link_violations || []).forEach((v, idx) => {
    rows.push({
      id: `pl-${idx}`,
      categoryLabel: pick("禁连违规", "Prohibited Link"),
      categoryTone: "danger",
      subBadge: v.relation_type,
      title: `${v.source} -[${v.relation_type}]-> ${v.target}`,
      detail: v.message,
      evidence: v.evidence_excerpt || v.matched_guardrail_type || "-",
    });
  });

  (res.broken_required_links || []).forEach((b, idx) => {
    rows.push({
      id: `br-${idx}`,
      categoryLabel: pick("必连断链", "Broken Required"),
      categoryTone: "danger",
      subBadge: b.relation_type,
      title: `${b.source} -[${b.relation_type}]-> ${b.target}`,
      detail: b.message,
      evidence: b.evidence_excerpt || b.matched_guardrail_type || "-",
    });
  });

  (res.triggered_rules || []).forEach((r, idx) => {
    rows.push({
      id: `tr-${r.rule_id || idx}`,
      categoryLabel: pick("规则触发", "Triggered Rule"),
      categoryTone: "warning",
      subBadge: (r.rule_type || r.modality || "IF_THEN").toUpperCase(),
      title: r.name,
      detail: `IF ${r.condition} → ${r.action} (${r.matched_property}=${String(r.simulated_value)})`,
      evidence: r.evidence_excerpt || "-",
    });
  });

  (res.soft_warnings || []).forEach((w, idx) => {
    const wid = w.constraint_id || `warn-${idx}`;
    if (seenConstraintIds.has(wid)) return;
    const ent = w.matched_entity || w.target_entity || "-";
    const prop = w.matched_property || w.target_property || "-";
    rows.push({
      id: `sw-${wid}`,
      categoryLabel: pick("缓冲预警", "Soft Warning"),
      categoryTone: "warning",
      title: `${ent}.${prop} ${w.operator} ${w.expected_value ?? ""}`,
      detail: `${pick("推演值", "Simulated")}: ${w.actual_value ?? "-"} ${w.margin_display ? `(${w.margin_display})` : ""}`,
      evidence: w.evidence_excerpt || w.explanation || "-",
    });
  });

  return rows;
});

const simColumns = computed<DataListColumn[]>(() => [
  { key: "category", label: pick("护栏类型", "Guardrail"), width: "170px", nowrap: true },
  { key: "detail", label: pick("触发项与推演对比", "Triggered Rule / Breach"), width: "minmax(250px, 1.8fr)" },
  { key: "evidence", label: pick("制度依据", "Provenance"), width: "minmax(180px, 1.2fr)" },
]);

/* ---------- 2. Chained ObjectSet Algebraic Pipeline ---------- */
const pipeBaseType = ref("");
const pipeWhereField = ref("");
const pipeWhereOp = ref("gte");
const pipeWhereVal = ref("");
const pipeKeyword = ref("");
const pipeLinkType = ref("");
const pipeLinkStatus = ref("");
const pipeDirection = ref<"both" | "outgoing" | "incoming">("both");
const pipeDepth = ref(1);
const pipeResult = ref<ObjectSetPipelineResponse | null>(null);

const runPipelineAction = useAsyncAction(async () => {
  let where: WhereFilterNode | undefined;
  if (pipeWhereField.value.trim()) {
    const op = pipeWhereOp.value;
    const rawVal = pipeWhereVal.value.trim();
    where = {
      field: pipeWhereField.value.trim(),
      op,
      value:
        op === "exists"
          ? rawVal.toLowerCase() !== "false"
          : op === "in"
            ? rawVal.split(",").map((s) => s.trim()).filter(Boolean)
            : rawVal,
    };
  }
  const base: ObjectQueryPayload = {
    domain: props.activeDomain || undefined,
    object_types: pipeBaseType.value ? [pipeBaseType.value] : undefined,
    query: pipeKeyword.value.trim() || undefined,
    where: where ?? null,
  };
  const step: ObjectSetStep = {
    op: "search_around",
    link_types: pipeLinkType.value ? [pipeLinkType.value] : [],
    statuses: pipeLinkStatus.value ? [pipeLinkStatus.value] : [],
    direction: pipeDirection.value,
    depth: pipeDepth.value,
  };
  pipeResult.value = await ontologyApi.queryObjectSet({
    base,
    steps: [step],
    include: ["facts"],
    page_size: 50,
  });
});

const pipeColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("触达实体与跳数", "Reached Object"), width: "minmax(220px, 1.7fr)" },
  { key: "type", label: pick("类型与业务域", "Type & Domains"), width: "minmax(150px, 1fr)" },
  { key: "props", label: pick("属性预览", "Properties"), width: "minmax(190px, 1.3fr)" },
]);

function previewProps(propsMap: Record<string, unknown>): Array<[string, string]> {
  return Object.entries(propsMap || {})
    .slice(0, 3)
    .map(([k, v]) => [k, String(v)]);
}

/* ---------- 3. Duplicate Entity Discovery & Merge Governance ---------- */
const dupMinScore = ref(0.78);
const duplicatesRes = ref<EntityDuplicatesResponse | null>(null);
const mergingPairKey = ref("");

const loadDuplicatesAction = useAsyncAction(async () => {
  duplicatesRes.value = await ontologyApi.listEntityDuplicates(dupMinScore.value, 50);
});

watch(mode, (nextMode) => {
  if (nextMode === "duplicates") {
    loadDuplicatesAction.run();
  }
});

async function handleMerge(item: EntityDuplicateCandidate) {
  const key = `${item.source_id}:${item.target_id}`;
  mergingPairKey.value = key;
  try {
    await ontologyApi.mergeEntities(item.source_id, item.target_id);
    toast.success(
      pick(
        `已合并「${item.source_name}」→「${item.target_name}」`,
        `Merged '${item.source_name}' into '${item.target_name}'`,
      ),
    );
    await Promise.all([ontologyStore.fetchAll(), loadDuplicatesAction.run()]);
    emit("merged");
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    mergingPairKey.value = "";
  }
}

const dupColumns = computed<DataListColumn[]>(() => [
  { key: "pair", label: pick("源实体 → 目标实体", "Source → Target"), width: "minmax(240px, 1.9fr)" },
  { key: "recommended", label: pick("推荐类型", "Recommended Type"), width: "130px", nowrap: true },
  { key: "reason", label: pick("相似度与原因", "Similarity & Reason"), width: "minmax(190px, 1.3fr)" },
  { key: "actions", label: pick("操作", "Action"), width: "86px", align: "right", nowrap: true },
]);
</script>

<template>
  <div class="f-kinetic-panel">
    <div class="f-mode-bar">
      <div class="f-seg-group" role="group" :aria-label="pick('推演与治理模式', 'Kinetic & pipeline modes')">
        <FluentButton
          type="button"
          size="sm"
          :appearance="mode === 'simulate' ? 'primary' : 'subtle'"
          @click="mode = 'simulate'"
        >
          {{ pick("What-If 推演", "What-If Simulation") }}
        </FluentButton>
        <FluentButton
          type="button"
          size="sm"
          :appearance="mode === 'pipeline' ? 'primary' : 'subtle'"
          @click="mode = 'pipeline'"
        >
          {{ pick("ObjectSet 管道", "ObjectSet Pipeline") }}
        </FluentButton>
        <FluentButton
          type="button"
          size="sm"
          :appearance="mode === 'duplicates' ? 'primary' : 'subtle'"
          @click="mode = 'duplicates'"
        >
          {{ pick("实体消歧", "Entity Resolution") }}
        </FluentButton>
      </div>
    </div>

    <!-- Mode 1: Kinetic What-If Simulation -->
    <template v-if="mode === 'simulate'">
      <form class="f-tonal-form" @submit.prevent="runSimAction.run()">
        <div class="f-query-row">
          <div class="f-field">
            <label for="sim-entity-in" class="f-label">{{ pick("目标实体", "Target Entity") }}</label>
            <input
              id="sim-entity-in"
              v-model="simEntity"
              name="entity"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              placeholder="PaymentGateway"
            />
          </div>

          <div class="f-field f-field-grow">
            <label for="sim-props-in" class="f-label">
              {{ pick("属性假设 (key=value，每行或逗号分隔)", "Hypothetical Properties (key=value)") }}
            </label>
            <input
              id="sim-props-in"
              v-model="simPropsInput"
              name="set_properties"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('如 支付延迟=240ms', 'e.g. 支付延迟=240ms')"
            />
          </div>
        </div>

        <div class="f-query-row">
          <div class="f-field">
            <label for="sim-add-links-in" class="f-label">
              {{ pick("新增关系边 (REL:Target)", "Add Links (REL:Target)") }}
            </label>
            <input
              id="sim-add-links-in"
              v-model="simAddLinksInput"
              name="add_links"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              placeholder="ACCESSES:CoreLedgerDB"
            />
          </div>

          <div class="f-field">
            <label for="sim-rm-links-in" class="f-label">
              {{ pick("移除关系边 (REL:Target)", "Remove Links (REL:Target)") }}
            </label>
            <input
              id="sim-rm-links-in"
              v-model="simRemoveLinksInput"
              name="remove_links"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              placeholder="DEPENDS_ON:RiskEngine"
            />
          </div>

          <div class="f-form-btns">
            <FluentButton type="submit" appearance="primary" :loading="runSimAction.loading.value">
              {{ pick("执行推演", "Run Simulation") }}
            </FluentButton>
            <FluentButton type="button" appearance="subtle" @click="resetSimulation">
              {{ pick("重置", "Reset") }}
            </FluentButton>
          </div>
        </div>
      </form>

      <template v-if="simResult">
        <div class="f-verdict-strip" role="status" aria-live="polite">
          <div class="f-verdict-main">
            <FluentBadge :tone="verdictTone(simResult.verdict)">
              {{ verdictText(simResult.verdict) }}
            </FluentBadge>
            <span class="f-score-pair">
              {{ pick("合规评分", "Compliance Score") }}:
              <strong class="f-num">{{ simBaseScore }}</strong>
              →
              <strong class="f-num">{{ simAfterScore }}</strong>
            </span>
          </div>
          <span class="f-sub">{{ simResult.summary }}</span>
        </div>

        <FluentDataList :items="simFindings" :columns="simColumns">
          <template #cell-category="{ item }">
            <div class="f-chip-row">
              <FluentBadge :tone="item.categoryTone">{{ item.categoryLabel }}</FluentBadge>
              <FluentBadge v-if="item.subBadge" tone="neutral">{{ item.subBadge }}</FluentBadge>
            </div>
          </template>
          <template #cell-detail="{ item }">
            <div class="f-title">{{ item.title }}</div>
            <div class="f-sub">{{ item.detail }}</div>
          </template>
          <template #cell-evidence="{ item }">
            <div class="f-sub">{{ item.evidence }}</div>
          </template>
          <template #empty>
            <FluentEmptyState
              :title="pick('所有护栏校验通过', 'All ontology guardrails passed')"
              :description="pick('未触发量化红线违约、禁连/必连边违规或条件告警规则。', 'No constraint breaches, link violations, or conditional rules triggered.')"
            />
          </template>
        </FluentDataList>
      </template>
    </template>

    <!-- Mode 2: Chained ObjectSet Pipeline -->
    <template v-else-if="mode === 'pipeline'">
      <search>
        <form class="f-tonal-form" @submit.prevent="runPipelineAction.run()">
          <div class="f-step-label">{{ pick("Step 1 · 初始过滤 (Base ObjectSet)", "Step 1 · Base Filter") }}</div>
          <div class="f-query-row">
            <div class="f-field">
              <label for="pipe-base-type" class="f-label">{{ pick("对象类型", "ObjectType") }}</label>
              <select id="pipe-base-type" v-model="pipeBaseType" name="base_object_type" class="f-select">
                <option value="">{{ pick("全部类型", "All Types") }}</option>
                <option v-for="ot in objectTypes" :key="ot.name" :value="ot.name">
                  {{ ot.name }} ({{ ot.instance_count }})
                </option>
              </select>
            </div>

            <div class="f-field">
              <label for="pipe-where-field" class="f-label">{{ pick("属性字段 (Where)", "Where Field") }}</label>
              <input
                id="pipe-where-field"
                v-model="pipeWhereField"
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
              <label for="pipe-where-op" class="f-label">{{ pick("运算符", "Op") }}</label>
              <select id="pipe-where-op" v-model="pipeWhereOp" name="where_op" class="f-select">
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
              <label for="pipe-where-val" class="f-label">{{ pick("目标值", "Value") }}</label>
              <input
                id="pipe-where-val"
                v-model="pipeWhereVal"
                name="where_val"
                type="text"
                class="f-input"
                autocorrect="off"
                autocapitalize="none"
                spellcheck="false"
                placeholder="15"
              />
            </div>

            <div class="f-field">
              <label for="pipe-keyword-in" class="f-label">{{ pick("关键词 (可选)", "Keyword") }}</label>
              <input
                id="pipe-keyword-in"
                v-model="pipeKeyword"
                name="base_query"
                type="search"
                class="f-input"
                autocorrect="off"
                autocapitalize="none"
                spellcheck="false"
                :placeholder="pick('名称或属性...', 'Name or property...')"
              />
            </div>
          </div>

          <div class="f-step-label">{{ pick("Step 2 · 关系穿透 (SearchAround)", "Step 2 · SearchAround") }}</div>
          <div class="f-query-row">
            <div class="f-field">
              <label for="pipe-link-type" class="f-label">{{ pick("关系类型 (LinkType)", "LinkType") }}</label>
              <select id="pipe-link-type" v-model="pipeLinkType" name="link_type" class="f-select">
                <option value="">{{ pick("全部关系类型", "All LinkTypes") }}</option>
                <option v-for="lt in linkTypes" :key="lt.api_name" :value="lt.api_name">
                  {{ lt.api_name }} ({{ lt.link_count }})
                </option>
              </select>
            </div>

            <div class="f-field">
              <label for="pipe-status-sel" class="f-label">{{ pick("边状态", "Link Status") }}</label>
              <select id="pipe-status-sel" v-model="pipeLinkStatus" name="link_status" class="f-select">
                <option value="">{{ pick("全部状态", "All Statuses") }}</option>
                <option value="required">required</option>
                <option value="conditional">conditional</option>
                <option value="prohibited">prohibited</option>
                <option value="active">active</option>
                <option value="deprecated">deprecated</option>
                <option value="planned">planned</option>
              </select>
            </div>

            <div class="f-field f-field-sm">
              <label for="pipe-dir-sel" class="f-label">{{ pick("方向", "Direction") }}</label>
              <select id="pipe-dir-sel" v-model="pipeDirection" name="direction" class="f-select">
                <option value="both">{{ pick("双向", "Both") }}</option>
                <option value="outgoing">{{ pick("出边", "Outgoing") }}</option>
                <option value="incoming">{{ pick("入边", "Incoming") }}</option>
              </select>
            </div>

            <div class="f-field f-field-sm">
              <label for="pipe-depth-sel" class="f-label">{{ pick("跳数", "Depth") }}</label>
              <select id="pipe-depth-sel" v-model.number="pipeDepth" name="depth" class="f-select">
                <option :value="1">1</option>
                <option :value="2">2</option>
                <option :value="3">3</option>
                <option :value="4">4</option>
              </select>
            </div>

            <div class="f-form-btns">
              <FluentButton type="submit" appearance="primary" :loading="runPipelineAction.loading.value">
                {{ pick("运行管道", "Run Pipeline") }}
              </FluentButton>
            </div>
          </div>
        </form>
      </search>

      <template v-if="pipeResult">
        <div class="f-trace-strip" role="status" aria-live="polite">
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
              :description="pick('调整初始过滤条件或关系穿透类型后重试。', 'Adjust Step 1 filter or Step 2 LinkType and run again.')"
            />
          </template>
        </FluentDataList>
      </template>
    </template>

    <!-- Mode 3: Entity Duplicate Discovery & Merge Governance -->
    <template v-else>
      <div class="f-dup-toolbar">
        <span class="f-sub" role="status" aria-live="polite">
          {{ pick("待治理重复候选对", "Duplicate candidates") }}:
          <strong class="f-num">{{ duplicatesRes?.total_count ?? 0 }}</strong>
        </span>
        <form class="f-dup-filter" @submit.prevent="loadDuplicatesAction.run()">
          <label for="dup-score-sel" class="f-label">{{ pick("最低相似度", "Min Score") }}</label>
          <select
            id="dup-score-sel"
            v-model.number="dupMinScore"
            name="min_score"
            class="f-select f-select-inline"
          >
            <option :value="0.7">0.70</option>
            <option :value="0.78">0.78</option>
            <option :value="0.85">0.85</option>
            <option :value="0.9">0.90</option>
          </select>
          <FluentButton type="submit" size="sm" :loading="loadDuplicatesAction.loading.value">
            {{ pick("刷新候选", "Refresh") }}
          </FluentButton>
        </form>
      </div>

      <FluentDataList
        :items="duplicatesRes?.data ?? []"
        :columns="dupColumns"
        :row-key="(item) => `${item.source_id}:${item.target_id}`"
      >
        <template #cell-pair="{ item }">
          <div class="f-chip-row">
            <strong>{{ item.source_name }}</strong>
            <FluentBadge tone="neutral">{{ item.source_type }}</FluentBadge>
            <span>→</span>
            <strong>{{ item.target_name }}</strong>
            <FluentBadge tone="info">{{ item.target_type }}</FluentBadge>
          </div>
        </template>
        <template #cell-recommended="{ item }">
          <FluentBadge tone="brand">{{ item.recommended_type }}</FluentBadge>
        </template>
        <template #cell-reason="{ item }">
          <div class="f-chip-row">
            <FluentBadge :tone="item.score >= 0.9 ? 'success' : 'warning'">
              {{ (item.score * 100).toFixed(1) }}%
            </FluentBadge>
            <span class="f-sub">{{ item.reason }}</span>
          </div>
        </template>
        <template #cell-actions="{ item }">
          <FluentButton
            type="button"
            size="sm"
            appearance="primary"
            :loading="mergingPairKey === `${item.source_id}:${item.target_id}`"
            @click.stop="handleMerge(item)"
          >
            {{ pick("合并", "Merge") }}
          </FluentButton>
        </template>
        <template #empty>
          <FluentEmptyState
            :title="
              loadDuplicatesAction.loading.value
                ? pick('正在扫描实体消歧候选...', 'Scanning duplicate candidates...')
                : pick('当前无待合并重复实体', 'No duplicate entity candidates found')
            "
          />
        </template>
      </FluentDataList>
    </template>
  </div>
</template>

<style scoped>
.f-kinetic-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-mode-bar,
.f-dup-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-seg-group,
.f-dup-filter,
.f-form-btns {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-tonal-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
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
  min-inline-size: 140px;
  flex: 1 1 165px;
}

.f-field-grow {
  flex: 2 1 240px;
}

.f-field-sm {
  flex: 0 0 105px;
  min-inline-size: 96px;
}

.f-select-inline {
  width: auto;
  min-inline-size: 90px;
}

.f-verdict-strip,
.f-trace-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}

.f-trace-strip {
  justify-content: flex-start;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}

.f-verdict-main {
  display: inline-flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-score-pair {
  font-size: var(--font-size-300);
  color: var(--color-neutral-foreground-1);
}

.f-chip-row {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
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
  font-size: 12px;
  padding: 1px 6px;
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-3);
  color: var(--color-neutral-foreground-2);
}
</style>
