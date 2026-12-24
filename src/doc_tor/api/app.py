"""FastAPI application factory with lifespan-managed KnowledgeBase."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from doc_tor import __version__
from doc_tor.api.routes import documents, ontology, retrieval, wiki
from doc_tor.config import Settings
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
        try:
            yield
        finally:
            kb.close()

    application = FastAPI(
        title="doc-tor API",
        version=__version__,
        description=(
            "Hybrid document knowledge base with format conversion, chunking, "
            "FTS5 + vector + graph retrieval, ontology management, and LLM Wiki."
        ),
        lifespan=lifespan,
    )

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    application.include_router(documents.router, prefix="/api/v1")
    application.include_router(retrieval.router, prefix="/api/v1")
    application.include_router(ontology.router, prefix="/api/v1")
    application.include_router(wiki.router, prefix="/api/v1")

    if WEB_DIR.is_dir():
        application.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

        @application.get("/", include_in_schema=False)
        def web_index() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html")

    return application


app = create_app()
