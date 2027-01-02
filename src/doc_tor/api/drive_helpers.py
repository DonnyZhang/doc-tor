"""Shared helper utilities for Google Drive API routes and LinkML upload guards."""

from __future__ import annotations

from urllib.parse import unquote

from fastapi import HTTPException, Request

from doc_tor.api.auth import AUTH_ERROR_HEADER, ERR_DRIVE_AUTH_REQUIRED
from doc_tor.drive.protocol import (
    LINKML_ARTIFACT_REJECT_MESSAGE,
    classify_yaml_artifact,
    is_linkml_artifact_kind,
)
from doc_tor.drive.protocol import (
    normalize_content_hash as _strip_hash_prefix,
)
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


def require_drive_token(request_or_token: Request | str | None) -> str:
    """Return Google Drive OAuth token from a Request or raw string, or raise HTTP 401."""
    if isinstance(request_or_token, Request):
        token, _, _ = extract_drive_headers(request_or_token)
    else:
        token = (request_or_token or "").strip() or None
    if not token:
        raise HTTPException(
            status_code=401,
            detail={
                "code": ERR_DRIVE_AUTH_REQUIRED,
                "message": (
                    "Google Drive OAuth token required. Please sign in with Google and "
                    "authorize Drive access "
                    "(请先使用 Google 账号登录并授权 Google Drive 访问)."
                ),
            },
            headers={AUTH_ERROR_HEADER: ERR_DRIVE_AUTH_REQUIRED},
        )
    return token


def require_drive_folder(folder_id: str) -> str:
    """Return stripped Google Drive folder ID or raise HTTP 400 when not configured."""
    cleaned = (folder_id or "").strip()
    if not cleaned:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "drive_folder_not_configured",
                "message": "请先配置 Google Drive 同步目录后再上传或同步。",
            },
        )
    return cleaned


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
        return HTTPException(
            status_code=401,
            detail={"code": ERR_DRIVE_AUTH_REQUIRED, "message": msg},
            headers={AUTH_ERROR_HEADER: ERR_DRIVE_AUTH_REQUIRED},
        )
    return HTTPException(status_code=502, detail=msg)


def normalize_content_hash(raw_hash: str | None, *, with_prefix: bool = False) -> str:
    """Normalize a content hash; optionally format with a ``sha256:`` prefix."""
    stripped = _strip_hash_prefix(raw_hash)
    if not stripped:
        return ""
    return f"sha256:{stripped}" if with_prefix else stripped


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
