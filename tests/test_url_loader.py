"""Tests for Jina Reader URL loader."""

from __future__ import annotations

import httpx
import pytest

from doc_tor.ingestion.url_loader import JinaReaderClient, UrlFetchError


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/resource",
        "",
        "   ",
        "https://",
        "http:///no-host",
        "example.com/no-scheme",
    ],
)
def test_invalid_urls_raise_value_error(bad_url: str) -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, text="should not run")

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError):
        client.fetch(bad_url)
    assert not called


def test_keyless_vs_keyed_authorization_header() -> None:
    captured_headers: list[dict[str, str]] = []
    captured_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        captured_headers.append(dict(request.headers))
        return httpx.Response(200, text="# Hello\n\nBody.")

    transport = httpx.MockTransport(handler)

    keyless = JinaReaderClient(base_url="https://r.jina.ai/", transport=transport)
    keyless.fetch("https://example.com/docs")

    keyed = JinaReaderClient(
        base_url="https://r.jina.ai",
        api_key="jina_secret_token",
        transport=transport,
    )
    keyed.fetch("https://example.com/docs")

    assert captured_urls == [
        "https://r.jina.ai/https://example.com/docs",
        "https://r.jina.ai/https://example.com/docs",
    ]
    assert captured_headers[0]["accept"] == "text/markdown"
    assert "authorization" not in captured_headers[0]
    assert captured_headers[1]["accept"] == "text/markdown"
    assert captured_headers[1]["authorization"] == "Bearer jina_secret_token"


def test_parses_jina_reader_envelope() -> None:
    envelope = (
        "Title: Example Guide\n"
        "\n"
        "URL Source: https://example.com/guide\n"
        "\n"
        "Published Time: 2026-01-15T10:00:00Z\n"
        "\n"
        "Markdown Content:\n"
        "# Example Guide\n"
        "\n"
        "Clean body paragraph.\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=envelope)

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    title, markdown, metadata = client.fetch("https://example.com/guide")

    assert title == "Example Guide"
    assert markdown == "# Example Guide\n\nClean body paragraph."
    assert "Title:" not in markdown
    assert "URL Source:" not in markdown
    assert "Markdown Content:" not in markdown
    assert metadata == {
        "source_url": "https://example.com/guide",
        "fetcher": "jina-reader",
        "jina_url_source": "https://example.com/guide",
        "published_time": "2026-01-15T10:00:00Z",
    }


def test_plain_markdown_infers_title_from_first_h1() -> None:
    body = "```markdown\n# Not a title\n```\n\n# Real Heading\n\nSome content.\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    title, markdown, metadata = client.fetch("https://example.com/plain")

    assert title == "Real Heading"
    assert markdown == body.strip()
    assert metadata == {
        "source_url": "https://example.com/plain",
        "fetcher": "jina-reader",
    }


def test_plain_markdown_without_h1_falls_back_to_host_and_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="Just plain text without heading.")

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    title, markdown, metadata = client.fetch("https://example.com/docs/intro/")

    assert title == "example.com/docs/intro"
    assert markdown == "Just plain text without heading."
    assert metadata == {
        "source_url": "https://example.com/docs/intro/",
        "fetcher": "jina-reader",
    }


def test_http_429_mentions_api_key_env_var() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="Too Many Requests")

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlFetchError, match="DOC_TOR_JINA_API_KEY") as exc_info:
        client.fetch("https://example.com/limited")
    assert "429" in str(exc_info.value)


def test_http_500_raises_url_fetch_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlFetchError, match="500"):
        client.fetch("https://example.com/error")


def test_request_error_raises_url_fetch_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    with pytest.raises(UrlFetchError, match="connection refused"):
        client.fetch("https://example.com/offline")
