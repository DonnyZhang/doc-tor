<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ontologyApi } from "@/api/modules/ontology";
import LinkMLModelPanel from "@/components/ontology/LinkMLModelPanel.vue";
import OntologyDetailDrawer from "@/components/ontology/OntologyDetailDrawer.vue";
import OntologyDomainsPanel from "@/components/ontology/OntologyDomainsPanel.vue";
import OntologyEntityDrawer from "@/components/ontology/OntologyEntityDrawer.vue";
import OntologyEvolutionDrawer from "@/components/ontology/OntologyEvolutionDrawer.vue";
import OntologyGraphCanvas from "@/components/ontology/OntologyGraphCanvas.vue";
import OntologyKineticPanel from "@/components/ontology/OntologyKineticPanel.vue";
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
import type { BusinessDomainRecord, EntityInstance, EntityNeighborsResponse, LinkMLBuildResult, OntologyObjectRecord } from "@/types/api";

const route = useRoute();
const router = useRouter();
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
const linkmlError = ref<string | null>(null);
let linkmlSeq = 0;
let neighborsSeq = 0;

const tabs = computed<PivotTab[]>(() => [
  { id: "domains", label: pick("业务域", "Domains"), count: ontologyStore.domains.length },
  { id: "objects", label: pick("实体查询", "Objects"), count: ontologyStore.entities.length },
  { id: "links", label: pick("关系边与跳查", "Links & Around"), count: ontologyStore.links.length },
  { id: "logic", label: pick("规则与约束", "Rules & Logic") },
  { id: "kinetic", label: pick("推演与管道", "Simulate & Pipeline") },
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
  const seq = ++linkmlSeq;
  linkmlError.value = null;
  try {
    const res = domainName ? await ontologyApi.exportDomainLinkML(domainName) : await ontologyApi.exportLinkML();
    if (seq === linkmlSeq) activeLinkml.value = res;
  } catch (err) {
    if (seq === linkmlSeq) linkmlError.value = err instanceof Error ? err.message : String(err);
    throw err;
  }
});

const loadNeighborsAction = useAsyncAction(async (entityId: string) => {
  const seq = ++neighborsSeq;
  const res = await ontologyApi.getNeighbors(entityId, 2);
  if (seq === neighborsSeq && selectedEntity.value?.id === entityId) neighbors.value = res;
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

function inspectEntityById(entityId: string) {
  const found = entityMap.value.get(entityId);
  if (found) inspectEntity(found);
}

function inspectObjectRecord(obj: OntologyObjectRecord) {
  const existing = entityMap.value.get(obj.id);
  inspectEntity({
    ...(existing ?? {}),
    id: obj.id,
    name: obj.name || existing?.name || obj.id,
    entity_type: obj.object_type || existing?.entity_type || "Concept",
    summary: obj.summary ?? existing?.summary ?? "",
    aliases: obj.aliases?.length ? obj.aliases : (existing?.aliases ?? []),
    properties: obj.properties ?? existing?.properties ?? {},
    source_doc_ids: obj.source_doc_ids?.length ? obj.source_doc_ids : existing?.source_doc_ids,
  });
}

function syncSelectedEntity() {
  if (!selectedEntity.value) return;
  const fresh = ontologyStore.entities.find((e) => e.id === selectedEntity.value!.id);
  if (!fresh) {
    detailOpen.value = false;
    selectedEntity.value = null;
    neighbors.value = null;
    return;
  }
  selectedEntity.value = fresh;
  if (detailOpen.value) loadNeighborsAction.run(fresh.id);
}

async function handleSaved() {
  await ontologyStore.fetchAll();
  syncSelectedEntity();
}

async function handleMerged(payload: { sourceId: string; targetId: string }) {
  if (selectedEntity.value?.id === payload.sourceId) {
    detailOpen.value = false;
    selectedEntity.value = null;
    neighbors.value = null;
  }
  await ontologyStore.fetchAll();
  syncSelectedEntity();
}

function launchSearchAround(obj: OntologyObjectRecord) {
  aroundSeed.value = obj.id;
  activeTab.value = "links";
}

function openForm(mode: "create-entity" | "edit-entity" | "create-link") {
  formDrawerMode.value = mode;
  formDrawerOpen.value = true;
}

function openLinkmlDrawer(domain?: BusinessDomainRecord) {
  linkmlDomainScope.value = domain?.api_name ?? "";
  activeLinkml.value = null;
  linkmlError.value = null;
  linkmlDrawerOpen.value = true;
  loadLinkmlAction.run(linkmlDomainScope.value);
}

function selectDomainScope(apiName: string) {
  ontologyStore.activeDomain = apiName;
  if (apiName && activeTab.value === "domains") activeTab.value = "objects";
}

async function applyRouteQuery() {
  const qDomain = typeof route.query.domain === "string" ? route.query.domain.trim() : "";
  const qEntity = typeof route.query.entity === "string" ? route.query.entity.trim() : "";
  if (!qDomain && !qEntity) return;
  if (qDomain) {
    ontologyStore.activeDomain = qDomain;
    activeTab.value = "objects";
  }
  if (qEntity) {
    const matched = ontologyStore.entities.find((e) => e.id === qEntity || e.name === qEntity);
    if (matched) {
      inspectEntity(matched);
    } else {
      try {
        const nb = await ontologyApi.getNeighbors(qEntity, 2);
        selectedEntity.value = nb.entity;
        neighbors.value = nb;
        detailOpen.value = true;
      } catch { /* ignore invalid deep-link ID */ }
    }
  }
  router.replace({ query: { ...route.query, domain: undefined, entity: undefined } });
}

watch(() => [route.query.domain, route.query.entity], () => { applyRouteQuery(); });
onMounted(async () => { await ontologyStore.fetchAll(); await applyRouteQuery(); });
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
            <button
              type="button"
              class="f-badge-clear"
              :aria-label="pick('清除当前业务域过滤', 'Clear active domain')"
              @click="selectDomainScope('')"
            >×</button>
          </FluentBadge>
        </div>
        <p class="f-page-subtitle">
          {{ ontologyStore.domains.length }} {{ pick("业务域", "domains") }} ·
          {{ ontologyStore.entities.length }} {{ pick("实体", "objects") }} ·
          {{ ontologyStore.links.length }} {{ pick("关系边", "links") }}
        </p>
      </div>
      <div class="f-page-actions">
        <FluentButton type="button" @click="evolutionOpen = true">{{ pick("演进日志", "Evolution") }}</FluentButton>
        <FluentButton type="button" @click="openLinkmlDrawer()">{{ pick("导出 LinkML", "Export LinkML") }}</FluentButton>
        <FluentButton v-if="ontologyStore.entities.length >= 2" type="button" @click="openForm('create-link')">
          + {{ pick("关系", "Link") }}
        </FluentButton>
        <FluentButton type="button" appearance="primary" @click="openForm('create-entity')">
          + {{ pick("实体", "Object") }}
        </FluentButton>
      </div>
    </div>

    <div v-if="ontologyStore.loadError" class="f-err-banner" role="alert">
      <span>{{ pick("本体数据加载异常：", "Ontology sync error: ") }}{{ ontologyStore.loadError }}</span>
      <FluentButton type="button" size="sm" appearance="secondary" :loading="ontologyStore.loading" @click="ontologyStore.fetchAll()">
        {{ pick("重试", "Retry") }}
      </FluentButton>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('动态本体查询视图', 'Ontology views')" />

    <section v-if="activeTab === 'domains'" class="f-ont-section">
      <OntologyDomainsPanel :domains="ontologyStore.domains" :active-domain="ontologyStore.activeDomain" @select-domain="selectDomainScope" @export-domain-linkml="openLinkmlDrawer" @refresh="handleSaved" />
    </section>
    <section v-else-if="activeTab === 'objects'" class="f-ont-section">
      <OntologyObjectQueryPanel :domains="ontologyStore.domains" :object-types="ontologyStore.objectTypesV2" :active-domain="ontologyStore.activeDomain" :refresh-key="ontologyStore.mutationSeq" @inspect-object="inspectObjectRecord" @search-around="launchSearchAround" @update:active-domain="ontologyStore.activeDomain = $event" />
    </section>
    <section v-else-if="activeTab === 'links'" class="f-ont-section">
      <OntologyLinkQueryPanel :domains="ontologyStore.domains" :link-types="ontologyStore.linkTypesV2" :active-domain="ontologyStore.activeDomain" :around-seed="aroundSeed" :refresh-key="ontologyStore.mutationSeq" @update:active-domain="ontologyStore.activeDomain = $event" @seed-consumed="aroundSeed = ''" @select-object="inspectObjectRecord" />
    </section>
    <section v-else-if="activeTab === 'logic'" class="f-ont-section">
      <OntologyLogicQueryPanel :active-domain="ontologyStore.activeDomain" :refresh-key="ontologyStore.mutationSeq" />
    </section>
    <section v-else-if="activeTab === 'kinetic'" class="f-ont-section">
      <OntologyKineticPanel :active-domain="ontologyStore.activeDomain" :object-types="ontologyStore.objectTypesV2" :link-types="ontologyStore.linkTypesV2" @select-object="inspectObjectRecord" @merged="handleMerged" />
    </section>
    <section v-else-if="activeTab === 'graph'" class="f-ont-section">
      <OntologyGraphCanvas :entities="ontologyStore.entities" :links="ontologyStore.links" :domains="ontologyStore.domains" :active-domain="ontologyStore.activeDomain" @select="inspectEntity" />
    </section>
    <section v-else class="f-ont-section">
      <OntologySchemaPanel :object-types="ontologyStore.objectTypesV2" :link-types="ontologyStore.linkTypesV2" :active-domain="ontologyStore.activeDomain" @updated="handleSaved" />
    </section>

    <OntologyDetailDrawer v-model:open="detailOpen" :entity="selectedEntity" :neighbors="neighbors" :loading-neighbors="loadNeighborsAction.loading.value" :entity-map="entityMap" :refresh-key="ontologyStore.mutationSeq" @edit="openForm('edit-entity')" @delete="deleteEntityAction.run" @delete-link="deleteLinkAction.run" @select-entity="inspectEntityById" />
    <OntologyEntityDrawer v-model:open="formDrawerOpen" :mode="formDrawerMode" :entity="selectedEntity" :entities="ontologyStore.entities" :types="ontologyStore.types" @saved="handleSaved" />
    <OntologyEvolutionDrawer v-model:open="evolutionOpen" :active-domain="ontologyStore.activeDomain" @rebuilt="handleSaved" />

    <FluentDrawer v-model:open="linkmlDrawerOpen" size="lg" :title="linkmlDomainScope ? `LinkML · ${linkmlDomainScope}` : pick('全库 LinkML', 'LinkML Schema')">
      <LinkMLModelPanel v-if="activeLinkml" :model="activeLinkml" :schema-download-url="linkmlDomainScope ? ontologyApi.downloadDomainLinkMLUrl(linkmlDomainScope, 'schema') : ontologyApi.downloadLinkMLUrl('schema')" :data-download-url="linkmlDomainScope ? ontologyApi.downloadDomainLinkMLUrl(linkmlDomainScope, 'data') : ontologyApi.downloadLinkMLUrl('data')" />
      <FluentEmptyState v-else-if="linkmlError" :title="pick('LinkML 导出失败', 'Failed to export LinkML')" :description="linkmlError">
        <template #action>
          <FluentButton type="button" appearance="primary" @click="loadLinkmlAction.run(linkmlDomainScope)">{{ pick("重试", "Retry") }}</FluentButton>
        </template>
      </FluentEmptyState>
      <FluentEmptyState v-else :title="pick('正在编译 LinkML 本体定义...', 'Compiling LinkML schema...')" />
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-ont-view, .f-ont-section { display: flex; flex-direction: column; gap: var(--space-l); min-width: 0; }
.f-title-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.f-badge-clear { position: relative; border: 0; background: transparent; color: inherit; cursor: pointer; font-weight: 700; padding: 0 2px; line-height: 1; min-width: 20px; min-height: 20px; display: inline-grid; place-items: center; }
.f-badge-clear::after { content: ""; position: absolute; inset: -10px; }
.f-err-banner { display: flex; align-items: center; justify-content: space-between; gap: var(--space-s); flex-wrap: wrap; padding: var(--space-s) var(--space-m); border-radius: var(--radius-large); background: var(--color-status-danger-bg); color: var(--color-status-danger-fg); font-size: var(--font-size-200); }
</style>
