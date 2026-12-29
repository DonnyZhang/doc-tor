<script setup lang="ts">
import { ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { EntityInstance, OntologyType } from "@/types/api";
import { parseTagsCsv } from "@/utils/format";

const props = defineProps<{
  open: boolean;
  mode: "create-entity" | "edit-entity" | "create-link";
  entity?: EntityInstance | null;
  entities: readonly EntityInstance[];
  types: readonly OntologyType[];
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "saved"): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const name = ref("");
const entityType = ref("Concept");
const summary = ref("");
const aliasesInput = ref("");

const sourceId = ref("");
const relationType = ref("RELATED_TO");
const targetId = ref("");

watch(
  () => [props.open, props.mode, props.entity] as const,
  ([isOpen, mode, ent]) => {
    if (!isOpen) return;
    if (mode === "edit-entity" && ent) {
      name.value = ent.name;
      entityType.value = ent.entity_type;
      summary.value = ent.summary ?? "";
      aliasesInput.value = (ent.aliases ?? []).join(", ");
    } else if (mode === "create-entity") {
      name.value = "";
      entityType.value = props.types[0]?.name ?? "Concept";
      summary.value = "";
      aliasesInput.value = "";
    } else if (mode === "create-link") {
      sourceId.value = ent?.id ?? props.entities[0]?.id ?? "";
      targetId.value = props.entities.find((e) => e.id !== sourceId.value)?.id ?? "";
      relationType.value = "RELATED_TO";
    }
  },
);

const submitAction = useAsyncAction(async () => {
  if (props.mode === "create-entity") {
    const created = await ontologyApi.createEntity({
      name: name.value.trim(),
      entity_type: entityType.value,
      summary: summary.value.trim(),
      aliases: parseTagsCsv(aliasesInput.value),
    });
    toast.success(pick(`已创建实体「${created.name}」`, `Created '${created.name}'`));
  } else if (props.mode === "edit-entity" && props.entity) {
    await ontologyApi.updateEntity(props.entity.id, {
      name: name.value.trim(),
      entity_type: entityType.value,
      summary: summary.value.trim(),
      aliases: parseTagsCsv(aliasesInput.value),
    });
    toast.success(pick("已更新实体", "Entity updated."));
  } else if (props.mode === "create-link") {
    await ontologyApi.createLink({
      source_entity_id: sourceId.value,
      relation_type: relationType.value.trim().toUpperCase(),
      target_entity_id: targetId.value,
    });
    toast.success(pick("已创建关系 Link", "Relation link created."));
  }
  emit("update:open", false);
  emit("saved");
});
</script>

<template>
  <FluentDrawer
    :open="open"
    size="sm"
    :title="
      mode === 'create-link'
        ? pick('新建实体关系', 'New Relation Link')
        : mode === 'edit-entity'
          ? pick('编辑实体', 'Edit Entity')
          : pick('新建实体', 'New Entity')
    "
    @update:open="emit('update:open', $event)"
  >
    <form id="f-ont-form" class="f-form-stack" @submit.prevent="submitAction.run()">
      <template v-if="mode === 'create-link'">
        <label class="f-field">
          <span class="f-label">{{ pick("源实体", "Source Entity") }}</span>
          <select v-model="sourceId" class="f-select" required>
            <option v-for="e in entities" :key="e.id" :value="e.id">
              {{ e.name }} ({{ e.entity_type }})
            </option>
          </select>
        </label>
        <label class="f-field">
          <span class="f-label">{{ pick("关系类型", "Relation Type") }}</span>
          <input v-model="relationType" class="f-input" placeholder="GOVERNED_BY / SUBSIDIARY_OF" required />
        </label>
        <label class="f-field">
          <span class="f-label">{{ pick("目标实体", "Target Entity") }}</span>
          <select v-model="targetId" class="f-select" required>
            <option v-for="e in entities" :key="e.id" :value="e.id">
              {{ e.name }} ({{ e.entity_type }})
            </option>
          </select>
        </label>
      </template>

      <template v-else>
        <label class="f-field">
          <span class="f-label">{{ pick("名称", "Name") }}</span>
          <input v-model="name" class="f-input" required />
        </label>
        <label class="f-field">
          <span class="f-label">{{ pick("本体类型", "Ontology Type") }}</span>
          <select v-model="entityType" class="f-select">
            <option v-for="ty in types" :key="ty.name" :value="ty.name">{{ ty.name }}</option>
            <option v-if="!types.length" value="Concept">Concept</option>
          </select>
        </label>
        <label class="f-field">
          <span class="f-label">{{ pick("别名（逗号分隔）", "Aliases") }}</span>
          <input v-model="aliasesInput" class="f-input" />
        </label>
        <label class="f-field">
          <span class="f-label">{{ pick("摘要说明", "Summary") }}</span>
          <textarea v-model="summary" class="f-textarea" rows="4" />
        </label>
      </template>
    </form>

    <template #footer>
      <FluentButton @click="emit('update:open', false)">{{ pick("取消", "Cancel") }}</FluentButton>
      <FluentButton
        type="submit"
        form="f-ont-form"
        appearance="primary"
        :loading="submitAction.loading.value"
      >
        {{ pick("保存", "Save") }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>
