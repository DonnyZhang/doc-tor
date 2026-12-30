<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { driveApi } from "@/api/modules/drive";
import LinkMLImportDrawer from "@/components/documents/LinkMLImportDrawer.vue";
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
import type {
  AgentManifestCounts,
  AgentManifestItem,
  AgentManifestResponse,
  DriveLinkMLImportResponse,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";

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
    // Ignore restricted storage environments
  }
  return true;
}

function writeAutoCheckPref(enabled: boolean): void {
  try {
    localStorage.setItem(AUTO_CHECK_STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    // Ignore restricted storage environments
  }
}

const manifest = ref<AgentManifestResponse | null>(null);
const autoCheckEnabled = ref<boolean>(readAutoCheckPref());
const importingDocId = ref<string | null>(null);

const drawerOpen = ref(false);
const drawerInitialTab = ref<"import" | "protocol">("import");
const drawerDocId = ref("");
const drawerDocTitle = ref("");

let autoCheckTimer: ReturnType<typeof setInterval> | null = null;
let lastNotifiedCompletedSignature = "";

const activeDriveFolderId = computed(() =>
  authStore.isDriveStorageActive ? authStore.storageProfile?.driveFolderId || "" : "",
);

const activeDriveFolderName = computed(() =>
  authStore.isDriveStorageActive ? authStore.storageProfile?.driveFolderName || "" : "",
);

const fallbackWatchId = computed(() => {
  if (props.watchId) return props.watchId;
  if (driveStore.activeWatchId) return driveStore.activeWatchId;
  return (
    driveStore.watches.find((w) => w.enabled)?.id ||
    driveStore.watches[0]?.id ||
    ""
  );
});

const hasManifestSource = computed(() =>
  Boolean(activeDriveFolderId.value || fallbackWatchId.value),
);

const counts = computed<AgentManifestCounts>(
  () => manifest.value?.counts ?? EMPTY_COUNTS,
);

const manifestItems = computed<AgentManifestItem[]>(
  () => manifest.value?.items ?? [],
);

const columns = computed<DataListColumn[]>(() => [
  { key: "doc", label: pick("文档与来源", "Document & Source"), width: "minmax(210px, 1.85fr)" },
  { key: "status", label: pick("状态", "Status"), width: "minmax(130px, 0.95fr)" },
  { key: "artifacts", label: pick("回传产物", "Return Artifacts"), width: "minmax(185px, 1.4fr)" },
  { key: "time", label: pick("时间", "Time"), width: "144px", nowrap: true },
  { key: "actions", label: pick("操作", "Actions"), width: "180px", align: "right", nowrap: true },
]);

function resolveContext(): { folder_id?: string; folder_name?: string; watch_id?: string } | null {
  if (activeDriveFolderId.value) {
    return {
      folder_id: activeDriveFolderId.value,
      folder_name: activeDriveFolderName.value || undefined,
    };
  }
  if (fallbackWatchId.value) {
    return { watch_id: fallbackWatchId.value };
  }
  return null;
}

async function ensureInteractiveDriveAuth(): Promise<boolean> {
  if (!activeDriveFolderId.value) return true;
  if (authStore.hasValidDriveToken) return true;
  const ok = await authStore.reconnectDrive("drive");
  if (!ok) {
    toast.warning(
      pick(
        "请先完成 Google Drive 授权后再访问离线 Agent 队列",
        "Please authorize Google Drive to access the offline Agent queue.",
      ),
    );
    return false;
  }
  return true;
}

function itemStatusBadge(status: string): { tone: BadgeTone; label: string } {
  switch (status) {
    case "pending":
      return { tone: "warning", label: pick("待认领", "Pending") };
    case "processing":
      return { tone: "info", label: pick("剖析中", "Processing") };
    case "completed":
      return { tone: "brand", label: pick("已回传 · 待导入", "Completed · Ready") };
    case "imported":
      return { tone: "success", label: pick("已入本体库", "Imported") };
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

function notifyCompletedIfNeeded(res: AgentManifestResponse) {
  if (res.counts.completed <= 0) {
    lastNotifiedCompletedSignature = "";
    return;
  }
  const sig = `${res.folder_id}:${res.counts.completed}:${res.updated_at}`;
  if (sig === lastNotifiedCompletedSignature) return;
  lastNotifiedCompletedSignature = sig;
  toast.info(
    pick(
      `发现 ${res.counts.completed} 份离线 Agent 回传的 LinkML 模型待导入，点击「扫描并导入 LinkML 结果」即可合并入本体库`,
      `${res.counts.completed} offline Agent LinkML result(s) ready — click 'Scan & Import LinkML' to merge.`,
    ),
  );
}

function summarizeImportToast(res: DriveLinkMLImportResponse) {
  if (res.imported_count > 0 && res.failed_count === 0) {
    toast.success(
      pick(
        `LinkML 导入完成：成功导入 ${res.imported_count} 篇（扫描 ${res.scanned} 条，跳过 ${res.skipped_count} 条）`,
        `Imported ${res.imported_count} LinkML package(s) (scanned ${res.scanned}, skipped ${res.skipped_count}).`,
      ),
    );
  } else if (res.imported_count > 0 && res.failed_count > 0) {
    toast.warning(
      pick(
        `部分导入完成：成功 ${res.imported_count} 篇，失败 ${res.failed_count} 篇，请查看失败条目详情`,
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
        `扫描 ${res.scanned} 条清单项，暂无新的待导入 LinkML 结果`,
        `Scanned ${res.scanned} manifest item(s); no new LinkML results ready to import.`,
      ),
    );
  }
}

const silentFetchManifestAction = useAsyncAction(
  async () => {
    const ctx = resolveContext();
    if (!ctx) return null;
    if (ctx.folder_id && !authStore.hasValidDriveToken) return null;
    const res = await driveApi.getAgentManifest({
      folder_id: ctx.folder_id,
      watch_id: ctx.watch_id,
    });
    manifest.value = res;
    notifyCompletedIfNeeded(res);
    return res;
  },
  { silentError: true },
);

const refreshManifestAction = useAsyncAction(async () => {
  const ctx = resolveContext();
  if (!ctx) {
    toast.warning(
      pick(
        "请先绑定 Google Drive 存储目录或配置本地同步目录",
        "Please bind a Google Drive folder or configure a sync watch first.",
      ),
    );
    return;
  }
  if (!(await ensureInteractiveDriveAuth())) return;
  const res = await driveApi.getAgentManifest({
    folder_id: ctx.folder_id,
    watch_id: ctx.watch_id,
  });
  manifest.value = res;
  toast.success(
    pick(
      `清单已刷新：共 ${res.counts.total} 项（待认领 ${res.counts.pending} · 待导入 ${res.counts.completed} · 已导入 ${res.counts.imported}）`,
      `Manifest refreshed: ${res.counts.total} total (${res.counts.pending} pending, ${res.counts.completed} ready, ${res.counts.imported} imported).`,
    ),
  );
});

const syncProtocolAction = useAsyncAction(async () => {
  const ctx = resolveContext();
  if (!ctx) {
    toast.warning(
      pick(
        "请先绑定 Google Drive 存储目录或配置同步目录后再同步协议",
        "Please bind a Google Drive folder or sync watch before syncing protocol.",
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
      ? pick(
          `${res.filename} 已是最新版本`,
          `${res.filename} is already up to date.`,
        )
      : pick(
          `已将 ${res.filename} 同步至 Google Drive 根目录`,
          `Synced ${res.filename} to Google Drive root.`,
        ),
  );
  await silentFetchManifestAction.run();
});

const importAllAction = useAsyncAction(async () => {
  const ctx = resolveContext();
  if (!ctx) {
    toast.warning(
      pick(
        "请先绑定 Google Drive 存储目录或配置同步目录",
        "Please bind a Google Drive folder or configure a sync watch first.",
      ),
    );
    return;
  }
  if (!(await ensureInteractiveDriveAuth())) return;
  const res = await driveApi.importDriveLinkML({
    folder_id: ctx.folder_id,
    watch_id: ctx.watch_id,
  });
  summarizeImportToast(res);
  await silentFetchManifestAction.run();
  if (res.imported_count > 0) {
    emit("imported");
  }
});

const importSingleAction = useAsyncAction(
  async (item: AgentManifestItem, forceReimport: boolean = false) => {
    const ctx = resolveContext();
    if (!ctx) return;
    if (!(await ensureInteractiveDriveAuth())) return;
    importingDocId.value = item.doc_id;
    try {
      const res = await driveApi.importDriveLinkML({
        folder_id: ctx.folder_id,
        watch_id: ctx.watch_id,
        doc_ids: [item.doc_id],
        force_reimport: forceReimport,
      });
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

function openDrawer(tab: "import" | "protocol", item?: AgentManifestItem) {
  drawerInitialTab.value = tab;
  drawerDocId.value = item?.doc_id ?? "";
  drawerDocTitle.value = item?.title ?? "";
  drawerOpen.value = true;
}

function onOfflineQueueModeToggle(checked: boolean) {
  authStore.setOfflineAgentQueueMode(checked);
}

function onAutoCheckToggle(checked: boolean) {
  autoCheckEnabled.value = checked;
  writeAutoCheckPref(checked);
}

async function handleDrawerImported() {
  emit("imported");
  if (authStore.isDriveStorageReady || (!activeDriveFolderId.value && fallbackWatchId.value)) {
    await silentFetchManifestAction.run();
  }
}

async function handleProtocolSynced() {
  await silentFetchManifestAction.run();
}

function stopAutoCheckInterval() {
  if (autoCheckTimer !== null) {
    clearInterval(autoCheckTimer);
    autoCheckTimer = null;
  }
}

function syncAutoCheckInterval() {
  stopAutoCheckInterval();
  if (!autoCheckEnabled.value || !authStore.isDriveStorageReady) return;
  autoCheckTimer = setInterval(() => {
    if (document.visibilityState === "hidden") return;
    if (!authStore.isDriveStorageReady || silentFetchManifestAction.loading.value) return;
    void silentFetchManifestAction.run();
  }, AUTO_CHECK_INTERVAL_MS);
}

watch(
  () => [autoCheckEnabled.value, authStore.isDriveStorageReady] as const,
  ([enabled, driveReady], prev) => {
    syncAutoCheckInterval();
    const wasReady = prev?.[1] ?? false;
    if (enabled && driveReady && (!wasReady || !manifest.value)) {
      void silentFetchManifestAction.run();
    }
  },
);

watch(
  () => fallbackWatchId.value,
  (nextWatch, prevWatch) => {
    if (!activeDriveFolderId.value && nextWatch && nextWatch !== prevWatch) {
      void silentFetchManifestAction.run();
    }
  },
);

onMounted(() => {
  if (autoCheckEnabled.value && authStore.isDriveStorageReady) {
    void silentFetchManifestAction.run();
    syncAutoCheckInterval();
  } else if (!activeDriveFolderId.value && fallbackWatchId.value) {
    void silentFetchManifestAction.run();
  }
});

onBeforeUnmount(() => {
  stopAutoCheckInterval();
});
</script>

<template>
  <FluentCard padding="md" class="f-agent-card">
    <div class="f-agent-head">
      <div class="f-agent-title-block">
        <div class="f-agent-title-row">
          <h2 class="f-agent-title">
            {{ pick("离线 Agent 队列与 LinkML 回传", "Offline Agent Queue & LinkML Return") }}
          </h2>
          <FluentBadge v-if="manifest?.folder_name" tone="neutral" shape="rounded">
            {{ manifest.folder_name }}
          </FluentBadge>
          <FluentBadge
            v-if="manifest"
            :tone="manifest.protocol_exists ? 'neutral' : 'warning'"
            shape="rounded"
          >
            {{
              manifest.protocol_exists
                ? "AGENT_PROTOCOL.md ✓"
                : pick("未同步 AGENT_PROTOCOL.md", "Protocol missing")
            }}
          </FluentBadge>
        </div>

        <div class="f-agent-badges">
          <FluentBadge :tone="counts.pending > 0 ? 'warning' : 'neutral'">
            {{ pick(`待认领 ${counts.pending}`, `${counts.pending} pending`) }}
          </FluentBadge>
          <FluentBadge v-if="counts.processing > 0" tone="info">
            {{ pick(`剖析中 ${counts.processing}`, `${counts.processing} processing`) }}
          </FluentBadge>
          <FluentBadge :tone="counts.completed > 0 ? 'brand' : 'neutral'">
            {{ pick(`待导入 ${counts.completed}`, `${counts.completed} completed`) }}
          </FluentBadge>
          <FluentBadge tone="success">
            {{ pick(`已导入 ${counts.imported}`, `${counts.imported} imported`) }}
          </FluentBadge>
          <FluentBadge v-if="counts.failed > 0" tone="danger">
            {{ pick(`失败 ${counts.failed}`, `${counts.failed} failed`) }}
          </FluentBadge>
        </div>
      </div>

      <div class="f-agent-actions">
        <FluentButton
          id="btn-agent-import-linkml"
          type="button"
          appearance="primary"
          :loading="importAllAction.loading.value"
          :disabled="!hasManifestSource"
          @click="importAllAction.run()"
        >
          {{
            counts.completed > 0
              ? pick(`扫描并导入 LinkML 结果 (${counts.completed})`, `Scan & Import LinkML (${counts.completed})`)
              : pick("扫描并导入 LinkML 结果", "Scan & Import LinkML")
          }}
        </FluentButton>
        <FluentButton
          id="btn-agent-refresh-manifest"
          type="button"
          appearance="secondary"
          :loading="refreshManifestAction.loading.value || silentFetchManifestAction.loading.value"
          :disabled="!hasManifestSource"
          @click="refreshManifestAction.run()"
        >
          {{ pick("刷新清单", "Refresh Manifest") }}
        </FluentButton>
        <FluentButton
          id="btn-agent-sync-protocol"
          type="button"
          appearance="subtle"
          :loading="syncProtocolAction.loading.value"
          :disabled="!hasManifestSource"
          @click="syncProtocolAction.run()"
        >
          {{ pick("同步 AGENT_PROTOCOL.md", "Sync Protocol") }}
        </FluentButton>
        <FluentButton
          id="btn-agent-open-drawer"
          type="button"
          appearance="subtle"
          @click="openDrawer('import')"
        >
          {{ pick("协议 / 手动导入", "Protocol & Manual Import") }}
        </FluentButton>
      </div>
    </div>

    <div class="f-agent-prefs">
      <label class="f-agent-check">
        <input
          type="checkbox"
          :checked="authStore.offlineAgentQueueMode"
          @change="onOfflineQueueModeToggle(($event.target as HTMLInputElement).checked)"
        />
        <span>{{
          pick(
            "分享/收录默认仅存入 Drive 队列（不调在线 LLM，交由离线 Agent 建模）",
            "Queue shares & ingests to Drive by default (skip online LLM, hand off to offline Agent)",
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
            "已授权 Drive 时自动检查待导入结果",
            "Auto-check pending LinkML results when Drive is authorized",
          )
        }}</span>
      </label>
    </div>

    <FluentDataList
      :items="manifestItems"
      :columns="columns"
      row-key="doc_id"
      dense
      :aria-label="pick('离线 Agent 队列清单', 'Offline Agent manifest queue')"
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
          <div v-if="(item.tags || []).length" class="f-tag-row">
            <span v-for="tg in item.tags" :key="tg" class="f-tag-item">#{{ tg }}</span>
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
        <div v-if="item.result_files" class="f-artifacts-cell">
          <code class="f-code-mini">{{ item.result_files.schema }}</code>
          <code class="f-code-mini">{{ item.result_files.data }}</code>
          <span v-if="item.agent_model" class="f-muted">{{ item.agent_model }}</span>
        </div>
        <span v-else class="f-muted">
          {{
            pick(
              "待离线 Agent 写回 .schema.linkml.yaml + .data.yaml",
              "Awaiting .schema.linkml.yaml + .data.yaml",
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
              @click="importSingleAction.run(item, true)"
            >
              {{ pick("重试导入", "Retry Import") }}
            </FluentButton>
          </template>

          <template v-else>
            <FluentButton
              size="sm"
              appearance="subtle"
              @click="openDrawer('import', item)"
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
              ? pick('尚未连接 Google Drive 队列目录', 'No Google Drive queue folder connected')
              : authStore.isDriveStorageActive && !authStore.hasValidDriveToken && !manifest
                ? pick('授权 Google Drive 后即可查看离线 Agent 队列', 'Authorize Google Drive to load queue')
                : pick('manifest.json 中暂无离线 Agent 任务', 'No items in offline Agent manifest yet')
          "
          :description="
            !hasManifestSource
              ? pick(
                  '绑定 Google Drive 目录后，通过 Android 分享或添加文档即可免调在线 LLM 写入离线队列；也可直接打开「协议 / 手动导入」。',
                  'Bind a Google Drive folder to queue shares for offline Agent modeling, or open Protocol & Manual Import directly.',
                )
              : pick(
                  '分享 X 链接或添加文档时开启离线 Agent 队列后，原文将平铺存入 Drive 并在此追踪建模与 LinkML 回传状态。',
                  'Documents queued in offline Agent mode appear here to track modeling and LinkML return status.',
                )
          "
        >
          <template #action>
            <FluentButton
              v-if="hasManifestSource"
              type="button"
              appearance="secondary"
              :loading="refreshManifestAction.loading.value"
              @click="refreshManifestAction.run()"
            >
              {{ pick("刷新清单", "Refresh Manifest") }}
            </FluentButton>
            <FluentButton
              type="button"
              appearance="subtle"
              @click="openDrawer('protocol')"
            >
              {{ pick("查看 AGENT_PROTOCOL.md", "View AGENT_PROTOCOL.md") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
      </template>
    </FluentDataList>

    <LinkMLImportDrawer
      v-model:open="drawerOpen"
      :initial-tab="drawerInitialTab"
      :initial-document-id="drawerDocId"
      :initial-document-title="drawerDocTitle"
      :folder-id="activeDriveFolderId"
      :folder-name="activeDriveFolderName"
      :watch-id="fallbackWatchId"
      @imported="handleDrawerImported"
      @protocol-synced="handleProtocolSynced"
    />
  </FluentCard>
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
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-agent-title-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  min-width: 0;
}

.f-agent-title-row,
.f-agent-badges,
.f-agent-actions {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-agent-title {
  margin: 0;
  font-size: var(--font-size-400);
  line-height: var(--line-height-400);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
}

.f-agent-prefs {
  display: flex;
  align-items: center;
  gap: var(--space-s) var(--space-xl);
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

.f-doc-title-row,
.f-doc-sub,
.f-tag-row {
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

.f-tag-item {
  font-size: 11px;
  color: var(--color-neutral-foreground-3);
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
