<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { documentsApi } from "@/api/modules/documents";
import ComplianceScorecard from "@/components/documents/ComplianceScorecard.vue";
import LinkMLModelPanel from "@/components/ontology/LinkMLModelPanel.vue";
import FluentBadge, { type BadgeTone } from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import FluentDataList, { type DataListColumn } from "@/components/ui/FluentDataList.vue";
import FluentDrawer from "@/components/ui/FluentDrawer.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import FluentPivot, { type PivotTab } from "@/components/ui/FluentPivot.vue";
import MarkdownViewer from "@/components/ui/MarkdownViewer.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import { useDocumentsStore } from "@/stores/documents";
import type {
  ComplianceReport,
  DissectionLink,
  DocumentDissection,
  DocumentItem,
  EntityInstance,
  LinkMLBuildResult,
} from "@/types/api";
import { copyToClipboard, formatPropertyValue, sanitizeUrl } from "@/utils/format";

const props = defineProps<{
  open: boolean;
  documentId: string | null;
  documentTitle: string;
}>();

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
}>();

const { pick, t } = useI18n();
const toast = useToast();
const authStore = useAuthStore();
const docsStore = useDocumentsStore();

const currentDocMeta = computed(() => {
  if (!props.documentId) return null;
  const found = docsStore.items.find((d) => d.id === props.documentId);
  return (found?.metadata as Record<string, unknown> | undefined) ?? null;
});
const currentDocSummary = computed(() =>
  props.documentId ? docsStore.items.find((d) => d.id === props.documentId) ?? null : null,
);
const driveFileId = computed(() =>
  typeof currentDocMeta.value?.drive_file_id === "string" ? currentDocMeta.value.drive_file_id : "",
);
const driveWebLink = computed(() =>
  typeof currentDocMeta.value?.drive_web_view_link === "string"
    ? currentDocMeta.value.drive_web_view_link
    : "",
);

const sourceUrl = computed(() => {
  const fromDoc =
    typeof docDetail.value?.metadata?.source_url === "string"
      ? docDetail.value.metadata.source_url
      : "";
  const fromMeta =
    typeof currentDocMeta.value?.source_url === "string" ? currentDocMeta.value.source_url : "";
  return sanitizeUrl(fromDoc || fromMeta, false);
});

const docFormat = computed(() => docDetail.value?.format ?? currentDocSummary.value?.format ?? "");
const docAuthor = computed(() => {
  const fromDoc =
    typeof docDetail.value?.metadata?.author === "string" ? docDetail.value.metadata.author : "";
  const fromMeta =
    typeof currentDocMeta.value?.author === "string" ? currentDocMeta.value.author : "";
  return fromDoc || fromMeta;
});
const docPublishedTime = computed(() => {
  const fromDoc =
    typeof docDetail.value?.metadata?.published_time === "string"
      ? docDetail.value.metadata.published_time
      : "";
  const fromMeta =
    typeof currentDocMeta.value?.published_time === "string"
      ? currentDocMeta.value.published_time
      : "";
  return fromDoc || fromMeta;
});
const markdownDownloadUrl = computed(() =>
  props.documentId
    ? `/api/v1/documents/${encodeURIComponent(props.documentId)}/markdown?download=true`
    : "",
);

const downloadDriveAction = useAsyncAction(async () => {
  if (!props.documentId || !driveFileId.value) return;
  if (!authStore.hasValidDriveToken) {
    const ok = await authStore.reconnectDrive();
    if (!ok) {
      toast.warning(pick("请先授权 Google Drive 后再下载原件", "Reconnect Google Drive to download."));
      return;
    }
  }
  const fallback =
    (typeof currentDocMeta.value?.drive_rel_path === "string" && currentDocMeta.value.drive_rel_path) ||
    `${props.documentTitle || "document"}.bin`;
  await documentsApi.downloadFromDrive(props.documentId, fallback);
  toast.success(pick("已从 Google Drive 下载原件", "Downloaded original file from Google Drive."));
});

const downloadMdAction = useAsyncAction(async () => {
  if (!props.documentId) return;
  const baseName =
    (docDetail.value?.title || props.documentTitle || props.documentId)
      .replace(/[\\/:*?"<>|]+/g, "_")
      .trim() || "document";
  const filename = baseName.toLowerCase().endsWith(".md") ? baseName : `${baseName}.md`;
  await documentsApi.downloadMarkdown(props.documentId, filename);
  toast.success(pick("已下载 Markdown 文档", "Downloaded Markdown file."));
});

const activeTab = ref("content");
const docDetail = ref<DocumentItem | null>(null);
const dissection = ref<DocumentDissection | null>(null);
const compliance = ref<ComplianceReport | null>(null);
const linkmlModel = ref<LinkMLBuildResult | null>(null);
const dissectionLoading = ref(false);
const dissectionError = ref<string | null>(null);
const docError = ref<string | null>(null);

const loadAction = useAsyncAction(async (docId: string) => {
  dissectionError.value = null;
  docError.value = null;
  dissectionLoading.value = true;

  const docPromise = documentsApi
    .get(docId)
    .then((res) => {
      if (props.documentId === docId) docDetail.value = res;
      return res;
    })
    .catch((err) => {
      if (props.documentId === docId) {
        docError.value = err instanceof Error ? err.message : String(err);
      }
      return null;
    });

  const disPromise = Promise.all([
    documentsApi.getDissection(docId),
    documentsApi.evaluateDocument(docId),
  ])
    .then(([dis, comp]) => {
      if (props.documentId !== docId) return true;
      dissection.value = dis;
      compliance.value = comp;
      return true;
    })
    .catch((err) => {
      if (props.documentId === docId) {
        dissectionError.value = err instanceof Error ? err.message : String(err);
      }
      return false;
    })
    .finally(() => {
      if (props.documentId === docId) dissectionLoading.value = false;
    });

  await Promise.all([docPromise, disPromise]);
});

const loadLinkmlAction = useAsyncAction(async (docId: string) => {
  const res = await documentsApi.getLinkML(docId);
  if (props.documentId !== docId) return;
  linkmlModel.value = res;
});

function retryDissection() {
  if (!props.documentId) return;
  loadAction.run(props.documentId);
}

function retryLinkml() {
  if (!props.documentId) return;
  loadLinkmlAction.run(props.documentId);
}

watch(
  () => [props.open, props.documentId] as const,
  ([isOpen, docId]) => {
    if (isOpen && docId) {
      activeTab.value = "content";
      docDetail.value = null;
      dissection.value = null;
      compliance.value = null;
      linkmlModel.value = null;
      dissectionLoading.value = false;
      dissectionError.value = null;
      docError.value = null;
      loadAction.error.value = null;
      loadLinkmlAction.error.value = null;
      loadAction.run(docId);
    }
  },
  { immediate: true },
);

watch(activeTab, (tab) => {
  if (tab === "linkml" && props.documentId && !linkmlModel.value && !loadLinkmlAction.loading.value) {
    loadLinkmlAction.run(props.documentId);
  }
});

const entityMap = computed(() => {
  const map = new Map<string, EntityInstance>();
  for (const ent of dissection.value?.entities ?? []) {
    map.set(ent.id, ent);
  }
  return map;
});

function resolveLinkSource(item: DissectionLink): string {
  return (
    item.source ||
    entityMap.value.get(item.source_id || item.source_entity_id || "")?.name ||
    item.source_id ||
    item.source_entity_id ||
    "-"
  );
}

function resolveLinkTarget(item: DissectionLink): string {
  return (
    item.target ||
    entityMap.value.get(item.target_id || item.target_entity_id || "")?.name ||
    item.target_id ||
    item.target_entity_id ||
    "-"
  );
}

const tabs = computed<PivotTab[]>(() => [
  { id: "content", label: pick("Markdown 全文", "Markdown"), count: docDetail.value?.markdown?.length ?? 0 },
  { id: "entities", label: pick("实体与属性", "Entities"), count: dissection.value?.entities.length ?? 0 },
  { id: "links", label: pick("Link 状态", "Links"), count: dissection.value?.links.length ?? 0 },
  {
    id: "rules",
    label: pick("规则与约束", "Rules"),
    count: (dissection.value?.rules.length ?? 0) + (dissection.value?.constraints.length ?? 0),
  },
  { id: "compliance", label: pick("合规打分卡", "Compliance"), count: compliance.value?.grade ?? "-" },
  { id: "linkml", label: "LinkML" },
]);

const entityColumns = computed<DataListColumn[]>(() => [
  { key: "entity", label: pick("实体", "Entity"), width: "minmax(160px, 1fr)" },
  { key: "type", label: pick("类型", "Type"), width: "110px", nowrap: true },
  { key: "props", label: pick("核心属性 / 摘要", "Properties / Summary"), width: "minmax(220px, 2fr)" },
]);

const linkColumns = computed<DataListColumn[]>(() => [
  { key: "relation", label: pick("实体关系 Link", "Relation"), width: "minmax(220px, 1.8fr)" },
  { key: "status", label: pick("状态", "Status"), width: "110px", align: "right", nowrap: true },
]);

const ruleColumns = computed<DataListColumn[]>(() => [
  { key: "modality", label: pick("模态", "Modality"), width: "100px", nowrap: true },
  { key: "rule", label: pick("业务规则与条件", "Rule & Condition"), width: "minmax(240px, 2fr)" },
]);

const constraintColumns = computed<DataListColumn[]>(() => [
  { key: "severity", label: pick("级别", "Severity"), width: "86px", nowrap: true },
  { key: "target", label: pick("目标实体与属性", "Target"), width: "minmax(180px, 1.4fr)" },
  { key: "expr", label: pick("约束表达式", "Expression"), width: "minmax(130px, 1fr)", align: "right", nowrap: true },
]);

function linkTone(status?: string): BadgeTone {
  switch (status) {
    case "active":
      return "success";
    case "required":
      return "brand";
    case "conditional":
    case "planned":
    case "pending":
      return "warning";
    case "prohibited":
      return "danger";
    default:
      return "neutral";
  }
}

function ruleModalityTone(modality?: string): BadgeTone {
  if (modality === "must_not" || modality === "FORBIDDEN") return "danger";
  return "brand";
}

async function copyJson() {
  if (!dissection.value) return;
  await copyToClipboard(JSON.stringify({ dissection: dissection.value, compliance: compliance.value }, null, 2));
  toast.success(t("copied"));
}
</script>

<template>
  <FluentDrawer
    drawer-id="dissect-dialog"
    :open="open"
    size="lg"
    :title="docDetail?.title || documentTitle || pick('文档本体剖析', 'Document Dissection')"
    @update:open="emit('update:open', $event)"
  >
    <template #header-actions>
      <a
        v-if="sourceUrl"
        :href="sourceUrl"
        target="_blank"
        rel="noopener noreferrer"
        class="f-btn f-btn--subtle f-btn--sm"
      >
        {{ pick("查看原文 ↗", "Open Source ↗") }}
      </a>
      <FluentButton
        v-if="driveFileId"
        size="sm"
        appearance="secondary"
        :loading="downloadDriveAction.loading.value"
        @click="downloadDriveAction.run()"
      >
        {{ pick("下载 Drive 原件", "Download from Drive") }}
      </FluentButton>
      <a
        v-if="driveWebLink"
        :href="driveWebLink"
        target="_blank"
        rel="noopener noreferrer"
        class="f-btn f-btn--subtle f-btn--sm"
      >
        {{ pick("Drive 查看 ↗", "Open Drive ↗") }}
      </a>
      <FluentButton v-if="dissection" size="sm" appearance="subtle" @click="copyJson">
        {{ pick("复制 JSON", "Copy JSON") }}
      </FluentButton>
    </template>

    <FluentEmptyState
      v-if="loadAction.loading.value && !docDetail && !dissection && !compliance"
      :title="pick('正在加载文档内容与本体剖析...', 'Loading Markdown & ontology dissection...')"
    />

    <FluentEmptyState
      v-else-if="!docDetail && !dissection && !compliance && (docError || dissectionError || loadAction.error.value)"
      :title="pick('加载文档剖析结果失败', 'Failed to load document dissection')"
      :description="docError || dissectionError || loadAction.error.value || undefined"
    >
      <template #action>
        <FluentButton appearance="primary" @click="retryDissection">
          {{ pick("重试", "Retry") }}
        </FluentButton>
      </template>
    </FluentEmptyState>

    <div v-else-if="docDetail || (dissection && compliance)" class="f-dissect-body">
      <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('剖析维度', 'Dissection dimensions')" />

      <div v-if="activeTab === 'content'" class="f-dissect-pane">
        <MarkdownViewer
          v-if="docDetail?.markdown"
          :content="docDetail.markdown"
          :title="docDetail.title || documentTitle"
          :format="docFormat"
          :author="docAuthor"
          :source-url="sourceUrl"
          :published-time="docPublishedTime"
          :download-url="markdownDownloadUrl"
          @download="downloadMdAction.run()"
        />
        <FluentEmptyState
          v-else-if="docError"
          :title="pick('加载 Markdown 正文失败', 'Failed to load Markdown content')"
          :description="docError"
        >
          <template #action>
            <FluentButton appearance="primary" @click="retryDissection">
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
        <FluentEmptyState v-else :title="pick('暂无全文内容', 'No document content stored')" />
      </div>

      <div v-else-if="activeTab === 'compliance'" class="f-dissect-pane">
        <ComplianceScorecard v-if="compliance" :report="compliance" :notify-alerts="false" />
        <FluentEmptyState
          v-else-if="dissectionLoading"
          :title="pick('正在计算合规打分卡...', 'Evaluating compliance scorecard...')"
        />
        <FluentEmptyState
          v-else
          :title="pick('暂无法加载合规打分卡', 'Compliance scorecard unavailable')"
          :description="dissectionError || undefined"
        >
          <template #action>
            <FluentButton appearance="primary" @click="retryDissection">
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
      </div>

      <div v-else-if="activeTab === 'entities'" class="f-dissect-pane">
        <FluentDataList
          v-if="dissection"
          :items="dissection.entities"
          :columns="entityColumns"
          :aria-label="pick('剖析实体属性列表', 'Dissected entities list')"
        >
          <template #cell-entity="{ item }">
            <strong>{{ item.name }}</strong>
          </template>
          <template #cell-type="{ item }">
            <FluentBadge tone="brand">{{ item.entity_type }}</FluentBadge>
          </template>
          <template #cell-props="{ item }">
            <div v-if="Object.keys(item.properties || {}).length" class="f-kv-inline">
              <span v-for="(val, key) in item.properties" :key="String(key)" class="f-kv-pair">
                <span class="f-kv-k">{{ key }}:</span>
                <strong>{{ formatPropertyValue(val) }}</strong>
              </span>
            </div>
            <span v-else class="f-ent-summary">{{ item.summary || "-" }}</span>
          </template>
          <template #empty>
            <FluentEmptyState :title="pick('未抽取到实体', 'No entities extracted')" />
          </template>
        </FluentDataList>
        <FluentEmptyState
          v-else-if="dissectionLoading"
          :title="pick('正在加载实体剖析结果...', 'Loading dissected entities...')"
        />
        <FluentEmptyState
          v-else
          :title="pick('暂无法加载实体剖析结果', 'Dissected entities unavailable')"
          :description="dissectionError || undefined"
        >
          <template #action>
            <FluentButton appearance="primary" @click="retryDissection">
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
      </div>

      <div v-else-if="activeTab === 'links'" class="f-dissect-pane">
        <FluentDataList
          v-if="dissection"
          :items="dissection.links"
          :columns="linkColumns"
          :aria-label="pick('有状态关系 Link 列表', 'Stateful links data list')"
        >
          <template #cell-relation="{ item }">
            <div class="f-link-expr">
              <strong>{{ resolveLinkSource(item) }}</strong>
              <code class="f-rel-code">{{ item.relation_type }}</code>
              <strong>{{ resolveLinkTarget(item) }}</strong>
            </div>
            <div v-if="item.condition" class="f-link-cond">IF ({{ item.condition }})</div>
            <div v-if="item.evidence_excerpt" class="f-link-ev">{{ item.evidence_excerpt }}</div>
          </template>
          <template #cell-status="{ item }">
            <FluentBadge :tone="linkTone(item.status)" :strike="item.status === 'deprecated'">
              {{ item.status || "active" }}
            </FluentBadge>
          </template>
          <template #empty>
            <FluentEmptyState :title="pick('未抽取到有状态关系 Link', 'No stateful links extracted')" />
          </template>
        </FluentDataList>
        <FluentEmptyState
          v-else-if="dissectionLoading"
          :title="pick('正在加载关系 Link...', 'Loading stateful links...')"
        />
        <FluentEmptyState
          v-else
          :title="pick('暂无法加载关系 Link', 'Stateful links unavailable')"
          :description="dissectionError || undefined"
        >
          <template #action>
            <FluentButton appearance="primary" @click="retryDissection">
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
      </div>

      <div v-else-if="activeTab === 'linkml'" class="f-dissect-pane">
        <LinkMLModelPanel
          v-if="linkmlModel && documentId"
          :model="linkmlModel"
          :schema-download-url="documentsApi.downloadLinkMLUrl(documentId, 'schema')"
          :data-download-url="documentsApi.downloadLinkMLUrl(documentId, 'data')"
        />
        <FluentEmptyState
          v-else-if="loadLinkmlAction.loading.value"
          :title="pick('正在生成 LinkML 本体定义与数据示例...', 'Generating LinkML schema & data instances...')"
        />
        <FluentEmptyState
          v-else-if="loadLinkmlAction.error.value"
          :title="pick('生成 LinkML 失败', 'Failed to generate LinkML')"
          :description="loadLinkmlAction.error.value"
        >
          <template #action>
            <FluentButton appearance="primary" @click="retryLinkml">
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
        <FluentEmptyState
          v-else
          :title="pick('暂无 LinkML 输出', 'No LinkML model loaded')"
        >
          <template #action>
            <FluentButton appearance="primary" @click="retryLinkml">
              {{ pick("生成 LinkML", "Generate LinkML") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
      </div>

      <div v-else class="f-dissect-pane f-rules-pane">
        <template v-if="dissection">
          <div class="f-sub-block">
            <h3 class="f-sub-title">{{ pick("业务规则", "Business Rules") }} ({{ dissection.rules.length }})</h3>
            <FluentDataList :items="dissection.rules" :columns="ruleColumns" dense>
              <template #cell-modality="{ item }">
                <FluentBadge :tone="ruleModalityTone(item.modality)">
                  {{ item.modality }}
                </FluentBadge>
              </template>
              <template #cell-rule="{ item }">
                <div class="f-rule-title">{{ item.name }}</div>
                <div class="f-rule-expr">
                  <span v-if="item.condition">IF ({{ item.condition }}) ⇒ </span>{{ item.action }}
                </div>
              </template>
              <template #empty>
                <FluentEmptyState :title="pick('未抽取到规则', 'No rules extracted')" />
              </template>
            </FluentDataList>
          </div>

          <div class="f-sub-block">
            <h3 class="f-sub-title">{{ pick("监管与数值约束", "Constraints") }} ({{ dissection.constraints.length }})</h3>
            <FluentDataList :items="dissection.constraints" :columns="constraintColumns" dense>
              <template #cell-severity="{ item }">
                <FluentBadge :tone="item.severity === 'hard' ? 'danger' : 'warning'">
                  {{ item.severity }}
                </FluentBadge>
              </template>
              <template #cell-target="{ item }">
                <div class="f-rule-title">{{ item.target_property }}</div>
                <div class="f-ent-summary">{{ item.target_entity }}</div>
              </template>
              <template #cell-expr="{ item }">
                <code class="f-num">{{ item.operator }} {{ item.value }}</code>
              </template>
              <template #empty>
                <FluentEmptyState :title="pick('未抽取到约束', 'No constraints extracted')" />
              </template>
            </FluentDataList>
          </div>
        </template>
        <FluentEmptyState
          v-else-if="dissectionLoading"
          :title="pick('正在加载规则与约束...', 'Loading rules & constraints...')"
        />
        <FluentEmptyState
          v-else
          :title="pick('暂无法加载规则与约束', 'Rules & constraints unavailable')"
          :description="dissectionError || undefined"
        >
          <template #action>
            <FluentButton appearance="primary" @click="retryDissection">
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
      </div>
    </div>

    <FluentEmptyState
      v-else
      :title="pick('暂无可展示的剖析数据', 'No dissection data available')"
    >
      <template #action>
        <FluentButton appearance="primary" @click="retryDissection">
          {{ pick("重新加载", "Reload") }}
        </FluentButton>
      </template>
    </FluentEmptyState>
  </FluentDrawer>
</template>

<style scoped>
.f-dissect-body,
.f-dissect-pane {
  display: flex;
  flex-direction: column;
  gap: var(--space-l);
  min-width: 0;
  max-width: 100%;
}

.f-kv-inline {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: var(--font-size-200);
}

.f-kv-pair {
  display: inline-flex;
  gap: 4px;
}

.f-kv-k {
  color: var(--color-neutral-foreground-3);
}

.f-ent-summary {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-link-expr {
  font-size: var(--font-size-300);
  line-height: 1.45;
}

.f-rel-code {
  margin-inline: 6px;
}

.f-link-cond {
  margin-top: 4px;
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-status-warning-fg);
}

.f-link-ev {
  margin-top: 4px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  line-height: 1.45;
}

.f-sub-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-sub-title {
  margin: 0;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-2);
}

.f-rule-title {
  font-weight: var(--font-weight-semibold);
}

.f-rule-expr {
  margin-top: 2px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
}
</style>
