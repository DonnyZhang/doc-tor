"""Tests for Phase 2 Hybrid/SQL-Pushdown/Multi-Period Query Engine & Phase 3 Kinetic Paradigms."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from doc_tor.config import Settings
from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat
from doc_tor.models.ontology import (
    BusinessDomain,
    DocumentDomainLink,
    EntityInstance,
    LinkStatus,
    OntologyConstraint,
    OntologyRule,
    PropertyFact,
    RelationLink,
)
from doc_tor.ontology.kinetic import (
    ObjectSetPipelineRequest,
    ObjectSetStep,
    SimulateChangeRequest,
    SimulateLinkChange,
)
from doc_tor.ontology.query import (
    AggregationSpec,
    ConstraintQueryRequest,
    DomainQueryRequest,
    LinkQueryRequest,
    ObjectQueryRequest,
    OntologyQueryEngine,
    OrderBySpec,
    RuleQueryRequest,
    WhereFilter,
    decode_page_token,
    encode_page_token,
)
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.database import Database
from doc_tor.storage.fts import SQLiteFTSIndex
from doc_tor.storage.graph import OntologyGraphStore

_HSBC_MD = """# 香港上海滙豐銀行有限公司 2026 中期財務報告與資本披露

香港上海滙豐銀行有限公司 屬於 滙豐控股有限公司。
香港上海滙豐銀行有限公司 遵循 《銀行業條例》。

本行維持穩健的防護緩衝資本與逆周期緩衝資本水平，資本充足且流動性充裕。

- 除稅前利潤：993.53億港元
- 普通股權一級比率：17.0%
- 總資本比率：22.0%
- 流動性覆蓋比率：135.9%

普通股權一級比率須至少維持於 9.88%。
流動性覆蓋比率必須不低於 100%。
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


class _MockSemanticEmbedder:
    """Deterministic concept-space 4D embedder for testing pure neural vector recall."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for raw in texts:
            t = raw.lower()
            # Dim 0: banking / capital buffer; Dim 1: cross-border clearing;
            # Dim 2: payment latency / gateway; Dim 3: storage / ledger
            v = [0.0, 0.0, 0.0, 0.0]
            if any(k in t for k in ("滙豐", "汇丰", "hsbc", "银行", "銀行", "资本缓冲", "cet1")):
                v[0] = 0.95
                v[1] = 0.25
            elif any(k in t for k in ("cross-border", "clearing", "falcon", "跨境清算")):
                v[1] = 0.96
                v[0] = 0.20
            elif any(k in t for k in ("payment", "支付", "latency", "延迟")):
                v[2] = 0.98
            else:
                v[3] = 0.95
            out.append(v)
        return out


def _init_engine(
    tmp_path: Path, embedder: Any | None = None
) -> tuple[Database, OntologyGraphStore, OntologyQueryEngine]:
    db = Database(tmp_path / "ontology_test.db")
    db.initialize()
    store = OntologyGraphStore(db)
    engine = OntologyQueryEngine(db, store, embedder=embedder)
    return db, store, engine


def _make_kb(tmp_path: Path) -> KnowledgeBase:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
    )
    kb = KnowledgeBase(settings)
    kb.initialize()
    return kb


# ---------------------------------------------------------------------------
# 1. Phase 2: SQL Fact Pushdown & Legacy Entity Compatibility
# ---------------------------------------------------------------------------


def test_sql_pushdown_where_predicates_and_legacy_entity_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, store, engine = _init_engine(tmp_path)
    try:
        hsbc = store.upsert_entity(
            EntityInstance(
                id="ent-hsbc",
                name="香港上海滙豐銀行有限公司",
                entity_type="Organization",
                aliases=["HSBC HK", "HBAP"],
                source_doc_ids=["doc-1"],
            )
        )
        bea = store.upsert_entity(
            EntityInstance(
                id="ent-bea",
                name="東亞銀行有限公司",
                entity_type="Organization",
                aliases=["BEA"],
                source_doc_ids=["doc-2"],
            )
        )
        # Legacy entity inserted purely via upsert_entity with 0 rows in entity_property_facts
        legacy_bank = store.upsert_entity(
            EntityInstance(
                id="ent-legacy",
                name="恒生銀行有限公司",
                entity_type="Organization",
                properties={"普通股權一級比率": "18.2%", "流動性覆蓋比率": "142.0%"},
                source_doc_ids=["doc-legacy"],
            )
        )

        store.record_property_facts(
            [
                PropertyFact(
                    id="f-hsbc-cet1",
                    entity_id=hsbc.id,
                    property_key="普通股權一級比率",
                    value="17.0%",
                    effective_period="2026-Q3",
                    source_doc_id="doc-1",
                ),
                PropertyFact(
                    id="f-hsbc-lcr",
                    entity_id=hsbc.id,
                    property_key="流動性覆蓋比率",
                    value="135.9%",
                    effective_period="2026-Q3",
                    source_doc_id="doc-1",
                ),
                PropertyFact(
                    id="f-hsbc-pbt",
                    entity_id=hsbc.id,
                    property_key="除稅前利潤",
                    value="993.53億港元",
                    effective_period="2026-Q3",
                    source_doc_id="doc-1",
                ),
                PropertyFact(
                    id="f-bea-cet1",
                    entity_id=bea.id,
                    property_key="普通股權一級比率",
                    value="14.2%",
                    effective_period="2026-Q3",
                    source_doc_id="doc-2",
                ),
                PropertyFact(
                    id="f-bea-lcr",
                    entity_id=bea.id,
                    property_key="流動性覆蓋比率",
                    value="128.0%",
                    effective_period="2026-Q3",
                    source_doc_id="doc-2",
                ),
            ]
        )

        sql_calls: list[dict[str, Any]] = []
        orig_sql = store.query_entity_ids_by_fact_sql

        def _spy_sql(**kwargs: Any) -> set[str]:
            sql_calls.append(kwargs)
            return orig_sql(**kwargs)

        monkeypatch.setattr(store, "query_entity_ids_by_fact_sql", _spy_sql)

        # Compound AND + OR + LinkML slot alias + unit-aware pushdown
        res = engine.query_objects(
            ObjectQueryRequest(
                where=WhereFilter.model_validate(
                    {
                        "and": [
                            {"field": "cet1_ratio", "op": "gte", "value": 15.0},
                            {
                                "field": "liquidity_coverage_ratio",
                                "op": "between",
                                "value": [120, 150],
                            },
                        ]
                    }
                )
            )
        )
        assert len(sql_calls) >= 2
        matched_ids = {r["id"] for r in res["data"]}
        # Fact-backed HSBC (17.0%) & legacy Hang Seng (18.2%) match; BEA (14.2%) excluded via SQL
        assert matched_ids == {hsbc.id, legacy_bank.id}

        # OR + exists + contains pushdown
        sql_calls.clear()
        res_or = engine.query_objects(
            ObjectQueryRequest(
                where=WhereFilter.model_validate(
                    {
                        "or": [
                            {"field": "profit_before_tax", "op": "exists", "value": True},
                            {"field": "cet1_ratio", "op": "lt", "value": "14.5%"},
                        ]
                    }
                )
            )
        )
        assert len(sql_calls) >= 2
        assert {r["id"] for r in res_or["data"]} == {hsbc.id, bea.id}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 2. Phase 2: 4-Channel Hybrid RRF Search (Folded CJK + FTS5 + Vector + Chunks)
# ---------------------------------------------------------------------------


def test_hybrid_rrf_cjk_variant_folding_chunk_provenance_and_vectors(tmp_path: Path) -> None:
    embedder = _MockSemanticEmbedder()
    db, store, engine = _init_engine(tmp_path, embedder=embedder)
    fts = SQLiteFTSIndex(db)
    try:
        doc_bank = Document(
            id="doc-hsbc",
            title="香港上海滙豐銀行有限公司 2026 第三季資本披露",
            source_path=None,
            format=DocumentFormat.MARKDOWN,
            content_hash="hash-hsbc",
            markdown=_HSBC_MD,
        )
        doc_sla = Document(
            id="doc-sla",
            title="PaymentGateway 服务治理规范",
            source_path=None,
            format=DocumentFormat.MARKDOWN,
            content_hash="hash-sla",
            markdown=_SLA_MD,
        )
        db.upsert_document(doc_bank)
        db.upsert_document(doc_sla)

        chunk_bank = Chunk(
            id="doc-hsbc:chunk:0",
            document_id="doc-hsbc",
            content=(
                "香港上海滙豐銀行有限公司維持充裕的防護緩衝資本與逆周期緩衝資本，"
                "普通股權一級比率達 17.0%。"
            ),
            metadata=ChunkMetadata(chunk_index=0, heading_path=["資本披露"]),
        )
        chunk_sla = Chunk(
            id="doc-sla:chunk:0",
            document_id="doc-sla",
            content="PaymentGateway 支付延迟 120ms，必须依赖 RiskEngine 完成实时反欺诈风控。",
            metadata=ChunkMetadata(chunk_index=0, heading_path=["SLA"]),
        )
        db.replace_chunks("doc-hsbc", [chunk_bank])
        db.replace_chunks("doc-sla", [chunk_sla])
        fts.index_chunks(doc_bank, [chunk_bank])
        fts.index_chunks(doc_sla, [chunk_sla])

        store.upsert_domain(
            BusinessDomain(
                api_name="banking_regulation",
                display_name="銀行監管與資本合規",
                description="香港銀行業資本充足率與流動性披露",
                keywords=["銀行業條例", "資本緩衝", "CET1"],
                source_doc_ids=["doc-hsbc"],
            )
        )
        store.set_document_domains(
            "doc-hsbc",
            [DocumentDomainLink(document_id="doc-hsbc", domain_api_name="banking_regulation")],
        )

        hsbc = store.upsert_entity(
            EntityInstance(
                id="ent-hsbc",
                name="香港上海滙豐銀行有限公司",
                entity_type="Organization",
                source_doc_ids=["doc-hsbc"],
                source_chunk_ids=["doc-hsbc:chunk:0"],
            )
        )
        ordinance = store.upsert_entity(
            EntityInstance(
                id="ent-ord",
                name="銀行業條例",
                entity_type="Regulation",
                source_doc_ids=["doc-hsbc"],
                source_chunk_ids=["doc-hsbc:chunk:0"],
            )
        )
        pg = store.upsert_entity(
            EntityInstance(
                id="ent-pg",
                name="PaymentGateway",
                entity_type="Service",
                source_doc_ids=["doc-sla"],
                source_chunk_ids=["doc-sla:chunk:0"],
            )
        )
        falcon = store.upsert_entity(
            EntityInstance(
                id="ent-falcon",
                name="Project Falcon",
                entity_type="Service",
                summary="Next-gen settlement mesh",
            )
        )

        store.record_property_facts(
            [
                PropertyFact(
                    id="f-1",
                    entity_id=hsbc.id,
                    property_key="普通股權一級比率",
                    value="17.0%",
                    effective_period="2026-Q3",
                    source_doc_id="doc-hsbc",
                    source_chunk_id="doc-hsbc:chunk:0",
                ),
                PropertyFact(
                    id="f-2",
                    entity_id=pg.id,
                    property_key="支付延迟",
                    value="120ms",
                    source_doc_id="doc-sla",
                    source_chunk_id="doc-sla:chunk:0",
                ),
            ]
        )
        store.add_link(
            RelationLink(
                id="lnk-gov",
                source_entity_id=hsbc.id,
                relation_type="GOVERNED_BY",
                target_entity_id=ordinance.id,
                status=LinkStatus.REQUIRED.value,
                evidence_excerpt="香港上海滙豐銀行有限公司 遵循 《銀行業條例》。",
                source_doc_id="doc-hsbc",
            )
        )
        store.upsert_entity_vectors(
            [
                (hsbc.id, embedder.embed(["香港上海滙豐銀行有限公司 CET1 17%"])[0]),
                (ordinance.id, embedder.embed(["銀行業條例"])[0]),
                (pg.id, embedder.embed(["PaymentGateway latency 120ms"])[0]),
                (falcon.id, embedder.embed(["Project Falcon cross-border clearing"])[0]),
            ]
        )

        # 1) Natural-language Simplified query + WhereFilter matches Traditional HSBC entity
        nl_res = engine.query_objects(
            ObjectQueryRequest(
                query="资本缓冲充足的香港银行",
                where=WhereFilter(field="cet1_ratio", op="gte", value=15),
            )
        )
        assert nl_res["total_count"] == 1
        assert nl_res["data"][0]["id"] == hsbc.id
        assert nl_res["data"][0]["name"] == "香港上海滙豐銀行有限公司"
        assert nl_res["data"][0]["search_score"] > 0

        # 2) Bilingual acronym ("HBAP" / "HSBC HK") and Simplified ("汇丰银行") hit Traditional HSBC
        for q_variant in ("香港上海汇丰银行", "汇丰银行", "HSBC HK", "HBAP"):
            vres = engine.query_objects(ObjectQueryRequest(query=q_variant))
            assert vres["total_count"] >= 1
            assert vres["data"][0]["id"] == hsbc.id

        # 3) Chunk-provenance recall (Channel 4) even with embedder disabled (`semantic=False`):
        # "实时反欺诈" only appears in `doc-sla:chunk:0`, not on `PaymentGateway` name/properties!
        chunk_only_res = engine.query_objects(
            ObjectQueryRequest(query="实时反欺诈", semantic=False)
        )
        assert chunk_only_res["total_count"] == 1
        assert chunk_only_res["data"][0]["id"] == pg.id

        # 4) Pure semantic vector recall (Channel 3): zero lexical/chunk overlap with Project Falcon
        sem_on = engine.query_objects(ObjectQueryRequest(query="跨境清算", semantic=True))
        assert any(r["id"] == falcon.id for r in sem_on["data"])
        sem_off = engine.query_objects(ObjectQueryRequest(query="跨境清算", semantic=False))
        assert all(r["id"] != falcon.id for r in sem_off["data"])

        # 5) Variant-folded `query_domains` & `query_links` (Simplified -> Traditional)
        dom_res = engine.query_domains(DomainQueryRequest(query="银行监管与资本"))
        assert dom_res["total_count"] == 1
        assert dom_res["data"][0]["api_name"] == "banking_regulation"

        link_res = engine.query_links(LinkQueryRequest(query="银行业条例"))
        assert link_res["total_count"] == 1
        assert link_res["data"][0]["relation_type"] == "GOVERNED_BY"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 3. Phase 2: Multi-Period PropertyFact Overlay & `get_entity_timeline`
# ---------------------------------------------------------------------------


def test_multi_period_fact_overlay_include_facts_and_entity_timeline(tmp_path: Path) -> None:
    db, store, engine = _init_engine(tmp_path)
    try:
        hsbc = store.upsert_entity(
            EntityInstance(
                id="ent-hsbc",
                name="香港上海滙豐銀行有限公司",
                entity_type="Organization",
                aliases=["HSBC HK"],
                properties={"headquarters": "Hong Kong"},
                source_doc_ids=["doc-2025", "doc-2026h1", "doc-2026q3"],
            )
        )
        store.record_property_facts(
            [
                PropertyFact(
                    id="f-2025-cet1",
                    entity_id=hsbc.id,
                    property_key="普通股權一級比率",
                    value="15.8%",
                    effective_period="2025",
                    as_of="2025-12-31",
                    source_doc_id="doc-2025",
                ),
                PropertyFact(
                    id="f-2026h1-cet1",
                    entity_id=hsbc.id,
                    property_key="普通股權一級比率",
                    value="16.5%",
                    effective_period="2026-H1",
                    as_of="2026-06-30",
                    source_doc_id="doc-2026h1",
                ),
                PropertyFact(
                    id="f-2026h1-lcr",
                    entity_id=hsbc.id,
                    property_key="流動性覆蓋比率",
                    value="134.0%",
                    effective_period="2026-H1",
                    as_of="2026-06-30",
                    source_doc_id="doc-2026h1",
                ),
                PropertyFact(
                    id="f-2026q3-cet1",
                    entity_id=hsbc.id,
                    property_key="普通股權一級比率",
                    value="17.0%",
                    effective_period="2026-Q3",
                    as_of="2026-09-30",
                    source_doc_id="doc-2026q3",
                ),
                PropertyFact(
                    id="f-2026q3-lcr",
                    entity_id=hsbc.id,
                    property_key="流動性覆蓋比率",
                    value="135.9%",
                    effective_period="2026-Q3",
                    as_of="2026-09-30",
                    source_doc_id="doc-2026q3",
                ),
                PropertyFact(
                    id="f-2026q3-only",
                    entity_id=hsbc.id,
                    property_key="第三季特別資本緩衝",
                    value="2.5%",
                    effective_period="2026-Q3",
                    as_of="2026-09-30",
                    source_doc_id="doc-2026q3",
                ),
            ]
        )

        # Latest materialized state (no `period`) reflects 2026-Q3 (17.0%)
        latest = engine.query_objects(ObjectQueryRequest(include=["timeline"]))
        assert latest["total_count"] == 1
        latest_obj = latest["data"][0]
        assert latest_obj["properties"]["普通股權一級比率"] == "17.0%"
        assert latest_obj["periods"] == ["2025", "2026-H1", "2026-Q3"]
        assert len(latest_obj["property_facts"]) == 6

        # Time-travel query at `period="2026-H1"` overlays 16.5%, hides Q3-only key, checks `where`
        h1_hit = engine.query_objects(
            ObjectQueryRequest(
                period="2026-H1",
                where=WhereFilter(field="cet1_ratio", op="lt", value="16.8%"),
                include=["facts"],
            )
        )
        assert h1_hit["total_count"] == 1
        h1_obj = h1_hit["data"][0]
        assert h1_obj["properties"]["普通股權一級比率"] == "16.5%"
        assert h1_obj["properties"]["流動性覆蓋比率"] == "134.0%"
        assert "第三季特別資本緩衝" not in h1_obj["properties"]
        assert h1_obj["periods"] == ["2025", "2026-H1", "2026-Q3"]
        assert all(f["effective_period"] == "2026-H1" for f in h1_obj["property_facts"])

        # Same `< 16.8%` filter at `period="2026-Q3"` returns 0 objects because Q3 CET1 is 17.0%
        q3_miss = engine.query_objects(
            ObjectQueryRequest(
                period="2026-Q3",
                where=WhereFilter(field="cet1_ratio", op="lt", value="16.8%"),
            )
        )
        assert q3_miss["total_count"] == 0

        # `get_entity_timeline` resolves Simplified name / alias & canonical metric key
        timeline = engine.get_entity_timeline("香港上海汇丰银行", property_key="cet1_ratio")
        assert timeline["found"] is True
        assert timeline["entity_id"] == hsbc.id
        assert timeline["periods"] == ["2025", "2026-H1", "2026-Q3"]
        assert len(timeline["trajectories"]) == 1

        traj = timeline["trajectories"][0]
        assert traj["latest_value"] == "17.0%"
        assert traj["net_delta"] == pytest.approx(1.2)
        pts = traj["points"]
        assert [p["effective_period"] for p in pts] == ["2025", "2026-H1", "2026-Q3"]
        assert [p["num_value"] for p in pts] == [15.8, 16.5, 17.0]
        assert pts[0]["delta"] is None
        assert pts[1]["delta"] == pytest.approx(0.7)
        assert pts[2]["delta"] == pytest.approx(0.5)

        missing_tl = engine.get_entity_timeline("NonExistentBankXYZ")
        assert missing_tl["found"] is False
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. Phase 2: Snapshot Cursor Pagination (`page_token` / `strict_revision`) & Constraint Cache
# ---------------------------------------------------------------------------


def test_snapshot_page_token_strict_revision_and_cached_constraints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, store, engine = _init_engine(tmp_path)
    try:
        doc = Document(
            id="doc-pag",
            title="Pagination & Constraint Cache Spec",
            source_path=None,
            format=DocumentFormat.MARKDOWN,
            content_hash="hash-pag",
            markdown="# Spec",
        )
        db.upsert_document(doc)
        rev0 = store.bump_ontology_revision()
        assert encode_page_token(rev0, 4) != ""
        assert decode_page_token(encode_page_token(rev0, 4)) == (rev0, 4)
        with pytest.raises(ValueError, match="Invalid page_token"):
            decode_page_token("not-valid-base64-json!!!")

        for i in range(5):
            store.upsert_entity(
                EntityInstance(
                    id=f"ent-{i}",
                    name=f"ServiceNode-{i:02d}",
                    entity_type="Service",
                    properties={"支付延迟": f"{100 + i * 10}ms"},
                    source_doc_ids=["doc-pag"],
                )
            )

        store.replace_document_rules(
            "doc-pag",
            [
                OntologyRule(
                    id=f"rule-{i}",
                    document_id="doc-pag",
                    name=f"Rule-{i}",
                )
                for i in range(3)
            ],
        )

        store.replace_document_constraints(
            "doc-pag",
            [
                OntologyConstraint(
                    id="con-lat",
                    document_id="doc-pag",
                    name="ServiceNode-00 latency <= 200ms",
                    constraint_type="threshold",
                    target_entity="ServiceNode-00",
                    target_property="支付延迟",
                    operator="<=",
                    value="200ms",
                    severity="hard",
                )
            ],
        )

        # Verify RuleQueryRequest cursor pagination
        rp1 = engine.query_rules(RuleQueryRequest(page_size=2))
        assert len(rp1["data"]) == 2
        assert rp1["next_page_token"] is not None
        rp2 = engine.query_rules(RuleQueryRequest(page_size=2, page_token=rp1["next_page_token"]))
        assert len(rp2["data"]) == 1
        assert rp2["next_page_token"] is None

        # Page through 5 objects in pages of 2
        p1 = engine.query_objects(
            ObjectQueryRequest(
                page_size=2,
                order_by=[OrderBySpec(field="name", direction="asc")],
            )
        )
        assert [r["name"] for r in p1["data"]] == ["ServiceNode-00", "ServiceNode-01"]
        assert p1["next_offset"] == 2
        assert p1["next_page_token"] is not None
        assert "snapshot_warning" not in p1

        p2 = engine.query_objects(
            ObjectQueryRequest(
                page_size=2,
                page_token=p1["next_page_token"],
                order_by=[OrderBySpec(field="name", direction="asc")],
            )
        )
        assert [r["name"] for r in p2["data"]] == ["ServiceNode-02", "ServiceNode-03"]
        assert p2["next_page_token"] is not None

        # Advance ontology_revision mid-cursor traversal
        new_rev = store.bump_ontology_revision()
        assert new_rev == rev0 + 1

        # strict_revision=True rejects stale cursor token
        with pytest.raises(ValueError, match=f"Ontology advanced from rev #{rev0} to #{new_rev}"):
            engine.query_objects(
                ObjectQueryRequest(
                    page_size=2,
                    page_token=p2["next_page_token"],
                    strict_revision=True,
                    order_by=[OrderBySpec(field="name", direction="asc")],
                )
            )

        # strict_revision=False emits snapshot_warning and completes pagination
        p3 = engine.query_objects(
            ObjectQueryRequest(
                page_size=2,
                page_token=p2["next_page_token"],
                strict_revision=False,
                order_by=[OrderBySpec(field="name", direction="asc")],
            )
        )
        assert [r["name"] for r in p3["data"]] == ["ServiceNode-04"]
        assert p3["next_offset"] is None
        assert p3["next_page_token"] is None
        assert p3["snapshot_warning"] == f"Ontology advanced from rev #{rev0} to #{new_rev}"

        # Incremental Cached Constraint Evaluation
        c_first = engine.query_constraints(ConstraintQueryRequest())
        assert c_first["total_count"] == 1
        assert c_first["evaluation_cached"] is False
        assert c_first["data"][0]["evaluation_status"] == "pass"
        assert store.get_cached_constraint_evaluations(new_rev) is not None

        # Second call at same revision hits SQLite cache without invoking ConstraintEvaluator
        def _fail_if_called(**_kwargs: Any) -> Any:
            raise AssertionError("ConstraintEvaluator.evaluate should not run on cache hit!")

        orig_eval = engine.evaluator.evaluate
        monkeypatch.setattr(engine.evaluator, "evaluate", _fail_if_called)
        c_second = engine.query_constraints(ConstraintQueryRequest())
        assert c_second["evaluation_cached"] is True
        assert c_second["data"][0]["evaluation_status"] == "pass"

        # Bumping ontology_revision invalidates cache and re-evaluates cleanly
        monkeypatch.setattr(engine.evaluator, "evaluate", orig_eval)
        rev2 = store.bump_ontology_revision()
        c_third = engine.query_constraints(ConstraintQueryRequest())
        assert c_third["ontology_revision"] == rev2
        assert c_third["evaluation_cached"] is False
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 5. Phase 3: Chained `ObjectSet` Algebraic Pipeline (`query_object_set`)
# ---------------------------------------------------------------------------


def test_chained_object_set_algebraic_pipeline(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        kb.ingest_text(
            title="HSBC HK 2026 中期財務報告",
            content=_HSBC_MD,
            compile_wiki=False,
        )
        kb.ingest_text(
            title="PaymentGateway SLA 规范",
            content=_SLA_MD,
            compile_wiki=False,
        )

        # Add a second bank with lower CET1 (12.5%) governed by a different regulation
        low_bank = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-small-bank",
                name="小型測試銀行有限公司",
                entity_type="Organization",
                source_doc_ids=[],
            )
        )
        other_reg = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-other-reg",
                name="海外測試指引",
                entity_type="Regulation",
                source_doc_ids=[],
            )
        )
        kb.graph_store.record_property_facts(
            [
                PropertyFact(
                    id="f-low-cet1",
                    entity_id=low_bank.id,
                    property_key="普通股權一級比率",
                    value="12.5%",
                    source_doc_id="manual",
                )
            ]
        )
        kb.graph_store.add_link(
            RelationLink(
                id="lnk-other-gov",
                source_entity_id=low_bank.id,
                relation_type="GOVERNED_BY",
                target_entity_id=other_reg.id,
                status="active",
            )
        )

        # Pipeline 1: filter(cet1_ratio >= 15) -> search_around(GOVERNED_BY)
        pipe_res = kb.ontology_query.query_object_set(
            ObjectSetPipelineRequest(
                base=ObjectQueryRequest(object_types=["Organization"]),
                steps=[
                    ObjectSetStep(
                        op="filter",
                        where=WhereFilter(field="cet1_ratio", op="gte", value=15),
                    ),
                    ObjectSetStep(
                        op="search_around",
                        link_types=["GOVERNED_BY"],
                        direction="outgoing",
                        depth=1,
                    ),
                ],
                include=["links"],
                aggregations=[
                    AggregationSpec(name="by_type", type="count", group_by="object_type")
                ],
            )
        )
        assert pipe_res["total_count"] >= 1
        reached_names = {r["name"] for r in pipe_res["data"]}
        assert any("銀行業條例" in n for n in reached_names)
        assert "海外測試指引" not in reached_names
        assert all(r["hop_distance"] == 1 for r in pipe_res["data"])
        assert len(pipe_res["step_trace"]) == 3
        assert [s["op"] for s in pipe_res["step_trace"]] == ["base", "filter", "search_around"]
        assert pipe_res["step_trace"][1]["output_count"] == 1  # only HSBC has cet1_ratio >= 15

        # Pipeline 2: Set Algebra (`union` -> `intersect` -> `subtract`)
        alg_res = kb.ontology_query.query_object_set(
            ObjectSetPipelineRequest(
                base=ObjectQueryRequest(query="香港上海汇丰银行"),
                steps=[
                    ObjectSetStep(
                        op="union",
                        other=ObjectQueryRequest(object_types=["Organization"]),
                    ),
                    ObjectSetStep(
                        op="subtract",
                        where=WhereFilter(field="cet1_ratio", op="lt", value=15),
                    ),
                    ObjectSetStep(
                        op="intersect",
                        where=WhereFilter(field="cet1_ratio", op="exists", value=True),
                    ),
                ],
            )
        )
        alg_names = {r["name"] for r in alg_res["data"]}
        assert "香港上海滙豐銀行有限公司" in alg_names
        assert "小型測試銀行有限公司" not in alg_names
    finally:
        kb.close()


# ---------------------------------------------------------------------------
# 6. Phase 3: Kinetic What-If Guardrail Simulation (`simulate_change`)
# ---------------------------------------------------------------------------


def test_kinetic_simulate_change_guardrails_and_zero_sqlite_mutation(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        kb.ingest_text(
            title="PaymentGateway 微服务治理与 SLA 规范",
            content=_SLA_MD,
            compile_wiki=False,
        )

        rev_before = kb.graph_store.get_ontology_revision()
        pg_before = kb.graph_store.get_entity_by_name("PaymentGateway")
        assert pg_before is not None
        props_before = dict(pg_before.properties)
        links_before = [(lk.id, lk.relation_type, lk.status) for lk in kb.graph_store.list_links()]

        # 1) Full violation simulation:
        #    - 支付延迟=240ms -> triggers IF_THEN circuit-breaker (>200ms) & breaches <=200ms SLA
        #    - add ACCESSES CoreLedgerDB -> prohibited_link_violation
        #    - remove DEPENDS_ON RiskEngine -> broken_required_link
        sim_block = kb.ontology_query.simulate_change(
            SimulateChangeRequest(
                entity="PaymentGateway",
                set_properties={"支付延迟": "240ms"},
                add_links=[{"relation_type": "ACCESSES", "target": "CoreLedgerDB"}],
                remove_links=[
                    SimulateLinkChange(relation_type="DEPENDS_ON", target="RiskEngine")
                ],
            )
        )

        assert sim_block["verdict"] == "block"
        assert sim_block["allowed"] is False

        # IF_THEN rule ("当支付延迟超过 200ms 时 -> 触发自动熔断告警") triggered
        assert len(sim_block["triggered_rules"]) >= 1
        assert any("熔断" in r["action"] for r in sim_block["triggered_rules"])

        # Hard constraint (`<= 200ms`) newly breached & margin degraded from +80ms to -40ms
        assert len(sim_block["newly_breached_constraints"]) >= 1
        breach = sim_block["newly_breached_constraints"][0]
        assert breach["baseline_status"] == "pass"
        assert breach["status"] == "breach"
        assert any(
            d["margin_delta"] == pytest.approx(-120.0) for d in sim_block["degraded_margins"]
        )

        # Prohibited CoreLedgerDB access blocked
        assert len(sim_block["prohibited_link_violations"]) == 1
        pv = sim_block["prohibited_link_violations"][0]
        assert pv["type"] == "prohibited_link_violation"
        assert "CoreLedgerDB" in pv["target"]

        # Required RiskEngine dependency removal flagged
        assert len(sim_block["broken_required_links"]) == 1
        br = sim_block["broken_required_links"][0]
        assert br["type"] == "broken_required_link"
        assert "RiskEngine" in br["target"]

        # Verify ZERO mutation in SQLite!
        assert kb.graph_store.get_ontology_revision() == rev_before
        pg_after = kb.graph_store.get_entity(pg_before.id)
        assert pg_after is not None
        assert pg_after.properties == props_before
        assert [
            (lk.id, lk.relation_type, lk.status) for lk in kb.graph_store.list_links()
        ] == links_before

        # 2) Safe change (`支付延迟 = 150ms`): does NOT trigger `> 200ms` rule and passes SLA
        sim_allow = kb.ontology_query.simulate_change(
            SimulateChangeRequest(
                entity="PaymentGateway",
                set_properties={"支付延迟": "150ms"},
            )
        )
        assert sim_allow["verdict"] == "allow"
        assert sim_allow["allowed"] is True
        assert sim_allow["triggered_rules"] == []
        assert sim_allow["newly_breached_constraints"] == []
        assert sim_allow["prohibited_link_violations"] == []
        assert sim_allow["broken_required_links"] == []

        # 3) Soft / IF_THEN alert warning (`verdict == "warn"`):
        #    Add a lower-threshold conditional warning rule (> 160ms) while hard SLA stays <= 200ms
        doc_id = pg_before.source_doc_ids[0]
        existing_rules = kb.graph_store.list_rules(document_id=doc_id)
        kb.graph_store.replace_document_rules(
            doc_id,
            [
                *existing_rules,
                OntologyRule(
                    id="rule-early-warn",
                    document_id=doc_id,
                    name="IF 支付延迟 > 160ms -> 发送慢调用预警",
                    rule_type="alert_rule",
                    modality="if_then",
                    status="conditional",
                    condition="当支付延迟超过 160ms 时",
                    action="发送慢调用预警通知",
                    subject_entities=["PaymentGateway"],
                ),
            ],
        )
        # At 170ms (or LinkML unit-converted alias "0.17s"), <= 200ms has 15% headroom (PASS),
        # `> 200ms` rule does NOT fire, `> 160ms` alert rule DOES fire -> verdict == "warn"!
        sim_warn = kb.ontology_query.simulate_change(
            SimulateChangeRequest(
                entity="PaymentGateway",
                set_properties={"payment_latency": "0.17s"},
            )
        )
        assert sim_warn["verdict"] == "warn"
        assert sim_warn["allowed"] is True
        assert sim_warn["newly_breached_constraints"] == []
        assert len(sim_warn["triggered_rules"]) == 1
        assert "慢调用预警" in sim_warn["triggered_rules"][0]["action"]
    finally:
        kb.close()


# ---------------------------------------------------------------------------
# 7. Additional Edge-Case Coverage: Cross-Unit SQL Pushdown, Lazy Vectors,
#    All-Endpoint Cursor Pagination, Hypothetical Entities & Rule/Constraint Link Guardrails
# ---------------------------------------------------------------------------


def test_cross_unit_sql_pushdown_neq_and_missing_exists(tmp_path: Path) -> None:
    db, store, engine = _init_engine(tmp_path)
    try:
        fast_svc = store.upsert_entity(
            EntityInstance(id="svc-fast", name="FastGateway", entity_type="Service")
        )
        slow_svc = store.upsert_entity(
            EntityInstance(id="svc-slow", name="SlowGateway", entity_type="Service")
        )
        store.record_property_facts(
            [
                PropertyFact(
                    id="f-fast",
                    entity_id=fast_svc.id,
                    property_key="支付延迟",
                    value="120ms",
                    source_doc_id="manual",
                ),
                PropertyFact(
                    id="f-slow",
                    entity_id=slow_svc.id,
                    property_key="支付延迟",
                    value="350ms",
                    source_doc_id="manual",
                ),
                PropertyFact(
                    id="f-fast-tag",
                    entity_id=fast_svc.id,
                    property_key="tier_label",
                    value="critical",
                    source_doc_id="manual",
                ),
            ]
        )

        # Fact stored as 120ms (`num_value=120, unit='ms'`), queried as `<= "0.2s"`!
        res_unit = engine.query_objects(
            ObjectQueryRequest(
                where=WhereFilter(field="payment_latency", op="lte", value="0.2s")
            )
        )
        assert [r["id"] for r in res_unit["data"]] == [fast_svc.id]

        # `exists: False` pushdown finds fact-backed entities lacking `tier_label`
        res_no_tag = engine.query_objects(
            ObjectQueryRequest(
                where=WhereFilter(field="tier_label", op="exists", value=False)
            )
        )
        assert [r["id"] for r in res_no_tag["data"]] == [slow_svc.id]

        # `neq` pushdown includes both entities with different value AND entities missing the key
        res_neq = engine.query_objects(
            ObjectQueryRequest(
                where=WhereFilter(field="tier_label", op="neq", value="critical")
            )
        )
        assert [r["id"] for r in res_neq["data"]] == [slow_svc.id]
    finally:
        db.close()


def test_lazy_entity_vector_backfill_and_all_endpoint_cursor_tokens(tmp_path: Path) -> None:
    embedder = _MockSemanticEmbedder()
    db, store, engine = _init_engine(tmp_path, embedder=embedder)
    try:
        for idx in range(3):
            store.upsert_domain(
                BusinessDomain(
                    api_name=f"dom_{idx}",
                    display_name=f"Domain {idx}",
                )
            )
        e_falcon = store.upsert_entity(
            EntityInstance(
                id="ent-f",
                name="FalconCore",
                entity_type="Service",
                summary="Real-time cross-border clearing engine",
            )
        )
        e_db = store.upsert_entity(
            EntityInstance(
                id="ent-d",
                name="ArchiveVault",
                entity_type="DataStore",
                summary="Cold archival tape storage",
            )
        )
        e_aux = store.upsert_entity(
            EntityInstance(
                id="ent-a",
                name="AuditSink",
                entity_type="Service",
            )
        )
        store.add_link(
            RelationLink(
                id="l-1",
                source_entity_id=e_falcon.id,
                relation_type="WRITES_TO",
                target_entity_id=e_db.id,
            )
        )
        store.add_link(
            RelationLink(
                id="l-2",
                source_entity_id=e_falcon.id,
                relation_type="NOTIFY",
                target_entity_id=e_aux.id,
            )
        )

        # `entity_vectors` starts completely empty; first semantic query lazily backfills vectors
        assert store.raw_count("entity_vectors") == 0
        sem_hits = engine.query_objects(ObjectQueryRequest(query="跨境清算", semantic=True))
        assert store.raw_count("entity_vectors") == 3
        assert any(r["id"] == e_falcon.id for r in sem_hits["data"])

        # DomainQueryRequest & LinkQueryRequest & ObjectSetPipelineRequest cursor pagination
        d1 = engine.query_domains(DomainQueryRequest(page_size=2))
        assert len(d1["data"]) == 2 and d1["next_page_token"] is not None
        d2 = engine.query_domains(
            DomainQueryRequest(page_size=2, page_token=d1["next_page_token"])
        )
        assert len(d2["data"]) == 1 and d2["next_page_token"] is None

        l1 = engine.query_links(LinkQueryRequest(page_size=1))
        assert len(l1["data"]) == 1 and l1["next_page_token"] is not None
        l2 = engine.query_links(LinkQueryRequest(page_size=1, page_token=l1["next_page_token"]))
        assert len(l2["data"]) == 1 and l2["next_page_token"] is None

        os1 = engine.query_object_set(ObjectSetPipelineRequest(page_size=2))
        assert len(os1["data"]) == 2 and os1["next_page_token"] is not None
        store.bump_ontology_revision()
        with pytest.raises(ValueError, match="Ontology advanced"):
            engine.query_object_set(
                ObjectSetPipelineRequest(
                    page_size=2,
                    page_token=os1["next_page_token"],
                    strict_revision=True,
                )
            )
    finally:
        db.close()


def test_simulate_change_hypothetical_entity_and_rule_constraint_link_guardrails(
    tmp_path: Path,
) -> None:
    db, store, engine = _init_engine(tmp_path)
    try:
        doc = Document(
            id="doc-policy",
            title="Zero-Trust Architecture Policy",
            source_path=None,
            format=DocumentFormat.MARKDOWN,
            content_hash="hash-zt",
            markdown="# Policy",
        )
        db.upsert_document(doc)
        store.upsert_entity(
            EntityInstance(id="ent-vault", name="SecretKeyVault", entity_type="DataStore")
        )
        store.upsert_entity(
            EntityInstance(id="ent-kms", name="KMSAuthGuard", entity_type="Service")
        )

        # Guardrails expressed ONLY via FORBIDDEN constraint + `must` rule (no RelationLink rows!)
        store.replace_document_constraints(
            "doc-policy",
            [
                OntologyConstraint(
                    id="c-forbid",
                    document_id="doc-policy",
                    name="Forbid CheckoutWorker SecretKeyVault direct access",
                    constraint_type="prohibition",
                    target_entity="CheckoutWorker",
                    operator="forbidden",
                    value="严禁 CheckoutWorker 直接访问 SecretKeyVault",
                    expression="CheckoutWorker FORBIDDEN SecretKeyVault",
                    severity="hard",
                ),
                OntologyConstraint(
                    id="c-hypo-lat",
                    document_id="doc-policy",
                    name="CheckoutWorker latency <= 100ms",
                    constraint_type="threshold",
                    target_entity="CheckoutWorker",
                    target_property="响应延迟",
                    operator="<=",
                    value="100ms",
                    severity="hard",
                ),
            ],
        )
        store.replace_document_rules(
            "doc-policy",
            [
                OntologyRule(
                    id="r-must-kms",
                    document_id="doc-policy",
                    name="CheckoutWorker must depend on KMSAuthGuard",
                    modality="must",
                    action="CheckoutWorker 必须通过 KMSAuthGuard 完成密钥校验",
                    subject_entities=["CheckoutWorker", "KMSAuthGuard"],
                )
            ],
        )

        sim = engine.simulate_change(
            SimulateChangeRequest(
                entity="CheckoutWorker",
                object_type="Service",
                set_properties={"响应延迟": "180ms"},
                add_links=[{"relation_type": "CALLS", "target": "SecretKeyVault"}],
                remove_links=[{"relation_type": "DEPENDS_ON", "target": "KMSAuthGuard"}],
            )
        )
        assert sim["verdict"] == "block"
        assert sim["entity"]["hypothetical"] is True
        assert len(sim["newly_breached_constraints"]) == 1
        assert len(sim["prohibited_link_violations"]) == 1
        assert (
            sim["prohibited_link_violations"][0]["matched_guardrail_type"]
            == "forbidden_constraint"
        )
        assert len(sim["broken_required_links"]) == 1
        assert sim["broken_required_links"][0]["matched_guardrail_type"] == "must_rule"

        # Hypothetical entity was NOT written to SQLite
        assert store.get_entity_by_name("CheckoutWorker") is None
    finally:
        db.close()
