"""Tests for SQLite PRAGMA user_version migrations and cached NetworkX ontology graph."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest

from doc_tor.models.ontology import EntityInstance, OntologyType, RelationLink
from doc_tor.storage.database import SCHEMA_VERSION, Database
from doc_tor.storage.graph import OntologyGraphStore


def _create_legacy_db(db_path: Path, version: int) -> None:
    """Create a v0/v1 SQLite DB without kb_meta containing sample document and entity rows."""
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
            CREATE TABLE entities (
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
            """
        )
        conn.execute(
            """
            INSERT INTO documents (
                id, title, source_path, format, content_hash, markdown,
                metadata_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "doc-legacy",
                "Legacy Doc",
                "/legacy.md",
                "markdown",
                "h1",
                "# Legacy",
                "{}",
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO entities (
                id, name, normalized_name, entity_type, aliases_json, properties_json,
                summary, source_doc_ids_json, source_chunk_ids_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "ent-legacy",
                "SQLite",
                "sqlite",
                "Technology",
                "[]",
                "{}",
                "Embedded DB",
                '["doc-legacy"]',
                '["doc-legacy:chunk:0"]',
                now,
                now,
            ),
        )
        conn.execute(f"PRAGMA user_version = {version};")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("legacy_version", [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12])
def test_legacy_db_migrates_to_v8_and_preserves_data(tmp_path: Path, legacy_version: int) -> None:
    db_path = tmp_path / f"legacy_v{legacy_version}.db"
    _create_legacy_db(db_path, version=legacy_version)

    db = Database(db_path)
    try:
        assert db.schema_version() == legacy_version
        db.initialize()
        assert SCHEMA_VERSION == 13
        assert db.schema_version() == SCHEMA_VERSION

        # Existing data is preserved intact.
        doc = db.get_document("doc-legacy")
        assert doc is not None
        assert doc.title == "Legacy Doc"

        graph_store = OntologyGraphStore(db)
        ent = graph_store.get_entity("ent-legacy")
        assert ent is not None
        assert ent.name == "SQLite"
        assert ent.canonical_key == "sqlite"
        assert ent.scope == "global"

        # Migrated kb_meta and conversations tables are usable immediately.
        db.set_meta("migrated_from", str(legacy_version))
        assert db.get_meta("migrated_from") == str(legacy_version)
        conv = db.create_conversation("Post-migration chat")
        assert db.get_conversation(conv["id"]) is not None

        # Repeated initialize() is idempotent.
        db.initialize()
        assert db.schema_version() == SCHEMA_VERSION
        assert db.get_meta("migrated_from") == str(legacy_version)
    finally:
        db.close()


def test_migrate_v11_to_v12_adds_palantir_interface_and_value_type_tables(tmp_path: Path) -> None:
    """Verify v11 -> v12 migration adds implements_json, parent_type, interfaces & value_types."""
    v11_path = tmp_path / "legacy_v11.db"
    fresh_path = tmp_path / "fresh_v12.db"
    now = datetime.now(UTC).isoformat()

    conn = sqlite3.connect(str(v11_path))
    try:
        conn.executescript(
            """
            CREATE TABLE ontology_types (
                name TEXT PRIMARY KEY,
                api_name TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                primary_key TEXT NOT NULL DEFAULT 'id',
                title_property TEXT NOT NULL DEFAULT 'name',
                properties_json TEXT NOT NULL DEFAULT '[]',
                allowed_relations_json TEXT NOT NULL DEFAULT '[]',
                domain_api_names_json TEXT NOT NULL DEFAULT '[]',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            PRAGMA user_version = 11;
            """
        )
        conn.execute(
            """
            INSERT INTO ontology_types (
                name, api_name, display_name, description, created_at, updated_at
            ) VALUES ('Loan', 'Loan', 'Loan', 'Pre-v12 Loan type', ?, ?)
            """,
            (now, now),
        )
        conn.commit()
    finally:
        conn.close()

    migrated = Database(v11_path)
    fresh = Database(fresh_path)
    try:
        assert migrated.schema_version() == 11
        migrated.initialize()
        fresh.initialize()
        assert migrated.schema_version() == fresh.schema_version() == SCHEMA_VERSION == 13

        mig_ot_cols = {
            str(r["name"])
            for r in migrated.conn.execute("PRAGMA table_info(ontology_types)").fetchall()
        }
        assert {"implements_json", "parent_type"} <= mig_ot_cols

        for tbl in ("ontology_interfaces", "ontology_value_types"):
            mig_cols = [
                (r["name"], r["type"], r["notnull"], r["dflt_value"], r["pk"])
                for r in migrated.conn.execute(f"PRAGMA table_info({tbl})").fetchall()
            ]
            fresh_cols = [
                (r["name"], r["type"], r["notnull"], r["dflt_value"], r["pk"])
                for r in fresh.conn.execute(f"PRAGMA table_info({tbl})").fetchall()
            ]
            assert mig_cols == fresh_cols, f"Schema mismatch on {tbl}"

        store = OntologyGraphStore(migrated)
        loan = store.get_type("Loan")
        assert loan is not None
        assert loan.description == "Pre-v12 Loan type"
        assert loan.implements == []
        assert loan.parent_type is None

        # Idempotent re-initialize
        migrated.initialize()
        assert migrated.schema_version() == 13
    finally:
        migrated.close()
        fresh.close()


def test_initialize_does_not_downgrade_future_schema_version(tmp_path: Path) -> None:
    db_path = tmp_path / "future.db"
    db = Database(db_path)
    try:
        db.initialize()
        db.conn.execute("PRAGMA user_version = 99;")
        db.initialize()
        assert db.schema_version() == 99
    finally:
        db.close()


def test_initialize_self_heals_missing_entity_links_v6_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "partial_v9.db"
    _create_legacy_db(db_path, version=SCHEMA_VERSION)
    db = Database(db_path)
    try:
        db.initialize()
        cols = {
            str(r["name"])
            for r in db.conn.execute("PRAGMA table_info(entity_links)").fetchall()
        }
        assert {"status", "condition", "evidence_excerpt", "source_doc_id"}.issubset(cols)
    finally:
        db.close()


def test_graph_cache_reuses_and_invalidates_on_mutations(tmp_path: Path) -> None:
    db = Database(tmp_path / "graph_cache.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        assert store.graph_rebuilds == 0
        initial_version = store.cache_version

        e1 = store.upsert_entity(
            EntityInstance(
                id="e1",
                name="FastAPI",
                entity_type="Technology",
                source_doc_ids=["doc-1", "doc-2"],
                source_chunk_ids=["doc-1:chunk:0", "doc-2:chunk:0"],
            )
        )
        e2 = store.upsert_entity(
            EntityInstance(
                id="e2",
                name="SQLite",
                entity_type="Technology",
                source_doc_ids=["doc-1"],
                source_chunk_ids=["doc-1:chunk:1"],
            )
        )
        store.add_link(
            RelationLink(
                id="l1",
                source_entity_id=e1.id,
                relation_type="USES",
                target_entity_id=e2.id,
                weight=0.9,
            )
        )
        assert store.cache_version > initial_version

        # First read builds the cache once.
        neighbors, links = store.get_neighbors(e1.id, depth=1)
        assert [e.name for e in neighbors] == ["SQLite"]
        assert len(links) == 1
        assert store.graph_rebuilds == 1

        # Repeated reads reuse the exact same cached graph without rebuilding.
        g1 = store.build_networkx_graph()
        g2 = store.build_networkx_graph()
        assert g1 is g2
        assert store.find_matching_entities("FastAPI")[0].id == e1.id
        assert store.find_matching_entities("SQLite")[0].id == e2.id
        neighbors_again, _ = store.get_neighbors(e1.id, depth=1)
        assert [e.name for e in neighbors_again] == ["SQLite"]
        assert store.graph_rebuilds == 1

        # upsert_entity invalidates cache and new entity appears immediately.
        v_before_entity = store.cache_version
        e3 = store.upsert_entity(EntityInstance(id="e3", name="NetworkX", entity_type="Technology"))
        assert store.cache_version == v_before_entity + 1
        assert store.find_matching_entities("NetworkX")[0].id == e3.id
        assert store.graph_rebuilds == 2

        # add_link invalidates cache and new neighbor appears immediately.
        v_before_link = store.cache_version
        store.add_link(
            RelationLink(
                id="l2",
                source_entity_id=e2.id,
                relation_type="TRAVERSED_BY",
                target_entity_id=e3.id,
            )
        )
        assert store.cache_version == v_before_link + 1
        hop2, _ = store.get_neighbors(e1.id, depth=2)
        assert {e.name for e in hop2} == {"SQLite", "NetworkX"}
        assert store.graph_rebuilds == 3

        # remove_document_references invalidates cache, GCs orphans, and updates provenance.
        v_before_remove = store.cache_version
        store.remove_document_references("doc-1")
        assert store.cache_version == v_before_remove + 1
        assert store.find_matching_entities("SQLite") == []
        matched = store.find_matching_entities("FastAPI")
        assert matched[0].source_doc_ids == ["doc-2"]
        assert matched[0].source_chunk_ids == ["doc-2:chunk:0"]
        assert store.graph_rebuilds == 4

        # upsert_type and delete_entity also invalidate cache cleanly.
        v_before_type = store.cache_version
        store.upsert_type(OntologyType(name="Dataset", description="Eval dataset"))
        assert store.cache_version == v_before_type + 1

        v_before_delete = store.cache_version
        assert store.delete_entity(e3.id) is True
        assert store.cache_version == v_before_delete + 1
        assert store.find_matching_entities("NetworkX") == []
    finally:
        db.close()


def test_graph_cache_thread_safety(tmp_path: Path) -> None:
    db = Database(tmp_path / "graph_threads.db")
    db.initialize()
    store = OntologyGraphStore(db)
    total = 20

    def worker(i: int) -> None:
        ent = store.upsert_entity(
            EntityInstance(
                id=f"e-{i}",
                name=f"Node{i}",
                entity_type="Concept",
                source_doc_ids=[f"doc-{i}"],
                source_chunk_ids=[f"doc-{i}:chunk:0"],
            )
        )
        _ = store.find_matching_entities(f"Node{i}")
        _ = store.get_neighbors(ent.id, depth=1)

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(worker, range(total)))

        assert len(store.find_matching_entities("Node", limit=50)) == total
        assert store.raw_count("entities") == total
    finally:
        db.close()
