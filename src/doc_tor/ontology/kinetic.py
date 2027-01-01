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
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from doc_tor.models.ontology import (
    EntityInstance,
    EvaluationStatus,
    OntologyConstraint,
    OntologyRule,
    RelationLink,
)
from doc_tor.ontology.evaluator import _is_requirement_label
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
from doc_tor.storage.graph import normalize_entity_name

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
    target: str = ""
    status: str = "active"
    condition: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)


class SimulateChangeRequest(BaseModel):
    """In-memory Kinetic What-If guardrail simulation payload."""

    entity: str | None = None
    object_type: str = "Concept"
    domain: str | None = None
    set_properties: dict[str, Any] = Field(default_factory=dict)
    add_links: list[SimulateLinkChange | dict[str, Any]] = Field(default_factory=list)
    remove_links: list[SimulateLinkChange | dict[str, Any]] = Field(default_factory=list)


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
            or str(extra.get("link_type") or extra.get("relation") or "").strip()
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
                "relation_type": rel.upper(),
                "target": tgt,
                "status": (raw.status or "active").strip().lower(),
            }
        )
    if isinstance(raw, dict):
        rel = str(
            raw.get("relation_type") or raw.get("link_type") or raw.get("relation") or ""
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
            relation_type=rel.upper(),
            target=tgt,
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


def execute_simulate_change(
    engine: OntologyQueryService,
    req: SimulateChangeRequest | dict[str, Any],
) -> dict[str, Any]:
    """Run an isolated in-memory Kinetic What-If guardrail simulation (zero SQLite writes)."""
    if isinstance(req, dict):
        req = SimulateChangeRequest.model_validate(req)

    current_rev = engine.graph_store.get_ontology_revision()
    doc_to_domains, _, _ = engine._build_domain_maps()
    reasoner = getattr(engine, "reasoner", None)
    type_ancestors: dict[str, set[str]] = (
        reasoner.get_type_ancestors_map() if reasoner is not None else {}
    )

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

    # Resolve or synthesize target entity in `simulated_entities`
    base_target = _resolve_snapshot_entity(req.entity, baseline_entities)
    sim_target = _resolve_snapshot_entity(req.entity, simulated_entities)
    is_hypothetical = False
    baseline_target_props: dict[str, Any] = (
        dict(base_target.properties) if base_target is not None else {}
    )

    if req.entity and req.entity.strip():
        if sim_target is None:
            is_hypothetical = True
            sim_target = EntityInstance(
                id=f"sim:{uuid.uuid4()}",
                name=req.entity.strip(),
                entity_type=(req.object_type or "Concept").strip() or "Concept",
                canonical_key=canonicalize_entity_key(req.entity),
                properties={},
            )
            simulated_entities.append(sim_target)
        if req.set_properties:
            _apply_simulated_properties(sim_target, req.set_properties)

    # Optionally scope constraints & rules by domain (keeping entity-matched ones)
    if req.domain and req.domain.strip():
        want_dom = req.domain.strip().lower()
        constraints = [
            c
            for c in all_constraints
            if want_dom in [d.lower() for d in doc_to_domains.get(c.document_id, ["general"])]
            or _constraint_matches_entity(
                c.target_entity, "", sim_target, type_ancestors=type_ancestors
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
                        s, "", sim_target, type_ancestors=type_ancestors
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

    # --- Check 1: `add_links` against prohibited links, FORBIDDEN constraints & must_not rules ---
    prohibited_link_violations: list[dict[str, Any]] = []
    seen_prohibited: set[tuple[str, str, str]] = set()

    for idx, raw_add in enumerate(req.add_links):
        add_spec = _coerce_link_change(
            raw_add, sim_target.name if sim_target is not None else req.entity
        )
        if not add_spec.source:
            raise ValueError(
                f"add_links[{idx}] requires a source entity "
                "(provide 'source' on the link or top-level 'entity')."
            )
        if not add_spec.target:
            raise ValueError(f"add_links[{idx}] requires a non-empty 'target' entity.")
        rel_upper = (add_spec.relation_type or "RELATED_TO").upper()
        src_ent = _resolve_snapshot_entity(add_spec.source, simulated_entities)
        tgt_ent = _resolve_snapshot_entity(add_spec.target, simulated_entities)
        src_display = src_ent.name if src_ent else add_spec.source
        tgt_display = tgt_ent.name if tgt_ent else add_spec.target
        src_keys = _entity_identity_keys(add_spec.source, src_ent)
        tgt_keys = _entity_identity_keys(add_spec.target, tgt_ent)
        dedup_sig = (
            canonicalize_entity_key(src_display),
            rel_upper,
            canonicalize_entity_key(tgt_display),
        )

        # 1a. Match against existing `prohibited` RelationLinks
        matched_violation = False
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
                        "type": "prohibited_link_violation",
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

        # 1b. Match against `prohibition`/`forbidden` OntologyConstraints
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
                            "type": "prohibited_link_violation",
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

        # 1c. Match against `must_not` OntologyRules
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
                            "type": "prohibited_link_violation",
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

        # Apply non-violating simulated link to in-memory graph
        if not matched_violation:
            if tgt_ent is None:
                tgt_ent = EntityInstance(
                    id=f"sim:{uuid.uuid4()}",
                    name=add_spec.target,
                    entity_type="Concept",
                    canonical_key=canonicalize_entity_key(add_spec.target),
                )
                simulated_entities.append(tgt_ent)
                ent_by_id_sim[tgt_ent.id] = tgt_ent
            if src_ent is None:
                src_ent = EntityInstance(
                    id=f"sim:{uuid.uuid4()}",
                    name=add_spec.source,
                    entity_type="Concept",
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

    # --- Check 2: `remove_links` against `required` RelationLinks & `must` dependency rules ---
    broken_required_links: list[dict[str, Any]] = []
    seen_broken: set[tuple[str, str, str]] = set()

    for idx, raw_rem in enumerate(req.remove_links):
        rem_spec = _coerce_link_change(
            raw_rem, sim_target.name if sim_target is not None else req.entity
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
                            "type": "broken_required_link",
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

        # Also check `must` dependency rules if no `required` link row matched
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
                    if dedup_sig not in seen_broken:
                        seen_broken.add(dedup_sig)
                        broken_required_links.append(
                            {
                                "type": "broken_required_link",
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

    # --- Check 3: Baseline vs Simulated Constraint Evaluation & Margin Deltas ---
    baseline_report = engine.evaluator.evaluate(
        scope="baseline",
        title="Baseline Compliance Snapshot",
        entities=baseline_entities,
        constraints=constraints,
        links=baseline_links,
        type_ancestors=type_ancestors,
    )
    simulated_report = engine.evaluator.evaluate(
        scope="simulated",
        title="Simulated Compliance Snapshot",
        entities=simulated_entities,
        constraints=constraints,
        links=simulated_links,
        type_ancestors=type_ancestors,
    )

    base_check_by_id = {chk.constraint_id: chk for chk in baseline_report.checks}
    all_breached_constraints: list[dict[str, Any]] = []
    newly_breached_constraints: list[dict[str, Any]] = []
    soft_warnings: list[dict[str, Any]] = []
    degraded_margins: list[dict[str, Any]] = []

    for sim_chk in simulated_report.checks:
        base_chk = base_check_by_id.get(sim_chk.constraint_id)
        dumped = sim_chk.model_dump(mode="json")
        dumped["baseline_status"] = base_chk.status if base_chk else "missing"
        dumped["baseline_actual_value"] = base_chk.actual_value if base_chk else ""
        dumped["baseline_margin"] = base_chk.margin if base_chk else None
        dumped["baseline_margin_display"] = base_chk.margin_display if base_chk else ""

        if sim_chk.status == EvaluationStatus.BREACH.value:
            all_breached_constraints.append(dumped)
            if base_chk is None or base_chk.status != EvaluationStatus.BREACH.value:
                newly_breached_constraints.append(dumped)
            if sim_chk.severity.lower() in {"soft", "warning"}:
                soft_warnings.append(dumped)
        elif sim_chk.status == EvaluationStatus.WARNING.value and (
            base_chk is None
            or base_chk.status != EvaluationStatus.WARNING.value
            or _constraint_matches_entity(
                sim_chk.target_entity,
                sim_chk.matched_entity,
                sim_target,
                type_ancestors=type_ancestors,
            )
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

    # --- Check 4: Conditional / `if_then` OntologyRule Triggering ---
    triggered_rules = _evaluate_conditional_rules(
        rules,
        target_ent=sim_target,
        set_properties=req.set_properties,
        all_entities=simulated_entities,
        type_ancestors=type_ancestors,
    )

    # --- Check 5: Verdict & Human-Readable Summary ---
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
                type_ancestors=type_ancestors,
            )
        )
    ]

    reasons: list[str] = []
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

    if relevant_hard_breaches or prohibited_link_violations or broken_required_links:
        verdict = "block"
    elif soft_warnings or triggered_rules:
        verdict = "warn"
    else:
        verdict = "allow"

    ent_label = sim_target.name if sim_target is not None else (req.entity or "global")
    if verdict == "block":
        summary = (
            f"BLOCKED change on {ent_label}: "
            f"{len(relevant_hard_breaches)} hard constraint breach(es), "
            f"{len(prohibited_link_violations)} prohibited link violation(s), "
            f"{len(broken_required_links)} broken required dependency(ies), "
            f"{len(triggered_rules)} conditional rule(s) triggered."
        )
    elif verdict == "warn":
        summary = (
            f"WARNING on {ent_label}: "
            f"{len(triggered_rules)} conditional alert rule(s) triggered, "
            f"{len(soft_warnings)} soft/headroom warning(s)."
        )
    else:
        summary = (
            f"ALLOWED change on {ent_label}: "
            "all ontology constraints and link guardrails passed."
        )

    return {
        "ontology_revision": current_rev,
        "verdict": verdict,
        "allowed": verdict != "block",
        "summary": summary,
        "entity": {
            "id": sim_target.id if sim_target is not None else None,
            "name": sim_target.name if sim_target is not None else req.entity,
            "object_type": (
                sim_target.entity_type if sim_target is not None else req.object_type
            ),
            "hypothetical": is_hypothetical,
            "baseline_properties": baseline_target_props,
            "simulated_properties": (
                dict(sim_target.properties)
                if sim_target is not None
                else dict(req.set_properties)
            ),
        },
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
        "link_violations": [*prohibited_link_violations, *broken_required_links],
        "triggered_rules": triggered_rules,
        "reasons": reasons,
    }


simulate_change = execute_simulate_change
