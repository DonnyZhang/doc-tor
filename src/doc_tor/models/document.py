"""Document and chunk domain models."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(UTC)


class DocumentFormat(StrEnum):
    """Supported input document formats."""

    MARKDOWN = "markdown"
    TEXT = "text"
    HTML = "html"
    JSON = "json"
    CSV = "csv"
    PDF = "pdf"
    DOCX = "docx"
    PPTX = "pptx"
    XLSX = "xlsx"
    PYTHON = "python"
    CODE = "code"
    UNKNOWN = "unknown"


class Section(BaseModel):
    """Parsed structural section derived from document headings."""

    title: str
    level: int = 1
    content: str
    heading_path: list[str] = Field(default_factory=list)


class ParsedDocument(BaseModel):
    """Intermediate normalized document produced by parsing/conversion."""

    title: str
    source_path: str | None = None
    format: DocumentFormat = DocumentFormat.MARKDOWN
    markdown: str
    sections: list[Section] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    content_hash: str


class Document(BaseModel):
    """Stored document record."""

    id: str
    title: str
    source_path: str | None = None
    format: DocumentFormat = DocumentFormat.MARKDOWN
    content_hash: str
    markdown: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ChunkMetadata(BaseModel):
    """Structural and positional metadata attached to a chunk."""

    heading_path: list[str] = Field(default_factory=list)
    chunk_index: int = 0
    start_char: int = 0
    end_char: int = 0
    extra: dict[str, Any] = Field(default_factory=dict)


class Chunk(BaseModel):
    """Indexed text chunk belonging to a document."""

    id: str
    document_id: str
    content: str
    metadata: ChunkMetadata = Field(default_factory=ChunkMetadata)
