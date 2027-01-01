"""Palantir Ontology paradigm tests (SQLite v12, Simulation, Polymorphic Paths, Diagnostics)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.models.ontology import EntityInstance, ExtractionResult, RelationLink
from doc_tor.ontology.linkml import LinkMLSchemaBuilder, validate_linkml_schema
from doc_tor.ontology.linkml_importer import LinkMLImporter
from doc_tor.storage.database import SCHEMA_VERSION, Database
from doc_tor.storage.graph import OntologyGraphStore

_PALANTIR_LENDING_YAML = """
id: https://doc-tor.local/schemas/palantir_lending
name: palantir_lending
title: Palantir Lending & Collateral Ontology
description: Palantir ObjectTypes, Interfaces, ValueTypes, polymorphic LinkTypes, and rules.
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
annotations:
  doc_tor_domains:
    - api_name: structured_finance
      display_name: Structured Finance
enums:
  ApprovalStatusVT:
    description: Credit approval lifecycle status
    permissible_values:
      DRAFT:
        description: Draft facility
        meaning: FIN:APPROVAL_DRAFT
      APPROVED:
        description: Approved by credit committee
        meaning: FIN:APPROVAL_APPROVED
      REJECTED:
        description: Rejected facility
        meaning: FIN:APPROVAL_REJECTED
  UnusedStatusVT:
    description: Unused ValueType for diagnostics verification
    permissible_values:
      OBSOLETE:
        description: Obsolete code
slots:
  id:
    identifier: true
    range: string
    required: true
  name:
    range: string
  compliance_id:
    range: string
    required: true
    pattern: "^CMP-\\\\d{4}$"
    description: Mandatory regulatory compliance identifier inherited from Interface
  audit_region:
    range: string
    description: Regulatory audit jurisdiction
  ltv_ratio:
    range: float
    minimum_value: 0.0
    maximum_value: 80.0
    description: Loan-to-value ratio (%)
    annotations:
      unit: "%"
  approval_status:
    range: ApprovalStatusVT
    required: true
    description: Current approval status
  valuation_usd:
    range: float
    minimum_value: 1000.0
    description: Independent asset valuation in USD
  secured_by:
    range: PledgeableAsset
    multivalued: true
    description: Underlying pledgeable asset collateralizing the credit facility
  insured_by:
    range: Insurer
    multivalued: false
    description: Primary insurance carrier covering the pledgeable asset
  restricted_counterparty:
    range: Insurer
    multivalued: false
    description: Counterparty link for stateful prohibited guardrail testing
classes:
  BaseAsset:
    abstract: true
    description: Root Interface for governed assets
    slots:
      - id
      - name
      - audit_region
  RegulatedRecord:
    abstract: true
    mixin: true
    description: Interface enforcing mandatory compliance tracking
    slots:
      - compliance_id
  PledgeableAsset:
    abstract: true
    is_a: BaseAsset
    description: Interface for assets eligible as loan collateral
    slots:
      - valuation_usd
      - insured_by
  Insurer:
    is_a: BaseAsset
    description: Licensed insurance underwriter
    attributes:
      am_best_rating:
        range: string
        description: Financial strength rating
  CommercialProperty:
    is_a: PledgeableAsset
    description: Income-producing commercial real estate collateral
    attributes:
      occupancy_pct:
        range: float
        minimum_value: 0.0
        maximum_value: 100.0
        description: Current tenant occupancy percentage
  CreditFacility:
    is_a: BaseAsset
    mixins:
      - RegulatedRecord
    description: Core institutional credit facility
    slots:
      - ltv_ratio
      - approval_status
      - secured_by
    rules:
      - title: Elevated LTV Escalation
        description: Credit facilities above 70% LTV require Risk Committee escalation
        preconditions:
          description: "ltv_ratio > 70"
        postconditions:
          description: Escalate facility to Risk Committee
        annotations:
          modality: if_then
          status: active
    invariants:
      - title: Non-Negative LTV Invariant
        description: LTV must never be negative
        expression: "ltv_ratio >= 0"
  SyndicatedLoan:
    is_a: CreditFacility
    description: Multi-lender syndicated credit facility
    attributes:
      tranche_count:
        range: integer
        minimum_value: 1
        maximum_value: 10
        description: Number of syndicated tranches
  StandaloneMemo:
    description: ""
    attributes:
      memo_body:
        range: string
"""

_SHARED_OVERLAY_YAML = """
id: https://doc-tor.local/schemas/shared_overlay
name: shared_overlay
title: Shared Regulated Overlay
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
annotations:
  doc_tor_domains:
    - api_name: structured_finance
      display_name: Structured Finance
enums:
  ApprovalStatusVT:
    description: Credit approval lifecycle status
    permissible_values:
      DRAFT:
        description: Draft facility
      APPROVED:
        description: Approved by credit committee
      REJECTED:
        description: Rejected facility
  OverlayOnlyVT:
    description: Exclusive to overlay document
    permissible_values:
      ALPHA: {}
slots:
  compliance_id:
    range: string
    required: true
classes:
  RegulatedRecord:
    abstract: true
    mixin: true
    description: Interface enforcing mandatory compliance tracking
    slots:
      - compliance_id
  OverlayOnlyInterface:
    abstract: true
    description: Interface exclusive to overlay document
    attributes:
      overlay_tag:
        range: OverlayOnlyVT
  OverlayObject:
    is_a: OverlayOnlyInterface
    description: ObjectType exclusive to overlay document
"""


def _make_app(tmp_path: Path):
    return create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )


def _mcp_call(
    client: TestClient,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    req_id: int = 1,
) -> dict[str, Any]:
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "error" not in body, f"MCP error: {body}"
    return body["result"]


def test_linkml_materialization_idempotency_retraction_and_export_roundtrip(
    tmp_path: Path,
) -> None:
    """Verify LinkML -> SQLite v12 materialization, idempotency, retraction, and export."""
    db = Database(tmp_path / "palantir_v12.db")
    db.initialize()
    store = OntologyGraphStore(db)
    try:
        assert db.schema_version() == SCHEMA_VERSION == 12

        importer = LinkMLImporter(store)
        res1 = importer.import_package(
            schema_yaml=_PALANTIR_LENDING_YAML,
            document_id="doc-main",
            document_title="Palantir Lending Spec",
        )
        assert len(res1.event_ids) == 1
        assert res1.interfaces_upserted == 3  # BaseAsset, RegulatedRecord, PledgeableAsset
        assert res1.value_types_upserted == 2  # ApprovalStatusVT, UnusedStatusVT

        # Verify materialized Interfaces
        base_iface = store.get_interface("BaseAsset")
        pledge_iface = store.get_interface("PledgeableAsset")
        reg_iface = store.get_interface("RegulatedRecord")
        assert base_iface is not None
        assert pledge_iface is not None
        assert reg_iface is not None
        assert "BaseAsset" in pledge_iface.extends
        assert "INSURED_BY" in pledge_iface.allowed_relations
        assert any(p.name == "compliance_id" and p.required for p in reg_iface.properties)
        assert store.raw_count("ontology_interfaces") == 3

        # Verify materialized ValueTypes
        approval_vt = store.get_value_type("ApprovalStatusVT")
        assert approval_vt is not None
        assert approval_vt.permissible_value_names == ["DRAFT", "APPROVED", "REJECTED"]
        assert approval_vt.permissible_values[1].meaning == "FIN:APPROVAL_APPROVED"
        assert store.raw_count("ontology_value_types") == 2

        # Verify OntologyType.implements, parent_type, and PropertySpec.value_type_name
        facility_ot = store.get_type("CreditFacility")
        syndicated_ot = store.get_type("SyndicatedLoan")
        prop_ot = store.get_type("CommercialProperty")
        assert facility_ot is not None
        assert syndicated_ot is not None
        assert prop_ot is not None
        assert facility_ot.parent_type is None
        assert {"BaseAsset", "RegulatedRecord"} <= set(facility_ot.implements)
        assert syndicated_ot.parent_type == "CreditFacility"
        assert {"BaseAsset", "RegulatedRecord"} <= set(syndicated_ot.implements)
        assert prop_ot.parent_type is None
        assert {"PledgeableAsset", "BaseAsset"} <= set(prop_ot.implements)

        approval_prop = next(p for p in facility_ot.properties if p.name == "approval_status")
        assert approval_prop.value_type_name == "ApprovalStatusVT"
        assert approval_prop.value_type == "enum"
        assert set(approval_prop.enum_values) == {"DRAFT", "APPROVED", "REJECTED"}

        # Idempotent re-import must be a strict no-op without bumping ontology revision
        rev_before = store.get_ontology_revision()
        res2 = importer.import_package(
            schema_yaml=_PALANTIR_LENDING_YAML,
            document_id="doc-main",
            document_title="Palantir Lending Spec",
        )
        assert res2.event_ids == []
        assert res2.ontology_revision == res1.ontology_revision == rev_before
        assert store.get_ontology_revision() == rev_before

        # LinkML export round-trip directly from stored SQLite v12 Ontology records
        built = LinkMLSchemaBuilder().build(
            title="Palantir Lending Round-Trip",
            source_id="palantir-roundtrip",
            extraction=ExtractionResult(
                rules=store.list_rules(document_id="doc-main"),
                constraints=store.list_constraints(document_id="doc-main"),
            ),
            object_types=[
                t for t in store.list_types() if "doc-main" in (t.source_doc_ids or [])
            ],
            interfaces=store.list_interfaces(document_id="doc-main"),
            value_types=store.list_value_types(document_id="doc-main"),
        )
        assert built.valid, built.validation_issues
        assert validate_linkml_schema(built.schema_dict) == []
        exported = yaml.safe_load(built.yaml_text)
        assert "ApprovalStatusVT" in exported["enums"]
        assert "PledgeableAsset" in exported["classes"]
        assert exported["classes"]["PledgeableAsset"].get("abstract") is True
        assert exported["classes"]["SyndicatedLoan"].get("is_a") == "CreditFacility"
        assert "RegulatedRecord" in (exported["classes"]["CreditFacility"].get("mixins") or [])

        # Import a second doc sharing RegulatedRecord & ApprovalStatusVT + exclusive ones
        res_overlay = importer.import_package(
            schema_yaml=_SHARED_OVERLAY_YAML,
            document_id="doc-overlay",
            document_title="Shared Overlay",
        )
        assert res_overlay.interfaces_upserted >= 2
        assert res_overlay.value_types_upserted >= 2
        assert store.get_interface("OverlayOnlyInterface") is not None
        assert store.get_value_type("OverlayOnlyVT") is not None

        # Deleting doc-overlay deletes exclusive Interface/ValueType, preserves shared ones
        gc = store.remove_document_references("doc-overlay")
        assert gc["deleted_interfaces"] == 1
        assert gc["updated_interfaces"] == 1
        assert gc["deleted_value_types"] == 1
        assert gc["updated_value_types"] == 1
        assert store.get_interface("OverlayOnlyInterface") is None
        assert store.get_value_type("OverlayOnlyVT") is None
        shared_iface = store.get_interface("RegulatedRecord")
        shared_vt = store.get_value_type("ApprovalStatusVT")
        assert shared_iface is not None and shared_iface.source_document_ids == ["doc-main"]
        assert shared_vt is not None and shared_vt.source_document_ids == ["doc-main"]
    finally:
        db.close()


def test_unified_simulate_change_existing_object_and_new_object_rest_and_mcp(
    tmp_path: Path,
) -> None:
    """Verify unified simulate_change (REST & MCP) in both existing_object and new_object modes."""
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.import_linkml_package(
            schema_yaml=_PALANTIR_LENDING_YAML,
            document_id="doc-sim-main",
            compile_wiki=False,
        )

        # Populate an existing SyndicatedLoan Object + prohibited link to an Insurer
        loan_ent = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-loan-1",
                name="Apex_Syndicated_2027",
                entity_type="SyndicatedLoan",
                properties={
                    "compliance_id": "CMP-1001",
                    "ltv_ratio": 60.0,
                    "approval_status": "APPROVED",
                    "tranche_count": 3,
                },
                source_doc_ids=["doc-sim-main"],
            )
        )
        insurer_ent = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-ins-1",
                name="SanctionedUnderwriter",
                entity_type="Insurer",
                properties={"am_best_rating": "B"},
                source_doc_ids=["doc-sim-main"],
            )
        )
        kb.graph_store.add_link(
            RelationLink(
                id="lk-prohib-1",
                source_entity_id=loan_ent.id,
                relation_type="RESTRICTED_COUNTERPARTY",
                target_entity_id=insurer_ent.id,
                status="prohibited",
                source_doc_id="doc-sim-main",
                evidence_excerpt="SanctionedUnderwriter is prohibited for Apex_Syndicated_2027.",
            )
        )

        # --- Mode A: existing_object mutation (REST) ---
        ok_existing = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "entity": "Apex_Syndicated_2027",
                "set_properties": {"ltv_ratio": 65.0, "approval_status": "APPROVED"},
            },
        ).json()
        assert ok_existing["mode"] == "existing_object"
        assert ok_existing["verdict"] == "allow", ok_existing
        assert ok_existing["valid"] is True
        assert ok_existing["object"]["hypothetical"] is False
        assert ok_existing["object"]["baseline_properties"]["ltv_ratio"] == 60.0
        assert ok_existing["object"]["simulated_properties"]["ltv_ratio"] == 65.0

        # Existing object breaching numeric constraint + invalid ValueType + prohibited link + Rule
        blocked_existing = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "entity": "Apex_Syndicated_2027",
                "set_properties": {"ltv_ratio": 92.0, "approval_status": "UNKNOWN_STATE"},
                "add_links": [
                    {
                        "relation_type": "RESTRICTED_COUNTERPARTY",
                        "target": "SanctionedUnderwriter",
                    }
                ],
            },
        ).json()
        assert blocked_existing["mode"] == "existing_object"
        assert blocked_existing["verdict"] == "block"
        assert blocked_existing["valid"] is False
        assert blocked_existing["allowed"] is False
        ex_codes = {v["code"] for v in blocked_existing["violations"]}
        assert {"above_maximum", "invalid_value_type", "prohibited_link_violation"} <= ex_codes
        assert any(
            c["target_property"] == "ltv_ratio"
            for c in blocked_existing["newly_breached_constraints"]
        )
        assert any(
            r["name"] == "Elevated LTV Escalation" for r in blocked_existing["triggered_rules"]
        )

        # Verify SQLite remained strictly untouched (read-only simulation)
        persisted = kb.graph_store.get_entity(loan_ent.id)
        assert persisted is not None and persisted.properties["ltv_ratio"] == 60.0

        # --- Mode A via MCP ontology_simulate_change ---
        mcp_existing = _mcp_call(
            client,
            "tools/call",
            {
                "name": "ontology_simulate_change",
                "arguments": {
                    "entity": "Apex_Syndicated_2027",
                    "set_properties": {"ltv_ratio": 74.0},
                },
            },
            req_id=10,
        )["structuredContent"]
        assert mcp_existing["mode"] == "existing_object"
        assert mcp_existing["verdict"] == "warn"
        assert any(r["name"] == "Elevated LTV Escalation" for r in mcp_existing["triggered_rules"])

        # --- Mode B: hypothetical new_object pre-validation (REST & MCP) ---
        valid_new = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "object_type": "SyndicatedLoan",
                "properties": {
                    "compliance_id": "CMP-2027",
                    "ltv_ratio": 62.5,
                    "approval_status": "APPROVED",
                    "tranche_count": 2,
                },
                "links": [
                    {"relation_type": "SECURED_BY", "target_type": "CommercialProperty"},
                ],
            },
        ).json()
        assert valid_new["mode"] == "new_object"
        assert valid_new["verdict"] == "allow", valid_new
        assert valid_new["valid"] is True
        assert valid_new["object"]["hypothetical"] is True
        assert valid_new["object"]["parent_type"] == "CreditFacility"
        assert {"BaseAsset", "RegulatedRecord"} <= set(valid_new["object"]["implements"])

        # Hypothetical new_object missing Interface required prop + ValueType + Constraint + Rule
        invalid_new_mcp = _mcp_call(
            client,
            "tools/call",
            {
                "name": "ontology_simulate_change",
                "arguments": {
                    "object_type": "SyndicatedLoan",
                    "properties": {
                        "ltv_ratio": 88.0,
                        "approval_status": "BOGUS_VALUE",
                        "tranche_count": 2,
                    },
                },
            },
            req_id=11,
        )["structuredContent"]
        assert invalid_new_mcp["mode"] == "new_object"
        assert invalid_new_mcp["verdict"] == "block"
        assert invalid_new_mcp["valid"] is False
        assert "compliance_id" in invalid_new_mcp["missing_required_properties"]
        new_codes = {v["code"] for v in invalid_new_mcp["violations"]}
        assert {"missing_required_property", "invalid_value_type", "above_maximum"} <= new_codes
        assert any(
            r["name"] == "Elevated LTV Escalation"
            for r in invalid_new_mcp["triggered_rules"]
        )

        # Unknown object_type is cleanly blocked
        unknown_new = client.post(
            "/api/v2/ontologies/simulate",
            json={"object_type": "NonExistentType", "properties": {"x": 1}},
        ).json()
        assert unknown_new["mode"] == "new_object"
        assert unknown_new["verdict"] == "block"
        assert any(v["code"] == "unknown_object_type" for v in unknown_new["violations"])


def test_interface_polymorphic_multihop_paths_hierarchy_and_impact(tmp_path: Path) -> None:
    """Verify 2-hop Interface-polymorphic LinkType paths, hierarchy, and impact analysis."""
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.import_linkml_package(
            schema_yaml=_PALANTIR_LENDING_YAML,
            document_id="doc-poly",
            compile_wiki=False,
        )

        # Populate live Objects implementing PledgeableAsset and CreditFacility for affected_objects
        kb.graph_store.upsert_entity(
            EntityInstance(
                id="obj-prop-1",
                name="OneIFC_Tower",
                entity_type="CommercialProperty",
                properties={"valuation_usd": 500000000, "occupancy_pct": 94.0},
                source_doc_ids=["doc-poly"],
            )
        )
        kb.graph_store.upsert_entity(
            EntityInstance(
                id="obj-loan-1",
                name="Facility_HK_01",
                entity_type="SyndicatedLoan",
                properties={"ltv_ratio": 55.0, "approval_status": "APPROVED"},
                source_doc_ids=["doc-poly"],
            )
        )

        # 1. Multi-hop polymorphic path: SyndicatedLoan -> Insurer (2 hops via PledgeableAsset)
        two_hop = client.post(
            "/api/v2/ontologies/reasoning/paths",
            json={
                "source_type": "SyndicatedLoan",
                "target_type": "Insurer",
                "polymorphic": True,
                "include_interface_bindings": True,
                "directed": True,
                "max_depth": 4,
            },
        ).json()
        assert two_hop["found"] is True
        best_2hop = two_hop["paths"][0]
        assert best_2hop["hop_count"] == 2
        assert [st["relation_type"] for st in best_2hop["steps"]] == ["SECURED_BY", "INSURED_BY"]
        assert best_2hop["uses_polymorphism"] is True
        assert "PledgeableAsset" in best_2hop["via_interfaces"]
        # Ensure zero raw is_a / HAS_SUBCLASS / MIXIN hops across all returned paths
        for p in two_hop["paths"]:
            for st in p["steps"]:
                assert st["edge_kind"] in {"link_type", "polymorphic_link_type"}
                assert st["relation_type"] not in {"IS_A", "HAS_SUBCLASS", "MIXIN", "IMPLEMENTS"}

        # 1-hop polymorphic path: SyndicatedLoan -> CommercialProperty via PledgeableAsset
        one_hop = client.get(
            "/api/v2/ontologies/reasoning/paths",
            params={
                "source_type": "SyndicatedLoan",
                "target_type": "CommercialProperty",
                "polymorphic": "true",
                "directed": "true",
            },
        ).json()
        assert one_hop["found"] is True
        assert one_hop["paths"][0]["hop_count"] == 1
        assert one_hop["paths"][0]["steps"][0]["relation_type"] == "SECURED_BY"
        assert one_hop["paths"][0]["steps"][0]["edge_kind"] == "polymorphic_link_type"
        assert "PledgeableAsset" in one_hop["paths"][0]["via_interfaces"]

        # Non-polymorphic directed path SyndicatedLoan -> CommercialProperty does not exist
        strict = client.post(
            "/api/v2/ontologies/reasoning/paths",
            json={
                "source_type": "SyndicatedLoan",
                "target_type": "CommercialProperty",
                "polymorphic": False,
                "directed": True,
            },
        ).json()
        assert strict["found"] is False

        # 2. Type & Interface Hierarchy Analysis
        full_hier = client.get("/api/v2/ontologies/reasoning/hierarchy").json()
        assert full_hier["found"] is True
        assert {"BaseAsset", "RegulatedRecord"} <= set(full_hier["interface_roots"])
        assert full_hier["interface_bindings"]["PledgeableAsset"] == ["CommercialProperty"]
        assert set(full_hier["interface_bindings"]["RegulatedRecord"]) == {
            "CreditFacility",
            "SyndicatedLoan",
        }

        # 3. Impact on Interface PledgeableAsset: implementing_object_types & affected_objects
        iface_impact = client.post(
            "/api/v2/ontologies/reasoning/impact",
            json={"target": "PledgeableAsset", "target_kind": "interface"},
        ).json()
        assert iface_impact["found"] is True
        assert iface_impact["target_kind"] == "interface"
        assert iface_impact["implementing_object_types"] == ["CommercialProperty"]
        assert {"SECURED_BY", "INSURED_BY"} <= {
            lt["api_name"] for lt in iface_impact["referencing_link_types"]
        }
        assert sum(iface_impact["affected_objects"].values()) >= 1

        # Impact Analysis on ApprovalStatusVT verifies affected_objects count
        vt_impact = client.get(
            "/api/v2/ontologies/reasoning/impact",
            params={"target": "ApprovalStatusVT", "target_kind": "value_type"},
        ).json()
        assert vt_impact["found"] is True
        assert vt_impact["using_properties"] == ["approval_status"]
        assert vt_impact["affected_objects"]["object_count_referencing_value_type"] == 1


def test_palantir_ontology_manager_diagnostics_flat_schema(tmp_path: Path) -> None:
    """Verify diagnose_ontology flat counts and Palantir Ontology Manager health categories."""
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.import_linkml_package(
            schema_yaml=_PALANTIR_LENDING_YAML,
            document_id="doc-diag",
            compile_wiki=False,
        )

        # Populate one registered ObjectType (SyndicatedLoan) and one UNREGISTERED ObjectType
        kb.graph_store.upsert_entity(
            EntityInstance(
                id="obj-reg-1",
                name="Loan_Active_01",
                entity_type="SyndicatedLoan",
                properties={"ltv_ratio": 50.0, "approval_status": "APPROVED"},
                source_doc_ids=["doc-diag"],
            )
        )
        kb.graph_store.upsert_entity(
            EntityInstance(
                id="obj-unreg-1",
                name="LegacyImportRow_99",
                entity_type="AdHocLegacyRecord",
                properties={"raw_note": "unregistered"},
                source_doc_ids=["doc-diag"],
            )
        )

        rest_diag = client.get("/api/v2/ontologies/diagnostics").json()
        mcp_diag = _mcp_call(
            client,
            "tools/call",
            {"name": "ontology_diagnose_schema", "arguments": {}},
            req_id=20,
        )["structuredContent"]
        res_diag = json.loads(
            _mcp_call(client, "resources/read", {"uri": "ontology://diagnostics"}, req_id=21)[
                "contents"
            ][0]["text"]
        )

        for diag in (rest_diag, mcp_diag, res_diag):
            # Flat counts present; zero TBox/ABox/DL legacy keys
            for forbidden in (
                "tbox",
                "abox",
                "schema_counts",
                "instance_counts",
                "uninstantiated_classes",
                "orphan_classes",
                "undeclared_entity_types",
            ):
                assert forbidden not in diag

            counts = diag["counts"]
            assert {
                "object_types",
                "link_types",
                "interfaces",
                "value_types",
                "rules",
                "constraints",
                "objects",
                "links",
                "domains",
                "linkml_packages",
                "documents",
            } <= set(counts)
            assert counts["interfaces"] == 3
            assert counts["value_types"] == 2
            assert counts["objects"] == 2
            assert counts["linkml_packages"] == 1

            # Populated vs unpopulated ObjectTypes
            assert "SyndicatedLoan" not in diag["unpopulated_object_types"]
            assert "CommercialProperty" in diag["unpopulated_object_types"]
            assert "Insurer" in diag["unpopulated_object_types"]

            # Unlinked ObjectTypes, unregistered ObjectTypes, and unused ValueTypes
            assert "StandaloneMemo" in diag["unlinked_object_types"]
            assert "SyndicatedLoan" not in diag["unlinked_object_types"]
            assert "AdHocLegacyRecord" in diag["unregistered_object_types"]
            assert "UnusedStatusVT" in diag["unused_value_types"]
            assert "ApprovalStatusVT" not in diag["unused_value_types"]
