"""High-level OntologyManager coordinating schema, entities, links, and extraction."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from doc_tor.models.document import Chunk, Document
from doc_tor.models.ontology import (
    EntityInstance,
    ExtractionResult,
    OntologyConstraint,
    OntologyRule,
    OntologyType,
    RelationLink,
)
from doc_tor.ontology.dissector import DocumentOntologyDissector
from doc_tor.ontology.extractor import (
    OntologyExtractor,
    find_matching_entity,
    merge_aliases,
    merge_properties,
    merge_summary,
    merge_unique_strings,
)
from doc_tor.ontology.schema import DEFAULT_ONTOLOGY_TYPES
from doc_tor.processing_log import cap_log_items
from doc_tor.storage.graph import OntologyGraphStore


class OntologyManager:
    """Facade over OntologyGraphStore, OntologyExtractor, and DocumentOntologyDissector."""

    def __init__(
        self,
        graph_store: OntologyGraphStore,
        extractor: OntologyExtractor,
        dissector: DocumentOntologyDissector | None = None,
    ) -> None:
        self.graph_store = graph_store
        self.extractor = extractor
        self.dissector = dissector or DocumentOntologyDissector(llm=extractor.llm)

    @property
    def last_extraction_error(self) -> str | None:
        """Return the last LLM extraction error message if fallback occurred."""
        return self.extractor.last_error

    def seed_default_types(self) -> list[OntologyType]:
        """Ensure starter ontology types exist without overwriting user-customized types."""
        seeded: list[OntologyType] = []
        for otype in DEFAULT_ONTOLOGY_TYPES:
            existing = self.graph_store.get_type(otype.name)
            if existing is None:
                self.graph_store.upsert_type(otype)
                seeded.append(otype)
            else:
                seeded.append(existing)
        return seeded

    def seed_code_types(self) -> list[OntologyType]:
        """Ensure Python Code Ontology types exist without overwriting customizations."""
        from doc_tor.code.schema import CODE_ONTOLOGY_TYPES

        seeded: list[OntologyType] = []
        for otype in CODE_ONTOLOGY_TYPES:
            existing = self.graph_store.get_type(otype.name)
            if existing is None:
                self.graph_store.upsert_type(otype)
                seeded.append(otype)
            else:
                seeded.append(existing)
        return seeded

    def register_type(self, ontology_type: OntologyType) -> OntologyType:
        return self.graph_store.upsert_type(ontology_type)

    def get_type(self, name: str) -> OntologyType | None:
        return self.graph_store.get_type(name)

    def list_types(self) -> list[OntologyType]:
        return self.graph_store.list_types()

    def add_entity(
        self,
        name: str,
        entity_type: str = "Concept",
        aliases: list[str] | None = None,
        properties: dict[str, Any] | None = None,
        summary: str = "",
        source_doc_ids: list[str] | None = None,
        source_chunk_ids: list[str] | None = None,
    ) -> EntityInstance:
        entity = EntityInstance(
            id=str(uuid.uuid4()),
            name=name.strip(),
            entity_type=entity_type.strip() or "Concept",
            aliases=list(aliases or []),
            properties=dict(properties or {}),
            summary=summary,
            source_doc_ids=list(source_doc_ids or []),
            source_chunk_ids=list(source_chunk_ids or []),
        )
        return self.graph_store.upsert_entity(entity)

    def upsert_entity(self, entity: EntityInstance) -> EntityInstance:
        return self.graph_store.upsert_entity(entity)

    def get_entity(self, entity_id: str) -> EntityInstance | None:
        return self.graph_store.get_entity(entity_id)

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
        return self.graph_store.update_entity(
            entity_id,
            name=name,
            entity_type=entity_type,
            aliases=aliases,
            properties=properties,
            summary=summary,
        )

    def delete_entity(self, entity_id: str) -> bool:
        return self.graph_store.delete_entity(entity_id)

    def find_entity_by_name(
        self, name: str, entity_type: str | None = None
    ) -> EntityInstance | None:
        return self.graph_store.get_entity_by_name(name, entity_type=entity_type)

    def list_entities(self, entity_type: str | None = None) -> list[EntityInstance]:
        return self.graph_store.list_entities(entity_type=entity_type)

    def add_link(
        self,
        source_entity_id: str,
        relation_type: str,
        target_entity_id: str,
        properties: dict[str, Any] | None = None,
        weight: float = 1.0,
        evidence_chunk_id: str | None = None,
    ) -> RelationLink:
        link = RelationLink(
            id=str(uuid.uuid4()),
            source_entity_id=source_entity_id,
            relation_type=relation_type.strip().upper() or "RELATES_TO",
            target_entity_id=target_entity_id,
            properties=dict(properties or {}),
            weight=weight,
            evidence_chunk_id=evidence_chunk_id,
        )
        return self.graph_store.add_link(link)

    def delete_link(self, link_id: str) -> bool:
        return self.graph_store.delete_link(link_id)

    def list_links(self, entity_id: str | None = None) -> list[RelationLink]:
        return self.graph_store.list_links(entity_id=entity_id)

    def get_neighbors(
        self, entity_id: str, depth: int = 1
    ) -> tuple[list[EntityInstance], list[RelationLink]]:
        return self.graph_store.get_neighbors(entity_id, depth=depth)

    def list_rules(
        self, document_id: str | None = None, *, status: str | None = None
    ) -> list[OntologyRule]:
        return self.graph_store.list_rules(document_id=document_id, status=status)

    def list_constraints(
        self, document_id: str | None = None, *, severity: str | None = None
    ) -> list[OntologyConstraint]:
        return self.graph_store.list_constraints(document_id=document_id, severity=severity)

    def extract_and_store(
        self,
        document: Document,
        chunks: list[Chunk],
        event_logger: Callable[[str, str, str, dict[str, Any]], None] | None = None,
    ) -> ExtractionResult:
        """Extract entities, properties, stateful links, rules & constraints and persist them."""
        raw_result = self.extractor.extract(
            document,
            chunks,
            self.list_types(),
            event_logger=event_logger,
        )
        result = self.dissector.dissect(
            document,
            chunks,
            raw_result.entities,
            raw_result.links,
        )
        existing_entities = self.graph_store.list_entities()
        id_remap: dict[str, str] = {}
        stored_by_id: dict[str, EntityInstance] = {}
        entity_events: list[dict[str, Any]] = []
        created_count = 0
        merged_count = 0

        for entity in result.entities:
            match = find_matching_entity(entity, existing_entities)
            if match is not None:
                merged_aliases = merge_aliases(
                    match.name,
                    match.aliases,
                    [entity.name, *entity.aliases],
                )
                merged_props = merge_properties(match.properties, entity.properties)
                added_aliases = [a for a in merged_aliases if a not in match.aliases]
                added_prop_keys = [
                    k for k, v in merged_props.items() if match.properties.get(k) != v
                ]
                candidate = match.model_copy(
                    update={
                        "aliases": merged_aliases,
                        "properties": merged_props,
                        "summary": merge_summary(match.summary, entity.summary),
                        "source_doc_ids": merge_unique_strings(
                            match.source_doc_ids, entity.source_doc_ids
                        ),
                        "source_chunk_ids": merge_unique_strings(
                            match.source_chunk_ids, entity.source_chunk_ids
                        ),
                    }
                )
                persisted = self.graph_store.upsert_entity(candidate)
                existing_entities[existing_entities.index(match)] = persisted
                merged_count += 1
                entity_events.append(
                    {
                        "action": "merged",
                        "entity_id": persisted.id,
                        "name": persisted.name,
                        "entity_type": persisted.entity_type,
                        "incoming_name": entity.name,
                        "incoming_type": entity.entity_type,
                        "added_aliases": added_aliases,
                        "added_property_keys": added_prop_keys,
                        "properties": persisted.properties,
                        "source_doc_ids": persisted.source_doc_ids,
                        "source_chunk_ids": persisted.source_chunk_ids,
                    }
                )
            else:
                persisted = self.graph_store.upsert_entity(entity)
                existing_entities.append(persisted)
                created_count += 1
                entity_events.append(
                    {
                        "action": "created",
                        "entity_id": persisted.id,
                        "name": persisted.name,
                        "entity_type": persisted.entity_type,
                        "aliases": persisted.aliases,
                        "properties": persisted.properties,
                        "summary": persisted.summary,
                        "source_doc_ids": persisted.source_doc_ids,
                        "source_chunk_ids": persisted.source_chunk_ids,
                    }
                )

            id_remap[entity.id] = persisted.id
            stored_by_id[persisted.id] = persisted

        stored_links: list[RelationLink] = []
        link_events: list[dict[str, Any]] = []
        skipped_links = 0
        for link in result.links:
            src_id = id_remap.get(link.source_entity_id)
            tgt_id = id_remap.get(link.target_entity_id)
            if not src_id or not tgt_id:
                skipped_links += 1
                link_events.append(
                    {
                        "action": "skipped",
                        "reason": "missing_endpoint",
                        "relation_type": link.relation_type,
                        "source_entity_id": link.source_entity_id,
                        "target_entity_id": link.target_entity_id,
                    }
                )
                continue
            if src_id == tgt_id:
                skipped_links += 1
                link_events.append(
                    {
                        "action": "skipped",
                        "reason": "self_loop",
                        "relation_type": link.relation_type,
                        "source_name": stored_by_id[src_id].name,
                        "target_name": stored_by_id[tgt_id].name,
                    }
                )
                continue
            remapped = link.model_copy(
                update={
                    "source_entity_id": src_id,
                    "target_entity_id": tgt_id,
                }
            )
            saved_link = self.graph_store.add_link(remapped)
            stored_links.append(saved_link)
            link_events.append(
                {
                    "action": "stored",
                    "link_id": saved_link.id,
                    "source_name": stored_by_id[src_id].name,
                    "relation_type": saved_link.relation_type,
                    "target_name": stored_by_id[tgt_id].name,
                    "status": saved_link.status,
                    "condition": saved_link.condition,
                    "weight": saved_link.weight,
                    "evidence_chunk_id": saved_link.evidence_chunk_id,
                }
            )

        stored_rules = self.graph_store.replace_document_rules(document.id, result.rules)
        stored_constraints = self.graph_store.replace_document_constraints(
            document.id, result.constraints
        )

        if event_logger is not None:
            ent_items, ent_truncated = cap_log_items(entity_events)
            link_items, link_truncated = cap_log_items(link_events)
            link_status_counts: dict[str, int] = {}
            for lk in stored_links:
                link_status_counts[lk.status] = link_status_counts.get(lk.status, 0) + 1
            event_logger(
                "ontology_store",
                "info",
                (
                    f"Stored ontology instances: {created_count} created, "
                    f"{merged_count} merged; {len(stored_links)} link(s) stored, "
                    f"{skipped_links} skipped; {len(stored_rules)} rule(s), "
                    f"{len(stored_constraints)} constraint(s)."
                ),
                {
                    "entities_created": created_count,
                    "entities_merged": merged_count,
                    "links_stored": len(stored_links),
                    "links_skipped": skipped_links,
                    "link_status_counts": link_status_counts,
                    "rules_stored": len(stored_rules),
                    "constraints_stored": len(stored_constraints),
                    "entity_events": ent_items,
                    "entity_events_truncated": ent_truncated,
                    "link_events": link_items,
                    "link_events_truncated": link_truncated,
                },
            )
            rules_capped, rules_truncated = cap_log_items(
                [r.model_dump(mode="json") for r in stored_rules], limit=30
            )
            cons_capped, cons_truncated = cap_log_items(
                [c.model_dump(mode="json") for c in stored_constraints], limit=30
            )
            event_logger(
                "ontology_dissect",
                "info",
                (
                    f"Dissected document anatomy: {len(stored_rules)} rule(s), "
                    f"{len(stored_constraints)} constraint(s), "
                    f"link states={link_status_counts}."
                ),
                {
                    "link_status_counts": link_status_counts,
                    "rule_count": len(stored_rules),
                    "constraint_count": len(stored_constraints),
                    "rules": rules_capped,
                    "rules_truncated": rules_truncated,
                    "constraints": cons_capped,
                    "constraints_truncated": cons_truncated,
                },
            )

        return ExtractionResult(
            entities=list(stored_by_id.values()),
            links=stored_links,
            rules=stored_rules,
            constraints=stored_constraints,
        )
