"""Tests for document conversion, parsing, and heading-aware chunking."""

from __future__ import annotations

import json

from doc_tor.ingestion import ConverterRegistry, DocumentParser, HeadingAwareChunker
from doc_tor.models import Document, DocumentFormat


def test_markdown_converter_extracts_frontmatter() -> None:
    raw = b"---\ntitle: Guide\nauthor: Alice\ntags: [rag, wiki]\n---\n\n# Ignored\n\nBody text."
    registry = ConverterRegistry()
    fmt, md, meta = registry.convert_bytes(raw, filename="guide.md")
    assert fmt == DocumentFormat.MARKDOWN
    assert meta["title"] == "Guide"
    assert meta["author"] == "Alice"
    assert meta["tags"] == ["rag", "wiki"]
    assert md.startswith("# Ignored")


def test_txt_html_json_csv_conversion() -> None:
    registry = ConverterRegistry()

    fmt, txt_md, _ = registry.convert_bytes(b"Hello world\r\nLine 2", filename="note.txt")
    assert fmt == DocumentFormat.TEXT
    assert "Line 2" in txt_md

    html = (
        b"<html><head><title>Doc Title</title><style>.x{}</style></head>"
        b"<body><nav>menu</nav><h1>Heading</h1><p>Paragraph text.</p>"
        b"<ul><li>Item A</li><li>Item B</li></ul>"
        b"<table><tr><th>K</th><th>V</th></tr><tr><td>a</td><td>1</td></tr></table>"
        b"</body></html>"
    )
    fmt, html_md, html_meta = registry.convert_bytes(html, filename="page.html")
    assert fmt == DocumentFormat.HTML
    assert html_meta["title"] == "Doc Title"
    assert "# Heading" in html_md
    assert "Paragraph text." in html_md
    assert "- Item A" in html_md
    assert "| a | 1 |" in html_md
    assert "menu" not in html_md

    payload = json.dumps({"name": "doc-tor", "version": 1, "items": [1, 2]}).encode("utf-8")
    fmt, json_md, json_meta = registry.convert_bytes(payload, filename="data.json")
    assert fmt == DocumentFormat.JSON
    assert "name" in json_meta["keys"]
    assert "**name**: doc-tor" in json_md

    csv_bytes = b"name,role\nAlice,Engineer\nBob,Architect\n"
    fmt, csv_md, csv_meta = registry.convert_bytes(csv_bytes, filename="team.csv")
    assert fmt == DocumentFormat.CSV
    assert csv_meta["row_count"] == 2
    assert "| Alice | Engineer |" in csv_md


def test_parser_and_heading_aware_chunker() -> None:
    content = (
        "# Architecture\n\n"
        "Intro sentence one. Intro sentence two.\n\n"
        "## Storage\n\n"
        + ("SQLite stores documents and vectors efficiently. " * 20)
        + "\n\n## Retrieval\n\nHybrid search fuses BM25 and vectors."
    )
    parser = DocumentParser()
    parsed = parser.parse_text(content, title="Architecture")
    assert len(parsed.sections) >= 3
    assert parsed.sections[1].heading_path == ["Architecture", "Storage"]

    doc = Document(
        id="doc-1",
        title=parsed.title,
        format=parsed.format,
        content_hash=parsed.content_hash,
        markdown=parsed.markdown,
    )
    chunker = HeadingAwareChunker(chunk_size=220, chunk_overlap=40)
    chunks = chunker.chunk(doc, sections=parsed.sections)
    assert len(chunks) >= 4
    assert chunks[0].id == "doc-1:chunk:0"
    assert any(c.metadata.heading_path == ["Architecture", "Storage"] for c in chunks)
    assert any(c.metadata.heading_path == ["Architecture", "Retrieval"] for c in chunks)
