<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import { useDocumentsStore } from "@/stores/documents";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";

defineProps<{
  open: boolean;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
}>();

const router = useRouter();
const { pick } = useI18n();
const docsStore = useDocumentsStore();
const wikiStore = useWikiStore();
const ontologyStore = useOntologyStore();

const query = ref("");

interface SearchResultRow {
  id: string;
  title: string;
  subtitle: string;
  kind: "document" | "wiki" | "entity";
  route: string;
}

const results = computed<SearchResultRow[]>(() => {
  const q = query.value.trim().toLowerCase();
  const rows: SearchResultRow[] = [];

  for (const d of docsStore.items) {
    if (!q || d.title.toLowerCase().includes(q) || d.format.toLowerCase().includes(q)) {
      rows.push({
        id: `doc:${d.id}`,
        title: d.title,
        subtitle: d.format,
        kind: "document",
        route: "/documents",
      });
    }
  }
  for (const p of wikiStore.pages) {
    if (!q || p.title.toLowerCase().includes(q) || p.slug.toLowerCase().includes(q)) {
      rows.push({
        id: `wiki:${p.slug}`,
        title: p.title,
        subtitle: p.slug,
        kind: "wiki",
        route: "/wiki",
      });
    }
  }
  for (const e of ontologyStore.entities.slice(0, 60)) {
    if (!q || e.name.toLowerCase().includes(q) || e.entity_type.toLowerCase().includes(q)) {
      rows.push({
        id: `ent:${e.id}`,
        title: e.name,
        subtitle: e.entity_type,
        kind: "entity",
        route: "/ontology",
      });
    }
  }
  return rows.slice(0, 30);
});

const columns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("结果", "Result"), width: "minmax(200px, 2fr)" },
  { key: "kind", label: pick("类型", "Kind"), width: "86px", align: "right", nowrap: true },
]);

function onPick(row: SearchResultRow) {
  emit("update:open", false);
  router.push(row.route);
}
</script>

<template>
  <FluentDrawer
    drawer-id="search-dialog"
    :open="open"
    size="sm"
    :title="pick('全局搜索', 'Search Workspace')"
    :subtitle="pick('快速定位文档、笔记与本体实体 (Ctrl K)', 'Jump to documents, notes, or entities')"
    @update:open="emit('update:open', $event)"
  >
    <div class="f-form-stack">
      <input
        v-model="query"
        type="search"
        class="f-input"
        :placeholder="pick('输入关键词筛选...', 'Type to filter...')"
      />

      <FluentDataList
        :items="results"
        :columns="columns"
        clickable
        dense
        hide-header
        @select="onPick"
      >
        <template #cell-title="{ item }">
          <div class="f-sr-title">{{ item.title }}</div>
          <div class="f-sr-sub">{{ item.subtitle }}</div>
        </template>
        <template #cell-kind="{ item }">
          <FluentBadge :tone="item.kind === 'document' ? 'brand' : item.kind === 'wiki' ? 'info' : 'neutral'">
            {{ item.kind }}
          </FluentBadge>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('无匹配项', 'No matching items')" />
        </template>
      </FluentDataList>
    </div>
  </FluentDrawer>
</template>

<style scoped>
.f-sr-title {
  font-weight: var(--font-weight-semibold);
}

.f-sr-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
