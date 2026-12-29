<script setup lang="ts">
import { computed, ref } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { BusinessDomainRecord } from "@/types/api";

const props = defineProps<{
  domains: BusinessDomainRecord[];
  activeDomain: string;
}>();

const emit = defineEmits<{
  (e: "select-domain", apiName: string): void;
  (e: "export-domain-linkml", domain: BusinessDomainRecord): void;
  (e: "refresh"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const searchQuery = ref("");

const filteredDomains = computed(() => {
  const q = searchQuery.value.trim().toLowerCase();
  if (!q) return props.domains;
  return props.domains.filter(
    (d) =>
      d.api_name.toLowerCase().includes(q) ||
      d.display_name.toLowerCase().includes(q) ||
      d.description.toLowerCase().includes(q) ||
      d.keywords.some((k) => k.toLowerCase().includes(q)),
  );
});

const columns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("业务域与演进版本", "Business Domain"), width: "minmax(220px, 1.8fr)" },
  { key: "schema", label: pick("动态元模型", "Dynamic Schema"), width: "minmax(170px, 1.2fr)" },
  { key: "counts", label: pick("文档 / 实体 / 边 / 规则", "Docs / Obj / Link / Rule"), width: "170px", nowrap: true },
  { key: "actions", label: pick("操作", "Actions"), width: "180px", align: "right", nowrap: true },
]);

const toggleLockAction = useAsyncAction(async (dom: BusinessDomainRecord) => {
  await ontologyApi.updateDomain(dom.api_name, { locked: !dom.locked });
  toast.success(
    dom.locked
      ? pick(`已解锁业务域「${dom.display_name}」`, `Unlocked domain '${dom.api_name}'.`)
      : pick(`已锁定业务域「${dom.display_name}」`, `Locked domain '${dom.api_name}'.`),
  );
  emit("refresh");
});
</script>

<template>
  <div class="f-dom-panel">
    <search>
      <form class="f-filter-bar" @submit.prevent>
        <div class="f-field-inline">
          <label for="dom-search-input" class="f-label">{{ pick("筛选业务域", "Filter domains") }}</label>
          <input
            id="dom-search-input"
            v-model="searchQuery"
            name="domain_q"
            type="search"
            class="f-input"
            autocorrect="off"
            autocapitalize="none"
            spellcheck="false"
            :placeholder="pick('输入域名、关键词或描述...', 'Search domain name or keyword...')"
          />
        </div>
        <div class="f-filter-meta" role="status" aria-live="polite">
          {{ filteredDomains.length }} {{ pick("个动态业务域", "business domains") }}
          <FluentButton
            v-if="activeDomain"
            type="button"
            size="sm"
            appearance="subtle"
            @click="emit('select-domain', '')"
          >
            {{ pick("清除域限定", "Clear domain scope") }}: {{ activeDomain }}
          </FluentButton>
        </div>
      </form>
    </search>

    <FluentDataList
      :items="filteredDomains"
      :columns="columns"
      row-key="api_name"
      clickable
      @select="(d) => emit('select-domain', d.api_name === activeDomain ? '' : d.api_name)"
    >
      <template #cell-name="{ item }">
        <div class="f-dom-head">
          <span class="f-dom-title">{{ item.display_name }}</span>
          <FluentBadge :tone="item.api_name === activeDomain ? 'brand' : 'neutral'">
            {{ item.api_name }}
          </FluentBadge>
          <FluentBadge tone="neutral">v{{ item.version }}</FluentBadge>
          <FluentBadge v-if="item.locked" tone="warning">{{ pick("已锁定", "Locked") }}</FluentBadge>
        </div>
        <div class="f-dom-desc">{{ item.description || "-" }}</div>
      </template>

      <template #cell-schema="{ item }">
        <div class="f-chip-row">
          <FluentBadge v-for="ot in item.object_types.slice(0, 4)" :key="ot" tone="info">
            {{ ot }}
          </FluentBadge>
          <span v-if="item.object_types.length > 4" class="f-dom-desc">
            +{{ item.object_types.length - 4 }}
          </span>
        </div>
      </template>

      <template #cell-counts="{ item }">
        <span class="f-num">
          {{ item.document_count }} / {{ item.object_count }} / {{ item.link_count }} / {{ item.rule_count + item.constraint_count }}
        </span>
      </template>

      <template #cell-actions="{ item }">
        <div class="f-row-actions" @click.stop>
          <FluentButton
            type="button"
            size="sm"
            appearance="subtle"
            @click="toggleLockAction.run(item)"
          >
            {{ item.locked ? pick("解锁", "Unlock") : pick("锁定", "Lock") }}
          </FluentButton>
          <FluentButton
            type="button"
            size="sm"
            appearance="subtle"
            @click="emit('export-domain-linkml', item)"
          >
            LinkML
          </FluentButton>
        </div>
      </template>

      <template #empty>
        <FluentEmptyState
          :title="pick('暂无动态业务域', 'No business domains yet')"
          :description="pick('上传或收录任意文档后，系统将自动发现并演进对应业务域与本体元模型。', 'Ingest any document to automatically discover and evolve business domains.')"
        />
      </template>
    </FluentDataList>
  </div>
</template>

<style scoped>
.f-dom-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-filter-bar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-field-inline {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-inline-size: min(100%, 280px);
  flex: 1 1 280px;
  max-inline-size: 420px;
}

.f-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-filter-meta {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-dom-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-dom-title {
  font-weight: var(--font-weight-semibold);
}

.f-dom-desc {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  margin-top: 2px;
}

.f-chip-row {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.f-row-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.f-num {
  font-variant-numeric: tabular-nums;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}
</style>
