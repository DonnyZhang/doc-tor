"""LinkML 本体模式校验器与公共标识符工具模块。

负责对从 Google Drive 同步导入的外部 LinkML YAML 模型定义执行结构校验，
并提供已导入包的只读视图模型与规范化辅助函数（不包含本地自动生成 YAML 逻辑）。"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

from pydantic import BaseModel, Field

from doc_tor.ontology.evaluator import _canonical_metric_key, parse_quantity

_LINKML_BUILTIN_TYPES = frozenset(
    {
        "string",
        "integer",
        "boolean",
        "float",
        "double",
        "decimal",
        "time",
        "date",
        "datetime",
        "date_or_datetime",
        "uriorcurie",
        "curie",
        "uri",
        "ncname",
        "objectidentifier",
        "nodeidentifier",
        "jsonpointer",
        "jsonpath",
        "sparqlpath",
    }
)

# Canonical metric -> clean LinkML English slot identifier + optional UCUM unit code
_CANONICAL_SLOT_MAP: dict[str, tuple[str, str | None]] = {
    "cet1": ("cet1_ratio", "%"),
    "tier1": ("tier1_capital_ratio", "%"),
    "total_capital": ("total_capital_ratio", "%"),
    "lcr": ("liquidity_coverage_ratio", "%"),
    "nsfr": ("net_stable_funding_ratio", "%"),
    "leverage": ("leverage_ratio", "%"),
    "ccyb": ("ccyb_requirement", "%"),
    "ecl": ("expected_credit_loss_ratio", "%"),
    "rote": ("return_on_equity", "%"),
    "nim": ("net_interest_margin", "%"),
    "cost_efficiency": ("cost_efficiency_ratio", "%"),
    "sla": ("sla_availability", "%"),
}

# Common Chinese financial / business / technical property names -> readable ASCII slot names
_ZH_SLOT_GLOSSARY: tuple[tuple[str, str], ...] = (
    ("除稅前利潤", "profit_before_tax"),
    ("除税前利润", "profit_before_tax"),
    ("股東應佔利潤", "profit_attributable_to_shareholders"),
    ("股东应占利润", "profit_attributable_to_shareholders"),
    ("成本效益比率", "cost_efficiency_ratio"),
    ("淨利息收益率", "net_interest_margin"),
    ("净利息收益率", "net_interest_margin"),
    ("平均普通股股東權益回報率", "return_on_average_ordinary_equity"),
    ("平均有形股本回報率", "return_on_average_tangible_equity"),
    ("防護緩衝資本", "capital_conservation_buffer"),
    ("逆周期緩衝資本", "countercyclical_capital_buffer"),
    ("吸收虧損能力", "loss_absorbing_capacity"),
    ("單筆金額", "single_transaction_amount"),
    ("单笔金额", "single_transaction_amount"),
    ("訂單狀態", "order_status"),
    ("订单状态", "order_status"),
    ("支付延遲", "payment_latency"),
    ("支付延迟", "payment_latency"),
    ("響應時間", "response_time"),
    ("响应时间", "response_time"),
    ("可用性", "availability"),
    ("狀態", "status"),
    ("状态", "status"),
    ("版本", "version"),
    ("金額", "amount"),
    ("金额", "amount"),
    ("利率", "interest_rate"),
    ("期限", "duration"),
    ("有效期", "validity_period"),
    ("負責人", "owner"),
    ("负责人", "owner"),
    ("部門", "department"),
    ("部门", "department"),
)

_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_INT_RE = re.compile(r"^[+-]?\d+$")
_BOOL_VALUES = frozenset({"true", "false", "yes", "no", "是", "否"})
_ENUM_SPLIT_RE = re.compile(r"[,，、/|;；\s]+")


class LinkMLValidationIssue(BaseModel):
    """LinkML Schema 结构校验的单条诊断信息。"""

    severity: str = "error"  # error | warning
    path: str
    message: str


class LinkMLBuildResult(BaseModel):
    """从本地数据库读取已导入 LinkML 模型包时的结构化视图模型。"""

    schema_id: str
    schema_name: str
    title: str
    yaml_text: str
    schema_dict: dict[str, Any] = Field(default_factory=dict)
    data_instances: list[dict[str, Any]] = Field(default_factory=list)
    data_model: dict[str, Any] = Field(default_factory=dict)
    data_yaml_text: str = ""
    stats: dict[str, int] = Field(default_factory=dict)
    valid: bool = True
    validation_issues: list[LinkMLValidationIssue] = Field(default_factory=list)
    schema_source: str = "imported"


def _short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


def _to_pascal_case(raw: str, fallback: str = "DomainEntity") -> str:
    """Convert an arbitrary class/type name into a valid LinkML UpperCamelCase identifier."""
    norm = unicodedata.normalize("NFKC", raw or "").strip()
    words = _ASCII_WORD_RE.findall(norm)
    if words:
        candidate = "".join(w[0].upper() + w[1:] for w in words if w)
        if candidate and candidate[0].isdigit():
            candidate = f"{fallback}{candidate}"
        return candidate[:48]
    if norm:
        return f"{fallback}_{_short_hash(norm)}"
    return fallback


def _is_meaningful_property_name(raw: str) -> bool:
    """Reject pure-numeric or punctuation-only fragments (e.g. PDF footnote markers '7.')."""
    norm = unicodedata.normalize("NFKC", raw or "").strip()
    if not norm:
        return False
    return any(ch.isalpha() for ch in norm)


def _to_snake_case(raw: str, prefix: str = "prop") -> str:
    """Convert an arbitrary property/relation/schema name into a valid LinkML snake_case NCName."""
    norm = unicodedata.normalize("NFKC", raw or "").strip()
    if not norm:
        return f"{prefix}_value"

    # 1. Canonical regulatory/KPI names first (avoid collapsing qualified sub-metrics)
    lowered = norm.lower()
    qualifiers = ("緩衝", "缓冲", "可用", "特定", "sft", "吸收虧損", "吸收亏损")
    if not any(q in lowered for q in qualifiers):
        canon = _canonical_metric_key(norm)
        if canon and canon in _CANONICAL_SLOT_MAP:
            return _CANONICAL_SLOT_MAP[canon][0]

    # 2. Glossary lookup for common Chinese financial/business/tech attributes
    for zh_term, en_slug in _ZH_SLOT_GLOSSARY:
        if zh_term in norm:
            if len(norm) <= len(zh_term) + 4:
                return en_slug
            return f"{en_slug}_{_short_hash(norm)}"

    # 3. Pure/mostly ASCII names
    # Split camelCase before extracting alphanumeric tokens
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", norm)
    words = _ASCII_WORD_RE.findall(spaced)
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in norm)
    if words and not has_cjk:
        slug = "_".join(w.lower() for w in words)[:48]
        if slug and slug[0].isdigit():
            slug = f"{prefix}_{slug}"
        return slug

    # 4. Mixed CJK + ASCII or pure CJK -> readable deterministic LinkML-safe identifier
    if words:
        head = "_".join(w.lower() for w in words[:3])[:24]
        if head and head[0].isdigit():
            head = f"{prefix}_{head}"
        return f"{head}_{_short_hash(norm)}"
    return f"{prefix}_{_short_hash(norm)}"


def _infer_slot_range_and_unit(values: list[str]) -> tuple[str, str | None, str | None]:
    """Infer LinkML built-in range, UCUM code, and display unit from observed property values."""
    non_empty = [unicodedata.normalize("NFKC", str(v)).strip() for v in values if str(v).strip()]
    if not non_empty:
        return "string", None, None

    if all(v.lower() in _BOOL_VALUES for v in non_empty):
        return "boolean", None, None
    if all(_ISO_DATE_RE.match(v) for v in non_empty):
        return "date", None, None
    if all(_ISO_DATETIME_RE.match(v) for v in non_empty):
        return "datetime", None, None
    if all(_INT_RE.match(v) for v in non_empty):
        return "integer", None, None

    quantities = [parse_quantity(v) for v in non_empty]
    valid_q = [q for q in quantities if q is not None]
    if valid_q and len(valid_q) >= max(1, len(non_empty) // 2):
        # Detect consistent unit across numeric observations
        units = [q.unit for q in valid_q if q.unit]
        unit = units[0] if units else None
        ucum = "%" if unit == "%" else ("ms" if unit == "ms" else ("s" if unit == "s" else None))
        all_int_scalars = all(
            q.unit == "" and abs(q.raw_value - round(q.raw_value)) < 1e-9 for q in valid_q
        )
        return ("integer" if all_int_scalars else "float"), ucum, unit

    return "string", None, None


def _parse_enum_values(raw: str) -> list[str]:
    cleaned = unicodedata.normalize("NFKC", raw).strip().strip("[]()（）{}「」")
    items = [p.strip().strip("\"'`") for p in _ENUM_SPLIT_RE.split(cleaned) if p.strip()]
    seen: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.append(item)
    return seen


def _parse_numeric_bounds(operator: str, raw_value: str) -> tuple[float | None, float | None]:
    """Extract LinkML minimum_value / maximum_value from constraint operator and value."""
    op = operator.strip().lower()
    if op == "between":
        parts = re.split(r"\s*(?:~|～|至|到|and|to|-)\s*", raw_value, maxsplit=1)
        if len(parts) == 2:
            q_lo = parse_quantity(parts[0])
            q_hi = parse_quantity(parts[1])
            if q_lo and q_hi:
                lo, hi = q_lo.raw_value, q_hi.raw_value
                return (min(lo, hi), max(lo, hi))
        return None, None

    q = parse_quantity(raw_value)
    if q is None:
        return None, None
    if op in {">=", ">", "min"}:
        return q.raw_value, None
    if op in {"<=", "<", "max", "within"}:
        return None, q.raw_value
    return None, None


_NCNAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*$")


def validate_linkml_schema(schema_dict: dict[str, Any]) -> list[LinkMLValidationIssue]:
    """Validate structural integrity of a LinkML schema dict against metamodel invariants."""
    issues: list[LinkMLValidationIssue] = []

    for req_field in ("id", "name", "prefixes", "classes"):
        if not schema_dict.get(req_field):
            issues.append(
                LinkMLValidationIssue(
                    path=req_field,
                    message=f"Missing required LinkML top-level field '{req_field}'.",
                )
            )

    schema_name = str(schema_dict.get("name") or "")
    if schema_name and not _NCNAME_RE.match(schema_name):
        issues.append(
            LinkMLValidationIssue(
                path="name",
                message=f"Schema name '{schema_name}' is not a valid LinkML NCName.",
            )
        )

    classes = schema_dict.get("classes") or {}
    slots = schema_dict.get("slots") or {}
    enums = schema_dict.get("enums") or {}
    valid_ranges = _LINKML_BUILTIN_TYPES | set(classes.keys()) | set(enums.keys())

    for slot_name, slot_def in slots.items():
        if not _NCNAME_RE.match(str(slot_name)):
            issues.append(
                LinkMLValidationIssue(
                    path=f"slots.{slot_name}",
                    message=f"Slot identifier '{slot_name}' is not a valid LinkML NCName.",
                )
            )
        rng = str((slot_def or {}).get("range") or schema_dict.get("default_range") or "string")
        if rng not in valid_ranges:
            issues.append(
                LinkMLValidationIssue(
                    path=f"slots.{slot_name}.range",
                    message=f"Slot '{slot_name}' references undefined range '{rng}'.",
                )
            )

    for cls_name, cls_def in classes.items():
        if not _NCNAME_RE.match(str(cls_name)):
            issues.append(
                LinkMLValidationIssue(
                    path=f"classes.{cls_name}",
                    message=f"Class identifier '{cls_name}' is not a valid LinkML NCName.",
                )
            )
        parent = (cls_def or {}).get("is_a")
        if parent and parent not in classes:
            issues.append(
                LinkMLValidationIssue(
                    path=f"classes.{cls_name}.is_a",
                    message=f"Class '{cls_name}' inherits from undefined class '{parent}'.",
                )
            )
        raw_mixins = (cls_def or {}).get("mixins") or []
        mixin_list = [raw_mixins] if isinstance(raw_mixins, str) else list(raw_mixins)
        for mx_name in mixin_list:
            if mx_name and mx_name not in classes:
                issues.append(
                    LinkMLValidationIssue(
                        path=f"classes.{cls_name}.mixins",
                        message=f"Class '{cls_name}' mixes in undefined class '{mx_name}'.",
                    )
                )
        for s_name in (cls_def or {}).get("slots") or []:
            if s_name not in slots:
                issues.append(
                    LinkMLValidationIssue(
                        path=f"classes.{cls_name}.slots",
                        message=f"Class '{cls_name}' references undefined slot '{s_name}'.",
                    )
                )
        for u_name, usage in ((cls_def or {}).get("slot_usage") or {}).items():
            if u_name not in slots:
                issues.append(
                    LinkMLValidationIssue(
                        path=f"classes.{cls_name}.slot_usage.{u_name}",
                        message=f"slot_usage references undefined slot '{u_name}'.",
                    )
                )
            u_rng = (usage or {}).get("range")
            if u_rng and str(u_rng) not in valid_ranges:
                issues.append(
                    LinkMLValidationIssue(
                        path=f"classes.{cls_name}.slot_usage.{u_name}.range",
                        message=f"slot_usage references undefined range '{u_rng}'.",
                    )
                )
            lo = (usage or {}).get("minimum_value")
            hi = (usage or {}).get("maximum_value")
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                issues.append(
                    LinkMLValidationIssue(
                        path=f"classes.{cls_name}.slot_usage.{u_name}",
                        message=f"minimum_value ({lo}) exceeds maximum_value ({hi}).",
                    )
                )

    for enum_name, enum_def in enums.items():
        if not _NCNAME_RE.match(str(enum_name)):
            issues.append(
                LinkMLValidationIssue(
                    path=f"enums.{enum_name}",
                    message=f"Enum identifier '{enum_name}' is not a valid LinkML NCName.",
                )
            )
        if not (enum_def or {}).get("permissible_values"):
            issues.append(
                LinkMLValidationIssue(
                    severity="warning",
                    path=f"enums.{enum_name}",
                    message=f"Enum '{enum_name}' has no permissible_values.",
                )
            )

    return issues
