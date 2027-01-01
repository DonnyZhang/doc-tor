<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { documentsApi } from "@/api/modules/documents";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { LinkMLImportResult } from "@/types/api";
import { inferDocIdFromFilename } from "@/utils/linkmlDetect";

const props = withDefaults(
  defineProps<{
    open: boolean;
    initialDocumentId?: string;
    initialDocumentTitle?: string;
    folderId?: string;
    folderName?: string;
    watchId?: string;
  }>(),
  {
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
}>();

const { pick } = useI18n();
const toast = useToast();

const uid = useId();
const drawerId = `linkml-import-drawer-${uid}`;
const formId = `linkml-import-form-${uid}`;
const schemaFileInputRef = ref<HTMLInputElement | null>(null);
const dataFileInputRef = ref<HTMLInputElement | null>(null);

const schemaYaml = ref("");
const dataYaml = ref("");
const schemaFilename = ref("");
const dataFilename = ref("");
const documentId = ref("");
const documentTitle = ref("");
const sourceUrl = ref("");

const canSubmitImport = computed(
  () => Boolean(schemaYaml.value.trim()),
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

const importAction = useAsyncAction(async () => {
  if (!schemaYaml.value.trim()) {
    toast.warning(
      pick(
        "请提供 LinkML Schema 或单文件复合包 YAML 内容（Data YAML 为可选）",
        "Schema or bundle YAML content is required (Data YAML is optional).",
      ),
    );
    return;
  }
  const res = await documentsApi.importLinkML({
    schema_yaml: schemaYaml.value,
    data_yaml: dataYaml.value.trim() || undefined,
    document_id: documentId.value.trim() || undefined,
    document_title: documentTitle.value.trim() || undefined,
    source_url: sourceUrl.value.trim() || undefined,
  });

  const domainText = res.domains.length ? res.domains.join(", ") : "-";
  toast.success(
    pick(
      `LinkML 导入完成（Rev #${res.ontology_revision}）：类型 ${res.object_types_upserted} · 实体 ${res.entities_upserted}（合并 ${res.entities_merged}）· 关系 ${res.links_upserted} · 规则 ${res.rules_upserted} · 约束 ${res.constraints_upserted} · 业务域 ${domainText}`,
      `LinkML imported (Rev #${res.ontology_revision}): ${res.object_types_upserted} types, ${res.entities_upserted} entities (${res.entities_merged} merged), ${res.links_upserted} links, ${res.rules_upserted} rules, ${res.constraints_upserted} constraints.`,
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

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) return;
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
  },
);
</script>

<template>
  <FluentDrawer
    :drawer-id="drawerId"
    :open="open"
    size="lg"
    :title="pick('导入 LinkML 结果', 'Import LinkML Package')"
    :subtitle="
      pick(
        '上传或粘贴 LinkML Schema / 单文件复合包，或搭配成对 Data YAML（Data 可留空），幂等合入本体库。',
        'Upload or paste LinkML Schema / bundle YAML, optionally paired with Data YAML, to merge idempotently into the ontology.',
      )
    "
    @update:open="emit('update:open', $event)"
  >
    <form
      :id="formId"
      class="f-form-stack f-linkml-drawer"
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
          inputmode="url"
          enterkeyhint="done"
          class="f-input"
          placeholder="https://x.com/..."
        />
      </label>

      <div class="f-yaml-block">
        <div class="f-yaml-head">
          <span class="f-label">
            1. {{ pick("元模型 Schema / 单文件复合包", "LinkML Schema / Bundle") }} (<code>.schema.linkml.yaml</code>)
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
          :placeholder="pick('粘贴或上传 <doc_id>.schema.linkml.yaml 或单文件 LinkML YAML...', 'Paste or load <doc_id>.schema.linkml.yaml or standalone LinkML YAML...')"
          required
        />
      </div>

      <div class="f-yaml-block">
        <div class="f-yaml-head">
          <span class="f-label">
            2. {{ pick("结构化实例数据（可选）", "Structured Instance Data (optional)") }} (<code>.data.yaml</code>)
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
          rows="8"
          spellcheck="false"
          :placeholder="pick('可选：粘贴或上传成对 <doc_id>.data.yaml（纯 Schema 或复合包导入时可留空）...', 'Optional: paste or load paired <doc_id>.data.yaml (leave blank for schema-only or bundle YAML)...')"
        />
      </div>
    </form>

    <template #footer>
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
  </FluentDrawer>
</template>

<style scoped>
.f-linkml-drawer {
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
  font-size: var(--font-size-mono);
  line-height: 1.5;
  tab-size: 2;
}

@media (pointer: coarse), (max-width: 640px) {
  .f-file-trigger {
    min-height: 44px;
    padding: 8px 14px;
    font-size: var(--font-size-300);
  }
}

@media (max-width: 640px) {
  .f-meta-grid {
    grid-template-columns: 1fr;
  }
}
</style>
