<script setup lang="ts">
import { computed } from "vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type { EntityInstance, EntityNeighborsResponse } from "@/types/api";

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

const propRows = computed(() =>
  Object.entries(props.entity?.properties ?? {}).map(([k, v]) => ({
    id: k,
    key: k,
    value: String(v ?? "-"),
  })),
);

const propColumns = computed<DataListColumn[]>(() => [
  { key: "key", label: pick("属性", "Property"), width: "160px" },
  { key: "value", label: pick("值", "Value"), width: "minmax(160px, 1fr)", align: "right" },
]);

const neighborColumns = computed<DataListColumn[]>(() => [
  { key: "edge", label: pick("关联关系", "Relation"), width: "minmax(220px, 1.8fr)" },
  { key: "actions", label: pick("操作", "Action"), width: "76px", align: "right", nowrap: true },
]);
</script>

<template>
  <FluentDrawer
    :open="open"
    size="md"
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

      <section v-if="propRows.length" class="f-detail-sec">
        <h3 class="f-detail-heading">{{ pick("实体属性", "Properties") }}</h3>
        <FluentDataList :items="propRows" :columns="propColumns" dense hide-header>
          <template #cell-key="{ item }">
            <span class="f-muted">{{ item.key }}</span>
          </template>
          <template #cell-value="{ item }">
            <strong>{{ item.value }}</strong>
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

.f-detail-heading {
  margin: 0;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
}

.f-muted {
  color: var(--color-neutral-foreground-3);
}

.f-rel-code {
  margin-inline: 6px;
}
</style>
