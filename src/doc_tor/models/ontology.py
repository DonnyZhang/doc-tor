"""Ontology schema, entity instance, stateful link, rule, and constraint models."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from doc_tor.models.document import utc_now


class LinkStatus(StrEnum):
    """Lifecycle or enforcement state of a directed relation link."""

    ACTIVE = "active"
    REQUIRED = "required"
    CONDITIONAL = "conditional"
    PROHIBITED = "prohibited"
    DEPRECATED = "deprecated"
    PLANNED = "planned"
    INACTIVE = "inactive"
    UNKNOWN = "unknown"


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
    """Typed directed link between two entity instances with explicit lifecycle state."""

    id: str
    source_entity_id: str
    relation_type: str
    target_entity_id: str
    status: str = LinkStatus.ACTIVE.value
    condition: str = ""
    evidence_excerpt: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)
    weight: float = 1.0
    evidence_chunk_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class OntologyRule(BaseModel):
    """Structured business, workflow, validation, or policy rule extracted from text."""

    id: str
    document_id: str
    name: str
    rule_type: str = "business_rule"
    modality: str = "must"  # must | must_not | should | may | if_then | state_transition
    status: str = "active"  # active | conditional | deprecated | draft | planned
    condition: str = ""
    action: str = ""
    subject_entities: list[str] = Field(default_factory=list)
    evidence_chunk_id: str | None = None
    evidence_excerpt: str = ""
    confidence: float = 0.8
    created_at: datetime = Field(default_factory=utc_now)


class OntologyConstraint(BaseModel):
    """Structured threshold, range, temporal, uniqueness, enum, or prohibition constraint."""

    id: str
    document_id: str
    name: str
    constraint_type: str = "threshold"
    target_entity: str = ""
    target_property: str = ""
    operator: str = (
        ""  # <= | >= | < | > | == | between | within | unique | required | in | forbidden
    )
    value: str = ""
    expression: str = ""
    severity: str = "hard"  # hard | soft | warning
    status: str = "active"
    evidence_chunk_id: str | None = None
    evidence_excerpt: str = ""
    confidence: float = 0.8
    created_at: datetime = Field(default_factory=utc_now)


class ExtractionResult(BaseModel):
    """Result returned by ontology extraction & dissection for a document."""

    entities: list[EntityInstance] = Field(default_factory=list)
    links: list[RelationLink] = Field(default_factory=list)
    rules: list[OntologyRule] = Field(default_factory=list)
    constraints: list[OntologyConstraint] = Field(default_factory=list)


class DocumentDissection(BaseModel):
    """Complete ontology dissection view for an uploaded document."""

    document_id: str
    title: str
    format: str
    entities: list[dict[str, Any]] = Field(default_factory=list)
    links: list[dict[str, Any]] = Field(default_factory=list)
    rules: list[OntologyRule] = Field(default_factory=list)
    constraints: list[OntologyConstraint] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)


class EvaluationStatus(StrEnum):
    """Outcome of checking a dissected OntologyConstraint against observed entity properties."""

    PASS = "pass"
    WARNING = "warning"
    BREACH = "breach"
    MISSING = "missing"
    INFO = "info"


class ConstraintCheckResult(BaseModel):
    """Single constraint evaluation result with quantitative safety margin and alert metadata."""

    constraint_id: str
    constraint_name: str
    constraint_type: str
    severity: str = "hard"
    target_entity: str = ""
    matched_entity: str = ""
    target_property: str = ""
    matched_property: str = ""
    operator: str = ""
    expected_value: str = ""
    actual_value: str = ""
    status: str = EvaluationStatus.MISSING.value
    margin: float | None = None
    margin_display: str = ""
    headroom_pct: float | None = None
    explanation: str = ""
    evidence_excerpt: str = ""


class ComplianceReport(BaseModel):
    """Aggregated compliance scorecard, safety margins, and red-line alerts."""

    scope: str
    title: str
    score: float = 100.0
    grade: str = "N/A"
    counts: dict[str, int] = Field(default_factory=dict)
    checks: list[ConstraintCheckResult] = Field(default_factory=list)
    alerts: list[dict[str, Any]] = Field(default_factory=list)
    entity_summaries: list[dict[str, Any]] = Field(default_factory=list)

