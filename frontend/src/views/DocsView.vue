<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { wikiApi } from "@/api/modules/wiki";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentCard from "@/components/ui/FluentCard.vue";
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
  { id: "1", cmd: "doc-tor dissect report.pdf", desc: pick("四维剖析文档实体属性、Link 状态、规则与约束", "4-dimension document dissection") },
  { id: "2", cmd: "doc-tor evaluate --doc <id>", desc: pick("基于监管红线与实测值计算合规评分与安全垫", "Evaluate compliance scorecard & margins") },
  { id: "3", cmd: "doc-tor diff old.pdf new.pdf", desc: pick("跨期对比两份文档的指标变动、红线收紧与下行预警", "Multi-period ontology diff & alerts") },
  { id: "4", cmd: "doc-tor wiki lint --strict", desc: pick("校验 LLM Wiki 出处溯源与版本一致性", "Strict LLM Wiki governance lint") },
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
      <div>
        <h1 class="f-page-title">{{ pick("教程与参考", "Documentation") }}</h1>
        <p class="f-page-subtitle">
          {{ pick("doc-tor CLI、模型预设与 LLM Wiki 治理规范速查", "CLI commands, model presets, and Wiki governance") }}
        </p>
      </div>
    </div>

    <FluentPivot v-model="pageTab" :tabs="tabs" :aria-label="pick('文档章节', 'Doc sections')" />

    <div v-if="pageTab === 'getting-started'" class="f-ref-stack">
      <FluentCard padding="lg">
        <div class="f-prose">
          <h2>{{ pick("1. 核心工作流", "1. Core Workflow") }}</h2>
          <p>
            {{ pick("在「文档」页上传 PDF / Markdown / 网页，点击「剖析」打开右侧滑出窗即可查看合规打分卡、实体属性、Link 状态与规则约束；切换到「跨期对比」即可一键识别多期财报指标变动与下行风险。", "Upload PDF/Markdown/URLs in Documents, click Dissect for the right slide-out drawer, or use Cross-Period Diff.") }}
          </p>
        </div>
      </FluentCard>
      <FluentDataList :items="cliRows" :columns="cliColumns" dense>
        <template #cell-cmd="{ item }">
          <code>{{ item.cmd }}</code>
        </template>
      </FluentDataList>
    </div>

    <div v-else-if="pageTab === 'presets'" class="f-ref-stack">
      <FluentDataList
        :items="appStore.presets?.presets || []"
        :columns="presetColumns"
        row-key="name"
      >
        <template #cell-name="{ item }">
          <FluentBadge tone="brand">{{ item.name }}</FluentBadge>
        </template>
        <template #cell-llm="{ item }">
          <code>{{ item.llm_model || "-" }}</code>
        </template>
        <template #cell-emb="{ item }">
          <code>{{ item.embedding_model || "-" }} ({{ item.embedding_dim ?? "-" }}d)</code>
        </template>
      </FluentDataList>
    </div>

    <FluentCard v-else padding="lg">
      <div class="f-prose" v-html="renderMarkdown(rawWikiContent || pick('加载中...', 'Loading...'))" />
    </FluentCard>
  </div>
</template>

<style scoped>
.f-docs-ref,
.f-ref-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}
</style>
