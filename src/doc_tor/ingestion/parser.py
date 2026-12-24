"""Document parser extracting normalized Markdown, metadata, and heading hierarchy."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from doc_tor.ingestion.converter import ConverterRegistry, extract_frontmatter
from doc_tor.models.document import DocumentFormat, ParsedDocument, Section

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def compute_content_hash(content: str) -> str:
    """Compute SHA-256 hex digest of normalized document content."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def parse_sections(markdown: str, default_title: str = "Overview") -> list[Section]:
    """Split Markdown into hierarchical sections based on ATX headings."""
    lines = markdown.splitlines()
    sections: list[Section] = []
    heading_stack: list[tuple[int, str]] = []
    current_title = default_title
    current_level = 1
    current_path: list[str] = [default_title]
    buffer: list[str] = []
    in_code_block = False

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            sections.append(
                Section(
                    title=current_title,
                    level=current_level,
                    content=text,
                    heading_path=list(current_path),
                )
            )

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            buffer.append(line)
            continue

        match = _HEADING_RE.match(line) if not in_code_block else None
        if match:
            flush()
            buffer = []
            level = len(match.group(1))
            title = match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            current_title = title
            current_level = level
            current_path = [t for _, t in heading_stack]
        else:
            buffer.append(line)

    flush()
    if not sections and markdown.strip():
        sections.append(
            Section(
                title=default_title,
                level=1,
                content=markdown.strip(),
                heading_path=[default_title],
            )
        )
    return sections


def _infer_title(
    markdown: str,
    metadata: dict[str, Any],
    fallback: str,
) -> str:
    if isinstance(metadata.get("title"), str) and metadata["title"].strip():
        return metadata["title"].strip()
    in_code = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        match = _HEADING_RE.match(line)
        if match and len(match.group(1)) == 1:
            return match.group(2).strip()
    return fallback


class DocumentParser:
    """High-level parser turning raw files or strings into ParsedDocument records."""

    def __init__(self, registry: ConverterRegistry | None = None) -> None:
        self.registry = registry or ConverterRegistry()

    def parse_file(self, path: Path) -> ParsedDocument:
        fmt, markdown, metadata = self.registry.convert_file(path)
        title = _infer_title(markdown, metadata, fallback=path.stem)
        sections = parse_sections(markdown, default_title=title)
        return ParsedDocument(
            title=title,
            source_path=str(path.resolve()),
            format=fmt,
            markdown=markdown,
            sections=sections,
            metadata=metadata,
            content_hash=compute_content_hash(markdown),
        )

    def parse_bytes(
        self,
        data: bytes,
        filename: str,
        fmt: DocumentFormat | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> ParsedDocument:
        detected, markdown, metadata = self.registry.convert_bytes(data, filename=filename, fmt=fmt)
        if extra_metadata:
            metadata = {**metadata, **extra_metadata}
        title = _infer_title(markdown, metadata, fallback=Path(filename).stem)
        sections = parse_sections(markdown, default_title=title)
        return ParsedDocument(
            title=title,
            source_path=filename,
            format=detected,
            markdown=markdown,
            sections=sections,
            metadata=metadata,
            content_hash=compute_content_hash(markdown),
        )

    def parse_text(
        self,
        content: str,
        title: str,
        fmt: DocumentFormat = DocumentFormat.MARKDOWN,
        source_path: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ParsedDocument:
        merged_meta: dict[str, Any] = dict(metadata or {})
        if fmt == DocumentFormat.MARKDOWN:
            body, fm = extract_frontmatter(content)
            merged_meta = {**fm, **merged_meta}
            markdown = body.strip()
        elif fmt in {DocumentFormat.HTML, DocumentFormat.JSON, DocumentFormat.CSV}:
            _, markdown, conv_meta = self.registry.convert_bytes(
                content.encode("utf-8"), fmt=fmt
            )
            merged_meta = {**conv_meta, **merged_meta}
        else:
            markdown = content.replace("\r\n", "\n").strip()

        resolved_title = title.strip() or _infer_title(markdown, merged_meta, fallback="Untitled")
        sections = parse_sections(markdown, default_title=resolved_title)
        return ParsedDocument(
            title=resolved_title,
            source_path=source_path,
            format=fmt,
            markdown=markdown,
            sections=sections,
            metadata=merged_meta,
            content_hash=compute_content_hash(markdown),
        )
