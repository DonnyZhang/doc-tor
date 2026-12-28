import { defineStore } from "pinia";
import { ref } from "vue";
import { systemApi } from "@/api/modules/system";
import type { HealthResponse, LangCode, PresetsResponse, ThemeMode } from "@/types/api";

export const useAppStore = defineStore("app", () => {
  const savedLang = localStorage.getItem("doc-tor-lang");
  const lang = ref<LangCode>(savedLang === "en" ? "en" : "zh-CN");

  const savedTheme = localStorage.getItem("doc-tor-theme");
  const theme = ref<ThemeMode>(savedTheme === "dark" ? "dark" : "light");

  const health = ref<HealthResponse | null>(null);
  const presets = ref<PresetsResponse | null>(null);

  function applyTheme(next: ThemeMode) {
    theme.value = next;
    localStorage.setItem("doc-tor-theme", next);
    document.documentElement.dataset.theme = next;
  }

  function toggleTheme() {
    applyTheme(theme.value === "dark" ? "light" : "dark");
  }

  function setLang(next: LangCode) {
    lang.value = next;
    localStorage.setItem("doc-tor-lang", next);
    document.documentElement.lang = next;
  }

  function toggleLang() {
    setLang(lang.value === "zh-CN" ? "en" : "zh-CN");
  }

  async function refreshSystem() {
    const [h, p] = await Promise.all([
      systemApi.getHealth().catch(() => ({ status: "error", version: "0.1.0" })),
      systemApi.getPresets().catch(() => null),
    ]);
    health.value = h;
    presets.value = p;
  }

  // Initialize DOM attributes on boot
  applyTheme(theme.value);
  document.documentElement.lang = lang.value;

  return {
    lang,
    theme,
    health,
    presets,
    applyTheme,
    toggleTheme,
    setLang,
    toggleLang,
    refreshSystem,
  };
});
