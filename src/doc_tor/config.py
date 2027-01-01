"""Configuration settings for doc-tor."""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_DATA_DIR = Path(".doc-tor")
DEFAULT_WIKI_DIR = Path("docs")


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
    api_token: str | None = None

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

    mcp_oauth_enabled: bool = False
    mcp_oauth_client_id: str | None = None
    mcp_oauth_client_secret: str | None = None
    mcp_oauth_client_secret_sha256: str | None = None
    mcp_oauth_signing_key: str | None = None
    mcp_oauth_admin_token: str | None = None
    mcp_oauth_public_base_url: str | None = None
    mcp_oauth_allowed_redirect_uris: str = ""
    mcp_oauth_allow_dcr: bool = True
    mcp_oauth_token_ttl_seconds: int = Field(default=3600, ge=60)
    mcp_oauth_refresh_ttl_seconds: int = Field(default=30 * 86400, ge=300)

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
        self.wiki_dir.mkdir(parents=True, exist_ok=True)
        (self.wiki_dir / "sources").mkdir(parents=True, exist_ok=True)
        (self.wiki_dir / "entities").mkdir(parents=True, exist_ok=True)
        (self.wiki_dir / "concepts").mkdir(parents=True, exist_ok=True)
