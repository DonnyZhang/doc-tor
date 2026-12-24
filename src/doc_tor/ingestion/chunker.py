"""Heading-aware document chunker with overlap."""

from __future__ import annotations

import re
from typing import Protocol

from doc_tor.ingestion.parser import parse_sections
from doc_tor.models.document import Chunk, ChunkMetadata, Document, Section

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？\n])\s*")


class Chunker(Protocol):
    """Protocol for chunking strategies."""

    def chunk(self, document: Document, sections: list[Section] | None = None) -> list[Chunk]:
        """Split a document into indexed chunks."""
        ...


def _split_long_text(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    """Split text along paragraph/sentence boundaries with character overlap."""
    stripped = text.strip()
    if not stripped:
        return []
    if len(stripped) <= chunk_size:
        return [stripped]

    # Prefer paragraph splits first, then sentence splits for oversized paragraphs.
    units: list[str] = []
    for para in re.split(r"\n{2,}", stripped):
        para = para.strip()
        if not para:
            continue
        if len(para) <= chunk_size:
            units.append(para)
        else:
            for sent in _SENTENCE_SPLIT_RE.split(para):
                sent = sent.strip()
                if not sent:
                    continue
                if len(sent) <= chunk_size:
                    units.append(sent)
                else:
                    # Hard slice fallback for very long unbroken lines.
                    step = max(1, chunk_size - chunk_overlap)
                    for i in range(0, len(sent), step):
                        units.append(sent[i : i + chunk_size])

    pieces: list[str] = []
    current = ""
    for unit in units:
        if not current:
            current = unit
            continue
        separator = "\n\n" if "\n" in current or len(unit) > 120 else " "
        candidate = f"{current}{separator}{unit}"
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            pieces.append(current)
            if chunk_overlap > 0:
                tail = current[-chunk_overlap:].lstrip()
                current = f"{tail} {unit}".strip() if tail else unit
                if len(current) > chunk_size:
                    current = unit
            else:
                current = unit
    if current:
        pieces.append(current)
    return pieces


class HeadingAwareChunker:
    """Chunker respecting Markdown heading boundaries before applying size windows."""

    def __init__(self, chunk_size: int = 800, chunk_overlap: int = 120) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and < chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def chunk(self, document: Document, sections: list[Section] | None = None) -> list[Chunk]:
        resolved_sections = (
            sections if sections is not None else parse_sections(document.markdown, document.title)
        )
        chunks: list[Chunk] = []
        cursor = 0
        chunk_index = 0

        for section in resolved_sections:
            parts = _split_long_text(section.content, self.chunk_size, self.chunk_overlap)
            for part in parts:
                heading_prefix = " > ".join(section.heading_path)
                content = f"[{heading_prefix}]\n{part}" if heading_prefix else part
                start_char = cursor
                end_char = cursor + len(part)
                cursor = end_char + 1
                chunks.append(
                    Chunk(
                        id=f"{document.id}:chunk:{chunk_index}",
                        document_id=document.id,
                        content=content,
                        metadata=ChunkMetadata(
                            heading_path=list(section.heading_path),
                            chunk_index=chunk_index,
                            start_char=start_char,
                            end_char=end_char,
                        ),
                    )
                )
                chunk_index += 1

        return chunks
