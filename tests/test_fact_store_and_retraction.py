"""Tests for Schema v8, PropertyFact ledger, retraction, FTS5/vectors, and SQL pushdown."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from doc_tor.models.document import Document, DocumentFormat
from doc_tor.models.ontology import (
    ConstraintCheckResult,
    EntityInstance,
    EvaluationStatus,
    OntologyConstraint,
    PropertyFact,
    RelationLink,
)
from doc_tor.storage.database import SCHEMA_VERSION, Database
from doc_tor.storage.graph import OntologyGraphStore


def _build_v7_database(db_path: Path) -> None:
    """Create a schema-v7 SQLite DB with legacy entity_links lacking source_doc_id."""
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
            CREATE TABLE ontology_types (
                name TEXT PRIMARY KEY,
                description TEXT NOT NULL DEFAULT '',
                properties_json TEXT NOT NULL DEFAULT '[]',
                allowed_relations_json TEXT NOT NULL DEFAULT '[]',
                api_name TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                primary_key TEXT NOT NULL DEFAULT 'id',
                title_property TEXT NOT NULL DEFAULT 'name',
                domain_api_names_json TEXT NOT NULL DEFAULT '[]',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'active',
                locked INTEGER NOT NULL DEFAULT 0,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE entities (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                canonical_key TEXT NOT NULL DEFAULT '',
                scope TEXT NOT NULL DEFAULT 'global',
                entity_type TEXT NOT NULL,
                aliases_json TEXT NOT NULL DEFAULT '[]',
                properties_json TEXT NOT NULL DEFAULT '{}',
                summary TEXT NOT NULL DEFAULT '',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                source_chunk_ids_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE entity_links (
                id TEXT PRIMARY KEY,
                source_entity_id TEXT NOT NULL,
                relation_type TEXT NOT NULL,
                target_entity_id TEXT NOT NULL,
                properties_json TEXT NOT NULL DEFAULT '{}',
                weight REAL NOT NULL DEFAULT 1.0,
                evidence_chunk_id TEXT,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                condition TEXT NOT NULL DEFAULT '',
                evidence_excerpt TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (source_entity_id) REFERENCES entities(id) ON DELETE CASCADE,
                FOREIGN KEY (target_entity_id) REFERENCES entities(id) ON DELETE CASCADE
            );
            CREATE TABLE ontology_constraints (
                id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                name TEXT NOT NULL,
                constraint_type TEXT NOT NULL DEFAULT 'threshold',
                target_entity TEXT NOT NULL DEFAULT '',
                target_property TEXT NOT NULL DEFAULT '',
                operator TEXT NOT NULL DEFAULT '',
                value TEXT NOT NULL DEFAULT '',
                expression TEXT NOT NULL DEFAULT '',
                severity TEXT NOT NULL DEFAULT 'hard',
                status TEXT NOT NULL DEFAULT 'active',
                evidence_chunk_id TEXT,
                evidence_excerpt TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0.8,
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
            """
        )
        conn.execute(
            """
            INSERT INTO entities (
                id, name, normalized_name, canonical_key, scope, entity_type,
                aliases_json, properties_json, summary, source_doc_ids_json,
                source_chunk_ids_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'global', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "ent-hsbc",
                "香港上海滙豐銀行有限公司",
                "香港上海滙豐銀行有限公司",
                "香港上海滙豐銀行有限公司",
                "Organization",
                '["HBAP", "HSBC HK"]',
                '{"cet1_ratio": "16.5%"}',
                "香港主要發鈔及商業銀行",
                '["doc-q2"]',
                '["doc-q2:chunk:0"]',
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO entities (
                id, name, normalized_name, canonical_key, scope, entity_type,
                aliases_json, properties_json, summary, source_doc_ids_json,
                source_chunk_ids_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'global', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "ent-ord",
                "銀行業條例",
                "銀行業條例",
                "銀行業條例",
                "Regulation",
                '["Banking Ordinance"]',
                "{}",
                "香港銀行監管法例",
                '["doc-q2"]',
                '["doc-q2:chunk:1"]',
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO entity_links (
                id, source_entity_id, relation_type, target_entity_id,
                properties_json, weight, evidence_chunk_id, created_at,
                status, condition, evidence_excerpt
            ) VALUES (?, ?, ?, ?, '{}', 1.0, ?, ?, 'required', '', '遵循銀行業條例')
            """,
            (
                "lnk-1",
                "ent-hsbc",
                "COMPLIES_WITH",
                "ent-ord",
                "doc-q2:chunk:1",
                now,
            ),
        )
        conn.execute("PRAGMA user_version = 7;")
        conn.commit()
    finally:
        conn.close()


def test_migrate_v7_to_v8_backfills_link_source_doc_and_matches_fresh_schema(
    tmp_path: Path,
) -> None:
    v7_path = tmp_path / "legacy_v7.db"
    fresh_path = tmp_path / "fresh_v8.db"
    _build_v7_database(v7_path)

    migrated_db = Database(v7_path)
    fresh_db = Database(fresh_path)
    try:
        assert migrated_db.schema_version() == 7
        migrated_db.initialize()
        fresh_db.initialize()

        assert SCHEMA_VERSION == 13
        assert migrated_db.schema_version() == SCHEMA_VERSION
        assert fresh_db.schema_version() == SCHEMA_VERSION

        for target_db in (migrated_db, fresh_db):
            tables = {
                str(r["name"])
                for r in target_db.conn.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'virtual')"
                ).fetchall()
            }
            assert {
                "entity_property_facts",
                "entities_fts",
                "entity_vectors",
                "constraint_evaluations",
                "entity_links",
            }.issubset(tables)

        mig_fact_cols = {
            str(r["name"])
            for r in migrated_db.conn.execute(
                "PRAGMA table_info(entity_property_facts)"
            ).fetchall()
        }
        fresh_fact_cols = {
            str(r["name"])
            for r in fresh_db.conn.execute(
                "PRAGMA table_info(entity_property_facts)"
            ).fetchall()
        }
        assert mig_fact_cols == fresh_fact_cols

        mig_link_cols = {
            str(r["name"])
            for r in migrated_db.conn.execute("PRAGMA table_info(entity_links)").fetchall()
        }
        fresh_link_cols = {
            str(r["name"])
            for r in fresh_db.conn.execute("PRAGMA table_info(entity_links)").fetchall()
        }
        assert "source_doc_id" in mig_link_cols
        assert mig_link_cols == fresh_link_cols

        store = OntologyGraphStore(migrated_db)
        links = store.list_links()
        assert len(links) == 1
        assert links[0].source_doc_id == "doc-q2"

        # Lazy entities_fts backfill indexes migrated v7 entities automatically on search
        fts_hits = store.search_entities_fts("滙豐銀行 HBAP")
        assert fts_hits
        assert fts_hits[0][0] == "ent-hsbc"

        # Manual facts with source_doc_id='manual' succeed without FK violation on documents(id)
        recorded = store.record_property_facts(
            [
                PropertyFact(
                    id="fact-manual",
                    entity_id="ent-hsbc",
                    property_key="regulator",
                    value="HKMA",
                    source_doc_id="manual",
                )
            ]
        )
        assert recorded == 1
        hsbc = store.get_entity("ent-hsbc")
        assert hsbc is not None
        assert hsbc.properties["regulator"] == "HKMA"
    finally:
        migrated_db.close()
        fresh_db.close()


def test_multi_period_property_fact_materialization_and_q3_retraction_to_q2(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "facts.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        hsbc = store.upsert_entity(
            EntityInstance(
                id="ent-hsbc",
                name="香港上海滙豐銀行有限公司",
                entity_type="Organization",
                aliases=["HBAP"],
                properties={"cet1_ratio": "16.5%"},
                source_doc_ids=["doc-q2", "doc-q3"],
                source_chunk_ids=["doc-q2:chunk:0", "doc-q3:chunk:0"],
            )
        )
        t0 = datetime(2026, 8, 1, tzinfo=UTC)
        t1 = t0 + timedelta(days=60)

        # Record Q2 (16.5%) and Q3 (17.0% + Q3-only metric liquidity_coverage_ratio)
        count = store.record_property_facts(
            [
                PropertyFact(
                    id="f-q2-cet1",
                    entity_id=hsbc.id,
                    property_key="cet1_ratio",
                    value="16.5%",
                    num_value=16.5,
                    unit="%",
                    effective_period="2026-Q2",
                    as_of="2026-06-30",
                    source_doc_id="doc-q2",
                    source_chunk_id="doc-q2:chunk:0",
                    created_at=t0,
                ),
                PropertyFact(
                    id="f-q3-cet1",
                    entity_id=hsbc.id,
                    property_key="cet1_ratio",
                    value="17.0%",
                    num_value=17.0,
                    unit="%",
                    effective_period="2026-Q3",
                    as_of="2026-09-30",
                    source_doc_id="doc-q3",
                    source_chunk_id="doc-q3:chunk:0",
                    created_at=t1,
                ),
                PropertyFact(
                    id="f-q3-lcr",
                    entity_id=hsbc.id,
                    property_key="liquidity_coverage_ratio",
                    value="135.9%",
                    effective_period="2026-Q3",
                    as_of="2026-09-30",
                    source_doc_id="doc-q3",
                    source_chunk_id="doc-q3:chunk:1",
                    created_at=t1,
                ),
            ]
        )
        assert count == 3

        # Latest period (2026-Q3 = 17.0%) wins over First-Write Q2 (16.5%)
        current = store.get_entity(hsbc.id)
        assert current is not None
        assert current.properties["cet1_ratio"] == "17.0%"
        assert current.properties["liquidity_coverage_ratio"] == "135.9%"

        # Out-of-order historical upload (Q1 2026 = 16.1% uploaded later) must NOT overwrite Q3!
        store.upsert_entity(
            current.model_copy(update={"source_doc_ids": ["doc-q2", "doc-q3", "doc-q1"]})
        )
        store.record_property_facts(
            [
                PropertyFact(
                    id="f-q1-cet1",
                    entity_id=hsbc.id,
                    property_key="cet1_ratio",
                    value="16.1%",
                    num_value=16.1,
                    unit="%",
                    effective_period="2026-Q1",
                    as_of="2026-03-31",
                    source_doc_id="doc-q1",
                    created_at=t1 + timedelta(days=5),
                )
            ]
        )
        after_q1 = store.get_entity(hsbc.id)
        assert after_q1 is not None
        assert after_q1.properties["cet1_ratio"] == "17.0%"

        # Dedup check: re-recording same (entity_id, normalized_key, doc, period)
        store.record_property_facts(
            [
                PropertyFact(
                    id="f-q3-cet1-dup",
                    entity_id=hsbc.id,
                    property_key="cet1_ratio",
                    value="17.0%",
                    num_value=17.0,
                    unit="%",
                    effective_period="2026-Q3",
                    as_of="2026-09-30",
                    confidence=0.95,
                    source_doc_id="doc-q3",
                )
            ]
        )
        cet1_history = store.list_property_facts(entity_id=hsbc.id, property_key="cet1_ratio")
        assert [(f.effective_period, f.value) for f in cet1_history] == [
            ("2026-Q1", "16.1%"),
            ("2026-Q2", "16.5%"),
            ("2026-Q3", "17.0%"),
        ]

        # Retracting Q3 document reverts cet1_ratio cleanly to Q2 (16.5%) and drops Q3-only LCR!
        retract_stats = store.remove_document_references("doc-q3")
        assert retract_stats["deleted_facts"] == 2
        assert retract_stats["updated_entities"] == 1
        assert retract_stats["deleted_entities"] == 0

        reverted = store.get_entity(hsbc.id)
        assert reverted is not None
        assert reverted.properties == {"cet1_ratio": "16.5%"}
        assert "liquidity_coverage_ratio" not in reverted.properties
        assert set(reverted.source_doc_ids) == {"doc-q2", "doc-q1"}
        assert store.search_entities_fts("135.9") == []
        assert store.search_entities_fts("16.5")[0][0] == hsbc.id
    finally:
        db.close()


def test_orphan_entity_and_link_garbage_collection_on_document_delete(tmp_path: Path) -> None:
    db = Database(tmp_path / "retraction_gc.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        shared = store.upsert_entity(
            EntityInstance(
                id="ent-gateway",
                name="PaymentGateway",
                entity_type="Service",
                source_doc_ids=["doc-1", "doc-2"],
                source_chunk_ids=["doc-1:chunk:0", "doc-2:chunk:0"],
            )
        )
        orphan = store.upsert_entity(
            EntityInstance(
                id="ent-legacy-vault",
                name="LegacyVaultDB",
                entity_type="DataStore",
                source_doc_ids=["doc-2"],
                source_chunk_ids=["doc-2:chunk:1"],
            )
        )
        peer_doc1 = store.upsert_entity(
            EntityInstance(
                id="ent-risk",
                name="RiskEngine",
                entity_type="Service",
                source_doc_ids=["doc-1"],
                source_chunk_ids=["doc-1:chunk:1"],
            )
        )
        store.record_property_facts(
            [
                PropertyFact(
                    id="f1",
                    entity_id=shared.id,
                    property_key="latency",
                    value="120ms",
                    source_doc_id="doc-1",
                ),
                PropertyFact(
                    id="f2",
                    entity_id=orphan.id,
                    property_key="storage_engine",
                    value="SQLite",
                    source_doc_id="doc-2",
                ),
            ]
        )
        store.upsert_entity_vectors(
            [
                (shared.id, [1.0, 0.0, 0.0]),
                (orphan.id, [0.0, 1.0, 0.0]),
            ]
        )

        # Link 1 belongs to doc-1; Link 2 auto-derives source_doc_id='doc-2' from evidence_chunk_id
        l1 = store.add_link(
            RelationLink(
                id="l-doc1",
                source_entity_id=shared.id,
                relation_type="DEPENDS_ON",
                target_entity_id=peer_doc1.id,
                evidence_chunk_id="doc-1:chunk:0",
            )
        )
        l2 = store.add_link(
            RelationLink(
                id="l-doc2",
                source_entity_id=shared.id,
                relation_type="ACCESSES",
                target_entity_id=orphan.id,
                status="prohibited",
                evidence_chunk_id="doc-2:chunk:1",
            )
        )
        assert l1.source_doc_id == "doc-1"
        assert l2.source_doc_id == "doc-2"

        # Prime NetworkX cache before deletion
        _ = store.build_networkx_graph()

        stats = store.remove_document_references("doc-2")
        assert stats == {
            "deleted_facts": 1,
            "deleted_links": 1,
            "deleted_entities": 1,
            "updated_entities": 1,
            "deleted_interfaces": 0,
            "updated_interfaces": 0,
            "deleted_value_types": 0,
            "updated_value_types": 0,
        }

        assert store.get_entity(orphan.id) is None
        assert store.search_entities_fts("LegacyVaultDB") == []
        assert store.search_entity_vectors([0.0, 1.0, 0.0]) == []

        surviving_links = store.list_links()
        assert [lk.id for lk in surviving_links] == ["l-doc1"]

        graph = store.build_networkx_graph()
        assert orphan.id not in graph
        assert shared.id in graph
    finally:
        db.close()


def test_entity_fts5_punctuation_cjk_safety_and_vector_search(tmp_path: Path) -> None:
    db = Database(tmp_path / "fts_vec.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        e1 = store.upsert_entity(
            EntityInstance(
                id="e-hsbc",
                name="香港上海滙豐銀行有限公司",
                entity_type="Organization",
                aliases=["HBAP", "The Hongkong and Shanghai Banking Corporation"],
                properties={"普通股權一級比率": "17.0%"},
                summary="亞太區核心銀行實體",
            )
        )
        e2 = store.upsert_entity(
            EntityInstance(
                id="e-pg",
                name="PaymentGateway",
                entity_type="Service",
                aliases=["pay_gw"],
                properties={"p99_latency": "120ms"},
                summary="Core payment ingress gateway",
            )
        )

        # CJK bigram, camelCase subpart, alias, and property searches all hit cleanly
        assert store.search_entities_fts("滙豐銀行")[0][0] == e1.id
        assert store.search_entities_fts("普通股權一級比率")[0][0] == e1.id
        assert store.search_entities_fts("payment gateway")[0][0] == e2.id

        # Punctuation / FTS5 operator syntax torture queries never raise OperationalError
        for noisy_query in [
            'CET1 >= 9.88% (Pillar 3) "HBAP" AND/OR NOT * : ^ ~',
            "香港上海滙豐銀行：17.0% [2025: 19.1%]?!",
            "*** --- ??? ((())) \"\" '' :::",
            "",
            "   ",
        ]:
            _ = store.search_entities_fts(noisy_query)

        # update_entity and delete_entity keep entities_fts synchronized
        store.update_entity(e2.id, summary="Updated settlement router")
        assert store.search_entities_fts("settlement router")[0][0] == e2.id

        # Vector upsert + cosine similarity ranking
        store.upsert_entity_vectors(
            [
                (e1.id, [0.9, 0.1, 0.0, 0.0]),
                (e2.id, [0.0, 0.1, 0.95, 0.0]),
            ]
        )
        vec_hits = store.search_entity_vectors([1.0, 0.0, 0.0, 0.0], limit=5)
        assert [eid for eid, _ in vec_hits] == [e1.id]
        assert vec_hits[0][1] == pytest.approx(0.9 / (0.82**0.5), rel=1e-4)

        assert store.delete_entity(e2.id) is True
        assert store.search_entities_fts("PaymentGateway") == []
        assert store.search_entity_vectors([0.0, 0.0, 1.0, 0.0]) == []
    finally:
        db.close()


def test_sql_pushdown_predicates_and_constraint_evaluation_cache(tmp_path: Path) -> None:
    db = Database(tmp_path / "pushdown_cache.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        doc = Document(
            id="doc-reg",
            title="Capital Regulation",
            source_path=None,
            format=DocumentFormat.MARKDOWN,
            content_hash="hash-reg",
            markdown="# Regulation",
        )
        db.upsert_document(doc)

        b1 = store.upsert_entity(
            EntityInstance(
                id="bank-a",
                name="Bank Alpha",
                entity_type="Organization",
                source_doc_ids=["doc-reg"],
            )
        )
        b2 = store.upsert_entity(
            EntityInstance(
                id="bank-b",
                name="Bank Beta",
                entity_type="Organization",
                source_doc_ids=["doc-reg"],
            )
        )
        b3 = store.upsert_entity(
            EntityInstance(
                id="bank-c",
                name="Bank Gamma",
                entity_type="Organization",
                source_doc_ids=["doc-reg"],
            )
        )

        store.record_property_facts(
            [
                PropertyFact(
                    id="fa",
                    entity_id=b1.id,
                    property_key="普通股權一級比率",
                    value="17.0%",
                    num_value=17.0,
                    unit="%",
                    effective_period="2026-Q3",
                    source_doc_id="doc-reg",
                ),
                PropertyFact(
                    id="fb",
                    entity_id=b2.id,
                    property_key="cet1_ratio",
                    value="12.5%",
                    num_value=12.5,
                    unit="%",
                    effective_period="2026-Q3",
                    source_doc_id="doc-reg",
                ),
                PropertyFact(
                    id="fc",
                    entity_id=b3.id,
                    property_key="cet1_ratio",
                    value="9.2%",
                    num_value=9.2,
                    unit="%",
                    effective_period="2026-Q2",
                    source_doc_id="doc-reg",
                ),
                PropertyFact(
                    id="frating",
                    entity_id=b1.id,
                    property_key="rating_tier",
                    value="Tier-1 Global",
                    source_doc_id="doc-reg",
                ),
            ]
        )

        # Cross-lingual canonical_metric='cet1' + numeric SQL pushdown predicates
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1", op=">=", num_value=12.5
        ) == {"bank-a", "bank-b"}
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1", op=">", num_value=12.5
        ) == {"bank-a"}
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1", op="<", num_value=10.0
        ) == {"bank-c"}
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1", op="<=", num_value=12.5
        ) == {"bank-b", "bank-c"}
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1", op="=", num_value=12.5
        ) == {"bank-b"}
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1", op="!=", num_value=12.5
        ) == {"bank-a", "bank-c"}
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1", op="between", num_value=10.0, num_value_hi=15.0
        ) == {"bank-b"}
        assert store.query_entity_ids_by_fact_sql(
            canonical_metric="cet1",
            op=">=",
            num_value=9.0,
            effective_period="2026-Q2",
        ) == {"bank-c"}
        assert store.query_entity_ids_by_fact_sql(
            normalized_key="rating_tier", op="contains", text_value="global"
        ) == {"bank-a"}
        assert store.query_entity_ids_by_fact_sql(
            normalized_key="rating_tier", op="exists"
        ) == {"bank-a"}

        # Constraint evaluation cache keyed by ontology_revision
        store.replace_document_constraints(
            "doc-reg",
            [
                OntologyConstraint(
                    id="cons-cet1",
                    document_id="doc-reg",
                    name="Minimum CET1 Ratio",
                    constraint_type="threshold",
                    target_entity="Bank Alpha",
                    target_property="cet1_ratio",
                    operator=">=",
                    value="9.88%",
                    severity="hard",
                    evidence_excerpt="CET1 must be at least 9.88%",
                )
            ],
        )
        assert store.get_cached_constraint_evaluations(ontology_revision=4) is None

        chk = ConstraintCheckResult(
            constraint_id="cons-cet1",
            constraint_name="Minimum CET1 Ratio",
            constraint_type="threshold",
            severity="hard",
            target_entity="Bank Alpha",
            matched_entity="Bank Alpha",
            target_property="cet1_ratio",
            matched_property="普通股權一級比率",
            operator=">=",
            expected_value="9.88%",
            actual_value="17.0%",
            status=EvaluationStatus.PASS.value,
            margin=7.12,
            margin_display="+7.12%",
            headroom_pct=72.06,
            explanation="Safety headroom +7.12%",
            evidence_excerpt="CET1 must be at least 9.88%",
        )
        store.save_constraint_evaluations(4, [("doc-reg", chk)])

        cached = store.get_cached_constraint_evaluations(4)
        assert cached is not None
        assert "cons-cet1" in cached
        assert cached["cons-cet1"].status == "pass"
        assert cached["cons-cet1"].margin == pytest.approx(7.12)
        assert cached["cons-cet1"].matched_property == "普通股權一級比率"
        assert cached["cons-cet1"].expected_value == "9.88%"

        # Revision bump invalidates cache
        assert store.get_cached_constraint_evaluations(5) is None

        # Deleting document cascades constraint -> constraint_evaluations
        db.delete_document("doc-reg")
        assert store.raw_count("constraint_evaluations") == 0
    finally:
        db.close()


def test_manual_entity_properties_rematerialize_deferral_and_sqlite_index_plan(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "manual_and_plan.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        manual_ent = store.upsert_entity(
            EntityInstance(
                id="ent-manual",
                name="CustomCounterparty",
                entity_type="Organization",
                properties={"owner_team": "treasury"},
                source_doc_ids=[],
            )
        )
        # Deferred rematerialize=False keeps properties_json untouched until explicitly called
        store.record_property_facts(
            [
                PropertyFact(
                    id="fm-1",
                    entity_id=manual_ent.id,
                    property_key="exposure_limit",
                    value="500M USD",
                    source_doc_id="manual",
                )
            ],
            rematerialize=False,
        )
        before = store.get_entity(manual_ent.id)
        assert before is not None
        assert "exposure_limit" not in before.properties

        props = store.rematerialize_entity_properties(manual_ent.id)
        assert props == {"owner_team": "treasury", "exposure_limit": "500M USD"}

        # Verify SQLite uses covering/composite index for numeric fact pushdown
        plan_rows = db.conn.execute(
            "EXPLAIN QUERY PLAN SELECT DISTINCT entity_id "
            "FROM entity_property_facts WHERE canonical_metric = 'cet1' AND num_value >= 12.0"
        ).fetchall()
        plan_text = " ".join(str(r["detail"]) for r in plan_rows)
        assert "idx_entity_facts_metric_num" in plan_text
    finally:
        db.close()
