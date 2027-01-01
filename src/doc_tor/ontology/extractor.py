"""Ontology entity, property, and relation extraction (LLM + deterministic heuristic)."""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable
from typing import Any

from doc_tor.llm.base import LLMProvider
from doc_tor.llm.local import HeuristicLLMProvider
from doc_tor.models.document import Chunk, Document
from doc_tor.models.ontology import EntityInstance, ExtractionResult, OntologyType, RelationLink
from doc_tor.processing_log import cap_log_items
from doc_tor.storage.graph import normalize_entity_name

EventLogger = Callable[[str, str, str, dict[str, Any]], None]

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


_PLACEHOLDER_VALUES = frozenset(
    {"未知", "不详", "无", "暂无", "unknown", "n/a", "na", "none", "null", "tbd"}
)

_NON_ONTOLOGY_TAGS = frozenset(
    {
        "pdf",
        "md",
        "markdown",
        "txt",
        "html",
        "docx",
        "url",
        "upload",
        "gdrive",
        "drive",
        "drive_sync",
        "google-drive",
        "google_drive",
        "google_drive_rest",
        "inbox",
        "imported",
        "sync",
        "file",
        "web",
        "auto",
        "x-post",
        "x-article",
        "wechat",
        "wechat-article",
        "wechat_article",
        "weixin",
        "shared",
    }
)

_HEADING_NUM_PREFIX_RE = re.compile(
    r"^(?:"
    r"[一二三四五六七八九十百千万]+[、.．]\s*|"
    r"\d+(?:\.\d+)*\s*[、.)）]?\s*|"
    r"(?:阶段|步骤|第\s*[一二三四五六七八九十\d]+\s*(?:章|节|阶段|步))\s*[0-9一二三四五六七八九十]*\s*[·:：\-—]?\s*|"
    r"(?:Stage|Phase|Step|Section|Chapter)\s*\d+\s*[·:：\-—]?\s*|"
    r"[A-Z]\s*[·.]\s*"
    r")+",
    re.IGNORECASE,
)
_HEADING_BRACKET_NOTE_RE = re.compile(r"【[^】]{0,40}】|（[^）]{0,40}）|\([^)]{0,40}\)")
_GENERIC_META_HEADINGS = frozenset(
    {
        "概述",
        "简介",
        "总结",
        "摘要",
        "背景",
        "目录",
        "附录",
        "附表",
        "参考文献",
        "备注",
        "总原则",
        "核心原则",
        "原则",
        "约束与禁止",
        "禁止事项",
        "必填项",
        "速查表",
        "下游",
        "说明",
        "overview",
        "summary",
        "introduction",
        "background",
        "conclusion",
        "appendix",
        "references",
        "notes",
    }
)
_DYNAMIC_TYPE_NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9]{1,31}$")


def _clean_heading_entity_name(raw_heading: str) -> str | None:
    """Clean a Markdown heading into a concise concept name, or return None if prose/meta."""
    s = raw_heading.strip().strip("#*`_ ")
    if not s:
        return None
    # Reject explicit pipeline/prose headings before stripping annotations
    if any(ch in s for ch in ("→", "➔", ";", "；", "=", "。", "？", "?")):
        return None
    if re.search(r"[:：]\s*\S{8,}", s):
        return None
    s = _HEADING_BRACKET_NOTE_RE.sub("", s).strip()
    s = _HEADING_NUM_PREFIX_RE.sub("", s).strip(" ·-—:：/\\")
    if not s or len(s) < 2:
        return None
    # Reject if remaining text is still a sentence-like heading or pure meta label
    if s.lower() in _GENERIC_META_HEADINGS or s in _GENERIC_META_HEADINGS:
        return None
    if any(ch in s for ch in (":", "：", "，", ",", "、")) and len(s) > 14:
        return None
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in s)
    if (has_cjk and len(s) > 20) or (not has_cjk and len(s) > 48):
        return None
    return s


def _is_empty_value(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _clean_properties(raw_props: Any) -> dict[str, Any]:
    """Drop empty or placeholder-only property values emitted by LLMs."""
    if not isinstance(raw_props, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in raw_props.items():
        if _is_empty_value(value):
            continue
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped or stripped.lower() in _PLACEHOLDER_VALUES:
                continue
        cleaned[key] = value
    return cleaned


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
        allow_dynamic_types: bool = False,
    ) -> None:
        if batch_max_chars < 1:
            raise ValueError("batch_max_chars must be >= 1")
        if max_batches is not None and max_batches < 1:
            raise ValueError("max_batches must be >= 1")
        self.llm = llm
        self.batch_max_chars = batch_max_chars
        self.max_batches = max_batches
        self.allow_dynamic_types = allow_dynamic_types
        self.last_error: str | None = None
        self.last_mode: str = "heuristic"
        self.last_type_hints: dict[str, dict[str, str]] = {}

    def extract(
        self,
        document: Document,
        chunks: list[Chunk],
        ontology_types: list[OntologyType],
        event_logger: EventLogger | None = None,
    ) -> ExtractionResult:
        self.last_error = None
        self.last_mode = "heuristic"
        self.last_type_hints = {}
        if event_logger is not None:
            event_logger(
                "ontology_schema",
                "info",
                f"Loaded {len(ontology_types)} ontology type(s) for extraction.",
                {
                    "type_count": len(ontology_types),
                    "types": [
                        {
                            "name": t.name,
                            "properties": [p.name for p in t.properties],
                            "allowed_relations": list(t.allowed_relations),
                        }
                        for t in ontology_types
                    ],
                },
            )
        fallback_reason: str | None = None
        if not isinstance(self.llm, HeuristicLLMProvider):
            try:
                llm_result = self._extract_with_llm(
                    document,
                    chunks,
                    ontology_types,
                    event_logger=event_logger,
                )
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                fallback_reason = self.last_error
                logger.warning(
                    "LLM ontology extraction failed for %s (%s): %s; falling back to heuristic.",
                    document.id,
                    type(exc).__name__,
                    exc,
                )
                if event_logger is not None:
                    event_logger(
                        "ontology_extract",
                        "warning",
                        f"LLM extraction failed ({type(exc).__name__}); falling back to heuristic.",
                        {"mode": "heuristic_fallback", "error": self.last_error},
                    )
            else:
                if llm_result.entities:
                    self.last_mode = "llm"
                    if event_logger is not None:
                        self._log_extracted_instances(
                            event_logger,
                            mode="llm",
                            result=llm_result,
                        )
                    return llm_result
                fallback_reason = "llm_returned_empty"
        self.last_mode = "heuristic_fallback" if fallback_reason else "heuristic"
        result = self._extract_heuristic(
            document,
            chunks,
            event_logger=event_logger,
            include_headings=fallback_reason is None,
        )
        if event_logger is not None:
            mode = self.last_mode
            self._log_extracted_instances(
                event_logger,
                mode=mode,
                result=result,
                fallback_reason=fallback_reason,
            )
        return result

    @staticmethod
    def _log_extracted_instances(
        event_logger: EventLogger,
        *,
        mode: str,
        result: ExtractionResult,
        fallback_reason: str | None = None,
    ) -> None:
        name_by_id = {ent.id: ent.name for ent in result.entities}
        entity_snapshots = [
            {
                "name": ent.name,
                "entity_type": ent.entity_type,
                "aliases": ent.aliases,
                "properties": ent.properties,
                "summary": ent.summary,
                "source_chunk_ids": ent.source_chunk_ids,
            }
            for ent in result.entities
        ]
        link_snapshots = [
            {
                "source": name_by_id.get(lnk.source_entity_id, lnk.source_entity_id),
                "relation_type": lnk.relation_type,
                "target": name_by_id.get(lnk.target_entity_id, lnk.target_entity_id),
                "weight": lnk.weight,
                "evidence_chunk_id": lnk.evidence_chunk_id,
            }
            for lnk in result.links
        ]
        type_counts: dict[str, int] = {}
        for ent in result.entities:
            type_counts[ent.entity_type] = type_counts.get(ent.entity_type, 0) + 1
        rel_counts: dict[str, int] = {}
        for lnk in result.links:
            rel_counts[lnk.relation_type] = rel_counts.get(lnk.relation_type, 0) + 1

        ents_capped, ents_truncated = cap_log_items(entity_snapshots)
        links_capped, links_truncated = cap_log_items(link_snapshots)
        details: dict[str, Any] = {
            "mode": mode,
            "entity_count": len(result.entities),
            "link_count": len(result.links),
            "entity_type_counts": type_counts,
            "relation_type_counts": rel_counts,
            "entities": ents_capped,
            "entities_truncated": ents_truncated,
            "links": links_capped,
            "links_truncated": links_truncated,
        }
        if fallback_reason:
            details["fallback_reason"] = fallback_reason
        event_logger(
            "ontology_extract",
            "info",
            (
                f"Extracted {len(result.entities)} entity instance(s) and "
                f"{len(result.links)} relation link(s) via {mode}."
            ),
            details,
        )

    def _extract_with_llm(
        self,
        document: Document,
        chunks: list[Chunk],
        ontology_types: list[OntologyType],
        event_logger: EventLogger | None = None,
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
            dynamic_type_rule = (
                "If none of the allowed ontology types accurately represents a core real-world "
                "object in this document (e.g. WorkflowStage, ReviewGate, Deliverable, Metric, "
                "Policy), you may propose up to 4 concise PascalCase English types and declare "
                'them in "new_types": [{"name": "WorkflowStage", "display_name": "流程阶段", '
                '"description": "..."}]. Otherwise reuse the allowed types. '
                if self.allow_dynamic_types
                else "Use only the allowed ontology types listed above. "
            )
            prompt = (
                "Extract canonical real-world ontology entities, their structured properties, "
                "and directed relations from the document below.\n"
                f"Allowed ontology schema:\n{schema_json}\n\n"
                "Return JSON with shape:\n"
                '{"new_types": [], '
                '"entities": [{"name": "...", "type": "...", "aliases": [], '
                '"properties": {}, "summary": "..."}], '
                '"links": [{"source": "...", "relation": "...", '
                '"target": "...", "properties": {}}]}\n'
                "Rules:\n"
                f"- {dynamic_type_rule}\n"
                "- Entities must be real-world domain objects (concise noun phrases). "
                "Do NOT emit Markdown heading numbers (e.g. '2.1 ...', '一、...'), full sentences, "
                "section labels, or transport/file tags (e.g. 'gdrive', 'pdf', 'md', 'upload').\n"
                "- Only include concise factual properties supported by the text "
                "(omit unknown values and narrative sentences).\n"
                "- For AUTHORED_BY, use direction Document -> Person "
                "(source=document title, target=author name).\n\n"
                f"Document title: {document.title}\n"
                f"{batch_header}"
                f"Content:\n{excerpt}"
            )
            raw = self.llm.complete_json(
                prompt,
                system=(
                    "You are a Palantir Ontology knowledge modeling engine. "
                    "Extract clean, canonical real-world entities, types, properties, and links. "
                    "Output valid JSON only."
                ),
            )
            if not isinstance(raw, dict):
                continue

            if self.allow_dynamic_types and isinstance(raw.get("new_types"), list):
                for nt in raw["new_types"]:
                    if not isinstance(nt, dict):
                        continue
                    nt_name = str(nt.get("name", "")).strip()
                    if (
                        nt_name
                        and _DYNAMIC_TYPE_NAME_RE.fullmatch(nt_name)
                        and len(self.last_type_hints) < 8
                    ):
                        self.last_type_hints[nt_name] = {
                            "display_name": str(nt.get("display_name") or nt_name).strip(),
                            "description": str(nt.get("description") or "").strip(),
                        }
                        type_names.add(nt_name)

            batch_first_chunk_id = batch[0].id
            batch_raw_entities = 0
            batch_raw_links = 0
            raw_entities = raw.get("entities")
            if isinstance(raw_entities, list):
                for item in raw_entities:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name", "")).strip()
                    etype = str(item.get("type", "Concept")).strip() or "Concept"
                    if not name or normalize_entity_name(name) in _NON_ONTOLOGY_TAGS:
                        continue
                    batch_raw_entities += 1
                    if type_names and etype not in type_names:
                        logger.warning(
                            "Unknown entity type %r for %r in %s; mapping to 'Concept'.",
                            etype,
                            name,
                            document.id,
                        )
                        if event_logger is not None:
                            event_logger(
                                "ontology_schema",
                                "warning",
                                (
                                    f"Unknown entity type '{etype}' for '{name}' "
                                    "mapped to 'Concept'."
                                ),
                                {
                                    "entity_name": name,
                                    "original_type": etype,
                                    "mapped_type": "Concept",
                                },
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
                        properties=_clean_properties(item.get("properties")),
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
                        batch_raw_links += 1
                        raw_links_collected.append((item, batch_first_chunk_id))

            if event_logger is not None:
                event_logger(
                    "ontology_extract",
                    "info",
                    (
                        f"LLM batch {batch_idx}/{len(batches)} processed "
                        f"{len(batch)} chunk(s): {batch_raw_entities} entity(ies), "
                        f"{batch_raw_links} link(s)."
                    ),
                    {
                        "batch_index": batch_idx,
                        "total_batches": len(batches),
                        "chunk_count": len(batch),
                        "chars": len(excerpt),
                        "raw_entities": batch_raw_entities,
                        "raw_links": batch_raw_links,
                    },
                )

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

        # Lazily materialize Document entity only if an LLM link references document.title.
        doc_title = document.title.strip()
        doc_norm = normalize_entity_name(doc_title)
        doc_entity: EntityInstance | None = resolver.get(doc_norm) if doc_norm else None

        def _ensure_doc_entity() -> EntityInstance | None:
            nonlocal doc_entity
            if doc_entity is not None:
                return doc_entity
            if not doc_title or not doc_norm:
                return None
            doc_props: dict[str, Any] = {"format": document.format.value}
            if document.metadata.get("author"):
                doc_props["author"] = str(document.metadata["author"])
            if document.metadata.get("tags"):
                doc_props["tags"] = document.metadata["tags"]
            doc_entity = EntityInstance(
                id=str(uuid.uuid4()),
                name=doc_title,
                entity_type="Document",
                properties=_clean_properties(doc_props),
                source_doc_ids=[document.id],
                source_chunk_ids=[],
            )
            merged_entities.append(doc_entity)
            resolver[doc_norm] = doc_entity
            return doc_entity

        links_by_sig: dict[tuple[str, str, str], RelationLink] = {}
        unresolved_links = 0
        skipped_link_details: list[dict[str, str]] = []
        for item, evidence_chunk_id in raw_links_collected:
            src_raw = str(item.get("source", "")).strip()
            tgt_raw = str(item.get("target", "")).strip()
            src_norm = normalize_entity_name(src_raw)
            tgt_norm = normalize_entity_name(tgt_raw)
            rel = str(item.get("relation", "RELATES_TO")).strip().upper() or "RELATES_TO"
            src = resolver.get(src_norm)
            if src is None and doc_norm and src_norm == doc_norm:
                src = _ensure_doc_entity()
            tgt = resolver.get(tgt_norm)
            if tgt is None and doc_norm and tgt_norm == doc_norm:
                tgt = _ensure_doc_entity()
            if src is None or tgt is None or src.id == tgt.id:
                unresolved_links += 1
                if src is None and tgt is None:
                    reason = "missing_both"
                elif src is None:
                    reason = "missing_source"
                elif tgt is None:
                    reason = "missing_target"
                else:
                    reason = "self_loop"
                skipped_link_details.append(
                    {
                        "source": src_raw,
                        "relation": rel,
                        "target": tgt_raw,
                        "reason": reason,
                    }
                )
                continue
            if (
                rel == "AUTHORED_BY"
                and src.entity_type == "Person"
                and tgt.entity_type == "Document"
            ):
                src, tgt = tgt, src
                if event_logger is not None:
                    event_logger(
                        "ontology_schema",
                        "info",
                        (
                            f"Normalized reversed AUTHORED_BY link to "
                            f"'{src.name}' -> '{tgt.name}'."
                        ),
                        {
                            "relation_type": rel,
                            "source_name": src.name,
                            "target_name": tgt.name,
                            "normalized_direction": True,
                        },
                    )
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
                if event_logger is not None:
                    event_logger(
                        "ontology_schema",
                        "warning",
                        (
                            f"Relation '{rel}' not in allowed_relations for "
                            f"'{src.entity_type}' ({src.name} -> {tgt.name})."
                        ),
                        {
                            "relation_type": rel,
                            "source_name": src.name,
                            "source_type": src.entity_type,
                            "target_name": tgt.name,
                            "allowed_relations": sorted(allowed),
                        },
                    )
            props = _clean_properties(item.get("properties"))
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

        if unresolved_links and event_logger is not None:
            skipped_capped, skipped_truncated = cap_log_items(skipped_link_details)
            event_logger(
                "ontology_extract",
                "warning",
                f"Skipped {unresolved_links} unresolved or self-loop link candidate(s).",
                {
                    "unresolved_or_self_loop_links": unresolved_links,
                    "skipped_links": skipped_capped,
                    "skipped_links_truncated": skipped_truncated,
                },
            )

        return ExtractionResult(entities=merged_entities, links=list(links_by_sig.values()))

    def _extract_heuristic(
        self,
        document: Document,
        chunks: list[Chunk],
        event_logger: EventLogger | None = None,
        *,
        include_headings: bool = True,
    ) -> ExtractionResult:
        """Deterministic extraction using frontmatter, headings, wikilinks, and backtick terms."""
        entities: dict[tuple[str, str], EntityInstance] = {}
        chunk_mentions: dict[str, list[tuple[str, str]]] = {}
        source_counts = {
            "document": 0,
            "authors": 0,
            "tags": 0,
            "headings": 0,
            "wikilinks": 0,
            "code_terms": 0,
        }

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
        if doc_ent:
            source_counts["document"] += 1

        # 2. Frontmatter metadata: author & tags
        author = document.metadata.get("author")
        author_ents: list[EntityInstance] = []
        if isinstance(author, str) and author.strip():
            ent = register(author.strip(), "Person")
            if ent:
                author_ents.append(ent)
                source_counts["authors"] += 1
        elif isinstance(author, list):
            for a in author:
                if isinstance(a, str) and a.strip():
                    ent = register(a.strip(), "Person")
                    if ent:
                        author_ents.append(ent)
                        source_counts["authors"] += 1

        tags = document.metadata.get("tags")
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        if isinstance(tags, list):
            for tag in tags:
                if isinstance(tag, str) and tag.strip():
                    clean_tag = tag.strip()
                    if clean_tag.lower() in _NON_ONTOLOGY_TAGS:
                        continue
                    ent = register(clean_tag, "Concept", properties={"source": "frontmatter_tag"})
                    if ent:
                        source_counts["tags"] += 1

        # 3. Extract from chunks: headings (optional), [[wikilinks]], inline `code` terms
        for chunk in chunks:
            if include_headings:
                for heading in chunk.metadata.heading_path:
                    is_page_hdr = bool(
                        re.match(
                            r"^(?:page\s+\d+|第\s*\d+\s*[页頁])$",
                            heading.strip(),
                            re.IGNORECASE,
                        )
                    )
                    if (
                        heading
                        and not is_page_hdr
                        and normalize_entity_name(heading) != normalize_entity_name(document.title)
                    ):
                        clean_heading = _clean_heading_entity_name(heading)
                        if (
                            clean_heading
                            and normalize_entity_name(clean_heading)
                            != normalize_entity_name(document.title)
                            and register(clean_heading, "Concept", chunk_id=chunk.id)
                        ):
                            source_counts["headings"] += 1

            for match in _WIKILINK_RE.finditer(chunk.content):
                if register(match.group(1), "Concept", chunk_id=chunk.id):
                    source_counts["wikilinks"] += 1

            without_fences = _CODE_BLOCK_RE.sub("", chunk.content)
            for match in _BACKTICK_RE.finditer(without_fences):
                term = match.group(1)
                if "/" not in term and "." not in term and register(
                    term, "Technology", chunk_id=chunk.id
                ):
                    source_counts["code_terms"] += 1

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

        if event_logger is not None:
            event_logger(
                "ontology_extract",
                "info",
                (
                    f"Heuristic scan signals: doc={source_counts['document']}, "
                    f"authors={source_counts['authors']}, tags={source_counts['tags']}, "
                    f"headings={source_counts['headings']}, "
                    f"wikilinks={source_counts['wikilinks']}, "
                    f"code_terms={source_counts['code_terms']}."
                ),
                {"mode": "heuristic", "signal_counts": source_counts},
            )

        return ExtractionResult(entities=list(entities.values()), links=links)
