"""Canonical Markdown normalization and export helpers for all ingested documents."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_OPEN_FENCE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
_H1_LINE_RE = re.compile(r"^#[ \t]+\S")
_META_BULLET_RE = re.compile(r"^[-*][ \t]+[^:\n]{1,32}:[ \t]*.+$")
_HR_LINE_RE = re.compile(r"^-{3,}[ \t]*$")

_EXISTING_AUTHOR_RE = re.compile(r"(?im)^(?:[-*]\s*)?author\s*:")
_EXISTING_SOURCE_RE = re.compile(r"(?im)^(?:[-*]\s*)?source\s*:")
_EXISTING_PUBLISHED_RE = re.compile(r"(?im)^(?:[-*]\s*)?published(?:\s+time)?\s*:")

_SHARED_SOURCE_TYPES = frozenset(
    {"x_post", "x_article", "x_thread", "wechat_article", "url", "shared"}
)
_SHARED_TAGS = frozenset({"x-post", "x-article", "wechat-article", "shared"})


def strip_invisible_and_normalize_newlines(text: str) -> str:
    """Normalize CRLF/CR line endings to LF and strip invisible zero-width characters."""
    if not text:
        return ""
    return _ZERO_WIDTH_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def safe_http_url(raw: Any) -> str:
    """Return a cleaned http(s) URL string, or empty string if missing or unsafe."""
    if not isinstance(raw, str):
        return ""
    cleaned = _ZERO_WIDTH_RE.sub("", raw).strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    return cleaned


def _format_markdown_url_target(url: str) -> str:
    return url.replace("(", "%28").replace(")", "%29")


def _clean_single_line(raw: Any) -> str:
    if raw is None:
        return ""
    text = strip_invisible_and_normalize_newlines(str(raw))
    return re.sub(r"\s+", " ", text).strip()


def _normalize_body(content: str) -> str:
    """Normalize whitespace outside fenced code blocks while preserving fences verbatim."""
    cleaned = strip_invisible_and_normalize_newlines(content)
    if not cleaned:
        return ""

    out_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    blank_run = 0

    for line in cleaned.split("\n"):
        if not in_fence:
            open_match = _OPEN_FENCE_RE.match(line)
            if open_match:
                marker, info = open_match.group(1), open_match.group(2)
                if not (marker[0] == "`" and "`" in info):
                    in_fence = True
                    fence_char = marker[0]
                    fence_len = len(marker)
                    blank_run = 0
                    out_lines.append(line.rstrip(" \t"))
                    continue
            trimmed = line.rstrip(" \t")
            if trimmed == "":
                blank_run += 1
                if blank_run == 1:
                    out_lines.append("")
            else:
                blank_run = 0
                out_lines.append(trimmed)
        else:
            close_pattern = rf"^[ ]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            if re.match(close_pattern, line):
                in_fence = False
                fence_char = ""
                fence_len = 0
                blank_run = 0
                out_lines.append(line.rstrip(" \t"))
            else:
                out_lines.append(line)

    while out_lines and out_lines[0] == "":
        out_lines.pop(0)
    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    return "\n".join(out_lines)


def _extract_missing_meta_lines(
    metadata: dict[str, Any] | None,
    head_text: str,
) -> list[str]:
    if not metadata:
        return []
    lines: list[str] = []

    author = _clean_single_line(metadata.get("author"))
    if author and not _EXISTING_AUTHOR_RE.search(head_text):
        lines.append(f"- Author: {author}")

    source_url = safe_http_url(metadata.get("source_url"))
    if source_url and not _EXISTING_SOURCE_RE.search(head_text):
        safe_target = _format_markdown_url_target(source_url)
        lines.append(f"- Source: [{source_url}]({safe_target})")

    published = _clean_single_line(metadata.get("published_time"))
    if published and not _EXISTING_PUBLISHED_RE.search(head_text):
        lines.append(f"- Published: {published}")

    return lines


def _inject_meta_into_existing_block(rest: str, meta_lines: list[str]) -> str | None:
    """If rest starts with a metadata bullet block ending in '---', merge meta_lines into it."""
    lines = rest.split("\n")
    bullet_end = -1
    hr_idx = -1
    non_empty_seen = 0
    for idx, line in enumerate(lines[:14]):
        stripped = line.strip()
        if not stripped:
            continue
        if _META_BULLET_RE.match(stripped):
            bullet_end = idx
            non_empty_seen += 1
            continue
        if _HR_LINE_RE.match(stripped) and bullet_end >= 0:
            hr_idx = idx
            break
        break
    if hr_idx < 0 or non_empty_seen == 0:
        return None
    before = lines[: bullet_end + 1]
    after = lines[hr_idx:]
    return "\n".join([*before, *meta_lines, "", *after])


def should_ensure_heading(fmt: str, metadata: dict[str, Any] | None) -> bool:
    """Return True when ingestion should wrap text with a heading and metadata block."""
    if (fmt or "").lower() == "text":
        return True
    if not metadata:
        return False
    if _clean_single_line(metadata.get("author")):
        return True
    if safe_http_url(metadata.get("source_url")):
        return True
    if _clean_single_line(metadata.get("published_time")):
        return True
    source_type = str(metadata.get("source_type") or "").strip().lower()
    if source_type in _SHARED_SOURCE_TYPES:
        return True
    content_kind = str(metadata.get("content_kind") or "").strip().lower()
    if content_kind.startswith(("x_", "wechat_")):
        return True
    raw_tags = metadata.get("tags")
    if isinstance(raw_tags, list):
        return any(str(t).strip().lower() in _SHARED_TAGS for t in raw_tags)
    return False


def normalize_to_markdown(
    content: str,
    *,
    title: str = "",
    fmt: str = "markdown",
    metadata: dict[str, Any] | None = None,
    ensure_heading: bool = True,
) -> str:
    """Normalize document text into clean canonical Markdown.

    - Converts CRLF/CR line endings to LF and strips invisible zero-width characters.
    - Preserves fenced code blocks (```` ``` ```` / `~~~`) verbatim.
    - Outside fences, trims trailing horizontal spaces and collapses 3+ newlines to a
      single blank line.
    - When ``ensure_heading=True``, prepends ``# {title}`` if the body does not start
      with an ATX H1 heading, and attaches compact ``Author`` / ``Source`` / ``Published``
      metadata bullets (when non-empty, safe http(s) for URLs, and absent from the first
      12 lines of the body), separated from the body by ``---``.
    """
    _ = fmt  # Reserved for future format-specific normalization rules.
    body = _normalize_body(content)
    if not ensure_heading:
        return body

    clean_title = _clean_single_line(title)
    head_text = "\n".join(body.split("\n")[:12])
    meta_lines = _extract_missing_meta_lines(metadata, head_text)
    has_h1 = bool(body and _H1_LINE_RE.match(body.split("\n", 1)[0]))

    if not meta_lines:
        if has_h1:
            return body
        if clean_title:
            return f"# {clean_title}\n\n{body}" if body else f"# {clean_title}"
        return body

    meta_block = "\n".join(meta_lines)
    if has_h1:
        parts = body.split("\n", 1)
        h1_line = parts[0]
        rest = parts[1].lstrip("\n") if len(parts) > 1 else ""
        if not rest:
            return f"{h1_line}\n\n{meta_block}"
        merged = _inject_meta_into_existing_block(rest, meta_lines)
        if merged is not None:
            return f"{h1_line}\n\n{merged}"
        return f"{h1_line}\n\n{meta_block}\n\n---\n\n{rest}"

    heading_prefix = f"# {clean_title}\n\n" if clean_title else ""
    if body:
        return f"{heading_prefix}{meta_block}\n\n---\n\n{body}"
    return f"{heading_prefix}{meta_block}"


def build_document_markdown_export(
    title: str,
    markdown: str,
    metadata: dict[str, Any] | None = None,
    fmt: str = "markdown",
) -> str:
    """Build canonical standalone Markdown for API preview/download exports."""
    resolved_title = _clean_single_line(title) or (
        _clean_single_line(metadata.get("title")) if metadata else ""
    )
    normalized = normalize_to_markdown(
        markdown,
        title=resolved_title,
        fmt=fmt,
        metadata=metadata,
        ensure_heading=True,
    )
    return f"{normalized}\n" if normalized else ""
