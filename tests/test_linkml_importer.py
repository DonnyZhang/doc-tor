"""Tests for the LinkML paired-package importer (`schema.linkml.yaml` + `data.yaml`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from doc_tor.models.document import Document, DocumentFormat
from doc_tor.models.ontology import (
    EntityInstance,
    ExtractionResult,
    LinkStatus,
    OntologyConstraint,
    OntologyRule,
    RelationLink,
)
from doc_tor.ontology import (
    FORBIDDEN_DOMAIN_NAMES,
    ConstraintEvaluator,
    LinkMLImporter,
    LinkMLImportError,
    LinkMLImportResult,
    LinkMLSchemaBuilder,
    ObjectQueryRequest,
    OntologyQueryService,
    WhereFilter,
)
from doc_tor.storage.database import Database
from doc_tor.storage.graph import OntologyGraphStore


def _make_store(tmp_path: Path, name: str = "test.db") -> tuple[Database, OntologyGraphStore]:
    db = Database(tmp_path / name)
    db.initialize()
    return db, OntologyGraphStore(db)


_AGENT_SCHEMA_YAML = """
id: https://example.org/schemas/basel_capital_spec
name: basel_capital_spec
title: Basel III Capital Adequacy Specification
description: External offline agent ontology package for banking capital adequacy.
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
annotations:
  doc_tor_document_id: doc-basel-001
  doc_tor_domains:
    - api_name: Banking-Regulation
      display_name: 银行监管与资本合规
      description: 巴塞尔协议与香港金管局资本充足监管要求
      keywords:
        - CET1
        - Basel III
        - HKMA
      confidence: 0.94

enums:
  ComplianceTierEnum:
    description: Regulatory compliance tier
    permissible_values:
      tier_1:
        description: Primary capital tier
      tier_2:
        description: Supplementary capital tier
      exempt:
        description: Exempt status

slots:
  id:
    identifier: true
    range: string
    required: true
  name:
    range: string
    required: true
  summary:
    range: string
  cet1_ratio:
    range: float
    required: true
    description: Common Equity Tier 1 capital ratio
    minimum_value: 4.5
    maximum_value: 100.0
    annotations:
      unit: "%"
  lcr_ratio:
    range: float
    description: Liquidity Coverage Ratio
    unit:
      ucum_code: "%"
  compliance_tier:
    range: ComplianceTierEnum
    description: Assigned regulatory capital tier
  risk_weight_floor:
    range: float
    description: Minimum floor applied by regulator

classes:
  Dataset:
    tree_root: true
    description: Root wrapper container
  KnowledgeGraph:
    description: Helper graph wrapper
  DocumentContainer:
    description: Helper doc wrapper
  StatefulLink:
    description: Helper link wrapper
  OntologyRule:
    description: Helper rule wrapper
  OntologyConstraint:
    description: Helper constraint wrapper
  NamedEntity:
    abstract: true
    slots:
      - id
      - name
      - summary
  LicensedBank:
    is_a: NamedEntity
    description: Regulated commercial banking institution.
    annotations:
      doc_tor_domain: banking_regulation
      doc_tor_display_name: 持牌银行
    slots:
      - cet1_ratio
      - lcr_ratio
      - compliance_tier
    slot_usage:
      cet1_ratio:
        minimum_value: 9.88
        required: true
  Regulator:
    is_a: NamedEntity
    description: Financial supervisory authority.
    annotations:
      doc_tor_domain: banking_regulation
    slots:
      - risk_weight_floor
"""

_AGENT_DATA_YAML = """
domains:
  - api_name: banking_regulation
    display_name: 银行监管与资本合规
    keywords:
      - pillar_3
      - capital_buffer
    confidence: 0.96
  - api_name: financial_reporting
    display_name: 金融财报披露
    description: 中期及年度资本与流动性披露
    keywords:
      - interim_report
    confidence: 0.85

entities:
  - id: ent_hsbc_hk
    name: HSBC Hong Kong
    entity_type: LicensedBank
    aliases:
      - HBAP
      - 香港上海滙豐銀行
    summary: Major licensed bank operating in Hong Kong.
    properties:
      cet1_ratio: 17.0
      lcr_ratio: 135.9
      compliance_tier: tier_1
      reporting_date: 2026-06-30
      breach_count: 0
      is_dsib: true
    property_facts:
      - property_key: cet1_ratio
        value: 17.0
        unit: "%"
        effective_period: 2026-H1
        as_of: 2026-06-30
        confidence: 0.98
  - id: ent_hkma
    name: Hong Kong Monetary Authority
    entity_type: Regulator
    aliases:
      - HKMA
      - 香港金管局
    summary: Central banking institution and banking regulator of Hong Kong.
    properties:
      risk_weight_floor: 25.0

stateful_links:
  - source_entity: ent_hsbc_hk
    relation_type: regulated_by
    target_entity: ent_hkma
    link_status: required
    condition: Operating as a licensed bank in Hong Kong
    evidence_excerpt: >-
      HSBC Hong Kong must maintain capital buffers supervised by HKMA
      under Banking (Capital) Rules.
  - source_entity: HBAP
    relation_type: reports_pillar3_to
    target_entity: HKMA
    status: conditional
    condition: Semi-annual disclosure period closes
    evidence_excerpt: >-
      Quarterly and semi-annual Pillar 3 disclosures are submitted to HKMA
      within statutory deadlines.

rules:
  - name: Capital Buffer Distribution Restriction
    rule_type: policy
    modality: must_not
    status: active
    condition: CET1 ratio falls below minimum plus combined buffer requirement
    action: Distribute discretionary dividends or AT1 coupons without HKMA approval
    subject_entities:
      - HSBC Hong Kong
      - Hong Kong Monetary Authority
    evidence_excerpt: >-
      Banks breaching the combined buffer must restrict discretionary
      capital distributions.
    confidence: 0.95
  - name: Semi-Annual Pillar 3 Filing
    rule_type: workflow
    modality: MUST
    status: active
    condition: Reporting period ends on June 30 or December 31
    action: Publish Pillar 3 regulatory disclosure statement
    subject_entities:
      - HSBC Hong Kong
    confidence: 0.9

constraints:
  - name: Minimum CET1 Ratio Requirement
    constraint_type: threshold
    target_entity: HSBC Hong Kong
    target_property: cet1_ratio
    operator: ">="
    value: "9.88%"
    expression: cet1_ratio >= 9.88%
    severity: hard
    status: active
    evidence_excerpt: "CET1 ratio must remain at or above 9.88% including buffers."
    confidence: 0.97
  - name: Valid Compliance Tier
    constraint_type: enum
    target_entity: HSBC Hong Kong
    target_property: compliance_tier
    operator: in
    value:
      - tier_1
      - tier_2
      - exempt
    severity: soft
    status: active
    confidence: 0.9
"""


def test_external_agent_paired_yaml_import_full_pipeline(tmp_path: Path) -> None:
    """Verify full import of domains, ObjectTypes, entities, facts, links, rules, constraints."""
    db, store = _make_store(tmp_path)
    try:
        importer = LinkMLImporter(store)
        result = importer.import_package(
            schema_yaml=_AGENT_SCHEMA_YAML,
            data_yaml=_AGENT_DATA_YAML,
            document_title="Basel III HK Capital Spec",
            source_url="https://example.org/basel-spec",
            trigger="offline_agent_import",
        )

        assert isinstance(result, LinkMLImportResult)
        assert result.document_id == "doc-basel-001"
        assert result.schema_id == "https://example.org/schemas/basel_capital_spec"
        assert result.schema_name == "basel_capital_spec"
        assert result.domains == ["banking_regulation", "financial_reporting"]
        assert result.domains_created == 2
        assert result.object_types_upserted == 2
        assert result.link_types_upserted == 2
        assert result.entities_upserted == 2
        assert result.entities_merged == 0
        assert result.property_facts_recorded >= 6
        assert result.links_upserted == 2
        assert result.rules_upserted == 2
        assert result.constraints_upserted == 4
        assert result.ontology_revision == 1
        assert result.validation_warnings == []
        assert len(result.event_ids) == 1

        # Verify domains & document-domain assignments
        banking = store.get_domain("banking_regulation")
        assert banking is not None
        assert banking.display_name == "银行监管与资本合规"
        assert "CET1" in banking.keywords and "pillar_3" in banking.keywords
        assert "doc-basel-001" in banking.source_doc_ids
        assert set(banking.object_types) == {"LicensedBank", "Regulator"}
        assert set(banking.link_types) == {"REGULATED_BY", "REPORTS_PILLAR3_TO"}

        doc_domains = store.get_document_domains("doc-basel-001")
        assert len(doc_domains) == 2
        assert all(d.assigned_by == "external_agent_linkml" for d in doc_domains)

        # Helper/wrapper classes must NOT be created as ObjectTypes
        all_type_names = {t.name for t in store.list_types()}
        assert all_type_names == {"LicensedBank", "Regulator"}

        # ObjectType properties include units, bounds, required, and enum permissible values
        bank_type = store.get_type("LicensedBank")
        assert bank_type is not None
        assert bank_type.display_name == "持牌银行"
        assert "REGULATED_BY" in bank_type.allowed_relations
        assert "REPORTS_PILLAR3_TO" in bank_type.allowed_relations
        props_by_name = {p.name: p for p in bank_type.properties}
        assert props_by_name["cet1_ratio"].value_type == "float"
        assert props_by_name["cet1_ratio"].unit == "%"
        assert props_by_name["cet1_ratio"].min_value == 9.88
        assert props_by_name["cet1_ratio"].max_value == 100.0
        assert props_by_name["cet1_ratio"].required is True
        assert props_by_name["lcr_ratio"].unit == "%"
        assert props_by_name["compliance_tier"].value_type == "enum"
        assert props_by_name["compliance_tier"].enum_values == ["tier_1", "tier_2", "exempt"]

        # Entities & YAML date/zero/bool handling
        hsbc = store.get_entity_by_name("HSBC Hong Kong")
        assert hsbc is not None
        assert hsbc.entity_type == "LicensedBank"
        assert "HBAP" in hsbc.aliases
        assert hsbc.properties["cet1_ratio"] == 17.0
        assert hsbc.properties["reporting_date"] == "2026-06-30"
        assert hsbc.properties["breach_count"] == 0
        assert hsbc.properties["is_dsib"] is True
        assert hsbc.source_doc_ids == ["doc-basel-001"]

        # PropertyFacts preserve explicit period/as_of AND inherit slot unit for scalar props
        hsbc_facts = store.list_property_facts(entity_id=hsbc.id)
        facts_by_key = {f.property_key: f for f in hsbc_facts}
        assert facts_by_key["cet1_ratio"].effective_period == "2026-H1"
        assert facts_by_key["cet1_ratio"].as_of == "2026-06-30"
        assert facts_by_key["cet1_ratio"].unit == "%"
        assert facts_by_key["lcr_ratio"].num_value == 135.9
        assert facts_by_key["lcr_ratio"].unit == "%"

        # Stateful links & LinkTypes
        links = store.list_links()
        assert len(links) == 2
        links_by_rel = {lk.relation_type: lk for lk in links}
        assert links_by_rel["REGULATED_BY"].status == LinkStatus.REQUIRED.value
        assert "Banking (Capital) Rules" in links_by_rel["REGULATED_BY"].evidence_excerpt
        assert links_by_rel["REPORTS_PILLAR3_TO"].status == LinkStatus.CONDITIONAL.value
        assert (
            links_by_rel["REPORTS_PILLAR3_TO"].condition
            == "Semi-annual disclosure period closes"
        )

        lt_reg = store.get_link_type("REGULATED_BY")
        assert lt_reg is not None
        assert lt_reg.source_object_types == ["LicensedBank"]
        assert lt_reg.target_object_types == ["Regulator"]
        assert LinkStatus.REQUIRED.value in lt_reg.allowed_statuses

        # Rules & constraints
        rules = store.list_rules(document_id="doc-basel-001")
        assert len(rules) == 2
        rules_by_name = {r.name: r for r in rules}
        assert rules_by_name["Capital Buffer Distribution Restriction"].modality == "must_not"
        assert rules_by_name["Semi-Annual Pillar 3 Filing"].modality == "must"

        constraints = store.list_constraints(document_id="doc-basel-001")
        assert len(constraints) == 4
        cons_by_name = {c.name: c for c in constraints}
        assert cons_by_name["Minimum CET1 Ratio Requirement"].operator == ">="
        assert cons_by_name["Minimum CET1 Ratio Requirement"].severity == "hard"
        assert cons_by_name["Valid Compliance Tier"].value == "tier_1, tier_2, exempt"
        assert cons_by_name["LicensedBank.cet1_ratio <= 100"].operator == "<="
        assert cons_by_name["LicensedBank.cet1_ratio required"].operator == "required"

        # Evolution event recorded
        events = store.list_evolution_events(document_id="doc-basel-001")
        assert len(events) == 1
        assert events[0].event_type == "linkml_package_imported"
        assert events[0].trigger == "offline_agent_import"
        assert events[0].target_api_name == "basel_capital_spec"
        assert events[0].domain_api_name == "banking_regulation"
        assert events[0].schema_version == 1
    finally:
        db.close()


def test_idempotent_reimport_and_cross_document_entity_merge(tmp_path: Path) -> None:
    """Re-importing twice creates zero duplicates; a second doc complements properties & merges."""
    db, store = _make_store(tmp_path)
    try:
        importer = LinkMLImporter(store)

        # First import
        res1 = importer.import_package(
            schema_yaml=_AGENT_SCHEMA_YAML,
            data_yaml=_AGENT_DATA_YAML,
        )
        assert res1.entities_merged == 0
        assert res1.domains_created == 2

        # Exact same package re-imported -> zero duplicates, no revision bump or event!
        res2 = importer.import_package(
            schema_yaml=_AGENT_SCHEMA_YAML,
            data_yaml=_AGENT_DATA_YAML,
        )
        assert res2.document_id == res1.document_id
        assert res2.domains_created == 0
        assert res2.entities_merged == 2
        assert res2.ontology_revision == res1.ontology_revision
        assert res2.event_ids == []
        assert len(store.list_entities()) == 2
        assert len(store.list_links()) == 2
        assert len(store.list_rules(document_id="doc-basel-001")) == 2
        assert len(store.list_constraints(document_id="doc-basel-001")) == 4
        assert len(store.list_domains()) == 2
        assert len(store.list_types()) == 2
        assert len(store.list_link_types()) == 2

        # Second document referencing the same bank via alias "HBAP" with complementary attributes
        doc2_schema = """
id: https://example.org/schemas/basel_followup
name: basel_followup
title: 2026 Q3 Liquidity Follow-Up
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
slots:
  nsfr_ratio:
    range: float
    description: Net Stable Funding Ratio
    annotations:
      unit: "%"
classes:
  LicensedBank:
    description: Regulated bank with liquidity metrics
    annotations:
      doc_tor_domain: banking_regulation
    slots:
      - nsfr_ratio
"""
        doc2_data = """
document_id: doc-basel-002
domains:
  - api_name: banking_regulation
    keywords:
      - nsfr
entities:
  - id: bank_ref_2
    name: HBAP
    entity_type: LicensedBank
    aliases:
      - The Hongkong and Shanghai Banking Corporation
    summary: Major licensed bank operating in Hong Kong and across the Asia-Pacific region.
    properties:
      nsfr_ratio: 142.3
      cet1_ratio: ""
"""
        res3 = importer.import_package(
            schema_yaml=doc2_schema,
            data_yaml=doc2_data,
        )
        assert res3.document_id == "doc-basel-002"
        assert res3.domains_created == 0
        assert res3.entities_upserted == 1
        assert res3.entities_merged == 1
        assert len(store.list_entities()) == 2  # Merged into existing HSBC Hong Kong!

        hsbc = store.get_entity_by_name("HSBC Hong Kong")
        assert hsbc is not None
        # Existing properties preserved (empty incoming cet1_ratio did not overwrite 17.0!)
        assert hsbc.properties["cet1_ratio"] == 17.0
        assert hsbc.properties["lcr_ratio"] == 135.9
        # New property complemented
        assert hsbc.properties["nsfr_ratio"] == 142.3
        # Richer summary kept
        assert "Asia-Pacific region" in hsbc.summary
        # Aliases and source_doc_ids merged
        assert "The Hongkong and Shanghai Banking Corporation" in hsbc.aliases
        assert hsbc.source_doc_ids == ["doc-basel-001", "doc-basel-002"]

        # Existing ObjectType preserved old slots and added nsfr_ratio
        bank_type = store.get_type("LicensedBank")
        assert bank_type is not None
        prop_names = {p.name for p in bank_type.properties}
        assert {"cet1_ratio", "lcr_ratio", "compliance_tier", "nsfr_ratio"}.issubset(prop_names)
        assert bank_type.source_doc_ids == ["doc-basel-001", "doc-basel-002"]

        # Existing domain merged keywords + source_doc_ids and bumped version
        banking = store.get_domain("banking_regulation")
        assert banking is not None
        assert banking.version >= 2
        assert "nsfr" in banking.keywords
        assert banking.source_doc_ids == ["doc-basel-001", "doc-basel-002"]
    finally:
        db.close()


def test_forbidden_domain_names_rejected_and_invalid_values_normalized(tmp_path: Path) -> None:
    """Forbidden transport/storage domain names emit warnings and never create junk domains."""
    for expected_forbidden in ("gdrive", "x-post", "x_post", "shared", "google_drive", "unknown"):
        assert expected_forbidden in FORBIDDEN_DOMAIN_NAMES

    schema_yaml = """
id: https://example.org/schemas/noisy_domains
name: noisy_domains
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
annotations:
  doc_tor_domains:
    - gdrive
    - x-post
    - shared
    - Google Drive
    - semiconductor_manufacturing
enums:
  EmptyWarningEnum:
    description: Triggers a non-fatal LinkML schema warning
classes:
  WaferFab:
    annotations:
      doc_tor_domain: inbox
    slots:
      - yield_pct
slots:
  yield_pct:
    range: float
"""
    data_yaml = """
domains:
  - api_name: auto
  - api_name: document
entities:
  - id: fab_1
    name: Fab 18
    entity_type: WaferFab
    properties:
      yield_pct: 94.2
stateful_links:
  - source_entity: fab_1
    relation_type: supplies
    target_entity: fab_1
    link_status: bogus_status
  - source_entity: fab_1
    relation_type: supplies
    target_entity: missing_entity_xyz
    link_status: invented_state
rules:
  - name: Cleanroom Protocol
    modality: super_mandatory
    status: weird_state
    action: Maintain ISO Class 1 environment
constraints:
  - name: Yield Floor
    target_entity: Fab 18
    target_property: yield_pct
    operator: approx
    value: "90%"
    severity: extreme
"""
    db, store = _make_store(tmp_path)
    try:
        importer = LinkMLImporter(store)
        res = importer.import_package(schema_yaml=schema_yaml, data_yaml=data_yaml)

        # Only the genuine business domain was created
        assert res.domains == ["semiconductor_manufacturing"]
        assert res.domains_created == 1
        assert [d.api_name for d in store.list_domains()] == ["semiconductor_manufacturing"]

        # Warnings captured for forbidden domains, empty enum, self-loop, missing target, bad enums
        joined = "\n".join(res.validation_warnings)
        assert "gdrive" in joined
        assert "x-post" in joined
        assert "shared" in joined
        assert "EmptyWarningEnum" in joined
        assert "Self-loop" in joined
        assert "missing_entity_xyz" in joined
        assert "invented_state" in joined
        assert "super_mandatory" in joined
        assert "approx" in joined
        assert "extreme" in joined

        # Bad links skipped; rule & constraint normalized cleanly
        assert res.links_upserted == 0
        rules = store.list_rules(document_id=res.document_id)
        assert len(rules) == 1
        assert rules[0].modality == "must"
        assert rules[0].status == "active"

        constraints = store.list_constraints(document_id=res.document_id)
        assert len(constraints) == 1
        assert constraints[0].operator == ""
        assert constraints[0].severity == "hard"
    finally:
        db.close()


def test_invalid_yaml_and_invalid_linkml_schema_raise_import_error(tmp_path: Path) -> None:
    """Empty, malformed, non-mapping YAML and structurally invalid LinkML schemas fail fast."""
    db, store = _make_store(tmp_path)
    try:
        importer = LinkMLImporter(store)

        with pytest.raises(LinkMLImportError, match="empty"):
            importer.parse_yaml_pair("", "entities: []")

        # Blank data_yaml is optional and synthesizes minimal schema-only data payload
        s_only, d_only = importer.parse_yaml_pair("id: x", "   ")
        assert s_only == {"id": "x"}
        assert d_only["entities"] == []
        assert d_only["stateful_links"] == []

        with pytest.raises(LinkMLImportError, match="Invalid schema YAML"):
            importer.parse_yaml_pair("id: [unclosed", "entities: []")

        with pytest.raises(LinkMLImportError, match="Invalid data YAML"):
            importer.parse_yaml_pair("id: x\nname: x", "entities: [unclosed")

        with pytest.raises(LinkMLImportError, match="mapping"):
            importer.parse_yaml_pair("- item1\n- item2", "entities: []")

        with pytest.raises(LinkMLImportError, match="mapping"):
            importer.parse_yaml_pair("id: x\nname: x", "- item1")

        # Missing required LinkML top-level fields (`prefixes`, `classes`)
        with pytest.raises(LinkMLImportError, match="validation failed"):
            importer.import_package(
                schema_yaml="id: https://example.org/bad\nname: bad_schema\n",
                data_yaml="entities: []\n",
            )

        # Undefined slot range + inverted bounds
        bad_schema = """
id: https://example.org/bad2
name: bad_schema_2
prefixes:
  doc_tor: https://doc-tor.local/ontology/
classes:
  Widget:
    slots:
      - score
    slot_usage:
      score:
        minimum_value: 100
        maximum_value: 10
slots:
  score:
    range: NonExistentRangeType
"""
        with pytest.raises(LinkMLImportError, match="validation failed"):
            importer.import_package(schema_yaml=bad_schema, data_yaml="entities: []\n")
    finally:
        db.close()


def test_round_trip_linkml_schema_builder_to_importer(tmp_path: Path) -> None:
    """Full round-trip: LinkMLSchemaBuilder().build(...) -> LinkMLImporter.import_package(...)."""
    order_svc = EntityInstance(
        id="e-order",
        name="OrderService",
        entity_type="Service",
        summary="Core order lifecycle processor",
        properties={
            "支付延迟": "145ms",
            "可用性": "99.95%",
            "订单状态": "paid",
            "单笔金额": "50000元",
        },
    )
    risk_engine = EntityInstance(
        id="e-risk",
        name="RiskEngine",
        entity_type="Service",
        summary="Real-time fraud review service",
        properties={"可用性": "99.99%"},
    )
    legacy_db = EntityInstance(
        id="e-db",
        name="LegacyBillingDB",
        entity_type="Component",
        properties={"版本": "12"},
    )
    extraction = ExtractionResult(
        entities=[order_svc, risk_engine, legacy_db],
        links=[
            RelationLink(
                id="lk-1",
                source_entity_id="e-order",
                target_entity_id="e-risk",
                relation_type="APPROVED_BY",
                status="conditional",
                condition="单笔金额大于 50000 元",
                evidence_excerpt=(
                    "当单笔金额大于 50000 元时，OrderService 必须经由 RiskEngine 审批。"
                ),
            ),
            RelationLink(
                id="lk-2",
                source_entity_id="e-order",
                target_entity_id="e-db",
                relation_type="ACCESSES",
                status="prohibited",
                evidence_excerpt="严禁 OrderService 直接访问 LegacyBillingDB。",
            ),
        ],
        rules=[
            OntologyRule(
                id="r-1",
                document_id="doc-order-rt",
                name="高额订单风控审批",
                rule_type="obligation",
                modality="MUST",
                condition="单笔金额 > 50000 元",
                action="必须经由 RiskEngine 实时审批",
                subject_entities=["OrderService"],
            )
        ],
        constraints=[
            OntologyConstraint(
                id="c-1",
                document_id="doc-order-rt",
                name="支付延迟上限",
                constraint_type="threshold",
                target_entity="OrderService",
                target_property="支付延迟",
                operator="<=",
                value="200ms",
                severity="hard",
            ),
            OntologyConstraint(
                id="c-2",
                document_id="doc-order-rt",
                name="订单状态枚举",
                constraint_type="enum",
                target_entity="OrderService",
                target_property="订单状态",
                operator="in",
                value="pending, paid, shipped, cancelled",
                severity="hard",
            ),
        ],
    )

    built = LinkMLSchemaBuilder().build(
        title="Order & Payment Governance Spec",
        source_id="doc-order-rt",
        extraction=extraction,
    )
    assert built.valid, built.validation_issues

    db, store = _make_store(tmp_path)
    try:
        importer = LinkMLImporter(store)
        res = importer.import_package(
            schema_yaml=built.yaml_text,
            data_yaml=built.data_yaml_text,
        )

        assert res.document_id == "doc-order-rt"
        assert res.entities_upserted == 3
        assert res.links_upserted == 2
        assert res.rules_upserted == 1
        assert res.validation_warnings == []

        # Helper wrapper classes from LinkMLSchemaBuilder must be skipped
        type_names = {t.name for t in store.list_types()}
        assert type_names == {"Component", "Service"}

        svc_type = store.get_type("Service")
        assert svc_type is not None
        svc_props = {p.name: p for p in svc_type.properties}
        assert svc_props["payment_latency"].max_value == 200.0
        assert svc_props["payment_latency"].unit == "ms"
        assert svc_props["order_status"].enum_values == ["pending", "paid", "shipped", "cancelled"]
        assert "APPROVED_BY" in svc_type.allowed_relations
        assert "ACCESSES" in svc_type.allowed_relations

        # Flattened entity properties imported cleanly without leaking relation slots
        imported_order = store.get_entity_by_name("OrderService")
        assert imported_order is not None
        assert imported_order.properties["payment_latency"] == 145.0
        assert imported_order.properties["availability"] == 99.95
        assert imported_order.properties["order_status"] == "paid"
        assert "approved_by" not in imported_order.properties
        assert "accesses" not in imported_order.properties

        # Stateful links & statuses preserved
        imported_links = {lk.relation_type: lk for lk in store.list_links()}
        assert imported_links["APPROVED_BY"].status == "conditional"
        assert imported_links["ACCESSES"].status == "prohibited"

        # Class-level rule recovered
        imported_rules = store.list_rules(document_id="doc-order-rt")
        assert len(imported_rules) == 1
        assert imported_rules[0].name == "高额订单风控审批"
        assert imported_rules[0].modality == "must"

        # Re-importing the exact same round-trip output is idempotent
        res2 = importer.import_package(
            schema_yaml=built.yaml_text,
            data_yaml=built.data_yaml_text,
        )
        assert res2.entities_merged == 3
        assert len(store.list_entities()) == 3
        assert len(store.list_links()) == 2
        assert len(store.list_rules(document_id="doc-order-rt")) == 1
    finally:
        db.close()


def test_document_id_resolution_and_explicit_helper_class_instantiation(tmp_path: Path) -> None:
    """Verify doc_id precedence (explicit > data > schema > deterministic uuid5) & helper opt-in."""
    schema_yaml = """
id: https://example.org/schemas/ml_datasets
name: ml_datasets
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
slots:
  row_count:
    range: integer
classes:
  Dataset:
    description: Training dataset artifact
    slots:
      - row_count
"""
    data_yaml = """
entities:
  - name: ImageNet-1K
    entity_type: Dataset
    properties:
      row_count: 1281167
"""
    db, store = _make_store(tmp_path)
    try:
        importer = LinkMLImporter(store)

        # Deterministic uuid5 fallback when no doc_id is present anywhere
        r1 = importer.import_package(schema_yaml=schema_yaml, data_yaml=data_yaml)
        r2 = importer.import_package(schema_yaml=schema_yaml, data_yaml=data_yaml)
        assert r1.document_id == r2.document_id
        assert len(r1.document_id) == 36

        # Helper class `Dataset` WAS imported because an entity explicitly used entity_type: Dataset
        ds_type = store.get_type("Dataset")
        assert ds_type is not None
        assert any(p.name == "row_count" and p.value_type == "integer" for p in ds_type.properties)

        # Explicit document_id overrides everything
        r3 = importer.import_package(
            schema_yaml=schema_yaml,
            data_yaml=data_yaml,
            document_id="explicit-doc-999",
        )
        assert r3.document_id == "explicit-doc-999"
    finally:
        db.close()


def test_imported_package_integrates_with_query_and_evaluator(tmp_path: Path) -> None:
    """Verify imported package works end-to-end with OntologyQueryService & ConstraintEvaluator."""
    db, store = _make_store(tmp_path)
    try:
        importer = LinkMLImporter(store)
        importer.import_package(
            schema_yaml=_AGENT_SCHEMA_YAML,
            data_yaml=_AGENT_DATA_YAML,
        )

        # SQL-pushdown object query on imported PropertyFacts
        query_svc = OntologyQueryService(db, store)
        obj_res = query_svc.query_objects(
            ObjectQueryRequest(
                object_types=["LicensedBank"],
                where=WhereFilter(field="properties.cet1_ratio", op="gte", value=15.0),
            )
        )
        assert obj_res["total_count"] == 1
        assert obj_res["data"][0]["name"] == "HSBC Hong Kong"

        # ConstraintEvaluator evaluates imported constraints against imported entities
        evaluator = ConstraintEvaluator()
        report = evaluator.evaluate(
            scope="global",
            title="Imported KB",
            entities=store.list_entities(),
            constraints=store.list_constraints(),
            links=store.list_links(),
        )
        assert report.counts.get("pass", 0) >= 2
        assert report.counts.get("breach", 0) == 0
    finally:
        db.close()


def test_preserves_existing_document_and_handles_links_fallback_and_truncation(
    tmp_path: Path,
) -> None:
    """Existing Document records are preserved; `links` fallback & 200-char truncation work."""
    db, store = _make_store(tmp_path)
    try:
        existing_doc = Document(
            id="doc-preexisting",
            title="Original Handcrafted Title",
            format=DocumentFormat.MARKDOWN,
            content_hash="abc123",
            markdown="# Original Body\nDo not overwrite me.",
            metadata={"tags": ["keep-tag"]},
        )
        db.upsert_document(existing_doc)

        long_excerpt = "E" * 320
        schema_yaml = """
id: https://example.org/schemas/fallback_test
name: fallback_test
prefixes:
  doc_tor: https://doc-tor.local/ontology/
classes:
  Protocol:
    description: Network protocol
"""
        data_yaml = f"""
entities:
  - name: TLS 1.3
    class: Protocol
  - name: CipherSuiteX
links:
  - source: TLS 1.3
    relation_type: requires_cipher
    target: CipherSuiteX
    status: required
    evidence_excerpt: "{long_excerpt}"
"""
        importer = LinkMLImporter(store)
        res = importer.import_package(
            schema_yaml=schema_yaml,
            data_yaml=data_yaml,
            document_id="doc-preexisting",
        )
        assert res.links_upserted == 1

        # Original document record untouched
        doc_after = db.get_document("doc-preexisting")
        assert doc_after is not None
        assert doc_after.title == "Original Handcrafted Title"
        assert doc_after.markdown == "# Original Body\nDo not overwrite me."
        assert doc_after.metadata["tags"] == ["keep-tag"]

        # Entity class fallback (`class` key + default `"Concept"`)
        tls = store.get_entity_by_name("TLS 1.3")
        cipher = store.get_entity_by_name("CipherSuiteX")
        assert tls is not None and tls.entity_type == "Protocol"
        assert cipher is not None and cipher.entity_type == "Concept"

        # Link evidence truncated to 200 characters
        links = store.list_links()
        assert len(links) == 1
        assert len(links[0].evidence_excerpt) == 200
    finally:
        db.close()

