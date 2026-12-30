"""Per-request Bring-Your-Own-Key (BYOK) LLM override via HTTP headers.

Uses ``contextvars.ContextVar`` so concurrent requests on Cloud Run remain
strictly isolated without mutating the shared ``KnowledgeBase`` singleton.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from doc_tor.config import DEFAULT_OPENAI_BASE_URL
from doc_tor.llm.base import LLMProvider
from doc_tor.llm.local import HeuristicLLMProvider
from doc_tor.llm.openai_compat import OpenAICompatibleLLM
from doc_tor.llm.presets import resolve_preset

logger = logging.getLogger(__name__)

# Use X-DocTor-LLM-* (not X-Google-*) because Cloud Run GFE strips X-Google-* headers.
HEADER_LLM_API_KEY = "x-doctor-llm-api-key"
HEADER_LLM_PRESET = "x-doctor-llm-preset"
HEADER_LLM_PROVIDER = "x-doctor-llm-provider"
HEADER_LLM_BASE_URL = "x-doctor-llm-base-url"
HEADER_LLM_MODEL = "x-doctor-llm-model"


@dataclass(frozen=True)
class BYOKLLMConfig:
    """Validated per-request BYOK LLM configuration."""

    api_key: str
    base_url: str
    model: str
    preset: str | None = None
    provider: str = "openai"


_ACTIVE_BYOK_LLM: ContextVar[LLMProvider | None] = ContextVar(
    "doc_tor_active_byok_llm",
    default=None,
)
_ACTIVE_BYOK_META: ContextVar[dict[str, str] | None] = ContextVar(
    "doc_tor_active_byok_meta",
    default=None,
)


def _header_get(headers: Mapping[str, str], target: str) -> str:
    lower = target.lower()
    for key, val in headers.items():
        if key.lower() == lower:
            return (val or "").strip()
    return ""


def _is_valid_http_url(url: str) -> bool:
    if not url or any(ch.isspace() for ch in url):
        return False
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def parse_byok_headers(headers: Mapping[str, str]) -> BYOKLLMConfig | None:
    """Extract and validate BYOK LLM headers; returns ``None`` if no key is provided."""
    api_key = _header_get(headers, HEADER_LLM_API_KEY)
    if not api_key:
        return None
    if any(ch in api_key for ch in ("\r", "\n")):
        logger.warning("Ignoring BYOK header with invalid control characters")
        return None

    preset_name = _header_get(headers, HEADER_LLM_PRESET).lower() or None
    preset = resolve_preset(preset_name) if preset_name else None

    provider = _header_get(headers, HEADER_LLM_PROVIDER).lower() or "openai"
    raw_base_url = _header_get(headers, HEADER_LLM_BASE_URL)
    raw_model = _header_get(headers, HEADER_LLM_MODEL)

    base_url = raw_base_url or (preset.base_url if preset else DEFAULT_OPENAI_BASE_URL)
    model = raw_model or (preset.default_llm_model if preset else "gemini-3.5-flash-lite")

    if not _is_valid_http_url(base_url):
        logger.warning("Ignoring BYOK override with invalid base_url scheme: %s", base_url[:60])
        return None

    return BYOKLLMConfig(
        api_key=api_key,
        base_url=base_url.rstrip("/"),
        model=model,
        preset=preset.name if preset else preset_name,
        provider=provider,
    )


def get_active_byok_meta() -> dict[str, str] | None:
    """Return non-secret metadata for the active per-request BYOK override, if any."""
    return _ACTIVE_BYOK_META.get()


def is_byok_active() -> bool:
    """Return True when the current execution context has an active BYOK LLM override."""
    return _ACTIVE_BYOK_LLM.get() is not None


@contextmanager
def byok_llm_context(
    headers: Mapping[str, str],
    *,
    timeout: float = 90.0,
    max_retries: int = 2,
) -> Iterator[BYOKLLMConfig | None]:
    """Activate a per-request BYOK LLM provider for the duration of the context."""
    cfg = parse_byok_headers(headers)
    if cfg is None:
        yield None
        return

    provider = OpenAICompatibleLLM(
        base_url=cfg.base_url,
        model=cfg.model,
        api_key=cfg.api_key,
        timeout=timeout,
        max_retries=max_retries,
    )
    meta = {
        "source": "byok",
        "provider": cfg.provider,
        "base_url": cfg.base_url,
        "model": cfg.model,
        "preset": cfg.preset or "",
    }
    tok_llm = _ACTIVE_BYOK_LLM.set(provider)
    tok_meta = _ACTIVE_BYOK_META.set(meta)
    try:
        yield cfg
    finally:
        _ACTIVE_BYOK_LLM.reset(tok_llm)
        _ACTIVE_BYOK_META.reset(tok_meta)
        with suppress(Exception):
            provider.close()


def unwrap_llm(llm: LLMProvider | None) -> LLMProvider | None:
    """Return the currently active concrete LLM provider (unwrapping RequestScopedLLM)."""
    if isinstance(llm, RequestScopedLLM):
        return llm.active
    return llm


def is_real_llm(llm: LLMProvider | None) -> bool:
    """Return True if the effective provider is a real (non-heuristic) LLM."""
    concrete = unwrap_llm(llm)
    return concrete is not None and not isinstance(concrete, HeuristicLLMProvider)


class RequestScopedLLM:
    """Proxy delegating to the per-request BYOK LLM if active, else the default provider."""

    def __init__(self, default: LLMProvider) -> None:
        self._default = default

    @property
    def default(self) -> LLMProvider:
        return self._default

    @property
    def active(self) -> LLMProvider:
        override = _ACTIVE_BYOK_LLM.get()
        return override if override is not None else self._default

    @property
    def is_byok(self) -> bool:
        return _ACTIVE_BYOK_LLM.get() is not None

    @property
    def model(self) -> str:
        return str(getattr(self.active, "model", ""))

    @property
    def base_url(self) -> str:
        return str(getattr(self.active, "base_url", ""))

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        return self.active.complete(prompt, system=system, temperature=temperature)

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
    ) -> dict[str, Any]:
        return self.active.complete_json(prompt, system=system)

    def stream(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> Iterator[str]:
        active = self.active
        stream_fn = getattr(active, "stream", None)
        if callable(stream_fn):
            yield from stream_fn(prompt, system=system, temperature=temperature)
            return
        text = active.complete(prompt, system=system, temperature=temperature)
        if text:
            yield text

    def close(self) -> None:
        close_fn = getattr(self._default, "close", None)
        if callable(close_fn):
            close_fn()
