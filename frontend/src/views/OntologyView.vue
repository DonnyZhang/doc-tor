<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import ComplianceScorecard from "@/components/documents/ComplianceScorecard.vue";
import LinkMLModelPanel from "@/components/ontology/LinkMLModelPanel.vue";
import OntologyDetailDrawer from "@/components/ontology/OntologyDetailDrawer.vue";
import OntologyEntityDrawer from "@/components/ontology/OntologyEntityDrawer.vue";
import OntologyGraphCanvas from "@/components/ontology/OntologyGraphCanvas.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useOntologyStore } from "@/stores/ontology";
import type {
  ComplianceReport,
  EntityInstance,
  EntityNeighborsResponse,
  LinkMLBuildResult,
} from "@/types/api";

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
const linkmlDrawerOpen = ref(false);
const globalLinkml = ref<LinkMLBuildResult | null>(null);

const tabs = computed<PivotTab[]>(() => [
  { id: "graph", label: pick("图谱", "Graph") },
  { id: "list", label: pick("实体列表", "Entities"), count: ontologyStore.entities.length },
  { id: "types", label: pick("本体类型", "Types"), count: ontologyStore.types.length },
  { id: "compliance", label: pick("全库合规", "Compliance") },
]);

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

const loadComplianceAction = useAsyncAction(async () => {
  complianceReport.value = await ontologyApi.evaluateGlobal();
});

const loadGlobalLinkmlAction = useAsyncAction(async () => {
  globalLinkml.value = await ontologyApi.exportLinkML();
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

function openGlobalLinkml() {
  linkmlDrawerOpen.value = true;
  globalLinkml.value = null;
  loadGlobalLinkmlAction.run();
}

watch(activeTab, (tab) => {
  if (tab === "compliance" && !complianceReport.value) loadComplianceAction.run();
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
        <FluentButton @click="openGlobalLinkml">
          {{ pick("导出 LinkML", "Export LinkML") }}
        </FluentButton>
        <FluentButton v-if="ontologyStore.entities.length >= 2" @click="openForm('create-link')">
          + {{ pick("新建关系", "New Link") }}
        </FluentButton>
        <FluentButton appearance="primary" @click="openForm('create-entity')">
          + {{ pick("新建实体", "New Entity") }}
        </FluentButton>
      </div>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('本体视图', 'Ontology views')" />

    <section v-if="activeTab === 'graph'" class="f-ont-section">
      <OntologyGraphCanvas
        :entities="ontologyStore.entities"
        :links="ontologyStore.links"
        @select="inspectEntity"
      />
    </section>

    <section v-else-if="activeTab === 'list'" class="f-ont-section">
      <FluentDataList :items="ontologyStore.entities" :columns="entityColumns" clickable @select="inspectEntity">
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
      <FluentEmptyState v-else :title="pick('正在计算全库合规打分卡...', 'Evaluating compliance scorecard...')" />
    </section>

    <OntologyDetailDrawer
      v-model:open="detailOpen"
      :entity="selectedEntity"
      :neighbors="neighbors"
      :loading-neighbors="loadNeighborsAction.loading.value"
      :entity-map="entityMap"
      @edit="openForm('edit-entity')"
      @delete="deleteEntityAction.run"
      @delete-link="deleteLinkAction.run"
    />

    <OntologyEntityDrawer
      v-model:open="formDrawerOpen"
      :mode="formDrawerMode"
      :entity="selectedEntity"
      :entities="ontologyStore.entities"
      :types="ontologyStore.types"
      @saved="ontologyStore.fetchAll()"
    />

    <FluentDrawer
      v-model:open="linkmlDrawerOpen"
      size="lg"
      :title="pick('全库 LinkML 本体建模', 'Knowledge Base LinkML Schema')"
      :subtitle="pick('自动将全库实体、有状态 Link、规则与约束编译为标准 LinkML YAML 与数据实例', 'Unified LinkML YAML schema + conforming data instances')"
    >
      <LinkMLModelPanel
        v-if="globalLinkml"
        :model="globalLinkml"
        :schema-download-url="ontologyApi.downloadLinkMLUrl('schema')"
        :data-download-url="ontologyApi.downloadLinkMLUrl('data')"
      />
      <FluentEmptyState
        v-else
        :title="pick('正在编译全库 LinkML 本体定义...', 'Compiling knowledge base LinkML schema...')"
      />
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-ont-view, .f-ont-section { display: flex; flex-direction: column; gap: var(--space-l); }
.f-ent-title { font-weight: var(--font-weight-semibold); }
.f-ent-sub { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); }
.f-compliance-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--space-m); flex-wrap: wrap; }
</style>
