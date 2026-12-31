<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ApiError } from "@/api/client";
import { driveApi } from "@/api/modules/drive";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentCard from "@/components/ui/FluentCard.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDriveStore } from "@/stores/drive";
import LinkMLPreviewDrawer from "@/components/documents/LinkMLPreviewDrawer.vue";
import type {
  AgentManifestCounts,
  AgentManifestItem,
  AgentManifestResponse,
  DriveLinkMLImportResponse,
  DriveSyncItem,
  LinkMLArtifactRef,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { isInsideLinkMLDir, isTaskListFile } from "@/utils/linkmlDetect";

const AUTO_CHECK_STORAGE_KEY = "doc-tor-agent-queue-auto-check";
const AUTO_CHECK_INTERVAL_MS = 60_000;

const EMPTY_COUNTS: AgentManifestCounts = {
  pending: 0,
  processing: 0,
  completed: 0,
  imported: 0,
  failed: 0,
  total: 0,
};

const props = defineProps<{
  watchId?: string;
}>();

const emit = defineEmits<{
  (e: "dissect", target: { id: string; title: string }): void;
  (e: "imported"): void;
  (e: "openLinkmlImport", target?: { docId?: string; title?: string; watchId?: string; tab?: "import" | "protocol" }): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();
const driveStore = useDriveStore();

function readAutoCheckPref(): boolean {
  try {
    const raw = localStorage.getItem(AUTO_CHECK_STORAGE_KEY);
    if (raw === "false" || raw === "0") return false;
    if (raw === "true" || raw === "1") return true;
  } catch {
    // 忽略受限存储环境错误
  }
  return true;
}

function writeAutoCheckPref(enabled: boolean): void {
  try {
    localStorage.setItem(AUTO_CHECK_STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    // 忽略受限存储环境错误
  }
}

const manifest = ref<AgentManifestResponse | null>(null);
const expanded = ref(false);
const showAllItems = ref(false);
const autoCheckEnabled = ref<boolean>(readAutoCheckPref());
const importingDocId = ref<string | null>(null);
const globalImporting = ref(false);
const previewOpen = ref(false);
const previewItem = ref<DriveSyncItem | null>(null);
const previewArtifact = ref<LinkMLArtifactRef | null>(null);
const downloadingKey = ref("");

let autoCheckTimer: ReturnType<typeof setInterval> | null = null;
let manifestRequestSeq = 0;

/**
 * 统一目录上下文：优先跟随 DriveSyncPanel 当前选中的 watchId，
 * 仅在未选择具体目录且账号已绑定云盘存储时使用账号绑定目录，
 * 严禁静默回退到其他无关目录的 manifest.json。
 */
const selectedWatchId = computed(() => props.watchId || driveStore.activeWatchId || "");

const activeDriveFolderId = computed(() =>
  !selectedWatchId.value && authStore.isDriveStorageActive
    ? authStore.storageProfile?.driveFolderId || ""
    : "",
);

const activeDriveFolderName = computed(() =>
  !selectedWatchId.value && authStore.isDriveStorageActive
    ? authStore.storageProfile?.driveFolderName || ""
    : "",
);

const hasManifestSource = computed(() =>
  Boolean(selectedWatchId.value || activeDriveFolderId.value),
);

const activeWatch = computed(() =>
  selectedWatchId.value
    ? driveStore.watches.find((w) => w.id === selectedWatchId.value) ?? null
    : null,
);

const requiresDriveTokenForManifest = computed(() => {
  if (activeDriveFolderId.value) return true;
  if (!selectedWatchId.value) return false;
  // Unknown / not-yet-loaded watch or drive_api watch requires a valid Drive OAuth token
  if (!activeWatch.value) return true;
  return activeWatch.value.provider === "drive_api";
});

const isImportBusy = computed(
  () => globalImporting.value || Boolean(importingDocId.value) || driveStore.actionBusy,
);

const counts = computed<AgentManifestCounts>(
  () => manifest.value?.counts ?? EMPTY_COUNTS,
);

const actionableCount = computed(() => counts.value.completed + counts.value.failed);

const displayedItems = computed<AgentManifestItem[]>(() => {
  const all = (manifest.value?.items ?? []).filter((it) => {
    const src = it.source_file || "";
    if (isTaskListFile(src) || isTaskListFile(it.title || "")) return false;
    if (isInsideLinkMLDir(src)) return false;
    return true;
  });
  if (showAllItems.value) return all;
  // 默认收敛为待导入/异常条目，避免与主同步表格重叠
  return all.filter((it) => it.status === "completed" || it.status === "failed");
});

function findMatchingDriveItem(agentItem: AgentManifestItem): DriveSyncItem | null {
  if (agentItem.source_drive_file_id) {
    const byRemote = driveStore.items.find(
      (d) => d.remote_file_id === agentItem.source_drive_file_id,
    );
    if (byRemote) return byRemote;
  }
  if (agentItem.doc_id) {
    const byDoc = driveStore.items.find((d) => d.document_id === agentItem.doc_id);
    if (byDoc) return byDoc;
  }
  return null;
}

function resolveBackedArtifact(
  agentItem: AgentManifestItem,
  relPath: string,
): { driveItem: DriveSyncItem; artifact: LinkMLArtifactRef } | null {
  const cleanTarget = (relPath || "").replace(/\\/g, "/").trim().toLowerCase();
  if (!cleanTarget) return null;
  const driveItem = findMatchingDriveItem(agentItem);
  if (!driveItem) return null;
  const baseTarget = cleanTarget.split("/").filter(Boolean).pop() ?? cleanTarget;

  const structured = driveItem.linkml_artifacts ?? [];
  const exactStructured = structured.find((a) => {
    const p = (a.rel_path || "").replace(/\\/g, "/").trim().toLowerCase();
    const n = (a.name || "").trim().toLowerCase();
    return p === cleanTarget || n === baseTarget || p.endsWith(`/${baseTarget}`);
  });
  if (exactStructured) {
    return { driveItem, artifact: exactStructured };
  }

  const files = driveItem.linkml_artifact_files ?? [];
  const ids = driveItem.linkml_artifact_remote_ids ?? [];
  const idx = files.findIndex((f) => {
    const p = f.replace(/\\/g, "/").trim().toLowerCase();
    const n = p.split("/").filter(Boolean).pop() ?? p;
    return p === cleanTarget || n === baseTarget;
  });
  if (idx >= 0) {
    const matchedRel = files[idx] ?? relPath;
    const matchedName = matchedRel.replace(/\\/g, "/").split("/").filter(Boolean).pop() ?? matchedRel;
    return {
      driveItem,
      artifact: {
        remote_file_id: ids[idx] ?? "",
        name: matchedName,
        rel_path: matchedRel,
        kind: matchedName.toLowerCase().includes("schema") ? "schema" : "data",
      },
    };
  }
  return null;
}

function getAgentResultPaths(agentItem: AgentManifestItem): string[] {
  if (!agentItem.result_files) return [];
  const paths: string[] = [];
  if (agentItem.result_files.schema?.trim()) paths.push(agentItem.result_files.schema.trim());
  if (agentItem.result_files.data?.trim()) paths.push(agentItem.result_files.data.trim());
  return paths;
}

function openBackedPreview(driveItem: DriveSyncItem, artifact: LinkMLArtifactRef) {
  previewItem.value = driveItem;
  previewArtifact.value = artifact;
  previewOpen.value = true;
}

async function downloadBackedArtifact(driveItem: DriveSyncItem, artifact: LinkMLArtifactRef) {
  const refKey = (artifact.remote_file_id || artifact.rel_path || artifact.name || "").trim();
  if (!refKey) return;
  const busyKey = `${driveItem.id}:${refKey}`;
  if (downloadingKey.value === busyKey) return;
  downloadingKey.value = busyKey;
  try {
    await driveApi.downloadDriveItemArtifact(driveItem.id, refKey, artifact.name);
    toast.success(pick(`已开始下载「${artifact.name}」`, `Downloading '${artifact.name}'`));
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    toast.error(pick(`下载失败：${msg}`, `Download failed: ${msg}`));
  } finally {
    downloadingKey.value = "";
  }
}

const columns = computed<DataListColumn[]>(() => [
  { key: "doc", label: pick("文档与来源", "Document & Source"), width: "minmax(210px, 1.85fr)" },
  { key: "status", label: pick("状态", "Status"), width: "minmax(130px, 0.95fr)" },
  { key: "artifacts", label: pick("回传产物", "Return Artifacts"), width: "minmax(200px, 1.5fr)" },
  { key: "time", label: pick("时间", "Time"), width: "144px", nowrap: true },
  { key: "actions", label: pick("操作", "Actions"), width: "184px", align: "right", nowrap: true },
]);

function resolveContext(): { folder_id?: string; folder_name?: string; watch_id?: string } | null {
  if (selectedWatchId.value) {
    return { watch_id: selectedWatchId.value };
  }
  if (activeDriveFolderId.value) {
    return {
      folder_id: activeDriveFolderId.value,
      folder_name: activeDriveFolderName.value || undefined,
    };
  }
  return null;
}

async function ensureInteractiveDriveAuth(): Promise<boolean> {
  if (!activeDriveFolderId.value && activeWatch.value?.provider !== "drive_api") return true;
  if (authStore.hasValidDriveToken) return true;
  const ok = await authStore.reconnectDrive("drive");
  if (!ok) {
    toast.warning(
      pick(
        "请先完成 Google Drive 授权后再访问离线助手交接清单",
        "Please authorize Google Drive to access the offline assistant manifest.",
      ),
    );
    return false;
  }
  return true;
}

async function handleManifestWatchError(err: unknown, watchId?: string): Promise<boolean> {
  if (watchId && err instanceof ApiError && err.status === 404) {
    driveStore.clearStaleActiveWatch(watchId);
    manifest.value = null;
    await driveStore.fetchWatches().catch(() => {});
    return true;
  }
  return false;
}

function itemStatusBadge(status: string): { tone: BadgeTone; label: string } {
  switch (status) {
    case "pending":
      return { tone: "warning", label: pick("待认领", "Pending") };
    case "processing":
      return { tone: "info", label: pick("处理中", "Processing") };
    case "completed":
      return { tone: "brand", label: pick("已回传 · 待导入", "Completed · Ready") };
    case "imported":
      return { tone: "success", label: pick("已入库", "Imported") };
    case "failed":
      return { tone: "danger", label: pick("失败", "Failed") };
    default:
      return { tone: "neutral", label: status };
  }
}

function itemTimestamp(item: AgentManifestItem): { label: string; value: string } {
  if (item.imported_at) {
    return { label: pick("导入于", "Imported"), value: formatDateTime(item.imported_at) };
  }
  if (item.processed_at) {
    return { label: pick("回传于", "Returned"), value: formatDateTime(item.processed_at) };
  }
  return { label: pick("入队于", "Queued"), value: formatDateTime(item.created_at) };
}

function summarizeImportToast(res: DriveLinkMLImportResponse) {
  if (res.imported_count > 0 && res.failed_count === 0) {
    toast.success(
      pick(
        `LinkML 导入完成：成功 ${res.imported_count} 篇（扫描 ${res.scanned} 条，跳过 ${res.skipped_count} 条）`,
        `Imported ${res.imported_count} LinkML package(s) (scanned ${res.scanned}, skipped ${res.skipped_count}).`,
      ),
    );
  } else if (res.imported_count > 0 && res.failed_count > 0) {
    toast.warning(
      pick(
        `部分导入完成：成功 ${res.imported_count} 篇，失败 ${res.failed_count} 篇`,
        `Partial import: ${res.imported_count} imported, ${res.failed_count} failed.`,
      ),
    );
  } else if (res.failed_count > 0) {
    const firstErr = res.results.find((r) => r.error)?.error || "";
    toast.error(
      pick(
        `导入失败 ${res.failed_count} 篇${firstErr ? `：${firstErr}` : ""}`,
        `${res.failed_count} item(s) failed to import${firstErr ? `: ${firstErr}` : ""}`,
      ),
    );
  } else {
    toast.info(
      pick(
        `已扫描 ${res.scanned} 条清单项，暂无新的待导入 LinkML 结果`,
        `Scanned ${res.scanned} manifest item(s); no new LinkML results ready.`,
      ),
    );
  }
}

const silentFetchManifestAction = useAsyncAction(
  async () => {
    const ctx = resolveContext();
    if (!ctx) {
      manifest.value = null;
      return null;
    }
    if (requiresDriveTokenForManifest.value && !authStore.hasValidDriveToken) return null;
    const seq = ++manifestRequestSeq;
    let res: AgentManifestResponse;
    try {
      res = await driveApi.getAgentManifest({
        folder_id: ctx.folder_id,
        watch_id: ctx.watch_id,
      });
    } catch (err) {
      if (await handleManifestWatchError(err, ctx.watch_id)) {
        return null;
      }
      throw err;
    }
    if (seq !== manifestRequestSeq) return null;
    manifest.value = res;
    if (res.counts.completed > 0 || res.counts.failed > 0) {
      expanded.value = true;
    }
    return res;
  },
  { silentError: true },
);

const refreshManifestAction = useAsyncAction(async () => {
  const ctx = resolveContext();
  if (!ctx) {
    toast.warning(
      pick(
        "请在上方选择具体同步目录或绑定 Google Drive 存储目录",
        "Select a specific sync folder above or bind a Google Drive folder first.",
      ),
    );
    return;
  }
  if (!(await ensureInteractiveDriveAuth())) return;
  const seq = ++manifestRequestSeq;
  let res: AgentManifestResponse;
  try {
    res = await driveApi.getAgentManifest({
      folder_id: ctx.folder_id,
      watch_id: ctx.watch_id,
    });
  } catch (err) {
    if (await handleManifestWatchError(err, ctx.watch_id)) {
      toast.info(
        pick(
          "所选同步目录已不存在，已自动刷新目录列表。",
          "Selected sync folder no longer exists; refreshed watch list.",
        ),
      );
      return;
    }
    throw err;
  }
  if (seq !== manifestRequestSeq) return;
  manifest.value = res;
  toast.success(
    pick(
      `交接清单已刷新：待导入 ${res.counts.completed} · 失败 ${res.counts.failed} · 共 ${res.counts.total} 项`,
      `Manifest refreshed: ${res.counts.completed} ready, ${res.counts.failed} failed, ${res.counts.total} total.`,
    ),
  );
});

const syncProtocolAction = useAsyncAction(async () => {
  const ctx = resolveContext();
  if (!ctx) {
    toast.warning(
      pick(
        "请先选择具体同步目录或绑定 Google Drive 存储目录后再同步协议",
        "Please select a sync folder or bind Google Drive before syncing protocol.",
      ),
    );
    return;
  }
  if (!(await ensureInteractiveDriveAuth())) return;
  const res = await driveApi.syncAgentProtocol({
    folder_id: ctx.folder_id,
    folder_name: ctx.folder_name,
    watch_id: ctx.watch_id,
  });
  toast.success(
    res.unchanged
      ? pick(`${res.filename} 已是最新版本`, `${res.filename} is already up to date.`)
      : pick(`已将 ${res.filename} 同步至 Google Drive 根目录`, `Synced ${res.filename} to Drive root.`),
  );
  await silentFetchManifestAction.run();
});

const importAllAction = useAsyncAction(async () => {
  if (isImportBusy.value) return;
  const ctx = resolveContext();
  if (!ctx) {
    toast.warning(
      pick(
        "请先选择具体同步目录或绑定 Google Drive 存储目录",
        "Please select a sync folder or bind a Google Drive folder first.",
      ),
    );
    return;
  }
  if (!(await ensureInteractiveDriveAuth())) return;
  globalImporting.value = true;
  try {
    const res = await driveStore.withActionLock(() =>
      driveApi.importDriveLinkML({
        folder_id: ctx.folder_id,
        watch_id: ctx.watch_id,
      }),
    );
    if (!res) return;
    summarizeImportToast(res);
    await silentFetchManifestAction.run();
    if (res.imported_count > 0) {
      emit("imported");
    }
  } finally {
    globalImporting.value = false;
  }
});

const importSingleAction = useAsyncAction(
  async (item: AgentManifestItem, forceReimport: boolean = false) => {
    if (isImportBusy.value) return;
    if (item.status === "imported" && forceReimport) {
      const confirmed = window.confirm(
        pick(
          `文档「${item.title || item.doc_id}」已导入本体库，确认重新导入吗？`,
          `'${item.title || item.doc_id}' is already imported. Re-import it?`,
        ),
      );
      if (!confirmed) return;
    }
    const ctx = resolveContext();
    if (!ctx) return;
    if (!(await ensureInteractiveDriveAuth())) return;
    importingDocId.value = item.doc_id;
    try {
      const res = await driveStore.withActionLock(() =>
        driveApi.importDriveLinkML({
          folder_id: ctx.folder_id,
          watch_id: ctx.watch_id,
          doc_ids: [item.doc_id],
          force_reimport: forceReimport,
        }),
      );
      if (!res) return;
      summarizeImportToast(res);
      await silentFetchManifestAction.run();
      if (res.imported_count > 0) {
        emit("imported");
      }
    } finally {
      importingDocId.value = null;
    }
  },
);

function openManualDrawer(tab: "import" | "protocol", item?: AgentManifestItem) {
  emit("openLinkmlImport", {
    tab,
    docId: item?.doc_id,
    title: item?.title,
    watchId: selectedWatchId.value || undefined,
  });
}

function onOfflineQueueModeToggle(checked: boolean) {
  authStore.setOfflineAgentQueueMode(checked);
}

function onAutoCheckToggle(checked: boolean) {
  autoCheckEnabled.value = checked;
  writeAutoCheckPref(checked);
}

function stopAutoCheckInterval() {
  if (autoCheckTimer !== null) {
    clearInterval(autoCheckTimer);
    autoCheckTimer = null;
  }
}

function syncAutoCheckInterval() {
  stopAutoCheckInterval();
  if (!autoCheckEnabled.value || !hasManifestSource.value) return;
  if (requiresDriveTokenForManifest.value && !authStore.hasValidDriveToken) return;
  autoCheckTimer = setInterval(() => {
    if (document.visibilityState === "hidden") return;
    if (!hasManifestSource.value || silentFetchManifestAction.loading.value) return;
    if (requiresDriveTokenForManifest.value && !authStore.hasValidDriveToken) return;
    void silentFetchManifestAction.run();
  }, AUTO_CHECK_INTERVAL_MS);
}

watch(
  () => [selectedWatchId.value, activeDriveFolderId.value] as const,
  ([nextWatch, nextFolder], prev) => {
    const changed = nextWatch !== prev?.[0] || nextFolder !== prev?.[1];
    if (changed) {
      manifest.value = null;
      if (hasManifestSource.value) {
        void silentFetchManifestAction.run();
      }
      syncAutoCheckInterval();
    }
  },
);

watch(
  () =>
    [
      autoCheckEnabled.value,
      authStore.isDriveStorageReady,
      authStore.hasValidDriveToken,
      activeWatch.value?.provider,
    ] as const,
  ([enabled, , hasToken, nextProvider], prev) => {
    syncAutoCheckInterval();
    const tokenJustReady = hasToken && !prev?.[2];
    const prevProvider = prev?.[3];
    const providerJustResolvedNonDrive =
      Boolean(nextProvider && nextProvider !== "drive_api") &&
      (!prevProvider || prevProvider === "drive_api");
    if (
      hasManifestSource.value &&
      !manifest.value &&
      !silentFetchManifestAction.loading.value &&
      ((enabled && tokenJustReady) || providerJustResolvedNonDrive)
    ) {
      void silentFetchManifestAction.run();
    }
  },
);

onMounted(() => {
  if (hasManifestSource.value) {
    if (!requiresDriveTokenForManifest.value || authStore.hasValidDriveToken) {
      void silentFetchManifestAction.run();
    }
    syncAutoCheckInterval();
  }
});

onBeforeUnmount(() => {
  stopAutoCheckInterval();
});
</script>

<template>
  <FluentCard padding="md" class="f-agent-card">
    <div class="f-agent-head">
      <button
        type="button"
        class="f-agent-toggle"
        :aria-expanded="expanded"
        @click="expanded = !expanded"
      >
        <span class="f-caret" :class="{ 'is-open': expanded }" aria-hidden="true">▸</span>
        <span class="f-agent-title">
          {{ pick("离线助手交接", "Offline Assistant Handoff") }}
        </span>
        <FluentBadge v-if="manifest?.folder_name" tone="neutral" shape="rounded">
          {{ manifest.folder_name }}
        </FluentBadge>
        <FluentBadge v-if="counts.completed > 0" tone="brand">
          {{ pick(`待导入 ${counts.completed}`, `${counts.completed} ready`) }}
        </FluentBadge>
        <FluentBadge v-if="counts.failed > 0" tone="danger">
          {{ pick(`失败 ${counts.failed}`, `${counts.failed} failed`) }}
        </FluentBadge>
        <FluentBadge v-if="manifest && counts.completed === 0 && counts.failed === 0" tone="neutral">
          {{ pick(`共 ${counts.total} 项`, `${counts.total} items`) }}
        </FluentBadge>
      </button>

      <div class="f-agent-actions">
        <FluentButton
          id="btn-agent-import-linkml"
          type="button"
          appearance="primary"
          size="sm"
          :loading="globalImporting"
          :disabled="!hasManifestSource || isImportBusy"
          @click="importAllAction.run()"
        >
          {{
            counts.completed > 0
              ? pick(`导入已回传结果 (${counts.completed})`, `Import Ready (${counts.completed})`)
              : pick("扫描并导入 LinkML", "Scan & Import LinkML")
          }}
        </FluentButton>
        <FluentButton
          id="btn-agent-open-drawer"
          type="button"
          appearance="secondary"
          size="sm"
          @click="openManualDrawer('import')"
        >
          {{ pick("协议 / 手动导入", "Protocol & Manual Import") }}
        </FluentButton>
      </div>
    </div>

    <div v-if="expanded" class="f-agent-body">
      <div class="f-agent-prefs">
        <label class="f-agent-check">
          <input
            type="checkbox"
            :checked="authStore.offlineAgentQueueMode"
            @change="onOfflineQueueModeToggle(($event.target as HTMLInputElement).checked)"
          />
          <span>{{
            pick(
              "分享与收录默认仅存入 Drive 队列（跳过在线 LLM，待回传 LinkML）",
              "Queue shares & ingests to Drive by default (skip online LLM)",
            )
          }}</span>
        </label>
        <label class="f-agent-check">
          <input
            type="checkbox"
            :checked="autoCheckEnabled"
            @change="onAutoCheckToggle(($event.target as HTMLInputElement).checked)"
          />
          <span>{{
            pick(
              "静默定时检查待导入结果（支持 .yaml/.yml、.linkml.yaml、.schema.linkml.yaml、.data.yaml）",
              "Auto-check results (.yaml/.yml, .linkml.yaml, .schema.linkml.yaml, .data.yaml)",
            )
          }}</span>
        </label>
        <div class="f-agent-inline-actions">
          <FluentButton
            id="btn-agent-refresh-manifest"
            type="button"
            appearance="subtle"
            size="sm"
            :loading="refreshManifestAction.loading.value || silentFetchManifestAction.loading.value"
            :disabled="!hasManifestSource"
            @click="refreshManifestAction.run()"
          >
            {{ pick("刷新清单", "Refresh") }}
          </FluentButton>
          <FluentButton
            id="btn-agent-sync-protocol"
            type="button"
            appearance="subtle"
            size="sm"
            :loading="syncProtocolAction.loading.value"
            :disabled="!hasManifestSource"
            @click="syncProtocolAction.run()"
          >
            {{ pick("同步协议", "Sync Protocol") }}
          </FluentButton>
          <FluentButton
            v-if="manifest && manifest.items.length > actionableCount"
            type="button"
            appearance="subtle"
            size="sm"
            @click="showAllItems = !showAllItems"
          >
            {{
              showAllItems
                ? pick("仅看异常与待导入", "Ready & Failed Only")
                : pick(`查看全部 (${manifest.items.length})`, `Show All (${manifest.items.length})`)
            }}
          </FluentButton>
        </div>
      </div>

      <FluentDataList
        :items="displayedItems"
        :columns="columns"
        row-key="doc_id"
        dense
        :aria-label="pick('离线助手交接清单', 'Offline assistant handoff manifest')"
      >
        <template #cell-doc="{ item }">
          <div class="f-doc-cell">
            <div class="f-doc-title-row">
              <span class="f-doc-title">{{ item.title || item.doc_id }}</span>
              <FluentBadge v-if="item.source_type" tone="neutral" shape="rounded">
                {{ item.source_type }}
              </FluentBadge>
            </div>
            <div class="f-doc-sub">
              <code v-if="item.source_file" class="f-code-mini">{{ item.source_file }}</code>
              <a
                v-if="item.source_url"
                :href="item.source_url"
                target="_blank"
                rel="noopener noreferrer"
                class="f-source-link"
              >
                {{ pick("原文链接", "Source") }}
              </a>
            </div>
          </div>
        </template>

        <template #cell-status="{ item }">
          <div class="f-status-cell">
            <FluentBadge :tone="itemStatusBadge(item.status).tone">
              {{ itemStatusBadge(item.status).label }}
            </FluentBadge>
            <span v-if="item.ontology_revision" class="f-muted f-num">
              Rev #{{ item.ontology_revision }}
            </span>
            <span v-if="item.error" class="f-error-hint">{{ item.error }}</span>
          </div>
        </template>

        <template #cell-artifacts="{ item }">
          <div v-if="getAgentResultPaths(item).length" class="f-artifacts-cell">
            <div
              v-for="relPath in getAgentResultPaths(item)"
              :key="relPath"
              class="f-artifact-inline-row"
            >
              <code class="f-code-mini" :title="relPath">{{ relPath }}</code>
              <template v-if="resolveBackedArtifact(item, relPath)">
                <button
                  type="button"
                  class="f-artifact-link-btn"
                  @click="
                    openBackedPreview(
                      resolveBackedArtifact(item, relPath)!.driveItem,
                      resolveBackedArtifact(item, relPath)!.artifact,
                    )
                  "
                >
                  {{ pick("查看", "View") }}
                </button>
                <button
                  type="button"
                  class="f-artifact-link-btn"
                  :disabled="
                    downloadingKey ===
                    `${resolveBackedArtifact(item, relPath)!.driveItem.id}:${
                      resolveBackedArtifact(item, relPath)!.artifact.remote_file_id ||
                      resolveBackedArtifact(item, relPath)!.artifact.rel_path ||
                      resolveBackedArtifact(item, relPath)!.artifact.name
                    }`
                  "
                  @click="
                    downloadBackedArtifact(
                      resolveBackedArtifact(item, relPath)!.driveItem,
                      resolveBackedArtifact(item, relPath)!.artifact,
                    )
                  "
                >
                  {{ pick("下载", "Download") }}
                </button>
              </template>
            </div>
          </div>
          <span v-else class="f-muted">
            {{
              pick(
                "待回传 .yaml/.yml、.linkml.yaml、.schema.linkml.yaml 或 .data.yaml",
                "Awaiting .yaml/.yml, .linkml.yaml, .schema.linkml.yaml, or .data.yaml",
              )
            }}
          </span>
        </template>

        <template #cell-time="{ item }">
          <div class="f-time-cell">
            <span class="f-muted">{{ itemTimestamp(item).label }}</span>
            <span class="f-num">{{ itemTimestamp(item).value }}</span>
          </div>
        </template>

        <template #cell-actions="{ item }">
          <div class="f-row-actions">
            <template v-if="item.status === 'completed'">
              <FluentButton
                size="sm"
                appearance="primary"
                :loading="importingDocId === item.doc_id"
                :disabled="isImportBusy"
                @click="importSingleAction.run(item, false)"
              >
                {{ pick("立即导入", "Import Now") }}
              </FluentButton>
            </template>

            <template v-else-if="item.status === 'imported'">
              <FluentButton
                size="sm"
                appearance="primary"
                @click="emit('dissect', { id: item.doc_id, title: item.title || item.doc_id })"
              >
                {{ pick("查看剖析", "Dissect") }}
              </FluentButton>
              <FluentButton
                size="sm"
                appearance="subtle"
                :loading="importingDocId === item.doc_id"
                :disabled="isImportBusy"
                @click="importSingleAction.run(item, true)"
              >
                {{ pick("重导", "Re-import") }}
              </FluentButton>
            </template>

            <template v-else-if="item.status === 'failed'">
              <FluentButton
                size="sm"
                appearance="primary"
                :loading="importingDocId === item.doc_id"
                :disabled="isImportBusy"
                @click="importSingleAction.run(item, true)"
              >
                {{ pick("重试导入", "Retry Import") }}
              </FluentButton>
            </template>

            <template v-else>
              <FluentButton
                size="sm"
                appearance="subtle"
                @click="openManualDrawer('import', item)"
              >
                {{ pick("手动导入", "Import YAML") }}
              </FluentButton>
            </template>
          </div>
        </template>

        <template #empty>
          <FluentEmptyState
            :title="
              !hasManifestSource
                ? pick('请在上方选择具体同步目录', 'Select a sync folder above')
                : authStore.isDriveStorageActive && !authStore.hasValidDriveToken && !manifest
                  ? pick('授权 Google Drive 后可查看交接清单', 'Authorize Google Drive to load manifest')
                  : pick('当前暂无待导入或异常的交接条目', 'No ready or failed handoff items')
            "
            :description="
              !hasManifestSource
                ? pick(
                    '为避免混淆不同目录，交接清单仅随上方选中的目录或已绑定云盘根目录加载。',
                    'To avoid mixing directories, the manifest follows the selected sync folder or bound Drive root.',
                  )
                : pick(
                    '待离线助手生成 .yaml/.yml、.linkml.yaml、.schema.linkml.yaml 或 .data.yaml 后，将在此自动汇总。',
                    'Results returned as .yaml/.yml, .linkml.yaml, .schema.linkml.yaml, or .data.yaml appear here.',
                  )
            "
          />
        </template>
      </FluentDataList>
    </div>
  </FluentCard>

  <LinkMLPreviewDrawer
    v-model:open="previewOpen"
    :item="previewItem"
    :artifact="previewArtifact"
    :can-import="false"
  />
</template>

<style scoped>
.f-agent-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
  accent-color: var(--color-brand-background);
}

.f-agent-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-agent-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--color-neutral-foreground-1);
  font: inherit;
  cursor: pointer;
}

.f-caret {
  display: inline-block;
  font-size: 12px;
  color: var(--color-neutral-foreground-3);
  transition: transform 0.15s ease;
}

.f-caret.is-open {
  transform: rotate(90deg);
}

.f-agent-title {
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
}

.f-agent-actions,
.f-agent-inline-actions {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-agent-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
  padding-top: var(--space-s);
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-agent-prefs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s) var(--space-l);
  flex-wrap: wrap;
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}

.f-agent-check {
  display: inline-flex;
  align-items: flex-start;
  gap: 7px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
}

.f-agent-check input {
  margin-top: 2px;
  flex-shrink: 0;
  accent-color: var(--color-brand-background);
}

.f-doc-cell,
.f-status-cell,
.f-artifacts-cell,
.f-time-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  min-width: 0;
}

.f-artifact-inline-row {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  min-width: 0;
}

.f-artifact-link-btn {
  padding: 1px 6px;
  border: 1px solid var(--color-neutral-stroke-2);
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-1);
  color: var(--color-brand-foreground-link);
  font-size: 11px;
  font-weight: var(--font-weight-semibold);
  line-height: 1.4;
  cursor: pointer;
}

.f-artifact-link-btn:hover:not(:disabled) {
  background: var(--color-neutral-background-subtle-hover);
  border-color: var(--color-brand-stroke-1);
}

.f-artifact-link-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.f-doc-title-row,
.f-doc-sub {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.f-doc-title {
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  word-break: break-word;
}

.f-code-mini {
  font-size: 11px;
  padding: 1px 5px;
  word-break: break-all;
}

.f-source-link {
  font-size: var(--font-size-200);
}

.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  word-break: break-word;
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
</style>
