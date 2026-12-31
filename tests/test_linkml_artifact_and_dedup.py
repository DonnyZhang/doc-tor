"""LinkML 产物识别、子目录匹配、重复处理防护与 v10 迁移回归测试。"""

from __future__ import annotations

import sqlite3
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.cli.main import sync_directory_once
from doc_tor.config import Settings
from doc_tor.drive.protocol import (
    LINKML_ARTIFACT_REJECT_MESSAGE,
    MANIFEST_FILENAME,
    classify_yaml_artifact,
    extract_linkml_artifact_stem,
    extract_source_stem_for_linkml,
)
from doc_tor.ingestion.converter import ConverterRegistry
from doc_tor.llm.base import LLMProvider
from doc_tor.models.drive import DriveItemStatus
from doc_tor.ontology import LinkMLImporter
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.database import SCHEMA_VERSION, Database
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.storage.gdrive import FOLDER_MIME
from doc_tor.storage.graph import OntologyGraphStore

_SAMPLE_SCHEMA_YAML = """
id: https://doc-tor.local/schemas/test_artifact_doc
name: test_artifact_doc
title: 支付网关本体规范
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
default_prefix: doc_tor
default_range: string
imports:
  - linkml:types
annotations:
  doc_tor_document_id: "{doc_id}"
  doc_tor_domains:
    - api_name: payment_governance
      display_name: 支付治理
      description: 支付服务 SLA 与合规约束
      keywords:
        - PaymentGateway
        - SLA
      confidence: 0.92
slots:
  id:
    identifier: true
    range: string
    required: true
  name:
    range: string
    required: true
classes:
  Service:
    slots:
      - id
      - name
""".strip()

_SAMPLE_DATA_YAML = """
schema_id: https://doc-tor.local/schemas/test_artifact_doc
document_id: "{doc_id}"
domains:
  - api_name: payment_governance
    display_name: 支付治理
    description: 支付服务 SLA 与合规约束
    keywords:
      - PaymentGateway
    confidence: 0.92
entities:
  - id: svc_payment
    name: PaymentGateway
    type: Service
    summary: 核心支付网关服务
    properties:
      latency_ms: 120
stateful_links: []
rules: []
constraints: []
""".strip()

_SAMPLE_BUNDLE_YAML = """
id: https://doc-tor.local/schemas/bundle_example
name: bundle_example
prefixes:
  linkml: https://w3id.org/linkml/
  doc_tor: https://doc-tor.local/ontology/
classes:
  Service:
    description: 业务服务
document_id: doc-bundle-1
entities:
  - id: e1
    name: OrderService
    type: Service
""".strip()


class _SpyFailLLM(LLMProvider):
    """记录调用并在意外调用时立即失败的测试桩。"""

    model = "spy-llm"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def generate(self, prompt: str, system: str | None = None) -> str:
        self.calls.append(prompt)
        raise AssertionError("预期不应触发 LLM 调用，但实际发生了调用。")


def _make_kb(tmp_path: Path, name: str = "kb") -> KnowledgeBase:
    settings = Settings(
        data_dir=tmp_path / name / "data",
        wiki_dir=tmp_path / name / "wiki",
        llm_provider="local",
        embedding_provider="local",
        enable_wiki=False,
        drive_auto_poll_enabled=False,
    )
    kb = KnowledgeBase(settings)
    kb.initialize()
    return kb


def _make_client_app(tmp_path: Path) -> Any:
    return create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )


def _schema_and_data(doc_id: str) -> tuple[str, str]:
    return (
        _SAMPLE_SCHEMA_YAML.format(doc_id=doc_id),
        _SAMPLE_DATA_YAML.format(doc_id=doc_id),
    )


# ---------------------------------------------------------------------------
# 需求一：LinkML YAML 格式识别与全链路硬拦截
# ---------------------------------------------------------------------------


def test_classify_yaml_artifact_suffixes_sniffing_and_plain_yaml() -> None:
    # 复合后缀识别（含 .yaml 与 .yml）
    assert classify_yaml_artifact("a.schema.linkml.yaml") == "linkml_schema"
    assert classify_yaml_artifact("A.SCHEMA.LINKML.YML") == "linkml_schema"
    assert classify_yaml_artifact("a.linkml.yaml") == "linkml_schema"
    assert classify_yaml_artifact("a.linkml.yml") == "linkml_schema"
    assert classify_yaml_artifact("a.data.yaml") == "linkml_data"
    assert classify_yaml_artifact("a.data.yml") == "linkml_data"

    # 普通文件名 + 内容嗅探
    schema_bytes = _SAMPLE_SCHEMA_YAML.format(doc_id="d1").encode("utf-8")
    data_bytes = _SAMPLE_DATA_YAML.format(doc_id="d1").encode("utf-8")
    bundle_bytes = _SAMPLE_BUNDLE_YAML.encode("utf-8")
    assert classify_yaml_artifact("custom_model.yaml", schema_bytes) == "linkml_schema"
    assert classify_yaml_artifact("extracted_facts.yml", data_bytes) == "linkml_data"
    assert classify_yaml_artifact("combined.yaml", bundle_bytes) == "linkml_bundle"
    # 复合后缀文件实际包含复合内容时也应识别为 linkml_bundle
    assert classify_yaml_artifact("combined.linkml.yaml", bundle_bytes) == "linkml_bundle"

    # 普通 YAML 不应误判为 LinkML
    plain_compose = b"services:\n  api:\n    image: python:3.12\n    ports:\n      - '8000:8000'\n"
    plain_app = b"name: demo-service\nport: 8080\ndebug: false\n"
    plain_entities = b"entities:\n  - alpha\n  - beta\n"
    assert classify_yaml_artifact("docker-compose.yaml", plain_compose) == "plain_yaml"
    assert classify_yaml_artifact("config.yml", plain_app) == "plain_yaml"
    assert classify_yaml_artifact("notes.yaml", plain_entities) == "plain_yaml"
    assert classify_yaml_artifact("plain.yaml") == "plain_yaml"

    # 非 YAML 后缀
    assert classify_yaml_artifact("report.pdf", b"%PDF-1.4") == "not_yaml"


def test_upload_endpoints_reject_linkml_yaml_with_400(tmp_path: Path) -> None:
    watch_dir = tmp_path / "watch_upload"
    watch_dir.mkdir()
    app = _make_client_app(tmp_path)
    schema_bytes = _SAMPLE_SCHEMA_YAML.format(doc_id="d-up").encode("utf-8")
    data_bytes = _SAMPLE_DATA_YAML.format(doc_id="d-up").encode("utf-8")
    bundle_bytes = _SAMPLE_BUNDLE_YAML.encode("utf-8")

    with TestClient(app) as client:
        watch_resp = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "上传拦截测试目录",
                "folder_ref": str(watch_dir),
                "provider": "local_mirror",
            },
        )
        assert watch_resp.status_code == 200
        watch_id = watch_resp.json()["id"]

        cases = [
            ("spec.schema.linkml.yaml", schema_bytes, "linkml_schema"),
            ("spec.linkml.yml", schema_bytes, "linkml_schema"),
            ("spec.data.yml", data_bytes, "linkml_data"),
            ("ordinary_name.yaml", bundle_bytes, "linkml_bundle"),
            ("ordinary_schema.yml", schema_bytes, "linkml_schema"),
        ]
        for filename, payload, expected_kind in cases:
            r_doc = client.post(
                "/api/v1/documents/upload",
                files={"file": (filename, payload, "application/yaml")},
                data={"compile_wiki": "false"},
            )
            assert r_doc.status_code == 400, f"documents/upload 未拦截 {filename}: {r_doc.text}"
            detail = r_doc.json()["detail"]
            assert detail["code"] == "linkml_artifact_not_ingestible"
            assert detail["artifact_kind"] == expected_kind
            assert detail["message"] == LINKML_ARTIFACT_REJECT_MESSAGE

            r_watch = client.post(
                f"/api/v1/drive/watches/{watch_id}/upload",
                files={"file": (filename, payload, "application/yaml")},
            )
            assert r_watch.status_code == 400, f"watches/upload 未拦截 {filename}: {r_watch.text}"
            w_detail = r_watch.json()["detail"]
            assert w_detail["code"] == "linkml_artifact_not_ingestible"
            assert w_detail["artifact_kind"] == expected_kind


def test_drive_scan_marks_linkml_artifacts_excludes_from_pending_and_blocks_processing(
    tmp_path: Path,
) -> None:
    drive_dir = tmp_path / "artifact_drive"
    drive_dir.mkdir()
    schema_yaml, data_yaml = _schema_and_data("d-scan-1")
    (drive_dir / "source_doc.md").write_text(
        "# 原始文档\n\nPaymentGateway 服务说明。\n",
        encoding="utf-8",
    )
    (drive_dir / "other.schema.linkml.yml").write_text(schema_yaml, encoding="utf-8")
    (drive_dir / "other.data.yaml").write_text(data_yaml, encoding="utf-8")
    (drive_dir / "sniffed_bundle.yaml").write_text(_SAMPLE_BUNDLE_YAML, encoding="utf-8")
    (drive_dir / "app_config.yml").write_text("name: web\nport: 8080\n", encoding="utf-8")

    kb = _make_kb(tmp_path)
    try:
        watch = kb.drive.create_watch(
            name="产物分类目录",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )
        kb.drive.scan(watch_id=watch.id)
        status = kb.drive.get_status(watch_id=watch.id)
        counts = status["counts"]
        # 仅 source_doc.md 与普通 app_config.yml 计入待处理；3 个 LinkML 产物绝不计入 pending_total
        assert counts["pending_total"] == 2
        assert counts["pending_new"] == 2
        assert counts["linkml_artifacts"] == 3

        # 默认 list_items() 不混入 LinkML 产物
        default_items = kb.drive.list_items(watch_id=watch.id)
        default_names = {it.name for it in default_items}
        assert default_names == {"source_doc.md", "app_config.yml"}
        assert all(it.file_role == "source" for it in default_items)

        # 指定 status="linkml_artifact" 时返回产物并包含准确的 artifact_kind
        artifacts = kb.drive.list_items(watch_id=watch.id, status="linkml_artifact")
        by_name = {it.name: it for it in artifacts}
        assert set(by_name.keys()) == {
            "other.schema.linkml.yml",
            "other.data.yaml",
            "sniffed_bundle.yaml",
        }
        art_item = by_name["other.schema.linkml.yml"]
        assert art_item.file_role == "linkml_artifact"
        assert art_item.sync_status == DriveItemStatus.LINKML_ARTIFACT.value
        assert art_item.linkml_artifact_kind == "linkml_schema"
        assert by_name["other.data.yaml"].linkml_artifact_kind == "linkml_data"
        assert by_name["sniffed_bundle.yaml"].linkml_artifact_kind == "linkml_bundle"

        # 显式传入产物 item_ids 调用 start_processing 必须硬拦截（零处理、状态不变）
        artifact_ids = [it.id for it in artifacts]
        blocked_job = kb.drive.start_processing(
            watch_id=watch.id,
            item_ids=artifact_ids,
            wait=True,
        )
        assert blocked_job.total_items == 0
        assert blocked_job.completed_items == 0
        after_artifacts = kb.drive.list_items(watch_id=watch.id, status="linkml_artifact")
        assert all(
            it.sync_status == DriveItemStatus.LINKML_ARTIFACT.value
            for it in after_artifacts
        )
    finally:
        kb.close()


def test_converter_and_cli_sync_skip_linkml_artifacts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    registry = ConverterRegistry()
    schema_bytes = _SAMPLE_SCHEMA_YAML.format(doc_id="conv-1").encode("utf-8")
    with pytest.raises(ValueError, match="LinkML YAML"):
        registry.convert_bytes(schema_bytes, "model.yaml")

    root = tmp_path / "cli_sync_root"
    (root / "LinkML").mkdir(parents=True)
    (root / "valid.md").write_text("# 正常文档\n\n业务规则说明。\n", encoding="utf-8")
    (root / "root_model.yaml").write_bytes(schema_bytes)
    (root / "LinkML" / "valid.yaml").write_bytes(schema_bytes)

    kb = _make_kb(tmp_path, name="cli_kb")
    try:
        state, summary = sync_directory_once(kb, root, {}, recursive=True, compile_wiki=False)
        captured = capsys.readouterr().out
        assert "LinkML" in captured
        assert len(summary["added"]) == 1
        assert summary["added"][0].endswith("valid.md")
        assert len(state) == 1
        docs = kb.db.list_documents()
        assert len(docs) == 1
        assert docs[0].title == "正常文档"
    finally:
        kb.close()


# ---------------------------------------------------------------------------
# 需求二：同目录 LinkML/<stem>.yaml 与 .yml 子目录检测及状态流转
# ---------------------------------------------------------------------------


def test_linkml_subdir_matching_cases_chinese_dots_priority_and_ambiguity(tmp_path: Path) -> None:
    drive_dir = tmp_path / "subdir_match"
    (drive_dir / "LinkML").mkdir(parents=True)
    (drive_dir / "reports" / "linkml").mkdir(parents=True)  # 小写目录名验证大小写不敏感

    schema_yaml, data_yaml = _schema_and_data("sub-doc-1")

    # 1. 根目录匹配 .yaml
    (drive_dir / "alpha.md").write_text("# Alpha 文档\n", encoding="utf-8")
    (drive_dir / "LinkML" / "alpha.yaml").write_text(schema_yaml, encoding="utf-8")

    # 2. 子目录 reports/linkml 匹配 .yml
    (drive_dir / "reports" / "quarterly.md").write_text("# 季度报告\n", encoding="utf-8")
    (drive_dir / "reports" / "linkml" / "quarterly.yml").write_text(data_yaml, encoding="utf-8")

    # 3. 中文、空格、多点文件名（使用 NFC 形式）
    cjk_name = unicodedata.normalize("NFC", "2026.01.季度 报告.md")
    cjk_yaml = unicodedata.normalize("NFC", "2026.01.季度 报告.yaml")
    assert extract_source_stem_for_linkml(cjk_name) == "2026.01.季度 报告"
    assert extract_linkml_artifact_stem(cjk_yaml) == "2026.01.季度 报告"
    (drive_dir / cjk_name).write_text("# 中文多点报告\n", encoding="utf-8")
    (drive_dir / "LinkML" / cjk_yaml).write_text(schema_yaml, encoding="utf-8")

    # 4. 完整文件名优先匹配：exact_doc.md -> LinkML/exact_doc.md.yaml
    (drive_dir / "exact_doc.md").write_text("# 精确匹配文档\n", encoding="utf-8")
    (drive_dir / "exact_doc.txt").write_text("同名不同后缀\n", encoding="utf-8")
    (drive_dir / "LinkML" / "exact_doc.md.yaml").write_text(schema_yaml, encoding="utf-8")

    # 5. 多源同 stem 且无完整文件名匹配 -> 歧义提示，不静默误配对
    (drive_dir / "ambig.md").write_text("# 歧义文档 A\n", encoding="utf-8")
    (drive_dir / "ambig.txt").write_text("歧义文档 B\n", encoding="utf-8")
    (drive_dir / "LinkML" / "ambig.yaml").write_text(schema_yaml, encoding="utf-8")

    # 6. 纯待处理原文件（无产物）
    (drive_dir / "fresh_pending.md").write_text("# 待处理文档\n", encoding="utf-8")

    kb = _make_kb(tmp_path)
    try:
        watch = kb.drive.create_watch(
            name="子目录匹配目录",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )
        kb.drive.scan(watch_id=watch.id)
        items = {it.rel_path: it for it in kb.drive.list_items(watch_id=watch.id)}

        # 已检测到产物的原文件自动标记 linkml_completed
        for rel, expected_file in (
            ("alpha.md", "LinkML/alpha.yaml"),
            ("reports/quarterly.md", "reports/linkml/quarterly.yml"),
            (cjk_name, f"LinkML/{cjk_yaml}"),
            ("exact_doc.md", "LinkML/exact_doc.md.yaml"),
        ):
            it = items[rel]
            assert it.sync_status == DriveItemStatus.LINKML_COMPLETED.value, f"{rel} 状态异常"
            assert it.linkml_artifact_detected is True
            assert it.linkml_completion_source == "linkml_subdir"
            assert expected_file in it.linkml_artifact_files
            assert it.linkml_artifact_remote_ids

        # exact_doc.txt 未被 exact_doc.md.yaml 误匹配
        assert items["exact_doc.txt"].sync_status == DriveItemStatus.PENDING_NEW.value
        assert items["exact_doc.txt"].linkml_artifact_detected is False

        # 多源歧义记录中文提示且不误判为 linkml_completed
        for rel in ("ambig.md", "ambig.txt"):
            amb = items[rel]
            assert amb.sync_status == DriveItemStatus.PENDING_NEW.value
            assert amb.linkml_artifact_detected is False
            assert "歧义" in amb.last_error or "多个" in amb.last_error

        # pending_total 严格排除 linkml_completed 与 linkml_artifact
        counts = kb.drive.get_status(watch_id=watch.id)["counts"]
        assert counts["linkml_completed"] == 4
        assert counts["pending_total"] == 4  # exact_doc.txt, ambig.md, ambig.txt, fresh_pending.md
        assert counts["linkml_artifacts"] == 5

        # start_processing 硬拦截 linkml_completed（零处理、状态保持 linkml_completed）
        completed_ids = [
            items["alpha.md"].id,
            items["reports/quarterly.md"].id,
        ]
        blocked_job = kb.drive.start_processing(
            watch_id=watch.id,
            item_ids=completed_ids,
            wait=True,
        )
        assert blocked_job.total_items == 0
        assert blocked_job.completed_items == 0
        after_items = {it.rel_path: it for it in kb.drive.list_items(watch_id=watch.id)}
        assert after_items["alpha.md"].sync_status == DriveItemStatus.LINKML_COMPLETED.value
        assert (
            after_items["reports/quarterly.md"].sync_status
            == DriveItemStatus.LINKML_COMPLETED.value
        )
    finally:
        kb.close()


def test_processed_item_does_not_regress_and_import_backfills_processed(tmp_path: Path) -> None:
    drive_dir = tmp_path / "backfill_drive"
    drive_dir.mkdir()
    (drive_dir / "already_done.md").write_text(
        "# 已处理文档\n\nServiceX 运行正常。\n",
        encoding="utf-8",
    )
    (drive_dir / "waiting_import.md").write_text(
        "# 待导入文档\n\nPaymentGateway 说明。\n",
        encoding="utf-8",
    )

    kb = _make_kb(tmp_path)
    try:
        watch = kb.drive.create_watch(
            name="状态回填目录",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )
        kb.drive.scan(watch_id=watch.id)
        first_items = {it.name: it for it in kb.drive.list_items(watch_id=watch.id)}
        job = kb.drive.start_processing(
            watch_id=watch.id,
            item_ids=[first_items["already_done.md"].id],
            wait=True,
        )
        assert job.completed_items == 1

        # 随后外部助手为两个文件均生成了 LinkML/ 产物
        (drive_dir / "LinkML").mkdir()
        schema_a, _ = _schema_and_data("doc-already")
        schema_w, data_w = _schema_and_data("doc-waiting")
        (drive_dir / "LinkML" / "already_done.yaml").write_text(schema_a, encoding="utf-8")
        (drive_dir / "LinkML" / "waiting_import.yaml").write_text(schema_w, encoding="utf-8")

        kb.drive.scan(watch_id=watch.id)
        after_scan = {it.name: it for it in kb.drive.list_items(watch_id=watch.id)}

        # 已 processed 且源 checksum 未变 -> 严禁回退为 linkml_completed，仅补充产物信息
        assert after_scan["already_done.md"].sync_status == DriveItemStatus.PROCESSED.value
        assert after_scan["already_done.md"].linkml_artifact_detected is True
        assert "LinkML/already_done.yaml" in after_scan["already_done.md"].linkml_artifact_files

        # 原待处理文件自动切为 linkml_completed
        assert after_scan["waiting_import.md"].sync_status == DriveItemStatus.LINKML_COMPLETED.value

        # 导入 LinkML 后回填原文件为 processed
        imp = kb.import_linkml_package(
            schema_yaml=schema_w,
            data_yaml=data_w,
            document_id="doc-waiting",
            document_title="待导入文档",
            source_markdown="# 待导入文档\n\nPaymentGateway 说明。\n",
            compile_wiki=False,
        )
        updated_count = kb.drive.mark_linkml_imported_item(
            document_id=imp["document_id"],
            source_file="waiting_import.md",
            artifact_files=["LinkML/waiting_import.yaml"],
            completion_source="linkml_subdir",
            import_result=imp,
        )
        assert updated_count == 1
        updated = kb.db.get_drive_sync_item(after_scan["waiting_import.md"].id)
        assert updated is not None
        assert updated.sync_status == DriveItemStatus.PROCESSED.value
        assert updated.linkml_artifact_detected is True
        assert updated.document_id == "doc-waiting"
    finally:
        kb.close()


# ---------------------------------------------------------------------------
# 重复处理漏洞回归测试
# ---------------------------------------------------------------------------


def test_queue_for_agent_followed_by_scan_does_not_rediscover_or_call_llm(tmp_path: Path) -> None:
    mirror_dir = tmp_path / "agent_mirror"
    mirror_dir.mkdir()
    spy = _SpyFailLLM()
    app = _make_client_app(tmp_path)

    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm._default = spy  # noqa: SLF001

        watch = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "离线助手目录",
                "folder_ref": str(mirror_dir),
                "provider": "local_mirror",
            },
        ).json()
        watch_id = watch["id"]

        r_q = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "交接文档",
                "content": "# 交接文档\n\nOrderService 延迟 <= 100ms。\n",
                "compile_wiki": False,
                "queue_for_agent": True,
            },
        )
        assert r_q.status_code == 200, r_q.text
        doc_id = r_q.json()["document_id"]
        assert (mirror_dir / f"{doc_id}.md").is_file()
        assert (mirror_dir / MANIFEST_FILENAME).is_file()

        # 扫描目录并检查不得将 <doc_id>.md 再次发现为 pending_new
        scan_resp = client.post("/api/v1/drive/scan", json={"watch_id": watch_id})
        assert scan_resp.status_code == 200
        assert scan_resp.json()["pending_new"] == 0

        status = client.get("/api/v1/drive/status", params={"watch_id": watch_id}).json()
        assert status["counts"]["pending_total"] == 0

        # 尝试触发处理也不会调用 LLM
        proc_resp = client.post(
            "/api/v1/drive/process",
            json={"watch_id": watch_id, "wait": True},
        )
        assert proc_resp.status_code == 200
        assert proc_resp.json()["completed_items"] == 0
        assert spy.calls == []


def test_content_hash_dedup_short_circuits_pipeline(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    extract_calls = 0
    original_extract = kb.ontology.extract_and_store

    def _counting_extract(*args: Any, **kwargs: Any) -> Any:
        nonlocal extract_calls
        extract_calls += 1
        return original_extract(*args, **kwargs)

    kb.ontology.extract_and_store = _counting_extract  # type: ignore[method-assign]
    try:
        content = "# 唯一内容\n\nBillingService 依赖 LedgerDB。\n"
        first = kb.ingest_text(content=content, title="文档甲", compile_wiki=False)
        assert first["deduplicated"] is False
        assert extract_calls == 1

        second = kb.ingest_text(content=content, title="文档乙", compile_wiki=False)
        assert second["deduplicated"] is True
        assert second["document_id"] == first["document_id"]
        assert extract_calls == 1
        assert len(kb.db.list_documents()) == 1
    finally:
        kb.close()


def test_linkml_reimport_identical_skips_revision_bump_and_events(tmp_path: Path) -> None:
    db = Database(tmp_path / "reimport.db")
    db.initialize()
    store = OntologyGraphStore(db)
    importer = LinkMLImporter(store)
    schema_yaml, data_yaml = _schema_and_data("doc-idem-1")
    try:
        r1 = importer.import_package(schema_yaml=schema_yaml, data_yaml=data_yaml)
        events_after_1 = store.list_evolution_events(document_id="doc-idem-1")
        assert len(events_after_1) == 1

        r2 = importer.import_package(schema_yaml=schema_yaml, data_yaml=data_yaml)
        events_after_2 = store.list_evolution_events(document_id="doc-idem-1")
        assert r2.ontology_revision == r1.ontology_revision
        assert r2.event_ids == []
        assert len(events_after_2) == 1
    finally:
        db.close()


def test_upload_fallback_local_and_enqueue_pending_aborts_on_401(tmp_path: Path) -> None:
    app = _make_client_app(tmp_path)
    folder_id = "1EnqueueAbortFolder001"
    valid_token = "ya29.valid-for-first-only"
    upload_call_count = 0

    def _mock_handle(request: httpx.Request) -> httpx.Response:
        nonlocal upload_call_count
        parsed = urlparse(str(request.url))
        path = parsed.path
        qs = parse_qs(parsed.query)
        if request.headers.get("authorization") != f"Bearer {valid_token}":
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})
        if request.method == "POST" and "/upload/drive/v3/files" in path:
            upload_call_count += 1
            if upload_call_count >= 2:
                return httpx.Response(401, json={"error": {"message": "Token expired mid-batch"}})
            return httpx.Response(
                200,
                json={
                    "id": f"drv_file_{upload_call_count}",
                    "name": "doc.md",
                    "mimeType": "text/markdown",
                    "size": "12",
                    "md5Checksum": "md5-1",
                    "modifiedTime": "2026-12-30T10:00:00Z",
                    "headRevisionId": "rev-1",
                    "version": "1",
                    "webViewLink": f"https://drive.google.com/file/d/drv_file_{upload_call_count}/view",
                },
            )
        if request.method == "GET" and path.endswith("/drive/v3/files"):
            return httpx.Response(200, json={"files": []})
        if request.method == "GET" and path.endswith(f"/{folder_id}"):
            if (qs.get("alt") or [""])[0] == "media":
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={"id": folder_id, "name": "doc-tor-storage", "mimeType": FOLDER_MIME},
            )
        return httpx.Response(200, json={})

    with TestClient(app) as client:
        kb = app.state.kb
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=httpx.MockTransport(_mock_handle),
        )

        # 1. 无 Drive token 上传 + fallback_local_if_no_drive_token=true -> 本地暂存成功
        r1 = client.post(
            "/api/v1/documents/upload",
            files={"file": ("local_fb_1.md", b"# FB1\n\nContent one.\n", "text/markdown")},
            data={
                "compile_wiki": "false",
                "queue_for_agent": "true",
                "fallback_local_if_no_drive_token": "true",
            },
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()["document_id"]
        doc1 = client.get(f"/api/v1/documents/{d1}").json()
        assert doc1["metadata"]["pending_drive_queue"] is True

        r2 = client.post(
            "/api/v1/documents/upload",
            files={"file": ("local_fb_2.md", b"# FB2\n\nContent two.\n", "text/markdown")},
            data={
                "compile_wiki": "false",
                "queue_for_agent": "true",
                "fallback_local_if_no_drive_token": "true",
            },
        )
        assert r2.status_code == 200, r2.text

        # 2. enqueue-pending 中途遇到 401 必须立即中止并返回 401（不得吞掉继续失败循环）
        r_flush = client.post(
            "/api/v1/drive/enqueue-pending",
            headers={
                "X-DocTor-Drive-Token": valid_token,
                "X-DocTor-Drive-Folder-Id": folder_id,
                "X-DocTor-Drive-Folder-Name": "doc-tor-storage",
            },
            json={},
        )
        assert r_flush.status_code == 401, r_flush.text


def test_storage_sync_auto_process_none_follows_watch_policy(tmp_path: Path) -> None:
    folder_id = "1PolicySyncFolder001"
    token = "ya29.policy-sync-token"
    files_store: dict[str, dict[str, Any]] = {
        "f_pol_1": {
            "id": "f_pol_1",
            "name": "policy_doc.md",
            "mimeType": "text/markdown",
            "parents": [folder_id],
            "size": "32",
            "md5Checksum": "md5-pol-1",
            "modifiedTime": "2026-12-30T12:00:00Z",
            "headRevisionId": "rev-1",
            "version": "1",
            "webViewLink": "https://drive.google.com/file/d/f_pol_1/view",
            "trashed": False,
            "_bytes": b"# Policy Doc\n\nGateway uses TLS.\n",
        }
    }

    def _mock_handle(request: httpx.Request) -> httpx.Response:
        parsed = urlparse(str(request.url))
        path = parsed.path
        qs = parse_qs(parsed.query)
        if request.method == "GET" and path.endswith(f"/{folder_id}"):
            return httpx.Response(
                200,
                json={
                    "id": folder_id,
                    "name": "policy-root",
                    "mimeType": FOLDER_MIME,
                    "webViewLink": f"https://drive.google.com/drive/folders/{folder_id}",
                },
            )
        if request.method == "GET" and path.endswith("/drive/v3/files"):
            q = (qs.get("q") or [""])[0]
            if FOLDER_MIME in q:
                return httpx.Response(200, json={"files": []})
            rows = [
                {k: v for k, v in rec.items() if k != "_bytes"}
                for rec in files_store.values()
                if not rec.get("trashed")
            ]
            return httpx.Response(200, json={"files": rows})
        if request.method == "GET" and "/drive/v3/files/" in path:
            fid = path.rsplit("/", 1)[-1]
            rec = files_store.get(fid)
            if rec is None:
                return httpx.Response(404)
            if (qs.get("alt") or [""])[0] == "media":
                return httpx.Response(200, content=rec["_bytes"])
            return httpx.Response(200, json={k: v for k, v in rec.items() if k != "_bytes"})
        return httpx.Response(200, json={})

    app = _make_client_app(tmp_path)
    headers = {"X-DocTor-Drive-Token": token}
    with TestClient(app) as client:
        kb = app.state.kb
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=httpx.MockTransport(_mock_handle),
        )
        kb.drive._resolve_provider = lambda provider, st, folder_ref="", **_kw: (
            GoogleDriveRestProvider(
                access_token=token,
                transport=httpx.MockTransport(_mock_handle),
            )
        )

        # 建立 manual_confirm watch，不传 auto_process（即 auto_process=None）-> 不自动处理
        watch = kb.drive.create_watch(
            name="手动确认策略目录",
            folder_ref=folder_id,
            provider="drive_api",
            auto_process_mode="manual_confirm",
        )
        r_manual = client.post(
            "/api/v1/drive/storage/sync",
            headers=headers,
            json={"folder_id": folder_id, "wait": True},
        )
        assert r_manual.status_code == 200, r_manual.text
        assert r_manual.json()["pending_new"] == 1
        assert r_manual.json()["auto_job"] is None

        # 切换为 auto_on_scan 后再次不传 auto_process -> 自动触发处理
        kb.drive.update_watch(watch.id, auto_process_mode="auto_on_scan")
        r_auto = client.post(
            "/api/v1/drive/storage/sync",
            headers=headers,
            json={"folder_id": folder_id, "wait": True},
        )
        assert r_auto.status_code == 200, r_auto.text
        assert r_auto.json()["auto_job"] is not None
        assert r_auto.json()["auto_job"]["completed_items"] == 1


def test_v10_migration_deduplicates_legacy_watches_links_and_facts(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v9_dups.db"
    now = datetime.now(UTC).isoformat()

    # 先创建当前结构后降级到 v9 并移除唯一索引，再写入重复记录
    seed_db = Database(db_path)
    seed_db.initialize()
    seed_db.close()

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            DROP INDEX IF EXISTS idx_drive_watch_resolved_folder_id;
            DROP INDEX IF EXISTS idx_links_unique_triple;
            DROP INDEX IF EXISTS idx_entity_facts_unique_key;
            DROP INDEX IF EXISTS idx_drive_items_file_role;
            DROP INDEX IF EXISTS idx_documents_content_hash;
            PRAGMA user_version = 9;
            """
        )
        # 写入两个共享同一 resolved_folder_id 的 watch
        conn.execute(
            """
            INSERT INTO drive_watch_configs (
                id, name, folder_ref, resolved_folder_id, provider, enabled,
                last_synced_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'drive_api', 1, ?, ?, ?)
            """,
            ("w_keep", "主目录", "dup-folder-1", "dup-folder-1", now, now, now),
        )
        conn.execute(
            """
            INSERT INTO drive_watch_configs (
                id, name, folder_ref, resolved_folder_id, provider, enabled,
                last_synced_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'drive_api', 0, NULL, ?, ?)
            """,
            ("w_dup", "重复目录", "dup-folder-1", "dup-folder-1", now, now),
        )
        # 为重复 watch 绑定一条同步项，迁移后应保留到 w_keep
        conn.execute(
            """
            INSERT INTO drive_sync_items (
                id, watch_id, remote_file_id, name, rel_path, sync_status, discovered_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'pending_new', ?, ?)
            """,
            ("it_migrated", "w_dup", "rf_1", "doc.md", "doc.md", now, now),
        )
        # 写入实体与重复 entity_links / entity_property_facts
        for eid, ename in (("e1", "Alpha"), ("e2", "Beta")):
            conn.execute(
                """
                INSERT INTO entities (
                    id, name, normalized_name, canonical_key, entity_type, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'Service', ?, ?)
                """,
                (eid, ename, ename.lower(), ename.lower(), now, now),
            )
        conn.execute(
            """
            INSERT INTO entity_links (
                id, source_entity_id, relation_type, target_entity_id, weight, created_at
            ) VALUES (?, 'e1', 'USES', 'e2', 0.5, ?)
            """,
            ("l_low", now),
        )
        conn.execute(
            """
            INSERT INTO entity_links (
                id, source_entity_id, relation_type, target_entity_id, weight, created_at
            ) VALUES (?, 'e1', 'USES', 'e2', 0.9, ?)
            """,
            ("l_high", now),
        )
        conn.execute(
            """
            INSERT INTO entity_property_facts (
                id, entity_id, property_key, normalized_key, raw_value_json, text_value,
                source_doc_id, effective_period, as_of, confidence, created_at
            ) VALUES (
                ?, 'e1', 'latency', 'latency', '"120ms"', '120ms',
                'doc-1', '2026Q1', '2026-01-01', 0.6, ?
            )
            """,
            ("f_low", now),
        )
        conn.execute(
            """
            INSERT INTO entity_property_facts (
                id, entity_id, property_key, normalized_key, raw_value_json, text_value,
                source_doc_id, effective_period, as_of, confidence, created_at
            ) VALUES (
                ?, 'e1', 'latency', 'latency', '"95ms"', '95ms',
                'doc-1', '2026Q1', '2026-02-01', 0.95, ?
            )
            """,
            ("f_high", now),
        )
        conn.commit()
    finally:
        conn.close()

    upgraded = Database(db_path)
    try:
        assert upgraded.schema_version() == 9
        upgraded.initialize()
        assert upgraded.schema_version() == SCHEMA_VERSION == 10

        # 验证重复 watch 被禁用并清空 resolved_folder_id，原同步项已迁移至 w_keep
        w_keep = upgraded.get_drive_watch("w_keep")
        w_dup = upgraded.get_drive_watch("w_dup")
        assert w_keep is not None
        assert w_keep.enabled is True
        assert w_keep.resolved_folder_id == "dup-folder-1"
        assert w_dup is not None
        assert w_dup.enabled is False
        assert w_dup.resolved_folder_id == ""
        migrated_item = upgraded.get_drive_sync_item("it_migrated")
        assert migrated_item is not None and migrated_item.watch_id == "w_keep"

        # 验证重复 entity_links / entity_property_facts 保留高权重/新日期条目
        link_rows = upgraded.conn.execute("SELECT id, weight FROM entity_links").fetchall()
        assert len(link_rows) == 1
        assert link_rows[0]["id"] == "l_high"

        fact_rows = upgraded.conn.execute(
            "SELECT id, text_value FROM entity_property_facts"
        ).fetchall()
        assert len(fact_rows) == 1
        assert fact_rows[0]["id"] == "f_high"
        assert fact_rows[0]["text_value"] == "95ms"

        # 验证三个唯一索引均已创建
        idx_names = {
            str(r["name"])
            for r in upgraded.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        assert {
            "idx_drive_watch_resolved_folder_id",
            "idx_links_unique_triple",
            "idx_entity_facts_unique_key",
            "idx_documents_content_hash",
            "idx_entities_canonical_type",
        }.issubset(idx_names)
    finally:
        upgraded.close()


# ---------------------------------------------------------------------------
# Verifier 复验闭环回归（P1-1 / P1-2 / P2-1）
# ---------------------------------------------------------------------------


def test_queued_handoff_detects_linkml_subdir_and_backfill_stays_processed(tmp_path: Path) -> None:
    """P1-1: 托管后外部写入 LinkML/<stem>.yaml 切换 linkml_completed，回填后保持 processed。"""
    mirror_dir = tmp_path / "handoff_to_subdir"
    mirror_dir.mkdir()
    app = _make_client_app(tmp_path)

    with TestClient(app) as client:
        kb = app.state.kb
        watch = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "托管后检测目录",
                "folder_ref": str(mirror_dir),
                "provider": "local_mirror",
            },
        ).json()
        watch_id = watch["id"]

        r_q = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "待外部建模文档",
                "content": "# 待外部建模文档\n\nPaymentGateway 延迟 <= 200ms。\n",
                "compile_wiki": False,
                "queue_for_agent": True,
            },
        )
        assert r_q.status_code == 200, r_q.text
        doc_id = r_q.json()["document_id"]

        # 外部助手尚未生成产物前，托管项保持 processed 且标记 pending_agent
        client.post("/api/v1/drive/scan", json={"watch_id": watch_id})
        before = kb.drive.list_items(watch_id=watch_id)
        src_item = next(it for it in before if it.name == f"{doc_id}.md")
        assert src_item.sync_status == DriveItemStatus.PROCESSED.value
        assert src_item.extracted_summary.get("handed_off_to_agent") is True
        assert src_item.extracted_summary.get("ontology_status") == "pending_agent"

        # 外部助手把 LinkML 产物写入同目录 LinkML/ 子目录 -> 再次 scan 必须切为 linkml_completed
        (mirror_dir / "LinkML").mkdir()
        schema_yaml, data_yaml = _schema_and_data(doc_id)
        (mirror_dir / "LinkML" / f"{doc_id}.yaml").write_text(schema_yaml, encoding="utf-8")

        client.post("/api/v1/drive/scan", json={"watch_id": watch_id})
        after_detect = kb.db.get_drive_sync_item(src_item.id)
        assert after_detect is not None
        assert after_detect.sync_status == DriveItemStatus.LINKML_COMPLETED.value
        assert after_detect.linkml_artifact_detected is True
        assert f"LinkML/{doc_id}.yaml" in after_detect.linkml_artifact_files

        # 完成本体导入并回填后，再次 scan 必须稳定保持 processed（不回退）
        imp = kb.import_linkml_package(
            schema_yaml=schema_yaml,
            data_yaml=data_yaml,
            document_id=doc_id,
            document_title="待外部建模文档",
            source_markdown="# 待外部建模文档\n\nPaymentGateway 延迟 <= 200ms。\n",
            compile_wiki=False,
        )
        updated_cnt = kb.drive.mark_linkml_imported_item(
            document_id=doc_id,
            source_file=f"{doc_id}.md",
            artifact_files=[f"LinkML/{doc_id}.yaml"],
            completion_source="linkml_subdir",
            import_result=imp,
        )
        assert updated_cnt == 1

        client.post("/api/v1/drive/scan", json={"watch_id": watch_id})
        after_import = kb.db.get_drive_sync_item(src_item.id)
        assert after_import is not None
        assert after_import.sync_status == DriveItemStatus.PROCESSED.value
        assert after_import.extracted_summary.get("ontology_status") == "imported_linkml"
        assert not after_import.extracted_summary.get("handed_off_to_agent")


def test_artifact_ignore_unignore_retract_guards_and_linkml_completed_unignore(
    tmp_path: Path,
) -> None:
    """P1-2: 产物禁止 ignore/unignore/retract（400）；linkml_completed 取消忽略保持原状态。"""
    drive_dir = tmp_path / "guard_drive"
    (drive_dir / "LinkML").mkdir(parents=True)
    schema_yaml, _ = _schema_and_data("guard-doc")
    (drive_dir / "source.md").write_text("# 源文档\n\nServiceG 说明。\n", encoding="utf-8")
    (drive_dir / "LinkML" / "source.yaml").write_text(schema_yaml, encoding="utf-8")

    app = _make_client_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        watch = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "守卫测试目录",
                "folder_ref": str(drive_dir),
                "provider": "local_mirror",
            },
        ).json()
        watch_id = watch["id"]
        client.post("/api/v1/drive/scan", json={"watch_id": watch_id})

        art_items = kb.drive.list_items(watch_id=watch_id, status="linkml_artifact")
        assert len(art_items) == 1
        art_id = art_items[0].id

        # 对 linkml_artifact 执行 ignore/unignore/retract 均返回 HTTP 400
        assert client.post(f"/api/v1/drive/items/{art_id}/ignore").status_code == 400
        assert client.post(f"/api/v1/drive/items/{art_id}/unignore").status_code == 400
        r_retract = client.post(
            f"/api/v1/drive/items/{art_id}/retract",
            params={"remove_record": "false"},
        )
        assert r_retract.status_code == 400
        # 产物状态未被污染
        art_after = kb.db.get_drive_sync_item(art_id)
        assert art_after is not None
        assert art_after.sync_status == DriveItemStatus.LINKML_ARTIFACT.value

        # 缺失条目 ID 仍返回 404
        assert client.post("/api/v1/drive/items/nonexistent-id/ignore").status_code == 404
        assert client.post("/api/v1/drive/items/nonexistent-id/unignore").status_code == 404
        assert client.post("/api/v1/drive/items/nonexistent-id/retract").status_code == 404

        # 对已检测到 LinkML 产物的源文档 ignore 后再 unignore，必须恢复为 linkml_completed
        src_items = kb.drive.list_items(watch_id=watch_id)
        src_id = src_items[0].id
        assert src_items[0].sync_status == DriveItemStatus.LINKML_COMPLETED.value

        r_ign = client.post(f"/api/v1/drive/items/{src_id}/ignore")
        assert r_ign.status_code == 200
        assert r_ign.json()["sync_status"] == DriveItemStatus.IGNORED.value

        r_unign = client.post(f"/api/v1/drive/items/{src_id}/unignore")
        assert r_unign.status_code == 200
        assert r_unign.json()["sync_status"] == DriveItemStatus.LINKML_COMPLETED.value
        assert r_unign.json()["linkml_artifact_detected"] is True


def test_manifest_subdir_discovery_does_not_cross_match_nested_dirs(tmp_path: Path) -> None:
    """P2-1: 嵌套子目录 LinkML/ 产物不得跨目录误配对给另一目录的同名源文件。"""
    from doc_tor.drive.manifest import DriveManifestManager, ManifestItem
    from doc_tor.storage.drive_providers import LocalMirrorDriveProvider

    root = tmp_path / "nested_manifest"
    (root / "dir_a" / "LinkML").mkdir(parents=True)
    (root / "dir_b").mkdir(parents=True)
    schema_yaml, data_yaml = _schema_and_data("doc_nested_1")
    (root / "report.md").write_text("# 根目录报告\n", encoding="utf-8")
    (root / "dir_a" / "LinkML" / "report.schema.linkml.yaml").write_text(
        schema_yaml,
        encoding="utf-8",
    )
    (root / "dir_a" / "LinkML" / "report.data.yaml").write_text(
        data_yaml,
        encoding="utf-8",
    )

    mgr = DriveManifestManager()
    provider = LocalMirrorDriveProvider()

    # 根目录源文件不应匹配到 dir_a/LinkML/ 下的同名产物
    root_item = ManifestItem(
        doc_id="doc_nested_1",
        title="根目录报告",
        source_file="report.md",
    )
    s_root, d_root = mgr._discover_linkml_subdir_files(provider, str(root), root_item)  # noqa: SLF001
    assert s_root is None
    assert d_root is None

    # 兄弟目录 dir_b/report.md 同样不应跨目录误配对
    other_item = ManifestItem(
        doc_id="doc_nested_1",
        title="B目录报告",
        source_file="dir_b/report.md",
    )
    s_other, d_other = mgr._discover_linkml_subdir_files(provider, str(root), other_item)  # noqa: SLF001
    assert s_other is None
    assert d_other is None

    # 仅同级 dir_a/report.md 才应准确命中 dir_a/LinkML/ 产物
    same_dir_item = ManifestItem(
        doc_id="doc_nested_1",
        title="A目录报告",
        source_file="dir_a/report.md",
    )
    s_same, d_same = mgr._discover_linkml_subdir_files(provider, str(root), same_dir_item)  # noqa: SLF001
    assert s_same is not None and s_same.rel_path == "dir_a/LinkML/report.schema.linkml.yaml"
    assert d_same is not None and d_same.rel_path == "dir_a/LinkML/report.data.yaml"
