"""LLM and embedding provider factories."""

from __future__ import annotations

from doc_tor.config import DEFAULT_OPENAI_BASE_URL, Settings
from doc_tor.llm.base import EmbeddingProvider, LLMProvider
from doc_tor.llm.local import HashingEmbeddingProvider, HeuristicLLMProvider, tokenize_multilingual
from doc_tor.llm.openai_compat import OpenAICompatibleEmbedding, OpenAICompatibleLLM


def create_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLM provider with offline fallback in auto mode."""
    if settings.llm_provider == "local":
        return HeuristicLLMProvider()

    base_url = settings.llm_base_url or DEFAULT_OPENAI_BASE_URL
    is_custom_url = base_url.rstrip("/") != DEFAULT_OPENAI_BASE_URL
    if settings.llm_provider == "openai" or settings.llm_api_key or is_custom_url:
        return OpenAICompatibleLLM(
            base_url=base_url,
            model=settings.llm_model,
            api_key=settings.llm_api_key,
        )
    return HeuristicLLMProvider()


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Instantiate the configured embedding provider with offline fallback in auto mode."""
    if settings.embedding_provider == "local":
        return HashingEmbeddingProvider(dimension=settings.embedding_dim)

    base_url = settings.embedding_base_url or settings.llm_base_url or DEFAULT_OPENAI_BASE_URL
    api_key = settings.embedding_api_key or settings.llm_api_key
    is_custom_emb_url = bool(
        settings.embedding_base_url
        and settings.embedding_base_url.rstrip("/") != DEFAULT_OPENAI_BASE_URL
    )
    if settings.embedding_provider == "openai" or api_key or is_custom_emb_url:
        return OpenAICompatibleEmbedding(
            base_url=base_url,
            model=settings.embedding_model,
            dimension=settings.embedding_dim,
            api_key=api_key,
        )
    return HashingEmbeddingProvider(dimension=settings.embedding_dim)


__all__ = [
    "EmbeddingProvider",
    "HashingEmbeddingProvider",
    "HeuristicLLMProvider",
    "LLMProvider",
    "OpenAICompatibleEmbedding",
    "OpenAICompatibleLLM",
    "create_embedding_provider",
    "create_llm_provider",
    "tokenize_multilingual",
]
