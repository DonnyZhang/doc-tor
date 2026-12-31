"""Document ingestion, upload, listing, retrieval, and deletion routes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from doc_tor.ingestion.markdown_normalizer import build_document_markdown_export
from doc_tor.ingestion.url_loader import UrlFetchError
from doc_tor.models.document import Document, DocumentFormat, utc_now
from doc_tor.ontology.linkml_importer import LinkMLImportError
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.gdrive import DriveSyncError

router = APIRouter(prefix="/documents", tags=["documents"])

_FORMAT_EXTENSIONS: dict[str, str] = {
    "markdown": ".md",
    "text": ".txt",
    "html": ".html",
    "json": ".json",
    "csv": ".csv",
    "yaml": ".yaml",
    "python": ".py",
}


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _drive_headers(request: Request) -> tuple[str | None, str, str]:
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


def _map_drive_http_error(exc: DriveSyncError) -> HTTPException:
    msg = str(exc)
    if "HTTP 401" in msg or "Missing Google Drive OAuth" in msg:
        return HTTPException(status_code=401, detail=msg)
    if "HTTP 403" in msg:
        return HTTPException(status_code=403, detail=msg)
    if "HTTP 404" in msg:
        return HTTPException(status_code=404, detail=msg)
    return HTTPException(status_code=502, detail=msg)


def _has_agent_drive_context(
    kb: KnowledgeBase,
    token: str | None,
    folder_id: str,
) -> bool:
    if token and folder_id:
        return True
    return any(
        w.provider == "local_mirror"
        for w in kb.db.list_drive_watches(enabled_only=True)
    )


def _format_content_hash(raw_hash: str) -> str:
    cleaned = (raw_hash or "").strip()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith("sha256:") else f"sha256:{cleaned}"


def _attach_queued_drive_metadata(
    kb: KnowledgeBase,
    doc_id: str,
    queue_res: dict[str, Any],
    *,
    fallback_folder_id: str = "",
    fallback_folder_name: str = "",
) -> None:
    if not doc_id:
        return
    doc = kb.db.get_document(doc_id)
    if doc is None:
        return
    drive_file = queue_res.get("drive_file") or {}
    updated_meta = dict(doc.metadata)
    updated_meta["drive_file_id"] = str(drive_file.get("file_id") or "")
    updated_meta["drive_folder_id"] = str(queue_res.get("folder_id") or fallback_folder_id)
    folder_name = str(queue_res.get("folder_name") or fallback_folder_name)
    if folder_name:
        updated_meta["drive_folder_name"] = folder_name
    updated_meta["drive_rel_path"] = str(queue_res.get("source_file") or f"{doc_id}.md")
    web_link = str(drive_file.get("web_view_link") or "")
    if web_link:
        updated_meta["drive_web_view_link"] = web_link
    updated_meta["storage_backend"] = "google_drive_api"
    updated_meta["ontology_status"] = "pending_agent"
    updated_meta["pending_drive_queue"] = False
    kb.db.upsert_document(
        doc.model_copy(update={"metadata": updated_meta, "updated_at": utc_now()})
    )


def _mark_pending_drive_queue(kb: KnowledgeBase, doc_id: str) -> None:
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


def _safe_text_filename(title: str, fmt: DocumentFormat) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (title or "").strip()).strip(" ._")
    if not cleaned:
        cleaned = "document"
    ext = _FORMAT_EXTENSIONS.get(fmt.value, ".md")
    if not cleaned.lower().endswith(ext):
        cleaned = f"{cleaned[:120]}{ext}"
    return cleaned


class TextIngestRequest(BaseModel):
    title: str
    content: str
    format: DocumentFormat = DocumentFormat.MARKDOWN
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] | None = None
    compile_wiki: bool = True
    save_to_drive: bool | None = None
    drive_folder_id: str | None = None
    drive_folder_name: str | None = None
    defer_ontology: bool = False
    queue_for_agent: bool = False
    fallback_local_if_no_drive_token: bool = False


class UrlIngestRequest(BaseModel):
    url: str
    title: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] | None = None
    compile_wiki: bool = True
    save_to_drive: bool | None = None
    drive_folder_id: str | None = None
    drive_folder_name: str | None = None
    defer_ontology: bool = False
    queue_for_agent: bool = False
    fallback_local_if_no_drive_token: bool = False


class QueueDriveRequest(BaseModel):
    drive_folder_id: str | None = None
    drive_folder_name: str | None = None


class ImportLinkMLRequest(BaseModel):
    schema_yaml: str
    data_yaml: str
    document_id: str | None = None
    document_title: str = ""
    source_url: str = ""
    source_markdown: str | None = None
    compile_wiki: bool = True


def _normalize_tags(tags: list[str]) -> list[str]:
    """Trim, drop empty entries, and deduplicate tags case-insensitively preserving order."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in tags:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            normalized.append(cleaned)
    return normalized


def _merge_ingest_metadata(
    metadata: dict[str, Any],
    tags: list[str] | None,
) -> dict[str, Any]:
    """Merge optional top-level tags into metadata['tags'], normalized and deduplicated."""
    merged = dict(metadata)
    raw_meta_tags = merged.get("tags")
    combined: list[str] = []
    has_tags_input = False
    if isinstance(raw_meta_tags, list):
        combined.extend(str(t) for t in raw_meta_tags)
        has_tags_input = True
    elif isinstance(raw_meta_tags, str):
        combined.extend(raw_meta_tags.split(","))
        has_tags_input = True
    if tags is not None:
        combined.extend(tags)
        has_tags_input = True
    if has_tags_input:
        normalized = _normalize_tags(combined)
        if normalized:
            merged["tags"] = normalized
        elif "tags" in merged:
            merged["tags"] = []
    return merged


@router.post("/ingest")
async def ingest_text(payload: TextIngestRequest, request: Request) -> dict[str, Any]:
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (payload.drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (payload.drive_folder_name or hdr_folder_name or "").strip()

    if payload.queue_for_agent:
        has_explicit_drive = bool(hdr_token and target_folder_id)
        if payload.fallback_local_if_no_drive_token and not has_explicit_drive:
            merged_metadata["pending_drive_queue"] = True
            merged_metadata["ontology_status"] = "pending_agent"
            res = await run_in_threadpool(
                kb.ingest_text,
                content=payload.content,
                title=payload.title,
                fmt=payload.format,
                metadata=merged_metadata,
                compile_wiki=payload.compile_wiki,
                defer_ontology=True,
            )
            res["ontology_deferred"] = True
            res["drive_queued"] = False
            res["pending_drive_queue"] = True
            res["drive_queue_reason"] = "missing_drive_token"
            return res

        if not _has_agent_drive_context(kb, hdr_token, target_folder_id):
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive OAuth token and folder ID are required to queue documents "
                    "for offline Agent analysis "
                    "(请先授权并绑定 Google Drive 目录后再加入离线 Agent 队列)."
                ),
            )
        merged_metadata["ontology_status"] = "pending_agent"
        res = await run_in_threadpool(
            kb.ingest_text,
            content=payload.content,
            title=payload.title,
            fmt=payload.format,
            metadata=merged_metadata,
            compile_wiki=payload.compile_wiki,
            defer_ontology=True,
        )
        doc_id = str(res.get("document_id") or "")
        doc = kb.db.get_document(doc_id) if doc_id else None
        doc_tags = (
            list(merged_metadata.get("tags") or [])
            if isinstance(merged_metadata.get("tags"), list)
            else []
        )
        try:
            queue_res = await run_in_threadpool(
                kb.drive.enqueue_agent_document,
                doc_id=doc_id,
                title=doc.title if doc else payload.title,
                markdown=doc.markdown if doc else payload.content,
                source_type=str(merged_metadata.get("source_type") or "document"),
                source_url=str(merged_metadata.get("source_url") or ""),
                content_hash=_format_content_hash(doc.content_hash if doc else ""),
                tags=doc_tags,
                access_token=hdr_token,
                folder_id=target_folder_id or None,
                folder_name=target_folder_name,
                ensure_protocol=True,
            )
        except DriveSyncError as exc:
            if payload.fallback_local_if_no_drive_token:
                await run_in_threadpool(_mark_pending_drive_queue, kb, doc_id)
                res["ontology_deferred"] = True
                res["drive_queued"] = False
                res["pending_drive_queue"] = True
                res["drive_queue_reason"] = "drive_auth_expired"
                return res
            raise _map_drive_http_error(exc) from exc

        await run_in_threadpool(
            _attach_queued_drive_metadata,
            kb,
            doc_id,
            queue_res,
            fallback_folder_id=target_folder_id,
            fallback_folder_name=target_folder_name,
        )
        res["ontology_deferred"] = True
        res["drive_queued"] = True
        res["pending_drive_queue"] = False
        res["drive_file"] = queue_res["drive_file"]
        res["manifest_item"] = queue_res["manifest_item"]
        res["protocol_synced"] = queue_res["protocol_synced"]
        return res

    should_save_drive = (
        payload.save_to_drive
        if payload.save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )

    if should_save_drive:
        if not hdr_token or not target_folder_id:
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive storage is enabled but missing OAuth token or folder ID "
                    "(请先重新授权 Google Drive 后再保存文档)."
                ),
            )
        filename = _safe_text_filename(payload.title, payload.format)
        data_bytes = payload.content.encode("utf-8")
        try:
            remote, watch = await run_in_threadpool(
                kb.drive.upload_user_file,
                access_token=hdr_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=filename,
                data=data_bytes,
            )
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

        merged_metadata.update(
            {
                "storage_backend": "google_drive_api",
                "drive_file_id": remote.remote_file_id,
                "drive_folder_id": target_folder_id,
                "drive_folder_name": watch.name,
                "drive_watch_id": watch.id,
                "drive_rel_path": remote.rel_path,
                "drive_web_view_link": remote.web_view_link,
                "drive_checksum": remote.checksum,
                "drive_mime_type": remote.mime_type,
            }
        )
        source_path = f"gdrive://{watch.id}/{remote.remote_file_id}"
        ingest_kwargs: dict[str, Any] = {
            "content": payload.content,
            "title": payload.title,
            "fmt": payload.format,
            "source_path": source_path,
            "metadata": merged_metadata,
            "compile_wiki": payload.compile_wiki,
        }
        if payload.defer_ontology:
            ingest_kwargs["defer_ontology"] = True
        res = await run_in_threadpool(kb.ingest_text, **ingest_kwargs)
        doc_id = str(res.get("document_id") or "")
        if doc_id:
            await run_in_threadpool(
                kb.drive.mark_uploaded_item_processed,
                watch,
                remote,
                document_id=doc_id,
                ingest_res=res,
            )
        res["drive_file"] = remote.model_dump(mode="json")
        return res

    plain_kwargs: dict[str, Any] = {
        "content": payload.content,
        "title": payload.title,
        "fmt": payload.format,
        "metadata": merged_metadata,
        "compile_wiki": payload.compile_wiki,
    }
    if payload.defer_ontology:
        plain_kwargs["defer_ontology"] = True
    return await run_in_threadpool(kb.ingest_text, **plain_kwargs)


@router.post("/ingest-url")
async def ingest_url(payload: UrlIngestRequest, request: Request) -> dict[str, Any]:
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (payload.drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (payload.drive_folder_name or hdr_folder_name or "").strip()

    if payload.queue_for_agent:
        has_explicit_drive = bool(hdr_token and target_folder_id)
        if not payload.fallback_local_if_no_drive_token and not _has_agent_drive_context(
            kb, hdr_token, target_folder_id
        ):
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive OAuth token and folder ID are required to queue URLs "
                    "for offline Agent analysis "
                    "(请先授权并绑定 Google Drive 目录后再加入离线 Agent 队列)."
                ),
            )
        try:
            fetched_title, markdown, fetch_meta = await run_in_threadpool(
                kb.url_loader.fetch, payload.url
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except UrlFetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        url_lower = payload.url.lower()
        is_x_url = (
            fetch_meta.get("source") == "x"
            or str(fetch_meta.get("content_kind") or "").startswith("x_")
            or "x.com" in url_lower
            or "twitter.com" in url_lower
        )
        source_type = "x_post" if is_x_url else "url"

        combined_meta = {**fetch_meta, **merged_metadata}
        fetch_tags = fetch_meta.get("tags") if isinstance(fetch_meta.get("tags"), list) else []
        user_tags = (
            merged_metadata.get("tags") if isinstance(merged_metadata.get("tags"), list) else []
        )
        all_tags = _normalize_tags([*fetch_tags, *user_tags])
        if all_tags:
            combined_meta["tags"] = all_tags
        combined_meta["source_type"] = source_type
        combined_meta.setdefault("source_url", payload.url)
        combined_meta["ontology_status"] = "pending_agent"

        resolved_title = (payload.title or "").strip() or fetched_title
        resolved_source_url = str(combined_meta.get("source_url") or payload.url)

        if payload.fallback_local_if_no_drive_token and not has_explicit_drive:
            combined_meta["pending_drive_queue"] = True
            res = await run_in_threadpool(
                kb.ingest_text,
                content=markdown,
                title=resolved_title,
                fmt=DocumentFormat.MARKDOWN,
                source_path=resolved_source_url,
                metadata=combined_meta,
                compile_wiki=payload.compile_wiki,
                defer_ontology=True,
            )
            res["ontology_deferred"] = True
            res["drive_queued"] = False
            res["pending_drive_queue"] = True
            res["drive_queue_reason"] = "missing_drive_token"
            return res

        res = await run_in_threadpool(
            kb.ingest_text,
            content=markdown,
            title=resolved_title,
            fmt=DocumentFormat.MARKDOWN,
            source_path=resolved_source_url,
            metadata=combined_meta,
            compile_wiki=payload.compile_wiki,
            defer_ontology=True,
        )
        doc_id = str(res.get("document_id") or "")
        doc = kb.db.get_document(doc_id) if doc_id else None
        try:
            queue_res = await run_in_threadpool(
                kb.drive.enqueue_agent_document,
                doc_id=doc_id,
                title=doc.title if doc else resolved_title,
                markdown=doc.markdown if doc else markdown,
                source_type=source_type,
                source_url=resolved_source_url,
                content_hash=_format_content_hash(doc.content_hash if doc else ""),
                tags=all_tags,
                access_token=hdr_token,
                folder_id=target_folder_id or None,
                folder_name=target_folder_name,
                ensure_protocol=True,
            )
        except DriveSyncError as exc:
            if payload.fallback_local_if_no_drive_token:
                await run_in_threadpool(_mark_pending_drive_queue, kb, doc_id)
                res["ontology_deferred"] = True
                res["drive_queued"] = False
                res["pending_drive_queue"] = True
                res["drive_queue_reason"] = "drive_auth_expired"
                return res
            raise _map_drive_http_error(exc) from exc

        await run_in_threadpool(
            _attach_queued_drive_metadata,
            kb,
            doc_id,
            queue_res,
            fallback_folder_id=target_folder_id,
            fallback_folder_name=target_folder_name,
        )
        res["ontology_deferred"] = True
        res["drive_queued"] = True
        res["pending_drive_queue"] = False
        res["drive_file"] = queue_res["drive_file"]
        res["manifest_item"] = queue_res["manifest_item"]
        res["protocol_synced"] = queue_res["protocol_synced"]
        return res

    should_save_drive = (
        payload.save_to_drive
        if payload.save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )
    if should_save_drive:
        if not hdr_token or not target_folder_id:
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive storage is enabled but missing OAuth token or folder ID "
                    "(请先重新授权 Google Drive 后再保存网页文档)."
                ),
            )
        try:
            fetched_title, markdown, fetch_meta = await run_in_threadpool(
                kb.url_loader.fetch, payload.url
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except UrlFetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        resolved_title = (payload.title or "").strip() or fetched_title
        filename = _safe_text_filename(resolved_title, DocumentFormat.MARKDOWN)
        try:
            remote, watch = await run_in_threadpool(
                kb.drive.upload_user_file,
                access_token=hdr_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=filename,
                data=markdown.encode("utf-8"),
            )
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

        combined_meta = {**fetch_meta, **merged_metadata}
        fetch_tags = fetch_meta.get("tags") if isinstance(fetch_meta.get("tags"), list) else []
        user_tags = (
            merged_metadata.get("tags") if isinstance(merged_metadata.get("tags"), list) else []
        )
        all_tags = _normalize_tags([*fetch_tags, *user_tags])
        if all_tags:
            combined_meta["tags"] = all_tags
        combined_meta.update(
            {
                "source_url": payload.url,
                "storage_backend": "google_drive_api",
                "drive_file_id": remote.remote_file_id,
                "drive_folder_id": target_folder_id,
                "drive_folder_name": watch.name,
                "drive_watch_id": watch.id,
                "drive_rel_path": remote.rel_path,
                "drive_web_view_link": remote.web_view_link,
                "drive_checksum": remote.checksum,
                "drive_mime_type": remote.mime_type,
            }
        )
        ingest_kwargs: dict[str, Any] = {
            "content": markdown,
            "title": resolved_title,
            "fmt": DocumentFormat.MARKDOWN,
            "source_path": payload.url,
            "metadata": combined_meta,
            "compile_wiki": payload.compile_wiki,
        }
        if payload.defer_ontology:
            ingest_kwargs["defer_ontology"] = True
        res = await run_in_threadpool(kb.ingest_text, **ingest_kwargs)
        doc_id = str(res.get("document_id") or "")
        if doc_id:
            await run_in_threadpool(
                kb.drive.mark_uploaded_item_processed,
                watch,
                remote,
                document_id=doc_id,
                ingest_res=res,
            )
        res["drive_file"] = remote.model_dump(mode="json")
        return res

    url_kwargs: dict[str, Any] = {
        "url": payload.url,
        "title": payload.title,
        "metadata": merged_metadata,
        "compile_wiki": payload.compile_wiki,
    }
    if payload.defer_ontology:
        url_kwargs["defer_ontology"] = True
    try:
        return await run_in_threadpool(kb.ingest_url, **url_kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UrlFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class UpdateDocumentRequest(BaseModel):
    title: str | None = None
    tags: list[str] | None = None
    metadata: dict[str, Any] | None = None


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    compile_wiki: bool = Form(True),
    tags: str = Form(""),
    save_to_drive: bool | None = Form(None),
    drive_folder_id: str = Form(""),
    drive_folder_name: str = Form(""),
    defer_ontology: bool = Form(False),
    queue_for_agent: bool = Form(False),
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
    parsed_tags = _normalize_tags(tags.split(",")) if tags else []
    extra_metadata: dict[str, Any] = {"tags": parsed_tags} if parsed_tags else {}

    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (drive_folder_name or hdr_folder_name or "").strip()

    if queue_for_agent:
        if not _has_agent_drive_context(kb, hdr_token, target_folder_id):
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive OAuth token and folder ID are required to queue uploaded "
                    "files for offline Agent analysis "
                    "(请先授权并绑定 Google Drive 目录后再加入离线 Agent 队列)."
                ),
            )
        extra_metadata["ontology_status"] = "pending_agent"
        try:
            res = await run_in_threadpool(
                kb.ingest_bytes,
                data=data,
                filename=filename,
                compile_wiki=compile_wiki,
                metadata=extra_metadata,
                defer_ontology=True,
            )
        except ImportError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc

        doc_id = str(res.get("document_id") or "")
        doc = kb.db.get_document(doc_id) if doc_id else None
        try:
            queue_res = await run_in_threadpool(
                kb.drive.enqueue_agent_document,
                doc_id=doc_id,
                title=doc.title if doc else Path(filename).stem,
                markdown=(
                    doc.markdown if doc else data.decode("utf-8", errors="replace")
                ),
                source_type="upload",
                source_url="",
                content_hash=_format_content_hash(doc.content_hash if doc else ""),
                tags=parsed_tags,
                access_token=hdr_token,
                folder_id=target_folder_id or None,
                folder_name=target_folder_name,
                ensure_protocol=True,
            )
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

        await run_in_threadpool(
            _attach_queued_drive_metadata,
            kb,
            doc_id,
            queue_res,
            fallback_folder_id=target_folder_id,
            fallback_folder_name=target_folder_name,
        )
        res["ontology_deferred"] = True
        res["drive_queued"] = True
        res["pending_drive_queue"] = False
        res["drive_file"] = queue_res["drive_file"]
        res["manifest_item"] = queue_res["manifest_item"]
        res["protocol_synced"] = queue_res["protocol_synced"]
        return res

    should_save_drive = (
        save_to_drive
        if save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )

    remote_file = None
    bound_watch = None
    source_path: str | None = None

    if should_save_drive:
        if not hdr_token or not target_folder_id:
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive storage is enabled but missing OAuth token or folder ID "
                    "(请先重新授权 Google Drive 后再上传文件)."
                ),
            )
        try:
            remote_file, bound_watch = await run_in_threadpool(
                kb.drive.upload_user_file,
                access_token=hdr_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=filename,
                data=data,
            )
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

        extra_metadata.update(
            {
                "storage_backend": "google_drive_api",
                "drive_file_id": remote_file.remote_file_id,
                "drive_folder_id": target_folder_id,
                "drive_folder_name": bound_watch.name,
                "drive_watch_id": bound_watch.id,
                "drive_rel_path": remote_file.rel_path,
                "drive_web_view_link": remote_file.web_view_link,
                "drive_checksum": remote_file.checksum,
                "drive_mime_type": remote_file.mime_type,
            }
        )
        source_path = f"gdrive://{bound_watch.id}/{remote_file.remote_file_id}"

    bytes_kwargs: dict[str, Any] = {
        "data": data,
        "filename": filename,
        "compile_wiki": compile_wiki,
        "metadata": extra_metadata or None,
        "source_path": source_path,
    }
    if defer_ontology:
        bytes_kwargs["defer_ontology"] = True
    try:
        res = await run_in_threadpool(kb.ingest_bytes, **bytes_kwargs)
    except ImportError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc

    if remote_file is not None and bound_watch is not None:
        doc_id = str(res.get("document_id") or "")
        if doc_id:
            await run_in_threadpool(
                kb.drive.mark_uploaded_item_processed,
                bound_watch,
                remote_file,
                document_id=doc_id,
                ingest_res=res,
            )
        res["drive_file"] = remote_file.model_dump(mode="json")

    return res


@router.post("/import-linkml")
async def import_linkml_package(
    payload: ImportLinkMLRequest,
    request: Request,
) -> dict[str, Any]:
    """Validate and idempotently import a paired LinkML schema + data YAML package."""
    kb = _kb(request)
    try:
        return await run_in_threadpool(
            kb.import_linkml_package,
            schema_yaml=payload.schema_yaml,
            data_yaml=payload.data_yaml,
            document_id=payload.document_id,
            document_title=payload.document_title,
            source_url=payload.source_url,
            source_markdown=payload.source_markdown,
            compile_wiki=payload.compile_wiki,
        )
    except LinkMLImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc



@router.get("", response_model=list[Document])
def list_documents(request: Request, tag: str | None = None) -> list[Document]:
    docs = _kb(request).db.list_documents()
    if tag is None or not tag.strip():
        return docs
    target = tag.strip().lower()
    filtered: list[Document] = []
    for doc in docs:
        doc_tags = doc.metadata.get("tags")
        if isinstance(doc_tags, list) and any(
            isinstance(t, str) and t.strip().lower() == target for t in doc_tags
        ):
            filtered.append(doc)
    return filtered


@router.get("/tags")
def list_document_tags(request: Request) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    canonical: dict[str, str] = {}
    for doc in _kb(request).db.list_documents():
        doc_tags = doc.metadata.get("tags")
        if not isinstance(doc_tags, list):
            continue
        seen_in_doc: set[str] = set()
        for raw in doc_tags:
            if not isinstance(raw, str):
                continue
            cleaned = raw.strip()
            if not cleaned:
                continue
            key = cleaned.lower()
            if key in seen_in_doc:
                continue
            seen_in_doc.add(key)
            canonical.setdefault(key, cleaned)
            counts[key] = counts.get(key, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], canonical[item[0]].lower()))
    return [{"tag": canonical[key], "count": count} for key, count in ranked]


@router.get("/runs/recent")
def list_recent_processing_runs(
    request: Request,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    bounded_limit = max(1, min(limit, 200))
    return _kb(request).db.list_processing_runs(status=status, limit=bounded_limit)


@router.get("/runs/{run_id}")
def get_processing_run_detail(
    run_id: str,
    request: Request,
    stage: str | None = None,
    level: str | None = None,
) -> dict[str, Any]:
    run = _kb(request).db.get_processing_run(run_id, stage=stage, level=level)
    if run is None:
        raise HTTPException(status_code=404, detail="Processing run not found")
    return run


@router.get("/{doc_id}", response_model=Document)
def get_document(doc_id: str, request: Request) -> Document:
    doc = _kb(request).db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/{doc_id}/markdown")
def get_document_markdown(
    doc_id: str,
    request: Request,
    download: bool = Query(default=False),
) -> Response:
    """Return canonical normalized Markdown for a document (inline or as .md download)."""
    doc = _kb(request).db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    markdown = build_document_markdown_export(
        title=doc.title,
        markdown=doc.markdown,
        metadata=doc.metadata,
        fmt=doc.format.value,
    )
    headers: dict[str, str] = {}
    if download:
        safe_name = _safe_text_filename(doc.title, DocumentFormat.MARKDOWN)
        encoded = quote(safe_name)
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded}"
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers=headers,
    )


@router.get("/{doc_id}/logs")
def get_document_processing_logs(
    doc_id: str,
    request: Request,
    run_id: str | None = None,
    stage: str | None = None,
    level: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    kb = _kb(request)
    if run_id:
        run = kb.db.get_processing_run(run_id, stage=stage, level=level)
        if run is None or run.get("document_id") != doc_id:
            raise HTTPException(status_code=404, detail="Processing run not found")
        return {"document_id": doc_id, "runs": [run]}

    bounded_limit = max(1, min(limit, 100))
    runs = kb.db.list_document_processing_runs(
        doc_id,
        stage=stage,
        level=level,
        limit=bounded_limit,
    )
    if not runs and kb.db.get_document(doc_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"document_id": doc_id, "runs": runs}


@router.post("/dissect")
def dissect_document_text(payload: TextIngestRequest, request: Request) -> dict[str, Any]:
    """Ingest raw text and return entities+properties, link states, rules & constraints."""
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    dissection = kb.dissect_text(
        content=payload.content,
        title=payload.title,
        fmt=payload.format,
        metadata=merged_metadata,
        compile_wiki=payload.compile_wiki,
    )
    return dissection.model_dump(mode="json")


@router.get("/{doc_id}/dissection")
def get_document_dissection(doc_id: str, request: Request) -> dict[str, Any]:
    """Return stored entities+properties, link states, rules, and constraints for a document."""
    dissection = _kb(request).get_document_dissection(doc_id)
    if dissection is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return dissection.model_dump(mode="json")


@router.get("/{doc_id}/evaluate")
def evaluate_document_compliance(
    doc_id: str,
    request: Request,
    warning_headroom_pct: float = 10.0,
) -> dict[str, Any]:
    """Evaluate dissected constraints against observed entity properties for a document."""
    report = _kb(request).evaluate_compliance(
        document_id=doc_id,
        warning_headroom_pct=warning_headroom_pct,
    )
    if report is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return report.model_dump(mode="json")


@router.post("/linkml")
def model_text_to_linkml(
    payload: TextIngestRequest,
    request: Request,
    use_llm: bool = Query(default=False, description="Enable optional LLM enrichment"),
) -> dict[str, Any]:
    """Ingest arbitrary text and output a LinkML YAML schema + conforming data instances."""
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    built = _kb(request).export_text_linkml(
        content=payload.content,
        title=payload.title,
        fmt=payload.format,
        metadata=merged_metadata,
        compile_wiki=payload.compile_wiki,
        use_llm=use_llm or None,
    )
    return built.model_dump(mode="json")


@router.get("/{doc_id}/linkml")
def get_document_linkml(
    doc_id: str,
    request: Request,
    download: str | None = Query(
        default=None,
        description="Set 'schema' or 'data' to download raw YAML directly.",
    ),
    use_llm: bool = Query(default=False, description="Re-run with optional LLM enrichment"),
) -> Any:
    """Export a document's modeled ontology as a LinkML schema + conforming data instances."""
    built = _kb(request).export_document_linkml(doc_id, use_llm=use_llm or None)
    if built is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if download == "schema":
        return Response(
            content=built.yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{built.schema_name}.linkml.yaml"'
            },
        )
    if download == "data":
        return Response(
            content=built.data_yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{built.schema_name}.data.yaml"'
            },
        )
    return built.model_dump(mode="json")


@router.get("/{doc_id}/drive-download")
async def download_document_from_drive(doc_id: str, request: Request) -> Response:
    """Download the original stored document directly from Google Drive REST API v3."""
    kb = _kb(request)
    doc = kb.db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    drive_file_id = str(doc.metadata.get("drive_file_id") or "").strip()
    if not drive_file_id:
        raise HTTPException(
            status_code=404,
            detail="Document is not backed by Google Drive storage.",
        )
    token, _, _ = _drive_headers(request)
    if not token:
        raise HTTPException(
            status_code=401,
            detail=(
                "Google Drive OAuth token required to download from Google Drive "
                "(请先授权 Google Drive 后再下载原件)."
            ),
        )
    try:
        data, filename, mime_type = await run_in_threadpool(
            kb.drive.download_user_storage_file,
            access_token=token,
            file_id=drive_file_id,
        )
    except DriveSyncError as exc:
        raise _map_drive_http_error(exc) from exc
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=mime_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
        },
    )


@router.post("/{doc_id}/queue-drive")
async def queue_document_to_drive(
    doc_id: str,
    request: Request,
    payload: QueueDriveRequest | None = None,
) -> dict[str, Any]:
    """Push an already-captured local document into the Google Drive offline Agent queue."""
    kb = _kb(request)
    body = payload or QueueDriveRequest()
    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    if not hdr_token:
        raise HTTPException(
            status_code=401,
            detail=(
                "Google Drive OAuth token required to queue document to Drive "
                "(请先授权 Google Drive 后再推送到离线 Agent 队列)."
            ),
        )
    target_folder_id = ((body.drive_folder_id or "") or hdr_folder_id or "").strip()
    target_folder_name = ((body.drive_folder_name or "") or hdr_folder_name or "").strip()

    doc = kb.db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")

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
        enq = await run_in_threadpool(
            kb.drive.enqueue_agent_document,
            doc_id=doc.id,
            title=doc.title,
            markdown=doc.markdown,
            source_type=source_type,
            source_url=source_url,
            content_hash=_format_content_hash(doc.content_hash),
            tags=doc_tags,
            access_token=hdr_token,
            folder_id=target_folder_id or None,
            folder_name=target_folder_name,
            ensure_protocol=True,
        )
    except DriveSyncError as exc:
        raise _map_drive_http_error(exc) from exc

    await run_in_threadpool(
        _attach_queued_drive_metadata,
        kb,
        doc.id,
        enq,
        fallback_folder_id=target_folder_id,
        fallback_folder_name=target_folder_name,
    )
    return {
        "ok": True,
        "document_id": doc.id,
        "title": doc.title,
        "drive_file": enq["drive_file"],
        "manifest_item": enq["manifest_item"],
        "protocol_synced": enq["protocol_synced"],
    }


@router.patch("/{doc_id}", response_model=Document)
async def update_document(
    doc_id: str,
    payload: UpdateDocumentRequest,
    request: Request,
) -> Document:
    kb = _kb(request)
    existing = kb.db.get_document(doc_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Document not found")

    merged_meta: dict[str, Any] | None = None
    if payload.metadata is not None or payload.tags is not None:
        merged_meta = dict(existing.metadata)
        if payload.metadata is not None:
            merged_meta.update(payload.metadata)
            if "tags" in payload.metadata and isinstance(payload.metadata["tags"], list):
                merged_meta["tags"] = _normalize_tags(payload.metadata["tags"])
        if payload.tags is not None:
            merged_meta["tags"] = _normalize_tags(payload.tags)

    cleaned_title = payload.title.strip() if payload.title is not None else None
    if cleaned_title == "":
        raise HTTPException(status_code=400, detail="Document title cannot be empty.")

    drive_file_id = str(existing.metadata.get("drive_file_id") or "").strip()
    token, _, _ = _drive_headers(request)
    if cleaned_title and cleaned_title != existing.title and drive_file_id and token:
        prev_rel = str(existing.metadata.get("drive_rel_path") or "")
        orig_ext = Path(prev_rel).suffix if prev_rel else ""
        target_name = (
            cleaned_title
            if (not orig_ext or cleaned_title.lower().endswith(orig_ext.lower()))
            else f"{cleaned_title}{orig_ext}"
        )
        try:
            renamed = await run_in_threadpool(
                kb.drive.rename_user_storage_file,
                access_token=token,
                file_id=drive_file_id,
                new_name=target_name,
            )
            if merged_meta is None:
                merged_meta = dict(existing.metadata)
            merged_meta["drive_rel_path"] = renamed.get("name") or target_name
            if renamed.get("web_view_link"):
                merged_meta["drive_web_view_link"] = renamed["web_view_link"]
        except DriveSyncError:
            # Keep local metadata update resilient if Drive rename token expired
            pass

    updated = kb.db.update_document_metadata(
        doc_id,
        title=cleaned_title,
        metadata=merged_meta,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return updated


@router.delete("/{doc_id}")
async def delete_document(
    doc_id: str,
    request: Request,
    delete_from_drive: bool = Query(default=False),
) -> dict[str, Any]:
    kb = _kb(request)
    existing = kb.db.get_document(doc_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Document not found")

    drive_trashed = False
    drive_file_id = str(existing.metadata.get("drive_file_id") or "").strip()
    if delete_from_drive and drive_file_id:
        token, _, _ = _drive_headers(request)
        if not token:
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive OAuth token required to move file to Google Drive Trash "
                    "(请先授权 Google Drive 后再删除云端文件)."
                ),
            )
        try:
            await run_in_threadpool(
                kb.drive.trash_user_storage_file,
                access_token=token,
                file_id=drive_file_id,
                permanent=False,
            )
            drive_trashed = True
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

    deleted = await run_in_threadpool(kb.delete_document, doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return {
        "deleted": True,
        "document_id": doc_id,
        "drive_trashed": drive_trashed,
    }
