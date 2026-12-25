"""Typer CLI entrypoint for doc-tor."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from doc_tor.config import Settings
from doc_tor.ingestion.converter import EXTENSION_TO_FORMAT
from doc_tor.ingestion.url_loader import UrlFetchError
from doc_tor.llm import LLM_PRESETS, RERANKER_PRESETS
from doc_tor.models.retrieval import SearchMode
from doc_tor.models.wiki import WikiLintCategory, WikiPageType
from doc_tor.pipeline import KnowledgeBase

app = typer.Typer(
    name="doc-tor",
    help="Hybrid document knowledge base with ontology graph, RAG, and LLM Wiki.",
    no_args_is_help=True,
)
ontology_app = typer.Typer(help="Manage ontology types, entities, and links.")
wiki_app = typer.Typer(help="Compile, inspect, stamp, and lint the Markdown LLM Wiki.")
app.add_typer(ontology_app, name="ontology")
app.add_typer(wiki_app, name="wiki")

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

    typer.echo(
        "\nNote: GitHub Models is intentionally excluded (shut down on 2026-07-30)."
    )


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
        if not file_path.is_file() or file_path.suffix.lower() not in supported:
            continue
        resolved_file = file_path.resolve()
        if any(resolved_file.is_relative_to(ex) for ex in excluded_roots):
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
                typer.echo(
                    f"  [{entry['level'].upper()}] {entry['stage']}: {entry['message']}"
                )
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
