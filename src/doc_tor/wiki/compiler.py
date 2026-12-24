"""Wiki compiler generating cross-linked Markdown pages from documents, ontology, and RAG."""

from __future__ import annotations

from doc_tor.ingestion.parser import parse_sections
from doc_tor.llm.base import LLMProvider
from doc_tor.models.document import utc_now
from doc_tor.models.retrieval import RAGResponse
from doc_tor.models.wiki import WikiLintIssue, WikiPage, WikiPageType
from doc_tor.storage.database import Database
from doc_tor.storage.graph import OntologyGraphStore
from doc_tor.wiki.store import WikiStore, extract_wikilinks, slugify


class WikiCompiler:
    """Compiles source documents, ontology entities, and Q&A notes into a Markdown Wiki."""

    def __init__(
        self,
        wiki_store: WikiStore,
        db: Database,
        graph_store: OntologyGraphStore,
        llm: LLMProvider,
    ) -> None:
        self.wiki_store = wiki_store
        self.db = db
        self.graph_store = graph_store
        self.llm = llm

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
        entities = [
            e
            for e in self.graph_store.list_entities()
            if doc.id in e.source_doc_ids and e.entity_type != "Document"
        ]

        excerpt = doc.markdown.strip()[:450]
        if len(doc.markdown.strip()) > 450:
            excerpt += "..."

        lines = [
            f"# {doc.title}",
            "",
            f"- **Format**: `{doc.format.value}`",
            f"- **Document ID**: `{doc.id}`",
        ]
        if doc.source_path:
            lines.append(f"- **Source Path**: `{doc.source_path}`")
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
        page = WikiPage(
            slug=self._source_slug(doc.title),
            title=doc.title,
            page_type=WikiPageType.SOURCE,
            frontmatter={
                "doc_id": doc.id,
                "format": doc.format.value,
                "content_hash": doc.content_hash,
            },
            body=body,
            links=extract_wikilinks(body),
            updated_at=utc_now(),
        )
        self.wiki_store.write_page(page)
        return page

    def compile_entity(self, entity_id: str) -> WikiPage:
        entity = self.graph_store.get_entity(entity_id)
        if entity is None:
            raise ValueError(f"Entity not found: {entity_id}")

        all_entities = {e.id: e for e in self.graph_store.list_entities()}
        links = self.graph_store.list_links(entity_id=entity.id)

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

        if entity.source_doc_ids:
            lines.extend(["", "## Sources", ""])
            for doc_id in entity.source_doc_ids:
                doc = self.db.get_document(doc_id)
                if doc:
                    lines.append(f"- [[{self._source_slug(doc.title)}|{doc.title}]]")

        body = "\n".join(lines)
        page = WikiPage(
            slug=self._entity_slug(entity.name),
            title=entity.name,
            page_type=WikiPageType.ENTITY,
            frontmatter={
                "entity_id": entity.id,
                "entity_type": entity.entity_type,
            },
            body=body,
            links=extract_wikilinks(body),
            updated_at=utc_now(),
        )
        self.wiki_store.write_page(page)
        return page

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
        )
        return compiled

    def save_rag_note(self, response: RAGResponse, title: str | None = None) -> WikiPage:
        note_title = (title or response.question).strip()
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
        page = WikiPage(
            slug=self._concept_slug(note_title),
            title=note_title,
            page_type=WikiPageType.CONCEPT,
            frontmatter={
                "question": response.question,
                "origin": "rag",
            },
            body=body,
            links=extract_wikilinks(body),
            updated_at=utc_now(),
        )
        self.wiki_store.write_page(page)
        self.wiki_store.rebuild_index()
        self.wiki_store.append_log("rag_note", f"Saved RAG concept note '{note_title}'.")
        return page

    def lint(self) -> list[WikiLintIssue]:
        """Validate Wiki integrity: broken wikilinks, orphan pages, missing frontmatter."""
        pages = self.wiki_store.list_pages()
        by_slug = {p.slug: p for p in pages}
        by_basename: dict[str, str] = {}
        for p in pages:
            by_basename.setdefault(p.slug.rsplit("/", 1)[-1].lower(), p.slug)
            by_basename.setdefault(p.title.strip().lower(), p.slug)

        incoming_counts: dict[str, int] = {p.slug: 0 for p in pages}
        issues: list[WikiLintIssue] = []

        for page in pages:
            # 1. Check required frontmatter keys
            for key in ("title", "type"):
                if key not in page.frontmatter or not page.frontmatter[key]:
                    issues.append(
                        WikiLintIssue(
                            severity="warning",
                            code="missing_frontmatter",
                            page_slug=page.slug,
                            message=f"Missing required frontmatter key '{key}'.",
                        )
                    )

            # 2. Check wikilink targets and track incoming links
            for target in page.links:
                normalized = target.removesuffix(".md").strip("/")
                resolved: str | None = None
                if normalized in by_slug:
                    resolved = normalized
                elif normalized.lower() in by_basename:
                    resolved = by_basename[normalized.lower()]

                if resolved is None:
                    issues.append(
                        WikiLintIssue(
                            severity="error",
                            code="broken_link",
                            page_slug=page.slug,
                            message=f"Broken wikilink '[[{target}]]'.",
                        )
                    )
                elif resolved != page.slug and page.page_type not in {
                    WikiPageType.INDEX,
                    WikiPageType.LOG,
                }:
                    incoming_counts[resolved] = incoming_counts.get(resolved, 0) + 1

        # 3. Check orphan content pages (no incoming link from another content page)
        for page in pages:
            if page.page_type in {WikiPageType.INDEX, WikiPageType.LOG}:
                continue
            if incoming_counts.get(page.slug, 0) == 0:
                issues.append(
                    WikiLintIssue(
                        severity="warning",
                        code="orphan_page",
                        page_slug=page.slug,
                        message="Page has no incoming links from other content pages.",
                    )
                )

        return issues
