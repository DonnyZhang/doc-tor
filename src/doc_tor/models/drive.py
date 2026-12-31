"""Pydantic v2 domain models and helpers for Google Drive folder synchronization."""

from __future__ import annotations

import os
import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, unquote, urlparse

from pydantic import BaseModel, Field

from doc_tor.models.document import utc_now

_DRIVE_FOLDER_PATH_RE = re.compile(r"/folders/([A-Za-z0-9_-]+)")
_BARE_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{18,}$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_WINDOWS_FILE_URL_PATH_RE = re.compile(r"^/[A-Za-z]:(?:[\\/]|$)")

DriveSyncStatus = Literal[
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
]
DriveFileRole = Literal["source", "linkml_artifact"]
LinkMLCompletionSource = Literal[
    "linkml_subdir",
    "manifest_flat",
    "manual_import",
    "llm_pipeline",
]
LinkMLArtifactKind = Literal["linkml_schema", "linkml_data", "linkml_bundle"]


class DriveProviderKind(StrEnum):
    """Supported Google Drive folder provider backends."""

    AUTO = "auto"
    DRIVE_API = "drive_api"
    GDRIVE_CLI = "gdrive_cli"
    LOCAL_MIRROR = "local_mirror"


class AutoProcessMode(StrEnum):
    """Processing automation policy for discovered Drive documents."""

    MANUAL_CONFIRM = "manual_confirm"
    AUTO_ON_SCAN = "auto_on_scan"
    SCHEDULED_BACKGROUND = "scheduled_background"


class DriveItemStatus(StrEnum):
    """Lifecycle status of a discovered file inside a watched Drive folder."""

    PENDING_NEW = "pending_new"
    PENDING_UPDATED = "pending_updated"
    QUEUED = "queued"
    PROCESSING = "processing"
    LINKML_COMPLETED = "linkml_completed"
    LINKML_ARTIFACT = "linkml_artifact"
    PROCESSED = "processed"
    FAILED = "failed"
    IGNORED = "ignored"
    MISSING_REMOTE = "missing_remote"


class DriveSyncCounts(BaseModel):
    """Aggregated status counts for Drive sync items (pending_total excludes artifacts)."""

    total: int = 0
    pending_new: int = 0
    pending_updated: int = 0
    queued: int = 0
    processing: int = 0
    linkml_completed: int = 0
    linkml_artifacts: int = 0
    processed: int = 0
    failed: int = 0
    ignored: int = 0
    missing_remote: int = 0
    pending_total: int = 0


class DriveRemoteFile(BaseModel):
    """Normalized metadata for a remote or mirrored Drive document."""

    remote_file_id: str
    name: str
    rel_path: str
    mime_type: str = ""
    size_bytes: int = 0
    checksum: str = ""
    modified_at: str = ""
    version: str = ""
    head_revision_id: str = ""
    web_view_link: str = ""
    is_google_workspace_doc: bool = False
    export_mime_type: str = ""
    export_extension: str = ""
    subfolder_tags: list[str] = Field(default_factory=list)


class DriveWatchConfig(BaseModel):
    """Persisted configuration for a watched Google Drive folder."""

    id: str
    name: str
    folder_ref: str
    resolved_folder_id: str = ""
    folder_url: str = ""
    provider: str = "auto"
    include_subfolders: bool = True
    allowed_extensions: list[str] = Field(default_factory=list)
    default_domain: str = ""
    default_tags: list[str] = Field(default_factory=list)
    auto_process_mode: str = "manual_confirm"
    poll_interval_seconds: int = Field(default=300, ge=10)
    compile_wiki: bool = True
    retract_on_remote_delete: bool = False
    enabled: bool = True
    last_scanned_at: datetime | None = None
    last_synced_at: datetime | None = None
    last_error: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class LinkMLArtifactRef(BaseModel):
    """Structured descriptor for a paired LinkML artifact attached to a Drive source document."""

    remote_file_id: str = ""
    name: str
    rel_path: str
    kind: str = "yaml"
    web_view_link: str = ""
    size_bytes: int = 0
    modified_at: str = ""


class DriveSyncItem(BaseModel):
    """Persisted sync state linking a Drive file to doc-tor ingestion and ontology extraction."""

    id: str
    watch_id: str
    watch_name: str = ""
    remote_file_id: str
    name: str
    rel_path: str
    mime_type: str = ""
    detected_format: str = ""
    size_bytes: int = 0
    remote_checksum: str = ""
    remote_modified_at: str = ""
    remote_version: str = ""
    web_view_link: str = ""
    is_google_workspace_doc: bool = False
    export_mime_type: str = ""
    export_extension: str = ""
    subfolder_tags: list[str] = Field(default_factory=list)
    sync_status: str = "pending_new"
    file_role: DriveFileRole = "source"
    linkml_artifact_detected: bool = False
    linkml_artifact_files: list[str] = Field(default_factory=list)
    linkml_artifact_remote_ids: list[str] = Field(default_factory=list)
    linkml_artifacts: list[LinkMLArtifactRef] = Field(default_factory=list)
    linkml_completion_source: LinkMLCompletionSource | None = None
    linkml_artifact_kind: LinkMLArtifactKind | None = None
    task_list_status: str = ""
    task_list_progress: float | None = None
    task_list_error: str = ""
    is_processed_complete: bool = False
    current_stage: str = ""
    document_id: str | None = None
    last_run_id: str | None = None
    last_processed_checksum: str = ""
    last_processed_modified_at: str = ""
    last_processed_at: datetime | None = None
    extracted_summary: dict[str, Any] = Field(default_factory=dict)
    last_error: str = ""
    retry_count: int = 0
    discovered_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class DriveSyncJob(BaseModel):
    """Persisted execution record for a batch Drive ingestion/ontology sync job."""

    id: str
    watch_id: str | None = None
    trigger: str = "manual"
    status: str = "running"
    total_items: int = 0
    completed_items: int = 0
    failed_items: int = 0
    skipped_items: int = 0
    current_item_id: str = ""
    current_item_name: str = ""
    current_stage: str = ""
    ontology_revision_before: int = 0
    ontology_revision_after: int = 0
    item_results: list[dict[str, Any]] = Field(default_factory=list)
    error: str = ""
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None


class DriveScanResult(BaseModel):
    """Structured result summary returned by ``DriveSyncService.scan()``."""

    scanned_watches: int = 0
    total_discovered: int = 0
    pending_new: int = 0
    pending_updated: int = 0
    unchanged: int = 0
    missing_remote: int = 0
    auto_imported_count: int = 0
    auto_import_failed_count: int = 0
    errors: list[dict[str, str]] = Field(default_factory=list)
    auto_job: dict[str, Any] | None = None
    status_counts: dict[str, int] = Field(default_factory=dict)


def _drive_folder_url(folder_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}"


def parse_drive_folder_ref(folder_ref: str) -> dict[str, str]:
    """Classify a user-supplied folder reference as a Drive ID, local path, or Drive folder name.

    Returns ``{"kind": "drive_id" | "local_path" | "drive_name", "value": ..., "folder_url": ...}``.
    """
    raw = (folder_ref or "").strip()
    if not raw:
        return {"kind": "drive_name", "value": "", "folder_url": ""}

    if raw.startswith("gdrive://"):
        candidate = raw[len("gdrive://") :].split("?", 1)[0].split("#", 1)[0].strip("/")
        if candidate:
            return {
                "kind": "drive_id",
                "value": candidate,
                "folder_url": _drive_folder_url(candidate),
            }

    if raw.startswith(("http://", "https://")):
        parsed = urlparse(raw)
        host = parsed.netloc.lower()
        if "drive.google.com" in host:
            match = _DRIVE_FOLDER_PATH_RE.search(parsed.path)
            if match:
                folder_id = match.group(1)
                return {
                    "kind": "drive_id",
                    "value": folder_id,
                    "folder_url": _drive_folder_url(folder_id),
                }
            query_ids = parse_qs(parsed.query).get("id", [])
            if query_ids and query_ids[0].strip():
                folder_id = query_ids[0].strip()
                return {
                    "kind": "drive_id",
                    "value": folder_id,
                    "folder_url": _drive_folder_url(folder_id),
                }

    if raw.startswith("file://"):
        parsed = urlparse(raw)
        if parsed.netloc == "~":
            local_raw = "~" + unquote(parsed.path)
        elif parsed.netloc and parsed.netloc != "localhost":
            if re.fullmatch(r"[A-Za-z]:", parsed.netloc):
                local_raw = f"{parsed.netloc}{unquote(parsed.path)}"
            else:
                local_raw = f"/{parsed.netloc}{unquote(parsed.path)}"
        else:
            local_raw = unquote(parsed.path)
            if _WINDOWS_FILE_URL_PATH_RE.match(local_raw):
                local_raw = local_raw[1:]
        return {
            "kind": "local_path",
            "value": os.path.expanduser(local_raw),
            "folder_url": "",
        }

    if (
        raw in {".", ".."}
        or raw.startswith(("/", "./", "../", "~/", "~"))
        or _WINDOWS_DRIVE_RE.match(raw) is not None
    ):
        return {
            "kind": "local_path",
            "value": os.path.expanduser(raw),
            "folder_url": "",
        }

    if _BARE_DRIVE_ID_RE.fullmatch(raw) and not Path(raw).expanduser().exists():
        return {
            "kind": "drive_id",
            "value": raw,
            "folder_url": _drive_folder_url(raw),
        }

    return {"kind": "drive_name", "value": raw, "folder_url": ""}
