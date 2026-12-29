<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ontologyApi } from "@/api/modules/ontology";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import type {
  BusinessDomainRecord,
  LinkTypeView,
  OntologyLinkRecord,
  PagedOntologyResponse,
  SearchAroundResponse,
} from "@/types/api";

const props = defineProps<{
  domains: BusinessDomainRecord[];
  linkTypes: LinkTypeView[];
  activeDomain: string;
  aroundSeed?: string;
}>();

const { pick } = useI18n();

const domainFilter = ref(props.activeDomain);
const linkTypeFilter = ref("");
const statusFilter = ref("");
const keyword = ref("");
const conditionOnly = ref(false);
const linksResult = ref<PagedOntologyResponse<OntologyLinkRecord> | null>(null);

const aroundSource = ref(props.aroundSeed ?? "");
const aroundDepth = ref(2);
const aroundDirection = ref<"both" | "outgoing" | "incoming">("both");
const aroundResult = ref<SearchAroundResponse | null>(null);

watch(
  () => props.activeDomain,
  (val) => {
    domainFilter.value = val;
    runLinksAction.run();
  },
);

watch(
  () => props.aroundSeed,
  (val) => {
    if (val) {
      aroundSource.value = val;
      runAroundAction.run();
    }
  },
);

const runLinksAction = useAsyncAction(async () => {
  linksResult.value = await ontologyApi.queryLinks({
    domain: domainFilter.value || undefined,
    link_types: linkTypeFilter.value ? [linkTypeFilter.value] : undefined,
    statuses: statusFilter.value ? [statusFilter.value] : undefined,
    has_condition: conditionOnly.value ? true : null,
    query: keyword.value.trim() || undefined,
    page_size: 80,
  });
});

const runAroundAction = useAsyncAction(async () => {
  if (!aroundSource.value.trim()) return;
  aroundResult.value = await ontologyApi.searchAround({
    source_object_ids: [aroundSource.value.trim()],
    link_types: linkTypeFilter.value ? [linkTypeFilter.value] : undefined,
    statuses: statusFilter.value ? [statusFilter.value] : undefined,
    direction: aroundDirection.value,
    depth: aroundDepth.value,
  });
});

function statusTone(status: string): "success" | "warning" | "danger" | "info" | "brand" | "neutral" {
  const s = (status || "").toLowerCase();
  if (s === "prohibited") return "danger";
  if (s === "conditional") return "warning";
  if (s === "required") return "brand";
  if (s === "active") return "success";
  if (s === "planned") return "info";
  return "neutral";
}

const columns = computed<DataListColumn[]>(() => [
  { key: "edge", label: pick("有向关系三元组", "Directed Link"), width: "minmax(260px, 2fr)" },
  { key: "status", label: pick("生命周期状态", "Status"), width: "120px", nowrap: true },
  { key: "evidence", label: pick("触发条件与原文出处", "Condition & Provenance"), width: "minmax(200px, 1.5fr)" },
]);

const hopColumns = computed<DataListColumn[]>(() => [
  { key: "hop", label: pick("跳数", "Hop"), width: "70px", nowrap: true },
  { key: "path", label: pick("穿透路径", "Traversal Hop"), width: "minmax(280px, 2fr)" },
  { key: "status", label: pick("边状态", "Status"), width: "110px", nowrap: true },
]);

onMounted(() => {
  runLinksAction.run();
  if (aroundSource.value) runAroundAction.run();
});
</script>

<template>
  <div class="f-link-query">
    <search>
      <form class="f-query-form" @submit.prevent="runLinksAction.run()">
        <div class="f-query-row">
          <div class="f-field">
            <label for="lk-domain-sel" class="f-label">{{ pick("业务域", "Domain") }}</label>
            <select id="lk-domain-sel" v-model="domainFilter" name="domain" class="f-select">
              <option value="">{{ pick("全部业务域", "All Domains") }}</option>
              <option v-for="d in domains" :key="d.api_name" :value="d.api_name">
                {{ d.display_name }}
              </option>
            </select>
          </div>

          <div class="f-field">
            <label for="lk-type-sel" class="f-label">{{ pick("关系类型 (LinkType)", "LinkType") }}</label>
            <select id="lk-type-sel" v-model="linkTypeFilter" name="link_type" class="f-select">
              <option value="">{{ pick("全部关系类型", "All LinkTypes") }}</option>
              <option v-for="lt in linkTypes" :key="lt.api_name" :value="lt.api_name">
                {{ lt.api_name }} ({{ lt.link_count }})
              </option>
            </select>
          </div>

          <div class="f-field">
            <label for="lk-status-sel" class="f-label">{{ pick("边状态", "Link Status") }}</label>
            <select id="lk-status-sel" v-model="statusFilter" name="status" class="f-select">
              <option value="">{{ pick("全部状态", "All Statuses") }}</option>
              <option value="required">required</option>
              <option value="conditional">conditional</option>
              <option value="prohibited">prohibited</option>
              <option value="active">active</option>
              <option value="deprecated">deprecated</option>
              <option value="planned">planned</option>
            </select>
          </div>

          <div class="f-field f-field-grow">
            <label for="lk-keyword-in" class="f-label">{{ pick("关系/实体/条件关键词", "Keyword") }}</label>
            <input
              id="lk-keyword-in"
              v-model="keyword"
              name="q"
              type="search"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('搜索源实体、目标实体、条件或原文...', 'Search endpoints, condition, evidence...')"
            />
          </div>
        </div>

        <div class="f-query-row">
          <label class="f-check-inline" for="lk-cond-only">
            <input id="lk-cond-only" v-model="conditionOnly" type="checkbox" name="has_condition" />
            <span>{{ pick("仅显示带前置触发条件的边", "Conditional links only") }}</span>
          </label>
          <FluentButton type="submit" appearance="primary" :loading="runLinksAction.loading.value">
            {{ pick("查询关系边", "Query Links") }}
          </FluentButton>
        </div>
      </form>
    </search>

    <div class="f-status-strip" role="status" aria-live="polite">
      <span>{{ pick("命中关系边", "Matched links") }}: <strong>{{ linksResult?.total_count ?? 0 }}</strong></span>
      <FluentBadge
        v-for="(cnt, st) in linksResult?.status_counts ?? {}"
        :key="st"
        :tone="statusTone(String(st))"
      >
        {{ st }} · {{ cnt }}
      </FluentBadge>
    </div>

    <FluentDataList :items="linksResult?.data ?? []" :columns="columns">
      <template #cell-edge="{ item }">
        <div class="f-edge-line">
          <span class="f-node">{{ item.source_name }}</span>
          <FluentBadge tone="neutral">{{ item.relation_type }}</FluentBadge>
          <span class="f-node">{{ item.target_name }}</span>
        </div>
        <div class="f-sub">
          {{ item.source_object_type }} → {{ item.target_object_type }}
        </div>
      </template>

      <template #cell-status="{ item }">
        <FluentBadge :tone="statusTone(item.status)">{{ item.status }}</FluentBadge>
      </template>

      <template #cell-evidence="{ item }">
        <div v-if="item.condition" class="f-cond">IF: {{ item.condition }}</div>
        <div class="f-sub">{{ item.evidence_excerpt || "-" }}</div>
      </template>

      <template #empty>
        <FluentEmptyState :title="pick('暂无匹配的关系边', 'No matching links')" />
      </template>
    </FluentDataList>

    <!-- Palantir SearchAround Multi-Hop Traversal -->
    <form class="f-around-box" @submit.prevent="runAroundAction.run()">
      <div class="f-around-head">
        <span class="f-around-title">{{ pick("多跳关系穿透 (Palantir SearchAround)", "Multi-hop Traversal (SearchAround)") }}</span>
      </div>
      <div class="f-query-row">
        <div class="f-field f-field-grow">
          <label for="around-src-in" class="f-label">{{ pick("起点对象名称或 ID", "Source Object Name or ID") }}</label>
          <input
            id="around-src-in"
            v-model="aroundSource"
            name="around_source"
            type="text"
            class="f-input"
            autocorrect="off"
            autocapitalize="none"
            spellcheck="false"
            :placeholder="pick('输入实体名（如 香港上海滙豐銀行有限公司 或 PaymentGateway）', 'Enter entity name or ID...')"
          />
        </div>
        <div class="f-field f-field-sm">
          <label for="around-dir-sel" class="f-label">{{ pick("方向", "Direction") }}</label>
          <select id="around-dir-sel" v-model="aroundDirection" name="direction" class="f-select">
            <option value="both">{{ pick("双向", "Both") }}</option>
            <option value="outgoing">{{ pick("出边", "Outgoing") }}</option>
            <option value="incoming">{{ pick("入边", "Incoming") }}</option>
          </select>
        </div>
        <div class="f-field f-field-sm">
          <label for="around-depth-sel" class="f-label">{{ pick("跳数", "Depth") }}</label>
          <select id="around-depth-sel" v-model.number="aroundDepth" name="depth" class="f-select">
            <option :value="1">1</option>
            <option :value="2">2</option>
            <option :value="3">3</option>
            <option :value="4">4</option>
          </select>
        </div>
        <FluentButton type="submit" appearance="primary" :loading="runAroundAction.loading.value">
          {{ pick("穿透检索", "SearchAround") }}
        </FluentButton>
      </div>

      <div v-if="aroundResult" class="f-around-out">
        <div class="f-sub">
          {{ pick("触达目标对象", "Reached targets") }}: <strong>{{ aroundResult.target_count }}</strong> ·
          {{ pick("经过关系边", "Traversed links") }}: <strong>{{ aroundResult.traversed_link_count }}</strong>
        </div>
        <FluentDataList :items="aroundResult.hops" :columns="hopColumns" row-key="to_id">
          <template #cell-hop="{ item }">
            <FluentBadge tone="info">H{{ item.hop }}</FluentBadge>
          </template>
          <template #cell-path="{ item }">
            <span>{{ item.from_name }}</span>
            <FluentBadge tone="neutral" style="margin: 0 6px">{{ item.relation_type }}</FluentBadge>
            <strong>{{ item.to_name }}</strong>
          </template>
          <template #cell-status="{ item }">
            <FluentBadge :tone="statusTone(item.status)">{{ item.status }}</FluentBadge>
          </template>
        </FluentDataList>
      </div>
    </form>
  </div>
</template>

<style scoped>
.f-link-query {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
}

.f-query-form,
.f-around-box {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}

.f-around-title {
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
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

.f-field-grow {
  flex: 2 1 240px;
}

.f-field-sm {
  flex: 0 0 110px;
  min-inline-size: 95px;
}

.f-label {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-check-inline {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  margin-inline-end: auto;
  min-block-size: 32px;
}

.f-status-strip {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-edge-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-node {
  font-weight: var(--font-weight-semibold);
}

.f-cond {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-status-warning-fg);
}

.f-sub {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-around-out {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  margin-top: var(--space-xs);
}
</style>
