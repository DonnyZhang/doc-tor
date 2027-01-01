<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import OntologyPagerBar from "@/components/ontology/OntologyPagerBar.vue";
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
import { formatPropertyValue } from "@/utils/format";

const props = defineProps<{
  domains: BusinessDomainRecord[];
  objectTypes: ObjectTypeView[];
  activeDomain: string;
  refreshKey?: number;
}>();

const emit = defineEmits<{
  (e: "inspect-object", obj: OntologyObjectRecord): void;
  (e: "search-around", obj: OntologyObjectRecord): void;
  (e: "update:active-domain", apiName: string): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const PAGE_SIZE = 50;

const domainFilter = ref(props.activeDomain);
const objectTypeFilter = ref("");
const keyword = ref("");
const periodFilter = ref("");
const semanticEnabled = ref(true);
const whereField = ref("");
const whereOp = ref("gte");
const whereValue = ref("");

const currentPageToken = ref<string | null>(null);
const tokenHistory = ref<Array<string | null>>([]);
const result = ref<PagedOntologyResponse<OntologyObjectRecord> | null>(null);
const cachedTypeBuckets = ref<Array<{ key: string; count: number }>>([]);
const loadError = ref<string | null>(null);
const filtersExpanded = ref(
  typeof window === "undefined" || typeof window.matchMedia !== "function"
    ? true
    : !window.matchMedia("(max-width: 640px)").matches,
);
let querySeq = 0;

const activeSecondaryFilterCount = computed(() => {
  let count = 0;
  if (domainFilter.value) count += 1;
  if (objectTypeFilter.value) count += 1;
  if (periodFilter.value.trim()) count += 1;
  if (whereField.value.trim()) count += 1;
  return count;
});

function clearPagination() {
  currentPageToken.value = null;
  tokenHistory.value = [];
}

watch(whereOp, (op) => {
  if (op === "exists") {
    if (whereValue.value !== "true" && whereValue.value !== "false") {
      whereValue.value = "true";
    }
  } else if (whereValue.value === "true" || whereValue.value === "false") {
    whereValue.value = "";
  }
});

// Reset cursor whenever any filter value changes
watch(
  [
    domainFilter,
    objectTypeFilter,
    keyword,
    periodFilter,
    semanticEnabled,
    whereField,
    whereOp,
    whereValue,
  ],
  () => {
    clearPagination();
  },
);

watch(
  () => props.activeDomain,
  (val) => {
    if (val !== domainFilter.value) {
      domainFilter.value = val;
      cachedTypeBuckets.value = [];
      submitFreshQuery();
    }
  },
);

function onDomainChange() {
  cachedTypeBuckets.value = [];
  if (domainFilter.value !== props.activeDomain) {
    emit("update:active-domain", domainFilter.value);
  }
  submitFreshQuery();
}

function buildWhereFilter(): { ok: true; where: WhereFilterNode | null } | { ok: false } {
  const field = whereField.value.trim();
  if (!field) return { ok: true, where: null };

  const op = whereOp.value;
  const rawVal = whereValue.value.trim();
  if (op === "exists") {
    return {
      ok: true,
      where: { field, op, value: rawVal.toLowerCase() !== "false" },
    };
  }
  if (!rawVal) {
    toast.warning(
      pick("请填写 Where 目标值，或清空属性过滤字段", "Enter a Where value or clear the Where field."),
    );
    return { ok: false };
  }
  if (op === "in") {
    const items = rawVal
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!items.length) {
      toast.warning(pick("in 运算符至少需要一个非空值", "Provide at least one value for the 'in' operator."));
      return { ok: false };
    }
    return { ok: true, where: { field, op, value: items } };
  }
  return { ok: true, where: { field, op, value: rawVal } };
}

type PageTransition = "fresh" | "next" | "prev" | "refresh";

const runQueryAction = useAsyncAction(
  async (targetToken: string | null = null, transition: PageTransition = "fresh") => {
    const built = buildWhereFilter();
    if (!built.ok) return;

    const seq = ++querySeq;
    loadError.value = null;
    try {
      const resp = await ontologyApi.queryObjects({
        domain: domainFilter.value || undefined,
        object_types: objectTypeFilter.value ? [objectTypeFilter.value] : undefined,
        query: keyword.value.trim() || undefined,
        semantic: semanticEnabled.value,
        period: periodFilter.value.trim() || undefined,
        where: built.where,
        include: ["facts"],
        aggregations: [{ name: "by_type", type: "count", group_by: "object_type" }],
        page_size: PAGE_SIZE,
        page_token: targetToken || undefined,
      });

      if (seq !== querySeq) return;
      result.value = resp;

      // Update pagination history ONLY after the request succeeds
      if (transition === "fresh") {
        tokenHistory.value = [];
        currentPageToken.value = null;
      } else if (transition === "next") {
        tokenHistory.value = [...tokenHistory.value, currentPageToken.value];
        currentPageToken.value = targetToken;
      } else if (transition === "prev") {
        tokenHistory.value = tokenHistory.value.slice(0, -1);
        currentPageToken.value = targetToken;
      }

      const incomingBuckets = resp.aggregations?.by_type?.buckets ?? [];
      if (!objectTypeFilter.value || incomingBuckets.length > 1) {
        cachedTypeBuckets.value = incomingBuckets.map((b) => ({ key: b.key, count: b.count }));
      } else if (cachedTypeBuckets.value.length === 0) {
        cachedTypeBuckets.value = incomingBuckets.map((b) => ({ key: b.key, count: b.count }));
      }

      if (resp.snapshot_warning) {
        toast.warning(resp.snapshot_warning);
      }
    } catch (err) {
      if (seq === querySeq) {
        loadError.value = err instanceof Error ? err.message : String(err);
      }
      throw err;
    }
  },
);

function submitFreshQuery() {
  clearPagination();
  runQueryAction.run(null, "fresh");
}

function goNextPage() {
  const nextTok = result.value?.next_page_token ?? null;
  if (!nextTok) return;
  runQueryAction.run(nextTok, "next");
}

function goPrevPage() {
  if (!tokenHistory.value.length) return;
  const prevTok = tokenHistory.value[tokenHistory.value.length - 1] ?? null;
  runQueryAction.run(prevTok, "prev");
}

function resetFirstPage() {
  submitFreshQuery();
}

function resetFilters() {
  const hadDomain = Boolean(props.activeDomain || domainFilter.value);
  domainFilter.value = "";
  objectTypeFilter.value = "";
  keyword.value = "";
  periodFilter.value = "";
  semanticEnabled.value = true;
  whereField.value = "";
  whereOp.value = "gte";
  whereValue.value = "";
  cachedTypeBuckets.value = [];
  clearPagination();
  if (hadDomain) {
    emit("update:active-domain", "");
  }
  runQueryAction.run(null, "fresh");
}

function toggleTypeBucket(typeKey: string) {
  objectTypeFilter.value = objectTypeFilter.value === typeKey ? "" : typeKey;
  submitFreshQuery();
}

const typeBuckets = computed(() =>
  cachedTypeBuckets.value.length
    ? cachedTypeBuckets.value
    : (result.value?.aggregations?.by_type?.buckets ?? []),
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
    .map(([k, v]) => [k, formatPropertyValue(v)]);
}

watch(
  () => props.refreshKey,
  (val, oldVal) => {
    if (val && val !== oldVal) {
      runQueryAction.run(currentPageToken.value, "refresh");
    }
  },
);

onMounted(() => {
  runQueryAction.run(null, "fresh");
});
</script>

<template>
  <div class="f-obj-query">
    <search>
      <form class="f-query-form" @submit.prevent="submitFreshQuery">
        <div class="f-query-row f-query-primary-row">
          <div class="f-field f-field-grow">
            <label for="obj-keyword-in" class="f-label">{{ pick("全文检索", "Keyword") }}</label>
            <input
              id="obj-keyword-in"
              v-model="keyword"
              name="q"
              type="search"
              enterkeyhint="search"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('实体名称、别名、属性键值...', 'Name, alias, or property...')"
            />
          </div>

          <div class="f-query-btns">
            <FluentButton type="submit" appearance="primary" :loading="runQueryAction.loading.value">
              {{ pick("执行查询", "Query Objects") }}
            </FluentButton>
            <FluentButton type="button" appearance="subtle" @click="resetFilters">
              {{ pick("重置", "Reset") }}
            </FluentButton>
          </div>
        </div>

        <details
          class="f-adv-filters"
          :open="filtersExpanded"
          @toggle="filtersExpanded = ($event.target as HTMLDetailsElement).open"
        >
          <summary class="f-adv-summary">
            <span>{{ pick("高级筛选（业务域 / 类型 / 报告期 / Where）", "Advanced Filters (Domain / Type / Period / Where)") }}</span>
            <FluentBadge v-if="activeSecondaryFilterCount > 0" tone="brand" shape="pill">
              {{ activeSecondaryFilterCount }}
            </FluentBadge>
          </summary>

          <div class="f-adv-body">
            <div class="f-query-row">
              <div class="f-field">
                <label for="obj-domain-sel" class="f-label">{{ pick("业务域", "Domain") }}</label>
                <select
                  id="obj-domain-sel"
                  v-model="domainFilter"
                  name="domain"
                  class="f-select"
                  @change="onDomainChange"
                >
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
                  enterkeyhint="search"
                  class="f-input"
                  autocorrect="off"
                  autocapitalize="none"
                  spellcheck="false"
                  placeholder="2026-Q3"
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
                  enterkeyhint="search"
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
                <label for="obj-where-val" class="f-label">
                  {{
                    whereOp === "exists"
                      ? pick("属性存在性", "Exists")
                      : whereOp === "in"
                        ? pick("候选值（逗号分隔）", "Values (comma-separated)")
                        : pick("目标值（支持带单位）", "Value (unit-aware)")
                  }}
                </label>
                <select
                  v-if="whereOp === 'exists'"
                  id="obj-where-val"
                  v-model="whereValue"
                  name="where_value"
                  class="f-select"
                >
                  <option value="true">true ({{ pick("存在", "Exists") }})</option>
                  <option value="false">false ({{ pick("不存在", "Missing") }})</option>
                </select>
                <input
                  v-else
                  id="obj-where-val"
                  v-model="whereValue"
                  name="where_value"
                  type="text"
                  enterkeyhint="search"
                  class="f-input"
                  autocorrect="off"
                  autocapitalize="none"
                  spellcheck="false"
                  :placeholder="
                    whereOp === 'in'
                      ? pick('如 A, B, C', 'e.g. A, B, C')
                      : pick('如 15% 或 200ms', 'e.g. 15% or 200ms')
                  "
                />
              </div>

              <label class="f-check-inline" for="obj-semantic-chk">
                <input id="obj-semantic-chk" v-model="semanticEnabled" type="checkbox" name="semantic" />
                <span>{{ pick("语义检索", "Semantic") }}</span>
              </label>
            </div>
          </div>
        </details>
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
        :aria-pressed="objectTypeFilter === b.key"
        @click="toggleTypeBucket(b.key)"
      >
        {{ b.key }} · {{ b.count }}
      </button>

      <OntologyPagerBar
        :offset="result?.offset ?? 0"
        :count="result?.data?.length ?? 0"
        :total-count="result?.total_count ?? 0"
        :has-prev="tokenHistory.length > 0"
        :has-next="Boolean(result?.next_page_token)"
        :loading="runQueryAction.loading.value"
        @first="resetFirstPage"
        @prev="goPrevPage"
        @next="goNextPage"
      />
    </div>

    <FluentEmptyState
      v-if="loadError && !(result?.data?.length)"
      :title="pick('实体查询失败', 'Object query failed')"
      :description="loadError"
    >
      <template #action>
        <FluentButton type="button" appearance="primary" @click="submitFreshQuery">
          {{ pick("重试", "Retry") }}
        </FluentButton>
      </template>
    </FluentEmptyState>

    <FluentDataList
      v-else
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
  min-width: 0;
}

.f-query-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
  min-width: 0;
}

.f-query-row {
  display: flex;
  align-items: flex-end;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-adv-filters {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-adv-summary {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
  user-select: none;
  list-style: none;
}

.f-adv-summary::-webkit-details-marker {
  display: none;
}

.f-adv-summary::before {
  content: "▸";
  display: inline-block;
  transition: transform var(--duration-fast) var(--curve-easy-ease);
}

.f-adv-filters[open] > .f-adv-summary::before {
  transform: rotate(90deg);
}

.f-adv-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding-top: var(--space-xs);
  border-top: 1px solid var(--color-neutral-stroke-3);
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

.f-query-btns {
  display: inline-flex;
  align-items: center;
  gap: var(--space-xs);
  flex-wrap: wrap;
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
  font-size: var(--font-size-200);
  padding: 1px 6px;
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-3);
  color: var(--color-neutral-foreground-2);
}

@media (pointer: coarse), (max-width: 640px) {
  .f-adv-summary {
    min-height: 44px;
  }

  .f-agg-chip {
    min-height: 44px;
    padding: 8px 14px;
    font-size: var(--font-size-300);
  }
}

@media (max-width: 640px) {
  .f-field,
  .f-field-period,
  .f-field-grow,
  .f-field-op {
    min-inline-size: 0;
    flex: 1 1 100%;
  }

  .f-query-btns {
    width: 100%;
  }
}
</style>
