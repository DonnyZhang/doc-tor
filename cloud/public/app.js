import { initializeApp } from "https://www.gstatic.com/firebasejs/11.6.1/firebase-app.js";
import {
  getAuth,
  GoogleAuthProvider,
  onAuthStateChanged,
  signInWithPopup,
  signOut,
} from "https://www.gstatic.com/firebasejs/11.6.1/firebase-auth.js";
import {
  addDoc,
  collection,
  deleteDoc,
  doc,
  getFirestore,
  onSnapshot,
  query,
  serverTimestamp,
  setDoc,
  Timestamp,
  updateDoc,
  where,
} from "https://www.gstatic.com/firebasejs/11.6.1/firebase-firestore.js";

/* =====================================================================
   Localhost Guard (Firebase Auth authorizes localhost, not 127.0.0.1)
   ===================================================================== */
const standaloneUrl = new URL(window.location.href);
if (standaloneUrl.hostname === "127.0.0.1") {
  standaloneUrl.hostname = "localhost";
  window.location.replace(standaloneUrl.toString());
}

/* =====================================================================
   Firebase Initialization (from /firebase-config.json)
   ===================================================================== */
const cfgResp = await fetch("/firebase-config.json", { cache: "no-cache" });
const firebaseConfig = await cfgResp.json();
const fbApp = initializeApp(firebaseConfig);
const auth = getAuth(fbApp);
const db = getFirestore(fbApp, firebaseConfig.firestoreDatabaseId);
const googleProvider = new GoogleAuthProvider();

const OperationType = {
  CREATE: "create",
  UPDATE: "update",
  DELETE: "delete",
  LIST: "list",
  GET: "get",
  WRITE: "write",
};

function handleFirestoreError(error, operationType, path) {
  const u = auth.currentUser;
  const errInfo = {
    error: error instanceof Error ? error.message : String(error),
    operationType,
    path,
    authInfo: {
      userId: u?.uid,
      email: u?.email,
      emailVerified: u?.emailVerified,
      isAnonymous: u?.isAnonymous,
      tenantId: u?.tenantId,
      providerInfo: (u?.providerData || []).map((p) => ({
        providerId: p.providerId,
        email: p.email,
      })),
    },
  };
  console.error("Firestore Error:", JSON.stringify(errInfo));
  toast(isZh() ? "Firestore 操作失败，请检查登录或权限" : "Firestore error; check sign-in or rules");
  return new Error(JSON.stringify(errInfo));
}

/* =====================================================================
   State & Helpers
   ===================================================================== */
const state = {
  lang: localStorage.getItem("doc-tor-lang") === "en" ? "en" : "zh-CN",
  theme: localStorage.getItem("doc-tor-theme") === "dark" ? "dark" : "light",
  user: null,
  authReady: false,
  authError: "",
  route: parseHash(),
  documents: [],
  entities: [],
  links: [],
  wikiPages: [],
  conversations: [],
  processingRuns: [],
  docTab: "list",
  ontTab: "graph",
  selectedEntityId: null,
  activeConvId: null,
  lastAsk: null,
  askText: "",
  askSaveNote: false,
  asking: false,
  unsubs: [],
  geminiKey: localStorage.getItem("doc-tor-gemini-key") || "",
  geminiModel: localStorage.getItem("doc-tor-gemini-model") || "gemini-3.5-flash-lite",
};

const isZh = () => state.lang === "zh-CN";

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function toast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = String(msg || "");
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => {
    el.hidden = true;
  }, 2600);
}

function parseHash() {
  const raw = (location.hash || "#/ask").replace(/^#\/?/, "");
  const [section, ...rest] = raw.split("/").filter(Boolean);
  return { section: section || "ask", param: rest.join("/") };
}

function navTo(path) {
  location.hash = path.startsWith("#") ? path : `#${path}`;
}

async function sha256Hex(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function slugify(text) {
  const base = String(text || "")
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "");
  return (base || "note").slice(0, 120);
}

function fmtTime(ts) {
  if (!ts) return "-";
  const d = typeof ts.toDate === "function" ? ts.toDate() : new Date(ts);
  if (Number.isNaN(d.getTime())) return "-";
  return d.toISOString().slice(0, 16).replace("T", " ");
}

function applyTheme(next) {
  state.theme = next === "dark" ? "dark" : "light";
  localStorage.setItem("doc-tor-theme", state.theme);
  document.documentElement.dataset.theme = state.theme;
}

function applyLang(next) {
  state.lang = next === "en" ? "en" : "zh-CN";
  localStorage.setItem("doc-tor-lang", state.lang);
  document.documentElement.lang = state.lang;
  const langBtn = document.getElementById("lang-toggle-btn");
  if (langBtn) langBtn.textContent = isZh() ? "中" : "EN";
  const addLbl = document.getElementById("topbar-add-label");
  if (addLbl) addLbl.textContent = isZh() ? "添加" : "Add";
  const searchLbl = document.getElementById("search-trigger-label");
  if (searchLbl) searchLbl.textContent = isZh() ? "搜索文档、笔记..." : "Search docs, notes...";
  renderAuthSlot();
  renderSidebar();
  renderMobileNav();
  renderRoute();
}

function openDialog(title, bodyHtml, onMount) {
  const dlg = document.getElementById("form-dialog");
  const tEl = document.getElementById("form-dialog-title");
  const bEl = document.getElementById("form-dialog-body");
  if (!dlg || !tEl || !bEl) return;
  tEl.textContent = title;
  bEl.innerHTML = bodyHtml;
  if (typeof onMount === "function") onMount(dlg, bEl);
  if (!dlg.open) dlg.showModal();
}

function closeDialog() {
  const dlg = document.getElementById("form-dialog");
  if (dlg?.open) dlg.close();
}

/* =====================================================================
   CJK / English Tokenization, Chunking, Retrieval & Extraction
   ===================================================================== */
function tokenize(text) {
  const s = String(text || "").toLowerCase();
  const tokens = [];
  for (const m of s.matchAll(/[a-z0-9][a-z0-9._-]{1,}/g)) {
    tokens.push(m[0]);
  }
  for (const m of s.matchAll(/[\u4e00-\u9fff]+/g)) {
    const run = m[0];
    for (let i = 0; i < run.length; i++) {
      tokens.push(run[i]);
      if (i + 1 < run.length) tokens.push(run.slice(i, i + 2));
    }
  }
  return tokens;
}

function chunkMarkdown(content, maxChars = 700, overlap = 100) {
  const text = String(content || "").trim();
  if (!text) return [];
  const sections = [];
  let currentHeading = "";
  let buf = [];
  for (const line of text.split(/\r?\n/)) {
    const h = line.match(/^#{1,3}\s+(.+)$/);
    if (h) {
      if (buf.length) sections.push({ heading: currentHeading, text: buf.join("\n").trim() });
      currentHeading = h[1].trim();
      buf = [line];
    } else {
      buf.push(line);
    }
  }
  if (buf.length) sections.push({ heading: currentHeading, text: buf.join("\n").trim() });

  const chunks = [];
  for (const sec of sections) {
    if (!sec.text) continue;
    if (sec.text.length <= maxChars) {
      chunks.push({ heading: sec.heading, content: sec.text });
    } else {
      let start = 0;
      while (start < sec.text.length) {
        chunks.push({ heading: sec.heading, content: sec.text.slice(start, start + maxChars) });
        if (start + maxChars >= sec.text.length) break;
        start += Math.max(100, maxChars - overlap);
      }
    }
  }
  return chunks.slice(0, 500);
}

function scoreChunk(queryTokens, qLower, chunkText, docTitle) {
  if (!queryTokens.length) return 0;
  const hay = `${docTitle}\n${chunkText}`.toLowerCase();
  const hayTokens = new Set(tokenize(hay));
  let matched = 0;
  for (const t of queryTokens) {
    if (hayTokens.has(t)) matched += t.length >= 2 ? 2 : 0.7;
  }
  const norm = queryTokens.reduce((a, t) => a + (t.length >= 2 ? 2 : 0.7), 0) || 1;
  let score = matched / norm;
  if (qLower.length >= 2 && hay.includes(qLower)) score += 0.35;
  return Math.min(1, score);
}

function retrieveHits(question, topK = 5) {
  const qLower = String(question || "").trim().toLowerCase();
  const qTokens = [...new Set(tokenize(qLower))];
  const hits = [];
  for (const d of state.documents) {
    const chunks = chunkMarkdown(d.content);
    chunks.forEach((ch, idx) => {
      const score = scoreChunk(qTokens, qLower, ch.content, d.title);
      if (score >= 0.14) {
        hits.push({
          docId: d.id,
          docTitle: d.title,
          chunkId: `${d.id}:chunk:${idx}`,
          heading: ch.heading,
          content: ch.content,
          excerpt: ch.content.replace(/\s+/g, " ").slice(0, 220),
          score,
        });
      }
    });
  }
  hits.sort((a, b) => b.score - a.score);
  return hits.slice(0, topK);
}

function extractEntitiesHeuristic(title, content, tags = []) {
  const ents = [];
  const seen = new Set();
  const add = (name, entityType, summary = "") => {
    const clean = String(name || "").trim().slice(0, 160);
    if (clean.length < 2) return;
    const key = `${entityType}:${clean.toLowerCase()}`;
    if (seen.has(key)) return;
    seen.add(key);
    ents.push({ name: clean, entityType, aliases: [], summary: summary.slice(0, 2000), properties: {} });
  };
  add(title, "Document", isZh() ? `文档：${title}` : `Document: ${title}`);
  for (const tag of tags.slice(0, 10)) add(tag, "Concept", "Frontmatter tag");
  for (const m of String(content || "").matchAll(/\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]/g)) {
    add(m[1], "Concept", "Referenced wikilink");
  }
  const authorM = String(content || "").match(/(?:作者|Author)[：:]\s*([^\n，,(（]+)/i);
  if (authorM) add(authorM[1].trim(), "Person", isZh() ? `《${title}》作者` : `Author of ${title}`);
  return ents.slice(0, 25);
}

async function callGeminiAnswer(question, hits) {
  const key = state.geminiKey.trim();
  if (!key) return null;
  const sources = hits
    .map((h, i) => `[${i + 1}] ${h.docTitle}${h.heading ? ` (${h.heading})` : ""}\n${h.content}`)
    .join("\n\n");
  const systemPrompt = isZh()
    ? "你是 doc-tor，一个严谨的知识库助手。仅依据提供的编号来源简洁回答，并用 [1]、[2] 在句内标注引用。若来源不足请如实说明。"
    : "You are doc-tor, a grounded knowledge base assistant. Answer concisely using only numbered sources and cite inline as [1], [2].";
  const url = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(state.geminiModel)}:generateContent?key=${encodeURIComponent(key)}`;
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      systemInstruction: { parts: [{ text: systemPrompt }] },
      contents: [{ role: "user", parts: [{ text: `Sources:\n${sources}\n\nQuestion: ${question}` }] }],
      generationConfig: { temperature: 0.1 },
    }),
  });
  if (!resp.ok) throw new Error(`Gemini HTTP ${resp.status}`);
  const data = await resp.json();
  const text = data?.candidates?.[0]?.content?.parts?.map((p) => p.text || "").join("").trim();
  return text || null;
}

function buildExtractiveAnswer(question, hits) {
  if (!hits.length) {
    return isZh()
      ? "在当前知识库中未检索到足够的相关依据来回答该问题。"
      : "I could not find enough relevant evidence in the knowledge base to answer this question.";
  }
  const lines = hits.slice(0, 3).map((h, i) => {
    const clean = h.content.replace(/^#+\s+/gm, "").replace(/\s+/g, " ").trim().slice(0, 180);
    return `[${i + 1}] ${clean}${clean.length >= 180 ? "…" : ""}`;
  });
  const suffix = state.geminiKey
    ? ""
    : isZh()
      ? "\n\n（当前为免费本地检索摘录模式；可在「状态」页填入自己的 Gemini API Key 启用 LLM 综合回答。）"
      : "\n\n(Extractive local mode; add your own Gemini API key in Status for LLM synthesis.)";
  return lines.join("\n\n") + suffix;
}

function looksLikeAbstention(answer) {
  return /未检索到足够|没有足够.*依据|没有关于.*信息|未提及|could not find enough|not enough relevant evidence/i.test(
    String(answer || "")
  );
}

/* =====================================================================
   Auth & Firestore Subscriptions (Strictly Gated Inside onAuthStateChanged)
   ===================================================================== */
function clearSubscriptions() {
  for (const fn of state.unsubs) {
    try {
      fn();
    } catch {}
  }
  state.unsubs = [];
}

function resetUserData() {
  state.documents = [];
  state.entities = [];
  state.links = [];
  state.wikiPages = [];
  state.conversations = [];
  state.processingRuns = [];
  state.activeConvId = null;
  state.selectedEntityId = null;
  state.lastAsk = null;
}

async function ensureUserProfile(user) {
  const ref = doc(db, "users", user.uid);
  const now = serverTimestamp();
  const payload = {
    uid: user.uid,
    displayName: (user.displayName || "doc-tor user").slice(0, 100),
    photoURL: user.photoURL || "",
    createdAt: now,
    updatedAt: now,
  };
  try {
    await setDoc(ref, payload, { merge: true });
  } catch (err) {
    handleFirestoreError(err, OperationType.WRITE, `users/${user.uid}`);
  }
}

function subscribeUserCollections(uid) {
  clearSubscriptions();
  const specs = [
    ["documents", "documents"],
    ["entities", "entities"],
    ["links", "links"],
    ["wikiPages", "wikiPages"],
    ["conversations", "conversations"],
    ["processingRuns", "processingRuns"],
  ];
  for (const [stateKey, colName] of specs) {
    const q = query(collection(db, colName), where("ownerId", "==", uid));
    const unsub = onSnapshot(
      q,
      (snap) => {
        const rows = snap.docs.map((d) => ({ id: d.id, ...d.data() }));
        rows.sort((a, b) => {
          const ta = a.updatedAt?.toMillis?.() || a.createdAt?.toMillis?.() || 0;
          const tb = b.updatedAt?.toMillis?.() || b.createdAt?.toMillis?.() || 0;
          return tb - ta;
        });
        state[stateKey] = rows;
        renderSidebar();
        renderRoute();
      },
      (err) => handleFirestoreError(err, OperationType.LIST, colName)
    );
    state.unsubs.push(unsub);
  }
}

async function handleSignIn() {
  state.authError = "";
  try {
    await signInWithPopup(auth, googleProvider);
  } catch (err) {
    const code = err?.code || "";
    state.authError = code || (err?.message || "Sign-in failed");
    renderAuthSlot();
    renderRoute();
    toast(
      code === "auth/unauthorized-domain"
        ? isZh()
          ? "域名授权正在生效，请稍等约 60 秒后刷新重试"
          : "Domain authorization propagating; reload in ~60s"
        : isZh()
          ? `登录失败: ${state.authError}`
          : `Sign-in failed: ${state.authError}`
    );
  }
}

async function requireAuth() {
  if (state.user) return state.user;
  await handleSignIn();
  return auth.currentUser;
}

function authFallbackLinkHtml() {
  const inIframe = window.self !== window.top;
  const popupIssue = /popup|unauthorized-domain/.test(state.authError);
  if (!inIframe && !popupIssue) return "";
  return `<a class="btn btn-sm" href="${esc(standaloneUrl.toString())}" target="_blank" rel="noopener noreferrer">${
    isZh() ? "在新标签页打开并登录 ↗" : "Open in Browser to Sign In ↗"
  }</a>`;
}

onAuthStateChanged(auth, async (user) => {
  state.authReady = true;
  state.user = user || null;
  clearSubscriptions();
  if (!user) {
    resetUserData();
    renderAuthSlot();
    renderSidebar();
    renderRoute();
    return;
  }
  await ensureUserProfile(user);
  subscribeUserCollections(user.uid);
  renderAuthSlot();
  renderSidebar();
  renderRoute();
});

/* =====================================================================
   Firestore CRUD Workflows
   ===================================================================== */
async function ingestDocument({ title, content, format = "markdown", tags = [] }) {
  const user = await requireAuth();
  if (!user) return;
  const t0 = performance.now();
  const cleanTitle = String(title || "Untitled").trim().slice(0, 240);
  const cleanBody = String(content || "").slice(0, 120000);
  const cleanTags = [...new Set(tags.map((t) => String(t).trim()).filter(Boolean))].slice(0, 20);
  const hash = await sha256Hex(cleanBody);
  const chunks = chunkMarkdown(cleanBody);
  const now = Timestamp.now();
  const logs = [];

  logs.push({
    stage: "parse",
    level: "info",
    message: `Parsed '${cleanTitle}' [${format}] (${cleanBody.length} chars).`,
  });
  logs.push({
    stage: "chunk",
    level: "info",
    message: `Split into ${chunks.length} chunk(s).`,
  });

  let docRef;
  try {
    docRef = await addDoc(collection(db, "documents"), {
      ownerId: user.uid,
      title: cleanTitle,
      format,
      content: cleanBody,
      contentHash: hash,
      tags: cleanTags,
      chunkCount: chunks.length,
      createdAt: now,
      updatedAt: now,
    });
  } catch (err) {
    handleFirestoreError(err, OperationType.CREATE, "documents");
    return;
  }

  const extracted = extractEntitiesHeuristic(cleanTitle, cleanBody, cleanTags);
  let createdEnts = 0;
  let mergedEnts = 0;
  const docEntityIds = [];
  for (const cand of extracted) {
    const existing = state.entities.find(
      (e) => e.name.toLowerCase() === cand.name.toLowerCase() && e.entityType === cand.entityType
    );
    if (existing) {
      mergedEnts += 1;
      docEntityIds.push(existing.id);
      const nextDocs = [...new Set([...(existing.sourceDocIds || []), docRef.id])].slice(0, 100);
      try {
        await updateDoc(doc(db, "entities", existing.id), {
          sourceDocIds: nextDocs,
          updatedAt: Timestamp.now(),
        });
      } catch (err) {
        handleFirestoreError(err, OperationType.UPDATE, `entities/${existing.id}`);
      }
    } else {
      try {
        const er = await addDoc(collection(db, "entities"), {
          ownerId: user.uid,
          name: cand.name,
          entityType: cand.entityType,
          aliases: cand.aliases,
          summary: cand.summary,
          properties: cand.properties,
          sourceDocIds: [docRef.id],
          createdAt: now,
          updatedAt: now,
        });
        createdEnts += 1;
        docEntityIds.push(er.id);
      } catch (err) {
        handleFirestoreError(err, OperationType.CREATE, "entities");
      }
    }
  }
  logs.push({
    stage: "ontology_extract",
    level: "info",
    message: `Extracted ${extracted.length} entity(ies): ${createdEnts} created, ${mergedEnts} merged.`,
  });

  // Connect Document entity to other extracted entities
  let createdLinks = 0;
  if (docEntityIds.length >= 2) {
    const srcId = docEntityIds[0];
    for (const tgtId of docEntityIds.slice(1, 8)) {
      if (srcId === tgtId) continue;
      try {
        await addDoc(collection(db, "links"), {
          ownerId: user.uid,
          sourceEntityId: srcId,
          relationType: "MENTIONS",
          targetEntityId: tgtId,
          weight: 0.8,
          createdAt: now,
          updatedAt: now,
        });
        createdLinks += 1;
      } catch (err) {
        handleFirestoreError(err, OperationType.CREATE, "links");
      }
    }
  }
  logs.push({
    stage: "ontology_store",
    level: "info",
    message: `Stored ${createdLinks} relation link(s) in Firestore.`,
  });

  // Compile Source Wiki page
  const sourceSlug = `sources/${slugify(cleanTitle)}`;
  try {
    await addDoc(collection(db, "wikiPages"), {
      ownerId: user.uid,
      slug: sourceSlug,
      title: cleanTitle,
      pageType: "source",
      body: `# ${cleanTitle}\n\n- Format: \`${format}\`\n- Hash: \`sha256:${hash.slice(0, 12)}\`\n- Chunks: ${chunks.length}\n\n---\n\n${cleanBody}`,
      revision: 1,
      sourceHash: hash.slice(0, 64),
      createdAt: now,
      updatedAt: now,
    });
    logs.push({
      stage: "wiki_compile",
      level: "info",
      message: `Compiled Wiki note '${sourceSlug}'.`,
    });
  } catch (err) {
    handleFirestoreError(err, OperationType.CREATE, "wikiPages");
  }

  const durationMs = Math.max(0, Math.round(performance.now() - t0));
  logs.push({
    stage: "complete",
    level: "info",
    message: `Finished '${cleanTitle}' in ${durationMs} ms.`,
  });

  try {
    await addDoc(collection(db, "processingRuns"), {
      ownerId: user.uid,
      documentId: docRef.id,
      sourceLabel: cleanTitle,
      status: "completed",
      durationMs,
      summary: `${chunks.length} chunks, ${extracted.length} entities, ${createdLinks} links`,
      logs: logs.slice(0, 50),
      createdAt: now,
    });
  } catch (err) {
    handleFirestoreError(err, OperationType.CREATE, "processingRuns");
  }
  toast(isZh() ? `已导入「${cleanTitle}」并写入处理日志` : `Ingested "${cleanTitle}"`);
}

/* =====================================================================
   Rendering: Header & Sidebar
   ===================================================================== */
const NAV_ICONS = {
  ask: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  documents: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8"/></svg>',
  wiki: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
  ontology: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="7" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M8.3 7.2 15.6 7m-8.4 1.2L10.7 16m6-6.8-3.4 6.7"/></svg>',
  doctor: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
  docs: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.2a2.5 2.5 0 1 1 3.7 2.2c-.8.4-1.2.9-1.2 1.8m0 3.3h.01"/></svg>',
};

function renderAuthSlot() {
  const slot = document.getElementById("auth-slot");
  if (!slot) return;
  if (!state.authReady) {
    slot.innerHTML = "";
    return;
  }
  if (!state.user) {
    slot.innerHTML = `<button type="button" class="btn btn-sm" id="signin-btn">${
      isZh() ? "登录" : "Sign in"
    }</button>`;
    document.getElementById("signin-btn")?.addEventListener("click", handleSignIn);
    return;
  }
  const avatar = state.user.photoURL
    ? `<img src="${esc(state.user.photoURL)}" class="auth-avatar" alt="" referrerpolicy="no-referrer" />`
    : `<span class="auth-avatar" style="display:inline-flex;align-items:center;justify-content:center;font-weight:600;font-size:12px;">${esc((state.user.displayName || "U")[0])}</span>`;
  slot.innerHTML = `<button type="button" class="auth-pill" id="signout-btn" title="${esc(
    isZh() ? "点击退出登录" : "Click to sign out"
  )}" aria-label="${esc(isZh() ? "退出登录" : "Sign out")}">${avatar}<span class="auth-name">${esc((state.user.displayName || "Account").slice(0, 12))}</span></button>`;
  document.getElementById("signout-btn")?.addEventListener("click", () => signOut(auth));
}

function renderSidebar() {
  const el = document.getElementById("sidebar");
  if (!el) return;
  const zh = isZh();
  const s = state.route.section;
  const item = (route, label, count = null) =>
    `<a href="#/${route}" class="nav-item${s === route ? " is-active" : ""}"${
      s === route ? ' aria-current="page"' : ""
    }>${NAV_ICONS[route] || ""}<span class="nav-label">${esc(label)}</span>${
      count !== null ? `<span class="nav-count">${esc(count)}</span>` : ""
    }</a>`;

  el.innerHTML = `
    <nav class="sidebar-nav" aria-label="${zh ? "主导航" : "Primary"}">
      ${item("ask", zh ? "问答" : "Ask")}
      ${item("documents", zh ? "文档" : "Docs", state.documents.length)}
      ${item("wiki", zh ? "笔记" : "Notes", state.wikiPages.length)}
      ${item("ontology", zh ? "关系" : "Graph", state.entities.length)}
      <div class="nav-divider"></div>
      ${item("doctor", zh ? "状态" : "Status")}
      ${item("docs", zh ? "教程" : "Guide")}
    </nav>
    <div class="sidebar-foot">
      <span class="status-dot ${state.user ? "is-ok" : ""}"></span>
      <span>${
        state.user
          ? zh
            ? `${state.documents.length} 篇文档 · 已同步`
            : `${state.documents.length} docs · Synced`
          : zh
            ? "未登录 · 点击登录"
            : "Signed out"
      }</span>
    </div>
  `;
}

function renderMobileNav() {
  const el = document.getElementById("mobile-nav");
  if (!el) return;
  const zh = isZh();
  const s = state.route.section;
  const tabs = [
    ["ask", zh ? "问答" : "Ask"],
    ["documents", zh ? "文档" : "Docs"],
    ["wiki", zh ? "笔记" : "Notes"],
    ["ontology", zh ? "关系" : "Graph"],
    ["doctor", zh ? "状态" : "Status"],
  ];
  el.innerHTML = tabs
    .map(
      ([route, label]) =>
        `<a href="#/${route}" class="mobile-nav-item"${
          s === route || (route === "doctor" && s === "docs") ? ' aria-current="page"' : ""
        }>${NAV_ICONS[route] || ""}<span>${esc(label)}</span></a>`
    )
    .join("");
}

function authBannerHtml() {
  if (state.user) return "";
  const zh = isZh();
  return `
    <div class="auth-banner">
      <div class="auth-banner-text">${
        zh
          ? "使用 Google 登录后，你的文档、知识图谱、笔记与处理日志将自动持久化到 <strong>Firestore (doc-tor-db)</strong>，跨设备同步。"
          : "Sign in with Google to save documents, graph entities, notes, and processing logs securely in <strong>Firestore (doc-tor-db)</strong>."
      }</div>
      <div class="row-actions">
        ${authFallbackLinkHtml()}
        <button type="button" class="btn btn-primary btn-sm" id="banner-signin-btn">${
          zh ? "Google 登录" : "Sign in with Google"
        }</button>
      </div>
    </div>
  `;
}

function bindAuthBanner() {
  document.getElementById("banner-signin-btn")?.addEventListener("click", handleSignIn);
}

/* =====================================================================
   Views
   ===================================================================== */
function renderAsk(inner) {
  const zh = isZh();
  const r = state.lastAsk;
  let resultHtml = "";
  if (r) {
    let badge = "";
    if (r.abstained) badge = `<span class="badge badge-warn">${zh ? "证据不足拒答" : "Abstained"}</span>`;
    else if (r.error) badge = `<span class="badge badge-err">${zh ? "请求失败" : "Error"}</span>`;
    else if (r.grounded) badge = `<span class="badge badge-ok">${zh ? "✓ 已溯源" : "✓ Grounded"}</span>`;

    resultHtml = `
      <div class="answer-section">
        <div class="status-row">${badge}${r.mode ? `<span class="badge">${esc(r.mode)}</span>` : ""}</div>
        <div class="answer-body">${esc(r.answer || "")}</div>
        <div class="sources-panel">
          <div class="section-label">${zh ? `来源 (${r.hits.length})` : `Sources (${r.hits.length})`}</div>
          ${
            r.hits.length
              ? `<div class="list-card">${r.hits
                  .map(
                    (h, i) => `
                  <div class="hit-card">
                    <div class="hit-head">
                      <span class="hit-title">[${i + 1}] ${esc(h.docTitle)}${h.heading ? ` · ${esc(h.heading)}` : ""}</span>
                      <span class="hit-score">${h.score.toFixed(2)}</span>
                    </div>
                    <p class="hit-excerpt">${esc(h.excerpt)}</p>
                  </div>`
                  )
                  .join("")}</div>`
              : `<div class="empty-desc">${zh ? "没有匹配的来源片段。" : "No matching source chunks."}</div>`
          }
        </div>
      </div>`;
  }

  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title">${zh ? "问答" : "Ask"}</h1>
        <p class="page-subtitle">${zh ? "基于 Firestore 文档库的中英文混合检索与引用溯源" : "Hybrid CJK/EN search with grounded citations backed by Firestore"}</p>
      </div>
    </div>
    <form class="ask-box" id="ask-form">
      <textarea class="ask-input" id="ask-textarea" placeholder="${
        zh ? "输入问题，按 Ctrl+Enter 发送..." : "Ask a question about your documents..."
      }">${esc(state.askText)}</textarea>
      <div class="ask-toolbar">
        <label class="check-label">
          <input type="checkbox" id="ask-save-note" ${state.askSaveNote ? "checked" : ""} />
          ${zh ? "存为笔记" : "Save as note"}
        </label>
        <button type="submit" class="btn btn-primary btn-sm" ${state.asking ? "disabled" : ""}>${
          state.asking ? (zh ? "检索中..." : "Working...") : zh ? "发送" : "Ask"
        }</button>
      </div>
    </form>
    ${resultHtml}
  `;
  bindAuthBanner();

  const ta = document.getElementById("ask-textarea");
  ta?.addEventListener("input", () => {
    state.askText = ta.value;
  });
  ta?.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      document.getElementById("ask-form")?.requestSubmit();
    }
  });
  document.getElementById("ask-save-note")?.addEventListener("change", (e) => {
    state.askSaveNote = e.target.checked;
  });
  document.getElementById("ask-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = state.askText.trim();
    if (!q) return;
    if (!state.user) {
      await handleSignIn();
      return;
    }
    state.asking = true;
    renderAsk(inner);
    try {
      const hits = retrieveHits(q, 5);
      let answer = "";
      let mode = state.geminiKey ? `Gemini (${state.geminiModel})` : zh ? "本地混合检索摘录" : "Extractive";
      if (!hits.length) {
        answer = buildExtractiveAnswer(q, hits);
      } else if (state.geminiKey) {
        try {
          answer = (await callGeminiAnswer(q, hits)) || buildExtractiveAnswer(q, hits);
        } catch (err) {
          mode = zh ? "摘录回退" : "Extractive fallback";
          answer = buildExtractiveAnswer(q, hits) + `\n\n(${err.message})`;
        }
      } else {
        answer = buildExtractiveAnswer(q, hits);
      }
      const abstained = !hits.length || looksLikeAbstention(answer);
      state.lastAsk = { question: q, answer, hits, abstained, grounded: !abstained, mode };

      // Persist conversation in Firestore
      const now = Timestamp.now();
      await addDoc(collection(db, "conversations"), {
        ownerId: state.user.uid,
        title: q.slice(0, 120),
        messages: [
          { role: "user", content: q },
          { role: "assistant", content: answer.slice(0, 4000) },
        ],
        createdAt: now,
        updatedAt: now,
      });

      if (state.askSaveNote) {
        const hash = await sha256Hex(answer);
        await addDoc(collection(db, "wikiPages"), {
          ownerId: state.user.uid,
          slug: `notes/${slugify(q)}`,
          title: q.slice(0, 160),
          pageType: "note",
          body: `# ${q}\n\n${answer}\n`,
          revision: 1,
          sourceHash: hash.slice(0, 64),
          createdAt: now,
          updatedAt: now,
        });
        toast(zh ? "已保存为笔记" : "Saved as note");
      }
    } catch (err) {
      handleFirestoreError(err, OperationType.CREATE, "conversations");
      state.lastAsk = { question: q, answer: err.message, hits: [], abstained: false, grounded: false, error: true };
    } finally {
      state.asking = false;
      renderAsk(inner);
    }
  });
}

function renderDocuments(inner) {
  const zh = isZh();
  const content =
    state.docTab === "logs"
      ? state.processingRuns.length
        ? `<div class="list-card">${state.processingRuns
            .map(
              (r) => `
            <div class="list-row" style="flex-direction:column;align-items:stretch;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <div><strong>${esc(r.sourceLabel)}</strong> <span class="badge ${
                  r.status === "completed" ? "badge-ok" : "badge-err"
                }">${esc(r.status)}</span></div>
                <span style="font-size:12px;color:var(--ink-3);">${esc(r.durationMs)} ms · ${esc(fmtTime(r.createdAt))}</span>
              </div>
              <div class="log-list">${(r.logs || [])
                .map(
                  (l) => `<div class="log-entry log-level-${esc(l.level || "info")}"><span class="log-stage">${esc(
                    l.stage
                  )}</span><span>${esc(l.message)}</span></div>`
                )
                .join("")}</div>
            </div>`
            )
            .join("")}</div>`
        : `<div class="empty-state"><div class="empty-title">${zh ? "暂无处理记录" : "No processing runs yet"}</div><div class="empty-desc">${
            zh ? "上传或粘贴文档后，这里会记录解析、分块、本体抽取与 Wiki 编译明细。" : "Upload a document to inspect every processing stage."
          }</div></div>`
      : state.documents.length
        ? `<div class="list-card">${state.documents
            .map(
              (d) => `
            <div class="list-row">
              <div class="list-row-main">
                <div class="list-row-title">${esc(d.title)}</div>
                <div class="list-row-meta">${esc(d.format)} · ${esc(d.chunkCount)} ${
                  zh ? "分块" : "chunks"
                } · ${esc(fmtTime(d.updatedAt))}${
                  d.tags?.length ? ` · ${d.tags.map((t) => `#${esc(t)}`).join(" ")}` : ""
                }</div>
              </div>
              <div class="row-actions">
                <button type="button" class="btn btn-danger btn-sm" data-del-doc="${esc(d.id)}">${
                  zh ? "删除" : "Delete"
                }</button>
              </div>
            </div>`
            )
            .join("")}</div>`
        : `<div class="empty-state"><div class="empty-title">${zh ? "还没有文档" : "No documents yet"}</div><div class="empty-desc">${
            zh ? "点击右上角「+ 添加」上传 Markdown / TXT / CSV / JSON / HTML 或直接粘贴文本。" : "Click '+ Add' to upload or paste a document."
          }</div></div>`;

  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title">${zh ? "文档" : "Documents"}</h1>
        <p class="page-subtitle">${zh ? `共 ${state.documents.length} 篇` : `${state.documents.length} total`}</p>
      </div>
      <div class="page-actions">
        <div class="segmented" role="tablist">
          <button type="button" class="seg-btn" data-doc-tab="list" aria-selected="${state.docTab === "list"}">${zh ? "文档列表" : "List"}</button>
          <button type="button" class="seg-btn" data-doc-tab="logs" aria-selected="${state.docTab === "logs"}">${zh ? "处理日志" : "Logs"}</button>
        </div>
        <button type="button" class="btn btn-primary btn-sm" id="doc-add-btn">+ ${zh ? "添加文档" : "Add"}</button>
      </div>
    </div>
    ${content}
  `;
  bindAuthBanner();
  inner.querySelectorAll("[data-doc-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.docTab = btn.dataset.docTab;
      renderDocuments(inner);
    });
  });
  document.getElementById("doc-add-btn")?.addEventListener("click", openAddDocDialog);
  inner.querySelectorAll("[data-del-doc]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.delDoc;
      try {
        await deleteDoc(doc(db, "documents", id));
        toast(zh ? "已删除文档" : "Document deleted");
      } catch (err) {
        handleFirestoreError(err, OperationType.DELETE, `documents/${id}`);
      }
    });
  });
}

function renderWiki(inner) {
  const zh = isZh();
  if (state.route.param) {
    const page = state.wikiPages.find((p) => p.id === state.route.param);
    if (!page) {
      inner.innerHTML = `<div class="empty-state"><div class="empty-title">${zh ? "未找到笔记" : "Note not found"}</div><a class="btn btn-sm" href="#/wiki">${zh ? "返回列表" : "Back"}</a></div>`;
      return;
    }
    inner.innerHTML = `
      <div class="page-head">
        <div>
          <a href="#/wiki" style="font-size:13px;color:var(--ink-3);text-decoration:none;">← ${zh ? "笔记" : "Notes"}</a>
          <h1 class="page-title">${esc(page.title)}</h1>
          <p class="page-subtitle"><span class="badge">${esc(page.pageType)}</span> · r${esc(page.revision)} · ${esc(fmtTime(page.updatedAt))}</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-danger btn-sm" id="wiki-del-btn">${zh ? "删除" : "Delete"}</button>
          <button type="button" class="btn btn-primary btn-sm" id="wiki-save-btn">${zh ? "保存新版本" : "Save revision"}</button>
        </div>
      </div>
      <textarea class="wiki-editor-area" id="wiki-body-editor">${esc(page.body)}</textarea>
    `;
    document.getElementById("wiki-save-btn")?.addEventListener("click", async () => {
      const body = document.getElementById("wiki-body-editor").value.slice(0, 120000);
      try {
        await updateDoc(doc(db, "wikiPages", page.id), {
          body,
          revision: Math.min(10000, Number(page.revision || 1) + 1),
          sourceHash: (await sha256Hex(body)).slice(0, 64),
          updatedAt: Timestamp.now(),
        });
        toast(zh ? "已保存新版本" : "Saved revision");
      } catch (err) {
        handleFirestoreError(err, OperationType.UPDATE, `wikiPages/${page.id}`);
      }
    });
    document.getElementById("wiki-del-btn")?.addEventListener("click", async () => {
      try {
        await deleteDoc(doc(db, "wikiPages", page.id));
        toast(zh ? "已删除笔记" : "Note deleted");
        navTo("/wiki");
      } catch (err) {
        handleFirestoreError(err, OperationType.DELETE, `wikiPages/${page.id}`);
      }
    });
    return;
  }

  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title">${zh ? "笔记" : "Notes"}</h1>
        <p class="page-subtitle">Firestore · ${state.wikiPages.length} ${zh ? "页" : "pages"}</p>
      </div>
    </div>
    ${
      state.wikiPages.length
        ? `<div class="list-card">${state.wikiPages
            .map(
              (p) => `
            <a href="#/wiki/${esc(p.id)}" class="list-row list-row-link" style="text-decoration:none;color:inherit;">
              <div class="list-row-main">
                <div class="list-row-title">${esc(p.title)}</div>
                <div class="list-row-meta">${esc(p.slug)} · r${esc(p.revision)} · ${esc(fmtTime(p.updatedAt))}</div>
              </div>
              <span class="badge">${esc(p.pageType)}</span>
            </a>`
            )
            .join("")}</div>`
        : `<div class="empty-state"><div class="empty-title">${zh ? "暂无笔记" : "No notes yet"}</div><div class="empty-desc">${
            zh ? "导入文档或问答时勾选「存为笔记」即可自动生成。" : "Ingest a doc or save an answer as a note."
          }</div></div>`
    }
  `;
  bindAuthBanner();
}

function buildGraphSvg(nodes, links, selectedId) {
  const w = 780;
  const h = 360;
  const cx = w / 2;
  const cy = h / 2;
  const rx = 260;
  const ry = 122;
  const pos = new Map();
  nodes.forEach((n, idx) => {
    if (nodes.length === 1) pos.set(n.id, { x: cx, y: cy });
    else {
      const a = (Math.PI * 2 * idx) / nodes.length - Math.PI / 2;
      pos.set(n.id, { x: cx + Math.cos(a) * rx, y: cy + Math.sin(a) * ry });
    }
  });
  const edges = links
    .filter((l) => pos.has(l.sourceEntityId) && pos.has(l.targetEntityId))
    .map((l) => {
      const a = pos.get(l.sourceEntityId);
      const b = pos.get(l.targetEntityId);
      return `<line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" class="graph-edge" />
        <text x="${((a.x + b.x) / 2).toFixed(1)}" y="${((a.y + b.y) / 2 - 4).toFixed(1)}" text-anchor="middle" class="graph-edge-label">${esc(l.relationType)}</text>`;
    })
    .join("");
  const nodeEls = nodes
    .map((n) => {
      const p = pos.get(n.id);
      const label = n.name.length > 14 ? `${n.name.slice(0, 13)}…` : n.name;
      return `<g class="graph-node${n.id === selectedId ? " is-selected" : ""}" data-entity-type="${esc(n.entityType)}" data-node-id="${esc(n.id)}" tabindex="0" role="button">
        <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="10" />
        <text x="${p.x.toFixed(1)}" y="${(p.y + 24).toFixed(1)}" text-anchor="middle">${esc(label)}</text>
      </g>`;
    })
    .join("");
  const typeColors = {
    Person: ["#dbeafe", "#3b82f6"],
    Organization: ["#fef3c7", "#d97706"],
    Technology: ["#dcfce7", "#16a34a"],
    Concept: ["#ede9fe", "#7c3aed"],
    Document: ["#f1f5f9", "#64748b"],
    Event: ["#ffe4e6", "#e11d48"],
  };
  const present = [...new Set(nodes.map((n) => n.entityType).filter(Boolean))].sort();
  const legend = present.length
    ? `<div class="graph-legend">${present
        .map((tp) => {
          const [f, s] = typeColors[tp] || ["var(--surface)", "var(--border-strong)"];
          return `<span class="graph-legend-item"><span class="graph-legend-dot" style="--dot-fill:${f};--dot-stroke:${s};"></span>${esc(tp)}</span>`;
        })
        .join("")}</div>`
    : "";
  return `<div class="graph-wrap"><div class="graph-scroll" role="region" aria-label="${isZh() ? "关系图谱画布" : "Ontology graph canvas"}" tabindex="0"><svg viewBox="0 0 ${w} ${h}" class="graph-svg">${edges}${nodeEls}</svg></div>${legend}</div>`;
}

function renderOntology(inner) {
  const zh = isZh();
  const selected = state.entities.find((e) => e.id === state.selectedEntityId) || null;
  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title">${zh ? "关系" : "Graph"}</h1>
        <p class="page-subtitle">${state.entities.length} ${zh ? "实体" : "entities"} · ${state.links.length} ${zh ? "连边" : "links"}</p>
      </div>
      <div class="page-actions">
        <div class="segmented">
          <button type="button" class="seg-btn" data-ont-tab="graph" aria-selected="${state.ontTab === "graph"}">${zh ? "图谱" : "Graph"}</button>
          <button type="button" class="seg-btn" data-ont-tab="list" aria-selected="${state.ontTab === "list"}">${zh ? "列表" : "List"}</button>
        </div>
        <button type="button" class="btn btn-primary btn-sm" id="ont-add-btn">+ ${zh ? "新建实体" : "New entity"}</button>
      </div>
    </div>
    ${
      state.entities.length
        ? state.ontTab === "graph"
          ? buildGraphSvg(state.entities, state.links, state.selectedEntityId)
          : `<div class="list-card">${state.entities
              .map(
                (e) => `<div class="list-row list-row-link" data-node-id="${esc(e.id)}" role="button" tabindex="0">
                  <div class="list-row-main"><div class="list-row-title">${esc(e.name)}</div><div class="list-row-meta">${esc(e.summary || "-")}</div></div>
                  <span class="badge">${esc(e.entityType)}</span>
                </div>`
              )
              .join("")}</div>`
        : `<div class="empty-state"><div class="empty-title">${zh ? "暂无实体" : "No entities yet"}</div></div>`
    }
    ${
      selected
        ? `<div class="entity-detail">
            <div class="entity-detail-head">
              <div><strong>${esc(selected.name)}</strong> <span class="badge">${esc(selected.entityType)}</span></div>
              <button type="button" class="btn btn-danger btn-sm" id="ont-del-ent">${zh ? "删除" : "Delete"}</button>
            </div>
            <div style="font-size:13px;color:var(--ink-2);">${esc(selected.summary || "-")}</div>
          </div>`
        : ""
    }
  `;
  bindAuthBanner();
  inner.querySelectorAll("[data-ont-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.ontTab = btn.dataset.ontTab;
      renderOntology(inner);
    });
  });
  inner.querySelectorAll("[data-node-id]").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedEntityId = el.dataset.nodeId;
      renderOntology(inner);
    });
  });
  document.getElementById("ont-del-ent")?.addEventListener("click", async () => {
    if (!selected) return;
    try {
      await deleteDoc(doc(db, "entities", selected.id));
      state.selectedEntityId = null;
      toast(zh ? "已删除实体" : "Entity deleted");
    } catch (err) {
      handleFirestoreError(err, OperationType.DELETE, `entities/${selected.id}`);
    }
  });
  document.getElementById("ont-add-btn")?.addEventListener("click", async () => {
    if (!(await requireAuth())) return;
    openDialog(
      zh ? "新建实体" : "New entity",
      `<form class="form-stack" id="new-ent-form">
        <div class="field"><label>${zh ? "名称" : "Name"}</label><input class="input" id="ent-name" required maxlength="160" /></div>
        <div class="field"><label>${zh ? "类型" : "Type"}</label>
          <select class="select" id="ent-type">
            ${["Person", "Organization", "Technology", "Concept", "Document", "Event"]
              .map((tp) => `<option value="${tp}">${tp}</option>`)
              .join("")}
          </select>
        </div>
        <div class="field"><label>${zh ? "摘要" : "Summary"}</label><input class="input" id="ent-sum" maxlength="2000" /></div>
        <div class="form-actions"><button type="submit" class="btn btn-primary btn-sm">${zh ? "保存" : "Save"}</button></div>
      </form>`,
      () => {
        document.getElementById("new-ent-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const name = document.getElementById("ent-name").value.trim();
          const entityType = document.getElementById("ent-type").value;
          const summary = document.getElementById("ent-sum").value.trim();
          const now = Timestamp.now();
          try {
            await addDoc(collection(db, "entities"), {
              ownerId: state.user.uid,
              name,
              entityType,
              aliases: [],
              summary,
              properties: {},
              sourceDocIds: [],
              createdAt: now,
              updatedAt: now,
            });
            closeDialog();
            toast(zh ? "已创建实体" : "Entity created");
          } catch (err) {
            handleFirestoreError(err, OperationType.CREATE, "entities");
          }
        });
      }
    );
  });
}

function renderDoctor(inner) {
  const zh = isZh();
  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title">${zh ? "状态" : "Status"}</h1>
        <p class="page-subtitle">Google Cloud Starter Tier · Cloud Run + Firestore + Firebase Auth</p>
      </div>
    </div>
    <div class="stats-grid">
      <div class="stat-card"><div class="stat-label">${zh ? "文档" : "Docs"}</div><div class="stat-value">${state.documents.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "实体" : "Entities"}</div><div class="stat-value">${state.entities.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "连边" : "Links"}</div><div class="stat-value">${state.links.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "笔记" : "Notes"}</div><div class="stat-value">${state.wikiPages.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "对话" : "Chats"}</div><div class="stat-value">${state.conversations.length}</div></div>
      <div class="stat-card"><div class="stat-label">${zh ? "日志" : "Runs"}</div><div class="stat-value">${state.processingRuns.length}</div></div>
    </div>
    <div class="list-card card-padded">
      <div class="section-label">${zh ? "云端连接信息" : "Cloud Connection"}</div>
      <div class="table-scroll" role="region" aria-label="${zh ? "云端连接信息表" : "Cloud connection details"}" tabindex="0">
        <table class="meta-table"><tbody>
          <tr><td><code>projectId</code></td><td><code>${esc(firebaseConfig.projectId)}</code></td></tr>
          <tr><td><code>firestoreDatabaseId</code></td><td><code>${esc(firebaseConfig.firestoreDatabaseId)}</code></td></tr>
          <tr><td><code>authUser</code></td><td><code>${esc(state.user ? state.user.email || state.user.uid : "signed out")}</code></td></tr>
        </tbody></table>
      </div>
    </div>
    <div class="list-card card-padded">
      <div class="section-label">${zh ? "可选：BYO Gemini API Key（仅存当前浏览器）" : "Optional: BYO Gemini API Key (browser only)"}</div>
      <form class="form-stack" id="gemini-cfg-form" style="margin-top:8px;">
        <div class="form-row">
          <div class="field"><label for="g-key">API Key</label><input class="input" type="password" id="g-key" value="${esc(state.geminiKey)}" placeholder="AIza..." autocomplete="off" /></div>
          <div class="field"><label for="g-model">Model</label><input class="input" id="g-model" value="${esc(state.geminiModel)}" /></div>
        </div>
        <div class="form-actions"><button type="submit" class="btn btn-primary btn-sm">${zh ? "保存" : "Save"}</button></div>
      </form>
    </div>
  `;
  bindAuthBanner();
  document.getElementById("gemini-cfg-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    state.geminiKey = document.getElementById("g-key").value.trim();
    state.geminiModel = document.getElementById("g-model").value.trim() || "gemini-3.5-flash-lite";
    localStorage.setItem("doc-tor-gemini-key", state.geminiKey);
    localStorage.setItem("doc-tor-gemini-model", state.geminiModel);
    toast(zh ? "已保存浏览器端 Gemini 配置" : "Saved Gemini config");
  });
}

function renderDocs(inner) {
  const zh = isZh();
  inner.innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title">${zh ? "教程" : "Guide"}</h1>
        <p class="page-subtitle">${zh ? "doc-tor 云原生 Starter Tier 版快速上手" : "Quickstart for doc-tor Cloud Native (Starter Tier)"}</p>
      </div>
    </div>
    <div class="list-card guide-card">
      <div class="guide-step">
        <span class="guide-num">1</span>
        <p>${
          zh
            ? "点击右上角 <strong>登录</strong>（Google 登录），开启你的私有云端知识库（数据严格隔离，保存在 Google Cloud Firestore <code>doc-tor-db</code>）。"
            : "Click <strong>Sign in</strong> (Google) to open your private Firestore-backed workspace (<code>doc-tor-db</code>)."
        }</p>
      </div>
      <div class="guide-step">
        <span class="guide-num">2</span>
        <p>${
          zh
            ? "在 <strong>文档</strong> 或右上角 <strong>+ 添加</strong> 上传 <code>.md / .txt / .csv / .json / .html</code> 或直接粘贴文本；系统会自动完成分块、实体抽取、关系建边、Wiki 笔记编译与完整处理日志留痕。"
            : "Click <strong>+ Add</strong> to upload or paste documents; doc-tor chunks, extracts entities, links them, compiles Wiki notes, and logs every stage."
        }</p>
      </div>
      <div class="guide-step">
        <span class="guide-num">3</span>
        <p>${
          zh
            ? "在 <strong>问答</strong> 中用中英文提问即可获得带 <code>[1][2]</code> 引用的溯源结果；如需 LLM 综合生成，可在 <strong>状态</strong> 中填入你自己的 Gemini API Key（仅保存在当前浏览器）。"
            : "Ask questions in Chinese or English in <strong>Ask</strong> for cited results; optionally add your own Gemini API key in <strong>Status</strong> for LLM synthesis."
        }</p>
      </div>
    </div>
  `;
}

function openAddDocDialog() {
  const zh = isZh();
  openDialog(
    zh ? "添加文档" : "Add document",
    `<form class="form-stack" id="add-doc-form">
      <div class="field"><label>${zh ? "上传本地文本文件（可选）" : "Upload text file (optional)"}</label><input class="input" type="file" id="doc-file" accept=".md,.txt,.csv,.json,.html" /></div>
      <div class="field"><label>${zh ? "标题" : "Title"}</label><input class="input" id="doc-title" required maxlength="240" /></div>
      <div class="field"><label>${zh ? "标签（逗号分隔）" : "Tags (comma-separated)"}</label><input class="input" id="doc-tags" placeholder="architecture, rag" /></div>
      <div class="field"><label>${zh ? "正文" : "Content"}</label><textarea class="cloud-textarea" id="doc-body" required maxlength="120000" placeholder="# Title..."></textarea></div>
      <div class="form-actions">
        <button type="button" class="btn btn-sm" data-close-dialog="form-dialog">${zh ? "取消" : "Cancel"}</button>
        <button type="submit" class="btn btn-primary btn-sm">${zh ? "导入并建立索引" : "Ingest"}</button>
      </div>
    </form>`,
    () => {
      document.getElementById("doc-file")?.addEventListener("change", async (e) => {
        const f = e.target.files?.[0];
        if (!f) return;
        const text = await f.text();
        document.getElementById("doc-title").value = f.name.replace(/\.[^.]+$/, "");
        document.getElementById("doc-body").value = text.slice(0, 120000);
      });
      document.getElementById("add-doc-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const title = document.getElementById("doc-title").value.trim();
        const body = document.getElementById("doc-body").value;
        const tags = document
          .getElementById("doc-tags")
          .value.split(",")
          .map((t) => t.trim())
          .filter(Boolean);
        closeDialog();
        await ingestDocument({ title, content: body, format: "markdown", tags });
      });
    }
  );
}

function renderRoute() {
  const inner = document.getElementById("page-inner");
  if (!inner) return;
  const s = state.route.section;
  if (s === "documents") renderDocuments(inner);
  else if (s === "wiki") renderWiki(inner);
  else if (s === "ontology") renderOntology(inner);
  else if (s === "doctor") renderDoctor(inner);
  else if (s === "docs") renderDocs(inner);
  else renderAsk(inner);
}

/* =====================================================================
   Global Event Wiring
   ===================================================================== */
window.addEventListener("hashchange", () => {
  state.route = parseHash();
  renderSidebar();
  renderMobileNav();
  renderRoute();
});

document.addEventListener("click", (e) => {
  const closeId = e.target.closest?.("[data-close-dialog]")?.dataset?.closeDialog;
  if (closeId) document.getElementById(closeId)?.close();
});

document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
  applyTheme(state.theme === "dark" ? "light" : "dark");
});
document.getElementById("lang-toggle-btn")?.addEventListener("click", () => {
  applyLang(isZh() ? "en" : "zh-CN");
});
document.getElementById("topbar-add-btn")?.addEventListener("click", openAddDocDialog);
document.getElementById("search-trigger-btn")?.addEventListener("click", () => navTo("/ask"));
document.getElementById("mobile-menu-btn")?.addEventListener("click", () => {
  document.getElementById("sidebar")?.classList.toggle("is-open");
});

applyTheme(state.theme);
applyLang(state.lang);
