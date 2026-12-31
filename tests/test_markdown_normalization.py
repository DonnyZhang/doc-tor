"""Tests for canonical Markdown normalization, HTML/X conversion, and /markdown API export."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

import httpx
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.ingestion.converter import ConverterRegistry
from doc_tor.ingestion.markdown_normalizer import (
    build_document_markdown_export,
    normalize_to_markdown,
)
from doc_tor.ingestion.parser import DocumentParser
from doc_tor.ingestion.url_loader import JinaReaderClient
from doc_tor.models.document import Document, DocumentFormat


def _make_app(tmp_path: Path) -> object:
    return create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )


def test_normalize_strips_zero_width_normalizes_newlines_and_preserves_fences() -> None:
    raw = (
        "\ufeffLine 1   \r\n"
        "\u200b\u200c\u200d\u2060Line 2\t \r"
        "\r\n\r\n\r\n"
        "Line 3  \n\n\n"
        "```python\r\n"
        "def f():   \r\n"
        "    x = 1   \n\n\n"
        "    return x\n"
        "```\n\n\n"
        "~~~~md\n"
        "```text\n"
        "keep trailing   \n\n\n"
        "```\n"
        "~~~~\n\n\n"
        "After fence   \n\n"
    )
    normalized = normalize_to_markdown(raw, ensure_heading=False)
    assert "\ufeff" not in normalized
    assert "\u200b" not in normalized
    assert "\u200c" not in normalized
    assert "\u200d" not in normalized
    assert "\u2060" not in normalized
    assert "\r" not in normalized

    # Trailing spaces trimmed and 3+ newlines collapsed outside code fences.
    assert "Line 1\nLine 2\n\nLine 3\n\n```python" in normalized
    assert "~~~~\n\nAfter fence" in normalized
    assert normalized.endswith("After fence")

    # Inside fences, trailing spaces and multiple blank lines remain verbatim.
    assert "def f():   \n    x = 1   \n\n\n    return x" in normalized
    assert "keep trailing   \n\n\n```" in normalized


def test_plain_text_shared_x_article_becomes_structured_markdown(tmp_path: Path) -> None:
    parser = DocumentParser()
    parsed = parser.parse_text(
        content="第一段：本体图谱的价值。\r\n\r\n\r\n第二段：结合 \u200bMarkdown 统一视图。",
        title="AI 本体工程实践",
        fmt=DocumentFormat.TEXT,
        metadata={
            "author": "Test Author",
            "source_url": "https://x.com/i/article/123",
            "published_time": "2026-12-30",
            "tags": ["x-article", "shared"],
        },
    )
    assert parsed.markdown.startswith("# AI 本体工程实践\n\n")
    assert "- Author: Test Author" in parsed.markdown
    assert "- Source: [https://x.com/i/article/123](https://x.com/i/article/123)" in parsed.markdown
    assert "- Published: 2026-12-30" in parsed.markdown
    expected_body = (
        "\n\n---\n\n第一段：本体图谱的价值。\n\n第二段：结合 Markdown 统一视图。"
    )
    assert expected_body in parsed.markdown

    # Unsafe source_url schemes must be omitted.
    unsafe = normalize_to_markdown(
        "Body text.",
        title="Unsafe Source",
        fmt="text",
        metadata={"source_url": "javascript:alert(1)", "author": "Alice"},
    )
    assert "javascript:" not in unsafe
    assert "- Source:" not in unsafe
    assert "- Author: Alice" in unsafe

    # End-to-end API ingest with format="text".
    app = _make_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        resp = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "X 长文剪贴",
                "content": "第一段内容。\r\n\r\n第二段内容。\u200b",
                "format": "text",
                "tags": ["x-article", "shared"],
                "metadata": {
                    "author": "Test Author",
                    "source_url": "https://x.com/i/article/123",
                },
                "compile_wiki": False,
                "defer_ontology": True,
            },
        )
        assert resp.status_code == 200, resp.text
        doc_id = resp.json()["document_id"]
        doc = client.get(f"/api/v1/documents/{doc_id}").json()
        assert doc["markdown"].startswith("# X 长文剪贴\n\n")
        assert "- Author: Test Author" in doc["markdown"]
        expected_src = "- Source: [https://x.com/i/article/123](https://x.com/i/article/123)"
        assert expected_src in doc["markdown"]
        assert "\n\n---\n\n第一段内容。\n\n第二段内容。" in doc["markdown"]


def test_html_converter_preserves_safe_markdown_and_strips_unsafe_urls() -> None:
    html = (
        b"<html><head><title>Web Page</title></head><body>"
        b"<h1>Title</h1>"
        b'<p>Read <a href="https://example.com/docs?a=1">Docs</a>, '
        b"use <code>doc-tor</code>, <strong>bold</strong>, <em>italic</em>, "
        b"and <del>old</del>.</p>"
        b'<p><img src="https://pbs.twimg.com/media/demo.jpg" alt="Demo Pic"></p>'
        b"<hr>"
        b'<img src="https://example.com/standalone.png" alt="Solo">'
        b'<p>Unsafe <a href="javascript:alert(1)">click here</a> '
        b'and <img src="javascript:alert(2)" alt="bad"> '
        b'and <img src="data:image/svg+xml,<svg/>" alt="data-img"></p>'
        b"<blockquote><p>Line one.</p><p>Line two.</p></blockquote>"
        b"</body></html>"
    )
    registry = ConverterRegistry()
    fmt, md, meta = registry.convert_bytes(html, filename="page.html")
    assert fmt == DocumentFormat.HTML
    assert meta["title"] == "Web Page"
    assert "[Docs](https://example.com/docs?a=1)" in md
    assert "`doc-tor`" in md
    assert "**bold**" in md
    assert "*italic*" in md
    assert "~~old~~" in md
    assert "![Demo Pic](https://pbs.twimg.com/media/demo.jpg)" in md
    assert "![Solo](https://example.com/standalone.png)" in md
    assert "\n\n---\n\n" in md
    assert "> Line one.\n>\n> Line two." in md
    assert "javascript:" not in md.lower()
    assert "data:image" not in md.lower()
    assert "click here" in md


def test_x_loader_formats_article_blocks_photos_fallbacks_and_jina() -> None:
    def fx_handler(request: httpx.Request) -> httpx.Response:
        if "api.fxtwitter.com/2/thread/888" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "tweet": {
                        "author": {"name": "Eve", "screen_name": "eve_dev"},
                        "created_at": "2026-12-30T12:00:00Z",
                        "article": {
                            "title": "X Article Rich Blocks",
                            "content": {
                                "entityMap": [
                                    {
                                        "key": "0",
                                        "value": {
                                            "type": "LINK",
                                            "data": {"url": "https://example.com/spec"},
                                        },
                                    },
                                    {
                                        "key": "1",
                                        "value": {
                                            "type": "LINK",
                                            "data": {"url": "javascript:alert(1)"},
                                        },
                                    },
                                ],
                                "blocks": [
                                    {"type": "header-three", "text": "Subtopic"},
                                    {"type": "code-block", "text": "x = 1   \nprint(x)"},
                                    {
                                        "type": "unstyled",
                                        "text": "🚀 Check spec and bad",
                                        "entityRanges": [
                                            {"key": 0, "offset": 9, "length": 4},
                                            {"key": 1, "offset": 18, "length": 3},
                                        ],
                                        "inlineStyleRanges": [
                                            {"offset": 3, "length": 5, "style": "Bold"}
                                        ],
                                    },
                                ],
                            },
                        },
                    }
                },
            )
        if "api.fxtwitter.com/2/thread/889" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "tweet": {
                        "author": {"name": "Frank", "screen_name": "frank"},
                        "text": "Look at these photos\u200b",
                        "media": {
                            "photos": [
                                {
                                    "url": "https://pbs.twimg.com/media/one.jpg",
                                    "altText": "Chart One",
                                },
                                {"url": "javascript:alert(1)"},
                            ]
                        },
                    }
                },
            )
        return httpx.Response(404)

    client = JinaReaderClient(transport=httpx.MockTransport(fx_handler))
    title, md, _ = client.fetch("https://x.com/eve_dev/status/888")
    assert title == "X Article Rich Blocks"
    assert md.startswith("# X Article Rich Blocks\n\n- Author: Eve (@eve_dev)")
    assert "- Source: [https://x.com/eve_dev/status/888](https://x.com/eve_dev/status/888)" in md
    assert "#### Subtopic" in md
    assert "```\nx = 1   \nprint(x)\n```" in md
    assert "**Check**" in md
    assert "[spec](https://example.com/spec)" in md
    assert "javascript:" not in md

    _, photo_md, _ = client.fetch("https://x.com/frank/status/889")
    assert "![Chart One](https://pbs.twimg.com/media/one.jpg)" in photo_md
    assert "\u200b" not in photo_md
    assert "javascript:" not in photo_md

    # vxTwitter image media + Jina normalization
    def vx_handler(request: httpx.Request) -> httpx.Response:
        if "api.vxtwitter.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "text": "vx post\r\n\r\n\r\nbody",
                    "user_name": "Grace",
                    "user_screen_name": "grace",
                    "media_extended": [
                        {"type": "image", "url": "https://pbs.twimg.com/media/vx.png"}
                    ],
                },
            )
        return httpx.Response(503)

    vx_client = JinaReaderClient(transport=httpx.MockTransport(vx_handler))
    _, vx_md, _ = vx_client.fetch("https://x.com/grace/status/101")
    assert vx_md.startswith("# Grace (@grace):")
    assert "- Source: [https://x.com/grace/status/101](https://x.com/grace/status/101)" in vx_md
    assert "![image](https://pbs.twimg.com/media/vx.png)" in vx_md
    assert "\n\n\n" not in vx_md

    def jina_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=(
                "Title: Web Guide\r\n\r\nMarkdown Content:\r\n"
                "# Web Guide\r\n\r\n\r\n\r\n\u200bHello   \r\n"
            ),
        )

    jina_client = JinaReaderClient(transport=httpx.MockTransport(jina_handler))
    j_title, j_md, _ = jina_client.fetch("https://example.com/guide")
    assert j_title == "Web Guide"
    assert j_md == "# Web Guide\n\nHello"


def test_markdown_export_wraps_preexisting_doc_and_avoids_duplicate_headers(tmp_path: Path) -> None:
    exported = build_document_markdown_export(
        title="Legacy Note",
        markdown="Plain legacy body without heading.\r\n\r\n\r\nSecond paragraph.\u200b",
        metadata={
            "author": "Legacy Author",
            "source_url": "https://example.com/legacy",
            "published_time": "2026-01-01",
        },
        fmt="text",
    )
    assert exported.startswith("# Legacy Note\n\n")
    assert "- Author: Legacy Author" in exported
    assert "- Source: [https://example.com/legacy](https://example.com/legacy)" in exported
    assert "- Published: 2026-01-01" in exported
    assert "\n\n---\n\nPlain legacy body without heading.\n\nSecond paragraph.\n" in exported

    # Existing header block gets missing metadata merged without double '---'.
    already = (
        "# Existing Title\n\n"
        "- Author: Alice\n\n"
        "---\n\n"
        "Body text."
    )
    merged = build_document_markdown_export(
        title="Existing Title",
        markdown=already,
        metadata={"author": "Alice", "source_url": "https://example.com/a"},
    )
    assert merged.count("\n---\n") == 1
    assert merged.count("Author:") == 1
    assert "- Source: [https://example.com/a](https://example.com/a)" in merged

    # Test API endpoint inline, download with UTF-8 Chinese filename, and 404.
    app = _make_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        kb = app.state.kb  # type: ignore[attr-defined]
        legacy_doc = Document(
            id="legacy-zh-001",
            title="中文知识库测试文档",
            format=DocumentFormat.TEXT,
            content_hash="abc123",
            markdown="旧文档正文第一段。\r\n\r\n\r\n第二段。\u200b",
            metadata={
                "author": "作者甲",
                "source_url": "https://example.com/zh-doc",
            },
        )
        kb.db.upsert_document(legacy_doc)

        r_inline = client.get("/api/v1/documents/legacy-zh-001/markdown")
        assert r_inline.status_code == 200
        assert r_inline.headers["content-type"].startswith("text/markdown; charset=utf-8")
        assert "content-disposition" not in r_inline.headers
        assert r_inline.text.startswith("# 中文知识库测试文档\n\n")
        assert "- Author: 作者甲" in r_inline.text
        assert "- Source: [https://example.com/zh-doc](https://example.com/zh-doc)" in r_inline.text
        assert "\u200b" not in r_inline.text
        assert "\n\n---\n\n旧文档正文第一段。\n\n第二段。\n" in r_inline.text

        r_dl = client.get("/api/v1/documents/legacy-zh-001/markdown?download=true")
        assert r_dl.status_code == 200
        assert r_dl.headers["content-type"].startswith("text/markdown; charset=utf-8")
        cd = r_dl.headers.get("content-disposition", "")
        assert cd.startswith("attachment; filename*=UTF-8''")
        decoded_name = unquote(cd.split("UTF-8''", 1)[1])
        assert decoded_name == "中文知识库测试文档.md"

        r_404 = client.get("/api/v1/documents/does-not-exist/markdown")
        assert r_404.status_code == 404
