"""REST API routes for Google Drive watched folder discovery and automated ontology processing."""

from __future__ import annotations

import html
import json
import secrets
import sqlite3
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from doc_tor.api.drive_helpers import (
    ProxyDownloadTooLargeError,
    build_bounded_download_response,
    build_content_disposition,
    download_user_storage_file_bounded,
    extract_drive_headers,
    map_drive_http_error,
    reject_linkml_artifact_if_needed,
    require_drive_folder,
    require_drive_token,
    resolve_drive_context,
)
from doc_tor.drive.oauth import (
    DEFAULT_DRIVE_OAUTH_SCOPE,
    DriveOAuthError,
    DriveOAuthManager,
    DriveServerOAuthDisabledError,
    has_server_drive_credentials,
    is_server_drive_oauth_enabled,
)
from doc_tor.drive.service import _guess_artifact_content_type
from doc_tor.ontology.linkml_importer import LinkMLImportError
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.drive_providers import (
    LocalMirrorDisabledError,
    assert_local_mirror_allowed,
)
from doc_tor.storage.gdrive import DriveSyncError

router = APIRouter(prefix="/drive", tags=["drive-sync"])


def _json_for_inline_script(value: Any) -> str:
    """对写入内联 script 标签的 JSON 文本进行 HTML 与行分隔符转义，防止 XSS。"""
    raw = json.dumps(value, ensure_ascii=False)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _ensure_local_mirror_allowed(
    request: Request,
    *,
    provider: str | None,
    folder_ref: str | None = None,
) -> None:
    try:
        assert_local_mirror_allowed(
            _kb(request).settings,
            provider=provider,
            folder_ref=folder_ref,
        )
    except LocalMirrorDisabledError as exc:
        raise _map_drive_error(exc) from exc


def _ensure_watch_local_mirror_allowed(request: Request, watch_id: str | None) -> None:
    cleaned = (watch_id or "").strip()
    if not cleaned:
        return
    existing = _kb(request).drive.get_watch(cleaned)
    if existing is not None:
        _ensure_local_mirror_allowed(
            request,
            provider=existing.provider,
            folder_ref=existing.folder_ref,
        )


def _restore_watch_from_headers(request: Request) -> Any:
    _, folder_id, folder_name = extract_drive_headers(request)
    if not folder_id:
        return None
    return _kb(request).drive.ensure_watch_from_context(folder_id, folder_name=folder_name)


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _drive_token(request: Request) -> str | None:
    token, _, _ = extract_drive_headers(request)
    return token


def _drive_folder_id(request: Request) -> str | None:
    _, folder_id, _ = extract_drive_headers(request)
    return folder_id or None


def _drive_folder_name(request: Request) -> str:
    _, _, folder_name = extract_drive_headers(request)
    return folder_name


def _drive_oauth(request: Request) -> DriveOAuthManager:
    mgr = getattr(request.app.state, "drive_oauth", None)
    if mgr is None:
        mgr = DriveOAuthManager(_kb(request).settings.data_dir)
        mgr.apply_to_settings(_kb(request).settings)
        request.app.state.drive_oauth = mgr
    return mgr


def _default_oauth_redirect_uri(request: Request) -> str:
    return str(request.url_for("drive_oauth_callback"))


def _require_drive_token(request: Request) -> str | None:
    """优先读取请求头中的临时访问令牌；若服务端已配置长期凭据则允许免请求头续期。"""
    token = _drive_token(request)
    if token:
        return token
    settings = _kb(request).settings
    _drive_oauth(request).apply_to_settings(settings)
    if has_server_drive_credentials(settings):
        return None
    return require_drive_token(request)


class DriveOAuthConfigRequest(BaseModel):
    client_id: str = ""
    client_secret: str | None = None


def _render_oauth_callback_html(
    *,
    ok: bool,
    title: str,
    message: str,
    email: str = "",
) -> HTMLResponse:
    payload = _json_for_inline_script(
        {
            "type": "doc-tor:drive-oauth-complete",
            "ok": ok,
            "email": email,
            "message": message,
        }
    )
    nonce = secrets.token_urlsafe(16)
    safe_title = html.escape(title)
    safe_message = html.escape(message)
    accent = "#107c10" if ok else "#b90e1c"
    bg = "#f1faf1" if ok else "#fdf3f4"
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title}</title>
  <style>
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif;
      background:
        radial-gradient(60% 55% at 15% 15%, rgba(124, 179, 255, 0.28), transparent 70%),
        radial-gradient(55% 55% at 85% 15%, rgba(196, 152, 255, 0.26), transparent 70%),
        #f4f6fb;
      color: #1f1f1f;
    }}
    .card {{
      max-width: 440px;
      margin: 24px;
      padding: 28px 32px;
      border-radius: 16px;
      background: rgba(255, 255, 255, 0.82);
      backdrop-filter: blur(20px);
      border: 1px solid rgba(255, 255, 255, 0.9);
      box-shadow: 0 10px 30px rgba(15, 23, 42, 0.12);
      text-align: center;
    }}
    .badge {{
      display: inline-block;
      padding: 4px 12px;
      border-radius: 999px;
      background: {bg};
      color: {accent};
      font-size: 13px;
      font-weight: 600;
      margin-bottom: 12px;
    }}
    h1 {{ margin: 0 0 10px; font-size: 20px; }}
    p {{ margin: 0 0 18px; font-size: 14px; line-height: 1.6; color: #4a4a4a; }}
    button {{
      padding: 8px 18px;
      border: none;
      border-radius: 8px;
      background: #0f6cbd;
      color: #fff;
      font-size: 14px;
      cursor: pointer;
    }}
  </style>
</head>
<body>
  <div class="card">
    <div class="badge">{"授权成功" if ok else "授权未完成"}</div>
    <h1>{safe_title}</h1>
    <p>{safe_message}</p>
    <button type="button" id="close-btn">关闭此窗口</button>
  </div>
  <script nonce="{nonce}">
    (function () {{
      var btn = document.getElementById("close-btn");
      if (btn) {{
        btn.addEventListener("click", function () {{ window.close(); }});
      }}
      var data = {payload};
      if (window.opener && !window.opener.closed) {{
        try {{ window.opener.postMessage(data, window.location.origin); }} catch (e) {{}}
      }}
      if (data.ok && window.opener && !window.opener.closed) {{
        setTimeout(function () {{ window.close(); }}, 1500);
      }}
    }})();
  </script>
</body>
</html>"""
    return HTMLResponse(
        content=doc,
        status_code=200 if ok else 400,
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": (
                "default-src 'none'; "
                "style-src 'unsafe-inline'; "
                f"script-src 'nonce-{nonce}'; "
                "base-uri 'none'; "
                "form-action 'none'; "
                "frame-ancestors 'none'"
            ),
        },
    )


def _map_drive_error(exc: DriveSyncError) -> HTTPException:
    return map_drive_http_error(exc)


class TestDriveConnectionRequest(BaseModel):
    folder_ref: str
    provider: str = "auto"


class CreateDriveWatchRequest(BaseModel):
    name: str = ""
    folder_ref: str
    provider: str = "auto"
    include_subfolders: bool = True
    allowed_extensions: list[str] = Field(default_factory=list)
    default_domain: str = ""
    default_tags: list[str] = Field(default_factory=list)
    auto_process_mode: str = "manual_confirm"
    poll_interval_seconds: int = Field(default=300, ge=10)
    compile_wiki: bool = True
    retract_on_remote_delete: bool = False
    enabled: bool = True


class UpdateDriveWatchRequest(BaseModel):
    name: str | None = None
    folder_ref: str | None = None
    provider: str | None = None
    include_subfolders: bool | None = None
    allowed_extensions: list[str] | None = None
    default_domain: str | None = None
    default_tags: list[str] | None = None
    auto_process_mode: str | None = None
    poll_interval_seconds: int | None = Field(default=None, ge=10)
    compile_wiki: bool | None = None
    retract_on_remote_delete: bool | None = None
    enabled: bool | None = None


class ScanDriveRequest(BaseModel):
    watch_id: str | None = None
    auto_process: bool | None = None
    auto_import_linkml: bool = True


class ProcessDriveRequest(BaseModel):
    watch_id: str | None = None
    item_ids: list[str] | None = None
    include_updated: bool = True
    retry_failed: bool = False
    wait: bool = False


class DriveStorageSetupRequest(BaseModel):
    mode: str = "bind"
    folder_name: str = ""
    folder_ref: str = ""
    auto_process_mode: str = "manual_confirm"


class DriveStorageSyncRequest(BaseModel):
    folder_id: str = ""
    folder_name: str = ""
    folder_url: str = ""
    auto_process: bool | None = None
    auto_import_linkml: bool = True
    wait: bool = False


class DriveLinkMLSyncRequest(BaseModel):
    folder_id: str | None = None
    folder_name: str = ""
    watch_id: str | None = None
    file_ids: list[str] | None = None
    include_subfolders: bool = True
    force_reimport: bool = False


def _ensure_drive_server_oauth_enabled(request: Request) -> None:
    settings = _kb(request).settings
    if not is_server_drive_oauth_enabled(settings):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "drive_server_oauth_disabled",
                "message": (
                    "当前运行模式已禁用服务端 Google Drive OAuth 写盘路由，"
                    "请改用端侧授权透传。"
                ),
            },
        )


@router.get("/oauth/status")
def get_drive_oauth_status(
    request: Request,
    redirect_uri: str | None = Query(default=None),
) -> dict[str, Any]:
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    effective_redirect = (redirect_uri or "").strip() or _default_oauth_redirect_uri(request)
    if not is_server_drive_oauth_enabled(settings):
        return mgr.get_status(settings, redirect_uri=effective_redirect)
    mgr.apply_to_settings(settings)
    return mgr.get_status(settings, redirect_uri=effective_redirect)


@router.post("/oauth/config")
def save_drive_oauth_config(
    payload: DriveOAuthConfigRequest,
    request: Request,
) -> dict[str, Any]:
    _ensure_drive_server_oauth_enabled(request)
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    try:
        status = mgr.save_config(
            settings,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
        )
    except DriveServerOAuthDisabledError as exc:
        raise HTTPException(
            status_code=403,
            detail={"code": "drive_server_oauth_disabled", "message": str(exc)},
        ) from exc
    except DriveOAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    status["redirect_uri"] = _default_oauth_redirect_uri(request)
    return status


@router.get("/oauth/start")
def start_drive_oauth(
    request: Request,
    redirect: bool = Query(default=False),
    redirect_uri: str | None = Query(default=None),
    scope: str = Query(default=DEFAULT_DRIVE_OAUTH_SCOPE),
) -> Any:
    _ensure_drive_server_oauth_enabled(request)
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    effective_redirect = (redirect_uri or "").strip() or _default_oauth_redirect_uri(request)
    try:
        auth_url, state = mgr.build_auth_url(
            settings,
            redirect_uri=effective_redirect,
            scope=scope,
        )
    except DriveServerOAuthDisabledError as exc:
        raise HTTPException(
            status_code=403,
            detail={"code": "drive_server_oauth_disabled", "message": str(exc)},
        ) from exc
    except DriveOAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if redirect:
        return RedirectResponse(url=auth_url, status_code=302)
    return {
        "auth_url": auth_url,
        "state": state,
        "redirect_uri": effective_redirect,
        "scope": scope,
    }


@router.get("/oauth/callback", name="drive_oauth_callback", include_in_schema=True)
async def drive_oauth_callback(
    request: Request,
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
    error_description: str = Query(default=""),
) -> HTMLResponse:
    _ensure_drive_server_oauth_enabled(request)
    if error:
        desc = (error_description or error).strip()
        return _render_oauth_callback_html(
            ok=False,
            title="Google 授权被取消或失败",
            message=f"返回原因：{desc}",
        )
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    try:
        status = await run_in_threadpool(
            mgr.exchange_code,
            settings,
            code=code,
            state=state,
            redirect_uri=_default_oauth_redirect_uri(request),
        )
    except DriveServerOAuthDisabledError as exc:
        raise HTTPException(
            status_code=403,
            detail={"code": "drive_server_oauth_disabled", "message": str(exc)},
        ) from exc
    except DriveOAuthError as exc:
        return _render_oauth_callback_html(
            ok=False,
            title="保存刷新令牌失败",
            message=str(exc),
        )
    email = str(status.get("email") or "").strip()
    msg = (
        f"已成功绑定账号 {email} 并持久化保存刷新令牌，后续读写 Google Drive 无需再次打开授权页面。"
        if email
        else "已成功保存刷新令牌，后续读写 Google Drive 无需再次打开授权页面。"
    )
    return _render_oauth_callback_html(
        ok=True,
        title="长期免页面授权已启用",
        message=msg,
        email=email,
    )


@router.post("/oauth/disconnect")
@router.delete("/oauth/disconnect")
def disconnect_drive_oauth(
    request: Request,
    clear_client: bool = Query(default=False),
) -> dict[str, Any]:
    _ensure_drive_server_oauth_enabled(request)
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    status = mgr.clear_token(settings, clear_client=clear_client)
    status["redirect_uri"] = _default_oauth_redirect_uri(request)
    return status


@router.delete("/oauth/token")
def delete_drive_oauth_token(
    request: Request,
    clear_client: bool = Query(default=False),
) -> dict[str, Any]:
    _ensure_drive_server_oauth_enabled(request)
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    status = mgr.clear_token(settings, clear_client=clear_client)
    status["redirect_uri"] = _default_oauth_redirect_uri(request)
    return status


@router.get("/storage/about")
async def get_drive_storage_about(request: Request) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.get_user_storage_about,
            access_token=token,
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/storage/setup")
async def setup_drive_storage(
    payload: DriveStorageSetupRequest,
    request: Request,
) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.setup_user_storage,
            access_token=token,
            mode=payload.mode,
            folder_name=payload.folder_name,
            folder_ref=payload.folder_ref,
            auto_process_mode=payload.auto_process_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/storage/files")
async def list_drive_storage_files(
    request: Request,
    folder_id: str | None = Query(default=None),
) -> dict[str, Any]:
    token, effective_folder_id, _ = resolve_drive_context(
        request,
        query_folder_id=folder_id,
    )
    if not token:
        token = _require_drive_token(request)
    effective_folder_id = require_drive_folder(effective_folder_id)
    try:
        return await run_in_threadpool(
            _kb(request).drive.list_user_storage_files,
            access_token=token,
            folder_id=effective_folder_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/storage/sync")
async def sync_drive_storage(
    request: Request,
    payload: DriveStorageSyncRequest | None = None,
) -> dict[str, Any]:
    body = payload or DriveStorageSyncRequest()
    token, effective_folder_id, effective_folder_name = resolve_drive_context(
        request,
        body_folder_id=body.folder_id,
        body_folder_name=body.folder_name,
    )
    if not token:
        token = _require_drive_token(request)
    effective_folder_id = require_drive_folder(effective_folder_id)
    try:
        return await run_in_threadpool(
            _kb(request).drive.sync_user_storage,
            access_token=token,
            folder_id=effective_folder_id,
            folder_name=effective_folder_name,
            folder_url=body.folder_url,
            auto_process=body.auto_process,
            auto_import_linkml=body.auto_import_linkml,
            wait=body.wait,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/linkml/files")
async def list_drive_linkml_files(
    request: Request,
    folder_id: str | None = Query(default=None),
    watch_id: str | None = Query(default=None),
    include_subfolders: bool = Query(default=True),
) -> dict[str, Any]:
    """List paired and standalone LinkML YAML files in the user's configured Drive sync folder."""
    kb = _kb(request)
    _drive_oauth(request).apply_to_settings(kb.settings)
    hdr_token, hdr_folder_id, hdr_folder_name = extract_drive_headers(request)
    explicit_folder_id = (folder_id or "").strip() or None
    explicit_watch_id = (watch_id or "").strip() or None
    effective_folder_id: str | None = explicit_folder_id
    effective_watch_id: str | None = explicit_watch_id
    effective_folder_name = hdr_folder_name

    if not effective_folder_id:
        if effective_watch_id:
            if kb.db.get_drive_watch(effective_watch_id) is None and hdr_folder_id:
                restored = _restore_watch_from_headers(request)
                if restored is not None:
                    effective_watch_id = restored.id
        elif hdr_folder_id:
            effective_folder_id = hdr_folder_id

    if effective_folder_id:
        _ensure_local_mirror_allowed(
            request,
            provider="auto",
            folder_ref=effective_folder_id,
        )
    elif effective_watch_id:
        _ensure_watch_local_mirror_allowed(request, effective_watch_id)

    try:
        return await run_in_threadpool(
            kb.drive.list_drive_linkml_files,
            access_token=hdr_token,
            folder_id=effective_folder_id,
            folder_name=effective_folder_name,
            watch_id=effective_watch_id,
            include_subfolders=include_subfolders,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "drive_folder_not_configured",
                "message": str(exc),
            },
        ) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.post("/linkml/sync")
async def sync_drive_linkml_files(
    request: Request,
    payload: DriveLinkMLSyncRequest | None = None,
) -> dict[str, Any]:
    """Pull and import paired & standalone LinkML YAML files from the configured Drive folder."""
    body = payload or DriveLinkMLSyncRequest()
    kb = _kb(request)
    _drive_oauth(request).apply_to_settings(kb.settings)
    hdr_token, hdr_folder_id, hdr_folder_name = extract_drive_headers(request)
    explicit_folder_id = (body.folder_id or "").strip() or None
    explicit_watch_id = (body.watch_id or "").strip() or None
    effective_folder_id: str | None = explicit_folder_id
    effective_watch_id: str | None = explicit_watch_id
    effective_folder_name = (body.folder_name or "").strip() or hdr_folder_name

    if not effective_folder_id:
        if effective_watch_id:
            if kb.db.get_drive_watch(effective_watch_id) is None and hdr_folder_id:
                restored = _restore_watch_from_headers(request)
                if restored is not None:
                    effective_watch_id = restored.id
        elif hdr_folder_id:
            effective_folder_id = hdr_folder_id

    if effective_folder_id:
        _ensure_local_mirror_allowed(
            request,
            provider="auto",
            folder_ref=effective_folder_id,
        )
    elif effective_watch_id:
        _ensure_watch_local_mirror_allowed(request, effective_watch_id)

    try:
        return await run_in_threadpool(
            kb.drive.sync_linkml_from_drive,
            access_token=hdr_token,
            folder_id=effective_folder_id,
            folder_name=effective_folder_name,
            watch_id=effective_watch_id,
            file_ids=body.file_ids,
            include_subfolders=body.include_subfolders,
            force_reimport=body.force_reimport,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "drive_folder_not_configured",
                "message": str(exc),
            },
        ) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/storage/files/{file_id}/download")
async def download_drive_storage_file(
    file_id: str,
    request: Request,
    inline: bool = Query(default=False),
) -> Response:
    token = _require_drive_token(request)
    kb = _kb(request)
    max_bytes = kb.settings.max_proxy_download_bytes
    try:
        dl = await run_in_threadpool(
            download_user_storage_file_bounded,
            kb,
            access_token=token,
            file_id=file_id,
            max_bytes=max_bytes,
        )
    except ProxyDownloadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    media_type = (
        _guess_artifact_content_type(dl.filename, fallback=dl.mime_type)
        if inline
        else dl.mime_type
    )
    return build_bounded_download_response(
        dl,
        inline=inline,
        media_type=media_type,
        cache_control="private, max-age=3600",
    )


@router.delete("/storage/files/{file_id}")
async def trash_drive_storage_file(
    file_id: str,
    request: Request,
    permanent: bool = Query(default=False),
) -> dict[str, Any]:
    token = _require_drive_token(request)
    try:
        return await run_in_threadpool(
            _kb(request).drive.trash_user_storage_file,
            access_token=token,
            file_id=file_id,
            permanent=permanent,
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/status")
def get_drive_status(
    request: Request,
    watch_id: str | None = Query(default=None),
) -> dict[str, Any]:
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    return kb.drive.get_status(watch_id=effective_watch_id)


@router.post("/test-connection")
async def test_drive_connection(
    payload: TestDriveConnectionRequest,
    request: Request,
) -> dict[str, Any]:
    _ensure_local_mirror_allowed(
        request,
        provider=payload.provider,
        folder_ref=payload.folder_ref,
    )
    try:
        return await run_in_threadpool(
            _kb(request).drive.test_connection,
            folder_ref=payload.folder_ref,
            provider=payload.provider,
            access_token=_drive_token(request),
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/watches")
def list_drive_watches(
    request: Request,
    enabled_only: bool = Query(default=False),
) -> dict[str, Any]:
    _restore_watch_from_headers(request)
    watches = _kb(request).drive.list_watches(enabled_only=enabled_only)
    return {"data": [w.model_dump(mode="json") for w in watches]}


@router.post("/watches")
def create_drive_watch(
    payload: CreateDriveWatchRequest,
    request: Request,
) -> dict[str, Any]:
    _ensure_local_mirror_allowed(
        request,
        provider=payload.provider,
        folder_ref=payload.folder_ref,
    )
    try:
        watch = _kb(request).drive.create_watch(
            name=payload.name,
            folder_ref=payload.folder_ref,
            provider=payload.provider,
            include_subfolders=payload.include_subfolders,
            allowed_extensions=payload.allowed_extensions,
            default_domain=payload.default_domain,
            default_tags=payload.default_tags,
            auto_process_mode=payload.auto_process_mode,
            poll_interval_seconds=payload.poll_interval_seconds,
            compile_wiki=payload.compile_wiki,
            retract_on_remote_delete=payload.retract_on_remote_delete,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail="A Drive watch for this folder already exists.",
        ) from exc
    return watch.model_dump(mode="json")


@router.patch("/watches/{watch_id}")
def update_drive_watch(
    watch_id: str,
    payload: UpdateDriveWatchRequest,
    request: Request,
) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    existing = _kb(request).drive.get_watch(watch_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Drive watch '{watch_id}' not found")
    effective_provider = (
        updates["provider"] if updates.get("provider") is not None else existing.provider
    )
    effective_folder_ref = (
        updates["folder_ref"] if updates.get("folder_ref") is not None else existing.folder_ref
    )
    _ensure_local_mirror_allowed(
        request,
        provider=effective_provider,
        folder_ref=effective_folder_ref,
    )
    try:
        updated = _kb(request).drive.update_watch(
            watch_id,
            **updates,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Drive watch '{watch_id}' not found")
    return updated.model_dump(mode="json")


@router.delete("/watches/{watch_id}")
def delete_drive_watch(
    watch_id: str,
    request: Request,
    retract_documents: bool = Query(default=False),
) -> dict[str, Any]:
    deleted = _kb(request).drive.delete_watch(watch_id, retract_documents=retract_documents)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Drive watch '{watch_id}' not found")
    return {"deleted": True}


@router.post("/watches/{watch_id}/upload")
async def upload_to_drive_watch(
    watch_id: str,
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    rel_subdir: str = Form(""),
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
    reject_linkml_artifact_if_needed(filename, data, rel_subdir=rel_subdir)
    try:
        uploaded = await run_in_threadpool(
            kb.drive.upload_to_watch,
            watch_id,
            filename=filename,
            data=data,
            rel_subdir=rel_subdir,
            access_token=_drive_token(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    return uploaded.model_dump(mode="json")


@router.post("/scan")
async def scan_drive_watches(
    request: Request,
    payload: ScanDriveRequest | None = None,
) -> dict[str, Any]:
    body = payload or ScanDriveRequest()
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = body.watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    _ensure_watch_local_mirror_allowed(request, effective_watch_id)
    try:
        return await run_in_threadpool(
            kb.drive.scan,
            watch_id=effective_watch_id,
            trigger="api",
            auto_process=body.auto_process,
            auto_import_linkml=body.auto_import_linkml,
            wait_auto=False,
            access_token=_drive_token(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc


@router.get("/items")
def list_drive_items(
    request: Request,
    watch_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    include_artifacts: bool = Query(default=False),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, Any]:
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    items = kb.drive.list_items(
        watch_id=effective_watch_id,
        status=status,
        query=q,
        include_artifacts=include_artifacts,
        limit=limit,
    )
    return {
        "counts": kb.drive.get_status(watch_id=effective_watch_id)["counts"],
        "data": [i.model_dump(mode="json") for i in items],
    }


@router.get("/items/{item_id}/artifacts/{artifact_ref:path}")
async def get_drive_item_artifact(
    item_id: str,
    artifact_ref: str,
    request: Request,
    inline: bool = Query(default=False),
) -> Response:
    """View or download a LinkML artifact strictly owned by ``item_id`` across providers."""
    try:
        filename, content_type, data = await run_in_threadpool(
            _kb(request).drive.read_drive_item_artifact,
            item_id,
            artifact_ref,
            access_token=_drive_token(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "Content-Disposition": build_content_disposition(filename, inline=inline),
        },
    )


@router.post("/items/{item_id}/import-linkml")
async def import_drive_item_linkml(item_id: str, request: Request) -> dict[str, Any]:
    """Manually trigger or retry deterministic LinkML ontology import for a Drive item."""
    try:
        item, import_result = await run_in_threadpool(
            _kb(request).drive.import_item_linkml,
            item_id,
            access_token=_drive_token(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LinkMLImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    return {
        "item": item.model_dump(mode="json"),
        "import_result": import_result,
    }


@router.post("/items/{item_id}/ignore")
def ignore_drive_item(item_id: str, request: Request) -> dict[str, Any]:
    try:
        item = _kb(request).drive.set_item_ignored(item_id, True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail=f"Drive sync item '{item_id}' not found")
    return item.model_dump(mode="json")


@router.post("/items/{item_id}/unignore")
def unignore_drive_item(item_id: str, request: Request) -> dict[str, Any]:
    try:
        item = _kb(request).drive.set_item_ignored(item_id, False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail=f"Drive sync item '{item_id}' not found")
    return item.model_dump(mode="json")


@router.post("/items/{item_id}/retract")
def retract_drive_item(
    item_id: str,
    request: Request,
    remove_record: bool = Query(default=True),
) -> dict[str, Any]:
    try:
        return _kb(request).drive.retract_item(item_id, remove_record=remove_record)
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/process")
async def process_drive_items(
    request: Request,
    payload: ProcessDriveRequest | None = None,
) -> dict[str, Any]:
    body = payload or ProcessDriveRequest()
    kb = _kb(request)
    restored = _restore_watch_from_headers(request)
    effective_watch_id = body.watch_id
    if (
        effective_watch_id
        and kb.db.get_drive_watch(effective_watch_id.strip()) is None
        and restored is not None
    ):
        effective_watch_id = restored.id
    _ensure_watch_local_mirror_allowed(request, effective_watch_id)
    try:
        job = await run_in_threadpool(
            kb.drive.start_processing,
            watch_id=effective_watch_id,
            item_ids=body.item_ids,
            include_updated=body.include_updated,
            retry_failed=body.retry_failed,
            trigger="api",
            wait=body.wait,
            access_token=_drive_token(request),
        )
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    return job.model_dump(mode="json")


@router.get("/jobs")
def list_drive_jobs(
    request: Request,
    watch_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    jobs = _kb(request).drive.list_jobs(watch_id=watch_id, limit=limit)
    return {"data": [j.model_dump(mode="json") for j in jobs]}


@router.get("/jobs/{job_id}")
def get_drive_job(job_id: str, request: Request) -> dict[str, Any]:
    job = _kb(request).drive.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Drive sync job '{job_id}' not found")
    return job.model_dump(mode="json")


@router.post("/jobs/{job_id}/cancel")
def cancel_drive_job(job_id: str, request: Request) -> dict[str, Any]:
    job = _kb(request).drive.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Drive sync job '{job_id}' not found")
    return job.model_dump(mode="json")
