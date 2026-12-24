"""Ontology entity, property, and relation extraction (LLM + deterministic heuristic)."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from doc_tor.llm.base import LLMProvider
from doc_tor.llm.local import HeuristicLLMProvider
from doc_tor.models.document import Chunk, Document
from doc_tor.models.ontology import EntityInstance, ExtractionResult, OntologyType, RelationLink
from doc_tor.storage.graph import normalize_entity_name

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
_BACKTICK_RE = re.compile(r"`([A-Za-z][A-Za-z0-9_.\-/]{1,40})`")
_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_NOISE_TOKENS = {
    "true",
    "false",
    "null",
    "none",
    "get",
    "post",
    "put",
    "delete",
    "md",
    "json",
    "csv",
    "html",
    "txt",
    "pdf",
    "utf-8",
}


class OntologyExtractor:
    """Extracts typed ontology entities, properties, and links from documents."""

    def __init__(self, llm: LLMProvider) -> None:
        self.llm = llm

    def extract(
        self,
        document: Document,
        chunks: list[Chunk],
        ontology_types: list[OntologyType],
    ) -> ExtractionResult:
        if not isinstance(self.llm, HeuristicLLMProvider):
            llm_result = self._extract_with_llm(document, chunks, ontology_types)
            if llm_result.entities:
                return llm_result
        return self._extract_heuristic(document, chunks)

    def _extract_with_llm(
        self,
        document: Document,
        chunks: list[Chunk],
        ontology_types: list[OntologyType],
    ) -> ExtractionResult:
        schema_summary = [
            {
                "name": t.name,
                "description": t.description,
                "properties": [p.name for p in t.properties],
                "allowed_relations": t.allowed_relations,
            }
            for t in ontology_types
        ]
        type_names = {t.name for t in ontology_types}
        excerpt = "\n\n".join(c.content for c in chunks[:8])[:6000]
        prompt = (
            "Extract ontology entities, their properties, and directed relations "
            "from the document below.\n"
            f"Allowed ontology schema:\n{json.dumps(schema_summary, ensure_ascii=False)}\n\n"
            "Return JSON with shape:\n"
            '{"entities": [{"name": "...", "type": "...", "aliases": [], '
            '"properties": {}, "summary": "..."}], '
            '"links": [{"source": "...", "relation": "...", '
            '"target": "...", "properties": {}}]}\n\n'
            f"Document title: {document.title}\n"
            f"Content:\n{excerpt}"
        )
        raw = self.llm.complete_json(
            prompt,
            system="You are an ontology knowledge extraction engine. Only extract factual items.",
        )
        raw_entities = raw.get("entities") if isinstance(raw, dict) else None
        if not isinstance(raw_entities, list):
            return ExtractionResult()

        entities_by_norm: dict[str, EntityInstance] = {}
        first_chunk_id = chunks[0].id if chunks else None
        for item in raw_entities:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            etype = str(item.get("type", "Concept")).strip()
            if not name:
                continue
            if type_names and etype not in type_names:
                etype = "Concept"
            norm = normalize_entity_name(name)
            chunk_ids = [c.id for c in chunks if norm in c.content.lower()]
            if not chunk_ids and first_chunk_id:
                chunk_ids = [first_chunk_id]
            entity = EntityInstance(
                id=str(uuid.uuid4()),
                name=name,
                entity_type=etype,
                aliases=[str(a).strip() for a in item.get("aliases", []) if str(a).strip()],
                properties=item.get("properties")
                if isinstance(item.get("properties"), dict)
                else {},
                summary=str(item.get("summary", "")).strip(),
                source_doc_ids=[document.id],
                source_chunk_ids=chunk_ids,
            )
            entities_by_norm[norm] = entity

        links: list[RelationLink] = []
        raw_links = raw.get("links") if isinstance(raw, dict) else None
        if isinstance(raw_links, list):
            for item in raw_links:
                if not isinstance(item, dict):
                    continue
                src_norm = normalize_entity_name(str(item.get("source", "")))
                tgt_norm = normalize_entity_name(str(item.get("target", "")))
                rel = str(item.get("relation", "RELATES_TO")).strip().upper() or "RELATES_TO"
                if src_norm in entities_by_norm and tgt_norm in entities_by_norm:
                    src = entities_by_norm[src_norm]
                    tgt = entities_by_norm[tgt_norm]
                    if src.id == tgt.id:
                        continue
                    links.append(
                        RelationLink(
                            id=str(uuid.uuid4()),
                            source_entity_id=src.id,
                            relation_type=rel,
                            target_entity_id=tgt.id,
                            properties=item.get("properties")
                            if isinstance(item.get("properties"), dict)
                            else {},
                            evidence_chunk_id=first_chunk_id,
                        )
                    )

        return ExtractionResult(entities=list(entities_by_norm.values()), links=links)

    def _extract_heuristic(self, document: Document, chunks: list[Chunk]) -> ExtractionResult:
        """Deterministic extraction using frontmatter, headings, wikilinks, and backtick terms."""
        entities: dict[tuple[str, str], EntityInstance] = {}
        chunk_mentions: dict[str, list[tuple[str, str]]] = {}

        def register(
            name: str,
            entity_type: str,
            properties: dict[str, Any] | None = None,
            summary: str = "",
            chunk_id: str | None = None,
        ) -> EntityInstance | None:
            cleaned = name.strip().strip("#*`_ ")
            if len(cleaned) < 2:
                return None
            norm = normalize_entity_name(cleaned)
            if norm in _NOISE_TOKENS:
                return None
            key = (norm, entity_type)
            if key not in entities:
                entities[key] = EntityInstance(
                    id=str(uuid.uuid4()),
                    name=cleaned,
                    entity_type=entity_type,
                    properties=dict(properties or {}),
                    summary=summary,
                    source_doc_ids=[document.id],
                    source_chunk_ids=[chunk_id] if chunk_id else [],
                )
            else:
                ent = entities[key]
                if properties:
                    ent.properties.update(properties)
                if summary and not ent.summary:
                    ent.summary = summary
                if chunk_id and chunk_id not in ent.source_chunk_ids:
                    ent.source_chunk_ids.append(chunk_id)
            if chunk_id:
                chunk_mentions.setdefault(chunk_id, [])
                if key not in chunk_mentions[chunk_id]:
                    chunk_mentions[chunk_id].append(key)
            return entities[key]

        # 1. Document node itself
        doc_props: dict[str, Any] = {"format": document.format.value}
        if document.metadata.get("author"):
            doc_props["author"] = str(document.metadata["author"])
        if document.metadata.get("tags"):
            doc_props["tags"] = document.metadata["tags"]
        doc_ent = register(document.title, "Document", properties=doc_props)

        # 2. Frontmatter metadata: author & tags
        author = document.metadata.get("author")
        author_ents: list[EntityInstance] = []
        if isinstance(author, str) and author.strip():
            ent = register(author.strip(), "Person")
            if ent:
                author_ents.append(ent)
        elif isinstance(author, list):
            for a in author:
                if isinstance(a, str) and a.strip():
                    ent = register(a.strip(), "Person")
                    if ent:
                        author_ents.append(ent)

        tags = document.metadata.get("tags")
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        if isinstance(tags, list):
            for tag in tags:
                if isinstance(tag, str) and tag.strip():
                    register(tag.strip(), "Concept", properties={"source": "frontmatter_tag"})

        # 3. Extract from chunks: headings, [[wikilinks]], inline `code` terms
        for chunk in chunks:
            for heading in chunk.metadata.heading_path:
                if heading and normalize_entity_name(heading) != normalize_entity_name(
                    document.title
                ):
                    register(heading, "Concept", chunk_id=chunk.id)

            for match in _WIKILINK_RE.finditer(chunk.content):
                register(match.group(1), "Concept", chunk_id=chunk.id)

            without_fences = _CODE_BLOCK_RE.sub("", chunk.content)
            for match in _BACKTICK_RE.finditer(without_fences):
                term = match.group(1)
                if "/" not in term and "." not in term:
                    register(term, "Technology", chunk_id=chunk.id)

        # 4. Build typed links: AUTHORED_BY, MENTIONS, and co-occurrence RELATES_TO
        links: list[RelationLink] = []
        seen_links: set[tuple[str, str, str]] = set()

        def add_link(
            src: EntityInstance,
            rel: str,
            tgt: EntityInstance,
            evidence_chunk_id: str | None = None,
            weight: float = 1.0,
        ) -> None:
            if src.id == tgt.id:
                return
            sig = (src.id, rel, tgt.id)
            if sig in seen_links:
                return
            seen_links.add(sig)
            links.append(
                RelationLink(
                    id=str(uuid.uuid4()),
                    source_entity_id=src.id,
                    relation_type=rel,
                    target_entity_id=tgt.id,
                    weight=weight,
                    evidence_chunk_id=evidence_chunk_id,
                )
            )

        if doc_ent:
            for a_ent in author_ents:
                add_link(doc_ent, "AUTHORED_BY", a_ent)
            for ent in entities.values():
                if ent.id != doc_ent.id and ent.entity_type in {"Concept", "Technology"}:
                    ev = ent.source_chunk_ids[0] if ent.source_chunk_ids else None
                    add_link(doc_ent, "MENTIONS", ent, evidence_chunk_id=ev, weight=0.8)

        for chunk_id, keys in chunk_mentions.items():
            # Cap pairwise links per chunk to avoid quadratic blowup on large chunks.
            capped = keys[:6]
            for i in range(len(capped)):
                for j in range(i + 1, len(capped)):
                    src = entities[capped[i]]
                    tgt = entities[capped[j]]
                    add_link(src, "RELATES_TO", tgt, evidence_chunk_id=chunk_id, weight=0.5)

        return ExtractionResult(entities=list(entities.values()), links=links)
