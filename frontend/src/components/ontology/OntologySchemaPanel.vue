<script setup lang="ts">
import { computed } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type { LinkTypeView, ObjectTypeView } from "@/types/api";

defineProps<{
  objectTypes: ObjectTypeView[];
  linkTypes: LinkTypeView[];
}>();

const { pick } = useI18n();

const objectTypeColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: "ObjectType", width: "160px", nowrap: true },
  { key: "domains", label: pick("归属业务域", "Domains"), width: "minmax(140px, 1fr)" },
  { key: "properties", label: pick("动态演化属性", "Evolved Properties"), width: "minmax(200px, 1.5fr)" },
  { key: "count", label: pick("实例", "Count"), width: "74px", align: "right", nowrap: true },
]);

const linkTypeColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: "LinkType", width: "170px", nowrap: true },
  { key: "endpoints", label: pick("端点类型与基数", "Endpoints & Cardinality"), width: "minmax(200px, 1.5fr)" },
  { key: "statuses", label: pick("观察到的状态", "Statuses"), width: "minmax(140px, 1fr)" },
  { key: "count", label: pick("边数", "Count"), width: "74px", align: "right", nowrap: true },
]);
</script>

<template>
  <div class="f-schema-panel">
    <h2 class="f-sec-title">{{ pick("动态对象类型 (ObjectTypes)", "ObjectTypes") }}</h2>
    <FluentDataList :items="objectTypes" :columns="objectTypeColumns" row-key="name">
      <template #cell-name="{ item }">
        <FluentBadge tone="brand">{{ item.name }}</FluentBadge>
        <span class="f-sub" style="margin-inline-start: 6px">v{{ item.version || 1 }}</span>
      </template>
      <template #cell-domains="{ item }">
        <span class="f-sub">{{ (item.domain_api_names || []).join(", ") || "-" }}</span>
      </template>
      <template #cell-properties="{ item }">
        <code>{{ (item.properties || []).map((p) => p.name).slice(0, 8).join(", ") || "-" }}</code>
      </template>
      <template #cell-count="{ item }">
        <span class="f-num">{{ item.instance_count }}</span>
      </template>
      <template #empty>
        <FluentEmptyState :title="pick('暂无对象类型', 'No ObjectTypes')" />
      </template>
    </FluentDataList>

    <h2 class="f-sec-title">{{ pick("动态关系类型 (LinkTypes)", "LinkTypes") }}</h2>
    <FluentDataList :items="linkTypes" :columns="linkTypeColumns" row-key="api_name">
      <template #cell-name="{ item }">
        <FluentBadge tone="info">{{ item.api_name }}</FluentBadge>
      </template>
      <template #cell-endpoints="{ item }">
        <span class="f-sub">
          {{ (item.source_object_types || []).join("/") || "*" }} →
          {{ (item.target_object_types || []).join("/") || "*" }}
          ({{ item.cardinality }})
        </span>
      </template>
      <template #cell-statuses="{ item }">
        <code>{{ (item.allowed_statuses || []).join(", ") }}</code>
      </template>
      <template #cell-count="{ item }">
        <span class="f-num">{{ item.link_count }}</span>
      </template>
      <template #empty>
        <FluentEmptyState :title="pick('暂无关系类型', 'No LinkTypes')" />
      </template>
    </FluentDataList>
  </div>
</template>

<style scoped>
.f-schema-panel { display: flex; flex-direction: column; gap: var(--space-l); }
.f-sec-title { margin: 0; font-size: var(--font-size-400); font-weight: var(--font-weight-semibold); }
.f-sub { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); }
.f-num { font-variant-numeric: tabular-nums; }
</style>
