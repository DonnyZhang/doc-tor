"""Shared helper utilities for Google Drive API routes and LinkML upload guards."""

from __future__ import annotations

import mimetypes
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from doc_tor.api.auth import AUTH_ERROR_HEADER, ERR_DRIVE_AUTH_REQUIRED
from doc_tor.drive.protocol import (
    LINKML_ARTIFACT_REJECT_MESSAGE,
    classify_yaml_artifact,
    is_linkml_artifact_kind,
)
from doc_tor.drive.protocol import (
    normalize_content_hash as _strip_hash_prefix,
)
from doc_tor.storage.gdrive import DriveSyncError

if TYPE_CHECKING:
    from doc_tor.pipeline import KnowledgeBase
    from doc_tor.storage.drive_providers import GoogleDriveRestProvider

PROXY_DOWNLOAD_SPOOL_BYTES = 1024 * 1024
PROXY_DOWNLOAD_CHUNK_BYTES = 64 * 1024
MAX_UPSTREAM_ERROR_BODY_BYTES = 4096

# 禁止内联渲染的可执行或高危文档类型，防止通过私有文件代理触发脚本执行。
UNSAFE_INLINE_MIMES: frozenset[str] = frozenset(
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
UNSAFE_INLINE_EXTENSIONS: frozenset[str] = frozenset(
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
_FALLBACK_EXPORT_EXTENSIONS: dict[str, str] = {
    "text/plain": ".txt",
    "text/csv": ".csv",
    "text/markdown": ".md",
}


class ProxyDownloadTooLargeError(Exception):
    """代理下载超过配置的字节上限时抛出的异常。"""


@dataclass
class BoundedDownloadResult:
    """使用 SpooledTemporaryFile 承载的有界流式代理下载结果。"""

    spool: tempfile.SpooledTemporaryFile[bytes]
    filename: str
    mime_type: str
    size_bytes: int


def build_content_disposition(filename: str, *, inline: bool = False) -> str:
    """构造同时兼容 ASCII 回退与 UTF-8 文件名的 Content-Disposition 头。"""
    disposition = "inline" if inline else "attachment"
    clean_name = (filename or "download").replace("\r", "").replace("\n", "").strip() or "download"
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", clean_name).strip("._") or "download"
    encoded = quote(clean_name, safe="")
    return f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


def is_unsafe_inline_download(
    filename: str,
    media_type: str,
    raw_mime_type: str = "",
) -> bool:
    """判定指定文件名或 MIME 类型是否属于禁止内联渲染的高危类型。"""
    base_media_type = (media_type or "").split(";", 1)[0].strip().lower()
    base_raw_mime = (raw_mime_type or "").split(";", 1)[0].strip().lower()
    guessed_name_mime = (
        (mimetypes.guess_type(filename or "")[0] or "").split(";", 1)[0].strip().lower()
    )
    suffix = Path((filename or "").strip()).suffix.lower()
    return (
        base_media_type in UNSAFE_INLINE_MIMES
        or base_raw_mime in UNSAFE_INLINE_MIMES
        or guessed_name_mime in UNSAFE_INLINE_MIMES
        or suffix in UNSAFE_INLINE_EXTENSIONS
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
        raise ProxyDownloadTooLargeError(
            f"Download exceeds maximum allowed size of {max_bytes} bytes."
        )


def _read_error_body_bounded(
    resp: httpx.Response,
    *,
    max_bytes: int = MAX_UPSTREAM_ERROR_BODY_BYTES,
) -> str:
    """上游返回非 200 状态码时仅分块读取有限字节错误体，避免大体积响应耗尽内存。"""
    chunks: list[bytes] = []
    total = 0
    chunk_size = min(1024, max(1, max_bytes))
    for chunk in resp.iter_bytes(chunk_size=chunk_size):
        if not chunk:
            continue
        remaining = max_bytes - total
        if remaining <= 0:
            break
        piece = chunk[:remaining]
        chunks.append(piece)
        total += len(piece)
        if total >= max_bytes:
            break
    return b"".join(chunks).decode("utf-8", errors="replace")


def _read_stream_to_spool_with_cap(
    prov: GoogleDriveRestProvider,
    url: str,
    *,
    params: dict[str, str],
    max_bytes: int,
    spool_max_memory: int = PROXY_DOWNLOAD_SPOOL_BYTES,
) -> tuple[int, tempfile.SpooledTemporaryFile[bytes] | None, int, str, str]:
    """流式拉取 Google Drive REST 接口，边写入 SpooledTemporaryFile 边校验字节上限。"""
    auth_headers, auth_params, refreshable = prov._get_auth(require_write=False)
    merged_params = {**params, **auth_params}

    for attempt in range(2):
        spool: tempfile.SpooledTemporaryFile[bytes] | None = None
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
                    err_body = _read_error_body_bounded(resp)
                    return resp.status_code, None, 0, err_body, ""
                _check_content_length_cap(resp.headers, max_bytes)
                # 句柄需返回给 StreamingResponse 在响应结束或异常时统一关闭。
                spool = tempfile.SpooledTemporaryFile(  # noqa: SIM115
                    max_size=max(1024, spool_max_memory)
                )
                total = 0
                for chunk in resp.iter_bytes(chunk_size=PROXY_DOWNLOAD_CHUNK_BYTES):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise ProxyDownloadTooLargeError(
                            f"Download exceeds maximum allowed size of {max_bytes} bytes."
                        )
                    spool.write(chunk)
                spool.seek(0)
                return 200, spool, total, "", (resp.headers.get("content-type") or "")
        except ProxyDownloadTooLargeError:
            if spool is not None:
                spool.close()
            raise
        except httpx.HTTPError as exc:
            if spool is not None:
                spool.close()
            raise DriveSyncError(f"Google Drive API request failed (GET {url}): {exc}") from exc
        except Exception:
            if spool is not None:
                spool.close()
            raise

    raise DriveSyncError(f"Google Drive API request failed (GET {url}): retry exhausted.")


def download_user_storage_file_bounded(
    kb: KnowledgeBase,
    *,
    access_token: str | None,
    file_id: str,
    max_bytes: int,
    spool_max_memory: int = PROXY_DOWNLOAD_SPOOL_BYTES,
) -> BoundedDownloadResult:
    """执行三层上限校验并将 Google Drive 文件流式写入低内存 SpooledTemporaryFile。"""
    from doc_tor.storage.drive_providers import (
        GOOGLE_WORKSPACE_EXPORTS,
        DriveAuthError,
        GoogleDriveRestProvider,
        _extract_http_error,
        _is_docs_editor_export_error,
        _safe_int,
    )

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
            raise ProxyDownloadTooLargeError(
                f"Download exceeds maximum allowed size of {max_bytes} bytes."
            )
        name = str(meta.get("name") or f"{clean_id}.bin")
        mime_type = str(meta.get("mimeType") or "application/octet-stream")
        ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(mime_type)

        if ws_spec is not None:
            primary_mime = ws_spec["export_mime_type"]
            fallback_mime = ws_spec["fallback_mime_type"]
            export_ext = ws_spec["export_extension"]
            effective_mime = primary_mime
            export_url = f"{prov_obj.api_base_url}/files/{clean_id}/export"
            status, spool, total, err_text, _ = _read_stream_to_spool_with_cap(
                prov_obj,
                export_url,
                params={"mimeType": primary_mime},
                max_bytes=max_bytes,
                spool_max_memory=spool_max_memory,
            )
            if status in {400, 403, 415} and fallback_mime != primary_mime:
                if spool is not None:
                    spool.close()
                effective_mime = fallback_mime
                status, spool, total, err_text, _ = _read_stream_to_spool_with_cap(
                    prov_obj,
                    export_url,
                    params={"mimeType": fallback_mime},
                    max_bytes=max_bytes,
                    spool_max_memory=spool_max_memory,
                )
            if status != 200 or spool is None:
                if spool is not None:
                    spool.close()
                err_cls = DriveAuthError if status in {401, 403} else DriveSyncError
                detail = f"HTTP {status}" + (f": {err_text}" if err_text else "")
                raise err_cls(
                    f"Failed to export Google Workspace document '{name}' ({clean_id}): {detail}"
                )
            effective_ext = _FALLBACK_EXPORT_EXTENSIONS.get(effective_mime, export_ext)
            if effective_ext and not name.lower().endswith(effective_ext.lower()):
                if (
                    export_ext
                    and effective_ext != export_ext
                    and name.lower().endswith(export_ext.lower())
                ):
                    eff_name = f"{name[:-len(export_ext)]}{effective_ext}"
                else:
                    eff_name = f"{name}{effective_ext}"
            else:
                eff_name = name
            return BoundedDownloadResult(
                spool=spool,
                filename=eff_name,
                mime_type=effective_mime,
                size_bytes=total,
            )

        status, spool, total, err_text, _ = _read_stream_to_spool_with_cap(
            prov_obj,
            f"{prov_obj.api_base_url}/files/{clean_id}",
            params={"alt": "media", "supportsAllDrives": "true"},
            max_bytes=max_bytes,
            spool_max_memory=spool_max_memory,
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
            if spool is not None:
                spool.close()
            status, spool, total, err_text, _ = _read_stream_to_spool_with_cap(
                prov_obj,
                f"{prov_obj.api_base_url}/files/{clean_id}/export",
                params={"mimeType": "text/plain"},
                max_bytes=max_bytes,
                spool_max_memory=spool_max_memory,
            )
            if status == 200 and spool is not None:
                return BoundedDownloadResult(
                    spool=spool,
                    filename=name,
                    mime_type="text/plain",
                    size_bytes=total,
                )
            if spool is not None:
                spool.close()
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
        if status != 200 or spool is None:
            if spool is not None:
                spool.close()
            err_cls = DriveAuthError if status in {401, 403} else DriveSyncError
            detail = f"HTTP {status}" + (f": {err_text}" if err_text else "")
            raise err_cls(f"Failed to download Google Drive file '{name}' ({clean_id}): {detail}")
        out_mime = mime_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
        return BoundedDownloadResult(
            spool=spool,
            filename=name,
            mime_type=out_mime,
            size_bytes=total,
        )
    finally:
        prov_obj.close()


def _iter_and_close_spool(
    spool: tempfile.SpooledTemporaryFile[bytes],
    *,
    chunk_size: int = PROXY_DOWNLOAD_CHUNK_BYTES,
) -> Iterator[bytes]:
    try:
        spool.seek(0)
        while True:
            chunk = spool.read(chunk_size)
            if not chunk:
                break
            yield chunk
    finally:
        spool.close()


def build_bounded_download_response(
    result: BoundedDownloadResult,
    *,
    inline: bool = False,
    media_type: str | None = None,
    cache_control: str = "private",
) -> StreamingResponse:
    """将 SpooledTemporaryFile 封装为带安全响应头的分块 StreamingResponse。"""
    try:
        effective_media_type = media_type or result.mime_type or "application/octet-stream"
        effective_inline = bool(
            inline
            and not is_unsafe_inline_download(
                result.filename,
                effective_media_type,
                result.mime_type,
            )
        )
        headers = {
            "Content-Disposition": build_content_disposition(
                result.filename,
                inline=effective_inline,
            ),
            "Content-Length": str(result.size_bytes),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": cache_control,
        }
        return StreamingResponse(
            _iter_and_close_spool(result.spool),
            media_type=effective_media_type,
            headers=headers,
        )
    except Exception:
        result.spool.close()
        raise


def extract_drive_headers(request: Request) -> tuple[str | None, str, str]:
    """Extract ``(access_token, folder_id, folder_name)`` from Drive HTTP headers."""
    token = (
        request.headers.get("x-doctor-drive-token")
        or request.headers.get("x-google-drive-token")
        or ""
    ).strip() or None
    folder_id = (
        request.headers.get("x-doctor-drive-folder-id")
        or request.headers.get("x-google-drive-folder-id")
        or ""
    ).strip()
    raw_name = (
        request.headers.get("x-doctor-drive-folder-name")
        or request.headers.get("x-google-drive-folder-name")
        or ""
    ).strip()
    folder_name = unquote(raw_name) if raw_name else ""
    return token, folder_id, folder_name


def resolve_drive_context(
    request: Request,
    *,
    body_folder_id: str | None = None,
    body_folder_name: str | None = None,
    query_folder_id: str | None = None,
    query_folder_name: str | None = None,
) -> tuple[str | None, str, str]:
    """Resolve Drive token/folder_id/folder_name with priority: body > query > headers."""
    hdr_token, hdr_folder_id, hdr_folder_name = extract_drive_headers(request)
    folder_id = (
        (body_folder_id or "").strip()
        or (query_folder_id or "").strip()
        or hdr_folder_id
    )
    folder_name = (
        (body_folder_name or "").strip()
        or (query_folder_name or "").strip()
        or hdr_folder_name
    )
    return hdr_token, folder_id, folder_name


def require_drive_token(request_or_token: Request | str | None) -> str:
    """Return Google Drive OAuth token from a Request or raw string, or raise HTTP 401."""
    if isinstance(request_or_token, Request):
        token, _, _ = extract_drive_headers(request_or_token)
    else:
        token = (request_or_token or "").strip() or None
    if not token:
        raise HTTPException(
            status_code=401,
            detail={
                "code": ERR_DRIVE_AUTH_REQUIRED,
                "message": (
                    "Google Drive OAuth token required. Please sign in with Google and "
                    "authorize Drive access "
                    "(请先使用 Google 账号登录并授权 Google Drive 访问)."
                ),
            },
            headers={AUTH_ERROR_HEADER: ERR_DRIVE_AUTH_REQUIRED},
        )
    return token


def require_drive_folder(folder_id: str) -> str:
    """Return stripped Google Drive folder ID or raise HTTP 400 when not configured."""
    cleaned = (folder_id or "").strip()
    if not cleaned:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "drive_folder_not_configured",
                "message": "请先配置 Google Drive 同步目录后再上传或同步。",
            },
        )
    return cleaned


def map_drive_http_error(exc: DriveSyncError) -> HTTPException:
    """Translate ``DriveSyncError`` into an appropriate FastAPI ``HTTPException``."""
    from doc_tor.storage.drive_providers import DriveAuthError, LocalMirrorDisabledError

    if isinstance(exc, LocalMirrorDisabledError):
        return HTTPException(
            status_code=403,
            detail={"code": "local_mirror_disabled", "message": str(exc)},
        )

    msg = str(exc)
    low = msg.lower()
    if "HTTP 403" in msg:
        return HTTPException(status_code=403, detail=msg)
    if "HTTP 404" in msg:
        return HTTPException(status_code=404, detail=msg)
    if (
        isinstance(exc, DriveAuthError)
        or "HTTP 401" in msg
        or "Missing Google Drive OAuth" in msg
        or "credentials are not configured" in low
    ):
        return HTTPException(
            status_code=401,
            detail={"code": ERR_DRIVE_AUTH_REQUIRED, "message": msg},
            headers={AUTH_ERROR_HEADER: ERR_DRIVE_AUTH_REQUIRED},
        )
    return HTTPException(status_code=502, detail=msg)


def normalize_content_hash(raw_hash: str | None, *, with_prefix: bool = False) -> str:
    """Normalize a content hash; optionally format with a ``sha256:`` prefix."""
    stripped = _strip_hash_prefix(raw_hash)
    if not stripped:
        return ""
    return f"sha256:{stripped}" if with_prefix else stripped


def reject_linkml_artifact_if_needed(
    filename: str,
    data: bytes,
    *,
    rel_subdir: str = "",
) -> None:
    """Raise HTTP 400 if an uploaded file is detected as a processed LinkML YAML artifact."""
    kind = classify_yaml_artifact(
        filename,
        data,
        parent_dir_name=rel_subdir or None,
        rel_path=f"{rel_subdir.strip('/')}/{filename}" if rel_subdir.strip("/") else filename,
    )
    if is_linkml_artifact_kind(kind):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "linkml_artifact_not_ingestible",
                "message": LINKML_ARTIFACT_REJECT_MESSAGE,
                "artifact_kind": kind,
            },
        )
