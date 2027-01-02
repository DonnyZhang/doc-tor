<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AccountMenuTrigger from "@/components/auth/AccountMenuTrigger.vue";
import AccountStorageDrawer from "@/components/auth/AccountStorageDrawer.vue";
import DriveOnboardingDrawer from "@/components/auth/DriveOnboardingDrawer.vue";
import DocumentIngestDrawer from "@/components/documents/DocumentIngestDrawer.vue";
import GlobalSearchDrawer from "@/components/layout/GlobalSearchDrawer.vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentToastHost from "@/components/ui/FluentToastHost.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useShareIngest } from "@/composables/useShareIngest";
import { useToast } from "@/composables/useToast";
import { useAppStore } from "@/stores/app";
import { useAuthStore } from "@/stores/auth";
import { useConversationsStore } from "@/stores/conversations";
import { useDocumentsStore } from "@/stores/documents";
import { useDriveStore } from "@/stores/drive";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";
import {
  hasConfiguredAndroidOAuthClientId,
  hasConfiguredCloudApiBaseUrl,
} from "@/tauri/config";
import {
  getAndroidOAuthConfigMissingMessage,
  getCloudServiceUnconfiguredMessage,
} from "@/tauri/messages";
import { isTauriRuntime } from "@/utils/runtime";

const route = useRoute();
const router = useRouter();
const { pick, t } = useI18n();
const toast = useToast();
const inTauri = isTauriRuntime();
const cloudApiConfigured = ref(hasConfiguredCloudApiBaseUrl());
const gateUid = useId();
const gateHeadingId = `f-auth-gate-title-${gateUid}`;
const gateTokenInputId = `f-auth-gate-token-${gateUid}`;
const gateTokenInput = ref("");
const gateTokenVisible = ref(false);
const gateNativeOAuthConfigured = computed(() =>
  inTauri ? hasConfiguredAndroidOAuthClientId() && authStore.isTauriOAuthConfigured : true,
);

const appStore = useAppStore();
const authStore = useAuthStore();
authStore.enableGatewayGate();
const docsStore = useDocumentsStore();
const driveStore = useDriveStore();
const ontologyStore = useOntologyStore();
const wikiStore = useWikiStore();
const convStore = useConversationsStore();
const { consumeNativePendingShare } = useShareIngest();

let workspaceRefreshInFlight: Promise<void> | null = null;

const searchOpen = ref(false);
const ingestOpen = ref(false);
const moreSheetOpen = ref(false);
const isMobileViewport = ref(false);
const mainRef = ref<HTMLElement | null>(null);
const moreDialogRef = ref<HTMLDialogElement | null>(null);
const moreCloseBtnRef = ref<HTMLButtonElement | null>(null);
let mobileMediaQuery: MediaQueryList | null = null;

const navPrimary = computed(() => [
  { id: "ontology", to: "/ontology", label: t("nav_ontology"), count: ontologyStore.entities.length },
  {
    id: "documents",
    to: "/documents",
    label: t("nav_documents"),
    count: docsStore.items.length,
    pendingCount: driveStore.pendingCount,
  },
  { id: "ask", to: "/ask", label: t("nav_ask"), count: undefined as number | undefined },
  { id: "wiki", to: "/wiki", label: t("nav_wiki"), count: wikiStore.pages.length },
]);

const navSecondary = computed(() => [
  { id: "mcp", to: "/mcp", label: t("nav_mcp") },
  { id: "doctor", to: "/doctor", label: t("nav_doctor") },
  { id: "docs", to: "/docs/getting-started", label: t("nav_docs") },
]);

const activeRouteTitle = computed(() => {
  const path = route.path;
  if (path.startsWith("/documents")) return t("nav_documents");
  if (path.startsWith("/ask")) return t("nav_ask");
  if (path.startsWith("/wiki")) return t("nav_wiki");
  if (path.startsWith("/mcp")) return t("nav_mcp");
  if (path.startsWith("/doctor")) return t("nav_doctor");
  if (path.startsWith("/docs")) return t("nav_docs");
  return t("nav_ontology");
});

const isMoreRouteActive = computed(() =>
  navSecondary.value.some((item) => isActive(item.id)),
);

const lintStatusText = computed(() => {
  if (wikiStore.loadError) {
    return pick("Wiki 连接异常", "Wiki offline");
  }
  if (wikiStore.errorCount > 0) {
    return pick(`Lint ${wikiStore.errorCount} 项错误`, `${wikiStore.errorCount} lint errors`);
  }
  if (wikiStore.warningCount > 0) {
    return pick(`Lint ${wikiStore.warningCount} 项警告`, `${wikiStore.warningCount} lint warnings`);
  }
  return pick("Wiki 校验正常", "Wiki healthy");
});

const lintTone = computed(() => {
  if (wikiStore.loadError || wikiStore.errorCount > 0) return "danger";
  if (wikiStore.warningCount > 0) return "warning";
  return "success";
});

function isActive(id: string): boolean {
  const path = route.path;
  if (id === "docs") return path.startsWith("/docs");
  return path === `/${id}`;
}

function openMoreSheet() {
  const dlg = moreDialogRef.value;
  if (!dlg) return;
  if (!dlg.open) {
    dlg.showModal();
  }
  moreSheetOpen.value = true;
  queueMicrotask(() => {
    moreCloseBtnRef.value?.focus({ preventScroll: true });
  });
}

function closeMoreSheet() {
  const dlg = moreDialogRef.value;
  if (dlg?.open) {
    dlg.close();
  }
  moreSheetOpen.value = false;
}

function onMoreBackdropClick(e: MouseEvent) {
  if (e.target === moreDialogRef.value) {
    closeMoreSheet();
  }
}

function go(to: string) {
  closeMoreSheet();
  router.push(to);
}

function focusMain() {
  const el = mainRef.value ?? document.getElementById("main-content");
  el?.focus();
}

function syncMobileViewport(evt?: MediaQueryListEvent) {
  const matches = evt ? evt.matches : Boolean(mobileMediaQuery?.matches);
  isMobileViewport.value = matches;
  if (!matches) closeMoreSheet();
}

async function refreshDriveWorkspace() {
  if (inTauri && !hasConfiguredCloudApiBaseUrl()) {
    cloudApiConfigured.value = false;
    return;
  }
  cloudApiConfigured.value = hasConfiguredCloudApiBaseUrl();
  if (!authStore.canAccessWorkspace) {
    return;
  }
  if (authStore.authReady && authStore.isDriveStorageActive) {
    try {
      await driveStore.ensureBoundFolderWatch(authStore);
    } catch {
      // 忽略启动期目录自动恢复异常，避免影响主界面可用性
    }
  }
  await Promise.allSettled([
    driveStore.fetchStatus(),
    driveStore.fetchWatches(),
    driveStore.fetchItems(),
  ]);
}

async function refreshWorkspace(): Promise<void> {
  cloudApiConfigured.value = hasConfiguredCloudApiBaseUrl();
  if (inTauri && !cloudApiConfigured.value) {
    return;
  }
  if (!authStore.canAccessWorkspace) {
    return;
  }
  if (workspaceRefreshInFlight) {
    return workspaceRefreshInFlight;
  }
  const task = Promise.allSettled([
    appStore.refreshSystem(),
    docsStore.fetchAll(),
    refreshDriveWorkspace(),
    ontologyStore.fetchAll(),
    wikiStore.fetchAll(),
    convStore.fetchAll(),
  ]).then(() => undefined);
  workspaceRefreshInFlight = task;
  try {
    await task;
  } finally {
    if (workspaceRefreshInFlight === task) {
      workspaceRefreshInFlight = null;
    }
  }
}

async function bootstrapWorkspace() {
  cloudApiConfigured.value = hasConfiguredCloudApiBaseUrl();
  if (inTauri && !cloudApiConfigured.value) {
    return;
  }
  const wasAllowed = authStore.canAccessWorkspace;
  await authStore.probeAuthStatus();
  if (wasAllowed && authStore.canAccessWorkspace) {
    void refreshWorkspace();
    if (inTauri) {
      void consumeNativePendingShare();
    }
  }
}

async function handleAccountSynced() {
  cloudApiConfigured.value = hasConfiguredCloudApiBaseUrl();
  if (inTauri && !cloudApiConfigured.value) {
    return;
  }
  if (!authStore.authStatusLoaded && !authStore.authStatusFailed && !authStore.authStatusLoading) {
    await authStore.probeAuthStatus();
  }
  if (authStore.canAccessWorkspace) {
    void refreshWorkspace();
  }
}

function openSearch(): void {
  if (!authStore.canAccessWorkspace) return;
  searchOpen.value = true;
}

function openIngest(): void {
  if (!authStore.canAccessWorkspace) return;
  ingestOpen.value = true;
}

const gateSignInAction = useAsyncAction(async () => {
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

const gateSwitchAccountAction = useAsyncAction(async () => {
  const ok = await authStore.switchAccount();
  if (ok) {
    toast.success(
      pick(
        `已切换账号：${authStore.user?.email || authStore.user?.displayName || "Google"}`,
        `Switched account to ${authStore.user?.email || authStore.user?.displayName || "Google"}`,
      ),
    );
  } else if (authStore.authError) {
    toast.warning(authStore.authError);
  }
});

const gateSignOutAction = useAsyncAction(async () => {
  await authStore.signOutUser();
  toast.success(pick("已退出当前 Google 账号", "Signed out."));
});

const gateRetryProbeAction = useAsyncAction(async () => {
  await authStore.probeAuthStatus();
});

function handleGateSaveApiToken() {
  const ok = authStore.saveApiToken(gateTokenInput.value);
  if (!ok) {
    toast.warning(
      pick("请输入有效的接口访问令牌", "Please enter a valid API access token."),
    );
    return;
  }
  gateTokenInput.value = "";
  gateTokenVisible.value = false;
  toast.success(pick("已保存接口访问令牌", "API access token saved."));
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    if (!authStore.canAccessWorkspace) return;
    e.preventDefault();
    searchOpen.value = true;
    return;
  }
}

watch(
  () => route.path,
  () => {
    if (typeof window !== "undefined") {
      window.scrollTo({ top: 0, left: 0 });
    }
    mainRef.value?.scrollTo({ top: 0, left: 0 });
  },
);

watch(
  [() => authStore.canAccessWorkspace, () => authStore.authMode],
  ([allowed, nextMode], [prevAllowed, prevMode]) => {
    if (!allowed) {
      searchOpen.value = false;
      ingestOpen.value = false;
    }
    if (allowed || nextMode !== prevMode) {
      gateTokenInput.value = "";
      gateTokenVisible.value = false;
    }
    if (allowed && !prevAllowed) {
      void refreshWorkspace();
      if (inTauri) {
        void consumeNativePendingShare();
      }
    }
  },
);

watch(
  () => [
    authStore.canAccessWorkspace,
    authStore.authReady,
    authStore.storageProfile?.driveFolderId ?? "",
    authStore.storageProfile?.driveStorageEnabled ?? true,
    authStore.hasValidDriveToken,
  ] as const,
  ([canAccess, ready, folderId, enabled]) => {
    if (canAccess && ready && folderId && enabled) {
      void refreshDriveWorkspace();
    }
  },
);

onMounted(() => {
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    mobileMediaQuery = window.matchMedia("(max-width: 880px)");
    syncMobileViewport();
    mobileMediaQuery.addEventListener("change", syncMobileViewport);
  }
  authStore.init();
  void bootstrapWorkspace();
  window.addEventListener("keydown", onGlobalKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onGlobalKeydown);
  mobileMediaQuery?.removeEventListener("change", syncMobileViewport);
  closeMoreSheet();
});
</script>

<template>
  <a href="#main-content" class="sr-only f-skip-link" @click.prevent="focusMain">
    {{ t("skip_to_content") }}
  </a>

  <div class="f-shell">
    <header class="f-topbar">
      <div class="f-topbar-left">
        <a href="#/ontology" class="f-brand" aria-label="doc-tor" @click.prevent="go('/ontology')">
          <span class="f-brand-mark" aria-hidden="true">D</span>
          <span class="f-brand-name">doc-tor</span>
        </a>
        <span class="f-mobile-route-title f-truncate" aria-hidden="true">{{ activeRouteTitle }}</span>
      </div>

      <!-- Desktop centered search bar -->
      <button
        type="button"
        class="f-search-trigger f-desktop-only"
        :disabled="!authStore.canAccessWorkspace"
        @click="openSearch"
      >
        <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
          <circle cx="9" cy="9" r="6" />
          <path d="M13.5 13.5L17.5 17.5" stroke-linecap="round" />
        </svg>
        <span class="f-search-text">{{ t("search_placeholder") }}</span>
        <kbd class="f-kbd">Ctrl K</kbd>
      </button>

      <div class="f-topbar-right">
        <!-- Mobile crisp 44x44 icon triggers -->
        <button
          type="button"
          class="f-mobile-icon-btn"
          :disabled="!authStore.canAccessWorkspace"
          :aria-label="pick('全局搜索', 'Search')"
          @click="openSearch"
        >
          <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
            <circle cx="9" cy="9" r="6" />
            <path d="M13.5 13.5L17.5 17.5" stroke-linecap="round" />
          </svg>
        </button>

        <button
          type="button"
          class="f-mobile-icon-btn is-accent"
          :disabled="!authStore.canAccessWorkspace"
          :aria-label="pick('添加文档', 'Add Document')"
          @click="openIngest"
        >
          <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path d="M10 4v12M4 10h12" stroke-linecap="round" />
          </svg>
        </button>

        <!-- Desktop utility controls -->
        <FluentButton
          class="f-desktop-only"
          appearance="secondary"
          size="sm"
          :disabled="!authStore.canAccessWorkspace"
          @click="openIngest"
        >
          + {{ t("add_cta") }}
        </FluentButton>
        <FluentButton
          class="f-desktop-only"
          appearance="subtle"
          size="sm"
          icon-only
          :aria-label="pick('切换深浅色主题', 'Toggle theme')"
          @click="appStore.toggleTheme()"
        >
          <svg v-if="appStore.theme === 'dark'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <circle cx="10" cy="10" r="3.5" />
            <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke-linecap="round" />
          </svg>
          <svg v-else width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <path d="M16.5 12.2A6.8 6.8 0 0 1 7.8 3.5a6.8 6.8 0 1 0 8.7 8.7z" stroke-linejoin="round" />
          </svg>
        </FluentButton>
        <FluentButton
          class="f-desktop-only"
          appearance="subtle"
          size="sm"
          :aria-label="pick('切换语言', 'Toggle language')"
          @click="appStore.toggleLang()"
        >
          {{ appStore.lang === "zh-CN" ? "中" : "EN" }}
        </FluentButton>
        <AccountMenuTrigger />
      </div>
    </header>

    <div class="f-body">
      <!-- Desktop 240px Fluent 2 Sidebar -->
      <aside
        id="f-primary-sidebar"
        class="f-sidebar"
        :inert="isMobileViewport || undefined"
        :aria-hidden="isMobileViewport ? 'true' : undefined"
        :aria-label="pick('主导航', 'Primary Navigation')"
      >
        <nav class="f-nav-group">
          <a
            v-for="item in navPrimary"
            :key="item.id"
            :href="`#${item.to}`"
            class="f-nav-item"
            :class="{ 'is-active': isActive(item.id) }"
            :aria-current="isActive(item.id) ? 'page' : undefined"
            @click.prevent="go(item.to)"
          >
            <span class="f-nav-lead">
              <svg v-if="item.id === 'ask'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                <path d="M17 10a6.5 6.5 0 0 1-9.6 5.7L3.5 16.5l.9-3.6A6.5 6.5 0 1 1 17 10Z" stroke-linejoin="round" />
              </svg>
              <svg v-else-if="item.id === 'documents'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                <path d="M5 3.5h6.5L15.5 7.5V16.5H5v-13Z" stroke-linejoin="round" />
                <path d="M11.5 3.5v4h4M7.5 11h5M7.5 13.8h3.5" stroke-linecap="round" />
              </svg>
              <svg v-else-if="item.id === 'wiki'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                <path d="M4.5 4h11v12.5h-11V4Zm2.8 0v12.5" stroke-linejoin="round" />
              </svg>
              <svg v-else width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                <circle cx="5.5" cy="6" r="2" />
                <circle cx="14.5" cy="6.5" r="2" />
                <circle cx="10" cy="14.8" r="2" />
                <path d="M7.4 6.2l5.1.2M6.4 7.8l2.7 5.2M13.6 8.3l-2.7 4.7" />
              </svg>
              <span class="f-nav-label">{{ item.label }}</span>
            </span>
            <span class="f-nav-counts">
              <span
                v-if="item.pendingCount && item.pendingCount > 0"
                class="f-nav-pending"
                :title="pick(`Google Drive 待处理新文档 ${item.pendingCount} 篇`, `${item.pendingCount} pending Drive docs`)"
              >
                +{{ item.pendingCount }}
              </span>
              <span v-if="item.count !== undefined" class="f-nav-count">{{ item.count }}</span>
            </span>
          </a>
        </nav>

        <div class="f-nav-divider" />

        <nav class="f-nav-group">
          <a
            v-for="item in navSecondary"
            :key="item.id"
            :href="`#${item.to}`"
            class="f-nav-item"
            :class="{ 'is-active': isActive(item.id) }"
            :aria-current="isActive(item.id) ? 'page' : undefined"
            @click.prevent="go(item.to)"
          >
            <span class="f-nav-lead">
              <svg v-if="item.id === 'mcp'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                <path d="M7 3.5v4M13 3.5v4M5 7.5h10v2.5a5 5 0 0 1-10 0V7.5ZM10 15v2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <svg v-else-if="item.id === 'doctor'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                <path d="M2.5 10h3.2l2.1-5 3.4 10 2.1-5h4.2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <svg v-else width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
                <circle cx="10" cy="10" r="7" />
                <path d="M8.3 7.8a1.9 1.9 0 1 1 2.8 1.7c-.6.3-1.1.8-1.1 1.5m0 2.4h.01" stroke-linecap="round" />
              </svg>
              <span class="f-nav-label">{{ item.label }}</span>
            </span>
          </a>
        </nav>

        <div class="f-sidebar-footer">
          <button
            type="button"
            class="f-lint-pill"
            :title="wikiStore.loadError || undefined"
            @click="go('/wiki?tab=lint')"
          >
            <span class="f-lint-dot" :class="`is-${lintTone}`" />
            <span>{{ lintStatusText }}</span>
          </button>
        </div>
      </aside>

      <!-- Single clean elevated Fluent 2 canvas — no nested boxes inside -->
      <main id="main-content" ref="mainRef" class="f-main" tabindex="-1">
        <div class="f-workspace">
          <section
            v-if="inTauri && !cloudApiConfigured"
            class="f-setup-banner"
            role="status"
          >
            <span class="f-setup-banner-text">
              {{ getCloudServiceUnconfiguredMessage(pick) }}
            </span>
            <FluentButton
              appearance="primary"
              size="sm"
              @click="authStore.accountDrawerOpen = true"
            >
              {{ pick("前往配置", "Configure") }}
            </FluentButton>
          </section>
          <section
            v-if="(!inTauri || cloudApiConfigured) && authStore.isGatewayChecking"
            class="f-auth-gate f-auth-gate-loading"
            role="status"
            aria-live="polite"
          >
            <h1 class="f-auth-gate-title">
              {{ pick("正在确认服务端鉴权状态", "Checking server authentication status") }}
            </h1>
            <p class="f-auth-gate-desc">
              {{ pick("完成身份核验前暂不加载工作台数据，请稍候。", "Workspace requests are paused until authentication status is verified.") }}
            </p>
          </section>

          <section
            v-else-if="(!inTauri || cloudApiConfigured) && authStore.isGatewayBlocked"
            class="f-auth-gate"
            data-testid="auth-gateway-gate"
            :aria-labelledby="gateHeadingId"
          >
            <template v-if="authStore.authStatusFailed">
              <div class="f-auth-gate-head">
                <FluentBadge tone="danger">
                  {{ pick("探测失败", "Probe Failed") }}
                </FluentBadge>
                <h1 :id="gateHeadingId" class="f-auth-gate-title">
                  {{ pick("无法确认服务端鉴权状态", "Unable to verify server authentication status") }}
                </h1>
              </div>
              <p class="f-auth-gate-desc" role="alert">
                {{
                  authStore.authStatusError ||
                    pick(
                      "未能获取服务端鉴权状态，请检查网络连接与服务地址配置。",
                      "Unable to reach the server authentication status endpoint. Check your network and service URL.",
                    )
                }}
              </p>
              <div class="f-auth-gate-actions">
                <FluentButton
                  type="button"
                  appearance="primary"
                  :loading="gateRetryProbeAction.loading.value"
                  @click="gateRetryProbeAction.run()"
                >
                  {{ pick("重新探测", "Retry Status Check") }}
                </FluentButton>
                <FluentButton
                  type="button"
                  appearance="secondary"
                  @click="authStore.accountDrawerOpen = true"
                >
                  {{ pick("检查云端服务地址与账号设置", "Check Cloud Service & Account Settings") }}
                </FluentButton>
              </div>
            </template>

            <template v-else-if="authStore.isGatewayForbidden">
              <div class="f-auth-gate-head">
                <FluentBadge tone="danger">
                  {{ pick("访问受限", "Access Denied") }}
                </FluentBadge>
                <h1 :id="gateHeadingId" class="f-auth-gate-title">
                  {{ pick("当前账号无权访问此实例", "This account is not authorized") }}
                </h1>
              </div>
              <p class="f-auth-gate-desc" role="alert">
                {{
                  authStore.gatewayForbiddenMessage ||
                    pick(
                      "当前 Google 账号邮箱未通过验证，或不在本实例允许访问的白名单内，请切换授权账号后重试。",
                      "This Google account email is either unverified or not in the allowlist for this instance.",
                    )
                }}
              </p>
              <p v-if="authStore.user?.email" class="f-auth-gate-account">
                {{ pick("当前登录账号：", "Current account: ") }}<strong>{{ authStore.user.email }}</strong>
              </p>
              <div class="f-auth-gate-actions">
                <FluentButton
                  type="button"
                  appearance="primary"
                  :loading="gateSwitchAccountAction.loading.value"
                  @click="gateSwitchAccountAction.run()"
                >
                  {{ pick("切换 Google 账号", "Switch Google Account") }}
                </FluentButton>
                <FluentButton
                  type="button"
                  appearance="secondary"
                  :loading="gateSignOutAction.loading.value"
                  @click="gateSignOutAction.run()"
                >
                  {{ pick("退出当前账号", "Sign Out") }}
                </FluentButton>
              </div>
            </template>

            <template v-else>
              <div class="f-auth-gate-head">
                <FluentBadge tone="warning">
                  {{
                    authStore.gatewayReauthRequired
                      ? pick("会话已失效", "Session Expired")
                      : pick("需要身份验证", "Authentication Required")
                  }}
                </FluentBadge>
                <h1 :id="gateHeadingId" class="f-auth-gate-title">
                  {{ pick("请先完成身份验证", "Sign in to continue") }}
                </h1>
              </div>
              <p class="f-auth-gate-desc">
                {{
                  pick(
                    "当前服务端已开启访问鉴权。完成身份认证后，工作台将自动恢复并加载您的知识库数据。",
                    "Authentication is enabled on this server. Workspace data will load automatically after you sign in.",
                  )
                }}
              </p>

              <p
                v-if="authStore.gatewayAuthError"
                class="f-auth-gate-error"
                role="alert"
              >
                {{ authStore.gatewayAuthError }}
              </p>

              <div v-if="authStore.supportsFirebaseAuth" class="f-auth-gate-block">
                <p v-if="inTauri && !gateNativeOAuthConfigured" class="f-auth-gate-note">
                  {{ getAndroidOAuthConfigMissingMessage(pick) }}
                </p>
                <div class="f-auth-gate-actions">
                  <FluentButton
                    v-if="!inTauri || gateNativeOAuthConfigured"
                    type="button"
                    appearance="primary"
                    :loading="gateSignInAction.loading.value"
                    @click="gateSignInAction.run()"
                  >
                    {{ pick("使用 Google 账号登录", "Sign in with Google") }}
                  </FluentButton>
                  <FluentButton
                    v-if="inTauri && !gateNativeOAuthConfigured"
                    type="button"
                    appearance="secondary"
                    @click="authStore.accountDrawerOpen = true"
                  >
                    {{ pick("打开账号与服务设置", "Open Settings") }}
                  </FluentButton>
                </div>
                <a
                  v-if="authStore.popupFallbackUrl"
                  :href="authStore.popupFallbackUrl"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="f-auth-gate-link"
                >
                  {{ pick("在新浏览器标签页打开并登录", "Open in Browser to Sign In") }}
                </a>
              </div>

              <form
                v-if="authStore.supportsApiTokenAuth"
                class="f-auth-gate-form"
                @submit.prevent="handleGateSaveApiToken"
              >
                <label class="f-label" :for="gateTokenInputId">
                  {{ pick("接口访问令牌", "API Access Token") }}
                </label>
                <div class="f-auth-gate-token-row">
                  <input
                    :id="gateTokenInputId"
                    v-model="gateTokenInput"
                    name="api_token"
                    class="f-input f-auth-gate-token-input"
                    :type="gateTokenVisible ? 'text' : 'password'"
                    autocomplete="current-password"
                    autocorrect="off"
                    autocapitalize="none"
                    spellcheck="false"
                    enterkeyhint="done"
                    required
                    :placeholder="pick('请输入服务端配置的接口访问令牌', 'Enter the server API access token')"
                  />
                  <FluentButton
                    type="button"
                    appearance="subtle"
                    size="sm"
                    :aria-pressed="gateTokenVisible"
                    @click="gateTokenVisible = !gateTokenVisible"
                  >
                    {{ gateTokenVisible ? pick("隐藏", "Hide") : pick("显示", "Show") }}
                  </FluentButton>
                </div>
                <div class="f-auth-gate-actions">
                  <FluentButton type="submit" appearance="primary">
                    {{ pick("保存令牌并进入工作台", "Save Token & Continue") }}
                  </FluentButton>
                </div>
              </form>

              <div class="f-auth-gate-footer">
                <FluentButton
                  type="button"
                  appearance="subtle"
                  size="sm"
                  @click="authStore.accountDrawerOpen = true"
                >
                  {{ pick("检查云端服务地址与账号设置", "Check Cloud Service & Account Settings") }}
                </FluentButton>
                <FluentButton
                  v-if="authStore.authStatusError"
                  type="button"
                  appearance="subtle"
                  size="sm"
                  :loading="gateRetryProbeAction.loading.value"
                  @click="gateRetryProbeAction.run()"
                >
                  {{ pick("重新探测", "Retry Status Check") }}
                </FluentButton>
              </div>
            </template>
          </section>

          <slot v-else-if="(!inTauri || cloudApiConfigured) && authStore.canAccessWorkspace" />
        </div>
      </main>
    </div>

    <!-- Fluent 2 Mobile Acrylic Bottom Tab Bar (<= 880px) -->
    <nav class="f-mobile-tabbar" :aria-label="pick('底部主导航', 'Mobile navigation')">
      <a
        v-for="item in navPrimary"
        :key="`mob-${item.id}`"
        :href="`#${item.to}`"
        class="f-tabbar-item"
        :class="{ 'is-active': isActive(item.id) }"
        :aria-current="isActive(item.id) ? 'page' : undefined"
        @click.prevent="go(item.to)"
      >
        <span class="f-tabbar-icon">
          <svg v-if="item.id === 'ask'" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <path d="M17 10a6.5 6.5 0 0 1-9.6 5.7L3.5 16.5l.9-3.6A6.5 6.5 0 1 1 17 10Z" stroke-linejoin="round" />
          </svg>
          <svg v-else-if="item.id === 'documents'" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <path d="M5 3.5h6.5L15.5 7.5V16.5H5v-13Z" stroke-linejoin="round" />
            <path d="M11.5 3.5v4h4M7.5 11h5M7.5 13.8h3.5" stroke-linecap="round" />
          </svg>
          <svg v-else-if="item.id === 'wiki'" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <path d="M4.5 4h11v12.5h-11V4Zm2.8 0v12.5" stroke-linejoin="round" />
          </svg>
          <svg v-else width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <circle cx="5.5" cy="6" r="2" />
            <circle cx="14.5" cy="6.5" r="2" />
            <circle cx="10" cy="14.8" r="2" />
            <path d="M7.4 6.2l5.1.2M6.4 7.8l2.7 5.2M13.6 8.3l-2.7 4.7" />
          </svg>
          <span
            v-if="item.pendingCount && item.pendingCount > 0"
            class="f-tabbar-badge"
            :aria-label="pick(`${item.pendingCount} 篇待处理`, `${item.pendingCount} pending`)"
          >
            {{ item.pendingCount > 99 ? "99+" : item.pendingCount }}
          </span>
        </span>
        <span class="f-tabbar-label">{{ item.label }}</span>
      </a>

      <button
        type="button"
        class="f-tabbar-item"
        :class="{ 'is-active': isMoreRouteActive || moreSheetOpen }"
        aria-haspopup="dialog"
        :aria-expanded="moreSheetOpen"
        aria-controls="f-mobile-more-sheet"
        @click="openMoreSheet"
      >
        <span class="f-tabbar-icon">
          <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
            <circle cx="4.5" cy="10" r="1.5" />
            <circle cx="10" cy="10" r="1.5" />
            <circle cx="15.5" cy="10" r="1.5" />
          </svg>
          <span v-if="lintTone !== 'success'" class="f-tabbar-dot" :class="`is-${lintTone}`" aria-hidden="true" />
        </span>
        <span class="f-tabbar-label">{{ pick("更多", "More") }}</span>
      </button>
    </nav>

    <!-- Native Top-Layer <dialog> Mobile "More" Sheet -->
    <dialog
      id="f-mobile-more-sheet"
      ref="moreDialogRef"
      class="f-more-sheet"
      :aria-label="pick('更多功能与偏好设置', 'More navigation and preferences')"
      @cancel.prevent="closeMoreSheet"
      @close="moreSheetOpen = false"
      @click="onMoreBackdropClick"
    >
      <div class="f-more-surface">
        <div class="f-more-handle-wrap" aria-hidden="true">
          <span class="f-more-handle" />
        </div>

        <header class="f-more-header">
          <h2 class="f-more-title">{{ pick("更多", "More") }}</h2>
          <button
            ref="moreCloseBtnRef"
            type="button"
            class="f-more-close"
            autofocus
            :aria-label="pick('关闭菜单', 'Close menu')"
            @click="closeMoreSheet"
          >
            <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
              <path d="M5 5l10 10M15 5L5 15" stroke-linecap="round" />
            </svg>
          </button>
        </header>

        <div class="f-more-body">
          <nav class="f-more-nav" :aria-label="pick('工具与文档', 'Tools & Documentation')">
            <a
              v-for="item in navSecondary"
              :key="`sheet-${item.id}`"
              :href="`#${item.to}`"
              class="f-more-row"
              :class="{ 'is-active': isActive(item.id) }"
              :aria-current="isActive(item.id) ? 'page' : undefined"
              @click.prevent="go(item.to)"
            >
              <span class="f-more-row-lead">
                <svg v-if="item.id === 'mcp'" width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path d="M7 3.5v4M13 3.5v4M5 7.5h10v2.5a5 5 0 0 1-10 0V7.5ZM10 15v2" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <svg v-else-if="item.id === 'doctor'" width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path d="M2.5 10h3.2l2.1-5 3.4 10 2.1-5h4.2" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <svg v-else width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <circle cx="10" cy="10" r="7" />
                  <path d="M8.3 7.8a1.9 1.9 0 1 1 2.8 1.7c-.6.3-1.1.8-1.1 1.5m0 2.4h.01" stroke-linecap="round" />
                </svg>
                <span>{{ item.label }}</span>
              </span>
              <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" class="f-more-chevron" aria-hidden="true">
                <path d="M7.5 5l5 5-5 5" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </a>

            <button
              type="button"
              class="f-more-row"
              @click="
                closeMoreSheet();
                authStore.accountDrawerOpen = true;
              "
            >
              <span class="f-more-row-lead">
                <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <circle cx="10" cy="10" r="2.6" />
                  <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke-linecap="round" />
                </svg>
                <span>{{ pick("云端服务与账号设置", "Cloud Service & Account") }}</span>
              </span>
              <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" class="f-more-chevron" aria-hidden="true">
                <path d="M7.5 5l5 5-5 5" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>

            <button
              type="button"
              class="f-more-row"
              @click="go('/wiki?tab=lint')"
            >
              <span class="f-more-row-lead">
                <span class="f-lint-dot" :class="`is-${lintTone}`" aria-hidden="true" />
                <span>{{ lintStatusText }}</span>
              </span>
              <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" class="f-more-chevron" aria-hidden="true">
                <path d="M7.5 5l5 5-5 5" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
          </nav>

          <div class="f-more-divider" />

          <div class="f-more-prefs">
            <button
              type="button"
              class="f-more-pref-btn"
              @click="appStore.toggleTheme()"
            >
              <svg v-if="appStore.theme === 'dark'" width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                <circle cx="10" cy="10" r="3.5" />
                <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke-linecap="round" />
              </svg>
              <svg v-else width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                <path d="M16.5 12.2A6.8 6.8 0 0 1 7.8 3.5a6.8 6.8 0 1 0 8.7 8.7z" stroke-linejoin="round" />
              </svg>
              <span>{{ appStore.theme === "dark" ? pick("切换浅色主题", "Light Theme") : pick("切换深色主题", "Dark Theme") }}</span>
            </button>

            <button
              type="button"
              class="f-more-pref-btn"
              @click="appStore.toggleLang()"
            >
              <span class="f-lang-chip" aria-hidden="true">{{ appStore.lang === "zh-CN" ? "中" : "EN" }}</span>
              <span>{{ appStore.lang === "zh-CN" ? "Switch to English" : "切换为简体中文" }}</span>
            </button>
          </div>
        </div>
      </div>
    </dialog>

    <DocumentIngestDrawer
      v-model:open="ingestOpen"
      @ingested="refreshWorkspace"
    />
    <GlobalSearchDrawer v-model:open="searchOpen" />
    <DriveOnboardingDrawer @configured="refreshWorkspace" />
    <AccountStorageDrawer @synced="handleAccountSynced" />
    <FluentToastHost />
  </div>
</template>

<style scoped>
.f-setup-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  margin-bottom: var(--space-l);
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  border: 1px solid var(--color-status-warning-border);
  background: var(--color-status-warning-bg);
}

.f-setup-banner-text {
  flex: 1 1 220px;
  min-width: 0;
  font-size: var(--font-size-200);
  line-height: 1.5;
  color: var(--color-neutral-foreground-1);
}

.f-auth-gate {
  max-width: 560px;
  margin: var(--space-xxl) auto;
  padding: var(--space-xxl);
  border-radius: var(--radius-xlarge);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  box-shadow: var(--shadow-8);
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-auth-gate-head {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-s);
}

.f-auth-gate-title {
  margin: 0;
  font-size: var(--font-size-500);
  line-height: var(--line-height-500);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
}

.f-auth-gate-desc,
.f-auth-gate-note,
.f-auth-gate-account {
  margin: 0;
  font-size: var(--font-size-300);
  line-height: 1.6;
  color: var(--color-neutral-foreground-2);
}

.f-auth-gate-error {
  margin: 0;
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-status-danger-border);
  background: var(--color-status-danger-bg);
  color: var(--color-status-danger-fg);
  font-size: var(--font-size-200);
  line-height: 1.5;
}

.f-auth-gate-block,
.f-auth-gate-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-auth-gate-token-row {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-auth-gate-token-input {
  flex: 1 1 220px;
  min-width: 0;
  min-height: 44px;
}

.f-auth-gate-actions,
.f-auth-gate-footer {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-auth-gate-footer {
  padding-top: var(--space-s);
  border-top: 1px solid var(--color-neutral-stroke-3);
}

.f-auth-gate-link {
  color: var(--color-brand-foreground-link);
  font-size: var(--font-size-200);
  text-decoration: none;
  font-weight: var(--font-weight-medium);
}

.f-auth-gate-link:hover {
  text-decoration: underline;
}

@media (max-width: 640px) {
  .f-auth-gate {
    margin: var(--space-l) auto;
    padding: var(--space-l);
  }
}

.f-skip-link:focus-visible {
  position: fixed;
  top: 8px;
  left: 8px;
  z-index: 90;
  width: auto;
  height: auto;
  margin: 0;
  padding: 6px 12px;
  overflow: visible;
  clip: auto;
  white-space: normal;
  border-radius: var(--radius-medium);
  background: var(--color-brand-background);
  color: var(--color-neutral-foreground-on-brand);
  box-shadow: var(--shadow-8);
}

.f-shell {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--color-ambient-canvas);
  background-attachment: fixed;
}

.f-topbar {
  position: sticky;
  top: 0;
  z-index: 40;
  min-height: calc(var(--topbar-h) + var(--safe-top));
  padding: var(--safe-top) max(var(--space-l), var(--safe-right)) 0 max(var(--space-l), var(--safe-left));
  display: grid;
  grid-template-columns: 1fr minmax(0, 460px) 1fr;
  align-items: center;
  gap: var(--space-l);
  background: var(--glass-surface-chrome);
  backdrop-filter: var(--glass-blur-md);
  -webkit-backdrop-filter: var(--glass-blur-md);
  border-bottom: 1px solid var(--glass-border-subtle);
}

.f-topbar-left,
.f-topbar-right {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  min-width: 0;
}

.f-topbar-left {
  justify-self: start;
}

.f-topbar-right {
  justify-self: end;
}

.f-brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  color: var(--color-neutral-foreground-1);
  text-decoration: none;
  flex-shrink: 0;
}

.f-brand-mark {
  width: 26px;
  height: 26px;
  border-radius: var(--radius-large);
  background: var(--color-brand-background);
  color: var(--color-neutral-foreground-on-brand);
  display: grid;
  place-items: center;
  font-weight: var(--font-weight-bold);
  font-size: 13px;
  flex-shrink: 0;
}

.f-brand-name {
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
  letter-spacing: -0.015em;
}

.f-mobile-route-title {
  display: none;
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  letter-spacing: -0.01em;
}

.f-mobile-icon-btn {
  display: none;
  width: 44px;
  height: 44px;
  min-width: 44px;
  min-height: 44px;
  padding: 0;
  border: none;
  border-radius: var(--radius-large);
  background: transparent;
  color: var(--color-neutral-foreground-1);
  place-items: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-mobile-icon-btn:hover,
.f-mobile-icon-btn:active {
  background: var(--color-neutral-background-subtle-hover);
}

.f-mobile-icon-btn.is-accent {
  color: var(--color-brand-foreground-1);
}

.f-search-trigger {
  width: 100%;
  min-width: 0;
  height: 32px;
  padding: 0 11px;
  border-radius: var(--radius-large);
  border: 1px solid var(--glass-border);
  background: var(--glass-surface-card);
  backdrop-filter: var(--glass-blur-md);
  -webkit-backdrop-filter: var(--glass-blur-md);
  color: var(--color-neutral-foreground-3);
  display: flex;
  align-items: center;
  gap: 8px;
  font-family: inherit;
  font-size: var(--font-size-200);
  cursor: pointer;
  transition:
    border-color var(--duration-fast) var(--curve-easy-ease),
    box-shadow var(--duration-fast) var(--curve-easy-ease);
}

.f-search-trigger svg {
  flex-shrink: 0;
}

.f-search-trigger:hover {
  border-color: var(--color-neutral-stroke-1);
  color: var(--color-neutral-foreground-2);
}

.f-search-text {
  flex: 1;
  min-width: 0;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.f-kbd {
  font-size: var(--font-size-200);
  padding: 1px 5px;
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-3);
  color: var(--color-neutral-foreground-3);
}

.f-body {
  flex: 1;
  display: grid;
  grid-template-columns: var(--sidebar-w) minmax(0, 1fr);
  min-height: 0;
}

.f-sidebar {
  position: sticky;
  top: calc(var(--topbar-h) + var(--safe-top));
  height: calc(100dvh - var(--topbar-h) - var(--safe-top));
  padding: var(--space-s) var(--space-s) var(--space-m);
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  background: transparent;
  overflow-y: auto;
}

.f-nav-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.f-nav-item {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px 8px 14px;
  border-radius: var(--radius-large);
  color: var(--color-neutral-foreground-2);
  font-size: var(--font-size-300);
  text-decoration: none;
  transition:
    background-color var(--duration-fast) var(--curve-easy-ease),
    color var(--duration-fast) var(--curve-easy-ease);
}

.f-nav-lead {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.f-nav-item:hover {
  background: var(--color-neutral-background-subtle-hover);
  color: var(--color-neutral-foreground-1);
  text-decoration: none;
}

.f-nav-item.is-active {
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-1);
  font-weight: var(--font-weight-medium);
  box-shadow: var(--shadow-2);
}

.f-nav-item.is-active::before {
  content: "";
  position: absolute;
  inset-inline-start: 4px;
  inset-block: 9px;
  width: 3px;
  border-radius: var(--radius-circular);
  background: var(--color-brand-background);
}

.f-nav-item.is-active svg {
  color: var(--color-brand-foreground-1);
}

.f-nav-counts {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.f-nav-pending {
  padding: 1px 6px;
  border-radius: var(--radius-circular);
  background: var(--color-status-warning-bg);
  color: var(--color-status-warning-fg);
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
  font-variant-numeric: tabular-nums;
}

.f-nav-count {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-regular);
  color: var(--color-neutral-foreground-3);
  font-variant-numeric: tabular-nums;
}

.f-nav-divider {
  height: 1px;
  margin: var(--space-xs) var(--space-s);
  background: var(--color-neutral-stroke-2);
}

.f-sidebar-footer {
  margin-top: auto;
  padding-top: var(--space-s);
}

.f-lint-pill {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border: none;
  border-radius: var(--radius-large);
  background: transparent;
  color: var(--color-neutral-foreground-3);
  font-family: inherit;
  font-size: var(--font-size-200);
  cursor: pointer;
}

.f-lint-pill:hover {
  background: var(--color-neutral-background-subtle-hover);
  color: var(--color-neutral-foreground-1);
}

.f-lint-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--color-status-success-fg);
}

.f-lint-dot.is-warning {
  background: var(--color-status-warning-fg);
}

.f-lint-dot.is-danger {
  background: var(--color-status-danger-fg);
}

/* Elevated glassmorphic workspace canvas */
.f-main {
  min-width: 0;
  background: var(--glass-surface-canvas);
  backdrop-filter: var(--glass-blur-lg);
  -webkit-backdrop-filter: var(--glass-blur-lg);
  border-top: 1px solid var(--glass-border);
  border-inline-start: 1px solid var(--glass-border);
  border-start-start-radius: 16px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.25);
  padding: var(--space-xxl) 36px;
  min-height: calc(100dvh - var(--topbar-h) - var(--safe-top));
}

.f-workspace {
  min-width: 0;
  max-width: 1280px;
  margin: 0 auto;
}

/* Mobile Bottom Tab Bar (hidden on desktop) */
.f-mobile-tabbar {
  display: none;
}

/* Native Top-Layer Mobile "More" Sheet */
.f-more-sheet {
  position: fixed;
  inset: auto 0 0 0;
  width: 100%;
  max-width: 100%;
  max-height: 86dvh;
  margin: 0;
  padding: 0;
  border: none;
  border-top: 1px solid var(--glass-border);
  border-radius: var(--radius-sheet) var(--radius-sheet) 0 0;
  background: var(--color-neutral-acrylic);
  backdrop-filter: var(--glass-blur-lg);
  -webkit-backdrop-filter: var(--glass-blur-lg);
  color: var(--color-neutral-foreground-1);
  box-shadow: var(--shadow-28);
  overscroll-behavior: contain;
}

.f-more-sheet::backdrop {
  background: var(--color-neutral-backdrop);
  backdrop-filter: blur(2px);
  overscroll-behavior: contain;
}

.f-more-surface {
  display: flex;
  flex-direction: column;
  max-height: 86dvh;
  overflow: hidden;
}

.f-more-handle-wrap {
  display: flex;
  justify-content: center;
  padding: 10px 0 4px;
}

.f-more-handle {
  width: 36px;
  height: 4px;
  border-radius: var(--radius-circular);
  background: var(--color-neutral-stroke-1);
}

.f-more-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px max(var(--space-l), var(--safe-right)) var(--space-s) max(var(--space-l), var(--safe-left));
  border-bottom: 1px solid var(--color-neutral-stroke-2);
}

.f-more-title {
  margin: 0;
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
}

.f-more-close {
  width: 44px;
  height: 44px;
  min-width: 44px;
  min-height: 44px;
  margin-inline-end: -8px;
  border: none;
  border-radius: var(--radius-medium);
  background: transparent;
  color: var(--color-neutral-foreground-2);
  display: grid;
  place-items: center;
  cursor: pointer;
}

.f-more-close:hover {
  background: var(--color-neutral-background-subtle-hover);
  color: var(--color-neutral-foreground-1);
}

.f-more-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: var(--space-m) max(var(--space-l), var(--safe-right)) calc(var(--space-l) + var(--safe-bottom)) max(var(--space-l), var(--safe-left));
}

.f-more-nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.f-more-row {
  width: 100%;
  min-height: 48px;
  padding: 10px 12px;
  border: none;
  border-radius: var(--radius-large);
  background: transparent;
  color: var(--color-neutral-foreground-1);
  font-family: inherit;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-medium);
  text-decoration: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  cursor: pointer;
  transition: background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-more-row:hover,
.f-more-row:active {
  background: var(--color-neutral-background-subtle-hover);
  text-decoration: none;
}

.f-more-row.is-active {
  background: var(--color-brand-background-2);
  color: var(--color-brand-foreground-2);
  font-weight: var(--font-weight-semibold);
}

.f-more-row-lead {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.f-more-chevron {
  color: var(--color-neutral-foreground-3);
  flex-shrink: 0;
}

.f-more-divider {
  height: 1px;
  background: var(--color-neutral-stroke-2);
}

.f-more-prefs {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-s);
}

.f-more-pref-btn {
  min-height: 48px;
  padding: 10px 12px;
  border-radius: var(--radius-large);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
  color: var(--color-neutral-foreground-1);
  font-family: inherit;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-medium);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  cursor: pointer;
}

.f-more-pref-btn:active {
  background: var(--color-neutral-background-1-pressed);
}

.f-lang-chip {
  display: inline-grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: var(--radius-small);
  background: var(--color-brand-background-2);
  color: var(--color-brand-foreground-2);
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
}

@media (max-width: 880px) {
  .f-topbar {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: var(--space-s);
    padding-inline: max(var(--space-m), var(--safe-left)) max(var(--space-s), var(--safe-right));
    border-bottom: 1px solid var(--color-neutral-stroke-3);
  }

  .f-topbar-left {
    gap: 10px;
  }

  .f-topbar-right {
    gap: 2px;
  }

  .f-brand-name,
  .f-desktop-only,
  .f-sidebar {
    display: none;
  }

  .f-mobile-route-title {
    display: inline-block;
  }

  .f-mobile-icon-btn {
    display: grid;
  }

  .f-body {
    grid-template-columns: 1fr;
  }

  .f-main {
    border-top: none;
    border-inline-start: none;
    border-start-start-radius: 0;
    background: transparent;
    backdrop-filter: none;
    -webkit-backdrop-filter: none;
    box-shadow: none;
    padding: var(--space-m) max(var(--space-m), var(--safe-right)) calc(var(--bottom-nav-h) + var(--safe-bottom) + 28px) max(var(--space-m), var(--safe-left));
  }

  .f-mobile-tabbar {
    position: fixed;
    inset-inline: 10px;
    inset-block-end: calc(8px + var(--safe-bottom));
    z-index: 45;
    height: var(--bottom-nav-h);
    padding: 4px 6px;
    border-radius: 20px;
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    align-items: center;
    background: var(--glass-surface-card-hover);
    -webkit-backdrop-filter: blur(24px) saturate(180%);
    backdrop-filter: blur(24px) saturate(180%);
    border: 1px solid var(--glass-border);
    box-shadow: 0 8px 28px rgba(15, 23, 42, 0.14);
  }

  .f-tabbar-item {
    position: relative;
    min-height: 46px;
    padding: 4px 2px;
    border: none;
    border-radius: 14px;
    background: transparent;
    color: var(--color-neutral-foreground-3);
    font-family: inherit;
    text-decoration: none;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 2px;
    cursor: pointer;
    transition:
      color var(--duration-fast) var(--curve-easy-ease),
      background-color var(--duration-fast) var(--curve-easy-ease);
  }

  .f-tabbar-item:hover {
    text-decoration: none;
  }

  .f-tabbar-item.is-active {
    color: var(--color-brand-foreground-1);
    background: var(--color-brand-background-2);
    font-weight: var(--font-weight-semibold);
  }

  .f-tabbar-item.is-active::before {
    display: none;
  }

  .f-tabbar-icon {
    position: relative;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 24px;
  }

  .f-tabbar-label {
    font-size: 0.6875rem;
    line-height: 1.2;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .f-tabbar-badge {
    position: absolute;
    top: -3px;
    inset-inline-end: -8px;
    min-width: 16px;
    height: 16px;
    padding: 0 4px;
    border-radius: var(--radius-circular);
    background: var(--color-status-warning-fg);
    color: #ffffff;
    font-size: 0.625rem;
    font-weight: var(--font-weight-bold);
    line-height: 16px;
    text-align: center;
    font-variant-numeric: tabular-nums;
  }

  .f-tabbar-dot {
    position: absolute;
    top: 1px;
    inset-inline-end: 0;
    width: 7px;
    height: 7px;
    border-radius: 50%;
  }

  .f-tabbar-dot.is-warning {
    background: var(--color-status-warning-fg);
  }

  .f-tabbar-dot.is-danger {
    background: var(--color-status-danger-fg);
  }
}

@media (max-width: 520px) {
  .f-main {
    padding: var(--space-m) max(var(--space-m), var(--safe-right)) calc(var(--bottom-nav-h) + var(--safe-bottom) + 28px) max(var(--space-m), var(--safe-left));
  }

  .f-more-prefs {
    grid-template-columns: 1fr;
  }
}
</style>
