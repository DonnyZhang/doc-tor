"""Local Obsidian-compatible Markdown Wiki store with YAML frontmatter and wikilinks."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path

import yaml

from doc_tor.ingestion.converter import extract_frontmatter
from doc_tor.models.document import utc_now
from doc_tor.models.wiki import WikiPage, WikiPageType

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
_SLUG_STRIP_RE = re.compile(r"[^\w\u4e00-\u9fff\-]+", re.UNICODE)
_MULTI_DASH_RE = re.compile(r"-{2,}")


def slugify(text: str) -> str:
    """Create a filesystem-safe slug supporting both ASCII and Unicode/CJK titles."""
    cleaned = text.strip().lower().replace(" ", "-").replace("_", "-")
    cleaned = _SLUG_STRIP_RE.sub("-", cleaned)
    cleaned = _MULTI_DASH_RE.sub("-", cleaned).strip("-")
    if not cleaned:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
        return f"page-{digest}"
    return cleaned[:80].rstrip("-")


def extract_wikilinks(markdown: str) -> list[str]:
    """Return unique wikilink targets found in Markdown content."""
    links: list[str] = []
    seen: set[str] = set()
    for match in _WIKILINK_RE.finditer(markdown):
        target = match.group(1).strip()
        if target and target not in seen:
            seen.add(target)
            links.append(target)
    return links


class WikiStore:
    """Manages Markdown Wiki pages, index.md, and append-only log.md on disk."""

    def __init__(self, wiki_dir: Path) -> None:
        self.wiki_dir = Path(wiki_dir)
        self.wiki_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("sources", "entities", "concepts"):
            (self.wiki_dir / sub).mkdir(parents=True, exist_ok=True)

    def _page_path(self, slug: str) -> Path:
        clean = slug.removesuffix(".md").strip("/")
        return self.wiki_dir / f"{clean}.md"

    def write_page(self, page: WikiPage) -> Path:
        path = self._page_path(page.slug)
        path.parent.mkdir(parents=True, exist_ok=True)

        fm = {
            "title": page.title,
            "type": page.page_type.value,
            "updated_at": page.updated_at.isoformat(),
            **page.frontmatter,
        }
        yaml_block = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()
        content = f"---\n{yaml_block}\n---\n\n{page.body.strip()}\n"
        path.write_text(content, encoding="utf-8")
        return path

    def read_page(self, slug: str) -> WikiPage | None:
        path = self._page_path(slug)
        if not path.is_file():
            return None
        raw = path.read_text(encoding="utf-8")
        body, fm = extract_frontmatter(raw)
        rel_slug = path.relative_to(self.wiki_dir).with_suffix("").as_posix()

        raw_type = str(fm.get("type", "")).lower()
        try:
            page_type = WikiPageType(raw_type)
        except ValueError:
            if rel_slug == "index":
                page_type = WikiPageType.INDEX
            elif rel_slug == "log":
                page_type = WikiPageType.LOG
            elif rel_slug.startswith("sources/"):
                page_type = WikiPageType.SOURCE
            elif rel_slug.startswith("entities/"):
                page_type = WikiPageType.ENTITY
            else:
                page_type = WikiPageType.CONCEPT

        title = str(fm.get("title") or path.stem)
        updated_raw = fm.get("updated_at")
        if isinstance(updated_raw, str):
            try:
                updated_at = datetime.fromisoformat(updated_raw)
            except ValueError:
                updated_at = utc_now()
        else:
            updated_at = utc_now()

        return WikiPage(
            slug=rel_slug,
            title=title,
            page_type=page_type,
            frontmatter=fm,
            body=body.strip(),
            links=extract_wikilinks(body),
            updated_at=updated_at,
        )

    def list_pages(self) -> list[WikiPage]:
        pages: list[WikiPage] = []
        for path in sorted(self.wiki_dir.rglob("*.md")):
            slug = path.relative_to(self.wiki_dir).with_suffix("").as_posix()
            page = self.read_page(slug)
            if page is not None:
                pages.append(page)
        return pages

    def append_log(self, action: str, summary: str) -> Path:
        log_path = self.wiki_dir / "log.md"
        if not log_path.exists():
            self.write_page(
                WikiPage(
                    slug="log",
                    title="Wiki Activity Log",
                    page_type=WikiPageType.LOG,
                    body="# Wiki Activity Log\n",
                )
            )
        timestamp = utc_now().strftime("%Y-%m-%d %H:%M:%S UTC")
        entry = f"\n- **[{timestamp}] `{action}`** — {summary}\n"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(entry)
        return log_path

    def rebuild_index(self, pages: list[WikiPage] | None = None) -> WikiPage:
        all_pages = pages if pages is not None else self.list_pages()
        groups: dict[WikiPageType, list[WikiPage]] = {
            WikiPageType.SOURCE: [],
            WikiPageType.ENTITY: [],
            WikiPageType.CONCEPT: [],
        }
        for page in all_pages:
            if page.page_type in groups:
                groups[page.page_type].append(page)

        lines = [
            "# Knowledge Base Wiki",
            "",
            "Auto-compiled Markdown index linking ingested sources, ontology entities, "
            "and synthesized concept notes.",
            "",
        ]
        section_titles = [
            (WikiPageType.SOURCE, "Sources"),
            (WikiPageType.ENTITY, "Entities"),
            (WikiPageType.CONCEPT, "Concepts"),
        ]
        for ptype, heading in section_titles:
            lines.append(f"## {heading}")
            lines.append("")
            items = sorted(groups[ptype], key=lambda p: p.title.lower())
            if not items:
                lines.append("_None yet._")
            else:
                for p in items:
                    lines.append(f"- [[{p.slug}|{p.title}]]")
            lines.append("")

        lines.append("## Operations")
        lines.append("")
        lines.append("- [[log|Wiki Activity Log]]")

        index_page = WikiPage(
            slug="index",
            title="Knowledge Base Wiki",
            page_type=WikiPageType.INDEX,
            body="\n".join(lines),
            links=extract_wikilinks("\n".join(lines)),
            updated_at=utc_now(),
        )
        self.write_page(index_page)
        return index_page

    def ensure_initialized(self) -> None:
        if not (self.wiki_dir / "index.md").exists():
            self.rebuild_index([])
        if not (self.wiki_dir / "log.md").exists():
            self.append_log("init", "Initialized doc-tor LLM Wiki.")
