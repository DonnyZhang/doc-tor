<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { wikiApi } from "@/api/modules/wiki";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useWikiStore } from "@/stores/wiki";
import type { WikiPageDetail, WikiPageSummary } from "@/types/api";
import { formatDateTime, renderMarkdown } from "@/utils/format";

const { pick } = useI18n();
const toast = useToast();
const wikiStore = useWikiStore();

const activeTab = ref("pages");
const typeFilter = ref("all");
const readerOpen = ref(false);
const activePage = ref<WikiPageDetail | null>(null);
const editorOpen = ref(false);

const editSlug = ref("");
const editTitle = ref("");
const editContent = ref("");
const editNote = ref("");

const tabs = computed<PivotTab[]>(() => [
  { id: "pages", label: pick("笔记页面", "Pages"), count: wikiStore.pages.length },
  { id: "lint", label: pick("Lint 校验", "Lint"), count: wikiStore.lintIssues.length },
]);

const filteredPages = computed(() =>
  wikiStore.pages.filter((p) => {
    if (typeFilter.value === "all") return true;
    if (typeFilter.value === "system") return ["index", "schema", "log"].includes(p.page_type);
    return p.page_type === typeFilter.value;
  }),
);

const pageColumns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("页面标题与 Slug", "Page & Slug"), width: "minmax(220px, 2fr)" },
  { key: "type", label: pick("类型", "Type"), width: "104px", nowrap: true },
  { key: "updated", label: pick("更新时间", "Updated"), width: "145px", nowrap: true },
]);

const lintColumns = computed<DataListColumn[]>(() => [
  { key: "severity", label: pick("级别", "Severity"), width: "92px", nowrap: true },
  { key: "slug", label: pick("页面", "Slug"), width: "180px", nowrap: true },
  { key: "category", label: pick("类别", "Category"), width: "130px", nowrap: true },
  { key: "message", label: pick("问题说明", "Issue"), width: "minmax(220px, 2fr)" },
]);

const openPageAction = useAsyncAction(async (item: WikiPageSummary) => {
  activePage.value = await wikiApi.getPage(item.slug);
  readerOpen.value = true;
});

const compileAction = useAsyncAction(async () => {
  const res = await wikiApi.compile();
  toast.success(pick(`已编译 ${res.compiled} 页 LLM Wiki`, `Compiled ${res.compiled} pages.`));
  await wikiStore.fetchAll();
});

const stampAction = useAsyncAction(async () => {
  if (!activePage.value) return;
  await wikiApi.stamp(activePage.value.slug, "Stamped from Fluent Web UI");
  toast.success(pick("已登记最新源码版本", "Stamped source checksums."));
  await wikiStore.fetchAll();
});

const deletePageAction = useAsyncAction(async () => {
  if (!activePage.value) return;
  if (!window.confirm(pick(`删除笔记「${activePage.value.title}」？`, `Delete '${activePage.value.title}'?`))) return;
  await wikiApi.deletePage(activePage.value.slug);
  readerOpen.value = false;
  toast.success(pick("已删除笔记", "Note deleted."));
  await wikiStore.fetchAll();
});

const savePageAction = useAsyncAction(async () => {
  if (!editSlug.value.trim()) {
    toast.warning(pick("请输入页面 Slug", "Slug is required."));
    return;
  }
  const saved = await wikiApi.savePage(editSlug.value.trim(), {
    title: editTitle.value.trim() || editSlug.value.trim(),
    content: editContent.value,
    note: editNote.value.trim() || undefined,
  });
  activePage.value = saved;
  editorOpen.value = false;
  toast.success(pick("已保存笔记", "Note saved."));
  await wikiStore.fetchAll();
});

function openEditor(page?: WikiPageDetail | null) {
  editSlug.value = page?.slug ?? "";
  editTitle.value = page?.title ?? "";
  editContent.value = page?.content ?? "";
  editNote.value = "";
  editorOpen.value = true;
}

onMounted(() => {
  if (!wikiStore.pages.length) wikiStore.fetchAll();
});
</script>

<template>
  <div class="f-wiki-view">
    <div class="f-page-head">
      <div>
        <h1 class="f-page-title">{{ pick("笔记 · LLM Wiki", "Notes · LLM Wiki") }}</h1>
        <p class="f-page-subtitle">
          {{ wikiStore.pages.length }} {{ pick("页面", "pages") }} ·
          {{ wikiStore.errorCount }} err / {{ wikiStore.warningCount }} warn
        </p>
      </div>
      <div class="f-page-actions">
        <a :href="wikiApi.exportZipUrl()" class="f-export-link">
          <FluentButton>{{ pick("导出 ZIP", "Export ZIP") }}</FluentButton>
        </a>
        <FluentButton :loading="compileAction.loading.value" @click="compileAction.run()">
          {{ pick("编译 Wiki", "Compile") }}
        </FluentButton>
        <FluentButton appearance="primary" @click="openEditor(null)">
          + {{ pick("新建笔记", "New Note") }}
        </FluentButton>
      </div>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('笔记视图', 'Wiki views')" />

    <section v-if="activeTab === 'pages'" class="f-wiki-sec">
      <div class="f-chip-row">
        <button
          v-for="k in ['all', 'concept', 'entity', 'synthesis', 'system']"
          :key="k"
          type="button"
          class="f-chip"
          :aria-pressed="typeFilter === k"
          @click="typeFilter = k"
        >
          {{ k }}
        </button>
      </div>

      <FluentDataList
        :items="filteredPages"
        :columns="pageColumns"
        row-key="slug"
        clickable
        @select="openPageAction.run"
      >
        <template #cell-title="{ item }">
          <div class="f-page-item-title">{{ item.title }}</div>
          <code class="f-slug">{{ item.slug }}</code>
        </template>
        <template #cell-type="{ item }">
          <FluentBadge tone="info">{{ item.page_type }}</FluentBadge>
        </template>
        <template #cell-updated="{ item }">
          <span class="f-num f-muted">{{ formatDateTime(item.updated_at) }}</span>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('暂无笔记页面', 'No wiki pages yet')" />
        </template>
      </FluentDataList>
    </section>

    <section v-else class="f-wiki-sec">
      <FluentDataList
        :items="wikiStore.lintIssues"
        :columns="lintColumns"
        :row-key="(i, idx) => `${i.slug}-${i.category}-${idx}`"
        dense
      >
        <template #cell-severity="{ item }">
          <FluentBadge :tone="item.severity === 'error' ? 'danger' : 'warning'">
            {{ item.severity }}
          </FluentBadge>
        </template>
        <template #cell-slug="{ item }">
          <code>{{ item.slug }}</code>
        </template>
        <template #empty>
          <FluentEmptyState :title="pick('✓ Lint 校验全部通过', '✓ All lint checks passed')" />
        </template>
      </FluentDataList>
    </section>

    <FluentDrawer
      v-model:open="readerOpen"
      size="lg"
      :title="activePage?.title || ''"
      :subtitle="activePage?.slug"
    >
      <template #header-actions>
        <FluentButton size="sm" @click="stampAction.run()">{{ pick("登记版本", "Stamp") }}</FluentButton>
        <FluentButton size="sm" appearance="primary" @click="openEditor(activePage)">
          {{ pick("编辑", "Edit") }}
        </FluentButton>
        <FluentButton size="sm" appearance="danger" @click="deletePageAction.run()">
          {{ pick("删除", "Delete") }}
        </FluentButton>
      </template>
      <div v-if="activePage" class="f-prose" v-html="renderMarkdown(activePage.content)" />
    </FluentDrawer>

    <FluentDrawer
      v-model:open="editorOpen"
      size="md"
      :title="editSlug ? pick('编辑笔记', 'Edit Note') : pick('新建笔记', 'New Note')"
    >
      <form id="f-wiki-form" class="f-form-stack" @submit.prevent="savePageAction.run()">
        <label class="f-field">
          <span class="f-label">Slug</span>
          <input v-model="editSlug" class="f-input" placeholder="concepts/my-topic" required />
        </label>
        <label class="f-field">
          <span class="f-label">{{ pick("标题", "Title") }}</span>
          <input v-model="editTitle" class="f-input" required />
        </label>
        <label class="f-field">
          <span class="f-label">Markdown</span>
          <textarea v-model="editContent" class="f-textarea" rows="12" required />
        </label>
        <label class="f-field">
          <span class="f-label">{{ pick("变更备注（可选）", "Change Note") }}</span>
          <input v-model="editNote" class="f-input" />
        </label>
      </form>
      <template #footer>
        <FluentButton @click="editorOpen = false">{{ pick("取消", "Cancel") }}</FluentButton>
        <FluentButton type="submit" form="f-wiki-form" appearance="primary" :loading="savePageAction.loading.value">
          {{ pick("保存", "Save") }}
        </FluentButton>
      </template>
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-wiki-view,
.f-wiki-sec {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-export-link {
  text-decoration: none;
}

.f-page-item-title {
  font-weight: var(--font-weight-semibold);
}

.f-slug {
  font-size: 11.5px;
}

.f-muted {
  color: var(--color-neutral-foreground-3);
  font-size: var(--font-size-200);
}
</style>
