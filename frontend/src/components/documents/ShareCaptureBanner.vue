<script setup lang="ts">
import { computed } from "vue";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import type { ShareCaptureState } from "@/composables/useShareIngest";
import { useToast } from "@/composables/useToast";
import { useAuthStore } from "@/stores/auth";
import {
  getAuthExpiredMessage,
  getCaptureProgressMessage,
} from "@/tauri/messages";

const props = defineProps<{
  state: ShareCaptureState;
}>();

const emit = defineEmits<{
  (e: "view-doc", target: { id: string; title: string }): void;
  (e: "retry"): void;
  (e: "cancel"): void;
  (e: "dismiss"): void;
  (e: "manual-paste"): void;
  (e: "check-service-url"): void;
}>();

const { pick } = useI18n();
const toast = useToast();
const authStore = useAuthStore();

const visible = computed(() => props.state.status !== "idle");

const mode = computed<"capturing" | "success" | "error">(() =>
  props.state.status !== "idle" ? props.state.status : "success",
);

const liveRole = computed(() => {
  if (mode.value === "error") return "alert";
  if (mode.value === "success") return "status";
  return undefined;
});

const livePoliteness = computed(() => {
  if (mode.value === "error") return "assertive";
  if (mode.value === "success") return "polite";
  return undefined;
});

const sourcePreview = computed(() => props.state.url || props.state.text || "");

const driveSuccessLabel = computed(() => {
  if (props.state.driveFolderName) {
    return pick(
      `已上传至 Drive「${props.state.driveFolderName}」`,
      `Uploaded to Drive '${props.state.driveFolderName}'`,
    );
  }
  return pick("已上传至 Google Drive", "Uploaded to Google Drive");
});

const cancelLabel = computed(() =>
  props.state.webviewReason
    ? pick("取消收录", "Cancel Capture")
    : pick("取消", "Cancel"),
);

const reconnectAndSyncAction = useAsyncAction(async () => {
  const ok = await authStore.reconnectDrive("drive");
  if (!ok) {
    toast.warning(authStore.authError || getAuthExpiredMessage(pick));
    return;
  }
  toast.success(
    pick(
      "Google Drive 已重新授权，正在继续收录...",
      "Google Drive reauthorized — continuing capture...",
    ),
  );
  if (props.state.url || props.state.text) {
    emit("retry");
  }
});

const signInAndSetupAction = useAsyncAction(async () => {
  const ok = await authStore.signInWithGoogle("drive");
  if (!ok && authStore.authError) {
    toast.warning(authStore.authError);
  }
});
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
          :aria-label="state.stage || getCaptureProgressMessage('url', pick)"
        />
        <div class="f-share-copy">
          <div class="f-share-lead">
            <FluentBadge tone="info" shape="rounded">{{ pick("抓取中", "Capturing") }}</FluentBadge>
            <span class="f-share-headline">{{
              state.stage || getCaptureProgressMessage("url", pick)
            }}</span>
          </div>
          <p v-if="sourcePreview" class="f-share-sub f-truncate" :title="sourcePreview">
            {{ sourcePreview }}
          </p>
        </div>
        <div class="f-share-actions">
          <FluentButton size="sm" appearance="subtle" @click="emit('cancel')">
            {{ cancelLabel }}
          </FluentButton>
        </div>
      </template>

      <template v-else-if="mode === 'success'">
        <div class="f-share-copy">
          <div class="f-share-lead">
            <FluentBadge tone="success" shape="rounded">{{ pick("已收录", "Captured") }}</FluentBadge>
            <FluentBadge v-if="state.driveUploaded" tone="brand" shape="rounded">
              {{ driveSuccessLabel }}
            </FluentBadge>
            <FluentBadge v-else-if="state.driveReason === 'token_expired'" tone="warning" shape="rounded">
              {{ pick("授权已失效 · 仅本地保存", "Authorization expired · Local only") }}
            </FluentBadge>
            <FluentBadge v-else-if="state.driveReason === 'unconfigured'" tone="neutral" shape="rounded">
              {{ pick("未绑定同步目录 · 仅本地保存", "Sync folder unbound · Local only") }}
            </FluentBadge>
          </div>
          <p v-if="state.stage" class="f-share-headline">
            {{ state.stage }}
          </p>
          <p v-if="state.title && !state.stage.includes(state.title)" class="f-share-sub f-truncate" :title="state.title">
            {{ state.title }}
          </p>
        </div>
        <div class="f-share-actions">
          <FluentButton
            v-if="!state.driveUploaded && state.driveReason === 'token_expired'"
            size="sm"
            appearance="secondary"
            :loading="reconnectAndSyncAction.loading.value"
            @click="reconnectAndSyncAction.run()"
          >
            {{ pick("重新登录", "Sign In Again") }}
          </FluentButton>
          <FluentButton
            v-else-if="!state.driveUploaded && state.driveReason === 'unconfigured'"
            size="sm"
            appearance="secondary"
            @click="authStore.openOnboarding()"
          >
            {{ pick("前往绑定目录", "Bind Folder") }}
          </FluentButton>
          <FluentButton
            v-else-if="!state.driveUploaded && state.driveReason === 'unauthenticated'"
            size="sm"
            appearance="secondary"
            :loading="signInAndSetupAction.loading.value"
            @click="signInAndSetupAction.run()"
          >
            {{ pick("登录并同步", "Sign In to Sync") }}
          </FluentButton>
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

      <template v-else>
        <div class="f-share-copy">
          <div class="f-share-lead">
            <FluentBadge tone="danger" shape="rounded">{{ pick("未能收录", "Capture Failed") }}</FluentBadge>
            <span class="f-share-headline">{{
              state.error || pick("无法自动抓取分享内容", "Unable to capture shared link automatically")
            }}</span>
          </div>
          <p v-if="sourcePreview" class="f-share-sub f-truncate" :title="sourcePreview">
            {{ sourcePreview }}
          </p>
        </div>
        <div class="f-share-actions">
          <template v-if="state.actionHint === 'bind_folder'">
            <FluentButton size="sm" appearance="primary" @click="authStore.openOnboarding()">
              {{ pick("前往绑定目录", "Bind Folder") }}
            </FluentButton>
            <FluentButton size="sm" appearance="secondary" @click="emit('retry')">
              {{ pick("重试", "Retry") }}
            </FluentButton>
          </template>
          <template v-else-if="state.actionHint === 'relogin'">
            <FluentButton
              size="sm"
              appearance="primary"
              :loading="reconnectAndSyncAction.loading.value"
              @click="reconnectAndSyncAction.run()"
            >
              {{ pick("重新登录", "Sign In Again") }}
            </FluentButton>
          </template>
          <template v-else-if="state.actionHint === 'acknowledge'">
            <FluentButton size="sm" appearance="primary" @click="emit('dismiss')">
              {{ pick("知道了", "Got It") }}
            </FluentButton>
          </template>
          <template v-else-if="state.actionHint === 'network'">
            <FluentButton size="sm" appearance="primary" @click="emit('retry')">
              {{ pick("重试", "Retry") }}
            </FluentButton>
            <FluentButton size="sm" appearance="secondary" @click="emit('check-service-url')">
              {{ pick("检查服务地址", "Check Service URL") }}
            </FluentButton>
          </template>
          <template v-else>
            <FluentButton size="sm" appearance="primary" @click="emit('retry')">
              {{ pick("重试", "Retry") }}
            </FluentButton>
            <FluentButton size="sm" appearance="secondary" @click="emit('manual-paste')">
              {{ pick("手动粘贴全文", "Paste Text Manually") }}
            </FluentButton>
          </template>
          <FluentButton
            v-if="state.actionHint !== 'acknowledge'"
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
