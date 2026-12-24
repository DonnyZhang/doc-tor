"""Tests for optional MarkItDown converter integration and fallback."""

from __future__ import annotations

import importlib.machinery
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from doc_tor.ingestion import converter as converter_mod
from doc_tor.ingestion.converter import ConverterRegistry, MarkdownConverter
from doc_tor.ingestion.markitdown_converter import MarkItDownConverter, supports_markitdown
from doc_tor.models import DocumentFormat


def _install_fake_markitdown(
    monkeypatch: pytest.MonkeyPatch,
    *,
    text_content: str | None = "# Fake Heading\n\nConverted body.",
    markdown: str | None = None,
    title: str | None = "Fake Title",
) -> list[str]:
    """Register a lightweight fake ``markitdown`` module and record converted paths."""
    seen_paths: list[str] = []

    class _FakeResult:
        def __init__(self) -> None:
            self.text_content = text_content
            self.markdown = markdown
            self.title = title

    class _FakeMarkItDown:
        def convert(self, source: str) -> _FakeResult:
            assert Path(source).exists()
            seen_paths.append(source)
            return _FakeResult()

    fake_mod = types.ModuleType("markitdown")
    fake_mod.__spec__ = importlib.machinery.ModuleSpec("markitdown", loader=None)
    fake_mod.MarkItDown = _FakeMarkItDown  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "markitdown", fake_mod)
    return seen_paths


def test_missing_markitdown_raises_helpful_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "markitdown", None)
    assert supports_markitdown() is False

    converter = MarkItDownConverter()
    with pytest.raises(ImportError, match=r"uv sync --extra markitdown"):
        converter.convert(b"%PDF-1.4", filename="report.pdf")


def test_markitdown_converter_returns_markdown_and_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_paths = _install_fake_markitdown(
        monkeypatch,
        text_content="  # Report\n\nSummary text.  ",
        title="  Q4 Report  ",
    )
    assert supports_markitdown() is True

    md, meta = MarkItDownConverter().convert(b"binary-bytes", filename="q4_report.pdf")
    assert md == "# Report\n\nSummary text."
    assert meta == {"converter": "markitdown", "title": "Q4 Report"}
    assert len(seen_paths) == 1
    assert seen_paths[0].endswith(".pdf")
    assert not Path(seen_paths[0]).exists()


def test_markitdown_converter_falls_back_to_markdown_attr_and_omits_empty_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_markitdown(
        monkeypatch,
        text_content="",
        markdown="# Alt Markdown\n\nBody.",
        title="   ",
    )

    md, meta = MarkItDownConverter().convert(b"docx-bytes", filename="notes.docx")
    assert md == "# Alt Markdown\n\nBody."
    assert meta == {"converter": "markitdown"}


@pytest.mark.parametrize(
    ("filename", "expected_fmt"),
    [
        ("doc.pdf", DocumentFormat.PDF),
        ("doc.docx", DocumentFormat.DOCX),
        ("slides.pptx", DocumentFormat.PPTX),
        ("sheet.xlsx", DocumentFormat.XLSX),
    ],
)
def test_registry_prefer_markitdown_routes_binary_formats(
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    expected_fmt: DocumentFormat,
) -> None:
    seen_paths = _install_fake_markitdown(monkeypatch, text_content="# Via MarkItDown")
    registry = ConverterRegistry(prefer_markitdown=True)

    assert isinstance(registry.get(expected_fmt), MarkItDownConverter)
    assert isinstance(registry.get(DocumentFormat.MARKDOWN), MarkdownConverter)

    fmt, md, meta = registry.convert_bytes(b"payload", filename=filename)
    assert fmt == expected_fmt
    assert md == "# Via MarkItDown"
    assert meta["converter"] == "markitdown"
    assert seen_paths[0].endswith(Path(filename).suffix)


def test_missing_pypdf_falls_back_to_markitdown(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_markitdown(monkeypatch, text_content="# PDF Fallback", title="Fallback Doc")
    monkeypatch.setitem(sys.modules, "pypdf", None)

    registry = ConverterRegistry(prefer_markitdown=False)
    assert isinstance(registry.get(DocumentFormat.PDF), converter_mod.PdfConverter)

    fmt, md, meta = registry.convert_bytes(b"%PDF-1.7", filename="fallback.pdf")
    assert fmt == DocumentFormat.PDF
    assert md == "# PDF Fallback"
    assert meta == {"converter": "markitdown", "title": "Fallback Doc"}


def test_missing_pypdf_reraises_when_markitdown_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "pypdf", None)
    monkeypatch.setitem(sys.modules, "markitdown", None)

    registry = ConverterRegistry(prefer_markitdown=False)
    with pytest.raises(ImportError, match=r"uv sync --extra pdf"):
        registry.convert_bytes(b"%PDF-1.7", filename="missing.pdf")


def test_markitdown_converter_import_error_does_not_recurse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def _boom(self: MarkItDownConverter, data: bytes, filename: str | None = None) -> Any:
        nonlocal calls
        calls += 1
        raise ImportError("simulated markitdown import error")

    _install_fake_markitdown(monkeypatch)
    monkeypatch.setattr(MarkItDownConverter, "convert", _boom)

    registry = ConverterRegistry(prefer_markitdown=True)
    with pytest.raises(ImportError, match="simulated markitdown import error"):
        registry.convert_bytes(b"%PDF-1.7", filename="no_loop.pdf")
    assert calls == 1
