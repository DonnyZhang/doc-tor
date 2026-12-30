"""Retrieval and RAG response domain models."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from doc_tor.models.ontology import EntityInstance


class SearchMode(StrEnum):
    """Supported retrieval modes."""

    HYBRID = "hybrid"
    FULLTEXT = "fulltext"
    VECTOR = "vector"
    GRAPH = "graph"


class RetrievalQuery(BaseModel):
    """Query specification for retrieval."""

    query: str
    mode: SearchMode = SearchMode.HYBRID
    top_k: int = Field(default=5, ge=1, le=100)
    doc_ids: list[str] | None = None


class RetrievalHit(BaseModel):
    """Single ranked retrieval hit with per-channel scores."""

    chunk_id: str
    document_id: str
    document_title: str
    content: str
    score: float
    scores_by_channel: dict[str, float] = Field(default_factory=dict)
    heading_path: list[str] = Field(default_factory=list)
    matched_entities: list[str] = Field(default_factory=list)
    location: dict[str, Any] | None = None


class Citation(BaseModel):
    """Numbered citation referencing a retrieved chunk."""

    index: int
    document_id: str
    document_title: str
    chunk_id: str
    excerpt: str
    location: dict[str, Any] | None = None


class RAGResponse(BaseModel):
    """Synthesized answer with grounded citations and graph context."""

    question: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    hits: list[RetrievalHit] = Field(default_factory=list)
    related_entities: list[EntityInstance] = Field(default_factory=list)
    grounded: bool = True
    invalid_citations: list[int] = Field(default_factory=list)
    abstained: bool = False
    saved_wiki_slug: str | None = None
    conversation_id: str | None = None
