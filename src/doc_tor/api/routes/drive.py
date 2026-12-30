"""REST API routes for Google Drive watched folder discovery and automated ontology processing."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from doc_tor.drive.protocol import (
    AGENT_PROTOCOL_FILENAME,
    render_agent_protocol_markdown,
)
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.gdrive import DriveSyncError

router = APIRouter(prefix="/drive", tags=["drive-sync"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _drive_token(request: Request) -> str | None:
    raw = (
        request.headers.get("x-doctor-drive-token")
        or request.headers.get("x-google-drive-token")
        or ""
    ).strip()
    return raw or None


def _drive_folder_id(request: Request) -> str | None:
    raw = (
        request.headers.get("x-doctor-drive-folder-id")
        or request.headers.get("x-google-drive-folder-id")
        or ""
    ).strip()
    return raw or None


def _drive_folder_name(request: Request) -> str:
    raw = (
        request.headers.get("x-doctor-drive-folder-name")
        or request.headers.get("x-google-drive-folder-name")
        or ""
    ).strip()
    return unquote(raw) if raw else ""


def _require_drive_token(request: Request) -> str:
    tok = _drive_token(request)
    if not tok:
        raise HTTPException(
            status_code=401,
            detail=(
                "Google Drive OAuth token required. Please sign in with Google and "
                "authorize Drive access (请先使用 Google 账号登录并授权 Google Drive 访问)."
            ),
        )
    return tok


def _map_drive_error(exc: DriveSyncError) -> HTTPException:
    msg = str(exc)
    if "HTTP 401" in msg or "Missing Google Drive OAuth" in msg:
        return HTTPException(status_code=401, detail=msg)
    if "HTTP 403" in msg:
        return HTTPException(status_code=403, detail=msg)
    if "HTTP 404" in msg:
        return HTTPException(status_code=404, detail=msg)
    return HTTPException(status_code=502, detail=msg)


class TestDriveConnectionRequest(BaseModel):
    folder_ref: str
    provider: str = "auto"


class CreateDriveWatchRequest(BaseModel):
    name: str = ""
    folder_ref: str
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


class UpdateDriveWatchRequest(BaseModel):
    name: str | None = None
    folder_ref: str | None = None
    provider: str | None = None
    include_subfolders: bool | None = None
    allowed_extensions: list[str] | None = None
    default_domain: str | None = None
    default_tags: list[str] | None = None
    auto_process_mode: str | None = None
    poll_interval_seconds: int | None = Field(default=None, ge=10)
    compile_wiki: bool | None = None
    retract_on_remote_delete: bool | None = None
    enabled: bool | None = None


class ScanDriveRequest(BaseModel):
    watch_id: str | None = None
    auto_process: bool | None = None


class ProcessDriveRequest(BaseModel):
    watch_id: str | None = None
    item_ids: list[str] | None = None
    include_updated: bool = True
    retry_failed: bool = False
    wait: bool = False


class DriveStorageSetupRequest(BaseModel):
    mode: str = "create"
    folder_name: str = "doc-tor-storage"
    folder_ref: str = ""
    auto_process_mode: str = "manual_confirm"


class DriveStorageSyncRequest(BaseModel):
    folder_id: str
    folder_name: str = ""
    folder_url: str = ""
    auto_process: bool = True
    wait: bool = False


class SyncProtocolRequest(BaseModel):
    folder_id: str | None = None
    folder_name: str | None = None
    watch_id: str | None = None


class DriveImportLinkMLRequest(BaseModel):
    folder_id: str | None = None
    watch_id: str | None = None
    doc_ids: list[str] | None = None
    force_reimport: bool = False


@router.get("/storage/about")
async def get_drive_storage_about(request: Request) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.get_user_storage_about,
            access_token=token,
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/storage/setup")
async def setup_drive_storage(
    payload: DriveStorageSetupRequest,
    request: Request,
) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.setup_user_storage,
            access_token=token,
            mode=payload.mode,
            folder_name=payload.folder_name,
            folder_ref=payload.folder_ref,
            auto_process_mode=payload.auto_process_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/storage/files")
async def list_drive_storage_files(
    request: Request,
    folder_id: str = Query(..., min_length=1),
) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.list_user_storage_files,
            access_token=token,
            folder_id=folder_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/storage/sync")
async def sync_drive_storage(
    payload: DriveStorageSyncRequest,
    request: Request,
) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.sync_user_storage,
            access_token=token,
            folder_id=payload.folder_id,
            folder_name=payload.folder_name,
            folder_url=payload.folder_url,
            auto_process=payload.auto_process,
            wait=payload.wait,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/storage/files/{file_id}/download")
async def download_drive_storage_file(file_id: str, request: Request) -> Response:
    token = _require_drive_token(request)
    try:
        data, filename, mime_type = await run_in_threadpool(
            _kb(request).drive.download_user_storage_file,
            access_token=token,
            file_id=file_id,
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=mime_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
        },
    )


@router.delete("/storage/files/{file_id}")
async def trash_drive_storage_file(
    file_id: str,
    request: Request,
    permanent: bool = Query(default=False),
) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.trash_user_storage_file,
            access_token=token,
            file_id=file_id,
            permanent=permanent,
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/status")
def get_drive_status(
    request: Request,
    watch_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return _kb(request).drive.get_status(watch_id=watch_id)


@router.post("/test-connection")
async def test_drive_connection(
    payload: TestDriveConnectionRequest,
    request: Request,
) -> dict[str, Any]:
    return await run_in_threadpool(
        _kb(request).drive.test_connection,
        folder_ref=payload.folder_ref,
        provider=payload.provider,
        access_token=_drive_token(request),
    )


@router.get("/watches")
def list_drive_watches(
    request: Request,
    enabled_only: bool = Query(default=False),
) -> dict[str, Any]:
    watches = _kb(request).drive.list_watches(enabled_only=enabled_only)
    return {"data": [w.model_dump(mode="json") for w in watches]}


@router.post("/watches")
def create_drive_watch(
    payload: CreateDriveWatchRequest,
    request: Request,
) -> dict[str, Any]:
    try:
        watch = _kb(request).drive.create_watch(
            name=payload.name,
            folder_ref=payload.folder_ref,
            provider=payload.provider,
            include_subfolders=payload.include_subfolders,
            allowed_extensions=payload.allowed_extensions,
            default_domain=payload.default_domain,
            default_tags=payload.default_tags,
            auto_process_mode=payload.auto_process_mode,
            poll_interval_seconds=payload.poll_interval_seconds,
            compile_wiki=payload.compile_wiki,
            retract_on_remote_delete=payload.retract_on_remote_delete,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return watch.model_dump(mode="json")


@router.patch("/watches/{watch_id}")
def update_drive_watch(
    watch_id: str,
    payload: UpdateDriveWatchRequest,
    request: Request,
) -> dict[str, Any]:
    try:
        updated = _kb(request).drive.update_watch(
            watch_id,
            **payload.model_dump(exclude_unset=True),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Drive watch '{watch_id}' not found")
    return updated.model_dump(mode="json")


@router.delete("/watches/{watch_id}")
def delete_drive_watch(
    watch_id: str,
    request: Request,
    retract_documents: bool = Query(default=False),
) -> dict[str, Any]:
    deleted = _kb(request).drive.delete_watch(watch_id, retract_documents=retract_documents)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Drive watch '{watch_id}' not found")
    return {"deleted": True}


@router.post("/watches/{watch_id}/upload")
async def upload_to_drive_watch(
    watch_id: str,
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    rel_subdir: str = Form(""),
) -> dict[str, Any]:
    kb = _kb(request)
    max_bytes = kb.settings.max_upload_bytes
    chunk_size = 64 * 1024
    chunks: list[bytes] = []
    total = 0
    while True:
        remaining = max_bytes + 1 - total
        chunk = await file.read(min(chunk_size, remaining))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum allowed size of {max_bytes} bytes.",
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    filename = file.filename or "uploaded.txt"
    try:
        uploaded = await run_in_threadpool(
            kb.drive.upload_to_watch,
            watch_id,
            filename=filename,
            data=data,
            rel_subdir=rel_subdir,
            access_token=_drive_token(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    return uploaded.model_dump(mode="json")


@router.post("/scan")
async def scan_drive_watches(
    request: Request,
    payload: ScanDriveRequest | None = None,
) -> dict[str, Any]:
    body = payload or ScanDriveRequest()
    try:
        return await run_in_threadpool(
            _kb(request).drive.scan,
            watch_id=body.watch_id,
            trigger="api",
            auto_process=body.auto_process,
            wait_auto=False,
            access_token=_drive_token(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/items")
def list_drive_items(
    request: Request,
    watch_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, Any]:
    kb = _kb(request)
    items = kb.drive.list_items(watch_id=watch_id, status=status, query=q, limit=limit)
    return {
        "counts": kb.drive.get_status(watch_id=watch_id)["counts"],
        "data": [i.model_dump(mode="json") for i in items],
    }


@router.post("/items/{item_id}/ignore")
def ignore_drive_item(item_id: str, request: Request) -> dict[str, Any]:
    item = _kb(request).drive.set_item_ignored(item_id, True)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Drive sync item '{item_id}' not found")
    return item.model_dump(mode="json")


@router.post("/items/{item_id}/unignore")
def unignore_drive_item(item_id: str, request: Request) -> dict[str, Any]:
    item = _kb(request).drive.set_item_ignored(item_id, False)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Drive sync item '{item_id}' not found")
    return item.model_dump(mode="json")


@router.post("/items/{item_id}/retract")
def retract_drive_item(
    item_id: str,
    request: Request,
    remove_record: bool = Query(default=True),
) -> dict[str, Any]:
    try:
        return _kb(request).drive.retract_item(item_id, remove_record=remove_record)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/process")
async def process_drive_items(
    request: Request,
    payload: ProcessDriveRequest | None = None,
) -> dict[str, Any]:
    body = payload or ProcessDriveRequest()
    job = await run_in_threadpool(
        _kb(request).drive.start_processing,
        watch_id=body.watch_id,
        item_ids=body.item_ids,
        include_updated=body.include_updated,
        retry_failed=body.retry_failed,
        trigger="api",
        wait=body.wait,
        access_token=_drive_token(request),
    )
    return job.model_dump(mode="json")


@router.get("/jobs")
def list_drive_jobs(
    request: Request,
    watch_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    jobs = _kb(request).drive.list_jobs(watch_id=watch_id, limit=limit)
    return {"data": [j.model_dump(mode="json") for j in jobs]}


@router.get("/jobs/{job_id}")
def get_drive_job(job_id: str, request: Request) -> dict[str, Any]:
    job = _kb(request).drive.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Drive sync job '{job_id}' not found")
    return job.model_dump(mode="json")


@router.post("/jobs/{job_id}/cancel")
def cancel_drive_job(job_id: str, request: Request) -> dict[str, Any]:
    job = _kb(request).drive.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Drive sync job '{job_id}' not found")
    return job.model_dump(mode="json")


@router.get("/protocol")
def get_agent_protocol(
    request: Request,
    folder_name: str = Query(default=""),
) -> dict[str, Any]:
    """Return the standalone offline-agent LinkML modeling protocol Markdown."""
    resolved_name = (folder_name or "").strip() or _drive_folder_name(request)
    return {
        "filename": AGENT_PROTOCOL_FILENAME,
        "content": render_agent_protocol_markdown(folder_name=resolved_name),
    }


@router.get("/manifest")
async def get_agent_manifest(
    request: Request,
    folder_id: str | None = Query(default=None),
    watch_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read the flat-root ``manifest.json`` offline-agent handoff queue."""
    effective_folder_id = (folder_id or "").strip() or _drive_folder_id(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.get_agent_manifest,
            access_token=_drive_token(request),
            folder_id=effective_folder_id,
            folder_name=_drive_folder_name(request),
            watch_id=watch_id,
        )
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/protocol/sync")
async def sync_agent_protocol(
    request: Request,
    payload: SyncProtocolRequest | None = None,
) -> dict[str, Any]:
    """Write or refresh ``AGENT_PROTOCOL.md`` in the flat Drive root."""
    body = payload or SyncProtocolRequest()
    effective_folder_id = (body.folder_id or "").strip() or _drive_folder_id(request)
    effective_folder_name = (body.folder_name or "").strip() or _drive_folder_name(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.sync_agent_protocol,
            access_token=_drive_token(request),
            folder_id=effective_folder_id,
            folder_name=effective_folder_name,
            watch_id=body.watch_id,
        )
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/import-linkml")
async def import_drive_linkml_results(
    request: Request,
    payload: DriveImportLinkMLRequest | None = None,
) -> dict[str, Any]:
    """Scan ``manifest.json`` for completed offline-agent LinkML outputs and import them."""
    body = payload or DriveImportLinkMLRequest()
    effective_folder_id = (body.folder_id or "").strip() or _drive_folder_id(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.import_agent_linkml_results,
            access_token=_drive_token(request),
            folder_id=effective_folder_id,
            folder_name=_drive_folder_name(request),
            watch_id=body.watch_id,
            doc_ids=body.doc_ids,
            force_reimport=body.force_reimport,
        )
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc

