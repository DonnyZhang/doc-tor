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
  LinkTypeView,
  OntologyLinkRecord,
  OntologyObjectRecord,
  PagedOntologyResponse,
  PathQueryResponse,
  SearchAroundResponse,
} from "@/types/api";

const props = defineProps<{
  domains: BusinessDomainRecord[];
  linkTypes: LinkTypeView[];
  activeDomain: string;
  aroundSeed?: string;
  refreshKey?: number;
}>();

const emit = defineEmits<{
  (e: "update:active-domain", apiName: string): void;
  (e: "seed-consumed"): void;
  (e: "select-object", obj: OntologyObjectRecord): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const PAGE_SIZE = 50;

/* ---------- 1. Stateful Links Query ---------- */
const domainFilter = ref(props.activeDomain);
const linkTypeFilter = ref("");
const statusFilter = ref("");
const keyword = ref("");
const conditionOnly = ref(false);
const linksResult = ref<PagedOntologyResponse<OntologyLinkRecord> | null>(null);
const currentPageToken = ref<string | null>(null);
const tokenHistory = ref<Array<string | null>>([]);
const linksError = ref<string | null>(null);
const filtersExpanded = ref(
  typeof window === "undefined" || typeof window.matchMedia !== "function"
    ? true
    : !window.matchMedia("(max-width: 640px)").matches,
);
let linksSeq = 0;

const activeSecondaryFilterCount = computed(() => {
  let count = 0;
  if (domainFilter.value) count += 1;
  if (linkTypeFilter.value) count += 1;
  if (statusFilter.value) count += 1;
  if (conditionOnly.value) count += 1;
  return count;
});

function clearPagination() {
  currentPageToken.value = null;
  tokenHistory.value = [];
}

watch([domainFilter, linkTypeFilter, statusFilter, keyword, conditionOnly], () => {
  clearPagination();
});

watch(
  () => props.activeDomain,
  (val) => {
    if (val !== domainFilter.value) {
      domainFilter.value = val;
      submitFreshLinks();
    }
  },
);

function onDomainChange() {
  if (domainFilter.value !== props.activeDomain) {
    emit("update:active-domain", domainFilter.value);
  }
  submitFreshLinks();
}

type PageTransition = "fresh" | "next" | "prev" | "refresh";

const runLinksAction = useAsyncAction(
  async (targetToken: string | null = null, transition: PageTransition = "fresh") => {
    const seq = ++linksSeq;
    linksError.value = null;
    try {
      const resp = await ontologyApi.queryLinks({
        domain: domainFilter.value || undefined,
        link_types: linkTypeFilter.value ? [linkTypeFilter.value] : undefined,
        statuses: statusFilter.value ? [statusFilter.value] : undefined,
        has_condition: conditionOnly.value ? true : null,
        query: keyword.value.trim() || undefined,
        page_size: PAGE_SIZE,
        page_token: targetToken || undefined,
      });
      if (seq !== linksSeq) return;
      linksResult.value = resp;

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
    } catch (err) {
      if (seq === linksSeq) {
        linksError.value = err instanceof Error ? err.message : String(err);
      }
      throw err;
    }
  },
);

function submitFreshLinks() {
  clearPagination();
  runLinksAction.run(null, "fresh");
}

function goNextLinks() {
  const nextTok = linksResult.value?.next_page_token ?? null;
  if (!nextTok) return;
  runLinksAction.run(nextTok, "next");
}

function goPrevLinks() {
  if (!tokenHistory.value.length) return;
  const prevTok = tokenHistory.value[tokenHistory.value.length - 1] ?? null;
  runLinksAction.run(prevTok, "prev");
}

watch(
  () => props.refreshKey,
  (val, oldVal) => {
    if (val && val !== oldVal) {
      runLinksAction.run(currentPageToken.value, "refresh");
    }
  },
);

/* ---------- 2. Multi-Hop SearchAround & Path Query Sub-Modes ---------- */
const traversalMode = ref<"around" | "path">("around");

const aroundSource = ref(props.aroundSeed ?? "");
const aroundDepth = ref(2);
const aroundDirection = ref<"both" | "outgoing" | "incoming">("both");
const aroundResult = ref<SearchAroundResponse | null>(null);
const lastAroundQuery = ref("");
let aroundSeq = 0;

const runAroundAction = useAsyncAction(async () => {
  const src = aroundSource.value.trim();
  if (!src) {
    toast.warning(pick("请输入起点对象名称或 ID", "Enter a source object name or ID."));
    return;
  }
  const seq = ++aroundSeq;
  lastAroundQuery.value = src;
  const res = await ontologyApi.searchAround({
    source_object_ids: [src],
    link_types: linkTypeFilter.value ? [linkTypeFilter.value] : undefined,
    statuses: statusFilter.value ? [statusFilter.value] : undefined,
    direction: aroundDirection.value,
    depth: aroundDepth.value,
  });
  if (seq === aroundSeq) {
    aroundResult.value = res;
  }
});

const pathSource = ref("");
const pathTarget = ref("");
const pathMaxDepth = ref(4);
const pathDirected = ref(false);
const pathResult = ref<PathQueryResponse | null>(null);
const lastPathPair = ref<{ source: string; target: string } | null>(null);
let pathSeq = 0;

const runPathAction = useAsyncAction(async () => {
  const src = pathSource.value.trim();
  const tgt = pathTarget.value.trim();
  if (!src || !tgt) {
    toast.warning(pick("请同时输入起点与终点实体名称或 ID", "Enter both source and target entities."));
    return;
  }
  const seq = ++pathSeq;
  lastPathPair.value = { source: src, target: tgt };
  const res = await ontologyApi.queryPaths({
    source: src,
    target: tgt,
    link_types: linkTypeFilter.value ? [linkTypeFilter.value] : undefined,
    statuses: statusFilter.value ? [statusFilter.value] : undefined,
    max_depth: pathMaxDepth.value,
    directed: pathDirected.value,
    max_paths: 5,
  });
  if (seq === pathSeq) {
    pathResult.value = res;
  }
});

function consumeAroundSeed(seed: string) {
  if (!seed) return;
  traversalMode.value = "around";
  aroundSource.value = seed;
  emit("seed-consumed");
  runAroundAction.run();
}

watch(
  () => props.aroundSeed,
  (val) => {
    if (val) consumeAroundSeed(val);
  },
);

function statusTone(status: string): "success" | "warning" | "danger" | "info" | "brand" | "neutral" {
  const s = (status || "").toLowerCase();
  if (s === "prohibited") return "danger";
  if (s === "conditional") return "warning";
  if (s === "required") return "brand";
  if (s === "active") return "success";
  if (s === "planned") return "info";
  return "neutral";
}

function pathEndpointLabel(endpoint: OntologyObjectRecord | string | null): string {
  if (!endpoint) return "-";
  return typeof endpoint === "string" ? endpoint : endpoint.name;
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
  runLinksAction.run(null, "fresh");
  if (props.aroundSeed) {
    consumeAroundSeed(props.aroundSeed);
  }
});
</script>

<template>
  <div class="f-link-query">
    <search>
      <form class="f-query-form" @submit.prevent="submitFreshLinks">
        <div class="f-query-row">
          <div class="f-field f-field-grow">
            <label for="lk-keyword-in" class="f-label">{{ pick("关系/实体/条件关键词", "Keyword") }}</label>
            <input
              id="lk-keyword-in"
              v-model="keyword"
              name="q"
              type="search"
              enterkeyhint="search"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('搜索源实体、目标实体、条件或原文...', 'Search endpoints, condition, evidence...')"
            />
          </div>

          <FluentButton type="submit" appearance="primary" :loading="runLinksAction.loading.value">
            {{ pick("查询关系边", "Query Links") }}
          </FluentButton>
        </div>

        <details
          class="f-adv-filters"
          :open="filtersExpanded"
          @toggle="filtersExpanded = ($event.target as HTMLDetailsElement).open"
        >
          <summary class="f-adv-summary">
            <span>{{ pick("高级筛选（业务域 / 关系类型 / 状态 / 条件边）", "Advanced Filters (Domain / LinkType / Status / Conditional)") }}</span>
            <FluentBadge v-if="activeSecondaryFilterCount > 0" tone="brand" shape="pill">
              {{ activeSecondaryFilterCount }}
            </FluentBadge>
          </summary>

          <div class="f-adv-body">
            <div class="f-query-row">
              <div class="f-field">
                <label for="lk-domain-sel" class="f-label">{{ pick("业务域", "Domain") }}</label>
                <select
                  id="lk-domain-sel"
                  v-model="domainFilter"
                  name="domain"
                  class="f-select"
                  @change="onDomainChange"
                >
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
                  <option value="inactive">inactive</option>
                  <option value="unknown">unknown</option>
                </select>
              </div>
            </div>

            <div class="f-query-row">
              <label class="f-check-inline" for="lk-cond-only">
                <input id="lk-cond-only" v-model="conditionOnly" type="checkbox" name="has_condition" />
                <span>{{ pick("仅显示带前置触发条件的边", "Conditional links only") }}</span>
              </label>
            </div>
          </div>
        </details>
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
      <OntologyPagerBar
        :offset="linksResult?.offset ?? 0"
        :count="linksResult?.data?.length ?? 0"
        :total-count="linksResult?.total_count ?? 0"
        :has-prev="tokenHistory.length > 0"
        :has-next="Boolean(linksResult?.next_page_token)"
        :loading="runLinksAction.loading.value"
        @first="submitFreshLinks"
        @prev="goPrevLinks"
        @next="goNextLinks"
      />
    </div>

    <FluentEmptyState
      v-if="linksError && !(linksResult?.data?.length)"
      :title="pick('关系边查询失败', 'Failed to query links')"
      :description="linksError"
    >
      <template #action>
        <FluentButton type="button" appearance="primary" @click="submitFreshLinks">
          {{ pick("重试", "Retry") }}
        </FluentButton>
      </template>
    </FluentEmptyState>

    <FluentDataList v-else :items="linksResult?.data ?? []" :columns="columns">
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
        <FluentBadge :tone="statusTone(item.status)" :strike="item.status === 'deprecated'">
          {{ item.status }}
        </FluentBadge>
      </template>

      <template #cell-evidence="{ item }">
        <div v-if="item.condition" class="f-cond">IF: {{ item.condition }}</div>
        <div class="f-sub">{{ item.evidence_excerpt || "-" }}</div>
      </template>

      <template #empty>
        <FluentEmptyState :title="pick('暂无匹配的关系边', 'No matching links')" />
      </template>
    </FluentDataList>

    <!-- Multi-Hop Traversal & Shortest/Constrained Path Query -->
    <div class="f-around-box">
      <div class="f-around-head">
        <div class="f-seg-group" role="group" :aria-label="pick('图谱穿透模式', 'Traversal mode')">
          <FluentButton
            type="button"
            size="sm"
            :appearance="traversalMode === 'around' ? 'primary' : 'subtle'"
            @click="traversalMode = 'around'"
          >
            {{ pick("多跳关系穿透 (SearchAround)", "Multi-hop SearchAround") }}
          </FluentButton>
          <FluentButton
            type="button"
            size="sm"
            :appearance="traversalMode === 'path' ? 'primary' : 'subtle'"
            @click="traversalMode = 'path'"
          >
            {{ pick("路径查询 (Path Query)", "Path Query") }}
          </FluentButton>
        </div>

        <div v-if="linkTypeFilter || statusFilter" class="f-active-filters">
          <span class="f-sub">{{ pick("继承上方过滤", "Active constraints") }}:</span>
          <FluentBadge v-if="linkTypeFilter" tone="info">{{ linkTypeFilter }}</FluentBadge>
          <FluentBadge v-if="statusFilter" :tone="statusTone(statusFilter)">{{ statusFilter }}</FluentBadge>
        </div>
      </div>

      <!-- Sub-mode A: SearchAround -->
      <form v-if="traversalMode === 'around'" class="f-sub-form" @submit.prevent="runAroundAction.run()">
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
              :placeholder="pick('输入实体名或 ID（如 PaymentGateway）', 'Enter entity name or ID...')"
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
          <div v-if="aroundResult.source_count === 0" class="f-warn-banner" role="alert">
            <FluentBadge tone="warning">{{ pick("未找到起点实体", "Source not found") }}</FluentBadge>
            <span>
              {{
                pick(
                  `知识库中未匹配到「${lastAroundQuery}」，请确认实体名称或 ID。`,
                  `No entity matched '${lastAroundQuery}'. Check the entity name or ID.`,
                )
              }}
            </span>
          </div>

          <div class="f-sub" role="status" aria-live="polite">
            {{ pick("触达目标对象", "Reached targets") }}: <strong>{{ aroundResult.target_count }}</strong> ·
            {{ pick("经过关系边", "Traversed links") }}: <strong>{{ aroundResult.traversed_link_count }}</strong>
          </div>

          <div v-if="aroundResult.target_objects?.length" class="f-target-chips">
            <span class="f-sub">{{ pick("触达对象（点击查看详情）", "Reached objects (click to inspect)") }}:</span>
            <button
              v-for="obj in aroundResult.target_objects"
              :key="obj.id"
              type="button"
              class="f-target-pill"
              @click="emit('select-object', obj)"
            >
              <span>{{ obj.name }}</span>
              <FluentBadge tone="brand">{{ obj.object_type }}</FluentBadge>
              <FluentBadge v-if="obj.hop_distance !== undefined" tone="info">H{{ obj.hop_distance }}</FluentBadge>
            </button>
          </div>

          <FluentDataList
            :items="aroundResult.hops"
            :columns="hopColumns"
            :row-key="(h) => `${h.hop}-${h.from_id}-${h.relation_type}-${h.to_id}-${h.edge_direction || ''}`"
          >
            <template #cell-hop="{ item }">
              <FluentBadge tone="info">H{{ item.hop }}</FluentBadge>
            </template>
            <template #cell-path="{ item }">
              <div class="f-edge-line">
                <span>{{ item.from_name }}</span>
                <span class="f-dir-arrow" :aria-label="item.edge_direction === 'incoming' ? pick('入边', 'incoming') : pick('出边', 'outgoing')">
                  {{ item.edge_direction === "incoming" ? "←" : "→" }}
                </span>
                <FluentBadge :tone="item.edge_direction === 'incoming' ? 'warning' : 'neutral'">
                  {{ item.relation_type }}
                </FluentBadge>
                <strong>{{ item.to_name }}</strong>
              </div>
            </template>
            <template #cell-status="{ item }">
              <FluentBadge :tone="statusTone(item.status)">{{ item.status }}</FluentBadge>
            </template>
            <template #empty>
              <FluentEmptyState
                :title="pick('未发现可达关系跳路径', 'No traversal hops found')"
                :description="pick('可尝试增加跳数、切换方向或放宽上方关系类型/状态过滤。', 'Try increasing depth, changing direction, or clearing top link filters.')"
              />
            </template>
          </FluentDataList>
        </div>
      </form>

      <!-- Sub-mode B: Path Query -->
      <form v-else class="f-sub-form" @submit.prevent="runPathAction.run()">
        <div class="f-query-row">
          <div class="f-field f-field-grow">
            <label for="path-src-in" class="f-label">{{ pick("起点实体（名称或 ID）", "Source Entity") }}</label>
            <input
              id="path-src-in"
              v-model="pathSource"
              name="path_source"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('例如 PaymentGateway', 'e.g. PaymentGateway')"
            />
          </div>
          <div class="f-field f-field-grow">
            <label for="path-tgt-in" class="f-label">{{ pick("终点实体（名称或 ID）", "Target Entity") }}</label>
            <input
              id="path-tgt-in"
              v-model="pathTarget"
              name="path_target"
              type="text"
              class="f-input"
              autocorrect="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="pick('例如 CoreLedgerDB', 'e.g. CoreLedgerDB')"
            />
          </div>
          <div class="f-field f-field-sm">
            <label for="path-depth-sel" class="f-label">{{ pick("最大跳数", "Max Depth") }}</label>
            <select id="path-depth-sel" v-model.number="pathMaxDepth" name="max_depth" class="f-select">
              <option :value="1">1</option>
              <option :value="2">2</option>
              <option :value="3">3</option>
              <option :value="4">4</option>
              <option :value="5">5</option>
              <option :value="6">6</option>
            </select>
          </div>
          <label class="f-check-inline f-check-compact" for="path-dir-chk">
            <input id="path-dir-chk" v-model="pathDirected" type="checkbox" name="directed" />
            <span>{{ pick("仅沿有向边", "Directed") }}</span>
          </label>
          <FluentButton type="submit" appearance="primary" :loading="runPathAction.loading.value">
            {{ pick("查找路径", "Find Paths") }}
          </FluentButton>
        </div>

        <div v-if="pathResult" class="f-around-out">
          <div v-if="!pathResult.found" class="f-warn-banner" role="alert">
            <FluentBadge tone="warning">{{ pick("未发现连通路径", "No path found") }}</FluentBadge>
            <span>
              <template v-if="!pathResult.source || !pathResult.target">
                {{
                  pick(
                    `实体未找到（起点：${pathResult.source ? "已匹配" : lastPathPair?.source + " 不存在"}，终点：${pathResult.target ? "已匹配" : lastPathPair?.target + " 不存在"}）。`,
                    `Entity not found (source: ${pathResult.source ? "ok" : "missing"}, target: ${pathResult.target ? "ok" : "missing"}).`,
                  )
                }}
              </template>
              <template v-else>
                {{
                  pick(
                    `在 ${pathMaxDepth} 跳以内未找到「${pathEndpointLabel(pathResult.source)}」到「${pathEndpointLabel(pathResult.target)}」的路径。`,
                    `No path found between '${pathEndpointLabel(pathResult.source)}' and '${pathEndpointLabel(pathResult.target)}' within ${pathMaxDepth} hops.`,
                  )
                }}
              </template>
            </span>
          </div>

          <template v-else>
            <div class="f-sub" role="status" aria-live="polite">
              {{ pick("发现路径数", "Paths found") }}:
              <strong>{{ pathResult.path_count ?? pathResult.paths.length }}</strong> ·
              {{ pathEndpointLabel(pathResult.source) }} → {{ pathEndpointLabel(pathResult.target) }}
            </div>

            <div class="f-path-list" role="list">
              <div
                v-for="(p, pIdx) in pathResult.paths"
                :key="pIdx"
                class="f-path-card"
                role="listitem"
              >
                <div class="f-path-head">
                  <FluentBadge tone="brand">{{ pick(`路径 #${pIdx + 1}`, `Path #${pIdx + 1}`) }}</FluentBadge>
                  <FluentBadge tone="info">{{ p.hop_count }} {{ pick("跳", "hops") }}</FluentBadge>
                </div>
                <div class="f-path-chain">
                  <template v-for="(node, nIdx) in p.nodes" :key="`${pIdx}-${node.id}-${nIdx}`">
                    <button
                      type="button"
                      class="f-target-pill"
                      @click="emit('select-object', node)"
                    >
                      <span>{{ node.name }}</span>
                      <FluentBadge tone="neutral">{{ node.object_type }}</FluentBadge>
                    </button>
                    <span
                      v-if="nIdx < p.steps.length"
                      class="f-path-step-edge"
                    >
                      <template v-if="p.steps[nIdx].links?.length">
                        <span class="f-dir-arrow">
                          {{ p.steps[nIdx].links[0].source_entity_id === p.steps[nIdx].from_id ? "→" : "←" }}
                        </span>
                        <FluentBadge :tone="statusTone(p.steps[nIdx].links[0].status)">
                          {{ p.steps[nIdx].links[0].relation_type }}
                        </FluentBadge>
                        <span v-if="p.steps[nIdx].links.length > 1" class="f-sub">
                          +{{ p.steps[nIdx].links.length - 1 }}
                        </span>
                      </template>
                      <span v-else class="f-dir-arrow">→</span>
                    </span>
                  </template>
                </div>
              </div>
            </div>
          </template>
        </div>
      </form>
    </div>
  </div>
</template>

<style scoped>
.f-link-query {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
  min-width: 0;
}

.f-query-form,
.f-around-box {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  padding: var(--space-m);
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
  min-width: 0;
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

.f-around-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-seg-group,
.f-active-filters {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-sub-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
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
  flex: 2 1 220px;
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
  cursor: pointer;
}

.f-check-compact {
  margin-inline-end: 0;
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

.f-dir-arrow {
  font-weight: var(--font-weight-bold);
  color: var(--color-neutral-foreground-2);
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

.f-warn-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: var(--space-xs) var(--space-s);
  border-radius: var(--radius-medium);
  background: var(--color-status-warning-bg);
  color: var(--color-neutral-foreground-1);
  font-size: var(--font-size-200);
}

.f-target-chips {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-target-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border-radius: var(--radius-circular);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-1);
  font-family: inherit;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
  cursor: pointer;
}

.f-target-pill:hover {
  border-color: var(--color-brand-background);
  background: var(--color-brand-background-2);
}

.f-path-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-path-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: var(--space-s) var(--space-m);
  border-radius: var(--radius-medium);
  background: var(--color-neutral-background-1);
}

.f-path-head,
.f-path-chain,
.f-path-step-edge {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

@media (pointer: coarse), (max-width: 640px) {
  .f-adv-summary {
    min-height: 44px;
  }

  .f-target-pill {
    min-height: 44px;
    padding: 8px 12px;
    font-size: var(--font-size-300);
  }
}

@media (max-width: 640px) {
  .f-field,
  .f-field-grow,
  .f-field-sm {
    min-inline-size: 0;
    flex: 1 1 100%;
  }
}
</style>
