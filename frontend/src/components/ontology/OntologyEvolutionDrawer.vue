<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import { systemApi } from "@/api/modules/system";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { OntologyEvolutionEvent } from "@/types/api";
import { formatDateTime } from "@/utils/format";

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
const scopeMode = ref<"all" | "current">("all");
const fetchLimit = ref(60);
const loadError = ref<string | null>(null);
const llmAvailable = ref(false);
let reqSeq = 0;

const visibleEvents = computed(() => {
  if (scopeMode.value === "all" || !props.activeDomain) {
    return events.value;
  }
  return events.value.filter(
    (e) =>
      e.domain_api_name === props.activeDomain ||
      e.event_type === "ontology_rebuilt" ||
      !e.domain_api_name,
  );
});

const loadAction = useAsyncAction(async () => {
  const seq = ++reqSeq;
  loadError.value = null;
  try {
    // Always fetch unfiltered when scopeMode === "all", or fetch enough to keep global rebuild events visible
    const res = await ontologyApi.listEvolution(undefined, fetchLimit.value);
    if (seq !== reqSeq) return;
    events.value = res.data;
    revision.value = res.ontology_revision;
  } catch (err) {
    if (seq === reqSeq) {
      loadError.value = err instanceof Error ? err.message : String(err);
    }
    throw err;
  }
});

const rebuildAction = useAsyncAction(async () => {
  const res = await ontologyApi.rebuildDynamic(llmAvailable.value);
  const modeLabel = res.llm_used
    ? pick("LLM 语义分析", "LLM semantic analysis")
    : pick("离线启发式", "heuristic fallback");
  toast.success(
    pick(
      `动态本体已通过${modeLabel}重建至 Rev #${res.ontology_revision}（${res.domains} 业务域 / ${res.object_types} 对象类 / ${res.link_types} 关系类）`,
      `Rebuilt dynamic ontology (${modeLabel}) to rev #${res.ontology_revision}.`,
    ),
  );
  await loadAction.run();
  emit("rebuilt");
});

function loadMore() {
  fetchLimit.value = Math.min(fetchLimit.value + 60, 500);
  loadAction.run();
}

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      fetchLimit.value = 60;
      if (!props.activeDomain) scopeMode.value = "all";
      loadAction.run();
      try {
        const doc = await systemApi.getDoctor(false);
        const provider = String(doc.providers?.llm_provider ?? "");
        llmAvailable.value = Boolean(provider) && !provider.includes("Heuristic");
      } catch {
        llmAvailable.value = false;
      }
    }
  },
);

watch(
  () => props.activeDomain,
  (dom) => {
    if (!dom) scopeMode.value = "all";
  },
);

const columns = computed<DataListColumn[]>(() => [
  { key: "rev", label: pick("版本 / 时间", "Rev / Time"), width: "136px", nowrap: true },
  { key: "summary", label: pick("演进事件与变更摘要", "Evolution Event"), width: "minmax(220px, 2fr)" },
  { key: "domain", label: pick("业务域 / 触发", "Domain / Trigger"), width: "145px", nowrap: true },
]);
</script>

<template>
  <FluentDrawer
    :open="open"
    size="lg"
    :title="pick('演进日志', 'Evolution Log')"
    :subtitle="`Rev #${revision}`"
    @update:open="(v) => emit('update:open', v)"
  >
    <div class="f-evo-body">
      <div class="f-evo-toolbar">
        <div class="f-evo-left">
          <div
            v-if="activeDomain"
            class="f-evo-scope"
            role="group"
            :aria-label="pick('演进日志域范围', 'Evolution log domain scope')"
          >
            <FluentButton
              type="button"
              size="sm"
              :appearance="scopeMode === 'all' ? 'primary' : 'subtle'"
              @click="scopeMode = 'all'"
            >
              {{ pick("全部域", "All Domains") }}
            </FluentButton>
            <FluentButton
              type="button"
              size="sm"
              :appearance="scopeMode === 'current' ? 'primary' : 'subtle'"
              @click="scopeMode = 'current'"
            >
              {{ pick(`当前域 (${activeDomain})`, `Current (${activeDomain})`) }}
            </FluentButton>
          </div>
          <span class="f-evo-meta" role="status" aria-live="polite">
            {{ pick("显示", "Showing") }} {{ visibleEvents.length }} {{ pick("条演进记录", "events") }}
          </span>
        </div>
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

      <FluentEmptyState
        v-if="loadError && !events.length"
        :title="pick('加载演进日志失败', 'Failed to load evolution log')"
        :description="loadError"
      >
        <template #action>
          <FluentButton type="button" appearance="primary" @click="loadAction.run()">
            {{ pick("重试", "Retry") }}
          </FluentButton>
        </template>
      </FluentEmptyState>

      <template v-else>
        <FluentDataList :items="visibleEvents" :columns="columns">
          <template #cell-rev="{ item }">
            <div class="f-evo-rev-cell">
              <FluentBadge tone="brand">Rev #{{ item.schema_version }}</FluentBadge>
              <span class="f-evo-time">{{ formatDateTime(item.created_at) }}</span>
            </div>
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
              <FluentBadge tone="neutral">{{ item.domain_api_name || pick("全局", "Global") }}</FluentBadge>
              <FluentBadge tone="info">{{ item.trigger }}</FluentBadge>
            </div>
          </template>
          <template #empty>
            <FluentEmptyState
              :title="
                loadAction.loading.value
                  ? pick('正在加载演进日志...', 'Loading evolution events...')
                  : pick('暂无演进记录', 'No evolution events yet')
              "
              :description="pick('收录新文档或点击「从文档库重建动态本体」即可生成演进审计流。', 'Ingest a document or click Rebuild from Docs.')"
            />
          </template>
        </FluentDataList>

        <div v-if="events.length >= fetchLimit && fetchLimit < 500" class="f-evo-more">
          <FluentButton type="button" size="sm" appearance="secondary" :loading="loadAction.loading.value" @click="loadMore">
            {{ pick("加载更多记录", "Load more events") }}
          </FluentButton>
        </div>
      </template>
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

.f-evo-left,
.f-evo-scope {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-evo-rev-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}

.f-evo-time {
  font-size: var(--font-size-100);
  color: var(--color-neutral-foreground-3);
  font-variant-numeric: tabular-nums;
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

.f-evo-more {
  display: flex;
  justify-content: center;
}
</style>
