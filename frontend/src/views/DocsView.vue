<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { wikiApi } from "@/api/modules/wiki";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import MarkdownViewer from "@/components/ui/MarkdownViewer.vue";
import { useI18n } from "@/composables/useI18n";
import { useAppStore } from "@/stores/app";

const ALLOWED_TABS = new Set(["getting-started", "presets", "schema", "log"]);

const route = useRoute();
const router = useRouter();
const { pick } = useI18n();
const appStore = useAppStore();

const pageTab = computed({
  get: () => {
    const raw = String(route.params.page || "getting-started");
    return ALLOWED_TABS.has(raw) ? raw : "getting-started";
  },
  set: (val: string) => {
    router.push(`/docs/${ALLOWED_TABS.has(val) ? val : "getting-started"}`);
  },
});

const rawWikiContent = ref("");
const activeDocTitle = ref("");
const docLoading = ref(false);
const docError = ref<string | null>(null);
const presetsLoading = ref(false);
let docReqSeq = 0;

const systemDocTitle = computed(
  () =>
    activeDocTitle.value ||
    (pageTab.value === "schema"
      ? pick("治理规范", "Governance Schema")
      : pick("变更日志", "Changelog")),
);

async function loadSystemDoc(slug: string) {
  const seq = ++docReqSeq;
  docLoading.value = true;
  docError.value = null;
  rawWikiContent.value = "";
  activeDocTitle.value = "";
  try {
    const res = await wikiApi.getPage(slug);
    if (seq !== docReqSeq) return;
    rawWikiContent.value = res.body ?? res.content ?? "";
    activeDocTitle.value = res.title ?? "";
  } catch (err) {
    if (seq !== docReqSeq) return;
    docError.value = err instanceof Error ? err.message : String(err);
  } finally {
    if (seq === docReqSeq) docLoading.value = false;
  }
}

async function ensurePresets(force = false) {
  if (!force && appStore.presets) return;
  presetsLoading.value = true;
  try {
    await appStore.refreshSystem();
  } finally {
    presetsLoading.value = false;
  }
}

watch(
  pageTab,
  (tab) => {
    if (tab === "schema" || tab === "log") {
      loadSystemDoc(tab);
    } else {
      docReqSeq += 1;
      docLoading.value = false;
      docError.value = null;
      rawWikiContent.value = "";
      activeDocTitle.value = "";
      if (tab === "presets" && !appStore.presets) ensurePresets();
    }
  },
  { immediate: true },
);

onMounted(() => {
  if (!appStore.presets) ensurePresets();
});

const tabs = computed<PivotTab[]>(() => [
  { id: "getting-started", label: pick("快速上手", "Getting Started") },
  { id: "presets", label: pick("模型预设", "Model Presets") },
  { id: "schema", label: pick("治理规范", "Governance Schema") },
  { id: "log", label: pick("变更日志", "Changelog") },
]);

const cliColumns = computed<DataListColumn[]>(() => [
  { key: "cmd", label: pick("命令", "Command"), width: "minmax(220px, 1.5fr)" },
  { key: "desc", label: pick("用途", "Purpose"), width: "minmax(220px, 2fr)" },
]);

const cliRows = computed(() => [
  { id: "1", cmd: "doc-tor ingest report.pdf", desc: pick("收录文档并自动更新动态本体与业务域", "Ingest document & evolve dynamic ontology") },
  { id: "2", cmd: "doc-tor query objects --where 'cet1_ratio >= 15'", desc: pick("按业务域、对象类与单位感知属性条件查询实体", "Query objects with domain & unit-aware filters") },
  { id: "3", cmd: "doc-tor dissect report.pdf", desc: pick("剖析实体属性、Link 状态、规则与合规安全垫", "Dissect entities, links, rules & constraints") },
  { id: "4", cmd: "doc-tor drive scan", desc: pick("扫描 Google Drive 同步目录并校验导入合法 LinkML YAML 模型", "Scan Google Drive folder & import valid LinkML YAML") },
  { id: "5", cmd: "doc-tor mcp --data-dir ./.doc-tor", desc: pick("启动标准 MCP stdio 服务供外部 Agent 调用", "Start MCP stdio server for external agents") },
  { id: "6", cmd: "doc-tor wiki lint --strict", desc: pick("校验笔记出处溯源与源码版本一致性", "Strict governance lint on notes") },
]);

const llmPresetColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("提供商", "Provider"), width: "minmax(150px, 1fr)" },
  { key: "models", label: pick("默认模型", "Default Models"), width: "minmax(180px, 1.2fr)" },
  { key: "endpoint", label: pick("接口与说明", "Endpoint & Note"), width: "minmax(200px, 1.6fr)" },
]);

const rerankerColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("重排预设", "Reranker"), width: "minmax(150px, 1fr)" },
  { key: "model", label: pick("默认模型", "Default Model"), width: "minmax(180px, 1.2fr)" },
  { key: "endpoint", label: pick("接口与说明", "Endpoint & Note"), width: "minmax(200px, 1.6fr)" },
]);

const llmPresets = computed(() => appStore.presets?.llm ?? []);
const rerankerPresets = computed(() =>
  Object.entries(appStore.presets?.reranker ?? {}).map(([name, item]) => ({
    name,
    display_name: item.display_name,
    default_model: item.default_model,
    base_url: item.base_url,
    free_tier_note: item.free_tier_note,
  })),
);
</script>

<template>
  <div class="f-docs-ref">
    <div class="f-page-head">
      <h1 class="f-page-title">{{ pick("教程与参考", "Documentation") }}</h1>
    </div>

    <FluentPivot v-model="pageTab" :tabs="tabs" :aria-label="pick('文档章节', 'Doc sections')" />

    <div v-if="pageTab === 'getting-started'" class="f-ref-stack">
      <h2 class="f-sec-heading">{{ pick("常用命令", "CLI Reference") }}</h2>
      <FluentDataList :items="cliRows" :columns="cliColumns" dense>
        <template #cell-cmd="{ item }"><code>{{ item.cmd }}</code></template>
      </FluentDataList>
    </div>

    <div v-else-if="pageTab === 'presets'" class="f-ref-stack">
      <section class="f-ref-stack">
        <h2 class="f-sec-heading">{{ pick("LLM 与向量模型预设", "LLM & Embedding Presets") }}</h2>
        <FluentDataList :items="llmPresets" :columns="llmPresetColumns" row-key="name">
          <template #cell-name="{ item }">
            <div class="f-preset-title">{{ item.display_name }}</div>
            <div class="f-preset-badges">
              <FluentBadge tone="brand">{{ item.name }}</FluentBadge>
              <FluentBadge v-if="!item.requires_api_key" tone="success">{{ pick("本地免 Key", "Local") }}</FluentBadge>
            </div>
          </template>
          <template #cell-models="{ item }">
            <div><span class="f-muted">LLM:</span> <code>{{ item.default_llm_model }}</code></div>
            <div><span class="f-muted">Emb:</span> <code>{{ item.default_embedding_model || "-" }}</code></div>
          </template>
          <template #cell-endpoint="{ item }">
            <div><code>{{ item.base_url }}</code></div>
            <div v-if="item.free_tier_note" class="f-muted">{{ item.free_tier_note }}</div>
          </template>
          <template #empty>
            <FluentEmptyState
              :title="presetsLoading ? pick('正在加载预设...', 'Loading presets...') : pick('暂无模型预设数据', 'No model presets loaded')"
            >
              <template v-if="!presetsLoading" #action>
                <FluentButton appearance="primary" @click="ensurePresets(true)">{{ pick("重试", "Retry") }}</FluentButton>
              </template>
            </FluentEmptyState>
          </template>
        </FluentDataList>
      </section>

      <section v-if="rerankerPresets.length" class="f-ref-stack">
        <h2 class="f-sec-heading">{{ pick("重排器（Reranker）预设", "Reranker Presets") }}</h2>
        <FluentDataList :items="rerankerPresets" :columns="rerankerColumns" row-key="name" dense>
          <template #cell-name="{ item }">
            <div class="f-preset-title">{{ item.display_name }}</div>
            <FluentBadge tone="info">{{ item.name }}</FluentBadge>
          </template>
          <template #cell-model="{ item }"><code>{{ item.default_model }}</code></template>
          <template #cell-endpoint="{ item }">
            <div><code>{{ item.base_url }}</code></div>
            <div v-if="item.free_tier_note" class="f-muted">{{ item.free_tier_note }}</div>
          </template>
        </FluentDataList>
      </section>
    </div>

    <div v-else class="f-ref-stack">
      <FluentEmptyState v-if="docLoading" :title="pick('正在加载文档...', 'Loading document...')" />
      <FluentEmptyState
        v-else-if="docError"
        :title="pick('文档加载失败', 'Failed to load document')"
        :description="docError"
      >
        <template #action>
          <FluentButton appearance="primary" @click="loadSystemDoc(pageTab)">{{ pick("重试", "Retry") }}</FluentButton>
        </template>
      </FluentEmptyState>
      <MarkdownViewer
        v-else-if="rawWikiContent"
        :key="pageTab"
        class="f-intro-prose"
        :content="rawWikiContent"
        :title="systemDocTitle"
      />
      <FluentEmptyState v-else :title="pick('暂无文档内容', 'No content available')" />
    </div>
  </div>
</template>

<style scoped>
.f-docs-ref, .f-ref-stack { display: flex; flex-direction: column; gap: var(--space-l); min-width: 0; }
.f-sec-heading { margin: 0; font-size: var(--font-size-400); font-weight: var(--font-weight-semibold); }
.f-preset-title { font-weight: var(--font-weight-semibold); margin-bottom: 4px; }
.f-preset-badges { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.f-muted { color: var(--color-neutral-foreground-3); font-size: var(--font-size-200); }
.f-ref-stack .f-intro-prose { width: 100%; max-width: min(78ch, 100%); }
</style>
