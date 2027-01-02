"""SQLite database management for documents, chunks, FTS5, vectors, and ontology graph."""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
import uuid
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat
from doc_tor.models.drive import (
    DriveSyncCounts,
    DriveSyncItem,
    DriveSyncJob,
    DriveWatchConfig,
    LinkMLArtifactRef,
)
from doc_tor.models.ontology import (
    DomainLink,
    OntologyActionType,
    OntologyFunction,
    OntologyInterface,
    OntologyValueType,
    PropertySpec,
    ValueTypeOption,
)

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

CREATE INDEX IF NOT EXISTS idx_documents_content_hash ON documents(content_hash);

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
    implements_json TEXT NOT NULL DEFAULT '[]',
    parent_type TEXT,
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

CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_canonical_type
    ON entities(canonical_key, entity_type);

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
    parent_api_name TEXT NOT NULL DEFAULT '',
    hierarchy_path TEXT NOT NULL DEFAULT '',
    path_api_names_json TEXT NOT NULL DEFAULT '[]',
    level INTEGER NOT NULL DEFAULT 0,
    keywords_json TEXT NOT NULL DEFAULT '[]',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    object_types_json TEXT NOT NULL DEFAULT '[]',
    link_types_json TEXT NOT NULL DEFAULT '[]',
    locked INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ontology_domains_parent
    ON ontology_domains(parent_api_name);

CREATE TABLE IF NOT EXISTS ontology_domain_links (
    id TEXT PRIMARY KEY,
    source_domain_api_name TEXT NOT NULL,
    relation_type TEXT NOT NULL DEFAULT 'SUB_DOMAIN_OF',
    target_domain_api_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source_domain_api_name, relation_type, target_domain_api_name),
    FOREIGN KEY (source_domain_api_name)
        REFERENCES ontology_domains(api_name) ON DELETE CASCADE,
    FOREIGN KEY (target_domain_api_name)
        REFERENCES ontology_domains(api_name) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_domain_links_source
    ON ontology_domain_links(source_domain_api_name, relation_type);
CREATE INDEX IF NOT EXISTS idx_domain_links_target
    ON ontology_domain_links(target_domain_api_name, relation_type);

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

CREATE TABLE IF NOT EXISTS drive_watch_configs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    folder_ref TEXT NOT NULL,
    resolved_folder_id TEXT NOT NULL DEFAULT '',
    folder_url TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT 'auto',
    include_subfolders INTEGER NOT NULL DEFAULT 1,
    allowed_extensions_json TEXT NOT NULL DEFAULT '[]',
    default_domain TEXT NOT NULL DEFAULT '',
    default_tags_json TEXT NOT NULL DEFAULT '[]',
    auto_process_mode TEXT NOT NULL DEFAULT 'manual_confirm',
    poll_interval_seconds INTEGER NOT NULL DEFAULT 300,
    compile_wiki INTEGER NOT NULL DEFAULT 1,
    retract_on_remote_delete INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_scanned_at TEXT,
    last_synced_at TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS drive_sync_items (
    id TEXT PRIMARY KEY,
    watch_id TEXT NOT NULL,
    remote_file_id TEXT NOT NULL,
    name TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT '',
    detected_format TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    remote_checksum TEXT NOT NULL DEFAULT '',
    remote_modified_at TEXT NOT NULL DEFAULT '',
    remote_version TEXT NOT NULL DEFAULT '',
    web_view_link TEXT NOT NULL DEFAULT '',
    is_google_workspace_doc INTEGER NOT NULL DEFAULT 0,
    export_mime_type TEXT NOT NULL DEFAULT '',
    export_extension TEXT NOT NULL DEFAULT '',
    subfolder_tags_json TEXT NOT NULL DEFAULT '[]',
    sync_status TEXT NOT NULL DEFAULT 'pending_new',
    file_role TEXT NOT NULL DEFAULT 'source',
    linkml_artifact_detected INTEGER NOT NULL DEFAULT 0,
    linkml_artifact_files_json TEXT NOT NULL DEFAULT '[]',
    linkml_artifact_remote_ids_json TEXT NOT NULL DEFAULT '[]',
    linkml_completion_source TEXT,
    linkml_artifact_kind TEXT,
    current_stage TEXT NOT NULL DEFAULT '',
    document_id TEXT,
    last_run_id TEXT,
    last_processed_checksum TEXT NOT NULL DEFAULT '',
    last_processed_modified_at TEXT NOT NULL DEFAULT '',
    last_processed_at TEXT,
    extracted_summary_json TEXT NOT NULL DEFAULT '{}',
    last_error TEXT NOT NULL DEFAULT '',
    retry_count INTEGER NOT NULL DEFAULT 0,
    discovered_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(watch_id, remote_file_id),
    FOREIGN KEY (watch_id) REFERENCES drive_watch_configs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_drive_items_watch_status
    ON drive_sync_items(watch_id, sync_status);
CREATE INDEX IF NOT EXISTS idx_drive_items_status_updated
    ON drive_sync_items(sync_status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_drive_items_document_id
    ON drive_sync_items(document_id);
CREATE INDEX IF NOT EXISTS idx_drive_items_file_role
    ON drive_sync_items(watch_id, file_role, sync_status);

CREATE TABLE IF NOT EXISTS drive_sync_jobs (
    id TEXT PRIMARY KEY,
    watch_id TEXT,
    trigger TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'running',
    total_items INTEGER NOT NULL DEFAULT 0,
    completed_items INTEGER NOT NULL DEFAULT 0,
    failed_items INTEGER NOT NULL DEFAULT 0,
    skipped_items INTEGER NOT NULL DEFAULT 0,
    current_item_id TEXT NOT NULL DEFAULT '',
    current_item_name TEXT NOT NULL DEFAULT '',
    current_stage TEXT NOT NULL DEFAULT '',
    ontology_revision_before INTEGER NOT NULL DEFAULT 0,
    ontology_revision_after INTEGER NOT NULL DEFAULT 0,
    item_results_json TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_drive_jobs_started_at
    ON drive_sync_jobs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_drive_jobs_status
    ON drive_sync_jobs(status);

CREATE TABLE IF NOT EXISTS document_linkml_packages (
    document_id TEXT PRIMARY KEY,
    schema_yaml TEXT NOT NULL DEFAULT '',
    data_yaml TEXT NOT NULL DEFAULT '',
    schema_id TEXT NOT NULL DEFAULT '',
    schema_name TEXT NOT NULL DEFAULT '',
    import_mode TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ontology_interfaces (
    name TEXT PRIMARY KEY,
    id TEXT NOT NULL DEFAULT '',
    api_name TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    domain_api_names_json TEXT NOT NULL DEFAULT '[]',
    description TEXT NOT NULL DEFAULT '',
    properties_json TEXT NOT NULL DEFAULT '[]',
    allowed_relations_json TEXT NOT NULL DEFAULT '[]',
    extends_json TEXT NOT NULL DEFAULT '[]',
    source_document_ids_json TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ontology_interfaces_domain
    ON ontology_interfaces(domain);

CREATE TABLE IF NOT EXISTS ontology_value_types (
    name TEXT PRIMARY KEY,
    id TEXT NOT NULL DEFAULT '',
    api_name TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    domain_api_names_json TEXT NOT NULL DEFAULT '[]',
    description TEXT NOT NULL DEFAULT '',
    base_type TEXT NOT NULL DEFAULT 'string',
    permissible_values_json TEXT NOT NULL DEFAULT '[]',
    source_document_ids_json TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ontology_value_types_domain
    ON ontology_value_types(domain);

CREATE TABLE IF NOT EXISTS ontology_object_tables (
    object_type_name TEXT PRIMARY KEY,
    table_name TEXT NOT NULL UNIQUE,
    primary_key_column TEXT NOT NULL DEFAULT 'object_id',
    title_column TEXT NOT NULL DEFAULT 'title',
    columns_json TEXT NOT NULL DEFAULT '[]',
    schema_version INTEGER NOT NULL DEFAULT 1,
    row_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ontology_link_tables (
    link_type_api_name TEXT PRIMARY KEY,
    table_name TEXT NOT NULL UNIQUE,
    source_object_types_json TEXT NOT NULL DEFAULT '[]',
    target_object_types_json TEXT NOT NULL DEFAULT '[]',
    cardinality TEXT NOT NULL DEFAULT 'MANY_TO_MANY',
    schema_version INTEGER NOT NULL DEFAULT 1,
    row_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ontology_action_types (
    name TEXT PRIMARY KEY,
    api_name TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    target_object_types_json TEXT NOT NULL DEFAULT '[]',
    effect TEXT NOT NULL DEFAULT '',
    parameters_json TEXT NOT NULL DEFAULT '[]',
    domain_api_names_json TEXT NOT NULL DEFAULT '[]',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ontology_functions (
    name TEXT PRIMARY KEY,
    api_name TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    input_types_json TEXT NOT NULL DEFAULT '[]',
    output_type TEXT NOT NULL DEFAULT '',
    domain_api_names_json TEXT NOT NULL DEFAULT '[]',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_oauth_revoked_tokens (
    token_hash TEXT PRIMARY KEY,
    expires_at REAL NOT NULL,
    revoked_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_mcp_oauth_revoked_expires
    ON mcp_oauth_revoked_tokens(expires_at);

CREATE TABLE IF NOT EXISTS wiki_pages (
    slug TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_wiki_pages_category
    ON wiki_pages(category, slug);
"""


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _parse_optional_dt(value: str | None) -> datetime | None:
    if not value:
        return None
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


def _row_to_drive_watch(row: sqlite3.Row) -> DriveWatchConfig:
    return DriveWatchConfig(
        id=str(row["id"]),
        name=str(row["name"]),
        folder_ref=str(row["folder_ref"]),
        resolved_folder_id=str(row["resolved_folder_id"]),
        folder_url=str(row["folder_url"]),
        provider=str(row["provider"]),
        include_subfolders=bool(row["include_subfolders"]),
        allowed_extensions=list(json.loads(row["allowed_extensions_json"])),
        default_domain=str(row["default_domain"]),
        default_tags=list(json.loads(row["default_tags_json"])),
        auto_process_mode=str(row["auto_process_mode"]),
        poll_interval_seconds=int(row["poll_interval_seconds"]),
        compile_wiki=bool(row["compile_wiki"]),
        retract_on_remote_delete=bool(row["retract_on_remote_delete"]),
        enabled=bool(row["enabled"]),
        last_scanned_at=_parse_optional_dt(row["last_scanned_at"]),
        last_synced_at=_parse_optional_dt(row["last_synced_at"]),
        last_error=str(row["last_error"]),
        created_at=_parse_dt(str(row["created_at"])),
        updated_at=_parse_dt(str(row["updated_at"])),
    )


def _row_to_drive_sync_item(row: sqlite3.Row) -> DriveSyncItem:
    keys = row.keys()
    watch_name = str(row["watch_name"]) if "watch_name" in keys and row["watch_name"] else ""
    raw_summary = dict(json.loads(row["extracted_summary_json"]))
    raw_artifacts = raw_summary.pop("_linkml_artifacts", None)
    task_list_status = str(raw_summary.pop("_task_list_status", "") or "")
    raw_progress = raw_summary.pop("_task_list_progress", None)
    task_list_error = str(raw_summary.pop("_task_list_error", "") or "")
    raw_complete = raw_summary.pop("_is_processed_complete", None)

    linkml_artifacts: list[LinkMLArtifactRef] = []
    if isinstance(raw_artifacts, list):
        for entry in raw_artifacts:
            if isinstance(entry, dict):
                try:
                    linkml_artifacts.append(LinkMLArtifactRef.model_validate(entry))
                except Exception:
                    continue

    task_list_progress: float | None = None
    if isinstance(raw_progress, (int, float)) and not isinstance(raw_progress, bool):
        task_list_progress = float(raw_progress)

    sync_status_val = str(row["sync_status"])
    if raw_complete is not None:
        is_processed_complete = bool(raw_complete)
    else:
        is_processed_complete = sync_status_val == "linkml_completed" or (
            sync_status_val == "processed"
            and not bool(raw_summary.get("handed_off_to_agent"))
            and raw_summary.get("ontology_status") != "pending_agent"
        )

    return DriveSyncItem(
        id=str(row["id"]),
        watch_id=str(row["watch_id"]),
        watch_name=watch_name,
        remote_file_id=str(row["remote_file_id"]),
        name=str(row["name"]),
        rel_path=str(row["rel_path"]),
        mime_type=str(row["mime_type"]),
        detected_format=str(row["detected_format"]),
        size_bytes=int(row["size_bytes"]),
        remote_checksum=str(row["remote_checksum"]),
        remote_modified_at=str(row["remote_modified_at"]),
        remote_version=str(row["remote_version"]),
        web_view_link=str(row["web_view_link"]),
        is_google_workspace_doc=bool(row["is_google_workspace_doc"]),
        export_mime_type=str(row["export_mime_type"]),
        export_extension=str(row["export_extension"]),
        subfolder_tags=list(json.loads(row["subfolder_tags_json"])),
        sync_status=sync_status_val,
        file_role=str(row["file_role"]) if "file_role" in keys and row["file_role"] else "source",
        linkml_artifact_detected=(
            bool(row["linkml_artifact_detected"]) if "linkml_artifact_detected" in keys else False
        ),
        linkml_artifact_files=(
            list(json.loads(row["linkml_artifact_files_json"]))
            if "linkml_artifact_files_json" in keys and row["linkml_artifact_files_json"]
            else []
        ),
        linkml_artifact_remote_ids=(
            list(json.loads(row["linkml_artifact_remote_ids_json"]))
            if "linkml_artifact_remote_ids_json" in keys and row["linkml_artifact_remote_ids_json"]
            else []
        ),
        linkml_artifacts=linkml_artifacts,
        linkml_completion_source=(
            str(row["linkml_completion_source"])
            if "linkml_completion_source" in keys and row["linkml_completion_source"]
            else None
        ),
        linkml_artifact_kind=(
            str(row["linkml_artifact_kind"])
            if "linkml_artifact_kind" in keys and row["linkml_artifact_kind"]
            else None
        ),
        task_list_status=task_list_status,
        task_list_progress=task_list_progress,
        task_list_error=task_list_error,
        is_processed_complete=is_processed_complete,
        current_stage=str(row["current_stage"]),
        document_id=str(row["document_id"]) if row["document_id"] is not None else None,
        last_run_id=str(row["last_run_id"]) if row["last_run_id"] is not None else None,
        last_processed_checksum=str(row["last_processed_checksum"]),
        last_processed_modified_at=str(row["last_processed_modified_at"]),
        last_processed_at=_parse_optional_dt(row["last_processed_at"]),
        extracted_summary=raw_summary,
        last_error=str(row["last_error"]),
        retry_count=int(row["retry_count"]),
        discovered_at=_parse_dt(str(row["discovered_at"])),
        updated_at=_parse_dt(str(row["updated_at"])),
    )


def _row_to_drive_sync_job(row: sqlite3.Row) -> DriveSyncJob:
    return DriveSyncJob(
        id=str(row["id"]),
        watch_id=str(row["watch_id"]) if row["watch_id"] is not None else None,
        trigger=str(row["trigger"]),
        status=str(row["status"]),
        total_items=int(row["total_items"]),
        completed_items=int(row["completed_items"]),
        failed_items=int(row["failed_items"]),
        skipped_items=int(row["skipped_items"]),
        current_item_id=str(row["current_item_id"]),
        current_item_name=str(row["current_item_name"]),
        current_stage=str(row["current_stage"]),
        ontology_revision_before=int(row["ontology_revision_before"]),
        ontology_revision_after=int(row["ontology_revision_after"]),
        item_results=list(json.loads(row["item_results_json"])),
        error=str(row["error"]),
        started_at=_parse_dt(str(row["started_at"])),
        finished_at=_parse_optional_dt(row["finished_at"]),
    )


def _row_to_ontology_interface(row: sqlite3.Row) -> OntologyInterface:
    name = str(row["name"])
    props = [PropertySpec.model_validate(p) for p in json.loads(row["properties_json"])]
    domain_api_names = list(json.loads(row["domain_api_names_json"]))
    domain = str(row["domain"]) or (domain_api_names[0] if domain_api_names else "")
    return OntologyInterface(
        id=str(row["id"]) or name,
        name=name,
        api_name=str(row["api_name"]) or name,
        display_name=str(row["display_name"]) or name,
        domain=domain,
        domain_api_names=domain_api_names,
        description=str(row["description"]),
        properties=props,
        allowed_relations=list(json.loads(row["allowed_relations_json"])),
        extends=list(json.loads(row["extends_json"])),
        source_document_ids=list(json.loads(row["source_document_ids_json"])),
        version=int(row["version"]) if row["version"] else 1,
        created_at=_parse_dt(str(row["created_at"])),
        updated_at=_parse_dt(str(row["updated_at"])),
    )


def _row_to_ontology_value_type(row: sqlite3.Row) -> OntologyValueType:
    name = str(row["name"])
    raw_pv = json.loads(row["permissible_values_json"])
    permissible_values: list[ValueTypeOption] = []
    for item in raw_pv:
        if isinstance(item, dict):
            if "value" not in item and "text" in item:
                item = {**item, "value": item["text"]}
            permissible_values.append(ValueTypeOption.model_validate(item))
        elif isinstance(item, str) and item.strip():
            permissible_values.append(ValueTypeOption(value=item.strip()))
    domain_api_names = list(json.loads(row["domain_api_names_json"]))
    domain = str(row["domain"]) or (domain_api_names[0] if domain_api_names else "")
    return OntologyValueType(
        id=str(row["id"]) or name,
        name=name,
        api_name=str(row["api_name"]) or name,
        display_name=str(row["display_name"]) or name,
        domain=domain,
        domain_api_names=domain_api_names,
        description=str(row["description"]),
        base_type=str(row["base_type"]) or "string",
        permissible_values=permissible_values,
        source_document_ids=list(json.loads(row["source_document_ids_json"])),
        version=int(row["version"]) if row["version"] else 1,
        created_at=_parse_dt(str(row["created_at"])),
        updated_at=_parse_dt(str(row["updated_at"])),
    )


def _row_to_domain_link(row: sqlite3.Row) -> DomainLink:
    return DomainLink(
        id=str(row["id"]),
        source_domain_api_name=str(row["source_domain_api_name"]),
        relation_type=str(row["relation_type"] or "SUB_DOMAIN_OF"),
        target_domain_api_name=str(row["target_domain_api_name"]),
        description=str(row["description"] or ""),
        source_doc_ids=list(json.loads(row["source_doc_ids_json"] or "[]")),
        created_at=_parse_dt(str(row["created_at"])),
        updated_at=_parse_dt(str(row["updated_at"])),
    )


def _row_to_ontology_action_type(row: sqlite3.Row) -> OntologyActionType:
    name = str(row["name"])
    params = [
        PropertySpec.model_validate(p)
        for p in json.loads(row["parameters_json"] or "[]")
    ]
    return OntologyActionType(
        name=name,
        api_name=str(row["api_name"]) or name,
        display_name=str(row["display_name"]) or name,
        description=str(row["description"] or ""),
        target_object_types=list(json.loads(row["target_object_types_json"] or "[]")),
        effect=str(row["effect"] or ""),
        parameters=params,
        domain_api_names=list(json.loads(row["domain_api_names_json"] or "[]")),
        source_doc_ids=list(json.loads(row["source_doc_ids_json"] or "[]")),
        version=int(row["version"]) if row["version"] else 1,
        created_at=_parse_dt(str(row["created_at"])),
        updated_at=_parse_dt(str(row["updated_at"])),
    )


def _row_to_ontology_function(row: sqlite3.Row) -> OntologyFunction:
    name = str(row["name"])
    return OntologyFunction(
        name=name,
        api_name=str(row["api_name"]) or name,
        display_name=str(row["display_name"]) or name,
        description=str(row["description"] or ""),
        input_types=list(json.loads(row["input_types_json"] or "[]")),
        output_type=str(row["output_type"] or ""),
        domain_api_names=list(json.loads(row["domain_api_names_json"] or "[]")),
        source_doc_ids=list(json.loads(row["source_doc_ids_json"] or "[]")),
        version=int(row["version"]) if row["version"] else 1,
        created_at=_parse_dt(str(row["created_at"])),
        updated_at=_parse_dt(str(row["updated_at"])),
    )


SCHEMA_VERSION = 14
_SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"
_SNAPSHOT_IO_CHUNK_BYTES = 64 * 1024
DEFAULT_SNAPSHOT_MAX_DECOMPRESSED_BYTES = 512 * 1024 * 1024


class SnapshotRestoreCancelledError(RuntimeError):
    """快照恢复在超时取消后中止，拒绝覆盖在线数据库。"""


def normalize_and_validate_wiki_slug(slug: str) -> str:
    """规范化并严格校验 Wiki slug，防止路径穿越、盘符注入与 Zip Slip。"""
    if not isinstance(slug, str):
        raise ValueError(f"Invalid Wiki slug: {slug!r}")
    raw = slug.strip()
    if not raw:
        raise ValueError("Wiki slug must not be empty.")
    if (
        "\x00" in raw
        or "\\" in raw
        or raw.startswith("/")
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw)
    ):
        raise ValueError(f"Invalid Wiki slug: {slug!r}")
    cleaned = raw.removesuffix(".md")
    if not cleaned or cleaned.endswith("/"):
        raise ValueError(f"Invalid Wiki slug: {slug!r}")
    parts = cleaned.split("/")
    if any(part in {"", ".", ".."} or ":" in part for part in parts):
        raise ValueError(f"Invalid Wiki slug: {slug!r}")
    return "/".join(parts)


def _move_sqlite_with_sidecars(src_db: Path, dst_db: Path) -> list[str]:
    """原子移动 SQLite 主文件及其存在的 -wal/-shm 旁路文件，返回实际移动的后缀列表。"""
    moved: list[str] = []
    for suffix in ("", "-wal", "-shm"):
        src_part = Path(f"{src_db}{suffix}")
        dst_part = Path(f"{dst_db}{suffix}")
        if src_part.exists():
            os.replace(src_part, dst_part)
            moved.append(suffix)
    return moved


def _cleanup_sqlite_sidecars(path: Path) -> None:
    """删除 SQLite 数据库旁路 -wal/-shm 文件（若存在）。"""
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{path}{suffix}")
        with contextlib.suppress(OSError):
            sidecar.unlink(missing_ok=True)


def _normalize_sha256_digest(raw: str) -> str:
    cleaned = (raw or "").strip().lower()
    if cleaned.startswith("sha256:"):
        cleaned = cleaned[len("sha256:") :].strip()
    return cleaned


class Database:
    """Thread-safe local SQLite storage coordinator (WAL + foreign keys enabled)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = self._open_connection()

    def _open_connection(self) -> sqlite3.Connection:
        """打开本地 SQLite 连接并统一应用外键、WAL 与忙等待参数。"""
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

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
        self.conn.execute("PRAGMA user_version = 8;")

    def _migrate_to_v9(self) -> None:
        """Migrate databases below v9 to add Google Drive watch, sync item, and job tables."""
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS drive_watch_configs (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                folder_ref TEXT NOT NULL,
                resolved_folder_id TEXT NOT NULL DEFAULT '',
                folder_url TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'auto',
                include_subfolders INTEGER NOT NULL DEFAULT 1,
                allowed_extensions_json TEXT NOT NULL DEFAULT '[]',
                default_domain TEXT NOT NULL DEFAULT '',
                default_tags_json TEXT NOT NULL DEFAULT '[]',
                auto_process_mode TEXT NOT NULL DEFAULT 'manual_confirm',
                poll_interval_seconds INTEGER NOT NULL DEFAULT 300,
                compile_wiki INTEGER NOT NULL DEFAULT 1,
                retract_on_remote_delete INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_scanned_at TEXT,
                last_synced_at TEXT,
                last_error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS drive_sync_items (
                id TEXT PRIMARY KEY,
                watch_id TEXT NOT NULL,
                remote_file_id TEXT NOT NULL,
                name TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                mime_type TEXT NOT NULL DEFAULT '',
                detected_format TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                remote_checksum TEXT NOT NULL DEFAULT '',
                remote_modified_at TEXT NOT NULL DEFAULT '',
                remote_version TEXT NOT NULL DEFAULT '',
                web_view_link TEXT NOT NULL DEFAULT '',
                is_google_workspace_doc INTEGER NOT NULL DEFAULT 0,
                export_mime_type TEXT NOT NULL DEFAULT '',
                export_extension TEXT NOT NULL DEFAULT '',
                subfolder_tags_json TEXT NOT NULL DEFAULT '[]',
                sync_status TEXT NOT NULL DEFAULT 'pending_new',
                current_stage TEXT NOT NULL DEFAULT '',
                document_id TEXT,
                last_run_id TEXT,
                last_processed_checksum TEXT NOT NULL DEFAULT '',
                last_processed_modified_at TEXT NOT NULL DEFAULT '',
                last_processed_at TEXT,
                extracted_summary_json TEXT NOT NULL DEFAULT '{}',
                last_error TEXT NOT NULL DEFAULT '',
                retry_count INTEGER NOT NULL DEFAULT 0,
                discovered_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(watch_id, remote_file_id),
                FOREIGN KEY (watch_id) REFERENCES drive_watch_configs(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_drive_items_watch_status
                ON drive_sync_items(watch_id, sync_status)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_drive_items_status_updated
                ON drive_sync_items(sync_status, updated_at DESC)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_drive_items_document_id
                ON drive_sync_items(document_id)
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS drive_sync_jobs (
                id TEXT PRIMARY KEY,
                watch_id TEXT,
                trigger TEXT NOT NULL DEFAULT 'manual',
                status TEXT NOT NULL DEFAULT 'running',
                total_items INTEGER NOT NULL DEFAULT 0,
                completed_items INTEGER NOT NULL DEFAULT 0,
                failed_items INTEGER NOT NULL DEFAULT 0,
                skipped_items INTEGER NOT NULL DEFAULT 0,
                current_item_id TEXT NOT NULL DEFAULT '',
                current_item_name TEXT NOT NULL DEFAULT '',
                current_stage TEXT NOT NULL DEFAULT '',
                ontology_revision_before INTEGER NOT NULL DEFAULT 0,
                ontology_revision_after INTEGER NOT NULL DEFAULT 0,
                item_results_json TEXT NOT NULL DEFAULT '[]',
                error TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_drive_jobs_started_at
                ON drive_sync_jobs(started_at DESC)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_drive_jobs_status
                ON drive_sync_jobs(status)
            """
        )
        self.conn.execute("PRAGMA user_version = 9;")

    def _migrate_to_v10(self) -> None:
        """Migrate databases below v10 for LinkML artifact fields and uniqueness indexes."""
        item_cols = {
            str(r["name"])
            for r in self.conn.execute("PRAGMA table_info(drive_sync_items)").fetchall()
        }
        if item_cols:
            for col_name, col_ddl in (
                ("file_role", "TEXT NOT NULL DEFAULT 'source'"),
                ("linkml_artifact_detected", "INTEGER NOT NULL DEFAULT 0"),
                ("linkml_artifact_files_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("linkml_artifact_remote_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("linkml_completion_source", "TEXT"),
                ("linkml_artifact_kind", "TEXT"),
            ):
                if col_name not in item_cols:
                    self.conn.execute(
                        f"ALTER TABLE drive_sync_items ADD COLUMN {col_name} {col_ddl}"
                    )
            self.conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_drive_items_file_role
                    ON drive_sync_items(watch_id, file_role, sync_status)
                """
            )

        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_content_hash ON documents(content_hash)"
        )

        # Ensure entities canonical uniqueness index exists
        self.conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_canonical_type
                ON entities(canonical_key, entity_type)
            """
        )

        # Deduplicate drive_watch_configs sharing a non-empty resolved_folder_id safely
        # (keep enabled / most recently synced / latest row; migrate non-conflicting sync items
        # and clear resolved_folder_id + disable superseded duplicates without dropping history).
        dup_folders = self.conn.execute(
            """
            SELECT resolved_folder_id
            FROM drive_watch_configs
            WHERE resolved_folder_id != ''
            GROUP BY resolved_folder_id
            HAVING COUNT(*) > 1
            """
        ).fetchall()
        for dup in dup_folders:
            folder_id = str(dup["resolved_folder_id"])
            rows = self.conn.execute(
                """
                SELECT id FROM drive_watch_configs
                WHERE resolved_folder_id = ?
                ORDER BY
                    enabled DESC,
                    (last_synced_at IS NOT NULL) DESC,
                    updated_at DESC,
                    rowid DESC
                """,
                (folder_id,),
            ).fetchall()
            keeper_id = str(rows[0]["id"])
            for loser in rows[1:]:
                loser_id = str(loser["id"])
                self.conn.execute(
                    """
                    UPDATE OR IGNORE drive_sync_items
                    SET watch_id = ?
                    WHERE watch_id = ?
                    """,
                    (keeper_id, loser_id),
                )
                self.conn.execute(
                    """
                    UPDATE drive_watch_configs
                    SET resolved_folder_id = '', enabled = 0
                    WHERE id = ?
                    """,
                    (loser_id,),
                )
        self.conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_drive_watch_resolved_folder_id
                ON drive_watch_configs(resolved_folder_id)
                WHERE resolved_folder_id != ''
            """
        )

        # Deduplicate entity_links before enforcing unique triple index
        self.conn.execute(
            """
            DELETE FROM entity_links
            WHERE rowid NOT IN (
                SELECT rowid FROM (
                    SELECT
                        rowid,
                        ROW_NUMBER() OVER (
                            PARTITION BY source_entity_id, relation_type, target_entity_id
                            ORDER BY
                                weight DESC,
                                (evidence_chunk_id IS NOT NULL) DESC,
                                (source_doc_id != '') DESC,
                                created_at DESC,
                                rowid DESC
                        ) AS rn
                    FROM entity_links
                )
                WHERE rn = 1
            )
            """
        )
        self.conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_links_unique_triple
                ON entity_links(source_entity_id, relation_type, target_entity_id)
            """
        )

        # Deduplicate entity_property_facts before enforcing unique key index
        self.conn.execute(
            """
            DELETE FROM entity_property_facts
            WHERE rowid NOT IN (
                SELECT rowid FROM (
                    SELECT
                        rowid,
                        ROW_NUMBER() OVER (
                            PARTITION BY entity_id, normalized_key, source_doc_id, effective_period
                            ORDER BY
                                as_of DESC,
                                created_at DESC,
                                confidence DESC,
                                rowid DESC
                        ) AS rn
                    FROM entity_property_facts
                )
                WHERE rn = 1
            )
            """
        )
        self.conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_entity_facts_unique_key
                ON entity_property_facts(
                    entity_id, normalized_key, source_doc_id, effective_period
                )
            """
        )

        self.conn.execute("PRAGMA user_version = 10;")

    def _migrate_to_v11(self) -> None:
        """Migrate databases below v11 to persist raw imported LinkML YAML packages per document."""
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS document_linkml_packages (
                document_id TEXT PRIMARY KEY,
                schema_yaml TEXT NOT NULL DEFAULT '',
                data_yaml TEXT NOT NULL DEFAULT '',
                schema_id TEXT NOT NULL DEFAULT '',
                schema_name TEXT NOT NULL DEFAULT '',
                import_mode TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute("PRAGMA user_version = 11;")

    def _migrate_to_v12(self) -> None:
        """Migrate databases below v12 to materialize Palantir Interfaces & ValueTypes."""
        type_cols = {
            str(r["name"])
            for r in self.conn.execute("PRAGMA table_info(ontology_types)").fetchall()
        }
        if type_cols:
            if "implements_json" not in type_cols:
                self.conn.execute(
                    "ALTER TABLE ontology_types "
                    "ADD COLUMN implements_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "parent_type" not in type_cols:
                self.conn.execute("ALTER TABLE ontology_types ADD COLUMN parent_type TEXT")

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_interfaces (
                name TEXT PRIMARY KEY,
                id TEXT NOT NULL DEFAULT '',
                api_name TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                domain TEXT NOT NULL DEFAULT '',
                domain_api_names_json TEXT NOT NULL DEFAULT '[]',
                description TEXT NOT NULL DEFAULT '',
                properties_json TEXT NOT NULL DEFAULT '[]',
                allowed_relations_json TEXT NOT NULL DEFAULT '[]',
                extends_json TEXT NOT NULL DEFAULT '[]',
                source_document_ids_json TEXT NOT NULL DEFAULT '[]',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ontology_interfaces_domain
                ON ontology_interfaces(domain)
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_value_types (
                name TEXT PRIMARY KEY,
                id TEXT NOT NULL DEFAULT '',
                api_name TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                domain TEXT NOT NULL DEFAULT '',
                domain_api_names_json TEXT NOT NULL DEFAULT '[]',
                description TEXT NOT NULL DEFAULT '',
                base_type TEXT NOT NULL DEFAULT 'string',
                permissible_values_json TEXT NOT NULL DEFAULT '[]',
                source_document_ids_json TEXT NOT NULL DEFAULT '[]',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ontology_value_types_domain
                ON ontology_value_types(domain)
            """
        )
        self.conn.execute("PRAGMA user_version = 12;")

    def _migrate_to_v13(self) -> None:
        """迁移至模式 v13：支持多级多结果业务域关系、动作/函数表与 Palantir 实体/关联物化表目录。"""
        domain_cols = {
            str(r["name"])
            for r in self.conn.execute("PRAGMA table_info(ontology_domains)").fetchall()
        }
        if domain_cols:
            for col_name, col_ddl in (
                ("parent_api_name", "TEXT NOT NULL DEFAULT ''"),
                ("hierarchy_path", "TEXT NOT NULL DEFAULT ''"),
                ("path_api_names_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("level", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if col_name not in domain_cols:
                    self.conn.execute(
                        f"ALTER TABLE ontology_domains ADD COLUMN {col_name} {col_ddl}"
                    )
            self.conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_ontology_domains_parent
                    ON ontology_domains(parent_api_name)
                """
            )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_domain_links (
                id TEXT PRIMARY KEY,
                source_domain_api_name TEXT NOT NULL,
                relation_type TEXT NOT NULL DEFAULT 'SUB_DOMAIN_OF',
                target_domain_api_name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(source_domain_api_name, relation_type, target_domain_api_name),
                FOREIGN KEY (source_domain_api_name)
                    REFERENCES ontology_domains(api_name) ON DELETE CASCADE,
                FOREIGN KEY (target_domain_api_name)
                    REFERENCES ontology_domains(api_name) ON DELETE CASCADE
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_domain_links_source
                ON ontology_domain_links(source_domain_api_name, relation_type)
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_domain_links_target
                ON ontology_domain_links(target_domain_api_name, relation_type)
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_object_tables (
                object_type_name TEXT PRIMARY KEY,
                table_name TEXT NOT NULL UNIQUE,
                primary_key_column TEXT NOT NULL DEFAULT 'object_id',
                title_column TEXT NOT NULL DEFAULT 'title',
                columns_json TEXT NOT NULL DEFAULT '[]',
                schema_version INTEGER NOT NULL DEFAULT 1,
                row_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_link_tables (
                link_type_api_name TEXT PRIMARY KEY,
                table_name TEXT NOT NULL UNIQUE,
                source_object_types_json TEXT NOT NULL DEFAULT '[]',
                target_object_types_json TEXT NOT NULL DEFAULT '[]',
                cardinality TEXT NOT NULL DEFAULT 'MANY_TO_MANY',
                schema_version INTEGER NOT NULL DEFAULT 1,
                row_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_action_types (
                name TEXT PRIMARY KEY,
                api_name TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                target_object_types_json TEXT NOT NULL DEFAULT '[]',
                effect TEXT NOT NULL DEFAULT '',
                parameters_json TEXT NOT NULL DEFAULT '[]',
                domain_api_names_json TEXT NOT NULL DEFAULT '[]',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ontology_functions (
                name TEXT PRIMARY KEY,
                api_name TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                input_types_json TEXT NOT NULL DEFAULT '[]',
                output_type TEXT NOT NULL DEFAULT '',
                domain_api_names_json TEXT NOT NULL DEFAULT '[]',
                source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        # 将既有对象类型、关系类型、实体与关系实例幂等回填至独立物化表（obj_* / lnk_*）
        from doc_tor.storage.relational import OntologyRelationalStore

        OntologyRelationalStore(self).sync_all_unlocked(self.conn)
        self.conn.execute("PRAGMA user_version = 13;")

    def _migrate_to_v14(self) -> None:
        """幂等迁移至模式 v14（新增 MCP OAuth 吊销黑名单表与 SQLite Wiki 存储表）。"""
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mcp_oauth_revoked_tokens (
                token_hash TEXT PRIMARY KEY,
                expires_at REAL NOT NULL,
                revoked_at REAL NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_mcp_oauth_revoked_expires
                ON mcp_oauth_revoked_tokens(expires_at)
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wiki_pages (
                slug TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                content TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_wiki_pages_category
                ON wiki_pages(category, slug)
            """
        )
        self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

    def initialize(self) -> None:
        """Create schema tables and apply pending migrations idempotently."""
        with self._lock:
            current_version = self.schema_version()
            existing_domain_cols = {
                str(r["name"])
                for r in self.conn.execute("PRAGMA table_info(ontology_domains)").fetchall()
            }
            if existing_domain_cols:
                for col, col_spec in (
                    ("parent_api_name", "TEXT NOT NULL DEFAULT ''"),
                    ("hierarchy_path", "TEXT NOT NULL DEFAULT ''"),
                    ("path_api_names_json", "TEXT NOT NULL DEFAULT '[]'"),
                    ("level", "INTEGER NOT NULL DEFAULT 0"),
                ):
                    if col not in existing_domain_cols:
                        self.conn.execute(
                            f"ALTER TABLE ontology_domains ADD COLUMN {col} {col_spec}"
                        )
            existing_type_cols = {
                str(r["name"])
                for r in self.conn.execute("PRAGMA table_info(ontology_types)").fetchall()
            }
            if existing_type_cols:
                if "implements_json" not in existing_type_cols:
                    self.conn.execute(
                        "ALTER TABLE ontology_types "
                        "ADD COLUMN implements_json TEXT NOT NULL DEFAULT '[]'"
                    )
                if "parent_type" not in existing_type_cols:
                    self.conn.execute("ALTER TABLE ontology_types ADD COLUMN parent_type TEXT")
            existing_entity_cols = {
                str(r["name"])
                for r in self.conn.execute("PRAGMA table_info(entities)").fetchall()
            }
            if existing_entity_cols:
                if "canonical_key" not in existing_entity_cols:
                    self.conn.execute(
                        "ALTER TABLE entities ADD COLUMN canonical_key TEXT NOT NULL DEFAULT ''"
                    )
                    self.conn.execute(
                        "UPDATE entities SET canonical_key = normalized_name "
                        "WHERE canonical_key = ''"
                    )
                if "scope" not in existing_entity_cols:
                    self.conn.execute(
                        "ALTER TABLE entities ADD COLUMN scope TEXT NOT NULL DEFAULT 'global'"
                    )
            existing_link_cols = {
                str(r["name"])
                for r in self.conn.execute("PRAGMA table_info(entity_links)").fetchall()
            }
            if existing_link_cols:
                link_col_ddls = (
                    ("status", "TEXT NOT NULL DEFAULT 'active'"),
                    ("condition", "TEXT NOT NULL DEFAULT ''"),
                    ("evidence_excerpt", "TEXT NOT NULL DEFAULT ''"),
                    ("source_doc_id", "TEXT NOT NULL DEFAULT ''"),
                )
                for col, col_spec in link_col_ddls:
                    if col not in existing_link_cols:
                        self.conn.execute(f"ALTER TABLE entity_links ADD COLUMN {col} {col_spec}")
            existing_drive_item_cols = {
                str(r["name"])
                for r in self.conn.execute("PRAGMA table_info(drive_sync_items)").fetchall()
            }
            if existing_drive_item_cols:
                for col, col_spec in (
                    ("file_role", "TEXT NOT NULL DEFAULT 'source'"),
                    ("linkml_artifact_detected", "INTEGER NOT NULL DEFAULT 0"),
                    ("linkml_artifact_files_json", "TEXT NOT NULL DEFAULT '[]'"),
                    ("linkml_artifact_remote_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
                    ("linkml_completion_source", "TEXT"),
                    ("linkml_artifact_kind", "TEXT"),
                ):
                    if col not in existing_drive_item_cols:
                        self.conn.execute(
                            f"ALTER TABLE drive_sync_items ADD COLUMN {col} {col_spec}"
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
                if current_version < 9:
                    self._migrate_to_v9()
                elif current_version == 9:
                    tables = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type IN ('table', 'virtual')"
                        ).fetchall()
                    }
                    if (
                        "drive_watch_configs" not in tables
                        or "drive_sync_items" not in tables
                        or "drive_sync_jobs" not in tables
                    ):
                        self._migrate_to_v9()
                if current_version < 10:
                    self._migrate_to_v10()
                elif current_version == 10:
                    item_cols = {
                        str(r["name"])
                        for r in self.conn.execute("PRAGMA table_info(drive_sync_items)").fetchall()
                    }
                    indexes = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'index'"
                        ).fetchall()
                    }
                    if (
                        "file_role" not in item_cols
                        or "idx_drive_watch_resolved_folder_id" not in indexes
                        or "idx_links_unique_triple" not in indexes
                        or "idx_entity_facts_unique_key" not in indexes
                    ):
                        self._migrate_to_v10()
                if current_version < 11:
                    self._migrate_to_v11()
                elif current_version == 11:
                    tables = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                    if "document_linkml_packages" not in tables:
                        self._migrate_to_v11()
                if current_version < 12:
                    self._migrate_to_v12()
                elif current_version == 12:
                    tables = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                    type_cols = {
                        str(r["name"])
                        for r in self.conn.execute("PRAGMA table_info(ontology_types)").fetchall()
                    }
                    if (
                        "ontology_interfaces" not in tables
                        or "ontology_value_types" not in tables
                        or "implements_json" not in type_cols
                        or "parent_type" not in type_cols
                    ):
                        self._migrate_to_v12()
                if current_version < 13:
                    self._migrate_to_v13()
                elif current_version == 13:
                    tables = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                    dom_cols = {
                        str(r["name"])
                        for r in self.conn.execute("PRAGMA table_info(ontology_domains)").fetchall()
                    }
                    if (
                        "ontology_domain_links" not in tables
                        or "ontology_object_tables" not in tables
                        or "ontology_link_tables" not in tables
                        or "ontology_action_types" not in tables
                        or "ontology_functions" not in tables
                        or "parent_api_name" not in dom_cols
                    ):
                        self._migrate_to_v13()
                if current_version < 14:
                    self._migrate_to_v14()
                elif current_version == 14:
                    tables = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                    indexes = {
                        str(r["name"])
                        for r in self.conn.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'index'"
                        ).fetchall()
                    }
                    if (
                        "mcp_oauth_revoked_tokens" not in tables
                        or "wiki_pages" not in tables
                        or "idx_mcp_oauth_revoked_expires" not in indexes
                        or "idx_wiki_pages_category" not in indexes
                    ):
                        self._migrate_to_v14()
                elif current_version < SCHEMA_VERSION:
                    self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

    def backup_to(self, dest_path: Path) -> Path:
        """Create a consistent WAL-safe atomic single-file backup of this SQLite database."""
        dest = Path(dest_path)
        if dest.resolve() == self.db_path.resolve():
            raise ValueError("Backup destination must differ from the active database path.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest.parent / f".{dest.name}.{uuid.uuid4().hex}.tmp"
        try:
            with self._lock:
                dst = sqlite3.connect(str(tmp_path))
                try:
                    self.conn.backup(dst)
                finally:
                    dst.close()
            _cleanup_sqlite_sidecars(tmp_path)
            os.replace(tmp_path, dest)
            _cleanup_sqlite_sidecars(dest)
            return dest
        except Exception:
            tmp_path.unlink(missing_ok=True)
            _cleanup_sqlite_sidecars(tmp_path)
            raise

    def backup_to_gzip(self, dest_path: Path) -> dict[str, Any]:
        """执行 WAL 安全的在线备份并原子产出 gzip 压缩快照及校验元数据。"""
        dest = Path(dest_path)
        if dest.resolve() == self.db_path.resolve():
            raise ValueError("Backup destination must differ from the active database path.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        raw_tmp = dest.parent / f".{dest.name}.{token}.db.tmp"
        gz_tmp = dest.parent / f".{dest.name}.{token}.gz.tmp"
        created_at = datetime.now(UTC).isoformat()
        try:
            with self._lock:
                schema_ver = self.schema_version()
                dst = sqlite3.connect(str(raw_tmp))
                try:
                    self.conn.backup(dst)
                finally:
                    dst.close()
            _cleanup_sqlite_sidecars(raw_tmp)

            digest = hashlib.sha256()
            with (
                raw_tmp.open("rb") as src_fh,
                gz_tmp.open("wb") as raw_gz_fh,
                gzip.GzipFile(filename="", mode="wb", fileobj=raw_gz_fh, mtime=0) as gz_fh,
            ):
                while chunk := src_fh.read(_SNAPSHOT_IO_CHUNK_BYTES):
                    gz_fh.write(chunk)
            with gz_tmp.open("rb") as verify_fh:
                while chunk := verify_fh.read(_SNAPSHOT_IO_CHUNK_BYTES):
                    digest.update(chunk)
            gz_sha256 = digest.hexdigest()
            size_bytes = gz_tmp.stat().st_size
            os.replace(gz_tmp, dest)
            return {
                "path": str(dest),
                "sha256": gz_sha256,
                "size_bytes": size_bytes,
                "schema_version": schema_ver,
                "created_at": created_at,
            }
        except Exception:
            gz_tmp.unlink(missing_ok=True)
            raise
        finally:
            raw_tmp.unlink(missing_ok=True)
            _cleanup_sqlite_sidecars(raw_tmp)

    def restore_from_gzip(
        self,
        src_path: Path,
        expected_sha256: str | None = None,
        *,
        max_decompressed_bytes: int = DEFAULT_SNAPSHOT_MAX_DECOMPRESSED_BYTES,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """校验 gzip 摘要、解压上限、魔数、完整性与 Schema 后带回滚原子恢复数据库。"""
        src = Path(src_path)
        if not src.is_file():
            raise ValueError(f"快照文件不存在：{src}")
        if max_decompressed_bytes < 100:
            raise ValueError("max_decompressed_bytes 必须不小于 100 字节。")

        digest = hashlib.sha256()
        with src.open("rb") as fh:
            while chunk := fh.read(_SNAPSHOT_IO_CHUNK_BYTES):
                if cancel_event is not None and cancel_event.is_set():
                    raise SnapshotRestoreCancelledError("快照恢复已取消，已放弃替换在线数据库。")
                digest.update(chunk)
        actual_sha256 = digest.hexdigest()
        size_bytes = src.stat().st_size

        if expected_sha256 is not None and expected_sha256.strip():
            norm_expected = _normalize_sha256_digest(expected_sha256)
            if not hmac.compare_digest(actual_sha256, norm_expected):
                raise ValueError(
                    "快照文件 SHA-256 校验失败，已拒绝恢复并保留原数据库。"
                )

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        tmp_db = self.db_path.parent / f".{self.db_path.name}.restore.{token}.tmp"
        rollback_db = self.db_path.parent / f".{self.db_path.name}.rollback.{token}.tmp"
        restored_schema_version = 0
        try:
            decompressed_bytes = 0
            try:
                with gzip.open(src, "rb") as gz_fh, tmp_db.open("wb") as out_fh:
                    while chunk := gz_fh.read(_SNAPSHOT_IO_CHUNK_BYTES):
                        if cancel_event is not None and cancel_event.is_set():
                            raise SnapshotRestoreCancelledError(
                                "快照恢复在解压期间已取消，已放弃替换在线数据库。"
                            )
                        decompressed_bytes += len(chunk)
                        if decompressed_bytes > max_decompressed_bytes:
                            raise ValueError(
                                f"快照解压后大小超过上限（{max_decompressed_bytes} 字节），"
                                "已中止恢复并保留原数据库。"
                            )
                        out_fh.write(chunk)
            except (OSError, EOFError, gzip.BadGzipFile, zlib.error) as exc:
                raise ValueError(f"快照 gzip 解压失败：{exc}") from exc

            if tmp_db.stat().st_size < 100:
                raise ValueError("解压后的快照文件过小，不是合法的 SQLite 数据库。")
            with tmp_db.open("rb") as magic_fh:
                header = magic_fh.read(len(_SQLITE_HEADER_MAGIC))
            if header != _SQLITE_HEADER_MAGIC:
                raise ValueError("解压后的快照文件魔数不匹配，不是合法的 SQLite 数据库。")

            check_conn: sqlite3.Connection | None = None
            try:
                check_conn = sqlite3.connect(str(tmp_db))
                row = check_conn.execute("PRAGMA quick_check;").fetchone()
                check_result = str(row[0]) if row else ""
                if check_result.lower() != "ok":
                    raise ValueError(f"快照 SQLite 完整性校验未通过：{check_result}")
                ver_row = check_conn.execute("PRAGMA user_version;").fetchone()
                restored_schema_version = int(ver_row[0]) if ver_row else 0
            except sqlite3.DatabaseError as exc:
                raise ValueError(f"快照 SQLite 校验异常：{exc}") from exc
            finally:
                if check_conn is not None:
                    check_conn.close()
            _cleanup_sqlite_sidecars(tmp_db)

            # 在触碰在线主库之前，使用独立临时实例预检 Schema 初始化与向前迁移
            probe_db: Database | None = None
            try:
                probe_db = Database(tmp_db)
                probe_db.initialize()
                final_schema_version = probe_db.schema_version()
                with probe_db.lock:
                    probe_db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error as exc:
                raise ValueError(f"快照数据库 Schema 预检失败：{exc}") from exc
            finally:
                if probe_db is not None:
                    probe_db.close()
            _cleanup_sqlite_sidecars(tmp_db)

            with self._lock:
                if cancel_event is not None and cancel_event.is_set():
                    raise SnapshotRestoreCancelledError(
                        "快照恢复在替换临界区前已取消，已放弃覆盖在线数据库。"
                    )
                with contextlib.suppress(sqlite3.Error):
                    self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                self.conn.close()

                moved_rollback_parts: list[str] = []
                new_conn: sqlite3.Connection | None = None
                try:
                    moved_rollback_parts = _move_sqlite_with_sidecars(self.db_path, rollback_db)
                    os.replace(tmp_db, self.db_path)
                    _cleanup_sqlite_sidecars(self.db_path)

                    new_conn = self._open_connection()
                    probe_row = new_conn.execute("PRAGMA quick_check;").fetchone()
                    probe_ok = str(probe_row[0]).lower() == "ok" if probe_row else False
                    if not probe_ok:
                        raise sqlite3.DatabaseError("重开后的快照数据库完整性探活失败。")
                    new_conn.execute("SELECT COUNT(*) FROM documents").fetchone()
                except Exception:
                    if new_conn is not None:
                        with contextlib.suppress(Exception):
                            new_conn.close()
                    _cleanup_sqlite_sidecars(self.db_path)
                    with contextlib.suppress(OSError):
                        self.db_path.unlink(missing_ok=True)
                    if moved_rollback_parts:
                        for suffix in moved_rollback_parts:
                            rb_part = Path(f"{rollback_db}{suffix}")
                            if rb_part.exists():
                                os.replace(rb_part, Path(f"{self.db_path}{suffix}"))
                    self.conn = self._open_connection()
                    raise
                else:
                    self.conn = new_conn
                    for suffix in ("", "-wal", "-shm"):
                        with contextlib.suppress(OSError):
                            Path(f"{rollback_db}{suffix}").unlink(missing_ok=True)

            return {
                "path": str(self.db_path),
                "source_path": str(src),
                "sha256": actual_sha256,
                "size_bytes": size_bytes,
                "decompressed_bytes": decompressed_bytes,
                "source_schema_version": restored_schema_version,
                "schema_version": final_schema_version,
                "restored_at": datetime.now(UTC).isoformat(),
            }
        finally:
            tmp_db.unlink(missing_ok=True)
            _cleanup_sqlite_sidecars(tmp_db)
            rollback_db.unlink(missing_ok=True)
            _cleanup_sqlite_sidecars(rollback_db)

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # -- MCP OAuth 吊销令牌黑名单 --

    def is_mcp_oauth_token_revoked(
        self,
        token_hash: str,
        *,
        now: float | None = None,
    ) -> bool:
        """检查指定令牌哈希是否在 SQLite 黑名单中且尚未过期。"""
        clean_hash = (token_hash or "").strip()
        if not clean_hash:
            return False
        current = time.time() if now is None else float(now)
        with self._lock:
            row = self.conn.execute(
                "SELECT expires_at FROM mcp_oauth_revoked_tokens WHERE token_hash = ?",
                (clean_hash,),
            ).fetchone()
        if row is None:
            return False
        return float(row["expires_at"]) > current

    def revoke_mcp_oauth_token(
        self,
        token_hash: str,
        expires_at: float,
        *,
        revoked_at: float | None = None,
    ) -> None:
        """将已吊销或已轮换失效的令牌哈希写入 SQLite 黑名单。"""
        clean_hash = (token_hash or "").strip()
        if not clean_hash:
            return
        ts = time.time() if revoked_at is None else float(revoked_at)
        exp = float(expires_at)
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO mcp_oauth_revoked_tokens (token_hash, expires_at, revoked_at)
                VALUES (?, ?, ?)
                ON CONFLICT(token_hash) DO UPDATE SET
                    expires_at = MAX(mcp_oauth_revoked_tokens.expires_at, excluded.expires_at),
                    revoked_at = excluded.revoked_at
                """,
                (clean_hash, exp, ts),
            )

    def prune_expired_mcp_oauth_revoked_tokens(self, *, now: float | None = None) -> int:
        """清理已经过期的吊销黑名单记录并返回清理条数。"""
        current = time.time() if now is None else float(now)
        with self._lock, self.conn:
            cur = self.conn.execute(
                "DELETE FROM mcp_oauth_revoked_tokens WHERE expires_at <= ?",
                (current,),
            )
        return int(cur.rowcount)

    def count_mcp_oauth_revoked_tokens(self, *, now: float | None = None) -> int:
        """统计当前有效的吊销黑名单记录数量。"""
        current = time.time() if now is None else float(now)
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM mcp_oauth_revoked_tokens WHERE expires_at > ?",
                (current,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    # -- SQLite Wiki 页面存储 --

    def upsert_wiki_page(
        self,
        slug: str,
        category: str,
        content: str,
        *,
        updated_at: str | None = None,
        sha256: str | None = None,
    ) -> dict[str, Any]:
        """写入或更新 SQLite 中的 Wiki 页面原文（支持 log.md 权威存储）。"""
        clean_slug = normalize_and_validate_wiki_slug(slug)
        clean_category = (category or "concept").strip() or "concept"
        ts = updated_at or datetime.now(UTC).isoformat()
        digest = sha256 or hashlib.sha256(content.encode("utf-8")).hexdigest()
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO wiki_pages (slug, category, content, sha256, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    category = excluded.category,
                    content = excluded.content,
                    sha256 = excluded.sha256,
                    updated_at = excluded.updated_at
                """,
                (clean_slug, clean_category, content, digest, ts),
            )
        return {
            "slug": clean_slug,
            "category": clean_category,
            "content": content,
            "sha256": digest,
            "updated_at": ts,
        }

    def get_wiki_page(self, slug: str) -> dict[str, Any] | None:
        """按 slug 读取 SQLite 中的 Wiki 页面记录。"""
        clean_slug = normalize_and_validate_wiki_slug(slug)
        with self._lock:
            row = self.conn.execute(
                "SELECT slug, category, content, sha256, updated_at FROM wiki_pages WHERE slug = ?",
                (clean_slug,),
            ).fetchone()
        if row is None:
            return None
        return {
            "slug": str(row["slug"]),
            "category": str(row["category"]),
            "content": str(row["content"]),
            "sha256": str(row["sha256"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_wiki_pages(self, *, category: str | None = None) -> list[dict[str, Any]]:
        """按 slug 升序返回 SQLite 中的 Wiki 页面记录。"""
        with self._lock:
            if category is not None and category.strip():
                rows = self.conn.execute(
                    """
                    SELECT slug, category, content, sha256, updated_at
                    FROM wiki_pages
                    WHERE category = ?
                    ORDER BY slug ASC
                    """,
                    (category.strip(),),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT slug, category, content, sha256, updated_at
                    FROM wiki_pages
                    ORDER BY slug ASC
                    """
                ).fetchall()
        return [
            {
                "slug": str(r["slug"]),
                "category": str(r["category"]),
                "content": str(r["content"]),
                "sha256": str(r["sha256"]),
                "updated_at": str(r["updated_at"]),
            }
            for r in rows
        ]

    def delete_wiki_page(self, slug: str) -> bool:
        """删除 SQLite 中指定 slug 的 Wiki 页面并返回是否实际删除。"""
        clean_slug = normalize_and_validate_wiki_slug(slug)
        with self._lock, self.conn:
            cur = self.conn.execute("DELETE FROM wiki_pages WHERE slug = ?", (clean_slug,))
        return int(cur.rowcount) > 0

    def count_wiki_pages(self) -> int:
        """统计 SQLite 中保存的 Wiki 页面总数。"""
        with self._lock:
            row = self.conn.execute("SELECT COUNT(*) AS cnt FROM wiki_pages").fetchone()
        return int(row["cnt"]) if row else 0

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
            self._cleanup_interfaces_for_document_unlocked(doc_id)
            self._cleanup_value_types_for_document_unlocked(doc_id)
            self._cleanup_action_types_for_document_unlocked(doc_id)
            self._cleanup_functions_for_document_unlocked(doc_id)
            self._cleanup_domain_links_for_document_unlocked(doc_id)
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

    # -- Document LinkML packages --

    def upsert_document_linkml_package(
        self,
        document_id: str,
        *,
        schema_yaml: str,
        data_yaml: str = "",
        schema_id: str = "",
        schema_name: str = "",
        import_mode: str = "",
    ) -> dict[str, Any]:
        """Persist raw imported LinkML schema/data YAML for a document."""
        now = datetime.now(UTC).isoformat()
        with self._lock, self.conn:
            existing = self.conn.execute(
                "SELECT import_mode FROM document_linkml_packages WHERE document_id = ?",
                (document_id,),
            ).fetchone()
            effective_mode = import_mode or (str(existing["import_mode"]) if existing else "")
            self.conn.execute(
                """
                INSERT INTO document_linkml_packages (
                    document_id, schema_yaml, data_yaml, schema_id, schema_name,
                    import_mode, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    schema_yaml = excluded.schema_yaml,
                    data_yaml = excluded.data_yaml,
                    schema_id = excluded.schema_id,
                    schema_name = excluded.schema_name,
                    import_mode = excluded.import_mode,
                    updated_at = excluded.updated_at
                """,
                (
                    document_id,
                    schema_yaml,
                    data_yaml,
                    schema_id,
                    schema_name,
                    effective_mode,
                    now,
                ),
            )
        return {
            "document_id": document_id,
            "schema_yaml": schema_yaml,
            "data_yaml": data_yaml,
            "schema_id": schema_id,
            "schema_name": schema_name,
            "import_mode": effective_mode,
            "updated_at": now,
        }

    def get_document_linkml_package(self, document_id: str) -> dict[str, Any] | None:
        """Return the raw persisted LinkML YAML package for a document, if any."""
        with self._lock:
            row = self.conn.execute(
                """
                SELECT document_id, schema_yaml, data_yaml, schema_id, schema_name,
                       import_mode, updated_at
                FROM document_linkml_packages
                WHERE document_id = ?
                """,
                (document_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "document_id": str(row["document_id"]),
            "schema_yaml": str(row["schema_yaml"]),
            "data_yaml": str(row["data_yaml"]),
            "schema_id": str(row["schema_id"]),
            "schema_name": str(row["schema_name"]),
            "import_mode": str(row["import_mode"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_document_linkml_packages(
        self, document_id: str | None = None
    ) -> list[dict[str, Any]]:
        """List persisted LinkML YAML packages ordered by updated_at DESC."""
        clean_doc_id = (document_id or "").strip()
        with self._lock:
            if clean_doc_id:
                rows = self.conn.execute(
                    """
                    SELECT document_id, schema_yaml, data_yaml, schema_id, schema_name,
                           import_mode, updated_at
                    FROM document_linkml_packages
                    WHERE document_id = ?
                    ORDER BY updated_at DESC, document_id ASC
                    """,
                    (clean_doc_id,),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT document_id, schema_yaml, data_yaml, schema_id, schema_name,
                           import_mode, updated_at
                    FROM document_linkml_packages
                    ORDER BY updated_at DESC, document_id ASC
                    """
                ).fetchall()
        return [
            {
                "document_id": str(row["document_id"]),
                "schema_yaml": str(row["schema_yaml"]),
                "data_yaml": str(row["data_yaml"]),
                "schema_id": str(row["schema_id"]),
                "schema_name": str(row["schema_name"]),
                "import_mode": str(row["import_mode"]),
                "updated_at": str(row["updated_at"]),
            }
            for row in rows
        ]

    # -- Palantir Ontology Interfaces --

    def upsert_interface(self, interface: OntologyInterface) -> OntologyInterface:
        """Insert or update a first-class OntologyInterface definition."""
        now = datetime.now(UTC)
        normalized = interface.model_copy(
            update={
                "id": interface.id or interface.name,
                "api_name": interface.api_name or interface.name,
                "display_name": interface.display_name or interface.name,
                "updated_at": now,
            }
        )
        domain_api_names = list(normalized.domain_api_names)
        domain = normalized.domain
        if domain and domain not in domain_api_names:
            domain_api_names = [domain, *domain_api_names]
        elif not domain and domain_api_names:
            domain = domain_api_names[0]
        normalized = normalized.model_copy(
            update={"domain": domain, "domain_api_names": domain_api_names}
        )
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO ontology_interfaces (
                    name, id, api_name, display_name, domain, domain_api_names_json,
                    description, properties_json, allowed_relations_json, extends_json,
                    source_document_ids_json, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    id=excluded.id,
                    api_name=excluded.api_name,
                    display_name=excluded.display_name,
                    domain=excluded.domain,
                    domain_api_names_json=excluded.domain_api_names_json,
                    description=excluded.description,
                    properties_json=excluded.properties_json,
                    allowed_relations_json=excluded.allowed_relations_json,
                    extends_json=excluded.extends_json,
                    source_document_ids_json=excluded.source_document_ids_json,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    normalized.name,
                    normalized.id,
                    normalized.api_name,
                    normalized.display_name,
                    normalized.domain,
                    json.dumps(normalized.domain_api_names, ensure_ascii=False),
                    normalized.description,
                    json.dumps(
                        [p.model_dump() for p in normalized.properties], ensure_ascii=False
                    ),
                    json.dumps(normalized.allowed_relations, ensure_ascii=False),
                    json.dumps(normalized.extends, ensure_ascii=False),
                    json.dumps(normalized.source_document_ids, ensure_ascii=False),
                    int(normalized.version),
                    normalized.created_at.isoformat(),
                    normalized.updated_at.isoformat(),
                ),
            )
        return normalized

    def get_interface(self, name: str) -> OntologyInterface | None:
        """Fetch an OntologyInterface by name, api_name, or id."""
        key = (name or "").strip()
        if not key:
            return None
        with self._lock:
            row = self.conn.execute(
                """
                SELECT * FROM ontology_interfaces
                WHERE name = ? OR api_name = ? OR id = ?
                LIMIT 1
                """,
                (key, key, key),
            ).fetchone()
        return _row_to_ontology_interface(row) if row else None

    def list_interfaces(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyInterface]:
        """List stored OntologyInterfaces, optionally filtered by domain or source document_id."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM ontology_interfaces ORDER BY name ASC"
            ).fetchall()
        items = [_row_to_ontology_interface(r) for r in rows]
        if domain and domain.strip():
            dom = domain.strip()
            items = [
                it for it in items if it.domain == dom or dom in it.domain_api_names
            ]
        if document_id and document_id.strip():
            did = document_id.strip()
            items = [it for it in items if did in it.source_document_ids]
        return items

    def delete_interface(self, name: str) -> bool:
        """Delete an OntologyInterface by name, api_name, or id."""
        key = (name or "").strip()
        if not key:
            return False
        with self._lock, self.conn:
            cur = self.conn.execute(
                "DELETE FROM ontology_interfaces WHERE name = ? OR api_name = ? OR id = ?",
                (key, key, key),
            )
        return cur.rowcount > 0

    def _cleanup_interfaces_for_document_unlocked(self, doc_id: str) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT name, source_document_ids_json FROM ontology_interfaces"
        ).fetchall()
        now = datetime.now(UTC).isoformat()
        deleted = 0
        updated = 0
        for row in rows:
            doc_ids: list[str] = list(json.loads(row["source_document_ids_json"]))
            if doc_id not in doc_ids:
                continue
            remaining = [d for d in doc_ids if d != doc_id]
            if not remaining:
                self.conn.execute(
                    "DELETE FROM ontology_interfaces WHERE name = ?", (row["name"],)
                )
                deleted += 1
            else:
                self.conn.execute(
                    """
                    UPDATE ontology_interfaces
                    SET source_document_ids_json = ?, updated_at = ?
                    WHERE name = ?
                    """,
                    (json.dumps(remaining, ensure_ascii=False), now, row["name"]),
                )
                updated += 1
        return {"deleted": deleted, "updated": updated}

    def cleanup_interfaces_for_document(self, doc_id: str) -> dict[str, int]:
        """Retract doc_id provenance from OntologyInterfaces and GC orphaned definitions."""
        with self._lock, self.conn:
            return self._cleanup_interfaces_for_document_unlocked(doc_id)

    # -- Palantir Ontology ValueTypes --

    def upsert_value_type(self, value_type: OntologyValueType) -> OntologyValueType:
        """Insert or update a first-class OntologyValueType definition."""
        now = datetime.now(UTC)
        normalized = value_type.model_copy(
            update={
                "id": value_type.id or value_type.name,
                "api_name": value_type.api_name or value_type.name,
                "display_name": value_type.display_name or value_type.name,
                "updated_at": now,
            }
        )
        domain_api_names = list(normalized.domain_api_names)
        domain = normalized.domain
        if domain and domain not in domain_api_names:
            domain_api_names = [domain, *domain_api_names]
        elif not domain and domain_api_names:
            domain = domain_api_names[0]
        normalized = normalized.model_copy(
            update={"domain": domain, "domain_api_names": domain_api_names}
        )
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO ontology_value_types (
                    name, id, api_name, display_name, domain, domain_api_names_json,
                    description, base_type, permissible_values_json,
                    source_document_ids_json, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    id=excluded.id,
                    api_name=excluded.api_name,
                    display_name=excluded.display_name,
                    domain=excluded.domain,
                    domain_api_names_json=excluded.domain_api_names_json,
                    description=excluded.description,
                    base_type=excluded.base_type,
                    permissible_values_json=excluded.permissible_values_json,
                    source_document_ids_json=excluded.source_document_ids_json,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    normalized.name,
                    normalized.id,
                    normalized.api_name,
                    normalized.display_name,
                    normalized.domain,
                    json.dumps(normalized.domain_api_names, ensure_ascii=False),
                    normalized.description,
                    normalized.base_type or "string",
                    json.dumps(
                        [opt.model_dump() for opt in normalized.permissible_values],
                        ensure_ascii=False,
                    ),
                    json.dumps(normalized.source_document_ids, ensure_ascii=False),
                    int(normalized.version),
                    normalized.created_at.isoformat(),
                    normalized.updated_at.isoformat(),
                ),
            )
        return normalized

    def get_value_type(self, name: str) -> OntologyValueType | None:
        """Fetch an OntologyValueType by name, api_name, or id."""
        key = (name or "").strip()
        if not key:
            return None
        with self._lock:
            row = self.conn.execute(
                """
                SELECT * FROM ontology_value_types
                WHERE name = ? OR api_name = ? OR id = ?
                LIMIT 1
                """,
                (key, key, key),
            ).fetchone()
        return _row_to_ontology_value_type(row) if row else None

    def list_value_types(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyValueType]:
        """List stored OntologyValueTypes, optionally filtered by domain or source document_id."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM ontology_value_types ORDER BY name ASC"
            ).fetchall()
        items = [_row_to_ontology_value_type(r) for r in rows]
        if domain and domain.strip():
            dom = domain.strip()
            items = [
                it for it in items if it.domain == dom or dom in it.domain_api_names
            ]
        if document_id and document_id.strip():
            did = document_id.strip()
            items = [it for it in items if did in it.source_document_ids]
        return items

    def delete_value_type(self, name: str) -> bool:
        """Delete an OntologyValueType by name, api_name, or id."""
        key = (name or "").strip()
        if not key:
            return False
        with self._lock, self.conn:
            cur = self.conn.execute(
                "DELETE FROM ontology_value_types WHERE name = ? OR api_name = ? OR id = ?",
                (key, key, key),
            )
        return cur.rowcount > 0

    def _cleanup_value_types_for_document_unlocked(self, doc_id: str) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT name, source_document_ids_json FROM ontology_value_types"
        ).fetchall()
        now = datetime.now(UTC).isoformat()
        deleted = 0
        updated = 0
        for row in rows:
            doc_ids: list[str] = list(json.loads(row["source_document_ids_json"]))
            if doc_id not in doc_ids:
                continue
            remaining = [d for d in doc_ids if d != doc_id]
            if not remaining:
                self.conn.execute(
                    "DELETE FROM ontology_value_types WHERE name = ?", (row["name"],)
                )
                deleted += 1
            else:
                self.conn.execute(
                    """
                    UPDATE ontology_value_types
                    SET source_document_ids_json = ?, updated_at = ?
                    WHERE name = ?
                    """,
                    (json.dumps(remaining, ensure_ascii=False), now, row["name"]),
                )
                updated += 1
        return {"deleted": deleted, "updated": updated}

    def cleanup_value_types_for_document(self, doc_id: str) -> dict[str, int]:
        """Retract doc_id provenance from OntologyValueTypes and GC orphaned definitions."""
        with self._lock, self.conn:
            return self._cleanup_value_types_for_document_unlocked(doc_id)

    # -- Palantir 多级业务域关系（ontology_domain_links） --

    def upsert_domain_link(self, link: DomainLink) -> DomainLink:
        """创建或更新业务域之间的有向关系（SUB_DOMAIN_OF / RELATED_DOMAIN 等）。"""
        now = datetime.now(UTC)
        rel = (link.relation_type or "SUB_DOMAIN_OF").strip().upper()
        src = link.source_domain_api_name.strip()
        tgt = link.target_domain_api_name.strip()
        if not src or not tgt or src == tgt:
            raise ValueError("业务域关系的源域与目标域必须非空且互不相同。")

        with self._lock, self.conn:
            existing = self.conn.execute(
                """
                SELECT * FROM ontology_domain_links
                WHERE source_domain_api_name = ?
                  AND relation_type = ?
                  AND target_domain_api_name = ?
                """,
                (src, rel, tgt),
            ).fetchone()
            if existing is not None:
                prev = _row_to_domain_link(existing)
                merged_docs = list(dict.fromkeys([*prev.source_doc_ids, *link.source_doc_ids]))
                new_desc = (
                    link.description
                    if len(link.description) > len(prev.description)
                    else prev.description
                )
                self.conn.execute(
                    """
                    UPDATE ontology_domain_links
                    SET description = ?, source_doc_ids_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_desc,
                        json.dumps(merged_docs, ensure_ascii=False),
                        now.isoformat(),
                        prev.id,
                    ),
                )
                return prev.model_copy(
                    update={
                        "description": new_desc,
                        "source_doc_ids": merged_docs,
                        "updated_at": now,
                    }
                )

            item = link.model_copy(
                update={
                    "id": link.id or str(uuid.uuid4()),
                    "source_domain_api_name": src,
                    "relation_type": rel,
                    "target_domain_api_name": tgt,
                    "updated_at": now,
                }
            )
            self.conn.execute(
                """
                INSERT INTO ontology_domain_links (
                    id, source_domain_api_name, relation_type, target_domain_api_name,
                    description, source_doc_ids_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.source_domain_api_name,
                    item.relation_type,
                    item.target_domain_api_name,
                    item.description,
                    json.dumps(item.source_doc_ids, ensure_ascii=False),
                    item.created_at.isoformat(),
                    item.updated_at.isoformat(),
                ),
            )
            return item

    def list_domain_links(
        self,
        *,
        domain_api_name: str | None = None,
        relation_type: str | None = None,
    ) -> list[DomainLink]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain_api_name and domain_api_name.strip():
            d = domain_api_name.strip()
            clauses.append("(source_domain_api_name = ? OR target_domain_api_name = ?)")
            params.extend([d, d])
        if relation_type and relation_type.strip():
            clauses.append("relation_type = ?")
            params.append(relation_type.strip().upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM ontology_domain_links {where} "
                "ORDER BY relation_type ASC, source_domain_api_name ASC, "
                "target_domain_api_name ASC",
                tuple(params),
            ).fetchall()
        return [_row_to_domain_link(r) for r in rows]

    def delete_domain_link(self, link_id: str) -> bool:
        with self._lock, self.conn:
            cur = self.conn.execute(
                "DELETE FROM ontology_domain_links WHERE id = ?", (link_id,)
            )
        return cur.rowcount > 0

    def _cleanup_domain_links_for_document_unlocked(self, doc_id: str) -> dict[str, int]:
        """在文档撤回或删除时清理仅归属于该文档的业务域关联记录。"""
        rows = self.conn.execute(
            "SELECT id, source_doc_ids_json FROM ontology_domain_links"
        ).fetchall()
        now = datetime.now(UTC).isoformat()
        deleted = 0
        updated = 0
        for row in rows:
            doc_ids: list[str] = list(json.loads(row["source_doc_ids_json"] or "[]"))
            if doc_id not in doc_ids:
                continue
            remaining = [d for d in doc_ids if d != doc_id]
            if not remaining:
                self.conn.execute(
                    "DELETE FROM ontology_domain_links WHERE id = ?", (row["id"],)
                )
                deleted += 1
            else:
                self.conn.execute(
                    "UPDATE ontology_domain_links SET source_doc_ids_json = ?, updated_at = ? "
                    "WHERE id = ?",
                    (json.dumps(remaining, ensure_ascii=False), now, row["id"]),
                )
                updated += 1
        return {"deleted": deleted, "updated": updated}

    # -- Palantir 动力学层：动作类型（ActionTypes）与函数（Functions） --

    def upsert_action_type(self, action_type: OntologyActionType) -> OntologyActionType:
        now = datetime.now(UTC)
        norm = action_type.model_copy(
            update={
                "api_name": action_type.api_name or action_type.name,
                "display_name": action_type.display_name or action_type.name,
                "updated_at": now,
            }
        )
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO ontology_action_types (
                    name, api_name, display_name, description, target_object_types_json,
                    effect, parameters_json, domain_api_names_json, source_doc_ids_json,
                    version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    api_name=excluded.api_name,
                    display_name=excluded.display_name,
                    description=excluded.description,
                    target_object_types_json=excluded.target_object_types_json,
                    effect=excluded.effect,
                    parameters_json=excluded.parameters_json,
                    domain_api_names_json=excluded.domain_api_names_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    norm.name,
                    norm.api_name,
                    norm.display_name,
                    norm.description,
                    json.dumps(norm.target_object_types, ensure_ascii=False),
                    norm.effect,
                    json.dumps([p.model_dump() for p in norm.parameters], ensure_ascii=False),
                    json.dumps(norm.domain_api_names, ensure_ascii=False),
                    json.dumps(norm.source_doc_ids, ensure_ascii=False),
                    int(norm.version),
                    norm.created_at.isoformat(),
                    norm.updated_at.isoformat(),
                ),
            )
        return norm

    def get_action_type(self, name: str) -> OntologyActionType | None:
        key = (name or "").strip()
        if not key:
            return None
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM ontology_action_types WHERE name = ? OR api_name = ? LIMIT 1",
                (key, key),
            ).fetchone()
        return _row_to_ontology_action_type(row) if row else None

    def list_action_types(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyActionType]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM ontology_action_types ORDER BY name ASC"
            ).fetchall()
        items = [_row_to_ontology_action_type(r) for r in rows]
        if domain and domain.strip():
            dom = domain.strip().lower()
            items = [it for it in items if any(d.lower() == dom for d in it.domain_api_names)]
        if document_id and document_id.strip():
            did = document_id.strip()
            items = [it for it in items if did in it.source_doc_ids]
        return items

    def _cleanup_action_types_for_document_unlocked(self, doc_id: str) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT name, source_doc_ids_json FROM ontology_action_types"
        ).fetchall()
        now = datetime.now(UTC).isoformat()
        deleted = 0
        updated = 0
        for row in rows:
            doc_ids: list[str] = list(json.loads(row["source_doc_ids_json"] or "[]"))
            if doc_id not in doc_ids:
                continue
            remaining = [d for d in doc_ids if d != doc_id]
            if not remaining:
                self.conn.execute(
                    "DELETE FROM ontology_action_types WHERE name = ?", (row["name"],)
                )
                deleted += 1
            else:
                self.conn.execute(
                    "UPDATE ontology_action_types SET source_doc_ids_json = ?, updated_at = ? "
                    "WHERE name = ?",
                    (json.dumps(remaining, ensure_ascii=False), now, row["name"]),
                )
                updated += 1
        return {"deleted": deleted, "updated": updated}

    def upsert_function(self, func: OntologyFunction) -> OntologyFunction:
        now = datetime.now(UTC)
        norm = func.model_copy(
            update={
                "api_name": func.api_name or func.name,
                "display_name": func.display_name or func.name,
                "updated_at": now,
            }
        )
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO ontology_functions (
                    name, api_name, display_name, description, input_types_json,
                    output_type, domain_api_names_json, source_doc_ids_json,
                    version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    api_name=excluded.api_name,
                    display_name=excluded.display_name,
                    description=excluded.description,
                    input_types_json=excluded.input_types_json,
                    output_type=excluded.output_type,
                    domain_api_names_json=excluded.domain_api_names_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    norm.name,
                    norm.api_name,
                    norm.display_name,
                    norm.description,
                    json.dumps(norm.input_types, ensure_ascii=False),
                    norm.output_type,
                    json.dumps(norm.domain_api_names, ensure_ascii=False),
                    json.dumps(norm.source_doc_ids, ensure_ascii=False),
                    int(norm.version),
                    norm.created_at.isoformat(),
                    norm.updated_at.isoformat(),
                ),
            )
        return norm

    def get_function(self, name: str) -> OntologyFunction | None:
        key = (name or "").strip()
        if not key:
            return None
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM ontology_functions WHERE name = ? OR api_name = ? LIMIT 1",
                (key, key),
            ).fetchone()
        return _row_to_ontology_function(row) if row else None

    def list_functions(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyFunction]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM ontology_functions ORDER BY name ASC"
            ).fetchall()
        items = [_row_to_ontology_function(r) for r in rows]
        if domain and domain.strip():
            dom = domain.strip().lower()
            items = [it for it in items if any(d.lower() == dom for d in it.domain_api_names)]
        if document_id and document_id.strip():
            did = document_id.strip()
            items = [it for it in items if did in it.source_doc_ids]
        return items

    def _cleanup_functions_for_document_unlocked(self, doc_id: str) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT name, source_doc_ids_json FROM ontology_functions"
        ).fetchall()
        now = datetime.now(UTC).isoformat()
        deleted = 0
        updated = 0
        for row in rows:
            doc_ids: list[str] = list(json.loads(row["source_doc_ids_json"] or "[]"))
            if doc_id not in doc_ids:
                continue
            remaining = [d for d in doc_ids if d != doc_id]
            if not remaining:
                self.conn.execute(
                    "DELETE FROM ontology_functions WHERE name = ?", (row["name"],)
                )
                deleted += 1
            else:
                self.conn.execute(
                    "UPDATE ontology_functions SET source_doc_ids_json = ?, updated_at = ? "
                    "WHERE name = ?",
                    (json.dumps(remaining, ensure_ascii=False), now, row["name"]),
                )
                updated += 1
        return {"deleted": deleted, "updated": updated}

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

    # -- Google Drive Folder Sync --

    def upsert_drive_watch(self, config: DriveWatchConfig) -> DriveWatchConfig:
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO drive_watch_configs (
                    id, name, folder_ref, resolved_folder_id, folder_url, provider,
                    include_subfolders, allowed_extensions_json, default_domain,
                    default_tags_json, auto_process_mode, poll_interval_seconds,
                    compile_wiki, retract_on_remote_delete, enabled,
                    last_scanned_at, last_synced_at, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    folder_ref=excluded.folder_ref,
                    resolved_folder_id=excluded.resolved_folder_id,
                    folder_url=excluded.folder_url,
                    provider=excluded.provider,
                    include_subfolders=excluded.include_subfolders,
                    allowed_extensions_json=excluded.allowed_extensions_json,
                    default_domain=excluded.default_domain,
                    default_tags_json=excluded.default_tags_json,
                    auto_process_mode=excluded.auto_process_mode,
                    poll_interval_seconds=excluded.poll_interval_seconds,
                    compile_wiki=excluded.compile_wiki,
                    retract_on_remote_delete=excluded.retract_on_remote_delete,
                    enabled=excluded.enabled,
                    last_scanned_at=excluded.last_scanned_at,
                    last_synced_at=excluded.last_synced_at,
                    last_error=excluded.last_error,
                    updated_at=excluded.updated_at
                """,
                (
                    config.id,
                    config.name,
                    config.folder_ref,
                    config.resolved_folder_id,
                    config.folder_url,
                    config.provider,
                    int(config.include_subfolders),
                    json.dumps(config.allowed_extensions, ensure_ascii=False),
                    config.default_domain,
                    json.dumps(config.default_tags, ensure_ascii=False),
                    config.auto_process_mode,
                    config.poll_interval_seconds,
                    int(config.compile_wiki),
                    int(config.retract_on_remote_delete),
                    int(config.enabled),
                    config.last_scanned_at.isoformat() if config.last_scanned_at else None,
                    config.last_synced_at.isoformat() if config.last_synced_at else None,
                    config.last_error,
                    config.created_at.isoformat(),
                    config.updated_at.isoformat(),
                ),
            )
        return self.get_drive_watch(config.id) or config

    def get_drive_watch(self, watch_id: str) -> DriveWatchConfig | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM drive_watch_configs WHERE id = ?", (watch_id,)
            ).fetchone()
        return _row_to_drive_watch(row) if row else None

    def list_drive_watches(self, enabled_only: bool = False) -> list[DriveWatchConfig]:
        where_sql = "WHERE enabled = 1" if enabled_only else ""
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM drive_watch_configs {where_sql} ORDER BY created_at ASC, name ASC"
            ).fetchall()
        return [_row_to_drive_watch(r) for r in rows]

    def delete_drive_watch(self, watch_id: str) -> bool:
        with self._lock, self.conn:
            cur = self.conn.execute("DELETE FROM drive_watch_configs WHERE id = ?", (watch_id,))
        return cur.rowcount > 0

    def upsert_drive_sync_item(self, item: DriveSyncItem) -> DriveSyncItem:
        summary_payload = dict(item.extracted_summary)
        if item.linkml_artifacts:
            summary_payload["_linkml_artifacts"] = [
                a.model_dump(mode="json") for a in item.linkml_artifacts
            ]
        if item.task_list_status:
            summary_payload["_task_list_status"] = item.task_list_status
        if item.task_list_progress is not None:
            summary_payload["_task_list_progress"] = item.task_list_progress
        if item.task_list_error:
            summary_payload["_task_list_error"] = item.task_list_error
        if item.is_processed_complete or item.task_list_status == "completed":
            summary_payload["_is_processed_complete"] = bool(item.is_processed_complete)

        with self._lock, self.conn:
            existing = self.conn.execute(
                """
                SELECT id FROM drive_sync_items
                WHERE watch_id = ? AND remote_file_id = ?
                """,
                (item.watch_id, item.remote_file_id),
            ).fetchone()
            effective_id = str(existing["id"]) if existing is not None else item.id
            self.conn.execute(
                """
                INSERT INTO drive_sync_items (
                    id, watch_id, remote_file_id, name, rel_path, mime_type,
                    detected_format, size_bytes, remote_checksum, remote_modified_at,
                    remote_version, web_view_link, is_google_workspace_doc,
                    export_mime_type, export_extension, subfolder_tags_json,
                    sync_status, file_role, linkml_artifact_detected,
                    linkml_artifact_files_json, linkml_artifact_remote_ids_json,
                    linkml_completion_source, linkml_artifact_kind,
                    current_stage, document_id, last_run_id,
                    last_processed_checksum, last_processed_modified_at,
                    last_processed_at, extracted_summary_json, last_error,
                    retry_count, discovered_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(id) DO UPDATE SET
                    watch_id=excluded.watch_id,
                    remote_file_id=excluded.remote_file_id,
                    name=excluded.name,
                    rel_path=excluded.rel_path,
                    mime_type=excluded.mime_type,
                    detected_format=excluded.detected_format,
                    size_bytes=excluded.size_bytes,
                    remote_checksum=excluded.remote_checksum,
                    remote_modified_at=excluded.remote_modified_at,
                    remote_version=excluded.remote_version,
                    web_view_link=excluded.web_view_link,
                    is_google_workspace_doc=excluded.is_google_workspace_doc,
                    export_mime_type=excluded.export_mime_type,
                    export_extension=excluded.export_extension,
                    subfolder_tags_json=excluded.subfolder_tags_json,
                    sync_status=excluded.sync_status,
                    file_role=excluded.file_role,
                    linkml_artifact_detected=excluded.linkml_artifact_detected,
                    linkml_artifact_files_json=excluded.linkml_artifact_files_json,
                    linkml_artifact_remote_ids_json=excluded.linkml_artifact_remote_ids_json,
                    linkml_completion_source=excluded.linkml_completion_source,
                    linkml_artifact_kind=excluded.linkml_artifact_kind,
                    current_stage=excluded.current_stage,
                    document_id=excluded.document_id,
                    last_run_id=excluded.last_run_id,
                    last_processed_checksum=excluded.last_processed_checksum,
                    last_processed_modified_at=excluded.last_processed_modified_at,
                    last_processed_at=excluded.last_processed_at,
                    extracted_summary_json=excluded.extracted_summary_json,
                    last_error=excluded.last_error,
                    retry_count=excluded.retry_count,
                    updated_at=excluded.updated_at
                """,
                (
                    effective_id,
                    item.watch_id,
                    item.remote_file_id,
                    item.name,
                    item.rel_path,
                    item.mime_type,
                    item.detected_format,
                    item.size_bytes,
                    item.remote_checksum,
                    item.remote_modified_at,
                    item.remote_version,
                    item.web_view_link,
                    int(item.is_google_workspace_doc),
                    item.export_mime_type,
                    item.export_extension,
                    json.dumps(item.subfolder_tags, ensure_ascii=False),
                    item.sync_status,
                    item.file_role,
                    int(item.linkml_artifact_detected),
                    json.dumps(item.linkml_artifact_files, ensure_ascii=False),
                    json.dumps(item.linkml_artifact_remote_ids, ensure_ascii=False),
                    item.linkml_completion_source,
                    item.linkml_artifact_kind,
                    item.current_stage,
                    item.document_id,
                    item.last_run_id,
                    item.last_processed_checksum,
                    item.last_processed_modified_at,
                    item.last_processed_at.isoformat() if item.last_processed_at else None,
                    json.dumps(summary_payload, ensure_ascii=False, default=str),
                    item.last_error,
                    item.retry_count,
                    item.discovered_at.isoformat(),
                    item.updated_at.isoformat(),
                ),
            )
        return self.get_drive_sync_item(effective_id) or item.model_copy(
            update={"id": effective_id}
        )

    def get_drive_sync_item(self, item_id: str) -> DriveSyncItem | None:
        with self._lock:
            row = self.conn.execute(
                """
                SELECT i.*, COALESCE(w.name, '') AS watch_name
                FROM drive_sync_items i
                LEFT JOIN drive_watch_configs w ON w.id = i.watch_id
                WHERE i.id = ?
                """,
                (item_id,),
            ).fetchone()
        return _row_to_drive_sync_item(row) if row else None

    def get_drive_sync_item_by_remote(
        self, watch_id: str, remote_file_id: str
    ) -> DriveSyncItem | None:
        with self._lock:
            row = self.conn.execute(
                """
                SELECT i.*, COALESCE(w.name, '') AS watch_name
                FROM drive_sync_items i
                LEFT JOIN drive_watch_configs w ON w.id = i.watch_id
                WHERE i.watch_id = ? AND i.remote_file_id = ?
                """,
                (watch_id, remote_file_id),
            ).fetchone()
        return _row_to_drive_sync_item(row) if row else None

    def list_drive_sync_items(
        self,
        *,
        watch_id: str | None = None,
        statuses: list[str] | None = None,
        query: str | None = None,
        include_artifacts: bool = False,
        limit: int = 500,
    ) -> list[DriveSyncItem]:
        clauses: list[str] = []
        params: list[Any] = []
        if watch_id is not None and watch_id.strip():
            clauses.append("i.watch_id = ?")
            params.append(watch_id.strip())

        raw_statuses = [s.strip() for s in (statuses or []) if s and s.strip()]
        wants_all_with_artifacts = "all_with_artifacts" in raw_statuses
        wants_all_sources = "all" in raw_statuses
        expanded_statuses: list[str] = []
        for status_val in raw_statuses:
            if status_val in {"all", "all_with_artifacts"}:
                continue
            if status_val == "pending":
                expanded_statuses.extend(["pending_new", "pending_updated"])
            else:
                expanded_statuses.append(status_val)
        # Preserve order while deduplicating
        cleaned_statuses = list(dict.fromkeys(expanded_statuses))
        explicit_artifact_request = (
            include_artifacts
            or wants_all_with_artifacts
            or ("linkml_artifact" in cleaned_statuses)
        )

        if cleaned_statuses and not (wants_all_sources or wants_all_with_artifacts):
            placeholders = ",".join("?" for _ in cleaned_statuses)
            if cleaned_statuses == ["linkml_artifact"]:
                clauses.append(
                    "(i.sync_status = 'linkml_artifact' OR i.file_role = 'linkml_artifact')"
                )
            elif "linkml_artifact" in cleaned_statuses:
                clauses.append(
                    f"(i.sync_status IN ({placeholders}) OR i.file_role = 'linkml_artifact')"
                )
                params.extend(cleaned_statuses)
            else:
                clauses.append(f"i.sync_status IN ({placeholders})")
                params.extend(cleaned_statuses)

        if not explicit_artifact_request:
            clauses.append(
                "(i.file_role != 'linkml_artifact' AND i.sync_status != 'linkml_artifact')"
            )

        if query is not None and query.strip():
            like_val = f"%{query.strip().lower()}%"
            clauses.append(
                "("
                "LOWER(i.name) LIKE ? OR LOWER(i.rel_path) LIKE ? OR "
                "LOWER(i.mime_type) LIKE ? OR LOWER(i.subfolder_tags_json) LIKE ? OR "
                "LOWER(COALESCE(w.name, '')) LIKE ? OR LOWER(i.last_error) LIKE ?"
                ")"
            )
            params.extend([like_val] * 6)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT i.*, COALESCE(w.name, '') AS watch_name
                FROM drive_sync_items i
                LEFT JOIN drive_watch_configs w ON w.id = i.watch_id
                {where_sql}
                ORDER BY
                    CASE i.sync_status
                        WHEN 'processing' THEN 0
                        WHEN 'queued' THEN 1
                        WHEN 'pending_updated' THEN 2
                        WHEN 'pending_new' THEN 3
                        WHEN 'failed' THEN 4
                        WHEN 'linkml_completed' THEN 5
                        WHEN 'processed' THEN 6
                        WHEN 'missing_remote' THEN 7
                        WHEN 'ignored' THEN 8
                        WHEN 'linkml_artifact' THEN 9
                        ELSE 10
                    END ASC,
                    i.updated_at DESC,
                    i.rel_path ASC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [_row_to_drive_sync_item(r) for r in rows]

    def count_drive_sync_items_by_status(
        self, watch_id: str | None = None
    ) -> dict[str, int]:
        params: list[Any] = []
        where_sql = ""
        if watch_id is not None and watch_id.strip():
            where_sql = "WHERE watch_id = ?"
            params.append(watch_id.strip())
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT
                    CASE
                        WHEN file_role = 'linkml_artifact' THEN 'linkml_artifact'
                        ELSE sync_status
                    END AS effective_status,
                    COUNT(*) AS cnt
                FROM drive_sync_items
                {where_sql}
                GROUP BY effective_status
                """,
                tuple(params),
            ).fetchall()
        return {str(r["effective_status"]): int(r["cnt"]) for r in rows}

    def get_drive_sync_counts(self, watch_id: str | None = None) -> DriveSyncCounts:
        """Compute aggregated DriveSyncCounts where pending_total excludes artifacts/completed."""
        raw = self.count_drive_sync_items_by_status(watch_id=watch_id)
        pending_new = int(raw.get("pending_new", 0))
        pending_updated = int(raw.get("pending_updated", 0))
        queued = int(raw.get("queued", 0))
        processing = int(raw.get("processing", 0))
        linkml_completed = int(raw.get("linkml_completed", 0))
        linkml_artifacts = int(raw.get("linkml_artifact", 0))
        processed = int(raw.get("processed", 0))
        failed = int(raw.get("failed", 0))
        ignored = int(raw.get("ignored", 0))
        missing_remote = int(raw.get("missing_remote", 0))
        total_sources = (
            pending_new
            + pending_updated
            + queued
            + processing
            + linkml_completed
            + processed
            + failed
            + ignored
            + missing_remote
        )
        return DriveSyncCounts(
            total=total_sources,
            pending_new=pending_new,
            pending_updated=pending_updated,
            queued=queued,
            processing=processing,
            linkml_completed=linkml_completed,
            linkml_artifacts=linkml_artifacts,
            processed=processed,
            failed=failed,
            ignored=ignored,
            missing_remote=missing_remote,
            pending_total=pending_new + pending_updated,
        )

    def detach_deleted_document_from_drive_items(self, doc_id: str) -> int:
        now = datetime.now(UTC).isoformat()
        with self._lock, self.conn:
            cur = self.conn.execute(
                """
                UPDATE drive_sync_items
                SET sync_status = 'pending_new',
                    current_stage = '',
                    document_id = NULL,
                    last_processed_checksum = '',
                    last_processed_modified_at = '',
                    last_processed_at = NULL,
                    extracted_summary_json = '{}',
                    updated_at = ?
                WHERE document_id = ?
                  AND file_role != 'linkml_artifact'
                """,
                (now, doc_id),
            )
        return int(cur.rowcount)

    def upsert_drive_sync_job(self, job: DriveSyncJob) -> DriveSyncJob:
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO drive_sync_jobs (
                    id, watch_id, trigger, status, total_items, completed_items,
                    failed_items, skipped_items, current_item_id, current_item_name,
                    current_stage, ontology_revision_before, ontology_revision_after,
                    item_results_json, error, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    watch_id=excluded.watch_id,
                    trigger=excluded.trigger,
                    status=excluded.status,
                    total_items=excluded.total_items,
                    completed_items=excluded.completed_items,
                    failed_items=excluded.failed_items,
                    skipped_items=excluded.skipped_items,
                    current_item_id=excluded.current_item_id,
                    current_item_name=excluded.current_item_name,
                    current_stage=excluded.current_stage,
                    ontology_revision_before=excluded.ontology_revision_before,
                    ontology_revision_after=excluded.ontology_revision_after,
                    item_results_json=excluded.item_results_json,
                    error=excluded.error,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at
                """,
                (
                    job.id,
                    job.watch_id,
                    job.trigger,
                    job.status,
                    job.total_items,
                    job.completed_items,
                    job.failed_items,
                    job.skipped_items,
                    job.current_item_id,
                    job.current_item_name,
                    job.current_stage,
                    job.ontology_revision_before,
                    job.ontology_revision_after,
                    json.dumps(job.item_results, ensure_ascii=False, default=str),
                    job.error,
                    job.started_at.isoformat(),
                    job.finished_at.isoformat() if job.finished_at else None,
                ),
            )
        return self.get_drive_sync_job(job.id) or job

    def get_drive_sync_job(self, job_id: str) -> DriveSyncJob | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM drive_sync_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return _row_to_drive_sync_job(row) if row else None

    def list_drive_sync_jobs(
        self,
        *,
        watch_id: str | None = None,
        status: str | None = None,
        limit: int = 30,
    ) -> list[DriveSyncJob]:
        clauses: list[str] = []
        params: list[Any] = []
        if watch_id is not None and watch_id.strip():
            clauses.append("watch_id = ?")
            params.append(watch_id.strip())
        if status is not None and status.strip():
            clauses.append("status = ?")
            params.append(status.strip())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT * FROM drive_sync_jobs
                {where_sql}
                ORDER BY started_at DESC, rowid DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [_row_to_drive_sync_job(r) for r in rows]

