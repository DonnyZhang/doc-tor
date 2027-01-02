/**
 * Pure formatting and Markdown rendering utilities (zero Vue/DOM side effects).
 */

export function escapeHtml(input: unknown): string {
  return String(input ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return "-";
  return String(iso).replace("T", " ").slice(0, 16);
}

export function formatDurationMs(ms?: number | null): string {
  if (ms === undefined || ms === null || Number.isNaN(ms)) return "-";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

export function parseTagsCsv(raw: string): string[] {
  return raw
    .split(/[,，]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function formatPropertyValue(val: unknown): string {
  if (val === null || val === undefined || val === "") return "-";
  if (typeof val === "string") return val;
  if (typeof val === "number" || typeof val === "boolean") return String(val);
  if (Array.isArray(val)) {
    if (val.length === 0) return "-";
    const allPrimitive = val.every(
      (item) =>
        item === null ||
        item === undefined ||
        typeof item === "string" ||
        typeof item === "number" ||
        typeof item === "boolean",
    );
    if (allPrimitive) {
      return (
        val
          .filter((item) => item !== null && item !== undefined && item !== "")
          .map((item) => String(item))
          .join(", ") || "-"
      );
    }
    try {
      return JSON.stringify(val);
    } catch {
      return "[array]";
    }
  }
  if (typeof val === "object") {
    const rec = val as Record<string, unknown>;
    if ("raw" in rec && rec.raw !== undefined && "slot" in rec && Object.keys(rec).length <= 4) {
      return formatPropertyValue(rec.raw);
    }
    if (Object.keys(rec).length === 0) return "-";
    try {
      return JSON.stringify(rec);
    } catch {
      return "[object]";
    }
  }
  return String(val);
}

export function getDocTags(
  doc?: { tags?: unknown; metadata?: Record<string, unknown> | null } | null,
): string[] {
  if (!doc) return [];
  const raw =
    Array.isArray(doc.tags) && doc.tags.length > 0 ? doc.tags : doc.metadata?.tags;
  if (Array.isArray(raw)) {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const item of raw) {
      const tag = String(item ?? "").trim();
      if (tag && !seen.has(tag)) {
        seen.add(tag);
        out.push(tag);
      }
    }
    return out;
  }
  if (typeof raw === "string" && raw.trim()) {
    return parseTagsCsv(raw);
  }
  return [];
}

export async function copyToClipboard(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Fall back to hidden textarea copy when Clipboard API rejects
    }
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  ta.style.pointerEvents = "none";
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
  } finally {
    ta.remove();
  }
}

function decodeBasicEntities(escaped: string): string {
  return escaped
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

const GDRIVE_IMAGE_URI_RE = /^gdrive:\/\/file\/([A-Za-z0-9_-]{8,128})$/;

/**
 * 校验并提取私有 Google Drive 图片引用中的 file_id。
 * 仅允许严格匹配 gdrive://file/<id> 的格式，拒绝控制字符与空白。
 */
export function extractGdriveImageFileId(raw: unknown): string | null {
  const trimmed = String(raw ?? "").trim();
  if (!trimmed || /[\u0000-\u001f\u007f\s]/.test(trimmed)) return null;
  const match = trimmed.match(GDRIVE_IMAGE_URI_RE);
  return match?.[1] ?? null;
}

/**
 * Strictly validate a link or image URL.
 * Allows only http:, https:, or relative #/ wiki hash routes (when allowed).
 */
export function sanitizeUrl(raw: unknown, allowRelativeHash = true): string {
  const trimmed = String(raw ?? "").trim();
  if (!trimmed) return "";
  // Reject control characters and embedded whitespace (blocks java\tscript:, etc.)
  if (/[\u0000-\u001f\u007f\s]/.test(trimmed)) return "";
  if (allowRelativeHash && trimmed.startsWith("#/")) {
    return trimmed;
  }
  if (!/^https?:\/\//i.test(trimmed)) return "";
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return trimmed;
    }
  } catch {
    return "";
  }
  return "";
}

function renderEmphasis(text: string): string {
  let out = text;
  out = out.replace(/~~([^\s~](?:.*?[^\s~])?)~~/g, "<del>$1</del>");
  out = out.replace(/\*\*\*([^\s*](?:.*?[^\s*])?)\*\*\*/g, "<strong><em>$1</em></strong>");
  out = out.replace(/\*\*([^\s*](?:.*?[^\s*])?)\*\*/g, "<strong>$1</strong>");
  out = out.replace(
    /(^|[^A-Za-z0-9_])__([^\s_](?:.*?[^\s_])?)__(?=$|[^A-Za-z0-9_])/g,
    "$1<strong>$2</strong>",
  );
  out = out.replace(/\*([^\s*](?:.*?[^\s*])?)\*/g, "<em>$1</em>");
  out = out.replace(
    /(^|[^A-Za-z0-9_])_([^\s_](?:.*?[^\s_])?)_(?=$|[^A-Za-z0-9_])/g,
    "$1<em>$2</em>",
  );
  return out;
}

function trimAutolinkTrailing(candidate: string): { url: string; trailing: string } {
  let url = candidate;
  let trailing = "";
  while (url.length > 0) {
    const ch = url[url.length - 1];
    if (/[.,;:!?'"，。；：！？、」』）》】”’]/.test(ch)) {
      trailing = ch + trailing;
      url = url.slice(0, -1);
      continue;
    }
    if (ch === ")") {
      const openCount = (url.match(/\(/g) ?? []).length;
      const closeCount = (url.match(/\)/g) ?? []).length;
      if (closeCount > openCount) {
        trailing = ch + trailing;
        url = url.slice(0, -1);
        continue;
      }
    }
    break;
  }
  return { url, trailing };
}

function renderInlineMarkdown(text: string): string {
  // Strip private-use sentinel characters so raw input cannot forge internal tokens
  let out = escapeHtml(text).replace(/[\uE000\uE001]/g, "");
  const codeTokens: Array<{ html: string; raw: string }> = [];
  const linkTokens: string[] = [];

  const pushLinkToken = (html: string): string => {
    const idx = linkTokens.length;
    linkTokens.push(html);
    return `\uE000L${idx}\uE001`;
  };

  const resolveAlt = (rawAlt: string): string =>
    rawAlt.replace(/\uE000C(\d+)\uE001/g, (_m, i: string) => codeTokens[Number(i)]?.raw ?? "");

  // 1. Protect inline `code` spans first so emphasis/link regexes cannot corrupt code
  out = out.replace(/``([^`]+(?:`[^`]+)*)``|`([^`]+)`/g, (_match, dbl?: string, sng?: string) => {
    const inner = dbl ?? sng ?? "";
    const idx = codeTokens.length;
    codeTokens.push({ html: `<code>${inner}</code>`, raw: inner });
    return `\uE000C${idx}\uE001`;
  });

  // 2. Linked images: [![alt](img_url)](link_url)
  out = out.replace(
    /\[!\[([^\]]*)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)/g,
    (_match, alt: string, rawImgUrl: string, rawLinkUrl: string) => {
      const decodedImgUrl = decodeBasicEntities(rawImgUrl);
      const gdriveFileId = extractGdriveImageFileId(decodedImgUrl);
      const safeImg = gdriveFileId ? "" : sanitizeUrl(decodedImgUrl, false);
      const safeLink = sanitizeUrl(decodeBasicEntities(rawLinkUrl), true);
      const cleanAlt = resolveAlt(alt);
      if (gdriveFileId || safeImg) {
        const imgHtml = gdriveFileId
          ? `<img class="f-md-img" data-gdrive-file-id="${escapeHtml(gdriveFileId)}" alt="${cleanAlt}" loading="lazy" decoding="async" />`
          : `<img class="f-md-img" src="${escapeHtml(safeImg)}" alt="${cleanAlt}" loading="lazy" decoding="async" referrerpolicy="no-referrer" />`;
        if (!safeLink) return pushLinkToken(imgHtml);
        if (safeLink.startsWith("#/")) {
          return pushLinkToken(`<a class="f-wikilink" href="${escapeHtml(safeLink)}">${imgHtml}</a>`);
        }
        return pushLinkToken(
          `<a href="${escapeHtml(safeLink)}" target="_blank" rel="noopener noreferrer">${imgHtml}</a>`,
        );
      }
      if (safeLink) {
        const label = cleanAlt || escapeHtml(safeLink);
        if (safeLink.startsWith("#/")) {
          return pushLinkToken(`<a class="f-wikilink" href="${escapeHtml(safeLink)}">${label}</a>`);
        }
        return pushLinkToken(
          `<a href="${escapeHtml(safeLink)}" target="_blank" rel="noopener noreferrer">${label}</a>`,
        );
      }
      return cleanAlt;
    },
  );

  // 3. Inline images: ![alt](img_url)
  out = out.replace(
    /!\[([^\]]*)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)/g,
    (_match, alt: string, rawImgUrl: string) => {
      const decodedImgUrl = decodeBasicEntities(rawImgUrl);
      const gdriveFileId = extractGdriveImageFileId(decodedImgUrl);
      const cleanAlt = resolveAlt(alt);
      if (gdriveFileId) {
        return pushLinkToken(
          `<img class="f-md-img" data-gdrive-file-id="${escapeHtml(gdriveFileId)}" alt="${cleanAlt}" loading="lazy" decoding="async" />`,
        );
      }
      const safeImg = sanitizeUrl(decodedImgUrl, false);
      if (!safeImg) return cleanAlt;
      return pushLinkToken(
        `<img class="f-md-img" src="${escapeHtml(safeImg)}" alt="${cleanAlt}" loading="lazy" decoding="async" referrerpolicy="no-referrer" />`,
      );
    },
  );

  // 4. Obsidian [[slug|Label]] and [[slug]] wikilinks
  out = out.replace(
    /\[\[([^\]|]+?)(?:\|([^\]]+?))?\]\]/g,
    (_match, rawSlug: string, rawLabel?: string) => {
      const cleanSlug = decodeBasicEntities(rawSlug.trim())
        .split("#")[0]
        .replace(/\.md$/i, "")
        .trim();
      const displayLabel = renderEmphasis((rawLabel ?? rawSlug).trim());
      if (cleanSlug) {
        return pushLinkToken(
          `<a class="f-wikilink" href="#/wiki?slug=${escapeHtml(encodeURIComponent(cleanSlug))}">${displayLabel}</a>`,
        );
      }
      return pushLinkToken(`<span class="f-wikilink">${displayLabel}</span>`);
    },
  );

  // 5. Markdown links: [label](url) with strict URL validation
  out = out.replace(
    /\[([^\]]+)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)/g,
    (_match, label: string, rawUrl: string) => {
      const safeUrl = sanitizeUrl(decodeBasicEntities(rawUrl), true);
      const renderedLabel = renderEmphasis(label);
      if (!safeUrl) return renderedLabel;
      if (safeUrl.startsWith("#/")) {
        return pushLinkToken(`<a class="f-wikilink" href="${escapeHtml(safeUrl)}">${renderedLabel}</a>`);
      }
      return pushLinkToken(
        `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer">${renderedLabel}</a>`,
      );
    },
  );

  // 6. Autolink bare http(s):// URLs outside code, tags, and existing links
  out = out.replace(
    /https?:\/\/(?:&(?!lt;|gt;|quot;|#39;)|[^\s&<>"'\uE000\uE001\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef“”‘’])+/gi,
    (match) => {
      const { url, trailing } = trimAutolinkTrailing(match);
      const safeUrl = sanitizeUrl(decodeBasicEntities(url), false);
      if (!safeUrl) return match;
      return `${pushLinkToken(
        `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(safeUrl)}</a>`,
      )}${trailing}`;
    },
  );

  // 7. Emphasis on prose outside code & links
  out = renderEmphasis(out);

  // 8. Restore protected link tokens first (bounded passes for nested image-in-link), then code tokens
  for (let pass = 0; pass < 4 && out.includes("\uE000L"); pass += 1) {
    out = out.replace(/\uE000L(\d+)\uE001/g, (_m, i: string) => linkTokens[Number(i)] ?? "");
  }
  out = out.replace(/\uE000C(\d+)\uE001/g, (_m, i: string) => codeTokens[Number(i)]?.html ?? "");
  return out;
}

function stripYamlFrontmatter(raw: string): string {
  if (!raw.startsWith("---\n")) return raw;
  const closeIdx = raw.indexOf("\n---", 4);
  if (closeIdx === -1) return raw;
  const afterClose = raw.slice(closeIdx + 4);
  if (afterClose !== "" && !afterClose.startsWith("\n") && !/^[ \t]*\n/.test(afterClose)) {
    return raw;
  }
  const block = raw.slice(4, closeIdx);
  const firstLine = block.split("\n")[0] ?? "";
  if (!/^[A-Za-z_][A-Za-z0-9_.-]*\s*:/.test(firstLine)) {
    return raw;
  }
  return afterClose.replace(/^[ \t]*\n?/, "");
}

function splitTableCells(row: string): string[] {
  const trimmed = row.trim().replace(/^\|/, "").replace(/\|$/, "");
  const cells: string[] = [];
  let cur = "";
  let inCode = false;
  let wikiDepth = 0;

  for (let idx = 0; idx < trimmed.length; idx += 1) {
    const ch = trimmed[idx];
    const next = trimmed[idx + 1];
    if (ch === "\\" && next === "|") {
      cur += "|";
      idx += 1;
      continue;
    }
    if (ch === "`") {
      inCode = !inCode;
      cur += ch;
      continue;
    }
    if (!inCode) {
      if (ch === "[" && next === "[") {
        wikiDepth += 1;
        cur += "[[";
        idx += 1;
        continue;
      }
      if (ch === "]" && next === "]" && wikiDepth > 0) {
        wikiDepth -= 1;
        cur += "]]";
        idx += 1;
        continue;
      }
      if (ch === "|" && wikiDepth === 0) {
        cells.push(cur.trim());
        cur = "";
        continue;
      }
    }
    cur += ch;
  }
  cells.push(cur.trim());
  return cells;
}

function renderCodeBlock(lang: string, lines: string[]): string {
  const cleanLang = lang.trim();
  const body = `<pre><code>${escapeHtml(lines.join("\n"))}</code></pre>`;
  if (cleanLang) {
    return `<div class="f-md-codeblock"><div class="f-md-code-head"><span>${escapeHtml(cleanLang)}</span></div>${body}</div>`;
  }
  return `<div class="f-md-codeblock">${body}</div>`;
}

function renderStandaloneImage(trimmed: string): string | null {
  const linkedMatch = trimmed.match(
    /^\[!\[([^\]]*)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)$/,
  );
  if (linkedMatch) {
    const decodedImgUrl = decodeBasicEntities(linkedMatch[2]);
    const gdriveFileId = extractGdriveImageFileId(decodedImgUrl);
    const safeImg = gdriveFileId ? "" : sanitizeUrl(decodedImgUrl, false);
    if (!gdriveFileId && !safeImg) return null;
    const safeLink = sanitizeUrl(decodeBasicEntities(linkedMatch[3]), true);
    const imgHtml = gdriveFileId
      ? `<img data-gdrive-file-id="${escapeHtml(gdriveFileId)}" alt="${escapeHtml(linkedMatch[1])}" loading="lazy" decoding="async" />`
      : `<img src="${escapeHtml(safeImg)}" alt="${escapeHtml(linkedMatch[1])}" loading="lazy" decoding="async" referrerpolicy="no-referrer" />`;
    if (!safeLink) {
      return `<figure class="f-md-figure">${imgHtml}</figure>`;
    }
    const anchor = safeLink.startsWith("#/")
      ? `<a class="f-wikilink" href="${escapeHtml(safeLink)}">${imgHtml}</a>`
      : `<a href="${escapeHtml(safeLink)}" target="_blank" rel="noopener noreferrer">${imgHtml}</a>`;
    return `<figure class="f-md-figure">${anchor}</figure>`;
  }

  const imgMatch = trimmed.match(/^!\[([^\]]*)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)$/);
  if (imgMatch) {
    const decodedImgUrl = decodeBasicEntities(imgMatch[2]);
    const gdriveFileId = extractGdriveImageFileId(decodedImgUrl);
    if (gdriveFileId) {
      return `<figure class="f-md-figure"><img data-gdrive-file-id="${escapeHtml(gdriveFileId)}" alt="${escapeHtml(imgMatch[1])}" loading="lazy" decoding="async" /></figure>`;
    }
    const safeImg = sanitizeUrl(decodedImgUrl, false);
    if (!safeImg) return null;
    return `<figure class="f-md-figure"><img src="${escapeHtml(safeImg)}" alt="${escapeHtml(imgMatch[1])}" loading="lazy" decoding="async" referrerpolicy="no-referrer" /></figure>`;
  }
  return null;
}

function renderMarkdownBlocks(lines: string[]): string {
  const out: string[] = [];
  let inCode = false;
  let fenceChar = "";
  let fenceLen = 0;
  let codeLang = "";
  let codeLines: string[] = [];
  let listType: "ul" | "ol" | null = null;
  let paraLines: string[] = [];

  const flushPara = () => {
    if (!paraLines.length) return;
    out.push(`<p>${paraLines.map((l) => renderInlineMarkdown(l)).join("<br />")}</p>`);
    paraLines = [];
  };

  const closeList = () => {
    if (listType) {
      out.push(`</${listType}>`);
      listType = null;
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];

    if (inCode) {
      const closeRe = new RegExp(`^\\s{0,3}${fenceChar === "`" ? "`" : "~"}{${fenceLen},}\\s*$`);
      if (closeRe.test(line)) {
        out.push(renderCodeBlock(codeLang, codeLines));
        inCode = false;
        fenceChar = "";
        fenceLen = 0;
        codeLang = "";
        codeLines = [];
      } else {
        codeLines.push(line);
      }
      continue;
    }

    const fenceOpen = line.match(/^\s{0,3}(`{3,}|~{3,})\s*([^\s`~]*).*$/);
    if (fenceOpen) {
      flushPara();
      closeList();
      inCode = true;
      fenceChar = fenceOpen[1][0];
      fenceLen = fenceOpen[1].length;
      codeLang = fenceOpen[2] ?? "";
      codeLines = [];
      continue;
    }

    // Markdown pipe table -> Fluent Data List (zero <table>, zero inline styles)
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
    ) {
      flushPara();
      closeList();
      const headers = splitTableCells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim() !== "") {
        rows.push(splitTableCells(lines[i]));
        i += 1;
      }
      i -= 1;

      const cols = Math.min(Math.max(headers.length, 1), 6);
      const colClass = `f-md-cols-${cols}`;
      out.push(`<div class="f-datalist f-md-datalist" role="list">`);
      out.push(
        `<div class="f-datalist-head ${colClass}">${headers
          .map((h) => `<div class="f-datalist-hcell">${renderInlineMarkdown(h)}</div>`)
          .join("")}</div>`,
      );
      for (const r of rows) {
        out.push(
          `<div class="f-datalist-row ${colClass}" role="listitem">${headers
            .map(
              (h, idx) =>
                `<div class="f-datalist-cell" data-label="${escapeHtml(h)}">${renderInlineMarkdown(r[idx] ?? "-")}</div>`,
            )
            .join("")}</div>`,
        );
      }
      out.push("</div>");
      continue;
    }

    const trimmed = line.trim();
    if (!trimmed) {
      flushPara();
      closeList();
      continue;
    }

    // Horizontal rule
    if (/^\s{0,3}([-*_])(?:[ \t]*\1){2,}\s*$/.test(line)) {
      flushPara();
      closeList();
      out.push(`<hr class="f-md-hr" />`);
      continue;
    }

    // ATX Heading
    const headingMatch = line.match(/^\s{0,3}(#{1,6})\s+(.+?)\s*#*$/);
    if (headingMatch) {
      flushPara();
      closeList();
      const level = headingMatch[1].length;
      out.push(`<h${level}>${renderInlineMarkdown(headingMatch[2])}</h${level}>`);
      continue;
    }

    // Blockquote (merge consecutive lines and support nested/multi-paragraph quotes)
    if (/^\s{0,3}>/.test(line)) {
      flushPara();
      closeList();
      const quoteLines: string[] = [];
      while (i < lines.length && /^\s{0,3}>/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s{0,3}> ?/, ""));
        i += 1;
      }
      i -= 1;
      out.push(`<blockquote>${renderMarkdownBlocks(quoteLines)}</blockquote>`);
      continue;
    }

    // Standalone image or linked image
    const standaloneImg = renderStandaloneImage(trimmed);
    if (standaloneImg) {
      flushPara();
      closeList();
      out.push(standaloneImg);
      continue;
    }

    // Task list item
    const taskMatch = line.match(/^\s*[-*+]\s+\[([ xX])\]\s+(.+)$/);
    if (taskMatch) {
      flushPara();
      if (listType !== "ul") {
        closeList();
        listType = "ul";
        out.push("<ul>");
      }
      const checked = taskMatch[1].toLowerCase() === "x";
      const cls = checked ? "f-md-checkbox is-checked" : "f-md-checkbox";
      const label = checked ? "已完成" : "未完成";
      const mark = checked ? "✓" : "";
      out.push(
        `<li class="f-md-task"><span class="${cls}" role="img" aria-label="${label}">${mark}</span><span class="f-md-task-text">${renderInlineMarkdown(taskMatch[2])}</span></li>`,
      );
      continue;
    }

    // Unordered list item
    const ulMatch = line.match(/^\s*[-*+]\s+(.+)$/);
    if (ulMatch) {
      flushPara();
      if (listType !== "ul") {
        closeList();
        listType = "ul";
        out.push("<ul>");
      }
      out.push(`<li>${renderInlineMarkdown(ulMatch[1])}</li>`);
      continue;
    }

    // Ordered list item
    const olMatch = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (olMatch) {
      flushPara();
      if (listType !== "ol") {
        closeList();
        listType = "ol";
        out.push("<ol>");
      }
      out.push(`<li>${renderInlineMarkdown(olMatch[1])}</li>`);
      continue;
    }

    closeList();
    paraLines.push(line);
  }

  flushPara();
  closeList();
  if (inCode) {
    out.push(renderCodeBlock(codeLang, codeLines));
  }
  return out.join("\n");
}

/**
 * Lightweight, safe Markdown-to-HTML renderer.
 * Escapes all raw HTML, strictly validates URLs, and renders pipe tables
 * as Fluent Data Lists (zero <table> elements, zero inline styles).
 */
export function renderMarkdown(md: string): string {
  const normalized = String(md ?? "").replace(/\r\n?/g, "\n");
  const stripped = stripYamlFrontmatter(normalized);
  return renderMarkdownBlocks(stripped.split("\n"));
}
