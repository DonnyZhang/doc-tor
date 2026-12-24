"""LLM Wiki page and lint domain models."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from doc_tor.models.document import utc_now


class WikiPageType(StrEnum):
    """Types of pages stored in the local Markdown Wiki."""

    INDEX = "index"
    LOG = "log"
    SOURCE = "source"
    ENTITY = "entity"
    CONCEPT = "concept"


class WikiPage(BaseModel):
    """Structured representation of a Markdown Wiki page."""

    slug: str
    title: str
    page_type: WikiPageType
    frontmatter: dict[str, Any] = Field(default_factory=dict)
    body: str
    links: list[str] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utc_now)


class WikiLintIssue(BaseModel):
    """Diagnostic issue reported by the Wiki linter."""

    severity: Literal["warning", "error"]
    code: str
    page_slug: str
    message: str
