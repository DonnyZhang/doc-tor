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

const EMPTY_COUNTS: DriveStatusCounts = {
  pending_new: 0,
  pending_updated: 0,
  pending_total: 0,
  queued: 0,
  processing: 0,
  processed: 0,
  failed: 0,
  ignored: 0,
  missing_remote: 0,
  total: 0,
};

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

  const trackedJob = ref<DriveSyncJob | null>(null);
  const globalPendingCount = ref<number>(0);
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let pollingJobId: string | null = null;
  let pollingInFlight = false;
  let pollErrorCount = 0;

  const counts = computed<DriveStatusCounts>(() => status.value?.counts ?? EMPTY_COUNTS);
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

  async function fetchStatus() {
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

      status.value = filteredRes;
      globalPendingCount.value = globalRes.counts.pending_total;

      const serverActiveJob = globalRes.active_job ?? filteredRes.active_job;
      if (serverActiveJob && serverActiveJob.status === "running") {
        trackedJob.value = serverActiveJob;
        ensurePolling(serverActiveJob.id);
      } else if (serverActiveJob === null && trackedJob.value?.status === "running") {
        trackedJob.value = null;
        stopPolling();
      }
      return filteredRes;
    } catch {
      return null;
    }
  }

  async function fetchWatches() {
    watches.value = await driveApi.listWatches(false);
    if (activeWatchId.value && !watches.value.some((w) => w.id === activeWatchId.value)) {
      activeWatchId.value = "";
    }
    return watches.value;
  }

  async function fetchItems() {
    const watchId = activeWatchId.value || null;
    const res = await driveApi.listItems({
      watch_id: watchId,
      status: statusFilter.value,
      q: searchQuery.value,
      limit: 500,
    });
    items.value = res.data;
    if (status.value) {
      status.value = { ...status.value, counts: res.counts };
    }
    if (!watchId) {
      globalPendingCount.value = res.counts.pending_total;
    }
    return res.data;
  }

  async function refreshAll() {
    loading.value = true;
    try {
      await Promise.all([fetchStatus(), fetchWatches(), fetchItems()]);
    } finally {
      loading.value = false;
    }
  }

  async function refreshLinkedStores() {
    const docsStore = useDocumentsStore();
    const ontologyStore = useOntologyStore();
    const wikiStore = useWikiStore();
    await Promise.all([docsStore.fetchAll(), ontologyStore.fetchAll(), wikiStore.fetchAll()]);
  }

  function announceFinishedJob(job: DriveSyncJob) {
    const revText =
      job.ontology_revision_after !== job.ontology_revision_before
        ? ` · Ontology Rev #${job.ontology_revision_before} → #${job.ontology_revision_after}`
        : "";
    if (job.status === "completed") {
      toast.success(
        pick(
          `自动处理完成：已入库并剖析 ${job.completed_items}/${job.total_items} 篇文档${revText}`,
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

  function stopPolling() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    pollingJobId = null;
    pollErrorCount = 0;
  }

  function ensurePolling(jobId: string) {
    if (pollTimer !== null && pollingJobId === jobId) return;
    if (pollTimer !== null) {
      stopPolling();
    }
    pollingJobId = jobId;
    pollErrorCount = 0;
    pollTimer = setInterval(async () => {
      if (pollingInFlight) return;
      pollingInFlight = true;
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
        status.value = filteredStatus;
        globalPendingCount.value = (globalStatus ?? filteredStatus).counts.pending_total;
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
    }, 500);
  }

  async function scanNow(watchId?: string | null): Promise<DriveScanResponse> {
    scanning.value = true;
    try {
      const targetWatch = watchId !== undefined ? watchId : activeWatchId.value || null;
      const res = await driveApi.scan({ watch_id: targetWatch });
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
    startingJob.value = true;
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
        toast.info(pick("当前没有待处理的云端新文档或变更文档", "No pending Drive documents to process"));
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
    }
  }

  async function cancelActiveJob() {
    const job = activeJob.value;
    if (!job) return;
    const cancelled = await driveApi.cancelJob(job.id);
    trackedJob.value = cancelled;
    await Promise.all([fetchStatus(), fetchItems()]);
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
    counts,
    globalPendingCount,
    pendingCount,
    activeJob,
    recentJob,
    isJobRunning,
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
