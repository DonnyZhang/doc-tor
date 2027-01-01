"""Wave 3 tests for REST v2 & OSDK Direct Routes, MCP 2025 Streamable HTTP (13 tools), and CLI."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.ontology.query import encode_page_token

_HSBC_H1_MD = """# 香港上海滙豐銀行有限公司 2026年中期財務報告 (2026-H1)

截至 2026年6月30日（2026-H1）：
香港上海滙豐銀行有限公司 屬於 滙豐控股有限公司。
香港上海滙豐銀行有限公司 遵循 《銀行業條例》。

- 普通股權一級比率：16.5%
- 流動性覆蓋比率：134.0%

普通股權一級比率須至少維持於 9.88%。
流動性覆蓋比率必須不低於 100%。
"""

_HSBC_Q3_MD = """# 香港上海汇丰银行有限公司 2026年第三季度监管资本披露 (2026-Q3)

报告期：2026-Q3（截至 2026-09-30）
香港上海汇丰银行有限公司 遵循 《银行业条例》。

- 普通股权一级比率：17.2%
- 流动性覆盖比率：138.5%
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


def _seed_two_domains_via_api(client: TestClient) -> tuple[str, str, str]:
    for title, md in (
        ("HSBC HK 2026-H1 Interim Report", _HSBC_H1_MD),
        ("HSBC HK 2026-Q3 Pillar 3 Disclosure", _HSBC_Q3_MD),
        ("PaymentGateway 微服务 SLA 规范", _SLA_MD),
    ):
        resp = client.post(
            "/api/v1/documents/ingest",
            json={"title": title, "content": md, "compile_wiki": False},
        )
        assert resp.status_code == 200, resp.text

    doms = client.get("/api/v2/ontologies/domains").json()["data"]
    fin_domain = next(
        d["api_name"]
        for d in doms
        if d["api_name"] in {"financial_reporting", "banking_regulation"}
    )
    svc_domain = "service_architecture"
    hsbc_q = client.post(
        "/api/v2/ontologies/objects/query",
        json={"query": "香港上海滙豐銀行", "page_size": 5},
    ).json()
    hsbc_id = hsbc_q["data"][0]["id"]
    return fin_domain, svc_domain, hsbc_id


def _parse_sse_events(raw_text: str) -> list[tuple[str, str]]:
    events: list[tuple[str, str]] = []
    for block in raw_text.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln.strip() and not ln.startswith(":")]
        if not lines:
            continue
        ev_type = "message"
        data_lines: list[str] = []
        for ln in lines:
            if ln.startswith("event:"):
                ev_type = ln.partition(":")[2].strip()
            elif ln.startswith("data:"):
                data_lines.append(ln.partition(":")[2].strip())
        events.append((ev_type, "\n".join(data_lines)))
    return events


def test_rest_v2_timeline_object_sets_simulate_duplicates_and_osdk_routes(
    tmp_path: Path,
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        fin_domain, svc_domain, hsbc_id = _seed_two_domains_via_api(client)

        # 1. Multi-period timeline endpoint (by ID, by name + property_key, and 404)
        tl_by_id = client.get(f"/api/v2/ontologies/objects/{hsbc_id}/timeline")
        assert tl_by_id.status_code == 200, tl_by_id.text
        tl_body = tl_by_id.json()
        assert tl_body["found"] is True
        assert tl_body["entity_id"] == hsbc_id
        assert len(tl_body["periods"]) >= 2
        assert len(tl_body["trajectories"]) >= 1

        tl_filtered = client.get(
            "/api/v2/ontologies/objects/香港上海滙豐銀行有限公司/timeline",
            params={"property_key": "cet1_ratio"},
        )
        assert tl_filtered.status_code == 200
        assert len(tl_filtered.json()["trajectories"]) == 1

        tl_404 = client.get("/api/v2/ontologies/objects/NonExistentEntityXYZ/timeline")
        assert tl_404.status_code == 404

        # 2. Chained ObjectSet algebraic pipeline (/objectSets/query and /object-sets/query)
        pipeline_payload: dict[str, Any] = {
            "base": {"object_types": ["Organization"]},
            "steps": [
                {
                    "op": "filter",
                    "where": {"field": "cet1_ratio", "op": "gte", "value": 15.0},
                },
                {
                    "op": "search_around",
                    "link_types": ["GOVERNED_BY"],
                    "direction": "outgoing",
                    "depth": 1,
                },
            ],
            "include": ["provenance"],
        }
        for path in (
            "/api/v2/ontologies/objectSets/query",
            "/api/v2/ontologies/object-sets/query",
        ):
            os_resp = client.post(path, json=pipeline_payload)
            assert os_resp.status_code == 200, os_resp.text
            os_body = os_resp.json()
            assert len(os_body["step_trace"]) == 3
            assert os_body["total_count"] >= 1
            assert any("條例" in r["name"] or "条例" in r["name"] for r in os_body["data"])

        bad_step = client.post(
            "/api/v2/ontologies/objectSets/query",
            json={"base": {}, "steps": [{"op": "unknown_algebra_op"}]},
        )
        assert bad_step.status_code == 400

        # 3. Kinetic What-If Guardrail Simulation (/simulate) with zero SQLite mutation
        rev_before = client.get("/api/v2/ontologies/summary").json()["ontology_revision"]
        sim_block = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "entity": "PaymentGateway",
                "set_properties": {"支付延迟": "240ms"},
                "add_links": [{"relation_type": "ACCESSES", "target": "CoreLedgerDB"}],
                "remove_links": [{"relation_type": "DEPENDS_ON", "target": "RiskEngine"}],
            },
        )
        assert sim_block.status_code == 200, sim_block.text
        sim_body = sim_block.json()
        assert sim_body["verdict"] == "block"
        assert sim_body["allowed"] is False
        assert len(sim_body["newly_breached_constraints"]) >= 1
        assert len(sim_body["prohibited_link_violations"]) >= 1
        assert len(sim_body["broken_required_links"]) >= 1
        assert len(sim_body["triggered_rules"]) >= 1

        sim_allow = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "entity": "PaymentGateway",
                "set_properties": {"支付延迟": "95ms"},
            },
        )
        assert sim_allow.status_code == 200
        assert sim_allow.json()["verdict"] == "allow"
        assert client.get("/api/v2/ontologies/summary").json()["ontology_revision"] == rev_before

        # 4. Snapshot cursor pagination + 400 malformed token + 409 strict_revision conflict
        for err_path in (
            "/api/v2/ontologies/domains/query",
            "/api/v2/ontologies/objects/query",
            "/api/v2/ontologies/links/query",
            "/api/v2/ontologies/rules/query",
            "/api/v2/ontologies/constraints/query",
            "/api/v2/ontologies/objectSets/query",
        ):
            bad_tok = client.post(err_path, json={"page_token": "%%%not_base64%%%"})
            assert bad_tok.status_code == 400, f"{err_path} -> {bad_tok.status_code}"

        current_rev = app.state.kb.graph_store.get_ontology_revision()
        stale_token = encode_page_token(max(0, current_rev - 1), 0)
        soft_stale = client.post(
            "/api/v2/ontologies/objects/query",
            json={"page_token": stale_token, "strict_revision": False},
        )
        assert soft_stale.status_code == 200
        assert "snapshot_warning" in soft_stale.json()

        strict_stale = client.post(
            "/api/v2/ontologies/objects/query",
            json={"page_token": stale_token, "strict_revision": True},
        )
        assert strict_stale.status_code == 409

        # 5. Entity duplicate suggestions & merge governance (/entities/duplicates & merge)
        kb = app.state.kb
        dup_src = kb.graph_store.upsert_entity(
            __import__("doc_tor.models.ontology", fromlist=["EntityInstance"]).EntityInstance(
                id=str(uuid.uuid4()),
                name="PaymentGateway Service",
                canonical_key="paymentgateway_dup",
                entity_type="Concept",
                aliases=["PaymentGateway"],
                properties={"owner_team": "payments-core"},
            )
        )
        dups_resp = client.get(
            "/api/v2/ontologies/entities/duplicates",
            params={"min_score": 0.75, "limit": 25},
        )
        assert dups_resp.status_code == 200
        dups_data = dups_resp.json()["data"]
        matched_pair = next(
            (
                item
                for item in dups_data
                if dup_src.id in {item["source_id"], item["target_id"]}
            ),
            None,
        )
        assert matched_pair is not None

        self_merge = client.post(
            "/api/v2/ontologies/entities/merge",
            json={"source_entity_id": dup_src.id, "target_entity_id": dup_src.id},
        )
        assert self_merge.status_code == 400

        missing_merge = client.post(
            "/api/v2/ontologies/entities/merge",
            json={"source_entity_id": "missing-id-1", "target_entity_id": dup_src.id},
        )
        assert missing_merge.status_code == 404

        merge_ok = client.post(
            "/api/v2/ontologies/entities/merge",
            json={
                "source_entity_id": matched_pair["source_id"],
                "target_entity_id": matched_pair["target_id"],
            },
        )
        assert merge_ok.status_code == 200, merge_ok.text
        merged_ent = merge_ok.json()
        assert merged_ent["id"] == matched_pair["target_id"]
        assert merged_ent["properties"].get("owner_team") == "payments-core"

        # 6. Palantir OSDK v2 Direct Domain/ObjectType Resource Routes
        osdk_get = client.get(
            f"/api/v2/ontologies/{fin_domain}/objects/Organization",
            params={"period": "2026-H1", "semantic": True, "page_size": 10},
        )
        assert osdk_get.status_code == 200, osdk_get.text
        osdk_get_body = osdk_get.json()
        assert osdk_get_body["total_count"] >= 1
        assert all(o["object_type"] == "Organization" for o in osdk_get_body["data"])

        osdk_post = client.post(
            f"/api/v2/ontologies/{svc_domain}/objects/Service/search",
            json={
                "domain": "ignored_override",
                "object_types": ["IgnoredType"],
                "where": {"field": "payment_latency", "op": "lte", "value": "200ms"},
            },
        )
        assert osdk_post.status_code == 200, osdk_post.text
        osdk_post_body = osdk_post.json()
        assert osdk_post_body["total_count"] >= 1
        assert any(o["name"] == "PaymentGateway" for o in osdk_post_body["data"])


def test_mcp_streamable_http_2025_sessions_batches_sse_and_13_tools(
    tmp_path: Path,
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        _, svc_domain, hsbc_id = _seed_two_domains_via_api(client)

        # 1. Initialize mints Mcp-Session-Id UUID and negotiates 2025-03-26 by default
        init_resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert init_resp.status_code == 200
        session_id = init_resp.headers.get("mcp-session-id")
        assert session_id is not None
        uuid.UUID(session_id)
        assert session_id in app.state.mcp_sessions
        assert init_resp.json()["result"]["protocolVersion"] == "2025-03-26"

        # Legacy 2024-11-05 protocolVersion negotiation remains backward compatible
        legacy_init = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": "init-legacy",
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            },
        )
        assert legacy_init.status_code == 200
        assert legacy_init.json()["result"]["protocolVersion"] == "2024-11-05"

        # Notification returns 204 and echoes valid Mcp-Session-Id
        notif = client.post(
            "/mcp",
            headers={"Mcp-Session-Id": session_id},
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert notif.status_code == 204
        assert notif.headers.get("mcp-session-id") == session_id

        # 2. Verify tools/list exposes all 23 MCP tools (18 ontology + 4 drive + 1 linkml import)
        tools_resp = client.post(
            "/mcp",
            headers={"Mcp-Session-Id": session_id},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert tools_resp.status_code == 200
        assert tools_resp.headers.get("mcp-session-id") == session_id
        tools = tools_resp.json()["result"]["tools"]
        assert len(tools) == 23
        tools_by_name = {t["name"]: t for t in tools}
        assert set(tools_by_name) == {
            "ontology_query_domains",
            "ontology_query_objects",
            "ontology_query_links",
            "ontology_search_around",
            "ontology_query_paths",
            "ontology_query_rules",
            "ontology_query_constraints",
            "ontology_get_schema",
            "ontology_get_evolution",
            "ontology_query_object_set",
            "ontology_simulate_change",
            "ontology_get_entity_timeline",
            "ontology_manage_entity_duplicates",
            "ontology_query_tbox",
            "ontology_reason_paths",
            "ontology_analyze_impact",
            "ontology_reason_validate",
            "ontology_diagnose_schema",
            "drive_list_watches",
            "drive_scan_pending",
            "drive_process_pending",
            "drive_sync_linkml",
            "import_linkml_package",
        }
        obj_props = tools_by_name["ontology_query_objects"]["inputSchema"]["properties"]
        for key in ("semantic", "period", "page_token", "strict_revision", "include"):
            assert key in obj_props
        for paged_tool in (
            "ontology_query_domains",
            "ontology_query_links",
            "ontology_query_rules",
            "ontology_query_constraints",
        ):
            p_props = tools_by_name[paged_tool]["inputSchema"]["properties"]
            assert "page_token" in p_props and "strict_revision" in p_props

        # 3. JSON-RPC batch array support (mixed notifications + tool calls)
        batch_resp = client.post(
            "/mcp",
            headers={"Mcp-Session-Id": session_id},
            json=[
                {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": "b-1",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_query_objects",
                        "arguments": {
                            "period": "2026-H1",
                            "semantic": True,
                            "include": ["facts", "provenance"],
                            "where": {"field": "cet1_ratio", "op": "gte", "value": 16.0},
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": "b-2",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_get_entity_timeline",
                        "arguments": {"entity": hsbc_id},
                    },
                },
            ],
        )
        assert batch_resp.status_code == 200
        batch_items = batch_resp.json()
        assert isinstance(batch_items, list) and len(batch_items) == 2
        assert batch_items[0]["id"] == "b-1"
        h1_obj = batch_items[0]["result"]["structuredContent"]["data"][0]
        assert "property_facts" in h1_obj
        assert batch_items[1]["id"] == "b-2"
        assert batch_items[1]["result"]["structuredContent"]["found"] is True

        # Batch of notifications only returns 204
        notif_batch = client.post(
            "/mcp",
            json=[{"jsonrpc": "2.0", "method": "notifications/initialized"}],
        )
        assert notif_batch.status_code == 204

        # 4. Call the remaining new tools via Streamable HTTP SSE (`Accept: text/event-stream`)
        sse_post = client.post(
            "/mcp",
            headers={
                "Mcp-Session-Id": session_id,
                "Accept": "text/event-stream",
            },
            json=[
                {
                    "jsonrpc": "2.0",
                    "id": "sse-1",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_query_object_set",
                        "arguments": {
                            "base": {"domain": svc_domain, "object_types": ["Service"]},
                            "steps": [
                                {
                                    "op": "search_around",
                                    "statuses": ["required", "prohibited", "active"],
                                    "depth": 1,
                                }
                            ],
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": "sse-2",
                    "method": "tools/call",
                    "params": {
                        "name": "ontology_simulate_change",
                        "arguments": {
                            "entity": "PaymentGateway",
                            "set_properties": {"支付延迟": "240ms"},
                            "add_links": [
                                {"relation_type": "ACCESSES", "target": "CoreLedgerDB"}
                            ],
                        },
                    },
                },
            ],
        )
        assert sse_post.status_code == 200
        assert sse_post.headers["content-type"].startswith("text/event-stream")
        assert sse_post.headers.get("mcp-session-id") == session_id
        sse_events = _parse_sse_events(sse_post.text)
        assert len(sse_events) == 2
        ev1_type, ev1_data = sse_events[0]
        ev2_type, ev2_data = sse_events[1]
        assert ev1_type == "message" and ev2_type == "message"
        assert json.loads(ev1_data)["result"]["structuredContent"]["total_count"] >= 1
        assert json.loads(ev2_data)["result"]["structuredContent"]["verdict"] == "block"

        # Accept header preferring application/json still returns JSONResponse
        dual_accept = client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 99, "method": "ping"},
        )
        assert dual_accept.status_code == 200
        assert dual_accept.headers["content-type"].startswith("application/json")

        # Test ontology_manage_entity_duplicates (suggest + merge)
        kb = app.state.kb
        dup_ent = kb.graph_store.upsert_entity(
            __import__("doc_tor.models.ontology", fromlist=["EntityInstance"]).EntityInstance(
                id=str(uuid.uuid4()),
                name="RiskEngine Core",
                canonical_key="riskengine_dup",
                entity_type="Concept",
                aliases=["RiskEngine"],
                properties={"tier": "tier-0"},
            )
        )
        sug_call = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": "dup-1",
                "method": "tools/call",
                "params": {
                    "name": "ontology_manage_entity_duplicates",
                    "arguments": {"action": "suggest", "min_score": 0.75},
                },
            },
        ).json()["result"]["structuredContent"]
        pair = next(
            p for p in sug_call["data"] if dup_ent.id in {p["source_id"], p["target_id"]}
        )
        merge_call = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": "dup-2",
                "method": "tools/call",
                "params": {
                    "name": "ontology_manage_entity_duplicates",
                    "arguments": {
                        "action": "merge",
                        "source_entity_id": pair["source_id"],
                        "target_entity_id": pair["target_id"],
                    },
                },
            },
        ).json()["result"]["structuredContent"]
        assert merge_call["action"] == "merge"
        assert merge_call["merged_entity"]["id"] == pair["target_id"]

        # 5. GET /mcp SSE handshake stream & DELETE /mcp session termination
        get_sse = client.get("/mcp", headers={"Mcp-Session-Id": session_id})
        assert get_sse.status_code == 200
        assert get_sse.headers["content-type"].startswith("text/event-stream")
        assert get_sse.headers.get("mcp-session-id") == session_id
        assert ": mcp streamable-http endpoint ready" in get_sse.text
        get_events = _parse_sse_events(get_sse.text)
        assert any(ev == "ping" for ev, _ in get_events)

        del_resp = client.delete("/mcp", headers={"Mcp-Session-Id": session_id})
        assert del_resp.status_code == 204
        assert session_id not in app.state.mcp_sessions

        after_del = client.post(
            "/mcp",
            headers={"Mcp-Session-Id": session_id},
            json={"jsonrpc": "2.0", "id": 100, "method": "ping"},
        )
        assert after_del.status_code == 200
        assert "mcp-session-id" not in after_del.headers


def test_cli_v030_query_period_timeline_object_set_and_simulate(tmp_path: Path) -> None:
    data_dir = tmp_path / "cli_v030_kb"
    h1_file = tmp_path / "hsbc_h1.md"
    q3_file = tmp_path / "hsbc_q3.md"
    sla_file = tmp_path / "payment_sla.md"
    h1_file.write_text(_HSBC_H1_MD, encoding="utf-8")
    q3_file.write_text(_HSBC_Q3_MD, encoding="utf-8")
    sla_file.write_text(_SLA_MD, encoding="utf-8")

    runner = CliRunner()
    for f in (h1_file, q3_file, sla_file):
        r = runner.invoke(
            cli_app,
            ["ingest", str(f), "--data-dir", str(data_dir), "--no-wiki"],
        )
        assert r.exit_code == 0, r.output

    # 1. `doc-tor query objects` with --period, --no-semantic, --include-facts, --page-token
    q_h1 = runner.invoke(
        cli_app,
        [
            "query",
            "objects",
            "--type",
            "Organization",
            "--period",
            "2026-H1",
            "--no-semantic",
            "--include-facts",
            "--limit",
            "1",
            "--data-dir",
            str(data_dir),
            "--json",
        ],
    )
    assert q_h1.exit_code == 0, q_h1.output
    q_h1_body = json.loads(q_h1.output)
    assert q_h1_body["total_count"] >= 1
    first_org = q_h1_body["data"][0]
    assert "property_facts" in first_org
    if q_h1_body.get("next_page_token"):
        q_p2 = runner.invoke(
            cli_app,
            [
                "query",
                "objects",
                "--type",
                "Organization",
                "--page-token",
                q_h1_body["next_page_token"],
                "--data-dir",
                str(data_dir),
                "--json",
            ],
        )
        assert q_p2.exit_code == 0, q_p2.output
        assert json.loads(q_p2.output)["offset"] == 1

    # 2. `doc-tor query timeline <entity>` (human-readable, --property --json, and missing entity)
    tl_txt = runner.invoke(
        cli_app,
        ["query", "timeline", "香港上海滙豐銀行有限公司", "--data-dir", str(data_dir)],
    )
    assert tl_txt.exit_code == 0, tl_txt.output
    assert "Entity Timeline:" in tl_txt.output

    tl_json = runner.invoke(
        cli_app,
        [
            "query",
            "timeline",
            "香港上海滙豐銀行有限公司",
            "--property",
            "cet1_ratio",
            "--data-dir",
            str(data_dir),
            "--json",
        ],
    )
    assert tl_json.exit_code == 0, tl_json.output
    tl_parsed = json.loads(tl_json.output)
    assert tl_parsed["found"] is True
    assert len(tl_parsed["trajectories"]) == 1

    tl_missing = runner.invoke(
        cli_app,
        ["query", "timeline", "GhostEntity404", "--data-dir", str(data_dir)],
    )
    assert tl_missing.exit_code != 0

    # 3. `doc-tor query object-set <spec_json_or_path>` (inline JSON and file path)
    spec_obj = {
        "base": {"object_types": ["Organization"]},
        "steps": [
            {"op": "filter", "where": {"field": "cet1_ratio", "op": "gte", "value": 15.0}},
            {"op": "search_around", "link_types": ["GOVERNED_BY"], "depth": 1},
        ],
    }
    os_inline = runner.invoke(
        cli_app,
        [
            "query",
            "object-set",
            json.dumps(spec_obj, ensure_ascii=False),
            "--data-dir",
            str(data_dir),
            "--json",
        ],
    )
    assert os_inline.exit_code == 0, os_inline.output
    os_parsed = json.loads(os_inline.output)
    assert os_parsed["total_count"] >= 1
    assert len(os_parsed["step_trace"]) == 3

    spec_file = tmp_path / "pipeline_spec.json"
    spec_file.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")
    os_from_file = runner.invoke(
        cli_app,
        ["query", "object-set", str(spec_file), "--data-dir", str(data_dir)],
    )
    assert os_from_file.exit_code == 0, os_from_file.output
    assert "ObjectSet Pipeline matched:" in os_from_file.output

    # 4. `doc-tor simulate` (--entity, repeatable --set, --add-link, --remove-link)
    sim_json = runner.invoke(
        cli_app,
        [
            "simulate",
            "--entity",
            "PaymentGateway",
            "--set",
            "支付延迟=240ms",
            "--set",
            "可用性=99.95%",
            "--add-link",
            "ACCESSES:CoreLedgerDB",
            "--remove-link",
            "PaymentGateway:DEPENDS_ON:RiskEngine",
            "--data-dir",
            str(data_dir),
            "--json",
        ],
    )
    assert sim_json.exit_code == 0, sim_json.output
    sim_parsed = json.loads(sim_json.output)
    assert sim_parsed["verdict"] == "block"
    assert len(sim_parsed["prohibited_link_violations"]) >= 1
    assert len(sim_parsed["broken_required_links"]) >= 1
    assert len(sim_parsed["newly_breached_constraints"]) >= 1

    sim_txt = runner.invoke(
        cli_app,
        [
            "simulate",
            "--entity",
            "PaymentGateway",
            "--set",
            "支付延迟=100ms",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert sim_txt.exit_code == 0, sim_txt.output
    assert "Verdict: ALLOW" in sim_txt.output
