"""High-level OntologyManager coordinating schema, entities, links, and extraction."""

from __future__ import annotations

import uuid
from typing import Any

from doc_tor.models.document import Chunk, Document
from doc_tor.models.ontology import EntityInstance, ExtractionResult, OntologyType, RelationLink
from doc_tor.ontology.extractor import (
    OntologyExtractor,
    find_matching_entity,
    merge_aliases,
    merge_properties,
    merge_summary,
    merge_unique_strings,
)
from doc_tor.ontology.schema import DEFAULT_ONTOLOGY_TYPES
from doc_tor.storage.graph import OntologyGraphStore


class OntologyManager:
    """Facade over OntologyGraphStore and OntologyExtractor."""

    def __init__(
        self,
        graph_store: OntologyGraphStore,
        extractor: OntologyExtractor,
    ) -> None:
        self.graph_store = graph_store
        self.extractor = extractor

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

    def extract_and_store(self, document: Document, chunks: list[Chunk]) -> ExtractionResult:
        """Extract entities/properties/links for a document and persist merged graph state."""
        result = self.extractor.extract(document, chunks, self.list_types())
        existing_entities = self.graph_store.list_entities()
        id_remap: dict[str, str] = {}
        stored_by_id: dict[str, EntityInstance] = {}

        for entity in result.entities:
            match = find_matching_entity(entity, existing_entities)
            if match is not None:
                candidate = match.model_copy(
                    update={
                        "aliases": merge_aliases(
                            match.name,
                            match.aliases,
                            [entity.name, *entity.aliases],
                        ),
                        "properties": merge_properties(match.properties, entity.properties),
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
            else:
                persisted = self.graph_store.upsert_entity(entity)
                existing_entities.append(persisted)

            id_remap[entity.id] = persisted.id
            stored_by_id[persisted.id] = persisted

        stored_links: list[RelationLink] = []
        for link in result.links:
            src_id = id_remap.get(link.source_entity_id)
            tgt_id = id_remap.get(link.target_entity_id)
            if not src_id or not tgt_id or src_id == tgt_id:
                continue
            remapped = link.model_copy(
                update={
                    "source_entity_id": src_id,
                    "target_entity_id": tgt_id,
                }
            )
            stored_links.append(self.graph_store.add_link(remapped))

        return ExtractionResult(entities=list(stored_by_id.values()), links=stored_links)
