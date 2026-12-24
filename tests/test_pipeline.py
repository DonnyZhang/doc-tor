"""End-to-end KnowledgeBase pipeline tests."""

from __future__ import annotations

from pathlib import Path

from doc_tor.models import SearchMode
from doc_tor.pipeline import KnowledgeBase


def test_end_to_end_pipeline(kb: KnowledgeBase, tmp_path: Path) -> None:
    sample_dir = tmp_path / "docs"
    sample_dir.mkdir()
    (sample_dir / "intro.md").write_text(
        "# doc-tor Intro\n\n"
        "doc-tor is a hybrid document knowledge base built with `FastAPI` and `Typer`. "
        "It connects [[Ontology Graph]] with [[LLM Wiki]].",
        encoding="utf-8",
    )
    (sample_dir / "cn.txt").write_text(
        "文档知识库支持格式转换、分块索引以及基于本体图谱的混合检索。",
        encoding="utf-8",
    )

    results = kb.ingest_directory(sample_dir)
    assert len(results) == 2

    # Deduplication check on re-ingest of unchanged file
    dup = kb.ingest_file(sample_dir / "intro.md")
    assert dup["deduplicated"] is True

    # Graph search finds chunk linked to ontology entity
    graph_hits = kb.search("Ontology Graph", mode=SearchMode.GRAPH, top_k=3)
    assert len(graph_hits) >= 1
    assert graph_hits[0].document_title == "doc-tor Intro"

    # RAG ask returns grounded answer with citations
    rag_resp = kb.ask("How is doc-tor built?")
    assert rag_resp.answer
    assert len(rag_resp.citations) >= 1

    # Delete removes doc and cleans FTS/vector
    doc_id = results[0]["document_id"]
    assert kb.delete_document(doc_id) is True
    assert kb.db.get_document(doc_id) is None
