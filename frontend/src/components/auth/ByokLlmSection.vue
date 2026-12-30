<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { llmApi } from "@/api/modules/llm";
import FluentBadge from "@/components/ui/FluentBadge.vue";
import FluentButton from "@/components/ui/FluentButton.vue";
import { useAsyncAction } from "@/composables/useAsyncAction";
import { useI18n } from "@/composables/useI18n";
import { useToast } from "@/composables/useToast";
import { BYOK_PRESETS, type ByokPresetId, useByokStore } from "@/stores/byok";

const { pick } = useI18n();
const toast = useToast();
const byokStore = useByokStore();

const showKey = ref(false);
const draft = reactive({
  enabled: byokStore.config.enabled,
  preset: byokStore.config.preset,
  provider: byokStore.config.provider,
  baseUrl: byokStore.config.baseUrl,
  model: byokStore.config.model,
  apiKey: byokStore.config.apiKey,
});

const testStatus = ref<{ ok: boolean; text: string } | null>(null);

watch(
  () => byokStore.config,
  (cfg) => {
    draft.enabled = cfg.enabled;
    draft.preset = cfg.preset;
    draft.provider = cfg.provider;
    draft.baseUrl = cfg.baseUrl;
    draft.model = cfg.model;
    draft.apiKey = cfg.apiKey;
  },
  { deep: true },
);

const activePreset = computed(() => BYOK_PRESETS[draft.preset]);

function onPresetChange(evt: Event): void {
  const next = (evt.target as HTMLSelectElement).value as ByokPresetId;
  draft.preset = next;
  const meta = BYOK_PRESETS[next];
  if (next !== "custom") {
    draft.baseUrl = meta.baseUrl;
    draft.model = meta.defaultModel;
  }
  testStatus.value = null;
}

const saveAction = useAsyncAction(async () => {
  if (!draft.apiKey.trim()) {
    toast.warning(pick("请先输入 API Key", "Please enter an API key first."));
    return;
  }
  if (!draft.baseUrl.trim()) {
    toast.warning(pick("请先填写 Base URL", "Please enter a Base URL."));
    return;
  }
  byokStore.saveConfig({
    enabled: true,
    preset: draft.preset,
    provider: draft.provider || "openai",
    baseUrl: draft.baseUrl.trim(),
    model: draft.model.trim() || activePreset.value.defaultModel,
    apiKey: draft.apiKey.trim(),
  });
  toast.success(pick("已保存模型 API Key（仅存本地浏览器）", "Saved API key locally in this browser."));
});

const testAction = useAsyncAction(async () => {
  testStatus.value = null;
  if (!draft.apiKey.trim() || !draft.baseUrl.trim()) {
    toast.warning(pick("请先填写 Base URL 和 API Key", "Please fill Base URL and API key first."));
    return;
  }
  const headers = byokStore.buildHeaders({
    enabled: true,
    preset: draft.preset,
    provider: draft.provider || "openai",
    baseUrl: draft.baseUrl.trim(),
    model: draft.model.trim() || activePreset.value.defaultModel,
    apiKey: draft.apiKey.trim(),
  });
  const res = await llmApi.testConnection(headers);
  if (res.ok) {
    testStatus.value = {
      ok: true,
      text: pick(
        `连通成功 · ${res.model} · ${res.latency_ms} ms`,
        `Connected · ${res.model} · ${res.latency_ms} ms`,
      ),
    };
    toast.success(testStatus.value.text);
  } else {
    testStatus.value = {
      ok: false,
      text: res.error || pick("连接失败", "Connection failed."),
    };
    toast.error(testStatus.value.text);
  }
});

function handleToggle(evt: Event): void {
  const checked = (evt.target as HTMLInputElement).checked;
  draft.enabled = checked;
  if (byokStore.config.apiKey) {
    byokStore.saveConfig({ ...draft, enabled: checked });
    toast.success(
      checked
        ? pick("已启用自有 API Key", "Enabled your own API key.")
        : pick("已暂停使用自有 API Key（回退默认网关）", "Paused BYOK; falling back to default gateway."),
    );
  }
}

function handleClear(): void {
  byokStore.clearConfig();
  testStatus.value = null;
  toast.success(pick("已清除本地保存的 API Key", "Cleared locally stored API key."));
}
</script>

<template>
  <section class="f-acct-section">
    <div class="f-acct-sec-head">
      <h4>{{ pick("模型与 API Key（BYOK）", "LLM & API Key (BYOK)") }}</h4>
      <FluentBadge :tone="byokStore.isActive ? 'success' : 'neutral'">
        {{
          byokStore.isActive
            ? pick("自有 Key 已启用", "BYOK Active")
            : pick("使用默认网关", "Default Gateway")
        }}
      </FluentBadge>
    </div>

    <div class="f-acct-card">
      <p class="f-muted">
        {{
          pick(
            "Key 仅保存在当前浏览器本地，不会写入服务端数据库；请求时经 HTTPS 请求头直达后端，退出登录自动清除。",
            "Your key stays in this browser only and is sent over HTTPS headers per request. Cleared on sign-out.",
          )
        }}
      </p>

      <label class="f-field">
        <span class="f-field-label">{{ pick("服务预设", "Provider Preset") }}</span>
        <select class="f-input" :value="draft.preset" @change="onPresetChange">
          <option v-for="item in Object.values(BYOK_PRESETS)" :key="item.id" :value="item.id">
            {{ pick(item.labelZh, item.labelEn) }}
          </option>
        </select>
      </label>

      <label class="f-field">
        <span class="f-field-label">
          <span>API Key</span>
          <a
            v-if="activePreset.keyHintUrl"
            :href="activePreset.keyHintUrl"
            target="_blank"
            rel="noopener noreferrer"
            class="f-link f-hint-link"
          >
            {{ pick("获取 Key ↗", "Get Key ↗") }}
          </a>
        </span>
        <div class="f-key-row">
          <input
            v-model="draft.apiKey"
            class="f-input"
            :type="showKey ? 'text' : 'password'"
            :placeholder="activePreset.keyPlaceholder"
            autocomplete="off"
            spellcheck="false"
          />
          <FluentButton size="sm" appearance="subtle" @click="showKey = !showKey">
            {{ showKey ? pick("隐藏", "Hide") : pick("显示", "Show") }}
          </FluentButton>
        </div>
      </label>

      <label class="f-field">
        <span class="f-field-label">{{ pick("模型名称", "Model") }}</span>
        <input
          v-model="draft.model"
          class="f-input"
          type="text"
          :placeholder="activePreset.defaultModel || 'gemini-3.5-flash-lite'"
          spellcheck="false"
        />
      </label>

      <label v-if="draft.preset === 'custom'" class="f-field">
        <span class="f-field-label">Base URL</span>
        <input
          v-model="draft.baseUrl"
          class="f-input"
          type="url"
          placeholder="https://api.example.com/v1"
          spellcheck="false"
        />
      </label>

      <label v-if="byokStore.config.apiKey" class="f-toggle-row">
        <input
          type="checkbox"
          :checked="draft.enabled"
          @change="handleToggle"
        />
        <span>
          {{
            pick(
              `优先使用自有 Key（${byokStore.maskedKey}）`,
              `Use my own key (${byokStore.maskedKey})`,
            )
          }}
        </span>
      </label>

      <p
        v-if="testStatus"
        class="f-test-result"
        :class="testStatus.ok ? 'f-test-ok' : 'f-test-err'"
      >
        {{ testStatus.text }}
      </p>

      <div class="f-acct-actions">
        <FluentButton
          appearance="primary"
          size="sm"
          :loading="saveAction.loading.value"
          @click="saveAction.run()"
        >
          {{ pick("保存并启用", "Save & Enable") }}
        </FluentButton>
        <FluentButton
          appearance="secondary"
          size="sm"
          :loading="testAction.loading.value"
          @click="testAction.run()"
        >
          {{ pick("测试连接", "Test Connection") }}
        </FluentButton>
        <FluentButton
          v-if="byokStore.config.apiKey"
          appearance="subtle"
          size="sm"
          @click="handleClear"
        >
          {{ pick("清除", "Clear") }}
        </FluentButton>
      </div>
    </div>
  </section>
</template>

<style scoped>
.f-acct-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-s);
}

.f-acct-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.f-acct-sec-head h4 {
  margin: 0;
  font-size: var(--font-size-300);
}

.f-acct-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: var(--space-m);
  border-radius: var(--radius-medium);
  border: 1px solid var(--color-neutral-stroke-2);
  background: var(--color-neutral-background-2);
}

.f-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.f-field-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-2);
  font-weight: var(--font-weight-medium);
}

.f-hint-link {
  font-size: 12px;
}

.f-key-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.f-input {
  width: 100%;
  min-width: 0;
  padding: 6px 10px;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-1);
  background: var(--color-neutral-background-1);
  border: 1px solid var(--color-neutral-stroke-1);
  border-radius: var(--radius-small);
}

.f-toggle-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: var(--font-size-200);
  cursor: pointer;
}

.f-toggle-row input {
  margin-top: 2px;
  accent-color: var(--color-brand-background);
}

.f-acct-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.f-test-result {
  margin: 0;
  font-size: 12px;
  word-break: break-word;
}

.f-test-ok {
  color: var(--color-palette-green-foreground-1, #107c10);
}

.f-test-err {
  color: var(--color-palette-red-foreground-1, #c50f1f);
}

.f-link {
  color: var(--color-brand-foreground-link);
  text-decoration: none;
  font-weight: var(--font-weight-medium);
}

.f-link:hover {
  text-decoration: underline;
}

.f-muted {
  margin: 0;
  font-size: var(--font-size-200);
  color: var(--color-neutral-foreground-3);
}
</style>
