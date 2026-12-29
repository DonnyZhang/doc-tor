"""Palantir Foundry OSDK v2-inspired Unified Ontology Query Engine.

Provides standardized, composable, domain-aware queries over the dynamically evolved
document ontology:
- Unified Business Domain Query (domains/query)
- Unified Object / ObjectSet Query with recursive `where` filter AST, unit-aware numeric
  comparisons, sorting, pagination, and aggregations (objects/query)
- Unified Stateful Link Query (links/query)
- Multi-hop ObjectSet Traversal (`searchAround`) & Shortest Path Query (`paths/query`)
- Unified Logic Query for Business Rules & Constraints joined with live compliance status
- Dynamic ObjectType / LinkType / Schema Evolution metadata views
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field

from doc_tor.models.ontology import (
    EntityInstance,
    ExtractionResult,
    LinkTypeDefinition,
    OntologyConstraint,
    OntologyRule,
    OntologyType,
    RelationLink,
)
from doc_tor.ontology.evaluator import (
    ConstraintEvaluator,
    _canonical_metric_key,
    parse_quantity,
)
from doc_tor.ontology.linkml import LinkMLBuildResult, LinkMLSchemaBuilder, _to_snake_case
from doc_tor.storage.database import Database
from doc_tor.storage.graph import OntologyGraphStore, normalize_entity_name

# ---------------------------------------------------------------------------
# Query DSL Models (Palantir OSDK v2-style)
# ---------------------------------------------------------------------------


class WhereFilter(BaseModel):
    """Recursive structured filter tree supporting boolean combinators & unit-aware predicates."""

    model_config = ConfigDict(populate_by_name=True)

    and_: list[WhereFilter] = Field(default_factory=list, alias="and")
    or_: list[WhereFilter] = Field(default_factory=list, alias="or")
    not_: WhereFilter | None = Field(default=None, alias="not")
    field: str | None = None
    op: str = "eq"  # eq|neq|gt|gte|lt|lte|between|in|not_in|contains|starts_with|regex|exists
    value: Any = None


WhereFilter.model_rebuild()


class OrderBySpec(BaseModel):
    """Sort clause for unified ontology queries."""

    field: str
    direction: str = "asc"  # asc | desc


class AggregationSpec(BaseModel):
    """Palantir-style aggregation specification (count, terms, avg, min, max, sum)."""

    name: str = ""
    type: str = "count"  # count | terms | avg | min | max | sum
    field: str = ""
    group_by: str | None = None


class DomainQueryRequest(BaseModel):
    """Unified Business Domain query request."""

    query: str | None = None
    domains: list[str] = Field(default_factory=list)
    object_types: list[str] = Field(default_factory=list)
    link_types: list[str] = Field(default_factory=list)
    locked: bool | None = None
    min_documents: int | None = None
    min_objects: int | None = None
    include_schema: bool = False
    order_by: list[OrderBySpec] = Field(default_factory=list)
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    aggregations: list[AggregationSpec] = Field(default_factory=list)


class ObjectQueryRequest(BaseModel):
    """Unified Entity / ObjectSet query request."""

    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    object_types: list[str] = Field(default_factory=list)
    object_ids: list[str] = Field(default_factory=list)
    source_document_ids: list[str] = Field(default_factory=list)
    query: str | None = None
    where: WhereFilter | None = None
    include: list[str] = Field(default_factory=list)  # links | rules | constraints | provenance
    order_by: list[OrderBySpec] = Field(default_factory=list)
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    aggregations: list[AggregationSpec] = Field(default_factory=list)


class LinkQueryRequest(BaseModel):
    """Unified Relationship Edge query request."""

    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    link_types: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    source_object_types: list[str] = Field(default_factory=list)
    target_object_types: list[str] = Field(default_factory=list)
    source_object_ids: list[str] = Field(default_factory=list)
    target_object_ids: list[str] = Field(default_factory=list)
    has_condition: bool | None = None
    min_weight: float | None = None
    query: str | None = None
    where: WhereFilter | None = None
    order_by: list[OrderBySpec] = Field(default_factory=list)
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    aggregations: list[AggregationSpec] = Field(default_factory=list)


class SearchAroundRequest(BaseModel):
    """Palantir ObjectSet multi-hop relationship traversal (`searchAround`)."""

    source_object_ids: list[str] = Field(default_factory=list)
    source_query: ObjectQueryRequest | None = None
    link_types: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    direction: str = "both"  # outgoing | incoming | both
    depth: int = Field(default=1, ge=1, le=4)
    target_object_types: list[str] = Field(default_factory=list)
    target_where: WhereFilter | None = None
    page_size: int = Field(default=100, ge=1, le=500)


class PathQueryRequest(BaseModel):
    """Shortest / constrained relationship path query between two ontology objects."""

    source: str  # object ID or entity name
    target: str  # object ID or entity name
    link_types: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    max_depth: int = Field(default=4, ge=1, le=6)
    directed: bool = False
    max_paths: int = Field(default=5, ge=1, le=20)


class RuleQueryRequest(BaseModel):
    """Unified query over extracted ontology business/governance rules."""

    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    document_ids: list[str] = Field(default_factory=list)
    rule_types: list[str] = Field(default_factory=list)
    modalities: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    subject_entity: str | None = None
    query: str | None = None
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    aggregations: list[AggregationSpec] = Field(default_factory=list)


class ConstraintQueryRequest(BaseModel):
    """Unified query over extracted ontology constraints joined with live compliance status."""

    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    document_ids: list[str] = Field(default_factory=list)
    constraint_types: list[str] = Field(default_factory=list)
    severities: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    evaluation_statuses: list[str] = Field(default_factory=list)  # pass|warning|breach|missing
    target_entity: str | None = None
    query: str | None = None
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    aggregations: list[AggregationSpec] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# CLI / Expression Helper
# ---------------------------------------------------------------------------

_EXPR_OP_RE = re.compile(
    r"^\s*([A-Za-z0-9_.\u4e00-\u9fff-]+)\s*"
    r"(>=|<=|!=|==|=|>|<|\bin\b|\bcontains\b|\bexists\b)\s*(.*?)\s*$",
    re.IGNORECASE,
)


def parse_where_expression(expr: str) -> WhereFilter:
    """Parse a CLI filter like 'cet1_ratio>=15' or 'status in required,conditional'."""
    m = _EXPR_OP_RE.match(expr or "")
    if not m:
        raise ValueError(
            f"Invalid --where expression '{expr}'. "
            "Expected '<field> <op> <value>', e.g. 'cet1_ratio>=15' or 'status in active,required'."
        )
    field, raw_op, raw_val = m.group(1), m.group(2).lower(), m.group(3).strip()
    op_map = {
        "=": "eq",
        "==": "eq",
        "!=": "neq",
        ">": "gt",
        ">=": "gte",
        "<": "lt",
        "<=": "lte",
        "in": "in",
        "contains": "contains",
        "exists": "exists",
    }
    op = op_map[raw_op]
    if op == "in":
        val: Any = [p.strip().strip("\"'") for p in raw_val.split(",") if p.strip()]
    elif op == "exists":
        val = raw_val.lower() not in {"false", "0", "no"}
    else:
        val = raw_val.strip("\"'")
    return WhereFilter(field=field, op=op, value=val)


# ---------------------------------------------------------------------------
# Filter / Sort / Aggregation Evaluation Engine
# ---------------------------------------------------------------------------


def _resolve_property_value(props: dict[str, Any], key: str) -> tuple[bool, Any]:
    """Resolve property key supporting exact, normalized, canonical metric, and LinkML aliases."""
    if not props:
        return False, None
    if key in props:
        return True, props[key]
    norm_target = normalize_entity_name(key)
    canon_target = _canonical_metric_key(key)
    snake_target = _to_snake_case(key, prefix="prop")
    for raw_k, raw_v in props.items():
        if normalize_entity_name(str(raw_k)) == norm_target:
            return True, raw_v
        if canon_target and _canonical_metric_key(str(raw_k)) == canon_target:
            return True, raw_v
        if _to_snake_case(str(raw_k), prefix="prop") == snake_target:
            return True, raw_v
    return False, None


def _extract_field(record: dict[str, Any], field_path: str) -> tuple[bool, Any]:
    """Extract a field value from an object/link/domain record supporting dotted property paths."""
    path = (field_path or "").strip()
    if not path:
        return False, None

    if path.startswith("properties."):
        prop_key = path[len("properties.") :]
        return _resolve_property_value(record.get("properties") or {}, prop_key)

    if path in record:
        return True, record[path]

    # Common aliases (Palantir naming <-> internal naming)
    alias_map = {
        "entity_type": "object_type",
        "type": "object_type",
        "domain": "domains",
        "source_type": "source_object_type",
        "target_type": "target_object_type",
        "link_type": "relation_type",
    }
    mapped = alias_map.get(path)
    if mapped and mapped in record:
        return True, record[mapped]

    # Fallback: resolve directly inside `properties` dict so users can write `cet1_ratio >= 15`
    if isinstance(record.get("properties"), dict):
        found, val = _resolve_property_value(record["properties"], path)
        if found:
            return True, val

    # Nested dict lookup for dotted paths like `provenance.count`
    if "." in path:
        cur: Any = record
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return False, None
        return True, cur

    return False, None


def _to_comparable_pair(left: Any, right: Any) -> tuple[float, float] | None:
    """Convert left & right into comparable floats using unit-aware parse_quantity when possible."""
    q_left = parse_quantity(str(left)) if not isinstance(left, bool) else None
    q_right = parse_quantity(str(right)) if not isinstance(right, bool) else None
    if q_left is None or q_right is None:
        return None
    # Use normalized base values when both share a compatible unit family (e.g. ms vs s, 億 vs 百萬)
    if q_left.unit and q_right.unit and q_left.family == q_right.family:
        return q_left.base_value, q_right.base_value
    return q_left.raw_value, q_right.raw_value


def evaluate_where(record: dict[str, Any], flt: WhereFilter | None) -> bool:
    """Evaluate a recursive WhereFilter against a dictionary record."""
    if flt is None:
        return True
    if flt.and_ and not all(evaluate_where(record, sub) for sub in flt.and_):
        return False
    if flt.or_ and not any(evaluate_where(record, sub) for sub in flt.or_):
        return False
    if flt.not_ is not None and evaluate_where(record, flt.not_):
        return False

    if not flt.field:
        return True

    found, actual = _extract_field(record, flt.field)
    op = (flt.op or "eq").strip().lower()
    expected = flt.value

    if op == "exists":
        want = bool(expected) if expected is not None else True
        present = found and actual not in (None, "", [], {})
        return present if want else not present

    if not found or actual is None:
        return op in {"neq", "not_in"}

    if op in {"eq", "neq"}:
        if isinstance(actual, list):
            exp_low = str(expected).strip().lower()
            matched = any(str(a).strip().lower() == exp_low for a in actual)
        else:
            pair = _to_comparable_pair(actual, expected)
            if pair is not None:
                matched = abs(pair[0] - pair[1]) < 1e-9
            else:
                matched = str(actual).strip().lower() == str(expected).strip().lower()
        return matched if op == "eq" else not matched

    if op in {"gt", "gte", "lt", "lte"}:
        pair = _to_comparable_pair(actual, expected)
        if pair is None:
            return False
        a_num, b_num = pair
        if op == "gt":
            return a_num > b_num
        if op == "gte":
            return a_num >= b_num
        if op == "lt":
            return a_num < b_num
        return a_num <= b_num

    if op == "between":
        if not isinstance(expected, list) or len(expected) != 2:
            return False
        p_lo = _to_comparable_pair(actual, expected[0])
        p_hi = _to_comparable_pair(actual, expected[1])
        if p_lo is None or p_hi is None:
            return False
        lo, hi = min(p_lo[1], p_hi[1]), max(p_lo[1], p_hi[1])
        return lo <= p_lo[0] <= hi

    if op in {"in", "not_in"}:
        exp_items = expected if isinstance(expected, list) else [expected]
        exp_lows = {str(x).strip().lower() for x in exp_items}
        if isinstance(actual, list):
            hit = any(str(a).strip().lower() in exp_lows for a in actual)
        else:
            hit = str(actual).strip().lower() in exp_lows
        return hit if op == "in" else not hit

    if op == "contains":
        exp_low = str(expected).strip().lower()
        if isinstance(actual, list):
            return any(exp_low in str(a).lower() for a in actual)
        return exp_low in str(actual).lower()

    if op == "starts_with":
        return str(actual).strip().lower().startswith(str(expected).strip().lower())

    if op == "regex":
        try:
            return bool(re.search(str(expected), str(actual), flags=re.IGNORECASE))
        except re.error:
            return False

    return False


def _sort_records(
    records: list[dict[str, Any]], order_by: list[OrderBySpec]
) -> list[dict[str, Any]]:
    if not order_by:
        return records
    result = list(records)
    for spec in reversed(order_by):
        reverse = (spec.direction or "asc").strip().lower() == "desc"

        def _sort_key(rec: dict[str, Any], field: str = spec.field) -> tuple[int, float, str]:
            found, val = _extract_field(rec, field)
            if not found or val is None or val == "":
                return (1, 0.0, "")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return (0, float(val), "")
            q = parse_quantity(str(val))
            if q is not None:
                return (0, q.raw_value, str(val).lower())
            return (0, 0.0, str(val).lower())

        result.sort(key=_sort_key, reverse=reverse)
    return result


def _compute_aggregations(
    records: list[dict[str, Any]],
    specs: list[AggregationSpec],
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for idx, spec in enumerate(specs):
        agg_type = (spec.type or "count").strip().lower()
        key = spec.name or f"{agg_type}_{spec.field or 'all'}_{idx}"

        if spec.group_by:
            groups: dict[str, list[dict[str, Any]]] = {}
            for rec in records:
                found, gval = _extract_field(rec, spec.group_by)
                if not found or gval is None:
                    groups.setdefault("(none)", []).append(rec)
                elif isinstance(gval, list):
                    for item in gval or ["(none)"]:
                        groups.setdefault(str(item), []).append(rec)
                else:
                    groups.setdefault(str(gval), []).append(rec)

            buckets: list[dict[str, Any]] = []
            for gkey, grp in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
                metric = _compute_scalar_agg(grp, agg_type, spec.field)
                buckets.append({"key": gkey, "count": len(grp), "value": metric})
            results[key] = {"group_by": spec.group_by, "type": agg_type, "buckets": buckets}
        elif agg_type == "terms" and spec.field:
            counts: Counter[str] = Counter()
            for rec in records:
                found, val = _extract_field(rec, spec.field)
                if not found or val is None:
                    continue
                if isinstance(val, list):
                    for item in val:
                        counts[str(item)] += 1
                else:
                    counts[str(val)] += 1
            results[key] = {
                "field": spec.field,
                "type": "terms",
                "buckets": [{"key": k, "count": c} for k, c in counts.most_common(50)],
            }
        else:
            results[key] = {
                "field": spec.field or "*",
                "type": agg_type,
                "value": _compute_scalar_agg(records, agg_type, spec.field),
            }
    return results


def _compute_scalar_agg(records: list[dict[str, Any]], agg_type: str, field: str) -> Any:
    if agg_type == "count":
        if not field:
            return len(records)
        return sum(1 for r in records if _extract_field(r, field)[0])
    nums: list[float] = []
    for rec in records:
        found, val = _extract_field(rec, field)
        if not found or val is None or isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            nums.append(float(val))
        else:
            q = parse_quantity(str(val))
            if q is not None:
                nums.append(q.raw_value)
    if not nums:
        return None
    if agg_type == "sum":
        return round(sum(nums), 4)
    if agg_type == "avg":
        return round(sum(nums) / len(nums), 4)
    if agg_type == "min":
        return min(nums)
    if agg_type == "max":
        return max(nums)
    return len(nums)


# ---------------------------------------------------------------------------
# Unified Palantir-Style Ontology Query Service
# ---------------------------------------------------------------------------


class OntologyQueryService:
    """Standardized query facade over the dynamically evolving document ontology."""

    def __init__(self, db: Database, graph_store: OntologyGraphStore) -> None:
        self.db = db
        self.graph_store = graph_store
        self.evaluator = ConstraintEvaluator()
        self.linkml_builder = LinkMLSchemaBuilder()

    # -- Internal live-context builders --

    def _build_domain_maps(
        self,
    ) -> tuple[dict[str, list[str]], dict[str, set[str]], dict[str, str]]:
        """Return (doc_id -> [domains], domain -> {doc_ids}, doc_id -> title)."""
        docs = self.db.list_documents()
        doc_titles = {d.id: d.title for d in docs}
        doc_to_domains: dict[str, list[str]] = {}
        domain_to_docs: dict[str, set[str]] = {}

        for link in self.graph_store.list_all_document_domains():
            doc_to_domains.setdefault(link.document_id, []).append(link.domain_api_name)
            domain_to_docs.setdefault(link.domain_api_name, set()).add(link.document_id)

        # Fallback: include stored BusinessDomain.source_doc_ids for completeness
        for dom in self.graph_store.list_domains():
            for did in dom.source_doc_ids:
                if did in doc_titles:
                    domain_to_docs.setdefault(dom.api_name, set()).add(did)
                    if dom.api_name not in doc_to_domains.get(did, []):
                        doc_to_domains.setdefault(did, []).append(dom.api_name)

        return doc_to_domains, domain_to_docs, doc_titles

    @staticmethod
    def _entity_domains(
        entity: EntityInstance,
        doc_to_domains: dict[str, list[str]],
    ) -> list[str]:
        doms: list[str] = []
        seen: set[str] = set()
        for did in entity.source_doc_ids:
            for d in doc_to_domains.get(did, []):
                if d not in seen:
                    seen.add(d)
                    doms.append(d)
        if not doms:
            prop_dom = entity.properties.get("domain")
            if isinstance(prop_dom, str) and prop_dom.strip():
                doms.append(prop_dom.strip().lower())
            elif entity.scope and entity.scope.startswith("code:"):
                doms.append("software_engineering")
            else:
                doms.append("general")
        return doms

    @staticmethod
    def _typed_properties(props: dict[str, Any]) -> dict[str, dict[str, Any]]:
        typed: dict[str, dict[str, Any]] = {}
        for k, v in (props or {}).items():
            raw_str = str(v)
            q = parse_quantity(raw_str) if not isinstance(v, bool) else None
            entry: dict[str, Any] = {
                "raw": v,
                "slot": _to_snake_case(str(k), prefix="prop"),
            }
            if q is not None:
                entry["numeric"] = q.raw_value
                if q.unit:
                    entry["unit"] = q.unit
            typed[str(k)] = entry
        return typed

    def _entity_to_record(
        self,
        entity: EntityInstance,
        doc_to_domains: dict[str, list[str]],
        doc_titles: dict[str, str],
    ) -> dict[str, Any]:
        domains = self._entity_domains(entity, doc_to_domains)
        return {
            "rid": f"ri.doc-tor.object.{entity.entity_type}.{entity.id}",
            "id": entity.id,
            "object_type": entity.entity_type,
            "name": entity.name,
            "canonical_key": entity.canonical_key,
            "domains": domains,
            "aliases": entity.aliases,
            "summary": entity.summary,
            "properties": entity.properties,
            "typed_properties": self._typed_properties(entity.properties),
            "source_doc_ids": entity.source_doc_ids,
            "provenance": [
                {"document_id": did, "title": doc_titles.get(did, did)}
                for did in entity.source_doc_ids
            ],
            "updated_at": entity.updated_at.isoformat(),
        }

    def _link_to_record(
        self,
        link: RelationLink,
        ent_by_id: dict[str, EntityInstance],
        doc_to_domains: dict[str, list[str]],
    ) -> dict[str, Any]:
        src = ent_by_id.get(link.source_entity_id)
        tgt = ent_by_id.get(link.target_entity_id)
        doms: list[str] = []
        seen: set[str] = set()
        for ent in (src, tgt):
            if ent is None:
                continue
            for d in self._entity_domains(ent, doc_to_domains):
                if d not in seen:
                    seen.add(d)
                    doms.append(d)
        return {
            "rid": f"ri.doc-tor.link.{link.relation_type}.{link.id}",
            "id": link.id,
            "relation_type": link.relation_type,
            "link_type": link.relation_type,
            "source_entity_id": link.source_entity_id,
            "source_name": src.name if src else link.source_entity_id,
            "source_object_type": src.entity_type if src else "Unknown",
            "target_entity_id": link.target_entity_id,
            "target_name": tgt.name if tgt else link.target_entity_id,
            "target_object_type": tgt.entity_type if tgt else "Unknown",
            "status": (link.status or "active").lower(),
            "condition": link.condition,
            "evidence_excerpt": link.evidence_excerpt,
            "weight": link.weight,
            "properties": link.properties,
            "domains": doms or ["general"],
            "created_at": link.created_at.isoformat(),
        }

    # -- 0. Global Summary --

    def summary(self) -> dict[str, Any]:
        """Return high-level Palantir-style dynamic ontology status & domain overview."""
        domains_resp = self.query_domains(DomainQueryRequest(page_size=200))
        entities = self.graph_store.list_entities()
        links = self.graph_store.list_links()
        rules = self.graph_store.list_rules()
        constraints = self.graph_store.list_constraints()
        otypes = self.graph_store.list_types()
        ltypes = self.graph_store.list_link_types()
        docs = self.db.list_documents()
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "counts": {
                "documents": len(docs),
                "domains": domains_resp["total_count"],
                "object_types": len(otypes),
                "link_types": len(ltypes),
                "objects": len(entities),
                "links": len(links),
                "rules": len(rules),
                "constraints": len(constraints),
            },
            "domains": domains_resp["data"],
        }

    # -- 1. Unified Business Domain Query --

    def query_domains(self, req: DomainQueryRequest) -> dict[str, Any]:
        """Query dynamically discovered BusinessDomains with live object/link/rule counts."""
        doc_to_domains, domain_to_docs, doc_titles = self._build_domain_maps()
        domains = self.graph_store.list_domains()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}
        links = self.graph_store.list_links()
        rules = self.graph_store.list_rules()
        constraints = self.graph_store.list_constraints()
        all_otypes = self.graph_store.list_types()
        all_ltypes = self.graph_store.list_link_types()

        # Pre-index entity/link/rule/constraint counts per domain
        obj_counts: Counter[str] = Counter()
        obj_types_by_dom: dict[str, set[str]] = {}
        for ent in entities:
            for d in self._entity_domains(ent, doc_to_domains):
                obj_counts[d] += 1
                obj_types_by_dom.setdefault(d, set()).add(ent.entity_type)

        link_counts: Counter[str] = Counter()
        link_types_by_dom: dict[str, set[str]] = {}
        for lk in links:
            rec_doms: set[str] = set()
            for eid in (lk.source_entity_id, lk.target_entity_id):
                ent = ent_by_id.get(eid)
                if ent:
                    rec_doms.update(self._entity_domains(ent, doc_to_domains))
            for d in rec_doms or {"general"}:
                link_counts[d] += 1
                link_types_by_dom.setdefault(d, set()).add(lk.relation_type)

        rule_counts: Counter[str] = Counter()
        for r in rules:
            for d in doc_to_domains.get(r.document_id, ["general"]):
                rule_counts[d] += 1

        con_counts: Counter[str] = Counter()
        for c in constraints:
            for d in doc_to_domains.get(c.document_id, ["general"]):
                con_counts[d] += 1

        records: list[dict[str, Any]] = []
        for dom in domains:
            live_docs = sorted(domain_to_docs.get(dom.api_name, set()))
            live_otypes = sorted(set(dom.object_types) | obj_types_by_dom.get(dom.api_name, set()))
            live_ltypes = sorted(set(dom.link_types) | link_types_by_dom.get(dom.api_name, set()))
            rec: dict[str, Any] = {
                "rid": f"ri.doc-tor.domain.{dom.api_name}",
                "api_name": dom.api_name,
                "display_name": dom.display_name,
                "description": dom.description,
                "keywords": dom.keywords,
                "locked": dom.locked,
                "version": dom.version,
                "document_count": len(live_docs),
                "object_count": obj_counts.get(dom.api_name, 0),
                "link_count": link_counts.get(dom.api_name, 0),
                "rule_count": rule_counts.get(dom.api_name, 0),
                "constraint_count": con_counts.get(dom.api_name, 0),
                "object_type_count": len(live_otypes),
                "link_type_count": len(live_ltypes),
                "object_types": live_otypes,
                "link_types": live_ltypes,
                "documents": [
                    {"document_id": did, "title": doc_titles.get(did, did)}
                    for did in live_docs[:25]
                ],
                "updated_at": dom.updated_at.isoformat(),
            }
            if req.include_schema:
                rec["object_type_schemas"] = [
                    ot.model_dump(mode="json")
                    for ot in all_otypes
                    if ot.name in live_otypes or dom.api_name in ot.domain_api_names
                ]
                rec["link_type_schemas"] = [
                    lt.model_dump(mode="json")
                    for lt in all_ltypes
                    if lt.api_name in live_ltypes or dom.api_name in lt.domain_api_names
                ]
            records.append(rec)

        # Apply filters
        if req.domains:
            want = {d.strip().lower() for d in req.domains}
            records = [r for r in records if r["api_name"].lower() in want]
        if req.locked is not None:
            records = [r for r in records if r["locked"] is req.locked]
        if req.min_documents is not None:
            records = [r for r in records if r["document_count"] >= req.min_documents]
        if req.min_objects is not None:
            records = [r for r in records if r["object_count"] >= req.min_objects]
        if req.object_types:
            want_ot = {t.lower() for t in req.object_types}
            records = [
                r for r in records if any(t.lower() in want_ot for t in r["object_types"])
            ]
        if req.link_types:
            want_lt = {t.upper() for t in req.link_types}
            records = [
                r for r in records if any(t.upper() in want_lt for t in r["link_types"])
            ]
        if req.query and req.query.strip():
            q = req.query.strip().lower()
            records = [
                r
                for r in records
                if q in r["api_name"].lower()
                or q in r["display_name"].lower()
                or q in r["description"].lower()
                or any(q in kw.lower() for kw in r["keywords"])
            ]

        if req.order_by:
            records = _sort_records(records, req.order_by)
        else:
            records.sort(key=lambda r: (-r["object_count"], -r["document_count"], r["api_name"]))

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        total = len(records)
        page = records[req.offset : req.offset + req.page_size]
        next_offset = req.offset + req.page_size
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_count": total,
            "offset": req.offset,
            "page_size": req.page_size,
            "next_offset": next_offset if next_offset < total else None,
            "data": page,
            "aggregations": aggs,
        }

    # -- 2. Unified ObjectTypes & LinkTypes Schema Catalog --

    def list_object_types(
        self,
        *,
        domain: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        doc_to_domains, _, _ = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        links = self.graph_store.list_links()
        ent_by_id = {e.id: e for e in entities}

        # Filter entities by domain if requested
        if domain:
            dom_low = domain.strip().lower()
            scoped_entities = [
                e for e in entities if dom_low in self._entity_domains(e, doc_to_domains)
            ]
        else:
            scoped_entities = entities

        inst_counts: Counter[str] = Counter(e.entity_type for e in scoped_entities)
        scoped_ids = {e.id for e in scoped_entities}
        out_links: Counter[str] = Counter()
        for lk in links:
            if lk.source_entity_id in scoped_ids and lk.source_entity_id in ent_by_id:
                out_links[ent_by_id[lk.source_entity_id].entity_type] += 1

        types: list[OntologyType] = self.graph_store.list_types()
        items: list[dict[str, Any]] = []
        for ot in types:
            if domain:
                dom_low = domain.strip().lower()
                if dom_low not in ot.domain_api_names and inst_counts.get(ot.name, 0) == 0:
                    continue
            if query and query.strip():
                q = query.strip().lower()
                if (
                    q not in ot.name.lower()
                    and q not in ot.display_name.lower()
                    and q not in ot.description.lower()
                    and not any(q in p.name.lower() for p in ot.properties)
                ):
                    continue
            dumped = ot.model_dump(mode="json")
            dumped["rid"] = f"ri.doc-tor.object-type.{ot.api_name or ot.name}"
            dumped["instance_count"] = inst_counts.get(ot.name, 0)
            dumped["outgoing_link_count"] = out_links.get(ot.name, 0)
            items.append(dumped)

        items.sort(key=lambda x: (-x["instance_count"], x["name"]))
        return items

    def list_link_types(
        self,
        *,
        domain: str | None = None,
        source_type: str | None = None,
        target_type: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        doc_to_domains, _, _ = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}
        links = self.graph_store.list_links()

        link_counts: Counter[str] = Counter()
        status_dist: dict[str, Counter[str]] = {}
        for lk in links:
            rec = self._link_to_record(lk, ent_by_id, doc_to_domains)
            if domain and domain.strip().lower() not in rec["domains"]:
                continue
            rel = lk.relation_type.upper()
            link_counts[rel] += 1
            status_dist.setdefault(rel, Counter())[rec["status"]] += 1

        stored: list[LinkTypeDefinition] = self.graph_store.list_link_types(
            domain=domain, source_type=source_type, target_type=target_type
        )
        items: list[dict[str, Any]] = []
        for lt in stored:
            if status and status.strip().lower() not in [s.lower() for s in lt.allowed_statuses]:
                continue
            dumped = lt.model_dump(mode="json")
            dumped["rid"] = f"ri.doc-tor.link-type.{lt.api_name}"
            dumped["link_count"] = link_counts.get(lt.api_name, 0)
            dumped["status_distribution"] = dict(status_dist.get(lt.api_name, {}))
            items.append(dumped)

        items.sort(key=lambda x: (-x["link_count"], x["api_name"]))
        return items

    # -- 3. Unified Object / Entity Query --

    def query_objects(self, req: ObjectQueryRequest) -> dict[str, Any]:
        """Execute a Palantir OSDK-style ObjectSet query with filters, sorting & aggregations."""
        doc_to_domains, _, doc_titles = self._build_domain_maps()
        entities = self.graph_store.list_entities()

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_types = {t.strip().lower() for t in req.object_types if t.strip()}
        want_ids = {i.strip() for i in req.object_ids if i.strip()}
        want_docs = {d.strip() for d in req.source_document_ids if d.strip()}
        q_lower = (req.query or "").strip().lower()

        records: list[dict[str, Any]] = []
        for ent in entities:
            if want_ids and ent.id not in want_ids:
                continue
            if want_types and ent.entity_type.lower() not in want_types:
                continue
            if want_docs and not any(d in want_docs for d in ent.source_doc_ids):
                continue
            rec = self._entity_to_record(ent, doc_to_domains, doc_titles)
            if want_domains and not any(d.lower() in want_domains for d in rec["domains"]):
                continue
            if q_lower:
                blob = " ".join(
                    [
                        ent.name,
                        ent.entity_type,
                        ent.summary,
                        " ".join(ent.aliases),
                        " ".join(f"{k} {v}" for k, v in ent.properties.items()),
                    ]
                ).lower()
                if q_lower not in blob:
                    continue
            if req.where and not evaluate_where(rec, req.where):
                continue
            records.append(rec)

        if req.order_by:
            records = _sort_records(records, req.order_by)
        else:
            records.sort(key=lambda r: (-len(r["properties"]), r["name"].lower()))

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        total = len(records)
        page = records[req.offset : req.offset + req.page_size]

        # Optional inline enrichments (links, rules, constraints)
        include_set = {x.strip().lower() for x in req.include}
        if page and include_set & {"links", "rules", "constraints"}:
            ent_by_id = {e.id: e for e in entities}
            all_links = self.graph_store.list_links() if "links" in include_set else []
            all_rules = self.graph_store.list_rules() if "rules" in include_set else []
            all_cons = self.graph_store.list_constraints() if "constraints" in include_set else []
            for rec in page:
                eid = rec["id"]
                ename_norm = normalize_entity_name(rec["name"])
                if "links" in include_set:
                    rec["links"] = [
                        self._link_to_record(lk, ent_by_id, doc_to_domains)
                        for lk in all_links
                        if lk.source_entity_id == eid or lk.target_entity_id == eid
                    ]
                if "rules" in include_set:
                    rec["rules"] = [
                        r.model_dump(mode="json")
                        for r in all_rules
                        if any(
                            normalize_entity_name(s) == ename_norm
                            or ename_norm in normalize_entity_name(s)
                            for s in r.subject_entities
                        )
                    ]
                if "constraints" in include_set:
                    rec["constraints"] = [
                        c.model_dump(mode="json")
                        for c in all_cons
                        if c.target_entity
                        and (
                            normalize_entity_name(c.target_entity) == ename_norm
                            or ename_norm in normalize_entity_name(c.target_entity)
                        )
                    ]

        next_offset = req.offset + req.page_size
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_count": total,
            "offset": req.offset,
            "page_size": req.page_size,
            "next_offset": next_offset if next_offset < total else None,
            "data": page,
            "aggregations": aggs,
        }

    # -- 4. Unified Stateful Link Query --

    def query_links(self, req: LinkQueryRequest) -> dict[str, Any]:
        """Execute a unified query across all directed stateful ontology links."""
        doc_to_domains, _, _ = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}
        links = self.graph_store.list_links()

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_rels = {r.strip().upper() for r in req.link_types if r.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}
        want_src_types = {t.strip().lower() for t in req.source_object_types if t.strip()}
        want_tgt_types = {t.strip().lower() for t in req.target_object_types if t.strip()}
        want_src_ids = {i.strip() for i in req.source_object_ids if i.strip()}
        want_tgt_ids = {i.strip() for i in req.target_object_ids if i.strip()}
        q_lower = (req.query or "").strip().lower()

        records: list[dict[str, Any]] = []
        for lk in links:
            rec = self._link_to_record(lk, ent_by_id, doc_to_domains)
            if want_domains and not any(d.lower() in want_domains for d in rec["domains"]):
                continue
            if want_rels and rec["relation_type"].upper() not in want_rels:
                continue
            if want_statuses and rec["status"].lower() not in want_statuses:
                continue
            if want_src_types and rec["source_object_type"].lower() not in want_src_types:
                continue
            if want_tgt_types and rec["target_object_type"].lower() not in want_tgt_types:
                continue
            if want_src_ids and rec["source_entity_id"] not in want_src_ids:
                continue
            if want_tgt_ids and rec["target_entity_id"] not in want_tgt_ids:
                continue
            if req.has_condition is True and not rec["condition"].strip():
                continue
            if req.has_condition is False and rec["condition"].strip():
                continue
            if req.min_weight is not None and rec["weight"] < req.min_weight:
                continue
            if q_lower:
                blob = " ".join(
                    [
                        rec["source_name"],
                        rec["relation_type"],
                        rec["target_name"],
                        rec["status"],
                        rec["condition"],
                        rec["evidence_excerpt"],
                    ]
                ).lower()
                if q_lower not in blob:
                    continue
            if req.where and not evaluate_where(rec, req.where):
                continue
            records.append(rec)

        if req.order_by:
            records = _sort_records(records, req.order_by)
        else:
            records.sort(key=lambda r: (r["relation_type"], r["source_name"], r["target_name"]))

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        status_counts = dict(Counter(r["status"] for r in records))
        rel_counts = dict(Counter(r["relation_type"] for r in records))
        total = len(records)
        page = records[req.offset : req.offset + req.page_size]
        next_offset = req.offset + req.page_size
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_count": total,
            "offset": req.offset,
            "page_size": req.page_size,
            "next_offset": next_offset if next_offset < total else None,
            "status_counts": status_counts,
            "link_type_counts": rel_counts,
            "data": page,
            "aggregations": aggs,
        }

    # -- 5. Palantir SearchAround (Multi-hop ObjectSet Traversal) --

    def search_around(self, req: SearchAroundRequest) -> dict[str, Any]:
        """Traverse 1..N hops from a source ObjectSet along filtered LinkTypes & LinkStatuses."""
        doc_to_domains, _, doc_titles = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}
        links = self.graph_store.list_links()

        # Resolve starting ObjectSet
        seed_ids: list[str] = []
        if req.source_object_ids:
            for sid in req.source_object_ids:
                if sid in ent_by_id:
                    seed_ids.append(sid)
                else:
                    matched = self.graph_store.get_entity_by_name(sid)
                    if matched:
                        seed_ids.append(matched.id)
        if req.source_query is not None:
            sq = req.source_query.model_copy(
                update={"page_size": min(req.source_query.page_size, 200)}
            )
            res = self.query_objects(sq)
            for item in res["data"]:
                if item["id"] not in seed_ids:
                    seed_ids.append(item["id"])

        want_rels = {r.strip().upper() for r in req.link_types if r.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}
        want_tgt_types = {t.strip().lower() for t in req.target_object_types if t.strip()}
        direction = (req.direction or "both").strip().lower()

        # Build adjacency filtered by link_types & statuses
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

        # BFS traversal up to req.depth hops
        seed_set = set(seed_ids)
        visited_depth: dict[str, int] = {sid: 0 for sid in seed_ids}
        frontier = list(seed_ids)
        traversed_links_map: dict[str, RelationLink] = {}
        hop_traces: list[dict[str, Any]] = []

        for step in range(1, req.depth + 1):
            next_frontier: list[str] = []
            for curr in frontier:
                for nxt, lk in adj.get(curr, []):
                    traversed_links_map[lk.id] = lk
                    if nxt not in visited_depth:
                        visited_depth[nxt] = step
                        next_frontier.append(nxt)
                        src_e = ent_by_id.get(curr)
                        nxt_e = ent_by_id.get(nxt)
                        hop_traces.append(
                            {
                                "hop": step,
                                "from_id": curr,
                                "from_name": src_e.name if src_e else curr,
                                "relation_type": lk.relation_type,
                                "status": (lk.status or "active").lower(),
                                "to_id": nxt,
                                "to_name": nxt_e.name if nxt_e else nxt,
                            }
                        )
            frontier = next_frontier
            if not frontier:
                break

        # Build filtered target ObjectSet
        target_records: list[dict[str, Any]] = []
        for eid, hop in sorted(visited_depth.items(), key=lambda kv: (kv[1], kv[0])):
            if eid in seed_set:
                continue
            ent = ent_by_id.get(eid)
            if ent is None:
                continue
            if want_tgt_types and ent.entity_type.lower() not in want_tgt_types:
                continue
            rec = self._entity_to_record(ent, doc_to_domains, doc_titles)
            if req.target_where and not evaluate_where(rec, req.target_where):
                continue
            rec["hop_distance"] = hop
            target_records.append(rec)

        target_records = target_records[: req.page_size]
        source_records = [
            self._entity_to_record(ent_by_id[sid], doc_to_domains, doc_titles)
            for sid in seed_ids
            if sid in ent_by_id
        ]
        traversed_link_records = [
            self._link_to_record(lk, ent_by_id, doc_to_domains)
            for lk in traversed_links_map.values()
        ]
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "depth": req.depth,
            "direction": direction,
            "source_count": len(source_records),
            "target_count": len(target_records),
            "traversed_link_count": len(traversed_link_records),
            "source_objects": source_records,
            "target_objects": target_records,
            "traversed_links": traversed_link_records,
            "hops": hop_traces[:200],
        }

    # -- 6. Shortest / Constrained Relationship Path Query --

    def query_paths(self, req: PathQueryRequest) -> dict[str, Any]:
        """Find relationship paths between two objects (by ID or name) in the ontology graph."""
        doc_to_domains, _, doc_titles = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}

        def _resolve_node(ref: str) -> EntityInstance | None:
            if ref in ent_by_id:
                return ent_by_id[ref]
            exact = self.graph_store.get_entity_by_name(ref)
            if exact:
                return exact
            hits = self.graph_store.find_matching_entities(ref, limit=1)
            return hits[0] if hits else None

        src_ent = _resolve_node(req.source)
        tgt_ent = _resolve_node(req.target)
        if src_ent is None or tgt_ent is None:
            return {
                "ontology_revision": self.graph_store.get_ontology_revision(),
                "found": False,
                "source": src_ent.id if src_ent else None,
                "target": tgt_ent.id if tgt_ent else None,
                "paths": [],
            }

        want_rels = {r.strip().upper() for r in req.link_types if r.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}

        g: nx.Graph = nx.DiGraph() if req.directed else nx.Graph()
        edge_links: dict[tuple[str, str], list[RelationLink]] = {}
        for lk in self.graph_store.list_links():
            if want_rels and lk.relation_type.upper() not in want_rels:
                continue
            if want_statuses and (lk.status or "active").lower() not in want_statuses:
                continue
            g.add_edge(lk.source_entity_id, lk.target_entity_id)
            edge_links.setdefault((lk.source_entity_id, lk.target_entity_id), []).append(lk)
            if not req.directed:
                edge_links.setdefault((lk.target_entity_id, lk.source_entity_id), []).append(lk)

        raw_paths: list[list[str]] = []
        if src_ent.id in g and tgt_ent.id in g:
            try:
                for p in nx.all_simple_paths(
                    g, source=src_ent.id, target=tgt_ent.id, cutoff=req.max_depth
                ):
                    raw_paths.append(list(p))
                    if len(raw_paths) >= req.max_paths * 3:
                        break
            except nx.NetworkXNoPath:
                raw_paths = []

        raw_paths.sort(key=len)
        formatted_paths: list[dict[str, Any]] = []
        for node_seq in raw_paths[: req.max_paths]:
            steps: list[dict[str, Any]] = []
            for a, b in zip(node_seq, node_seq[1:], strict=False):
                lks = edge_links.get((a, b), [])
                steps.append(
                    {
                        "from_id": a,
                        "from_name": ent_by_id[a].name if a in ent_by_id else a,
                        "to_id": b,
                        "to_name": ent_by_id[b].name if b in ent_by_id else b,
                        "links": [
                            self._link_to_record(lk, ent_by_id, doc_to_domains) for lk in lks
                        ],
                    }
                )
            formatted_paths.append(
                {
                    "hop_count": len(node_seq) - 1,
                    "nodes": [
                        self._entity_to_record(ent_by_id[nid], doc_to_domains, doc_titles)
                        for nid in node_seq
                        if nid in ent_by_id
                    ],
                    "steps": steps,
                }
            )

        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "found": bool(formatted_paths),
            "source": self._entity_to_record(src_ent, doc_to_domains, doc_titles),
            "target": self._entity_to_record(tgt_ent, doc_to_domains, doc_titles),
            "path_count": len(formatted_paths),
            "paths": formatted_paths,
        }

    # -- 7. Unified Business Rules & Constraints Queries --

    def query_rules(self, req: RuleQueryRequest) -> dict[str, Any]:
        """Execute a unified query across extracted ontology rules."""
        doc_to_domains, _, doc_titles = self._build_domain_maps()
        rules: list[OntologyRule] = self.graph_store.list_rules()

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_docs = {d.strip() for d in req.document_ids if d.strip()}
        want_types = {t.strip().lower() for t in req.rule_types if t.strip()}
        want_mods = {m.strip().lower() for m in req.modalities if m.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}
        subj_low = (req.subject_entity or "").strip().lower()
        q_low = (req.query or "").strip().lower()

        records: list[dict[str, Any]] = []
        for r in rules:
            doms = doc_to_domains.get(r.document_id, ["general"])
            if want_domains and not any(d.lower() in want_domains for d in doms):
                continue
            if want_docs and r.document_id not in want_docs:
                continue
            if want_types and r.rule_type.lower() not in want_types:
                continue
            if want_mods and r.modality.lower() not in want_mods:
                continue
            if want_statuses and r.status.lower() not in want_statuses:
                continue
            if subj_low and not any(subj_low in s.lower() for s in r.subject_entities):
                continue
            if q_low:
                blob = " ".join(
                    [
                        r.name,
                        r.condition,
                        r.action,
                        r.evidence_excerpt,
                        " ".join(r.subject_entities),
                    ]
                ).lower()
                if q_low not in blob:
                    continue
            dumped = r.model_dump(mode="json")
            dumped["rid"] = f"ri.doc-tor.rule.{r.id}"
            dumped["domains"] = doms
            dumped["document_title"] = doc_titles.get(r.document_id, r.document_id)
            records.append(dumped)

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        total = len(records)
        page = records[req.offset : req.offset + req.page_size]
        next_offset = req.offset + req.page_size
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_count": total,
            "offset": req.offset,
            "page_size": req.page_size,
            "next_offset": next_offset if next_offset < total else None,
            "modality_counts": dict(Counter(r["modality"] for r in records)),
            "data": page,
            "aggregations": aggs,
        }

    def query_constraints(self, req: ConstraintQueryRequest) -> dict[str, Any]:
        """Query constraints joined with live ConstraintEvaluator compliance status."""
        doc_to_domains, _, doc_titles = self._build_domain_maps()
        constraints: list[OntologyConstraint] = self.graph_store.list_constraints()
        entities = self.graph_store.list_entities()

        # Live compliance evaluation joined by constraint_id
        compliance = self.evaluator.evaluate(
            entities=entities,
            constraints=constraints,
            scope="global",
            title="Unified Constraint Query",
        )
        check_by_id = {chk.constraint_id: chk for chk in compliance.checks}

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_docs = {d.strip() for d in req.document_ids if d.strip()}
        want_types = {t.strip().lower() for t in req.constraint_types if t.strip()}
        want_sevs = {s.strip().lower() for s in req.severities if s.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}
        want_eval = {s.strip().lower() for s in req.evaluation_statuses if s.strip()}
        tgt_low = (req.target_entity or "").strip().lower()
        q_low = (req.query or "").strip().lower()

        records: list[dict[str, Any]] = []
        for c in constraints:
            doms = doc_to_domains.get(c.document_id, ["general"])
            chk = check_by_id.get(c.id)
            eval_status = chk.status if chk else "missing"
            if want_domains and not any(d.lower() in want_domains for d in doms):
                continue
            if want_docs and c.document_id not in want_docs:
                continue
            if want_types and c.constraint_type.lower() not in want_types:
                continue
            if want_sevs and c.severity.lower() not in want_sevs:
                continue
            if want_statuses and c.status.lower() not in want_statuses:
                continue
            if want_eval and eval_status.lower() not in want_eval:
                continue
            if tgt_low and tgt_low not in (c.target_entity or "").lower():
                continue
            if q_low:
                blob = " ".join(
                    [c.name, c.target_entity, c.target_property, c.expression, c.evidence_excerpt]
                ).lower()
                if q_low not in blob:
                    continue
            dumped = c.model_dump(mode="json")
            dumped["rid"] = f"ri.doc-tor.constraint.{c.id}"
            dumped["domains"] = doms
            dumped["document_title"] = doc_titles.get(c.document_id, c.document_id)
            dumped["evaluation"] = chk.model_dump(mode="json") if chk else None
            dumped["evaluation_status"] = eval_status
            records.append(dumped)

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        total = len(records)
        page = records[req.offset : req.offset + req.page_size]
        next_offset = req.offset + req.page_size
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_count": total,
            "offset": req.offset,
            "page_size": req.page_size,
            "next_offset": next_offset if next_offset < total else None,
            "evaluation_counts": dict(Counter(r["evaluation_status"] for r in records)),
            "data": page,
            "aggregations": aggs,
        }

    # -- 8. Domain-scoped LinkML Export --

    def export_domain_linkml(self, domain_api_name: str) -> LinkMLBuildResult | None:
        """Compile a single BusinessDomain's dynamic ontology into a LinkML schema + data list."""
        dom = self.graph_store.get_domain(domain_api_name)
        if dom is None:
            return None
        doc_to_domains, domain_to_docs, _ = self._build_domain_maps()
        doc_ids = domain_to_docs.get(domain_api_name, set())
        entities = [
            e
            for e in self.graph_store.list_entities()
            if domain_api_name in self._entity_domains(e, doc_to_domains)
        ]
        ent_ids = {e.id for e in entities}
        links = [
            lk
            for lk in self.graph_store.list_links()
            if lk.source_entity_id in ent_ids and lk.target_entity_id in ent_ids
        ]
        rules = [r for r in self.graph_store.list_rules() if r.document_id in doc_ids]
        constraints = [c for c in self.graph_store.list_constraints() if c.document_id in doc_ids]
        return self.linkml_builder.build(
            title=f"{dom.display_name} ({dom.api_name})",
            source_id=f"domain:{dom.api_name}",
            extraction=ExtractionResult(
                entities=entities,
                links=links,
                rules=rules,
                constraints=constraints,
            ),
        )
