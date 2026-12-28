<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import DocumentIngestDrawer from "@/components/documents/DocumentIngestDrawer.vue";
import GlobalSearchDrawer from "@/components/layout/GlobalSearchDrawer.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentToastHost from "@/components/ui/FluentToastHost.vue";
import { useI18n } from "@/composables/useI18n";
import { useAppStore } from "@/stores/app";
import { useConversationsStore } from "@/stores/conversations";
import { useDocumentsStore } from "@/stores/documents";
import { useOntologyStore } from "@/stores/ontology";
import { useWikiStore } from "@/stores/wiki";

const route = useRoute();
const router = useRouter();
const { pick, t } = useI18n();

const appStore = useAppStore();
const docsStore = useDocumentsStore();
const ontologyStore = useOntologyStore();
const wikiStore = useWikiStore();
const convStore = useConversationsStore();

const searchOpen = ref(false);
const ingestOpen = ref(false);
const mobileNavOpen = ref(false);

const navPrimary = computed(() => [
  { id: "ask", to: "/ask", label: t("nav_ask"), count: undefined as number | undefined },
  { id: "documents", to: "/documents", label: t("nav_documents"), count: docsStore.items.length },
  { id: "wiki", to: "/wiki", label: t("nav_wiki"), count: wikiStore.pages.length },
  { id: "ontology", to: "/ontology", label: t("nav_ontology"), count: ontologyStore.entities.length },
]);

const navSecondary = computed(() => [
  { id: "doctor", to: "/doctor", label: t("nav_doctor") },
  { id: "docs", to: "/docs/getting-started", label: t("nav_docs") },
]);

const lintStatusText = computed(() => {
  if (wikiStore.errorCount > 0) {
    return pick(`Lint ${wikiStore.errorCount} 项错误`, `${wikiStore.errorCount} lint errors`);
  }
  if (wikiStore.warningCount > 0) {
    return pick(`Lint ${wikiStore.warningCount} 项警告`, `${wikiStore.warningCount} lint warnings`);
  }
  return pick("Wiki 校验正常", "Wiki healthy");
});

const lintTone = computed(() =>
  wikiStore.errorCount > 0 ? "danger" : wikiStore.warningCount > 0 ? "warning" : "success",
);

function isActive(id: string): boolean {
  const path = route.path;
  if (id === "docs") return path.startsWith("/docs");
  return path === `/${id}`;
}

function go(to: string) {
  mobileNavOpen.value = false;
  router.push(to);
}

async function refreshWorkspace() {
  await Promise.all([
    appStore.refreshSystem(),
    docsStore.fetchAll(),
    ontologyStore.fetchAll(),
    wikiStore.fetchAll(),
    convStore.fetchAll(),
  ]);
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    searchOpen.value = true;
  }
}

onMounted(() => {
  refreshWorkspace();
  window.addEventListener("keydown", onGlobalKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onGlobalKeydown);
});
</script>

<template>
  <a href="#main-content" class="sr-only">{{ t("skip_to_content") }}</a>

  <div class="f-shell">
    <header class="f-topbar">
      <div class="f-topbar-left">
        <button
          type="button"
          class="f-mobile-menu-btn"
          :aria-label="pick('切换导航', 'Toggle navigation')"
          @click="mobileNavOpen = !mobileNavOpen"
        >
          <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M3 5h14M3 10h14M3 15h14" stroke-linecap="round" />
          </svg>
        </button>

        <a href="#/ask" class="f-brand" @click.prevent="go('/ask')">
          <span class="f-brand-mark" aria-hidden="true">D</span>
          <span class="f-brand-name">doc-tor</span>
          <span class="f-brand-tag">Fluent</span>
        </a>
      </div>

      <button type="button" class="f-search-trigger" @click="searchOpen = true">
        <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8">
          <circle cx="9" cy="9" r="6" />
          <path d="M13.5 13.5L17.5 17.5" stroke-linecap="round" />
        </svg>
        <span class="f-search-text">{{ t("search_placeholder") }}</span>
        <kbd class="f-kbd">Ctrl K</kbd>
      </button>

      <div class="f-topbar-right">
        <FluentButton appearance="primary" size="sm" @click="ingestOpen = true">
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
      </div>
    </header>

    <div class="f-body">
      <div
        v-if="mobileNavOpen"
        class="f-nav-scrim"
        aria-hidden="true"
        @click="mobileNavOpen = false"
      />

      <aside class="f-sidebar" :class="{ 'is-open': mobileNavOpen }" :aria-label="pick('主导航', 'Primary Navigation')">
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
            <span class="f-nav-label">{{ item.label }}</span>
            <span v-if="item.count !== undefined" class="f-nav-count">{{ item.count }}</span>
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
            <span class="f-nav-label">{{ item.label }}</span>
          </a>
        </nav>

        <div class="f-sidebar-footer">
          <button type="button" class="f-lint-pill" @click="go('/wiki')">
            <span class="f-lint-dot" :class="`is-${lintTone}`" />
            <span>{{ lintStatusText }}</span>
          </button>
        </div>
      </aside>

      <main id="main-content" class="f-main" tabindex="-1">
        <div class="f-workspace">
          <slot />
        </div>
      </main>
    </div>

    <DocumentIngestDrawer v-model:open="ingestOpen" @ingested="refreshWorkspace" />
    <GlobalSearchDrawer v-model:open="searchOpen" />
    <FluentToastHost />
  </div>
</template>

<style scoped>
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
  grid-template-columns: auto minmax(0, 440px) auto;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-l);
  background: var(--color-neutral-acrylic);
  backdrop-filter: blur(16px) saturate(160%);
  border-bottom: 1px solid var(--color-neutral-stroke-2);
}

.f-topbar-left,
.f-topbar-right {
  display: flex;
  align-items: center;
  gap: var(--space-s);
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
  gap: 8px;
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
  letter-spacing: -0.01em;
}

.f-brand-tag {
  font-size: 10px;
  font-weight: var(--font-weight-semibold);
  padding: 1px 6px;
  border-radius: var(--radius-circular);
  background: var(--color-brand-background-2);
  color: var(--color-brand-foreground-2);
}

.f-search-trigger {
  width: 100%;
  height: 32px;
  padding: 0 10px;
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-1);
  border-bottom-color: var(--color-neutral-stroke-accessible);
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-3);
  display: flex;
  align-items: center;
  gap: 8px;
  font-family: inherit;
  font-size: var(--font-size-200);
  cursor: pointer;
  transition: border-color var(--duration-fast) var(--curve-easy-ease);
}

.f-search-trigger:hover {
  border-color: var(--color-neutral-stroke-1-hover);
  color: var(--color-neutral-foreground-2);
}

.f-search-text {
  flex: 1;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.f-kbd {
  font-size: 11px;
  padding: 1px 5px;
  border-radius: var(--radius-small);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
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
  padding: var(--space-m) var(--space-s);
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  background: var(--color-neutral-background-3);
  border-inline-end: 1px solid var(--color-neutral-stroke-2);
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
  padding: 8px 12px 8px 16px;
  border-radius: var(--radius-medium);
  color: var(--color-neutral-foreground-2);
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-regular);
  text-decoration: none;
  transition:
    background-color var(--duration-fast) var(--curve-easy-ease),
    color var(--duration-fast) var(--curve-easy-ease);
}

.f-nav-item:hover {
  background: var(--color-neutral-background-subtle-hover);
  color: var(--color-neutral-foreground-1);
  text-decoration: none;
}

/* Signature Microsoft Fluent 2 3px Brand Pill active indicator */
.f-nav-item.is-active {
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-1);
  font-weight: var(--font-weight-semibold);
  box-shadow: var(--shadow-2);
}

.f-nav-item.is-active::before {
  content: "";
  position: absolute;
  inset-inline-start: 4px;
  inset-block: 8px;
  width: 3px;
  border-radius: var(--radius-circular);
  background: var(--color-brand-background);
}

.f-nav-count {
  font-size: 11px;
  font-weight: var(--font-weight-semibold);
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
  padding-top: var(--space-m);
  border-top: 1px solid var(--color-neutral-stroke-2);
}

.f-lint-pill {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border: none;
  border-radius: var(--radius-medium);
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

.f-main {
  min-width: 0;
  padding: var(--space-xxl) var(--space-xxxl);
}

.f-workspace {
  max-width: 1180px;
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

  .f-brand-tag,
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
    transition: transform var(--duration-normal) var(--curve-decelerate);
    box-shadow: var(--shadow-16);
  }

  .f-sidebar.is-open {
    transform: translateX(0);
  }

  .f-nav-scrim {
    display: block;
    position: fixed;
    inset: var(--topbar-h) 0 0 0;
    background: var(--color-neutral-backdrop);
    z-index: 42;
  }

  .f-main {
    padding: var(--space-l);
  }
}
</style>
