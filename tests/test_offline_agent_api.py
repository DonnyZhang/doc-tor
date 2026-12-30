"""End-to-end API & MCP tests for offline-agent LinkML handoff and self-healing."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.drive.protocol import AGENT_PROTOCOL_FILENAME, MANIFEST_FILENAME
from doc_tor.llm.base import LLMProvider
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.storage.gdrive import FOLDER_MIME

ROOT_FOLDER_ID = "1OfflineAgentFlatRoot001"
DRIVE_TOKEN = "ya29.offline-agent-test-token"


class _SpyFailingLLM(LLMProvider):
    """Spy LLM that records every call and fails loudly if ever invoked during deferred ingest."""

    model = "spy-no-call-llm"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def generate(self, prompt: str, system: str | None = None) -> str:
        self.calls.append(prompt)
        raise AssertionError("LLM must NOT be invoked when defer_ontology / queue_for_agent is set")


class _MockFlatDriveV3:
    """In-memory Google Drive REST API v3 simulator supporting flat-root handoff operations."""

    def __init__(
        self,
        *,
        folder_id: str = ROOT_FOLDER_ID,
        expected_token: str = DRIVE_TOKEN,
    ) -> None:
        self.folder_id = folder_id
        self.expected_token = expected_token
        self.files: dict[str, dict[str, Any]] = {}
        self._id_seq = 0
        self._rev_seq = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def put_root_file(
        self,
        name: str,
        content: bytes,
        mime_type: str = "text/plain",
    ) -> dict[str, Any]:
        """Simulate an external offline Agent writing/updating a file in the flat Drive root."""
        existing = self.get_root_file(name)
        self._rev_seq += 1
        if existing is not None:
            existing["content"] = content
            existing["mimeType"] = mime_type
            existing["modifiedTime"] = f"2026-12-30T15:00:{self._rev_seq:02d}Z"
            existing["headRevisionId"] = f"rev-{self._rev_seq}"
            existing["version"] = str(self._rev_seq)
            return existing
        self._id_seq += 1
        fid = f"drive_f_{self._id_seq}"
        rec = {
            "id": fid,
            "name": name,
            "parent_id": self.folder_id,
            "mimeType": mime_type,
            "content": content,
            "modifiedTime": f"2026-12-30T15:00:{self._rev_seq:02d}Z",
            "headRevisionId": f"rev-{self._rev_seq}",
            "version": str(self._rev_seq),
            "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
        }
        self.files[fid] = rec
        return rec

    def get_root_file(self, name: str) -> dict[str, Any] | None:
        return next(
            (
                f
                for f in self.files.values()
                if f["parent_id"] == self.folder_id and f["name"] == name
            ),
            None,
        )

    def _meta(self, rec: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": rec["id"],
            "name": rec["name"],
            "mimeType": rec["mimeType"],
            "size": str(len(rec["content"])),
            "md5Checksum": f"md5-{rec['id']}-{rec['version']}",
            "modifiedTime": rec["modifiedTime"],
            "headRevisionId": rec["headRevisionId"],
            "version": rec["version"],
            "webViewLink": rec["webViewLink"],
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization", "") != f"Bearer {self.expected_token}":
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})

        parsed = urlparse(str(request.url))
        path = parsed.path
        qs = parse_qs(parsed.query)

        # GET /drive/v3/files (list / search)
        if request.method == "GET" and path.endswith("/drive/v3/files"):
            q = (qs.get("q") or [""])[0]
            name_match = re.search(r"name = '([^']+)'", q)
            parent_match = re.search(r"'([^']+)' in parents", q)
            parent_id = parent_match.group(1) if parent_match else self.folder_id
            matched: list[dict[str, Any]] = []
            for rec in self.files.values():
                if rec["parent_id"] != parent_id:
                    continue
                if name_match and rec["name"] != name_match.group(1):
                    continue
                matched.append(self._meta(rec))
            matched.sort(key=lambda r: r["modifiedTime"], reverse=True)
            return httpx.Response(200, json={"files": matched})

        # POST /upload/drive/v3/files (multipart create)
        if request.method == "POST" and "/upload/drive/v3/files" in path:
            ct = request.headers.get("content-type", "")
            match = re.search(r"boundary=([^\s;]+)", ct)
            assert match is not None
            boundary = match.group(1).encode("ascii")
            parts = request.content.split(b"--" + boundary)
            meta_raw = parts[1].split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            media_hdr, media_body = parts[2].split(b"\r\n\r\n", 1)
            media_raw = media_body.removesuffix(b"\r\n")
            meta_json = json.loads(meta_raw.decode("utf-8"))
            media_ct_line = media_hdr.decode("utf-8").strip()
            media_ct = (
                media_ct_line.split(":", 1)[1].strip()
                if ":" in media_ct_line
                else "application/octet-stream"
            )
            self._id_seq += 1
            self._rev_seq += 1
            fid = f"drive_f_{self._id_seq}"
            rec = {
                "id": fid,
                "name": meta_json["name"],
                "parent_id": (meta_json.get("parents") or [self.folder_id])[0],
                "mimeType": media_ct,
                "content": media_raw,
                "modifiedTime": f"2026-12-30T15:00:{self._rev_seq:02d}Z",
                "headRevisionId": f"rev-{self._rev_seq}",
                "version": str(self._rev_seq),
                "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
            }
            self.files[fid] = rec
            return httpx.Response(200, json=self._meta(rec))

        # PATCH /upload/drive/v3/files/{file_id} (in-place media update)
        if request.method == "PATCH" and "/upload/drive/v3/files/" in path:
            fid = path.rsplit("/", 1)[-1]
            rec = self.files.get(fid)
            if rec is None:
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            self._rev_seq += 1
            rec["content"] = request.content
            rec["mimeType"] = request.headers.get("content-type", rec["mimeType"])
            rec["modifiedTime"] = f"2026-12-30T15:00:{self._rev_seq:02d}Z"
            rec["headRevisionId"] = f"rev-{self._rev_seq}"
            rec["version"] = str(self._rev_seq)
            return httpx.Response(200, json=self._meta(rec))

        # GET /drive/v3/files/{file_id} (metadata or alt=media download)
        if request.method == "GET" and "/drive/v3/files/" in path:
            fid = path.rsplit("/", 1)[-1]
            if fid == self.folder_id:
                return httpx.Response(
                    200,
                    json={
                        "id": self.folder_id,
                        "name": "doc-tor-storage",
                        "mimeType": FOLDER_MIME,
                        "webViewLink": f"https://drive.google.com/drive/folders/{self.folder_id}",
                        "trashed": False,
                    },
                )
            rec = self.files.get(fid)
            if rec is None:
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            if (qs.get("alt") or [""])[0] == "media":
                return httpx.Response(
                    200,
                    content=rec["content"],
                    headers={"Content-Type": rec["mimeType"]},
                )
            return httpx.Response(200, json=self._meta(rec))

        return httpx.Response(
            404,
            json={"error": {"message": f"Unhandled {request.method} {path}"}},
        )


def _sample_linkml_pair(doc_id: str) -> tuple[str, str]:
    schema_yaml = f"""
id: https://doc-tor.local/schemas/{doc_id}
name: schema_{doc_id.replace("-", "_")}
title: AI 智能体协作平台分析
description: 外部离线 Agent 基于 X 帖子生成的标准 LinkML 本体模型。
version: "1.0.0"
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
    - api_name: ai_agent_orchestration
      display_name: AI智能体协作平台
      description: 聚焦多智能体协作、任务委派与 MCP 工具编排。
      keywords:
        - 多智能体
        - MCP
        - 编排引擎
      confidence: 0.95
enums:
  LinkStatusEnum:
    permissible_values:
      active: {{}}
      required: {{}}
      conditional: {{}}
      prohibited: {{}}
      deprecated: {{}}
      planned: {{}}
      inactive: {{}}
      unknown: {{}}
classes:
  OntologyEntity:
    abstract: true
    slots:
      - id
      - type
      - name
      - aliases
      - summary
  Product:
    is_a: OntologyEntity
    description: 面向开发者的 AI 协同平台产品。
    annotations:
      doc_tor_domain: ai_agent_orchestration
      doc_tor_display_name: 产品
    slots:
      - supports_mcp
      - max_latency_ms
  Organization:
    is_a: OntologyEntity
    description: 负责研发和运营平台的组织团队。
    annotations:
      doc_tor_domain: ai_agent_orchestration
      doc_tor_display_name: 组织
slots:
  id:
    identifier: true
    range: string
  type:
    designates_type: true
    range: string
  name:
    range: string
    required: true
  aliases:
    range: string
    multivalued: true
  summary:
    range: string
  supports_mcp:
    range: boolean
    description: 是否支持标准 MCP 协议。
  max_latency_ms:
    range: float
    minimum_value: 0.0
    maximum_value: 5000.0
    annotations:
      unit: ms
""".strip()

    data_yaml = f"""
document_id: "{doc_id}"
domains:
  - api_name: ai_agent_orchestration
    display_name: AI智能体协作平台
    confidence: 0.95
entities:
  - id: doc_tor:antigravity
    entity_type: Product
    type: Product
    name: Antigravity
    aliases:
      - AGY
    summary: 支持多智能体协作与 MCP 协议的 AI 编程平台。
    properties:
      supports_mcp: true
      max_latency_ms: "120ms"
    property_facts:
      - property_key: max_latency_ms
        value: 120
        unit: ms
        effective_period: 2026-Q4
        confidence: 0.96
  - id: doc_tor:google_deepmind
    entity_type: Organization
    type: Organization
    name: Google DeepMind
    aliases:
      - DeepMind
    summary: 负责研发 Antigravity 的 AI 团队。
    properties: {{}}
stateful_links:
  - source_entity: doc_tor:google_deepmind
    relation_type: develops
    target_entity: doc_tor:antigravity
    link_status: active
    condition: ""
    evidence_excerpt: Google DeepMind 研发并持续演进 Antigravity 多智能体平台。
rules:
  - name: 禁止无版本校验覆盖共享清单
    rule_type: policy
    modality: must_not
    status: active
    condition: 并发写入 manifest.json
    action: 必须校验 headRevisionId 并在冲突时按 doc_id 合并重试
    subject_entities:
      - Antigravity
    evidence_excerpt: 并发更新 manifest.json 前必须检查 headRevisionId。
    confidence: 0.93
constraints:
  - name: 智能体调度延迟上限
    constraint_type: threshold
    target_entity: Antigravity
    target_property: max_latency_ms
    operator: "<="
    value: "200ms"
    expression: max_latency_ms <= 200ms
    severity: hard
    status: active
    evidence_excerpt: Antigravity 调度延迟不得超过 200ms。
    confidence: 0.95
""".strip()
    return schema_yaml, data_yaml


def _bind_mock_drive(app: Any, mock_drive: _MockFlatDriveV3) -> None:
    kb = app.state.kb
    kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
        access_token=tok,
        transport=mock_drive.transport(),
    )
    kb.drive._resolve_provider = lambda provider, st, folder_ref="", **_kw: GoogleDriveRestProvider(
        access_token=mock_drive.expected_token,
        transport=mock_drive.transport(),
    )


def test_get_drive_protocol_is_public_and_complete(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        enable_wiki=False,
        drive_auto_poll_enabled=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        resp = client.get("/api/v1/drive/protocol")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["filename"] == AGENT_PROTOCOL_FILENAME
        assert "manifest.json" in body["content"]
        assert "AGENT_PROTOCOL.md" in body["content"]
        assert "headRevisionId" in body["content"]
        assert ".schema.linkml.yaml" in body["content"]
        assert ".data.yaml" in body["content"]

        resp_named = client.get(
            "/api/v1/drive/protocol",
            params={"folder_name": "my-handoff-root"},
        )
        assert resp_named.status_code == 200
        assert "my-handoff-root" in resp_named.json()["content"]


def test_end_to_end_offline_agent_queue_and_fresh_kb_self_healing(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    mock_drive = _MockFlatDriveV3()
    spy_llm = _SpyFailingLLM()
    drive_headers = {
        "X-DocTor-Drive-Token": DRIVE_TOKEN,
        "X-DocTor-Drive-Folder-Id": ROOT_FOLDER_ID,
        "X-DocTor-Drive-Folder-Name": "doc-tor-storage",
    }
    x_url = "https://x.com/alice_ai/status/2138226337370558527"
    x_markdown = (
        "# Antigravity 多智能体协作平台深度解析\n\n"
        "- Author: Alice (@alice_ai)\n"
        f"- Source: {x_url}\n\n"
        "---\n\n"
        "Google DeepMind 研发并持续演进 Antigravity 多智能体平台。\n"
        "Antigravity 调度延迟不得超过 200ms，当前实测为 120ms。\n"
    )

    # ------------------------------------------------------------------
    # Phase 1: Ingest instance A queues URL / text / upload with ZERO LLM calls
    # ------------------------------------------------------------------
    app_a = create_app(
        Settings(
            data_dir=tmp_path / "kb_a_data",
            wiki_dir=tmp_path / "kb_a_wiki",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app_a) as client_a:
        kb_a = app_a.state.kb
        kb_a.llm._default = spy_llm  # noqa: SLF001
        _bind_mock_drive(app_a, mock_drive)
        monkeypatch.setattr(
            kb_a.url_loader,
            "fetch",
            lambda url: (
                "Antigravity 多智能体协作平台深度解析",
                x_markdown,
                {
                    "source_url": url,
                    "source": "x",
                    "content_kind": "x_thread",
                    "tags": ["x-post"],
                },
            ),
        )

        # Missing Drive token/folder -> 401
        r_no_auth = client_a.post(
            "/api/v1/documents/ingest-url",
            json={"url": x_url, "queue_for_agent": True},
        )
        assert r_no_auth.status_code == 401

        # Queue X URL for offline Agent
        r_url = client_a.post(
            "/api/v1/documents/ingest-url",
            headers=drive_headers,
            json={
                "url": x_url,
                "tags": ["shared"],
                "compile_wiki": False,
                "queue_for_agent": True,
            },
        )
        assert r_url.status_code == 200, r_url.text
        url_body = r_url.json()
        doc_id = url_body["document_id"]
        assert url_body["ontology_deferred"] is True
        assert url_body["entities"] == 0
        assert url_body["links"] == 0
        assert url_body["rules"] == 0
        assert url_body["constraints"] == 0
        assert url_body["domains"] == []
        assert url_body["protocol_synced"] is True
        assert url_body["manifest_item"]["doc_id"] == doc_id
        assert url_body["manifest_item"]["status"] == "pending"
        assert url_body["manifest_item"]["source_type"] == "x_post"
        assert url_body["manifest_item"]["source_file"] == f"{doc_id}.md"
        assert set(url_body["manifest_item"]["tags"]) == {"x-post", "shared"}

        # Zero LLM calls and zero entity/domain pollution in KB A
        assert spy_llm.calls == []
        assert kb_a.graph_store.list_entities() == []
        assert kb_a.graph_store.list_domains() == []

        # Stored document metadata & full text persisted
        stored_doc = client_a.get(f"/api/v1/documents/{doc_id}").json()
        assert "Antigravity" in stored_doc["markdown"]
        assert stored_doc["metadata"]["ontology_status"] == "pending_agent"
        assert stored_doc["metadata"]["storage_backend"] == "google_drive_api"
        assert stored_doc["metadata"]["drive_folder_id"] == ROOT_FOLDER_ID
        assert stored_doc["metadata"]["drive_file_id"] == url_body["drive_file"]["file_id"]

        # Flat Drive root contains <doc_id>.md, manifest.json, and AGENT_PROTOCOL.md
        assert mock_drive.get_root_file(f"{doc_id}.md") is not None
        assert mock_drive.get_root_file(MANIFEST_FILENAME) is not None
        assert mock_drive.get_root_file(AGENT_PROTOCOL_FILENAME) is not None

        # Sync protocol endpoint reports unchanged=True on second sync
        r_proto_sync = client_a.post(
            "/api/v1/drive/protocol/sync",
            headers=drive_headers,
            json={},
        )
        assert r_proto_sync.status_code == 200, r_proto_sync.text
        proto_sync = r_proto_sync.json()
        assert proto_sync["ok"] is True
        assert proto_sync["filename"] == AGENT_PROTOCOL_FILENAME
        assert proto_sync["folder_id"] == ROOT_FOLDER_ID
        assert proto_sync["unchanged"] is True

        # Also verify text ingest & file upload support defer_ontology / queue_for_agent
        r_text_defer = client_a.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Local Deferred Note",
                "content": "# Deferred Note\n\nServiceA depends on ServiceB.",
                "compile_wiki": False,
                "defer_ontology": True,
            },
        )
        assert r_text_defer.status_code == 200, r_text_defer.text
        assert r_text_defer.json()["ontology_deferred"] is True
        assert r_text_defer.json()["entities"] == 0

        r_upload_queue = client_a.post(
            "/api/v1/documents/upload",
            headers=drive_headers,
            files={
                "file": (
                    "uploaded_spec.md",
                    b"# Uploaded Spec\n\nTimeout <= 50ms.",
                    "text/markdown",
                )
            },
            data={"compile_wiki": "false", "tags": "spec", "queue_for_agent": "true"},
        )
        assert r_upload_queue.status_code == 200, r_upload_queue.text
        up_body = r_upload_queue.json()
        assert up_body["ontology_deferred"] is True
        assert up_body["entities"] == 0
        assert up_body["manifest_item"]["status"] == "pending"
        assert spy_llm.calls == []

    # ------------------------------------------------------------------
    # Phase 2: External Offline Agent writes paired LinkML YAML & marks completed
    # ------------------------------------------------------------------
    schema_yaml, data_yaml = _sample_linkml_pair(doc_id)
    schema_file = f"{doc_id}.schema.linkml.yaml"
    data_file = f"{doc_id}.data.yaml"
    mock_drive.put_root_file(schema_file, schema_yaml.encode("utf-8"), "application/yaml")
    mock_drive.put_root_file(data_file, data_yaml.encode("utf-8"), "application/yaml")

    manifest_rec = mock_drive.get_root_file(MANIFEST_FILENAME)
    assert manifest_rec is not None
    manifest_payload = json.loads(manifest_rec["content"].decode("utf-8"))
    for item in manifest_payload["items"]:
        if item["doc_id"] == doc_id:
            item["status"] = "completed"
            item["result_files"] = {"schema": schema_file, "data": data_file}
            item["agent_model"] = "offline-agent-opus-4-6"
            item["processed_at"] = "2026-12-30T15:10:00Z"
    mock_drive.put_root_file(
        MANIFEST_FILENAME,
        (json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        "application/json",
    )

    # ------------------------------------------------------------------
    # Phase 3: Fresh KB (simulating Cloud Run restart / ephemeral /tmp wipe)
    # ------------------------------------------------------------------
    app_b = create_app(
        Settings(
            data_dir=tmp_path / "kb_b_fresh_data",
            wiki_dir=tmp_path / "kb_b_fresh_wiki",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app_b) as client_b:
        kb_b = app_b.state.kb
        _bind_mock_drive(app_b, mock_drive)

        # Fresh KB starts completely empty
        assert kb_b.db.list_documents() == []
        assert kb_b.graph_store.list_entities() == []

        # GET /api/v1/drive/manifest reflects completed=1 and pending=1 (from uploaded doc)
        r_manifest = client_b.get("/api/v1/drive/manifest", headers=drive_headers)
        assert r_manifest.status_code == 200, r_manifest.text
        m_body = r_manifest.json()
        assert m_body["folder_id"] == ROOT_FOLDER_ID
        assert m_body["manifest_exists"] is True
        assert m_body["protocol_exists"] is True
        assert m_body["counts"]["completed"] == 1
        assert m_body["counts"]["pending"] == 1

        # POST /api/v1/drive/import-linkml restores <doc_id>.md & imports full ontology!
        r_import = client_b.post(
            "/api/v1/drive/import-linkml",
            headers=drive_headers,
            json={},
        )
        assert r_import.status_code == 200, r_import.text
        imp = r_import.json()
        assert imp["folder_id"] == ROOT_FOLDER_ID
        assert imp["scanned"] == 2
        assert imp["eligible"] == 1
        assert imp["imported_count"] == 1
        assert imp["failed_count"] == 0
        assert imp["skipped_count"] == 1
        assert imp["counts"]["imported"] == 1
        assert imp["counts"]["completed"] == 0

        res0 = imp["results"][0]
        assert res0["doc_id"] == doc_id
        assert res0["status"] == "imported"
        assert res0["document_restored"] is True
        assert res0["domains"] == ["ai_agent_orchestration"]
        assert res0["entities_upserted"] == 2
        assert res0["links_upserted"] == 1
        assert res0["import_result"]["document_restored"] is True
        assert res0["import_result"]["domains"] == ["ai_agent_orchestration"]
        assert res0["import_result"]["object_types_upserted"] >= 2
        assert res0["import_result"]["entities_upserted"] == 2
        assert res0["import_result"]["links_upserted"] == 1
        assert res0["import_result"]["rules_upserted"] == 1
        assert res0["import_result"]["constraints_upserted"] == 1

        # Verify restored document in fresh SQLite DB
        restored_doc = client_b.get(f"/api/v1/documents/{doc_id}").json()
        assert "Google DeepMind 研发并持续演进 Antigravity" in restored_doc["markdown"]
        assert restored_doc["metadata"]["ontology_status"] == "imported_linkml"
        assert restored_doc["metadata"]["linkml_schema_id"] == f"https://doc-tor.local/schemas/{doc_id}"
        assert restored_doc["metadata"]["linkml_imported_at"]
        assert len(kb_b.db.get_chunks_by_document(doc_id)) >= 1

        # Verify full ontology is queryable via v2 APIs
        doms = client_b.get("/api/v2/ontologies/domains").json()["data"]
        assert any(d["api_name"] == "ai_agent_orchestration" for d in doms)

        objs = client_b.post(
            "/api/v2/ontologies/objects/query",
            json={"domain": "ai_agent_orchestration"},
        ).json()
        obj_names = {o["name"] for o in objs["data"]}
        assert {"Antigravity", "Google DeepMind"} <= obj_names

        links = client_b.post(
            "/api/v2/ontologies/links/query",
            json={"domain": "ai_agent_orchestration"},
        ).json()
        assert links["total_count"] == 1
        assert links["data"][0]["relation_type"] == "DEVELOPS"

        rules = client_b.post(
            "/api/v2/ontologies/rules/query",
            json={"domain": "ai_agent_orchestration"},
        ).json()
        assert rules["total_count"] == 1

        constraints = client_b.post(
            "/api/v2/ontologies/constraints/query",
            json={"domain": "ai_agent_orchestration"},
        ).json()
        assert constraints["total_count"] == 1
        assert constraints["data"][0]["evaluation"]["status"] == "pass"

        # Verify processing run was logged
        logs = client_b.get(f"/api/v1/documents/{doc_id}/logs").json()
        assert any(r["trigger"] == "linkml_import" for r in logs["runs"])

        # Verify manifest.json updated in Drive to imported with revision & imported_at
        r_manifest_after = client_b.get("/api/v1/drive/manifest", headers=drive_headers)
        assert r_manifest_after.status_code == 200
        after_items = {it["doc_id"]: it for it in r_manifest_after.json()["items"]}
        assert after_items[doc_id]["status"] == "imported"
        assert after_items[doc_id]["imported_at"] is not None
        assert after_items[doc_id]["ontology_revision"] == res0["ontology_revision"]
        assert after_items[doc_id]["error"] is None

        # Verify zero duplicate manifest.json or AGENT_PROTOCOL.md files exist in Drive
        all_names = [f["name"] for f in mock_drive.files.values()]
        assert all_names.count(MANIFEST_FILENAME) == 1
        assert all_names.count(AGENT_PROTOCOL_FILENAME) == 1


def test_direct_import_linkml_endpoint_and_validation_422(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        doc_id = "doc-direct-linkml-001"
        schema_yaml, data_yaml = _sample_linkml_pair(doc_id)

        # Valid direct JSON upload succeeds and restores source_markdown
        resp = client.post(
            "/api/v1/documents/import-linkml",
            json={
                "schema_yaml": schema_yaml,
                "data_yaml": data_yaml,
                "document_id": doc_id,
                "document_title": "Direct Upload Antigravity Spec",
                "source_url": "https://example.com/antigravity",
                "source_markdown": "# Antigravity Spec\n\nMax latency <= 200ms.",
                "compile_wiki": False,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["document_id"] == doc_id
        assert body["document_restored"] is True
        assert body["domains"] == ["ai_agent_orchestration"]
        assert body["entities_upserted"] == 2
        assert body["links_upserted"] == 1
        assert body["rules_upserted"] == 1
        assert body["constraints_upserted"] == 1

        # Invalid YAML syntax -> 422
        bad_yaml = client.post(
            "/api/v1/documents/import-linkml",
            json={
                "schema_yaml": "id: [unclosed",
                "data_yaml": "entities: []",
            },
        )
        assert bad_yaml.status_code == 422

        # Structurally invalid LinkML schema (missing id/name & undefined parent class) -> 422
        bad_schema = client.post(
            "/api/v1/documents/import-linkml",
            json={
                "schema_yaml": "classes:\n  Broken:\n    is_a: NonExistentBase\n",
                "data_yaml": "entities: []\n",
            },
        )
        assert bad_schema.status_code == 422


def test_local_mirror_watch_manifest_and_import_flow(tmp_path: Path) -> None:
    mirror_dir = tmp_path / "local_handoff_folder"
    mirror_dir.mkdir()
    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        watch = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "Local Offline Agent Inbox",
                "folder_ref": str(mirror_dir),
                "provider": "local_mirror",
            },
        ).json()
        watch_id = watch["id"]

        # Queue text document using enabled local_mirror watch (no Drive OAuth token needed)
        r_q = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Local Watch Queued Doc",
                "content": "# Antigravity\n\nGoogle DeepMind builds Antigravity.",
                "compile_wiki": False,
                "queue_for_agent": True,
            },
        )
        assert r_q.status_code == 200, r_q.text
        doc_id = r_q.json()["document_id"]
        assert (mirror_dir / f"{doc_id}.md").is_file()
        assert (mirror_dir / MANIFEST_FILENAME).is_file()
        assert (mirror_dir / AGENT_PROTOCOL_FILENAME).is_file()

        # External agent drops paired YAML files (fallback detection even without editing manifest)
        schema_yaml, data_yaml = _sample_linkml_pair(doc_id)
        (mirror_dir / f"{doc_id}.schema.linkml.yaml").write_text(schema_yaml, encoding="utf-8")
        (mirror_dir / f"{doc_id}.data.yaml").write_text(data_yaml, encoding="utf-8")

        r_imp = client.post(
            "/api/v1/drive/import-linkml",
            json={"watch_id": watch_id},
        )
        assert r_imp.status_code == 200, r_imp.text
        assert r_imp.json()["imported_count"] == 1

        r_man = client.get("/api/v1/drive/manifest", params={"watch_id": watch_id})
        assert r_man.status_code == 200
        assert r_man.json()["counts"]["imported"] == 1


def test_mcp_import_linkml_package_tool_call(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        init_resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert init_resp.status_code == 200
        session_id = init_resp.headers["mcp-session-id"]
        headers = {"Mcp-Session-Id": session_id}

        doc_id = "doc-mcp-linkml-001"
        schema_yaml, data_yaml = _sample_linkml_pair(doc_id)

        call_resp = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "import_linkml_package",
                    "arguments": {
                        "schema_yaml": schema_yaml,
                        "data_yaml": data_yaml,
                        "document_id": doc_id,
                        "document_title": "MCP Imported Antigravity Spec",
                        "source_url": "https://example.com/mcp-antigravity",
                        "source_markdown": "# Antigravity\n\nMCP imported document.",
                    },
                },
            },
        )
        assert call_resp.status_code == 200, call_resp.text
        rpc = call_resp.json()
        assert "result" in rpc
        assert rpc["result"]["isError"] is False
        structured = rpc["result"]["structuredContent"]
        assert structured["document_id"] == doc_id
        assert structured["document_restored"] is True
        assert structured["entities_upserted"] == 2
        assert structured["links_upserted"] == 1
        assert structured["rules_upserted"] == 1
        assert structured["constraints_upserted"] == 1

        # Query imported entities immediately via MCP ontology_query_objects
        query_resp = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "ontology_query_objects",
                    "arguments": {"domain": "ai_agent_orchestration"},
                },
            },
        )
        assert query_resp.status_code == 200
        names = {o["name"] for o in query_resp.json()["result"]["structuredContent"]["data"]}
        assert {"Antigravity", "Google DeepMind"} <= names

        # Invalid LinkML package via MCP returns JSON-RPC -32602 Invalid Params
        bad_resp = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "import_linkml_package",
                    "arguments": {
                        "schema_yaml": "classes: {}",
                        "data_yaml": "entities: []",
                    },
                },
            },
        )
        assert bad_resp.status_code == 200
        assert bad_resp.json()["error"]["code"] == -32602
