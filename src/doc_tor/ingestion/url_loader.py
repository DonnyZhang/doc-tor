"""URL ingestion loader backed by Jina Reader."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import httpx

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_ENVELOPE_FIELDS = {
    "Title:": "title",
    "URL Source:": "jina_url_source",
    "Published Time:": "published_time",
}
_MARKDOWN_MARKER = "Markdown Content:"


class UrlFetchError(RuntimeError):
    """Raised when fetching a URL via Jina Reader fails."""


def _validate_url(url: str) -> tuple[str, str]:
    """Validate URL scheme and host, returning (cleaned_url, fallback_title)."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL must not be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError(
            f"Unsupported URL scheme {parsed.scheme!r}; only 'http' and 'https' are allowed."
        )
    if not parsed.netloc:
        raise ValueError(f"Invalid URL {cleaned!r}: missing host.")
    fallback_title = f"{parsed.netloc}{parsed.path}".rstrip("/")
    return cleaned, fallback_title


def _parse_jina_envelope(raw_text: str) -> tuple[dict[str, str], str]:
    """Parse Jina Reader text/markdown envelope headers if present."""
    normalized = raw_text.replace("\r\n", "\n").strip()
    if not normalized:
        return {}, ""

    lines = normalized.splitlines()
    envelope: dict[str, str] = {}

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.startswith(_MARKDOWN_MARKER):
            inline_content = stripped[len(_MARKDOWN_MARKER) :].strip()
            body_lines = [inline_content] if inline_content else []
            body_lines.extend(lines[idx + 1 :])
            return envelope, "\n".join(body_lines).strip()

        matched_field = False
        for prefix, key in _ENVELOPE_FIELDS.items():
            if stripped.startswith(prefix):
                value = stripped[len(prefix) :].strip()
                if value:
                    envelope[key] = value
                matched_field = True
                break

        if not matched_field:
            break

    return {}, normalized


def _derive_title(markdown: str, fallback: str) -> str:
    """Derive a title from the first Markdown H1 heading outside code fences."""
    in_code_block = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue
        match = _H1_RE.match(line)
        if match:
            return match.group(1).strip()
    return fallback


class JinaReaderClient:
    """Fetch web pages as clean Markdown via Jina Reader."""

    def __init__(
        self,
        base_url: str = "https://r.jina.ai",
        api_key: str | None = None,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.transport = transport

    def fetch(self, url: str) -> tuple[str, str, dict[str, Any]]:
        """Fetch a URL and return (title, markdown, metadata)."""
        cleaned_url, fallback_title = _validate_url(url)
        target_url = f"{self.base_url.rstrip('/')}/{cleaned_url}"

        headers = {"Accept": "text/markdown"}
        if self.api_key and self.api_key.strip():
            headers["Authorization"] = f"Bearer {self.api_key.strip()}"

        try:
            with httpx.Client(
                timeout=self.timeout,
                transport=self.transport,
                follow_redirects=True,
            ) as client:
                response = client.get(target_url, headers=headers)
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 429:
                raise UrlFetchError(
                    f"Jina Reader rate limit exceeded (HTTP 429) for {cleaned_url}. "
                    "Set DOC_TOR_JINA_API_KEY to increase rate limits."
                ) from exc
            raise UrlFetchError(
                f"Jina Reader returned HTTP {status} for {cleaned_url}."
            ) from exc
        except httpx.RequestError as exc:
            raise UrlFetchError(
                f"Failed to fetch {cleaned_url} via Jina Reader: {exc}"
            ) from exc

        envelope, markdown = _parse_jina_envelope(response.text)
        title = envelope.get("title") or _derive_title(markdown, fallback_title)

        metadata: dict[str, Any] = {
            "source_url": cleaned_url,
            "fetcher": "jina-reader",
        }
        if "jina_url_source" in envelope:
            metadata["jina_url_source"] = envelope["jina_url_source"]
        if "published_time" in envelope:
            metadata["published_time"] = envelope["published_time"]

        return title, markdown, metadata
