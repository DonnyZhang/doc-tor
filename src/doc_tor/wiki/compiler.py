"""Wiki compiler generating cross-linked Markdown pages from documents, ontology, and RAG."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from doc_tor.ingestion.parser import parse_sections
from doc_tor.llm.base import LLMProvider
from doc_tor.models.document import utc_now
from doc_tor.models.retrieval import RAGResponse
from doc_tor.models.wiki import WikiLintCategory, WikiLintIssue, WikiPage, WikiPageType
from doc_tor.storage.database import Database
from doc_tor.storage.graph import OntologyGraphStore
from doc_tor.wiki.linter import WikiLinter
from doc_tor.wiki.store import WikiStore, extract_wikilinks, slugify


class WikiCompiler:
    """Compiles source documents, ontology entities, and Q&A notes into a Markdown Wiki."""

    def __init__(
        self,
        wiki_store: WikiStore,
        db: Database,
        graph_store: OntologyGraphStore,
        llm: LLMProvider,
        max_age_days: int = 30,
        workspace_root: Path | None = None,
    ) -> None:
        self.wiki_store = wiki_store
        self.db = db
        self.graph_store = graph_store
        self.llm = llm
        self.max_age_days = max_age_days
        self.workspace_root = workspace_root

    def _source_slug(self, title: str) -> str:
        return f"sources/{slugify(title)}"

    def _entity_slug(self, name: str) -> str:
        return f"entities/{slugify(name)}"

    def _concept_slug(self, title: str) -> str:
        return f"concepts/{slugify(title)}"

    def compile_document(self, doc_id: str) -> WikiPage:
        doc = self.db.get_document(doc_id)
        if doc is None:
            raise ValueError(f"Document not found: {doc_id}")

        sections = parse_sections(doc.markdown, default_title=doc.title)
        entities = [e for e in self.graph_store.list_entities() if doc.id in e.source_doc_ids]

        excerpt = doc.markdown.strip()[:450]
        if len(doc.markdown.strip()) > 450:
            excerpt += "..."

        source_ref = doc.source_path or f"inline:{doc.id}"
        lines = [
            f"# {doc.title}",
            "",
            f"- **Format**: `{doc.format.value}`",
            f"- **Document ID**: `{doc.id}`",
            f"- **Source Ref**: `{source_ref}`",
            f"- **Content SHA-256**: `{doc.content_hash[:16]}...`",
        ]
        if doc.metadata.get("tags"):
            lines.append(f"- **Tags**: {doc.metadata['tags']}")

        lines.extend(["", "## Summary", "", excerpt or "_No content._", ""])

        if sections:
            lines.append("## Outline")
            lines.append("")
            for sec in sections:
                indent = "  " * max(0, sec.level - 1)
                lines.append(f"{indent}- {sec.title}")
            lines.append("")

        if entities:
            lines.append("## Extracted Entities")
            lines.append("")
            for ent in entities:
                eslug = self._entity_slug(ent.name)
                lines.append(f"- [[{eslug}|{ent.name}]] (`{ent.entity_type}`)")
            lines.append("")

        body = "\n".join(lines)
        slug = self._source_slug(doc.title)
        page = WikiPage(
            slug=slug,
            title=doc.title,
            page_type=WikiPageType.SOURCE,
            frontmatter={
                "origin": "ingested",
                "doc_id": doc.id,
                "source_ref": source_ref,
                "format": doc.format.value,
                "content_hash": doc.content_hash,
            },
            body=body,
            links=extract_wikilinks(body),
            updated_at=utc_now(),
        )
        self.wiki_store.write_page(
            page,
            change_note=(
                f"Compiled source page from document '{doc.title}' ({doc.content_hash[:12]})"
            ),
            actor="doc-tor/compiler",
        )
        return self.wiki_store.read_page(slug) or page

    def compile_entity(self, entity_id: str) -> WikiPage:
        entity = self.graph_store.get_entity(entity_id)
        if entity is None:
            raise ValueError(f"Entity not found: {entity_id}")

        all_entities = {e.id: e for e in self.graph_store.list_entities()}
        links = self.graph_store.list_links(entity_id=entity.id)

        backing_docs = []
        seen_doc_ids: set[str] = set()
        for doc_id in entity.source_doc_ids:
            if doc_id in seen_doc_ids:
                continue
            doc = self.db.get_document(doc_id)
            if doc is not None:
                seen_doc_ids.add(doc_id)
                backing_docs.append(doc)

        source_entries = [
            {
                "slug": self._source_slug(doc.title),
                "doc_id": doc.id,
                "content_hash": doc.content_hash,
            }
            for doc in backing_docs
        ]

        lines = [
            f"# {entity.name}",
            "",
            f"- **Ontology Type**: `{entity.entity_type}`",
        ]
        if entity.aliases:
            lines.append(f"- **Aliases**: {', '.join(entity.aliases)}")
        if entity.summary:
            lines.extend(["", entity.summary])

        lines.extend(["", "## Properties", ""])
        if entity.properties:
            lines.append("| Property | Value |")
            lines.append("| --- | --- |")
            for k, v in entity.properties.items():
                lines.append(f"| {k} | {v} |")
        else:
            lines.append("_No properties recorded._")

        outgoing = [lnk for lnk in links if lnk.source_entity_id == entity.id]
        incoming = [lnk for lnk in links if lnk.target_entity_id == entity.id]

        if outgoing or incoming:
            lines.extend(["", "## Relations", ""])
            for lnk in outgoing:
                tgt = all_entities.get(lnk.target_entity_id)
                if tgt:
                    lines.append(
                        f"- **{lnk.relation_type}** → [[{self._entity_slug(tgt.name)}|{tgt.name}]]"
                    )
            for lnk in incoming:
                src = all_entities.get(lnk.source_entity_id)
                if src:
                    lines.append(
                        f"- [[{self._entity_slug(src.name)}|{src.name}]] → **{lnk.relation_type}**"
                    )

        if backing_docs:
            lines.extend(["", "## Sources", ""])
            for doc in backing_docs:
                lines.append(
                    f"- [[{self._source_slug(doc.title)}|{doc.title}]] "
                    f"(`sha256:{doc.content_hash[:12]}`)"
                )

        body = "\n".join(lines)
        slug = self._entity_slug(entity.name)
        page = WikiPage(
            slug=slug,
            title=entity.name,
            page_type=WikiPageType.ENTITY,
            frontmatter={
                "entity_id": entity.id,
                "entity_type": entity.entity_type,
                "entity_updated_at": entity.updated_at.isoformat(),
                "origin": "compiled" if source_entries else "manual",
                "sources": source_entries,
            },
            body=body,
            links=extract_wikilinks(body),
            updated_at=utc_now(),
        )
        self.wiki_store.write_page(
            page,
            change_note=f"Compiled entity '{entity.name}' [{entity.entity_type}]",
            actor="doc-tor/compiler",
        )
        return self.wiki_store.read_page(slug) or page

    def compile_all(self) -> list[WikiPage]:
        compiled: list[WikiPage] = []
        docs = self.db.list_documents()
        for doc in docs:
            compiled.append(self.compile_document(doc.id))
        entities = self.graph_store.list_entities()
        for ent in entities:
            compiled.append(self.compile_entity(ent.id))
        all_pages = self.wiki_store.list_pages()
        self.wiki_store.rebuild_index(all_pages)
        self.wiki_store.append_log(
            "compile",
            f"Compiled {len(docs)} source(s) and {len(entities)} entity page(s).",
            pages=[p.slug for p in compiled],
            actor="doc-tor/compiler",
        )
        return compiled

    def remove_document_page(self, doc_id: str, title: str | None = None) -> list[str]:
        """Delete source page(s) bound to doc_id and recompile/clean affected entity pages."""
        affected: list[str] = []
        removed_source_slugs: set[str] = set()
        expected_slug = self._source_slug(title) if title else None

        # 1. Remove matching sources/*.md pages.
        for page in list(self.wiki_store.list_pages()):
            if page.page_type != WikiPageType.SOURCE:
                continue
            page_doc_id = str(page.frontmatter.get("doc_id", "")).strip()
            matches_id = page_doc_id == doc_id
            matches_title = (
                expected_slug is not None
                and page.slug == expected_slug
                and page_doc_id in {"", doc_id}
            )
            if matches_id or matches_title:
                path = self.wiki_store._page_path(page.slug)
                if path.is_file():
                    path.unlink()
                removed_source_slugs.add(page.slug)
                affected.append(page.slug)

        # 2. Recompile or clean affected entities/*.md pages referencing the removed doc/slug.
        for page in list(self.wiki_store.list_pages()):
            if page.page_type != WikiPageType.ENTITY:
                continue
            raw_sources = page.frontmatter.get("sources")
            sources_list = raw_sources if isinstance(raw_sources, list) else []
            refs_doc = any(
                isinstance(entry, dict)
                and (
                    str(entry.get("doc_id", "")).strip() == doc_id
                    or str(entry.get("slug", "")).strip().removesuffix(".md").strip("/")
                    in removed_source_slugs
                )
                for entry in sources_list
            )
            refs_link = any(
                target.removesuffix(".md").strip("/") in removed_source_slugs
                for target in page.links
            )
            if not (refs_doc or refs_link):
                continue

            entity_id = str(page.frontmatter.get("entity_id", "")).strip()
            entity = self.graph_store.get_entity(entity_id) if entity_id else None
            if entity is not None:
                self.compile_entity(entity.id)
                affected.append(page.slug)
            else:
                cleaned_sources = [
                    entry
                    for entry in sources_list
                    if not (
                        isinstance(entry, dict)
                        and (
                            str(entry.get("doc_id", "")).strip() == doc_id
                            or str(entry.get("slug", "")).strip().removesuffix(".md").strip("/")
                            in removed_source_slugs
                        )
                    )
                ]
                body_lines = [
                    line
                    for line in page.body.splitlines()
                    if not any(
                        target.removesuffix(".md").strip("/") in removed_source_slugs
                        for target in extract_wikilinks(line)
                    )
                ]
                fm = dict(page.frontmatter)
                fm["sources"] = cleaned_sources
                if not cleaned_sources:
                    fm["origin"] = "manual"
                updated_body = "\n".join(body_lines).strip()
                updated_page = page.model_copy(
                    update={
                        "frontmatter": fm,
                        "body": updated_body,
                        "links": extract_wikilinks(updated_body),
                        "updated_at": utc_now(),
                    }
                )
                self.wiki_store.write_page(
                    updated_page,
                    change_note=f"Removed deleted document reference '{doc_id}'.",
                    actor="doc-tor/compiler",
                )
                affected.append(page.slug)

        self.wiki_store.rebuild_index()
        return list(dict.fromkeys(affected))

    def save_rag_note(self, response: RAGResponse, title: str | None = None) -> WikiPage:
        note_title = (title or response.question).strip()
        sources_by_doc: dict[str, dict[str, Any]] = {}
        for cit in response.citations:
            if cit.document_id not in sources_by_doc:
                doc = self.db.get_document(cit.document_id)
                sources_by_doc[cit.document_id] = {
                    "slug": self._source_slug(cit.document_title),
                    "doc_id": cit.document_id,
                    "content_hash": doc.content_hash if doc is not None else "",
                    "chunk_ids": [],
                }
            chunk_ids = sources_by_doc[cit.document_id]["chunk_ids"]
            if cit.chunk_id not in chunk_ids:
                chunk_ids.append(cit.chunk_id)

        source_entries = list(sources_by_doc.values())
        lines = [
            f"# {note_title}",
            "",
            f"> **Question**: {response.question}",
            "",
            "## Answer",
            "",
            response.answer,
            "",
        ]
        if response.related_entities:
            lines.append("## Related Entities")
            lines.append("")
            for ent in response.related_entities:
                lines.append(f"- [[{self._entity_slug(ent.name)}|{ent.name}]]")
            lines.append("")
        if response.citations:
            lines.append("## Citations")
            lines.append("")
            for cit in response.citations:
                src_slug = self._source_slug(cit.document_title)
                lines.append(
                    f"{cit.index}. [[{src_slug}|{cit.document_title}]] — {cit.excerpt}"
                )

        body = "\n".join(lines)
        slug = self._concept_slug(note_title)
        page = WikiPage(
            slug=slug,
            title=note_title,
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "origin": "rag",
                "question": response.question,
                "citation_count": len(response.citations),
                "sources": source_entries,
            },
            body=body,
            links=extract_wikilinks(body),
            updated_at=utc_now(),
        )
        self.wiki_store.write_page(
            page,
            change_note=f"Synthesized RAG concept note for question: {response.question[:60]}",
            actor="doc-tor/rag",
        )
        self.wiki_store.rebuild_index()
        self.wiki_store.append_log(
            "rag_note",
            f"Saved RAG concept note '{note_title}'.",
            pages=[slug],
            actor="doc-tor/rag",
        )
        return self.wiki_store.read_page(slug) or page

    def lint(
        self,
        max_age_days: int | None = None,
        category: WikiLintCategory | None = None,
    ) -> list[WikiLintIssue]:
        """Validate Wiki integrity across structure, provenance, freshness, and tracking."""
        linter = WikiLinter(
            wiki_store=self.wiki_store,
            db=self.db,
            graph_store=self.graph_store,
            max_age_days=self.max_age_days,
            workspace_root=self.workspace_root,
        )
        return linter.lint(max_age_days=max_age_days, category=category)
