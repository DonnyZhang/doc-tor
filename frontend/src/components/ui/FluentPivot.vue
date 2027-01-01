<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "@/composables/useI18n";

export interface PivotTab {
  id: string;
  label: string;
  count?: number | string;
}

const props = defineProps<{
  tabs: readonly PivotTab[];
  modelValue: string;
  ariaLabel?: string;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", id: string): void;
}>();

const { pick } = useI18n();
const effectiveAriaLabel = computed(() => props.ariaLabel || pick("选项卡", "Tabs"));
const listRef = ref<HTMLElement | null>(null);
const tabRefs = ref<HTMLButtonElement[]>([]);
const hasOverflowEnd = ref(false);
let resizeObserver: ResizeObserver | null = null;

function updateOverflowMask() {
  const el = listRef.value;
  if (!el) {
    hasOverflowEnd.value = false;
    return;
  }
  hasOverflowEnd.value = el.scrollWidth - el.clientWidth - el.scrollLeft > 4;
}

function select(id: string) {
  emit("update:modelValue", id);
}

watch(
  () => props.modelValue,
  async (id) => {
    await nextTick();
    const idx = props.tabs.findIndex((t) => t.id === id);
    if (idx >= 0) {
      tabRefs.value[idx]?.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
    updateOverflowMask();
  },
);

watch(
  () => props.tabs.length,
  async () => {
    await nextTick();
    updateOverflowMask();
  },
);

onMounted(() => {
  updateOverflowMask();
  if (typeof ResizeObserver !== "undefined" && listRef.value) {
    resizeObserver = new ResizeObserver(updateOverflowMask);
    resizeObserver.observe(listRef.value);
  }
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
});

function onKeydown(e: KeyboardEvent, idx: number) {
  const total = props.tabs.length;
  if (!total) return;
  let next = -1;
  if (e.key === "ArrowRight") next = (idx + 1) % total;
  else if (e.key === "ArrowLeft") next = (idx - 1 + total) % total;
  else if (e.key === "Home") next = 0;
  else if (e.key === "End") next = total - 1;
  if (next === -1) return;
  e.preventDefault();
  const target = props.tabs[next];
  if (target) {
    select(target.id);
    tabRefs.value[next]?.focus();
  }
}
</script>

<template>
  <div
    ref="listRef"
    class="f-pivot"
    :class="{ 'has-overflow-end': hasOverflowEnd }"
    role="tablist"
    :aria-label="effectiveAriaLabel"
    @scroll.passive="updateOverflowMask"
  >
    <button
      v-for="(tab, idx) in tabs"
      :key="tab.id"
      ref="tabRefs"
      type="button"
      role="tab"
      class="f-pivot-item"
      :aria-selected="modelValue === tab.id"
      :tabindex="modelValue === tab.id ? 0 : -1"
      @click="select(tab.id)"
      @keydown="onKeydown($event, idx)"
    >
      <span>{{ tab.label }}</span>
      <span v-if="tab.count !== undefined" class="f-pivot-count">{{ tab.count }}</span>
    </button>
  </div>
</template>

<style scoped>
.f-pivot {
  display: flex;
  align-items: center;
  gap: 4px;
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  overflow-x: auto;
  overflow-y: hidden;
  max-width: 100%;
  min-width: 0;
  scroll-snap-type: inline proximity;
  overscroll-behavior-inline: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}

.f-pivot.has-overflow-end {
  -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 28px), transparent 100%);
  mask-image: linear-gradient(to right, #000 calc(100% - 28px), transparent 100%);
}

.f-pivot::-webkit-scrollbar {
  display: none;
}

.f-pivot-item {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 12px;
  border: none;
  background: transparent;
  color: var(--color-neutral-foreground-2);
  font-family: inherit;
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-regular);
  white-space: nowrap;
  flex-shrink: 0;
  scroll-snap-align: start;
  cursor: pointer;
  border-radius: var(--radius-medium) var(--radius-medium) 0 0;
  transition:
    color var(--duration-fast) var(--curve-easy-ease),
    background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-pivot-item:hover {
  color: var(--color-neutral-foreground-1);
  background: var(--color-neutral-background-subtle-hover);
}

.f-pivot-item[aria-selected="true"] {
  color: var(--color-neutral-foreground-1);
  font-weight: var(--font-weight-semibold);
}

.f-pivot-item[aria-selected="true"]::after {
  content: "";
  position: absolute;
  inset-inline: 10px;
  inset-block-end: 0;
  border-block-end: 3px solid var(--color-brand-stroke-1);
  border-radius: 3px 3px 0 0;
}

.f-pivot-count {
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-medium);
  padding: 1px 6px;
  border-radius: var(--radius-circular);
  background: var(--color-neutral-background-4);
  color: var(--color-neutral-foreground-3);
  font-variant-numeric: tabular-nums;
}

.f-pivot-item[aria-selected="true"] .f-pivot-count {
  background: var(--color-brand-background-2);
  color: var(--color-brand-foreground-2);
}

@media (pointer: coarse), (max-width: 640px) {
  .f-pivot {
    gap: 0;
    border-bottom-color: var(--glass-border-subtle);
  }

  .f-pivot-item {
    min-height: 42px;
    gap: 4px;
    padding: 8px 9px;
    font-size: var(--font-size-200);
  }

  .f-pivot-item[aria-selected="true"]::after {
    inset-inline: 8px;
  }

  .f-pivot-count {
    padding: 0 5px;
    font-size: var(--font-size-100);
  }
}
</style>
