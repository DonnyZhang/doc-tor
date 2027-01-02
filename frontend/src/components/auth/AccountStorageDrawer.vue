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
const apiTokenInput = ref("");
const apiTokenVisible = ref(false);

const gatewayAuthModeBadge = computed(() => {
  if (authStore.authStatusLoading) {
    return {
      tone: "neutral" as const,
      label: pick("正在探测", "Checking"),
      desc: pick(
        "正在核验当前服务端的鉴权配置，请稍候。",
        "Checking the server authentication configuration.",
      ),
    };
  }
  if (authStore.authStatusFailed || !authStore.authStatusLoaded || !authStore.authMode) {
    return {
      tone: "danger" as const,
      label: pick("探测失败（状态未知）", "Probe Failed (Unknown)"),
      desc:
        authStore.authStatusError ||
        pick(
          "未能确认服务端鉴权模式，已暂停加载工作台数据，请重试探测或检查服务地址。",
          "Unable to confirm the server authentication mode. Workspace loading is paused.",
        ),
    };
  }
  switch (authStore.authMode) {
    case "firebase_id_token":
      return {
        tone: "brand" as const,
        label: pick("Google 身份令牌模式", "Firebase ID Token"),
        desc: pick(
          "业务接口通过 Firebase 身份令牌校验，并严格核验已验证邮箱白名单。",
          "API requests are verified with Firebase ID tokens against the verified email allowlist.",
        ),
      };
    case "api_token":
      return {
        tone: "info" as const,
        label: pick("接口访问令牌模式", "API Token"),
        desc: pick(
          "业务接口通过静态 Bearer 接口访问令牌进行鉴权，令牌仅保存在当前浏览器本地存储。",
          "API requests authenticate with a static Bearer API token stored locally in this browser.",
        ),
      };
    default:
      return {
        tone: "neutral" as const,
        label: pick("本地免鉴权模式", "Open Local"),
        desc: pick(
          "当前仅允许本机回环地址免鉴权访问，适合本地桌面开发与测试环境。",
          "Authentication is disabled for direct loopback requests in local development.",
        ),
      };
  }
});

watch(
  () => authStore.accountDrawerOpen,
  (isOpen) => {
    apiTokenInput.value = "";
    apiTokenVisible.value = false;
    if (isOpen) {
      const current = getApiBaseUrl();
      apiBaseUrlInput.value = current;
      savedApiBaseUrl.value = current;
      apiBaseUrlStatus.value = "idle";
      apiBaseUrlMessage.value = "";
    }
  },
);

watch(
  [() => authStore.canAccessWorkspace, () => authStore.authMode],
  () => {
    apiTokenInput.value = "";
    apiTokenVisible.value = false;
  },
);

const reprobeAuthAction = useAsyncAction(async () => {
  await authStore.probeAuthStatus();
});

const drawerSwitchAccountAction = useAsyncAction(async () => {
  const ok = await authStore.switchAccount();
  if (ok) {
    toast.success(
      pick(
        `已切换账号：${authStore.user?.email || authStore.user?.displayName || "Google"}`,
        `Switched account to ${authStore.user?.email || authStore.user?.displayName || "Google"}`,
      ),
    );
    emit("synced");
  } else if (authStore.authError) {
    toast.warning(authStore.authError);
  }
});

function handleSaveApiToken(): void {
  const ok = authStore.saveApiToken(apiTokenInput.value);
  if (!ok) {
    toast.warning(
      pick("请输入有效的接口访问令牌", "Please enter a valid API access token."),
    );
    return;
  }
  apiTokenInput.value = "";
  apiTokenVisible.value = false;
  toast.success(pick("已保存接口访问令牌", "API access token saved."));
  emit("synced");
}

function handleClearApiToken(): void {
  authStore.removeApiToken();
  apiTokenInput.value = "";
  apiTokenVisible.value = false;
  toast.info(pick("已清除本地保存的接口访问令牌", "Cleared saved API access token."));
  emit("synced");
}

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
    apiTokenInput.value = "";
    apiTokenVisible.value = false;
    const status = await authStore.probeAuthStatus(persisted);
    if (!status) {
      apiBaseUrlStatus.value = "error";
      apiBaseUrlMessage.value =
        authStore.authStatusError ||
        pick(
          "已连通健康检查，但未能确认服务端鉴权状态，请稍后重试探测。",
          "Health check passed, but server authentication status could not be verified.",
        );
      toast.warning(apiBaseUrlMessage.value);
      return;
    }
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

async function handleResetApiBaseUrl(): Promise<void> {
  resetApiBaseUrl();
  const defaultBase = getApiBaseUrl();
  apiBaseUrlInput.value = defaultBase;
  savedApiBaseUrl.value = defaultBase;
  apiTokenInput.value = "";
  apiTokenVisible.value = false;
  apiBaseUrlStatus.value = "idle";
  apiBaseUrlMessage.value = "";
  const status = await authStore.probeAuthStatus(defaultBase);
  if (!status) {
    apiBaseUrlStatus.value = "error";
    apiBaseUrlMessage.value =
      authStore.authStatusError ||
      pick(
        "已重置为默认服务地址，但未能确认服务端鉴权状态，请检查网络或服务配置后重试。",
        "Reset to the default service URL, but server authentication status could not be verified.",
      );
    toast.warning(apiBaseUrlMessage.value);
    return;
  }
  apiBaseUrlStatus.value = "ok";
  apiBaseUrlMessage.value = defaultBase
    ? pick(`已恢复默认服务地址：${defaultBase}`, `Reset to default service URL: ${defaultBase}`)
    : pick("已恢复默认服务地址", "Reset to default service URL.");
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

      <section class="f-acct-section" data-testid="gateway-auth-mode-section">
        <div class="f-acct-sec-head">
          <h4>{{ pick("服务端鉴权模式", "Server Authentication Mode") }}</h4>
          <FluentBadge :tone="gatewayAuthModeBadge.tone">
            {{ gatewayAuthModeBadge.label }}
          </FluentBadge>
        </div>

        <div class="f-acct-card">
          <p class="f-muted">{{ gatewayAuthModeBadge.desc }}</p>

          <div v-if="authStore.isGatewayForbidden" class="f-acct-forbidden" role="alert">
            <FluentBadge tone="danger">
              {{ pick("账号未在白名单", "Not Allowlisted") }}
            </FluentBadge>
            <p class="f-api-url-msg is-error">
              {{ authStore.gatewayForbiddenMessage }}
            </p>
            <div class="f-acct-actions">
              <FluentButton
                type="button"
                appearance="primary"
                size="sm"
                :loading="drawerSwitchAccountAction.loading.value"
                @click="drawerSwitchAccountAction.run()"
              >
                {{ pick("切换账号", "Switch Account") }}
              </FluentButton>
              <FluentButton
                type="button"
                appearance="secondary"
                size="sm"
                :loading="signOutAction.loading.value"
                @click="signOutAction.run()"
              >
                {{ pick("退出登录", "Sign Out") }}
              </FluentButton>
            </div>
          </div>

          <div v-if="authStore.authStatusFailed || authStore.authStatusError" class="f-acct-actions">
            <p class="f-api-url-msg is-error" role="status">
              {{
                authStore.authStatusError ||
                  pick(
                    "未能获取服务端鉴权状态，请检查网络连接与服务地址配置。",
                    "Unable to reach the server authentication status endpoint.",
                  )
              }}
            </p>
            <FluentButton
              type="button"
              appearance="subtle"
              size="sm"
              :loading="reprobeAuthAction.loading.value"
              @click="reprobeAuthAction.run()"
            >
              {{ pick("重新探测", "Retry Probe") }}
            </FluentButton>
          </div>

          <form
            v-if="authStore.supportsApiTokenAuth || authStore.apiTokenConfigured"
            class="f-acct-token-form"
            @submit.prevent="handleSaveApiToken"
          >
            <div class="f-kv-row">
              <label class="f-label" for="gateway-api-token">
                {{ pick("接口访问令牌", "API Access Token") }}
              </label>
              <FluentBadge :tone="authStore.apiTokenConfigured ? 'success' : 'neutral'">
                {{ authStore.apiTokenConfigured ? pick("已保存", "Saved") : pick("未配置", "Not Set") }}
              </FluentBadge>
            </div>
            <div class="f-acct-token-row">
              <input
                id="gateway-api-token"
                v-model="apiTokenInput"
                name="api_token"
                class="f-input f-acct-token-input"
                :type="apiTokenVisible ? 'text' : 'password'"
                autocomplete="current-password"
                autocorrect="off"
                autocapitalize="none"
                spellcheck="false"
                enterkeyhint="done"
                :placeholder="pick('输入新的接口访问令牌（不回显已保存值）', 'Enter new API token (saved value is hidden)')"
              />
              <FluentButton
                type="button"
                appearance="subtle"
                size="sm"
                :aria-pressed="apiTokenVisible"
                @click="apiTokenVisible = !apiTokenVisible"
              >
                {{ apiTokenVisible ? pick("隐藏", "Hide") : pick("显示", "Show") }}
              </FluentButton>
            </div>
            <div class="f-acct-actions">
              <FluentButton type="submit" appearance="primary" size="sm">
                {{ pick("保存令牌", "Save Token") }}
              </FluentButton>
              <FluentButton
                v-if="authStore.apiTokenConfigured"
                type="button"
                appearance="subtle"
                size="sm"
                @click="handleClearApiToken"
              >
                {{ pick("清除令牌", "Clear Token") }}
              </FluentButton>
            </div>
          </form>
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

      <DriveOAuthPanel v-if="!inTauri && authStore.accountDrawerOpen && authStore.canAccessWorkspace" />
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

.f-acct-forbidden,
.f-acct-token-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-acct-forbidden {
  align-items: flex-start;
}

.f-acct-token-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-acct-token-input {
  flex: 1 1 180px;
  min-width: 0;
}
</style>
