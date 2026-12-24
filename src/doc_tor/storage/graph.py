"""SQLite-persisted ontology graph store with NetworkX traversal."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from typing import Any

import networkx as nx

from doc_tor.models.document import utc_now
from doc_tor.models.ontology import EntityInstance, OntologyType, PropertySpec, RelationLink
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
    props = [PropertySpec.model_validate(p) for p in json.loads(row["properties_json"])]
    return OntologyType(
        name=row["name"],
        description=row["description"],
        properties=props,
        allowed_relations=json.loads(row["allowed_relations_json"]),
    )


def _row_to_entity(row: sqlite3.Row) -> EntityInstance:
    return EntityInstance(
        id=row["id"],
        name=row["name"],
        entity_type=row["entity_type"],
        aliases=json.loads(row["aliases_json"]),
        properties=json.loads(row["properties_json"]),
        summary=row["summary"],
        source_doc_ids=json.loads(row["source_doc_ids_json"]),
        source_chunk_ids=json.loads(row["source_chunk_ids_json"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_link(row: sqlite3.Row) -> RelationLink:
    return RelationLink(
        id=row["id"],
        source_entity_id=row["source_entity_id"],
        relation_type=row["relation_type"],
        target_entity_id=row["target_entity_id"],
        properties=json.loads(row["properties_json"]),
        weight=float(row["weight"]),
        evidence_chunk_id=row["evidence_chunk_id"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


class OntologyGraphStore:
    """Persistent ontology schema, entity instances, and directed typed relation links."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # -- Ontology Types --

    def upsert_type(self, ontology_type: OntologyType) -> OntologyType:
        with self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_types (
                    name, description, properties_json, allowed_relations_json
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    description=excluded.description,
                    properties_json=excluded.properties_json,
                    allowed_relations_json=excluded.allowed_relations_json
                """,
                (
                    ontology_type.name,
                    ontology_type.description,
                    json.dumps(
                        [p.model_dump() for p in ontology_type.properties], ensure_ascii=False
                    ),
                    json.dumps(ontology_type.allowed_relations, ensure_ascii=False),
                ),
            )
        return ontology_type

    def get_type(self, name: str) -> OntologyType | None:
        row = self.db.conn.execute(
            "SELECT * FROM ontology_types WHERE name = ?", (name,)
        ).fetchone()
        return _row_to_type(row) if row else None

    def list_types(self) -> list[OntologyType]:
        rows = self.db.conn.execute(
            "SELECT * FROM ontology_types ORDER BY name ASC"
        ).fetchall()
        return [_row_to_type(r) for r in rows]

    # -- Entity Instances --

    def upsert_entity(self, entity: EntityInstance) -> EntityInstance:
        """Insert entity or merge aliases/properties/sources with existing (norm_name, type)."""
        norm = normalize_entity_name(entity.name)
        existing_row = self.db.conn.execute(
            "SELECT * FROM entities WHERE normalized_name = ? AND entity_type = ?",
            (norm, entity.entity_type),
        ).fetchone()

        now = utc_now()
        if existing_row:
            existing = _row_to_entity(existing_row)
            merged_props = {**existing.properties, **entity.properties}
            merged = existing.model_copy(
                update={
                    "aliases": _merge_unique(existing.aliases, entity.aliases),
                    "properties": merged_props,
                    "summary": entity.summary or existing.summary,
                    "source_doc_ids": _merge_unique(existing.source_doc_ids, entity.source_doc_ids),
                    "source_chunk_ids": _merge_unique(
                        existing.source_chunk_ids, entity.source_chunk_ids
                    ),
                    "updated_at": now,
                }
            )
            with self.db.conn:
                self.db.conn.execute(
                    """
                    UPDATE entities SET
                        aliases_json = ?,
                        properties_json = ?,
                        summary = ?,
                        source_doc_ids_json = ?,
                        source_chunk_ids_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        json.dumps(merged.aliases, ensure_ascii=False),
                        json.dumps(merged.properties, ensure_ascii=False),
                        merged.summary,
                        json.dumps(merged.source_doc_ids, ensure_ascii=False),
                        json.dumps(merged.source_chunk_ids, ensure_ascii=False),
                        merged.updated_at.isoformat(),
                        merged.id,
                    ),
                )
            return merged

        to_insert = entity.model_copy(
            update={
                "id": entity.id or str(uuid.uuid4()),
                "updated_at": now,
            }
        )
        with self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO entities (
                    id, name, normalized_name, entity_type, aliases_json,
                    properties_json, summary, source_doc_ids_json, source_chunk_ids_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    to_insert.id,
                    to_insert.name,
                    norm,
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
        return to_insert

    def get_entity(self, entity_id: str) -> EntityInstance | None:
        row = self.db.conn.execute(
            "SELECT * FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        return _row_to_entity(row) if row else None

    def get_entity_by_name(
        self, name: str, entity_type: str | None = None
    ) -> EntityInstance | None:
        norm = normalize_entity_name(name)
        if entity_type:
            row = self.db.conn.execute(
                "SELECT * FROM entities WHERE normalized_name = ? AND entity_type = ?",
                (norm, entity_type),
            ).fetchone()
        else:
            row = self.db.conn.execute(
                "SELECT * FROM entities WHERE normalized_name = ? ORDER BY updated_at DESC LIMIT 1",
                (norm,),
            ).fetchone()
        return _row_to_entity(row) if row else None

    def list_entities(self, entity_type: str | None = None) -> list[EntityInstance]:
        if entity_type:
            rows = self.db.conn.execute(
                "SELECT * FROM entities WHERE entity_type = ? ORDER BY name ASC",
                (entity_type,),
            ).fetchall()
        else:
            rows = self.db.conn.execute("SELECT * FROM entities ORDER BY name ASC").fetchall()
        return [_row_to_entity(r) for r in rows]

    def delete_entity(self, entity_id: str) -> bool:
        with self.db.conn:
            cur = self.db.conn.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
        return cur.rowcount > 0

    # -- Relation Links --

    def add_link(self, link: RelationLink) -> RelationLink:
        """Add or update a directed typed link between two existing entities."""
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
            with self.db.conn:
                self.db.conn.execute(
                    """
                    UPDATE entity_links
                    SET properties_json = ?, weight = ?, evidence_chunk_id = ?
                    WHERE id = ?
                    """,
                    (
                        json.dumps(merged_props, ensure_ascii=False),
                        new_weight,
                        new_evidence,
                        prev.id,
                    ),
                )
            return prev.model_copy(
                update={
                    "properties": merged_props,
                    "weight": new_weight,
                    "evidence_chunk_id": new_evidence,
                }
            )

        to_insert = link.model_copy(update={"id": link.id or str(uuid.uuid4())})
        with self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO entity_links (
                    id, source_entity_id, relation_type, target_entity_id,
                    properties_json, weight, evidence_chunk_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    to_insert.id,
                    to_insert.source_entity_id,
                    to_insert.relation_type,
                    to_insert.target_entity_id,
                    json.dumps(to_insert.properties, ensure_ascii=False),
                    to_insert.weight,
                    to_insert.evidence_chunk_id,
                    to_insert.created_at.isoformat(),
                ),
            )
        return to_insert

    def list_links(self, entity_id: str | None = None) -> list[RelationLink]:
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

    def build_networkx_graph(self) -> nx.DiGraph:
        """Load the full ontology instance graph into a NetworkX DiGraph."""
        graph = nx.DiGraph()
        for entity in self.list_entities():
            graph.add_node(entity.id, entity=entity)
        for link in self.list_links():
            graph.add_edge(
                link.source_entity_id,
                link.target_entity_id,
                link=link,
                relation_type=link.relation_type,
                weight=link.weight,
            )
        return graph

    def get_neighbors(
        self, entity_id: str, depth: int = 1
    ) -> tuple[list[EntityInstance], list[RelationLink]]:
        """Traverse both outgoing and incoming edges up to ``depth`` hops."""
        if depth < 1:
            depth = 1
        graph = self.build_networkx_graph()
        if entity_id not in graph:
            return [], []

        undirected = graph.to_undirected()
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
        """Match entities against query by name, alias, summary, or property values."""
        q_lower = query.strip().lower()
        if not q_lower:
            return []
        q_terms = [t for t in q_lower.split() if len(t) >= 2] or [q_lower]

        scored: list[tuple[float, EntityInstance]] = []
        for entity in self.list_entities():
            name_lower = entity.name.lower()
            aliases_lower = [a.lower() for a in entity.aliases]
            props_str = " ".join(f"{k} {v}" for k, v in entity.properties.items()).lower()
            summary_lower = entity.summary.lower()

            score = 0.0
            if name_lower == q_lower:
                score += 5.0
            elif len(name_lower) >= 2 and name_lower in q_lower:
                score += 3.5
            elif len(q_lower) >= 2 and q_lower in name_lower:
                score += 3.0

            for alias in aliases_lower:
                if alias and (alias in q_lower or q_lower in alias):
                    score += 2.0
                    break

            for term in q_terms:
                if term in name_lower:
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
        rows = self.db.conn.execute("SELECT * FROM entities").fetchall()
        with self.db.conn:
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

    def raw_count(self, table: str) -> int:
        if table not in {"documents", "chunks", "entities", "entity_links", "ontology_types"}:
            raise ValueError(f"Unsupported table: {table}")
        row = self.db.conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
        return int(row["cnt"]) if row else 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "types": len(self.list_types()),
            "entities": len(self.list_entities()),
            "links": len(self.list_links()),
        }
