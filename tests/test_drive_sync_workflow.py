"""End-to-end tests for DriveSyncService, /api/v1/drive/* REST routes, 16-Tool MCP & CLI."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from doc_tor.api.app import create_app
from doc_tor.cli.main import app as cli_app
from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase


def _make_kb(tmp_path: Path) -> KnowledgeBase:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
        drive_auto_poll_enabled=False,
    )
    kb = KnowledgeBase(settings)
    kb.initialize()
    return kb


def test_drive_discovery_auto_process_update_ignore_and_retract(tmp_path: Path) -> None:
    drive_dir = tmp_path / "gdrive_inbox"
    (drive_dir / "finance").mkdir(parents=True)
    (drive_dir / "arch").mkdir(parents=True)

    (drive_dir / "finance" / "hsbc_q2_2026.md").write_text(
        "# 香港上海滙豐銀行有限公司 2026年中期財務報告\n\n"
        "- CET1比率：16.5%\n"
        "香港上海滙豐銀行有限公司 必須遵守 銀行業條例。\n",
        encoding="utf-8",
    )
    (drive_dir / "arch" / "payment_sla.md").write_text(
        "# PaymentGateway 微服务治理与 SLA 规范\n\n"
        "- 支付延迟：120ms\n"
        "PaymentGateway 的支付延迟不得超过 200ms。\n"
        "严禁 PaymentGateway 直接访问 CoreLedgerDB。\n",
        encoding="utf-8",
    )
    (drive_dir / "scratch_notes.txt").write_text("temporary meeting scratchpad", encoding="utf-8")

    kb = _make_kb(tmp_path)
    try:
        conn = kb.drive.test_connection(folder_ref=str(drive_dir))
        assert conn["ok"] is True
        assert conn["sample_file_count"] == 3

        watch = kb.drive.create_watch(
            name="企业云盘收件箱",
            folder_ref=str(drive_dir),
            default_tags=["inbox"],
        )

        scan1 = kb.drive.scan(watch_id=watch.id)
        assert scan1["pending_new"] == 3
        assert scan1["pending_updated"] == 0

        # Ignore scratch_notes.txt before batch auto-processing
        items = kb.drive.list_items(watch_id=watch.id, status="pending_new")
        assert len(items) == 3
        scratch_item = next(i for i in items if i.name == "scratch_notes.txt")
        ignored = kb.drive.set_item_ignored(scratch_item.id, True)
        assert ignored is not None and ignored.sync_status == "ignored"

        # Batch auto-process remaining 2 pending_new items
        job1 = kb.drive.start_processing(watch_id=watch.id, wait=True)
        assert job1.status == "completed"
        assert job1.total_items == 2
        assert job1.completed_items == 2
        assert job1.ontology_revision_after > job1.ontology_revision_before

        processed = kb.drive.list_items(watch_id=watch.id, status="processed")
        assert len(processed) == 2
        sla_item = next(i for i in processed if i.name == "payment_sla.md")
        assert sla_item.document_id is not None
        assert "arch" in (kb.db.get_document(sla_item.document_id).metadata.get("tags") or [])
        assert sla_item.extracted_summary["entities"] >= 2

        # Modify payment_sla.md in Drive folder & delete hsbc_q2_2026.md remotely
        (drive_dir / "arch" / "payment_sla.md").write_text(
            "# PaymentGateway 微服务治理与 SLA 规范\n\n"
            "- 支付延迟：95ms\n"
            "PaymentGateway 的支付延迟不得超过 200ms。\n",
            encoding="utf-8",
        )
        (drive_dir / "finance" / "hsbc_q2_2026.md").unlink()

        scan2 = kb.drive.scan(watch_id=watch.id)
        assert scan2["pending_updated"] == 1
        assert scan2["missing_remote"] == 1

        # Re-process updated file -> updates existing document_id in-place & updates fact to 95ms!
        job2 = kb.drive.start_processing(watch_id=watch.id, wait=True)
        assert job2.completed_items == 1
        sla_after = kb.db.get_drive_sync_item(sla_item.id)
        assert sla_after is not None
        assert sla_after.document_id == sla_item.document_id
        assert sla_after.extracted_summary["updated"] is True
        pg = kb.ontology.find_entity_by_name("PaymentGateway")
        assert pg is not None
        assert pg.properties.get("支付延迟") == "95ms"

        # Retract remotely deleted HSBC document -> deletes KB document & orphan entities
        missing_items = kb.drive.list_items(watch_id=watch.id, status="missing_remote")
        assert len(missing_items) == 1
        retracted = kb.drive.retract_item(missing_items[0].id)
        assert retracted["deleted_item"] is True
        assert kb.db.get_document(retracted["retracted_document_id"]) is None

        # Deleting a KB document directly resets its Drive item back to pending_new
        kb.delete_document(sla_after.document_id)
        sla_reset = kb.db.get_drive_sync_item(sla_item.id)
        assert sla_reset is not None
        assert sla_reset.sync_status == "pending_new"
        assert sla_reset.document_id is None
    finally:
        kb.close()


def test_drive_scheduled_background_watcher(tmp_path: Path) -> None:
    drive_dir = tmp_path / "scheduled_drive"
    drive_dir.mkdir()
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
        drive_auto_poll_enabled=True,
    )
    kb = KnowledgeBase(settings)
    kb.initialize()
    try:
        watch = kb.drive.create_watch(
            name="自动巡检目录",
            folder_ref=str(drive_dir),
            auto_process_mode="scheduled_background",
            poll_interval_seconds=10,
            compile_wiki=False,
        )
        (drive_dir / "auto_doc.md").write_text(
            "# OrderEngine 服务规范\n\n- 可用性：99.99%\n", encoding="utf-8"
        )
        kb.drive.start_background_scheduler(tick_seconds=0.2)
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            done = kb.drive.list_items(watch_id=watch.id, status="processed")
            if len(done) == 1:
                break
            time.sleep(0.2)
        assert len(kb.drive.list_items(watch_id=watch.id, status="processed")) == 1
    finally:
        kb.close()


def test_drive_rest_api_mcp_16_tools_and_cli(tmp_path: Path) -> None:
    drive_dir = tmp_path / "api_drive"
    drive_dir.mkdir()
    (drive_dir / "euv_yield.md").write_text(
        "# EUV 晶圆光刻良率规范\n\n- 晶圆良率：94.5%\nTwinscanNXE 必须保持套刻误差低于 1.5nm。\n",
        encoding="utf-8",
    )

    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        llm_provider="local",
        embedding_provider="local",
        drive_auto_poll_enabled=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # 1. REST watch setup, test-connection, upload, scan & process
        tc = client.post(
            "/api/v1/drive/test-connection",
            json={"folder_ref": str(drive_dir), "provider": "auto"},
        )
        assert tc.status_code == 200 and tc.json()["ok"] is True

        w_res = client.post(
            "/api/v1/drive/watches",
            json={"name": "研发云盘", "folder_ref": str(drive_dir)},
        )
        assert w_res.status_code == 200
        watch_id = w_res.json()["id"]

        up_res = client.post(
            f"/api/v1/drive/watches/{watch_id}/upload",
            files={
                "file": (
                    "wafer_metrology.md",
                    b"# Wafer Metrology\n\n- CD Uniformity: 0.8nm\n",
                )
            },
            data={"rel_subdir": "metrology"},
        )
        assert up_res.status_code == 200
        assert up_res.json()["rel_path"] == "metrology/wafer_metrology.md"

        # 2. MCP tools/list -> 21 tools, resources/list -> 6 resources including drive://inbox
        mcp_tools = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        ).json()["result"]["tools"]
        tool_names = {t["name"] for t in mcp_tools}
        assert len(mcp_tools) == 21
        assert {
            "drive_list_watches",
            "drive_scan_pending",
            "drive_process_pending",
            "drive_sync_linkml",
            "import_linkml_package",
        } <= tool_names

        mcp_scan = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "drive_scan_pending", "arguments": {"watch_id": watch_id}},
            },
        ).json()["result"]["structuredContent"]
        assert mcp_scan["scan"]["pending_new"] == 2
        assert mcp_scan["total_items"] == 2

        mcp_inbox = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "resources/read",
                "params": {"uri": "drive://inbox"},
            },
        ).json()["result"]["contents"][0]
        inbox_data = json.loads(mcp_inbox["text"])
        assert inbox_data["status"]["counts"]["pending_new"] == 2

        mcp_proc = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "drive_process_pending",
                    "arguments": {"watch_id": watch_id, "wait": True},
                },
            },
        ).json()["result"]["structuredContent"]
        assert mcp_proc["status"] == "completed"
        assert mcp_proc["completed_items"] == 2

    # 3. CLI verification
    runner = CliRunner()
    res_status = runner.invoke(
        cli_app,
        ["drive", "status", "--data-dir", str(tmp_path / "data"), "--json"],
    )
    assert res_status.exit_code == 0
    assert json.loads(res_status.stdout)["counts"]["processed"] == 2
