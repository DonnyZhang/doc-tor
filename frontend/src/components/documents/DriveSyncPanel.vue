<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { driveApi } from "@/api/modules/drive";
import DriveWatchConfigDrawer from "@/components/documents/DriveWatchConfigDrawer.vue";
import LinkMLPreviewDrawer from "@/components/documents/LinkMLPreviewDrawer.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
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
}>();

type StatusTone = "success" | "brand" | "info" | "warning" | "danger" | "neutral";

interface RowStatusIndicator {
  tone: StatusTone;
  label: string;
  pulse?: boolean;
  meta?: string;
  title?: string;
}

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
  if (k === "data" || k === "linkml_data") return "Data";
  if (k === "linkml_bundle") return "Bundle";
  return "YAML";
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

function isAutoImportFailed(item: DriveSyncItem | null): boolean {
  if (!item) return false;
  return item.extracted_summary?.auto_import_status === "failed";
}

function hasCompletedTaskWithoutArtifact(item: DriveSyncItem): boolean {
  return (
    item.task_list_status === "completed" &&
    getItemArtifacts(item).length === 0 &&
    !isOntologyIngested(item)
  );
}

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
const hasActionablePending = computed(
  () => selectedActionableIds.value.length > 0 || visiblePendingTotal.value > 0,
);

const canStartAutoProcess = computed(
  () =>
    !driveStore.isJobRunning &&
    !driveStore.isAnyActionBusy &&
    hasActionablePending.value,
);

const processButtonLabel = computed(() => {
  if (selectedActionableIds.value.length > 0) {
    return pick(
      `处理所选 (${selectedActionableIds.value.length})`,
      `Process (${selectedActionableIds.value.length})`,
    );
  }
  if (visiblePendingTotal.value > 0) {
    return pick(
      `批量处理 (${visiblePendingTotal.value})`,
      `Process Pending (${visiblePendingTotal.value})`,
    );
  }
  return pick("批量处理", "Process Pending");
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
  const allChips = [
    { id: "all", label: pick("全部", "All"), count: sourceTotal },
    { id: "pending", label: pick("待处理", "Pending"), count: c.pending_total },
    { id: "in_progress", label: pick("处理中", "Processing"), count: inProgressCount },
    { id: "linkml_completed", label: pick("待导入产物", "Awaiting Import"), count: c.linkml_completed },
    { id: "processed", label: pick("已入库", "Ingested"), count: c.processed },
    { id: "failed", label: pick("失败", "Failed"), count: c.failed },
    { id: "ignored", label: pick("已忽略", "Ignored"), count: c.ignored },
    { id: "missing_remote", label: pick("云端已移除", "Removed"), count: c.missing_remote },
  ];
  return allChips.filter(
    (chip) =>
      chip.id === "all" ||
      chip.id === driveStore.statusFilter ||
      chip.count > 0,
  );
});

const colLabels = computed(() => ({
  doc: pick("文档", "Document"),
  status: pick("状态", "Status"),
  artifacts: pick("LinkML 产物", "LinkML Artifacts"),
  actions: pick("操作", "Actions"),
}));

function buildIngestedMeta(item: DriveSyncItem): string | undefined {
  const summary = item.extracted_summary;
  if (!summary) return undefined;
  const parts: string[] = [];
  if ((summary.entities ?? 0) > 0) {
    parts.push(pick(`${summary.entities} 实体`, `${summary.entities} entities`));
  }
  if ((summary.object_types ?? 0) > 0 && parts.length === 0) {
    parts.push(pick(`${summary.object_types} 类`, `${summary.object_types} types`));
  }
  if ((summary.links ?? 0) > 0 && parts.length < 2) {
    parts.push(pick(`${summary.links} 关系`, `${summary.links} links`));
  }
  return parts.length > 0 ? parts.join(" · ") : undefined;
}

function getRowStatus(item: DriveSyncItem): RowStatusIndicator {
  if (driveStore.isRetryingImport(item.id)) {
    return {
      tone: "brand",
      label: pick("自动导入中", "Importing"),
      pulse: true,
    };
  }
  if (isAutoImportFailed(item)) {
    return {
      tone: "danger",
      label: pick("导入失败", "Import failed"),
      title: item.extracted_summary?.auto_import_error || item.last_error || undefined,
    };
  }
  if (isOntologyIngested(item)) {
    return {
      tone: "success",
      label: pick("已入库", "Ingested"),
      meta: buildIngestedMeta(item),
    };
  }
  if (hasCompletedTaskWithoutArtifact(item)) {
    return {
      tone: "warning",
      label: pick("待产物", "Awaiting YAML"),
    };
  }
  if (item.sync_status === "linkml_completed") {
    return {
      tone: "warning",
      label: pick("待导入", "Ready"),
      title: item.last_error || undefined,
    };
  }
  if (item.task_list_status === "failed") {
    return {
      tone: "danger",
      label: pick("失败", "Failed"),
      title: item.task_list_error || item.last_error || undefined,
    };
  }
  if (item.task_list_status === "in_progress") {
    const pct =
      typeof item.task_list_progress === "number"
        ? ` ${Math.round(item.task_list_progress)}%`
        : "";
    return {
      tone: "info",
      label: pick(`处理中${pct}`, `Processing${pct}`),
      pulse: true,
    };
  }
  switch (item.sync_status) {
    case "pending_new":
      return {
        tone: "neutral",
        label: pick("待处理", "Pending"),
        meta: pick("新发现", "New"),
      };
    case "pending_updated":
      return {
        tone: "info",
        label: pick("待更新", "Updated"),
      };
    case "queued":
      return {
        tone: "info",
        label: pick("处理中", "Queued"),
        pulse: true,
      };
    case "processing":
      return {
        tone: "info",
        label: pick("处理中", "Processing"),
        pulse: true,
        meta: item.current_stage ? stageLabel(item.current_stage) : undefined,
      };
    case "processed":
      return {
        tone: "success",
        label: pick("已入库", "Ingested"),
        meta: buildIngestedMeta(item),
      };
    case "failed":
      return {
        tone: "danger",
        label: pick("失败", "Failed"),
        title: item.last_error || undefined,
      };
    case "missing_remote":
      return {
        tone: "danger",
        label: pick("云端已移除", "Removed"),
      };
    case "ignored":
      return {
        tone: "neutral",
        label: pick("已忽略", "Ignored"),
      };
    default:
      return {
        tone: "neutral",
        label: item.sync_status,
      };
  }
}

function getSubdirPath(item: DriveSyncItem): string {
  const rel = (item.rel_path || "").replace(/\\/g, "/").trim();
  if (!rel) return "";
  const idx = rel.lastIndexOf("/");
  if (idx <= 0) return "";
  return rel.slice(0, idx);
}

function formatCompactDate(iso?: string | null): string {
  const full = formatDateTime(iso);
  if (!full || full === "-") return "";
  // Show MM-DD HH:mm when within current year for calmer density
  const nowYear = String(new Date().getFullYear());
  if (full.startsWith(`${nowYear}-`)) {
    return full.slice(5);
  }
  return full.slice(0, 10);
}

function formatDocMetaLine(item: DriveSyncItem): string {
  const parts: string[] = [];
  const subdir = getSubdirPath(item);
  if (subdir) parts.push(subdir);
  if (!driveStore.activeWatchId && item.watch_name) {
    parts.push(item.watch_name);
  }
  if (item.detected_format) {
    parts.push(item.detected_format.toUpperCase());
  }
  parts.push(formatBytes(item.size_bytes, item.is_google_workspace_doc));
  const dt = formatCompactDate(item.remote_modified_at || item.updated_at);
  if (dt) parts.push(dt);
  return parts.join(" · ");
}

function stageLabel(stage: string): string {
  if (stage === "downloading") return pick("拉取原件", "Downloading");
  if (stage === "dissecting_ontology") return pick("剖析本体", "Dissecting");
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
  const summary = driveStore.formatScanSummary(res);
  if ((res.auto_import_failed_count ?? 0) > 0) {
    toast.warning(pick(`扫描完成：${summary}`, `Scan complete: ${summary}`));
  } else {
    toast.success(pick(`扫描完成：${summary}`, `Scan complete: ${summary}`));
  }
});

const syncLinkMLAction = useAsyncAction(async () => {
  if (!driveStore.watches.length && !authStore.isDriveStorageBound) {
    configDrawerOpen.value = true;
    return;
  }
  if (authStore.isDriveStorageBound && !authStore.hasValidDriveToken) {
    const ok = await authStore.reconnectDrive("drive");
    if (!ok) {
      if (authStore.authError) toast.error(authStore.authError);
      return;
    }
  }
  const res = await driveStore.syncLinkMLFromDrive();
  const discovered = res.discovered_count ?? 0;
  const imported = res.imported_count ?? 0;
  const unchanged = res.unchanged_count ?? 0;
  const failed = res.failed_count ?? 0;
  if (failed > 0) {
    toast.warning(
      pick(
        `LinkML 同步完成：已导入 ${imported} · 未变更 ${unchanged} · 失败 ${failed}`,
        `LinkML sync: ${imported} imported · ${unchanged} unchanged · ${failed} failed`,
      ),
    );
  } else if (imported > 0) {
    toast.success(
      pick(
        `LinkML 同步完成：已导入 ${imported} 个模型包（未变更 ${unchanged}）`,
        `LinkML sync complete: imported ${imported} packages (${unchanged} unchanged)`,
      ),
    );
  } else if (discovered === 0) {
    toast.info(
      pick(
        "当前同步目录未发现 LinkML YAML 模型文件",
        "No LinkML YAML files found in this Drive folder",
      ),
    );
  } else {
    toast.info(
      pick(
        `LinkML 已是最新（未变更 ${unchanged} 个模型包）`,
        `LinkML models up to date (${unchanged} unchanged)`,
      ),
    );
  }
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

async function handleRetryAutoImport(item: DriveSyncItem) {
  if (driveStore.isRowBusy(item.id)) return;
  try {
    await driveStore.importItemLinkML(item.id);
    if (previewOpen.value && previewItem.value?.id === item.id) {
      previewOpen.value = false;
    }
  } catch {
    // Error toast & status refresh handled in driveStore.importItemLinkML
  }
}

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
    <!-- 开放式工具栏：未配置同步目录时隐藏禁用按钮，仅展示单个引导空状态 -->
    <div v-if="!showUnconfiguredEmpty" class="f-drive-bar">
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
          size="sm"
          @click="configDrawerOpen = true"
        >
          {{ pick("配置目录", "Folders") }}
        </FluentButton>
      </div>

      <div class="f-drive-bar-actions">
        <FluentButton
          v-if="needsFullDriveScope"
          id="btn-drive-upgrade-scope"
          type="button"
          appearance="secondary"
          size="sm"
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
          id="btn-drive-sync-linkml"
          type="button"
          appearance="secondary"
          size="sm"
          :loading="driveStore.syncingLinkML"
          :disabled="driveStore.isAnyActionBusy"
          @click="syncLinkMLAction.run()"
        >
          {{ pick("同步 LinkML", "Sync LinkML") }}
        </FluentButton>
        <FluentButton
          id="btn-drive-scan"
          type="button"
          appearance="secondary"
          size="sm"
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
          size="sm"
          :loading="driveStore.startingJob"
          :disabled="driveStore.isAnyActionBusy"
          @click="handleRetryFailed"
        >
          {{ pick(`重试失败 (${driveStore.counts.failed})`, `Retry Failed (${driveStore.counts.failed})`) }}
        </FluentButton>
        <FluentButton
          id="btn-drive-process"
          type="button"
          :appearance="hasActionablePending ? 'primary' : 'secondary'"
          size="sm"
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
          <span class="f-job-heading">
            {{
              pick(
                `正在处理云端文档 (${driveStore.activeJob.completed_items}/${driveStore.activeJob.total_items})`,
                `Processing Drive documents (${driveStore.activeJob.completed_items}/${driveStore.activeJob.total_items})`,
              )
            }}
          </span>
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

    <!-- 等待登录态/云盘配置恢复 -->
    <div v-if="showAuthLoadingHint" class="f-bound-restore-card" role="status" aria-live="polite">
      <span class="f-stream-dot" aria-hidden="true" />
      <span>{{ pick("正在加载 Google Drive 同步配置...", "Loading Google Drive sync configuration...") }}</span>
    </div>

    <!-- 已绑定 Firestore 目录，等待后端 watch 恢复或令牌续期 -->
    <div v-else-if="showBoundRestoreCard" class="f-bound-restore-card">
      <div class="f-bound-restore-main">
        <div class="f-bound-restore-title">
          <span class="f-bound-name">{{ boundFolderLabel }}</span>
          <span class="f-status-inline">
            <span
              class="f-status-dot"
              :class="authStore.hasValidDriveToken ? 'is-info' : 'is-warning'"
              aria-hidden="true"
            />
            <span>
              {{
                authStore.hasValidDriveToken
                  ? pick("正在恢复同步", "Restoring")
                  : pick("需重新授权", "Token expired")
              }}
            </span>
          </span>
        </div>
        <p class="f-muted f-bound-restore-desc">
          <template v-if="!authStore.hasValidDriveToken">
            {{
              pick(
                "已记住您绑定的 Google Drive 同步目录。重新授权即可恢复扫描与文件预览。",
                "Your bound Google Drive folder is remembered. Reconnect Drive to resume scanning and previews.",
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
          size="sm"
          :loading="upgradeScopeAndScanAction.loading.value"
          @click="upgradeScopeAndScanAction.run()"
        >
          {{ pick("重新授权 Drive", "Reconnect Drive") }}
        </FluentButton>
        <FluentButton
          v-else
          type="button"
          appearance="primary"
          size="sm"
          :loading="reconcilingBound || driveStore.scanning"
          @click="reconcileBoundWatch()"
        >
          {{ pick("恢复并刷新", "Restore & Refresh") }}
        </FluentButton>
        <a
          v-if="authStore.storageProfile?.driveFolderUrl"
          :href="authStore.storageProfile.driveFolderUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="f-link-btn is-sm"
        >
          {{ pick("在 Drive 打开", "Open Drive") }}
        </a>
      </div>
    </div>

    <!-- 未配置目录时的空状态 -->
    <FluentEmptyState
      v-else-if="showUnconfiguredEmpty"
      :title="pick('尚未绑定 Google Drive 同步目录', 'No Google Drive Sync Folder Configured')"
      :description="pick('绑定 Google Drive 目录链接、目录 ID 或本地镜像后，系统将自动扫描原文档并导入 LinkML 产物。', 'Connect a Google Drive folder URL, Folder ID, or local mirror to scan documents and auto-import LinkML artifacts.')"
    >
      <template #action>
        <FluentButton
          id="btn-empty-open-drive-config"
          type="button"
          appearance="primary"
          @click="configDrawerOpen = true"
        >
          + {{ pick("配置 Google Drive 目录", "Configure Drive Folder") }}
        </FluentButton>
      </template>
    </FluentEmptyState>

    <template v-else>
      <!-- 状态筛选（自动隐藏 0 项）与搜索 -->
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
            <span>{{ chip.label }}</span>
            <span class="f-chip-count">{{ chip.count }}</span>
          </button>
        </div>

        <div class="f-drive-toolbar-right">
          <input
            id="drive-item-search"
            v-model="driveStore.searchQuery"
            type="search"
            enterkeyhint="search"
            class="f-input f-drive-search"
            :placeholder="pick('筛选文件名或路径...', 'Filter by name or path...')"
          />
        </div>
      </div>

      <!-- 语义化响应式表格：4 列，开放无盒中盒 -->
      <div
        v-if="visibleItems.length > 0"
        tabindex="0"
        role="region"
        :aria-label="pick('Google Drive 同步文档列表', 'Google Drive sync items table')"
        class="f-drive-table-wrap"
        :style="{
          '--col-doc': `'${colLabels.doc}'`,
          '--col-status': `'${colLabels.status}'`,
          '--col-artifacts': `'${colLabels.artifacts}'`,
          '--col-actions': `'${colLabels.actions}'`,
        }"
      >
        <table class="f-drive-table">
          <thead>
            <tr>
              <th scope="col" class="col-doc">
                <div class="f-th-doc">
                  <input
                    v-if="visibleActionableItems.length"
                    id="drive-select-all-pending"
                    type="checkbox"
                    class="f-row-checkbox"
                    :checked="allVisibleActionableSelected"
                    :disabled="driveStore.isJobRunning || driveStore.isAnyActionBusy"
                    :aria-label="pick('全选可处理文档', 'Select all actionable documents')"
                    @change="toggleSelectAllActionable(($event.target as HTMLInputElement).checked)"
                  />
                  <span>{{ colLabels.doc }}</span>
                </div>
              </th>
              <th scope="col" class="col-status">{{ colLabels.status }}</th>
              <th scope="col" class="col-artifacts">{{ colLabels.artifacts }}</th>
              <th scope="col" class="col-actions">{{ colLabels.actions }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in visibleItems" :key="item.id" class="f-drive-row">
              <!-- 列 1: 文档 -->
              <td class="col-doc">
                <div class="f-doc-cell">
                  <input
                    v-if="isItemSelectableForProcess(item)"
                    type="checkbox"
                    class="f-row-checkbox"
                    :checked="selectedIds.includes(item.id)"
                    :disabled="isRowActionDisabled(item)"
                    :aria-label="pick(`选择 ${item.name}`, `Select ${item.name}`)"
                    @change="toggleRowSelect(item, ($event.target as HTMLInputElement).checked)"
                  />
                  <div class="f-doc-info">
                    <a
                      v-if="item.web_view_link"
                      :href="item.web_view_link"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="f-doc-title"
                      :title="item.name"
                    >
                      {{ item.name }}
                    </a>
                    <span v-else class="f-doc-title" :title="item.name">{{ item.name }}</span>
                    <div class="f-doc-meta f-num" :title="item.rel_path">
                      {{ formatDocMetaLine(item) }}
                    </div>
                  </div>
                </div>
              </td>

              <!-- 列 2: 状态（单一无边框点标 + 可选简短副行） -->
              <td class="col-status">
                <div class="f-status-cell">
                  <span class="f-status-inline" :title="getRowStatus(item).title">
                    <span
                      class="f-status-dot"
                      :class="[`is-${getRowStatus(item).tone}`, { 'is-pulse': getRowStatus(item).pulse }]"
                      aria-hidden="true"
                    />
                    <span>{{ getRowStatus(item).label }}</span>
                  </span>
                  <span v-if="getRowStatus(item).meta" class="f-status-meta f-num">
                    {{ getRowStatus(item).meta }}
                  </span>
                </div>
              </td>

              <!-- 列 3: LinkML 产物（扁平无框行） -->
              <td class="col-artifacts" :class="{ 'is-empty': !getItemArtifacts(item).length }">
                <div v-if="getItemArtifacts(item).length" class="f-artifact-rows">
                  <div
                    v-for="art in getItemArtifacts(item)"
                    :key="`${item.id}:${getArtifactRefKey(art)}`"
                    class="f-artifact-row"
                  >
                    <span class="f-artifact-kind">{{ artifactShortKind(art) }}</span>
                    <button
                      type="button"
                      class="f-artifact-file"
                      :title="art.rel_path"
                      @click="openArtifactPreview(item, art)"
                    >
                      {{ art.name }}
                    </button>
                    <button
                      type="button"
                      class="f-artifact-dl"
                      :aria-label="pick(`下载 ${art.name}`, `Download ${art.name}`)"
                      :title="pick(`下载 ${art.name}`, `Download ${art.name}`)"
                      :disabled="downloadingArtifactKey === `${item.id}:${getArtifactRefKey(art)}`"
                      @click="downloadArtifact(item, art)"
                    >
                      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
                        <path d="M8 2.5v8M4.75 7.25 8 10.5l3.25-3.25M2.75 13h10.5" stroke-linecap="round" stroke-linejoin="round" />
                      </svg>
                    </button>
                  </div>
                </div>
                <span v-else class="f-muted-dash">—</span>
              </td>

              <!-- 列 4: 操作（单一安静按钮 + Drive 外链图标） -->
              <td class="col-actions">
                <div class="f-row-actions">
                  <FluentButton
                    v-if="isOntologyIngested(item) && item.document_id"
                    size="sm"
                    appearance="subtle"
                    @click="emit('dissect', { id: item.document_id, title: item.name })"
                  >
                    {{ pick("查看剖析", "View") }}
                  </FluentButton>

                  <FluentButton
                    v-else-if="(isAutoImportFailed(item) || item.sync_status === 'linkml_completed') && getItemArtifacts(item).length > 0"
                    size="sm"
                    appearance="subtle"
                    :title="item.extracted_summary?.auto_import_error || item.last_error || undefined"
                    :loading="driveStore.isRetryingImport(item.id)"
                    :disabled="driveStore.isRowBusy(item.id)"
                    @click="handleRetryAutoImport(item)"
                  >
                    {{ pick("重试导入", "Retry") }}
                  </FluentButton>

                  <FluentButton
                    v-else-if="hasCompletedTaskWithoutArtifact(item) && item.document_id"
                    size="sm"
                    appearance="subtle"
                    @click="emit('dissect', { id: item.document_id, title: item.name })"
                  >
                    {{ pick("查看剖析", "View") }}
                  </FluentButton>

                  <FluentButton
                    v-else-if="item.sync_status === 'pending_new' || item.sync_status === 'pending_updated'"
                    size="sm"
                    appearance="subtle"
                    :loading="driveStore.isRowBusy(item.id)"
                    :disabled="isRowActionDisabled(item)"
                    @click="ignoreAction.run(item)"
                  >
                    {{ pick("忽略", "Ignore") }}
                  </FluentButton>

                  <FluentButton
                    v-else-if="item.sync_status === 'failed'"
                    size="sm"
                    appearance="subtle"
                    :loading="driveStore.isRowBusy(item.id)"
                    :disabled="isRowActionDisabled(item)"
                    @click="processSingle(item)"
                  >
                    {{ pick("重试", "Retry") }}
                  </FluentButton>

                  <FluentButton
                    v-else-if="item.sync_status === 'missing_remote'"
                    size="sm"
                    appearance="subtle"
                    :loading="driveStore.isRowBusy(item.id)"
                    :disabled="isRowActionDisabled(item)"
                    @click="retractAction.run(item)"
                  >
                    {{ item.document_id ? pick("回收", "Retract") : pick("清理", "Clear") }}
                  </FluentButton>

                  <FluentButton
                    v-else-if="item.sync_status === 'ignored'"
                    size="sm"
                    appearance="subtle"
                    :loading="driveStore.isRowBusy(item.id)"
                    :disabled="isRowActionDisabled(item)"
                    @click="unignoreAction.run(item)"
                  >
                    {{ pick("恢复", "Restore") }}
                  </FluentButton>

                  <a
                    v-if="item.web_view_link"
                    :href="item.web_view_link"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="f-link-btn is-sm is-icon-only f-drive-ext-link"
                    :aria-label="pick(`在 Google Drive 打开 ${item.name}`, `Open ${item.name} in Google Drive`)"
                    :title="pick('在 Google Drive 打开', 'Open in Google Drive')"
                  >
                    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
                      <path d="M9.5 2.5h4v4M13.5 2.5 7 9M12.5 9.25v3.25a1 1 0 0 1-1 1h-8a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1h3.25" stroke-linecap="round" stroke-linejoin="round" />
                    </svg>
                  </a>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <FluentEmptyState
        v-else
        :title="pick('当前筛选条件下暂无文件', 'No Drive items match this filter')"
        :description="pick('将文档放入 Google Drive 同步目录后，点击「扫描变更」即可发现原文档并自动导入 LinkML 产物。', 'Drop files into your Google Drive folder and click Scan Changes to discover them and auto-import LinkML artifacts.')"
      >
        <template #action>
          <FluentButton type="button" appearance="primary" @click="handleScan">
            {{ pick("立即扫描变更", "Scan Changes Now") }}
          </FluentButton>
        </template>
      </FluentEmptyState>
    </template>

    <DriveWatchConfigDrawer v-model:open="configDrawerOpen" />
    <LinkMLPreviewDrawer
      v-model:open="previewOpen"
      :item="previewItem"
      :artifact="previewArtifact"
      :can-import="isAutoImportFailed(previewItem)"
      :importing="Boolean(previewItem && driveStore.isRetryingImport(previewItem.id))"
      @import="handleRetryAutoImport($event)"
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

/* Open-canvas top bar with crisp bottom hairline — zero nested box */
.f-drive-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  padding-bottom: var(--space-m);
  border-bottom: 1px solid var(--color-neutral-stroke-2);
}

.f-drive-bar-left,
.f-drive-bar-actions {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  flex-wrap: wrap;
}

.f-watch-select {
  width: auto;
  min-width: 196px;
  max-width: 280px;
  font-size: var(--font-size-200);
  min-height: 2rem;
  padding: 0.25rem 0.625rem;
}

.f-job-strip {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m) 0;
  border-bottom: 1px solid var(--color-neutral-stroke-2);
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

.f-job-heading {
  font-weight: var(--font-weight-medium);
  color: var(--color-neutral-foreground-1);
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
  height: 4px;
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
  gap: var(--space-s);
}

.f-chip-count {
  color: var(--color-neutral-foreground-3);
  font-variant-numeric: tabular-nums;
}

.f-chip[aria-pressed="true"] .f-chip-count {
  color: currentColor;
  opacity: 0.78;
}

.f-drive-search {
  width: 240px;
  max-width: 100%;
  min-height: 2rem;
  font-size: var(--font-size-200);
}

.f-bound-restore-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m) var(--space-l);
  flex-wrap: wrap;
  padding: var(--space-l) 0;
  border-bottom: 1px solid var(--color-neutral-stroke-2);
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
  gap: 10px;
  flex-wrap: wrap;
  font-size: var(--font-size-300);
}

.f-bound-name {
  font-weight: var(--font-weight-medium);
  color: var(--color-neutral-foreground-1);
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

.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

/* --- Semantic Responsive Table (modern-web-guidance) --- */
.f-drive-table-wrap {
  container-type: inline-size;
  overflow: auto;
  max-inline-size: 100%;
  max-block-size: min(74dvh, 820px);
}

.f-drive-table-wrap:focus-visible {
  outline: 2px solid var(--color-stroke-focus-2);
  outline-offset: 2px;
  border-radius: var(--radius-medium);
}

.f-drive-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  font-size: var(--font-size-300);
}

.f-drive-table thead {
  position: sticky;
  inset-block-start: 0;
  z-index: 2;
  background: var(--color-neutral-background-1);
}

.f-drive-table th {
  padding: 0.5625rem 0.75rem;
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
  color: var(--color-neutral-foreground-3);
  text-align: left;
  white-space: nowrap;
}

.f-drive-table th.col-doc {
  width: 38%;
  padding-inline-start: 0.5rem;
}

.f-drive-table th.col-status {
  width: 136px;
}

.f-drive-table th.col-artifacts {
  width: 36%;
}

.f-drive-table th.col-actions {
  width: 120px;
  text-align: right;
  padding-inline-end: 0.5rem;
}

.f-th-doc {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.f-drive-table td {
  padding: 0.75rem;
  border-bottom: 1px solid var(--color-neutral-stroke-3);
  vertical-align: middle;
  min-width: 0;
}

.f-drive-table td.col-doc {
  padding-inline-start: 0.5rem;
}

.f-drive-table td.col-actions {
  text-align: right;
  padding-inline-end: 0.5rem;
  white-space: nowrap;
}

.f-drive-row:last-child td {
  border-bottom-color: transparent;
}

.f-drive-row {
  transition: background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-drive-row:hover {
  background: var(--color-neutral-background-1-hover);
}

/* Column 1: Document */
.f-doc-cell {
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

.f-doc-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.f-doc-title {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-medium);
  color: var(--color-neutral-foreground-1);
  text-decoration: none;
}

a.f-doc-title:hover {
  color: var(--color-brand-foreground-link);
  text-decoration: underline;
}

.f-doc-meta {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

/* Column 2: Single calm dot + label status indicator */
.f-status-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  white-space: nowrap;
}

.f-status-line {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.f-status-inline {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
  color: var(--color-neutral-foreground-1);
}

.f-status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--color-neutral-foreground-4);
}

.f-status-dot.is-success {
  background: var(--color-status-success-fg);
}

.f-status-dot.is-brand,
.f-status-dot.is-info {
  background: var(--color-brand-foreground-1);
}

.f-status-dot.is-warning {
  background: var(--color-status-warning-fg);
}

.f-status-dot.is-danger {
  background: var(--color-status-danger-fg);
}

.f-status-dot.is-neutral {
  background: var(--color-neutral-foreground-4);
}

.f-status-dot.is-pulse {
  animation: f-pulse 1.2s ease-in-out infinite;
}

.f-status-meta {
  padding-inline-start: 13px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Column 3: Borderless flat LinkML artifact rows */
.f-artifact-rows {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.f-artifact-row {
  display: grid;
  grid-template-columns: 3.5rem minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.f-artifact-kind {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-regular);
  color: var(--color-neutral-foreground-3);
  white-space: nowrap;
}

.f-artifact-file {
  display: block;
  width: 100%;
  min-width: 0;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--color-neutral-foreground-2);
  font-family: var(--font-family-mono);
  font-size: var(--font-size-200);
  line-height: 1.45;
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: pointer;
  transition: color var(--duration-fast) var(--curve-easy-ease);
}

.f-artifact-file:hover,
.f-artifact-file:focus-visible {
  color: var(--color-brand-foreground-link);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.f-artifact-dl {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.5rem;
  height: 1.5rem;
  padding: 0;
  border: none;
  border-radius: var(--radius-small);
  background: transparent;
  color: var(--color-neutral-foreground-3);
  opacity: 0.45;
  cursor: pointer;
  flex-shrink: 0;
  transition:
    opacity var(--duration-fast) var(--curve-easy-ease),
    color var(--duration-fast) var(--curve-easy-ease),
    background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-drive-row:hover .f-artifact-dl,
.f-drive-row:focus-within .f-artifact-dl,
.f-artifact-dl:hover,
.f-artifact-dl:focus-visible {
  opacity: 1;
}

.f-artifact-dl:hover:not(:disabled) {
  color: var(--color-neutral-foreground-1);
  background: var(--color-neutral-background-subtle-hover);
}

.f-artifact-dl:disabled {
  opacity: 0.3;
  cursor: not-allowed;
}

.f-muted-dash {
  color: var(--color-neutral-foreground-4);
  font-size: var(--font-size-200);
}

/* Column 4: Quiet right-aligned actions */
.f-row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 2px;
  white-space: nowrap;
}

.f-drive-ext-link {
  color: var(--color-neutral-foreground-3);
}

/* Responsive container query fallback below 640px */
@container (width < 640px) {
  .f-drive-table,
  .f-drive-table tbody,
  .f-drive-table tr,
  .f-drive-table td {
    display: block;
    width: 100%;
  }

  .f-drive-table thead {
    display: none;
  }

  .f-drive-table tbody {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .f-drive-row {
    padding: 14px 15px;
    border-radius: 14px;
    background: var(--glass-surface-card);
    backdrop-filter: var(--glass-blur-md);
    -webkit-backdrop-filter: var(--glass-blur-md);
    border: 1px solid var(--glass-border);
    box-shadow: var(--shadow-2);
  }

  .f-drive-table td,
  .f-drive-table td.col-doc,
  .f-drive-table td.col-actions {
    padding: 0.25rem 0;
    border-bottom: none;
    text-align: left;
    white-space: normal;
  }

  .f-drive-table td.col-status {
    padding-top: 8px;
    margin-top: 6px;
    border-top: 1px solid var(--glass-border-subtle);
  }

  .f-drive-table td.col-artifacts.is-empty {
    display: none;
  }

  .f-drive-table td.col-status::before,
  .f-drive-table td.col-artifacts::before {
    display: inline-block;
    margin-inline-end: 8px;
    font-size: var(--font-size-200);
    font-weight: var(--font-weight-medium);
    color: var(--color-neutral-foreground-3);
  }

  .f-drive-table td.col-status::before {
    content: var(--col-status);
  }

  .f-drive-table td.col-artifacts::before {
    display: block;
    margin-bottom: 4px;
    content: var(--col-artifacts);
  }

  .f-status-cell {
    display: inline-flex;
    flex-direction: row;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .f-doc-title {
    white-space: normal;
    overflow-wrap: anywhere;
    line-height: 1.4;
  }

  .f-artifact-dl {
    opacity: 0.9;
  }

  .f-row-actions {
    justify-content: flex-end;
    padding-top: 4px;
  }
}

@media (pointer: coarse), (max-width: 640px) {
  .f-artifact-dl {
    opacity: 0.9;
    width: 44px;
    height: 44px;
    min-width: 44px;
    min-height: 44px;
  }

  .f-artifact-file {
    min-height: 44px;
    display: inline-flex;
    align-items: center;
  }
}

@media (max-width: 640px) {
  .f-drive-panel {
    min-width: 0;
  }

  .f-drive-bar {
    padding: 12px;
    gap: 10px;
    border-radius: 14px;
    background: var(--glass-surface-card);
    backdrop-filter: var(--glass-blur-md);
    -webkit-backdrop-filter: var(--glass-blur-md);
    border: 1px solid var(--glass-border);
    box-shadow: var(--shadow-2);
  }

  .f-drive-bar-left {
    width: 100%;
    flex-wrap: nowrap;
    gap: 8px;
  }

  .f-watch-select {
    flex: 1 1 auto;
    width: auto;
    min-width: 0;
    max-width: none;
  }

  .f-drive-bar-left :deep(.f-btn) {
    flex-shrink: 0;
    min-height: 44px;
    padding-inline: 14px;
  }

  .f-drive-bar-actions {
    width: 100%;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }

  .f-drive-bar-actions :deep(.f-btn) {
    width: 100%;
    min-height: 42px;
    justify-content: center;
  }

  .f-drive-bar-actions :deep(#btn-drive-process) {
    grid-column: 1 / -1;
  }

  .f-drive-toolbar {
    gap: 10px;
  }

  .f-drive-table-wrap {
    max-block-size: none;
    overflow: visible;
  }

  .f-drive-search {
    width: 100%;
    min-width: 0;
    max-width: none;
  }

  .f-drive-toolbar-right {
    width: 100%;
  }
}
</style>
