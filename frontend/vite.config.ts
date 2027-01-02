import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

const FIREBASE_AUTH_RE = /\/node_modules\/firebase\/auth(?:\/|$)/;
const FIREBASE_FIRESTORE_RE = /\/node_modules\/firebase\/firestore(?:\/|$)/;
const FIREBASE_APP_RE = /\/node_modules\/firebase\/app(?:\/|$)/;

function resolveManualChunk(id: string): string | undefined {
  const normalized = id.replace(/\\/g, "/");
  if (!normalized.includes("/node_modules/")) {
    return undefined;
  }
  if (
    normalized.includes("/node_modules/vue/") ||
    normalized.includes("/node_modules/@vue/") ||
    normalized.includes("/node_modules/vue-router/") ||
    normalized.includes("/node_modules/pinia/") ||
    normalized.includes("/node_modules/vue-demi/")
  ) {
    return "vendor-vue";
  }
  if (
    FIREBASE_AUTH_RE.test(normalized) ||
    normalized.includes("/node_modules/@firebase/auth/")
  ) {
    return "vendor-firebase-auth";
  }
  if (
    normalized.includes("/node_modules/re2js/") ||
    normalized.includes("/node_modules/@firebase/webchannel-wrapper/")
  ) {
    return "vendor-firebase-firestore-deps";
  }
  if (
    FIREBASE_FIRESTORE_RE.test(normalized) ||
    normalized.includes("/node_modules/@firebase/firestore/")
  ) {
    return "vendor-firebase-firestore";
  }
  if (
    FIREBASE_APP_RE.test(normalized) ||
    normalized.includes("/node_modules/@firebase/app/") ||
    normalized.includes("/node_modules/@firebase/component/") ||
    normalized.includes("/node_modules/@firebase/logger/") ||
    normalized.includes("/node_modules/@firebase/util/") ||
    normalized.includes("/node_modules/idb/") ||
    normalized.includes("/node_modules/tslib/")
  ) {
    return "vendor-firebase-core";
  }
  return undefined;
}

export default defineConfig(({ mode }) => {
  const isTauri = mode === "tauri" || Boolean(process.env.TAURI_ENV_PLATFORM);

  return {
    base: isTauri ? "./" : "/static/",
    plugins: [vue()],
    resolve: {
      alias: {
        "@": fileURLToPath(new URL("./src", import.meta.url)),
      },
    },
    server: {
      port: 5173,
      proxy: {
        "/api": "http://127.0.0.1:8000",
        "/health": "http://127.0.0.1:8000",
        "/mcp": "http://127.0.0.1:8000",
      },
    },
    build: {
      outDir: isTauri ? "dist-tauri" : "../src/doc_tor/web",
      emptyOutDir: true,
      cssCodeSplit: true,
      sourcemap: false,
      rollupOptions: {
        output: {
          entryFileNames: "assets/[name]-[hash].js",
          chunkFileNames: "assets/[name]-[hash].js",
          assetFileNames: "assets/[name]-[hash][extname]",
          manualChunks: resolveManualChunk,
        },
      },
    },
  };
});
