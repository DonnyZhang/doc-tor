"""Protocols for LLM completion and embedding providers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol


class LLMProvider(Protocol):
    """Protocol for chat/completion LLM backends."""

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        """Generate a text completion for the given prompt."""
        ...

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
    ) -> dict[str, Any]:
        """Generate a structured JSON object response."""
        ...


class EmbeddingProvider(Protocol):
    """Protocol for text embedding backends."""

    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch of texts into float vectors of length ``dimension``."""
        ...
