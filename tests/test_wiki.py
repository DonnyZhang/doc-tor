"""Tests for LLM Wiki store, compiler, change tracking, stamping, and governance linting."""

from __future__ import annotations

import hashlib
from datetime import timedelta
from pathlib import Path

from doc_tor.config import Settings
from doc_tor.models import WikiLintCategory, WikiPage, WikiPageType, utc_now
from doc_tor.pipeline import KnowledgeBase
from doc_tor.wiki import WikiLinter, slugify


def test_settings_wiki_dir_defaults_and_isolation(tmp_path: Path) -> None:
    default_cfg = Settings()
    assert default_cfg.wiki_dir == Path("docs")

    isolated = Settings(data_dir=tmp_path / "custom-kb")
    assert isolated.wiki_dir == tmp_path / "custom-kb" / "docs"

    explicit = Settings(data_dir=tmp_path / "custom-kb", wiki_dir=tmp_path / "my-wiki")
    assert explicit.wiki_dir == tmp_path / "my-wiki"


def test_unicode_slugify() -> None:
    assert slugify("Hello World!") == "hello-world"
    assert slugify("知识库 架构") == "知识库-架构"
    assert slugify("!!!").startswith("page-")


def test_clean_lint_across_init_ingest_rag_and_idempotent_compile(kb: KnowledgeBase) -> None:
    # 1. Clean right after initialize()
    assert kb.wiki.lint() == []

    # 2. Clean right after ingest_text()
    kb.ingest_text(
        content="# RAG Design\n\nUses [[Hybrid Search]] and `SQLite` for grounded answers.",
        title="RAG Design",
    )
    pages = kb.wiki_store.list_pages()
    slugs = {p.slug for p in pages}
    assert {"index", "schema", "log", "sources/rag-design", "entities/hybrid-search"}.issubset(
        slugs
    )
    assert kb.wiki.lint() == []

    # 3. Clean right after ask(..., save_to_wiki=True)
    response = kb.ask("What does RAG Design use?", save_to_wiki=True, note_title="RAG Summary")
    assert response.citations
    note = kb.wiki_store.read_page("concepts/rag-summary")
    assert note is not None
    assert "RAG Design" in note.body
    assert note.frontmatter["origin"] == "rag"
    assert note.frontmatter["sources"]
    assert kb.wiki.lint() == []

    # 4. Idempotent compile_all() preserves revision and body_hash
    before = kb.wiki_store.read_page("sources/rag-design")
    assert before is not None
    kb.wiki.compile_all()
    after = kb.wiki_store.read_page("sources/rag-design")
    assert after is not None
    assert after.frontmatter["revision"] == before.frontmatter["revision"]
    assert after.frontmatter["body_hash"] == before.frontmatter["body_hash"]
    assert len(after.frontmatter["changelog"]) == len(before.frontmatter["changelog"])


def test_structure_and_provenance_lint_rules(kb: KnowledgeBase, tmp_path: Path) -> None:
    kb.ingest_text(
        content="# Alpha Doc\n\nLinks to [[Beta Concept]].",
        title="Alpha Doc",
    )
    # STRUCT002 broken link
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/broken-note",
            title="Broken Note",
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "manual",
                "sources": [{"slug": "sources/alpha-doc", "content_hash": "abc"}],
            },
            body="See [[nonexistent-target]] and [[sources/alpha-doc|Alpha]].",
            links=["nonexistent-target", "sources/alpha-doc"],
        ),
        change_note="add broken link fixture",
    )
    # STRUCT003 isolated concept page + PROV001 missing provenance
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/isolated-no-prov",
            title="Isolated No Prov",
            page_type=WikiPageType.CONCEPT,
            frontmatter={},
            body="Completely isolated note with no links or provenance.",
        ),
        change_note="add isolated fixture",
    )
    # STRUCT003 isolated manual entity page
    kb.wiki_store.write_page(
        WikiPage(
            slug="entities/isolated-entity",
            title="Isolated Entity",
            page_type=WikiPageType.ENTITY,
            frontmatter={"origin": "manual", "entity_type": "Concept", "sources": []},
            body="Standalone manual entity with no incoming links.",
        ),
        change_note="add isolated entity fixture",
    )
    # PROV002 unverified slug & path
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/bad-source-ref",
            title="Bad Source Ref",
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "manual",
                "sources": [
                    {"slug": "sources/does-not-exist", "content_hash": "deadbeef"},
                    {"path": str(tmp_path / "missing.py"), "content_hash": "deadbeef"},
                ],
            },
            body="References missing source.",
        ),
        change_note="add bad ref fixture",
    )
    # PROV004 unmatched inline citation (ignores [1] inside code block/inline code)
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/bad-citation",
            title="Bad Citation",
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "manual",
                "citation_count": 1,
                "sources": [{"slug": "sources/alpha-doc", "content_hash": "abc"}],
            },
            body=(
                "Valid ref [1] and ignored `[9]` plus:\n\n"
                "```python\narr = items[99]\n```\n\n"
                "Bad ref [9].\n\n## Citations\n\n1. [[sources/alpha-doc|Alpha Doc]]"
            ),
        ),
        change_note="add bad citation fixture",
    )
    # PROV005 frontmatter vs body source wikilink mismatch
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/link-mismatch",
            title="Link Mismatch",
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "manual",
                "sources": [{"slug": "sources/alpha-doc", "content_hash": "abc"}],
            },
            body="Declared alpha-doc in frontmatter but omitted body wikilink.",
        ),
        change_note="add link mismatch fixture",
    )
    # PROV006 duplicate doc_id binding
    alpha = kb.wiki_store.read_page("sources/alpha-doc")
    assert alpha is not None
    kb.wiki_store.write_page(
        WikiPage(
            slug="sources/alpha-dup",
            title="Alpha Dup",
            page_type=WikiPageType.SOURCE,
            frontmatter={
                "origin": "ingested",
                "doc_id": alpha.frontmatter["doc_id"],
                "source_ref": "dup://alpha",
                "content_hash": alpha.frontmatter["content_hash"],
            },
            body="Duplicate binding.",
        ),
        change_note="add dup source fixture",
    )

    issues = kb.wiki.lint()
    pairs = {(i.rule_id, i.page_slug) for i in issues}
    assert ("STRUCT002", "concepts/broken-note") in pairs
    assert ("STRUCT003", "concepts/isolated-no-prov") in pairs
    assert ("STRUCT003", "entities/isolated-entity") in pairs
    assert ("PROV001", "concepts/isolated-no-prov") in pairs
    assert ("PROV002", "concepts/bad-source-ref") in pairs
    assert ("PROV004", "concepts/bad-citation") in pairs
    assert ("PROV005", "concepts/link-mismatch") in pairs
    assert ("PROV006", "sources/alpha-doc") in pairs
    assert ("PROV006", "sources/alpha-dup") in pairs

    prov_only = kb.wiki.lint(category=WikiLintCategory.PROVENANCE)
    assert prov_only and all(i.category == WikiLintCategory.PROVENANCE for i in prov_only)


def test_freshness_sync_lint_rules(kb: KnowledgeBase, tmp_path: Path) -> None:
    # SYNC002 uncompiled DB document
    res = kb.ingest_text("# Uncompiled\n\nBody text.", title="Uncompiled", compile_wiki=False)
    issues = kb.wiki.lint()
    assert any(i.rule_id == "SYNC002" for i in issues)

    # Compile and verify clean
    kb.wiki.compile_all()
    assert not any(i.rule_id == "SYNC002" for i in kb.wiki.lint())

    # SYNC001 stale file hash on a manual concept page
    ref_file = tmp_path / "spec.txt"
    ref_file.write_text("v1 content", encoding="utf-8")
    v1_hash = hashlib.sha256(ref_file.read_bytes()).hexdigest()
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/file-backed",
            title="File Backed",
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "manual",
                "sources": [{"path": str(ref_file), "content_hash": v1_hash}],
            },
            body="See [[schema|Schema]].",
        ),
        change_note="initial file backed note",
    )
    ref_file.write_text("v2 updated content", encoding="utf-8")
    kb.wiki_store.rebuild_index()
    kb.wiki_store.append_log("create", "add file-backed", pages=["concepts/file-backed"])
    issues = kb.wiki.lint()
    assert any(i.rule_id == "SYNC001" and i.page_slug == "concepts/file-backed" for i in issues)

    # SYNC004 orphaned source page after DB deletion without Wiki sync
    kb.delete_document(res["document_id"], sync_wiki=False)
    assert any(
        i.rule_id == "SYNC004" and i.page_slug == "sources/uncompiled" for i in kb.wiki.lint()
    )

    # SYNC005 index out of sync (new page not rebuilt into index.md)
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/unindexed",
            title="Unindexed",
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "manual",
                "sources": [{"path": str(ref_file), "content_hash": hashlib.sha256(
                    ref_file.read_bytes()
                ).hexdigest()}],
            },
            body="See [[schema|Schema]].",
        ),
        change_note="add unindexed",
    )
    assert any(
        i.rule_id == "SYNC005" and i.page_slug == "concepts/unindexed" for i in kb.wiki.lint()
    )

    # SYNC006 stale page TTL
    old_ts = utc_now() - timedelta(days=45)
    kb.wiki_store.write_page(
        WikiPage(
            slug="concepts/old-note",
            title="Old Note",
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "manual",
                "sources": [{"path": str(ref_file), "content_hash": hashlib.sha256(
                    ref_file.read_bytes()
                ).hexdigest()}],
            },
            body="Old content referencing [[schema|Schema]].",
            updated_at=old_ts,
        ),
        change_note="backdated note",
    )
    assert any(
        i.rule_id == "SYNC006" and i.page_slug == "concepts/old-note" for i in kb.wiki.lint()
    )


def test_change_tracking_rules_and_stamp_page(kb: KnowledgeBase, tmp_path: Path) -> None:
    # CHG001 missing tracking fields + CHG005 unlogged page
    raw_file = kb.wiki_store.wiki_dir / "concepts" / "raw-manual.md"
    src_file = tmp_path / "code.py"
    src_file.write_text("x = 1\n", encoding="utf-8")
    old_hash = hashlib.sha256(src_file.read_bytes()).hexdigest()
    raw_file.write_text(
        "---\ntitle: Raw Manual\ntype: concept\norigin: manual\n"
        f"sources:\n  - path: {src_file}\n    content_hash: {old_hash}\n---\n\n"
        "See [[schema|Schema]].\n",
        encoding="utf-8",
    )
    kb.wiki_store.rebuild_index()
    issues = kb.wiki.lint()
    rules = {(i.rule_id, i.page_slug) for i in issues}
    assert ("CHG001", "concepts/raw-manual") in rules
    assert ("CHG005", "concepts/raw-manual") in rules

    # Stamp establishes baseline tracking and logs to log.md
    stamped = kb.wiki_store.stamp_page(
        "concepts/raw-manual", note="baseline tracking", actor="tester", workspace_root=tmp_path
    )
    assert stamped.frontmatter["revision"] == 1
    assert kb.wiki.lint() == []

    # Direct disk edit + upstream file change triggers CHG002 & SYNC001
    src_file.write_text("x = 2\n", encoding="utf-8")
    text = raw_file.read_text(encoding="utf-8")
    raw_file.write_text(text + "\nUnlogged manual edit.\n", encoding="utf-8")
    linter = WikiLinter(
        kb.wiki_store, db=kb.db, graph_store=kb.graph_store, workspace_root=tmp_path
    )
    rules_after = {(i.rule_id, i.page_slug) for i in linter.lint()}
    assert ("CHG002", "concepts/raw-manual") in rules_after
    assert ("SYNC001", "concepts/raw-manual") in rules_after

    # Stamp resolves both CHG002 and SYNC001 and bumps revision to 2
    stamped2 = kb.wiki_store.stamp_page(
        "concepts/raw-manual",
        note="sync edit and file hash",
        actor="tester",
        workspace_root=tmp_path,
    )
    assert stamped2.frontmatter["revision"] == 2
    assert len(stamped2.frontmatter["changelog"]) == 2
    assert linter.lint() == []
