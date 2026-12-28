<script setup lang="ts">
export type BadgeTone = "brand" | "success" | "warning" | "danger" | "info" | "neutral";

withDefaults(
  defineProps<{
    tone?: BadgeTone;
    shape?: "rounded" | "pill";
    strike?: boolean;
  }>(),
  {
    tone: "neutral",
    shape: "pill",
    strike: false,
  },
);
</script>

<template>
  <span class="f-badge" :class="[`is-${tone}`, `is-${shape}`, { 'is-strike': strike }]">
    <slot />
  </span>
</template>

<style scoped>
.f-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  font-size: var(--font-size-200);
  line-height: 16px;
  font-weight: var(--font-weight-semibold);
  border: 1px solid transparent;
  white-space: nowrap;
  vertical-align: middle;
}

.f-badge.is-pill {
  border-radius: var(--radius-circular);
}

.f-badge.is-rounded {
  border-radius: var(--radius-medium);
}

.f-badge.is-brand,
.f-badge.is-info {
  background: var(--color-status-info-bg);
  color: var(--color-status-info-fg);
  border-color: var(--color-status-info-border);
}

.f-badge.is-success {
  background: var(--color-status-success-bg);
  color: var(--color-status-success-fg);
  border-color: var(--color-status-success-border);
}

.f-badge.is-warning {
  background: var(--color-status-warning-bg);
  color: var(--color-status-warning-fg);
  border-color: var(--color-status-warning-border);
}

.f-badge.is-danger {
  background: var(--color-status-danger-bg);
  color: var(--color-status-danger-fg);
  border-color: var(--color-status-danger-border);
}

.f-badge.is-neutral {
  background: var(--color-status-neutral-bg);
  color: var(--color-status-neutral-fg);
  border-color: var(--color-status-neutral-border);
}

.f-badge.is-strike {
  text-decoration: line-through;
}
</style>
