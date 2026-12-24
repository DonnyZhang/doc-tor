"""Integration tests for Jina Reader URL ingestion across pipeline, API, and CLI."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.ingestion.url_loader import JinaReaderClient, UrlFetchError
from doc_tor.pipeline import KnowledgeBase

runner = CliRunner()

SAMPLE_JINA_RESPONSE = """\
Title: Example Knowledge Page

URL Source: https://example.com/guide

Published Time: 2026-01-15T00:00:00Z

Markdown Content:
# Example Knowledge Page

`doc-tor` ingests web content about [[Hybrid Retrieval]] and [[Ontology]].
"""


def _mock_transport(handler_response: httpx.Response | Exception) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(handler_response, Exception):
            raise handler_response
        return handler_response

    return httpx.MockTransport(handler)


def test_pipeline_ingest_url_and_metadata(settings: Settings) -> None:
    transport = _mock_transport(httpx.Response(200, text=SAMPLE_JINA_RESPONSE))
    loader = JinaReaderClient(
        base_url="https://r.jina.ai",
        api_key="test-key",
        transport=transport,
    )
    kb = KnowledgeBase(settings=settings, url_loader=loader)
    kb.initialize()
    try:
        res = kb.ingest_url(
            "https://example.com/guide",
            metadata={"tag": "web"},
        )
        assert res["title"] == "Example Knowledge Page"
        assert res["format"] == "markdown"
        assert res["chunks"] >= 1
        assert res["wiki_pages"]

        doc = kb.db.get_document(res["document_id"])
        assert doc is not None
        assert doc.source_path == "https://example.com/guide"
        assert doc.metadata["fetcher"] == "jina-reader"
        assert doc.metadata["source_url"] == "https://example.com/guide"
        assert doc.metadata["tag"] == "web"
        assert "Hybrid Retrieval" in doc.markdown

        hits = kb.search("Hybrid Retrieval")
        assert any(h.document_id == doc.id for h in hits)
    finally:
        kb.close()


def test_pipeline_ingest_url_title_override(settings: Settings) -> None:
    transport = _mock_transport(httpx.Response(200, text=SAMPLE_JINA_RESPONSE))
    loader = JinaReaderClient(transport=transport)
    kb = KnowledgeBase(settings=settings, url_loader=loader)
    kb.initialize()
    try:
        res = kb.ingest_url("https://example.com/guide", title="Custom Title", compile_wiki=False)
        assert res["title"] == "Custom Title"
        assert res["wiki_pages"] == []
    finally:
        kb.close()


def test_api_ingest_url_success_400_and_502(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        kb: KnowledgeBase = app.state.kb

        # 200 success with mocked transport
        kb.url_loader = JinaReaderClient(
            transport=_mock_transport(httpx.Response(200, text=SAMPLE_JINA_RESPONSE))
        )
        ok_resp = client.post(
            "/api/v1/documents/ingest-url",
            json={
                "url": "https://example.com/guide",
                "metadata": {"source": "api-test"},
                "compile_wiki": True,
            },
        )
        assert ok_resp.status_code == 200, ok_resp.text
        data = ok_resp.json()
        assert data["title"] == "Example Knowledge Page"
        assert data["chunks"] >= 1
        doc = client.get(f"/api/v1/documents/{data['document_id']}").json()
        assert doc["source_path"] == "https://example.com/guide"
        assert doc["metadata"]["source"] == "api-test"

        # 400 invalid URL scheme
        bad_resp = client.post(
            "/api/v1/documents/ingest-url",
            json={"url": "file:///etc/passwd"},
        )
        assert bad_resp.status_code == 400

        # 502 upstream fetch failure
        kb.url_loader = JinaReaderClient(
            transport=_mock_transport(httpx.Response(500, text="upstream down"))
        )
        fail_resp = client.post(
            "/api/v1/documents/ingest-url",
            json={"url": "https://example.com/broken"},
        )
        assert fail_resp.status_code == 502

        # 502 explicit UrlFetchError propagation
        def boom(url: str) -> tuple[str, str, dict[str, object]]:
            raise UrlFetchError(f"failed to fetch {url}")

        monkeypatch.setattr(kb.url_loader, "fetch", boom)
        fail_resp2 = client.post(
            "/api/v1/documents/ingest-url",
            json={"url": "https://example.com/boom"},
        )
        assert fail_resp2.status_code == 502
        assert "failed to fetch" in fail_resp2.json()["detail"]


def test_cli_ingest_url_success_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = str(tmp_path / "kb")
    wiki_dir = str(tmp_path / "docs")

    def fake_fetch(self: JinaReaderClient, url: str) -> tuple[str, str, dict[str, object]]:
        if url.startswith("ftp://"):
            raise ValueError("Unsupported URL scheme: ftp")
        if "fail" in url:
            raise UrlFetchError("HTTP 502 from Jina Reader")
        return (
            "CLI Web Page",
            "# CLI Web Page\n\nContent fetched via mock Jina Reader.",
            {"source_url": url, "fetcher": "jina-reader"},
        )

    monkeypatch.setattr(JinaReaderClient, "fetch", fake_fetch)

    res = runner.invoke(
        cli_app,
        [
            "ingest-url",
            "https://example.com/cli-page",
            "--title",
            "Overridden CLI Title",
            "--no-wiki",
            "--data-dir",
            data_dir,
            "--wiki-dir",
            wiki_dir,
        ],
    )
    assert res.exit_code == 0, res.output
    assert "Ingested 'Overridden CLI Title' [markdown]" in res.output

    bad_scheme = runner.invoke(
        cli_app,
        ["ingest-url", "ftp://example.com/file", "--data-dir", data_dir, "--wiki-dir", wiki_dir],
    )
    assert bad_scheme.exit_code == 1
    assert "Unsupported URL scheme" in bad_scheme.output

    fetch_err = runner.invoke(
        cli_app,
        ["ingest-url", "https://example.com/fail", "--data-dir", data_dir, "--wiki-dir", wiki_dir],
    )
    assert fetch_err.exit_code == 1
    assert "HTTP 502 from Jina Reader" in fetch_err.output
