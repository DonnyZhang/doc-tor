<script setup lang="ts">
defineProps<{
  title: string;
  description?: string;
}>();
</script>

<template>
  <div class="f-empty">
    <div class="f-empty-icon" aria-hidden="true">
      <slot name="icon">
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
          <rect x="4" y="4" width="16" height="16" rx="3" />
          <path d="M8 10h8M8 14h5" stroke-linecap="round" />
        </svg>
      </slot>
    </div>
    <p class="f-empty-title">{{ title }}</p>
    <p v-if="description" class="f-empty-desc">{{ description }}</p>
    <div v-if="$slots.action" class="f-empty-action">
      <slot name="action" />
    </div>
  </div>
</template>

<style scoped>
/* Flat, calm borderless empty state directly on canvas */
.f-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 44px 20px;
}

.f-empty-icon {
  width: 44px;
  height: 44px;
  border-radius: var(--radius-xlarge);
  background: var(--color-brand-background-2);
  color: var(--color-brand-foreground-1);
  display: grid;
  place-items: center;
  margin-bottom: var(--space-m);
}

.f-empty-title {
  margin: 0;
  font-size: var(--font-size-400);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
}

.f-empty-desc {
  margin: var(--space-xs) 0 0;
  max-width: 420px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-empty-action {
  margin-top: var(--space-l);
}
</style>
