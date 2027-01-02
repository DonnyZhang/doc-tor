import { createPinia } from "pinia";
import { createApp } from "vue";
import App from "@/App.vue";
import { router } from "@/router";
import { isTauriRuntime } from "@/utils/runtime";
import "@/styles/tokens.css";
import "@/styles/base.css";

const app = createApp(App);
app.use(createPinia());
app.use(router);
app.mount("#app");

if (!isTauriRuntime() && "serviceWorker" in navigator && location.protocol === "https:") {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
      // Non-fatal in environments without SW support.
    });
  });
}
