"""Typer CLI entrypoint for doc-tor."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from doc_tor.config import Settings
from doc_tor.drive.protocol import (
    classify_yaml_artifact,
    is_handoff_control_file,
    is_linkml_artifact_kind,
    is_linkml_output_dir,
)
from doc_tor.ingestion.converter import EXTENSION_TO_FORMAT
from doc_tor.ingestion.url_loader import UrlFetchError
from doc_tor.llm import LLM_PRESETS, RERANKER_PRESETS
from doc_tor.models.retrieval import SearchMode
from doc_tor.models.wiki import WikiLintCategory, WikiPageType
from doc_tor.pipeline import KnowledgeBase

app = typer.Typer(
    name="doc-tor",
    help=(
        "Document-driven Dynamic Ontology Engine (Palantir OSDK v2-inspired): "
        "extracts evolving domains, ObjectTypes, LinkTypes, rules & constraints from documents "
        "and exposes unified standard queries, LinkML export, MCP, RAG, and LLM Wiki."
    ),
    no_args_is_help=True,
)
ontology_app = typer.Typer(
    help="Manage & govern dynamic domains, ObjectTypes, LinkTypes, entities, links, and evolution."
)
query_app = typer.Typer(
    help="Palantir-style unified ontology queries (domains, objects, links, around, paths, rules)."
)
wiki_app = typer.Typer(help="Compile, inspect, stamp, and lint the Markdown LLM Wiki.")
code_app = typer.Typer(
    help="Python Code Ontology modeling, semantic locate, reasoning, recomposition, and Drive sync."
)
drive_app = typer.Typer(
    help="Google Drive watched folder discovery, pending inbox, and automated ontology processing."
)
app.add_typer(ontology_app, name="ontology")
app.add_typer(query_app, name="query")
app.add_typer(wiki_app, name="wiki")
app.add_typer(code_app, name="code")
app.add_typer(drive_app, name="drive")

DataDirOption = Annotated[
    Path | None,
    typer.Option("--data-dir", "-d", help="Path to local doc-tor data directory."),
]
WikiDirOption = Annotated[
    Path | None,
    typer.Option(
        "--wiki-dir",
        "-W",
        help="Path to Markdown LLM Wiki directory (default: docs).",
    ),
]


def _open_kb(data_dir: Path | None, wiki_dir: Path | None = None) -> KnowledgeBase:
    kwargs: dict[str, Path] = {}
    if data_dir is not None:
        kwargs["data_dir"] = data_dir
    if wiki_dir is not None:
        kwargs["wiki_dir"] = wiki_dir
    settings = Settings(**kwargs)
    kb = KnowledgeBase(settings)
    kb.initialize()
    return kb


@app.command()
def init(
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Initialize local database, directories, default ontology schema, and Wiki."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        types = kb.ontology.list_types()
        typer.echo(
            f"Initialized doc-tor at {kb.settings.data_dir} "
            f"(db={kb.settings.db_path}, wiki={kb.settings.wiki_dir}, "
            f"ontology_types={len(types)})"
        )
    finally:
        kb.close()


@app.command()
def ingest(
    path: Annotated[Path, typer.Argument(help="File or directory path to ingest.")],
    recursive: Annotated[bool, typer.Option("--recursive/--no-recursive")] = True,
    no_wiki: Annotated[bool, typer.Option("--no-wiki", help="Skip Wiki compilation.")] = False,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Convert, parse, chunk, index, and extract ontology from a file or directory."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        if path.is_dir():
            results = kb.ingest_directory(path, recursive=recursive, compile_wiki=not no_wiki)
        elif path.is_file():
            results = [kb.ingest_file(path, compile_wiki=not no_wiki)]
        else:
            typer.echo(f"Error: path not found: {path}", err=True)
            raise typer.Exit(code=1)

        for res in results:
            typer.echo(
                f"Ingested '{res['title']}' [{res['format']}] -> "
                f"{res['chunks']} chunk(s), {res['entities']} entity(ies), {res['links']} link(s)"
            )
    finally:
        kb.close()


@app.command("ingest-url")
def ingest_url(
    url: Annotated[str, typer.Argument(help="HTTP(S) URL to fetch via Jina Reader and ingest.")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="Override document title.")] = (
        None
    ),
    no_wiki: Annotated[bool, typer.Option("--no-wiki", help="Skip Wiki compilation.")] = False,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Fetch a web URL via Jina Reader, parse, index, and extract ontology."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        try:
            res = kb.ingest_url(url, title=title, compile_wiki=not no_wiki)
        except (ValueError, UrlFetchError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        typer.echo(
            f"Ingested '{res['title']}' [{res['format']}] -> "
            f"{res['chunks']} chunk(s), {res['entities']} entity(ies), {res['links']} link(s)"
        )
    finally:
        kb.close()


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Search query text.")],
    mode: Annotated[SearchMode, typer.Option("--mode", "-m")] = SearchMode.HYBRID,
    top_k: Annotated[int, typer.Option("--top-k", "-k", min=1, max=50)] = 5,
    rerank: Annotated[
        bool, typer.Option("--rerank/--no-rerank", help="Apply configured reranker.")
    ] = True,
    data_dir: DataDirOption = None,
) -> None:
    """Search the knowledge base using hybrid, fulltext, vector, or graph mode."""
    kb = _open_kb(data_dir)
    try:
        hits = kb.search(query, mode=mode, top_k=top_k, rerank=rerank)
        if not hits:
            typer.echo("No results found.")
            return
        for idx, hit in enumerate(hits, start=1):
            channels = ", ".join(f"{k}:{v:.3f}" for k, v in hit.scores_by_channel.items())
            typer.echo(f"[{idx}] {hit.document_title} (score={hit.score:.4f}; {channels})")
            snippet = hit.content.replace("\n", " ")[:180]
            typer.echo(f"    {snippet}")
            if hit.matched_entities:
                typer.echo(f"    entities: {', '.join(hit.matched_entities)}")
    finally:
        kb.close()


@app.command()
def presets() -> None:
    """List free-tier and local OpenAI-compatible LLM, embedding, and reranker presets."""
    typer.echo("LLM / Embedding Presets (DOC_TOR_LLM_PRESET):")
    for preset in LLM_PRESETS.values():
        auth = "API key required" if preset.requires_api_key else "keyless/local"
        emb = preset.default_embedding_model or "none (local hashing fallback)"
        typer.echo(f"  - {preset.name} ({preset.display_name}) [{auth}]")
        typer.echo(f"      base_url:  {preset.base_url}")
        typer.echo(f"      llm_model: {preset.default_llm_model}")
        typer.echo(f"      embedding: {emb}")
        if preset.free_tier_note:
            typer.echo(f"      note:      {preset.free_tier_note}")

    typer.echo("\nReranker Presets (DOC_TOR_RERANKER_PROVIDER=http):")
    for name, info in RERANKER_PRESETS.items():
        typer.echo(f"  - {name} ({info['display_name']})")
        typer.echo(f"      base_url: {info['base_url']}")
        typer.echo(f"      model:    {info['default_model']}")
        if info.get("free_tier_note"):
            typer.echo(f"      note:     {info['free_tier_note']}")

    typer.echo("\nNote: GitHub Models is intentionally excluded (shut down on 2026-07-30).")


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="Question to answer with RAG.")],
    mode: Annotated[SearchMode, typer.Option("--mode", "-m")] = SearchMode.HYBRID,
    top_k: Annotated[int, typer.Option("--top-k", "-k", min=1, max=50)] = 5,
    save_to_wiki: Annotated[
        bool, typer.Option("--save-to-wiki", help="Save the answer as a Wiki concept note.")
    ] = False,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Ask a grounded question over the hybrid knowledge base."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        response = kb.ask(question, mode=mode, top_k=top_k, save_to_wiki=save_to_wiki)
        typer.echo(response.answer)
        if response.citations:
            typer.echo("\nCitations:")
            for cit in response.citations:
                typer.echo(f"  [{cit.index}] {cit.document_title} ({cit.chunk_id})")
        if save_to_wiki:
            typer.echo("\nSaved concept note to Wiki.")
    finally:
        kb.close()


@ontology_app.command("types")
def ontology_types(data_dir: DataDirOption = None) -> None:
    """List registered ontology types."""
    kb = _open_kb(data_dir)
    try:
        for t in kb.ontology.list_types():
            props = ", ".join(p.name for p in t.properties)
            typer.echo(f"- {t.name}: {t.description} (properties: {props or 'none'})")
    finally:
        kb.close()


@ontology_app.command("entities")
def ontology_entities(
    entity_type: Annotated[str | None, typer.Option("--type", "-t")] = None,
    data_dir: DataDirOption = None,
) -> None:
    """List ontology entity instances."""
    kb = _open_kb(data_dir)
    try:
        entities = kb.ontology.list_entities(entity_type=entity_type)
        if not entities:
            typer.echo("No entities found.")
            return
        for ent in entities:
            props = json.dumps(ent.properties, ensure_ascii=False)
            typer.echo(f"- {ent.name} [{ent.entity_type}] id={ent.id} props={props}")
    finally:
        kb.close()


@ontology_app.command("add-entity")
def ontology_add_entity(
    name: Annotated[str, typer.Argument(help="Entity name.")],
    entity_type: Annotated[str, typer.Option("--type", "-t")] = "Concept",
    properties_json: Annotated[
        str, typer.Option("--props", help="JSON object of entity properties.")
    ] = "{}",
    summary: Annotated[str, typer.Option("--summary", "-s")] = "",
    data_dir: DataDirOption = None,
) -> None:
    """Add or update an ontology entity instance."""
    try:
        props = json.loads(properties_json)
        if not isinstance(props, dict):
            raise ValueError("Properties must be a JSON object.")
    except (json.JSONDecodeError, ValueError) as exc:
        typer.echo(f"Error parsing --props: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    kb = _open_kb(data_dir)
    try:
        ent = kb.ontology.add_entity(
            name=name, entity_type=entity_type, properties=props, summary=summary
        )
        typer.echo(f"Saved entity '{ent.name}' [{ent.entity_type}] id={ent.id}")
    finally:
        kb.close()


@ontology_app.command("add-link")
def ontology_add_link(
    source_id: Annotated[str, typer.Argument(help="Source entity ID.")],
    relation: Annotated[str, typer.Argument(help="Relation type (e.g. USES, RELATES_TO).")],
    target_id: Annotated[str, typer.Argument(help="Target entity ID.")],
    weight: Annotated[float, typer.Option("--weight", "-w")] = 1.0,
    data_dir: DataDirOption = None,
) -> None:
    """Add a typed directed link between two entity instances."""
    kb = _open_kb(data_dir)
    try:
        link = kb.ontology.add_link(
            source_entity_id=source_id,
            relation_type=relation,
            target_entity_id=target_id,
            weight=weight,
        )
        typer.echo(
            f"Added link {link.source_entity_id} -[{link.relation_type}]-> "
            f"{link.target_entity_id} (id={link.id})"
        )
    finally:
        kb.close()


@wiki_app.command("build")
def wiki_build(
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Recompile all source and entity Wiki pages and rebuild index.md."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        pages = kb.wiki.compile_all()
        typer.echo(f"Compiled {len(pages)} Wiki page(s) into {kb.settings.wiki_dir}")
    finally:
        kb.close()


@wiki_app.command("list")
def wiki_list(
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """List all Markdown pages in the local Wiki."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        for page in kb.wiki_store.list_pages():
            typer.echo(f"- {page.slug} [{page.page_type.value}]: {page.title}")
    finally:
        kb.close()


@wiki_app.command("stamp")
def wiki_stamp(
    slug: Annotated[str | None, typer.Argument(help="Wiki page slug to stamp.")] = None,
    note: Annotated[str, typer.Option("--note", "-n", help="Change summary note.")] = ...,
    actor: Annotated[str, typer.Option("--actor", help="Actor recorded in changelog.")] = "manual",
    all_pages: Annotated[
        bool, typer.Option("--all", help="Stamp all modified/untracked non-log pages.")
    ] = False,
    refresh_hashes: Annotated[bool, typer.Option("--refresh-hashes/--no-refresh-hashes")] = True,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Stamp change-tracking metadata and refresh source hashes for Wiki page(s)."""
    if not slug and not all_pages:
        typer.echo("Error: provide a page slug or pass --all.", err=True)
        raise typer.Exit(code=1)

    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        if all_pages:
            stamp_rules = {
                "CHG001",
                "CHG002",
                "CHG003",
                "CHG005",
                "SYNC001",
                "SYNC006",
                "SYNC007",
            }
            issues = kb.wiki.lint()
            target_slugs = sorted(
                {i.page_slug for i in issues if i.rule_id in stamp_rules and i.page_slug != "log"}
            )
            if not target_slugs:
                typer.echo("All Wiki pages are already stamped and in sync.")
                return
            for target_slug in target_slugs:
                page = kb.wiki_store.read_page(target_slug)
                if page is None or page.page_type == WikiPageType.LOG:
                    continue
                updated = kb.wiki_store.stamp_page(
                    target_slug,
                    note=note,
                    actor=actor,
                    refresh_source_hashes=refresh_hashes,
                )
                typer.echo(
                    f"Stamped '{updated.slug}' at revision {updated.frontmatter.get('revision')}."
                )
            return

        assert slug is not None
        try:
            updated = kb.wiki_store.stamp_page(
                slug,
                note=note,
                actor=actor,
                refresh_source_hashes=refresh_hashes,
            )
        except (FileNotFoundError, ValueError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(f"Stamped '{updated.slug}' at revision {updated.frontmatter.get('revision')}.")
    finally:
        kb.close()


@wiki_app.command("lint")
def wiki_lint(
    category: Annotated[
        WikiLintCategory | None,
        typer.Option("--category", "-c", help="Filter issues by governance category."),
    ] = None,
    max_age_days: Annotated[
        int | None,
        typer.Option("--max-age-days", min=1, help="Override staleness TTL in days."),
    ] = None,
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Exit with status 1 on warnings as well as errors."),
    ] = False,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Validate Wiki structure, provenance, freshness, and change tracking."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        issues = kb.wiki.lint(max_age_days=max_age_days, category=category)
        if not issues:
            typer.echo("Wiki lint passed: no issues found.")
            return
        errors = sum(1 for i in issues if i.severity == "error")
        warnings = sum(1 for i in issues if i.severity == "warning")
        for issue in issues:
            typer.echo(
                f"[{issue.severity.upper()}] {issue.rule_id} {issue.code} "
                f"({issue.page_slug}): {issue.message}"
            )
            if issue.suggestion:
                typer.echo(f"  hint: {issue.suggestion}")
        typer.echo(f"Found {errors} error(s) and {warnings} warning(s).")
        if errors > 0 or (strict and warnings > 0):
            raise typer.Exit(code=1)
    finally:
        kb.close()


@app.command()
def doctor(
    check_network: Annotated[
        bool,
        typer.Option("--check-network/--no-check-network", help="Run lightweight network probes."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit diagnostics as JSON."),
    ] = False,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Exit non-zero on embedding dimension mismatch or Wiki lint errors.",
        ),
    ] = False,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Inspect database, Wiki lint, embedding fingerprint, and optional extras."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        report = kb.doctor(check_network=check_network)
        if json_output:
            typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            counts = report["counts"]
            wiki_lint_info = report["wiki_lint"]
            embedding = report["embedding"]
            providers = report["providers"]
            extras = report["optional_extras"]

            typer.echo(f"Data dir:   {report['data_dir']}")
            typer.echo(f"Database:   {report['db_path']}")
            typer.echo(f"Wiki dir:   {report['wiki_dir']}")
            typer.echo(
                "Counts:     "
                f"docs={counts['documents']}, chunks={counts['chunks']}, "
                f"entities={counts['entities']}, links={counts['links']}, "
                f"wiki_pages={counts['wiki_pages']}"
            )
            typer.echo(
                f"Wiki lint:  {wiki_lint_info['errors']} error(s), "
                f"{wiki_lint_info['warnings']} warning(s)"
            )
            emb_line = f"Embedding:  {embedding['status']}"
            if embedding.get("reason"):
                emb_line += f" ({embedding['reason']})"
            typer.echo(emb_line)
            typer.echo(
                "Providers:  "
                f"llm={providers['llm_provider']} (preset={providers['llm_preset'] or 'none'}, "
                f"model={providers['llm_model']}), "
                f"emb={providers['embedding_provider']} ({providers['embedding_model']}), "
                f"reranker={providers['reranker_provider']}, "
                f"jina_api_key={'set' if providers['jina_api_key_set'] else 'unset'}"
            )
            installed = ", ".join(k for k, v in extras.items() if v) or "none"
            missing = ", ".join(k for k, v in extras.items() if not v) or "none"
            typer.echo(f"Extras:     installed=[{installed}] missing=[{missing}]")

        if strict and (
            report["embedding"]["status"] == "mismatch" or report["wiki_lint"]["errors"] > 0
        ):
            raise typer.Exit(code=1)
    finally:
        kb.close()


@app.command()
def reindex(
    batch_size: Annotated[
        int, typer.Option("--batch-size", "-b", min=1, max=1024, help="Embedding batch size.")
    ] = 64,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Re-embed all stored chunks into the vector index and refresh metadata fingerprint."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        result = kb.reindex_vectors(batch_size=batch_size)
        typer.echo(
            f"Reindexed {result['chunks']} chunk(s) across {result['documents']} document(s) "
            f"(provider={result['embedding_provider']}, model={result['embedding_model']}, "
            f"dim={result['embedding_dim']})"
        )
    finally:
        kb.close()


def sync_directory_once(
    kb: KnowledgeBase,
    root: Path,
    previous_state: dict[str, tuple[int, int]],
    *,
    recursive: bool = True,
    compile_wiki: bool = True,
    prune: bool = False,
) -> tuple[dict[str, tuple[int, int]], dict[str, list[str]]]:
    """Scan root once, ingesting new/modified files and optionally pruning deleted ones."""
    target = Path(root)
    if not target.is_dir():
        raise NotADirectoryError(f"Directory not found: {target}")

    resolved_root = target.resolve()
    excluded_roots: list[Path] = []
    for candidate in (kb.settings.wiki_dir.resolve(), kb.settings.data_dir.resolve()):
        if resolved_root != candidate and not resolved_root.is_relative_to(candidate):
            excluded_roots.append(candidate)

    iterator = target.rglob("*") if recursive else target.glob("*")
    supported = set(EXTENSION_TO_FORMAT.keys())

    current_state: dict[str, tuple[int, int]] = {}
    for file_path in sorted(iterator):
        if not file_path.is_file():
            continue
        resolved_file = file_path.resolve()
        if any(resolved_file.is_relative_to(ex) for ex in excluded_roots):
            continue
        try:
            rel_parts = resolved_file.relative_to(resolved_root).parts
            rel_posix = resolved_file.relative_to(resolved_root).as_posix()
        except ValueError:
            rel_parts = (resolved_file.name,)
            rel_posix = resolved_file.name
        if is_handoff_control_file(resolved_file.name):
            continue
        if any(is_linkml_output_dir(part) for part in rel_parts[:-1]):
            typer.echo(
                f"跳过 LinkML 子目录下的处理后文件（不作为待处理原文档入库）：{rel_posix}"
            )
            continue
        if file_path.suffix.lower() in {".yaml", ".yml"}:
            try:
                raw_bytes = resolved_file.read_bytes()
            except OSError:
                continue
            artifact_kind = classify_yaml_artifact(
                resolved_file.name,
                raw_bytes,
                parent_dir_name=resolved_file.parent.name,
                rel_path=rel_posix,
            )
            if is_linkml_artifact_kind(artifact_kind):
                typer.echo(
                    f"检测到 LinkML YAML 格式文件（处理后的文件，type={artifact_kind}），"
                    f"跳过待处理入库：{rel_posix}"
                )
            continue
        if file_path.suffix.lower() not in supported:
            continue
        stat = resolved_file.stat()
        current_state[str(resolved_file)] = (stat.st_mtime_ns, stat.st_size)

    added: list[str] = []
    modified: list[str] = []
    deleted: list[str] = []

    for path_str, sig in current_state.items():
        prev_sig = previous_state.get(path_str)
        if prev_sig == sig:
            continue
        kb.ingest_file(Path(path_str), compile_wiki=compile_wiki)
        if prev_sig is None:
            added.append(path_str)
        else:
            modified.append(path_str)

    if prune:
        seen_deleted_paths: set[str] = set()
        for path_str in sorted(set(previous_state) - set(current_state)):
            doc = kb.db.get_document_by_source_path(path_str)
            if doc is not None and kb.delete_document(doc.id):
                deleted.append(path_str)
                seen_deleted_paths.add(path_str)
        # Also catch cold-start stale DB rows whose local file under resolved_root disappeared.
        for doc in kb.db.list_documents():
            src = doc.source_path
            if not src or src in seen_deleted_paths or src in current_state:
                continue
            if src.startswith(("http://", "https://")):
                continue
            src_path = Path(src)
            if not src_path.is_absolute():
                continue
            resolved_src = src_path.resolve()
            if not resolved_src.is_relative_to(resolved_root):
                continue
            if any(resolved_src.is_relative_to(ex) for ex in excluded_roots):
                continue
            if str(resolved_src) not in current_state and kb.delete_document(doc.id):
                deleted.append(str(resolved_src))
                seen_deleted_paths.add(str(resolved_src))

    return current_state, {"added": added, "modified": modified, "deleted": deleted}


@app.command()
def watch(
    directory: Annotated[Path, typer.Argument(help="Directory to watch for file changes.")],
    interval: Annotated[
        float, typer.Option("--interval", min=0.05, help="Polling interval in seconds.")
    ] = 2.0,
    recursive: Annotated[bool, typer.Option("--recursive/--no-recursive")] = True,
    no_wiki: Annotated[bool, typer.Option("--no-wiki", help="Skip Wiki compilation.")] = False,
    once: Annotated[bool, typer.Option("--once", help="Scan once and exit.")] = False,
    prune: Annotated[
        bool,
        typer.Option(
            "--prune/--no-prune",
            help="Delete documents whose source file disappeared from the watched directory.",
        ),
    ] = False,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Poll a directory and incrementally ingest added/modified (and optionally pruned) files."""
    if not directory.is_dir():
        typer.echo(f"Error: directory not found: {directory}", err=True)
        raise typer.Exit(code=1)

    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    state: dict[str, tuple[int, int]] = {}
    try:
        while True:
            state, changes = sync_directory_once(
                kb,
                directory,
                state,
                recursive=recursive,
                compile_wiki=not no_wiki,
                prune=prune,
            )
            if changes["added"] or changes["modified"] or changes["deleted"] or once:
                typer.echo(
                    f"Watch scan: added={len(changes['added'])}, "
                    f"modified={len(changes['modified'])}, "
                    f"deleted={len(changes['deleted'])}"
                )
            if once:
                return
            time.sleep(interval)
    except KeyboardInterrupt:
        typer.echo("Stopped watching.")
    finally:
        kb.close()


@app.command()
def logs(
    doc_id: Annotated[str | None, typer.Argument(help="Optional document ID to inspect.")] = None,
    run_id: Annotated[str | None, typer.Option("--run-id", help="Specific run ID.")] = None,
    stage: Annotated[str | None, typer.Option("--stage", help="Filter by pipeline stage.")] = None,
    level: Annotated[str | None, typer.Option("--level", help="Filter by level.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, max=200)] = 20,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON output.")] = False,
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Inspect per-document processing logs, including ontology extraction details."""
    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        if run_id:
            run = kb.db.get_processing_run(run_id, stage=stage, level=level)
            if run is None:
                typer.echo(f"Error: processing run not found: {run_id}", err=True)
                raise typer.Exit(code=1)
            runs = [run]
        elif doc_id:
            runs = kb.db.list_document_processing_runs(
                doc_id, stage=stage, level=level, limit=limit
            )
            if not runs:
                typer.echo(f"No processing logs found for document: {doc_id}")
                return
        else:
            summaries = kb.db.list_processing_runs(limit=limit)
            if as_json:
                typer.echo(json.dumps(summaries, ensure_ascii=False, indent=2))
                return
            if not summaries:
                typer.echo("No processing runs recorded yet.")
                return
            for s in summaries:
                summary = s.get("summary") or {}
                typer.echo(
                    f"{s['id']}  [{s['status']}]  {s['trigger']}  "
                    f"source={s['source_label']}  doc={s['document_id'] or '-'}  "
                    f"logs={s.get('log_count', 0)}  "
                    f"entities={summary.get('entities', '-')}  "
                    f"duration={summary.get('duration_ms', '-')}ms"
                )
            return

        if as_json:
            typer.echo(json.dumps(runs, ensure_ascii=False, indent=2))
            return

        for run in runs:
            summary = run.get("summary") or {}
            typer.echo(
                f"Run {run['id']} [{run['status']}] trigger={run['trigger']} "
                f"source={run['source_label']} doc={run['document_id'] or '-'} "
                f"duration={summary.get('duration_ms', '-')}ms"
            )
            for entry in run.get("logs", []):
                typer.echo(f"  [{entry['level'].upper()}] {entry['stage']}: {entry['message']}")
    finally:
        kb.close()


@code_app.command("ingest")
def code_ingest(
    repo_path: Annotated[Path, typer.Argument(help="Path to local Python repository.")],
    name: Annotated[
        str | None, typer.Option("--name", "-n", help="Override repository name.")
    ] = None,
    include_tests: Annotated[
        bool, typer.Option("--include-tests/--no-tests", help="Link unit tests via TESTED_BY.")
    ] = True,
    push_drive: Annotated[
        bool,
        typer.Option(
            "--push-drive", help="Also push source archive & SQLite snapshot to Google Drive."
        ),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON summary.")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Analyze a Python repo via AST, index AST chunks, and build its Code Ontology."""
    kb = _open_kb(data_dir)
    try:
        res = kb.ingest_python_repo(
            repo_path,
            repo_name=name,
            include_tests=include_tests,
            push_to_drive=push_drive,
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Indexed Python repo '{res['repo_name']}' (commit={res['commit_sha'] or '-'}): "
            f"{res['source_modules']} modules, {res['test_modules']} test files, "
            f"{res['chunks']} AST chunks, {res['entities']} entities, {res['links_stored']} links."
        )
        typer.echo("Entities by type: " + json.dumps(res["entities_by_type"], ensure_ascii=False))
        typer.echo("Links by type:    " + json.dumps(res["links_by_type"], ensure_ascii=False))
    finally:
        kb.close()


@code_app.command("locate")
def code_locate(
    query: Annotated[str, typer.Argument(help="Semantic or symbol query (Chinese/English).")],
    repo: Annotated[str | None, typer.Option("--repo", "-r")] = None,
    entity_type: Annotated[str | None, typer.Option("--type", "-t")] = None,
    capability: Annotated[str | None, typer.Option("--capability", "-c")] = None,
    min_maturity: Annotated[float, typer.Option("--min-maturity")] = 0.0,
    top_k: Annotated[int, typer.Option("--top-k", "-k", min=1, max=50)] = 8,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Semantically locate mature Python symbols with exact file:line provenance."""
    kb = _open_kb(data_dir)
    try:
        rows = kb.locate_code(
            query,
            repo=repo,
            entity_type=entity_type,
            capability=capability,
            min_maturity=min_maturity,
            top_k=top_k,
        )
        if as_json:
            typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))
            return
        if not rows:
            typer.echo("No matching code symbols found.")
            return
        for idx, row in enumerate(rows, start=1):
            loc = f"{row['rel_path']}:L{row['start_line']}-L{row['end_line']}"
            typer.echo(
                f"[{idx}] {row['name']} [{row['entity_type']}]  {loc}  "
                f"score={row['combined_score']:.3f}  maturity={row['maturity_score']:.2f}  "
                f"tests={row['test_count']}"
            )
            if row["capabilities"]:
                typer.echo(f"    capabilities: {', '.join(row['capabilities'])}")
            typer.echo(f"    fqn: {row['fqn']}")
    finally:
        kb.close()


@code_app.command("trace")
def code_trace(
    source: Annotated[str, typer.Argument(help="Source symbol name or FQN.")],
    target: Annotated[str, typer.Argument(help="Target symbol name or FQN.")],
    max_depth: Annotated[int, typer.Option("--max-depth")] = 6,
    repo: Annotated[str | None, typer.Option("--repo", "-r")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Trace directed call/import/inheritance paths between two Python symbols."""
    kb = _open_kb(data_dir)
    try:
        res = kb.trace_code(source, target, max_depth=max_depth, repo=repo)
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        if not res.get("found"):
            typer.echo(f"No path found between {source!r} and {target!r}.")
            return
        for idx, path in enumerate(res["paths"], start=1):
            typer.echo(f"Path #{idx} ({path['hops']} hop(s)):")
            for step in path["steps"]:
                ev = (
                    f" ({step['evidence_file']}:L{step['evidence_line']})"
                    if step.get("evidence_file")
                    else ""
                )
                typer.echo(f"  {step['from']} --[{step['relation']}]--> {step['to']}{ev}")
    finally:
        kb.close()


@code_app.command("impact")
def code_impact_cmd(
    symbol: Annotated[str, typer.Argument(help="Symbol name or FQN to analyze.")],
    max_depth: Annotated[int, typer.Option("--max-depth")] = 4,
    repo: Annotated[str | None, typer.Option("--repo", "-r")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Analyze callers, exposed endpoints, and tests impacted if a symbol changes."""
    kb = _open_kb(data_dir)
    try:
        res = kb.code_impact(symbol, max_depth=max_depth, repo=repo)
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        if not res.get("found"):
            typer.echo(res.get("error", "Symbol not found."), err=True)
            raise typer.Exit(code=1)
        sym = res["symbol"]
        s = res["summary"]
        typer.echo(
            f"Impact for {sym['fqn']} (risk={res['risk_level']}): "
            f"{s['direct_count']} direct, {s['transitive_count']} transitive, "
            f"{s['endpoint_count']} endpoint(s), {s['test_count']} test module(s)."
        )
        for item in res["direct_callers"][:10]:
            typer.echo(f"  direct [{item['via_relation']}]: {item['fqn']}")
        for ep in res["affected_endpoints"][:10]:
            typer.echo(f"  endpoint: {ep['name']} ({ep['rel_path']}:L{ep['start_line']})")
    finally:
        kb.close()


@code_app.command("closure")
def code_closure_cmd(
    entries: Annotated[list[str], typer.Argument(help="One or more entry symbol names or FQNs.")],
    max_depth: Annotated[int, typer.Option("--max-depth")] = 8,
    repo: Annotated[str | None, typer.Option("--repo", "-r")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Compute minimal self-contained dependency closure and boundary couplings."""
    kb = _open_kb(data_dir)
    try:
        res = kb.code_closure(entries, max_depth=max_depth, repo=repo)
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Closure: {len(res['internal_symbols'])} symbol(s), "
            f"{len(res['internal_modules'])} module(s), "
            f"{len(res['external_packages'])} external pkg(s), "
            f"{len(res['boundary_couplings'])} boundary coupling(s), "
            f"{len(res['supporting_tests'])} test module(s)."
        )
        for sym in res["internal_symbols"]:
            tag = " [entry]" if sym.get("is_entry") else ""
            typer.echo(f"  - {sym['fqn']} (L{sym['start_line']}-L{sym['end_line']}){tag}")
    finally:
        kb.close()


@code_app.command("insights")
def code_insights_cmd(
    repo: Annotated[str | None, typer.Option("--repo", "-r")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Inspect circular imports, mature reusable hubs, hotspots, and capability inventory."""
    kb = _open_kb(data_dir)
    try:
        res = kb.code_insights(repo=repo)
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Scope={res['scope']} | symbols={res['production_symbols']} | "
            f"import_cycles={len(res['circular_module_imports'])} | "
            f"capabilities={len(res['capabilities'])}"
        )
        typer.echo("\nTop Mature Reusable Hubs:")
        for hub in res["reusable_mature_hubs"][:8]:
            typer.echo(
                f"  - {hub['name']} [{hub['entity_type']}] maturity={hub['maturity_score']:.2f} "
                f"in_degree={hub['in_degree']} tests={hub['test_count']} ({hub['rel_path']})"
            )
    finally:
        kb.close()


@code_app.command("recompose")
def code_recompose_cmd(
    requirement: Annotated[str, typer.Argument(help="Coding task or requirement description.")],
    entry: Annotated[
        list[str] | None, typer.Option("--entry", "-e", help="Explicit symbol FQN(s).")
    ] = None,
    capability: Annotated[
        list[str] | None, typer.Option("--capability", "-c", help="Target capability slug(s).")
    ] = None,
    repo: Annotated[str | None, typer.Option("--repo", "-r")] = None,
    target_package: Annotated[str, typer.Option("--package", "-p")] = "recomposed_app",
    min_maturity: Annotated[float, typer.Option("--min-maturity")] = 0.45,
    max_components: Annotated[int, typer.Option("--max-components")] = 5,
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", "-o", help="Write assembled scaffold & blueprint to directory."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Select mature code, resolve dependencies, and assemble a provenance-tracked scaffold."""
    kb = _open_kb(data_dir)
    try:
        res = kb.recompose_code(
            requirement,
            entry_fqns=entry,
            capabilities=capability,
            repo=repo,
            target_package=target_package,
            min_maturity=min_maturity,
            max_components=max_components,
            write_to=out_dir,
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(res["blueprint_markdown"])
        if res["written_paths"]:
            typer.echo(f"Wrote {len(res['written_paths'])} file(s) to {out_dir}")
    finally:
        kb.close()


@code_app.command("drive-push")
def code_drive_push(
    repo_path: Annotated[
        Path, typer.Argument(help="Local repository path to archive onto Google Drive.")
    ],
    name: Annotated[str | None, typer.Option("--name", "-n")] = None,
    snapshot: Annotated[
        bool,
        typer.Option("--snapshot/--no-snapshot", help="Also sync SQLite DB & code-ontology.json."),
    ] = True,
    data_dir: DataDirOption = None,
) -> None:
    """Archive a repository tarball + manifest (and optional SQLite snapshot) to Google Drive."""
    kb = _open_kb(data_dir)
    try:
        res = kb.push_repo_to_drive(repo_path, repo_name=name, include_snapshot=snapshot)
        typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
    finally:
        kb.close()


@code_app.command("drive-pull")
def code_drive_pull(
    repo_name: Annotated[str, typer.Argument(help="Repository name stored in Google Drive.")],
    dest_dir: Annotated[Path, typer.Argument(help="Destination directory to unpack into.")],
    ingest: Annotated[
        bool, typer.Option("--ingest", help="Automatically index the pulled Python repository.")
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Download and safely unpack a repository from Google Drive (optionally indexing it)."""
    kb = _open_kb(data_dir)
    try:
        res = kb.pull_repo_from_drive(repo_name, dest_dir, auto_ingest=ingest)
        typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
    finally:
        kb.close()


@code_app.command("github-search")
def code_github_search(
    query: Annotated[str, typer.Argument(help="Natural-language or symbol query for GitHub.")],
    language: Annotated[str, typer.Option("--language", "-l")] = "python",
    limit: Annotated[int, typer.Option("--limit", "-k")] = 5,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Search public GitHub repositories & source files when local Code Ontology misses."""
    kb = _open_kb(data_dir)
    try:
        res = kb.search_github_code(query, language=language, limit=limit)
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(f"GitHub query: {res['search_query']} (lang={res['language']})")
        typer.echo("Repositories:")
        for r in res["repositories"]:
            typer.echo(
                f"  - {r['full_name']} (stars={r['stars']}, license={r['license'] or 'n/a'}) "
                f"{r['url']}"
            )
            if r["description"]:
                typer.echo(f"    {r['description']}")
        if res["code_matches"]:
            typer.echo("Code matches:")
            for c in res["code_matches"]:
                typer.echo(f"  - {c['repo']} :: {c['path']}  ({c['url']})")
    finally:
        kb.close()


@code_app.command("ingest-github")
def code_ingest_github(
    owner_repo: Annotated[str, typer.Argument(help="Public GitHub repo in 'owner/repo' format.")],
    name: Annotated[str | None, typer.Option("--name", "-n")] = None,
    include_tests: Annotated[bool, typer.Option("--tests/--no-tests")] = True,
    push_drive: Annotated[bool, typer.Option("--push-drive")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Shallow-clone a public GitHub Python repository and index it into the Code Ontology."""
    kb = _open_kb(data_dir)
    try:
        stats = kb.ingest_github_repo(
            owner_repo,
            repo_name=name,
            include_tests=include_tests,
            push_to_drive=push_drive,
        )
        typer.echo(json.dumps(stats, ensure_ascii=False, indent=2))
    finally:
        kb.close()


@code_app.command("verify")
def code_verify(
    goal: Annotated[str, typer.Argument(help="Target capability or business goal to verify.")],
    repo: Annotated[str | None, typer.Option("--repo", "-r")] = None,
    target_package: Annotated[str, typer.Option("--package", "-p")] = "verified_pkg",
    github_fallback: Annotated[bool, typer.Option("--github-fallback/--no-github-fallback")] = True,
    min_maturity: Annotated[float, typer.Option("--min-maturity")] = 0.45,
    isolated_import: Annotated[bool, typer.Option("--isolated-import/--no-isolated-import")] = True,
    out_dir: Annotated[Path | None, typer.Option("--out-dir", "-o")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Run the 4-stage Code Ontology verification loop (query/reason/recompose/improve)."""
    kb = _open_kb(data_dir)
    try:
        report = kb.verify_code_ontology(
            goal,
            repo=repo,
            target_package=target_package,
            github_fallback=github_fallback,
            min_maturity=min_maturity,
            run_isolated_import=isolated_import,
            write_to=out_dir,
        )
        if as_json:
            typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
            return
        s = report["summary"]
        typer.echo(
            f"Goal: {report['goal']} | ready={report['overall_ready']} | "
            f"1_query={s['query_status']} 2_reason={s['reason_status']} "
            f"3_recompose={s['recompose_status']} | P0={s['p0_defects']} P1={s['p1_defects']}"
        )
        q1 = report["step_1_query"]
        typer.echo(
            f"[1] Query: confidence={q1['confidence']} "
            f"(top_rel={q1['top_relevance']:.2f}, hits={q1['local_hit_count']}, "
            f"github_fallback={q1['github_fallback_triggered']})"
        )
        for h in q1["top_local_hits"][:3]:
            typer.echo(
                f"    - {h['name']} [{h['entity_type']}] {h['location']} "
                f"rel={h['relevance_score']:.2f} mat={h['maturity_score']:.2f}"
            )
        if q1.get("github_fallback"):
            for r in q1["github_fallback"].get("repositories", [])[:3]:
                typer.echo(f"    [GitHub] {r['full_name']} (stars={r['stars']}) {r['url']}")
        r2 = report["step_2_reason"]
        typer.echo(
            f"[2] Reason: status={r2['status']} cycles={r2['circular_import_count']} "
            f"closure={r2.get('closure', {}).get('internal_symbol_count', 0)} syms "
            f"impact_endpoints={r2.get('impact', {}).get('affected_endpoints', 0)}"
        )
        r3 = report["step_3_recompose"]
        iso_ok = (r3.get("isolated_runtime_import") or {}).get("ok")
        typer.echo(
            f"[3] Recompose: status={r3['status']} "
            f"files={r3.get('assembled_file_count', 0)} isolated_import_ok={iso_ok}"
        )
        typer.echo("[4] Improvements:")
        for imp in report["step_4_improvements"]:
            typer.echo(f"    [{imp['priority']}][{imp['stage']}] {imp['issue']}")
            typer.echo(f"       -> {imp['recommendation']}")
    finally:
        kb.close()


@app.command("dissect")
def dissect(
    target: Annotated[
        str,
        typer.Argument(help="Local document file path to upload & dissect, or existing doc ID."),
    ],
    as_json: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
    compile_wiki: Annotated[bool, typer.Option("--wiki/--no-wiki")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Dissect any document into entity properties, link states, business rules, and constraints."""
    kb = _open_kb(data_dir)
    try:
        candidate_path = Path(target)
        if candidate_path.is_file():
            ingested = kb.ingest_file(candidate_path, compile_wiki=compile_wiki)
            doc_id = ingested["document_id"]
        else:
            doc_id = target

        report = kb.get_document_dissection(doc_id)
        if report is None:
            typer.echo(f"Document or file not found: {target}", err=True)
            raise typer.Exit(code=1)

        if as_json:
            typer.echo(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return

        s = report.summary
        typer.echo(
            f"Document: {report.title} ({report.document_id}) | "
            f"entities={s['entity_count']} (with_props={s['entities_with_properties']}) | "
            f"links={s['link_count']} | rules={s['rule_count']} | "
            f"constraints={s['constraint_count']}"
        )
        typer.echo("\n[1] 实体与属性 (Entities & Properties):")
        for e in report.entities:
            props_str = json.dumps(e["properties"], ensure_ascii=False) if e["properties"] else "{}"
            typer.echo(f"  - {e['name']} [{e['entity_type']}] props={props_str}")

        typer.echo(f"\n[2] Link 状态 (Link States: {s.get('link_status_counts', {})}):")
        for lk in report.links:
            cond = f" IF ({lk['condition']})" if lk.get("condition") else ""
            typer.echo(
                f"  - {lk['source']} --[{lk['relation_type']} | status={lk['status']}]--> "
                f"{lk['target']}{cond}"
            )

        typer.echo("\n[3] 业务规则 (Rules):")
        for idx, r in enumerate(report.rules, start=1):
            cond = f"IF ({r.condition}) => " if r.condition else ""
            typer.echo(f"  {idx}. [{r.rule_type} | {r.modality} | {r.status}] {cond}{r.action}")

        typer.echo("\n[4] 约束条件 (Constraints):")
        for idx, c in enumerate(report.constraints, start=1):
            typer.echo(f"  {idx}. [{c.constraint_type} | {c.severity} | {c.status}] {c.expression}")
    finally:
        kb.close()


@app.command("evaluate")
def evaluate_cmd(
    targets: Annotated[
        list[str] | None,
        typer.Argument(
            help="Optional file path(s) to ingest & evaluate, or a single existing doc ID.",
        ),
    ] = None,
    kb_wide: Annotated[
        bool,
        typer.Option("--kb-wide", help="Evaluate constraints across all documents in the KB."),
    ] = False,
    warning_pct: Annotated[
        float,
        typer.Option("--warning-pct", help="Headroom % threshold below which a warning triggers."),
    ] = 10.0,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON report.")] = False,
    export_path: Annotated[
        Path | None,
        typer.Option("--export", help="Export scorecard to a .md or .json file."),
    ] = None,
    compile_wiki: Annotated[bool, typer.Option("--wiki/--no-wiki")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Evaluate dissected ontology constraints against entity properties with safety margins."""
    from doc_tor.ontology.evaluator import format_compliance_markdown

    kb = _open_kb(data_dir)
    try:
        doc_id: str | None = None
        target_list = list(targets or [])
        if target_list:
            ingested_ids: list[str] = []
            for item in target_list:
                p = Path(item)
                if p.is_file():
                    res = kb.ingest_file(p, compile_wiki=compile_wiki)
                    ingested_ids.append(res["document_id"])
                elif len(target_list) == 1:
                    doc_id = item
                else:
                    typer.echo(f"File not found: {item}", err=True)
                    raise typer.Exit(code=1)
            if ingested_ids and not kb_wide:
                doc_id = ingested_ids[0] if len(ingested_ids) == 1 else None

        if kb_wide:
            doc_id = None

        report = kb.evaluate_compliance(
            document_id=doc_id,
            warning_headroom_pct=warning_pct,
        )
        if report is None:
            typer.echo(f"Document not found: {doc_id}", err=True)
            raise typer.Exit(code=1)

        if export_path is not None:
            export_path.parent.mkdir(parents=True, exist_ok=True)
            if export_path.suffix.lower() == ".json":
                export_path.write_text(
                    json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            else:
                export_path.write_text(format_compliance_markdown(report), encoding="utf-8")

        if as_json:
            typer.echo(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return

        c = report.counts
        typer.echo(
            f"Compliance Scorecard: {report.title} [{report.scope}] | "
            f"Score={report.score:.1f}/100 (Grade {report.grade}) | "
            f"pass={c.get('pass', 0)} warning={c.get('warning', 0)} "
            f"breach={c.get('breach', 0)} missing={c.get('missing', 0)} info={c.get('info', 0)}"
        )
        if report.alerts:
            typer.echo("\n[红线预警 / 关注清单 (Alerts)]:")
            for idx, al in enumerate(report.alerts, start=1):
                typer.echo(
                    f"  {idx}. [{al['level'].upper()}] {al['entity']}.{al['property']} | "
                    f"{al['message']}"
                )
        typer.echo("\n[约束校验明细 (Constraint Checks)]:")
        for idx, chk in enumerate(report.checks, start=1):
            ent = chk.matched_entity or chk.target_entity or "-"
            prop = chk.matched_property or chk.target_property or "-"
            margin = f" | margin={chk.margin_display}" if chk.margin_display else ""
            actual = f" | actual={chk.actual_value}" if chk.actual_value else ""
            typer.echo(
                f"  {idx}. [{chk.status.upper()}] {ent}.{prop} "
                f"({chk.operator} {chk.expected_value}){actual}{margin}"
            )
        if export_path is not None:
            typer.echo(f"\nExported report to: {export_path}")
    finally:
        kb.close()


@app.command("diff")
def diff_cmd(
    base: Annotated[
        str, typer.Argument(help="Baseline (earlier) document file path or existing doc ID.")
    ],
    target: Annotated[
        str, typer.Argument(help="Target (newer) document file path or existing doc ID.")
    ],
    as_json: Annotated[bool, typer.Option("--json", help="Emit structured JSON diff.")] = False,
    export_path: Annotated[
        Path | None,
        typer.Option("--export", help="Export diff report to a .md or .json file."),
    ] = None,
    compile_wiki: Annotated[bool, typer.Option("--wiki/--no-wiki")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Compare dissected properties, link states, rules, and constraints across two periods."""
    from doc_tor.ontology.diff import format_diff_markdown

    kb = _open_kb(data_dir)
    try:
        base_p = Path(base)
        base_id = (
            kb.ingest_file(base_p, compile_wiki=compile_wiki)["document_id"]
            if base_p.is_file()
            else base
        )
        target_p = Path(target)
        target_id = (
            kb.ingest_file(target_p, compile_wiki=compile_wiki)["document_id"]
            if target_p.is_file()
            else target
        )

        report = kb.diff_documents(base_id, target_id)
        if report is None:
            typer.echo(f"One or both documents not found: {base} vs {target}", err=True)
            raise typer.Exit(code=1)

        if export_path is not None:
            export_path.parent.mkdir(parents=True, exist_ok=True)
            if export_path.suffix.lower() == ".json":
                export_path.write_text(
                    json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            else:
                export_path.write_text(format_diff_markdown(report), encoding="utf-8")

        if as_json:
            typer.echo(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return

        s = report.summary
        typer.echo(
            f"Ontology Diff: {report.base_title} -> {report.target_title} | "
            f"props(changed={s['properties_changed']}, +{s['properties_added']}, "
            f"-{s['properties_removed']}) | links(transition={s['links_status_changed']}, "
            f"+{s['links_added']}, -{s['links_removed']}) | alerts={s['trend_alerts']}"
        )
        if report.trend_alerts:
            typer.echo("\n[趋势预警 / 状态跃迁 (Trend Alerts)]:")
            for idx, al in enumerate(report.trend_alerts, start=1):
                typer.echo(f"  {idx}. [{al['level'].upper()}] {al['message']}")
        if report.property_deltas:
            typer.echo("\n[实体属性变化 (Property Deltas)]:")
            for d in report.property_deltas[:25]:
                delta = f" ({d.delta_display})" if d.delta_display else ""
                typer.echo(
                    f"  - [{d.change_type}] {d.entity_name}.{d.property_key}: "
                    f"{d.base_value or '-'} -> {d.target_value or '-'}{delta}"
                )
        if report.link_changes:
            typer.echo("\n[Link 状态变化 (Link Changes)]:")
            for lc in report.link_changes[:20]:
                st = (
                    f"{lc.base_status} -> {lc.target_status}"
                    if lc.change_type == "status_changed"
                    else (lc.target_status or lc.base_status)
                )
                typer.echo(
                    f"  - [{lc.change_type}] {lc.source} --[{lc.relation_type}]--> "
                    f"{lc.target} ({st})"
                )
        if export_path is not None:
            typer.echo(f"\nExported diff report to: {export_path}")
    finally:
        kb.close()


@app.command(name="linkml")
def linkml_cmd(
    source: Annotated[
        str | None,
        typer.Argument(help="Document file path or existing doc ID (omit with --all)."),
    ] = None,
    export_all: Annotated[
        bool, typer.Option("--all", help="Compile the entire knowledge base into one LinkML model.")
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Write LinkML YAML schema to this file path."),
    ] = None,
    data_out: Annotated[
        Path | None,
        typer.Option("--data-out", help="Write conforming LinkML data instances YAML/JSON."),
    ] = None,
    use_llm: Annotated[
        bool, typer.Option("--llm/--no-llm", help="Enable optional LLM semantic enrichment.")
    ] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Emit full JSON bundle (schema + data instances).")
    ] = False,
    compile_wiki: Annotated[bool, typer.Option("--wiki/--no-wiki")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Model any document (or the whole KB) into a LinkML schema + conforming data instances."""
    kb = _open_kb(data_dir)
    try:
        if export_all or not source:
            built = kb.export_kb_linkml()
        else:
            src_path = Path(source)
            doc_id = (
                kb.ingest_file(src_path, compile_wiki=compile_wiki)["document_id"]
                if src_path.is_file()
                else source
            )
            built = kb.export_document_linkml(doc_id, use_llm=use_llm or None)
            if built is None:
                typer.echo(f"Document not found: {source}", err=True)
                raise typer.Exit(code=1)

        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(built.yaml_text, encoding="utf-8")

        if data_out is not None:
            data_out.parent.mkdir(parents=True, exist_ok=True)
            if data_out.suffix.lower() == ".json":
                data_out.write_text(
                    json.dumps(built.data_model, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            else:
                data_out.write_text(built.data_yaml_text, encoding="utf-8")

        if as_json:
            typer.echo(json.dumps(built.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return

        if out is None and data_out is None:
            typer.echo(built.yaml_text)
            return

        s = built.stats
        status_label = (
            "VALID" if built.valid else f"INVALID ({len(built.validation_issues)} issues)"
        )
        typer.echo(
            f"LinkML Model [{status_label}]: {built.schema_name} | "
            f"classes={s.get('classes', 0)} (domain={s.get('domain_classes', 0)}) | "
            f"slots={s.get('slots', 0)} | enums={s.get('enums', 0)} | "
            f"rules={s.get('rules', 0)} | data_instances={s.get('data_instances', 0)}"
        )
        if out is not None:
            typer.echo(f"  Schema YAML -> {out}")
        if data_out is not None:
            typer.echo(f"  Data YAML   -> {data_out}")
    finally:
        kb.close()


@ontology_app.command("domains")
def ontology_domains_cmd(
    query: Annotated[str | None, typer.Option("--query", "-q")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """List dynamically evolved BusinessDomains and their live ontology counts."""
    from doc_tor.ontology.query import DomainQueryRequest

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.query_domains(DomainQueryRequest(query=query, page_size=200))
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Dynamic Business Domains (ontology rev #{res['ontology_revision']}, "
            f"total={res['total_count']}):"
        )
        for d in res["data"]:
            lock_tag = " [LOCKED]" if d["locked"] else ""
            typer.echo(
                f"  - {d['api_name']} ({d['display_name']}){lock_tag} v{d['version']} | "
                f"docs={d['document_count']} objects={d['object_count']} "
                f"links={d['link_count']} rules={d['rule_count']} "
                f"constraints={d['constraint_count']}"
            )
    finally:
        kb.close()


@ontology_app.command("object-types")
def ontology_object_types_cmd(
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    query: Annotated[str | None, typer.Option("--query", "-q")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """List dynamically evolved Palantir-style ObjectTypes."""
    kb = _open_kb(data_dir)
    try:
        items = kb.ontology_query.list_object_types(domain=domain, query=query)
        if as_json:
            typer.echo(json.dumps(items, ensure_ascii=False, indent=2))
            return
        for item in items:
            doms = ", ".join(item.get("domain_api_names") or []) or "-"
            props = ", ".join(p["name"] for p in (item.get("properties") or [])[:8]) or "-"
            typer.echo(
                f"- {item['name']} (v{item.get('version', 1)}, "
                f"instances={item['instance_count']}, domains=[{doms}]): props=[{props}]"
            )
    finally:
        kb.close()


@ontology_app.command("link-types")
def ontology_link_types_cmd(
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    source_type: Annotated[str | None, typer.Option("--source-type")] = None,
    target_type: Annotated[str | None, typer.Option("--target-type")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """List dynamically evolved first-class LinkTypes with cardinality and statuses."""
    kb = _open_kb(data_dir)
    try:
        items = kb.ontology_query.list_link_types(
            domain=domain, source_type=source_type, target_type=target_type
        )
        if as_json:
            typer.echo(json.dumps(items, ensure_ascii=False, indent=2))
            return
        for item in items:
            src = "/".join(item.get("source_object_types") or ["*"])
            tgt = "/".join(item.get("target_object_types") or ["*"])
            statuses = ",".join(item.get("allowed_statuses") or [])
            typer.echo(
                f"- {item['api_name']} ({item.get('cardinality')}, count={item['link_count']}): "
                f"{src} -> {tgt} | statuses=[{statuses}]"
            )
    finally:
        kb.close()


@ontology_app.command("evolution")
def ontology_evolution_cmd(
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 30,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Inspect dynamic ontology schema evolution history."""
    kb = _open_kb(data_dir)
    try:
        events = kb.graph_store.list_evolution_events(domain=domain, limit=limit)
        if as_json:
            dumped = [e.model_dump(mode="json") for e in events]
            typer.echo(json.dumps(dumped, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Ontology Evolution Log (rev #{kb.graph_store.get_ontology_revision()}, "
            f"{len(events)} event(s)):"
        )
        for ev in events:
            typer.echo(
                f"  [rev#{ev.schema_version}] ({ev.trigger}/{ev.event_type}) "
                f"{ev.domain_api_name or '*'}: {ev.summary}"
            )
    finally:
        kb.close()


@ontology_app.command("rebuild")
def ontology_rebuild_cmd(
    llm: Annotated[bool, typer.Option("--llm", help="Use LLM for domain classification.")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Rebuild dynamic BusinessDomains, ObjectTypes, and LinkTypes from all stored documents."""
    kb = _open_kb(data_dir)
    try:
        summary = kb.rebuild_dynamic_ontology(use_llm=llm)
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Rebuilt dynamic ontology (rev #{summary['ontology_revision']}): "
            f"docs={summary['documents_processed']} | domains={summary['domains']} | "
            f"object_types={summary['object_types']} | link_types={summary['link_types']}"
        )
    finally:
        kb.close()


@ontology_app.command("merge-domain")
def ontology_merge_domain_cmd(
    source: Annotated[str, typer.Argument(help="Source domain api_name to merge and remove.")],
    target: Annotated[str, typer.Argument(help="Target domain api_name to keep.")],
    data_dir: DataDirOption = None,
) -> None:
    """Merge one BusinessDomain into another and migrate all document/type references."""
    kb = _open_kb(data_dir)
    try:
        merged = kb.ontology_evolution.merge_domains(source, target)
        typer.echo(
            f"Merged '{source}' into '{merged.api_name}' ({merged.display_name}, "
            f"docs={len(merged.source_doc_ids)}, v{merged.version})."
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        kb.close()


# -- Palantir-style Unified Ontology Query CLI (`doc-tor query ...`) --


@query_app.command("domains")
def query_domains_cli(
    query: Annotated[str | None, typer.Option("--query", "-q")] = None,
    include_schema: Annotated[bool, typer.Option("--schema")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Unified Business Domain query."""
    from doc_tor.ontology.query import DomainQueryRequest

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.query_domains(
            DomainQueryRequest(query=query, include_schema=include_schema, page_size=100)
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        for d in res["data"]:
            typer.echo(
                f"- {d['api_name']} ({d['display_name']}) | docs={d['document_count']} "
                f"objects={d['object_count']} links={d['link_count']} "
                f"rules={d['rule_count']} constraints={d['constraint_count']}"
            )
    finally:
        kb.close()


@query_app.command("objects")
def query_objects_cli(
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    object_type: Annotated[list[str] | None, typer.Option("--type", "-t")] = None,
    q: Annotated[str | None, typer.Option("--query", "-q")] = None,
    period: Annotated[
        str | None,
        typer.Option("--period", help="Effective reporting period overlay (e.g. 2026-Q3)."),
    ] = None,
    semantic: Annotated[
        bool,
        typer.Option(
            "--semantic/--no-semantic",
            help="Enable or disable 4-channel hybrid semantic vector recall.",
        ),
    ] = True,
    where: Annotated[
        list[str] | None,
        typer.Option("--where", "-w", help="Filter expr, e.g. 'cet1_ratio>=15' (repeatable)."),
    ] = None,
    group_by: Annotated[str | None, typer.Option("--group-by")] = None,
    include: Annotated[list[str] | None, typer.Option("--include")] = None,
    include_facts: Annotated[
        bool,
        typer.Option(
            "--include-facts",
            help="Attach multi-period property_facts and periods to matched objects.",
        ),
    ] = False,
    page_token: Annotated[
        str | None,
        typer.Option("--page-token", help="Snapshot-consistent pagination cursor token."),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 30,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Unified Entity / ObjectSet query with unit-aware --where predicates and --group-by."""
    from doc_tor.ontology.query import (
        AggregationSpec,
        ObjectQueryRequest,
        WhereFilter,
        parse_where_expression,
    )

    try:
        where_ast: WhereFilter | None = None
        if where:
            parsed_filters = [parse_where_expression(expr) for expr in where]
            where_ast = (
                parsed_filters[0] if len(parsed_filters) == 1 else WhereFilter(and_=parsed_filters)
            )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    include_list = list(include or [])
    if include_facts and "facts" not in include_list:
        include_list.append("facts")

    aggs = (
        [AggregationSpec(name=f"by_{group_by}", type="count", group_by=group_by)]
        if group_by
        else []
    )
    kb = _open_kb(data_dir)
    try:
        try:
            res = kb.ontology_query.query_objects(
                ObjectQueryRequest(
                    domain=domain,
                    object_types=list(object_type or []),
                    query=q,
                    semantic=semantic,
                    period=period,
                    where=where_ast,
                    include=include_list,
                    aggregations=aggs,
                    page_size=limit,
                    page_token=page_token,
                )
            )
        except ValueError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        period_tag = f", period={period}" if period else ""
        typer.echo(
            f"Objects matched: {res['total_count']} (showing {len(res['data'])}, "
            f"rev #{res['ontology_revision']}{period_tag})"
        )
        for obj in res["data"]:
            props_preview = ", ".join(
                f"{k}={v}" for k, v in list((obj.get("properties") or {}).items())[:4]
            )
            doms = ",".join(obj.get("domains") or [])
            typer.echo(
                f"  - [{obj['object_type']}] {obj['name']} (domains={doms}) "
                f"{'{ ' + props_preview + ' }' if props_preview else ''}"
            )
        if res.get("aggregations"):
            typer.echo(f"Aggregations: {json.dumps(res['aggregations'], ensure_ascii=False)}")
        if res.get("next_page_token"):
            typer.echo(f"Next page token: {res['next_page_token']}")
    finally:
        kb.close()


@query_app.command("timeline")
def query_timeline_cli(
    entity: Annotated[str, typer.Argument(help="Entity ID or name.")],
    property_key: Annotated[
        str | None,
        typer.Option(
            "--property",
            "-p",
            help="Optional property name or canonical metric filter.",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Inspect multi-period property fact trajectories and deltas for an entity."""
    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.get_entity_timeline(entity, property_key=property_key)
        if not res.get("found"):
            if as_json:
                typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                typer.echo(f"Entity not found: {entity}", err=True)
            raise typer.Exit(code=1)

        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return

        periods_str = ", ".join(res.get("periods") or []) or "-"
        typer.echo(
            f"Entity Timeline: {res['entity_name']} [{res.get('object_type')}] "
            f"(periods=[{periods_str}], rev #{res['ontology_revision']})"
        )
        trajectories = res.get("trajectories") or []
        if not trajectories:
            typer.echo("  No property facts recorded.")
            return
        for traj in trajectories:
            net = traj.get("net_delta")
            net_tag = f" (net_delta={net:+g})" if isinstance(net, (int, float)) else ""
            typer.echo(f"  - {traj['property_key']}{net_tag}:")
            for pt in traj.get("points") or []:
                per = pt.get("effective_period") or pt.get("as_of") or "latest"
                delta = pt.get("delta")
                delta_tag = f" [delta={delta:+g}]" if isinstance(delta, (int, float)) else ""
                typer.echo(f"      [{per}] {pt['value']}{delta_tag}")
    finally:
        kb.close()


@query_app.command("object-set")
def query_object_set_cli(
    spec_json_or_path: Annotated[
        str,
        typer.Argument(
            help="ObjectSetPipelineRequest JSON string or path to a JSON specification file."
        ),
    ],
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Execute a composable multi-step Palantir ObjectSet algebraic & search_around pipeline."""
    from doc_tor.ontology.kinetic import ObjectSetPipelineRequest

    raw_text = spec_json_or_path.strip()
    if not raw_text.startswith("{") and len(raw_text) < 1024:
        spec_path = Path(raw_text)
        if spec_path.is_file():
            raw_text = spec_path.read_text(encoding="utf-8")

    try:
        parsed_spec = json.loads(raw_text)
        req = ObjectSetPipelineRequest.model_validate(parsed_spec)
    except Exception as exc:
        typer.echo(f"Error parsing ObjectSet spec: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    kb = _open_kb(data_dir)
    try:
        try:
            res = kb.ontology_query.query_object_set(req)
        except ValueError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return

        trace_parts = [
            f"{st['op']}({st['input_count']}->{st['output_count']})"
            for st in (res.get("step_trace") or [])
        ]
        typer.echo(
            f"ObjectSet Pipeline matched: {res['total_count']} "
            f"(rev #{res['ontology_revision']}, trace={' -> '.join(trace_parts)})"
        )
        for obj in res["data"]:
            hop_tag = (
                f", hop={obj['hop_distance']}" if obj.get("hop_distance") is not None else ""
            )
            typer.echo(f"  - [{obj['object_type']}] {obj['name']}{hop_tag}")
    finally:
        kb.close()


@query_app.command("links")
def query_links_cli(
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    link_type: Annotated[list[str] | None, typer.Option("--type", "-t")] = None,
    status: Annotated[list[str] | None, typer.Option("--status", "-s")] = None,
    source_type: Annotated[list[str] | None, typer.Option("--source-type")] = None,
    target_type: Annotated[list[str] | None, typer.Option("--target-type")] = None,
    q: Annotated[str | None, typer.Option("--query", "-q")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 30,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Unified stateful Relationship Edge query."""
    from doc_tor.ontology.query import LinkQueryRequest

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.query_links(
            LinkQueryRequest(
                domain=domain,
                link_types=list(link_type or []),
                statuses=list(status or []),
                source_object_types=list(source_type or []),
                target_object_types=list(target_type or []),
                query=q,
                page_size=limit,
            )
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(f"Links matched: {res['total_count']} (statuses={res['status_counts']})")
        for lk in res["data"]:
            cond = f" IF({lk['condition']})" if lk.get("condition") else ""
            typer.echo(
                f"  - {lk['source_name']} -[{lk['relation_type']} | {lk['status']}]-> "
                f"{lk['target_name']}{cond}"
            )
    finally:
        kb.close()


@query_app.command("around")
def query_around_cli(
    source: Annotated[str, typer.Argument(help="Starting object ID or entity name.")],
    link_type: Annotated[list[str] | None, typer.Option("--type", "-t")] = None,
    status: Annotated[list[str] | None, typer.Option("--status", "-s")] = None,
    direction: Annotated[str, typer.Option("--direction")] = "both",
    depth: Annotated[int, typer.Option("--depth")] = 1,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Palantir-style SearchAround multi-hop ObjectSet traversal."""
    from doc_tor.ontology.query import SearchAroundRequest

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.search_around(
            SearchAroundRequest(
                source_object_ids=[source],
                link_types=list(link_type or []),
                statuses=list(status or []),
                direction=direction,
                depth=depth,
            )
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"SearchAround depth={depth} ({direction}): "
            f"reached {res['target_count']} object(s) via {res['traversed_link_count']} link(s)"
        )
        for hop in res["hops"]:
            typer.echo(
                f"  [hop {hop['hop']}] {hop['from_name']} -[{hop['relation_type']}|"
                f"{hop['status']}]-> {hop['to_name']}"
            )
    finally:
        kb.close()


@query_app.command("paths")
def query_paths_cli(
    source: Annotated[str, typer.Argument(help="Source object ID or name.")],
    target: Annotated[str, typer.Argument(help="Target object ID or name.")],
    max_depth: Annotated[int, typer.Option("--max-depth")] = 4,
    directed: Annotated[bool, typer.Option("--directed")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Find shortest relationship paths between two ontology objects."""
    from doc_tor.ontology.query import PathQueryRequest

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.query_paths(
            PathQueryRequest(
                source=source, target=target, max_depth=max_depth, directed=directed
            )
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        if not res["found"]:
            typer.echo("No path found.")
            return
        for idx, p in enumerate(res["paths"], 1):
            chain = " -> ".join(n["name"] for n in p["nodes"])
            typer.echo(f"Path #{idx} ({p['hop_count']} hops): {chain}")
    finally:
        kb.close()


@query_app.command("rules")
def query_rules_cli(
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    modality: Annotated[list[str] | None, typer.Option("--modality", "-m")] = None,
    q: Annotated[str | None, typer.Option("--query", "-q")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 30,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Unified Business / Policy Rules query."""
    from doc_tor.ontology.query import RuleQueryRequest

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.query_rules(
            RuleQueryRequest(
                domain=domain, modalities=list(modality or []), query=q, page_size=limit
            )
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(f"Rules matched: {res['total_count']} (modalities={res['modality_counts']})")
        for r in res["data"]:
            typer.echo(f"  - [{r['modality']}] {r['name']} ({r['document_title']})")
    finally:
        kb.close()


@query_app.command("constraints")
def query_constraints_cli(
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    eval_status: Annotated[list[str] | None, typer.Option("--eval-status")] = None,
    severity: Annotated[list[str] | None, typer.Option("--severity")] = None,
    q: Annotated[str | None, typer.Option("--query", "-q")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 30,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Unified Constraints query joined with live compliance status."""
    from doc_tor.ontology.query import ConstraintQueryRequest

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.query_constraints(
            ConstraintQueryRequest(
                domain=domain,
                evaluation_statuses=list(eval_status or []),
                severities=list(severity or []),
                query=q,
                page_size=limit,
            )
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Constraints matched: {res['total_count']} (eval={res['evaluation_counts']})"
        )
        for c in res["data"]:
            ev = c.get("evaluation") or {}
            actual = ev.get("actual_value") or "-"
            typer.echo(
                f"  - [{c['evaluation_status'].upper()}] {c['target_entity']}."
                f"{c['target_property']} {c['operator']} {c['value']} (actual={actual})"
            )
    finally:
        kb.close()


@app.command("simulate")
def simulate_cmd(
    entity: Annotated[
        str | None,
        typer.Option("--entity", "-e", help="Target entity ID or name (existing or hypothetical)."),
    ] = None,
    object_type: Annotated[
        str,
        typer.Option("--type", "-t", help="ObjectType when simulating a hypothetical entity."),
    ] = "Concept",
    domain: Annotated[str | None, typer.Option("--domain", help="Optional domain scope.")] = None,
    set_prop: Annotated[
        list[str] | None,
        typer.Option("--set", "-s", help="Hypothetical property KEY=VALUE (repeatable)."),
    ] = None,
    add_link: Annotated[
        list[str] | None,
        typer.Option(
            "--add-link",
            help="Hypothetical link addition 'SRC:REL:TGT' or 'REL:TGT' (repeatable).",
        ),
    ] = None,
    remove_link: Annotated[
        list[str] | None,
        typer.Option(
            "--remove-link",
            help="Hypothetical link removal 'SRC:REL:TGT' or 'REL:TGT' (repeatable).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit simulation report as JSON.")] = (
        False
    ),
    data_dir: DataDirOption = None,
) -> None:
    """Run an in-memory Kinetic What-If guardrail simulation without mutating SQLite."""
    from doc_tor.ontology.kinetic import SimulateChangeRequest, SimulateLinkChange

    def _parse_link_arg(raw_spec: str) -> SimulateLinkChange:
        parts = [p.strip() for p in raw_spec.split(":")]
        if len(parts) == 2:
            rel, tgt = parts
            src = (entity or "").strip() or None
        elif len(parts) == 3:
            src_part, rel, tgt = parts
            src = src_part or (entity or "").strip() or None
        else:
            raise ValueError(
                f"Invalid link spec '{raw_spec}'. Expected 'REL:TGT' or 'SRC:REL:TGT'."
            )
        if not rel or not tgt:
            raise ValueError(
                f"Invalid link spec '{raw_spec}'. Both relation and target must be non-empty."
            )
        if src is None:
            raise ValueError(
                f"Link spec '{raw_spec}' omits source entity; pass --entity or use 'SRC:REL:TGT'."
            )
        return SimulateLinkChange(source=src, relation_type=rel.upper(), target=tgt)

    props: dict[str, str] = {}
    try:
        for item in set_prop or []:
            if "=" not in item:
                raise ValueError(f"Invalid --set '{item}'. Expected 'KEY=VALUE'.")
            k, v = item.split("=", 1)
            clean_k = k.strip()
            if not clean_k:
                raise ValueError(f"Invalid --set '{item}': empty property key.")
            props[clean_k] = v.strip()

        added_links = [_parse_link_arg(item) for item in (add_link or [])]
        removed_links = [_parse_link_arg(item) for item in (remove_link or [])]
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    kb = _open_kb(data_dir)
    try:
        res = kb.ontology_query.simulate_change(
            SimulateChangeRequest(
                entity=entity,
                object_type=object_type,
                domain=domain,
                set_properties=props,
                add_links=added_links,
                remove_links=removed_links,
            )
        )
        if as_json:
            typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
            return

        typer.echo(f"Verdict: {res['verdict'].upper()} | {res['summary']}")
        base_comp = res.get("baseline_compliance") or {}
        sim_comp = res.get("simulated_compliance") or {}
        typer.echo(
            f"Compliance Score: {base_comp.get('score')} ({base_comp.get('grade')}) -> "
            f"{sim_comp.get('score')} ({sim_comp.get('grade')})"
        )
        for reason in res.get("reasons") or []:
            typer.echo(f"  - {reason}")
    finally:
        kb.close()


@drive_app.command("status")
def drive_status_cmd(
    watch_id: Annotated[str | None, typer.Option("--watch", "-w")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Show Google Drive sync watches, pending/processed counts, and active job state."""
    kb = _open_kb(data_dir)
    try:
        st = kb.drive.get_status(watch_id=watch_id)
        if as_json:
            typer.echo(json.dumps(st, ensure_ascii=False, indent=2))
            return
        c = st["counts"]
        typer.echo(
            f"Drive Watches: {st['enabled_watches_count']}/{st['watches_count']} enabled | "
            f"Pending: {c['pending_total']} "
            f"(new={c['pending_new']}, updated={c['pending_updated']}) | "
            f"Processed: {c['processed']} | Failed: {c['failed']} | Missing: {c['missing_remote']}"
        )
    finally:
        kb.close()


@drive_app.command("watch-add")
def drive_watch_add_cmd(
    folder_ref: Annotated[
        str,
        typer.Argument(help="Google Drive folder URL, folder ID, or local synced Drive path."),
    ],
    name: Annotated[str, typer.Option("--name", "-n")] = "",
    provider: Annotated[str, typer.Option("--provider")] = "auto",
    domain: Annotated[str, typer.Option("--domain")] = "",
    tags: Annotated[str, typer.Option("--tags", help="Comma-separated default tags.")] = "",
    auto_mode: Annotated[
        str,
        typer.Option(
            "--auto-mode",
            help="manual_confirm | auto_on_scan | scheduled_background",
        ),
    ] = "manual_confirm",
    poll_seconds: Annotated[int, typer.Option("--poll-seconds")] = 300,
    no_subfolders: Annotated[bool, typer.Option("--no-subfolders")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Register a Google Drive folder to watch for new and updated documents."""
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
    kb = _open_kb(data_dir)
    try:
        watch = kb.drive.create_watch(
            name=name,
            folder_ref=folder_ref,
            provider=provider,
            include_subfolders=not no_subfolders,
            default_domain=domain,
            default_tags=tag_list,
            auto_process_mode=auto_mode,
            poll_interval_seconds=poll_seconds,
        )
        if as_json:
            typer.echo(json.dumps(watch.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Added Drive watch '{watch.name}' (id={watch.id}, mode={watch.auto_process_mode})"
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        kb.close()


@drive_app.command("watch-list")
def drive_watch_list_cmd(
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """List configured Google Drive watched folders."""
    kb = _open_kb(data_dir)
    try:
        watches = kb.drive.list_watches()
        if as_json:
            typer.echo(
                json.dumps(
                    [w.model_dump(mode="json") for w in watches],
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        if not watches:
            typer.echo("No Google Drive watched folders configured.")
            return
        for w in watches:
            flag = "ON" if w.enabled else "OFF"
            typer.echo(
                f"  - [{flag}] {w.name} (id={w.id}, provider={w.provider}, "
                f"mode={w.auto_process_mode}, ref={w.folder_ref})"
            )
    finally:
        kb.close()


@drive_app.command("watch-remove")
def drive_watch_remove_cmd(
    watch_id: Annotated[str, typer.Argument(help="Watch configuration ID.")],
    retract: Annotated[
        bool,
        typer.Option("--retract", help="Also retract ingested documents & ontology facts."),
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Remove a watched Google Drive folder configuration."""
    kb = _open_kb(data_dir)
    try:
        ok = kb.drive.delete_watch(watch_id, retract_documents=retract)
        if not ok:
            typer.echo(f"Watch '{watch_id}' not found.", err=True)
            raise typer.Exit(code=1)
        typer.echo(f"Removed Drive watch '{watch_id}'.")
    finally:
        kb.close()


@drive_app.command("scan")
def drive_scan_cmd(
    watch_id: Annotated[str | None, typer.Option("--watch", "-w")] = None,
    status: Annotated[str, typer.Option("--status", "-s")] = "all",
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Scan configured Google Drive folder(s) and list newly discovered unprocessed files."""
    kb = _open_kb(data_dir)
    try:
        res = kb.drive.scan(watch_id=watch_id, trigger="cli", wait_auto=True)
        items = kb.drive.list_items(watch_id=watch_id, status=status, limit=200)
        if as_json:
            typer.echo(
                json.dumps(
                    {
                        "scan": res,
                        "items": [it.model_dump(mode="json") for it in items],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        typer.echo(
            f"Scanned {res['scanned_watches']} watch(es): "
            f"new={res['pending_new']}, updated={res['pending_updated']}, "
            f"unchanged={res['unchanged']}, missing={res['missing_remote']}"
        )
        for it in items:
            typer.echo(f"  - [{it.sync_status.upper()}] {it.rel_path} ({it.size_bytes} B)")
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        kb.close()


@drive_app.command("process")
def drive_process_cmd(
    watch_id: Annotated[str | None, typer.Option("--watch", "-w")] = None,
    item_id: Annotated[list[str] | None, typer.Option("--item", "-i")] = None,
    retry_failed: Annotated[bool, typer.Option("--retry-failed")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Run automated ingestion and dynamic ontology extraction for pending Google Drive files."""
    kb = _open_kb(data_dir)
    try:
        job = kb.drive.start_processing(
            watch_id=watch_id,
            item_ids=list(item_id) if item_id else None,
            retry_failed=retry_failed,
            trigger="cli",
            wait=True,
        )
        if as_json:
            typer.echo(json.dumps(job.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Drive job {job.id[:8]} [{job.status}]: "
            f"completed={job.completed_items}/{job.total_items}, failed={job.failed_items} | "
            f"Ontology Rev #{job.ontology_revision_before} -> #{job.ontology_revision_after}"
        )
    finally:
        kb.close()


@drive_app.command("push-doc")
def drive_push_doc_cmd(
    path: Annotated[Path, typer.Argument(help="Local file to upload into watched Drive folder.")],
    watch_id: Annotated[str, typer.Option("--watch", "-w", help="Target Drive watch ID.")],
    subdir: Annotated[str, typer.Option("--subdir")] = "",
    as_json: Annotated[bool, typer.Option("--json")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Upload a local document into a configured Google Drive watched folder."""
    if not path.is_file():
        typer.echo(f"File not found: {path}", err=True)
        raise typer.Exit(code=1)
    kb = _open_kb(data_dir)
    try:
        uploaded = kb.drive.upload_to_watch(
            watch_id,
            filename=path.name,
            data=path.read_bytes(),
            rel_subdir=subdir,
        )
        if as_json:
            typer.echo(json.dumps(uploaded.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return
        typer.echo(f"Uploaded '{uploaded.rel_path}' (remote_id={uploaded.remote_file_id})")
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        kb.close()


@app.command("mcp")
def mcp_cmd(
    data_dir: DataDirOption = None,
    wiki_dir: WikiDirOption = None,
) -> None:
    """Run standard Model Context Protocol (MCP) JSON-RPC server over stdio."""
    from doc_tor.mcp.server import run_stdio_mcp_server

    kb = _open_kb(data_dir, wiki_dir=wiki_dir)
    try:
        run_stdio_mcp_server(kb)
    finally:
        kb.close()


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", "-p")] = 8000,
    data_dir: DataDirOption = None,
) -> None:
    """Start the FastAPI backend server."""
    from doc_tor.api.app import create_app

    settings = Settings(data_dir=data_dir) if data_dir is not None else Settings()
    fastapi_app = create_app(settings)
    uvicorn.run(fastapi_app, host=host, port=port)


if __name__ == "__main__":
    app()
