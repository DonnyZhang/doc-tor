"""REST API routes for Google Drive watched folder discovery and automated ontology processing."""

from __future__ import annotations

import html
import mimetypes
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from doc_tor.api.drive_helpers import (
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
    has_server_drive_credentials,
)
from doc_tor.drive.service import _guess_artifact_content_type
from doc_tor.models.drive import parse_drive_folder_ref
from doc_tor.ontology.linkml_importer import LinkMLImportError
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.drive_providers import (
    GOOGLE_WORKSPACE_EXPORTS,
    DriveAuthError,
    GoogleDriveRestProvider,
    _extract_http_error,
    _is_docs_editor_export_error,
    _safe_int,
    _safe_local_path_exists,
)
from doc_tor.storage.gdrive import DriveSyncError

router = APIRouter(prefix="/drive", tags=["drive-sync"])

# 禁止内联渲染的可执行或高危文档类型，防止通过私有文件代理触发脚本执行。
_UNSAFE_INLINE_MIMES: frozenset[str] = frozenset(
    {
        "image/svg+xml",
        "text/html",
        "application/xhtml+xml",
        "application/javascript",
        "text/javascript",
        "application/xml",
        "text/xml",
    }
)
# 独立拦截高危文件扩展名，防止上游返回错误或宽泛 MIME 时绕过内联降级。
_UNSAFE_INLINE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".svg",
        ".svgz",
        ".html",
        ".htm",
        ".xhtml",
        ".js",
        ".mjs",
        ".xml",
    }
)


def _build_content_disposition(filename: str, *, inline: bool = False) -> str:
    disposition = "inline" if inline else "attachment"
    clean_name = (filename or "download").replace("\r", "").replace("\n", "").strip() or "download"
    ascii_fallback = re.sub(r'[^A-Za-z0-9._-]+', "_", clean_name).strip("._") or "download"
    encoded = quote(clean_name, safe="")
    return f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


class _ProxyDownloadTooLargeError(Exception):
    """Raised when a proxied Google Drive download exceeds the configured byte cap."""


def _ensure_local_mirror_allowed(
    request: Request,
    *,
    provider: str | None,
    folder_ref: str | None = None,
) -> None:
    if _kb(request).settings.effective_allow_local_mirror:
        return
    prov = (provider or "auto").strip().lower()
    ref = (folder_ref or "").strip()
    is_local = prov == "local_mirror"
    if not is_local and prov in {"", "auto"} and ref:
        parsed = parse_drive_folder_ref(ref)
        is_local = parsed.get("kind") == "local_path" or _safe_local_path_exists(ref)
    if is_local:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "local_mirror_disabled",
                "message": (
                    "The local_mirror Drive provider is disabled in this environment "
                    "(DOC_TOR_ALLOW_LOCAL_MIRROR=false)."
                ),
            },
        )


def _check_content_length_cap(headers: httpx.Headers, max_bytes: int) -> None:
    raw_len = (headers.get("content-length") or "").strip()
    if not raw_len:
        return
    try:
        declared = int(raw_len)
    except ValueError:
        return
    if declared > max_bytes:
        raise _ProxyDownloadTooLargeError(
            f"Download exceeds maximum allowed size of {max_bytes} bytes."
        )


def _read_stream_with_cap(
    prov: GoogleDriveRestProvider,
    url: str,
    *,
    params: dict[str, str],
    max_bytes: int,
) -> tuple[int, bytes, str, str]:
    """Stream a GET from Google Drive REST API enforcing a hard memory byte cap."""
    auth_headers, auth_params, refreshable = prov._get_auth(require_write=False)
    merged_params = {**params, **auth_params}
    chunk_size = 64 * 1024

    for attempt in range(2):
        try:
            with prov._client.stream(
                "GET",
                url,
                params=merged_params,
                headers=auth_headers,
            ) as resp:
                if resp.status_code == 401 and refreshable and attempt == 0:
                    prov._cached_access_token = None
                    prov._token_expires_at = 0.0
                    auth_headers, auth_params, _ = prov._get_auth(require_write=False)
                    merged_params = {**params, **auth_params}
                    continue
                if resp.status_code != 200:
                    err_body = resp.read().decode("utf-8", errors="replace")[:300]
                    return resp.status_code, b"", err_body, ""
                _check_content_length_cap(resp.headers, max_bytes)
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes(chunk_size=chunk_size):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise _ProxyDownloadTooLargeError(
                            f"Download exceeds maximum allowed size of {max_bytes} bytes."
                        )
                    chunks.append(chunk)
                return 200, b"".join(chunks), "", (resp.headers.get("content-type") or "")
        except httpx.HTTPError as exc:
            raise DriveSyncError(f"Google Drive API request failed (GET {url}): {exc}") from exc

    raise DriveSyncError(f"Google Drive API request failed (GET {url}): retry exhausted.")


def _download_user_storage_file_bounded(
    kb: KnowledgeBase,
    *,
    access_token: str | None,
    file_id: str,
    max_bytes: int,
) -> tuple[bytes, str, str]:
    clean_id = (file_id or "").strip()
    if not clean_id:
        raise DriveSyncError("Google Drive file_id must not be empty.")

    if access_token:
        prov_obj = kb.drive._rest_provider_for_token(access_token)
    else:
        prov_obj = kb.drive._provider_for("drive_api", "", access_token=None)
    if not isinstance(prov_obj, GoogleDriveRestProvider):
        raise DriveSyncError("Google Drive REST provider is required for file downloads.")

    try:
        meta_resp = prov_obj._request(
            "GET",
            f"{prov_obj.api_base_url}/files/{clean_id}",
            params={
                "fields": "id,name,mimeType,size,modifiedTime,webViewLink",
                "supportsAllDrives": "true",
            },
        )
        if meta_resp.status_code != 200:
            raise DriveSyncError(
                f"Cannot access Google Drive file '{clean_id}' ({_extract_http_error(meta_resp)})"
            )
        meta = meta_resp.json() if meta_resp.content else {}
        declared_size = _safe_int(meta.get("size"))
        if declared_size > max_bytes:
            raise _ProxyDownloadTooLargeError(
                f"Download exceeds maximum allowed size of {max_bytes} bytes."
            )
        name = str(meta.get("name") or f"{clean_id}.bin")
        mime_type = str(meta.get("mimeType") or "application/octet-stream")
        ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(mime_type)

        if ws_spec is not None:
            primary_mime = ws_spec["export_mime_type"]
            fallback_mime = ws_spec["fallback_mime_type"]
            export_ext = ws_spec["export_extension"]
            eff_name = (
                name
                if not export_ext or name.lower().endswith(export_ext.lower())
                else f"{name}{export_ext}"
            )
            export_url = f"{prov_obj.api_base_url}/files/{clean_id}/export"
            status, data, err_text, _ = _read_stream_with_cap(
                prov_obj,
                export_url,
                params={"mimeType": primary_mime},
                max_bytes=max_bytes,
            )
            if status in {400, 403, 415} and fallback_mime != primary_mime:
                status, data, err_text, _ = _read_stream_with_cap(
                    prov_obj,
                    export_url,
                    params={"mimeType": fallback_mime},
                    max_bytes=max_bytes,
                )
            if status != 200:
                err_cls = DriveAuthError if status in {401, 403} else DriveSyncError
                detail = f"HTTP {status}" + (f": {err_text}" if err_text else "")
                raise err_cls(
                    f"Failed to export Google Workspace document '{name}' ({clean_id}): {detail}"
                )
            return data, eff_name, primary_mime

        status, data, err_text, _ = _read_stream_with_cap(
            prov_obj,
            f"{prov_obj.api_base_url}/files/{clean_id}",
            params={"alt": "media", "supportsAllDrives": "true"},
            max_bytes=max_bytes,
        )
        if status == 403 and any(
            marker in err_text.lower()
            for marker in (
                "only files with binary content",
                "use export with docs editors",
                "filenotdownloadable",
                "exportnotpermitted",
            )
        ):
            status, data, err_text, _ = _read_stream_with_cap(
                prov_obj,
                f"{prov_obj.api_base_url}/files/{clean_id}/export",
                params={"mimeType": "text/plain"},
                max_bytes=max_bytes,
            )
            if status == 200:
                return data, name, mime_type
            err_cls = (
                DriveAuthError
                if status == 401
                or (
                    status == 403
                    and not _is_docs_editor_export_error(
                        httpx.Response(status_code=status, text=err_text)
                    )
                )
                else DriveSyncError
            )
            detail = f"HTTP {status}" + (f": {err_text}" if err_text else "")
            raise err_cls(f"Failed to export Google Drive file '{name}' ({clean_id}): {detail}")
        if status != 200:
            err_cls = DriveAuthError if status in {401, 403} else DriveSyncError
            detail = f"HTTP {status}" + (f": {err_text}" if err_text else "")
            raise err_cls(f"Failed to download Google Drive file '{name}' ({clean_id}): {detail}")
        out_mime = mime_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
        return data, name, out_mime
    finally:
        prov_obj.close()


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
    import json as _json

    payload = _json.dumps(
        {
            "type": "doc-tor:drive-oauth-complete",
            "ok": ok,
            "email": email,
            "message": message,
        },
        ensure_ascii=False,
    )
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
    <button type="button" onclick="window.close()">关闭此窗口</button>
  </div>
  <script>
    (function () {{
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
    return HTMLResponse(content=doc, status_code=200 if ok else 400)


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


@router.get("/oauth/status")
def get_drive_oauth_status(
    request: Request,
    redirect_uri: str | None = Query(default=None),
) -> dict[str, Any]:
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    mgr.apply_to_settings(settings)
    effective_redirect = (redirect_uri or "").strip() or _default_oauth_redirect_uri(request)
    return mgr.get_status(settings, redirect_uri=effective_redirect)


@router.post("/oauth/config")
def save_drive_oauth_config(
    payload: DriveOAuthConfigRequest,
    request: Request,
) -> dict[str, Any]:
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    try:
        status = mgr.save_config(
            settings,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
        )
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
    settings = _kb(request).settings
    mgr = _drive_oauth(request)
    effective_redirect = (redirect_uri or "").strip() or _default_oauth_redirect_uri(request)
    try:
        auth_url, state = mgr.build_auth_url(
            settings,
            redirect_uri=effective_redirect,
            scope=scope,
        )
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


@router.delete("/oauth/token")
def delete_drive_oauth_token(
    request: Request,
    clear_client: bool = Query(default=False),
) -> dict[str, Any]:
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
        data, filename, mime_type = await run_in_threadpool(
            _download_user_storage_file_bounded,
            kb,
            access_token=token,
            file_id=file_id,
            max_bytes=max_bytes,
        )
    except _ProxyDownloadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_error(exc) from exc
    media_type = _guess_artifact_content_type(filename, fallback=mime_type) if inline else mime_type
    base_media_type = (media_type or "").split(";", 1)[0].strip().lower()
    base_raw_mime = (mime_type or "").split(";", 1)[0].strip().lower()
    guessed_name_mime = (mimetypes.guess_type(filename or "")[0] or "").split(";", 1)[0].strip()
    guessed_name_mime = guessed_name_mime.lower()
    suffix = Path((filename or "").strip()).suffix.lower()
    is_unsafe_inline = (
        base_media_type in _UNSAFE_INLINE_MIMES
        or base_raw_mime in _UNSAFE_INLINE_MIMES
        or guessed_name_mime in _UNSAFE_INLINE_MIMES
        or suffix in _UNSAFE_INLINE_EXTENSIONS
    )
    effective_inline = bool(inline and not is_unsafe_inline)
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": _build_content_disposition(filename, inline=effective_inline),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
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
    return await run_in_threadpool(
        _kb(request).drive.test_connection,
        folder_ref=payload.folder_ref,
        provider=payload.provider,
        access_token=_drive_token(request),
    )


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
    if "provider" in updates or "folder_ref" in updates:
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
            "Content-Disposition": _build_content_disposition(filename, inline=inline),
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
