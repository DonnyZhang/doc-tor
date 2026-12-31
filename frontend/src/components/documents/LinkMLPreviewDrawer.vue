<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ApiError } from "@/api/client";
import { driveApi } from "@/api/modules/drive";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import type { DriveSyncItem, LinkMLArtifactRef } from "@/types/api";
import { formatDateTime } from "@/utils/format";

const props = withDefaults(
  defineProps<{
    open: boolean;
    item: DriveSyncItem | null;
    artifact: LinkMLArtifactRef | null;
    canImport?: boolean;
    importing?: boolean;
  }>(),
  {
    canImport: false,
    importing: false,
  },
);

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "import", item: DriveSyncItem): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();

const loading = ref(false);
const downloading = ref(false);
const copied = ref(false);
const errorMsg = ref("");
const errorStatus = ref<number | null>(null);
const content = ref("");
const resolvedFilename = ref("");

let fetchSeq = 0;

const artifactRef = computed(() => {
  const art = props.artifact;
  if (!art) return "";
  return (art.remote_file_id || art.rel_path || art.name || "").trim();
});

const displayTitle = computed(() => {
  return resolvedFilename.value || props.artifact?.name || pick("LinkML 预览", "LinkML Preview");
});

const subtitleText = computed(() => {
  const art = props.artifact;
  if (!art) return "";
  const parts: string[] = [];
  if (art.rel_path) parts.push(art.rel_path);
  if (art.size_bytes && art.size_bytes > 0) {
    parts.push(
      art.size_bytes < 1024
        ? `${art.size_bytes} B`
        : art.size_bytes < 1024 * 1024
          ? `${(art.size_bytes / 1024).toFixed(1)} KB`
          : `${(art.size_bytes / (1024 * 1024)).toFixed(2)} MB`,
    );
  }
  if (art.modified_at) parts.push(formatDateTime(art.modified_at));
  return parts.join(" · ");
});

const lineCount = computed(() => {
  if (!content.value) return 0;
  return content.value.split("\n").length;
});

const kindLabel = computed(() => {
  const kind = (props.artifact?.kind || "").toLowerCase();
  if (kind === "schema" || kind === "linkml_schema") return "Schema";
  if (kind === "data" || kind === "linkml_data") return pick("数据", "Data");
  if (kind === "linkml_bundle") return pick("复合包", "Bundle");
  return "YAML";
});

const isAuthError = computed(
  () => errorStatus.value === 401 || errorStatus.value === 403,
);

async function loadPreview() {
  const item = props.item;
  const refKey = artifactRef.value;
  if (!props.open || !item || !refKey) return;
  const seq = ++fetchSeq;
  loading.value = true;
  errorMsg.value = "";
  errorStatus.value = null;
  copied.value = false;
  content.value = "";
  resolvedFilename.value = props.artifact?.name || "";

  try {
    const res = await driveApi.fetchDriveItemArtifactText(
      item.id,
      refKey,
      props.artifact?.name || "artifact.yaml",
    );
    if (seq !== fetchSeq) return;
    content.value = res.content;
    resolvedFilename.value = res.filename || props.artifact?.name || "";
  } catch (err) {
    if (seq !== fetchSeq) return;
    if (err instanceof ApiError) {
      errorStatus.value = err.status;
      errorMsg.value = err.message;
    } else {
      errorMsg.value = err instanceof Error ? err.message : String(err);
    }
  } finally {
    if (seq === fetchSeq) {
      loading.value = false;
    }
  }
}

async function handleCopy() {
  if (!content.value) return;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(content.value);
    } else {
      const ta = document.createElement("textarea");
      ta.value = content.value;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    copied.value = true;
    toast.success(pick("已复制 YAML 内容", "YAML copied to clipboard"));
    setTimeout(() => {
      copied.value = false;
    }, 1800);
  } catch {
    toast.error(pick("复制失败，请手动选中文本复制", "Copy failed; please select and copy manually."));
  }
}

async function handleDownload() {
  if (!props.item || !artifactRef.value || downloading.value) return;
  downloading.value = true;
  try {
    await driveApi.downloadDriveItemArtifact(
      props.item.id,
      artifactRef.value,
      displayTitle.value || "artifact.yaml",
    );
    toast.success(pick(`已开始下载「${displayTitle.value}」`, `Downloading '${displayTitle.value}'`));
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    toast.error(pick(`下载失败：${msg}`, `Download failed: ${msg}`));
  } finally {
    downloading.value = false;
  }
}

async function handleReauthAndRetry() {
  const ok = await authStore.reconnectDrive("drive");
  if (ok) {
    await loadPreview();
  } else if (authStore.authError) {
    toast.error(authStore.authError);
  }
}

watch(
  () => [props.open, props.item?.id, artifactRef.value] as const,
  ([isOpen]) => {
    if (isOpen) {
      void loadPreview();
    } else {
      fetchSeq += 1;
      errorMsg.value = "";
      errorStatus.value = null;
      copied.value = false;
    }
  },
  { immediate: true },
);
</script>

<template>
  <FluentDrawer
    :open="open"
    drawer-id="linkml-artifact-preview-drawer"
    size="lg"
    :title="displayTitle"
    :subtitle="subtitleText"
    @update:open="emit('update:open', $event)"
  >
    <template #header-actions>
      <FluentBadge v-if="artifact" tone="brand" shape="rounded">
        {{ kindLabel }}
      </FluentBadge>
    </template>

    <div class="f-preview-body">
      <div v-if="loading" class="f-preview-state" role="status" aria-live="polite">
        <span class="f-stream-dot" aria-hidden="true" />
        <span>{{ pick("正在加载 LinkML YAML 文件内容...", "Loading LinkML YAML content...") }}</span>
      </div>

      <div v-else-if="errorMsg" class="f-preview-error" role="alert">
        <strong>{{ pick("无法预览此 LinkML 文件", "Unable to preview this LinkML file") }}</strong>
        <p>{{ errorMsg }}</p>
        <div class="f-preview-error-actions">
          <FluentButton
            v-if="isAuthError && authStore.isSignedIn"
            size="sm"
            appearance="primary"
            @click="handleReauthAndRetry"
          >
            {{ pick("重新授权 Drive", "Reconnect Drive") }}
          </FluentButton>
          <FluentButton size="sm" appearance="secondary" @click="loadPreview">
            {{ pick("重试", "Retry") }}
          </FluentButton>
        </div>
      </div>

      <div v-else class="f-preview-code-wrap">
        <div class="f-preview-meta-bar">
          <span class="f-muted f-num">
            {{ lineCount }} {{ pick("行", "lines") }}
          </span>
          <span v-if="item?.name" class="f-muted f-truncate" :title="item.rel_path">
            {{ pick("所属文档：", "Source: ") }}{{ item.name }}
          </span>
        </div>
        <pre class="f-preview-pre" tabindex="0"><code>{{ content || pick("(文件内容为空)", "(File is empty)") }}</code></pre>
      </div>
    </div>

    <template #footer>
      <div class="f-preview-footer">
        <div class="f-preview-footer-left">
          <FluentButton
            size="sm"
            appearance="secondary"
            :disabled="!content || loading"
            @click="handleCopy"
          >
            {{ copied ? pick("已复制", "Copied") : pick("复制内容", "Copy") }}
          </FluentButton>
          <FluentButton
            size="sm"
            appearance="secondary"
            :loading="downloading"
            :disabled="!item || !artifactRef"
            @click="handleDownload"
          >
            {{ pick("下载", "Download") }}
          </FluentButton>
          <a
            v-if="artifact?.web_view_link"
            :href="artifact.web_view_link"
            target="_blank"
            rel="noopener noreferrer"
            class="f-btn f-btn--subtle f-btn--sm"
          >
            {{ pick("在 Drive 查看", "Open Drive") }}
          </a>
        </div>
        <div class="f-preview-footer-right">
          <FluentButton
            v-if="canImport && item"
            size="sm"
            appearance="primary"
            :loading="importing"
            @click="emit('import', item)"
          >
            {{ pick("导入本体", "Import Ontology") }}
          </FluentButton>
          <FluentButton size="sm" appearance="subtle" @click="emit('update:open', false)">
            {{ pick("关闭", "Close") }}
          </FluentButton>
        </div>
      </div>
    </template>
  </FluentDrawer>
</template>

<style scoped>
.f-preview-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
  min-height: 220px;
}

.f-preview-state {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: var(--space-xl);
  color: var(--color-neutral-foreground-2);
  font-size: var(--font-size-300);
}

.f-preview-error {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-l);
  border-radius: var(--radius-large);
  background: var(--color-status-danger-bg);
  color: var(--color-status-danger-fg);
  font-size: var(--font-size-300);
}

.f-preview-error p {
  margin: 0;
  word-break: break-word;
}

.f-preview-error-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-s);
  margin-top: var(--space-xs);
}

.f-preview-code-wrap {
  display: flex;
  flex-direction: column;
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
  overflow: hidden;
  border: 1px solid var(--color-neutral-stroke-2);
}

.f-preview-meta-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  padding: 6px 12px;
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-3);
  font-size: var(--font-size-200);
}

.f-preview-pre {
  margin: 0;
  padding: var(--space-m) var(--space-l);
  max-height: calc(100dvh - 260px);
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--color-neutral-foreground-1);
  white-space: pre;
  tab-size: 2;
}

.f-muted {
  color: var(--color-neutral-foreground-3);
}

.f-preview-footer {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-preview-footer-left,
.f-preview-footer-right {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  flex-wrap: wrap;
}

@media (max-width: 640px) {
  .f-preview-pre {
    font-size: 12px;
    padding: var(--space-s) var(--space-m);
    max-height: calc(100dvh - 290px);
  }
}
</style>
