"""Tests for SQLite v3 conversation persistence, document metadata update, and REST API."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.models.document import Document, DocumentFormat
from doc_tor.storage.database import SCHEMA_VERSION, Database


def test_v2_to_v3_migration_preserves_existing_data(tmp_path: Path) -> None:
    db_path = tmp_path / "v2.db"
    now = datetime.now(UTC).isoformat()
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE documents (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source_path TEXT,
                format TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                markdown TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE kb_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            PRAGMA user_version = 2;
            """
        )
        conn.execute(
            "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("d1", "Existing", "/a.md", "markdown", "h1", "# A", '{"tags": ["core"]}', now, now),
        )
        conn.execute(
            "INSERT INTO kb_meta VALUES (?, ?, ?)",
            ("embedding_model", "local-hash", now),
        )
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    try:
        assert db.schema_version() == 2
        db.initialize()
        assert db.schema_version() == SCHEMA_VERSION == 13
        doc = db.get_document("d1")
        assert doc is not None and doc.metadata == {"tags": ["core"]}
        assert db.get_meta("embedding_model") == "local-hash"

        conv = db.create_conversation("After upgrade")
        assert conv["message_count"] == 0
    finally:
        db.close()


def test_conversation_db_crud_and_cascade_delete(tmp_path: Path) -> None:
    db = Database(tmp_path / "conv.db")
    db.initialize()
    try:
        c1 = db.create_conversation("First Chat")
        c2 = db.create_conversation("  ")
        assert c2["title"] == "New Chat"

        listed = db.list_conversations()
        assert [c["id"] for c in listed] == [c2["id"], c1["id"]]

        # Appending messages bumps updated_at and message order is deterministic.
        m1 = db.add_message(c1["id"], "user", "What is doc-tor?")
        m2 = db.add_message(
            c1["id"],
            "assistant",
            "doc-tor is a hybrid KB [1].",
            citations=[{"index": 1, "document_title": "Overview"}],
            meta={"grounded": True, "abstained": False, "invalid_citations": []},
        )
        assert m1["role"] == "user"
        assert m2["citations"] == [{"index": 1, "document_title": "Overview"}]
        assert m2["meta"]["grounded"] is True

        # c1 should now appear first in list_conversations with message_count == 2.
        listed_after = db.list_conversations()
        assert listed_after[0]["id"] == c1["id"]
        assert listed_after[0]["message_count"] == 2

        detail = db.get_conversation(c1["id"])
        assert detail is not None
        assert [m["id"] for m in detail["messages"]] == [m1["id"], m2["id"]]

        renamed = db.rename_conversation(c1["id"], "Renamed Chat")
        assert renamed is not None
        assert renamed["title"] == "Renamed Chat"
        assert renamed["message_count"] == 2
        assert db.rename_conversation("missing-id", "Nope") is None

        with pytest.raises(KeyError):
            db.add_message("missing-id", "user", "hi")

        # Deleting conversation cascade-deletes its messages.
        assert db.delete_conversation(c1["id"]) is True
        assert db.delete_conversation(c1["id"]) is False
        assert db.get_conversation(c1["id"]) is None
        with db.lock:
            orphan_count = db.conn.execute(
                "SELECT COUNT(*) FROM conversation_messages WHERE conversation_id = ?",
                (c1["id"],),
            ).fetchone()[0]
        assert orphan_count == 0
    finally:
        db.close()


def test_update_document_metadata(tmp_path: Path) -> None:
    db = Database(tmp_path / "doc_meta.db")
    db.initialize()
    try:
        assert db.update_document_metadata("missing", title="X") is None

        now = datetime.now(UTC)
        doc = Document(
            id="doc-1",
            title="Original",
            source_path="/orig.md",
            format=DocumentFormat.MARKDOWN,
            content_hash="hash-1",
            markdown="# Orig",
            metadata={"tags": ["v1"], "author": "alice"},
            created_at=now,
            updated_at=now,
        )
        db.upsert_document(doc)

        # Title-only update preserves existing metadata.
        u1 = db.update_document_metadata("doc-1", title="Updated Title")
        assert u1 is not None
        assert u1.title == "Updated Title"
        assert u1.metadata == {"tags": ["v1"], "author": "alice"}

        # Metadata-only update preserves title.
        u2 = db.update_document_metadata("doc-1", metadata={"tags": ["v2", "rag"]})
        assert u2 is not None
        assert u2.title == "Updated Title"
        assert u2.metadata == {"tags": ["v2", "rag"]}
    finally:
        db.close()


def test_conversations_api_lifecycle_and_404s(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "kb",
        llm_provider="local",
        embedding_provider="local",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/api/v1/conversations").json() == []
        assert client.get("/api/v1/conversations/missing").status_code == 404
        assert client.patch("/api/v1/conversations/missing", json={"title": "X"}).status_code == 404
        assert client.delete("/api/v1/conversations/missing").status_code == 404
        assert (
            client.post(
                "/api/v1/conversations/missing/messages",
                json={"role": "user", "content": "hello"},
            ).status_code
            == 404
        )

        created = client.post("/api/v1/conversations", json={"title": "RAG Study"})
        assert created.status_code == 200
        conv_id = created.json()["id"]
        assert created.json()["title"] == "RAG Study"
        assert created.json()["message_count"] == 0

        msg_resp = client.post(
            f"/api/v1/conversations/{conv_id}/messages",
            json={
                "role": "user",
                "content": "Explain RRF",
                "citations": [],
                "meta": {"source": "test"},
            },
        )
        assert msg_resp.status_code == 200
        assert msg_resp.json()["content"] == "Explain RRF"

        detail = client.get(f"/api/v1/conversations/{conv_id}")
        assert detail.status_code == 200
        assert detail.json()["message_count"] == 1
        assert len(detail.json()["messages"]) == 1

        renamed = client.patch(
            f"/api/v1/conversations/{conv_id}",
            json={"title": "RRF Deep Dive"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "RRF Deep Dive"

        listed = client.get("/api/v1/conversations")
        assert listed.status_code == 200
        assert [c["id"] for c in listed.json()] == [conv_id]

        deleted = client.delete(f"/api/v1/conversations/{conv_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "conversation_id": conv_id}
        assert client.get(f"/api/v1/conversations/{conv_id}").status_code == 404
