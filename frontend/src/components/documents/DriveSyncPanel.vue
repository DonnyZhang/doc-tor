<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { driveApi } from "@/api/modules/drive";
import AgentQueuePanel from "@/components/documents/AgentQueuePanel.vue";
import DriveWatchConfigDrawer from "@/components/documents/DriveWatchConfigDrawer.vue";
import LinkMLPreviewDrawer from "@/components/documents/LinkMLPreviewDrawer.vue";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDriveStore } from "@/stores/drive";
import type { DriveSyncItem, LinkMLArtifactRef } from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { isInsideLinkMLDir, isTaskListFile } from "@/utils/linkmlDetect";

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
const reconcilingBound = ref(false);
const previewOpen = ref(false);
const previewItem = ref<DriveSyncItem | null>(null);
const previewArtifact = ref<LinkMLArtifactRef | null>(null);
const downloadingArtifactKey = ref("");

const ACTIONABLE_STATUSES = new Set(["pending_new", "pending_updated", "failed"]);

function isLinkMLArtifactItem(item: DriveSyncItem): boolean {
  return item.file_role === "linkml_artifact" || item.sync_status === "linkml_artifact";
}

function isHiddenSourceItem(item: DriveSyncItem): boolean {
  if (isLinkMLArtifactItem(item)) return true;
  if (isTaskListFile(item.rel_path) || isTaskListFile(item.name)) return true;
  if (isInsideLinkMLDir(item.rel_path)) return true;
  return false;
}

function getItemArtifacts(item: DriveSyncItem): LinkMLArtifactRef[] {
  if (Array.isArray(item.linkml_artifacts) && item.linkml_artifacts.length > 0) {
    return item.linkml_artifacts;
  }
  const files = item.linkml_artifact_files ?? [];
  const ids = item.linkml_artifact_remote_ids ?? [];
  return files
    .map((relPath, idx) => {
      const cleaned = (relPath || "").trim();
      if (!cleaned) return null;
      const parts = cleaned.replace(/\\/g, "/").split("/").filter(Boolean);
      const name = parts[parts.length - 1] ?? cleaned;
      const lower = name.toLowerCase();
      const kind = lower.includes("schema")
        ? "schema"
        : lower.includes("data")
          ? "data"
          : "yaml";
      return {
        remote_file_id: ids[idx] ?? "",
        name,
        rel_path: cleaned,
        kind,
      } satisfies LinkMLArtifactRef;
    })
    .filter((entry): entry is LinkMLArtifactRef => entry !== null);
}

function getArtifactRefKey(art: LinkMLArtifactRef): string {
  return (art.remote_file_id || art.rel_path || art.name || "").trim();
}

function artifactShortKind(art: LinkMLArtifactRef): string {
  const k = (art.kind || "").toLowerCase();
  if (k === "schema" || k === "linkml_schema") return "Schema";
  if (k === "data" || k === "linkml_data") return pick("数据", "Data");
  if (k === "linkml_bundle") return pick("复合包", "Bundle");
  return "";
}

function openArtifactPreview(item: DriveSyncItem, art: LinkMLArtifactRef) {
  previewItem.value = item;
  previewArtifact.value = art;
  previewOpen.value = true;
}

async function downloadArtifact(item: DriveSyncItem, art: LinkMLArtifactRef) {
  const refKey = getArtifactRefKey(art);
  if (!refKey) return;
  const busyKey = `${item.id}:${refKey}`;
  if (downloadingArtifactKey.value === busyKey) return;
  downloadingArtifactKey.value = busyKey;
  try {
    await driveApi.downloadDriveItemArtifact(item.id, refKey, art.name);
    toast.success(pick(`已开始下载「${art.name}」`, `Downloading '${art.name}'`));
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    toast.error(pick(`下载失败：${msg}`, `Download failed: ${msg}`));
  } finally {
    downloadingArtifactKey.value = "";
  }
}

function isLinkMLCompletedItem(item: DriveSyncItem): boolean {
  return (
    item.sync_status === "linkml_completed" ||
    Boolean(item.linkml_artifact_detected) ||
    getItemArtifacts(item).length > 0
  );
}

function isProcessedComplete(item: DriveSyncItem): boolean {
  return (
    item.sync_status === "processed" ||
    item.sync_status === "linkml_completed" ||
    item.is_processed_complete === true
  );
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

function hasCompletedTaskWithoutArtifact(item: DriveSyncItem): boolean {
  return (
    item.task_list_status === "completed" &&
    getItemArtifacts(item).length === 0 &&
    !isOntologyIngested(item)
  );
}

function canImportItemLinkML(item: DriveSyncItem | null): boolean {
  if (!item) return false;
  return !isOntologyIngested(item) && getItemArtifacts(item).length > 0;
}

/**
 * 仅允许原文档中「待处理 / 失败」且未完成处理的条目被勾选并触发 LLM 处理。
 */
function isItemSelectableForProcess(item: DriveSyncItem): boolean {
  if (isHiddenSourceItem(item)) return false;
  if (isProcessedComplete(item) || isLinkMLCompletedItem(item)) return false;
  if (item.task_list_status === "completed") return false;
  return ACTIONABLE_STATUSES.has(item.sync_status);
}

const visibleItems = computed(() =>
  driveStore.items.filter((it) => !isHiddenSourceItem(it)),
);

const visibleActionableItems = computed(() =>
  visibleItems.value.filter((it) => isItemSelectableForProcess(it)),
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
    { id: "linkml_completed", label: pick("已处理 (LinkML)", "Processed (LinkML)"), count: c.linkml_completed },
    { id: "processed", label: pick("已入库", "Ingested"), count: c.processed },
    { id: "failed", label: pick("失败", "Failed"), count: c.failed },
    { id: "ignored", label: pick("已忽略", "Ignored"), count: c.ignored },
    { id: "missing_remote", label: pick("云端已移除", "Removed"), count: c.missing_remote },
  ];
});

const columns = computed<DataListColumn[]>(() => [
  { key: "file", label: pick("云端文件与路径", "Drive File & Path"), width: "minmax(220px, 1.8fr)" },
  { key: "status", label: pick("状态与 LinkML 产物", "Status & LinkML Artifacts"), width: "minmax(220px, 1.55fr)" },
  { key: "ontology", label: pick("本体结果", "Ontology Output"), width: "minmax(150px, 1.05fr)" },
  { key: "meta", label: pick("大小 / 变更时间", "Size / Modified"), width: "132px" },
  { key: "actions", label: pick("操作", "Actions"), width: "212px", align: "right", nowrap: true },
]);

function statusBadge(item: DriveSyncItem): { tone: BadgeTone; label: string; title?: string } {
  if (isProcessedComplete(item)) {
    return { tone: "success", label: pick("已处理", "Processed") };
  }
  if (item.task_list_status === "completed") {
    return { tone: "success", label: pick("已处理", "Processed") };
  }
  if (item.task_list_status === "failed") {
    return {
      tone: "danger",
      label: pick("task-list 失败", "Task Failed"),
      title: item.task_list_error || undefined,
    };
  }
  if (item.task_list_status === "in_progress") {
    const pct =
      typeof item.task_list_progress === "number"
        ? ` ${Math.round(item.task_list_progress)}%`
        : "";
    return {
      tone: "brand",
      label: pick(`处理中${pct}`, `In Progress${pct}`),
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

const boundFolderLabel = computed(
  () =>
    authStore.storageProfile?.driveFolderName ||
    authStore.storageProfile?.driveFolderId ||
    "",
);

const showUnconfiguredEmpty = computed(
  () =>
    !driveStore.watches.length &&
    authStore.authReady &&
    !authStore.isDriveStorageBound,
);

const showBoundRestoreCard = computed(
  () => !driveStore.watches.length && authStore.isDriveStorageBound,
);

const showAuthLoadingHint = computed(
  () => !driveStore.watches.length && !authStore.authReady && !authStore.isDriveStorageBound,
);

const upgradeScopeAndScanAction = useAsyncAction(async () => {
  const ok = await authStore.reconnectDrive("drive");
  if (!ok) {
    if (authStore.authError) toast.error(authStore.authError);
    return;
  }
  toast.success(
    pick("已授权完整 Google Drive 权限，正在同步目录...", "Full Drive scope granted, syncing folder..."),
  );
  if (!driveStore.watches.length && authStore.isDriveStorageBound) {
    await reconcileBoundWatch();
  }
  if (driveStore.watches.length) {
    await scanAction.run();
  }
});

async function reconcileBoundWatch(): Promise<void> {
  if (!authStore.authReady || !authStore.isDriveStorageActive) return;
  reconcilingBound.value = true;
  try {
    await driveStore.ensureBoundFolderWatch(authStore);
    await Promise.all([driveStore.fetchStatus(), driveStore.fetchItems()]);
  } finally {
    reconcilingBound.value = false;
  }
}

const scanAction = useAsyncAction(async () => {
  if (!driveStore.watches.length) {
    if (authStore.isDriveStorageBound) {
      if (!authStore.hasValidDriveToken) {
        const ok = await authStore.reconnectDrive("drive");
        if (!ok) {
          if (authStore.authError) toast.error(authStore.authError);
          return;
        }
      }
      await reconcileBoundWatch();
      if (!driveStore.watches.length) {
        toast.warning(
          pick(
            "正在等待已绑定目录恢复，请稍后重试或检查目录权限。",
            "Could not restore bound folder yet; please check folder permissions or retry.",
          ),
        );
        return;
      }
    } else {
      configDrawerOpen.value = true;
      return;
    }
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
  if (isHiddenSourceItem(item) || isLinkMLCompletedItem(item) || item.is_processed_complete) return;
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
          previewOpen.value = false;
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
    previewOpen.value = false;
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
  if (authStore.authReady && authStore.isDriveStorageActive && !driveStore.watches.length) {
    await reconcileBoundWatch();
  }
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
  if (isHiddenSourceItem(item)) return;
  await driveStore.withRowBusy(item.id, async () => {
    await driveApi.ignoreItem(item.id);
    selectedIds.value = selectedIds.value.filter((id) => id !== item.id);
    await Promise.all([driveStore.fetchStatus(), driveStore.fetchItems()]);
    toast.info(pick(`已忽略「${item.name}」`, `Ignored '${item.name}'`));
  });
});

const unignoreAction = useAsyncAction(async (item: DriveSyncItem) => {
  if (isHiddenSourceItem(item)) return;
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
  () => driveStore.statusFilter,
  (val) => {
    if (val === "linkml_artifact") {
      driveStore.statusFilter = "all";
    }
  },
  { immediate: true },
);

watch(
  () => [driveStore.activeWatchId, driveStore.statusFilter],
  () => {
    selectedIds.value = [];
    refreshViewAction.run();
  },
);

watch(
  () => [
    authStore.authReady,
    authStore.storageProfile?.driveFolderId ?? "",
    authStore.hasValidDriveToken,
  ] as const,
  ([ready, folderId]) => {
    if (ready && folderId && !driveStore.watches.length) {
      void reconcileBoundWatch();
    }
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
          :loading="driveStore.scanning || reconcilingBound"
          :disabled="(!driveStore.watches.length && !authStore.isDriveStorageBound) || driveStore.actionBusy"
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

    <!-- 正在等待登录态/云盘配置恢复 -->
    <div v-if="showAuthLoadingHint" class="f-bound-restore-card" role="status" aria-live="polite">
      <span class="f-stream-dot" aria-hidden="true" />
      <span>{{ pick("正在加载 Google Drive 同步配置...", "Loading Google Drive sync configuration...") }}</span>
    </div>

    <!-- 已绑定 Firestore 目录，等待后端 watch 恢复或令牌续期 -->
    <div v-else-if="showBoundRestoreCard" class="f-bound-restore-card">
      <div class="f-bound-restore-main">
        <div class="f-bound-restore-title">
          <strong>{{ boundFolderLabel }}</strong>
          <FluentBadge :tone="authStore.hasValidDriveToken ? 'info' : 'warning'">
            {{
              authStore.hasValidDriveToken
                ? pick("已绑定 · 正在同步", "Bound · Restoring")
                : pick("已绑定 · 需重新授权", "Bound · Token Expired")
            }}
          </FluentBadge>
        </div>
        <p class="f-muted f-bound-restore-desc">
          <template v-if="!authStore.hasValidDriveToken">
            {{
              pick(
                "已记住您绑定的 Google Drive 同步目录，无需重新配置。请点击「重新授权 Drive」以恢复扫描与文件预览。",
                "Your bound Google Drive folder is remembered. Click Reconnect Drive to resume scanning and previews.",
              )
            }}
          </template>
          <template v-else>
            {{
              pick(
                "已记住您的同步目录，正在自动恢复服务端监控配置...",
                "Your sync folder is remembered. Restoring server watch configuration...",
              )
            }}
          </template>
        </p>
      </div>
      <div class="f-bound-restore-actions">
        <FluentButton
          v-if="!authStore.hasValidDriveToken"
          type="button"
          appearance="primary"
          :loading="upgradeScopeAndScanAction.loading.value"
          @click="upgradeScopeAndScanAction.run()"
        >
          {{ pick("重新授权 Drive", "Reconnect Drive") }}
        </FluentButton>
        <FluentButton
          v-else
          type="button"
          appearance="primary"
          :loading="reconcilingBound || driveStore.scanning"
          @click="reconcileBoundWatch()"
        >
          {{ pick("恢复并刷新目录", "Restore & Refresh") }}
        </FluentButton>
        <a
          v-if="authStore.storageProfile?.driveFolderUrl"
          :href="authStore.storageProfile.driveFolderUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="f-btn f-btn--subtle f-btn--sm"
        >
          {{ pick("在 Drive 打开", "Open Drive") }}
        </a>
      </div>
    </div>

    <!-- 未配置目录时的空状态 -->
    <FluentEmptyState
      v-else-if="showUnconfiguredEmpty"
      :title="pick('尚未绑定 Google Drive 同步目录', 'No Google Drive Sync Folder Configured')"
      :description="pick('绑定 Google Drive 目录链接、目录 ID 或本地镜像目录后，系统将自动识别原文档处理状态与关联 LinkML 产物，并支持在线查看与下载。', 'Connect a Google Drive folder URL, Folder ID, or local mirror to track documents and preview or download attached LinkML artifacts.')"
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
        :items="visibleItems"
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
            <div class="f-status-badge-row">
              <FluentBadge :tone="statusBadge(item).tone" :title="statusBadge(item).title">
                {{ statusBadge(item).label }}
              </FluentBadge>
              <FluentBadge
                v-if="isOntologyIngested(item)"
                tone="neutral"
                shape="rounded"
              >
                {{ pick("已入库", "Ingested") }}
              </FluentBadge>
              <FluentBadge
                v-else-if="getItemArtifacts(item).length > 0"
                tone="brand"
                shape="rounded"
              >
                {{ pick("LinkML 已生成", "LinkML Ready") }}
              </FluentBadge>
            </div>

            <span v-if="hasCompletedTaskWithoutArtifact(item)" class="f-muted-note">
              {{ pick("未检测到 LinkML 文件", "No LinkML file found") }}
            </span>

            <span
              v-else-if="item.task_list_status === 'pending' && item.sync_status === 'pending_new'"
              class="f-muted-note"
            >
              {{ pick("task-list: 待处理", "task-list: pending") }}
            </span>

            <!-- 关联的 LinkML 产物列表（无论已处理或待处理，只要存在关联文件即显示查看与下载） -->
            <div v-if="getItemArtifacts(item).length" class="f-artifact-list">
              <div
                v-for="art in getItemArtifacts(item)"
                :key="`${item.id}:${getArtifactRefKey(art)}`"
                class="f-artifact-pill"
              >
                <span class="f-artifact-name" :title="art.rel_path">
                  <span v-if="artifactShortKind(art)" class="f-artifact-kind">{{ artifactShortKind(art) }}</span>
                  <code>{{ art.name }}</code>
                </span>
                <span class="f-artifact-pill-actions">
                  <button
                    type="button"
                    class="f-artifact-action-btn"
                    @click="openArtifactPreview(item, art)"
                  >
                    {{ pick("查看", "View") }}
                  </button>
                  <button
                    type="button"
                    class="f-artifact-action-btn"
                    :disabled="downloadingArtifactKey === `${item.id}:${getArtifactRefKey(art)}`"
                    @click="downloadArtifact(item, art)"
                  >
                    {{ pick("下载", "Download") }}
                  </button>
                </span>
              </div>
            </div>

            <span v-if="item.current_stage" class="f-stage-hint">
              {{ stageLabel(item.current_stage) }}
            </span>
            <span v-else-if="item.task_list_error" class="f-error-hint">
              {{ item.task_list_error }}
            </span>
            <span v-else-if="item.last_error" class="f-error-hint">
              {{ item.last_error }}
            </span>
          </div>
        </template>

        <template #cell-ontology="{ item }">
          <div v-if="isOntologyIngested(item) && item.extracted_summary" class="f-ont-summary">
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
          <span v-else-if="getItemArtifacts(item).length > 0" class="f-muted">
            {{ pick("已由外部助手生成，可直接查看/下载或导入本体库", "Ready to preview, download, or import") }}
          </span>
          <span v-else-if="hasCompletedTaskWithoutArtifact(item)" class="f-muted">
            {{ pick("任务清单已标记完成，待补充 LinkML 文件", "Marked done in task-list; awaiting LinkML file") }}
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
            <!-- 已完成/已检测到 LinkML 产物的原文档：禁止再触发 LLM 处理，主操作为导入或查看剖析 -->
            <template v-if="isLinkMLCompletedItem(item)">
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
                {{ pick("导入本体", "Import LinkML") }}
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

            <!-- task-list 标记完成但暂无 LinkML 文件 -->
            <template v-else-if="hasCompletedTaskWithoutArtifact(item)">
              <FluentButton
                v-if="item.document_id"
                size="sm"
                appearance="secondary"
                @click="emit('dissect', { id: item.document_id, title: item.name })"
              >
                {{ pick("查看剖析", "Dissect") }}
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
            :description="pick('将文档放入 Google Drive 同步目录后，点击「扫描变更」即可自动发现原文档及其处理状态。', 'Drop files into your Google Drive folder and click Scan Changes to discover them.')"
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
    <LinkMLPreviewDrawer
      v-model:open="previewOpen"
      :item="previewItem"
      :artifact="previewArtifact"
      :can-import="canImportItemLinkML(previewItem)"
      :importing="Boolean(previewItem && driveStore.isRowBusy(previewItem.id))"
      @import="importLinkMLForItemAction.run($event)"
    />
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

.f-bound-restore-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m) var(--space-l);
  flex-wrap: wrap;
  padding: var(--space-l) var(--space-xl);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
  border: 1px solid var(--color-neutral-stroke-2);
}

.f-bound-restore-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  flex: 1 1 260px;
}

.f-bound-restore-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: var(--font-size-300);
}

.f-bound-restore-desc {
  margin: 0;
}

.f-bound-restore-actions {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-status-badge-row {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.f-artifact-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  margin-top: 3px;
}

.f-artifact-pill {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
  padding: 3px 7px;
  border-radius: var(--radius-medium);
  background: var(--color-neutral-background-2);
  border: 1px solid var(--color-neutral-stroke-2);
  min-width: 0;
}

.f-artifact-name {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  flex: 1 1 110px;
}

.f-artifact-name code {
  font-size: 11px;
  color: var(--color-neutral-foreground-2);
  word-break: break-all;
}

.f-artifact-kind {
  font-size: 10px;
  font-weight: var(--font-weight-semibold);
  padding: 0 4px;
  border-radius: var(--radius-small);
  background: var(--color-status-info-bg);
  color: var(--color-status-info-fg);
  white-space: nowrap;
}

.f-artifact-pill-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.f-artifact-action-btn {
  padding: 2px 7px;
  border: 1px solid var(--color-neutral-stroke-2);
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-1);
  color: var(--color-brand-foreground-link);
  font-size: 11px;
  font-weight: var(--font-weight-semibold);
  line-height: 1.35;
  cursor: pointer;
  white-space: nowrap;
}

.f-artifact-action-btn:hover:not(:disabled) {
  background: var(--color-neutral-background-subtle-hover);
  border-color: var(--color-brand-stroke-1);
}

.f-artifact-action-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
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
  min-width: 0;
  width: 100%;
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

  .f-bound-restore-card {
    padding: var(--space-m);
  }

  .f-artifact-pill {
    padding: 5px 8px;
  }

  .f-artifact-pill-actions {
    width: 100%;
    justify-content: flex-end;
  }
}
</style>
