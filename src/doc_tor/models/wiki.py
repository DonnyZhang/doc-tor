"""LLM Wiki page and lint domain models."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from doc_tor.models.document import utc_now


class WikiPageType(StrEnum):
    """Types of pages stored in the local Markdown Wiki."""

    INDEX = "index"
    SCHEMA = "schema"
    LOG = "log"
    SOURCE = "source"
    ENTITY = "entity"
    CONCEPT = "concept"


class WikiLintCategory(StrEnum):
    """Categories of LLM Wiki governance lint rules."""

    STRUCTURE = "structure"
    PROVENANCE = "provenance"
    FRESHNESS = "freshness"
    CHANGE_TRACKING = "change_tracking"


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
    rule_id: str
    category: WikiLintCategory
    code: str
    page_slug: str
    message: str
    suggestion: str = ""
