"""LLM Wiki listing, page reading, compilation, stamping, and linting routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from doc_tor.models.wiki import WikiLintCategory, WikiLintIssue, WikiPage
from doc_tor.pipeline import KnowledgeBase

router = APIRouter(prefix="/wiki", tags=["wiki"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


class StampPageRequest(BaseModel):
    slug: str
    note: str
    actor: str = "manual"
    refresh_source_hashes: bool = True


@router.get("/pages", response_model=list[WikiPage])
def list_pages(request: Request) -> list[WikiPage]:
    return _kb(request).wiki_store.list_pages()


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
    page = _kb(request).wiki_store.read_page(slug)
    if page is None:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    return page
