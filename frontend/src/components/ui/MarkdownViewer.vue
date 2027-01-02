<script setup lang="ts">
import { computed, onMounted, ref, useId, watch } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useGdriveImages } from "@/composables/useGdriveImages";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { copyToClipboard, renderMarkdown, sanitizeUrl } from "@/utils/format";

type ViewMode = "rendered" | "source";

const props = withDefaults(
  defineProps<{
    content: string;
    title?: string;
    format?: string;
    author?: string;
    sourceUrl?: string;
    publishedTime?: string;
    downloadUrl?: string;
    defaultMode?: ViewMode;
    showToolbar?: boolean;
  }>(),
  {
    title: "",
    format: "",
    author: "",
    sourceUrl: "",
    publishedTime: "",
    downloadUrl: "",
    defaultMode: "rendered",
    showToolbar: true,
  },
);

const emit = defineEmits<{
  (e: "download"): void;
}>();

const MARKDOWN_SANITIZER_CONFIG = {
  elements: [
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "hr", "br",
    "ul", "ol", "li",
    "blockquote", "pre", "code",
    "strong", "em", "del",
    "a", "img", "figure", "figcaption",
    "div", "span",
  ],
  attributes: [
    "class", "href", "target", "rel",
    "src", "alt", "loading", "decoding", "referrerpolicy",
    "role", "aria-label", "data-label", "data-lang", "data-gdrive-file-id",
  ],
};

const { pick, t } = useI18n();
const toast = useToast();
const { hydrateGdriveImages, revokeAll } = useGdriveImages();

const uid = useId();
const renderedTabId = `${uid}-tab-rendered`;
const sourceTabId = `${uid}-tab-source`;

const mode = ref<ViewMode>(props.defaultMode);
const articleRef = ref<HTMLElement | null>(null);
const renderedTabRef = ref<HTMLButtonElement | null>(null);
const sourceTabRef = ref<HTMLButtonElement | null>(null);

const safeSourceUrl = computed(() => sanitizeUrl(props.sourceUrl, false));
const charCountText = computed(() =>
  new Intl.NumberFormat().format((props.content ?? "").length),
);
const hasMetadata = computed(() =>
  Boolean(props.format || props.author || props.publishedTime || safeSourceUrl.value),
);

function hydrateRendered() {
  const el = articleRef.value;
  if (!el) return;
  const html = renderMarkdown(props.content ?? "");
  if ("setHTML" in Element.prototype) {
    (el as HTMLElement & { setHTML?: (h: string, opts?: unknown) => void }).setHTML?.(html, {
      sanitizer: MARKDOWN_SANITIZER_CONFIG,
    });
  } else {
    el.innerHTML = html;
  }
  void hydrateGdriveImages(el);
}

onMounted(hydrateRendered);
watch(
  () => [mode.value, props.content] as const,
  () => {
    if (mode.value === "rendered") {
      hydrateRendered();
    } else {
      revokeAll();
    }
  },
  { flush: "post" },
);

watch(
  () => props.defaultMode,
  (next) => {
    mode.value = next;
  },
);

function onTabKeydown(e: KeyboardEvent) {
  let target: ViewMode | null = null;
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    target = mode.value === "rendered" ? "source" : "rendered";
  } else if (e.key === "Home") {
    target = "rendered";
  } else if (e.key === "End") {
    target = "source";
  }
  if (!target) return;
  e.preventDefault();
  mode.value = target;
  (target === "rendered" ? renderedTabRef.value : sourceTabRef.value)?.focus();
}

async function copySource() {
  if (!props.content) return;
  await copyToClipboard(props.content);
  toast.success(t("copied"));
}
</script>

<template>
  <div class="f-md-viewer">
    <div v-if="hasMetadata" class="f-md-meta">
      <FluentBadge v-if="format" tone="info" shape="rounded">{{ format }}</FluentBadge>
      <span v-if="author" class="f-md-meta-item">{{ author }}</span>
      <span v-if="publishedTime" class="f-md-meta-item f-num">{{ publishedTime }}</span>
      <a
        v-if="safeSourceUrl"
        :href="safeSourceUrl"
        target="_blank"
        rel="noopener noreferrer"
        class="f-md-meta-link"
      >
        {{ pick("原文链接 ↗", "Source ↗") }}
      </a>
    </div>

    <div v-if="showToolbar" class="f-md-toolbar">
      <div class="f-md-tablist" role="tablist" :aria-label="pick('Markdown 视图模式', 'Markdown view mode')">
        <button
          :id="renderedTabId"
          ref="renderedTabRef"
          type="button"
          role="tab"
          class="f-md-tab"
          :aria-selected="mode === 'rendered'"
          :tabindex="mode === 'rendered' ? 0 : -1"
          @click="mode = 'rendered'"
          @keydown="onTabKeydown"
        >
          {{ pick("预览", "Rendered") }}
        </button>
        <button
          :id="sourceTabId"
          ref="sourceTabRef"
          type="button"
          role="tab"
          class="f-md-tab"
          :aria-selected="mode === 'source'"
          :tabindex="mode === 'source' ? 0 : -1"
          @click="mode = 'source'"
          @keydown="onTabKeydown"
        >
          {{ pick("源码", "Markdown") }}
        </button>
      </div>

      <div class="f-md-actions">
        <span class="f-md-count f-num">
          {{ charCountText }} {{ pick("字符", "chars") }}
        </span>
        <FluentButton
          size="sm"
          appearance="subtle"
          :disabled="!content"
          @click="copySource"
        >
          {{ pick("复制 Markdown", "Copy Markdown") }}
        </FluentButton>
        <FluentButton
          v-if="downloadUrl"
          size="sm"
          appearance="secondary"
          @click="emit('download')"
        >
          {{ pick("下载 .md", "Download .md") }}
        </FluentButton>
      </div>
    </div>

    <div
      role="tabpanel"
      :aria-labelledby="renderedTabId"
      :hidden="mode !== 'rendered'"
      tabindex="0"
      class="f-md-panel-host"
    >
      <article ref="articleRef" class="f-prose f-md-article" :aria-label="title || pick('Markdown 正文', 'Markdown content')" />
    </div>

    <div
      role="tabpanel"
      :aria-labelledby="sourceTabId"
      :hidden="mode !== 'source'"
      tabindex="0"
      class="f-md-panel-host"
    >
      <pre class="f-md-source"><code>{{ content }}</code></pre>
    </div>
  </div>
</template>

<style scoped>
.f-md-viewer {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
  min-width: 0;
  max-width: 100%;
}

.f-md-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 8px 12px;
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
  border: 1px solid var(--color-neutral-stroke-3);
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  min-width: 0;
}

.f-md-meta-item {
  overflow-wrap: anywhere;
  min-width: 0;
}

.f-md-meta-link {
  color: var(--color-brand-foreground-link);
  text-decoration: none;
  white-space: nowrap;
}

.f-md-meta-link:hover {
  text-decoration: underline;
}

.f-md-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  min-width: 0;
}

.f-md-tablist {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.f-md-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  padding: 7px 12px;
  border: none;
  background: transparent;
  color: var(--color-neutral-foreground-2);
  font-family: inherit;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  white-space: nowrap;
  cursor: pointer;
  border-radius: var(--radius-medium) var(--radius-medium) 0 0;
  transition:
    color var(--duration-fast) var(--curve-easy-ease),
    background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-md-tab:hover {
  color: var(--color-neutral-foreground-1);
  background: var(--color-neutral-background-subtle-hover);
}

.f-md-tab[aria-selected="true"] {
  color: var(--color-neutral-foreground-1);
}

.f-md-tab[aria-selected="true"]::after {
  content: "";
  position: absolute;
  inset-inline: 8px;
  inset-block-end: 0;
  border-block-end: 3px solid var(--color-brand-stroke-1);
  border-radius: 3px 3px 0 0;
}

.f-md-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding-bottom: 4px;
}

.f-md-count {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  margin-right: 2px;
}

.f-md-panel-host {
  min-width: 0;
  max-width: 100%;
}

.f-md-panel-host:focus-visible {
  outline: 2px solid var(--color-stroke-focus-2);
  outline-offset: 2px;
  border-radius: var(--radius-large);
}

.f-md-article {
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-large);
  border: 1px solid var(--color-neutral-stroke-3);
  background: var(--color-neutral-background-1);
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
}

.f-md-source {
  margin: 0;
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-large);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
  color: var(--color-neutral-foreground-1);
  font-family: var(--font-family-mono);
  font-size: var(--font-size-mono);
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  max-width: 100%;
}

@media (pointer: coarse), (max-width: 640px) {
  .f-md-tab {
    min-height: 44px;
    padding: 10px 14px;
    font-size: var(--font-size-300);
  }
}

@media (max-width: 640px) {
  .f-md-article,
  .f-md-source {
    padding: var(--space-m);
  }
}
</style>
