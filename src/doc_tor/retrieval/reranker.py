"""Pluggable post-fusion rerankers (NoOp, lexical overlap, and HTTP API)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlparse

import httpx

from doc_tor.llm import tokenize_multilingual
from doc_tor.models.retrieval import RetrievalHit

if TYPE_CHECKING:
    from doc_tor.config import Settings

DEFAULT_RERANKER_MODEL = "jina-reranker-v2-base-multilingual"
_KEYED_HOSTED_RERANKER_HOSTS = frozenset(
    {
        "api.jina.ai",
        "api.siliconflow.cn",
        "api.cohere.com",
        "api.cohere.ai",
    }
)


class RerankError(RuntimeError):
    """Raised when an HTTP reranker call fails or returns an invalid payload."""


class Reranker(Protocol):
    """Protocol for reranking fused retrieval hits."""

    def rerank(self, query: str, hits: list[RetrievalHit], top_k: int) -> list[RetrievalHit]:
        """Return up to ``top_k`` reranked hits."""
        ...


class NoOpReranker:
    """Pass-through reranker that preserves existing retrieval order."""

    def rerank(self, query: str, hits: list[RetrievalHit], top_k: int) -> list[RetrievalHit]:
        if top_k <= 0 or not hits:
            return []
        return hits[:top_k]


class LexicalOverlapReranker:
    """Deterministic offline reranker based on multilingual token overlap and phrase match."""

    def __init__(self, phrase_boost: float = 0.5) -> None:
        self.phrase_boost = phrase_boost

    def rerank(self, query: str, hits: list[RetrievalHit], top_k: int) -> list[RetrievalHit]:
        if top_k <= 0 or not hits:
            return []

        cleaned_query = query.strip().lower()
        q_tokens = set(tokenize_multilingual(cleaned_query))

        scored: list[tuple[float, RetrievalHit]] = []
        for hit in hits:
            if not q_tokens:
                score = 0.0
            else:
                d_tokens = set(tokenize_multilingual(hit.content))
                overlap = len(q_tokens & d_tokens) / len(q_tokens)
                boost = (
                    self.phrase_boost
                    if cleaned_query and cleaned_query in hit.content.lower()
                    else 0.0
                )
                score = overlap + boost

            updated_hit = hit.model_copy(
                update={
                    "score": round(score, 6),
                    "scores_by_channel": {**hit.scores_by_channel, "rerank": round(score, 4)},
                }
            )
            scored.append((score, updated_hit))

        # Python sort is stable, so ties preserve the original fused ordering.
        scored.sort(key=lambda item: -item[0])
        return [hit for _, hit in scored[:top_k]]


class HTTPReranker:
    """HTTP reranker compatible with Jina AI, SiliconFlow, and Cohere JSON APIs."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        cleaned_url = base_url.strip().rstrip("/")
        if not cleaned_url:
            raise ValueError("Reranker base_url must not be empty.")
        self.base_url = cleaned_url
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key and self.api_key.strip():
            headers["Authorization"] = f"Bearer {self.api_key.strip()}"
        return headers

    def _parse_results(self, data: Any, num_hits: int) -> list[tuple[int, float]]:
        if not isinstance(data, dict):
            raise RerankError("Invalid reranker response: expected a JSON object.")

        if isinstance(data.get("results"), list):
            items = data["results"]
            score_key = "relevance_score"
        elif isinstance(data.get("data"), list):
            items = data["data"]
            score_key = "score"
        else:
            raise RerankError(
                "Invalid reranker response: expected a list in 'results' or 'data'."
            )

        parsed: list[tuple[int, float]] = []
        seen_indices: set[int] = set()
        for item in items:
            if not isinstance(item, dict):
                raise RerankError("Invalid reranker response item: expected a JSON object.")
            idx = item.get("index")
            raw_score = item.get(score_key)
            if isinstance(idx, bool) or not isinstance(idx, int):
                raise RerankError(f"Invalid reranker item index: {idx!r}.")
            if not (0 <= idx < num_hits):
                raise RerankError(
                    f"Reranker item index {idx} out of range for {num_hits} documents."
                )
            if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
                raise RerankError(
                    f"Invalid reranker score for field {score_key!r}: {raw_score!r}."
                )
            if idx in seen_indices:
                continue
            seen_indices.add(idx)
            parsed.append((idx, float(raw_score)))

        parsed.sort(key=lambda pair: -pair[1])
        return parsed

    def rerank(self, query: str, hits: list[RetrievalHit], top_k: int) -> list[RetrievalHit]:
        if top_k <= 0 or not hits:
            return []

        url = f"{self.base_url}/rerank"
        payload = {
            "model": self.model,
            "query": query,
            "documents": [h.content for h in hits],
            "top_n": top_k,
        }

        try:
            with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
                response = client.post(url, headers=self._headers(), json=payload)
                response.raise_for_status()
                data = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 429:
                raise RerankError(
                    f"Rerank request to {url} was rate-limited (HTTP 429). "
                    "Retry later or configure/upgrade DOC_TOR_RERANKER_API_KEY."
                ) from exc
            raise RerankError(f"Rerank request to {url} failed with HTTP {status}.") from exc
        except httpx.RequestError as exc:
            raise RerankError(f"Rerank request to {url} failed: {exc}") from exc
        except ValueError as exc:
            raise RerankError(f"Rerank response from {url} was not valid JSON: {exc}") from exc

        ranked = self._parse_results(data, len(hits))
        reranked: list[RetrievalHit] = []
        for idx, score in ranked[:top_k]:
            hit = hits[idx]
            reranked.append(
                hit.model_copy(
                    update={
                        "score": round(score, 6),
                        "scores_by_channel": {**hit.scores_by_channel, "rerank": round(score, 4)},
                    }
                )
            )
        return reranked


def create_reranker(settings: Settings) -> Reranker:
    """Instantiate the configured reranker from runtime settings."""
    provider = settings.reranker_provider
    base_url = (settings.reranker_base_url or "").strip()
    api_key = (
        settings.reranker_api_key.strip()
        if settings.reranker_api_key and settings.reranker_api_key.strip()
        else None
    )
    model = settings.reranker_model
    timeout = settings.reranker_timeout

    if provider == "none":
        return NoOpReranker()
    if provider == "lexical":
        return LexicalOverlapReranker()
    if provider == "http":
        if not base_url:
            raise ValueError(
                "DOC_TOR_RERANKER_BASE_URL must be set when reranker_provider='http'."
            )
        return HTTPReranker(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout=timeout,
        )
    if provider == "auto":
        if not base_url:
            return NoOpReranker()
        host = (urlparse(base_url).hostname or "").lower()
        if api_key or host not in _KEYED_HOSTED_RERANKER_HOSTS:
            return HTTPReranker(
                base_url=base_url,
                model=model,
                api_key=api_key,
                timeout=timeout,
            )
        return NoOpReranker()

    raise ValueError(
        f"Unsupported reranker_provider {provider!r}; expected one of: "
        "'none', 'auto', 'http', 'lexical'."
    )
