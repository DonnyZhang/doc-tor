import { computed } from "vue";
import { useAppStore } from "@/stores/app";

const MESSAGES = {
  "zh-CN": {
    skip_to_content: "跳至主要内容",
    search_placeholder: "搜索文档、笔记、实体...",
    add_cta: "添加",
    copied: "已复制到剪贴板",
    nav_ask: "问答",
    nav_documents: "文档",
    nav_wiki: "笔记",
    nav_ontology: "关系",
    nav_doctor: "状态",
    nav_docs: "教程",
    close: "关闭",
    cancel: "取消",
    save: "保存",
    delete: "删除",
    edit: "编辑",
    refresh: "刷新",
    loading: "加载中...",
  },
  en: {
    skip_to_content: "Skip to main content",
    search_placeholder: "Search docs, notes, entities...",
    add_cta: "Add",
    copied: "Copied to clipboard",
    nav_ask: "Ask",
    nav_documents: "Documents",
    nav_wiki: "Notes",
    nav_ontology: "Graph",
    nav_doctor: "Status",
    nav_docs: "Docs",
    close: "Close",
    cancel: "Cancel",
    save: "Save",
    delete: "Delete",
    edit: "Edit",
    refresh: "Refresh",
    loading: "Loading...",
  },
} as const;

export type I18nKey = keyof (typeof MESSAGES)["zh-CN"];

export function useI18n() {
  const app = useAppStore();
  const isZh = computed(() => app.lang === "zh-CN");

  function t(key: I18nKey): string {
    return MESSAGES[app.lang][key] ?? MESSAGES["zh-CN"][key];
  }

  function pick(zhText: string, enText: string): string {
    return app.lang === "zh-CN" ? zhText : enText;
  }

  return {
    lang: computed(() => app.lang),
    isZh,
    t,
    pick,
  };
}
