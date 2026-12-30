import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { registerLlmContextProvider } from "@/api/client";

export type ByokPresetId = "gemini" | "openrouter" | "custom";

export interface ByokLlmConfig {
  enabled: boolean;
  preset: ByokPresetId;
  provider: string;
  baseUrl: string;
  model: string;
  apiKey: string;
}

export interface ByokPresetMeta {
  id: ByokPresetId;
  labelZh: string;
  labelEn: string;
  baseUrl: string;
  defaultModel: string;
  keyPlaceholder: string;
  keyHintUrl: string;
}

export const BYOK_PRESETS: Record<ByokPresetId, ByokPresetMeta> = {
  gemini: {
    id: "gemini",
    labelZh: "Google AI Studio (Gemini)",
    labelEn: "Google AI Studio (Gemini)",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    defaultModel: "gemini-3.5-flash-lite",
    keyPlaceholder: "AIza...",
    keyHintUrl: "https://aistudio.google.com/apikey",
  },
  openrouter: {
    id: "openrouter",
    labelZh: "OpenRouter",
    labelEn: "OpenRouter",
    baseUrl: "https://openrouter.ai/api/v1",
    defaultModel: "google/gemini-2.5-flash",
    keyPlaceholder: "sk-or-v1-...",
    keyHintUrl: "https://openrouter.ai/keys",
  },
  custom: {
    id: "custom",
    labelZh: "自定义 OpenAI 兼容网关",
    labelEn: "Custom OpenAI-Compatible Endpoint",
    baseUrl: "",
    defaultModel: "",
    keyPlaceholder: "sk-...",
    keyHintUrl: "",
  },
};

const STORAGE_PREFIX = "doc-tor-byok-llm:";
const ANON_SCOPE = "local";

function defaultConfig(): ByokLlmConfig {
  return {
    enabled: false,
    preset: "gemini",
    provider: "openai",
    baseUrl: BYOK_PRESETS.gemini.baseUrl,
    model: BYOK_PRESETS.gemini.defaultModel,
    apiKey: "",
  };
}

function readStoredConfig(scope: string): ByokLlmConfig {
  const base = defaultConfig();
  try {
    const raw = localStorage.getItem(`${STORAGE_PREFIX}${scope}`);
    if (!raw) return base;
    const parsed = JSON.parse(raw) as Partial<ByokLlmConfig>;
    const preset: ByokPresetId =
      parsed.preset === "openrouter" || parsed.preset === "custom" ? parsed.preset : "gemini";
    const meta = BYOK_PRESETS[preset];
    return {
      enabled: Boolean(parsed.enabled),
      preset,
      provider: typeof parsed.provider === "string" && parsed.provider.trim() ? parsed.provider : "openai",
      baseUrl: typeof parsed.baseUrl === "string" ? parsed.baseUrl.trim() : meta.baseUrl,
      model: typeof parsed.model === "string" ? parsed.model.trim() : meta.defaultModel,
      apiKey: typeof parsed.apiKey === "string" ? parsed.apiKey.trim() : "",
    };
  } catch {
    return base;
  }
}

function writeStoredConfig(scope: string, cfg: ByokLlmConfig | null): void {
  try {
    const key = `${STORAGE_PREFIX}${scope}`;
    if (!cfg || (!cfg.apiKey && !cfg.enabled)) {
      localStorage.removeItem(key);
    } else {
      localStorage.setItem(key, JSON.stringify(cfg));
    }
  } catch {
    // Ignore storage quota/access errors
  }
}

export const useByokStore = defineStore("byok", () => {
  const scope = ref<string>(ANON_SCOPE);
  const config = ref<ByokLlmConfig>(readStoredConfig(ANON_SCOPE));

  const isActive = computed(
    () => Boolean(config.value.enabled && config.value.apiKey.trim() && config.value.baseUrl.trim()),
  );

  const maskedKey = computed(() => {
    const key = config.value.apiKey.trim();
    if (!key) return "";
    if (key.length <= 10) return "••••••••";
    return `${key.slice(0, 6)}••••${key.slice(-4)}`;
  });

  function buildHeaders(override?: Partial<ByokLlmConfig>): Record<string, string> {
    const effective = { ...config.value, ...(override ?? {}) };
    if (!effective.apiKey.trim() || !effective.baseUrl.trim()) return {};
    if (override === undefined && !effective.enabled) return {};
    return {
      "X-DocTor-LLM-Api-Key": effective.apiKey.trim(),
      "X-DocTor-LLM-Preset": effective.preset,
      "X-DocTor-LLM-Provider": effective.provider || "openai",
      "X-DocTor-LLM-Base-Url": effective.baseUrl.trim(),
      "X-DocTor-LLM-Model": effective.model.trim(),
    };
  }

  registerLlmContextProvider(() => buildHeaders());

  function setScope(uid: string | null): void {
    const nextScope = uid && uid.trim() ? uid.trim() : ANON_SCOPE;
    scope.value = nextScope;
    const stored = readStoredConfig(nextScope);
    if (stored.apiKey) {
      config.value = stored;
    } else if (nextScope !== ANON_SCOPE) {
      // Carry over key saved locally before sign-in so users aren't forced to re-enter it.
      const anonStored = readStoredConfig(ANON_SCOPE);
      if (anonStored.apiKey) {
        config.value = anonStored;
        writeStoredConfig(nextScope, anonStored);
      } else {
        config.value = stored;
      }
    } else {
      config.value = stored;
    }
  }

  function saveConfig(next: ByokLlmConfig): void {
    const clean: ByokLlmConfig = {
      enabled: Boolean(next.enabled && next.apiKey.trim()),
      preset: next.preset,
      provider: next.provider.trim() || "openai",
      baseUrl: next.baseUrl.trim(),
      model: next.model.trim(),
      apiKey: next.apiKey.trim(),
    };
    config.value = clean;
    writeStoredConfig(scope.value, clean);
  }

  function clearConfig(): void {
    config.value = defaultConfig();
    writeStoredConfig(scope.value, null);
    writeStoredConfig(ANON_SCOPE, null);
  }

  function clearOnSignOut(): void {
    // Remove key from browser storage on sign-out for shared-device hygiene.
    writeStoredConfig(scope.value, null);
    writeStoredConfig(ANON_SCOPE, null);
    scope.value = ANON_SCOPE;
    config.value = defaultConfig();
  }

  return {
    config,
    isActive,
    maskedKey,
    buildHeaders,
    setScope,
    saveConfig,
    clearConfig,
    clearOnSignOut,
  };
});
