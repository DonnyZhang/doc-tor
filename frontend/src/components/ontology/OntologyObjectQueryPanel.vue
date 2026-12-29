<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import type {
  BusinessDomainRecord,
  ObjectTypeView,
  OntologyObjectRecord,
  PagedOntologyResponse,
  WhereFilterNode,
} from "@/types/api";

const props = defineProps<{
  domains: BusinessDomainRecord[];
  objectTypes: ObjectTypeView[];
  activeDomain: string;
}>();

const emit = defineEmits<{
  (e: "inspect-object", obj: OntologyObjectRecord): void;
  (e: "search-around", obj: OntologyObjectRecord): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const domainFilter = ref(props.activeDomain);
const objectTypeFilter = ref("");
const keyword = ref("");
const periodFilter = ref("");
const semanticEnabled = ref(true);
const whereField = ref("");
const whereOp = ref("gte");
const whereValue = ref("");
const activePageToken = ref<string | null>(null);
const result = ref<PagedOntologyResponse<OntologyObjectRecord> | null>(null);

watch(
  () => props.activeDomain,
  (val) => {
    domainFilter.value = val;
    submitFreshQuery();
  },
);

const runQueryAction = useAsyncAction(async (pageToken: string | null = null) => {
  let where: WhereFilterNode | undefined;
  if (whereField.value.trim()) {
    const op = whereOp.value;
    const rawVal = whereValue.value.trim();
    where = {
      field: whereField.value.trim(),
      op,
      value:
        op === "exists"
          ? rawVal.toLowerCase() !== "false"
          : op === "in"
            ? rawVal.split(",").map((s) => s.trim()).filter(Boolean)
            : rawVal,
    };
  }
  const resp = await ontologyApi.queryObjects({
    domain: domainFilter.value || undefined,
    object_types: objectTypeFilter.value ? [objectTypeFilter.value] : undefined,
    query: keyword.value.trim() || undefined,
    semantic: semanticEnabled.value,
    period: periodFilter.value.trim() || undefined,
    where: where ?? null,
    include: ["facts"],
    aggregations: [{ name: "by_type", type: "count", group_by: "object_type" }],
    page_size: 50,
    page_token: pageToken || undefined,
  });
  result.value = resp;
  if (resp.snapshot_warning) {
    toast.warning(resp.snapshot_warning);
  }
});

function submitFreshQuery() {
  activePageToken.value = null;
  runQueryAction.run(null);
}

function goNextPage() {
  const nextTok = result.value?.next_page_token ?? null;
  if (!nextTok) return;
  activePageToken.value = nextTok;
  runQueryAction.run(nextTok);
}

function resetFirstPage() {
  activePageToken.value = null;
  runQueryAction.run(null);
}

function resetFilters() {
  domainFilter.value = props.activeDomain;
  objectTypeFilter.value = "";
  keyword.value = "";
  periodFilter.value = "";
  semanticEnabled.value = true;
  whereField.value = "";
  whereOp.value = "gte";
  whereValue.value = "";
  activePageToken.value = null;
  runQueryAction.run(null);
}

function toggleTypeBucket(typeKey: string) {
  objectTypeFilter.value = objectTypeFilter.value === typeKey ? "" : typeKey;
  submitFreshQuery();
}

const typeBuckets = computed(
  () => result.value?.aggregations?.by_type?.buckets ?? [],
);

const columns = computed<DataListColumn[]>(() => [
  { key: "name", label: pick("实体对象与摘要", "Object & Summary"), width: "minmax(210px, 1.7fr)" },
  { key: "type", label: pick("类型与业务域", "Type & Domains"), width: "minmax(150px, 1fr)" },
  { key: "props", label: pick("强类型属性预览", "Properties"), width: "minmax(190px, 1.4fr)" },
  { key: "actions", label: pick("穿透", "Action"), width: "92px", align: "right", nowrap: true },
]);

function previewProps(propsMap: Record<string, unknown>): Array<[string, string]> {
  return Object.entries(propsMap || {})
    .slice(0, 3)
    .map(([k, v]) => [k, String(v)]);
}

onMounted(() => {
  runQueryAction.run(null);
});
</script>

<template>
  <div class="f-obj-query">
    <search>
      <form class="f-query-form" @submit.prevent="submitFreshQuery">
        <div class="f-query-row">
          <div class="f-field">
            <label for="obj-domain-sel" class="f-label">{{ pick("业务域", "Domain") }}</label>
            <select id="obj-domain-sel" v-model="domainFilter" name="domain" class="f-select">
              <option value="">{{ pick("全部业务域", "All Domains") }}</option>
              <option v-for="d in domains" :key="d.api_name" :value="d.api_name">
                {{ d.display_name }} ({{ d.api_name }})
              </option>
            </select>
          </div>

          <div class="f-field">
            <label for="obj-type-sel" class="f-label">{{ pick("对象类型", "ObjectType") }}</label>
            <select id="obj-type-sel" v-model="objectTypeFilter" name="object_type" class="f-select">
              <option value="">{{ pick("全部类型", "All Types") }}</option>
              <option v-for="ot in objectTypes" :key="ot.name" :value="ot.name">
                {{ ot.name }} ({{ ot.instance_count }})
              </option>
            </select>
          </div>

          <div class="f-field f-field-period">
            <label for="obj-period-in" class="f-label">{{ pick("报告期", "Period") }}</label>
            <input
              id="obj-period-in"
              v-model="periodFilter"
              name="period"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              placeholder="2026-Q3"
            />
          </div>

          <div class="f-field f-field-grow">
            <label for="obj-keyword-in" class="f-label">{{ pick("全文检索", "Keyword") }}</label>
            <input
              id="obj-keyword-in"
              v-model="keyword"
              name="q"
              type="search"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('实体名称、别名、属性键值...', 'Name, alias, or property...')"
            />
          </div>
        </div>

        <div class="f-query-row">
          <div class="f-field">
            <label for="obj-where-field" class="f-label">{{ pick("属性过滤字段 (Where)", "Where Field") }}</label>
            <input
              id="obj-where-field"
              v-model="whereField"
              name="where_field"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('如 cet1_ratio / payment_latency', 'e.g. cet1_ratio / payment_latency')"
            />
          </div>

          <div class="f-field f-field-op">
            <label for="obj-where-op" class="f-label">{{ pick("运算符", "Op") }}</label>
            <select id="obj-where-op" v-model="whereOp" name="where_op" class="f-select">
              <option value="gte">&gt;=</option>
              <option value="lte">&lt;=</option>
              <option value="gt">&gt;</option>
              <option value="lt">&lt;</option>
              <option value="eq">=</option>
              <option value="neq">!=</option>
              <option value="contains">contains</option>
              <option value="in">in</option>
              <option value="exists">exists</option>
            </select>
          </div>

          <div class="f-field">
            <label for="obj-where-val" class="f-label">{{ pick("目标值（支持带单位）", "Value (unit-aware)") }}</label>
            <input
              id="obj-where-val"
              v-model="whereValue"
              name="where_value"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('如 15% 或 200ms', 'e.g. 15% or 200ms')"
            />
          </div>

          <label class="f-check-inline" for="obj-semantic-chk">
            <input id="obj-semantic-chk" v-model="semanticEnabled" type="checkbox" name="semantic" />
            <span>{{ pick("语义检索", "Semantic") }}</span>
          </label>

          <div class="f-query-btns">
            <FluentButton type="submit" appearance="primary" :loading="runQueryAction.loading.value">
              {{ pick("执行查询", "Query Objects") }}
            </FluentButton>
            <FluentButton type="button" appearance="subtle" @click="resetFilters">
              {{ pick("重置", "Reset") }}
            </FluentButton>
          </div>
        </div>
      </form>
    </search>

    <div class="f-agg-strip" role="status" aria-live="polite">
      <span class="f-agg-total">
        {{ pick("命中实体", "Matched") }}: <strong>{{ result?.total_count ?? 0 }}</strong>
      </span>
      <button
        v-for="b in typeBuckets"
        :key="b.key"
        type="button"
        class="f-agg-chip"
        :class="{ 'is-active': objectTypeFilter === b.key }"
        @click="toggleTypeBucket(b.key)"
      >
        {{ b.key }} · {{ b.count }}
      </button>

      <div v-if="result?.next_page_token || activePageToken" class="f-pager-btns">
        <FluentButton
          type="button"
          size="sm"
          appearance="subtle"
          :disabled="!activePageToken || runQueryAction.loading.value"
          @click="resetFirstPage"
        >
          {{ pick("重置首页", "First Page") }}
        </FluentButton>
        <FluentButton
          type="button"
          size="sm"
          appearance="secondary"
          :disabled="!result?.next_page_token || runQueryAction.loading.value"
          @click="goNextPage"
        >
          {{ pick("下一页", "Next Page") }}
        </FluentButton>
      </div>
    </div>

    <FluentDataList
      :items="result?.data ?? []"
      :columns="columns"
      clickable
      @select="(item) => emit('inspect-object', item)"
    >
      <template #cell-name="{ item }">
        <div class="f-obj-name">{{ item.name }}</div>
        <div class="f-obj-sub">{{ item.summary || item.rid }}</div>
      </template>

      <template #cell-type="{ item }">
        <div class="f-chip-row">
          <FluentBadge tone="brand">{{ item.object_type }}</FluentBadge>
          <FluentBadge v-for="d in item.domains.slice(0, 2)" :key="d" tone="neutral">{{ d }}</FluentBadge>
          <FluentBadge v-for="p in (item.periods || []).slice(-2)" :key="p" tone="info">{{ p }}</FluentBadge>
        </div>
      </template>

      <template #cell-props="{ item }">
        <div class="f-prop-list">
          <code v-for="[k, v] in previewProps(item.properties)" :key="k" class="f-prop-kv">
            {{ k }}={{ v }}
          </code>
          <span v-if="!Object.keys(item.properties || {}).length" class="f-obj-sub">-</span>
        </div>
      </template>

      <template #cell-actions="{ item }">
        <FluentButton
          type="button"
          size="sm"
          appearance="subtle"
          @click.stop="emit('search-around', item)"
        >
          {{ pick("跳查", "Around") }}
        </FluentButton>
      </template>

      <template #empty>
        <FluentEmptyState
          :title="pick('未命中实体对象', 'No matching objects')"
          :description="pick('调整业务域、对象类型、报告期或属性过滤条件后重新查询。', 'Adjust domain, type, period, or property filters to query again.')"
        />
      </template>
    </FluentDataList>
  </div>
</template>

<style scoped>
.f-obj-query {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-query-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}

.f-query-row {
  display: flex;
  align-items: flex-end;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-inline-size: 140px;
  flex: 1 1 160px;
}

.f-field-period {
  flex: 0 1 135px;
  min-inline-size: 120px;
}

.f-field-grow {
  flex: 2 1 220px;
}

.f-field-op {
  flex: 0 0 105px;
  min-inline-size: 96px;
}

.f-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-check-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-block-size: 32px;
  padding-inline: 4px;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
}

.f-query-btns,
.f-pager-btns {
  display: inline-flex;
  align-items: center;
  gap: var(--space-xs);
}

.f-pager-btns {
  margin-inline-start: auto;
}

.f-agg-strip {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-agg-total {
  margin-inline-end: 4px;
}

.f-agg-chip {
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-2);
  border-radius: var(--radius-circular);
  padding: 3px 10px;
  font-size: var(--font-size-200);
  font-family: inherit;
  cursor: pointer;
}

.f-agg-chip.is-active {
  border-color: var(--color-brand-background);
  color: var(--color-brand-foreground-1);
  background: var(--color-brand-background-2);
}

.f-obj-name {
  font-weight: var(--font-weight-semibold);
}

.f-obj-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-chip-row,
.f-prop-list {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.f-prop-kv {
  font-size: 12px;
  padding: 1px 6px;
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-3);
  color: var(--color-neutral-foreground-2);
}
</style>
