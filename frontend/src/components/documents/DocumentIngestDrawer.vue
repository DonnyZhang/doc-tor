<script setup lang="ts">
import { computed, ref } from "vue";
import { documentsApi } from "@/api/modules/documents";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { parseTagsCsv } from "@/utils/format";

defineProps<{
  open: boolean;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "ingested"): void;
}>();

const { pick } = useI18n();
const toast = useToast();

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

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  selectedFile.value = input.files?.[0] ?? null;
}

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
  selectedFile.value = null;
  url.value = "";
  title.value = "";
  text.value = "";
  tagsInput.value = "";
  emit("update:open", false);
  emit("ingested");
});
</script>

<template>
  <FluentDrawer
    drawer-id="ingest-dialog"
    :open="open"
    size="sm"
    :title="pick('添加文档', 'Add Document')"
    :subtitle="pick('支持 PDF、Markdown、Office 文档、网页 URL 或纯文本', 'Upload PDF, Markdown, Office files, URLs, or text')"
    @update:open="emit('update:open', $event)"
  >
    <div class="f-form-stack">
      <FluentPivot v-model="mode" :tabs="tabs" :aria-label="pick('导入方式', 'Ingest mode')" />

      <form id="f-ingest-form" class="f-form-stack" @submit.prevent="submitAction.run()">
        <label v-if="mode === 'file'" class="f-field">
          <span class="f-label">{{ pick("选择文件", "File") }}</span>
          <input type="file" class="f-input" @change="onFileChange" />
        </label>

        <template v-else-if="mode === 'url'">
          <label class="f-field">
            <span class="f-label">URL</span>
            <input
              v-model="url"
              type="url"
              class="f-input"
              placeholder="https://example.com/report.pdf"
              required
            />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("自定义标题（可选）", "Title (optional)") }}</span>
            <input v-model="title" type="text" class="f-input" />
          </label>
        </template>

        <template v-else>
          <label class="f-field">
            <span class="f-label">{{ pick("文档标题", "Title") }}</span>
            <input v-model="title" type="text" class="f-input" required />
          </label>
          <label class="f-field">
            <span class="f-label">{{ pick("Markdown / 正文", "Content") }}</span>
            <textarea v-model="text" class="f-textarea" rows="8" required />
          </label>
        </template>

        <label class="f-field">
          <span class="f-label">{{ pick("标签（逗号分隔，可选）", "Tags (comma-separated)") }}</span>
          <input v-model="tagsInput" type="text" class="f-input" placeholder="finance, hsbc, 2026" />
        </label>
      </form>
    </div>

    <template #footer>
      <FluentButton @click="emit('update:open', false)">{{ pick("取消", "Cancel") }}</FluentButton>
      <FluentButton
        type="submit"
        form="f-ingest-form"
        appearance="primary"
        :loading="submitAction.loading.value"
      >
        {{ pick("开始摄取", "Ingest") }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>
