"""Document ingestion, upload, listing, retrieval, and deletion routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from doc_tor.ingestion.url_loader import UrlFetchError
from doc_tor.models.document import Document, DocumentFormat
from doc_tor.pipeline import KnowledgeBase

router = APIRouter(prefix="/documents", tags=["documents"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


class TextIngestRequest(BaseModel):
    title: str
    content: str
    format: DocumentFormat = DocumentFormat.MARKDOWN
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] | None = None
    compile_wiki: bool = True


class UrlIngestRequest(BaseModel):
    url: str
    title: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] | None = None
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
def ingest_text(payload: TextIngestRequest, request: Request) -> dict[str, Any]:
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    return kb.ingest_text(
        content=payload.content,
        title=payload.title,
        fmt=payload.format,
        metadata=merged_metadata,
        compile_wiki=payload.compile_wiki,
    )


@router.post("/ingest-url")
def ingest_url(payload: UrlIngestRequest, request: Request) -> dict[str, Any]:
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    try:
        return kb.ingest_url(
            url=payload.url,
            title=payload.title,
            metadata=merged_metadata,
            compile_wiki=payload.compile_wiki,
        )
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
    extra_metadata = {"tags": parsed_tags} if parsed_tags else None
    try:
        return await run_in_threadpool(
            kb.ingest_bytes,
            data=data,
            filename=filename,
            compile_wiki=compile_wiki,
            metadata=extra_metadata,
        )
    except ImportError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc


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
    from fastapi.responses import Response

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


@router.patch("/{doc_id}", response_model=Document)
def update_document(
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

    updated = kb.db.update_document_metadata(
        doc_id,
        title=cleaned_title,
        metadata=merged_meta,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return updated


@router.delete("/{doc_id}")
def delete_document(doc_id: str, request: Request) -> dict[str, Any]:
    deleted = _kb(request).delete_document(doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True, "document_id": doc_id}
