"""Tests for CJK-aware SQLite FTS5 segmentation, BM25 ranking, and thread safety."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest

from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat
from doc_tor.storage.database import Database
from doc_tor.storage.fts import SQLiteFTSIndex, build_fts_query, segment_for_fts


def _make_doc(doc_id: str, title: str, content: str) -> tuple[Document, list[Chunk]]:
    ts = datetime.now(UTC)
    doc = Document(
        id=doc_id,
        title=title,
        format=DocumentFormat.MARKDOWN,
        content_hash=f"hash-{doc_id}",
        markdown=content,
        created_at=ts,
        updated_at=ts,
    )
    chunk = Chunk(
        id=f"{doc_id}:chunk:0",
        document_id=doc_id,
        content=content,
        metadata=ChunkMetadata(chunk_index=0, start_char=0, end_char=len(content)),
    )
    return doc, [chunk]


def test_segment_for_fts_english_cjk_and_mixed() -> None:
    assert segment_for_fts("Hello, World! v2_beta") == "hello world v2_beta"
    assert segment_for_fts("知识") == "知 识 知识"
    assert segment_for_fts("图") == "图"
    assert segment_for_fts("知识图谱") == "知 识 图 谱 知识 识图 图谱"
    assert (
        segment_for_fts("doc-tor本体知识v2")
        == "doc tor 本 体 知 识 本体 体知 知识 v2"
    )
    assert segment_for_fts("  ---?!  ") == ""


def test_build_fts_query_bigrams_dedup_and_escaping() -> None:
    # Multi-character CJK emits bigrams (no noisy unigrams).
    assert build_fts_query("知识图谱") == '"知识" OR "识图" OR "图谱"'
    # Single-character CJK emits the unigram.
    assert build_fts_query("图") == '"图"'
    # Mixed Latin + CJK with duplicates and FTS5 metacharacters.
    q = build_fts_query('doc-tor: "本体知识" (doc-tor)* ?')
    assert q == '"doc" OR "tor" OR "本体" OR "体知" OR "知识"'
    assert "?" not in q
    assert "*" not in q
    assert "(" not in q
    assert ")" not in q
    assert build_fts_query("!!! ???") == ""


def test_cjk_compound_query_hits_fts5_bm25_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(tmp_path / "fts.db")
    db.initialize()
    fts = SQLiteFTSIndex(db)
    try:
        doc, chunks = _make_doc(
            "d1",
            title="知识库架构",
            content="这是一个支持中文检索与本体知识图谱的混合文档系统。",
        )
        db.upsert_document(doc)
        db.replace_chunks(doc.id, chunks)
        fts.index_chunks(doc, chunks)

        # Raw stored document title and chunk content remain untouched for display/citations.
        stored_doc = db.get_document("d1")
        stored_chunks = db.get_chunks_by_document("d1")
        assert stored_doc is not None and stored_doc.title == "知识库架构"
        assert stored_chunks[0].content == "这是一个支持中文检索与本体知识图谱的混合文档系统。"

        # Ensure FTS5 handles both compound and single-char CJK queries without _like_fallback.
        def fail_fallback(*args, **kwargs):
            raise AssertionError("_like_fallback should not be called for segmented CJK rows")

        monkeypatch.setattr(fts, "_like_fallback", fail_fallback)

        hits = fts.search("本体知识图谱", top_k=5)
        assert [cid for cid, _ in hits] == ["d1:chunk:0"]
        assert hits[0][1] == pytest.approx(1.0)

        single_hits = fts.search("谱", top_k=5)
        assert [cid for cid, _ in single_hits] == ["d1:chunk:0"]
    finally:
        db.close()


def test_cjk_bm25_ranking_precision_prefers_full_phrase_over_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(tmp_path / "rank.db")
    db.initialize()
    fts = SQLiteFTSIndex(db)
    try:
        docs = [
            _make_doc(
                "exact",
                title="检索优化指南",
                content="本章节介绍本体知识图谱的构建流程与索引策略。",
            ),
            _make_doc(
                "partial",
                title="基础知识",
                content="这里仅讨论一些通用的知识表示方法，不包含图谱。",
            ),
            _make_doc(
                "noise",
                title="杂项说明",
                content="本文包含一个基本概念、一些体系结构、几条通知以及若干图片与乐谱。",
            ),
        ]
        for doc, chunks in docs:
            db.upsert_document(doc)
            db.replace_chunks(doc.id, chunks)
            fts.index_chunks(doc, chunks)

        def fail_fallback(*args, **kwargs):
            raise AssertionError("_like_fallback should not be called")

        monkeypatch.setattr(fts, "_like_fallback", fail_fallback)

        hits = fts.search("本体知识图谱", top_k=5)
        ranked_ids = [cid for cid, _ in hits]
        assert ranked_ids[0] == "exact:chunk:0"
        assert "partial:chunk:0" in ranked_ids
        assert hits[0][1] > hits[1][1]
        # Scattered single-character overlap has no shared bigrams so it is excluded.
        assert "noise:chunk:0" not in ranked_ids

        # doc_ids filtering works alongside CJK FTS5 queries.
        filtered = fts.search("本体知识图谱", top_k=5, doc_ids=["partial"])
        assert [cid for cid, _ in filtered] == ["partial:chunk:0"]
    finally:
        db.close()


def test_like_fallback_still_handles_legacy_unsegmented_rows(tmp_path: Path) -> None:
    db = Database(tmp_path / "legacy.db")
    db.initialize()
    fts = SQLiteFTSIndex(db)
    try:
        doc, chunks = _make_doc(
            "legacy",
            title="旧版文档",
            content="这是一个尚未分词的向量检索测试文档。",
        )
        db.upsert_document(doc)
        db.replace_chunks(doc.id, chunks)
        # Insert raw unsegmented text directly to simulate a pre-upgrade index row.
        with db.lock, db.conn:
            db.conn.execute(
                "INSERT INTO chunks_fts (chunk_id, document_id, title, content) "
                "VALUES (?, ?, ?, ?)",
                (chunks[0].id, doc.id, doc.title, chunks[0].content),
            )

        hits = fts.search("向量检索", top_k=3)
        assert [cid for cid, _ in hits] == ["legacy:chunk:0"]
    finally:
        db.close()


def test_fts_thread_safe_concurrent_index_search_and_delete(tmp_path: Path) -> None:
    db = Database(tmp_path / "concurrent_fts.db")
    db.initialize()
    fts = SQLiteFTSIndex(db)
    total = 30

    def worker(i: int) -> None:
        doc, chunks = _make_doc(
            f"d{i:03d}",
            title=f"混合检索文档 {i}",
            content=f"这是第 {i} 篇关于本体知识图谱与 SQLite FTS5 的测试文档。",
        )
        db.upsert_document(doc)
        db.replace_chunks(doc.id, chunks)
        fts.index_chunks(doc, chunks)
        _ = fts.search("知识图谱 SQLite", top_k=5)
        if i % 3 == 0:
            fts.delete_document(doc.id)
            db.delete_document(doc.id)

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(worker, range(total)))

        expected_remaining = sum(1 for i in range(total) if i % 3 != 0)
        with db.lock:
            count = db.conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
        assert count == expected_remaining
        hits = fts.search("知识图谱", top_k=total)
        assert len(hits) == expected_remaining
    finally:
        db.close()
