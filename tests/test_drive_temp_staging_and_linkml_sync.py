"""Tests for zero-default Drive sync, temp-file staging upload, and Drive API LinkML sync."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.drive import protocol as drive_protocol
from doc_tor.drive.staging import (
    cleanup_staged_temp_file,
    sanitize_utf8_filename,
    stage_bytes_to_temp_file,
)
from doc_tor.llm.base import LLMProvider
from doc_tor.models.drive import DriveItemStatus
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.storage.gdrive import FOLDER_MIME, DriveSyncError


class _SpyFailLLM(LLMProvider):
    """Fail immediately if any LLM call is made during deterministic LinkML sync."""

    model = "spy-no-llm"

    def generate(self, prompt: str, system: str | None = None) -> str:
        raise AssertionError(f"Unexpected LLM call during Drive LinkML sync: {prompt[:80]}")


class _MockDriveV3:
    """In-memory Google Drive REST API v3 simulator tracking uploads, MIME types, and downloads."""

    def __init__(
        self,
        *,
        token: str = "ya29.sync-staging-token",
        root_id: str = "1UserConfiguredRoot_0001",
        root_name: str = "UserSyncVault",
    ) -> None:
        self.token = token
        self.root_id = root_id
        self.folders: dict[str, dict[str, Any]] = {
            root_id: {
                "id": root_id,
                "name": root_name,
                "mimeType": FOLDER_MIME,
                "parents": ["root"],
                "webViewLink": f"https://drive.google.com/drive/folders/{root_id}",
                "trashed": False,
            }
        }
        self.files: dict[str, dict[str, Any]] = {}
        self.upload_requests: list[dict[str, Any]] = []
        self.download_calls: list[str] = []
        self.fail_upload_status: int | None = None
        self._seq = 0

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"1Mock_{prefix}_{self._seq:08d}"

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
        mime_type: str = "application/yaml",
        checksum: str | None = None,
        modified_time: str = "2027-01-01T06:00:00Z",
    ) -> None:
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "mimeType": mime_type,
            "parents": [parent_id or self.root_id],
            "size": str(len(content)),
            "md5Checksum": checksum or f"md5-{file_id}-v1",
            "modifiedTime": modified_time,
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

        if request.method == "POST" and "/upload/drive/v3/files" in path:
            if self.fail_upload_status is not None:
                return httpx.Response(
                    self.fail_upload_status,
                    json={"error": {"message": "Injected Drive upload error"}},
                )
            ct = request.headers.get("content-type", "")
            match = re.search(r"boundary=([^\s;]+)", ct)
            assert match is not None
            boundary = match.group(1).encode("ascii")
            parts = request.content.split(b"--" + boundary)
            meta_raw = parts[1].split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            media_headers, media_body = parts[2].split(b"\r\n\r\n", 1)
            media_raw = media_body.removesuffix(b"\r\n")
            media_ct_match = re.search(
                r"(?i)content-type:\s*([^\r\n]+)", media_headers.decode("utf-8")
            )
            media_mime = media_ct_match.group(1).strip() if media_ct_match else ""
            meta = json.loads(meta_raw.decode("utf-8"))
            fid = self._next_id("file")
            parent_id = (meta.get("parents") or ["root"])[0]
            name = meta["name"]
            self.upload_requests.append(
                {
                    "file_id": fid,
                    "name": name,
                    "parent_id": parent_id,
                    "mime_type": media_mime,
                    "bytes": media_raw,
                }
            )
            entry = {
                "id": fid,
                "name": name,
                "mimeType": media_mime or "application/octet-stream",
                "parents": [parent_id],
                "size": str(len(media_raw)),
                "md5Checksum": f"md5-{fid}-{len(media_raw)}",
                "modifiedTime": "2027-01-01T06:30:00Z",
                "version": "1",
                "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
                "trashed": False,
                "_bytes": media_raw,
            }
            self.files[fid] = entry
            return httpx.Response(200, json={k: v for k, v in entry.items() if k != "_bytes"})

        if request.method == "PATCH" and "/upload/drive/v3/files/" in path:
            if self.fail_upload_status is not None:
                return httpx.Response(
                    self.fail_upload_status,
                    json={"error": {"message": "Injected Drive update error"}},
                )
            fid = path.rsplit("/", 1)[-1]
            if fid not in self.files:
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            entry = self.files[fid]
            entry["_bytes"] = request.content
            entry["mimeType"] = request.headers.get("content-type", entry["mimeType"])
            entry["size"] = str(len(request.content))
            entry["md5Checksum"] = f"md5-{fid}-{len(request.content)}"
            self.upload_requests.append(
                {
                    "file_id": fid,
                    "name": entry["name"],
                    "parent_id": (entry.get("parents") or [""])[0],
                    "mime_type": entry["mimeType"],
                    "bytes": request.content,
                }
            )
            return httpx.Response(200, json={k: v for k, v in entry.items() if k != "_bytes"})

        if request.method == "POST" and path.endswith("/drive/v3/files"):
            body = json.loads(request.content.decode("utf-8"))
            fid = self._next_id("folder")
            folder = {
                "id": fid,
                "name": body["name"],
                "mimeType": body.get("mimeType", FOLDER_MIME),
                "parents": body.get("parents", ["root"]),
                "webViewLink": f"https://drive.google.com/drive/folders/{fid}",
                "trashed": False,
            }
            self.folders[fid] = folder
            return httpx.Response(200, json=folder)

        if request.method == "GET" and path.endswith("/drive/v3/files"):
            q = (qs.get("q") or [""])[0]
            parent_m = re.search(r"'([^']+)' in parents", q)
            parent_id = parent_m.group(1) if parent_m else ""
            name_m = re.search(r"name = '([^']+)'", q)
            target_name = name_m.group(1) if name_m else None
            only_folders = FOLDER_MIME in q
            out: list[dict[str, Any]] = []
            for obj in self.folders.values():
                if obj.get("trashed"):
                    continue
                if parent_id and parent_id not in (obj.get("parents") or []):
                    continue
                if target_name is not None and obj["name"] != target_name:
                    continue
                out.append(obj)
            if not only_folders:
                for obj in self.files.values():
                    if obj.get("trashed"):
                        continue
                    if parent_id and parent_id not in (obj.get("parents") or []):
                        continue
                    if target_name is not None and obj["name"] != target_name:
                        continue
                    out.append({k: v for k, v in obj.items() if k != "_bytes"})
            return httpx.Response(200, json={"files": out})

        m = re.search(r"/drive/v3/files/([^/]+)$", path)
        if m and request.method == "GET":
            fid = m.group(1)
            if fid in self.folders and not self.folders[fid].get("trashed"):
                return httpx.Response(200, json=self.folders[fid])
            if fid in self.files and not self.files[fid].get("trashed"):
                entry = self.files[fid]
                if (qs.get("alt") or [""])[0] == "media":
                    self.download_calls.append(fid)
                    return httpx.Response(200, content=entry["_bytes"])
                return httpx.Response(200, json={k: v for k, v in entry.items() if k != "_bytes"})
            return httpx.Response(404, json={"error": {"message": "Not found"}})

        return httpx.Response(
            404,
            json={"error": {"message": f"Unhandled {request.method} {path}"}},
        )


def _schema_yaml(schema_name: str, title: str, cls_name: str, domain: str = "finance") -> str:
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
        "  doc_tor_domains:\n"
        f"    - api_name: {domain}\n"
        f"      display_name: {domain}\n"
        "slots:\n"
        "  id:\n"
        "    identifier: true\n"
        "    range: string\n"
        "  name:\n"
        "    range: string\n"
        "classes:\n"
        f"  {cls_name}:\n"
        f"    description: {title}\n"
        "    slots:\n"
        "      - id\n"
        "      - name\n"
    )


def _data_yaml(schema_name: str, entity_name: str, cls_name: str) -> str:
    return (
        f"schema_id: https://doc-tor.local/schemas/{schema_name}\n"
        "entities:\n"
        f"  - id: ent_{entity_name.lower()}\n"
        f"    name: {entity_name}\n"
        f"    type: {cls_name}\n"
        "stateful_links: []\n"
        "rules: []\n"
        "constraints: []\n"
    )


def _bundle_yaml(schema_name: str, cls_name: str, entity_name: str) -> str:
    return (
        f"id: https://doc-tor.local/schemas/{schema_name}\n"
        f"name: {schema_name}\n"
        "prefixes:\n"
        "  linkml: https://w3id.org/linkml/\n"
        "  doc_tor: https://doc-tor.local/ontology/\n"
        "classes:\n"
        f"  {cls_name}:\n"
        f"    description: {cls_name} bundle class\n"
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
    return kb


# ---------------------------------------------------------------------------
# Task 1: Zero hardcoded default Drive folder names/paths
# ---------------------------------------------------------------------------


def test_no_hardcoded_default_drive_folder_names(tmp_path: Path) -> None:
    assert not hasattr(drive_protocol, "DEFAULT_DRIVE_FOLDER_NAME")

    mock = _MockDriveV3()
    prov = GoogleDriveRestProvider(access_token=mock.token, transport=mock.transport())
    with pytest.raises(ValueError, match="folder name is required"):
        prov.ensure_root_folder("")
    with pytest.raises(ValueError, match="folder name is required"):
        prov.ensure_root_folder("   ")
    prov.close()

    kb = _make_kb(tmp_path, name="zero_default")
    try:
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )
        # Blank folder_name with mode='create' raises ValueError and creates zero Drive folders
        with pytest.raises(ValueError, match="folder name is required"):
            kb.drive.setup_user_storage(access_token=mock.token, mode="create", folder_name="")
        assert len(mock.folders) == 1  # Only initial root fixture

        # ensure_watch_for_folder falls back to folder_id, never a hardcoded inbox name
        w = kb.drive.ensure_watch_for_folder("1ExplicitUserFolder99", folder_name="")
        assert w.name == "1ExplicitUserFolder99"
        assert "doc-tor-inbox" not in w.name
        assert "doc-tor-storage" not in w.name

        # ensure_default_watch_from_settings does nothing when env var is unset
        assert kb.drive.ensure_default_watch_from_settings() is None

        # When DOC_TOR_DRIVE_FOLDER_REF is explicitly set, watch name is derived from path/ref
        explicit_dir = tmp_path / "custom_env_folder"
        explicit_dir.mkdir()
        kb.settings.drive_folder_ref = str(explicit_dir)
        seeded = kb.drive.ensure_default_watch_from_settings()
        assert seeded is not None
        assert seeded.name == "custom_env_folder"

        # create_watch derives fallback name from folder_ref without hardcoded 'Drive Sync'
        w2 = kb.drive.create_watch(name="", folder_ref="1AnotherDriveId_12345678")
        assert w2.name == "1AnotherDriveId_12345678"
    finally:
        kb.close()


def test_save_to_drive_distinguishes_401_auth_and_400_missing_folder(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        # Missing OAuth token -> HTTP 401 drive_auth_required
        r_no_tok = client.post(
            "/api/v1/documents/ingest",
            json={"title": "Doc", "content": "Hello", "save_to_drive": True},
        )
        assert r_no_tok.status_code == 401
        assert r_no_tok.json()["detail"]["code"] == "drive_auth_required"

        # Has OAuth token, missing folder_id -> HTTP 400 drive_folder_not_configured
        tok_hdr = {"X-DocTor-Drive-Token": "ya29.valid-token"}
        r_no_folder_text = client.post(
            "/api/v1/documents/ingest",
            headers=tok_hdr,
            json={"title": "Doc", "content": "Hello", "save_to_drive": True},
        )
        assert r_no_folder_text.status_code == 400
        assert r_no_folder_text.json()["detail"]["code"] == "drive_folder_not_configured"

        r_no_folder_url = client.post(
            "/api/v1/documents/ingest-url",
            headers=tok_hdr,
            json={"url": "https://example.com/post", "save_to_drive": True},
        )
        assert r_no_folder_url.status_code == 400
        assert r_no_folder_url.json()["detail"]["code"] == "drive_folder_not_configured"

        r_no_folder_upload = client.post(
            "/api/v1/documents/upload",
            headers=tok_hdr,
            files={"file": ("note.md", b"# Note\n", "text/markdown")},
            data={"save_to_drive": "true"},
        )
        assert r_no_folder_upload.status_code == 400
        assert r_no_folder_upload.json()["detail"]["code"] == "drive_folder_not_configured"


# ---------------------------------------------------------------------------
# Task 2: UTF-8 Filename Sanitization & Temp-File Staging -> Drive Upload -> Cleanup
# ---------------------------------------------------------------------------


def test_sanitize_utf8_filename_long_cjk_and_staging_cleanup(tmp_path: Path) -> None:
    # 200 CJK chars = 600 UTF-8 bytes
    long_cjk_title = "企业级动态本体建模与合规治理架构深度指南" * 10
    safe_md = sanitize_utf8_filename(long_cjk_title, ext=".md")
    assert safe_md.endswith(".md")
    assert len(safe_md.encode("utf-8")) <= 200

    # Must be writable on real Linux filesystem without OSError(ENAMETOOLONG)
    stage_base = tmp_path / "stage_unit"
    stage_dir, staged_path = stage_bytes_to_temp_file(
        safe_md,
        b"# Long CJK Test\n",
        temp_base_dir=stage_base,
    )
    assert stage_dir.is_dir()
    if os.name != "nt":
        assert stat.S_IMODE(stage_dir.stat().st_mode) == 0o700
    assert staged_path.is_file()
    assert staged_path.read_bytes() == b"# Long CJK Test\n"

    cleanup_staged_temp_file(stage_dir, staged_path)
    assert not staged_path.exists()
    assert not stage_dir.exists()
    assert list(stage_base.iterdir()) == []

    # Path traversal and illegal chars stripped safely
    safe_evil = sanitize_utf8_filename("../../evil:path*name?.txt", ext="")
    assert "/" not in safe_evil and "\\" not in safe_evil and ".." not in safe_evil
    assert safe_evil.endswith(".txt")


def test_stage_temp_file_and_upload_to_drive_deletes_temp_on_success_and_failure(
    tmp_path: Path,
) -> None:
    mock = _MockDriveV3()
    kb = _make_kb(tmp_path, name="staging_kb")
    stage_base = tmp_path / "staging_root"
    try:
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )

        # Blank folder_id rejected before staging anything
        with pytest.raises(ValueError, match="folder_id"):
            kb.drive.stage_temp_file_and_upload_to_drive(
                access_token=mock.token,
                folder_id="",
                filename="doc.md",
                data=b"hello",
                temp_base_dir=stage_base,
            )
        assert not stage_base.exists()

        # 1. Success path: verify temp file exists on disk during upload and is deleted afterward
        observed: dict[str, Any] = {}

        def _capture_staged(staged_path: Path) -> None:
            observed["exists_during_upload"] = staged_path.is_file()
            observed["bytes_during_upload"] = staged_path.read_bytes()
            observed["staged_path"] = staged_path
            observed["stage_dir"] = staged_path.parent
            observed["dir_mode"] = stat.S_IMODE(staged_path.parent.stat().st_mode)

        payload = "# 架构规范\n\nGateway 延迟 <= 100ms。\n".encode()
        remote, watch = kb.drive.stage_temp_file_and_upload_to_drive(
            access_token=mock.token,
            folder_id=mock.root_id,
            folder_name="UserSyncVault",
            filename="架构规范.md",
            data=payload,
            temp_base_dir=stage_base,
            on_staged=_capture_staged,
        )
        assert observed["exists_during_upload"] is True
        assert observed["bytes_during_upload"] == payload
        if os.name != "nt":
            assert observed["dir_mode"] == 0o700
        # Temp file and temp directory MUST be deleted immediately after Drive upload succeeds
        assert not observed["staged_path"].exists()
        assert not observed["stage_dir"].exists()
        assert list(stage_base.iterdir()) == []

        assert remote.remote_file_id in mock.files
        assert watch.resolved_folder_id == mock.root_id
        assert mock.upload_requests[-1]["mime_type"] == "text/markdown; charset=utf-8"
        assert mock.upload_requests[-1]["bytes"] == payload

        # 2. Failure path (HTTP 500): temp file and dir MUST still be cleaned up (zero leak)
        mock.fail_upload_status = 500
        failed_observed: dict[str, Any] = {}

        def _capture_failed(staged_path: Path) -> None:
            failed_observed["exists_before_fail"] = staged_path.is_file()
            failed_observed["staged_path"] = staged_path
            failed_observed["stage_dir"] = staged_path.parent

        with pytest.raises(DriveSyncError, match="HTTP 500"):
            kb.drive.stage_temp_file_and_upload_to_drive(
                access_token=mock.token,
                folder_id=mock.root_id,
                folder_name="UserSyncVault",
                filename="fail_test.md",
                data=b"# Should not leak\n",
                temp_base_dir=stage_base,
                on_staged=_capture_failed,
            )
        assert failed_observed["exists_before_fail"] is True
        assert not failed_observed["staged_path"].exists()
        assert not failed_observed["stage_dir"].exists()
        assert list(stage_base.iterdir()) == []
    finally:
        kb.close()


def test_ingest_url_and_long_cjk_title_preserve_canonical_markdown_headers(tmp_path: Path) -> None:
    mock = _MockDriveV3()
    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    # 150 CJK chars = 450 UTF-8 bytes
    long_cjk_title = "深度解析：多智能体知识图谱与实时链接本体同步设计实践" * 6

    with TestClient(app) as client:
        kb = app.state.kb
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )
        kb.url_loader.fetch = lambda url: (  # type: ignore[method-assign]
            long_cjk_title,
            "Jina raw body without H1 heading or Source bullet.\n\nGateway must enforce TLS 1.3.",
            {"author": "@donny", "source_type": "x_article"},
        )

        headers = {
            "X-DocTor-Drive-Token": mock.token,
            "X-DocTor-Drive-Folder-Id": mock.root_id,
            "X-DocTor-Drive-Folder-Name": "UserSyncVault",
        }
        r = client.post(
            "/api/v1/documents/ingest-url",
            headers=headers,
            json={
                "url": "https://x.com/donny/status/1234567890",
                "save_to_drive": True,
                "compile_wiki": False,
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["drive_sync"]["uploaded"] is True
        assert body["drive_sync"]["temp_file_deleted"] is True
        assert body["drive_sync"]["folder_id"] == mock.root_id
        assert body["drive_sync"]["folder_name"] == "UserSyncVault"
        uploaded_name = body["drive_sync"]["filename"]
        assert uploaded_name.endswith(".md")
        assert len(uploaded_name.encode("utf-8")) <= 200

        last_upload = mock.upload_requests[-1]
        assert last_upload["mime_type"] == "text/markdown; charset=utf-8"
        uploaded_md = last_upload["bytes"].decode("utf-8")
        assert f"# {long_cjk_title}" in uploaded_md
        assert "- Source: [https://x.com/donny/status/1234567890]" in uploaded_md
        assert "- Author: @donny" in uploaded_md


# ---------------------------------------------------------------------------
# Task 3: Google Drive API LinkML Pull/Sync (Paired + Standalone) & Cold Start
# ---------------------------------------------------------------------------


def test_drive_api_list_and_sync_linkml_paired_and_standalone(tmp_path: Path) -> None:
    mock = _MockDriveV3()
    mock.add_folder("sub_linkml", "LinkML")

    # 1. Paired source + LinkML schema & data
    mock.add_file("src_pay", "payment.md", b"# Payment Spec\n", mime_type="text/markdown")
    mock.add_file(
        "art_pay_s",
        "payment.schema.linkml.yaml",
        _schema_yaml("payment_spec", "Payment Spec", "PaymentService").encode("utf-8"),
        parent_id="sub_linkml",
    )
    mock.add_file(
        "art_pay_d",
        "payment.data.yaml",
        _data_yaml("payment_spec", "StripeGateway", "PaymentService").encode("utf-8"),
        parent_id="sub_linkml",
    )

    # 2. Standalone schema-only inside LinkML/ (no matching source doc)
    mock.add_file(
        "art_bank",
        "banking_ontology.linkml.yaml",
        _schema_yaml("banking_ontology", "Banking Ontology", "BankAccount").encode("utf-8"),
        parent_id="sub_linkml",
    )

    # 3. Standalone paired schema + data in root (no source doc)
    mock.add_file(
        "art_credit_s",
        "credit.schema.linkml.yaml",
        _schema_yaml("credit_policy", "Credit Policy", "CreditPolicy").encode("utf-8"),
    )
    mock.add_file(
        "art_credit_d",
        "credit.data.yaml",
        _data_yaml("credit_policy", "MortgageRule", "CreditPolicy").encode("utf-8"),
    )

    # 4. Standalone single-file bundle in root (plain .yaml filename detected via sniff)
    mock.add_file(
        "art_orders_bundle",
        "orders_bundle.yaml",
        _bundle_yaml("orders_bundle", "OrderService", "CheckoutAPI").encode("utf-8"),
    )

    # 5. Plain non-LinkML config YAML (must NOT be listed or synced as LinkML)
    mock.add_file(
        "plain_cfg",
        "app_config.yaml",
        b"service: web\nport: 8080\n",
    )

    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm = _SpyFailLLM()
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )

        # Without configured folder -> HTTP 400 drive_folder_not_configured
        r_unconf_list = client.get("/api/v1/drive/linkml/files")
        assert r_unconf_list.status_code == 400
        assert r_unconf_list.json()["detail"]["code"] == "drive_folder_not_configured"

        r_unconf_sync = client.post("/api/v1/drive/linkml/sync", json={})
        assert r_unconf_sync.status_code == 400
        assert r_unconf_sync.json()["detail"]["code"] == "drive_folder_not_configured"

        headers = {
            "X-DocTor-Drive-Token": mock.token,
            "X-DocTor-Drive-Folder-Id": mock.root_id,
            "X-DocTor-Drive-Folder-Name": "UserSyncVault",
        }

        # 1. List LinkML files before sync
        r_list1 = client.get("/api/v1/drive/linkml/files", headers=headers)
        assert r_list1.status_code == 200, r_list1.text
        list1 = r_list1.json()
        assert list1["folder_id"] == mock.root_id
        assert list1["folder_name"] == "UserSyncVault"
        assert list1["total_count"] == 6
        assert list1["imported_count"] == 0
        assert list1["pending_count"] == 6
        by_fid = {f["file_id"]: f for f in list1["files"]}
        assert "plain_cfg" not in by_fid
        assert by_fid["art_pay_s"]["mode"] == "paired"
        assert by_fid["art_pay_s"]["paired_source_name"] == "payment.md"
        assert by_fid["art_pay_s"]["paired_source_file_id"] == "src_pay"
        assert by_fid["art_bank"]["mode"] == "standalone"
        assert by_fid["art_bank"]["paired_source_name"] is None
        assert by_fid["art_credit_s"]["mode"] == "standalone"
        assert by_fid["art_orders_bundle"]["mode"] == "standalone"
        assert by_fid["art_orders_bundle"]["kind"] == "linkml_bundle"

        # 2. Sync LinkML from Google Drive API (zero LLM calls!)
        r_sync1 = client.post("/api/v1/drive/linkml/sync", headers=headers, json={})
        assert r_sync1.status_code == 200, r_sync1.text
        sync1 = r_sync1.json()
        assert sync1["folder_id"] == mock.root_id
        assert sync1["folder_name"] == "UserSyncVault"
        assert sync1["discovered_count"] == 6
        assert sync1["imported_count"] == 4
        assert sync1["unchanged_count"] == 0
        assert sync1["failed_count"] == 0
        assert sync1["errors"] == []

        type_names = {t.name for t in kb.graph_store.list_types()}
        assert {"PaymentService", "BankAccount", "CreditPolicy", "OrderService"}.issubset(
            type_names
        )
        entity_names = {e.name for e in kb.graph_store.list_entities()}
        assert {"StripeGateway", "MortgageRule", "CheckoutAPI"}.issubset(entity_names)

        # Verify raw LinkML YAML persisted in document_linkml_packages & provenance metadata stored
        for item_res in sync1["results"]:
            doc_id = item_res["document_id"]
            assert doc_id
            pkg = kb.db.get_document_linkml_package(doc_id)
            assert pkg is not None
            doc = kb.db.get_document(doc_id)
            assert doc is not None
            assert doc.metadata["source_drive_file_id"]
            assert doc.metadata["drive_rel_path"]
            assert doc.metadata["drive_watch_id"] == sync1["watch_id"]

        # 3. List LinkML files after sync -> all 6 imported
        r_list2 = client.get("/api/v1/drive/linkml/files", headers=headers)
        assert r_list2.status_code == 200
        list2 = r_list2.json()
        assert list2["imported_count"] == 6
        assert list2["pending_count"] == 0
        assert all(f["import_status"] == "imported" and f["document_id"] for f in list2["files"])

        # 4. Idempotent second sync -> 0 imported, 4 unchanged, 0 extra downloads
        downloads_before = len(mock.download_calls)
        rev_before = kb.graph_store.get_ontology_revision()
        r_sync2 = client.post("/api/v1/drive/linkml/sync", headers=headers, json={})
        assert r_sync2.status_code == 200
        sync2 = r_sync2.json()
        assert sync2["imported_count"] == 0
        assert sync2["unchanged_count"] == 4
        assert sync2["failed_count"] == 0
        assert len(mock.download_calls) == downloads_before
        assert kb.graph_store.get_ontology_revision() == rev_before

        # 5. Update remote standalone schema -> list shows 'updated' and sync re-imports only it
        mock.add_file(
            "art_bank",
            "banking_ontology.linkml.yaml",
            _schema_yaml("banking_ontology", "Banking Ontology v2", "SavingsAccount").encode(
                "utf-8"
            ),
            parent_id="sub_linkml",
            checksum="md5-art_bank-v2",
            modified_time="2027-01-01T07:00:00Z",
        )
        r_list3 = client.get("/api/v1/drive/linkml/files", headers=headers)
        assert r_list3.status_code == 200
        list3 = r_list3.json()
        by_fid3 = {f["file_id"]: f for f in list3["files"]}
        assert by_fid3["art_bank"]["import_status"] == "updated"
        assert list3["pending_count"] == 1
        assert list3["imported_count"] == 5

        r_sync3 = client.post("/api/v1/drive/linkml/sync", headers=headers, json={})
        assert r_sync3.status_code == 200
        sync3 = r_sync3.json()
        assert sync3["imported_count"] == 1
        assert sync3["unchanged_count"] == 3
        assert "SavingsAccount" in {t.name for t in kb.graph_store.list_types()}

        # 6. Targeted file_ids + force_reimport=True syncs only selected file
        r_sync_one = client.post(
            "/api/v1/drive/linkml/sync",
            headers=headers,
            json={"file_ids": ["art_bank"], "force_reimport": True},
        )
        assert r_sync_one.status_code == 200
        sync_one = r_sync_one.json()
        assert sync_one["discovered_count"] == 1
        assert sync_one["imported_count"] == 1
        assert sync_one["unchanged_count"] == 0


def test_scan_stage3_auto_imports_standalone_linkml_and_process_restores_watch(
    tmp_path: Path,
) -> None:
    # 1. Verify scan() Stage 3 auto-imports standalone LinkML while keeping linkml_artifact role
    drive_dir = tmp_path / "standalone_scan_dir"
    (drive_dir / "LinkML").mkdir(parents=True)
    (drive_dir / "LinkML" / "governance.linkml.yaml").write_text(
        _schema_yaml("gov_model", "Governance Model", "GovernancePolicy"),
        encoding="utf-8",
    )
    (drive_dir / "standalone_pair.schema.linkml.yaml").write_text(
        _schema_yaml("pair_model", "Pair Model", "RiskControl"),
        encoding="utf-8",
    )
    (drive_dir / "standalone_pair.data.yaml").write_text(
        _data_yaml("pair_model", "AMLCheck", "RiskControl"),
        encoding="utf-8",
    )

    kb = _make_kb(tmp_path, name="scan_standalone")
    kb.llm = _SpyFailLLM()
    try:
        watch = kb.drive.create_watch(
            name="Standalone Scan",
            folder_ref=str(drive_dir),
            provider="local_mirror",
        )
        res1 = kb.drive.scan(watch_id=watch.id)
        assert res1["auto_imported_count"] == 2
        assert res1["auto_import_failed_count"] == 0
        assert res1["status_counts"]["pending_total"] == 0
        assert res1["status_counts"]["linkml_artifacts"] == 3
        assert kb.drive.list_items(watch_id=watch.id) == []

        art_items = kb.drive.list_items(watch_id=watch.id, status="linkml_artifact")
        assert len(art_items) == 3
        assert all(it.file_role == "linkml_artifact" for it in art_items)
        assert all(it.sync_status == DriveItemStatus.LINKML_ARTIFACT.value for it in art_items)
        assert all(it.document_id for it in art_items)

        assert {"GovernancePolicy", "RiskControl"}.issubset(
            {t.name for t in kb.graph_store.list_types()}
        )
        assert "AMLCheck" in {e.name for e in kb.graph_store.list_entities()}

        # Second scan is completely idempotent
        res2 = kb.drive.scan(watch_id=watch.id)
        assert res2["auto_imported_count"] == 0
    finally:
        kb.close()

    # 2. Verify POST /api/v1/drive/process restores watch from X-DocTor-Drive-Folder-Id header
    app = create_app(
        Settings(
            data_dir=tmp_path / "cold_data",
            wiki_dir=tmp_path / "cold_wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        headers = {
            "X-DocTor-Drive-Token": "ya29.cold-start",
            "X-DocTor-Drive-Folder-Id": "1ColdStartFolder_001",
            "X-DocTor-Drive-Folder-Name": "ColdVault",
        }
        r_proc = client.post(
            "/api/v1/drive/process",
            headers=headers,
            json={"watch_id": "stale-watch-id", "wait": True},
        )
        assert r_proc.status_code == 200
        watches = app.state.kb.drive.list_watches()
        assert len(watches) == 1
        assert watches[0].resolved_folder_id == "1ColdStartFolder_001"
        assert watches[0].name == "ColdVault"
        assert r_proc.json()["watch_id"] == watches[0].id


def test_drive_sync_linkml_accepts_optional_data_yaml(tmp_path: Path) -> None:
    drive_dir = tmp_path / "imp_drive"
    linkml_dir = drive_dir / "LinkML"
    linkml_dir.mkdir(parents=True)
    (linkml_dir / "schema_only_api.linkml.yaml").write_text(
        _schema_yaml("schema_only_api", "Schema Only API", "LedgerEntry"),
        encoding="utf-8",
    )
    app = create_app(
        Settings(
            data_dir=tmp_path / "imp_data",
            wiki_dir=tmp_path / "imp_wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
            drive_auto_poll_enabled=False,
        )
    )
    with TestClient(app) as client:
        kb = app.state.kb
        kb.llm = _SpyFailLLM()
        watch = client.post(
            "/api/v1/drive/watches",
            json={
                "name": "Schema Only Mirror",
                "folder_ref": str(drive_dir),
                "provider": "local_mirror",
                "compile_wiki": False,
            },
        )
        assert watch.status_code == 200, watch.text
        watch_id = watch.json()["id"]
        r = client.post(
            "/api/v1/drive/linkml/sync",
            json={"watch_id": watch_id, "include_subfolders": True},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["imported_count"] == 1
        assert body["failed_count"] == 0
        assert "LedgerEntry" in {t.name for t in kb.graph_store.list_types()}

