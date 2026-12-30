<script setup lang="ts">
import { ref, useId, watch } from "vue";
import { documentsApi } from "@/api/modules/documents";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { DocumentItem } from "@/types/api";
import { getDocTags, parseTagsCsv } from "@/utils/format";

const props = defineProps<{
  open: boolean;
  document: DocumentItem | null;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "saved"): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const uid = useId();
const drawerId = `edit-doc-dialog-${uid}`;
const formId = `f-edit-doc-form-${uid}`;

const title = ref("");
const tagsInput = ref("");

watch(
  () => [props.open, props.document] as const,
  ([isOpen, doc]) => {
    if (isOpen && doc) {
      title.value = doc.title;
      tagsInput.value = getDocTags(doc).join(", ");
    }
  },
  { immediate: true },
);

const saveAction = useAsyncAction(async () => {
  if (!props.document) return;
  await documentsApi.update(props.document.id, {
    title: title.value.trim() || props.document.title,
    tags: parseTagsCsv(tagsInput.value),
  });
  toast.success(pick("已更新文档信息", "Document updated."));
  emit("update:open", false);
  emit("saved");
});
</script>

<template>
  <FluentDrawer
    :drawer-id="drawerId"
    :open="open"
    size="sm"
    :title="pick('编辑文档', 'Edit Document')"
    @update:open="emit('update:open', $event)"
  >
    <form :id="formId" class="f-form-stack" @submit.prevent="saveAction.run()">
      <label class="f-field">
        <span class="f-label">{{ pick("文档标题", "Title") }}</span>
        <input v-model="title" name="title" type="text" class="f-input" required />
      </label>
      <label class="f-field">
        <span class="f-label">{{ pick("标签（逗号分隔）", "Tags (comma-separated)") }}</span>
        <input v-model="tagsInput" name="tags" type="text" class="f-input" />
      </label>
    </form>

    <template #footer>
      <FluentButton @click="emit('update:open', false)">{{ pick("取消", "Cancel") }}</FluentButton>
      <FluentButton
        type="submit"
        :form="formId"
        appearance="primary"
        :loading="saveAction.loading.value"
      >
        {{ pick("保存更改", "Save") }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>
