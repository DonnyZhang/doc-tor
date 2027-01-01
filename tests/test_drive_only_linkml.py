"""纯外部 LinkML 模式（禁止本地自动生成 YAML，仅从 Google Drive 导入）测试。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings

SAMPLE_LINKML_SCHEMA = """id: https://example.org/demo-ontology
name: demo_ontology
title: 示例本体模型
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
classes:
  Service:
    description: 核心服务
    attributes:
      name:
        range: string
        required: true
"""


def test_drive_only_linkml_blocks_local_generation_and_allows_imported(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    assert settings.drive_only_linkml is True

    with TestClient(create_app(settings)) as client:
        # 1. 空库导出全局 LinkML 应返回 409，不自动生成
        kb_res = client.get("/api/v1/ontology/linkml")
        assert kb_res.status_code == 409
        assert kb_res.json()["detail"]["code"] == "linkml_drive_only_mode"

        # 2. 通过任意文本在本地直接生成 LinkML 应返回 409
        txt_res = client.post(
            "/api/v1/documents/linkml",
            json={"title": "测试文档", "content": "这是一段用于测试的业务描述。"},
        )
        assert txt_res.status_code == 409
        assert txt_res.json()["detail"]["code"] == "linkml_drive_only_mode"

        # 3. 仅导入普通文档但未导入 LinkML YAML 时，获取该文档 LinkML 应返回 409
        ingest = client.post(
            "/api/v1/documents/ingest",
            json={"title": "普通文档", "content": "尚未从 Google Drive 导入 LinkML 模型。"},
        )
        assert ingest.status_code == 200
        doc_id = ingest.json()["document_id"]

        doc_linkml = client.get(f"/api/v1/documents/{doc_id}/linkml")
        assert doc_linkml.status_code == 409
        assert doc_linkml.json()["detail"]["code"] == "linkml_drive_only_mode"

        # 4. 导入外部 LinkML YAML 后，可正常读取数据库中保存的原始 Schema
        imported = client.post(
            "/api/v1/documents/import-linkml",
            json={
                "schema_yaml": SAMPLE_LINKML_SCHEMA,
                "document_id": doc_id,
                "source_label": "google-drive",
            },
        )
        assert imported.status_code == 200

        doc_linkml_ok = client.get(f"/api/v1/documents/{doc_id}/linkml")
        assert doc_linkml_ok.status_code == 200
        body = doc_linkml_ok.json()
        assert body["schema_source"] == "imported"
        assert body["schema_name"] == "demo_ontology"

        kb_linkml_ok = client.get("/api/v1/ontology/linkml")
        assert kb_linkml_ok.status_code == 200
        assert "demo_ontology" in kb_linkml_ok.json()["schema_name"]


def test_drive_only_linkml_can_be_disabled_for_legacy_mode(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, drive_only_linkml=False)
    with TestClient(create_app(settings)) as client:
        txt_res = client.post(
            "/api/v1/documents/linkml",
            json={"title": "兼容测试", "content": "服务A 依赖 服务B。"},
        )
        assert txt_res.status_code == 200
        assert txt_res.json()["yaml_text"].strip() != ""
