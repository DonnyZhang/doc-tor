"""Ontology schema, entity instance, stateful link, rule, and constraint models."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, model_validator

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
    """Definition of a property on an ontology ObjectType or Interface."""

    name: str
    value_type: str = "string"
    value_type_name: str | None = None
    description: str = ""
    required: bool = False
    unit: str = ""
    min_value: float | None = None
    max_value: float | None = None
    enum_values: list[str] = Field(default_factory=list)
    observed_count: int = 0
    pattern: str = ""
    multivalued: bool = False
    examples: list[str] = Field(default_factory=list)


class ValueTypeOption(BaseModel):
    """Single permissible value within a Palantir OntologyValueType."""

    value: str
    description: str = ""
    meaning: str = ""

    @property
    def text(self) -> str:
        """Alias for ``value`` matching LinkML permissible value dict payloads."""
        return self.value


class OntologyInterface(BaseModel):
    """First-class Palantir Ontology Interface defining a shared property/link contract."""

    id: str = ""
    name: str
    api_name: str = ""
    display_name: str = ""
    domain: str = ""
    domain_api_names: list[str] = Field(default_factory=list)
    description: str = ""
    properties: list[PropertySpec] = Field(default_factory=list)
    allowed_relations: list[str] = Field(default_factory=list)
    extends: list[str] = Field(default_factory=list)
    source_document_ids: list[str] = Field(default_factory=list)
    version: int = 1
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _normalize_identifiers_and_domains(self) -> "OntologyInterface":
        if not self.api_name:
            self.api_name = self.name
        if not self.display_name:
            self.display_name = self.name
        if not self.id:
            self.id = self.name
        if self.domain and self.domain not in self.domain_api_names:
            self.domain_api_names = [self.domain, *self.domain_api_names]
        elif not self.domain and self.domain_api_names:
            self.domain = self.domain_api_names[0]
        return self


class OntologyValueType(BaseModel):
    """First-class Palantir Ontology ValueType defining a named domain value constraint."""

    id: str = ""
    name: str
    api_name: str = ""
    display_name: str = ""
    domain: str = ""
    domain_api_names: list[str] = Field(default_factory=list)
    description: str = ""
    base_type: str = "string"
    permissible_values: list[ValueTypeOption] = Field(default_factory=list)
    source_document_ids: list[str] = Field(default_factory=list)
    version: int = 1
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _normalize_identifiers_and_domains(self) -> "OntologyValueType":
        if not self.api_name:
            self.api_name = self.name
        if not self.display_name:
            self.display_name = self.name
        if not self.id:
            self.id = self.name
        if self.domain and self.domain not in self.domain_api_names:
            self.domain_api_names = [self.domain, *self.domain_api_names]
        elif not self.domain and self.domain_api_names:
            self.domain = self.domain_api_names[0]
        return self

    @property
    def permissible_value_names(self) -> list[str]:
        """Return ordered string values of all permissible options."""
        return [opt.value for opt in self.permissible_values]


class OntologyType(BaseModel):
    """Schema definition for a dynamic Palantir-style ObjectType / entity class."""

    name: str
    api_name: str = ""
    display_name: str = ""
    description: str = ""
    primary_key: str = "id"
    title_property: str = "name"
    properties: list[PropertySpec] = Field(default_factory=list)
    allowed_relations: list[str] = Field(default_factory=list)
    implements: list[str] = Field(default_factory=list)
    parent_type: str | None = None
    domain_api_names: list[str] = Field(default_factory=list)
    source_doc_ids: list[str] = Field(default_factory=list)
    status: str = "active"  # active | experimental | deprecated
    locked: bool = False
    version: int = 1
    updated_at: datetime = Field(default_factory=utc_now)


class BusinessDomain(BaseModel):
    """动态业务域，支持多级层次路径（parent/sub）与跨域关联（link），归集文档、对象类型、关系类型、规则与约束。"""

    api_name: str
    display_name: str
    description: str = ""
    parent_api_name: str = ""
    hierarchy_path: str = ""
    path_api_names: list[str] = Field(default_factory=list)
    level: int = 0
    keywords: list[str] = Field(default_factory=list)
    source_doc_ids: list[str] = Field(default_factory=list)
    object_types: list[str] = Field(default_factory=list)
    link_types: list[str] = Field(default_factory=list)
    locked: bool = False
    version: int = 1
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class DomainLink(BaseModel):
    """业务域之间的有向关系（如 SUB_DOMAIN_OF 上下级隶属关系或 RELATED_DOMAIN 横向关联关系）。"""

    id: str = ""
    source_domain_api_name: str
    relation_type: str = "SUB_DOMAIN_OF"
    target_domain_api_name: str
    description: str = ""
    source_doc_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class OntologyActionType(BaseModel):
    """Palantir 本体动力学层的动作类型（ActionType）定义。"""

    name: str
    api_name: str = ""
    display_name: str = ""
    description: str = ""
    target_object_types: list[str] = Field(default_factory=list)
    effect: str = ""
    parameters: list[PropertySpec] = Field(default_factory=list)
    domain_api_names: list[str] = Field(default_factory=list)
    source_doc_ids: list[str] = Field(default_factory=list)
    version: int = 1
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _normalize_action_identifiers(self) -> "OntologyActionType":
        if not self.api_name:
            self.api_name = self.name
        if not self.display_name:
            self.display_name = self.name
        return self


class OntologyFunction(BaseModel):
    """Palantir 本体动力学层的计算函数（Function）定义。"""

    name: str
    api_name: str = ""
    display_name: str = ""
    description: str = ""
    input_types: list[str] = Field(default_factory=list)
    output_type: str = ""
    domain_api_names: list[str] = Field(default_factory=list)
    source_doc_ids: list[str] = Field(default_factory=list)
    version: int = 1
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _normalize_function_identifiers(self) -> "OntologyFunction":
        if not self.api_name:
            self.api_name = self.name
        if not self.display_name:
            self.display_name = self.name
        return self


class RelationalTableColumn(BaseModel):
    """Palantir 实体数据表中的单个关系型字段定义。"""

    property_name: str
    column_name: str
    sql_type: str = "TEXT"
    value_type: str = "string"
    value_type_name: str | None = None
    required: bool = False
    unit: str = ""
    inherited_from: str | None = None


class RelationalTableSpec(BaseModel):
    """Palantir 对象类型数据表（obj_*）或关系关联表（lnk_*）的物理表元数据。"""

    kind: str  # object_table | link_table
    ontology_name: str
    table_name: str
    primary_key_column: str = "object_id"
    title_column: str = "title"
    source_object_types: list[str] = Field(default_factory=list)
    target_object_types: list[str] = Field(default_factory=list)
    cardinality: str = ""
    columns: list[RelationalTableColumn] = Field(default_factory=list)
    schema_version: int = 1
    row_count: int = 0
    updated_at: datetime = Field(default_factory=utc_now)


class DocumentDomainLink(BaseModel):
    """Assignment linking a source document to a dynamic BusinessDomain."""

    document_id: str
    domain_api_name: str
    confidence: float = 0.8
    assigned_by: str = "auto_heuristic"  # auto_heuristic | auto_llm | manual
    locked: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class LinkTypeDefinition(BaseModel):
    """First-class Palantir-style LinkType schema dynamically evolved from documents."""

    api_name: str
    display_name: str = ""
    description: str = ""
    source_object_types: list[str] = Field(default_factory=list)
    target_object_types: list[str] = Field(default_factory=list)
    cardinality: str = "MANY_TO_MANY"  # ONE_TO_ONE | ONE_TO_MANY | MANY_TO_ONE | MANY_TO_MANY
    allowed_statuses: list[str] = Field(default_factory=lambda: [LinkStatus.ACTIVE.value])
    domain_api_names: list[str] = Field(default_factory=list)
    source_doc_ids: list[str] = Field(default_factory=list)
    locked: bool = False
    version: int = 1
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class OntologyEvolutionEvent(BaseModel):
    """Immutable audit log entry capturing dynamic ontology schema evolution driven by documents."""

    id: str
    schema_version: int = 1
    trigger: str = "ingest"  # ingest | update | delete | manual | merge | rebuild
    document_id: str | None = None
    document_title: str = ""
    domain_api_name: str = ""
    event_type: str = "object_type_evolved"
    target_api_name: str = ""
    summary: str = ""
    diff: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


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


class PropertyFact(BaseModel):
    """Multi-period, provenance-tracked property observation for an entity instance."""

    id: str
    entity_id: str
    property_key: str
    normalized_key: str = ""
    canonical_metric: str = ""
    value: Any = None
    text_value: str = ""
    num_value: float | None = None
    unit: str = ""
    effective_period: str = ""
    as_of: str = ""
    confidence: float = 0.85
    source_doc_id: str = ""
    source_chunk_id: str = ""
    created_at: datetime = Field(default_factory=utc_now)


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
    source_doc_id: str = ""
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
    object_types: list[dict[str, Any]] = Field(default_factory=list)
    link_types: list[dict[str, Any]] = Field(default_factory=list)
    enums: list[dict[str, Any]] = Field(default_factory=list)
    schema_rules: list[dict[str, Any]] = Field(default_factory=list)
    has_imported_linkml: bool = False
    schema_source: str = "extracted"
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


class PropertyDelta(BaseModel):
    """Cross-period change in an entity property with optional numeric delta and trend alert."""

    entity_name: str
    property_key: str
    change_type: str  # added | removed | changed
    base_value: str = ""
    target_value: str = ""
    numeric_delta: float | None = None
    delta_display: str = ""
    pct_change: float | None = None
    trend: str = ""  # up | down | flat | ""
    alert: str = ""


class LinkStateChange(BaseModel):
    """Cross-period addition, removal, or lifecycle status transition of a RelationLink."""

    source: str
    relation_type: str
    target: str
    change_type: str  # added | removed | status_changed
    base_status: str = ""
    target_status: str = ""
    base_condition: str = ""
    target_condition: str = ""


class RuleChange(BaseModel):
    """Cross-period addition, removal, or modification of an OntologyRule."""

    change_type: str  # added | removed | modified
    name: str
    rule_type: str = "business_rule"
    modality: str = "must"
    base_summary: str = ""
    target_summary: str = ""


class ConstraintChange(BaseModel):
    """Cross-period addition, removal, or threshold shift of an OntologyConstraint."""

    change_type: str  # added | removed | modified
    entity: str
    property_name: str
    operator: str
    base_value: str = ""
    target_value: str = ""
    expression: str = ""


class OntologyDiffReport(BaseModel):
    """Structured diff comparing two periods/versions of a document's dissected ontology."""

    base_document_id: str
    base_title: str
    target_document_id: str
    target_title: str
    summary: dict[str, int] = Field(default_factory=dict)
    property_deltas: list[PropertyDelta] = Field(default_factory=list)
    link_changes: list[LinkStateChange] = Field(default_factory=list)
    rule_changes: list[RuleChange] = Field(default_factory=list)
    constraint_changes: list[ConstraintChange] = Field(default_factory=list)
    trend_alerts: list[dict[str, Any]] = Field(default_factory=list)


