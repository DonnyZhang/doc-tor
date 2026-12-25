/* doc-tor Web UI — Clean app-first workspace.
   All tutorial & reference docs live under #/docs. */

const I18N = {
  "zh-CN": {
    skip_to_content: "跳至主要内容",
    search_placeholder: "搜索文档、笔记...",
    ingest_cta: "添加",
    search_dialog_title: "搜索文档与功能",
    quick_ingest_title: "添加文档",
    add_entity_title: "新建实体",
    raw_md_title: "内容预览",
    copy_btn: "复制",
    copied: "已复制",
  },
  en: {
    skip_to_content: "Skip to main content",
    search_placeholder: "Search docs, notes...",
    ingest_cta: "Add",
    search_dialog_title: "Search workspace",
    quick_ingest_title: "Add Document",
    add_entity_title: "New Entity",
    raw_md_title: "Preview",
    copy_btn: "Copy",
    copied: "Copied",
  },
};

const state = {
  lang: localStorage.getItem("doc-tor-lang") || "zh-CN",
  themePref: localStorage.getItem("doc-tor-theme") || "light",
  route: "ask", // ask | documents | wiki | ontology | doctor | docs
  docsPage: "getting-started", // getting-started | presets | schema | log
  wikiSlug: null,
  wikiTab: "pages", // pages | lint
  wikiTypeFilter: "all",
  activeLintCat: "all",
  askMode: "rag", // rag | search
  askChannel: "hybrid",
  askRerank: true,
  askSaveWiki: false,
  docFilter: "",
  docsTab: "list", // list | runs
  processingRuns: [],
  ontologyTab: "graph", // graph | list | types
  selectedEntityId: null,
  ingestTab: "file", // file | url | text
  docsSetupTab: "text",
  lastQuery: "",
  lastRag: null,
  lastHits: null,
  ragStreaming: false,
  conversations: [],
  activeConversationId: null,
  activeConversation: null,
  docTags: [],
  selectedDocTag: "",
  askTag: "",
  selectedNeighbors: null,
  health: null,
  documents: [],
  entities: [],
  links: [],
  ontologyTypes: [],
  wikiPages: [],
  lintIssues: [],
  presets: null,
  doctor: null,
  tocObserver: null,
};

const ICONS = {
  ask: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  docs_list: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>',
  wiki: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
  graph: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="7" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M8.3 7.2 15.6 7m-8.4 1.2L10.7 16m6-6.8-3.4 6.7"/></svg>',
  status: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
  guide: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.2a2.5 2.5 0 1 1 3.7 2.2c-.8.4-1.2.9-1.2 1.8m0 3.3h.01"/></svg>',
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

function fmtDate(iso) {
  if (!iso) return "-";
  return String(iso).replace("T", " ").slice(0, 16);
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
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  toast(t("copied"));
}

const API_TOKEN_STORAGE_KEY = "doc-tor-api-token";
let _tokenPromptOpen = false;

function getApiToken() {
  try {
    return (localStorage.getItem(API_TOKEN_STORAGE_KEY) || "").trim();
  } catch {
    return "";
  }
}

function setApiToken(token) {
  const cleaned = String(token || "").trim();
  try {
    if (cleaned) localStorage.setItem(API_TOKEN_STORAGE_KEY, cleaned);
    else localStorage.removeItem(API_TOKEN_STORAGE_KEY);
  } catch {}
}

function withAuthHeaders(headers = {}) {
  const next = new Headers(headers);
  const token = getApiToken();
  if (token && !next.has("Authorization")) {
    next.set("Authorization", `Bearer ${token}`);
  }
  return next;
}

function openApiTokenDialog({ onSaved = null } = {}) {
  if (_tokenPromptOpen) return;
  _tokenPromptOpen = true;
  const zh = isZh();
  const current = getApiToken();
  openFormDialog(
    zh ? "API 访问令牌 (Bearer Token)" : "API Access Token (Bearer)",
    `<form class="form-stack" id="api-token-form">
      <div class="field">
        <label for="api-token-input">${zh ? "当后端启用了 DOC_TOR_API_TOKEN 时，在此填写令牌（仅保存在当前浏览器 localStorage）。" : "Enter the token when DOC_TOR_API_TOKEN is enabled (stored locally in this browser)."}</label>
        <input id="api-token-input" name="token" type="password" class="input" placeholder="Bearer token" value="${esc(current)}" autocomplete="off" />
      </div>
      <div class="form-actions" style="justify-content:space-between;">
        <button type="button" class="btn btn-ghost btn-sm" id="api-token-clear-btn">${zh ? "清除令牌" : "Clear token"}</button>
        <div class="row-actions">
          <button type="button" class="btn btn-sm" data-close-dialog="form-dialog">${zh ? "取消" : "Cancel"}</button>
          <button type="submit" class="btn btn-primary btn-sm">${zh ? "保存并刷新" : "Save & reload"}</button>
        </div>
      </div>
    </form>`,
    {
      onMount: () => {
        const dlg = document.getElementById("form-dialog");
        dlg?.addEventListener(
          "close",
          () => {
            _tokenPromptOpen = false;
          },
          { once: true }
        );
        document.getElementById("api-token-clear-btn")?.addEventListener("click", async () => {
          setApiToken("");
          closeDialog("form-dialog");
          toast(zh ? "已清除 API 令牌" : "API token cleared");
          if (typeof onSaved === "function") await onSaved("");
        });
        document.getElementById("api-token-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const val = document.getElementById("api-token-input")?.value || "";
          setApiToken(val);
          closeDialog("form-dialog");
          toast(zh ? "已保存 API 令牌" : "API token saved");
          if (typeof onSaved === "function") await onSaved(val);
          else {
            await refreshOverviewData();
            renderSidebar();
            renderCurrentRoute();
          }
        });
      },
    }
  );
}

async function api(path, options = {}) {
  const fetchOptions = {
    ...options,
    headers: withAuthHeaders(options.headers),
  };
  const res = await fetch(path, fetchOptions);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data && data.detail) detail = String(data.detail);
    } catch {}
    if (res.status === 401 && String(path).startsWith("/api/v1/")) {
      openApiTokenDialog();
    }
    throw new Error(detail);
  }
  return res.json();
}

/* =====================================================================
   Theme & Language
   ===================================================================== */
function applyTheme(pref) {
  const next = pref === "dark" || pref === "auto" ? pref : "light";
  state.themePref = next;
  localStorage.setItem("doc-tor-theme", next);
  const resolved =
    next === "dark" ||
    (next === "auto" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches)
      ? "dark"
      : "light";
  document.documentElement.dataset.theme = resolved;
  document.documentElement.dataset.themePref = next;
}

function applyLang(lang) {
  state.lang = lang === "en" ? "en" : "zh-CN";
  localStorage.setItem("doc-tor-lang", state.lang);
  document.documentElement.lang = state.lang;
  const langBtn = document.getElementById("lang-toggle-btn");
  if (langBtn) langBtn.textContent = isZh() ? "中" : "EN";
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  const cmdInput = document.getElementById("cmd-search-input");
  if (cmdInput) {
    cmdInput.placeholder = isZh()
      ? "搜索页面、文档、笔记，回车直接提问..."
      : "Search pages, docs, notes, or press Enter to ask...";
  }
  renderSidebar();
  renderCurrentRoute();
}

/* =====================================================================
   Data Fetching
   ===================================================================== */
async function refreshOverviewData() {
  const [health, docs, entities, links, types, wikiPages, lintIssues, presets, convs, tags] =
    await Promise.all([
      api("/health").catch(() => ({ status: "error", version: "0.1.0" })),
      api("/api/v1/documents").catch(() => []),
      api("/api/v1/ontology/entities").catch(() => []),
      api("/api/v1/ontology/links").catch(() => []),
      api("/api/v1/ontology/types").catch(() => []),
      api("/api/v1/wiki/pages").catch(() => []),
      api("/api/v1/wiki/lint").catch(() => []),
      api("/api/v1/presets").catch(() => null),
      api("/api/v1/conversations").catch(() => []),
      api("/api/v1/documents/tags").catch(() => []),
    ]);
  state.health = health;
  state.documents = Array.isArray(docs) ? docs : [];
  state.entities = Array.isArray(entities) ? entities : [];
  state.links = Array.isArray(links) ? links : [];
  state.ontologyTypes = Array.isArray(types) ? types : [];
  state.wikiPages = Array.isArray(wikiPages) ? wikiPages : [];
  state.lintIssues = Array.isArray(lintIssues) ? lintIssues : [];
  state.presets = presets;
  state.conversations = Array.isArray(convs) ? convs : [];
  state.docTags = Array.isArray(tags) ? tags : [];
  if (
    state.activeConversationId &&
    !state.conversations.some((c) => c.id === state.activeConversationId)
  ) {
    state.activeConversationId = null;
    state.activeConversation = null;
  }
  if (
    state.selectedDocTag &&
    !state.docTags.some((t) => t.tag.toLowerCase() === state.selectedDocTag.toLowerCase())
  ) {
    state.selectedDocTag = "";
  }
  if (
    state.askTag &&
    !state.docTags.some((t) => t.tag.toLowerCase() === state.askTag.toLowerCase())
  ) {
    state.askTag = "";
  }
}

function parseTagsInput(raw) {
  return String(raw || "")
    .split(/[,，]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function openFormDialog(title, bodyHtml, { wide = false, onMount = null } = {}) {
  const dlg = document.getElementById("form-dialog");
  const titleEl = document.getElementById("form-dialog-title");
  const bodyEl = document.getElementById("form-dialog-body");
  if (!dlg || !titleEl || !bodyEl) return;
  dlg.classList.toggle("dialog-wide", wide);
  titleEl.textContent = title;
  bodyEl.innerHTML = bodyHtml;
  if (onMount) onMount(bodyEl, dlg);
  dlg.showModal();
}

function closeFormDialog() {
  document.getElementById("form-dialog")?.close();
}

/* =====================================================================
   Safe Markdown Renderer
   ===================================================================== */
function renderInlineMarkdown(escapedLine) {
  let s = escapedLine;
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, (_, slug, label) => {
    const clean = slug.trim().replace(/\.md$/i, "");
    return `<a href="#/wiki/${encodeURI(clean)}" class="wikilink">${label}</a>`;
  });
  s = s.replace(/\[\[([^\]]+)\]\]/g, (_, slug) => {
    const clean = slug.trim().replace(/\.md$/i, "");
    return `<a href="#/wiki/${encodeURI(clean)}" class="wikilink">${clean}</a>`;
  });
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*]+)\*/g, "$1<em>$2</em>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+|#\/[^\s)]+)\)/g, '<a href="$2">$1</a>');
  return s;
}

function slugHeading(text) {
  return (
    text
      .toLowerCase()
      .replace(/[^\w\u4e00-\u9fff-]+/g, "-")
      .replace(/^-+|-+$/g, "") || "section"
  );
}

function renderMarkdown(md) {
  const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim().startsWith("```")) {
      const lang = line.trim().slice(3).trim() || "text";
      const codeLines = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      i++;
      out.push(codeCardHtml(lang, codeLines.join("\n")));
      continue;
    }
    const hMatch = line.match(/^(#{1,4})\s+(.*)$/);
    if (hMatch) {
      const level = hMatch[1].length;
      const text = hMatch[2].trim();
      const id = level === 1 ? "page-title" : slugHeading(text);
      out.push(`<h${level} id="${esc(id)}" tabindex="-1">${renderInlineMarkdown(esc(text))}</h${level}>`);
      i++;
      continue;
    }
    if (line.trim().startsWith("|") && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|/.test(lines[i + 1])) {
      const splitRow = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const headers = splitRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(splitRow(lines[i]));
        i++;
      }
      out.push(
        `<div class="table-wrap"><table class="data-table"><thead><tr>${headers
          .map((h) => `<th scope="col">${renderInlineMarkdown(esc(h))}</th>`)
          .join("")}</tr></thead><tbody>${rows
          .map((r) => `<tr>${r.map((c) => `<td>${renderInlineMarkdown(esc(c))}</td>`).join("")}</tr>`)
          .join("")}</tbody></table></div>`
      );
      continue;
    }
    if (line.trim().startsWith(">")) {
      const qLines = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        qLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      out.push(`<blockquote>${renderInlineMarkdown(esc(qLines.join(" ")))}</blockquote>`);
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(`<li>${renderInlineMarkdown(esc(lines[i].replace(/^\s*[-*]\s+/, "")))}</li>`);
        i++;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }
    if (/^\s*\d+\.\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(`<li>${renderInlineMarkdown(esc(lines[i].replace(/^\s*\d+\.\s+/, "")))}</li>`);
        i++;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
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
        <button type="button" class="code-copy-btn" data-copy="${esc(code)}">${esc(t("copy_btn"))}</button>
      </div>
      <pre><code>${esc(code)}</code></pre>
    </div>`;
}

function bindCopyButtons(container) {
  container.querySelectorAll("[data-copy]").forEach((btn) => {
    btn.addEventListener("click", () => copyText(btn.dataset.copy || ""));
  });
}

/* =====================================================================
   Sidebar & Shell
   ===================================================================== */
function renderSidebar() {
  const nav = document.getElementById("sidebar-nav");
  const footer = document.getElementById("sidebar-footer");
  if (!nav || !footer) return;
  const zh = isZh();

  const item = (href, icon, label, active, count = "") => `
    <a href="${href}" class="nav-item"${active ? ' aria-current="page"' : ""}>
      <span class="nav-item-main">${icon}<span class="nav-item-label">${esc(label)}</span></span>
      ${count !== "" ? `<span class="nav-count">${esc(count)}</span>` : ""}
    </a>`;

  nav.innerHTML = `
    <div class="nav-section">
      ${item("#/ask", ICONS.ask, zh ? "问答" : "Ask", state.route === "ask")}
      ${item("#/documents", ICONS.docs_list, zh ? "文档" : "Documents", state.route === "documents", state.documents.length)}
      ${item("#/wiki", ICONS.wiki, zh ? "笔记" : "Notes", state.route === "wiki", state.wikiPages.length)}
      ${item("#/ontology", ICONS.graph, zh ? "关系" : "Graph", state.route === "ontology", state.entities.length)}
    </div>
    <div class="sidebar-divider" aria-hidden="true"></div>
    <div class="nav-section">
      ${item("#/doctor", ICONS.status, zh ? "状态" : "Status", state.route === "doctor")}
      ${item("#/docs", ICONS.guide, zh ? "教程" : "Docs", state.route === "docs")}
    </div>
  `;

  const ok = state.health?.status === "ok";
  const errs = state.lintIssues.filter((i) => i.severity === "error").length;
  const warns = state.lintIssues.length - errs;
  let dotClass = "";
  let statusText = zh ? "连接中..." : "Connecting...";
  if (state.health) {
    if (!ok) {
      dotClass = "is-err";
      statusText = zh ? "服务离线" : "Offline";
    } else if (errs > 0) {
      dotClass = "is-err";
      statusText = zh ? `Lint ${errs} 项错误` : `${errs} lint errors`;
    } else if (warns > 0) {
      dotClass = "is-warn";
      statusText = zh ? `Lint ${warns} 项警告` : `${warns} lint warnings`;
    } else {
      statusText = zh ? `${state.documents.length} 篇文档 · 正常` : `${state.documents.length} docs · OK`;
    }
  }
  footer.innerHTML = `
    <a href="#/doctor" class="status-link">
      <span class="status-dot ${dotClass}" aria-hidden="true"></span>
      <span>${esc(statusText)}</span>
    </a>
  `;
}

function setWorkspaceWidth(mode) {
  const inner = document.getElementById("workspace-inner");
  if (!inner) return;
  inner.classList.remove("is-narrow", "is-docs");
  if (mode === "narrow") inner.classList.add("is-narrow");
  else if (mode === "docs") inner.classList.add("is-docs");
  return inner;
}

/* =====================================================================
   View 1: Ask & Search (Default Home)
   ===================================================================== */
async function streamRagAsk(payload, handlers) {
  const res = await fetch("/api/v1/rag/ask/stream", {
    method: "POST",
    headers: withAuthHeaders({ "Content-Type": "application/json" }),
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
    if (res.status === 401) openApiTokenDialog();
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
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (!dataLines.length) return;
    let data = {};
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }
    if (eventName === "citations" && handlers.onCitations) handlers.onCitations(data);
    else if (eventName === "delta" && handlers.onDelta) handlers.onDelta(String(data.text || ""));
    else if (eventName === "done") {
      finalResponse = data;
      if (handlers.onDone) handlers.onDone(data);
    } else if (eventName === "error") {
      throw new Error(String(data.detail || "Stream error"));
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
  if (buffer.trim()) dispatchBlock(buffer);
  return finalResponse;
}

function renderRagStatusBadges(r, streaming, zh) {
  if (streaming) {
    return `<div class="status-row"><span class="badge badge-info"><span class="stream-dot" aria-hidden="true"></span>${zh ? "正在生成..." : "Generating..."}</span></div>`;
  }
  if (!r) return "";
  if (r.error) {
    return `<div class="status-row"><span class="badge badge-err">${zh ? "请求失败" : "Request failed"}</span></div>`;
  }
  if (r.abstained) {
    return `<div class="status-row"><span class="badge badge-warn">${zh ? "证据不足拒答" : "Abstained"}</span></div>`;
  }
  if (r.invalid_citations?.length) {
    const bad = r.invalid_citations.map((n) => `[${esc(n)}]`).join(", ");
    return `<div class="status-row"><span class="badge badge-err">${zh ? `越界引用: ${bad}` : `Invalid citations: ${bad}`}</span></div>`;
  }
  if (r.grounded === true) {
    return `<div class="status-row"><span class="badge badge-ok">${zh ? "✓ 已溯源" : "✓ Grounded"}</span></div>`;
  }
  return "";
}

function renderConversationHistory(conv, zh) {
  const msgs = conv?.messages || [];
  if (!msgs.length) return "";
  return `
    <div class="conv-history" id="conv-history">
      ${msgs
        .map((m) => {
          const isUser = m.role === "user";
          const meta = m.meta || {};
          const badge = isUser
            ? ""
            : renderRagStatusBadges(
                {
                  grounded: meta.grounded,
                  abstained: meta.abstained,
                  invalid_citations: meta.invalid_citations,
                },
                false,
                zh
              );
          const cites = Array.isArray(m.citations) ? m.citations : [];
          const sourcesHtml = cites.length
            ? `<details class="conv-sources-toggle">
                <summary>${zh ? `来源 (${cites.length})` : `Sources (${cites.length})`}</summary>
                <ol class="conv-sources-list">
                  ${cites
                    .map(
                      (c) =>
                        `<li><strong>[${esc(c.index)}] ${esc(c.document_title)}</strong> — ${esc(c.excerpt)}</li>`
                    )
                    .join("")}
                </ol>
              </details>`
            : "";
          return `
            <div class="conv-msg ${isUser ? "conv-msg-user" : "conv-msg-assistant"}">
              <div class="conv-msg-role">${isUser ? (zh ? "你" : "You") : "doc-tor"}</div>
              ${badge}
              <div class="conv-msg-text">${esc(m.content || "")}</div>
              ${sourcesHtml}
            </div>`;
        })
        .join("")}
    </div>`;
}

function renderAsk() {
  const zh = isZh();
  document.title = `${zh ? "问答" : "Ask"} · doc-tor`;
  const inner = setWorkspaceWidth("narrow");

  const convBarHtml = `
    <div class="conv-bar">
      <select id="conv-select" class="select select-compact" aria-label="${zh ? "选择对话" : "Select conversation"}">
        <option value="" ${!state.activeConversationId ? "selected" : ""}>${zh ? "临时对话" : "Temporary chat"}</option>
        ${state.conversations
          .map(
            (c) =>
              `<option value="${esc(c.id)}" ${state.activeConversationId === c.id ? "selected" : ""}>${esc(c.title)} (${esc(c.message_count ?? 0)})</option>`
          )
          .join("")}
      </select>
      <button type="button" class="btn btn-sm" id="conv-new-btn">${zh ? "新对话" : "New chat"}</button>
      ${
        state.activeConversationId
          ? `<button type="button" class="btn btn-danger btn-sm" id="conv-del-btn">${zh ? "删除" : "Delete"}</button>`
          : ""
      }
    </div>`;

  const historyHtml = state.activeConversation
    ? renderConversationHistory(state.activeConversation, zh)
    : "";

  let resultHtml = "";
  if (state.askMode === "rag" && state.lastRag) {
    const r = state.lastRag;
    const citations = r.citations || [];
    resultHtml = `
      <div class="answer-section" id="ask-output">
        <div id="rag-status-badges">${renderRagStatusBadges(r, state.ragStreaming, zh)}</div>
        <div class="answer-body" id="rag-answer-text">${
          r.error && !r.answer
            ? `<span class="empty-desc">${esc(r.error)}</span>`
            : esc(r.answer || "")
        }</div>
        <div class="sources-panel" id="rag-sources">
          <div class="section-label">${zh ? `来源 (${citations.length})` : `Sources (${citations.length})`}</div>
          ${
            citations.length
              ? `<div class="list-card">${citations
                  .map(
                    (c) => `
                  <div class="hit-card">
                    <div class="hit-head">
                      <span class="hit-title">[${esc(c.index)}] ${esc(c.document_title)}</span>
                      <span class="hit-score">${esc(c.chunk_id)}</span>
                    </div>
                    <p class="hit-excerpt">${esc(c.excerpt)}</p>
                  </div>`
                  )
                  .join("")}</div>`
              : `<div class="empty-desc">${zh ? "没有匹配的来源片段。" : "No matching source chunks."}</div>`
          }
        </div>
      </div>`;
  } else if (state.askMode === "search" && state.lastHits !== null) {
    resultHtml = `
      <div class="answer-section">
        <div class="section-label">${zh ? `检索结果 (${state.lastHits.length})` : `Results (${state.lastHits.length})`}</div>
        ${
          state.lastHits.length
            ? `<div class="list-card">${state.lastHits
                .map((h) => {
                  const chans = Object.entries(h.scores_by_channel || {})
                    .map(([k, v]) => `<span class="badge">${esc(k)} ${esc(v)}</span>`)
                    .join("");
                  const ents = (h.matched_entities || [])
                    .map((n) => `<span class="badge badge-info">${esc(n)}</span>`)
                    .join("");
                  return `
                    <div class="hit-card">
                      <div class="hit-head">
                        <span class="hit-title">${esc(h.document_title)}</span>
                        <span class="hit-score">${esc(Number(h.score || 0).toFixed(4))}</span>
                      </div>
                      <p class="hit-excerpt">${esc(h.content)}</p>
                      ${chans || ents ? `<div class="hit-tags">${chans}${ents}</div>` : ""}
                    </div>`;
                })
                .join("")}</div>`
            : `<div class="empty-box"><p class="empty-title">${zh ? "未找到匹配内容" : "No matches"}</p><p class="empty-desc">${zh ? "试试其他关键词或切换检索模式。" : "Try different terms or search mode."}</p></div>`
        }
      </div>`;
  } else if (!state.documents.length && !historyHtml) {
    resultHtml = `
      <div class="empty-box">
        <p class="empty-title">${zh ? "知识库还没有文档" : "No documents yet"}</p>
        <p class="empty-desc">${zh ? "添加文件、网页或笔记后，即可在这里提问和检索。" : "Add a file, URL, or note to start asking questions."}</p>
        <div class="empty-actions">
          <button type="button" class="btn btn-primary btn-sm" id="empty-add-doc">${zh ? "添加文档" : "Add document"}</button>
          <a href="#/docs" class="btn btn-sm">${zh ? "查看教程" : "Docs"}</a>
        </div>
      </div>`;
  } else if (!historyHtml) {
    const recent = state.documents.slice(0, 6);
    resultHtml = `
      <div class="answer-section">
        <div class="section-label">${zh ? "最近文档" : "Recent documents"}</div>
        <div class="list-card">
          ${recent
            .map(
              (d) => `
            <div class="list-row list-row-link" data-preview-doc="${esc(d.id)}" role="button" tabindex="0">
              <div class="list-row-main">
                <div class="list-row-title">${esc(d.title)}</div>
                <div class="list-row-meta">${esc(d.source_path || "-")}</div>
              </div>
              <span class="badge">${esc(d.format)}</span>
            </div>`
            )
            .join("")}
        </div>
      </div>`;
  }

  const tagSelectHtml = state.docTags.length
    ? `<select id="ask-tag-select" class="select select-compact" aria-label="${zh ? "限定标签" : "Filter by tag"}">
        <option value="" ${!state.askTag ? "selected" : ""}>${zh ? "全部标签" : "All tags"}</option>
        ${state.docTags
          .map(
            (t) =>
              `<option value="${esc(t.tag)}" ${state.askTag.toLowerCase() === t.tag.toLowerCase() ? "selected" : ""}>${esc(t.tag)} (${esc(t.count)})</option>`
          )
          .join("")}
      </select>`
    : "";

  inner.innerHTML = `
    <div class="ask-wrap">
      <div class="ask-header">
        <h1 class="ask-title" id="page-title">${zh ? "问答" : "Ask"}</h1>
      </div>

      ${convBarHtml}
      ${historyHtml}

      <form class="composer" id="ask-form">
        <textarea
          id="ask-input"
          class="composer-input"
          rows="2"
          placeholder="${zh ? "输入问题或关键词..." : "Ask a question or search..."}"
          required
        >${esc(state.lastQuery)}</textarea>
        <div class="composer-bar">
          <div class="composer-controls">
            <div class="segmented" role="group" aria-label="${zh ? "模式" : "Mode"}">
              <button type="button" class="seg-btn" data-ask-mode="rag" aria-pressed="${state.askMode === "rag"}">${zh ? "问答" : "Ask"}</button>
              <button type="button" class="seg-btn" data-ask-mode="search" aria-pressed="${state.askMode === "search"}">${zh ? "检索" : "Search"}</button>
            </div>
            <select id="ask-channel" class="select select-compact" aria-label="${zh ? "检索方式" : "Search channel"}">
              <option value="hybrid" ${state.askChannel === "hybrid" ? "selected" : ""}>${zh ? "混合" : "Hybrid"}</option>
              <option value="fulltext" ${state.askChannel === "fulltext" ? "selected" : ""}>${zh ? "全文" : "Full-text"}</option>
              <option value="vector" ${state.askChannel === "vector" ? "selected" : ""}>${zh ? "向量" : "Vector"}</option>
              <option value="graph" ${state.askChannel === "graph" ? "selected" : ""}>${zh ? "图谱" : "Graph"}</option>
            </select>
            ${tagSelectHtml}
            <label class="check-inline">
              <input type="checkbox" id="ask-rerank" ${state.askRerank ? "checked" : ""} />
              ${zh ? "启用 Reranker" : "Reranker"}
            </label>
            ${
              state.askMode === "rag"
                ? `<label class="check-inline">
                    <input type="checkbox" id="ask-save-wiki" ${state.askSaveWiki ? "checked" : ""} />
                    ${zh ? "存为笔记" : "Save note"}
                  </label>`
                : ""
            }
          </div>
          <button type="submit" class="btn btn-primary btn-sm" id="ask-submit" ${state.ragStreaming ? "disabled" : ""}>
            ${state.askMode === "rag" ? (zh ? "发送" : "Ask") : zh ? "搜索" : "Search"}
          </button>
        </div>
      </form>

      ${resultHtml}
    </div>
  `;

  document.getElementById("conv-select")?.addEventListener("change", async (e) => {
    const nextId = e.target.value || null;
    state.activeConversationId = nextId;
    state.lastRag = null;
    if (!nextId) {
      state.activeConversation = null;
      renderAsk();
      return;
    }
    try {
      state.activeConversation = await api(`/api/v1/conversations/${encodeURIComponent(nextId)}`);
    } catch (err) {
      state.activeConversationId = null;
      state.activeConversation = null;
      toast(err.message);
    }
    renderAsk();
  });

  document.getElementById("conv-new-btn")?.addEventListener("click", async () => {
    try {
      const title = zh ? "新对话" : "New Chat";
      const created = await api("/api/v1/conversations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title }),
      });
      state.activeConversationId = created.id;
      state.activeConversation = { ...created, messages: [] };
      state.lastRag = null;
      await refreshOverviewData();
      renderAsk();
    } catch (err) {
      toast(err.message);
    }
  });

  document.getElementById("conv-del-btn")?.addEventListener("click", async () => {
    const cid = state.activeConversationId;
    if (!cid) return;
    if (!window.confirm(zh ? "确认删除该对话？" : "Delete this conversation?")) return;
    try {
      await api(`/api/v1/conversations/${encodeURIComponent(cid)}`, { method: "DELETE" });
      state.activeConversationId = null;
      state.activeConversation = null;
      state.lastRag = null;
      toast(zh ? "已删除对话" : "Conversation deleted");
      await refreshOverviewData();
      renderAsk();
    } catch (err) {
      toast(err.message);
    }
  });

  inner.querySelectorAll("[data-ask-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.askMode = btn.dataset.askMode;
      renderAsk();
    });
  });
  document.getElementById("ask-channel")?.addEventListener("change", (e) => {
    state.askChannel = e.target.value;
  });
  document.getElementById("ask-tag-select")?.addEventListener("change", (e) => {
    state.askTag = e.target.value;
  });
  document.getElementById("ask-rerank")?.addEventListener("change", (e) => {
    state.askRerank = e.target.checked;
  });
  document.getElementById("ask-save-wiki")?.addEventListener("change", (e) => {
    state.askSaveWiki = e.target.checked;
  });
  document.getElementById("empty-add-doc")?.addEventListener("click", openIngestDialog);
  inner.querySelectorAll("[data-preview-doc]").forEach((el) => {
    const open = () => {
      const doc = state.documents.find((d) => d.id === el.dataset.previewDoc);
      if (doc) openRawDialog(doc.markdown || "", doc.title);
    };
    el.addEventListener("click", open);
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        open();
      }
    });
  });

  const input = document.getElementById("ask-input");
  input?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      document.getElementById("ask-form")?.requestSubmit();
    }
  });

  document.getElementById("ask-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = (document.getElementById("ask-input")?.value || "").trim();
    if (!q) return;
    state.lastQuery = q;
    const tagsPayload = state.askTag ? [state.askTag] : undefined;

    if (state.askMode === "search") {
      try {
        const body = {
          query: q,
          mode: state.askChannel,
          top_k: 8,
          rerank: state.askRerank,
        };
        if (tagsPayload) body.tags = tagsPayload;
        state.lastHits = await api("/api/v1/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        renderAsk();
      } catch (err) {
        toast(err.message);
      }
      return;
    }

    state.ragStreaming = true;
    state.lastRag = {
      question: q,
      answer: "",
      citations: [],
      grounded: null,
      invalid_citations: [],
      abstained: false,
      error: null,
    };
    renderAsk();

    try {
      const payload = {
        question: q,
        mode: state.askChannel,
        top_k: 5,
        rerank: state.askRerank,
        save_to_wiki: state.askSaveWiki,
      };
      if (tagsPayload) payload.tags = tagsPayload;
      if (state.activeConversationId) payload.conversation_id = state.activeConversationId;

      const finalRes = await streamRagAsk(payload, {
        onCitations: (data) => {
          if (!state.lastRag) return;
          state.lastRag.citations = data.citations || [];
          const srcEl = document.getElementById("rag-sources");
          if (srcEl) {
            const list = state.lastRag.citations;
            srcEl.innerHTML = `
              <div class="section-label">${zh ? `来源 (${list.length})` : `Sources (${list.length})`}</div>
              ${
                list.length
                  ? `<div class="list-card">${list
                      .map(
                        (c) => `
                      <div class="hit-card">
                        <div class="hit-head">
                          <span class="hit-title">[${esc(c.index)}] ${esc(c.document_title)}</span>
                          <span class="hit-score">${esc(c.chunk_id)}</span>
                        </div>
                        <p class="hit-excerpt">${esc(c.excerpt)}</p>
                      </div>`
                      )
                      .join("")}</div>`
                  : ""
              }`;
          }
        },
        onDelta: (text) => {
          if (!state.lastRag) return;
          state.lastRag.answer += text;
          const ansEl = document.getElementById("rag-answer-text");
          if (ansEl) ansEl.textContent = state.lastRag.answer;
        },
        onDone: (data) => {
          state.lastRag = data;
        },
      });
      if (finalRes) state.lastRag = finalRes;
      if (state.activeConversationId) {
        const [detail, list] = await Promise.all([
          api(`/api/v1/conversations/${encodeURIComponent(state.activeConversationId)}`).catch(
            () => null
          ),
          api("/api/v1/conversations").catch(() => state.conversations),
        ]);
        if (detail) {
          state.activeConversation = detail;
          state.lastRag = null;
          state.lastQuery = "";
        }
        state.conversations = Array.isArray(list) ? list : state.conversations;
      }
      if (state.askSaveWiki) {
        await refreshOverviewData();
        renderSidebar();
        toast(zh ? "已保存为笔记" : "Saved as note");
      }
    } catch (err) {
      const msg = err && err.message ? String(err.message) : String(err);
      if (state.lastRag) {
        state.lastRag.grounded = false;
        state.lastRag.error = msg;
      }
      toast(msg);
    } finally {
      state.ragStreaming = false;
      renderAsk();
    }
  });
}

/* =====================================================================
   View 2: Documents
   ===================================================================== */
function openEditDocumentDialog(doc) {
  const zh = isZh();
  const currentTags = Array.isArray(doc.metadata?.tags) ? doc.metadata.tags.join(", ") : "";
  openFormDialog(
    zh ? "编辑文档" : "Edit Document",
    `<form class="form-stack" id="edit-doc-form">
      <div class="field">
        <label for="edit-doc-title">${zh ? "标题" : "Title"}</label>
        <input id="edit-doc-title" name="title" type="text" class="input" value="${esc(doc.title)}" required />
      </div>
      <div class="field">
        <label for="edit-doc-tags">${zh ? "标签（逗号分隔）" : "Tags (comma-separated)"}</label>
        <input id="edit-doc-tags" name="tags" type="text" class="input" value="${esc(currentTags)}" placeholder="${zh ? "例如：架构, RAG, 笔记" : "e.g. arch, rag, notes"}" />
      </div>
      <div class="page-actions" style="justify-content:flex-end;">
        <button type="submit" class="btn btn-primary btn-sm">${zh ? "保存" : "Save"}</button>
      </div>
    </form>`,
    {
      onMount: (bodyEl) => {
        bodyEl.querySelector("#edit-doc-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          const title = String(fd.get("title") || "").trim();
          const tags = parseTagsInput(fd.get("tags"));
          try {
            await api(`/api/v1/documents/${encodeURIComponent(doc.id)}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ title, tags }),
            });
            closeFormDialog();
            toast(zh ? "已更新文档" : "Document updated");
            await refreshOverviewData();
            renderSidebar();
            renderDocuments();
          } catch (err) {
            toast(err.message);
          }
        });
      },
    }
  );
}

const ONTOLOGY_STAGES = new Set(["ontology_schema", "ontology_extract", "ontology_store"]);

function stageLabel(stage, zh) {
  const map = {
    parse: zh ? "解析" : "parse",
    dedup: zh ? "去重/更新" : "dedup",
    chunk: zh ? "分块" : "chunk",
    index_fts: zh ? "FTS5 索引" : "index_fts",
    embed: zh ? "向量化" : "embed",
    ontology_schema: zh ? "本体 Schema" : "ontology_schema",
    ontology_extract: zh ? "本体与实例抽取" : "ontology_extract",
    ontology_store: zh ? "实例入库/合并" : "ontology_store",
    wiki_compile: zh ? "Wiki 编译" : "wiki_compile",
    complete: zh ? "完成" : "complete",
    error: zh ? "错误" : "error",
  };
  return map[stage] || stage;
}

function renderRunLogsBody(runs, selectedRunId, filterMode, zh) {
  if (!runs.length) {
    return `<div class="empty-box"><p class="empty-title">${zh ? "暂无处理日志" : "No processing logs yet"}</p><p class="empty-desc">${zh ? "重新上传或更新文档后会记录完整流水线日志。" : "Re-ingest or update this document to capture full logs."}</p></div>`;
  }
  const activeRun = runs.find((r) => r.id === selectedRunId) || runs[0];
  const logs = (activeRun.logs || []).filter((entry) => {
    if (filterMode === "ontology") return ONTOLOGY_STAGES.has(entry.stage);
    if (filterMode === "issues") return entry.level === "warning" || entry.level === "error";
    return true;
  });
  const sum = activeRun.summary || {};
  const statusCls =
    activeRun.status === "completed"
      ? "badge-ok"
      : activeRun.status === "failed"
        ? "badge-err"
        : "badge-info";

  const runPicker =
    runs.length > 1
      ? `<select id="log-run-select" class="select select-compact" aria-label="${zh ? "选择运行记录" : "Select run"}">
          ${runs
            .map(
              (r) =>
                `<option value="${esc(r.id)}" ${r.id === activeRun.id ? "selected" : ""}>${esc(fmtDate(r.started_at))} · ${esc(r.trigger)} · ${esc(r.status)}</option>`
            )
            .join("")}
        </select>`
      : "";

  return `
    <div class="table-toolbar" style="justify-content:space-between;">
      <div class="segmented" role="group" aria-label="${zh ? "筛选日志" : "Filter logs"}">
        <button type="button" class="seg-btn" data-log-filter="all" aria-pressed="${filterMode === "all"}">${zh ? "全部" : "All"}</button>
        <button type="button" class="seg-btn" data-log-filter="ontology" aria-pressed="${filterMode === "ontology"}">Ontology</button>
        <button type="button" class="seg-btn" data-log-filter="issues" aria-pressed="${filterMode === "issues"}">${zh ? "警告/错误" : "Warn/Err"}</button>
      </div>
      ${runPicker}
    </div>
    <div class="log-run-meta">
      <span class="badge ${statusCls}">${esc(activeRun.status)}</span>
      <span class="badge">${esc(activeRun.trigger)}</span>
      ${sum.duration_ms !== undefined ? `<span>${esc(sum.duration_ms)} ms</span>` : ""}
      ${sum.chunks !== undefined ? `<span>${zh ? `分块 ${esc(sum.chunks)}` : `${esc(sum.chunks)} chunks`}</span>` : ""}
      ${sum.entities !== undefined ? `<span>${zh ? `实体 ${esc(sum.entities)}` : `${esc(sum.entities)} entities`}</span>` : ""}
      ${sum.links !== undefined ? `<span>${zh ? `关系 ${esc(sum.links)}` : `${esc(sum.links)} links`}</span>` : ""}
      <span>${esc(fmtDate(activeRun.started_at))}</span>
    </div>
    <div class="log-timeline">
      ${
        logs.length
          ? logs
              .map((entry) => {
                const lvlCls =
                  entry.level === "error"
                    ? "is-error"
                    : entry.level === "warning"
                      ? "is-warning"
                      : "";
                const badgeCls =
                  entry.level === "error"
                    ? "badge-err"
                    : entry.level === "warning"
                      ? "badge-warn"
                      : ONTOLOGY_STAGES.has(entry.stage)
                        ? "badge-info"
                        : "";
                const hasDetails =
                  entry.details && typeof entry.details === "object" && Object.keys(entry.details).length > 0;
                const openByDefault =
                  entry.stage === "ontology_extract" &&
                  Array.isArray(entry.details?.entities) &&
                  entry.details.entities.length > 0 &&
                  entry.details.entities.length <= 20;
                return `
                  <div class="log-entry ${lvlCls}">
                    <div class="log-entry-head">
                      <div class="log-entry-tags">
                        <span class="badge ${badgeCls}">${esc(stageLabel(entry.stage, zh))}</span>
                        ${entry.level !== "info" ? `<span class="badge ${badgeCls}">${esc(entry.level)}</span>` : ""}
                      </div>
                      <span class="log-entry-time">${esc(String(entry.created_at || "").slice(11, 23))}</span>
                    </div>
                    <div class="log-entry-msg">${esc(entry.message)}</div>
                    ${
                      hasDetails
                        ? `<details class="log-details"${openByDefault ? " open" : ""}>
                            <summary>${zh ? "查看结构化详情（JSON）" : "Details (JSON)"}</summary>
                            <pre class="code-pre"><code>${esc(JSON.stringify(entry.details, null, 2))}</code></pre>
                          </details>`
                        : ""
                    }
                  </div>`;
              })
              .join("")
          : `<div class="empty-desc" style="padding:16px 0;text-align:center;">${zh ? "当前筛选下无日志条目" : "No log entries for this filter."}</div>`
      }
    </div>
  `;
}

async function openProcessingLogsDialog({ docId = null, runId = null, title = "" } = {}) {
  const zh = isZh();
  let runs = [];
  try {
    if (runId) {
      const detail = await api(`/api/v1/documents/runs/${encodeURIComponent(runId)}`);
      runs = [detail];
    } else if (docId) {
      const data = await api(`/api/v1/documents/${encodeURIComponent(docId)}/logs`);
      runs = Array.isArray(data.runs) ? data.runs : [];
    }
  } catch (err) {
    toast(err.message);
    return;
  }

  let selectedRunId = runs[0]?.id || null;
  let filterMode = "all";

  const paint = (body) => {
    body.innerHTML = renderRunLogsBody(runs, selectedRunId, filterMode, zh);
    body.querySelectorAll("[data-log-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        filterMode = btn.dataset.logFilter || "all";
        paint(body);
      });
    });
    body.querySelector("#log-run-select")?.addEventListener("change", (e) => {
      selectedRunId = e.target.value;
      paint(body);
    });
  };

  openFormDialog(
    `${zh ? "处理日志" : "Processing Logs"}${title ? ` · ${title}` : ""}`,
    `<div id="processing-logs-root"></div>`,
    {
      wide: true,
      onMount: (body) => {
        const root = body.querySelector("#processing-logs-root") || body;
        paint(root);
      },
    }
  );
}

async function renderDocuments() {
  const zh = isZh();
  document.title = `${zh ? "文档" : "Documents"} · doc-tor`;
  const inner = setWorkspaceWidth("default");

  if (state.docsTab === "runs") {
    try {
      const runs = await api("/api/v1/documents/runs/recent?limit=50");
      state.processingRuns = Array.isArray(runs) ? runs : [];
    } catch (err) {
      toast(err.message);
    }
  }

  const filter = state.docFilter.trim().toLowerCase();
  const activeTag = state.selectedDocTag.trim().toLowerCase();
  const docs = state.documents.filter((d) => {
    const docTags = Array.isArray(d.metadata?.tags) ? d.metadata.tags : [];
    if (activeTag && !docTags.some((t) => String(t).trim().toLowerCase() === activeTag)) {
      return false;
    }
    if (!filter) return true;
    return (
      String(d.title || "").toLowerCase().includes(filter) ||
      String(d.format || "").toLowerCase().includes(filter) ||
      String(d.source_path || "").toLowerCase().includes(filter) ||
      docTags.some((t) => String(t).toLowerCase().includes(filter))
    );
  });

  const tagFilterHtml = state.docTags.length
    ? `<div class="tag-filter-row" role="group" aria-label="${zh ? "按标签筛选" : "Filter by tag"}">
        <button type="button" class="tag-chip" data-doc-tag="" aria-pressed="${!activeTag}">${zh ? "全部" : "All"}</button>
        ${state.docTags
          .map(
            (t) =>
              `<button type="button" class="tag-chip" data-doc-tag="${esc(t.tag)}" aria-pressed="${activeTag === t.tag.toLowerCase()}">${esc(t.tag)} <span>(${esc(t.count)})</span></button>`
          )
          .join("")}
      </div>`
    : "";

  const runsContentHtml = state.processingRuns.length
    ? `<div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th scope="col">${zh ? "来源" : "Source"}</th>
              <th scope="col">${zh ? "触发" : "Trigger"}</th>
              <th scope="col">${zh ? "状态" : "Status"}</th>
              <th scope="col">${zh ? "实体/关系" : "Entities/Links"}</th>
              <th scope="col">${zh ? "耗时" : "Duration"}</th>
              <th scope="col">${zh ? "时间" : "Started"}</th>
              <th scope="col">${zh ? "操作" : "Actions"}</th>
            </tr>
          </thead>
          <tbody>
            ${state.processingRuns
              .map((r) => {
                const s = r.summary || {};
                const cls =
                  r.status === "completed"
                    ? "badge-ok"
                    : r.status === "failed"
                      ? "badge-err"
                      : "badge-info";
                return `<tr>
                  <td><strong>${esc(r.source_label)}</strong></td>
                  <td><span class="badge">${esc(r.trigger)}</span></td>
                  <td><span class="badge ${cls}">${esc(r.status)}</span></td>
                  <td>${esc(s.entities ?? "-")} / ${esc(s.links ?? "-")}</td>
                  <td>${s.duration_ms !== undefined ? `${esc(s.duration_ms)} ms` : "-"}</td>
                  <td>${esc(fmtDate(r.started_at))}</td>
                  <td><button type="button" class="btn btn-ghost btn-sm" data-view-run="${esc(r.id)}">${zh ? "详情" : "Inspect"}</button></td>
                </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`
    : `<div class="empty-box">
        <p class="empty-title">${zh ? "暂无处理记录" : "No processing runs yet"}</p>
        <p class="empty-desc">${zh ? "上传或导入文档后，这里会展示全流程日志与本体抽取明细。" : "Upload or ingest a document to inspect pipeline and ontology logs."}</p>
      </div>`;

  inner.innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title" id="page-title">${zh ? "文档" : "Documents"}</h1>
        <p class="page-subtitle">${zh ? `共 ${state.documents.length} 篇` : `${state.documents.length} total`}</p>
      </div>
      <div class="page-actions">
        <div class="segmented" role="tablist">
          <button type="button" role="tab" class="seg-btn" data-docs-tab="list" aria-selected="${state.docsTab === "list"}">${zh ? "文档列表" : "Documents"}</button>
          <button type="button" role="tab" class="seg-btn" data-docs-tab="runs" aria-selected="${state.docsTab === "runs"}">${zh ? "处理日志" : "Logs"}</button>
        </div>
        <button type="button" class="btn btn-primary btn-sm" id="docs-add-btn">+ ${zh ? "添加文档" : "Add"}</button>
      </div>
    </div>

    ${
      state.docsTab === "runs"
        ? runsContentHtml
        : state.documents.length
          ? `${tagFilterHtml}
            <div class="table-toolbar">
              <input type="search" class="input table-filter" id="doc-filter-input" value="${esc(state.docFilter)}" placeholder="${zh ? "筛选标题、格式、标签或来源..." : "Filter title, format, tag, source..."}" />
            </div>
            <div class="table-wrap">
              <table class="data-table">
                <thead>
                  <tr>
                    <th scope="col">${zh ? "标题" : "Title"}</th>
                    <th scope="col">${zh ? "格式" : "Format"}</th>
                    <th scope="col">${zh ? "标签" : "Tags"}</th>
                    <th scope="col">${zh ? "来源" : "Source"}</th>
                    <th scope="col">${zh ? "更新时间" : "Updated"}</th>
                    <th scope="col">${zh ? "操作" : "Actions"}</th>
                  </tr>
                </thead>
                <tbody>
                  ${
                    docs.length
                      ? docs
                          .map((d) => {
                            const docTags = Array.isArray(d.metadata?.tags) ? d.metadata.tags : [];
                            const tagsCell = docTags.length
                              ? `<div class="tag-list">${docTags.map((t) => `<span class="badge">${esc(t)}</span>`).join("")}</div>`
                              : `<span style="color:var(--ink-3);">-</span>`;
                            return `<tr>
                              <td><strong>${esc(d.title)}</strong></td>
                              <td><span class="badge">${esc(d.format)}</span></td>
                              <td>${tagsCell}</td>
                              <td><code>${esc(d.source_path || "-")}</code></td>
                              <td>${esc(fmtDate(d.updated_at))}</td>
                              <td>
                                <div class="row-actions">
                                  <button type="button" class="btn btn-ghost btn-sm" data-view-doc="${esc(d.id)}">${zh ? "查看" : "View"}</button>
                                  <button type="button" class="btn btn-ghost btn-sm" data-logs-doc="${esc(d.id)}">${zh ? "日志" : "Logs"}</button>
                                  <button type="button" class="btn btn-ghost btn-sm" data-edit-doc="${esc(d.id)}">${zh ? "编辑" : "Edit"}</button>
                                  <button type="button" class="btn btn-danger btn-sm" data-del-doc="${esc(d.id)}">${zh ? "删除" : "Delete"}</button>
                                </div>
                              </td>
                            </tr>`;
                          })
                          .join("")
                      : `<tr><td colspan="6" style="color:var(--ink-3);text-align:center;padding:24px;">${zh ? "无匹配文档" : "No matching documents"}</td></tr>`
                  }
                </tbody>
              </table>
            </div>`
          : `<div class="empty-box">
              <p class="empty-title">${zh ? "暂无文档" : "No documents yet"}</p>
              <p class="empty-desc">${zh ? "支持上传 Markdown / TXT / HTML / JSON / CSV / PDF / Office 文件，或直接抓取网页链接。" : "Upload local files, paste text, or fetch a web URL."}</p>
              <button type="button" class="btn btn-primary btn-sm" id="docs-empty-add">${zh ? "添加文档" : "Add document"}</button>
            </div>`
    }
  `;

  inner.querySelectorAll("[data-docs-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.docsTab = btn.dataset.docsTab || "list";
      renderDocuments();
    });
  });
  inner.querySelectorAll("[data-view-run]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const r = state.processingRuns.find((item) => item.id === btn.dataset.viewRun);
      openProcessingLogsDialog({ runId: btn.dataset.viewRun, title: r?.source_label || "" });
    });
  });
  document.getElementById("docs-add-btn")?.addEventListener("click", openIngestDialog);
  document.getElementById("docs-empty-add")?.addEventListener("click", openIngestDialog);
  inner.querySelectorAll("[data-doc-tag]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedDocTag = btn.dataset.docTag || "";
      renderDocuments();
    });
  });
  document.getElementById("doc-filter-input")?.addEventListener("input", (e) => {
    state.docFilter = e.target.value;
    const pos = e.target.selectionStart;
    renderDocuments();
    const next = document.getElementById("doc-filter-input");
    if (next) {
      next.focus();
      if (pos !== null) next.setSelectionRange(pos, pos);
    }
  });
  inner.querySelectorAll("[data-view-doc]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const doc = state.documents.find((d) => d.id === btn.dataset.viewDoc);
      if (doc) openRawDialog(doc.markdown || "", doc.title);
    });
  });
  inner.querySelectorAll("[data-logs-doc]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const doc = state.documents.find((d) => d.id === btn.dataset.logsDoc);
      openProcessingLogsDialog({ docId: btn.dataset.logsDoc, title: doc?.title || "" });
    });
  });
  inner.querySelectorAll("[data-edit-doc]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const doc = state.documents.find((d) => d.id === btn.dataset.editDoc);
      if (doc) openEditDocumentDialog(doc);
    });
  });
  inner.querySelectorAll("[data-del-doc]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const docId = btn.dataset.delDoc;
      if (!window.confirm(zh ? "确认删除该文档及其索引？" : "Delete this document and its index?")) {
        return;
      }
      try {
        await api(`/api/v1/documents/${encodeURIComponent(docId)}`, { method: "DELETE" });
        toast(zh ? "已删除" : "Deleted");
        await refreshOverviewData();
        renderSidebar();
        renderDocuments();
      } catch (err) {
        toast(err.message);
      }
    });
  });
}

function buildIngestFormHtml(kind) {
  const zh = isZh();
  const tagsField = `
    <div class="field">
      <label for="ingest-tags-${kind}">${zh ? "标签（逗号分隔，可选）" : "Tags (comma-separated, optional)"}</label>
      <input id="ingest-tags-${kind}" name="tags" type="text" class="input" placeholder="${zh ? "例如：架构, RAG" : "e.g. arch, rag"}" />
    </div>`;
  if (kind === "file") {
    return `
      <form class="form-stack" data-ingest-form="file">
        <div class="field">
          <label for="upload-file-input">${zh ? "选择文件" : "Choose file"}</label>
          <input id="upload-file-input" name="file" type="file" class="input" required />
        </div>
        ${tagsField}
        <label class="check-inline"><input type="checkbox" name="compile_wiki" /> ${zh ? "同步生成 Wiki 笔记" : "Sync to Wiki notes"}</label>
        <div class="page-actions" style="justify-content:flex-end;">
          <button type="submit" class="btn btn-primary btn-sm">${zh ? "上传并索引" : "Upload"}</button>
        </div>
      </form>`;
  }
  if (kind === "url") {
    return `
      <form class="form-stack" data-ingest-form="url">
        <div class="field">
          <label for="url-input">${zh ? "网页 URL" : "URL"}</label>
          <input id="url-input" name="url" type="url" class="input" placeholder="https://example.com/article" required />
        </div>
        <div class="field">
          <label for="url-title">${zh ? "标题（可选）" : "Title (optional)"}</label>
          <input id="url-title" name="title" type="text" class="input" placeholder="${zh ? "留空自动提取" : "Auto-detect"}" />
        </div>
        ${tagsField}
        <label class="check-inline"><input type="checkbox" name="compile_wiki" /> ${zh ? "同步生成 Wiki 笔记" : "Sync to Wiki notes"}</label>
        <div class="page-actions" style="justify-content:flex-end;">
          <button type="submit" class="btn btn-primary btn-sm">${zh ? "抓取并索引" : "Fetch & Index"}</button>
        </div>
      </form>`;
  }
  return `
    <form class="form-stack" data-ingest-form="text">
      <div class="form-row">
        <div class="field">
          <label for="text-title">${zh ? "标题" : "Title"}</label>
          <input id="text-title" name="title" type="text" class="input" required />
        </div>
        <div class="field">
          <label for="text-fmt">${zh ? "格式" : "Format"}</label>
          <select id="text-fmt" name="format" class="select">
            <option value="markdown">Markdown</option>
            <option value="text">Text</option>
            <option value="html">HTML</option>
            <option value="json">JSON</option>
            <option value="csv">CSV</option>
          </select>
        </div>
      </div>
      <div class="field">
        <label for="text-body">${zh ? "内容" : "Content"}</label>
        <textarea id="text-body" name="content" class="textarea" required></textarea>
      </div>
      ${tagsField}
      <label class="check-inline"><input type="checkbox" name="compile_wiki" /> ${zh ? "同步生成 Wiki 笔记" : "Sync to Wiki notes"}</label>
      <div class="page-actions" style="justify-content:flex-end;">
        <button type="submit" class="btn btn-primary btn-sm">${zh ? "保存并索引" : "Save & Index"}</button>
      </div>
    </form>`;
}

function renderIngestDialogBody() {
  const zh = isZh();
  const body = document.getElementById("ingest-dialog-body");
  if (!body) return;
  body.innerHTML = `
    <div class="segmented" style="margin-bottom:14px;" role="tablist" aria-label="${zh ? "添加方式" : "Ingest method"}">
      <button type="button" role="tab" class="seg-btn" data-ingest-tab="file" aria-selected="${state.ingestTab === "file"}">${zh ? "文件" : "File"}</button>
      <button type="button" role="tab" class="seg-btn" data-ingest-tab="url" aria-selected="${state.ingestTab === "url"}">${zh ? "网页 URL" : "URL"}</button>
      <button type="button" role="tab" class="seg-btn" data-ingest-tab="text" aria-selected="${state.ingestTab === "text"}">${zh ? "文本" : "Text"}</button>
    </div>
    <div id="ingest-form-slot" role="tabpanel">${buildIngestFormHtml(state.ingestTab)}</div>
  `;
  body.querySelectorAll("[data-ingest-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.ingestTab = btn.dataset.ingestTab;
      renderIngestDialogBody();
    });
  });

  const form = body.querySelector("form");
  form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const kind = state.ingestTab;
    const fd = new FormData(form);
    const compileWiki = Boolean(form.querySelector('[name="compile_wiki"]')?.checked);
    const parsedTags = parseTagsInput(fd.get("tags"));
    const submitBtn = form.querySelector('button[type="submit"]');
    if (submitBtn) submitBtn.disabled = true;
    try {
      let res;
      if (kind === "file") {
        fd.set("compile_wiki", String(compileWiki));
        fd.set("tags", parsedTags.join(","));
        res = await api("/api/v1/documents/upload", { method: "POST", body: fd });
      } else if (kind === "url") {
        res = await api("/api/v1/documents/ingest-url", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            url: String(fd.get("url") || "").trim(),
            title: String(fd.get("title") || "").trim() || null,
            metadata: parsedTags.length ? { tags: parsedTags } : {},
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
            metadata: parsedTags.length ? { tags: parsedTags } : {},
            compile_wiki: compileWiki,
          }),
        });
      }
      toast(
        zh
          ? `已添加「${res.title}」（${res.chunks} 分块）`
          : `Added '${res.title}' (${res.chunks} chunks)`
      );
      document.getElementById("ingest-dialog")?.close();
      await refreshOverviewData();
      renderSidebar();
      renderCurrentRoute();
    } catch (err) {
      toast(`${zh ? "添加失败：" : "Failed: "}${err.message}`);
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });
}

function openIngestDialog() {
  renderIngestDialogBody();
  document.getElementById("ingest-dialog")?.showModal();
}

/* =====================================================================
   View 3: Notes (LLM Wiki)
   ===================================================================== */
async function fetchWikiPage(slug) {
  let page = null;
  let loadErr = null;
  try {
    page = await api(`/api/v1/wiki/pages/${encodeURI(slug)}`);
  } catch (err) {
    loadErr = err;
    page = state.wikiPages.find((p) => p.slug === slug) || null;
  }
  return { page, loadErr };
}

function openWikiEditorDialog(page = null) {
  const zh = isZh();
  const isNew = !page;
  openFormDialog(
    isNew ? (zh ? "新建笔记" : "New Note") : (zh ? "编辑笔记" : "Edit Note"),
    `<form class="form-stack" id="wiki-editor-form">
      ${
        isNew
          ? `<div class="field">
              <label for="wiki-edit-slug">${zh ? "路径 Slug（默认存入 concepts/）" : "Slug (defaults to concepts/)"}</label>
              <input id="wiki-edit-slug" name="slug" type="text" class="input" placeholder="my-note" required />
            </div>`
          : `<div class="field"><label>Slug</label><input type="text" class="input" value="${esc(page.slug)}" disabled /></div>`
      }
      <div class="field">
        <label for="wiki-edit-title">${zh ? "标题" : "Title"}</label>
        <input id="wiki-edit-title" name="title" type="text" class="input" value="${esc(page?.title || "")}" required />
      </div>
      <div class="field">
        <label for="wiki-edit-body">${zh ? "正文 (Markdown)" : "Body (Markdown)"}</label>
        <textarea id="wiki-edit-body" name="body" class="textarea textarea-editor" required>${esc(page?.body || "")}</textarea>
      </div>
      <div class="field">
        <label for="wiki-edit-note">${zh ? "变更说明" : "Change Note"}</label>
        <input id="wiki-edit-note" name="note" type="text" class="input" value="${esc(isNew ? (zh ? "创建笔记" : "Create note") : (zh ? "通过 Web UI 更新" : "Updated via Web UI"))}" />
      </div>
      <div class="page-actions" style="justify-content:flex-end;">
        <button type="submit" class="btn btn-primary btn-sm">${zh ? "保存" : "Save"}</button>
      </div>
    </form>`,
    {
      wide: true,
      onMount: (bodyEl) => {
        bodyEl.querySelector("#wiki-editor-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          let slug = isNew ? String(fd.get("slug") || "").trim().replace(/^\/+|\/+$/g, "") : page.slug;
          if (!slug) {
            toast(zh ? "请输入 Slug" : "Slug is required");
            return;
          }
          if (isNew && !slug.includes("/")) slug = `concepts/${slug}`;
          const payload = {
            title: String(fd.get("title") || "").trim(),
            body: String(fd.get("body") || ""),
            note: String(fd.get("note") || "").trim() || "Updated via Web UI",
            actor: "web-ui",
          };
          if (isNew) payload.page_type = "concept";
          try {
            const saved = await api(`/api/v1/wiki/pages/${encodeURI(slug)}`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
            closeFormDialog();
            toast(zh ? "已保存笔记" : "Note saved");
            await refreshOverviewData();
            renderSidebar();
            if (isNew) {
              location.hash = `#/wiki/${encodeURI(saved.slug || slug)}`;
            } else {
              renderWiki();
            }
          } catch (err) {
            toast(err.message);
          }
        });
      },
    }
  );
}

async function renderWiki() {
  const zh = isZh();
  if (state.wikiSlug) {
    const inner = setWorkspaceWidth("narrow");
    const { page, loadErr } = await fetchWikiPage(state.wikiSlug);
    if (!page) {
      document.title = `${zh ? "笔记" : "Notes"} · doc-tor`;
      inner.innerHTML = `
        <div class="note-box is-warn">
          <strong>${zh ? "无法加载页面" : "Could not load page"}</strong>
          <div><code>${esc(state.wikiSlug)}</code> — ${esc(loadErr?.message || "Not found")}</div>
        </div>
        <a href="#/wiki" class="btn btn-sm">${zh ? "← 返回笔记列表" : "← Back to notes"}</a>
      `;
      return;
    }
    document.title = `${page.title} · doc-tor`;
    const fm = page.frontmatter || {};
    const canEdit = !["index", "log"].includes(page.slug);
    const canDelete = !["index", "schema", "log"].includes(page.slug);
    inner.innerHTML = `
      <div class="wiki-meta-bar">
        <a href="#/wiki">${zh ? "← 笔记" : "← Notes"}</a>
        <span class="badge">${esc(page.page_type)}</span>
        ${fm.revision ? `<span>r${esc(fm.revision)}</span>` : ""}
        ${fm.updated_at ? `<span>${esc(fmtDate(fm.updated_at))}</span>` : ""}
        <div class="page-actions" style="margin-left:auto;">
          <button type="button" class="btn btn-ghost btn-sm" id="wiki-copy-btn">${zh ? "复制" : "Copy"}</button>
          <button type="button" class="btn btn-ghost btn-sm" id="wiki-raw-btn">${zh ? "原文" : "Raw"}</button>
          ${canEdit ? `<button type="button" class="btn btn-sm" id="wiki-edit-btn">${zh ? "编辑" : "Edit"}</button>` : ""}
          <button type="button" class="btn btn-sm" id="wiki-stamp-btn">${zh ? "登记变更" : "Stamp"}</button>
          ${canDelete ? `<button type="button" class="btn btn-danger btn-sm" id="wiki-del-btn">${zh ? "删除" : "Delete"}</button>` : ""}
        </div>
      </div>
      <article class="prose">${renderMarkdown(page.body || "")}</article>
      ${
        Array.isArray(fm.changelog) && fm.changelog.length
          ? `<div class="block-section">
              <h2 class="block-title">${zh ? "变更记录" : "Changelog"}</h2>
              <div class="table-wrap"><table class="data-table">
                <thead><tr><th>Rev</th><th>${zh ? "时间" : "Time"}</th><th>${zh ? "执行者" : "Actor"}</th><th>${zh ? "说明" : "Note"}</th></tr></thead>
                <tbody>${fm.changelog
                  .map(
                    (c) => `<tr><td><code>r${esc(c.rev)}</code></td><td>${esc(fmtDate(c.at))}</td><td>${esc(c.by)}</td><td>${esc(c.note)}</td></tr>`
                  )
                  .join("")}</tbody>
              </table></div>
            </div>`
          : ""
      }
    `;
    bindCopyButtons(inner);
    document.getElementById("wiki-copy-btn")?.addEventListener("click", () => copyText(page.body || ""));
    document.getElementById("wiki-raw-btn")?.addEventListener("click", () => openRawDialog(page.body || "", page.slug));
    document.getElementById("wiki-edit-btn")?.addEventListener("click", () => openWikiEditorDialog(page));
    document.getElementById("wiki-del-btn")?.addEventListener("click", async () => {
      if (!window.confirm(zh ? `确认删除笔记「${page.title}」？` : `Delete note '${page.title}'?`)) {
        return;
      }
      try {
        await api(`/api/v1/wiki/pages/${encodeURI(page.slug)}`, { method: "DELETE" });
        toast(zh ? "已删除笔记" : "Note deleted");
        await refreshOverviewData();
        renderSidebar();
        location.hash = "#/wiki";
      } catch (err) {
        toast(err.message);
      }
    });
    document.getElementById("wiki-stamp-btn")?.addEventListener("click", async () => {
      const note = window.prompt(zh ? "输入变更说明：" : "Enter change note:");
      if (!note || !note.trim()) return;
      try {
        await api("/api/v1/wiki/stamp", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ slug: page.slug, note: note.trim(), actor: "web-ui" }),
        });
        toast(zh ? "已登记" : "Stamped");
        await refreshOverviewData();
        renderSidebar();
        renderWiki();
      } catch (err) {
        toast(err.message);
      }
    });
    return;
  }

  document.title = `${zh ? "笔记" : "Notes"} · doc-tor`;
  const inner = setWorkspaceWidth("default");
  const errCount = state.lintIssues.filter((i) => i.severity === "error").length;

  const filteredPages = state.wikiPages.filter((p) => {
    if (state.wikiTypeFilter === "all") return true;
    if (state.wikiTypeFilter === "system") return ["index", "schema", "log"].includes(p.page_type);
    return p.page_type === state.wikiTypeFilter;
  });

  const filteredIssues =
    state.activeLintCat === "all"
      ? state.lintIssues
      : state.lintIssues.filter((i) => i.category === state.activeLintCat);

  inner.innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title" id="page-title">${zh ? "笔记" : "Notes"}</h1>
        <p class="page-subtitle">docs/ · ${state.wikiPages.length} ${zh ? "页" : "pages"}</p>
      </div>
      <div class="page-actions">
        <div class="segmented" role="tablist">
          <button type="button" role="tab" class="seg-btn" data-wiki-tab="pages" aria-selected="${state.wikiTab === "pages"}">${zh ? "页面" : "Pages"}</button>
          <button type="button" role="tab" class="seg-btn" data-wiki-tab="lint" aria-selected="${state.wikiTab === "lint"}">
            ${zh ? "检查" : "Lint"}${state.lintIssues.length ? ` (${state.lintIssues.length})` : ""}
          </button>
        </div>
        <button type="button" class="btn btn-primary btn-sm" id="wiki-new-btn">+ ${zh ? "新建" : "New"}</button>
        <a href="/api/v1/wiki/export" download="doc-tor-wiki.zip" class="btn btn-sm">${zh ? "导出 ZIP" : "Export ZIP"}</a>
        <button type="button" class="btn btn-sm" id="wiki-compile-btn">${zh ? "重新编译" : "Compile"}</button>
      </div>
    </div>

    ${
      state.wikiTab === "pages"
        ? `<div class="table-toolbar">
            <div class="segmented" role="group">
              ${[
                ["all", zh ? "全部" : "All"],
                ["concept", zh ? "概念" : "Concepts"],
                ["source", zh ? "来源" : "Sources"],
                ["entity", zh ? "实体" : "Entities"],
                ["system", zh ? "系统" : "System"],
              ]
                .map(
                  ([k, label]) =>
                    `<button type="button" class="seg-btn" data-wiki-type="${k}" aria-pressed="${state.wikiTypeFilter === k}">${label}</button>`
                )
                .join("")}
            </div>
          </div>
          <div class="list-card">
            ${
              filteredPages.length
                ? filteredPages
                    .map(
                      (p) => `
                  <a href="#/wiki/${encodeURI(p.slug)}" class="list-row list-row-link">
                    <div class="list-row-main">
                      <div class="list-row-title">${esc(p.title)}</div>
                      <div class="list-row-meta"><code>${esc(p.slug)}.md</code></div>
                    </div>
                    <span class="badge">${esc(p.page_type)}</span>
                  </a>`
                    )
                    .join("")
                : `<div class="list-row"><span style="color:var(--ink-3);">${zh ? "该分类下暂无页面" : "No pages in this category"}</span></div>`
            }
          </div>`
        : `<div class="table-toolbar">
            <div class="segmented" role="group">
              ${[
                ["all", zh ? "全部" : "All"],
                ["structure", zh ? "结构" : "Structure"],
                ["provenance", zh ? "出处" : "Provenance"],
                ["freshness", zh ? "时效" : "Freshness"],
                ["change_tracking", zh ? "变更" : "Tracking"],
              ]
                .map(
                  ([k, label]) =>
                    `<button type="button" class="seg-btn" data-lint-cat="${k}" aria-pressed="${state.activeLintCat === k}">${label}</button>`
                )
                .join("")}
            </div>
            <span class="badge ${errCount ? "badge-err" : state.lintIssues.length ? "badge-warn" : "badge-ok"}">
              ${state.lintIssues.length === 0 ? (zh ? "✓ 通过" : "✓ Passed") : `${errCount} err / ${state.lintIssues.length - errCount} warn`}
            </span>
          </div>
          ${
            filteredIssues.length
              ? `<div class="table-wrap"><table class="data-table">
                  <thead><tr><th>Rule</th><th>${zh ? "级别" : "Severity"}</th><th>${zh ? "页面" : "Page"}</th><th>${zh ? "说明" : "Message"}</th></tr></thead>
                  <tbody>${filteredIssues
                    .map(
                      (i) => `<tr>
                        <td><code>${esc(i.rule_id || i.code)}</code></td>
                        <td><span class="badge ${i.severity === "error" ? "badge-err" : "badge-warn"}">${esc(i.severity)}</span></td>
                        <td><code>${esc(i.slug || i.page_slug || "-")}</code></td>
                        <td>${esc(i.message)}</td>
                      </tr>`
                    )
                    .join("")}</tbody>
                </table></div>`
              : `<div class="empty-box"><p class="empty-title">${zh ? "没有发现问题" : "No issues found"}</p></div>`
          }`
    }
  `;

  inner.querySelectorAll("[data-wiki-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.wikiTab = btn.dataset.wikiTab;
      renderWiki();
    });
  });
  inner.querySelectorAll("[data-wiki-type]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.wikiTypeFilter = btn.dataset.wikiType;
      renderWiki();
    });
  });
  inner.querySelectorAll("[data-lint-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeLintCat = btn.dataset.lintCat;
      renderWiki();
    });
  });
  document.getElementById("wiki-new-btn")?.addEventListener("click", () => openWikiEditorDialog(null));
  document.getElementById("wiki-compile-btn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/v1/wiki/compile", { method: "POST" });
      toast(zh ? `已编译 ${res.compiled} 页` : `Compiled ${res.compiled} pages`);
      await refreshOverviewData();
      renderSidebar();
      renderWiki();
    } catch (err) {
      toast(err.message);
    }
  });
}

/* =====================================================================
   View 4: Ontology Graph
   ===================================================================== */
function buildGraphSvg(entities, links, selectedId) {
  if (!entities.length) return "";
  const w = 780;
  const h = 360;
  const cx = w / 2;
  const cy = h / 2;
  const nodes = entities.slice(0, 28);
  const pos = new Map();
  const rx = Math.min(290, w * 0.38);
  const ry = Math.min(130, h * 0.36);

  nodes.forEach((ent, idx) => {
    if (nodes.length === 1) pos.set(ent.id, { x: cx, y: cy });
    else {
      const angle = (Math.PI * 2 * idx) / nodes.length - Math.PI / 2;
      pos.set(ent.id, { x: cx + Math.cos(angle) * rx, y: cy + Math.sin(angle) * ry });
    }
  });

  const edgeSvg = links
    .filter((l) => pos.has(l.source_entity_id) && pos.has(l.target_entity_id))
    .map((l) => {
      const a = pos.get(l.source_entity_id);
      const b = pos.get(l.target_entity_id);
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      return `
        <line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" class="graph-edge" />
        <text x="${mx.toFixed(1)}" y="${(my - 4).toFixed(1)}" text-anchor="middle" class="graph-edge-label">${esc(l.relation_type)}</text>`;
    })
    .join("");

  const nodeSvg = nodes
    .map((ent) => {
      const p = pos.get(ent.id);
      const sel = ent.id === selectedId ? " is-selected" : "";
      const label = ent.name.length > 14 ? `${ent.name.slice(0, 13)}…` : ent.name;
      return `
        <g class="graph-node${sel}" data-entity-type="${esc(ent.entity_type || "")}" data-node-id="${esc(ent.id)}" tabindex="0" role="button" aria-label="${esc(ent.name)} (${esc(ent.entity_type || "")})">
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="10" />
          <text x="${p.x.toFixed(1)}" y="${(p.y + 24).toFixed(1)}" text-anchor="middle">${esc(label)}</text>
        </g>`;
    })
    .join("");

  const presentTypes = [...new Set(nodes.map((n) => n.entity_type).filter(Boolean))].sort();
  const typeColorVars = {
    Person: ["#dbeafe", "#3b82f6"],
    Organization: ["#fef3c7", "#d97706"],
    Technology: ["#dcfce7", "#16a34a"],
    Concept: ["#ede9fe", "#7c3aed"],
    Document: ["#f1f5f9", "#64748b"],
    Event: ["#ffe4e6", "#e11d48"],
  };
  const legendHtml = presentTypes.length
    ? `<div class="graph-legend">${presentTypes
        .map((tp) => {
          const [fill, stroke] = typeColorVars[tp] || ["var(--surface)", "var(--border-strong)"];
          return `<span class="graph-legend-item"><span class="graph-legend-dot" style="--dot-fill:${fill};--dot-stroke:${stroke};"></span>${esc(tp)}</span>`;
        })
        .join("")}</div>`
    : "";

  return `<div class="graph-wrap"><svg viewBox="0 0 ${w} ${h}" class="graph-svg" role="img" aria-label="Ontology graph">${edgeSvg}${nodeSvg}</svg>${legendHtml}</div>`;
}

function openEntityDialog() {
  const zh = isZh();
  const body = document.getElementById("entity-dialog-body");
  if (!body) return;
  body.innerHTML = `
    <form class="form-stack" id="modal-entity-form">
      <div class="form-row">
        <div class="field">
          <label for="m-ent-name">${zh ? "名称" : "Name"}</label>
          <input id="m-ent-name" name="name" class="input" required />
        </div>
        <div class="field">
          <label for="m-ent-type">${zh ? "类型" : "Type"}</label>
          <select id="m-ent-type" name="entity_type" class="select">
            ${(state.ontologyTypes.length ? state.ontologyTypes : [{ name: "Concept" }])
              .map((ty) => `<option value="${esc(ty.name)}">${esc(ty.name)}</option>`)
              .join("")}
          </select>
        </div>
      </div>
      <div class="field">
        <label for="m-ent-summary">${zh ? "摘要（可选）" : "Summary (optional)"}</label>
        <input id="m-ent-summary" name="summary" class="input" />
      </div>
      <div class="page-actions" style="justify-content:flex-end;">
        <button type="submit" class="btn btn-primary btn-sm">${zh ? "保存" : "Save"}</button>
      </div>
    </form>
  `;
  body.querySelector("#modal-entity-form")?.addEventListener("submit", async (e) => {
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
      state.selectedNeighbors = null;
      document.getElementById("entity-dialog")?.close();
      toast(zh ? `已创建「${ent.name}」` : `Created '${ent.name}'`);
      await refreshOverviewData();
      renderSidebar();
      renderOntology();
    } catch (err) {
      toast(err.message);
    }
  });
  document.getElementById("entity-dialog")?.showModal();
}

function openEditEntityDialog(entity) {
  const zh = isZh();
  const aliasText = Array.isArray(entity.aliases) ? entity.aliases.join(", ") : "";
  openFormDialog(
    zh ? "编辑实体" : "Edit Entity",
    `<form class="form-stack" id="edit-entity-form">
      <div class="form-row">
        <div class="field">
          <label for="edit-ent-name">${zh ? "名称" : "Name"}</label>
          <input id="edit-ent-name" name="name" class="input" value="${esc(entity.name)}" required />
        </div>
        <div class="field">
          <label for="edit-ent-type">${zh ? "类型" : "Type"}</label>
          <select id="edit-ent-type" name="entity_type" class="select">
            ${(state.ontologyTypes.length ? state.ontologyTypes : [{ name: entity.entity_type }])
              .map(
                (ty) =>
                  `<option value="${esc(ty.name)}" ${ty.name === entity.entity_type ? "selected" : ""}>${esc(ty.name)}</option>`
              )
              .join("")}
          </select>
        </div>
      </div>
      <div class="field">
        <label for="edit-ent-aliases">${zh ? "别名（逗号分隔）" : "Aliases (comma-separated)"}</label>
        <input id="edit-ent-aliases" name="aliases" class="input" value="${esc(aliasText)}" />
      </div>
      <div class="field">
        <label for="edit-ent-summary">${zh ? "摘要" : "Summary"}</label>
        <input id="edit-ent-summary" name="summary" class="input" value="${esc(entity.summary || "")}" />
      </div>
      <div class="page-actions" style="justify-content:flex-end;">
        <button type="submit" class="btn btn-primary btn-sm">${zh ? "保存" : "Save"}</button>
      </div>
    </form>`,
    {
      onMount: (bodyEl) => {
        bodyEl.querySelector("#edit-entity-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api(`/api/v1/ontology/entities/${encodeURIComponent(entity.id)}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                name: String(fd.get("name") || "").trim(),
                entity_type: String(fd.get("entity_type") || entity.entity_type),
                aliases: parseTagsInput(fd.get("aliases")),
                summary: String(fd.get("summary") || "").trim(),
              }),
            });
            closeFormDialog();
            state.selectedNeighbors = null;
            toast(zh ? "已更新实体" : "Entity updated");
            await refreshOverviewData();
            renderSidebar();
            renderOntology();
          } catch (err) {
            toast(err.message);
          }
        });
      },
    }
  );
}

function openLinkDialog() {
  const zh = isZh();
  if (state.entities.length < 2) return;
  const srcDefault = state.selectedEntityId || state.entities[0].id;
  const tgtDefault = state.entities.find((e) => e.id !== srcDefault)?.id || state.entities[0].id;
  const options = (selId) =>
    state.entities
      .map(
        (e) =>
          `<option value="${esc(e.id)}" ${e.id === selId ? "selected" : ""}>${esc(e.name)} (${esc(e.entity_type)})</option>`
      )
      .join("");
  openFormDialog(
    zh ? "新建关系" : "New Relation",
    `<form class="form-stack" id="add-link-form">
      <div class="field">
        <label for="link-src">${zh ? "源实体" : "Source Entity"}</label>
        <select id="link-src" name="source_entity_id" class="select">${options(srcDefault)}</select>
      </div>
      <div class="field">
        <label for="link-rel">${zh ? "关系类型" : "Relation Type"}</label>
        <input id="link-rel" name="relation_type" class="input" placeholder="USES / RELATES_TO / PART_OF" required />
      </div>
      <div class="field">
        <label for="link-tgt">${zh ? "目标实体" : "Target Entity"}</label>
        <select id="link-tgt" name="target_entity_id" class="select">${options(tgtDefault)}</select>
      </div>
      <div class="page-actions" style="justify-content:flex-end;">
        <button type="submit" class="btn btn-primary btn-sm">${zh ? "创建关系" : "Create Link"}</button>
      </div>
    </form>`,
    {
      onMount: (bodyEl) => {
        bodyEl.querySelector("#add-link-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api("/api/v1/ontology/links", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                source_entity_id: String(fd.get("source_entity_id") || ""),
                relation_type: String(fd.get("relation_type") || "").trim().toUpperCase(),
                target_entity_id: String(fd.get("target_entity_id") || ""),
              }),
            });
            closeFormDialog();
            state.selectedNeighbors = null;
            toast(zh ? "已创建关系" : "Link created");
            await refreshOverviewData();
            renderSidebar();
            renderOntology();
          } catch (err) {
            toast(err.message);
          }
        });
      },
    }
  );
}

function renderNeighborsSection(selected, data, zh) {
  if (!data || data.entity?.id !== selected.id) {
    return `<div class="neighbor-list"><span style="font-size:12px;color:var(--ink-3);">${zh ? "加载关联关系..." : "Loading relations..."}</span></div>`;
  }
  const edges = data.links || [];
  if (!edges.length) {
    return `<div class="neighbor-list"><span style="font-size:12px;color:var(--ink-3);">${zh ? "暂无关联关系" : "No connected relations"}</span></div>`;
  }
  const entityMap = new Map(state.entities.map((e) => [e.id, e]));
  (data.neighbors || []).forEach((n) => entityMap.set(n.id, n));
  entityMap.set(selected.id, selected);
  return `
    <div class="neighbor-list">
      <div style="font-size:12px;color:var(--ink-3);">${zh ? `关联关系 (${edges.length})` : `Relations (${edges.length})`}</div>
      ${edges
        .map((lnk) => {
          const src = entityMap.get(lnk.source_entity_id)?.name || lnk.source_entity_id;
          const tgt = entityMap.get(lnk.target_entity_id)?.name || lnk.target_entity_id;
          return `
            <div class="neighbor-row">
              <span class="neighbor-edge-text">
                <strong>${esc(src)}</strong>
                <span class="badge">${esc(lnk.relation_type)}</span>
                <strong>${esc(tgt)}</strong>
              </span>
              <button type="button" class="icon-btn" data-del-link="${esc(lnk.id)}" aria-label="${zh ? "删除关系" : "Delete link"}" title="${zh ? "删除关系" : "Delete link"}">×</button>
            </div>`;
        })
        .join("")}
    </div>`;
}

function renderOntology() {
  const zh = isZh();
  document.title = `${zh ? "关系" : "Graph"} · doc-tor`;
  const inner = setWorkspaceWidth("default");
  const selected = state.entities.find((e) => e.id === state.selectedEntityId) || null;
  if (!selected) state.selectedNeighbors = null;

  let contentHtml = "";
  if (state.ontologyTab === "types") {
    contentHtml = `
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>${zh ? "类型" : "Type"}</th><th>${zh ? "说明" : "Description"}</th><th>${zh ? "属性" : "Properties"}</th></tr></thead>
        <tbody>${state.ontologyTypes
          .map(
            (ty) => `<tr>
              <td><span class="badge">${esc(ty.name)}</span></td>
              <td>${esc(ty.description)}</td>
              <td><code>${esc((ty.properties || []).map((p) => p.name).join(", ") || "-")}</code></td>
            </tr>`
          )
          .join("")}</tbody>
      </table></div>`;
  } else if (!state.entities.length) {
    contentHtml = `
      <div class="empty-box">
        <p class="empty-title">${zh ? "还没有实体" : "No entities yet"}</p>
        <p class="empty-desc">${zh ? "摄取文档时会自动抽取实体，也可以手动新建。" : "Entities are extracted on ingest or added manually."}</p>
        <button type="button" class="btn btn-primary btn-sm" id="ont-empty-add">${zh ? "新建实体" : "New entity"}</button>
      </div>`;
  } else if (state.ontologyTab === "list") {
    contentHtml = `
      <div class="list-card">${state.entities
        .map(
          (ent) => `
          <div class="list-row list-row-link" data-node-id="${esc(ent.id)}" role="button" tabindex="0">
            <div class="list-row-main">
              <div class="list-row-title">${esc(ent.name)}</div>
              <div class="list-row-meta">${esc(ent.summary || "-")}</div>
            </div>
            <span class="badge">${esc(ent.entity_type)}</span>
          </div>`
        )
        .join("")}</div>`;
  } else {
    contentHtml = buildGraphSvg(state.entities, state.links, state.selectedEntityId);
  }

  inner.innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title" id="page-title">${zh ? "关系" : "Graph"}</h1>
        <p class="page-subtitle">${state.entities.length} ${zh ? "实体" : "entities"} · ${state.links.length} ${zh ? "连边" : "links"}</p>
      </div>
      <div class="page-actions">
        <div class="segmented" role="tablist">
          <button type="button" role="tab" class="seg-btn" data-ont-tab="graph" aria-selected="${state.ontologyTab === "graph"}">${zh ? "图谱" : "Graph"}</button>
          <button type="button" role="tab" class="seg-btn" data-ont-tab="list" aria-selected="${state.ontologyTab === "list"}">${zh ? "列表" : "List"}</button>
          <button type="button" role="tab" class="seg-btn" data-ont-tab="types" aria-selected="${state.ontologyTab === "types"}">${zh ? "类型" : "Types"}</button>
        </div>
        ${state.entities.length >= 2 ? `<button type="button" class="btn btn-sm" id="ont-add-link-btn">+ ${zh ? "新建关系" : "New link"}</button>` : ""}
        <button type="button" class="btn btn-primary btn-sm" id="ont-add-btn">+ ${zh ? "新建实体" : "New entity"}</button>
      </div>
    </div>

    ${contentHtml}
    ${
      selected && state.ontologyTab !== "types"
        ? `<div class="entity-detail">
            <div class="entity-detail-head">
              <div class="status-row" style="margin-bottom:0;">
                <strong>${esc(selected.name)}</strong>
                <span class="badge">${esc(selected.entity_type)}</span>
                ${
                  Array.isArray(selected.aliases) && selected.aliases.length
                    ? `<span style="font-size:12px;color:var(--ink-3);">${esc(selected.aliases.join(" / "))}</span>`
                    : ""
                }
              </div>
              <div class="row-actions">
                <button type="button" class="btn btn-ghost btn-sm" id="ont-edit-entity-btn">${zh ? "编辑" : "Edit"}</button>
                <button type="button" class="btn btn-danger btn-sm" id="ont-del-entity-btn">${zh ? "删除" : "Delete"}</button>
              </div>
            </div>
            <div style="font-size:13px;color:var(--ink-2);">${esc(selected.summary || (zh ? "暂无摘要" : "No summary"))}</div>
            ${
              Object.keys(selected.properties || {}).length
                ? `<div style="margin-top:8px;font-size:12px;"><code>${esc(JSON.stringify(selected.properties))}</code></div>`
                : ""
            }
            <div id="ont-neighbors-slot">${renderNeighborsSection(selected, state.selectedNeighbors, zh)}</div>
          </div>`
        : ""
    }
  `;

  inner.querySelectorAll("[data-ont-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.ontologyTab = btn.dataset.ontTab;
      renderOntology();
    });
  });
  document.getElementById("ont-add-btn")?.addEventListener("click", openEntityDialog);
  document.getElementById("ont-empty-add")?.addEventListener("click", openEntityDialog);
  document.getElementById("ont-add-link-btn")?.addEventListener("click", openLinkDialog);
  document.getElementById("ont-edit-entity-btn")?.addEventListener("click", () => {
    if (selected) openEditEntityDialog(selected);
  });
  document.getElementById("ont-del-entity-btn")?.addEventListener("click", async () => {
    if (!selected) return;
    if (!window.confirm(zh ? `确认删除实体「${selected.name}」及其关联关系？` : `Delete entity '${selected.name}' and its links?`)) {
      return;
    }
    try {
      await api(`/api/v1/ontology/entities/${encodeURIComponent(selected.id)}`, { method: "DELETE" });
      state.selectedEntityId = null;
      state.selectedNeighbors = null;
      toast(zh ? "已删除实体" : "Entity deleted");
      await refreshOverviewData();
      renderSidebar();
      renderOntology();
    } catch (err) {
      toast(err.message);
    }
  });

  const bindLinkDeletes = (scope) => {
    scope.querySelectorAll("[data-del-link]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const linkId = btn.dataset.delLink;
        try {
          await api(`/api/v1/ontology/links/${encodeURIComponent(linkId)}`, { method: "DELETE" });
          state.selectedNeighbors = null;
          toast(zh ? "已删除关系" : "Link deleted");
          await refreshOverviewData();
          renderSidebar();
          renderOntology();
        } catch (err) {
          toast(err.message);
        }
      });
    });
  };
  bindLinkDeletes(inner);

  inner.querySelectorAll("[data-node-id]").forEach((node) => {
    const pick = () => {
      state.selectedEntityId = node.dataset.nodeId;
      state.selectedNeighbors = null;
      renderOntology();
    };
    node.addEventListener("click", pick);
    node.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        pick();
      }
    });
  });

  if (
    selected &&
    state.ontologyTab !== "types" &&
    (!state.selectedNeighbors || state.selectedNeighbors.entity?.id !== selected.id)
  ) {
    const targetId = selected.id;
    api(`/api/v1/ontology/entities/${encodeURIComponent(targetId)}/neighbors?depth=2`)
      .then((data) => {
        if (state.route !== "ontology" || state.selectedEntityId !== targetId) return;
        state.selectedNeighbors = data;
        const slot = document.getElementById("ont-neighbors-slot");
        if (slot) {
          slot.innerHTML = renderNeighborsSection(selected, data, zh);
          bindLinkDeletes(slot);
        }
      })
      .catch(() => {});
  }
}

/* =====================================================================
   View 5: Status / Doctor
   ===================================================================== */
async function renderDoctor(checkNetwork = false, forceFetch = true) {
  const zh = isZh();
  document.title = `${zh ? "状态" : "Status"} · doc-tor`;
  const inner = setWorkspaceWidth("default");

  if (forceFetch || !state.doctor) {
    try {
      const qs = checkNetwork ? "?check_network=true" : "";
      state.doctor = await api(`/api/v1/doctor${qs}`);
    } catch (err) {
      inner.innerHTML = `<div class="note-box is-warn"><strong>${zh ? "读取状态失败" : "Status unavailable"}</strong><div>${esc(err.message)}</div></div>`;
      return;
    }
  }

  const d = state.doctor;
  const counts = d.counts || {};
  const lint = d.wiki_lint || {};
  const emb = d.embedding || {};
  const stored = emb.stored || {};
  const current = emb.current || {};
  const extras = d.optional_extras || {};
  const providers = d.providers || {};

  let embBadge = `<span class="badge badge-ok">${zh ? "一致 (ok)" : "ok"}</span>`;
  if (emb.status === "mismatch") embBadge = `<span class="badge badge-err">${zh ? "不一致 (mismatch)" : "mismatch"}</span>`;
  else if (emb.status === "empty") embBadge = `<span class="badge badge-warn">${zh ? "空索引 (empty)" : "empty"}</span>`;

  inner.innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title" id="page-title">${zh ? "状态" : "Status"}</h1>
        <p class="page-subtitle">${zh ? "存储统计、向量索引指纹、解析器与模型配置" : "Storage counts, vector index fingerprint, parsers, and providers"}</p>
      </div>
      <div class="page-actions">
        <button type="button" class="btn btn-sm" id="doc-token-btn">${getApiToken() ? (zh ? "令牌已设" : "Token set") : "API Token"}</button>
        <button type="button" class="btn btn-sm" id="doc-refresh-btn">${zh ? "刷新" : "Refresh"}</button>
        <button type="button" class="btn btn-sm" id="doc-net-btn">${zh ? "联网检测" : "Check network"}</button>
        <button type="button" class="btn btn-primary btn-sm" id="doc-reindex-btn">${zh ? "重建向量索引" : "Reindex"}</button>
      </div>
    </div>

    <div class="stats-grid">
      <div class="stat-card"><div class="stat-label">${zh ? "文档" : "Docs"}</div><div class="stat-value">${esc(counts.documents ?? 0)}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "分块" : "Chunks"}</div><div class="stat-value">${esc(counts.chunks ?? 0)}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "实体" : "Entities"}</div><div class="stat-value">${esc(counts.entities ?? 0)}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "连边" : "Links"}</div><div class="stat-value">${esc(counts.links ?? 0)}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "笔记" : "Notes"}</div><div class="stat-value">${esc(counts.wiki_pages ?? 0)}</div></div>
      <div class="stat-card"><div class="stat-label">Lint</div><div class="stat-value" style="color:${lint.errors ? "var(--err)" : lint.warnings ? "var(--warn)" : "var(--ok)"}">${esc(lint.errors ?? 0)}/${esc(lint.warnings ?? 0)}</div></div>
    </div>

    <div class="block-section">
      <div class="status-row">
        <h2 class="block-title" style="margin:0;">${zh ? "向量索引" : "Vector Index"}</h2>
        ${embBadge}
      </div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>${zh ? "项" : "Field"}</th><th>${zh ? "库内" : "Stored"}</th><th>${zh ? "当前" : "Current"}</th></tr></thead>
        <tbody>
          <tr><td>Provider</td><td><code>${esc(stored.provider || "-")}</code></td><td><code>${esc(current.provider || "-")}</code></td></tr>
          <tr><td>Model</td><td><code>${esc(stored.model || "-")}</code></td><td><code>${esc(current.model || "-")}</code></td></tr>
          <tr><td>Dimension</td><td><code>${esc(stored.dim ?? "-")}</code></td><td><code>${esc(current.dim ?? "-")}</code></td></tr>
        </tbody>
      </table></div>
    </div>

    <div class="block-section">
      <h2 class="block-title">${zh ? "可选解析器与存储" : "Optional Extras"}</h2>
      <div class="chip-grid">
        ${Object.entries(extras)
          .map(
            ([k, installed]) =>
              `<span class="badge ${installed ? "badge-ok" : ""}">${installed ? "●" : "○"} ${esc(k)}</span>`
          )
          .join("")}
      </div>
    </div>

    <div class="block-section">
      <h2 class="block-title">${zh ? "当前配置与路径" : "Configuration & Paths"}</h2>
      <div class="table-wrap"><table class="data-table">
        <tbody>
          ${Object.entries({ ...providers, data_dir: d.data_dir, db_path: d.db_path, wiki_dir: d.wiki_dir })
            .map(([k, v]) => `<tr><td style="color:var(--ink-3);width:200px;"><code>${esc(k)}</code></td><td><code>${esc(v === null || v === undefined ? "-" : String(v))}</code></td></tr>`)
            .join("")}
        </tbody>
      </table></div>
    </div>
  `;

  document.getElementById("doc-token-btn")?.addEventListener("click", () => {
    openApiTokenDialog({
      onSaved: async () => {
        await refreshOverviewData();
        renderSidebar();
        await renderDoctor(false, true);
      },
    });
  });
  document.getElementById("doc-refresh-btn")?.addEventListener("click", () => renderDoctor(false, true));
  document.getElementById("doc-net-btn")?.addEventListener("click", () => renderDoctor(true, true));
  document.getElementById("doc-reindex-btn")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api("/api/v1/reindex", { method: "POST" });
      toast(
        zh
          ? `已重建 ${res.chunks ?? 0} 个分块向量`
          : `Reindexed ${res.chunks ?? 0} chunks`
      );
      await refreshOverviewData();
      renderSidebar();
      await renderDoctor(false, true);
    } catch (err) {
      toast(err.message);
    } finally {
      btn.disabled = false;
    }
  });
}

/* =====================================================================
   View 6: Docs / Tutorials (All existing guides live here)
   ===================================================================== */
function buildDocsToc(container) {
  const tocEl = document.getElementById("docs-toc-list");
  if (!tocEl || !container) return;
  const headings = [...container.querySelectorAll("h2[id]")];
  if (!headings.length) {
    tocEl.innerHTML = "";
    return;
  }
  tocEl.innerHTML = headings
    .map((h) => `<a href="javascript:void(0)" class="docs-toc-link" data-toc-target="${esc(h.id)}">${esc(h.textContent)}</a>`)
    .join("");
  tocEl.querySelectorAll("[data-toc-target]").forEach((a) => {
    a.addEventListener("click", (e) => {
      e.preventDefault();
      document.getElementById(a.dataset.tocTarget)?.scrollIntoView({ behavior: "smooth" });
    });
  });

  if (state.tocObserver) state.tocObserver.disconnect();
  state.tocObserver = new IntersectionObserver(
    (entries) => {
      const vis = entries.find((en) => en.isIntersecting);
      if (!vis) return;
      tocEl.querySelectorAll(".docs-toc-link").forEach((link) => {
        link.classList.toggle("is-active", link.dataset.tocTarget === vis.target.id);
      });
    },
    { rootMargin: "-80px 0px -65% 0px" }
  );
  headings.forEach((h) => state.tocObserver.observe(h));
}

function renderDocsShell(bodyHtml, activePage) {
  const zh = isZh();
  const inner = setWorkspaceWidth("docs");
  const tabs = [
    ["getting-started", zh ? "快速入门" : "Quickstart"],
    ["presets", zh ? "模型预设" : "Model Presets"],
    ["schema", zh ? "治理规范" : "Wiki Schema"],
    ["log", zh ? "变更日志" : "Changelog"],
  ];

  inner.innerHTML = `
    <nav class="docs-subnav" aria-label="${zh ? "教程目录" : "Docs navigation"}">
      ${tabs
        .map(
          ([slug, label]) =>
            `<a href="#/docs/${slug}" class="docs-tab"${activePage === slug ? ' aria-current="page"' : ""}>${label}</a>`
        )
        .join("")}
      <a href="/docs" target="_blank" rel="noopener" class="docs-tab" style="margin-left:auto;">API 文档 ↗</a>
      <a href="/openapi.json" target="_blank" rel="noopener" class="docs-tab">OpenAPI ↗</a>
    </nav>
    <div class="docs-layout">
      <article class="prose" id="docs-article">${bodyHtml}</article>
      <aside class="docs-toc" aria-label="${zh ? "本页目录" : "On this page"}">
        <div class="docs-toc-title">${zh ? "本页目录" : "On this page"}</div>
        <div class="docs-toc-list" id="docs-toc-list"></div>
      </aside>
    </div>
  `;
  const article = document.getElementById("docs-article");
  bindCopyButtons(article);
  buildDocsToc(article);
}

function getDocsSetupContent(tabId, zh) {
  if (tabId === "file") {
    return `
      <ol class="docs-steps">
        <li class="docs-step">
          <div>${zh ? "安装可选解析器（PDF / Office）：" : "Install optional binary parsers (PDF / Office):"}</div>
          ${codeCardHtml("bash", "uv sync --extra markitdown")}
        </li>
        <li class="docs-step">
          <div>${zh ? "在 <code>文档</code> 页面点击「+ 添加」上传文件，或用 CLI 批量导入目录：" : "Upload files via the Add modal, or ingest a directory via CLI:"}</div>
          ${codeCardHtml("bash", "uv run doc-tor ingest ./path/to/docs --recursive")}
        </li>
      </ol>`;
  }
  if (tabId === "url") {
    return `
      <ol class="docs-steps">
        <li class="docs-step">
          <div>${zh ? "免 Key 通过 Jina Reader 抓取网页（免费 20 RPM）：" : "Fetch webpages keyless via Jina Reader (20 RPM free):"}</div>
          ${codeCardHtml("bash", 'uv run doc-tor ingest-url https://example.com/article --title "示例文章"')}
        </li>
        <li class="docs-step">
          <div>${zh ? "如需更高频次，在 <code>.env</code> 配置 <code>DOC_TOR_JINA_API_KEY</code>。" : "Set <code>DOC_TOR_JINA_API_KEY</code> in <code>.env</code> for higher limits."}</div>
        </li>
      </ol>`;
  }
  if (tabId === "cli") {
    return `
      <ol class="docs-steps">
        <li class="docs-step"><div>${zh ? "初始化并检查环境：" : "Initialize and inspect environment:"}</div>${codeCardHtml("bash", "uv run doc-tor init\nuv run doc-tor doctor")}</li>
        <li class="docs-step"><div>${zh ? "监听本地目录自动同步：" : "Watch a local directory for incremental sync:"}</div>${codeCardHtml("bash", "uv run doc-tor watch ./notes --prune")}</li>
        <li class="docs-step"><div>${zh ? "Wiki Lint 校验与离线评测：" : "Wiki lint and offline evals:"}</div>${codeCardHtml("bash", "uv run doc-tor wiki lint --strict\nuv run python -m doc_tor.evals.runner --dataset evals/sample_dataset.json --top-k 5 --run-rag")}</li>
      </ol>`;
  }
  if (tabId === "api") {
    return `
      <ol class="docs-steps">
        <li class="docs-step"><div>${zh ? "启动本地服务：" : "Start the API server:"}</div>${codeCardHtml("bash", "uv run doc-tor serve --host 127.0.0.1 --port 8000")}</li>
        <li class="docs-step"><div>${zh ? "调用 SSE 流式 RAG 问答：" : "Stream RAG answers over SSE:"}</div>${codeCardHtml("bash", 'curl -N -X POST http://127.0.0.1:8000/api/v1/rag/ask/stream \\\n  -H "Content-Type: application/json" \\\n  -d \'{"question": "什么是 doc-tor？", "rerank": true}\'')}</li>
      </ol>`;
  }
  return `
    <ol class="docs-steps">
      <li class="docs-step"><div>${zh ? "导入一篇文档建立全文与向量索引：" : "Ingest a document to build FTS5 and vector indexes:"}</div>${codeCardHtml("bash", "uv run doc-tor ingest README.md")}</li>
      <li class="docs-step"><div>${zh ? "执行混合检索：" : "Run hybrid search:"}</div>${codeCardHtml("bash", 'uv run doc-tor search "混合检索" --mode hybrid --rerank')}</li>
      <li class="docs-step"><div>${zh ? "生成带引用的 RAG 回答：" : "Ask a grounded RAG question:"}</div>${codeCardHtml("bash", 'uv run doc-tor ask "doc-tor 有哪些存储组件？"')}</li>
    </ol>`;
}

async function renderDocs() {
  const zh = isZh();
  const page = state.docsPage;

  if (page === "presets") {
    document.title = `${zh ? "模型预设" : "Model Presets"} · ${zh ? "教程" : "Docs"}`;
    const llmList = state.presets?.llm || [];
    const rerankMap = state.presets?.reranker || {};
    const envSample = `DOC_TOR_LLM_PRESET=gemini\nDOC_TOR_LLM_API_KEY=<your-api-key>\n\n# Reranker\nDOC_TOR_RERANKER_PROVIDER=http\nDOC_TOR_RERANKER_BASE_URL=https://api.jina.ai/v1\nDOC_TOR_RERANKER_API_KEY=<your-jina-key>\nDOC_TOR_RERANKER_MODEL=jina-reranker-v2-base-multilingual`;
    renderDocsShell(
      `
      <h1 id="page-title">${zh ? "模型预设" : "Model Presets"}</h1>
      <p>${zh ? "支持标准 OpenAI 兼容协议，在 <code>.env</code> 中设置 <code>DOC_TOR_LLM_PRESET</code> 即可切换。" : "Configure any OpenAI-compatible provider via <code>DOC_TOR_LLM_PRESET</code> in <code>.env</code>."}</p>
      <div class="note-box is-warn"><strong>${zh ? "提示" : "Note"}:</strong> ${zh ? "GitHub Models 已于 2026-07-30 关停，不在预设列表中。" : "GitHub Models shut down on 2026-07-30 and is excluded."}</div>
      <h2 id="llm-presets">LLM / Embedding</h2>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>Preset</th><th>Base URL</th><th>LLM</th><th>Embedding</th><th>${zh ? "备注" : "Notes"}</th></tr></thead>
        <tbody>${llmList
          .map(
            (p) => `<tr>
              <td><span class="badge">${esc(p.name)}</span></td>
              <td><code>${esc(p.base_url)}</code></td>
              <td><code>${esc(p.default_llm_model)}</code></td>
              <td>${p.default_embedding_model ? `<code>${esc(p.default_embedding_model)}</code>` : `<span class="badge">${zh ? "本地回退" : "Local"}</span>`}</td>
              <td>${esc(p.free_tier_note || "")}</td>
            </tr>`
          )
          .join("")}</tbody>
      </table></div>
      <h2 id="reranker-presets">Reranker</h2>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>Preset</th><th>Base URL</th><th>Model</th></tr></thead>
        <tbody>${Object.entries(rerankMap)
          .map(
            ([k, v]) => `<tr>
              <td><span class="badge">${esc(k)}</span></td>
              <td><code>${esc(v.base_url || "")}</code></td>
              <td><code>${esc(v.default_model || v.model || "")}</code></td>
            </tr>`
          )
          .join("")}</tbody>
      </table></div>
      <h2 id="env-example">${zh ? ".env 配置示例" : ".env Example"}</h2>
      ${codeCardHtml("bash", envSample)}
      `,
      "presets"
    );
    return;
  }

  if (page === "schema" || page === "log") {
    document.title = `${page === "schema" ? (zh ? "治理规范" : "Schema") : zh ? "变更日志" : "Changelog"} · ${zh ? "教程" : "Docs"}`;
    const { page: wikiPage, loadErr } = await fetchWikiPage(page);
    if (!wikiPage) {
      renderDocsShell(`<div class="note-box is-warn">${esc(loadErr?.message || "Not found")}</div>`, page);
      return;
    }
    renderDocsShell(renderMarkdown(wikiPage.body || ""), page);
    return;
  }

  document.title = `${zh ? "快速入门" : "Quickstart"} · ${zh ? "教程" : "Docs"}`;
  const setupTabs = [
    ["text", zh ? "文本 / Markdown" : "Markdown"],
    ["file", zh ? "文件上传" : "Files"],
    ["url", zh ? "网页 URL" : "URL"],
    ["cli", "CLI"],
    ["api", "REST / SSE"],
  ];
  renderDocsShell(
    `
    <h1 id="page-title">${zh ? "快速入门" : "Quickstart"}</h1>
    <p>${zh ? "默认零 API Key 本地运行（SQLite FTS5 + NumPy 向量 + 启发式抽取）。" : "Runs locally offline with zero API keys by default."}</p>
    <div class="note-box">${zh ? "存储目录默认为 <code>.doc-tor/</code>，版本化 Wiki 位于 <code>docs/</code>。切换到云端模型后如维度变化，请在「状态」页执行重建向量索引。" : "Local data is stored in <code>.doc-tor/</code> and governed Wiki in <code>docs/</code>. Run Reindex in Status after changing embedding dimensions."}</div>
    <h2 id="setup">${zh ? "常用操作" : "Common Tasks"}</h2>
    <div class="docs-tabs-inline" role="tablist">
      ${setupTabs
        .map(
          ([id, label]) =>
            `<button type="button" role="tab" class="seg-btn" data-docs-tab="${id}" aria-selected="${state.docsSetupTab === id}">${label}</button>`
        )
        .join("")}
    </div>
    <div id="docs-setup-panel" role="tabpanel">${getDocsSetupContent(state.docsSetupTab, zh)}</div>
    <h2 id="capabilities">${zh ? "核心模块" : "Modules"}</h2>
    <div class="table-wrap"><table class="data-table">
      <thead><tr><th>${zh ? "模块" : "Module"}</th><th>${zh ? "默认实现" : "Default"}</th><th>${zh ? "可选扩展" : "Optional"}</th></tr></thead>
      <tbody>
        <tr><td><strong>${zh ? "格式转换" : "Ingestion"}</strong></td><td>MD / TXT / HTML / JSON / CSV</td><td>MarkItDown (PDF/Office)、Jina Reader (URL)</td></tr>
        <tr><td><strong>${zh ? "检索存储" : "Storage"}</strong></td><td>SQLite FTS5 (中文 bigram) + NumPy</td><td>LanceDB、HTTP Reranker</td></tr>
        <tr><td><strong>${zh ? "关系图谱" : "Ontology"}</strong></td><td>SQLite + NetworkX 缓存图</td><td>OpenAI 兼容分批抽取与别名消歧</td></tr>
        <tr><td><strong>${zh ? "笔记发布" : "LLM Wiki"}</strong></td><td><code>docs/</code> Markdown + 21 Lint 规则</td><td>Quartz v4.5.2 GitHub Pages</td></tr>
      </tbody>
    </table></div>
    `,
    "getting-started"
  );

  document.querySelectorAll("[data-docs-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.docsSetupTab = btn.dataset.docsTab;
      renderDocs();
    });
  });
}

/* =====================================================================
   Router & Command Palette
   ===================================================================== */
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "").trim();
  if (!raw || raw === "ask" || raw === "retrieval") {
    state.route = "ask";
    state.wikiSlug = null;
  } else if (raw === "documents") {
    state.route = "documents";
    state.wikiSlug = null;
  } else if (raw === "ontology") {
    state.route = "ontology";
    state.wikiSlug = null;
  } else if (raw === "doctor") {
    state.route = "doctor";
    state.wikiSlug = null;
  } else if (raw === "wiki") {
    state.route = "wiki";
    state.wikiSlug = null;
  } else if (raw.startsWith("wiki/")) {
    state.route = "wiki";
    state.wikiSlug = decodeURI(raw.slice(5));
  } else if (raw === "docs" || raw === "getting-started") {
    state.route = "docs";
    state.docsPage = "getting-started";
    state.wikiSlug = null;
  } else if (raw === "presets") {
    state.route = "docs";
    state.docsPage = "presets";
    state.wikiSlug = null;
  } else if (raw.startsWith("docs/")) {
    const sub = raw.slice(5);
    state.route = "docs";
    state.docsPage = ["getting-started", "presets", "schema", "log"].includes(sub) ? sub : "getting-started";
    state.wikiSlug = null;
  } else {
    state.route = "ask";
    state.wikiSlug = null;
  }
}

function renderCurrentRoute() {
  if (state.tocObserver) {
    state.tocObserver.disconnect();
    state.tocObserver = null;
  }
  renderSidebar();
  if (state.route === "documents") renderDocuments();
  else if (state.route === "wiki") renderWiki();
  else if (state.route === "ontology") renderOntology();
  else if (state.route === "doctor") renderDoctor(false, false);
  else if (state.route === "docs") renderDocs();
  else renderAsk();
  closeMobileDrawer();
}

function openRawDialog(content, title) {
  document.getElementById("raw-dialog-title").textContent = title || t("raw_md_title");
  document.getElementById("raw-dialog-code").textContent = content || "";
  document.getElementById("raw-dialog")?.showModal();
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

function renderCmdResults(query) {
  const body = document.getElementById("cmd-search-results");
  if (!body) return;
  const zh = isZh();
  const q = query.trim().toLowerCase();

  const navItems = [
    { href: "#/ask", title: zh ? "问答与检索" : "Ask & Search", sub: zh ? "主界面" : "Home" },
    { href: "#/documents", title: zh ? "文档" : "Documents", sub: `${state.documents.length}` },
    { href: "#/wiki", title: zh ? "笔记" : "Notes", sub: `${state.wikiPages.length}` },
    { href: "#/ontology", title: zh ? "关系" : "Graph", sub: `${state.entities.length}` },
    { href: "#/doctor", title: zh ? "状态与重索引" : "Status & Reindex", sub: "doctor" },
    { href: "#/docs/getting-started", title: zh ? "教程 · 快速入门" : "Docs · Quickstart", sub: "docs" },
    { href: "#/docs/presets", title: zh ? "教程 · 模型预设" : "Docs · Model Presets", sub: "docs" },
  ];

  const docItems = state.documents.map((d) => ({
    docId: d.id,
    title: d.title,
    sub: d.format,
  }));

  const wikiItems = state.wikiPages.map((p) => ({
    href: `#/wiki/${encodeURI(p.slug)}`,
    title: p.title,
    sub: p.slug,
  }));

  const match = (item) =>
    !q ||
    item.title.toLowerCase().includes(q) ||
    String(item.sub || "").toLowerCase().includes(q);

  const navHits = navItems.filter(match);
  const docHits = docItems.filter(match).slice(0, 6);
  const wikiHits = wikiItems.filter(match).slice(0, 6);

  let html = "";
  if (q) {
    html += `<button type="button" class="cmd-item" id="cmd-ask-now"><span>${zh ? `提问：「${esc(query.trim())}」` : `Ask: "${esc(query.trim())}"`}</span><span class="cmd-item-sub">↵</span></button>`;
  }
  if (navHits.length) {
    html += `<div class="cmd-group-label">${zh ? "导航" : "Navigate"}</div>`;
    html += navHits
      .map((i) => `<a href="${i.href}" class="cmd-item"><span>${esc(i.title)}</span><span class="cmd-item-sub">${esc(i.sub)}</span></a>`)
      .join("");
  }
  if (docHits.length) {
    html += `<div class="cmd-group-label">${zh ? "文档" : "Documents"}</div>`;
    html += docHits
      .map((i) => `<button type="button" class="cmd-item" data-cmd-doc="${esc(i.docId)}"><span>${esc(i.title)}</span><span class="cmd-item-sub">${esc(i.sub)}</span></button>`)
      .join("");
  }
  if (wikiHits.length) {
    html += `<div class="cmd-group-label">${zh ? "笔记" : "Notes"}</div>`;
    html += wikiHits
      .map((i) => `<a href="${i.href}" class="cmd-item"><span>${esc(i.title)}</span><span class="cmd-item-sub">${esc(i.sub)}</span></a>`)
      .join("");
  }
  body.innerHTML = html || `<div class="cmd-group-label">${zh ? "无匹配结果" : "No matches"}</div>`;

  body.querySelectorAll("a.cmd-item").forEach((a) => {
    a.addEventListener("click", () => document.getElementById("search-dialog")?.close());
  });
  body.querySelectorAll("[data-cmd-doc]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("search-dialog")?.close();
      const doc = state.documents.find((d) => d.id === btn.dataset.cmdDoc);
      if (doc) openRawDialog(doc.markdown || "", doc.title);
    });
  });
  document.getElementById("cmd-ask-now")?.addEventListener("click", () => {
    document.getElementById("search-dialog")?.close();
    state.askMode = "rag";
    state.lastQuery = query.trim();
    location.hash = "#/ask";
    renderAsk();
    document.getElementById("ask-form")?.requestSubmit();
  });
}

function closeMobileDrawer() {
  document.getElementById("sidebar")?.classList.remove("is-open");
  const bd = document.getElementById("sidebar-backdrop");
  if (bd) bd.hidden = true;
  document.getElementById("mobile-menu-btn")?.setAttribute("aria-expanded", "false");
}

function installClosedByFallback() {
  document.querySelectorAll("dialog").forEach((dlg) => {
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg) dlg.close();
    });
  });
}

async function init() {
  installClosedByFallback();
  applyTheme(state.themePref);
  document.documentElement.lang = state.lang;
  const langBtn = document.getElementById("lang-toggle-btn");
  if (langBtn) langBtn.textContent = isZh() ? "中" : "EN";
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });

  parseHash();
  renderCurrentRoute();
  await refreshOverviewData();
  renderSidebar();
  if (state.route !== "ask" || !state.ragStreaming) {
    renderCurrentRoute();
  }

  window.addEventListener("hashchange", () => {
    parseHash();
    renderCurrentRoute();
  });

  document.getElementById("search-trigger")?.addEventListener("click", openSearchDialog);
  document.getElementById("quick-ingest-btn")?.addEventListener("click", openIngestDialog);
  document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
    const isDark = document.documentElement.dataset.theme === "dark";
    applyTheme(isDark ? "light" : "dark");
  });
  document.getElementById("lang-toggle-btn")?.addEventListener("click", () => {
    applyLang(isZh() ? "en" : "zh-CN");
  });
  document.getElementById("raw-dialog-copy")?.addEventListener("click", () => {
    copyText(document.getElementById("raw-dialog-code")?.textContent || "");
  });
  document.getElementById("cmd-search-input")?.addEventListener("input", (e) => {
    renderCmdResults(e.target.value);
  });
  document.getElementById("cmd-search-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.value.trim()) {
      e.preventDefault();
      document.getElementById("cmd-ask-now")?.click();
    }
  });

  document.getElementById("mobile-menu-btn")?.addEventListener("click", () => {
    const sb = document.getElementById("sidebar");
    const bd = document.getElementById("sidebar-backdrop");
    const open = sb.classList.toggle("is-open");
    if (bd) bd.hidden = !open;
    document.getElementById("mobile-menu-btn").setAttribute("aria-expanded", String(open));
  });
  document.getElementById("sidebar-backdrop")?.addEventListener("click", closeMobileDrawer);

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openSearchDialog();
    }
  });
}

init();
