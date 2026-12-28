"""Ontology schema, entity instance, and relation link models."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from doc_tor.models.document import utc_now


class PropertySpec(BaseModel):
    """Definition of a property on an ontology entity type."""

    name: str
    value_type: str = "string"
    description: str = ""
    required: bool = False


class OntologyType(BaseModel):
    """Schema definition for an ontology entity class/type."""

    name: str
    description: str = ""
    properties: list[PropertySpec] = Field(default_factory=list)
    allowed_relations: list[str] = Field(default_factory=list)


class EntityInstance(BaseModel):
    """Concrete entity instance extracted or added to the ontology graph."""

    id: str
    name: str
    entity_type: str
    canonical_key: str = ""
    scope: str = "global"
    aliases: list[str] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    source_doc_ids: list[str] = Field(default_factory=list)
    source_chunk_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class RelationLink(BaseModel):
    """Typed directed link between two entity instances."""

    id: str
    source_entity_id: str
    relation_type: str
    target_entity_id: str
    properties: dict[str, Any] = Field(default_factory=dict)
    weight: float = 1.0
    evidence_chunk_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class ExtractionResult(BaseModel):
    """Result returned by ontology extraction for a document."""

    entities: list[EntityInstance] = Field(default_factory=list)
    links: list[RelationLink] = Field(default_factory=list)
