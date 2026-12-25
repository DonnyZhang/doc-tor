"""Tests for SQLite concurrency, kb_meta, vector dim mismatch, and URL loader safety."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from doc_tor.ingestion.url_loader import JinaReaderClient, UrlFetchError
from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat
from doc_tor.storage.database import Database
from doc_tor.storage.vector import SQLiteVectorStore


def _make_doc(
    doc_id: str,
    source_path: str | None = None,
    content_hash: str | None = None,
    updated_at: datetime | None = None,
) -> Document:
    ts = updated_at or datetime.now(UTC)
    return Document(
        id=doc_id,
        title=f"Title {doc_id}",
        source_path=source_path,
        format=DocumentFormat.MARKDOWN,
        content_hash=content_hash or f"hash-{doc_id}",
        markdown=f"# {doc_id}\n\nBody.",
        created_at=ts,
        updated_at=ts,
    )


def _make_chunk(doc_id: str, index: int, content: str = "chunk body") -> Chunk:
    return Chunk(
        id=f"{doc_id}:chunk:{index}",
        document_id=doc_id,
        content=content,
        metadata=ChunkMetadata(chunk_index=index, start_char=0, end_char=len(content)),
    )


def test_db_lock_busy_timeout_and_kb_meta_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.initialize()
    try:
        assert isinstance(db.lock, type(threading.RLock()))
        busy_timeout = db.conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        assert int(busy_timeout) == 5000

        assert db.get_meta("embedding_model") is None
        db.set_meta("embedding_model", "text-embedding-3-small")
        assert db.get_meta("embedding_model") == "text-embedding-3-small"

        # Updating an existing key overwrites cleanly.
        db.set_meta("embedding_model", "BAAI/bge-m3")
        assert db.get_meta("embedding_model") == "BAAI/bge-m3"
    finally:
        db.close()


def test_get_document_by_source_path_returns_most_recently_updated(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.initialize()
    try:
        assert db.get_document_by_source_path("/docs/missing.md") is None

        t0 = datetime(2026, 1, 1, tzinfo=UTC)
        t1 = t0 + timedelta(hours=2)
        db.upsert_document(_make_doc("doc-old", source_path="/docs/a.md", updated_at=t0))
        db.upsert_document(_make_doc("doc-new", source_path="/docs/a.md", updated_at=t1))
        db.upsert_document(_make_doc("doc-other", source_path="/docs/b.md", updated_at=t1))

        latest = db.get_document_by_source_path("/docs/a.md")
        assert latest is not None
        assert latest.id == "doc-new"
    finally:
        db.close()


def test_list_all_chunks_orders_by_document_and_index(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.initialize()
    try:
        db.upsert_document(_make_doc("doc-b"))
        db.upsert_document(_make_doc("doc-a"))
        db.replace_chunks("doc-b", [_make_chunk("doc-b", 1), _make_chunk("doc-b", 0)])
        db.replace_chunks("doc-a", [_make_chunk("doc-a", 2), _make_chunk("doc-a", 0)])

        chunks = db.list_all_chunks()
        assert [(c.document_id, c.metadata.chunk_index) for c in chunks] == [
            ("doc-a", 0),
            ("doc-a", 2),
            ("doc-b", 0),
            ("doc-b", 1),
        ]
    finally:
        db.close()


def test_vector_stored_dims_and_mismatch_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    db = Database(tmp_path / "test.db")
    db.initialize()
    store = SQLiteVectorStore(db)
    try:
        assert store.stored_dims() == []

        db.upsert_document(_make_doc("doc-1"))
        c0 = _make_chunk("doc-1", 0, "hello")
        db.replace_chunks("doc-1", [c0])
        store.upsert([c0], [[1.0, 0.0, 0.0, 0.0]])

        assert store.stored_dims() == [4]

        with caplog.at_level(logging.WARNING, logger="doc_tor.storage.vector"):
            hits = store.search([1.0, 0.0, 0.0, 0.0], top_k=3)
            assert len(hits) == 1
            assert caplog.records == []

            mismatch_hits = store.search([1.0, 0.0], top_k=3)
            assert mismatch_hits == []
            assert len(caplog.records) == 1
            assert "query_dim=2" in caplog.records[0].message
            assert "stored_dims=[4]" in caplog.records[0].message

        # Mixed dimensions also emit a mismatch warning even when rows exist for query_dim.
        caplog.clear()
        db.upsert_document(_make_doc("doc-2"))
        c1 = _make_chunk("doc-2", 0, "world")
        db.replace_chunks("doc-2", [c1])
        store.upsert([c1], [[1.0, 0.0]])
        assert store.stored_dims() == [2, 4]

        with caplog.at_level(logging.WARNING, logger="doc_tor.storage.vector"):
            hits = store.search([1.0, 0.0], top_k=3)
            assert len(hits) == 1
            assert len(caplog.records) == 1
            assert "stored_dims=[2, 4]" in caplog.records[0].message
    finally:
        db.close()


def test_concurrent_sqlite_writes_are_thread_safe(tmp_path: Path) -> None:
    db = Database(tmp_path / "concurrent.db")
    db.initialize()
    store = SQLiteVectorStore(db)
    total = 40

    def worker(i: int) -> None:
        doc_id = f"doc-{i:03d}"
        doc = _make_doc(doc_id, source_path=f"/docs/{i}.md")
        chunk = _make_chunk(doc_id, 0, f"content {i}")
        db.upsert_document(doc)
        db.replace_chunks(doc_id, [chunk])
        store.upsert([chunk], [[float(i + 1), 1.0, 0.5, 0.25]])
        db.set_meta(f"meta-{i:03d}", str(i))

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(worker, range(total)))

        assert len(db.list_documents()) == total
        assert len(db.list_all_chunks()) == total
        assert store.stored_dims() == [4]
        assert db.get_meta("meta-000") == "0"
        assert db.get_meta(f"meta-{total - 1:03d}") == str(total - 1)
    finally:
        db.close()


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://localhost/secret",
        "http://LOCALHOST:8000/api",
        "https://sub.localhost/internal",
        "http://127.0.0.1/admin",
        "http://127.0.0.1:8080/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://192.168.1.10/router",
        "http://172.16.0.5/service",
        "http://0.0.0.0/",
        "http://[::1]/loopback",
        "http://[::ffff:127.0.0.1]/mapped",
        "http://[fe80::1]/link-local",
        "http://224.0.0.1/multicast",
    ],
)
def test_url_loader_blocks_ssrf_targets(blocked_url: str) -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, text="should not fetch")

    client = JinaReaderClient(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError, match="Blocked"):
        client.fetch(blocked_url)
    assert not called


def test_url_loader_allow_private_permits_local_targets() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="# Local Doc\n\nAllowed.")

    client = JinaReaderClient(allow_private=True, transport=httpx.MockTransport(handler))
    title, markdown, metadata = client.fetch("http://127.0.0.1:8000/local")
    assert title == "Local Doc"
    assert markdown == "# Local Doc\n\nAllowed."
    assert metadata["source_url"] == "http://127.0.0.1:8000/local"


def test_url_loader_enforces_max_bytes_via_content_length_and_body() -> None:
    def handler_large_header(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-length": "2048"},
            content=b"small",
        )

    client_header = JinaReaderClient(
        max_bytes=1024,
        transport=httpx.MockTransport(handler_large_header),
    )
    with pytest.raises(UrlFetchError, match="max_bytes"):
        client_header.fetch("https://example.com/big-header")

    class _ChunkedOversizeStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"a" * 600
            yield b"b" * 600

    def handler_stream(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_ChunkedOversizeStream())

    client_stream = JinaReaderClient(
        max_bytes=1024,
        transport=httpx.MockTransport(handler_stream),
    )
    with pytest.raises(UrlFetchError, match="max_bytes"):
        client_stream.fetch("https://example.com/big-stream")

    def handler_ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="# Ok\n\nSmall response.")

    client_ok = JinaReaderClient(
        max_bytes=1024,
        transport=httpx.MockTransport(handler_ok),
    )
    title, _, _ = client_ok.fetch("https://example.com/small")
    assert title == "Ok"
