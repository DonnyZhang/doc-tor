<script setup lang="ts">
import { computed, onMounted, ref, useId } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import { systemApi } from "@/api/modules/system";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type { BusinessDomainRecord } from "@/types/api";
import { parseTagsCsv } from "@/utils/format";

const props = defineProps<{
  domains: BusinessDomainRecord[];
  activeDomain: string;
}>();

const emit = defineEmits<{
  (e: "select-domain", apiName: string): void;
  (e: "export-domain-linkml", domain: BusinessDomainRecord): void;
  (e: "refresh"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const uid = useId();

const searchQuery = ref("");
const lockingDomain = ref("");
const rebuildUseLlm = ref(false);
const rebuildReextract = ref(false);
const llmAvailable = ref<boolean | null>(null);
const llmLabel = ref("");

onMounted(async () => {
  try {
    const doc = await systemApi.getDoctor(false);
    const provider = String(doc.providers?.llm_provider ?? "");
    const model = String(doc.providers?.llm_model ?? "");
    const available = Boolean(provider) && !provider.includes("Heuristic");
    llmAvailable.value = available;
    llmLabel.value = available ? (model || provider) : "";
    if (available) {
      rebuildUseLlm.value = true;
    }
  } catch {
    llmAvailable.value = null;
  }
});

/* ---------- Edit / Rename Domain Drawer ---------- */
const editDrawerOpen = ref(false);
const editingApiName = ref("");
const editDisplayName = ref("");
const editDescription = ref("");
const editKeywords = ref("");

function openEditDomain(dom: BusinessDomainRecord) {
  editingApiName.value = dom.api_name;
  editDisplayName.value = dom.display_name;
  editDescription.value = dom.description ?? "";
  editKeywords.value = (dom.keywords ?? []).join(", ");
  editDrawerOpen.value = true;
}

const saveDomainAction = useAsyncAction(async () => {
  const cleanDisplay = editDisplayName.value.trim();
  if (!cleanDisplay) {
    toast.warning(pick("显示名称不能为空", "Display name must not be blank."));
    return;
  }
  await ontologyApi.updateDomain(editingApiName.value, {
    display_name: cleanDisplay,
    description: editDescription.value.trim(),
    keywords: parseTagsCsv(editKeywords.value),
  });
  toast.success(pick(`已更新业务域「${cleanDisplay}」`, `Updated domain '${cleanDisplay}'.`));
  editDrawerOpen.value = false;
  emit("refresh");
});

/* ---------- Merge Domains Drawer ---------- */
const mergeDrawerOpen = ref(false);
const mergeSource = ref("");
const mergeTarget = ref("");

function openMergeDrawer(sourceDom?: BusinessDomainRecord) {
  const src = sourceDom?.api_name ?? props.domains[0]?.api_name ?? "";
  mergeSource.value = src;
  mergeTarget.value = props.domains.find((d) => d.api_name !== src)?.api_name ?? "";
  mergeDrawerOpen.value = true;
}

function swapMergeDirection() {
  const prevSrc = mergeSource.value;
  mergeSource.value = mergeTarget.value;
  mergeTarget.value = prevSrc;
}

const mergeDomainAction = useAsyncAction(async () => {
  if (!mergeSource.value || !mergeTarget.value) {
    toast.warning(pick("请选择源业务域和目标业务域", "Select both source and target domains."));
    return;
  }
  if (mergeSource.value === mergeTarget.value) {
    toast.warning(pick("源业务域与目标业务域不能相同", "Source and target domains must be different."));
    return;
  }
  const ok = window.confirm(
    pick(
      `确认将业务域「${mergeSource.value}」合并入「${mergeTarget.value}」？原业务域将被移除。`,
      `Merge domain '${mergeSource.value}' into '${mergeTarget.value}'? The source domain will be removed.`,
    ),
  );
  if (!ok) return;

  const mergedSource = mergeSource.value;
  await ontologyApi.mergeDomains(mergedSource, mergeTarget.value);
  toast.success(
    pick(
      `已合并业务域「${mergedSource}」→「${mergeTarget.value}」`,
      `Merged '${mergedSource}' into '${mergeTarget.value}'.`,
    ),
  );
  mergeDrawerOpen.value = false;
  if (props.activeDomain === mergedSource) {
    emit("select-domain", "");
  }
  emit("refresh");
});

/* ---------- Re-cluster / Rebuild Domains ---------- */
const rebuildAction = useAsyncAction(async () => {
  const res = await ontologyApi.rebuildDynamic(rebuildUseLlm.value, rebuildReextract.value);
  if (rebuildUseLlm.value && res.llm_available === false) {
    toast.warning(
      pick(
        `未配置外部 LLM，已回退离线启发式重建（Rev #${res.ontology_revision}：${res.domains} 业务域 / ${res.object_types} 对象类）`,
        `No external LLM configured; rebuilt with heuristic fallback (Rev #${res.ontology_revision}).`,
      ),
    );
  } else if (res.llm_error) {
    toast.warning(
      pick(
        `LLM 归纳出现异常（${res.llm_error}），已部分回退启发式重建（Rev #${res.ontology_revision}）`,
        `LLM classification issue (${res.llm_error}); completed Rev #${res.ontology_revision}.`,
      ),
    );
  } else {
    const modeLabel = res.llm_used
      ? pick("LLM 语义分析", "LLM semantic analysis")
      : pick("启发式", "heuristic");
    toast.success(
      pick(
        `已通过${modeLabel}重建（Rev #${res.ontology_revision}：${res.domains} 业务域 / ${res.object_types} 对象类 / ${res.link_types} 关系类）`,
        `Rebuilt via ${modeLabel} to Rev #${res.ontology_revision} (${res.domains} domains, ${res.object_types} ObjectTypes).`,
      ),
    );
  }
  emit("refresh");
});

/* ---------- Per-Row Lock / Unlock ---------- */
const toggleLockAction = useAsyncAction(async (dom: BusinessDomainRecord) => {
  lockingDomain.value = dom.api_name;
  try {
    await ontologyApi.updateDomain(dom.api_name, { locked: !dom.locked });
    toast.success(
      dom.locked
        ? pick(`已解锁业务域「${dom.display_name}」`, `Unlocked domain '${dom.api_name}'.`)
        : pick(`已锁定业务域「${dom.display_name}」`, `Locked domain '${dom.api_name}'.`),
    );
    emit("refresh");
  } finally {
    lockingDomain.value = "";
  }
});

const filteredDomains = computed(() => {
  const q = searchQuery.value.trim().toLowerCase();
  if (!q) return props.domains;
  return props.domains.filter(
    (d) =>
      d.api_name.toLowerCase().includes(q) ||
      d.display_name.toLowerCase().includes(q) ||
      d.description.toLowerCase().includes(q) ||
      d.keywords.some((k) => k.toLowerCase().includes(q)),
  );
});

const columns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("业务域与演进版本", "Business Domain"), width: "minmax(210px, 1.7fr)" },
  { key: "schema", label: pick("动态元模型", "Dynamic Schema"), width: "minmax(150px, 1.1fr)" },
  { key: "counts", label: pick("文档 / 实体 / 边 / 规则", "Docs / Obj / Link / Rule"), width: "160px", nowrap: true },
  { key: "actions", label: pick("治理操作", "Governance"), width: "260px", align: "right", nowrap: true },
]);
</script>

<template>
  <div class="f-dom-panel">
    <div class="f-dom-toolbar">
      <search class="f-dom-search">
        <form class="f-filter-bar" @submit.prevent>
          <div class="f-field-inline">
            <label :for="`${uid}-search`" class="f-label">{{ pick("筛选业务域", "Filter domains") }}</label>
            <input
              :id="`${uid}-search`"
              v-model="searchQuery"
              name="domain_q"
              type="search"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('输入域名、关键词或描述...', 'Search domain name or keyword...')"
            />
          </div>
        </form>
      </search>

      <div class="f-gov-actions">
        <FluentBadge v-if="llmAvailable === true" tone="success">
          LLM: {{ llmLabel }}
        </FluentBadge>
        <FluentBadge v-else-if="llmAvailable === false" tone="warning">
          {{ pick("离线启发式（未配置 LLM）", "Offline heuristic (no LLM)") }}
        </FluentBadge>
        <label class="f-check-inline" :for="`${uid}-llm`">
          <input :id="`${uid}-llm`" v-model="rebuildUseLlm" type="checkbox" name="use_llm" />
          <span>{{ pick("LLM 语义聚类", "Use LLM") }}</span>
        </label>
        <label class="f-check-inline" :for="`${uid}-reextract`">
          <input :id="`${uid}-reextract`" v-model="rebuildReextract" type="checkbox" name="reextract" />
          <span>{{ pick("重新抽取实体", "Re-extract") }}</span>
        </label>
        <FluentButton
          type="button"
          size="sm"
          appearance="secondary"
          :loading="rebuildAction.loading.value"
          @click="rebuildAction.run()"
        >
          {{ pick("重新聚类 / 重建域", "Re-cluster Domains") }}
        </FluentButton>
        <FluentButton
          v-if="domains.length >= 2"
          type="button"
          size="sm"
          appearance="subtle"
          @click="openMergeDrawer()"
        >
          {{ pick("合并业务域", "Merge Domains") }}
        </FluentButton>
      </div>
    </div>

    <div class="f-filter-meta" role="status" aria-live="polite">
      <span>{{ filteredDomains.length }} {{ pick("个动态业务域", "business domains") }}</span>
      <FluentButton
        v-if="activeDomain"
        type="button"
        size="sm"
        appearance="subtle"
        @click="emit('select-domain', '')"
      >
        {{ pick("清除域限定", "Clear domain scope") }}: {{ activeDomain }}
      </FluentButton>
    </div>

    <FluentDataList
      :items="filteredDomains"
      :columns="columns"
      row-key="api_name"
      clickable
      @select="(d) => emit('select-domain', d.api_name === activeDomain ? '' : d.api_name)"
    >
      <template #cell-name="{ item }">
        <div class="f-dom-head">
          <span class="f-dom-title">{{ item.display_name }}</span>
          <FluentBadge :tone="item.api_name === activeDomain ? 'brand' : 'neutral'">
            {{ item.api_name }}
          </FluentBadge>
          <FluentBadge tone="neutral">v{{ item.version }}</FluentBadge>
          <FluentBadge v-if="item.locked" tone="warning">{{ pick("已锁定", "Locked") }}</FluentBadge>
        </div>
        <div class="f-dom-desc">{{ item.description || "-" }}</div>
        <div v-if="item.keywords?.length" class="f-kw-row">
          <span v-for="kw in item.keywords.slice(0, 5)" :key="kw" class="f-kw-tag">#{{ kw }}</span>
        </div>
      </template>

      <template #cell-schema="{ item }">
        <div class="f-chip-row">
          <FluentBadge v-for="ot in item.object_types.slice(0, 4)" :key="ot" tone="info">
            {{ ot }}
          </FluentBadge>
          <span v-if="item.object_types.length > 4" class="f-dom-desc">
            +{{ item.object_types.length - 4 }}
          </span>
        </div>
      </template>

      <template #cell-counts="{ item }">
        <span class="f-num">
          {{ item.document_count }} / {{ item.object_count }} / {{ item.link_count }} / {{ item.rule_count + item.constraint_count }}
        </span>
      </template>

      <template #cell-actions="{ item }">
        <div class="f-row-actions" @click.stop>
          <FluentButton
            type="button"
            size="sm"
            appearance="subtle"
            @click="openEditDomain(item)"
          >
            {{ pick("编辑", "Edit") }}
          </FluentButton>
          <FluentButton
            v-if="domains.length >= 2"
            type="button"
            size="sm"
            appearance="subtle"
            @click="openMergeDrawer(item)"
          >
            {{ pick("合并", "Merge") }}
          </FluentButton>
          <FluentButton
            type="button"
            size="sm"
            appearance="subtle"
            :loading="lockingDomain === item.api_name"
            :disabled="Boolean(lockingDomain) && lockingDomain !== item.api_name"
            @click="toggleLockAction.run(item)"
          >
            {{ item.locked ? pick("解锁", "Unlock") : pick("锁定", "Lock") }}
          </FluentButton>
          <FluentButton
            type="button"
            size="sm"
            appearance="subtle"
            @click="emit('export-domain-linkml', item)"
          >
            LinkML
          </FluentButton>
        </div>
      </template>

      <template #empty>
        <FluentEmptyState
          :title="pick('暂无动态业务域', 'No business domains yet')"
          :description="pick('上传或收录任意文档后，系统将自动发现并演进对应业务域与本体元模型。', 'Ingest any document to automatically discover and evolve business domains.')"
        />
      </template>
    </FluentDataList>

    <!-- Edit / Rename Domain Drawer -->
    <FluentDrawer
      v-model:open="editDrawerOpen"
      size="sm"
      :title="pick('编辑业务域', 'Edit Business Domain')"
      :subtitle="editingApiName"
    >
      <form :id="`${uid}-edit-form`" class="f-form-stack" @submit.prevent="saveDomainAction.run()">
        <div class="f-field">
          <label :for="`${uid}-edit-name`" class="f-label">{{ pick("显示名称", "Display Name") }}</label>
          <input :id="`${uid}-edit-name`" v-model="editDisplayName" name="display_name" class="f-input" required />
        </div>
        <div class="f-field">
          <label :for="`${uid}-edit-desc`" class="f-label">{{ pick("业务域描述", "Description") }}</label>
          <textarea :id="`${uid}-edit-desc`" v-model="editDescription" name="description" class="f-textarea" rows="3" />
        </div>
        <div class="f-field">
          <label :for="`${uid}-edit-kw`" class="f-label">{{ pick("关键词（逗号分隔）", "Keywords (comma-separated)") }}</label>
          <input
            :id="`${uid}-edit-kw`"
            v-model="editKeywords"
            name="keywords"
            class="f-input"
            :placeholder="pick('例如：支付, 风控, 清算', 'e.g. payments, risk, settlement')"
          />
        </div>
      </form>
      <template #footer>
        <FluentButton type="button" @click="editDrawerOpen = false">{{ pick("取消", "Cancel") }}</FluentButton>
        <FluentButton
          type="submit"
          :form="`${uid}-edit-form`"
          appearance="primary"
          :loading="saveDomainAction.loading.value"
        >
          {{ pick("保存", "Save") }}
        </FluentButton>
      </template>
    </FluentDrawer>

    <!-- Merge Domains Drawer -->
    <FluentDrawer
      v-model:open="mergeDrawerOpen"
      size="sm"
      :title="pick('合并业务域', 'Merge Business Domains')"
      :subtitle="pick('源业务域的文档与对象类将迁移至目标业务域', 'Documents and types migrate into the target domain')"
    >
      <form :id="`${uid}-merge-form`" class="f-form-stack" @submit.prevent="mergeDomainAction.run()">
        <div class="f-field">
          <label :for="`${uid}-merge-src`" class="f-label">{{ pick("源业务域（将被合并移除）", "Source Domain (to merge away)") }}</label>
          <select :id="`${uid}-merge-src`" v-model="mergeSource" name="source_domain" class="f-select" required>
            <option v-for="d in domains" :key="d.api_name" :value="d.api_name">
              {{ d.display_name }} ({{ d.api_name }})
            </option>
          </select>
        </div>

        <div class="f-swap-row">
          <FluentButton type="button" size="sm" appearance="subtle" @click="swapMergeDirection">
            ⇅ {{ pick("互换源与目标", "Swap Source ↔ Target") }}
          </FluentButton>
        </div>

        <div class="f-field">
          <label :for="`${uid}-merge-tgt`" class="f-label">{{ pick("目标业务域（保留）", "Target Domain (kept)") }}</label>
          <select :id="`${uid}-merge-tgt`" v-model="mergeTarget" name="target_domain" class="f-select" required>
            <option
              v-for="d in domains"
              :key="d.api_name"
              :value="d.api_name"
              :disabled="d.api_name === mergeSource"
            >
              {{ d.display_name }} ({{ d.api_name }})
            </option>
          </select>
        </div>
      </form>
      <template #footer>
        <FluentButton type="button" @click="mergeDrawerOpen = false">{{ pick("取消", "Cancel") }}</FluentButton>
        <FluentButton
          type="submit"
          :form="`${uid}-merge-form`"
          appearance="primary"
          :loading="mergeDomainAction.loading.value"
        >
          {{ pick("确认合并", "Merge") }}
        </FluentButton>
      </template>
    </FluentDrawer>
  </div>
</template>

<style scoped>
.f-dom-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-dom-toolbar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
}

.f-dom-search {
  flex: 1 1 260px;
  max-inline-size: 420px;
}

.f-filter-bar {
  display: flex;
  align-items: flex-end;
  gap: var(--space-m);
}

.f-field-inline {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1 1 240px;
}

.f-gov-actions {
  display: inline-flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-check-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
}

.f-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-filter-meta {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-dom-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-dom-title {
  font-weight: var(--font-weight-semibold);
}

.f-dom-desc {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  margin-top: 2px;
}

.f-kw-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 3px;
}

.f-kw-tag {
  font-size: var(--font-size-100);
  color: var(--color-neutral-foreground-3);
}

.f-chip-row {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.f-row-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.f-swap-row {
  display: flex;
  justify-content: center;
}

.f-num {
  font-variant-numeric: tabular-nums;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}
</style>
