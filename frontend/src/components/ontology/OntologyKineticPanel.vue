<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import OntologyPipelineSubpanel from "@/components/ontology/OntologyPipelineSubpanel.vue";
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
  ObjectTypeView,
  OntologyObjectRecord,
  SimulateChangeResponse,
  SimulateLinkChange,
} from "@/types/api";
import { formatPropertyValue } from "@/utils/format";

const props = defineProps<{
  activeDomain: string;
  objectTypes: ObjectTypeView[];
  linkTypes: LinkTypeView[];
}>();

const emit = defineEmits<{
  (e: "select-object", obj: OntologyObjectRecord): void;
  (e: "merged", payload: { sourceId: string; targetId: string }): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const ontologyStore = useOntologyStore();

const mode = ref<"simulate" | "pipeline" | "duplicates">("simulate");

/* ---------- 1. Kinetic What-If Guardrail Simulation ---------- */
const simEntity = ref("");
const simObjectType = ref("");
const simPropsInput = ref("");
const simAddLinksInput = ref("");
const simRemoveLinksInput = ref("");
const simValidationWarnings = ref<string[]>([]);
const simResult = ref<SimulateChangeResponse | null>(null);

function parseSimProperties(raw: string): { props: Record<string, unknown>; errors: string[] } {
  const out: Record<string, unknown> = {};
  const errors: string[] = [];
  if (!raw.trim()) return { props: out, errors };

  // Split by newlines or commas/semicolons that precede a key=value or key:value token
  const chunks = raw.split(/(?:\r?\n)+|[,，;；]+(?=\s*[^=:,，;；\r\n]+?\s*[=:])/);
  for (const chunk of chunks) {
    const trimmed = chunk.trim();
    if (!trimmed) continue;
    const eqIdx = trimmed.indexOf("=");
    const colonIdx = trimmed.indexOf(":");
    let sepIdx = -1;
    if (eqIdx > 0 && colonIdx > 0) {
      sepIdx = Math.min(eqIdx, colonIdx);
    } else if (eqIdx > 0) {
      sepIdx = eqIdx;
    } else if (colonIdx > 0) {
      sepIdx = colonIdx;
    }
    if (sepIdx <= 0) {
      errors.push(
        pick(
          `属性格式无效「${trimmed}」，请使用 key=value 或 key:value`,
          `Invalid property entry '${trimmed}'. Use key=value or key:value.`,
        ),
      );
      continue;
    }
    const key = trimmed.slice(0, sepIdx).trim();
    const val = trimmed.slice(sepIdx + 1).trim();
    if (!key || !val) {
      errors.push(
        pick(
          `属性键值不完整「${trimmed}」`,
          `Incomplete key/value pair '${trimmed}'.`,
        ),
      );
      continue;
    }
    out[key] = val;
  }
  return { props: out, errors };
}

function parseSimLinks(
  raw: string,
  defaultSource: string,
): { links: SimulateLinkChange[]; errors: string[] } {
  const out: SimulateLinkChange[] = [];
  const errors: string[] = [];
  if (!raw.trim()) return { links: out, errors };

  for (const token of raw.split(/[\r\n,，;；]+/)) {
    const cleaned = token.trim();
    if (!cleaned) continue;

    if (!cleaned.includes(":")) {
      errors.push(
        pick(
          `关系边格式无效「${cleaned}」，请使用 REL:Target 或 Source:REL:Target`,
          `Invalid link format '${cleaned}'. Use REL:Target or Source:REL:Target.`,
        ),
      );
      continue;
    }

    const parts = cleaned.split(":").map((p) => p.trim());
    if (parts.length === 2) {
      const [rel, tgt] = parts;
      if (!rel || !tgt) {
        errors.push(
          pick(`关系边定义不完整「${cleaned}」`, `Incomplete link specification '${cleaned}'.`),
        );
        continue;
      }
      if (!defaultSource) {
        errors.push(
          pick(
            `关系边「${cleaned}」缺少源实体：请填写「目标实体」或使用 Source:REL:Target 格式`,
            `Link '${cleaned}' is missing a source: enter Target Entity or use Source:REL:Target.`,
          ),
        );
        continue;
      }
      out.push({ source: defaultSource, relation_type: rel.toUpperCase(), target: tgt });
    } else if (parts.length >= 3) {
      const src = parts[0];
      const rel = parts[1];
      const tgt = parts.slice(2).join(":").trim();
      if (!src || !rel || !tgt) {
        errors.push(
          pick(`关系边定义不完整「${cleaned}」`, `Incomplete link specification '${cleaned}'.`),
        );
        continue;
      }
      out.push({ source: src, relation_type: rel.toUpperCase(), target: tgt });
    }
  }
  return { links: out, errors };
}

const runSimAction = useAsyncAction(async () => {
  const targetEnt = simEntity.value.trim();
  const parsedProps = parseSimProperties(simPropsInput.value);
  const parsedAdd = parseSimLinks(simAddLinksInput.value, targetEnt);
  const parsedRm = parseSimLinks(simRemoveLinksInput.value, targetEnt);

  const allErrors = [...parsedProps.errors, ...parsedAdd.errors, ...parsedRm.errors];
  simValidationWarnings.value = allErrors;
  if (allErrors.length) {
    toast.warning(allErrors[0]);
    return;
  }

  if (
    !targetEnt &&
    !Object.keys(parsedProps.props).length &&
    !parsedAdd.links.length &&
    !parsedRm.links.length
  ) {
    toast.warning(pick("请输入目标实体或假设变更条件", "Enter a target entity or hypothetical change."));
    return;
  }

  simResult.value = await ontologyApi.simulateChange({
    entity: targetEnt || undefined,
    object_type: simObjectType.value || undefined,
    domain: props.activeDomain || undefined,
    set_properties: parsedProps.props,
    add_links: parsedAdd.links,
    remove_links: parsedRm.links,
  });
});

function resetSimulation() {
  simEntity.value = "";
  simObjectType.value = "";
  simPropsInput.value = "";
  simAddLinksInput.value = "";
  simRemoveLinksInput.value = "";
  simValidationWarnings.value = [];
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
  if (v === "block") return pick("阻断 · BLOCK", "BLOCK");
  if (v === "warn") return pick("告警 · WARN", "WARN");
  return pick("放行 · ALLOW", "ALLOW");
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
  categoryTone: "danger" | "warning" | "info" | "brand" | "neutral";
  subBadge?: string;
  title: string;
  detail: string;
  evidence: string;
}

const newlyBreachedIds = computed(() => {
  const ids = new Set<string>();
  for (const c of simResult.value?.newly_breached_constraints ?? []) {
    if (c.constraint_id) ids.add(c.constraint_id);
  }
  return ids;
});

const simTriggeredFindings = computed<SimFindingRow[]>(() => {
  const res = simResult.value;
  if (!res) return [];
  const rows: SimFindingRow[] = [];
  const seenConstraintIds = new Set<string>();

  (res.newly_breached_constraints ?? []).forEach((c, idx) => {
    const cid = c.constraint_id || `new-breach-${idx}`;
    seenConstraintIds.add(cid);
    const ent = c.matched_entity || c.target_entity || "-";
    const prop = c.matched_property || c.target_property || "-";
    const isHard = (c.severity || "hard").toLowerCase() === "hard";
    const basePart = c.baseline_actual_value
      ? ` · ${pick("基线", "Baseline")}: ${c.baseline_actual_value}`
      : "";
    rows.push({
      id: `nc-${cid}`,
      categoryLabel: pick("新增约束违约", "New Breach"),
      categoryTone: isHard ? "danger" : "warning",
      subBadge: "NEW · " + (c.severity || "hard").toUpperCase(),
      title: `${ent}.${prop} ${c.operator} ${c.expected_value ?? ""}`,
      detail: `${pick("推演值", "Simulated")}: ${c.actual_value ?? "-"}${basePart}`,
      evidence: c.evidence_excerpt || c.explanation || "-",
    });
  });

  (res.prohibited_link_violations ?? []).forEach((v, idx) => {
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

  (res.broken_required_links ?? []).forEach((b, idx) => {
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

  (res.triggered_rules ?? []).forEach((r, idx) => {
    rows.push({
      id: `tr-${r.rule_id || idx}`,
      categoryLabel: pick("规则触发", "Triggered Rule"),
      categoryTone: "warning",
      subBadge: (r.rule_type || r.modality || "IF_THEN").toUpperCase(),
      title: r.name,
      detail: `IF ${r.condition} → ${r.action} (${r.matched_property}=${formatPropertyValue(r.simulated_value)})`,
      evidence: r.evidence_excerpt || "-",
    });
  });

  (res.degraded_margins ?? []).forEach((dm, idx) => {
    const rec = dm as Record<string, unknown>;
    const ent = String(rec.entity ?? "-");
    const prop = String(rec.property ?? "-");
    const op = String(rec.operator ?? "");
    const exp = String(rec.expected_value ?? "");
    const bVal = formatPropertyValue(rec.baseline_value);
    const sVal = formatPropertyValue(rec.simulated_value);
    const delta = rec.margin_delta !== undefined && rec.margin_delta !== null ? String(rec.margin_delta) : "";
    rows.push({
      id: `dm-${String(rec.constraint_id ?? idx)}`,
      categoryLabel: pick("裕度退化", "Degraded Margin"),
      categoryTone: "warning",
      subBadge: delta ? `Δ ${delta}` : undefined,
      title: `${ent}.${prop} ${op} ${exp}`.trim(),
      detail: `${pick("基线", "Baseline")}: ${bVal} → ${pick("推演", "Simulated")}: ${sVal}`,
      evidence: String(rec.constraint_name ?? "-"),
    });
  });

  (res.soft_warnings ?? []).forEach((w, idx) => {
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

const preExistingBreaches = computed<SimFindingRow[]>(() => {
  const res = simResult.value;
  if (!res?.all_breached_constraints?.length) return [];
  return res.all_breached_constraints
    .filter((c) => !c.constraint_id || !newlyBreachedIds.value.has(c.constraint_id))
    .map((c, idx) => {
      const ent = c.matched_entity || c.target_entity || "-";
      const prop = c.matched_property || c.target_property || "-";
      return {
        id: `pre-${c.constraint_id || idx}`,
        categoryLabel: pick("基线已有违约", "Pre-existing"),
        categoryTone: "neutral" as const,
        subBadge: (c.severity || "hard").toUpperCase(),
        title: `${ent}.${prop} ${c.operator} ${c.expected_value ?? ""}`,
        detail: `${pick("当前值", "Current")}: ${c.actual_value ?? "-"}`,
        evidence: c.evidence_excerpt || c.explanation || "-",
      };
    });
});

const simColumns = computed<DataListColumn[]>(() => [
  { key: "category", label: pick("护栏类型", "Guardrail"), width: "175px", nowrap: true },
  { key: "detail", label: pick("触发项与推演对比", "Triggered Rule / Breach"), width: "minmax(250px, 1.8fr)" },
  { key: "evidence", label: pick("制度依据", "Provenance"), width: "minmax(180px, 1.2fr)" },
]);

/* ---------- 3. Duplicate Entity Discovery & Merge Governance ---------- */
const dupMinScore = ref(0.78);
const duplicatesRes = ref<EntityDuplicatesResponse | null>(null);
const inFlightEntityIds = ref<Set<string>>(new Set());
const mergingPairKey = ref("");

const loadDuplicatesAction = useAsyncAction(async () => {
  duplicatesRes.value = await ontologyApi.listEntityDuplicates(dupMinScore.value, 50);
});

watch(mode, (nextMode) => {
  if (nextMode === "duplicates") {
    loadDuplicatesAction.run();
  }
});

function isPairLocked(item: EntityDuplicateCandidate): boolean {
  return inFlightEntityIds.value.has(item.source_id) || inFlightEntityIds.value.has(item.target_id);
}

function swapDuplicateDirection(item: EntityDuplicateCandidate) {
  const prevSrcId = item.source_id;
  const prevSrcName = item.source_name;
  const prevSrcType = item.source_type;
  item.source_id = item.target_id;
  item.source_name = item.target_name;
  item.source_type = item.target_type;
  item.target_id = prevSrcId;
  item.target_name = prevSrcName;
  item.target_type = prevSrcType;
}

function inspectCandidateEntity(id: string, name: string, entityType: string) {
  const found = ontologyStore.entities.find((e) => e.id === id);
  emit("select-object", {
    rid: `ri.doc-tor.object.${found?.entity_type || entityType}.${id}`,
    id,
    object_type: found?.entity_type || entityType,
    name: found?.name || name,
    domains: [],
    aliases: found?.aliases ?? [],
    summary: found?.summary ?? "",
    properties: found?.properties ?? {},
    source_doc_ids: found?.source_doc_ids ?? found?.source_document_ids ?? [],
    provenance: [],
  });
}

async function handleMerge(item: EntityDuplicateCandidate) {
  if (isPairLocked(item)) return;
  const ok = window.confirm(
    pick(
      `确认永久合并实体「${item.source_name}」→「${item.target_name}」？源实体将被删除并重连全部关系与事实。`,
      `Permanently merge '${item.source_name}' into '${item.target_name}'? The source entity will be deleted and all links/facts rewired.`,
    ),
  );
  if (!ok) return;

  const pairKey = `${item.source_id}:${item.target_id}`;
  mergingPairKey.value = pairKey;
  const nextLocked = new Set(inFlightEntityIds.value);
  nextLocked.add(item.source_id);
  nextLocked.add(item.target_id);
  inFlightEntityIds.value = nextLocked;

  try {
    await ontologyApi.mergeEntities(item.source_id, item.target_id);
    toast.success(
      pick(
        `已合并「${item.source_name}」→「${item.target_name}」`,
        `Merged '${item.source_name}' into '${item.target_name}'.`,
      ),
    );
    emit("merged", { sourceId: item.source_id, targetId: item.target_id });
    await loadDuplicatesAction.run();
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    const cleaned = new Set(inFlightEntityIds.value);
    cleaned.delete(item.source_id);
    cleaned.delete(item.target_id);
    inFlightEntityIds.value = cleaned;
    if (mergingPairKey.value === pairKey) {
      mergingPairKey.value = "";
    }
  }
}

const dupColumns = computed<DataListColumn[]>(() => [
  { key: "pair", label: pick("源实体（将被合并）→ 目标实体（保留）", "Source → Target"), width: "minmax(250px, 1.9fr)" },
  { key: "recommended", label: pick("推荐类型", "Recommended Type"), width: "120px", nowrap: true },
  { key: "reason", label: pick("相似度与原因", "Similarity & Reason"), width: "minmax(180px, 1.2fr)" },
  { key: "actions", label: pick("操作", "Actions"), width: "150px", align: "right", nowrap: true },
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

          <div class="f-field f-field-sm-wide">
            <label for="sim-type-sel" class="f-label">{{ pick("对象类型（可选）", "ObjectType (opt)") }}</label>
            <select id="sim-type-sel" v-model="simObjectType" name="object_type" class="f-select">
              <option value="">{{ pick("自动识别", "Auto") }}</option>
              <option v-for="ot in objectTypes" :key="ot.name" :value="ot.name">{{ ot.name }}</option>
            </select>
          </div>
        </div>

        <div class="f-field">
          <label for="sim-props-in" class="f-label">
            {{ pick("属性假设 (key=value 或 key:value，支持多行或逗号分隔)", "Hypothetical Properties (key=value or key:value, multi-line or comma-separated)") }}
          </label>
          <textarea
            id="sim-props-in"
            v-model="simPropsInput"
            name="set_properties"
            rows="3"
            class="f-textarea"
            autocorrect="off"
            autocapitalize="none"
            spellcheck="false"
            :placeholder="pick('如：\n支付延迟=240ms\ncet1_ratio: 11.5%', 'e.g.\npayment_latency=240ms\ncet1_ratio: 11.5%')"
          />
        </div>

        <div class="f-query-row">
          <div class="f-field">
            <label for="sim-add-links-in" class="f-label">
              {{ pick("新增关系边 (REL:Target 或 Source:REL:Target)", "Add Links (REL:Target or Source:REL:Target)") }}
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
              {{ pick("移除关系边 (REL:Target 或 Source:REL:Target)", "Remove Links (REL:Target or Source:REL:Target)") }}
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

        <div v-if="simValidationWarnings.length" class="f-warn-box" role="alert">
          <div v-for="(msg, i) in simValidationWarnings" :key="i" class="f-warn-line">• {{ msg }}</div>
        </div>
      </form>

      <template v-if="simResult">
        <div v-if="simResult.entity?.hypothetical" class="f-warn-box" role="alert">
          <FluentBadge tone="warning">{{ pick("虚拟实体警告", "Hypothetical Entity") }}</FluentBadge>
          <span>
            {{
              pick(
                `知识库中未匹配到实体「${simResult.entity.name || simEntity}」，本次按虚拟新实体推演，请核对实体名称拼写。`,
                `Entity '${simResult.entity.name || simEntity}' was not found in the KB; simulated as a hypothetical entity. Verify spelling.`,
              )
            }}
          </span>
        </div>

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

        <FluentDataList :items="simTriggeredFindings" :columns="simColumns">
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
              :title="pick('本次假设变更未触发任何新护栏违规', 'No new guardrails triggered by this change')"
              :description="pick('未产生新增红线违约、禁连/必连违规、裕度退化或条件规则告警。', 'No newly breached constraints, link violations, degraded margins, or conditional rules triggered.')"
            />
          </template>
        </FluentDataList>

        <section v-if="preExistingBreaches.length" class="f-preexisting-sec">
          <div class="f-preexisting-head">
            <FluentBadge tone="neutral">
              {{ pick(`知识库基线已有违约 (${preExistingBreaches.length})`, `Pre-existing KB Breaches (${preExistingBreaches.length})`) }}
            </FluentBadge>
            <span class="f-sub">
              {{ pick("以下违约在推演前已存在于知识库基线中，并非本次假设变更导致。", "Already breached in the KB baseline prior to this hypothetical change.") }}
            </span>
          </div>
          <FluentDataList :items="preExistingBreaches" :columns="simColumns" dense>
            <template #cell-category="{ item }">
              <div class="f-chip-row">
                <FluentBadge tone="neutral">{{ item.categoryLabel }}</FluentBadge>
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
          </FluentDataList>
        </section>
      </template>
    </template>

    <!-- Mode 2: Composable Chained ObjectSet Pipeline -->
    <OntologyPipelineSubpanel
      v-else-if="mode === 'pipeline'"
      :active-domain="activeDomain"
      :object-types="objectTypes"
      :link-types="linkTypes"
      @select-object="emit('select-object', $event)"
    />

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
            <button
              type="button"
              class="f-ent-link"
              @click="inspectCandidateEntity(item.source_id, item.source_name, item.source_type)"
            >
              {{ item.source_name }}
            </button>
            <FluentBadge tone="neutral">{{ item.source_type }}</FluentBadge>
            <span>→</span>
            <button
              type="button"
              class="f-ent-link"
              @click="inspectCandidateEntity(item.target_id, item.target_name, item.target_type)"
            >
              {{ item.target_name }}
            </button>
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
          <div class="f-row-actions">
            <FluentButton
              type="button"
              size="sm"
              appearance="subtle"
              :disabled="isPairLocked(item)"
              :title="pick('互换源与目标方向', 'Swap source and target')"
              @click.stop="swapDuplicateDirection(item)"
            >
              ⇄ {{ pick("互换", "Swap") }}
            </FluentButton>
            <FluentButton
              type="button"
              size="sm"
              appearance="primary"
              :loading="mergingPairKey === `${item.source_id}:${item.target_id}`"
              :disabled="isPairLocked(item)"
              @click.stop="handleMerge(item)"
            >
              {{ pick("合并", "Merge") }}
            </FluentButton>
          </div>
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
.f-form-btns,
.f-row-actions {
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
  flex: 1 1 180px;
}

.f-field-sm-wide {
  flex: 0 1 190px;
  min-inline-size: 150px;
}

.f-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-select-inline {
  width: auto;
  min-inline-size: 90px;
}

.f-warn-box {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-medium);
  background: var(--color-status-warning-bg);
  color: var(--color-neutral-foreground-1);
  font-size: var(--font-size-200);
}

.f-warn-line {
  line-height: 1.45;
}

.f-verdict-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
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

.f-preexisting-sec {
  display: flex;
  flex-direction: column;
  gap: var(--space-xs);
  margin-top: var(--space-xs);
}

.f-preexisting-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-ent-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--color-brand-foreground-1);
  font: inherit;
  font-weight: var(--font-weight-semibold);
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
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
</style>
