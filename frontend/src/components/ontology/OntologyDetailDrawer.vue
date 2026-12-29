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
} from "@/types/api";

const props = defineProps<{
  open: boolean;
  entity: EntityInstance | null;
  neighbors: EntityNeighborsResponse | null;
  loadingNeighbors: boolean;
  entityMap: Map<string, EntityInstance>;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "edit"): void;
  (e: "delete", entity: EntityInstance): void;
  (e: "delete-link", linkId: string): void;
}>();

const { pick } = useI18n();

const timeline = ref<EntityTimelineResponse | null>(null);

watch(
  () => [props.open, props.entity?.id] as const,
  async ([isOpen, entityId]) => {
    if (!isOpen || !entityId) {
      timeline.value = null;
      return;
    }
    timeline.value = null;
    try {
      const resp = await ontologyApi.getObjectTimeline(entityId);
      if (props.entity?.id === entityId) {
        timeline.value = resp;
      }
    } catch {
      if (props.entity?.id === entityId) {
        timeline.value = null;
      }
    }
  },
  { immediate: true },
);

const propRows = computed(() =>
  Object.entries(props.entity?.properties ?? {}).map(([k, v]) => ({
    id: k,
    key: k,
    value: String(v ?? "-"),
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
        pt.value !== undefined && pt.value !== null && String(pt.value) !== ""
          ? String(pt.value)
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
  { key: "edge", label: pick("关联关系", "Relation"), width: "minmax(220px, 1.8fr)" },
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
      <FluentButton v-if="entity" size="sm" appearance="subtle" @click="emit('edit')">
        {{ pick("编辑", "Edit") }}
      </FluentButton>
      <FluentButton v-if="entity" size="sm" appearance="danger" @click="emit('delete', entity)">
        {{ pick("删除", "Delete") }}
      </FluentButton>
    </template>

    <div v-if="entity" class="f-detail-stack">
      <p class="f-detail-summary">{{ entity.summary || pick("暂无摘要", "No summary") }}</p>

      <section v-if="timelineRows.length" class="f-detail-sec">
        <div class="f-detail-head-row">
          <h3 class="f-detail-heading">{{ pick("多期属性轨迹", "Property Timeline") }}</h3>
          <div v-if="timeline?.periods?.length" class="f-period-badges">
            <FluentBadge v-for="p in timeline.periods" :key="p" tone="info">{{ p }}</FluentBadge>
          </div>
        </div>
        <FluentDataList :items="timelineRows" :columns="timelineColumns" dense>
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
        <FluentDataList :items="neighbors?.links || []" :columns="neighborColumns" dense>
          <template #cell-edge="{ item }">
            <strong>{{ entityMap.get(item.source_entity_id)?.name || item.source_entity_id }}</strong>
            <code class="f-rel-code">{{ item.relation_type }}</code>
            <strong>{{ entityMap.get(item.target_entity_id)?.name || item.target_entity_id }}</strong>
          </template>
          <template #cell-actions="{ item }">
            <FluentButton size="sm" appearance="subtle" @click="emit('delete-link', item.id)">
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

.f-detail-summary {
  margin: 0;
  font-size: var(--font-size-300);
  color: var(--color-neutral-foreground-2);
  line-height: 1.55;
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

.f-rel-code {
  margin-inline: 6px;
}
</style>
