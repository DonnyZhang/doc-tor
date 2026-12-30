<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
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
  (e: "saved", mode: "create-entity" | "edit-entity" | "create-link"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const uid = useId();
const formId = `f-ont-form-${uid}`;

const name = ref("");
const entityType = ref("Concept");
const summary = ref("");
const aliasesInput = ref("");

const sourceId = ref("");
const relationType = ref("RELATED_TO");
const targetId = ref("");
const linkStatus = ref("active");
const linkCondition = ref("");

const LINK_STATUS_OPTIONS = [
  "active",
  "required",
  "conditional",
  "prohibited",
  "planned",
  "inactive",
] as const;

const typeOptions = computed(() => {
  const names = props.types.map((t) => t.name);
  if (entityType.value && !names.includes(entityType.value)) {
    return [entityType.value, ...names];
  }
  return names.length ? names : ["Concept"];
});

watch(
  () => [props.open, props.mode, props.entity] as const,
  ([isOpen, mode, ent]) => {
    if (!isOpen) return;
    if (mode === "edit-entity" && ent) {
      name.value = ent.name;
      entityType.value = ent.entity_type || "Concept";
      summary.value = ent.summary ?? "";
      aliasesInput.value = (ent.aliases ?? []).join(", ");
    } else if (mode === "create-entity") {
      name.value = "";
      entityType.value = props.types[0]?.name ?? "Concept";
      summary.value = "";
      aliasesInput.value = "";
    } else if (mode === "create-link") {
      const hasSelected = ent && props.entities.some((e) => e.id === ent.id);
      sourceId.value = hasSelected ? ent.id : (props.entities[0]?.id ?? "");
      targetId.value = props.entities.find((e) => e.id !== sourceId.value)?.id ?? "";
      relationType.value = "RELATED_TO";
      linkStatus.value = "active";
      linkCondition.value = "";
    }
  },
);

const submitAction = useAsyncAction(async () => {
  if (props.mode === "create-entity") {
    const cleanName = name.value.trim();
    if (!cleanName) {
      toast.warning(pick("实体名称不能为空", "Entity name must not be blank."));
      return;
    }
    const created = await ontologyApi.createEntity({
      name: cleanName,
      entity_type: entityType.value || "Concept",
      summary: summary.value.trim(),
      aliases: parseTagsCsv(aliasesInput.value),
    });
    toast.success(pick(`已创建实体「${created.name}」`, `Created '${created.name}'`));
  } else if (props.mode === "edit-entity" && props.entity) {
    const cleanName = name.value.trim();
    if (!cleanName) {
      toast.warning(pick("实体名称不能为空", "Entity name must not be blank."));
      return;
    }
    await ontologyApi.updateEntity(props.entity.id, {
      name: cleanName,
      entity_type: entityType.value || props.entity.entity_type,
      summary: summary.value.trim(),
      aliases: parseTagsCsv(aliasesInput.value),
    });
    toast.success(pick("已更新实体", "Entity updated."));
  } else if (props.mode === "create-link") {
    const cleanRel = relationType.value.trim().toUpperCase();
    if (!sourceId.value || !targetId.value) {
      toast.warning(pick("请选择源实体与目标实体", "Select both source and target entities."));
      return;
    }
    if (sourceId.value === targetId.value) {
      toast.warning(
        pick("源实体与目标实体不能相同（禁止自环关系）", "Source and target entities must be different (no self-loops)."),
      );
      return;
    }
    if (!cleanRel) {
      toast.warning(pick("关系类型不能为空", "Relation type must not be blank."));
      return;
    }
    await ontologyApi.createLink({
      source_entity_id: sourceId.value,
      relation_type: cleanRel,
      target_entity_id: targetId.value,
      status: linkStatus.value || "active",
      condition: linkCondition.value.trim(),
    });
    toast.success(pick("已创建关系 Link", "Relation link created."));
  }
  emit("update:open", false);
  emit("saved", props.mode);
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
    <form :id="formId" class="f-form-stack" @submit.prevent="submitAction.run()">
      <template v-if="mode === 'create-link'">
        <div class="f-field">
          <label :for="`${uid}-src`" class="f-label">{{ pick("源实体", "Source Entity") }}</label>
          <select :id="`${uid}-src`" v-model="sourceId" name="source_entity_id" class="f-select" required>
            <option v-for="e in entities" :key="e.id" :value="e.id">
              {{ e.name }} ({{ e.entity_type }})
            </option>
          </select>
        </div>
        <div class="f-field">
          <label :for="`${uid}-rel`" class="f-label">{{ pick("关系类型", "Relation Type") }}</label>
          <input
            :id="`${uid}-rel`"
            v-model="relationType"
            name="relation_type"
            class="f-input"
            autocorrect="off"
            autocapitalize="characters"
            spellcheck="false"
            placeholder="GOVERNED_BY / SUBSIDIARY_OF"
            required
          />
        </div>
        <div class="f-field">
          <label :for="`${uid}-tgt`" class="f-label">{{ pick("目标实体", "Target Entity") }}</label>
          <select :id="`${uid}-tgt`" v-model="targetId" name="target_entity_id" class="f-select" required>
            <option v-for="e in entities" :key="e.id" :value="e.id">
              {{ e.name }} ({{ e.entity_type }})
            </option>
          </select>
        </div>
        <div class="f-field">
          <label :for="`${uid}-status`" class="f-label">{{ pick("生命周期状态", "Link Status") }}</label>
          <select :id="`${uid}-status`" v-model="linkStatus" name="status" class="f-select">
            <option v-for="st in LINK_STATUS_OPTIONS" :key="st" :value="st">{{ st }}</option>
          </select>
        </div>
        <div class="f-field">
          <label :for="`${uid}-cond`" class="f-label">{{ pick("前置条件（可选）", "Condition (optional)") }}</label>
          <input
            :id="`${uid}-cond`"
            v-model="linkCondition"
            name="condition"
            class="f-input"
            :placeholder="pick('如：当延迟 > 200ms 时生效', 'e.g. when latency > 200ms')"
          />
        </div>
      </template>

      <template v-else>
        <div class="f-field">
          <label :for="`${uid}-name`" class="f-label">{{ pick("名称", "Name") }}</label>
          <input :id="`${uid}-name`" v-model="name" name="name" class="f-input" required />
        </div>
        <div class="f-field">
          <label :for="`${uid}-type`" class="f-label">{{ pick("本体类型", "Ontology Type") }}</label>
          <select :id="`${uid}-type`" v-model="entityType" name="entity_type" class="f-select">
            <option v-for="ty in typeOptions" :key="ty" :value="ty">{{ ty }}</option>
          </select>
        </div>
        <div class="f-field">
          <label :for="`${uid}-aliases`" class="f-label">{{ pick("别名（逗号分隔）", "Aliases") }}</label>
          <input :id="`${uid}-aliases`" v-model="aliasesInput" name="aliases" class="f-input" />
        </div>
        <div class="f-field">
          <label :for="`${uid}-summary`" class="f-label">{{ pick("摘要说明", "Summary") }}</label>
          <textarea :id="`${uid}-summary`" v-model="summary" name="summary" class="f-textarea" rows="4" />
        </div>
      </template>
    </form>

    <template #footer>
      <FluentButton type="button" @click="emit('update:open', false)">{{ pick("取消", "Cancel") }}</FluentButton>
      <FluentButton
        type="submit"
        :form="formId"
        appearance="primary"
        :loading="submitAction.loading.value"
      >
        {{ pick("保存", "Save") }}
      </FluentButton>
    </template>
  </FluentDrawer>
</template>
