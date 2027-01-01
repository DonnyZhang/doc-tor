<script setup lang="ts">
import { computed, ref } from "vue";
import { type RouteLocationRaw, useRouter } from "vue-router";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import { useDocumentsStore } from "@/stores/documents";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import { getDocTags } from "@/utils/format";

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

type SearchKind = "domain" | "document" | "wiki" | "entity";

interface SearchResultRow {
  id: string;
  title: string;
  subtitle: string;
  kind: SearchKind;
  to: RouteLocationRaw;
}

function kindLabel(kind: SearchKind): string {
  switch (kind) {
    case "document":
      return pick("文档", "Document");
    case "wiki":
      return pick("笔记", "Note");
    case "entity":
      return pick("实体", "Entity");
    case "domain":
      return pick("业务域", "Domain");
  }
}

function kindTone(kind: SearchKind): BadgeTone {
  switch (kind) {
    case "document":
      return "brand";
    case "wiki":
      return "info";
    case "domain":
      return "success";
    default:
      return "neutral";
  }
}

const results = computed<SearchResultRow[]>(() => {
  const q = query.value.trim().toLowerCase();
  const domainRows: SearchResultRow[] = [];
  const docRows: SearchResultRow[] = [];
  const wikiRows: SearchResultRow[] = [];
  const entityRows: SearchResultRow[] = [];

  for (const dom of ontologyStore.domains) {
    const matches =
      !q ||
      dom.display_name.toLowerCase().includes(q) ||
      dom.api_name.toLowerCase().includes(q) ||
      dom.description.toLowerCase().includes(q) ||
      dom.keywords.some((kw) => kw.toLowerCase().includes(q));
    if (matches) {
      domainRows.push({
        id: `dom:${dom.api_name}`,
        title: dom.display_name || dom.api_name,
        subtitle: `${dom.api_name} · ${dom.object_count} ${pick("实体", "objects")}`,
        kind: "domain",
        to: { path: "/ontology", query: { domain: dom.api_name } },
      });
    }
  }

  for (const d of docsStore.items) {
    const tags = getDocTags(d);
    const matches =
      !q ||
      d.title.toLowerCase().includes(q) ||
      d.format.toLowerCase().includes(q) ||
      tags.some((tag) => tag.toLowerCase().includes(q));
    if (matches) {
      docRows.push({
        id: `doc:${d.id}`,
        title: d.title,
        subtitle: tags.length ? `${d.format} · ${tags.join(", ")}` : d.format,
        kind: "document",
        to: { path: "/documents", query: { doc: d.id } },
      });
    }
  }

  for (const p of wikiStore.pages) {
    if (!q || p.title.toLowerCase().includes(q) || p.slug.toLowerCase().includes(q)) {
      wikiRows.push({
        id: `wiki:${p.slug}`,
        title: p.title,
        subtitle: p.slug,
        kind: "wiki",
        to: { path: "/wiki", query: { slug: p.slug } },
      });
    }
  }

  for (const e of ontologyStore.entities) {
    const matches =
      !q ||
      e.name.toLowerCase().includes(q) ||
      e.entity_type.toLowerCase().includes(q) ||
      (e.aliases ?? []).some((alias) => alias.toLowerCase().includes(q));
    if (matches) {
      entityRows.push({
        id: `ent:${e.id}`,
        title: e.name,
        subtitle: e.entity_type,
        kind: "entity",
        to: { path: "/ontology", query: { entity: e.id } },
      });
    }
  }

  if (!q) {
    return [
      ...domainRows.slice(0, 8),
      ...docRows.slice(0, 8),
      ...wikiRows.slice(0, 8),
      ...entityRows.slice(0, 8),
    ].slice(0, 30);
  }
  return [...domainRows, ...docRows, ...wikiRows, ...entityRows].slice(0, 30);
});

const columns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("结果", "Result"), width: "minmax(200px, 2fr)" },
  { key: "kind", label: pick("类型", "Kind"), width: "86px", align: "right", nowrap: true },
]);

function onPick(row: SearchResultRow) {
  emit("update:open", false);
  router.push(row.to);
}
</script>

<template>
  <FluentDrawer
    drawer-id="search-dialog"
    :open="open"
    size="sm"
    :title="pick('全局搜索', 'Search')"
    @update:open="emit('update:open', $event)"
  >
    <div class="f-form-stack">
      <input
        v-model="query"
        type="search"
        enterkeyhint="search"
        class="f-input"
        autofocus
        :aria-label="pick('全局搜索关键词', 'Global search query')"
        :placeholder="pick('输入关键词筛选文档、笔记、实体或业务域...', 'Filter docs, notes, entities, or domains...')"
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
          <FluentBadge :tone="kindTone(item.kind)">
            {{ kindLabel(item.kind) }}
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
