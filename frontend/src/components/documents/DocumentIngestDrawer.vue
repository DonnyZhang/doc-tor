<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { ApiError } from "@/api/client";
import { documentsApi } from "@/api/modules/documents";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { parseTagsCsv } from "@/utils/format";
import { inspectFileForLinkML } from "@/utils/linkmlDetect";

const props = defineProps<{
  open: boolean;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "ingested"): void;
  (e: "openLinkmlImport"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();

const uid = useId();
const drawerId = `ingest-dialog-${uid}`;
const formId = `f-ingest-form-${uid}`;
const fileInputRef = ref<HTMLInputElement | null>(null);

const mode = ref("file");
const selectedFile = ref<File | null>(null);
const url = ref("");
const title = ref("");
const text = ref("");
const tagsInput = ref("");
const saveToDrive = ref(true);
const queueForAgent = ref(false);
const linkmlBlockedReason = ref("");
const inspectingFile = ref(false);
let fileCheckSeq = 0;

const tabs = computed<PivotTab[]>(() => [
  { id: "file", label: pick("上传文件", "Upload File") },
  { id: "url", label: pick("网页 URL", "Web URL") },
  { id: "text", label: pick("文本内容", "Paste Text") },
]);

const willQueueForAgent = computed(
  () => authStore.isDriveStorageActive && queueForAgent.value,
);
const willUploadToDrive = computed(
  () => authStore.isDriveStorageActive && (saveToDrive.value || queueForAgent.value),
);

function onSaveToDriveChange(checked: boolean) {
  saveToDrive.value = checked;
  if (!checked) {
    queueForAgent.value = false;
  }
}

function onQueueForAgentChange(checked: boolean) {
  queueForAgent.value = checked;
  if (checked) {
    saveToDrive.value = true;
  }
}

function clearFileInput() {
  fileCheckSeq += 1;
  selectedFile.value = null;
  linkmlBlockedReason.value = "";
  inspectingFile.value = false;
  if (fileInputRef.value) {
    fileInputRef.value.value = "";
  }
}

function resetForm() {
  clearFileInput();
  url.value = "";
  title.value = "";
  text.value = "";
  tagsInput.value = "";
}

async function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0] ?? null;
  selectedFile.value = file;
  linkmlBlockedReason.value = "";
  if (!file) return;

  const seq = ++fileCheckSeq;
  inspectingFile.value = true;
  try {
    const result = await inspectFileForLinkML(file);
    if (seq !== fileCheckSeq) return;
    if (result.isLinkML) {
      linkmlBlockedReason.value = result.reason || pick("检测到 LinkML YAML 格式文件", "LinkML YAML detected");
    }
  } catch {
    // 客户端预检异常时不阻断，交由后端最终校验拦截
  } finally {
    if (seq === fileCheckSeq) {
      inspectingFile.value = false;
    }
  }
}

function goToLinkMLImport() {
  emit("update:open", false);
  emit("openLinkmlImport");
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      saveToDrive.value = authStore.isDriveStorageActive;
      queueForAgent.value = authStore.isDriveStorageActive && authStore.offlineAgentQueueMode;
    } else if (!submitAction.loading.value) {
      clearFileInput();
    }
  },
);

const reconnectDriveAction = useAsyncAction(async () => {
  const ok = await authStore.reconnectDrive();
  if (ok) {
    toast.success(pick("Google Drive 授权已续期，可直接上传", "Google Drive reconnected."));
  } else if (authStore.authError) {
    toast.error(authStore.authError);
  }
});

const signInAction = useAsyncAction(async () => {
  const ok = await authStore.signInWithGoogle("drive");
  if (ok) {
    toast.success(pick("已登录 Google 账号", "Signed in with Google."));
    saveToDrive.value = authStore.isDriveStorageActive;
    queueForAgent.value = authStore.isDriveStorageActive && authStore.offlineAgentQueueMode;
  } else if (authStore.authError) {
    toast.error(authStore.authError);
  }
});

const submitAction = useAsyncAction(async () => {
  if (mode.value === "file" && linkmlBlockedReason.value) {
    toast.warning(
      pick(
        "检测到 LinkML YAML 格式文件（处理后的文件），不能作为待处理原文档上传或处理",
        "LinkML YAML artifact cannot be uploaded as a source document.",
      ),
    );
    return;
  }

  const tags = parseTagsCsv(tagsInput.value);
  let useQueue = willQueueForAgent.value;
  let useDrive = willUploadToDrive.value;

  if (useDrive && !authStore.hasValidDriveToken) {
    const ok = await authStore.reconnectDrive();
    if (!ok) {
      toast.warning(
        pick(
          "请先重新授权 Google Drive 访问令牌后再上传至您的云盘",
          "Please reconnect Google Drive before uploading to Drive.",
        ),
      );
      return;
    }
    useDrive = authStore.isDriveStorageReady;
    useQueue = useQueue && authStore.isDriveStorageReady;
  }

  let storedInDrive = false;
  let ontologyDeferred = false;
  try {
    if (mode.value === "file") {
      if (!selectedFile.value) {
        toast.warning(pick("请先选择要上传的文件", "Please choose a file first."));
        return;
      }
      const res = await documentsApi.uploadFile(selectedFile.value, tags, {
        saveToDrive: useDrive,
        queueForAgent: useQueue,
        deferOntology: useQueue,
      });
      storedInDrive = Boolean(res.drive_file);
      ontologyDeferred = Boolean(res.ontology_deferred);
    } else if (mode.value === "url") {
      if (!url.value.trim()) {
        toast.warning(pick("请输入有效的网页地址", "Please enter a valid URL."));
        return;
      }
      const res = await documentsApi.ingestUrl({
        url: url.value.trim(),
        title: title.value.trim() || undefined,
        tags,
        saveToDrive: useDrive,
        queueForAgent: useQueue,
        deferOntology: useQueue,
      });
      storedInDrive = Boolean(res.drive_file);
      ontologyDeferred = Boolean(res.ontology_deferred);
    } else {
      if (!title.value.trim() || !text.value.trim()) {
        toast.warning(pick("请填写标题和正文内容", "Title and content are required."));
        return;
      }
      const res = await documentsApi.ingestText({
        title: title.value.trim(),
        content: text.value,
        tags,
        saveToDrive: useDrive,
        queueForAgent: useQueue,
        deferOntology: useQueue,
      });
      storedInDrive = Boolean(res.drive_file);
      ontologyDeferred = Boolean(res.ontology_deferred);
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 400 && err.code === "linkml_artifact_not_ingestible") {
      linkmlBlockedReason.value = err.message;
      toast.warning(err.message);
      return;
    }
    throw err;
  }

  if (ontologyDeferred || useQueue) {
    toast.success(
      pick(
        `已存入 Google Drive「${authStore.storageProfile?.driveFolderName}」离线 Agent 队列（跳过在线 LLM，待 LinkML 回传）`,
        `Queued in Google Drive '${authStore.storageProfile?.driveFolderName}' for offline Agent (LLM skipped, awaiting LinkML return).`,
      ),
    );
  } else if (storedInDrive) {
    toast.success(
      pick(
        `文档已存入 Google Drive「${authStore.storageProfile?.driveFolderName}」并完成剖析`,
        `Saved to Google Drive '${authStore.storageProfile?.driveFolderName}' and dissected.`,
      ),
    );
  } else {
    toast.success(pick("文档已成功摄取并完成剖析", "Document ingested successfully."));
  }
  resetForm();
  emit("update:open", false);
  emit("ingested");
});
</script>

<template>
  <FluentDrawer
    :drawer-id="drawerId"
    :open="open"
    size="sm"
    :title="pick('添加文档', 'Add Document')"
    @update:open="emit('update:open', $event)"
  >
    <div class="f-form-stack">
      <FluentPivot v-model="mode" :tabs="tabs" :aria-label="pick('导入方式', 'Ingest mode')" />

      <!-- Google Drive Persistent Storage & Offline Agent Queue Target Strip -->
      <div class="f-drive-dest">
        <template v-if="authStore.isDriveStorageActive">
          <div class="f-drive-dest-head">
            <span class="f-drive-dest-label">
              {{ pick("存储位置", "Storage") }}:
              <strong>Google Drive · {{ authStore.storageProfile?.driveFolderName }}</strong>
            </span>
            <FluentBadge :tone="authStore.hasValidDriveToken ? 'success' : 'warning'">
              {{ authStore.hasValidDriveToken ? pick("Drive API 就绪", "API Ready") : pick("需重新授权", "Reconnect") }}
            </FluentBadge>
          </div>
          <label class="f-drive-check">
            <input
              type="checkbox"
              name="save_to_drive"
              :checked="saveToDrive"
              @change="onSaveToDriveChange(($event.target as HTMLInputElement).checked)"
            />
            <span>{{ pick("通过 Google Drive API 持久保存原件", "Store original file in Google Drive via API") }}</span>
          </label>
          <label class="f-drive-check">
            <input
              type="checkbox"
              name="queue_for_agent"
              :checked="queueForAgent"
              @change="onQueueForAgentChange(($event.target as HTMLInputElement).checked)"
            />
            <span>{{
              pick(
                "存入 Drive 离线 Agent 队列（跳过在线 LLM，待 LinkML 回传）",
                "Queue to Drive offline Agent (skip online LLM, await LinkML return)",
              )
            }}</span>
          </label>
          <FluentButton
            v-if="willUploadToDrive && !authStore.hasValidDriveToken"
            type="button"
            size="sm"
            appearance="secondary"
            :loading="reconnectDriveAction.loading.value"
            @click="reconnectDriveAction.run()"
          >
            {{ pick("一键重新授权 Google Drive", "Reconnect Google Drive") }}
          </FluentButton>
        </template>

        <template v-else-if="authStore.isSignedIn">
          <div class="f-drive-dest-head">
            <span class="f-drive-dest-label">
              {{ pick("尚未绑定 Google Drive 存储目录", "Google Drive storage not configured") }}
            </span>
            <FluentButton
              type="button"
              size="sm"
              appearance="secondary"
              @click="
                emit('update:open', false);
                authStore.openOnboarding();
              "
            >
              {{ pick("立即绑定", "Set Up") }}
            </FluentButton>
          </div>
        </template>

        <template v-else>
          <div class="f-drive-dest-head">
            <span class="f-drive-dest-label">
              {{ pick("登录 Google 账号后可将上传数据持久存至 Google Drive", "Sign in with Google to save uploads to your Drive") }}
            </span>
            <FluentButton
              type="button"
              size="sm"
              appearance="subtle"
              :loading="signInAction.loading.value"
              @click="signInAction.run()"
            >
              {{ pick("Google 登录", "Sign in") }}
            </FluentButton>
          </div>
        </template>
      </div>

      <form :id="formId" class="f-form-stack" @submit.prevent="submitAction.run()">
        <template v-if="mode === 'file'">
          <label class="f-field">
            <span class="f-label">{{ pick("选择文件", "File") }}</span>
            <input ref="fileInputRef" name="file" type="file" class="f-input" @change="onFileChange" />
          </label>
          <div v-if="linkmlBlockedReason" class="f-linkml-alert" role="alert">
            <div class="f-linkml-alert-text">
              <strong>
                {{
                  pick(
                    "检测到 LinkML YAML 格式文件（处理后的文件），不能作为待处理原文档上传或处理",
                    "Detected LinkML YAML artifact (processed file); cannot be uploaded as a source document.",
                  )
                }}
              </strong>
              <span>{{ linkmlBlockedReason }}</span>
            </div>
            <FluentButton
              type="button"
              size="sm"
              appearance="primary"
              @click="goToLinkMLImport"
            >
              {{ pick("前往 LinkML 导入", "Go to LinkML Import") }}
            </FluentButton>
          </div>
        </template>

        <template v-else-if="mode === 'url'">
          <label class="f-field">
            <span class="f-label">URL</span>
            <input
              v-model="url"
              name="url"
              type="url"
              class="f-input"
              placeholder="https://example.com/report.pdf"
              required
            />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("自定义标题（可选）", "Title (optional)") }}</span>
            <input v-model="title" name="title" type="text" class="f-input" />
          </label>
        </template>

        <template v-else>
          <label class="f-field">
            <span class="f-label">{{ pick("文档标题", "Title") }}</span>
            <input v-model="title" name="title" type="text" class="f-input" required />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("Markdown / 正文", "Content") }}</span>
            <textarea v-model="text" name="content" class="f-textarea" rows="8" required />
          </label>
        </template>

        <label class="f-field">
          <span class="f-label">{{ pick("标签（逗号分隔，可选）", "Tags (comma-separated)") }}</span>
          <input v-model="tagsInput" name="tags" type="text" class="f-input" placeholder="finance, hsbc, 2026" />
        </label>
      </form>
    </div>

    <template #footer>
      <FluentButton @click="emit('update:open', false)">{{ pick("取消", "Cancel") }}</FluentButton>
      <FluentButton
        type="submit"
        :form="formId"
        appearance="primary"
        :loading="submitAction.loading.value || inspectingFile"
        :disabled="mode === 'file' && Boolean(linkmlBlockedReason)"
      >
        {{
          willQueueForAgent
            ? pick("存入 Drive 离线队列", "Queue to Drive for Agent")
            : willUploadToDrive
              ? pick("存入 Google Drive 并摄取", "Save to Drive & Ingest")
              : pick("开始添加", "Ingest")
        }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>

<style scoped>
.f-drive-dest {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
  font-size: var(--font-size-200);
}

.f-drive-dest-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.f-drive-dest-label {
  color: var(--color-neutral-foreground-2);
  min-width: 0;
  overflow-wrap: anywhere;
}

.f-drive-check {
  display: inline-flex;
  align-items: flex-start;
  gap: 6px;
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
}

.f-drive-check input {
  margin-top: 2px;
  flex-shrink: 0;
  accent-color: var(--color-brand-background);
}

.f-linkml-alert {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-status-warning-fg);
  background: var(--color-status-warning-bg);
  color: var(--color-status-warning-fg);
  font-size: var(--font-size-200);
}

.f-linkml-alert-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
  line-height: 1.45;
}
</style>
