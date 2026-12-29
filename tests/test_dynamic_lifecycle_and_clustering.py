"""End-to-end tests for Wave 2 Part A: multi-period fact lifecycle, dynamic schema/slot pruning,
cross-document entity resolution & merge governance, and unsupervised semantic domain clustering.
"""

from __future__ import annotations

import re
from pathlib import Path

from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase


def _make_kb(tmp_path: Path) -> KnowledgeBase:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
        enable_wiki=False,
    )
    kb = KnowledgeBase(settings)
    kb.initialize()
    return kb


def test_multi_period_ingestion_manual_survival_and_delete_slot_link_pruning(
    tmp_path: Path,
) -> None:
    kb = _make_kb(tmp_path)
    try:
        assert kb.ontology_query.embedder is kb.embedder

        h1_md = """# 香港上海滙豐銀行有限公司 2026年中期財務報告

香港上海滙豐銀行有限公司 遵循 《銀行業條例》。

- 普通股權一級比率：16.5%
- 總資本比率：21.5%

普通股權一級比率須至少維持於 9.88%。
"""
        r_h1 = kb.ingest_text(
            title="香港上海滙豐銀行有限公司 2026年中期財務報告",
            content=h1_md,
            compile_wiki=False,
        )
        doc_h1_id = r_h1["document_id"]

        hsbc = kb.ontology.find_entity_by_name("香港上海滙豐銀行有限公司")
        assert hsbc is not None
        assert hsbc.entity_type == "Organization"
        assert hsbc.canonical_key == "香港上海汇丰银行有限公司"
        assert hsbc.properties.get("普通股權一級比率") == "16.5%"

        # Verify PropertyFact metadata, entity vectors, link source_doc_id, and cached evaluations
        h1_facts = kb.graph_store.list_property_facts(entity_id=hsbc.id)
        cet1_h1 = [f for f in h1_facts if f.canonical_metric == "cet1"]
        assert len(cet1_h1) == 1
        assert cet1_h1[0].effective_period == "2026-H1"
        assert cet1_h1[0].num_value == 16.5
        assert cet1_h1[0].unit == "%"
        assert cet1_h1[0].source_doc_id == doc_h1_id

        q_vec = kb.embedder.embed(["香港上海滙豐銀行 Organization"])[0]
        vec_hits = kb.graph_store.search_entity_vectors(q_vec, limit=10)
        assert any(eid == hsbc.id for eid, _ in vec_hits)

        links_h1 = kb.graph_store.list_links(entity_id=hsbc.id)
        assert links_h1
        assert all(lk.source_doc_id == doc_h1_id for lk in links_h1)

        cur_rev = kb.graph_store.get_ontology_revision()
        cached_evals = kb.graph_store.get_cached_constraint_evaluations(cur_rev)
        assert cached_evals is not None and len(cached_evals) >= 1

        # Manual property edit recorded with source_doc_id='manual' must survive later doc deletes
        updated_manual = kb.ontology.update_entity(
            hsbc.id,
            properties={**hsbc.properties, "监管重要性层级": "D-SIB"},
        )
        assert updated_manual is not None
        manual_facts = kb.graph_store.list_property_facts(
            entity_id=hsbc.id, source_doc_id="manual"
        )
        assert any(
            f.property_key == "监管重要性层级" and f.value == "D-SIB" for f in manual_facts
        )

        # Ingest 2026-Q3 report with updated CET1 (17.0%), Q3-only property, and Q3-only link
        q3_md = """# 香港上海滙豐銀行有限公司 2026年第三季度監管披露

- 普通股權一級比率：17.0%
- 逆周期緩衝資本比率：2.5%

澳洲滙豐零售銀行業務將整合至悉尼分行（有待監管機構批准）。
"""
        r_q3 = kb.ingest_text(
            title="香港上海滙豐銀行有限公司 2026年第三季度監管披露",
            content=q3_md,
            compile_wiki=False,
        )
        doc_q3_id = r_q3["document_id"]

        hsbc_after_q3 = kb.ontology.get_entity(hsbc.id)
        assert hsbc_after_q3 is not None
        assert hsbc_after_q3.properties.get("普通股權一級比率") == "17.0%"
        assert hsbc_after_q3.properties.get("逆周期緩衝資本比率") == "2.5%"
        assert hsbc_after_q3.properties.get("监管重要性层级") == "D-SIB"

        # Multi-period history preserves both 2026-H1 and 2026-Q3 facts
        cet1_facts = [
            f
            for f in kb.graph_store.list_property_facts(entity_id=hsbc.id)
            if f.canonical_metric == "cet1"
        ]
        assert [(f.effective_period, f.value) for f in cet1_facts] == [
            ("2026-H1", "16.5%"),
            ("2026-Q3", "17.0%"),
        ]

        org_type_q3 = kb.graph_store.get_type("Organization")
        assert org_type_q3 is not None
        org_slots_q3 = {p.name for p in org_type_q3.properties}
        assert "逆周期緩衝資本比率" in org_slots_q3
        assert kb.graph_store.get_link_type("INTEGRATED_INTO") is not None

        # Delete 2026-Q3 -> reverts CET1 to 16.5%, keeps manual D-SIB, prunes Q3-only slot & link!
        assert kb.delete_document(doc_q3_id, sync_wiki=False) is True

        hsbc_reverted = kb.ontology.get_entity(hsbc.id)
        assert hsbc_reverted is not None
        assert hsbc_reverted.properties.get("普通股權一級比率") == "16.5%"
        assert "逆周期緩衝資本比率" not in hsbc_reverted.properties
        assert hsbc_reverted.properties.get("监管重要性层级") == "D-SIB"

        org_type_after = kb.graph_store.get_type("Organization")
        assert org_type_after is not None
        org_slots_after = {p.name for p in org_type_after.properties}
        assert "逆周期緩衝資本比率" not in org_slots_after
        # Starter seed properties on Organization are preserved
        assert {"industry", "url"}.issubset(org_slots_after)

        # Q3-only INTEGRATED_INTO LinkType is pruned and removed from BusinessDomain.link_types
        assert kb.graph_store.get_link_type("INTEGRATED_INTO") is None
        for dom in kb.graph_store.list_domains():
            assert "INTEGRATED_INTO" not in dom.link_types
    finally:
        kb.close()


def test_file_update_prunes_stale_slots_and_link_types(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    spec_file = tmp_path / "gateway_sla.md"
    try:
        spec_file.write_text(
            """# PaymentGateway 微服务治理规范

- 可用性：99.95%
- 灰度实验开关：enabled

严禁 PaymentGateway 直接访问 LegacyAuditDB。
""",
            encoding="utf-8",
        )
        r_v1 = kb.ingest_file(spec_file, compile_wiki=False)
        assert r_v1["updated"] is False
        svc_v1 = kb.graph_store.get_type("Service")
        assert svc_v1 is not None
        assert "灰度实验开关" in {p.name for p in svc_v1.properties}
        assert kb.graph_store.get_link_type("ACCESSES") is not None
        assert kb.ontology.find_entity_by_name("LegacyAuditDB") is not None

        # Update file in-place: remove 灰度实验开关 & LegacyAuditDB, add 支付延迟 & RiskEngine
        spec_file.write_text(
            """# PaymentGateway 微服务治理规范

- 可用性：99.99%
- 支付延迟：85ms

PaymentGateway 必须依赖 RiskEngine 完成风控校验。
""",
            encoding="utf-8",
        )
        r_v2 = kb.ingest_file(spec_file, compile_wiki=False)
        assert r_v2["updated"] is True
        assert r_v2["document_id"] == r_v1["document_id"]

        gw = kb.ontology.find_entity_by_name("PaymentGateway")
        assert gw is not None
        assert gw.properties.get("可用性") == "99.99%"
        assert gw.properties.get("支付延迟") == "85ms"
        assert "灰度实验开关" not in gw.properties
        assert kb.ontology.find_entity_by_name("LegacyAuditDB") is None

        svc_v2 = kb.graph_store.get_type("Service")
        assert svc_v2 is not None
        svc_v2_slots = {p.name for p in svc_v2.properties}
        assert "灰度实验开关" not in svc_v2_slots
        assert "支付延迟" in svc_v2_slots
        assert kb.graph_store.get_link_type("ACCESSES") is None
        assert kb.graph_store.get_link_type("DEPENDS_ON") is not None
    finally:
        kb.close()


def test_cross_doc_cjk_resolution_type_promotion_and_merge_governance(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        # Pre-existing generic Concept entity should promote to Service when SLA doc is ingested
        pre_gw = kb.ontology.add_entity(
            name="PaymentGateway",
            entity_type="Concept",
            properties={"owner_team": "core-payments"},
            summary="Gateway node",
        )
        assert pre_gw.entity_type == "Concept"

        kb.ingest_text(
            title="PaymentGateway 服务架构与延迟红线",
            content=(
                "# PaymentGateway 服务架构与延迟红线\n\n"
                "- 支付延迟：110ms\n\n"
                "PaymentGateway 必须依赖 RiskEngine 完成风控校验。\n"
            ),
            compile_wiki=False,
        )
        promoted_gw = kb.ontology.get_entity(pre_gw.id)
        assert promoted_gw is not None
        assert promoted_gw.entity_type == "Service"
        assert promoted_gw.properties.get("owner_team") == "core-payments"
        assert promoted_gw.properties.get("支付延迟") == "110ms"

        # Cross-document Traditional + Simplified Chinese HSBC resolution into 1 Organization
        kb.ingest_text(
            title="香港上海滙豐銀行有限公司 2026年中期資本披露",
            content=(
                "# 香港上海滙豐銀行有限公司 2026年中期資本披露\n\n"
                "香港上海滙豐銀行有限公司（本行）於2026年上半年保持穩健資本水平。\n"
                "- 普通股權一級比率：16.5%\n"
            ),
            compile_wiki=False,
        )
        kb.ingest_text(
            title="香港上海汇丰银行 2026年第三季度财务披露",
            content=(
                "# 2026年第三季度财务与资本披露\n\n"
                "香港上海汇丰银行 必须依赖 授信风控引擎 完成信贷审批。\n"
                "香港上海汇丰银行 遵循 《银行业条例》。\n"
                "- 普通股权一级比率：17.2%\n"
            ),
            compile_wiki=False,
        )

        hsbc_entities = [
            e
            for e in kb.ontology.list_entities()
            if e.entity_type != "Document"
            and "汇丰" in e.canonical_key
            and "控股" not in e.canonical_key
        ]
        assert len(hsbc_entities) == 1
        unified_hsbc = hsbc_entities[0]
        assert unified_hsbc.entity_type == "Organization"
        assert len(unified_hsbc.source_doc_ids) == 2
        assert any("汇丰银行" in a for a in unified_hsbc.aliases)
        # Aligned CJK property key ensures Q3 Simplified 17.2% superseded H1 Traditional 16.5%
        assert unified_hsbc.properties.get("普通股權一級比率") == "17.2%"
        assert "普通股权一级比率" not in unified_hsbc.properties

        # Explicit entity merge governance: suggest_entity_merges + merge_entities
        dup_src = kb.ontology.add_entity(
            name="恒生銀行",
            entity_type="Concept",
            aliases=["HASE"],
            properties={"segment": "Retail Banking"},
            summary="香港本地零售银行",
        )
        dup_tgt = kb.ontology.add_entity(
            name="恒生银行有限公司",
            entity_type="Organization",
            properties={"listed_code": "0011.HK"},
            summary="香港主要商业及零售银行机构，提供财富管理与商业银行服务",
        )
        peer_reg = kb.ontology.find_entity_by_name("银行业条例")
        assert peer_reg is not None
        kb.ontology.add_link(dup_src.id, "GOVERNED_BY", peer_reg.id)
        # Link between dup_src and dup_tgt must NOT become a self-loop after merge
        kb.ontology.add_link(dup_src.id, "RELATES_TO", dup_tgt.id)

        suggestions = kb.suggest_entity_merges(limit=20)
        pair_ids = {(s["source_id"], s["target_id"]) for s in suggestions} | {
            (s["target_id"], s["source_id"]) for s in suggestions
        }
        assert (dup_src.id, dup_tgt.id) in pair_ids

        rev_before = kb.graph_store.get_ontology_revision()
        merged = kb.merge_entities(dup_src.id, dup_tgt.id)
        assert merged.id == dup_tgt.id
        assert merged.entity_type == "Organization"
        assert kb.ontology.get_entity(dup_src.id) is None
        assert "恒生銀行" in merged.aliases
        assert "HASE" in merged.aliases
        assert merged.properties.get("segment") == "Retail Banking"
        assert merged.properties.get("listed_code") == "0011.HK"
        assert kb.graph_store.get_ontology_revision() > rev_before

        merged_links = kb.ontology.list_links(entity_id=merged.id)
        assert all(lk.source_entity_id != lk.target_entity_id for lk in merged_links)
        assert any(
            lk.source_entity_id == merged.id
            and lk.relation_type == "GOVERNED_BY"
            and lk.target_entity_id == peer_reg.id
            for lk in merged_links
        )

        merge_events = [
            ev
            for ev in kb.graph_store.list_evolution_events(limit=10)
            if ev.event_type == "entity_merged"
        ]
        assert len(merge_events) >= 1
        assert merge_events[0].diff["source_entity_id"] == dup_src.id
        assert merge_events[0].diff["target_entity_id"] == dup_tgt.id
    finally:
        kb.close()


def test_unsupervised_semantic_domain_clustering_and_pruning(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        # 1. Two unseen semiconductor manufacturing docs (EUV lithography + wafer defect yield)
        semi_doc_1 = """# EUV Lithography & Photomask Pellicle Process Control

ASML Twinscan High-NA EUV lithography scanners expose 2nm silicon wafers using reflective
multilayer photomasks and carbon-nanotube pellicles. Photoresist dose uniformity and
overlay alignment error must remain within 1.1nm across the wafer reticle field.

- Overlay Error: 0.9nm
- Pellicle Transmission: 91.5%
"""
        semi_doc_2 = """# 3nm Wafer Defect Inspection & Fab Die Yield Optimization

In advanced cleanroom wafer fabrication lines, electron-beam metrology inspects wafer
surface particle defects after plasma etching. Reducing killer defect density improves
good die yield per 300mm wafer lot.

- Die Yield: 93.8%
- Defect Density: 0.04
"""
        r_s1 = kb.ingest_text(
            title="EUV Lithography & Photomask Pellicle Process Control",
            content=semi_doc_1,
            compile_wiki=False,
        )
        r_s2 = kb.ingest_text(
            title="3nm Wafer Defect Inspection & Fab Die Yield Optimization",
            content=semi_doc_2,
            compile_wiki=False,
        )

        assert r_s1["domains"] and r_s1["domains"][0] != "general"
        assert r_s2["domains"] == r_s1["domains"]
        semi_domain_name = r_s1["domains"][0]
        assert "semiconductor" in semi_domain_name
        # Ensure clean hash-free slug (no trailing 6-char hex digest)
        assert not re.search(r"_[0-9a-f]{6}$", semi_domain_name)

        semi_dom = kb.graph_store.get_domain(semi_domain_name)
        assert semi_dom is not None
        assert set(semi_dom.source_doc_ids) == {r_s1["document_id"], r_s2["document_id"]}
        assert len(semi_dom.keywords) >= 6

        s1_links = kb.graph_store.get_document_domains(r_s1["document_id"])
        s2_links = kb.graph_store.get_document_domains(r_s2["document_id"])
        assert s1_links[0].assigned_by == "auto_cluster"
        assert s2_links[0].assigned_by == "auto_cluster"

        # 2. Completely novel open-domain topic outside any anchor list (Specialty Coffee Roasting)
        coffee_1 = """# Specialty Arabica Roasting & Maillard Development Profile

Drum roasters control bean charge temperature, airflow, and first-crack exothermic rate
during washed Ethiopian Arabica coffee roasting to balance Maillard caramelization.
"""
        coffee_2 = """# Sensory Coffee Cupping & Roast Defect Calibration

Q-Grader cupping protocols evaluate Arabica coffee aroma, acidity, sweetness, and
quaker bean roast defects after degassing roasted whole-bean batches.
"""
        r_c1 = kb.ingest_text(
            title="Specialty Arabica Roasting & Maillard Development Profile",
            content=coffee_1,
            compile_wiki=False,
        )
        r_c2 = kb.ingest_text(
            title="Specialty Coffee Cupping & Roast Defect Calibration",
            content=coffee_2,
            compile_wiki=False,
        )
        coffee_domain_name = r_c1["domains"][0]
        assert coffee_domain_name != "general"
        assert coffee_domain_name != semi_domain_name
        assert not re.search(r"_[0-9a-f]{6}$", coffee_domain_name)
        assert r_c2["domains"] == [coffee_domain_name]

        # 3. Trivial 1-line scratch note with zero domain terms still falls back to 'general'
        r_trivial = kb.ingest_text(
            title="Note",
            content="todo: check tomorrow",
            compile_wiki=False,
        )
        assert r_trivial["domains"] == ["general"]

        # 4. Deleting both semiconductor docs prunes the learned semiconductor BusinessDomain!
        assert kb.delete_document(r_s1["document_id"], sync_wiki=False) is True
        semi_mid = kb.graph_store.get_domain(semi_domain_name)
        assert semi_mid is not None
        assert semi_mid.source_doc_ids == [r_s2["document_id"]]

        assert kb.delete_document(r_s2["document_id"], sync_wiki=False) is True
        assert kb.graph_store.get_domain(semi_domain_name) is None
        # Coffee domain remains untouched
        assert kb.graph_store.get_domain(coffee_domain_name) is not None
    finally:
        kb.close()


def test_pure_chinese_unseen_domain_clustering_and_hash_free_slug(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        onc_1 = """# 临床肿瘤免疫治疗与生物标志物二期试验

针对晚期非小细胞肺癌肿瘤患者队列开展双盲临床试验，监测免疫治疗后肿瘤生物标志物表达水平与靶向治疗客观缓解率。
"""
        onc_2 = """# 实体肿瘤患者化疗联合免疫治疗生存期评估

临床试验随访记录各患者队列的无进展生存期与肿瘤病灶缩小比例，评估生物标志物分层疗效。
"""
        r1 = kb.ingest_text(
            title="临床肿瘤免疫治疗与生物标志物二期试验",
            content=onc_1,
            compile_wiki=False,
        )
        r2 = kb.ingest_text(
            title="实体肿瘤患者化疗联合免疫治疗生存期评估",
            content=onc_2,
            compile_wiki=False,
        )
        dom_name = r1["domains"][0]
        assert dom_name != "general"
        assert not re.search(r"_[0-9a-f]{6}$", dom_name)
        assert r2["domains"] == [dom_name]

        dom = kb.graph_store.get_domain(dom_name)
        assert dom is not None
        assert len(dom.source_doc_ids) == 2
        assert len(dom.keywords) >= 4

        assert kb.delete_document(r1["document_id"], sync_wiki=False) is True
        assert kb.delete_document(r2["document_id"], sync_wiki=False) is True
        assert kb.graph_store.get_domain(dom_name) is None
    finally:
        kb.close()


def test_non_seed_custom_object_type_pruning_and_locked_type_preservation(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        from doc_tor.models.document import Document, DocumentFormat
        from doc_tor.models.ontology import EntityInstance, ExtractionResult

        doc = Document(
            id="doc-custom-type",
            title="WaferLot Fabrication Telemetry",
            format=DocumentFormat.MARKDOWN,
            content_hash="hash-custom-type",
            markdown="# WaferLot Telemetry\n\n- Dose: 32mJ",
        )
        kb.db.upsert_document(doc)
        ent_unlocked = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-wafer-lot",
                name="Lot-2026-A1",
                entity_type="WaferLot",
                properties={"dose": "32mJ"},
                source_doc_ids=[doc.id],
            )
        )
        ent_locked = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-reticle-set",
                name="Reticle-EUV-09",
                entity_type="ReticleSet",
                properties={"pellicle": "CNT"},
                source_doc_ids=[doc.id],
            )
        )
        kb.ontology_evolution.evolve_for_document(
            doc,
            ExtractionResult(entities=[ent_unlocked, ent_locked]),
            use_llm=False,
        )
        assert kb.graph_store.get_type("WaferLot") is not None
        assert kb.graph_store.get_type("ReticleSet") is not None

        # Lock ReticleSet; leave WaferLot unlocked
        kb.ontology_evolution.update_object_type("ReticleSet", locked=True)

        # Delete the sole backing document -> unlocked non-seed WaferLot is pruned; locked survives
        assert kb.delete_document(doc.id, sync_wiki=False) is True
        assert kb.graph_store.get_type("WaferLot") is None
        assert kb.graph_store.get_type("ReticleSet") is not None
    finally:
        kb.close()


def test_out_of_order_historical_period_does_not_overwrite_newer_period(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        # Ingest newer 2026-Q3 first
        kb.ingest_text(
            title="香港上海滙豐銀行有限公司 2026年第三季度資本披露",
            content=(
                "# 香港上海滙豐銀行有限公司 2026年第三季度資本披露\n\n"
                "- 普通股權一級比率：17.4%\n"
            ),
            compile_wiki=False,
        )
        # Ingest older 2026-H1 second
        kb.ingest_text(
            title="香港上海滙豐銀行有限公司 2026年中期財務報告",
            content=(
                "# 香港上海滙豐銀行有限公司 2026年中期財務報告\n\n"
                "- 普通股權一級比率：16.3%\n"
            ),
            compile_wiki=False,
        )
        hsbc = kb.ontology.find_entity_by_name("香港上海滙豐銀行有限公司")
        assert hsbc is not None
        assert hsbc.properties.get("普通股權一級比率") == "17.4%"
        facts = [
            f
            for f in kb.graph_store.list_property_facts(entity_id=hsbc.id)
            if f.canonical_metric == "cet1"
        ]
        assert [(f.effective_period, f.value) for f in facts] == [
            ("2026-H1", "16.3%"),
            ("2026-Q3", "17.4%"),
        ]
    finally:
        kb.close()

