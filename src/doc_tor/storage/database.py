"""SQLite database management for documents, chunks, FTS5, vectors, and ontology graph."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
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

CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    heading_path_json TEXT NOT NULL DEFAULT '[]',
    start_char INTEGER NOT NULL DEFAULT 0,
    end_char INTEGER NOT NULL DEFAULT 0,
    extra_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chunks_document_id ON chunks(document_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    document_id UNINDEXED,
    title,
    content,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    FOREIGN KEY (chunk_id) REFERENCES chunks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chunk_vectors_document_id ON chunk_vectors(document_id);

CREATE TABLE IF NOT EXISTS ontology_types (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    properties_json TEXT NOT NULL DEFAULT '[]',
    allowed_relations_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    properties_json TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    source_chunk_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_norm_type
    ON entities(normalized_name, entity_type);

CREATE TABLE IF NOT EXISTS entity_links (
    id TEXT PRIMARY KEY,
    source_entity_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    target_entity_id TEXT NOT NULL,
    properties_json TEXT NOT NULL DEFAULT '{}',
    weight REAL NOT NULL DEFAULT 1.0,
    evidence_chunk_id TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (source_entity_id) REFERENCES entities(id) ON DELETE CASCADE,
    FOREIGN KEY (target_entity_id) REFERENCES entities(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_links_source ON entity_links(source_entity_id);
CREATE INDEX IF NOT EXISTS idx_links_target ON entity_links(target_entity_id);

CREATE TABLE IF NOT EXISTS kb_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _row_to_document(row: sqlite3.Row) -> Document:
    return Document(
        id=row["id"],
        title=row["title"],
        source_path=row["source_path"],
        format=DocumentFormat(row["format"]),
        content_hash=row["content_hash"],
        markdown=row["markdown"],
        metadata=json.loads(row["metadata_json"]),
        created_at=_parse_dt(row["created_at"]),
        updated_at=_parse_dt(row["updated_at"]),
    )


def _row_to_chunk(row: sqlite3.Row) -> Chunk:
    return Chunk(
        id=row["id"],
        document_id=row["document_id"],
        content=row["content"],
        metadata=ChunkMetadata(
            heading_path=json.loads(row["heading_path_json"]),
            chunk_index=row["chunk_index"],
            start_char=row["start_char"],
            end_char=row["end_char"],
            extra=json.loads(row["extra_json"]),
        ),
    )


SCHEMA_VERSION = 2


class Database:
    """Thread-safe local SQLite storage coordinator (WAL + foreign keys enabled)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.execute("PRAGMA journal_mode = WAL;")
        self.conn.execute("PRAGMA busy_timeout = 5000;")

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    def schema_version(self) -> int:
        """Return the current SQLite schema PRAGMA user_version."""
        with self._lock:
            row = self.conn.execute("PRAGMA user_version;").fetchone()
        return int(row[0]) if row else 0

    def _migrate_to_v2(self) -> None:
        """Migrate v0/v1 databases to schema v2 (ensures kb_meta table exists)."""
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kb_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

    def initialize(self) -> None:
        """Create schema tables and apply pending migrations idempotently."""
        with self._lock:
            current_version = self.schema_version()
            self.conn.executescript(_SCHEMA_SQL)
            with self.conn:
                if current_version < 2:
                    self._migrate_to_v2()
                elif current_version < SCHEMA_VERSION:
                    self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # -- Metadata --

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM kb_meta WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        now = datetime.now(UTC).isoformat()
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO kb_meta (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (key, value, now),
            )

    # -- Documents --

    def upsert_document(self, doc: Document) -> Document:
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO documents (
                    id, title, source_path, format, content_hash, markdown,
                    metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    source_path=excluded.source_path,
                    format=excluded.format,
                    content_hash=excluded.content_hash,
                    markdown=excluded.markdown,
                    metadata_json=excluded.metadata_json,
                    updated_at=excluded.updated_at
                """,
                (
                    doc.id,
                    doc.title,
                    doc.source_path,
                    doc.format.value,
                    doc.content_hash,
                    doc.markdown,
                    json.dumps(doc.metadata, ensure_ascii=False),
                    doc.created_at.isoformat(),
                    doc.updated_at.isoformat(),
                ),
            )
        return doc

    def get_document(self, doc_id: str) -> Document | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM documents WHERE id = ?", (doc_id,)
            ).fetchone()
        return _row_to_document(row) if row else None

    def get_document_by_hash(self, content_hash: str) -> Document | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM documents WHERE content_hash = ?", (content_hash,)
            ).fetchone()
        return _row_to_document(row) if row else None

    def get_document_by_source_path(self, source_path: str) -> Document | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM documents WHERE source_path = ? ORDER BY updated_at DESC LIMIT 1",
                (source_path,),
            ).fetchone()
        return _row_to_document(row) if row else None

    def list_documents(self) -> list[Document]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM documents ORDER BY updated_at DESC"
            ).fetchall()
        return [_row_to_document(r) for r in rows]

    def delete_document(self, doc_id: str) -> bool:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM chunks_fts WHERE document_id = ?", (doc_id,))
            cur = self.conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        return cur.rowcount > 0

    # -- Chunks --

    def replace_chunks(self, doc_id: str, chunks: list[Chunk]) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM chunks WHERE document_id = ?", (doc_id,))
            self.conn.executemany(
                """
                INSERT INTO chunks (
                    id, document_id, chunk_index, content, heading_path_json,
                    start_char, end_char, extra_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c.id,
                        c.document_id,
                        c.metadata.chunk_index,
                        c.content,
                        json.dumps(c.metadata.heading_path, ensure_ascii=False),
                        c.metadata.start_char,
                        c.metadata.end_char,
                        json.dumps(c.metadata.extra, ensure_ascii=False),
                    )
                    for c in chunks
                ],
            )

    def get_chunks_by_document(self, doc_id: str) -> list[Chunk]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM chunks WHERE document_id = ? ORDER BY chunk_index ASC",
                (doc_id,),
            ).fetchall()
        return [_row_to_chunk(r) for r in rows]

    def list_all_chunks(self) -> list[Chunk]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM chunks ORDER BY document_id ASC, chunk_index ASC"
            ).fetchall()
        return [_row_to_chunk(r) for r in rows]

    def get_chunks_by_ids(self, chunk_ids: list[str]) -> dict[str, tuple[Chunk, str]]:
        """Return mapping chunk_id -> (Chunk, document_title)."""
        if not chunk_ids:
            return {}
        placeholders = ",".join("?" for _ in chunk_ids)
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT c.*, d.title AS document_title
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.id IN ({placeholders})
                """,
                chunk_ids,
            ).fetchall()
        return {row["id"]: (_row_to_chunk(row), row["document_title"]) for row in rows}

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()
