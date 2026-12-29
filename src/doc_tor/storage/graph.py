"""SQLite-persisted ontology graph store with NetworkX traversal."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from typing import Any

import networkx as nx

from doc_tor.models.document import utc_now
from doc_tor.models.ontology import (
    BusinessDomain,
    DocumentDomainLink,
    EntityInstance,
    LinkTypeDefinition,
    OntologyConstraint,
    OntologyEvolutionEvent,
    OntologyRule,
    OntologyType,
    PropertySpec,
    RelationLink,
)
from doc_tor.storage.database import Database


def normalize_entity_name(name: str) -> str:
    """Normalize an entity name for deduplication and matching."""
    return " ".join(name.strip().lower().split())


def _merge_unique(existing: list[str], additions: list[str]) -> list[str]:
    seen = set(existing)
    merged = list(existing)
    for item in additions:
        if item and item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


def _row_to_type(row: sqlite3.Row) -> OntologyType:
    keys = row.keys()
    props = [PropertySpec.model_validate(p) for p in json.loads(row["properties_json"])]
    name = str(row["name"])
    api_name = str(row["api_name"]) if "api_name" in keys and row["api_name"] else name
    display_name = (
        str(row["display_name"]) if "display_name" in keys and row["display_name"] else name
    )
    updated_raw = str(row["updated_at"]) if "updated_at" in keys and row["updated_at"] else ""
    return OntologyType(
        name=name,
        api_name=api_name,
        display_name=display_name,
        description=row["description"],
        primary_key=(
            str(row["primary_key"]) if "primary_key" in keys and row["primary_key"] else "id"
        ),
        title_property=(
            str(row["title_property"])
            if "title_property" in keys and row["title_property"]
            else "name"
        ),
        properties=props,
        allowed_relations=json.loads(row["allowed_relations_json"]),
        domain_api_names=(
            json.loads(row["domain_api_names_json"])
            if "domain_api_names_json" in keys and row["domain_api_names_json"]
            else []
        ),
        source_doc_ids=(
            json.loads(row["source_doc_ids_json"])
            if "source_doc_ids_json" in keys and row["source_doc_ids_json"]
            else []
        ),
        status=str(row["status"]) if "status" in keys and row["status"] else "active",
        locked=bool(row["locked"]) if "locked" in keys else False,
        version=int(row["version"]) if "version" in keys and row["version"] else 1,
        updated_at=datetime.fromisoformat(updated_raw) if updated_raw else utc_now(),
    )


def _row_to_domain(row: sqlite3.Row) -> BusinessDomain:
    return BusinessDomain(
        api_name=row["api_name"],
        display_name=row["display_name"],
        description=row["description"],
        keywords=json.loads(row["keywords_json"]),
        source_doc_ids=json.loads(row["source_doc_ids_json"]),
        object_types=json.loads(row["object_types_json"]),
        link_types=json.loads(row["link_types_json"]),
        locked=bool(row["locked"]),
        version=int(row["version"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_document_domain(row: sqlite3.Row) -> DocumentDomainLink:
    return DocumentDomainLink(
        document_id=row["document_id"],
        domain_api_name=row["domain_api_name"],
        confidence=float(row["confidence"]),
        assigned_by=row["assigned_by"],
        locked=bool(row["locked"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_link_type(row: sqlite3.Row) -> LinkTypeDefinition:
    return LinkTypeDefinition(
        api_name=row["api_name"],
        display_name=row["display_name"] or row["api_name"],
        description=row["description"],
        source_object_types=json.loads(row["source_object_types_json"]),
        target_object_types=json.loads(row["target_object_types_json"]),
        cardinality=row["cardinality"] or "MANY_TO_MANY",
        allowed_statuses=json.loads(row["allowed_statuses_json"]),
        domain_api_names=json.loads(row["domain_api_names_json"]),
        source_doc_ids=json.loads(row["source_doc_ids_json"]),
        locked=bool(row["locked"]),
        version=int(row["version"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_evolution_event(row: sqlite3.Row) -> OntologyEvolutionEvent:
    return OntologyEvolutionEvent(
        id=row["id"],
        schema_version=int(row["schema_version"]),
        trigger=row["trigger"],
        document_id=row["document_id"],
        document_title=row["document_title"],
        domain_api_name=row["domain_api_name"],
        event_type=row["event_type"],
        target_api_name=row["target_api_name"],
        summary=row["summary"],
        diff=json.loads(row["diff_json"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _row_to_entity(row: sqlite3.Row) -> EntityInstance:
    keys = row.keys()
    canonical = (
        str(row["canonical_key"])
        if "canonical_key" in keys and row["canonical_key"]
        else str(row["normalized_name"])
    )
    scope = str(row["scope"]) if "scope" in keys and row["scope"] else "global"
    return EntityInstance(
        id=row["id"],
        name=row["name"],
        entity_type=row["entity_type"],
        canonical_key=canonical,
        scope=scope,
        aliases=json.loads(row["aliases_json"]),
        properties=json.loads(row["properties_json"]),
        summary=row["summary"],
        source_doc_ids=json.loads(row["source_doc_ids_json"]),
        source_chunk_ids=json.loads(row["source_chunk_ids_json"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_link(row: sqlite3.Row) -> RelationLink:
    keys = row.keys()
    status = str(row["status"]) if "status" in keys and row["status"] else "active"
    condition = str(row["condition"]) if "condition" in keys and row["condition"] else ""
    excerpt = (
        str(row["evidence_excerpt"])
        if "evidence_excerpt" in keys and row["evidence_excerpt"]
        else ""
    )
    return RelationLink(
        id=row["id"],
        source_entity_id=row["source_entity_id"],
        relation_type=row["relation_type"],
        target_entity_id=row["target_entity_id"],
        status=status,
        condition=condition,
        evidence_excerpt=excerpt,
        properties=json.loads(row["properties_json"]),
        weight=float(row["weight"]),
        evidence_chunk_id=row["evidence_chunk_id"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _row_to_rule(row: sqlite3.Row) -> OntologyRule:
    return OntologyRule(
        id=row["id"],
        document_id=row["document_id"],
        name=row["name"],
        rule_type=row["rule_type"],
        modality=row["modality"],
        status=row["status"],
        condition=row["condition"],
        action=row["action"],
        subject_entities=json.loads(row["subject_entities_json"]),
        evidence_chunk_id=row["evidence_chunk_id"],
        evidence_excerpt=row["evidence_excerpt"],
        confidence=float(row["confidence"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _row_to_constraint(row: sqlite3.Row) -> OntologyConstraint:
    return OntologyConstraint(
        id=row["id"],
        document_id=row["document_id"],
        name=row["name"],
        constraint_type=row["constraint_type"],
        target_entity=row["target_entity"],
        target_property=row["target_property"],
        operator=row["operator"],
        value=row["value"],
        expression=row["expression"],
        severity=row["severity"],
        status=row["status"],
        evidence_chunk_id=row["evidence_chunk_id"],
        evidence_excerpt=row["evidence_excerpt"],
        confidence=float(row["confidence"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


class OntologyGraphStore:
    """Persistent ontology schema, entity instances, and directed typed relation links."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._cached_graph: nx.MultiDiGraph | None = None
        self._cached_undirected: nx.Graph | None = None
        self._cached_entities: list[EntityInstance] | None = None
        self._cache_version: int = 0
        self._graph_rebuilds: int = 0

    @property
    def cache_version(self) -> int:
        with self.db.lock:
            return self._cache_version

    @property
    def graph_rebuilds(self) -> int:
        with self.db.lock:
            return self._graph_rebuilds

    def _invalidate_cache(self) -> None:
        self._cached_graph = None
        self._cached_undirected = None
        self._cached_entities = None
        self._cache_version += 1

    def _ensure_graph_cache(
        self,
    ) -> tuple[nx.MultiDiGraph, nx.Graph, list[EntityInstance]]:
        if (
            self._cached_graph is None
            or self._cached_undirected is None
            or self._cached_entities is None
        ):
            entities = self.list_entities()
            links = self.list_links()
            graph = nx.MultiDiGraph()
            undirected = nx.Graph()
            for entity in entities:
                graph.add_node(entity.id, entity=entity)
                undirected.add_node(entity.id)
            for link in links:
                graph.add_edge(
                    link.source_entity_id,
                    link.target_entity_id,
                    key=link.relation_type,
                    link=link,
                    relation_type=link.relation_type,
                    weight=link.weight,
                )
                undirected.add_edge(link.source_entity_id, link.target_entity_id)
            self._cached_entities = entities
            self._cached_graph = graph
            self._cached_undirected = undirected
            self._graph_rebuilds += 1
        return self._cached_graph, self._cached_undirected, self._cached_entities

    # -- Ontology Types --

    def upsert_type(self, ontology_type: OntologyType) -> OntologyType:
        now = utc_now()
        normalized = ontology_type.model_copy(
            update={
                "api_name": ontology_type.api_name or ontology_type.name,
                "display_name": ontology_type.display_name or ontology_type.name,
                "updated_at": now,
            }
        )
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_types (
                    name, api_name, display_name, description, primary_key, title_property,
                    properties_json, allowed_relations_json, domain_api_names_json,
                    source_doc_ids_json, status, locked, version, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    api_name=excluded.api_name,
                    display_name=excluded.display_name,
                    description=excluded.description,
                    primary_key=excluded.primary_key,
                    title_property=excluded.title_property,
                    properties_json=excluded.properties_json,
                    allowed_relations_json=excluded.allowed_relations_json,
                    domain_api_names_json=excluded.domain_api_names_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    status=excluded.status,
                    locked=excluded.locked,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    normalized.name,
                    normalized.api_name,
                    normalized.display_name,
                    normalized.description,
                    normalized.primary_key,
                    normalized.title_property,
                    json.dumps(
                        [p.model_dump() for p in normalized.properties], ensure_ascii=False
                    ),
                    json.dumps(normalized.allowed_relations, ensure_ascii=False),
                    json.dumps(normalized.domain_api_names, ensure_ascii=False),
                    json.dumps(normalized.source_doc_ids, ensure_ascii=False),
                    normalized.status,
                    1 if normalized.locked else 0,
                    int(normalized.version),
                    normalized.updated_at.isoformat(),
                ),
            )
            self._invalidate_cache()
        return normalized

    def get_type(self, name: str) -> OntologyType | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM ontology_types WHERE name = ? OR api_name = ?",
                (name, name),
            ).fetchone()
        return _row_to_type(row) if row else None

    def list_types(self, domain: str | None = None) -> list[OntologyType]:
        with self.db.lock:
            rows = self.db.conn.execute("SELECT * FROM ontology_types ORDER BY name ASC").fetchall()
        types = [_row_to_type(r) for r in rows]
        if domain:
            return [t for t in types if domain in t.domain_api_names]
        return types

    # -- Dynamic Business Domains --

    def upsert_domain(self, domain: BusinessDomain) -> BusinessDomain:
        now = utc_now()
        updated = domain.model_copy(update={"updated_at": now})
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_domains (
                    api_name, display_name, description, keywords_json,
                    source_doc_ids_json, object_types_json, link_types_json,
                    locked, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(api_name) DO UPDATE SET
                    display_name=excluded.display_name,
                    description=excluded.description,
                    keywords_json=excluded.keywords_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    object_types_json=excluded.object_types_json,
                    link_types_json=excluded.link_types_json,
                    locked=excluded.locked,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    updated.api_name,
                    updated.display_name,
                    updated.description,
                    json.dumps(updated.keywords, ensure_ascii=False),
                    json.dumps(updated.source_doc_ids, ensure_ascii=False),
                    json.dumps(updated.object_types, ensure_ascii=False),
                    json.dumps(updated.link_types, ensure_ascii=False),
                    1 if updated.locked else 0,
                    int(updated.version),
                    updated.created_at.isoformat(),
                    updated.updated_at.isoformat(),
                ),
            )
            self._invalidate_cache()
        return updated

    def get_domain(self, api_name: str) -> BusinessDomain | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM ontology_domains WHERE api_name = ?", (api_name,)
            ).fetchone()
        return _row_to_domain(row) if row else None

    def list_domains(self) -> list[BusinessDomain]:
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM ontology_domains ORDER BY api_name ASC"
            ).fetchall()
        return [_row_to_domain(r) for r in rows]

    def delete_domain(self, api_name: str) -> bool:
        with self.db.lock, self.db.conn:
            cur = self.db.conn.execute(
                "DELETE FROM ontology_domains WHERE api_name = ?", (api_name,)
            )
            deleted = cur.rowcount > 0
            if deleted:
                self._invalidate_cache()
        return deleted

    # -- Document <-> Domain Assignments --

    def set_document_domains(
        self,
        document_id: str,
        assignments: list[DocumentDomainLink],
        *,
        replace_unlocked_only: bool = True,
    ) -> list[DocumentDomainLink]:
        now = utc_now()
        with self.db.lock, self.db.conn:
            if replace_unlocked_only:
                self.db.conn.execute(
                    "DELETE FROM document_domains WHERE document_id = ? AND locked = 0",
                    (document_id,),
                )
            else:
                self.db.conn.execute(
                    "DELETE FROM document_domains WHERE document_id = ?",
                    (document_id,),
                )
            for item in assignments:
                self.db.conn.execute(
                    """
                    INSERT INTO document_domains (
                        document_id, domain_api_name, confidence, assigned_by,
                        locked, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(document_id, domain_api_name) DO UPDATE SET
                        confidence=excluded.confidence,
                        assigned_by=excluded.assigned_by,
                        locked=excluded.locked,
                        updated_at=excluded.updated_at
                    """,
                    (
                        document_id,
                        item.domain_api_name,
                        float(item.confidence),
                        item.assigned_by,
                        1 if item.locked else 0,
                        item.created_at.isoformat(),
                        now.isoformat(),
                    ),
                )
            self._invalidate_cache()
        return self.get_document_domains(document_id)

    def get_document_domains(self, document_id: str) -> list[DocumentDomainLink]:
        with self.db.lock:
            rows = self.db.conn.execute(
                """
                SELECT * FROM document_domains
                WHERE document_id = ?
                ORDER BY confidence DESC, domain_api_name ASC
                """,
                (document_id,),
            ).fetchall()
        return [_row_to_document_domain(r) for r in rows]

    def list_all_document_domains(self) -> list[DocumentDomainLink]:
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM document_domains ORDER BY document_id ASC, confidence DESC"
            ).fetchall()
        return [_row_to_document_domain(r) for r in rows]

    def list_domain_document_ids(self, domain_api_name: str) -> list[str]:
        with self.db.lock:
            rows = self.db.conn.execute(
                """
                SELECT document_id FROM document_domains
                WHERE domain_api_name = ?
                ORDER BY confidence DESC, document_id ASC
                """,
                (domain_api_name,),
            ).fetchall()
        return [str(r["document_id"]) for r in rows]

    def reassign_domain_documents(self, source_domain: str, target_domain: str) -> int:
        """Move all document assignments from source_domain into target_domain."""
        now = utc_now().isoformat()
        with self.db.lock, self.db.conn:
            rows = self.db.conn.execute(
                "SELECT * FROM document_domains WHERE domain_api_name = ?",
                (source_domain,),
            ).fetchall()
            for r in rows:
                self.db.conn.execute(
                    """
                    INSERT INTO document_domains (
                        document_id, domain_api_name, confidence, assigned_by,
                        locked, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(document_id, domain_api_name) DO UPDATE SET
                        confidence=MAX(document_domains.confidence, excluded.confidence),
                        locked=MAX(document_domains.locked, excluded.locked),
                        updated_at=excluded.updated_at
                    """,
                    (
                        r["document_id"],
                        target_domain,
                        float(r["confidence"]),
                        r["assigned_by"],
                        int(r["locked"]),
                        r["created_at"],
                        now,
                    ),
                )
            self.db.conn.execute(
                "DELETE FROM document_domains WHERE domain_api_name = ?",
                (source_domain,),
            )
            self._invalidate_cache()
        return len(rows)

    # -- Dynamic Link Types --

    def upsert_link_type(self, link_type: LinkTypeDefinition) -> LinkTypeDefinition:
        now = utc_now()
        updated = link_type.model_copy(
            update={
                "display_name": link_type.display_name or link_type.api_name,
                "updated_at": now,
            }
        )
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_link_types (
                    api_name, display_name, description,
                    source_object_types_json, target_object_types_json,
                    cardinality, allowed_statuses_json, domain_api_names_json,
                    source_doc_ids_json, locked, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(api_name) DO UPDATE SET
                    display_name=excluded.display_name,
                    description=excluded.description,
                    source_object_types_json=excluded.source_object_types_json,
                    target_object_types_json=excluded.target_object_types_json,
                    cardinality=excluded.cardinality,
                    allowed_statuses_json=excluded.allowed_statuses_json,
                    domain_api_names_json=excluded.domain_api_names_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    locked=excluded.locked,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    updated.api_name,
                    updated.display_name,
                    updated.description,
                    json.dumps(updated.source_object_types, ensure_ascii=False),
                    json.dumps(updated.target_object_types, ensure_ascii=False),
                    updated.cardinality,
                    json.dumps(updated.allowed_statuses, ensure_ascii=False),
                    json.dumps(updated.domain_api_names, ensure_ascii=False),
                    json.dumps(updated.source_doc_ids, ensure_ascii=False),
                    1 if updated.locked else 0,
                    int(updated.version),
                    updated.created_at.isoformat(),
                    updated.updated_at.isoformat(),
                ),
            )
            self._invalidate_cache()
        return updated

    def get_link_type(self, api_name: str) -> LinkTypeDefinition | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM ontology_link_types WHERE api_name = ?",
                (api_name.strip().upper(),),
            ).fetchone()
        return _row_to_link_type(row) if row else None

    def list_link_types(
        self,
        *,
        domain: str | None = None,
        source_type: str | None = None,
        target_type: str | None = None,
    ) -> list[LinkTypeDefinition]:
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM ontology_link_types ORDER BY api_name ASC"
            ).fetchall()
        items = [_row_to_link_type(r) for r in rows]
        if domain:
            items = [lt for lt in items if domain in lt.domain_api_names]
        if source_type:
            items = [lt for lt in items if source_type in lt.source_object_types]
        if target_type:
            items = [lt for lt in items if target_type in lt.target_object_types]
        return items

    def delete_link_type(self, api_name: str) -> bool:
        with self.db.lock, self.db.conn:
            cur = self.db.conn.execute(
                "DELETE FROM ontology_link_types WHERE api_name = ?", (api_name,)
            )
            return cur.rowcount > 0

    # -- Dynamic Ontology Evolution Log & Revision Counter --

    def get_ontology_revision(self) -> int:
        raw = self.db.get_meta("ontology_revision")
        try:
            return int(raw) if raw is not None else 0
        except ValueError:
            return 0

    def bump_ontology_revision(self) -> int:
        with self.db.lock:
            rev = self.get_ontology_revision() + 1
            self.db.set_meta("ontology_revision", str(rev))
            return rev

    def record_evolution_event(self, event: OntologyEvolutionEvent) -> OntologyEvolutionEvent:
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_evolution_events (
                    id, schema_version, trigger, document_id, document_title,
                    domain_api_name, event_type, target_api_name, summary,
                    diff_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    int(event.schema_version),
                    event.trigger,
                    event.document_id,
                    event.document_title,
                    event.domain_api_name,
                    event.event_type,
                    event.target_api_name,
                    event.summary,
                    json.dumps(event.diff, ensure_ascii=False),
                    event.created_at.isoformat(),
                ),
            )
        return event

    def list_evolution_events(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        limit: int = 50,
    ) -> list[OntologyEvolutionEvent]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain:
            clauses.append("domain_api_name = ?")
            params.append(domain)
        if document_id:
            clauses.append("document_id = ?")
            params.append(document_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self.db.lock:
            rows = self.db.conn.execute(
                f"""
                SELECT * FROM ontology_evolution_events
                {where}
                ORDER BY schema_version DESC, created_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [_row_to_evolution_event(r) for r in rows]

    # -- Entity Instances --

    def upsert_entity(self, entity: EntityInstance) -> EntityInstance:
        """Insert entity or merge aliases/properties/sources by (canonical_key, type)."""
        norm = normalize_entity_name(entity.name)
        canonical = normalize_entity_name(entity.canonical_key) if entity.canonical_key else norm
        scope = (entity.scope or "global").strip() or "global"
        now = utc_now()
        with self.db.lock, self.db.conn:
            existing_row = self.db.conn.execute(
                "SELECT * FROM entities WHERE canonical_key = ? AND entity_type = ?",
                (canonical, entity.entity_type),
            ).fetchone()

            if existing_row:
                existing = _row_to_entity(existing_row)
                merged_props = {**existing.properties, **entity.properties}
                merged = existing.model_copy(
                    update={
                        "name": existing.name or entity.name,
                        "canonical_key": canonical,
                        "scope": scope if scope != "global" else existing.scope,
                        "aliases": _merge_unique(existing.aliases, entity.aliases),
                        "properties": merged_props,
                        "summary": entity.summary or existing.summary,
                        "source_doc_ids": _merge_unique(
                            existing.source_doc_ids, entity.source_doc_ids
                        ),
                        "source_chunk_ids": _merge_unique(
                            existing.source_chunk_ids, entity.source_chunk_ids
                        ),
                        "updated_at": now,
                    }
                )
                self.db.conn.execute(
                    """
                    UPDATE entities SET
                        name = ?,
                        normalized_name = ?,
                        scope = ?,
                        aliases_json = ?,
                        properties_json = ?,
                        summary = ?,
                        source_doc_ids_json = ?,
                        source_chunk_ids_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        merged.name,
                        normalize_entity_name(merged.name),
                        merged.scope,
                        json.dumps(merged.aliases, ensure_ascii=False),
                        json.dumps(merged.properties, ensure_ascii=False),
                        merged.summary,
                        json.dumps(merged.source_doc_ids, ensure_ascii=False),
                        json.dumps(merged.source_chunk_ids, ensure_ascii=False),
                        merged.updated_at.isoformat(),
                        merged.id,
                    ),
                )
                self._invalidate_cache()
                return merged

            to_insert = entity.model_copy(
                update={
                    "id": entity.id or str(uuid.uuid4()),
                    "canonical_key": canonical,
                    "scope": scope,
                    "updated_at": now,
                }
            )
            self.db.conn.execute(
                """
                INSERT INTO entities (
                    id, name, normalized_name, canonical_key, scope, entity_type, aliases_json,
                    properties_json, summary, source_doc_ids_json, source_chunk_ids_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    to_insert.id,
                    to_insert.name,
                    norm,
                    canonical,
                    scope,
                    to_insert.entity_type,
                    json.dumps(to_insert.aliases, ensure_ascii=False),
                    json.dumps(to_insert.properties, ensure_ascii=False),
                    to_insert.summary,
                    json.dumps(to_insert.source_doc_ids, ensure_ascii=False),
                    json.dumps(to_insert.source_chunk_ids, ensure_ascii=False),
                    to_insert.created_at.isoformat(),
                    to_insert.updated_at.isoformat(),
                ),
            )
            self._invalidate_cache()
            return to_insert

    def get_entity(self, entity_id: str) -> EntityInstance | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM entities WHERE id = ?", (entity_id,)
            ).fetchone()
        return _row_to_entity(row) if row else None

    def get_entity_by_canonical_key(
        self, canonical_key: str, entity_type: str | None = None
    ) -> EntityInstance | None:
        key = normalize_entity_name(canonical_key)
        with self.db.lock:
            if entity_type:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE canonical_key = ? AND entity_type = ?",
                    (key, entity_type),
                ).fetchone()
            else:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE canonical_key = ? "
                    "ORDER BY updated_at DESC LIMIT 1",
                    (key,),
                ).fetchone()
        return _row_to_entity(row) if row else None

    def get_entity_by_name(
        self, name: str, entity_type: str | None = None
    ) -> EntityInstance | None:
        norm = normalize_entity_name(name)
        with self.db.lock:
            if entity_type:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE (canonical_key = ? OR normalized_name = ?) "
                    "AND entity_type = ? ORDER BY updated_at DESC LIMIT 1",
                    (norm, norm, entity_type),
                ).fetchone()
            else:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE canonical_key = ? OR normalized_name = ? "
                    "ORDER BY updated_at DESC LIMIT 1",
                    (norm, norm),
                ).fetchone()
        return _row_to_entity(row) if row else None

    def list_entities(
        self, entity_type: str | None = None, *, scope: str | None = None
    ) -> list[EntityInstance]:
        clauses: list[str] = []
        params: list[object] = []
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type)
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        sql = "SELECT * FROM entities"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY name ASC"
        with self.db.lock:
            rows = self.db.conn.execute(sql, tuple(params)).fetchall()
        return [_row_to_entity(r) for r in rows]

    def update_entity(
        self,
        entity_id: str,
        *,
        name: str | None = None,
        entity_type: str | None = None,
        aliases: list[str] | None = None,
        properties: dict[str, Any] | None = None,
        summary: str | None = None,
    ) -> EntityInstance | None:
        """Update fields on an entity by ID; raises ValueError on duplicate canonical+type."""
        with self.db.lock, self.db.conn:
            row = self.db.conn.execute(
                "SELECT * FROM entities WHERE id = ?", (entity_id,)
            ).fetchone()
            if row is None:
                return None
            existing = _row_to_entity(row)
            new_name = existing.name if name is None else name.strip()
            if not new_name:
                raise ValueError("Entity name must not be empty")
            new_type = (
                existing.entity_type
                if entity_type is None
                else (entity_type.strip() or existing.entity_type)
            )
            new_norm = normalize_entity_name(new_name)
            old_norm = normalize_entity_name(existing.name)
            new_canonical = (
                new_norm if existing.canonical_key == old_norm else existing.canonical_key
            )
            new_aliases = existing.aliases if aliases is None else list(aliases)
            new_props = existing.properties if properties is None else dict(properties)
            new_summary = existing.summary if summary is None else summary
            updated_at = utc_now()
            try:
                self.db.conn.execute(
                    """
                    UPDATE entities SET
                        name = ?,
                        normalized_name = ?,
                        canonical_key = ?,
                        entity_type = ?,
                        aliases_json = ?,
                        properties_json = ?,
                        summary = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_name,
                        new_norm,
                        new_canonical,
                        new_type,
                        json.dumps(new_aliases, ensure_ascii=False),
                        json.dumps(new_props, ensure_ascii=False),
                        new_summary,
                        updated_at.isoformat(),
                        entity_id,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(
                    f"Entity {new_name!r} of type {new_type!r} already exists"
                ) from exc
            self._invalidate_cache()
            return existing.model_copy(
                update={
                    "name": new_name,
                    "canonical_key": new_canonical,
                    "entity_type": new_type,
                    "aliases": new_aliases,
                    "properties": new_props,
                    "summary": new_summary,
                    "updated_at": updated_at,
                }
            )

    def delete_entity(self, entity_id: str) -> bool:
        with self.db.lock, self.db.conn:
            cur = self.db.conn.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
            deleted = cur.rowcount > 0
            if deleted:
                self._invalidate_cache()
        return deleted

    def delete_entities_by_scope(self, scope: str) -> int:
        """Delete all entities belonging to a repository scope (cascades links)."""
        with self.db.lock, self.db.conn:
            cur = self.db.conn.execute("DELETE FROM entities WHERE scope = ?", (scope,))
            deleted = cur.rowcount
            if deleted:
                self._invalidate_cache()
        return deleted

    # -- Relation Links --

    def add_link(self, link: RelationLink) -> RelationLink:
        """Add or update a directed typed link between two existing entities."""
        with self.db.lock, self.db.conn:
            existing = self.db.conn.execute(
                """
                SELECT * FROM entity_links
                WHERE source_entity_id = ? AND relation_type = ? AND target_entity_id = ?
                """,
                (link.source_entity_id, link.relation_type, link.target_entity_id),
            ).fetchone()

            if existing:
                prev = _row_to_link(existing)
                merged_props = {**prev.properties, **link.properties}
                new_weight = max(prev.weight, link.weight)
                new_evidence = link.evidence_chunk_id or prev.evidence_chunk_id
                new_status = (
                    link.status
                    if (link.status and link.status != "active")
                    else (prev.status or link.status or "active")
                )
                new_condition = link.condition or prev.condition
                new_excerpt = link.evidence_excerpt or prev.evidence_excerpt
                self.db.conn.execute(
                    """
                    UPDATE entity_links
                    SET status = ?, condition = ?, evidence_excerpt = ?,
                        properties_json = ?, weight = ?, evidence_chunk_id = ?
                    WHERE id = ?
                    """,
                    (
                        new_status,
                        new_condition,
                        new_excerpt,
                        json.dumps(merged_props, ensure_ascii=False),
                        new_weight,
                        new_evidence,
                        prev.id,
                    ),
                )
                self._invalidate_cache()
                return prev.model_copy(
                    update={
                        "status": new_status,
                        "condition": new_condition,
                        "evidence_excerpt": new_excerpt,
                        "properties": merged_props,
                        "weight": new_weight,
                        "evidence_chunk_id": new_evidence,
                    }
                )

            to_insert = link.model_copy(update={"id": link.id or str(uuid.uuid4())})
            self.db.conn.execute(
                """
                INSERT INTO entity_links (
                    id, source_entity_id, relation_type, target_entity_id,
                    status, condition, evidence_excerpt,
                    properties_json, weight, evidence_chunk_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    to_insert.id,
                    to_insert.source_entity_id,
                    to_insert.relation_type,
                    to_insert.target_entity_id,
                    to_insert.status or "active",
                    to_insert.condition or "",
                    to_insert.evidence_excerpt or "",
                    json.dumps(to_insert.properties, ensure_ascii=False),
                    to_insert.weight,
                    to_insert.evidence_chunk_id,
                    to_insert.created_at.isoformat(),
                ),
            )
            self._invalidate_cache()
            return to_insert

    # -- Ontology Rules & Constraints --

    def replace_document_rules(
        self, document_id: str, rules: list[OntologyRule]
    ) -> list[OntologyRule]:
        """Atomically replace all extracted rules for a document."""
        stored: list[OntologyRule] = []
        with self.db.lock, self.db.conn:
            self.db.conn.execute("DELETE FROM ontology_rules WHERE document_id = ?", (document_id,))
            for rule in rules:
                item = rule.model_copy(
                    update={"id": rule.id or str(uuid.uuid4()), "document_id": document_id}
                )
                self.db.conn.execute(
                    """
                    INSERT INTO ontology_rules (
                        id, document_id, name, rule_type, modality, status,
                        condition, action, subject_entities_json,
                        evidence_chunk_id, evidence_excerpt, confidence, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        item.document_id,
                        item.name,
                        item.rule_type,
                        item.modality,
                        item.status,
                        item.condition,
                        item.action,
                        json.dumps(item.subject_entities, ensure_ascii=False),
                        item.evidence_chunk_id,
                        item.evidence_excerpt,
                        item.confidence,
                        item.created_at.isoformat(),
                    ),
                )
                stored.append(item)
        return stored

    def list_rules(
        self, document_id: str | None = None, *, status: str | None = None
    ) -> list[OntologyRule]:
        clauses: list[str] = []
        params: list[Any] = []
        if document_id:
            clauses.append("document_id = ?")
            params.append(document_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT * FROM ontology_rules {where} ORDER BY created_at ASC",
                tuple(params),
            ).fetchall()
        return [_row_to_rule(r) for r in rows]

    def replace_document_constraints(
        self, document_id: str, constraints: list[OntologyConstraint]
    ) -> list[OntologyConstraint]:
        """Atomically replace all extracted constraints for a document."""
        stored: list[OntologyConstraint] = []
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                "DELETE FROM ontology_constraints WHERE document_id = ?", (document_id,)
            )
            for cons in constraints:
                item = cons.model_copy(
                    update={"id": cons.id or str(uuid.uuid4()), "document_id": document_id}
                )
                self.db.conn.execute(
                    """
                    INSERT INTO ontology_constraints (
                        id, document_id, name, constraint_type, target_entity,
                        target_property, operator, value, expression,
                        severity, status, evidence_chunk_id, evidence_excerpt,
                        confidence, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        item.document_id,
                        item.name,
                        item.constraint_type,
                        item.target_entity,
                        item.target_property,
                        item.operator,
                        item.value,
                        item.expression,
                        item.severity,
                        item.status,
                        item.evidence_chunk_id,
                        item.evidence_excerpt,
                        item.confidence,
                        item.created_at.isoformat(),
                    ),
                )
                stored.append(item)
        return stored

    def list_constraints(
        self, document_id: str | None = None, *, severity: str | None = None
    ) -> list[OntologyConstraint]:
        clauses: list[str] = []
        params: list[Any] = []
        if document_id:
            clauses.append("document_id = ?")
            params.append(document_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT * FROM ontology_constraints {where} ORDER BY created_at ASC",
                tuple(params),
            ).fetchall()
        return [_row_to_constraint(r) for r in rows]

    def delete_link(self, link_id: str) -> bool:
        with self.db.lock, self.db.conn:
            cur = self.db.conn.execute("DELETE FROM entity_links WHERE id = ?", (link_id,))
            deleted = cur.rowcount > 0
            if deleted:
                self._invalidate_cache()
        return deleted

    def list_links(self, entity_id: str | None = None) -> list[RelationLink]:
        with self.db.lock:
            if entity_id:
                rows = self.db.conn.execute(
                    """
                    SELECT * FROM entity_links
                    WHERE source_entity_id = ? OR target_entity_id = ?
                    ORDER BY created_at ASC
                    """,
                    (entity_id, entity_id),
                ).fetchall()
            else:
                rows = self.db.conn.execute(
                    "SELECT * FROM entity_links ORDER BY created_at ASC"
                ).fetchall()
        return [_row_to_link(r) for r in rows]

    # -- Graph Queries --

    def build_networkx_graph(self) -> nx.MultiDiGraph:
        """Return the cached ontology instance graph as a NetworkX MultiDiGraph."""
        with self.db.lock:
            graph, _, _ = self._ensure_graph_cache()
            return graph

    def get_neighbors(
        self, entity_id: str, depth: int = 1
    ) -> tuple[list[EntityInstance], list[RelationLink]]:
        """Traverse both outgoing and incoming edges up to ``depth`` hops."""
        if depth < 1:
            depth = 1
        with self.db.lock:
            graph, undirected, _ = self._ensure_graph_cache()
            if entity_id not in graph:
                return [], []

            lengths = nx.single_source_shortest_path_length(undirected, entity_id, cutoff=depth)
            neighbor_ids = set(lengths.keys())

            entities = [
                graph.nodes[nid]["entity"]
                for nid in neighbor_ids
                if nid != entity_id and "entity" in graph.nodes[nid]
            ]
            links: list[RelationLink] = []
            for u, v, data in graph.edges(data=True):
                if u in neighbor_ids and v in neighbor_ids and "link" in data:
                    links.append(data["link"])
        return entities, links

    def find_matching_entities(self, query: str, limit: int = 10) -> list[EntityInstance]:
        """Match entities against query by name, canonical_key, alias, summary, or properties."""
        q_lower = query.strip().lower()
        if not q_lower:
            return []
        q_terms = [t for t in q_lower.split() if len(t) >= 2] or [q_lower]

        with self.db.lock:
            _, _, cached_entities = self._ensure_graph_cache()

        scored: list[tuple[float, EntityInstance]] = []
        for entity in cached_entities:
            name_lower = entity.name.lower()
            canonical_lower = entity.canonical_key.lower()
            aliases_lower = [a.lower() for a in entity.aliases]
            props_str = " ".join(f"{k} {v}" for k, v in entity.properties.items()).lower()
            summary_lower = entity.summary.lower()

            score = 0.0
            if name_lower == q_lower or canonical_lower == q_lower:
                score += 5.0
            elif len(name_lower) >= 2 and name_lower in q_lower:
                score += 3.5
            elif len(q_lower) >= 2 and (q_lower in name_lower or q_lower in canonical_lower):
                score += 3.0

            for alias in aliases_lower:
                if alias and (alias in q_lower or q_lower in alias):
                    score += 2.0
                    break

            for term in q_terms:
                if term in name_lower or term in canonical_lower:
                    score += 1.5
                elif term in props_str:
                    score += 0.8
                elif term in summary_lower:
                    score += 0.5

            if score > 0.0:
                scored.append((score, entity))

        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [entity for _, entity in scored[:limit]]

    def remove_document_references(self, doc_id: str) -> None:
        """Detach a deleted document ID from entity provenance lists."""
        with self.db.lock, self.db.conn:
            rows = self.db.conn.execute("SELECT * FROM entities").fetchall()
            changed = False
            for row in rows:
                doc_ids: list[str] = json.loads(row["source_doc_ids_json"])
                if doc_id not in doc_ids:
                    continue
                updated_docs = [d for d in doc_ids if d != doc_id]
                chunk_ids: list[str] = json.loads(row["source_chunk_ids_json"])
                prefix = f"{doc_id}:chunk:"
                updated_chunks = [c for c in chunk_ids if not c.startswith(prefix)]
                self.db.conn.execute(
                    """
                    UPDATE entities
                    SET source_doc_ids_json = ?, source_chunk_ids_json = ?
                    WHERE id = ?
                    """,
                    (
                        json.dumps(updated_docs, ensure_ascii=False),
                        json.dumps(updated_chunks, ensure_ascii=False),
                        row["id"],
                    ),
                )
                changed = True
            if changed:
                self._invalidate_cache()

    def export_graph_dict(self, scope: str | None = None) -> dict[str, Any]:
        """Export ontology schema, entities, and links as a JSON-serializable snapshot dict."""
        types = self.list_types()
        entities = self.list_entities(scope=scope)
        ent_ids = {e.id for e in entities}
        all_links = self.list_links()
        links = (
            [
                lk
                for lk in all_links
                if lk.source_entity_id in ent_ids or lk.target_entity_id in ent_ids
            ]
            if scope
            else all_links
        )
        return {
            "exported_at": utc_now().isoformat(),
            "scope": scope or "all",
            "counts": {
                "types": len(types),
                "entities": len(entities),
                "links": len(links),
            },
            "types": [t.model_dump(mode="json") for t in types],
            "entities": [e.model_dump(mode="json") for e in entities],
            "links": [lk.model_dump(mode="json") for lk in links],
        }

    def raw_count(self, table: str) -> int:
        if table not in {"documents", "chunks", "entities", "entity_links", "ontology_types"}:
            raise ValueError(f"Unsupported table: {table}")
        with self.db.lock:
            row = self.db.conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
        return int(row["cnt"]) if row else 0

    def as_dict(self) -> dict[str, Any]:
        with self.db.lock:
            return {
                "types": len(self.list_types()),
                "entities": len(self.list_entities()),
                "links": len(self.list_links()),
            }
