"""Palantir Foundry OSDK v2-inspired Unified Ontology Query Engine.

Provides standardized, composable, domain-aware queries over the dynamically evolved
document ontology:
- Unified Business Domain Query (domains/query)
- Unified Object / ObjectSet Query with SQL fact index pushdown, 4-channel hybrid
  (variant-folded lexical + entities_fts + semantic entity_vectors + chunk provenance)
  Reciprocal Rank Fusion, multi-period property fact overlays, recursive `where` filter AST,
  unit-aware numeric comparisons, snapshot-consistent cursor pagination, and aggregations
- Multi-period Entity Property Timeline trajectories (`get_entity_timeline`)
- Unified Stateful Link Query (links/query)
- Multi-hop ObjectSet Traversal (`searchAround`) & Shortest Path Query (`paths/query`)
- Unified Logic Query for Business Rules & Incremental Cached Constraints
- Phase 3 Chained `ObjectSet` Algebraic Pipeline (`query_object_set`) &
  Kinetic What-If Guardrail Simulation (`simulate_change`)
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections import Counter
from typing import TYPE_CHECKING, Any

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field

from doc_tor.models.ontology import (
    ConstraintCheckResult,
    EntityInstance,
    LinkTypeDefinition,
    OntologyConstraint,
    OntologyRule,
    OntologyType,
    PropertyFact,
    RelationLink,
)
from doc_tor.ontology.evaluator import (
    _UNIT_SPECS,
    ConstraintEvaluator,
    _canonical_metric_key,
    _is_requirement_label,
    parse_quantity,
)
from doc_tor.ontology.linkml import (
    _CANONICAL_SLOT_MAP,
    _ZH_SLOT_GLOSSARY,
    _to_snake_case,
)
from doc_tor.ontology.resolution import (
    canonicalize_entity_key,
    entity_stem_keys,
    fold_cjk_variants,
)
from doc_tor.storage.database import Database
from doc_tor.storage.fts import SQLiteFTSIndex
from doc_tor.storage.graph import (
    OntologyGraphStore,
    _infer_canonical_metric,
    normalize_entity_name,
    normalize_property_key,
)

if TYPE_CHECKING:
    from doc_tor.ontology.kinetic import (
        ObjectSetPipelineRequest,
        SimulateChangeRequest,
    )

# ---------------------------------------------------------------------------
# Snapshot-Consistent Cursor Pagination Helpers
# ---------------------------------------------------------------------------


def encode_page_token(ontology_revision: int, offset: int) -> str:
    """Encode `(ontology_revision, offset)` into an opaque URL-safe cursor token."""
    if offset < 0:
        raise ValueError(f"offset must be >= 0, got {offset}")
    payload = json.dumps(
        {"rev": int(ontology_revision), "offset": int(offset)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_page_token(token: str) -> tuple[int, int]:
    """Decode a cursor token back into `(ontology_revision, offset)`."""
    cleaned = (token or "").strip()
    if not cleaned:
        raise ValueError("page_token must not be empty")
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"Invalid page_token: {token!r}") from exc

    if ":" in raw and not raw.startswith("{"):
        parts = raw.split(":", 1)
        try:
            rev, off = int(parts[0]), int(parts[1])
        except ValueError as exc:
            raise ValueError(f"Invalid page_token payload: {token!r}") from exc
    else:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid page_token JSON: {token!r}") from exc
        if not isinstance(obj, dict) or "rev" not in obj or "offset" not in obj:
            raise ValueError(f"Malformed page_token structure: {token!r}")
        try:
            rev = int(obj["rev"])
            off = int(obj["offset"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid page_token numeric fields: {token!r}") from exc

    if off < 0:
        raise ValueError(f"Negative page_token offset: {off}")
    return rev, off


def _resolve_pagination(
    current_rev: int,
    offset: int,
    page_token: str | None,
    strict_revision: bool,
) -> tuple[int, str | None]:
    """Resolve effective offset and optional snapshot drift warning from cursor parameters."""
    if page_token is not None and page_token.strip():
        tok_rev, tok_offset = decode_page_token(page_token)
        warning: str | None = None
        if tok_rev != current_rev:
            msg = f"Ontology advanced from rev #{tok_rev} to #{current_rev}"
            if strict_revision:
                raise ValueError(msg)
            warning = msg
        return tok_offset, warning
    return offset, None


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
    parent_domain: str | None = None
    include_subdomains: bool = False
    object_types: list[str] = Field(default_factory=list)
    link_types: list[str] = Field(default_factory=list)
    locked: bool | None = None
    min_documents: int | None = None
    min_objects: int | None = None
    include_schema: bool = False
    order_by: list[OrderBySpec] = Field(default_factory=list)
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    page_token: str | None = None
    strict_revision: bool = False
    aggregations: list[AggregationSpec] = Field(default_factory=list)


class ObjectQueryRequest(BaseModel):
    """Unified Entity / ObjectSet query request."""

    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    include_subdomains: bool = True
    object_types: list[str] = Field(default_factory=list)
    object_ids: list[str] = Field(default_factory=list)
    source_document_ids: list[str] = Field(default_factory=list)
    query: str | None = None
    semantic: bool = True
    period: str | None = None
    where: WhereFilter | None = None
    include: list[str] = Field(
        default_factory=list
    )  # links | rules | constraints | provenance | facts | timeline
    order_by: list[OrderBySpec] = Field(default_factory=list)
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    page_token: str | None = None
    strict_revision: bool = False
    aggregations: list[AggregationSpec] = Field(default_factory=list)


class LinkQueryRequest(BaseModel):
    """Unified Relationship Edge query request."""

    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    include_subdomains: bool = True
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
    page_token: str | None = None
    strict_revision: bool = False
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
    include_subdomains: bool = True
    document_ids: list[str] = Field(default_factory=list)
    rule_types: list[str] = Field(default_factory=list)
    modalities: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    subject_entity: str | None = None
    query: str | None = None
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    page_token: str | None = None
    strict_revision: bool = False
    aggregations: list[AggregationSpec] = Field(default_factory=list)


class ConstraintQueryRequest(BaseModel):
    """Unified query over extracted ontology constraints joined with live compliance status."""

    domain: str | None = None
    domains: list[str] = Field(default_factory=list)
    include_subdomains: bool = True
    document_ids: list[str] = Field(default_factory=list)
    constraint_types: list[str] = Field(default_factory=list)
    severities: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    evaluation_statuses: list[str] = Field(default_factory=list)  # pass|warning|breach|missing
    target_entity: str | None = None
    query: str | None = None
    page_size: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    page_token: str | None = None
    strict_revision: bool = False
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
# Slot / Metric Alias Lookup & Hybrid Query Tokenization
# ---------------------------------------------------------------------------

_SLOT_TO_CANONICAL_METRIC: dict[str, str] = {
    slot_name.lower(): metric for metric, (slot_name, _) in _CANONICAL_SLOT_MAP.items()
}

_SLOT_TO_GLOSSARY_KEYS: dict[str, list[str]] = {}
for _zh_term, _slot_name in _ZH_SLOT_GLOSSARY:
    _SLOT_TO_GLOSSARY_KEYS.setdefault(_slot_name.lower(), []).append(_zh_term)

_NON_PROPERTY_OBJECT_FIELDS: frozenset[str] = frozenset(
    {
        "rid",
        "id",
        "object_type",
        "entity_type",
        "type",
        "name",
        "canonical_key",
        "domains",
        "domain",
        "aliases",
        "summary",
        "source_doc_ids",
        "provenance",
        "updated_at",
        "hop_distance",
        "periods",
        "property_facts",
        "search_score",
    }
)

_EN_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "by",
        "from",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "that",
        "which",
        "who",
        "what",
        "all",
        "any",
        "has",
        "have",
        "having",
        "high",
        "low",
        "good",
        "strong",
        "sufficient",
        "adequate",
    }
)

_ZH_PARTICLE_SPLIT_RE = re.compile(r"[的之与和及或在对于为是有了解着过中内上下而并且]+")
_ZH_GENERIC_MODIFIERS: tuple[str, ...] = (
    "充足",
    "良好",
    "较高",
    "较低",
    "偏高",
    "偏低",
    "合规",
    "达标",
    "满足",
    "符合",
    "超过",
    "高于",
    "低于",
    "大于",
    "小于",
    "所有",
    "全部",
    "哪些",
    "什么",
    "查找",
    "查询",
    "相关",
)

# Bilingual domain concept synonyms (folded Simplified lowercase) for deterministic hybrid recall
_ONTOLOGY_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "资本缓冲",
        "缓冲资本",
        "capital buffer",
        "防护缓冲资本",
        "逆周期缓冲资本",
        "普通股权一级比率",
        "一级资本",
        "总资本比率",
        "cet1",
    ),
    (
        "流动性",
        "liquidity",
        "流动性覆盖比率",
        "流动性覆盖率",
        "流动资金覆盖比率",
        "稳定资金净额比率",
        "lcr",
        "nsfr",
    ),
    (
        "银行",
        "银行业",
        "商业银行",
        "发钞银行",
        "bank",
        "banking",
    ),
    (
        "汇丰",
        "香港上海汇丰银行",
        "hsbc",
        "hbap",
    ),
    (
        "金管局",
        "香港金融管理局",
        "hkma",
    ),
    (
        "支付延迟",
        "响应延迟",
        "延迟",
        "响应时间",
        "latency",
        "payment_latency",
        "sla",
    ),
    (
        "支付网关",
        "支付服务",
        "paymentgateway",
        "payment gateway",
    ),
    (
        "风控",
        "风险控制",
        "风险引擎",
        "riskengine",
        "risk engine",
    ),
    (
        "核心账本",
        "账本数据库",
        "数据库",
        "coreledgerdb",
        "ledger",
        "datastore",
    ),
    (
        "熔断",
        "自动熔断",
        "告警",
        "circuit breaker",
    ),
    (
        "法规",
        "监管",
        "条例",
        "准则",
        "规则",
        "regulation",
        "ordinance",
    ),
)

_LATIN_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")
_CJK_SEQ_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")


def _extract_query_features(raw_query: str) -> tuple[str, list[str], list[str], set[str]]:
    """Extract `(folded_query, core_tokens, cjk_bigrams, synonyms)` from query text."""
    folded = fold_cjk_variants(raw_query or "").strip().lower()
    if not folded:
        return "", [], [], set()

    core_tokens: list[str] = []
    for word in _LATIN_TOKEN_RE.findall(folded):
        if word not in _EN_STOPWORDS:
            core_tokens.append(word)

    cjk_bigrams: list[str] = []
    for run in _CJK_SEQ_RE.findall(folded):
        for clause in _ZH_PARTICLE_SPLIT_RE.split(run):
            cleaned = clause.strip()
            for mod in _ZH_GENERIC_MODIFIERS:
                if len(cleaned) > len(mod):
                    cleaned = cleaned.replace(mod, " ")
            for piece in cleaned.split():
                if not piece:
                    continue
                core_tokens.append(piece)
                if len(piece) >= 2:
                    cjk_bigrams.extend(piece[i : i + 2] for i in range(len(piece) - 1))
                elif len(piece) == 1:
                    cjk_bigrams.append(piece)

    dedup_tokens = list(dict.fromkeys(core_tokens))
    dedup_bigrams = list(dict.fromkeys(cjk_bigrams))

    synonyms: set[str] = set()
    for stem in entity_stem_keys(raw_query):
        if len(stem) >= 2:
            synonyms.add(stem)
    for group in _ONTOLOGY_SYNONYM_GROUPS:
        if any(term in folded for term in group):
            synonyms.update(group)

    return folded, dedup_tokens, dedup_bigrams, synonyms


def _resolve_canonical_metric_any(key: str) -> str:
    """Resolve canonical metric key across evaluator, graph store, and LinkML slot maps."""
    if not key:
        return ""
    folded = fold_cjk_variants(key)
    m = (
        _infer_canonical_metric(key)
        or _infer_canonical_metric(folded)
        or _canonical_metric_key(key)
        or _canonical_metric_key(folded)
    )
    if m:
        return m
    snake = _to_snake_case(key, prefix="prop").lower()
    if snake in _SLOT_TO_CANONICAL_METRIC:
        return _SLOT_TO_CANONICAL_METRIC[snake]
    raw_low = key.strip().lower()
    return _SLOT_TO_CANONICAL_METRIC.get(raw_low, "")


# ---------------------------------------------------------------------------
# Filter / Sort / Aggregation Evaluation Engine
# ---------------------------------------------------------------------------


def _resolve_property_value(props: dict[str, Any], key: str) -> tuple[bool, Any]:
    """Resolve property key supporting exact, CJK-folded, canonical metric, and LinkML aliases."""
    if not props:
        return False, None
    if key in props:
        return True, props[key]

    norm_target = normalize_entity_name(key)
    folded_target = fold_cjk_variants(norm_target)
    canon_target = _resolve_canonical_metric_any(key)
    snake_target = _to_snake_case(key, prefix="prop")
    key_is_req = _is_requirement_label(folded_target)

    # Pass 1: exact normalized or CJK-variant-folded property name match
    for raw_k, raw_v in props.items():
        k_norm = normalize_entity_name(str(raw_k))
        if k_norm == norm_target or fold_cjk_variants(k_norm) == folded_target:
            return True, raw_v

    # Pass 2: LinkML slot or canonical metric match with matching requirement-cue polarity
    fallback_val: tuple[bool, Any] = (False, None)
    for raw_k, raw_v in props.items():
        k_str = str(raw_k)
        k_folded = fold_cjk_variants(normalize_entity_name(k_str))
        same_req_polarity = _is_requirement_label(k_folded) == key_is_req
        slot_match = _to_snake_case(k_str, prefix="prop") == snake_target or (
            _to_snake_case(k_folded, prefix="prop") == snake_target
        )
        metric_match = bool(canon_target and _resolve_canonical_metric_any(k_str) == canon_target)
        if slot_match or metric_match:
            if same_req_polarity:
                return True, raw_v
            if not fallback_val[0]:
                fallback_val = (True, raw_v)

    return fallback_val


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


_LEADING_QUANTITY_RE = re.compile(
    r"^\s*(?:(?:hk\$|us\$|\$|¥|￥|hkd|usd|cny|rmb|约|約|~)\s*)?"
    r"[+-]?(?:\d|[一二两兩三四五六七八九十])",
    re.IGNORECASE,
)
_ISO_DATE_LIKE_RE = re.compile(r"^\s*\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2})?")


def _parse_leading_quantity(raw: Any) -> Any:
    """Parse quantity only when value starts as a numeric quantity (not an ID or ISO date)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return parse_quantity(raw)
    s = str(raw).strip()
    if not s or _ISO_DATE_LIKE_RE.match(s) or not _LEADING_QUANTITY_RE.match(s):
        return None
    return parse_quantity(s)


def _to_comparable_pair(left: Any, right: Any) -> tuple[float, float] | None:
    """Convert left & right into comparable floats using unit-aware parse_quantity when possible."""
    q_left = _parse_leading_quantity(left)
    q_right = _parse_leading_quantity(right)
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
            exp_folded = fold_cjk_variants(str(expected)).strip().lower()
            matched = any(fold_cjk_variants(str(a)).strip().lower() == exp_folded for a in actual)
        else:
            pair = _to_comparable_pair(actual, expected)
            if pair is not None:
                matched = abs(pair[0] - pair[1]) < 1e-9
            else:
                matched = (
                    fold_cjk_variants(str(actual)).strip().lower()
                    == fold_cjk_variants(str(expected)).strip().lower()
                )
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
        exp_lows = {fold_cjk_variants(str(x)).strip().lower() for x in exp_items}
        if isinstance(actual, list):
            hit = any(fold_cjk_variants(str(a)).strip().lower() in exp_lows for a in actual)
        else:
            hit = fold_cjk_variants(str(actual)).strip().lower() in exp_lows
        return hit if op == "in" else not hit

    if op == "contains":
        exp_low = fold_cjk_variants(str(expected)).strip().lower()
        if isinstance(actual, list):
            return any(exp_low in fold_cjk_variants(str(a)).lower() for a in actual)
        return exp_low in fold_cjk_variants(str(actual)).lower()

    if op == "starts_with":
        return (
            fold_cjk_variants(str(actual))
            .strip()
            .lower()
            .startswith(fold_cjk_variants(str(expected)).strip().lower())
        )

    if op == "regex":
        try:
            return bool(re.search(str(expected), str(actual), flags=re.IGNORECASE))
        except re.error:
            return False

    return False


_eval_where = evaluate_where  # backward-compatible alias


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
            q = _parse_leading_quantity(val)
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
# Unified Palantir-Style Ontology Query Engine / Service
# ---------------------------------------------------------------------------


class OntologyQueryService:
    """Standardized query facade over the dynamically evolving document ontology."""

    def __init__(
        self,
        db: Database,
        graph_store: OntologyGraphStore,
        embedder: Any | None = None,
    ) -> None:
        from doc_tor.ontology.reasoning import OntologySchemaReasoner

        self.db = db
        self.graph_store = graph_store
        self.embedder = embedder
        self.evaluator = ConstraintEvaluator()
        self.fts_index = SQLiteFTSIndex(db)
        self.reasoner = OntologySchemaReasoner(db, graph_store, evaluator=self.evaluator)

    # -- Internal live-context & resolution builders --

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

    def _expand_domain_filter(
        self, raw_domains: set[str], *, include_subdomains: bool = True
    ) -> set[str]:
        """当启用子域展开时，将父业务域集合沿 SUB_DOMAIN_OF 关系扩展至全部后代业务域。"""
        if not raw_domains or not include_subdomains:
            return raw_domains
        expanded = set(raw_domains)
        for dom in list(raw_domains):
            for desc in self.graph_store.get_domain_descendants(dom, include_self=True):
                expanded.add(desc.lower())
        return expanded

    def _entity_to_record(
        self,
        entity: EntityInstance,
        doc_to_domains: dict[str, list[str]],
        doc_titles: dict[str, str],
        *,
        properties_override: dict[str, Any] | None = None,
        effective_period: str | None = None,
        object_table_map: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        domains = self._entity_domains(entity, doc_to_domains)
        props = properties_override if properties_override is not None else entity.properties
        if object_table_map is not None:
            backing_table = object_table_map.get(entity.entity_type, "")
        else:
            tbl_spec = self.graph_store.relational.get_object_table(entity.entity_type)
            backing_table = tbl_spec.table_name if tbl_spec is not None else ""
        rec: dict[str, Any] = {
            "rid": f"ri.doc-tor.object.{entity.entity_type}.{entity.id}",
            "id": entity.id,
            "object_type": entity.entity_type,
            "backing_table": backing_table,
            "name": entity.name,
            "canonical_key": entity.canonical_key,
            "domains": domains,
            "aliases": entity.aliases,
            "summary": entity.summary,
            "properties": props,
            "typed_properties": self._typed_properties(props),
            "source_doc_ids": entity.source_doc_ids,
            "provenance": [
                {"document_id": did, "title": doc_titles.get(did, did)}
                for did in entity.source_doc_ids
            ],
            "updated_at": entity.updated_at.isoformat(),
        }
        if effective_period:
            rec["effective_period"] = effective_period
        return rec

    def _link_to_record(
        self,
        link: RelationLink,
        ent_by_id: dict[str, EntityInstance],
        doc_to_domains: dict[str, list[str]],
        *,
        link_table_map: dict[str, str] | None = None,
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
        rel_upper = link.relation_type.strip().upper()
        if link_table_map is not None:
            backing_table = link_table_map.get(rel_upper, "")
        else:
            lt_spec = self.graph_store.relational.get_link_table(rel_upper)
            backing_table = lt_spec.table_name if lt_spec is not None else ""
        return {
            "rid": f"ri.doc-tor.link.{link.relation_type}.{link.id}",
            "id": link.id,
            "relation_type": link.relation_type,
            "link_type": link.relation_type,
            "backing_table": backing_table,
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

    def _resolve_entity_ref(
        self,
        ref: str,
        entities: list[EntityInstance] | None = None,
    ) -> EntityInstance | None:
        """Resolve entity by ID, name, CJK-folded canonical key, or bilingual alias/stem."""
        cleaned = (ref or "").strip()
        if not cleaned:
            return None
        pool = entities if entities is not None else self.graph_store.list_entities()
        for ent in pool:
            if ent.id == cleaned:
                return ent
        exact = self.graph_store.get_entity_by_name(cleaned)
        if exact is not None:
            return exact

        target_canon = canonicalize_entity_key(cleaned)
        target_stems = entity_stem_keys(cleaned)
        for ent in pool:
            if target_canon and canonicalize_entity_key(ent.name) == target_canon:
                return ent
            if target_stems and (entity_stem_keys(ent.name, ent.aliases) & target_stems):
                return ent

        hits = self.graph_store.find_matching_entities(cleaned, limit=1)
        return hits[0] if hits else None

    # -- SQL Index Pushdown for `WhereFilter` --

    def _load_fact_index_metadata(
        self,
    ) -> tuple[list[tuple[str, str, str, str]], set[str]]:
        """Load distinct `(property_key, normalized_key, metric, unit)` & fact-backed IDs."""
        key_rows = self.db.fetch_all(
            "SELECT DISTINCT property_key, normalized_key, canonical_metric, unit "
            "FROM entity_property_facts"
        )
        catalog = [
            (
                str(r["property_key"]),
                str(r["normalized_key"]),
                str(r["canonical_metric"]),
                str(r["unit"]),
            )
            for r in key_rows
        ]
        id_rows = self.db.fetch_all("SELECT DISTINCT entity_id FROM entity_property_facts")
        fact_entity_ids = {str(r["entity_id"]) for r in id_rows}
        return catalog, fact_entity_ids

    def _pushdown_leaf_to_sql(
        self,
        flt: WhereFilter,
        *,
        effective_period: str | None,
        fact_key_catalog: list[tuple[str, str, str, str]],
        all_fact_entity_ids: set[str],
    ) -> set[str] | None:
        """Push down a leaf property predicate to `graph_store.query_entity_ids_by_fact_sql`."""
        raw_field = (flt.field or "").strip()
        if not raw_field:
            return None
        if raw_field in _NON_PROPERTY_OBJECT_FIELDS or raw_field.startswith("provenance."):
            return None

        prop_key = (
            raw_field[len("properties.") :]
            if raw_field.startswith("properties.")
            else raw_field
        )
        if not prop_key or "." in prop_key:
            return None

        op = (flt.op or "eq").strip().lower()
        pushable_ops = {
            "eq",
            "=",
            "==",
            "neq",
            "!=",
            "gt",
            ">",
            "gte",
            ">=",
            "lt",
            "<",
            "lte",
            "<=",
            "between",
            "contains",
            "starts_with",
            "exists",
            "in",
        }
        if op not in pushable_ops:
            return None

        norm_target = normalize_property_key(prop_key)
        folded_target = fold_cjk_variants(norm_target)
        snake_target = _to_snake_case(prop_key, prefix="prop").lower()
        canon_metric = _resolve_canonical_metric_any(prop_key)

        candidate_norm_keys: list[str] = [norm_target]
        if folded_target and folded_target not in candidate_norm_keys:
            candidate_norm_keys.append(folded_target)
        for zh_alias in _SLOT_TO_GLOSSARY_KEYS.get(snake_target, []):
            nk = normalize_property_key(zh_alias)
            if nk and nk not in candidate_norm_keys:
                candidate_norm_keys.append(nk)

        observed_units: set[str] = set()
        for p_raw, p_norm, p_metric, p_unit in fact_key_catalog:
            if (
                p_norm == norm_target
                or fold_cjk_variants(p_norm) == folded_target
                or _to_snake_case(p_raw, prefix="prop").lower() == snake_target
                or (canon_metric and p_metric == canon_metric)
            ):
                if p_norm and p_norm not in candidate_norm_keys:
                    candidate_norm_keys.append(p_norm)
                if p_unit:
                    observed_units.add(p_unit)

        def _run_sql_for_op(
            sql_op: str,
            *,
            num_val: float | None = None,
            num_hi: float | None = None,
            txt_val: str | None = None,
        ) -> set[str]:
            matched: set[str] = set()
            for idx, nk in enumerate(candidate_norm_keys):
                matched |= self.graph_store.query_entity_ids_by_fact_sql(
                    normalized_key=nk,
                    canonical_metric=canon_metric if idx == 0 and canon_metric else None,
                    op=sql_op,
                    num_value=num_val,
                    num_value_hi=num_hi,
                    text_value=txt_val,
                    effective_period=effective_period,
                )
            return matched

        def _numeric_scales_for_value(raw_val: Any) -> list[float]:
            q = parse_quantity(str(raw_val)) if not isinstance(raw_val, bool) else None
            if q is None:
                return []
            vals = [q.raw_value]
            if q.unit and q.family != "scalar":
                for u_tok in observed_units:
                    spec = _UNIT_SPECS.get(u_tok) or _UNIT_SPECS.get(u_tok.lower())
                    if spec and spec[0] == q.family and spec[1] > 0:
                        scaled = q.base_value / spec[1]
                        if all(abs(scaled - existing) > 1e-9 for existing in vals):
                            vals.append(scaled)
            return vals

        if op == "exists":
            want = bool(flt.value) if flt.value is not None else True
            has_ids = _run_sql_for_op("exists")
            if want:
                return has_ids
            return all_fact_entity_ids - has_ids

        if op in {"contains", "starts_with"}:
            if flt.value is None:
                return set()
            raw_needle = str(flt.value)
            folded_needle = fold_cjk_variants(raw_needle)
            res = _run_sql_for_op(op, txt_val=raw_needle)
            if folded_needle != raw_needle:
                res |= _run_sql_for_op(op, txt_val=folded_needle)
            return res

        if op == "between":
            if not isinstance(flt.value, list) or len(flt.value) != 2:
                return set()
            lo_scales = _numeric_scales_for_value(flt.value[0])
            hi_scales = _numeric_scales_for_value(flt.value[1])
            if not lo_scales or not hi_scales:
                return None
            res = set()
            for lo_v, hi_v in zip(lo_scales, hi_scales, strict=False):
                res |= _run_sql_for_op("between", num_val=lo_v, num_hi=hi_v)
            return res

        if op in {"gt", ">", "gte", ">=", "lt", "<", "lte", "<="}:
            scales = _numeric_scales_for_value(flt.value)
            if not scales:
                return set()
            res = set()
            for num_v in scales:
                res |= _run_sql_for_op(op, num_val=num_v)
            return res

        if op == "in":
            items = flt.value if isinstance(flt.value, list) else [flt.value]
            if len(items) > 25:
                return None
            res = set()
            for item in items:
                scales = _numeric_scales_for_value(item)
                if scales:
                    for num_v in scales:
                        res |= _run_sql_for_op("eq", num_val=num_v)
                if item is not None:
                    raw_s = str(item)
                    res |= _run_sql_for_op("eq", txt_val=raw_s)
                    folded_s = fold_cjk_variants(raw_s)
                    if folded_s != raw_s:
                        res |= _run_sql_for_op("eq", txt_val=folded_s)
            return res

        if op in {"eq", "=", "=="}:
            if flt.value is None:
                return set()
            res = set()
            scales = _numeric_scales_for_value(flt.value)
            for num_v in scales:
                res |= _run_sql_for_op("eq", num_val=num_v)
            raw_s = str(flt.value)
            res |= _run_sql_for_op("eq", txt_val=raw_s)
            folded_s = fold_cjk_variants(raw_s)
            if folded_s != raw_s:
                res |= _run_sql_for_op("eq", txt_val=folded_s)
            return res

        if op in {"neq", "!="}:
            if flt.value is None:
                return None
            has_ids = _run_sql_for_op("exists")
            neq_ids: set[str] = set()
            scales = _numeric_scales_for_value(flt.value)
            if scales:
                for num_v in scales:
                    neq_ids |= _run_sql_for_op("neq", num_val=num_v)
            else:
                neq_ids |= _run_sql_for_op("neq", txt_val=str(flt.value))
            return neq_ids | (all_fact_entity_ids - has_ids)

        return None

    def _pushdown_where_to_sql(
        self,
        flt: WhereFilter | None,
        *,
        effective_period: str | None,
        fact_key_catalog: list[tuple[str, str, str, str]],
        all_fact_entity_ids: set[str],
    ) -> set[str] | None:
        """Recursively push down boolean/leaf predicates in `WhereFilter` to SQLite fact indexes."""
        if flt is None:
            return None

        def _intersect(a: set[str] | None, b: set[str] | None) -> set[str] | None:
            if a is None:
                return b
            if b is None:
                return a
            return a & b

        narrowed: set[str] | None = None

        if flt.and_:
            for sub in flt.and_:
                sub_ids = self._pushdown_where_to_sql(
                    sub,
                    effective_period=effective_period,
                    fact_key_catalog=fact_key_catalog,
                    all_fact_entity_ids=all_fact_entity_ids,
                )
                narrowed = _intersect(narrowed, sub_ids)

        if flt.or_:
            branch_sets = [
                self._pushdown_where_to_sql(
                    sub,
                    effective_period=effective_period,
                    fact_key_catalog=fact_key_catalog,
                    all_fact_entity_ids=all_fact_entity_ids,
                )
                for sub in flt.or_
            ]
            if branch_sets and all(b is not None for b in branch_sets):
                union_ids: set[str] = set()
                for b in branch_sets:
                    if b is not None:
                        union_ids |= b
                narrowed = _intersect(narrowed, union_ids)

        if flt.field:
            leaf_ids = self._pushdown_leaf_to_sql(
                flt,
                effective_period=effective_period,
                fact_key_catalog=fact_key_catalog,
                all_fact_entity_ids=all_fact_entity_ids,
            )
            narrowed = _intersect(narrowed, leaf_ids)

        return narrowed

    # -- Multi-Period Fact Overlay --

    @staticmethod
    def _overlay_entity_properties_for_period(
        entity: EntityInstance,
        period: str,
        entity_facts: list[PropertyFact],
    ) -> tuple[bool, dict[str, Any]]:
        """Overlay `entity.properties` using facts matching `effective_period == period`."""
        period_clean = period.strip()
        period_facts = [f for f in entity_facts if f.effective_period == period_clean]
        if not period_facts:
            return False, {}

        # Preserve timeless properties (no non-empty period fact), excluding other periods' keys
        period_tracked_norms = {
            f.normalized_key for f in entity_facts if f.effective_period != ""
        }
        period_tracked_metrics = {
            f.canonical_metric
            for f in entity_facts
            if f.effective_period != "" and f.canonical_metric
        }

        overlaid: dict[str, Any] = {}
        norm_to_key: dict[str, str] = {}
        for k, v in entity.properties.items():
            nk = normalize_property_key(k)
            cm = _resolve_canonical_metric_any(k)
            if nk in period_tracked_norms or (cm and cm in period_tracked_metrics):
                continue
            overlaid[k] = v
            norm_to_key[nk] = k

        for f in entity_facts:
            if f.effective_period == "":
                prev_k = norm_to_key.get(f.normalized_key)
                if prev_k and prev_k != f.property_key:
                    overlaid.pop(prev_k, None)
                overlaid[f.property_key] = f.value
                norm_to_key[f.normalized_key] = f.property_key

        for f in period_facts:
            prev_k = norm_to_key.get(f.normalized_key)
            if prev_k and prev_k != f.property_key:
                overlaid.pop(prev_k, None)
            overlaid[f.property_key] = f.value
            norm_to_key[f.normalized_key] = f.property_key

        return True, overlaid

    # -- 4-Channel Hybrid Query Fusion (Lexical + FTS5 + Vector + Chunk Provenance) --

    @staticmethod
    def _entity_embedding_text(entity: EntityInstance, props: dict[str, Any]) -> str:
        prop_pairs = " ".join(f"{k}:{v}" for k, v in list(props.items())[:12])
        return (
            f"{entity.name} [{entity.entity_type}] {' '.join(entity.aliases)} "
            f"{entity.summary} {prop_pairs}"
        ).strip()

    def _hybrid_rank_entities(
        self,
        raw_query: str,
        candidates: list[tuple[EntityInstance, dict[str, Any]]],
        *,
        semantic: bool,
        has_where: bool,
        limit_hint: int,
    ) -> dict[str, float]:
        """Rank candidate entities via 4-channel Reciprocal Rank Fusion (RRF)."""
        q_raw = (raw_query or "").strip()
        if not q_raw or not candidates:
            return {}

        q_low = q_raw.lower()
        q_folded, q_tokens, q_bigrams, q_synonyms = _extract_query_features(q_raw)
        q_canon = canonicalize_entity_key(q_raw)
        q_stems = entity_stem_keys(q_raw)
        cand_ids = {ent.id for ent, _ in candidates}

        # --- Channel 1: Variant-folded lexical, stem/equivalence, token/bigram & synonym score ---
        lexical_scored: list[tuple[str, float]] = []
        for ent, rec in candidates:
            props = rec.get("properties") or {}
            name_folded = fold_cjk_variants(ent.name).lower()
            aliases_folded = [fold_cjk_variants(a).lower() for a in ent.aliases]
            type_folded = fold_cjk_variants(ent.entity_type).lower()
            summary_folded = fold_cjk_variants(ent.summary).lower()
            props_folded = fold_cjk_variants(
                " ".join(f"{k} {v}" for k, v in props.items())
            ).lower()
            domains_folded = " ".join(rec.get("domains") or []).lower()

            header_blob = " ".join([name_folded, type_folded, *aliases_folded])
            full_raw = " ".join(
                [
                    ent.name,
                    ent.entity_type,
                    ent.summary,
                    " ".join(ent.aliases),
                    " ".join(f"{k} {v}" for k, v in props.items()),
                ]
            ).lower()
            full_folded = " ".join([header_blob, summary_folded, props_folded, domains_folded])

            score = 0.0
            ent_canon = canonicalize_entity_key(ent.name)
            ent_stems = entity_stem_keys(ent.name, ent.aliases)

            if q_canon and (q_canon == ent_canon or (q_stems and (q_stems & ent_stems))):
                score += 12.0
            elif q_low in full_raw or (q_folded and q_folded in full_folded):
                score += 8.0 if (q_folded and q_folded in header_blob) else 6.0
            elif q_canon and len(q_canon) >= 2 and q_canon in ent_canon:
                score += 7.0
            elif ent_canon and len(ent_canon) >= 2 and ent_canon in q_canon:
                score += 6.5

            if score == 0.0:
                header_hits = 0
                body_hits = 0
                for tok in q_tokens:
                    if len(tok) < 2:
                        continue
                    if tok in header_blob:
                        header_hits += 2
                    elif tok in full_folded:
                        body_hits += 1

                bigram_header_hits = sum(
                    1 for bg in q_bigrams if len(bg) >= 2 and bg in header_blob
                )
                bigram_body_hits = sum(
                    1
                    for bg in q_bigrams
                    if len(bg) >= 2 and bg not in header_blob and bg in full_folded
                )
                syn_hits = sum(1 for syn in q_synonyms if len(syn) >= 2 and syn in full_folded)

                total_signals = (
                    header_hits + body_hits + bigram_header_hits + bigram_body_hits + syn_hits
                )
                # Guard against single accidental bigram collisions on unrelated entities
                if (
                    header_hits >= 2
                    or bigram_header_hits >= 1
                    or total_signals >= 2
                    or (has_where and total_signals >= 1)
                ):
                    score = (
                        header_hits * 1.4
                        + bigram_header_hits * 1.2
                        + body_hits * 0.8
                        + bigram_body_hits * 0.55
                        + min(syn_hits, 4) * 0.75
                    )

            if score > 0.0:
                lexical_scored.append((ent.id, score))
        lexical_scored.sort(key=lambda x: -x[1])

        # --- Channel 2: SQLite `entities_fts` BM25 ---
        fts_limit = max(limit_hint * 3, 50)
        fts_map: dict[str, float] = {}
        for eid, fscore in self.graph_store.search_entities_fts(q_raw, limit=fts_limit):
            if eid in cand_ids and fscore >= 0.15:
                fts_map[eid] = max(fts_map.get(eid, 0.0), fscore)
        if q_folded and q_folded != q_low:
            for eid, fscore in self.graph_store.search_entities_fts(q_folded, limit=fts_limit):
                if eid in cand_ids and fscore >= 0.15:
                    fts_map[eid] = max(fts_map.get(eid, 0.0), fscore)
        fts_scored = sorted(fts_map.items(), key=lambda x: -x[1])

        # --- Channel 3: Semantic `entity_vectors` Cosine Similarity ---
        vec_scored: list[tuple[str, float]] = []
        if semantic and self.embedder is not None:
            try:
                q_vecs = self.embedder.embed([q_raw])
            except Exception:
                q_vecs = []
            if q_vecs and q_vecs[0]:
                q_vec = list(q_vecs[0])
                vec_limit = max(limit_hint * 4, 60)
                raw_vec_hits = self.graph_store.search_entity_vectors(q_vec, limit=vec_limit)
                if not raw_vec_hits and self.graph_store.raw_count("entity_vectors") == 0:
                    all_ents = [ent for ent, _ in candidates]
                    texts = [
                        self._entity_embedding_text(ent, rec.get("properties") or {})
                        for ent, rec in candidates
                    ]
                    try:
                        ent_vecs = self.embedder.embed(texts)
                        if len(ent_vecs) == len(all_ents):
                            self.graph_store.upsert_entity_vectors(
                                [
                                    (ent.id, list(vec))
                                    for ent, vec in zip(all_ents, ent_vecs, strict=True)
                                    if vec
                                ]
                            )
                            raw_vec_hits = self.graph_store.search_entity_vectors(
                                q_vec, limit=vec_limit
                            )
                    except Exception:
                        raw_vec_hits = []

                is_hash_embedder = type(self.embedder).__name__ == "HashingEmbeddingProvider"
                if is_hash_embedder:
                    min_cosine = 0.22 if has_where else 0.26
                else:
                    min_cosine = 0.20 if has_where else 0.28

                for eid, cos_sim in raw_vec_hits:
                    if eid in cand_ids and cos_sim >= min_cosine:
                        vec_scored.append((eid, cos_sim))
                vec_scored.sort(key=lambda x: -x[1])

        # --- Channel 4: Chunk-Provenance FTS5 & Variant-Folded Chunk Recall ---
        chunk_scores: dict[str, float] = {}
        chunk_doc_map: dict[str, str] = {}
        chunk_folded_text: dict[str, str] = {}

        for cid, cscore in self.fts_index.search(q_raw, top_k=40):
            if cscore >= 0.15:
                chunk_scores[cid] = max(chunk_scores.get(cid, 0.0), cscore)
        if q_folded and q_folded != q_low:
            for cid, cscore in self.fts_index.search(q_folded, top_k=40):
                if cscore >= 0.15:
                    chunk_scores[cid] = max(chunk_scores.get(cid, 0.0), cscore)

        chunk_rows = self.db.fetch_all(
            "SELECT c.id, c.document_id, c.content, d.title "
            "FROM chunks c JOIN documents d ON d.id = c.document_id LIMIT 2000"
        )
        for row in chunk_rows:
            cid = str(row["id"])
            did = str(row["document_id"])
            chunk_doc_map[cid] = did
            folded_body = fold_cjk_variants(f"{row['title']}\n{row['content']}").lower()
            chunk_folded_text[cid] = folded_body

            if q_folded and q_folded in folded_body:
                chunk_scores[cid] = max(chunk_scores.get(cid, 0.0), 1.0)
                continue
            tok_hits = sum(1 for tok in q_tokens if len(tok) >= 2 and tok in folded_body)
            bg_hits = sum(1 for bg in q_bigrams if len(bg) >= 2 and bg in folded_body)
            syn_hits = sum(1 for syn in q_synonyms if len(syn) >= 2 and syn in folded_body)
            combined = tok_hits * 1.2 + bg_hits * 0.7 + min(syn_hits, 4) * 0.8
            if tok_hits >= 1 or bg_hits >= 2 or (syn_hits >= 2 and (tok_hits + bg_hits) >= 1) or (
                has_where and syn_hits >= 1
            ):
                norm_c = min(1.0, combined / max(3.0, float(len(q_bigrams) + len(q_tokens))))
                if norm_c >= 0.18:
                    chunk_scores[cid] = max(chunk_scores.get(cid, 0.0), norm_c)

        provenance_scored: list[tuple[str, float]] = []
        if chunk_scores:
            doc_best_chunk_score: dict[str, float] = {}
            for cid, cscore in chunk_scores.items():
                did = chunk_doc_map.get(cid) or (
                    cid.split(":chunk:", 1)[0] if ":chunk:" in cid else ""
                )
                if did:
                    doc_best_chunk_score[did] = max(doc_best_chunk_score.get(did, 0.0), cscore)

            for ent, _ in candidates:
                best_prov = 0.0
                ent_name_folded = fold_cjk_variants(ent.name).lower()
                ent_aliases_folded = [
                    fold_cjk_variants(a).lower() for a in ent.aliases if len(a.strip()) >= 2
                ]
                for cid in ent.source_chunk_ids:
                    if cid in chunk_scores:
                        c_txt = chunk_folded_text.get(cid, "")
                        mentioned = (
                            len(ent_name_folded) >= 2 and ent_name_folded in c_txt
                        ) or any(a in c_txt for a in ent_aliases_folded)
                        mult = 1.0 if mentioned else 0.75
                        best_prov = max(best_prov, chunk_scores[cid] * mult)

                if best_prov == 0.0:
                    for did in ent.source_doc_ids:
                        if did in doc_best_chunk_score:
                            # Check if entity is mentioned in any matching chunk of that document
                            mentioned_in_hit = False
                            for cid, cscore in chunk_scores.items():
                                if chunk_doc_map.get(cid) == did:
                                    c_txt = chunk_folded_text.get(cid, "")
                                    if (
                                        len(ent_name_folded) >= 2 and ent_name_folded in c_txt
                                    ) or any(a in c_txt for a in ent_aliases_folded):
                                        best_prov = max(best_prov, cscore * 0.9)
                                        mentioned_in_hit = True
                            if not mentioned_in_hit and (
                                has_where or doc_best_chunk_score[did] >= 0.45
                            ):
                                best_prov = max(best_prov, doc_best_chunk_score[did] * 0.5)

                if best_prov > 0.0:
                    provenance_scored.append((ent.id, best_prov))
            provenance_scored.sort(key=lambda x: -x[1])

        # --- Reciprocal Rank Fusion (RRF, k=60) across all 4 channels ---
        entity_level_hits = (
            {eid for eid, _ in lexical_scored}
            | {eid for eid, _ in fts_scored}
            | {eid for eid, _ in vec_scored}
        )
        if entity_level_hits and not has_where:
            # Boost entity-level matches with chunk provenance without dragging in sibling entities
            filtered_provenance = [
                (eid, pscore) for eid, pscore in provenance_scored if eid in entity_level_hits
            ]
        else:
            # Fallback recall rescue when entity fields have 0 direct hits or `where` narrows set
            filtered_provenance = provenance_scored

        rrf_k = 60.0
        rrf_scores: dict[str, float] = {}
        channels: tuple[tuple[list[tuple[str, float]], float], ...] = (
            (lexical_scored, 1.35),
            (fts_scored, 1.0),
            (vec_scored, 1.15),
            (filtered_provenance, 0.95),
        )
        for ranked_list, weight in channels:
            for rank_idx, (eid, _raw) in enumerate(ranked_list, start=1):
                rrf_scores[eid] = rrf_scores.get(eid, 0.0) + (weight / (rrf_k + rank_idx))

        return rrf_scores

    # -- Core ObjectSet Evaluation & Enrichments (shared with Phase 3 `kinetic.py`) --

    def _evaluate_object_set_records(
        self,
        req: ObjectQueryRequest,
        *,
        restrict_ids: set[str] | None = None,
        doc_context: tuple[dict[str, list[str]], dict[str, set[str]], dict[str, str]] | None = None,
        entities: list[EntityInstance] | None = None,
    ) -> list[dict[str, Any]]:
        """Evaluate an unpaginated ObjectQueryRequest with SQL pushdown, period overlay & RRF."""
        doc_to_domains, _, doc_titles = (
            doc_context if doc_context is not None else self._build_domain_maps()
        )
        all_entities = entities if entities is not None else self.graph_store.list_entities()

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_domains = self._expand_domain_filter(
            want_domains, include_subdomains=req.include_subdomains
        )
        want_types = {t.strip().lower() for t in req.object_types if t.strip()}
        object_table_map = {
            t.ontology_name: t.table_name
            for t in self.graph_store.relational.list_object_tables()
        }
        want_ids = {i.strip() for i in req.object_ids if i.strip()}
        if restrict_ids is not None:
            want_ids = (want_ids & restrict_ids) if want_ids else set(restrict_ids)
            if not want_ids:
                return []
        want_docs = {d.strip() for d in req.source_document_ids if d.strip()}
        period_clean = req.period.strip() if req.period and req.period.strip() else None

        # 1. SQL Index Pushdown for `req.where` against `entity_property_facts`
        sql_allowed_ids: set[str] | None = None
        if req.where is not None:
            fact_catalog, all_fact_entity_ids = self._load_fact_index_metadata()
            pushed_ids = self._pushdown_where_to_sql(
                req.where,
                effective_period=period_clean,
                fact_key_catalog=fact_catalog,
                all_fact_entity_ids=all_fact_entity_ids,
            )
            if pushed_ids is not None:
                if period_clean is not None:
                    sql_allowed_ids = pushed_ids
                else:
                    # Union SQL-matched fact entities with legacy entities that have 0 fact rows
                    legacy_ids = {e.id for e in all_entities if e.id not in all_fact_entity_ids}
                    sql_allowed_ids = pushed_ids | legacy_ids

        # Preload facts by entity when `period` is specified
        facts_by_entity: dict[str, list[PropertyFact]] = {}
        if period_clean is not None:
            for fact in self.graph_store.list_property_facts():
                facts_by_entity.setdefault(fact.entity_id, []).append(fact)

        # 2. Structural pre-filtering & period property overlay
        pre_candidates: list[tuple[EntityInstance, dict[str, Any]]] = []
        explicit_ids = {i.strip() for i in req.object_ids if i.strip()}
        for ent in all_entities:
            if restrict_ids is not None and ent.id not in restrict_ids:
                continue
            if explicit_ids and ent.id not in explicit_ids:
                continue
            if sql_allowed_ids is not None and ent.id not in sql_allowed_ids:
                continue
            if want_types and ent.entity_type.lower() not in want_types:
                continue
            if want_docs and not any(d in want_docs for d in ent.source_doc_ids):
                continue

            props_override: dict[str, Any] | None = None
            if period_clean is not None:
                has_period_fact, overlaid = self._overlay_entity_properties_for_period(
                    ent, period_clean, facts_by_entity.get(ent.id, [])
                )
                if not has_period_fact and ent.id not in explicit_ids:
                    continue
                props_override = overlaid

            rec = self._entity_to_record(
                ent,
                doc_to_domains,
                doc_titles,
                properties_override=props_override,
                effective_period=period_clean,
                object_table_map=object_table_map,
            )
            if want_domains and not any(d.lower() in want_domains for d in rec["domains"]):
                continue
            if req.where is not None and not evaluate_where(rec, req.where):
                continue
            pre_candidates.append((ent, rec))

        # 3. 4-Channel Hybrid Query Fusion when `req.query` is non-empty
        q_clean = (req.query or "").strip()
        if q_clean:
            rrf_scores = self._hybrid_rank_entities(
                q_clean,
                pre_candidates,
                semantic=req.semantic,
                has_where=req.where is not None,
                limit_hint=req.page_size,
            )
            records: list[dict[str, Any]] = []
            for ent, rec in pre_candidates:
                if ent.id in rrf_scores:
                    rec["search_score"] = round(rrf_scores[ent.id], 6)
                    records.append(rec)
        else:
            records = [rec for _, rec in pre_candidates]

        # 4. Sorting
        if req.order_by:
            records = _sort_records(records, req.order_by)
        elif q_clean:
            records.sort(
                key=lambda r: (
                    -float(r.get("search_score", 0.0)),
                    -len(r["properties"]),
                    r["name"].lower(),
                )
            )
        else:
            records.sort(key=lambda r: (-len(r["properties"]), r["name"].lower()))

        return records

    def _enrich_object_records(
        self,
        page: list[dict[str, Any]],
        include: list[str],
        *,
        period: str | None,
        entities: list[EntityInstance],
        doc_to_domains: dict[str, list[str]],
    ) -> None:
        """Attach inline enrichments (`links`, `rules`, `constraints`, `facts`, `timeline`)."""
        include_set = {x.strip().lower() for x in include if x and x.strip()}
        if not page or not (
            include_set & {"links", "rules", "constraints", "facts", "timeline"}
        ):
            return

        ent_by_id = {e.id: e for e in entities}
        all_links = self.graph_store.list_links() if "links" in include_set else []
        all_rules = self.graph_store.list_rules() if "rules" in include_set else []
        all_cons = self.graph_store.list_constraints() if "constraints" in include_set else []
        want_facts = bool(include_set & {"facts", "timeline"})
        want_full_timeline = "timeline" in include_set
        period_clean = period.strip() if period and period.strip() else None

        for rec in page:
            eid = rec["id"]
            ename_folded = fold_cjk_variants(normalize_entity_name(rec["name"]))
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
                        fold_cjk_variants(normalize_entity_name(s)) == ename_folded
                        or ename_folded in fold_cjk_variants(normalize_entity_name(s))
                        for s in r.subject_entities
                    )
                ]
            if "constraints" in include_set:
                rec["constraints"] = [
                    c.model_dump(mode="json")
                    for c in all_cons
                    if c.target_entity
                    and (
                        fold_cjk_variants(normalize_entity_name(c.target_entity)) == ename_folded
                        or ename_folded
                        in fold_cjk_variants(normalize_entity_name(c.target_entity))
                    )
                ]
            if want_facts:
                all_ent_facts = self.graph_store.list_property_facts(entity_id=eid)
                rec["periods"] = sorted(
                    {f.effective_period for f in all_ent_facts if f.effective_period}
                )
                shown_facts = (
                    [f for f in all_ent_facts if f.effective_period == period_clean]
                    if (period_clean is not None and not want_full_timeline)
                    else all_ent_facts
                )
                rec["property_facts"] = [f.model_dump(mode="json") for f in shown_facts]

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
        ifaces = (
            self.graph_store.list_interfaces()
            if hasattr(self.graph_store, "list_interfaces")
            else []
        )
        vtypes = (
            self.graph_store.list_value_types()
            if hasattr(self.graph_store, "list_value_types")
            else []
        )
        action_types = self.graph_store.list_action_types()
        functions = self.graph_store.list_functions()
        domain_links = self.graph_store.list_domain_links()
        obj_tables = self.graph_store.relational.list_object_tables()
        lnk_tables = self.graph_store.relational.list_link_tables()
        docs = self.db.list_documents()
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "counts": {
                "documents": len(docs),
                "domains": domains_resp["total_count"],
                "domain_links": len(domain_links),
                "object_types": len(otypes),
                "interfaces": len(ifaces),
                "value_types": len(vtypes),
                "link_types": len(ltypes),
                "action_types": len(action_types),
                "functions": len(functions),
                "object_tables": len(obj_tables),
                "link_tables": len(lnk_tables),
                "objects": len(entities),
                "links": len(links),
                "rules": len(rules),
                "constraints": len(constraints),
            },
            "domains": domains_resp["data"],
        }

    # -- 1. Unified Business Domain Query --

    def query_domains(self, req: DomainQueryRequest | dict[str, Any]) -> dict[str, Any]:
        """Query dynamically discovered BusinessDomains with live object/link/rule counts."""
        if isinstance(req, dict):
            req = DomainQueryRequest.model_validate(req)
        current_rev = self.graph_store.get_ontology_revision()
        effective_offset, snapshot_warning = _resolve_pagination(
            current_rev, req.offset, req.page_token, req.strict_revision
        )

        doc_to_domains, domain_to_docs, doc_titles = self._build_domain_maps()
        domains = self.graph_store.list_domains()
        all_domain_links = self.graph_store.list_domain_links()
        sub_domains_by_parent: dict[str, list[str]] = {}
        links_by_domain: dict[str, list[dict[str, Any]]] = {}
        for dom in domains:
            if dom.parent_api_name:
                lst = sub_domains_by_parent.setdefault(dom.parent_api_name, [])
                if dom.api_name not in lst:
                    lst.append(dom.api_name)
        for dl in all_domain_links:
            dumped_dl = dl.model_dump(mode="json")
            links_by_domain.setdefault(dl.source_domain_api_name, []).append(dumped_dl)
            links_by_domain.setdefault(dl.target_domain_api_name, []).append(dumped_dl)
            if dl.relation_type == "SUB_DOMAIN_OF":
                lst = sub_domains_by_parent.setdefault(dl.target_domain_api_name, [])
                if dl.source_domain_api_name not in lst:
                    lst.append(dl.source_domain_api_name)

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
            # 计算包含全部后代子域在内的子树聚合统计，便于多级域父节点直观展示体量
            desc_api_names = self.graph_store.get_domain_descendants(
                dom.api_name, include_self=True
            )
            sub_docs: set[str] = set()
            sub_otypes: set[str] = set()
            for d_name in desc_api_names:
                sub_docs.update(domain_to_docs.get(d_name, set()))
                sub_otypes.update(obj_types_by_dom.get(d_name, set()))
            for d_obj in domains:
                if d_obj.api_name in desc_api_names:
                    sub_otypes.update(d_obj.object_types)
            desc_low = {d.lower() for d in desc_api_names}
            sub_obj_count = sum(
                1
                for ent in entities
                if any(d.lower() in desc_low for d in self._entity_domains(ent, doc_to_domains))
            )
            sub_link_count = sum(
                1
                for lk in links
                if any(
                    d.lower() in desc_low
                    for eid in (lk.source_entity_id, lk.target_entity_id)
                    if (ent := ent_by_id.get(eid)) is not None
                    for d in self._entity_domains(ent, doc_to_domains)
                )
            )
            sub_rule_count = sum(
                1
                for r in rules
                if any(d.lower() in desc_low for d in doc_to_domains.get(r.document_id, []))
            )
            sub_con_count = sum(
                1
                for c in constraints
                if any(d.lower() in desc_low for d in doc_to_domains.get(c.document_id, []))
            )
            rec: dict[str, Any] = {
                "rid": f"ri.doc-tor.domain.{dom.api_name}",
                "api_name": dom.api_name,
                "display_name": dom.display_name,
                "description": dom.description,
                "parent_api_name": dom.parent_api_name,
                "hierarchy_path": dom.hierarchy_path or dom.display_name,
                "path_api_names": list(dom.path_api_names or [dom.api_name]),
                "level": int(dom.level),
                "sub_domains": sorted(sub_domains_by_parent.get(dom.api_name, [])),
                "domain_links": links_by_domain.get(dom.api_name, []),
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
                "subtree_document_count": len(sub_docs),
                "subtree_object_count": sub_obj_count,
                "subtree_link_count": sub_link_count,
                "subtree_rule_count": sub_rule_count,
                "subtree_constraint_count": sub_con_count,
                "subtree_object_type_count": len(sub_otypes),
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
            want = {d.strip().lower() for d in req.domains if d.strip()}
            want = self._expand_domain_filter(want, include_subdomains=req.include_subdomains)
            records = [r for r in records if r["api_name"].lower() in want]
        if req.parent_domain and req.parent_domain.strip():
            parent_low = req.parent_domain.strip().lower()
            if req.include_subdomains:
                desc_low = {
                    d.lower()
                    for d in self.graph_store.get_domain_descendants(
                        parent_low, include_self=False
                    )
                }
                records = [r for r in records if r["api_name"].lower() in desc_low]
            else:
                direct_children = {
                    c.lower()
                    for p, children in sub_domains_by_parent.items()
                    if p.lower() == parent_low
                    for c in children
                }
                records = [
                    r
                    for r in records
                    if r["parent_api_name"].lower() == parent_low
                    or r["api_name"].lower() in direct_children
                ]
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

        q_clean = (req.query or "").strip()
        if q_clean:
            q_folded, q_tokens, q_bigrams, q_synonyms = _extract_query_features(q_clean)
            matched_domains: list[dict[str, Any]] = []
            for r in records:
                blob = fold_cjk_variants(
                    " ".join(
                        [
                            r["api_name"],
                            r["display_name"],
                            r["hierarchy_path"],
                            r["description"],
                            " ".join(r["keywords"]),
                        ]
                    )
                ).lower()
                score = 0.0
                if q_folded in blob:
                    score = 5.0
                else:
                    hits = (
                        sum(1 for t in q_tokens if len(t) >= 2 and t in blob)
                        + sum(1 for bg in q_bigrams if len(bg) >= 2 and bg in blob)
                        + sum(0.6 for syn in q_synonyms if len(syn) >= 2 and syn in blob)
                    )
                    if hits >= 1.0:
                        score = float(hits)
                if score > 0.0:
                    r["search_score"] = round(score, 4)
                    matched_domains.append(r)
            records = matched_domains

        if req.order_by:
            records = _sort_records(records, req.order_by)
        elif q_clean:
            records.sort(
                key=lambda r: (
                    -float(r.get("search_score", 0.0)),
                    -r["object_count"],
                    -r["document_count"],
                    r["api_name"],
                )
            )
        else:
            records.sort(key=lambda r: (-r["object_count"], -r["document_count"], r["api_name"]))

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        total = len(records)
        page = records[effective_offset : effective_offset + req.page_size]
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
        }
        if snapshot_warning is not None:
            resp["snapshot_warning"] = snapshot_warning
        return resp

    # -- 2. Unified ObjectTypes & LinkTypes Schema Catalog --

    def list_object_types(
        self,
        *,
        domain: str | None = None,
        include_subdomains: bool = True,
        query: str | None = None,
        document_id: str | None = None,
    ) -> list[dict[str, Any]]:
        doc_to_domains, _, _ = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        links = self.graph_store.list_links()
        ent_by_id = {e.id: e for e in entities}

        want_domains: set[str] = set()
        if domain and domain.strip():
            want_domains = self._expand_domain_filter(
                {domain.strip().lower()}, include_subdomains=include_subdomains
            )

        # Filter entities by domain (and descendants when include_subdomains=True)
        if want_domains:
            scoped_entities = [
                e
                for e in entities
                if any(d.lower() in want_domains for d in self._entity_domains(e, doc_to_domains))
            ]
        else:
            scoped_entities = entities

        inst_counts: Counter[str] = Counter(e.entity_type for e in scoped_entities)
        scoped_ids = {e.id for e in scoped_entities}
        out_links: Counter[str] = Counter()
        for lk in links:
            if lk.source_entity_id in scoped_ids and lk.source_entity_id in ent_by_id:
                out_links[ent_by_id[lk.source_entity_id].entity_type] += 1

        clean_doc_id = (document_id or "").strip()
        types: list[OntologyType] = self.graph_store.list_types()
        obj_table_map = {
            t.ontology_name: t.table_name
            for t in self.graph_store.relational.list_object_tables()
        }
        items: list[dict[str, Any]] = []
        for ot in types:
            if clean_doc_id and clean_doc_id not in ot.source_doc_ids:
                continue
            if (
                want_domains
                and not any(d.lower() in want_domains for d in ot.domain_api_names)
                and inst_counts.get(ot.name, 0) == 0
            ):
                continue
            if query and query.strip():
                q = fold_cjk_variants(query.strip()).lower()
                if (
                    q not in fold_cjk_variants(ot.name).lower()
                    and q not in fold_cjk_variants(ot.display_name).lower()
                    and q not in fold_cjk_variants(ot.description).lower()
                    and not any(q in fold_cjk_variants(p.name).lower() for p in ot.properties)
                ):
                    continue
            dumped = ot.model_dump(mode="json")
            dumped["rid"] = f"ri.doc-tor.object-type.{ot.api_name or ot.name}"
            dumped["backing_table"] = obj_table_map.get(ot.name, "")
            dumped["instance_count"] = inst_counts.get(ot.name, 0)
            dumped["outgoing_link_count"] = out_links.get(ot.name, 0)
            items.append(dumped)

        items.sort(key=lambda x: (-x["instance_count"], x["name"]))
        return items

    def list_link_types(
        self,
        *,
        domain: str | None = None,
        include_subdomains: bool = True,
        source_type: str | None = None,
        target_type: str | None = None,
        status: str | None = None,
        document_id: str | None = None,
    ) -> list[dict[str, Any]]:
        doc_to_domains, _, _ = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}
        links = self.graph_store.list_links()

        want_domains: set[str] = set()
        if domain and domain.strip():
            want_domains = self._expand_domain_filter(
                {domain.strip().lower()}, include_subdomains=include_subdomains
            )

        link_counts: Counter[str] = Counter()
        status_dist: dict[str, Counter[str]] = {}
        for lk in links:
            rec = self._link_to_record(lk, ent_by_id, doc_to_domains)
            if want_domains and not any(d.lower() in want_domains for d in rec["domains"]):
                continue
            rel = lk.relation_type.upper()
            link_counts[rel] += 1
            status_dist.setdefault(rel, Counter())[rec["status"]] += 1

        clean_doc_id = (document_id or "").strip()
        stored: list[LinkTypeDefinition] = self.graph_store.list_link_types(
            source_type=source_type, target_type=target_type
        )
        lnk_table_map = {
            t.ontology_name.upper(): t.table_name
            for t in self.graph_store.relational.list_link_tables()
        }
        items: list[dict[str, Any]] = []
        for lt in stored:
            if want_domains and not any(d.lower() in want_domains for d in lt.domain_api_names):
                continue
            if clean_doc_id and clean_doc_id not in lt.source_doc_ids:
                continue
            if status and status.strip().lower() not in [s.lower() for s in lt.allowed_statuses]:
                continue
            dumped = lt.model_dump(mode="json")
            dumped["rid"] = f"ri.doc-tor.link-type.{lt.api_name}"
            dumped["backing_table"] = lnk_table_map.get(lt.api_name.upper(), "")
            dumped["link_count"] = link_counts.get(lt.api_name, 0)
            dumped["status_distribution"] = dict(status_dist.get(lt.api_name, {}))
            items.append(dumped)

        items.sort(key=lambda x: (-x["link_count"], x["api_name"]))
        return items

    # -- 3. Unified Object / Entity Query & Multi-Period Timeline --

    def query_objects(self, req: ObjectQueryRequest | dict[str, Any]) -> dict[str, Any]:
        """Execute a Palantir OSDK-style ObjectSet query with SQL pushdown, RRF & period overlay."""
        if isinstance(req, dict):
            req = ObjectQueryRequest.model_validate(req)
        current_rev = self.graph_store.get_ontology_revision()
        effective_offset, snapshot_warning = _resolve_pagination(
            current_rev, req.offset, req.page_token, req.strict_revision
        )

        doc_context = self._build_domain_maps()
        doc_to_domains, _, _ = doc_context
        entities = self.graph_store.list_entities()
        records = self._evaluate_object_set_records(
            req,
            doc_context=doc_context,
            entities=entities,
        )

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        total = len(records)
        page = records[effective_offset : effective_offset + req.page_size]
        self._enrich_object_records(
            page,
            req.include,
            period=req.period,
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
        }
        if snapshot_warning is not None:
            resp["snapshot_warning"] = snapshot_warning
        return resp

    def get_entity_timeline(
        self,
        entity_id_or_name: str,
        property_key: str | None = None,
    ) -> dict[str, Any]:
        """Return entity metadata, available periods, and multi-period property trajectories."""
        current_rev = self.graph_store.get_ontology_revision()
        doc_to_domains, _, doc_titles = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent = self._resolve_entity_ref(entity_id_or_name, entities)
        if ent is None:
            return {
                "ontology_revision": current_rev,
                "found": False,
                "entity": None,
                "entity_id": None,
                "entity_name": None,
                "periods": [],
                "series": {},
                "trajectories": [],
                "facts": [],
            }

        all_facts = self.graph_store.list_property_facts(entity_id=ent.id)
        if property_key and property_key.strip():
            want_norm = normalize_property_key(property_key)
            want_folded = fold_cjk_variants(want_norm)
            want_metric = _resolve_canonical_metric_any(property_key)
            want_snake = _to_snake_case(property_key, prefix="prop").lower()
            want_is_req = _is_requirement_label(want_folded)

            filtered_facts: list[PropertyFact] = []
            for f in all_facts:
                f_folded = fold_cjk_variants(f.normalized_key)
                if f.normalized_key == want_norm or f_folded == want_folded:
                    filtered_facts.append(f)
                    continue
                same_req = _is_requirement_label(f_folded) == want_is_req
                f_metric = f.canonical_metric or _resolve_canonical_metric_any(f.property_key)
                if same_req and (
                    _to_snake_case(f.property_key, prefix="prop").lower() == want_snake
                    or (want_metric and f_metric == want_metric)
                ):
                    filtered_facts.append(f)
        else:
            filtered_facts = list(all_facts)

        filtered_facts.sort(
            key=lambda f: (
                0 if f.effective_period else 1,
                f.effective_period,
                f.as_of,
                f.created_at.isoformat(),
                f.confidence,
            )
        )

        # Group chronologically ordered facts into trajectories by unified property key
        grouped_points: dict[str, list[PropertyFact]] = {}
        group_display_key: dict[str, str] = {}
        for f in filtered_facts:
            f_folded = fold_cjk_variants(f.normalized_key)
            f_metric = f.canonical_metric or _resolve_canonical_metric_any(f.property_key)
            is_req = _is_requirement_label(f_folded)
            gkey = (
                f"metric:{f_metric}:req={int(is_req)}"
                if (f_metric and not is_req)
                else f"key:{f_folded}"
            )
            grouped_points.setdefault(gkey, []).append(f)
            if f.effective_period or gkey not in group_display_key:
                group_display_key[gkey] = f.property_key

        series_map: dict[str, list[dict[str, Any]]] = {}
        trajectories: list[dict[str, Any]] = []
        for gkey, gfacts in grouped_points.items():
            display_key = group_display_key[gkey]
            points: list[dict[str, Any]] = []
            prev_num: float | None = None
            for f in gfacts:
                delta: float | None = None
                pct_change: float | None = None
                if f.effective_period:
                    if f.num_value is not None and prev_num is not None:
                        delta = round(f.num_value - prev_num, 4)
                        if abs(prev_num) > 1e-9:
                            pct_change = round((delta / abs(prev_num)) * 100.0, 2)
                    if f.num_value is not None:
                        prev_num = f.num_value
                points.append(
                    {
                        "fact_id": f.id,
                        "property_key": f.property_key,
                        "effective_period": f.effective_period,
                        "period": f.effective_period,
                        "as_of": f.as_of,
                        "value": f.value,
                        "text_value": f.text_value,
                        "num_value": f.num_value,
                        "unit": f.unit,
                        "canonical_metric": f.canonical_metric,
                        "confidence": f.confidence,
                        "source_doc_id": f.source_doc_id,
                        "source_chunk_id": f.source_chunk_id,
                        "delta": delta,
                        "pct_change": pct_change,
                    }
                )
            series_map[display_key] = points
            dated_points = [p for p in points if p["effective_period"]]
            dated_nums = [
                p["num_value"] for p in dated_points if p["num_value"] is not None
            ]
            net_delta = (
                round(dated_nums[-1] - dated_nums[0], 4)
                if len(dated_nums) >= 2
                else None
            )
            dated_facts = [f for f in gfacts if f.effective_period]
            latest_fact = dated_facts[-1] if dated_facts else gfacts[-1]
            latest_point = dated_points[-1] if dated_points else (points[-1] if points else None)
            trajectories.append(
                {
                    "property_key": display_key,
                    "canonical_metric": latest_fact.canonical_metric,
                    "unit": latest_fact.unit,
                    "periods": [p["effective_period"] for p in dated_points],
                    "latest_value": latest_point["value"] if latest_point else None,
                    "net_delta": net_delta,
                    "points": points,
                }
            )

        trajectories.sort(key=lambda t: str(t["property_key"]))
        periods = sorted({f.effective_period for f in filtered_facts if f.effective_period})
        return {
            "ontology_revision": current_rev,
            "found": True,
            "entity": self._entity_to_record(ent, doc_to_domains, doc_titles),
            "entity_id": ent.id,
            "entity_name": ent.name,
            "object_type": ent.entity_type,
            "periods": periods,
            "series": series_map,
            "trajectories": trajectories,
            "facts": [f.model_dump(mode="json") for f in filtered_facts],
        }

    # -- 4. Unified Stateful Link Query --

    def query_links(self, req: LinkQueryRequest | dict[str, Any]) -> dict[str, Any]:
        """Execute a unified query across all directed stateful ontology links."""
        if isinstance(req, dict):
            req = LinkQueryRequest.model_validate(req)
        current_rev = self.graph_store.get_ontology_revision()
        effective_offset, snapshot_warning = _resolve_pagination(
            current_rev, req.offset, req.page_token, req.strict_revision
        )

        doc_to_domains, _, _ = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}
        links = self.graph_store.list_links()

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_domains = self._expand_domain_filter(
            want_domains, include_subdomains=req.include_subdomains
        )
        link_table_map = {
            t.ontology_name.upper(): t.table_name
            for t in self.graph_store.relational.list_link_tables()
        }
        want_rels = {r.strip().upper() for r in req.link_types if r.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}
        want_src_types = {t.strip().lower() for t in req.source_object_types if t.strip()}
        want_tgt_types = {t.strip().lower() for t in req.target_object_types if t.strip()}
        want_src_ids = {i.strip() for i in req.source_object_ids if i.strip()}
        want_tgt_ids = {i.strip() for i in req.target_object_ids if i.strip()}
        q_clean = (req.query or "").strip()
        q_folded, q_tokens, q_bigrams, q_synonyms = _extract_query_features(q_clean)
        q_stems = entity_stem_keys(q_clean) if q_clean else set()

        records: list[dict[str, Any]] = []
        for lk in links:
            rec = self._link_to_record(
                lk, ent_by_id, doc_to_domains, link_table_map=link_table_map
            )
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
            if q_clean:
                raw_blob = " ".join(
                    [
                        rec["source_name"],
                        rec["relation_type"],
                        rec["target_name"],
                        rec["status"],
                        rec["condition"],
                        rec["evidence_excerpt"],
                    ]
                )
                folded_blob = fold_cjk_variants(raw_blob).lower()
                src_ent = ent_by_id.get(lk.source_entity_id)
                tgt_ent = ent_by_id.get(lk.target_entity_id)
                endpoint_stems = (
                    entity_stem_keys(rec["source_name"], src_ent.aliases if src_ent else None)
                    | entity_stem_keys(rec["target_name"], tgt_ent.aliases if tgt_ent else None)
                )
                link_score = 0.0
                if q_clean.lower() in raw_blob.lower() or q_folded in folded_blob:
                    link_score = 5.0
                elif q_stems and (q_stems & endpoint_stems):
                    link_score = 4.5
                else:
                    hits = (
                        sum(1 for t in q_tokens if len(t) >= 2 and t in folded_blob)
                        + sum(1 for bg in q_bigrams if len(bg) >= 2 and bg in folded_blob)
                        + sum(0.6 for syn in q_synonyms if len(syn) >= 2 and syn in folded_blob)
                    )
                    if hits >= 1.5:
                        link_score = float(hits)
                if link_score <= 0.0:
                    continue
                rec["search_score"] = round(link_score, 4)
            if req.where and not evaluate_where(rec, req.where):
                continue
            records.append(rec)

        if req.order_by:
            records = _sort_records(records, req.order_by)
        elif q_clean:
            records.sort(
                key=lambda r: (
                    -float(r.get("search_score", 0.0)),
                    r["relation_type"],
                    r["source_name"],
                    r["target_name"],
                )
            )
        else:
            records.sort(key=lambda r: (r["relation_type"], r["source_name"], r["target_name"]))

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        status_counts = dict(Counter(r["status"] for r in records))
        rel_counts = dict(Counter(r["relation_type"] for r in records))
        total = len(records)
        page = records[effective_offset : effective_offset + req.page_size]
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
            "status_counts": status_counts,
            "link_type_counts": rel_counts,
            "data": page,
            "aggregations": aggs,
        }
        if snapshot_warning is not None:
            resp["snapshot_warning"] = snapshot_warning
        return resp

    # -- 5. Palantir SearchAround (Multi-hop ObjectSet Traversal) --

    def search_around(self, req: SearchAroundRequest | dict[str, Any]) -> dict[str, Any]:
        """Traverse 1..N hops from a source ObjectSet along filtered LinkTypes & LinkStatuses."""
        if isinstance(req, dict):
            req = SearchAroundRequest.model_validate(req)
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
                    matched = self._resolve_entity_ref(sid, entities)
                    if matched and matched.id not in seed_ids:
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
        adj: dict[str, list[tuple[str, RelationLink, str]]] = {}
        for lk in links:
            if want_rels and lk.relation_type.upper() not in want_rels:
                continue
            if want_statuses and (lk.status or "active").lower() not in want_statuses:
                continue
            if direction in {"outgoing", "both"}:
                adj.setdefault(lk.source_entity_id, []).append(
                    (lk.target_entity_id, lk, "outgoing")
                )
            if direction in {"incoming", "both"}:
                adj.setdefault(lk.target_entity_id, []).append(
                    (lk.source_entity_id, lk, "incoming")
                )

        # BFS traversal up to req.depth hops
        seed_set = set(seed_ids)
        visited_depth: dict[str, int] = {sid: 0 for sid in seed_ids}
        frontier = list(seed_ids)
        traversed_links_map: dict[str, RelationLink] = {}
        hop_traces: list[dict[str, Any]] = []

        for step in range(1, req.depth + 1):
            next_frontier: list[str] = []
            for curr in frontier:
                for nxt, lk, edge_dir in adj.get(curr, []):
                    traversed_links_map[lk.id] = lk
                    if nxt not in visited_depth:
                        visited_depth[nxt] = step
                        next_frontier.append(nxt)
                        src_e = ent_by_id.get(curr)
                        nxt_e = ent_by_id.get(nxt)
                        link_src_e = ent_by_id.get(lk.source_entity_id)
                        link_tgt_e = ent_by_id.get(lk.target_entity_id)
                        hop_traces.append(
                            {
                                "hop": step,
                                "from_id": curr,
                                "from_name": src_e.name if src_e else curr,
                                "edge_direction": edge_dir,
                                "source_id": lk.source_entity_id,
                                "source_name": (
                                    link_src_e.name if link_src_e else lk.source_entity_id
                                ),
                                "relation_type": lk.relation_type,
                                "status": (lk.status or "active").lower(),
                                "target_id": lk.target_entity_id,
                                "target_name": (
                                    link_tgt_e.name if link_tgt_e else lk.target_entity_id
                                ),
                                "to_id": nxt,
                                "to_name": nxt_e.name if nxt_e else nxt,
                            }
                        )
            frontier = next_frontier
            if not frontier:
                break

        # Build filtered target ObjectSet
        all_target_records: list[dict[str, Any]] = []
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
            all_target_records.append(rec)

        total_target_count = len(all_target_records)
        if want_tgt_types or req.target_where is not None:
            needed_nodes = {rec["id"] for rec in all_target_records}
            pruned_hops: list[dict[str, Any]] = []
            for hop_item in reversed(hop_traces):
                if hop_item["to_id"] in needed_nodes:
                    pruned_hops.append(hop_item)
                    needed_nodes.add(hop_item["from_id"])
            pruned_hops.reverse()
            hop_traces = pruned_hops

        target_records = all_target_records[: req.page_size]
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
            "target_count": total_target_count,
            "traversed_link_count": len(traversed_link_records),
            "source_objects": source_records,
            "target_objects": target_records,
            "traversed_links": traversed_link_records,
            "hops": hop_traces[:200],
        }

    # -- 6. Shortest / Constrained Relationship Path Query --

    def query_paths(self, req: PathQueryRequest | dict[str, Any]) -> dict[str, Any]:
        """Find relationship paths between two objects (by ID or name) in the ontology graph."""
        if isinstance(req, dict):
            req = PathQueryRequest.model_validate(req)
        doc_to_domains, _, doc_titles = self._build_domain_maps()
        entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in entities}

        src_ent = self._resolve_entity_ref(req.source, entities)
        tgt_ent = self._resolve_entity_ref(req.target, entities)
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

    # -- 7. Unified Business Rules & Incremental Cached Constraints Queries --

    def query_rules(self, req: RuleQueryRequest | dict[str, Any]) -> dict[str, Any]:
        """Execute a unified query across extracted ontology rules."""
        if isinstance(req, dict):
            req = RuleQueryRequest.model_validate(req)
        current_rev = self.graph_store.get_ontology_revision()
        effective_offset, snapshot_warning = _resolve_pagination(
            current_rev, req.offset, req.page_token, req.strict_revision
        )

        doc_to_domains, _, doc_titles = self._build_domain_maps()
        rules: list[OntologyRule] = self.graph_store.list_rules()

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_domains = self._expand_domain_filter(
            want_domains, include_subdomains=req.include_subdomains
        )
        want_docs = {d.strip() for d in req.document_ids if d.strip()}
        want_types = {t.strip().lower() for t in req.rule_types if t.strip()}
        want_mods = {m.strip().lower() for m in req.modalities if m.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}
        subj_folded = fold_cjk_variants(req.subject_entity or "").strip().lower()
        subj_anc_folded: set[str] = set()
        if subj_folded:
            ancs_map = self.reasoner.get_type_ancestors_map()
            raw_subj = (req.subject_entity or "").strip()
            for anc in (
                ancs_map.get(raw_subj)
                or ancs_map.get(normalize_entity_name(raw_subj))
                or ()
            ):
                subj_anc_folded.add(fold_cjk_variants(anc).strip().lower())
        q_folded = fold_cjk_variants(req.query or "").strip().lower()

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
            if subj_folded and not any(
                subj_folded in fold_cjk_variants(s).lower()
                or fold_cjk_variants(s).strip().lower() in subj_anc_folded
                for s in r.subject_entities
            ):
                continue
            if q_folded:
                blob = fold_cjk_variants(
                    " ".join(
                        [
                            r.name,
                            r.condition,
                            r.action,
                            r.evidence_excerpt,
                            " ".join(r.subject_entities),
                        ]
                    )
                ).lower()
                if q_folded not in blob:
                    continue
            dumped = r.model_dump(mode="json")
            dumped["rid"] = f"ri.doc-tor.rule.{r.id}"
            dumped["domains"] = doms
            dumped["document_title"] = doc_titles.get(r.document_id, r.document_id)
            records.append(dumped)

        aggs = _compute_aggregations(records, req.aggregations) if req.aggregations else {}
        total = len(records)
        page = records[effective_offset : effective_offset + req.page_size]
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
            "modality_counts": dict(Counter(r["modality"] for r in records)),
            "data": page,
            "aggregations": aggs,
        }
        if snapshot_warning is not None:
            resp["snapshot_warning"] = snapshot_warning
        return resp

    def query_constraints(self, req: ConstraintQueryRequest | dict[str, Any]) -> dict[str, Any]:
        """Query constraints joined with revision-cached ConstraintEvaluator compliance status."""
        if isinstance(req, dict):
            req = ConstraintQueryRequest.model_validate(req)
        current_rev = self.graph_store.get_ontology_revision()
        effective_offset, snapshot_warning = _resolve_pagination(
            current_rev, req.offset, req.page_token, req.strict_revision
        )

        doc_to_domains, _, doc_titles = self._build_domain_maps()
        constraints: list[OntologyConstraint] = self.graph_store.list_constraints()
        type_ancestors = self.reasoner.get_type_ancestors_map()

        check_by_id: dict[str, ConstraintCheckResult] | None = (
            self.graph_store.get_cached_constraint_evaluations(current_rev)
            if constraints
            else {}
        )
        evaluation_cached = check_by_id is not None
        if check_by_id is None:
            entities = self.graph_store.list_entities()
            links = self.graph_store.list_links()
            compliance = self.evaluator.evaluate(
                entities=entities,
                constraints=constraints,
                links=links,
                scope="global",
                title="Unified Constraint Query",
                type_ancestors=type_ancestors,
            )
            check_by_id = {chk.constraint_id: chk for chk in compliance.checks}
            cons_doc_map = {c.id: c.document_id for c in constraints}
            self.graph_store.save_constraint_evaluations(
                current_rev,
                [(cons_doc_map.get(chk.constraint_id, ""), chk) for chk in compliance.checks],
            )

        want_domains = {d.strip().lower() for d in req.domains if d.strip()}
        if req.domain and req.domain.strip():
            want_domains.add(req.domain.strip().lower())
        want_domains = self._expand_domain_filter(
            want_domains, include_subdomains=req.include_subdomains
        )
        want_docs = {d.strip() for d in req.document_ids if d.strip()}
        want_types = {t.strip().lower() for t in req.constraint_types if t.strip()}
        want_sevs = {s.strip().lower() for s in req.severities if s.strip()}
        want_statuses = {s.strip().lower() for s in req.statuses if s.strip()}
        want_eval = {s.strip().lower() for s in req.evaluation_statuses if s.strip()}
        tgt_folded = fold_cjk_variants(req.target_entity or "").strip().lower()
        tgt_anc_folded: set[str] = set()
        if tgt_folded:
            raw_tgt = (req.target_entity or "").strip()
            for anc in (
                type_ancestors.get(raw_tgt)
                or type_ancestors.get(normalize_entity_name(raw_tgt))
                or ()
            ):
                tgt_anc_folded.add(fold_cjk_variants(anc).strip().lower())
        q_folded = fold_cjk_variants(req.query or "").strip().lower()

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
            if tgt_folded:
                c_tgt_folded = fold_cjk_variants(c.target_entity or "").strip().lower()
                if tgt_folded not in c_tgt_folded and c_tgt_folded not in tgt_anc_folded:
                    continue
            if q_folded:
                blob = fold_cjk_variants(
                    " ".join(
                        [
                            c.name,
                            c.target_entity,
                            c.target_property,
                            c.expression,
                            c.evidence_excerpt,
                        ]
                    )
                ).lower()
                if q_folded not in blob:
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
        page = records[effective_offset : effective_offset + req.page_size]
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
            "evaluation_cached": evaluation_cached,
            "evaluation_counts": dict(Counter(r["evaluation_status"] for r in records)),
            "data": page,
            "aggregations": aggs,
        }
        if snapshot_warning is not None:
            resp["snapshot_warning"] = snapshot_warning
        return resp

    # -- 9. Phase 3 Chained ObjectSet Algebraic Pipeline & Kinetic What-If Simulation --

    def query_object_set(
        self, req: ObjectSetPipelineRequest | dict[str, Any]
    ) -> dict[str, Any]:
        """Execute a chained Palantir ObjectSet algebraic & search_around pipeline."""
        from doc_tor.ontology.kinetic import execute_object_set_pipeline

        return execute_object_set_pipeline(self, req)

    def simulate_change(
        self, req: SimulateChangeRequest | dict[str, Any]
    ) -> dict[str, Any]:
        """Run unified Kinetic What-If simulation (existing_object mutation & new_object checks)."""
        from doc_tor.ontology.kinetic import execute_simulate_change

        return execute_simulate_change(self, req)

    # -- 10. Unified Palantir Ontology Schema Inspection, Reasoning & Diagnostics --

    def query_schema(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        object_type: str | None = None,
        interface: str | None = None,
        value_type: str | None = None,
        link_type: str | None = None,
        search: str | None = None,
        query: str | None = None,
        kind: str = "all",
        include_inherited: bool = True,
        include_rules: bool = False,
        include_constraints: bool = False,
    ) -> dict[str, Any]:
        """Inspect the unified Ontology schema (ObjectTypes, Interfaces, ValueTypes, LinkTypes)."""
        return self.reasoner.query_schema(
            domain=domain,
            document_id=document_id,
            object_type=object_type,
            interface=interface,
            value_type=value_type,
            link_type=link_type,
            search=search,
            query=query,
            kind=kind,
            include_inherited=include_inherited,
            include_rules=include_rules,
            include_constraints=include_constraints,
        )

    get_schema = query_schema

    def list_interfaces(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        search: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        """List materialized Ontology Interfaces with extensions and implementing ObjectTypes."""
        return self.reasoner.list_interfaces(
            domain=domain,
            document_id=document_id,
            search=search,
            query=query,
        )

    def list_value_types(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        search: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        """List materialized Ontology ValueTypes with permissible values and bindings."""
        return self.reasoner.list_value_types(
            domain=domain,
            document_id=document_id,
            search=search,
            query=query,
        )

    list_enums = list_value_types

    def list_packages(
        self,
        *,
        document_id: str | None = None,
        domain: str | None = None,
    ) -> dict[str, Any]:
        """List persisted imported LinkML interchange packages with counts and provenance."""
        return self.reasoner.list_packages(document_id=document_id, domain=domain)

    def reason_paths(
        self,
        *,
        source_type: str,
        target_type: str,
        polymorphic: bool = True,
        include_interface_bindings: bool = True,
        include_inheritance: bool | None = None,
        directed: bool = False,
        max_depth: int = 5,
        max_paths: int = 10,
        domain: str | None = None,
    ) -> dict[str, Any]:
        """Reason multi-hop business LinkType paths with polymorphic Interface endpoint matching."""
        return self.reasoner.reason_paths(
            source_type=source_type,
            target_type=target_type,
            polymorphic=polymorphic,
            include_interface_bindings=include_interface_bindings,
            include_inheritance=include_inheritance,
            directed=directed,
            max_depth=max_depth,
            max_paths=max_paths,
            domain=domain,
        )

    reason_schema_paths = reason_paths

    def analyze_type_hierarchy(
        self,
        *,
        object_type: str | None = None,
        interface: str | None = None,
        domain: str | None = None,
    ) -> dict[str, Any]:
        """Analyze ObjectType & Interface contract hierarchy, bindings, and effective schemas."""
        return self.reasoner.analyze_type_hierarchy(
            object_type=object_type,
            interface=interface,
            domain=domain,
        )

    def analyze_impact(
        self,
        *,
        target: str,
        target_kind: str = "auto",
        domain: str | None = None,
        max_depth: int = 3,
    ) -> dict[str, Any]:
        """Compute schema, rule, constraint, and Object blast-radius for an Ontology element."""
        return self.reasoner.analyze_impact(
            target=target,
            target_kind=target_kind,
            domain=domain,
            max_depth=max_depth,
        )

    def reason_validate_candidate(
        self,
        *,
        object_type: str,
        properties: dict[str, Any] | None = None,
        links: list[dict[str, Any]] | None = None,
        domain: str | None = None,
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        """Pre-validate a hypothetical new Object via the unified Kinetic simulation engine."""
        from doc_tor.ontology.kinetic import SimulateChangeRequest

        return self.simulate_change(
            SimulateChangeRequest(
                object_type=object_type,
                properties=dict(properties or {}),
                links=list(links or []),
                domain=domain,
                include_inherited=include_inherited,
            )
        )

    def diagnose_ontology(self, *, domain: str | None = None) -> dict[str, Any]:
        """Run deterministic Palantir Ontology Manager health, coverage, & conflict diagnostics."""
        return self.reasoner.diagnose_ontology(domain=domain)

    # -- 11. 多级业务域层级与 Palantir 实体/关联关系表查询 --

    def get_domain_hierarchy(self) -> dict[str, Any]:
        """返回多级多结果业务域树/有向无环图结构及域间 SUB_DOMAIN_OF / RELATED_DOMAIN 关系。"""
        current_rev = self.graph_store.get_ontology_revision()
        domains = self.graph_store.list_domains()
        links = self.graph_store.list_domain_links()
        dom_by_name = {d.api_name: d for d in domains}
        children_map: dict[str, list[str]] = {}
        has_parent: set[str] = set()

        for d in domains:
            if d.parent_api_name and d.parent_api_name in dom_by_name:
                lst = children_map.setdefault(d.parent_api_name, [])
                if d.api_name not in lst:
                    lst.append(d.api_name)
                has_parent.add(d.api_name)

        for lk in links:
            if (
                lk.relation_type == "SUB_DOMAIN_OF"
                and lk.target_domain_api_name in dom_by_name
            ):
                lst = children_map.setdefault(lk.target_domain_api_name, [])
                if lk.source_domain_api_name not in lst:
                    lst.append(lk.source_domain_api_name)
                has_parent.add(lk.source_domain_api_name)

        roots = sorted(d.api_name for d in domains if d.api_name not in has_parent)
        visited_global: set[str] = set()
        cycles: list[list[str]] = []

        def _build_node(api_name: str, path_stack: list[str]) -> dict[str, Any]:
            dom = dom_by_name[api_name]
            visited_global.add(api_name)
            next_stack = [*path_stack, api_name]
            next_set = set(next_stack)
            children: list[dict[str, Any]] = []
            for c in sorted(children_map.get(api_name, [])):
                if c not in dom_by_name:
                    continue
                if c in next_set:
                    cycle_start = next_stack.index(c)
                    cyc = [*next_stack[cycle_start:], c]
                    if cyc not in cycles:
                        cycles.append(cyc)
                    continue
                children.append(_build_node(c, next_stack))
            return {
                "api_name": dom.api_name,
                "display_name": dom.display_name,
                "hierarchy_path": dom.hierarchy_path or dom.display_name,
                "path_api_names": list(dom.path_api_names or [dom.api_name]),
                "level": int(dom.level),
                "parent_api_name": dom.parent_api_name,
                "children": children,
            }

        tree = [_build_node(r, []) for r in roots]

        # 防御性兜底：若底层数据中存在 SUB_DOMAIN_OF 环路导致部分节点不在无父 roots 中，
        # 仍确定性地纳入层级树并记录 cycles，避免环路节点及其后代在视图中消失
        remaining = sorted(
            (d.api_name for d in domains if d.api_name not in visited_global),
            key=lambda name: (int(dom_by_name[name].level), name),
        )
        cycle_roots: list[str] = []
        for cand in remaining:
            if cand in visited_global:
                continue
            cycle_roots.append(cand)
            node = _build_node(cand, [])
            node["cycle_detected"] = True
            tree.append(node)

        return {
            "ontology_revision": current_rev,
            "total_domains": len(domains),
            "total_links": len(links),
            "roots": roots + cycle_roots,
            "cycles": cycles,
            "tree": tree,
            "links": [lk.model_dump(mode="json") for lk in links],
        }

    def list_relational_tables(self) -> dict[str, Any]:
        """列出所有已物化的 Palantir 实体数据表（obj_*）与关系关联表（lnk_*）目录。"""
        obj_tables = self.graph_store.relational.list_object_tables()
        lnk_tables = self.graph_store.relational.list_link_tables()
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_object_tables": len(obj_tables),
            "total_link_tables": len(lnk_tables),
            "object_tables": [t.model_dump(mode="json") for t in obj_tables],
            "link_tables": [t.model_dump(mode="json") for t in lnk_tables],
        }

    def query_relational_table_rows(
        self,
        table_or_type: str,
        *,
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
    ) -> dict[str, Any]:
        """读取指定 Palantir 实体数据表（obj_*）或关系关联表（lnk_*）中的实例行。"""
        res = self.graph_store.relational.query_table_rows(
            table_or_type,
            limit=limit,
            offset=offset,
            search=search,
        )
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            **res,
        }

    def list_action_types(
        self,
        *,
        domain: str | None = None,
        include_subdomains: bool = True,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        items = self.graph_store.list_action_types(document_id=document_id)
        if domain and domain.strip():
            want_domains = self._expand_domain_filter(
                {domain.strip().lower()}, include_subdomains=include_subdomains
            )
            items = [
                a
                for a in items
                if any(d.lower() in want_domains for d in a.domain_api_names)
            ]
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_count": len(items),
            "data": [a.model_dump(mode="json") for a in items],
        }

    def list_functions(
        self,
        *,
        domain: str | None = None,
        include_subdomains: bool = True,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        items = self.graph_store.list_functions(document_id=document_id)
        if domain and domain.strip():
            want_domains = self._expand_domain_filter(
                {domain.strip().lower()}, include_subdomains=include_subdomains
            )
            items = [
                f
                for f in items
                if any(d.lower() in want_domains for d in f.domain_api_names)
            ]
        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "total_count": len(items),
            "data": [f.model_dump(mode="json") for f in items],
        }


# Canonical alias so both `OntologyQueryEngine` and `OntologyQueryService` work seamlessly
OntologyQueryEngine = OntologyQueryService


def __getattr__(name: str) -> Any:
    if name in {
        "ObjectSetStep",
        "ObjectSetPipelineRequest",
        "SimulateLinkChange",
        "SimulateChangeRequest",
    }:
        from doc_tor.ontology import kinetic

        return getattr(kinetic, name)
    if name in {
        "OntologySchemaReasoner",
        "SchemaQueryRequest",
        "SchemaPathRequest",
        "ImpactAnalysisRequest",
        "CandidateValidationRequest",
    }:
        from doc_tor.ontology import reasoning

        return getattr(reasoning, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
