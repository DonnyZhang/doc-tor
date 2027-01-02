import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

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
      cssCodeSplit: false,
      sourcemap: false,
      rollupOptions: {
        output: {
          entryFileNames: "app.js",
          chunkFileNames: "chunks/[name]-[hash].js",
          assetFileNames: (assetInfo) => {
            const name = assetInfo.name || "";
            if (name.endsWith(".css")) return "styles.css";
            return "assets/[name]-[hash][extname]";
          },
        },
      },
    },
  };
});
