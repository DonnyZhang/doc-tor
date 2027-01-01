<script setup lang="ts">
import { computed, nextTick, ref, useId, watch } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDriveStore } from "@/stores/drive";
import type { DriveStorageSetupResponse } from "@/types/api";

const emit = defineEmits<{
  (e: "configured"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();
const driveStore = useDriveStore();

const uid = useId();
const formId = `f-drive-onboard-form-${uid}`;
const stepHeadingRef = ref<HTMLElement | null>(null);

const step = ref<1 | 2 | 3>(1);
const setupMode = ref<"create" | "bind">("bind");
const folderName = ref("");
const existingFolderRef = ref("");
const setupResult = ref<DriveStorageSetupResponse | null>(null);
const bindError = ref<string | null>(null);

const stepsMeta = computed(() => [
  { id: 1 as const, label: pick("1. 授权 Google Drive", "1. Authorize Drive") },
  { id: 2 as const, label: pick("2. 选择存储目录", "2. Choose Folder") },
  { id: 3 as const, label: pick("3. 绑定完成", "3. Ready") },
]);

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 100 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}

const quotaSummary = computed(() => {
  const q = authStore.driveAbout?.quota;
  if (!q) return null;
  if (q.unlimited) {
    return pick(`已用 ${formatBytes(q.usage_bytes)} · 不限容量`, `${formatBytes(q.usage_bytes)} used · Unlimited`);
  }
  if (!q.limit_bytes) return null;
  const pct = Math.min(100, Math.round((q.usage_bytes / q.limit_bytes) * 100));
  return `${formatBytes(q.usage_bytes)} / ${formatBytes(q.limit_bytes)} (${pct}%)`;
});

watch(
  () => authStore.onboardingOpen,
  (isOpen) => {
    if (isOpen) {
      step.value = authStore.hasValidDriveToken ? 2 : 1;
      setupMode.value = "bind";
      folderName.value = "";
      existingFolderRef.value = authStore.storageProfile?.driveFolderId || "";
      setupResult.value = null;
      bindError.value = null;
    }
  },
);

async function goToStep(nextStep: 1 | 2 | 3) {
  step.value = nextStep;
  await nextTick();
  stepHeadingRef.value?.focus({ preventScroll: true });
}

const authorizeAction = useAsyncAction(async (scopeMode: "drive.file" | "drive" = "drive") => {
  const ok = await authStore.reconnectDrive(scopeMode);
  if (ok) {
    toast.success(pick("Google Drive API 权限已授权", "Google Drive API authorized."));
    await goToStep(2);
  } else if (authStore.authError) {
    toast.error(authStore.authError);
  }
});

const confirmSetupAction = useAsyncAction(async () => {
  bindError.value = null;
  const cleanedFolderName = folderName.value.trim();
  const cleanedFolderRef = existingFolderRef.value.trim();

  if (setupMode.value === "create") {
    if (!cleanedFolderName) {
      const msg = pick("请填写要新建的目录名称（不可留空）。", "Enter a folder name to create (cannot be blank).");
      bindError.value = msg;
      toast.warning(msg);
      return;
    }
    if (cleanedFolderName.includes("/") || cleanedFolderName.includes("\\")) {
      const msg = pick("请输入有效的目录名称（不能包含斜杠）。", "Enter a valid folder name without slashes.");
      bindError.value = msg;
      toast.warning(msg);
      return;
    }
  } else if (!cleanedFolderRef) {
    const msg = pick("请粘贴已有 Google Drive 目录链接或 Folder ID。", "Paste a Google Drive folder URL or ID.");
    bindError.value = msg;
    toast.warning(msg);
    return;
  }

  try {
    const res = await authStore.setupDriveStorage({
      mode: setupMode.value,
      folderName: setupMode.value === "create" ? cleanedFolderName : undefined,
      folderRef: setupMode.value === "bind" ? cleanedFolderRef : undefined,
    });
    setupResult.value = res;
    if (res.watch_id) {
      driveStore.activeWatchId = res.watch_id;
    }
    await Promise.all([driveStore.fetchWatches(res.folder_id), driveStore.fetchStatus()]);
    toast.success(
      res.created
        ? pick(`已在您的 Google Drive 创建「${res.folder_name}」并设为同步目录`, `Created '${res.folder_name}' in Google Drive.`)
        : pick(`已绑定 Google Drive 目录「${res.folder_name}」为同步目录`, `Bound '${res.folder_name}' as your Drive sync folder.`),
    );
    emit("configured");
    await goToStep(3);
  } catch (err) {
    bindError.value = err instanceof Error ? err.message : String(err);
  }
});

const syncExistingAction = useAsyncAction(async () => {
  // 不强制传 true，遵循同步目录的处理策略
  const res = await authStore.syncFromDrive();
  toast.success(
    pick(
      `已扫描 ${res.total_discovered} 项云端文件（待处理新文档 ${res.pending_new} 项）`,
      `Scanned ${res.total_discovered} Drive items (${res.pending_new} new).`,
    ),
  );
  emit("configured");
  authStore.onboardingOpen = false;
});
</script>

<template>
  <FluentDrawer
    :open="authStore.onboardingOpen"
    size="md"
    :title="pick('设置 Google Drive 同步目录', 'Set Up Google Drive Sync Folder')"
    :subtitle="pick('绑定您的专属目录 · 使用 Google Drive API 持久存储上传数据', 'Bind your folder · Store uploads directly in your Google Drive')"
    @update:open="authStore.onboardingOpen = $event"
  >
    <div class="f-onboard-wrap">
      <nav :aria-label="pick('配置步骤', 'Setup progress')">
        <ol class="f-stepper">
          <li
            v-for="s in stepsMeta"
            :key="s.id"
            class="f-step-item"
            :class="{ 'is-active': step === s.id, 'is-done': step > s.id }"
            :aria-current="step === s.id ? 'step' : undefined"
          >
            {{ s.label }}
          </li>
        </ol>
      </nav>

      <!-- Step 1: Welcome & Drive OAuth -->
      <section v-if="step === 1" class="f-onboard-section">
        <h3 ref="stepHeadingRef" tabindex="-1" class="f-step-heading">
          {{ pick(`欢迎，${authStore.user?.displayName || "Google 用户"}`, `Welcome, ${authStore.user?.displayName || "Google User"}`) }}
        </h3>
        <p class="f-step-desc">
          {{
            pick(
              "绑定您的 Google Drive 目录后，今后您在 doc-tor 上传的文件与文本都会直接通过 Google Drive REST API v3 写入您自己的云盘空间，数据完全归您掌控、跨设备持久化且不依赖云端临时磁盘。",
              "Bind a folder in your Google Drive so every file you upload to doc-tor is stored directly in your own Drive via Google Drive REST API v3.",
            )
          }}
        </p>

        <div class="f-onboard-card">
          <div class="f-kv-row">
            <span class="f-kv-label">{{ pick("当前账号", "Google Account") }}</span>
            <span class="f-kv-val">{{ authStore.user?.email || authStore.user?.displayName }}</span>
          </div>
          <div class="f-kv-row">
            <span class="f-kv-label">{{ pick("Drive API 状态", "Drive API Status") }}</span>
            <FluentBadge :tone="authStore.hasValidDriveToken ? 'success' : 'warning'">
              {{ authStore.hasValidDriveToken ? pick("已授权", "Authorized") : pick("待授权", "Needs Authorization") }}
            </FluentBadge>
          </div>
          <div v-if="quotaSummary" class="f-kv-row">
            <span class="f-kv-label">{{ pick("Google Drive 空间", "Drive Quota") }}</span>
            <span class="f-kv-val f-num">{{ quotaSummary }}</span>
          </div>
        </div>

        <div v-if="authStore.popupFallbackUrl" class="f-fallback-box">
          <span>{{ pick("弹窗受限？请在独立浏览器标签页打开完成授权：", "Popup blocked? Open in a browser tab:") }}</span>
          <a :href="authStore.popupFallbackUrl" target="_blank" rel="noopener noreferrer" class="f-link">
            {{ pick("在浏览器中打开登录", "Open in Browser to Sign In") }}
          </a>
        </div>
      </section>

      <!-- Step 2: Bind or Create Folder -->
      <section v-else-if="step === 2" class="f-onboard-section">
        <h3 ref="stepHeadingRef" tabindex="-1" class="f-step-heading">
          {{ pick("选择您的 Google Drive 同步目录", "Choose Your Google Drive Sync Folder") }}
        </h3>
        <p class="f-step-desc">
          {{
            pick(
              "系统不会预设默认目录。完成绑定后，所有上传、分享收录和 LinkML 同步都会统一使用您配置的目录。",
              "No default folder is assumed. Once configured, uploads, shared captures, and LinkML sync all use your chosen folder.",
            )
          }}
        </p>

        <form :id="formId" class="f-form-stack" @submit.prevent="confirmSetupAction.run()">
          <fieldset class="f-radio-fieldset">
            <legend class="f-label">{{ pick("目录配置方式", "Folder Mode") }}</legend>

            <label class="f-radio-card" :class="{ 'is-selected': setupMode === 'bind' }">
              <input v-model="setupMode" type="radio" name="drive_mode" value="bind" />
              <div class="f-radio-body">
                <strong>{{ pick("绑定已有 Google Drive 目录（推荐）", "Bind existing Google Drive folder (Recommended)") }}</strong>
                <span class="f-muted">
                  {{
                    pick(
                      "粘贴您在 Google Drive 中已准备好的文件夹链接或 Folder ID，立即开始同步原文档与 LinkML 产物。",
                      "Paste an existing Google Drive folder URL or Folder ID to sync source files and LinkML artifacts.",
                    )
                  }}
                </span>
              </div>
            </label>

            <label class="f-radio-card" :class="{ 'is-selected': setupMode === 'create' }">
              <input v-model="setupMode" type="radio" name="drive_mode" value="create" />
              <div class="f-radio-body">
                <strong>{{ pick("在云盘根目录新建目录", "Create a new folder in Drive root") }}</strong>
                <span class="f-muted">
                  {{
                    pick(
                      "自定义一个清晰的目录名称，在您的 Google Drive 根目录创建并绑定为专属同步空间。",
                      "Specify your own folder name to create and bind a new folder in your Google Drive root.",
                    )
                  }}
                </span>
              </div>
            </label>
          </fieldset>

          <div v-if="setupMode === 'bind'" class="f-form-stack">
            <label class="f-field">
              <span class="f-label">{{ pick("Google Drive 目录链接或 Folder ID", "Folder URL or Folder ID") }}</span>
              <input
                v-model="existingFolderRef"
                name="folder_ref"
                type="text"
                inputmode="url"
                enterkeyhint="done"
                class="f-input"
                autocomplete="off"
                spellcheck="false"
                required
                placeholder="https://drive.google.com/drive/folders/14PL53..."
              />
            </label>
            <div v-if="authStore.driveScopeMode !== 'drive'" class="f-scope-tip">
              <span>
                {{
                  pick(
                    "提示：绑定外部预先创建的目录需要完整 Drive 权限。",
                    "Tip: Binding a pre-existing external folder requires full Drive access.",
                  )
                }}
              </span>
              <FluentButton
                type="button"
                size="sm"
                appearance="secondary"
                :loading="authorizeAction.loading.value"
                @click="authorizeAction.run('drive')"
              >
                {{ pick("授权访问已有目录", "Grant Full Drive Access") }}
              </FluentButton>
            </div>
          </div>

          <label v-else class="f-field">
            <span class="f-label">{{ pick("新建目录名称", "New Folder Name") }}</span>
            <input
              v-model="folderName"
              name="folder_name"
              type="text"
              enterkeyhint="done"
              class="f-input"
              autocomplete="off"
              spellcheck="false"
              maxlength="120"
              required
              :placeholder="pick('例如：我的知识库目录', 'e.g. My Knowledge Base')"
            />
          </label>

          <p v-if="bindError" class="f-error-text" role="alert">{{ bindError }}</p>
        </form>
      </section>

      <!-- Step 3: Done -->
      <section v-else class="f-onboard-section">
        <h3 ref="stepHeadingRef" tabindex="-1" class="f-step-heading">
          {{ pick("Google Drive 存储空间已就绪", "Google Drive Storage Ready") }}
        </h3>
        <p class="f-step-desc">
          {{
            pick(
              "今后所有上传文档将默认通过 Google Drive API 直接存入以下目录，并在知识库中自动剖析本体。",
              "All future uploads will be stored directly in this Google Drive folder via the Drive API.",
            )
          }}
        </p>

        <div v-if="setupResult" class="f-onboard-card">
          <div class="f-kv-row">
            <span class="f-kv-label">{{ pick("已绑定目录", "Bound Folder") }}</span>
            <strong class="f-kv-val">{{ setupResult.folder_name }}</strong>
          </div>
          <div class="f-kv-row">
            <span class="f-kv-label">{{ pick("Folder ID", "Folder ID") }}</span>
            <code class="f-code">{{ setupResult.folder_id }}</code>
          </div>
          <div class="f-kv-row">
            <span class="f-kv-label">{{ pick("目录内现有文档", "Existing Files") }}</span>
            <span class="f-kv-val f-num">{{ setupResult.existing_file_count }}</span>
          </div>
          <div class="f-kv-row">
            <span class="f-kv-label">{{ pick("云盘直达", "Open in Drive") }}</span>
            <a :href="setupResult.folder_url" target="_blank" rel="noopener noreferrer" class="f-link">
              {{ pick("在 Google Drive 中查看 ↗", "Open in Google Drive ↗") }}
            </a>
          </div>
        </div>
      </section>
    </div>

    <template #footer>
      <template v-if="step === 1">
        <FluentButton @click="authStore.skipOnboarding()">
          {{ pick("稍后设置", "Skip for now") }}
        </FluentButton>
        <FluentButton
          v-if="!authStore.hasValidDriveToken"
          appearance="primary"
          :loading="authorizeAction.loading.value"
          @click="authorizeAction.run('drive')"
        >
          {{ pick("授权 Google Drive", "Authorize Google Drive") }}
        </FluentButton>
        <FluentButton v-else appearance="primary" @click="goToStep(2)">
          {{ pick("下一步：选择目录", "Next: Choose Folder") }}
        </FluentButton>
      </template>

      <template v-else-if="step === 2">
        <FluentButton @click="authStore.skipOnboarding()">
          {{ pick("稍后设置", "Skip for now") }}
        </FluentButton>
        <FluentButton
          type="submit"
          :form="formId"
          appearance="primary"
          :loading="confirmSetupAction.loading.value"
        >
          {{ pick("确认并绑定目录", "Bind Google Drive Folder") }}
        </FluentButton>
      </template>

      <template v-else>
        <FluentButton
          v-if="(setupResult?.existing_file_count ?? 0) > 0"
          appearance="secondary"
          :loading="syncExistingAction.loading.value"
          @click="syncExistingAction.run()"
        >
          {{ pick("立即同步已有文档", "Sync Existing Files Now") }}
        </FluentButton>
        <FluentButton appearance="primary" @click="authStore.onboardingOpen = false">
          {{ pick("开始使用", "Start Using doc-tor") }}
        </FluentButton>
      </template>
    </template>
  </FluentDrawer>
</template>

<style scoped>
.f-onboard-wrap {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-stepper {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  list-style: none;
  margin: 0;
  padding: 0;
}

.f-step-item {
  font-size: var(--font-size-200);
  padding: 4px 10px;
  border-radius: var(--radius-circular);
  background: var(--color-neutral-background-3);
  color: var(--color-neutral-foreground-3);
}

.f-step-item.is-active {
  background: var(--color-brand-background-2);
  color: var(--color-brand-foreground-2);
  font-weight: var(--font-weight-semibold);
}

.f-step-item.is-done {
  background: var(--color-status-success-bg);
  color: var(--color-status-success-fg);
}

.f-onboard-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-step-heading {
  margin: 0;
  font-size: var(--font-size-500);
  font-weight: var(--font-weight-semibold);
  outline: none;
}

.f-step-desc {
  margin: 0;
  color: var(--color-neutral-foreground-2);
  line-height: 1.6;
}

.f-onboard-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: var(--space-m);
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
}

.f-kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.f-kv-label {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-kv-val {
  font-size: var(--font-size-300);
  overflow-wrap: anywhere;
}

.f-radio-fieldset {
  border: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.f-radio-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px;
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  cursor: pointer;
}

.f-radio-card.is-selected {
  border-color: var(--color-brand-stroke-1);
  background: var(--color-brand-background-2);
}

.f-radio-card input[type="radio"] {
  margin-top: 3px;
  accent-color: var(--color-brand-background);
}

.f-radio-body {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.f-scope-tip,
.f-fallback-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-radius: var(--radius-medium);
  background: var(--color-neutral-background-3);
  font-size: var(--font-size-200);
}

.f-error-text {
  margin: 0;
  color: var(--color-status-danger-fg);
  font-size: var(--font-size-200);
}

.f-code {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-200);
  overflow-wrap: anywhere;
}

.f-link {
  color: var(--color-brand-foreground-link);
  text-decoration: none;
  font-weight: var(--font-weight-medium);
}

.f-link:hover {
  text-decoration: underline;
}

.f-muted {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
