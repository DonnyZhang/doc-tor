<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { driveApi } from "@/api/modules/drive";
import AgentQueuePanel from "@/components/documents/AgentQueuePanel.vue";
import DriveWatchConfigDrawer from "@/components/documents/DriveWatchConfigDrawer.vue";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDriveStore } from "@/stores/drive";
import type { DriveSyncItem } from "@/types/api";
import { formatDateTime } from "@/utils/format";

const emit = defineEmits<{
  (e: "dissect", target: { id: string; title: string }): void;
  (e: "logs", target: { docId?: string; runId?: string; title: string }): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();
const driveStore = useDriveStore();

const configDrawerOpen = ref(false);
const selectedIds = ref<string[]>([]);

const ACTIONABLE_STATUSES = new Set(["pending_new", "pending_updated", "failed"]);

const visibleActionableItems = computed(() =>
  driveStore.items.filter((it) => ACTIONABLE_STATUSES.has(it.sync_status)),
);

const allVisibleActionableSelected = computed(
  () =>
    visibleActionableItems.value.length > 0 &&
    visibleActionableItems.value.every((it) => selectedIds.value.includes(it.id)),
);

const selectedActionableIds = computed(() => {
  const valid = new Set(visibleActionableItems.value.map((it) => it.id));
  return selectedIds.value.filter((id) => valid.has(id));
});

const visiblePendingTotal = computed(() => driveStore.counts.pending_total);

const canStartAutoProcess = computed(
  () =>
    !driveStore.isJobRunning &&
    (selectedActionableIds.value.length > 0 || visiblePendingTotal.value > 0),
);

const processButtonLabel = computed(() => {
  if (selectedActionableIds.value.length > 0) {
    return pick(
      `启动自动处理 (${selectedActionableIds.value.length})`,
      `Auto-Process Selected (${selectedActionableIds.value.length})`,
    );
  }
  if (visiblePendingTotal.value > 0) {
    return pick(
      `启动自动处理 (${visiblePendingTotal.value})`,
      `Auto-Process Pending (${visiblePendingTotal.value})`,
    );
  }
  return pick("启动自动处理", "Start Auto-Processing");
});

const filterChips = computed(() => {
  const c = driveStore.counts;
  const base = [
    { id: "all", label: pick("全部", "All"), count: c.total },
    { id: "pending", label: pick("待处理", "Pending"), count: c.pending_total },
    { id: "pending_new", label: pick("新发现", "New"), count: c.pending_new },
    { id: "pending_updated", label: pick("云端已更新", "Updated"), count: c.pending_updated },
    { id: "processed", label: pick("已处理", "Processed"), count: c.processed },
  ];
  if (c.failed > 0 || driveStore.statusFilter === "failed") {
    base.push({ id: "failed", label: pick("失败", "Failed"), count: c.failed });
  }
  if (c.missing_remote > 0 || driveStore.statusFilter === "missing_remote") {
    base.push({ id: "missing_remote", label: pick("云端已移除", "Removed"), count: c.missing_remote });
  }
  if (c.ignored > 0 || driveStore.statusFilter === "ignored") {
    base.push({ id: "ignored", label: pick("已忽略", "Ignored"), count: c.ignored });
  }
  return base;
});

const columns = computed<DataListColumn[]>(() => [
  { key: "file", label: pick("云端文档与路径", "Drive File & Path"), width: "minmax(220px, 1.9fr)" },
  { key: "status", label: pick("同步状态", "Sync Status"), width: "minmax(150px, 1.05fr)" },
  { key: "ontology", label: pick("动态本体产出", "Ontology Output"), width: "minmax(180px, 1.35fr)" },
  { key: "meta", label: pick("大小 / 变更时间", "Size / Modified"), width: "138px" },
  { key: "actions", label: pick("操作", "Actions"), width: "228px", align: "right", nowrap: true },
]);

function statusBadge(item: DriveSyncItem): { tone: BadgeTone; label: string } {
  switch (item.sync_status) {
    case "pending_new":
      return { tone: "warning", label: pick("新发现 · 未处理", "New · Unprocessed") };
    case "pending_updated":
      return { tone: "info", label: pick("云端已更新 · 待重处理", "Updated · Pending") };
    case "queued":
      return { tone: "brand", label: pick("队列等待中", "Queued") };
    case "processing":
      return { tone: "brand", label: pick("自动处理中...", "Processing...") };
    case "processed":
      return { tone: "success", label: pick("已处理", "Processed") };
    case "failed":
      return { tone: "danger", label: pick("处理失败", "Failed") };
    case "missing_remote":
      return { tone: "danger", label: pick("云端已移除", "Removed on Drive") };
    case "ignored":
      return { tone: "neutral", label: pick("已忽略", "Ignored") };
    default:
      return { tone: "neutral", label: item.sync_status };
  }
}

function stageLabel(stage: string): string {
  if (stage === "downloading") return pick("正在拉取云端文档", "Downloading file");
  if (stage === "dissecting_ontology") return pick("正在向量化与剖析本体", "Dissecting ontology");
  return stage;
}

function formatBytes(bytes: number, isWorkspaceDoc: boolean): string {
  if (isWorkspaceDoc && !bytes) return "Google Docs";
  if (!bytes || bytes < 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function toggleRowSelect(itemId: string, checked: boolean) {
  if (checked) {
    if (!selectedIds.value.includes(itemId)) {
      selectedIds.value = [...selectedIds.value, itemId];
    }
  } else {
    selectedIds.value = selectedIds.value.filter((id) => id !== itemId);
  }
}

function toggleSelectAllActionable(checked: boolean) {
  if (checked) {
    selectedIds.value = visibleActionableItems.value.map((it) => it.id);
  } else {
    selectedIds.value = [];
  }
}

const needsFullDriveScope = computed(
  () =>
    authStore.isSignedIn &&
    (!authStore.hasValidDriveToken || authStore.driveScopeMode !== "drive"),
);

const upgradeScopeAndScanAction = useAsyncAction(async () => {
  const ok = await authStore.reconnectDrive("drive");
  if (!ok) {
    if (authStore.authError) toast.error(authStore.authError);
    return;
  }
  toast.success(pick("已升级完整 Google Drive 权限，正在重新扫描...", "Full Drive scope granted, rescanning..."));
  if (driveStore.watches.length) {
    await scanAction.run();
  }
});

const scanAction = useAsyncAction(async () => {
  if (!driveStore.watches.length) {
    configDrawerOpen.value = true;
    return;
  }
  const res = await driveStore.scanNow();
  if (res.errors.length) {
    toast.error(res.errors.map((e) => `${e.watch_name}: ${e.error}`).join("; "));
    return;
  }
  if (res.total_discovered === 0 && authStore.isSignedIn && authStore.driveScopeMode !== "drive") {
    toast.warning(
      pick(
        "发现 0 篇文档：当前授权为 drive.file（仅可见本应用上传的文件），无法读取您在云盘手动放入的文件。请点击「授权完整 Drive」后重扫。",
        "0 files found: current drive.file scope cannot see files manually added in Google Drive. Click 'Grant Full Drive' to rescan.",
      ),
    );
    return;
  }
  toast.success(
    pick(
      `扫描完成：发现 ${res.total_discovered} 篇云端文档（新文档 ${res.pending_new} · 已更新 ${res.pending_updated} · 已移除 ${res.missing_remote}）`,
      `Scanned ${res.total_discovered} files (${res.pending_new} new, ${res.pending_updated} updated, ${res.missing_remote} removed)`,
    ),
  );
});

const startProcessAction = useAsyncAction(async () => {
  const ids = selectedActionableIds.value.length ? [...selectedActionableIds.value] : undefined;
  selectedIds.value = [];
  await driveStore.startProcessing({
    itemIds: ids,
    retryFailed: Boolean(ids?.length),
  });
});

const retryFailedAction = useAsyncAction(async () => {
  selectedIds.value = [];
  await driveStore.startProcessing({ retryFailed: true });
});

const processSingleAction = useAsyncAction(async (item: DriveSyncItem) => {
  await driveStore.startProcessing({
    itemIds: [item.id],
    retryFailed: item.sync_status === "failed",
  });
});

const cancelJobAction = useAsyncAction(async () => {
  await driveStore.cancelActiveJob();
});

const refreshViewAction = useAsyncAction(async () => {
  await Promise.all([driveStore.fetchStatus(), driveStore.fetchItems()]);
});

const refreshAllAction = useAsyncAction(async () => {
  await driveStore.refreshAll();
});

const fetchItemsAction = useAsyncAction(async () => {
  await driveStore.fetchItems();
});

function handleScan() {
  return scanAction.run();
}

function handleStartProcess() {
  return startProcessAction.run();
}

function handleRetryFailed() {
  return retryFailedAction.run();
}

function processSingle(item: DriveSyncItem) {
  return processSingleAction.run(item);
}

function handleCancelJob() {
  return cancelJobAction.run();
}

const ignoreAction = useAsyncAction(async (item: DriveSyncItem) => {
  await driveApi.ignoreItem(item.id);
  selectedIds.value = selectedIds.value.filter((id) => id !== item.id);
  await Promise.all([driveStore.fetchStatus(), driveStore.fetchItems()]);
  toast.info(pick(`已忽略「${item.name}」`, `Ignored '${item.name}'`));
});

const unignoreAction = useAsyncAction(async (item: DriveSyncItem) => {
  await driveApi.unignoreItem(item.id);
  await Promise.all([driveStore.fetchStatus(), driveStore.fetchItems()]);
  toast.success(pick(`已恢复「${item.name}」为待处理`, `Restored '${item.name}'`));
});

const retractAction = useAsyncAction(async (item: DriveSyncItem) => {
  await driveApi.retractItem(item.id, true);
  await Promise.all([
    driveStore.fetchStatus(),
    driveStore.fetchItems(),
    driveStore.refreshLinkedStores(),
  ]);
  toast.success(
    pick(
      `已回收「${item.name}」关联的知识库文档与动态本体事实`,
      `Retracted '${item.name}' document and ontology facts`,
    ),
  );
});

watch(
  () => [driveStore.activeWatchId, driveStore.statusFilter],
  () => {
    selectedIds.value = [];
    refreshViewAction.run();
  },
);

let searchDebounce: ReturnType<typeof setTimeout> | null = null;
watch(
  () => driveStore.searchQuery,
  () => {
    if (searchDebounce) clearTimeout(searchDebounce);
    searchDebounce = setTimeout(() => {
      fetchItemsAction.run();
    }, 180);
  },
);

const refreshOnAgentImportAction = useAsyncAction(
  async () => {
    await Promise.all([
      driveStore.refreshLinkedStores(),
      driveStore.fetchStatus(),
      driveStore.fetchItems(),
    ]);
  },
  { silentError: true },
);

function handleAgentImported() {
  void refreshOnAgentImportAction.run();
}

onMounted(() => {
  refreshAllAction.run();
});

onBeforeUnmount(() => {
  if (searchDebounce) clearTimeout(searchDebounce);
  if (!driveStore.isJobRunning) {
    driveStore.stopPolling();
  }
});
</script>

<template>
  <div class="f-drive-panel">
    <!-- Offline Agent Manifest Queue & LinkML Return Panel -->
    <AgentQueuePanel
      :watch-id="driveStore.activeWatchId || undefined"
      @dissect="emit('dissect', $event)"
      @imported="handleAgentImported"
    />

    <!-- Top Tonal Sync Control Strip -->
    <div class="f-drive-bar">
      <div class="f-drive-bar-left">
        <select
          v-if="driveStore.watches.length"
          id="drive-watch-filter"
          v-model="driveStore.activeWatchId"
          class="f-select f-watch-select"
          :aria-label="pick('选择 Google Drive 监控目录', 'Select Google Drive watched folder')"
        >
          <option value="">
            {{ pick(`全部同步目录 (${driveStore.watches.length})`, `All Sync Folders (${driveStore.watches.length})`) }}
          </option>
          <option v-for="w in driveStore.watches" :key="w.id" :value="w.id">
            {{ w.name }}
          </option>
        </select>

        <div class="f-drive-kpis">
          <FluentBadge v-if="driveStore.counts.pending_new > 0" tone="warning">
            {{ pick(`新文档 ${driveStore.counts.pending_new}`, `${driveStore.counts.pending_new} new`) }}
          </FluentBadge>
          <FluentBadge v-if="driveStore.counts.pending_updated > 0" tone="info">
            {{ pick(`待更新 ${driveStore.counts.pending_updated}`, `${driveStore.counts.pending_updated} updated`) }}
          </FluentBadge>
          <FluentBadge tone="success">
            {{ pick(`已处理 ${driveStore.counts.processed}`, `${driveStore.counts.processed} processed`) }}
          </FluentBadge>
          <FluentBadge v-if="driveStore.counts.missing_remote > 0" tone="danger">
            {{ pick(`云端已移除 ${driveStore.counts.missing_remote}`, `${driveStore.counts.missing_remote} removed`) }}
          </FluentBadge>
        </div>
      </div>

      <div class="f-drive-bar-actions">
        <FluentButton
          id="btn-open-drive-config"
          type="button"
          appearance="secondary"
          @click="configDrawerOpen = true"
        >
          {{ pick("配置同步目录", "Configure Folders") }}
        </FluentButton>
        <FluentButton
          v-if="needsFullDriveScope"
          id="btn-drive-upgrade-scope"
          type="button"
          appearance="secondary"
          :loading="upgradeScopeAndScanAction.loading.value"
          @click="upgradeScopeAndScanAction.run()"
        >
          {{
            authStore.hasValidDriveToken
              ? pick("授权完整 Drive", "Grant Full Drive")
              : pick("重新授权 Drive", "Reconnect Drive")
          }}
        </FluentButton>
        <FluentButton
          id="btn-drive-scan"
          type="button"
          appearance="secondary"
          :loading="driveStore.scanning"
          :disabled="!driveStore.watches.length"
          @click="handleScan"
        >
          {{ pick("扫描云端变更", "Scan Drive") }}
        </FluentButton>
        <FluentButton
          v-if="driveStore.counts.failed > 0 && !driveStore.isJobRunning"
          id="btn-drive-retry"
          type="button"
          appearance="secondary"
          :loading="driveStore.startingJob"
          @click="handleRetryFailed"
        >
          {{ pick(`重试失败项 (${driveStore.counts.failed})`, `Retry Failed (${driveStore.counts.failed})`) }}
        </FluentButton>
        <FluentButton
          id="btn-drive-process"
          type="button"
          appearance="primary"
          :loading="driveStore.startingJob"
          :disabled="!canStartAutoProcess"
          @click="handleStartProcess"
        >
          {{ processButtonLabel }}
        </FluentButton>
      </div>
    </div>

    <!-- Live Batch Auto-Processing Progress Strip (Native <progress> + polite live status) -->
    <div
      v-if="driveStore.activeJob"
      class="f-job-strip"
      role="status"
      aria-live="polite"
    >
      <div class="f-job-head">
        <div class="f-job-title">
          <span class="f-stream-dot" aria-hidden="true" />
          <strong>
            {{
              pick(
                `正在自动处理云端文档 (${driveStore.activeJob.completed_items}/${driveStore.activeJob.total_items})`,
                `Auto-processing Drive documents (${driveStore.activeJob.completed_items}/${driveStore.activeJob.total_items})`,
              )
            }}
          </strong>
          <span v-if="driveStore.activeJob.current_item_name" class="f-job-current">
            {{ driveStore.activeJob.current_item_name }}
            <template v-if="driveStore.activeJob.current_stage">
              · {{ stageLabel(driveStore.activeJob.current_stage) }}
            </template>
          </span>
        </div>
        <div class="f-job-right">
          <span class="f-num f-muted">
            Rev #{{ driveStore.activeJob.ontology_revision_before }} → #{{ driveStore.activeJob.ontology_revision_after }}
          </span>
          <FluentButton
            id="btn-drive-cancel-job"
            type="button"
            size="sm"
            appearance="secondary"
            :loading="cancelJobAction.loading.value"
            @click="handleCancelJob"
          >
            {{ pick("停止", "Stop") }}
          </FluentButton>
        </div>
      </div>
      <progress
        class="f-drive-progress"
        :max="Math.max(driveStore.activeJob.total_items, 1)"
        :value="driveStore.activeJob.completed_items + driveStore.activeJob.failed_items"
        :aria-label="pick('Google Drive 批量处理进度', 'Google Drive batch processing progress')"
      />
    </div>

    <!-- Empty State when no Drive watched folder is configured yet -->
    <FluentEmptyState
      v-if="!driveStore.watches.length"
      :title="pick('尚未绑定 Google Drive 同步目录', 'No Google Drive Sync Folder Configured')"
      :description="pick('绑定 Google Drive 目录链接、Folder ID 或本地云盘同步目录后，系统会自动发现未处理的新文档与版本变更，支持一键或定时剖析入库。', 'Connect a Google Drive folder URL, Folder ID, or synced directory to discover new unprocessed documents and launch automated ontology extraction.')"
    >
      <template #action>
        <FluentButton
          id="btn-empty-open-drive-config"
          type="button"
          appearance="primary"
          @click="configDrawerOpen = true"
        >
          + {{ pick("配置 Google Drive 同步目录", "Configure Google Drive Folder") }}
        </FluentButton>
      </template>
    </FluentEmptyState>

    <template v-else>
      <!-- Status Filter Chips & Search Bar -->
      <div class="f-drive-toolbar">
        <div class="f-chip-row">
          <button
            v-for="chip in filterChips"
            :key="chip.id"
            type="button"
            class="f-chip"
            :data-status-chip="chip.id"
            :aria-pressed="driveStore.statusFilter === chip.id"
            @click="driveStore.statusFilter = chip.id"
          >
            {{ chip.label }} ({{ chip.count }})
          </button>
        </div>

        <div class="f-drive-toolbar-right">
          <label
            v-if="visibleActionableItems.length"
            class="f-select-all"
            for="drive-select-all-pending"
          >
            <input
              id="drive-select-all-pending"
              type="checkbox"
              :checked="allVisibleActionableSelected"
              @change="toggleSelectAllActionable(($event.target as HTMLInputElement).checked)"
            />
            <span>{{ pick("全选待处理", "Select pending") }}</span>
          </label>
          <input
            id="drive-item-search"
            v-model="driveStore.searchQuery"
            type="search"
            class="f-input f-drive-search"
            :placeholder="pick('按文件名或子目录路径筛选...', 'Filter by file name or subfolder...')"
          />
        </div>
      </div>

      <!-- Discovered Drive Documents Fluent Data List -->
      <FluentDataList
        :items="driveStore.items"
        :columns="columns"
        row-key="id"
        :aria-label="pick('Google Drive 同步文档收件箱', 'Google Drive sync inbox list')"
      >
        <template #cell-file="{ item }">
          <div class="f-file-lead">
            <input
              v-if="ACTIONABLE_STATUSES.has(item.sync_status)"
              type="checkbox"
              class="f-row-checkbox"
              :checked="selectedIds.includes(item.id)"
              :aria-label="pick(`选择 ${item.name}`, `Select ${item.name}`)"
              @change="toggleRowSelect(item.id, ($event.target as HTMLInputElement).checked)"
            />
            <div class="f-file-info">
              <div class="f-file-title-row">
                <a
                  v-if="item.web_view_link"
                  :href="item.web_view_link"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="f-file-name"
                >
                  {{ item.name }}
                </a>
                <span v-else class="f-file-name">{{ item.name }}</span>
                <FluentBadge v-if="item.detected_format" tone="neutral" shape="rounded">
                  {{ item.detected_format }}
                </FluentBadge>
              </div>
              <div class="f-file-path">
                <span>{{ item.rel_path }}</span>
                <span v-if="!driveStore.activeWatchId && item.watch_name" class="f-watch-tag">
                  · {{ item.watch_name }}
                </span>
              </div>
              <div v-if="(item.subfolder_tags || []).length" class="f-subfolder-tags">
                <span v-for="tg in item.subfolder_tags" :key="tg" class="f-subtag">#{{ tg }}</span>
              </div>
            </div>
          </div>
        </template>

        <template #cell-status="{ item }">
          <div class="f-status-stack">
            <FluentBadge :tone="statusBadge(item).tone">
              {{ statusBadge(item).label }}
            </FluentBadge>
            <span v-if="item.current_stage" class="f-stage-hint">
              {{ stageLabel(item.current_stage) }}
            </span>
            <span v-else-if="item.last_error" class="f-error-hint">
              {{ item.last_error }}
            </span>
          </div>
        </template>

        <template #cell-ontology="{ item }">
          <div v-if="item.document_id && item.extracted_summary" class="f-ont-summary">
            <div class="f-ont-counts">
              {{ item.extracted_summary.entities ?? 0 }} {{ pick("实体", "entities") }} ·
              {{ item.extracted_summary.links ?? 0 }} {{ pick("边", "links") }} ·
              {{ item.extracted_summary.constraints ?? 0 }} {{ pick("约束", "constraints") }}
            </div>
            <div v-if="(item.extracted_summary.domains || []).length" class="f-domain-tags">
              <FluentBadge
                v-for="dom in item.extracted_summary.domains"
                :key="dom"
                tone="brand"
                shape="rounded"
              >
                {{ dom }}
              </FluentBadge>
            </div>
          </div>
          <span v-else-if="item.sync_status === 'pending_new'" class="f-muted">
            {{ pick("等待入库与动态本体剖析", "Ready for ingestion & dissection") }}
          </span>
          <span v-else-if="item.sync_status === 'pending_updated'" class="f-muted">
            {{ pick("云端内容已修改，重跑后原地演进本体", "Modified on Drive; re-process to evolve facts") }}
          </span>
          <span v-else class="f-muted">-</span>
        </template>

        <template #cell-meta="{ item }">
          <div class="f-meta-stack">
            <span class="f-num">{{ formatBytes(item.size_bytes, item.is_google_workspace_doc) }}</span>
            <span class="f-muted">
              {{ formatDateTime(item.remote_modified_at || item.updated_at) }}
            </span>
          </div>
        </template>

        <template #cell-actions="{ item }">
          <div class="f-row-actions">
            <template v-if="item.sync_status === 'pending_new' || item.sync_status === 'pending_updated'">
              <FluentButton
                size="sm"
                appearance="primary"
                :disabled="driveStore.isJobRunning"
                @click="processSingle(item)"
              >
                {{ item.sync_status === "pending_updated" ? pick("重跑", "Reprocess") : pick("处理", "Process") }}
              </FluentButton>
              <FluentButton
                v-if="item.document_id"
                size="sm"
                appearance="subtle"
                @click="emit('dissect', { id: item.document_id, title: item.name })"
              >
                {{ pick("剖析", "Dissect") }}
              </FluentButton>
              <FluentButton size="sm" appearance="subtle" @click="ignoreAction.run(item)">
                {{ pick("忽略", "Ignore") }}
              </FluentButton>
            </template>

            <template v-else-if="item.sync_status === 'processed' && item.document_id">
              <FluentButton
                size="sm"
                appearance="primary"
                @click="emit('dissect', { id: item.document_id, title: item.name })"
              >
                {{ pick("剖析", "Dissect") }}
              </FluentButton>
              <FluentButton
                size="sm"
                appearance="subtle"
                @click="emit('logs', { docId: item.document_id, runId: item.last_run_id || undefined, title: item.name })"
              >
                {{ pick("日志", "Logs") }}
              </FluentButton>
              <FluentButton
                size="sm"
                appearance="subtle"
                :disabled="driveStore.isJobRunning"
                @click="processSingle(item)"
              >
                {{ pick("重跑", "Reprocess") }}
              </FluentButton>
            </template>

            <template v-else-if="item.sync_status === 'failed'">
              <FluentButton
                size="sm"
                appearance="primary"
                :disabled="driveStore.isJobRunning"
                @click="processSingle(item)"
              >
                {{ pick("重试", "Retry") }}
              </FluentButton>
              <FluentButton size="sm" appearance="subtle" @click="ignoreAction.run(item)">
                {{ pick("忽略", "Ignore") }}
              </FluentButton>
            </template>

            <template v-else-if="item.sync_status === 'missing_remote'">
              <FluentButton
                size="sm"
                :appearance="item.document_id ? 'primary' : 'subtle'"
                @click="retractAction.run(item)"
              >
                {{ item.document_id ? pick("回收本体", "Retract Ontology") : pick("清理记录", "Clear") }}
              </FluentButton>
            </template>

            <template v-else-if="item.sync_status === 'ignored'">
              <FluentButton size="sm" appearance="secondary" @click="unignoreAction.run(item)">
                {{ pick("恢复待处理", "Restore") }}
              </FluentButton>
            </template>
          </div>
        </template>

        <template #empty>
          <FluentEmptyState
            :title="pick('当前筛选条件下暂无云端文档', 'No Drive documents match this filter')"
            :description="pick('往 Google Drive 同步目录放入新文档后，点击「扫描云端变更」即可在此查看未处理新文档。', 'Drop new files into your Google Drive folder and click Scan Drive to discover them.')"
          >
            <template #action>
              <FluentButton type="button" appearance="primary" @click="handleScan">
                {{ pick("立即扫描云端变更", "Scan Drive Now") }}
              </FluentButton>
            </template>
          </FluentEmptyState>
        </template>
      </FluentDataList>
    </template>

    <DriveWatchConfigDrawer v-model:open="configDrawerOpen" />
  </div>
</template>

<style scoped>
.f-drive-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
  accent-color: var(--color-brand-background);
}

.f-drive-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}

.f-drive-bar-left,
.f-drive-bar-actions,
.f-drive-kpis {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-watch-select {
  width: auto;
  min-width: 210px;
  max-width: 300px;
}

.f-job-strip {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}

.f-job-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-job-title,
.f-job-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-job-current {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}

/* Modern Web Guidance custom <progress> styling (separate WebKit & Firefox pseudo rules) */
.f-drive-progress {
  --progress-bar-radius: 999px;
  appearance: none;
  border: 0 solid;
  overflow: clip;
  width: 100%;
  height: 8px;
  border-radius: var(--progress-bar-radius);
  background: var(--color-neutral-background-4);
}

.f-drive-progress::-webkit-progress-bar {
  background: transparent;
}

.f-drive-progress::-webkit-progress-value {
  background: var(--color-brand-background);
  border-radius: var(--progress-bar-radius);
  transition: inline-size 0.25s ease;
}

.f-drive-progress::-moz-progress-bar {
  background: var(--color-brand-background);
  border-radius: var(--progress-bar-radius);
  transition: inline-size 0.25s ease;
}

.f-drive-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-drive-toolbar-right {
  display: flex;
  align-items: center;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-select-all {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
  white-space: nowrap;
}

.f-drive-search {
  width: 250px;
  max-width: 100%;
}

.f-file-lead {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}

.f-row-checkbox {
  margin-top: 3px;
  flex-shrink: 0;
  cursor: pointer;
}

.f-file-info {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.f-file-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-file-name {
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  word-break: break-word;
}

.f-file-path,
.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  word-break: break-word;
}

.f-subfolder-tags,
.f-domain-tags {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  margin-top: 2px;
}

.f-subtag {
  font-size: 11px;
  color: var(--color-neutral-foreground-3);
}

.f-status-stack,
.f-ont-summary,
.f-meta-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}

.f-ont-counts {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
  color: var(--color-neutral-foreground-1);
}

.f-stage-hint {
  font-size: var(--font-size-200);
  color: var(--color-brand-foreground-1);
}

.f-error-hint {
  font-size: var(--font-size-200);
  color: var(--color-status-danger-fg);
  word-break: break-word;
}

.f-row-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
}

@media (max-width: 640px) {
  .f-watch-select,
  .f-drive-search {
    width: 100%;
    max-width: none;
  }
}
</style>
