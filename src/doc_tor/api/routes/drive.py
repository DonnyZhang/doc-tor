"""REST API routes for Google Drive watched folder discovery and automated ontology processing."""

from __future__ import annotations

import re
import sqlite3
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from doc_tor.api.drive_helpers import (
    attach_queued_drive_metadata,
    extract_drive_headers,
    format_content_hash,
    map_drive_http_error,
    reject_linkml_artifact_if_needed,
    require_drive_token,
    resolve_drive_context,
)
from doc_tor.drive.protocol import (
    AGENT_PROTOCOL_FILENAME,
    DEFAULT_DRIVE_FOLDER_NAME,
    render_agent_protocol_markdown,
)
from doc_tor.drive.service import _guess_artifact_content_type
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.gdrive import DriveSyncError

router = APIRouter(prefix="/drive", tags=["drive-sync"])


def _build_content_disposition(filename: str, *, inline: bool = False) -> str:
    disposition = "inline" if inline else "attachment"
    clean_name = (filename or "download").replace("\r", "").replace("\n", "").strip() or "download"
    ascii_fallback = re.sub(r'[^A-Za-z0-9._-]+', "_", clean_name).strip("._") or "download"
    encoded = quote(clean_name, safe="")
    return f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


def _restore_watch_from_headers(request: Request) -> Any:
    _, folder_id, folder_name = extract_drive_headers(request)
    if not folder_id:
        return None
    return _kb(request).drive.ensure_watch_from_context(folder_id, folder_name=folder_name)


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _drive_token(request: Request) -> str | None:
    token, _, _ = extract_drive_headers(request)
    return token


def _drive_folder_id(request: Request) -> str | None:
    _, folder_id, _ = extract_drive_headers(request)
    return folder_id or None


def _drive_folder_name(request: Request) -> str:
    _, _, folder_name = extract_drive_headers(request)
    return folder_name


def _require_drive_token(request: Request) -> str:
    return require_drive_token(request)


def _map_drive_error(exc: DriveSyncError) -> HTTPException:
    return map_drive_http_error(exc)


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
    folder_name: str = DEFAULT_DRIVE_FOLDER_NAME
    folder_ref: str = ""
    auto_process_mode: str = "manual_confirm"


class DriveStorageSyncRequest(BaseModel):
    folder_id: str = ""
    folder_name: str = ""
    folder_url: str = ""
    auto_process: bool | None = None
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


class EnqueuePendingRequest(BaseModel):
    folder_id: str | None = None
    folder_name: str = ""
    watch_id: str | None = None
    doc_ids: list[str] | None = None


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
    folder_id: str | None = Query(default=None),
) -> dict[str, Any]:
    token, effective_folder_id, _ = resolve_drive_context(
        request,
        query_folder_id=folder_id,
    )
    if not token:
        token = _require_drive_token(request)
    if not effective_folder_id:
        raise HTTPException(
            status_code=400,
            detail="folder_id query parameter or X-DocTor-Drive-Folder-Id header is required.",
        )
    try:
        return await run_in_threadpool(
            _kb(request).drive.list_user_storage_files,
            access_token=token,
            folder_id=effective_folder_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/storage/sync")
async def sync_drive_storage(
    request: Request,
    payload: DriveStorageSyncRequest | None = None,
) -> dict[str, Any]:
    body = payload or DriveStorageSyncRequest()
    token, effective_folder_id, effective_folder_name = resolve_drive_context(
        request,
        body_folder_id=body.folder_id,
        body_folder_name=body.folder_name,
    )
    if not token:
        token = _require_drive_token(request)
    if not effective_folder_id:
        raise HTTPException(
            status_code=400,
            detail="folder_id or X-DocTor-Drive-Folder-Id header is required.",
        )
    try:
        return await run_in_threadpool(
            _kb(request).drive.sync_user_storage,
            access_token=token,
            folder_id=effective_folder_id,
            folder_name=effective_folder_name,
            folder_url=body.folder_url,
            auto_process=body.auto_process,
            wait=body.wait,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/storage/files/{file_id}/download")
async def download_drive_storage_file(
    file_id: str,
    request: Request,
    inline: bool = Query(default=False),
) -> Response:
    token = _require_drive_token(request)
    try:
        data, filename, mime_type = await run_in_threadpool(
            _kb(request).drive.download_user_storage_file,
            access_token=token,
            file_id=file_id,
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    media_type = _guess_artifact_content_type(filename, fallback=mime_type) if inline else mime_type
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": _build_content_disposition(filename, inline=inline),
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
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    return kb.drive.get_status(watch_id=effective_watch_id)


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
    _restore_watch_from_headers(request)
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
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail="A Drive watch for this folder already exists.",
        ) from exc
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
    reject_linkml_artifact_if_needed(filename, data, rel_subdir=rel_subdir)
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
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = body.watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    try:
        return await run_in_threadpool(
            kb.drive.scan,
            watch_id=effective_watch_id,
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
    include_artifacts: bool = Query(default=False),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, Any]:
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    items = kb.drive.list_items(
        watch_id=effective_watch_id,
        status=status,
        query=q,
        include_artifacts=include_artifacts,
        limit=limit,
    )
    return {
        "counts": kb.drive.get_status(watch_id=effective_watch_id)["counts"],
        "data": [i.model_dump(mode="json") for i in items],
    }


@router.get("/items/{item_id}/artifacts/{artifact_ref:path}")
async def get_drive_item_artifact(
    item_id: str,
    artifact_ref: str,
    request: Request,
    inline: bool = Query(default=False),
) -> Response:
    """View or download a LinkML artifact strictly owned by ``item_id`` across providers."""
    try:
        filename, content_type, data = await run_in_threadpool(
            _kb(request).drive.read_drive_item_artifact,
            item_id,
            artifact_ref,
            access_token=_drive_token(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "Content-Disposition": _build_content_disposition(filename, inline=inline),
        },
    )


@router.post("/items/{item_id}/ignore")
def ignore_drive_item(item_id: str, request: Request) -> dict[str, Any]:
    try:
        item = _kb(request).drive.set_item_ignored(item_id, True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail=f"Drive sync item '{item_id}' not found")
    return item.model_dump(mode="json")


@router.post("/items/{item_id}/unignore")
def unignore_drive_item(item_id: str, request: Request) -> dict[str, Any]:
    try:
        item = _kb(request).drive.set_item_ignored(item_id, False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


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
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    effective_folder_id = (folder_id or "").strip() or _drive_folder_id(request)
    try:
        return await run_in_threadpool(
            kb.drive.get_agent_manifest,
            access_token=_drive_token(request),
            folder_id=effective_folder_id,
            folder_name=_drive_folder_name(request),
            watch_id=effective_watch_id,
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


def _format_content_hash(raw_hash: str) -> str:
    cleaned = (raw_hash or "").strip()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith("sha256:") else f"sha256:{cleaned}"


@router.post("/enqueue-pending")
async def enqueue_pending_documents(
    request: Request,
    payload: EnqueuePendingRequest | None = None,
) -> dict[str, Any]:
    """Batch-flush locally captured documents marked ``pending_drive_queue=True`` to Drive."""
    kb = _kb(request)
    body = payload or EnqueuePendingRequest()
    token, effective_folder_id, effective_folder_name = resolve_drive_context(
        request,
        body_folder_id=body.folder_id,
        body_folder_name=body.folder_name,
    )
    clean_watch_id = (body.watch_id or "").strip() or None

    if clean_watch_id and kb.db.get_drive_watch(clean_watch_id) is None:
        raise HTTPException(
            status_code=404,
            detail=f"Drive watch '{clean_watch_id}' not found.",
        )

    all_docs = await run_in_threadpool(kb.db.list_documents)
    requested_ids: set[str] | None = (
        {d.strip() for d in body.doc_ids if d and d.strip()}
        if body.doc_ids is not None
        else None
    )
    pending_docs = [
        doc
        for doc in all_docs
        if doc.metadata.get("pending_drive_queue") is True
        and (requested_ids is None or doc.id in requested_ids)
    ]

    if not pending_docs:
        return {
            "ok": True,
            "total_pending": 0,
            "enqueued_count": 0,
            "failed_count": 0,
            "results": [],
        }

    def _flush_all() -> dict[str, Any]:
        enqueued_count = 0
        failed_count = 0
        protocol_synced = False
        results: list[dict[str, Any]] = []

        for doc in pending_docs:
            doc_tags = (
                list(doc.metadata.get("tags") or [])
                if isinstance(doc.metadata.get("tags"), list)
                else []
            )
            source_type = str(
                doc.metadata.get("content_kind")
                or doc.metadata.get("source_type")
                or "document"
            )
            source_url = str(doc.metadata.get("source_url") or doc.source_path or "")
            try:
                enq = kb.drive.enqueue_agent_document(
                    doc_id=doc.id,
                    title=doc.title,
                    markdown=doc.markdown,
                    source_type=source_type,
                    source_url=source_url,
                    content_hash=format_content_hash(doc.content_hash),
                    tags=doc_tags,
                    access_token=token,
                    folder_id=effective_folder_id or None,
                    folder_name=effective_folder_name,
                    watch_id=clean_watch_id,
                    ensure_protocol=not protocol_synced,
                )
            except ValueError as exc:
                status = 404 if "not found" in str(exc).lower() else 400
                raise HTTPException(status_code=status, detail=str(exc)) from exc
            except DriveSyncError as exc:
                msg = str(exc)
                if (
                    "HTTP 401" in msg
                    or "HTTP 403" in msg
                    or "Missing Google Drive OAuth" in msg
                ):
                    raise _map_drive_error(exc) from exc
                failed_count += 1
                results.append(
                    {
                        "doc_id": doc.id,
                        "title": doc.title,
                        "status": "failed",
                        "drive_file_id": "",
                        "error": msg,
                    }
                )
                continue

            if enq.get("protocol_synced"):
                protocol_synced = True
            attach_queued_drive_metadata(
                kb,
                doc.id,
                enq,
                fallback_folder_id=effective_folder_id,
                fallback_folder_name=effective_folder_name,
                watch_id=clean_watch_id,
            )
            drive_file = enq.get("drive_file") or {}
            enqueued_count += 1
            results.append(
                {
                    "doc_id": doc.id,
                    "title": doc.title,
                    "status": "enqueued",
                    "drive_file_id": str(drive_file.get("file_id") or ""),
                    "error": None,
                }
            )

        return {
            "ok": failed_count == 0,
            "total_pending": len(pending_docs),
            "enqueued_count": enqueued_count,
            "failed_count": failed_count,
            "results": results,
        }

    return await run_in_threadpool(_flush_all)
