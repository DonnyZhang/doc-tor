"""LLM Wiki listing, page reading, compilation, and linting routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from doc_tor.models.wiki import WikiLintIssue, WikiPage
from doc_tor.pipeline import KnowledgeBase

router = APIRouter(prefix="/wiki", tags=["wiki"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


@router.get("/pages", response_model=list[WikiPage])
def list_pages(request: Request) -> list[WikiPage]:
    return _kb(request).wiki_store.list_pages()


@router.post("/compile")
def compile_wiki(request: Request) -> dict[str, int]:
    pages = _kb(request).wiki.compile_all()
    return {"compiled": len(pages)}


@router.get("/lint", response_model=list[WikiLintIssue])
def lint_wiki(request: Request) -> list[WikiLintIssue]:
    return _kb(request).wiki.lint()


@router.get("/pages/{slug:path}", response_model=WikiPage)
def get_page(slug: str, request: Request) -> WikiPage:
    page = _kb(request).wiki_store.read_page(slug)
    if page is None:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    return page
