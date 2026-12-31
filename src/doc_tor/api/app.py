"""FastAPI application factory with lifespan-managed KnowledgeBase."""

from __future__ import annotations

import hmac
import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from doc_tor import __version__
from doc_tor.api.routes import (
    code,
    conversations,
    documents,
    drive,
    ontologies_v2,
    ontology,
    retrieval,
    wiki,
)
from doc_tor.config import Settings
from doc_tor.llm.byok import byok_llm_context, is_byok_active, is_real_llm, unwrap_llm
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
        kb.drive.start_background_scheduler()
        application.state.kb = kb
        application.state.mcp = OntologyMCPServer(kb)
        if not hasattr(application.state, "mcp_sessions"):
            application.state.mcp_sessions = set()
        try:
            yield
        finally:
            kb.drive.stop_background_scheduler()
            kb.close()

    application = FastAPI(
        title="doc-tor Dynamic Ontology API",
        version=__version__,
        description=(
            "Document-driven Dynamic Ontology Engine (Palantir OSDK v2-inspired): "
            "automatically extracts and evolves BusinessDomains, ObjectTypes, LinkTypes, "
            "Rules, and Constraints from knowledge base documents, exposing unified standard "
            "REST Query DSL (/api/v2/ontologies), MCP Streamable HTTP (/mcp), LinkML export, "
            "and RAG/Wiki."
        ),
        lifespan=lifespan,
    )
    application.state.mcp_sessions = set()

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

    class _BYOKLLMMiddleware:
        """Pure ASGI middleware keeping per-request BYOK context alive through SSE streams."""

        def __init__(self, app: Any) -> None:
            self.app = app

        async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
            if scope.get("type") != "http":
                await self.app(scope, receive, send)
                return
            path = str(scope.get("path") or "")
            is_api = (
                path == "/api/v1"
                or path.startswith("/api/v1/")
                or path == "/api/v2"
                or path.startswith("/api/v2/")
                or path == "/mcp"
            )
            if not is_api:
                await self.app(scope, receive, send)
                return
            raw_headers = {
                k.decode("latin-1"): v.decode("latin-1")
                for k, v in (scope.get("headers") or [])
            }
            with byok_llm_context(raw_headers, timeout=resolved_settings.llm_timeout):
                await self.app(scope, receive, send)

    application.add_middleware(_BYOKLLMMiddleware)

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @application.get("/api/v1/doctor", tags=["system"])
    def doctor(request: Request, check_network: bool = False) -> dict[str, Any]:
        return request.app.state.kb.doctor(check_network=check_network)

    @application.post("/api/v1/llm/test", tags=["system"])
    def test_llm_connection(request: Request) -> dict[str, Any]:
        """Probe the active LLM (per-request BYOK override if headers set, else server default)."""
        llm = request.app.state.kb.llm
        source = "byok" if is_byok_active() else "server"
        concrete = unwrap_llm(llm)
        provider_name = type(concrete).__name__
        model_name = str(getattr(concrete, "model", "") or "")
        base_url = str(getattr(concrete, "base_url", "") or "")
        if not is_real_llm(llm):
            return {
                "ok": False,
                "source": source,
                "provider": provider_name,
                "model": model_name,
                "base_url": base_url,
                "latency_ms": 0,
                "reply": "",
                "error": "No real LLM configured (offline heuristic mode).",
            }
        started = time.perf_counter()
        try:
            reply = llm.complete(
                "Reply with the single word OK.",
                system="Respond concisely with OK.",
                temperature=0.0,
            )
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": True,
                "source": source,
                "provider": provider_name,
                "model": model_name,
                "base_url": base_url,
                "latency_ms": latency_ms,
                "reply": (reply or "").strip()[:120],
                "error": None,
            }
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": False,
                "source": source,
                "provider": provider_name,
                "model": model_name,
                "base_url": base_url,
                "latency_ms": latency_ms,
                "reply": "",
                "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            }

    @application.post("/api/v1/reindex", tags=["system"])
    def reindex(request: Request) -> dict[str, Any]:
        return request.app.state.kb.reindex_vectors()

    @application.post("/mcp", tags=["mcp"])
    async def mcp_endpoint(request: Request) -> Response:
        """MCP 2025-03-26 Streamable HTTP (JSON-RPC 2.0 single/batch + optional SSE) endpoint."""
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

        sessions: set[str] = request.app.state.mcp_sessions
        incoming_sid = (request.headers.get("mcp-session-id") or "").strip()
        is_init = (isinstance(payload, dict) and payload.get("method") == "initialize") or (
            isinstance(payload, list)
            and any(
                isinstance(item, dict) and item.get("method") == "initialize" for item in payload
            )
        )

        resp_headers: dict[str, str] = {}
        if is_init:
            sid = incoming_sid if (incoming_sid and incoming_sid in sessions) else str(uuid.uuid4())
            sessions.add(sid)
            resp_headers["Mcp-Session-Id"] = sid
        elif incoming_sid and incoming_sid in sessions:
            resp_headers["Mcp-Session-Id"] = incoming_sid

        mcp_server: OntologyMCPServer = request.app.state.mcp
        sse_messages: list[dict[str, Any]]
        json_body: dict[str, Any] | list[dict[str, Any]]

        if isinstance(payload, dict):
            response = mcp_server.handle_request(payload)
            if response is None:
                return Response(status_code=204, headers=resp_headers)
            json_body = response
            sse_messages = [response]
        elif isinstance(payload, list):
            if not payload:
                return JSONResponse(
                    status_code=400,
                    content={
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32600, "message": "Invalid Request: empty batch"},
                    },
                    headers=resp_headers,
                )
            batch_out: list[dict[str, Any]] = []
            for item in payload:
                item_resp = mcp_server.handle_request(item)
                if item_resp is not None:
                    batch_out.append(item_resp)
            if not batch_out:
                return Response(status_code=204, headers=resp_headers)
            json_body = batch_out
            sse_messages = batch_out
        else:
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid JSON-RPC request"},
                },
                headers=resp_headers,
            )

        accept = (request.headers.get("accept") or "").lower()
        if "text/event-stream" in accept and "application/json" not in accept:

            async def _sse_stream() -> AsyncIterator[str]:
                for msg in sse_messages:
                    data = json.dumps(msg, ensure_ascii=False)
                    yield f"event: message\ndata: {data}\n\n"

            return StreamingResponse(
                _sse_stream(),
                media_type="text/event-stream",
                headers={**resp_headers, "Cache-Control": "no-cache"},
            )

        return JSONResponse(content=json_body, headers=resp_headers)

    @application.get("/mcp", tags=["mcp"])
    async def mcp_sse_endpoint(request: Request) -> StreamingResponse:
        """MCP 2025-03-26 Streamable HTTP server-to-client SSE endpoint."""
        sessions: set[str] = request.app.state.mcp_sessions
        incoming_sid = (request.headers.get("mcp-session-id") or "").strip()
        headers: dict[str, str] = {"Cache-Control": "no-cache"}
        if incoming_sid and incoming_sid in sessions:
            headers["Mcp-Session-Id"] = incoming_sid

        async def _events() -> AsyncIterator[str]:
            yield ": mcp streamable-http endpoint ready (/mcp)\n\n"
            ping_data = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/ping",
                    "params": {"endpoint": "/mcp"},
                },
                ensure_ascii=False,
            )
            yield f"event: ping\ndata: {ping_data}\n\n"

        return StreamingResponse(
            _events(),
            media_type="text/event-stream",
            headers=headers,
        )

    @application.delete("/mcp", tags=["mcp"])
    def mcp_delete_session(request: Request) -> Response:
        """Terminate an MCP 2025-03-26 Streamable HTTP session."""
        incoming_sid = (request.headers.get("mcp-session-id") or "").strip()
        if incoming_sid:
            request.app.state.mcp_sessions.discard(incoming_sid)
        return Response(status_code=204)

    application.include_router(ontologies_v2.router, prefix="/api/v2")
    application.include_router(documents.router, prefix="/api/v1")
    application.include_router(drive.router, prefix="/api/v1")
    application.include_router(retrieval.router, prefix="/api/v1")
    application.include_router(ontology.router, prefix="/api/v1")
    application.include_router(wiki.router, prefix="/api/v1")
    application.include_router(conversations.router, prefix="/api/v1")
    application.include_router(code.router, prefix="/api/v1")

    _share_zero_width_re = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
    _share_trailing_punct = ".,;:!?)]}>）】》。，、！？；：\"'”’》〉」』"

    def _clean_shared_url(raw: str) -> str:
        cleaned = _share_zero_width_re.sub("", raw or "").strip()
        while cleaned:
            last = cleaned[-1]
            if last in ")]}":
                opener = {")": "(", "]": "[", "}": "{"}[last]
                if cleaned.count(last) > cleaned.count(opener):
                    cleaned = cleaned[:-1]
                    continue
                break
            if last in _share_trailing_punct:
                cleaned = cleaned[:-1]
                continue
            break
        return cleaned

    @application.get("/share", include_in_schema=False)
    def web_share_target(
        url: str = "",
        text: str = "",
        title: str = "",
    ) -> RedirectResponse:
        """Accept Android PWA Web Share Target intents and route to Documents view."""
        raw_url = _clean_shared_url(url)
        raw_text = _share_zero_width_re.sub("", text or "").strip()
        raw_title = _share_zero_width_re.sub("", title or "").strip()
        params: dict[str, str] = {}
        if raw_url:
            params["share_url"] = raw_url
        elif raw_text:
            m = re.search(r"https?://[^\s\"'<>）】》。，、！？；：]+", raw_text)
            extracted = _clean_shared_url(m.group(0)) if m else ""
            if extracted:
                params["share_url"] = extracted
            else:
                params["share_text"] = raw_text[:1500]
        if raw_title:
            params["share_title"] = raw_title[:200]
        qs = urlencode(params)
        target = f"/#/documents?{qs}" if qs else "/#/documents"
        return RedirectResponse(url=target, status_code=302)

    if WEB_DIR.is_dir():
        application.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

        @application.get("/manifest.webmanifest", include_in_schema=False)
        def web_manifest() -> FileResponse:
            return FileResponse(
                WEB_DIR / "manifest.webmanifest",
                media_type="application/manifest+json",
                headers={"Cache-Control": "no-cache"},
            )

        @application.get("/sw.js", include_in_schema=False)
        def web_service_worker() -> FileResponse:
            return FileResponse(
                WEB_DIR / "sw.js",
                media_type="application/javascript",
                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
            )

        @application.get("/", include_in_schema=False)
        def web_index() -> FileResponse:
            return FileResponse(
                WEB_DIR / "index.html",
                headers={"Cache-Control": "no-cache"},
            )

    return application


app = create_app()
