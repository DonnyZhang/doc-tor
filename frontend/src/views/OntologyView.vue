<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import ComplianceScorecard from "@/components/documents/ComplianceScorecard.vue";
import OntologyEntityDrawer from "@/components/ontology/OntologyEntityDrawer.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentCard from "@/components/ui/FluentCard.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useOntologyStore } from "@/stores/ontology";
import type { ComplianceReport, EntityInstance, EntityNeighborsResponse } from "@/types/api";
import { computeGraphLayout } from "@/utils/graphLayout";

const { pick } = useI18n();
const toast = useToast();
const ontologyStore = useOntologyStore();

const activeTab = ref("graph");
const complianceReport = ref<ComplianceReport | null>(null);
const selectedEntity = ref<EntityInstance | null>(null);
const detailOpen = ref(false);
const neighbors = ref<EntityNeighborsResponse | null>(null);

const formDrawerOpen = ref(false);
const formDrawerMode = ref<"create-entity" | "edit-entity" | "create-link">("create-entity");

const tabs = computed<PivotTab[]>(() => [
  { id: "graph", label: pick("图谱", "Graph") },
  { id: "list", label: pick("实体列表", "Entities"), count: ontologyStore.entities.length },
  { id: "types", label: pick("本体类型", "Types"), count: ontologyStore.types.length },
  { id: "compliance", label: pick("全库合规", "Compliance") },
]);

const graphLayout = computed(() =>
  computeGraphLayout(ontologyStore.entities, ontologyStore.links),
);

const entityMap = computed(() => {
  const map = new Map<string, EntityInstance>();
  for (const e of ontologyStore.entities) map.set(e.id, e);
  for (const n of neighbors.value?.neighbors ?? []) map.set(n.id, n);
  return map;
});

const entityColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("实体名称与摘要", "Entity & Summary"), width: "minmax(220px, 2fr)" },
  { key: "type", label: pick("类型", "Type"), width: "130px", nowrap: true },
  { key: "props", label: pick("属性数", "Props"), width: "86px", align: "right", nowrap: true },
]);

const typeColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("类型", "Type"), width: "150px", nowrap: true },
  { key: "description", label: pick("说明", "Description"), width: "minmax(200px, 1.5fr)" },
  { key: "properties", label: pick("定义属性", "Properties"), width: "minmax(180px, 1.2fr)" },
]);

const neighborColumns = computed<DataListColumn[]>(() => [
  { key: "edge", label: pick("关联关系", "Relation"), width: "minmax(220px, 1.8fr)" },
  { key: "actions", label: pick("操作", "Action"), width: "80px", align: "right", nowrap: true },
]);

const loadComplianceAction = useAsyncAction(async () => {
  complianceReport.value = await ontologyApi.evaluateGlobal();
});

const loadNeighborsAction = useAsyncAction(async (entityId: string) => {
  neighbors.value = await ontologyApi.getNeighbors(entityId, 2);
});

const deleteEntityAction = useAsyncAction(async (ent: EntityInstance) => {
  if (!window.confirm(pick(`确认删除实体「${ent.name}」？`, `Delete '${ent.name}'?`))) return;
  await ontologyApi.deleteEntity(ent.id);
  detailOpen.value = false;
  selectedEntity.value = null;
  toast.success(pick("已删除实体", "Entity deleted."));
  await ontologyStore.fetchAll();
});

const deleteLinkAction = useAsyncAction(async (linkId: string) => {
  await ontologyApi.deleteLink(linkId);
  toast.success(pick("已删除关系", "Link deleted."));
  await ontologyStore.fetchAll();
  if (selectedEntity.value) await loadNeighborsAction.run(selectedEntity.value.id);
});

function inspectEntity(ent: EntityInstance) {
  selectedEntity.value = ent;
  neighbors.value = null;
  detailOpen.value = true;
  loadNeighborsAction.run(ent.id);
}

function openForm(mode: "create-entity" | "edit-entity" | "create-link") {
  formDrawerMode.value = mode;
  formDrawerOpen.value = true;
}

watch(activeTab, (tab) => {
  if (tab === "compliance" && !complianceReport.value) {
    loadComplianceAction.run();
  }
});

onMounted(() => {
  if (!ontologyStore.entities.length) ontologyStore.fetchAll();
});
</script>

<template>
  <div class="f-ont-view">
    <div class="f-page-head">
      <div>
        <h1 class="f-page-title">{{ pick("关系", "Ontology & Graph") }}</h1>
        <p class="f-page-subtitle">
          {{ ontologyStore.entities.length }} {{ pick("实体", "entities") }} ·
          {{ ontologyStore.links.length }} {{ pick("连边", "links") }}
        </p>
      </div>
      <div class="f-page-actions">
        <FluentButton
          v-if="ontologyStore.entities.length >= 2"
          @click="openForm('create-link')"
        >
          + {{ pick("新建关系", "New Link") }}
        </FluentButton>
        <FluentButton appearance="primary" @click="openForm('create-entity')">
          + {{ pick("新建实体", "New Entity") }}
        </FluentButton>
      </div>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('本体视图', 'Ontology views')" />

    <section v-if="activeTab === 'graph'" class="f-ont-section">
      <FluentCard v-if="ontologyStore.entities.length" padding="sm">
        <svg
          class="f-graph-svg"
          :viewBox="`0 0 ${graphLayout.width} ${graphLayout.height}`"
          role="img"
          :aria-label="pick('实体关系知识图谱', 'Ontology relationship graph')"
        >
          <g class="f-graph-edges">
            <line
              v-for="edge in graphLayout.edges"
              :key="edge.link.id"
              :x1="edge.x1"
              :y1="edge.y1"
              :x2="edge.x2"
              :y2="edge.y2"
              stroke="var(--color-neutral-stroke-1)"
              stroke-width="1.3"
            />
          </g>
          <g class="f-graph-nodes">
            <g
              v-for="node in graphLayout.nodes"
              :key="node.entity.id"
              class="f-graph-node"
              tabindex="0"
              role="button"
              :aria-label="node.entity.name"
              @click="inspectEntity(node.entity)"
              @keydown.enter.prevent="inspectEntity(node.entity)"
            >
              <circle
                :cx="node.x"
                :cy="node.y"
                r="14"
                :fill="node.color"
                stroke="var(--color-neutral-background-1)"
                stroke-width="2.5"
              />
              <text :x="node.x" :y="node.y + 27" text-anchor="middle" class="f-graph-label">
                {{ node.entity.name.slice(0, 14) }}
              </text>
            </g>
          </g>
        </svg>
      </FluentCard>
      <FluentEmptyState
        v-else
        :title="pick('暂无实体节点', 'No entities yet')"
        :description="pick('摄取文档会自动抽取实体与关系，也可以手动创建。', 'Ingest documents or create entities manually.')"
      />
    </section>

    <section v-else-if="activeTab === 'list'" class="f-ont-section">
      <FluentDataList
        :items="ontologyStore.entities"
        :columns="entityColumns"
        clickable
        @select="inspectEntity"
      >
        <template #cell-name="{ item }">
          <div class="f-ent-title">{{ item.name }}</div>
          <div class="f-ent-sub">{{ item.summary || "-" }}</div>
        </template>
        <template #cell-type="{ item }">
          <FluentBadge tone="brand">{{ item.entity_type }}</FluentBadge>
        </template>
        <template #cell-props="{ item }">
          <span class="f-num">{{ Object.keys(item.properties || {}).length }}</span>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('暂无实体', 'No entities')" />
        </template>
      </FluentDataList>
    </section>

    <section v-else-if="activeTab === 'types'" class="f-ont-section">
      <FluentDataList :items="ontologyStore.types" :columns="typeColumns" row-key="name">
        <template #cell-name="{ item }">
          <FluentBadge tone="brand">{{ item.name }}</FluentBadge>
        </template>
        <template #cell-properties="{ item }">
          <code>{{ (item.properties || []).map((p) => p.name).join(", ") || "-" }}</code>
        </template>
      </FluentDataList>
    </section>

    <section v-else class="f-ont-section">
      <div class="f-compliance-bar">
        <span class="f-ent-sub">
          {{ pick("基于当前知识库已剖析实体与监管约束的实时合规评分", "Live global compliance scorecard") }}
        </span>
        <FluentButton size="sm" :loading="loadComplianceAction.loading.value" @click="loadComplianceAction.run()">
          {{ pick("重新评估", "Re-evaluate") }}
        </FluentButton>
      </div>
      <ComplianceScorecard v-if="complianceReport" :report="complianceReport" />
      <FluentEmptyState
        v-else
        :title="pick('正在计算全库合规打分卡...', 'Evaluating compliance scorecard...')"
      />
    </section>

    <!-- Entity Detail Right Slide-out Drawer -->
    <FluentDrawer
      v-model:open="detailOpen"
      size="md"
      :title="selectedEntity?.name || ''"
      :subtitle="selectedEntity?.entity_type"
    >
      <template #header-actions>
        <FluentButton v-if="selectedEntity" size="sm" @click="openForm('edit-entity')">
          {{ pick("编辑", "Edit") }}
        </FluentButton>
        <FluentButton
          v-if="selectedEntity"
          size="sm"
          appearance="danger"
          @click="deleteEntityAction.run(selectedEntity)"
        >
          {{ pick("删除", "Delete") }}
        </FluentButton>
      </template>

      <div v-if="selectedEntity" class="f-form-stack">
        <FluentCard padding="sm">
          <div class="f-ent-sub">{{ selectedEntity.summary || pick("暂无摘要", "No summary") }}</div>
          <div
            v-if="Object.keys(selectedEntity.properties || {}).length"
            class="f-props-wrap"
            role="list"
          >
            <div
              v-for="(val, key) in selectedEntity.properties"
              :key="String(key)"
              class="f-prop-line"
              role="listitem"
            >
              <span class="f-ent-sub">{{ key }}</span>
              <strong>{{ val }}</strong>
            </div>
          </div>
        </FluentCard>

        <FluentDataList
          :items="neighbors?.links || []"
          :columns="neighborColumns"
          dense
          :aria-label="pick('邻接关系列表', 'Neighbor links')"
        >
          <template #cell-edge="{ item }">
            <strong>{{ entityMap.get(item.source_entity_id)?.name || item.source_entity_id }}</strong>
            <code class="f-rel-code">{{ item.relation_type }}</code>
            <strong>{{ entityMap.get(item.target_entity_id)?.name || item.target_entity_id }}</strong>
          </template>
          <template #cell-actions="{ item }">
            <FluentButton size="sm" appearance="danger" @click="deleteLinkAction.run(item.id)">
              {{ pick("删除", "Remove") }}
            </FluentButton>
          </template>
          <template #empty>
            <FluentEmptyState
              :title="loadNeighborsAction.loading.value ? pick('加载关联关系...', 'Loading relations...') : pick('暂无关联关系', 'No linked relations')"
            />
          </template>
        </FluentDataList>
      </div>
    </FluentDrawer>

    <OntologyEntityDrawer
      v-model:open="formDrawerOpen"
      :mode="formDrawerMode"
      :entity="selectedEntity"
      :entities="ontologyStore.entities"
      :types="ontologyStore.types"
      @saved="ontologyStore.fetchAll()"
    />
  </div>
</template>

<style scoped>
.f-ont-view,
.f-ont-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-graph-svg {
  width: 100%;
  height: auto;
  display: block;
}

.f-graph-node {
  cursor: pointer;
}

.f-graph-label {
  font-size: 11px;
  fill: var(--color-neutral-foreground-2);
  font-weight: var(--font-weight-medium);
}

.f-ent-title {
  font-weight: var(--font-weight-semibold);
}

.f-ent-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-compliance-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-props-wrap {
  margin-top: var(--space-m);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.f-prop-line {
  display: flex;
  justify-content: space-between;
  gap: var(--space-s);
  font-size: var(--font-size-200);
  border-top: 1px solid var(--color-neutral-stroke-3);
  padding-top: 6px;
}

.f-rel-code {
  margin-inline: 6px;
}
</style>
