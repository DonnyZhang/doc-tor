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

function renderInlineMarkdown(text: string): string {
  let out = escapeHtml(text);
  const codeTokens: string[] = [];
  const linkTokens: string[] = [];

  // 1. Protect inline `code` spans first so emphasis/link regexes cannot corrupt code containing `*` or `[[...]]`
  out = out.replace(/`([^`]+)`/g, (_match, code: string) => {
    const idx = codeTokens.length;
    codeTokens.push(`<code>${code}</code>`);
    return `\uE000C${idx}\uE001`;
  });

  // 2. Render Obsidian [[slug|Label]] and [[slug]] wikilinks into protected tokens
  out = out.replace(/\[\[([^\]|]+?)(?:\|([^\]]+?))?\]\]/g, (_match, rawSlug: string, rawLabel?: string) => {
    const cleanSlug = decodeBasicEntities(rawSlug.trim())
      .split("#")[0]
      .replace(/\.md$/i, "")
      .trim();
    const displayLabel = (rawLabel ?? rawSlug).trim();
    const idx = linkTokens.length;
    if (cleanSlug) {
      linkTokens.push(
        `<a class="f-wikilink" href="#/wiki?slug=${encodeURIComponent(cleanSlug)}">${displayLabel}</a>`,
      );
    } else {
      linkTokens.push(`<span class="f-wikilink">${displayLabel}</span>`);
    }
    return `\uE000L${idx}\uE001`;
  });

  // 3. Render external Markdown links into protected tokens so URLs with `*` are never corrupted
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, (_match, label: string, url: string) => {
    const idx = linkTokens.length;
    linkTokens.push(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`);
    return `\uE000L${idx}\uE001`;
  });

  // 4. Emphasis on prose outside code & links
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");

  // 5. Restore protected link tokens first, then inline code tokens (supports code inside link labels)
  out = out.replace(/\uE000L(\d+)\uE001/g, (_m, i: string) => linkTokens[Number(i)] ?? "");
  out = out.replace(/\uE000C(\d+)\uE001/g, (_m, i: string) => codeTokens[Number(i)] ?? "");
  return out;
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

/**
 * Lightweight Markdown-to-HTML renderer.
 * Pipe tables are rendered as Fluent Data Lists (zero <table> elements).
 */
export function renderMarkdown(md: string): string {
  const lines = String(md ?? "").replace(/\r\n/g, "\n").split("\n");
  const out: string[] = [];
  let inCode = false;
  let codeLines: string[] = [];
  let listType: "ul" | "ol" | null = null;

  const closeList = () => {
    if (listType) {
      out.push(`</${listType}>`);
      listType = null;
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];

    if (line.trim().startsWith("```")) {
      closeList();
      if (!inCode) {
        inCode = true;
        codeLines = [];
      } else {
        out.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
        inCode = false;
      }
      continue;
    }

    if (inCode) {
      codeLines.push(line);
      continue;
    }

    // Markdown pipe table -> Fluent Data List (no <table>)
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
    ) {
      closeList();
      const headers = splitTableCells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim() !== "") {
        rows.push(splitTableCells(lines[i]));
        i += 1;
      }
      i -= 1;

      const cols = Math.max(headers.length, 1);
      const gridStyle = `grid-template-columns: repeat(${cols}, minmax(0, 1fr))`;
      out.push(`<div class="f-datalist f-md-datalist" role="list">`);
      out.push(
        `<div class="f-datalist-head" style="${gridStyle}">${headers
          .map((h) => `<div class="f-datalist-hcell">${renderInlineMarkdown(h)}</div>`)
          .join("")}</div>`,
      );
      for (const r of rows) {
        out.push(
          `<div class="f-datalist-row" role="listitem" style="${gridStyle}">${headers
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

    if (!line.trim()) {
      closeList();
      continue;
    }

    const headingMatch = line.match(/^(#{1,6})\s+(.+)$/);
    if (headingMatch) {
      closeList();
      const level = headingMatch[1].length;
      out.push(`<h${level}>${renderInlineMarkdown(headingMatch[2])}</h${level}>`);
      continue;
    }

    if (line.startsWith("> ")) {
      closeList();
      out.push(`<blockquote>${renderInlineMarkdown(line.slice(2))}</blockquote>`);
      continue;
    }

    const ulMatch = line.match(/^\s*[-*]\s+(.+)$/);
    if (ulMatch) {
      if (listType !== "ul") {
        closeList();
        listType = "ul";
        out.push("<ul>");
      }
      out.push(`<li>${renderInlineMarkdown(ulMatch[1])}</li>`);
      continue;
    }

    const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
    if (olMatch) {
      if (listType !== "ol") {
        closeList();
        listType = "ol";
        out.push("<ol>");
      }
      out.push(`<li>${renderInlineMarkdown(olMatch[1])}</li>`);
      continue;
    }

    closeList();
    out.push(`<p>${renderInlineMarkdown(line)}</p>`);
  }

  closeList();
  if (inCode) {
    out.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
  }
  return out.join("\n");
}
