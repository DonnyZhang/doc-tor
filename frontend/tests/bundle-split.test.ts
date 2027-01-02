import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, test } from "node:test";
import { fileURLToPath } from "node:url";

const TESTS_DIR = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(TESTS_DIR, "..");
const REPO_ROOT = path.resolve(FRONTEND_DIR, "..");
const WEB_DIR = path.join(REPO_ROOT, "src", "doc_tor", "web");
const ASSETS_DIR = path.join(WEB_DIR, "assets");
const PUBLIC_SW_PATH = path.join(FRONTEND_DIR, "public", "sw.js");
const BUILT_SW_PATH = path.join(WEB_DIR, "sw.js");
const MAX_JS_CHUNK_BYTES = 500 * 1024;
const MIN_ASSET_JS_CHUNKS = 5;

function collectAttrUrls(html: string, tagName: string, attrName: string): string[] {
  const results: string[] = [];
  const tagRegex = new RegExp(`<${tagName}\\b[^>]*>`, "gi");
  const attrRegex = new RegExp(`\\b${attrName}\\s*=\\s*["']([^"']+)["']`, "i");
  for (const tagMatch of html.matchAll(tagRegex)) {
    const attrMatch = tagMatch[0].match(attrRegex);
    if (attrMatch && attrMatch[1]) {
      results.push(attrMatch[1]);
    }
  }
  return results;
}

function mapUrlToWebFile(urlPath: string): string {
  if (urlPath.startsWith("/static/")) {
    return path.join(WEB_DIR, urlPath.slice("/static/".length));
  }
  if (urlPath.startsWith("/")) {
    return path.join(WEB_DIR, urlPath.slice(1));
  }
  return path.join(WEB_DIR, urlPath);
}

function listJsFilesRecursively(dir: string): string[] {
  const collected: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      collected.push(...listJsFilesRecursively(fullPath));
    } else if (entry.isFile() && entry.name.endsWith(".js")) {
      collected.push(fullPath);
    }
  }
  return collected;
}

describe("前端拆包产物与静态资源完整性校验", () => {
  test("index.html 引用的全部脚本与样式链接在磁盘存在且非空", () => {
    const indexPath = path.join(WEB_DIR, "index.html");
    assert.ok(fs.existsSync(indexPath), "缺少 src/doc_tor/web/index.html");
    const html = fs.readFileSync(indexPath, "utf8");

    assert.equal(html.includes("/static/app.js"), false, "index.html 不得继续引用旧单块 /static/app.js");
    assert.equal(html.includes("/static/styles.css"), false, "index.html 不得继续引用旧固定 /static/styles.css");

    const scriptUrls = collectAttrUrls(html, "script", "src").filter((u) => !u.startsWith("data:"));
    const linkUrls = collectAttrUrls(html, "link", "href").filter((u) => !u.startsWith("data:"));
    assert.ok(scriptUrls.length > 0, "index.html 至少应引用一个脚本入口");
    assert.ok(
      linkUrls.some((u) => u.endsWith(".css")),
      "index.html 至少应引用一个 CSS 样式文件",
    );

    for (const refUrl of [...scriptUrls, ...linkUrls]) {
      const targetPath = mapUrlToWebFile(refUrl);
      assert.ok(fs.existsSync(targetPath), `引用资源不存在：${refUrl} -> ${targetPath}`);
      const stat = fs.statSync(targetPath);
      assert.ok(stat.isFile() && stat.size > 0, `引用资源为空文件：${refUrl}`);
    }
  });

  test("不存在旧孤立单块 app.js 或固定 styles.css 残留", () => {
    assert.equal(fs.existsSync(path.join(WEB_DIR, "app.js")), false, "发现旧单块残留 src/doc_tor/web/app.js");
    assert.equal(fs.existsSync(path.join(WEB_DIR, "styles.css")), false, "发现旧单文件残留 src/doc_tor/web/styles.css");
  });

  test("全部产出 JS 分块体积严格小于 500 KiB 且已有效拆包", () => {
    assert.ok(fs.existsSync(ASSETS_DIR), "缺少哈希资产目录 src/doc_tor/web/assets");
    const assetJsFiles = listJsFilesRecursively(ASSETS_DIR);
    assert.ok(
      assetJsFiles.length >= MIN_ASSET_JS_CHUNKS,
      `拆包后 JS 分块数量不足：实际 ${assetJsFiles.length}，期望至少 ${MIN_ASSET_JS_CHUNKS}`,
    );

    const allJsFiles = listJsFilesRecursively(WEB_DIR);
    assert.ok(allJsFiles.length > 0, "未找到任何 JS 构建产物");
    for (const filePath of allJsFiles) {
      const size = fs.statSync(filePath).size;
      const relPath = path.relative(WEB_DIR, filePath);
      assert.ok(size > 0, `JS 产物为空文件：${relPath}`);
      assert.ok(
        size < MAX_JS_CHUNK_BYTES,
        `JS 分块超出 500 KiB 上限：${relPath}（${size} 字节 >= ${MAX_JS_CHUNK_BYTES} 字节）`,
      );
    }
  });

  test("Service Worker 已版本化且移除过时单块硬编码引用", () => {
    assert.ok(fs.existsSync(PUBLIC_SW_PATH), "缺少 frontend/public/sw.js");
    assert.ok(fs.existsSync(BUILT_SW_PATH), "缺少 src/doc_tor/web/sw.js");
    const publicSw = fs.readFileSync(PUBLIC_SW_PATH, "utf8");
    const builtSw = fs.readFileSync(BUILT_SW_PATH, "utf8");

    assert.ok(builtSw.trim().length > 0, "src/doc_tor/web/sw.js 内容为空");
    assert.equal(builtSw, publicSw, "构建产物 sw.js 与源码 frontend/public/sw.js 不一致");
    assert.ok(builtSw.includes("CACHE_NAME"), "sw.js 应定义显式 CACHE_NAME 缓存版本");
    assert.equal(publicSw.includes("/static/app.js"), false, "frontend/public/sw.js 不得硬编码 /static/app.js");
    assert.equal(builtSw.includes("/static/app.js"), false, "src/doc_tor/web/sw.js 不得硬编码 /static/app.js");
    assert.equal(publicSw.includes("/static/styles.css"), false, "frontend/public/sw.js 不得硬编码 /static/styles.css");
    assert.equal(builtSw.includes("/static/styles.css"), false, "src/doc_tor/web/sw.js 不得硬编码 /static/styles.css");
  });
});
