<script setup lang="ts">
import { computed } from "vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useI18n } from "@/composables/useI18n";

const props = defineProps<{
  offset: number;
  count: number;
  totalCount: number;
  hasPrev: boolean;
  hasNext: boolean;
  loading?: boolean;
}>();

const emit = defineEmits<{
  (e: "first"): void;
  (e: "prev"): void;
  (e: "next"): void;
}>();

const { pick } = useI18n();

const rangeText = computed(() => {
  if (props.totalCount <= 0 || props.count <= 0) {
    return `0 / ${props.totalCount}`;
  }
  const start = props.offset + 1;
  const end = Math.min(props.offset + props.count, props.totalCount);
  return `${start}–${end} / ${props.totalCount}`;
});

const visible = computed(() => props.hasPrev || props.hasNext || props.totalCount > props.count);
</script>

<template>
  <nav v-if="visible" class="f-pager-bar" :aria-label="pick('分页导航', 'Pagination')">
    <span class="f-pager-range">{{ rangeText }}</span>
    <div class="f-pager-controls">
      <FluentButton
        type="button"
        size="sm"
        appearance="subtle"
        :disabled="!hasPrev || loading"
        @click="emit('first')"
      >
        {{ pick("首页", "First") }}
      </FluentButton>
      <FluentButton
        type="button"
        size="sm"
        appearance="secondary"
        :disabled="!hasPrev || loading"
        @click="emit('prev')"
      >
        {{ pick("上一页", "Prev") }}
      </FluentButton>
      <FluentButton
        type="button"
        size="sm"
        appearance="secondary"
        :disabled="!hasNext || loading"
        @click="emit('next')"
      >
        {{ pick("下一页", "Next") }}
      </FluentButton>
    </div>
  </nav>
</template>

<style scoped>
.f-pager-bar {
  display: inline-flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
  margin-inline-start: auto;
}

.f-pager-range {
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
  font-variant-numeric: tabular-nums;
}

.f-pager-controls {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
</style>
