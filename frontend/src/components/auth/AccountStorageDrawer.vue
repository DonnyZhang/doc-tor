<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  getApiBaseUrl,
  probeServerHealth,
  resetApiBaseUrl,
  setApiBaseUrl,
  validateApiBaseUrl,
} from "@/api/client";
import DriveOAuthPanel from "@/components/auth/DriveOAuthPanel.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { hasConfiguredAndroidOAuthClientId } from "@/tauri/config";
import { getAndroidOAuthConfigMissingMessage } from "@/tauri/messages";
import { isTauriRuntime } from "@/utils/runtime";

const emit = defineEmits<{
  (e: "synced"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();
const inTauri = isTauriRuntime();
const nativeOAuthConfigured = computed(() =>
  inTauri ? hasConfiguredAndroidOAuthClientId() && authStore.isTauriOAuthConfigured : true,
);

const apiBaseUrlInput = ref(getApiBaseUrl());
const savedApiBaseUrl = ref(getApiBaseUrl());
const apiBaseUrlStatus = ref<"idle" | "ok" | "error">("idle");
const apiBaseUrlMessage = ref("");

watch(
  () => authStore.accountDrawerOpen,
  (isOpen) => {
    if (isOpen) {
      const current = getApiBaseUrl();
      apiBaseUrlInput.value = current;
      savedApiBaseUrl.value = current;
      apiBaseUrlStatus.value = "idle";
      apiBaseUrlMessage.value = "";
    }
  },
);

const saveAndTestApiBaseAction = useAsyncAction(async () => {
  apiBaseUrlStatus.value = "idle";
  apiBaseUrlMessage.value = "";
  let normalized = "";
  try {
    normalized = validateApiBaseUrl(apiBaseUrlInput.value);
  } catch (err) {
    apiBaseUrlStatus.value = "error";
    apiBaseUrlMessage.value =
      err instanceof Error
        ? err.message
        : pick(
            "无法连接云端服务，请检查网络及服务地址配置后重试",
            "Unable to reach cloud service. Check network and URL.",
          );
    toast.warning(apiBaseUrlMessage.value);
    return;
  }

  try {
    await probeServerHealth(normalized);
    const persisted = setApiBaseUrl(normalized);
    apiBaseUrlInput.value = persisted;
    savedApiBaseUrl.value = persisted;
    apiBaseUrlStatus.value = "ok";
    apiBaseUrlMessage.value = persisted
      ? pick(`已保存并连接云端服务：${persisted}`, `Saved and connected: ${persisted}`)
      : pick("已恢复默认同源地址并验证连通", "Reset to default same-origin endpoint.");
    toast.success(apiBaseUrlMessage.value);
    emit("synced");
  } catch {
    apiBaseUrlStatus.value = "error";
    apiBaseUrlMessage.value = pick(
      "无法连接云端服务，请检查网络及服务地址配置后重试",
      "Unable to reach cloud service. Check network and URL.",
    );
    toast.warning(apiBaseUrlMessage.value);
  }
});

function handleResetApiBaseUrl(): void {
  resetApiBaseUrl();
  apiBaseUrlInput.value = "";
  savedApiBaseUrl.value = "";
  apiBaseUrlStatus.value = "idle";
  apiBaseUrlMessage.value = pick("已恢复默认服务地址", "Reset to default service URL.");
  toast.info(apiBaseUrlMessage.value);
  emit("synced");
}

const nativeSignInAction = useAsyncAction(async () => {
  const ok = await authStore.signInWithGoogle("drive");
  if (ok) {
    toast.success(
      pick(
        `已登录：${authStore.user?.displayName || authStore.user?.email || "Google"}`,
        `Signed in as ${authStore.user?.displayName || authStore.user?.email || "Google"}`,
      ),
    );
  } else if (authStore.authError) {
    toast.warning(authStore.authError);
  }
});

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

const quotaInfo = computed(() => {
  const q = authStore.driveAbout?.quota;
  if (!q) return null;
  if (q.unlimited) {
    return {
      text: pick(`已用 ${formatBytes(q.usage_bytes)} · 不限容量`, `${formatBytes(q.usage_bytes)} used · Unlimited`),
      pct: 12,
    };
  }
  if (!q.limit_bytes) return null;
  const pct = Math.min(100, Math.round((q.usage_bytes / q.limit_bytes) * 100));
  return {
    text: `${formatBytes(q.usage_bytes)} / ${formatBytes(q.limit_bytes)} (${pct}%)`,
    pct,
  };
});

const reconnectAction = useAsyncAction(async (scopeMode?: "drive.file" | "drive") => {
  const ok = await authStore.reconnectDrive(scopeMode);
  if (ok) {
    toast.success(pick("Google Drive 访问授权已更新", "Google Drive authorization refreshed."));
  } else if (authStore.authError) {
    toast.error(authStore.authError);
  }
});

const syncAction = useAsyncAction(async () => {
  // 不强制传 true，遵循同步目录的处理策略
  const res = await authStore.syncFromDrive();
  toast.success(
    pick(
      `已从 Google Drive 扫描 ${res.total_discovered} 项（待处理新文档 ${res.pending_new} · 已更新 ${res.pending_updated}）`,
      `Scanned ${res.total_discovered} Drive items (${res.pending_new} new, ${res.pending_updated} updated).`,
    ),
  );
  emit("synced");
});

const toggleDefaultAction = useAsyncAction(async (evt: Event) => {
  const checked = (evt.target as HTMLInputElement).checked;
  await authStore.setDriveStorageEnabled(checked);
  toast.success(
    checked
      ? pick("已开启：所有上传默认存入 Google Drive", "Enabled: uploads will be stored in Google Drive.")
      : pick("已暂停默认存入 Google Drive", "Paused automatic Google Drive upload storage."),
  );
});

const signOutAction = useAsyncAction(async () => {
  await authStore.signOutUser();
  toast.success(pick("已退出 Google 账号", "Signed out."));
});
</script>

<template>
  <FluentDrawer
    :open="authStore.accountDrawerOpen"
    size="sm"
    :title="pick('账号与 Google Drive 存储', 'Account & Google Drive Storage')"
    @update:open="authStore.accountDrawerOpen = $event"
  >
    <div class="f-acct-stack">
      <section class="f-acct-section">
        <div class="f-acct-sec-head">
          <h4>{{ pick("云端服务地址", "Cloud Service URL") }}</h4>
          <FluentBadge
            :tone="
              apiBaseUrlStatus === 'ok'
                ? 'success'
                : apiBaseUrlStatus === 'error'
                  ? 'danger'
                  : inTauri && !savedApiBaseUrl
                    ? 'warning'
                    : 'neutral'
            "
          >
            {{
              apiBaseUrlStatus === "ok"
                ? pick("已连通", "Connected")
                : apiBaseUrlStatus === "error"
                  ? pick("连接失败", "Failed")
                  : savedApiBaseUrl
                    ? pick("已自定义", "Custom")
                    : inTauri
                      ? pick("未配置", "Not Configured")
                      : pick("默认同源", "Same Origin")
            }}
          </FluentBadge>
        </div>

        <div class="f-acct-card">
          <div class="f-field">
            <label class="f-label" for="cloud-api-base-url">
              {{ pick("云端服务地址", "Cloud Service URL") }}
            </label>
            <input
              id="cloud-api-base-url"
              v-model="apiBaseUrlInput"
              class="f-input"
              type="url"
              inputmode="url"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('请输入部署在 Google Cloud Run 的完整访问地址', 'Enter full Cloud Run service URL')"
            />
          </div>
          <p
            v-if="apiBaseUrlMessage"
            class="f-api-url-msg"
            :class="`is-${apiBaseUrlStatus}`"
            role="status"
          >
            {{ apiBaseUrlMessage }}
          </p>
          <div class="f-acct-actions">
            <FluentButton
              appearance="primary"
              size="sm"
              :loading="saveAndTestApiBaseAction.loading.value"
              @click="saveAndTestApiBaseAction.run()"
            >
              {{ pick("保存并测试连接", "Save & Test Connection") }}
            </FluentButton>
            <FluentButton
              v-if="savedApiBaseUrl || apiBaseUrlInput"
              appearance="subtle"
              size="sm"
              @click="handleResetApiBaseUrl"
            >
              {{ pick("恢复默认", "Reset") }}
            </FluentButton>
          </div>
        </div>
      </section>

      <div v-if="authStore.popupFallbackUrl" class="f-acct-card">
        <strong>{{ pick("无法在嵌入式窗口打开 Google 登录弹窗", "Unable to open sign-in popup here") }}</strong>
        <a :href="authStore.popupFallbackUrl" target="_blank" rel="noopener noreferrer" class="f-link">
          {{ pick("在新浏览器标签页打开并登录 ↗", "Open in Browser to Sign In ↗") }}
        </a>
      </div>

      <template v-if="authStore.user">
        <div class="f-profile-row">
          <img
            v-if="authStore.user.photoURL"
            :src="authStore.user.photoURL"
            :alt="authStore.user.displayName"
            class="f-profile-avatar"
            referrerpolicy="no-referrer"
          />
          <div v-else class="f-profile-avatar f-profile-fallback" aria-hidden="true">
            {{ authStore.user.displayName.slice(0, 1).toUpperCase() }}
          </div>
          <div class="f-profile-meta">
            <strong>{{ authStore.user.displayName }}</strong>
            <span class="f-muted f-truncate">{{ authStore.user.email }}</span>
          </div>
        </div>

        <section class="f-acct-section">
          <div class="f-acct-sec-head">
            <h4>{{ pick("Google Drive 数据存储空间", "Google Drive Storage") }}</h4>
            <FluentBadge
              :tone="
                authStore.isDriveStorageReady
                  ? 'success'
                  : authStore.isDriveStorageBound
                    ? 'warning'
                    : 'neutral'
              "
            >
              {{
                authStore.isDriveStorageReady
                  ? pick("API 已连通", "API Connected")
                  : authStore.isDriveStorageBound
                    ? pick("令牌需续期", "Token Expired")
                    : pick("未配置", "Not Configured")
              }}
            </FluentBadge>
          </div>

          <div v-if="!authStore.isDriveStorageBound" class="f-acct-card">
            <p class="f-muted">
              {{
                pick(
                  "尚未绑定 Google Drive 存储目录。配置后，每次上传的文件都将通过 Google Drive API 直接存入您的云盘。",
                  "No Google Drive folder bound yet. Bind a folder so every upload is stored in your Drive via API.",
                )
              }}
            </p>
            <FluentButton appearance="primary" @click="authStore.openOnboarding()">
              {{ pick("立即引导配置 Google Drive", "Configure Google Drive Storage") }}
            </FluentButton>
          </div>

          <div v-else class="f-acct-card">
            <div class="f-kv-row">
              <span class="f-muted">{{ pick("存储目录", "Folder") }}</span>
              <strong>{{ authStore.storageProfile?.driveFolderName }}</strong>
            </div>
            <div class="f-kv-row">
              <span class="f-muted">{{ pick("授权范围", "Scope") }}</span>
              <code class="f-code">{{ authStore.storageProfile?.driveScopeMode || "drive.file" }}</code>
            </div>
            <div v-if="quotaInfo" class="f-quota-block">
              <div class="f-kv-row">
                <span class="f-muted">{{ pick("云盘空间", "Quota") }}</span>
                <span class="f-num">{{ quotaInfo.text }}</span>
              </div>
              <progress class="f-quota-bar" :value="quotaInfo.pct" max="100" />
            </div>

            <label class="f-toggle-row">
              <input
                type="checkbox"
                :checked="authStore.storageProfile?.driveStorageEnabled !== false"
                :disabled="toggleDefaultAction.loading.value"
                @change="toggleDefaultAction.run($event)"
              />
              <span>{{ pick("默认将上传的文件与文本存入此目录", "Store all uploads in this Drive folder by default") }}</span>
            </label>

            <div class="f-acct-actions">
              <FluentButton
                v-if="!authStore.hasValidDriveToken"
                appearance="primary"
                size="sm"
                :loading="reconnectAction.loading.value"
                @click="reconnectAction.run()"
              >
                {{ pick("重新授权 Google Drive", "Reconnect Google Drive") }}
              </FluentButton>
              <FluentButton
                appearance="secondary"
                size="sm"
                :loading="syncAction.loading.value"
                @click="syncAction.run()"
              >
                {{ pick("从 Drive 同步文档", "Sync from Drive") }}
              </FluentButton>
              <FluentButton
                appearance="subtle"
                size="sm"
                @click="authStore.openOnboarding()"
              >
                {{ pick("更换目录", "Change Folder") }}
              </FluentButton>
              <a
                v-if="authStore.storageProfile?.driveFolderUrl"
                :href="authStore.storageProfile.driveFolderUrl"
                target="_blank"
                rel="noopener noreferrer"
                class="f-link f-open-link"
              >
                {{ pick("打开云盘 ↗", "Open Drive ↗") }}
              </a>
            </div>

            <div v-if="authStore.driveScopeMode !== 'drive'" class="f-upgrade-row">
              <FluentButton
                appearance="subtle"
                size="sm"
                :loading="reconnectAction.loading.value"
                @click="reconnectAction.run('drive')"
              >
                {{ pick("升级为全盘 Drive 权限（支持既有目录）", "Upgrade to full Drive scope (existing folders)") }}
              </FluentButton>
            </div>
          </div>
        </section>
      </template>

      <section v-if="inTauri && !authStore.user" class="f-acct-section">
        <div class="f-acct-sec-head">
          <h4>{{ pick("Google 账号授权", "Google Account") }}</h4>
          <FluentBadge :tone="nativeOAuthConfigured ? 'info' : 'warning'">
            {{ nativeOAuthConfigured ? pick("待登录", "Ready") : pick("待配置", "Setup Needed") }}
          </FluentBadge>
        </div>
        <div class="f-acct-card">
          <p v-if="!nativeOAuthConfigured" class="f-muted">
            {{ getAndroidOAuthConfigMissingMessage(pick) }}
          </p>
          <template v-else>
            <p class="f-muted">
              {{
                pick(
                  "登录后即可将分享的微信与 X 文章及图片安全保存至您的 Google Drive 同步目录。",
                  "Sign in to save shared WeChat and X articles and images directly to your Google Drive folder.",
                )
              }}
            </p>
            <div class="f-acct-actions">
              <FluentButton
                appearance="primary"
                size="sm"
                :loading="nativeSignInAction.loading.value"
                @click="nativeSignInAction.run()"
              >
                {{ pick("Google 登录", "Sign in with Google") }}
              </FluentButton>
            </div>
          </template>
        </div>
      </section>

      <DriveOAuthPanel v-if="!inTauri" />
    </div>

    <template #footer>
      <FluentButton @click="authStore.accountDrawerOpen = false">
        {{ pick("关闭", "Close") }}
      </FluentButton>
      <FluentButton
        v-if="authStore.isSignedIn"
        appearance="secondary"
        :loading="signOutAction.loading.value"
        @click="signOutAction.run()"
      >
        {{ pick("退出登录", "Sign Out") }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>

<style scoped>
.f-acct-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-profile-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.f-profile-avatar {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  object-fit: cover;
  flex-shrink: 0;
}

.f-profile-fallback {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--color-brand-background);
  color: var(--color-neutral-foreground-on-brand);
  font-weight: var(--font-weight-medium);
}

.f-profile-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.f-acct-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-acct-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.f-acct-sec-head h4 {
  margin: 0;
  font-size: var(--font-size-300);
}

.f-acct-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: var(--space-m);
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
}

.f-kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.f-quota-block {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.f-quota-bar {
  width: 100%;
  height: 6px;
  accent-color: var(--color-brand-background);
}

.f-toggle-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: var(--font-size-200);
  cursor: pointer;
}

.f-toggle-row input {
  margin-top: 2px;
  accent-color: var(--color-brand-background);
}

.f-acct-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-upgrade-row {
  padding-top: 6px;
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-open-link {
  font-size: var(--font-size-200);
}

.f-link {
  color: var(--color-brand-foreground-link);
  text-decoration: none;
  font-weight: var(--font-weight-medium);
}

.f-link:hover {
  text-decoration: underline;
}

.f-code {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-200);
}

.f-muted {
  margin: 0;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-api-url-msg {
  margin: 0;
  font-size: var(--font-size-200);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.f-api-url-msg.is-ok {
  color: var(--color-status-success-fg);
}

.f-api-url-msg.is-error {
  color: var(--color-status-danger-fg);
}
</style>
