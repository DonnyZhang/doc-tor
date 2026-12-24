"""Configuration settings for doc-tor."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_prefix="DOC_TOR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default=Path(".doc-tor"))
    chunk_size: int = Field(default=800, ge=64)
    chunk_overlap: int = Field(default=120, ge=0)
    vector_backend: Literal["sqlite", "lancedb"] = "sqlite"

    llm_provider: Literal["auto", "openai", "local"] = "auto"
    llm_base_url: str = DEFAULT_OPENAI_BASE_URL
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"

    embedding_provider: Literal["auto", "openai", "local"] = "auto"
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = Field(default=256, ge=16)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "knowledge.db"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def wiki_dir(self) -> Path:
        return self.data_dir / "wiki"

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
