"""FastAPI application factory with lifespan-managed KnowledgeBase."""

from __future__ import annotations

import hmac
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from doc_tor import __version__
from doc_tor.api.auth import (
    AUTH_ERROR_HEADER,
    ERR_API_AUTH_REQUIRED,
    ERR_DRIVE_AUTH_REQUIRED,
    AuthResult,
    FirebaseIDTokenVerifier,
    build_auth_status_payload,
    is_strict_loopback_request,
    resolve_effective_auth_mode,
)
from doc_tor.api.drive_helpers import extract_drive_headers
from doc_tor.api.routes import (
    conversations,
    documents,
    drive,
    ontologies_v2,
    ontology,
    retrieval,
    system,
    wiki,
)
from doc_tor.api.routes import mcp_oauth as mcp_oauth_routes
from doc_tor.config import Settings, is_cloud_run_env
from doc_tor.drive.oauth import DriveOAuthManager
from doc_tor.mcp.oauth import BoundedSessionRegistry, MCPOAuthServer
from doc_tor.mcp.server import OntologyMCPServer
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.drive_providers import LocalMirrorDisabledError

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
logger = logging.getLogger("uvicorn.error")


_EXEMPT_API_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/drive/oauth/callback",
        "/api/v1/auth/status",
    }
)


def create_app(
    settings: Settings | None = None,
    *,
    firebase_verifier: FirebaseIDTokenVerifier | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application."""
    resolved_settings = settings or Settings()
    effective_auth_mode = resolve_effective_auth_mode(resolved_settings)
    resolved_firebase_verifier: FirebaseIDTokenVerifier | None = None
    if effective_auth_mode == "firebase_id_token":
        resolved_firebase_verifier = firebase_verifier or FirebaseIDTokenVerifier(
            project_id=resolved_settings.firebase_project_id or "",
            allowed_emails=resolved_settings.firebase_allowed_email_set,
        )
    mcp_oauth_server = MCPOAuthServer(resolved_settings)
    enable_docs = resolved_settings.effective_enable_api_docs

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        drive_oauth = DriveOAuthManager(resolved_settings.data_dir)
        drive_oauth.apply_to_settings(resolved_settings)
        kb = KnowledgeBase(resolved_settings)
        kb.initialize()
        kb.snapshot.restore_on_startup()
        mcp_oauth_server.attach_database(kb.db)
        kb.drive.start_background_scheduler()
        application.state.drive_oauth = drive_oauth
        application.state.kb = kb
        application.state.mcp = OntologyMCPServer(kb)
        if not hasattr(application.state, "mcp_sessions"):
            application.state.mcp_sessions = BoundedSessionRegistry(
                max_entries=resolved_settings.mcp_sessions_max_entries,
                ttl_seconds=resolved_settings.mcp_sessions_ttl_seconds,
            )
        try:
            yield
        finally:
            kb.drive.stop_background_scheduler()
            kb.snapshot.backup_on_shutdown(timeout_seconds=5.0)
            kb.close()

    application = FastAPI(
        title="doc-tor Dynamic Ontology API",
        version=__version__,
        description=(
            "Document-driven Dynamic Ontology Engine (Palantir OSDK v2-inspired): "
            "automatically extracts and evolves BusinessDomains, ObjectTypes, LinkTypes, "
            "Rules, and Constraints from knowledge base documents, exposing unified standard "
            "REST Query DSL (/api/v2/ontologies), MCP Streamable HTTP (/mcp), "
            "Google Drive LinkML sync & import, and RAG/Wiki."
        ),
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
        lifespan=lifespan,
    )
    application.state.mcp_sessions = BoundedSessionRegistry(
        max_entries=resolved_settings.mcp_sessions_max_entries,
        ttl_seconds=resolved_settings.mcp_sessions_ttl_seconds,
    )
    application.state.mcp_oauth = mcp_oauth_server
    application.state.auth_mode = effective_auth_mode
    application.state.firebase_verifier = resolved_firebase_verifier

    api_token = (resolved_settings.api_token or "").strip()

    @application.exception_handler(LocalMirrorDisabledError)
    async def _local_mirror_disabled_handler(
        request: Request,
        exc: LocalMirrorDisabledError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"detail": {"code": "local_mirror_disabled", "message": str(exc)}},
        )

    @application.exception_handler(StarletteHTTPException)
    async def _http_exception_with_auth_header(
        request: Request,
        exc: StarletteHTTPException,
    ) -> Response:
        response = await http_exception_handler(request, exc)
        if (
            exc.status_code == 401
            and isinstance(exc.detail, dict)
            and exc.detail.get("code") == ERR_DRIVE_AUTH_REQUIRED
            and AUTH_ERROR_HEADER not in response.headers
        ):
            response.headers[AUTH_ERROR_HEADER] = ERR_DRIVE_AUTH_REQUIRED
        return response

    def _auth_error_response(
        request: Request,
        *,
        status_code: int = 401,
        detail: str = "Unauthorized",
        error_code: str = ERR_API_AUTH_REQUIRED,
        www_authenticate: str | None = None,
    ) -> Response:
        headers: dict[str, str] = {AUTH_ERROR_HEADER: error_code}
        if www_authenticate:
            headers["WWW-Authenticate"] = www_authenticate
        if request.method.upper() == "HEAD":
            return Response(status_code=status_code, headers=headers)
        return JSONResponse(
            status_code=status_code,
            content={"detail": detail, "code": error_code},
            headers=headers,
        )

    @application.middleware("http")
    async def _auth_guard(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.method.upper() == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        is_mcp = path == "/mcp" or path.startswith("/mcp/")
        is_api = (
            path == "/api/v1"
            or (path.startswith("/api/v1/") and path not in _EXEMPT_API_PATHS)
            or path == "/api/v2"
            or path.startswith("/api/v2/")
        )
        if is_mcp:
            # MCP boundary is strictly isolated: never accepts Firebase ID tokens.
            if mcp_oauth_server.enabled:
                auth = request.headers.get("authorization", "")
                scheme, _, token = auth.partition(" ")
                claims = (
                    mcp_oauth_server.verify_access_token(token.strip())
                    if scheme.lower() == "bearer"
                    else None
                )
                incoming_sid = (request.headers.get("mcp-session-id") or "").strip()
                active_delete_session = (
                    request.method.upper() == "DELETE"
                    and bool(incoming_sid)
                    and incoming_sid in request.app.state.mcp_sessions
                )
                if claims is None and not active_delete_session:
                    fwd_proto = request.headers.get("x-forwarded-proto", "")
                    fwd_host = request.headers.get("x-forwarded-host", "")
                    if fwd_proto and not fwd_host:
                        fwd_host = request.headers.get("host", "")
                    base_url = mcp_oauth_server.resolve_base_url(
                        request_base_url=str(request.base_url),
                        forwarded_proto=fwd_proto,
                        forwarded_host=fwd_host,
                    )
                    resource_meta = f"{base_url}/.well-known/oauth-protected-resource/mcp"
                    www_auth = f'Bearer realm="doc-tor-mcp", resource_metadata="{resource_meta}"'
                    logger.info(
                        "mcp_auth_challenge method=%s has_auth=%s has_session=%s",
                        request.method.upper(),
                        bool(auth),
                        bool(incoming_sid),
                    )
                    return _auth_error_response(
                        request,
                        status_code=401,
                        detail="Unauthorized",
                        error_code=ERR_API_AUTH_REQUIRED,
                        www_authenticate=www_auth,
                    )
                if claims is not None:
                    request.state.mcp_auth = claims
            elif api_token:
                auth = request.headers.get("authorization", "")
                scheme, _, token = auth.partition(" ")
                if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), api_token):
                    return _auth_error_response(request)
            elif effective_auth_mode == "open_local":
                if not is_strict_loopback_request(request):
                    return _auth_error_response(request)
            else:
                return _auth_error_response(request)
        elif is_api:
            if effective_auth_mode == "open_local":
                if not is_strict_loopback_request(request):
                    return _auth_error_response(request)
            elif effective_auth_mode == "api_token":
                auth = request.headers.get("authorization", "")
                scheme, _, token = auth.partition(" ")
                if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), api_token):
                    return _auth_error_response(request)
            elif effective_auth_mode == "firebase_id_token":
                auth = request.headers.get("authorization", "")
                scheme, _, token = auth.partition(" ")
                if scheme.lower() != "bearer" or not token.strip():
                    return _auth_error_response(request)
                assert resolved_firebase_verifier is not None
                result: AuthResult = await run_in_threadpool(
                    resolved_firebase_verifier.verify,
                    token.strip(),
                )
                if not result.ok:
                    return _auth_error_response(
                        request,
                        status_code=result.status_code,
                        detail=result.detail,
                        error_code=result.error_code,
                    )
                request.state.auth = result
        return await call_next(request)

    # 注册在鉴权中间件之后，确保 CORS 位于最外层以覆盖 OPTIONS 预检与 401/403 响应头
    cors_origins = resolved_settings.cors_allow_origin_list
    if is_cloud_run_env() and "*" in cors_origins:
        logger.warning(
            "cors_wildcard_in_cloud_run: DOC_TOR_CORS_ALLOW_ORIGINS contains '*' "
            "under K_SERVICE; configure explicit allowed origins for production."
        )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=[
            "Mcp-Session-Id",
            "MCP-Protocol-Version",
            "WWW-Authenticate",
            "Content-Disposition",
            AUTH_ERROR_HEADER,
        ],
    )

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @application.get("/api/v1/auth/status", tags=["system"])
    def auth_status() -> dict[str, Any]:
        """Return public read-only gateway auth mode metadata."""
        return build_auth_status_payload(effective_auth_mode)

    @application.get("/api/v1/doctor", tags=["system"])
    def doctor(request: Request, check_network: bool = False) -> dict[str, Any]:
        return request.app.state.kb.doctor(check_network=check_network)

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

        sessions = request.app.state.mcp_sessions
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
        elif incoming_sid and (
            sessions.touch(incoming_sid)
            if hasattr(sessions, "touch")
            else incoming_sid in sessions
        ):
            resp_headers["Mcp-Session-Id"] = incoming_sid

        drive_token, drive_folder_id, drive_folder_name = extract_drive_headers(request)
        mcp_context: dict[str, Any] = {}
        if drive_token:
            mcp_context["drive_token"] = drive_token
        if drive_folder_id:
            mcp_context["drive_folder_id"] = drive_folder_id
        if drive_folder_name:
            mcp_context["drive_folder_name"] = drive_folder_name
        effective_ctx = mcp_context or None

        mcp_server: OntologyMCPServer = request.app.state.mcp
        sse_messages: list[dict[str, Any]]
        json_body: dict[str, Any] | list[dict[str, Any]]

        if isinstance(payload, dict):
            response = mcp_server.handle_request(payload, context=effective_ctx)
            if response is None:
                logger.info(
                    "mcp_post_notification method=%s status=202 has_session=%s",
                    str(payload.get("method") or "unknown"),
                    bool(resp_headers.get("Mcp-Session-Id")),
                )
                return Response(status_code=202, headers=resp_headers)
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
                item_resp = mcp_server.handle_request(item, context=effective_ctx)
                if item_resp is not None:
                    batch_out.append(item_resp)
            if not batch_out:
                logger.info(
                    "mcp_post_notification batch_size=%d status=202 has_session=%s",
                    len(payload),
                    bool(resp_headers.get("Mcp-Session-Id")),
                )
                return Response(status_code=202, headers=resp_headers)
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

        rpc_methods = (
            [str(payload.get("method") or "")]
            if isinstance(payload, dict)
            else [str(item.get("method") or "") for item in payload if isinstance(item, dict)]
            if isinstance(payload, list)
            else []
        )
        if (
            isinstance(json_body, dict)
            and isinstance(json_body.get("result"), dict)
            and json_body["result"].get("protocolVersion")
        ):
            resp_headers["MCP-Protocol-Version"] = str(json_body["result"]["protocolVersion"])
        logger.info(
            "mcp_post methods=%s protocol=%s has_session=%s",
            ",".join(rpc_methods) or "unknown",
            resp_headers.get("MCP-Protocol-Version")
            or request.headers.get("mcp-protocol-version")
            or "",
            bool(resp_headers.get("Mcp-Session-Id")),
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
    def mcp_sse_endpoint(request: Request) -> Response:
        """MCP Streamable HTTP GET endpoint: return 405 when no standalone SSE stream is offered."""
        logger.info(
            "mcp_get_405 has_session=%s",
            bool((request.headers.get("mcp-session-id") or "").strip()),
        )
        return Response(
            status_code=405,
            headers={"Allow": "POST, DELETE, HEAD, OPTIONS"},
        )

    @application.head("/mcp", tags=["mcp"])
    def mcp_head_probe() -> Response:
        """MCP Streamable HTTP 探活端点（供客户端校验可达性与鉴权挑战）。"""
        return Response(
            status_code=200,
            headers={"Content-Type": "application/json", "Cache-Control": "no-cache"},
        )

    @application.delete("/mcp", tags=["mcp"])
    def mcp_delete_session(request: Request) -> Response:
        """Terminate an MCP 2025-03-26 Streamable HTTP session."""
        incoming_sid = (request.headers.get("mcp-session-id") or "").strip()
        existed = incoming_sid in request.app.state.mcp_sessions if incoming_sid else False
        if incoming_sid:
            request.app.state.mcp_sessions.discard(incoming_sid)
        logger.info("mcp_delete had_session=%s", existed)
        return Response(status_code=204)

    application.include_router(mcp_oauth_routes.router)
    application.include_router(ontologies_v2.router, prefix="/api/v2")
    application.include_router(documents.router, prefix="/api/v1")
    application.include_router(drive.router, prefix="/api/v1")
    application.include_router(retrieval.router, prefix="/api/v1")
    application.include_router(ontology.router, prefix="/api/v1")
    application.include_router(wiki.router, prefix="/api/v1")
    application.include_router(conversations.router, prefix="/api/v1")
    application.include_router(system.router, prefix="/api/v1")

    _share_zero_width_re = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
    _share_leading_punct = "\"'“‘([<{（【《〈「『"
    _share_trailing_punct = ".,;:!?)]}>）】》。，、！？；：\"'”’》〉」』"
    _generic_share_titles = frozenset(
        {
            "微信",
            "wechat",
            "weixin",
            "微信公众平台",
            "weixin official accounts platform",
            "x",
            "twitter",
        }
    )

    def _clean_shared_url(raw: str) -> str:
        cleaned = _share_zero_width_re.sub("", raw or "").strip()
        while cleaned and cleaned[0] in _share_leading_punct:
            cleaned = cleaned[1:].strip()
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
        return cleaned.replace("&amp;", "&")

    _share_priority_x_host_re = re.compile(
        r"^(?:(?:[a-z0-9-]+\.)*(?:x|twitter|fxtwitter|fixupx|vxtwitter|twittpr)\.com|t\.co)$",
        re.IGNORECASE,
    )
    _share_priority_wx_host_re = re.compile(
        r"^(?:[a-z0-9-]+\.)*mp\.weixin\.qq\.com$",
        re.IGNORECASE,
    )
    _share_url_find_re = re.compile(r"https?://[^\s\"'<>）】》。，、！？；：”’》〉」』]+")

    def _is_priority_share_url(candidate: str) -> bool:
        try:
            host = (urlparse(candidate).hostname or "").strip().lower().rstrip(".")
        except ValueError:
            return False
        if not host:
            return False
        return bool(
            _share_priority_wx_host_re.match(host)
            or _share_priority_x_host_re.match(host)
        )

    def _extract_priority_shared_url(raw_text: str) -> str:
        candidates = [
            _clean_shared_url(raw_match)
            for raw_match in _share_url_find_re.findall(raw_text)
        ]
        cleaned_candidates = [c for c in candidates if c]
        if not cleaned_candidates:
            return ""
        for candidate in cleaned_candidates:
            if _is_priority_share_url(candidate):
                return candidate
        return cleaned_candidates[0]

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
            extracted = _extract_priority_shared_url(raw_text)
            if extracted:
                params["share_url"] = extracted
            else:
                params["share_text"] = raw_text[:1500]
        if raw_title and raw_title.lower() not in _generic_share_titles:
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
