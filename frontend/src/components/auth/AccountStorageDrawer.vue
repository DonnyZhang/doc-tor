<script setup lang="ts">
import { computed } from "vue";
import DriveOAuthPanel from "@/components/auth/DriveOAuthPanel.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";

const emit = defineEmits<{
  (e: "synced"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();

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

      <DriveOAuthPanel />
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
</style>
