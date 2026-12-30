"""LLM and embedding provider factories."""

from __future__ import annotations

from doc_tor.config import DEFAULT_OPENAI_BASE_URL, Settings
from doc_tor.llm.base import EmbeddingProvider, LLMProvider
from doc_tor.llm.byok import (
    BYOKLLMConfig,
    RequestScopedLLM,
    byok_llm_context,
    get_active_byok_meta,
    is_byok_active,
    is_real_llm,
    parse_byok_headers,
    unwrap_llm,
)
from doc_tor.llm.local import HashingEmbeddingProvider, HeuristicLLMProvider, tokenize_multilingual
from doc_tor.llm.openai_compat import OpenAICompatibleEmbedding, OpenAICompatibleLLM
from doc_tor.llm.presets import (
    LLM_PRESETS,
    RERANKER_PRESETS,
    ProviderPreset,
    apply_llm_preset,
    list_presets,
    resolve_preset,
)


def create_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLM provider with offline fallback in auto mode."""
    effective = apply_llm_preset(settings)
    if effective.llm_provider == "local":
        return HeuristicLLMProvider()

    base_url = effective.llm_base_url or DEFAULT_OPENAI_BASE_URL
    is_custom_url = base_url.rstrip("/") != DEFAULT_OPENAI_BASE_URL
    preset_name = getattr(effective, "llm_preset", None)
    has_preset = bool(preset_name and preset_name.strip())
    if (
        effective.llm_provider == "openai"
        or effective.llm_api_key
        or is_custom_url
        or has_preset
    ):
        return OpenAICompatibleLLM(
            base_url=base_url,
            model=effective.llm_model,
            api_key=effective.llm_api_key,
            timeout=effective.llm_timeout,
            max_retries=effective.llm_max_retries,
        )
    return HeuristicLLMProvider()


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Instantiate the configured embedding provider with offline fallback in auto mode."""
    effective = apply_llm_preset(settings)
    if effective.embedding_provider == "local":
        return HashingEmbeddingProvider(dimension=effective.embedding_dim)

    preset_name = getattr(effective, "llm_preset", None)
    preset = resolve_preset(preset_name) if preset_name and preset_name.strip() else None
    if (
        effective.embedding_provider == "auto"
        and preset is not None
        and preset.default_embedding_model is None
        and not settings.embedding_base_url
    ):
        return HashingEmbeddingProvider(dimension=effective.embedding_dim)

    base_url = effective.embedding_base_url or effective.llm_base_url or DEFAULT_OPENAI_BASE_URL
    api_key = effective.embedding_api_key or effective.llm_api_key
    is_custom_emb_url = bool(
        effective.embedding_base_url
        and effective.embedding_base_url.rstrip("/") != DEFAULT_OPENAI_BASE_URL
    )
    is_custom_llm_url = bool(
        effective.llm_base_url
        and effective.llm_base_url.rstrip("/") != DEFAULT_OPENAI_BASE_URL
    )
    if (
        effective.embedding_provider == "openai"
        or api_key
        or is_custom_emb_url
        or is_custom_llm_url
    ):
        return OpenAICompatibleEmbedding(
            base_url=base_url,
            model=effective.embedding_model,
            dimension=effective.embedding_dim,
            api_key=api_key,
            timeout=effective.embedding_timeout,
            max_retries=effective.llm_max_retries,
        )
    return HashingEmbeddingProvider(dimension=effective.embedding_dim)


__all__ = [
    "BYOKLLMConfig",
    "LLM_PRESETS",
    "RERANKER_PRESETS",
    "EmbeddingProvider",
    "HashingEmbeddingProvider",
    "HeuristicLLMProvider",
    "LLMProvider",
    "OpenAICompatibleEmbedding",
    "OpenAICompatibleLLM",
    "ProviderPreset",
    "RequestScopedLLM",
    "apply_llm_preset",
    "byok_llm_context",
    "create_embedding_provider",
    "create_llm_provider",
    "get_active_byok_meta",
    "is_byok_active",
    "is_real_llm",
    "list_presets",
    "parse_byok_headers",
    "resolve_preset",
    "tokenize_multilingual",
    "unwrap_llm",
]
