"""Pluggable Google Drive folder providers for document discovery, export, download, and upload.

Supports three interchangeable folder backends sharing a unified ``DriveFolderProvider`` contract:
1. ``GoogleDriveRestProvider`` (``drive_api``): Google Drive REST API v3 over ``httpx`` with
   OAuth access token, refresh token exchange, Service Account RS256 JWT, or public ``api_key``
   authentication, Shared Drives support, ``nextPageToken`` pagination, BFS subfolder traversal,
   native Google Docs/Sheets/Slides export, and ``multipart/related`` file upload.
2. ``LocalMirrorDriveProvider`` (``local_mirror``): Local directory mirror (Google Drive for
   Desktop, ``rclone`` mount, or watched local sync inbox) with SHA-256 checksums.
3. ``GDriveCliFolderProvider`` (``gdrive_cli``): Adapter around an authenticated ``gdrive`` CLI
   via an injectable ``CommandRunner``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import shutil
import tempfile
import time
import uuid
from abc import ABC, abstractmethod
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from doc_tor.config import is_cloud_run_env
from doc_tor.ingestion.converter import EXTENSION_TO_FORMAT
from doc_tor.models.drive import DriveRemoteFile, parse_drive_folder_ref
from doc_tor.storage.gdrive import (
    _CREATED_ID_RE,
    FOLDER_MIME,
    IGNORED_DIRS,
    IGNORED_NAMES,
    IGNORED_SUFFIXES,
    CommandRunner,
    DriveSyncError,
    _default_runner,
)

DEFAULT_DRIVE_API_BASE_URL = "https://www.googleapis.com/drive/v3"
DEFAULT_DRIVE_UPLOAD_BASE_URL = "https://www.googleapis.com/upload/drive/v3"
DEFAULT_GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_OAUTH_SCOPE = "https://www.googleapis.com/auth/drive"


class DriveAuthError(DriveSyncError):
    """Raised when Google Drive rejects credentials with HTTP 401 or 403."""


class LocalMirrorDisabledError(DriveSyncError):
    """当前环境禁用 local_mirror 本地目录提供器时抛出的异常。"""


def is_local_mirror_allowed(settings: Any = None) -> bool:
    """判定当前配置是否允许使用 local_mirror 本地目录提供器。"""
    if settings is not None:
        if isinstance(settings, dict):
            eff = settings.get("effective_allow_local_mirror")
            if eff is not None:
                return bool(eff)
            explicit = settings.get("allow_local_mirror")
            if explicit is not None:
                return bool(explicit)
        else:
            eff = getattr(settings, "effective_allow_local_mirror", None)
            if eff is not None:
                return bool(eff)
            explicit = getattr(settings, "allow_local_mirror", None)
            if explicit is not None:
                return bool(explicit)
    return not is_cloud_run_env()


def is_local_mirror_target(provider: str | None, folder_ref: str | None = None) -> bool:
    """判定指定的提供器或目录引用是否会落入 local_mirror 本地目录访问。"""
    prov = (provider or "auto").strip().lower()
    if prov == "local_mirror":
        return True
    ref = (folder_ref or "").strip()
    if prov in {"", "auto"} and ref:
        parsed = parse_drive_folder_ref(ref)
        return parsed.get("kind") == "local_path" or _safe_local_path_exists(ref)
    return False


def assert_local_mirror_allowed(
    settings: Any = None,
    *,
    provider: str | None = "local_mirror",
    folder_ref: str | None = None,
) -> None:
    """在禁用 local_mirror 的环境中拦截一切本地目录提供器访问或配置。"""
    if not is_local_mirror_allowed(settings) and is_local_mirror_target(provider, folder_ref):
        raise LocalMirrorDisabledError(
            "The local_mirror Drive provider is disabled in this environment "
            "(DOC_TOR_ALLOW_LOCAL_MIRROR=false)."
        )

SUPPORTED_DRIVE_EXTENSIONS: frozenset[str] = frozenset(
    {
        *EXTENSION_TO_FORMAT.keys(),
        ".csv",
        ".json",
        ".yaml",
        ".yml",
        ".py",
        ".pdf",
        ".md",
        ".markdown",
        ".txt",
        ".html",
        ".htm",
        ".docx",
    }
)

GOOGLE_WORKSPACE_EXPORTS: dict[str, dict[str, str]] = {
    "application/vnd.google-apps.document": {
        "export_mime_type": "text/markdown",
        "fallback_mime_type": "text/plain",
        "export_extension": ".md",
        "detected_format": "markdown",
    },
    "application/vnd.google-apps.spreadsheet": {
        "export_mime_type": "text/csv",
        "fallback_mime_type": "text/csv",
        "export_extension": ".csv",
        "detected_format": "csv",
    },
    "application/vnd.google-apps.presentation": {
        "export_mime_type": "text/plain",
        "fallback_mime_type": "text/plain",
        "export_extension": ".txt",
        "detected_format": "text",
    },
}

JUNK_FILE_NAMES: frozenset[str] = frozenset(
    {
        *IGNORED_NAMES,
        "desktop.ini",
        "Icon\r",
    }
)

JUNK_FILE_SUFFIXES: frozenset[str] = frozenset(
    {
        *IGNORED_SUFFIXES,
        ".tmp",
        ".temp",
        ".crdownload",
        ".part",
        ".partial",
        ".swp",
        ".swo",
        ".lock",
        ".lck",
        ".bak",
    }
)


def _drive_folder_url(folder_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}"


def _drive_file_url(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{file_id}/view"


def _normalize_allowed_extensions(allowed_extensions: list[str] | None) -> frozenset[str] | None:
    if not allowed_extensions:
        return None
    normalized: set[str] = set()
    for raw in allowed_extensions:
        cleaned = raw.strip().lower()
        if not cleaned:
            continue
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        normalized.add(cleaned)
    return frozenset(normalized) if normalized else None


def is_ignored_drive_entry(
    name: str,
    *,
    is_dir: bool = False,
    size_bytes: int | None = None,
    is_google_workspace_doc: bool = False,
) -> bool:
    """Return True if a Drive/local file or directory is temporary, hidden, or junk."""
    cleaned = name.strip()
    if not cleaned:
        return True

    if is_dir:
        return (
            cleaned.startswith(".")
            or cleaned in IGNORED_DIRS
            or cleaned.endswith(".egg-info")
        )

    # Lazy import avoids circular initialization via doc_tor.drive.__init__ -> service.py.
    from doc_tor.drive.protocol import is_handoff_control_file

    # Keep LinkML/ subdirectories and LinkML YAML artifacts visible to list_files() so
    # DriveSyncService.scan() can pair LinkML/<stem>.(yaml|yml) outputs and classify them.
    if is_handoff_control_file(cleaned):
        return True

    if cleaned in JUNK_FILE_NAMES:
        return True
    if cleaned.startswith(("~$", ".~", ".")):
        return True
    if cleaned.endswith("~"):
        return True

    suffix = Path(cleaned).suffix.lower()
    if suffix in JUNK_FILE_SUFFIXES:
        return True

    # Zero-byte lock/temp artifacts (never drop native Google Workspace docs whose Drive size is 0)
    return (
        not is_google_workspace_doc
        and size_bytes == 0
        and ("lock" in cleaned.lower() or cleaned.startswith("~"))
    )


def is_supported_drive_file(
    name: str,
    mime_type: str = "",
    *,
    allowed_extensions: list[str] | None = None,
) -> bool:
    """Return True if a file extension or Google Workspace MIME type can be ingested by doc-tor."""
    allowed = _normalize_allowed_extensions(allowed_extensions)
    ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(mime_type)
    if ws_spec is not None:
        if allowed is None:
            return True
        return ws_spec["export_extension"].lower() in allowed

    if mime_type.startswith("application/vnd.google-apps."):
        return False

    suffix = Path(name).suffix.lower()
    if not suffix:
        return False
    target_set = allowed if allowed is not None else SUPPORTED_DRIVE_EXTENSIONS
    return suffix in target_set


def resolve_effective_filename(item: DriveRemoteFile) -> str:
    """Return effective ingestion filename, appending export extension for Workspace docs."""
    ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(item.mime_type)
    is_ws = item.is_google_workspace_doc or (ws_spec is not None)
    if not is_ws:
        return item.name
    ext = item.export_extension or (ws_spec["export_extension"] if ws_spec else ".md")
    if ext and not item.name.lower().endswith(ext.lower()):
        return f"{item.name}{ext}"
    return item.name


def infer_drive_item_format(item: DriveRemoteFile) -> str:
    """Infer doc-tor document format label for a ``DriveRemoteFile``."""
    ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(item.mime_type)
    if item.is_google_workspace_doc or ws_spec is not None:
        if ws_spec is not None:
            return ws_spec["detected_format"]
        eff_ext = Path(resolve_effective_filename(item)).suffix.lower()
        fmt = EXTENSION_TO_FORMAT.get(eff_ext)
        return fmt.value if fmt is not None else "markdown"

    suffix = Path(item.name).suffix.lower()
    if suffix == ".py":
        return "python"
    if suffix in {".yaml", ".yml"}:
        return "yaml"
    fmt = EXTENSION_TO_FORMAT.get(suffix)
    return fmt.value if fmt is not None else "text"


def _sanitize_filename(filename: str) -> str:
    raw = (filename or "").strip().replace("\\", "/")
    base = Path(raw).name.strip()
    if not base or base in {".", ".."}:
        raise DriveSyncError(f"Invalid upload filename: '{filename}'")
    return base


def _guess_upload_mime_type(filename: str) -> str:
    """Resolve upload MIME type, forcing Markdown files to UTF-8 text/markdown."""
    low = (filename or "").strip().lower()
    if low.endswith((".md", ".markdown")):
        return "text/markdown; charset=utf-8"
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


def _sanitize_rel_subdir(rel_subdir: str) -> tuple[str, ...]:
    raw = (rel_subdir or "").strip().replace("\\", "/").strip("/")
    if not raw:
        return ()
    parts: list[str] = []
    for seg in raw.split("/"):
        cleaned = seg.strip()
        if not cleaned or cleaned == ".":
            continue
        if cleaned == "..":
            raise DriveSyncError(f"Unsafe relative subdirectory traversal: '{rel_subdir}'")
        parts.append(cleaned)
    return tuple(parts)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_int(value: Any) -> int:
    if value is None or value == "":
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_rs256(signing_input: bytes, private_key_pem: str) -> bytes:
    """Sign ``signing_input`` with a PEM-encoded RSA private key using RS256."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ImportError as exc:
        raise DriveSyncError(
            "Google Service Account RS256 JWT authentication requires the 'cryptography' "
            "package (服务账号认证需要安装 cryptography 包: uv pip install cryptography)."
        ) from exc

    private_key = serialization.load_pem_private_key(
        private_key_pem.encode("utf-8"),
        password=None,
    )
    if not isinstance(private_key, rsa.RSAPrivateKey):
        raise DriveSyncError("Service Account private_key must be an RSA private key.")
    return private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())


def _extract_http_error(resp: httpx.Response) -> str:
    detail = ""
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("status") or "")
            elif isinstance(err, str):
                desc = payload.get("error_description")
                detail = f"{err}: {desc}" if desc else err
    except ValueError:
        detail = ""
    if not detail:
        detail = resp.text.strip()[:300]
    return f"HTTP {resp.status_code}" + (f": {detail}" if detail else "")


def _is_docs_editor_export_error(resp: httpx.Response) -> bool:
    """Return True when Drive returns HTTP 403 asking to use Export for a Docs Editors file."""
    if resp.status_code != 403:
        return False
    low = (resp.text or "").lower()
    return any(
        marker in low
        for marker in (
            "only files with binary content",
            "use export with docs editors",
            "filenotdownloadable",
            "exportnotpermitted",
        )
    )


def _sort_remote_files(items: list[DriveRemoteFile]) -> list[DriveRemoteFile]:
    return sorted(
        items,
        key=lambda item: (item.rel_path.lower(), item.rel_path, item.remote_file_id),
    )


class DriveFolderProvider(ABC):
    """Abstract base contract for pluggable Google Drive folder providers."""

    provider_name: str = ""

    def check_connection(
        self,
        folder_ref: str,
        *,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Verify folder connectivity and return folder diagnostics."""
        try:
            return self._check_connection_impl(folder_ref)
        except DriveSyncError as exc:
            if raise_on_error:
                raise
            return {
                "ok": False,
                "provider": self.provider_name,
                "resolved_folder_id": "",
                "folder_name": "",
                "folder_url": "",
                "sample_file_count": 0,
                "message": str(exc),
            }

    @abstractmethod
    def _check_connection_impl(self, folder_ref: str) -> dict[str, Any]:
        """Provider-specific connection check raising ``DriveSyncError`` on failure."""

    @abstractmethod
    def list_files(
        self,
        folder_ref: str,
        *,
        include_subfolders: bool = True,
        allowed_extensions: list[str] | None = None,
    ) -> tuple[str, str, list[DriveRemoteFile]]:
        """List supported documents inside ``folder_ref``.

        Returns ``(resolved_folder_id, folder_url, sorted_remote_files)``.
        """

    @abstractmethod
    def download_file(
        self,
        item: DriveRemoteFile,
        *,
        folder_ref: str = "",
    ) -> tuple[bytes, str]:
        """Download or export ``item`` into ``(content_bytes, effective_filename)``."""

    @abstractmethod
    def upload_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        rel_subdir: str = "",
        overwrite_existing: bool = True,
    ) -> DriveRemoteFile:
        """Upload or write ``data`` into ``folder_ref`` (optionally under ``rel_subdir``)."""

    def find_root_file(self, folder_ref: str, filename: str) -> dict[str, Any] | None:
        """Locate a file by exact name in the flat root of ``folder_ref``."""
        raise NotImplementedError(
            f"Provider '{self.provider_name}' does not support find_root_file()."
        )

    def read_root_file(self, folder_ref: str, filename: str) -> tuple[bytes, dict[str, Any]] | None:
        """Read raw bytes and metadata for a file in the flat root of ``folder_ref``."""
        raise NotImplementedError(
            f"Provider '{self.provider_name}' does not support read_root_file()."
        )

    def upsert_root_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        file_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a file in-place in the flat root of ``folder_ref``."""
        raise NotImplementedError(
            f"Provider '{self.provider_name}' does not support upsert_root_file()."
        )


class GoogleDriveRestProvider(DriveFolderProvider):
    """Google Drive REST API v3 provider supporting OAuth, Service Account, and API key auth."""

    provider_name = "drive_api"

    def __init__(
        self,
        *,
        access_token: str | None = None,
        refresh_token: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        service_account_file: str | Path | None = None,
        api_key: str | None = None,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
        page_size: int = 100,
        max_depth: int = 12,
        api_base_url: str = DEFAULT_DRIVE_API_BASE_URL,
        upload_base_url: str = DEFAULT_DRIVE_UPLOAD_BASE_URL,
        token_url: str = DEFAULT_GOOGLE_OAUTH_TOKEN_URL,
    ) -> None:
        self.access_token = (access_token or "").strip() or None
        self.refresh_token = (refresh_token or "").strip() or None
        self.client_id = (client_id or "").strip() or None
        self.client_secret = (client_secret or "").strip() or None
        self.api_key = (api_key or "").strip() or None

        sa_path: Path | None = None
        if service_account_file:
            sa_path = Path(service_account_file).expanduser()
        elif (
            not self.access_token
            and not self.refresh_token
            and not self.api_key
            and os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        ):
            sa_path = Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"]).expanduser()
        self.service_account_file = sa_path

        self.page_size = max(1, min(1000, page_size))
        self.max_depth = max(0, max_depth)
        self.api_base_url = api_base_url.rstrip("/")
        self.upload_base_url = upload_base_url.rstrip("/")
        self.token_url = token_url

        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.Client(
                transport=transport,
                timeout=timeout,
                follow_redirects=True,
            )
            self._owns_client = True

        self._cached_access_token: str | None = None
        self._token_expires_at: float = 0.0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> GoogleDriveRestProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _mint_refresh_token(self) -> tuple[str, int]:
        if not self.client_id or not self.client_secret:
            raise DriveSyncError(
                "OAuth2 refresh_token requires DOC_TOR_DRIVE_CLIENT_ID and "
                "DOC_TOR_DRIVE_CLIENT_SECRET "
                "(使用 refresh_token 时需同时配置 client_id 与 client_secret)."
            )
        try:
            resp = self._client.post(
                self.token_url,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": self.refresh_token or "",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                },
            )
        except httpx.HTTPError as exc:
            raise DriveSyncError(f"Google OAuth2 token refresh failed: {exc}") from exc

        if resp.status_code != 200:
            raise DriveSyncError(
                f"Google OAuth2 token refresh failed ({_extract_http_error(resp)})"
            )
        payload = resp.json()
        token = str(payload.get("access_token") or "").strip()
        if not token:
            raise DriveSyncError("Google OAuth2 token endpoint did not return an access_token.")
        expires_in = _safe_int(payload.get("expires_in")) or 3600
        return token, expires_in

    def _mint_service_account_token(self) -> tuple[str, int]:
        assert self.service_account_file is not None
        if not self.service_account_file.is_file():
            raise DriveSyncError(
                f"Google Service Account key file not found: {self.service_account_file}"
            )
        try:
            sa_data = json.loads(self.service_account_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DriveSyncError(
                f"Failed to parse Service Account JSON file '{self.service_account_file}': {exc}"
            ) from exc

        client_email = str(sa_data.get("client_email") or "").strip()
        private_key = str(sa_data.get("private_key") or "").strip()
        token_uri = str(sa_data.get("token_uri") or self.token_url).strip()
        private_key_id = str(sa_data.get("private_key_id") or "").strip()
        if not client_email or not private_key:
            raise DriveSyncError(
                "Service Account JSON is missing 'client_email' or 'private_key'."
            )

        now = int(time.time())
        header: dict[str, str] = {"alg": "RS256", "typ": "JWT"}
        if private_key_id:
            header["kid"] = private_key_id
        claims = {
            "iss": client_email,
            "scope": DRIVE_OAUTH_SCOPE,
            "aud": token_uri,
            "iat": now,
            "exp": now + 3600,
        }
        unsigned = (
            f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
            f"{_b64url_encode(json.dumps(claims, separators=(',', ':')).encode('utf-8'))}"
        )
        signature = _sign_rs256(unsigned.encode("ascii"), private_key)
        assertion = f"{unsigned}.{_b64url_encode(signature)}"

        try:
            resp = self._client.post(
                token_uri,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
        except httpx.HTTPError as exc:
            raise DriveSyncError(f"Service Account JWT exchange failed: {exc}") from exc

        if resp.status_code != 200:
            raise DriveSyncError(
                f"Service Account JWT exchange failed ({_extract_http_error(resp)})"
            )
        payload = resp.json()
        token = str(payload.get("access_token") or "").strip()
        if not token:
            raise DriveSyncError("Service Account token endpoint did not return an access_token.")
        expires_in = _safe_int(payload.get("expires_in")) or 3600
        return token, expires_in

    def _get_auth(
        self,
        *,
        require_write: bool = False,
    ) -> tuple[dict[str, str], dict[str, str], bool]:
        """Return ``(headers, query_params, uses_refreshable_token)``."""
        if self.access_token:
            return {"Authorization": f"Bearer {self.access_token}"}, {}, False

        if self.refresh_token:
            now = time.monotonic()
            if not self._cached_access_token or now >= self._token_expires_at:
                token, expires_in = self._mint_refresh_token()
                self._cached_access_token = token
                self._token_expires_at = now + max(30, expires_in - 60)
            return {"Authorization": f"Bearer {self._cached_access_token}"}, {}, True

        if self.service_account_file is not None:
            now = time.monotonic()
            if not self._cached_access_token or now >= self._token_expires_at:
                token, expires_in = self._mint_service_account_token()
                self._cached_access_token = token
                self._token_expires_at = now + max(30, expires_in - 60)
            return {"Authorization": f"Bearer {self._cached_access_token}"}, {}, True

        if "authorization" in self._client.headers:
            return {}, {}, False

        if self.api_key:
            if require_write:
                raise DriveSyncError(
                    "Uploading files to Google Drive requires OAuth access_token, refresh_token, "
                    "or service_account_file (API Key 仅支持只读访问公开/链接共享文件夹，"
                    "上传文件需配置 OAuth 或服务账号凭据)."
                )
            return {}, {"key": self.api_key}, False

        if "key" in self._client.params:
            if require_write:
                raise DriveSyncError(
                    "Uploading files to Google Drive requires OAuth/Service Account "
                    "write credentials."
                )
            return {}, {}, False

        raise DriveSyncError(
            "Google Drive API credentials are not configured (未配置 Google Drive 访问凭据). "
            "Configure DOC_TOR_DRIVE_API_KEY "
            "(for 'Anyone with the link' shared folders / 链接共享文件夹), "
            "DOC_TOR_DRIVE_ACCESS_TOKEN, DOC_TOR_DRIVE_REFRESH_TOKEN (+ CLIENT_ID/SECRET), "
            "DOC_TOR_DRIVE_SERVICE_ACCOUNT_FILE, or use a local synced directory (本地同步目录)."
        )

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        content: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
        require_write: bool = False,
    ) -> httpx.Response:
        auth_headers, auth_params, refreshable = self._get_auth(require_write=require_write)
        merged_headers = {**auth_headers, **(extra_headers or {})}
        merged_params = {**(params or {}), **auth_params}

        try:
            resp = self._client.request(
                method,
                url,
                params=merged_params,
                headers=merged_headers,
                json=json_body,
                content=content,
            )
        except httpx.HTTPError as exc:
            raise DriveSyncError(
                f"Google Drive API request failed ({method} {url}): {exc}"
            ) from exc

        if resp.status_code == 401 and refreshable:
            self._cached_access_token = None
            self._token_expires_at = 0.0
            auth_headers, auth_params, _ = self._get_auth(require_write=require_write)
            merged_headers = {**auth_headers, **(extra_headers or {})}
            merged_params = {**(params or {}), **auth_params}
            try:
                resp = self._client.request(
                    method,
                    url,
                    params=merged_params,
                    headers=merged_headers,
                    json=json_body,
                    content=content,
                )
            except httpx.HTTPError as exc:
                raise DriveSyncError(
                    f"Google Drive API retry failed ({method} {url}): {exc}"
                ) from exc

        return resp

    def _resolve_folder(
        self,
        folder_ref: str,
        *,
        fetch_metadata: bool = False,
    ) -> tuple[str, str, str]:
        parsed = parse_drive_folder_ref(folder_ref)
        value = parsed["value"]
        if not value:
            raise DriveSyncError("Google Drive folder_ref must not be empty (文件夹地址不能为空).")
        if parsed["kind"] == "local_path":
            raise DriveSyncError(
                f"Local filesystem path '{folder_ref}' cannot be watched via "
                "GoogleDriveRestProvider; use LocalMirrorDriveProvider ('local_mirror')."
            )

        if parsed["kind"] == "drive_id":
            # Ensure credentials exist even before making requests
            self._get_auth(require_write=False)
            folder_id = value
            folder_url = parsed["folder_url"] or _drive_folder_url(folder_id)
            if not fetch_metadata:
                return folder_id, folder_id, folder_url

            resp = self._request(
                "GET",
                f"{self.api_base_url}/files/{folder_id}",
                params={
                    "fields": "id,name,mimeType,webViewLink,trashed",
                    "supportsAllDrives": "true",
                },
            )
            if resp.status_code != 200:
                raise DriveSyncError(
                    f"Cannot access Google Drive folder '{folder_id}' ({_extract_http_error(resp)})"
                )
            meta = resp.json()
            mime = str(meta.get("mimeType") or "")
            if mime and mime != FOLDER_MIME:
                raise DriveSyncError(
                    f"Google Drive ID '{folder_id}' is not a folder (mimeType={mime})."
                )
            if meta.get("trashed") is True:
                raise DriveSyncError(f"Google Drive folder '{folder_id}' is in Trash.")
            resolved_id = str(meta.get("id") or folder_id)
            folder_name = str(meta.get("name") or resolved_id)
            web_url = str(meta.get("webViewLink") or _drive_folder_url(resolved_id))
            return resolved_id, folder_name, web_url

        escaped = value.replace("\\", "\\\\").replace("'", "\\'")
        resp = self._request(
            "GET",
            f"{self.api_base_url}/files",
            params={
                "q": f"name = '{escaped}' and mimeType = '{FOLDER_MIME}' and trashed = false",
                "fields": "files(id,name,mimeType,webViewLink)",
                "pageSize": "10",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        )
        if resp.status_code != 200:
            raise DriveSyncError(
                f"Failed to search Google Drive folder '{value}' ({_extract_http_error(resp)})"
            )
        files = resp.json().get("files") or []
        if not files:
            raise DriveSyncError(
                f"Google Drive folder named '{value}' not found or not shared "
                "with current credentials."
            )
        first = files[0]
        resolved_id = str(first["id"])
        folder_name = str(first.get("name") or value)
        web_url = str(first.get("webViewLink") or _drive_folder_url(resolved_id))
        return resolved_id, folder_name, web_url

    def _list_folder_children(self, folder_id: str) -> list[dict[str, Any]]:
        children: list[dict[str, Any]] = []
        page_token = ""
        seen_tokens: set[str] = set()

        while True:
            params: dict[str, str] = {
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": (
                    "nextPageToken,"
                    "files(id,name,mimeType,size,md5Checksum,"
                    "sha256Checksum,modifiedTime,headRevisionId,version,webViewLink)"
                ),
                "pageSize": str(self.page_size),
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token

            resp = self._request("GET", f"{self.api_base_url}/files", params=params)
            if resp.status_code != 200:
                raise DriveSyncError(
                    f"Failed to list Google Drive folder '{folder_id}' "
                    f"({_extract_http_error(resp)})"
                )
            payload = resp.json()
            batch = payload.get("files") or []
            if isinstance(batch, list):
                children.extend(item for item in batch if isinstance(item, dict))

            next_token = str(payload.get("nextPageToken") or "").strip()
            if not next_token or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            page_token = next_token

        return children

    def _raw_item_to_remote_file(
        self,
        raw: dict[str, Any],
        rel_parts: tuple[str, ...],
        *,
        allowed_extensions: list[str] | None = None,
    ) -> DriveRemoteFile | None:
        item_id = str(raw.get("id") or "").strip()
        name = str(raw.get("name") or "").strip()
        mime_type = str(raw.get("mimeType") or "").strip()
        if not item_id or not name:
            return None

        ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(mime_type)
        is_ws = ws_spec is not None
        size_bytes = _safe_int(raw.get("size"))

        if is_ignored_drive_entry(
            name,
            is_dir=False,
            size_bytes=size_bytes,
            is_google_workspace_doc=is_ws,
        ):
            return None
        if not is_supported_drive_file(name, mime_type, allowed_extensions=allowed_extensions):
            return None

        modified_at = str(raw.get("modifiedTime") or "")
        version = str(raw.get("version") or "")
        head_revision_id = str(raw.get("headRevisionId") or "")
        md5_checksum = str(raw.get("md5Checksum") or "").strip()
        sha256_checksum = str(raw.get("sha256Checksum") or "").strip()
        if md5_checksum:
            checksum = md5_checksum
        elif sha256_checksum:
            checksum = sha256_checksum
        elif modified_at:
            checksum = f"mtime:{modified_at}:{size_bytes}"
        elif version:
            checksum = f"version:{version}:{size_bytes}"
        else:
            checksum = f"mtime::{size_bytes}"

        rel_path = "/".join((*rel_parts, name))
        web_view_link = str(raw.get("webViewLink") or _drive_file_url(item_id))

        return DriveRemoteFile(
            remote_file_id=item_id,
            name=name,
            rel_path=rel_path,
            mime_type=mime_type,
            size_bytes=size_bytes,
            checksum=checksum,
            modified_at=modified_at,
            version=version,
            head_revision_id=head_revision_id,
            web_view_link=web_view_link,
            is_google_workspace_doc=is_ws,
            export_mime_type=ws_spec["export_mime_type"] if ws_spec else "",
            export_extension=ws_spec["export_extension"] if ws_spec else "",
            subfolder_tags=list(rel_parts),
        )

    def _check_connection_impl(self, folder_ref: str) -> dict[str, Any]:
        folder_id, folder_name, folder_url = self._resolve_folder(
            folder_ref,
            fetch_metadata=True,
        )
        resp = self._request(
            "GET",
            f"{self.api_base_url}/files",
            params={
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": "files(id,name,mimeType,size)",
                "pageSize": "100",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        )
        if resp.status_code != 200:
            raise DriveSyncError(
                f"Failed to sample files in Google Drive folder '{folder_id}' "
                f"({_extract_http_error(resp)})"
            )
        raw_items = resp.json().get("files") or []
        sample_count = 0
        subfolders: list[str] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "")
            mime = str(raw.get("mimeType") or "")
            if mime == FOLDER_MIME:
                if not is_ignored_drive_entry(name, is_dir=True) and raw.get("id"):
                    subfolders.append(str(raw["id"]))
                continue
            if self._raw_item_to_remote_file(raw, ()) is not None:
                sample_count += 1

        if sample_count == 0 and subfolders:
            for sub_id in subfolders[:3]:
                sub_resp = self._request(
                    "GET",
                    f"{self.api_base_url}/files",
                    params={
                        "q": f"'{sub_id}' in parents and trashed = false",
                        "fields": "files(id,name,mimeType,size)",
                        "pageSize": "50",
                        "supportsAllDrives": "true",
                        "includeItemsFromAllDrives": "true",
                    },
                )
                if sub_resp.status_code == 200:
                    for raw in sub_resp.json().get("files") or []:
                        if (
                            isinstance(raw, dict)
                            and self._raw_item_to_remote_file(raw, ()) is not None
                        ):
                            sample_count += 1

        return {
            "ok": True,
            "provider": self.provider_name,
            "resolved_folder_id": folder_id,
            "folder_name": folder_name,
            "folder_url": folder_url,
            "sample_file_count": sample_count,
            "message": (
                f"Connected to Google Drive folder '{folder_name}' "
                f"({sample_count} sample supported files)."
            ),
        }

    def list_files(
        self,
        folder_ref: str,
        *,
        include_subfolders: bool = True,
        allowed_extensions: list[str] | None = None,
    ) -> tuple[str, str, list[DriveRemoteFile]]:
        root_id, _, folder_url = self._resolve_folder(folder_ref, fetch_metadata=False)
        queue: deque[tuple[str, tuple[str, ...], int]] = deque([(root_id, (), 0)])
        visited_folders: set[str] = {root_id}
        discovered: list[DriveRemoteFile] = []

        while queue:
            current_id, rel_parts, depth = queue.popleft()
            children = self._list_folder_children(current_id)
            for raw in children:
                item_id = str(raw.get("id") or "").strip()
                name = str(raw.get("name") or "").strip()
                mime_type = str(raw.get("mimeType") or "").strip()
                if not item_id or not name:
                    continue

                if mime_type == FOLDER_MIME:
                    if is_ignored_drive_entry(name, is_dir=True):
                        continue
                    if (
                        include_subfolders
                        and depth < self.max_depth
                        and item_id not in visited_folders
                    ):
                        visited_folders.add(item_id)
                        queue.append((item_id, (*rel_parts, name), depth + 1))
                    continue

                remote_file = self._raw_item_to_remote_file(
                    raw,
                    rel_parts,
                    allowed_extensions=allowed_extensions,
                )
                if remote_file is not None:
                    discovered.append(remote_file)

        return root_id, folder_url, _sort_remote_files(discovered)

    def download_file(
        self,
        item: DriveRemoteFile,
        *,
        folder_ref: str = "",
    ) -> tuple[bytes, str]:
        del folder_ref
        ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(item.mime_type)
        is_ws = item.is_google_workspace_doc or (ws_spec is not None)
        effective_filename = resolve_effective_filename(item)

        if is_ws:
            primary_mime = item.export_mime_type or (
                ws_spec["export_mime_type"] if ws_spec else "text/plain"
            )
            fallback_mime = ws_spec["fallback_mime_type"] if ws_spec else "text/plain"
            export_url = f"{self.api_base_url}/files/{item.remote_file_id}/export"
            resp = self._request(
                "GET",
                export_url,
                params={"mimeType": primary_mime},
            )
            if resp.status_code in {400, 403, 415} and fallback_mime != primary_mime:
                resp = self._request(
                    "GET",
                    export_url,
                    params={"mimeType": fallback_mime},
                )
            if resp.status_code != 200:
                err_cls = DriveAuthError if resp.status_code in {401, 403} else DriveSyncError
                raise err_cls(
                    f"Failed to export Google Workspace document '{item.name}' "
                    f"({item.remote_file_id}): {_extract_http_error(resp)}"
                )
            return resp.content, effective_filename

        resp = self._request(
            "GET",
            f"{self.api_base_url}/files/{item.remote_file_id}",
            params={"alt": "media", "supportsAllDrives": "true"},
        )
        if _is_docs_editor_export_error(resp):
            export_resp = self._request(
                "GET",
                f"{self.api_base_url}/files/{item.remote_file_id}/export",
                params={"mimeType": "text/plain"},
            )
            if export_resp.status_code == 200:
                return export_resp.content, effective_filename
            err_cls = (
                DriveAuthError
                if export_resp.status_code == 401
                or (
                    export_resp.status_code == 403
                    and not _is_docs_editor_export_error(export_resp)
                )
                else DriveSyncError
            )
            raise err_cls(
                f"Failed to export Google Drive file '{item.name}' "
                f"({item.remote_file_id}): {_extract_http_error(export_resp)}"
            )
        if resp.status_code != 200:
            err_cls = DriveAuthError if resp.status_code in {401, 403} else DriveSyncError
            raise err_cls(
                f"Failed to download Google Drive file '{item.name}' "
                f"({item.remote_file_id}): {_extract_http_error(resp)}"
            )
        return resp.content, effective_filename

    def _ensure_remote_subfolder(self, parent_id: str, folder_name: str) -> str:
        escaped = folder_name.replace("\\", "\\\\").replace("'", "\\'")
        resp = self._request(
            "GET",
            f"{self.api_base_url}/files",
            params={
                "q": (
                    f"'{parent_id}' in parents and name = '{escaped}' "
                    f"and mimeType = '{FOLDER_MIME}' and trashed = false"
                ),
                "fields": "files(id,name)",
                "pageSize": "5",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
            require_write=True,
        )
        if resp.status_code == 200:
            existing = resp.json().get("files") or []
            if existing and existing[0].get("id"):
                return str(existing[0]["id"])

        create_resp = self._request(
            "POST",
            f"{self.api_base_url}/files",
            params={"supportsAllDrives": "true", "fields": "id,name"},
            json_body={
                "name": folder_name,
                "mimeType": FOLDER_MIME,
                "parents": [parent_id],
            },
            require_write=True,
        )
        if create_resp.status_code not in {200, 201}:
            raise DriveSyncError(
                f"Failed to create Drive subfolder '{folder_name}': "
                f"{_extract_http_error(create_resp)}"
            )
        created_id = str(create_resp.json().get("id") or "").strip()
        if not created_id:
            raise DriveSyncError(f"Google Drive mkdir for '{folder_name}' returned no folder ID.")
        return created_id

    def _upload_multipart_raw(
        self,
        parent_id: str,
        clean_name: str,
        data: bytes,
        *,
        content_mime: str,
    ) -> dict[str, Any]:
        boundary = f"doc-tor-drive-{uuid.uuid4().hex}"
        metadata_bytes = json.dumps(
            {"name": clean_name, "parents": [parent_id]},
            ensure_ascii=False,
        ).encode("utf-8")
        multipart_body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
            + metadata_bytes
            + f"\r\n--{boundary}\r\nContent-Type: {content_mime}\r\n\r\n".encode()
            + data
            + f"\r\n--{boundary}--\r\n".encode()
        )

        resp = self._request(
            "POST",
            f"{self.upload_base_url}/files",
            params={
                "uploadType": "multipart",
                "supportsAllDrives": "true",
                "fields": (
                    "id,name,mimeType,size,md5Checksum,"
                    "modifiedTime,headRevisionId,version,webViewLink"
                ),
            },
            content=multipart_body,
            extra_headers={"Content-Type": f"multipart/related; boundary={boundary}"},
            require_write=True,
        )
        if resp.status_code not in {200, 201}:
            raise DriveSyncError(
                f"Failed to upload '{clean_name}' to Google Drive ({_extract_http_error(resp)})"
            )

        meta = resp.json() if resp.content else {}
        if not str(meta.get("id") or "").strip():
            raise DriveSyncError(f"Google Drive upload for '{clean_name}' returned no file ID.")
        return meta

    def _find_file_in_parent(self, parent_id: str, clean_name: str) -> dict[str, Any] | None:
        escaped = clean_name.replace("\\", "\\\\").replace("'", "\\'")
        resp = self._request(
            "GET",
            f"{self.api_base_url}/files",
            params={
                "q": f"'{parent_id}' in parents and name = '{escaped}' and trashed = false",
                "fields": (
                    "files(id,name,mimeType,size,md5Checksum,"
                    "modifiedTime,headRevisionId,version,webViewLink)"
                ),
                "orderBy": "modifiedTime desc",
                "pageSize": "5",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        )
        if resp.status_code != 200:
            err_cls = DriveAuthError if resp.status_code in {401, 403} else DriveSyncError
            raise err_cls(
                f"Failed to search Google Drive file '{clean_name}' ({_extract_http_error(resp)})"
            )
        files = resp.json().get("files") or []
        for raw in files:
            if not isinstance(raw, dict):
                continue
            if str(raw.get("mimeType") or "") == FOLDER_MIME:
                continue
            fid = str(raw.get("id") or "").strip()
            if not fid:
                continue
            return {
                "file_id": fid,
                "id": fid,
                "name": str(raw.get("name") or clean_name),
                "size": raw.get("size"),
                "md5Checksum": str(raw.get("md5Checksum") or ""),
                "modified_time": str(raw.get("modifiedTime") or ""),
                "modifiedTime": str(raw.get("modifiedTime") or ""),
                "head_revision_id": str(raw.get("headRevisionId") or ""),
                "headRevisionId": str(raw.get("headRevisionId") or ""),
                "version": str(raw.get("version") or ""),
                "web_view_link": str(raw.get("webViewLink") or _drive_file_url(fid)),
                "webViewLink": str(raw.get("webViewLink") or _drive_file_url(fid)),
                "mime_type": str(raw.get("mimeType") or ""),
                "mimeType": str(raw.get("mimeType") or ""),
            }
        return None

    def _update_file_media_raw(
        self,
        file_id: str,
        clean_name: str,
        data: bytes,
        *,
        content_mime: str,
    ) -> dict[str, Any]:
        resp = self._request(
            "PATCH",
            f"{self.upload_base_url}/files/{file_id}",
            params={
                "uploadType": "media",
                "supportsAllDrives": "true",
                "fields": (
                    "id,name,mimeType,size,md5Checksum,"
                    "modifiedTime,headRevisionId,version,webViewLink"
                ),
            },
            content=data,
            extra_headers={"Content-Type": content_mime},
            require_write=True,
        )
        if resp.status_code not in {200, 201}:
            raise DriveSyncError(
                f"Failed to update Google Drive file '{clean_name}' ({file_id}): "
                f"{_extract_http_error(resp)}"
            )
        meta = resp.json() if resp.content else {}
        if not str(meta.get("id") or "").strip():
            meta["id"] = file_id
        return meta

    def upload_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        rel_subdir: str = "",
        overwrite_existing: bool = True,
    ) -> DriveRemoteFile:
        self._get_auth(require_write=True)
        clean_name = _sanitize_filename(filename)
        rel_parts = _sanitize_rel_subdir(rel_subdir)
        root_id, _, _ = self._resolve_folder(folder_ref, fetch_metadata=False)

        target_parent_id = root_id
        for seg in rel_parts:
            target_parent_id = self._ensure_remote_subfolder(target_parent_id, seg)

        content_mime = _guess_upload_mime_type(clean_name)
        meta: dict[str, Any] | None = None
        if overwrite_existing:
            existing = self._find_file_in_parent(target_parent_id, clean_name)
            if existing is not None:
                meta = self._update_file_media_raw(
                    str(existing["file_id"]),
                    clean_name,
                    data,
                    content_mime=content_mime,
                )
        if meta is None:
            meta = self._upload_multipart_raw(
                target_parent_id,
                clean_name,
                data,
                content_mime=content_mime,
            )
        file_id = str(meta.get("id") or "").strip()
        if not file_id:
            raise DriveSyncError(f"Google Drive upload for '{clean_name}' returned no file ID.")

        uploaded_name = str(meta.get("name") or clean_name)
        mime_type = str(meta.get("mimeType") or content_mime)
        size_bytes = _safe_int(meta.get("size")) if "size" in meta else len(data)
        checksum = str(meta.get("md5Checksum") or hashlib.md5(data).hexdigest())
        modified_at = str(meta.get("modifiedTime") or datetime.now(UTC).isoformat())
        version = str(meta.get("version") or "")
        head_revision_id = str(meta.get("headRevisionId") or "")
        web_view_link = str(meta.get("webViewLink") or _drive_file_url(file_id))

        return DriveRemoteFile(
            remote_file_id=file_id,
            name=uploaded_name,
            rel_path="/".join((*rel_parts, uploaded_name)),
            mime_type=mime_type,
            size_bytes=size_bytes,
            checksum=checksum,
            modified_at=modified_at,
            version=version,
            head_revision_id=head_revision_id,
            web_view_link=web_view_link,
            is_google_workspace_doc=False,
            export_mime_type="",
            export_extension="",
            subfolder_tags=list(rel_parts),
        )

    def upload_file_path(
        self,
        folder_ref: str,
        file_path: Path,
        *,
        remote_name: str | None = None,
        rel_subdir: str = "",
        overwrite_existing: bool = True,
    ) -> DriveRemoteFile:
        """Read a local staged file from ``file_path`` and upload it via Drive REST API v3."""
        local_path = Path(file_path)
        if not local_path.is_file():
            raise DriveSyncError(f"Staged local file does not exist: {local_path}")
        effective_name = (remote_name or "").strip() or local_path.name
        data = local_path.read_bytes()
        remote = self.upload_file(
            folder_ref,
            effective_name,
            data,
            rel_subdir=rel_subdir,
            overwrite_existing=overwrite_existing,
        )
        if not (remote.remote_file_id or "").strip():
            raise DriveSyncError(
                f"Google Drive upload for '{effective_name}' did not return a remote_file_id."
            )
        return remote

    def get_about(self) -> dict[str, Any]:
        """Return signed-in Google Drive user info and storage quota via Drive REST API v3."""
        self._get_auth(require_write=False)
        resp = self._request(
            "GET",
            f"{self.api_base_url}/about",
            params={
                "fields": (
                    "user(displayName,emailAddress,photoLink),"
                    "storageQuota(limit,usage,usageInDrive,usageInDriveTrash)"
                )
            },
        )
        if resp.status_code != 200:
            raise DriveSyncError(
                f"Failed to query Google Drive account quota ({_extract_http_error(resp)})"
            )
        payload = resp.json() if resp.content else {}
        user_info = payload.get("user") if isinstance(payload.get("user"), dict) else {}
        quota_raw = (
            payload.get("storageQuota") if isinstance(payload.get("storageQuota"), dict) else {}
        )
        limit_bytes = _safe_int(quota_raw.get("limit"))
        usage_bytes = _safe_int(quota_raw.get("usage"))
        usage_drive = _safe_int(quota_raw.get("usageInDrive"))
        usage_trash = _safe_int(quota_raw.get("usageInDriveTrash"))
        return {
            "user": {
                "display_name": str(user_info.get("displayName") or ""),
                "email": str(user_info.get("emailAddress") or ""),
                "photo_link": str(user_info.get("photoLink") or ""),
            },
            "quota": {
                "limit_bytes": limit_bytes,
                "usage_bytes": usage_bytes,
                "usage_in_drive_bytes": usage_drive,
                "usage_in_trash_bytes": usage_trash,
                "unlimited": limit_bytes == 0 and bool(quota_raw),
            },
        }

    def ensure_root_folder(
        self,
        folder_name: str,
        *,
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        """Find or create a user-named Google Drive folder via Drive REST API v3."""
        clean_name = (folder_name or "").strip()
        if not clean_name:
            raise ValueError(
                "Google Drive sync folder name is required "
                "(请指定要创建的 Google Drive 同步目录名称)."
            )
        if "/" in clean_name or "\\" in clean_name:
            raise DriveSyncError(
                f"Invalid Google Drive folder name '{folder_name}' "
                "(文件夹名称不能为空且不能包含斜杠)."
            )
        self._get_auth(require_write=True)
        escaped = clean_name.replace("\\", "\\\\").replace("'", "\\'")
        parent_clause = f"'{parent_id}' in parents and " if parent_id else "'root' in parents and "
        resp = self._request(
            "GET",
            f"{self.api_base_url}/files",
            params={
                "q": (
                    f"{parent_clause}name = '{escaped}' "
                    f"and mimeType = '{FOLDER_MIME}' and trashed = false"
                ),
                "fields": "files(id,name,webViewLink)",
                "pageSize": "5",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
            require_write=True,
        )
        if resp.status_code == 200:
            existing = resp.json().get("files") or []
            if existing and existing[0].get("id"):
                first = existing[0]
                fid = str(first["id"])
                return {
                    "folder_id": fid,
                    "folder_name": str(first.get("name") or clean_name),
                    "folder_url": str(first.get("webViewLink") or _drive_folder_url(fid)),
                    "created": False,
                }

        body: dict[str, Any] = {
            "name": clean_name,
            "mimeType": FOLDER_MIME,
        }
        if parent_id:
            body["parents"] = [parent_id]

        create_resp = self._request(
            "POST",
            f"{self.api_base_url}/files",
            params={"supportsAllDrives": "true", "fields": "id,name,webViewLink"},
            json_body=body,
            require_write=True,
        )
        if create_resp.status_code not in {200, 201}:
            raise DriveSyncError(
                f"Failed to create Google Drive storage folder '{clean_name}' "
                f"({_extract_http_error(create_resp)})"
            )
        created = create_resp.json() if create_resp.content else {}
        fid = str(created.get("id") or "").strip()
        if not fid:
            raise DriveSyncError(f"Google Drive folder creation for '{clean_name}' returned no ID.")
        return {
            "folder_id": fid,
            "folder_name": str(created.get("name") or clean_name),
            "folder_url": str(created.get("webViewLink") or _drive_folder_url(fid)),
            "created": True,
        }

    def download_by_id(self, file_id: str) -> tuple[bytes, str, str]:
        """Download or export a Google Drive file by ID, returning (bytes, filename, mime_type)."""
        clean_id = (file_id or "").strip()
        if not clean_id:
            raise DriveSyncError("Google Drive file_id must not be empty.")
        meta_resp = self._request(
            "GET",
            f"{self.api_base_url}/files/{clean_id}",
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
        name = str(meta.get("name") or f"{clean_id}.bin")
        mime_type = str(meta.get("mimeType") or "application/octet-stream")
        ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(mime_type)
        stub = DriveRemoteFile(
            remote_file_id=clean_id,
            name=name,
            rel_path=name,
            mime_type=mime_type,
            size_bytes=_safe_int(meta.get("size")),
            modified_at=str(meta.get("modifiedTime") or ""),
            web_view_link=str(meta.get("webViewLink") or _drive_file_url(clean_id)),
            is_google_workspace_doc=ws_spec is not None,
            export_mime_type=ws_spec["export_mime_type"] if ws_spec else "",
            export_extension=ws_spec["export_extension"] if ws_spec else "",
        )
        data, eff_name = self.download_file(stub)
        out_mime = (
            ws_spec["export_mime_type"]
            if ws_spec is not None
            else (mime_type or mimetypes.guess_type(eff_name)[0] or "application/octet-stream")
        )
        return data, eff_name, out_mime

    def rename_file(self, file_id: str, new_name: str) -> dict[str, Any]:
        """Rename a Google Drive file via Drive REST API v3 PATCH."""
        clean_id = (file_id or "").strip()
        clean_name = _sanitize_filename(new_name)
        if not clean_id:
            raise DriveSyncError("Google Drive file_id must not be empty.")
        resp = self._request(
            "PATCH",
            f"{self.api_base_url}/files/{clean_id}",
            params={"supportsAllDrives": "true", "fields": "id,name,webViewLink,modifiedTime"},
            json_body={"name": clean_name},
            require_write=True,
        )
        if resp.status_code != 200:
            raise DriveSyncError(
                f"Failed to rename Google Drive file '{clean_id}' ({_extract_http_error(resp)})"
            )
        meta = resp.json() if resp.content else {}
        return {
            "file_id": str(meta.get("id") or clean_id),
            "name": str(meta.get("name") or clean_name),
            "web_view_link": str(meta.get("webViewLink") or _drive_file_url(clean_id)),
            "modified_at": str(meta.get("modifiedTime") or ""),
        }

    def trash_file(self, file_id: str, *, permanent: bool = False) -> dict[str, Any]:
        """Move a Google Drive file to Trash (or permanently delete) via Drive REST API v3."""
        clean_id = (file_id or "").strip()
        if not clean_id:
            raise DriveSyncError("Google Drive file_id must not be empty.")
        if permanent:
            resp = self._request(
                "DELETE",
                f"{self.api_base_url}/files/{clean_id}",
                params={"supportsAllDrives": "true"},
                require_write=True,
            )
            if resp.status_code not in {200, 204}:
                raise DriveSyncError(
                    f"Failed to delete Google Drive file '{clean_id}' ({_extract_http_error(resp)})"
                )
            return {"file_id": clean_id, "trashed": True, "permanent": True}

        resp = self._request(
            "PATCH",
            f"{self.api_base_url}/files/{clean_id}",
            params={"supportsAllDrives": "true", "fields": "id,trashed"},
            json_body={"trashed": True},
            require_write=True,
        )
        if resp.status_code != 200:
            raise DriveSyncError(
                f"Failed to move Google Drive file '{clean_id}' to Trash "
                f"({_extract_http_error(resp)})"
            )
        return {"file_id": clean_id, "trashed": True, "permanent": False}

    def find_root_file(self, folder_ref: str, filename: str) -> dict[str, Any] | None:
        """Locate a non-folder file by exact name in the flat root of ``folder_ref``."""
        clean_name = _sanitize_filename(filename)
        root_id, _, _ = self._resolve_folder(folder_ref, fetch_metadata=False)
        found = self._find_file_in_parent(root_id, clean_name)
        if found is None:
            return None
        return {
            "file_id": found["file_id"],
            "name": found["name"],
            "modified_time": found["modified_time"],
            "head_revision_id": found["head_revision_id"],
            "version": found["version"],
            "web_view_link": found["web_view_link"],
            "mime_type": found["mime_type"],
        }

    def read_root_file(self, folder_ref: str, filename: str) -> tuple[bytes, dict[str, Any]] | None:
        """Download or export raw bytes and metadata for an exact filename in the Drive root."""
        meta = self.find_root_file(folder_ref, filename)
        if meta is None:
            return None
        fid = str(meta["file_id"])
        mime_type = str(meta.get("mime_type") or "").strip().lower()
        is_google_app_file = mime_type.startswith("application/vnd.google-apps.") and (
            mime_type != FOLDER_MIME.lower()
        )
        export_mime = "text/plain"
        if mime_type == "application/vnd.google-apps.spreadsheet" and not str(
            meta.get("name") or filename
        ).lower().endswith(".json"):
            export_mime = "text/csv"

        if is_google_app_file:
            resp = self._request(
                "GET",
                f"{self.api_base_url}/files/{fid}/export",
                params={"mimeType": export_mime},
            )
            if resp.status_code != 200:
                err_cls = (
                    DriveAuthError
                    if resp.status_code == 401
                    or (resp.status_code == 403 and not _is_docs_editor_export_error(resp))
                    else DriveSyncError
                )
                raise err_cls(
                    f"Failed to export Google Drive root file '{meta['name']}' ({fid}): "
                    f"{_extract_http_error(resp)}"
                )
            return resp.content, meta

        resp = self._request(
            "GET",
            f"{self.api_base_url}/files/{fid}",
            params={"alt": "media", "supportsAllDrives": "true"},
        )
        if _is_docs_editor_export_error(resp):
            export_resp = self._request(
                "GET",
                f"{self.api_base_url}/files/{fid}/export",
                params={"mimeType": export_mime},
            )
            if export_resp.status_code == 200:
                return export_resp.content, meta
            err_cls = (
                DriveAuthError
                if export_resp.status_code == 401
                or (
                    export_resp.status_code == 403
                    and not _is_docs_editor_export_error(export_resp)
                )
                else DriveSyncError
            )
            raise err_cls(
                f"Failed to export Google Drive root file '{meta['name']}' ({fid}): "
                f"{_extract_http_error(export_resp)}"
            )
        if resp.status_code != 200:
            err_cls = DriveAuthError if resp.status_code in {401, 403} else DriveSyncError
            raise err_cls(
                f"Failed to download Google Drive root file '{meta['name']}' ({fid}): "
                f"{_extract_http_error(resp)}"
            )
        return resp.content, meta

    def upsert_root_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        file_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or in-place update a file in the flat Drive root without creating duplicates."""
        self._get_auth(require_write=True)
        clean_name = _sanitize_filename(filename)
        effective_ct = (
            (content_type or "").strip()
            or mimetypes.guess_type(clean_name)[0]
            or "application/octet-stream"
        )

        target_id = (file_id or "").strip()
        if not target_id:
            existing = self.find_root_file(folder_ref, clean_name)
            if existing is not None:
                target_id = str(existing.get("file_id") or "").strip()

        if target_id:
            meta = self._update_file_media_raw(
                target_id,
                clean_name,
                data,
                content_mime=effective_ct,
            )
            fid = str(meta.get("id") or target_id).strip()
            return {
                "file_id": fid,
                "name": str(meta.get("name") or clean_name),
                "modified_time": str(meta.get("modifiedTime") or datetime.now(UTC).isoformat()),
                "head_revision_id": str(meta.get("headRevisionId") or ""),
                "version": str(meta.get("version") or ""),
                "web_view_link": str(meta.get("webViewLink") or _drive_file_url(fid)),
                "mime_type": str(meta.get("mimeType") or effective_ct),
            }

        root_id, _, _ = self._resolve_folder(folder_ref, fetch_metadata=False)
        meta = self._upload_multipart_raw(
            root_id,
            clean_name,
            data,
            content_mime=effective_ct,
        )
        fid = str(meta["id"]).strip()
        return {
            "file_id": fid,
            "name": str(meta.get("name") or clean_name),
            "modified_time": str(meta.get("modifiedTime") or datetime.now(UTC).isoformat()),
            "head_revision_id": str(meta.get("headRevisionId") or ""),
            "version": str(meta.get("version") or ""),
            "web_view_link": str(meta.get("webViewLink") or _drive_file_url(fid)),
            "mime_type": str(meta.get("mimeType") or effective_ct),
        }

    def find_subfolder(self, folder_ref: str, rel_subdir: str) -> str | None:
        """只读查找相对子目录（例如 `.doc-tor-system`），不存在时返回 None。"""
        rel_parts = _sanitize_rel_subdir(rel_subdir)
        current_id, _, _ = self._resolve_folder(folder_ref, fetch_metadata=False)
        for seg in rel_parts:
            escaped = seg.replace("\\", "\\\\").replace("'", "\\'")
            resp = self._request(
                "GET",
                f"{self.api_base_url}/files",
                params={
                    "q": (
                        f"'{current_id}' in parents and name = '{escaped}' "
                        f"and mimeType = '{FOLDER_MIME}' and trashed = false"
                    ),
                    "fields": "files(id,name)",
                    "pageSize": "5",
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                },
            )
            if resp.status_code != 200:
                err_cls = DriveAuthError if resp.status_code in {401, 403} else DriveSyncError
                raise err_cls(
                    f"Failed to locate Drive subfolder '{seg}' ({_extract_http_error(resp)})"
                )
            existing = resp.json().get("files") or []
            if not existing or not existing[0].get("id"):
                return None
            current_id = str(existing[0]["id"]).strip()
        return current_id

    def find_file_in_subdir(
        self,
        folder_ref: str,
        rel_subdir: str,
        filename: str,
    ) -> dict[str, Any] | None:
        """只读查找隐藏或普通子目录中指定文件名的元数据。"""
        clean_name = _sanitize_filename(filename)
        subdir_id = self.find_subfolder(folder_ref, rel_subdir)
        if not subdir_id:
            return None
        found = self._find_file_in_parent(subdir_id, clean_name)
        if found is None:
            return None
        return {
            "file_id": found["file_id"],
            "name": found["name"],
            "size": found.get("size"),
            "md5Checksum": found.get("md5Checksum", ""),
            "modified_time": found["modified_time"],
            "head_revision_id": found["head_revision_id"],
            "version": found["version"],
            "web_view_link": found["web_view_link"],
            "mime_type": found["mime_type"],
        }

    def _check_stream_size_cap(
        self,
        declared_size: int,
        max_bytes: int | None,
        *,
        label: str,
    ) -> None:
        if max_bytes is not None and declared_size > max_bytes:
            raise ValueError(
                f"Google Drive 文件 '{label}' 大小（{declared_size} 字节）超过上限"
                f"（{max_bytes} 字节），已拒绝下载。"
            )

    def _stream_media_to_path(
        self,
        file_id: str,
        filename: str,
        dest_path: Path,
        *,
        max_bytes: int | None = None,
        cancel_event: Any = None,
    ) -> int:
        """使用有界分块流将 Drive 媒体内容写入临时文件，避免整块读入内存。"""
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_dest = dest.parent / f".{dest.name}.{uuid.uuid4().hex}.download.tmp"
        url = f"{self.api_base_url}/files/{file_id}"
        auth_headers, auth_params, refreshable = self._get_auth(require_write=False)
        params = {"alt": "media", "supportsAllDrives": "true", **auth_params}
        try:
            for attempt in range(2):
                try:
                    with self._client.stream(
                        "GET",
                        url,
                        params=params,
                        headers=auth_headers,
                    ) as resp:
                        if resp.status_code == 401 and refreshable and attempt == 0:
                            self._cached_access_token = None
                            self._token_expires_at = 0.0
                            auth_headers, auth_params, _ = self._get_auth(require_write=False)
                            params = {"alt": "media", "supportsAllDrives": "true", **auth_params}
                            continue
                        if resp.status_code != 200:
                            err_chunks: list[bytes] = []
                            err_total = 0
                            for err_chunk in resp.iter_bytes(chunk_size=1024):
                                if not err_chunk:
                                    continue
                                remain = 4096 - err_total
                                if remain <= 0:
                                    break
                                piece = err_chunk[:remain]
                                err_chunks.append(piece)
                                err_total += len(piece)
                            err_text = b"".join(err_chunks).decode("utf-8", errors="replace")
                            err_cls = (
                                DriveAuthError
                                if resp.status_code in {401, 403}
                                else DriveSyncError
                            )
                            raise err_cls(
                                f"Failed to download Google Drive file '{filename}' ({file_id}): "
                                f"HTTP {resp.status_code}"
                                + (f": {err_text}" if err_text else "")
                            )
                        raw_cl = (resp.headers.get("content-length") or "").strip()
                        if raw_cl:
                            try:
                                declared_cl = int(raw_cl)
                            except ValueError:
                                declared_cl = 0
                            self._check_stream_size_cap(declared_cl, max_bytes, label=filename)
                        total = 0
                        with tmp_dest.open("wb") as out_fh:
                            for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                                if cancel_event is not None and cancel_event.is_set():
                                    from doc_tor.storage.database import (
                                        SnapshotRestoreCancelledError,
                                    )

                                    raise SnapshotRestoreCancelledError("快照下载已取消。")
                                if not chunk:
                                    continue
                                total += len(chunk)
                                if max_bytes is not None and total > max_bytes:
                                    raise ValueError(
                                        f"Google Drive 文件 '{filename}' 下载字节数超过上限"
                                        f"（{max_bytes} 字节），已中止并清理临时文件。"
                                    )
                                out_fh.write(chunk)
                        os.replace(tmp_dest, dest)
                        return total
                except httpx.HTTPError as exc:
                    raise DriveSyncError(
                        f"Google Drive API request failed (GET {url}): {exc}"
                    ) from exc
            raise DriveSyncError(f"Google Drive API request failed (GET {url}): retry exhausted.")
        finally:
            tmp_dest.unlink(missing_ok=True)

    def download_file_in_subdir_to_path(
        self,
        folder_ref: str,
        rel_subdir: str,
        filename: str,
        dest_path: Path,
        *,
        max_bytes: int | None = None,
        cancel_event: Any = None,
    ) -> dict[str, Any] | None:
        """前置校验元数据大小并通过有界流式写入将子目录文件落盘至 dest_path。"""
        meta = self.find_file_in_subdir(folder_ref, rel_subdir, filename)
        if meta is None:
            return None
        declared_size = _safe_int(meta.get("size"))
        self._check_stream_size_cap(declared_size, max_bytes, label=str(meta["name"]))
        downloaded_size = self._stream_media_to_path(
            str(meta["file_id"]),
            str(meta["name"]),
            dest_path,
            max_bytes=max_bytes,
            cancel_event=cancel_event,
        )
        return {**meta, "downloaded_bytes": downloaded_size}

    def read_file_in_subdir(
        self,
        folder_ref: str,
        rel_subdir: str,
        filename: str,
        *,
        max_bytes: int | None = None,
    ) -> tuple[bytes, dict[str, Any]] | None:
        """只读下载子目录中的指定二进制文件字节及元数据（支持可选字节上限校验）。"""
        meta = self.find_file_in_subdir(folder_ref, rel_subdir, filename)
        if meta is None:
            return None
        declared_size = _safe_int(meta.get("size"))
        self._check_stream_size_cap(declared_size, max_bytes, label=str(meta["name"]))
        fid = str(meta["file_id"])
        url = f"{self.api_base_url}/files/{fid}"
        auth_headers, auth_params, refreshable = self._get_auth(require_write=False)
        params = {"alt": "media", "supportsAllDrives": "true", **auth_params}
        for attempt in range(2):
            try:
                with self._client.stream("GET", url, params=params, headers=auth_headers) as resp:
                    if resp.status_code == 401 and refreshable and attempt == 0:
                        self._cached_access_token = None
                        self._token_expires_at = 0.0
                        auth_headers, auth_params, _ = self._get_auth(require_write=False)
                        params = {"alt": "media", "supportsAllDrives": "true", **auth_params}
                        continue
                    if resp.status_code != 200:
                        err_text = resp.read().decode("utf-8", errors="replace")[:4096]
                        err_cls = (
                            DriveAuthError
                            if resp.status_code in {401, 403}
                            else DriveSyncError
                        )
                        raise err_cls(
                            f"Failed to download Google Drive file '{meta['name']}' ({fid}): "
                            f"HTTP {resp.status_code}" + (f": {err_text}" if err_text else "")
                        )
                    raw_cl = (resp.headers.get("content-length") or "").strip()
                    if raw_cl:
                        try:
                            declared_cl = int(raw_cl)
                        except ValueError:
                            declared_cl = 0
                        self._check_stream_size_cap(declared_cl, max_bytes, label=str(meta["name"]))
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if max_bytes is not None and total > max_bytes:
                            raise ValueError(
                                f"Google Drive 文件 '{meta['name']}' 大小超过上限"
                                f"（{max_bytes} 字节），已中止下载。"
                            )
                        chunks.append(chunk)
                    return b"".join(chunks), meta
            except httpx.HTTPError as exc:
                raise DriveSyncError(
                    f"Google Drive API request failed (GET {url}): {exc}"
                ) from exc
        raise DriveSyncError(f"Google Drive API request failed (GET {url}): retry exhausted.")


class LocalMirrorDriveProvider(DriveFolderProvider):
    """Local filesystem mirror provider (Google Drive for Desktop, rclone mount, or sync folder)."""

    provider_name = "local_mirror"

    def _resolve_local_root(self, folder_ref: str, *, create_if_missing: bool = False) -> Path:
        raw = (folder_ref or "").strip()
        if not raw:
            raise DriveSyncError(
                "Local mirror folder_ref must not be empty (本地同步目录不能为空)."
            )
        if raw.startswith(("http://", "https://", "gdrive://")):
            raise DriveSyncError(
                f"Remote Google Drive reference '{folder_ref}' cannot be opened by "
                "LocalMirrorDriveProvider."
            )
        parsed = parse_drive_folder_ref(raw)
        path_str = parsed["value"] if parsed["kind"] == "local_path" else raw
        root = Path(path_str).expanduser().resolve()

        if create_if_missing:
            if root.exists() and not root.is_dir():
                raise DriveSyncError(f"Local mirror path exists and is not a directory: {root}")
            root.mkdir(parents=True, exist_ok=True)
            return root

        if not root.exists():
            raise DriveSyncError(f"Local mirror directory does not exist: {root}")
        if not root.is_dir():
            raise DriveSyncError(f"Local mirror path is not a directory: {root}")
        return root

    def _build_local_remote_file(self, root: Path, root_sha1: str, fp: Path) -> DriveRemoteFile:
        st = fp.stat()
        rel_parts = fp.relative_to(root).parts
        rel_path = fp.relative_to(root).as_posix()
        name = fp.name
        mime_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        modified_at = datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat()

        return DriveRemoteFile(
            remote_file_id=f"local:{root_sha1}:{rel_path}",
            name=name,
            rel_path=rel_path,
            mime_type=mime_type,
            size_bytes=st.st_size,
            checksum=_sha256_file(fp),
            modified_at=modified_at,
            version=str(st.st_mtime_ns),
            head_revision_id=str(st.st_mtime_ns),
            web_view_link=fp.resolve().as_uri(),
            is_google_workspace_doc=False,
            export_mime_type="",
            export_extension="",
            subfolder_tags=list(rel_parts[:-1]),
        )

    def _check_connection_impl(self, folder_ref: str) -> dict[str, Any]:
        root = self._resolve_local_root(folder_ref, create_if_missing=False)
        _, folder_url, files = self.list_files(folder_ref, include_subfolders=True)
        return {
            "ok": True,
            "provider": self.provider_name,
            "resolved_folder_id": str(root),
            "folder_name": root.name or str(root),
            "folder_url": folder_url,
            "sample_file_count": len(files),
            "message": (
                f"Connected to local mirror directory '{root}' "
                f"({len(files)} supported files)."
            ),
        }

    def list_files(
        self,
        folder_ref: str,
        *,
        include_subfolders: bool = True,
        allowed_extensions: list[str] | None = None,
    ) -> tuple[str, str, list[DriveRemoteFile]]:
        root = self._resolve_local_root(folder_ref, create_if_missing=False)
        root_sha1 = hashlib.sha1(str(root).encode("utf-8")).hexdigest()
        discovered: list[DriveRemoteFile] = []

        for current_dir, dirnames, filenames in os.walk(root):
            if not include_subfolders:
                dirnames[:] = []
            else:
                dirnames[:] = sorted(
                    d for d in dirnames if not is_ignored_drive_entry(d, is_dir=True)
                )

            cur_path = Path(current_dir)
            for fname in sorted(filenames):
                fp = cur_path / fname
                try:
                    resolved_fp = fp.resolve()
                    if not resolved_fp.is_file() or not resolved_fp.is_relative_to(root):
                        continue
                    size_bytes = fp.stat().st_size
                except OSError:
                    continue

                if is_ignored_drive_entry(fname, is_dir=False, size_bytes=size_bytes):
                    continue
                if not is_supported_drive_file(
                    fname,
                    "",
                    allowed_extensions=allowed_extensions,
                ):
                    continue

                discovered.append(self._build_local_remote_file(root, root_sha1, fp))

        return str(root), root.as_uri(), _sort_remote_files(discovered)

    def download_file(
        self,
        item: DriveRemoteFile,
        *,
        folder_ref: str = "",
    ) -> tuple[bytes, str]:
        target_path: Path | None = None
        if folder_ref.strip():
            root = self._resolve_local_root(folder_ref, create_if_missing=False)
            candidate = (root / item.rel_path).resolve()
            if not candidate.is_relative_to(root):
                raise DriveSyncError(
                    f"Unsafe relative path '{item.rel_path}' escapes watched root '{root}'."
                )
            target_path = candidate
        elif item.web_view_link.startswith("file://"):
            parsed = parse_drive_folder_ref(item.web_view_link)
            target_path = Path(parsed["value"]).expanduser().resolve()

        if target_path is None or not target_path.is_file():
            raise DriveSyncError(
                f"Local mirror file not found for '{item.rel_path}' "
                f"(folder_ref='{folder_ref}')."
            )
        return target_path.read_bytes(), resolve_effective_filename(item)

    def upload_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        rel_subdir: str = "",
        overwrite_existing: bool = True,
    ) -> DriveRemoteFile:
        del overwrite_existing
        root = self._resolve_local_root(folder_ref, create_if_missing=True)
        clean_name = _sanitize_filename(filename)
        rel_parts = _sanitize_rel_subdir(rel_subdir)

        target_dir = root.joinpath(*rel_parts).resolve()
        if not target_dir.is_relative_to(root):
            raise DriveSyncError(
                f"Unsafe relative subdirectory '{rel_subdir}' escapes watched root '{root}'."
            )
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = (target_dir / clean_name).resolve()
        if not target_file.is_relative_to(root):
            raise DriveSyncError(
                f"Unsafe target filename '{filename}' escapes watched root '{root}'."
            )
        target_file.write_bytes(data)

        root_sha1 = hashlib.sha1(str(root).encode("utf-8")).hexdigest()
        return self._build_local_remote_file(root, root_sha1, target_file)

    @staticmethod
    def _build_local_root_meta(fp: Path, *, content_type: str = "") -> dict[str, Any]:
        st = fp.stat()
        mtime_ns = str(st.st_mtime_ns)
        return {
            "file_id": str(fp),
            "name": fp.name,
            "modified_time": datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat(),
            "head_revision_id": mtime_ns,
            "version": mtime_ns,
            "web_view_link": fp.as_uri(),
            "mime_type": (
                (content_type or "").strip()
                or mimetypes.guess_type(fp.name)[0]
                or "application/octet-stream"
            ),
        }

    def find_root_file(self, folder_ref: str, filename: str) -> dict[str, Any] | None:
        """Locate an exact filename in the flat root of a local mirror directory."""
        root = self._resolve_local_root(folder_ref, create_if_missing=False)
        clean_name = _sanitize_filename(filename)
        fp = (root / clean_name).resolve()
        if not fp.is_relative_to(root):
            raise DriveSyncError(
                f"Unsafe target filename '{filename}' escapes watched root '{root}'."
            )
        if not fp.is_file():
            return None
        return self._build_local_root_meta(fp)

    def read_root_file(self, folder_ref: str, filename: str) -> tuple[bytes, dict[str, Any]] | None:
        """Read raw bytes and metadata for an exact filename in the local mirror root."""
        meta = self.find_root_file(folder_ref, filename)
        if meta is None:
            return None
        fp = Path(meta["file_id"])
        if not fp.is_file():
            return None
        return fp.read_bytes(), meta

    def upsert_root_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        file_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically create or replace a file in the flat local mirror root."""
        del file_id
        root = self._resolve_local_root(folder_ref, create_if_missing=True)
        clean_name = _sanitize_filename(filename)
        target_file = (root / clean_name).resolve()
        if not target_file.is_relative_to(root):
            raise DriveSyncError(
                f"Unsafe target filename '{filename}' escapes watched root '{root}'."
            )

        prev_mtime_ns = target_file.stat().st_mtime_ns if target_file.is_file() else None
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{clean_name}.",
            suffix=".tmp",
            dir=str(root),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target_file)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        st = target_file.stat()
        if prev_mtime_ns is not None and st.st_mtime_ns <= prev_mtime_ns:
            os.utime(target_file, ns=(st.st_atime_ns, prev_mtime_ns + 1))

        return self._build_local_root_meta(target_file, content_type=content_type)


class GDriveCliFolderProvider(DriveFolderProvider):
    """Google Drive folder provider backed by the ``gdrive`` CLI via an injectable runner."""

    provider_name = "gdrive_cli"

    def __init__(
        self,
        *,
        gdrive_bin: str = "gdrive",
        runner: CommandRunner | None = None,
        max_retries: int = 4,
        max_depth: int = 12,
    ) -> None:
        self.gdrive_bin = gdrive_bin
        self._run: CommandRunner = runner or _default_runner
        self._max_retries = max(1, max_retries)
        self.max_depth = max(0, max_depth)

    def _exec(self, args: list[str]) -> str:
        if self._run is _default_runner and shutil.which(self.gdrive_bin) is None:
            raise DriveSyncError(
                f"'{self.gdrive_bin}' CLI binary not found on PATH (未找到 gdrive 命令行工具)."
            )
        cmd = [self.gdrive_bin, *args]
        last_err = ""
        for attempt in range(1, self._max_retries + 1):
            proc = self._run(cmd)
            if proc.returncode == 0:
                return proc.stdout or ""
            last_err = (proc.stderr or proc.stdout or "").strip()
            transient = any(
                marker in last_err
                for marker in (
                    "RATE_LIMIT_EXCEEDED",
                    "rateLimitExceeded",
                    "Error 429",
                    "Error 503",
                )
            )
            if not transient or attempt >= self._max_retries:
                break
            if self._run is _default_runner:
                time.sleep(min(20.0, 4.0 * attempt))
        raise DriveSyncError(f"gdrive command failed ({' '.join(args)}): {last_err}")

    def _exec_json(self, args: list[str]) -> Any:
        out = self._exec([*args, "--json"])
        text = out.strip()
        return json.loads(text) if text else []

    def _list_children(self, folder_id: str) -> list[dict[str, Any]]:
        payload = self._exec_json(["readonly", "ls", folder_id])
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict) and isinstance(payload.get("files"), list):
            return [item for item in payload["files"] if isinstance(item, dict)]
        return []

    def _resolve_folder(self, folder_ref: str) -> tuple[str, str, str]:
        parsed = parse_drive_folder_ref(folder_ref)
        value = parsed["value"]
        if not value:
            raise DriveSyncError("Google Drive folder_ref must not be empty.")
        if parsed["kind"] == "local_path":
            raise DriveSyncError(
                f"Local path '{folder_ref}' cannot be accessed via GDriveCliFolderProvider; "
                "use LocalMirrorDriveProvider."
            )
        if parsed["kind"] == "drive_id":
            folder_url = parsed["folder_url"] or _drive_folder_url(value)
            return value, value, folder_url

        results = self._exec_json(["readonly", "search", "--name-exact", value])
        items = results if isinstance(results, list) else (results.get("files") or [])
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            mime = str(item.get("mimeType") or "")
            if mime and mime != FOLDER_MIME:
                continue
            fid = str(item["id"])
            fname = str(item.get("name") or value)
            furl = str(item.get("webViewLink") or _drive_folder_url(fid))
            return fid, fname, furl

        raise DriveSyncError(f"Google Drive folder '{value}' not found via gdrive CLI.")

    def _raw_item_to_remote_file(
        self,
        raw: dict[str, Any],
        rel_parts: tuple[str, ...],
        *,
        allowed_extensions: list[str] | None = None,
    ) -> DriveRemoteFile | None:
        item_id = str(raw.get("id") or "").strip()
        name = str(raw.get("name") or "").strip()
        mime_type = str(raw.get("mimeType") or "").strip()
        if not item_id or not name:
            return None

        ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(mime_type)
        is_ws = ws_spec is not None
        size_bytes = _safe_int(raw.get("size"))

        if is_ignored_drive_entry(
            name,
            is_dir=False,
            size_bytes=size_bytes,
            is_google_workspace_doc=is_ws,
        ):
            return None
        if not is_supported_drive_file(name, mime_type, allowed_extensions=allowed_extensions):
            return None

        modified_at = str(raw.get("modifiedTime") or "")
        version = str(raw.get("version") or "")
        md5_checksum = str(raw.get("md5Checksum") or "").strip()
        sha256_checksum = str(raw.get("sha256Checksum") or "").strip()
        if md5_checksum:
            checksum = md5_checksum
        elif sha256_checksum:
            checksum = sha256_checksum
        elif modified_at:
            checksum = f"mtime:{modified_at}:{size_bytes}"
        elif version:
            checksum = f"version:{version}:{size_bytes}"
        else:
            checksum = f"mtime::{size_bytes}"

        return DriveRemoteFile(
            remote_file_id=item_id,
            name=name,
            rel_path="/".join((*rel_parts, name)),
            mime_type=mime_type,
            size_bytes=size_bytes,
            checksum=checksum,
            modified_at=modified_at,
            version=version,
            head_revision_id=str(raw.get("headRevisionId") or ""),
            web_view_link=str(raw.get("webViewLink") or _drive_file_url(item_id)),
            is_google_workspace_doc=is_ws,
            export_mime_type=ws_spec["export_mime_type"] if ws_spec else "",
            export_extension=ws_spec["export_extension"] if ws_spec else "",
            subfolder_tags=list(rel_parts),
        )

    def _check_connection_impl(self, folder_ref: str) -> dict[str, Any]:
        folder_id, folder_name, folder_url = self._resolve_folder(folder_ref)
        children = self._list_children(folder_id)
        sample_count = sum(
            1
            for raw in children
            if str(raw.get("mimeType") or "") != FOLDER_MIME
            and self._raw_item_to_remote_file(raw, ()) is not None
        )
        return {
            "ok": True,
            "provider": self.provider_name,
            "resolved_folder_id": folder_id,
            "folder_name": folder_name,
            "folder_url": folder_url,
            "sample_file_count": sample_count,
            "message": (
                f"Connected to Google Drive folder '{folder_name}' via gdrive CLI "
                f"({sample_count} sample supported files)."
            ),
        }

    def list_files(
        self,
        folder_ref: str,
        *,
        include_subfolders: bool = True,
        allowed_extensions: list[str] | None = None,
    ) -> tuple[str, str, list[DriveRemoteFile]]:
        root_id, _, folder_url = self._resolve_folder(folder_ref)
        queue: deque[tuple[str, tuple[str, ...], int]] = deque([(root_id, (), 0)])
        visited_folders: set[str] = {root_id}
        discovered: list[DriveRemoteFile] = []

        while queue:
            current_id, rel_parts, depth = queue.popleft()
            children = self._list_children(current_id)
            for raw in children:
                item_id = str(raw.get("id") or "").strip()
                name = str(raw.get("name") or "").strip()
                mime_type = str(raw.get("mimeType") or "").strip()
                if not item_id or not name:
                    continue

                if mime_type == FOLDER_MIME:
                    if is_ignored_drive_entry(name, is_dir=True):
                        continue
                    if (
                        include_subfolders
                        and depth < self.max_depth
                        and item_id not in visited_folders
                    ):
                        visited_folders.add(item_id)
                        queue.append((item_id, (*rel_parts, name), depth + 1))
                    continue

                remote_file = self._raw_item_to_remote_file(
                    raw,
                    rel_parts,
                    allowed_extensions=allowed_extensions,
                )
                if remote_file is not None:
                    discovered.append(remote_file)

        return root_id, folder_url, _sort_remote_files(discovered)

    def download_file(
        self,
        item: DriveRemoteFile,
        *,
        folder_ref: str = "",
    ) -> tuple[bytes, str]:
        del folder_ref
        ws_spec = GOOGLE_WORKSPACE_EXPORTS.get(item.mime_type)
        is_ws = item.is_google_workspace_doc or (ws_spec is not None)
        effective_filename = resolve_effective_filename(item)

        with tempfile.TemporaryDirectory(prefix="doc-tor-gdrive-dl-") as tmp:
            out_path = Path(tmp) / Path(effective_filename).name
            if is_ws:
                ext = item.export_extension or (ws_spec or {}).get("export_extension") or ".txt"
                export_fmt = ext.lstrip(".").lower() or "txt"
                cmd = [
                    "readonly",
                    "export",
                    item.remote_file_id,
                    str(out_path),
                    "--format",
                    export_fmt,
                ]
            else:
                cmd = ["readonly", "download", item.remote_file_id, "--out", str(out_path)]
            stdout = self._exec(cmd)
            if out_path.is_file():
                return out_path.read_bytes(), effective_filename
            return stdout.encode("utf-8"), effective_filename

    def _ensure_subfolder(self, parent_id: str, name: str) -> str:
        for item in self._list_children(parent_id):
            if item.get("name") == name and item.get("mimeType") == FOLDER_MIME and item.get("id"):
                return str(item["id"])
        out = self._exec(["mutate", "mkdir", name, "--parent", parent_id])
        match = _CREATED_ID_RE.search(out)
        if match:
            return match.group(1)
        for item in self._list_children(parent_id):
            if item.get("name") == name and item.get("mimeType") == FOLDER_MIME and item.get("id"):
                return str(item["id"])
        raise DriveSyncError(
            f"Could not resolve created Drive subfolder '{name}' under {parent_id}"
        )

    def upload_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        rel_subdir: str = "",
        overwrite_existing: bool = True,
    ) -> DriveRemoteFile:
        del overwrite_existing
        clean_name = _sanitize_filename(filename)
        rel_parts = _sanitize_rel_subdir(rel_subdir)
        root_id, _, _ = self._resolve_folder(folder_ref)

        target_parent_id = root_id
        for seg in rel_parts:
            target_parent_id = self._ensure_subfolder(target_parent_id, seg)

        with tempfile.TemporaryDirectory(prefix="doc-tor-gdrive-up-") as tmp:
            local_file = Path(tmp) / clean_name
            local_file.write_bytes(data)
            out = self._exec(["mutate", "upload", str(local_file), "--parent", target_parent_id])

        file_id = ""
        stripped = out.strip()
        if stripped.startswith("{"):
            try:
                parsed_json = json.loads(stripped)
                if isinstance(parsed_json, dict) and parsed_json.get("id"):
                    file_id = str(parsed_json["id"])
            except ValueError:
                pass
        if not file_id:
            match = _CREATED_ID_RE.search(out)
            if match:
                file_id = match.group(1)
        if not file_id:
            for item in self._list_children(target_parent_id):
                if item.get("name") == clean_name and item.get("id"):
                    file_id = str(item["id"])
                    break
        if not file_id:
            raise DriveSyncError(f"gdrive upload for '{clean_name}' did not return a file ID.")

        mime_type = mimetypes.guess_type(clean_name)[0] or "application/octet-stream"
        return DriveRemoteFile(
            remote_file_id=file_id,
            name=clean_name,
            rel_path="/".join((*rel_parts, clean_name)),
            mime_type=mime_type,
            size_bytes=len(data),
            checksum=hashlib.md5(data).hexdigest(),
            modified_at=datetime.now(UTC).isoformat(),
            version="",
            web_view_link=_drive_file_url(file_id),
            is_google_workspace_doc=False,
            export_mime_type="",
            export_extension="",
            subfolder_tags=list(rel_parts),
        )

    def find_root_file(self, folder_ref: str, filename: str) -> dict[str, Any] | None:
        """Locate an exact filename in the flat root of a folder via ``gdrive`` CLI."""
        clean_name = _sanitize_filename(filename)
        root_id, _, _ = self._resolve_folder(folder_ref)
        for item in self._list_children(root_id):
            if str(item.get("mimeType") or "") == FOLDER_MIME:
                continue
            if str(item.get("name") or "").strip() != clean_name:
                continue
            fid = str(item.get("id") or "").strip()
            if not fid:
                continue
            return {
                "file_id": fid,
                "name": str(item.get("name") or clean_name),
                "modified_time": str(item.get("modifiedTime") or ""),
                "head_revision_id": str(item.get("headRevisionId") or ""),
                "version": str(item.get("version") or ""),
                "web_view_link": str(item.get("webViewLink") or _drive_file_url(fid)),
                "mime_type": str(item.get("mimeType") or ""),
            }
        return None

    def read_root_file(self, folder_ref: str, filename: str) -> tuple[bytes, dict[str, Any]] | None:
        """Download raw bytes and metadata for an exact filename in the flat root via CLI."""
        meta = self.find_root_file(folder_ref, filename)
        if meta is None:
            return None
        fid = str(meta["file_id"])
        clean_name = _sanitize_filename(str(meta.get("name") or filename))
        with tempfile.TemporaryDirectory(prefix="doc-tor-gdrive-root-") as tmp:
            out_path = Path(tmp) / clean_name
            stdout = self._exec(["readonly", "download", fid, "--out", str(out_path)])
            if out_path.is_file():
                return out_path.read_bytes(), meta
            return stdout.encode("utf-8"), meta


def _get_setting(settings: Any, name: str) -> Any:
    if settings is None:
        return None
    if isinstance(settings, dict):
        return settings.get(name)
    return getattr(settings, name, None)


def _safe_local_path_exists(folder_ref: str) -> bool:
    raw = (folder_ref or "").strip()
    if not raw or raw.startswith(("http://", "https://", "gdrive://")):
        return False
    try:
        return Path(raw).expanduser().exists()
    except OSError:
        return False


def _build_google_drive_rest_provider(
    settings: Any,
    *,
    http_transport: httpx.BaseTransport | None = None,
    http_client: httpx.Client | None = None,
    access_token_override: str | None = None,
) -> GoogleDriveRestProvider:
    token_override = (access_token_override or "").strip() or None
    return GoogleDriveRestProvider(
        access_token=token_override or _get_setting(settings, "drive_access_token"),
        refresh_token=None if token_override else _get_setting(settings, "drive_refresh_token"),
        client_id=_get_setting(settings, "drive_client_id"),
        client_secret=_get_setting(settings, "drive_client_secret"),
        service_account_file=(
            None if token_override else _get_setting(settings, "drive_service_account_file")
        ),
        api_key=None if token_override else _get_setting(settings, "drive_api_key"),
        client=http_client,
        transport=http_transport,
    )


def resolve_drive_provider(
    provider_kind: str = "auto",
    settings: Any = None,
    *,
    folder_ref: str = "",
    http_transport: Any = None,
    cli_runner: Any = None,
    access_token_override: str | None = None,
) -> DriveFolderProvider:
    """Resolve and instantiate the appropriate ``DriveFolderProvider`` for ``folder_ref``."""
    kind = (provider_kind or _get_setting(settings, "drive_provider") or "auto").strip().lower()
    if kind not in {"auto", "drive_api", "gdrive_cli", "local_mirror"}:
        raise DriveSyncError(
            f"Unsupported drive provider '{provider_kind}'. "
            "Expected one of: auto, drive_api, gdrive_cli, local_mirror."
        )

    effective_ref = (folder_ref or _get_setting(settings, "drive_folder_ref") or "").strip()
    parsed = parse_drive_folder_ref(effective_ref) if effective_ref else {"kind": ""}

    if kind == "local_mirror" or (
        kind == "auto"
        and (parsed.get("kind") == "local_path" or _safe_local_path_exists(effective_ref))
    ):
        assert_local_mirror_allowed(settings, provider=kind, folder_ref=effective_ref)
        return LocalMirrorDriveProvider()

    token_override = (access_token_override or "").strip() or None
    has_drive_api_creds = bool(token_override) or any(
        bool(_get_setting(settings, attr))
        for attr in (
            "drive_access_token",
            "drive_refresh_token",
            "drive_service_account_file",
            "drive_api_key",
        )
    )
    if kind == "drive_api" or (
        kind == "auto" and (has_drive_api_creds or http_transport is not None)
    ):
        return _build_google_drive_rest_provider(
            settings,
            http_transport=http_transport,
            access_token_override=token_override,
        )

    if kind == "gdrive_cli" or (kind == "auto" and cli_runner is not None):
        return GDriveCliFolderProvider(runner=cli_runner)

    return _build_google_drive_rest_provider(
        settings,
        http_transport=http_transport,
        access_token_override=token_override,
    )
