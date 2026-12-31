import { computed, ref } from "vue";
import { defineStore } from "pinia";
import { driveApi } from "@/api/modules/drive";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useDocumentsStore } from "@/stores/documents";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import type {
  DriveScanResponse,
  DriveStatusCounts,
  DriveStatusResponse,
  DriveSyncItem,
  DriveSyncJob,
  DriveWatchConfig,
} from "@/types/api";

const POLL_INTERVAL_MS = 1800;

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

export const useDriveStore = defineStore("drive", () => {
  const { pick } = useI18n();
  const toast = useToast();

  const status = ref<DriveStatusResponse | null>(null);
  const watches = ref<DriveWatchConfig[]>([]);
  const items = ref<DriveSyncItem[]>([]);

  const activeWatchId = ref<string>("");
  const statusFilter = ref<string>("all");
  const searchQuery = ref<string>("");

  const loading = ref(false);
  const scanning = ref(false);
  const startingJob = ref(false);
  const actionBusy = ref(false);
  const rowBusyIds = ref<string[]>([]);
  const pollingViewActive = ref(false);

  const trackedJob = ref<DriveSyncJob | null>(null);
  const globalPendingCount = ref<number>(0);

  let statusRequestSeq = 0;
  let watchesRequestSeq = 0;
  let itemsRequestSeq = 0;

  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let pollingJobId: string | null = null;
  let pollingInFlight = false;
  let pollErrorCount = 0;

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
    () => actionBusy.value || startingJob.value || scanning.value,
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
        [filteredRes, globalRes] = await Promise.all([
          driveApi.getStatus(watchId),
          driveApi.getStatus(null),
        ]);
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

  async function fetchWatches(): Promise<DriveWatchConfig[]> {
    const seq = ++watchesRequestSeq;
    const list = await driveApi.listWatches(false);
    if (seq !== watchesRequestSeq) {
      return watches.value;
    }
    watches.value = list;
    if (activeWatchId.value && !watches.value.some((w) => w.id === activeWatchId.value)) {
      activeWatchId.value = "";
    }
    return watches.value;
  }

  async function fetchItems(options?: {
    status?: string | null;
    include_artifacts?: boolean;
  }): Promise<DriveSyncItem[]> {
    const seq = ++itemsRequestSeq;
    const watchId = activeWatchId.value || null;
    const effectiveStatus = options?.status ?? statusFilter.value;
    const includeArtifacts =
      options?.include_artifacts === true ||
      effectiveStatus === "linkml_artifact" ||
      effectiveStatus === "all_with_artifacts";

    let nextItems: DriveSyncItem[];
    let nextCounts: DriveStatusCounts;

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
      nextItems = Array.from(dedup.values());
      nextCounts = normalizeCounts(processingRes.counts ?? queuedRes.counts);
    } else {
      const res = await driveApi.listItems({
        watch_id: watchId,
        status: effectiveStatus,
        include_artifacts: includeArtifacts,
        q: searchQuery.value,
        limit: 500,
      });
      if (seq !== itemsRequestSeq) {
        return items.value;
      }
      nextItems = res.data;
      nextCounts = normalizeCounts(res.counts);
    }

    items.value = nextItems;
    if (status.value) {
      status.value = { ...status.value, counts: nextCounts };
    }
    if (!watchId) {
      globalPendingCount.value = nextCounts.pending_total;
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

  async function scanNow(
    watchId?: string | null,
    autoProcess?: boolean | null,
  ): Promise<DriveScanResponse> {
    scanning.value = true;
    try {
      const targetWatch = watchId !== undefined ? watchId : activeWatchId.value || null;
      const res = await driveApi.scan({
        watch_id: targetWatch,
        auto_process: autoProcess ?? null,
      });
      await Promise.all([fetchStatus(), fetchWatches(), fetchItems()]);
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
    statusFilter,
    searchQuery,
    loading,
    scanning,
    startingJob,
    actionBusy,
    rowBusyIds,
    pollingViewActive,
    isAnyActionBusy,
    counts,
    globalPendingCount,
    pendingCount,
    activeJob,
    recentJob,
    isJobRunning,
    isRowBusy,
    withActionLock,
    withRowBusy,
    setPollingViewActive,
    fetchStatus,
    fetchWatches,
    fetchItems,
    refreshAll,
    refreshLinkedStores,
    scanNow,
    startProcessing,
    cancelActiveJob,
    stopPolling,
  };
});
