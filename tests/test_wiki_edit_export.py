"""Tests for Wiki online create/edit (PUT), delete (DELETE), and ZIP export API routes."""

from __future__ import annotations

import io
import zipfile

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings


def test_wiki_put_create_and_edit_preserves_tracking_and_provenance(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        # Create a new concept page via PUT.
        ref_file = settings.data_dir / "ref.txt"
        ref_file.parent.mkdir(parents=True, exist_ok=True)
        ref_file.write_text("reference", encoding="utf-8")

        created = client.put(
            "/api/v1/wiki/pages/concepts/retrieval-notes",
            json={
                "title": "Retrieval Notes",
                "body": "# Retrieval Notes\n\nSee [[schema|Schema]].",
                "page_type": "concept",
                "note": "Initial draft",
                "actor": "tester",
                "sources": [{"path": str(ref_file), "content_hash": "abc123"}],
            },
        )
        assert created.status_code == 200, created.text
        data = created.json()
        assert data["slug"] == "concepts/retrieval-notes"
        assert data["frontmatter"]["origin"] == "manual"
        assert data["frontmatter"]["revision"] == 1
        assert len(data["frontmatter"]["changelog"]) == 1
        assert data["frontmatter"]["sources"] == [{"path": str(ref_file), "content_hash": "abc123"}]

        # index.md and log.md must be updated.
        index_text = (settings.wiki_dir / "index.md").read_text(encoding="utf-8")
        assert "[[concepts/retrieval-notes|Retrieval Notes]]" in index_text
        log_text = (settings.wiki_dir / "log.md").read_text(encoding="utf-8")
        assert "concepts/retrieval-notes" in log_text
        assert "Initial draft" in log_text

        # Edit existing ingested source page: preserve doc_id/sources/content_hash + bump revision.
        ing = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Alpha Doc",
                "content": "# Alpha Doc\n\nOriginal content.",
                "format": "markdown",
                "compile_wiki": True,
            },
        )
        assert ing.status_code == 200
        doc_id = ing.json()["document_id"]
        before = client.get("/api/v1/wiki/pages/sources/alpha-doc").json()
        orig_rev = before["frontmatter"]["revision"]
        orig_hash = before["frontmatter"]["content_hash"]

        edited = client.put(
            "/api/v1/wiki/pages/sources/alpha-doc",
            json={
                "title": "Alpha Doc",
                "body": "# Alpha Doc\n\nUpdated body via API.",
                "note": "Edited summary",
                "actor": "editor",
            },
        )
        assert edited.status_code == 200, edited.text
        after = edited.json()
        assert after["page_type"] == "source"
        assert after["frontmatter"]["revision"] == orig_rev + 1
        assert len(after["frontmatter"]["changelog"]) >= 2
        assert after["frontmatter"]["doc_id"] == doc_id
        assert after["frontmatter"]["content_hash"] == orig_hash
        assert after["frontmatter"]["origin"] == "ingested"


def test_wiki_slug_validation_and_protected_pages(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        for bad_slug in (
            "concepts/..%2Fsecret",
            "concepts%5Csecret",
            "concepts/%2E/foo",
            "%2Fetc%2Fpasswd",
        ):
            r_put = client.put(
                f"/api/v1/wiki/pages/{bad_slug}",
                json={"title": "Bad", "body": "Nope"},
            )
            assert r_put.status_code in {400, 404}, (bad_slug, r_put.status_code)

        # Protected pages cannot be overwritten via PUT.
        for protected in ("index", "log"):
            resp = client.put(
                f"/api/v1/wiki/pages/{protected}",
                json={"title": "Override", "body": "Bad"},
            )
            assert resp.status_code == 400

        # Protected pages cannot be deleted via DELETE.
        for protected in ("index", "schema", "log"):
            resp = client.delete(f"/api/v1/wiki/pages/{protected}")
            assert resp.status_code == 400

        # Directly test helper rejects traversal, backslashes, leading slash, and empty slug.
        from fastapi import HTTPException

        from doc_tor.api.routes.wiki import _validate_wiki_slug

        for raw in ("", "   ", "/abs", "a\\b", "../secret", "concepts/../x", "a//b"):
            try:
                _validate_wiki_slug(raw)
                raise AssertionError(f"Expected HTTPException for {raw!r}")
            except HTTPException as exc:
                assert exc.status_code == 400


def test_wiki_delete_page_and_zip_export(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        client.put(
            "/api/v1/wiki/pages/concepts/temp-note",
            json={
                "title": "Temp Note",
                "body": "# Temp Note\n\nTemporary body.",
                "note": "Create temp note",
            },
        )
        assert (settings.wiki_dir / "concepts" / "temp-note.md").is_file()

        # Export returns valid ZIP containing expected .md entries with safe relative paths.
        exp = client.get("/api/v1/wiki/export")
        assert exp.status_code == 200
        assert "application/zip" in exp.headers.get("content-type", "")
        assert 'filename="doc-tor-wiki.zip"' in exp.headers.get("content-disposition", "")
        with zipfile.ZipFile(io.BytesIO(exp.content)) as zf:
            names = zf.namelist()
            assert "index.md" in names
            assert "schema.md" in names
            assert "log.md" in names
            assert "concepts/temp-note.md" in names
            for name in names:
                assert not name.startswith("/")
                assert ".." not in name.split("/")

        # Delete concept page removes file and updates index.md.
        deleted = client.delete("/api/v1/wiki/pages/concepts/temp-note")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "slug": "concepts/temp-note"}
        assert not (settings.wiki_dir / "concepts" / "temp-note.md").exists()
        index_text = (settings.wiki_dir / "index.md").read_text(encoding="utf-8")
        assert "concepts/temp-note" not in index_text

        # Deleting missing page returns 404.
        missing = client.delete("/api/v1/wiki/pages/concepts/does-not-exist")
        assert missing.status_code == 404
