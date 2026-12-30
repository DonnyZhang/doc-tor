<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { documentsApi } from "@/api/modules/documents";
import DocumentDissectDrawer from "@/components/documents/DocumentDissectDrawer.vue";
import DocumentEditDrawer from "@/components/documents/DocumentEditDrawer.vue";
import DocumentIngestDrawer from "@/components/documents/DocumentIngestDrawer.vue";
import DocumentLogsDrawer from "@/components/documents/DocumentLogsDrawer.vue";
import DocumentRunsList from "@/components/documents/DocumentRunsList.vue";
import DriveSyncPanel from "@/components/documents/DriveSyncPanel.vue";
import OntologyDiffPanel from "@/components/documents/OntologyDiffPanel.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useDocumentsStore } from "@/stores/documents";
import { useDriveStore } from "@/stores/drive";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import type { DocumentItem, ProcessingRunSummary } from "@/types/api";
import { formatDateTime } from "@/utils/format";

const route = useRoute();
const { pick } = useI18n();
const toast = useToast();
const docsStore = useDocumentsStore();
const driveStore = useDriveStore();
const ontologyStore = useOntologyStore();
const wikiStore = useWikiStore();

const VALID_TABS = new Set(["list", "drive", "diff", "runs"]);
const initTab = typeof route.query.tab === "string" && VALID_TABS.has(route.query.tab) ? route.query.tab : "list";
const activeTab = ref(initTab);
const filterQuery = ref("");
const selectedTag = ref("");
const recentRuns = ref<ProcessingRunSummary[]>([]);

const ingestOpen = ref(false);
const dissectOpen = ref(false);
const dissectTarget = ref<{ id: string; title: string } | null>(null);
const editOpen = ref(false);
const editTarget = ref<DocumentItem | null>(null);
const logsOpen = ref(false);
const logsTarget = ref<{ docId?: string; runId?: string; title: string }>({ title: "" });

const tabs = computed<PivotTab[]>(() => [
  { id: "list", label: pick("文档列表", "Documents"), count: docsStore.items.length },
  { id: "drive", label: pick("Drive 同步", "Drive Sync"), count: driveStore.pendingCount || undefined },
  { id: "diff", label: pick("跨期对比", "Cross-Period Diff") },
  { id: "runs", label: pick("处理日志", "Processing Logs"), count: recentRuns.value.length || undefined },
]);

const filteredDocs = computed(() => {
  const q = filterQuery.value.trim().toLowerCase();
  return docsStore.items.filter((doc) => {
    if (selectedTag.value && !(doc.tags ?? []).includes(selectedTag.value)) return false;
    if (!q) return true;
    return (
      doc.title.toLowerCase().includes(q) ||
      doc.format.toLowerCase().includes(q) ||
      (doc.tags ?? []).some((t) => t.toLowerCase().includes(q))
    );
  });
});

const docColumns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("文档标题与来源", "Title & Source"), width: "minmax(220px, 2fr)" },
  { key: "format", label: pick("格式", "Format"), width: "78px", nowrap: true },
  { key: "tags", label: pick("标签", "Tags"), width: "minmax(110px, 0.9fr)" },
  { key: "created_at", label: pick("摄取时间", "Ingested"), width: "140px", nowrap: true },
  { key: "actions", label: pick("操作", "Actions"), width: "248px", align: "right", nowrap: true },
]);

const loadRunsAction = useAsyncAction(async () => {
  recentRuns.value = await documentsApi.getRecentRuns(50);
});

const deleteDocAction = useAsyncAction(async (doc: DocumentItem) => {
  if (!window.confirm(pick(`确认删除文档「${doc.title}」？`, `Delete '${doc.title}'?`))) return;
  await documentsApi.remove(doc.id);
  toast.success(pick(`已删除「${doc.title}」`, `Deleted '${doc.title}'`));
  await refreshAll();
});

async function refreshAll() {
  await Promise.all([
    docsStore.fetchAll(),
    driveStore.fetchStatus(),
    ontologyStore.fetchAll(),
    wikiStore.fetchAll(),
  ]);
}

function openDissect(doc: { id: string; title: string }) {
  dissectTarget.value = { id: doc.id, title: doc.title };
  dissectOpen.value = true;
}

function openEdit(doc: DocumentItem) {
  editTarget.value = doc;
  editOpen.value = true;
}

function openDocLogs(doc: DocumentItem) {
  logsTarget.value = { docId: doc.id, title: `${doc.title} · ${pick("处理日志", "Logs")}` };
  logsOpen.value = true;
}

function openDriveLogs(target: { docId?: string; runId?: string; title: string }) {
  logsTarget.value = {
    docId: target.docId,
    runId: target.runId,
    title: `${target.title} · ${pick("处理日志", "Logs")}`,
  };
  logsOpen.value = true;
}

function openRunLogs(run: ProcessingRunSummary) {
  logsTarget.value = {
    runId: run.run_id,
    title: `${run.document_title || run.run_id} · ${pick("流水线日志", "Run Detail")}`,
  };
  logsOpen.value = true;
}

watch(activeTab, (tab) => {
  if (tab === "runs") loadRunsAction.run();
});

watch(
  () => route.query.tab,
  (qTab) => {
    if (typeof qTab === "string" && VALID_TABS.has(qTab)) activeTab.value = qTab;
  },
);

onMounted(() => {
  if (!docsStore.items.length) docsStore.fetchAll();
  driveStore.fetchStatus();
});
</script>

<template>
  <div class="f-docs-view">
    <div class="f-page-head">
      <div>
        <h1 class="f-page-title">{{ pick("文档源", "Sources") }}</h1>
        <p class="f-page-subtitle">
          {{ docsStore.items.length }} {{ pick("篇已入库", "ingested") }}
          <template v-if="driveStore.pendingCount > 0">
            · {{ driveStore.pendingCount }} {{ pick("篇云端新文档待处理", "pending on Drive") }}
          </template>
        </p>
      </div>
      <div class="f-page-actions">
        <FluentButton v-if="activeTab !== 'drive'" appearance="secondary" @click="activeTab = 'drive'">
          {{
            driveStore.pendingCount > 0
              ? pick(`Drive 待处理 (${driveStore.pendingCount})`, `Drive Pending (${driveStore.pendingCount})`)
              : pick("Drive 同步", "Drive Sync")
          }}
        </FluentButton>
        <FluentButton appearance="primary" @click="ingestOpen = true">
          + {{ pick("添加文档", "Add Document") }}
        </FluentButton>
      </div>
    </div>

    <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('文档视图切换', 'Documents tabs')" />

    <section v-if="activeTab === 'list'" class="f-docs-section">
      <div class="f-docs-toolbar">
        <input
          v-model="filterQuery"
          type="search"
          class="f-input f-docs-search"
          :placeholder="pick('按标题、格式或标签筛选...', 'Filter by title, format, or tag...')"
        />
        <div v-if="docsStore.tags.length" class="f-chip-row">
          <button type="button" class="f-chip" :aria-pressed="selectedTag === ''" @click="selectedTag = ''">
            {{ pick("全部", "All") }}
          </button>
          <button
            v-for="tg in docsStore.tags"
            :key="tg.tag"
            type="button"
            class="f-chip"
            :aria-pressed="selectedTag === tg.tag"
            @click="selectedTag = selectedTag === tg.tag ? '' : tg.tag"
          >
            #{{ tg.tag }} ({{ tg.count }})
          </button>
        </div>
      </div>

      <FluentDataList
        :items="filteredDocs"
        :columns="docColumns"
        :aria-label="pick('文档数据列表', 'Documents data list')"
      >
        <template #cell-title="{ item }">
          <div class="f-doc-title">{{ item.title }}</div>
          <div class="f-doc-path f-truncate">{{ item.source_path || item.id }}</div>
        </template>
        <template #cell-format="{ item }">
          <FluentBadge tone="info" shape="rounded">{{ item.format }}</FluentBadge>
        </template>
        <template #cell-tags="{ item }">
          <div class="f-tag-list">
            <FluentBadge v-for="tg in item.tags || []" :key="tg" tone="neutral">{{ tg }}</FluentBadge>
            <span v-if="!(item.tags || []).length" class="f-muted">-</span>
          </div>
        </template>
        <template #cell-created_at="{ item }">
          <span class="f-num f-muted">{{ formatDateTime(item.created_at) }}</span>
        </template>
        <template #cell-actions="{ item }">
          <div class="f-row-actions">
            <FluentButton size="sm" appearance="primary" @click="openDissect(item)">
              {{ pick("剖析", "Dissect") }}
            </FluentButton>
            <FluentButton size="sm" appearance="subtle" @click="openDocLogs(item)">
              {{ pick("日志", "Logs") }}
            </FluentButton>
            <FluentButton size="sm" appearance="subtle" @click="openEdit(item)">
              {{ pick("编辑", "Edit") }}
            </FluentButton>
            <FluentButton size="sm" appearance="subtle" @click="deleteDocAction.run(item)">
              {{ pick("删除", "Delete") }}
            </FluentButton>
          </div>
        </template>
        <template #empty>
          <FluentEmptyState
            :title="pick('暂无文档', 'No documents yet')"
            :description="pick('上传 PDF、财报、Markdown 或网页链接，即可自动建立知识库并剖析本体。', 'Upload files or URLs to build your knowledge base.')"
          >
            <template #action>
              <FluentButton appearance="primary" @click="ingestOpen = true">
                + {{ pick("添加首篇文档", "Add First Document") }}
              </FluentButton>
            </template>
          </FluentEmptyState>
        </template>
      </FluentDataList>
    </section>

    <section v-else-if="activeTab === 'drive'" class="f-docs-section">
      <DriveSyncPanel @dissect="openDissect" @logs="openDriveLogs" />
    </section>

    <section v-else-if="activeTab === 'diff'" class="f-docs-section">
      <OntologyDiffPanel :documents="docsStore.items" />
    </section>

    <section v-else class="f-docs-section">
      <DocumentRunsList :runs="recentRuns" @inspect="openRunLogs" />
    </section>

    <DocumentIngestDrawer v-model:open="ingestOpen" @ingested="refreshAll" />
    <DocumentDissectDrawer
      v-model:open="dissectOpen"
      :document-id="dissectTarget?.id ?? null"
      :document-title="dissectTarget?.title ?? ''"
    />
    <DocumentEditDrawer v-model:open="editOpen" :document="editTarget" @saved="refreshAll" />
    <DocumentLogsDrawer
      v-model:open="logsOpen"
      :document-id="logsTarget.docId"
      :run-id="logsTarget.runId"
      :title="logsTarget.title"
    />
  </div>
</template>

<style scoped>
.f-docs-view, .f-docs-section { display: flex; flex-direction: column; gap: var(--space-l); }
.f-docs-toolbar { display: flex; align-items: center; justify-content: space-between; gap: var(--space-m); flex-wrap: wrap; }
.f-docs-search { max-width: 340px; }
.f-doc-title { font-weight: var(--font-weight-semibold); }
.f-doc-path, .f-muted { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); }
.f-tag-list { display: flex; gap: 4px; flex-wrap: wrap; }
.f-row-actions { display: inline-flex; align-items: center; gap: 2px; }
</style>
