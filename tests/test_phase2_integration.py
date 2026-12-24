"""Integration tests for Phase 2 reranker and LLM/embedding/reranker presets."""

from __future__ import annotations

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase
from doc_tor.retrieval import LexicalOverlapReranker

runner = CliRunner()


def test_pipeline_reranker_and_bypass(settings: Settings) -> None:
    kb = KnowledgeBase(settings=settings, reranker=LexicalOverlapReranker())
    kb.initialize()
    try:
        kb.ingest_text(
            title="Alpha Doc",
            content="General overview of storage pipelines and metadata.",
            compile_wiki=False,
        )
        kb.ingest_text(
            title="Beta Doc",
            content="Exact phrase reranker integration guide for hybrid search.",
            compile_wiki=False,
        )

        reranked = kb.search("reranker integration guide", top_k=2, rerank=True)
        assert reranked
        assert "rerank" in reranked[0].scores_by_channel
        assert reranked[0].document_title == "Beta Doc"

        bypassed = kb.search("reranker integration guide", top_k=2, rerank=False)
        assert bypassed
        assert all("rerank" not in hit.scores_by_channel for hit in bypassed)

        rag_no_rerank = kb.ask("reranker integration guide", top_k=2, rerank=False)
        assert rag_no_rerank.hits
        assert all("rerank" not in hit.scores_by_channel for hit in rag_no_rerank.hits)
    finally:
        kb.close()


def test_api_presets_and_search_rerank_flag(settings: Settings) -> None:
    settings = settings.model_copy(update={"reranker_provider": "lexical"})
    app = create_app(settings)
    with TestClient(app) as client:
        presets_resp = client.get("/api/v1/presets")
        assert presets_resp.status_code == 200
        payload = presets_resp.json()
        llm_names = {item["name"] for item in payload["llm"]}
        assert "gemini" in llm_names
        assert "ollama" in llm_names
        assert "github" not in llm_names
        assert "github-models" not in llm_names
        assert "jina" in payload["reranker"]
        assert "siliconflow" in payload["reranker"]

        ingest_resp = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Rerank API Note",
                "content": "Testing rerank flag toggle over FastAPI search endpoint.",
                "compile_wiki": False,
            },
        )
        assert ingest_resp.status_code == 200

        with_rerank = client.post(
            "/api/v1/search",
            json={"query": "rerank flag toggle", "top_k": 3, "rerank": True},
        )
        assert with_rerank.status_code == 200
        assert with_rerank.json()
        assert "rerank" in with_rerank.json()[0]["scores_by_channel"]

        without_rerank = client.post(
            "/api/v1/search",
            json={"query": "rerank flag toggle", "top_k": 3, "rerank": False},
        )
        assert without_rerank.status_code == 200
        assert without_rerank.json()
        assert all("rerank" not in h["scores_by_channel"] for h in without_rerank.json())


def test_cli_presets_command() -> None:
    res = runner.invoke(cli_app, ["presets"])
    assert res.exit_code == 0, res.output
    assert "gemini" in res.output
    assert "openrouter" in res.output
    assert "groq" in res.output
    assert "ollama" in res.output
    assert "siliconflow" in res.output
    assert "jina" in res.output
    assert "2026-07-30" in res.output
