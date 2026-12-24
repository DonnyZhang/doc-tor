"""Document ingestion, upload, listing, retrieval, and deletion routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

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
    compile_wiki: bool = True


@router.post("/ingest")
def ingest_text(payload: TextIngestRequest, request: Request) -> dict[str, Any]:
    kb = _kb(request)
    return kb.ingest_text(
        content=payload.content,
        title=payload.title,
        fmt=payload.format,
        metadata=payload.metadata,
        compile_wiki=payload.compile_wiki,
    )


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    compile_wiki: bool = Form(True),
) -> dict[str, Any]:
    kb = _kb(request)
    data = await file.read()
    filename = file.filename or "uploaded.txt"
    try:
        return kb.ingest_bytes(data=data, filename=filename, compile_wiki=compile_wiki)
    except ImportError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc


@router.get("", response_model=list[Document])
def list_documents(request: Request) -> list[Document]:
    return _kb(request).db.list_documents()


@router.get("/{doc_id}", response_model=Document)
def get_document(doc_id: str, request: Request) -> Document:
    doc = _kb(request).db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.delete("/{doc_id}")
def delete_document(doc_id: str, request: Request) -> dict[str, Any]:
    deleted = _kb(request).delete_document(doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True, "document_id": doc_id}
