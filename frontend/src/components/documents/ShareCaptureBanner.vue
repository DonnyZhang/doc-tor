<script setup lang="ts">
import { computed } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useI18n } from "@/composables/useI18n";
import type { ShareCaptureState } from "@/composables/useShareIngest";

const props = withDefaults(
  defineProps<{
    state: ShareCaptureState;
    pendingDriveDocsCount: number;
    pushing?: boolean;
  }>(),
  {
    pushing: false,
  },
);

const emit = defineEmits<{
  (e: "view-doc", target: { id: string; title: string }): void;
  (e: "retry"): void;
  (e: "dismiss"): void;
  (e: "manual-paste"): void;
  (e: "push-drive"): void;
}>();

const { pick } = useI18n();

const visible = computed(
  () => props.state.status !== "idle" || props.pendingDriveDocsCount > 0,
);

const mode = computed<"capturing" | "success" | "pending_drive" | "error">(() =>
  props.state.status !== "idle" ? props.state.status : "pending_drive",
);

const effectivePendingCount = computed(() =>
  Math.max(props.pendingDriveDocsCount, props.state.status === "pending_drive" ? 1 : 0),
);

const liveRole = computed(() => {
  if (mode.value === "error") return "alert";
  if (mode.value === "success" || mode.value === "pending_drive") return "status";
  return undefined;
});

const livePoliteness = computed(() => {
  if (mode.value === "error") return "assertive";
  if (mode.value === "success" || mode.value === "pending_drive") return "polite";
  return undefined;
});

const sourcePreview = computed(() => props.state.url || props.state.text || "");
</script>

<template>
  <section
    v-if="visible"
    class="f-share-banner"
    :class="`is-${mode}`"
    :role="liveRole"
    :aria-live="livePoliteness"
    :aria-busy="mode === 'capturing' ? 'true' : undefined"
  >
    <div class="f-share-main">
      <template v-if="mode === 'capturing'">
        <progress
          class="f-share-spinner"
          :aria-label="pick('正在免登录抓取分享全文', 'Capturing shared content')"
        />
        <div class="f-share-copy">
          <div class="f-share-lead">
            <FluentBadge tone="info" shape="rounded">{{ pick("抓取中", "Capturing") }}</FluentBadge>
            <span class="f-share-headline">{{
              state.stage || pick("正在免登录抓取分享全文...", "Fetching shared content without login...")
            }}</span>
          </div>
          <p v-if="sourcePreview" class="f-share-sub f-truncate" :title="sourcePreview">
            {{ sourcePreview }}
          </p>
        </div>
      </template>

      <template v-else-if="mode === 'success'">
        <div class="f-share-copy">
          <div class="f-share-lead">
            <FluentBadge tone="success" shape="rounded">{{ pick("已入队", "Queued") }}</FluentBadge>
            <span class="f-share-headline">{{
              pick("已收录并加入 Drive 离线队列", "Captured and queued to Google Drive")
            }}</span>
          </div>
          <p v-if="state.title" class="f-share-sub f-truncate" :title="state.title">
            {{ state.title }}
          </p>
        </div>
        <div class="f-share-actions">
          <FluentButton
            v-if="state.docId"
            size="sm"
            appearance="primary"
            @click="emit('view-doc', { id: state.docId, title: state.title || state.docId })"
          >
            {{ pick("查看全文", "View Full Text") }}
          </FluentButton>
          <FluentButton
            size="sm"
            appearance="subtle"
            :aria-label="pick('关闭提示', 'Dismiss banner')"
            @click="emit('dismiss')"
          >
            {{ pick("关闭", "Dismiss") }}
          </FluentButton>
        </div>
      </template>

      <template v-else-if="mode === 'pending_drive'">
        <div class="f-share-copy">
          <div class="f-share-lead">
            <FluentBadge tone="warning" shape="rounded">{{ pick("待推 Drive", "Pending Drive") }}</FluentBadge>
            <span class="f-share-headline">
              {{
                pick(
                  `全文已安全保存在文档源 · ${effectivePendingCount} 篇待推送到 Drive 离线队列`,
                  `Full text saved in Sources · ${effectivePendingCount} pending push to Drive queue`,
                )
              }}
            </span>
          </div>
          <p v-if="state.status === 'pending_drive' && state.title" class="f-share-sub f-truncate" :title="state.title">
            {{ state.title }}
          </p>
        </div>
        <div class="f-share-actions">
          <FluentButton
            size="sm"
            appearance="primary"
            :loading="pushing"
            @click="emit('push-drive')"
          >
            {{ pick("授权并推送到 Drive 队列", "Authorize & Push to Drive Queue") }}
          </FluentButton>
          <FluentButton
            v-if="state.docId"
            size="sm"
            appearance="secondary"
            @click="emit('view-doc', { id: state.docId, title: state.title || state.docId })"
          >
            {{ pick("查看全文", "View Full Text") }}
          </FluentButton>
          <FluentButton
            v-if="state.status === 'pending_drive'"
            size="sm"
            appearance="subtle"
            :aria-label="pick('稍后处理', 'Dismiss banner')"
            @click="emit('dismiss')"
          >
            {{ pick("关闭", "Dismiss") }}
          </FluentButton>
        </div>
      </template>

      <template v-else>
        <div class="f-share-copy">
          <div class="f-share-lead">
            <FluentBadge tone="danger" shape="rounded">{{ pick("抓取失败", "Capture Failed") }}</FluentBadge>
            <span class="f-share-headline">{{
              state.error || pick("无法自动抓取分享内容", "Unable to capture shared link automatically")
            }}</span>
          </div>
          <p v-if="sourcePreview" class="f-share-sub f-truncate" :title="sourcePreview">
            {{ sourcePreview }}
          </p>
        </div>
        <div class="f-share-actions">
          <FluentButton size="sm" appearance="primary" @click="emit('retry')">
            {{ pick("重试抓取", "Retry Capture") }}
          </FluentButton>
          <FluentButton size="sm" appearance="secondary" @click="emit('manual-paste')">
            {{ pick("手动粘贴全文", "Paste Text Manually") }}
          </FluentButton>
          <FluentButton
            size="sm"
            appearance="subtle"
            :aria-label="pick('关闭错误提示', 'Dismiss error')"
            @click="emit('dismiss')"
          >
            {{ pick("关闭", "Dismiss") }}
          </FluentButton>
        </div>
      </template>
    </div>
  </section>
</template>

<style>
@property --share-arc-start {
  syntax: "<angle>";
  inherits: false;
  initial-value: 0deg;
}

@property --share-arc-end {
  syntax: "<angle>";
  inherits: false;
  initial-value: 158deg;
}

@property --share-dash-animation {
  syntax: "*";
  inherits: false;
  initial-value: , f-share-dash 2.4s ease-in-out infinite;
}

@keyframes f-share-spin {
  to {
    rotate: 1turn;
  }
}

@keyframes f-share-dash {
  from {
    --share-arc-start: 0deg;
    --share-arc-end: 18deg;
  }
  50% {
    --share-arc-start: 100deg;
    --share-arc-end: 340deg;
  }
  to {
    --share-arc-start: 360deg;
    --share-arc-end: 378deg;
  }
}
</style>

<style scoped>
.f-share-banner {
  border-radius: var(--radius-xlarge);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-1);
  padding: var(--space-m) var(--space-l);
  box-shadow: var(--shadow-2);
  max-width: 100%;
  box-sizing: border-box;
}

.f-share-banner.is-capturing {
  background: var(--color-status-info-bg);
  border-color: var(--color-status-info-border);
}

.f-share-banner.is-success {
  background: var(--color-status-success-bg);
  border-color: var(--color-status-success-border);
}

.f-share-banner.is-pending_drive {
  background: var(--color-status-warning-bg);
  border-color: var(--color-status-warning-border);
}

.f-share-banner.is-error {
  background: var(--color-status-danger-bg);
  border-color: var(--color-status-danger-border);
}

.f-share-main {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-m);
  flex-wrap: wrap;
  min-width: 0;
}

.f-share-copy {
  flex: 1 1 220px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.f-share-lead {
  display: flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
  min-width: 0;
}

.f-share-headline {
  font-size: var(--font-size-300);
  line-height: var(--line-height-300);
  font-weight: var(--font-weight-semibold);
  color: var(--color-neutral-foreground-1);
  min-width: 0;
  overflow-wrap: anywhere;
}

.f-share-sub {
  margin: 0;
  font-size: var(--font-size-200);
  line-height: var(--line-height-200);
  color: var(--color-neutral-foreground-2);
  min-width: 0;
  max-width: 100%;
}

.f-share-actions {
  display: inline-flex;
  align-items: center;
  gap: var(--space-s);
  flex-wrap: wrap;
  flex-shrink: 0;
  max-width: 100%;
}

progress.f-share-spinner:indeterminate::-webkit-progress-bar,
progress.f-share-spinner:indeterminate::-webkit-progress-value,
progress.f-share-spinner:indeterminate::-moz-progress-bar,
progress.f-share-spinner:indeterminate::slider-fill {
  display: none;
  background: none;
}

progress.f-share-spinner:indeterminate {
  --_from: calc(90deg + var(--share-arc-start, 0deg));
  --_to: calc(90deg + var(--share-arc-end, 158deg));
  --size: 20px;
  --thickness: 2.5px;
  --spinner-color: var(--color-brand-foreground-1);
  --track-color: var(--color-status-info-border);
  --_used-duration: 1.2s;

  flex-shrink: 0;
  width: var(--size);
  height: var(--size);
  border-radius: 50%;
  appearance: none;
  border: 0;
  background: conic-gradient(
      from var(--_from),
      var(--spinner-color) calc(var(--_to) - var(--_from)),
      transparent 0
    )
    var(--track-color);
  animation:
    f-share-spin var(--_used-duration) linear infinite
    var(--share-dash-animation, );
}

@supports (background-clip: border-area) {
  progress.f-share-spinner:indeterminate {
    background-clip: border-area;
    border: var(--thickness) solid transparent;
    background-origin: border-box;
  }
}

@supports not (background-clip: border-area) {
  progress.f-share-spinner:indeterminate {
    --clip-boundary: calc(100% - var(--thickness));
    mask-image: radial-gradient(
      farthest-side,
      transparent var(--clip-boundary),
      black var(--clip-boundary)
    );
    border: 0;
  }
}

@media (forced-colors: active) {
  progress.f-share-spinner:indeterminate {
    forced-color-adjust: none;
    --spinner-color: CanvasText;
    --track-color: Canvas;
  }
}

@media (prefers-reduced-motion: reduce) {
  progress.f-share-spinner:indeterminate {
    --_used-duration: 6s;
    --share-dash-animation: ;
    --share-arc-end: 158deg;
  }
}

@media (max-width: 640px) {
  .f-share-banner {
    padding: var(--space-m);
  }

  .f-share-actions {
    width: 100%;
  }
}
</style>
