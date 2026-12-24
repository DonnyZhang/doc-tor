"""Typer CLI entrypoint for doc-tor."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from doc_tor.config import Settings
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
