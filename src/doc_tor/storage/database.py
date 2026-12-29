"""SQLite database management for documents, chunks, FTS5, vectors, and ontology graph."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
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

CREATE TABLE IF NOT EXISTS entities (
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

CREATE TABLE IF NOT EXISTS entity_links (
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
    source_doc_id TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (source_entity_id) REFERENCES entities(id) ON DELETE CASCADE,
    FOREIGN KEY (target_entity_id) REFERENCES entities(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_links_source ON entity_links(source_entity_id);
CREATE INDEX IF NOT EXISTS idx_links_target ON entity_links(target_entity_id);
CREATE INDEX IF NOT EXISTS idx_links_source_doc ON entity_links(source_doc_id);

CREATE TABLE IF NOT EXISTS entity_property_facts (
    id TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL,
    property_key TEXT NOT NULL,
    normalized_key TEXT NOT NULL,
    canonical_metric TEXT NOT NULL DEFAULT '',
    raw_value_json TEXT NOT NULL,
    text_value TEXT NOT NULL DEFAULT '',
    num_value REAL,
    unit TEXT NOT NULL DEFAULT '',
    effective_period TEXT NOT NULL DEFAULT '',
    as_of TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.85,
    source_doc_id TEXT NOT NULL DEFAULT '',
    source_chunk_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_entity_facts_entity_key
    ON entity_property_facts(entity_id, normalized_key);
CREATE INDEX IF NOT EXISTS idx_entity_facts_key_num
    ON entity_property_facts(normalized_key, num_value);
CREATE INDEX IF NOT EXISTS idx_entity_facts_metric_num
    ON entity_property_facts(canonical_metric, num_value);
CREATE INDEX IF NOT EXISTS idx_entity_facts_source_doc
    ON entity_property_facts(source_doc_id);
CREATE INDEX IF NOT EXISTS idx_entity_facts_period
    ON entity_property_facts(effective_period);

CREATE VIRTUAL TABLE IF NOT EXISTS entities_fts USING fts5(
    entity_id UNINDEXED,
    name,
    entity_type,
    aliases,
    summary,
    properties_text,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS entity_vectors (
    entity_id TEXT PRIMARY KEY,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ontology_rules (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    name TEXT NOT NULL,
    rule_type TEXT NOT NULL DEFAULT 'business_rule',
    modality TEXT NOT NULL DEFAULT 'must',
    status TEXT NOT NULL DEFAULT 'active',
    condition TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL DEFAULT '',
    subject_entities_json TEXT NOT NULL DEFAULT '[]',
    evidence_chunk_id TEXT,
    evidence_excerpt TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.8,
    created_at TEXT NOT NULL,
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_ontology_rules_doc
    ON ontology_rules(document_id, created_at ASC);

CREATE TABLE IF NOT EXISTS ontology_constraints (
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

CREATE INDEX IF NOT EXISTS idx_ontology_constraints_doc
    ON ontology_constraints(document_id, created_at ASC);

CREATE TABLE IF NOT EXISTS constraint_evaluations (
    constraint_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    ontology_revision INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    actual_value TEXT NOT NULL DEFAULT '',
    margin REAL,
    margin_display TEXT NOT NULL DEFAULT '',
    headroom_pct REAL,
    matched_entity TEXT NOT NULL DEFAULT '',
    matched_property TEXT NOT NULL DEFAULT '',
    explanation TEXT NOT NULL DEFAULT '',
    evaluated_at TEXT NOT NULL,
    FOREIGN KEY (constraint_id) REFERENCES ontology_constraints(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_constraint_evals_rev
    ON constraint_evaluations(ontology_revision);

CREATE TABLE IF NOT EXISTS ontology_domains (
    api_name TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    keywords_json TEXT NOT NULL DEFAULT '[]',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    object_types_json TEXT NOT NULL DEFAULT '[]',
    link_types_json TEXT NOT NULL DEFAULT '[]',
    locked INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_domains (
    document_id TEXT NOT NULL,
    domain_api_name TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.8,
    assigned_by TEXT NOT NULL DEFAULT 'auto_heuristic',
    locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (document_id, domain_api_name),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
    FOREIGN KEY (domain_api_name)
        REFERENCES ontology_domains(api_name) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_document_domains_domain
    ON document_domains(domain_api_name, document_id);

CREATE TABLE IF NOT EXISTS ontology_link_types (
    api_name TEXT PRIMARY KEY,
    display_name TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    source_object_types_json TEXT NOT NULL DEFAULT '[]',
    target_object_types_json TEXT NOT NULL DEFAULT '[]',
    cardinality TEXT NOT NULL DEFAULT 'MANY_TO_MANY',
    allowed_statuses_json TEXT NOT NULL DEFAULT '["active"]',
    domain_api_names_json TEXT NOT NULL DEFAULT '[]',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    locked INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ontology_evolution_events (
    id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL DEFAULT 1,
    trigger TEXT NOT NULL DEFAULT 'ingest',
    document_id TEXT,
    document_title TEXT NOT NULL DEFAULT '',
    domain_api_name TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    target_api_name TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    diff_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ontology_evolution_created
    ON ontology_evolution_events(schema_version DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ontology_evolution_domain
    ON ontology_evolution_events(domain_api_name, created_at DESC);

CREATE TABLE IF NOT EXISTS kb_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_conv_messages_conv_created
    ON conversation_messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS processing_runs (
    id TEXT PRIMARY KEY,
    document_id TEXT,
    source_label TEXT NOT NULL,
    trigger TEXT NOT NULL DEFAULT 'ingest',
    status TEXT NOT NULL DEFAULT 'running',
    summary_json TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_processing_runs_doc
    ON processing_runs(document_id, started_at DESC);

CREATE TABLE IF NOT EXISTS processing_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    document_id TEXT,
    stage TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES processing_runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_processing_logs_run
    ON processing_logs(run_id, id ASC);
CREATE INDEX IF NOT EXISTS idx_processing_logs_doc
    ON processing_logs(document_id, id ASC);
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


SCHEMA_VERSION = 8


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
        self.conn.execute("PRAGMA user_version = 2;")

    def _migrate_to_v3(self) -> None:
        """Migrate v0/v1/v2 databases to schema v3 (adds conversations tables)."""
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversation_messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                citations_json TEXT NOT NULL DEFAULT '[]',
                meta_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_conv_messages_conv_created
                ON conversation_messages(conversation_id, created_at)
            """
        )
        self.conn.execute("PRAGMA user_version = 3;")

    def _migrate_to_v4(self) -> None:
        """Migrate databases below v4 to add processing_runs and processing_logs tables."""
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processing_runs (
                id TEXT PRIMARY KEY,
                document_id TEXT,
                source_label TEXT NOT NULL,
                trigger TEXT NOT NULL DEFAULT 'ingest',
                status TEXT NOT NULL DEFAULT 'running',
                summary_json TEXT NOT NULL DEFAULT '{}',
                started_at TEXT NOT NULL,
                finished_at TEXT
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_processing_runs_doc
                ON processing_runs(document_id, started_at DESC)
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processing_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                document_id TEXT,
                stage TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'info',
                message TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES processing_runs(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_processing_logs_run
                ON processing_logs(run_id, id ASC)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_processing_logs_doc
                ON processing_logs(document_id, id ASC)
            """
        )
        self.conn.execute("PRAGMA user_version = 4;")

    def _migrate_to_v5(self) -> None:
        """Migrate databases below v5 to add canonical_key and scope on entities."""
        cols = {str(r["name"]) for r in self.conn.execute("PRAGMA table_info(entities)").fetchall()}
        if "canonical_key" not in cols:
            self.conn.execute(
                "ALTER TABLE entities ADD COLUMN canonical_key TEXT NOT NULL DEFAULT ''"
            )
        if "scope" not in cols:
            self.conn.execute(
                "ALTER TABLE entities ADD COLUMN scope TEXT NOT NULL DEFAULT 'global'"
            )
        self.conn.execute(
            "UPDATE entities SET canonical_key = normalized_name WHERE canonical_key = ''"
        )
        self.conn.execute("DROP INDEX IF EXISTS idx_entities_norm_type")
        self.conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_canonical_type
                ON entities(canonical_key, entity_type)
            """
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_entities_norm_name ON entities(normalized_name)"
        )
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_entities_scope ON entities(scope)")
        self.conn.execute("PRAGMA user_version = 5;")

    def _migrate_to_v6(self) -> None:
        """Migrate databases below v6 to store link states, rules, and constraints."""
        link_cols = {
            str(r["name"]) for r in self.conn.execute("PRAGMA table_info(entity_links)").fetchall()
        }
        if "status" not in link_cols:
            self.conn.execute(
                "ALTER TABLE entity_links ADD COLUMN status TEXT NOT NULL DEFAULT 'active'"
            )
        if "condition" not in link_cols:
            self.conn.execute(
                "ALTER TABLE entity_links ADD COLUMN condition TEXT NOT NULL DEFAULT ''"
            )
        if "evidence_excerpt" not in link_cols:
            self.conn.execute(
                "ALTER TABLE entity_links ADD COLUMN evidence_excerpt TEXT NOT NULL DEFAULT ''"
            )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_rules (
                id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                name TEXT NOT NULL,
                rule_type TEXT NOT NULL DEFAULT 'business_rule',
                modality TEXT NOT NULL DEFAULT 'must',
                status TEXT NOT NULL DEFAULT 'active',
                condition TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL DEFAULT '',
                subject_entities_json TEXT NOT NULL DEFAULT '[]',
                evidence_chunk_id TEXT,
                evidence_excerpt TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0.8,
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ontology_rules_doc
                ON ontology_rules(document_id, created_at ASC)
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_constraints (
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
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ontology_constraints_doc
                ON ontology_constraints(document_id, created_at ASC)
            """
        )
        self.conn.execute("PRAGMA user_version = 6;")

    def _migrate_to_v7(self) -> None:
        """Migrate databases below v7 to add dynamic BusinessDomains, LinkTypes, and Evolution."""
        type_cols = {
            str(r["name"])
            for r in self.conn.execute("PRAGMA table_info(ontology_types)").fetchall()
        }
        alter_statements = [
            ("api_name", "ALTER TABLE ontology_types ADD COLUMN api_name TEXT NOT NULL DEFAULT ''"),
            (
                "display_name",
                "ALTER TABLE ontology_types ADD COLUMN display_name TEXT NOT NULL DEFAULT ''",
            ),
            (
                "primary_key",
                "ALTER TABLE ontology_types ADD COLUMN primary_key TEXT NOT NULL DEFAULT 'id'",
            ),
            (
                "title_property",
                "ALTER TABLE ontology_types ADD COLUMN title_property TEXT NOT NULL DEFAULT 'name'",
            ),
            (
                "domain_api_names_json",
                "ALTER TABLE ontology_types "
                "ADD COLUMN domain_api_names_json TEXT NOT NULL DEFAULT '[]'",
            ),
            (
                "source_doc_ids_json",
                "ALTER TABLE ontology_types "
                "ADD COLUMN source_doc_ids_json TEXT NOT NULL DEFAULT '[]'",
            ),
            (
                "status",
                "ALTER TABLE ontology_types ADD COLUMN status TEXT NOT NULL DEFAULT 'active'",
            ),
            ("locked", "ALTER TABLE ontology_types ADD COLUMN locked INTEGER NOT NULL DEFAULT 0"),
            ("version", "ALTER TABLE ontology_types ADD COLUMN version INTEGER NOT NULL DEFAULT 1"),
            (
                "updated_at",
                "ALTER TABLE ontology_types ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''",
            ),
        ]
        for col_name, stmt in alter_statements:
            if col_name not in type_cols:
                self.conn.execute(stmt)
        self.conn.execute(
            "UPDATE ontology_types SET api_name = name WHERE api_name = ''"
        )
        self.conn.execute(
            "UPDATE ontology_types SET display_name = name WHERE display_name = ''"
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_domains (
                api_name TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                keywords_json TEXT NOT NULL DEFAULT '[]',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                object_types_json TEXT NOT NULL DEFAULT '[]',
                link_types_json TEXT NOT NULL DEFAULT '[]',
                locked INTEGER NOT NULL DEFAULT 0,
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS document_domains (
                document_id TEXT NOT NULL,
                domain_api_name TEXT NOT NULL,
                confidence REAL NOT NULL DEFAULT 0.8,
                assigned_by TEXT NOT NULL DEFAULT 'auto_heuristic',
                locked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (document_id, domain_api_name),
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
                FOREIGN KEY (domain_api_name)
                    REFERENCES ontology_domains(api_name) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_document_domains_domain
                ON document_domains(domain_api_name, document_id)
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_link_types (
                api_name TEXT PRIMARY KEY,
                display_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                source_object_types_json TEXT NOT NULL DEFAULT '[]',
                target_object_types_json TEXT NOT NULL DEFAULT '[]',
                cardinality TEXT NOT NULL DEFAULT 'MANY_TO_MANY',
                allowed_statuses_json TEXT NOT NULL DEFAULT '["active"]',
                domain_api_names_json TEXT NOT NULL DEFAULT '[]',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                locked INTEGER NOT NULL DEFAULT 0,
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_evolution_events (
                id TEXT PRIMARY KEY,
                schema_version INTEGER NOT NULL DEFAULT 1,
                trigger TEXT NOT NULL DEFAULT 'ingest',
                document_id TEXT,
                document_title TEXT NOT NULL DEFAULT '',
                domain_api_name TEXT NOT NULL DEFAULT '',
                event_type TEXT NOT NULL,
                target_api_name TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                diff_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ontology_evolution_created
                ON ontology_evolution_events(schema_version DESC, created_at DESC)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ontology_evolution_domain
                ON ontology_evolution_events(domain_api_name, created_at DESC)
            """
        )
        self.conn.execute("PRAGMA user_version = 7;")

    def _migrate_to_v8(self) -> None:
        """Migrate databases below v8 to add property fact ledger, entity FTS5/vectors & evals."""
        link_cols = {
            str(r["name"]) for r in self.conn.execute("PRAGMA table_info(entity_links)").fetchall()
        }
        if "source_doc_id" not in link_cols:
            self.conn.execute(
                "ALTER TABLE entity_links ADD COLUMN source_doc_id TEXT NOT NULL DEFAULT ''"
            )
        self.conn.execute(
            """
            UPDATE entity_links
            SET source_doc_id = substr(
                evidence_chunk_id, 1, instr(evidence_chunk_id, ':chunk:') - 1
            )
            WHERE source_doc_id = ''
              AND evidence_chunk_id IS NOT NULL
              AND evidence_chunk_id LIKE '%:chunk:%'
              AND instr(evidence_chunk_id, ':chunk:') > 1
            """
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_links_source_doc ON entity_links(source_doc_id)"
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entity_property_facts (
                id TEXT PRIMARY KEY,
                entity_id TEXT NOT NULL,
                property_key TEXT NOT NULL,
                normalized_key TEXT NOT NULL,
                canonical_metric TEXT NOT NULL DEFAULT '',
                raw_value_json TEXT NOT NULL,
                text_value TEXT NOT NULL DEFAULT '',
                num_value REAL,
                unit TEXT NOT NULL DEFAULT '',
                effective_period TEXT NOT NULL DEFAULT '',
                as_of TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0.85,
                source_doc_id TEXT NOT NULL DEFAULT '',
                source_chunk_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_entity_facts_entity_key
                ON entity_property_facts(entity_id, normalized_key)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_entity_facts_key_num
                ON entity_property_facts(normalized_key, num_value)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_entity_facts_metric_num
                ON entity_property_facts(canonical_metric, num_value)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_entity_facts_source_doc
                ON entity_property_facts(source_doc_id)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_entity_facts_period
                ON entity_property_facts(effective_period)
            """
        )

        self.conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS entities_fts USING fts5(
                entity_id UNINDEXED,
                name,
                entity_type,
                aliases,
                summary,
                properties_text,
                tokenize='unicode61'
            )
            """
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entity_vectors (
                entity_id TEXT PRIMARY KEY,
                dim INTEGER NOT NULL,
                vector BLOB NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE
            )
            """
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS constraint_evaluations (
                constraint_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                ontology_revision INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                actual_value TEXT NOT NULL DEFAULT '',
                margin REAL,
                margin_display TEXT NOT NULL DEFAULT '',
                headroom_pct REAL,
                matched_entity TEXT NOT NULL DEFAULT '',
                matched_property TEXT NOT NULL DEFAULT '',
                explanation TEXT NOT NULL DEFAULT '',
                evaluated_at TEXT NOT NULL,
                FOREIGN KEY (constraint_id) REFERENCES ontology_constraints(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_constraint_evals_rev
                ON constraint_evaluations(ontology_revision)
            """
        )
        self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

    def initialize(self) -> None:
        """Create schema tables and apply pending migrations idempotently."""
        with self._lock:
            current_version = self.schema_version()
            existing_link_cols = {
                str(r["name"])
                for r in self.conn.execute("PRAGMA table_info(entity_links)").fetchall()
            }
            if existing_link_cols and "source_doc_id" not in existing_link_cols:
                self.conn.execute(
                    "ALTER TABLE entity_links ADD COLUMN source_doc_id TEXT NOT NULL DEFAULT ''"
                )
            self.conn.executescript(_SCHEMA_SQL)
            with self.conn:
                if current_version < 2:
                    self._migrate_to_v2()
                if current_version < 3:
                    self._migrate_to_v3()
                if current_version < 4:
                    self._migrate_to_v4()
                if current_version < 5:
                    self._migrate_to_v5()
                if current_version < 6:
                    self._migrate_to_v6()
                if current_version < 7:
                    self._migrate_to_v7()
                elif current_version == 7:
                    # Self-heal if a mid-reload startup bumped user_version before v7 DDL applied
                    type_cols = {
                        str(r["name"])
                        for r in self.conn.execute("PRAGMA table_info(ontology_types)").fetchall()
                    }
                    if "api_name" not in type_cols:
                        self._migrate_to_v7()
                if current_version < 8:
                    self._migrate_to_v8()
                elif current_version == 8:
                    tables = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type IN ('table', 'virtual')"
                        ).fetchall()
                    }
                    link_cols = {
                        str(r["name"])
                        for r in self.conn.execute("PRAGMA table_info(entity_links)").fetchall()
                    }
                    if "entity_property_facts" not in tables or "source_doc_id" not in link_cols:
                        self._migrate_to_v8()
                elif current_version < SCHEMA_VERSION:
                    self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

    def backup_to(self, dest_path: Path) -> Path:
        """Create a consistent WAL-safe single-file backup of this SQLite database."""
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dst = sqlite3.connect(str(dest))
            try:
                self.conn.backup(dst)
            finally:
                dst.close()
        return dest

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # -- Metadata --

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self.conn.execute("SELECT value FROM kb_meta WHERE key = ?", (key,)).fetchone()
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
            row = self.conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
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
            rows = self.conn.execute("SELECT * FROM documents ORDER BY updated_at DESC").fetchall()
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

    # -- Document Metadata Update --

    def update_document_metadata(
        self,
        doc_id: str,
        *,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Document | None:
        """Update document title and/or metadata JSON in place."""
        now = datetime.now(UTC).isoformat()
        with self._lock, self.conn:
            row = self.conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if row is None:
                return None
            new_title = title if title is not None else str(row["title"])
            new_meta_json = (
                json.dumps(metadata, ensure_ascii=False)
                if metadata is not None
                else str(row["metadata_json"])
            )
            self.conn.execute(
                """
                UPDATE documents
                SET title = ?, metadata_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_title, new_meta_json, now, doc_id),
            )
            updated = self.conn.execute(
                "SELECT * FROM documents WHERE id = ?", (doc_id,)
            ).fetchone()
        return _row_to_document(updated) if updated else None

    # -- Conversations --

    def create_conversation(self, title: str = "New Chat") -> dict[str, Any]:
        conv_id = str(uuid.uuid4())
        cleaned_title = title.strip() or "New Chat"
        now = datetime.now(UTC).isoformat()
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO conversations (id, title, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (conv_id, cleaned_title, now, now),
            )
        return {
            "id": conv_id,
            "title": cleaned_title,
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
        }

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT c.id, c.title, c.created_at, c.updated_at,
                       (SELECT COUNT(*) FROM conversation_messages m
                        WHERE m.conversation_id = c.id) AS message_count
                FROM conversations c
                ORDER BY c.updated_at DESC, c.rowid DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "id": str(r["id"]),
                "title": str(r["title"]),
                "created_at": str(r["created_at"]),
                "updated_at": str(r["updated_at"]),
                "message_count": int(r["message_count"]),
            }
            for r in rows
        ]

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self._lock:
            conv = self.conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if conv is None:
                return None
            msg_rows = self.conn.execute(
                """
                SELECT * FROM conversation_messages
                WHERE conversation_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (conversation_id,),
            ).fetchall()
        messages = [
            {
                "id": str(m["id"]),
                "conversation_id": str(m["conversation_id"]),
                "role": str(m["role"]),
                "content": str(m["content"]),
                "citations": json.loads(m["citations_json"]),
                "meta": json.loads(m["meta_json"]),
                "created_at": str(m["created_at"]),
            }
            for m in msg_rows
        ]
        return {
            "id": str(conv["id"]),
            "title": str(conv["title"]),
            "created_at": str(conv["created_at"]),
            "updated_at": str(conv["updated_at"]),
            "message_count": len(messages),
            "messages": messages,
        }

    def rename_conversation(self, conversation_id: str, title: str) -> dict[str, Any] | None:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValueError("Conversation title must not be empty.")
        now = datetime.now(UTC).isoformat()
        with self._lock, self.conn:
            cur = self.conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (cleaned_title, now, conversation_id),
            )
            if cur.rowcount == 0:
                return None
            row = self.conn.execute(
                """
                SELECT c.id, c.title, c.created_at, c.updated_at,
                       (SELECT COUNT(*) FROM conversation_messages m
                        WHERE m.conversation_id = c.id) AS message_count
                FROM conversations c
                WHERE c.id = ?
                """,
                (conversation_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "id": str(row["id"]),
            "title": str(row["title"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "message_count": int(row["message_count"]),
        }

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock, self.conn:
            cur = self.conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        return cur.rowcount > 0

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        citations: list[dict[str, Any]] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        msg_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        citations_list = list(citations) if citations is not None else []
        meta_dict = dict(meta) if meta is not None else {}
        with self._lock, self.conn:
            exists = self.conn.execute(
                "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(f"Conversation not found: {conversation_id}")
            self.conn.execute(
                """
                INSERT INTO conversation_messages (
                    id, conversation_id, role, content, citations_json, meta_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    conversation_id,
                    role,
                    content,
                    json.dumps(citations_list, ensure_ascii=False),
                    json.dumps(meta_dict, ensure_ascii=False),
                    now,
                ),
            )
            self.conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        return {
            "id": msg_id,
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "citations": citations_list,
            "meta": meta_dict,
            "created_at": now,
        }

    # -- Processing Runs & Logs --

    @staticmethod
    def _row_to_processing_run(row: sqlite3.Row, log_count: int | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": str(row["id"]),
            "document_id": row["document_id"],
            "source_label": str(row["source_label"]),
            "trigger": str(row["trigger"]),
            "status": str(row["status"]),
            "summary": json.loads(row["summary_json"]),
            "started_at": str(row["started_at"]),
            "finished_at": row["finished_at"],
        }
        if log_count is not None:
            result["log_count"] = int(log_count)
        return result

    @staticmethod
    def _row_to_processing_log(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "run_id": str(row["run_id"]),
            "document_id": row["document_id"],
            "stage": str(row["stage"]),
            "level": str(row["level"]),
            "message": str(row["message"]),
            "details": json.loads(row["details_json"]),
            "created_at": str(row["created_at"]),
        }

    def create_processing_run(
        self,
        *,
        source_label: str,
        trigger: str = "ingest",
        document_id: str | None = None,
    ) -> dict[str, Any]:
        run_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO processing_runs (
                    id, document_id, source_label, trigger, status,
                    summary_json, started_at, finished_at
                ) VALUES (?, ?, ?, ?, 'running', '{}', ?, NULL)
                """,
                (run_id, document_id, source_label, trigger, now),
            )
        return {
            "id": run_id,
            "document_id": document_id,
            "source_label": source_label,
            "trigger": trigger,
            "status": "running",
            "summary": {},
            "started_at": now,
            "finished_at": None,
        }

    def bind_processing_run_document(self, run_id: str, document_id: str) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "UPDATE processing_runs SET document_id = ? WHERE id = ?",
                (document_id, run_id),
            )
            self.conn.execute(
                "UPDATE processing_logs SET document_id = ? WHERE run_id = ?",
                (document_id, run_id),
            )

    def append_processing_log(
        self,
        *,
        run_id: str,
        stage: str,
        level: str = "info",
        message: str,
        details: dict[str, Any] | None = None,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()
        payload = dict(details) if details is not None else {}
        with self._lock, self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO processing_logs (
                    run_id, document_id, stage, level, message, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    document_id,
                    stage,
                    level,
                    message,
                    json.dumps(payload, ensure_ascii=False, default=str),
                    now,
                ),
            )
            entry_id = int(cur.lastrowid or 0)
        return {
            "id": entry_id,
            "run_id": run_id,
            "document_id": document_id,
            "stage": stage,
            "level": level,
            "message": message,
            "details": payload,
            "created_at": now,
        }

    def finish_processing_run(
        self,
        run_id: str,
        *,
        status: str,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC).isoformat()
        summary_dict = dict(summary) if summary is not None else {}
        with self._lock, self.conn:
            self.conn.execute(
                """
                UPDATE processing_runs
                SET status = ?, summary_json = ?, finished_at = ?
                WHERE id = ?
                """,
                (status, json.dumps(summary_dict, ensure_ascii=False, default=str), now, run_id),
            )
            row = self.conn.execute(
                "SELECT * FROM processing_runs WHERE id = ?", (run_id,)
            ).fetchone()
        return self._row_to_processing_run(row) if row else None

    def list_processing_runs(
        self,
        *,
        document_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if document_id is not None:
            clauses.append("r.document_id = ?")
            params.append(document_id)
        if status is not None and status.strip():
            clauses.append("r.status = ?")
            params.append(status.strip())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT r.*, COUNT(l.id) AS log_count
                FROM processing_runs r
                LEFT JOIN processing_logs l ON l.run_id = r.id
                {where_sql}
                GROUP BY r.id
                ORDER BY r.started_at DESC, r.rowid DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [self._row_to_processing_run(row, log_count=row["log_count"]) for row in rows]

    def get_processing_run(
        self,
        run_id: str,
        *,
        stage: str | None = None,
        level: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            run_row = self.conn.execute(
                "SELECT * FROM processing_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                return None
            clauses = ["run_id = ?"]
            params: list[Any] = [run_id]
            if stage and stage.strip():
                clauses.append("stage = ?")
                params.append(stage.strip())
            if level and level.strip():
                clauses.append("level = ?")
                params.append(level.strip().lower())
            log_rows = self.conn.execute(
                f"""
                SELECT * FROM processing_logs
                WHERE {" AND ".join(clauses)}
                ORDER BY id ASC
                """,
                tuple(params),
            ).fetchall()
        detail = self._row_to_processing_run(run_row, log_count=len(log_rows))
        detail["logs"] = [self._row_to_processing_log(r) for r in log_rows]
        return detail

    def list_document_processing_runs(
        self,
        document_id: str,
        *,
        stage: str | None = None,
        level: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        summaries = self.list_processing_runs(document_id=document_id, limit=limit)
        details: list[dict[str, Any]] = []
        for summary in summaries:
            detail = self.get_processing_run(summary["id"], stage=stage, level=level)
            if detail is not None:
                details.append(detail)
        return details
