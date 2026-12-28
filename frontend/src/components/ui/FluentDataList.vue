<script setup lang="ts" generic="T extends Record<string, any>">
import { computed } from "vue";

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
    ariaLabel: "Data list",
  },
);

const emit = defineEmits<{
  (e: "select", item: T): void;
}>();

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
</script>

<template>
  <div class="f-datalist-container">
    <div
      class="f-datalist"
      :class="{ 'is-dense': dense }"
      role="list"
      :aria-label="ariaLabel"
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
          @keydown.enter.prevent="onRowClick(item)"
          @keydown.space.prevent="onRowClick(item)"
        >
          <div
            v-for="col in columns"
            :key="col.key"
            class="f-datalist-cell"
            :class="[`align-${col.align ?? 'left'}`, { 'is-nowrap': col.nowrap }]"
            :data-label="col.label"
          >
            <slot :name="`cell-${col.key}`" :item="item" :index="idx">
              {{ item[col.key] ?? "-" }}
            </slot>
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
.f-datalist-container {
  container-type: inline-size;
  width: 100%;
}

.f-datalist {
  background: var(--color-neutral-background-1);
  border: 1px solid var(--color-neutral-stroke-2);
  border-radius: var(--radius-xlarge);
  box-shadow: var(--shadow-2);
  overflow: hidden;
}

.f-datalist-head {
  display: grid;
  align-items: center;
  gap: var(--space-m);
  padding: 9px var(--space-l);
  background: var(--color-neutral-background-2);
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  font-size: var(--font-size-200);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-3);
}

.f-datalist-row {
  display: grid;
  align-items: center;
  gap: var(--space-m);
  padding: 12px var(--space-l);
  border-bottom: 1px solid var(--color-neutral-stroke-3);
  transition: background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-datalist.is-dense .f-datalist-row {
  padding: 9px var(--space-l);
}

.f-datalist-row:last-child {
  border-bottom: none;
}

.f-datalist-row:hover {
  background: var(--color-neutral-background-1-hover);
}

.f-datalist-row.is-clickable {
  cursor: pointer;
}

.f-datalist-cell {
  min-width: 0;
  font-size: var(--font-size-300);
  color: var(--color-neutral-foreground-1);
  overflow-wrap: anywhere;
}

.f-datalist-cell.is-nowrap {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  overflow-wrap: normal;
}

.align-right {
  text-align: right;
  justify-self: end;
}

.align-center {
  text-align: center;
  justify-self: center;
}

.f-datalist-empty {
  padding: var(--space-l);
}

@container (width < 640px) {
  .f-datalist-head {
    display: none;
  }

  .f-datalist-row {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
    padding: 12px 14px;
  }

  .f-datalist-cell {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    text-align: right;
  }

  .f-datalist-cell::before {
    content: attr(data-label);
    font-size: var(--font-size-200);
    font-weight: var(--font-weight-semibold);
    color: var(--color-neutral-foreground-3);
    text-align: left;
    flex-shrink: 0;
  }

  .align-right,
  .align-center {
    justify-self: stretch;
    text-align: right;
  }
}
</style>
