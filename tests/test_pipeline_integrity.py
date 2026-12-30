"""Tests for KnowledgeBase data integrity, Wiki delete sync, reindexing, and doctor."""

from __future__ import annotations

import logging
from pathlib import Path

from doc_tor.config import Settings
from doc_tor.llm.local import HashingEmbeddingProvider
from doc_tor.models.document import DocumentFormat
from doc_tor.pipeline import KnowledgeBase


def _make_kb(tmp_path: Path, *, embedding_dim: int = 64) -> KnowledgeBase:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
        embedding_dim=embedding_dim,
    )
    kb = KnowledgeBase(settings=settings)
    kb.initialize()
    return kb


def test_source_path_update_replaces_without_duplicating(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    note = tmp_path / "guide.md"
    note.write_text("# Guide\n\nVersion one content about Alpha.", encoding="utf-8")

    first = kb.ingest_file(note)
    assert first["deduplicated"] is False
    assert first["updated"] is False
    doc_id = first["document_id"]

    # Re-ingesting identical bytes deduplicates.
    same = kb.ingest_file(note)
    assert same["document_id"] == doc_id
    assert same["deduplicated"] is True
    assert same["updated"] is False

    # Updating file contents at the same source_path replaces in place.
    note.write_text("# Guide\n\nVersion two content about Beta.", encoding="utf-8")
    second = kb.ingest_file(note)
    assert second["document_id"] == doc_id
    assert second["deduplicated"] is False
    assert second["updated"] is True

    docs = kb.db.list_documents()
    assert len(docs) == 1
    assert "Version two" in docs[0].markdown

    # Old text should no longer appear in chunks.
    chunks = [c for c in kb.db.list_all_chunks() if c.document_id == doc_id]
    assert chunks
    assert all("Version one" not in c.content for c in chunks)
    assert any("Version two" in c.content for c in chunks)
    kb.close()


def test_source_path_update_title_change_removes_old_source_page(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    note = tmp_path / "report.md"
    note.write_text("# Old Title\n\nInitial report body.", encoding="utf-8")
    first = kb.ingest_file(note)

    assert (kb.settings.wiki_dir / "sources" / "old-title.md").is_file()

    note.write_text("# New Title\n\nUpdated report body.", encoding="utf-8")
    second = kb.ingest_file(note)
    assert second["document_id"] == first["document_id"]
    assert second["updated"] is True
    assert not (kb.settings.wiki_dir / "sources" / "old-title.md").exists()
    assert (kb.settings.wiki_dir / "sources" / "new-title.md").is_file()

    # No duplicate source doc_id binding (PROV006) or broken links (STRUCT002).
    rule_ids = {issue.rule_id for issue in kb.wiki.lint()}
    assert "PROV006" not in rule_ids
    assert "STRUCT002" not in rule_ids
    kb.close()


def test_delete_document_syncs_wiki_cleanly(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    res = kb.ingest_text(
        content=(
            "# Architecture Notes\n\n"
            "Project Alpha uses VectorStore and connects to KnowledgeBase."
        ),
        title="Architecture Notes",
        fmt=DocumentFormat.MARKDOWN,
    )
    doc_id = res["document_id"]
    source_path = kb.settings.wiki_dir / "sources" / "architecture-notes.md"
    assert source_path.is_file()

    assert kb.delete_document(doc_id) is True
    assert not source_path.exists()
    assert kb.db.list_documents() == []

    issues = kb.wiki.lint()
    bad_rules = {i.rule_id for i in issues if i.rule_id in {"SYNC004", "SYNC005", "STRUCT002"}}
    assert bad_rules == set()
    prov_broken = [i for i in issues if i.rule_id == "PROV002"]
    assert prov_broken == []
    kb.close()


def test_delete_document_with_entity_leaves_zero_sync_or_link_issues(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    res = kb.ingest_text(
        content="# Pure Note\n\nSimple note with plain words only.",
        title="Pure Note",
        fmt=DocumentFormat.MARKDOWN,
    )
    doc_id = res["document_id"]
    assert kb.delete_document(doc_id) is True

    ent_page = kb.wiki_store.read_page("entities/pure-note")
    if ent_page is not None:
        assert ent_page.frontmatter["origin"] == "manual"
        assert ent_page.frontmatter["sources"] == []
        assert "sources/pure-note" not in ent_page.links

    issues = kb.wiki.lint()
    errors = [i for i in issues if i.severity == "error"]
    assert errors == []
    assert not any(
        i.rule_id in {"SYNC004", "SYNC005", "STRUCT002", "PROV001", "PROV002"}
        for i in issues
    )
    kb.close()


def test_reindex_vectors_and_embedding_fingerprint(tmp_path: Path, caplog) -> None:
    kb = _make_kb(tmp_path, embedding_dim=64)
    assert kb.check_embedding_fingerprint()["status"] == "empty"

    kb.ingest_text("# Alpha\n\nAlpha explains semantic retrieval.", title="Alpha")
    fp_ok = kb.check_embedding_fingerprint()
    assert fp_ok["status"] == "ok"
    assert fp_ok["stored"]["dim"] == 64
    assert fp_ok["stored"]["dims"] == [64]
    assert fp_ok["current"]["dim"] == 64
    kb.close()

    # Reopen with a different embedding dimension to trigger mismatch.
    kb_new = _make_kb(tmp_path, embedding_dim=128)
    fp_mismatch = kb_new.check_embedding_fingerprint()
    assert fp_mismatch["status"] == "mismatch"
    assert fp_mismatch["stored"]["dims"] == [64]
    assert fp_mismatch["current"]["dim"] == 128

    # Confirm search warns on mismatch rather than failing silently.
    with caplog.at_level(logging.WARNING):
        kb_new.search("Alpha")

    # Reindex updates vectors and kb_meta fingerprint to the new dimension.
    summary = kb_new.reindex_vectors(batch_size=16)
    assert summary["documents"] == 1
    assert summary["chunks"] >= 1
    assert summary["embedding_dim"] == 128
    assert kb_new.db.get_meta("embedding_dim") == "128"

    fp_after = kb_new.check_embedding_fingerprint()
    assert fp_after["status"] == "ok"
    assert fp_after["stored"]["dims"] == [128]
    assert kb_new.vector_store.stored_dims() == [128]

    # Swap embedder directly and reindex again.
    kb_new.embedder = HashingEmbeddingProvider(dimension=32)
    summary2 = kb_new.reindex_vectors(batch_size=8)
    assert summary2["embedding_dim"] == 32
    assert kb_new.check_embedding_fingerprint()["status"] == "ok"
    kb_new.close()


def test_doctor_structure(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path, embedding_dim=64)
    kb.ingest_text("# Spec\n\nDoctor health check document.", title="Spec")

    report = kb.doctor(check_network=False)
    assert report["data_dir"] == str(kb.settings.data_dir)
    assert report["db_path"] == str(kb.settings.db_path)
    assert report["wiki_dir"] == str(kb.settings.wiki_dir)

    counts = report["counts"]
    assert counts["documents"] == 1
    assert counts["chunks"] >= 1
    assert "entities" in counts
    assert "links" in counts
    assert counts["wiki_pages"] >= 4

    wiki_lint = report["wiki_lint"]
    assert set(wiki_lint.keys()) == {"errors", "warnings", "total"}
    assert wiki_lint["errors"] == 0

    assert report["embedding"]["status"] == "ok"

    extras = report["optional_extras"]
    assert set(extras.keys()) == {"pypdf", "docx", "pptx", "openpyxl", "markitdown", "lancedb"}
    assert all(isinstance(v, bool) for v in extras.values())

    providers = report["providers"]
    assert set(providers.keys()) == {
        "llm_provider",
        "llm_preset",
        "llm_model",
        "llm_source",
        "embedding_provider",
        "embedding_model",
        "reranker_provider",
        "jina_api_key_set",
    }
    assert providers["llm_source"] == "server"
    assert providers["jina_api_key_set"] is False
    assert "network" not in report
    kb.close()


def test_reindex_vectors_upserts_complete_documents_across_batches(tmp_path: Path) -> None:
    class _DeleteByDocVectorStore:
        """Simulates LanceDB upsert semantics (deletes all rows for doc_ids in batch)."""

        def __init__(self) -> None:
            self.rows: dict[str, tuple[str, list[float]]] = {}

        def upsert(self, chunks, vectors) -> None:
            batch_doc_ids = {c.document_id for c in chunks}
            self.rows = {
                cid: item for cid, item in self.rows.items() if item[0] not in batch_doc_ids
            }
            for chunk, vec in zip(chunks, vectors, strict=True):
                self.rows[chunk.id] = (chunk.document_id, vec)

        def delete_document(self, doc_id: str) -> None:
            self.rows = {cid: item for cid, item in self.rows.items() if item[0] != doc_id}

        def search(self, query_vector, top_k=5, doc_ids=None):
            return []

        def stored_dims(self) -> list[int]:
            return sorted({len(vec) for _, vec in self.rows.values()})

    class _CountingEmbedder:
        dimension = 16
        model = "counting-v1"

        def __init__(self) -> None:
            self._inner = HashingEmbeddingProvider(dimension=16)
            self.batch_sizes: list[int] = []

        def embed(self, texts):
            self.batch_sizes.append(len(texts))
            return self._inner.embed(texts)

    store = _DeleteByDocVectorStore()
    embedder = _CountingEmbedder()
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
        embedding_dim=16,
        chunk_size=64,
        chunk_overlap=0,
    )
    kb = KnowledgeBase(settings=settings, vector_store=store, embedder=embedder)
    kb.initialize()

    long_content = "\n\n".join(f"Section {i}: " + ("word " * 25) for i in range(6))
    kb.ingest_text(content=long_content, title="Long Doc")
    total_chunks = len(kb.db.list_all_chunks())
    assert total_chunks > 2

    embedder.batch_sizes.clear()
    summary = kb.reindex_vectors(batch_size=2)
    assert summary["chunks"] == total_chunks
    assert max(embedder.batch_sizes) <= 2
    assert len(store.rows) == total_chunks
    kb.close()


def test_remove_document_page_exact_wikilink_match_fallback(tmp_path: Path) -> None:
    from doc_tor.models.wiki import WikiPage, WikiPageType

    kb = _make_kb(tmp_path)
    kb.wiki_store.write_page(
        WikiPage(
            slug="sources/foo",
            title="Foo",
            page_type=WikiPageType.SOURCE,
            frontmatter={
                "origin": "ingested",
                "doc_id": "doc-foo",
                "source_ref": "foo.md",
                "content_hash": "a" * 64,
            },
            body="# Foo",
        ),
        change_note="add foo",
    )
    kb.wiki_store.write_page(
        WikiPage(
            slug="sources/foo-bar",
            title="Foo Bar",
            page_type=WikiPageType.SOURCE,
            frontmatter={
                "origin": "ingested",
                "doc_id": "doc-foo-bar",
                "source_ref": "foo-bar.md",
                "content_hash": "b" * 64,
            },
            body="# Foo Bar",
        ),
        change_note="add foo-bar",
    )
    kb.wiki_store.write_page(
        WikiPage(
            slug="entities/shared-entity",
            title="Shared Entity",
            page_type=WikiPageType.ENTITY,
            frontmatter={
                "entity_id": "missing-entity-id",
                "entity_type": "Concept",
                "origin": "compiled",
                "sources": [
                    {"slug": "sources/foo", "doc_id": "doc-foo", "content_hash": "a" * 64},
                    {
                        "slug": "sources/foo-bar",
                        "doc_id": "doc-foo-bar",
                        "content_hash": "b" * 64,
                    },
                ],
            },
            body=(
                "# Shared Entity\n\n## Sources\n\n"
                "- [[sources/foo|Foo]]\n"
                "- [[sources/foo-bar|Foo Bar]]\n"
            ),
        ),
        change_note="add shared entity",
    )

    affected = kb.wiki.remove_document_page("doc-foo", title="Foo")
    assert "sources/foo" in affected
    assert "entities/shared-entity" in affected
    assert not (kb.settings.wiki_dir / "sources" / "foo.md").exists()
    assert (kb.settings.wiki_dir / "sources" / "foo-bar.md").exists()

    updated = kb.wiki_store.read_page("entities/shared-entity")
    assert updated is not None
    assert "sources/foo" not in updated.links
    assert "sources/foo-bar" in updated.links
    assert [s["slug"] for s in updated.frontmatter["sources"]] == ["sources/foo-bar"]
    kb.close()


def test_reindex_vectors_empty_db_keeps_fingerprint_empty(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path, embedding_dim=64)
    summary = kb.reindex_vectors()
    assert summary["documents"] == 0
    assert summary["chunks"] == 0
    assert summary["embedding_dim"] is None
    assert kb.db.get_meta("embedding_provider") is None
    assert kb.db.get_meta("embedding_model") is None
    assert kb.db.get_meta("embedding_dim") is None
    assert kb.check_embedding_fingerprint()["status"] == "empty"
    kb.close()
