"""High-level OntologyManager coordinating schema, entities, links, and extraction."""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from doc_tor.models.document import Chunk, Document
from doc_tor.models.ontology import (
    EntityInstance,
    ExtractionResult,
    LinkStatus,
    LinkTypeDefinition,
    OntologyConstraint,
    OntologyEvolutionEvent,
    OntologyRule,
    OntologyType,
    PropertyFact,
    RelationLink,
)
from doc_tor.ontology.dissector import DocumentOntologyDissector
from doc_tor.ontology.evaluator import _canonical_metric_key, parse_quantity
from doc_tor.ontology.extractor import (
    OntologyExtractor,
    merge_aliases,
    merge_properties,
    merge_summary,
    merge_unique_strings,
)
from doc_tor.ontology.resolution import (
    canonicalize_entity_key,
    fold_cjk_variants,
    preferred_entity_type,
    resolve_matching_entity,
    suggest_duplicate_entities,
)
from doc_tor.ontology.schema import DEFAULT_ONTOLOGY_TYPES
from doc_tor.processing_log import cap_log_items
from doc_tor.storage.graph import (
    OntologyGraphStore,
    normalize_entity_name,
    normalize_property_key,
)

_ISO_DATE_LIKE_RE = re.compile(r"^\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?(?:[T\s]\d{1,2}:\d{2}.*)?$")
_CODE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*\s*\d")
_LEADING_QTY_RE = re.compile(
    r"^(?:[≈~±<>≤≥]|约|約|近|超|达|達|至少|不低于|不低於|不超过|不超過|"
    r"HK\$|US\$|CN¥|RMB|\$|¥|€|£)?\s*(?:[-+]?\d|[一二两兩三四五六七八九十])",
    re.IGNORECASE,
)


def _extract_fact_quantity(raw: Any) -> tuple[float | None, str]:
    """Parse numeric value and unit via evaluator.parse_quantity while skipping dates/IDs."""
    if raw is None or isinstance(raw, bool):
        return None, ""
    if isinstance(raw, (int, float)):
        return float(raw), ""
    text = unicodedata.normalize("NFKC", str(raw)).strip()
    if not text:
        return None, ""
    lead = re.split(r"[\[\(（]", text, maxsplit=1)[0].strip() or text
    if _ISO_DATE_LIKE_RE.match(lead) or _CODE_IDENTIFIER_RE.match(lead):
        return None, ""
    if not _LEADING_QTY_RE.match(lead):
        return None, ""
    parsed = parse_quantity(raw)
    if parsed is None:
        return None, ""
    return parsed.raw_value, parsed.unit


class OntologyManager:
    """Facade over OntologyGraphStore, OntologyExtractor, and DocumentOntologyDissector."""

    def __init__(
        self,
        graph_store: OntologyGraphStore,
        extractor: OntologyExtractor,
        dissector: DocumentOntologyDissector | None = None,
    ) -> None:
        self.graph_store = graph_store
        self.extractor = extractor
        self.dissector = dissector or DocumentOntologyDissector(llm=extractor.llm)

    @property
    def last_extraction_error(self) -> str | None:
        """Return the last LLM extraction error message if fallback occurred."""
        return self.extractor.last_error

    def seed_default_types(self) -> list[OntologyType]:
        """Ensure starter ontology types exist without overwriting user-customized types."""
        seeded: list[OntologyType] = []
        for otype in DEFAULT_ONTOLOGY_TYPES:
            existing = self.graph_store.get_type(otype.name)
            if existing is None:
                self.graph_store.upsert_type(otype)
                seeded.append(otype)
            else:
                seeded.append(existing)
        return seeded

    def seed_code_types(self) -> list[OntologyType]:
        """Ensure Python Code Ontology types exist without overwriting customizations."""
        from doc_tor.code.schema import CODE_ONTOLOGY_TYPES

        seeded: list[OntologyType] = []
        for otype in CODE_ONTOLOGY_TYPES:
            existing = self.graph_store.get_type(otype.name)
            if existing is None:
                self.graph_store.upsert_type(otype)
                seeded.append(otype)
            else:
                seeded.append(existing)
        return seeded

    def register_type(self, ontology_type: OntologyType) -> OntologyType:
        saved = self.graph_store.upsert_type(ontology_type)
        self.graph_store.bump_ontology_revision()
        return saved

    def get_type(self, name: str) -> OntologyType | None:
        return self.graph_store.get_type(name)

    def list_types(self) -> list[OntologyType]:
        return self.graph_store.list_types()

    def _load_candidate_vectors(self) -> dict[str, list[float]]:
        """Load persisted float32 entity vectors keyed by entity_id for Tier-4 resolution."""
        with self.graph_store.db.lock:
            rows = self.graph_store.db.conn.execute(
                "SELECT entity_id, vector FROM entity_vectors"
            ).fetchall()
        if not rows:
            return {}
        return {
            str(r["entity_id"]): np.frombuffer(r["vector"], dtype=np.float32).tolist()
            for r in rows
        }

    @staticmethod
    def _align_incoming_properties(
        existing_props: dict[str, Any],
        incoming_props: dict[str, Any],
    ) -> dict[str, Any]:
        """Align incoming CJK-variant property keys onto existing surface keys on an entity."""
        existing_by_folded = {
            normalize_property_key(fold_cjk_variants(str(k))): str(k)
            for k in existing_props
            if str(k).strip()
        }
        aligned: dict[str, Any] = {}
        for raw_k, val in incoming_props.items():
            clean_k = str(raw_k).strip()
            if not clean_k:
                continue
            folded_norm = normalize_property_key(fold_cjk_variants(clean_k))
            target_k = existing_by_folded.get(folded_norm, clean_k)
            aligned[target_k] = val
        return aligned

    @staticmethod
    def _is_empty_fact_value(val: Any) -> bool:
        return val is None or val == "" or val == [] or val == {}

    def _build_property_fact(
        self,
        *,
        entity_id: str,
        prop_key: str,
        prop_val: Any,
        source_doc_id: str,
        source_chunk_id: str = "",
        effective_period: str = "",
        as_of: str = "",
        confidence: float = 0.85,
        created_at: datetime | None = None,
    ) -> PropertyFact:
        clean_key = str(prop_key).strip()
        folded_key = fold_cjk_variants(clean_key)
        num_val, unit_str = _extract_fact_quantity(prop_val)
        metric_key = _canonical_metric_key(clean_key) or _canonical_metric_key(folded_key)
        kwargs: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "entity_id": entity_id,
            "property_key": clean_key,
            "normalized_key": normalize_property_key(clean_key),
            "canonical_metric": metric_key,
            "value": prop_val,
            "num_value": num_val,
            "unit": unit_str,
            "effective_period": effective_period,
            "as_of": as_of,
            "confidence": confidence,
            "source_doc_id": source_doc_id,
            "source_chunk_id": source_chunk_id,
        }
        if created_at is not None:
            kwargs["created_at"] = created_at
        return PropertyFact(**kwargs)

    def _sync_manual_property_facts(
        self,
        entity_id: str,
        properties: dict[str, Any],
    ) -> None:
        """Record/reconcile source_doc_id='manual' PropertyFacts so manual edits survive deletes."""
        existing_facts = self.graph_store.list_property_facts(entity_id=entity_id)
        latest_doc_fact_by_norm: dict[str, PropertyFact] = {}
        manual_fact_ids_by_norm: dict[str, list[str]] = {}
        for fact in existing_facts:
            if fact.source_doc_id == "manual":
                manual_fact_ids_by_norm.setdefault(fact.normalized_key, []).append(fact.id)
            else:
                prev_doc_fact = latest_doc_fact_by_norm.get(fact.normalized_key)
                if prev_doc_fact is None or (
                    bool(fact.effective_period),
                    fact.effective_period,
                    fact.as_of,
                    fact.created_at.isoformat(),
                    fact.confidence,
                ) >= (
                    bool(prev_doc_fact.effective_period),
                    prev_doc_fact.effective_period,
                    prev_doc_fact.as_of,
                    prev_doc_fact.created_at.isoformat(),
                    prev_doc_fact.confidence,
                ):
                    latest_doc_fact_by_norm[fact.normalized_key] = fact

        passed_norms: set[str] = set()
        facts_to_record: list[PropertyFact] = []
        for raw_k, val in properties.items():
            clean_k = str(raw_k).strip()
            if not clean_k:
                continue
            norm_k = normalize_property_key(clean_k)
            if not norm_k:
                continue
            passed_norms.add(norm_k)
            doc_fact = latest_doc_fact_by_norm.get(norm_k)
            if (
                doc_fact is not None
                and doc_fact.value == val
                and norm_k not in manual_fact_ids_by_norm
            ):
                continue
            facts_to_record.append(
                self._build_property_fact(
                    entity_id=entity_id,
                    prop_key=clean_k,
                    prop_val=val,
                    source_doc_id="manual",
                    effective_period=doc_fact.effective_period if doc_fact else "",
                    as_of=doc_fact.as_of if doc_fact else "",
                    confidence=1.0,
                )
            )

        stale_manual_ids = [
            fid
            for nk, fids in manual_fact_ids_by_norm.items()
            if nk not in passed_norms
            for fid in fids
        ]
        if stale_manual_ids:
            placeholders = ",".join("?" for _ in stale_manual_ids)
            with self.graph_store.db.lock, self.graph_store.db.conn:
                self.graph_store.db.conn.execute(
                    f"DELETE FROM entity_property_facts WHERE id IN ({placeholders})",
                    tuple(stale_manual_ids),
                )

        if facts_to_record:
            self.graph_store.record_property_facts(facts_to_record, rematerialize=False)

    def add_entity(
        self,
        name: str,
        entity_type: str = "Concept",
        aliases: list[str] | None = None,
        properties: dict[str, Any] | None = None,
        summary: str = "",
        source_doc_ids: list[str] | None = None,
        source_chunk_ids: list[str] | None = None,
    ) -> EntityInstance:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Entity name must not be empty")
        entity = EntityInstance(
            id=str(uuid.uuid4()),
            name=clean_name,
            canonical_key=canonicalize_entity_key(clean_name),
            entity_type=entity_type.strip() or "Concept",
            aliases=list(aliases or []),
            properties=dict(properties or {}),
            summary=summary,
            source_doc_ids=list(source_doc_ids or []),
            source_chunk_ids=list(source_chunk_ids or []),
        )
        persisted = self.graph_store.upsert_entity(entity)
        if properties:
            self._sync_manual_property_facts(persisted.id, dict(properties))
        self.graph_store.bump_ontology_revision()
        return persisted

    def upsert_entity(self, entity: EntityInstance) -> EntityInstance:
        if not entity.canonical_key and entity.name:
            entity = entity.model_copy(
                update={"canonical_key": canonicalize_entity_key(entity.name)}
            )
        return self.graph_store.upsert_entity(entity)

    def get_entity(self, entity_id: str) -> EntityInstance | None:
        return self.graph_store.get_entity(entity_id)

    def update_entity(
        self,
        entity_id: str,
        *,
        name: str | None = None,
        entity_type: str | None = None,
        aliases: list[str] | None = None,
        properties: dict[str, Any] | None = None,
        summary: str | None = None,
    ) -> EntityInstance | None:
        updated = self.graph_store.update_entity(
            entity_id,
            name=name,
            entity_type=entity_type,
            aliases=aliases,
            properties=properties,
            summary=summary,
        )
        if updated is not None:
            if properties is not None:
                self._sync_manual_property_facts(updated.id, dict(properties))
            self.graph_store.bump_ontology_revision()
        return updated

    def delete_entity(self, entity_id: str) -> bool:
        deleted = self.graph_store.delete_entity(entity_id)
        if deleted:
            self.graph_store.bump_ontology_revision()
        return deleted

    def find_entity_by_name(
        self, name: str, entity_type: str | None = None
    ) -> EntityInstance | None:
        found = self.graph_store.get_entity_by_name(name, entity_type=entity_type)
        if found is not None:
            return found
        canon = canonicalize_entity_key(name)
        if canon:
            return self.graph_store.get_entity_by_canonical_key(canon, entity_type=entity_type)
        return None

    def list_entities(self, entity_type: str | None = None) -> list[EntityInstance]:
        return self.graph_store.list_entities(entity_type=entity_type)

    def suggest_entity_merges(
        self, min_score: float = 0.78, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Suggest duplicate entity pairs ranked by multi-tier similarity for merge governance."""
        candidate_vectors = self._load_candidate_vectors() or None
        return suggest_duplicate_entities(
            self.list_entities(),
            candidate_vectors=candidate_vectors,
            min_score=min_score,
            limit=limit,
        )

    def merge_entities(self, source_entity_id: str, target_entity_id: str) -> EntityInstance:
        """Merge source entity into target entity, rewiring facts & links and logging evolution."""
        if source_entity_id == target_entity_id:
            raise ValueError("Source and target entity IDs must be different.")
        source = self.graph_store.get_entity(source_entity_id)
        if source is None:
            raise ValueError(f"Source entity '{source_entity_id}' not found.")
        target = self.graph_store.get_entity(target_entity_id)
        if target is None:
            raise ValueError(f"Target entity '{target_entity_id}' not found.")

        merged_type = preferred_entity_type(target.entity_type, source.entity_type)
        merged_aliases = merge_aliases(
            target.name,
            target.aliases,
            [source.name, *source.aliases],
        )
        merged_props = merge_properties(target.properties, source.properties)
        merged_summary = merge_summary(target.summary, source.summary)
        merged_doc_ids = merge_unique_strings(target.source_doc_ids, source.source_doc_ids)
        merged_chunk_ids = merge_unique_strings(target.source_chunk_ids, source.source_chunk_ids)

        source_facts = self.graph_store.list_property_facts(entity_id=source.id)
        target_facts = self.graph_store.list_property_facts(entity_id=target.id)
        source_links = self.graph_store.list_links(entity_id=source.id)

        synthesized_facts: list[PropertyFact] = []
        if source_facts or target_facts:
            target_fact_norms = {f.normalized_key for f in target_facts}
            target_fallback_doc = target.source_doc_ids[0] if target.source_doc_ids else "manual"
            for k, v in target.properties.items():
                clean_k = str(k).strip()
                if not clean_k:
                    continue
                nk = normalize_property_key(fold_cjk_variants(clean_k))
                if nk and nk not in target_fact_norms:
                    synthesized_facts.append(
                        self._build_property_fact(
                            entity_id=target.id,
                            prop_key=clean_k,
                            prop_val=v,
                            source_doc_id=target_fallback_doc,
                        )
                    )
            source_fact_norms = {f.normalized_key for f in source_facts}
            source_fallback_doc = source.source_doc_ids[0] if source.source_doc_ids else "manual"
            for k, v in source.properties.items():
                clean_k = str(k).strip()
                if not clean_k:
                    continue
                nk = normalize_property_key(fold_cjk_variants(clean_k))
                if nk and nk not in source_fact_norms:
                    synthesized_facts.append(
                        self._build_property_fact(
                            entity_id=target.id,
                            prop_key=clean_k,
                            prop_val=v,
                            source_doc_id=source_fallback_doc,
                        )
                    )

        # Delete source first so (canonical_key, merged_type) cannot collide with source's old row
        self.graph_store.delete_entity(source.id)

        desired_canonical = (
            canonicalize_entity_key(target.name)
            or target.canonical_key
            or normalize_entity_name(target.name)
        )
        occupant = self.graph_store.get_entity_by_canonical_key(desired_canonical, merged_type)
        effective_canonical = (
            desired_canonical
            if (occupant is None or occupant.id == target.id)
            else target.canonical_key
        )
        with self.graph_store.db.lock, self.graph_store.db.conn:
            self.graph_store.db.conn.execute(
                "UPDATE entities SET canonical_key = ?, entity_type = ? WHERE id = ?",
                (effective_canonical, merged_type, target.id),
            )

        updated_target = target.model_copy(
            update={
                "canonical_key": effective_canonical,
                "entity_type": merged_type,
                "aliases": merged_aliases,
                "properties": merged_props,
                "summary": merged_summary,
                "source_doc_ids": merged_doc_ids,
                "source_chunk_ids": merged_chunk_ids,
            }
        )
        self.graph_store.upsert_entity(updated_target)

        rewired_links = 0
        for lk in source_links:
            new_src = target.id if lk.source_entity_id == source.id else lk.source_entity_id
            new_tgt = target.id if lk.target_entity_id == source.id else lk.target_entity_id
            if new_src == new_tgt:
                continue
            if new_src != target.id and self.graph_store.get_entity(new_src) is None:
                continue
            if new_tgt != target.id and self.graph_store.get_entity(new_tgt) is None:
                continue
            self.graph_store.add_link(
                lk.model_copy(
                    update={
                        "id": str(uuid.uuid4()),
                        "source_entity_id": new_src,
                        "target_entity_id": new_tgt,
                    }
                )
            )
            rewired_links += 1

        moved_facts = [
            f.model_copy(update={"id": str(uuid.uuid4()), "entity_id": target.id})
            for f in source_facts
        ] + synthesized_facts
        if moved_facts:
            self.graph_store.record_property_facts(moved_facts, rematerialize=True)
        elif target_facts:
            self.graph_store.rematerialize_entity_properties(target.id)

        final_target = self.graph_store.get_entity(target.id)
        assert final_target is not None

        rev = self.graph_store.bump_ontology_revision()
        self.graph_store.record_evolution_event(
            OntologyEvolutionEvent(
                id=str(uuid.uuid4()),
                schema_version=rev,
                trigger="merge",
                event_type="entity_merged",
                target_api_name=final_target.name,
                summary=(
                    f"合并实体「{source.name}」({source.entity_type}) 至 "
                    f"「{final_target.name}」({final_target.entity_type})。"
                ),
                diff={
                    "source_entity_id": source.id,
                    "source_name": source.name,
                    "source_type": source.entity_type,
                    "target_entity_id": final_target.id,
                    "target_name": final_target.name,
                    "target_type": final_target.entity_type,
                    "rewired_links": rewired_links,
                    "moved_facts": len(source_facts),
                },
            )
        )
        return final_target

    def _persist_matched_entity(
        self,
        match: EntityInstance,
        candidate: EntityInstance,
    ) -> tuple[EntityInstance, str | None]:
        """Persist candidate onto match, safely handling canonical_key and entity_type promotion.

        Returns ``(persisted_entity, absorbed_entity_id_or_None)``.
        """
        new_canonical = (
            normalize_entity_name(candidate.canonical_key)
            if candidate.canonical_key
            else normalize_entity_name(candidate.name)
        )
        new_type = candidate.entity_type
        if (match.canonical_key, match.entity_type) != (new_canonical, new_type):
            conflict = self.graph_store.get_entity_by_canonical_key(new_canonical, new_type)
            if conflict is not None and conflict.id != match.id:
                merged_into_conflict = self.merge_entities(match.id, conflict.id)
                retargeted = merged_into_conflict.model_copy(
                    update={
                        "aliases": merge_aliases(
                            merged_into_conflict.name,
                            merged_into_conflict.aliases,
                            candidate.aliases,
                        ),
                        "properties": merge_properties(
                            merged_into_conflict.properties,
                            candidate.properties,
                        ),
                        "summary": merge_summary(
                            merged_into_conflict.summary,
                            candidate.summary,
                        ),
                        "source_doc_ids": merge_unique_strings(
                            merged_into_conflict.source_doc_ids,
                            candidate.source_doc_ids,
                        ),
                        "source_chunk_ids": merge_unique_strings(
                            merged_into_conflict.source_chunk_ids,
                            candidate.source_chunk_ids,
                        ),
                    }
                )
                return self.graph_store.upsert_entity(retargeted), match.id

            with self.graph_store.db.lock, self.graph_store.db.conn:
                self.graph_store.db.conn.execute(
                    "UPDATE entities SET canonical_key = ?, entity_type = ? WHERE id = ?",
                    (new_canonical, new_type, match.id),
                )

        normalized_candidate = candidate.model_copy(
            update={"canonical_key": new_canonical, "entity_type": new_type}
        )
        return self.graph_store.upsert_entity(normalized_candidate), None

    def _ensure_link_type_for_link(self, link: RelationLink) -> None:
        """Upsert LinkTypeDefinition for manually created links so v2 linkTypes stays fresh."""
        rel_name = link.relation_type.strip().upper() or "RELATES_TO"
        src = self.graph_store.get_entity(link.source_entity_id)
        tgt = self.graph_store.get_entity(link.target_entity_id)
        src_types = [src.entity_type] if src is not None and src.entity_type else []
        tgt_types = [tgt.entity_type] if tgt is not None and tgt.entity_type else []
        clean_status = (
            (link.status or LinkStatus.ACTIVE.value).strip().lower() or LinkStatus.ACTIVE.value
        )

        domain_names: list[str] = []
        seen_doms: set[str] = set()
        for ent in (src, tgt):
            if ent is None:
                continue
            for doc_id in ent.source_doc_ids:
                for dlink in self.graph_store.get_document_domains(doc_id):
                    if dlink.domain_api_name not in seen_doms:
                        seen_doms.add(dlink.domain_api_name)
                        domain_names.append(dlink.domain_api_name)
            if not ent.source_doc_ids:
                prop_dom = ent.properties.get("domain")
                if isinstance(prop_dom, str) and prop_dom.strip():
                    d_clean = prop_dom.strip().lower()
                    if d_clean not in seen_doms:
                        seen_doms.add(d_clean)
                        domain_names.append(d_clean)

        existing = self.graph_store.get_link_type(rel_name)
        if existing is None:
            self.graph_store.upsert_link_type(
                LinkTypeDefinition(
                    api_name=rel_name,
                    display_name=rel_name.replace("_", " ").title(),
                    description=f"Manually registered relation type {rel_name}.",
                    source_object_types=sorted(set(src_types)),
                    target_object_types=sorted(set(tgt_types)),
                    cardinality="MANY_TO_MANY",
                    allowed_statuses=[clean_status],
                    domain_api_names=sorted(domain_names),
                    source_doc_ids=[],
                    locked=False,
                    version=1,
                )
            )
            return

        new_src = sorted(merge_unique_strings(existing.source_object_types, src_types))
        new_tgt = sorted(merge_unique_strings(existing.target_object_types, tgt_types))
        new_statuses = sorted(merge_unique_strings(existing.allowed_statuses, [clean_status]))
        new_domains = sorted(merge_unique_strings(existing.domain_api_names, domain_names))
        if (
            new_src != existing.source_object_types
            or new_tgt != existing.target_object_types
            or new_statuses != existing.allowed_statuses
            or new_domains != existing.domain_api_names
        ):
            self.graph_store.upsert_link_type(
                existing.model_copy(
                    update={
                        "source_object_types": new_src,
                        "target_object_types": new_tgt,
                        "allowed_statuses": new_statuses,
                        "domain_api_names": new_domains,
                        "version": existing.version + 1,
                    }
                )
            )

    def add_link(
        self,
        source_entity_id: str,
        relation_type: str,
        target_entity_id: str,
        properties: dict[str, Any] | None = None,
        weight: float = 1.0,
        evidence_chunk_id: str | None = None,
        status: str = LinkStatus.ACTIVE.value,
        condition: str = "",
        evidence_excerpt: str = "",
    ) -> RelationLink:
        if source_entity_id == target_entity_id:
            raise ValueError("Source and target entity IDs must be different.")
        clean_status = (
            (status or LinkStatus.ACTIVE.value).strip().lower() or LinkStatus.ACTIVE.value
        )
        link = RelationLink(
            id=str(uuid.uuid4()),
            source_entity_id=source_entity_id,
            relation_type=relation_type.strip().upper() or "RELATES_TO",
            target_entity_id=target_entity_id,
            status=clean_status,
            condition=condition.strip(),
            evidence_excerpt=evidence_excerpt.strip(),
            properties=dict(properties or {}),
            weight=weight,
            evidence_chunk_id=evidence_chunk_id,
        )
        saved = self.graph_store.add_link(link)
        self._ensure_link_type_for_link(saved)
        self.graph_store.bump_ontology_revision()
        return saved

    def delete_link(self, link_id: str) -> bool:
        deleted = self.graph_store.delete_link(link_id)
        if deleted:
            self.graph_store.bump_ontology_revision()
        return deleted

    def list_links(self, entity_id: str | None = None) -> list[RelationLink]:
        return self.graph_store.list_links(entity_id=entity_id)

    def get_neighbors(
        self, entity_id: str, depth: int = 1
    ) -> tuple[list[EntityInstance], list[RelationLink]]:
        return self.graph_store.get_neighbors(entity_id, depth=depth)

    def list_rules(
        self, document_id: str | None = None, *, status: str | None = None
    ) -> list[OntologyRule]:
        return self.graph_store.list_rules(document_id=document_id, status=status)

    def list_constraints(
        self, document_id: str | None = None, *, severity: str | None = None
    ) -> list[OntologyConstraint]:
        return self.graph_store.list_constraints(document_id=document_id, severity=severity)

    def extract_and_store(
        self,
        document: Document,
        chunks: list[Chunk],
        event_logger: Callable[[str, str, str, dict[str, Any]], None] | None = None,
    ) -> ExtractionResult:
        """Extract entities, properties, stateful links, rules & constraints and persist them."""
        raw_result = self.extractor.extract(
            document,
            chunks,
            self.list_types(),
            event_logger=event_logger,
        )
        result = self.dissector.dissect(
            document,
            chunks,
            raw_result.entities,
            raw_result.links,
            prefer_llm_entities=(self.extractor.last_mode == "llm"),
        )
        existing_entities = self.graph_store.list_entities()
        candidate_vectors = self._load_candidate_vectors() or None
        id_remap: dict[str, str] = {}
        stored_by_id: dict[str, EntityInstance] = {}
        entity_events: list[dict[str, Any]] = []
        created_count = 0
        merged_count = 0

        for entity in result.entities:
            incoming_canon = canonicalize_entity_key(entity.name)
            prepared_incoming = entity.model_copy(
                update={
                    "canonical_key": incoming_canon or entity.canonical_key,
                    "source_doc_ids": merge_unique_strings(entity.source_doc_ids, [document.id]),
                }
            )
            match = resolve_matching_entity(
                prepared_incoming,
                existing_entities,
                candidate_vectors=candidate_vectors,
            )
            if match is not None:
                promoted_type = preferred_entity_type(
                    match.entity_type, prepared_incoming.entity_type
                )
                merged_aliases = merge_aliases(
                    match.name,
                    match.aliases,
                    [prepared_incoming.name, *prepared_incoming.aliases],
                )
                aligned_incoming_props = self._align_incoming_properties(
                    match.properties, prepared_incoming.properties
                )
                merged_props = merge_properties(match.properties, aligned_incoming_props)
                added_aliases = [a for a in merged_aliases if a not in match.aliases]
                added_prop_keys = [
                    k
                    for k, v in aligned_incoming_props.items()
                    if match.properties.get(k) != v
                ]
                match_canon = canonicalize_entity_key(match.name) or match.canonical_key
                candidate = match.model_copy(
                    update={
                        "canonical_key": match_canon,
                        "entity_type": promoted_type,
                        "aliases": merged_aliases,
                        "properties": merged_props,
                        "summary": merge_summary(match.summary, prepared_incoming.summary),
                        "source_doc_ids": merge_unique_strings(
                            match.source_doc_ids, prepared_incoming.source_doc_ids
                        ),
                        "source_chunk_ids": merge_unique_strings(
                            match.source_chunk_ids, prepared_incoming.source_chunk_ids
                        ),
                    }
                )
                persisted, absorbed_id = self._persist_matched_entity(match, candidate)
                if absorbed_id is not None:
                    existing_entities = [
                        persisted if e.id == persisted.id else e
                        for e in existing_entities
                        if e.id != absorbed_id
                    ]
                    if all(e.id != persisted.id for e in existing_entities):
                        existing_entities.append(persisted)
                    stored_by_id.pop(absorbed_id, None)
                    for k_old, v_old in list(id_remap.items()):
                        if v_old == absorbed_id:
                            id_remap[k_old] = persisted.id
                else:
                    existing_entities[existing_entities.index(match)] = persisted
                merged_count += 1
                entity_events.append(
                    {
                        "action": "merged",
                        "entity_id": persisted.id,
                        "name": persisted.name,
                        "entity_type": persisted.entity_type,
                        "incoming_name": prepared_incoming.name,
                        "incoming_type": prepared_incoming.entity_type,
                        "added_aliases": added_aliases,
                        "added_property_keys": added_prop_keys,
                        "properties": persisted.properties,
                        "source_doc_ids": persisted.source_doc_ids,
                        "source_chunk_ids": persisted.source_chunk_ids,
                    }
                )
            else:
                persisted = self.graph_store.upsert_entity(prepared_incoming)
                replaced_existing = False
                for idx_e, existing_e in enumerate(existing_entities):
                    if existing_e.id == persisted.id:
                        existing_entities[idx_e] = persisted
                        replaced_existing = True
                        break
                if not replaced_existing:
                    existing_entities.append(persisted)
                created_count += 1
                entity_events.append(
                    {
                        "action": "created",
                        "entity_id": persisted.id,
                        "name": persisted.name,
                        "entity_type": persisted.entity_type,
                        "aliases": persisted.aliases,
                        "properties": persisted.properties,
                        "summary": persisted.summary,
                        "source_doc_ids": persisted.source_doc_ids,
                        "source_chunk_ids": persisted.source_chunk_ids,
                    }
                )

            id_remap[entity.id] = persisted.id
            stored_by_id[persisted.id] = persisted

        # Record multi-period provenance-tracked PropertyFacts and rematerialize properties
        doc_ctx = self.dissector.last_document_context or {}
        effective_period = str(doc_ctx.get("effective_period") or "").strip()
        as_of = str(doc_ctx.get("as_of") or "").strip()
        is_timeless_doc = not effective_period and not as_of
        timeless_min_created: dict[tuple[str, str], datetime] = {}
        if is_timeless_doc:
            for pid in set(stored_by_id.keys()):
                for existing_fact in self.graph_store.list_property_facts(entity_id=pid):
                    if (
                        existing_fact.source_doc_id == document.id
                        or existing_fact.effective_period != ""
                        or existing_fact.as_of != ""
                        or self._is_empty_fact_value(existing_fact.value)
                    ):
                        continue
                    pair = (pid, existing_fact.normalized_key)
                    prev_min = timeless_min_created.get(pair)
                    if prev_min is None or existing_fact.created_at < prev_min:
                        timeless_min_created[pair] = existing_fact.created_at

        doc_chunk_prefix = f"{document.id}:chunk:"
        default_chunk_id = chunks[0].id if chunks else ""
        facts_to_record: list[PropertyFact] = []
        for entity in result.entities:
            persisted_id = id_remap.get(entity.id)
            if not persisted_id or not entity.properties:
                continue
            persisted_ent = stored_by_id.get(persisted_id)
            aligned_props = (
                self._align_incoming_properties(persisted_ent.properties, entity.properties)
                if persisted_ent is not None
                else entity.properties
            )
            doc_chunks = [c for c in entity.source_chunk_ids if c.startswith(doc_chunk_prefix)]
            source_chunk_id = doc_chunks[0] if doc_chunks else default_chunk_id
            for raw_key, raw_val in aligned_props.items():
                clean_key = str(raw_key).strip()
                if not clean_key or self._is_empty_fact_value(raw_val):
                    continue
                fact_created_at: datetime | None = None
                if is_timeless_doc:
                    pair = (persisted_id, normalize_property_key(clean_key))
                    if pair in timeless_min_created:
                        fact_created_at = timeless_min_created[pair] - timedelta(microseconds=1)
                        timeless_min_created[pair] = fact_created_at
                facts_to_record.append(
                    self._build_property_fact(
                        entity_id=persisted_id,
                        prop_key=clean_key,
                        prop_val=raw_val,
                        source_doc_id=document.id,
                        source_chunk_id=source_chunk_id,
                        effective_period=effective_period,
                        as_of=as_of,
                        created_at=fact_created_at,
                    )
                )

        if facts_to_record:
            self.graph_store.record_property_facts(facts_to_record, rematerialize=True)
            for pid in list(stored_by_id.keys()):
                refreshed = self.graph_store.get_entity(pid)
                if refreshed is not None:
                    stored_by_id[pid] = refreshed
            for ev in entity_events:
                ref_ent = stored_by_id.get(str(ev.get("entity_id") or ""))
                if ref_ent is not None:
                    ev["properties"] = ref_ent.properties

        stored_links: list[RelationLink] = []
        link_events: list[dict[str, Any]] = []
        skipped_links = 0
        for link in result.links:
            src_id = id_remap.get(link.source_entity_id)
            tgt_id = id_remap.get(link.target_entity_id)
            if not src_id or not tgt_id:
                skipped_links += 1
                link_events.append(
                    {
                        "action": "skipped",
                        "reason": "missing_endpoint",
                        "relation_type": link.relation_type,
                        "source_entity_id": link.source_entity_id,
                        "target_entity_id": link.target_entity_id,
                    }
                )
                continue
            if src_id == tgt_id:
                skipped_links += 1
                link_events.append(
                    {
                        "action": "skipped",
                        "reason": "self_loop",
                        "relation_type": link.relation_type,
                        "source_name": stored_by_id[src_id].name,
                        "target_name": stored_by_id[tgt_id].name,
                    }
                )
                continue
            remapped = link.model_copy(
                update={
                    "source_entity_id": src_id,
                    "target_entity_id": tgt_id,
                    "source_doc_id": document.id,
                }
            )
            saved_link = self.graph_store.add_link(remapped)
            stored_links.append(saved_link)
            link_events.append(
                {
                    "action": "stored",
                    "link_id": saved_link.id,
                    "source_name": stored_by_id[src_id].name,
                    "relation_type": saved_link.relation_type,
                    "target_name": stored_by_id[tgt_id].name,
                    "status": saved_link.status,
                    "condition": saved_link.condition,
                    "weight": saved_link.weight,
                    "source_doc_id": saved_link.source_doc_id,
                    "evidence_chunk_id": saved_link.evidence_chunk_id,
                }
            )

        stored_rules = self.graph_store.replace_document_rules(document.id, result.rules)
        stored_constraints = self.graph_store.replace_document_constraints(
            document.id, result.constraints
        )

        if event_logger is not None:
            ent_items, ent_truncated = cap_log_items(entity_events)
            link_items, link_truncated = cap_log_items(link_events)
            link_status_counts: dict[str, int] = {}
            for lk in stored_links:
                link_status_counts[lk.status] = link_status_counts.get(lk.status, 0) + 1
            event_logger(
                "ontology_store",
                "info",
                (
                    f"Stored ontology instances: {created_count} created, "
                    f"{merged_count} merged; {len(stored_links)} link(s) stored, "
                    f"{skipped_links} skipped; {len(stored_rules)} rule(s), "
                    f"{len(stored_constraints)} constraint(s)."
                ),
                {
                    "entities_created": created_count,
                    "entities_merged": merged_count,
                    "facts_recorded": len(facts_to_record),
                    "effective_period": effective_period,
                    "as_of": as_of,
                    "links_stored": len(stored_links),
                    "links_skipped": skipped_links,
                    "link_status_counts": link_status_counts,
                    "rules_stored": len(stored_rules),
                    "constraints_stored": len(stored_constraints),
                    "entity_events": ent_items,
                    "entity_events_truncated": ent_truncated,
                    "link_events": link_items,
                    "link_events_truncated": link_truncated,
                },
            )
            rules_capped, rules_truncated = cap_log_items(
                [r.model_dump(mode="json") for r in stored_rules], limit=30
            )
            cons_capped, cons_truncated = cap_log_items(
                [c.model_dump(mode="json") for c in stored_constraints], limit=30
            )
            event_logger(
                "ontology_dissect",
                "info",
                (
                    f"Dissected document anatomy: {len(stored_rules)} rule(s), "
                    f"{len(stored_constraints)} constraint(s), "
                    f"link states={link_status_counts}."
                ),
                {
                    "link_status_counts": link_status_counts,
                    "rule_count": len(stored_rules),
                    "constraint_count": len(stored_constraints),
                    "rules": rules_capped,
                    "rules_truncated": rules_truncated,
                    "constraints": cons_capped,
                    "constraints_truncated": cons_truncated,
                },
            )

        return ExtractionResult(
            entities=list(stored_by_id.values()),
            links=stored_links,
            rules=stored_rules,
            constraints=stored_constraints,
        )

