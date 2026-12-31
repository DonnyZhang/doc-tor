"""Tests for automatic LinkML ontology import on Drive scan and retry endpoint."""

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
from doc_tor.llm.base import LLMProvider
from doc_tor.models.drive import DriveItemStatus, DriveScanResult
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.storage.gdrive import FOLDER_MIME


class _SpyFailLLM(LLMProvider):
    """Fail immediately if any LLM call occurs during deterministic LinkML import."""

    model = "spy-no-llm"

    def generate(self, prompt: str, system: str | None = None) -> str:
        raise AssertionError(f"Unexpected LLM call during LinkML auto-import: {prompt[:80]}")


def _make_schema_yaml(
    schema_name: str,
    title: str,
    cls_name: str,
    *,
    doc_id: str | None = None,
    domain: str = "knowledge_engineering",
) -> str:
    doc_id_line = f'  doc_tor_document_id: "{doc_id}"\n' if doc_id else ""
    return (
        f"id: https://doc-tor.local/schemas/{schema_name}\n"
        f"name: {schema_name}\n"
        f"title: {title}\n"
        "prefixes:\n"
        "  linkml: https://w3id.org/linkml/\n"
        "  doc_tor: https://doc-tor.local/ontology/\n"
        "default_prefix: doc_tor\n"
        "default_range: string\n"
        "annotations:\n"
        f"{doc_id_line}"
        "  doc_tor_domains:\n"
        f"    - api_name: {domain}\n"
        f"      display_name: {domain}\n"
        "slots:\n"
        "  id:\n"
        "    identifier: true\n"
        "    range: string\n"
        "  name:\n"
        "    range: string\n"
        "  summary:\n"
        "    range: string\n"
        "classes:\n"
        f"  {cls_name}:\n"
        f"    description: {title}\n"
        "    slots:\n"
        "      - id\n"
        "      - name\n"
        "      - summary\n"
    )


def _make_data_yaml(schema_name: str, entity_name: str, cls_name: str) -> str:
    return (
        f"schema_id: https://doc-tor.local/schemas/{schema_name}\n"
        "entities:\n"
        f"  - id: ent_{entity_name.lower()}\n"
        f"    name: {entity_name}\n"
        f"    type: {cls_name}\n"
        f"    summary: {entity_name} instance\n"
        "stateful_links: []\n"
        "rules: []\n"
        "constraints: []\n"
    )


def _make_bundle_yaml(schema_name: str, cls_name: str, entity_name: str) -> str:
    return (
        f"id: https://doc-tor.local/schemas/{schema_name}\n"
        f"name: {schema_name}\n"
        "prefixes:\n"
        "  linkml: https://w3id.org/linkml/\n"
        "  doc_tor: https://doc-tor.local/ontology/\n"
        "classes:\n"
        f"  {cls_name}:\n"
        f"    description: {cls_name} type\n"
        "entities:\n"
        f"  - id: ent_{entity_name.lower()}\n"
        f"    name: {entity_name}\n"
        f"    type: {cls_name}\n"
    )


def _make_kb(tmp_path: Path, name: str = "kb") -> KnowledgeBase:
    kb = KnowledgeBase(
        Settings(
            data_dir=tmp_path / name / "data",
            wiki_dir=tmp_path / name / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    kb.initialize()
    kb.llm = _SpyFailLLM()
    return kb


def _make_app(tmp_path: Path) -> Any:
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


class _MockDriveTransport:
    def __init__(
        self,
        token: str = "ya29.auto-import",
        root_id: str = "1AutoRootFolder_000001",
    ) -> None:
        self.token = token
        self.root_id = root_id
        self.folders: dict[str, dict[str, Any]] = {
            root_id: {
                "id": root_id,
                "name": "doc-tor-inbox",
                "mimeType": FOLDER_MIME,
                "webViewLink": f"https://drive.google.com/drive/folders/{root_id}",
                "trashed": False,
            }
        }
        self.files: dict[str, dict[str, Any]] = {}
        self.download_calls: list[str] = []
        self.force_status_for_id: dict[str, int] = {}

    def add_folder(self, folder_id: str, name: str, parent_id: str | None = None) -> None:
        self.folders[folder_id] = {
            "id": folder_id,
            "name": name,
            "mimeType": FOLDER_MIME,
            "parents": [parent_id or self.root_id],
            "webViewLink": f"https://drive.google.com/drive/folders/{folder_id}",
            "trashed": False,
        }

    def add_file(
        self,
        file_id: str,
        name: str,
        content: bytes,
        *,
        parent_id: str | None = None,
        mime_type: str = "text/plain",
        checksum: str | None = None,
    ) -> None:
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "mimeType": mime_type,
            "parents": [parent_id or self.root_id],
            "size": str(len(content)),
            "md5Checksum": checksum or f"md5-{file_id}",
            "modifiedTime": "2026-12-31T10:00:00Z",
            "version": "1",
            "webViewLink": f"https://drive.google.com/file/d/{file_id}/view",
            "trashed": False,
            "_bytes": content,
        }

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})
        parsed = urlparse(str(request.url))
        path = parsed.path
        qs = parse_qs(parsed.query)
        if request.method == "GET" and path.endswith("/drive/v3/files"):
            q = (qs.get("q") or [""])[0]
            m = re.search(r"'([^']+)' in parents", q)
            parent_id = m.group(1) if m else ""
            name_m = re.search(r"name = '([^']+)'", q)
            target_name = name_m.group(1) if name_m else None
            out: list[dict[str, Any]] = []
            for obj in self.folders.values():
                if parent_id in (obj.get("parents") or []):
                    if target_name and obj["name"] != target_name:
                        continue
                    out.append(obj)
            for obj in self.files.values():
                if parent_id in (obj.get("parents") or []):
                    if target_name and obj["name"] != target_name:
                        continue
                    out.append({k: v for k, v in obj.items() if k != "_bytes"})
            return httpx.Response(200, json={"files": out})
        m = re.search(r"/drive/v3/files/([^/]+)$", path)
        if m and request.method == "GET":
            fid = m.group(1)
            if fid in self.folders:
                return httpx.Response(200, json=self.folders[fid])
            if fid in self.files:
                if fid in self.force_status_for_id:
                    return httpx.Response(
                        self.force_status_for_id[fid],
                        json={"error": {"message": "Forbidden"}},
                    )
                entry = self.files[fid]
                if (qs.get("alt") or [""])[0] == "media":
                    self.download_calls.append(fid)
                    return httpx.Response(200, content=entry["_bytes"])
                return httpx.Response(200, json={k: v for k, v in entry.items() if k != "_bytes"})
        return httpx.Response(404, json={"error": {"message": f"Unhandled {path}"}})


def test_auto_import_schema_only_live_linklm_filenames_and_idempotency(tmp_path: Path) -> None:
    """Matches user's live LinkLM/ filenames, imports schema-only with zero LLM calls."""
    drive_dir = tmp_path / "doc-tor-inbox"
    linklm_dir = drive_dir / "LinkLM"
    linklm_dir.mkdir(parents=True)

    live_cases = [
        (
            "2026-12-30-Google-Antigravity-高阶能力",
            "antigravity_caps",
            "AntigravityCapability",
            "Google Antigravity 高阶能力",
        ),
        (
            "2026-12-31-google-free-tools-6",
            "google_free_tools",
            "FreeTool",
            "Google 免费工具清单",
        ),
        (
            "2026-12-31-前端架构统一与渐进式重构指南",
            "frontend_unification",
            "RefactorStrategy",
            "前端架构统一与渐进式重构指南",
        ),
    ]
    for stem, schema_name, cls_name, title in live_cases:
        (drive_dir / f"{stem}.md").write_text(f"# {title}\n\n正文内容。\n", encoding="utf-8")
        (linklm_dir / f"{stem}.yaml").write_text(
            _make_schema_yaml(schema_name, title, cls_name),
            encoding="utf-8",
        )

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm = _SpyFailLLM()
        watch = kb.drive.create_watch(
            name="doc-tor-inbox",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )

        # First scan automatically imports all 3 schema-only YAML files
        r1 = client.post("/api/v1/drive/scan", json={"watch_id": watch.id})
        assert r1.status_code == 200
        scan1 = DriveScanResult.model_validate(r1.json())
        assert scan1.auto_imported_count == 3
        assert scan1.auto_import_failed_count == 0
        assert scan1.errors == []
        assert scan1.status_counts["processed"] == 3
        assert scan1.status_counts["linkml_completed"] == 0

        items = kb.drive.list_items(watch_id=watch.id)
        assert len(items) == 3
        for it in items:
            assert it.sync_status == DriveItemStatus.PROCESSED.value
            assert it.is_processed_complete is True
            assert it.document_id is not None
            assert it.extracted_summary["auto_import_status"] == "imported"
            assert it.extracted_summary["auto_import_mode"] == "schema_only"
            assert it.extracted_summary["ontology_status"] == "imported_linkml"
            assert len(it.linkml_artifacts) == 1
            # Artifact remains viewable/downloadable after automatic import
            art = it.linkml_artifacts[0]
            rv = client.get(
                f"/api/v1/drive/items/{it.id}/artifacts/{art.remote_file_id}?inline=true"
            )
            assert rv.status_code == 200
            assert rv.headers["content-type"].startswith("text/yaml")

            doc = kb.db.get_document(it.document_id)
            assert doc is not None
            assert doc.metadata["drive_file_id"] == it.remote_file_id
            assert doc.metadata["drive_watch_id"] == watch.id
            assert doc.metadata["drive_rel_path"] == it.rel_path
            assert doc.metadata["source_name"] == it.name
            assert doc.metadata["linkml_import_mode"] == "schema_only"
            assert doc.metadata["linkml_artifact_files"] == it.linkml_artifact_files

        type_names = {t.name for t in kb.graph_store.list_types()}
        assert {
            "AntigravityCapability",
            "FreeTool",
            "RefactorStrategy",
        }.issubset(type_names)
        doc_count_after_1 = len(kb.db.list_documents())
        rev_after_1 = kb.graph_store.get_ontology_revision()
        assert doc_count_after_1 == 3

        # Second scan is completely idempotent: no re-import, no duplicate docs, no rev bump
        r2 = client.post("/api/v1/drive/scan", json={"watch_id": watch.id})
        assert r2.status_code == 200
        scan2 = DriveScanResult.model_validate(r2.json())
        assert scan2.auto_imported_count == 0
        assert scan2.auto_import_failed_count == 0
        assert len(kb.db.list_documents()) == doc_count_after_1
        assert kb.graph_store.get_ontology_revision() == rev_after_1


def test_auto_import_paired_schema_and_data_and_bundle(tmp_path: Path) -> None:
    drive_dir = tmp_path / "paired_drive"
    linkml_dir = drive_dir / "LinkML"
    linkml_dir.mkdir(parents=True)

    # Paired schema + data
    (drive_dir / "payment.md").write_text("# 支付规范\n", encoding="utf-8")
    (linkml_dir / "payment.schema.linkml.yaml").write_text(
        _make_schema_yaml("payment_spec", "支付规范", "PaymentService"),
        encoding="utf-8",
    )
    (linkml_dir / "payment.data.yaml").write_text(
        _make_data_yaml("payment_spec", "StripeGateway", "PaymentService"),
        encoding="utf-8",
    )

    # Single-file bundle (schema + entities)
    (drive_dir / "orders.md").write_text("# 订单模型\n", encoding="utf-8")
    (linkml_dir / "orders.yaml").write_text(
        _make_bundle_yaml("orders_model", "OrderService", "CheckoutAPI"),
        encoding="utf-8",
    )

    kb = _make_kb(tmp_path)
    try:
        watch = kb.drive.create_watch(
            name="paired",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )
        res = kb.drive.scan(watch_id=watch.id)
        assert res["auto_imported_count"] == 2
        assert res["auto_import_failed_count"] == 0
        assert res["errors"] == []

        items = {it.name: it for it in kb.drive.list_items(watch_id=watch.id)}
        pay = items["payment.md"]
        assert pay.sync_status == DriveItemStatus.PROCESSED.value
        assert pay.extracted_summary["auto_import_mode"] == "paired"
        assert pay.extracted_summary["entities"] == 1
        assert len(pay.linkml_artifacts) == 2

        orders = items["orders.md"]
        assert orders.sync_status == DriveItemStatus.PROCESSED.value
        assert orders.extracted_summary["auto_import_mode"] == "bundle"
        assert orders.extracted_summary["entities"] == 1

        entity_names = {e.name for e in kb.graph_store.list_entities()}
        assert {"StripeGateway", "CheckoutAPI"}.issubset(entity_names)
    finally:
        kb.close()


def test_auto_import_resilience_on_bad_empty_and_data_only_yaml(tmp_path: Path) -> None:
    drive_dir = tmp_path / "resilience_drive"
    linkml_dir = drive_dir / "LinkML"
    linkml_dir.mkdir(parents=True)

    # Valid sibling
    (drive_dir / "good.md").write_text("# Good\n", encoding="utf-8")
    (linkml_dir / "good.yaml").write_text(
        _make_schema_yaml("good_schema", "Good Schema", "GoodEntity"),
        encoding="utf-8",
    )
    # Corrupt YAML
    (drive_dir / "bad.md").write_text("# Bad\n", encoding="utf-8")
    (linkml_dir / "bad.yaml").write_text("id: [unclosed", encoding="utf-8")
    # Empty YAML
    (drive_dir / "empty.md").write_text("# Empty\n", encoding="utf-8")
    (linkml_dir / "empty.yaml").write_text("   \n", encoding="utf-8")
    # Data-only YAML
    (drive_dir / "data_only.md").write_text("# Data Only\n", encoding="utf-8")
    (linkml_dir / "data_only.data.yaml").write_text(
        _make_data_yaml("missing_schema", "OrphanNode", "Thing"),
        encoding="utf-8",
    )

    kb = _make_kb(tmp_path)
    try:
        watch = kb.drive.create_watch(
            name="resilience",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )
        res = kb.drive.scan(watch_id=watch.id)
        assert res["auto_imported_count"] == 1
        assert res["auto_import_failed_count"] == 3
        assert res["errors"] == []

        by_name = {it.name: it for it in kb.drive.list_items(watch_id=watch.id)}
        assert by_name["good.md"].sync_status == DriveItemStatus.PROCESSED.value

        for broken in ("bad.md", "empty.md", "data_only.md"):
            it = by_name[broken]
            assert it.sync_status == DriveItemStatus.LINKML_COMPLETED.value
            assert it.is_processed_complete is True
            assert it.last_error
            assert it.extracted_summary["auto_import_status"] == "failed"
            assert it.extracted_summary["auto_import_error"] == it.last_error

        # Scheduler scan does NOT repeatedly retry unchanged failed items
        sched_res = kb.drive.scan(watch_id=watch.id, trigger="scheduler")
        assert sched_res["auto_imported_count"] == 0
        assert sched_res["auto_import_failed_count"] == 0
        still_bad = {it.name: it for it in kb.drive.list_items(watch_id=watch.id)}["bad.md"]
        assert still_bad.last_error

        # Fixing bad.yaml lets manual scan retry and succeed cleanly
        (linkml_dir / "bad.yaml").write_text(
            _make_schema_yaml("fixed_schema", "Fixed Schema", "FixedEntity"),
            encoding="utf-8",
        )
        retry_res = kb.drive.scan(watch_id=watch.id, trigger="manual")
        assert retry_res["auto_imported_count"] == 1
        assert retry_res["auto_import_failed_count"] == 2
        fixed_item = {it.name: it for it in kb.drive.list_items(watch_id=watch.id)}["bad.md"]
        assert fixed_item.sync_status == DriveItemStatus.PROCESSED.value
        assert fixed_item.last_error == ""
        assert fixed_item.extracted_summary["auto_import_status"] == "imported"
        assert "auto_import_error" not in fixed_item.extracted_summary
    finally:
        kb.close()


def test_auto_import_reimports_when_artifact_checksum_changes(tmp_path: Path) -> None:
    drive_dir = tmp_path / "update_art"
    linkml_dir = drive_dir / "LinkML"
    linkml_dir.mkdir(parents=True)
    (drive_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
    yaml_path = linkml_dir / "spec.yaml"
    yaml_path.write_text(
        _make_schema_yaml("spec_v1", "Spec V1", "AlphaClass"),
        encoding="utf-8",
    )

    kb = _make_kb(tmp_path)
    try:
        watch = kb.drive.create_watch(
            name="update_art",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )
        r1 = kb.drive.scan(watch_id=watch.id)
        assert r1["auto_imported_count"] == 1
        assert "AlphaClass" in {t.name for t in kb.graph_store.list_types()}

        # Update artifact YAML -> next scan detects changed signature & re-imports
        yaml_path.write_text(
            _make_schema_yaml("spec_v1", "Spec V2", "BetaClass"),
            encoding="utf-8",
        )
        r2 = kb.drive.scan(watch_id=watch.id)
        assert r2["auto_imported_count"] == 1
        assert {"AlphaClass", "BetaClass"}.issubset({t.name for t in kb.graph_store.list_types()})
        assert len(kb.db.list_documents()) == 1
    finally:
        kb.close()


def test_manual_retry_endpoint_local_mirror_and_drive_api(tmp_path: Path) -> None:
    # 1. local_mirror
    local_dir = tmp_path / "retry_local"
    local_linkml = local_dir / "LinkML"
    local_linkml.mkdir(parents=True)
    (local_dir / "alpha.md").write_text("# Alpha\n", encoding="utf-8")
    (local_linkml / "alpha.yaml").write_text(
        _make_schema_yaml("alpha_retry", "Alpha Retry", "AlphaRetryType"),
        encoding="utf-8",
    )
    (local_dir / "broken.md").write_text("# Broken\n", encoding="utf-8")
    (local_linkml / "broken.yaml").write_text("classes: [bad", encoding="utf-8")
    (local_dir / "plain.md").write_text("# Plain\n", encoding="utf-8")

    # 2. drive_api
    mock = _MockDriveTransport()
    mock.add_folder("sub_linklm", "LinkLM")
    mock.add_file("src_remote", "remote_guide.md", b"# Remote Guide\n", mime_type="text/markdown")
    mock.add_file(
        "art_remote",
        "remote_guide.yaml",
        _make_schema_yaml("remote_guide", "Remote Guide", "RemoteType").encode("utf-8"),
        parent_id="sub_linklm",
        mime_type="application/x-yaml",
    )

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm = _SpyFailLLM()
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )
        kb.drive._resolve_provider = lambda provider, settings, folder_ref="", **_kw: (
            GoogleDriveRestProvider(
                access_token=mock.token,
                transport=mock.transport(),
            )
            if provider == "drive_api"
            else __import__(
                "doc_tor.storage.drive_providers", fromlist=["resolve_drive_provider"]
            ).resolve_drive_provider(provider, settings, folder_ref=folder_ref)
        )

        w_local = kb.drive.create_watch(
            name="Local Retry",
            folder_ref=str(local_dir),
            provider="local_mirror",
        )
        r_pre = client.post(
            "/api/v1/drive/scan",
            json={"watch_id": w_local.id, "auto_import_linkml": False},
        )
        assert r_pre.status_code == 200
        assert r_pre.json()["auto_imported_count"] == 0

        by_name = {it.name: it for it in kb.drive.list_items(watch_id=w_local.id)}
        alpha_item = by_name["alpha.md"]
        broken_item = by_name["broken.md"]
        plain_item = by_name["plain.md"]
        assert alpha_item.sync_status == DriveItemStatus.LINKML_COMPLETED.value

        # Retry endpoint succeeds on local_mirror
        r_ok = client.post(f"/api/v1/drive/items/{alpha_item.id}/import-linkml")
        assert r_ok.status_code == 200, r_ok.text
        body = r_ok.json()
        assert body["item"]["sync_status"] == DriveItemStatus.PROCESSED.value
        assert body["import_result"]["object_types_upserted"] >= 1

        # Invalid YAML -> 422 and records failure
        r_bad = client.post(f"/api/v1/drive/items/{broken_item.id}/import-linkml")
        assert r_bad.status_code == 422
        broken_after = kb.db.get_drive_sync_item(broken_item.id)
        assert broken_after is not None
        assert broken_after.extracted_summary["auto_import_status"] == "failed"

        # Guards: missing item -> 404, no artifacts -> 400, artifact itself -> 400
        assert client.post("/api/v1/drive/items/no-such-item/import-linkml").status_code == 404
        assert client.post(f"/api/v1/drive/items/{plain_item.id}/import-linkml").status_code == 400
        art_item = kb.drive.list_items(watch_id=w_local.id, status="linkml_artifact")[0]
        assert client.post(f"/api/v1/drive/items/{art_item.id}/import-linkml").status_code == 400

        # Drive API: scan without auto-import, then retry via endpoint with OAuth header
        w_remote = kb.drive.ensure_watch_for_folder(mock.root_id, folder_name="doc-tor-inbox")
        headers = {
            "X-DocTor-Drive-Token": mock.token,
            "X-DocTor-Drive-Folder-Id": mock.root_id,
        }
        r_remote_pre = client.post(
            "/api/v1/drive/scan",
            headers=headers,
            json={"watch_id": w_remote.id, "auto_import_linkml": False},
        )
        assert r_remote_pre.status_code == 200
        remote_item = kb.drive.list_items(watch_id=w_remote.id)[0]
        assert remote_item.sync_status == DriveItemStatus.LINKML_COMPLETED.value

        # Auth error (403) surfaces cleanly as HTTP 403
        mock.force_status_for_id["art_remote"] = 403
        r_403 = client.post(
            f"/api/v1/drive/items/{remote_item.id}/import-linkml",
            headers=headers,
        )
        assert r_403.status_code == 403
        mock.force_status_for_id.pop("art_remote")

        r_remote_ok = client.post(
            f"/api/v1/drive/items/{remote_item.id}/import-linkml",
            headers=headers,
        )
        assert r_remote_ok.status_code == 200, r_remote_ok.text
        assert r_remote_ok.json()["item"]["sync_status"] == DriveItemStatus.PROCESSED.value
        assert "RemoteType" in {t.name for t in kb.graph_store.list_types()}
        assert "art_remote" in mock.download_calls

        # Re-scanning after Drive API import must NOT download artifact again
        downloads_before = len(mock.download_calls)
        r_rescan = client.post(
            "/api/v1/drive/scan",
            headers=headers,
            json={"watch_id": w_remote.id},
        )
        assert r_rescan.status_code == 200
        assert r_rescan.json()["auto_imported_count"] == 0
        assert len(mock.download_calls) == downloads_before
        assert json.loads(json.dumps(r_rescan.json()))["status_counts"]["processed"] >= 2
