"""Typer CLI entrypoint for doc-tor."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from doc_tor.config import Settings
from doc_tor.models.retrieval import SearchMode
from doc_tor.pipeline import KnowledgeBase

app = typer.Typer(
    name="doc-tor",
    help="Hybrid document knowledge base with ontology graph, RAG, and LLM Wiki.",
    no_args_is_help=True,
)
ontology_app = typer.Typer(help="Manage ontology types, entities, and links.")
wiki_app = typer.Typer(help="Compile, inspect, and lint the Markdown LLM Wiki.")
app.add_typer(ontology_app, name="ontology")
app.add_typer(wiki_app, name="wiki")

DataDirOption = Annotated[
    Path | None,
    typer.Option("--data-dir", "-d", help="Path to local doc-tor data directory."),
]


def _open_kb(data_dir: Path | None) -> KnowledgeBase:
    settings = Settings(data_dir=data_dir) if data_dir is not None else Settings()
    kb = KnowledgeBase(settings)
    kb.initialize()
    return kb


@app.command()
def init(data_dir: DataDirOption = None) -> None:
    """Initialize local database, directories, default ontology schema, and Wiki."""
    kb = _open_kb(data_dir)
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
) -> None:
    """Convert, parse, chunk, index, and extract ontology from a file or directory."""
    kb = _open_kb(data_dir)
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


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Search query text.")],
    mode: Annotated[SearchMode, typer.Option("--mode", "-m")] = SearchMode.HYBRID,
    top_k: Annotated[int, typer.Option("--top-k", "-k", min=1, max=50)] = 5,
    data_dir: DataDirOption = None,
) -> None:
    """Search the knowledge base using hybrid, fulltext, vector, or graph mode."""
    kb = _open_kb(data_dir)
    try:
        hits = kb.search(query, mode=mode, top_k=top_k)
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
def ask(
    question: Annotated[str, typer.Argument(help="Question to answer with RAG.")],
    mode: Annotated[SearchMode, typer.Option("--mode", "-m")] = SearchMode.HYBRID,
    top_k: Annotated[int, typer.Option("--top-k", "-k", min=1, max=50)] = 5,
    save_to_wiki: Annotated[
        bool, typer.Option("--save-to-wiki", help="Save the answer as a Wiki concept note.")
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Ask a grounded question over the hybrid knowledge base."""
    kb = _open_kb(data_dir)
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
def wiki_build(data_dir: DataDirOption = None) -> None:
    """Recompile all source and entity Wiki pages and rebuild index.md."""
    kb = _open_kb(data_dir)
    try:
        pages = kb.wiki.compile_all()
        typer.echo(f"Compiled {len(pages)} Wiki page(s) into {kb.settings.wiki_dir}")
    finally:
        kb.close()


@wiki_app.command("list")
def wiki_list(data_dir: DataDirOption = None) -> None:
    """List all Markdown pages in the local Wiki."""
    kb = _open_kb(data_dir)
    try:
        for page in kb.wiki_store.list_pages():
            typer.echo(f"- {page.slug} [{page.page_type.value}]: {page.title}")
    finally:
        kb.close()


@wiki_app.command("lint")
def wiki_lint(data_dir: DataDirOption = None) -> None:
    """Validate Wiki pages for broken wikilinks, orphans, and missing frontmatter."""
    kb = _open_kb(data_dir)
    try:
        issues = kb.wiki.lint()
        if not issues:
            typer.echo("Wiki lint passed: no issues found.")
            return
        for issue in issues:
            typer.echo(
                f"[{issue.severity.upper()}] {issue.code} ({issue.page_slug}): {issue.message}"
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
