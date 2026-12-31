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
import { getLinkMLArtifactKindLabel } from "@/utils/linkmlDetect";

const emit = defineEmits<{
  (e: "dissect", target: { id: string; title: string }): void;
  (e: "logs", target: { docId?: string; runId?: string; title: string }): void;
  (e: "openLinkmlImport", target?: { docId?: string; title?: string; watchId?: string }): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();
const driveStore = useDriveStore();

const configDrawerOpen = ref(false);
const selectedIds = ref<string[]>([]);

const ACTIONABLE_STATUSES = new Set(["pending_new", "pending_updated", "failed"]);

function isLinkMLArtifactItem(item: DriveSyncItem): boolean {
  return item.file_role === "linkml_artifact" || item.sync_status === "linkml_artifact";
}

function isLinkMLCompletedItem(item: DriveSyncItem): boolean {
  return item.sync_status === "linkml_completed" || Boolean(item.linkml_artifact_detected);
}

function isPendingAgentHandoff(item: DriveSyncItem): boolean {
  return Boolean(
    item.extracted_summary?.handed_off_to_agent ||
      item.extracted_summary?.ontology_status === "pending_agent",
  );
}

function isOntologyIngested(item: DriveSyncItem): boolean {
  return (
    item.sync_status === "processed" &&
    Boolean(item.document_id) &&
    !isPendingAgentHandoff(item)
  );
}

/**
 * 仅允许原文档中「待处理 / 失败」且未检测到 LinkML 产物的条目被勾选并触发 LLM 处理。
 */
function isItemSelectableForProcess(item: DriveSyncItem): boolean {
  if (isLinkMLArtifactItem(item)) return false;
  if (isLinkMLCompletedItem(item)) return false;
  return ACTIONABLE_STATUSES.has(item.sync_status);
}

const visibleActionableItems = computed(() =>
  driveStore.items.filter((it) => isItemSelectableForProcess(it)),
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
    !driveStore.isAnyActionBusy &&
    (selectedActionableIds.value.length > 0 || visiblePendingTotal.value > 0),
);

const processButtonLabel = computed(() => {
  if (selectedActionableIds.value.length > 0) {
    return pick(
      `批量处理所选 (${selectedActionableIds.value.length})`,
      `Process Selected (${selectedActionableIds.value.length})`,
    );
  }
  if (visiblePendingTotal.value > 0) {
    return pick(
      `批量处理待处理 (${visiblePendingTotal.value})`,
      `Process Pending (${visiblePendingTotal.value})`,
    );
  }
  return pick("批量处理待处理", "Process Pending");
});

const filterChips = computed(() => {
  const c = driveStore.counts;
  const sourceTotal =
    c.pending_new +
    c.pending_updated +
    c.queued +
    c.processing +
    c.linkml_completed +
    c.processed +
    c.failed +
    c.ignored +
    c.missing_remote;
  const inProgressCount = c.queued + c.processing;
  return [
    { id: "all", label: pick("全部原文档", "All Sources"), count: sourceTotal },
    { id: "pending", label: pick("待处理", "Pending"), count: c.pending_total },
    { id: "in_progress", label: pick("队列与处理中", "Queued / Processing"), count: inProgressCount },
    { id: "linkml_completed", label: pick("已完成(LinkML)", "Completed (LinkML)"), count: c.linkml_completed },
    { id: "processed", label: pick("已入库", "Ingested"), count: c.processed },
    { id: "linkml_artifact", label: pick("处理后的文件(LinkML)", "LinkML Artifacts"), count: c.linkml_artifacts },
    { id: "failed", label: pick("失败", "Failed"), count: c.failed },
    { id: "ignored", label: pick("已忽略", "Ignored"), count: c.ignored },
    { id: "missing_remote", label: pick("云端已移除", "Removed"), count: c.missing_remote },
  ];
});

const columns = computed<DataListColumn[]>(() => [
  { key: "file", label: pick("云端文件与路径", "Drive File & Path"), width: "minmax(230px, 2fr)" },
  { key: "status", label: pick("状态与产物", "Status & Artifacts"), width: "minmax(180px, 1.3fr)" },
  { key: "ontology", label: pick("本体结果", "Ontology Output"), width: "minmax(160px, 1.15fr)" },
  { key: "meta", label: pick("大小 / 变更时间", "Size / Modified"), width: "136px" },
  { key: "actions", label: pick("操作", "Actions"), width: "228px", align: "right", nowrap: true },
]);

function artifactKindBadgeText(item: DriveSyncItem): string {
  const kindLabel = getLinkMLArtifactKindLabel(item.linkml_artifact_kind, pick);
  return pick(`处理后的文件 · ${kindLabel}`, `Processed Artifact · ${kindLabel}`);
}

function statusBadge(item: DriveSyncItem): { tone: BadgeTone; label: string } {
  if (isLinkMLArtifactItem(item)) {
    return { tone: "neutral", label: artifactKindBadgeText(item) };
  }
  if (item.sync_status === "linkml_completed") {
    return {
      tone: "brand",
      label: pick("已完成 · 已检测到 LinkML 产物", "Completed · LinkML Detected"),
    };
  }
  switch (item.sync_status) {
    case "pending_new":
      return { tone: "warning", label: pick("待处理 · 新发现", "Pending · New") };
    case "pending_updated":
      return { tone: "info", label: pick("待处理 · 云端已更新", "Pending · Updated") };
    case "queued":
      return { tone: "brand", label: pick("队列等待中", "Queued") };
    case "processing":
      return { tone: "brand", label: pick("正在处理...", "Processing...") };
    case "processed":
      return { tone: "success", label: pick("已入库", "Ingested") };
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
  if (stage === "dissecting_ontology") return pick("正在切块向量化与剖析本体", "Dissecting ontology");
  return stage;
}

function formatBytes(bytes: number, isWorkspaceDoc: boolean): string {
  if (isWorkspaceDoc && !bytes) return "Google Docs";
  if (!bytes || bytes < 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function toggleRowSelect(item: DriveSyncItem, checked: boolean) {
  if (!isItemSelectableForProcess(item)) return;
  if (checked) {
    if (!selectedIds.value.includes(item.id)) {
      selectedIds.value = [...selectedIds.value, item.id];
    }
  } else {
    selectedIds.value = selectedIds.value.filter((id) => id !== item.id);
  }
}

function toggleSelectAllActionable(checked: boolean) {
  if (checked) {
    selectedIds.value = visibleActionableItems.value.map((it) => it.id);
  } else {
    selectedIds.value = [];
  }
}

function isRowActionDisabled(item: DriveSyncItem): boolean {
  return driveStore.isJobRunning || driveStore.isAnyActionBusy || driveStore.isRowBusy(item.id);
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
  toast.success(
    pick("已升级完整 Google Drive 权限，正在重新扫描...", "Full Drive scope granted, rescanning..."),
  );
  if (driveStore.watches.length) {
    await scanAction.run();
  }
});

const scanAction = useAsyncAction(async () => {
  if (!driveStore.watches.length) {
    configDrawerOpen.value = true;
    return;
  }
  // 默认不强制覆盖 auto_process，遵循目录配置策略
  const res = await driveStore.scanNow();
  if (res.errors.length) {
    toast.error(res.errors.map((e) => `${e.watch_name}: ${e.error}`).join("; "));
    return;
  }
  if (res.total_discovered === 0 && authStore.isSignedIn && authStore.driveScopeMode !== "drive") {
    toast.warning(
      pick(
        "发现 0 篇文档：当前授权范围仅为 drive.file，无法读取在云盘手动放入的文件。请点击「授权完整 Drive」后重新扫描。",
        "0 files found: current drive.file scope cannot see manually added files in Google Drive.",
      ),
    );
    return;
  }
  toast.success(
    pick(
      `扫描完成：共发现 ${res.total_discovered} 项（待处理新文档 ${res.pending_new} · 已更新 ${res.pending_updated} · 已移除 ${res.missing_remote}）`,
      `Scanned ${res.total_discovered} items (${res.pending_new} new, ${res.pending_updated} updated, ${res.missing_remote} removed)`,
    ),
  );
});

const startProcessAction = useAsyncAction(async () => {
  const ids = selectedActionableIds.value.length ? [...selectedActionableIds.value] : undefined;
  const retryFailed = ids
    ? visibleActionableItems.value.some((it) => ids.includes(it.id) && it.sync_status === "failed")
    : false;
  await driveStore.startProcessing({
    itemIds: ids,
    retryFailed,
  });
  // 仅在请求成功发起后清空勾选，避免失败时丢失选择
  selectedIds.value = [];
});

const retryFailedAction = useAsyncAction(async () => {
  await driveStore.startProcessing({ retryFailed: true });
  selectedIds.value = [];
});

const processSingleAction = useAsyncAction(async (item: DriveSyncItem) => {
  if (isLinkMLArtifactItem(item) || isLinkMLCompletedItem(item)) return;
  if (item.sync_status === "processed") {
    const confirmed = window.confirm(
      pick(
        `文档「${item.name}」已入库，确认重新执行解析与本体抽取吗？`,
        `'${item.name}' is already ingested. Reprocess it?`,
      ),
    );
    if (!confirmed) return;
  }
  await driveStore.withRowBusy(item.id, async () => {
    await driveStore.startProcessing({
      itemIds: [item.id],
      retryFailed: item.sync_status === "failed",
    });
    selectedIds.value = selectedIds.value.filter((id) => id !== item.id);
  });
});

const importLinkMLForItemAction = useAsyncAction(async (item: DriveSyncItem) => {
  const docId = item.document_id || undefined;
  const targetWatchId = item.watch_id || driveStore.activeWatchId || undefined;
  await driveStore.withRowBusy(item.id, async () => {
    // 若已关联文档 ID，则尝试直接通过后端导入该条目的 LinkML 产物，失败则引导至手动导入抽屉
    if (docId && targetWatchId) {
      try {
        const res = await driveStore.withActionLock(() =>
          driveApi.importDriveLinkML({
            watch_id: targetWatchId,
            doc_ids: [docId],
            force_reimport: false,
          }),
        );
        if (res && res.imported_count > 0) {
          toast.success(
            pick(
              `已导入「${item.name}」对应的 LinkML 结果`,
              `Imported LinkML result for '${item.name}'.`,
            ),
          );
          await Promise.all([
            driveStore.fetchStatus(),
            driveStore.fetchItems(),
            driveStore.refreshLinkedStores(),
          ]);
          return;
        }
        if (res && res.failed_count > 0) {
          const firstErr = res.results.find((r) => r.error)?.error || "";
          toast.warning(
            pick(
              `自动导入「${item.name}」失败${firstErr ? `：${firstErr}` : ""}，请手动核对并导入`,
              `Auto-import failed for '${item.name}'${firstErr ? `: ${firstErr}` : ""}; opening manual import.`,
            ),
          );
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        toast.warning(
          pick(
            `未能自动导入「${item.name}」：${msg}，已为您打开手动导入`,
            `Could not auto-import '${item.name}': ${msg}`,
          ),
        );
      }
    }
    emit("openLinkmlImport", {
      docId,
      title: item.name,
      watchId: targetWatchId,
    });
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
  if (isLinkMLArtifactItem(item)) return;
  await driveStore.withRowBusy(item.id, async () => {
    await driveApi.ignoreItem(item.id);
    selectedIds.value = selectedIds.value.filter((id) => id !== item.id);
    await Promise.all([driveStore.fetchStatus(), driveStore.fetchItems()]);
    toast.info(pick(`已忽略「${item.name}」`, `Ignored '${item.name}'`));
  });
});

const unignoreAction = useAsyncAction(async (item: DriveSyncItem) => {
  if (isLinkMLArtifactItem(item)) return;
  await driveStore.withRowBusy(item.id, async () => {
    await driveApi.unignoreItem(item.id);
    await Promise.all([driveStore.fetchStatus(), driveStore.fetchItems()]);
    toast.success(pick(`已恢复「${item.name}」为待处理`, `Restored '${item.name}'`));
  });
});

const retractAction = useAsyncAction(async (item: DriveSyncItem) => {
  await driveStore.withRowBusy(item.id, async () => {
    await driveApi.retractItem(item.id, true);
    await Promise.all([
      driveStore.fetchStatus(),
      driveStore.fetchItems(),
      driveStore.refreshLinkedStores(),
    ]);
    toast.success(
      pick(
        `已回收「${item.name}」关联的知识库文档与本体数据`,
        `Retracted '${item.name}' document and ontology facts`,
      ),
    );
  });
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

function handleVisibilityChange() {
  if (document.visibilityState === "visible" && driveStore.pollingViewActive) {
    void driveStore.fetchStatus();
    void driveStore.fetchItems();
  }
}

onMounted(() => {
  driveStore.setPollingViewActive(true);
  document.addEventListener("visibilitychange", handleVisibilityChange);
  refreshAllAction.run();
});

onBeforeUnmount(() => {
  if (searchDebounce) clearTimeout(searchDebounce);
  document.removeEventListener("visibilitychange", handleVisibilityChange);
  driveStore.setPollingViewActive(false);
});
</script>

<template>
  <div class="f-drive-panel">
    <!-- 单行简洁工具条：目录选择 | 操作按钮 -->
    <div class="f-drive-bar">
      <div class="f-drive-bar-left">
        <select
          v-if="driveStore.watches.length"
          id="drive-watch-filter"
          v-model="driveStore.activeWatchId"
          class="f-select f-watch-select"
          :aria-label="pick('选择 Google Drive 同步目录', 'Select Google Drive watched folder')"
        >
          <option value="">
            {{ pick(`全部同步目录 (${driveStore.watches.length})`, `All Sync Folders (${driveStore.watches.length})`) }}
          </option>
          <option v-for="w in driveStore.watches" :key="w.id" :value="w.id">
            {{ w.name }}
          </option>
        </select>

        <FluentButton
          id="btn-open-drive-config"
          type="button"
          appearance="secondary"
          @click="configDrawerOpen = true"
        >
          {{ pick("配置同步目录", "Configure Folders") }}
        </FluentButton>
      </div>

      <div class="f-drive-bar-actions">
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
          :disabled="!driveStore.watches.length || driveStore.actionBusy"
          @click="handleScan"
        >
          {{ pick("扫描变更", "Scan Changes") }}
        </FluentButton>
        <FluentButton
          v-if="driveStore.counts.failed > 0 && !driveStore.isJobRunning"
          id="btn-drive-retry"
          type="button"
          appearance="secondary"
          :loading="driveStore.startingJob"
          :disabled="driveStore.isAnyActionBusy"
          @click="handleRetryFailed"
        >
          {{ pick(`重试失败 (${driveStore.counts.failed})`, `Retry Failed (${driveStore.counts.failed})`) }}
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

    <!-- 批量处理实时进度条 -->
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
                `正在处理云端文档 (${driveStore.activeJob.completed_items}/${driveStore.activeJob.total_items})`,
                `Processing Drive documents (${driveStore.activeJob.completed_items}/${driveStore.activeJob.total_items})`,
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

    <!-- 未配置目录时的空状态 -->
    <FluentEmptyState
      v-if="!driveStore.watches.length"
      :title="pick('尚未绑定 Google Drive 同步目录', 'No Google Drive Sync Folder Configured')"
      :description="pick('绑定 Google Drive 目录链接、目录 ID 或本地镜像目录后，系统将自动区分原文档与 LinkML 处理产物，并支持按需扫描与批量处理。', 'Connect a Google Drive folder URL, Folder ID, or local mirror to discover source documents and LinkML artifacts.')"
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
      <!-- 统一状态筛选 Chips 与搜索 -->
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
              :disabled="driveStore.isJobRunning || driveStore.isAnyActionBusy"
              @change="toggleSelectAllActionable(($event.target as HTMLInputElement).checked)"
            />
            <span>{{ pick("全选可处理项", "Select actionable") }}</span>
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

      <!-- 同步文档列表 -->
      <FluentDataList
        :items="driveStore.items"
        :columns="columns"
        row-key="id"
        :aria-label="pick('Google Drive 同步文档列表', 'Google Drive sync items list')"
      >
        <template #cell-file="{ item }">
          <div class="f-file-lead">
            <input
              v-if="isItemSelectableForProcess(item)"
              type="checkbox"
              class="f-row-checkbox"
              :checked="selectedIds.includes(item.id)"
              :disabled="isRowActionDisabled(item)"
              :aria-label="pick(`选择 ${item.name}`, `Select ${item.name}`)"
              @change="toggleRowSelect(item, ($event.target as HTMLInputElement).checked)"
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
                <FluentBadge v-if="item.detected_format && !isLinkMLArtifactItem(item)" tone="neutral" shape="rounded">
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

            <span v-if="isLinkMLArtifactItem(item)" class="f-muted-note">
              {{ pick("不可作为待处理文件处理", "Cannot be processed as source") }}
            </span>

            <template v-else-if="isLinkMLCompletedItem(item)">
              <FluentBadge
                v-if="item.sync_status !== 'linkml_completed' && !isOntologyIngested(item)"
                tone="brand"
                shape="rounded"
              >
                {{ pick("已完成 · 已检测到 LinkML 产物", "Completed · LinkML Detected") }}
              </FluentBadge>
              <div
                v-if="(item.linkml_artifact_files || []).length"
                class="f-artifact-list"
              >
                <code
                  v-for="af in item.linkml_artifact_files"
                  :key="af"
                  class="f-artifact-chip"
                >
                  {{ af }}
                </code>
              </div>
            </template>

            <span v-if="item.current_stage" class="f-stage-hint">
              {{ stageLabel(item.current_stage) }}
            </span>
            <span v-else-if="item.last_error" class="f-error-hint">
              {{ item.last_error }}
            </span>
          </div>
        </template>

        <template #cell-ontology="{ item }">
          <span v-if="isLinkMLArtifactItem(item)" class="f-muted">
            {{ pick("处理后的 LinkML 文件", "Processed LinkML file") }}
          </span>
          <div v-else-if="isOntologyIngested(item) && item.extracted_summary" class="f-ont-summary">
            <div class="f-ont-counts">
              {{ item.extracted_summary.entities ?? 0 }} {{ pick("实体", "entities") }} ·
              {{ item.extracted_summary.links ?? 0 }} {{ pick("关系", "links") }} ·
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
          <span v-else-if="isLinkMLCompletedItem(item)" class="f-muted">
            {{ pick("已由外部助手生成，等待导入本体库", "Generated externally; ready to import") }}
          </span>
          <span v-else-if="item.sync_status === 'pending_new'" class="f-muted">
            {{ pick("等待入库与本体剖析", "Ready for ingestion & dissection") }}
          </span>
          <span v-else-if="item.sync_status === 'pending_updated'" class="f-muted">
            {{ pick("云端内容已修改，重新处理后更新本体", "Modified on Drive; reprocess to update") }}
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
            <!-- 需求一：LinkML 产物文件仅允许在 Drive 查看 / 用于手动导入 -->
            <template v-if="isLinkMLArtifactItem(item)">
              <a
                v-if="item.web_view_link"
                :href="item.web_view_link"
                target="_blank"
                rel="noopener noreferrer"
                class="f-btn f-btn--subtle f-btn--sm"
              >
                {{ pick("在 Drive 查看", "Open Drive") }}
              </a>
              <FluentButton
                size="sm"
                appearance="secondary"
                :disabled="driveStore.isAnyActionBusy"
                @click="
                  emit('openLinkmlImport', {
                    title: item.name,
                    watchId: item.watch_id || driveStore.activeWatchId || undefined,
                  })
                "
              >
                {{ pick("用于手动导入", "Manual Import") }}
              </FluentButton>
            </template>

            <!-- 需求二：已检测到 LinkML 产物的原文档禁止再触发 LLM 处理，主操作收敛为导入结果或查看剖析 -->
            <template v-else-if="isLinkMLCompletedItem(item)">
              <FluentButton
                v-if="isOntologyIngested(item) && item.document_id"
                size="sm"
                appearance="primary"
                @click="emit('dissect', { id: item.document_id, title: item.name })"
              >
                {{ pick("查看剖析", "View Dissection") }}
              </FluentButton>
              <FluentButton
                v-else
                size="sm"
                appearance="primary"
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="driveStore.isAnyActionBusy || driveStore.isRowBusy(item.id)"
                @click="importLinkMLForItemAction.run(item)"
              >
                {{ pick("导入 LinkML 结果", "Import LinkML") }}
              </FluentButton>
              <a
                v-if="item.web_view_link"
                :href="item.web_view_link"
                target="_blank"
                rel="noopener noreferrer"
                class="f-btn f-btn--subtle f-btn--sm"
              >
                {{ pick("在 Drive 查看", "Open Drive") }}
              </a>
            </template>

            <!-- 待处理原文档 -->
            <template v-else-if="item.sync_status === 'pending_new' || item.sync_status === 'pending_updated'">
              <FluentButton
                size="sm"
                appearance="primary"
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="isRowActionDisabled(item)"
                @click="processSingle(item)"
              >
                {{ item.sync_status === "pending_updated" ? pick("重新处理", "Reprocess") : pick("处理", "Process") }}
              </FluentButton>
              <FluentButton
                v-if="item.document_id"
                size="sm"
                appearance="subtle"
                @click="emit('dissect', { id: item.document_id, title: item.name })"
              >
                {{ pick("查看剖析", "Dissect") }}
              </FluentButton>
              <FluentButton
                size="sm"
                appearance="subtle"
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="isRowActionDisabled(item)"
                @click="ignoreAction.run(item)"
              >
                {{ pick("忽略", "Ignore") }}
              </FluentButton>
            </template>

            <!-- 已入库原文档 -->
            <template v-else-if="item.sync_status === 'processed' && item.document_id">
              <FluentButton
                size="sm"
                appearance="primary"
                @click="emit('dissect', { id: item.document_id, title: item.name })"
              >
                {{ pick("查看剖析", "Dissect") }}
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
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="isRowActionDisabled(item)"
                @click="processSingle(item)"
              >
                {{ pick("重跑", "Reprocess") }}
              </FluentButton>
            </template>

            <!-- 失败项 -->
            <template v-else-if="item.sync_status === 'failed'">
              <FluentButton
                size="sm"
                appearance="primary"
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="isRowActionDisabled(item)"
                @click="processSingle(item)"
              >
                {{ pick("重试", "Retry") }}
              </FluentButton>
              <FluentButton
                size="sm"
                appearance="subtle"
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="isRowActionDisabled(item)"
                @click="ignoreAction.run(item)"
              >
                {{ pick("忽略", "Ignore") }}
              </FluentButton>
            </template>

            <!-- 云端已移除 -->
            <template v-else-if="item.sync_status === 'missing_remote'">
              <FluentButton
                size="sm"
                :appearance="item.document_id ? 'primary' : 'subtle'"
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="isRowActionDisabled(item)"
                @click="retractAction.run(item)"
              >
                {{ item.document_id ? pick("回收本体", "Retract Ontology") : pick("清理记录", "Clear") }}
              </FluentButton>
            </template>

            <!-- 已忽略 -->
            <template v-else-if="item.sync_status === 'ignored'">
              <FluentButton
                size="sm"
                appearance="secondary"
                :loading="driveStore.isRowBusy(item.id)"
                :disabled="isRowActionDisabled(item)"
                @click="unignoreAction.run(item)"
              >
                {{ pick("恢复待处理", "Restore") }}
              </FluentButton>
            </template>
          </div>
        </template>

        <template #empty>
          <FluentEmptyState
            :title="pick('当前筛选条件下暂无文件', 'No Drive items match this filter')"
            :description="pick('将文档放入 Google Drive 同步目录后，点击「扫描变更」即可发现待处理文档与 LinkML 处理产物。', 'Drop files into your Google Drive folder and click Scan Changes to discover them.')"
          >
            <template #action>
              <FluentButton type="button" appearance="primary" @click="handleScan">
                {{ pick("立即扫描变更", "Scan Changes Now") }}
              </FluentButton>
            </template>
          </FluentEmptyState>
        </template>
      </FluentDataList>
    </template>

    <!-- 可折叠离线助手交接工具条（减少与上方表格的视觉重叠） -->
    <AgentQueuePanel
      :watch-id="driveStore.activeWatchId || undefined"
      @dissect="emit('dissect', $event)"
      @imported="handleAgentImported"
      @open-linkml-import="emit('openLinkmlImport', $event)"
    />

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
.f-drive-bar-actions {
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
  width: 240px;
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

.f-muted-note {
  font-size: 11px;
  color: var(--color-neutral-foreground-3);
}

.f-artifact-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 2px;
}

.f-artifact-chip {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-3);
  color: var(--color-neutral-foreground-2);
  word-break: break-all;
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
  gap: 4px;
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
