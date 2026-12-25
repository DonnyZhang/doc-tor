"""Pydantic v2 models for persisted multi-turn conversations."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ConversationMessage(BaseModel):
    """Single persisted message inside a conversation."""

    id: str
    conversation_id: str
    role: str
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class ConversationSummary(BaseModel):
    """Lightweight conversation metadata for list views."""

    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int = 0


class ConversationDetail(ConversationSummary):
    """Full conversation including ordered message history."""

    messages: list[ConversationMessage] = Field(default_factory=list)


class CreateConversationRequest(BaseModel):
    """Request body for creating a new conversation."""

    title: str = "New Chat"


class RenameConversationRequest(BaseModel):
    """Request body for renaming an existing conversation."""

    title: str = Field(min_length=1)


class AppendMessageRequest(BaseModel):
    """Request body for appending a message to a conversation."""

    role: Literal["user", "assistant", "system"]
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)
