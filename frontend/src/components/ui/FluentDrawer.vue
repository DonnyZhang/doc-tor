<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useI18n } from "@/composables/useI18n";

export type DrawerSize = "sm" | "md" | "lg";

const props = withDefaults(
  defineProps<{
    open: boolean;
    title: string;
    subtitle?: string;
    size?: DrawerSize;
    drawerId?: string;
  }>(),
  {
    subtitle: "",
    size: "md",
    drawerId: undefined,
  },
);

const emit = defineEmits<{
  (e: "update:open", val: boolean): void;
  (e: "close"): void;
}>();

const { pick, t } = useI18n();
const dialogRef = ref<HTMLDialogElement | null>(null);
const closeBtnRef = ref<HTMLButtonElement | null>(null);

let cachedDisplayTransition: boolean | undefined;

function canTransitionDisplay(): boolean {
  if (cachedDisplayTransition !== undefined) return cachedDisplayTransition;
  if (!window.CSS?.supports?.("transition-behavior", "allow-discrete") || !document.body) {
    return false;
  }
  const probe = document.createElement("div");
  probe.style.cssText = "transition: display 1s allow-discrete !important; display: block;";
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = "none";
  cachedDisplayTransition = getComputedStyle(probe).display === "block";
  probe.remove();
  return cachedDisplayTransition;
}

function supportsTopLayerExit(): boolean {
  return Boolean(window.CSS?.supports?.("overlay", "auto") && canTransitionDisplay());
}

async function closeNativeDialog(dlg: HTMLDialogElement) {
  if (!dlg.open) return;
  if (!supportsTopLayerExit()) {
    dlg.setAttribute("data-closing", "");
    const animations = dlg.getAnimations({ subtree: true });
    if (animations.length > 0) {
      await Promise.race([
        Promise.allSettled(animations.map((a) => a.finished)),
        new Promise((r) => setTimeout(r, 320)),
      ]);
    }
    if (!dlg.hasAttribute("data-closing")) return;
    dlg.removeAttribute("data-closing");
  }
  if (dlg.open) dlg.close();
}

function requestClose() {
  emit("update:open", false);
  emit("close");
}

function onCancel(e: Event) {
  e.preventDefault();
  requestClose();
}

function onBackdropClick(e: MouseEvent) {
  if (e.target === dialogRef.value) {
    requestClose();
  }
}

async function syncDialogOpen(isOpen: boolean) {
  const dlg = dialogRef.value;
  if (!dlg) return;
  if (isOpen) {
    dlg.removeAttribute("data-closing");
    if (!dlg.open) {
      dlg.showModal();
    }
    queueMicrotask(() => {
      if (!props.open || !dlg.open) return;
      const autoTarget = dlg.querySelector<HTMLElement>("[autofocus]");
      if (autoTarget) {
        autoTarget.focus({ preventScroll: true });
        return;
      }
      const active = document.activeElement;
      if (active && dlg.contains(active) && active !== dlg && active !== closeBtnRef.value) {
        if (active.closest(".f-drawer-body")) return;
      }
      closeBtnRef.value?.focus({ preventScroll: true });
    });
  } else if (dlg.open) {
    await closeNativeDialog(dlg);
  }
}

onMounted(() => {
  if (props.open) {
    void syncDialogOpen(true);
  }
});

watch(
  () => props.open,
  (isOpen) => {
    void syncDialogOpen(isOpen);
  },
  { flush: "post" },
);

onBeforeUnmount(() => {
  const dlg = dialogRef.value;
  if (dlg?.open) dlg.close();
});
</script>

<template>
  <dialog
    :id="drawerId"
    ref="dialogRef"
    class="f-drawer"
    :class="[`size-${size}`]"
    :aria-label="title"
    @cancel="onCancel"
    @click="onBackdropClick"
  >
    <div class="f-drawer-surface">
      <header class="f-drawer-header">
        <div class="f-drawer-heading">
          <h2 class="f-drawer-title">{{ title }}</h2>
          <p v-if="subtitle" class="f-drawer-subtitle">{{ subtitle }}</p>
        </div>
        <div class="f-drawer-header-actions">
          <slot name="header-actions" />
          <button
            ref="closeBtnRef"
            type="button"
            class="f-drawer-close"
            :aria-label="pick('关闭抽屉', 'Close drawer')"
            @click="requestClose"
          >
            <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8">
              <path d="M5 5l10 10M15 5L5 15" stroke-linecap="round" />
            </svg>
          </button>
        </div>
      </header>

      <div class="f-drawer-body">
        <slot />
      </div>

      <footer v-if="$slots.footer" class="f-drawer-footer">
        <slot name="footer">
          <FluentButton @click="requestClose">{{ t("close") }}</FluentButton>
        </slot>
      </footer>
    </div>
  </dialog>
</template>

<style scoped>
/* Right-edge Overlay Drawer with top-layer @starting-style slide transition */
.f-drawer {
  position: fixed;
  inset-block: 0;
  inset-inline-end: 0;
  inset-inline-start: auto;
  height: 100dvh;
  max-height: 100dvh;
  max-width: 100vw;
  margin: 0;
  padding: 0;
  border: none;
  border-inline-start: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  color: var(--color-neutral-foreground-1);
  box-shadow: var(--shadow-28);
  opacity: 0;
  transition-property: opacity, transform, display, overlay;
  transition-duration: var(--duration-gentle);
  transition-timing-function: var(--curve-decelerate);
  transition-behavior: allow-discrete;
}

.f-drawer:modal {
  overscroll-behavior: contain;
}

.f-drawer.size-sm {
  width: var(--drawer-w-sm);
}

.f-drawer.size-md {
  width: var(--drawer-w-md);
}

.f-drawer.size-lg {
  width: var(--drawer-w-lg);
}

@media (prefers-reduced-motion: no-preference) {
  .f-drawer {
    transform: translateX(100%);
  }
}

.f-drawer[open]:where(:not([data-closing])) {
  opacity: 1;
}

@starting-style {
  .f-drawer[open]:where(:not([data-closing])) {
    opacity: 0;
  }
}

@media (prefers-reduced-motion: no-preference) {
  .f-drawer[open]:where(:not([data-closing])) {
    transform: translateX(0);
  }

  @starting-style {
    .f-drawer[open]:where(:not([data-closing])) {
      transform: translateX(100%);
    }
  }
}

.f-drawer::backdrop {
  overflow: hidden;
  overscroll-behavior: contain;
  background-color: transparent;
  backdrop-filter: blur(0px);
  transition-property: background-color, backdrop-filter, display, overlay;
  transition-duration: var(--duration-gentle);
  transition-timing-function: var(--curve-decelerate);
  transition-behavior: allow-discrete;
}

.f-drawer[open]:where(:not([data-closing]))::backdrop {
  background-color: var(--color-neutral-backdrop);
  backdrop-filter: blur(2px);
}

@starting-style {
  .f-drawer[open]:where(:not([data-closing]))::backdrop {
    background-color: transparent;
    backdrop-filter: blur(0px);
  }
}

.f-drawer-surface {
  display: flex;
  flex-direction: column;
  height: 100%;
  width: 100%;
  overflow: hidden;
}

.f-drawer-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-m);
  padding: var(--space-xl) var(--space-xxl) var(--space-l);
  border-bottom: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  flex-shrink: 0;
}

.f-drawer-heading {
  min-width: 0;
  flex: 1 1 180px;
}

.f-drawer-title {
  margin: 0;
  font-size: var(--font-size-500);
  line-height: var(--line-height-500);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  word-break: break-word;
}

.f-drawer-subtitle {
  margin: 3px 0 0;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-drawer-header-actions {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-shrink: 0;
  flex-wrap: wrap;
}

.f-drawer-close {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border: none;
  border-radius: var(--radius-medium);
  background: transparent;
  color: var(--color-neutral-foreground-2);
  cursor: pointer;
  transition: background-color var(--duration-fast) var(--curve-easy-ease);
}

.f-drawer-close:hover {
  background: var(--color-neutral-background-subtle-hover);
  color: var(--color-neutral-foreground-1);
}

.f-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--space-xl) var(--space-xxl);
  background: var(--color-neutral-background-1);
}

.f-drawer-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--space-s);
  padding: var(--space-m) var(--space-xxl);
  border-top: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  flex-shrink: 0;
}

@media (max-width: 640px) {
  .f-drawer.size-sm,
  .f-drawer.size-md,
  .f-drawer.size-lg {
    width: 100vw;
  }

  .f-drawer-header,
  .f-drawer-body,
  .f-drawer-footer {
    padding-inline: var(--space-l);
  }

  .f-drawer-header {
    flex-wrap: wrap;
    gap: var(--space-s);
  }

  .f-drawer-header-actions {
    flex-wrap: wrap;
    flex-shrink: 1;
    max-width: 100%;
    justify-content: flex-end;
    margin-inline-start: auto;
  }
}
</style>
