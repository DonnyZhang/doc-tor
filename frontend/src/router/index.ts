import { createRouter, createWebHashHistory } from "vue-router";
import AskView from "@/views/AskView.vue";
import DocsView from "@/views/DocsView.vue";
import DoctorView from "@/views/DoctorView.vue";
import DocumentsView from "@/views/DocumentsView.vue";
import OntologyView from "@/views/OntologyView.vue";
import WikiView from "@/views/WikiView.vue";

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: "/", redirect: "/ask" },
    { path: "/ask", name: "ask", component: AskView },
    { path: "/retrieval", redirect: "/ask" },
    { path: "/documents", name: "documents", component: DocumentsView },
    { path: "/wiki", name: "wiki", component: WikiView },
    { path: "/ontology", name: "ontology", component: OntologyView },
    { path: "/doctor", name: "doctor", component: DoctorView },
    { path: "/docs/:page?", name: "docs", component: DocsView },
    { path: "/getting-started", redirect: "/docs/getting-started" },
    { path: "/presets", redirect: "/docs/presets" },
    { path: "/:pathMatch(.*)*", redirect: "/ask" },
  ],
});
