"""Tests for Palantir-style Dynamic Document Ontology, unified queries, REST v2, CLI & MCP."""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.mcp.server import run_stdio_mcp_server
from doc_tor.pipeline import KnowledgeBase

_HSBC_MD = """# 香港上海滙豐銀行有限公司 2026 中期財務報告與資本披露

香港上海滙豐銀行有限公司 屬於 滙豐控股有限公司。
香港上海滙豐銀行有限公司 遵循 《銀行業條例》。

- 除稅前利潤：993.53億港元
- 普通股權一級比率：17.0%
- 總資本比率：22.0%
- 流動性覆蓋比率：135.9%

普通股權一級比率須至少維持於 9.88%。
流動性覆蓋比率必須不低於 100%。
澳洲滙豐零售銀行業務將整合至悉尼分行（有待監管機構批准）。
"""

_SLA_MD = """# PaymentGateway 微服务治理与 SLA 规范

- 可用性：99.95%
- 支付延迟：120ms
- 订单状态：active

当支付延迟超过 200ms 时，必须触发自动熔断告警。
PaymentGateway 必须依赖 RiskEngine 完成风控校验。
严禁 PaymentGateway 直接访问 CoreLedgerDB。
PaymentGateway 的支付延迟不得超过 200ms。
"""


def _make_kb(tmp_path: Path) -> KnowledgeBase:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
    )
    kb = KnowledgeBase(settings)
    kb.initialize()
    return kb


def test_dynamic_evolution_domains_governance_and_delete(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        r1 = kb.ingest_text(
            title="HSBC HK 2026 中期财务报告与 Pillar 3 披露",
            content=_HSBC_MD,
            compile_wiki=False,
        )
        r2 = kb.ingest_text(
            title="PaymentGateway 微服务 SLA 架构规范",
            content=_SLA_MD,
            compile_wiki=False,
        )

        # Domains evolved dynamically from documents without any manual pre-definition
        assert r1["ontology_revision"] >= 1
        assert r2["ontology_revision"] > r1["ontology_revision"]
        assert any(d in {"financial_reporting", "banking_regulation"} for d in r1["domains"])
        assert "service_architecture" in r2["domains"]

        domains_res = kb.ontology_query.query_domains(
            type_req := __import__(
                "doc_tor.ontology.query", fromlist=["DomainQueryRequest"]
            ).DomainQueryRequest(include_schema=True)
        )
        assert type_req is not None
        dom_names = {d["api_name"] for d in domains_res["data"]}
        assert "service_architecture" in dom_names
        assert dom_names & {"financial_reporting", "banking_regulation"}

        # First-class LinkTypes and ObjectTypes were automatically evolved
        otypes = kb.ontology_query.list_object_types()
        ltypes = kb.ontology_query.list_link_types()
        assert len(otypes) >= 1
        assert len(ltypes) >= 1
        assert all("cardinality" in lt for lt in ltypes)

        # Evolution audit trail records every schema update
        events = kb.graph_store.list_evolution_events(limit=50)
        event_types = {e.event_type for e in events}
        assert "domain_created" in event_types
        assert event_types & {"object_type_created", "object_type_evolved"}

        # Manual governance: lock domain & merge another domain
        locked = kb.ontology_evolution.update_domain(
            "service_architecture",
            display_name="核心服务 SLA 治理域",
            locked=True,
        )
        assert locked is not None and locked.locked is True
        assert locked.display_name == "核心服务 SLA 治理域"

        # Assign doc 2 to a custom domain then merge it back into service_architecture
        doc2 = kb.db.get_document(r2["document_id"])
        assert doc2 is not None
        kb.ontology_evolution.assign_document_domain(
            doc2, "payments_custom", display_name="支付自定义域", replace=False, locked=True
        )
        assert kb.graph_store.get_domain("payments_custom") is not None
        merged = kb.ontology_evolution.merge_domains("payments_custom", "service_architecture")
        assert merged.api_name == "service_architecture"
        assert kb.graph_store.get_domain("payments_custom") is None

        # Deleting doc 1 updates domain doc counts dynamically
        assert kb.delete_document(r1["document_id"], sync_wiki=False) is True
        del_events = kb.graph_store.list_evolution_events(limit=5)
        assert any(e.event_type == "document_detached" for e in del_events)
    finally:
        kb.close()


def test_palantir_v2_rest_api_and_mcp_http_and_stdio(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # Ingest two distinct domain documents through standard document API
        resp1 = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "HSBC HK 2026 财报摘要",
                "content": _HSBC_MD,
                "compile_wiki": False,
            },
        )
        assert resp1.status_code == 200
        resp2 = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "PaymentGateway 服务治理规范",
                "content": _SLA_MD,
                "compile_wiki": False,
            },
        )
        assert resp2.status_code == 200

        # 1. Global summary & Unified Business Domain Query
        summary = client.get("/api/v2/ontologies/summary").json()
        assert summary["ontology_revision"] >= 1
        assert summary["counts"]["domains"] >= 2
        assert summary["counts"]["objects"] >= 3

        dom_query = client.post(
            "/api/v2/ontologies/domains/query",
            json={
                "include_schema": True,
                "aggregations": [{"name": "total_objs", "type": "sum", "field": "object_count"}],
            },
        )
        assert dom_query.status_code == 200
        dom_body = dom_query.json()
        assert dom_body["total_count"] >= 2
        assert dom_body["aggregations"]["total_objs"]["value"] >= 3

        # 2. Unified Object Query with unit-aware WhereFilter matching Chinese property via alias
        obj_query = client.post(
            "/api/v2/ontologies/objects/query",
            json={
                "where": {
                    "and": [
                        {"field": "cet1_ratio", "op": "gte", "value": 15.0},
                        {"field": "liquidity_coverage_ratio", "op": "gt", "value": "100%"},
                    ]
                },
                "include": ["links", "rules", "constraints"],
                "aggregations": [
                    {"name": "by_type", "type": "count", "group_by": "object_type"}
                ],
            },
        )
        assert obj_query.status_code == 200
        obj_body = obj_query.json()
        assert obj_body["total_count"] >= 1
        first_obj = obj_body["data"][0]
        assert first_obj["rid"].startswith("ri.doc-tor.object.")
        assert "links" in first_obj
        assert "by_type" in obj_body["aggregations"]

        # 3. Unified Link Query filtered by lifecycle status (`prohibited` / `required`)
        link_query = client.post(
            "/api/v2/ontologies/links/query",
            json={
                "statuses": ["prohibited", "required", "active"],
                "aggregations": [{"name": "by_status", "type": "terms", "field": "status"}],
            },
        )
        assert link_query.status_code == 200
        link_body = link_query.json()
        assert link_body["total_count"] >= 1
        assert "status_counts" in link_body

        # 4. Palantir SearchAround (ObjectSet multi-hop traversal from source_query)
        around = client.post(
            "/api/v2/ontologies/objects/searchAround",
            json={
                "source_query": {"query": "PaymentGateway"},
                "direction": "both",
                "depth": 2,
            },
        )
        assert around.status_code == 200
        around_body = around.json()
        assert around_body["source_count"] >= 1
        assert around_body["traversed_link_count"] >= 1
        target_names = {o["name"] for o in around_body["target_objects"]}
        assert target_names & {"RiskEngine", "CoreLedgerDB"}

        # 5. Path query between two connected entities
        path_resp = client.post(
            "/api/v2/ontologies/paths/query",
            json={"source": "PaymentGateway", "target": "CoreLedgerDB", "max_depth": 3},
        )
        assert path_resp.status_code == 200
        assert path_resp.json()["found"] is True

        # 6. Unified Rules & Constraints (joined with live evaluation status)
        rules_resp = client.post(
            "/api/v2/ontologies/rules/query",
            json={"domain": "service_architecture"},
        )
        assert rules_resp.status_code == 200
        assert rules_resp.json()["total_count"] >= 1

        cons_resp = client.post(
            "/api/v2/ontologies/constraints/query",
            json={"evaluation_statuses": ["pass", "warning", "breach", "missing"]},
        )
        assert cons_resp.status_code == 200
        cons_body = cons_resp.json()
        assert cons_body["total_count"] >= 1
        assert "evaluation_counts" in cons_body

        # 7. Domain-scoped LinkML YAML export
        linkml_resp = client.get("/api/v2/ontologies/domains/service_architecture/linkml")
        assert linkml_resp.status_code == 200
        assert linkml_resp.json()["valid"] is True

        # 8. Standard MCP JSON-RPC 2.0 over HTTP (`POST /mcp`)
        mcp_init = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert mcp_init.status_code == 200
        assert mcp_init.json()["result"]["serverInfo"]["name"] == "doc-tor-ontology-mcp"

        mcp_tools = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert mcp_tools.status_code == 200
        tool_names = {t["name"] for t in mcp_tools.json()["result"]["tools"]}
        assert {
            "ontology_query_domains",
            "ontology_query_objects",
            "ontology_query_links",
            "ontology_search_around",
            "ontology_get_schema",
        }.issubset(tool_names)

        mcp_call = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "ontology_query_objects",
                    "arguments": {
                        "domain": "service_architecture",
                        "where": {"field": "payment_latency", "op": "lte", "value": "200ms"},
                    },
                },
            },
        )
        assert mcp_call.status_code == 200
        structured = mcp_call.json()["result"]["structuredContent"]
        assert structured["total_count"] >= 1

        mcp_res = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "resources/read",
                "params": {"uri": "ontology://linkml"},
            },
        )
        assert mcp_res.status_code == 200
        assert "DocumentOntologyModel" in mcp_res.json()["result"]["contents"][0]["text"]

    # 9. Verify stdio MCP transport (`run_stdio_mcp_server`)
    kb = KnowledgeBase(settings)
    kb.initialize()
    try:
        req_lines = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {}}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 11,
                        "method": "tools/call",
                        "params": {"name": "ontology_query_domains", "arguments": {}},
                    }
                ),
            ]
        )
        out_buf = io.StringIO()
        run_stdio_mcp_server(kb, stdin=io.StringIO(req_lines + "\n"), stdout=out_buf)
        responses = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
        assert len(responses) == 2
        assert responses[1]["result"]["structuredContent"]["total_count"] >= 2
    finally:
        kb.close()


def test_cli_query_and_ontology_governance_commands(tmp_path: Path) -> None:
    data_dir = tmp_path / "cli_kb"
    doc_file = tmp_path / "sla.md"
    doc_file.write_text(_SLA_MD, encoding="utf-8")
    runner = CliRunner()

    res_ing = runner.invoke(
        cli_app,
        ["ingest", str(doc_file), "--data-dir", str(data_dir), "--no-wiki"],
    )
    assert res_ing.exit_code == 0, res_ing.output

    res_dom = runner.invoke(
        cli_app, ["ontology", "domains", "--data-dir", str(data_dir), "--json"]
    )
    assert res_dom.exit_code == 0, res_dom.output
    assert json.loads(res_dom.output)["total_count"] >= 1

    res_obj = runner.invoke(
        cli_app,
        [
            "query",
            "objects",
            "--domain",
            "service_architecture",
            "--where",
            "payment_latency<=200ms",
            "--group-by",
            "object_type",
            "--data-dir",
            str(data_dir),
            "--json",
        ],
    )
    assert res_obj.exit_code == 0, res_obj.output
    parsed_obj = json.loads(res_obj.output)
    assert parsed_obj["total_count"] >= 1
    assert "by_object_type" in parsed_obj["aggregations"]

    res_links = runner.invoke(
        cli_app,
        ["query", "links", "--status", "prohibited", "--data-dir", str(data_dir), "--json"],
    )
    assert res_links.exit_code == 0, res_links.output
    assert json.loads(res_links.output)["total_count"] >= 1

    res_around = runner.invoke(
        cli_app,
        ["query", "around", "PaymentGateway", "--depth", "1", "--data-dir", str(data_dir)],
    )
    assert res_around.exit_code == 0, res_around.output
    assert "SearchAround" in res_around.output

    res_evo = runner.invoke(
        cli_app, ["ontology", "evolution", "--data-dir", str(data_dir)]
    )
    assert res_evo.exit_code == 0, res_evo.output
    assert "Ontology Evolution Log" in res_evo.output
