"""Pluggable document format converters normalizing inputs into Markdown."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any, Protocol

import yaml
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from doc_tor.drive.protocol import (
    LINKML_ARTIFACT_REJECT_MESSAGE,
    classify_yaml_artifact,
    is_linkml_artifact_kind,
)
from doc_tor.ingestion.markdown_normalizer import safe_http_url
from doc_tor.ingestion.markitdown_converter import MarkItDownConverter, supports_markitdown
from doc_tor.models.document import DocumentFormat

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_BINARY_FORMATS = (
    DocumentFormat.PDF,
    DocumentFormat.DOCX,
    DocumentFormat.PPTX,
    DocumentFormat.XLSX,
)

EXTENSION_TO_FORMAT: dict[str, DocumentFormat] = {
    ".md": DocumentFormat.MARKDOWN,
    ".markdown": DocumentFormat.MARKDOWN,
    ".mdx": DocumentFormat.MARKDOWN,
    ".txt": DocumentFormat.TEXT,
    ".log": DocumentFormat.TEXT,
    ".rst": DocumentFormat.TEXT,
    ".html": DocumentFormat.HTML,
    ".htm": DocumentFormat.HTML,
    ".json": DocumentFormat.JSON,
    ".csv": DocumentFormat.CSV,
    ".pdf": DocumentFormat.PDF,
    ".docx": DocumentFormat.DOCX,
    ".pptx": DocumentFormat.PPTX,
    ".xlsx": DocumentFormat.XLSX,
}


class FormatConverter(Protocol):
    """Protocol implemented by all document format converters."""

    supported_formats: tuple[DocumentFormat, ...]

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        """Convert raw bytes into (canonical_markdown, metadata)."""
        ...


def _decode_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract_frontmatter(text: str) -> tuple[str, dict[str, Any]]:
    """Strip optional YAML frontmatter from Markdown text and return (body, metadata)."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return text, {}
    raw_yaml = match.group(1)
    try:
        loaded = yaml.safe_load(raw_yaml)
    except yaml.YAMLError:
        return text, {}
    if not isinstance(loaded, dict):
        return text, {}
    body = text[match.end() :]
    return body, loaded


class MarkdownConverter:
    """Converter for Markdown files with optional YAML frontmatter."""

    supported_formats = (DocumentFormat.MARKDOWN,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        text = _decode_bytes(data)
        body, metadata = extract_frontmatter(text)
        return body.strip(), metadata


class TextConverter:
    """Converter for plain text files."""

    supported_formats = (DocumentFormat.TEXT,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        text = _decode_bytes(data).replace("\r\n", "\n").replace("\r", "\n").strip()
        return text, {}


def _escape_md_url(url: str) -> str:
    return url.replace("(", "%28").replace(")", "%29")


def _clean_md_alt(raw: Any) -> str:
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    return text.replace("[", "").replace("]", "")


def _render_inline_children(tag: Tag) -> str:
    return "".join(_render_inline_node(child) for child in tag.children)


def _render_inline_node(node: Any) -> str:
    if isinstance(node, Comment):
        return ""
    if isinstance(node, NavigableString):
        return re.sub(r"\s+", " ", str(node))
    if not isinstance(node, Tag):
        return ""

    name = node.name.lower()
    if name == "br":
        return "\n"
    if name == "a":
        label = _clean_inline_ws(_render_inline_children(node))
        href = safe_http_url(node.get("href"))
        if href:
            safe_target = _escape_md_url(href)
            return f"[{label or href}]({safe_target})"
        return label
    if name == "img":
        src = safe_http_url(node.get("src"))
        if not src:
            return ""
        alt = _clean_md_alt(node.get("alt"))
        return f"![{alt}]({_escape_md_url(src)})"
    if name == "code":
        code_text = re.sub(r"\s+", " ", node.get_text("")).strip()
        if not code_text:
            return ""
        if "`" in code_text:
            return f"`` {code_text} ``"
        return f"`{code_text}`"
    if name in {"strong", "b"}:
        inner = _clean_inline_ws(_render_inline_children(node))
        return f"**{inner}**" if inner else ""
    if name in {"em", "i"}:
        inner = _clean_inline_ws(_render_inline_children(node))
        return f"*{inner}*" if inner else ""
    if name in {"del", "s"}:
        inner = _clean_inline_ws(_render_inline_children(node))
        return f"~~{inner}~~" if inner else ""
    return _render_inline_children(node)


def _clean_inline_ws(raw: str) -> str:
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in raw.split("\n")]
    return "\n".join(line for line in lines if line != "").strip()


def _render_inline_html(tag: Tag) -> str:
    return _clean_inline_ws(_render_inline_children(tag))


def _table_to_markdown(table: Tag) -> str:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = [
            _render_inline_html(cell).replace("\n", " ").replace("|", "\\|")
            for cell in tr.find_all(["th", "td"])
        ]
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    normalized = [r + [""] * (width - len(r)) for r in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    sep = "| " + " | ".join(["---"] * width) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]
    return "\n".join([header, sep, *body])


class HtmlConverter:
    """Converter transforming HTML documents into clean Markdown."""

    supported_formats = (DocumentFormat.HTML,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        soup = BeautifulSoup(_decode_bytes(data), "html.parser")
        metadata: dict[str, Any] = {}
        if soup.title and soup.title.string:
            metadata["title"] = soup.title.string.strip()

        for tag in soup(["script", "style", "nav", "noscript", "svg"]):
            tag.decompose()

        root = soup.body or soup
        blocks: list[str] = []

        for elem in root.find_all(
            [
                "h1",
                "h2",
                "h3",
                "h4",
                "h5",
                "h6",
                "p",
                "ul",
                "ol",
                "pre",
                "table",
                "blockquote",
                "hr",
                "img",
            ]
        ):
            name = elem.name.lower()
            if name == "img":
                if elem.find_parent(
                    [
                        "p",
                        "h1",
                        "h2",
                        "h3",
                        "h4",
                        "h5",
                        "h6",
                        "li",
                        "ul",
                        "ol",
                        "table",
                        "blockquote",
                        "pre",
                        "a",
                    ]
                ):
                    continue
                src = safe_http_url(elem.get("src"))
                if src:
                    alt = _clean_md_alt(elem.get("alt"))
                    blocks.append(f"![{alt}]({_escape_md_url(src)})")
                continue

            if elem.find_parent(["ul", "ol", "table", "blockquote", "pre"]):
                continue
            if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                level = int(name[1])
                text = _render_inline_html(elem).replace("\n", " ")
                if text:
                    blocks.append(f"{'#' * level} {text}")
            elif name == "hr":
                blocks.append("---")
            elif name == "p":
                text = _render_inline_html(elem)
                if text:
                    blocks.append(text)
            elif name == "blockquote":
                nested_ps = elem.find_all("p", recursive=False)
                if nested_ps:
                    para_texts = [t for p in nested_ps if (t := _render_inline_html(p))]
                    raw_quote = "\n\n".join(para_texts)
                else:
                    raw_quote = _render_inline_html(elem)
                if raw_quote:
                    quoted = "\n".join(
                        f"> {line}" if line else ">" for line in raw_quote.splitlines()
                    )
                    blocks.append(quoted)
            elif name in {"ul", "ol"}:
                items: list[str] = []
                for idx, li in enumerate(elem.find_all("li", recursive=False), start=1):
                    text = _render_inline_html(li).replace("\n", " ")
                    if not text:
                        continue
                    prefix = f"{idx}." if name == "ol" else "-"
                    items.append(f"{prefix} {text}")
                if items:
                    blocks.append("\n".join(items))
            elif name == "pre":
                code_tag = elem.find("code")
                lang = ""
                if code_tag and code_tag.get("class"):
                    for cls in code_tag["class"]:
                        if cls.startswith("language-"):
                            lang = cls.removeprefix("language-")
                            break
                code = elem.get_text("\n").rstrip()
                blocks.append(f"```{lang}\n{code}\n```")
            elif name == "table":
                md_table = _table_to_markdown(elem)
                if md_table:
                    blocks.append(md_table)

        markdown = "\n\n".join(blocks).strip()
        if not markdown:
            markdown = root.get_text("\n", strip=True)
        return markdown, metadata


class JsonConverter:
    """Converter formatting JSON data as structured Markdown."""

    supported_formats = (DocumentFormat.JSON,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        raw = _decode_bytes(data)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return f"```json\n{raw.strip()}\n```", {}

        metadata: dict[str, Any] = {}
        summary_lines: list[str] = []
        if isinstance(parsed, dict):
            metadata["keys"] = list(parsed.keys())
            summary_lines.append("## Summary")
            for key, value in parsed.items():
                if isinstance(value, (str, int, float, bool)) or value is None:
                    summary_lines.append(f"- **{key}**: {value}")
                elif isinstance(value, list):
                    summary_lines.append(f"- **{key}**: list ({len(value)} items)")
                elif isinstance(value, dict):
                    summary_lines.append(f"- **{key}**: object ({len(value)} keys)")
        elif isinstance(parsed, list):
            metadata["item_count"] = len(parsed)
            summary_lines.append(f"## Summary\n\nJSON array containing {len(parsed)} items.")

        pretty = json.dumps(parsed, ensure_ascii=False, indent=2)
        parts = []
        if summary_lines:
            parts.append("\n".join(summary_lines))
        parts.append(f"## Raw JSON\n\n```json\n{pretty}\n```")
        return "\n\n".join(parts), metadata


class CsvConverter:
    """Converter turning CSV data into a Markdown table."""

    supported_formats = (DocumentFormat.CSV,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        text = _decode_bytes(data)
        reader = csv.reader(io.StringIO(text))
        rows = [row for row in reader if any(cell.strip() for cell in row)]
        if not rows:
            return "", {"row_count": 0, "columns": []}

        header = rows[0]
        body = rows[1:]
        width = len(header)
        esc = lambda c: c.strip().replace("|", "\\|")  # noqa: E731
        md_lines = [
            "| " + " | ".join(esc(c) for c in header) + " |",
            "| " + " | ".join(["---"] * width) + " |",
        ]
        for row in body:
            padded = row + [""] * max(0, width - len(row))
            md_lines.append("| " + " | ".join(esc(c) for c in padded[:width]) + " |")
        metadata = {"row_count": len(body), "columns": header}
        return "\n".join(md_lines), metadata


class PdfConverter:
    """Optional PDF converter powered by pypdf."""

    supported_formats = (DocumentFormat.PDF,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ImportError(
                "PDF conversion requires the optional 'pdf' extra. "
                "Install it with: uv sync --extra pdf"
            ) from exc

        import unicodedata

        reader = PdfReader(io.BytesIO(data))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            raw_text = (page.extract_text() or "").strip()
            text = unicodedata.normalize("NFKC", raw_text) if raw_text else ""
            if text:
                pages.append(f"## Page {idx}\n\n{text}")
        metadata: dict[str, Any] = {"page_count": len(reader.pages)}
        if reader.metadata and reader.metadata.title:
            metadata["title"] = unicodedata.normalize("NFKC", str(reader.metadata.title))
        return "\n\n".join(pages), metadata


class DocxConverter:
    """Optional DOCX converter powered by python-docx."""

    supported_formats = (DocumentFormat.DOCX,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        try:
            import docx
        except ImportError as exc:
            raise ImportError(
                "DOCX conversion requires the optional 'office' extra. "
                "Install it with: uv sync --extra office"
            ) from exc

        doc = docx.Document(io.BytesIO(data))
        blocks: list[str] = []
        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name or "").lower() if para.style else ""
            if style_name.startswith("heading"):
                digits = "".join(ch for ch in style_name if ch.isdigit())
                level = int(digits) if digits else 1
                blocks.append(f"{'#' * min(max(level, 1), 6)} {text}")
            else:
                blocks.append(text)
        metadata: dict[str, Any] = {}
        if doc.core_properties.title:
            metadata["title"] = doc.core_properties.title
        if doc.core_properties.author:
            metadata["author"] = doc.core_properties.author
        return "\n\n".join(blocks), metadata


class PptxConverter:
    """Optional PPTX converter powered by python-pptx."""

    supported_formats = (DocumentFormat.PPTX,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        try:
            from pptx import Presentation
        except ImportError as exc:
            raise ImportError(
                "PPTX conversion requires the optional 'office' extra. "
                "Install it with: uv sync --extra office"
            ) from exc

        prs = Presentation(io.BytesIO(data))
        slides_md: list[str] = []
        for idx, slide in enumerate(prs.slides, start=1):
            lines = [f"## Slide {idx}"]
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False):
                    text = shape.text_frame.text.strip()
                    if text:
                        lines.append(text)
            slides_md.append("\n\n".join(lines))
        return "\n\n".join(slides_md), {"slide_count": len(prs.slides)}


class XlsxConverter:
    """Optional XLSX converter powered by openpyxl."""

    supported_formats = (DocumentFormat.XLSX,)

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        try:
            import openpyxl
        except ImportError as exc:
            raise ImportError(
                "XLSX conversion requires the optional 'office' extra. "
                "Install it with: uv sync --extra office"
            ) from exc

        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        sheets_md: list[str] = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows = [
                ["" if cell is None else str(cell).replace("|", "\\|") for cell in row]
                for row in ws.iter_rows(values_only=True)
                if any(cell is not None and str(cell).strip() for cell in row)
            ]
            if not rows:
                continue
            width = max(len(r) for r in rows)
            norm = [r + [""] * (width - len(r)) for r in rows]
            lines = [
                f"## {sheet_name}",
                "",
                "| " + " | ".join(norm[0]) + " |",
                "| " + " | ".join(["---"] * width) + " |",
            ]
            for r in norm[1:]:
                lines.append("| " + " | ".join(r) + " |")
            sheets_md.append("\n".join(lines))
        return "\n\n".join(sheets_md), {"sheets": wb.sheetnames}


class ConverterRegistry:
    """Registry mapping document formats and extensions to converter instances."""

    def __init__(self, register_defaults: bool = True, prefer_markitdown: bool = False) -> None:
        self._converters: dict[DocumentFormat, FormatConverter] = {}
        if register_defaults:
            for converter in (
                MarkdownConverter(),
                TextConverter(),
                HtmlConverter(),
                JsonConverter(),
                CsvConverter(),
                PdfConverter(),
                DocxConverter(),
                PptxConverter(),
                XlsxConverter(),
            ):
                self.register(converter)
            if prefer_markitdown and supports_markitdown():
                markitdown_converter = MarkItDownConverter()
                for fmt in _BINARY_FORMATS:
                    self._converters[fmt] = markitdown_converter

    def register(self, converter: FormatConverter) -> None:
        for fmt in converter.supported_formats:
            self._converters[fmt] = converter

    def detect_format(self, filename: str | Path) -> DocumentFormat:
        suffix = Path(filename).suffix.lower()
        return EXTENSION_TO_FORMAT.get(suffix, DocumentFormat.UNKNOWN)

    def get(self, fmt: DocumentFormat) -> FormatConverter:
        if fmt in self._converters:
            return self._converters[fmt]
        if fmt == DocumentFormat.UNKNOWN:
            return self._converters[DocumentFormat.TEXT]
        raise ValueError(f"No converter registered for format: {fmt}")

    def convert_bytes(
        self,
        data: bytes,
        filename: str | None = None,
        fmt: DocumentFormat | None = None,
    ) -> tuple[DocumentFormat, str, dict[str, Any]]:
        if filename and Path(filename).suffix.lower() in {".yaml", ".yml"}:
            artifact_kind = classify_yaml_artifact(filename, data)
            if is_linkml_artifact_kind(artifact_kind):
                raise ValueError(
                    f"{LINKML_ARTIFACT_REJECT_MESSAGE} (artifact_kind={artifact_kind})"
                )
        detected = fmt or (self.detect_format(filename) if filename else DocumentFormat.TEXT)
        if detected == DocumentFormat.UNKNOWN:
            detected = DocumentFormat.TEXT
        converter = self.get(detected)
        try:
            markdown, metadata = converter.convert(data, filename=filename)
        except ImportError:
            if (
                detected in _BINARY_FORMATS
                and not isinstance(converter, MarkItDownConverter)
                and supports_markitdown()
            ):
                markdown, metadata = MarkItDownConverter().convert(data, filename=filename)
            else:
                raise
        return detected, markdown, metadata

    def convert_file(self, path: Path) -> tuple[DocumentFormat, str, dict[str, Any]]:
        data = path.read_bytes()
        return self.convert_bytes(data, filename=path.name)
