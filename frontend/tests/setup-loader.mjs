/**
 * Node 26 内置模块加载钩子，用于零新增依赖执行 TypeScript 离线单元测试。
 *
 * 能力范围：
 * - 解析 `@/*` 别名与省略扩展名的 `.ts` 导入；
 * - 使用仓库既有 `typescript` 依赖即时转译 `.ts` 源码，并将 `import.meta.env` 映射为可控测试环境变量；
 * - 虚拟拦截 `@tauri-apps/api/core`、`firebase/*`、`vue-router` 及 Firebase 配置文件，统一路由至测试夹具。
 */

import fs from "node:fs";
import { registerHooks } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const srcRoot = path.resolve(frontendRoot, "src");

const VIRTUAL_PREFIX = "virtual:doc-tor-test/";
const VIRTUAL_MODULES = new Set([
  "@tauri-apps/api/core",
  "firebase/app",
  "firebase/auth",
  "firebase/firestore",
  "vue-router",
]);

function resolveFileCandidate(basePath) {
  const candidates = [
    basePath,
    `${basePath}.ts`,
    `${basePath}.mjs`,
    `${basePath}.js`,
    path.join(basePath, "index.ts"),
    path.join(basePath, "index.js"),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return pathToFileURL(candidate).href;
    }
  }
  return null;
}

function virtualSource(specifier) {
  const h = "globalThis.__DOC_TOR_TEST_HARNESS__";
  switch (specifier) {
    case "@tauri-apps/api/core":
      return `
        export function invoke(cmd, args) {
          return ${h}.invoke(cmd, args);
        }
      `;
    case "firebase/app":
      return `
        export function initializeApp(config) {
          return { config };
        }
      `;
    case "firebase/auth":
      return `
        export const browserLocalPersistence = { type: "LOCAL" };
        export function getAuth() {
          return ${h}?.firebase?.auth ?? { currentUser: null };
        }
        export function setPersistence() {
          return Promise.resolve();
        }
        export class GoogleAuthProvider {
          constructor() {
            this.scopes = [];
            this.params = {};
          }
          addScope(scope) {
            this.scopes.push(scope);
          }
          setCustomParameters(params) {
            this.params = { ...this.params, ...params };
          }
          static credential(idToken, accessToken) {
            return { providerId: "google.com", idToken, accessToken };
          }
          static credentialFromResult(result) {
            return result?.credential ?? null;
          }
        }
        export function onAuthStateChanged(_auth, callback) {
          return ${h}.firebase.onAuthStateChanged(callback);
        }
        export function signInWithCredential(_auth, credential) {
          return ${h}.firebase.signInWithCredential(credential);
        }
        export function signInWithPopup(_auth, provider) {
          return ${h}.firebase.signInWithPopup(provider);
        }
        export function reauthenticateWithPopup(user, provider) {
          return ${h}.firebase.reauthenticateWithPopup(user, provider);
        }
        export function signOut(_auth) {
          return ${h}.firebase.signOut();
        }
      `;
    case "firebase/firestore":
      return `
        export function getFirestore() {
          return { kind: "mock-firestore" };
        }
        export function doc(_db, ...segments) {
          return { path: segments.join("/") };
        }
        export function getDoc(ref) {
          return ${h}.firestore.getDoc(ref);
        }
        export function setDoc(ref, data) {
          return ${h}.firestore.setDoc(ref, data);
        }
        export function updateDoc(ref, data) {
          return ${h}.firestore.updateDoc(ref, data);
        }
        export function serverTimestamp() {
          return { __serverTimestamp: true };
        }
      `;
    case "vue-router":
      return `
        export function useRoute() {
          return ${h}.router.route;
        }
        export function useRouter() {
          return ${h}.router.instance;
        }
      `;
    case "firebase-applet-config.json":
      return `
        export default {
          apiKey: "test-api-key",
          authDomain: "test.local",
          projectId: "test-project",
          firestoreDatabaseId: "(default)",
        };
      `;
    default:
      return null;
  }
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (VIRTUAL_MODULES.has(specifier)) {
      return {
        url: `${VIRTUAL_PREFIX}${specifier}`,
        shortCircuit: true,
      };
    }
    if (specifier.endsWith("firebase-applet-config.json")) {
      return {
        url: `${VIRTUAL_PREFIX}firebase-applet-config.json`,
        shortCircuit: true,
      };
    }
    if (specifier.startsWith("@/")) {
      const target = resolveFileCandidate(path.join(srcRoot, specifier.slice(2)));
      if (target) {
        return { url: target, shortCircuit: true };
      }
    }
    if (
      (specifier.startsWith("./") || specifier.startsWith("../")) &&
      context.parentURL?.startsWith("file:")
    ) {
      const parentDir = path.dirname(fileURLToPath(context.parentURL));
      const target = resolveFileCandidate(path.resolve(parentDir, specifier));
      if (target) {
        return { url: target, shortCircuit: true };
      }
    }
    return nextResolve(specifier, context);
  },

  load(url, context, nextLoad) {
    if (url.startsWith(VIRTUAL_PREFIX)) {
      const key = url.slice(VIRTUAL_PREFIX.length);
      const source = virtualSource(key);
      if (source !== null) {
        return {
          format: "module",
          source,
          shortCircuit: true,
        };
      }
    }

    if (url.startsWith("file:") && url.endsWith(".ts")) {
      const filePath = fileURLToPath(url);
      const rawSource = fs.readFileSync(filePath, "utf8");
      const patchedSource = rawSource.replaceAll(
        "import.meta.env",
        "(globalThis.__DOC_TOR_TEST_ENV__ ?? {})",
      );
      const transpiled = ts.transpileModule(patchedSource, {
        fileName: filePath,
        compilerOptions: {
          module: ts.ModuleKind.ESNext,
          target: ts.ScriptTarget.ES2022,
          esModuleInterop: true,
          isolatedModules: true,
          sourceMap: false,
        },
      });
      return {
        format: "module",
        source: transpiled.outputText,
        shortCircuit: true,
      };
    }

    return nextLoad(url, context);
  },
});
