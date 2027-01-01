<script setup lang="ts" generic="T extends Record<string, any>">
import { computed } from "vue";
import { useI18n } from "@/composables/useI18n";

export interface DataListColumn {
  key: string;
  label: string;
  width?: string;
  align?: "left" | "right" | "center";
  nowrap?: boolean;
}

const props = withDefaults(
  defineProps<{
    items: readonly T[];
    columns: readonly DataListColumn[];
    rowKey?: string | ((item: T, index: number) => string | number);
    clickable?: boolean;
    hideHeader?: boolean;
    dense?: boolean;
    ariaLabel?: string;
  }>(),
  {
    rowKey: "id",
    clickable: false,
    hideHeader: false,
    dense: false,
    ariaLabel: undefined,
  },
);

const emit = defineEmits<{
  (e: "select", item: T): void;
}>();

const { pick } = useI18n();

const effectiveAriaLabel = computed(() => props.ariaLabel || pick("数据列表", "Data list"));

const gridTemplate = computed(() =>
  props.columns.map((c) => c.width || "minmax(0, 1fr)").join(" "),
);

function getKey(item: T, index: number): string | number {
  if (typeof props.rowKey === "function") return props.rowKey(item, index);
  const val = item[props.rowKey];
  return typeof val === "string" || typeof val === "number" ? val : index;
}

function onRowClick(item: T) {
  if (props.clickable) emit("select", item);
}

function onRowKeydown(e: KeyboardEvent, item: T) {
  if (!props.clickable) return;
  if (e.target !== e.currentTarget) return;
  e.preventDefault();
  emit("select", item);
}
</script>

<template>
  <div class="f-datalist-container">
    <div
      class="f-datalist"
      :class="{ 'is-dense': dense }"
      role="list"
      :aria-label="effectiveAriaLabel"
    >
      <div
        v-if="!hideHeader && items.length > 0"
        class="f-datalist-head"
        :style="{ gridTemplateColumns: gridTemplate }"
        aria-hidden="true"
      >
        <div
          v-for="col in columns"
          :key="col.key"
          class="f-datalist-hcell"
          :class="[`align-${col.align ?? 'left'}`]"
        >
          {{ col.label }}
        </div>
      </div>

      <template v-if="items.length > 0">
        <div
          v-for="(item, idx) in items"
          :key="getKey(item, idx)"
          role="listitem"
          class="f-datalist-row"
          :class="{ 'is-clickable': clickable }"
          :style="{ gridTemplateColumns: gridTemplate }"
          :tabindex="clickable ? 0 : undefined"
          @click="onRowClick(item)"
          @keydown.enter="onRowKeydown($event, item)"
          @keydown.space="onRowKeydown($event, item)"
        >
          <div
            v-for="col in columns"
            :key="col.key"
            class="f-datalist-cell"
            :class="[`align-${col.align ?? 'left'}`, { 'is-nowrap': col.nowrap }]"
            :data-label="col.label"
          >
            <div class="f-datalist-val">
              <slot :name="`cell-${col.key}`" :item="item" :index="idx">
                {{ item[col.key] ?? "-" }}
              </slot>
            </div>
          </div>
        </div>
      </template>

      <div v-else class="f-datalist-empty">
        <slot name="empty" />
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Flat, borderless Microsoft Fluent 2 Data List — sits directly on canvas with clean hairlines */
.f-datalist-container {
  container-type: inline-size;
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
}

.f-datalist {
  background: transparent;
  min-width: 0;
}

.f-datalist-head {
  display: grid;
  align-items: center;
  gap: var(--space-m);
  padding: 8px var(--space-m);
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
}

.f-datalist-row {
  display: grid;
  align-items: center;
  gap: var(--space-m);
  padding: 13px var(--space-m);
  border-bottom: 1px solid var(--color-neutral-stroke-3);
  border-radius: var(--radius-large);
  transition: background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-datalist.is-dense .f-datalist-row {
  padding: 9px var(--space-m);
}

.f-datalist-row:last-child {
  border-bottom-color: transparent;
}

.f-datalist-row:hover {
  background: var(--color-neutral-background-1-hover);
}

.f-datalist-row.is-clickable {
  cursor: pointer;
}

.f-datalist-cell {
  min-width: 0;
  max-width: 100%;
  font-size: var(--font-size-300);
  color: var(--color-neutral-foreground-1);
  overflow-wrap: anywhere;
}

.f-datalist-cell > *,
.f-datalist-val :deep(> *) {
  min-width: 0;
  max-width: 100%;
}

.f-datalist-val {
  display: contents;
}

.f-datalist-cell.is-nowrap {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  overflow-wrap: normal;
}

.align-right {
  text-align: right;
  justify-self: stretch;
  max-width: 100%;
}

.align-center {
  text-align: center;
  justify-self: stretch;
  max-width: 100%;
}

.f-datalist-empty {
  padding: var(--space-l) 0;
}

@container (width < 640px) {
  .f-datalist-head {
    display: none;
  }

  .f-datalist {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .f-datalist-row {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
    padding: 14px 15px;
    min-width: 0;
    max-width: 100%;
    border-radius: 14px;
    background: var(--glass-surface-card);
    backdrop-filter: var(--glass-blur-md);
    -webkit-backdrop-filter: var(--glass-blur-md);
    border: 1px solid var(--glass-border);
    box-shadow: var(--shadow-2);
  }

  .f-datalist-cell {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 3px;
    text-align: left;
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
  }

  .f-datalist-cell.is-nowrap {
    white-space: normal;
    overflow-wrap: anywhere;
  }

  .f-datalist-cell > *,
  .f-datalist-val :deep(> *) {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
  }

  .f-datalist-cell::before {
    content: attr(data-label);
    font-size: var(--font-size-200);
    font-weight: var(--font-weight-medium);
    color: var(--color-neutral-foreground-3);
    text-align: left;
  }

  .f-datalist-val {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
    width: 100%;
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
    text-align: left;
  }

  .align-right,
  .align-center {
    justify-self: stretch;
    text-align: left;
  }
}
</style>
