"""Tests for Multi-period OntologyDiffEngine, CLI `doc-tor diff`, REST API, and Web UI assets."""

from __future__ import annotations

import json
import re
from pathlib import Path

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
from doc_tor.ontology.diff import OntologyDiffEngine, format_diff_markdown


def test_ontology_diff_engine_property_deltas_alerts_links_rules_and_constraints() -> None:
    base_bank = EntityInstance(
        id="e-bank-base",
        name="香港上海滙豐銀行有限公司",
        entity_type="Organization",
        properties={
            "普通股權一級比率": "19.1%",
            "總資本比率": "23.6%",
            "成本效益比率": "43.2%",
            "預期信貸損失比率": "0.39%",
            "除稅前利潤": "711.88億港元",
        },
    )
    base_sub = EntityInstance(
        id="e-sub-base", name="斯里蘭卡零售銀行業務", entity_type="Organization"
    )
    base_buyer = EntityInstance(
        id="e-buyer-base", name="Nations Trust Bank PLC", entity_type="Organization"
    )
    base_doc = EntityInstance(
        id="e-doc-base",
        name="HBAP Q3 2025",
        entity_type="Document",
        properties={
            "format": "pdf",
            "CET1比率": "17.5%",
            "認可機構特定的總CET1緩衝要求": "5.35%",
            "流動性覆蓋比率": "162.1%",
        },
    )

    target_bank = EntityInstance(
        id="e-bank-target",
        name="香港上海滙豐銀行有限公司",
        entity_type="Organization",
        properties={
            "普通股權一級比率": "17.0%",  # -2.10% => downward alert
            "總資本比率": "22.0%",  # -1.60% => downward alert
            "成本效益比率": "48.5%",  # +5.30% => adverse cost rise alert
            "預期信貸損失比率": "0.33%",  # lower is better => NO alert
            "除稅前利潤": "993.53億港元",  # +281.65 億港元 => positive
        },
    )
    target_sub = EntityInstance(
        id="e-sub-target", name="斯里蘭卡零售銀行業務", entity_type="Organization"
    )
    target_buyer = EntityInstance(
        id="e-buyer-target", name="Nations Trust Bank PLC", entity_type="Organization"
    )
    target_doc = EntityInstance(
        id="e-doc-target",
        name="HBAP Q3 2026",
        entity_type="Document",
        properties={
            "format": "pdf",
            "CET1比率": "17.0%",
            "認可機構特定的總CET1緩衝要求": "5.38%",
            "LCR": "135.9%",  # matches 流動性覆蓋比率 canonically!
        },
    )

    base_res = ExtractionResult(
        entities=[base_bank, base_sub, base_buyer, base_doc],
        links=[
            RelationLink(
                id="l1",
                source_entity_id="e-sub-base",
                target_entity_id="e-buyer-base",
                relation_type="DISPOSED_TO",
                status="conditional",
                condition="須獲監管機構批准",
            )
        ],
        rules=[
            OntologyRule(
                id="r1",
                document_id="doc-2025",
                name="旧规则",
                rule_type="obligation",
                condition="資本低於緩衝",
                action="須向金管局申報",
                modality="MUST",
            )
        ],
        constraints=[
            OntologyConstraint(
                id="c1",
                document_id="doc-2025",
                name="CET1 下限",
                constraint_type="threshold",
                target_entity="香港上海滙豐銀行有限公司",
                target_property="CET1比率",
                operator=">=",
                value="9.50%",
                severity="hard",
            )
        ],
    )
    target_res = ExtractionResult(
        entities=[target_bank, target_sub, target_buyer, target_doc],
        links=[
            RelationLink(
                id="l2",
                source_entity_id="e-sub-target",
                target_entity_id="e-buyer-target",
                relation_type="DISPOSED_TO",
                status="deprecated",
                condition="已完成出售",
            )
        ],
        rules=[
            OntologyRule(
                id="r2",
                document_id="doc-2026",
                name="新规则",
                rule_type="prohibition",
                condition="逆周期緩衝不足",
                action="不得派發超額股息",
                modality="FORBIDDEN",
            )
        ],
        constraints=[
            OntologyConstraint(
                id="c2",
                document_id="doc-2026",
                name="CET1 下限",
                constraint_type="threshold",
                target_entity="香港上海滙豐銀行有限公司",
                target_property="CET1比率",
                operator=">=",
                value="9.88%",
                severity="hard",
            )
        ],
    )

    report = OntologyDiffEngine().diff(
        base_doc_id="doc-2025",
        base_title="HSBC HK 2025",
        base_result=base_res,
        target_doc_id="doc-2026",
        target_title="HSBC HK 2026",
        target_result=target_res,
    )

    assert report.summary["properties_changed"] == 8
    assert report.summary["links_status_changed"] == 1
    assert report.summary["rules_added"] == 1
    assert report.summary["rules_removed"] == 1
    assert report.summary["constraints_modified"] == 1

    # Verify CET1 downward alert, cost-efficiency adverse alert, Document KPI LCR/CET1 alignment,
    # and NO false alert for ECL drop (0.39% -> 0.33%).
    delta_by_key = {(d.entity_name, d.property_key): d for d in report.property_deltas}
    cet1_delta = delta_by_key[("香港上海滙豐銀行有限公司", "普通股權一級比率")]
    assert cet1_delta.numeric_delta == -2.1
    assert cet1_delta.delta_display == "-2.10%"
    assert cet1_delta.alert

    ecl_delta = delta_by_key[("香港上海滙豐銀行有限公司", "預期信貸損失比率")]
    assert ecl_delta.numeric_delta == -0.06
    assert ecl_delta.alert == ""

    cost_delta = delta_by_key[("香港上海滙豐銀行有限公司", "成本效益比率")]
    assert cost_delta.alert

    # Document-level KPIs aligned without sub-metric collision
    assert ("文档关键指标", "CET1比率") in delta_by_key
    assert ("文档关键指标", "認可機構特定的總CET1緩衝要求") in delta_by_key
    doc_lcr = delta_by_key[("文档关键指标", "LCR")]
    assert doc_lcr.numeric_delta == -26.2
    assert doc_lcr.alert

    # Link transition alert
    assert any(a["category"] == "link_transition" for a in report.trend_alerts)
    assert report.link_changes[0].base_status == "conditional"
    assert report.link_changes[0].target_status == "deprecated"

    # Constraint threshold change
    assert report.constraint_changes[0].base_value == "9.50%"
    assert report.constraint_changes[0].target_value == "9.88%"

    # Markdown formatting
    md = format_diff_markdown(report)
    assert "跨期本体 Diff 对比报告：HSBC HK 2025 → HSBC HK 2026" in md
    assert "conditional" in md and "deprecated" in md
    assert "-2.10%" in md


def test_cli_and_api_diff_plus_web_ui_dissection_assets(tmp_path: Path) -> None:
    doc_2025 = tmp_path / "hsbc_2025.md"
    doc_2025.write_text(
        "# 香港上海滙豐銀行有限公司 2025年中期業績\n\n"
        "- 除稅前利潤：711.88億港元\n"
        "- 普通股權一級比率：17.9%\n"
        "- 總資本比率：22.7%\n"
        "普通股權一級資本比率須至少維持於9.50%。\n",
        encoding="utf-8",
    )
    doc_2026 = tmp_path / "hsbc_2026.md"
    doc_2026.write_text(
        "# 香港上海滙豐銀行有限公司 2026年中期業績\n\n"
        "- 除稅前利潤：993.53億港元\n"
        "- 普通股權一級比率：17.0%\n"
        "- 總資本比率：22.0%\n"
        "普通股權一級資本比率須至少維持於9.88%。\n",
        encoding="utf-8",
    )

    data_dir = tmp_path / "data"
    export_md = tmp_path / "diff_report.md"
    runner = CliRunner()
    res = runner.invoke(
        cli_app,
        [
            "diff",
            str(doc_2025),
            str(doc_2026),
            "--data-dir",
            str(data_dir),
            "--no-wiki",
            "--json",
            "--export",
            str(export_md),
        ],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["summary"]["properties_changed"] >= 2
    assert payload["summary"]["trend_alerts"] >= 1
    assert export_md.exists()
    assert "跨期本体 Diff 对比报告" in export_md.read_text(encoding="utf-8")

    # Verify REST API GET /api/v1/ontology/diff and Web UI static endpoints
    app = create_app(Settings(data_dir=data_dir, wiki_dir=tmp_path / "wiki", enable_wiki=False))
    with TestClient(app) as client:
        docs_resp = client.get("/api/v1/documents")
        assert docs_resp.status_code == 200
        docs = docs_resp.json()
        assert len(docs) == 2
        base_id = payload["base_document_id"]
        target_id = payload["target_document_id"]

        api_diff = client.get(
            "/api/v1/ontology/diff",
            params={"base_doc_id": base_id, "target_doc_id": target_id},
        )
        assert api_diff.status_code == 200
        api_data = api_diff.json()
        assert api_data["base_document_id"] == base_id
        assert api_data["target_document_id"] == target_id
        assert api_data["summary"]["properties_changed"] >= 2

        missing = client.get(
            "/api/v1/ontology/diff",
            params={"base_doc_id": "missing-1", "target_doc_id": target_id},
        )
        assert missing.status_code == 404

        # Web UI assets contain Vue 3 Fluent 2 dissection drawer, scorecard, DataList, and diff
        home = client.get("/")
        assert home.status_code == 200
        assert 'id="app"' in home.text
        assert "/static/app.js" not in home.text
        assert "/static/styles.css" not in home.text

        ref_urls = sorted(set(re.findall(r"/static/assets/[^\"'\s>]+", home.text)))
        assert ref_urls, "入口 HTML 未包含哈希静态资产引用"
        for ref_url in ref_urls:
            ref_resp = client.get(ref_url)
            assert ref_resp.status_code == 200, ref_url
            assert ref_resp.content, ref_url

        assets_dir = Path(__file__).resolve().parent.parent / "src" / "doc_tor" / "web" / "assets"
        assert assets_dir.is_dir(), "缺少拆包静态资产目录 src/doc_tor/web/assets"
        js_chunks: list[str] = []
        for js_file in sorted(assets_dir.glob("*.js")):
            resp = client.get(f"/static/assets/{js_file.name}")
            assert resp.status_code == 200, js_file.name
            js_chunks.append(resp.text)
        css_chunks: list[str] = []
        for css_file in sorted(assets_dir.glob("*.css")):
            resp = client.get(f"/static/assets/{css_file.name}")
            assert resp.status_code == 200, css_file.name
            css_chunks.append(resp.text)

        combined_js = "\n".join(js_chunks)
        assert "dissect-dialog" in combined_js
        assert "/api/v1/ontology/diff" in combined_js
        assert "/api/v1/ontology/evaluate" in combined_js
        assert "合规打分卡" in combined_js
        assert "跨期对比" in combined_js

        combined_css = "\n".join(css_chunks)
        assert ".f-drawer" in combined_css
        assert ".f-datalist" in combined_css
        assert ".f-toast-host" in combined_css
