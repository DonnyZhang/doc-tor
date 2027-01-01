<script setup lang="ts">
withDefaults(
  defineProps<{
    interactive?: boolean;
    padding?: "none" | "sm" | "md" | "lg";
  }>(),
  {
    interactive: false,
    padding: "md",
  },
);
</script>

<template>
  <section class="f-card" :class="[`pad-${padding}`, { 'is-interactive': interactive }]">
    <slot />
  </section>
</template>

<style scoped>
.f-card {
  background: var(--glass-surface-card);
  backdrop-filter: var(--glass-blur-md);
  -webkit-backdrop-filter: var(--glass-blur-md);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-xlarge);
  box-shadow: var(--shadow-2);
  transition:
    box-shadow var(--duration-fast) var(--curve-easy-ease),
    border-color var(--duration-fast) var(--curve-easy-ease),
    background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-card.pad-none {
  padding: 0;
}

.f-card.pad-sm {
  padding: var(--space-m);
}

.f-card.pad-md {
  padding: var(--space-l);
}

.f-card.pad-lg {
  padding: var(--space-xl);
}

.f-card.is-interactive:hover {
  background: var(--glass-surface-card-hover);
  border-color: var(--color-neutral-stroke-1);
  box-shadow: var(--shadow-4);
}
</style>
