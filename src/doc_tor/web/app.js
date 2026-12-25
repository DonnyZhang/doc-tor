/* doc-tor Web UI — Vanilla ES Module SPA styled after https://antigravity.google/docs/getting-started/ */

const I18N = {
  "zh-CN": {
    skip_to_content: "跳至主要内容",
    search_placeholder: "搜索",
    open_api_docs: "API 文档",
    ingest_cta: "摄取文档",
    select_theme: "选择主题",
    theme_light: "浅色",
    theme_dark: "深色",
    theme_auto: "自动",
    select_lang: "选择语言",
    nav_getting_started: "快速入门",
    nav_documents: "文档摄取",
    nav_retrieval: "检索与 RAG",
    nav_ontology: "本体图谱",
    nav_wiki: "LLM Wiki",
    nav_presets: "模型预设",
    nav_doctor: "系统诊断",
    nav_schema: "治理规范",
    nav_changelog: "变更日志",
    on_this_page: "本页目录",
    markdown_btn: "Markdown",
    menu_copy_md: "复制 Markdown",
    menu_view_raw: "查看原始 Markdown",
    menu_openapi: "查看 OpenAPI Schema ↗",
    search_dialog_title: "搜索知识库与页面",
    cmd_open: "打开",
    cmd_close: "关闭",
    cmd_hint: "按回车执行实时混合检索",
    quick_ingest_title: "快速摄取文档",
    raw_md_title: "原始 Markdown 内容",
    copied: "已复制到剪贴板",
    copy_btn: "复制",
  },
  en: {
    skip_to_content: "Skip to main content",
    search_placeholder: "Search docs...",
    open_api_docs: "API Docs",
    ingest_cta: "Ingest",
    select_theme: "Select theme",
    theme_light: "Light",
    theme_dark: "Dark",
    theme_auto: "Auto",
    select_lang: "Select language",
    nav_getting_started: "Get started",
    nav_documents: "Documents",
    nav_retrieval: "Search & RAG",
    nav_ontology: "Ontology",
    nav_wiki: "LLM Wiki",
    nav_presets: "Presets",
    nav_doctor: "Doctor",
    nav_schema: "Schema",
    nav_changelog: "Changelog",
    on_this_page: "On this page",
    markdown_btn: "Markdown",
    menu_copy_md: "Copy Markdown",
    menu_view_raw: "View raw Markdown",
    menu_openapi: "View OpenAPI Schema ↗",
    search_dialog_title: "Search knowledge base and pages",
    cmd_open: "Open",
    cmd_close: "Close",
    cmd_hint: "Press Enter for live hybrid search",
    quick_ingest_title: "Quick Ingest Document",
    raw_md_title: "Raw Markdown Content",
    copied: "Copied to clipboard",
    copy_btn: "Copy",
  },
};

const state = {
  lang: localStorage.getItem("doc-tor-lang") || "zh-CN",
  themePref: localStorage.getItem("doc-tor-theme") || "light",
  route: "getting-started",
  wikiSlug: null,
  currentMarkdown: "",
  health: null,
  documents: [],
  entities: [],
  links: [],
  ontologyTypes: [],
  wikiPages: [],
  lintIssues: [],
  presets: null,
  doctor: null,
  selectedEntityId: null,
  activeSurfaceTab: "text",
  activeLintCat: "all",
  lastRag: null,
  lastHits: null,
  lastQuery: "",
  ragStreaming: false,
  ragRerank: true,
  tocObserver: null,
};

function t(key) {
  return (I18N[state.lang] && I18N[state.lang][key]) || I18N["zh-CN"][key] || key;
}

function isZh() {
  return state.lang === "zh-CN";
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function toast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => {
    el.hidden = true;
  }, 2400);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast(t("copied"));
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    toast(t("copied"));
  }
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data && data.detail) detail = String(data.detail);
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

/* =====================================================================
   Theme & Language
   ===================================================================== */
function applyTheme(pref) {
  state.themePref = pref;
  localStorage.setItem("doc-tor-theme", pref);
  const resolved =
    pref === "dark" ||
    (pref === "auto" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches)
      ? "dark"
      : "light";
  document.documentElement.dataset.theme = resolved;
  document.documentElement.dataset.themePref = pref;
  const sel = document.getElementById("theme-select");
  if (sel && sel.value !== pref) sel.value = pref;
}

function applyLang(lang) {
  state.lang = lang === "en" ? "en" : "zh-CN";
  localStorage.setItem("doc-tor-lang", state.lang);
  document.documentElement.lang = state.lang;
  const sel = document.getElementById("lang-select");
  if (sel) sel.value = state.lang;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  const cmdInput = document.getElementById("cmd-search-input");
  if (cmdInput) {
    cmdInput.placeholder = isZh()
      ? "搜索页面、Wiki 或输入关键词执行混合检索..."
      : "Search pages, Wiki, or press Enter for hybrid search...";
  }
  updateAnnouncement();
  renderCurrentRoute();
}

/* =====================================================================
   Data Refresh
   ===================================================================== */
async function refreshOverviewData() {
  const [health, docs, entities, links, types, wikiPages, lintIssues, presets] =
    await Promise.all([
      api("/health").catch(() => ({ status: "error", version: "0.1.0" })),
      api("/api/v1/documents").catch(() => []),
      api("/api/v1/ontology/entities").catch(() => []),
      api("/api/v1/ontology/links").catch(() => []),
      api("/api/v1/ontology/types").catch(() => []),
      api("/api/v1/wiki/pages").catch(() => []),
      api("/api/v1/wiki/lint").catch(() => []),
      api("/api/v1/presets").catch(() => null),
    ]);
  state.health = health;
  state.documents = docs;
  state.entities = entities;
  state.links = links;
  state.ontologyTypes = types;
  state.wikiPages = wikiPages;
  state.lintIssues = lintIssues;
  state.presets = presets;
  updateAnnouncement();
}

function updateAnnouncement() {
  const el = document.getElementById("announcement-text");
  const dot = document.querySelector(".announcement-dot");
  if (!el || !state.health) return;
  const errCount = state.lintIssues.filter((i) => i.severity === "error").length;
  const warnCount = state.lintIssues.filter((i) => i.severity === "warning").length;
  if (state.health.status !== "ok") {
    dot?.classList.add("is-warn");
    el.textContent = isZh() ? "无法连接 doc-tor API 后端服务" : "Unable to reach doc-tor API";
    return;
  }
  if (errCount > 0 || warnCount > 0) {
    dot?.classList.add("is-warn");
    el.textContent = isZh()
      ? `doc-tor API v${state.health.version} 运行中 · Wiki Lint 发现 ${errCount} 个错误 / ${warnCount} 个警告 →`
      : `doc-tor API v${state.health.version} online · Wiki Lint: ${errCount} error(s), ${warnCount} warning(s) →`;
  } else {
    dot?.classList.remove("is-warn");
    el.textContent = isZh()
      ? `doc-tor API v${state.health.version} 运行中 · docs/ Wiki Lint 校验通过（0 问题） →`
      : `doc-tor API v${state.health.version} online · docs/ Wiki Lint passed (0 issues) →`;
  }
}

/* =====================================================================
   Safe Markdown Renderer (for Wiki & Document previews)
   ===================================================================== */
function renderInlineMarkdown(escapedLine) {
  let s = escapedLine;
  // Inline code first via placeholder tokens so links/bold inside code stay literal
  const codeSpans = [];
  s = s.replace(/`([^`]+)`/g, (_m, code) => {
    const idx = codeSpans.length;
    codeSpans.push(`<code>${code}</code>`);
    return `\u0000C${idx}\u0000`;
  });
  // [[slug|Label]] or [[slug]]
  s = s.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_m, target, label) => {
    const slug = target.trim().replace(/\.md$/, "");
    const text = (label || target).trim();
    return `<a href="#/wiki/${encodeURI(slug)}" class="wikilink">${text}</a>`;
  });
  // [text](url) — allow http/https/relative/# only
  s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_m, text, url) => {
    const trimmed = url.trim();
    if (/^(https?:|#|\/)/i.test(trimmed)) {
      const ext = /^https?:/i.test(trimmed) ? ' target="_blank" rel="noopener"' : "";
      return `<a href="${trimmed}"${ext}>${text}</a>`;
    }
    return text;
  });
  // Bold & italic
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  // Restore code spans
  s = s.replace(/\u0000C(\d+)\u0000/g, (_m, i) => codeSpans[Number(i)]);
  return s;
}

function renderMarkdown(md) {
  const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0;
  let headingIdx = 0;

  while (i < lines.length) {
    const line = lines[i];
    // Fenced code block
    if (line.trim().startsWith("```")) {
      const lang = line.trim().slice(3).trim() || "text";
      const codeLines = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      i++;
      const rawCode = codeLines.join("\n");
      out.push(codeCardHtml(lang, rawCode));
      continue;
    }
    // Table
    if (
      line.trim().startsWith("|") &&
      i + 1 < lines.length &&
      /^\s*\|[\s\-:|]+\|\s*$/.test(lines[i + 1])
    ) {
      const headers = line.trim().slice(1, -1).split("|").map((c) => c.trim());
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(lines[i].trim().slice(1, -1).split("|").map((c) => c.trim()));
        i++;
      }
      const thead = headers
        .map((h) => `<th scope="col">${renderInlineMarkdown(esc(h))}</th>`)
        .join("");
      const tbody = rows
        .map(
          (r) =>
            `<tr>${r.map((c) => `<td>${renderInlineMarkdown(esc(c))}</td>`).join("")}</tr>`
        )
        .join("");
      out.push(
        `<div class="table-wrap"><table class="data-table"><thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody></table></div>`
      );
      continue;
    }
    // Headings
    const hm = line.match(/^(#{1,4})\s+(.+)$/);
    if (hm) {
      const level = hm[1].length;
      const text = hm[2].trim();
      headingIdx++;
      const id = `sec-${headingIdx}`;
      out.push(`<h${level} id="${id}" tabindex="-1">${renderInlineMarkdown(esc(text))}</h${level}>`);
      i++;
      continue;
    }
    // Blockquote
    if (line.trim().startsWith(">")) {
      const qLines = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        qLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      out.push(`<blockquote>${renderInlineMarkdown(esc(qLines.join(" ")))}</blockquote>`);
      continue;
    }
    // Unordered list
    if (/^\s*[-*]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(`<li>${renderInlineMarkdown(esc(lines[i].replace(/^\s*[-*]\s+/, "")))}</li>`);
        i++;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }
    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(`<li>${renderInlineMarkdown(esc(lines[i].replace(/^\s*\d+\.\s+/, "")))}</li>`);
        i++;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }
    // Blank line
    if (!line.trim()) {
      i++;
      continue;
    }
    // Paragraph
    const pLines = [line.trim()];
    i++;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith("```") &&
      !lines[i].trim().startsWith("#") &&
      !lines[i].trim().startsWith("|") &&
      !lines[i].trim().startsWith(">") &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      pLines.push(lines[i].trim());
      i++;
    }
    out.push(`<p>${renderInlineMarkdown(esc(pLines.join(" ")))}</p>`);
  }
  return out.join("\n");
}

function codeCardHtml(lang, code) {
  return `
    <div class="code-card">
      <div class="code-card-head">
        <span>${esc(lang)}</span>
        <button type="button" class="code-copy-btn" data-copy="${esc(code)}">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="9" y="9" width="13" height="13" rx="2" />
            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
          </svg>
          <span>${esc(t("copy_btn"))}</span>
        </button>
      </div>
      <pre><code>${esc(code)}</code></pre>
    </div>
  `;
}

/* =====================================================================
   Sidebar, Breadcrumb & Right TOC Scrollspy
   ===================================================================== */
function renderSidebar() {
  const inner = document.getElementById("sidebar-inner");
  if (!inner) return;
  const zh = isZh();
  const wikiGroups = {
    source: state.wikiPages.filter((p) => p.page_type === "source"),
    entity: state.wikiPages.filter((p) => p.page_type === "entity"),
    concept: state.wikiPages.filter((p) => p.page_type === "concept"),
  };

  const linkHtml = (href, label, active, badge = "") => `
    <li>
      <a href="${href}" class="sidebar-link"${active ? ' aria-current="page"' : ""}>
        <span>${esc(label)}</span>
        ${badge ? `<span class="sidebar-badge">${esc(badge)}</span>` : ""}
      </a>
    </li>
  `;

  inner.innerHTML = `
    <div class="sidebar-group">
      <ul class="sidebar-list">
        ${linkHtml("#/getting-started", zh ? "概览" : "Overview", false)}
      </ul>
    </div>
    <div class="sidebar-group">
      <div class="sidebar-group-title">${zh ? "从这里开始" : "START HERE"}</div>
      <ul class="sidebar-list">
        ${linkHtml("#/getting-started", zh ? "快速入门" : "Quickstart", state.route === "getting-started")}
        ${linkHtml("#/documents", zh ? "文档摄取与格式转换" : "Ingestion & Converters", state.route === "documents", String(state.documents.length))}
        ${linkHtml("#/retrieval", zh ? "混合检索与 RAG 问答" : "Hybrid Search & RAG", state.route === "retrieval")}
        ${linkHtml("#/ontology", zh ? "本体建模与关系图谱" : "Ontology & Graph", state.route === "ontology", String(state.entities.length))}
        ${linkHtml("#/presets", zh ? "免费与本地模型预设" : "LLM & Reranker Presets", state.route === "presets")}
        ${linkHtml("#/doctor", zh ? "系统诊断与重索引" : "Doctor & Reindex", state.route === "doctor")}
      </ul>
    </div>
    <div class="sidebar-group">
      <div class="sidebar-group-title">${zh ? "LLM WIKI (DOCS/)" : "LLM WIKI (DOCS/)"}</div>
      <ul class="sidebar-list">
        ${linkHtml("#/wiki", zh ? "Wiki 治理与 Lint 面板" : "Governance & Lint", state.route === "wiki" && !state.wikiSlug, String(state.lintIssues.length))}
        ${linkHtml("#/wiki/index", zh ? "总索引 (index.md)" : "Index (index.md)", state.route === "wiki" && state.wikiSlug === "index")}
        ${linkHtml("#/wiki/schema", zh ? "治理规范 (schema.md)" : "Schema (schema.md)", state.route === "wiki" && state.wikiSlug === "schema")}
        ${linkHtml("#/wiki/log", zh ? "变更日志 (log.md)" : "Activity Log (log.md)", state.route === "wiki" && state.wikiSlug === "log")}
      </ul>
    </div>
    ${
      wikiGroups.concept.length
        ? `<div class="sidebar-group">
            <div class="sidebar-group-title">${zh ? "概念页面" : "CONCEPTS"}</div>
            <ul class="sidebar-list">
              ${wikiGroups.concept.map((p) => linkHtml(`#/wiki/${encodeURI(p.slug)}`, p.title, state.route === "wiki" && state.wikiSlug === p.slug)).join("")}
            </ul>
          </div>`
        : ""
    }
    ${
      wikiGroups.source.length
        ? `<div class="sidebar-group">
            <div class="sidebar-group-title">${zh ? "来源页面" : "SOURCES"}</div>
            <ul class="sidebar-list">
              ${wikiGroups.source.slice(0, 12).map((p) => linkHtml(`#/wiki/${encodeURI(p.slug)}`, p.title, state.route === "wiki" && state.wikiSlug === p.slug)).join("")}
            </ul>
          </div>`
        : ""
    }
    ${
      wikiGroups.entity.length
        ? `<div class="sidebar-group">
            <div class="sidebar-group-title">${zh ? "实体页面" : "ENTITIES"}</div>
            <ul class="sidebar-list">
              ${wikiGroups.entity.slice(0, 12).map((p) => linkHtml(`#/wiki/${encodeURI(p.slug)}`, p.title, state.route === "wiki" && state.wikiSlug === p.slug)).join("")}
            </ul>
          </div>`
        : ""
    }
    <div class="sidebar-group">
      <div class="sidebar-group-title">${zh ? "开发与接口" : "DEVELOPER"}</div>
      <ul class="sidebar-list">
        <li><a href="/docs" target="_blank" rel="noopener" class="sidebar-link"><span>Swagger UI</span><span aria-hidden="true">↗</span></a></li>
        <li><a href="/openapi.json" target="_blank" rel="noopener" class="sidebar-link"><span>OpenAPI JSON</span><span aria-hidden="true">↗</span></a></li>
      </ul>
    </div>
  `;

  document.querySelectorAll(".subnav-pill").forEach((pill) => {
    const active = pill.dataset.section === state.route;
    if (active) pill.setAttribute("aria-current", "page");
    else pill.removeAttribute("aria-current");
  });
}

function renderBreadcrumb(parts) {
  const bc = document.getElementById("breadcrumb");
  if (!bc) return;
  bc.innerHTML = parts
    .map((label, idx) => {
      const isLast = idx === parts.length - 1;
      const sep = idx > 0 ? '<span class="breadcrumb-sep" aria-hidden="true">›</span>' : "";
      return `${sep}<span class="${isLast ? "breadcrumb-current" : ""}">${esc(label)}</span>`;
    })
    .join("");
}

function rebuildToc() {
  const toc = document.getElementById("toc-nav");
  const article = document.getElementById("doc-article");
  if (!toc || !article) return;
  if (state.tocObserver) {
    state.tocObserver.disconnect();
    state.tocObserver = null;
  }
  const headings = [...article.querySelectorAll("h2[id], h3[id]")];
  if (!headings.length) {
    toc.innerHTML = `<span class="toc-link">${isZh() ? "（无章节标题）" : "(No sections)"}</span>`;
    return;
  }
  toc.innerHTML = headings
    .map(
      (h, idx) => `
      <a href="#${esc(h.id)}" class="toc-link level-${h.tagName === "H3" ? "3" : "2"}${idx === 0 ? " target-current" : ""}" data-toc-target="${esc(h.id)}">
        ${esc(h.textContent.trim())}
      </a>`
    )
    .join("");

  toc.querySelectorAll("a[data-toc-target]").forEach((a) => {
    a.addEventListener("click", (e) => {
      e.preventDefault();
      const target = document.getElementById(a.dataset.tocTarget);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        target.focus({ preventScroll: true });
      }
    });
  });

  if (!CSS.supports("scroll-target-group: auto")) {
    const links = [...toc.querySelectorAll("a[data-toc-target]")];
    state.tocObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const id = entry.target.id;
            links.forEach((l) => {
              const active = l.dataset.tocTarget === id;
              l.classList.toggle("target-current", active);
              l.setAttribute("aria-current", active ? "true" : "false");
            });
          }
        }
      },
      { rootMargin: "-25% 0px -65% 0px", threshold: 0 }
    );
    headings.forEach((h) => state.tocObserver.observe(h));
  }
}

/* =====================================================================
   View 1: Getting Started (Mirrors https://antigravity.google/docs/getting-started/)
   ===================================================================== */
function renderGettingStarted() {
  const zh = isZh();
  document.title = `${zh ? "快速入门" : "Get started"} | doc-tor`;
  renderBreadcrumb(
    zh ? ["快速入门", "从这里开始", "快速入门"] : ["Get started", "Start here", "Quickstart"]
  );

  const tabs = [
    { id: "text", label: zh ? "文本 / Markdown" : "Text / Markdown" },
    { id: "upload", label: zh ? "文件上传" : "File Upload" },
    { id: "url", label: zh ? "URL 抓取 (Jina)" : "URL (Jina Reader)" },
    { id: "cli", label: "CLI" },
    { id: "api", label: "REST API" },
  ];

  const tabContent = {
    text: `
      <div class="step-list">
        <div class="step-item">
          <span class="step-num">1</span>
          <div class="step-body">
            <p>${zh ? "使用内置格式转换器（Markdown、TXT、HTML、JSON、CSV）快速写入文档并自动分块、建立 FTS5 与向量索引：" : "Ingest Markdown, TXT, HTML, JSON, or CSV directly with automatic chunking, FTS5, and vector indexing:"}</p>
            ${codeCardHtml("bash", `uv run doc-tor ingest README.md`)}
          </div>
        </div>
        <div class="step-item">
          <span class="step-num">2</span>
          <div class="step-body">
            <p>${zh ? "执行三路融合检索（FTS5 全文 + 向量余弦 + 本体图谱 RRF 融合），支持可选 Reranker：" : "Run hybrid retrieval (FTS5 + vector cosine + ontology graph RRF) with optional reranking:"}</p>
            ${codeCardHtml("bash", `uv run doc-tor search "本体图谱与混合检索" --mode hybrid --top-k 5`)}
          </div>
        </div>
      </div>`,
    upload: `
      <div class="step-list">
        <div class="step-item">
          <span class="step-num">1</span>
          <div class="step-body">
            <p>${zh ? "按需安装可选扩展 <code>markitdown</code>（覆盖 PDF / DOCX / PPTX / XLSX），或使用独立 <code>pdf</code> / <code>office</code> 扩展：" : "Install the optional <code>markitdown</code> extra for PDF/DOCX/PPTX/XLSX, or individual <code>pdf</code> / <code>office</code> extras:"}</p>
            ${codeCardHtml("bash", `uv sync --extra markitdown\nexport DOC_TOR_PREFER_MARKITDOWN=true`)}
          </div>
        </div>
        <div class="step-item">
          <span class="step-num">2</span>
          <div class="step-body">
            <p>${zh ? "前往「文档摄取」页面拖拽/选择本地文件，或通过 multipart 接口直接上传。" : "Use the Documents view to upload a local file, or call the multipart upload endpoint."}</p>
            <div class="action-bar"><a href="#/documents" class="pill-btn pill-primary">${zh ? "前往上传文档" : "Open Documents"}</a></div>
          </div>
        </div>
      </div>`,
    url: `
      <div class="step-list">
        <div class="step-item">
          <span class="step-num">1</span>
          <div class="step-body">
            <p>${zh ? "通过 Jina Reader（<code>r.jina.ai</code>）免 Key 抓取网页并转为干净 Markdown（免费 20 RPM）：" : "Fetch any HTTP/HTTPS webpage via Jina Reader (<code>r.jina.ai</code>) without an API key (20 RPM free):"}</p>
            ${codeCardHtml("bash", `uv run doc-tor ingest-url https://example.com/article --title "示例文章"`)}
          </div>
        </div>
        <div class="step-item">
          <span class="step-num">2</span>
          <div class="step-body">
            <p>${zh ? "如需更高频次（500 RPM + 10M 免费 token），在 <code>.env</code> 配置 <code>DOC_TOR_JINA_API_KEY</code>。" : "For higher rate limits (500 RPM + 10M free tokens), set <code>DOC_TOR_JINA_API_KEY</code> in <code>.env</code>."}</p>
          </div>
        </div>
      </div>`,
    cli: `
      <div class="step-list">
        <div class="step-item">
          <span class="step-num">1</span>
          <div class="step-body">
            <p>${zh ? "查看所有内置的免费云端与本地 LLM / Embedding / Reranker 预设：" : "Inspect built-in free-tier and local LLM, Embedding, and Reranker presets:"}</p>
            ${codeCardHtml("bash", `uv run doc-tor presets`)}
          </div>
        </div>
        <div class="step-item">
          <span class="step-num">2</span>
          <div class="step-body">
            <p>${zh ? "运行 21 条 LLM Wiki 治理 Lint（覆盖出处溯源、时效同步与变更跟踪）：" : "Run all 21 LLM Wiki governance lint rules (provenance, freshness, and change tracking):"}</p>
            ${codeCardHtml("bash", `uv run doc-tor wiki lint --strict`)}
          </div>
        </div>
      </div>`,
    api: `
      <div class="step-list">
        <div class="step-item">
          <span class="step-num">1</span>
          <div class="step-body">
            <p>${zh ? "调用 REST API 摄取文本或发起带引用编号的 RAG 问答：" : "Call the REST API to ingest text or run grounded RAG Q&A with numbered citations:"}</p>
            ${codeCardHtml("bash", `curl -X POST http://127.0.0.1:8000/api/v1/rag/ask \\\n  -H "Content-Type: application/json" \\\n  -d '{"question": "什么是 doc-tor？", "save_to_wiki": false}'`)}
          </div>
        </div>
      </div>`,
  };

  state.currentMarkdown = `# ${zh ? "快速入门" : "Get started"}\n\n${
    zh
      ? "欢迎使用 doc-tor 混合文档知识库！本平台集成了格式转换、分块索引、FTS5+向量+图谱混合检索、本体建模与带 21 条 Lint 治理规则的 LLM Wiki。"
      : "Welcome to doc-tor, a hybrid document knowledge base combining format conversion, chunking, FTS5 + vector + graph hybrid retrieval, ontology modeling, and a governed LLM Wiki."
  }\n`;

  const errCount = state.lintIssues.filter((i) => i.severity === "error").length;
  const warnCount = state.lintIssues.filter((i) => i.severity === "warning").length;

  const article = document.getElementById("doc-article");
  article.innerHTML = `
    <h1 id="page-title" tabindex="-1">${zh ? "快速入门" : "Get started"}</h1>
    <p>${
      zh
        ? "欢迎使用 <strong>doc-tor</strong>！这是一个本地优先的混合文档知识库，支持多格式转换、结构化分块索引、三路融合 RAG 检索、本体实体与关系图谱，以及受 21 条 Lint 规则保护的 Markdown LLM Wiki。"
        : "Welcome to <strong>doc-tor</strong>! A local-first hybrid document knowledge base with multi-format conversion, heading-aware chunking, hybrid RAG retrieval, an ontology knowledge graph, and a governed Markdown LLM Wiki."
    }</p>
    <p>${
      zh
        ? `当前使用默认本地存储 <code>.doc-tor/</code> 与版本化 Wiki 目录 <code>docs/</code>。你也可以随时查看 <a href="#/wiki/schema">LLM Wiki 治理规范</a> 或 <a href="#/presets">免费/本地模型预设</a>。`
        : `Using local storage <code>.doc-tor/</code> and version-controlled Wiki directory <code>docs/</code>. Review the <a href="#/wiki/schema">LLM Wiki Governance Schema</a> or <a href="#/presets">free/local model presets</a> anytime.`
    }</p>

    <div class="stats-grid">
      <div class="stat-card"><div class="stat-label">${zh ? "已摄取文档" : "Documents"}</div><div class="stat-value">${state.documents.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "本体实体" : "Entities"}</div><div class="stat-value">${state.entities.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "关系连边" : "Links"}</div><div class="stat-value">${state.links.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "Wiki 页面" : "Wiki Pages"}</div><div class="stat-value">${state.wikiPages.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "Lint 状态" : "Lint Status"}</div><div class="stat-value" style="color:${errCount ? "var(--danger)" : warnCount ? "var(--caution)" : "var(--tip)"}">${errCount + warnCount === 0 ? (zh ? "通过" : "OK") : `${errCount}/${warnCount}`}</div></div>
    </div>

    <h2 id="setup" tabindex="-1">${zh ? "配置与快速上手" : "Setup & Quickstart"}</h2>
    <div class="surface-tabs-wrapper">
      <div class="surface-tablist-shell">
        <div class="surface-tablist" role="tablist" aria-label="${zh ? "使用方式" : "Surface options"}">
          ${tabs
            .map(
              (tab) =>
                `<button type="button" role="tab" class="surface-tab" data-surface-tab="${tab.id}" aria-selected="${state.activeSurfaceTab === tab.id}">${esc(tab.label)}</button>`
            )
            .join("")}
        </div>
      </div>
      <div class="surface-pane" id="surface-pane" role="tabpanel">
        ${tabContent[state.activeSurfaceTab] || tabContent.text}
      </div>
    </div>

    <div class="callout">
      <div class="callout-title">${zh ? "ℹ 注意" : "ℹ Note"}</div>
      <div>${
        zh
          ? "默认运行模式为<strong>零 API Key 离线可用</strong>（HashingEmbedding + HeuristicLLM）。如需接入真实模型，在 <code>.env</code> 设置 <code>DOC_TOR_LLM_PRESET=gemini</code>（或 <code>openrouter</code> / <code>groq</code> / <code>siliconflow</code> / <code>ollama</code>）即可。注意 GitHub Models 已于 2026-07-30 关停，不在预设列表中。"
          : "Default mode works <strong>offline with zero API keys</strong> (HashingEmbedding + HeuristicLLM). To connect a real model, set <code>DOC_TOR_LLM_PRESET</code> to <code>gemini</code>, <code>openrouter</code>, <code>groq</code>, <code>siliconflow</code>, or keyless local <code>ollama</code>. Note: GitHub Models shut down on 2026-07-30 and is excluded."
      }</div>
    </div>

    <h2 id="core-workflow" tabindex="-1">${zh ? "核心能力矩阵" : "Core Capabilities"}</h2>
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th scope="col">${zh ? "子系统" : "Subsystem"}</th>
            <th scope="col">${zh ? "默认实现" : "Default Implementation"}</th>
            <th scope="col">${zh ? "可选扩展 / 免费云服务" : "Optional Extras / Free Cloud"}</th>
          </tr>
        </thead>
        <tbody>
          <tr><td><strong>${zh ? "格式转换" : "Ingestion"}</strong></td><td>Markdown / TXT / HTML / JSON / CSV</td><td>MarkItDown（PDF/Office）、Jina Reader（免 Key URL 抓取）</td></tr>
          <tr><td><strong>${zh ? "全文与向量" : "Hybrid Storage"}</strong></td><td>SQLite FTS5 + NumPy 余弦向量</td><td>LanceDB、可选 HTTP Reranker（Jina / SiliconFlow）</td></tr>
          <tr><td><strong>${zh ? "本体图谱" : "Ontology Graph"}</strong></td><td>SQLite 持久化 + NetworkX 多跳遍历</td><td>LLM JSON 结构化抽取（支持 6 种内置本体类型）</td></tr>
          <tr><td><strong>${zh ? "LLM Wiki" : "LLM Wiki"}</strong></td><td><code>docs/</code> Markdown + 21 条 Lint 规则</td><td>Quartz v4.5.2 + GitHub Pages 自动发布图谱站点</td></tr>
        </tbody>
      </table>
    </div>

    <h2 id="more-resources" tabindex="-1">${zh ? "更多资源" : "Additional Resources"}</h2>
    <div class="cards-grid">
      <a href="#/documents" class="resource-card">
        <span class="resource-card-tag">${zh ? "摄取" : "INGEST"}</span>
        <h3 class="resource-card-title">${zh ? "管理与摄取文档" : "Manage Documents"}</h3>
        <p class="resource-card-desc">${zh ? "上传本地文件、粘贴文本或通过 Jina Reader 直接抓取网页 URL。" : "Upload local files, paste text, or fetch URLs via Jina Reader."}</p>
      </a>
      <a href="#/retrieval" class="resource-card">
        <span class="resource-card-tag">${zh ? "检索" : "RAG"}</span>
        <h3 class="resource-card-title">${zh ? "混合检索与引用问答" : "Hybrid Search & RAG"}</h3>
        <p class="resource-card-desc">${zh ? "融合全文、向量与图谱三路召回，生成带 [n] 编号引用的回答并一键沉淀到 Wiki。" : "Fuse full-text, vector, and graph hits with grounded [n] citations."}</p>
      </a>
      <a href="#/ontology" class="resource-card">
        <span class="resource-card-tag">${zh ? "图谱" : "GRAPH"}</span>
        <h3 class="resource-card-title">${zh ? "本体实体与关系图谱" : "Ontology & Graph"}</h3>
        <p class="resource-card-desc">${zh ? "可视化实体节点与有向关系边，支持新增实体、属性与连接。" : "Explore entities and typed directed links with an interactive SVG graph."}</p>
      </a>
      <a href="#/wiki" class="resource-card">
        <span class="resource-card-tag">${zh ? "治理" : "WIKI"}</span>
        <h3 class="resource-card-title">${zh ? "LLM Wiki 与 21 条 Lint" : "LLM Wiki & Lint"}</h3>
        <p class="resource-card-desc">${zh ? "浏览 docs/ 页面、检查出处/时效/变更跟踪状态，一键盖章登记。" : "Browse docs/, verify provenance/freshness/tracking, and stamp edits."}</p>
      </a>
    </div>
  `;

  article.querySelectorAll(".surface-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeSurfaceTab = btn.dataset.surfaceTab;
      article.querySelectorAll(".surface-tab").forEach((b) =>
        b.setAttribute("aria-selected", String(b === btn))
      );
      const pane = document.getElementById("surface-pane");
      if (pane) pane.innerHTML = tabContent[state.activeSurfaceTab] || "";
    });
  });

  rebuildToc();
}

/* =====================================================================
   View 2: Documents Ingestion & Management
   ===================================================================== */
function renderDocuments() {
  const zh = isZh();
  document.title = `${zh ? "文档摄取" : "Documents"} | doc-tor`;
  renderBreadcrumb(
    zh ? ["快速入门", "文档摄取与管理"] : ["Get started", "Documents"]
  );
  state.currentMarkdown = `# ${zh ? "文档摄取" : "Documents"}\n\n${zh ? `共 ${state.documents.length} 篇已索引文档。` : `${state.documents.length} indexed document(s).`}`;

  const article = document.getElementById("doc-article");
  article.innerHTML = `
    <h1 id="page-title" tabindex="-1">${zh ? "文档摄取与管理" : "Documents"}</h1>
    <p>${zh ? "支持上传本地文件、粘贴文本内容或通过 Jina Reader 直接抓取网页 URL，摄取后自动分块、建立混合索引、抽取本体实体并可选编译到 <code>docs/</code> Wiki。" : "Upload local files, paste text, or fetch web pages via Jina Reader. Documents are automatically chunked, indexed, ontology-extracted, and optionally compiled into <code>docs/</code>."}</p>

    <h2 id="ingest-panel" tabindex="-1">${zh ? "新增文档" : "Add Document"}</h2>
    <div class="surface-tabs-wrapper">
      <div class="surface-tablist-shell">
        <div class="surface-tablist" role="tablist">
          <button type="button" role="tab" class="surface-tab" data-doc-tab="text" aria-selected="true">${zh ? "文本 / Markdown" : "Text / Markdown"}</button>
          <button type="button" role="tab" class="surface-tab" data-doc-tab="file" aria-selected="false">${zh ? "文件上传" : "File Upload"}</button>
          <button type="button" role="tab" class="surface-tab" data-doc-tab="url" aria-selected="false">${zh ? "URL 抓取 (Jina)" : "URL (Jina Reader)"}</button>
        </div>
      </div>
      <div class="surface-pane" id="doc-ingest-pane" role="tabpanel"></div>
    </div>

    <div class="callout is-caution">
      <div class="callout-title">${zh ? "⚠ Wiki 同步提示" : "⚠ Wiki Sync Tip"}</div>
      <div>${zh ? "取消勾选「同步编译到 docs/ Wiki」可在调试测试时避免改动仓库中受 Git 跟踪的 <code>docs/</code> 目录。" : "Uncheck 'Compile to docs/ Wiki' during scratch testing to avoid modifying Git-tracked files under <code>docs/</code>."}</div>
    </div>

    <h2 id="doc-list" tabindex="-1">${zh ? `已索引文档（${state.documents.length}）` : `Indexed Documents (${state.documents.length})`}</h2>
    ${
      state.documents.length === 0
        ? `<div class="empty-state">${zh ? "知识库暂无文档。请在上方摄取第一篇文档。" : "No documents indexed yet. Ingest one above."}</div>`
        : `<div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th scope="col">${zh ? "标题" : "Title"}</th>
                  <th scope="col">${zh ? "格式" : "Format"}</th>
                  <th scope="col">${zh ? "来源" : "Source"}</th>
                  <th scope="col">${zh ? "哈希" : "Hash"}</th>
                  <th scope="col">${zh ? "操作" : "Actions"}</th>
                </tr>
              </thead>
              <tbody>
                ${state.documents
                  .map(
                    (d) => `
                  <tr>
                    <td><strong>${esc(d.title)}</strong></td>
                    <td><span class="chip is-blue">${esc(d.format)}</span></td>
                    <td><code>${esc(d.source_path || "inline")}</code></td>
                    <td><code>${esc((d.content_hash || "").slice(0, 10))}</code></td>
                    <td>
                      <button type="button" class="pill-btn pill-compact pill-secondary" data-view-doc="${esc(d.id)}">${zh ? "查看" : "View"}</button>
                      <button type="button" class="pill-btn pill-compact pill-outlined" data-del-doc="${esc(d.id)}">${zh ? "删除" : "Delete"}</button>
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>`
    }
  `;

  const renderForm = (kind) => {
    const pane = document.getElementById("doc-ingest-pane");
    if (!pane) return;
    pane.innerHTML = buildIngestFormHtml(kind);
    bindIngestForm(pane, kind, async () => {
      await refreshOverviewData();
      renderSidebar();
      renderDocuments();
    });
  };

  article.querySelectorAll("[data-doc-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      article.querySelectorAll("[data-doc-tab]").forEach((b) =>
        b.setAttribute("aria-selected", String(b === btn))
      );
      renderForm(btn.dataset.docTab);
    });
  });
  renderForm("text");

  article.querySelectorAll("[data-view-doc]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const doc = state.documents.find((d) => d.id === btn.dataset.viewDoc);
      if (doc) openRawDialog(doc.markdown || "", doc.title);
    });
  });
  article.querySelectorAll("[data-del-doc]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/v1/documents/${encodeURIComponent(btn.dataset.delDoc)}`, {
          method: "DELETE",
        });
        toast(zh ? "已删除文档" : "Document deleted");
        await refreshOverviewData();
        renderSidebar();
        renderDocuments();
      } catch (err) {
        toast(err.message);
      }
    });
  });

  rebuildToc();
}

function buildIngestFormHtml(kind) {
  const zh = isZh();
  if (kind === "file") {
    return `
      <form class="form-stack" data-ingest-form="file">
        <div class="field">
          <label for="upload-file-input-${kind}">${zh ? "选择文件（MD / TXT / HTML / JSON / CSV / PDF / Office）" : "Choose file (MD / TXT / HTML / JSON / CSV / PDF / Office)"}</label>
          <input id="upload-file-input-${kind}" name="file" type="file" class="input" required />
        </div>
        <label class="checkbox-label"><input type="checkbox" name="compile_wiki" /> ${zh ? "同步编译到 docs/ Wiki" : "Compile to docs/ Wiki"}</label>
        <div class="action-bar"><button type="submit" class="pill-btn pill-primary">${zh ? "上传并索引" : "Upload & Index"}</button></div>
      </form>`;
  }
  if (kind === "url") {
    return `
      <form class="form-stack" data-ingest-form="url">
        <div class="form-row">
          <div class="field">
            <label for="url-input-${kind}">${zh ? "网页 URL（HTTP/HTTPS）" : "Webpage URL (HTTP/HTTPS)"}</label>
            <input id="url-input-${kind}" name="url" type="url" class="input" placeholder="https://example.com/article" required />
          </div>
          <div class="field">
            <label for="url-title-${kind}">${zh ? "自定义标题（可选）" : "Custom title (optional)"}</label>
            <input id="url-title-${kind}" name="title" type="text" class="input" placeholder="${zh ? "留空则自动提取" : "Auto-detect"}" />
          </div>
        </div>
        <label class="checkbox-label"><input type="checkbox" name="compile_wiki" /> ${zh ? "同步编译到 docs/ Wiki" : "Compile to docs/ Wiki"}</label>
        <div class="action-bar"><button type="submit" class="pill-btn pill-primary">${zh ? "通过 Jina Reader 抓取并索引" : "Fetch & Index"}</button></div>
      </form>`;
  }
  return `
    <form class="form-stack" data-ingest-form="text">
      <div class="form-row">
        <div class="field">
          <label for="text-title-${kind}">${zh ? "文档标题" : "Title"}</label>
          <input id="text-title-${kind}" name="title" type="text" class="input" placeholder="${zh ? "例如：RAG 架构笔记" : "e.g. RAG Design Notes"}" required />
        </div>
        <div class="field">
          <label for="text-fmt-${kind}">${zh ? "内容格式" : "Format"}</label>
          <select id="text-fmt-${kind}" name="format" class="select">
            <option value="markdown">Markdown</option>
            <option value="text">Text</option>
            <option value="html">HTML</option>
            <option value="json">JSON</option>
            <option value="csv">CSV</option>
          </select>
        </div>
      </div>
      <div class="field">
        <label for="text-body-${kind}">${zh ? "正文内容" : "Content"}</label>
        <textarea id="text-body-${kind}" name="content" class="textarea" placeholder="${zh ? "输入正文，可使用 [[实体]] 或 `技术名词` 触发本体抽取..." : "Enter content. Use [[Entities]] or `tech terms` for ontology extraction..."}" required></textarea>
      </div>
      <label class="checkbox-label"><input type="checkbox" name="compile_wiki" /> ${zh ? "同步编译到 docs/ Wiki" : "Compile to docs/ Wiki"}</label>
      <div class="action-bar"><button type="submit" class="pill-btn pill-primary">${zh ? "摄取并建立索引" : "Ingest & Index"}</button></div>
    </form>`;
}

function bindIngestForm(container, kind, onDone) {
  const form = container.querySelector("form");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const zh = isZh();
    const fd = new FormData(form);
    const compileWiki = Boolean(form.querySelector('[name="compile_wiki"]')?.checked);
    const btn = form.querySelector('button[type="submit"]');
    if (btn) btn.disabled = true;
    try {
      let res;
      if (kind === "file") {
        fd.set("compile_wiki", String(compileWiki));
        res = await api("/api/v1/documents/upload", { method: "POST", body: fd });
      } else if (kind === "url") {
        res = await api("/api/v1/documents/ingest-url", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            url: String(fd.get("url") || "").trim(),
            title: String(fd.get("title") || "").trim() || null,
            compile_wiki: compileWiki,
          }),
        });
      } else {
        res = await api("/api/v1/documents/ingest", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: String(fd.get("title") || "").trim(),
            format: String(fd.get("format") || "markdown"),
            content: String(fd.get("content") || ""),
            compile_wiki: compileWiki,
          }),
        });
      }
      toast(
        zh
          ? `已摄取「${res.title}」：${res.chunks} 分块 / ${res.entities} 实体`
          : `Ingested '${res.title}': ${res.chunks} chunks / ${res.entities} entities`
      );
      form.reset();
      if (onDone) await onDone(res);
    } catch (err) {
      toast(`${zh ? "摄取失败：" : "Ingest failed: "}${err.message}`);
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}

/* =====================================================================
   View 3: Hybrid Search & RAG
   ===================================================================== */
async function streamRagAsk(payload, handlers) {
  const res = await fetch("/api/v1/rag/ask/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok || !res.body) {
    if (res.status === 404 || res.status === 405 || res.status === 501 || !res.body) {
      return api("/api/v1/rag/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data && data.detail) detail = String(data.detail);
    } catch {}
    throw new Error(detail);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalResponse = null;

  const dispatchBlock = (block) => {
    const lines = block.split(/\r?\n/);
    let eventName = "message";
    const dataLines = [];
    for (const line of lines) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!dataLines.length) return;
    const rawData = dataLines.join("\n");
    let data = {};
    try {
      data = JSON.parse(rawData);
    } catch {
      return;
    }
    if (eventName === "citations" && handlers.onCitations) {
      handlers.onCitations(data);
    } else if (eventName === "delta" && handlers.onDelta) {
      handlers.onDelta(String(data.text || ""));
    } else if (eventName === "done") {
      finalResponse = data;
      if (handlers.onDone) handlers.onDone(data);
    } else if (eventName === "error") {
      throw new Error(String(data.detail || "RAG stream error"));
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split(/\r?\n\r?\n/);
    buffer = parts.pop() || "";
    for (const block of parts) {
      if (block.trim()) dispatchBlock(block);
    }
  }
  if (buffer.trim()) {
    dispatchBlock(buffer);
  }
  return finalResponse;
}

function renderRagStatusBadges(r, streaming, zh) {
  const badges = [];
  if (streaming) {
    badges.push(
      `<span class="chip is-blue"><span class="rag-streaming-dot" aria-hidden="true"></span> ${zh ? "正在生成..." : "Streaming..."}</span>`
    );
  } else if (r.abstained) {
    badges.push(
      `<span class="chip is-warning">${zh ? "证据不足拒答" : "Abstained"}</span>`
    );
  } else if (r.invalid_citations?.length) {
    const bad = r.invalid_citations.map((n) => `[${esc(n)}]`).join(", ");
    badges.push(
      `<span class="chip is-error">${zh ? `越界引用: ${bad}` : `Invalid citations: ${bad}`}</span>`
    );
  } else if (r.grounded !== false) {
    badges.push(`<span class="chip is-ok">${zh ? "✓ 已溯源" : "✓ Grounded"}</span>`);
  }
  return badges.length ? `<div class="rag-status-row">${badges.join("")}</div>` : "";
}

function renderRetrieval() {
  const zh = isZh();
  document.title = `${zh ? "检索与 RAG" : "Search & RAG"} | doc-tor`;
  renderBreadcrumb(zh ? ["检索与 RAG", "混合检索与引用问答"] : ["Search & RAG", "Hybrid Retrieval"]);

  const article = document.getElementById("doc-article");
  article.innerHTML = `
    <h1 id="page-title" tabindex="-1">${zh ? "混合检索与 RAG 问答" : "Hybrid Search & RAG"}</h1>
    <p>${zh ? "融合 SQLite FTS5 BM25 全文、向量余弦相似度与本体图谱 1 跳扩展（RRF），支持可选 HTTP / 词重叠 Reranker 重排、SSE 流式输出与带编号引用的 grounded 问答。" : "Fuse SQLite FTS5 BM25, cosine vector similarity, and 1-hop ontology graph expansion via RRF with optional reranking, SSE streaming, and grounded [n] citations."}</p>

    <h2 id="search-box" tabindex="-1">${zh ? "检索与提问" : "Query & Ask"}</h2>
    <div class="surface-pane" style="border-block-start:1px solid var(--hairline-strong);border-radius:var(--radius);">
      <form id="retrieval-form" class="form-stack">
        <div class="field">
          <label for="query-input">${zh ? "查询关键词或自然语言问题" : "Search query or question"}</label>
          <input id="query-input" type="text" class="input" value="${esc(state.lastQuery)}" placeholder="${zh ? "例如：doc-tor 如何融合本体图谱与混合检索？" : "e.g. How does doc-tor fuse ontology graph and hybrid search?"}" required />
        </div>
        <div class="form-row">
          <div class="field">
            <label for="mode-select">${zh ? "检索模式" : "Mode"}</label>
            <select id="mode-select" class="select">
              <option value="hybrid">${zh ? "混合检索 (RRF 三路融合)" : "Hybrid (RRF)"}</option>
              <option value="fulltext">${zh ? "全文检索 (SQLite FTS5)" : "Fulltext (FTS5)"}</option>
              <option value="vector">${zh ? "向量检索 (Cosine)" : "Vector (Cosine)"}</option>
              <option value="graph">${zh ? "本体图谱检索 (Graph)" : "Ontology Graph"}</option>
            </select>
          </div>
          <div class="field">
            <label for="topk-input">${zh ? "返回条数 (Top K)" : "Top K"}</label>
            <input id="topk-input" type="number" min="1" max="20" value="5" class="input" />
          </div>
        </div>
        <div class="action-bar">
          <label class="checkbox-label"><input type="checkbox" id="rerank-toggle" ${state.ragRerank ? "checked" : ""} /> ${zh ? "启用 Reranker" : "Enable reranker"}</label>
          <label class="checkbox-label"><input type="checkbox" id="save-wiki-toggle" /> ${zh ? "RAG 回答保存到 docs/concepts/" : "Save RAG note to docs/concepts/"}</label>
        </div>
        <div class="action-bar">
          <button type="submit" data-action="search" class="pill-btn pill-secondary">${zh ? "执行混合检索" : "Search Chunks"}</button>
          <button type="submit" data-action="ask" class="pill-btn pill-primary">${zh ? "生成 RAG 引用回答" : "Ask RAG"}</button>
        </div>
      </form>
    </div>

    <div id="retrieval-output"></div>
  `;

  const renderOutput = () => {
    const out = document.getElementById("retrieval-output");
    if (!out) return;
    let html = "";
    if (state.lastRag) {
      const r = state.lastRag;
      state.currentMarkdown = `# ${r.question}\n\n${r.answer}\n`;
      html += `
        <h2 id="rag-answer" tabindex="-1">${zh ? "RAG 综合回答" : "RAG Answer"}</h2>
        <div class="rag-answer-card">
          ${renderRagStatusBadges(r, state.ragStreaming, zh)}
          <p class="rag-answer-text" id="rag-answer-text">${esc(r.answer)}</p>
          ${
            r.related_entities?.length
              ? `<div class="action-bar">${r.related_entities
                  .map((e) => `<span class="chip is-blue">${esc(e.name)} · ${esc(e.entity_type)}</span>`)
                  .join("")}</div>`
              : ""
          }
        </div>
        ${
          r.citations?.length
            ? `<h3 id="citations">${zh ? "参考引用" : "Citations"}</h3>
               <div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">#</th><th scope="col">${zh ? "来源文档" : "Document"}</th><th scope="col">${zh ? "摘录" : "Excerpt"}</th></tr></thead><tbody>
               ${r.citations
                 .map(
                   (c) => `<tr><td><span class="chip is-blue">[${esc(c.index)}]</span></td><td>${esc(c.document_title)}</td><td>${esc(c.excerpt)}</td></tr>`
                 )
                 .join("")}
               </tbody></table></div>`
            : ""
        }
      `;
    }
    const hits = state.lastHits || state.lastRag?.hits;
    if (hits) {
      html += `<h2 id="search-hits" tabindex="-1">${zh ? `召回片段（${hits.length}）` : `Retrieved Chunks (${hits.length})`}</h2>`;
      if (!hits.length) {
        html += `<div class="empty-state">${zh ? "未找到匹配片段。请先在「文档摄取」页面添加文档。" : "No matching chunks found. Ingest documents first."}</div>`;
      } else {
        html += hits
          .map((h, i) => {
            const chChips = Object.entries(h.scores_by_channel || {})
              .map(([k, v]) => `<span class="chip">${esc(k)}: ${Number(v).toFixed(3)}</span>`)
              .join("");
            const entChips = (h.matched_entities || [])
              .map((e) => `<span class="chip is-blue">${esc(e)}</span>`)
              .join("");
            return `
              <div class="hit-card">
                <div class="hit-head">
                  <span class="hit-title">[${i + 1}] ${esc(h.document_title)}</span>
                  <div class="hit-scores"><span class="chip is-ok">score: ${Number(h.score).toFixed(4)}</span>${chChips}</div>
                </div>
                <p class="hit-body">${esc(h.content)}</p>
                ${entChips ? `<div class="action-bar" style="margin-top:8px;">${entChips}</div>` : ""}
              </div>`;
          })
          .join("");
      }
    }
    out.innerHTML = html;
    rebuildToc();
  };

  renderOutput();

  const form = document.getElementById("retrieval-form");
  form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const action = e.submitter?.dataset.action || "search";
    const query = document.getElementById("query-input").value.trim();
    const mode = document.getElementById("mode-select").value;
    const topK = Number(document.getElementById("topk-input").value) || 5;
    const rerank = Boolean(document.getElementById("rerank-toggle").checked);
    const saveToWiki = Boolean(document.getElementById("save-wiki-toggle").checked);
    state.ragRerank = rerank;
    if (!query) return;
    state.lastQuery = query;
    const buttons = form.querySelectorAll('button[type="submit"]');
    buttons.forEach((b) => {
      b.disabled = true;
    });
    try {
      if (action === "ask") {
        state.lastHits = null;
        state.ragStreaming = true;
        state.lastRag = {
          question: query,
          answer: "",
          citations: [],
          hits: [],
          related_entities: [],
          grounded: true,
          abstained: false,
          invalid_citations: [],
        };
        renderOutput();

        const payload = { question: query, mode, top_k: topK, save_to_wiki: saveToWiki, rerank };
        const finalResp = await streamRagAsk(payload, {
          onCitations: (data) => {
            if (!state.lastRag) return;
            state.lastRag.citations = data.citations || [];
            state.lastRag.hits = data.hits || [];
            state.lastRag.related_entities = data.related_entities || [];
            renderOutput();
          },
          onDelta: (text) => {
            if (!state.lastRag) return;
            state.lastRag.answer += text;
            const ansEl = document.getElementById("rag-answer-text");
            if (ansEl) {
              ansEl.textContent = state.lastRag.answer;
            } else {
              renderOutput();
            }
          },
          onDone: (data) => {
            state.lastRag = data;
          },
        });
        state.ragStreaming = false;
        if (finalResp) {
          state.lastRag = finalResp;
        }
        if (saveToWiki) {
          await refreshOverviewData();
          renderSidebar();
          toast(zh ? "已将 RAG 笔记保存至 docs/concepts/" : "Saved RAG note to docs/concepts/");
        }
      } else {
        state.ragStreaming = false;
        state.lastHits = await api("/api/v1/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query, mode, top_k: topK, rerank }),
        });
        state.lastRag = null;
      }
      renderOutput();
    } catch (err) {
      state.ragStreaming = false;
      renderOutput();
      toast(err.message);
    } finally {
      buttons.forEach((b) => {
        b.disabled = false;
      });
    }
  });
}

/* =====================================================================
   View 4: Ontology Schema & Interactive SVG Graph
   ===================================================================== */
function buildGraphSvg(entities, links, selectedId) {
  if (!entities.length) {
    return `<div class="empty-state">${isZh() ? "暂无本体实体。摄取文档或手动添加实体后即可查看图谱。" : "No entities yet. Ingest documents or add entities to render the graph."}</div>`;
  }
  const shown = entities.slice(0, 28);
  const idSet = new Set(shown.map((e) => e.id));
  const w = 720;
  const h = 400;
  const cx = w / 2;
  const cy = h / 2;
  const radius = Math.min(w, h) * 0.36;
  const pos = new Map();
  shown.forEach((ent, idx) => {
    const angle = (2 * Math.PI * idx) / shown.length - Math.PI / 2;
    const r = shown.length === 1 ? 0 : radius * (idx % 2 === 0 ? 1 : 0.78);
    pos.set(ent.id, { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) });
  });

  const typeColors = {
    Concept: "#3186ff",
    Technology: "#146c2e",
    Document: "#575966",
    Person: "#9a5500",
    Organization: "#1d5ed6",
    Event: "#b3261e",
  };

  const edgeSvg = links
    .filter((l) => idSet.has(l.source_entity_id) && idSet.has(l.target_entity_id))
    .map((l) => {
      const a = pos.get(l.source_entity_id);
      const b = pos.get(l.target_entity_id);
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const hi = selectedId && (l.source_entity_id === selectedId || l.target_entity_id === selectedId);
      return `
        <line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}"
          stroke="${hi ? "#3186ff" : "currentColor"}" stroke-opacity="${hi ? "0.85" : "0.2"}" stroke-width="${hi ? "2" : "1.1"}" />
        ${hi ? `<text x="${mx.toFixed(1)}" y="${(my - 4).toFixed(1)}" text-anchor="middle" class="graph-edge-label">${esc(l.relation_type)}</text>` : ""}
      `;
    })
    .join("");

  const nodeSvg = shown
    .map((ent) => {
      const p = pos.get(ent.id);
      const color = typeColors[ent.entity_type] || "#3186ff";
      const isSel = ent.id === selectedId;
      const shortName = ent.name.length > 14 ? `${ent.name.slice(0, 13)}…` : ent.name;
      return `
        <g class="graph-node" data-node-id="${esc(ent.id)}" role="button" tabindex="0" aria-label="${esc(ent.name)} (${esc(ent.entity_type)})">
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${isSel ? 18 : 13}"
            fill="${color}" fill-opacity="${isSel ? "0.92" : "0.22"}"
            stroke="${color}" stroke-width="${isSel ? "2.5" : "1.6"}" />
          <text x="${p.x.toFixed(1)}" y="${(p.y + (isSel ? 31 : 26)).toFixed(1)}" text-anchor="middle" class="graph-label">${esc(shortName)}</text>
        </g>
      `;
    })
    .join("");

  return `
    <div class="graph-shell">
      <svg class="graph-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="${isZh() ? "本体实体关系图谱" : "Ontology entity relation graph"}">
        ${edgeSvg}
        ${nodeSvg}
      </svg>
    </div>
  `;
}

function renderOntology() {
  const zh = isZh();
  document.title = `${zh ? "本体图谱" : "Ontology"} | doc-tor`;
  renderBreadcrumb(zh ? ["本体图谱", "实体与关系"] : ["Ontology", "Entities & Graph"]);
  state.currentMarkdown = `# ${zh ? "本体图谱" : "Ontology"}\n\n${state.entities.length} entities, ${state.links.length} links.`;

  const selected = state.entities.find((e) => e.id === state.selectedEntityId) || null;
  const article = document.getElementById("doc-article");
  article.innerHTML = `
    <h1 id="page-title" tabindex="-1">${zh ? "本体建模与关系图谱" : "Ontology & Knowledge Graph"}</h1>
    <p>${zh ? "基于 SQLite 持久化与 NetworkX 多跳遍历，支持自定义本体类型、实体属性合并与有向关系边。点击图中节点可查看属性与邻接关系。" : "Persisted in SQLite with NetworkX multi-hop traversal. Click any node to inspect properties and relations."}</p>

    <h2 id="graph-view" tabindex="-1">${zh ? `交互式关系图谱（展示前 ${Math.min(28, state.entities.length)} / ${state.entities.length} 个实体）` : `Interactive Graph (${Math.min(28, state.entities.length)} / ${state.entities.length} entities)`}</h2>
    ${buildGraphSvg(state.entities, state.links, state.selectedEntityId)}

    ${
      selected
        ? `<div class="callout">
            <div class="callout-title">${esc(selected.name)} · ${esc(selected.entity_type)}</div>
            <div>${esc(selected.summary || (zh ? "（暂无摘要）" : "(No summary)"))} · ${zh ? "属性" : "Properties"}: <code>${esc(JSON.stringify(selected.properties || {}))}</code></div>
          </div>`
        : ""
    }

    <h2 id="add-entity" tabindex="-1">${zh ? "新增实体" : "Add Entity"}</h2>
    <div class="surface-pane" style="border-block-start:1px solid var(--hairline-strong);border-radius:var(--radius);">
      <form id="add-entity-form" class="form-stack">
        <div class="form-row">
          <div class="field">
            <label for="ent-name">${zh ? "实体名称" : "Entity Name"}</label>
            <input id="ent-name" name="name" class="input" required placeholder="${zh ? "例如：Hybrid Search" : "e.g. Hybrid Search"}" />
          </div>
          <div class="field">
            <label for="ent-type">${zh ? "本体类型" : "Ontology Type"}</label>
            <select id="ent-type" name="entity_type" class="select">
              ${(state.ontologyTypes.length ? state.ontologyTypes : [{ name: "Concept" }])
                .map((t) => `<option value="${esc(t.name)}">${esc(t.name)}</option>`)
                .join("")}
            </select>
          </div>
        </div>
        <div class="field">
          <label for="ent-summary">${zh ? "摘要（可选）" : "Summary (optional)"}</label>
          <input id="ent-summary" name="summary" class="input" />
        </div>
        <div class="action-bar"><button type="submit" class="pill-btn pill-primary">${zh ? "保存实体" : "Save Entity"}</button></div>
      </form>
    </div>

    <h2 id="schema-types" tabindex="-1">${zh ? "本体类型定义" : "Ontology Schema Types"}</h2>
    <div class="table-wrap">
      <table class="data-table">
        <thead><tr><th scope="col">${zh ? "类型" : "Type"}</th><th scope="col">${zh ? "说明" : "Description"}</th><th scope="col">${zh ? "属性" : "Properties"}</th></tr></thead>
        <tbody>
          ${state.ontologyTypes
            .map(
              (ty) => `<tr>
                <td><span class="chip is-blue">${esc(ty.name)}</span></td>
                <td>${esc(ty.description)}</td>
                <td><code>${esc((ty.properties || []).map((p) => p.name).join(", ") || "-")}</code></td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;

  article.querySelectorAll("[data-node-id]").forEach((node) => {
    const activate = () => {
      state.selectedEntityId = node.dataset.nodeId;
      renderOntology();
    };
    node.addEventListener("click", activate);
    node.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        activate();
      }
    });
  });

  document.getElementById("add-entity-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const ent = await api("/api/v1/ontology/entities", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: String(fd.get("name") || "").trim(),
          entity_type: String(fd.get("entity_type") || "Concept"),
          summary: String(fd.get("summary") || "").trim(),
        }),
      });
      state.selectedEntityId = ent.id;
      toast(zh ? `已保存实体「${ent.name}」` : `Saved entity '${ent.name}'`);
      await refreshOverviewData();
      renderSidebar();
      renderOntology();
    } catch (err) {
      toast(err.message);
    }
  });

  rebuildToc();
}

/* =====================================================================
   View 5: LLM Wiki Reader & 21-Rule Lint Governance
   ===================================================================== */
async function renderWiki() {
  const zh = isZh();
  if (state.wikiSlug) {
    let page = null;
    let loadErr = null;
    try {
      page = await api(`/api/v1/wiki/pages/${encodeURI(state.wikiSlug)}`);
    } catch (err) {
      loadErr = err;
      page = state.wikiPages.find((p) => p.slug === state.wikiSlug) || null;
    }
    if (page) {
      document.title = `${page.title} | doc-tor Wiki`;
      renderBreadcrumb(["LLM Wiki", page.page_type, page.title]);
      state.currentMarkdown = page.body || "";

      const fm = page.frontmatter || {};
      const article = document.getElementById("doc-article");
      article.innerHTML = `
        <div class="wiki-meta-bar">
          <span class="chip is-blue">${esc(page.page_type)}</span>
          <span>slug: <code>${esc(page.slug)}</code></span>
          ${fm.revision ? `<span>rev <strong>${esc(fm.revision)}</strong></span>` : ""}
          ${fm.body_hash ? `<span>body_hash: <code>${esc(fm.body_hash)}</code></span>` : ""}
          ${fm.origin ? `<span class="chip">${esc(fm.origin)}</span>` : ""}
          <button type="button" class="pill-btn pill-compact pill-secondary" id="stamp-this-page" style="margin-inline-start:auto;">
            ${zh ? "盖章登记变更" : "Stamp Page"}
          </button>
        </div>
        ${renderMarkdown(page.body || "")}
        ${
          Array.isArray(fm.changelog) && fm.changelog.length
            ? `<h2 id="changelog" tabindex="-1">${zh ? "变更记录 (Changelog)" : "Changelog"}</h2>
               <div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Rev</th><th scope="col">${zh ? "时间" : "Time"}</th><th scope="col">${zh ? "执行者" : "Actor"}</th><th scope="col">${zh ? "说明" : "Note"}</th></tr></thead><tbody>
               ${fm.changelog
                 .map(
                   (c) => `<tr><td><code>r${esc(c.rev)}</code></td><td><code>${esc(String(c.at || "").slice(0, 19))}</code></td><td>${esc(c.by)}</td><td>${esc(c.note)}</td></tr>`
                 )
                 .join("")}
               </tbody></table></div>`
            : ""
        }
      `;
      document.getElementById("stamp-this-page")?.addEventListener("click", async () => {
        const note = window.prompt(
          zh ? "请输入变更说明（写入 changelog 与 log.md）：" : "Enter change note:"
        );
        if (!note || !note.trim()) return;
        try {
          await api("/api/v1/wiki/stamp", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ slug: page.slug, note: note.trim(), actor: "web-ui" }),
          });
          toast(zh ? "已盖章登记变更" : "Page stamped");
          await refreshOverviewData();
          renderSidebar();
          renderWiki();
        } catch (err) {
          toast(err.message);
        }
      });
      rebuildToc();
      return;
    }
    if (loadErr) {
      document.title = `${zh ? "Wiki 页面加载失败" : "Wiki Page Error"} | doc-tor`;
      renderBreadcrumb(["LLM Wiki", state.wikiSlug]);
      const article = document.getElementById("doc-article");
      article.innerHTML = `
        <h1 id="page-title" tabindex="-1">${zh ? "无法加载 Wiki 页面" : "Unable to load Wiki page"}</h1>
        <div class="callout is-caution">
          <div class="callout-title">${zh ? "⚠ 加载失败" : "⚠ Load Error"}</div>
          <div><code>${esc(state.wikiSlug)}</code> — ${esc(loadErr.message || "Unknown error")}</div>
        </div>
        <p><a href="#/wiki">${zh ? "← 返回 Wiki 治理面板" : "← Back to Wiki Governance"}</a></p>
      `;
      rebuildToc();
      return;
    }
  }

  document.title = `${zh ? "LLM Wiki 治理" : "LLM Wiki Governance"} | doc-tor`;
  renderBreadcrumb(["LLM Wiki", zh ? "治理与 Lint 面板" : "Governance & Lint"]);
  state.currentMarkdown = `# LLM Wiki\n\n${state.wikiPages.length} pages, ${state.lintIssues.length} lint issue(s).`;

  const cats = [
    { id: "all", label: zh ? "全部" : "All" },
    { id: "structure", label: zh ? "结构" : "Structure" },
    { id: "provenance", label: zh ? "出处溯源" : "Provenance" },
    { id: "freshness", label: zh ? "时效同步" : "Freshness" },
    { id: "change_tracking", label: zh ? "变更跟踪" : "Change Tracking" },
  ];
  const filtered =
    state.activeLintCat === "all"
      ? state.lintIssues
      : state.lintIssues.filter((i) => i.category === state.activeLintCat);

  const article = document.getElementById("doc-article");
  article.innerHTML = `
    <h1 id="page-title" tabindex="-1">${zh ? "LLM Wiki 与治理检查" : "LLM Wiki & Governance Lint"}</h1>
    <p>${zh ? "仓库 <code>docs/</code> 目录即默认 LLM Wiki，内置 21 条 Lint 规则防止出处混乱、更新不及时和缺少变更跟踪。" : "<code>docs/</code> is the default LLM Wiki, guarded by 21 lint rules preventing provenance confusion, staleness, and missing change tracking."}</p>

    <div class="action-bar" style="margin-block:16px;">
      <button type="button" class="pill-btn pill-primary" id="btn-compile-wiki">${zh ? "重新编译 Wiki" : "Recompile Wiki"}</button>
      <a href="#/wiki/schema" class="pill-btn pill-outlined">${zh ? "查看治理规范" : "View schema.md"}</a>
      <a href="#/wiki/log" class="pill-btn pill-outlined">${zh ? "查看变更日志" : "View log.md"}</a>
    </div>

    <h2 id="lint-results" tabindex="-1">${zh ? `Lint 检查结果（${filtered.length}）` : `Lint Results (${filtered.length})`}</h2>
    <div class="inner-pill-rail">
      ${cats
        .map(
          (c) => `<button type="button" class="inner-pill-btn" data-lint-cat="${c.id}" aria-pressed="${state.activeLintCat === c.id}">${esc(c.label)}</button>`
        )
        .join("")}
    </div>

    ${
      filtered.length === 0
        ? `<div class="callout is-tip"><div class="callout-title">${zh ? "✓ 检查通过" : "✓ Passed"}</div><div>${zh ? "当前分类下未发现任何出处、时效或变更跟踪问题。" : "No issues found in this category."}</div></div>`
        : `<div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">${zh ? "级别" : "Severity"}</th><th scope="col">Rule</th><th scope="col">${zh ? "页面" : "Page"}</th><th scope="col">${zh ? "说明" : "Message"}</th></tr></thead><tbody>
           ${filtered
             .map(
               (i) => `<tr>
                 <td><span class="chip ${i.severity === "error" ? "is-error" : "is-warning"}">${esc(i.severity)}</span></td>
                 <td><code>${esc(i.rule_id)}</code></td>
                 <td><a href="#/wiki/${encodeURI(i.page_slug)}">${esc(i.page_slug)}</a></td>
                 <td>${esc(i.message)}</td>
               </tr>`
             )
             .join("")}
           </tbody></table></div>`
    }

    <h2 id="wiki-pages" tabindex="-1">${zh ? `全部页面（${state.wikiPages.length}）` : `All Pages (${state.wikiPages.length})`}</h2>
    <div class="cards-grid">
      ${state.wikiPages
        .map(
          (p) => `
        <a href="#/wiki/${encodeURI(p.slug)}" class="resource-card">
          <span class="resource-card-tag">${esc(p.page_type)}</span>
          <h3 class="resource-card-title">${esc(p.title)}</h3>
          <p class="resource-card-desc"><code>${esc(p.slug)}.md</code></p>
        </a>`
        )
        .join("")}
    </div>
  `;

  article.querySelectorAll("[data-lint-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeLintCat = btn.dataset.lintCat;
      renderWiki();
    });
  });
  document.getElementById("btn-compile-wiki")?.addEventListener("click", async () => {
    try {
      const r = await api("/api/v1/wiki/compile", { method: "POST" });
      toast(zh ? `已编译 ${r.compiled} 个页面` : `Compiled ${r.compiled} page(s)`);
      await refreshOverviewData();
      renderSidebar();
      renderWiki();
    } catch (err) {
      toast(err.message);
    }
  });
  rebuildToc();
}

/* =====================================================================
   View 6: Free & Local LLM / Embedding / Reranker Presets
   ===================================================================== */
function renderPresets() {
  const zh = isZh();
  document.title = `${zh ? "模型预设" : "Model Presets"} | doc-tor`;
  renderBreadcrumb(zh ? ["模型预设", "免费与本地 OpenAI 兼容端点"] : ["Presets", "Free & Local Endpoints"]);

  const llmList = state.presets?.llm || [];
  const rerankMap = state.presets?.reranker || {};
  const envSample = `DOC_TOR_LLM_PRESET=gemini\nDOC_TOR_LLM_API_KEY=<your-api-key>\n\n# Reranker (Jina AI 10M free tokens)\nDOC_TOR_RERANKER_PROVIDER=http\nDOC_TOR_RERANKER_BASE_URL=https://api.jina.ai/v1\nDOC_TOR_RERANKER_API_KEY=<your-jina-key>\nDOC_TOR_RERANKER_MODEL=jina-reranker-v2-base-multilingual`;
  state.currentMarkdown = `# ${zh ? "模型预设" : "Model Presets"}\n\n\`\`\`bash\n${envSample}\n\`\`\`\n`;

  const article = document.getElementById("doc-article");
  article.innerHTML = `
    <h1 id="page-title" tabindex="-1">${zh ? "免费与本地模型预设" : "LLM, Embedding & Reranker Presets"}</h1>
    <p>${zh ? "所有预设均基于标准 OpenAI 兼容协议，只需在 <code>.env</code> 中设置 <code>DOC_TOR_LLM_PRESET</code> 即可一键切换。" : "All presets use the standard OpenAI-compatible protocol. Set <code>DOC_TOR_LLM_PRESET</code> in <code>.env</code> to switch providers."}</p>

    <div class="callout is-caution">
      <div class="callout-title">${zh ? "⚠ 停用提示" : "⚠ Deprecation Notice"}</div>
      <div>${zh ? "GitHub Models 已于 <strong>2026-07-30</strong> 关停，已从预设列表中排除。请改用 Gemini、OpenRouter、Groq、Cloudflare Workers AI、SiliconFlow 或本地 Ollama / LM Studio。" : "GitHub Models shut down on <strong>2026-07-30</strong> and is excluded from presets."}</div>
    </div>

    <h2 id="llm-presets" tabindex="-1">${zh ? "LLM 与 Embedding 预设" : "LLM & Embedding Presets"}</h2>
    <div class="table-wrap">
      <table class="data-table">
        <thead><tr><th scope="col">Preset</th><th scope="col">Base URL</th><th scope="col">${zh ? "默认对话模型" : "LLM Model"}</th><th scope="col">Embedding</th><th scope="col">${zh ? "免费额度 / 备注" : "Notes"}</th></tr></thead>
        <tbody>
          ${llmList
            .map(
              (p) => `<tr>
                <td><span class="chip is-blue">${esc(p.name)}</span></td>
                <td><code>${esc(p.base_url)}</code></td>
                <td><code>${esc(p.default_llm_model)}</code></td>
                <td>${p.default_embedding_model ? `<code>${esc(p.default_embedding_model)}</code>` : `<span class="chip">${zh ? "本地回退" : "Local fallback"}</span>`}</td>
                <td>${esc(p.free_tier_note || (p.requires_api_key ? "Requires API key" : "Keyless local"))}</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>

    <h2 id="reranker-presets" tabindex="-1">${zh ? "Reranker 重排预设" : "Reranker Presets"}</h2>
    <div class="table-wrap">
      <table class="data-table">
        <thead><tr><th scope="col">Preset</th><th scope="col">Base URL</th><th scope="col">${zh ? "默认模型" : "Default Model"}</th></tr></thead>
        <tbody>
          ${Object.entries(rerankMap)
            .map(
              ([k, v]) => `<tr>
                <td><span class="chip is-ok">${esc(k)}</span></td>
                <td><code>${esc(v.base_url || "")}</code></td>
                <td><code>${esc(v.default_model || v.model || "")}</code></td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>

    <h2 id="env-example" tabindex="-1">${zh ? ".env 配置示例" : ".env Example"}</h2>
    ${codeCardHtml("bash", envSample)}
  `;
  rebuildToc();
}

/* =====================================================================
   View 7: System Diagnostics (Doctor) & Vector Reindex
   ===================================================================== */
async function renderDoctor(checkNetwork = false, forceFetch = true) {
  const zh = isZh();
  document.title = `${zh ? "系统诊断" : "Doctor"} | doc-tor`;
  renderBreadcrumb(zh ? ["系统诊断", "健康检查与向量重索引"] : ["Doctor", "Diagnostics & Reindex"]);

  const article = document.getElementById("doc-article");
  const draw = (report, loadErr = null) => {
    if (state.route !== "doctor" || !article) return;
    if (!report) {
      article.innerHTML = `
        <h1 id="page-title" tabindex="-1">${zh ? "系统诊断 (Doctor)" : "System Diagnostics (Doctor)"}</h1>
        ${
          loadErr
            ? `<div class="callout is-caution"><div class="callout-title">${zh ? "⚠ 诊断失败" : "⚠ Diagnostics Failed"}</div><div>${esc(loadErr.message)}</div></div>`
            : `<div class="empty-state">${zh ? "正在收集系统诊断信息..." : "Loading system diagnostics..."}</div>`
        }
      `;
      rebuildToc();
      return;
    }

    const counts = report.counts || {};
    const lint = report.wiki_lint || {};
    const emb = report.embedding || {};
    const stored = emb.stored || {};
    const current = emb.current || {};
    const extras = report.optional_extras || {};
    const providers = report.providers || {};
    const embStatus = String(emb.status || "empty");
    const embChipClass =
      embStatus === "ok" ? "is-ok" : embStatus === "mismatch" ? "is-error" : "is-warning";
    const embLabel =
      embStatus === "ok"
        ? zh ? "匹配 (ok)" : "OK"
        : embStatus === "mismatch"
          ? zh ? "维度/模型不匹配 (mismatch)" : "Mismatch"
          : zh ? "空索引 (empty)" : "Empty";
    const storedDims = Array.isArray(stored.dims) && stored.dims.length
      ? stored.dims.join(", ")
      : stored.dim ?? "-";

    state.currentMarkdown = `# doc-tor Doctor\n\n- embedding: ${embStatus}\n- documents: ${counts.documents ?? 0}\n- chunks: ${counts.chunks ?? 0}\n- wiki_lint: ${lint.errors ?? 0} errors / ${lint.warnings ?? 0} warnings\n`;

    article.innerHTML = `
      <h1 id="page-title" tabindex="-1">${zh ? "系统诊断与向量重索引" : "System Diagnostics & Reindex"}</h1>
      <p>${zh ? "检查本地 SQLite 存储、LLM Wiki Lint、Embedding 指纹一致性、可选依赖安装状态与当前模型配置。" : "Inspect SQLite storage counts, Wiki lint health, embedding fingerprint parity, installed extras, and active providers."}</p>

      <div class="action-bar" style="margin-block:14px 20px;">
        <button type="button" class="pill-btn pill-primary" id="btn-reindex-vectors">${zh ? "重建向量索引 (Reindex)" : "Reindex Vectors"}</button>
        <button type="button" class="pill-btn pill-secondary" id="btn-refresh-doctor">${zh ? "刷新诊断" : "Refresh"}</button>
        <button type="button" class="pill-btn pill-outlined" id="btn-check-network">${zh ? "检查网络连通性" : "Check Network"}</button>
      </div>

      <h2 id="doctor-counts" tabindex="-1">${zh ? "存储与 Wiki 概览" : "Storage & Wiki Counts"}</h2>
      <div class="stats-grid">
        <div class="stat-card"><div class="stat-label">${zh ? "文档" : "Documents"}</div><div class="stat-value">${esc(counts.documents ?? 0)}</div></div>
        <div class="stat-card"><div class="stat-label">${zh ? "分块" : "Chunks"}</div><div class="stat-value">${esc(counts.chunks ?? 0)}</div></div>
        <div class="stat-card"><div class="stat-label">${zh ? "实体" : "Entities"}</div><div class="stat-value">${esc(counts.entities ?? 0)}</div></div>
        <div class="stat-card"><div class="stat-label">${zh ? "关系连边" : "Links"}</div><div class="stat-value">${esc(counts.links ?? 0)}</div></div>
        <div class="stat-card"><div class="stat-label">${zh ? "Wiki 页面" : "Wiki Pages"}</div><div class="stat-value">${esc(counts.wiki_pages ?? 0)}</div></div>
        <div class="stat-card"><div class="stat-label">${zh ? "Lint 错误/警告" : "Lint Err/Warn"}</div><div class="stat-value" style="color:${lint.errors ? "var(--danger)" : lint.warnings ? "var(--caution)" : "var(--tip)"}">${esc(lint.errors ?? 0)}/${esc(lint.warnings ?? 0)}</div></div>
      </div>

      <h2 id="embedding-fingerprint" tabindex="-1">${zh ? "Embedding 指纹状态" : "Embedding Fingerprint"}</h2>
      <div class="rag-status-row">
        <span class="chip ${embChipClass}">${esc(embLabel)}</span>
        ${emb.reason ? `<span>${esc(emb.reason)}</span>` : ""}
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th scope="col">${zh ? "对比项" : "Field"}</th><th scope="col">${zh ? "已存储 (kb_meta / vectors)" : "Stored"}</th><th scope="col">${zh ? "当前配置" : "Current"}</th></tr></thead>
          <tbody>
            <tr><td><strong>Provider</strong></td><td><code>${esc(stored.provider || "-")}</code></td><td><code>${esc(current.provider || "-")}</code></td></tr>
            <tr><td><strong>Model</strong></td><td><code>${esc(stored.model || "-")}</code></td><td><code>${esc(current.model || "-")}</code></td></tr>
            <tr><td><strong>Dimension</strong></td><td><code>${esc(storedDims)}</code></td><td><code>${esc(current.dim ?? "-")}</code></td></tr>
          </tbody>
        </table>
      </div>

      <h2 id="optional-extras" tabindex="-1">${zh ? "可选依赖扩展" : "Optional Extras"}</h2>
      <div class="doctor-chips">
        ${Object.entries(extras)
          .map(
            ([name, ok]) => `<span class="chip ${ok ? "is-ok" : ""}">${ok ? "✓" : "○"} ${esc(name)}</span>`
          )
          .join("")}
      </div>

      <h2 id="active-providers" tabindex="-1">${zh ? "当前 Provider 与路径" : "Active Providers & Paths"}</h2>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th scope="col">${zh ? "配置项" : "Key"}</th><th scope="col">${zh ? "当前值" : "Value"}</th></tr></thead>
          <tbody>
            <tr><td><code>llm_provider</code></td><td><code>${esc(providers.llm_provider || "-")}</code></td></tr>
            <tr><td><code>llm_preset</code></td><td><code>${esc(providers.llm_preset || "none")}</code></td></tr>
            <tr><td><code>llm_model</code></td><td><code>${esc(providers.llm_model || "-")}</code></td></tr>
            <tr><td><code>embedding_provider</code></td><td><code>${esc(providers.embedding_provider || "-")}</code></td></tr>
            <tr><td><code>embedding_model</code></td><td><code>${esc(providers.embedding_model || "-")}</code></td></tr>
            <tr><td><code>reranker_provider</code></td><td><code>${esc(providers.reranker_provider || "none")}</code></td></tr>
            <tr><td><code>jina_api_key_set</code></td><td><span class="chip ${providers.jina_api_key_set ? "is-ok" : ""}">${esc(providers.jina_api_key_set ? "true" : "false")}</span></td></tr>
            <tr><td><code>data_dir</code></td><td><code>${esc(report.data_dir || "-")}</code></td></tr>
            <tr><td><code>db_path</code></td><td><code>${esc(report.db_path || "-")}</code></td></tr>
            <tr><td><code>wiki_dir</code></td><td><code>${esc(report.wiki_dir || "-")}</code></td></tr>
          </tbody>
        </table>
      </div>

      ${
        report.network
          ? `<h2 id="network-probe" tabindex="-1">${zh ? "网络连通性探测" : "Network Probe"}</h2>
             <div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Endpoint</th><th scope="col">URL</th><th scope="col">${zh ? "状态" : "Status"}</th></tr></thead><tbody>
             ${Object.entries(report.network)
               .map(
                 ([key, info]) => `<tr>
                   <td><code>${esc(key)}</code></td>
                   <td><code>${esc(info.url || "-")}</code></td>
                   <td><span class="chip ${info.ok ? "is-ok" : "is-error"}">${esc(info.ok ? `OK (${info.status ?? ""})` : info.error || "FAIL")}</span></td>
                 </tr>`
               )
               .join("")}
             </tbody></table></div>`
          : ""
      }
    `;

    document.getElementById("btn-refresh-doctor")?.addEventListener("click", () => {
      renderDoctor(false, true);
    });
    document.getElementById("btn-check-network")?.addEventListener("click", () => {
      renderDoctor(true, true);
    });
    document.getElementById("btn-reindex-vectors")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await api("/api/v1/reindex", { method: "POST" });
        toast(
          zh
            ? `已完成重索引：${res.documents ?? 0} 篇文档 / ${res.chunks ?? 0} 分块 (dim=${res.embedding_dim ?? "-"})`
            : `Reindexed ${res.documents ?? 0} doc(s) / ${res.chunks ?? 0} chunk(s) (dim=${res.embedding_dim ?? "-"})`
        );
        await refreshOverviewData();
        renderSidebar();
        await renderDoctor(false, true);
      } catch (err) {
        toast(`${zh ? "重索引失败：" : "Reindex failed: "}${err.message}`);
        btn.disabled = false;
      }
    });
    rebuildToc();
  };

  if (state.doctor && !forceFetch) {
    draw(state.doctor);
    return;
  }
  draw(state.doctor);
  try {
    const query = checkNetwork ? "?check_network=true" : "";
    const fresh = await api(`/api/v1/doctor${query}`);
    state.doctor = fresh;
    draw(fresh);
  } catch (err) {
    draw(state.doctor, err);
    toast(err.message);
  }
}

/* =====================================================================
   Router & Event Wiring
   ===================================================================== */
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "").trim();
  if (!raw || raw === "getting-started") {
    state.route = "getting-started";
    state.wikiSlug = null;
  } else if (raw.startsWith("wiki/")) {
    state.route = "wiki";
    state.wikiSlug = decodeURI(raw.slice(5));
  } else if (["documents", "retrieval", "ontology", "wiki", "presets", "doctor"].includes(raw)) {
    state.route = raw;
    state.wikiSlug = null;
  } else {
    state.route = "getting-started";
    state.wikiSlug = null;
  }
}

function renderCurrentRoute() {
  renderSidebar();
  if (state.route === "documents") renderDocuments();
  else if (state.route === "retrieval") renderRetrieval();
  else if (state.route === "ontology") renderOntology();
  else if (state.route === "wiki") renderWiki();
  else if (state.route === "presets") renderPresets();
  else if (state.route === "doctor") renderDoctor();
  else renderGettingStarted();
  closeMobileDrawer();
}

function openRawDialog(content, title) {
  const dlg = document.getElementById("raw-dialog");
  document.getElementById("raw-dialog-title").textContent = title || t("raw_md_title");
  document.getElementById("raw-dialog-code").textContent = content || "";
  dlg?.showModal();
}

function openSearchDialog() {
  const dlg = document.getElementById("search-dialog");
  if (!dlg) return;
  renderCmdResults("");
  dlg.showModal();
  const input = document.getElementById("cmd-search-input");
  if (input) {
    input.value = "";
    input.focus();
  }
}

function renderCmdResults(q) {
  const box = document.getElementById("cmd-search-results");
  if (!box) return;
  const zh = isZh();
  const items = [
    { label: zh ? "快速入门" : "Get started", sub: "#/getting-started", href: "#/getting-started" },
    { label: zh ? "文档摄取与管理" : "Documents", sub: "#/documents", href: "#/documents" },
    { label: zh ? "混合检索与 RAG 问答" : "Search & RAG", sub: "#/retrieval", href: "#/retrieval" },
    { label: zh ? "本体建模与关系图谱" : "Ontology & Graph", sub: "#/ontology", href: "#/ontology" },
    { label: zh ? "LLM Wiki 与 21 条 Lint" : "LLM Wiki & Lint", sub: "#/wiki", href: "#/wiki" },
    { label: zh ? "免费与本地模型预设" : "Model Presets", sub: "#/presets", href: "#/presets" },
    { label: zh ? "系统诊断与重索引" : "Doctor & Reindex", sub: "#/doctor", href: "#/doctor" },
    ...state.wikiPages.map((p) => ({
      label: `${p.title}`,
      sub: `wiki: ${p.slug}`,
      href: `#/wiki/${encodeURI(p.slug)}`,
    })),
  ];
  const needle = q.trim().toLowerCase();
  const filtered = needle
    ? items.filter((it) => it.label.toLowerCase().includes(needle) || it.sub.toLowerCase().includes(needle))
    : items.slice(0, 10);

  let html = filtered
    .slice(0, 12)
    .map(
      (it) => `<button type="button" class="cmd-item" data-cmd-href="${esc(it.href)}"><span>${esc(it.label)}</span><span class="cmd-item-sub">${esc(it.sub)}</span></button>`
    )
    .join("");
  if (needle) {
    html = `<button type="button" class="cmd-item" data-cmd-search="${esc(q.trim())}"><span>${zh ? `执行混合检索：「${esc(q.trim())}」` : `Hybrid search: "${esc(q.trim())}"`}</span><span class="cmd-item-sub">↵</span></button>` + html;
  }
  box.innerHTML = html || `<div class="empty-state">${zh ? "无匹配页面" : "No matching pages"}</div>`;
  box.querySelectorAll("[data-cmd-href]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("search-dialog")?.close();
      location.hash = btn.dataset.cmdHref;
    });
  });
  box.querySelectorAll("[data-cmd-search]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const query = btn.dataset.cmdSearch;
      document.getElementById("search-dialog")?.close();
      state.lastQuery = query;
      location.hash = "#/retrieval";
      setTimeout(() => {
        const input = document.getElementById("query-input");
        if (input) {
          input.value = query;
          document.querySelector('#retrieval-form button[data-action="search"]')?.click();
        }
      }, 60);
    });
  });
}

function closeMobileDrawer() {
  document.getElementById("sidebar-pane")?.classList.remove("is-open");
  const bd = document.getElementById("sidebar-backdrop");
  if (bd) bd.hidden = true;
  document.getElementById("mobile-menu-btn")?.setAttribute("aria-expanded", "false");
}

function installClosedByFallback() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  const outside = (e, dlg) => {
    const r = dlg.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
    let downOutside = false;
    dlg.addEventListener("pointerdown", (e) => {
      downOutside = outside(e, dlg);
    });
    dlg.addEventListener("pointerup", (e) => {
      if (downOutside && outside(e, dlg)) dlg.close();
    });
  }
}

async function init() {
  applyTheme(state.themePref);
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if (state.themePref === "auto") applyTheme("auto");
  });

  if (localStorage.getItem("doc-tor-announcement") === "hidden") {
    document.documentElement.dataset.announcement = "hidden";
  }

  document.getElementById("theme-select")?.addEventListener("change", (e) => applyTheme(e.target.value));
  document.getElementById("lang-select")?.addEventListener("change", (e) => applyLang(e.target.value));
  document.getElementById("search-trigger")?.addEventListener("click", openSearchDialog);
  document.getElementById("announcement-close")?.addEventListener("click", () => {
    document.documentElement.dataset.announcement = "hidden";
    localStorage.setItem("doc-tor-announcement", "hidden");
  });

  document.getElementById("quick-ingest-btn")?.addEventListener("click", () => {
    const body = document.getElementById("ingest-dialog-body");
    if (body) {
      body.innerHTML = buildIngestFormHtml("text");
      bindIngestForm(body, "text", async () => {
        document.getElementById("ingest-dialog")?.close();
        await refreshOverviewData();
        renderCurrentRoute();
      });
    }
    document.getElementById("ingest-dialog")?.showModal();
  });

  document.getElementById("action-copy-md")?.addEventListener("click", () => {
    document.getElementById("markdown-menu")?.hidePopover?.();
    copyText(state.currentMarkdown || "");
  });
  document.getElementById("action-view-raw")?.addEventListener("click", () => {
    document.getElementById("markdown-menu")?.hidePopover?.();
    openRawDialog(state.currentMarkdown || "", t("raw_md_title"));
  });

  // Position popover menu relative to trigger button fallback where anchor positioning isn't supported
  const mdMenu = document.getElementById("markdown-menu");
  const mdBtn = document.getElementById("markdown-menu-btn");
  mdMenu?.addEventListener("toggle", (e) => {
    if (e.newState === "open" && mdBtn) {
      const r = mdBtn.getBoundingClientRect();
      mdMenu.style.top = `${r.bottom + 6}px`;
      mdMenu.style.left = `${Math.max(12, Math.min(r.right - 188, window.innerWidth - 200))}px`;
    }
  });

  // Mobile drawer
  document.getElementById("mobile-menu-btn")?.addEventListener("click", () => {
    const pane = document.getElementById("sidebar-pane");
    const open = pane.classList.toggle("is-open");
    document.getElementById("sidebar-backdrop").hidden = !open;
    document.getElementById("mobile-menu-btn").setAttribute("aria-expanded", String(open));
  });
  document.getElementById("sidebar-backdrop")?.addEventListener("click", closeMobileDrawer);

  // Command palette input & Ctrl+K
  const cmdInput = document.getElementById("cmd-search-input");
  cmdInput?.addEventListener("input", () => renderCmdResults(cmdInput.value));
  cmdInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && cmdInput.value.trim()) {
      e.preventDefault();
      const first = document.querySelector("#cmd-search-results .cmd-item");
      first?.click();
    }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openSearchDialog();
    }
  });

  // Delegated copy buttons inside code cards
  document.addEventListener("click", (e) => {
    const copyBtn = e.target.closest("[data-copy]");
    if (copyBtn) {
      copyText(copyBtn.dataset.copy);
    }
  });

  installClosedByFallback();
  window.addEventListener("hashchange", () => {
    parseHash();
    renderCurrentRoute();
    window.scrollTo({ top: 0 });
  });

  parseHash();
  await refreshOverviewData();
  applyLang(state.lang);
}

init();
