<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { documentsApi } from "@/api/modules/documents";
import DocumentDissectDrawer from "@/components/documents/DocumentDissectDrawer.vue";
import DocumentEditDrawer from "@/components/documents/DocumentEditDrawer.vue";
import DocumentIngestDrawer from "@/components/documents/DocumentIngestDrawer.vue";
import DocumentLogsDrawer from "@/components/documents/DocumentLogsDrawer.vue";
import DocumentRunsList from "@/components/documents/DocumentRunsList.vue";
import DriveSyncPanel from "@/components/documents/DriveSyncPanel.vue";
import LinkMLImportDrawer from "@/components/documents/LinkMLImportDrawer.vue";
import OntologyDiffPanel from "@/components/documents/OntologyDiffPanel.vue";
import ShareCaptureBanner from "@/components/documents/ShareCaptureBanner.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useShareIngest } from "@/composables/useShareIngest";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDocumentsStore } from "@/stores/documents";
import { useDriveStore } from "@/stores/drive";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import type { DocumentItem, ProcessingRunSummary } from "@/types/api";
import { formatDateTime, getDocTags } from "@/utils/format";
import { isInsideLinkMLDir, isTaskListFile } from "@/utils/linkmlDetect";

const route = useRoute(); const router = useRouter();
const { pick } = useI18n(); const toast = useToast();
const authStore = useAuthStore();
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
const linkmlDrawerOpen = ref(false);
const linkmlDrawerTab = ref<"import" | "protocol">("import");
const linkmlDocId = ref("");
const linkmlDocTitle = ref("");
const linkmlWatchId = ref("");
const deletingDocId = ref<string | null>(null);

const visibleSourceDocs = computed(() =>
  docsStore.items.filter((doc) => {
    const src = doc.source_path ?? "";
    if (isTaskListFile(src) || isTaskListFile(doc.title)) return false;
    if (isInsideLinkMLDir(src)) return false;
    return true;
  }),
);

const tabs = computed<PivotTab[]>(() => [
  { id: "list", label: pick("文档列表", "Documents"), count: visibleSourceDocs.value.length },
  { id: "drive", label: pick("Drive 同步", "Drive Sync"), count: driveStore.pendingCount || undefined },
  { id: "diff", label: pick("跨期对比", "Cross-Period Diff") },
  { id: "runs", label: pick("处理日志", "Processing Logs"), count: recentRuns.value.length || undefined },
]);

const pendingDriveDocsCount = computed(
  () => visibleSourceDocs.value.filter((d) => Boolean(d.metadata?.pending_drive_queue)).length,
);

const filteredDocs = computed(() => {
  const q = filterQuery.value.trim().toLowerCase();
  const targetTag = selectedTag.value.trim().toLowerCase();
  return visibleSourceDocs.value.filter((doc) => {
    const docTags = getDocTags(doc);
    if (targetTag && !docTags.some((t) => t.toLowerCase() === targetTag)) return false;
    if (!q) return true;
    return (
      doc.title.toLowerCase().includes(q) ||
      doc.format.toLowerCase().includes(q) ||
      (doc.source_path ?? "").toLowerCase().includes(q) ||
      docTags.some((t) => t.toLowerCase().includes(q))
    );
  });
});

const docColumns = computed<DataListColumn[]>(() => [
  { key: "title", label: pick("文档标题与来源", "Title & Source"), width: "minmax(220px, 2fr)" },
  { key: "format", label: pick("格式", "Format"), width: "78px", nowrap: true },
  { key: "tags", label: pick("标签", "Tags"), width: "minmax(110px, 0.9fr)" },
  { key: "created_at", label: pick("摄取时间", "Ingested"), width: "140px", nowrap: true },
  { key: "actions", label: pick("操作", "Actions"), width: "268px", align: "right", nowrap: true },
]);

const loadRunsAction = useAsyncAction(async () => { recentRuns.value = await documentsApi.getRecentRuns(50); });

const deleteDocAction = useAsyncAction(async (doc: DocumentItem) => {
  if (deletingDocId.value) return;
  if (!window.confirm(pick(`确认删除文档「${doc.title}」？`, `Delete '${doc.title}'?`))) return;
  deletingDocId.value = doc.id;
  try {
    const trashDrive = Boolean(doc.metadata?.drive_file_id) && authStore.hasValidDriveToken
      && window.confirm(pick("是否同时将该文件移至 Google Drive 回收站？", "Also move original file to Google Drive Trash?"));
    const res = await documentsApi.remove(doc.id, trashDrive);
    toast.success(
      res?.drive_trashed
        ? pick(`已删除「${doc.title}」并移至 Drive 回收站`, `Deleted '${doc.title}' & trashed in Drive.`)
        : pick(`已删除「${doc.title}」`, `Deleted '${doc.title}'`),
    );
    await refreshAll();
  } finally {
    deletingDocId.value = null;
  }
});

async function refreshAll() {
  await Promise.all([
    docsStore.fetchAll(),
    driveStore.fetchStatus(),
    driveStore.fetchWatches(),
    driveStore.fetchItems(),
    ontologyStore.fetchAll(),
    wikiStore.fetchAll(),
  ]);
}

async function handleShareIngested() {
  activeTab.value = "list";
  await docsStore.fetchAll();
  void Promise.all([
    driveStore.fetchStatus(),
    driveStore.fetchWatches(),
    driveStore.fetchItems(),
    ontologyStore.fetchAll(),
    wikiStore.fetchAll(),
  ]);
}

function openLinkMLImport(target?: {
  docId?: string;
  title?: string;
  watchId?: string;
  tab?: "import" | "protocol";
}) {
  linkmlDrawerTab.value = target?.tab ?? "import";
  linkmlDocId.value = target?.docId ?? "";
  linkmlDocTitle.value = target?.title ?? "";
  linkmlWatchId.value = target?.watchId ?? driveStore.activeWatchId ?? "";
  linkmlDrawerOpen.value = true;
}

function openDissect(doc: { id: string; title: string }) { dissectTarget.value = { id: doc.id, title: doc.title }; dissectOpen.value = true; }
function openEdit(doc: DocumentItem) { editTarget.value = doc; editOpen.value = true; }
function openDocLogs(doc: DocumentItem) { logsTarget.value = { docId: doc.id, title: `${doc.title} · ${pick("处理日志", "Logs")}` }; logsOpen.value = true; }
function openDriveLogs(target: { docId?: string; runId?: string; title: string }) {
  logsTarget.value = { docId: target.docId, runId: target.runId, title: `${target.title} · ${pick("处理日志", "Logs")}` };
  logsOpen.value = true;
}
function openRunLogs(run: ProcessingRunSummary) {
  const runId = run.id || run.run_id;
  const runTitle = (typeof run.summary?.title === "string" && run.summary.title.trim()) || run.document_title || run.source_label || runId || "-";
  logsTarget.value = { runId, title: `${runTitle} · ${pick("流水线日志", "Run Detail")}` };
  logsOpen.value = true;
}

async function openDocFromRouteQuery(docParam: unknown) {
  const docId = typeof docParam === "string" ? docParam.trim() : "";
  if (!docId) return;
  activeTab.value = "list";
  let match = docsStore.items.find((d) => d.id === docId);
  if (!match) {
    await docsStore.fetchAll();
    match = docsStore.items.find((d) => d.id === docId);
  }
  openDissect(match ? { id: match.id, title: match.title } : { id: docId, title: docId });
  const nextQuery = { ...route.query };
  delete nextQuery.doc;
  router.replace({ query: nextQuery });
}

watch(activeTab, (tab) => {
  if (tab === "runs") loadRunsAction.run();
  const currentQueryTab = typeof route.query.tab === "string" ? route.query.tab : "list";
  if (currentQueryTab !== tab) {
    const nextQuery = { ...route.query };
    if (tab === "list") {
      delete nextQuery.tab;
    } else {
      nextQuery.tab = tab;
    }
    router.replace({ query: nextQuery });
  }
}, { immediate: true });
watch(() => route.query.tab, (qTab) => {
  const nextTab = typeof qTab === "string" && VALID_TABS.has(qTab) ? qTab : "list";
  if (activeTab.value !== nextTab) {
    activeTab.value = nextTab;
  }
});
watch(() => route.query.doc, (qDoc) => { if (qDoc) openDocFromRouteQuery(qDoc); });

const { shareState, pushingToDrive, consumeShareQuery, retryShare, dismissShare, pushPendingToDrive } = useShareIngest(handleShareIngested);
function triggerShareConsume() {
  if (route.query.share_url || route.query.share_text) activeTab.value = "list";
  void consumeShareQuery();
}
watch(() => [route.query.share_url, route.query.share_text], triggerShareConsume);
onMounted(() => {
  void docsStore.fetchAll();
  void driveStore.fetchStatus();
  if (route.query.doc) openDocFromRouteQuery(route.query.doc);
  triggerShareConsume();
});
</script>

<template>
  <div class="f-docs-view">
    <div class="f-page-head">
      <div>
        <h1 class="f-page-title">{{ pick("文档源", "Sources") }}</h1>
        <p class="f-page-subtitle">
          {{ visibleSourceDocs.length }} {{ pick("篇已入库", "ingested") }}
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
        <FluentButton appearance="primary" @click="ingestOpen = true">+ {{ pick("添加文档", "Add Document") }}</FluentButton>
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
          <button type="button" class="f-chip" :aria-pressed="selectedTag === ''" @click="selectedTag = ''">{{ pick("全部", "All") }}</button>
          <button
            v-for="tg in docsStore.tags"
            :key="tg.tag"
            type="button"
            class="f-chip"
            :title="`#${tg.tag} (${tg.count})`"
            :aria-pressed="selectedTag.toLowerCase() === tg.tag.toLowerCase()"
            @click="selectedTag = selectedTag.toLowerCase() === tg.tag.toLowerCase() ? '' : tg.tag"
          >
            <span class="f-truncate">#{{ tg.tag }}</span><span>({{ tg.count }})</span>
          </button>
        </div>
      </div>

      <ShareCaptureBanner
        :state="shareState"
        :pending-drive-docs-count="pendingDriveDocsCount"
        :pushing="pushingToDrive"
        @view-doc="openDissect"
        @retry="retryShare"
        @dismiss="dismissShare"
        @manual-paste="ingestOpen = true"
        @push-drive="pushPendingToDrive"
      />

      <FluentDataList :items="filteredDocs" :columns="docColumns" :aria-label="pick('文档数据列表', 'Documents data list')">
        <template #cell-title="{ item }">
          <div class="f-doc-title">
            <button type="button" class="f-doc-title-btn" @click="openDissect(item)">{{ item.title }}</button>
            <FluentBadge v-if="item.metadata?.drive_file_id" tone="success" shape="rounded">Drive</FluentBadge>
            <FluentBadge v-if="item.metadata?.pending_drive_queue" tone="warning" shape="rounded">{{ pick("待推 Drive", "Pending Drive") }}</FluentBadge>
            <FluentBadge v-if="item.metadata?.ontology_status === 'pending_agent'" tone="info" shape="rounded">{{ pick("待离线剖析", "Pending Agent") }}</FluentBadge>
          </div>
          <div class="f-doc-path f-truncate" :title="item.source_path || item.id">{{ item.source_path || item.id }}</div>
        </template>
        <template #cell-format="{ item }">
          <FluentBadge tone="info" shape="rounded">{{ item.format }}</FluentBadge>
        </template>
        <template #cell-tags="{ item }">
          <div class="f-tag-list">
            <FluentBadge v-for="tg in getDocTags(item)" :key="tg" tone="neutral">{{ tg }}</FluentBadge>
            <span v-if="!getDocTags(item).length" class="f-muted">-</span>
          </div>
        </template>
        <template #cell-created_at="{ item }">
          <span class="f-num f-muted">{{ formatDateTime(item.created_at) }}</span>
        </template>
        <template #cell-actions="{ item }">
          <div class="f-row-actions">
            <FluentButton size="sm" appearance="primary" @click="openDissect(item)">{{ pick("查看 / 剖析", "View") }}</FluentButton>
            <FluentButton size="sm" appearance="subtle" @click="openDocLogs(item)">{{ pick("日志", "Logs") }}</FluentButton>
            <FluentButton size="sm" appearance="subtle" @click="openEdit(item)">{{ pick("编辑", "Edit") }}</FluentButton>
            <FluentButton
              size="sm"
              appearance="subtle"
              :loading="deletingDocId === item.id"
              :disabled="Boolean(deletingDocId)"
              @click="deleteDocAction.run(item)"
            >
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
              <FluentButton appearance="primary" @click="ingestOpen = true">+ {{ pick("添加首篇文档", "Add First Document") }}</FluentButton>
            </template>
          </FluentEmptyState>
        </template>
      </FluentDataList>
    </section>

    <section v-else-if="activeTab === 'drive'" class="f-docs-section">
      <DriveSyncPanel
        @dissect="openDissect"
        @logs="openDriveLogs"
        @open-linkml-import="openLinkMLImport"
      />
    </section>

    <section v-else-if="activeTab === 'diff'" class="f-docs-section">
      <OntologyDiffPanel :documents="docsStore.items" />
    </section>

    <section v-else class="f-docs-section">
      <DocumentRunsList :runs="recentRuns" :loading="loadRunsAction.loading.value" @inspect="openRunLogs" />
    </section>

    <DocumentIngestDrawer
      v-model:open="ingestOpen"
      @ingested="refreshAll"
      @open-linkml-import="openLinkMLImport({ tab: 'import' })"
    />
    <LinkMLImportDrawer
      v-model:open="linkmlDrawerOpen"
      :initial-tab="linkmlDrawerTab"
      :initial-document-id="linkmlDocId"
      :initial-document-title="linkmlDocTitle"
      :watch-id="linkmlWatchId"
      @imported="refreshAll"
    />
    <DocumentDissectDrawer v-model:open="dissectOpen" :document-id="dissectTarget?.id ?? null" :document-title="dissectTarget?.title ?? ''" />
    <DocumentEditDrawer v-model:open="editOpen" :document="editTarget" @saved="refreshAll" />
    <DocumentLogsDrawer v-model:open="logsOpen" :document-id="logsTarget.docId" :run-id="logsTarget.runId" :title="logsTarget.title" />
  </div>
</template>

<style scoped>
.f-docs-view, .f-docs-section { display: flex; flex-direction: column; gap: var(--space-l); }
.f-docs-toolbar { display: flex; align-items: center; justify-content: space-between; gap: var(--space-m); flex-wrap: wrap; }
.f-docs-search { max-width: 340px; }
.f-doc-title { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-weight: var(--font-weight-semibold); min-width: 0; overflow-wrap: anywhere; }
.f-doc-title-btn { padding: 0; border: none; border-radius: var(--radius-small); background: transparent; color: var(--color-neutral-foreground-1); font: inherit; font-weight: var(--font-weight-semibold); text-align: left; cursor: pointer; min-width: 0; overflow-wrap: anywhere; }
.f-doc-title-btn:hover { color: var(--color-brand-foreground-link); text-decoration: underline; }
.f-doc-path, .f-muted { font-size: var(--font-size-200); color: var(--color-neutral-foreground-3); }
.f-doc-path { min-width: 0; max-width: 100%; }
.f-tag-list { display: flex; gap: 4px; flex-wrap: wrap; }
.f-row-actions { display: inline-flex; align-items: center; gap: 2px; flex-wrap: wrap; }
@media (max-width: 640px) {
  .f-doc-path { white-space: normal; overflow-wrap: anywhere; word-break: break-word; min-width: 0; max-width: 100%; }
}
</style>
