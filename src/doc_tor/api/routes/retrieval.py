"""Hybrid search and RAG question-answering routes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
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
    rerank: bool = True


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
        rerank=payload.rerank,
    )


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/rag/ask/stream")
def ask_stream(payload: AskRequest, request: Request) -> StreamingResponse:
    kb = _kb(request)

    def event_stream() -> Iterator[str]:
        try:
            for item in kb.rag.stream_ask(
                question=payload.question,
                top_k=payload.top_k,
                mode=payload.mode,
                rerank=payload.rerank,
            ):
                event_name = str(item["event"])
                event_data = item["data"]
                if payload.save_to_wiki and event_name == "done":
                    kb.wiki.save_rag_note(
                        RAGResponse.model_validate(event_data),
                        title=payload.note_title,
                    )
                yield _format_sse(event_name, event_data)
        except Exception as exc:
            yield _format_sse("error", {"detail": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
