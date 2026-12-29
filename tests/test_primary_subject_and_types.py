"""Tests for Phase 1 Part B: Primary Subject & Period Grounding, Slot Hygiene, and ObjectTypes."""

from __future__ import annotations

from pathlib import Path

import pytest

from doc_tor.config import Settings
from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat
from doc_tor.models.ontology import EntityInstance
from doc_tor.ontology.dissector import (
    DocumentOntologyDissector,
    build_document_dissection,
    infer_fine_grained_entity_type,
    is_valid_property_key,
)
from doc_tor.ontology.schema import DEFAULT_ONTOLOGY_TYPES
from doc_tor.pipeline import KnowledgeBase


def test_default_ontology_schema_preserves_legacy_and_adds_fine_grained_types(
    tmp_path: Path,
) -> None:
    by_name = {t.name: t for t in DEFAULT_ONTOLOGY_TYPES}
    legacy_required = {
        "Person",
        "Organization",
        "Concept",
        "Technology",
        "Event",
        "Document",
        "Claim",
    }
    assert legacy_required.issubset(by_name.keys())

    expected_fine_grained = {
        "Regulation": ("regulation", "法规与监管准则"),
        "Service": ("service", "服务与系统组件"),
        "DataStore": ("data_store", "数据存储与账本"),
        "FinancialReport": ("financial_report", "财务与监管报告"),
        "Product": ("product", "业务产品与业务线"),
    }
    for type_name, (api_name, display_name) in expected_fine_grained.items():
        assert type_name in by_name
        otype = by_name[type_name]
        assert otype.api_name == api_name
        assert otype.display_name == display_name

    kb = KnowledgeBase(
        Settings(data_dir=tmp_path / "kb", wiki_dir=tmp_path / "wiki", enable_wiki=False)
    )
    kb.initialize()
    try:
        seeded_names = {t.name for t in kb.ontology.list_types()}
        assert legacy_required.issubset(seeded_names)
        assert set(expected_fine_grained.keys()).issubset(seeded_names)
    finally:
        kb.close()


@pytest.mark.parametrize(
    ("title", "body", "exp_subj", "exp_type", "exp_period", "exp_as_of"),
    [
        (
            "CHN - LIVE DOC - Q3 2026 HBAP Pillar 3",
            (
                "## Page 1\n"
                "2026年第三季度第三支柱監管披露\n"
                "於2026年9月30日（比較數字：於2026年6月30日及2025年12月31日）\n"
                "進一步詳情請參閱《2025年報及賬目》。\n"
            ),
            "香港上海滙豐銀行有限公司",
            "Organization",
            "2026-Q3",
            "2026-09-30",
        ),
        (
            "HBAP 2026 Interim",
            (
                "本文件包括香港上海滙豐銀行有限公司（「本行」）截至2026年6月30日止六個月之"
                "2026年中期財務報告。\n"
            ),
            "香港上海滙豐銀行有限公司",
            "Organization",
            "2026-H1",
            "2026-06-30",
        ),
        (
            "H1 2026 Capital Summary",
            "# 香港上海滙豐銀行有限公司 2026年中期資本概覽\n- 普通股權一級比率：17.0%\n",
            "香港上海滙豐銀行有限公司",
            "Organization",
            "2026-H1",
            "",
        ),
        (
            "FY2025 Annual Filing",
            "本報告涵蓋滙豐控股有限公司（「本集團」）截至2025年12月31日止年度之2025年報。\n",
            "滙豐控股有限公司",
            "Organization",
            "2025",
            "2025-12-31",
        ),
        (
            "PaymentGateway 微服务治理与 SLA 规范",
            "# PaymentGateway 微服务治理与 SLA 规范\n- 可用性：99.95%\n",
            "PaymentGateway",
            "Service",
            "",
            "",
        ),
        (
            "云端隐私与数据合规协议",
            (
                "# 云端隐私与数据合规协议\n"
                "- 加密算法：AES-256-GCM\n"
                "DataVault 必须启用静态加密并遵循 GDPR。\n"
            ),
            "DataVault",
            "DataStore",
            "",
            "",
        ),
    ],
)
def test_extract_document_context_periods_as_of_and_primary_subjects(
    title: str,
    body: str,
    exp_subj: str,
    exp_type: str,
    exp_period: str,
    exp_as_of: str,
) -> None:
    doc = Document(
        id="ctx-doc",
        title=title,
        format=DocumentFormat.PDF,
        content_hash="ctx1",
        markdown=body,
    )
    chunks = [Chunk(id="ctx-c0", document_id=doc.id, chunk_index=0, content=body)]
    ctx = DocumentOntologyDissector().extract_document_context(doc, chunks)
    assert ctx["primary_subject_name"] == exp_subj
    assert ctx["primary_subject_type"] == exp_type
    assert ctx["effective_period"] == exp_period
    assert ctx["as_of"] == exp_as_of


def test_generic_note_fallback_never_uses_document_type() -> None:
    body = "# 密码复杂度策略\n- 最小长度：12位\n最小长度不得少于 8位。\n"
    doc = Document(
        id="note-1",
        title="密码复杂度策略",
        format=DocumentFormat.MARKDOWN,
        content_hash="n1",
        markdown=body,
    )
    chunks = [Chunk(id="note-c0", document_id=doc.id, chunk_index=0, content=body)]
    dissector = DocumentOntologyDissector()
    ctx = dissector.extract_document_context(doc, chunks)
    assert ctx["primary_subject_type"] == "Concept"
    assert ctx["primary_subject_type"] != "Document"

    res = dissector.dissect(doc, chunks, [], [])
    assert not any(e.entity_type == "Document" for e in res.entities)
    subj = next(e for e in res.entities if e.properties.get("最小长度") == "12位")
    assert subj.entity_type == "Concept"
    assert res.constraints[0].target_entity == subj.name


def test_hsbc_pillar3_grounds_cet1_on_organization_not_document_node(tmp_path: Path) -> None:
    pillar3_content = (
        "# CHN - LIVE DOC - Q3 2026 HBAP Pillar 3\n\n"
        "## Page 1\n"
        "2026年第三季度第三支柱監管披露（於2026年9月30日）。\n"
        "本報表乃按照《銀行業條例》及《銀行業（披露）規則》編製，詳情請參閱《2025年報及賬目》。\n\n"
        "## KM1: 監管資本主要指標\n"
        "| 行號 | 指標項目 | 於2026年9月30日 | 於2026年6月30日 |\n"
        "| --- | --- | --- | --- |\n"
        "| 5 & 5a | CET1比率(%) | 17.0 | 17.2 |\n"
        "| 7 & 7a | 總資本比率(%) | 21.6 | 22.0 |\n"
        "| (1) | 附註說明 | — | — |\n"
        "| 百萬港元 | 123,456 | 120,000 | 118,000 |\n\n"
        "11 認可機構(「AI」)特定的總CET1緩衝要求(%) 5.38 5.37\n"
        "14b 槓桿比率 (%) 5.3 6.0\n"
        "26 最低槓桿比率規定(%) 3.0 3.0\n"
        "17 流動性覆蓋比率(%) 135.9 149.0\n"
        "本集團須根據《銀行業流動性規則》第11(1)條保持流動性覆蓋比率不低於100%。\n"
    )
    doc = Document(
        id="hbap-q3-2026",
        title="CHN - LIVE DOC - Q3 2026 HBAP Pillar 3",
        format=DocumentFormat.PDF,
        content_hash="hbapq3",
        markdown=pillar3_content,
    )
    chunks = [
        Chunk(
            id="hbap-c0",
            document_id=doc.id,
            chunk_index=0,
            content=pillar3_content,
            metadata=ChunkMetadata(heading_path=["CHN - LIVE DOC - Q3 2026 HBAP Pillar 3"]),
        )
    ]

    # Simulate base_entities from OntologyExtractor containing the provenance Document node
    base_doc_node = EntityInstance(
        id="prov-doc-1",
        name=doc.title,
        entity_type="Document",
        properties={"format": "pdf", "prop_1_fe9dd8": "noise"},
        source_doc_ids=[doc.id],
    )
    dissector = DocumentOntologyDissector()
    result = dissector.dissect(doc, chunks, [base_doc_node], [])

    assert dissector.last_document_context == {
        "primary_subject_name": "香港上海滙豐銀行有限公司",
        "primary_subject_type": "Organization",
        "effective_period": "2026-Q3",
        "as_of": "2026-09-30",
    }
    dissection_view = dissector.build_document_dissection(doc, result, chunks=chunks)
    assert dissection_view.summary["document_context"] == dissector.last_document_context
    standalone_view = build_document_dissection(doc, result, chunks=chunks)
    assert standalone_view.summary["document_context"]["effective_period"] == "2026-Q3"

    by_name = {e.name: e for e in result.entities if e.entity_type != "Document"}
    assert "香港上海滙豐銀行有限公司" in by_name
    hsbc = by_name["香港上海滙豐銀行有限公司"]
    assert hsbc.entity_type == "Organization"
    assert str(hsbc.properties.get("CET1比率", "")).startswith("17.0%")
    assert str(hsbc.properties.get("流動性覆蓋比率", "")).startswith("135.9%")
    assert str(hsbc.properties.get("槓桿比率", "")).startswith("5.3%")

    # Document node must NEVER hold financial ratios or leaked garbage keys
    doc_nodes = [e for e in result.entities if e.entity_type == "Document"]
    assert len(doc_nodes) == 1
    assert doc_nodes[0].properties == {"format": "pdf"}

    # Fine-grained Regulation and FinancialReport entities extracted from prose
    assert by_name["銀行業條例"].entity_type == "Regulation"
    assert by_name["銀行業流動性規則"].entity_type == "Regulation"
    assert by_name["2025年報及賬目"].entity_type == "FinancialReport"
    assert "KM1: 監管資本主要指標" not in by_name

    # End-to-end KnowledgeBase ingestion, slot hygiene, and compliance evaluation
    kb = KnowledgeBase(
        Settings(data_dir=tmp_path / "kb", wiki_dir=tmp_path / "wiki", enable_wiki=False)
    )
    kb.initialize()
    try:
        ing = kb.ingest_text(
            pillar3_content,
            title="CHN - LIVE DOC - Q3 2026 HBAP Pillar 3",
            fmt=DocumentFormat.PDF,
            compile_wiki=False,
        )
        stored_entities = kb.ontology.list_entities()
        stored_hsbc = next(
            e
            for e in stored_entities
            if e.name == "香港上海滙豐銀行有限公司" and e.entity_type == "Organization"
        )
        assert "17.0%" in str(stored_hsbc.properties.get("CET1比率", ""))
        for d_ent in (e for e in stored_entities if e.entity_type == "Document"):
            assert "CET1比率" not in d_ent.properties
            assert "cet1_ratio" not in d_ent.properties
            assert "流動性覆蓋比率" not in d_ent.properties

        report = kb.evaluate_compliance(document_id=ing["document_id"])
        assert report is not None
        assert report.score == 100.0
        assert report.counts["breach"] == 0
        assert report.counts["pass"] >= 3
        assert all(
            c.matched_entity == "香港上海滙豐銀行有限公司"
            for c in report.checks
            if c.status == "pass"
        )
    finally:
        kb.close()


def test_sla_and_privacy_specs_ground_on_service_and_datastore(tmp_path: Path) -> None:
    sla_md = (
        "# PaymentGateway 微服务治理与 SLA 规范\n\n"
        "- 可用性：99.95%\n"
        "- 支付延迟：120ms\n\n"
        "当支付延迟超过 200ms 时，必须触发自动熔断告警。\n"
        "PaymentGateway 必须依赖 RiskEngine 完成风控校验。\n"
        "严禁 PaymentGateway 直接访问 CoreLedgerDB。\n"
        "PaymentGateway 的支付延迟不得超过 200ms。\n"
    )
    privacy_md = (
        "# 云端隐私与数据合规协议\n\n"
        "- 保留期限：30天\n"
        "- 加密位数：256位\n\n"
        "DataVault 必须符合 GDPR，保留期限不得超过 90天，加密位数不得少于 256位。\n"
    )

    kb = KnowledgeBase(
        Settings(data_dir=tmp_path / "kb", wiki_dir=tmp_path / "wiki", enable_wiki=False)
    )
    kb.initialize()
    try:
        r_sla = kb.ingest_text(
            sla_md, title="PaymentGateway 微服务治理与 SLA 规范", compile_wiki=False
        )
        r_priv = kb.ingest_text(
            privacy_md, title="云端隐私与数据合规协议", compile_wiki=False
        )

        dis_sla = kb.get_document_dissection(r_sla["document_id"])
        assert dis_sla is not None
        sla_ents = {
            (e["name"], e["entity_type"]): e for e in dis_sla.entities
        }
        assert ("PaymentGateway", "Service") in sla_ents
        assert ("RiskEngine", "Service") in sla_ents
        assert ("CoreLedgerDB", "DataStore") in sla_ents
        pg_props = sla_ents[("PaymentGateway", "Service")]["properties"]
        assert pg_props.get("可用性") == "99.95%"
        assert pg_props.get("支付延迟") == "120ms"
        # Preserves v0.2.1 conditional antecedent filter
        assert any(r.modality == "if_then" for r in dis_sla.rules)
        assert [c.operator for c in dis_sla.constraints if c.constraint_type == "threshold"] == [
            "<="
        ]

        dis_priv = kb.get_document_dissection(r_priv["document_id"])
        assert dis_priv is not None
        priv_ents = {
            (e["name"], e["entity_type"]): e for e in dis_priv.entities
        }
        assert ("DataVault", "DataStore") in priv_ents
        assert ("GDPR", "Regulation") in priv_ents
        dv_props = priv_ents[("DataVault", "DataStore")]["properties"]
        assert dv_props.get("保留期限") == "30天"
        assert dv_props.get("加密位数") == "256位"

        priv_eval = kb.evaluate_compliance(document_id=r_priv["document_id"])
        assert priv_eval is not None
        assert priv_eval.counts["breach"] == 0
        assert priv_eval.counts["missing"] == 0
        assert priv_eval.counts["pass"] == 1
        assert priv_eval.counts["warning"] == 1
        assert all(c.matched_entity == "DataVault" for c in priv_eval.checks)
    finally:
        kb.close()


def test_strict_property_key_hygiene_rejects_garbage_keys() -> None:
    garbage_keys = [
        "prop_1_fe9dd8",
        "sft_3b5c7a",
        "prop_deadbe",
        "col_12",
        "field_0_a1b2c3",
        "unnamed_1",
        "1",
        "14b",
        "5 & 5a",
        "EU-14c",
        "HK-1",
        "17.0%",
        "993.53億港元",
        "HK$m",
        "百萬港元",
        "$100",
        "2026-09-30",
        "於2026年6月30日",
        "Q3 2026",
        "x",
        "A",
        "註",
        "(1)",
        "[a]",
        "（二）",
        "[ii]",
        "附註 3",
        "Note 1",
        "其中：衍生工具",
        "減：商譽",
        "經SFT調整的資產負債表內風險承擔（不包括衍生工具及SFT，但包括抵押品）",
    ]
    for bad in garbage_keys:
        assert not is_valid_property_key(bad), f"Expected garbage key to be rejected: {bad!r}"

    clean_keys = [
        "CET1比率",
        "普通股權一級比率",
        "流動性覆蓋比率",
        "流動性覆蓋比率 (1)",
        "認可機構(「AI」)特定的總CET1緩衝要求",
        "除稅前利潤",
        "cet1_ratio",
        "liquidity_coverage_ratio",
        "payment_latency",
        "SLA",
        "负责人",
        "Availability",
    ]
    for good in clean_keys:
        assert is_valid_property_key(good), f"Expected clean domain key to be valid: {good!r}"

    noisy_text = (
        "本文件包括香港上海滙豐銀行有限公司（「本行」）第三支柱披露。\n"
        "- prop_1_fe9dd8: 42\n"
        "- sft_3b5c7a: 99\n"
        "- HK$m: 5000\n"
        "- Note 1: see appendix\n"
        "- cet1_ratio: 17.0%\n"
        "| col | val |\n"
        "| --- | --- |\n"
        "| (1) | 註腳 |\n"
        "| 5 & 5a | 17.0 |\n"
        "| 經SFT調整的資產負債表內風險承擔（不包括衍生工具及SFT，但包括抵押品） | 88,100 |\n"
        "| 流動性覆蓋比率 (1) | 135.9% |\n"
    )
    doc = Document(
        id="hygiene-1",
        title="Hygiene Check",
        format=DocumentFormat.PDF,
        content_hash="hyg1",
        markdown=noisy_text,
    )
    chunks = [Chunk(id="hyg-c0", document_id=doc.id, chunk_index=0, content=noisy_text)]
    res = DocumentOntologyDissector().dissect(doc, chunks, [], [])
    hsbc = next(e for e in res.entities if e.name == "香港上海滙豐銀行有限公司")
    assert hsbc.properties == {
        "cet1_ratio": "17.0%",
        "流動性覆蓋比率": "135.9%",
    }


@pytest.mark.parametrize(
    ("name", "current_type", "context", "expected_type"),
    [
        ("銀行業條例", "Concept", "", "Regulation"),
        ("银行业条例", "Concept", "", "Regulation"),
        ("金融機構(處置機制)條例", "Concept", "", "Regulation"),
        ("香港財務報告準則", "Concept", "", "Regulation"),
        ("HKAS 34", "Concept", "", "Regulation"),
        ("HKFRS", "Concept", "", "Regulation"),
        ("HKFRS 18", "Concept", "", "Regulation"),
        ("IFRS", "Concept", "", "Regulation"),
        ("GDPR", "Concept", "", "Regulation"),
        ("Basel III", "Concept", "", "Regulation"),
        ("Pillar 3", "Concept", "", "Regulation"),
        ("个人金融信息保护技术规范", "Concept", "", "Regulation"),
        ("数据跨境传输规范", "Concept", "所有业务必须遵循《数据跨境传输规范》。", "Regulation"),
        ("PaymentGateway", "Concept", "", "Service"),
        ("PaymentGateway", "Technology", "", "Service"),
        ("OrderService", "Concept", "", "Service"),
        ("RiskEngine", "Technology", "", "Service"),
        ("BillingAPI", "Technology", "", "Service"),
        ("SyncWorker", "Concept", "", "Service"),
        ("支付网关", "Concept", "", "Service"),
        ("订单服务", "Technology", "", "Service"),
        ("AI反欺诈引擎", "Concept", "", "Service"),
        ("CoreLedgerDB", "Concept", "", "DataStore"),
        ("UserDatabase", "Technology", "", "DataStore"),
        ("GeneralLedger", "Concept", "", "DataStore"),
        ("DataVault", "Concept", "", "DataStore"),
        ("SessionCache", "Technology", "", "DataStore"),
        ("Redis", "Technology", "", "DataStore"),
        ("PostgreSQL", "Technology", "", "DataStore"),
        ("SQLite", "Technology", "", "DataStore"),
        ("生产数据库", "Concept", "", "DataStore"),
        ("核心账本", "Concept", "", "DataStore"),
        ("香港上海滙豐銀行有限公司", "Concept", "", "Organization"),
        ("中国工商银行", "Concept", "", "Organization"),
        ("滙豐集團", "Concept", "", "Organization"),
        ("汇丰集团", "Concept", "", "Organization"),
        ("悉尼分行", "Concept", "", "Organization"),
        ("Stripe Inc", "Concept", "", "Organization"),
        ("Palantir Corp", "Concept", "", "Organization"),
        ("HSBC Holdings Ltd", "Concept", "", "Organization"),
        ("HKMA", "Concept", "", "Organization"),
        ("金管局", "Concept", "", "Organization"),
        ("2025年報及賬目", "Concept", "", "FinancialReport"),
        ("2026年中期財務報告", "Concept", "", "FinancialReport"),
        ("Alice Chen", "Person", "", "Person"),
        ("RAG", "Concept", "", "Concept"),
    ],
)
def test_infer_fine_grained_entity_type_taxonomy(
    name: str,
    current_type: str,
    context: str,
    expected_type: str,
) -> None:
    assert infer_fine_grained_entity_type(name, current_type, context) == expected_type
