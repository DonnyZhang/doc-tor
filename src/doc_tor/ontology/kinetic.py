"""Phase 3 Palantir Advanced Ontology Paradigm: Chained ObjectSet Algebra & Kinetic Simulation.

Implements:
1. Composable `ObjectSet` Algebraic & Graph Traversal Pipeline (`ObjectSetStep`,
   `ObjectSetPipelineRequest`, `query_object_set`) supporting multi-step `filter`,
   `search_around`, `union`, `intersect`, and `subtract` operations with snapshot-consistent
   cursor pagination and step-by-step execution trace.
2. In-memory Kinetic What-If Guardrail Simulation (`SimulateLinkChange`,
   `SimulateChangeRequest`, `simulate_change`) evaluating baseline vs simulated quantitative/
   enum/policy `OntologyConstraint`s, `prohibited` / `required` stateful `RelationLink`s,
   and conditional `if_then` `OntologyRule` triggers without mutating SQLite.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from doc_tor.models.ontology import (
    EntityInstance,
    EvaluationStatus,
    OntologyConstraint,
    OntologyRule,
    RelationLink,
)
from doc_tor.ontology.evaluator import _is_requirement_label, _normalize_relation_api
from doc_tor.ontology.linkml import _to_snake_case
from doc_tor.ontology.query import (
    AggregationSpec,
    ObjectQueryRequest,
    OrderBySpec,
    WhereFilter,
    _compute_aggregations,
    _resolve_canonical_metric_any,
    _resolve_pagination,
    _sort_records,
    _to_comparable_pair,
    encode_page_token,
    evaluate_where,
)
from doc_tor.ontology.resolution import (
    canonicalize_entity_key,
    entity_stem_keys,
    fold_cjk_variants,
)
from doc_tor.storage.graph import normalize_entity_name, normalize_property_key

if TYPE_CHECKING:
    from doc_tor.ontology.query import OntologyQueryService


# ---------------------------------------------------------------------------
# 1. Chained ObjectSet Algebraic Pipeline Models & Executor
# ---------------------------------------------------------------------------


class ObjectSetStep(BaseModel):
    """Single algebraic or graph-traversal step in a chained Palantir ObjectSet pipeline."""

    op: str  # "filter" | "search_around" | "union" | "intersect" | "subtract"
    where: WhereFilter | None = None
    object_types: list[str] = Field(default_factory=list)
    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    query: str | None = None
    period: str | None = None
    link_types: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    direction: str = "both"  # outgoing | incoming | both
    depth: int = Field(default=1, ge=1, le=6)
    target_object_types: list[str] = Field(default_factory=list)
    target_where: WhereFilter | None = None
    other: ObjectQueryRequest | None = None


class ObjectSetPipelineRequest(BaseModel):
    """Composable multi-step Palantir ObjectSet pipeline request."""

    base: ObjectQueryRequest = Field(default_factory=ObjectQueryRequest)
    steps: list[ObjectSetStep] = Field(default_factory=list)
    include: list[str] = Field(default_factory=list)
    order_by: list[OrderBySpec] = Field(default_factory=list)
    aggregations: list[AggregationSpec] = Field(default_factory=list)
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    page_token: str | None = None
    strict_revision: bool = False


def _normalize_step_op(raw_op: str) -> str:
    cleaned = (raw_op or "").strip().lower().replace("-", "_")
    alias_map = {
        "filter": "filter",
        "where": "filter",
        "search_around": "search_around",
        "searcharound": "search_around",
        "around": "search_around",
        "traverse": "search_around",
        "union": "union",
        "or": "union",
        "intersect": "intersect",
        "intersection": "intersect",
        "and": "intersect",
        "subtract": "subtract",
        "difference": "subtract",
        "exclude": "subtract",
    }
    if cleaned not in alias_map:
        raise ValueError(
            f"Unsupported ObjectSetStep op {raw_op!r}. "
            "Expected one of: 'filter', 'search_around', 'union', 'intersect', 'subtract'."
        )
    return alias_map[cleaned]


def _step_to_object_query(step: ObjectSetStep) -> ObjectQueryRequest:
    if step.other is not None:
        return step.other
    return ObjectQueryRequest(
        domain=step.domain,
        domains=step.domains,
        object_types=step.object_types,
        query=step.query,
        period=step.period,
        where=step.where,
    )


def _execute_search_around_step(
    engine: OntologyQueryService,
    current_map: dict[str, dict[str, Any]],
    step: ObjectSetStep,
    *,
    entities: list[EntityInstance],
    ent_by_id: dict[str, EntityInstance],
    links: list[RelationLink],
    doc_context: tuple[dict[str, list[str]], dict[str, set[str]], dict[str, str]],
) -> dict[str, dict[str, Any]]:
    if not current_map:
        return {}

    doc_to_domains, _, doc_titles = doc_context
    seed_ids = list(current_map.keys())
    seed_set = set(seed_ids)

    want_rels = {r.strip().upper() for r in step.link_types if r.strip()}
    want_statuses = {s.strip().lower() for s in step.statuses if s.strip()}
    direction = (step.direction or "both").strip().lower()

    adj: dict[str, list[tuple[str, RelationLink]]] = {}
    for lk in links:
        if want_rels and lk.relation_type.upper() not in want_rels:
            continue
        if want_statuses and (lk.status or "active").lower() not in want_statuses:
            continue
        if direction in {"outgoing", "both"}:
            adj.setdefault(lk.source_entity_id, []).append((lk.target_entity_id, lk))
        if direction in {"incoming", "both"}:
            adj.setdefault(lk.target_entity_id, []).append((lk.source_entity_id, lk))

    visited_depth: dict[str, int] = {sid: 0 for sid in seed_ids}
    frontier = list(seed_ids)
    for hop in range(1, step.depth + 1):
        next_frontier: list[str] = []
        for curr in frontier:
            for nxt, _lk in adj.get(curr, []):
                if nxt not in visited_depth:
                    visited_depth[nxt] = hop
                    next_frontier.append(nxt)
        frontier = next_frontier
        if not frontier:
            break

    reached_ids = [
        eid
        for eid, _hop in sorted(visited_depth.items(), key=lambda kv: (kv[1], kv[0]))
        if eid not in seed_set and eid in ent_by_id
    ]
    if not reached_ids:
        return {}

    tgt_types = step.target_object_types or step.object_types
    tgt_where = step.target_where or step.where
    has_post_filter = bool(
        tgt_types or step.domain or step.domains or step.query or step.period or tgt_where
    )

    if has_post_filter:
        post_req = ObjectQueryRequest(
            domain=step.domain,
            domains=step.domains,
            object_types=tgt_types,
            query=step.query,
            period=step.period,
            where=tgt_where,
        )
        matched_recs = engine._evaluate_object_set_records(
            post_req,
            restrict_ids=set(reached_ids),
            doc_context=doc_context,
            entities=entities,
        )
        matched_by_id = {r["id"]: r for r in matched_recs}
        out_map: dict[str, dict[str, Any]] = {}
        for eid in reached_ids:
            if eid in matched_by_id:
                rec = matched_by_id[eid]
                rec["hop_distance"] = visited_depth[eid]
                out_map[eid] = rec
        return out_map

    out_map = {}
    for eid in reached_ids:
        ent = ent_by_id[eid]
        rec = engine._entity_to_record(ent, doc_to_domains, doc_titles)
        rec["hop_distance"] = visited_depth[eid]
        out_map[eid] = rec
    return out_map


def execute_object_set_pipeline(
    engine: OntologyQueryService,
    req: ObjectSetPipelineRequest | dict[str, Any],
) -> dict[str, Any]:
    """Execute a composable multi-step Palantir ObjectSet pipeline."""
    if isinstance(req, dict):
        req = ObjectSetPipelineRequest.model_validate(req)

    current_rev = engine.graph_store.get_ontology_revision()
    effective_offset, snapshot_warning = _resolve_pagination(
        current_rev, req.offset, req.page_token, req.strict_revision
    )

    doc_context = engine._build_domain_maps()
    doc_to_domains, _, _ = doc_context
    entities = engine.graph_store.list_entities()
    ent_by_id = {e.id: e for e in entities}
    all_links: list[RelationLink] | None = None

    base_records = engine._evaluate_object_set_records(
        req.base,
        doc_context=doc_context,
        entities=entities,
    )
    current_map: dict[str, dict[str, Any]] = {r["id"]: r for r in base_records}
    step_trace: list[dict[str, Any]] = [
        {
            "step": 0,
            "op": "base",
            "input_count": len(entities),
            "output_count": len(current_map),
        }
    ]

    active_period: str | None = req.base.period

    for step_idx, step in enumerate(req.steps, start=1):
        op = _normalize_step_op(step.op)
        in_count = len(current_map)

        if step.period and step.period.strip():
            active_period = step.period.strip()

        if op == "filter":
            if current_map:
                prior_hops = {
                    eid: rec["hop_distance"]
                    for eid, rec in current_map.items()
                    if "hop_distance" in rec
                }
                filter_req = ObjectQueryRequest(
                    domain=step.domain,
                    domains=step.domains,
                    object_types=step.object_types,
                    query=step.query,
                    period=step.period or active_period,
                    where=None,  # evaluate where after restoring hop_distance
                )
                narrowed = engine._evaluate_object_set_records(
                    filter_req,
                    restrict_ids=set(current_map.keys()),
                    doc_context=doc_context,
                    entities=entities,
                )
                next_map: dict[str, dict[str, Any]] = {}
                for rec in narrowed:
                    eid = rec["id"]
                    if eid in prior_hops:
                        rec["hop_distance"] = prior_hops[eid]
                    if step.where is not None and not evaluate_where(rec, step.where):
                        continue
                    next_map[eid] = rec
                # Preserve prior ordering unless filter had a ranking query
                if not (step.query and step.query.strip()):
                    current_map = {
                        eid: next_map[eid] for eid in current_map if eid in next_map
                    }
                else:
                    current_map = next_map

        elif op == "search_around":
            if all_links is None:
                all_links = engine.graph_store.list_links()
            current_map = _execute_search_around_step(
                engine,
                current_map,
                step,
                entities=entities,
                ent_by_id=ent_by_id,
                links=all_links,
                doc_context=doc_context,
            )

        elif op == "union":
            other_req = _step_to_object_query(step)
            other_recs = engine._evaluate_object_set_records(
                other_req,
                doc_context=doc_context,
                entities=entities,
            )
            for rec in other_recs:
                if rec["id"] not in current_map:
                    current_map[rec["id"]] = rec

        elif op == "intersect" and current_map:
            other_req = _step_to_object_query(step)
            other_recs = engine._evaluate_object_set_records(
                other_req,
                doc_context=doc_context,
                entities=entities,
            )
            other_ids = {r["id"] for r in other_recs}
            current_map = {eid: rec for eid, rec in current_map.items() if eid in other_ids}

        elif op == "subtract" and current_map:
            other_req = _step_to_object_query(step)
            other_recs = engine._evaluate_object_set_records(
                other_req,
                doc_context=doc_context,
                entities=entities,
            )
            other_ids = {r["id"] for r in other_recs}
            current_map = {
                eid: rec for eid, rec in current_map.items() if eid not in other_ids
            }

        step_trace.append(
            {
                "step": step_idx,
                "op": op,
                "input_count": in_count,
                "output_count": len(current_map),
            }
        )

    records = list(current_map.values())
    effective_order = req.order_by or req.base.order_by
    if effective_order:
        records = _sort_records(records, effective_order)

    aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
    total = len(records)
    page = records[effective_offset : effective_offset + req.page_size]

    effective_include = req.include or req.base.include
    engine._enrich_object_records(
        page,
        effective_include,
        period=active_period,
        entities=entities,
        doc_to_domains=doc_to_domains,
    )

    raw_next = effective_offset + req.page_size
    next_offset = raw_next if raw_next < total else None
    resp: dict[str, Any] = {
        "ontology_revision": current_rev,
        "total_count": total,
        "offset": effective_offset,
        "page_size": req.page_size,
        "next_offset": next_offset,
        "next_page_token": (
            encode_page_token(current_rev, next_offset) if next_offset is not None else None
        ),
        "data": page,
        "aggregations": aggs,
        "step_trace": step_trace,
    }
    if snapshot_warning is not None:
        resp["snapshot_warning"] = snapshot_warning
    return resp


query_object_set = execute_object_set_pipeline


# ---------------------------------------------------------------------------
# 2. Kinetic What-If Guardrail Simulation Models & Executor
# ---------------------------------------------------------------------------


class SimulateLinkChange(BaseModel):
    """Proposed link addition or removal in a Kinetic What-If simulation."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    source: str | None = None
    relation_type: str = ""
    link_type: str | None = None
    slot: str | None = None
    target: str = ""
    target_type: str | None = None
    target_object_type: str | None = None
    source_type: str | None = None
    source_object_type: str | None = None
    direction: str = "outgoing"
    status: str = "active"
    condition: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)


class SimulateChangeRequest(BaseModel):
    """Unified Kinetic What-If simulation & hypothetical new-Object pre-validation payload."""

    model_config = ConfigDict(populate_by_name=True)

    entity: str | None = None
    entity_id: str | None = None
    object_type: str | None = None
    domain: str | None = None
    set_properties: dict[str, Any] = Field(default_factory=dict)
    properties: dict[str, Any] = Field(default_factory=dict)
    add_links: list[SimulateLinkChange | dict[str, Any]] = Field(default_factory=list)
    links: list[SimulateLinkChange | dict[str, Any]] = Field(default_factory=list)
    remove_links: list[SimulateLinkChange | dict[str, Any]] = Field(default_factory=list)
    include_inherited: bool = True


_ACCESS_REL_FAMILY: frozenset[str] = frozenset(
    {
        "ACCESSES",
        "CALLS",
        "USES",
        "DEPENDS_ON",
        "CONNECTS_TO",
        "QUERIES",
        "READS",
        "WRITES",
    }
)

_DEPENDENCY_REL_FAMILY: frozenset[str] = frozenset(
    {
        "DEPENDS_ON",
        "REQUIRES",
        "USES",
        "APPROVED_BY",
        "CALLS",
    }
)

_DEPENDENCY_RULE_CUES: tuple[str, ...] = (
    "依赖",
    "强依赖",
    "通过",
    "经由",
    "审批",
    "审核",
    "校验",
    "风控",
    "调用",
    "depends on",
    "depend on",
    "requires",
    "require",
    "approved by",
    "must call",
    "must use",
)

_COND_PREFIX_RE = re.compile(
    r"^\s*(?:如果|倘若|倘|若(?!干)|仅当|僅當|一旦|凡是|如有|当|當|"
    r"if|when|whenever|once)\s*",
    re.IGNORECASE,
)
_COND_SUFFIX_RE = re.compile(
    r"\s*(?:时|時|的(?:情况|情形)?(?:下)?|之后|以後|后|then)\s*[,，。；;]*\s*$",
    re.IGNORECASE,
)

_COND_BETWEEN_RE = re.compile(
    r"^(?P<lhs>.+?)\s*(?:在|介于|介於|位于|位於|\bbetween\b)\s*"
    r"(?P<lo>[^\s~至到\-]+?)\s*(?:~|至|到|-|\band\b)\s*(?P<hi>.+?)\s*(?:之间|之間)?$",
    re.IGNORECASE,
)

_COND_COMPARATORS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"^(?P<lhs>.+?)\s*(?:大于等于|大於等於|不低于|不低於|不少于|不少於|"
            r"至少(?:为|為|达到|達到)?|>=|≥|\bat\s+least\b)\s*(?P<rhs>.+)$",
            re.IGNORECASE,
        ),
        ">=",
    ),
    (
        re.compile(
            r"^(?P<lhs>.+?)\s*(?:小于等于|小於等於|不超过|不超過|不高于|不高於|"
            r"至多|最多|<=|≤|\bat\s+most\b)\s*(?P<rhs>.+)$",
            re.IGNORECASE,
        ),
        "<=",
    ),
    (
        re.compile(
            r"^(?P<lhs>.+?)\s*(?:超过|超過|高于|高於|大于|大於|突破|超出|"
            r">|\bexceeds?\b|\bgreater\s+than\b|\bmore\s+than\b|\babove\b|\bover\b)\s*(?P<rhs>.+)$",
            re.IGNORECASE,
        ),
        ">",
    ),
    (
        re.compile(
            r"^(?P<lhs>.+?)\s*(?:低于|低於|小于|小於|少于|少於|不足|跌破|"
            r"<|\bless\s+than\b|\bbelow\b|\bunder\b)\s*(?P<rhs>.+)$",
            re.IGNORECASE,
        ),
        "<",
    ),
    (
        re.compile(
            r"^(?P<lhs>.+?)\s*(?:不等于|不等於|不为|不為|不是|!=|<>|\bis\s+not\b)\s*(?P<rhs>.+)$",
            re.IGNORECASE,
        ),
        "!=",
    ),
    (
        re.compile(
            r"^(?P<lhs>.+?)\s*(?:等于|等於|设为|設為|变为|變為|切换为|切換為|进入|進入|"
            r"为|為|是|==|=|\bequals?\b|\bis\b)\s*(?P<rhs>.+)$",
            re.IGNORECASE,
        ),
        "==",
    ),
)


def _coerce_link_change(
    raw: SimulateLinkChange | dict[str, Any],
    default_source: str | None,
) -> SimulateLinkChange:
    if isinstance(raw, SimulateLinkChange):
        extra = raw.model_extra or {}
        rel = (
            (raw.relation_type or "").strip()
            or (raw.link_type or "").strip()
            or (raw.slot or "").strip()
            or str(extra.get("relation") or "").strip()
        )
        src = (
            (raw.source or "").strip()
            or str(extra.get("source_entity_id") or "").strip()
            or (default_source or "").strip()
        )
        tgt = (
            (raw.target or "").strip()
            or str(extra.get("target_entity_id") or "").strip()
        )
        return raw.model_copy(
            update={
                "source": src or None,
                "relation_type": _normalize_relation_api(rel) if rel else "",
                "target": tgt,
                "direction": (raw.direction or "outgoing").strip().lower(),
                "status": (raw.status or "active").strip().lower(),
            }
        )
    if isinstance(raw, dict):
        rel = str(
            raw.get("relation_type")
            or raw.get("link_type")
            or raw.get("relation")
            or raw.get("slot")
            or ""
        ).strip()
        src = (
            str(raw.get("source") or "").strip()
            or str(raw.get("source_entity_id") or "").strip()
            or (default_source or "").strip()
        )
        tgt = (
            str(raw.get("target") or "").strip()
            or str(raw.get("target_entity_id") or "").strip()
        )
        return SimulateLinkChange(
            source=src or None,
            relation_type=_normalize_relation_api(rel) if rel else "",
            link_type=str(raw.get("link_type") or "").strip() or None,
            slot=str(raw.get("slot") or "").strip() or None,
            target=tgt,
            target_type=str(raw.get("target_type") or "").strip() or None,
            target_object_type=str(raw.get("target_object_type") or "").strip() or None,
            source_type=str(raw.get("source_type") or "").strip() or None,
            source_object_type=str(raw.get("source_object_type") or "").strip() or None,
            direction=str(raw.get("direction") or "outgoing").strip().lower(),
            status=str(raw.get("status") or "active").strip().lower(),
            condition=str(raw.get("condition") or ""),
            properties=dict(raw.get("properties") or {}),
        )
    raise TypeError(f"Expected SimulateLinkChange or dict, got {type(raw)!r}")


def _resolve_snapshot_entity(
    ref: str | None,
    entities: list[EntityInstance],
) -> EntityInstance | None:
    cleaned = (ref or "").strip()
    if not cleaned:
        return None
    for ent in entities:
        if ent.id == cleaned:
            return ent
    target_canon = canonicalize_entity_key(cleaned)
    target_stems = entity_stem_keys(cleaned)
    for ent in entities:
        if target_canon and canonicalize_entity_key(ent.name) == target_canon:
            return ent
        if target_stems and (entity_stem_keys(ent.name, ent.aliases) & target_stems):
            return ent
    low = fold_cjk_variants(cleaned).lower()
    for ent in entities:
        if fold_cjk_variants(ent.name).lower() == low:
            return ent
        if any(fold_cjk_variants(a).lower() == low for a in ent.aliases):
            return ent
    return None


def _entity_identity_keys(ref: str, resolved: EntityInstance | None) -> set[str]:
    keys: set[str] = set()
    if ref:
        c = canonicalize_entity_key(ref)
        if c:
            keys.add(c)
        keys.update(entity_stem_keys(ref))
    if resolved is not None:
        keys.add(resolved.id.lower())
        c_name = canonicalize_entity_key(resolved.name)
        if c_name:
            keys.add(c_name)
        keys.update(entity_stem_keys(resolved.name, resolved.aliases))
    return {k for k in keys if k}


def _keys_mentioned_in_text(keys: set[str], folded_text: str) -> bool:
    return any(len(k) >= 2 and not k.startswith("sim:") and k in folded_text for k in keys)


def _apply_simulated_properties(
    target_ent: EntityInstance,
    updates: dict[str, Any],
) -> None:
    """Apply `set_properties` onto `target_ent.properties`, replacing aliased keys in place."""
    props = dict(target_ent.properties)
    for new_k, new_v in updates.items():
        new_norm = normalize_entity_name(str(new_k))
        new_folded = fold_cjk_variants(new_norm)
        new_metric = _resolve_canonical_metric_any(str(new_k))
        new_snake = _to_snake_case(str(new_k), prefix="prop").lower()
        new_is_req = _is_requirement_label(new_folded)

        replaced_key: str | None = None
        for existing_k in list(props.keys()):
            ex_norm = normalize_entity_name(str(existing_k))
            ex_folded = fold_cjk_variants(ex_norm)
            if ex_norm == new_norm or ex_folded == new_folded:
                replaced_key = existing_k
                break
            same_req = _is_requirement_label(ex_folded) == new_is_req
            if same_req and (
                _to_snake_case(str(existing_k), prefix="prop").lower() == new_snake
                or (new_metric and _resolve_canonical_metric_any(str(existing_k)) == new_metric)
            ):
                replaced_key = existing_k
                break

        if replaced_key is not None and replaced_key != new_k:
            # Remove stale aliased key so previous property value cannot shadow simulated value.
            props.pop(replaced_key, None)
        props[str(new_k)] = new_v

    target_ent.properties = props


def _match_condition_metric_in_properties(
    raw_lhs: str,
    set_properties: dict[str, Any],
    target_ent: EntityInstance | None,
) -> tuple[bool, str, Any]:
    """Match a condition's left-hand metric expression against simulated `set_properties`."""
    lhs_clean = fold_cjk_variants(raw_lhs).strip(" \t`'\"“”‘’「」【】()（）")
    if not lhs_clean or not set_properties:
        return False, "", None

    # Strip optional "<Entity>的<Metric>" or "<Entity>.<Metric>" prefix
    candidates_lhs = [lhs_clean]
    if "的" in lhs_clean:
        after_de = lhs_clean.rsplit("的", 1)[-1].strip()
        if after_de:
            candidates_lhs.insert(0, after_de)
    if "." in lhs_clean:
        after_dot = lhs_clean.rsplit(".", 1)[-1].strip()
        if after_dot:
            candidates_lhs.insert(0, after_dot)
    if target_ent is not None:
        ent_folded = fold_cjk_variants(target_ent.name).strip()
        for cand in list(candidates_lhs):
            if ent_folded and cand.lower().startswith(ent_folded.lower()):
                trimmed = cand[len(ent_folded) :].lstrip(" 的._-")
                if trimmed:
                    candidates_lhs.insert(0, trimmed)

    for cand_lhs in candidates_lhs:
        lhs_norm = normalize_entity_name(cand_lhs)
        lhs_folded = fold_cjk_variants(lhs_norm)
        lhs_metric = _resolve_canonical_metric_any(cand_lhs)
        lhs_snake = _to_snake_case(cand_lhs, prefix="prop").lower()
        lhs_is_req = _is_requirement_label(lhs_folded)

        # Pass 1: exact / CJK-folded match
        for p_k, p_v in set_properties.items():
            pk_folded = fold_cjk_variants(normalize_entity_name(str(p_k)))
            if pk_folded == lhs_folded:
                return True, str(p_k), p_v

        # Pass 2: canonical metric / LinkML slot match
        for p_k, p_v in set_properties.items():
            pk_str = str(p_k)
            pk_folded = fold_cjk_variants(normalize_entity_name(pk_str))
            if _is_requirement_label(pk_folded) != lhs_is_req:
                continue
            if _to_snake_case(pk_str, prefix="prop").lower() == lhs_snake:
                return True, pk_str, p_v
            if lhs_metric and _resolve_canonical_metric_any(pk_str) == lhs_metric:
                return True, pk_str, p_v

        # Pass 3: high-overlap substring match (e.g. "当前支付延迟" vs "支付延迟")
        for p_k, p_v in set_properties.items():
            pk_folded = fold_cjk_variants(normalize_entity_name(str(p_k)))
            if (
                len(pk_folded) >= 2
                and len(lhs_folded) >= 2
                and (pk_folded in lhs_folded or lhs_folded in pk_folded)
            ):
                shorter = min(len(pk_folded), len(lhs_folded))
                longer = max(len(pk_folded), len(lhs_folded))
                if shorter / longer >= 0.45:
                    return True, str(p_k), p_v

    return False, "", None


def _evaluate_conditional_rules(
    rules: list[OntologyRule],
    *,
    target_ent: EntityInstance | None,
    set_properties: dict[str, Any],
    all_entities: list[EntityInstance],
    type_ancestors: dict[str, set[str]] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate `if_then` / conditional `OntologyRule` conditions against `set_properties`."""
    if not set_properties:
        return []

    target_keys = (
        _entity_identity_keys(target_ent.name, target_ent) if target_ent is not None else set()
    )
    if target_ent is not None and target_ent.entity_type:
        target_keys |= _entity_identity_keys(target_ent.entity_type, None)
        if type_ancestors:
            for anc in type_ancestors.get(target_ent.entity_type, ()):
                if anc:
                    target_keys |= _entity_identity_keys(anc, None)
    target_docs = set(target_ent.source_doc_ids) if target_ent is not None else set()
    other_entity_canons = {
        canonicalize_entity_key(e.name)
        for e in all_entities
        if target_ent is None or e.id != target_ent.id
    } - target_keys

    triggered: list[dict[str, Any]] = []
    for rule in rules:
        if (rule.status or "").lower() == "deprecated":
            continue
        raw_cond = (rule.condition or "").strip()
        if not raw_cond:
            continue

        # Check entity scoping: allow if subject_entities is empty, matches target_ent,
        # shares document provenance without naming an exclusively different entity
        if target_ent is not None and rule.subject_entities:
            subj_canons = {canonicalize_entity_key(s) for s in rule.subject_entities if s}
            matches_target = bool(subj_canons & target_keys) or any(
                any(tk in sc or sc in tk for tk in target_keys if len(tk) >= 2)
                for sc in subj_canons
                if len(sc) >= 2
            )
            if not matches_target:
                names_other_entity = bool(subj_canons & other_entity_canons)
                same_doc = bool(rule.document_id and rule.document_id in target_docs)
                if names_other_entity and not same_doc:
                    continue

        cleaned_cond = _COND_PREFIX_RE.sub("", raw_cond)
        cleaned_cond = _COND_SUFFIX_RE.sub("", cleaned_cond).strip()
        if not cleaned_cond:
            continue

        # 1. Range condition (`between`)
        m_between = _COND_BETWEEN_RE.match(cleaned_cond)
        if m_between:
            lhs = m_between.group("lhs")
            lo_raw, hi_raw = m_between.group("lo").strip(), m_between.group("hi").strip()
            found, matched_key, actual_val = _match_condition_metric_in_properties(
                lhs, set_properties, target_ent
            )
            if found:
                p_lo = _to_comparable_pair(actual_val, lo_raw)
                p_hi = _to_comparable_pair(actual_val, hi_raw)
                if p_lo is not None and p_hi is not None:
                    lo_v, hi_v = min(p_lo[1], p_hi[1]), max(p_lo[1], p_hi[1])
                    if lo_v <= p_lo[0] <= hi_v:
                        triggered.append(
                            {
                                "rule_id": rule.id,
                                "name": rule.name,
                                "rule_type": rule.rule_type,
                                "modality": rule.modality,
                                "condition": rule.condition,
                                "action": rule.action,
                                "matched_property": matched_key,
                                "simulated_value": actual_val,
                                "operator": "between",
                                "threshold": f"{lo_raw} ~ {hi_raw}",
                                "evidence_excerpt": rule.evidence_excerpt,
                            }
                        )
            continue

        # 2. Binary comparator condition (`>`, `>=`, `<`, `<=`, `==`, `!=`)
        for pattern, op in _COND_COMPARATORS:
            m_cmp = pattern.match(cleaned_cond)
            if not m_cmp:
                continue
            lhs = m_cmp.group("lhs").strip()
            rhs = m_cmp.group("rhs").strip().strip("'\"“”‘’「」")
            found, matched_key, actual_val = _match_condition_metric_in_properties(
                lhs, set_properties, target_ent
            )
            if not found:
                break

            fired = False
            pair = _to_comparable_pair(actual_val, rhs)
            if pair is not None:
                a_num, b_num = pair
                if op == ">":
                    fired = a_num > b_num
                elif op == ">=":
                    fired = a_num >= b_num
                elif op == "<":
                    fired = a_num < b_num
                elif op == "<=":
                    fired = a_num <= b_num
                elif op == "==":
                    fired = abs(a_num - b_num) < 1e-9
                elif op == "!=":
                    fired = abs(a_num - b_num) >= 1e-9
            elif op in {"==", "!="}:
                eq_str = (
                    fold_cjk_variants(str(actual_val)).strip().lower()
                    == fold_cjk_variants(rhs).strip().lower()
                )
                fired = eq_str if op == "==" else not eq_str

            if fired:
                triggered.append(
                    {
                        "rule_id": rule.id,
                        "name": rule.name,
                        "rule_type": rule.rule_type,
                        "modality": rule.modality,
                        "condition": rule.condition,
                        "action": rule.action,
                        "matched_property": matched_key,
                        "simulated_value": actual_val,
                        "operator": op,
                        "threshold": rhs,
                        "evidence_excerpt": rule.evidence_excerpt,
                    }
                )
            break

    return triggered


def _constraint_matches_entity(
    chk_target: str,
    chk_matched: str,
    target_ent: EntityInstance | None,
    *,
    type_ancestors: dict[str, set[str]] | None = None,
) -> bool:
    if target_ent is None:
        return True
    t_keys = _entity_identity_keys(target_ent.name, target_ent)
    type_keys: set[str] = set()
    if target_ent.entity_type:
        type_keys |= _entity_identity_keys(target_ent.entity_type, None)
        if type_ancestors:
            for anc in type_ancestors.get(target_ent.entity_type, ()):
                if anc:
                    type_keys |= _entity_identity_keys(anc, None)
    for label in (chk_matched, chk_target):
        if not label:
            continue
        c_keys = _entity_identity_keys(label, None)
        if (t_keys & c_keys) or (type_keys & c_keys):
            return True
        f_lbl = canonicalize_entity_key(label)
        f_tgt = canonicalize_entity_key(target_ent.name)
        if f_lbl and f_tgt and (f_lbl in f_tgt or f_tgt in f_lbl):
            return True
    return not chk_target and not chk_matched


_META_PROPERTY_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "type",
        "name",
        "aliases",
        "summary",
        "source_document_id",
        "entity_type",
        "object_type",
    }
)


def _build_simulation_recommendations(
    *,
    mode: str,
    object_type: str,
    violations: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    triggered_rules: list[dict[str, Any]],
    missing_required_properties: list[str],
    missing_required_links: list[str],
    suggested_types: list[str] | None = None,
) -> list[str]:
    recs: list[str] = []
    if suggested_types and any(v.get("code") == "unknown_object_type" for v in violations):
        recs.append(
            "Use a registered ObjectType from the Ontology schema: "
            f"{', '.join(suggested_types[:8])}."
        )
    if missing_required_properties:
        recs.append(
            f"Provide required property value(s) on '{object_type}': "
            f"{', '.join(missing_required_properties[:8])}."
        )
    if missing_required_links:
        recs.append(
            f"Provide required link(s) on '{object_type}': "
            f"{', '.join(missing_required_links[:8])}."
        )
    for w in warnings:
        if w.get("code") == "interface_instantiation":
            impls = w.get("implementing_object_types") or []
            if impls:
                recs.append(
                    f"Instantiate a concrete implementing ObjectType instead of Interface "
                    f"'{object_type}': {', '.join(impls[:8])}."
                )
    vt_bad = [v for v in violations if v.get("code") == "invalid_value_type"]
    if vt_bad:
        props_s = ", ".join(str(v.get("property") or "") for v in vt_bad[:5])
        recs.append(f"Align property value(s) ({props_s}) with their declared ValueType options.")
    bound_bad = [
        v
        for v in violations
        if v.get("code") in {"below_minimum", "above_maximum", "constraint_breach"}
    ]
    if bound_bad:
        recs.append(
            f"Adjust {len(bound_bad)} out-of-range / breached property value(s) to stay within "
            "Ontology constraint thresholds."
        )
    link_bad = [
        v
        for v in violations
        if v.get("code")
        in {
            "prohibited_link_violation",
            "broken_required_link",
            "invalid_link_source_type",
            "invalid_link_target_type",
            "cardinality_violation",
            "prohibited_link_status",
        }
    ]
    if link_bad:
        recs.append(
            f"Resolve {len(link_bad)} link guardrail or LinkType schema violation(s) "
            "before applying."
        )
    if triggered_rules:
        actions = [str(r.get("action") or r.get("name") or "") for r in triggered_rules[:3]]
        recs.append(
            f"Review {len(triggered_rules)} triggered Ontology rule action(s): "
            + "; ".join(a for a in actions if a)
            + "."
        )
    if not recs and not violations and not warnings:
        if mode == "new_object":
            recs.append(
                f"Candidate '{object_type}' satisfies all Ontology schema, Interface, ValueType, "
                "LinkType, Constraint, and Rule guardrails."
            )
        else:
            recs.append("Proposed mutation satisfies all Ontology guardrails and is safe to apply.")
    return recs


def execute_simulate_change(
    engine: OntologyQueryService,
    req: SimulateChangeRequest | dict[str, Any],
) -> dict[str, Any]:
    """Run unified in-memory Kinetic What-If simulation & new-Object pre-validation."""
    if isinstance(req, dict):
        req = SimulateChangeRequest.model_validate(req)

    current_rev = engine.graph_store.get_ontology_revision()
    doc_to_domains, _, _ = engine._build_domain_maps()
    reasoner = getattr(engine, "reasoner", None)
    type_ancestors: dict[str, set[str]] = (
        reasoner.get_type_ancestors_map() if reasoner is not None else {}
    )

    # Merge alias fields cleanly
    effective_set_properties: dict[str, Any] = {
        **dict(req.properties or {}),
        **dict(req.set_properties or {}),
    }
    effective_add_links: list[SimulateLinkChange | dict[str, Any]] = [
        *list(req.add_links or []),
        *list(req.links or []),
    ]
    entity_ref = (req.entity or req.entity_id or "").strip() or None

    # Deep-clone ontology state strictly in memory
    baseline_entities: list[EntityInstance] = [
        e.model_copy(deep=True) for e in engine.graph_store.list_entities()
    ]
    simulated_entities: list[EntityInstance] = [
        e.model_copy(deep=True) for e in baseline_entities
    ]
    baseline_links: list[RelationLink] = [
        lk.model_copy(deep=True) for lk in engine.graph_store.list_links()
    ]
    simulated_links: list[RelationLink] = [lk.model_copy(deep=True) for lk in baseline_links]
    all_rules: list[OntologyRule] = [
        r.model_copy(deep=True) for r in engine.graph_store.list_rules()
    ]
    all_constraints: list[OntologyConstraint] = [
        c.model_copy(deep=True) for c in engine.graph_store.list_constraints()
    ]

    # Determine mode: existing_object vs new_object
    base_target = _resolve_snapshot_entity(entity_ref, baseline_entities) if entity_ref else None
    sim_target = _resolve_snapshot_entity(entity_ref, simulated_entities) if entity_ref else None
    mode = "existing_object" if base_target is not None else "new_object"
    is_hypothetical = mode == "new_object"
    baseline_target_props: dict[str, Any] = (
        dict(base_target.properties) if base_target is not None else {}
    )

    explicit_object_type = (req.object_type or "").strip()
    target_type_query = (
        base_target.entity_type
        if base_target is not None
        else (explicit_object_type or ("Concept" if entity_ref else ""))
    )

    val_ctx: dict[str, Any] | None = None
    if reasoner is not None and target_type_query and hasattr(reasoner, "get_validation_context"):
        val_ctx = reasoner.get_validation_context(
            target_type_query,
            domain=req.domain,
            include_inherited=req.include_inherited,
        )

    # Reject explicitly unknown object_type in new_object schema pre-validation mode
    if (
        mode == "new_object"
        and entity_ref is None
        and explicit_object_type
        and val_ctx is not None
        and not val_ctx["found"]
    ):
        unknown_viol = {
            "code": "unknown_object_type",
            "severity": "hard",
            "property": None,
            "message": (
                f"ObjectType '{explicit_object_type}' is not registered in the Ontology schema."
            ),
        }
        suggested = list(val_ctx.get("suggested_types") or [])
        recs = _build_simulation_recommendations(
            mode="new_object",
            object_type=explicit_object_type,
            violations=[unknown_viol],
            warnings=[],
            triggered_rules=[],
            missing_required_properties=[],
            missing_required_links=[],
            suggested_types=suggested,
        )
        obj_info = {
            "id": None,
            "name": str(
                effective_set_properties.get("name") or f"Candidate {explicit_object_type}"
            ),
            "object_type": explicit_object_type,
            "implements": [],
            "parent_type": None,
            "hypothetical": True,
            "baseline_properties": {},
            "simulated_properties": dict(effective_set_properties),
        }
        return {
            "ontology_revision": current_rev,
            "mode": "new_object",
            "verdict": "block",
            "valid": False,
            "passed": False,
            "allowed": False,
            "summary": f"BLOCKED new_object '{explicit_object_type}': unknown ObjectType.",
            "object": obj_info,
            "entity": obj_info,
            "violations": [unknown_viol],
            "warnings": [],
            "triggered_rules": [],
            "checked_properties": [],
            "checked_constraints": [],
            "checked_rules": [],
            "checked_links": [],
            "recommendations": recs,
            "suggested_types": suggested,
            "missing_required_properties": [],
            "applicable_link_types": [],
            "baseline_compliance": {"score": 100.0, "grade": "N/A", "counts": {}},
            "simulated_compliance": {"score": 100.0, "grade": "N/A", "counts": {}},
            "newly_breached_constraints": [],
            "all_breached_constraints": [],
            "soft_warnings": [],
            "degraded_margins": [],
            "prohibited_link_violations": [],
            "broken_required_links": [],
            "link_violations": [],
            "reasons": [f"[UNKNOWN_OBJECT_TYPE] {unknown_viol['message']}"],
        }

    resolved_type_name = (
        str(val_ctx["name"])
        if val_ctx is not None and val_ctx.get("found")
        else (target_type_query or "Concept")
    )
    resolved_implements: list[str] = (
        list(val_ctx.get("effective_interfaces") or [])
        if val_ctx is not None and val_ctx.get("found")
        else []
    )
    resolved_parent_type: str | None = (
        val_ctx.get("parent_type") if val_ctx is not None and val_ctx.get("found") else None
    )

    if sim_target is None and (entity_ref or target_type_query):
        candidate_name = (
            entity_ref
            or str(effective_set_properties.get("name") or f"Candidate {resolved_type_name}")
        )
        sim_target = EntityInstance(
            id=f"sim:{uuid.uuid4()}",
            name=candidate_name,
            entity_type=resolved_type_name,
            canonical_key=canonicalize_entity_key(candidate_name),
            properties={},
        )
        simulated_entities.append(sim_target)

    if sim_target is not None and effective_set_properties:
        _apply_simulated_properties(sim_target, effective_set_properties)

    # Optionally scope constraints & rules by domain (keeping target-matched ones)
    effective_ancestors = type_ancestors if req.include_inherited else {}
    if req.domain and req.domain.strip():
        want_dom = req.domain.strip().lower()
        constraints = [
            c
            for c in all_constraints
            if want_dom in [d.lower() for d in doc_to_domains.get(c.document_id, ["general"])]
            or _constraint_matches_entity(
                c.target_entity, "", sim_target, type_ancestors=effective_ancestors
            )
        ]
        rules = [
            r
            for r in all_rules
            if want_dom in [d.lower() for d in doc_to_domains.get(r.document_id, ["general"])]
            or (
                sim_target is not None
                and any(
                    _constraint_matches_entity(
                        s, "", sim_target, type_ancestors=effective_ancestors
                    )
                    for s in r.subject_entities
                )
            )
        ]
    else:
        constraints = all_constraints
        rules = all_rules

    ent_by_id_base = {e.id: e for e in baseline_entities}
    ent_by_id_sim = {e.id: e for e in simulated_entities}

    # --- Interface instantiation warning (if attempting to instantiate an Interface directly) ---
    interface_warnings: list[dict[str, Any]] = []
    if mode == "new_object" and val_ctx is not None and val_ctx.get("kind") == "interface":
        impl_types = list(val_ctx.get("implementing_object_types") or [])
        interface_warnings.append(
            {
                "code": "interface_instantiation",
                "severity": "warning",
                "property": None,
                "implementing_object_types": impl_types,
                "message": (
                    f"'{resolved_type_name}' is an Ontology Interface (abstract contract); "
                    "instantiate a concrete implementing ObjectType."
                ),
            }
        )

    # --- Step 1: Unified Schema Property & ValueType Validation (via ConstraintEvaluator) ---
    schema_prop_violations: list[dict[str, Any]] = []
    schema_prop_warnings: list[dict[str, Any]] = []
    missing_required_properties: list[str] = []
    checked_properties: list[dict[str, Any]] = []
    checked_violation_keys: set[tuple[str, str]] = set()

    has_declared_schema_specs = bool(
        val_ctx is not None
        and val_ctx.get("found")
        and val_ctx.get("property_specs")
        and not val_ctx.get("is_default_seed")
    )
    if has_declared_schema_specs and val_ctx is not None and sim_target is not None:
        props_to_validate = (
            dict(sim_target.properties)
            if mode == "new_object"
            else dict(effective_set_properties)
        )
        ignored_prop_keys = _META_PROPERTY_KEYS | set(val_ctx.get("relation_slot_names") or ())
        prop_val_res = engine.evaluator.validate_object_properties(
            object_type=resolved_type_name,
            properties=props_to_validate,
            property_specs=list(val_ctx["property_specs"]),
            value_types=dict(val_ctx.get("value_types") or {}),
            ignored_keys=ignored_prop_keys,
            check_required=(mode == "new_object"),
            allow_undeclared=(
                mode == "existing_object" and not val_ctx.get("strict_schema", False)
            ),
            include_inherited=req.include_inherited,
        )
        schema_prop_violations = prop_val_res["violations"]
        schema_prop_warnings = prop_val_res["warnings"]
        missing_required_properties = prop_val_res["missing_required_properties"]
        checked_properties = prop_val_res["checked_properties"]
        checked_violation_keys = prop_val_res["checked_violation_keys"]

    # --- Step 2: Stateful Link Guardrails + Schema LinkType Validation ---
    prohibited_link_violations: list[dict[str, Any]] = []
    seen_prohibited: set[tuple[str, str, str]] = set()
    normalized_schema_links: list[dict[str, Any]] = []
    stateful_checked_links: list[dict[str, Any]] = []

    for idx, raw_add in enumerate(effective_add_links):
        add_spec = _coerce_link_change(
            raw_add, sim_target.name if sim_target is not None else entity_ref
        )
        has_peer_type = bool(
            add_spec.target_type
            or add_spec.target_object_type
            or (
                add_spec.direction == "incoming"
                and (add_spec.source_type or add_spec.source_object_type)
            )
        )
        if not add_spec.source and not has_peer_type:
            raise ValueError(
                f"add_links[{idx}] requires a source entity "
                "(provide 'source' on the link or top-level 'entity')."
            )
        if not add_spec.target and not has_peer_type:
            raise ValueError(
                f"add_links[{idx}] requires a non-empty 'target' entity or 'target_type'."
            )

        rel_upper = add_spec.relation_type or "RELATED_TO"
        src_ent = (
            _resolve_snapshot_entity(add_spec.source, simulated_entities)
            if add_spec.source
            else None
        )
        tgt_ent = (
            _resolve_snapshot_entity(add_spec.target, simulated_entities)
            if add_spec.target
            else None
        )

        # Prepare schema-level link dict (enriching peer_type from resolved entity if available)
        inferred_target_type = (
            add_spec.target_type
            or add_spec.target_object_type
            or (tgt_ent.entity_type if tgt_ent is not None else "")
        )
        inferred_source_type = (
            add_spec.source_type
            or add_spec.source_object_type
            or (src_ent.entity_type if src_ent is not None else "")
        )
        normalized_schema_links.append(
            {
                "relation_type": add_spec.relation_type,
                "link_type": add_spec.link_type,
                "slot": add_spec.slot,
                "target": add_spec.target,
                "target_type": inferred_target_type,
                "source_type": inferred_source_type,
                "direction": add_spec.direction,
                "status": add_spec.status,
            }
        )

        # Run stateful link guardrails whenever concrete source + target refs are provided
        if not (add_spec.source and add_spec.target):
            continue

        src_display = src_ent.name if src_ent else add_spec.source
        tgt_display = tgt_ent.name if tgt_ent else add_spec.target
        src_keys = _entity_identity_keys(add_spec.source, src_ent)
        tgt_keys = _entity_identity_keys(add_spec.target, tgt_ent)
        dedup_sig = (
            canonicalize_entity_key(src_display),
            rel_upper,
            canonicalize_entity_key(tgt_display),
        )

        matched_violation = False
        # 2a. Match against existing `prohibited` RelationLinks
        for lk in baseline_links:
            if (lk.status or "").lower() != "prohibited":
                continue
            lk_src = ent_by_id_base.get(lk.source_entity_id)
            lk_tgt = ent_by_id_base.get(lk.target_entity_id)
            lk_src_keys = _entity_identity_keys(
                lk_src.name if lk_src else lk.source_entity_id, lk_src
            )
            lk_tgt_keys = _entity_identity_keys(
                lk_tgt.name if lk_tgt else lk.target_entity_id, lk_tgt
            )
            if not (src_keys & lk_src_keys) or not (tgt_keys & lk_tgt_keys):
                continue

            lk_rel = lk.relation_type.upper()
            rel_compatible = (
                rel_upper == lk_rel
                or rel_upper == "*"
                or (rel_upper in _ACCESS_REL_FAMILY and lk_rel in _ACCESS_REL_FAMILY)
            )
            if rel_compatible and dedup_sig not in seen_prohibited:
                seen_prohibited.add(dedup_sig)
                matched_violation = True
                prohibited_link_violations.append(
                    {
                        "code": "prohibited_link_violation",
                        "type": "prohibited_link_violation",
                        "severity": "hard",
                        "source": src_display,
                        "relation_type": rel_upper,
                        "target": tgt_display,
                        "matched_guardrail_type": "prohibited_link",
                        "matched_guardrail_id": lk.id,
                        "matched_relation_type": lk.relation_type,
                        "evidence_excerpt": lk.evidence_excerpt,
                        "message": (
                            f"Prohibited link violation: {src_display} -[{rel_upper}]-> "
                            f"{tgt_display} violates prohibited {lk.relation_type} policy."
                        ),
                    }
                )
                break

        # 2b. Match against `prohibition`/`forbidden` OntologyConstraints
        if not matched_violation and dedup_sig not in seen_prohibited:
            for c in constraints:
                if c.constraint_type != "prohibition" and c.operator != "forbidden":
                    continue
                folded_c = fold_cjk_variants(
                    f"{c.target_entity} {c.target_property} {c.value} "
                    f"{c.expression} {c.evidence_excerpt}"
                ).lower()
                if _keys_mentioned_in_text(src_keys, folded_c) and _keys_mentioned_in_text(
                    tgt_keys, folded_c
                ):
                    seen_prohibited.add(dedup_sig)
                    matched_violation = True
                    prohibited_link_violations.append(
                        {
                            "code": "prohibited_link_violation",
                            "type": "prohibited_link_violation",
                            "severity": "hard",
                            "source": src_display,
                            "relation_type": rel_upper,
                            "target": tgt_display,
                            "matched_guardrail_type": "forbidden_constraint",
                            "matched_guardrail_id": c.id,
                            "matched_relation_type": rel_upper,
                            "evidence_excerpt": c.evidence_excerpt or c.expression or c.value,
                            "message": (
                                f"Prohibited link violation: {src_display} -[{rel_upper}]-> "
                                f"{tgt_display} violates forbidden policy '{c.name}'."
                            ),
                        }
                    )
                    break

        # 2c. Match against `must_not` OntologyRules
        if not matched_violation and dedup_sig not in seen_prohibited:
            for r in rules:
                if (r.modality or "").lower() != "must_not":
                    continue
                folded_r = fold_cjk_variants(
                    f"{' '.join(r.subject_entities)} {r.condition} {r.action} {r.evidence_excerpt}"
                ).lower()
                if _keys_mentioned_in_text(src_keys, folded_r) and _keys_mentioned_in_text(
                    tgt_keys, folded_r
                ):
                    seen_prohibited.add(dedup_sig)
                    matched_violation = True
                    prohibited_link_violations.append(
                        {
                            "code": "prohibited_link_violation",
                            "type": "prohibited_link_violation",
                            "severity": "hard",
                            "source": src_display,
                            "relation_type": rel_upper,
                            "target": tgt_display,
                            "matched_guardrail_type": "must_not_rule",
                            "matched_guardrail_id": r.id,
                            "matched_relation_type": rel_upper,
                            "evidence_excerpt": r.evidence_excerpt or r.action,
                            "message": (
                                f"Prohibited link violation: {src_display} -[{rel_upper}]-> "
                                f"{tgt_display} violates must_not rule '{r.name}'."
                            ),
                        }
                    )
                    break

        stateful_checked_links.append(
            {
                "action": "add",
                "source": src_display,
                "relation_type": rel_upper,
                "target": tgt_display,
                "status": add_spec.status or "active",
                "result": "violation" if matched_violation else "pass",
                "issue_codes": ["prohibited_link_violation"] if matched_violation else [],
            }
        )

        # Apply non-violating simulated link to in-memory graph
        if not matched_violation:
            if tgt_ent is None:
                tgt_ent = EntityInstance(
                    id=f"sim:{uuid.uuid4()}",
                    name=add_spec.target,
                    entity_type=inferred_target_type or "Concept",
                    canonical_key=canonicalize_entity_key(add_spec.target),
                )
                simulated_entities.append(tgt_ent)
                ent_by_id_sim[tgt_ent.id] = tgt_ent
            if src_ent is None:
                src_ent = EntityInstance(
                    id=f"sim:{uuid.uuid4()}",
                    name=add_spec.source,
                    entity_type=inferred_source_type or "Concept",
                    canonical_key=canonicalize_entity_key(add_spec.source),
                )
                simulated_entities.append(src_ent)
                ent_by_id_sim[src_ent.id] = src_ent
            simulated_links.append(
                RelationLink(
                    id=f"sim-link:{uuid.uuid4()}",
                    source_entity_id=src_ent.id,
                    relation_type=rel_upper,
                    target_entity_id=tgt_ent.id,
                    status=add_spec.status or "active",
                    condition=add_spec.condition,
                    properties=add_spec.properties,
                )
            )

    # Schema-level LinkType validation (endpoint Interface/ObjectType contracts + cardinality)
    schema_link_violations: list[dict[str, Any]] = []
    schema_link_warnings: list[dict[str, Any]] = []
    missing_required_links: list[str] = []
    schema_checked_links: list[dict[str, Any]] = []
    applicable_link_types: list[dict[str, Any]] = []

    if val_ctx is not None and val_ctx.get("found") and val_ctx.get("link_types"):
        rel_prop_counts: Counter[str] = Counter()
        rel_slot_names = set(val_ctx.get("relation_slot_names") or ())
        for pk, pv in effective_set_properties.items():
            if pk in rel_slot_names and pv not in (None, "", []):
                rel_from_slot = _normalize_relation_api(pk)
                rel_prop_counts[rel_from_slot] += len(pv) if isinstance(pv, list) else 1
        should_check_links = bool(
            normalized_schema_links
            or (mode == "new_object" and not val_ctx.get("is_default_seed"))
        )
        if should_check_links:
            lk_val_res = engine.evaluator.validate_object_links(
                object_type=resolved_type_name,
                type_contracts=set(val_ctx.get("type_contracts") or {resolved_type_name}),
                proposed_links=normalized_schema_links,
                link_types=dict(val_ctx["link_types"]),
                required_relation_slots=list(val_ctx.get("required_relation_slots") or []),
                resolve_type_contracts=val_ctx.get("resolve_type_contracts"),
                relation_property_counts=dict(rel_prop_counts),
                check_required_links=(
                    mode == "new_object" and not val_ctx.get("is_default_seed")
                ),
            )
            schema_link_violations = lk_val_res["violations"]
            schema_link_warnings = lk_val_res["warnings"]
            missing_required_links = lk_val_res["missing_required_links"]
            schema_checked_links = lk_val_res["checked_links"]
            applicable_link_types = lk_val_res["applicable_link_types"]
            if missing_required_links:
                missing_required_properties = [
                    *missing_required_properties,
                    *[m for m in missing_required_links if m not in missing_required_properties],
                ]

    # --- Step 3: `remove_links` against `required` RelationLinks & `must` dependency rules ---
    broken_required_links: list[dict[str, Any]] = []
    seen_broken: set[tuple[str, str, str]] = set()

    for idx, raw_rem in enumerate(req.remove_links):
        rem_spec = _coerce_link_change(
            raw_rem, sim_target.name if sim_target is not None else entity_ref
        )
        if not rem_spec.source:
            raise ValueError(
                f"remove_links[{idx}] requires a source entity "
                "(provide 'source' on the link or top-level 'entity')."
            )
        if not rem_spec.target:
            raise ValueError(f"remove_links[{idx}] requires a non-empty 'target' entity.")
        rel_upper = (rem_spec.relation_type or "").upper()
        src_ent = _resolve_snapshot_entity(rem_spec.source, simulated_entities)
        tgt_ent = _resolve_snapshot_entity(rem_spec.target, simulated_entities)
        src_display = src_ent.name if src_ent else rem_spec.source
        tgt_display = tgt_ent.name if tgt_ent else rem_spec.target
        src_keys = _entity_identity_keys(rem_spec.source, src_ent)
        tgt_keys = _entity_identity_keys(rem_spec.target, tgt_ent)

        matched_required = False
        for lk in baseline_links:
            lk_src = ent_by_id_base.get(lk.source_entity_id)
            lk_tgt = ent_by_id_base.get(lk.target_entity_id)
            lk_src_keys = _entity_identity_keys(
                lk_src.name if lk_src else lk.source_entity_id, lk_src
            )
            lk_tgt_keys = _entity_identity_keys(
                lk_tgt.name if lk_tgt else lk.target_entity_id, lk_tgt
            )
            if not (src_keys & lk_src_keys) or not (tgt_keys & lk_tgt_keys):
                continue

            lk_rel = lk.relation_type.upper()
            rel_matches = (
                not rel_upper
                or rel_upper == "*"
                or rel_upper == lk_rel
                or (rel_upper in _DEPENDENCY_REL_FAMILY and lk_rel in _DEPENDENCY_REL_FAMILY)
            )
            if not rel_matches:
                continue

            if (lk.status or "").lower() == "required":
                dedup_sig = (
                    canonicalize_entity_key(src_display),
                    rel_upper or lk_rel,
                    canonicalize_entity_key(tgt_display),
                )
                matched_required = True
                if dedup_sig not in seen_broken:
                    seen_broken.add(dedup_sig)
                    broken_required_links.append(
                        {
                            "code": "broken_required_link",
                            "type": "broken_required_link",
                            "severity": "hard",
                            "source": src_display,
                            "relation_type": rel_upper or lk.relation_type,
                            "target": tgt_display,
                            "matched_guardrail_type": "required_link",
                            "matched_guardrail_id": lk.id,
                            "matched_relation_type": lk.relation_type,
                            "evidence_excerpt": lk.evidence_excerpt,
                            "message": (
                                f"Broken required dependency: removing {src_display} "
                                f"-[{lk.relation_type}]-> {tgt_display} violates required link."
                            ),
                        }
                    )

        if not matched_required:
            for r in rules:
                if (r.modality or "").lower() != "must" or (r.condition or "").strip():
                    continue
                folded_r = fold_cjk_variants(
                    f"{' '.join(r.subject_entities)} {r.action} {r.evidence_excerpt}"
                ).lower()
                if (
                    _keys_mentioned_in_text(src_keys, folded_r)
                    and _keys_mentioned_in_text(tgt_keys, folded_r)
                    and any(cue in folded_r for cue in _DEPENDENCY_RULE_CUES)
                ):
                    eff_rel = rel_upper or "DEPENDS_ON"
                    dedup_sig = (
                        canonicalize_entity_key(src_display),
                        eff_rel,
                        canonicalize_entity_key(tgt_display),
                    )
                    matched_required = True
                    if dedup_sig not in seen_broken:
                        seen_broken.add(dedup_sig)
                        broken_required_links.append(
                            {
                                "code": "broken_required_link",
                                "type": "broken_required_link",
                                "severity": "hard",
                                "source": src_display,
                                "relation_type": eff_rel,
                                "target": tgt_display,
                                "matched_guardrail_type": "must_rule",
                                "matched_guardrail_id": r.id,
                                "matched_relation_type": eff_rel,
                                "evidence_excerpt": r.evidence_excerpt or r.action,
                                "message": (
                                    f"Broken required dependency: removing {src_display} "
                                    f"-[{eff_rel}]-> {tgt_display} violates rule '{r.name}'."
                                ),
                            }
                        )
                    break

        stateful_checked_links.append(
            {
                "action": "remove",
                "source": src_display,
                "relation_type": rel_upper or "*",
                "target": tgt_display,
                "status": "removed",
                "result": "violation" if matched_required else "pass",
                "issue_codes": ["broken_required_link"] if matched_required else [],
            }
        )

        # Remove matching links from in-memory simulated_links snapshot
        simulated_links = [
            lk
            for lk in simulated_links
            if not (
                (
                    src_keys
                    & _entity_identity_keys(
                        ent_by_id_sim[lk.source_entity_id].name
                        if lk.source_entity_id in ent_by_id_sim
                        else lk.source_entity_id,
                        ent_by_id_sim.get(lk.source_entity_id),
                    )
                )
                and (
                    tgt_keys
                    & _entity_identity_keys(
                        ent_by_id_sim[lk.target_entity_id].name
                        if lk.target_entity_id in ent_by_id_sim
                        else lk.target_entity_id,
                        ent_by_id_sim.get(lk.target_entity_id),
                    )
                )
                and (not rel_upper or rel_upper == "*" or lk.relation_type.upper() == rel_upper)
            )
        ]

    # --- Step 4: Baseline vs Simulated Constraint Evaluation & Margin Deltas ---
    baseline_report = engine.evaluator.evaluate(
        scope="baseline",
        title="Baseline Compliance Snapshot",
        entities=baseline_entities,
        constraints=constraints,
        links=baseline_links,
        type_ancestors=effective_ancestors,
    )
    simulated_report = engine.evaluator.evaluate(
        scope="simulated",
        title="Simulated Compliance Snapshot",
        entities=simulated_entities,
        constraints=constraints,
        links=simulated_links,
        type_ancestors=effective_ancestors,
    )

    base_check_by_id = {chk.constraint_id: chk for chk in baseline_report.checks}
    all_breached_constraints: list[dict[str, Any]] = []
    newly_breached_constraints: list[dict[str, Any]] = []
    soft_warnings: list[dict[str, Any]] = []
    degraded_margins: list[dict[str, Any]] = []
    checked_constraints: list[dict[str, Any]] = []

    for sim_chk in simulated_report.checks:
        base_chk = base_check_by_id.get(sim_chk.constraint_id)
        dumped = sim_chk.model_dump(mode="json")
        dumped["baseline_status"] = base_chk.status if base_chk else "missing"
        dumped["baseline_actual_value"] = base_chk.actual_value if base_chk else ""
        dumped["baseline_margin"] = base_chk.margin if base_chk else None
        dumped["baseline_margin_display"] = base_chk.margin_display if base_chk else ""

        matches_target = _constraint_matches_entity(
            sim_chk.target_entity,
            sim_chk.matched_entity,
            sim_target,
            type_ancestors=effective_ancestors,
        )
        if matches_target or sim_target is None:
            checked_constraints.append(dumped)

        if sim_chk.status == EvaluationStatus.BREACH.value:
            all_breached_constraints.append(dumped)
            if base_chk is None or base_chk.status != EvaluationStatus.BREACH.value:
                newly_breached_constraints.append(dumped)
            if sim_chk.severity.lower() in {"soft", "warning"}:
                soft_warnings.append(dumped)
        elif sim_chk.status == EvaluationStatus.WARNING.value and (
            base_chk is None
            or base_chk.status != EvaluationStatus.WARNING.value
            or matches_target
        ):
            soft_warnings.append(dumped)

        if (
            base_chk is not None
            and base_chk.margin is not None
            and sim_chk.margin is not None
            and sim_chk.margin < base_chk.margin - 1e-9
        ):
            degraded_margins.append(
                {
                    "constraint_id": sim_chk.constraint_id,
                    "constraint_name": sim_chk.constraint_name,
                    "severity": sim_chk.severity,
                    "entity": sim_chk.matched_entity or sim_chk.target_entity,
                    "property": sim_chk.matched_property or sim_chk.target_property,
                    "operator": sim_chk.operator,
                    "expected_value": sim_chk.expected_value,
                    "baseline_value": base_chk.actual_value,
                    "simulated_value": sim_chk.actual_value,
                    "baseline_margin": base_chk.margin,
                    "simulated_margin": sim_chk.margin,
                    "margin_delta": round(sim_chk.margin - base_chk.margin, 4),
                    "baseline_status": base_chk.status,
                    "simulated_status": sim_chk.status,
                }
            )

    # --- Step 5: Conditional OntologyRules & Schema Invariants ---
    triggered_rules = _evaluate_conditional_rules(
        rules,
        target_ent=sim_target,
        set_properties=effective_set_properties,
        all_entities=simulated_entities,
        type_ancestors=effective_ancestors,
    )
    rule_violations: list[dict[str, Any]] = []
    for tr in triggered_rules:
        if str(tr.get("modality", "")).lower() == "must_not":
            rule_violations.append(
                {
                    "code": "prohibited_rule_triggered",
                    "severity": "hard",
                    "rule_id": tr["rule_id"],
                    "property": tr.get("matched_property"),
                    "message": (
                        f"Prohibited rule '{tr['name']}' triggered: "
                        f"IF {tr['condition']} -> {tr['action']}"
                    ),
                }
            )

    if val_ctx is not None and val_ctx.get("schema_rules"):
        contracts = set(val_ctx.get("type_contracts") or {resolved_type_name})
        closure_norms = {normalize_entity_name(n) for n in contracts}
        sr_viols, sr_triggered = engine.evaluator.evaluate_schema_rules(
            schema_rules=list(val_ctx["schema_rules"]),
            properties=effective_set_properties,
            type_closure_norms=closure_norms,
            domain=req.domain,
            already_triggered_names={str(tr.get("name") or "") for tr in triggered_rules},
        )
        rule_violations.extend(sr_viols)
        triggered_rules.extend(sr_triggered)

    triggered_rule_ids = {str(tr.get("rule_id") or "") for tr in triggered_rules}
    checked_rules: list[dict[str, Any]] = []
    for r in rules:
        if (
            sim_target is not None
            and r.subject_entities
            and not any(
                _constraint_matches_entity(s, "", sim_target, type_ancestors=effective_ancestors)
                for s in r.subject_entities
            )
        ):
            continue
        checked_rules.append(
            {
                "id": r.id,
                "name": r.name,
                "rule_type": r.rule_type,
                "modality": r.modality,
                "status": r.status,
                "condition": r.condition,
                "action": r.action,
                "subject_entities": list(r.subject_entities),
                "triggered": r.id in triggered_rule_ids,
            }
        )

    # --- Step 6: Unified Violations, Warnings, Verdict, Summary & Recommendations ---
    relevant_hard_breaches = [
        c
        for c in all_breached_constraints
        if str(c.get("severity", "hard")).lower() == "hard"
        and (
            c in newly_breached_constraints
            or _constraint_matches_entity(
                str(c.get("target_entity", "")),
                str(c.get("matched_entity", "")),
                sim_target,
                type_ancestors=effective_ancestors,
            )
        )
    ]

    constraint_violations: list[dict[str, Any]] = []
    for hb in relevant_hard_breaches:
        prop_norm = normalize_property_key(str(hb.get("target_property") or ""))
        op_key = str(hb.get("operator") or hb.get("constraint_type") or "")
        if (prop_norm, op_key) in checked_violation_keys:
            continue
        checked_violation_keys.add((prop_norm, op_key))
        constraint_violations.append(
            {
                "code": "constraint_breach",
                "severity": str(hb.get("severity") or "hard"),
                "constraint_id": hb.get("constraint_id"),
                "constraint_name": hb.get("constraint_name"),
                "property": hb.get("matched_property") or hb.get("target_property"),
                "actual": hb.get("actual_value"),
                "expected": f"{hb.get('operator', '')} {hb.get('expected_value', '')}".strip(),
                "margin": hb.get("margin_display") or "",
                "message": hb.get("explanation") or "",
            }
        )

    unified_violations: list[dict[str, Any]] = [
        *schema_prop_violations,
        *schema_link_violations,
        *prohibited_link_violations,
        *broken_required_links,
        *constraint_violations,
        *rule_violations,
    ]
    unified_warnings: list[dict[str, Any]] = [
        *interface_warnings,
        *schema_prop_warnings,
        *schema_link_warnings,
        *[
            {
                "code": "constraint_low_headroom",
                "severity": str(sw.get("severity") or "warning"),
                "constraint_id": sw.get("constraint_id"),
                "constraint_name": sw.get("constraint_name"),
                "property": sw.get("matched_property") or sw.get("target_property"),
                "actual": sw.get("actual_value"),
                "margin": sw.get("margin_display") or "",
                "message": sw.get("explanation") or "",
            }
            for sw in soft_warnings
        ],
    ]
    checked_links = [*schema_checked_links, *stateful_checked_links]

    reasons: list[str] = []
    for sv in schema_prop_violations:
        reasons.append(f"[{str(sv.get('code', 'SCHEMA')).upper()}] {sv.get('message', '')}")
    for slv in schema_link_violations:
        reasons.append(f"[{str(slv.get('code', 'LINK_SCHEMA')).upper()}] {slv.get('message', '')}")
    for hb in relevant_hard_breaches:
        reasons.append(
            f"[HARD_CONSTRAINT_BREACH] {hb.get('matched_entity') or hb.get('target_entity')}."
            f"{hb.get('matched_property') or hb.get('target_property')}="
            f"{hb.get('actual_value')} violates {hb.get('operator')} {hb.get('expected_value')}"
        )
    for pv in prohibited_link_violations:
        reasons.append(f"[PROHIBITED_LINK] {pv['message']}")
    for br in broken_required_links:
        reasons.append(f"[BROKEN_REQUIRED_LINK] {br['message']}")
    for rv in rule_violations:
        reasons.append(f"[{str(rv.get('code', 'RULE')).upper()}] {rv.get('message', '')}")
    for tr in triggered_rules:
        reasons.append(
            f"[TRIGGERED_RULE] IF {tr['condition']} -> {tr['action']} "
            f"({tr['matched_property']}={tr['simulated_value']})"
        )
    for sw in soft_warnings:
        reasons.append(
            f"[SOFT_WARNING] {sw.get('matched_entity') or sw.get('target_entity')}."
            f"{sw.get('matched_property') or sw.get('target_property')}="
            f"{sw.get('actual_value')} ({sw.get('margin_display')})"
        )
    for w in [*interface_warnings, *schema_prop_warnings, *schema_link_warnings]:
        reasons.append(f"[{str(w.get('code', 'WARNING')).upper()}] {w.get('message', '')}")

    if unified_violations:
        verdict = "block"
    elif unified_warnings or triggered_rules:
        verdict = "warn"
    else:
        verdict = "allow"

    valid = verdict != "block"
    ent_label = sim_target.name if sim_target is not None else (entity_ref or resolved_type_name)
    if verdict == "block":
        summary = (
            f"BLOCKED ({mode}) on {ent_label}: "
            f"{len(unified_violations)} violation(s) "
            f"({len(schema_prop_violations)} schema property, "
            f"{len(relevant_hard_breaches)} constraint breach, "
            f"{len(prohibited_link_violations) + len(schema_link_violations)} link, "
            f"{len(broken_required_links)} broken required dependency), "
            f"{len(triggered_rules)} triggered rule(s)."
        )
    elif verdict == "warn":
        summary = (
            f"WARNING ({mode}) on {ent_label}: "
            f"{len(triggered_rules)} triggered rule(s), "
            f"{len(unified_warnings)} warning(s)."
        )
    else:
        summary = (
            f"ALLOWED ({mode}) on {ent_label}: "
            "all Ontology schema, Interface, ValueType, constraint, and link guardrails passed."
        )

    recommendations = _build_simulation_recommendations(
        mode=mode,
        object_type=resolved_type_name,
        violations=unified_violations,
        warnings=unified_warnings,
        triggered_rules=triggered_rules,
        missing_required_properties=missing_required_properties,
        missing_required_links=missing_required_links,
    )

    obj_payload = {
        "id": sim_target.id if sim_target is not None else None,
        "name": sim_target.name if sim_target is not None else entity_ref,
        "object_type": (
            sim_target.entity_type if sim_target is not None else resolved_type_name
        ),
        "implements": resolved_implements,
        "parent_type": resolved_parent_type,
        "hypothetical": is_hypothetical,
        "baseline_properties": baseline_target_props,
        "simulated_properties": (
            dict(sim_target.properties)
            if sim_target is not None
            else dict(effective_set_properties)
        ),
    }

    return {
        "ontology_revision": current_rev,
        "mode": mode,
        "verdict": verdict,
        "valid": valid,
        "passed": valid,
        "allowed": valid,
        "summary": summary,
        "object": obj_payload,
        "entity": obj_payload,
        "violations": unified_violations,
        "warnings": unified_warnings,
        "triggered_rules": triggered_rules,
        "checked_properties": checked_properties,
        "checked_constraints": checked_constraints,
        "checked_rules": checked_rules,
        "checked_links": checked_links,
        "recommendations": recommendations,
        "missing_required_properties": missing_required_properties,
        "applicable_link_types": applicable_link_types,
        "baseline_compliance": {
            "score": baseline_report.score,
            "grade": baseline_report.grade,
            "counts": baseline_report.counts,
        },
        "simulated_compliance": {
            "score": simulated_report.score,
            "grade": simulated_report.grade,
            "counts": simulated_report.counts,
        },
        "newly_breached_constraints": newly_breached_constraints,
        "all_breached_constraints": all_breached_constraints,
        "soft_warnings": soft_warnings,
        "degraded_margins": degraded_margins,
        "prohibited_link_violations": prohibited_link_violations,
        "broken_required_links": broken_required_links,
        "link_violations": [
            *prohibited_link_violations,
            *broken_required_links,
            *schema_link_violations,
        ],
        "reasons": reasons,
    }


simulate_change = execute_simulate_change
