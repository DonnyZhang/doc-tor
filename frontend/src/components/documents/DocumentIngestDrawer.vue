<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { documentsApi } from "@/api/modules/documents";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { parseTagsCsv } from "@/utils/format";

const props = defineProps<{
  open: boolean;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "ingested"): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const uid = useId();
const drawerId = `ingest-dialog-${uid}`;
const formId = `f-ingest-form-${uid}`;
const fileInputRef = ref<HTMLInputElement | null>(null);

const mode = ref("file");
const selectedFile = ref<File | null>(null);
const url = ref("");
const title = ref("");
const text = ref("");
const tagsInput = ref("");

const tabs = computed<PivotTab[]>(() => [
  { id: "file", label: pick("上传文件", "Upload File") },
  { id: "url", label: pick("网页 URL", "Web URL") },
  { id: "text", label: pick("文本内容", "Paste Text") },
]);

function clearFileInput() {
  selectedFile.value = null;
  if (fileInputRef.value) {
    fileInputRef.value.value = "";
  }
}

function resetForm() {
  clearFileInput();
  url.value = "";
  title.value = "";
  text.value = "";
  tagsInput.value = "";
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  selectedFile.value = input.files?.[0] ?? null;
}

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen && !submitAction.loading.value) {
      clearFileInput();
    }
  },
);

const submitAction = useAsyncAction(async () => {
  const tags = parseTagsCsv(tagsInput.value);
  if (mode.value === "file") {
    if (!selectedFile.value) {
      toast.warning(pick("请先选择要上传的文件", "Please choose a file first."));
      return;
    }
    await documentsApi.uploadFile(selectedFile.value, tags);
  } else if (mode.value === "url") {
    if (!url.value.trim()) {
      toast.warning(pick("请输入有效的网页地址", "Please enter a valid URL."));
      return;
    }
    await documentsApi.ingestUrl({
      url: url.value.trim(),
      title: title.value.trim() || undefined,
      tags,
    });
  } else {
    if (!title.value.trim() || !text.value.trim()) {
      toast.warning(pick("请填写标题和正文内容", "Title and content are required."));
      return;
    }
    await documentsApi.ingestText({
      title: title.value.trim(),
      content: text.value,
      tags,
    });
  }
  toast.success(pick("文档已成功摄取并完成剖析", "Document ingested successfully."));
  resetForm();
  emit("update:open", false);
  emit("ingested");
});
</script>

<template>
  <FluentDrawer
    :drawer-id="drawerId"
    :open="open"
    size="sm"
    :title="pick('添加文档', 'Add Document')"
    @update:open="emit('update:open', $event)"
  >
    <div class="f-form-stack">
      <FluentPivot v-model="mode" :tabs="tabs" :aria-label="pick('导入方式', 'Ingest mode')" />

      <form :id="formId" class="f-form-stack" @submit.prevent="submitAction.run()">
        <label v-if="mode === 'file'" class="f-field">
          <span class="f-label">{{ pick("选择文件", "File") }}</span>
          <input ref="fileInputRef" name="file" type="file" class="f-input" @change="onFileChange" />
        </label>

        <template v-else-if="mode === 'url'">
          <label class="f-field">
            <span class="f-label">URL</span>
            <input
              v-model="url"
              name="url"
              type="url"
              class="f-input"
              placeholder="https://example.com/report.pdf"
              required
            />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("自定义标题（可选）", "Title (optional)") }}</span>
            <input v-model="title" name="title" type="text" class="f-input" />
          </label>
        </template>

        <template v-else>
          <label class="f-field">
            <span class="f-label">{{ pick("文档标题", "Title") }}</span>
            <input v-model="title" name="title" type="text" class="f-input" required />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("Markdown / 正文", "Content") }}</span>
            <textarea v-model="text" name="content" class="f-textarea" rows="8" required />
          </label>
        </template>

        <label class="f-field">
          <span class="f-label">{{ pick("标签（逗号分隔，可选）", "Tags (comma-separated)") }}</span>
          <input v-model="tagsInput" name="tags" type="text" class="f-input" placeholder="finance, hsbc, 2026" />
        </label>
      </form>
    </div>

    <template #footer>
      <FluentButton @click="emit('update:open', false)">{{ pick("取消", "Cancel") }}</FluentButton>
      <FluentButton
        type="submit"
        :form="formId"
        appearance="primary"
        :loading="submitAction.loading.value"
      >
        {{ pick("开始摄取", "Ingest") }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>
