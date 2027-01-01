"""Tests for Ontology Schema reasoning, validation, diagnostics, REST v2 & MCP."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.models.drive import DriveRemoteFile
from doc_tor.models.ontology import EntityInstance, OntologyConstraint
from doc_tor.ontology.evaluator import ConstraintEvaluator
from doc_tor.ontology.linkml_importer import LinkMLImporter

_CREDIT_SCHEMA_YAML = """
id: https://doc-tor.local/schemas/credit_lending_schema
name: credit_lending_schema
title: Credit Lending Schema Ontology
description: Schema-only LinkML ontology with hierarchy, mixins, enums, links, rules.
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
annotations:
  doc_tor_domains:
    - api_name: credit_risk
      display_name: Credit Risk
enums:
  RiskGradeEnum:
    description: Internal credit risk grade
    permissible_values:
      AAA:
        description: Prime quality
        meaning: CREDIT:GRADE_AAA
      BBB:
        description: Investment grade
        meaning: CREDIT:GRADE_BBB
      HIGH_RISK:
        description: Sub-investment grade
  UnusedLegacyEnum:
    description: Deprecated unused enum for diagnostics testing
    permissible_values:
      LEGACY_A:
        description: Old flag
slots:
  id:
    identifier: true
    range: string
    required: true
  name:
    range: string
  desk_code:
    range: string
    pattern: "^[A-Z]{2,3}-\\\\d{2}$"
    description: Originating desk code
  loan_code:
    range: string
    required: true
    pattern: "^LN-\\\\d{4}$"
    description: Unique loan reference code
  ltv:
    range: float
    minimum_value: 0.0
    maximum_value: 80.0
    description: Loan-to-value ratio (%)
    annotations:
      unit: "%"
  principal:
    range: float
    minimum_value: 1000.0
    description: Principal loan amount
  risk_grade:
    range: RiskGradeEnum
    required: true
    description: Assigned credit risk rating
  tags:
    range: string
    multivalued: true
    description: Optional categorization tags
  audit_stamp:
    range: date
    description: Audit date stamp
  originated_by:
    range: Counterparty
    multivalued: false
    description: Originating institutional lender or broker
  secured_by:
    range: Collateral
    multivalued: true
    description: Underlying collateral securing the credit facility
classes:
  DocumentOntologyModel:
    tree_root: true
    description: Helper root container
  AuditableMixin:
    abstract: true
    description: Mixin providing audit metadata
    slots:
      - audit_stamp
  BaseFinancialRecord:
    abstract: true
    description: Abstract financial record base class
    slots:
      - id
      - name
      - desk_code
  Counterparty:
    is_a: BaseFinancialRecord
    description: Institutional borrower or lender counterparty
  Collateral:
    is_a: BaseFinancialRecord
    abstract: true
    description: Abstract asset pledged as collateral
    attributes:
      appraised_value:
        range: float
        minimum_value: 1.0
        description: Appraised market value
  ResidentialProperty:
    is_a: Collateral
    description: Residential real estate collateral
    attributes:
      postcode:
        range: string
        description: Property postal code
  Loan:
    is_a: BaseFinancialRecord
    mixins:
      - AuditableMixin
    description: General credit facility
    slots:
      - loan_code
      - ltv
      - principal
      - risk_grade
      - tags
      - originated_by
      - secured_by
    rules:
      - title: High LTV Senior Review
        description: Loans above 70% LTV require senior credit committee approval
        preconditions:
          description: "ltv > 70"
        postconditions:
          description: Escalate to Senior Credit Committee
        annotations:
          modality: if_then
          status: active
    invariants:
      - title: Positive Principal Invariant
        description: Principal must be strictly positive
        expression: "principal > 0"
  MortgageLoan:
    is_a: Loan
    description: Residential mortgage loan subclass
    attributes:
      amortization_years:
        range: integer
        minimum_value: 5
        maximum_value: 35
        description: Mortgage amortization term in years
  OrphanAuditNote:
    description: ""
    attributes:
      note_text:
        range: string
"""

_CONFLICTING_OVERLAY_YAML = """
id: https://doc-tor.local/schemas/credit_overlay_conflict
name: credit_overlay_conflict
title: Conflicting Credit Overlay
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
annotations:
  doc_tor_domains:
    - api_name: credit_risk
      display_name: Credit Risk
enums:
  RiskGradeEnum:
    permissible_values:
      AAA: {}
      CCC: {}
slots:
  ltv:
    range: integer
    minimum_value: 90.0
classes:
  Loan:
    slots:
      - ltv
"""

_EMBEDDED_BUNDLE_YAML = """
id: https://doc-tor.local/schemas/payment_bundle_single
name: payment_bundle_single
title: Payment Gateway Single-File Bundle
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
annotations:
  doc_tor_domains:
    - api_name: payments
      display_name: Payments
classes:
  GatewayNode:
    description: Payment processing node
    attributes:
      latency_ms:
        range: float
        maximum_value: 200.0
      tier:
        range: string
    rules:
      - title: Latency Circuit Breaker
        preconditions:
          description: "latency_ms > 150"
        postconditions:
          description: Trigger circuit breaker alert
        annotations:
          modality: if_then
entities:
  - id: gw-1
    name: PayCore-HK
    entity_type: GatewayNode
    properties:
      latency_ms: 120
      tier: gold
stateful_links: []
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
    headers: dict[str, str] | None = None,
    req_id: int = 1,
) -> dict[str, Any]:
    resp = client.post(
        "/mcp",
        headers=headers or {},
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "error" not in body, f"MCP error: {body}"
    return body["result"]


def test_optional_data_yaml_preservation_and_schema_only_linkml_export(tmp_path: Path) -> None:
    """Verify optional data_yaml, schema survival on rebuild, and schema-only export."""
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb

        # 1. Import schema-only LinkML YAML WITHOUT passing data_yaml!
        imp = kb.import_linkml_package(
            schema_yaml=_CREDIT_SCHEMA_YAML,
            document_id="doc-credit-schema",
            compile_wiki=False,
        )
        assert imp["document_id"] == "doc-credit-schema"
        assert imp["entities_upserted"] == 0
        assert imp["object_types_upserted"] >= 4
        assert imp["link_types_upserted"] >= 2
        assert imp["rules_upserted"] >= 2  # classes.Loan.rules + classes.Loan.invariants ran!

        # 2. Import embedded single-file bundle WITHOUT passing data_yaml!
        bundle_imp = kb.import_linkml_package(
            schema_yaml=_EMBEDDED_BUNDLE_YAML,
            document_id="doc-pay-bundle",
            compile_wiki=False,
        )
        assert bundle_imp["entities_upserted"] == 1
        assert bundle_imp["rules_upserted"] == 1

        # 3. Database.list_document_linkml_packages ordered by updated_at DESC + doc filter
        all_pkgs = kb.db.list_document_linkml_packages()
        assert len(all_pkgs) == 2
        assert all_pkgs[0]["document_id"] == "doc-pay-bundle"
        assert all_pkgs[1]["document_id"] == "doc-credit-schema"
        filtered_pkgs = kb.db.list_document_linkml_packages(document_id="doc-credit-schema")
        assert len(filtered_pkgs) == 1
        assert filtered_pkgs[0]["import_mode"] == "schema_only"

        # 4. Regression: deleting another doc + rebuild must NOT wipe Ontology Schema!
        assert kb.delete_document("doc-pay-bundle") is True
        rebuild_res = client.post("/api/v2/ontologies/rebuild", json={})
        assert rebuild_res.status_code == 200

        # Zero instances remain, yet ALL schema types, properties & LinkTypes survive!
        assert kb.graph_store.list_entities() == []
        loan_ot = kb.graph_store.get_type("Loan")
        assert loan_ot is not None
        assert any(p.name == "ltv" and p.max_value == 80.0 for p in loan_ot.properties)
        assert kb.graph_store.get_type("MortgageLoan") is not None
        lt_apis = {lt.api_name for lt in kb.graph_store.list_link_types()}
        assert {"ORIGINATED_BY", "SECURED_BY"} <= lt_apis
        dom = kb.graph_store.get_domain("credit_risk")
        assert dom is not None
        assert "Loan" in dom.object_types
        assert "SECURED_BY" in dom.link_types

        # 5. Zero-instance export_kb_linkml() & export_domain_linkml() emit real merged schema
        kb_export = kb.export_kb_linkml()
        assert kb_export.valid is True
        assert kb_export.schema_source == "imported"
        assert "MortgageLoan" in kb_export.yaml_text
        assert "BaseFinancialRecord" in kb_export.yaml_text
        assert "RiskGradeEnum" in kb_export.yaml_text
        assert "SECURED_BY" in kb_export.yaml_text or "secured_by" in kb_export.yaml_text
        assert kb_export.stats["domain_classes"] >= 4
        assert kb_export.stats["enums"] >= 2

        dom_export = client.get("/api/v2/ontologies/domains/credit_risk/linkml")
        assert dom_export.status_code == 200
        dom_body = dom_export.json()
        assert dom_body["valid"] is True
        assert "MortgageLoan" in dom_body["yaml_text"]
        assert "RiskGradeEnum" in dom_body["yaml_text"]

        # Verify parse_yaml_pair standalone behavior on schema-only & bundle
        importer = LinkMLImporter(kb.graph_store)
        s_dict, d_dict = importer.parse_yaml_pair(_CREDIT_SCHEMA_YAML)
        assert "classes" in s_dict
        assert d_dict["entities"] == []
        assert "rules" not in d_dict  # omitted so classes[*].rules runs


def test_evaluator_entity_type_ancestors_pattern_equality_and_kinetic_whatif(
    tmp_path: Path,
) -> None:
    """Verify entity_type/is_a constraint matching, pattern & == handlers, and Kinetic What-If."""
    # 1. Direct unit test of ConstraintEvaluator fixes
    mortgage = EntityInstance(
        id="e-m1",
        name="Mortgage_2027_001",
        entity_type="MortgageLoan",
        properties={
            "ltv": "92%",
            "loan_code": "BAD-CODE",
            "currency": "HKD",
            "coupon": "5.0%",
        },
    )
    constraints = [
        OntologyConstraint(
            id="c-ltv",
            document_id="d1",
            name="Loan.ltv <= 80",
            constraint_type="threshold",
            target_entity="Loan",  # superclass of MortgageLoan!
            target_property="ltv",
            operator="<=",
            value="80%",
            severity="hard",
        ),
        OntologyConstraint(
            id="c-pat",
            document_id="d1",
            name="Loan.loan_code pattern",
            constraint_type="pattern",
            target_entity="Loan",
            target_property="loan_code",
            operator="",
            value=r"^LN-\d{4}$",
            severity="hard",
        ),
        OntologyConstraint(
            id="c-eq-str",
            document_id="d1",
            name="Currency == HKD",
            constraint_type="threshold",
            target_entity="MortgageLoan",
            target_property="currency",
            operator="==",
            value="HKD",
            severity="hard",
        ),
        OntologyConstraint(
            id="c-eq-num-fail",
            document_id="d1",
            name="Coupon == 4.5%",
            constraint_type="threshold",
            target_entity="MortgageLoan",
            target_property="coupon",
            operator="=",
            value="4.5%",
            severity="hard",
        ),
        OntologyConstraint(
            id="c-bad-regex",
            document_id="d1",
            name="Unsafe nested regex",
            constraint_type="pattern",
            target_entity="Loan",
            target_property="loan_code",
            operator="pattern",
            value=r"(a+)+$",
            severity="soft",
        ),
    ]
    report = ConstraintEvaluator().evaluate(
        scope="unit",
        title="Type & Ancestor Evaluation",
        entities=[mortgage],
        constraints=constraints,
        type_ancestors={"MortgageLoan": {"Loan", "BaseFinancialRecord"}},
    )
    by_id = {c.constraint_id: c for c in report.checks}
    assert by_id["c-ltv"].status == "breach"
    assert by_id["c-ltv"].matched_entity == "Mortgage_2027_001"
    assert by_id["c-pat"].status == "breach"
    assert by_id["c-eq-str"].status == "pass"
    assert by_id["c-eq-num-fail"].status == "breach"
    assert by_id["c-bad-regex"].status == "info"

    # 2. End-to-end Kinetic What-If against schema-only LinkML Ontology Schema constraints!
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.import_linkml_package(schema_yaml=_CREDIT_SCHEMA_YAML, compile_wiki=False)
        assert kb.graph_store.list_entities() == []

        sim_resp = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "entity": "Hypothetical_Mortgage_99",
                "object_type": "MortgageLoan",
                "set_properties": {
                    "ltv": 95,
                    "loan_code": "INVALID",
                },
            },
        )
        assert sim_resp.status_code == 200
        sim = sim_resp.json()
        assert sim["verdict"] == "block"
        assert sim["allowed"] is False
        breached_props = {c["target_property"] for c in sim["newly_breached_constraints"]}
        assert "ltv" in breached_props
        assert "loan_code" in breached_props
        assert any(tr["name"] == "High LTV Senior Review" for tr in sim["triggered_rules"])


def test_schema_reasoning_and_rest_v2_endpoints_schema_only(tmp_path: Path) -> None:
    """Exercise converged Palantir Ontology REST v2 schema, reasoning, simulate & diagnostics."""
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.import_linkml_package(
            schema_yaml=_CREDIT_SCHEMA_YAML,
            document_id="doc-credit-main",
            compile_wiki=False,
        )
        assert kb.graph_store.list_entities() == []

        # 0. Removed legacy routes must return 404
        assert client.get("/api/v2/ontologies/enums").status_code == 404
        assert client.get("/api/v2/ontologies/reasoning/schema").status_code == 404
        assert (
            client.post(
                "/api/v2/ontologies/reasoning/validate",
                json={"object_type": "MortgageLoan", "properties": {}},
            ).status_code
            == 404
        )

        # 1. GET /api/v2/ontologies/schema, /{domain}/schema, and POST /schema/query
        for sq in (
            client.get("/api/v2/ontologies/schema?domain=credit_risk&include_inherited=true"),
            client.get("/api/v2/ontologies/credit_risk/schema?include_inherited=true"),
            client.post(
                "/api/v2/ontologies/schema/query",
                json={"domain": "credit_risk", "include_inherited": True},
            ),
        ):
            assert sq.status_code == 200
            sq_data = sq.json()
            assert sq_data["counts"]["linkml_packages"] == 1
            assert sq_data["counts"]["value_types"] == 2
            assert sq_data["counts"]["interfaces"] >= 3
            ot_by_name = {o["name"]: o for o in sq_data["object_types"]}
            assert "MortgageLoan" in ot_by_name
            assert ot_by_name["MortgageLoan"]["parent_type"] == "Loan"
            assert ot_by_name["MortgageLoan"]["parent_chain"] == ["Loan"]
            assert {"BaseFinancialRecord", "AuditableMixin"} <= set(
                ot_by_name["MortgageLoan"]["effective_interfaces"]
            )
            eff_prop_names = {p["name"] for p in ot_by_name["MortgageLoan"]["effective_properties"]}
            assert {"amortization_years", "ltv", "desk_code", "audit_stamp"} <= eff_prop_names
            assert "id" in ot_by_name["MortgageLoan"]["identifier_slots"]

        # 2a. GET /api/v2/ontologies/interfaces
        if_resp = client.get("/api/v2/ontologies/interfaces?domain=credit_risk")
        assert if_resp.status_code == 200
        if_body = if_resp.json()
        assert if_body["total_count"] >= 3
        if_by_name = {item["name"]: item for item in if_body["data"]}
        assert {"BaseFinancialRecord", "AuditableMixin", "Collateral"} <= set(if_by_name)
        assert if_by_name["Collateral"]["implementing_object_types"] == ["ResidentialProperty"]

        # 2b. GET /api/v2/ontologies/value-types
        vt_resp = client.get("/api/v2/ontologies/value-types?domain=credit_risk&q=AAA")
        assert vt_resp.status_code == 200
        vt_body = vt_resp.json()
        assert vt_body["total_count"] == 1
        assert vt_body["data"][0]["name"] == "RiskGradeEnum"
        assert vt_body["data"][0]["permissible_values"][0]["meaning"] == "CREDIT:GRADE_AAA"

        # 3. GET /api/v2/ontologies/packages
        pkg_resp = client.get("/api/v2/ontologies/packages")
        assert pkg_resp.status_code == 200
        assert pkg_resp.json()["total_count"] == 1
        assert pkg_resp.json()["data"][0]["schema_name"] == "credit_lending_schema"

        # 4. POST /api/v2/ontologies/reasoning/paths (polymorphic Interface/parent LinkType!)
        path_resp = client.post(
            "/api/v2/ontologies/reasoning/paths",
            json={
                "source_type": "MortgageLoan",
                "target_type": "ResidentialProperty",
                "polymorphic": True,
                "include_interface_bindings": True,
                "directed": True,
                "max_depth": 4,
            },
        )
        assert path_resp.status_code == 200
        path_data = path_resp.json()
        assert path_data["found"] is True
        assert path_data["path_count"] >= 1
        best = path_data["paths"][0]
        assert best["hop_count"] == 1
        assert best["steps"][0]["relation_type"] == "SECURED_BY"
        assert best["steps"][0]["edge_kind"] == "polymorphic_link_type"
        assert best["uses_polymorphism"] is True
        assert "Collateral" in best["via_interfaces"]
        assert "SECURED_BY" in best["join_explanation"]
        # Zero raw is_a / HAS_SUBCLASS hops emitted
        assert all(
            st["edge_kind"] in {"link_type", "polymorphic_link_type"}
            for p in path_data["paths"]
            for st in p["steps"]
        )

        # Without polymorphism, directed path from MortgageLoan -> ResidentialProperty doesn't exist
        no_poly = client.post(
            "/api/v2/ontologies/reasoning/paths",
            json={
                "source_type": "MortgageLoan",
                "target_type": "ResidentialProperty",
                "polymorphic": False,
                "directed": True,
            },
        ).json()
        assert no_poly["found"] is False

        # 5. GET /api/v2/ontologies/reasoning/hierarchy
        hier_resp = client.get("/api/v2/ontologies/reasoning/hierarchy?object_type=MortgageLoan")
        assert hier_resp.status_code == 200
        hier = hier_resp.json()
        assert hier["found"] is True
        assert "BaseFinancialRecord" in hier["interface_roots"]
        assert "ResidentialProperty" in hier["interface_bindings"]["Collateral"]
        focus = hier["focus_type"]
        assert focus["parent_chain"] == ["Loan"]
        assert {"BaseFinancialRecord", "AuditableMixin"} <= set(focus["effective_interfaces"])
        assert any(
            p["name"] == "ltv" and p["inherited_from"] == "Loan"
            for p in focus["inherited_properties"]
        )
        assert any(lt["api_name"] == "SECURED_BY" for lt in focus["inherited_link_types"])
        assert any(r["name"] == "High LTV Senior Review" for r in focus["effective_rules"])
        assert any(c["target_property"] == "ltv" for c in focus["effective_constraints"])

        iface_hier = client.get(
            "/api/v2/ontologies/reasoning/hierarchy?interface=Collateral"
        ).json()
        assert iface_hier["found"] is True
        assert iface_hier["focus_type"]["kind"] == "interface"
        assert "ResidentialProperty" in iface_hier["focus_type"]["implementing_object_types"]

        # 6. POST /api/v2/ontologies/reasoning/impact
        #    (ObjectType, Interface, LinkType, ValueType, Property)
        imp_cls = client.post(
            "/api/v2/ontologies/reasoning/impact",
            json={"target": "Loan", "target_kind": "auto"},
        ).json()
        assert imp_cls["found"] is True
        assert imp_cls["target_kind"] == "object_type"
        assert "MortgageLoan" in imp_cls["child_object_types"]
        assert {lt["api_name"] for lt in imp_cls["referencing_link_types"]} >= {
            "ORIGINATED_BY",
            "SECURED_BY",
        }
        assert len(imp_cls["provenance_packages"]) == 1
        assert "affected_objects" in imp_cls

        imp_iface = client.post(
            "/api/v2/ontologies/reasoning/impact",
            json={"target": "Collateral", "target_kind": "interface"},
        ).json()
        assert imp_iface["found"] is True
        assert imp_iface["target_kind"] == "interface"
        assert "ResidentialProperty" in imp_iface["implementing_object_types"]
        assert "SECURED_BY" in {lt["api_name"] for lt in imp_iface["referencing_link_types"]}

        imp_lt = client.post(
            "/api/v2/ontologies/reasoning/impact",
            json={"target": "SECURED_BY", "target_kind": "link_type"},
        ).json()
        assert imp_lt["found"] is True
        dep_names = {d["object_type"] for d in imp_lt["dependent_object_types"]}
        dep_ifaces = {d["interface"] for d in imp_lt["dependent_interfaces"]}
        assert {"Loan", "MortgageLoan", "ResidentialProperty"} <= dep_names
        assert "Collateral" in dep_ifaces

        imp_vt = client.post(
            "/api/v2/ontologies/reasoning/impact",
            json={"target": "RiskGradeEnum", "target_kind": "value_type"},
        ).json()
        assert imp_vt["found"] is True
        assert imp_vt["target_kind"] == "value_type"
        assert "risk_grade" in imp_vt["using_properties"]
        assert any(d["object_type"] == "MortgageLoan" for d in imp_vt["dependent_object_types"])

        imp_prop = client.post(
            "/api/v2/ontologies/reasoning/impact",
            json={"target": "ltv", "target_kind": "property"},
        ).json()
        assert imp_prop["found"] is True
        assert imp_prop["target_kind"] == "property"
        assert len(imp_prop["governing_constraints"]) >= 1

        # 7. Unified POST /api/v2/ontologies/simulate (new_object pre-validation: allow/warn/block)
        valid_res = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "object_type": "MortgageLoan",
                "properties": {
                    "desk_code": "HK-01",
                    "loan_code": "LN-2027",
                    "ltv": 60.0,
                    "principal": 500000,
                    "risk_grade": "AAA",
                    "amortization_years": 25,
                    "tags": ["prime", "fixed"],
                    "audit_stamp": "2027-01-01",
                },
                "links": [
                    {"relation_type": "ORIGINATED_BY", "target_type": "Counterparty"},
                    {"relation_type": "SECURED_BY", "target_type": "ResidentialProperty"},
                ],
            },
        ).json()
        assert valid_res["mode"] == "new_object"
        assert valid_res["verdict"] == "allow", valid_res
        assert valid_res["valid"] is True
        assert valid_res["allowed"] is True
        assert valid_res["violations"] == []
        assert valid_res["object"]["parent_type"] == "Loan"
        assert {"BaseFinancialRecord", "AuditableMixin"} <= set(valid_res["object"]["implements"])

        # Warn candidate: valid bounds (75 <= 80) but triggers IF ltv > 70 rule!
        warn_res = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "object_type": "MortgageLoan",
                "properties": {
                    "desk_code": "HK-01",
                    "loan_code": "LN-2028",
                    "ltv": 75.0,
                    "principal": 300000,
                    "risk_grade": "BBB",
                    "amortization_years": 20,
                },
            },
        ).json()
        assert warn_res["mode"] == "new_object"
        assert warn_res["verdict"] == "warn", warn_res
        assert warn_res["valid"] is True
        assert any(r["name"] == "High LTV Senior Review" for r in warn_res["triggered_rules"])

        # Blocked candidate: multiple schema + link polymorphism + cardinality + invariant failures
        invalid_res = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "object_type": "MortgageLoan",
                "properties": {
                    "desk_code": "BAD",
                    "ltv": 95.0,
                    "principal": -100,
                    "risk_grade": "JUNK",
                    "amortization_years": "not-an-int",
                    "tags": "single-ok",
                },
                "links": [
                    {"relation_type": "ORIGINATED_BY", "target_type": "Counterparty"},
                    {"relation_type": "ORIGINATED_BY", "target_type": "Counterparty"},
                    {"relation_type": "SECURED_BY", "target_type": "Counterparty"},
                ],
            },
        ).json()
        assert invalid_res["mode"] == "new_object"
        assert invalid_res["verdict"] == "block"
        assert invalid_res["valid"] is False
        assert invalid_res["allowed"] is False
        assert "loan_code" in invalid_res["missing_required_properties"]
        codes = {v["code"] for v in invalid_res["violations"]}
        assert {
            "missing_required_property",
            "pattern_mismatch",
            "above_maximum",
            "below_minimum",
            "invalid_value_type",
            "type_mismatch",
            "cardinality_violation",
            "invalid_link_target_type",
            "invariant_violated",
        } <= codes

        # 8. GET /api/v2/ontologies/diagnostics (Palantir Ontology Manager flat view!)
        diag1 = client.get("/api/v2/ontologies/diagnostics").json()
        assert "schema_counts" not in diag1
        assert "instance_counts" not in diag1
        assert "orphan_classes" not in diag1
        assert "uninstantiated_classes" not in diag1
        assert "undeclared_entity_types" not in diag1
        assert diag1["counts"]["linkml_packages"] == 1
        assert diag1["counts"]["objects"] == 0
        assert diag1["counts"]["interfaces"] >= 3
        assert diag1["counts"]["value_types"] == 2
        assert "OrphanAuditNote" in diag1["unlinked_object_types"]
        assert "Loan" in diag1["unpopulated_object_types"]
        assert "UnusedLegacyEnum" in diag1["unused_value_types"]
        assert "OrphanAuditNote" in diag1["missing_descriptions"]["object_types"]
        assert diag1["conflicts"] == []

        # Import conflicting 2nd package -> cache invalidates automatically and conflicts detected!
        kb.import_linkml_package(
            schema_yaml=_CONFLICTING_OVERLAY_YAML,
            document_id="doc-credit-conflict",
            compile_wiki=False,
        )
        diag2 = client.get("/api/v2/ontologies/diagnostics").json()
        assert diag2["counts"]["linkml_packages"] == 2
        conflict_kinds = {c["kind"] for c in diag2["conflicts"]}
        assert "property_range_conflict" in conflict_kinds
        assert "incompatible_numeric_bounds" in conflict_kinds
        assert "value_type_divergence" in conflict_kinds


def test_mcp_new_tools_resources_and_drive_header_context_propagation(tmp_path: Path) -> None:
    """Verify converged 21 MCP tools, 6 resources, Drive header propagation, and sync."""
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb

        # 1. Verify tools/list (21 converged tools) and resources/list (6 resources)
        tools_res = _mcp_call(client, "tools/list")
        tools = {t["name"]: t for t in tools_res["tools"]}
        assert len(tools) == 21
        assert "ontology_query_schema" not in tools
        assert "ontology_reason_validate" not in tools
        for expected_tool in (
            "drive_sync_linkml",
            "ontology_get_schema",
            "ontology_simulate_change",
            "ontology_reason_paths",
            "ontology_analyze_impact",
            "ontology_diagnose_schema",
        ):
            assert expected_tool in tools

        # import_linkml_package requires ONLY schema_yaml (data_yaml is optional!)
        assert tools["import_linkml_package"]["inputSchema"]["required"] == ["schema_yaml"]

        resources_res = _mcp_call(client, "resources/list")
        res_uris = {r["uri"] for r in resources_res["resources"]}
        assert res_uris == {
            "ontology://summary",
            "ontology://domains",
            "ontology://linkml",
            "ontology://schema",
            "ontology://diagnostics",
            "drive://inbox",
        }

        # 2. Fake GoogleDriveRestProvider wired into kb.drive to verify HTTP header -> MCP -> Drive
        captured_calls: list[dict[str, Any]] = []
        standalone_yaml_bytes = _CREDIT_SCHEMA_YAML.encode("utf-8")

        class _FakeDriveRestProvider:
            def __init__(self, token: str) -> None:
                self.token = token

            def list_files(
                self,
                folder_ref: str,
                *,
                include_subfolders: bool = True,
                allowed_extensions: list[str] | None = None,
            ) -> tuple[str, str, list[DriveRemoteFile]]:
                captured_calls.append(
                    {
                        "op": "list_files",
                        "token": self.token,
                        "folder_ref": folder_ref,
                        "include_subfolders": include_subfolders,
                    }
                )
                return (
                    folder_ref,
                    f"https://drive.google.com/drive/folders/{folder_ref}",
                    [
                        DriveRemoteFile(
                            remote_file_id="drv-linkml-001",
                            name="credit_lending.linkml.yaml",
                            rel_path="LinkML/credit_lending.linkml.yaml",
                            mime_type="application/x-yaml",
                            size_bytes=len(standalone_yaml_bytes),
                            checksum="sha256:credit001",
                            modified_at="2027-01-01T06:00:00Z",
                            web_view_link="https://drive.google.com/file/d/drv-linkml-001/view",
                        )
                    ],
                )

            def download_file(
                self,
                remote_file: DriveRemoteFile,
                *,
                folder_ref: str = "",
            ) -> tuple[bytes, str]:
                captured_calls.append(
                    {
                        "op": "download_file",
                        "token": self.token,
                        "file_id": remote_file.remote_file_id,
                        "folder_ref": folder_ref,
                    }
                )
                return standalone_yaml_bytes, remote_file.name

            def download_by_id(self, file_id: str) -> bytes:
                captured_calls.append(
                    {"op": "download_by_id", "token": self.token, "file_id": file_id}
                )
                return standalone_yaml_bytes

            def read_root_file(self, folder_ref: str, filename: str) -> bytes | None:
                del folder_ref, filename
                return None

        kb.drive._user_rest_factory = lambda token: _FakeDriveRestProvider(token)

        drive_headers = {
            "X-DocTor-Drive-Token": "hdr-oauth-token-123",
            "X-DocTor-Drive-Folder-Id": "1CustomUserFolderABC",
            "X-DocTor-Drive-Folder-Name": "Credit%20Ontologies",
        }

        # 3. MCP drive_sync_linkml(action="list") uses HTTP Drive headers (zero hardcoded default!)
        list_res = _mcp_call(
            client,
            "tools/call",
            {"name": "drive_sync_linkml", "arguments": {"action": "list"}},
            headers=drive_headers,
            req_id=2,
        )["structuredContent"]
        assert list_res["folder_id"] == "1CustomUserFolderABC"
        assert list_res["total_count"] == 1
        assert list_res["pending_count"] == 1
        assert captured_calls[-1]["token"] == "hdr-oauth-token-123"
        assert captured_calls[-1]["folder_ref"] == "1CustomUserFolderABC"

        # Verify explicit tool arg overrides HTTP header token!
        sync_res = _mcp_call(
            client,
            "tools/call",
            {
                "name": "drive_sync_linkml",
                "arguments": {"access_token": "explicit-arg-token-999"},
            },
            headers=drive_headers,
            req_id=3,
        )["structuredContent"]
        assert sync_res["imported_count"] == 1
        assert sync_res["failed_count"] == 0
        assert any(c["token"] == "explicit-arg-token-999" for c in captured_calls)

        # Ensure watch was restored with user's configured folder name (not a hardcoded default)
        watches = kb.drive.list_watches()
        assert any(
            w.resolved_folder_id == "1CustomUserFolderABC" and w.name == "Credit Ontologies"
            for w in watches
        )

        # 4. Immediately analyze & reason over Drive-synced LinkML via converged MCP tools!
        batch_resp = client.post(
            "/mcp",
            headers=drive_headers,
            json=[
                {
                    "jsonrpc": "2.0",
                    "id": "t-get-schema-ot",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_get_schema",
                        "arguments": {"object_type": "MortgageLoan"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": "t-paths",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_reason_paths",
                        "arguments": {
                            "source_type": "MortgageLoan",
                            "target_type": "ResidentialProperty",
                            "polymorphic": True,
                            "include_interface_bindings": True,
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": "t-impact",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_analyze_impact",
                        "arguments": {"target": "Loan"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": "t-simulate",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_simulate_change",
                        "arguments": {
                            "object_type": "MortgageLoan",
                            "properties": {"loan_code": "LN-1001", "ltv": 90, "risk_grade": "AAA"},
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": "t-diag",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_diagnose_schema",
                        "arguments": {},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": "t-schema",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_get_schema",
                        "arguments": {
                            "domain": "credit_risk",
                            "kind": "all",
                            "include_inherited": True,
                        },
                    },
                },
            ],
        )
        assert batch_resp.status_code == 200
        by_id = {item["id"]: item["result"]["structuredContent"] for item in batch_resp.json()}
        assert by_id["t-get-schema-ot"]["object_types"][0]["parent_type"] == "Loan"
        assert by_id["t-paths"]["found"] is True
        assert by_id["t-paths"]["paths"][0]["steps"][0]["relation_type"] == "SECURED_BY"
        assert by_id["t-paths"]["paths"][0]["steps"][0]["edge_kind"] == "polymorphic_link_type"
        assert "MortgageLoan" in by_id["t-impact"]["child_object_types"]
        assert by_id["t-simulate"]["mode"] == "new_object"
        assert by_id["t-simulate"]["verdict"] == "block"
        assert any(v["code"] == "above_maximum" for v in by_id["t-simulate"]["violations"])
        assert by_id["t-diag"]["counts"]["linkml_packages"] == 1
        assert "OrphanAuditNote" in by_id["t-diag"]["unlinked_object_types"]
        assert len(by_id["t-schema"]["value_types"]) == 2
        assert len(by_id["t-schema"]["interfaces"]) >= 3
        assert len(by_id["t-schema"]["linkml_packages"]) == 1

        # 5. Read unified MCP resources + schema-only ontology://linkml
        schema_res = _mcp_call(client, "resources/read", {"uri": "ontology://schema"}, req_id=10)
        schema_json = json.loads(schema_res["contents"][0]["text"])
        assert "BaseFinancialRecord" in schema_json["interface_roots"]
        assert "Collateral" in schema_json["interface_bindings"]
        assert schema_json["counts"]["linkml_packages"] == 1

        diag_res = _mcp_call(
            client, "resources/read", {"uri": "ontology://diagnostics"}, req_id=11
        )
        diag_json = json.loads(diag_res["contents"][0]["text"])
        assert "OrphanAuditNote" in diag_json["unlinked_object_types"]
        assert "schema_counts" not in diag_json

        linkml_res = _mcp_call(client, "resources/read", {"uri": "ontology://linkml"}, req_id=12)
        linkml_yaml = linkml_res["contents"][0]["text"]
        assert "MortgageLoan" in linkml_yaml
        assert "RiskGradeEnum" in linkml_yaml

        # 6. Verify MCP import_linkml_package works with ONLY schema_yaml (no data_yaml!)
        mcp_imp = _mcp_call(
            client,
            "tools/call",
            {
                "name": "import_linkml_package",
                "arguments": {
                    "schema_yaml": _EMBEDDED_BUNDLE_YAML,
                    "document_id": "mcp-bundle-doc",
                },
            },
            req_id=13,
        )["structuredContent"]
        assert mcp_imp["document_id"] == "mcp-bundle-doc"
        assert mcp_imp["entities_upserted"] == 1

        # 7. Verify MCP drive_scan_pending honors HTTP Drive headers & calls scan with token
        scan_res = _mcp_call(
            client,
            "tools/call",
            {"name": "drive_scan_pending", "arguments": {"auto_import_linkml": False}},
            headers=drive_headers,
            req_id=14,
        )["structuredContent"]
        assert "scan" in scan_res
        assert any(
            c["op"] == "list_files" and c["token"] == "hdr-oauth-token-123"
            for c in captured_calls
        )
