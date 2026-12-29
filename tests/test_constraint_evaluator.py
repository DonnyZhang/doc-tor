"""Tests for ConstraintEvaluator compliance scoring, unit margins, red-line alerts, API & CLI."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.models.ontology import EntityInstance, OntologyConstraint
from doc_tor.ontology.evaluator import (
    ConstraintEvaluator,
    format_compliance_markdown,
    parse_quantity,
)


def test_parse_quantity_units_and_comparisons() -> None:
    q_pct = parse_quantity("17.0% [2025年底為19.1%]")
    assert q_pct is not None
    assert q_pct.raw_value == 17.0
    assert q_pct.family == "ratio"

    q_bps = parse_quantity("45個基點")
    assert q_bps is not None
    assert q_bps.family == "ratio"
    assert round(q_bps.base_value, 4) == 0.45

    q_cny = parse_quantity("5 万元")
    assert q_cny is not None
    assert q_cny.family == "currency_cny"
    assert q_cny.base_value == 50000.0

    q_ms = parse_quantity("200ms")
    assert q_ms is not None
    assert q_ms.family == "time"
    assert round(q_ms.base_value, 4) == 0.2


def test_constraint_evaluator_pass_warning_breach_range_enum_and_units() -> None:
    bank = EntityInstance(
        id="e-bank",
        name="香港上海滙豐銀行有限公司",
        entity_type="Organization",
        properties={
            "流動性覆蓋比率": "135.9%",
            "槓桿比率": "3.15%",  # tight headroom (<10% above 3.0% => warning)
            "CET1比率": "8.5%",  # below 9.88% => breach
            "逆周期緩衝資本要求": "0.38%",
            "營運狀態": "正常",
            "支付延遲": "0.15s",  # 150ms < 200ms => pass via cross-unit conversion
        },
    )
    constraints = [
        OntologyConstraint(
            id="c1",
            document_id="d1",
            name="LCR >= 100%",
            constraint_type="threshold",
            target_entity="銀行業流動性規則",  # tests cross-entity canonical alias lookup
            target_property="LCR",
            operator=">=",
            value="100%",
            severity="hard",
        ),
        OntologyConstraint(
            id="c2",
            document_id="d1",
            name="LR >= 3.0%",
            constraint_type="threshold",
            target_entity="香港上海滙豐銀行有限公司",
            target_property="槓桿比率",
            operator=">=",
            value="3.0%",
            severity="hard",
        ),
        OntologyConstraint(
            id="c3",
            document_id="d1",
            name="CET1 >= 9.88%",
            constraint_type="threshold",
            target_entity="香港上海滙豐銀行有限公司",
            target_property="CET1比率",
            operator=">=",
            value="9.88%",
            severity="hard",
        ),
        OntologyConstraint(
            id="c4",
            document_id="d1",
            name="CCyB in 0% ~ 2.5%",
            constraint_type="range",
            target_entity="香港上海滙豐銀行有限公司",
            target_property="逆周期緩衝資本要求",
            operator="between",
            value="0% ~ 2.5%",
            severity="hard",
        ),
        OntologyConstraint(
            id="c5",
            document_id="d1",
            name="Status enum",
            constraint_type="enum",
            target_entity="香港上海滙豐銀行有限公司",
            target_property="營運狀態",
            operator="in",
            value="正常 / 觀察 / 凍結",
            severity="soft",
        ),
        OntologyConstraint(
            id="c6",
            document_id="d1",
            name="Latency < 200ms",
            constraint_type="threshold",
            target_entity="香港上海滙豐銀行有限公司",
            target_property="支付延遲",
            operator="<",
            value="200ms",
            severity="hard",
        ),
        OntologyConstraint(
            id="c7",
            document_id="d1",
            name="Restricted cash",
            constraint_type="restriction",
            target_entity="香港上海滙豐銀行有限公司",
            target_property="restricted_cash",
            operator="restricted",
            value="2,010.03億港元",
            expression="RESTRICTED(cash = 2,010.03億港元)",
            severity="hard",
        ),
    ]

    report = ConstraintEvaluator(warning_headroom_pct=10.0).evaluate(
        scope="document:d1",
        title="HSBC Stress Test",
        entities=[bank],
        constraints=constraints,
    )
    by_id = {c.constraint_id: c for c in report.checks}

    assert by_id["c1"].status == "pass"
    assert by_id["c1"].margin == 35.9
    assert by_id["c1"].matched_entity == "香港上海滙豐銀行有限公司"

    assert by_id["c2"].status == "warning"
    assert by_id["c2"].margin == 0.15

    assert by_id["c3"].status == "breach"
    assert by_id["c3"].margin == -1.38

    assert by_id["c4"].status == "pass"
    assert by_id["c5"].status == "pass"
    assert by_id["c6"].status == "pass"
    assert by_id["c6"].margin == 50.0  # 200ms - 150ms

    assert by_id["c7"].status == "info"
    assert report.counts["pass"] == 4
    assert report.counts["warning"] == 1
    assert report.counts["breach"] == 1
    assert report.counts["info"] == 1
    assert report.alerts[0]["level"] == "critical"
    assert any(a["level"] == "warning" for a in report.alerts)
    assert any(a["level"] == "watch" for a in report.alerts)

    md = format_compliance_markdown(report)
    assert "# 本体合规校验与安全垫评估报告" in md
    assert "+35.9%" in md or "+35.90%" in md
    assert "-1.38%" in md


def test_evaluate_cli_export_and_fastapi_routes(tmp_path: Path) -> None:
    filing = tmp_path / "pillar3_sample.txt"
    filing.write_text(
        "本文件包括香港上海滙豐銀行有限公司（「本行」）第三支柱披露。\n"
        "5 & 5a CET1比率(%) 17.0 19.1\n"
        "7 & 7a 總資本比率(%) 21.6 23.6\n"
        "11 認可機構(「AI」)特定的總CET1緩衝要求(%) 5.38 5.37\n"
        "14b 槓桿比率 (%) 5.3 6.0\n"
        "26 最低槓桿比率規定(%) 3.0 3.0\n"
        "17 流動性覆蓋比率(%) 135.9 149.0\n"
        "本集團須根據《銀行業流動性規則》第11(1)條保持流動性覆蓋比率不低於100%。\n"
        "最低資本規定代表數額等同風險加權數額8%的第一支柱資本要求。\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "kb"
    export_md = tmp_path / "scorecard.md"

    runner = CliRunner()
    cli_res = runner.invoke(
        cli_app,
        [
            "evaluate",
            str(filing),
            "--data-dir",
            str(data_dir),
            "--no-wiki",
            "--export",
            str(export_md),
            "--json",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    payload = json.loads(cli_res.output)
    assert payload["score"] == 100.0
    assert payload["grade"] == "A"
    assert payload["counts"]["pass"] >= 4
    assert payload["counts"]["breach"] == 0
    assert export_md.is_file()
    assert "135.9%" in export_md.read_text(encoding="utf-8")

    # Verify REST API endpoints (/api/v1/ontology/evaluate and /api/v1/documents/{id}/evaluate)
    app = create_app(Settings(data_dir=data_dir))
    with TestClient(app) as client:
        kb_eval = client.get("/api/v1/ontology/evaluate")
        assert kb_eval.status_code == 200
        kb_body = kb_eval.json()
        assert kb_body["score"] == 100.0
        assert kb_body["counts"]["pass"] >= 4

        docs = client.get("/api/v1/documents").json()
        doc_id = docs[0]["id"]
        doc_eval = client.get(f"/api/v1/documents/{doc_id}/evaluate")
        assert doc_eval.status_code == 200
        assert doc_eval.json()["scope"] == f"document:{doc_id}"


def test_conditional_trigger_clause_not_misread_as_threshold_constraint(tmp_path: Path) -> None:
    """Conditional trigger '当支付延迟超过 200ms 时' must stay an IF_THEN rule, not '> 200ms'."""
    from doc_tor.pipeline import KnowledgeBase

    kb = KnowledgeBase(
        Settings(data_dir=tmp_path / "kb", wiki_dir=tmp_path / "wiki", enable_wiki=False)
    )
    kb.initialize()
    try:
        ing = kb.ingest_text(
            title="PaymentGateway 微服务治理与 SLA 规范",
            content=(
                "# PaymentGateway 微服务治理与 SLA 规范\n\n"
                "- 支付延迟：120ms\n\n"
                "当支付延迟超过 200ms 时，必须触发自动熔断告警。\n"
                "PaymentGateway 的支付延迟不得超过 200ms。\n"
            ),
            compile_wiki=False,
        )
        dissection = kb.get_document_dissection(ing["document_id"])
        assert dissection is not None
        # IF_THEN rule is preserved
        assert any(r.modality == "if_then" for r in dissection.rules)
        # Only '<= 200ms' threshold constraint exists (no inverted '> 200ms' constraint)
        ops = [c.operator for c in dissection.constraints if c.constraint_type == "threshold"]
        assert "<=" in ops
        assert ">" not in ops

        report = kb.evaluate_compliance(document_id=ing["document_id"])
        assert report is not None
        assert report.counts["breach"] == 0
        assert report.counts["pass"] >= 1
    finally:
        kb.close()
