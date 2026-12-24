"""Tests for LLM Wiki store, compiler, RAG note saving, and linting."""

from __future__ import annotations

from doc_tor.models import WikiPage, WikiPageType
from doc_tor.pipeline import KnowledgeBase
from doc_tor.wiki import slugify


def test_unicode_slugify() -> None:
    assert slugify("Hello World!") == "hello-world"
    assert slugify("知识库 架构") == "知识库-架构"
    assert slugify("!!!").startswith("page-")


def test_wiki_compile_rag_note_and_lint(kb: KnowledgeBase) -> None:
    kb.ingest_text(
        content="# RAG Design\n\nUses [[Hybrid Search]] and `SQLite` for grounded answers.",
        title="RAG Design",
    )
    pages = kb.wiki_store.list_pages()
    slugs = {p.slug for p in pages}
    assert "index" in slugs
    assert "log" in slugs
    assert "sources/rag-design" in slugs
    assert "entities/hybrid-search" in slugs

    response = kb.ask("What does RAG Design use?", save_to_wiki=True, note_title="RAG Summary")
    assert response.citations
    note = kb.wiki_store.read_page("concepts/rag-summary")
    assert note is not None
    assert "RAG Design" in note.body

    # Inject a broken wikilink and verify linter reports it.
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/broken-note",
            title="Broken Note",
            page_type=WikiPageType.CONCEPT,
            body="Links to [[nonexistent-target]].",
            links=["nonexistent-target"],
        )
    )
    issues = kb.wiki.lint()
    assert any(i.code == "broken_link" and i.page_slug == "concepts/broken-note" for i in issues)
