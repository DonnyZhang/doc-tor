"""Hybrid search and RAG question-answering routes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request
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
    tags: list[str] | None = None
    rerank: bool = True


class AskRequest(BaseModel):
    question: str
    mode: SearchMode = SearchMode.HYBRID
    top_k: int = Field(default=5, ge=1, le=50)
    doc_ids: list[str] | None = None
    tags: list[str] | None = None
    history: list[dict[str, str]] | None = None
    conversation_id: str | None = None
    save_to_wiki: bool = False
    note_title: str | None = None
    rerank: bool = True


def _resolve_doc_ids_for_tags(
    kb: KnowledgeBase,
    doc_ids: list[str] | None,
    tags: list[str] | None,
) -> list[str] | None:
    """Intersect optional `doc_ids` with documents matching any requested tag."""
    if not tags:
        return doc_ids
    requested = {t.strip().lower() for t in tags if isinstance(t, str) and t.strip()}
    if not requested:
        return doc_ids
    matched_ids = [
        doc.id
        for doc in kb.db.list_documents()
        if isinstance(doc.metadata.get("tags"), list)
        and any(
            isinstance(t, str) and t.strip().lower() in requested for t in doc.metadata["tags"]
        )
    ]
    if doc_ids is not None:
        allowed = set(doc_ids)
        return [doc_id for doc_id in matched_ids if doc_id in allowed]
    return matched_ids


def _prepare_conversation_history(
    kb: KnowledgeBase,
    conversation_id: str | None,
    explicit_history: list[dict[str, str]] | None,
) -> list[dict[str, str]] | None:
    if conversation_id is None:
        return explicit_history
    conv = kb.db.get_conversation(conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if explicit_history is not None:
        return explicit_history
    return [
        {"role": str(m["role"]), "content": str(m["content"])}
        for m in conv.get("messages", [])
        if m.get("role") in {"user", "assistant"} and str(m.get("content", "")).strip()
    ]


def _persist_assistant_message(
    kb: KnowledgeBase,
    conversation_id: str,
    response: RAGResponse,
) -> None:
    kb.db.add_message(
        conversation_id,
        role="assistant",
        content=response.answer,
        citations=[c.model_dump(mode="json") for c in response.citations],
        meta={
            "grounded": response.grounded,
            "abstained": response.abstained,
            "invalid_citations": response.invalid_citations,
        },
    )


@router.get("/presets")
def get_presets() -> dict[str, Any]:
    return {
        "llm": [p.model_dump() for p in list_presets()],
        "reranker": RERANKER_PRESETS,
    }


@router.post("/search", response_model=list[RetrievalHit])
def search(payload: SearchRequest, request: Request) -> list[RetrievalHit]:
    kb = _kb(request)
    effective_doc_ids = _resolve_doc_ids_for_tags(kb, payload.doc_ids, payload.tags)
    if effective_doc_ids is not None and len(effective_doc_ids) == 0:
        return []
    return kb.search(
        query=payload.query,
        mode=payload.mode,
        top_k=payload.top_k,
        doc_ids=effective_doc_ids,
        rerank=payload.rerank,
    )


@router.post("/rag/ask", response_model=RAGResponse)
def ask(payload: AskRequest, request: Request) -> RAGResponse:
    kb = _kb(request)
    history = _prepare_conversation_history(kb, payload.conversation_id, payload.history)
    effective_doc_ids = _resolve_doc_ids_for_tags(kb, payload.doc_ids, payload.tags)

    if payload.conversation_id is not None:
        kb.db.add_message(payload.conversation_id, role="user", content=payload.question)

    response = kb.rag.ask(
        question=payload.question,
        top_k=payload.top_k,
        mode=payload.mode,
        doc_ids=effective_doc_ids,
        rerank=payload.rerank,
        history=history,
    )
    saved_wiki_slug: str | None = None
    if payload.save_to_wiki:
        note = kb.wiki.save_rag_note(response, title=payload.note_title)
        saved_wiki_slug = note.slug
    if saved_wiki_slug is not None or payload.conversation_id is not None:
        response = response.model_copy(
            update={
                "saved_wiki_slug": saved_wiki_slug,
                "conversation_id": payload.conversation_id,
            }
        )
    if payload.conversation_id is not None:
        _persist_assistant_message(kb, payload.conversation_id, response)
    return response


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/rag/ask/stream")
def ask_stream(payload: AskRequest, request: Request) -> StreamingResponse:
    kb = _kb(request)
    history = _prepare_conversation_history(kb, payload.conversation_id, payload.history)
    effective_doc_ids = _resolve_doc_ids_for_tags(kb, payload.doc_ids, payload.tags)

    if payload.conversation_id is not None:
        kb.db.add_message(payload.conversation_id, role="user", content=payload.question)

    def event_stream() -> Iterator[str]:
        try:
            for item in kb.rag.stream_ask(
                question=payload.question,
                top_k=payload.top_k,
                mode=payload.mode,
                doc_ids=effective_doc_ids,
                rerank=payload.rerank,
                history=history,
            ):
                event_name = str(item["event"])
                event_data = item["data"]
                if event_name == "done":
                    final_response = RAGResponse.model_validate(event_data)
                    saved_wiki_slug: str | None = None
                    if payload.save_to_wiki:
                        note = kb.wiki.save_rag_note(final_response, title=payload.note_title)
                        saved_wiki_slug = note.slug
                    final_response = final_response.model_copy(
                        update={
                            "saved_wiki_slug": saved_wiki_slug,
                            "conversation_id": payload.conversation_id,
                        }
                    )
                    if payload.conversation_id is not None:
                        _persist_assistant_message(kb, payload.conversation_id, final_response)
                    if isinstance(event_data, dict):
                        event_data = {
                            **event_data,
                            "saved_wiki_slug": saved_wiki_slug,
                            "conversation_id": payload.conversation_id,
                        }
                    else:
                        event_data = final_response.model_dump(mode="json")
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
