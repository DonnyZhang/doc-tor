<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";

const toast = useToast();
const { pick } = useI18n();
const hostRef = ref<HTMLElement | null>(null);
const supportsPopover =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

function syncTopLayer(hasItems: boolean, promote = false) {
  const el = hostRef.value as (HTMLElement & { showPopover?: () => void; hidePopover?: () => void }) | null;
  if (!el || !supportsPopover) return;
  try {
    if (hasItems) {
      if (el.matches(":popover-open")) {
        if (promote) {
          el.hidePopover?.();
          el.showPopover?.();
        }
      } else {
        el.showPopover?.();
      }
    } else if (el.matches(":popover-open")) {
      el.hidePopover?.();
    }
  } catch {
    // Graceful fixed-position fallback when popover API cannot toggle
  }
}

onMounted(() => {
  syncTopLayer(toast.toasts.value.length > 0, true);
});

watch(
  () => toast.toasts.value.map((item) => item.id),
  (nextIds, prevIds = []) => {
    const hasNew = nextIds.some((id) => !prevIds.includes(id));
    syncTopLayer(nextIds.length > 0, hasNew);
  },
  { flush: "post" },
);
</script>

<template>
  <!-- Hidden accessible live region fallback when ariaNotify() is unavailable -->
  <div class="sr-only" aria-live="polite" aria-atomic="true">
    {{ toast.liveAnnouncement.value }}
  </div>

  <div
    ref="hostRef"
    class="f-toast-host"
    :class="{ 'has-toasts': toast.toasts.value.length > 0 }"
    :popover="supportsPopover ? 'manual' : undefined"
    role="region"
    :aria-label="pick('通知提示', 'Notifications')"
  >
    <TransitionGroup name="f-toast-slide" tag="div" class="f-toast-stack">
      <div
        v-for="item in toast.toasts.value"
        :key="item.id"
        class="f-toast"
        :class="[`is-${item.severity}`]"
        role="status"
        @mouseenter="toast.pause(item.id)"
        @mouseleave="toast.resume(item.id)"
        @focusin="toast.pause(item.id)"
        @focusout="toast.resume(item.id)"
      >
        <span class="f-toast-accent" aria-hidden="true" />
        <span class="f-toast-icon" aria-hidden="true">
          <svg v-if="item.severity === 'success'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="10" cy="10" r="8" />
            <path d="M6.8 10.2l2.2 2.2 4.4-4.6" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
          <svg v-else-if="item.severity === 'warning'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M10 3L2.5 16.5h15L10 3z" stroke-linejoin="round" />
            <path d="M10 8v4m0 2.5h.01" stroke-linecap="round" />
          </svg>
          <svg v-else-if="item.severity === 'error'" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="10" cy="10" r="8" />
            <path d="M7.2 7.2l5.6 5.6m0-5.6l-5.6 5.6" stroke-linecap="round" />
          </svg>
          <svg v-else width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="10" cy="10" r="8" />
            <path d="M10 9v5m0-8h.01" stroke-linecap="round" />
          </svg>
        </span>

        <div class="f-toast-content">
          <div v-if="item.title" class="f-toast-title">{{ item.title }}</div>
          <div class="f-toast-msg">{{ item.message }}</div>
        </div>

        <button
          type="button"
          class="f-toast-close"
          :aria-label="pick('关闭通知', 'Dismiss notification')"
          @click="toast.dismiss(item.id)"
        >
          <svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M5 5l10 10M15 5L5 15" stroke-linecap="round" />
          </svg>
        </button>
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.f-toast-host {
  position: fixed;
  inset-block-start: 16px;
  inset-inline-end: 20px;
  inset-inline-start: auto;
  inset-block-end: auto;
  margin: 0;
  padding: 0;
  border: none;
  background: transparent;
  overflow: visible;
  pointer-events: none;
  z-index: 9999;
  max-width: min(400px, calc(100dvw - 24px));
}

.f-toast-host:not(.has-toasts) {
  display: none;
}

.f-toast-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.f-toast {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 12px 12px 15px;
  border-radius: var(--radius-xlarge);
  background: var(--color-neutral-background-1);
  border: 1px solid var(--color-neutral-stroke-2);
  box-shadow: var(--shadow-16);
  pointer-events: auto;
  overflow: hidden;
}

.f-toast-accent {
  position: absolute;
  inset-block: 0;
  inset-inline-start: 0;
  width: 4px;
  background: var(--color-brand-background);
}

.f-toast.is-success .f-toast-accent {
  background: var(--color-status-success-fg);
}

.f-toast.is-warning .f-toast-accent {
  background: var(--color-status-warning-fg);
}

.f-toast.is-error .f-toast-accent {
  background: var(--color-status-danger-fg);
}

.f-toast-icon {
  display: grid;
  place-items: center;
  margin-top: 1px;
  color: var(--color-brand-foreground-1);
}

.f-toast.is-success .f-toast-icon {
  color: var(--color-status-success-fg);
}

.f-toast.is-warning .f-toast-icon {
  color: var(--color-status-warning-fg);
}

.f-toast.is-error .f-toast-icon {
  color: var(--color-status-danger-fg);
}

.f-toast-content {
  min-width: 0;
}

.f-toast-title {
  font-size: var(--font-size-300);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  margin-bottom: 2px;
}

.f-toast-msg {
  font-size: var(--font-size-200);
  line-height: 1.45;
  color: var(--color-neutral-foreground-2);
  word-break: break-word;
}

.f-toast-close {
  width: 24px;
  height: 24px;
  display: grid;
  place-items: center;
  border: none;
  border-radius: var(--radius-medium);
  background: transparent;
  color: var(--color-neutral-foreground-3);
  cursor: pointer;
}

.f-toast-close:hover {
  background: var(--color-neutral-background-subtle-hover);
  color: var(--color-neutral-foreground-1);
}

.f-toast-slide-enter-active,
.f-toast-slide-leave-active {
  transition:
    opacity var(--duration-normal) var(--curve-decelerate),
    transform var(--duration-normal) var(--curve-decelerate);
}

.f-toast-slide-enter-from,
.f-toast-slide-leave-to {
  opacity: 0;
  transform: translateX(24px);
}

@media (max-width: 880px) {
  .f-toast-host {
    inset-block-start: calc(var(--topbar-h) + var(--safe-top) + 8px);
    inset-inline: max(12px, var(--safe-left)) max(12px, var(--safe-right));
    max-width: none;
  }

  .f-toast-slide-enter-from,
  .f-toast-slide-leave-to {
    transform: translateY(-12px);
  }
}

@media (pointer: coarse), (max-width: 640px) {
  .f-toast-close {
    width: 44px;
    height: 44px;
    min-width: 44px;
    min-height: 44px;
    margin: -10px -8px -10px 0;
  }
}
</style>
