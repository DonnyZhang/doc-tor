<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { apiDownloadBlob } from "@/api/client";
import { wikiApi } from "@/api/modules/wiki";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import MarkdownViewer from "@/components/ui/MarkdownViewer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useWikiStore } from "@/stores/wiki";
import type { WikiLintIssue, WikiPageDetail, WikiPageSummary } from "@/types/api";
import { formatDateTime } from "@/utils/format";

const TYPE_LABELS: Record<string, [string, string]> = {
  source: ["文档源", "source"], concept: ["概念", "concept"], entity: ["实体", "entity"],
  index: ["索引", "index"], schema: ["规范", "schema"], log: ["日志", "log"],
};

const route = useRoute();
const router = useRouter();
const { pick } = useI18n();
const toast = useToast();
const wikiStore = useWikiStore();

const typeFilter = ref("all");
const readerOpen = ref(false);
const activePage = ref<WikiPageDetail | null>(null);
const editorOpen = ref(false);
const isEditingExisting = ref(false);
const form = reactive({ slug: "", title: "", body: "", pageType: "concept", note: "" });
let openSeq = 0;

const activeTab = computed<"pages" | "lint">({
  get: () => (route.query.tab === "lint" ? "lint" : "pages"),
  set: (tab) => {
    const query = { ...route.query };
    if (tab === "lint") query.tab = "lint";
    else delete query.tab;
    router.replace({ query });
  },
});

const tabs = computed<PivotTab[]>(() => [
  { id: "pages", label: pick("笔记页面", "Pages"), count: wikiStore.pages.length },
  { id: "lint", label: pick("Lint 校验", "Lint"), count: wikiStore.lintIssues.length },
]);

const typeFilterOptions = computed(() => [
  { id: "all", label: pick("全部", "All") },
  { id: "source", label: pick("文档源", "Source") },
  { id: "concept", label: pick("概念笔记", "Concept") },
  { id: "entity", label: pick("实体页", "Entity") },
  { id: "system", label: pick("系统页", "System") },
]);

const filteredPages = computed(() =>
  wikiStore.pages.filter((p) =>
    typeFilter.value === "all"
      ? true
      : typeFilter.value === "system"
        ? ["index", "schema", "log"].includes(p.page_type)
        : p.page_type === typeFilter.value,
  ),
);

const canEditPage = computed(() => Boolean(activePage.value && !["index", "log"].includes(activePage.value.slug)));
const canDeletePage = computed(() => Boolean(activePage.value && !["index", "schema", "log"].includes(activePage.value.slug)));
const canStampPage = computed(() => Boolean(activePage.value && activePage.value.slug !== "log"));
const activePageContent = computed(() => activePage.value?.body ?? activePage.value?.content ?? "");

const pageColumns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("页面标题与 Slug", "Page & Slug"), width: "minmax(200px, 2fr)" },
  { key: "type", label: pick("类型", "Type"), width: "96px", nowrap: true },
  { key: "updated", label: pick("更新时间", "Updated"), width: "145px", nowrap: true },
]);

const lintColumns = computed<DataListColumn[]>(() => [
  { key: "severity", label: pick("级别", "Severity"), width: "86px", nowrap: true },
  { key: "slug", label: pick("页面", "Slug"), width: "minmax(130px, 1.1fr)" },
  { key: "category", label: pick("规则", "Rule"), width: "126px", nowrap: true },
  { key: "message", label: pick("问题与建议", "Issue & Suggestion"), width: "minmax(190px, 2fr)" },
]);

const pageTypeLabel = (type: string) => (TYPE_LABELS[type] ? pick(TYPE_LABELS[type][0], TYPE_LABELS[type][1]) : type);

const openPageBySlugAction = useAsyncAction(async (slug: string) => {
  const seq = ++openSeq;
  const page = await wikiApi.getPage(slug);
  if (seq !== openSeq) return;
  activePage.value = page;
  readerOpen.value = true;
});

const openPage = (item: WikiPageSummary) => openPageBySlugAction.run(item.slug);
const openLintIssue = (issue: WikiLintIssue) => {
  const slug = issue.page_slug || issue.slug;
  if (slug) openPageBySlugAction.run(slug);
};

const exportZipAction = useAsyncAction(() => apiDownloadBlob("/api/v1/wiki/export", "doc-tor-wiki.zip"));

const compileAction = useAsyncAction(async () => {
  const res = await wikiApi.compile();
  toast.success(pick(`已编译 ${res.compiled} 页笔记`, `Compiled ${res.compiled} pages.`));
  await wikiStore.fetchAll();
});

const stampAction = useAsyncAction(async () => {
  if (!activePage.value) return;
  activePage.value = await wikiApi.stamp(activePage.value.slug, "Stamped from Fluent Web UI");
  toast.success(pick("已登记最新源码版本", "Stamped source checksums."));
  await wikiStore.fetchAll();
});

const deletePageAction = useAsyncAction(async () => {
  if (!activePage.value) return;
  if (!window.confirm(pick(`删除笔记「${activePage.value.title}」？`, `Delete '${activePage.value.title}'?`))) return;
  await wikiApi.deletePage(activePage.value.slug);
  readerOpen.value = false;
  activePage.value = null;
  toast.success(pick("已删除笔记", "Note deleted."));
  await wikiStore.fetchAll();
});

const savePageAction = useAsyncAction(async () => {
  const slug = form.slug.trim();
  if (!slug) {
    toast.warning(pick("请输入页面 Slug", "Slug is required."));
    return;
  }
  activePage.value = await wikiApi.savePage(slug, {
    title: form.title.trim() || slug,
    body: form.body,
    page_type: form.pageType || "concept",
    note: form.note.trim() || undefined,
  });
  editorOpen.value = false;
  toast.success(pick("已保存笔记", "Note saved."));
  await wikiStore.fetchAll();
});

function openEditor(page?: WikiPageDetail | null) {
  isEditingExisting.value = Boolean(page);
  Object.assign(form, {
    slug: page?.slug ?? "",
    title: page?.title ?? "",
    body: page?.body ?? page?.content ?? "",
    pageType: page?.page_type ?? "concept",
    note: "",
  });
  editorOpen.value = true;
}

watch(
  () => route.query.slug,
  (slug) => {
    const target = typeof slug === "string" ? slug.trim() : "";
    if (target) openPageBySlugAction.run(target);
  },
  { immediate: true },
);

watch(readerOpen, (open) => {
  if (!open && route.query.slug) {
    const query = { ...route.query };
    delete query.slug;
    router.replace({ query });
  }
});

onMounted(() => wikiStore.fetchAll());
</script>

<template>
  <div class="f-wiki-view">
    <div class="f-page-head">
      <div>
        <h1 class="f-page-title">{{ pick("笔记", "Notes") }}</h1>
        <p class="f-page-subtitle">
          {{ wikiStore.pages.length }} {{ pick("页面", "pages") }} ·
          {{ wikiStore.errorCount }} {{ pick("项错误", "errors") }} /
          {{ wikiStore.warningCount }} {{ pick("项警告", "warnings") }}
        </p>
      </div>
      <div class="f-page-actions">
        <FluentButton :loading="exportZipAction.loading.value" @click="exportZipAction.run()">{{ pick("导出 ZIP", "Export ZIP") }}</FluentButton>
        <FluentButton :loading="compileAction.loading.value" @click="compileAction.run()">{{ pick("编译 Wiki", "Compile") }}</FluentButton>
        <FluentButton appearance="primary" @click="openEditor(null)">+ {{ pick("新建笔记", "New Note") }}</FluentButton>
      </div>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('笔记视图', 'Wiki views')" />

    <section v-if="activeTab === 'pages'" class="f-wiki-sec">
      <div class="f-chip-row">
        <button v-for="opt in typeFilterOptions" :key="opt.id" type="button" class="f-chip" :aria-pressed="typeFilter === opt.id" @click="typeFilter = opt.id">
          {{ opt.label }}
        </button>
      </div>

      <FluentDataList :items="filteredPages" :columns="pageColumns" row-key="slug" clickable @select="openPage">
        <template #cell-title="{ item }">
          <div class="f-page-item-title">{{ item.title }}</div>
          <code class="f-slug">{{ item.slug }}</code>
        </template>
        <template #cell-type="{ item }"><FluentBadge tone="info">{{ pageTypeLabel(item.page_type) }}</FluentBadge></template>
        <template #cell-updated="{ item }"><span class="f-num f-muted">{{ formatDateTime(item.updated_at) }}</span></template>
        <template #empty>
          <FluentEmptyState
            :title="wikiStore.loadError ? pick('笔记加载失败', 'Failed to load notes') : pick('暂无笔记页面', 'No wiki pages yet')"
            :description="wikiStore.loadError || undefined"
          >
            <template v-if="wikiStore.loadError" #action>
              <FluentButton appearance="primary" @click="wikiStore.fetchAll()">{{ pick("重试", "Retry") }}</FluentButton>
            </template>
          </FluentEmptyState>
        </template>
      </FluentDataList>
    </section>

    <section v-else class="f-wiki-sec">
      <FluentDataList
        :items="wikiStore.lintIssues" :columns="lintColumns" clickable dense
        :row-key="(i, idx) => `${i.page_slug || i.slug || 'page'}-${i.rule_id || i.category}-${idx}`"
        @select="openLintIssue"
      >
        <template #cell-severity="{ item }">
          <FluentBadge :tone="item.severity === 'error' ? 'danger' : 'warning'">
            {{ item.severity === "error" ? pick("错误", "Error") : pick("警告", "Warning") }}
          </FluentBadge>
        </template>
        <template #cell-slug="{ item }"><code class="f-slug">{{ item.page_slug || item.slug || "-" }}</code></template>
        <template #cell-category="{ item }">
          <div>{{ item.category }}</div>
          <code v-if="item.rule_id" class="f-slug">{{ item.rule_id }}</code>
        </template>
        <template #cell-message="{ item }">
          <div>{{ item.message }}</div>
          <div v-if="item.suggestion" class="f-muted">{{ item.suggestion }}</div>
        </template>
        <template #empty>
          <FluentEmptyState
            :title="wikiStore.loadError ? pick('Lint 状态获取失败', 'Failed to load lint issues') : pick('✓ Lint 校验全部通过', '✓ All lint checks passed')"
            :description="wikiStore.loadError || undefined"
          >
            <template v-if="wikiStore.loadError" #action>
              <FluentButton appearance="primary" @click="wikiStore.fetchAll()">{{ pick("重试", "Retry") }}</FluentButton>
            </template>
          </FluentEmptyState>
        </template>
      </FluentDataList>
    </section>

    <FluentDrawer v-model:open="readerOpen" size="lg" :title="activePage?.title || ''" :subtitle="activePage?.slug">
      <template #header-actions>
        <FluentButton v-if="canStampPage" size="sm" :loading="stampAction.loading.value" @click="stampAction.run()">{{ pick("登记版本", "Stamp") }}</FluentButton>
        <FluentButton v-if="canEditPage" size="sm" appearance="primary" @click="openEditor(activePage)">{{ pick("编辑", "Edit") }}</FluentButton>
        <FluentButton v-if="canDeletePage" size="sm" appearance="danger" :loading="deletePageAction.loading.value" @click="deletePageAction.run()">{{ pick("删除", "Delete") }}</FluentButton>
      </template>
      <MarkdownViewer
        v-if="readerOpen && activePage"
        :key="activePage.slug"
        :content="activePageContent"
        :title="activePage.title"
      />
    </FluentDrawer>

    <FluentDrawer v-model:open="editorOpen" size="md" :title="isEditingExisting ? pick('编辑笔记', 'Edit Note') : pick('新建笔记', 'New Note')">
      <form id="f-wiki-form" class="f-form-stack" @submit.prevent="savePageAction.run()">
        <label class="f-field"><span class="f-label">Slug</span><input v-model="form.slug" class="f-input" :class="{ 'is-readonly': isEditingExisting }" :readonly="isEditingExisting" placeholder="concepts/my-topic" required /></label>
        <label class="f-field"><span class="f-label">{{ pick("标题", "Title") }}</span><input v-model="form.title" class="f-input" required /></label>
        <label class="f-field"><span class="f-label">Markdown</span><textarea v-model="form.body" class="f-textarea" rows="12" required /></label>
        <label class="f-field"><span class="f-label">{{ pick("变更备注（可选）", "Change Note") }}</span><input v-model="form.note" class="f-input" /></label>
      </form>
      <template #footer>
        <FluentButton @click="editorOpen = false">{{ pick("取消", "Cancel") }}</FluentButton>
        <FluentButton type="submit" form="f-wiki-form" appearance="primary" :loading="savePageAction.loading.value">{{ pick("保存", "Save") }}</FluentButton>
      </template>
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-wiki-view, .f-wiki-sec { display: flex; flex-direction: column; gap: var(--space-l); min-width: 0; }
.f-page-item-title { font-weight: var(--font-weight-semibold); }
.f-slug { font-size: var(--font-size-200); }
.f-muted { color: var(--color-neutral-foreground-3); font-size: var(--font-size-200); }
.is-readonly { background: var(--color-neutral-background-3); color: var(--color-neutral-foreground-3); cursor: not-allowed; }
</style>
