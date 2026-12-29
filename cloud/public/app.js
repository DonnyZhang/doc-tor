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
  getDoc,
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
  const code = error?.code || "";
  const errInfo = {
    error: error instanceof Error ? error.message : String(error),
    code,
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
  const detail = code ? ` (${code})` : "";
  toast(isZh() ? `Firestore 操作失败${detail}` : `Firestore error${detail}`);
  return new Error(JSON.stringify(errInfo));
}

/* =====================================================================
   State & Helpers
   ===================================================================== */
const state = {
  lang: localStorage.getItem("doc-tor-lang") === "en" ? "en" : "zh-CN",
  theme: localStorage.getItem("doc-tor-theme") === "dark" ? "dark" : "light",
  user: null,
  profile: null,
  authReady: false,
  authBusy: false,
  authError: "",
  accountEditingName: false,
  savingProfile: false,
  signingOut: false,
  route: parseHash(),
  documents: [],
  entities: [],
  links: [],
  wikiPages: [],
  conversations: [],
  processingRuns: [],
  docTab: "list",
  ontTab: "graph",
  wikiMode: "preview",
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

const effectiveDisplayName = () =>
  String(state.profile?.displayName || state.user?.displayName || state.user?.email?.split("@")[0] || "doc-tor user").trim();

const effectiveFirstName = () => {
  const name = effectiveDisplayName();
  return name.split(/\s+/)[0] || name;
};

const effectivePhotoUrl = () => state.profile?.photoURL || state.user?.photoURL || "";

function avatarInnerHtml(cls = "m3-avatar-sm") {
  const photo = effectivePhotoUrl();
  const initial = (effectiveDisplayName()[0] || "U").toUpperCase();
  if (photo) {
    return `<img src="${esc(photo)}" class="${cls}" alt="" referrerpolicy="no-referrer" />`;
  }
  return `<span class="${cls}" aria-hidden="true">${esc(initial)}</span>`;
}

const isZh = () => state.lang === "zh-CN";
const isTouch = () => window.matchMedia?.("(pointer: coarse)")?.matches;

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function renderSafeMarkdown(raw) {
  const lines = String(raw || "").split(/\r?\n/);
  const out = [];
  let inCode = false;
  let inList = false;
  const closeList = () => {
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
  };
  const inline = (s) =>
    esc(s)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');

  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      closeList();
      if (!inCode) {
        out.push("<pre><code>");
        inCode = true;
      } else {
        out.push("</code></pre>");
        inCode = false;
      }
      continue;
    }
    if (inCode) {
      out.push(esc(line) + "\n");
      continue;
    }
    if (/^---+$/.test(line.trim())) {
      closeList();
      out.push("<hr />");
      continue;
    }
    const h = line.match(/^(#{1,3})\s+(.+)$/);
    if (h) {
      closeList();
      const lvl = h[1].length;
      out.push(`<h${lvl}>${inline(h[2])}</h${lvl}>`);
      continue;
    }
    const bq = line.match(/^>\s?(.*)$/);
    if (bq) {
      closeList();
      out.push(`<blockquote>${inline(bq[1])}</blockquote>`);
      continue;
    }
    const li = line.match(/^[-*]\s+(.+)$/);
    if (li) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      out.push(`<li>${inline(li[1])}</li>`);
      continue;
    }
    if (!line.trim()) {
      closeList();
      continue;
    }
    closeList();
    out.push(`<p>${inline(line)}</p>`);
  }
  closeList();
  if (inCode) out.push("</code></pre>");
  return out.join("");
}

function formatAnswerWithCitations(text, hitCount) {
  return esc(text || "").replace(/\[(\d+)\]/g, (m, numStr) => {
    const n = Number(numStr);
    if (n >= 1 && n <= hitCount) {
      return `<button type="button" class="cite-pill" data-jump-hit="${n - 1}" aria-label="${
        isZh() ? `查看来源 ${n}` : `Jump to source ${n}`
      }">${n}</button>`;
    }
    return m;
  });
}

function toast(msg, severity = "info") {
  const host = document.getElementById("toast-host");
  if (!host) return;
  const text = String(msg || "");
  if (!text) return;

  const item = document.createElement("div");
  item.className = `f-toast-item is-${severity}`;
  item.setAttribute("role", "status");
  item.innerHTML = `<span>${esc(text)}</span><button type="button" class="f-toast-close" aria-label="关闭通知">×</button>`;

  const remove = () => {
    item.remove();
  };
  let timer = setTimeout(remove, severity === "error" ? 5500 : 3200);
  item.addEventListener("mouseenter", () => clearTimeout(timer));
  item.addEventListener("mouseleave", () => {
    timer = setTimeout(remove, 2400);
  });
  item.querySelector(".f-toast-close")?.addEventListener("click", () => {
    clearTimeout(timer);
    remove();
  });

  while (host.children.length >= 4) {
    host.firstElementChild?.remove();
  }
  host.appendChild(item);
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

let supportsDisplayTransition;
function canTransitionDisplay() {
  if (supportsDisplayTransition !== undefined) return supportsDisplayTransition;
  if (!window.CSS?.supports?.("transition-behavior", "allow-discrete") || !document.body) {
    return false;
  }
  const probe = document.createElement("div");
  probe.style.cssText = "transition: display 1s allow-discrete !important; display: block;";
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = "none";
  supportsDisplayTransition = getComputedStyle(probe).display === "block";
  probe.remove();
  return supportsDisplayTransition;
}

function supportsTopLayerExit() {
  return Boolean(window.CSS?.supports?.("overlay", "auto") && canTransitionDisplay());
}

async function closeTopLayer(element) {
  if (!element?.open) return;
  if (!supportsTopLayerExit()) {
    element.setAttribute("data-closing", "");
    const animations = element.getAnimations({ subtree: true });
    if (animations.length > 0) {
      await Promise.race([
        Promise.allSettled(animations.map((a) => a.finished)),
        new Promise((r) => setTimeout(r, 600)),
      ]);
    }
    if (!element.hasAttribute("data-closing")) return;
    element.removeAttribute("data-closing");
  }
  element.close();
}

function openDialog(title, bodyHtml, onMount) {
  const dlg = document.getElementById("form-dialog");
  const tEl = document.getElementById("form-dialog-title");
  const bEl = document.getElementById("form-dialog-body");
  if (!dlg || !tEl || !bEl) return;
  dlg.removeAttribute("data-closing");
  tEl.textContent = title;
  bEl.innerHTML = bodyHtml;
  if (typeof onMount === "function") onMount(dlg, bEl);
  if (!dlg.open) dlg.showModal();
}

function closeDialog() {
  const dlg = document.getElementById("form-dialog");
  if (dlg?.open) closeTopLayer(dlg);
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
  state.profile = null;
  state.accountEditingName = false;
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
  const authName = String(user.displayName || "").trim().slice(0, 100) || "doc-tor user";
  const photoURL = user.photoURL || "";
  try {
    const snap = await getDoc(ref);
    if (snap.exists()) {
      const existing = snap.data() || {};
      state.profile = { ...existing };
      const keptName = String(existing.displayName || "").trim().slice(0, 100) || authName;
      await updateDoc(ref, {
        displayName: keptName,
        photoURL,
        updatedAt: serverTimestamp(),
      });
      state.profile.displayName = keptName;
      state.profile.photoURL = photoURL;
    } else {
      const now = serverTimestamp();
      await setDoc(ref, {
        uid: user.uid,
        displayName: authName,
        photoURL,
        createdAt: now,
        updatedAt: now,
      });
      state.profile = { uid: user.uid, displayName: authName, photoURL };
    }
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

function authErrorCopy(code) {
  const zh = isZh();
  if (code === "auth/popup-closed-by-user" || code === "auth/cancelled-popup-request") {
    return {
      title: zh ? "已取消登录" : "Sign-in canceled",
      desc: zh ? "你关闭了 Google 登录窗口，点击下方按钮可重新打开。" : "The Google sign-in window was closed. Try again whenever you are ready.",
    };
  }
  if (code === "auth/popup-blocked") {
    return {
      title: zh ? "登录窗口被拦截" : "Popup blocked by browser",
      desc: zh ? "请允许当前站点弹出窗口，或在新标签页打开后继续登录。" : "Allow popups for this site, or open in a new tab to sign in.",
    };
  }
  if (code === "auth/unauthorized-domain") {
    return {
      title: zh ? "域名授权同步中" : "Domain authorization pending",
      desc: zh ? "当前访问域名的登录授权正在生效，请稍等约 60 秒后刷新重试。" : "This domain's sign-in authorization is propagating. Reload in ~60 seconds.",
    };
  }
  if (code === "auth/network-request-failed") {
    return {
      title: zh ? "网络连接不稳定" : "Network request failed",
      desc: zh ? "暂时无法连接到 Google 登录服务，请检查网络后重试。" : "Could not reach Google Sign-In. Check your connection and retry.",
    };
  }
  return {
    title: zh ? "无法完成登录" : "Couldn't sign in",
    desc: code ? (zh ? `错误代码：${code}` : `Error code: ${code}`) : zh ? "请稍后重试。" : "Please try again shortly.",
  };
}

let pendingAuthResolvers = [];

async function executeGoogleSignIn() {
  if (state.authBusy) return;
  state.authBusy = true;
  state.authError = "";
  renderSignInDialogBody();
  try {
    await signInWithPopup(auth, googleProvider);
  } catch (err) {
    state.authError = err?.code || err?.message || "sign-in-failed";
    state.authBusy = false;
    renderSignInDialogBody();
    renderAuthSlot();
  }
}

async function handleSignIn() {
  openSignInDialog();
}

async function requireAuth() {
  if (state.user) return state.user;
  openSignInDialog();
  return new Promise((resolve) => {
    pendingAuthResolvers.push(resolve);
  });
}

function resolvePendingAuth(user) {
  if (!pendingAuthResolvers.length) return;
  const list = pendingAuthResolvers.splice(0, pendingAuthResolvers.length);
  list.forEach((fn) => fn(user || null));
}

function authFallbackLinkHtml() {
  const inIframe = window.self !== window.top;
  const popupIssue = /popup|unauthorized-domain/.test(state.authError);
  if (!inIframe && !popupIssue) return "";
  return `<a class="m3-btn m3-btn-tonal" href="${esc(standaloneUrl.toString())}" target="_blank" rel="noopener noreferrer">${
    isZh() ? "在新标签页打开 ↗" : "Open in new tab ↗"
  }</a>`;
}

let hadAuthStateInit = false;
onAuthStateChanged(auth, async (user) => {
  const prevUid = state.user?.uid || null;
  state.authReady = true;
  state.authBusy = false;
  state.user = user || null;
  clearSubscriptions();
  if (!user) {
    resetUserData();
    renderAuthSlot();
    renderSidebar();
    renderRoute();
    hadAuthStateInit = true;
    return;
  }
  state.authError = "";
  await ensureUserProfile(user);
  subscribeUserCollections(user.uid);
  renderAuthSlot();
  renderSidebar();
  renderRoute();
  const signinDlg = document.getElementById("signin-dialog");
  if (signinDlg?.open) closeTopLayer(signinDlg);
  if (hadAuthStateInit && prevUid !== user.uid) {
    toast(isZh() ? `欢迎回来，${effectiveFirstName()}` : `Welcome back, ${effectiveFirstName()}`);
  }
  resolvePendingAuth(user);
  hadAuthStateInit = true;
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

const GOOGLE_G_SVG =
  '<svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true"><path fill="#4285F4" d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47c-.29 1.48-1.14 2.73-2.4 3.58v3h3.86c2.26-2.09 3.56-5.17 3.56-8.82z"/><path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-3c-1.08.72-2.45 1.16-4.07 1.16-3.13 0-5.78-2.11-6.73-4.96H1.29v3.09C3.26 21.3 7.31 24 12 24z"/><path fill="#FBBC05" d="M5.27 14.29A7.18 7.18 0 0 1 4.9 12c0-.8.14-1.57.37-2.29V6.62H1.29A11.96 11.96 0 0 0 0 12c0 1.93.46 3.77 1.29 5.38l3.98-3.09z"/><path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.98 3.09c.95-2.85 3.6-4.96 6.73-4.96z"/></svg>';

const M3_CLOSE_SVG =
  '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';

function renderAuthSlot() {
  const slot = document.getElementById("auth-slot");
  if (!slot) return;
  if (!state.authReady) {
    slot.innerHTML = "";
    return;
  }
  const zh = isZh();
  if (!state.user) {
    slot.innerHTML = `<button type="button" class="m3-topbar-signin" id="signin-btn" aria-haspopup="dialog">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 20a8 8 0 0 1 16 0"/></svg>
      <span>${zh ? "登录" : "Sign in"}</span>
    </button>`;
    document.getElementById("signin-btn")?.addEventListener("click", openSignInDialog);
    return;
  }
  slot.innerHTML = `<button type="button" class="m3-avatar-trigger" id="account-btn" aria-haspopup="dialog" aria-label="${esc(
    zh ? "账号与个人信息" : "Account and profile"
  )}" title="${esc(effectiveDisplayName())}">
    ${avatarInnerHtml("m3-avatar-sm")}
    <span class="auth-name">${esc(effectiveFirstName().slice(0, 12))}</span>
    <svg class="m3-avatar-chevron" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
  </button>`;
  document.getElementById("account-btn")?.addEventListener("click", openAccountDialog);
}

/* ---------- M3 Sign-In Sheet ---------- */
function renderSignInDialogBody() {
  const body = document.getElementById("signin-dialog-body");
  if (!body) return;
  const zh = isZh();
  const err = state.authError ? authErrorCopy(state.authError) : null;
  body.innerHTML = `
    <div class="m3-sheet-topbar">
      <span></span>
      <p class="m3-sheet-email">${zh ? "Google 账号登录" : "Google Sign-In"}</p>
      <button type="button" class="m3-icon-close" data-close-dialog="signin-dialog" aria-label="${zh ? "关闭登录弹窗" : "Close sign-in dialog"}">${M3_CLOSE_SVG}</button>
    </div>
    <div class="m3-signin-hero">
      <div class="m3-signin-brand" aria-hidden="true">
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none"><path d="M6 5h5.5a7 7 0 0 1 0 14H6V5zm3.2 3.1v7.8h2.3a3.9 3.9 0 0 0 0-7.8H9.2z" fill="currentColor"/></svg>
      </div>
      <h1 class="m3-signin-title" id="signin-dialog-title">${zh ? "登录 doc-tor" : "Sign in to doc-tor"}</h1>
      <p class="m3-signin-subtitle">${
        zh ? "连接你的 Google 账号，开启私密、跨设备实时同步的知识空间。" : "Connect your Google account for a private, synced knowledge workspace."
      }</p>
    </div>
    <div class="m3-feature-list">
      <div class="m3-feature-row">
        <span class="m3-feature-icon" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg></span>
        <div>
          <div class="m3-feature-title">${zh ? "账号级严格隔离" : "Private by default"}</div>
          <div class="m3-feature-desc">${zh ? "仅你本人可读写文档、图谱与笔记" : "Only your account can read or edit your data"}</div>
        </div>
      </div>
      <div class="m3-feature-row">
        <span class="m3-feature-icon is-teal" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/></svg></span>
        <div>
          <div class="m3-feature-title">${zh ? "手机与电脑实时同步" : "Instant cross-device sync"}</div>
          <div class="m3-feature-desc">${zh ? "在任意浏览器打开即可接续问答与整理" : "Pick up your research on any device"}</div>
        </div>
      </div>
      <div class="m3-feature-row">
        <span class="m3-feature-icon is-violet" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v4m0 12v4M4.9 4.9l2.8 2.8m8.6 8.6 2.8 2.8M2 12h4m12 0h4M4.9 19.1l2.8-2.8m8.6-8.6 2.8-2.8"/></svg></span>
        <div>
          <div class="m3-feature-title">${zh ? "一键引用与知识图谱" : "Cited QA & knowledge graph"}</div>
          <div class="m3-feature-desc">${zh ? "上传即自动分块、抽取实体与留存日志" : "Auto-chunk, extract entities, and trace logs"}</div>
        </div>
      </div>
    </div>
    ${
      err
        ? `<div class="m3-error-card" role="alert">
            <div class="m3-error-head">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/></svg>
              <span>${esc(err.title)}</span>
            </div>
            <div>${esc(err.desc)}</div>
            <div class="m3-error-actions">${authFallbackLinkHtml()}</div>
          </div>`
        : ""
    }
    <button type="button" class="m3-google-btn" id="m3-google-signin-action" ${state.authBusy ? "disabled" : ""} autofocus>
      ${state.authBusy ? '<span class="m3-spinner" aria-hidden="true"></span>' : GOOGLE_G_SVG}
      <span>${
        state.authBusy
          ? zh
            ? "正在打开 Google 登录..."
            : "Opening Google Sign-In..."
          : err
            ? zh
              ? "重新使用 Google 登录"
              : "Try Google Sign-In again"
            : zh
              ? "使用 Google 账号继续"
              : "Continue with Google"
      }</span>
    </button>
    <p class="m3-signin-foot">${
      zh ? "通过 Google Firebase Auth 安全认证，不会获取你的密码。" : "Secured by Google Firebase Auth. We never see your password."
    }</p>
  `;
  document.getElementById("m3-google-signin-action")?.addEventListener("click", executeGoogleSignIn);
}

function openSignInDialog() {
  const dlg = document.getElementById("signin-dialog");
  if (!dlg) return;
  dlg.removeAttribute("data-closing");
  renderSignInDialogBody();
  if (!dlg.open) dlg.showModal();
}

/* ---------- M3 Account Profile Sheet ---------- */
function renderAccountDialogBody() {
  const body = document.getElementById("account-dialog-body");
  if (!body || !state.user) return;
  const zh = isZh();
  const displayName = effectiveDisplayName();
  const email = state.user.email || "";
  const uidShort = `${state.user.uid.slice(0, 8)}…${state.user.uid.slice(-4)}`;

  body.innerHTML = `
    <div class="m3-sheet-topbar">
      <span></span>
      <p class="m3-sheet-email">${esc(email || uidShort)}</p>
      <button type="button" class="m3-icon-close" data-close-dialog="account-dialog" aria-label="${zh ? "关闭账号面板" : "Close account panel"}">${M3_CLOSE_SVG}</button>
    </div>

    <div class="m3-profile-card">
      <div class="m3-avatar-ring">
        ${avatarInnerHtml("m3-avatar-lg")}
        <span class="m3-verified-badge" aria-hidden="true" title="Google">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m20 6-11 11-5-5"/></svg>
        </span>
      </div>
      <h1 class="m3-profile-name" id="account-dialog-title">${esc(displayName)}</h1>
      <div class="m3-profile-pills">
        <span class="m3-tonal-chip is-ok">
          <span class="status-dot is-ok" style="width:6px;height:6px;"></span>
          ${zh ? "已与云端同步" : "Synced"}
        </span>
        <span class="m3-tonal-chip">${zh ? "Google 账号" : "Google Account"}</span>
      </div>

      ${
        state.accountEditingName
          ? `<form class="m3-edit-card" id="m3-edit-name-form">
              <div class="m3-outlined-field">
                <label for="m3-display-name-input">${zh ? "显示名称" : "Display name"}</label>
                <input id="m3-display-name-input" type="text" maxlength="100" required value="${esc(displayName)}" autofocus />
              </div>
              <div class="m3-edit-actions">
                <button type="button" class="m3-btn m3-btn-text" id="m3-cancel-name-btn">${zh ? "取消" : "Cancel"}</button>
                <button type="submit" class="m3-btn m3-btn-filled" ${state.savingProfile ? "disabled" : ""}>
                  ${state.savingProfile ? '<span class="m3-spinner" aria-hidden="true"></span>' : ""}
                  ${zh ? "保存" : "Save"}
                </button>
              </div>
            </form>`
          : `<button type="button" class="m3-btn m3-btn-outlined" id="m3-edit-name-btn" style="margin-top:4px;">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>
              ${zh ? "编辑个人信息" : "Edit profile"}
            </button>`
      }

      <div class="m3-mini-stats">
        <div class="m3-mini-stat">
          <span class="m3-mini-stat-val">${state.documents.length}</span>
          <span class="m3-mini-stat-lbl">${zh ? "文档" : "Docs"}</span>
        </div>
        <div class="m3-mini-stat">
          <span class="m3-mini-stat-val">${state.wikiPages.length}</span>
          <span class="m3-mini-stat-lbl">${zh ? "笔记" : "Notes"}</span>
        </div>
        <div class="m3-mini-stat">
          <span class="m3-mini-stat-val">${state.entities.length}</span>
          <span class="m3-mini-stat-lbl">${zh ? "实体" : "Entities"}</span>
        </div>
      </div>
    </div>

    <div class="m3-group">
      <button type="button" class="m3-row" id="m3-copy-uid-btn">
        <div class="m3-row-lead">
          <span class="m3-row-icon" aria-hidden="true"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg></span>
          <div style="min-width:0;">
            <div class="m3-row-title">${zh ? "账号 ID (UID)" : "Account ID (UID)"}</div>
            <div class="m3-row-sub">${esc(uidShort)} · ${zh ? "点击复制" : "Tap to copy"}</div>
          </div>
        </div>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="color:var(--md-on-surface-variant);flex-shrink:0;" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>
      </button>

      <div class="m3-row m3-row-static">
        <div class="m3-row-lead">
          <span class="m3-row-icon" aria-hidden="true"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/></svg></span>
          <div class="m3-row-title">${zh ? "外观主题" : "Theme"}</div>
        </div>
        <div class="m3-seg-pills" role="group" aria-label="${zh ? "主题切换" : "Theme switch"}">
          <button type="button" class="m3-seg-pill" data-m3-theme="light" aria-pressed="${state.theme === "light"}">${zh ? "浅色" : "Light"}</button>
          <button type="button" class="m3-seg-pill" data-m3-theme="dark" aria-pressed="${state.theme === "dark"}">${zh ? "深色" : "Dark"}</button>
        </div>
      </div>

      <div class="m3-row m3-row-static">
        <div class="m3-row-lead">
          <span class="m3-row-icon" aria-hidden="true"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg></span>
          <div class="m3-row-title">${zh ? "界面语言" : "Language"}</div>
        </div>
        <div class="m3-seg-pills" role="group" aria-label="${zh ? "语言切换" : "Language switch"}">
          <button type="button" class="m3-seg-pill" data-m3-lang="zh-CN" aria-pressed="${isZh()}">中文</button>
          <button type="button" class="m3-seg-pill" data-m3-lang="en" aria-pressed="${!isZh()}">EN</button>
        </div>
      </div>

      <a href="#/docs" class="m3-row" id="m3-guide-link">
        <div class="m3-row-lead">
          <span class="m3-row-icon" aria-hidden="true">${NAV_ICONS.docs}</span>
          <div>
            <div class="m3-row-title">${zh ? "快速上手教程" : "Quickstart guide"}</div>
            <div class="m3-row-sub">${zh ? "查看导入、引用问答与笔记用法" : "Docs, citations & notes"}</div>
          </div>
        </div>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="color:var(--md-on-surface-variant);flex-shrink:0;" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>
      </a>
    </div>

    <div class="m3-group">
      <button type="button" class="m3-row m3-signout-row" id="m3-open-signout-btn">
        <div class="m3-row-lead">
          <span class="m3-row-icon" aria-hidden="true"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg></span>
          <div class="m3-row-title">${zh ? "退出登录" : "Sign out"}</div>
        </div>
      </button>
    </div>
  `;

  document.getElementById("m3-edit-name-btn")?.addEventListener("click", () => {
    state.accountEditingName = true;
    renderAccountDialogBody();
  });
  document.getElementById("m3-cancel-name-btn")?.addEventListener("click", () => {
    state.accountEditingName = false;
    renderAccountDialogBody();
  });
  document.getElementById("m3-edit-name-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const nextName = document.getElementById("m3-display-name-input")?.value.trim().slice(0, 100);
    if (!nextName || !state.user || state.savingProfile) return;
    state.savingProfile = true;
    renderAccountDialogBody();
    try {
      await updateDoc(doc(db, "users", state.user.uid), {
        displayName: nextName,
        updatedAt: serverTimestamp(),
      });
      state.profile = { ...(state.profile || {}), displayName: nextName };
      state.accountEditingName = false;
      renderAuthSlot();
      renderRoute();
      toast(isZh() ? "已更新显示名称" : "Display name updated");
    } catch (err) {
      handleFirestoreError(err, OperationType.UPDATE, `users/${state.user.uid}`);
    } finally {
      state.savingProfile = false;
      renderAccountDialogBody();
    }
  });
  document.getElementById("m3-copy-uid-btn")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(state.user.uid);
      toast(isZh() ? "已复制账号 UID" : "Copied account UID");
    } catch {
      toast(state.user.uid);
    }
  });
  body.querySelectorAll("[data-m3-theme]").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyTheme(btn.dataset.m3Theme);
      renderAccountDialogBody();
    });
  });
  body.querySelectorAll("[data-m3-lang]").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyLang(btn.dataset.m3Lang);
      renderAccountDialogBody();
    });
  });
  document.getElementById("m3-guide-link")?.addEventListener("click", () => {
    const dlg = document.getElementById("account-dialog");
    if (dlg?.open) closeTopLayer(dlg);
  });
  document.getElementById("m3-open-signout-btn")?.addEventListener("click", openSignOutDialog);
}

function openAccountDialog() {
  if (!state.user) {
    openSignInDialog();
    return;
  }
  state.accountEditingName = false;
  const dlg = document.getElementById("account-dialog");
  if (!dlg) return;
  dlg.removeAttribute("data-closing");
  renderAccountDialogBody();
  if (!dlg.open) dlg.showModal();
}

/* ---------- M3 Centered Sign-Out Confirmation Alert ---------- */
function renderSignOutDialogBody() {
  const body = document.getElementById("signout-dialog-body");
  if (!body || !state.user) return;
  const zh = isZh();
  body.innerHTML = `
    <div class="m3-alert-icon" aria-hidden="true">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg>
    </div>
    <h1 class="m3-alert-title" id="signout-dialog-title">${zh ? "退出登录？" : "Sign out?"}</h1>
    <div class="m3-alert-account">
      ${avatarInnerHtml("m3-avatar-sm")}
      <span>${esc(state.user.email || effectiveDisplayName())}</span>
    </div>
    <p class="m3-alert-desc">${
      zh
        ? "你的文档、图谱与笔记仍安全保存在云端 Google 账号中，重新登录即可继续访问。"
        : "Your docs, graph, and notes stay safe in your Google account. Sign back in anytime."
    }</p>
    <div class="m3-alert-actions">
      <button type="button" class="m3-btn m3-btn-text" data-close-dialog="signout-dialog" ${state.signingOut ? "disabled" : ""} autofocus>${
        zh ? "取消" : "Cancel"
      }</button>
      <button type="button" class="m3-btn m3-btn-error" id="m3-confirm-signout-btn" ${state.signingOut ? "disabled" : ""}>
        ${state.signingOut ? '<span class="m3-spinner" aria-hidden="true"></span>' : ""}
        <span>${state.signingOut ? (zh ? "正在退出..." : "Signing out...") : zh ? "退出登录" : "Sign out"}</span>
      </button>
    </div>
  `;
  document.getElementById("m3-confirm-signout-btn")?.addEventListener("click", executeSignOut);
}

function openSignOutDialog() {
  if (!state.user) return;
  const dlg = document.getElementById("signout-dialog");
  if (!dlg) return;
  dlg.removeAttribute("data-closing");
  renderSignOutDialogBody();
  if (!dlg.open) dlg.showModal();
}

async function executeSignOut() {
  if (state.signingOut) return;
  state.signingOut = true;
  renderSignOutDialogBody();
  try {
    await signOut(auth);
    const outDlg = document.getElementById("signout-dialog");
    const accDlg = document.getElementById("account-dialog");
    if (outDlg?.open) await closeTopLayer(outDlg);
    if (accDlg?.open) await closeTopLayer(accDlg);
    toast(isZh() ? "已安全退出登录" : "Signed out safely");
  } catch (err) {
    toast(isZh() ? `退出失败: ${err?.message || "unknown"}` : `Sign-out failed`);
  } finally {
    state.signingOut = false;
  }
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

let _guestToastShown = false;
function authBannerHtml() {
  if (!state.user && !_guestToastShown) {
    _guestToastShown = true;
    const zh = isZh();
    toast(
      zh
        ? "未登录状态：点击右上角登录 Google 账号以同步私有云端知识库。"
        : "Signed out: sign in with Google in the top bar to sync your private KB.",
      "info"
    );
  }
  return "";
}

function bindAuthBanner() {
  // No inline DOM banner to bind — sign-in lives in the Fluent topbar drawer trigger.
}

/* =====================================================================
   Views
   ===================================================================== */
function renderAsk(inner) {
  const zh = isZh();
  const r = state.lastAsk;
  const docCount = state.documents.length;
  const firstName = state.user ? effectiveFirstName() : "";
  const greeting = zh
    ? firstName
      ? `你好，${firstName}`
      : "今天想查什么？"
    : firstName
      ? `Hi, ${firstName}`
      : "What are you looking for?";

  const starters = zh
    ? [
        { dot: "#2f5bea", text: "总结我最近的文档要点" },
        { dot: "#0d9488", text: "有哪些核心概念和实体关联？" },
        { dot: "#7c3aed", text: "对比不同方案的优缺点" },
      ]
    : [
        { dot: "#2f5bea", text: "Summarize key points from my docs" },
        { dot: "#0d9488", text: "Which concepts are connected?" },
        { dot: "#7c3aed", text: "Compare trade-offs across notes" },
      ];

  let resultHtml = "";
  if (state.asking) {
    resultHtml = `
      <div class="thinking-card" aria-live="polite">
        <div class="thinking-head">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
          <span>${zh ? "正在检索知识库并整理引用..." : "Searching knowledge base..."}</span>
        </div>
        <div class="shimmer-line" style="width:94%"></div>
        <div class="shimmer-line" style="width:86%"></div>
        <div class="shimmer-line" style="width:62%"></div>
      </div>`;
  } else if (r) {
    let badge = "";
    if (r.abstained) badge = `<span class="badge badge-warn">${zh ? "证据不足" : "Abstained"}</span>`;
    else if (r.error) badge = `<span class="badge badge-err">${zh ? "请求失败" : "Error"}</span>`;
    else if (r.grounded) badge = `<span class="badge badge-ok">${zh ? "✓ 已溯源" : "✓ Grounded"}</span>`;

    resultHtml = `
      <div class="answer-section stagger-card" style="--i:0">
        <div class="status-row">${badge}${r.mode ? `<span class="badge badge-blue">${esc(r.mode)}</span>` : ""}</div>
        <div class="answer-body">${formatAnswerWithCitations(r.answer || "", r.hits.length)}</div>
        <div class="sources-panel">
          <div class="section-label">${zh ? `引用来源 (${r.hits.length})` : `Sources (${r.hits.length})`}</div>
          ${
            r.hits.length
              ? `<div class="list-card">${r.hits
                  .map(
                    (h, i) => `
                  <div class="hit-card" id="hit-${i}">
                    <div class="hit-head">
                      <span class="hit-title"><span class="hit-num">${i + 1}</span><span>${esc(h.docTitle)}${h.heading ? ` · ${esc(h.heading)}` : ""}</span></span>
                      <span class="hit-score">${Math.round(h.score * 100)}%</span>
                    </div>
                    <p class="hit-excerpt">${esc(h.excerpt)}</p>
                  </div>`
                  )
                  .join("")}</div>`
              : `<div class="empty-desc" style="margin:0;text-align:left;">${zh ? "没有匹配的来源片段。" : "No matching source chunks."}</div>`
          }
        </div>
      </div>`;
  } else {
    resultHtml = `
      <div class="starter-section stagger-card" style="--i:1">
        <div class="section-label">${zh ? "试试这样问" : "Try asking"}</div>
        <div class="prompt-grid">
          ${starters
            .map(
              (s) =>
                `<button type="button" class="prompt-chip" data-starter="${esc(s.text)}"><span class="chip-dot" style="background:${s.dot}"></span>${esc(s.text)}</button>`
            )
            .join("")}
        </div>
      </div>`;
  }

  const placeholder = isTouch() || window.innerWidth <= 820
    ? zh
      ? "输入你的问题，从文档与笔记中找答案..."
      : "Ask anything across your docs & notes..."
    : zh
      ? "输入问题，按 Ctrl+Enter 发送..."
      : "Ask a question (Ctrl+Enter to send)...";

  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="ask-hero">
      <div class="hero-pill">
        <span class="status-dot ${state.user ? "is-ok" : ""}"></span>
        <span>${
          state.user
            ? zh
              ? `${docCount} 篇文档 · ${state.entities.length} 个实体已就绪`
              : `${docCount} docs · ${state.entities.length} entities ready`
            : zh
              ? "智能知识问答"
              : "Grounded Knowledge QA"
        }</span>
      </div>
      <h1 class="hero-title" tabindex="-1">${esc(greeting)}</h1>
      <p class="hero-subtitle">${
        zh ? "中英文混合检索，每一句结论都能一键跳回原文依据。" : "Hybrid search across your notes with clickable source citations."
      }</p>
    </div>
    <form class="ask-box" id="ask-form">
      <textarea class="ask-input" id="ask-textarea" placeholder="${esc(placeholder)}">${esc(state.askText)}</textarea>
      <div class="ask-toolbar">
        <label class="check-label">
          <input type="checkbox" id="ask-save-note" ${state.askSaveNote ? "checked" : ""} />
          ${zh ? "存为笔记" : "Save as note"}
        </label>
        <button type="submit" class="send-btn" ${state.asking ? "disabled" : ""} aria-label="${zh ? "发送问题" : "Send question"}">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 7-7 7 7M12 19V5"/></svg>
          <span>${state.asking ? (zh ? "检索中" : "Working") : zh ? "提问" : "Ask"}</span>
        </button>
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
  inner.querySelectorAll("[data-starter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.askText = btn.dataset.starter;
      if (ta) {
        ta.value = state.askText;
        ta.focus();
      }
    });
  });
  inner.querySelectorAll("[data-jump-hit]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = document.getElementById(`hit-${btn.dataset.jumpHit}`);
      if (!target) return;
      target.scrollIntoView({ behavior: "smooth", block: "center" });
      target.classList.remove("is-highlighted");
      void target.offsetWidth;
      target.classList.add("is-highlighted");
    });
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
      let mode = state.geminiKey ? `Gemini` : zh ? "检索摘录" : "Extractive";
      if (!hits.length) {
        answer = buildExtractiveAnswer(q, hits);
      } else if (state.geminiKey) {
        try {
          answer = (await callGeminiAnswer(q, hits)) || buildExtractiveAnswer(q, hits);
        } catch (err) {
          mode = zh ? "摘录回退" : "Fallback";
          answer = buildExtractiveAnswer(q, hits) + `\n\n(${err.message})`;
        }
      } else {
        answer = buildExtractiveAnswer(q, hits);
      }
      const abstained = !hits.length || looksLikeAbstention(answer);
      state.lastAsk = { question: q, answer, hits, abstained, grounded: !abstained, mode };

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

function fmtShort(format) {
  const f = String(format || "md").toLowerCase();
  if (f.includes("mark") || f === "md") return ["MD", "fmt-md"];
  if (f === "csv") return ["CSV", "fmt-csv"];
  if (f === "json") return ["JSON", "fmt-json"];
  if (f === "html" || f === "htm") return ["HTML", "fmt-html"];
  return ["TXT", "fmt-txt"];
}

function renderDocuments(inner) {
  const zh = isZh();
  const content =
    state.docTab === "logs"
      ? state.processingRuns.length
        ? `<div class="list-card">${state.processingRuns
            .map(
              (r, idx) => `
            <div class="list-row stagger-card" style="--i:${Math.min(idx, 6)};flex-direction:column;align-items:stretch;">
              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;">
                <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                  <strong style="overflow-wrap:anywhere;">${esc(r.sourceLabel)}</strong>
                  <span class="badge ${r.status === "completed" ? "badge-ok" : "badge-err"}">${esc(r.status)}</span>
                </div>
                <span style="font-size:12px;color:var(--ink-3);font-variant-numeric:tabular-nums;">${esc(r.durationMs)} ms · ${esc(fmtTime(r.createdAt))}</span>
              </div>
              <div class="log-timeline">${(r.logs || [])
                .map(
                  (l) => `<div class="log-entry log-stage-${esc(l.stage || "parse")} log-level-${esc(l.level || "info")}"><span class="log-stage">${esc(
                    l.stage
                  )}</span><span>${esc(l.message)}</span></div>`
                )
                .join("")}</div>
            </div>`
            )
            .join("")}</div>`
        : `<div class="empty-state">
            <div class="empty-illustration" aria-hidden="true">
              <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 8v4l3 3"/><circle cx="12" cy="12" r="9"/></svg>
            </div>
            <div class="empty-title">${zh ? "暂无处理记录" : "No processing runs yet"}</div>
            <div class="empty-desc">${
              zh ? "上传或粘贴文档后，这里会展示分块、本体抽取与笔记编译的完整时间线。" : "Upload a document to inspect every processing stage."
            }</div>
            <button type="button" class="btn btn-primary btn-sm" id="empty-add-doc-btn">+ ${zh ? "添加第一篇文档" : "Add first document"}</button>
          </div>`
      : state.documents.length
        ? `<div class="list-card">${state.documents
            .map((d, idx) => {
              const [lbl, cls] = fmtShort(d.format);
              return `
            <div class="list-row stagger-card" style="--i:${Math.min(idx, 6)}">
              <div class="list-row-lead">
                <span class="fmt-badge ${cls}">${lbl}</span>
                <div class="list-row-main">
                  <div class="list-row-title">${esc(d.title)}</div>
                  <div class="list-row-meta">${esc(d.chunkCount)} ${zh ? "分块" : "chunks"} · ${esc(fmtTime(d.updatedAt))}</div>
                  ${
                    d.tags?.length
                      ? `<div class="tag-row">${d.tags.map((t) => `<span class="tag-pill">#${esc(t)}</span>`).join("")}</div>`
                      : ""
                  }
                </div>
              </div>
              <div class="row-actions">
                <button type="button" class="btn btn-danger btn-sm" data-del-doc="${esc(d.id)}">${
                  zh ? "删除" : "Delete"
                }</button>
              </div>
            </div>`;
            })
            .join("")}</div>`
        : `<div class="empty-state">
            <div class="empty-illustration" aria-hidden="true">
              <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M12 18v-6M9 15h6"/></svg>
            </div>
            <div class="empty-title">${zh ? "知识库还是空的" : "No documents yet"}</div>
            <div class="empty-desc">${
              zh ? "支持 Markdown、TXT、CSV、JSON、HTML，上传后自动建索引、抽关系并留存日志。" : "Upload Markdown, TXT, CSV, JSON, or HTML to index automatically."
            }</div>
            <button type="button" class="btn btn-primary btn-sm" id="empty-add-doc-btn">+ ${zh ? "添加第一篇文档" : "Add first document"}</button>
          </div>`;

  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title" tabindex="-1">${zh ? "文档" : "Documents"}</h1>
        <p class="page-subtitle">${zh ? `共 ${state.documents.length} 篇 · ${state.processingRuns.length} 条日志` : `${state.documents.length} docs · ${state.processingRuns.length} runs`}</p>
      </div>
      <div class="page-actions">
        <div class="segmented" role="tablist">
          <button type="button" class="seg-btn" data-doc-tab="list" aria-selected="${state.docTab === "list"}">${zh ? "文档列表" : "List"}</button>
          <button type="button" class="seg-btn" data-doc-tab="logs" aria-selected="${state.docTab === "logs"}">${zh ? "处理日志" : "Logs"}</button>
        </div>
        <button type="button" class="btn btn-primary btn-sm" id="doc-add-btn">+ ${zh ? "添加" : "Add"}</button>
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
  document.getElementById("empty-add-doc-btn")?.addEventListener("click", openAddDocDialog);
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

function wikiTypeMeta(type) {
  const t = String(type || "note").toLowerCase();
  if (t === "source") return ["type-source", "badge-blue", '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>'];
  if (t === "entity") return ["type-entity", "badge-violet", '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v4m0 12v4M4.9 4.9l2.8 2.8m8.6 8.6 2.8 2.8"/></svg>'];
  if (t === "concept") return ["type-concept", "badge-amber", '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18h6m-5 4h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.2 1 2h6c0-.8.4-1.5 1-2A7 7 0 0 0 12 2z"/></svg>'];
  return ["type-note", "badge-teal", '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>'];
}

function renderWiki(inner) {
  const zh = isZh();
  if (state.route.param) {
    const page = state.wikiPages.find((p) => p.id === state.route.param);
    if (!page) {
      inner.innerHTML = `<div class="empty-state"><div class="empty-title">${zh ? "未找到笔记" : "Note not found"}</div><a class="btn btn-sm" href="#/wiki">${zh ? "返回列表" : "Back"}</a></div>`;
      return;
    }
    const [, badgeCls] = wikiTypeMeta(page.pageType);
    inner.innerHTML = `
      <div class="page-head">
        <div>
          <a href="#/wiki" class="back-link">← ${zh ? "笔记" : "Notes"}</a>
          <h1 class="page-title" tabindex="-1">${esc(page.title)}</h1>
          <p class="page-subtitle"><span class="badge ${badgeCls}">${esc(page.pageType)}</span> · r${esc(page.revision)} · ${esc(fmtTime(page.updatedAt))}</p>
        </div>
        <div class="page-actions">
          <div class="segmented" role="tablist">
            <button type="button" class="seg-btn" data-wiki-mode="preview" aria-selected="${state.wikiMode === "preview"}">${zh ? "预览" : "Preview"}</button>
            <button type="button" class="seg-btn" data-wiki-mode="edit" aria-selected="${state.wikiMode === "edit"}">${zh ? "编辑" : "Edit"}</button>
          </div>
          <button type="button" class="btn btn-danger btn-sm" id="wiki-del-btn">${zh ? "删除" : "Delete"}</button>
          ${state.wikiMode === "edit" ? `<button type="button" class="btn btn-primary btn-sm" id="wiki-save-btn">${zh ? "保存" : "Save"}</button>` : ""}
        </div>
      </div>
      ${
        state.wikiMode === "preview"
          ? `<article class="md-preview">${renderSafeMarkdown(page.body)}</article>`
          : `<textarea class="wiki-editor-area" id="wiki-body-editor">${esc(page.body)}</textarea>`
      }
    `;
    inner.querySelectorAll("[data-wiki-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.wikiMode = btn.dataset.wikiMode;
        renderWiki(inner);
      });
    });
    document.getElementById("wiki-save-btn")?.addEventListener("click", async () => {
      const body = document.getElementById("wiki-body-editor").value.slice(0, 120000);
      try {
        await updateDoc(doc(db, "wikiPages", page.id), {
          body,
          revision: Math.min(10000, Number(page.revision || 1) + 1),
          sourceHash: (await sha256Hex(body)).slice(0, 64),
          updatedAt: Timestamp.now(),
        });
        state.wikiMode = "preview";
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
        <h1 class="page-title" tabindex="-1">${zh ? "笔记" : "Notes"}</h1>
        <p class="page-subtitle">${zh ? `共 ${state.wikiPages.length} 页 · 支持 Markdown 预览与版本记录` : `${state.wikiPages.length} pages · Markdown preview & revisions`}</p>
      </div>
    </div>
    ${
      state.wikiPages.length
        ? `<div class="list-card">${state.wikiPages
            .map((p, idx) => {
              const [tileCls, badgeCls, icon] = wikiTypeMeta(p.pageType);
              return `
            <a href="#/wiki/${esc(p.id)}" class="list-row list-row-link stagger-card" style="--i:${Math.min(idx, 6)};text-decoration:none;color:inherit;">
              <div class="list-row-lead">
                <span class="type-icon-tile ${tileCls}" aria-hidden="true">${icon}</span>
                <div class="list-row-main">
                  <div class="list-row-title">${esc(p.title)}</div>
                  <div class="list-row-meta">${esc(p.slug)} · r${esc(p.revision)} · ${esc(fmtTime(p.updatedAt))}</div>
                </div>
              </div>
              <span class="badge ${badgeCls}">${esc(p.pageType)}</span>
            </a>`;
            })
            .join("")}</div>`
        : `<div class="empty-state">
            <div class="empty-illustration" aria-hidden="true">
              <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
            </div>
            <div class="empty-title">${zh ? "还没有笔记" : "No notes yet"}</div>
            <div class="empty-desc">${
              zh ? "导入文档或提问时勾选「存为笔记」，即可沉淀结构化知识卡片。" : "Ingest a document or save an answer as a note."
            }</div>
          </div>`
    }
  `;
  bindAuthBanner();
}

function buildGraphSvg(nodes, links, selectedId) {
  const w = 780;
  const h = 360;
  const cx = w / 2;
  const cy = h / 2;
  const rx = 258;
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
        <circle class="node-halo" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="22" />
        <circle class="node-core" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="11" />
        <text x="${p.x.toFixed(1)}" y="${(p.y + 27).toFixed(1)}" text-anchor="middle">${esc(label)}</text>
      </g>`;
    })
    .join("");
  const typeColors = {
    Person: ["#dbeafe", "#2f5bea"],
    Organization: ["#fef3c7", "#d97706"],
    Technology: ["#dcfce7", "#0d9488"],
    Concept: ["#ede9fe", "#7c3aed"],
    Document: ["#e2e8f0", "#64748b"],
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

function entityBadgeClass(tp) {
  return (
    {
      Person: "badge-blue",
      Organization: "badge-amber",
      Technology: "badge-teal",
      Concept: "badge-violet",
      Event: "badge-rose",
    }[tp] || ""
  );
}

function renderOntology(inner) {
  const zh = isZh();
  const selected = state.entities.find((e) => e.id === state.selectedEntityId) || null;
  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title" tabindex="-1">${zh ? "关系" : "Graph"}</h1>
        <p class="page-subtitle">${state.entities.length} ${zh ? "实体" : "entities"} · ${state.links.length} ${zh ? "连边" : "links"}</p>
      </div>
      <div class="page-actions">
        <div class="segmented">
          <button type="button" class="seg-btn" data-ont-tab="graph" aria-selected="${state.ontTab === "graph"}">${zh ? "图谱" : "Graph"}</button>
          <button type="button" class="seg-btn" data-ont-tab="list" aria-selected="${state.ontTab === "list"}">${zh ? "列表" : "List"}</button>
        </div>
        <button type="button" class="btn btn-primary btn-sm" id="ont-add-btn">+ ${zh ? "新建" : "New"}</button>
      </div>
    </div>
    ${
      state.entities.length
        ? state.ontTab === "graph"
          ? buildGraphSvg(state.entities, state.links, state.selectedEntityId)
          : `<div class="list-card">${state.entities
              .map(
                (e, idx) => `<div class="list-row list-row-link stagger-card" style="--i:${Math.min(idx, 6)}" data-node-id="${esc(e.id)}" role="button" tabindex="0">
                  <div class="list-row-main"><div class="list-row-title">${esc(e.name)}</div><div class="list-row-meta">${esc(e.summary || "-")}</div></div>
                  <span class="badge ${entityBadgeClass(e.entityType)}">${esc(e.entityType)}</span>
                </div>`
              )
              .join("")}</div>`
        : `<div class="empty-state">
            <div class="empty-illustration" aria-hidden="true">
              <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="7" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M8.3 7.2 15.6 7m-8.4 1.2L10.7 16m6-6.8-3.4 6.7"/></svg>
            </div>
            <div class="empty-title">${zh ? "还没有关系节点" : "No entities yet"}</div>
            <div class="empty-desc">${zh ? "导入文档会自动提取实体与关联，也可以手动新建。" : "Ingest documents to auto-extract entities, or add one manually."}</div>
          </div>`
    }
    ${
      selected
        ? `<div class="entity-detail stagger-card" style="--i:0">
            <div class="entity-detail-head">
              <div style="display:flex;align-items:center;gap:8px;min-width:0;"><strong style="font-size:15px;">${esc(selected.name)}</strong> <span class="badge ${entityBadgeClass(selected.entityType)}">${esc(selected.entityType)}</span></div>
              <button type="button" class="btn btn-danger btn-sm" id="ont-del-ent">${zh ? "删除" : "Delete"}</button>
            </div>
            <div style="font-size:13.5px;color:var(--ink-2);line-height:1.6;">${esc(selected.summary || "-")}</div>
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
  const kpis = [
    { label: zh ? "文档" : "Docs", value: state.documents.length, bg: "var(--tint-blue-bg)", fg: "var(--tint-blue-fg)", icon: NAV_ICONS.documents },
    { label: zh ? "实体" : "Entities", value: state.entities.length, bg: "var(--tint-violet-bg)", fg: "var(--tint-violet-fg)", icon: NAV_ICONS.ontology },
    { label: zh ? "连边" : "Links", value: state.links.length, bg: "var(--tint-amber-bg)", fg: "var(--tint-amber-fg)", icon: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/></svg>' },
    { label: zh ? "笔记" : "Notes", value: state.wikiPages.length, bg: "var(--tint-teal-bg)", fg: "var(--tint-teal-fg)", icon: NAV_ICONS.wiki },
    { label: zh ? "对话" : "Chats", value: state.conversations.length, bg: "var(--tint-rose-bg)", fg: "var(--tint-rose-fg)", icon: NAV_ICONS.ask },
    { label: zh ? "日志" : "Runs", value: state.processingRuns.length, bg: "var(--tint-slate-bg)", fg: "var(--tint-slate-fg)", icon: NAV_ICONS.doctor },
  ];

  inner.innerHTML = `
    ${authBannerHtml()}
    <div class="page-head">
      <div>
        <h1 class="page-title" tabindex="-1">${zh ? "状态" : "Status"}</h1>
        <p class="page-subtitle">${zh ? "云端同步概览与模型配置" : "Cloud sync overview & model settings"}</p>
      </div>
    </div>
    <div class="stats-grid">
      ${kpis
        .map(
          (k, idx) => `
        <div class="stat-card stagger-card" style="--i:${idx};--stat-bg:${k.bg};--stat-fg:${k.fg};">
          <div class="stat-top">
            <span class="stat-label">${esc(k.label)}</span>
            <span class="stat-icon" aria-hidden="true">${k.icon}</span>
          </div>
          <div class="stat-value">${k.value}</div>
        </div>`
        )
        .join("")}
    </div>
    <div class="list-card card-padded stagger-card" style="--i:3">
      <div class="section-label">${zh ? "云端连接" : "Cloud Connection"}</div>
      <div class="f-datalist" role="list" aria-label="${zh ? "云端连接信息列表" : "Cloud connection details"}">
        <div class="f-datalist-row" role="listitem">
          <span class="f-datalist-key">${zh ? "项目 ID" : "projectId"}</span>
          <span class="f-datalist-val"><code>${esc(firebaseConfig.projectId)}</code></span>
        </div>
        <div class="f-datalist-row" role="listitem">
          <span class="f-datalist-key">${zh ? "数据库" : "database"}</span>
          <span class="f-datalist-val"><code>${esc(firebaseConfig.firestoreDatabaseId)}</code></span>
        </div>
        <div class="f-datalist-row" role="listitem">
          <span class="f-datalist-key">${zh ? "当前账号" : "account"}</span>
          <span class="f-datalist-val"><code>${esc(state.user ? state.user.email || state.user.uid : zh ? "未登录" : "signed out")}</code></span>
        </div>
      </div>
    </div>
    <div class="list-card card-padded stagger-card" style="--i:4">
      <div class="section-label">${zh ? "AI 增强（可选 · 仅存本地浏览器）" : "AI Synthesis (Optional · Browser only)"}</div>
      <form class="form-stack" id="gemini-cfg-form" style="margin-top:8px;">
        <div class="form-row">
          <div class="field"><label for="g-key">Gemini API Key</label><input class="input" type="password" id="g-key" value="${esc(state.geminiKey)}" placeholder="AIza..." autocomplete="off" /></div>
          <div class="field"><label for="g-model">${zh ? "模型" : "Model"}</label><input class="input" id="g-model" value="${esc(state.geminiModel)}" /></div>
        </div>
        <div class="form-actions"><button type="submit" class="btn btn-primary btn-sm">${zh ? "保存配置" : "Save"}</button></div>
      </form>
    </div>
    <a href="#/docs" class="guide-link-card stagger-card" style="--i:5">
      <div class="list-row-lead">
        <span class="type-icon-tile type-source" aria-hidden="true">${NAV_ICONS.docs}</span>
        <div>
          <div class="list-row-title">${zh ? "快速上手教程" : "Quickstart Guide"}</div>
          <div class="list-row-meta">${zh ? "三步了解文档导入、溯源问答与笔记沉淀" : "Learn ingestion, citations, and notes in 3 steps"}</div>
        </div>
      </div>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="color:var(--ink-3);flex-shrink:0;" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>
    </a>
  `;
  bindAuthBanner();
  document.getElementById("gemini-cfg-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    state.geminiKey = document.getElementById("g-key").value.trim();
    state.geminiModel = document.getElementById("g-model").value.trim() || "gemini-3.5-flash-lite";
    localStorage.setItem("doc-tor-gemini-key", state.geminiKey);
    localStorage.setItem("doc-tor-gemini-model", state.geminiModel);
    toast(zh ? "已保存 Gemini 配置" : "Saved Gemini config");
  });
}

function renderDocs(inner) {
  const zh = isZh();
  inner.innerHTML = `
    <div class="page-head">
      <div>
        <a href="#/doctor" class="back-link">← ${zh ? "状态" : "Status"}</a>
        <h1 class="page-title" tabindex="-1">${zh ? "教程" : "Guide"}</h1>
        <p class="page-subtitle">${zh ? "doc-tor 云原生知识库快速上手" : "Quickstart for doc-tor Cloud Native"}</p>
      </div>
    </div>
    <div class="list-card guide-card">
      <div class="guide-step">
        <span class="guide-num" style="--step-bg:var(--tint-blue-bg);--step-fg:var(--tint-blue-fg);">1</span>
        <p>${
          zh
            ? "点击右上角 <strong>登录</strong>（Google 登录），开启你的私有云端知识库，跨设备自动同步。"
            : "Click <strong>Sign in</strong> (Google) to open your private cloud workspace."
        }</p>
      </div>
      <div class="guide-step">
        <span class="guide-num" style="--step-bg:var(--tint-teal-bg);--step-fg:var(--tint-teal-fg);">2</span>
        <p>${
          zh
            ? "在 <strong>文档</strong> 或右上角 <strong>+</strong> 上传 <code>.md / .txt / .csv / .json / .html</code> 或粘贴文本；系统会自动分块、抽关系、生成笔记并留存完整处理时间线。"
            : "Upload or paste documents via <strong>+</strong>; doc-tor chunks, extracts entities, compiles notes, and logs every stage."
        }</p>
      </div>
      <div class="guide-step">
        <span class="guide-num" style="--step-bg:var(--tint-violet-bg);--step-fg:var(--tint-violet-fg);">3</span>
        <p>${
          zh
            ? "在 <strong>问答</strong> 中用中英文提问，点击句内 <code>[1]</code> 标签即可定位原文依据；如需 LLM 综合回答，可在 <strong>状态</strong> 填入自己的 Gemini API Key。"
            : "Ask questions in <strong>Ask</strong> and tap inline <code>[1]</code> pills to jump to sources; optionally add your Gemini API key in <strong>Status</strong>."
        }</p>
      </div>
    </div>
  `;
}

function inferFormat(filename = "") {
  const ext = filename.split(".").pop()?.toLowerCase() || "";
  if (ext === "csv") return "csv";
  if (ext === "json") return "json";
  if (ext === "html" || ext === "htm") return "html";
  if (ext === "txt") return "text";
  return "markdown";
}

function openAddDocDialog() {
  const zh = isZh();
  let chosenFormat = "markdown";
  openDialog(
    zh ? "添加文档" : "Add document",
    `<form class="form-stack" id="add-doc-form">
      <div class="field"><label>${zh ? "选择本地文件（可选）" : "Upload text file (optional)"}</label><input class="input" type="file" id="doc-file" accept=".md,.txt,.csv,.json,.html" /></div>
      <div class="field"><label>${zh ? "标题" : "Title"}</label><input class="input" id="doc-title" required maxlength="240" placeholder="${zh ? "例如：项目架构笔记" : "e.g. Architecture notes"}" /></div>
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
        chosenFormat = inferFormat(f.name);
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
        await ingestDocument({ title, content: body, format: chosenFormat, tags });
      });
    }
  );
}

function renderRoute(options = {}) {
  const inner = document.getElementById("page-inner");
  if (!inner) return;
  const s = state.route.section;
  if (s === "documents") renderDocuments(inner);
  else if (s === "wiki") renderWiki(inner);
  else if (s === "ontology") renderOntology(inner);
  else if (s === "doctor") renderDoctor(inner);
  else if (s === "docs") renderDocs(inner);
  else renderAsk(inner);

  if (options.animate) {
    inner.classList.remove("view-enter");
    void inner.offsetWidth;
    inner.classList.add("view-enter");
    window.scrollTo({ top: 0 });
  }
}

/* =====================================================================
   Global Event Wiring
   ===================================================================== */
window.addEventListener("hashchange", () => {
  state.route = parseHash();
  const update = () => {
    renderSidebar();
    renderMobileNav();
    renderRoute({ animate: !document.startViewTransition });
  };
  if (!document.startViewTransition) {
    update();
    document.querySelector(".page-title, .hero-title")?.focus({ preventScroll: true });
    return;
  }
  const transition = document.startViewTransition(update);
  transition.finished.finally(() => {
    document.querySelector(".page-title, .hero-title")?.focus({ preventScroll: true });
  });
});

window.addEventListener(
  "scroll",
  () => {
    document.getElementById("topbar")?.classList.toggle("is-scrolled", window.scrollY > 8);
  },
  { passive: true }
);

window.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    navTo("/ask");
    setTimeout(() => document.getElementById("ask-textarea")?.focus(), 80);
  }
});

const allDialogs = document.querySelectorAll("dialog");
const supportsClosedBy = "closedBy" in HTMLDialogElement.prototype;
const isOutsideDialog = (e, dialog) => {
  const r = dialog.getBoundingClientRect();
  return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
};

for (const dlg of allDialogs) {
  dlg.addEventListener("cancel", (e) => {
    e.preventDefault();
    closeTopLayer(dlg);
  });
  dlg.addEventListener("close", () => {
    dlg.returnValue = "";
    if (dlg.id === "signin-dialog" && !state.user) {
      state.authBusy = false;
      resolvePendingAuth(null);
    }
    if (dlg.id === "account-dialog") {
      state.accountEditingName = false;
    }
  });
  if (!supportsClosedBy && dlg.getAttribute("closedby") === "any") {
    let pressedOutside = false;
    dlg.addEventListener("pointerdown", (e) => {
      pressedOutside = isOutsideDialog(e, dlg);
    });
    dlg.addEventListener("pointerup", (e) => {
      if (pressedOutside && isOutsideDialog(e, dlg)) closeTopLayer(dlg);
    });
  }
}

document.addEventListener("click", (e) => {
  const closeId = e.target.closest?.("[data-close-dialog]")?.dataset?.closeDialog;
  if (closeId) {
    const dlg = document.getElementById(closeId);
    if (dlg) closeTopLayer(dlg);
  }
});

document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
  applyTheme(state.theme === "dark" ? "light" : "dark");
  if (document.getElementById("account-dialog")?.open) renderAccountDialogBody();
});
document.getElementById("lang-toggle-btn")?.addEventListener("click", () => {
  applyLang(isZh() ? "en" : "zh-CN");
  if (document.getElementById("signin-dialog")?.open) renderSignInDialogBody();
  if (document.getElementById("account-dialog")?.open) renderAccountDialogBody();
  if (document.getElementById("signout-dialog")?.open) renderSignOutDialogBody();
});
document.getElementById("topbar-add-btn")?.addEventListener("click", openAddDocDialog);
document.getElementById("search-trigger-btn")?.addEventListener("click", () => {
  navTo("/ask");
  setTimeout(() => document.getElementById("ask-textarea")?.focus(), 80);
});

applyTheme(state.theme);
applyLang(state.lang);
