"""Tests for flat Google Drive single-manifest handoff queue, protocol spec, and root helpers."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from doc_tor.drive.manifest import (
    AgentManifest,
    DriveManifestManager,
    ManifestConflictError,
    ManifestItem,
    ManifestItemStatus,
    ManifestResultFiles,
)
from doc_tor.drive.protocol import (
    AGENT_PROTOCOL_FILENAME,
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    is_agent_handoff_artifact,
    render_agent_protocol_markdown,
)
from doc_tor.ontology.linkml import validate_linkml_schema
from doc_tor.storage.drive_providers import (
    GoogleDriveRestProvider,
    LocalMirrorDriveProvider,
    is_ignored_drive_entry,
)

ROOT_FOLDER_ID = "1FlatHandoffRootFolder001"


def _extract_fenced_blocks(markdown: str, lang: str) -> list[str]:
    pattern = re.compile(rf"```{re.escape(lang)}\n(.*?)\n```", re.DOTALL)
    return pattern.findall(markdown)


def test_is_agent_handoff_artifact_and_local_list_files_exclusion(tmp_path: Path) -> None:
    for control_name in (
        "manifest.json",
        "MANIFEST.JSON",
        "AGENT_PROTOCOL.md",
        "agent_protocol.md",
    ):
        assert is_agent_handoff_artifact(control_name) is True
        assert is_ignored_drive_entry(Path(control_name).name, is_dir=False) is True

    # LinkML YAML artifacts are recognized as handoff artifacts, yet remain visible to
    # list_files/is_ignored_drive_entry so DriveSyncService.scan() can classify and pair them.
    for artifact_name in (
        "doc_01.schema.linkml.yaml",
        "DOC_01.SCHEMA.LINKML.YAML",
        "doc_01.schema.linkml.yml",
        "doc_01.linkml.yaml",
        "doc_01.linkml.yml",
        "doc_01.data.yaml",
        "doc_01.data.yml",
        "nested/path/foo.DATA.YAML",
    ):
        assert is_agent_handoff_artifact(artifact_name) is True
        assert is_ignored_drive_entry(Path(artifact_name).name, is_dir=False) is False

    for normal_name in (
        "doc_01.md",
        "architecture_overview.md",
        "basel_rules.yaml",
        "config.yml",
        "report.pdf",
        "",
    ):
        assert is_agent_handoff_artifact(normal_name) is False

    # Directories named like artifacts are not treated as handoff files by is_ignored_drive_entry
    assert is_ignored_drive_entry("manifest.json", is_dir=True) is False

    # LocalMirrorDriveProvider.list_files excludes control files (manifest/protocol) while
    # retaining LinkML YAML artifacts for two-stage classification and pairing in scan().
    root = tmp_path / "flat_drive"
    root.mkdir()
    (root / "manifest.json").write_text('{"version": "1.0", "items": []}', encoding="utf-8")
    (root / "AGENT_PROTOCOL.md").write_text("# Protocol\n", encoding="utf-8")
    (root / "doc_a.schema.linkml.yaml").write_text("id: https://x\n", encoding="utf-8")
    (root / "doc_a.linkml.yaml").write_text("id: https://y\n", encoding="utf-8")
    (root / "doc_a.data.yaml").write_text("entities: []\n", encoding="utf-8")
    (root / "doc_a.md").write_text("# Source Doc A\n", encoding="utf-8")
    (root / "business_rules.yaml").write_text("rules: []\n", encoding="utf-8")

    provider = LocalMirrorDriveProvider()
    _, _, discovered = provider.list_files(str(root), include_subfolders=True)
    names = [item.name for item in discovered]
    assert names == [
        "business_rules.yaml",
        "doc_a.data.yaml",
        "doc_a.linkml.yaml",
        "doc_a.md",
        "doc_a.schema.linkml.yaml",
    ]


def test_render_agent_protocol_markdown_has_valid_embedded_examples() -> None:
    md = render_agent_protocol_markdown(folder_name="doc-tor-storage")
    assert "doc-tor-storage" in md
    assert MANIFEST_VERSION in md
    assert "manifest.json" in md
    assert "AGENT_PROTOCOL.md" in md
    assert "headRevisionId" in md
    assert "modifiedTime" in md
    for forbidden in ("gdrive", "x-post", "x-article", "shared", "inbox", "markdown", "auto"):
        assert forbidden in md
    for status in (
        "active",
        "required",
        "conditional",
        "prohibited",
        "deprecated",
        "planned",
        "inactive",
        "unknown",
    ):
        assert status in md

    yaml_blocks = _extract_fenced_blocks(md, "yaml")
    assert len(yaml_blocks) == 2

    schema_dict = yaml.safe_load(yaml_blocks[0])
    assert isinstance(schema_dict, dict)
    issues = validate_linkml_schema(schema_dict)
    errors = [issue for issue in issues if issue.severity == "error"]
    assert errors == []

    data_dict = yaml.safe_load(yaml_blocks[1])
    assert isinstance(data_dict, dict)
    assert data_dict["document_id"] == "doc_hsbc_2026_q2"
    assert len(data_dict["domains"]) >= 1
    assert len(data_dict["entities"]) >= 2
    assert len(data_dict["stateful_links"]) >= 1
    assert len(data_dict["rules"]) >= 1
    assert len(data_dict["constraints"]) >= 2

    json_blocks = _extract_fenced_blocks(md, "json")
    assert len(json_blocks) == 1
    parsed_manifest = AgentManifest.model_validate(json.loads(json_blocks[0]))
    assert parsed_manifest.version == MANIFEST_VERSION
    assert parsed_manifest.counts()["total"] == 2
    completed_item = parsed_manifest.get_item("doc_hsbc_2026_q2")
    assert completed_item is not None
    assert completed_item.result_files is not None
    assert completed_item.result_files.schema_file == "doc_hsbc_2026_q2.schema.linkml.yaml"
    assert completed_item.result_files.data_file == "doc_hsbc_2026_q2.data.yaml"


def test_enqueue_source_document_flat_root_and_idempotent_updates(tmp_path: Path) -> None:
    root = tmp_path / "handoff_root"
    provider = LocalMirrorDriveProvider()
    mgr = DriveManifestManager()

    res1 = mgr.enqueue_source_document(
        provider,
        str(root),
        doc_id="doc_001",
        title="Payment SLA v1",
        markdown="# PaymentGateway\n\nLatency <= 200ms.\n",
        source_type="document",
        source_url="https://example.com/sla",
        tags=["arch", "sla", "SLA"],
        folder_name="doc-tor-storage",
        ensure_protocol=True,
    )
    assert res1["source_file"] == "doc_001.md"
    assert res1["protocol_synced"] is True
    assert res1["manifest_item"]["status"] == ManifestItemStatus.PENDING.value
    assert res1["manifest_item"]["tags"] == ["arch", "sla"]
    assert res1["manifest_counts"] == {
        "pending": 1,
        "processing": 0,
        "completed": 0,
        "imported": 0,
        "failed": 0,
        "total": 1,
    }

    # Strictly flat root: no subdirectories created, only the 3 expected files
    children = sorted(p.name for p in root.iterdir())
    assert children == [AGENT_PROTOCOL_FILENAME, "doc_001.md", MANIFEST_FILENAME]
    assert all(p.is_file() for p in root.iterdir())

    # Protocol doc check is idempotent (unchanged=True on second call)
    proto_res = mgr.ensure_protocol_doc(provider, str(root), folder_name="doc-tor-storage")
    assert proto_res["unchanged"] is True

    # Simulate external agent completing doc_001
    def _mark_completed(m: AgentManifest) -> None:
        item = m.get_item("doc_001")
        assert item is not None
        item.status = ManifestItemStatus.COMPLETED.value
        item.result_files = ManifestResultFiles(
            schema="doc_001.schema.linkml.yaml",
            data="doc_001.data.yaml",
        )
        item.agent_model = "claude-opus-4-6"

    mgr.update_manifest_optimistic(provider, str(root), _mark_completed)

    # Re-enqueuing with SAME markdown preserves completed status & result_files, refreshes title/url
    res2 = mgr.enqueue_source_document(
        provider,
        str(root),
        doc_id="doc_001",
        title="Payment SLA v1 (Renamed)",
        markdown="# PaymentGateway\n\nLatency <= 200ms.\n",
        source_url="https://example.com/sla-v1",
        tags=["arch"],
        folder_name="doc-tor-storage",
    )
    assert res2["manifest_counts"]["total"] == 1
    assert res2["manifest_counts"]["completed"] == 1
    assert res2["manifest_item"]["status"] == ManifestItemStatus.COMPLETED.value
    assert res2["manifest_item"]["title"] == "Payment SLA v1 (Renamed)"
    assert res2["manifest_item"]["source_url"] == "https://example.com/sla-v1"
    assert res2["manifest_item"]["result_files"] == {
        "schema": "doc_001.schema.linkml.yaml",
        "data": "doc_001.data.yaml",
    }

    # Re-enqueuing with CHANGED markdown resets status back to pending & clears stale result_files
    res3 = mgr.enqueue_source_document(
        provider,
        str(root),
        doc_id="doc_001",
        title="Payment SLA v2",
        markdown="# PaymentGateway\n\nLatency <= 100ms.\n",
        folder_name="doc-tor-storage",
    )
    assert res3["manifest_counts"]["total"] == 1
    assert res3["manifest_counts"]["pending"] == 1
    assert res3["manifest_item"]["status"] == ManifestItemStatus.PENDING.value
    assert res3["manifest_item"]["result_files"] is None
    assert (root / "doc_001.md").read_text(encoding="utf-8") == (
        "# PaymentGateway\n\nLatency <= 100ms.\n"
    )


def test_optimistic_locking_retries_and_merges_concurrent_agent_edits(tmp_path: Path) -> None:
    root = tmp_path / "optimistic_root"
    root.mkdir()
    base_provider = LocalMirrorDriveProvider()
    mgr = DriveManifestManager()

    # Seed manifest with doc_a (pending)
    mgr.enqueue_source_document(
        base_provider,
        str(root),
        doc_id="doc_a",
        title="Doc A",
        markdown="# Doc A\n",
        ensure_protocol=False,
    )

    class ConcurrentAgentRaceProvider(LocalMirrorDriveProvider):
        """Simulates an external Agent writing manifest.json between read and pre-write check."""

        def __init__(self, *, always_conflict: bool = False) -> None:
            self.always_conflict = always_conflict
            self.injected_once = False
            self.find_checks = 0

        def find_root_file(self, folder_ref: str, filename: str) -> dict[str, Any] | None:
            if filename == MANIFEST_FILENAME and (self.always_conflict or not self.injected_once):
                self.find_checks += 1
                # First find_root_file is inside read_root_file; second is the pre-write check!
                if self.find_checks >= 2 and (self.always_conflict or not self.injected_once):
                    self.injected_once = True
                    raw = (Path(folder_ref) / MANIFEST_FILENAME).read_text(encoding="utf-8")
                    external = AgentManifest.model_validate(json.loads(raw))
                    doc_a = external.get_item("doc_a")
                    if doc_a is not None:
                        doc_a.status = ManifestItemStatus.COMPLETED.value
                        doc_a.agent_model = "external-offline-agent"
                        doc_a.result_files = ManifestResultFiles(
                            schema="doc_a.schema.linkml.yaml",
                            data="doc_a.data.yaml",
                        )
                    if external.get_item("doc_from_agent") is None:
                        external.items.append(
                            ManifestItem(
                                doc_id="doc_from_agent",
                                title="External Doc",
                                source_file="doc_from_agent.md",
                                status=ManifestItemStatus.PROCESSING.value,
                            )
                        )
                    super().upsert_root_file(
                        folder_ref,
                        MANIFEST_FILENAME,
                        (
                            json.dumps(
                                external.model_dump(mode="json", by_alias=True),
                                indent=2,
                                ensure_ascii=False,
                            )
                            + "\n"
                        ).encode("utf-8"),
                        content_type="application/json; charset=utf-8",
                    )
            return super().find_root_file(folder_ref, filename)

    racing_provider = ConcurrentAgentRaceProvider(always_conflict=False)
    calls = 0

    def _add_doc_b(m: AgentManifest) -> None:
        nonlocal calls
        calls += 1
        if m.get_item("doc_b") is None:
            m.items.append(
                ManifestItem(
                    doc_id="doc_b",
                    title="Doc B",
                    source_file="doc_b.md",
                    status=ManifestItemStatus.PENDING.value,
                )
            )

    merged, _ = mgr.update_manifest_optimistic(racing_provider, str(root), _add_doc_b)
    # Attempt 1 detected the external write, attempt 2 re-read and merged cleanly!
    assert calls == 2
    assert racing_provider.injected_once is True

    reloaded, _ = mgr.read_manifest(base_provider, str(root))
    assert reloaded.counts()["total"] == 3
    doc_a = reloaded.get_item("doc_a")
    doc_b = reloaded.get_item("doc_b")
    doc_agent = reloaded.get_item("doc_from_agent")
    assert doc_a is not None and doc_a.status == ManifestItemStatus.COMPLETED.value
    assert doc_a.agent_model == "external-offline-agent"
    assert doc_b is not None and doc_b.status == ManifestItemStatus.PENDING.value
    assert doc_agent is not None and doc_agent.status == ManifestItemStatus.PROCESSING.value
    assert merged.counts() == reloaded.counts()

    # Persistent conflict beyond max_retries raises ManifestConflictError
    stuck_provider = ConcurrentAgentRaceProvider(always_conflict=True)
    with pytest.raises(ManifestConflictError):
        mgr.update_manifest_optimistic(
            stuck_provider,
            str(root),
            lambda m: None,
            max_retries=3,
        )


def test_scan_and_import_completed_fallback_source_markdown_and_error_handling(
    tmp_path: Path,
) -> None:
    root = tmp_path / "import_root"
    provider = LocalMirrorDriveProvider()
    mgr = DriveManifestManager()

    mgr.enqueue_source_document(
        provider,
        str(root),
        doc_id="doc_ready",
        title="Ready Financial Policy",
        markdown="# Ready Financial Policy\n\nCET1 >= 10.5%\n",
        source_type="url",
        source_url="https://example.com/ready",
        tags=["finance", "risk"],
        ensure_protocol=False,
    )
    mgr.enqueue_source_document(
        provider,
        str(root),
        doc_id="doc_fallback",
        title="Fallback Paired Doc",
        markdown="# Fallback Paired Doc\n\nLatency <= 150ms\n",
        source_type="document",
        tags=["infra"],
        ensure_protocol=False,
    )
    mgr.enqueue_source_document(
        provider,
        str(root),
        doc_id="doc_broken",
        title="Broken Package Doc",
        markdown="# Broken\n",
        ensure_protocol=False,
    )
    mgr.enqueue_source_document(
        provider,
        str(root),
        doc_id="doc_waiting",
        title="Still Pending Doc",
        markdown="# Waiting\n",
        ensure_protocol=False,
    )

    # Mark doc_ready & doc_broken as completed; leave doc_fallback as pending with paired files
    def _agent_mark(m: AgentManifest) -> None:
        for did in ("doc_ready", "doc_broken"):
            it = m.get_item(did)
            assert it is not None
            it.status = ManifestItemStatus.COMPLETED.value
            it.result_files = ManifestResultFiles(
                schema=f"{did}.schema.linkml.yaml",
                data=f"{did}.data.yaml",
            )
            it.agent_model = "offline-agent-v1"

    mgr.update_manifest_optimistic(provider, str(root), _agent_mark)

    # Drop paired LinkML YAML files in flat root
    for did in ("doc_ready", "doc_fallback", "doc_broken"):
        (root / f"{did}.schema.linkml.yaml").write_text(
            f"id: https://doc-tor.local/schemas/{did}\nname: {did}\n",
            encoding="utf-8",
        )
        (root / f"{did}.data.yaml").write_text(
            f"document_id: {did}\nentities: []\n",
            encoding="utf-8",
        )

    received_calls: list[dict[str, Any]] = []
    rev_counter = 10

    def _fake_import_fn(**kwargs: Any) -> dict[str, Any]:
        nonlocal rev_counter
        received_calls.append(kwargs)
        if kwargs["document_id"] == "doc_broken":
            raise ValueError("Invalid LinkML slot range: 'NonExistentType'")
        rev_counter += 1
        return {"ontology_revision": rev_counter, "entities_upserted": 3}

    summary = mgr.scan_and_import_completed(provider, str(root), import_fn=_fake_import_fn)
    assert summary["scanned"] == 4
    assert summary["eligible"] == 3
    assert summary["imported_count"] == 2
    assert summary["failed_count"] == 1
    assert summary["skipped_count"] == 1
    assert summary["counts"] == {
        "pending": 1,
        "processing": 0,
        "completed": 0,
        "imported": 2,
        "failed": 1,
        "total": 4,
    }

    # Verify source_markdown and metadata were forwarded to import_fn
    ready_call = next(c for c in received_calls if c["document_id"] == "doc_ready")
    assert ready_call["document_title"] == "Ready Financial Policy"
    assert ready_call["source_url"] == "https://example.com/ready"
    assert ready_call["source_type"] == "url"
    assert ready_call["tags"] == ["finance", "risk"]
    assert "CET1 >= 10.5%" in ready_call["source_markdown"]
    assert ready_call["source_drive_file_id"].endswith("doc_ready.md")

    fallback_call = next(c for c in received_calls if c["document_id"] == "doc_fallback")
    assert "Latency <= 150ms" in fallback_call["source_markdown"]

    # Verify manifest.json persisted imported & failed statuses cleanly
    final_manifest, _ = mgr.read_manifest(provider, str(root))
    ready_item = final_manifest.get_item("doc_ready")
    fallback_item = final_manifest.get_item("doc_fallback")
    broken_item = final_manifest.get_item("doc_broken")
    waiting_item = final_manifest.get_item("doc_waiting")

    assert ready_item is not None and ready_item.status == ManifestItemStatus.IMPORTED.value
    assert ready_item.ontology_revision == 11
    assert ready_item.imported_at is not None
    assert ready_item.error is None

    assert fallback_item is not None and fallback_item.status == ManifestItemStatus.IMPORTED.value
    assert fallback_item.ontology_revision == 12
    assert fallback_item.result_files is not None
    assert fallback_item.result_files.schema_file == "doc_fallback.schema.linkml.yaml"
    assert fallback_item.result_files.data_file == "doc_fallback.data.yaml"

    assert broken_item is not None and broken_item.status == ManifestItemStatus.FAILED.value
    assert broken_item.error == "Invalid LinkML slot range: 'NonExistentType'"

    assert waiting_item is not None and waiting_item.status == ManifestItemStatus.PENDING.value

    # Re-scan without force_reimport skips already imported items
    second = mgr.scan_and_import_completed(provider, str(root), import_fn=_fake_import_fn)
    assert second["eligible"] == 0
    assert second["imported_count"] == 0

    # force_reimport + doc_ids targets only doc_ready
    reimport = mgr.scan_and_import_completed(
        provider,
        str(root),
        import_fn=_fake_import_fn,
        doc_ids=["doc_ready"],
        force_reimport=True,
    )
    assert reimport["eligible"] == 1
    assert reimport["imported_count"] == 1
    assert reimport["results"][0]["doc_id"] == "doc_ready"
    assert reimport["results"][0]["ontology_revision"] == 13


def test_google_drive_rest_provider_root_file_helpers_create_and_patch() -> None:
    """Verify find_root_file, read_root_file, upsert_root_file (POST create & PATCH update)."""
    files_by_id: dict[str, dict[str, Any]] = {}
    recorded: list[tuple[str, str, dict[str, str]]] = []
    id_seq = 0
    rev_seq = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal id_seq, rev_seq
        path = request.url.path
        params = dict(request.url.params)
        recorded.append((request.method, path, params))

        assert request.headers.get("Authorization") == "Bearer ya29.test-handoff"

        # 1. List / search root files
        if request.method == "GET" and path == "/drive/v3/files":
            q = params.get("q", "")
            matched: list[dict[str, Any]] = []
            name_match = re.search(r"name = '([^']+)'", q)
            for rec in files_by_id.values():
                if rec["parent_id"] != ROOT_FOLDER_ID:
                    continue
                if name_match and rec["name"] != name_match.group(1):
                    continue
                matched.append(
                    {
                        "id": rec["id"],
                        "name": rec["name"],
                        "mimeType": rec["mimeType"],
                        "size": str(len(rec["content"])),
                        "modifiedTime": rec["modifiedTime"],
                        "headRevisionId": rec["headRevisionId"],
                        "version": rec["version"],
                        "webViewLink": rec["webViewLink"],
                    }
                )
            matched.sort(key=lambda r: r["modifiedTime"], reverse=True)
            return httpx.Response(200, json={"files": matched})

        # 2. Download raw bytes via alt=media
        if request.method == "GET" and path.startswith("/drive/v3/files/"):
            fid = path.split("/")[-1]
            assert params.get("alt") == "media"
            assert params.get("supportsAllDrives") == "true"
            rec = files_by_id.get(fid)
            if rec is None:
                return httpx.Response(404, json={"error": {"message": "File not found"}})
            return httpx.Response(
                200,
                content=rec["content"],
                headers={"Content-Type": rec["mimeType"]},
            )

        # 3. Create new file via multipart POST
        if request.method == "POST" and path == "/upload/drive/v3/files":
            assert params.get("uploadType") == "multipart"
            assert params.get("supportsAllDrives") == "true"
            ct = request.headers.get("Content-Type", "")
            assert ct.startswith("multipart/related; boundary=")
            boundary = ct.split("boundary=", 1)[1].strip()
            parts = request.content.split(f"--{boundary}".encode())
            meta_bytes = parts[1].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n")
            media_headers, media_body = parts[2].split(b"\r\n\r\n", 1)
            media_bytes = media_body.rstrip(b"\r\n")
            meta_json = json.loads(meta_bytes.decode("utf-8"))
            media_ct_line = media_headers.decode("utf-8").strip()
            media_ct = (
                media_ct_line.split(":", 1)[1].strip()
                if ":" in media_ct_line
                else "application/octet-stream"
            )

            id_seq += 1
            rev_seq += 1
            fid = f"drive-file-{id_seq}"
            rec = {
                "id": fid,
                "name": meta_json["name"],
                "parent_id": meta_json["parents"][0],
                "mimeType": media_ct,
                "content": media_bytes,
                "modifiedTime": f"2026-12-30T12:00:{rev_seq:02d}Z",
                "headRevisionId": f"rev-{rev_seq}",
                "version": str(rev_seq),
                "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
            }
            files_by_id[fid] = rec
            return httpx.Response(
                200,
                json={
                    "id": rec["id"],
                    "name": rec["name"],
                    "mimeType": rec["mimeType"],
                    "size": str(len(media_bytes)),
                    "modifiedTime": rec["modifiedTime"],
                    "headRevisionId": rec["headRevisionId"],
                    "version": rec["version"],
                    "webViewLink": rec["webViewLink"],
                },
            )

        # 4. In-place media update via PATCH
        if request.method == "PATCH" and path.startswith("/upload/drive/v3/files/"):
            fid = path.split("/")[-1]
            assert params.get("uploadType") == "media"
            assert params.get("supportsAllDrives") == "true"
            assert "headRevisionId" in params.get("fields", "")
            rec = files_by_id.get(fid)
            if rec is None:
                return httpx.Response(404, json={"error": {"message": "File not found"}})
            rev_seq += 1
            rec["content"] = request.content
            rec["mimeType"] = request.headers.get("Content-Type", rec["mimeType"])
            rec["modifiedTime"] = f"2026-12-30T12:00:{rev_seq:02d}Z"
            rec["headRevisionId"] = f"rev-{rev_seq}"
            rec["version"] = str(rev_seq)
            return httpx.Response(
                200,
                json={
                    "id": rec["id"],
                    "name": rec["name"],
                    "mimeType": rec["mimeType"],
                    "modifiedTime": rec["modifiedTime"],
                    "headRevisionId": rec["headRevisionId"],
                    "version": rec["version"],
                    "webViewLink": rec["webViewLink"],
                },
            )

        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    provider = GoogleDriveRestProvider(
        access_token="ya29.test-handoff",
        transport=httpx.MockTransport(handler),
    )
    try:
        # Initially missing
        assert provider.find_root_file(ROOT_FOLDER_ID, MANIFEST_FILENAME) is None
        assert provider.read_root_file(ROOT_FOLDER_ID, MANIFEST_FILENAME) is None

        # First upsert creates via POST multipart
        created = provider.upsert_root_file(
            ROOT_FOLDER_ID,
            MANIFEST_FILENAME,
            b'{"version":"1.0","items":[]}',
            content_type="application/json; charset=utf-8",
        )
        assert created["file_id"] == "drive-file-1"
        assert created["head_revision_id"] == "rev-1"
        assert created["version"] == "1"

        # Second upsert without explicit file_id locates existing file and PATCHes in-place!
        updated1 = provider.upsert_root_file(
            ROOT_FOLDER_ID,
            MANIFEST_FILENAME,
            b'{"version":"1.0","items":[{"doc_id":"a"}]}',
            content_type="application/json; charset=utf-8",
        )
        assert updated1["file_id"] == "drive-file-1"
        assert updated1["head_revision_id"] == "rev-2"

        # Third upsert with explicit file_id PATCHes directly in-place!
        updated2 = provider.upsert_root_file(
            ROOT_FOLDER_ID,
            MANIFEST_FILENAME,
            b'{"version":"1.0","items":[{"doc_id":"a"},{"doc_id":"b"}]}',
            content_type="application/json; charset=utf-8",
            file_id="drive-file-1",
        )
        assert updated2["file_id"] == "drive-file-1"
        assert updated2["head_revision_id"] == "rev-3"

        # Confirm zero duplicate manifest.json files exist on Drive
        manifest_files = [r for r in files_by_id.values() if r["name"] == MANIFEST_FILENAME]
        assert len(manifest_files) == 1

        # Confirm both POST create and PATCH update endpoints were invoked
        methods_and_paths = [(m, p) for m, p, _ in recorded]
        assert ("POST", "/upload/drive/v3/files") in methods_and_paths
        assert ("PATCH", "/upload/drive/v3/files/drive-file-1") in methods_and_paths

        # Confirm read_root_file returns latest bytes & revision metadata
        loaded = provider.read_root_file(ROOT_FOLDER_ID, MANIFEST_FILENAME)
        assert loaded is not None
        raw_bytes, meta = loaded
        assert json.loads(raw_bytes.decode("utf-8"))["items"] == [{"doc_id": "a"}, {"doc_id": "b"}]
        assert meta["head_revision_id"] == "rev-3"

        # Verify DriveManifestManager end-to-end against REST provider creates no duplicate files
        mgr = DriveManifestManager()
        # Reset manifest to valid AgentManifest first
        provider.upsert_root_file(
            ROOT_FOLDER_ID,
            MANIFEST_FILENAME,
            b'{"version":"1.0","updated_at":"2026-12-30T00:00:00Z","items":[]}',
            content_type="application/json; charset=utf-8",
            file_id="drive-file-1",
        )
        mgr.enqueue_source_document(
            provider,
            ROOT_FOLDER_ID,
            doc_id="doc_rest_1",
            title="REST Doc",
            markdown="# REST Doc\n",
            folder_name="doc-tor-storage",
        )
        mgr.enqueue_source_document(
            provider,
            ROOT_FOLDER_ID,
            doc_id="doc_rest_1",
            title="REST Doc Updated",
            markdown="# REST Doc v2\n",
            folder_name="doc-tor-storage",
        )
        # Drop handoff YAML outputs and verify regular list_files ignores all handoff artifacts
        provider.upsert_root_file(
            ROOT_FOLDER_ID,
            "doc_rest_1.schema.linkml.yaml",
            b"id: https://doc-tor.local/schemas/doc_rest_1\n",
            content_type="text/yaml",
        )
        provider.upsert_root_file(
            ROOT_FOLDER_ID,
            "doc_rest_1.data.yaml",
            b"entities: []\n",
            content_type="text/yaml",
        )

        # Ensure exact unique filenames in root (no duplicate manifest.json or AGENT_PROTOCOL.md)
        all_names = [r["name"] for r in files_by_id.values()]
        assert all_names.count(MANIFEST_FILENAME) == 1
        assert all_names.count(AGENT_PROTOCOL_FILENAME) == 1
        assert all_names.count("doc_rest_1.md") == 1

        # list_files excludes manifest/protocol control files while exposing LinkML YAML
        # artifacts so DriveSyncService.scan() can classify and match them.
        _, _, listed = provider.list_files(ROOT_FOLDER_ID, include_subfolders=False)
        assert [item.name for item in listed] == [
            "doc_rest_1.data.yaml",
            "doc_rest_1.md",
            "doc_rest_1.schema.linkml.yaml",
        ]
    finally:
        provider.close()
