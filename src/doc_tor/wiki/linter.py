"""Comprehensive LLM Wiki governance linter (structure, provenance, freshness, tracking)."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from doc_tor.models.document import utc_now
from doc_tor.models.wiki import WikiLintCategory, WikiLintIssue, WikiPage, WikiPageType
from doc_tor.storage.database import Database
from doc_tor.storage.graph import OntologyGraphStore
from doc_tor.wiki.store import (
    WikiStore,
    _is_valid_int_rev,
    _resolve_workspace_file,
    compute_body_hash,
    slugify,
    strip_code_spans,
)

_CITATIONS_HEADING_RE = re.compile(r"^##\s+Citations\b", re.IGNORECASE | re.MULTILINE)
_CITATION_ITEM_RE = re.compile(r"^\s*(\d+)\.\s+", re.MULTILINE)
_WIKILINK_FULL_RE = re.compile(r"\[\[[^\]]+\]\]")
_MD_LINK_RE = re.compile(r"\[[^\]]*\]\([^)]*\)")
_INLINE_CIT_RE = re.compile(r"(?<!\[)\[(\d+)\](?!\[|\()")
_LOG_ENTRY_RE = re.compile(r"^\s*-\s+\*\*\[", re.MULTILINE)
_LOG_PAGES_RE = re.compile(r"pages=([^—\n]+)")
_LOG_BACKTICK_RE = re.compile(r"`([^`]+)`")
_LOG_DELETE_RE = re.compile(r"`delete_document`.*?'([^']+)'")


def _parse_iso_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _normalize_dt(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _strip_prose_for_citations(markdown: str) -> str:
    """Remove code blocks, inline code, wikilinks, and markdown links before [n] scanning."""
    text = strip_code_spans(markdown)
    text = _WIKILINK_FULL_RE.sub("", text)
    text = _MD_LINK_RE.sub("", text)
    return text


def _parse_log_metadata(wiki_store: WikiStore) -> tuple[bool, int, set[str], set[str]]:
    """Return (exists, entry_count, logged_tokens, deleted_doc_ids) from log.md."""
    log_path = wiki_store.wiki_dir / "log.md"
    if not log_path.is_file():
        return False, 0, set(), set()

    text = log_path.read_text(encoding="utf-8")
    entry_count = len(_LOG_ENTRY_RE.findall(text))
    logged_tokens: set[str] = set()
    for match in _LOG_PAGES_RE.finditer(text):
        for tok in _LOG_BACKTICK_RE.findall(match.group(1)):
            cleaned = tok.strip().removesuffix(".md").strip("/")
            if cleaned:
                logged_tokens.add(cleaned)
    # Also include backticked tokens inside legacy entries that omit `pages=`.
    for line in text.splitlines():
        if line.lstrip().startswith("- **[") and "pages=" not in line:
            for tok in _LOG_BACKTICK_RE.findall(line):
                cleaned = tok.strip().removesuffix(".md").strip("/")
                if "/" in cleaned:
                    logged_tokens.add(cleaned)

    deleted_doc_ids = {m.group(1).strip() for m in _LOG_DELETE_RE.finditer(text)}
    return True, entry_count, logged_tokens, deleted_doc_ids


class WikiLinter:
    """Validates LLM Wiki structure, provenance, freshness/sync, and change tracking."""

    def __init__(
        self,
        wiki_store: WikiStore,
        db: Database | None = None,
        graph_store: OntologyGraphStore | None = None,
        max_age_days: int = 30,
        workspace_root: Path | None = None,
    ) -> None:
        self.wiki_store = wiki_store
        self.db = db
        self.graph_store = graph_store
        self.max_age_days = max_age_days
        self.workspace_root = Path(workspace_root) if workspace_root is not None else Path.cwd()

    def _resolve_target(
        self,
        target: str,
        by_slug: dict[str, WikiPage],
        by_basename: dict[str, str],
    ) -> str | None:
        normalized = target.removesuffix(".md").strip("/")
        if normalized in by_slug:
            return normalized
        return by_basename.get(normalized.lower())

    def lint(
        self,
        max_age_days: int | None = None,
        category: WikiLintCategory | None = None,
    ) -> list[WikiLintIssue]:
        effective_max_age = max_age_days if max_age_days is not None else self.max_age_days
        now = utc_now()
        pages = self.wiki_store.list_pages()
        by_slug = {p.slug: p for p in pages}
        by_basename: dict[str, str] = {}
        for p in pages:
            by_basename.setdefault(p.slug.rsplit("/", 1)[-1].lower(), p.slug)
            by_basename.setdefault(p.title.strip().lower(), p.slug)

        raw_map: dict[str, tuple[dict[str, Any], str]] = {}
        for p in pages:
            loaded = self.wiki_store.read_raw_page(p.slug)
            if loaded is not None:
                _, raw_fm, raw_body = loaded
                raw_map[p.slug] = (raw_fm, raw_body)

        issues: list[WikiLintIssue] = []

        def emit(
            severity: str,
            rule_id: str,
            cat: WikiLintCategory,
            code: str,
            page_slug: str,
            message: str,
            suggestion: str = "",
        ) -> None:
            issues.append(
                WikiLintIssue(
                    severity="error" if severity == "error" else "warning",
                    rule_id=rule_id,
                    category=cat,
                    code=code,
                    page_slug=page_slug,
                    message=message,
                    suggestion=suggestion,
                )
            )

        incoming_counts: dict[str, int] = {p.slug: 0 for p in pages}
        outgoing_counts: dict[str, int] = {p.slug: 0 for p in pages}
        source_doc_bindings: dict[str, list[str]] = {}
        bound_entity_ids: set[str] = set()

        log_exists, log_entries, logged_tokens, deleted_doc_ids = _parse_log_metadata(
            self.wiki_store
        )
        db_docs_list = self.db.list_documents() if self.db is not None else []
        db_docs_by_id = {d.id: d for d in db_docs_list}

        for page in pages:
            raw_fm, raw_body = raw_map.get(page.slug, ({}, page.body))

            # --- STRUCTURE ---
            # STRUCT001: Missing or invalid frontmatter title/type
            for key in ("title", "type"):
                val = raw_fm.get(key)
                if not isinstance(val, str) or not val.strip():
                    emit(
                        "error",
                        "STRUCT001",
                        WikiLintCategory.STRUCTURE,
                        "missing_frontmatter",
                        page.slug,
                        f"Missing required frontmatter key '{key}'.",
                        f"Add '{key}' to YAML frontmatter or run doc-tor wiki stamp {page.slug}.",
                    )
            raw_type_val = raw_fm.get("type")
            if isinstance(raw_type_val, str) and raw_type_val.strip():
                try:
                    WikiPageType(raw_type_val.strip().lower())
                except ValueError:
                    emit(
                        "error",
                        "STRUCT001",
                        WikiLintCategory.STRUCTURE,
                        "missing_frontmatter",
                        page.slug,
                        f"Invalid frontmatter type '{raw_type_val}'.",
                        "Use one of: index, schema, log, source, entity, concept.",
                    )

            # STRUCT002: Broken wikilinks + link graph counts
            body_source_slugs: set[str] = set()
            for target in page.links:
                resolved = self._resolve_target(target, by_slug, by_basename)
                if resolved is None:
                    emit(
                        "error",
                        "STRUCT002",
                        WikiLintCategory.STRUCTURE,
                        "broken_link",
                        page.slug,
                        f"Broken wikilink '[[{target}]]'.",
                        "Fix the link target or create the referenced Wiki page.",
                    )
                elif resolved != page.slug:
                    outgoing_counts[page.slug] = outgoing_counts.get(page.slug, 0) + 1
                    if page.page_type not in {WikiPageType.INDEX, WikiPageType.LOG}:
                        incoming_counts[resolved] = incoming_counts.get(resolved, 0) + 1
                    if by_slug[resolved].page_type == WikiPageType.SOURCE:
                        body_source_slugs.add(resolved)

            # --- CHANGE TRACKING (per-page) ---
            if page.page_type != WikiPageType.LOG:
                # CHG002: Untracked direct body modification
                recorded_hash = raw_fm.get("body_hash")
                if isinstance(recorded_hash, str) and recorded_hash.strip():
                    actual_hash = compute_body_hash(raw_body)
                    if actual_hash != recorded_hash.strip():
                        emit(
                            "error",
                            "CHG002",
                            WikiLintCategory.CHANGE_TRACKING,
                            "untracked_body_modification",
                            page.slug,
                            f"Body hash mismatch (recorded={recorded_hash}, actual={actual_hash}).",
                            f'Run: doc-tor wiki stamp {page.slug} --note "describe changes"',
                        )

            if page.page_type in {
                WikiPageType.SOURCE,
                WikiPageType.ENTITY,
                WikiPageType.CONCEPT,
                WikiPageType.SCHEMA,
            }:
                # CHG001: Missing required change-tracking metadata
                missing_fields: list[str] = []
                if not raw_fm.get("created_at"):
                    missing_fields.append("created_at")
                if not raw_fm.get("updated_at"):
                    missing_fields.append("updated_at")
                if not _is_valid_int_rev(raw_fm.get("revision")):
                    missing_fields.append("revision")
                if not isinstance(raw_fm.get("body_hash"), str) or not str(
                    raw_fm.get("body_hash", "")
                ).strip():
                    missing_fields.append("body_hash")
                changelog = raw_fm.get("changelog")
                if not isinstance(changelog, list) or len(changelog) == 0:
                    missing_fields.append("changelog")
                if missing_fields:
                    emit(
                        "error",
                        "CHG001",
                        WikiLintCategory.CHANGE_TRACKING,
                        "missing_change_tracking",
                        page.slug,
                        f"Missing change-tracking field(s): {', '.join(missing_fields)}.",
                        f'Run: doc-tor wiki stamp {page.slug} --note "baseline tracking"',
                    )

                # CHG003: Invalid timestamps or changelog sequence
                created_dt = _parse_iso_dt(raw_fm.get("created_at"))
                updated_dt = _parse_iso_dt(raw_fm.get("updated_at"))
                if created_dt and updated_dt and created_dt > updated_dt:
                    emit(
                        "warning",
                        "CHG003",
                        WikiLintCategory.CHANGE_TRACKING,
                        "invalid_changelog_sequence",
                        page.slug,
                        "Frontmatter created_at is later than updated_at.",
                        f'Run: doc-tor wiki stamp {page.slug} --note "fix timestamps"',
                    )
                if isinstance(changelog, list) and changelog:
                    prev_rev_num = 0
                    seq_error: str | None = None
                    for item in changelog:
                        if not isinstance(item, dict):
                            seq_error = "Changelog entry must be a mapping."
                            break
                        rev = item.get("rev")
                        if not _is_valid_int_rev(rev) or int(rev) <= prev_rev_num:
                            seq_error = "Changelog revisions must be strictly increasing integers."
                            break
                        prev_rev_num = int(rev)
                        if not item.get("at") or not item.get("note"):
                            seq_error = "Each changelog entry must include 'at' and 'note'."
                            break
                    if (
                        seq_error is None
                        and _is_valid_int_rev(raw_fm.get("revision"))
                        and prev_rev_num != int(raw_fm["revision"])
                    ):
                        seq_error = (
                            f"Latest changelog rev ({prev_rev_num}) does not match "
                            f"frontmatter revision ({raw_fm['revision']})."
                        )
                    if seq_error is not None:
                        emit(
                            "warning",
                            "CHG003",
                            WikiLintCategory.CHANGE_TRACKING,
                            "invalid_changelog_sequence",
                            page.slug,
                            seq_error,
                            "Restore monotonic rev entries or recompile/stamp the page.",
                        )

            # --- PROVENANCE & SYNC (content pages) ---
            origin = str(raw_fm.get("origin", "")).strip()
            sources_field = raw_fm.get("sources")
            sources_list = sources_field if isinstance(sources_field, list) else None

            if page.page_type == WikiPageType.SOURCE:
                doc_id = str(raw_fm.get("doc_id", "")).strip()
                source_ref = str(raw_fm.get("source_ref", "")).strip()
                content_hash = str(raw_fm.get("content_hash", "")).strip()

                # PROV001: SOURCE requires doc_id and source_ref
                if not doc_id or not source_ref:
                    missing = [
                        k for k, v in (("doc_id", doc_id), ("source_ref", source_ref)) if not v
                    ]
                    emit(
                        "error",
                        "PROV001",
                        WikiLintCategory.PROVENANCE,
                        "missing_provenance",
                        page.slug,
                        f"Source page missing required provenance key(s): {', '.join(missing)}.",
                        "Recompile via doc-tor wiki build or add doc_id and source_ref.",
                    )

                if doc_id:
                    source_doc_bindings.setdefault(doc_id, []).append(page.slug)

                # PROV003: SOURCE missing content_hash
                if not content_hash:
                    emit(
                        "warning",
                        "PROV003",
                        WikiLintCategory.PROVENANCE,
                        "missing_source_hash",
                        page.slug,
                        "Source page is missing content_hash fingerprint.",
                        "Recompile via doc-tor wiki build to record the source SHA-256 hash.",
                    )

                # SYNC001 & SYNC004: compare against DB document
                if self.db is not None and doc_id:
                    doc = db_docs_by_id.get(doc_id)
                    if doc is not None:
                        if content_hash and content_hash != doc.content_hash:
                            emit(
                                "error",
                                "SYNC001",
                                WikiLintCategory.FRESHNESS,
                                "stale_source_hash",
                                page.slug,
                                f"Source content_hash is stale vs DB document '{doc_id}'.",
                                "Run doc-tor wiki build to refresh this source page.",
                            )
                    elif origin != "manual" and (
                        len(db_docs_by_id) > 0 or doc_id in deleted_doc_ids
                    ):
                        emit(
                            "warning",
                            "SYNC004",
                            WikiLintCategory.FRESHNESS,
                            "orphaned_source_page",
                            page.slug,
                            f"Backing document '{doc_id}' is no longer in the knowledge base.",
                            "Remove the obsolete source page or re-ingest the document.",
                        )

            elif page.page_type in {WikiPageType.ENTITY, WikiPageType.CONCEPT}:
                if page.page_type == WikiPageType.ENTITY:
                    entity_id = str(raw_fm.get("entity_id", "")).strip()
                    if entity_id:
                        bound_entity_ids.add(entity_id)

                    # PROV001: ENTITY requires sources unless origin == manual
                    if (not sources_list) and origin != "manual":
                        emit(
                            "error",
                            "PROV001",
                            WikiLintCategory.PROVENANCE,
                            "missing_provenance",
                            page.slug,
                            "Entity page has no 'sources' declared and origin is not 'manual'.",
                            "Recompile via doc-tor wiki build or set origin: manual.",
                        )

                    # SYNC003: Check entity updated_at vs Wiki page updated_at
                    if self.graph_store is not None and entity_id:
                        ent = self.graph_store.get_entity(entity_id)
                        if ent is not None and _normalize_dt(ent.updated_at) > (
                            _normalize_dt(page.updated_at) + timedelta(seconds=1)
                        ):
                            emit(
                                "warning",
                                "SYNC003",
                                WikiLintCategory.FRESHNESS,
                                "outdated_entity_page",
                                page.slug,
                                f"Entity '{ent.name}' was updated more recently than Wiki page.",
                                "Run doc-tor wiki build to recompile the entity page.",
                            )
                else:
                    # PROV001: CONCEPT requires origin and non-empty sources list
                    if not origin or not sources_list:
                        emit(
                            "error",
                            "PROV001",
                            WikiLintCategory.PROVENANCE,
                            "missing_provenance",
                            page.slug,
                            "Concept page must declare 'origin' and a non-empty 'sources' list.",
                            "Add origin (manual/rag) and sources entries with content_hash.",
                        )

                # Validate each sources entry (PROV002, PROV003, SYNC001, SYNC007)
                declared_source_slugs: set[str] = set()
                if sources_list:
                    for entry in sources_list:
                        if not isinstance(entry, dict):
                            emit(
                                "error",
                                "PROV002",
                                WikiLintCategory.PROVENANCE,
                                "unverified_source_ref",
                                page.slug,
                                "Entry in 'sources' must be a mapping with slug, path, or doc_id.",
                                "Format each source entry as {slug/path/doc_id, content_hash}.",
                            )
                            continue
                        src_slug = str(entry.get("slug", "")).strip()
                        src_path = str(entry.get("path", "")).strip()
                        src_doc_id = str(entry.get("doc_id", "")).strip()
                        src_hash = str(entry.get("content_hash", "")).strip()

                        if not (src_slug or src_path or src_doc_id):
                            emit(
                                "error",
                                "PROV002",
                                WikiLintCategory.PROVENANCE,
                                "unverified_source_ref",
                                page.slug,
                                "Source entry lacks slug, path, and doc_id.",
                                "Specify at least one verifiable reference (slug, path, doc_id).",
                            )
                            continue

                        if src_slug:
                            declared_source_slugs.add(src_slug)
                            src_page = by_slug.get(src_slug)
                            if src_page is None:
                                emit(
                                    "error",
                                    "PROV002",
                                    WikiLintCategory.PROVENANCE,
                                    "unverified_source_ref",
                                    page.slug,
                                    f"Declared source slug '{src_slug}' does not exist.",
                                    "Update sources[].slug or recompile the missing source page.",
                                )
                            else:
                                upstream_hash = str(
                                    src_page.frontmatter.get("content_hash", "")
                                ).strip()
                                if src_hash and upstream_hash and src_hash != upstream_hash:
                                    emit(
                                        "error",
                                        "SYNC001",
                                        WikiLintCategory.FRESHNESS,
                                        "stale_source_hash",
                                        page.slug,
                                        f"Recorded hash for '{src_slug}' differs from source page.",
                                        f"Run doc-tor wiki build or doc-tor wiki stamp {page.slug}",
                                    )
                                # SYNC007: Page older than declared upstream source page
                                if (
                                    _normalize_dt(page.updated_at) + timedelta(seconds=1)
                                    < _normalize_dt(src_page.updated_at)
                                ):
                                    emit(
                                        "warning",
                                        "SYNC007",
                                        WikiLintCategory.FRESHNESS,
                                        "older_than_upstream",
                                        page.slug,
                                        f"Page is older than upstream source '{src_slug}'.",
                                        f"Review against '{src_slug}' and stamp/recompile.",
                                    )

                        if src_path:
                            ws_file = _resolve_workspace_file(src_path, self.workspace_root)
                            if ws_file is None:
                                emit(
                                    "error",
                                    "PROV002",
                                    WikiLintCategory.PROVENANCE,
                                    "unverified_source_ref",
                                    page.slug,
                                    f"Declared source file path '{src_path}' does not exist.",
                                    "Fix sources[].path to point to an existing file.",
                                )
                            elif src_hash:
                                disk_hash = hashlib.sha256(ws_file.read_bytes()).hexdigest()
                                if disk_hash != src_hash:
                                    emit(
                                        "error",
                                        "SYNC001",
                                        WikiLintCategory.FRESHNESS,
                                        "stale_source_hash",
                                        page.slug,
                                        f"Referenced file '{src_path}' changed since last stamp.",
                                        f'Run: doc-tor wiki stamp {page.slug} --note "sync"',
                                    )

                        if src_doc_id and not src_slug and not src_path and (
                            self.db is not None and len(db_docs_by_id) > 0
                            and src_doc_id not in db_docs_by_id
                        ):
                            emit(
                                "error",
                                "PROV002",
                                WikiLintCategory.PROVENANCE,
                                "unverified_source_ref",
                                page.slug,
                                f"Declared source doc_id '{src_doc_id}' not found in DB.",
                                "Remove obsolete reference or re-ingest the document.",
                            )

                        if (
                            (not src_slug or src_slug not in by_slug)
                            and src_doc_id
                            and src_hash
                            and src_doc_id in db_docs_by_id
                            and db_docs_by_id[src_doc_id].content_hash != src_hash
                        ):
                            emit(
                                "error",
                                "SYNC001",
                                WikiLintCategory.FRESHNESS,
                                "stale_source_hash",
                                page.slug,
                                f"Recorded hash for doc_id '{src_doc_id}' is stale vs DB.",
                                f"Run doc-tor wiki build or doc-tor wiki stamp {page.slug}.",
                            )

                        if not src_hash:
                            emit(
                                "warning",
                                "PROV003",
                                WikiLintCategory.PROVENANCE,
                                "missing_source_hash",
                                page.slug,
                                "An entry in 'sources' is missing content_hash.",
                                f"Run doc-tor wiki stamp {page.slug} --note 'refresh hashes'.",
                            )

                # PROV005: Frontmatter sources slugs vs body source wikilinks
                if declared_source_slugs or body_source_slugs:
                    diff = declared_source_slugs.symmetric_difference(body_source_slugs)
                    if diff:
                        missing_in_fm = sorted(body_source_slugs - declared_source_slugs)
                        missing_in_body = sorted(declared_source_slugs - body_source_slugs)
                        parts: list[str] = []
                        if missing_in_fm:
                            parts.append(f"in body only: {', '.join(missing_in_fm)}")
                        if missing_in_body:
                            parts.append(f"in frontmatter only: {', '.join(missing_in_body)}")
                        emit(
                            "warning",
                            "PROV005",
                            WikiLintCategory.PROVENANCE,
                            "provenance_link_mismatch",
                            page.slug,
                            f"Mismatch between frontmatter sources and body links ({'; '.join(parts)}).",  # noqa: E501
                            "Keep frontmatter sources[].slug aligned with body [[sources/...]].",
                        )

                # PROV004: Inline [n] citations on CONCEPT pages
                if page.page_type == WikiPageType.CONCEPT:
                    cit_split = _CITATIONS_HEADING_RE.split(raw_body, maxsplit=1)
                    prose_part = cit_split[0]
                    citations_section = cit_split[1] if len(cit_split) > 1 else ""
                    numbered_items = [
                        int(m.group(1)) for m in _CITATION_ITEM_RE.finditer(citations_section)
                    ]
                    if numbered_items:
                        valid_count = max(numbered_items)
                    elif isinstance(raw_fm.get("citation_count"), int):
                        valid_count = int(raw_fm["citation_count"])
                    else:
                        valid_count = len(sources_list) if sources_list else 0

                    if origin == "rag" and valid_count == 0:
                        emit(
                            "error",
                            "PROV004",
                            WikiLintCategory.PROVENANCE,
                            "unmatched_inline_citation",
                            page.slug,
                            "RAG concept note has no citations recorded.",
                            "Ensure save_rag_note includes Citations and sources.",
                        )

                    cleaned_prose = _strip_prose_for_citations(prose_part)
                    for match in _INLINE_CIT_RE.finditer(cleaned_prose):
                        cit_num = int(match.group(1))
                        if cit_num < 1 or cit_num > valid_count:
                            emit(
                                "error",
                                "PROV004",
                                WikiLintCategory.PROVENANCE,
                                "unmatched_inline_citation",
                                page.slug,
                                f"Inline citation [{cit_num}] out of range (1..{valid_count}).",
                                "Add the matching citation item under ## Citations or fix [n].",
                            )

            # SYNC006: TTL staleness on content pages
            if page.page_type in {
                WikiPageType.SOURCE,
                WikiPageType.ENTITY,
                WikiPageType.CONCEPT,
            } and (now - _normalize_dt(page.updated_at)) > timedelta(days=effective_max_age):
                emit(
                    "warning",
                    "SYNC006",
                    WikiLintCategory.FRESHNESS,
                    "stale_page_ttl",
                    page.slug,
                    f"Page has not been updated in more than {effective_max_age} day(s).",
                    f'Review accuracy and run: doc-tor wiki stamp {page.slug} --note "reviewed"',
                )

            # CHG005: Content page missing from log.md
            if (
                page.page_type in {WikiPageType.SOURCE, WikiPageType.ENTITY, WikiPageType.CONCEPT}
                and log_exists
                and page.slug not in logged_tokens
            ):
                emit(
                    "warning",
                    "CHG005",
                    WikiLintCategory.CHANGE_TRACKING,
                    "unlogged_page_change",
                    page.slug,
                    "Page has no recorded entry in log.md.",
                    f'Run: doc-tor wiki stamp {page.slug} --note "record in activity log"',
                )

        # --- CROSS-PAGE CHECKS ---
        # PROV006: Duplicate source doc_id bindings
        for doc_id, slugs in source_doc_bindings.items():
            if len(slugs) > 1:
                for slug in slugs:
                    emit(
                        "error",
                        "PROV006",
                        WikiLintCategory.PROVENANCE,
                        "duplicate_source_binding",
                        slug,
                        f"Multiple source pages bind doc_id '{doc_id}': {', '.join(slugs)}.",
                        "Deduplicate source pages so each doc_id maps to one source page.",
                    )

        # STRUCT003: Orphan page check
        for page in pages:
            if page.page_type in {WikiPageType.SOURCE, WikiPageType.ENTITY}:
                if incoming_counts.get(page.slug, 0) == 0:
                    emit(
                        "warning",
                        "STRUCT003",
                        WikiLintCategory.STRUCTURE,
                        "orphan_page",
                        page.slug,
                        "Page has no incoming links from other non-index/log pages.",
                        "Link this page from a related source, entity, concept, or schema page.",
                    )
            elif page.page_type == WikiPageType.CONCEPT and (
                incoming_counts.get(page.slug, 0) == 0 and outgoing_counts.get(page.slug, 0) == 0
            ):
                emit(
                    "warning",
                    "STRUCT003",
                    WikiLintCategory.STRUCTURE,
                    "orphan_page",
                    page.slug,
                    "Concept page has neither incoming nor valid outgoing links.",
                    "Link this concept note to related sources, entities, or schema pages.",
                )

        # SYNC002: Uncompiled DB documents / ontology entities
        if self.db is not None:
            for doc in db_docs_list:
                if doc.id not in source_doc_bindings:
                    emit(
                        "warning",
                        "SYNC002",
                        WikiLintCategory.FRESHNESS,
                        "uncompiled_record",
                        "index",
                        f"Document '{doc.title}' ({doc.id}) has not been compiled to Wiki.",
                        "Run doc-tor wiki build to compile all documents.",
                    )
        if self.graph_store is not None:
            for ent in self.graph_store.list_entities():
                ent_slug = f"entities/{slugify(ent.name)}"
                if ent.id not in bound_entity_ids and ent_slug not in by_slug:
                    emit(
                        "warning",
                        "SYNC002",
                        WikiLintCategory.FRESHNESS,
                        "uncompiled_record",
                        "index",
                        f"Entity '{ent.name}' ({ent.id}) has not been compiled to Wiki.",
                        "Run doc-tor wiki build to compile all ontology entities.",
                    )

        # SYNC005: index.md missing or out of sync
        index_page = by_slug.get("index")
        if index_page is None:
            emit(
                "warning",
                "SYNC005",
                WikiLintCategory.FRESHNESS,
                "index_out_of_sync",
                "index",
                "Wiki index.md is missing.",
                "Run doc-tor wiki build to regenerate index.md.",
            )
        else:
            indexed_slugs = {
                resolved
                for target in index_page.links
                if (resolved := self._resolve_target(target, by_slug, by_basename)) is not None
            }
            for page in pages:
                if (
                    page.page_type
                    in {WikiPageType.SOURCE, WikiPageType.ENTITY, WikiPageType.CONCEPT}
                    and page.slug not in indexed_slugs
                ):
                    emit(
                        "warning",
                        "SYNC005",
                        WikiLintCategory.FRESHNESS,
                        "index_out_of_sync",
                        page.slug,
                        f"Page '{page.slug}' is not listed in index.md.",
                        "Run doc-tor wiki build to refresh index.md.",
                    )

        # CHG004: log.md missing or empty
        if not log_exists or log_entries == 0:
            emit(
                "error",
                "CHG004",
                WikiLintCategory.CHANGE_TRACKING,
                "missing_activity_log",
                "log",
                "Activity log log.md is missing or has no recorded entries.",
                "Run doc-tor init or doc-tor wiki build to initialize log.md.",
            )

        if category is not None:
            return [i for i in issues if i.category == category]
        return issues
