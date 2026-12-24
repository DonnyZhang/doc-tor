"""Hybrid search and RAG question-answering routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from doc_tor.llm import RERANKER_PRESETS, list_presets
from doc_tor.models.retrieval import RAGResponse, RetrievalHit, SearchMode
from doc_tor.pipeline import KnowledgeBase

router = APIRouter(tags=["retrieval"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


class SearchRequest(BaseModel):
    query: str
    mode: SearchMode = SearchMode.HYBRID
    top_k: int = Field(default=5, ge=1, le=50)
    doc_ids: list[str] | None = None
    rerank: bool = True


class AskRequest(BaseModel):
    question: str
    mode: SearchMode = SearchMode.HYBRID
    top_k: int = Field(default=5, ge=1, le=50)
    save_to_wiki: bool = False
    note_title: str | None = None


@router.get("/presets")
def get_presets() -> dict[str, Any]:
    return {
        "llm": [p.model_dump() for p in list_presets()],
        "reranker": RERANKER_PRESETS,
    }


@router.post("/search", response_model=list[RetrievalHit])
def search(payload: SearchRequest, request: Request) -> list[RetrievalHit]:
    return _kb(request).search(
        query=payload.query,
        mode=payload.mode,
        top_k=payload.top_k,
        doc_ids=payload.doc_ids,
        rerank=payload.rerank,
    )


@router.post("/rag/ask", response_model=RAGResponse)
def ask(payload: AskRequest, request: Request) -> RAGResponse:
    return _kb(request).ask(
        question=payload.question,
        mode=payload.mode,
        top_k=payload.top_k,
        save_to_wiki=payload.save_to_wiki,
        note_title=payload.note_title,
    )
