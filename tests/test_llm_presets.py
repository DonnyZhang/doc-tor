"""Tests for free-tier and local OpenAI-compatible LLM/embedding presets."""

from __future__ import annotations

import pytest

from doc_tor.config import Settings
from doc_tor.llm import (
    LLM_PRESETS,
    RERANKER_PRESETS,
    HashingEmbeddingProvider,
    HeuristicLLMProvider,
    OpenAICompatibleEmbedding,
    OpenAICompatibleLLM,
    ProviderPreset,
    apply_llm_preset,
    create_embedding_provider,
    create_llm_provider,
    list_presets,
    resolve_preset,
)


def test_list_and_resolve_presets() -> None:
    presets = list_presets()
    assert len(presets) == len(LLM_PRESETS)
    assert all(isinstance(p, ProviderPreset) for p in presets)

    expected = {"gemini", "openrouter", "groq", "cloudflare", "siliconflow", "ollama", "lmstudio"}
    assert set(LLM_PRESETS) == expected

    assert resolve_preset("GeMiNi").name == "gemini"
    assert resolve_preset("  OLLAMA ").base_url == "http://localhost:11434/v1"

    with pytest.raises(ValueError, match="Unknown LLM preset"):
        resolve_preset("nonexistent-provider")

    assert "jina" in RERANKER_PRESETS
    assert RERANKER_PRESETS["jina"]["base_url"] == "https://api.jina.ai/v1"
    assert "siliconflow" in RERANKER_PRESETS
    assert RERANKER_PRESETS["siliconflow"]["base_url"] == "https://api.siliconflow.cn/v1"


def test_github_models_not_in_presets() -> None:
    lowered_keys = {k.lower() for k in LLM_PRESETS}
    assert "github" not in lowered_keys
    assert "github-models" not in lowered_keys
    assert "github_models" not in lowered_keys
    for preset in LLM_PRESETS.values():
        assert "models.inference.ai.azure.com" not in preset.base_url
        assert "models.github.ai" not in preset.base_url


def test_apply_llm_preset_respects_explicit_overrides() -> None:
    settings = Settings(
        llm_preset="gemini",
        llm_model="gemini-2.5-pro",
        llm_base_url="https://proxy.example.com/v1",
    )
    effective = apply_llm_preset(settings)

    assert effective.llm_model == "gemini-2.5-pro"
    assert effective.llm_base_url == "https://proxy.example.com/v1"
    assert effective.embedding_base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert effective.embedding_model == "gemini-embedding-001"

    # Original settings object is not mutated
    assert settings.embedding_base_url is None


def test_apply_llm_preset_fills_defaults_for_unset_fields() -> None:
    settings = Settings(llm_preset="siliconflow")
    effective = apply_llm_preset(settings)

    assert effective.llm_base_url == "https://api.siliconflow.cn/v1"
    assert effective.llm_model == "Qwen/Qwen2.5-7B-Instruct"
    assert effective.embedding_base_url == "https://api.siliconflow.cn/v1"
    assert effective.embedding_model == "BAAI/bge-m3"


def test_create_llm_provider_ollama_keyless_and_local_override() -> None:
    ollama_settings = Settings(llm_preset="ollama", llm_timeout=180.0, llm_max_retries=1)
    llm = create_llm_provider(ollama_settings)
    assert isinstance(llm, OpenAICompatibleLLM)
    assert llm.base_url == "http://localhost:11434/v1"
    assert llm.model == "qwen2.5:7b"
    assert llm.api_key is None
    assert llm.timeout == 180.0
    assert llm.max_retries == 1

    local_override = Settings(llm_preset="ollama", llm_provider="local")
    assert isinstance(create_llm_provider(local_override), HeuristicLLMProvider)


def test_custom_llm_base_url_enables_embedding_provider_in_auto_mode() -> None:
    settings = Settings(
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_model="qwen2.5:3b",
        embedding_model="bge-m3",
        embedding_timeout=90.0,
    )
    emb = create_embedding_provider(settings)
    assert isinstance(emb, OpenAICompatibleEmbedding)
    assert emb.base_url == "http://127.0.0.1:11434/v1"
    assert emb.model == "bge-m3"
    assert emb.timeout == 90.0


@pytest.mark.parametrize("preset", ["groq", "openrouter", "lmstudio"])
def test_create_embedding_provider_chat_only_preset_falls_back_to_hashing(preset: str) -> None:
    settings = Settings(llm_preset=preset, llm_api_key="test-key")
    emb = create_embedding_provider(settings)
    assert isinstance(emb, HashingEmbeddingProvider)


def test_create_embedding_provider_chat_only_allows_explicit_override() -> None:
    with_url = Settings(
        llm_preset="groq",
        llm_api_key="gsk-test",
        embedding_base_url="http://localhost:11434/v1",
        embedding_model="nomic-embed-text",
    )
    emb = create_embedding_provider(with_url)
    assert isinstance(emb, OpenAICompatibleEmbedding)
    assert emb.base_url == "http://localhost:11434/v1"
    assert emb.model == "nomic-embed-text"

    with_provider = Settings(
        llm_preset="openrouter",
        llm_api_key="or-test",
        embedding_provider="openai",
    )
    assert isinstance(create_embedding_provider(with_provider), OpenAICompatibleEmbedding)


@pytest.mark.parametrize(
    ("preset", "api_key", "expected_url", "expected_model"),
    [
        (
            "gemini",
            "gm-test",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "gemini-embedding-001",
        ),
        (
            "ollama",
            None,
            "http://localhost:11434/v1",
            "nomic-embed-text",
        ),
        (
            "siliconflow",
            "sf-test",
            "https://api.siliconflow.cn/v1",
            "BAAI/bge-m3",
        ),
    ],
)
def test_create_embedding_provider_uses_openai_compat_when_preset_has_embeddings(
    preset: str,
    api_key: str | None,
    expected_url: str,
    expected_model: str,
) -> None:
    settings = Settings(llm_preset=preset, llm_api_key=api_key)
    emb = create_embedding_provider(settings)
    assert isinstance(emb, OpenAICompatibleEmbedding)
    assert emb.base_url == expected_url
    assert emb.model == expected_model
