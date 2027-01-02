"""Tests for pluggable Google Drive folder providers and provider resolution factory."""

from __future__ import annotations

import builtins
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from doc_tor.config import Settings
from doc_tor.models.drive import DriveRemoteFile
from doc_tor.storage.drive_providers import (
    FOLDER_MIME,
    GDriveCliFolderProvider,
    GoogleDriveRestProvider,
    LocalMirrorDriveProvider,
    infer_drive_item_format,
    resolve_drive_provider,
    resolve_effective_filename,
)
from doc_tor.storage.gdrive import DriveSyncError

ROOT_FOLDER_ID = "1RootDriveFolderId00001"
SUB_Q4_ID = "1SubFolder2026Q4Id00002"
SUB_REG_ID = "1SubFolderRegId00000003"
SUB_GIT_ID = "1HiddenGitFolderId00004"


def _build_mock_drive_transport(
    *,
    expected_bearer: str | None = "ya29.test-token",
    expected_api_key: str | None = None,
    markdown_export_fail_status: int | None = None,
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """Create a deterministic in-memory Google Drive REST v3 + OAuth2 mock transport."""
    recorded: list[httpx.Request] = []
    uploaded_files: list[dict[str, Any]] = []
    created_folders: dict[tuple[str, str], str] = {}

    folder_tree: dict[str, list[dict[str, Any]]] = {
        ROOT_FOLDER_ID: [
            {
                "id": "file-root-readme",
                "name": "Architecture_Overview.md",
                "mimeType": "text/markdown",
                "size": "128",
                "md5Checksum": "md5-arch-001",
                "modifiedTime": "2026-12-28T09:00:00Z",
                "version": "3",
                "webViewLink": "https://drive.google.com/file/d/file-root-readme/view",
            },
            {
                "id": "file-junk-office",
                "name": "~$Draft_Memo.docx",
                "mimeType": (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                ),
                "size": "162",
                "md5Checksum": "md5-junk-1",
                "modifiedTime": "2026-12-28T09:01:00Z",
            },
            {
                "id": "file-junk-ds",
                "name": ".DS_Store",
                "mimeType": "application/octet-stream",
                "size": "6148",
            },
            {
                "id": "file-unsupported-png",
                "name": "banner.png",
                "mimeType": "image/png",
                "size": "4096",
            },
            {
                "id": SUB_GIT_ID,
                "name": ".git",
                "mimeType": FOLDER_MIME,
            },
            {
                "id": SUB_Q4_ID,
                "name": "2026-Q4",
                "mimeType": FOLDER_MIME,
            },
        ],
        SUB_Q4_ID: [
            {
                "id": "file-hsbc-pdf",
                "name": "HSBC_Pillar3.pdf",
                "mimeType": "application/pdf",
                "size": "2048",
                "md5Checksum": "md5-hsbc-pdf",
                "modifiedTime": "2026-12-29T08:30:00Z",
                "version": "7",
            },
            {
                "id": "gdoc-risk-memo",
                "name": "Q4 Risk Committee Memo",
                "mimeType": "application/vnd.google-apps.document",
                "size": "0",
                "modifiedTime": "2026-12-29T10:15:00Z",
                "version": "12",
            },
            {
                "id": "gsheet-kpi",
                "name": "Capital_Ratios.csv",
                "mimeType": "application/vnd.google-apps.spreadsheet",
                "modifiedTime": "2026-12-29T11:00:00Z",
                "version": "5",
            },
            {
                "id": "gslides-deck",
                "name": "Board Briefing",
                "mimeType": "application/vnd.google-apps.presentation",
                "modifiedTime": "2026-12-29T11:30:00Z",
                "version": "2",
            },
            {
                "id": SUB_REG_ID,
                "name": "Regulatory",
                "mimeType": FOLDER_MIME,
            },
        ],
        SUB_REG_ID: [
            {
                "id": "file-basel-yaml",
                "name": "basel_rules.yaml",
                "mimeType": "application/x-yaml",
                "size": "512",
                "sha256Checksum": "sha256-basel-yaml",
                "modifiedTime": "2026-12-29T12:00:00Z",
            },
            # Deliberate cycle back to ROOT_FOLDER_ID to verify cycle guard
            {
                "id": ROOT_FOLDER_ID,
                "name": "LoopBackRoot",
                "mimeType": FOLDER_MIME,
            },
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        path = request.url.path
        params = dict(request.url.params)

        if path == "/token" and request.method == "POST":
            form = parse_qs(request.content.decode("utf-8"))
            grant_type = form.get("grant_type", [""])[0]
            if grant_type == "refresh_token":
                if (
                    form.get("refresh_token") == ["refresh-ok"]
                    and form.get("client_id") == ["cid-123"]
                    and form.get("client_secret") == ["csec-456"]
                ):
                    return httpx.Response(
                        200,
                        json={"access_token": "ya29.refreshed-token", "expires_in": 3600},
                    )
                return httpx.Response(
                    400,
                    json={"error": "invalid_grant", "error_description": "Bad refresh token"},
                )
            if grant_type == "urn:ietf:params:oauth:grant-type:jwt-bearer":
                assertion = form.get("assertion", [""])[0]
                if len(assertion.split(".")) == 3:
                    return httpx.Response(
                        200,
                        json={"access_token": "ya29.sa-jwt-token", "expires_in": 3600},
                    )
                return httpx.Response(400, json={"error": "invalid_assertion"})

        # Verify expected auth on Drive API calls
        if (
            expected_bearer is not None
            and request.headers.get("Authorization") != f"Bearer {expected_bearer}"
        ):
            return httpx.Response(
                401,
                json={"error": {"code": 401, "message": "Invalid Credentials"}},
            )
        if expected_api_key is not None and params.get("key") != expected_api_key:
            return httpx.Response(
                403,
                json={"error": {"code": 403, "message": "Missing or invalid API key"}},
            )

        # Multipart upload endpoint
        if path == "/upload/drive/v3/files" and request.method == "POST":
            assert params.get("uploadType") == "multipart"
            assert params.get("supportsAllDrives") == "true"
            content_type = request.headers.get("Content-Type", "")
            assert content_type.startswith("multipart/related; boundary=")
            boundary = content_type.split("boundary=", 1)[1].strip()
            parts = request.content.split(f"--{boundary}".encode())
            meta_part = parts[1].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n")
            data_part = parts[2].split(b"\r\n\r\n", 1)[1][:-2]  # strip trailing \r\n
            meta = json.loads(meta_part.decode("utf-8"))
            new_id = f"uploaded-{len(uploaded_files) + 1}"
            record = {
                "id": new_id,
                "name": meta["name"],
                "parents": meta.get("parents", []),
                "md5Checksum": hashlib.md5(data_part).hexdigest(),
                "size": str(len(data_part)),
                "modifiedTime": "2026-12-29T15:00:00Z",
                "version": "1",
            }
            uploaded_files.append({**record, "raw_bytes": data_part})
            return httpx.Response(200, json=record)

        # Create folder endpoint
        if path == "/drive/v3/files" and request.method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            assert body["mimeType"] == FOLDER_MIME
            parent_id = body["parents"][0]
            name = body["name"]
            fid = f"created-folder-{len(created_folders) + 1}"
            created_folders[(parent_id, name)] = fid
            return httpx.Response(200, json={"id": fid, "name": name, "mimeType": FOLDER_MIME})

        # Folder metadata endpoint
        if path == f"/drive/v3/files/{ROOT_FOLDER_ID}" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": ROOT_FOLDER_ID,
                    "name": "Risk Knowledge Inbox",
                    "mimeType": FOLDER_MIME,
                    "webViewLink": f"https://drive.google.com/drive/folders/{ROOT_FOLDER_ID}",
                },
            )

        # Export Google Workspace file
        if path.startswith("/drive/v3/files/") and path.endswith("/export"):
            file_id = path.split("/")[4]
            export_mime = params.get("mimeType", "")
            if file_id == "gdoc-risk-memo":
                if export_mime == "text/markdown":
                    if markdown_export_fail_status is not None:
                        return httpx.Response(
                            markdown_export_fail_status,
                            json={"error": {"message": "Markdown export disabled on domain"}},
                        )
                    return httpx.Response(200, content=b"# Q4 Risk Memo\n\nCET1 ratio >= 13.5%.")
                if export_mime == "text/plain":
                    return httpx.Response(200, content=b"Q4 Risk Memo (plain fallback)")
            if file_id == "gsheet-kpi" and export_mime == "text/csv":
                return httpx.Response(200, content=b"bank,cet1\nHSBC,14.8\n")
            if file_id == "gslides-deck" and export_mime == "text/plain":
                return httpx.Response(200, content=b"Slide 1: Capital adequacy overview")
            return httpx.Response(404, json={"error": {"message": "Export target not found"}})

        # Binary media download
        if path.startswith("/drive/v3/files/") and params.get("alt") == "media":
            file_id = path.split("/")[4]
            if file_id == "file-hsbc-pdf":
                return httpx.Response(200, content=b"%PDF-1.7 HSBC Pillar 3 mock bytes")
            return httpx.Response(404, json={"error": {"message": "File not found"}})

        # files.list endpoint (supports pagination + name lookup + parent subfolder lookup)
        if path == "/drive/v3/files" and request.method == "GET":
            assert params.get("supportsAllDrives") == "true"
            assert params.get("includeItemsFromAllDrives") == "true"
            q = params.get("q", "")

            if "name = 'Risk Knowledge Inbox'" in q and FOLDER_MIME in q:
                return httpx.Response(
                    200,
                    json={
                        "files": [
                            {
                                "id": ROOT_FOLDER_ID,
                                "name": "Risk Knowledge Inbox",
                                "mimeType": FOLDER_MIME,
                            }
                        ]
                    },
                )

            # Subfolder lookup during upload_file
            for (parent_id, sub_name), fid in created_folders.items():
                if f"'{parent_id}' in parents" in q and f"name = '{sub_name}'" in q:
                    return httpx.Response(200, json={"files": [{"id": fid, "name": sub_name}]})
            if "name =" in q and "in parents" in q:
                return httpx.Response(200, json={"files": []})

            for folder_id, items in folder_tree.items():
                if f"'{folder_id}' in parents" in q:
                    page_size = int(params.get("pageSize", "100"))
                    offset = int(params.get("pageToken", "0") or "0")
                    slice_items = items[offset : offset + page_size]
                    next_offset = offset + page_size
                    payload: dict[str, Any] = {"files": slice_items}
                    if next_offset < len(items):
                        payload["nextPageToken"] = str(next_offset)
                    return httpx.Response(200, json=payload)

            return httpx.Response(200, json={"files": []})

        return httpx.Response(404, json={"error": {"message": f"Unhandled route {path}"}})

    return httpx.MockTransport(handler), recorded


def test_google_drive_rest_provider_pagination_subfolders_export_and_upload() -> None:
    transport, _ = _build_mock_drive_transport()
    # page_size=2 forces multi-page nextPageToken pagination across ROOT and SUB_Q4
    provider = GoogleDriveRestProvider(
        access_token="ya29.test-token",
        transport=transport,
        page_size=2,
    )

    folder_url = f"https://drive.google.com/drive/u/0/folders/{ROOT_FOLDER_ID}?usp=sharing"
    conn = provider.check_connection(folder_url)
    assert conn["ok"] is True
    assert conn["provider"] == "drive_api"
    assert conn["resolved_folder_id"] == ROOT_FOLDER_ID
    assert conn["folder_name"] == "Risk Knowledge Inbox"
    assert conn["sample_file_count"] >= 1

    resolved_id, canonical_url, files = provider.list_files(folder_url, include_subfolders=True)
    assert resolved_id == ROOT_FOLDER_ID
    assert canonical_url == f"https://drive.google.com/drive/folders/{ROOT_FOLDER_ID}"

    by_rel = {item.rel_path: item for item in files}
    assert set(by_rel.keys()) == {
        "2026-Q4/Board Briefing",
        "2026-Q4/Capital_Ratios.csv",
        "2026-Q4/HSBC_Pillar3.pdf",
        "2026-Q4/Q4 Risk Committee Memo",
        "2026-Q4/Regulatory/basel_rules.yaml",
        "Architecture_Overview.md",
    }

    # Verify subfolder tags & checksum formats
    pdf_item = by_rel["2026-Q4/HSBC_Pillar3.pdf"]
    assert pdf_item.subfolder_tags == ["2026-Q4"]
    assert pdf_item.checksum == "md5-hsbc-pdf"
    assert pdf_item.is_google_workspace_doc is False
    assert infer_drive_item_format(pdf_item) == "pdf"

    yaml_item = by_rel["2026-Q4/Regulatory/basel_rules.yaml"]
    assert yaml_item.subfolder_tags == ["2026-Q4", "Regulatory"]
    assert yaml_item.checksum == "sha256-basel-yaml"
    assert infer_drive_item_format(yaml_item) == "yaml"

    gdoc_item = by_rel["2026-Q4/Q4 Risk Committee Memo"]
    assert gdoc_item.is_google_workspace_doc is True
    assert gdoc_item.export_mime_type == "text/markdown"
    assert gdoc_item.export_extension == ".md"
    assert gdoc_item.checksum == "mtime:2026-12-29T10:15:00Z:0"
    assert infer_drive_item_format(gdoc_item) == "markdown"

    # Binary PDF download
    pdf_bytes, pdf_name = provider.download_file(pdf_item)
    assert pdf_name == "HSBC_Pillar3.pdf"
    assert pdf_bytes.startswith(b"%PDF-1.7")

    # Native Google Docs -> .md export
    md_bytes, md_name = provider.download_file(gdoc_item)
    assert md_name == "Q4 Risk Committee Memo.md"
    assert b"CET1 ratio >= 13.5%" in md_bytes

    # Native Google Sheets -> .csv export (does not duplicate .csv suffix!)
    gsheet_item = by_rel["2026-Q4/Capital_Ratios.csv"]
    csv_bytes, csv_name = provider.download_file(gsheet_item)
    assert csv_name == "Capital_Ratios.csv"
    assert csv_bytes == b"bank,cet1\nHSBC,14.8\n"

    # Native Google Slides -> .txt export
    gslides_item = by_rel["2026-Q4/Board Briefing"]
    txt_bytes, txt_name = provider.download_file(gslides_item)
    assert txt_name == "Board Briefing.txt"
    assert b"Slide 1" in txt_bytes

    # Non-recursive listing + extension filtering
    _, _, top_only = provider.list_files(folder_url, include_subfolders=False)
    assert [f.rel_path for f in top_only] == ["Architecture_Overview.md"]

    _, _, filtered_md_pdf = provider.list_files(
        "Risk Knowledge Inbox",
        include_subfolders=True,
        allowed_extensions=["pdf", ".md"],
    )
    assert [f.rel_path for f in filtered_md_pdf] == [
        "2026-Q4/HSBC_Pillar3.pdf",
        "2026-Q4/Q4 Risk Committee Memo",
        "Architecture_Overview.md",
    ]

    # Multipart upload with nested rel_subdir
    uploaded = provider.upload_file(
        folder_url,
        "Stress_Test_2026.pdf",
        b"%PDF-1.7 stress test payload",
        rel_subdir="2026-Q4/Uploads",
    )
    assert uploaded.remote_file_id == "uploaded-1"
    assert uploaded.name == "Stress_Test_2026.pdf"
    assert uploaded.rel_path == "2026-Q4/Uploads/Stress_Test_2026.pdf"
    assert uploaded.subfolder_tags == ["2026-Q4", "Uploads"]
    assert uploaded.size_bytes == len(b"%PDF-1.7 stress test payload")
    assert uploaded.checksum == hashlib.md5(b"%PDF-1.7 stress test payload").hexdigest()


def test_google_drive_rest_provider_markdown_to_plaintext_export_fallback() -> None:
    transport, requests = _build_mock_drive_transport(markdown_export_fail_status=400)
    provider = GoogleDriveRestProvider(access_token="ya29.test-token", transport=transport)

    gdoc = DriveRemoteFile(
        remote_file_id="gdoc-risk-memo",
        name="Q4 Risk Committee Memo",
        rel_path="Q4 Risk Committee Memo",
        mime_type="application/vnd.google-apps.document",
        is_google_workspace_doc=True,
        export_mime_type="text/markdown",
        export_extension=".md",
    )
    content, eff_name = provider.download_file(gdoc)
    assert eff_name == "Q4 Risk Committee Memo.md"
    assert content == b"Q4 Risk Memo (plain fallback)"
    export_mimes = [
        req.url.params.get("mimeType") for req in requests if req.url.path.endswith("/export")
    ]
    assert export_mimes == ["text/markdown", "text/plain"]


def test_google_drive_rest_provider_oauth_refresh_token_and_api_key_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. OAuth2 refresh_token exchange & caching
    refresh_transport, refresh_reqs = _build_mock_drive_transport(
        expected_bearer="ya29.refreshed-token"
    )
    oauth_provider = GoogleDriveRestProvider(
        refresh_token="refresh-ok",
        client_id="cid-123",
        client_secret="csec-456",
        transport=refresh_transport,
    )
    _, _, files_first = oauth_provider.list_files(ROOT_FOLDER_ID, include_subfolders=False)
    _, _, files_second = oauth_provider.list_files(ROOT_FOLDER_ID, include_subfolders=False)
    assert len(files_first) == 1
    assert len(files_second) == 1
    token_calls = [r for r in refresh_reqs if r.url.path == "/token"]
    assert len(token_calls) == 1  # Cached across consecutive API calls!

    # 2. Public shared folder via api_key (?key=...)
    key_transport, key_reqs = _build_mock_drive_transport(
        expected_bearer=None,
        expected_api_key="AIzaSyPublicDemoKey",
    )
    public_provider = GoogleDriveRestProvider(
        api_key="AIzaSyPublicDemoKey",
        transport=key_transport,
    )
    conn = public_provider.check_connection(ROOT_FOLDER_ID)
    assert conn["ok"] is True
    _, _, pub_files = public_provider.list_files(ROOT_FOLDER_ID)
    assert len(pub_files) == 6
    assert all(r.url.params.get("key") == "AIzaSyPublicDemoKey" for r in key_reqs)
    assert all("Authorization" not in r.headers for r in key_reqs)

    # Read-only api_key must reject upload_file cleanly
    with pytest.raises(DriveSyncError, match="API Key"):
        public_provider.upload_file(ROOT_FOLDER_ID, "note.md", b"# Note")

    # 3. Service Account JSON auth (both clear error without cryptography & mocked RS256 exchange)
    sa_file = tmp_path / "service-account.json"
    sa_file.write_text(
        json.dumps(
            {
                "client_email": "bot@doc-tor.iam.gserviceaccount.com",
                "private_key": "-----BEGIN PRIVATE KEY-----\nMOCK\n-----END PRIVATE KEY-----",
                "private_key_id": "kid-001",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )
    sa_transport, _ = _build_mock_drive_transport(expected_bearer="ya29.sa-jwt-token")
    sa_provider = GoogleDriveRestProvider(
        service_account_file=sa_file,
        transport=sa_transport,
    )
    # 核心依赖 PyJWT[crypto] 已包含 cryptography；拦截导入以覆盖缺失提示分支（不受用例顺序影响）。
    orig_import = builtins.__import__

    def _block_cryptography(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "cryptography" or name.startswith("cryptography."):
            raise ImportError("No module named 'cryptography'")
        return orig_import(name, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(builtins, "__import__", _block_cryptography)
        with pytest.raises(DriveSyncError, match="cryptography"):
            sa_provider.check_connection(ROOT_FOLDER_ID, raise_on_error=True)

    monkeypatch.setattr(
        "doc_tor.storage.drive_providers._sign_rs256",
        lambda signing_input, pem: b"fake-rs256-signature",
    )
    sa_conn = sa_provider.check_connection(ROOT_FOLDER_ID)
    assert sa_conn["ok"] is True


def test_local_mirror_drive_provider_discovery_checksum_filtering_and_upload(
    tmp_path: Path,
) -> None:
    mirror = tmp_path / "google_drive_mirror"
    (mirror / "2026-Q4").mkdir(parents=True)
    (mirror / ".git").mkdir()
    (mirror / ".doc-tor").mkdir()

    report_md = mirror / "2026-Q4" / "pillar3_summary.md"
    report_md.write_text("# Pillar 3\n\nInitial version.", encoding="utf-8")
    (mirror / "root_guide.txt").write_text("Root level note", encoding="utf-8")

    # Junk & hidden files that must be ignored
    (mirror / "2026-Q4" / "~$draft.docx").write_bytes(b"office temp lock")
    (mirror / ".DS_Store").write_bytes(b"macos metadata")
    (mirror / "Thumbs.db").write_bytes(b"windows thumb cache")
    (mirror / "incomplete.pdf.crdownload").write_bytes(b"partial")
    (mirror / "download.part").write_bytes(b"partial")
    (mirror / "scratch.tmp").write_bytes(b"tmp")
    (mirror / "sync_lock.txt").write_bytes(b"")  # zero-byte lock artifact
    (mirror / ".git" / "README.md").write_text("hidden git file", encoding="utf-8")
    (mirror / ".doc-tor" / "state.json").write_text("{}", encoding="utf-8")

    provider = LocalMirrorDriveProvider()
    conn = provider.check_connection(str(mirror))
    assert conn["ok"] is True
    assert conn["provider"] == "local_mirror"
    assert conn["sample_file_count"] == 2

    resolved_root, folder_url, files = provider.list_files(str(mirror))
    assert resolved_root == str(mirror.resolve())
    assert folder_url.startswith("file://")
    assert [f.rel_path for f in files] == [
        "2026-Q4/pillar3_summary.md",
        "root_guide.txt",
    ]

    item_v1 = files[0]
    expected_sha1 = hashlib.sha1(str(mirror.resolve()).encode("utf-8")).hexdigest()
    assert item_v1.remote_file_id == f"local:{expected_sha1}:2026-Q4/pillar3_summary.md"
    assert item_v1.subfolder_tags == ["2026-Q4"]
    assert len(item_v1.checksum) == 64

    raw_bytes, eff_name = provider.download_file(item_v1, folder_ref=str(mirror))
    assert eff_name == "pillar3_summary.md"
    assert b"Initial version." in raw_bytes

    # Editing the file changes SHA-256 checksum while preserving stable remote_file_id
    report_md.write_text("# Pillar 3\n\nUpdated CET1 = 14.9%.", encoding="utf-8")
    _, _, files_v2 = provider.list_files(str(mirror))
    item_v2 = files_v2[0]
    assert item_v2.remote_file_id == item_v1.remote_file_id
    assert item_v2.checksum != item_v1.checksum

    # upload_file creates missing nested subdirectories and returns normalized metadata
    uploaded = provider.upload_file(
        str(mirror),
        "risk_metrics.csv",
        b"metric,value\nlcr,138\n",
        rel_subdir="2026-Q4/Tables",
    )
    assert uploaded.rel_path == "2026-Q4/Tables/risk_metrics.csv"
    assert uploaded.subfolder_tags == ["2026-Q4", "Tables"]
    assert (mirror / "2026-Q4" / "Tables" / "risk_metrics.csv").is_file()

    # Path traversal must be rejected
    with pytest.raises(DriveSyncError):
        provider.upload_file(str(mirror), "escape.md", b"bad", rel_subdir="../outside")

    missing_conn = provider.check_connection(str(tmp_path / "does_not_exist"))
    assert missing_conn["ok"] is False


def test_gdrive_cli_folder_provider_recursive_list_download_export_and_upload() -> None:
    commands: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        args = cmd[1:]
        if args[:3] == ["readonly", "search", "--name-exact"]:
            payload = [
                {
                    "id": ROOT_FOLDER_ID,
                    "name": args[3],
                    "mimeType": FOLDER_MIME,
                }
            ]
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

        if args[:2] == ["readonly", "ls"]:
            folder_id = args[2]
            if folder_id == ROOT_FOLDER_ID:
                payload = [
                    {
                        "id": "cli-doc-1",
                        "name": "Policy_Summary.pdf",
                        "mimeType": "application/pdf",
                        "size": "1024",
                        "md5Checksum": "cli-md5-1",
                        "modifiedTime": "2026-12-29T09:00:00Z",
                    },
                    {
                        "id": "~$ignored",
                        "name": "~$temp.docx",
                        "mimeType": "application/octet-stream",
                        "size": "10",
                    },
                    {
                        "id": SUB_Q4_ID,
                        "name": "2026-Q4",
                        "mimeType": FOLDER_MIME,
                    },
                ]
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
            if folder_id == SUB_Q4_ID:
                payload = [
                    {
                        "id": "cli-gdoc-2",
                        "name": "Governance Charter",
                        "mimeType": "application/vnd.google-apps.document",
                        "modifiedTime": "2026-12-29T10:00:00Z",
                    }
                ]
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

        if args[:2] == ["readonly", "download"]:
            out_idx = args.index("--out") + 1
            Path(args[out_idx]).write_bytes(b"%PDF-1.7 CLI downloaded PDF")
            return subprocess.CompletedProcess(cmd, 0, stdout="Downloaded\n", stderr="")

        if args[:2] == ["readonly", "export"]:
            assert "--out" not in args
            assert args[4:6] == ["--format", "md"]
            Path(args[3]).write_bytes(b"# Governance Charter\n\nExported via CLI")
            return subprocess.CompletedProcess(cmd, 0, stdout="Exported\n", stderr="")

        if args[:2] == ["mutate", "mkdir"]:
            name = args[2]
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=f"Created folder '{name}' (ID: mkdir-{name})\n",
                stderr="",
            )

        if args[:2] == ["mutate", "upload"]:
            local_file = Path(args[2])
            assert local_file.is_file()
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=f"Uploaded {local_file.name} (ID: cli-uploaded-99)\n",
                stderr="",
            )

        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=f"Unexpected: {args}")

    provider = GDriveCliFolderProvider(runner=fake_runner)
    conn = provider.check_connection("Policy Drive Root")
    assert conn["ok"] is True
    assert conn["provider"] == "gdrive_cli"
    assert conn["resolved_folder_id"] == ROOT_FOLDER_ID

    resolved_id, _, items = provider.list_files(
        f"https://drive.google.com/drive/folders/{ROOT_FOLDER_ID}"
    )
    assert resolved_id == ROOT_FOLDER_ID
    assert [f.rel_path for f in items] == [
        "2026-Q4/Governance Charter",
        "Policy_Summary.pdf",
    ]

    gdoc_item, pdf_item = items[0], items[1]
    assert gdoc_item.subfolder_tags == ["2026-Q4"]
    assert gdoc_item.is_google_workspace_doc is True

    dl_pdf, pdf_name = provider.download_file(pdf_item)
    assert pdf_name == "Policy_Summary.pdf"
    assert dl_pdf == b"%PDF-1.7 CLI downloaded PDF"

    dl_md, md_name = provider.download_file(gdoc_item)
    assert md_name == "Governance Charter.md"
    assert b"Governance Charter" in dl_md

    uploaded = provider.upload_file(
        ROOT_FOLDER_ID,
        "new_controls.md",
        b"# Controls\n",
        rel_subdir="2026-Q4/Uploads",
    )
    assert uploaded.remote_file_id == "cli-uploaded-99"
    assert uploaded.rel_path == "2026-Q4/Uploads/new_controls.md"
    assert uploaded.subfolder_tags == ["2026-Q4", "Uploads"]


def test_resolve_drive_provider_factory_and_unconfigured_guidance(tmp_path: Path) -> None:
    empty_settings = Settings(data_dir=tmp_path / "kb")
    local_dir = tmp_path / "watched_inbox"
    local_dir.mkdir()

    # 1. Auto resolves local path or existing directory to LocalMirrorDriveProvider
    p_local = resolve_drive_provider("auto", empty_settings, folder_ref=str(local_dir))
    assert isinstance(p_local, LocalMirrorDriveProvider)

    # 2. Auto with API key / token / transport resolves to GoogleDriveRestProvider
    api_settings = Settings(data_dir=tmp_path / "kb2", drive_api_key="AIzaSyKey")
    p_api = resolve_drive_provider(
        "auto",
        api_settings,
        folder_ref=f"https://drive.google.com/drive/folders/{ROOT_FOLDER_ID}",
    )
    assert isinstance(p_api, GoogleDriveRestProvider)

    # 3. Auto with cli_runner resolves to GDriveCliFolderProvider when no API creds are set
    def noop_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

    p_cli = resolve_drive_provider(
        "auto",
        empty_settings,
        folder_ref=ROOT_FOLDER_ID,
        cli_runner=noop_runner,
    )
    assert isinstance(p_cli, GDriveCliFolderProvider)

    # 4. Auto fallback on Google Drive URL without credentials returns GoogleDriveRestProvider
    #    with crystal-clear bilingual Chinese/English diagnostic message on check_connection
    p_fallback = resolve_drive_provider(
        "auto",
        empty_settings,
        folder_ref=f"https://drive.google.com/drive/folders/{ROOT_FOLDER_ID}",
    )
    assert isinstance(p_fallback, GoogleDriveRestProvider)
    diag = p_fallback.check_connection(f"https://drive.google.com/drive/folders/{ROOT_FOLDER_ID}")
    assert diag["ok"] is False
    assert "DOC_TOR_DRIVE_API_KEY" in diag["message"]
    assert "未配置 Google Drive 访问凭据" in diag["message"]

    # Verify resolve_effective_filename avoids double suffixes
    already_md = DriveRemoteFile(
        remote_file_id="g1",
        name="Spec.MD",
        rel_path="Spec.MD",
        mime_type="application/vnd.google-apps.document",
        is_google_workspace_doc=True,
        export_extension=".md",
    )
    assert resolve_effective_filename(already_md) == "Spec.MD"


def test_export_403_fallback_token_401_remint_cli_retry_and_local_traversal(
    tmp_path: Path,
) -> None:
    # 1. HTTP 403 on text/markdown export falls back to text/plain
    transport_403, _ = _build_mock_drive_transport(markdown_export_fail_status=403)
    rest_403 = GoogleDriveRestProvider(
        access_token="ya29.test-token",
        transport=transport_403,
    )
    gdoc = DriveRemoteFile(
        remote_file_id="gdoc-risk-memo",
        name="Q4 Risk Committee Memo",
        rel_path="Q4 Risk Committee Memo",
        mime_type="application/vnd.google-apps.document",
        is_google_workspace_doc=True,
        export_mime_type="text/markdown",
        export_extension=".md",
    )
    data_403, name_403 = rest_403.download_file(gdoc)
    assert name_403 == "Q4 Risk Committee Memo.md"
    assert data_403 == b"Q4 Risk Memo (plain fallback)"

    # 2. HTTP 401 with cached refresh_token automatically re-mints token once and succeeds
    minted_count = 0

    def remint_handler(request: httpx.Request) -> httpx.Response:
        nonlocal minted_count
        if request.url.path == "/token":
            minted_count += 1
            return httpx.Response(
                200,
                json={"access_token": f"ya29.mint-{minted_count}", "expires_in": 3600},
            )
        # Only accept the second minted token to simulate spontaneous server-side revocation
        if request.headers.get("Authorization") != "Bearer ya29.mint-2":
            return httpx.Response(401, json={"error": {"message": "Token revoked"}})
        return httpx.Response(200, json={"files": []})

    remint_provider = GoogleDriveRestProvider(
        refresh_token="refresh-ok",
        client_id="cid-123",
        client_secret="csec-456",
        transport=httpx.MockTransport(remint_handler),
    )
    _, _, empty_items = remint_provider.list_files(ROOT_FOLDER_ID, include_subfolders=False)
    assert empty_items == []
    assert minted_count == 2

    # 3. GDriveCliFolderProvider retries transient RATE_LIMIT_EXCEEDED errors
    attempts = 0

    def flaky_cli(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="Error 429: RATE_LIMIT_EXCEEDED",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

    cli_provider = GDriveCliFolderProvider(runner=flaky_cli, max_retries=3)
    _, _, cli_items = cli_provider.list_files(ROOT_FOLDER_ID)
    assert cli_items == []
    assert attempts == 2

    # 4. LocalMirrorDriveProvider download without folder_ref (via file://) & traversal block
    watch_dir = tmp_path / "mirror_sec"
    watch_dir.mkdir()
    secret = tmp_path / "outside_secret.md"
    secret.write_text("top secret", encoding="utf-8")
    valid_doc = watch_dir / "inside.md"
    valid_doc.write_text("# Inside", encoding="utf-8")

    local_p = LocalMirrorDriveProvider()
    _, _, local_files = local_p.list_files(str(watch_dir))
    assert len(local_files) == 1
    body, fname = local_p.download_file(local_files[0])  # folder_ref omitted -> file:// URI
    assert fname == "inside.md"
    assert body == b"# Inside"

    evil_item = DriveRemoteFile(
        remote_file_id="local:evil",
        name="outside_secret.md",
        rel_path="../outside_secret.md",
    )
    with pytest.raises(DriveSyncError, match="Unsafe relative path"):
        local_p.download_file(evil_item, folder_ref=str(watch_dir))

