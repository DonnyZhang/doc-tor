<script setup lang="ts">
export type ButtonAppearance = "primary" | "secondary" | "subtle" | "danger";
export type ButtonSize = "sm" | "md";

withDefaults(
  defineProps<{
    appearance?: ButtonAppearance;
    size?: ButtonSize;
    type?: "button" | "submit" | "reset";
    disabled?: boolean;
    loading?: boolean;
    iconOnly?: boolean;
  }>(),
  {
    appearance: "secondary",
    size: "md",
    type: "button",
    disabled: false,
    loading: false,
    iconOnly: false,
  },
);
</script>

<template>
  <button
    :type="type"
    class="f-btn"
    :class="[`is-${appearance}`, `is-${size}`, { 'is-icon-only': iconOnly }]"
    :disabled="disabled || loading"
  >
    <span v-if="loading" class="f-btn-spinner" aria-hidden="true" />
    <slot />
  </button>
</template>

<style scoped>
.f-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-family: inherit;
  font-weight: var(--font-weight-semibold);
  border-radius: var(--radius-medium);
  border: 1px solid transparent;
  cursor: pointer;
  white-space: nowrap;
  user-select: none;
  transition:
    background-color var(--duration-fast) var(--curve-easy-ease),
    border-color var(--duration-fast) var(--curve-easy-ease),
    color var(--duration-fast) var(--curve-easy-ease),
    box-shadow var(--duration-fast) var(--curve-easy-ease);
}

.f-btn.is-md {
  min-height: 32px;
  padding: 5px 12px;
  font-size: var(--font-size-300);
  line-height: 20px;
}

.f-btn.is-sm {
  min-height: 26px;
  padding: 3px 10px;
  font-size: var(--font-size-200);
  line-height: 16px;
}

.f-btn.is-icon-only.is-md {
  width: 32px;
  padding: 0;
}

.f-btn.is-icon-only.is-sm {
  width: 26px;
  padding: 0;
}

.f-btn.is-primary {
  background: var(--color-brand-background);
  color: var(--color-neutral-foreground-on-brand);
  border-color: var(--color-brand-background);
}

.f-btn.is-primary:hover:not(:disabled) {
  background: var(--color-brand-background-hover);
  border-color: var(--color-brand-background-hover);
}

.f-btn.is-primary:active:not(:disabled) {
  background: var(--color-brand-background-pressed);
}

.f-btn.is-secondary {
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-1);
  border-color: var(--color-neutral-stroke-1);
  box-shadow: var(--shadow-2);
}

.f-btn.is-secondary:hover:not(:disabled) {
  background: var(--color-neutral-background-1-hover);
  border-color: var(--color-neutral-stroke-1-hover);
}

.f-btn.is-secondary:active:not(:disabled) {
  background: var(--color-neutral-background-1-pressed);
}

.f-btn.is-subtle {
  background: var(--color-neutral-background-subtle);
  color: var(--color-neutral-foreground-2);
  border-color: transparent;
}

.f-btn.is-subtle:hover:not(:disabled) {
  background: var(--color-neutral-background-subtle-hover);
  color: var(--color-neutral-foreground-1);
}

.f-btn.is-subtle:active:not(:disabled) {
  background: var(--color-neutral-background-subtle-pressed);
}

.f-btn.is-danger {
  background: var(--color-status-danger-bg);
  color: var(--color-status-danger-fg);
  border-color: var(--color-status-danger-border);
}

.f-btn.is-danger:hover:not(:disabled) {
  filter: brightness(0.96);
}

.f-btn:disabled {
  opacity: 0.48;
  cursor: not-allowed;
  box-shadow: none;
}

.f-btn-spinner {
  width: 13px;
  height: 13px;
  border-radius: 50%;
  border: 2px solid currentColor;
  border-right-color: transparent;
  animation: f-spin 0.65s linear infinite;
}

@keyframes f-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (pointer: coarse), (max-width: 640px) {
  .f-btn.is-md,
  .f-btn.is-sm {
    min-height: 44px;
    padding: 8px 14px;
    font-size: var(--font-size-300);
    line-height: 20px;
  }

  .f-btn.is-icon-only.is-md,
  .f-btn.is-icon-only.is-sm {
    width: 44px;
    min-width: 44px;
    height: 44px;
    min-height: 44px;
    padding: 0;
  }
}
</style>
