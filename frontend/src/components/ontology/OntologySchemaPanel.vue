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
import type { LinkTypeView, ObjectTypeView } from "@/types/api";

const props = defineProps<{
  objectTypes: ObjectTypeView[];
  linkTypes: LinkTypeView[];
  activeDomain?: string;
}>();

const emit = defineEmits<{
  (e: "updated"): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const lockingType = ref("");

const scopedObjectTypes = computed(() => {
  if (!props.activeDomain) return props.objectTypes;
  return props.objectTypes.filter((ot) =>
    (ot.domain_api_names ?? []).includes(props.activeDomain!),
  );
});

const scopedLinkTypes = computed(() => {
  if (!props.activeDomain) return props.linkTypes;
  return props.linkTypes.filter((lt) =>
    (lt.domain_api_names ?? []).includes(props.activeDomain!),
  );
});

const toggleLockAction = useAsyncAction(async (ot: ObjectTypeView) => {
  const key = ot.api_name || ot.name;
  lockingType.value = key;
  try {
    await ontologyApi.updateObjectType(key, { locked: !ot.locked });
    toast.success(
      ot.locked
        ? pick(`已解锁对象类型「${ot.name}」`, `Unlocked ObjectType '${ot.name}'.`)
        : pick(`已锁定对象类型「${ot.name}」`, `Locked ObjectType '${ot.name}'.`),
    );
    emit("updated");
  } finally {
    lockingType.value = "";
  }
});

function statusEntries(lt: LinkTypeView): Array<[string, number]> {
  const dist = lt.status_distribution ?? {};
  return Object.entries(dist).filter(([, cnt]) => Number(cnt) > 0);
}

function statusTone(status: string): "success" | "warning" | "danger" | "info" | "brand" | "neutral" {
  const s = status.toLowerCase();
  if (s === "prohibited") return "danger";
  if (s === "conditional") return "warning";
  if (s === "required") return "brand";
  if (s === "active") return "success";
  if (s === "planned") return "info";
  return "neutral";
}

const objectTypeColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: "ObjectType", width: "180px", nowrap: true },
  { key: "domains", label: pick("归属业务域", "Domains"), width: "minmax(130px, 1fr)" },
  { key: "properties", label: pick("动态演化属性", "Evolved Properties"), width: "minmax(190px, 1.5fr)" },
  { key: "count", label: pick("实例", "Count"), width: "70px", align: "right", nowrap: true },
  { key: "actions", label: pick("治理", "Governance"), width: "92px", align: "right", nowrap: true },
]);

const linkTypeColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: "LinkType", width: "170px", nowrap: true },
  { key: "endpoints", label: pick("端点类型与基数", "Endpoints & Cardinality"), width: "minmax(190px, 1.4fr)" },
  { key: "statuses", label: pick("状态分布", "Status Distribution"), width: "minmax(160px, 1.2fr)" },
  { key: "count", label: pick("边数", "Count"), width: "70px", align: "right", nowrap: true },
]);
</script>

<template>
  <div class="f-schema-panel">
    <div v-if="activeDomain" class="f-scope-banner" role="status">
      <FluentBadge tone="info">{{ pick("当前域过滤", "Domain Scope") }}: {{ activeDomain }}</FluentBadge>
      <span class="f-sub">
        {{ pick(`显示 ${scopedObjectTypes.length} 个对象类、${scopedLinkTypes.length} 个关系类`, `Showing ${scopedObjectTypes.length} ObjectTypes and ${scopedLinkTypes.length} LinkTypes`) }}
      </span>
    </div>

    <h2 class="f-sec-title">{{ pick("动态对象类型 (ObjectTypes)", "ObjectTypes") }}</h2>
    <FluentDataList :items="scopedObjectTypes" :columns="objectTypeColumns" row-key="name">
      <template #cell-name="{ item }">
        <div class="f-chip-row">
          <FluentBadge tone="brand">{{ item.name }}</FluentBadge>
          <span class="f-sub">v{{ item.version || 1 }}</span>
          <FluentBadge v-if="item.locked" tone="warning">{{ pick("已锁定", "Locked") }}</FluentBadge>
        </div>
      </template>
      <template #cell-domains="{ item }">
        <span class="f-sub">{{ (item.domain_api_names || []).join(", ") || "-" }}</span>
      </template>
      <template #cell-properties="{ item }">
        <div class="f-chip-row">
          <code>{{ (item.properties || []).map((p) => p.name).slice(0, 8).join(", ") || "-" }}</code>
          <FluentBadge v-if="(item.properties || []).length > 8" tone="neutral">
            +{{ (item.properties || []).length - 8 }}
          </FluentBadge>
        </div>
      </template>
      <template #cell-count="{ item }">
        <span class="f-num">{{ item.instance_count }}</span>
      </template>
      <template #cell-actions="{ item }">
        <FluentButton
          type="button"
          size="sm"
          appearance="subtle"
          :loading="lockingType === (item.api_name || item.name)"
          :disabled="Boolean(lockingType) && lockingType !== (item.api_name || item.name)"
          @click="toggleLockAction.run(item)"
        >
          {{ item.locked ? pick("解锁", "Unlock") : pick("锁定", "Lock") }}
        </FluentButton>
      </template>
      <template #empty>
        <FluentEmptyState :title="pick('暂无对象类型', 'No ObjectTypes')" />
      </template>
    </FluentDataList>

    <h2 class="f-sec-title">{{ pick("动态关系类型 (LinkTypes)", "LinkTypes") }}</h2>
    <FluentDataList :items="scopedLinkTypes" :columns="linkTypeColumns" row-key="api_name">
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
        <div v-if="statusEntries(item).length" class="f-chip-row">
          <FluentBadge
            v-for="[st, cnt] in statusEntries(item)"
            :key="st"
            :tone="statusTone(st)"
          >
            {{ st }} · {{ cnt }}
          </FluentBadge>
        </div>
        <code v-else>{{ (item.allowed_statuses || []).join(", ") || "-" }}</code>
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
.f-scope-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: var(--space-xs) var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}
.f-sec-title { margin: 0; font-size: var(--font-size-400); font-weight: var(--font-weight-semibold); }
.f-chip-row { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.f-sub { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); }
.f-num { font-variant-numeric: tabular-nums; }
</style>
