"""Configuration settings for doc-tor."""

import os
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_DATA_DIR = Path(".doc-tor")
DEFAULT_WIKI_DIR = Path("docs")
DEFAULT_MAX_PROXY_DOWNLOAD_BYTES = 25 * 1024 * 1024

AuthMode = Literal["open_local", "api_token", "firebase_id_token"]
DeploymentMode = Literal["auto", "local", "cloud_run"]
WikiStorageMode = Literal["auto", "filesystem", "sqlite"]
DEFAULT_DRIVE_SNAPSHOT_FILENAME = ".doc-tor-snapshot.db.gz"
DEFAULT_DRIVE_SNAPSHOT_MAX_DECOMPRESSED_BYTES = 512 * 1024 * 1024
DEFAULT_DRIVE_SNAPSHOT_MAX_COMPRESSED_BYTES = 128 * 1024 * 1024
_EMPTY_UNSET_FIELDS: frozenset[str] = frozenset(
    {
        "drive_provider",
        "drive_service_account_file",
        "drive_auto_poll_enabled",
        "drive_default_poll_seconds",
        "drive_snapshot_max_decompressed_bytes",
        "drive_snapshot_max_compressed_bytes",
        "mcp_sessions_max_entries",
        "mcp_sessions_ttl_seconds",
    }
)


def is_cloud_run_env() -> bool:
    """Return True when running inside a Cloud Run environment (K_SERVICE is non-empty)."""
    return bool((os.environ.get("K_SERVICE") or "").strip())


def _normalize_cors_origin(raw: str) -> str:
    """对 CORS 来源执行去尾斜杠与协议/主机名小写归一化。"""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if cleaned == "*":
        return "*"
    stripped = cleaned.rstrip("/")
    try:
        parts = urlsplit(stripped)
        if not parts.scheme or not parts.netloc:
            return stripped
        scheme = parts.scheme.lower()
        hostname = (parts.hostname or "").lower()
        if not hostname:
            return stripped
        port = parts.port
        formatted_host = f"[{hostname}]" if ":" in hostname else hostname
        netloc = f"{formatted_host}:{port}" if port is not None else formatted_host
        return urlunsplit((scheme, netloc, parts.path.rstrip("/"), parts.query, parts.fragment))
    except ValueError:
        return stripped


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_prefix="DOC_TOR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default=DEFAULT_DATA_DIR)
    wiki_dir: Path = Field(default=DEFAULT_WIKI_DIR)
    wiki_stale_days: int = Field(default=30, ge=1)
    chunk_size: int = Field(default=800, ge=64)
    chunk_overlap: int = Field(default=120, ge=0)
    vector_backend: Literal["sqlite", "lancedb"] = "sqlite"
    max_upload_bytes: int = Field(default=25 * 1024 * 1024, ge=1024)
    max_proxy_download_bytes: int = Field(default=DEFAULT_MAX_PROXY_DOWNLOAD_BYTES, ge=1)
    api_token: str | None = None
    deployment_mode: DeploymentMode = "auto"
    auth_mode: AuthMode | None = None
    firebase_project_id: str | None = None
    firebase_allowed_emails: str = ""
    cors_allow_origins: str = "*"
    allow_local_mirror: bool | None = None
    enable_api_docs: bool | None = None
    wiki_storage: WikiStorageMode = "auto"

    llm_provider: Literal["auto", "openai", "local"] = "auto"
    llm_preset: str | None = None
    llm_base_url: str = DEFAULT_OPENAI_BASE_URL
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_timeout: float = Field(default=120.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)

    embedding_provider: Literal["auto", "openai", "local"] = "auto"
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = Field(default=256, ge=16)
    embedding_timeout: float = Field(default=60.0, gt=0)

    reranker_provider: Literal["none", "auto", "http", "lexical"] = "none"
    reranker_base_url: str | None = None
    reranker_api_key: str | None = None
    reranker_model: str = "jina-reranker-v2-base-multilingual"
    reranker_timeout: float = Field(default=30.0, gt=0)

    prefer_markitdown: bool = False
    jina_reader_base_url: str = "https://r.jina.ai"
    jina_api_key: str | None = None
    jina_timeout: float = Field(default=30.0, gt=0)

    drive_provider: Literal["auto", "drive_api", "gdrive_cli", "local_mirror"] = "auto"
    drive_folder_ref: str | None = None
    drive_access_token: str | None = None
    drive_refresh_token: str | None = None
    drive_client_id: str | None = None
    drive_client_secret: str | None = None
    drive_service_account_file: Path | None = None
    drive_api_key: str | None = None
    drive_auto_poll_enabled: bool = True
    drive_default_poll_seconds: int = Field(default=300, ge=10)
    drive_server_oauth_enabled: bool | None = None
    drive_snapshot_enabled: bool | None = None
    drive_snapshot_filename: str = DEFAULT_DRIVE_SNAPSHOT_FILENAME
    drive_snapshot_max_compressed_bytes: int = Field(
        default=DEFAULT_DRIVE_SNAPSHOT_MAX_COMPRESSED_BYTES, ge=1024
    )
    drive_snapshot_max_decompressed_bytes: int = Field(
        default=DEFAULT_DRIVE_SNAPSHOT_MAX_DECOMPRESSED_BYTES, ge=1024
    )

    mcp_oauth_enabled: bool = False
    mcp_oauth_client_id: str | None = None
    mcp_oauth_client_secret: str | None = None
    mcp_oauth_client_secret_sha256: str | None = None
    mcp_oauth_signing_key: str | None = None
    mcp_oauth_admin_token: str | None = None
    mcp_oauth_public_base_url: str | None = None
    mcp_oauth_allowed_redirect_uris: str = ""
    mcp_oauth_allow_dcr: bool = True
    mcp_oauth_dcr_enabled: bool | None = None
    mcp_oauth_token_ttl_seconds: int = Field(default=3600, ge=60)
    mcp_oauth_refresh_ttl_seconds: int = Field(default=30 * 86400, ge=300)
    mcp_sessions_max_entries: int = Field(default=10000, ge=1)
    mcp_sessions_ttl_seconds: int = Field(default=3600, ge=1)

    @field_validator("auth_mode", mode="before")
    @classmethod
    def _normalize_auth_mode(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or None
        return value

    @field_validator("firebase_project_id", mode="before")
    @classmethod
    def _normalize_optional_str(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("deployment_mode", "wiki_storage", mode="before")
    @classmethod
    def _normalize_auto_mode(cls, value: Any) -> Any:
        if value is None:
            return "auto"
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or "auto"
        return value

    @model_validator(mode="before")
    @classmethod
    def _strip_empty_env_values(cls, data: Any) -> Any:
        """在字段解析前剔除留空环境变量，确保未设置项不写入 model_fields_set。"""
        if not isinstance(data, dict):
            return data
        cleaned: dict[Any, Any] = {}
        for key, value in data.items():
            norm_key = str(key).lower()
            if (
                norm_key in _EMPTY_UNSET_FIELDS
                and isinstance(value, str)
                and not value.strip()
            ):
                continue
            cleaned[key] = value
        return cleaned

    @field_validator("drive_snapshot_filename", mode="before")
    @classmethod
    def _normalize_snapshot_filename(cls, value: Any) -> str:
        if value is None:
            return DEFAULT_DRIVE_SNAPSHOT_FILENAME
        cleaned = str(value).strip()
        if not cleaned:
            return DEFAULT_DRIVE_SNAPSHOT_FILENAME
        if (
            cleaned in {".", ".."}
            or "/" in cleaned
            or "\\" in cleaned
            or ".." in cleaned
            or ":" in cleaned
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
            or (Path("dummy") / cleaned).name != cleaned
        ):
            raise ValueError(
                "DOC_TOR_DRIVE_SNAPSHOT_FILENAME must be a plain filename without path separators "
                "or special characters."
            )
        return cleaned

    @field_validator(
        "allow_local_mirror",
        "enable_api_docs",
        "mcp_oauth_dcr_enabled",
        "drive_server_oauth_enabled",
        "drive_snapshot_enabled",
        mode="before",
    )
    @classmethod
    def _normalize_optional_bool(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("firebase_allowed_emails", mode="before")
    @classmethod
    def _normalize_firebase_allowed_emails(cls, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (list, tuple, set, frozenset)):
            return ",".join(str(item) for item in value)
        return str(value)

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def _normalize_cors_allow_origins(cls, value: Any) -> str:
        if value is None:
            return "*"
        if isinstance(value, (list, tuple, set, frozenset)):
            joined = ",".join(str(item).strip() for item in value if str(item).strip())
            return joined or "*"
        cleaned = str(value).strip()
        return cleaned or "*"

    @model_validator(mode="after")
    def _resolve_wiki_dir(self) -> Self:
        """Isolate wiki_dir under custom data_dir unless wiki_dir was explicitly set."""
        if (
            "wiki_dir" not in self.model_fields_set
            and "data_dir" in self.model_fields_set
            and self.data_dir != DEFAULT_DATA_DIR
        ):
            self.wiki_dir = self.data_dir / "docs"
        return self

    @property
    def firebase_allowed_email_set(self) -> frozenset[str]:
        """Return normalized lowercase email allowlist parsed from comma-separated settings."""
        return frozenset(
            item.strip().lower()
            for item in self.firebase_allowed_emails.split(",")
            if item.strip()
        )

    @property
    def cors_allow_origin_list(self) -> list[str]:
        """Return deduplicated CORS allowed origins preserving order."""
        seen: set[str] = set()
        origins: list[str] = []
        for raw in self.cors_allow_origins.split(","):
            normalized = _normalize_cors_origin(raw)
            if normalized and normalized not in seen:
                seen.add(normalized)
                origins.append(normalized)
        return origins or ["*"]

    @property
    def effective_deployment_mode(self) -> Literal["local", "cloud_run"]:
        """Resolve effective deployment mode; auto inspects K_SERVICE."""
        if self.deployment_mode == "auto":
            return "cloud_run" if is_cloud_run_env() else "local"
        return self.deployment_mode

    @property
    def effective_mcp_oauth_dcr_enabled(self) -> bool:
        """Disable MCP OAuth DCR by default on Cloud Run; allow locally by default."""
        if self.mcp_oauth_dcr_enabled is not None:
            return bool(self.mcp_oauth_dcr_enabled)
        if "mcp_oauth_allow_dcr" in self.model_fields_set:
            return bool(self.mcp_oauth_allow_dcr)
        return self.effective_deployment_mode != "cloud_run"

    @property
    def effective_drive_server_oauth_enabled(self) -> bool:
        """Disable server-side plaintext Drive OAuth by default on Cloud Run."""
        if self.drive_server_oauth_enabled is not None:
            return bool(self.drive_server_oauth_enabled)
        return self.effective_deployment_mode != "cloud_run"

    @property
    def effective_drive_auto_poll_enabled(self) -> bool:
        """Disable in-process Drive polling by default on Cloud Run unless explicitly set."""
        if "drive_auto_poll_enabled" in self.model_fields_set:
            return bool(self.drive_auto_poll_enabled)
        if self.effective_deployment_mode == "cloud_run":
            return False
        return bool(self.drive_auto_poll_enabled)

    @property
    def effective_wiki_storage(self) -> Literal["filesystem", "sqlite"]:
        """Store Wiki in SQLite by default on Cloud Run and filesystem locally."""
        if self.wiki_storage in ("filesystem", "sqlite"):
            return self.wiki_storage
        return "sqlite" if self.effective_deployment_mode == "cloud_run" else "filesystem"

    @property
    def effective_drive_snapshot_enabled(self) -> bool:
        """Enable Drive hidden snapshot backup/restore by default on Cloud Run."""
        if self.drive_snapshot_enabled is not None:
            return bool(self.drive_snapshot_enabled)
        return self.effective_deployment_mode == "cloud_run"

    @property
    def effective_allow_local_mirror(self) -> bool:
        """Allow local_mirror by default locally; disable by default on Cloud Run."""
        if self.allow_local_mirror is not None:
            return bool(self.allow_local_mirror)
        return not is_cloud_run_env()

    @property
    def effective_enable_api_docs(self) -> bool:
        """Enable OpenAPI docs by default locally; disable by default on Cloud Run."""
        if self.enable_api_docs is not None:
            return bool(self.enable_api_docs)
        return not is_cloud_run_env()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "knowledge.db"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def lancedb_dir(self) -> Path:
        return self.data_dir / "lancedb"

    def ensure_dirs(self) -> None:
        """Create required local storage directories if they do not exist."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        if self.effective_wiki_storage == "filesystem":
            self.wiki_dir.mkdir(parents=True, exist_ok=True)
            (self.wiki_dir / "sources").mkdir(parents=True, exist_ok=True)
            (self.wiki_dir / "entities").mkdir(parents=True, exist_ok=True)
            (self.wiki_dir / "concepts").mkdir(parents=True, exist_ok=True)
