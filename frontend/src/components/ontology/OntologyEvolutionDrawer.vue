<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { OntologyEvolutionEvent } from "@/types/api";

const props = defineProps<{
  open: boolean;
  activeDomain: string;
}>();

const emit = defineEmits<{
  (e: "update:open", value: boolean): void;
  (e: "rebuilt"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const events = ref<OntologyEvolutionEvent[]>([]);
const revision = ref(0);

const loadAction = useAsyncAction(async () => {
  const res = await ontologyApi.listEvolution(props.activeDomain || undefined, 60);
  events.value = res.data;
  revision.value = res.ontology_revision;
});

const rebuildAction = useAsyncAction(async () => {
  const res = await ontologyApi.rebuildDynamic(false);
  toast.success(
    pick(
      `动态本体已重建至 Rev #${res.ontology_revision}（${res.domains} 业务域 / ${res.object_types} 对象类 / ${res.link_types} 关系类）`,
      `Rebuilt dynamic ontology to rev #${res.ontology_revision}.`,
    ),
  );
  await loadAction.run();
  emit("rebuilt");
});

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) loadAction.run();
  },
);

const columns = computed<DataListColumn[]>(() => [
  { key: "rev", label: pick("版本", "Rev"), width: "74px", nowrap: true },
  { key: "summary", label: pick("演进事件与变更摘要", "Evolution Event"), width: "minmax(220px, 2fr)" },
  { key: "domain", label: pick("业务域 / 触发", "Domain / Trigger"), width: "145px", nowrap: true },
]);
</script>

<template>
  <FluentDrawer
    :open="open"
    size="lg"
    :title="pick('动态本体演进日志', 'Dynamic Ontology Evolution')"
    :subtitle="pick(`当前全局本体版本 Rev #${revision} · 随文档收录/更新/删除自动演进`, `Current Ontology Revision #${revision}`)"
    @update:open="(v) => emit('update:open', v)"
  >
    <div class="f-evo-body">
      <div class="f-evo-toolbar">
        <span class="f-evo-meta">
          {{ pick("共", "Total") }} {{ events.length }} {{ pick("条演进记录", "events") }}
        </span>
        <div class="f-evo-actions">
          <FluentButton type="button" size="sm" :loading="loadAction.loading.value" @click="loadAction.run()">
            {{ pick("刷新", "Refresh") }}
          </FluentButton>
          <FluentButton
            type="button"
            size="sm"
            appearance="primary"
            :loading="rebuildAction.loading.value"
            @click="rebuildAction.run()"
          >
            {{ pick("从文档库重建动态本体", "Rebuild from Docs") }}
          </FluentButton>
        </div>
      </div>

      <FluentDataList :items="events" :columns="columns">
        <template #cell-rev="{ item }">
          <FluentBadge tone="brand">Rev #{{ item.schema_version }}</FluentBadge>
        </template>
        <template #cell-summary="{ item }">
          <div class="f-evo-title">{{ item.summary }}</div>
          <div class="f-evo-sub">
            <code>{{ item.event_type }}</code> · {{ item.target_api_name }}
            <span v-if="item.document_title"> · 《{{ item.document_title }}》</span>
          </div>
        </template>
        <template #cell-domain="{ item }">
          <div class="f-evo-tags">
            <FluentBadge tone="neutral">{{ item.domain_api_name || "*" }}</FluentBadge>
            <FluentBadge tone="info">{{ item.trigger }}</FluentBadge>
          </div>
        </template>
        <template #empty>
          <FluentEmptyState
            :title="pick('暂无演进记录', 'No evolution events yet')"
            :description="pick('收录新文档或点击「从文档库重建动态本体」即可生成演进审计流。', 'Ingest a document or click Rebuild from Docs.')"
          />
        </template>
      </FluentDataList>
    </div>
  </FluentDrawer>
</template>

<style scoped>
.f-evo-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-evo-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-evo-meta,
.f-evo-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-evo-actions,
.f-evo-tags {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-evo-title {
  font-weight: var(--font-weight-semibold);
}
</style>
