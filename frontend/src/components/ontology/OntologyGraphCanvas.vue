<script setup lang="ts">
import { computed, ref, useId } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type { BusinessDomainRecord, EntityInstance, RelationLink } from "@/types/api";
import {
  computeGraphLayout,
  GRAPH_NODE_RADIUS,
  linkStatusColor,
  MAX_GRAPH_NODES,
} from "@/utils/graphLayout";

const props = defineProps<{
  entities: readonly EntityInstance[];
  links: readonly RelationLink[];
  activeDomain?: string;
  domains?: readonly BusinessDomainRecord[];
}>();

const emit = defineEmits<{
  (e: "select", entity: EntityInstance): void;
}>();

const { pick } = useI18n();
const uid = useId();
const hoveredEdgeId = ref<string | null>(null);
const selectedEdgeId = ref<string | null>(null);

const STATUS_KEYS = [
  "active",
  "required",
  "conditional",
  "prohibited",
  "planned",
  "deprecated",
  "inactive",
  "unknown",
] as const;

const scopedEntities = computed(() => {
  if (!props.activeDomain || !props.domains) return [...props.entities];
  const dom = props.domains.find((d) => d.api_name === props.activeDomain);
  const docIds = new Set((dom?.documents ?? []).map((d) => d.document_id));
  if (!docIds.size) return [];
  return props.entities.filter((e) =>
    (e.source_doc_ids ?? e.source_document_ids ?? []).some((id) => docIds.has(id)),
  );
});

const scopedLinks = computed(() => {
  if (!props.activeDomain || !props.domains) return [...props.links];
  const ids = new Set(scopedEntities.value.map((e) => e.id));
  return props.links.filter((l) => ids.has(l.source_entity_id) && ids.has(l.target_entity_id));
});

const layout = computed(() => computeGraphLayout(scopedEntities.value, scopedLinks.value));

const nameById = computed(() => {
  const m = new Map<string, string>();
  for (const e of scopedEntities.value) m.set(e.id, e.name);
  return m;
});

const activeEdgeId = computed(() => hoveredEdgeId.value || selectedEdgeId.value);
const inspectedEdge = computed(() => {
  const id = activeEdgeId.value;
  if (!id) return null;
  return layout.value.edges.find((edge) => edge.link.id === id)?.link ?? null;
});

function toggleEdgeInspect(edgeId: string) {
  selectedEdgeId.value = selectedEdgeId.value === edgeId ? null : edgeId;
}

function truncateLabel(name: string): string {
  return name.length > 14 ? `${name.slice(0, 13)}…` : name;
}

function edgeTooltip(link: RelationLink): string {
  const src = nameById.value.get(link.source_entity_id) ?? link.source_entity_id;
  const tgt = nameById.value.get(link.target_entity_id) ?? link.target_entity_id;
  const st = link.status || "active";
  const cond = link.condition ? ` | IF: ${link.condition}` : "";
  return `${src} -[${link.relation_type} (${st})]-> ${tgt}${cond}`;
}

function markerId(statusKey: string): string {
  return `f-arrow-${uid}-${statusKey}`;
}
</script>

<template>
  <div v-if="scopedEntities.length" class="f-graph-stage">
    <div class="f-graph-bar">
      <div class="f-graph-notices" role="status" aria-live="polite">
        <FluentBadge v-if="activeDomain" tone="info">
          {{ pick("业务域视图", "Domain Scope") }}: {{ activeDomain }}
        </FluentBadge>
        <FluentBadge v-if="layout.truncatedCount > 0" tone="warning">
          {{
            pick(
              `已截断：仅显示前 ${MAX_GRAPH_NODES} / ${layout.totalEntities} 个实体（隐藏 ${layout.truncatedCount} 个节点及 ${layout.omittedLinksCount} 条边）`,
              `Truncated: showing first ${MAX_GRAPH_NODES} of ${layout.totalEntities} entities (${layout.truncatedCount} hidden)`,
            )
          }}
        </FluentBadge>
        <span v-else class="f-graph-meta">
          {{ layout.nodes.length }} {{ pick("节点", "nodes") }} · {{ layout.edges.length }} {{ pick("关系边", "edges") }}
        </span>
      </div>

      <div class="f-graph-legend" :aria-label="pick('关系状态图例', 'Link status legend')">
        <span class="f-leg-item"><i class="f-leg-dot" :style="{ background: linkStatusColor('active') }" />active</span>
        <span class="f-leg-item"><i class="f-leg-dot" :style="{ background: linkStatusColor('required') }" />required</span>
        <span class="f-leg-item"><i class="f-leg-dot" :style="{ background: linkStatusColor('conditional') }" />conditional</span>
        <span class="f-leg-item"><i class="f-leg-dot" :style="{ background: linkStatusColor('prohibited') }" />prohibited</span>
        <span class="f-leg-item"><i class="f-leg-dot" :style="{ background: linkStatusColor('planned') }" />planned</span>
      </div>
    </div>

    <div v-if="inspectedEdge" class="f-edge-inspector" role="status" aria-live="polite">
      <span class="f-edge-inspector-text">{{ edgeTooltip(inspectedEdge) }}</span>
      <button
        v-if="selectedEdgeId"
        type="button"
        class="f-edge-inspector-clear"
        :aria-label="pick('清除选中的关系边', 'Clear inspected edge')"
        @click="selectedEdgeId = null"
      >
        ×
      </button>
    </div>

    <div
      class="f-graph-viewport"
      tabindex="0"
      role="region"
      :aria-label="pick('实体关系知识图谱画布（支持滑动平移，点击节点或连线查看详情）', 'Ontology graph canvas (scroll to pan; tap nodes or edges to inspect)')"
    >
      <svg
        class="f-graph-svg"
        :viewBox="`0 0 ${layout.width} ${layout.height}`"
        role="group"
        :aria-label="pick('实体关系知识图谱（点击或按回车/空格查看实体详情）', 'Ontology relationship graph (select any node to inspect)')"
      >
        <defs>
          <marker
            v-for="st in STATUS_KEYS"
            :id="markerId(st)"
            :key="st"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 10 5 L 0 9 z" :fill="linkStatusColor(st)" />
          </marker>
        </defs>

        <g>
          <g
            v-for="edge in layout.edges"
            :key="edge.link.id"
            class="f-graph-edge"
            :class="{ 'is-hovered': activeEdgeId === edge.link.id }"
            tabindex="0"
            role="button"
            :aria-label="edgeTooltip(edge.link)"
            @mouseenter="hoveredEdgeId = edge.link.id"
            @mouseleave="hoveredEdgeId = null"
            @click="toggleEdgeInspect(edge.link.id)"
            @keydown.enter.prevent="toggleEdgeInspect(edge.link.id)"
            @keydown.space.prevent="toggleEdgeInspect(edge.link.id)"
          >
            <title>{{ edgeTooltip(edge.link) }}</title>
            <path :d="edge.pathD" stroke="transparent" stroke-width="18" fill="none" />
            <path
              class="f-edge-path"
              :d="edge.pathD"
              :stroke="edge.stroke"
              :stroke-width="activeEdgeId === edge.link.id ? 2.4 : 1.4"
              :stroke-dasharray="edge.dashed ? '5 3' : undefined"
              :marker-end="`url(#${markerId(edge.statusKey)})`"
              fill="none"
            />
            <g
              v-if="activeEdgeId === edge.link.id"
              class="f-edge-label-pill"
              :transform="`translate(${edge.labelX}, ${edge.labelY})`"
            >
              <rect x="-56" y="-10" width="112" height="20" rx="10" class="f-edge-label-bg" />
              <text x="0" y="4" text-anchor="middle" class="f-edge-label-text">
                {{ edge.link.relation_type.slice(0, 16) }}
              </text>
            </g>
          </g>
        </g>

        <g>
          <g
            v-for="node in layout.nodes"
            :key="node.entity.id"
            class="f-graph-node"
            tabindex="0"
            role="button"
            :aria-label="`${node.entity.name} (${node.entity.entity_type})`"
            @click="emit('select', node.entity)"
            @keydown.enter.prevent="emit('select', node.entity)"
            @keydown.space.prevent="emit('select', node.entity)"
          >
            <title>{{ node.entity.name }} ({{ node.entity.entity_type }})</title>
            <circle
              :cx="node.x"
              :cy="node.y"
              :r="GRAPH_NODE_RADIUS"
              :fill="node.color"
              stroke="var(--color-neutral-background-1)"
              stroke-width="2.5"
            />
            <text :x="node.x" :y="node.y + 27" text-anchor="middle" class="f-graph-label">
              {{ truncateLabel(node.entity.name) }}
            </text>
          </g>
        </g>
      </svg>
    </div>
  </div>
  <FluentEmptyState
    v-else
    :title="activeDomain ? pick('当前业务域暂无实体节点', 'No entities in this domain') : pick('暂无实体节点', 'No entities yet')"
    :description="
      activeDomain
        ? pick('切换或清除顶部业务域筛选以查看全库图谱。', 'Clear or switch the active domain filter to inspect other entities.')
        : pick('摄取文档会自动抽取实体与关系，也可以手动创建。', 'Ingest documents or create entities manually.')
    "
  />
</template>

<style scoped>
/* Soft borderless tonal graph stage — zero box border */
.f-graph-stage {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
  padding: var(--space-m);
  min-width: 0;
}

.f-graph-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-s);
  flex-wrap: wrap;
}

.f-graph-notices,
.f-graph-legend {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-graph-meta,
.f-leg-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-leg-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

.f-edge-inspector {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--radius-medium);
  background: var(--color-neutral-background-1);
  border: 1px solid var(--color-neutral-stroke-2);
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-1);
}

.f-edge-inspector-text {
  min-width: 0;
  overflow-wrap: anywhere;
}

.f-edge-inspector-clear {
  border: none;
  background: transparent;
  color: var(--color-neutral-foreground-3);
  font-size: 1rem;
  line-height: 1;
  min-width: 28px;
  min-height: 28px;
  cursor: pointer;
  flex-shrink: 0;
}

.f-graph-viewport {
  width: 100%;
  max-width: 100%;
  overflow: auto;
  -webkit-overflow-scrolling: touch;
  touch-action: pan-x pan-y;
  border-radius: var(--radius-medium);
}

.f-graph-viewport:focus-visible {
  outline: 2px solid var(--color-stroke-focus-2);
  outline-offset: 2px;
}

.f-graph-svg {
  width: 100%;
  min-width: 640px;
  height: auto;
  display: block;
}

.f-graph-edge {
  cursor: pointer;
}

.f-edge-path {
  transition: stroke-width var(--duration-fast) var(--curve-easy-ease);
}

.f-edge-label-bg {
  fill: var(--color-neutral-background-1);
  stroke: var(--color-neutral-stroke-1);
  stroke-width: 1;
}

.f-edge-label-text {
  font-size: var(--font-size-100);
  fill: var(--color-neutral-foreground-1);
  font-weight: var(--font-weight-semibold);
}

.f-graph-node {
  cursor: pointer;
}

.f-graph-node:focus-visible {
  outline: 2px solid var(--color-brand-background);
  outline-offset: 2px;
}

.f-graph-label {
  font-size: var(--font-size-100);
  fill: var(--color-neutral-foreground-2);
  font-weight: var(--font-weight-medium);
}
</style>
