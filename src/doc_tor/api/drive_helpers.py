"""Shared helper utilities for Google Drive API routes and LinkML upload guards."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote

from fastapi import HTTPException, Request

from doc_tor.drive.protocol import (
    LINKML_ARTIFACT_REJECT_MESSAGE,
    classify_yaml_artifact,
    is_linkml_artifact_kind,
)
from doc_tor.drive.protocol import (
    normalize_content_hash as _strip_hash_prefix,
)
from doc_tor.models.document import utc_now
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.gdrive import DriveSyncError


def extract_drive_headers(request: Request) -> tuple[str | None, str, str]:
    """Extract ``(access_token, folder_id, folder_name)`` from Drive HTTP headers."""
    token = (
        request.headers.get("x-doctor-drive-token")
        or request.headers.get("x-google-drive-token")
        or ""
    ).strip() or None
    folder_id = (
        request.headers.get("x-doctor-drive-folder-id")
        or request.headers.get("x-google-drive-folder-id")
        or ""
    ).strip()
    raw_name = (
        request.headers.get("x-doctor-drive-folder-name")
        or request.headers.get("x-google-drive-folder-name")
        or ""
    ).strip()
    folder_name = unquote(raw_name) if raw_name else ""
    return token, folder_id, folder_name


def resolve_drive_context(
    request: Request,
    *,
    body_folder_id: str | None = None,
    body_folder_name: str | None = None,
    query_folder_id: str | None = None,
    query_folder_name: str | None = None,
) -> tuple[str | None, str, str]:
    """Resolve Drive token/folder_id/folder_name with priority: body > query > headers."""
    hdr_token, hdr_folder_id, hdr_folder_name = extract_drive_headers(request)
    folder_id = (
        (body_folder_id or "").strip()
        or (query_folder_id or "").strip()
        or hdr_folder_id
    )
    folder_name = (
        (body_folder_name or "").strip()
        or (query_folder_name or "").strip()
        or hdr_folder_name
    )
    return hdr_token, folder_id, folder_name


def require_drive_token(request: Request) -> str:
    """Return Google Drive OAuth token from headers or raise HTTP 401."""
    token, _, _ = extract_drive_headers(request)
    if not token:
        raise HTTPException(
            status_code=401,
            detail=(
                "Google Drive OAuth token required. Please sign in with Google and "
                "authorize Drive access "
                "(请先使用 Google 账号登录并授权 Google Drive 访问)."
            ),
        )
    return token


def map_drive_http_error(exc: DriveSyncError) -> HTTPException:
    """Translate ``DriveSyncError`` into an appropriate FastAPI ``HTTPException``."""
    from doc_tor.storage.drive_providers import DriveAuthError

    msg = str(exc)
    low = msg.lower()
    if "HTTP 403" in msg:
        return HTTPException(status_code=403, detail=msg)
    if "HTTP 404" in msg:
        return HTTPException(status_code=404, detail=msg)
    if (
        isinstance(exc, DriveAuthError)
        or "HTTP 401" in msg
        or "Missing Google Drive OAuth" in msg
        or "credentials are not configured" in low
    ):
        return HTTPException(status_code=401, detail=msg)
    return HTTPException(status_code=502, detail=msg)


def has_agent_drive_context(
    kb: KnowledgeBase,
    token: str | None,
    folder_id: str,
) -> bool:
    """Return True if an explicit Drive OAuth context or local mirror watch is available."""
    if token and folder_id:
        return True
    return any(
        w.provider == "local_mirror"
        for w in kb.db.list_drive_watches(enabled_only=True)
    )


def normalize_content_hash(raw_hash: str | None, *, with_prefix: bool = False) -> str:
    """Normalize a content hash; optionally format with a ``sha256:`` prefix."""
    stripped = _strip_hash_prefix(raw_hash)
    if not stripped:
        return ""
    return f"sha256:{stripped}" if with_prefix else stripped


def format_content_hash(raw_hash: str | None) -> str:
    """Format a content hash with the canonical ``sha256:`` prefix for manifest entries."""
    return normalize_content_hash(raw_hash, with_prefix=True)


def reject_linkml_artifact_if_needed(
    filename: str,
    data: bytes,
    *,
    rel_subdir: str = "",
) -> None:
    """Raise HTTP 400 if an uploaded file is detected as a processed LinkML YAML artifact."""
    kind = classify_yaml_artifact(
        filename,
        data,
        parent_dir_name=rel_subdir or None,
        rel_path=f"{rel_subdir.strip('/')}/{filename}" if rel_subdir.strip("/") else filename,
    )
    if is_linkml_artifact_kind(kind):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "linkml_artifact_not_ingestible",
                "message": LINKML_ARTIFACT_REJECT_MESSAGE,
                "artifact_kind": kind,
            },
        )


def attach_queued_drive_metadata(
    kb: KnowledgeBase,
    doc_id: str,
    queue_res: dict[str, Any],
    *,
    fallback_folder_id: str = "",
    fallback_folder_name: str = "",
    watch_id: str | None = None,
) -> None:
    """Persist Drive handoff metadata on ``documents`` and register in ``drive_sync_items``."""
    if not doc_id:
        return
    doc = kb.db.get_document(doc_id)
    if doc is None:
        return
    drive_file = queue_res.get("drive_file") or {}
    resolved_folder_id = str(queue_res.get("folder_id") or fallback_folder_id or "")
    resolved_folder_name = str(queue_res.get("folder_name") or fallback_folder_name or "")
    source_file = str(queue_res.get("source_file") or f"{doc_id}.md")

    updated_meta = dict(doc.metadata)
    updated_meta["drive_file_id"] = str(drive_file.get("file_id") or "")
    updated_meta["drive_folder_id"] = resolved_folder_id
    if resolved_folder_name:
        updated_meta["drive_folder_name"] = resolved_folder_name
    updated_meta["drive_rel_path"] = source_file
    web_link = str(drive_file.get("web_view_link") or "")
    if web_link:
        updated_meta["drive_web_view_link"] = web_link
    updated_meta["storage_backend"] = "google_drive_api"
    updated_meta["ontology_status"] = "pending_agent"
    updated_meta["pending_drive_queue"] = False
    kb.db.upsert_document(
        doc.model_copy(update={"metadata": updated_meta, "updated_at": utc_now()})
    )

    # Register the queued <doc_id>.md file as a non-pending managed source item so
    # subsequent scans do not rediscover it as pending_new and run LLM extraction.
    kb.drive.mark_agent_queued_item(
        doc_id=doc_id,
        drive_file=drive_file,
        source_file=source_file,
        folder_id=resolved_folder_id,
        folder_name=resolved_folder_name,
        watch_id=watch_id,
        content_hash=doc.content_hash,
    )


def mark_pending_drive_queue(kb: KnowledgeBase, doc_id: str) -> None:
    """Mark a locally captured document as waiting to be flushed to the Drive agent queue."""
    if not doc_id:
        return
    doc = kb.db.get_document(doc_id)
    if doc is None:
        return
    updated_meta = dict(doc.metadata)
    updated_meta["pending_drive_queue"] = True
    updated_meta["ontology_status"] = "pending_agent"
    kb.db.upsert_document(
        doc.model_copy(update={"metadata": updated_meta, "updated_at": utc_now()})
    )
