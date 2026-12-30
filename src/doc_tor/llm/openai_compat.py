"""OpenAI-compatible HTTP LLM and embedding providers (OpenAI, DeepSeek, Ollama, vLLM)."""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Iterator, Sequence
from typing import Any

import httpx

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_AFTER_SECONDS = 10.0


def _extract_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    fence_match = _JSON_FENCE_RE.search(stripped)
    candidate = fence_match.group(1).strip() if fence_match else stripped
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return {}
        try:
            parsed = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    if not math.isfinite(seconds):
        return None
    return min(max(seconds, 0.0), _MAX_RETRY_AFTER_SECONDS)


def _retry_delay(
    attempt: int,
    retry_backoff: float,
    response: httpx.Response | None = None,
) -> float:
    if response is not None:
        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
        if retry_after is not None:
            return retry_after
    return max(0.0, retry_backoff * (2**attempt))


def _post_json_with_retry(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    max_retries: int,
    retry_backoff: float,
) -> dict[str, Any]:
    attempts = max(0, max_retries)
    for attempt in range(attempts + 1):
        try:
            response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException:
            # Never blindly retry timed-out inference calls (would multiply wall-clock wait).
            raise
        except httpx.TransportError:
            if attempt >= attempts:
                raise
            delay = _retry_delay(attempt, retry_backoff)
            if delay > 0:
                time.sleep(delay)
            continue

        if response.status_code in _RETRYABLE_STATUS_CODES and attempt < attempts:
            delay = _retry_delay(attempt, retry_backoff, response)
            if delay > 0:
                time.sleep(delay)
            continue

        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data

    raise AssertionError("unreachable")  # pragma: no cover


class _RetryingHTTPClient:
    """Shared HTTP client lifecycle and retry helper for OpenAI-compatible endpoints."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout: float = 120.0,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self._transport = transport
        self._client: httpx.Client | None = None

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(timeout=self.timeout, transport=self._transport)
        return self._client

    def close(self) -> None:
        """Close the underlying HTTP client if open."""
        if self._client is not None and not self._client.is_closed:
            self._client.close()
        self._client = None

    def _post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        return _post_json_with_retry(
            self._get_client(),
            url,
            self._headers(),
            payload,
            max_retries=self.max_retries,
            retry_backoff=self.retry_backoff,
        )


_FAILOVER_STATUS_CODES = frozenset({402, 422, 429, 500, 502, 503, 504})


class OpenAICompatibleLLM(_RetryingHTTPClient):
    """HTTP client for any OpenAI-compatible /chat/completions endpoint."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 120.0,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        max_tokens: int | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
            transport=transport,
        )
        candidates = [m.strip() for m in str(model).split(",") if m.strip()]
        self.fallback_models = candidates or [str(model).strip()]
        self.model = self.fallback_models[0]
        self.max_tokens = max_tokens

    def _build_payload(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        *,
        model_override: str | None = None,
        stream: bool = False,
    ) -> dict[str, Any]:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": model_override or self.model,
            "messages": messages,
            "temperature": temperature,
        }
        effective_max_tokens = self.max_tokens if max_tokens is None else max_tokens
        if effective_max_tokens is not None:
            payload["max_tokens"] = effective_max_tokens
        if stream:
            payload["stream"] = True
        return payload

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> str:
        last_exc: Exception | None = None
        for idx, candidate in enumerate(self.fallback_models):
            payload = self._build_payload(
                prompt,
                system=system,
                temperature=temperature,
                max_tokens=max_tokens,
                model_override=candidate,
            )
            try:
                data = self._post_json(f"{self.base_url}/chat/completions", payload)
                content = data["choices"][0]["message"]["content"]
                if content is None:
                    raise ValueError(f"Empty response content from model {candidate}")
                self.model = candidate
                return str(content).strip()
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if (
                    idx + 1 < len(self.fallback_models)
                    and exc.response.status_code in _FAILOVER_STATUS_CODES
                ):
                    continue
                raise
            except (httpx.RequestError, KeyError, IndexError, TypeError, ValueError) as exc:
                last_exc = exc
                if idx + 1 < len(self.fallback_models):
                    continue
                raise
        assert last_exc is not None  # pragma: no cover
        raise last_exc

    def stream(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> Iterator[str]:
        """Stream text deltas from an OpenAI-compatible SSE /chat/completions endpoint."""
        url = f"{self.base_url}/chat/completions"
        last_exc: Exception | None = None
        for idx, candidate in enumerate(self.fallback_models):
            payload = self._build_payload(
                prompt,
                system=system,
                temperature=temperature,
                max_tokens=max_tokens,
                model_override=candidate,
                stream=True,
            )
            emitted = False
            try:
                with self._get_client().stream(
                    "POST", url, headers=self._headers(), json=payload
                ) as resp:
                    resp.raise_for_status()
                    self.model = candidate
                    for raw_line in resp.iter_lines():
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        body = line[5:].strip()
                        if body == "[DONE]":
                            break
                        try:
                            event = json.loads(body)
                        except json.JSONDecodeError:
                            continue
                        choices = event.get("choices")
                        if not isinstance(choices, list) or not choices:
                            continue
                        delta = choices[0].get("delta")
                        if isinstance(delta, dict):
                            content = delta.get("content")
                            if isinstance(content, str) and content:
                                emitted = True
                                yield content
                return
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if (
                    not emitted
                    and idx + 1 < len(self.fallback_models)
                    and exc.response.status_code in _FAILOVER_STATUS_CODES
                ):
                    continue
                raise
            except httpx.RequestError as exc:
                last_exc = exc
                if not emitted and idx + 1 < len(self.fallback_models):
                    continue
                raise
        if last_exc is not None:  # pragma: no cover
            raise last_exc

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
    ) -> dict[str, Any]:
        json_system = (system + "\n\n" if system else "") + (
            "Respond with a single valid JSON object only."
        )
        raw = self.complete(prompt, system=json_system, temperature=0.0)
        return _extract_json_object(raw)


class OpenAICompatibleEmbedding(_RetryingHTTPClient):
    """HTTP client for any OpenAI-compatible /embeddings endpoint."""

    def __init__(
        self,
        base_url: str,
        model: str,
        dimension: int = 1536,
        api_key: str | None = None,
        timeout: float = 60.0,
        batch_size: int = 64,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        super().__init__(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
            transport=transport,
        )
        self.model = model
        self.dimension = dimension
        self.batch_size = batch_size

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        url = f"{self.base_url}/embeddings"
        text_list = list(texts)
        vectors: list[list[float]] = []

        for start in range(0, len(text_list), self.batch_size):
            batch = text_list[start : start + self.batch_size]
            payload = {"model": self.model, "input": batch}
            data = self._post_json(url, payload)
            items = sorted(data["data"], key=lambda x: x.get("index", 0))
            vectors.extend([float(v) for v in item["embedding"]] for item in items)

        if vectors:
            self.dimension = len(vectors[0])
        return vectors
