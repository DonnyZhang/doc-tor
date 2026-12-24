"""Optional universal document converter backed by MarkItDown."""

from __future__ import annotations

import importlib.util
import tempfile
from pathlib import Path
from typing import Any

from doc_tor.models.document import DocumentFormat


def supports_markitdown() -> bool:
    """Return True if the optional ``markitdown`` package can be imported."""
    try:
        return importlib.util.find_spec("markitdown") is not None
    except ModuleNotFoundError:
        return False


class MarkItDownConverter:
    """Optional converter delegating format extraction to MarkItDown."""

    supported_formats = (
        DocumentFormat.PDF,
        DocumentFormat.DOCX,
        DocumentFormat.PPTX,
        DocumentFormat.XLSX,
        DocumentFormat.HTML,
        DocumentFormat.CSV,
        DocumentFormat.JSON,
        DocumentFormat.TEXT,
        DocumentFormat.MARKDOWN,
        DocumentFormat.UNKNOWN,
    )

    def convert(self, data: bytes, filename: str | None = None) -> tuple[str, dict[str, Any]]:
        """Convert raw bytes into (canonical_markdown, metadata) via MarkItDown."""
        try:
            from markitdown import MarkItDown
        except ImportError as exc:
            raise ImportError(
                "MarkItDown conversion requires the optional 'markitdown' extra. "
                "Install it with: uv sync --extra markitdown"
            ) from exc

        suffix = Path(filename).suffix if filename else ""
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(data)
                tmp_path = Path(tmp.name)
            result = MarkItDown().convert(str(tmp_path))
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

        raw_text = getattr(result, "text_content", None)
        if not raw_text:
            raw_text = getattr(result, "markdown", None)
        markdown = (raw_text or "").strip()

        metadata: dict[str, Any] = {"converter": "markitdown"}
        title = getattr(result, "title", None)
        if isinstance(title, str) and title.strip():
            metadata["title"] = title.strip()
        return markdown, metadata
