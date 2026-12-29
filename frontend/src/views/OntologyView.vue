<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import LinkMLModelPanel from "@/components/ontology/LinkMLModelPanel.vue";
import OntologyDetailDrawer from "@/components/ontology/OntologyDetailDrawer.vue";
import OntologyDomainsPanel from "@/components/ontology/OntologyDomainsPanel.vue";
import OntologyEntityDrawer from "@/components/ontology/OntologyEntityDrawer.vue";
import OntologyEvolutionDrawer from "@/components/ontology/OntologyEvolutionDrawer.vue";
import OntologyGraphCanvas from "@/components/ontology/OntologyGraphCanvas.vue";
import OntologyLinkQueryPanel from "@/components/ontology/OntologyLinkQueryPanel.vue";
import OntologyLogicQueryPanel from "@/components/ontology/OntologyLogicQueryPanel.vue";
import OntologyObjectQueryPanel from "@/components/ontology/OntologyObjectQueryPanel.vue";
import OntologySchemaPanel from "@/components/ontology/OntologySchemaPanel.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useOntologyStore } from "@/stores/ontology";
import type {
  BusinessDomainRecord,
  EntityInstance,
  EntityNeighborsResponse,
  LinkMLBuildResult,
  OntologyObjectRecord,
} from "@/types/api";

const { pick } = useI18n();
const toast = useToast();
const ontologyStore = useOntologyStore();

const activeTab = ref("domains");
const selectedEntity = ref<EntityInstance | null>(null);
const detailOpen = ref(false);
const neighbors = ref<EntityNeighborsResponse | null>(null);
const aroundSeed = ref("");

const formDrawerOpen = ref(false);
const formDrawerMode = ref<"create-entity" | "edit-entity" | "create-link">("create-entity");
const evolutionOpen = ref(false);
const linkmlDrawerOpen = ref(false);
const linkmlDomainScope = ref("");
const activeLinkml = ref<LinkMLBuildResult | null>(null);

const tabs = computed<PivotTab[]>(() => [
  { id: "domains", label: pick("业务域", "Domains"), count: ontologyStore.domains.length },
  { id: "objects", label: pick("实体查询", "Objects"), count: ontologyStore.entities.length },
  { id: "links", label: pick("关系边与跳查", "Links & Around"), count: ontologyStore.links.length },
  { id: "logic", label: pick("规则与约束", "Rules & Logic") },
  { id: "graph", label: pick("图谱", "Graph") },
  { id: "schema", label: pick("动态元模型", "Schema"), count: ontologyStore.objectTypesV2.length },
]);

const entityMap = computed(() => {
  const map = new Map<string, EntityInstance>();
  for (const e of ontologyStore.entities) map.set(e.id, e);
  for (const n of neighbors.value?.neighbors ?? []) map.set(n.id, n);
  return map;
});

const loadLinkmlAction = useAsyncAction(async (domainName: string) => {
  activeLinkml.value = domainName
    ? await ontologyApi.exportDomainLinkML(domainName)
    : await ontologyApi.exportLinkML();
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

function inspectObjectRecord(obj: OntologyObjectRecord) {
  const existing = entityMap.value.get(obj.id);
  inspectEntity(
    existing ?? {
      id: obj.id,
      name: obj.name,
      entity_type: obj.object_type,
      summary: obj.summary,
      aliases: obj.aliases,
      properties: obj.properties,
    },
  );
}

function launchSearchAround(obj: OntologyObjectRecord) {
  aroundSeed.value = obj.name;
  activeTab.value = "links";
}

function openForm(mode: "create-entity" | "edit-entity" | "create-link") {
  formDrawerMode.value = mode;
  formDrawerOpen.value = true;
}

function openLinkmlDrawer(domain?: BusinessDomainRecord) {
  linkmlDomainScope.value = domain?.api_name ?? "";
  activeLinkml.value = null;
  linkmlDrawerOpen.value = true;
  loadLinkmlAction.run(linkmlDomainScope.value);
}

function selectDomainScope(apiName: string) {
  ontologyStore.activeDomain = apiName;
  if (apiName && activeTab.value === "domains") {
    activeTab.value = "objects";
  }
}

onMounted(() => {
  ontologyStore.fetchAll();
});
</script>

<template>
  <div class="f-ont-view">
    <div class="f-page-head">
      <div>
        <div class="f-title-row">
          <h1 class="f-page-title">{{ pick("动态本体查询台", "Dynamic Ontology Workbench") }}</h1>
          <FluentBadge tone="brand">Rev #{{ ontologyStore.revision }}</FluentBadge>
          <FluentBadge v-if="ontologyStore.activeDomain" tone="info">
            {{ pick("当前域", "Domain") }}: {{ ontologyStore.activeDomain }}
          </FluentBadge>
        </div>
        <p class="f-page-subtitle">
          {{ ontologyStore.domains.length }} {{ pick("业务域", "domains") }} ·
          {{ ontologyStore.entities.length }} {{ pick("实体", "objects") }} ·
          {{ ontologyStore.links.length }} {{ pick("关系边", "links") }} ·
          {{ pick("随文档库自动演进并对外提供统一标准查询与 MCP 接口", "Dynamically evolved from documents with standard Query DSL & MCP") }}
        </p>
      </div>
      <div class="f-page-actions">
        <FluentButton type="button" @click="evolutionOpen = true">
          {{ pick("演进日志", "Evolution") }}
        </FluentButton>
        <FluentButton type="button" @click="openLinkmlDrawer()">
          {{ pick("导出 LinkML", "Export LinkML") }}
        </FluentButton>
        <FluentButton v-if="ontologyStore.entities.length >= 2" type="button" @click="openForm('create-link')">
          + {{ pick("关系", "Link") }}
        </FluentButton>
        <FluentButton type="button" appearance="primary" @click="openForm('create-entity')">
          + {{ pick("实体", "Object") }}
        </FluentButton>
      </div>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('动态本体查询视图', 'Ontology views')" />

    <section v-if="activeTab === 'domains'" class="f-ont-section">
      <OntologyDomainsPanel
        :domains="ontologyStore.domains"
        :active-domain="ontologyStore.activeDomain"
        @select-domain="selectDomainScope"
        @export-domain-linkml="openLinkmlDrawer"
        @refresh="ontologyStore.fetchAll()"
      />
    </section>

    <section v-else-if="activeTab === 'objects'" class="f-ont-section">
      <OntologyObjectQueryPanel
        :domains="ontologyStore.domains"
        :object-types="ontologyStore.objectTypesV2"
        :active-domain="ontologyStore.activeDomain"
        @inspect-object="inspectObjectRecord"
        @search-around="launchSearchAround"
      />
    </section>

    <section v-else-if="activeTab === 'links'" class="f-ont-section">
      <OntologyLinkQueryPanel
        :domains="ontologyStore.domains"
        :link-types="ontologyStore.linkTypesV2"
        :active-domain="ontologyStore.activeDomain"
        :around-seed="aroundSeed"
      />
    </section>

    <section v-else-if="activeTab === 'logic'" class="f-ont-section">
      <OntologyLogicQueryPanel :active-domain="ontologyStore.activeDomain" />
    </section>

    <section v-else-if="activeTab === 'graph'" class="f-ont-section">
      <OntologyGraphCanvas
        :entities="ontologyStore.entities"
        :links="ontologyStore.links"
        @select="inspectEntity"
      />
    </section>

    <section v-else class="f-ont-section">
      <OntologySchemaPanel
        :object-types="ontologyStore.objectTypesV2"
        :link-types="ontologyStore.linkTypesV2"
      />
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

    <OntologyEvolutionDrawer
      v-model:open="evolutionOpen"
      :active-domain="ontologyStore.activeDomain"
      @rebuilt="ontologyStore.fetchAll()"
    />

    <FluentDrawer
      v-model:open="linkmlDrawerOpen"
      size="lg"
      :title="linkmlDomainScope ? pick(`业务域 LinkML 建模 (${linkmlDomainScope})`, `Domain LinkML (${linkmlDomainScope})`) : pick('全库 LinkML 本体建模', 'Knowledge Base LinkML Schema')"
      :subtitle="pick('自动将动态本体编译为标准 LinkML YAML Schema 与强类型数据实例', 'Standards-compliant LinkML YAML + typed data instances')"
    >
      <LinkMLModelPanel
        v-if="activeLinkml"
        :model="activeLinkml"
        :schema-download-url="linkmlDomainScope ? ontologyApi.downloadDomainLinkMLUrl(linkmlDomainScope, 'schema') : ontologyApi.downloadLinkMLUrl('schema')"
        :data-download-url="linkmlDomainScope ? ontologyApi.downloadDomainLinkMLUrl(linkmlDomainScope, 'data') : ontologyApi.downloadLinkMLUrl('data')"
      />
      <FluentEmptyState v-else :title="pick('正在编译 LinkML 本体定义...', 'Compiling LinkML schema...')" />
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-ont-view, .f-ont-section { display: flex; flex-direction: column; gap: var(--space-l); }
.f-title-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.f-sec-title { margin: 0; font-size: var(--font-size-400); font-weight: var(--font-weight-semibold); }
.f-ent-sub { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); }
.f-num { font-variant-numeric: tabular-nums; }
</style>
