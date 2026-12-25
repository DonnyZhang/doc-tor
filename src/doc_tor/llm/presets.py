"""Free-tier and local OpenAI-compatible provider presets for doc-tor."""

from __future__ import annotations

from pydantic import BaseModel

from doc_tor.config import Settings


class ProviderPreset(BaseModel):
    """Metadata describing an OpenAI-compatible LLM/embedding provider preset."""

    name: str
    display_name: str
    base_url: str
    default_llm_model: str
    default_embedding_model: str | None = None
    requires_api_key: bool = True
    free_tier_note: str = ""
    env_key_hint: str = ""


LLM_PRESETS: dict[str, ProviderPreset] = {
    "gemini": ProviderPreset(
        name="gemini",
        display_name="Google Gemini (AI Studio)",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_llm_model="gemini-3.5-flash-lite",
        default_embedding_model="gemini-embedding-001",
        requires_api_key=True,
        free_tier_note=(
            "Standing free tier via Google AI Studio OpenAI-compatible API "
            "(text: gemini-embedding-001; multimodal: gemini-embedding-2)"
        ),
        env_key_hint="DOC_TOR_LLM_API_KEY",
    ),
    "openrouter": ProviderPreset(
        name="openrouter",
        display_name="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        default_llm_model="google/gemma-4-31b-it:free",
        default_embedding_model=None,
        requires_api_key=True,
        free_tier_note=":free models behind one key with rate limits",
        env_key_hint="DOC_TOR_LLM_API_KEY",
    ),
    "groq": ProviderPreset(
        name="groq",
        display_name="Groq",
        base_url="https://api.groq.com/openai/v1",
        default_llm_model="llama-3.3-70b-versatile",
        default_embedding_model=None,
        requires_api_key=True,
        free_tier_note="Fast standing free tier (chat only; no embeddings)",
        env_key_hint="DOC_TOR_LLM_API_KEY",
    ),
    "cloudflare": ProviderPreset(
        name="cloudflare",
        display_name="Cloudflare Workers AI",
        base_url="https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1",
        default_llm_model="@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        default_embedding_model="@cf/baai/bge-m3",
        requires_api_key=True,
        free_tier_note="10,000 Neurons/day; replace <ACCOUNT_ID> in DOC_TOR_LLM_BASE_URL",
        env_key_hint="DOC_TOR_LLM_API_KEY",
    ),
    "siliconflow": ProviderPreset(
        name="siliconflow",
        display_name="SiliconFlow",
        base_url="https://api.siliconflow.cn/v1",
        default_llm_model="Qwen/Qwen2.5-7B-Instruct",
        default_embedding_model="BAAI/bge-m3",
        requires_api_key=True,
        free_tier_note="Free quota for open LLM, embedding, and reranker models",
        env_key_hint="DOC_TOR_LLM_API_KEY",
    ),
    "ollama": ProviderPreset(
        name="ollama",
        display_name="Ollama (Local)",
        base_url="http://localhost:11434/v1",
        default_llm_model="qwen2.5:7b",
        default_embedding_model="nomic-embed-text",
        requires_api_key=False,
        free_tier_note="Local keyless inference",
        env_key_hint="",
    ),
    "lmstudio": ProviderPreset(
        name="lmstudio",
        display_name="LM Studio (Local)",
        base_url="http://localhost:1234/v1",
        default_llm_model="local-model",
        default_embedding_model=None,
        requires_api_key=False,
        free_tier_note="Local keyless inference",
        env_key_hint="",
    ),
}

RERANKER_PRESETS: dict[str, dict[str, str]] = {
    "jina": {
        "display_name": "Jina AI Reranker",
        "base_url": "https://api.jina.ai/v1",
        "default_model": "jina-reranker-v2-base-multilingual",
        "env_key_hint": "DOC_TOR_RERANKER_API_KEY",
        "free_tier_note": "Free starter quota for multilingual reranking",
    },
    "siliconflow": {
        "display_name": "SiliconFlow Reranker",
        "base_url": "https://api.siliconflow.cn/v1",
        "default_model": "BAAI/bge-reranker-v2-m3",
        "env_key_hint": "DOC_TOR_RERANKER_API_KEY",
        "free_tier_note": "Free quota for open reranker models",
    },
}


def list_presets() -> list[ProviderPreset]:
    """Return all built-in OpenAI-compatible provider presets."""
    return list(LLM_PRESETS.values())


def resolve_preset(name: str) -> ProviderPreset:
    """Resolve a provider preset by name (case-insensitive)."""
    key = name.strip().lower()
    preset = LLM_PRESETS.get(key)
    if preset is None:
        valid = ", ".join(LLM_PRESETS)
        raise ValueError(f"Unknown LLM preset {name!r}. Valid presets: {valid}")
    return preset


def apply_llm_preset(settings: Settings) -> Settings:
    """Return a copy of settings with preset defaults applied to unset fields."""
    preset_name = getattr(settings, "llm_preset", None)
    if not preset_name or not preset_name.strip():
        return settings

    preset = resolve_preset(preset_name)
    explicit_fields = settings.model_fields_set
    updates: dict[str, str] = {}

    if "llm_base_url" not in explicit_fields:
        updates["llm_base_url"] = preset.base_url
    if "llm_model" not in explicit_fields:
        updates["llm_model"] = preset.default_llm_model
    if preset.default_embedding_model is not None:
        if "embedding_base_url" not in explicit_fields:
            updates["embedding_base_url"] = preset.base_url
        if "embedding_model" not in explicit_fields:
            updates["embedding_model"] = preset.default_embedding_model

    return settings.model_copy(update=updates) if updates else settings
