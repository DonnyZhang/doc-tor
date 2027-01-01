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
    const themeColor = next === "dark" ? "#161616" : "#f3f2f1";
    let meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
    if (!meta) {
      meta = document.createElement("meta");
      meta.name = "theme-color";
      document.head.appendChild(meta);
    }
    meta.content = themeColor;
  }

  function toggleTheme() {
    applyTheme(theme.value === "dark" ? "light" : "dark");
  }

  function applyLang(next: LangCode) {
    document.documentElement.lang = next;
    document.title =
      next === "en"
        ? "doc-tor · Local Document Knowledge Base & Ontology Workbench"
        : "doc-tor · 本地文档知识库与本体工作台";
  }

  function setLang(next: LangCode) {
    lang.value = next;
    localStorage.setItem("doc-tor-lang", next);
    applyLang(next);
  }

  function toggleLang() {
    setLang(lang.value === "zh-CN" ? "en" : "zh-CN");
  }

  async function refreshSystem() {
    const [h, p] = await Promise.all([
      systemApi.getHealth().catch(() => ({ status: "error", version: "0.5.2" })),
      systemApi.getPresets().catch(() => null),
    ]);
    health.value = h;
    presets.value = p;
  }

  // Initialize DOM attributes on boot
  applyTheme(theme.value);
  applyLang(lang.value);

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
