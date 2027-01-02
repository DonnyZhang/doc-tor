<script setup lang="ts">
import { computed } from "vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { hasConfiguredAndroidOAuthClientId } from "@/tauri/config";
import { isTauriRuntime } from "@/utils/runtime";

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();

const initials = computed(() => {
  const name = authStore.user?.displayName?.trim() || "G";
  return name.slice(0, 1).toUpperCase();
});

const storageDotClass = computed(() => {
  if (authStore.isDriveStorageReady) return "is-ready";
  if (authStore.isDriveStorageBound) return "is-warn";
  return "is-idle";
});

const folderLabel = computed(() => {
  return (
    authStore.storageProfile?.driveFolderName?.trim() ||
    authStore.storageProfile?.driveFolderId?.trim() ||
    ""
  );
});

const accountDisplayLabel = computed(() => {
  if (authStore.isDriveStorageBound && folderLabel.value) {
    return folderLabel.value;
  }
  return authStore.user?.displayName || authStore.user?.email || pick("Google 账号", "Google Account");
});

const storageTooltip = computed(() => {
  if (!authStore.isSignedIn) {
    return pick("使用 Google 账号登录并绑定 Google Drive 存储", "Sign in with Google to configure Google Drive storage");
  }
  if (authStore.isDriveStorageReady && folderLabel.value) {
    return pick(
      `已绑定同步目录：${folderLabel.value}`,
      `Configured sync folder: ${folderLabel.value}`,
    );
  }
  if (authStore.isDriveStorageBound && folderLabel.value) {
    return pick(
      `已绑定目录 ${folderLabel.value}，点击重新授权访问令牌`,
      `Bound folder ${folderLabel.value}; click to reconnect Drive token`,
    );
  }
  return pick(
    "尚未配置 Google Drive 同步目录，点击进行设置",
    "Google Drive sync folder not configured — click to set up",
  );
});

async function handleSignIn() {
  const ok = await authStore.signInWithGoogle("drive");
  if (ok) {
    toast.success(
      pick(
        `已登录：${authStore.user?.displayName || authStore.user?.email || "Google"}`,
        `Signed in as ${authStore.user?.displayName || authStore.user?.email || "Google"}`,
      ),
    );
  } else if (isTauriRuntime() && !hasConfiguredAndroidOAuthClientId()) {
    authStore.accountDrawerOpen = true;
    if (authStore.authError) {
      toast.warning(authStore.authError);
    }
  } else if (authStore.popupFallbackUrl) {
    authStore.accountDrawerOpen = true;
    toast.warning(
      pick("弹窗被拦截，请在新标签页打开以完成 Google 登录", "Sign-in popup blocked — open in a new tab."),
    );
  } else if (authStore.authError) {
    toast.error(authStore.authError);
  }
}
</script>

<template>
  <div class="f-auth-trigger-wrap">
    <span v-if="!authStore.authReady" class="f-auth-skeleton" aria-hidden="true" />

    <template v-else-if="!authStore.isSignedIn">
      <FluentButton
        appearance="subtle"
        size="sm"
        icon-only
        class="f-settings-trigger"
        data-testid="open-settings-drawer"
        :title="pick('云端服务地址与账号设置', 'Cloud service URL & account settings')"
        :aria-label="pick('云端服务地址与账号设置', 'Cloud service URL & account settings')"
        @click="authStore.accountDrawerOpen = true"
      >
        <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
          <circle cx="10" cy="10" r="2.6" />
          <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke-linecap="round" />
        </svg>
      </FluentButton>
      <FluentButton
        appearance="secondary"
        size="sm"
        class="f-signin-trigger"
        :loading="authStore.authBusy"
        :title="storageTooltip"
        :aria-label="pick('使用 Google 账号登录', 'Sign in with Google')"
        @click="handleSignIn"
      >
      <svg class="f-google-icon" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
        <path
          fill="#4285F4"
          d="M23.49 12.27c0-.79-.07-1.54-.2-2.27H12v4.51h6.47a5.54 5.54 0 0 1-2.4 3.63v3h3.88c2.27-2.09 3.54-5.17 3.54-8.87Z"
        />
        <path
          fill="#34A853"
          d="M12 24c3.24 0 5.95-1.08 7.94-2.91l-3.88-3c-1.08.72-2.45 1.16-4.06 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.09A12 12 0 0 0 12 24Z"
        />
        <path
          fill="#FBBC05"
          d="M5.28 14.29A7.2 7.2 0 0 1 4.9 12c0-.79.14-1.56.38-2.29V6.62H1.29A12 12 0 0 0 0 12c0 1.94.46 3.77 1.29 5.38l3.99-3.09Z"
        />
        <path
          fill="#EA4335"
          d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0A12 12 0 0 0 1.29 6.62l3.99 3.09c.95-2.85 3.6-4.96 6.72-4.96Z"
        />
      </svg>
      <span class="f-auth-btn-label">{{ pick("Google 登录", "Sign in") }}</span>
      </FluentButton>
    </template>

    <button
      v-else
      type="button"
      class="f-account-pill"
      :title="storageTooltip"
      :aria-label="pick('账号与 Google Drive 存储设置', 'Account and Google Drive storage settings')"
      @click="authStore.accountDrawerOpen = true"
    >
      <span class="f-avatar-shell">
        <img
          v-if="authStore.user?.photoURL"
          :src="authStore.user.photoURL"
          :alt="authStore.user.displayName"
          class="f-account-avatar"
          referrerpolicy="no-referrer"
        />
        <span v-else class="f-account-avatar f-account-initials" aria-hidden="true">{{ initials }}</span>
        <span class="f-account-status-dot" :class="storageDotClass" aria-hidden="true" />
      </span>
      <span class="f-account-name f-truncate">
        {{ accountDisplayLabel }}
      </span>
    </button>
  </div>
</template>

<style scoped>
.f-auth-trigger-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.f-settings-trigger {
  flex-shrink: 0;
}

.f-auth-skeleton {
  display: inline-block;
  width: 30px;
  height: 28px;
  border-radius: var(--radius-circular);
  background: var(--color-neutral-background-3);
}

.f-google-icon {
  flex-shrink: 0;
}

.f-account-pill {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 30px;
  max-width: 164px;
  padding: 2px 10px 2px 3px;
  border-radius: var(--radius-circular);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-1);
  font-family: inherit;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
  cursor: pointer;
  transition: background-color var(--duration-fast) var(--curve-easy-ease),
    border-color var(--duration-fast) var(--curve-easy-ease);
}

.f-account-pill:hover {
  background: var(--color-neutral-background-3);
  border-color: var(--color-neutral-stroke-1);
}

.f-account-pill:focus-visible {
  outline: 2px solid var(--color-brand-stroke-1);
  outline-offset: 2px;
}

.f-avatar-shell {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.f-account-avatar {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  object-fit: cover;
  flex-shrink: 0;
}

.f-account-initials {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--color-brand-background);
  color: var(--color-neutral-foreground-on-brand);
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
}

.f-account-status-dot {
  position: absolute;
  inset-inline-end: -1px;
  inset-block-end: -1px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 1.5px solid var(--color-neutral-background-1);
}

.f-account-status-dot.is-ready {
  background: var(--color-status-success-fg);
}

.f-account-status-dot.is-warn {
  background: var(--color-status-warning-fg);
}

.f-account-status-dot.is-idle {
  background: var(--color-neutral-foreground-3);
}

.f-account-name {
  min-width: 0;
}

@media (max-width: 880px), (pointer: coarse) {
  .f-auth-btn-label,
  .f-account-name {
    display: none;
  }

  .f-signin-trigger {
    width: 44px;
    min-width: 44px;
    height: 44px;
    min-height: 44px;
    padding: 0;
    border-radius: var(--radius-circular);
  }

  .f-account-pill {
    width: 44px;
    height: 44px;
    min-width: 44px;
    min-height: 44px;
    max-width: 44px;
    padding: 0;
    border: none;
    background: transparent;
  }

  .f-account-avatar {
    width: 30px;
    height: 30px;
  }

  .f-account-status-dot {
    width: 9px;
    height: 9px;
  }
}
</style>
