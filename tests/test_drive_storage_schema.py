"""Tests for Google Drive domain models, runtime settings, and SQLite schema v9 persistence."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from doc_tor.config import Settings
from doc_tor.models.drive import (
    AutoProcessMode,
    DriveItemStatus,
    DriveProviderKind,
    DriveRemoteFile,
    DriveSyncItem,
    DriveSyncJob,
    DriveWatchConfig,
    parse_drive_folder_ref,
)
from doc_tor.storage.database import SCHEMA_VERSION, Database


def test_drive_enums_and_model_defaults() -> None:
    assert DriveProviderKind.AUTO == "auto"
    assert DriveProviderKind.DRIVE_API == "drive_api"
    assert DriveProviderKind.GDRIVE_CLI == "gdrive_cli"
    assert DriveProviderKind.LOCAL_MIRROR == "local_mirror"

    assert AutoProcessMode.MANUAL_CONFIRM == "manual_confirm"
    assert AutoProcessMode.AUTO_ON_SCAN == "auto_on_scan"
    assert AutoProcessMode.SCHEDULED_BACKGROUND == "scheduled_background"

    assert {s.value for s in DriveItemStatus} == {
        "pending_new",
        "pending_updated",
        "queued",
        "processing",
        "linkml_completed",
        "linkml_artifact",
        "processed",
        "failed",
        "ignored",
        "missing_remote",
    }

    remote = DriveRemoteFile(
        remote_file_id="rf-1",
        name="Pillar3.pdf",
        rel_path="2026-Q4/Pillar3.pdf",
        subfolder_tags=["2026-Q4"],
    )
    assert remote.size_bytes == 0
    assert remote.is_google_workspace_doc is False
    assert remote.subfolder_tags == ["2026-Q4"]

    with pytest.raises(ValidationError):
        DriveWatchConfig(
            id="w-bad",
            name="Too Fast",
            folder_ref="/tmp/x",
            poll_interval_seconds=5,
        )


def test_parse_drive_folder_ref_urls_ids_paths_and_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fid = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
    expected_url = f"https://drive.google.com/drive/folders/{fid}"

    assert parse_drive_folder_ref(
        f"https://drive.google.com/drive/folders/{fid}?usp=sharing"
    ) == {"kind": "drive_id", "value": fid, "folder_url": expected_url}

    assert parse_drive_folder_ref(
        f"https://drive.google.com/drive/u/0/folders/{fid}"
    ) == {"kind": "drive_id", "value": fid, "folder_url": expected_url}

    assert parse_drive_folder_ref(f"https://drive.google.com/open?id={fid}") == {
        "kind": "drive_id",
        "value": fid,
        "folder_url": expected_url,
    }

    assert parse_drive_folder_ref(f"gdrive://{fid}") == {
        "kind": "drive_id",
        "value": fid,
        "folder_url": expected_url,
    }

    # Bare Drive folder ID (>= 18 chars, not an existing local path)
    assert parse_drive_folder_ref(fid) == {
        "kind": "drive_id",
        "value": fid,
        "folder_url": expected_url,
    }

    # Local paths
    assert parse_drive_folder_ref("/var/data/drive-mirror") == {
        "kind": "local_path",
        "value": "/var/data/drive-mirror",
        "folder_url": "",
    }
    assert parse_drive_folder_ref("./inbox/docs") == {
        "kind": "local_path",
        "value": "./inbox/docs",
        "folder_url": "",
    }
    assert parse_drive_folder_ref("../shared/docs") == {
        "kind": "local_path",
        "value": "../shared/docs",
        "folder_url": "",
    }
    assert parse_drive_folder_ref("~/GoogleDrive/Research") == {
        "kind": "local_path",
        "value": os.path.expanduser("~/GoogleDrive/Research"),
        "folder_url": "",
    }
    assert parse_drive_folder_ref("file:///tmp/my%20drive/folder") == {
        "kind": "local_path",
        "value": "/tmp/my drive/folder",
        "folder_url": "",
    }

    # Existing local directory with >= 18 chars should NOT be misclassified as a bare Drive ID
    monkeypatch.chdir(tmp_path)
    long_local_name = "local_folder_name_with_28_ch"
    (tmp_path / long_local_name).mkdir()
    assert parse_drive_folder_ref(long_local_name)["kind"] != "drive_id"

    # Human Drive folder names and short tokens
    assert parse_drive_folder_ref("  Enterprise Risk Disclosures  ") == {
        "kind": "drive_name",
        "value": "Enterprise Risk Disclosures",
        "folder_url": "",
    }
    assert parse_drive_folder_ref("short_folder_12") == {
        "kind": "drive_name",
        "value": "short_folder_12",
        "folder_url": "",
    }
    assert parse_drive_folder_ref("   ") == {
        "kind": "drive_name",
        "value": "",
        "folder_url": "",
    }


def test_settings_drive_env_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sa_file = tmp_path / "sa.json"
    sa_file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DOC_TOR_DRIVE_PROVIDER", "drive_api")
    monkeypatch.setenv("DOC_TOR_DRIVE_FOLDER_REF", "gdrive://1AbCdEfGhIjKlMnOpQr")
    monkeypatch.setenv("DOC_TOR_DRIVE_ACCESS_TOKEN", "tok-123")
    monkeypatch.setenv("DOC_TOR_DRIVE_REFRESH_TOKEN", "ref-456")
    monkeypatch.setenv("DOC_TOR_DRIVE_CLIENT_ID", "cid-789")
    monkeypatch.setenv("DOC_TOR_DRIVE_CLIENT_SECRET", "sec-000")
    monkeypatch.setenv("DOC_TOR_DRIVE_SERVICE_ACCOUNT_FILE", str(sa_file))
    monkeypatch.setenv("DOC_TOR_DRIVE_API_KEY", "api-key-xyz")
    monkeypatch.setenv("DOC_TOR_DRIVE_AUTO_POLL_ENABLED", "false")
    monkeypatch.setenv("DOC_TOR_DRIVE_DEFAULT_POLL_SECONDS", "45")

    s = Settings(_env_file=None)
    assert s.drive_provider == "drive_api"
    assert s.drive_folder_ref == "gdrive://1AbCdEfGhIjKlMnOpQr"
    assert s.drive_access_token == "tok-123"
    assert s.drive_refresh_token == "ref-456"
    assert s.drive_client_id == "cid-789"
    assert s.drive_client_secret == "sec-000"
    assert s.drive_service_account_file == sa_file
    assert s.drive_api_key == "api-key-xyz"
    assert s.drive_auto_poll_enabled is False
    assert s.drive_default_poll_seconds == 45

    with pytest.raises(ValidationError):
        Settings(_env_file=None, drive_default_poll_seconds=5)


def _build_v8_database(db_path: Path) -> None:
    """Construct a schema v8 SQLite database lacking the v9 Google Drive tables."""
    db = Database(db_path)
    try:
        db.initialize()
        with db.conn:
            db.conn.execute("DROP TABLE IF EXISTS drive_sync_items;")
            db.conn.execute("DROP TABLE IF EXISTS drive_sync_jobs;")
            db.conn.execute("DROP TABLE IF EXISTS drive_watch_configs;")
            db.conn.execute(
                "INSERT INTO kb_meta (key, value, updated_at) VALUES (?, ?, ?)",
                ("v8_marker", "preserved", datetime.now(UTC).isoformat()),
            )
            db.conn.execute("PRAGMA user_version = 8;")
    finally:
        db.close()


def test_migrate_v8_to_v9_matches_fresh_schema(tmp_path: Path) -> None:
    v8_path = tmp_path / "legacy_v8.db"
    fresh_path = tmp_path / "fresh_v9.db"
    _build_v8_database(v8_path)

    migrated_db = Database(v8_path)
    fresh_db = Database(fresh_path)
    try:
        assert migrated_db.schema_version() == 8
        migrated_db.initialize()
        fresh_db.initialize()

        assert SCHEMA_VERSION == 11
        assert migrated_db.schema_version() == 11
        assert fresh_db.schema_version() == 11
        assert migrated_db.get_meta("v8_marker") == "preserved"

        drive_tables = ("drive_watch_configs", "drive_sync_items", "drive_sync_jobs")
        for tbl in drive_tables:
            mig_cols = [
                (r["name"], r["type"], r["notnull"], r["dflt_value"], r["pk"])
                for r in migrated_db.conn.execute(f"PRAGMA table_info({tbl})").fetchall()
            ]
            fresh_cols = [
                (r["name"], r["type"], r["notnull"], r["dflt_value"], r["pk"])
                for r in fresh_db.conn.execute(f"PRAGMA table_info({tbl})").fetchall()
            ]
            assert mig_cols == fresh_cols, f"Column mismatch on {tbl}"

        expected_indexes = {
            "idx_drive_items_watch_status",
            "idx_drive_items_status_updated",
            "idx_drive_items_document_id",
            "idx_drive_jobs_started_at",
            "idx_drive_jobs_status",
        }
        for target_db in (migrated_db, fresh_db):
            idx_names = {
                str(r["name"])
                for r in target_db.conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ).fetchall()
            }
            assert expected_indexes.issubset(idx_names)
    finally:
        migrated_db.close()
        fresh_db.close()


def test_drive_watch_item_job_crud_unique_upsert_cascade_and_detach(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "drive_crud.db")
    db.initialize()
    try:
        t0 = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)
        t1 = t0 + timedelta(minutes=5)
        t2 = t0 + timedelta(minutes=10)

        watch1 = DriveWatchConfig(
            id="watch-1",
            name="Risk Folder",
            folder_ref="gdrive://1AbCdEfGhIjKlMnOpQr",
            resolved_folder_id="1AbCdEfGhIjKlMnOpQr",
            folder_url="https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQr",
            provider="drive_api",
            allowed_extensions=[".pdf", ".md"],
            default_domain="banking_risk",
            default_tags=["pillar3", "2026"],
            auto_process_mode="manual_confirm",
            poll_interval_seconds=120,
            compile_wiki=True,
            retract_on_remote_delete=True,
            enabled=True,
            created_at=t0,
            updated_at=t0,
        )
        watch2 = DriveWatchConfig(
            id="watch-2",
            name="Archive Mirror",
            folder_ref="/tmp/archive-mirror",
            provider="local_mirror",
            enabled=False,
            created_at=t1,
            updated_at=t1,
        )

        saved_w1 = db.upsert_drive_watch(watch1)
        db.upsert_drive_watch(watch2)
        assert saved_w1.name == "Risk Folder"
        assert saved_w1.allowed_extensions == [".pdf", ".md"]
        assert saved_w1.default_tags == ["pillar3", "2026"]
        assert saved_w1.retract_on_remote_delete is True

        # Upsert preserves original created_at while updating mutable fields
        updated_w1 = db.upsert_drive_watch(
            watch1.model_copy(
                update={
                    "name": "Basel Risk Folder",
                    "last_scanned_at": t2,
                    "created_at": t2,
                    "updated_at": t2,
                }
            )
        )
        assert updated_w1.name == "Basel Risk Folder"
        assert updated_w1.created_at == t0
        assert updated_w1.last_scanned_at == t2
        assert len(db.list_drive_watches()) == 2
        assert [w.id for w in db.list_drive_watches(enabled_only=True)] == ["watch-1"]

        # Insert sync items
        item_a = DriveSyncItem(
            id="item-a",
            watch_id="watch-1",
            remote_file_id="rf-hsbc",
            name="HSBC_Pillar3.pdf",
            rel_path="2026-Q4/HSBC_Pillar3.pdf",
            mime_type="application/pdf",
            detected_format="pdf",
            size_bytes=4096,
            remote_checksum="md5-v1",
            subfolder_tags=["2026-Q4"],
            sync_status="processed",
            document_id="doc-hsbc",
            last_run_id="run-1",
            last_processed_checksum="md5-v1",
            last_processed_modified_at="2026-12-29T12:00:00Z",
            last_processed_at=t1,
            extracted_summary={"entities": 5, "domain": "banking_risk"},
            discovered_at=t0,
            updated_at=t1,
        )
        saved_a = db.upsert_drive_sync_item(item_a)
        assert saved_a.watch_name == "Basel Risk Folder"
        assert saved_a.extracted_summary == {"entities": 5, "domain": "banking_risk"}

        # Unique (watch_id, remote_file_id) upsert even when caller supplies a new item.id!
        re_upserted_a = db.upsert_drive_sync_item(
            item_a.model_copy(
                update={
                    "id": "new-random-uuid",
                    "remote_checksum": "md5-v2",
                    "sync_status": "pending_updated",
                    "discovered_at": t2,
                    "updated_at": t2,
                }
            )
        )
        assert re_upserted_a.id == "item-a"
        assert re_upserted_a.discovered_at == t0
        assert re_upserted_a.remote_checksum == "md5-v2"
        assert re_upserted_a.sync_status == "pending_updated"
        by_remote = db.get_drive_sync_item_by_remote("watch-1", "rf-hsbc")
        assert by_remote is not None and by_remote.id == "item-a"

        # Restore item_a to processed on doc-hsbc and add more items across watches
        db.upsert_drive_sync_item(
            re_upserted_a.model_copy(
                update={"sync_status": "processed", "updated_at": t2}
            )
        )
        item_b = db.upsert_drive_sync_item(
            DriveSyncItem(
                id="item-b",
                watch_id="watch-1",
                remote_file_id="rf-gdoc",
                name="Board_Notes",
                rel_path="Notes/Board_Notes",
                mime_type="application/vnd.google-apps.document",
                is_google_workspace_doc=True,
                export_mime_type="text/markdown",
                export_extension=".md",
                sync_status="processing",
                current_stage="ontology",
                discovered_at=t0,
                updated_at=t0,
            )
        )
        item_c = db.upsert_drive_sync_item(
            DriveSyncItem(
                id="item-c",
                watch_id="watch-2",
                remote_file_id="rf-local-1",
                name="Summary.md",
                rel_path="Summary.md",
                sync_status="processed",
                document_id="doc-other",
                last_processed_checksum="sha-other",
                extracted_summary={"entities": 2},
                discovered_at=t0,
                updated_at=t0,
            )
        )
        assert item_b.is_google_workspace_doc is True
        assert item_c.watch_name == "Archive Mirror"

        # Ordering: processing items surface ahead of processed items
        listed_w1 = db.list_drive_sync_items(watch_id="watch-1")
        assert [i.id for i in listed_w1] == ["item-b", "item-a"]
        assert all(i.watch_name == "Basel Risk Folder" for i in listed_w1)

        # Filtering by statuses and search query
        assert [
            i.id for i in db.list_drive_sync_items(statuses=["processing"])
        ] == ["item-b"]
        assert [
            i.id for i in db.list_drive_sync_items(query="2026-q4")
        ] == ["item-a"]

        # Counts by status
        assert db.count_drive_sync_items_by_status() == {
            "processing": 1,
            "processed": 2,
        }
        assert db.count_drive_sync_items_by_status("watch-1") == {
            "processing": 1,
            "processed": 1,
        }

        # Direct SQLite UNIQUE constraint check on (watch_id, remote_file_id)
        with pytest.raises(sqlite3.IntegrityError):
            db.conn.execute(
                """
                INSERT INTO drive_sync_items (
                    id, watch_id, remote_file_id, name, rel_path, discovered_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "dup-raw",
                    "watch-1",
                    "rf-hsbc",
                    "dup.pdf",
                    "dup.pdf",
                    t0.isoformat(),
                    t0.isoformat(),
                ),
            )

        # Detach deleted KB document resets linked sync item back to pending_new
        detached_count = db.detach_deleted_document_from_drive_items("doc-hsbc")
        assert detached_count == 1
        assert db.detach_deleted_document_from_drive_items("doc-nonexistent") == 0

        reset_a = db.get_drive_sync_item("item-a")
        assert reset_a is not None
        assert reset_a.sync_status == "pending_new"
        assert reset_a.document_id is None
        assert reset_a.last_processed_checksum == ""
        assert reset_a.last_processed_modified_at == ""
        assert reset_a.last_processed_at is None
        assert reset_a.extracted_summary == {}

        # Unrelated processed item remains intact
        still_c = db.get_drive_sync_item("item-c")
        assert still_c is not None and still_c.document_id == "doc-other"

        # DriveSyncJob CRUD
        job1 = db.upsert_drive_sync_job(
            DriveSyncJob(
                id="job-1",
                watch_id="watch-1",
                trigger="manual_selection",
                status="running",
                total_items=2,
                current_item_id="item-b",
                current_item_name="Board_Notes",
                current_stage="ontology",
                ontology_revision_before=3,
                started_at=t0,
            )
        )
        assert job1.status == "running"

        db.upsert_drive_sync_job(
            job1.model_copy(
                update={
                    "status": "completed",
                    "completed_items": 2,
                    "current_item_id": "",
                    "current_item_name": "",
                    "current_stage": "",
                    "ontology_revision_after": 5,
                    "item_results": [{"item_id": "item-b", "status": "processed"}],
                    "finished_at": t1,
                }
            )
        )
        db.upsert_drive_sync_job(
            DriveSyncJob(
                id="job-2",
                watch_id="watch-2",
                trigger="scheduled_poll",
                status="failed",
                error="network timeout",
                started_at=t2,
                finished_at=t2,
            )
        )

        fetched_job1 = db.get_drive_sync_job("job-1")
        assert fetched_job1 is not None
        assert fetched_job1.status == "completed"
        assert fetched_job1.ontology_revision_after == 5
        assert fetched_job1.item_results == [{"item_id": "item-b", "status": "processed"}]
        assert fetched_job1.finished_at == t1

        assert [j.id for j in db.list_drive_sync_jobs()] == ["job-2", "job-1"]
        assert [j.id for j in db.list_drive_sync_jobs(watch_id="watch-1")] == ["job-1"]
        assert [j.id for j in db.list_drive_sync_jobs(status="failed")] == ["job-2"]

        # Cascade deletion: deleting watch-1 cascades to delete item-a and item-b, leaving item-c
        assert db.delete_drive_watch("watch-1") is True
        assert db.delete_drive_watch("watch-1") is False
        assert db.get_drive_watch("watch-1") is None
        assert db.get_drive_sync_item("item-a") is None
        assert db.get_drive_sync_item("item-b") is None
        assert db.get_drive_sync_item("item-c") is not None
    finally:
        db.close()
