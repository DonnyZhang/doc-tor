"""SQLite FTS5 full-text index with CJK unigram/bigram segmentation and safe query escaping."""

from __future__ import annotations

import re

from doc_tor.models.document import Chunk, Document, DocumentFormat
from doc_tor.storage.database import Database

_SEGMENT_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")
_LIKE_TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)
_CAMEL_PART_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+")


def _is_cjk_run(token: str) -> bool:
    return bool(token) and "\u4e00" <= token[0] <= "\u9fff"


def split_code_identifier(token: str) -> list[str]:
    """Split camelCase/PascalCase/snake_case identifier into lowercased sub-tokens."""
    parts: list[str] = []
    for piece in token.split("_"):
        if not piece:
            continue
        subparts = _CAMEL_PART_RE.findall(piece)
        if subparts:
            parts.extend(p.lower() for p in subparts)
        else:
            parts.append(piece.lower())
    return parts


def segment_for_fts(text: str, *, split_identifiers: bool = False) -> str:
    """Segment mixed Latin/CJK text into space-separated FTS5 tokens (unigrams + bigrams)."""
    tokens: list[str] = []
    for match in _SEGMENT_RE.findall(text):
        if _is_cjk_run(match):
            tokens.extend(match)
            if len(match) >= 2:
                tokens.extend(match[i : i + 2] for i in range(len(match) - 1))
        else:
            lower = match.lower()
            tokens.append(lower)
            if split_identifiers:
                for sub in split_code_identifier(match):
                    if sub != lower and len(sub) >= 2:
                        tokens.append(sub)
    return " ".join(tokens)


def build_fts_query(query: str) -> str:
    """Safely tokenize and double-quote query terms for SQLite FTS5 MATCH.

    Latin/numeric tokens are lowercased. Multi-character CJK runs emit bigrams
    so compound Chinese terms hit FTS5 BM25 directly with high precision;
    single-character CJK runs emit the unigram.
    """
    terms: list[str] = []
    for match in _SEGMENT_RE.findall(query):
        if _is_cjk_run(match):
            if len(match) >= 2:
                terms.extend(match[i : i + 2] for i in range(len(match) - 1))
            else:
                terms.append(match)
        else:
            lower = match.lower()
            terms.append(lower)
            # Emit camelCase / snake_case subparts so code queries hit both exact & split tokens.
            if "_" in match or any(ch.isupper() for ch in match[1:]):
                for sub in split_code_identifier(match):
                    if sub != lower and len(sub) >= 2:
                        terms.append(sub)
    if not terms:
        return ""
    # Deduplicate while preserving order.
    unique = list(dict.fromkeys(terms))
    quoted = ['"' + tok.replace('"', '""') + '"' for tok in unique]
    return " OR ".join(quoted)


class SQLiteFTSIndex:
    """Full-text BM25 search backed by SQLite FTS5."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def index_chunks(self, document: Document, chunks: list[Chunk]) -> None:
        is_code = document.format in {DocumentFormat.PYTHON, DocumentFormat.CODE}
        segmented_title = segment_for_fts(document.title, split_identifiers=is_code)
        rows = [
            (
                c.id,
                document.id,
                segmented_title,
                segment_for_fts(c.content, split_identifiers=is_code),
            )
            for c in chunks
        ]
        with self.db.lock, self.db.conn:
            self.db.conn.execute("DELETE FROM chunks_fts WHERE document_id = ?", (document.id,))
            self.db.conn.executemany(
                """
                INSERT INTO chunks_fts (chunk_id, document_id, title, content)
                VALUES (?, ?, ?, ?)
                """,
                rows,
            )

    def delete_document(self, document_id: str) -> None:
        with self.db.lock, self.db.conn:
            self.db.conn.execute("DELETE FROM chunks_fts WHERE document_id = ?", (document_id,))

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
                "SELECT chunk_id, bm25(chunks_fts) AS rank FROM chunks_fts WHERE chunks_fts MATCH ?"
            )
            if doc_ids:
                placeholders = ",".join("?" for _ in doc_ids)
                sql += f" AND document_id IN ({placeholders})"
                params.extend(doc_ids)
            sql += " ORDER BY rank ASC LIMIT ?"
            params.append(top_k)

            with self.db.lock:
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
        tokens = _LIKE_TOKEN_RE.findall(needle)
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

        with self.db.lock:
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
