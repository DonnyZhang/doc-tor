"""Tests for Document Ontology Dissection (entity properties, link states, rules, constraints)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase

SAMPLE_ZH_POLICY = """# 订单与风控业务规范

## 订单服务
- 负责人：张明
- 版本：v2.4
- SLA：99.95%
- 状态：已上线

订单号必须全局唯一，手机号不能为空。
订单状态仅限：待支付 / 已支付 / 已风控 / 已发货 / 已取消。
单笔订单金额不得超过 50000 元，用户的登录密码长度必须为 8 到 32 位。
支付接口 P99 延迟必须小于 200ms，退款申请必须在 24 小时内完成审批。

## 系统交互与 Link 状态
订单服务必须依赖风控系统完成交易校验。
当订单金额大于 10000 元时，订单必须由风控总监审批。
严禁前端应用直接访问生产数据库。
旧版短信网关已废弃，已被统一消息中心替代。
订单服务计划调用AI反欺诈引擎（二期上线）。

## 状态流转与业务规则
当用户支付成功时，订单从「待支付」流转为「已支付」。
如果连续支付失败 3 次，则自动冻结账户并触发风控告警。
严禁明文存储用户密码。
建议高风险订单开启人工复核。
"""

SAMPLE_EN_SPEC = """# Payment Gateway Specification

## PaymentService
- Owner: Alice Chen
- Version: 3.1
- Availability: 99.99%

PaymentService must use FraudEngine for transaction scoring.
WebClient must not directly access ProductionDB.
LegacySMS is replaced by UnifiedNotifier.
If transaction amount exceeds 10000, PaymentService triggers ManualReview.
Order transitions from Pending to Paid.
API latency must be less than 150ms.
Password length must be between 8 and 32 characters.
OrderId must be unique.
CustomerEmail is required.
"""


def test_dissect_chinese_business_document_end_to_end(tmp_path: Path) -> None:
    kb = KnowledgeBase(Settings(data_dir=tmp_path / "kb"))
    kb.initialize()
    try:
        res = kb.ingest_text(SAMPLE_ZH_POLICY, title="订单与风控业务规范", compile_wiki=False)
        assert res["rules"] >= 5
        assert res["constraints"] >= 6

        dissection = kb.get_document_dissection(res["document_id"])
        assert dissection is not None

        # 1. Entities & extracted properties
        ent_by_name = {e["name"]: e for e in dissection.entities}
        assert "订单服务" in ent_by_name
        order_props = ent_by_name["订单服务"]["properties"]
        assert order_props.get("负责人") == "张明"
        assert order_props.get("SLA") == "99.95%"
        assert order_props.get("版本") == "v2.4"

        # 2. Link States (required, conditional, prohibited, deprecated, planned)
        statuses = {lk["status"] for lk in dissection.links}
        assert "prohibited" in statuses
        assert "deprecated" in statuses
        assert "required" in statuses or "conditional" in statuses
        assert "planned" in statuses

        prohibited_links = [lk for lk in dissection.links if lk["status"] == "prohibited"]
        assert any("前端" in lk["source"] and "数据库" in lk["target"] for lk in prohibited_links)
        deprecated_links = [lk for lk in dissection.links if lk["status"] == "deprecated"]
        assert any(lk["relation_type"] == "REPLACED_BY" for lk in deprecated_links)

        # 3. Business Rules (if_then, state_transition, must_not, should)
        modalities = {r.modality for r in dissection.rules}
        assert "state_transition" in modalities
        assert "if_then" in modalities or "must" in modalities
        assert "must_not" in modalities
        assert any(
            r.rule_type == "state_transition" and "待支付" in r.action and "已支付" in r.action
            for r in dissection.rules
        )

        # 4. Constraints (threshold, range, temporal, enum, uniqueness, required, prohibition)
        c_types = {c.constraint_type for c in dissection.constraints}
        assert "threshold" in c_types
        assert "range" in c_types
        assert "temporal" in c_types
        assert "enum" in c_types
        assert "uniqueness" in c_types
        assert "required" in c_types
        assert "prohibition" in c_types

        # 5. Audit log captured ontology_dissect stage
        runs = kb.db.list_document_processing_runs(res["document_id"])
        assert runs
        stages = {entry["stage"] for entry in runs[0]["logs"]}
        assert "ontology_dissect" in stages
    finally:
        kb.close()


def test_dissect_english_document_api_and_cli(tmp_path: Path) -> None:
    data_dir = tmp_path / "api_kb"
    sample_file = tmp_path / "payment_spec.txt"
    sample_file.write_text(SAMPLE_EN_SPEC, encoding="utf-8")

    # CLI: doc-tor dissect <file> --json
    runner = CliRunner()
    cli_res = runner.invoke(
        cli_app, ["dissect", str(sample_file), "--json", "--data-dir", str(data_dir)]
    )
    assert cli_res.exit_code == 0, cli_res.output
    payload = json.loads(cli_res.output)
    assert payload["summary"]["rule_count"] >= 4
    assert payload["summary"]["constraint_count"] >= 4
    link_statuses = set(payload["summary"]["link_status_counts"].keys())
    assert "prohibited" in link_statuses
    assert "deprecated" in link_statuses

    # FastAPI: POST /api/v1/documents/upload -> GET /api/v1/documents/{doc_id}/dissection
    app = create_app(Settings(data_dir=data_dir))
    with TestClient(app) as client:
        up = client.post(
            "/api/v1/documents/upload",
            files={"file": ("policy.txt", SAMPLE_ZH_POLICY.encode("utf-8"), "text/plain")},
            data={"compile_wiki": "false"},
        )
        assert up.status_code == 200
        body = up.json()
        assert body["rules"] >= 5
        assert body["constraints"] >= 6

        dis = client.get(f"/api/v1/documents/{body['document_id']}/dissection")
        assert dis.status_code == 200
        d_json = dis.json()
        assert d_json["summary"]["entities_with_properties"] >= 1
        assert d_json["summary"]["rule_count"] == body["rules"]
        assert d_json["summary"]["constraint_count"] == body["constraints"]

        direct = client.post(
            "/api/v1/documents/dissect",
            json={
                "title": "Inline Spec",
                "content": SAMPLE_EN_SPEC,
                "format": "text",
                "compile_wiki": False,
            },
        )
        assert direct.status_code == 200
        assert direct.json()["summary"]["constraint_count"] >= 4


def test_dissector_unit_link_states_dedup_and_optional_llm() -> None:
    from doc_tor.models.document import Chunk, Document, DocumentFormat
    from doc_tor.ontology.dissector import DocumentOntologyDissector, infer_link_status

    assert infer_link_status("严禁前端应用直接访问生产数据库")[0] == "prohibited"
    assert infer_link_status("旧版短信网关已废弃，已被统一消息中心替代")[0] == "deprecated"
    assert infer_link_status("二期计划接入AI反欺诈引擎")[0] == "planned"
    st_cond, cond = infer_link_status("当订单金额大于 10000 元时，订单必须由风控总监审批")
    assert st_cond == "conditional"
    assert "10000" in cond
    assert infer_link_status("订单服务必须依赖风控系统")[0] == "required"
    assert infer_link_status("订单服务记录日志")[0] == "active"

    class _StubDissectLLM:
        def complete(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> str:
            return "{}"

        def complete_json(self, prompt: str, system: str | None = None) -> dict[str, object]:
            assert system and "Ontology Dissection Analyst" in system
            return {
                "entity_properties": [
                    {"entity": "订单服务", "type": "Technology", "properties": {"tier": "core"}}
                ],
                "rules": [
                    {
                        "name": "异地登录二次验证",
                        "rule_type": "access_policy",
                        "modality": "must",
                        "status": "conditional",
                        "condition": "异地登录",
                        "action": "强制触发 MFA 二次验证",
                        "subjects": ["用户"],
                    }
                ],
                "constraints": [],
                "link_states": [],
            }

    doc = Document(
        id="u-1",
        title="风控规范",
        format=DocumentFormat.TEXT,
        content_hash="u1",
        markdown="## 背景与目标\n单笔订单金额不得超过 50000 元。",
    )
    chunks = [
        Chunk(
            id="u-1-c0",
            document_id=doc.id,
            chunk_index=0,
            content="## 背景与目标\n单笔订单金额不得超过 50000 元。",
        )
    ]
    dissector = DocumentOntologyDissector(llm=_StubDissectLLM(), enable_llm_enrichment=True)
    res = dissector.dissect(doc, chunks, [], [])

    assert "背景与目标" not in {e.name for e in res.entities}
    order_svc = next(e for e in res.entities if e.name == "订单服务")
    assert order_svc.properties["tier"] == "core"
    assert any(r.name == "异地登录二次验证" for r in res.rules)
    # "不得超过 50000 元" must only emit <=, never duplicate >
    ops = [c.operator for c in res.constraints if "50000" in c.value]
    assert ops == ["<="]


def test_dissector_hk_financial_filing_kpis_links_and_false_positive_guards() -> None:
    from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat
    from doc_tor.ontology.dissector import DocumentOntologyDissector

    # Includes Kangxi radicals (⾏/⾦/⼲), Page headings, financial KPI bullets,
    # HKFRS 5 rules/constraints, M&A disposals, and "若干"/"不可觀察" traps.
    sample = (
        "## Page 1\n"
        "本文件包括香港上海滙豐銀⾏有限公司（「本⾏」）之2026年中期財務報告。\n"
        "本報表乃按照《銀⾏業條例》及《香港財務報告準則》HKAS 34編製。\n"
        "– 除稅前利潤上升40%至993.53億港元（2025年上半年為711.88億港元）。\n"
        "– 普通股權⼀級比率為17%（2025年底為19.1%），總資本比率為22%（2025年底為23.6%）。\n"
        "採用涉及重大不可觀察數據之估值方法計量若⼲⾦融⼯具。\n"
        "倘非流動資產的賬面值高於公允值減出售成本，則會確認一項減值虧損。\n"
        "出售事項預期應於分類之日起計一年內完成。\n"
        "本行完成交易，將斯里蘭卡零售銀行業務出售予Nations Trust Bank PLC。\n"
        "澳洲滙豐的企業及機構理財業務將整合至香港上海滙豐銀行有限公司悉尼分行"
        "（有待監管機構批准）。\n"
        "香港上海滙豐銀行有限公司為於英格蘭註冊成立的滙豐控股有限公司間接持有之全資附屬機構。\n"
    )
    doc = Document(
        id="hk-fin-1",
        title="HBAP 2026 Interim",
        format=DocumentFormat.PDF,
        content_hash="hk1",
        markdown=sample,
    )
    chunks = [
        Chunk(
            id="hk-fin-1-c0",
            document_id=doc.id,
            chunk_index=0,
            content=sample,
            metadata=ChunkMetadata(heading_path=["Page 1"]),
        )
    ]
    res = DocumentOntologyDissector().dissect(doc, chunks, [], [])
    ent_by_name = {e.name: e for e in res.entities}

    # Page headings must never become entities
    assert "Page 1" not in ent_by_name
    # Reporting entity gets NFKC-normalized KPI properties
    hsbc = ent_by_name["香港上海滙豐銀行有限公司"]
    assert "993.53億港元" in str(hsbc.properties.get("除稅前利潤", ""))
    assert "17%" in str(hsbc.properties.get("普通股權一級比率", ""))
    assert "22%" in str(hsbc.properties.get("總資本比率", ""))

    # False-positive guards: "不可觀察" and "若干" must NOT trigger FORBIDDEN or bogus IF rules
    assert not any(c.constraint_type == "prohibition" for c in res.constraints)
    assert not any("干" in r.condition for r in res.rules)

    # Real corporate, regulatory, and M&A stateful links
    id_to_name = {e.id: e.name for e in res.entities}
    links_sig = {
        (
            id_to_name[lk.source_entity_id],
            lk.relation_type,
            id_to_name[lk.target_entity_id],
            lk.status,
        )
        for lk in res.links
    }
    assert ("香港上海滙豐銀行有限公司", "GOVERNED_BY", "銀行業條例", "required") in links_sig
    assert (
        "斯里蘭卡零售銀行業務",
        "DISPOSED_TO",
        "Nations Trust Bank PLC",
        "deprecated",
    ) in links_sig
    assert ("香港上海滙豐銀行有限公司", "SUBSIDIARY_OF", "滙豐控股有限公司", "active") in links_sig
    assert any(
        rel == "INTEGRATED_INTO" and st == "conditional" for _, rel, _, st in links_sig
    )
    # Real HKFRS 5 temporal constraint & impairment rule
    assert any(c.constraint_type == "temporal" and "一年" in c.value for c in res.constraints)
    assert any("減值虧損" in r.action for r in res.rules)


