"""FastAPI application factory with lifespan-managed KnowledgeBase."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from doc_tor import __version__
from doc_tor.api.routes import (
    code,
    conversations,
    documents,
    ontologies_v2,
    ontology,
    retrieval,
    wiki,
)
from doc_tor.config import Settings
from doc_tor.mcp.server import OntologyMCPServer
from doc_tor.pipeline import KnowledgeBase

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    resolved_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        kb = KnowledgeBase(resolved_settings)
        kb.initialize()
        application.state.kb = kb
        application.state.mcp = OntologyMCPServer(kb)
        try:
            yield
        finally:
            kb.close()

    application = FastAPI(
        title="doc-tor Dynamic Ontology API",
        version=__version__,
        description=(
            "Document-driven Dynamic Ontology Engine (Palantir OSDK v2-inspired): "
            "automatically extracts and evolves BusinessDomains, ObjectTypes, LinkTypes, "
            "Rules, and Constraints from knowledge base documents, exposing unified standard "
            "REST Query DSL (/api/v2/ontologies), MCP (POST /mcp), LinkML export, and RAG/Wiki."
        ),
        lifespan=lifespan,
    )

    api_token = (resolved_settings.api_token or "").strip()
    if api_token:

        @application.middleware("http")
        async def _require_api_token(
            request: Request,
            call_next: Callable[[Request], Awaitable[Response]],
        ) -> Response:
            path = request.url.path
            protected = (
                path == "/api/v1"
                or path.startswith("/api/v1/")
                or path == "/api/v2"
                or path.startswith("/api/v2/")
                or path == "/mcp"
            )
            if protected:
                auth = request.headers.get("authorization", "")
                scheme, _, token = auth.partition(" ")
                if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), api_token):
                    return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
            return await call_next(request)

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @application.get("/api/v1/doctor", tags=["system"])
    def doctor(request: Request, check_network: bool = False) -> dict[str, Any]:
        return request.app.state.kb.doctor(check_network=check_network)

    @application.post("/api/v1/reindex", tags=["system"])
    def reindex(request: Request) -> dict[str, Any]:
        return request.app.state.kb.reindex_vectors()

    @application.post("/mcp", tags=["mcp"])
    async def mcp_endpoint(request: Request) -> Response:
        """Standard Model Context Protocol (JSON-RPC 2.0) HTTP endpoint for ontology queries."""
        try:
            payload = await request.json()
        except Exception as exc:
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Invalid JSON: {exc}"},
                },
            )
        response = request.app.state.mcp.handle_request(payload)
        if response is None:
            return Response(status_code=204)
        return JSONResponse(content=response)

    application.include_router(ontologies_v2.router, prefix="/api/v2")
    application.include_router(documents.router, prefix="/api/v1")
    application.include_router(retrieval.router, prefix="/api/v1")
    application.include_router(ontology.router, prefix="/api/v1")
    application.include_router(wiki.router, prefix="/api/v1")
    application.include_router(conversations.router, prefix="/api/v1")
    application.include_router(code.router, prefix="/api/v1")

    if WEB_DIR.is_dir():
        application.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

        @application.get("/", include_in_schema=False)
        def web_index() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html")

    return application


app = create_app()
