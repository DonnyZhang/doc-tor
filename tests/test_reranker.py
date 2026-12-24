"""Tests for pluggable rerankers and HybridRetriever rerank integration."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from doc_tor.config import Settings
from doc_tor.models import DocumentFormat, RetrievalHit, RetrievalQuery, SearchMode
from doc_tor.pipeline import KnowledgeBase
from doc_tor.retrieval import (
    HTTPReranker,
    HybridRetriever,
    LexicalOverlapReranker,
    NoOpReranker,
    RerankError,
    create_reranker,
)


def _make_hit(
    chunk_id: str,
    content: str,
    score: float = 0.5,
    title: str = "Doc",
    channels: dict[str, float] | None = None,
) -> RetrievalHit:
    return RetrievalHit(
        chunk_id=chunk_id,
        document_id=chunk_id.split(":chunk:", 1)[0],
        document_title=title,
        content=content,
        score=score,
        scores_by_channel=dict(channels or {"fulltext": score}),
    )


def test_noop_reranker_preserves_order_and_scores() -> None:
    hits = [
        _make_hit("d1:chunk:0", "first", score=0.9),
        _make_hit("d2:chunk:0", "second", score=0.4),
        _make_hit("d3:chunk:0", "third", score=0.1),
    ]
    reranker = NoOpReranker()
    result = reranker.rerank("third", hits, top_k=2)

    assert [h.chunk_id for h in result] == ["d1:chunk:0", "d2:chunk:0"]
    assert result[0].score == 0.9
    assert "rerank" not in result[0].scores_by_channel
    assert reranker.rerank("q", hits, top_k=0) == []
    assert reranker.rerank("q", [], top_k=5) == []


def test_lexical_overlap_reranker_reorders_and_does_not_mutate() -> None:
    hits = [
        _make_hit("d1:chunk:0", "General database overview and indexing notes.", score=0.9),
        _make_hit("d2:chunk:0", "Hybrid search combines BM25 and vector fusion.", score=0.5),
        _make_hit(
            "d3:chunk:0",
            "Exact guide on hybrid search reranking with cosine similarity.",
            score=0.2,
        ),
    ]
    reranker = LexicalOverlapReranker()
    result = reranker.rerank("hybrid search", hits, top_k=3)

    assert [h.chunk_id for h in result] == ["d2:chunk:0", "d3:chunk:0", "d1:chunk:0"]
    # Exact phrase match boosts score above 1.0 (overlap 1.0 + phrase boost 0.5).
    assert result[0].scores_by_channel["rerank"] == 1.5
    assert result[0].score == 1.5
    assert result[2].scores_by_channel["rerank"] == 0.0
    # Original input hits remain unmodified.
    assert hits[0].score == 0.9
    assert "rerank" not in hits[0].scores_by_channel


def test_lexical_overlap_reranker_handles_cjk() -> None:
    hits = [
        _make_hit("d1:chunk:0", "关于关系型数据库事务隔离级别的说明。", score=0.8),
        _make_hit("d2:chunk:0", "文档系统支持本体知识图谱与混合检索重排。", score=0.3),
    ]
    reranker = LexicalOverlapReranker()
    result = reranker.rerank("本体知识图谱", hits, top_k=2)

    assert result[0].chunk_id == "d2:chunk:0"
    assert result[0].scores_by_channel["rerank"] > result[1].scores_by_channel["rerank"]


def test_http_reranker_results_format_and_bearer_auth() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 2, "relevance_score": 0.9412349},
                    {"index": 0, "relevance_score": 0.51234},
                ]
            },
        )

    hits = [
        _make_hit("d1:chunk:0", "Alpha doc", score=0.8),
        _make_hit("d2:chunk:0", "Beta doc", score=0.6),
        _make_hit("d3:chunk:0", "Gamma doc", score=0.2),
    ]
    reranker = HTTPReranker(
        base_url="https://api.jina.ai/v1/",
        model="jina-reranker-v2-base-multilingual",
        api_key="test-secret-key",
        transport=httpx.MockTransport(handler),
    )
    result = reranker.rerank("gamma", hits, top_k=2)

    assert captured["method"] == "POST"
    assert captured["url"] == "https://api.jina.ai/v1/rerank"
    assert captured["headers"]["content-type"] == "application/json"
    assert captured["headers"]["authorization"] == "Bearer test-secret-key"
    assert captured["body"] == {
        "model": "jina-reranker-v2-base-multilingual",
        "query": "gamma",
        "documents": ["Alpha doc", "Beta doc", "Gamma doc"],
        "top_n": 2,
    }

    assert [h.chunk_id for h in result] == ["d3:chunk:0", "d1:chunk:0"]
    assert result[0].score == 0.941235
    assert result[0].scores_by_channel["rerank"] == 0.9412
    assert result[0].scores_by_channel["fulltext"] == 0.2
    assert "rerank" not in hits[2].scores_by_channel


def test_http_reranker_data_format_and_keyless_omits_auth() -> None:
    captured_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(request.headers)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "score": 0.87654},
                    {"index": 0, "score": 0.25},
                ]
            },
        )

    hits = [
        _make_hit("d1:chunk:0", "First", score=0.9),
        _make_hit("d2:chunk:0", "Second", score=0.1),
    ]
    reranker = HTTPReranker(
        base_url="http://localhost:8080/v1",
        model="bge-reranker-v2-m3",
        api_key=None,
        transport=httpx.MockTransport(handler),
    )
    result = reranker.rerank("second", hits, top_k=2)

    assert "authorization" not in captured_headers
    assert [h.chunk_id for h in result] == ["d2:chunk:0", "d1:chunk:0"]
    assert result[0].score == 0.87654
    assert result[0].scores_by_channel["rerank"] == 0.8765


def test_http_reranker_empty_hits_and_validation() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"results": []})

    with pytest.raises(ValueError, match="base_url"):
        HTTPReranker(base_url="   ", model="m")

    reranker = HTTPReranker(
        base_url="https://api.siliconflow.cn/v1",
        model="BAAI/bge-reranker-v2-m3",
        transport=httpx.MockTransport(handler),
    )
    assert reranker.rerank("query", [], top_k=3) == []
    assert reranker.rerank("query", [_make_hit("d1:chunk:0", "x")], top_k=0) == []
    assert called is False


def test_http_reranker_error_wrapping() -> None:
    hits = [_make_hit("d1:chunk:0", "Alpha"), _make_hit("d2:chunk:0", "Beta")]

    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate limit"})

    reranker_429 = HTTPReranker(
        base_url="https://api.jina.ai/v1",
        model="jina-reranker-v2-base-multilingual",
        transport=httpx.MockTransport(handler_429),
    )
    with pytest.raises(RerankError, match="429") as exc_info:
        reranker_429.rerank("alpha", hits, top_k=2)
    assert "DOC_TOR_RERANKER_API_KEY" in str(exc_info.value)

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="internal error")

    reranker_500 = HTTPReranker(
        base_url="https://api.jina.ai/v1",
        model="m",
        transport=httpx.MockTransport(handler_500),
    )
    with pytest.raises(RerankError, match="HTTP 500"):
        reranker_500.rerank("alpha", hits, top_k=2)

    def handler_conn(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    reranker_conn = HTTPReranker(
        base_url="https://api.jina.ai/v1",
        model="m",
        transport=httpx.MockTransport(handler_conn),
    )
    with pytest.raises(RerankError, match="failed"):
        reranker_conn.rerank("alpha", hits, top_k=2)

    def handler_bad_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json")

    reranker_bad_json = HTTPReranker(
        base_url="https://api.jina.ai/v1",
        model="m",
        transport=httpx.MockTransport(handler_bad_json),
    )
    with pytest.raises(RerankError, match="valid JSON"):
        reranker_bad_json.rerank("alpha", hits, top_k=2)

    def handler_bad_schema(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": []})

    reranker_bad_schema = HTTPReranker(
        base_url="https://api.jina.ai/v1",
        model="m",
        transport=httpx.MockTransport(handler_bad_schema),
    )
    with pytest.raises(RerankError, match="results"):
        reranker_bad_schema.rerank("alpha", hits, top_k=2)

    def handler_bad_index(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [{"index": 99, "relevance_score": 0.9}]})

    reranker_bad_index = HTTPReranker(
        base_url="https://api.jina.ai/v1",
        model="m",
        transport=httpx.MockTransport(handler_bad_index),
    )
    with pytest.raises(RerankError, match="out of range"):
        reranker_bad_index.rerank("alpha", hits, top_k=2)


def test_create_reranker_modes() -> None:
    assert isinstance(create_reranker(Settings(reranker_provider="none")), NoOpReranker)
    assert isinstance(
        create_reranker(Settings(reranker_provider="lexical")), LexicalOverlapReranker
    )

    with pytest.raises(ValueError, match="DOC_TOR_RERANKER_BASE_URL"):
        create_reranker(Settings(reranker_provider="http", reranker_base_url=None))

    http_r = create_reranker(
        Settings(
            reranker_provider="http",
            reranker_base_url="https://api.siliconflow.cn/v1",
            reranker_model="BAAI/bge-reranker-v2-m3",
            reranker_api_key="sk-test",
            reranker_timeout=15.0,
        )
    )
    assert isinstance(http_r, HTTPReranker)
    assert http_r.base_url == "https://api.siliconflow.cn/v1"
    assert http_r.model == "BAAI/bge-reranker-v2-m3"
    assert http_r.api_key == "sk-test"
    assert http_r.timeout == 15.0

    # Auto mode: unconfigured or hosted API without key -> NoOpReranker.
    assert isinstance(create_reranker(Settings(reranker_provider="auto")), NoOpReranker)
    assert isinstance(
        create_reranker(
            Settings(reranker_provider="auto", reranker_base_url="https://api.jina.ai/v1")
        ),
        NoOpReranker,
    )
    # Auto mode: hosted API with key -> HTTPReranker.
    assert isinstance(
        create_reranker(
            Settings(
                reranker_provider="auto",
                reranker_base_url="https://api.jina.ai/v1",
                reranker_api_key="jina-key",
            )
        ),
        HTTPReranker,
    )
    # Auto mode: localhost or custom URL without key -> HTTPReranker.
    assert isinstance(
        create_reranker(
            Settings(reranker_provider="auto", reranker_base_url="http://localhost:8080/v1")
        ),
        HTTPReranker,
    )
    assert isinstance(
        create_reranker(
            Settings(reranker_provider="auto", reranker_base_url="https://rerank.internal/v1")
        ),
        HTTPReranker,
    )


class _RecordingReverseReranker:
    """Test double that records candidate count and reverses hit order."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, int]] = []

    def rerank(self, query: str, hits: list[RetrievalHit], top_k: int) -> list[RetrievalHit]:
        self.calls.append((query, len(hits), top_k))
        reversed_hits = list(reversed(hits))[:top_k]
        return [
            h.model_copy(
                update={
                    "score": float(len(reversed_hits) - idx),
                    "scores_by_channel": {
                        **h.scores_by_channel,
                        "rerank": float(len(reversed_hits) - idx),
                    },
                }
            )
            for idx, h in enumerate(reversed_hits)
        ]


def test_hybrid_retriever_applies_and_bypasses_reranker(kb: KnowledgeBase) -> None:
    for i in range(4):
        kb.ingest_text(
            content=(
                f"# Note {i}\n\n"
                f"doc-tor hybrid retrieval benchmark item {i} discussing "
                f"{'exact rerank target' if i == 3 else 'general indexing'}."
            ),
            title=f"Note {i}",
            fmt=DocumentFormat.MARKDOWN,
            compile_wiki=False,
        )

    recorder = _RecordingReverseReranker()
    retriever = HybridRetriever(
        db=kb.db,
        fts=kb.fts,
        vector_store=kb.vector_store,
        embedder=kb.embedder,
        graph_store=kb.graph_store,
        reranker=recorder,
    )
    query = RetrievalQuery(query="hybrid retrieval benchmark", mode=SearchMode.HYBRID, top_k=2)

    baseline = retriever.search(query, rerank=False)
    assert len(baseline) == 2
    assert recorder.calls == []
    assert "rerank" not in baseline[0].scores_by_channel

    reranked = retriever.search(query, rerank=True)
    assert len(reranked) == 2
    # All 4 fused candidates were passed in before truncating to top_k=2.
    assert recorder.calls == [("hybrid retrieval benchmark", 4, 2)]
    assert "rerank" in reranked[0].scores_by_channel
    assert reranked[0].chunk_id != baseline[0].chunk_id
