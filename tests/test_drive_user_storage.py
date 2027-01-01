"""End-to-end tests for per-user Google Drive REST API v3 persistent storage lifecycle."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.storage.gdrive import FOLDER_MIME


class _MockGoogleDriveV3:
    """In-memory Google Drive REST API v3 simulator for httpx.MockTransport."""

    def __init__(self, expected_token: str = "ya29.test-user-token") -> None:
        self.expected_token = expected_token
        self.folders: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self._seq = 0
        self.calls: list[tuple[str, str]] = []

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"1DocTor_{prefix}_{self._seq:012d}"

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, str(request.url)))
        auth = request.headers.get("authorization", "")
        if auth != f"Bearer {self.expected_token}":
            return httpx.Response(
                401,
                json={"error": {"code": 401, "message": "Invalid Credentials"}},
            )

        parsed = urlparse(str(request.url))
        path = parsed.path
        qs = parse_qs(parsed.query)

        # GET /drive/v3/about
        if request.method == "GET" and path.endswith("/drive/v3/about"):
            return httpx.Response(
                200,
                json={
                    "user": {
                        "displayName": "Donny Zhang",
                        "emailAddress": "donny@example.com",
                        "photoLink": "https://example.com/avatar.png",
                    },
                    "storageQuota": {
                        "limit": str(30 * 1024**4),
                        "usage": str(12 * 1024**3),
                        "usageInDrive": str(10 * 1024**3),
                        "usageInDriveTrash": "0",
                    },
                },
            )

        # POST /upload/drive/v3/files (multipart upload)
        if request.method == "POST" and "/upload/drive/v3/files" in path:
            ct = request.headers.get("content-type", "")
            match = re.search(r"boundary=([^\s;]+)", ct)
            assert match is not None
            boundary = match.group(1).encode("ascii")
            parts = request.content.split(b"--" + boundary)
            meta_raw = parts[1].split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            media_raw = parts[2].split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            meta = json.loads(meta_raw.decode("utf-8"))
            fid = self._next_id("file")
            parent_id = (meta.get("parents") or ["root"])[0]
            name = meta["name"]
            entry = {
                "id": fid,
                "name": name,
                "mimeType": "text/markdown" if name.endswith(".md") else "text/plain",
                "parents": [parent_id],
                "size": str(len(media_raw)),
                "md5Checksum": f"md5-{fid}-{len(media_raw)}",
                "modifiedTime": "2026-12-30T10:00:00Z",
                "version": "1",
                "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
                "trashed": False,
                "_bytes": media_raw,
            }
            self.files[fid] = entry
            return httpx.Response(200, json={k: v for k, v in entry.items() if k != "_bytes"})

        # POST /drive/v3/files (create folder)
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

        # GET /drive/v3/files (search/list)
        if request.method == "GET" and path.endswith("/drive/v3/files"):
            q = (qs.get("q") or [""])[0]
            results: list[dict[str, Any]] = []
            if FOLDER_MIME in q:
                name_match = re.search(r"name = '([^']+)'", q)
                target_name = name_match.group(1) if name_match else None
                for folder in self.folders.values():
                    if folder.get("trashed"):
                        continue
                    if target_name is None or folder["name"] == target_name:
                        results.append(folder)
            else:
                parent_match = re.search(r"'([^']+)' in parents", q)
                parent_id = parent_match.group(1) if parent_match else ""
                name_match = re.search(r"name = '([^']+)'", q)
                target_name = name_match.group(1) if name_match else None
                for f in self.files.values():
                    if f.get("trashed"):
                        continue
                    if parent_id in (f.get("parents") or []):
                        if target_name is not None and f["name"] != target_name:
                            continue
                        results.append({k: v for k, v in f.items() if k != "_bytes"})
            return httpx.Response(200, json={"files": results})

        # PATCH /upload/drive/v3/files/{file_id} (in-place media update)
        upload_patch_match = re.search(r"/upload/drive/v3/files/([^/]+)$", path)
        if request.method == "PATCH" and upload_patch_match:
            fid = upload_patch_match.group(1)
            if fid not in self.files:
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            entry = self.files[fid]
            entry["_bytes"] = request.content
            entry["size"] = str(len(request.content))
            entry["md5Checksum"] = f"md5-{fid}-{len(request.content)}"
            entry["modifiedTime"] = "2026-12-30T10:05:00Z"
            return httpx.Response(200, json={k: v for k, v in entry.items() if k != "_bytes"})

        # /drive/v3/files/{file_id}
        file_match = re.search(r"/drive/v3/files/([^/]+)$", path)
        if file_match:
            fid = file_match.group(1)
            if request.method == "GET":
                if fid in self.folders and not self.folders[fid].get("trashed"):
                    return httpx.Response(200, json=self.folders[fid])
                if fid in self.files and not self.files[fid].get("trashed"):
                    entry = self.files[fid]
                    if (qs.get("alt") or [""])[0] == "media":
                        return httpx.Response(200, content=entry["_bytes"])
                    return httpx.Response(
                        200,
                        json={k: v for k, v in entry.items() if k != "_bytes"},
                    )
                return httpx.Response(404, json={"error": {"message": "File not found"}})

            if request.method == "PATCH":
                if fid not in self.files:
                    return httpx.Response(404, json={"error": {"message": "File not found"}})
                body = json.loads(request.content.decode("utf-8"))
                entry = self.files[fid]
                if "name" in body:
                    entry["name"] = body["name"]
                if "trashed" in body:
                    entry["trashed"] = bool(body["trashed"])
                return httpx.Response(
                    200,
                    json={k: v for k, v in entry.items() if k != "_bytes"},
                )

            if request.method == "DELETE":
                self.files.pop(fid, None)
                return httpx.Response(204)

        return httpx.Response(
            404,
            json={"error": {"message": f"Unhandled {request.method} {path}"}},
        )


@pytest.fixture
def drive_env(tmp_path: Path):
    mock_drive = _MockGoogleDriveV3()
    settings = Settings(
        data_dir=tmp_path / "data",
        wiki_dir=tmp_path / "wiki",
        drive_auto_poll_enabled=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock_drive.transport(),
        )
        kb.drive._resolve_provider = lambda provider, st, folder_ref="", **_kw: (
            GoogleDriveRestProvider(
                access_token=mock_drive.expected_token,
                transport=mock_drive.transport(),
            )
        )
        yield client, mock_drive


def test_user_drive_storage_onboarding_upload_download_rename_trash_and_sync(drive_env) -> None:
    client, mock_drive = drive_env
    headers = {"X-DocTor-Drive-Token": mock_drive.expected_token}

    # 1. Missing token -> 401
    r_unauth = client.get("/api/v1/drive/storage/about")
    assert r_unauth.status_code == 401

    # 2. Query Google Drive quota via REST API v3
    r_about = client.get("/api/v1/drive/storage/about", headers=headers)
    assert r_about.status_code == 200
    about = r_about.json()
    assert about["user"]["email"] == "donny@example.com"
    assert about["quota"]["limit_bytes"] == 30 * 1024**4

    # 3. Setup with mode='create' and blank folder_name MUST fail with HTTP 400 (no default folder)
    r_blank_create = client.post(
        "/api/v1/drive/storage/setup",
        headers=headers,
        json={"mode": "create"},
    )
    assert r_blank_create.status_code == 400
    assert len(mock_drive.folders) == 0

    # Default mode is 'bind' and blank folder_ref MUST fail with HTTP 400
    r_blank_bind = client.post(
        "/api/v1/drive/storage/setup",
        headers=headers,
        json={},
    )
    assert r_blank_bind.status_code == 400
    assert len(mock_drive.folders) == 0

    # Explicit user-named folder creation succeeds
    custom_folder_name = "my-knowledge-vault"
    r_setup = client.post(
        "/api/v1/drive/storage/setup",
        headers=headers,
        json={"mode": "create", "folder_name": custom_folder_name},
    )
    assert r_setup.status_code == 200
    setup = r_setup.json()
    assert setup["created"] is True
    folder_id = setup["folder_id"]
    assert setup["folder_name"] == custom_folder_name
    assert setup["watch_id"]

    # Second setup call reuses existing folder (idempotent)
    r_setup2 = client.post(
        "/api/v1/drive/storage/setup",
        headers=headers,
        json={"mode": "create", "folder_name": custom_folder_name},
    )
    assert r_setup2.status_code == 200
    assert r_setup2.json()["created"] is False
    assert r_setup2.json()["folder_id"] == folder_id

    # 4. Upload file -> staged to temp file, uploaded to user's Drive folder via API + ingested
    drive_headers = {
        **headers,
        "X-DocTor-Drive-Folder-Id": folder_id,
        "X-DocTor-Drive-Folder-Name": custom_folder_name,
    }
    md_bytes = (
        b"# Treasury Policy 2026\n\n"
        b"TreasuryService must maintain LiquidityRatio >= 120%.\n"
    )
    r_up = client.post(
        "/api/v1/documents/upload",
        headers=drive_headers,
        files={"file": ("treasury_policy.md", md_bytes, "text/markdown")},
        data={"tags": "finance,policy", "save_to_drive": "true"},
    )
    assert r_up.status_code == 200
    up_res = r_up.json()
    doc_id = up_res["document_id"]
    drive_file_id = up_res["drive_file"]["remote_file_id"]
    assert drive_file_id in mock_drive.files
    assert mock_drive.files[drive_file_id]["_bytes"] == md_bytes
    assert up_res["drive_sync"] == {
        "uploaded": True,
        "folder_id": folder_id,
        "folder_name": custom_folder_name,
        "file_id": drive_file_id,
        "filename": "treasury_policy.md",
        "temp_file_deleted": True,
    }

    # Verify stored document metadata points to Google Drive
    doc_detail = client.get(f"/api/v1/documents/{doc_id}").json()
    assert doc_detail["metadata"]["storage_backend"] == "google_drive_api"
    assert doc_detail["metadata"]["drive_file_id"] == drive_file_id
    assert doc_detail["metadata"]["drive_folder_id"] == folder_id
    assert "finance" in doc_detail["metadata"]["tags"]

    # 5. Paste text ingest -> canonical Markdown staged & persisted to Google Drive folder via API
    r_txt = client.post(
        "/api/v1/documents/ingest",
        headers=drive_headers,
        json={
            "title": "Risk Note Q4",
            "content": "RiskEngine must block orders exceeding 50000 USD.",
            "tags": ["risk"],
            "save_to_drive": True,
        },
    )
    assert r_txt.status_code == 200
    txt_res = r_txt.json()
    txt_drive_id = txt_res["drive_file"]["remote_file_id"]
    assert mock_drive.files[txt_drive_id]["name"] == "Risk Note Q4.md"
    assert mock_drive.files[txt_drive_id]["_bytes"].decode("utf-8").startswith("# Risk Note Q4\n")
    assert txt_res["drive_sync"]["uploaded"] is True
    assert txt_res["drive_sync"]["temp_file_deleted"] is True
    assert txt_res["drive_sync"]["folder_id"] == folder_id

    # 6. List user storage files -> both files visible & linked to KB docs
    r_list = client.get(
        "/api/v1/drive/storage/files",
        headers=headers,
        params={"folder_id": folder_id},
    )
    assert r_list.status_code == 200
    listed = r_list.json()
    assert listed["total"] == 2
    assert listed["indexed_count"] == 2

    # 7. Sync immediately -> idempotent (0 pending_new, 2 unchanged)
    r_sync = client.post(
        "/api/v1/drive/storage/sync",
        headers=headers,
        json={"folder_id": folder_id, "auto_process": True, "wait": True},
    )
    assert r_sync.status_code == 200
    sync_res = r_sync.json()
    assert sync_res["pending_new"] == 0
    assert sync_res["unchanged"] == 2

    # 8. Download original bytes directly from Google Drive API via doc endpoint
    r_dl = client.get(f"/api/v1/documents/{doc_id}/drive-download", headers=headers)
    assert r_dl.status_code == 200
    assert r_dl.content == md_bytes

    # 9. Rename document -> syncs filename to Google Drive via PATCH
    r_patch = client.patch(
        f"/api/v1/documents/{doc_id}",
        headers=headers,
        json={"title": "Treasury Policy 2026 Revised"},
    )
    assert r_patch.status_code == 200
    assert mock_drive.files[drive_file_id]["name"] == "Treasury Policy 2026 Revised.md"

    # 10. Delete document with delete_from_drive=true -> trashes Drive file via API
    r_del = client.delete(
        f"/api/v1/documents/{doc_id}",
        headers=headers,
        params={"delete_from_drive": "true"},
    )
    assert r_del.status_code == 200
    assert r_del.json()["drive_trashed"] is True
    assert mock_drive.files[drive_file_id]["trashed"] is True

    # 11. Simulate external/cold-start file sitting in user's Drive -> sync restores & indexes it
    ext_id = "file_external_01"
    mock_drive.files[ext_id] = {
        "id": ext_id,
        "name": "cold_start_restore.md",
        "mimeType": "text/markdown",
        "parents": [folder_id],
        "size": "48",
        "md5Checksum": "md5-ext-01",
        "modifiedTime": "2026-12-30T11:00:00Z",
        "version": "1",
        "webViewLink": f"https://drive.google.com/file/d/{ext_id}/view",
        "trashed": False,
        "_bytes": b"# Cold Start Restore\nGateway must use OAuth2.\n",
    }
    r_restore = client.post(
        "/api/v1/drive/storage/sync",
        headers=headers,
        json={"folder_id": folder_id, "auto_process": True, "wait": True},
    )
    assert r_restore.status_code == 200
    assert r_restore.json()["pending_new"] == 1
    assert r_restore.json()["auto_job"]["completed_items"] == 1
