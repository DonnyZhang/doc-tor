"""验证已彻底移除本地 LinkML 生成与绕过入口，仅保留 Google Drive 同步校验导入链路。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import doc_tor.ontology as ontology_pkg
import doc_tor.ontology.linkml as linkml_mod
from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.ontology.reasoning import OntologySchemaReasoner
from doc_tor.pipeline import KnowledgeBase

VALID_LINKML_SCHEMA = """id: https://example.org/demo-ontology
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

INVALID_LINKML_SCHEMA = """id: https://example.org/broken-ontology
name: broken_ontology
prefixes:
  linkml: https://w3id.org/linkml/
classes:
  BrokenService:
    slots:
      - bad_field
slots:
  bad_field:
    range: NonExistentType
"""


def test_local_linkml_generation_symbols_and_endpoints_are_removed(tmp_path: Path) -> None:
    """确认所有本地自动生成/导出与手动绕过导入的符号、接口与 MCP 能力均已移除。"""
    assert not hasattr(linkml_mod, "LinkMLSchemaBuilder")
    assert not hasattr(linkml_mod, "render_linkml_yaml")
    assert not hasattr(ontology_pkg, "LinkMLSchemaBuilder")
    assert not hasattr(ontology_pkg, "render_linkml_yaml")
    assert not hasattr(KnowledgeBase, "export_text_linkml")
    assert not hasattr(KnowledgeBase, "export_kb_linkml")
    assert not hasattr(KnowledgeBase, "export_document_linkml")
    assert not hasattr(OntologySchemaReasoner, "export_merged_linkml")
    assert "drive_only_linkml" not in Settings.model_fields

    settings = Settings(data_dir=tmp_path, enable_wiki=False, drive_auto_poll_enabled=False)
    with TestClient(create_app(settings)) as client:
        res_doc_linkml = client.post(
            "/api/v1/documents/linkml",
            json={"title": "x", "content": "y"},
        )
        assert res_doc_linkml.status_code in {404, 405}
        assert client.post(
            "/api/v1/documents/import-linkml",
            json={"schema_yaml": VALID_LINKML_SCHEMA},
        ).status_code in {404, 405}
        assert client.get("/api/v1/ontology/linkml").status_code == 404
        assert client.get("/api/v2/ontologies/domains/demo_domain/linkml").status_code == 404

        tools_resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert tools_resp.status_code == 200
        tool_names = {t["name"] for t in tools_resp.json()["result"]["tools"]}
        assert "import_linkml_package" not in tool_names
        assert "drive_sync_linkml" in tool_names

        res_list = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}},
        )
        assert res_list.status_code == 200
        res_uris = {r["uri"] for r in res_list.json()["result"]["resources"]}
        assert "ontology://linkml" not in res_uris


def test_drive_sync_imports_valid_linkml_and_rejects_invalid_yaml(tmp_path: Path) -> None:
    """确认仅从 Google Drive 同步目录拉取并校验合法 LinkML YAML 后导入本地 SQLite 数据库。"""
    drive_dir = tmp_path / "gdrive_mirror"
    linkml_dir = drive_dir / "LinkML"
    linkml_dir.mkdir(parents=True)
    (linkml_dir / "demo_service.linkml.yaml").write_text(VALID_LINKML_SCHEMA, encoding="utf-8")
    (linkml_dir / "broken_model.linkml.yaml").write_text(INVALID_LINKML_SCHEMA, encoding="utf-8")

    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
        drive_auto_poll_enabled=False,
    )
    with TestClient(create_app(settings)) as client:
        # 1. 创建普通文档后，未导入 LinkML 模型时应返回 404 linkml_not_imported
        ingest = client.post(
            "/api/v1/documents/ingest",
            json={"title": "普通文档", "content": "尚未从 Google Drive 同步模型。"},
        )
        assert ingest.status_code == 200
        plain_doc_id = ingest.json()["document_id"]
        not_imp = client.get(f"/api/v1/documents/{plain_doc_id}/linkml")
        assert not_imp.status_code == 404
        assert not_imp.json()["detail"]["code"] == "linkml_not_imported"

        # 2. 绑定本地镜像目录作为模拟 Google Drive 同步目录
        watch_resp = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "测试同步目录",
                "folder_ref": str(drive_dir),
                "provider": "local_mirror",
                "compile_wiki": False,
            },
        )
        assert watch_resp.status_code == 200, watch_resp.text
        watch_id = watch_resp.json()["id"]

        # 3. 执行从 Drive 同步 LinkML
        sync_resp = client.post(
            "/api/v1/drive/linkml/sync",
            json={"watch_id": watch_id, "include_subfolders": True},
        )
        assert sync_resp.status_code == 200, sync_resp.text
        sync_body = sync_resp.json()
        assert sync_body["imported_count"] == 1
        assert sync_body["failed_count"] == 1

        # 4. 合法模型已导入本地数据库，可经只读接口与 /packages 查看
        pkgs = client.get("/api/v2/ontologies/packages").json()["data"]
        assert len(pkgs) == 1
        assert pkgs[0]["schema_name"] == "demo_ontology"
        imported_doc_id = pkgs[0]["document_id"]

        doc_linkml = client.get(f"/api/v1/documents/{imported_doc_id}/linkml")
        assert doc_linkml.status_code == 200
        payload = doc_linkml.json()
        assert payload["schema_source"] == "imported"
        assert payload["schema_name"] == "demo_ontology"
        assert "Service" in payload["yaml_text"]
