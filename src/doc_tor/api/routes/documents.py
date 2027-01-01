"""Document ingestion, upload, listing, retrieval, and deletion routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from doc_tor.api.drive_helpers import (
    extract_drive_headers,
    map_drive_http_error,
    reject_linkml_artifact_if_needed,
    require_drive_folder,
    require_drive_token,
)
from doc_tor.drive.staging import sanitize_utf8_filename
from doc_tor.ingestion.markdown_normalizer import build_document_markdown_export
from doc_tor.ingestion.url_loader import UrlFetchError
from doc_tor.models.document import Document, DocumentFormat
from doc_tor.ontology.linkml_importer import LinkMLImportError
from doc_tor.pipeline import KnowledgeBase, LinkMLDriveOnlyError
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
    return extract_drive_headers(request)


def _map_drive_http_error(exc: DriveSyncError) -> HTTPException:
    return map_drive_http_error(exc)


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


class ImportLinkMLRequest(BaseModel):
    schema_yaml: str
    data_yaml: str = ""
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

    should_save_drive = (
        payload.save_to_drive
        if payload.save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )

    if should_save_drive:
        drive_token = require_drive_token(hdr_token)
        target_folder_id = require_drive_folder(target_folder_id)
        if payload.format in {DocumentFormat.MARKDOWN, DocumentFormat.TEXT}:
            filename = sanitize_utf8_filename(payload.title, ext=".md")
            canonical_md = build_document_markdown_export(
                title=payload.title,
                markdown=payload.content,
                metadata=merged_metadata,
                fmt=payload.format.value,
            )
            data_bytes = canonical_md.encode("utf-8")
        else:
            ext = _FORMAT_EXTENSIONS.get(payload.format.value, ".md")
            filename = sanitize_utf8_filename(payload.title, ext=ext)
            data_bytes = payload.content.encode("utf-8")
        try:
            remote, watch = await run_in_threadpool(
                kb.drive.stage_temp_file_and_upload_to_drive,
                access_token=drive_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=filename,
                data=data_bytes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        res["drive_sync"] = {
            "uploaded": True,
            "folder_id": target_folder_id,
            "folder_name": watch.name,
            "file_id": remote.remote_file_id,
            "filename": remote.name,
            "temp_file_deleted": True,
        }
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

    should_save_drive = (
        payload.save_to_drive
        if payload.save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )
    if should_save_drive:
        drive_token = require_drive_token(hdr_token)
        target_folder_id = require_drive_folder(target_folder_id)
        try:
            fetched_title, markdown, fetch_meta = await run_in_threadpool(
                kb.url_loader.fetch, payload.url
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except UrlFetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        resolved_title = (payload.title or "").strip() or fetched_title
        combined_meta = {**fetch_meta, **merged_metadata}
        fetch_tags = fetch_meta.get("tags") if isinstance(fetch_meta.get("tags"), list) else []
        user_tags = (
            merged_metadata.get("tags") if isinstance(merged_metadata.get("tags"), list) else []
        )
        all_tags = _normalize_tags([*fetch_tags, *user_tags])
        if all_tags:
            combined_meta["tags"] = all_tags
        combined_meta["source_url"] = payload.url

        canonical_md = build_document_markdown_export(
            title=resolved_title,
            markdown=markdown,
            metadata=combined_meta,
            fmt="markdown",
        )
        filename = sanitize_utf8_filename(resolved_title, ext=".md")
        try:
            remote, watch = await run_in_threadpool(
                kb.drive.stage_temp_file_and_upload_to_drive,
                access_token=drive_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=filename,
                data=canonical_md.encode("utf-8"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

        combined_meta.update(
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
        res["drive_sync"] = {
            "uploaded": True,
            "folder_id": target_folder_id,
            "folder_name": watch.name,
            "file_id": remote.remote_file_id,
            "filename": remote.name,
            "temp_file_deleted": True,
        }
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
    # Reject LinkML YAML artifacts before uploading to Drive or ingesting as raw text.
    reject_linkml_artifact_if_needed(filename, data)
    parsed_tags = _normalize_tags(tags.split(",")) if tags else []
    extra_metadata: dict[str, Any] = {"tags": parsed_tags} if parsed_tags else {}

    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (drive_folder_name or hdr_folder_name or "").strip()

    should_save_drive = (
        save_to_drive
        if save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )

    remote_file = None
    bound_watch = None
    source_path: str | None = None

    if should_save_drive:
        drive_token = require_drive_token(hdr_token)
        target_folder_id = require_drive_folder(target_folder_id)
        safe_upload_name = sanitize_utf8_filename(filename, ext="")
        try:
            remote_file, bound_watch = await run_in_threadpool(
                kb.drive.stage_temp_file_and_upload_to_drive,
                access_token=drive_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=safe_upload_name,
                data=data,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        res["drive_sync"] = {
            "uploaded": True,
            "folder_id": target_folder_id,
            "folder_name": bound_watch.name,
            "file_id": remote_file.remote_file_id,
            "filename": remote_file.name,
            "temp_file_deleted": True,
        }

    return res


@router.post("/import-linkml")
async def import_linkml_package(
    payload: ImportLinkMLRequest,
    request: Request,
) -> dict[str, Any]:
    """Validate and idempotently import a paired, schema-only, or bundle LinkML YAML package."""
    kb = _kb(request)
    try:
        res = await run_in_threadpool(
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
    resolved_doc_id = str(res.get("document_id") or payload.document_id or "").strip()
    if resolved_doc_id:
        await run_in_threadpool(
            kb.drive.mark_linkml_imported_item,
            document_id=resolved_doc_id,
            completion_source="manual_import",
            import_result=res,
        )
    return res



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
        safe_name = sanitize_utf8_filename(doc.title, ext=".md")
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
    try:
        built = _kb(request).export_text_linkml(
            content=payload.content,
            title=payload.title,
            fmt=payload.format,
            metadata=merged_metadata,
            compile_wiki=payload.compile_wiki,
            use_llm=use_llm or None,
        )
    except LinkMLDriveOnlyError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "linkml_drive_only_mode", "message": str(exc)},
        ) from exc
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
    try:
        built = _kb(request).export_document_linkml(doc_id, use_llm=use_llm or None)
    except LinkMLDriveOnlyError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "linkml_drive_only_mode", "message": str(exc)},
        ) from exc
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
