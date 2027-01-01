<script setup lang="ts">
import { computed, reactive, ref, useId, watch } from "vue";
import { driveApi } from "@/api/modules/drive";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDriveStore } from "@/stores/drive";
import type { DriveWatchConfig } from "@/types/api";
import { parseTagsCsv } from "@/utils/format";

const props = defineProps<{
  open: boolean;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "saved"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();
const driveStore = useDriveStore();

const uid = useId();
const formId = `drive-watch-form-${uid}`;
const editingId = ref<string>("");
const pendingScanAfterSave = ref(false);

const form = reactive({
  name: "",
  folder_ref: "",
  provider: "auto",
  auto_process_mode: "manual_confirm",
  poll_interval_seconds: 120,
  default_domain: "",
  default_tags_raw: "",
  include_subfolders: true,
  compile_wiki: true,
  retract_on_remote_delete: false,
  enabled: true,
});

const watchColumns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("监控目录", "Watched Folder"), width: "minmax(180px, 1.8fr)" },
  { key: "mode", label: pick("处理策略", "Auto Mode"), width: "minmax(140px, 1.1fr)" },
  { key: "actions", label: pick("操作", "Actions"), width: "176px", align: "right", nowrap: true },
]);

function resetForm() {
  editingId.value = "";
  form.name = "";
  form.folder_ref = "";
  form.provider = "auto";
  form.auto_process_mode = "manual_confirm";
  form.poll_interval_seconds = 120;
  form.default_domain = "";
  form.default_tags_raw = "";
  form.include_subfolders = true;
  form.compile_wiki = true;
  form.retract_on_remote_delete = false;
  form.enabled = true;
}

function loadWatchIntoForm(w: DriveWatchConfig) {
  editingId.value = w.id;
  form.name = w.name;
  form.folder_ref = w.folder_ref;
  form.provider = w.provider || "auto";
  form.auto_process_mode = w.auto_process_mode || "manual_confirm";
  form.poll_interval_seconds = w.poll_interval_seconds || 120;
  form.default_domain = w.default_domain || "";
  form.default_tags_raw = (w.default_tags || []).join(", ");
  form.include_subfolders = w.include_subfolders;
  form.compile_wiki = w.compile_wiki;
  form.retract_on_remote_delete = w.retract_on_remote_delete;
  form.enabled = w.enabled;
}

function formatModeLabel(w: DriveWatchConfig): string {
  if (w.auto_process_mode === "auto_on_scan") {
    return pick("扫描即自动处理", "Auto on scan");
  }
  if (w.auto_process_mode === "scheduled_background") {
    return pick(`后台自动轮询 (${w.poll_interval_seconds}s)`, `Scheduled (${w.poll_interval_seconds}s)`);
  }
  return pick("发现后手动确认", "Manual confirm");
}

const testConnAction = useAsyncAction(async () => {
  const refVal = form.folder_ref.trim();
  if (!refVal) {
    toast.error(pick("请先填写 Google Drive 目录链接、Folder ID 或同步路径", "Enter a Drive folder URL, ID, or path"));
    return;
  }
  const res = await driveApi.testConnection(refVal, form.provider);
  if (res.ok) {
    if (!form.name.trim() && res.folder_name) {
      form.name = res.folder_name;
    }
    toast.success(
      pick(
        `连接成功 · 发现 ${res.sample_file_count} 个可同步文档（${res.provider}）`,
        `Connected (${res.provider}): ${res.sample_file_count} syncable files found`,
      ),
    );
  } else {
    toast.error(res.message || pick("连接验证失败", "Connection check failed"));
  }
});

const saveWatchAction = useAsyncAction(async (shouldScan = false) => {
  const refVal = form.folder_ref.trim();
  if (!refVal) {
    toast.error(pick("请填写 Google Drive 目录链接、Folder ID 或同步路径", "Folder URL, ID, or path is required"));
    return;
  }
  const trimmedName = form.name.trim();
  const basePayload = {
    folder_ref: refVal,
    provider: form.provider,
    auto_process_mode: form.auto_process_mode,
    poll_interval_seconds: Math.max(10, Number(form.poll_interval_seconds) || 120),
    default_domain: form.default_domain.trim(),
    default_tags: parseTagsCsv(form.default_tags_raw),
    include_subfolders: form.include_subfolders,
    compile_wiki: form.compile_wiki,
    retract_on_remote_delete: form.retract_on_remote_delete,
    enabled: form.enabled,
  };

  const saved = editingId.value
    ? await driveApi.updateWatch(
        editingId.value,
        trimmedName ? { ...basePayload, name: trimmedName } : basePayload,
      )
    : await driveApi.createWatch({ ...basePayload, name: trimmedName });

  driveStore.activeWatchId = saved.id;

  const resolvedId = (saved.resolved_folder_id || "").trim();
  const looksLikeLocalPath =
    resolvedId.includes("/") ||
    resolvedId.includes("\\") ||
    resolvedId.startsWith("~") ||
    /^[A-Za-z]:/.test(resolvedId);
  const isGoogleDriveWatch =
    saved.provider !== "local_mirror" &&
    form.provider !== "local_mirror" &&
    Boolean(resolvedId) &&
    !looksLikeLocalPath;
  if (isGoogleDriveWatch && authStore.isSignedIn) {
    try {
      await authStore.bindDriveFolderSelection({
        folderId: resolvedId,
        folderName: saved.name || authStore.storageProfile?.driveFolderName || resolvedId,
        folderUrl:
          saved.folder_url ||
          `https://drive.google.com/drive/folders/${encodeURIComponent(resolvedId)}`,
        autoSync: saved.enabled,
      });
    } catch {
      // Keep saved watch usable even if Firestore profile sync fails temporarily offline
    }
  }

  if (!shouldScan) {
    await Promise.all([driveStore.fetchWatches(resolvedId || undefined), driveStore.fetchStatus()]);
    toast.success(pick(`已保存同步目录「${saved.name}」配置`, `Saved configuration for '${saved.name}'`));
    resetForm();
    emit("saved");
    emit("update:open", false);
    return;
  }

  const scanRes = await driveStore.scanNow(saved.id);
  if (scanRes.errors?.length) {
    editingId.value = saved.id;
    form.name = saved.name;
    await driveStore.fetchWatches(resolvedId || undefined);
    toast.error(scanRes.errors.map((e) => `${e.watch_name}: ${e.error}`).join("; "));
    emit("saved");
    return;
  }
  toast.success(
    pick(
      `已保存「${saved.name}」并完成扫描：${driveStore.formatScanSummary(scanRes)}`,
      `Saved '${saved.name}': ${driveStore.formatScanSummary(scanRes)}`,
    ),
  );
  resetForm();
  emit("saved");
  emit("update:open", false);
});

function handleFormSubmit() {
  const shouldScan = pendingScanAfterSave.value;
  pendingScanAfterSave.value = false;
  return saveWatchAction.run(shouldScan);
}

const loadWatchesAction = useAsyncAction(async () => {
  await driveStore.fetchWatches();
});

const toggleWatchAction = useAsyncAction(async (w: DriveWatchConfig) => {
  await driveApi.updateWatch(w.id, { enabled: !w.enabled });
  await driveStore.refreshAll();
  toast.info(
    w.enabled
      ? pick(`已暂停「${w.name}」`, `Paused '${w.name}'`)
      : pick(`已启用「${w.name}」`, `Enabled '${w.name}'`),
  );
});

const removeWatchAction = useAsyncAction(async (w: DriveWatchConfig) => {
  if (!window.confirm(pick(`确认移除同步目录「${w.name}」？（已入库文档默认保留）`, `Remove watched folder '${w.name}'?`))) {
    return;
  }
  await driveApi.deleteWatch(w.id, false);
  const boundFolderId = (authStore.storageProfile?.driveFolderId || "").trim();
  const matchesBoundFolder =
    Boolean(boundFolderId) &&
    ((w.resolved_folder_id || "").trim() === boundFolderId ||
      (w.folder_ref || "").includes(boundFolderId));
  if (matchesBoundFolder) {
    try {
      await authStore.clearDriveFolderBinding();
    } catch {
      // Proceed even if Firestore sync is temporarily unavailable
    }
  }
  driveStore.clearStaleActiveWatch(w.id);
  if (editingId.value === w.id) resetForm();
  await driveStore.refreshAll();
  toast.success(pick(`已移除同步目录「${w.name}」`, `Removed '${w.name}'`));
});

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      pendingScanAfterSave.value = false;
      void loadWatchesAction.run();
    }
  },
);
</script>

<template>
  <FluentDrawer
    :open="open"
    drawer-id="drive-watch-dialog"
    size="lg"
    :title="pick('Google Drive 同步目录', 'Google Drive Sync Folders')"
    @update:open="emit('update:open', $event)"
  >
    <div class="f-watch-drawer-stack">
      <section v-if="driveStore.watches.length" class="f-watch-section">
        <div class="f-section-head">
          <h3 class="f-section-title">
            {{ pick(`已配置目录 (${driveStore.watches.length})`, `Configured Folders (${driveStore.watches.length})`) }}
          </h3>
          <FluentButton v-if="editingId" size="sm" appearance="subtle" @click="resetForm">
            + {{ pick("切换到新增", "New Folder") }}
          </FluentButton>
        </div>

        <FluentDataList
          :items="driveStore.watches"
          :columns="watchColumns"
          row-key="id"
          dense
          :aria-label="pick('已配置的 Google Drive 同步目录', 'Configured Drive watched folders')"
        >
          <template #cell-name="{ item }">
            <div class="f-watch-name-row">
              <span class="f-watch-name">{{ item.name }}</span>
              <FluentBadge :tone="item.enabled ? 'success' : 'neutral'">
                {{ item.enabled ? pick("启用中", "Active") : pick("已暂停", "Paused") }}
              </FluentBadge>
            </div>
            <div class="f-watch-ref f-truncate">
              <a
                v-if="item.folder_url"
                :href="item.folder_url"
                target="_blank"
                rel="noopener noreferrer"
              >
                {{ item.folder_ref }}
              </a>
              <span v-else>{{ item.folder_ref }}</span>
            </div>
            <div v-if="item.last_error" class="f-watch-err">{{ item.last_error }}</div>
          </template>

          <template #cell-mode="{ item }">
            <div class="f-mode-text">{{ formatModeLabel(item) }}</div>
            <div class="f-watch-provider">{{ item.provider }}</div>
          </template>

          <template #cell-actions="{ item }">
            <div class="f-watch-row-actions">
              <FluentButton size="sm" appearance="subtle" @click="loadWatchIntoForm(item)">
                {{ pick("编辑", "Edit") }}
              </FluentButton>
              <FluentButton size="sm" appearance="subtle" @click="toggleWatchAction.run(item)">
                {{ item.enabled ? pick("暂停", "Pause") : pick("启用", "Enable") }}
              </FluentButton>
              <FluentButton size="sm" appearance="subtle" @click="removeWatchAction.run(item)">
                {{ pick("移除", "Remove") }}
              </FluentButton>
            </div>
          </template>
        </FluentDataList>
      </section>

      <form :id="formId" class="f-form-stack" @submit.prevent="handleFormSubmit">
        <h3 class="f-section-title">
          {{
            editingId
              ? pick("编辑同步目录", "Edit Sync Folder")
              : pick("新增 Google Drive 同步目录", "Add Google Drive Sync Folder")
          }}
        </h3>

        <div class="f-field">
          <label class="f-label" for="drive-watch-ref">
            {{ pick("Google Drive 目录链接 / Folder ID / 同步路径", "Drive Folder URL / Folder ID / Synced Path") }}
          </label>
          <input
            id="drive-watch-ref"
            v-model="form.folder_ref"
            type="text"
            inputmode="url"
            enterkeyhint="next"
            class="f-input"
            required
            :placeholder="pick('https://drive.google.com/drive/folders/... 或 Folder ID 或本地同步目录', 'https://drive.google.com/drive/folders/... or Folder ID or local mirror path')"
          />
        </div>

        <div class="f-grid-2">
          <div class="f-field">
            <label class="f-label" for="drive-watch-name">
              {{ pick("目录显示名称", "Display Name") }}
            </label>
            <input
              id="drive-watch-name"
              v-model="form.name"
              type="text"
              enterkeyhint="next"
              maxlength="200"
              class="f-input"
              :placeholder="pick('例如：HSBC 财报与架构规范云盘', 'e.g. HSBC Reports & Architecture Specs')"
            />
          </div>

          <div class="f-field">
            <label class="f-label" for="drive-watch-provider">
              {{ pick("连接驱动方式", "Provider Backend") }}
            </label>
            <select id="drive-watch-provider" v-model="form.provider" class="f-select">
              <option value="auto">{{ pick("自动识别 (URL / ID / 本地镜像)", "Auto Detect") }}</option>
              <option value="drive_api">{{ pick("Google Drive REST API v3", "Google Drive REST API v3") }}</option>
              <option value="local_mirror">{{ pick("本地同步镜像 (Drive Desktop / rclone)", "Local Synced Folder") }}</option>
              <option value="gdrive_cli">{{ pick("gdrive OAuth CLI", "gdrive OAuth CLI") }}</option>
            </select>
          </div>
        </div>

        <div class="f-grid-2">
          <div class="f-field">
            <label class="f-label" for="drive-watch-mode">
              {{ pick("新文档处理策略", "Processing Policy") }}
            </label>
            <select id="drive-watch-mode" v-model="form.auto_process_mode" class="f-select">
              <option value="manual_confirm">
                {{ pick("先标记「新发现 · 未处理」，确认后启动自动处理", "Discover as Pending, then start auto-processing") }}
              </option>
              <option value="auto_on_scan">
                {{ pick("每次扫描云端变更后立即自动处理", "Auto-process immediately on scan") }}
              </option>
              <option value="scheduled_background">
                {{ pick("后台定时轮询并全自动入库剖析", "Scheduled background poll & auto-process") }}
              </option>
            </select>
          </div>

          <div v-if="form.auto_process_mode === 'scheduled_background'" class="f-field">
            <label class="f-label" for="drive-watch-poll">
              {{ pick("后台轮询间隔（秒）", "Poll Interval (seconds)") }}
            </label>
            <input
              id="drive-watch-poll"
              v-model.number="form.poll_interval_seconds"
              type="number"
              inputmode="numeric"
              enterkeyhint="done"
              min="10"
              step="10"
              required
              class="f-input"
            />
          </div>
        </div>

        <div class="f-grid-2">
          <div class="f-field">
            <label class="f-label" for="drive-watch-domain">
              {{ pick("默认业务域（留空则自动归类）", "Default Domain (optional)") }}
            </label>
            <input
              id="drive-watch-domain"
              v-model="form.default_domain"
              type="text"
              enterkeyhint="next"
              class="f-input"
              :placeholder="pick('留空由动态本体自动发现业务域', 'Auto-discovered if empty')"
            />
          </div>

          <div class="f-field">
            <label class="f-label" for="drive-watch-tags">
              {{ pick("附加标签（逗号分隔）", "Default Tags (comma-separated)") }}
            </label>
            <input
              id="drive-watch-tags"
              v-model="form.default_tags_raw"
              type="text"
              enterkeyhint="done"
              class="f-input"
              :placeholder="pick('例如：gdrive, 2026-inbox', 'e.g. gdrive, 2026-inbox')"
            />
          </div>
        </div>

        <div class="f-check-group">
          <label class="f-check-label" for="drive-watch-subfolders">
            <input id="drive-watch-subfolders" v-model="form.include_subfolders" type="checkbox" />
            <span>{{ pick("递归扫描子目录，并把子目录名自动作为文档标签", "Scan subfolders recursively and inherit subfolder tags") }}</span>
          </label>
          <label class="f-check-label" for="drive-watch-wiki">
            <input id="drive-watch-wiki" v-model="form.compile_wiki" type="checkbox" />
            <span>{{ pick("自动处理时同步生成/更新 LLM Wiki 页面", "Compile LLM Wiki pages during auto-processing") }}</span>
          </label>
          <label class="f-check-label" for="drive-watch-retract">
            <input id="drive-watch-retract" v-model="form.retract_on_remote_delete" type="checkbox" />
            <span>{{ pick("当云端文档被删除时，自动回收知识库文档与对应动态本体事实", "Automatically retract document & ontology facts when deleted on Drive") }}</span>
          </label>
        </div>
      </form>
    </div>

    <template #footer>
      <FluentButton
        id="btn-drive-test-conn"
        type="button"
        appearance="secondary"
        :loading="testConnAction.loading.value"
        @click="testConnAction.run()"
      >
        {{ pick("测试连接", "Test Connection") }}
      </FluentButton>
      <FluentButton
        id="btn-drive-save-scan-watch"
        type="submit"
        :form="formId"
        appearance="secondary"
        :loading="saveWatchAction.loading.value"
        @click="pendingScanAfterSave = true"
      >
        {{ pick("保存并扫描变更", "Save & Scan") }}
      </FluentButton>
      <FluentButton
        id="btn-drive-save-watch"
        type="submit"
        :form="formId"
        appearance="primary"
        :loading="saveWatchAction.loading.value"
        @click="pendingScanAfterSave = false"
      >
        {{ pick("保存配置", "Save Config") }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>

<style scoped>
.f-watch-drawer-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-xl);
  accent-color: var(--color-brand-background);
}

.f-watch-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
}

.f-section-title {
  margin: 0;
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
}

.f-watch-name-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-watch-name {
  font-weight: var(--font-weight-semibold);
}

.f-watch-ref,
.f-watch-provider {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-watch-err {
  margin-top: 2px;
  font-size: var(--font-size-200);
  color: var(--color-status-danger-fg);
}

.f-mode-text {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-1);
}

.f-watch-row-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.f-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-m);
}

.f-check-group {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-check-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: var(--font-size-300);
  color: var(--color-neutral-foreground-1);
  cursor: pointer;
}

@media (max-width: 640px) {
  .f-grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
