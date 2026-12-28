"""Code Ontology ingestion, semantic location, reasoning, and recomposition REST endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/code", tags=["code-ontology"])


class IngestRepoRequest(BaseModel):
    repo_path: str
    repo_name: str | None = None
    include_tests: bool = True
    push_to_drive: bool = False


class LocateCodeRequest(BaseModel):
    query: str
    repo: str | None = None
    entity_type: str | None = None
    capability: str | None = None
    min_maturity: float = Field(default=0.0, ge=0.0, le=1.0)
    top_k: int = Field(default=10, ge=1, le=50)


class TraceChainRequest(BaseModel):
    source: str
    target: str
    max_depth: int = Field(default=6, ge=1, le=12)
    repo: str | None = None


class ImpactRequest(BaseModel):
    symbol: str
    max_depth: int = Field(default=4, ge=1, le=10)
    repo: str | None = None


class ClosureRequest(BaseModel):
    entries: list[str] = Field(min_length=1)
    max_depth: int = Field(default=8, ge=1, le=15)
    repo: str | None = None


class RecomposeRequest(BaseModel):
    requirement: str
    entry_fqns: list[str] | None = None
    capabilities: list[str] | None = None
    repo: str | None = None
    target_package: str = "recomposed_app"
    min_maturity: float = Field(default=0.45, ge=0.0, le=1.0)
    max_components: int = Field(default=5, ge=1, le=20)


class GitHubSearchRequest(BaseModel):
    query: str
    language: str = "python"
    limit: int = Field(default=5, ge=1, le=20)


class VerifyCodeOntologyRequest(BaseModel):
    goal: str
    repo: str | None = None
    target_package: str = "verified_pkg"
    github_fallback: bool = True
    min_maturity: float = Field(default=0.45, ge=0.0, le=1.0)
    run_isolated_import: bool = True


@router.post("/ingest-repo")
def ingest_repo(req: IngestRepoRequest, request: Request) -> dict[str, Any]:
    path = Path(req.repo_path)
    if not path.is_dir():
        raise HTTPException(
            status_code=404, detail=f"Repository directory not found: {req.repo_path}"
        )
    return request.app.state.kb.ingest_python_repo(
        path,
        repo_name=req.repo_name,
        include_tests=req.include_tests,
        push_to_drive=req.push_to_drive,
    )


@router.post("/locate")
def locate_code(req: LocateCodeRequest, request: Request) -> dict[str, Any]:
    report = request.app.state.kb.locate_code_with_confidence(
        req.query,
        repo=req.repo,
        entity_type=req.entity_type,
        capability=req.capability,
        min_maturity=req.min_maturity,
        top_k=req.top_k,
    )
    return {
        "query": req.query,
        "count": len(report["results"]),
        "confidence": report["confidence"],
        "should_fallback_github": report["should_fallback_github"],
        "results": report["results"],
    }


@router.post("/github-search")
def github_search(req: GitHubSearchRequest, request: Request) -> dict[str, Any]:
    return request.app.state.kb.search_github_code(
        req.query, language=req.language, limit=req.limit
    )


@router.post("/verify")
def verify_code_ontology(req: VerifyCodeOntologyRequest, request: Request) -> dict[str, Any]:
    return request.app.state.kb.verify_code_ontology(
        req.goal,
        repo=req.repo,
        target_package=req.target_package,
        github_fallback=req.github_fallback,
        min_maturity=req.min_maturity,
        run_isolated_import=req.run_isolated_import,
    )


@router.post("/reason/trace")
def trace_code(req: TraceChainRequest, request: Request) -> dict[str, Any]:
    return request.app.state.kb.trace_code(
        req.source, req.target, max_depth=req.max_depth, repo=req.repo
    )


@router.post("/reason/impact")
def code_impact(req: ImpactRequest, request: Request) -> dict[str, Any]:
    return request.app.state.kb.code_impact(req.symbol, max_depth=req.max_depth, repo=req.repo)


@router.post("/reason/closure")
def code_closure(req: ClosureRequest, request: Request) -> dict[str, Any]:
    return request.app.state.kb.code_closure(req.entries, max_depth=req.max_depth, repo=req.repo)


@router.get("/insights")
def code_insights(request: Request, repo: str | None = None) -> dict[str, Any]:
    return request.app.state.kb.code_insights(repo=repo)


@router.post("/recompose")
def recompose_code(req: RecomposeRequest, request: Request) -> dict[str, Any]:
    return request.app.state.kb.recompose_code(
        req.requirement,
        entry_fqns=req.entry_fqns,
        capabilities=req.capabilities,
        repo=req.repo,
        target_package=req.target_package,
        min_maturity=req.min_maturity,
        max_components=req.max_components,
    )
