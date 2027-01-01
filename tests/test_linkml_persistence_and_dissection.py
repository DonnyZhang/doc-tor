"""Regression tests for persisted LinkML packages, rich schema dissection, and v2 filters."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.models.drive import DriveItemStatus
from doc_tor.models.ontology import EntityInstance, RelationLink
from doc_tor.storage.database import SCHEMA_VERSION

_SCHEMA_ONLY_YAML = """
id: https://doc-tor.local/schemas/bond_trading_spec
name: bond_trading_spec
title: Bond Trading Domain Schema
description: Schema-only LinkML ontology with classes, relations, enums, rules, and constraints.
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
annotations:
  doc_tor_domains:
    - api_name: fixed_income
      display_name: Fixed Income
rules:
  - title: Top-Level Trade Audit Trail
    description: Every executed trade must record an audit reference.
    preconditions:
      description: Trade status is executed
    postconditions:
      description: Audit log entry is created
    annotations:
      modality: must
      status: active
enums:
  TradeSideEnum:
    description: Order execution direction
    permissible_values:
      BUY:
        description: Purchase bond
        meaning: FIX:54=1
      SELL:
        description: Sell bond
        meaning: FIX:54=2
  SettlementStatusEnum:
    description: Standalone unreferenced settlement status enum
    permissible_values:
      PENDING:
        description: Awaiting settlement
      SETTLED:
        description: Fully settled
slots:
  id:
    identifier: true
    range: string
    required: true
  name:
    range: string
  desk_code:
    range: string
    pattern: "^[A-Z]{3}-\\\\d{2}$"
    description: Trading desk identifier
    examples:
      - value: "HKD-01"
      - value: "USD-04"
  isin:
    range: string
    required: true
    pattern: "^[A-Z]{2}[A-Z0-9]{9}\\\\d$"
    description: International Securities Identification Number
    examples:
      - "HK0000012345"
  coupon_rate:
    range: float
    minimum_value: 0.0
    maximum_value: 25.0
    description: Annual coupon rate in percent
    annotations:
      unit: "%"
      constraint_expressions:
        - "coupon_rate >= 0.0"
  trade_side:
    range: TradeSideEnum
    required: true
    description: Buy or sell side
  counterparty:
    range: Counterparty
    multivalued: false
    description: Executing counterparty for the bond trade
  related_bonds:
    range: Bond
    multivalued: true
    description: Bonds covered by this trading desk
classes:
  DocumentOntologyModel:
    tree_root: true
    description: Helper root container that must be skipped
  BaseFinancialRecord:
    abstract: true
    slots:
      - id
      - name
      - desk_code
  Bond:
    is_a: BaseFinancialRecord
    description: Fixed-income debt instrument
    slots:
      - isin
      - coupon_rate
    attributes:
      face_value:
        range: float
        minimum_value: 100.0
        description: Face value per unit
    rules:
      - title: Coupon Disclosure Rule
        description: Coupon rate must be disclosed in term sheet
        preconditions:
          description: Bond is publicly issued
        postconditions:
          description: Term sheet lists coupon_rate
        elseconditions:
          description: Mark coupon as zero-coupon
        annotations:
          modality: must
          status: active
    invariants:
      - title: Non-negative face value
        description: Face value must stay strictly positive
        expression: "face_value > 0"
  Counterparty:
    is_a: BaseFinancialRecord
    description: Institutional trading counterparty
    slots:
      - related_bonds
  BondTrade:
    is_a: BaseFinancialRecord
    description: Executed bond trade event
    slots:
      - trade_side
      - counterparty
"""

_BUNDLE_EMPTY_RULES_YAML = """
id: https://doc-tor.local/schemas/bundle_empty_rules
name: bundle_empty_rules
title: Bundle With Empty Rules List
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
classes:
  ClearingRuleSet:
    description: Clearing rule class with embedded rule
    attributes:
      settlement_days:
        range: integer
        minimum_value: 1
        maximum_value: 5
    rules:
      - title: T+2 Settlement Rule
        description: Standard clearing completes within two business days.
        preconditions:
          description: Trade is matched
        postconditions:
          description: Settlement executes on T+2
entities: []
stateful_links: []
rules: []
constraints: []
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


def test_schema_only_drive_auto_import_persists_linkml_and_populates_endpoints(
    tmp_path: Path,
) -> None:
    drive_dir = tmp_path / "drive"
    linkml_dir = drive_dir / "LinkML"
    linkml_dir.mkdir(parents=True)
    (drive_dir / "bond_spec.md").write_text(
        "# Bond Trading Specification\n\nSchema-only ontology test document.\n",
        encoding="utf-8",
    )
    (linkml_dir / "bond_spec.schema.linkml.yaml").write_text(
        _SCHEMA_ONLY_YAML,
        encoding="utf-8",
    )

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        assert kb.db.schema_version() == SCHEMA_VERSION == 13

        watch = kb.drive.create_watch(
            name="Bond Watch",
            folder_ref=str(drive_dir),
            provider="local_mirror",
            auto_process_mode="manual_confirm",
        )
        scan1 = kb.drive.scan(watch_id=watch.id, auto_import_linkml=True)
        assert scan1["auto_imported_count"] == 1
        assert scan1["auto_import_failed_count"] == 0

        items = kb.db.list_drive_sync_items(watch_id=watch.id, include_artifacts=False)
        assert len(items) == 1
        item = items[0]
        assert item.sync_status == DriveItemStatus.PROCESSED.value
        assert item.document_id is not None
        doc_id = item.document_id

        # Summary counts on Drive sync item include link_types and enums
        assert item.extracted_summary["object_types"] == 3
        assert item.extracted_summary["link_types"] == 2
        assert item.extracted_summary["enums"] == 2
        assert item.extracted_summary["rules"] >= 3
        assert item.extracted_summary["constraints"] >= 5

        # 1. Raw YAML package persisted in document_linkml_packages
        pkg = kb.db.get_document_linkml_package(doc_id)
        assert pkg is not None
        assert "bond_trading_spec" in pkg["schema_yaml"]
        assert pkg["schema_id"] == "https://doc-tor.local/schemas/bond_trading_spec"
        assert pkg["schema_name"] == "bond_trading_spec"
        assert pkg["import_mode"] == "bundle"

        # 2. Abstract base non-meta slot + PropertySpec pattern/multivalued/examples preserved
        bond_type = kb.graph_store.get_type("Bond")
        assert bond_type is not None
        props_by_name = {p.name: p for p in bond_type.properties}
        assert "desk_code" in props_by_name
        assert props_by_name["desk_code"].pattern == "^[A-Z]{3}-\\d{2}$"
        assert props_by_name["desk_code"].examples == ["HKD-01", "USD-04"]
        assert props_by_name["isin"].examples == ["HK0000012345"]
        assert props_by_name["coupon_rate"].min_value == 0.0
        assert props_by_name["coupon_rate"].max_value == 25.0
        assert kb.graph_store.get_type("DocumentOntologyModel") is None

        # 3. GET /api/v1/documents/{doc_id}/linkml returns real imported YAML (not boilerplate)
        resp_linkml = client.get(f"/api/v1/documents/{doc_id}/linkml")
        assert resp_linkml.status_code == 200
        linkml_body = resp_linkml.json()
        assert linkml_body["schema_source"] == "imported"
        assert linkml_body["schema_name"] == "bond_trading_spec"
        assert "BondTrade" in linkml_body["yaml_text"]
        assert (
            "Auto-modeled LinkML ontology schema generated by doc-tor"
            not in linkml_body["yaml_text"]
        )
        assert linkml_body["stats"]["domain_classes"] == 3
        assert linkml_body["stats"]["enums"] == 2
        assert linkml_body["stats"]["data_instances"] == 0
        assert linkml_body["stats"]["rules"] >= 3
        assert linkml_body["stats"]["constraints"] >= 5

        resp_dl = client.get(f"/api/v1/documents/{doc_id}/linkml?download=schema")
        assert resp_dl.status_code == 200
        assert "BondTrade" in resp_dl.text

        # 4. GET /api/v1/documents/{doc_id}/dissection returns full schema with 0 instances
        resp_dissect = client.get(f"/api/v1/documents/{doc_id}/dissection")
        assert resp_dissect.status_code == 200
        dissect = resp_dissect.json()
        assert dissect["entities"] == []
        assert dissect["has_imported_linkml"] is True
        assert dissect["schema_source"] == "imported_linkml"
        assert {ot["name"] for ot in dissect["object_types"]} == {
            "Bond",
            "Counterparty",
            "BondTrade",
        }
        bond_ot = next(ot for ot in dissect["object_types"] if ot["name"] == "Bond")
        assert bond_ot["is_a"] == "BaseFinancialRecord"
        assert bond_ot["instance_count"] == 0
        assert {lt["api_name"] for lt in dissect["link_types"]} == {
            "COUNTERPARTY",
            "RELATED_BONDS",
        }
        lt_by_api = {lt["api_name"]: lt for lt in dissect["link_types"]}
        assert lt_by_api["COUNTERPARTY"]["cardinality"] == "ONE_TO_ONE"
        assert lt_by_api["COUNTERPARTY"]["instance_count"] == 0
        assert lt_by_api["RELATED_BONDS"]["cardinality"] == "ONE_TO_MANY"
        inv_rule = next(
            r for r in dissect["schema_rules"] if r["title"] == "Non-negative face value"
        )
        assert inv_rule["expression"] == "face_value > 0"
        assert {en["name"] for en in dissect["enums"]} == {
            "TradeSideEnum",
            "SettlementStatusEnum",
        }
        side_enum = next(en for en in dissect["enums"] if en["name"] == "TradeSideEnum")
        assert side_enum["values"][0]["meaning"] == "FIX:54=1"
        assert len(dissect["schema_rules"]) == 3
        assert len(dissect["rules"]) == 3
        assert len(dissect["constraints"]) >= 5
        assert dissect["summary"]["object_type_count"] == 3
        assert dissect["summary"]["link_type_count"] == 2
        assert dissect["summary"]["enum_count"] == 2
        assert dissect["summary"]["schema_rule_count"] == 3
        assert dissect["summary"]["has_imported_linkml"] is True

        # 5. /api/v2/ontologies/* supports document_id filtering
        other_res = kb.import_linkml_package(
            schema_yaml=_BUNDLE_EMPTY_RULES_YAML,
            data_yaml="entities: []\nstateful_links: []\nrules: []\nconstraints: []\n",
            document_id="doc-other-bundle",
            import_mode="bundle",
            compile_wiki=False,
        )
        assert other_res["document_id"] == "doc-other-bundle"

        resp_ot = client.get(f"/api/v2/ontologies/objectTypes?document_id={doc_id}")
        assert resp_ot.status_code == 200
        assert {o["name"] for o in resp_ot.json()["data"]} == {
            "Bond",
            "Counterparty",
            "BondTrade",
        }

        resp_lt = client.get(f"/api/v2/ontologies/linkTypes?document_id={doc_id}")
        assert resp_lt.status_code == 200
        assert {lt["api_name"] for lt in resp_lt.json()["data"]} == {
            "COUNTERPARTY",
            "RELATED_BONDS",
        }

        # 6. Pre-v11 backfill: delete package row, scan() re-imports once, next scan() is no-op
        with kb.db.lock, kb.db.conn:
            kb.db.conn.execute(
                "DELETE FROM document_linkml_packages WHERE document_id = ?", (doc_id,)
            )
        assert kb.db.get_document_linkml_package(doc_id) is None

        scan_backfill = kb.drive.scan(watch_id=watch.id, auto_import_linkml=True)
        assert scan_backfill["auto_imported_count"] == 1
        assert kb.db.get_document_linkml_package(doc_id) is not None

        scan_noop = kb.drive.scan(watch_id=watch.id, auto_import_linkml=True)
        assert scan_noop["auto_imported_count"] == 0

        # 7. Deleting document cascades document_linkml_packages row
        assert kb.db.delete_document(doc_id) is True
        assert kb.db.get_document_linkml_package(doc_id) is None


def test_bundle_mode_empty_rules_list_reads_class_rules(tmp_path: Path) -> None:
    drive_dir = tmp_path / "drive"
    linkml_dir = drive_dir / "LinkML"
    linkml_dir.mkdir(parents=True)
    (drive_dir / "clearing.md").write_text("# Clearing Specification\n", encoding="utf-8")
    (linkml_dir / "clearing.linkml.yaml").write_text(
        _BUNDLE_EMPTY_RULES_YAML,
        encoding="utf-8",
    )

    app = _make_app(tmp_path)
    with TestClient(app):
        kb = app.state.kb
        watch = kb.drive.create_watch(
            name="Clearing Watch",
            folder_ref=str(drive_dir),
            provider="local_mirror",
            auto_process_mode="manual_confirm",
        )
        scan = kb.drive.scan(watch_id=watch.id, auto_import_linkml=True)
        assert scan["auto_imported_count"] == 1

        items = kb.db.list_drive_sync_items(watch_id=watch.id, include_artifacts=False)
        doc_id = items[0].document_id
        assert doc_id is not None

        rules = kb.graph_store.list_rules(document_id=doc_id)
        assert [r.name for r in rules] == ["T+2 Settlement Rule"]
        constraints = kb.graph_store.list_constraints(document_id=doc_id)
        assert {c.name for c in constraints} == {
            "ClearingRuleSet.settlement_days >= 1",
            "ClearingRuleSet.settlement_days <= 5",
        }
        pkg = kb.db.get_document_linkml_package(doc_id)
        assert pkg is not None and pkg["import_mode"] == "bundle"


def test_dissection_includes_cross_doc_link_matching_source_doc_id(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        doc_a = kb.ingest_text("Document A content.", title="Doc A", compile_wiki=False)[
            "document_id"
        ]
        doc_b = kb.ingest_text("Document B content.", title="Doc B", compile_wiki=False)[
            "document_id"
        ]
        e1 = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-a",
                name="Entity A",
                entity_type="Concept",
                source_doc_ids=[doc_a],
            )
        )
        e2 = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-b",
                name="Entity B",
                entity_type="Concept",
                source_doc_ids=[doc_a],
            )
        )
        kb.graph_store.add_link(
            RelationLink(
                id="lk-cross",
                source_entity_id=e1.id,
                relation_type="REFERENCES",
                target_entity_id=e2.id,
                source_doc_id=doc_b,
            )
        )
        resp = client.get(f"/api/v1/documents/{doc_b}/dissection")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["links"]) == 1
        assert body["links"][0]["relation_type"] == "REFERENCES"
