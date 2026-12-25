"""Ontology entity, property, and relation extraction (LLM + deterministic heuristic)."""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

from doc_tor.llm.base import LLMProvider
from doc_tor.llm.local import HeuristicLLMProvider
from doc_tor.models.document import Chunk, Document
from doc_tor.models.ontology import EntityInstance, ExtractionResult, OntologyType, RelationLink
from doc_tor.storage.graph import normalize_entity_name

logger = logging.getLogger(__name__)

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


def _is_empty_value(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def merge_unique_strings(existing: list[str], additions: list[str]) -> list[str]:
    """Union two string lists preserving first-seen order."""
    seen = set(existing)
    merged = list(existing)
    for item in additions:
        if item and item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


def merge_aliases(canonical_name: str, existing: list[str], incoming: list[str]) -> list[str]:
    """Merge alias lists, deduplicating by normalized name and excluding the canonical name."""
    canonical_norm = normalize_entity_name(canonical_name)
    seen = {canonical_norm}
    merged: list[str] = []
    for raw in (*existing, *incoming):
        cleaned = raw.strip()
        if not cleaned:
            continue
        norm = normalize_entity_name(cleaned)
        if norm in seen:
            continue
        seen.add(norm)
        merged.append(cleaned)
    return merged


def merge_properties(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge entity/link properties without overwriting richer existing values."""
    merged = dict(existing)
    for key, value in incoming.items():
        if key not in merged:
            merged[key] = value
            continue
        current = merged[key]
        if _is_empty_value(current) and not _is_empty_value(value):
            merged[key] = value
        elif isinstance(current, list) and isinstance(value, list):
            seen_reprs = {json.dumps(item, sort_keys=True, ensure_ascii=False) for item in current}
            combined = list(current)
            for item in value:
                key_repr = json.dumps(item, sort_keys=True, ensure_ascii=False)
                if key_repr not in seen_reprs:
                    seen_reprs.add(key_repr)
                    combined.append(item)
            merged[key] = combined
    return merged


def merge_summary(existing: str, incoming: str) -> str:
    """Prefer the longer non-empty summary text."""
    left = existing.strip()
    right = incoming.strip()
    return right if len(right) > len(left) else left


def _entity_match_keys(entity: EntityInstance) -> set[str]:
    keys = {normalize_entity_name(entity.name)}
    for alias in entity.aliases:
        norm = normalize_entity_name(alias)
        if norm:
            keys.add(norm)
    keys.discard("")
    return keys


def find_matching_entity(
    incoming: EntityInstance,
    candidates: list[EntityInstance],
) -> EntityInstance | None:
    """Find a canonical entity match using normalized name, aliases, and type compatibility."""
    incoming_norm = normalize_entity_name(incoming.name)
    incoming_keys = _entity_match_keys(incoming)

    for cand in candidates:
        if (
            normalize_entity_name(cand.name) == incoming_norm
            and cand.entity_type == incoming.entity_type
        ):
            return cand

    generic_match: EntityInstance | None = None
    for cand in candidates:
        if not (_entity_match_keys(cand) & incoming_keys):
            continue
        if cand.entity_type == incoming.entity_type:
            return cand
        if generic_match is None and (
            incoming.entity_type == "Concept" or cand.entity_type == "Concept"
        ):
            generic_match = cand
    return generic_match


def _build_chunk_batches(
    chunks: list[Chunk],
    batch_max_chars: int,
    max_batches: int | None,
) -> list[list[Chunk]]:
    """Pack consecutive chunks into character-bounded batches."""
    if not chunks:
        return []
    batches: list[list[Chunk]] = []
    current: list[Chunk] = []
    current_len = 0

    for chunk in chunks:
        sep_len = 2 if current else 0
        chunk_len = len(chunk.content)
        if current and current_len + sep_len + chunk_len > batch_max_chars:
            batches.append(current)
            current = [chunk]
            current_len = chunk_len
        else:
            current.append(chunk)
            current_len += sep_len + chunk_len

    if current:
        batches.append(current)
    if max_batches is not None:
        batches = batches[:max_batches]
    return batches


class OntologyExtractor:
    """Extracts typed ontology entities, properties, and links from documents."""

    def __init__(
        self,
        llm: LLMProvider,
        batch_max_chars: int = 6000,
        max_batches: int | None = None,
    ) -> None:
        if batch_max_chars < 1:
            raise ValueError("batch_max_chars must be >= 1")
        if max_batches is not None and max_batches < 1:
            raise ValueError("max_batches must be >= 1")
        self.llm = llm
        self.batch_max_chars = batch_max_chars
        self.max_batches = max_batches
        self.last_error: str | None = None

    def extract(
        self,
        document: Document,
        chunks: list[Chunk],
        ontology_types: list[OntologyType],
    ) -> ExtractionResult:
        self.last_error = None
        if not isinstance(self.llm, HeuristicLLMProvider):
            try:
                llm_result = self._extract_with_llm(document, chunks, ontology_types)
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "LLM ontology extraction failed for %s (%s): %s; falling back to heuristic.",
                    document.id,
                    type(exc).__name__,
                    exc,
                )
            else:
                if llm_result.entities:
                    return llm_result
        return self._extract_heuristic(document, chunks)

    def _extract_with_llm(
        self,
        document: Document,
        chunks: list[Chunk],
        ontology_types: list[OntologyType],
    ) -> ExtractionResult:
        batches = _build_chunk_batches(chunks, self.batch_max_chars, self.max_batches)
        if not batches:
            return ExtractionResult()

        schema_summary = [
            {
                "name": t.name,
                "description": t.description,
                "properties": [p.name for p in t.properties],
                "allowed_relations": t.allowed_relations,
            }
            for t in ontology_types
        ]
        schema_json = json.dumps(schema_summary, ensure_ascii=False)
        type_names = {t.name for t in ontology_types}
        allowed_rels_by_type = {
            t.name: {r.strip().upper() for r in t.allowed_relations if r.strip()}
            for t in ontology_types
        }

        merged_entities: list[EntityInstance] = []
        raw_links_collected: list[tuple[dict[str, Any], str | None]] = []

        for batch_idx, batch in enumerate(batches, start=1):
            excerpt = "\n\n".join(c.content for c in batch)
            batch_header = (
                f"Batch {batch_idx}/{len(batches)}\n" if len(batches) > 1 else ""
            )
            prompt = (
                "Extract ontology entities, their properties, and directed relations "
                "from the document below.\n"
                f"Allowed ontology schema:\n{schema_json}\n\n"
                "Return JSON with shape:\n"
                '{"entities": [{"name": "...", "type": "...", "aliases": [], '
                '"properties": {}, "summary": "..."}], '
                '"links": [{"source": "...", "relation": "...", '
                '"target": "...", "properties": {}}]}\n\n'
                f"Document title: {document.title}\n"
                f"{batch_header}"
                f"Content:\n{excerpt}"
            )
            raw = self.llm.complete_json(
                prompt,
                system=(
                    "You are an ontology knowledge extraction engine. "
                    "Only extract factual items."
                ),
            )
            if not isinstance(raw, dict):
                continue

            batch_first_chunk_id = batch[0].id
            raw_entities = raw.get("entities")
            if isinstance(raw_entities, list):
                for item in raw_entities:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name", "")).strip()
                    etype = str(item.get("type", "Concept")).strip() or "Concept"
                    if not name:
                        continue
                    if type_names and etype not in type_names:
                        logger.warning(
                            "Unknown entity type %r for %r in %s; mapping to 'Concept'.",
                            etype,
                            name,
                            document.id,
                        )
                        etype = "Concept"
                    aliases = [
                        str(a).strip() for a in item.get("aliases", []) if str(a).strip()
                    ]
                    norm_keys = {normalize_entity_name(name)} | {
                        normalize_entity_name(a) for a in aliases
                    }
                    chunk_ids = [
                        c.id
                        for c in batch
                        if any(k and k in c.content.lower() for k in norm_keys)
                    ]
                    if not chunk_ids:
                        chunk_ids = [batch_first_chunk_id]

                    candidate = EntityInstance(
                        id=str(uuid.uuid4()),
                        name=name,
                        entity_type=etype,
                        aliases=merge_aliases(name, [], aliases),
                        properties=item.get("properties")
                        if isinstance(item.get("properties"), dict)
                        else {},
                        summary=str(item.get("summary", "")).strip(),
                        source_doc_ids=[document.id],
                        source_chunk_ids=chunk_ids,
                    )
                    existing = find_matching_entity(candidate, merged_entities)
                    if existing is not None:
                        updated = existing.model_copy(
                            update={
                                "aliases": merge_aliases(
                                    existing.name,
                                    existing.aliases,
                                    [candidate.name, *candidate.aliases],
                                ),
                                "properties": merge_properties(
                                    existing.properties, candidate.properties
                                ),
                                "summary": merge_summary(existing.summary, candidate.summary),
                                "source_doc_ids": merge_unique_strings(
                                    existing.source_doc_ids, candidate.source_doc_ids
                                ),
                                "source_chunk_ids": merge_unique_strings(
                                    existing.source_chunk_ids, candidate.source_chunk_ids
                                ),
                            }
                        )
                        merged_entities[merged_entities.index(existing)] = updated
                    else:
                        merged_entities.append(candidate)

            raw_links = raw.get("links")
            if isinstance(raw_links, list):
                for item in raw_links:
                    if isinstance(item, dict):
                        raw_links_collected.append((item, batch_first_chunk_id))

        # Build name/alias resolution index (primary names take precedence over aliases).
        resolver: dict[str, EntityInstance] = {}
        for entity in merged_entities:
            for alias in entity.aliases:
                norm_alias = normalize_entity_name(alias)
                if norm_alias and norm_alias not in resolver:
                    resolver[norm_alias] = entity
        for entity in merged_entities:
            norm_name = normalize_entity_name(entity.name)
            if norm_name:
                resolver[norm_name] = entity

        links_by_sig: dict[tuple[str, str, str], RelationLink] = {}
        for item, evidence_chunk_id in raw_links_collected:
            src_norm = normalize_entity_name(str(item.get("source", "")))
            tgt_norm = normalize_entity_name(str(item.get("target", "")))
            rel = str(item.get("relation", "RELATES_TO")).strip().upper() or "RELATES_TO"
            src = resolver.get(src_norm)
            tgt = resolver.get(tgt_norm)
            if src is None or tgt is None or src.id == tgt.id:
                continue
            allowed = allowed_rels_by_type.get(src.entity_type, set())
            if allowed and rel not in allowed:
                logger.warning(
                    "Relation %r is not in allowed_relations %s for entity type %r (%r -> %r).",
                    rel,
                    sorted(allowed),
                    src.entity_type,
                    src.name,
                    tgt.name,
                )
            props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
            sig = (src.id, rel, tgt.id)
            if sig in links_by_sig:
                existing_link = links_by_sig[sig]
                links_by_sig[sig] = existing_link.model_copy(
                    update={"properties": merge_properties(existing_link.properties, props)}
                )
            else:
                links_by_sig[sig] = RelationLink(
                    id=str(uuid.uuid4()),
                    source_entity_id=src.id,
                    relation_type=rel,
                    target_entity_id=tgt.id,
                    properties=props,
                    evidence_chunk_id=evidence_chunk_id,
                )

        return ExtractionResult(entities=merged_entities, links=list(links_by_sig.values()))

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
