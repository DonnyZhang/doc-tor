"""Conversation persistence and message history REST API routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from doc_tor.models.conversation import (
    AppendMessageRequest,
    ConversationDetail,
    ConversationMessage,
    ConversationSummary,
    CreateConversationRequest,
    RenameConversationRequest,
)
from doc_tor.pipeline import KnowledgeBase

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


@router.get("", response_model=list[ConversationSummary])
def list_conversations(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ConversationSummary]:
    rows = _kb(request).db.list_conversations(limit=limit)
    return [ConversationSummary.model_validate(r) for r in rows]


@router.post("", response_model=ConversationSummary)
def create_conversation(
    payload: CreateConversationRequest,
    request: Request,
) -> ConversationSummary:
    row = _kb(request).db.create_conversation(title=payload.title)
    return ConversationSummary.model_validate(row)


@router.get("/{conv_id}", response_model=ConversationDetail)
def get_conversation(conv_id: str, request: Request) -> ConversationDetail:
    row = _kb(request).db.get_conversation(conv_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Conversation not found: {conv_id}")
    return ConversationDetail.model_validate(row)


@router.patch("/{conv_id}", response_model=ConversationSummary)
def rename_conversation(
    conv_id: str,
    payload: RenameConversationRequest,
    request: Request,
) -> ConversationSummary:
    row = _kb(request).db.rename_conversation(conv_id, title=payload.title)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Conversation not found: {conv_id}")
    return ConversationSummary.model_validate(row)


@router.delete("/{conv_id}")
def delete_conversation(conv_id: str, request: Request) -> dict[str, object]:
    deleted = _kb(request).db.delete_conversation(conv_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Conversation not found: {conv_id}")
    return {"deleted": True, "conversation_id": conv_id}


@router.post("/{conv_id}/messages", response_model=ConversationMessage)
def append_message(
    conv_id: str,
    payload: AppendMessageRequest,
    request: Request,
) -> ConversationMessage:
    try:
        row = _kb(request).db.add_message(
            conversation_id=conv_id,
            role=payload.role,
            content=payload.content,
            citations=payload.citations,
            meta=payload.meta,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Conversation not found: {conv_id}") from exc
    return ConversationMessage.model_validate(row)
