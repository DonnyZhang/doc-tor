import { createRouter, createWebHashHistory } from "vue-router";

const AskView = () => import("@/views/AskView.vue");
const DocsView = () => import("@/views/DocsView.vue");
const DoctorView = () => import("@/views/DoctorView.vue");
const DocumentsView = () => import("@/views/DocumentsView.vue");
const McpView = () => import("@/views/McpView.vue");
const OntologyView = () => import("@/views/OntologyView.vue");
const WikiView = () => import("@/views/WikiView.vue");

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
