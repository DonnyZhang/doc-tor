<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type {
  EntityInstance,
  EntityNeighborsResponse,
  EntityTimelinePoint,
  EntityTimelineResponse,
  RelationLink,
} from "@/types/api";
import { formatPropertyValue } from "@/utils/format";

const props = defineProps<{
  open: boolean;
  entity: EntityInstance | null;
  neighbors: EntityNeighborsResponse | null;
  loadingNeighbors: boolean;
  entityMap: Map<string, EntityInstance>;
  refreshKey?: number;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "edit"): void;
  (e: "delete", entity: EntityInstance): void;
  (e: "delete-link", linkId: string): void;
  (e: "select-entity", entityId: string): void;
}>();

const { pick } = useI18n();

const timeline = ref<EntityTimelineResponse | null>(null);
const timelineLoading = ref(false);
const timelineError = ref<string | null>(null);
const selectedPropertyKey = ref("");
const availablePropertyKeys = ref<string[]>([]);
let timelineSeq = 0;

function extractSeriesKeys(tl: EntityTimelineResponse): string[] {
  const keys = new Set<string>();
  for (const k of Object.keys(tl.series ?? {})) keys.add(k);
  for (const k of Object.keys(tl.properties ?? {})) keys.add(k);
  for (const tr of tl.trajectories ?? []) {
    if (tr.property_key) keys.add(tr.property_key);
  }
  return Array.from(keys).sort((a, b) => a.localeCompare(b));
}

async function fetchTimeline(entityId: string, propertyKey?: string) {
  const seq = ++timelineSeq;
  timelineLoading.value = true;
  timelineError.value = null;
  try {
    const resp = await ontologyApi.getObjectTimeline(entityId, propertyKey || undefined);
    if (seq !== timelineSeq || props.entity?.id !== entityId) return;
    timeline.value = resp;
    if (!propertyKey) {
      availablePropertyKeys.value = extractSeriesKeys(resp);
    }
  } catch (err) {
    if (seq !== timelineSeq || props.entity?.id !== entityId) return;
    timeline.value = null;
    timelineError.value = err instanceof Error ? err.message : String(err);
  } finally {
    if (seq === timelineSeq) {
      timelineLoading.value = false;
    }
  }
}

watch(
  () => [props.open, props.entity?.id] as const,
  ([isOpen, entityId], oldVal) => {
    const prevId = oldVal?.[1];
    if (entityId !== prevId) {
      selectedPropertyKey.value = "";
      availablePropertyKeys.value = [];
      timeline.value = null;
      timelineError.value = null;
    }
    if (!isOpen || !entityId) {
      timelineLoading.value = false;
      return;
    }
    fetchTimeline(entityId, selectedPropertyKey.value || undefined);
  },
  { immediate: true },
);

watch(selectedPropertyKey, (key) => {
  if (props.open && props.entity?.id) {
    fetchTimeline(props.entity.id, key || undefined);
  }
});

watch(
  () => props.refreshKey,
  (val, oldVal) => {
    if (val && val !== oldVal && props.open && props.entity?.id) {
      fetchTimeline(props.entity.id, selectedPropertyKey.value || undefined);
    }
  },
);

const aliases = computed(() => (props.entity?.aliases ?? []).filter(Boolean));

const provenanceDocs = computed<Array<{ id: string; label: string }>>(() => {
  const seen = new Map<string, string>();
  for (const p of timeline.value?.entity?.provenance ?? []) {
    if (p.document_id) seen.set(p.document_id, p.title || p.document_id);
  }
  const ids = props.entity?.source_doc_ids ?? props.entity?.source_document_ids ?? [];
  for (const docId of ids) {
    if (docId && !seen.has(docId)) {
      seen.set(docId, docId);
    }
  }
  return Array.from(seen.entries()).map(([id, label]) => ({ id, label }));
});

const propRows = computed(() =>
  Object.entries(props.entity?.properties ?? {}).map(([k, v]) => ({
    id: k,
    key: k,
    value: formatPropertyValue(v),
  })),
);

const timelineRows = computed(() => {
  const tl = timeline.value;
  if (!tl) return [];

  const seriesMap: Record<string, EntityTimelinePoint[]> =
    (tl.series && Object.keys(tl.series).length ? tl.series : undefined) ??
    (tl.properties && Object.keys(tl.properties).length ? tl.properties : undefined) ??
    Object.fromEntries((tl.trajectories ?? []).map((t) => [t.property_key, t.points]));

  const orderedSeries = Object.entries(seriesMap).sort(([keyA, ptsA], [keyB, ptsB]) => {
    const aList = ptsA || [];
    const bList = ptsB || [];
    const aHasDelta = aList.some((p) => p.delta !== undefined && p.delta !== null) ? 1 : 0;
    const bHasDelta = bList.some((p) => p.delta !== undefined && p.delta !== null) ? 1 : 0;
    if (aHasDelta !== bHasDelta) return bHasDelta - aHasDelta;
    const aMulti = aList.length >= 2 ? 1 : 0;
    const bMulti = bList.length >= 2 ? 1 : 0;
    if (aMulti !== bMulti) return bMulti - aMulti;
    if (aList.length !== bList.length) return bList.length - aList.length;
    return keyA.localeCompare(keyB);
  });

  const rows: Array<{
    id: string;
    period: string;
    propertyKey: string;
    value: string;
    hasDelta: boolean;
    deltaText: string;
    deltaTone: "info" | "warning" | "neutral";
  }> = [];

  let idx = 0;
  for (const [groupKey, points] of orderedSeries) {
    for (const pt of points || []) {
      const period = pt.effective_period || pt.period || pt.as_of || "latest";
      const valStr =
        pt.value !== undefined && pt.value !== null && pt.value !== ""
          ? formatPropertyValue(pt.value)
          : pt.num_value !== undefined && pt.num_value !== null
            ? `${pt.num_value}${pt.unit || ""}`
            : "-";
      const d = pt.delta;
      const pct = pt.pct_change ?? pt.delta_pct;
      const hasDelta = d !== undefined && d !== null;
      let deltaText = "-";
      let deltaTone: "info" | "warning" | "neutral" = "neutral";
      if (hasDelta) {
        const sign = d > 0 ? "+" : "";
        const unitSuffix = pt.unit || "";
        const pctSuffix =
          pct !== undefined && pct !== null ? ` (${pct > 0 ? "+" : ""}${pct}%)` : "";
        deltaText = `${sign}${d}${unitSuffix}${pctSuffix}`;
        deltaTone = d > 0 ? "info" : d < 0 ? "warning" : "neutral";
      }
      rows.push({
        id: pt.fact_id || `${groupKey}-${period}-${idx}`,
        period,
        propertyKey: pt.property_key || groupKey,
        value: valStr,
        hasDelta,
        deltaText,
        deltaTone,
      });
      idx += 1;
    }
  }
  return rows;
});

interface NeighborLinkRow extends RelationLink {
  isDirect: boolean;
}

const neighborLinkRows = computed<NeighborLinkRow[]>(() => {
  const curId = props.entity?.id;
  const raw = props.neighbors?.links ?? [];
  return raw
    .map((lk) => ({
      ...lk,
      isDirect: Boolean(
        curId && (lk.source_entity_id === curId || lk.target_entity_id === curId),
      ),
    }))
    .sort((a, b) => Number(b.isDirect) - Number(a.isDirect));
});

function linkStatusTone(status?: string): "success" | "warning" | "danger" | "info" | "brand" | "neutral" {
  const s = (status || "active").toLowerCase();
  if (s === "prohibited") return "danger";
  if (s === "conditional") return "warning";
  if (s === "required") return "brand";
  if (s === "active") return "success";
  if (s === "planned") return "info";
  return "neutral";
}

function confirmDeleteLink(link: NeighborLinkRow) {
  const srcName = props.entityMap.get(link.source_entity_id)?.name || link.source_entity_id;
  const tgtName = props.entityMap.get(link.target_entity_id)?.name || link.target_entity_id;
  const ok = window.confirm(
    pick(
      `确认移除关系「${srcName} -[${link.relation_type}]-> ${tgtName}」？`,
      `Remove link '${srcName} -[${link.relation_type}]-> ${tgtName}'?`,
    ),
  );
  if (ok) {
    emit("delete-link", link.id);
  }
}

const propColumns = computed<DataListColumn[]>(() => [
  { key: "key", label: pick("属性", "Property"), width: "180px" },
  { key: "value", label: pick("值", "Value"), width: "minmax(160px, 1fr)", align: "right" },
]);

const timelineColumns = computed<DataListColumn[]>(() => [
  { key: "period", label: pick("报告期", "Period"), width: "108px", nowrap: true },
  { key: "propertyKey", label: pick("属性", "Property"), width: "minmax(140px, 1.2fr)" },
  { key: "value", label: pick("值", "Value"), width: "minmax(120px, 1.1fr)", align: "right" },
  { key: "delta", label: pick("环比变动", "Delta"), width: "minmax(130px, 0.95fr)", align: "right", nowrap: true },
]);

const neighborColumns = computed<DataListColumn[]>(() => [
  { key: "edge", label: pick("关联关系与状态", "Relation & Status"), width: "minmax(240px, 1.9fr)" },
  { key: "actions", label: pick("操作", "Action"), width: "76px", align: "right", nowrap: true },
]);
</script>

<template>
  <FluentDrawer
    :open="open"
    size="lg"
    :title="entity?.name || ''"
    :subtitle="entity?.entity_type"
    @update:open="emit('update:open', $event)"
  >
    <template #header-actions>
      <FluentButton v-if="entity" type="button" size="sm" appearance="subtle" @click="emit('edit')">
        {{ pick("编辑", "Edit") }}
      </FluentButton>
      <FluentButton v-if="entity" type="button" size="sm" appearance="danger" @click="emit('delete', entity)">
        {{ pick("删除", "Delete") }}
      </FluentButton>
    </template>

    <div v-if="entity" class="f-detail-stack">
      <div class="f-detail-intro">
        <p class="f-detail-summary">{{ entity.summary || pick("暂无摘要", "No summary") }}</p>

        <div v-if="aliases.length" class="f-meta-row">
          <span class="f-meta-label">{{ pick("别名", "Aliases") }}:</span>
          <FluentBadge v-for="al in aliases" :key="al" tone="neutral">{{ al }}</FluentBadge>
        </div>

        <div v-if="provenanceDocs.length" class="f-meta-row">
          <span class="f-meta-label">{{ pick("来源文档", "Provenance") }}:</span>
          <FluentBadge
            v-for="doc in provenanceDocs"
            :key="doc.id"
            tone="info"
            :title="doc.id"
          >
            {{ doc.label }}
          </FluentBadge>
        </div>
      </div>

      <section v-if="timelineLoading || timelineError || timelineRows.length || availablePropertyKeys.length" class="f-detail-sec">
        <div class="f-detail-head-row">
          <h3 class="f-detail-heading">{{ pick("多期属性轨迹", "Property Timeline") }}</h3>
          <div class="f-tl-tools">
            <select
              v-if="availablePropertyKeys.length"
              v-model="selectedPropertyKey"
              class="f-select f-tl-select"
              :aria-label="pick('按属性筛选多期轨迹', 'Filter timeline by property')"
            >
              <option value="">{{ pick("全部属性", "All properties") }}</option>
              <option v-for="pk in availablePropertyKeys" :key="pk" :value="pk">{{ pk }}</option>
            </select>
            <div v-if="timeline?.periods?.length" class="f-period-badges">
              <FluentBadge v-for="p in timeline.periods" :key="p" tone="info">{{ p }}</FluentBadge>
            </div>
          </div>
        </div>

        <FluentEmptyState
          v-if="timelineError"
          :title="pick('属性轨迹加载失败', 'Failed to load property timeline')"
          :description="timelineError"
        >
          <template #action>
            <FluentButton
              type="button"
              size="sm"
              appearance="primary"
              @click="fetchTimeline(entity.id, selectedPropertyKey || undefined)"
            >
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
        </FluentEmptyState>

        <FluentEmptyState
          v-else-if="timelineLoading && !timelineRows.length"
          :title="pick('正在加载多期属性轨迹...', 'Loading property timeline...')"
        />

        <FluentDataList v-else :items="timelineRows" :columns="timelineColumns" dense>
          <template #cell-period="{ item }">
            <FluentBadge :tone="item.period === 'latest' ? 'neutral' : 'info'">
              {{ item.period }}
            </FluentBadge>
          </template>
          <template #cell-propertyKey="{ item }">
            <span>{{ item.propertyKey }}</span>
          </template>
          <template #cell-value="{ item }">
            <strong class="f-tl-val">{{ item.value }}</strong>
          </template>
          <template #cell-delta="{ item }">
            <FluentBadge v-if="item.hasDelta" :tone="item.deltaTone">
              {{ item.deltaText }}
            </FluentBadge>
            <span v-else class="f-muted">-</span>
          </template>
          <template #empty>
            <FluentEmptyState :title="pick('该属性暂无历史记录', 'No timeline records for this property')" />
          </template>
        </FluentDataList>
      </section>

      <section v-if="propRows.length" class="f-detail-sec">
        <h3 class="f-detail-heading">{{ pick("实体属性", "Properties") }}</h3>
        <FluentDataList :items="propRows" :columns="propColumns" dense hide-header>
          <template #cell-key="{ item }">
            <span class="f-muted">{{ item.key }}</span>
          </template>
          <template #cell-value="{ item }">
            <strong class="f-tl-val">{{ item.value }}</strong>
          </template>
        </FluentDataList>
      </section>

      <section class="f-detail-sec">
        <h3 class="f-detail-heading">{{ pick("邻接关系", "Connected Links") }}</h3>
        <FluentDataList :items="neighborLinkRows" :columns="neighborColumns" dense>
          <template #cell-edge="{ item }">
            <div class="f-edge-row">
              <FluentBadge :tone="item.isDirect ? 'brand' : 'neutral'">
                {{ item.isDirect ? pick("直接", "Direct") : pick("2跳", "2-hop") }}
              </FluentBadge>
              <button
                v-if="item.source_entity_id !== entity.id"
                type="button"
                class="f-ent-link"
                @click="emit('select-entity', item.source_entity_id)"
              >
                {{ entityMap.get(item.source_entity_id)?.name || item.source_entity_id }}
              </button>
              <strong v-else>{{ entityMap.get(item.source_entity_id)?.name || item.source_entity_id }}</strong>
              <code class="f-rel-code">{{ item.relation_type }}</code>
              <button
                v-if="item.target_entity_id !== entity.id"
                type="button"
                class="f-ent-link"
                @click="emit('select-entity', item.target_entity_id)"
              >
                {{ entityMap.get(item.target_entity_id)?.name || item.target_entity_id }}
              </button>
              <strong v-else>{{ entityMap.get(item.target_entity_id)?.name || item.target_entity_id }}</strong>
              <FluentBadge :tone="linkStatusTone(item.status)" :strike="item.status === 'deprecated'">
                {{ item.status || "active" }}
              </FluentBadge>
            </div>
            <div v-if="item.condition" class="f-edge-cond">IF: {{ item.condition }}</div>
          </template>
          <template #cell-actions="{ item }">
            <FluentButton type="button" size="sm" appearance="subtle" @click="confirmDeleteLink(item)">
              {{ pick("移除", "Remove") }}
            </FluentButton>
          </template>
          <template #empty>
            <FluentEmptyState
              :title="loadingNeighbors ? pick('加载关联关系...', 'Loading relations...') : pick('暂无关联关系', 'No linked relations')"
            />
          </template>
        </FluentDataList>
      </section>
    </div>
  </FluentDrawer>
</template>

<style scoped>
.f-detail-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-xl);
}

.f-detail-intro {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-detail-summary {
  margin: 0;
  font-size: var(--font-size-300);
  color: var(--color-neutral-foreground-2);
  line-height: 1.55;
}

.f-meta-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-meta-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
}

.f-detail-sec {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-detail-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-tl-tools {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-tl-select {
  width: auto;
  min-inline-size: 130px;
  min-block-size: 28px;
  padding-block: 3px;
  font-size: var(--font-size-200);
}

.f-period-badges {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.f-detail-heading {
  margin: 0;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
}

.f-muted {
  color: var(--color-neutral-foreground-3);
}

.f-tl-val {
  display: inline-block;
  max-width: 100%;
  font-variant-numeric: tabular-nums;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.f-edge-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-edge-cond {
  margin-top: 3px;
  font-size: var(--font-size-200);
  color: var(--color-status-warning-fg);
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

.f-ent-link:hover {
  color: var(--color-brand-background-hover);
}

.f-rel-code {
  margin-inline: 2px;
}
</style>
