"""Local Obsidian-compatible Markdown Wiki store with change tracking and governance."""

from __future__ import annotations

import hashlib
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml

from doc_tor.ingestion.converter import extract_frontmatter
from doc_tor.models.document import utc_now
from doc_tor.models.wiki import WikiPage, WikiPageType
from doc_tor.storage.database import normalize_and_validate_wiki_slug

if TYPE_CHECKING:
    from doc_tor.storage.database import Database

_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
_SLUG_STRIP_RE = re.compile(r"[^\w\u4e00-\u9fff\-]+", re.UNICODE)
_MULTI_DASH_RE = re.compile(r"-{2,}")

_TRACKING_KEYS = frozenset(
    {
        "title",
        "type",
        "created_at",
        "updated_at",
        "revision",
        "body_hash",
        "updated_by",
        "changelog",
    }
)
_MAX_CHANGELOG_ENTRIES = 20
_WIKI_SEEDED_ONLY_META_KEY = "wiki_seeded_from_fs_only"
_DEFAULT_SYSTEM_SLUGS = frozenset({"index", "schema", "log"})

DEFAULT_SCHEMA_MARKDOWN = """# LLM Wiki Governance & Lint Schema

本文件定义 `docs/` LLM Wiki 的目录规范、元数据契约、治理规则与 Lint 检查清单，用于避免：

- **出处混乱（Provenance）**：无来源、失效引用、正文引用编号与出处列表不一致、重复绑定。
- **更新不及时（Freshness / Sync）**：上游文档或代码哈希变化未同步、索引过期、页面超期未复核。
- **缺少变更跟踪（Change Tracking）**：直接改写正文未更新版本号与哈希、缺少变更记录或活动日志。

## 目录结构

| 路径 | 页面类型 (`type`) | 说明 |
| --- | --- | --- |
| `docs/index.md` | `index` | Wiki 总索引（由 `WikiStore.rebuild_index()` 维护） |
| `docs/schema.md` | `schema` | 本治理规范与 Lint 规则契约 |
| `docs/log.md` | `log` | 只追加活动日志（不使用 `[[wikilink]]`，避免删除历史页面产生断链） |
| `docs/sources/*.md` | `source` | 与知识库文档 1:1 对应的来源摘要页 |
| `docs/entities/*.md` | `entity` | 与本体图谱实体对应的实体百科页 |
| `docs/concepts/*.md` | `concept` | 手工维护或由 RAG 问答沉淀的概念与架构文档 |

## Frontmatter 契约

除 `log` 页面外，所有页面均由 `WikiStore` 自动维护以下变更跟踪字段：

- `title`：页面标题
- `type`：`index` / `schema` / `log` / `source` / `entity` / `concept`
- `created_at`：首次创建 ISO-8601 UTC 时间戳
- `updated_at`：最近一次变更 ISO-8601 UTC 时间戳
- `revision`：从 `1` 开始单调递增的整数版本号
- `body_hash`：归一化正文 SHA-256 前 16 位指纹
- `updated_by`：最近变更执行者（如 `doc-tor/compiler`、`doc-tor/rag`、`manual`）
- `changelog`：最近 20 条变更记录（`rev`、`at`、`by`、`note`、`body_hash`）

### 出处字段约定

- `source` 页：`origin: ingested`、`doc_id`、`source_ref`、`format`、`content_hash`
- `entity` 页：`origin: compiled | manual`、`entity_id`、`entity_type`、`sources`
- `concept` 页：`origin: manual | rag`、`sources`（含 `slug`/`path`/`doc_id` 与 `content_hash`）

## 日常维护工作流

1. 自动编译变更：`doc-tor wiki build`
2. 手工修改任意页面后盖章登记变更：
   `doc-tor wiki stamp <slug> --note "更新说明" --actor "your-name"`
3. 批量修复并刷新哈希：`doc-tor wiki stamp --all --note "sync hashes"`
4. 运行治理检查：`doc-tor wiki lint --strict`
5. 按类别检查：`doc-tor wiki lint --category provenance`

## Lint 规则清单

### Structure (`structure`)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `STRUCT001` | `missing_frontmatter` | error | 缺少 `title` / `type` 或 `type` 非法 |
| `STRUCT002` | `broken_link` | error | 正文 `[[wikilink]]` 指向不存在的页面 |
| `STRUCT003` | `orphan_page` | warning | `source`/`entity` 无入链，或 `concept` 无入链且无出链 |

### Provenance (`provenance` — 防出处混乱)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `PROV001` | `missing_provenance` | error | 缺少必填来源声明（`doc_id`/`source_ref`/`sources`） |
| `PROV002` | `unverified_source_ref` | error | `sources` 中的 `slug`/`path`/`doc_id` 无法核验 |
| `PROV003` | `missing_source_hash` | warning | `source` 页或 `sources` 条目缺少 `content_hash` |
| `PROV004` | `unmatched_inline_citation` | error | 正文引用 `[n]` 越界或 RAG 页缺少引用列表 |
| `PROV005` | `provenance_link_mismatch` | warning | `sources` 声明与正文来源 wikilink 不一致 |
| `PROV006` | `duplicate_source_binding` | error | 多个 `source` 页重复绑定同一 `doc_id` |

### Freshness / Sync (`freshness` — 防更新不及时)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `SYNC001` | `stale_source_hash` | error | 上游文档或本地文件哈希已变，页面未同步 |
| `SYNC002` | `uncompiled_record` | warning | 数据库中存在未编译为 Wiki 的文档或实体 |
| `SYNC003` | `outdated_entity_page` | warning | 本体实体更新时间晚于 `entity` 页面 |
| `SYNC004` | `orphaned_source_page` | warning | 来源文档已删除，但 `source` 页面仍保留 |
| `SYNC005` | `index_out_of_sync` | warning | `index.md` 缺失或未收录全部内容页面 |
| `SYNC006` | `stale_page_ttl` | warning | 内容页超过 `DOC_TOR_WIKI_STALE_DAYS`（默认30天） |
| `SYNC007` | `older_than_upstream` | warning | 实体/概念页更新时间早于引用的上游 `source` 页 |

### Change Tracking (`change_tracking` — 防缺少变更跟踪)

| Rule ID | Code | Severity | 说明 |
| --- | --- | --- | --- |
| `CHG001` | `missing_change_tracking` | error | 缺少时间/版本/`body_hash`/`changelog` 字段 |
| `CHG002` | `untracked_body_modification` | error | 正文与 `body_hash` 不一致（未登记改动） |
| `CHG003` | `invalid_changelog_sequence` | warning | 时间戳倒序或 `changelog` 版本未递增 |
| `CHG004` | `missing_activity_log` | error | `log.md` 缺失或无活动记录 |
| `CHG005` | `unlogged_page_change` | warning | 内容页未在 `log.md` 留下活动记录 |

返回索引：[[index|Knowledge Base Wiki]]
"""


def slugify(text: str) -> str:
    """Create a filesystem-safe slug supporting both ASCII and Unicode/CJK titles."""
    cleaned = text.strip().lower().replace(" ", "-").replace("_", "-")
    cleaned = _SLUG_STRIP_RE.sub("-", cleaned)
    cleaned = _MULTI_DASH_RE.sub("-", cleaned).strip("-")
    if not cleaned:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
        return f"page-{digest}"
    return cleaned[:80].rstrip("-")


def compute_body_hash(body: str) -> str:
    """Compute normalized SHA-256 fingerprint (16 hex chars) for a Markdown page body."""
    normalized = body.replace("\r\n", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def strip_code_spans(markdown: str) -> str:
    """Remove fenced code blocks and inline code spans before link/citation parsing."""
    without_fences = _FENCED_CODE_RE.sub("", markdown)
    return _INLINE_CODE_RE.sub("", without_fences)


def extract_wikilinks(markdown: str) -> list[str]:
    """Return unique wikilink targets found in Markdown prose (ignoring code blocks)."""
    prose = strip_code_spans(markdown)
    links: list[str] = []
    seen: set[str] = set()
    for match in _WIKILINK_RE.finditer(prose):
        target = match.group(1).strip()
        if target and target not in seen:
            seen.add(target)
            links.append(target)
    return links


def _is_valid_int_rev(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _resolve_workspace_file(raw_path: str, workspace_root: Path | None) -> Path | None:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate if candidate.is_file() else None
    if workspace_root is not None:
        ws_candidate = workspace_root / candidate
        if ws_candidate.is_file():
            return ws_candidate
    if candidate.is_file():
        return candidate
    return None


def _infer_wiki_category(slug: str, page_type: WikiPageType | None = None) -> str:
    clean = slug.removesuffix(".md").strip("/")
    if page_type is not None:
        return page_type.value
    if clean == "index":
        return WikiPageType.INDEX.value
    if clean == "schema":
        return WikiPageType.SCHEMA.value
    if clean == "log":
        return WikiPageType.LOG.value
    if clean.startswith("sources/"):
        return WikiPageType.SOURCE.value
    if clean.startswith("entities/"):
        return WikiPageType.ENTITY.value
    return WikiPageType.CONCEPT.value


class WikiStore:
    """Manages Markdown Wiki pages across atomic filesystem or SQLite authoritative storage."""

    def __init__(
        self,
        wiki_dir: Path,
        *,
        db: Database | None = None,
        storage_backend: Literal["filesystem", "sqlite"] = "filesystem",
    ) -> None:
        self.wiki_dir = Path(wiki_dir)
        self.db = db
        if storage_backend not in ("filesystem", "sqlite"):
            raise ValueError(f"Unsupported Wiki storage backend: {storage_backend!r}")
        if storage_backend == "sqlite" and db is None:
            raise ValueError("WikiStore sqlite backend requires a Database instance.")
        self.storage_backend: Literal["filesystem", "sqlite"] = storage_backend
        self._lock = threading.RLock()
        if self.storage_backend == "filesystem":
            self.wiki_dir.mkdir(parents=True, exist_ok=True)
            for sub in ("sources", "entities", "concepts"):
                (self.wiki_dir / sub).mkdir(parents=True, exist_ok=True)

    @property
    def uses_sqlite(self) -> bool:
        return self.storage_backend == "sqlite"

    @staticmethod
    def _normalize_and_validate_slug(slug: str) -> str:
        """统一规范化并校验 Wiki slug，严禁路径穿越、盘符注入与 Zip Slip。"""
        return normalize_and_validate_wiki_slug(slug)

    def _page_path(self, slug: str) -> Path:
        clean = self._normalize_and_validate_slug(slug)
        return self.wiki_dir / f"{clean}.md"

    def _atomic_write_text_unlocked(self, path: Path, content: str) -> None:
        """在同一目录下写入临时文件并执行 os.replace() 原子替换，避免并发撕裂。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
        try:
            tmp_path.write_text(content, encoding="utf-8")
            os.replace(tmp_path, path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def page_exists(self, slug: str) -> bool:
        clean = self._normalize_and_validate_slug(slug)
        with self._lock:
            if self.uses_sqlite:
                assert self.db is not None
                return self.db.get_wiki_page(clean) is not None
            return self._page_path(clean).is_file()

    def read_raw_markdown(self, slug: str) -> str | None:
        """读取指定页面的原始 Markdown 文本（兼容 filesystem 与 sqlite 双后端）。"""
        clean = self._normalize_and_validate_slug(slug)
        with self._lock:
            if self.uses_sqlite:
                assert self.db is not None
                rec = self.db.get_wiki_page(clean)
                return str(rec["content"]) if rec is not None else None
            path = self._page_path(clean)
            if not path.is_file():
                return None
            return path.read_text(encoding="utf-8")

    def read_raw_page(self, slug: str) -> tuple[Path, dict[str, Any], str] | None:
        """Read raw frontmatter dict and body string from authoritative backend without defaults."""
        clean = self._normalize_and_validate_slug(slug)
        with self._lock:
            path = self._page_path(clean)
            raw = self.read_raw_markdown(clean)
            if raw is None:
                return None
            body, fm = extract_frontmatter(raw)
            return path, fm, body.strip()

    def delete_page(self, slug: str) -> bool:
        """删除指定 Wiki 页面并返回是否实际删除。"""
        clean = self._normalize_and_validate_slug(slug)
        with self._lock:
            if self.uses_sqlite:
                assert self.db is not None
                deleted = self.db.delete_wiki_page(clean)
                if deleted:
                    self.db.set_meta(_WIKI_SEEDED_ONLY_META_KEY, "0")
                return deleted
            path = self._page_path(clean)
            if not path.is_file():
                return False
            path.unlink()
            return True

    def export_all_markdown(self) -> list[tuple[str, bytes]]:
        """按相对 POSIX 路径升序返回全部 Markdown 页面字节内容（供 ZIP 导出，防 Zip Slip）。"""
        with self._lock:
            if self.uses_sqlite:
                assert self.db is not None
                sqlite_entries: list[tuple[str, bytes]] = []
                for rec in self.db.list_wiki_pages():
                    safe_slug = self._normalize_and_validate_slug(str(rec["slug"]))
                    sqlite_entries.append((f"{safe_slug}.md", str(rec["content"]).encode("utf-8")))
                return sqlite_entries
            root = self.wiki_dir.resolve()
            entries: list[tuple[str, bytes]] = []
            if not root.is_dir():
                return entries
            for path in sorted(root.rglob("*.md")):
                if path.is_symlink() or not path.is_file():
                    continue
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    continue
                arcname = resolved.relative_to(root).as_posix()
                entries.append((arcname, resolved.read_bytes()))
            return entries

    def write_page(
        self,
        page: WikiPage,
        *,
        change_note: str | None = None,
        actor: str = "doc-tor",
        track_changes: bool = True,
        force_revision: bool = False,
    ) -> Path:
        """Write a Wiki page with deterministic, idempotent change-tracking frontmatter."""
        clean_slug = self._normalize_and_validate_slug(page.slug)
        with self._lock:
            path = self._page_path(clean_slug)
            body_clean = page.body.strip()

            raw_prev = self.read_raw_markdown(clean_slug)
            prev_exists = raw_prev is not None
            prev_fm: dict[str, Any] = {}
            if raw_prev is not None:
                _, prev_fm = extract_frontmatter(raw_prev)

            now_iso = page.updated_at.isoformat()

            if page.page_type == WikiPageType.LOG or not track_changes:
                created_raw = prev_fm.get("created_at")
                created_at = (
                    created_raw
                    if isinstance(created_raw, str) and created_raw.strip()
                    else now_iso
                )
                fm: dict[str, Any] = {
                    "title": page.title,
                    "type": page.page_type.value,
                    "created_at": created_at,
                    "updated_at": now_iso,
                    **{
                        k: v
                        for k, v in page.frontmatter.items()
                        if k not in {"title", "type", "created_at", "updated_at"}
                    },
                }
            else:
                new_hash = compute_body_hash(body_clean)
                semantic_fm = {
                    k: v for k, v in page.frontmatter.items() if k not in _TRACKING_KEYS
                }
                prev_semantic = {
                    k: v for k, v in prev_fm.items() if k not in _TRACKING_KEYS
                }
                prev_rev = prev_fm.get("revision")
                has_valid_rev = _is_valid_int_rev(prev_rev)
                prev_hash = prev_fm.get("body_hash")
                prev_changelog = prev_fm.get("changelog")
                prev_created = prev_fm.get("created_at")
                created_at = (
                    prev_created
                    if isinstance(prev_created, str) and prev_created.strip()
                    else now_iso
                )

                is_idempotent = (
                    not force_revision
                    and prev_exists
                    and has_valid_rev
                    and prev_hash == new_hash
                    and prev_semantic == semantic_fm
                    and isinstance(prev_changelog, list)
                    and len(prev_changelog) > 0
                )
                if is_idempotent:
                    updated_at = (
                        str(prev_fm["updated_at"])
                        if prev_fm.get("updated_at")
                        else now_iso
                    )
                    revision = int(prev_rev)
                    updated_by = str(prev_fm.get("updated_by") or actor)
                    changelog = prev_changelog
                else:
                    revision = int(prev_rev) + 1 if has_valid_rev else 1
                    updated_at = now_iso
                    updated_by = actor
                    note = change_note or (
                        "Initial revision" if revision == 1 else "Updated page content"
                    )
                    entry = {
                        "rev": revision,
                        "at": updated_at,
                        "by": actor,
                        "note": note,
                        "body_hash": new_hash,
                    }
                    base_log = list(prev_changelog) if isinstance(prev_changelog, list) else []
                    changelog = [*base_log, entry][-_MAX_CHANGELOG_ENTRIES:]

                fm = {
                    "title": page.title,
                    "type": page.page_type.value,
                    "created_at": created_at,
                    "updated_at": updated_at,
                    "revision": revision,
                    "body_hash": new_hash,
                    "updated_by": updated_by,
                    **semantic_fm,
                    "changelog": changelog,
                }

            yaml_block = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()
            content = f"---\n{yaml_block}\n---\n\n{body_clean}\n"
            if self.uses_sqlite:
                assert self.db is not None
                self.db.upsert_wiki_page(
                    clean_slug,
                    _infer_wiki_category(clean_slug, page.page_type),
                    content,
                    updated_at=str(fm.get("updated_at") or now_iso),
                )
                if clean_slug not in _DEFAULT_SYSTEM_SLUGS:
                    self.db.set_meta(_WIKI_SEEDED_ONLY_META_KEY, "0")
            else:
                self._atomic_write_text_unlocked(path, content)
            return path

    def read_page(self, slug: str) -> WikiPage | None:
        clean = self._normalize_and_validate_slug(slug)
        with self._lock:
            raw_loaded = self.read_raw_page(clean)
            if raw_loaded is None:
                return None
            path, fm, body = raw_loaded
            if self.uses_sqlite:
                rel_slug = clean
            else:
                rel_slug = path.relative_to(self.wiki_dir).with_suffix("").as_posix()

            raw_type = str(fm.get("type", "")).lower()
            try:
                page_type = WikiPageType(raw_type)
            except ValueError:
                if rel_slug == "index":
                    page_type = WikiPageType.INDEX
                elif rel_slug == "schema":
                    page_type = WikiPageType.SCHEMA
                elif rel_slug == "log":
                    page_type = WikiPageType.LOG
                elif rel_slug.startswith("sources/"):
                    page_type = WikiPageType.SOURCE
                elif rel_slug.startswith("entities/"):
                    page_type = WikiPageType.ENTITY
                else:
                    page_type = WikiPageType.CONCEPT

            title = str(fm.get("title") or Path(rel_slug).name)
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
                body=body,
                links=extract_wikilinks(body),
                updated_at=updated_at,
            )

    def list_pages(self) -> list[WikiPage]:
        with self._lock:
            pages: list[WikiPage] = []
            if self.uses_sqlite:
                assert self.db is not None
                for rec in self.db.list_wiki_pages():
                    page = self.read_page(str(rec["slug"]))
                    if page is not None:
                        pages.append(page)
                return pages
            for path in sorted(self.wiki_dir.rglob("*.md")):
                slug = path.relative_to(self.wiki_dir).with_suffix("").as_posix()
                page = self.read_page(slug)
                if page is not None:
                    pages.append(page)
            return pages

    def append_log(
        self,
        action: str,
        summary: str,
        *,
        pages: list[str] | None = None,
        actor: str = "doc-tor",
    ) -> Path:
        with self._lock:
            log_path = self.wiki_dir / "log.md"
            if not self.page_exists("log"):
                self.write_page(
                    WikiPage(
                        slug="log",
                        title="Wiki Activity Log",
                        page_type=WikiPageType.LOG,
                        body="# Wiki Activity Log\n",
                    ),
                    track_changes=False,
                )
            timestamp = utc_now().strftime("%Y-%m-%d %H:%M:%S UTC")
            if pages:
                page_list = ", ".join(f"`{p}`" for p in pages)
                entry = (
                    f"\n- **[{timestamp}] `{action}`** | actor=`{actor}` | "
                    f"pages={page_list} — {summary}\n"
                )
            else:
                entry = f"\n- **[{timestamp}] `{action}`** | actor=`{actor}` — {summary}\n"

            existing = self.read_raw_markdown("log") or ""
            updated_content = existing + entry
            if self.uses_sqlite:
                assert self.db is not None
                self.db.upsert_wiki_page(
                    "log",
                    WikiPageType.LOG.value,
                    updated_content,
                    updated_at=utc_now().isoformat(),
                )
            else:
                self._atomic_write_text_unlocked(log_path, updated_content)
            return log_path

    def write_default_schema(self) -> WikiPage:
        """Create or update docs/schema.md describing Wiki governance and Lint rules."""
        schema_page = WikiPage(
            slug="schema",
            title="LLM Wiki Governance & Lint Schema",
            page_type=WikiPageType.SCHEMA,
            frontmatter={"version": 1},
            body=DEFAULT_SCHEMA_MARKDOWN.strip(),
            links=extract_wikilinks(DEFAULT_SCHEMA_MARKDOWN),
            updated_at=utc_now(),
        )
        self.write_page(
            schema_page,
            change_note="Initialize LLM Wiki governance and lint schema.",
            actor="doc-tor",
        )
        return self.read_page("schema") or schema_page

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
        lines.append("- [[schema|LLM Wiki Governance & Lint Schema]]")
        lines.append("- [[log|Wiki Activity Log]]")

        body = "\n".join(lines)
        index_page = WikiPage(
            slug="index",
            title="Knowledge Base Wiki",
            page_type=WikiPageType.INDEX,
            body=body,
            links=extract_wikilinks(body),
            updated_at=utc_now(),
        )
        self.write_page(
            index_page,
            change_note="Rebuild Wiki index.",
            actor="doc-tor",
        )
        return self.read_page("index") or index_page

    def stamp_page(
        self,
        slug: str,
        note: str,
        *,
        actor: str = "manual",
        refresh_source_hashes: bool = True,
        workspace_root: Path | None = None,
    ) -> WikiPage:
        """Record a manual/external update on a page, refresh hashes, and append to log.md."""
        clean_slug = self._normalize_and_validate_slug(slug)
        page = self.read_page(clean_slug)
        if page is None:
            raise FileNotFoundError(f"Wiki page not found: {slug}")
        if page.page_type == WikiPageType.LOG:
            raise ValueError("Cannot stamp the append-only log page.")

        fm = dict(page.frontmatter)
        ws_root = Path(workspace_root) if workspace_root is not None else Path.cwd()

        if refresh_source_hashes and isinstance(fm.get("sources"), list):
            refreshed: list[Any] = []
            for entry in fm["sources"]:
                if not isinstance(entry, dict):
                    refreshed.append(entry)
                    continue
                item = dict(entry)
                raw_path = item.get("path")
                raw_slug = item.get("slug")
                if isinstance(raw_path, str) and raw_path.strip():
                    target = _resolve_workspace_file(raw_path.strip(), ws_root)
                    if target is not None:
                        item["content_hash"] = hashlib.sha256(target.read_bytes()).hexdigest()
                elif isinstance(raw_slug, str) and raw_slug.strip():
                    src_page = self.read_page(raw_slug.strip())
                    if src_page is not None:
                        src_hash = src_page.frontmatter.get("content_hash")
                        if isinstance(src_hash, str) and src_hash.strip():
                            item["content_hash"] = src_hash.strip()
                refreshed.append(item)
            fm["sources"] = refreshed

        updated_page = page.model_copy(
            update={"frontmatter": fm, "updated_at": utc_now()}
        )
        self.write_page(
            updated_page,
            change_note=note,
            actor=actor,
            track_changes=True,
            force_revision=True,
        )
        self.rebuild_index()
        self.append_log(
            "stamp",
            note,
            pages=[updated_page.slug],
            actor=actor,
        )
        return self.read_page(updated_page.slug) or updated_page

    def _seed_from_filesystem_once_unlocked(self) -> int:
        """在 SQLite wiki_pages 表为空时，从镜像 docs/ 基线只读导入一次。"""
        if not self.uses_sqlite or self.db is None:
            return 0
        if self.db.count_wiki_pages() > 0:
            return 0
        if not self.wiki_dir.is_dir():
            return 0
        root = self.wiki_dir.resolve()
        imported = 0
        for path in sorted(root.rglob("*.md")):
            if path.is_symlink() or not path.is_file():
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                continue
            slug = resolved.relative_to(root).with_suffix("").as_posix()
            raw = resolved.read_text(encoding="utf-8")
            _, fm = extract_frontmatter(raw)
            raw_type = str(fm.get("type") or "").strip().lower()
            try:
                ptype: WikiPageType | None = WikiPageType(raw_type)
            except ValueError:
                ptype = None
            updated_raw = fm.get("updated_at")
            updated_at = (
                updated_raw
                if isinstance(updated_raw, str) and updated_raw.strip()
                else utc_now().isoformat()
            )
            self.db.upsert_wiki_page(
                slug,
                _infer_wiki_category(slug, ptype),
                raw,
                updated_at=updated_at,
            )
            imported += 1
        if imported > 0:
            self.db.set_meta(_WIKI_SEEDED_ONLY_META_KEY, "1")
        return imported

    def ensure_initialized(self) -> None:
        with self._lock:
            if self.uses_sqlite:
                self._seed_from_filesystem_once_unlocked()
            init_pages: list[str] = []
            if not self.page_exists("schema"):
                self.write_default_schema()
                init_pages.append("schema")
            if not self.page_exists("index"):
                self.rebuild_index()
                init_pages.append("index")
            if not self.page_exists("log"):
                self.append_log(
                    "init",
                    "Initialized doc-tor LLM Wiki.",
                    pages=init_pages or ["index", "schema"],
                )
