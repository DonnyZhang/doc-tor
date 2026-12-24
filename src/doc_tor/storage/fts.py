"""SQLite FTS5 full-text index with safe query escaping and CJK substring fallback."""

from __future__ import annotations

import re

from doc_tor.models.document import Chunk, Document
from doc_tor.storage.database import Database

_TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def build_fts_query(query: str) -> str:
    """Safely tokenize and double-quote query terms for SQLite FTS5 MATCH."""
    tokens = _TOKEN_RE.findall(query)
    if not tokens:
        return ""
    # Deduplicate while preserving order.
    unique = list(dict.fromkeys(tokens))
    quoted = ['"' + tok.replace('"', '""') + '"' for tok in unique]
    return " OR ".join(quoted)


class SQLiteFTSIndex:
    """Full-text BM25 search backed by SQLite FTS5."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def index_chunks(self, document: Document, chunks: list[Chunk]) -> None:
        with self.db.conn:
            self.db.conn.execute(
                "DELETE FROM chunks_fts WHERE document_id = ?", (document.id,)
            )
            self.db.conn.executemany(
                """
                INSERT INTO chunks_fts (chunk_id, document_id, title, content)
                VALUES (?, ?, ?, ?)
                """,
                [(c.id, document.id, document.title, c.content) for c in chunks],
            )

    def delete_document(self, document_id: str) -> None:
        with self.db.conn:
            self.db.conn.execute(
                "DELETE FROM chunks_fts WHERE document_id = ?", (document_id,)
            )

    def search(
        self,
        query: str,
        top_k: int = 10,
        doc_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        fts_query = build_fts_query(query)
        results: list[tuple[str, float]] = []

        if fts_query:
            params: list[object] = [fts_query]
            sql = (
                "SELECT chunk_id, bm25(chunks_fts) AS rank "
                "FROM chunks_fts WHERE chunks_fts MATCH ?"
            )
            if doc_ids:
                placeholders = ",".join("?" for _ in doc_ids)
                sql += f" AND document_id IN ({placeholders})"
                params.extend(doc_ids)
            sql += " ORDER BY rank ASC LIMIT ?"
            params.append(top_k)

            rows = self.db.conn.execute(sql, tuple(params)).fetchall()
            if rows:
                # FTS5 bm25() returns negative scores where lower is better.
                raw_scores = [max(0.0, -float(r["rank"])) for r in rows]
                max_score = max(raw_scores) if raw_scores and max(raw_scores) > 0 else 1.0
                results = [
                    (str(r["chunk_id"]), score / max_score if max_score > 0 else 1.0)
                    for r, score in zip(rows, raw_scores, strict=True)
                ]

        if not results:
            results = self._like_fallback(query, top_k=top_k, doc_ids=doc_ids)

        return results

    def _like_fallback(
        self,
        query: str,
        top_k: int,
        doc_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        """Parameterized LIKE fallback for unsegmented CJK or substring queries."""
        needle = query.strip()
        if not needle:
            return []
        tokens = _TOKEN_RE.findall(needle)
        if not tokens:
            return []
        # Try full phrase first, then individual tokens.
        candidates = [needle, *[t for t in tokens if len(t) >= 2]]
        if not candidates:
            candidates = tokens[:3]

        clauses: list[str] = []
        params: list[object] = []
        for cand in candidates:
            like = f"%{cand}%"
            clauses.append("(c.content LIKE ? OR d.title LIKE ?)")
            params.extend([like, like])

        sql = (
            "SELECT c.id AS chunk_id, c.content, d.title "
            "FROM chunks c JOIN documents d ON d.id = c.document_id "
            f"WHERE ({' OR '.join(clauses)})"
        )
        if doc_ids:
            placeholders = ",".join("?" for _ in doc_ids)
            sql += f" AND c.document_id IN ({placeholders})"
            params.extend(doc_ids)

        rows = self.db.conn.execute(sql, tuple(params)).fetchall()
        scored: list[tuple[str, float]] = []
        lower_cands = [c.lower() for c in candidates]
        for row in rows:
            haystack = f"{row['title']}\n{row['content']}".lower()
            hits = sum(1 for c in lower_cands if c in haystack)
            score = hits / len(lower_cands)
            scored.append((str(row["chunk_id"]), score))
        scored.sort(key=lambda item: -item[1])
        return scored[:top_k]
