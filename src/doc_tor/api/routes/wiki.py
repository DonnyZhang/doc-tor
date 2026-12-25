"""LLM Wiki listing, page reading, editing, export, compilation, stamping, and linting routes."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from doc_tor.models.document import utc_now
from doc_tor.models.wiki import WikiLintCategory, WikiLintIssue, WikiPage, WikiPageType
from doc_tor.pipeline import KnowledgeBase
from doc_tor.wiki.store import extract_wikilinks

router = APIRouter(prefix="/wiki", tags=["wiki"])

_PROTECTED_PUT_SLUGS = frozenset({"index", "log"})
_PROTECTED_DELETE_SLUGS = frozenset({"index", "schema", "log"})
_PRESERVED_FRONTMATTER_KEYS = (
    "doc_id",
    "source_ref",
    "format",
    "content_hash",
    "origin",
    "sources",
    "entity_id",
    "entity_type",
    "entity_updated_at",
    "question",
    "citation_count",
    "version",
)


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _validate_wiki_slug(slug: str) -> str:
    """Normalize a Wiki slug and reject empty, absolute, backslash, or traversal paths."""
    raw = slug.strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Wiki slug must not be empty.")
    if "\x00" in raw or "\\" in raw or raw.startswith("/"):
        raise HTTPException(status_code=400, detail=f"Invalid Wiki slug: {slug!r}")

    cleaned = raw.removesuffix(".md")
    parts = cleaned.split("/")
    if not cleaned or any(part in {"", ".", ".."} for part in parts):
        raise HTTPException(status_code=400, detail=f"Invalid Wiki slug: {slug!r}")
    return "/".join(parts)


def _resolve_safe_page_path(wiki_dir: Path, clean_slug: str) -> Path:
    root = wiki_dir.resolve()
    target = (root / f"{clean_slug}.md").resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=400, detail=f"Invalid Wiki slug: {clean_slug!r}")
    return target


class StampPageRequest(BaseModel):
    slug: str
    note: str
    actor: str = "manual"
    refresh_source_hashes: bool = True


class SavePageRequest(BaseModel):
    title: str
    body: str
    page_type: WikiPageType = WikiPageType.CONCEPT
    note: str = "Updated via API"
    actor: str = "web-ui"
    sources: list[dict[str, Any]] | None = None


@router.get("/pages", response_model=list[WikiPage])
def list_pages(request: Request) -> list[WikiPage]:
    return _kb(request).wiki_store.list_pages()


@router.get("/export")
def export_wiki_zip(request: Request) -> StreamingResponse:
    wiki_dir = _kb(request).wiki_store.wiki_dir.resolve()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(wiki_dir.rglob("*.md")):
            if path.is_symlink() or not path.is_file():
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(wiki_dir):
                continue
            arcname = resolved.relative_to(wiki_dir).as_posix()
            zf.writestr(arcname, resolved.read_bytes())
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="doc-tor-wiki.zip"'},
    )


@router.post("/compile")
def compile_wiki(request: Request) -> dict[str, int]:
    pages = _kb(request).wiki.compile_all()
    return {"compiled": len(pages)}


@router.post("/stamp", response_model=WikiPage)
def stamp_wiki_page(payload: StampPageRequest, request: Request) -> WikiPage:
    try:
        return _kb(request).wiki_store.stamp_page(
            payload.slug,
            note=payload.note,
            actor=payload.actor,
            refresh_source_hashes=payload.refresh_source_hashes,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/lint", response_model=list[WikiLintIssue])
def lint_wiki(
    request: Request,
    category: Annotated[WikiLintCategory | None, Query()] = None,
    max_age_days: Annotated[int | None, Query(ge=1)] = None,
) -> list[WikiLintIssue]:
    return _kb(request).wiki.lint(max_age_days=max_age_days, category=category)


@router.get("/pages/{slug:path}", response_model=WikiPage)
def get_page(slug: str, request: Request) -> WikiPage:
    clean_slug = _validate_wiki_slug(slug)
    page = _kb(request).wiki_store.read_page(clean_slug)
    if page is None:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    return page


@router.put("/pages/{slug:path}", response_model=WikiPage)
def save_page(slug: str, payload: SavePageRequest, request: Request) -> WikiPage:
    clean_slug = _validate_wiki_slug(slug)
    if clean_slug in _PROTECTED_PUT_SLUGS:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot directly overwrite protected Wiki page '{clean_slug}'.",
        )

    store = _kb(request).wiki_store
    _resolve_safe_page_path(store.wiki_dir, clean_slug)
    existing = store.read_page(clean_slug)

    if existing is not None:
        page_type = (
            payload.page_type if "page_type" in payload.model_fields_set else existing.page_type
        )
        fm = {
            k: v
            for k, v in existing.frontmatter.items()
            if k in _PRESERVED_FRONTMATTER_KEYS
        }
        if payload.sources is not None:
            fm["sources"] = payload.sources
    else:
        page_type = payload.page_type
        if page_type == WikiPageType.CONCEPT:
            fm = {"origin": "manual", "sources": payload.sources or []}
        elif payload.sources is not None:
            fm = {"sources": payload.sources}
        else:
            fm = {}

    title = payload.title.strip() or clean_slug
    page = WikiPage(
        slug=clean_slug,
        title=title,
        page_type=page_type,
        frontmatter=fm,
        body=payload.body,
        links=extract_wikilinks(payload.body),
        updated_at=utc_now(),
    )
    store.write_page(
        page,
        change_note=payload.note,
        actor=payload.actor,
        force_revision=existing is not None,
    )
    store.rebuild_index()
    action = "update" if existing is not None else "create"
    store.append_log(
        action,
        payload.note,
        pages=[clean_slug],
        actor=payload.actor,
    )
    return store.read_page(clean_slug) or page


@router.delete("/pages/{slug:path}")
def delete_page(slug: str, request: Request) -> dict[str, Any]:
    clean_slug = _validate_wiki_slug(slug)
    if clean_slug in _PROTECTED_DELETE_SLUGS:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete protected Wiki page '{clean_slug}'.",
        )

    store = _kb(request).wiki_store
    target = _resolve_safe_page_path(store.wiki_dir, clean_slug)
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Wiki page not found")

    target.unlink()
    store.rebuild_index()
    store.append_log(
        "delete_page",
        f"Deleted Wiki page '{clean_slug}'.",
        pages=[clean_slug],
        actor="web-ui",
    )
    return {"deleted": True, "slug": clean_slug}
