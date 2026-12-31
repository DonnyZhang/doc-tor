"""Comprehensive tests for Issues #28, #29, and #30.

Covers:
- #30: Hiding ``task-list.json`` / ``task_list.json`` across providers, scan, storage list, and CLI.
- #29: Defensive ``task-list.json`` parsing, actual file completion detection, hiding standalone
  ``LinkML/`` subfolder files, parallel-array alignment, artifact inline preview/download across
  providers, and strict ownership / traversal guards.
- #28: Optional ``folder_id`` fallback to headers, cold-start watch auto-restore from headers,
  and idempotent ``create_watch()`` dedup.
"""

from __future__ import annotations

import json
import re
import subprocess
import unicodedata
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
    TASK_LIST_FILENAME,
    is_handoff_control_file,
    is_task_list_file,
)
from doc_tor.drive.task_list import match_task_entry, parse_task_list_bytes
from doc_tor.models.drive import DriveItemStatus, DriveRemoteFile
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.drive_providers import (
    DriveAuthError,
    GDriveCliFolderProvider,
    GoogleDriveRestProvider,
    LocalMirrorDriveProvider,
)
from doc_tor.storage.gdrive import FOLDER_MIME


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


def _make_app(tmp_path: Path):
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
    """Minimal Drive v3 mock for folders, LinkML/ subdirs, task-list.json, and auth errors."""

    def __init__(
        self,
        *,
        token: str = "ya29.valid-token",
        root_id: str = "1DriveRootFolder_000001",
    ) -> None:
        self.token = token
        self.root_id = root_id
        self.folders: dict[str, dict[str, Any]] = {
            root_id: {
                "id": root_id,
                "name": "My Docs",
                "mimeType": FOLDER_MIME,
                "webViewLink": f"https://drive.google.com/drive/folders/{root_id}",
                "trashed": False,
            }
        }
        self.files: dict[str, dict[str, Any]] = {}
        self.force_status_for_name: dict[str, int] = {}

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
        modified_time: str = "2026-12-30T10:00:00Z",
    ) -> None:
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "mimeType": mime_type,
            "parents": [parent_id or self.root_id],
            "size": str(len(content)),
            "md5Checksum": f"md5-{file_id}",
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

        if request.method == "GET" and path.endswith("/drive/v3/files"):
            q = (qs.get("q") or [""])[0]
            parent_match = re.search(r"'([^']+)' in parents", q)
            parent_id = parent_match.group(1) if parent_match else ""
            name_match = re.search(r"name = '([^']+)'", q)
            target_name = name_match.group(1) if name_match else None
            if target_name and target_name in self.force_status_for_name:
                code = self.force_status_for_name[target_name]
                return httpx.Response(code, json={"error": {"message": "Forbidden"}})
            items: list[dict[str, Any]] = []
            for fobj in self.folders.values():
                if parent_id in (fobj.get("parents") or []):
                    if target_name and fobj["name"] != target_name:
                        continue
                    items.append(fobj)
            for fobj in self.files.values():
                if parent_id in (fobj.get("parents") or []):
                    if target_name and fobj["name"] != target_name:
                        continue
                    items.append({k: v for k, v in fobj.items() if k != "_bytes"})
            return httpx.Response(200, json={"files": items})

        file_match = re.search(r"/drive/v3/files/([^/]+)$", path)
        if file_match and request.method == "GET":
            fid = file_match.group(1)
            if fid in self.folders:
                return httpx.Response(200, json=self.folders[fid])
            if fid in self.files:
                entry = self.files[fid]
                if entry["name"] in self.force_status_for_name:
                    code = self.force_status_for_name[entry["name"]]
                    return httpx.Response(code, json={"error": {"message": "Auth expired"}})
                if (qs.get("alt") or [""])[0] == "media":
                    return httpx.Response(200, content=entry["_bytes"])
                return httpx.Response(200, json={k: v for k, v in entry.items() if k != "_bytes"})
            return httpx.Response(404, json={"error": {"message": "Not found"}})

        return httpx.Response(404, json={"error": {"message": f"Unhandled {path}"}})


# ---------------------------------------------------------------------------
# #30: task-list.json hiding across protocol, providers, scan, and CLI
# ---------------------------------------------------------------------------


def test_task_list_protocol_helpers() -> None:
    assert TASK_LIST_FILENAME == "task-list.json"
    for candidate in (
        "task-list.json",
        "Task-List.json",
        "task_list.json",
        "sub/dir/TASK-LIST.JSON",
        "a\\b\\task_list.json",
    ):
        assert is_task_list_file(candidate) is True
        assert is_handoff_control_file(candidate) is True

    for non_match in ("my-task-list.json", "task-list.md", "report.json", ""):
        assert is_task_list_file(non_match) is False
        assert is_handoff_control_file(non_match) is False


def test_providers_and_cli_hide_task_list_json(tmp_path: Path) -> None:
    # Local mirror
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    (mirror / "report.md").write_text("# Report\nHello world\n", encoding="utf-8")
    (mirror / "task-list.json").write_text('{"tasks": []}', encoding="utf-8")
    (mirror / "task_list.json").write_text('{"tasks": []}', encoding="utf-8")

    local_prov = LocalMirrorDriveProvider()
    conn = local_prov.check_connection(str(mirror))
    assert conn["ok"] is True
    assert conn["sample_file_count"] == 1
    _, _, listed = local_prov.list_files(str(mirror))
    assert [f.name for f in listed] == ["report.md"]

    # Google Drive REST provider
    mock = _MockDriveTransport()
    mock.add_file("f_doc", "spec.md", b"# Spec")
    mock.add_file("f_tl1", "task-list.json", b"{}", mime_type="application/json")
    mock.add_file("f_tl2", "Task_List.json", b"{}", mime_type="application/json")
    rest_prov = GoogleDriveRestProvider(access_token=mock.token, transport=mock.transport())
    rest_conn = rest_prov.check_connection(mock.root_id)
    assert rest_conn["sample_file_count"] == 1
    _, _, rest_files = rest_prov.list_files(mock.root_id)
    assert [f.name for f in rest_files] == ["spec.md"]

    # gdrive CLI provider (including find_root_file & read_root_file)
    def _runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        if "ls" in cmd:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    [
                        {"id": "c1", "name": "notes.md", "mimeType": "text/markdown", "size": "12"},
                        {
                            "id": "c2",
                            "name": "task-list.json",
                            "mimeType": "application/json",
                            "size": "10",
                        },
                    ]
                ),
                stderr="",
            )
        if "download" in cmd:
            out_idx = cmd.index("--out") + 1
            Path(cmd[out_idx]).write_bytes(b'{"notes.md": "done"}')
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unexpected")

    cli_prov = GDriveCliFolderProvider(runner=_runner)
    assert cli_prov.check_connection(mock.root_id)["sample_file_count"] == 1
    _, _, cli_files = cli_prov.list_files(mock.root_id)
    assert [f.name for f in cli_files] == ["notes.md"]
    meta = cli_prov.find_root_file(mock.root_id, "task-list.json")
    assert meta is not None and meta["file_id"] == "c2"
    loaded = cli_prov.read_root_file(mock.root_id, "task-list.json")
    assert loaded is not None and json.loads(loaded[0].decode("utf-8")) == {"notes.md": "done"}

    # CLI directory sync skips task-list.json and manifest.json
    kb = _make_kb(tmp_path)
    (mirror / "manifest.json").write_text('{"items": []}', encoding="utf-8")
    sync_directory_once(kb, mirror, {}, compile_wiki=False)
    doc_titles = [d.source_path for d in kb.db.list_documents()]
    assert all("task-list.json" not in (p or "") for p in doc_titles)
    assert all("task_list.json" not in (p or "") for p in doc_titles)
    assert all("manifest.json" not in (p or "") for p in doc_titles)
    kb.close()


# ---------------------------------------------------------------------------
# #29: Defensive task-list.json parser & matcher
# ---------------------------------------------------------------------------


def test_parse_task_list_variants_and_resilience() -> None:
    assert parse_task_list_bytes(None) is None
    assert parse_task_list_bytes(b"   ") == []
    assert parse_task_list_bytes(b"{not valid json") is None

    # UTF-8 BOM + dict.tasks list
    bom_payload = "\ufeff" + json.dumps(
        {
            "tasks": [
                {
                    "path": "folder\\报告.pdf",
                    "status": "已完成",
                    "progress": "100%",
                    "result_files": {
                        "schema": "LinkML/报告.schema.linkml.yaml",
                        "data": "LinkML/报告.data.yaml",
                    },
                },
                {
                    "filename": "draft.md",
                    "status": "processing",
                    "progress": 42,
                },
                {
                    "filename": "broken.md",
                    "status": "failed",
                    "error": "Timeout",
                },
                {
                    "filename": "flag_done.md",
                    "completed": True,
                },
            ]
        }
    )
    entries = parse_task_list_bytes(bom_payload.encode("utf-8"))
    assert entries is not None and len(entries) == 4
    assert entries[0].is_completed is True
    assert entries[0].normalized_status == "completed"
    assert entries[0].progress == 100.0
    assert entries[0].output_files == [
        "LinkML/报告.schema.linkml.yaml",
        "LinkML/报告.data.yaml",
    ]
    assert entries[1].normalized_status == "in_progress"
    assert entries[1].progress == 42.0
    assert entries[2].normalized_status == "failed"
    assert entries[2].error == "Timeout"
    assert entries[3].is_completed is True
    assert entries[3].normalized_status == "completed"

    # Bare list
    bare = parse_task_list_bytes(json.dumps([{"file": "a.pdf", "status": "done"}]).encode("utf-8"))
    assert bare is not None and bare[0].is_completed is True

    # Dict map filename -> status string
    mapped = parse_task_list_bytes(
        json.dumps({"version": "1.0", "a.pdf": "已处理", "b.pdf": "pending"}).encode("utf-8")
    )
    assert mapped is not None and len(mapped) == 2
    assert mapped[0].normalized_status == "completed"
    assert mapped[1].normalized_status == "pending"

    # Dict container under "documents"
    docs_dict = parse_task_list_bytes(
        json.dumps({"documents": {"sub/x.pdf": {"status": "succeeded"}}}).encode("utf-8")
    )
    assert docs_dict is not None and docs_dict[0].rel_path == "sub/x.pdf"
    assert docs_dict[0].is_completed is True


def test_match_task_entry_unicode_and_priority() -> None:
    nfc_name = unicodedata.normalize("NFC", "年度报告.pdf")
    nfd_name = unicodedata.normalize("NFD", "年度报告.pdf")
    entries = parse_task_list_bytes(
        json.dumps(
            {
                "tasks": [
                    {"rel_path": f"dir1/{nfd_name}", "status": "done", "doc_id": "doc-1"},
                    {"rel_path": f"dir2/{nfc_name}", "status": "pending", "doc_id": "doc-2"},
                    {"filename": "unique_doc.pdf", "status": "in_progress"},
                    {"doc_id": "remote-xyz", "status": "failed", "error": "boom"},
                ]
            }
        ).encode("utf-8")
    )
    assert entries is not None

    hit1 = match_task_entry(f"dir1/{nfc_name}", nfc_name, "r1", entries)
    assert hit1 is not None and hit1.doc_id == "doc-1"

    hit2 = match_task_entry(f"dir2/{nfd_name}", nfd_name, "r2", entries)
    assert hit2 is not None and hit2.doc_id == "doc-2"

    hit3 = match_task_entry("other/unique_doc.pdf", "unique_doc.pdf", "r3", entries)
    assert hit3 is not None and hit3.normalized_status == "in_progress"

    hit4 = match_task_entry("renamed.pdf", "renamed.pdf", "remote-xyz", entries)
    assert hit4 is not None and hit4.normalized_status == "failed"


# ---------------------------------------------------------------------------
# #29: scan(), parallel-array alignment, mark_linkml_imported_item(), artifact API
# ---------------------------------------------------------------------------


def test_scan_task_list_alignment_and_artifact_roundtrip(tmp_path: Path) -> None:
    watch_dir = tmp_path / "sync_folder"
    linkml_dir = watch_dir / "LinkML"
    linkml_dir.mkdir(parents=True)

    # Doc 1: two artifacts whose rel_path order != remote_id order
    (watch_dir / "alpha.md").write_text("# Alpha", encoding="utf-8")
    (linkml_dir / "alpha.schema.linkml.yaml").write_text("id: s\nclasses: {}\n", encoding="utf-8")
    (linkml_dir / "alpha.data.yaml").write_text("entities: []\n", encoding="utf-8")

    # Doc 2: task-list says completed WITHOUT any actual LinkML file
    (watch_dir / "ghost.md").write_text("# Ghost", encoding="utf-8")

    # Doc 3: task-list says completed WITH explicit non-matching output_files path
    (watch_dir / "custom.md").write_text("# Custom", encoding="utf-8")
    (linkml_dir / "custom_renamed.schema.linkml.yaml").write_text(
        "id: c\nclasses: {}\n", encoding="utf-8"
    )

    # Doc 4: in_progress
    (watch_dir / "wip.md").write_text("# WIP", encoding="utf-8")

    # Write task-list.json
    (watch_dir / "task-list.json").write_text(
        json.dumps(
            {
                "tasks": [
                    {"rel_path": "alpha.md", "status": "completed", "progress": 100},
                    {"rel_path": "ghost.md", "status": "completed", "progress": 100},
                    {
                        "rel_path": "custom.md",
                        "status": "done",
                        "output_files": ["LinkML/custom_renamed.schema.linkml.yaml"],
                    },
                    {"rel_path": "wip.md", "status": "in_progress", "progress": 55},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    kb = _make_kb(tmp_path)
    watch = kb.drive.create_watch(
        name="Local Test",
        folder_ref=str(watch_dir),
        provider="local_mirror",
    )
    res = kb.drive.scan(watch_id=watch.id)
    assert res["errors"] == []

    # Default list hides standalone LinkML/ artifacts and task-list.json
    items = kb.drive.list_items(watch_id=watch.id)
    by_name = {it.name: it for it in items}
    assert set(by_name.keys()) == {"alpha.md", "ghost.md", "custom.md", "wip.md"}

    alpha = by_name["alpha.md"]
    assert alpha.sync_status == DriveItemStatus.LINKML_COMPLETED.value
    assert alpha.is_processed_complete is True
    assert alpha.task_list_status == "completed"
    assert alpha.task_list_progress == 100.0
    assert alpha.extracted_summary == {}  # internal metadata must NOT leak!
    assert len(alpha.linkml_artifacts) == 2
    assert alpha.linkml_artifact_files == [a.rel_path for a in alpha.linkml_artifacts]
    assert alpha.linkml_artifact_remote_ids == [a.remote_file_id for a in alpha.linkml_artifacts]
    assert [a.kind for a in alpha.linkml_artifacts] == ["data", "schema"]

    ghost = by_name["ghost.md"]
    assert ghost.sync_status == DriveItemStatus.PENDING_NEW.value
    assert ghost.task_list_status == "completed"
    assert ghost.is_processed_complete is False
    assert ghost.linkml_artifacts == []

    custom = by_name["custom.md"]
    assert custom.sync_status == DriveItemStatus.LINKML_COMPLETED.value
    assert custom.is_processed_complete is True
    assert custom.linkml_artifact_files == ["LinkML/custom_renamed.schema.linkml.yaml"]

    wip = by_name["wip.md"]
    assert wip.sync_status == DriveItemStatus.PENDING_NEW.value
    assert wip.task_list_status == "in_progress"
    assert wip.task_list_progress == 55.0
    assert wip.is_processed_complete is False

    # Verify corrupt task-list.json does not crash scan
    (watch_dir / "task-list.json").write_text("{corrupt", encoding="utf-8")
    res_corrupt = kb.drive.scan(watch_id=watch.id)
    assert res_corrupt["errors"] == []

    kb.close()


def test_parallel_array_sort_bug_fixed_with_inverted_remote_ids(tmp_path: Path) -> None:
    """Ensure rel_path order and remote_id order stay aligned even when opposite."""
    kb = _make_kb(tmp_path)
    watch = kb.drive.create_watch(
        name="REST Mock",
        folder_ref="1DriveRootFolder_000099",
        provider="drive_api",
    )

    class _StubProvider:
        provider_name = "drive_api"

        def list_files(self, folder_ref, *, include_subfolders=True, allowed_extensions=None):
            return (
                folder_ref,
                f"https://drive.google.com/drive/folders/{folder_ref}",
                [
                    DriveRemoteFile(
                        remote_file_id="src-1",
                        name="report.md",
                        rel_path="report.md",
                        checksum="c-src",
                    ),
                    DriveRemoteFile(
                        remote_file_id="id-a-schema",
                        name="report.schema.linkml.yaml",
                        rel_path="LinkML/report.schema.linkml.yaml",
                        checksum="c-s",
                    ),
                    DriveRemoteFile(
                        remote_file_id="id-z-data",
                        name="report.data.yaml",
                        rel_path="LinkML/report.data.yaml",
                        checksum="c-d",
                    ),
                ],
            )

        def read_root_file(self, folder_ref, filename):
            return None

    kb.drive._resolve_provider = lambda *a, **kw: _StubProvider()
    kb.drive.scan(watch_id=watch.id)

    items = kb.drive.list_items(watch_id=watch.id)
    assert len(items) == 1
    it = items[0]
    # Sorted by rel_path: data comes before schema, so id-z-data MUST precede id-a-schema!
    assert it.linkml_artifact_files == [
        "LinkML/report.data.yaml",
        "LinkML/report.schema.linkml.yaml",
    ]
    assert it.linkml_artifact_remote_ids == ["id-z-data", "id-a-schema"]
    assert [(a.rel_path, a.remote_file_id) for a in it.linkml_artifacts] == [
        ("LinkML/report.data.yaml", "id-z-data"),
        ("LinkML/report.schema.linkml.yaml", "id-a-schema"),
    ]

    # mark_linkml_imported_item keeps alignment intact
    updated = kb.drive.mark_linkml_imported_item(
        document_id="doc-report",
        remote_file_id="src-1",
        artifact_files=["LinkML/report.schema.linkml.yaml"],
    )
    assert updated == 1
    after = kb.drive.list_items(watch_id=watch.id)[0]
    assert after.linkml_artifact_files == [
        "LinkML/report.data.yaml",
        "LinkML/report.schema.linkml.yaml",
    ]
    assert after.linkml_artifact_remote_ids == ["id-z-data", "id-a-schema"]
    kb.close()


def test_storage_files_hides_linkml_and_task_list_and_serves_inline_preview(tmp_path: Path) -> None:
    mock = _MockDriveTransport()
    mock.add_folder("sub_linkml", "LinkML")
    mock.add_file("src_cn", "季度报告.md", "# 季度报告\n内容".encode())
    mock.add_file(
        "art_schema",
        "季度报告.schema.linkml.yaml",
        b"id: q\nclasses:\n  Report: {}\n",
        parent_id="sub_linkml",
        mime_type="application/octet-stream",
    )
    mock.add_file(
        "art_data",
        "季度报告.data.yaml",
        b"entities:\n  - name: Q1\n",
        parent_id="sub_linkml",
        mime_type="application/octet-stream",
    )
    mock.add_file(
        "tl_file",
        "task-list.json",
        json.dumps(
            {
                "tasks": [
                    {
                        "rel_path": "季度报告.md",
                        "status": "completed",
                        "progress": 100,
                    }
                ]
            },
            ensure_ascii=False,
        ).encode("utf-8"),
        mime_type="application/json",
    )

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )
        headers = {
            "X-DocTor-Drive-Token": mock.token,
            "X-DocTor-Drive-Folder-Id": mock.root_id,
            "X-DocTor-Drive-Folder-Name": "My%20Docs",
        }

        # #28: GET /storage/files works with omitted folder_id (falls back to header)
        r = client.get("/api/v1/drive/storage/files", headers=headers)
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1
        assert body["task_list_found"] is True
        assert body["task_list_count"] == 1
        assert body["hidden_artifact_count"] == 2
        assert [f["name"] for f in body["files"]] == ["季度报告.md"]

        src = body["files"][0]
        assert src["sync_status"] == "linkml_completed"
        assert src["is_processed_complete"] is True
        assert src["task_list_status"] == "completed"
        assert src["task_list_progress"] == 100.0
        assert len(src["linkml_artifacts"]) == 2
        assert src["linkml_artifact_remote_ids"] == ["art_data", "art_schema"]

        # Inline preview vs attachment download with Chinese filename
        r_inline = client.get(
            "/api/v1/drive/storage/files/art_schema/download?inline=true",
            headers=headers,
        )
        assert r_inline.status_code == 200
        assert r_inline.headers["content-type"].startswith("text/yaml")
        cd_inline = r_inline.headers["content-disposition"]
        assert cd_inline.startswith("inline;")
        assert "filename*=UTF-8''" in cd_inline
        assert b"classes:" in r_inline.content

        r_attach = client.get(
            "/api/v1/drive/storage/files/art_schema/download",
            headers=headers,
        )
        assert r_attach.status_code == 200
        assert r_attach.headers["content-disposition"].startswith("attachment;")

        # Auth error (403) when reading task-list.json surfaces cleanly as HTTP 403
        mock.force_status_for_name["task-list.json"] = 403
        r_403 = client.get("/api/v1/drive/storage/files", headers=headers)
        assert r_403.status_code == 403


def test_item_artifact_endpoint_ownership_traversal_and_local_mirror(tmp_path: Path) -> None:
    watch_dir = tmp_path / "local_art"
    linkml_dir = watch_dir / "LinkML"
    linkml_dir.mkdir(parents=True)
    (watch_dir / "doc_a.md").write_text("# A", encoding="utf-8")
    (watch_dir / "doc_b.md").write_text("# B", encoding="utf-8")
    (linkml_dir / "doc_a.schema.linkml.yaml").write_text("id: a\nclasses: {}\n", encoding="utf-8")
    (linkml_dir / "doc_b.schema.linkml.yaml").write_text("id: b\nclasses: {}\n", encoding="utf-8")
    (tmp_path / "secret.yaml").write_text("secret: true\n", encoding="utf-8")

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        watch = kb.drive.create_watch(
            name="Local",
            folder_ref=str(watch_dir),
            provider="local_mirror",
        )
        kb.drive.scan(watch_id=watch.id)
        by_name = {it.name: it for it in kb.drive.list_items(watch_id=watch.id)}
        item_a = by_name["doc_a.md"]
        item_b = by_name["doc_b.md"]

        art_a = item_a.linkml_artifacts[0]
        art_b = item_b.linkml_artifacts[0]

        # Valid inline fetch by remote_file_id
        r1 = client.get(
            f"/api/v1/drive/items/{item_a.id}/artifacts/{art_a.remote_file_id}?inline=true"
        )
        assert r1.status_code == 200
        assert r1.headers["content-type"].startswith("text/yaml")
        assert r1.headers["content-disposition"].startswith("inline;")
        assert r1.content == b"id: a\nclasses: {}\n"

        # Valid attachment fetch by rel_path
        r2 = client.get(
            f"/api/v1/drive/items/{item_a.id}/artifacts/{art_a.rel_path}"
        )
        assert r2.status_code == 200
        assert r2.headers["content-disposition"].startswith("attachment;")

        # Cross-item access rejected (403)
        r_cross = client.get(
            f"/api/v1/drive/items/{item_a.id}/artifacts/{art_b.remote_file_id}"
        )
        assert r_cross.status_code == 403

        # Path traversal rejected (403 or 404 before file access)
        r_trav = client.get(
            f"/api/v1/drive/items/{item_a.id}/artifacts/..%2Fsecret.yaml"
        )
        assert r_trav.status_code in {403, 404}

        # Unknown item rejected (404)
        r_missing = client.get("/api/v1/drive/items/no-such-item/artifacts/foo.yaml")
        assert r_missing.status_code == 404


# ---------------------------------------------------------------------------
# #28: Watch persistence / auto-restore from headers & create_watch dedup
# ---------------------------------------------------------------------------


def test_header_watch_auto_restore_and_optional_sync_folder_id(tmp_path: Path) -> None:
    mock = _MockDriveTransport(root_id="1ColdStartFolder_000001")
    mock.add_file("d1", "hello.md", b"# Hello")
    headers = {
        "X-DocTor-Drive-Token": mock.token,
        "X-DocTor-Drive-Folder-Id": mock.root_id,
        "X-DocTor-Drive-Folder-Name": "Restored%20Folder",
    }

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )
        kb.drive._resolve_provider = lambda *a, **kw: GoogleDriveRestProvider(
            access_token=mock.token,
            transport=mock.transport(),
        )

        # Without headers -> no watches created
        assert client.get("/api/v1/drive/watches").json()["data"] == []

        # Cold start GET /watches with header restores watch idempotently
        rw = client.get("/api/v1/drive/watches", headers=headers)
        assert rw.status_code == 200
        watches = rw.json()["data"]
        assert len(watches) == 1
        assert watches[0]["resolved_folder_id"] == mock.root_id
        assert watches[0]["name"] == "Restored Folder"
        watch_id = watches[0]["id"]

        # GET /status and GET /items with stale watch_id fall back to restored watch
        rs = client.get("/api/v1/drive/status?watch_id=stale-id", headers=headers)
        assert rs.status_code == 200
        assert rs.json()["watches_count"] == 1

        # POST /scan with stale watch_id uses restored watch cleanly
        rsc = client.post("/api/v1/drive/scan", headers=headers, json={"watch_id": "stale-id"})
        assert rsc.status_code == 200
        assert rsc.json()["total_discovered"] == 1

        ri = client.get("/api/v1/drive/items?watch_id=stale-id", headers=headers)
        assert ri.status_code == 200
        assert len(ri.json()["data"]) == 1

        # POST /storage/sync with empty body falls back to X-DocTor-Drive-Folder-Id
        rsync = client.post("/api/v1/drive/storage/sync", headers=headers, json={})
        assert rsync.status_code == 200
        assert rsync.json()["watch_id"] == watch_id
        assert rsync.json()["folder_id"] == mock.root_id

        # Duplicate POST /watches returns existing watch instead of IntegrityError/500
        rdup = client.post(
            "/api/v1/drive/watches",
            json={"name": "Dup", "folder_ref": mock.root_id, "provider": "drive_api"},
        )
        assert rdup.status_code == 200
        assert rdup.json()["id"] == watch_id


def test_drive_auth_error_subclass() -> None:
    mock = _MockDriveTransport()
    mock.force_status_for_name["task-list.json"] = 401
    mock.add_file("f_auth", "secret.yaml", b"k: v")
    mock.force_status_for_name["secret.yaml"] = 403
    prov = GoogleDriveRestProvider(access_token=mock.token, transport=mock.transport())
    with pytest.raises(DriveAuthError):
        prov.read_root_file(mock.root_id, "task-list.json")
    with pytest.raises(DriveAuthError):
        prov.download_file(
            DriveRemoteFile(
                remote_file_id="f_auth",
                name="secret.yaml",
                rel_path="LinkML/secret.yaml",
            )
        )


def test_create_watch_integrity_error_race_returns_winner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulate a concurrent insert hitting idx_drive_watch_resolved_folder_id."""
    import sqlite3

    kb = _make_kb(tmp_path)
    folder_id = "1ConcurrentFolder_00001"
    winner = kb.drive.create_watch(
        name="Winner",
        folder_ref=folder_id,
        provider="drive_api",
    )

    real_list = kb.db.list_drive_watches
    calls = {"n": 0}

    def _stale_first_list(*, enabled_only: bool = False):
        calls["n"] += 1
        # Simulate another thread inserting between check and insert on first call.
        if calls["n"] == 1:
            return []
        return real_list(enabled_only=enabled_only)

    def _raise_integrity(_cfg):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: resolved_folder_id")

    monkeypatch.setattr(kb.db, "list_drive_watches", _stale_first_list)
    monkeypatch.setattr(kb.db, "upsert_drive_watch", _raise_integrity)

    recovered = kb.drive.create_watch(
        name="Loser",
        folder_ref=folder_id,
        provider="drive_api",
    )
    assert recovered.id == winner.id
    kb.close()


def test_read_root_file_exports_google_doc_task_list() -> None:
    """Google Docs Editors task-list.json must use /export?mimeType=text/plain."""
    requests_seen: list[tuple[str, dict[str, str]]] = []
    json_body = b'\xef\xbb\xbf{"tasks": [{"file": "report.pdf", "status": "done"}]}'

    def handler(req: httpx.Request) -> httpx.Response:
        params = dict(req.url.params)
        requests_seen.append((req.url.path, params))
        if req.url.path.endswith("/files") and "q" in params:
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "gdoc_task_1",
                            "name": "task-list.json",
                            "mimeType": "application/vnd.google-apps.document",
                            "modifiedTime": "2026-12-31T10:00:00Z",
                            "webViewLink": "https://docs.google.com/document/d/gdoc_task_1/edit",
                        }
                    ]
                },
            )
        if req.url.path.endswith("/files/gdoc_task_1/export"):
            assert params.get("mimeType") == "text/plain"
            return httpx.Response(200, content=json_body)
        if req.url.path.endswith("/files/gdoc_task_1") and params.get("alt") == "media":
            raise AssertionError("Should not call alt=media on Google Doc root file")
        return httpx.Response(404, json={"error": {"message": "not found"}})

    prov = GoogleDriveRestProvider(
        access_token="tok",
        transport=httpx.MockTransport(handler),
    )
    loaded = prov.read_root_file("root_folder", "task-list.json")
    assert loaded is not None
    raw_bytes, meta = loaded
    assert meta["file_id"] == "gdoc_task_1"
    entries = parse_task_list_bytes(raw_bytes)
    assert entries is not None
    assert len(entries) == 1
    assert entries[0].filename == "report.pdf"
    assert entries[0].is_completed is True


def test_read_root_file_and_download_fallback_on_non_binary_403() -> None:
    """When alt=media returns HTTP 403 'Use Export with Docs Editors files', fall back to export."""
    err_json = {
        "error": {
            "code": 403,
            "message": (
                "Only files with binary content can be downloaded. "
                "Use Export with Docs Editors files."
            ),
            "errors": [{"reason": "fileNotDownloadable"}],
        }
    }
    task_json = b'{"tasks": [{"file": "notes.md", "status": "completed"}]}'

    def handler(req: httpx.Request) -> httpx.Response:
        params = dict(req.url.params)
        if req.url.path.endswith("/files") and "q" in params:
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "ambiguous_task_1",
                            "name": "task-list.json",
                            "mimeType": "application/json",
                            "modifiedTime": "2026-12-31T10:00:00Z",
                        }
                    ]
                },
            )
        if req.url.path.endswith("/files/ambiguous_task_1") and params.get("alt") == "media":
            return httpx.Response(403, json=err_json)
        if req.url.path.endswith("/files/ambiguous_task_1/export"):
            assert params.get("mimeType") == "text/plain"
            return httpx.Response(200, content=task_json)
        return httpx.Response(404, json={"error": {"message": "not found"}})

    prov = GoogleDriveRestProvider(
        access_token="tok",
        transport=httpx.MockTransport(handler),
    )
    loaded = prov.read_root_file("root_folder", "task-list.json")
    assert loaded is not None
    entries = parse_task_list_bytes(loaded[0])
    assert entries is not None and entries[0].is_completed is True

    # download_file() should follow the same fallback.
    data, name = prov.download_file(
        DriveRemoteFile(
            remote_file_id="ambiguous_task_1",
            name="task-list.json",
            rel_path="task-list.json",
            mime_type="application/json",
        )
    )
    assert data == task_json
    assert name == "task-list.json"


def test_is_drive_auth_error_ignores_docs_editor_403() -> None:
    from doc_tor.drive.service import _is_drive_auth_error
    from doc_tor.storage.drive_providers import DriveSyncError

    assert (
        _is_drive_auth_error(
            DriveSyncError(
                "HTTP 403: Only files with binary content can be downloaded. "
                "Use Export with Docs Editors files."
            )
        )
        is False
    )
    assert _is_drive_auth_error(DriveSyncError("HTTP 403: Request had insufficient scopes")) is True
    assert _is_drive_auth_error(DriveSyncError("HTTP 401: Invalid Credentials")) is True


def test_parse_task_list_bytes_google_docs_export_quirks() -> None:
    raw = (
        "\ufeff```json\n"
        '{\u00a0“tasks”: [{“file”: “a.pdf”, “status”: “已完成”}]}\n'
        "```"
    ).encode()
    entries = parse_task_list_bytes(raw)
    assert entries is not None
    assert len(entries) == 1
    assert entries[0].filename == "a.pdf"
    assert entries[0].is_completed is True


def test_extract_linkml_artifact_stem_extra_suffixes() -> None:
    from doc_tor.drive.protocol import extract_linkml_artifact_stem

    cases = {
        "report.schema.yaml": "report",
        "report.schema.yml": "report",
        "report_schema.yaml": "report",
        "report_schema.yml": "report",
        "report-schema.yaml": "report",
        "report-schema.yml": "report",
        "report_linkml.yaml": "report",
        "report_linkml.yml": "report",
        "report_data.yaml": "report",
        "report_data.yml": "report",
        "2026-12-31-前端架构统一.schema.linkml.yaml": "2026-12-31-前端架构统一",
        "2026-12-31-前端架构统一.yaml": "2026-12-31-前端架构统一",
    }
    for filename, expected in cases.items():
        assert extract_linkml_artifact_stem(filename) == expected, filename


def test_live_task_list_schema_and_chinese_completed_statuses() -> None:
    payload = {
        "tasks": [
            {
                "task_id": "2026-12-31-前端架构统一与渐进式重构指南",
                "basename": "2026-12-31-前端架构统一与渐进式重构指南",
                "source": "Google Drive doc-tor-inbox/前端架构统一与渐进式重构指南",
                "status": "处理完",
                "created_at": "2026-12-31T01:00:00Z",
                "updated_at": "2026-12-31T02:00:00Z",
            }
        ]
    }
    entries = parse_task_list_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8-sig"))
    assert entries is not None and len(entries) == 1
    entry = entries[0]
    assert entry.is_completed is True
    assert entry.normalized_status == "completed"
    assert entry.doc_id == "2026-12-31-前端架构统一与渐进式重构指南"
    assert entry.stem == "2026-12-31-前端架构统一与渐进式重构指南"
    assert entry.source_stem == "前端架构统一与渐进式重构指南"

    # Matches dated filename via basename stem
    hit_full = match_task_entry(
        "2026-12-31-前端架构统一与渐进式重构指南.md",
        "2026-12-31-前端架构统一与渐进式重构指南.md",
        "drive_file_1",
        entries,
    )
    assert hit_full is entry

    # Also matches undated filename via source trailing segment
    hit_source = match_task_entry(
        "前端架构统一与渐进式重构指南.md",
        "前端架构统一与渐进式重构指南.md",
        "drive_file_2",
        entries,
    )
    assert hit_source is entry

    # Extra Chinese completed statuses
    for st in ("处理完", "完成", "处理完成", "已生成"):
        parsed = parse_task_list_bytes(
            json.dumps({"tasks": [{"basename": "doc_a", "status": st}]}).encode("utf-8")
        )
        assert parsed is not None and parsed[0].is_completed is True, st


def test_linklm_typo_folder_hiding_pairing_and_task_list_in_scan_and_storage(
    tmp_path: Path,
) -> None:
    from doc_tor.drive.protocol import is_linkml_output_dir

    assert is_linkml_output_dir("LinkML") is True
    assert is_linkml_output_dir("LinkLM") is True
    assert is_linkml_output_dir("dir/linklm") is True
    assert is_linkml_output_dir("other") is False

    mock = _MockDriveTransport(root_id="1InboxRootFolder_000001")
    mock.add_folder("linklm_dir", "LinkLM")
    mock.add_file(
        "src_arch",
        "2026-12-31-前端架构统一与渐进式重构指南.md",
        b"# Arch\nFrontend refactor guide.",
        mime_type="text/markdown",
    )
    mock.add_file(
        "art_arch",
        "2026-12-31-前端架构统一与渐进式重构指南.yaml",
        (
            b"id: https://example.org/arch\nname: arch\n"
            b"classes:\n  App:\n    attributes:\n      name:\n"
        ),
        parent_id="linklm_dir",
        mime_type="application/x-yaml",
    )
    mock.add_file(
        "tl_file",
        "task-list.json",
        json.dumps(
            {
                "tasks": [
                    {
                        "task_id": "2026-12-31-前端架构统一与渐进式重构指南",
                        "basename": "2026-12-31-前端架构统一与渐进式重构指南",
                        "source": "Google Drive doc-tor-inbox/前端架构统一与渐进式重构指南",
                        "status": "处理完",
                        "created_at": "2026-12-31T01:00:00Z",
                        "updated_at": "2026-12-31T02:00:00Z",
                    }
                ]
            },
            ensure_ascii=False,
        ).encode("utf-8-sig"),
        mime_type="application/json",
    )

    kb = _make_kb(tmp_path)
    kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
        access_token=tok,
        transport=mock.transport(),
    )
    kb.drive._resolve_provider = lambda provider, settings, folder_ref="": (
        GoogleDriveRestProvider(
            access_token=mock.token,
            transport=mock.transport(),
        )
    )
    watch = kb.drive.ensure_watch_for_folder(mock.root_id, folder_name="doc-tor-inbox")

    # scan() hides LinkLM/ artifact from source list and pairs it with the .md doc
    kb.drive.scan(watch_id=watch.id, access_token=mock.token, wait_auto=False)
    items = kb.drive.list_items(watch_id=watch.id, include_artifacts=False)
    assert len(items) == 1
    item = items[0]
    assert item.name == "2026-12-31-前端架构统一与渐进式重构指南.md"
    assert item.sync_status == DriveItemStatus.LINKML_COMPLETED.value
    assert item.linkml_artifact_detected is True
    assert item.linkml_artifact_remote_ids == ["art_arch"]
    assert item.task_list_status == "completed"

    # list_user_storage_files() hides LinkLM/ artifact and sets is_processed_complete=True
    storage_res = kb.drive.list_user_storage_files(
        access_token=mock.token,
        folder_id=mock.root_id,
    )
    assert storage_res["total"] == 1
    assert storage_res["hidden_artifact_count"] == 1
    f_entry = storage_res["files"][0]
    assert f_entry["name"] == "2026-12-31-前端架构统一与渐进式重构指南.md"
    assert f_entry["task_list_status"] == "completed"
    assert f_entry["linkml_artifact_remote_ids"] == ["art_arch"]
    assert f_entry["is_processed_complete"] is True
    kb.close()


def test_nested_linkml_subfolder_and_root_fallback_matching() -> None:
    from doc_tor.drive.service import _artifact_owner_dir, _match_artifacts_for_source

    assert _artifact_owner_dir("LinkML/sub/foo.yaml") == ("", True)
    assert _artifact_owner_dir("dir/LinkLM/sub/foo.yaml") == ("dir", True)
    assert _artifact_owner_dir("LinkML/foo.yaml") == ("", True)

    src_in_sub = DriveRemoteFile(
        remote_file_id="src_sub",
        name="guide.md",
        rel_path="notes/guide.md",
        mime_type="text/markdown",
    )
    root_art = DriveRemoteFile(
        remote_file_id="art_root",
        name="guide_schema.yaml",
        rel_path="LinkML/sub/guide_schema.yaml",
        mime_type="application/x-yaml",
    )
    hits, source, err = _match_artifacts_for_source(
        src_in_sub,
        None,
        subdir_art_map={("", "guide"): [root_art]},
        flat_art_map={},
        stem_sources_in_dir={("notes", "guide"): [src_in_sub]},
    )
    assert err == ""
    assert source == "linkml_subdir"
    assert [h.remote_file_id for h in hits] == ["art_root"]

    # When a root source file owns the same stem/name, subfolder source must NOT steal it.
    root_src = DriveRemoteFile(
        remote_file_id="src_root",
        name="guide.md",
        rel_path="guide.md",
        mime_type="text/markdown",
    )
    blocked_hits, blocked_src, blocked_err = _match_artifacts_for_source(
        src_in_sub,
        None,
        subdir_art_map={("", "guide"): [root_art]},
        flat_art_map={},
        stem_sources_in_dir={
            ("notes", "guide"): [src_in_sub],
            ("", "guide"): [root_src],
        },
    )
    assert blocked_err == ""
    assert blocked_src is None
    assert blocked_hits == []

    # Exact filename match for subfolder source still works when root only has a different ext.
    root_pdf = DriveRemoteFile(
        remote_file_id="src_root_pdf",
        name="guide.pdf",
        rel_path="guide.pdf",
        mime_type="application/pdf",
    )
    sub_exact_art = DriveRemoteFile(
        remote_file_id="art_sub_exact",
        name="guide.md.yaml",
        rel_path="LinkML/guide.md.yaml",
        mime_type="application/x-yaml",
    )
    exact_hits, exact_src, exact_err = _match_artifacts_for_source(
        src_in_sub,
        None,
        subdir_art_map={("", "guide.md"): [sub_exact_art], ("", "guide"): [root_art]},
        flat_art_map={},
        stem_sources_in_dir={
            ("notes", "guide"): [src_in_sub],
            ("", "guide"): [root_pdf],
        },
    )
    assert exact_err == ""
    assert exact_src == "linkml_subdir"
    assert [h.remote_file_id for h in exact_hits] == ["art_sub_exact"]


def test_map_drive_http_error_returns_401_for_auth_and_missing_creds() -> None:
    from doc_tor.api.drive_helpers import map_drive_http_error
    from doc_tor.storage.drive_providers import DriveSyncError

    err_auth = map_drive_http_error(DriveAuthError("Token expired"))
    assert err_auth.status_code == 401

    err_403 = map_drive_http_error(DriveAuthError("HTTP 403: Insufficient scope"))
    assert err_403.status_code == 403

    err_creds = map_drive_http_error(
        DriveSyncError(
            "Google Drive API credentials are not configured "
            "(missing OAuth access token or refresh credentials)."
        )
    )
    assert err_creds.status_code == 401

    err_other = map_drive_http_error(DriveSyncError("Upstream timeout"))
    assert err_other.status_code == 502


def test_manifest_endpoint_restores_stale_watch_id_from_headers(tmp_path: Path) -> None:
    mock = _MockDriveTransport(root_id="1ManifestRootFolder_0001")
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        kb = app.state.kb
        kb.drive._user_rest_factory = lambda tok: GoogleDriveRestProvider(
            access_token=tok,
            transport=mock.transport(),
        )
        headers = {
            "X-DocTor-Drive-Token": mock.token,
            "X-DocTor-Drive-Folder-Id": mock.root_id,
            "X-DocTor-Drive-Folder-Name": "doc-tor-inbox",
        }
        r = client.get("/api/v1/drive/manifest?watch_id=stale-deleted-watch-id", headers=headers)
        assert r.status_code == 200
        body = r.json()
        assert body["folder_id"] == mock.root_id
        assert body["folder_name"] == "doc-tor-inbox"


