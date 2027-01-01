<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ApiError } from "@/api/client";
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
import {
  buildLinkMLSchemaView,
  matchesSchemaQuery,
  type SchemaClassItem,
  type SchemaSlotItem,
} from "@/utils/linkmlSchemaView";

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
const linkmlNotImported = ref(false);
const dissectionLoading = ref(false);
const dissectionError = ref<string | null>(null);
const docError = ref<string | null>(null);

const entityQuery = ref("");
const linkQuery = ref("");
const ruleQuery = ref("");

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

const loadLinkmlAction = useAsyncAction(
  async (docId: string) => {
    linkmlNotImported.value = false;
    try {
      const res = await documentsApi.getLinkML(docId);
      if (props.documentId !== docId) return;
      linkmlModel.value = res;
    } catch (err) {
      if (props.documentId !== docId) return;
      if (err instanceof ApiError && err.status === 404 && err.code === "linkml_not_imported") {
        linkmlModel.value = null;
        linkmlNotImported.value = true;
        return;
      }
      throw err;
    }
  },
  { silentError: true },
);

function retryDissection() {
  if (!props.documentId) return;
  loadAction.run(props.documentId);
  if (!linkmlModel.value && !loadLinkmlAction.loading.value) {
    loadLinkmlAction.run(props.documentId);
  }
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
      linkmlNotImported.value = false;
      dissectionLoading.value = false;
      dissectionError.value = null;
      docError.value = null;
      entityQuery.value = "";
      linkQuery.value = "";
      ruleQuery.value = "";
      loadAction.error.value = null;
      loadLinkmlAction.error.value = null;
      // Eagerly fetch LinkML schema in parallel without blocking Markdown/dissection
      loadAction.run(docId);
      loadLinkmlAction.run(docId);
    }
  },
  { immediate: true },
);

watch(activeTab, (tab) => {
  if (
    tab === "linkml" &&
    props.documentId &&
    !linkmlModel.value &&
    !loadLinkmlAction.loading.value &&
    !loadLinkmlAction.error.value
  ) {
    loadLinkmlAction.run(props.documentId);
  }
});

const schemaView = computed(() => buildLinkMLSchemaView(dissection.value, linkmlModel.value));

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

/* ---------- Filtered views for instant in-tab search ---------- */

const filteredEntities = computed(() => {
  const list = dissection.value?.entities ?? [];
  const q = entityQuery.value;
  if (!q.trim()) return list;
  return list.filter((ent) =>
    matchesSchemaQuery(
      [
        ent.name,
        ent.entity_type,
        ent.summary,
        ...(ent.aliases ?? []),
        ...Object.entries(ent.properties || {}).flatMap(([k, v]) => [k, formatPropertyValue(v)]),
      ],
      q,
    ),
  );
});

function slotMatchesQuery(cls: SchemaClassItem, slot: SchemaSlotItem, q: string): boolean {
  return matchesSchemaQuery(
    [
      cls.name,
      cls.displayName,
      cls.description,
      cls.isA,
      slot.name,
      slot.range,
      slot.description,
      slot.unit,
      slot.pattern,
      slot.minValue,
      slot.maxValue,
      slot.required ? "required" : "",
      slot.identifier ? "identifier" : "",
      slot.multivalued ? "multivalued" : "",
      ...slot.enumValues,
      ...slot.examples,
    ],
    q,
  );
}

const filteredDomainClasses = computed(() => {
  const q = entityQuery.value.trim();
  const classes = schemaView.value.domainClasses;
  if (!q) return classes;
  const out: SchemaClassItem[] = [];
  for (const cls of classes) {
    const classLevelMatch = matchesSchemaQuery(
      [cls.name, cls.displayName, cls.description, cls.isA, ...cls.domainApiNames],
      q,
    );
    if (classLevelMatch) {
      out.push(cls);
    } else {
      const matchedSlots = cls.slots.filter((s) => slotMatchesQuery(cls, s, q));
      if (matchedSlots.length > 0) {
        out.push({ ...cls, slots: matchedSlots });
      }
    }
  }
  return out;
});

const filteredEnums = computed(() => {
  const q = entityQuery.value.trim();
  const enums = schemaView.value.enums;
  if (!q) return enums;
  return enums.filter((en) =>
    matchesSchemaQuery(
      [
        en.name,
        en.description,
        ...en.values.flatMap((v) => [v.text, v.description, v.meaning]),
      ],
      q,
    ),
  );
});

const hasAnyEntityOrSchema = computed(
  () =>
    (dissection.value?.entities.length ?? 0) > 0 ||
    schemaView.value.domainClasses.length > 0 ||
    schemaView.value.enums.length > 0 ||
    schemaView.value.boilerplateClasses.length > 0,
);

const hasFilteredEntityOrSchema = computed(
  () =>
    filteredEntities.value.length > 0 ||
    filteredDomainClasses.value.length > 0 ||
    filteredEnums.value.length > 0,
);

const filteredLinks = computed(() => {
  const list = dissection.value?.links ?? [];
  const q = linkQuery.value;
  if (!q.trim()) return list;
  return list.filter((item) =>
    matchesSchemaQuery(
      [
        resolveLinkSource(item),
        item.relation_type,
        resolveLinkTarget(item),
        item.status,
        item.condition,
        item.evidence_excerpt,
      ],
      q,
    ),
  );
});

const filteredSchemaRelations = computed(() => {
  const list = schemaView.value.domainRelations;
  const q = linkQuery.value;
  if (!q.trim()) return list;
  return list.filter((rel) =>
    matchesSchemaQuery(
      [rel.sourceClass, rel.slotName, rel.targetClass, rel.cardinality, rel.description],
      q,
    ),
  );
});

const boilerplateRelations = computed(() =>
  schemaView.value.relations.filter((r) => r.isBoilerplate),
);

const hasAnyLinkOrRelation = computed(
  () =>
    (dissection.value?.links.length ?? 0) > 0 ||
    schemaView.value.domainRelations.length > 0 ||
    boilerplateRelations.value.length > 0,
);

const filteredRules = computed(() => {
  const list = dissection.value?.rules ?? [];
  const q = ruleQuery.value;
  if (!q.trim()) return list;
  return list.filter((r) =>
    matchesSchemaQuery([r.name, r.modality, r.rule_type, r.condition, r.action, r.evidence_excerpt], q),
  );
});

const filteredConstraints = computed(() => {
  const list = dissection.value?.constraints ?? [];
  const q = ruleQuery.value;
  if (!q.trim()) return list;
  return list.filter((c) =>
    matchesSchemaQuery(
      [c.name, c.constraint_type, c.target_entity, c.target_property, c.operator, c.value, c.severity, c.expression],
      q,
    ),
  );
});

function normText(val?: string | null): string {
  return String(val ?? "").trim().toLowerCase().replace(/\s+/g, " ");
}

function normNumericValue(val: string): string {
  const cleaned = val.trim().replace(/\s+/g, " ");
  const numMatch = cleaned.match(/^(-?\d+(?:\.\d+)?)/);
  if (numMatch && numMatch[1]) {
    const n = Number(numMatch[1]);
    if (Number.isFinite(n)) return String(n);
  }
  return cleaned.toLowerCase();
}

const dedupedSchemaRules = computed(() => {
  const docRules = dissection.value?.rules ?? [];
  if (!docRules.length) return schemaView.value.rules;

  const titleSet = new Set<string>();
  for (const dr of docRules) {
    const nt = normText(dr.name);
    if (nt) titleSet.add(nt);
  }

  return schemaView.value.rules.filter((sr) => {
    const srTitle = normText(sr.title);
    if (srTitle && titleSet.has(srTitle)) return false;
    // Also match when BE persisted rule under "<class_name>: <title>"
    if (srTitle && sr.sourceLabel && sr.sourceLabel !== "schema") {
      const qualified = normText(`${sr.sourceLabel}: ${sr.title}`);
      if (titleSet.has(qualified)) return false;
    }
    return true;
  });
});

const dedupedSchemaConstraints = computed(() => {
  const docConstraints = dissection.value?.constraints ?? [];
  if (!docConstraints.length) return schemaView.value.constraints;

  return schemaView.value.constraints.filter((sc) => {
    const dotIdx = sc.title.indexOf(".");
    const clsName = dotIdx >= 0 ? normText(sc.title.slice(0, dotIdx)) : normText(sc.sourceLabel);
    const propName = dotIdx >= 0 ? normText(sc.title.slice(dotIdx + 1)) : normText(sc.title);
    const exprNorm = normText(sc.expression);

    const matched = docConstraints.some((dc) => {
      const dcEnt = normText(dc.target_entity);
      const dcProp = normText(dc.target_property);
      const dcOp = normText(dc.operator);
      const dcType = normText(dc.constraint_type);
      const dcVal = normText(dc.value);
      const dcExpr = normText(dc.expression);
      const dcName = normText(dc.name);

      if (dcEnt === clsName && dcProp === propName) {
        if (sc.constraintType === "required") {
          return dcType === "required" || dcOp === "required";
        }
        if (sc.constraintType === "min") {
          if (dcOp !== ">=" && dcOp !== "≥") return false;
          const scNum = normNumericValue(sc.expression.replace(/^>=\s*/, ""));
          return !dcVal || normNumericValue(dcVal) === scNum;
        }
        if (sc.constraintType === "max") {
          if (dcOp !== "<=" && dcOp !== "≤") return false;
          const scNum = normNumericValue(sc.expression.replace(/^<=\s*/, ""));
          return !dcVal || normNumericValue(dcVal) === scNum;
        }
        if (sc.constraintType === "pattern") {
          const rawPat = normText(sc.expression.replace(/^\/|\/$/g, ""));
          return dcType === "pattern" && (!dcVal || dcVal === rawPat);
        }
        if (sc.constraintType === "enum") {
          return dcType === "enum" || dcOp === "in";
        }
        if (sc.constraintType === "expression") {
          return Boolean(exprNorm) && (dcExpr === exprNorm || dcVal === exprNorm || dcName.includes(exprNorm.slice(0, 40)));
        }
        if (sc.constraintType === "equals") {
          return dcExpr === exprNorm || dcVal === exprNorm;
        }
      }

      if (exprNorm && dcExpr && dcExpr === `${propName} ${exprNorm}`) {
        return true;
      }
      return false;
    });

    return !matched;
  });
});

const filteredSchemaRules = computed(() => {
  const list = dedupedSchemaRules.value;
  const q = ruleQuery.value;
  if (!q.trim()) return list;
  return list.filter((r) =>
    matchesSchemaQuery([r.title, r.sourceLabel, r.constraintType, r.description, r.expression], q),
  );
});

const filteredSchemaConstraints = computed(() => {
  const list = dedupedSchemaConstraints.value;
  const q = ruleQuery.value;
  if (!q.trim()) return list;
  return list.filter((c) =>
    matchesSchemaQuery([c.title, c.sourceLabel, c.constraintType, c.description, c.expression], q),
  );
});

const hasAnyRuleOrConstraint = computed(
  () =>
    (dissection.value?.rules.length ?? 0) > 0 ||
    (dissection.value?.constraints.length ?? 0) > 0 ||
    dedupedSchemaRules.value.length > 0 ||
    dedupedSchemaConstraints.value.length > 0,
);

const hasFilteredRuleOrConstraint = computed(
  () =>
    filteredRules.value.length > 0 ||
    filteredConstraints.value.length > 0 ||
    filteredSchemaRules.value.length > 0 ||
    filteredSchemaConstraints.value.length > 0,
);

/* ---------- Tabs & Columns ---------- */

const tabs = computed<PivotTab[]>(() => {
  const entityCount = (dissection.value?.entities.length ?? 0) + schemaView.value.domainClasses.length;
  const linkCount = (dissection.value?.links.length ?? 0) + schemaView.value.domainRelations.length;
  const ruleCount =
    (dissection.value?.rules.length ?? 0) +
    (dissection.value?.constraints.length ?? 0) +
    dedupedSchemaRules.value.length +
    dedupedSchemaConstraints.value.length;
  const linkmlCount =
    schemaView.value.domainClasses.length > 0 ? schemaView.value.domainClasses.length : undefined;

  return [
    { id: "content", label: pick("Markdown 全文", "Markdown"), count: docDetail.value?.markdown?.length ?? 0 },
    { id: "entities", label: pick("实体与属性", "Entities"), count: entityCount },
    { id: "links", label: pick("Link 状态", "Links"), count: linkCount },
    { id: "rules", label: pick("规则与约束", "Rules"), count: ruleCount },
    { id: "compliance", label: pick("合规打分卡", "Compliance"), count: compliance.value?.grade ?? "-" },
    { id: "linkml", label: "LinkML", count: linkmlCount },
  ];
});

const entityColumns = computed<DataListColumn[]>(() => [
  { key: "entity", label: pick("实体", "Entity"), width: "minmax(160px, 1fr)" },
  { key: "type", label: pick("类型", "Type"), width: "110px", nowrap: true },
  { key: "props", label: pick("核心属性 / 摘要", "Properties / Summary"), width: "minmax(220px, 2fr)" },
]);

const linkColumns = computed<DataListColumn[]>(() => [
  { key: "relation", label: pick("实体关系 Link", "Relation"), width: "minmax(220px, 1.8fr)" },
  { key: "status", label: pick("状态", "Status"), width: "110px", align: "right", nowrap: true },
]);

const schemaRelationColumns = computed<DataListColumn[]>(() => [
  { key: "relation", label: pick("模型关系 (LinkType)", "Model Relation"), width: "minmax(220px, 1.8fr)" },
  { key: "cardinality", label: pick("基数", "Cardinality"), width: "92px", align: "right", nowrap: true },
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

const schemaRuleColumns = computed<DataListColumn[]>(() => [
  { key: "source", label: pick("来源", "Source"), width: "130px", nowrap: true },
  { key: "rule", label: pick("Schema 规则定义", "Rule Definition"), width: "minmax(240px, 2fr)" },
]);

const schemaConstraintColumns = computed<DataListColumn[]>(() => [
  { key: "kind", label: pick("类型", "Type"), width: "92px", nowrap: true },
  { key: "target", label: pick("目标字段 (Class.slot)", "Target"), width: "minmax(170px, 1.3fr)" },
  { key: "expr", label: pick("约束表达式", "Expression"), width: "minmax(160px, 1.4fr)", align: "right" },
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

function schemaConstraintTone(constraintType: string): BadgeTone {
  switch (constraintType) {
    case "required":
      return "brand";
    case "min":
    case "max":
    case "pattern":
    case "equals":
    case "expression":
      return "warning";
    case "enum":
      return "info";
    default:
      return "neutral";
  }
}

function hasSlotConstraints(slot: SchemaSlotItem): boolean {
  return Boolean(
    slot.identifier ||
      slot.required ||
      slot.multivalued ||
      slot.minValue !== null ||
      slot.maxValue !== null ||
      slot.pattern ||
      slot.equalsConstraint ||
      slot.unit ||
      slot.enumValues.length > 0,
  );
}

async function copyJson() {
  if (!dissection.value && !linkmlModel.value) return;
  const view = schemaView.value;
  const payload = {
    dissection: dissection.value,
    object_types:
      dissection.value?.object_types?.length
        ? dissection.value.object_types
        : view.domainClasses,
    link_types:
      dissection.value?.link_types?.length
        ? dissection.value.link_types
        : view.domainRelations,
    enums: dissection.value?.enums?.length ? dissection.value.enums : view.enums,
    schema_rules:
      dissection.value?.schema_rules?.length
        ? dissection.value.schema_rules
        : dedupedSchemaRules.value,
    schema_constraints: dedupedSchemaConstraints.value,
    schema_source: view.schemaSource,
    compliance: compliance.value,
  };
  await copyToClipboard(JSON.stringify(payload, null, 2));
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
        class="f-link-btn is-sm"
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
        class="f-link-btn is-sm"
      >
        {{ pick("Drive 查看 ↗", "Open Drive ↗") }}
      </a>
      <FluentButton v-if="dissection || linkmlModel" size="sm" appearance="subtle" @click="copyJson">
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

    <div v-else-if="docDetail || dissection || linkmlModel" class="f-dissect-body">
      <FluentPivot v-model="activeTab" :tabs="tabs" :aria-label="pick('剖析维度', 'Dissection dimensions')" />

      <!-- Markdown Tab -->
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

      <!-- Compliance Tab -->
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

      <!-- Entities & Schema Classes / Slots / Enums Tab -->
      <div v-else-if="activeTab === 'entities'" class="f-dissect-pane">
        <template v-if="dissection || linkmlModel">
          <div class="f-dissect-toolbar">
            <div class="f-dissect-summary" role="status">
              <span v-if="schemaView.hasImportedLinkml" class="f-summary-tag">
                {{ pick("已导入 Schema", "Imported Schema") }}
              </span>
              <span class="f-summary-item">
                {{ pick("类定义", "Classes") }}
                <strong class="f-num">{{ schemaView.domainClasses.length }}</strong>
              </span>
              <span class="f-summary-sep" aria-hidden="true">·</span>
              <span class="f-summary-item">
                {{ pick("槽位", "Slots") }}
                <strong class="f-num">{{ schemaView.totalSlotCount }}</strong>
              </span>
              <span class="f-summary-sep" aria-hidden="true">·</span>
              <span class="f-summary-item">
                {{ pick("枚举", "Enums") }}
                <strong class="f-num">{{ schemaView.enums.length }}</strong>
              </span>
              <template v-if="(dissection?.entities.length ?? 0) > 0">
                <span class="f-summary-sep" aria-hidden="true">·</span>
                <span class="f-summary-item">
                  {{ pick("实例", "Instances") }}
                  <strong class="f-num">{{ dissection?.entities.length ?? 0 }}</strong>
                </span>
              </template>
              <span v-if="loadLinkmlAction.loading.value" class="f-summary-loading">
                {{ pick("同步 Schema…", "Loading schema…") }}
              </span>
            </div>

            <div class="f-dissect-search">
              <input
                v-model="entityQuery"
                type="search"
                enterkeyhint="search"
                class="f-input f-search-input"
                :aria-label="pick('筛选实体、类、槽位或枚举', 'Filter entities, classes, slots, or enums')"
                :placeholder="pick('搜索类 / 槽位 / 类型 / 枚举值…', 'Filter classes, slots, ranges, enums…')"
              />
            </div>
          </div>

          <FluentEmptyState
            v-if="!hasAnyEntityOrSchema && !loadLinkmlAction.loading.value"
            :title="pick('未抽取到实体或模型类', 'No entities or schema classes found')"
          />

          <FluentEmptyState
            v-else-if="entityQuery.trim() && !hasFilteredEntityOrSchema"
            :title="pick('没有匹配的实体、类或枚举', 'No matching entities, classes, or enums')"
          >
            <template #action>
              <FluentButton size="sm" appearance="subtle" @click="entityQuery = ''">
                {{ pick("清空筛选", "Clear filter") }}
              </FluentButton>
            </template>
          </FluentEmptyState>

          <template v-else>
            <!-- Instance Entities -->
            <section v-if="filteredEntities.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("实例实体", "Instance Entities") }}
                <span class="f-count-inline">({{ filteredEntities.length }})</span>
              </h3>
              <FluentDataList
                :items="filteredEntities"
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
              </FluentDataList>
            </section>

            <!-- Domain Schema Classes & Slots -->
            <section v-if="filteredDomainClasses.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("模型类与属性", "Model Classes & Attributes") }}
                <span class="f-count-inline">({{ filteredDomainClasses.length }})</span>
              </h3>

              <div class="f-schema-class-list">
                <article
                  v-for="cls in filteredDomainClasses"
                  :key="cls.name"
                  class="f-schema-class-item"
                >
                  <header class="f-schema-class-head">
                    <div class="f-schema-class-title">
                      <code class="f-class-name">{{ cls.name }}</code>
                      <FluentBadge v-if="cls.isA" tone="neutral">is_a: {{ cls.isA }}</FluentBadge>
                      <FluentBadge v-if="cls.abstract" tone="warning">abstract</FluentBadge>
                      <span v-if="cls.instanceCount > 0" class="f-ent-summary f-num">
                        {{ pick(`实例 ${cls.instanceCount}`, `${cls.instanceCount} instances`) }}
                      </span>
                    </div>
                    <span class="f-ent-summary f-num">
                      {{ pick(`${cls.slots.length} 槽位`, `${cls.slots.length} slots`) }}
                    </span>
                  </header>

                  <p v-if="cls.description" class="f-class-desc">{{ cls.description }}</p>

                  <div
                    v-if="cls.slots.length > 0"
                    class="f-slot-table-wrap"
                    role="region"
                    tabindex="0"
                    :aria-label="pick(`${cls.name} 槽位定义`, `${cls.name} slot definitions`)"
                  >
                    <table class="f-slot-table">
                      <thead>
                        <tr>
                          <th scope="col">{{ pick("槽位", "Slot") }}</th>
                          <th scope="col">{{ pick("类型 / 范围", "Range") }}</th>
                          <th scope="col">{{ pick("约束", "Constraints") }}</th>
                          <th scope="col">{{ pick("说明", "Description") }}</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="slot in cls.slots" :key="`${cls.name}-${slot.name}`">
                          <th scope="row" class="f-slot-name-cell">
                            <code class="f-mono-id">{{ slot.name }}</code>
                          </th>
                          <td :data-label="pick('类型 / 范围', 'Range')">
                            <code class="f-range-code" :class="{ 'is-rel': slot.isRelation }">
                              {{ slot.range }}
                            </code>
                          </td>
                          <td :data-label="pick('约束', 'Constraints')">
                            <div v-if="hasSlotConstraints(slot)" class="f-constraint-chips">
                              <FluentBadge v-if="slot.identifier" tone="brand">identifier</FluentBadge>
                              <FluentBadge v-if="slot.required" tone="brand">required</FluentBadge>
                              <FluentBadge v-if="slot.multivalued" tone="neutral">multivalued</FluentBadge>
                              <code v-if="slot.minValue !== null" class="f-constraint-code">&gt;= {{ slot.minValue }}</code>
                              <code v-if="slot.maxValue !== null" class="f-constraint-code">&lt;= {{ slot.maxValue }}</code>
                              <code v-if="slot.unit" class="f-constraint-code">{{ slot.unit }}</code>
                              <code v-if="slot.pattern" class="f-constraint-code">/{{ slot.pattern }}/</code>
                              <code v-if="slot.equalsConstraint" class="f-constraint-code">{{ slot.equalsConstraint }}</code>
                              <span
                                v-if="slot.enumValues.length > 0"
                                class="f-enum-inline"
                                :title="slot.enumValues.join(' | ')"
                              >
                                <code
                                  v-for="ev in slot.enumValues.slice(0, 5)"
                                  :key="ev"
                                  class="f-enum-chip"
                                >
                                  {{ ev }}
                                </code>
                                <span v-if="slot.enumValues.length > 5" class="f-ent-summary f-num">
                                  +{{ slot.enumValues.length - 5 }}
                                </span>
                              </span>
                            </div>
                            <span v-else class="f-ent-summary">-</span>
                          </td>
                          <td :data-label="pick('说明', 'Description')" class="f-slot-desc-cell">
                            <span>{{ slot.description || "-" }}</span>
                            <div v-if="slot.examples.length > 0" class="f-slot-examples">
                              {{ pick("示例", "e.g.") }}: <code>{{ slot.examples.slice(0, 3).join(", ") }}</code>
                            </div>
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <p v-else class="f-ent-summary f-no-slots">
                    {{ pick("未声明字段槽位", "No slots declared") }}
                  </p>
                </article>
              </div>
            </section>

            <!-- Standalone Enums -->
            <section v-if="filteredEnums.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("枚举定义", "Enums") }}
                <span class="f-count-inline">({{ filteredEnums.length }})</span>
              </h3>
              <div class="f-enum-list">
                <div v-for="en in filteredEnums" :key="en.name" class="f-enum-row">
                  <div class="f-enum-head">
                    <code class="f-class-name">{{ en.name }}</code>
                    <span class="f-ent-summary f-num">
                      {{ pick(`${en.values.length} 值`, `${en.values.length} values`) }}
                    </span>
                  </div>
                  <p v-if="en.description" class="f-class-desc">{{ en.description }}</p>
                  <div v-if="en.values.length > 0" class="f-enum-values">
                    <span
                      v-for="val in en.values"
                      :key="val.text"
                      class="f-enum-val-item"
                      :title="val.meaning || val.description || undefined"
                    >
                      <code class="f-enum-chip">{{ val.text }}</code>
                      <span v-if="val.description" class="f-enum-val-desc">{{ val.description }}</span>
                    </span>
                  </div>
                </div>
              </div>
            </section>

            <!-- Collapsed Boilerplate Container Classes -->
            <details
              v-if="schemaView.boilerplateClasses.length > 0 && !entityQuery.trim()"
              class="f-boilerplate-details"
            >
              <summary class="f-boilerplate-summary">
                {{
                  pick(
                    `辅助容器类 (${schemaView.boilerplateClasses.length})`,
                    `Boilerplate container classes (${schemaView.boilerplateClasses.length})`,
                  )
                }}
              </summary>
              <div class="f-boilerplate-list">
                <div
                  v-for="bcls in schemaView.boilerplateClasses"
                  :key="bcls.name"
                  class="f-boilerplate-item"
                >
                  <div class="f-schema-class-title">
                    <code class="f-mono-id">{{ bcls.name }}</code>
                    <span class="f-ent-summary f-num">
                      {{ pick(`${bcls.slots.length} 槽位`, `${bcls.slots.length} slots`) }}
                    </span>
                  </div>
                  <span v-if="bcls.description" class="f-ent-summary">{{ bcls.description }}</span>
                </div>
              </div>
            </details>
          </template>
        </template>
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

      <!-- Links & Schema LinkTypes Tab -->
      <div v-else-if="activeTab === 'links'" class="f-dissect-pane">
        <template v-if="dissection || linkmlModel">
          <div class="f-dissect-toolbar">
            <div class="f-dissect-summary" role="status">
              <span class="f-summary-item">
                {{ pick("关系定义", "LinkTypes") }}
                <strong class="f-num">{{ schemaView.domainRelations.length }}</strong>
              </span>
              <template v-if="(dissection?.links.length ?? 0) > 0">
                <span class="f-summary-sep" aria-hidden="true">·</span>
                <span class="f-summary-item">
                  {{ pick("实例关系", "Links") }}
                  <strong class="f-num">{{ dissection?.links.length ?? 0 }}</strong>
                </span>
              </template>
              <span v-if="loadLinkmlAction.loading.value" class="f-summary-loading">
                {{ pick("同步 Schema…", "Loading schema…") }}
              </span>
            </div>

            <div class="f-dissect-search">
              <input
                v-model="linkQuery"
                type="search"
                class="f-input f-search-input"
                :aria-label="pick('筛选关系或 LinkType', 'Filter links or LinkTypes')"
                :placeholder="pick('搜索源类 / 关系 / 目标类…', 'Filter source, relation, target…')"
              />
            </div>
          </div>

          <FluentEmptyState
            v-if="!hasAnyLinkOrRelation && !loadLinkmlAction.loading.value"
            :title="pick('未抽取到关系或 LinkType 定义', 'No stateful links or LinkTypes found')"
          />

          <FluentEmptyState
            v-else-if="linkQuery.trim() && filteredLinks.length === 0 && filteredSchemaRelations.length === 0"
            :title="pick('没有匹配的关系定义', 'No matching links or relations')"
          >
            <template #action>
              <FluentButton size="sm" appearance="subtle" @click="linkQuery = ''">
                {{ pick("清空筛选", "Clear filter") }}
              </FluentButton>
            </template>
          </FluentEmptyState>

          <template v-else>
            <section v-if="filteredLinks.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("实例关系", "Instance Links") }}
                <span class="f-count-inline">({{ filteredLinks.length }})</span>
              </h3>
              <FluentDataList
                :items="filteredLinks"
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
              </FluentDataList>
            </section>

            <section v-if="filteredSchemaRelations.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("模型关系定义 (LinkType)", "Model Relations (LinkType)") }}
                <span class="f-count-inline">({{ filteredSchemaRelations.length }})</span>
              </h3>
              <FluentDataList
                :items="filteredSchemaRelations"
                :columns="schemaRelationColumns"
                row-key="id"
                dense
                :aria-label="pick('模型关系定义列表', 'Model relation definitions')"
              >
                <template #cell-relation="{ item }">
                  <div class="f-link-expr">
                    <code class="f-mono-id">{{ item.sourceClass }}</code>
                    <span class="f-arrow" aria-hidden="true">→</span>
                    <code class="f-rel-code">{{ item.slotName }}</code>
                    <span class="f-arrow" aria-hidden="true">→</span>
                    <code class="f-mono-id">{{ item.targetClass }}</code>
                  </div>
                  <div v-if="item.description" class="f-link-ev">{{ item.description }}</div>
                  <div v-if="item.instanceCount > 0" class="f-ent-summary f-num">
                    {{ pick(`实例 ${item.instanceCount}`, `${item.instanceCount} instances`) }}
                  </div>
                </template>
                <template #cell-cardinality="{ item }">
                  <FluentBadge tone="neutral">
                    <span class="f-mono-badge">{{ item.cardinality }}</span>
                  </FluentBadge>
                </template>
              </FluentDataList>
            </section>

            <details
              v-if="boilerplateRelations.length > 0 && !linkQuery.trim()"
              class="f-boilerplate-details"
            >
              <summary class="f-boilerplate-summary">
                {{
                  pick(
                    `辅助容器关系 (${boilerplateRelations.length})`,
                    `Boilerplate container relations (${boilerplateRelations.length})`,
                  )
                }}
              </summary>
              <div class="f-boilerplate-list">
                <div
                  v-for="brel in boilerplateRelations"
                  :key="brel.id"
                  class="f-boilerplate-item"
                >
                  <code class="f-mono-id">
                    {{ brel.sourceClass }} → {{ brel.slotName }} → {{ brel.targetClass }}
                  </code>
                  <span class="f-ent-summary f-num">{{ brel.cardinality }}</span>
                </div>
              </div>
            </details>
          </template>
        </template>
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

      <!-- LinkML Tab -->
      <div v-else-if="activeTab === 'linkml'" class="f-dissect-pane">
        <LinkMLModelPanel
          v-if="linkmlModel && documentId"
          :model="linkmlModel"
          :schema-download-url="documentsApi.downloadLinkMLUrl(documentId, 'schema')"
          :data-download-url="documentsApi.downloadLinkMLUrl(documentId, 'data')"
        />
        <FluentEmptyState
          v-else-if="loadLinkmlAction.loading.value"
          :title="pick('正在加载 LinkML 本体定义...', 'Loading LinkML schema & data instances...')"
        />
        <FluentEmptyState
          v-else-if="linkmlNotImported"
          :title="pick('尚未从 Google Drive 同步导入 LinkML 模型', 'LinkML model not imported from Google Drive')"
          :description="pick('本地不自动生成 LinkML 模型定义文件，请前往「文档源 → Drive 同步」执行「同步 LinkML」后查看。', 'doc-tor does not generate LinkML YAML locally. Sync a valid LinkML file from Google Drive to inspect it here.')"
        />
        <FluentEmptyState
          v-else-if="loadLinkmlAction.error.value"
          :title="pick('加载 LinkML 失败', 'Failed to load LinkML')"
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
              {{ pick("加载 LinkML", "Load LinkML") }}
            </FluentButton>
          </template>
        </FluentEmptyState>
      </div>

      <!-- Rules & Constraints Tab -->
      <div v-else class="f-dissect-pane f-rules-pane">
        <template v-if="dissection || linkmlModel">
          <div class="f-dissect-toolbar">
            <div class="f-dissect-summary" role="status">
              <span class="f-summary-item">
                {{ pick("规则", "Rules") }}
                <strong class="f-num">{{ (dissection?.rules.length ?? 0) + dedupedSchemaRules.length }}</strong>
              </span>
              <span class="f-summary-sep" aria-hidden="true">·</span>
              <span class="f-summary-item">
                {{ pick("约束", "Constraints") }}
                <strong class="f-num">
                  {{ (dissection?.constraints.length ?? 0) + dedupedSchemaConstraints.length }}
                </strong>
              </span>
              <span v-if="loadLinkmlAction.loading.value" class="f-summary-loading">
                {{ pick("同步 Schema…", "Loading schema…") }}
              </span>
            </div>

            <div class="f-dissect-search">
              <input
                v-model="ruleQuery"
                type="search"
                class="f-input f-search-input"
                :aria-label="pick('筛选规则与约束', 'Filter rules and constraints')"
                :placeholder="pick('搜索规则 / 字段 / 约束表达式…', 'Filter rules, fields, expressions…')"
              />
            </div>
          </div>

          <FluentEmptyState
            v-if="!hasAnyRuleOrConstraint && !loadLinkmlAction.loading.value"
            :title="pick('未抽取到规则或约束', 'No rules or constraints found')"
          />

          <FluentEmptyState
            v-else-if="ruleQuery.trim() && !hasFilteredRuleOrConstraint"
            :title="pick('没有匹配的规则或约束', 'No matching rules or constraints')"
          >
            <template #action>
              <FluentButton size="sm" appearance="subtle" @click="ruleQuery = ''">
                {{ pick("清空筛选", "Clear filter") }}
              </FluentButton>
            </template>
          </FluentEmptyState>

          <template v-else>
            <section v-if="filteredRules.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("业务规则", "Business Rules") }}
                <span class="f-count-inline">({{ filteredRules.length }})</span>
              </h3>
              <FluentDataList :items="filteredRules" :columns="ruleColumns" dense>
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
              </FluentDataList>
            </section>

            <section v-if="filteredConstraints.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("监管与数值约束", "Constraints") }}
                <span class="f-count-inline">({{ filteredConstraints.length }})</span>
              </h3>
              <FluentDataList :items="filteredConstraints" :columns="constraintColumns" dense>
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
              </FluentDataList>
            </section>

            <section v-if="filteredSchemaRules.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("Schema 规则", "Schema Rules") }}
                <span class="f-count-inline">({{ filteredSchemaRules.length }})</span>
              </h3>
              <FluentDataList
                :items="filteredSchemaRules"
                :columns="schemaRuleColumns"
                row-key="id"
                dense
                :aria-label="pick('Schema 规则列表', 'Schema rules list')"
              >
                <template #cell-source="{ item }">
                  <FluentBadge tone="neutral">
                    <span class="f-mono-badge">{{ item.sourceLabel }}</span>
                  </FluentBadge>
                </template>
                <template #cell-rule="{ item }">
                  <div class="f-rule-title">{{ item.title }}</div>
                  <div v-if="item.expression" class="f-rule-expr f-mono-expr">{{ item.expression }}</div>
                  <div v-if="item.description" class="f-ent-summary">{{ item.description }}</div>
                </template>
              </FluentDataList>
            </section>

            <section v-if="filteredSchemaConstraints.length > 0" class="f-sub-block">
              <h3 class="f-sub-title">
                {{ pick("Schema 约束与枚举值域", "Schema Constraints & Enums") }}
                <span class="f-count-inline">({{ filteredSchemaConstraints.length }})</span>
              </h3>
              <FluentDataList
                :items="filteredSchemaConstraints"
                :columns="schemaConstraintColumns"
                row-key="id"
                dense
                :aria-label="pick('Schema 字段约束列表', 'Schema slot constraints list')"
              >
                <template #cell-kind="{ item }">
                  <FluentBadge :tone="schemaConstraintTone(item.constraintType)">
                    {{ item.constraintType }}
                  </FluentBadge>
                </template>
                <template #cell-target="{ item }">
                  <code class="f-mono-id">{{ item.title }}</code>
                  <div v-if="item.description" class="f-ent-summary">{{ item.description }}</div>
                </template>
                <template #cell-expr="{ item }">
                  <code class="f-mono-expr f-num">{{ item.expression }}</code>
                </template>
              </FluentDataList>
            </section>
          </template>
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

/* Calm, hairline-free toolbar strip */
.f-dissect-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s) var(--space-m);
  flex-wrap: wrap;
  padding: 8px 12px;
  border-radius: var(--radius-large);
  background: var(--color-neutral-background-2);
}

.f-dissect-summary {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-summary-item strong {
  color: var(--color-neutral-foreground-1);
  font-weight: var(--font-weight-semibold);
}

.f-summary-sep {
  color: var(--color-neutral-foreground-4);
}

.f-summary-tag {
  padding: 1px 7px;
  border-radius: var(--radius-circular);
  background: var(--color-status-info-bg);
  color: var(--color-status-info-fg);
  font-weight: var(--font-weight-medium);
}

.f-summary-loading {
  color: var(--color-brand-foreground-1);
  font-size: var(--font-size-200);
}

.f-dissect-search {
  flex: 1 1 200px;
  max-width: 300px;
  min-width: 160px;
}

.f-search-input {
  min-height: 28px;
  padding: 4px 10px;
  font-size: var(--font-size-200);
}

.f-num {
  font-variant-numeric: tabular-nums;
}

.f-mono-id,
.f-mono-badge,
.f-mono-expr {
  font-family: var(--font-family-mono);
}

.f-mono-badge {
  font-size: var(--font-size-100);
  font-weight: var(--font-weight-medium);
}

.f-mono-expr {
  font-size: var(--font-size-200);
  overflow-wrap: anywhere;
}

.f-count-inline {
  font-weight: var(--font-weight-regular);
  color: var(--color-neutral-foreground-3);
  font-variant-numeric: tabular-nums;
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
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  font-size: var(--font-size-300);
  line-height: 1.45;
}

.f-arrow {
  color: var(--color-neutral-foreground-4);
  font-size: var(--font-size-200);
}

.f-rel-code {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-200);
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

/* Flat hairline-separated Schema Classes & Slot Table */
.f-schema-class-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-m);
}

.f-schema-class-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: var(--space-m);
  border-bottom: 1px solid var(--color-neutral-stroke-2);
}

.f-schema-class-item:last-child {
  border-bottom-color: transparent;
  padding-bottom: 0;
}

.f-schema-class-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-schema-class-title {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.f-class-name {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  background: var(--color-neutral-background-3);
  padding: 2px 7px;
  border-radius: var(--radius-medium);
}

.f-class-desc {
  margin: 0;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  line-height: 1.45;
}

.f-no-slots {
  margin: 2px 0 0;
}

/* Semantic responsive slot table with container queries */
.f-slot-table-wrap {
  container-type: inline-size;
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
  margin-top: 2px;
}

.f-slot-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--font-size-200);
}

.f-slot-table thead th {
  text-align: left;
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
  padding: 6px 8px;
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  white-space: nowrap;
}

.f-slot-table tbody tr {
  border-bottom: 1px solid var(--color-neutral-stroke-3);
}

.f-slot-table tbody tr:last-child {
  border-bottom-color: transparent;
}

.f-slot-table tbody th,
.f-slot-table tbody td {
  padding: 7px 8px;
  vertical-align: top;
  text-align: left;
  color: var(--color-neutral-foreground-1);
}

.f-slot-name-cell {
  font-weight: var(--font-weight-medium);
  white-space: nowrap;
}

.f-range-code {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  background: var(--color-neutral-background-3);
  padding: 1px 6px;
  border-radius: var(--radius-small);
  white-space: nowrap;
}

.f-range-code.is-rel {
  background: var(--color-status-info-bg);
  color: var(--color-status-info-fg);
}

.f-constraint-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.f-constraint-code {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-100);
  color: var(--color-neutral-foreground-2);
  background: var(--color-neutral-background-3);
  padding: 1px 5px;
  border-radius: var(--radius-small);
  white-space: nowrap;
}

.f-enum-inline {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px;
}

.f-enum-chip {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-100);
  padding: 1px 5px;
  border-radius: var(--radius-small);
  background: var(--color-neutral-background-4);
  color: var(--color-neutral-foreground-1);
}

.f-slot-desc-cell {
  color: var(--color-neutral-foreground-2);
  line-height: 1.45;
  min-width: 120px;
}

.f-slot-examples {
  margin-top: 3px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

@container (width < 560px) {
  .f-slot-table,
  .f-slot-table tbody,
  .f-slot-table tr,
  .f-slot-table th,
  .f-slot-table td {
    display: block;
    width: 100%;
  }

  .f-slot-table thead {
    display: none;
  }

  .f-slot-table tbody tr {
    padding: 8px 0;
  }

  .f-slot-table tbody th,
  .f-slot-table tbody td {
    padding: 2px 0;
    white-space: normal;
  }

  .f-slot-table tbody td::before {
    content: attr(data-label) ": ";
    color: var(--color-neutral-foreground-3);
    font-weight: var(--font-weight-medium);
    margin-right: 4px;
  }

  .f-slot-desc-cell {
    min-width: 0;
  }
}

/* Standalone Enums List */
.f-enum-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-enum-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-bottom: var(--space-s);
  border-bottom: 1px solid var(--color-neutral-stroke-3);
}

.f-enum-row:last-child {
  border-bottom-color: transparent;
  padding-bottom: 0;
}

.f-enum-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
}

.f-enum-values {
  display: flex;
  flex-wrap: wrap;
  gap: 5px 10px;
}

.f-enum-val-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.f-enum-val-desc {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

/* Collapsed Boilerplate Section */
.f-boilerplate-details {
  border-top: 1px solid var(--color-neutral-stroke-3);
  padding-top: var(--space-s);
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-boilerplate-summary {
  cursor: pointer;
  user-select: none;
  padding: 2px 0;
  color: var(--color-neutral-foreground-3);
}

.f-boilerplate-summary:hover {
  color: var(--color-neutral-foreground-2);
}

.f-boilerplate-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
  padding-left: 12px;
}

.f-boilerplate-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

@media (max-width: 640px) {
  .f-dissect-toolbar {
    align-items: stretch;
  }

  .f-dissect-search {
    flex: 1 1 100%;
    max-width: 100%;
  }
}
</style>
