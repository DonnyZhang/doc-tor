"""Tests for SQLite FTS5, SQLite vector store, and hybrid RRF retrieval."""

from __future__ import annotations

from doc_tor.models import DocumentFormat, RetrievalQuery, SearchMode
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.fts import build_fts_query


def test_fts_query_escaping_handles_punctuation() -> None:
    q = build_fts_query("what is doc-tor: ontology? (v1)*")
    assert '"doc"' in q
    assert '"tor"' in q
    assert '"ontology"' in q
    assert "?" not in q
    assert "*" not in q


def test_hybrid_search_english_and_cjk(kb: KnowledgeBase) -> None:
    kb.ingest_text(
        content=(
            "# Hybrid Search\n\n"
            "doc-tor combines SQLite FTS5 BM25 ranking with `numpy` cosine similarity "
            "and an ontology graph using Reciprocal Rank Fusion."
        ),
        title="Hybrid Search",
        fmt=DocumentFormat.MARKDOWN,
    )
    kb.ingest_text(
        content=(
            "# 知识库架构\n\n"
            "这是一个支持中文检索与本体知识图谱的混合文档知识库，使用 `SQLite` 存储数据。"
        ),
        title="知识库架构",
        fmt=DocumentFormat.MARKDOWN,
    )

    # Fulltext with punctuation should not raise FTS5 syntax error.
    fts_hits = kb.search("doc-tor: Reciprocal Rank?", mode=SearchMode.FULLTEXT, top_k=3)
    assert len(fts_hits) >= 1
    assert fts_hits[0].document_title == "Hybrid Search"

    # Vector search
    vec_hits = kb.search("cosine similarity numpy", mode=SearchMode.VECTOR, top_k=3)
    assert len(vec_hits) >= 1
    assert vec_hits[0].document_title == "Hybrid Search"

    # Hybrid RRF fusion
    hybrid_hits = kb.search("ontology graph SQLite", mode=SearchMode.HYBRID, top_k=3)
    assert len(hybrid_hits) >= 1
    assert "fulltext" in hybrid_hits[0].scores_by_channel or "vector" in (
        hybrid_hits[0].scores_by_channel
    )

    # Chinese/CJK query via LIKE fallback / multilingual tokenizer
    cjk_hits = kb.retriever.search(
        RetrievalQuery(query="本体知识图谱", mode=SearchMode.FULLTEXT, top_k=3)
    )
    assert len(cjk_hits) >= 1
    assert cjk_hits[0].document_title == "知识库架构"
