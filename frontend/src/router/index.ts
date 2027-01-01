import { createRouter, createWebHashHistory } from "vue-router";
import AskView from "@/views/AskView.vue";
import DocsView from "@/views/DocsView.vue";
import DoctorView from "@/views/DoctorView.vue";
import DocumentsView from "@/views/DocumentsView.vue";
import McpView from "@/views/McpView.vue";
import OntologyView from "@/views/OntologyView.vue";
import WikiView from "@/views/WikiView.vue";

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: "/", redirect: "/ontology" },
    { path: "/ontology", name: "ontology", component: OntologyView },
    { path: "/documents", name: "documents", component: DocumentsView },
    { path: "/ask", name: "ask", component: AskView },
    { path: "/retrieval", redirect: "/ask" },
    { path: "/wiki", name: "wiki", component: WikiView },
    { path: "/doctor", name: "doctor", component: DoctorView },
    { path: "/mcp", name: "mcp", component: McpView },
    { path: "/docs/mcp", redirect: "/mcp" },
    { path: "/docs/:page?", name: "docs", component: DocsView },
    { path: "/getting-started", redirect: "/docs/getting-started" },
    { path: "/presets", redirect: "/docs/presets" },
    { path: "/:pathMatch(.*)*", redirect: "/ontology" },
  ],
  scrollBehavior(_to, _from, savedPosition) {
    if (savedPosition) return savedPosition;
    return { top: 0, left: 0 };
  },
});
