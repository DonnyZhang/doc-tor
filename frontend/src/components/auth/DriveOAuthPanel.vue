<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { driveApi, type DriveOAuthStatusResponse } from "@/api/modules/drive";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";

const emit = defineEmits<{
  (e: "updated", status: DriveOAuthStatusResponse): void;
}>();

const { pick } = useI18n();
const toast = useToast();

const status = ref<DriveOAuthStatusResponse | null>(null);
const clientId = ref("");
const clientSecret = ref("");
const loadError = ref("");

function applyStatus(next: DriveOAuthStatusResponse): void {
  status.value = next;
  if (!clientId.value && next.client_id) {
    clientId.value = next.client_id;
  }
  emit("updated", next);
}

const loadAction = useAsyncAction(async () => {
  loadError.value = "";
  try {
    const res = await driveApi.getOAuthStatus();
    applyStatus(res);
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : String(err);
  }
});

const saveConfigAction = useAsyncAction(async () => {
  try {
    const res = await driveApi.saveOAuthConfig({
      client_id: clientId.value.trim(),
      client_secret: clientSecret.value.trim() || undefined,
    });
    clientSecret.value = "";
    applyStatus(res);
    toast.success(pick("OAuth 客户端配置已保存", "OAuth client configuration saved."));
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
});

const startAuthAction = useAsyncAction(async () => {
  try {
    const res = await driveApi.startOAuth({
      redirect_uri: status.value?.redirect_uri || undefined,
    });
    const popup = window.open(res.auth_url, "doctor-drive-oauth", "width=560,height=700");
    if (!popup) {
      toast.error(
        pick("浏览器拦截了授权弹窗，请允许弹窗后重试。", "Popup blocked. Please allow popups and try again."),
      );
      return;
    }
    toast.info(
      pick("已打开 Google 授权窗口，完成一次授权后将自动保存刷新令牌。", "Google authorization window opened."),
    );
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
});

const clearTokenAction = useAsyncAction(async () => {
  try {
    const res = await driveApi.clearOAuthToken(false);
    applyStatus(res);
    toast.success(pick("已清除已保存的刷新令牌", "Saved refresh token cleared."));
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
});

async function copyRedirectUri(): Promise<void> {
  const uri = status.value?.redirect_uri;
  if (!uri) return;
  try {
    await navigator.clipboard.writeText(uri);
    toast.success(pick("回调地址已复制", "Redirect URI copied."));
  } catch {
    toast.error(pick("复制失败，请手动选中复制", "Copy failed."));
  }
}

function handleMessage(event: MessageEvent): void {
  const data = event.data as { type?: string; ok?: boolean; message?: string } | null;
  if (!data || data.type !== "doc-tor:drive-oauth-complete") return;
  if (data.ok) {
    toast.success(data.message || pick("长期免页面授权已启用", "Offline refresh token saved."));
    void loadAction.run();
  } else {
    toast.error(data.message || pick("授权未完成", "Authorization failed."));
  }
}

onMounted(() => {
  window.addEventListener("message", handleMessage);
  void loadAction.run();
});

onBeforeUnmount(() => {
  window.removeEventListener("message", handleMessage);
});
</script>

<template>
  <section class="f-oauth-section">
    <div class="f-oauth-head">
      <h4>{{ pick("长期免页面授权（OAuth 2.0 刷新令牌）", "Offline Authorization (Refresh Token)") }}</h4>
      <FluentBadge
        :tone="
          status?.authorized
            ? 'success'
            : status?.configured
              ? 'warning'
              : 'neutral'
        "
      >
        {{
          status?.authorized
            ? pick("已长期授权", "Authorized")
            : status?.configured
              ? pick("待首次授权", "Ready to Authorize")
              : pick("未配置", "Not Configured")
        }}
      </FluentBadge>
    </div>

    <div class="f-oauth-card">
      <p class="f-muted">
        {{
          pick(
            "仅需首次在浏览器授权一次，系统会将 refresh_token 持久化保存至本地数据目录；后续读写 Google Drive 均在后台自动续期，无需再次弹窗授权。",
            "Authorize once in your browser to store a persistent refresh_token locally for unattended Drive read/write access.",
          )
        }}
      </p>

      <div v-if="loadError" class="f-error-text">{{ loadError }}</div>

      <div v-if="status?.authorized" class="f-oauth-kv">
        <span class="f-muted">{{ pick("已绑定账号", "Account") }}</span>
        <strong>{{ status.email || pick("已授权", "Authorized") }}</strong>
      </div>
      <div v-if="status?.authorized" class="f-oauth-kv">
        <span class="f-muted">{{ pick("令牌状态", "Token") }}</span>
        <code class="f-code">{{ status.refresh_token_masked }}</code>
      </div>

      <div v-if="status?.redirect_uri" class="f-redirect-box">
        <span class="f-muted">{{ pick("Google Cloud 回调地址（请添加到已获授权的重定向 URI）", "Redirect URI") }}</span>
        <div class="f-redirect-row">
          <code class="f-code f-redirect-code">{{ status.redirect_uri }}</code>
          <FluentButton appearance="subtle" size="sm" @click="copyRedirectUri">
            {{ pick("复制", "Copy") }}
          </FluentButton>
        </div>
      </div>

      <div class="f-field">
        <label class="f-label" for="drive-oauth-client-id">Client ID</label>
        <input
          id="drive-oauth-client-id"
          v-model="clientId"
          class="f-input"
          type="text"
          autocomplete="off"
          placeholder="xxx.apps.googleusercontent.com"
        />
      </div>

      <div class="f-field">
        <label class="f-label" for="drive-oauth-client-secret">
          Client Secret
          <span v-if="status?.has_client_secret" class="f-muted">
            （{{ pick("已保存", "saved") }}：{{ status.client_secret_masked }}，{{ pick("留空保持不变", "leave blank to keep") }}）
          </span>
        </label>
        <input
          id="drive-oauth-client-secret"
          v-model="clientSecret"
          class="f-input"
          type="password"
          autocomplete="off"
          placeholder="GOCSPX-..."
        />
      </div>

      <div class="f-oauth-actions">
        <FluentButton
          appearance="secondary"
          size="sm"
          :loading="saveConfigAction.loading.value"
          @click="saveConfigAction.run()"
        >
          {{ pick("保存客户端配置", "Save Config") }}
        </FluentButton>
        <FluentButton
          appearance="primary"
          size="sm"
          :disabled="!status?.configured"
          :loading="startAuthAction.loading.value"
          @click="startAuthAction.run()"
        >
          {{
            status?.authorized
              ? pick("重新授权", "Re-authorize")
              : pick("首次授权（获取刷新令牌）", "Authorize Once")
          }}
        </FluentButton>
        <FluentButton
          v-if="status?.authorized"
          appearance="subtle"
          size="sm"
          :loading="clearTokenAction.loading.value"
          @click="clearTokenAction.run()"
        >
          {{ pick("撤销令牌", "Revoke") }}
        </FluentButton>
      </div>
    </div>
  </section>
</template>

<style scoped>
.f-oauth-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-oauth-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.f-oauth-head h4 {
  margin: 0;
  font-size: var(--font-size-300);
}

.f-oauth-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: var(--space-m);
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
}

.f-oauth-kv {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.f-redirect-box {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.f-redirect-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.f-redirect-code {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.f-oauth-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-code {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-200);
}

.f-muted {
  margin: 0;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}

.f-error-text {
  color: var(--color-status-danger-fg);
  font-size: var(--font-size-200);
}
</style>
