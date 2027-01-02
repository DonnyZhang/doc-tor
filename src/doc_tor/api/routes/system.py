"""系统级快照备份/恢复管理路由（受网关鉴权保护）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from doc_tor.api.drive_helpers import extract_drive_headers, map_drive_http_error
from doc_tor.drive.snapshot import SnapshotConfigurationError
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.drive_providers import assert_local_mirror_allowed
from doc_tor.storage.gdrive import DriveSyncError

router = APIRouter(prefix="/system", tags=["system"])


class SnapshotRestoreRequest(BaseModel):
    folder_id: str | None = None
    expected_sha256: str | None = None


class SnapshotBackupRequest(BaseModel):
    folder_id: str | None = None


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _check_explicit_folder_guard(request: Request, folder_id: str | None) -> None:
    cleaned = (folder_id or "").strip()
    if not cleaned:
        return
    try:
        assert_local_mirror_allowed(_kb(request).settings, provider="auto", folder_ref=cleaned)
    except DriveSyncError as exc:
        raise map_drive_http_error(exc) from exc


@router.get("/snapshot/status")
async def get_snapshot_status(
    request: Request,
    folder_id: str | None = Query(default=None),
    check_remote: bool = Query(default=True),
) -> dict[str, Any]:
    token, hdr_folder_id, _ = extract_drive_headers(request)
    effective_folder = (folder_id or "").strip() or hdr_folder_id or None
    _check_explicit_folder_guard(request, effective_folder)
    try:
        return await run_in_threadpool(
            _kb(request).snapshot.status,
            access_token=token,
            folder_id=effective_folder,
            check_remote=check_remote,
        )
    except DriveSyncError as exc:
        raise map_drive_http_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/snapshot/backup")
async def backup_snapshot(
    request: Request,
    payload: SnapshotBackupRequest | None = None,
) -> dict[str, Any]:
    token, hdr_folder_id, _ = extract_drive_headers(request)
    body_folder = (payload.folder_id or "").strip() if payload is not None else ""
    effective_folder = body_folder or hdr_folder_id or None
    _check_explicit_folder_guard(request, effective_folder)
    try:
        return await run_in_threadpool(
            _kb(request).snapshot.backup,
            access_token=token,
            folder_id=effective_folder,
        )
    except SnapshotConfigurationError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "snapshot_folder_not_configured", "message": str(exc)},
        ) from exc
    except DriveSyncError as exc:
        raise map_drive_http_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/snapshot/restore")
async def restore_snapshot(
    request: Request,
    payload: SnapshotRestoreRequest | None = None,
) -> dict[str, Any]:
    token, hdr_folder_id, _ = extract_drive_headers(request)
    body_folder = (payload.folder_id or "").strip() if payload is not None else ""
    expected_sha256 = (payload.expected_sha256 or "").strip() if payload is not None else ""
    effective_folder = body_folder or hdr_folder_id or None
    _check_explicit_folder_guard(request, effective_folder)
    try:
        return await run_in_threadpool(
            _kb(request).snapshot.restore,
            access_token=token,
            folder_id=effective_folder,
            expected_sha256=expected_sha256 or None,
        )
    except SnapshotConfigurationError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "snapshot_folder_not_configured", "message": str(exc)},
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "snapshot_not_found", "message": str(exc)},
        ) from exc
    except DriveSyncError as exc:
        raise map_drive_http_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "snapshot_invalid", "message": str(exc)},
        ) from exc
