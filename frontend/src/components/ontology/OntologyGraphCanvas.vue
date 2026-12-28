<script setup lang="ts">
import { computed } from "vue";
import FluentEmptyState from "@/components/ui/FluentEmptyState.vue";
import { useI18n } from "@/composables/useI18n";
import type { EntityInstance, RelationLink } from "@/types/api";
import { computeGraphLayout } from "@/utils/graphLayout";

const props = defineProps<{
  entities: readonly EntityInstance[];
  links: readonly RelationLink[];
}>();

const emit = defineEmits<{
  (e: "select", entity: EntityInstance): void;
}>();

const { pick } = useI18n();

const layout = computed(() => computeGraphLayout([...props.entities], [...props.links]));
</script>

<template>
  <div v-if="entities.length" class="f-graph-stage">
    <svg
      class="f-graph-svg"
      :viewBox="`0 0 ${layout.width} ${layout.height}`"
      role="img"
      :aria-label="pick('实体关系知识图谱', 'Ontology relationship graph')"
    >
      <g>
        <line
          v-for="edge in layout.edges"
          :key="edge.link.id"
          :x1="edge.x1"
          :y1="edge.y1"
          :x2="edge.x2"
          :y2="edge.y2"
          stroke="var(--color-neutral-stroke-1)"
          stroke-width="1.25"
        />
      </g>
      <g>
        <g
          v-for="node in layout.nodes"
          :key="node.entity.id"
          class="f-graph-node"
          tabindex="0"
          role="button"
          :aria-label="node.entity.name"
          @click="emit('select', node.entity)"
          @keydown.enter.prevent="emit('select', node.entity)"
        >
          <circle
            :cx="node.x"
            :cy="node.y"
            r="14"
            :fill="node.color"
            stroke="var(--color-neutral-background-1)"
            stroke-width="2.5"
          />
          <text :x="node.x" :y="node.y + 27" text-anchor="middle" class="f-graph-label">
            {{ node.entity.name.slice(0, 14) }}
          </text>
        </g>
      </g>
    </svg>
  </div>
  <FluentEmptyState
    v-else
    :title="pick('暂无实体节点', 'No entities yet')"
    :description="pick('摄取文档会自动抽取实体与关系，也可以手动创建。', 'Ingest documents or create entities manually.')"
  />
</template>

<style scoped>
/* Soft borderless tonal graph stage — zero box border */
.f-graph-stage {
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-2);
  padding: var(--space-m);
}

.f-graph-svg {
  width: 100%;
  height: auto;
  display: block;
}

.f-graph-node {
  cursor: pointer;
}

.f-graph-label {
  font-size: 11px;
  fill: var(--color-neutral-foreground-2);
  font-weight: var(--font-weight-medium);
}
</style>
