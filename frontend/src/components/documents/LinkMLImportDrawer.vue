<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from "vue";
import { documentsApi } from "@/api/modules/documents";
import { driveApi } from "@/api/modules/drive";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import type { LinkMLImportResult } from "@/types/api";
import { copyToClipboard, renderMarkdown } from "@/utils/format";
import { inferDocIdFromFilename } from "@/utils/linkmlDetect";

const props = withDefaults(
  defineProps<{
    open: boolean;
    initialTab?: "import" | "protocol";
    initialDocumentId?: string;
    initialDocumentTitle?: string;
    folderId?: string;
    folderName?: string;
    watchId?: string;
  }>(),
  {
    initialTab: "import",
    initialDocumentId: "",
    initialDocumentTitle: "",
    folderId: "",
    folderName: "",
    watchId: "",
  },
);

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "imported", result: LinkMLImportResult): void;
  (e: "protocolSynced"): void;
}>();

const { pick, t } = useI18n();
const toast = useToast();
const authStore = useAuthStore();

const uid = useId();
const drawerId = `linkml-import-drawer-${uid}`;
const formId = `linkml-import-form-${uid}`;
const schemaFileInputRef = ref<HTMLInputElement | null>(null);
const dataFileInputRef = ref<HTMLInputElement | null>(null);

const activeTab = ref<"import" | "protocol">("import");
const schemaYaml = ref("");
const dataYaml = ref("");
const schemaFilename = ref("");
const dataFilename = ref("");
const documentId = ref("");
const documentTitle = ref("");
const sourceUrl = ref("");

const protocolFilename = ref("AGENT_PROTOCOL.md");
const protocolContent = ref("");
const protocolViewMode = ref<"rendered" | "raw">("rendered");
const copyStatusText = ref("");
let copyStatusTimer: ReturnType<typeof setTimeout> | null = null;
let lastCopyAnnouncement = "";

const tabs = computed<PivotTab[]>(() => [
  { id: "import", label: pick("手动导入 LinkML", "Manual LinkML Import") },
  { id: "protocol", label: pick("外部 Agent 协议", "AGENT_PROTOCOL.md") },
]);

const canSubmitImport = computed(
  () => Boolean(schemaYaml.value.trim() && dataYaml.value.trim()),
);

const renderedProtocol = computed(() =>
  protocolContent.value ? renderMarkdown(protocolContent.value) : "",
);

const canSyncToDrive = computed(() =>
  Boolean(
    props.folderId ||
      props.watchId ||
      (authStore.isDriveStorageActive && authStore.storageProfile?.driveFolderId),
  ),
);

async function readTextFile(file: File): Promise<string> {
  if (typeof file.text === "function") {
    return file.text();
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("Failed to read file"));
    reader.readAsText(file, "utf-8");
  });
}

async function onSchemaFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  try {
    schemaYaml.value = await readTextFile(file);
    schemaFilename.value = file.name;
    if (!documentId.value.trim()) {
      const inferred = inferDocIdFromFilename(file.name);
      if (inferred) documentId.value = inferred;
    }
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
}

async function onDataFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  try {
    dataYaml.value = await readTextFile(file);
    dataFilename.value = file.name;
    if (!documentId.value.trim()) {
      const inferred = inferDocIdFromFilename(file.name);
      if (inferred) documentId.value = inferred;
    }
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
}

function resetImportForm() {
  schemaYaml.value = "";
  dataYaml.value = "";
  schemaFilename.value = "";
  dataFilename.value = "";
  documentId.value = "";
  documentTitle.value = "";
  sourceUrl.value = "";
  if (schemaFileInputRef.value) schemaFileInputRef.value.value = "";
  if (dataFileInputRef.value) dataFileInputRef.value.value = "";
}

const loadProtocolAction = useAsyncAction(async () => {
  const res = await driveApi.getAgentProtocol();
  protocolFilename.value = res.filename || "AGENT_PROTOCOL.md";
  protocolContent.value = res.content || "";
});

const importAction = useAsyncAction(async () => {
  if (!schemaYaml.value.trim() || !dataYaml.value.trim()) {
    toast.warning(
      pick(
        "请同时提供 Schema YAML 与 Data YAML 内容（支持 .yaml/.yml、.linkml.yaml、.schema.linkml.yaml、.data.yaml）",
        "Both Schema YAML and Data YAML contents are required.",
      ),
    );
    return;
  }
  const res = await documentsApi.importLinkML({
    schema_yaml: schemaYaml.value,
    data_yaml: dataYaml.value,
    document_id: documentId.value.trim() || undefined,
    document_title: documentTitle.value.trim() || undefined,
    source_url: sourceUrl.value.trim() || undefined,
  });

  const domainText = res.domains.length ? res.domains.join(", ") : "-";
  toast.success(
    pick(
      `LinkML 导入完成（Rev #${res.ontology_revision}）：实体 ${res.entities_upserted}（合并 ${res.entities_merged}）· 关系 ${res.links_upserted} · 规则 ${res.rules_upserted} · 约束 ${res.constraints_upserted} · 业务域 ${domainText}`,
      `LinkML imported (Rev #${res.ontology_revision}): ${res.entities_upserted} entities (${res.entities_merged} merged), ${res.links_upserted} links, ${res.rules_upserted} rules, ${res.constraints_upserted} constraints.`,
    ),
  );
  if (res.validation_warnings?.length) {
    const preview = res.validation_warnings.slice(0, 2).join("; ");
    toast.warning(
      pick(
        `校验提醒 (${res.validation_warnings.length})：${preview}`,
        `Validation warnings (${res.validation_warnings.length}): ${preview}`,
      ),
    );
  }
  emit("imported", res);
  resetImportForm();
  emit("update:open", false);
});

const syncProtocolAction = useAsyncAction(async () => {
  const folderId =
    props.folderId ||
    (authStore.isDriveStorageActive ? authStore.storageProfile?.driveFolderId || "" : "");
  const folderName =
    props.folderName ||
    (authStore.isDriveStorageActive ? authStore.storageProfile?.driveFolderName || "" : "");
  const watchId = !folderId ? props.watchId || "" : "";

  if (!folderId && !watchId) {
    toast.warning(
      pick(
        "请先绑定 Google Drive 存储目录或配置同步目录后再写入协议文件",
        "Please bind a Google Drive folder or sync watch before writing the protocol file.",
      ),
    );
    return;
  }

  if (folderId && authStore.isDriveStorageActive && !authStore.hasValidDriveToken) {
    const ok = await authStore.reconnectDrive("drive");
    if (!ok) {
      toast.warning(
        pick("请先完成 Google Drive 权限授权后再写入协议文件", "Please reconnect Google Drive first."),
      );
      return;
    }
  }

  const res = await driveApi.syncAgentProtocol({
    ...(folderId ? { folder_id: folderId, folder_name: folderName || undefined } : {}),
    ...(watchId ? { watch_id: watchId } : {}),
  });
  toast.success(
    res.unchanged
      ? pick(
          `${res.filename} 已是最新版本，无需覆盖`,
          `${res.filename} is already up to date in Drive.`,
        )
      : pick(
          `已将 ${res.filename} 写入 Google Drive 根目录`,
          `Wrote ${res.filename} to Google Drive root folder.`,
        ),
  );
  emit("protocolSynced");
});

function announceCopyFeedback(message: string) {
  if (copyStatusTimer) clearTimeout(copyStatusTimer);
  const next = message === lastCopyAnnouncement ? `${message}\u00A0` : message;
  lastCopyAnnouncement = next;
  copyStatusText.value = "";
  requestAnimationFrame(() => {
    copyStatusText.value = next;
  });
  copyStatusTimer = setTimeout(() => {
    copyStatusText.value = "";
  }, 2200);
}

async function copyProtocol() {
  if (!protocolContent.value) return;
  try {
    await copyToClipboard(protocolContent.value);
    toast.success(t("copied"));
    announceCopyFeedback(pick("已复制协议", "Protocol copied"));
  } catch {
    const failMsg = pick("复制失败，请手动全选复制", "Copy failed");
    toast.error(failMsg);
    announceCopyFeedback(failMsg);
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) return;
    activeTab.value = props.initialTab || "import";
    // 每次打开严格同步或重置文档 ID 与标题，防止残留上一次目标导致误覆写
    documentId.value = props.initialDocumentId || "";
    documentTitle.value = props.initialDocumentTitle || "";
    sourceUrl.value = "";
    schemaYaml.value = "";
    dataYaml.value = "";
    schemaFilename.value = "";
    dataFilename.value = "";
    if (schemaFileInputRef.value) schemaFileInputRef.value.value = "";
    if (dataFileInputRef.value) dataFileInputRef.value.value = "";
    if (activeTab.value === "protocol" && !protocolContent.value) {
      void loadProtocolAction.run();
    }
  },
);

watch(activeTab, (tab) => {
  if (tab === "protocol" && !protocolContent.value && !loadProtocolAction.loading.value) {
    void loadProtocolAction.run();
  }
});

onBeforeUnmount(() => {
  if (copyStatusTimer) clearTimeout(copyStatusTimer);
});
</script>

<template>
  <FluentDrawer
    :drawer-id="drawerId"
    :open="open"
    size="lg"
    :title="pick('外部 Agent 协议与 LinkML 导入', 'Agent Protocol & LinkML Import')"
    :subtitle="
      pick(
        '上传成对 Schema 与 Data 文件（支持 .yaml/.yml、.linkml.yaml、.schema.linkml.yaml、.data.yaml）幂等合入本体库，或查看并同步 AGENT_PROTOCOL.md',
        'Import paired LinkML YAML packages (.yaml/.yml, .linkml.yaml, .schema.linkml.yaml, .data.yaml) or inspect AGENT_PROTOCOL.md',
      )
    "
    @update:open="emit('update:open', $event)"
  >
    <div class="f-linkml-drawer">
      <FluentPivot
        v-model="activeTab"
        :tabs="tabs"
        :aria-label="pick('LinkML 导入与协议选项卡', 'LinkML import and protocol tabs')"
      />

      <!-- Tab 1: Manual paired LinkML YAML import -->
      <form
        v-if="activeTab === 'import'"
        :id="formId"
        class="f-form-stack"
        @submit.prevent="importAction.run()"
      >
        <div class="f-meta-grid">
          <label class="f-field">
            <span class="f-label">{{ pick("文档 ID（可选）", "Document ID (optional)") }}</span>
            <input
              v-model="documentId"
              type="text"
              class="f-input"
              :placeholder="pick('留空将从 YAML 或文件名推断', 'Auto-inferred from YAML if empty')"
            />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("文档标题（可选）", "Document Title (optional)") }}</span>
            <input
              v-model="documentTitle"
              type="text"
              class="f-input"
              :placeholder="pick('可选：覆盖或补充文档标题', 'Optional document title')"
            />
          </label>
        </div>

        <label class="f-field">
          <span class="f-label">{{ pick("来源 URL（可选）", "Source URL (optional)") }}</span>
          <input
            v-model="sourceUrl"
            type="url"
            class="f-input"
            placeholder="https://x.com/..."
          />
        </label>

        <div class="f-yaml-block">
          <div class="f-yaml-head">
            <span class="f-label">
              1. {{ pick("元模型 Schema", "LinkML Schema") }} (<code>.schema.linkml.yaml</code>)
            </span>
            <div class="f-yaml-head-actions">
              <FluentBadge v-if="schemaFilename" tone="info" shape="rounded">
                {{ schemaFilename }}
              </FluentBadge>
              <label class="f-file-trigger">
                <input
                  ref="schemaFileInputRef"
                  type="file"
                  accept=".yaml,.yml,application/x-yaml,text/yaml,text/plain"
                  class="sr-only"
                  @change="onSchemaFileChange"
                />
                <span>{{ pick("选择 Schema 文件", "Choose Schema File") }}</span>
              </label>
            </div>
          </div>
          <textarea
            v-model="schemaYaml"
            name="schema_yaml"
            class="f-textarea f-mono-area"
            rows="9"
            spellcheck="false"
            :placeholder="pick('粘贴或上传 <doc_id>.schema.linkml.yaml 内容...', 'Paste or load <doc_id>.schema.linkml.yaml...')"
            required
          />
        </div>

        <div class="f-yaml-block">
          <div class="f-yaml-head">
            <span class="f-label">
              2. {{ pick("结构化实例数据", "Structured Instance Data") }} (<code>.data.yaml</code>)
            </span>
            <div class="f-yaml-head-actions">
              <FluentBadge v-if="dataFilename" tone="info" shape="rounded">
                {{ dataFilename }}
              </FluentBadge>
              <label class="f-file-trigger">
                <input
                  ref="dataFileInputRef"
                  type="file"
                  accept=".yaml,.yml,application/x-yaml,text/yaml,text/plain"
                  class="sr-only"
                  @change="onDataFileChange"
                />
                <span>{{ pick("选择 Data 文件", "Choose Data File") }}</span>
              </label>
            </div>
          </div>
          <textarea
            v-model="dataYaml"
            name="data_yaml"
            class="f-textarea f-mono-area"
            rows="10"
            spellcheck="false"
            :placeholder="pick('粘贴或上传 <doc_id>.data.yaml 内容...', 'Paste or load <doc_id>.data.yaml...')"
            required
          />
        </div>
      </form>

      <!-- Tab 2: Live AGENT_PROTOCOL.md viewer + Copy + Sync to Drive -->
      <div v-else class="f-protocol-tab">
        <div class="f-protocol-bar">
          <div class="f-protocol-bar-left">
            <FluentBadge tone="brand" shape="rounded">{{ protocolFilename }}</FluentBadge>
            <div class="f-chip-row">
              <button
                type="button"
                class="f-chip"
                :aria-pressed="protocolViewMode === 'rendered'"
                @click="protocolViewMode = 'rendered'"
              >
                {{ pick("阅读视图", "Rendered") }}
              </button>
              <button
                type="button"
                class="f-chip"
                :aria-pressed="protocolViewMode === 'raw'"
                @click="protocolViewMode = 'raw'"
              >
                {{ pick("Markdown 源码", "Raw Markdown") }}
              </button>
            </div>
          </div>

          <div class="f-protocol-bar-actions">
            <span class="f-copy-wrap">
              <FluentButton
                type="button"
                size="sm"
                appearance="secondary"
                :disabled="!protocolContent"
                @click="copyProtocol"
              >
                {{ pick("一键复制协议", "Copy Protocol") }}
              </FluentButton>
              <span class="sr-only" role="status" aria-live="polite">{{ copyStatusText }}</span>
            </span>
            <FluentButton
              type="button"
              size="sm"
              appearance="primary"
              :loading="syncProtocolAction.loading.value"
              :disabled="!canSyncToDrive"
              @click="syncProtocolAction.run()"
            >
              {{ pick("写入 Google Drive 根目录", "Write to Google Drive Root") }}
            </FluentButton>
          </div>
        </div>

        <div v-if="loadProtocolAction.loading.value" class="f-protocol-loading">
          {{ pick("正在加载 AGENT_PROTOCOL.md 规范...", "Loading AGENT_PROTOCOL.md...") }}
        </div>

        <FluentEmptyState
          v-else-if="!protocolContent"
          :title="pick('未能加载协议内容', 'Could not load protocol')"
          :description="
            loadProtocolAction.error.value ||
              pick('请点击重新加载以获取最新的 AGENT_PROTOCOL.md 协议规范。', 'Click retry to fetch AGENT_PROTOCOL.md from server.')
          "
        >
          <template #action>
            <FluentButton type="button" appearance="secondary" @click="loadProtocolAction.run()">
              {{ pick("重新加载", "Reload") }}
            </FluentButton>
          </template>
        </FluentEmptyState>

        <article
          v-else-if="protocolViewMode === 'rendered'"
          class="f-prose f-protocol-prose"
          v-html="renderedProtocol"
        />

        <pre
          v-else
          class="f-protocol-raw"
          tabindex="0"
        ><code>{{ protocolContent }}</code></pre>
      </div>
    </div>

    <template #footer>
      <template v-if="activeTab === 'import'">
        <FluentButton type="button" appearance="subtle" @click="resetImportForm">
          {{ pick("清空", "Clear") }}
        </FluentButton>
        <FluentButton type="button" @click="emit('update:open', false)">
          {{ pick("取消", "Cancel") }}
        </FluentButton>
        <FluentButton
          type="submit"
          :form="formId"
          appearance="primary"
          :loading="importAction.loading.value"
          :disabled="!canSubmitImport"
        >
          {{ pick("导入到本体库", "Import to Ontology") }}
        </FluentButton>
      </template>
      <template v-else>
        <FluentButton
          type="button"
          appearance="subtle"
          :loading="loadProtocolAction.loading.value"
          @click="loadProtocolAction.run()"
        >
          {{ pick("刷新规范", "Refresh") }}
        </FluentButton>
        <FluentButton type="button" @click="emit('update:open', false)">
          {{ pick("关闭", "Close") }}
        </FluentButton>
      </template>
    </template>
  </FluentDrawer>
</template>

<style scoped>
.f-linkml-drawer,
.f-protocol-tab {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-m);
}

.f-yaml-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-snug);
}

.f-yaml-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-yaml-head-actions {
  display: inline-flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-file-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 26px;
  padding: 3px 10px;
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-1);
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-1);
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  cursor: pointer;
  transition:
    background-color var(--duration-fast) var(--curve-easy-ease),
    border-color var(--duration-fast) var(--curve-easy-ease);
}

.f-file-trigger:hover {
  background: var(--color-neutral-background-1-hover);
  border-color: var(--color-neutral-stroke-1-hover);
}

.f-file-trigger:has(input:focus-visible) {
  outline: 2px solid var(--color-stroke-focus-2);
  outline-offset: 2px;
}

.f-mono-area {
  font-family: var(--font-family-mono);
  font-size: 12.5px;
  line-height: 1.5;
  tab-size: 2;
}

.f-protocol-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  padding: var(--space-m) var(--space-l);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
}

.f-protocol-bar-left,
.f-protocol-bar-actions {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-copy-wrap {
  display: inline-flex;
  align-items: center;
}

.f-protocol-loading {
  padding: var(--space-xl) 0;
  text-align: center;
  color: var(--color-neutral-foreground-3);
  font-size: var(--font-size-200);
}

.f-protocol-prose {
  padding-bottom: var(--space-m);
}

.f-protocol-raw {
  max-height: 65vh;
  overflow: auto;
  font-size: 12px;
  line-height: 1.55;
  white-space: pre;
}

@media (max-width: 640px) {
  .f-meta-grid {
    grid-template-columns: 1fr;
  }
}
</style>
