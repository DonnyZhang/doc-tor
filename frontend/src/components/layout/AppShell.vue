<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AccountMenuTrigger from "@/components/auth/AccountMenuTrigger.vue";
import AccountStorageDrawer from "@/components/auth/AccountStorageDrawer.vue";
import DriveOnboardingDrawer from "@/components/auth/DriveOnboardingDrawer.vue";
import DocumentIngestDrawer from "@/components/documents/DocumentIngestDrawer.vue";
import LinkMLImportDrawer from "@/components/documents/LinkMLImportDrawer.vue";
import GlobalSearchDrawer from "@/components/layout/GlobalSearchDrawer.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentToastHost from "@/components/ui/FluentToastHost.vue";
import { useI18n } from "@/composables/useI18n";
import { useAppStore } from "@/stores/app";
import { useAuthStore } from "@/stores/auth";
import { useConversationsStore } from "@/stores/conversations";
import { useDocumentsStore } from "@/stores/documents";
import { useDriveStore } from "@/stores/drive";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";

const route = useRoute();
const router = useRouter();
const { pick, t } = useI18n();

const appStore = useAppStore();
const authStore = useAuthStore();
const docsStore = useDocumentsStore();
const driveStore = useDriveStore();
const ontologyStore = useOntologyStore();
const wikiStore = useWikiStore();
const convStore = useConversationsStore();

const searchOpen = ref(false);
const ingestOpen = ref(false);
const linkmlDrawerOpen = ref(false);
const mobileNavOpen = ref(false);
const isMobileViewport = ref(false);
const mainRef = ref<HTMLElement | null>(null);
const mobileMenuBtnRef = ref<HTMLButtonElement | null>(null);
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

const sidebarInert = computed(() => isMobileViewport.value && !mobileNavOpen.value);

function isActive(id: string): boolean {
  const path = route.path;
  if (id === "docs") return path.startsWith("/docs");
  return path === `/${id}`;
}

function go(to: string) {
  mobileNavOpen.value = false;
  router.push(to);
}

function focusMain() {
  const el = mainRef.value ?? document.getElementById("main-content");
  el?.focus();
}

function syncMobileViewport(evt?: MediaQueryListEvent) {
  const matches = evt ? evt.matches : Boolean(mobileMediaQuery?.matches);
  isMobileViewport.value = matches;
  if (!matches) mobileNavOpen.value = false;
}

async function refreshDriveWorkspace() {
  if (authStore.authReady && authStore.isDriveStorageActive) {
    await driveStore.ensureBoundFolderWatch(authStore);
  }
  await Promise.all([
    driveStore.fetchStatus(),
    driveStore.fetchWatches(),
    driveStore.fetchItems(),
  ]);
}

async function refreshWorkspace() {
  await Promise.all([
    appStore.refreshSystem(),
    docsStore.fetchAll(),
    refreshDriveWorkspace(),
    ontologyStore.fetchAll(),
    wikiStore.fetchAll(),
    convStore.fetchAll(),
  ]);
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    searchOpen.value = true;
    return;
  }
  if (e.key === "Escape" && mobileNavOpen.value) {
    e.preventDefault();
    mobileNavOpen.value = false;
    mobileMenuBtnRef.value?.focus();
  }
}

watch(
  () => [
    authStore.authReady,
    authStore.storageProfile?.driveFolderId ?? "",
    authStore.storageProfile?.driveStorageEnabled ?? true,
    authStore.hasValidDriveToken,
  ] as const,
  ([ready, folderId, enabled]) => {
    if (ready && folderId && enabled) {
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
  void refreshWorkspace();
  window.addEventListener("keydown", onGlobalKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onGlobalKeydown);
  mobileMediaQuery?.removeEventListener("change", syncMobileViewport);
});
</script>

<template>
  <a href="#main-content" class="sr-only f-skip-link" @click.prevent="focusMain">
    {{ t("skip_to_content") }}
  </a>

  <div class="f-shell">
    <header class="f-topbar">
      <div class="f-topbar-left">
        <button
          ref="mobileMenuBtnRef"
          type="button"
          class="f-mobile-menu-btn"
          aria-controls="f-primary-sidebar"
          :aria-expanded="mobileNavOpen"
          :aria-label="pick('切换导航', 'Toggle navigation')"
          @click="mobileNavOpen = !mobileNavOpen"
        >
          <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
            <path d="M3 5h14M3 10h14M3 15h14" stroke-linecap="round" />
          </svg>
        </button>

        <a href="#/ontology" class="f-brand" aria-label="doc-tor" @click.prevent="go('/ontology')">
          <span class="f-brand-mark" aria-hidden="true">D</span>
          <span class="f-brand-name">doc-tor</span>
        </a>
      </div>

      <button type="button" class="f-search-trigger" @click="searchOpen = true">
        <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
          <circle cx="9" cy="9" r="6" />
          <path d="M13.5 13.5L17.5 17.5" stroke-linecap="round" />
        </svg>
        <span class="f-search-text">{{ t("search_placeholder") }}</span>
        <kbd class="f-kbd">Ctrl K</kbd>
      </button>

      <div class="f-topbar-right">
        <FluentButton appearance="secondary" size="sm" @click="ingestOpen = true">
          + {{ t("add_cta") }}
        </FluentButton>
        <FluentButton
          appearance="subtle"
          size="sm"
          icon-only
          :aria-label="pick('切换深浅色主题', 'Toggle theme')"
          @click="appStore.toggleTheme()"
        >
          <svg v-if="appStore.theme === 'dark'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7">
            <circle cx="10" cy="10" r="3.5" />
            <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke-linecap="round" />
          </svg>
          <svg v-else width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7">
            <path d="M16.5 12.2A6.8 6.8 0 0 1 7.8 3.5a6.8 6.8 0 1 0 8.7 8.7z" stroke-linejoin="round" />
          </svg>
        </FluentButton>
        <FluentButton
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
      <div
        v-if="mobileNavOpen"
        class="f-nav-scrim"
        aria-hidden="true"
        @click="mobileNavOpen = false"
      />

      <aside
        id="f-primary-sidebar"
        class="f-sidebar"
        :class="{ 'is-open': mobileNavOpen }"
        :inert="sidebarInert || undefined"
        :aria-hidden="sidebarInert ? 'true' : undefined"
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
              <svg v-if="item.id === 'ask'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
                <path d="M17 10a6.5 6.5 0 0 1-9.6 5.7L3.5 16.5l.9-3.6A6.5 6.5 0 1 1 17 10Z" stroke-linejoin="round" />
              </svg>
              <svg v-else-if="item.id === 'documents'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
                <path d="M5 3.5h6.5L15.5 7.5V16.5H5v-13Z" stroke-linejoin="round" />
                <path d="M11.5 3.5v4h4M7.5 11h5M7.5 13.8h3.5" stroke-linecap="round" />
              </svg>
              <svg v-else-if="item.id === 'wiki'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
                <path d="M4.5 4h11v12.5h-11V4Zm2.8 0v12.5" stroke-linejoin="round" />
              </svg>
              <svg v-else width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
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
              <svg v-if="item.id === 'mcp'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
                <path d="M7 3.5v4M13 3.5v4M5 7.5h10v2.5a5 5 0 0 1-10 0V7.5ZM10 15v2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <svg v-else-if="item.id === 'doctor'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
                <path d="M2.5 10h3.2l2.1-5 3.4 10 2.1-5h4.2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <svg v-else width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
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
          <slot />
        </div>
      </main>
    </div>

    <DocumentIngestDrawer
      v-model:open="ingestOpen"
      @ingested="refreshWorkspace"
      @open-linkml-import="linkmlDrawerOpen = true"
    />
    <LinkMLImportDrawer
      v-model:open="linkmlDrawerOpen"
      @imported="refreshWorkspace"
    />
    <GlobalSearchDrawer v-model:open="searchOpen" />
    <DriveOnboardingDrawer @configured="refreshWorkspace" />
    <AccountStorageDrawer @synced="refreshWorkspace" />
    <FluentToastHost />
  </div>
</template>

<style scoped>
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
  background: var(--color-neutral-background-3);
}

.f-topbar {
  position: sticky;
  top: 0;
  z-index: 40;
  height: var(--topbar-h);
  padding: 0 var(--space-l);
  display: grid;
  grid-template-columns: 1fr minmax(0, 460px) 1fr;
  align-items: center;
  gap: var(--space-l);
  background: var(--color-neutral-background-3);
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

.f-mobile-menu-btn {
  display: none;
  width: 32px;
  height: 32px;
  border: none;
  border-radius: var(--radius-medium);
  background: transparent;
  color: var(--color-neutral-foreground-1);
  place-items: center;
  cursor: pointer;
}

.f-brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  color: var(--color-neutral-foreground-1);
  text-decoration: none;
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
}

.f-brand-name {
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
  letter-spacing: -0.015em;
}

.f-search-trigger {
  width: 100%;
  min-width: 0;
  height: 32px;
  padding: 0 11px;
  border-radius: var(--radius-large);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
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
  top: var(--topbar-h);
  height: calc(100dvh - var(--topbar-h));
  padding: var(--space-s) var(--space-s) var(--space-m);
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  background: var(--color-neutral-background-3);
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
  background: var(--color-status-success-fg);
}

.f-lint-dot.is-warning {
  background: var(--color-status-warning-fg);
}

.f-lint-dot.is-danger {
  background: var(--color-status-danger-fg);
}

/* Single elevated Fluent 2 workspace canvas (Windows 11 / M365 style) */
.f-main {
  min-width: 0;
  background: var(--color-neutral-background-1);
  border-top: 1px solid var(--color-neutral-stroke-2);
  border-inline-start: 1px solid var(--color-neutral-stroke-2);
  border-start-start-radius: 12px;
  padding: var(--space-xxl) 36px;
  min-height: calc(100dvh - var(--topbar-h));
}

.f-workspace {
  max-width: 1280px;
  margin: 0 auto;
}

.f-nav-scrim {
  display: none;
}

@media (max-width: 880px) {
  .f-topbar {
    grid-template-columns: auto minmax(0, 1fr) auto;
    gap: var(--space-s);
    padding-inline: var(--space-m);
  }

  .f-mobile-menu-btn {
    display: grid;
  }

  .f-kbd {
    display: none;
  }

  .f-body {
    grid-template-columns: 1fr;
  }

  .f-sidebar {
    position: fixed;
    inset-block-start: var(--topbar-h);
    inset-inline-start: 0;
    width: var(--sidebar-w);
    z-index: 45;
    transform: translateX(-100%);
    visibility: hidden;
    transition:
      transform var(--duration-normal) var(--curve-decelerate),
      visibility 0s linear var(--duration-normal);
    box-shadow: var(--shadow-16);
  }

  .f-sidebar.is-open {
    transform: translateX(0);
    visibility: visible;
    transition:
      transform var(--duration-normal) var(--curve-decelerate),
      visibility 0s linear 0s;
  }

  .f-nav-scrim {
    display: block;
    position: fixed;
    inset: var(--topbar-h) 0 0 0;
    background: var(--color-neutral-backdrop);
    z-index: 42;
  }

  .f-main {
    border-inline-start: none;
    border-start-start-radius: 0;
    padding: var(--space-l);
  }
}

@media (max-width: 520px) {
  .f-topbar {
    padding-inline: var(--space-s);
    gap: var(--space-snug);
  }

  .f-topbar-left,
  .f-topbar-right {
    gap: var(--space-xs);
  }

  .f-brand-name {
    display: none;
  }

  .f-search-trigger {
    padding: 0 9px;
    gap: 6px;
  }
}
</style>
