<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { wikiApi } from "@/api/modules/wiki";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useAppStore } from "@/stores/app";
import { renderMarkdown } from "@/utils/format";

const route = useRoute();
const router = useRouter();
const { pick } = useI18n();
const appStore = useAppStore();

const pageTab = computed({
  get: () => String(route.params.page || "getting-started"),
  set: (val: string) => {
    router.push(`/docs/${val}`);
  },
});

const rawWikiContent = ref("");

const loadSystemDoc = useAsyncAction(async (slug: string) => {
  const res = await wikiApi.getPage(slug);
  rawWikiContent.value = res.content;
});

watch(
  pageTab,
  (tab) => {
    if (tab === "schema" || tab === "log") {
      rawWikiContent.value = "";
      loadSystemDoc.run(tab);
    }
  },
  { immediate: true },
);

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
  { id: "4", cmd: "doc-tor linkml --out-dir ./schema", desc: pick("导出标准 LinkML Schema 与强类型数据实例 YAML", "Export LinkML schema & typed data YAML") },
  { id: "5", cmd: "doc-tor mcp --data-dir ./.doc-tor", desc: pick("启动标准 MCP stdio 服务供外部 Agent 调用", "Start MCP stdio server for external agents") },
  { id: "6", cmd: "doc-tor wiki lint --strict", desc: pick("校验笔记出处溯源与源码版本一致性", "Strict governance lint on notes") },
]);

const presetColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("预设", "Preset"), width: "140px", nowrap: true },
  { key: "llm", label: "LLM", width: "minmax(160px, 1fr)" },
  { key: "emb", label: "Embedding", width: "minmax(160px, 1fr)" },
]);
</script>

<template>
  <div class="f-docs-ref">
    <div class="f-page-head">
      <h1 class="f-page-title">{{ pick("教程与参考", "Documentation") }}</h1>
    </div>

    <FluentPivot v-model="pageTab" :tabs="tabs" :aria-label="pick('文档章节', 'Doc sections')" />

    <div v-if="pageTab === 'getting-started'" class="f-ref-stack">
      <div class="f-prose f-intro-prose">
        <h2>{{ pick("常用命令", "CLI Reference") }}</h2>
      </div>
      <FluentDataList :items="cliRows" :columns="cliColumns" dense>
        <template #cell-cmd="{ item }"><code>{{ item.cmd }}</code></template>
      </FluentDataList>
    </div>

    <div v-else-if="pageTab === 'presets'" class="f-ref-stack">
      <FluentDataList :items="appStore.presets?.presets || []" :columns="presetColumns" row-key="name">
        <template #cell-name="{ item }">
          <FluentBadge tone="brand">{{ item.name }}</FluentBadge>
        </template>
        <template #cell-llm="{ item }"><code>{{ item.llm_model || "-" }}</code></template>
        <template #cell-emb="{ item }">
          <code>{{ item.embedding_model || "-" }} ({{ item.embedding_dim ?? "-" }}d)</code>
        </template>
      </FluentDataList>
    </div>

    <article v-else class="f-prose f-intro-prose" v-html="renderMarkdown(rawWikiContent || pick('加载中...', 'Loading...'))" />
  </div>
</template>

<style scoped>
.f-docs-ref,
.f-ref-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-intro-prose {
  max-width: 78ch;
}
</style>
