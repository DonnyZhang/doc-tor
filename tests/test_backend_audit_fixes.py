"""Targeted regression tests for backend API, RAG SSE, ingest, ontology v1/v2 & kinetic fixes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.models.ontology import EntityInstance, PropertyFact


def _make_client(tmp_path: Path, *, enable_wiki: bool = False) -> TestClient:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
        enable_wiki=enable_wiki,
    )
    return TestClient(create_app(settings=settings))


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


# ---------------------------------------------------------------------------
# 1. RAGResponse & SSE: saved_wiki_slug and conversation_id
# ---------------------------------------------------------------------------


def test_rag_ask_and_stream_return_saved_wiki_slug_and_conversation_id(tmp_path: Path) -> None:
    with _make_client(tmp_path, enable_wiki=True) as client:
        ing = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Payment SLA",
                "content": "# Payment SLA\n\nPaymentGateway latency target is 120ms.\n",
                "compile_wiki": False,
            },
        )
        assert ing.status_code == 200

        conv = client.post("/api/v1/conversations", json={"title": "RAG Test"}).json()
        conv_id = conv["id"]

        # Non-streaming ask with save_to_wiki=True and conversation_id
        ask_resp = client.post(
            "/api/v1/rag/ask",
            json={
                "question": "What is the PaymentGateway latency target?",
                "save_to_wiki": True,
                "note_title": "Latency Note Sync",
                "conversation_id": conv_id,
            },
        )
        assert ask_resp.status_code == 200
        body = ask_resp.json()
        assert body["conversation_id"] == conv_id
        assert isinstance(body["saved_wiki_slug"], str) and body["saved_wiki_slug"]
        wiki_page = client.get(f"/api/v1/wiki/pages/{body['saved_wiki_slug']}")
        assert wiki_page.status_code == 200

        # Non-streaming ask without save_to_wiki or conversation_id
        plain_resp = client.post(
            "/api/v1/rag/ask",
            json={"question": "What is the PaymentGateway latency target?"},
        )
        assert plain_resp.status_code == 200
        plain_body = plain_resp.json()
        assert plain_body["saved_wiki_slug"] is None
        assert plain_body["conversation_id"] is None

        # Streaming SSE ask with save_to_wiki=True and conversation_id
        stream_resp = client.post(
            "/api/v1/rag/ask/stream",
            json={
                "question": "Summarize PaymentGateway latency target.",
                "save_to_wiki": True,
                "note_title": "Latency Note Stream",
                "conversation_id": conv_id,
            },
        )
        assert stream_resp.status_code == 200
        events = _parse_sse(stream_resp.text)
        done_events = [data for ev, data in events if ev == "done"]
        assert len(done_events) == 1
        done_payload = done_events[0]
        assert done_payload["conversation_id"] == conv_id
        assert isinstance(done_payload["saved_wiki_slug"], str) and done_payload["saved_wiki_slug"]
        stream_wiki_page = client.get(f"/api/v1/wiki/pages/{done_payload['saved_wiki_slug']}")
        assert stream_wiki_page.status_code == 200


# ---------------------------------------------------------------------------
# 2. Text & URL Ingest: top-level tags merged & deduplicated into metadata.tags
# ---------------------------------------------------------------------------


def test_text_and_url_ingest_merge_top_level_and_metadata_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _make_client(tmp_path) as client:
        kb = client.app.state.kb

        # Top-level tags + metadata.tags merge and deduplicate case-insensitively
        r_text = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Q2 Treasury Notes",
                "content": "# Q2 Treasury Notes\n\nCash reserve is 120M.\n",
                "tags": ["Finance", "2026-Q2", "finance", "  "],
                "metadata": {"tags": ["Treasury", "2026-q2"], "author": "ops"},
                "compile_wiki": False,
            },
        )
        assert r_text.status_code == 200
        doc_id = r_text.json()["document_id"]
        doc = client.get(f"/api/v1/documents/{doc_id}").json()
        assert doc["metadata"]["tags"] == ["Treasury", "2026-q2", "Finance"]
        assert doc["metadata"]["author"] == "ops"

        # Tag filter query matches merged tags
        filtered = client.get("/api/v1/documents", params={"tag": "finance"}).json()
        assert any(d["id"] == doc_id for d in filtered)

        # URL ingest merges top-level tags into metadata["tags"]
        captured_meta: list[dict[str, Any]] = []

        def fake_ingest_url(
            *,
            url: str,
            title: str | None = None,
            metadata: dict[str, Any] | None = None,
            compile_wiki: bool = True,
        ) -> dict[str, Any]:
            captured_meta.append(dict(metadata or {}))
            return kb.ingest_text(
                content="# Remote Doc\n\nRemote service spec.\n",
                title=title or url,
                metadata=metadata,
                compile_wiki=compile_wiki,
            )

        monkeypatch.setattr(kb, "ingest_url", fake_ingest_url)
        r_url = client.post(
            "/api/v1/documents/ingest-url",
            json={
                "url": "https://example.com/spec",
                "title": "Remote Spec",
                "tags": ["External", "Spec"],
                "metadata": {"tags": ["spec", "Runbook"], "origin": "web"},
                "compile_wiki": False,
            },
        )
        assert r_url.status_code == 200
        assert captured_meta == [{"tags": ["spec", "Runbook", "External"], "origin": "web"}]
        url_doc = client.get(f"/api/v1/documents/{r_url.json()['document_id']}").json()
        assert url_doc["metadata"]["tags"] == ["spec", "Runbook", "External"]


# ---------------------------------------------------------------------------
# 3. Ontology v1 CRUD validation, stateful links, revision sync & domain evaluate
# ---------------------------------------------------------------------------


def test_v1_ontology_crud_validation_revision_sync_and_link_type_upsert(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        kb = client.app.state.kb

        # Blank / whitespace entity name rejected on POST
        blank_resp = client.post(
            "/api/v1/ontology/entities",
            json={"name": "   ", "entity_type": "Service"},
        )
        assert blank_resp.status_code == 400

        # Seed a doc with a constraint so we can test v2 constraint cache invalidation on v1 edit
        ing = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "PaymentGateway SLA",
                "content": (
                    "# PaymentGateway 微服务治理与 SLA 规范\n\n"
                    "- 支付延迟：120ms\n\n"
                    "PaymentGateway 的支付延迟不得超过 200ms。\n"
                ),
                "compile_wiki": False,
            },
        )
        assert ing.status_code == 200

        # Warm v2 constraint cache -> currently pass
        c_before = client.post("/api/v2/ontologies/constraints/query", json={}).json()
        assert c_before["evaluation_counts"].get("pass", 0) >= 1
        assert c_before["evaluation_counts"].get("breach", 0) == 0
        rev0 = c_before["ontology_revision"]

        # Register type bumps revision
        r_type = client.post(
            "/api/v1/ontology/types",
            json={"name": "CustomWidget", "description": "Widget type"},
        )
        assert r_type.status_code == 200
        rev1 = kb.graph_store.get_ontology_revision()
        assert rev1 > rev0

        # Create entities bumps revision
        e_a = client.post(
            "/api/v1/ontology/entities",
            json={"name": "AlphaSvc", "entity_type": "Service"},
        ).json()
        rev2 = kb.graph_store.get_ontology_revision()
        assert rev2 > rev1

        e_b = client.post(
            "/api/v1/ontology/entities",
            json={"name": "BetaLedger", "entity_type": "DataStore"},
        ).json()
        rev3 = kb.graph_store.get_ontology_revision()
        assert rev3 > rev2

        # Self-loop rejected with 400
        self_loop = client.post(
            "/api/v1/ontology/links",
            json={
                "source_entity_id": e_a["id"],
                "relation_type": "CALLS",
                "target_entity_id": e_a["id"],
            },
        )
        assert self_loop.status_code == 400

        # Stateful link persists status/condition/evidence, upserts LinkType, and bumps rev
        created_link = client.post(
            "/api/v1/ontology/links",
            json={
                "source_entity_id": e_a["id"],
                "relation_type": "MANUAL_AUDIT_LINK",
                "target_entity_id": e_b["id"],
                "status": "conditional",
                "condition": "requires CAB sign-off",
                "evidence_excerpt": "Manual architecture review note",
            },
        )
        assert created_link.status_code == 200
        lk_body = created_link.json()
        assert lk_body["status"] == "conditional"
        assert lk_body["condition"] == "requires CAB sign-off"
        assert lk_body["evidence_excerpt"] == "Manual architecture review note"
        rev4 = kb.graph_store.get_ontology_revision()
        assert rev4 > rev3

        # v2 linkTypes immediately contains MANUAL_AUDIT_LINK
        ltypes = client.get("/api/v2/ontologies/linkTypes").json()["data"]
        manual_lt = next((lt for lt in ltypes if lt["api_name"] == "MANUAL_AUDIT_LINK"), None)
        assert manual_lt is not None
        assert "conditional" in manual_lt["allowed_statuses"]
        assert "Service" in manual_lt["source_object_types"]
        assert "DataStore" in manual_lt["target_object_types"]

        # Patch PaymentGateway latency above threshold -> bumps rev & invalidates constraint cache!
        pg = kb.ontology.find_entity_by_name("PaymentGateway")
        assert pg is not None
        patched = client.patch(
            f"/api/v1/ontology/entities/{pg.id}",
            json={"properties": {**pg.properties, "支付延迟": "350ms"}},
        )
        assert patched.status_code == 200
        rev5 = kb.graph_store.get_ontology_revision()
        assert rev5 > rev4

        c_after = client.post("/api/v2/ontologies/constraints/query", json={}).json()
        assert c_after["ontology_revision"] == rev5
        assert c_after["evaluation_cached"] is False
        assert c_after["evaluation_counts"].get("breach", 0) >= 1

        # Deleting link & entity each bump revision
        del_lk = client.delete(f"/api/v1/ontology/links/{lk_body['id']}")
        assert del_lk.status_code == 200
        rev6 = kb.graph_store.get_ontology_revision()
        assert rev6 > rev5

        del_ent = client.delete(f"/api/v1/ontology/entities/{e_a['id']}")
        assert del_ent.status_code == 200
        rev7 = kb.graph_store.get_ontology_revision()
        assert rev7 > rev6


def test_v1_evaluate_supports_domain_filter(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "HSBC HK 2026 中期财务报告",
                "content": (
                    "# 香港上海滙豐銀行有限公司 2026 中期財務報告\n\n"
                    "- 普通股權一級比率：17.0%\n"
                    "- 流動性覆蓋比率：135.9%\n\n"
                    "普通股權一級比率須至少維持於 9.88%。\n"
                    "流動性覆蓋比率必須不低於 100%。\n"
                ),
                "compile_wiki": False,
            },
        )
        client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "PaymentGateway 微服务 SLA 规范",
                "content": (
                    "# PaymentGateway 微服务治理与 SLA 规范\n\n"
                    "- 支付延迟：250ms\n\n"
                    "PaymentGateway 的支付延迟不得超过 200ms。\n"
                ),
                "compile_wiki": False,
            },
        )

        global_eval = client.get("/api/v1/ontology/evaluate").json()
        svc_eval = client.get(
            "/api/v1/ontology/evaluate", params={"domain": "service_architecture"}
        ).json()

        assert svc_eval["scope"] == "domain:service_architecture"
        assert svc_eval["counts"]["total"] >= 1
        assert svc_eval["counts"]["total"] < global_eval["counts"]["total"]
        assert svc_eval["counts"]["breach"] >= 1
        assert all("普通股" not in chk["constraint_name"] for chk in svc_eval["checks"])


# ---------------------------------------------------------------------------
# 4. Ontology v2: search_around, timeline, simulate, domain scoping & evolution
# ---------------------------------------------------------------------------


def test_search_around_direction_hop_pruning_and_pre_slice_target_count(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        kb = client.app.state.kb
        seed = kb.ontology.add_entity("Gateway", entity_type="Service")
        mid_ok = kb.ontology.add_entity("TeamAlpha", entity_type="Team")
        mid_dead = kb.ontology.add_entity("TeamBeta", entity_type="Team")
        db_target = kb.ontology.add_entity("CoreDB", entity_type="DataStore")
        svc_target = kb.ontology.add_entity("AuditSvc", entity_type="Service")
        upstream = kb.ontology.add_entity("MobileApp", entity_type="Client")

        kb.ontology.add_link(seed.id, "OWNED_BY", mid_ok.id)
        kb.ontology.add_link(mid_ok.id, "MANAGES", db_target.id)
        kb.ontology.add_link(seed.id, "OWNED_BY", mid_dead.id)
        kb.ontology.add_link(mid_dead.id, "MANAGES", svc_target.id)
        kb.ontology.add_link(upstream.id, "CALLS", seed.id)

        # 1. Direction metadata + true source/target IDs on incoming vs outgoing hops
        both_res = client.post(
            "/api/v2/ontologies/objects/searchAround",
            json={"source_object_ids": [seed.id], "direction": "both", "depth": 1},
        ).json()
        hops_by_to = {h["to_id"]: h for h in both_res["hops"]}

        out_hop = hops_by_to[mid_ok.id]
        assert out_hop["edge_direction"] == "outgoing"
        assert out_hop["from_id"] == seed.id
        assert out_hop["to_id"] == mid_ok.id
        assert out_hop["source_id"] == seed.id
        assert out_hop["target_id"] == mid_ok.id

        in_hop = hops_by_to[upstream.id]
        assert in_hop["edge_direction"] == "incoming"
        assert in_hop["from_id"] == seed.id
        assert in_hop["to_id"] == upstream.id
        assert in_hop["source_id"] == upstream.id
        assert in_hop["target_id"] == seed.id

        # 2. target_count computed BEFORE page_size slicing
        paged_res = client.post(
            "/api/v2/ontologies/objects/searchAround",
            json={
                "source_object_ids": [seed.id],
                "direction": "both",
                "depth": 1,
                "page_size": 1,
            },
        ).json()
        assert len(paged_res["target_objects"]) == 1
        assert paged_res["target_count"] == 3

        # 3. target_object_types prunes dead-end branches from hops
        pruned_res = client.post(
            "/api/v2/ontologies/objects/searchAround",
            json={
                "source_object_ids": [seed.id],
                "direction": "outgoing",
                "depth": 2,
                "target_object_types": ["DataStore"],
            },
        ).json()
        assert pruned_res["target_count"] == 1
        assert [t["id"] for t in pruned_res["target_objects"]] == [db_target.id]
        hop_pairs = [(h["from_id"], h["to_id"]) for h in pruned_res["hops"]]
        assert hop_pairs == [(seed.id, mid_ok.id), (mid_ok.id, db_target.id)]

        # 4. target_where matching nothing yields empty hops
        empty_res = client.post(
            "/api/v2/ontologies/objects/searchAround",
            json={
                "source_object_ids": [seed.id],
                "direction": "outgoing",
                "depth": 2,
                "target_where": {"field": "name", "op": "eq", "value": "NoSuchNode"},
            },
        ).json()
        assert empty_res["target_count"] == 0
        assert empty_res["target_objects"] == []
        assert empty_res["hops"] == []


def test_entity_timeline_sorts_undated_last_and_excludes_from_deltas(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        kb = client.app.state.kb
        ent = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-timeline-bank",
                name="TimelineBank",
                entity_type="Organization",
            )
        )
        kb.graph_store.record_property_facts(
            [
                PropertyFact(
                    id="fact-undated",
                    entity_id=ent.id,
                    property_key="cet1_ratio",
                    value="10.0%",
                    num_value=10.0,
                    unit="%",
                    canonical_metric="cet1",
                    effective_period="",
                    source_doc_id="doc-timeless",
                ),
                PropertyFact(
                    id="fact-q4",
                    entity_id=ent.id,
                    property_key="cet1_ratio",
                    value="15.0%",
                    num_value=15.0,
                    unit="%",
                    canonical_metric="cet1",
                    effective_period="2025-Q4",
                    as_of="2025-12-31",
                    source_doc_id="doc-2025q4",
                ),
                PropertyFact(
                    id="fact-q1",
                    entity_id=ent.id,
                    property_key="cet1_ratio",
                    value="16.5%",
                    num_value=16.5,
                    unit="%",
                    canonical_metric="cet1",
                    effective_period="2026-Q1",
                    as_of="2026-03-31",
                    source_doc_id="doc-2026q1",
                ),
            ]
        )

        tl = client.get(
            f"/api/v2/ontologies/objects/{ent.id}/timeline",
            params={"property_key": "cet1_ratio"},
        ).json()
        assert tl["found"] is True
        assert tl["periods"] == ["2025-Q4", "2026-Q1"]
        assert len(tl["trajectories"]) == 1

        traj = tl["trajectories"][0]
        pts = traj["points"]
        assert [p["effective_period"] for p in pts] == ["2025-Q4", "2026-Q1", ""]
        assert pts[0]["delta"] is None
        assert pts[0]["pct_change"] is None
        assert pts[1]["delta"] == pytest.approx(1.5)
        assert pts[1]["pct_change"] == pytest.approx(10.0)
        assert pts[2]["delta"] is None
        assert pts[2]["pct_change"] is None
        assert traj["net_delta"] == pytest.approx(1.5)
        assert traj["latest_value"] == "16.5%"


def test_simulate_rejects_sourceless_links_with_400(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "PaymentGateway SLA",
                "content": (
                    "# PaymentGateway 微服务治理规范\n\n"
                    "PaymentGateway 必须依赖 RiskEngine 完成风控校验。\n"
                    "严禁 PaymentGateway 直接访问 CoreLedgerDB。\n"
                ),
                "compile_wiki": False,
            },
        )

        # Sourceless add_links without top-level entity -> 400 (NOT false-safe allow)
        bad_add = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "add_links": [{"relation_type": "ACCESSES", "target": "CoreLedgerDB"}],
            },
        )
        assert bad_add.status_code == 400

        # Sourceless remove_links without top-level entity -> 400
        bad_rem = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "remove_links": [{"relation_type": "DEPENDS_ON", "target": "RiskEngine"}],
            },
        )
        assert bad_rem.status_code == 400

        # Explicit link.source works without top-level entity and blocks prohibited link
        ok_block = client.post(
            "/api/v2/ontologies/simulate",
            json={
                "add_links": [
                    {
                        "source": "PaymentGateway",
                        "relation_type": "ACCESSES",
                        "target": "CoreLedgerDB",
                    }
                ],
            },
        )
        assert ok_block.status_code == 200
        assert ok_block.json()["verdict"] == "block"


def test_v2_domain_scoping_merge_404_and_blank_display_name_guard(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        kb = client.app.state.kb
        r1 = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "HSBC HK 2026 中期财务报告",
                "content": (
                    "# 香港上海滙豐銀行有限公司 2026 中期財務報告\n\n"
                    "香港上海滙豐銀行有限公司 屬於 滙豐控股有限公司。\n"
                    "- 普通股權一級比率：17.0%\n"
                ),
                "compile_wiki": False,
            },
        ).json()
        r2 = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "PaymentGateway 微服务 SLA 规范",
                "content": (
                    "# PaymentGateway 微服务治理与 SLA 规范\n\n"
                    "PaymentGateway 必须依赖 RiskEngine 完成风控校验。\n"
                    "- 支付延迟：120ms\n"
                ),
                "compile_wiki": False,
            },
        ).json()
        dom_a = r1["domains"][0]
        dom_b = r2["domains"][0]
        assert dom_a != dom_b

        # Domain-scoped POST routes must NOT allow payload `domains` to widen results
        obj_scoped = client.post(
            f"/api/v2/ontologies/domains/{dom_b}/objects/query",
            json={"domains": [dom_a]},
        )
        assert obj_scoped.status_code == 200
        for rec in obj_scoped.json()["data"]:
            assert dom_b in rec["domains"]
            assert "香港上海" not in rec["name"]

        link_scoped = client.post(
            f"/api/v2/ontologies/domains/{dom_b}/links/query",
            json={"domains": [dom_a]},
        )
        assert link_scoped.status_code == 200
        for rec in link_scoped.json()["data"]:
            assert dom_b in rec["domains"]

        osdk_search = client.post(
            f"/api/v2/ontologies/{dom_b}/objects/Organization/search",
            json={"domains": [dom_a]},
        )
        assert osdk_search.status_code == 200
        for rec in osdk_search.json()["data"]:
            assert dom_b in rec["domains"]

        # merge_domains returns 404 for missing source or target, 400 for same domain
        miss_src = client.post(
            "/api/v2/ontologies/domains/merge",
            json={"source_domain": "nonexistent_src", "target_domain": dom_b},
        )
        assert miss_src.status_code == 404

        miss_tgt = client.post(
            "/api/v2/ontologies/domains/merge",
            json={"source_domain": dom_b, "target_domain": "nonexistent_tgt"},
        )
        assert miss_tgt.status_code == 404

        same_dom = client.post(
            "/api/v2/ontologies/domains/merge",
            json={"source_domain": dom_b, "target_domain": dom_b},
        )
        assert same_dom.status_code == 400

        # update_domain rejects blank display_name (400) without bumping version or revision
        dom_before = kb.graph_store.get_domain(dom_b)
        assert dom_before is not None
        ver_before = dom_before.version
        rev_before = kb.graph_store.get_ontology_revision()

        blank_upd = client.patch(
            f"/api/v2/ontologies/domains/{dom_b}",
            json={"display_name": "   "},
        )
        assert blank_upd.status_code == 400
        dom_after_blank = kb.graph_store.get_domain(dom_b)
        assert dom_after_blank is not None
        assert dom_after_blank.version == ver_before
        assert kb.graph_store.get_ontology_revision() == rev_before

        # No-op patch does not falsely bump version or revision
        noop_upd = client.patch(f"/api/v2/ontologies/domains/{dom_b}", json={})
        assert noop_upd.status_code == 200
        assert noop_upd.json()["version"] == ver_before
        assert kb.graph_store.get_ontology_revision() == rev_before
