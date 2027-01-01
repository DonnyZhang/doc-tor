import { computed, ref, watch } from "vue";
import { defineStore } from "pinia";
import { ApiError } from "@/api/client";
import { driveApi } from "@/api/modules/drive";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDocumentsStore } from "@/stores/documents";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import type {
  DriveLinkMLSyncResponse,
  DriveScanResponse,
  DriveStatusCounts,
  DriveStatusResponse,
  DriveSyncItem,
  DriveSyncJob,
  DriveWatchConfig,
  UserDriveStorageProfile,
} from "@/types/api";
import { isInsideLinkMLDir, isTaskListFile } from "@/utils/linkmlDetect";

const POLL_INTERVAL_MS = 1800;
const ACTIVE_WATCH_STORAGE_KEY = "doc_tor_active_drive_watch_v1";

interface CachedActiveWatch {
  watchId: string;
  folderId: string;
  folderName: string;
}

interface AuthStoreLike {
  authReady: boolean;
  isDriveStorageActive: boolean;
  isDriveStorageBound: boolean;
  hasValidDriveToken: boolean;
  storageProfile: UserDriveStorageProfile | null;
}

function readCachedActiveWatch(): CachedActiveWatch | null {
  try {
    const raw = localStorage.getItem(ACTIVE_WATCH_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<CachedActiveWatch>;
    return {
      watchId: typeof parsed.watchId === "string" ? parsed.watchId : "",
      folderId: typeof parsed.folderId === "string" ? parsed.folderId : "",
      folderName: typeof parsed.folderName === "string" ? parsed.folderName : "",
    };
  } catch {
    return null;
  }
}

function writeCachedActiveWatch(entry: CachedActiveWatch | null): void {
  try {
    if (!entry || (!entry.watchId && !entry.folderId)) {
      localStorage.removeItem(ACTIVE_WATCH_STORAGE_KEY);
      return;
    }
    localStorage.setItem(ACTIVE_WATCH_STORAGE_KEY, JSON.stringify(entry));
  } catch {
    // Ignore storage access errors in restricted browsers
  }
}

function isVisibleSourceItem(item: DriveSyncItem): boolean {
  if (item.file_role === "linkml_artifact" || item.sync_status === "linkml_artifact") {
    return false;
  }
  if (isTaskListFile(item.rel_path) || isTaskListFile(item.name)) {
    return false;
  }
  if (isInsideLinkMLDir(item.rel_path)) {
    return false;
  }
  return true;
}

function matchesWatchFolder(w: DriveWatchConfig, folderId: string): boolean {
  const target = folderId.trim();
  if (!target) return false;
  if (w.resolved_folder_id && w.resolved_folder_id.trim() === target) return true;
  if (w.folder_ref && w.folder_ref.includes(target)) return true;
  return false;
}

function isNotFoundError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 404;
}

function normalizeCounts(raw?: Partial<DriveStatusCounts> | null): DriveStatusCounts {
  const pendingNew = raw?.pending_new ?? 0;
  const pendingUpdated = raw?.pending_updated ?? 0;
  const pendingTotal =
    typeof raw?.pending_total === "number" ? raw.pending_total : pendingNew + pendingUpdated;
  const queued = raw?.queued ?? 0;
  const processing = raw?.processing ?? 0;
  const linkmlCompleted = raw?.linkml_completed ?? 0;
  const linkmlArtifacts = raw?.linkml_artifacts ?? 0;
  const processed = raw?.processed ?? 0;
  const failed = raw?.failed ?? 0;
  const ignored = raw?.ignored ?? 0;
  const missingRemote = raw?.missing_remote ?? 0;
  const total =
    typeof raw?.total === "number"
      ? raw.total
      : pendingNew +
        pendingUpdated +
        queued +
        processing +
        linkmlCompleted +
        processed +
        failed +
        ignored +
        missingRemote;

  return {
    pending_new: pendingNew,
    pending_updated: pendingUpdated,
    pending_total: pendingTotal,
    queued,
    processing,
    linkml_completed: linkmlCompleted,
    linkml_artifacts: linkmlArtifacts,
    processed,
    failed,
    ignored,
    missing_remote: missingRemote,
    total,
  };
}

function subtractHiddenFromCounts(
  base: DriveStatusCounts,
  hiddenItems: DriveSyncItem[],
): DriveStatusCounts {
  if (!hiddenItems.length) return base;
  let pendingNew = base.pending_new;
  let pendingUpdated = base.pending_updated;
  let queued = base.queued;
  let processing = base.processing;
  let linkmlCompleted = base.linkml_completed;
  let processed = base.processed;
  let failed = base.failed;
  let ignored = base.ignored;
  let missingRemote = base.missing_remote;

  for (const it of hiddenItems) {
    switch (it.sync_status) {
      case "pending_new":
        pendingNew = Math.max(0, pendingNew - 1);
        break;
      case "pending_updated":
        pendingUpdated = Math.max(0, pendingUpdated - 1);
        break;
      case "queued":
        queued = Math.max(0, queued - 1);
        break;
      case "processing":
        processing = Math.max(0, processing - 1);
        break;
      case "linkml_completed":
        linkmlCompleted = Math.max(0, linkmlCompleted - 1);
        break;
      case "processed":
        processed = Math.max(0, processed - 1);
        break;
      case "failed":
        failed = Math.max(0, failed - 1);
        break;
      case "ignored":
        ignored = Math.max(0, ignored - 1);
        break;
      case "missing_remote":
        missingRemote = Math.max(0, missingRemote - 1);
        break;
      default:
        break;
    }
  }
  const pendingTotal = pendingNew + pendingUpdated;
  const total =
    pendingNew +
    pendingUpdated +
    queued +
    processing +
    linkmlCompleted +
    processed +
    failed +
    ignored +
    missingRemote;
  return {
    ...base,
    pending_new: pendingNew,
    pending_updated: pendingUpdated,
    pending_total: pendingTotal,
    queued,
    processing,
    linkml_completed: linkmlCompleted,
    processed,
    failed,
    ignored,
    missing_remote: missingRemote,
    total,
  };
}

export const useDriveStore = defineStore("drive", () => {
  const { pick } = useI18n();
  const toast = useToast();

  const initialWatchCache = readCachedActiveWatch();

  const status = ref<DriveStatusResponse | null>(null);
  const watches = ref<DriveWatchConfig[]>([]);
  const items = ref<DriveSyncItem[]>([]);

  const activeWatchId = ref<string>(initialWatchCache?.watchId ?? "");
  const lastWatchMeta = ref<{ folderId: string; folderName: string }>({
    folderId: initialWatchCache?.folderId ?? "",
    folderName: initialWatchCache?.folderName ?? "",
  });
  const statusFilter = ref<string>("all");
  const searchQuery = ref<string>("");

  const loading = ref(false);
  const scanning = ref(false);
  const syncingLinkML = ref(false);
  const startingJob = ref(false);
  const actionBusy = ref(false);
  const rowBusyIds = ref<string[]>([]);
  const retryingImportIds = ref<string[]>([]);
  const pollingViewActive = ref(false);

  const trackedJob = ref<DriveSyncJob | null>(null);
  const globalPendingCount = ref<number>(0);

  let statusRequestSeq = 0;
  let watchesRequestSeq = 0;
  let itemsRequestSeq = 0;
  let ensureWatchPromise: Promise<DriveWatchConfig | null> | null = null;

  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let pollingJobId: string | null = null;
  let pollingInFlight = false;
  let pollErrorCount = 0;

  function clearStaleActiveWatch(staleWatchId?: string): void {
    const target = staleWatchId?.trim();
    if (target && activeWatchId.value !== target) {
      return;
    }
    activeWatchId.value = "";
    lastWatchMeta.value = { folderId: "", folderName: "" };
    writeCachedActiveWatch(null);
  }

  watch(activeWatchId, (nextId) => {
    const matched = nextId ? watches.value.find((w) => w.id === nextId) : undefined;
    if (matched) {
      lastWatchMeta.value = {
        folderId: matched.resolved_folder_id || lastWatchMeta.value.folderId,
        folderName: matched.name || lastWatchMeta.value.folderName,
      };
      writeCachedActiveWatch({
        watchId: matched.id,
        folderId: lastWatchMeta.value.folderId,
        folderName: lastWatchMeta.value.folderName,
      });
    } else if (!nextId) {
      if (!lastWatchMeta.value.folderId && !lastWatchMeta.value.folderName) {
        writeCachedActiveWatch(null);
      } else {
        // User explicitly switched to "All Sync Folders"
        writeCachedActiveWatch({
          watchId: "",
          folderId: lastWatchMeta.value.folderId,
          folderName: lastWatchMeta.value.folderName,
        });
      }
    } else {
      writeCachedActiveWatch({
        watchId: nextId,
        folderId: lastWatchMeta.value.folderId,
        folderName: lastWatchMeta.value.folderName,
      });
    }
  });

  const counts = computed<DriveStatusCounts>(() => normalizeCounts(status.value?.counts));
  const pendingCount = computed<number>(() => globalPendingCount.value);
  const activeJob = computed<DriveSyncJob | null>(() => {
    if (trackedJob.value && trackedJob.value.status === "running") {
      return trackedJob.value;
    }
    if (status.value?.active_job && status.value.active_job.status === "running") {
      return status.value.active_job;
    }
    return null;
  });
  const recentJob = computed<DriveSyncJob | null>(
    () => trackedJob.value ?? status.value?.recent_job ?? null,
  );
  const isJobRunning = computed<boolean>(() => Boolean(activeJob.value));
  const isAnyActionBusy = computed<boolean>(
    () => actionBusy.value || startingJob.value || scanning.value || syncingLinkML.value,
  );

  function isRowBusy(id: string): boolean {
    return rowBusyIds.value.includes(id);
  }

  function markRowBusy(id: string, busy: boolean): void {
    if (!id) return;
    if (busy) {
      if (!rowBusyIds.value.includes(id)) {
        rowBusyIds.value = [...rowBusyIds.value, id];
      }
    } else {
      rowBusyIds.value = rowBusyIds.value.filter((item) => item !== id);
    }
  }

  async function withActionLock<T>(fn: () => Promise<T>): Promise<T | undefined> {
    if (actionBusy.value) return undefined;
    actionBusy.value = true;
    try {
      return await fn();
    } finally {
      actionBusy.value = false;
    }
  }

  async function withRowBusy<T>(id: string, fn: () => Promise<T>): Promise<T | undefined> {
    if (isRowBusy(id)) return undefined;
    markRowBusy(id, true);
    try {
      return await fn();
    } finally {
      markRowBusy(id, false);
    }
  }

  function isDocumentVisible(): boolean {
    return typeof document === "undefined" || document.visibilityState !== "hidden";
  }

  function setPollingViewActive(active: boolean): void {
    pollingViewActive.value = active;
    if (!active && !isJobRunning.value) {
      stopPolling();
    } else if (active && activeJob.value) {
      ensurePolling(activeJob.value.id);
    }
  }

  async function fetchStatus(): Promise<DriveStatusResponse | null> {
    const seq = ++statusRequestSeq;
    try {
      const watchId = activeWatchId.value || null;
      let filteredRes: DriveStatusResponse;
      let globalRes: DriveStatusResponse;
      if (watchId) {
        try {
          [filteredRes, globalRes] = await Promise.all([
            driveApi.getStatus(watchId),
            driveApi.getStatus(null),
          ]);
        } catch (err) {
          if (isNotFoundError(err)) {
            clearStaleActiveWatch(watchId);
            filteredRes = await driveApi.getStatus(null);
            globalRes = filteredRes;
          } else {
            throw err;
          }
        }
      } else {
        filteredRes = await driveApi.getStatus(null);
        globalRes = filteredRes;
      }

      if (seq !== statusRequestSeq) {
        return null;
      }

      const normalizedFiltered: DriveStatusResponse = {
        ...filteredRes,
        counts: normalizeCounts(filteredRes.counts),
      };
      const normalizedGlobalCounts = normalizeCounts(globalRes.counts);

      status.value = normalizedFiltered;
      // 严格取 pending_total（不含 linkml_completed 与 linkml_artifact）
      globalPendingCount.value = normalizedGlobalCounts.pending_total;

      const serverActiveJob = globalRes.active_job ?? filteredRes.active_job;
      if (serverActiveJob && serverActiveJob.status === "running") {
        trackedJob.value = serverActiveJob;
        if (pollingViewActive.value && isDocumentVisible()) {
          ensurePolling(serverActiveJob.id);
        }
      } else if (serverActiveJob === null && trackedJob.value?.status === "running") {
        trackedJob.value = null;
        stopPolling();
      }
      return normalizedFiltered;
    } catch {
      return null;
    }
  }

  async function fetchWatches(preferredFolderId?: string): Promise<DriveWatchConfig[]> {
    const seq = ++watchesRequestSeq;
    const list = await driveApi.listWatches(false);
    if (seq !== watchesRequestSeq) {
      return watches.value;
    }
    watches.value = list;
    const cached = readCachedActiveWatch();

    if (!watches.value.length) {
      if (activeWatchId.value || cached?.watchId) {
        clearStaleActiveWatch();
      }
      return watches.value;
    }

    const authStore = useAuthStore();
    const boundFolderId = (
      preferredFolderId ??
      (authStore.isDriveStorageBound ? authStore.storageProfile?.driveFolderId ?? "" : "")
    ).trim();

    // Priority 1: Watch matching the user's configured sync directory (Single Source of Truth)
    if (boundFolderId) {
      const boundWatch = watches.value.find((w) => matchesWatchFolder(w, boundFolderId));
      if (boundWatch) {
        activeWatchId.value = boundWatch.id;
        lastWatchMeta.value = {
          folderId: boundWatch.resolved_folder_id || boundFolderId,
          folderName: boundWatch.name || lastWatchMeta.value.folderName,
        };
        writeCachedActiveWatch({
          watchId: boundWatch.id,
          folderId: lastWatchMeta.value.folderId,
          folderName: lastWatchMeta.value.folderName,
        });
        return watches.value;
      }
    }

    // Priority 2: Existing valid selected or cached activeWatchId
    const candidateId = activeWatchId.value || cached?.watchId || "";
    if (candidateId) {
      const exact = watches.value.find((w) => w.id === candidateId);
      if (exact) {
        activeWatchId.value = exact.id;
        lastWatchMeta.value = {
          folderId: exact.resolved_folder_id || lastWatchMeta.value.folderId,
          folderName: exact.name || lastWatchMeta.value.folderName,
        };
        writeCachedActiveWatch({
          watchId: exact.id,
          folderId: lastWatchMeta.value.folderId,
          folderName: lastWatchMeta.value.folderName,
        });
        return watches.value;
      }
      const cachedFolderId = lastWatchMeta.value.folderId || cached?.folderId || "";
      const byCachedFolder = cachedFolderId
        ? watches.value.find((w) => matchesWatchFolder(w, cachedFolderId))
        : undefined;
      if (byCachedFolder) {
        activeWatchId.value = byCachedFolder.id;
        return watches.value;
      }
      clearStaleActiveWatch(candidateId);
    }

    // Priority 3: Single configured watch if watches.length === 1; else ""
    if (watches.value.length === 1) {
      activeWatchId.value = watches.value[0].id;
    } else {
      activeWatchId.value = "";
    }
    return watches.value;
  }

  async function ensureBoundFolderWatch(authStore: AuthStoreLike): Promise<DriveWatchConfig | null> {
    if (!authStore.authReady) return null;
    const folderId = (authStore.storageProfile?.driveFolderId ?? "").trim();
    const folderName = (authStore.storageProfile?.driveFolderName ?? "").trim();
    const folderUrl = (authStore.storageProfile?.driveFolderUrl ?? "").trim();
    if (!authStore.isDriveStorageActive || !folderId) return null;

    const existingLocal = watches.value.find((w) => matchesWatchFolder(w, folderId));
    if (existingLocal) {
      if (activeWatchId.value !== existingLocal.id) {
        activeWatchId.value = existingLocal.id;
      }
      return existingLocal;
    }

    if (ensureWatchPromise) {
      return ensureWatchPromise;
    }

    ensureWatchPromise = (async () => {
      try {
        // First fetch watches; X-DocTor-Drive-Folder-Id header triggers backend auto-restore on cold start
        await fetchWatches(folderId);
        let matched = watches.value.find((w) => matchesWatchFolder(w, folderId));
        if (matched) {
          if (activeWatchId.value !== matched.id) {
            activeWatchId.value = matched.id;
          }
          return matched;
        }

        // Only trigger remote sync if we currently hold a valid OAuth Drive token
        if (!authStore.hasValidDriveToken) {
          return null;
        }

        await driveApi.syncUserStorage({
          folder_id: folderId,
          folder_name: folderName || undefined,
          folder_url: folderUrl || undefined,
          wait: false,
        });
        await fetchWatches(folderId);
        matched = watches.value.find((w) => matchesWatchFolder(w, folderId));
        if (matched) {
          activeWatchId.value = matched.id;
        }
        return matched ?? null;
      } catch {
        return null;
      } finally {
        ensureWatchPromise = null;
      }
    })();

    return ensureWatchPromise;
  }

  async function fetchItems(
    options?: {
      status?: string | null;
      include_artifacts?: boolean;
    },
    allowWatchFallback = true,
  ): Promise<DriveSyncItem[]> {
    const seq = ++itemsRequestSeq;
    const watchId = activeWatchId.value || null;
    const rawStatus = options?.status ?? statusFilter.value;
    const effectiveStatus = rawStatus === "linkml_artifact" ? "all" : rawStatus;

    let rawItems: DriveSyncItem[];
    let nextCounts: DriveStatusCounts;

    try {
      if (effectiveStatus === "in_progress") {
        // 后端契约分别支持 queued 与 processing，合并去重以支持「队列与处理中」统一筛选
        const [queuedRes, processingRes] = await Promise.all([
          driveApi.listItems({
            watch_id: watchId,
            status: "queued",
            include_artifacts: false,
            q: searchQuery.value,
            limit: 500,
          }),
          driveApi.listItems({
            watch_id: watchId,
            status: "processing",
            include_artifacts: false,
            q: searchQuery.value,
            limit: 500,
          }),
        ]);
        if (seq !== itemsRequestSeq) {
          return items.value;
        }
        const dedup = new Map<string, DriveSyncItem>();
        for (const it of [...processingRes.data, ...queuedRes.data]) {
          dedup.set(it.id, it);
        }
        rawItems = Array.from(dedup.values());
        nextCounts = normalizeCounts(processingRes.counts ?? queuedRes.counts);
      } else {
        const res = await driveApi.listItems({
          watch_id: watchId,
          status: effectiveStatus,
          include_artifacts: false,
          q: searchQuery.value,
          limit: 500,
        });
        if (seq !== itemsRequestSeq) {
          return items.value;
        }
        rawItems = res.data;
        nextCounts = normalizeCounts(res.counts);
      }
    } catch (err) {
      if (watchId && allowWatchFallback && isNotFoundError(err)) {
        clearStaleActiveWatch(watchId);
        return fetchItems(options, false);
      }
      throw err;
    }

    const nextItems = rawItems.filter(isVisibleSourceItem);
    const hiddenItems = rawItems.filter((it) => !isVisibleSourceItem(it));
    const adjustedCounts = subtractHiddenFromCounts(nextCounts, hiddenItems);

    items.value = nextItems;
    if (status.value) {
      status.value = { ...status.value, counts: adjustedCounts };
    }
    if (!watchId) {
      globalPendingCount.value = adjustedCounts.pending_total;
    }
    return nextItems;
  }

  async function refreshAll(): Promise<void> {
    loading.value = true;
    try {
      await Promise.all([fetchStatus(), fetchWatches(), fetchItems()]);
    } finally {
      loading.value = false;
    }
  }

  async function refreshLinkedStores(): Promise<void> {
    const docsStore = useDocumentsStore();
    const ontologyStore = useOntologyStore();
    const wikiStore = useWikiStore();
    await Promise.all([docsStore.fetchAll(), ontologyStore.fetchAll(), wikiStore.fetchAll()]);
  }

  function announceFinishedJob(job: DriveSyncJob): void {
    const revText =
      job.ontology_revision_after !== job.ontology_revision_before
        ? ` · 本体版本 #${job.ontology_revision_before} → #${job.ontology_revision_after}`
        : "";
    if (job.status === "completed") {
      toast.success(
        pick(
          `处理完成：已入库并剖析 ${job.completed_items}/${job.total_items} 篇文档${revText}`,
          `Processed ${job.completed_items}/${job.total_items} documents${revText}`,
        ),
      );
    } else if (job.status === "partial_failed") {
      toast.info(
        pick(
          `部分完成：成功 ${job.completed_items} 篇，失败 ${job.failed_items} 篇${revText}`,
          `Partial: ${job.completed_items} succeeded, ${job.failed_items} failed${revText}`,
        ),
      );
    } else if (job.status === "cancelled") {
      toast.info(
        pick(
          `已停止处理任务（已完成 ${job.completed_items}/${job.total_items} 篇）`,
          `Cancelled job (${job.completed_items}/${job.total_items} completed)`,
        ),
      );
    } else if (job.status === "failed") {
      toast.error(
        pick(
          `处理失败：${job.error || `${job.failed_items} 篇文档异常`}`,
          `Processing failed: ${job.error || `${job.failed_items} items failed`}`,
        ),
      );
    }
  }

  function stopPolling(): void {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    pollingJobId = null;
    pollErrorCount = 0;
  }

  function ensurePolling(jobId: string): void {
    if (pollTimer !== null && pollingJobId === jobId) return;
    if (pollTimer !== null) {
      stopPolling();
    }
    pollingJobId = jobId;
    pollErrorCount = 0;
    pollTimer = setInterval(async () => {
      if (pollingInFlight) return;
      if (!isDocumentVisible()) return;
      if (!pollingViewActive.value) {
        stopPolling();
        return;
      }
      pollingInFlight = true;
      const statusSeqSnapshot = statusRequestSeq;
      try {
        const watchId = activeWatchId.value || null;
        const [job, filteredStatus, globalStatus] = await Promise.all([
          driveApi.getJob(jobId),
          driveApi.getStatus(watchId),
          watchId ? driveApi.getStatus(null) : Promise.resolve(null),
          fetchItems(),
        ]);
        pollErrorCount = 0;
        trackedJob.value = job;
        if (statusSeqSnapshot === statusRequestSeq) {
          const normalizedFiltered: DriveStatusResponse = {
            ...filteredStatus,
            counts: normalizeCounts(filteredStatus.counts),
          };
          const normalizedGlobalCounts = normalizeCounts((globalStatus ?? filteredStatus).counts);
          status.value = normalizedFiltered;
          globalPendingCount.value = normalizedGlobalCounts.pending_total;
        }
        if (job.status !== "running") {
          stopPolling();
          await Promise.all([fetchStatus(), fetchWatches(), fetchItems(), refreshLinkedStores()]);
          announceFinishedJob(job);
        }
      } catch {
        pollErrorCount += 1;
        if (pollErrorCount >= 3) {
          stopPolling();
          if (trackedJob.value?.status === "running") {
            trackedJob.value = null;
          }
          await fetchStatus();
        }
      } finally {
        pollingInFlight = false;
      }
    }, POLL_INTERVAL_MS);
  }

  function isRetryingImport(id: string): boolean {
    return retryingImportIds.value.includes(id);
  }

  function markRetryingImport(id: string, busy: boolean): void {
    if (!id) return;
    if (busy) {
      if (!retryingImportIds.value.includes(id)) {
        retryingImportIds.value = [...retryingImportIds.value, id];
      }
    } else {
      retryingImportIds.value = retryingImportIds.value.filter((item) => item !== id);
    }
  }

  function formatScanSummary(res: DriveScanResponse): string {
    const zhParts = [
      `发现 ${res.total_discovered} 项`,
      `新文档 ${res.pending_new}`,
      `已更新 ${res.pending_updated}`,
    ];
    const enParts = [
      `${res.total_discovered} discovered`,
      `${res.pending_new} new`,
      `${res.pending_updated} updated`,
    ];
    if (res.missing_remote > 0) {
      zhParts.push(`已移除 ${res.missing_remote}`);
      enParts.push(`${res.missing_remote} removed`);
    }
    const autoImported = res.auto_imported_count ?? 0;
    const autoFailed = res.auto_import_failed_count ?? 0;
    if (autoImported > 0) {
      zhParts.push(`自动导入本体 ${autoImported}`);
      enParts.push(`${autoImported} auto-imported`);
    }
    if (autoFailed > 0) {
      zhParts.push(`导入失败 ${autoFailed}`);
      enParts.push(`${autoFailed} import failed`);
    }
    return pick(zhParts.join(" · "), enParts.join(" · "));
  }

  async function scanNow(
    watchId?: string | null,
    autoProcess?: boolean | null,
    autoImportLinkML?: boolean,
  ): Promise<DriveScanResponse> {
    scanning.value = true;
    try {
      const targetWatch = watchId !== undefined ? watchId : activeWatchId.value || null;
      const res = await driveApi.scan({
        watch_id: targetWatch,
        auto_process: autoProcess ?? null,
        auto_import_linkml: autoImportLinkML,
      });
      await Promise.all([fetchStatus(), fetchWatches(), fetchItems()]);
      if ((res.auto_imported_count ?? 0) > 0) {
        await refreshLinkedStores();
      }
      if (res.auto_job) {
        trackedJob.value = res.auto_job;
        if (res.auto_job.status === "running") {
          ensurePolling(res.auto_job.id);
        } else {
          await refreshLinkedStores();
          announceFinishedJob(res.auto_job);
        }
      }
      return res;
    } finally {
      scanning.value = false;
    }
  }

  async function syncLinkMLFromDrive(options?: {
    folderId?: string;
    folderName?: string;
    watchId?: string | null;
    fileIds?: string[];
    forceReimport?: boolean;
  }): Promise<DriveLinkMLSyncResponse> {
    if (syncingLinkML.value) {
      throw new Error(pick("正在同步 LinkML 模型，请稍候。", "LinkML sync is already in progress."));
    }
    syncingLinkML.value = true;
    try {
      const authStore = useAuthStore();
      const targetWatchId =
        options?.watchId !== undefined ? options.watchId : activeWatchId.value || null;
      const matchedWatch = targetWatchId
        ? watches.value.find((w) => w.id === targetWatchId)
        : undefined;
      const resolvedFolderId = (
        options?.folderId ||
        matchedWatch?.resolved_folder_id ||
        authStore.storageProfile?.driveFolderId ||
        ""
      ).trim();
      const resolvedFolderName = (
        options?.folderName ||
        matchedWatch?.name ||
        authStore.storageProfile?.driveFolderName ||
        ""
      ).trim();

      const res = await driveApi.syncLinkML({
        folder_id: resolvedFolderId || undefined,
        folder_name: resolvedFolderName || undefined,
        watch_id: targetWatchId || undefined,
        file_ids: options?.fileIds,
        include_subfolders: true,
        force_reimport: options?.forceReimport ?? false,
      });

      await Promise.all([
        fetchStatus(),
        fetchWatches(resolvedFolderId || undefined),
        fetchItems(),
        refreshLinkedStores(),
      ]);
      return res;
    } finally {
      syncingLinkML.value = false;
    }
  }

  async function importItemLinkML(itemId: string) {
    return withRowBusy(itemId, async () => {
      markRetryingImport(itemId, true);
      try {
        const res = await driveApi.importItemLinkML(itemId);
        await Promise.all([fetchStatus(), fetchItems(), refreshLinkedStores()]);
        const imported = res.import_result;
        toast.success(
          pick(
            `已导入「${res.item.name}」：${imported.object_types_upserted} 类 · ${imported.entities_upserted} 实体 · ${imported.links_upserted} 关系`,
            `Imported '${res.item.name}': ${imported.object_types_upserted} types · ${imported.entities_upserted} entities · ${imported.links_upserted} links`,
          ),
        );
        return res;
      } catch (err) {
        await Promise.all([fetchStatus(), fetchItems()]);
        const msg = err instanceof Error ? err.message : String(err);
        toast.error(pick(`导入失败：${msg}`, `Import failed: ${msg}`));
        throw err;
      } finally {
        markRetryingImport(itemId, false);
      }
    });
  }

  async function startProcessing(options?: {
    itemIds?: string[];
    retryFailed?: boolean;
  }): Promise<DriveSyncJob> {
    if (startingJob.value || actionBusy.value) {
      throw new Error(pick("已有正在执行的操作，请稍候再试。", "Another action is already in progress."));
    }
    startingJob.value = true;
    actionBusy.value = true;
    try {
      const job = await driveApi.startProcessing({
        watch_id: activeWatchId.value || null,
        item_ids: options?.itemIds,
        include_updated: true,
        retry_failed: options?.retryFailed ?? false,
        wait: false,
      });
      trackedJob.value = job;
      await Promise.all([fetchStatus(), fetchItems()]);
      if (job.total_items === 0) {
        toast.info(
          pick("当前没有待处理的云端原文档或变更文档", "No pending Drive documents to process"),
        );
        return job;
      }
      if (job.status === "running") {
        ensurePolling(job.id);
      } else {
        await Promise.all([fetchWatches(), refreshLinkedStores()]);
        announceFinishedJob(job);
      }
      return job;
    } finally {
      startingJob.value = false;
      actionBusy.value = false;
    }
  }

  async function cancelActiveJob(): Promise<void> {
    const job = activeJob.value;
    if (!job || actionBusy.value) return;
    actionBusy.value = true;
    try {
      const cancelled = await driveApi.cancelJob(job.id);
      trackedJob.value = cancelled;
      stopPolling();
      await Promise.all([fetchStatus(), fetchItems()]);
    } finally {
      actionBusy.value = false;
    }
  }

  return {
    status,
    watches,
    items,
    activeWatchId,
    lastWatchMeta,
    statusFilter,
    searchQuery,
    loading,
    scanning,
    syncingLinkML,
    startingJob,
    actionBusy,
    rowBusyIds,
    retryingImportIds,
    pollingViewActive,
    isAnyActionBusy,
    counts,
    globalPendingCount,
    pendingCount,
    activeJob,
    recentJob,
    isJobRunning,
    isRowBusy,
    isRetryingImport,
    withActionLock,
    withRowBusy,
    setPollingViewActive,
    fetchStatus,
    fetchWatches,
    clearStaleActiveWatch,
    ensureBoundFolderWatch,
    fetchItems,
    refreshAll,
    refreshLinkedStores,
    formatScanSummary,
    scanNow,
    syncLinkMLFromDrive,
    importItemLinkML,
    startProcessing,
    cancelActiveJob,
    stopPolling,
  };
});
