<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { useRouter } from "vue-router";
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
import { extractCleanUrl, isWeChatUrl, isXUrl } from "@/utils/shareUrl";

const props = defineProps<{
  open: boolean;
  initialMode?: "file" | "url" | "text";
  initialUrl?: string;
  initialTitle?: string;
  initialTags?: string;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "ingested"): void;
}>();

const router = useRouter();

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
const linkmlBlockedReason = ref("");
const urlFetchError = ref("");
const inspectingFile = ref(false);
let fileCheckSeq = 0;

const tabs = computed<PivotTab[]>(() => [
  { id: "file", label: pick("上传文件", "Upload File") },
  { id: "url", label: pick("网页 URL", "Web URL") },
  { id: "text", label: pick("文本内容", "Paste Text") },
]);

const willUploadToDrive = computed(
  () => authStore.isDriveStorageActive && saveToDrive.value,
);

function onSaveToDriveChange(checked: boolean) {
  saveToDrive.value = checked;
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
  urlFetchError.value = "";
  url.value = "";
  title.value = "";
  text.value = "";
  tagsInput.value = "";
}

function switchToManualPaste() {
  const cleaned = extractCleanUrl(url.value);
  if (cleaned) {
    url.value = cleaned;
  }
  if (cleaned && isWeChatUrl(cleaned)) {
    const existing = parseTagsCsv(tagsInput.value);
    if (!existing.some((t) => t.toLowerCase() === "wechat-article")) {
      tagsInput.value = [...existing, "wechat-article"].join(", ");
    }
  } else if (cleaned && isXUrl(cleaned)) {
    const existing = parseTagsCsv(tagsInput.value);
    if (!existing.some((t) => t.toLowerCase() === "x-article")) {
      tagsInput.value = [...existing, "x-article"].join(", ");
    }
  }
  urlFetchError.value = "";
  mode.value = "text";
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

function goToDriveSync() {
  emit("update:open", false);
  void router.push({ name: "documents", query: { tab: "drive" } });
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      saveToDrive.value = authStore.isDriveStorageActive;
      urlFetchError.value = "";
      mode.value = props.initialMode ?? "file";
      if (props.initialUrl !== undefined) url.value = props.initialUrl;
      if (props.initialTitle !== undefined) title.value = props.initialTitle;
      if (props.initialTags !== undefined) tagsInput.value = props.initialTags;
    } else if (!submitAction.loading.value) {
      clearFileInput();
      urlFetchError.value = "";
    }
  },
);

watch(url, () => {
  if (urlFetchError.value) urlFetchError.value = "";
});

watch(mode, (nextMode) => {
  if (nextMode !== "url" && urlFetchError.value) urlFetchError.value = "";
});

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
  }

  let storedInDrive = false;
  let uploadedFolderName = authStore.storageProfile?.driveFolderName || "";
  try {
    if (mode.value === "file") {
      if (!selectedFile.value) {
        toast.warning(pick("请先选择要上传的文件", "Please choose a file first."));
        return;
      }
      const res = await documentsApi.uploadFile(selectedFile.value, tags, {
        saveToDrive: useDrive,
        deferOntology: true,
      });
      storedInDrive = Boolean(res.drive_sync?.uploaded ?? res.drive_file);
      if (res.drive_sync?.folder_name) uploadedFolderName = res.drive_sync.folder_name;
    } else if (mode.value === "url") {
      urlFetchError.value = "";
      const cleanedUrl = extractCleanUrl(url.value);
      if (!cleanedUrl) {
        toast.warning(pick("请输入有效的网页地址", "Please enter a valid URL."));
        return;
      }
      const res = await documentsApi.ingestUrl({
        url: cleanedUrl,
        title: title.value.trim() || undefined,
        tags,
        saveToDrive: useDrive,
        deferOntology: true,
      });
      storedInDrive = Boolean(res.drive_sync?.uploaded ?? res.drive_file);
      if (res.drive_sync?.folder_name) uploadedFolderName = res.drive_sync.folder_name;
    } else {
      if (!text.value.trim()) {
        toast.warning(pick("请粘贴正文内容", "Content is required."));
        return;
      }
      const firstLine =
        text.value
          .split(/\r?\n/)
          .map((line) => line.replace(/^#+\s*/, "").trim())
          .find(Boolean) ?? "";
      const resolvedTitle = title.value.trim() || firstLine.slice(0, 60).trim() || "未命名文档";
      const cleanedSourceUrl = extractCleanUrl(url.value);
      const effectiveTags = [...tags];
      const metadata: Record<string, unknown> = {};
      if (cleanedSourceUrl) {
        metadata.source_url = cleanedSourceUrl;
        if (isWeChatUrl(cleanedSourceUrl)) {
          metadata.content_kind = "wechat_article";
          if (!effectiveTags.some((t) => t.toLowerCase() === "wechat-article")) {
            effectiveTags.push("wechat-article");
          }
        } else if (isXUrl(cleanedSourceUrl)) {
          metadata.content_kind = "x_article";
          if (!effectiveTags.some((t) => t.toLowerCase() === "x-article")) {
            effectiveTags.push("x-article");
          }
        }
      }
      const res = await documentsApi.ingestText({
        title: resolvedTitle,
        content: text.value,
        tags: effectiveTags,
        metadata,
        saveToDrive: useDrive,
        deferOntology: true,
      });
      storedInDrive = Boolean(res.drive_sync?.uploaded ?? res.drive_file);
      if (res.drive_sync?.folder_name) uploadedFolderName = res.drive_sync.folder_name;
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 400 && err.code === "linkml_artifact_not_ingestible") {
      linkmlBlockedReason.value = err.message;
      toast.warning(err.message);
      return;
    }
    if (mode.value === "url" && err instanceof ApiError && err.status === 502) {
      urlFetchError.value = err.message;
      toast.warning(err.message);
      return;
    }
    throw err;
  }

  if (storedInDrive) {
    const folderDisplay = uploadedFolderName || authStore.storageProfile?.driveFolderId || "Google Drive";
    toast.success(
      pick(
        `文档已上传至 Drive「${folderDisplay}」，等待 LinkML 建模后自动导入`,
        `Uploaded to Drive '${folderDisplay}' (awaiting LinkML import).`,
      ),
    );
  } else {
    toast.success(
      pick(
        "文档已收录为 Markdown，等待 LinkML 建模后导入",
        "Document saved as Markdown (awaiting LinkML import).",
      ),
    );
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

      <!-- Google Drive Persistent Storage Target Strip -->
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
                    "检测到 LinkML YAML 模型文件，请将该文件上传至 Google Drive 同步目录，并在「文档源 → Drive 同步」中执行「同步 LinkML」导入本地数据库",
                    "Detected LinkML YAML model file. Upload it to your Google Drive sync folder and run Sync LinkML to validate and import it.",
                  )
                }}
              </strong>
              <span>{{ linkmlBlockedReason }}</span>
            </div>
            <FluentButton
              type="button"
              size="sm"
              appearance="primary"
              @click="goToDriveSync"
            >
              {{ pick("前往 Drive 同步", "Go to Drive Sync") }}
            </FluentButton>
          </div>
        </template>

        <template v-else-if="mode === 'url'">
          <label class="f-field">
            <span class="f-label">URL</span>
            <input
              v-model="url"
              name="url"
              type="text"
              inputmode="url"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              enterkeyhint="go"
              class="f-input"
              placeholder="https://mp.weixin.qq.com/s/... 或 https://x.com/..."
              required
            />
          </label>
          <div v-if="urlFetchError" class="f-linkml-alert" role="alert">
            <div class="f-linkml-alert-text">
              <span>{{ urlFetchError }}</span>
            </div>
            <FluentButton
              type="button"
              size="sm"
              appearance="primary"
              @click="switchToManualPaste"
            >
              {{ pick("改用「文本内容」粘贴正文", "Switch to Paste Text") }}
            </FluentButton>
          </div>
          <label class="f-field">
            <span class="f-label">{{ pick("自定义标题（可选）", "Title (optional)") }}</span>
            <input v-model="title" name="title" type="text" enterkeyhint="next" class="f-input" />
          </label>
        </template>

        <template v-else>
          <label class="f-field">
            <span class="f-label">{{ pick("文档标题（可选，留空自动提取首行）", "Title (optional, auto-derived from first line)") }}</span>
            <input v-model="title" name="title" type="text" enterkeyhint="next" class="f-input" />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("原文链接（可选）", "Source URL (optional)") }}</span>
            <input
              v-model="url"
              name="source_url"
              type="text"
              inputmode="url"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              enterkeyhint="next"
              class="f-input"
              placeholder="https://mp.weixin.qq.com/s/..."
            />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("Markdown / 正文", "Content") }}</span>
            <textarea
              v-model="text"
              name="content"
              class="f-textarea"
              rows="8"
              :placeholder="pick('在微信中打开文章 → 复制全文后粘贴到此处，系统会自动格式化为 Markdown 并同步至 Google Drive', 'Paste article text or Markdown here...')"
              required
            />
          </label>
        </template>

        <label class="f-field">
          <span class="f-label">{{ pick("标签（逗号分隔，可选）", "Tags (comma-separated)") }}</span>
          <input
            v-model="tagsInput"
            name="tags"
            type="text"
            enterkeyhint="done"
            class="f-input"
            placeholder="finance, hsbc, 2026"
          />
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
          willUploadToDrive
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
