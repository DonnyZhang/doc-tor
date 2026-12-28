"""Tests for universal document -> LinkML YAML schema + conforming data instances modeling."""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.models.ontology import (
    EntityInstance,
    ExtractionResult,
    OntologyConstraint,
    OntologyRule,
    RelationLink,
)
from doc_tor.ontology.linkml import LinkMLSchemaBuilder, validate_linkml_schema


def test_linkml_builder_models_financial_and_non_financial_documents() -> None:
    """Verify LinkML schema generation + typed data instances + metamodel validation."""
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
                document_id="doc-order-spec",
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
                document_id="doc-order-spec",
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
                document_id="doc-order-spec",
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
        source_id="doc-order-spec",
        extraction=extraction,
    )

    assert built.valid, built.validation_issues
    assert validate_linkml_schema(built.schema_dict) == []

    # YAML round-trip check for BOTH LinkML Schema and conforming Data Instances
    parsed_schema = yaml.safe_load(built.yaml_text)
    assert parsed_schema["default_prefix"] == "doc_tor"
    assert "linkml:types" in parsed_schema["imports"]
    assert "DocumentOntologyModel" in parsed_schema["classes"]
    assert "Service" in parsed_schema["classes"]
    assert "Component" in parsed_schema["classes"]
    assert "LinkStatusEnum" in parsed_schema["enums"]
    assert "OrderStatusEnum" in parsed_schema["enums"]
    assert "pending" in parsed_schema["enums"]["OrderStatusEnum"]["permissible_values"]

    svc_cls = parsed_schema["classes"]["Service"]
    assert svc_cls["slot_usage"]["payment_latency"]["maximum_value"] == 200.0
    assert svc_cls["slot_usage"]["order_status"]["range"] == "OrderStatusEnum"
    assert len(svc_cls["rules"]) == 1
    assert "preconditions" in svc_cls["rules"][0]

    # Data instances list conforms to DocumentOntologyModel with coerced typed slots
    parsed_data = yaml.safe_load(built.data_yaml_text)
    assert len(parsed_data["entities"]) == 3
    assert len(parsed_data["stateful_links"]) == 2
    order_rec = next(e for e in parsed_data["entities"] if e["name"] == "OrderService")
    assert order_rec["type"] == "Service"
    assert order_rec["payment_latency"] == 145.0
    assert order_rec["availability"] == 99.95
    assert order_rec["order_status"] == "paid"
    assert "approved_by" in order_rec
    assert "accesses" in order_rec


def test_cli_and_rest_api_linkml_export_for_arbitrary_document(tmp_path: Path) -> None:
    spec_file = tmp_path / "cloud_sla_policy.md"
    spec_file.write_text(
        "# PaymentGateway 服务治理规范\n\n"
        "- 可用性：99.95%\n"
        "- 支付延迟：120ms\n"
        "- 订单状态：active\n\n"
        "当支付延迟超过 200ms 时，必须触发自动熔断告警。\n"
        "PaymentGateway 必须依赖 RiskEngine 完成风控校验。\n"
        "严禁 PaymentGateway 直接访问 CoreLedgerDB。\n"
        "PaymentGateway 的支付延迟不得超过 200ms。\n",
        encoding="utf-8",
    )

    data_dir = tmp_path / "kb"
    schema_out = tmp_path / "payment.linkml.yaml"
    data_out = tmp_path / "payment.data.yaml"
    runner = CliRunner()

    res = runner.invoke(
        cli_app,
        [
            "linkml",
            str(spec_file),
            "--data-dir",
            str(data_dir),
            "--no-wiki",
            "--out",
            str(schema_out),
            "--data-out",
            str(data_out),
        ],
    )
    assert res.exit_code == 0, res.output
    assert "VALID" in res.output
    assert schema_out.exists()
    assert data_out.exists()

    schema_obj = yaml.safe_load(schema_out.read_text(encoding="utf-8"))
    data_obj = yaml.safe_load(data_out.read_text(encoding="utf-8"))
    assert "classes" in schema_obj and "slots" in schema_obj
    assert isinstance(data_obj["entities"], list) and len(data_obj["entities"]) >= 1

    # Verify REST API: POST/GET /documents/.../linkml and GET /ontology/linkml
    app = create_app(Settings(data_dir=data_dir, wiki_dir=tmp_path / "wiki", enable_wiki=False))
    with TestClient(app) as client:
        post_resp = client.post(
            "/api/v1/documents/linkml",
            json={
                "title": "HSBC HK 2026 监管摘要",
                "content": (
                    "# 香港上海滙豐銀行有限公司\n"
                    "- 普通股權一級比率：17.0%\n"
                    "- 流動性覆蓋比率：135.9%\n"
                    "普通股權一級比率須至少維持於 9.88%。\n"
                ),
            },
        )
        assert post_resp.status_code == 200
        body = post_resp.json()
        assert body["valid"] is True
        assert body["stats"]["data_instances"] >= 1
        assert "cet1_ratio" in body["yaml_text"]

        docs = client.get("/api/v1/documents").json()
        doc_id = docs[0]["id"]
        get_resp = client.get(f"/api/v1/documents/{doc_id}/linkml")
        assert get_resp.status_code == 200
        assert get_resp.json()["valid"] is True

        dl_schema = client.get(f"/api/v1/documents/{doc_id}/linkml", params={"download": "schema"})
        assert dl_schema.status_code == 200
        assert "application/yaml" in dl_schema.headers["content-type"]
        assert "imports:" in dl_schema.text

        dl_data = client.get(f"/api/v1/documents/{doc_id}/linkml", params={"download": "data"})
        assert dl_data.status_code == 200
        assert "entities:" in dl_data.text

        kb_resp = client.get("/api/v1/ontology/linkml")
        assert kb_resp.status_code == 200
        kb_data = kb_resp.json()
        assert kb_data["valid"] is True
        assert len(kb_data["data_instances"]) >= 2

        # Verify JSON CLI output too
        json_res = runner.invoke(
            cli_app,
            ["linkml", "--all", "--data-dir", str(data_dir), "--json"],
        )
        assert json_res.exit_code == 0, json_res.output
        parsed_cli_json = json.loads(json_res.output)
        assert parsed_cli_json["valid"] is True
        assert len(parsed_cli_json["data_instances"]) >= 2
