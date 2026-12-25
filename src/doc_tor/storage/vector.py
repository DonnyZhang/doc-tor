"""Vector storage protocol, SQLite/NumPy default backend, and optional LanceDB adapter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

import numpy as np

from doc_tor.models.document import Chunk
from doc_tor.storage.database import Database

logger = logging.getLogger(__name__)


class VectorStore(Protocol):
    """Protocol for chunk embedding storage and similarity search."""

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        """Store or replace vectors for the provided chunks."""
        ...

    def delete_document(self, document_id: str) -> None:
        """Remove all vectors belonging to a document."""
        ...

    def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        doc_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        """Return top-k (chunk_id, cosine_similarity) tuples sorted descending."""
        ...


class SQLiteVectorStore:
    """Embedded vector store persisting float32 BLOBs inside SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def stored_dims(self) -> list[int]:
        """Return sorted distinct embedding dimensions present in chunk_vectors."""
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT DISTINCT dim FROM chunk_vectors ORDER BY dim ASC"
            ).fetchall()
        return [int(r["dim"]) for r in rows]

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length")
        if not chunks:
            return
        rows = []
        for chunk, vec in zip(chunks, vectors, strict=True):
            arr = np.asarray(vec, dtype=np.float32)
            rows.append((chunk.id, chunk.document_id, int(arr.size), arr.tobytes()))
        with self.db.lock, self.db.conn:
            self.db.conn.executemany(
                """
                INSERT INTO chunk_vectors (chunk_id, document_id, dim, vector)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chunk_id) DO UPDATE SET
                    document_id=excluded.document_id,
                    dim=excluded.dim,
                    vector=excluded.vector
                """,
                rows,
            )

    def delete_document(self, document_id: str) -> None:
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                "DELETE FROM chunk_vectors WHERE document_id = ?", (document_id,)
            )

    def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        doc_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        q = np.asarray(query_vector, dtype=np.float32)
        q_norm = float(np.linalg.norm(q))
        if q.size == 0 or q_norm == 0.0:
            return []

        params: list[object] = [int(q.size)]
        sql = "SELECT chunk_id, vector FROM chunk_vectors WHERE dim = ?"
        if doc_ids:
            placeholders = ",".join("?" for _ in doc_ids)
            sql += f" AND document_id IN ({placeholders})"
            params.extend(doc_ids)

        with self.db.lock:
            rows = self.db.conn.execute(sql, tuple(params)).fetchall()
            dims = self.stored_dims()

        if dims and (int(q.size) not in dims or len(dims) > 1):
            logger.warning(
                "Vector search dimension mismatch: query_dim=%d, stored_dims=%s",
                int(q.size),
                dims,
            )
        if not rows:
            return []

        chunk_ids = [str(r["chunk_id"]) for r in rows]
        matrix = np.vstack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows])
        norms = np.linalg.norm(matrix, axis=1)
        denom = np.where(norms > 0.0, norms * q_norm, 1.0)
        sims = (matrix @ q) / denom
        sims = np.where(norms > 0.0, sims, 0.0)

        top_indices = np.argsort(-sims)[:top_k]
        results: list[tuple[str, float]] = []
        for idx in top_indices:
            score = float(sims[idx])
            if score > 0.0:
                results.append((chunk_ids[int(idx)], score))
        return results


class LanceDBVectorStore:
    """Optional LanceDB-backed vector store adapter."""

    def __init__(self, uri: Path, table_name: str = "chunk_vectors") -> None:
        try:
            import lancedb
        except ImportError as exc:
            raise ImportError(
                "LanceDB vector backend requires the optional 'lancedb' extra. "
                "Install it with: uv sync --extra lancedb"
            ) from exc
        self._lancedb = lancedb
        self.uri = Path(uri)
        self.uri.mkdir(parents=True, exist_ok=True)
        self.table_name = table_name
        self._conn = lancedb.connect(str(self.uri))

    def _get_table(self):
        if self.table_name in self._conn.table_names():
            return self._conn.open_table(self.table_name)
        return None

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length")
        if not chunks:
            return
        records = [
            {
                "chunk_id": chunk.id,
                "document_id": chunk.document_id,
                "vector": [float(v) for v in vec],
            }
            for chunk, vec in zip(chunks, vectors, strict=True)
        ]
        table = self._get_table()
        if table is None:
            self._conn.create_table(self.table_name, data=records)
        else:
            doc_ids = sorted({c.document_id for c in chunks})
            for doc_id in doc_ids:
                escaped = doc_id.replace("'", "''")
                table.delete(f"document_id = '{escaped}'")
            table.add(records)

    def delete_document(self, document_id: str) -> None:
        table = self._get_table()
        if table is not None:
            escaped = document_id.replace("'", "''")
            table.delete(f"document_id = '{escaped}'")

    def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        doc_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        table = self._get_table()
        if table is None:
            return []
        builder = table.search(query_vector).metric("cosine").limit(top_k)
        if doc_ids:
            escaped = ", ".join("'" + d.replace("'", "''") + "'" for d in doc_ids)
            builder = builder.where(f"document_id IN ({escaped})")
        rows = builder.to_list()
        results: list[tuple[str, float]] = []
        for row in rows:
            dist = float(row.get("_distance", 1.0))
            results.append((str(row["chunk_id"]), max(0.0, 1.0 - dist)))
        return results
