<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { documentsApi } from "@/api/modules/documents";
import ComplianceScorecard from "@/components/documents/ComplianceScorecard.vue";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentCard from "@/components/ui/FluentCard.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { ComplianceReport, DocumentDissection, EntityInstance } from "@/types/api";
import { copyToClipboard } from "@/utils/format";

const props = defineProps<{
  open: boolean;
  documentId: string | null;
  documentTitle: string;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
}>();

const { pick, t } = useI18n();
const toast = useToast();

const activeTab = ref("compliance");
const dissection = ref<DocumentDissection | null>(null);
const compliance = ref<ComplianceReport | null>(null);

const loadAction = useAsyncAction(async (docId: string) => {
  const [dis, comp] = await Promise.all([
    documentsApi.getDissection(docId),
    documentsApi.evaluateDocument(docId),
  ]);
  dissection.value = dis;
  compliance.value = comp;
});

watch(
  () => [props.open, props.documentId] as const,
  ([isOpen, docId]) => {
    if (isOpen && docId) {
      activeTab.value = "compliance";
      dissection.value = null;
      compliance.value = null;
      loadAction.run(docId);
    }
  },
);

const entityMap = computed(() => {
  const map = new Map<string, EntityInstance>();
  for (const ent of dissection.value?.entities ?? []) {
    map.set(ent.id, ent);
  }
  return map;
});

const tabs = computed<PivotTab[]>(() => [
  {
    id: "compliance",
    label: pick("合规打分卡", "Compliance"),
    count: compliance.value?.grade ?? "-",
  },
  {
    id: "entities",
    label: pick("实体与属性", "Entities"),
    count: dissection.value?.entities.length ?? 0,
  },
  {
    id: "links",
    label: pick("Link 状态", "Links"),
    count: dissection.value?.links.length ?? 0,
  },
  {
    id: "rules",
    label: pick("规则与约束", "Rules"),
    count: (dissection.value?.rules.length ?? 0) + (dissection.value?.constraints.length ?? 0),
  },
]);

const linkColumns = computed<DataListColumn[]>(() => [
  { key: "relation", label: pick("实体关系 Link", "Relation"), width: "minmax(220px, 1.8fr)" },
  { key: "status", label: pick("状态", "Status"), width: "110px", align: "right", nowrap: true },
]);

const ruleColumns = computed<DataListColumn[]>(() => [
  { key: "modality", label: pick("模态", "Modality"), width: "100px", nowrap: true },
  { key: "rule", label: pick("业务规则与条件", "Rule & Condition"), width: "minmax(240px, 2fr)" },
]);

const constraintColumns = computed<DataListColumn[]>(() => [
  { key: "severity", label: pick("级别", "Severity"), width: "86px", nowrap: true },
  { key: "target", label: pick("目标实体与属性", "Target"), width: "minmax(180px, 1.4fr)" },
  { key: "expr", label: pick("约束表达式", "Expression"), width: "minmax(130px, 1fr)", align: "right", nowrap: true },
]);

function linkTone(status?: string): BadgeTone {
  switch (status) {
    case "active":
      return "success";
    case "required":
      return "brand";
    case "conditional":
    case "pending":
      return "warning";
    case "prohibited":
      return "danger";
    default:
      return "neutral";
  }
}

async function copyJson() {
  if (!dissection.value) return;
  await copyToClipboard(JSON.stringify({ dissection: dissection.value, compliance: compliance.value }, null, 2));
  toast.success(t("copied"));
}
</script>

<template>
  <FluentDrawer
    drawer-id="dissect-dialog"
    :open="open"
    size="lg"
    :title="documentTitle || pick('文档本体剖析', 'Document Dissection')"
    :subtitle="pick('四维本体剖析与监管约束安全垫评估', '4-dimension ontology dissection & compliance evaluation')"
    @update:open="emit('update:open', $event)"
  >
    <template #header-actions>
      <FluentButton v-if="dissection" size="sm" appearance="secondary" @click="copyJson">
        {{ pick("复制 JSON", "Copy JSON") }}
      </FluentButton>
    </template>

    <div v-if="loadAction.loading.value" class="f-drawer-loading">
      <FluentEmptyState
        :title="pick('正在剖析文档本体与合规指标...', 'Dissecting ontology & evaluating compliance...')"
      />
    </div>

    <div v-else-if="dissection && compliance" class="f-dissect-body">
      <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('剖析维度', 'Dissection dimensions')" />

      <div v-if="activeTab === 'compliance'" class="f-dissect-pane">
        <ComplianceScorecard :report="compliance" :notify-alerts="true" />
      </div>

      <div v-else-if="activeTab === 'entities'" class="f-dissect-pane">
        <div v-if="dissection.entities.length" class="f-prop-grid">
          <FluentCard v-for="ent in dissection.entities" :key="ent.id" padding="sm">
            <div class="f-ent-head">
              <strong>{{ ent.name }}</strong>
              <FluentBadge tone="brand">{{ ent.entity_type }}</FluentBadge>
            </div>
            <div v-if="Object.keys(ent.properties || {}).length" class="f-kv-list" role="list">
              <div
                v-for="(val, key) in ent.properties"
                :key="String(key)"
                class="f-kv-row"
                role="listitem"
              >
                <span class="f-kv-k">{{ key }}</span>
                <span class="f-kv-v">{{ val }}</span>
              </div>
            </div>
            <div v-else class="f-ent-summary">{{ ent.summary || "-" }}</div>
          </FluentCard>
        </div>
        <FluentEmptyState v-else :title="pick('未抽取到实体', 'No entities extracted')" />
      </div>

      <div v-else-if="activeTab === 'links'" class="f-dissect-pane">
        <FluentDataList
          :items="dissection.links"
          :columns="linkColumns"
          :aria-label="pick('有状态关系 Link 列表', 'Stateful links data list')"
        >
          <template #cell-relation="{ item }">
            <div class="f-link-expr">
              <strong>{{ entityMap.get(item.source_entity_id)?.name || item.source_entity_id }}</strong>
              <code class="f-rel-code">{{ item.relation_type }}</code>
              <strong>{{ entityMap.get(item.target_entity_id)?.name || item.target_entity_id }}</strong>
            </div>
            <div v-if="item.condition" class="f-link-cond">IF ({{ item.condition }})</div>
            <div v-if="item.evidence_excerpt" class="f-link-ev">{{ item.evidence_excerpt }}</div>
          </template>
          <template #cell-status="{ item }">
            <FluentBadge :tone="linkTone(item.status)" :strike="item.status === 'deprecated'">
              {{ item.status || "active" }}
            </FluentBadge>
          </template>
          <template #empty>
            <FluentEmptyState :title="pick('未抽取到有状态关系 Link', 'No stateful links extracted')" />
          </template>
        </FluentDataList>
      </div>

      <div v-else class="f-dissect-pane f-rules-pane">
        <div class="f-sub-block">
          <h3 class="f-sub-title">{{ pick("业务规则", "Business Rules") }} ({{ dissection.rules.length }})</h3>
          <FluentDataList :items="dissection.rules" :columns="ruleColumns" dense>
            <template #cell-modality="{ item }">
              <FluentBadge :tone="item.modality === 'FORBIDDEN' ? 'danger' : 'brand'">
                {{ item.modality }}
              </FluentBadge>
            </template>
            <template #cell-rule="{ item }">
              <div class="f-rule-title">{{ item.name }}</div>
              <div class="f-rule-expr">
                <span v-if="item.condition">IF ({{ item.condition }}) ⇒ </span>{{ item.action }}
              </div>
            </template>
            <template #empty>
              <FluentEmptyState :title="pick('未抽取到规则', 'No rules extracted')" />
            </template>
          </FluentDataList>
        </div>

        <div class="f-sub-block">
          <h3 class="f-sub-title">{{ pick("监管与数值约束", "Constraints") }} ({{ dissection.constraints.length }})</h3>
          <FluentDataList :items="dissection.constraints" :columns="constraintColumns" dense>
            <template #cell-severity="{ item }">
              <FluentBadge :tone="item.severity === 'hard' ? 'danger' : 'warning'">
                {{ item.severity }}
              </FluentBadge>
            </template>
            <template #cell-target="{ item }">
              <div class="f-rule-title">{{ item.target_property }}</div>
              <div class="f-ent-summary">{{ item.target_entity }}</div>
            </template>
            <template #cell-expr="{ item }">
              <code class="f-num">{{ item.operator }} {{ item.value }}</code>
            </template>
            <template #empty>
              <FluentEmptyState :title="pick('未抽取到约束', 'No constraints extracted')" />
            </template>
          </FluentDataList>
        </div>
      </div>
    </div>
  </FluentDrawer>
</template>

<style scoped>
.f-dissect-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-dissect-pane {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-prop-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: var(--space-m);
}

.f-ent-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  margin-bottom: var(--space-s);
}

.f-kv-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.f-kv-row {
  display: flex;
  justify-content: space-between;
  gap: var(--space-s);
  font-size: var(--font-size-200);
  border-top: 1px solid var(--color-neutral-stroke-3);
  padding-top: 5px;
}

.f-kv-k {
  color: var(--color-neutral-foreground-3);
}

.f-kv-v {
  color: var(--color-neutral-foreground-1);
  font-weight: var(--font-weight-semibold);
  text-align: right;
  word-break: break-word;
}

.f-ent-summary {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-link-expr {
  font-size: var(--font-size-300);
  line-height: 1.45;
}

.f-rel-code {
  margin-inline: 6px;
}

.f-link-cond {
  margin-top: 4px;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-status-warning-fg);
}

.f-link-ev {
  margin-top: 4px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  line-height: 1.45;
}

.f-sub-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-sub-title {
  margin: 0;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-rule-title {
  font-weight: var(--font-weight-semibold);
}

.f-rule-expr {
  margin-top: 2px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}
</style>
