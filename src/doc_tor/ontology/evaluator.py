"""Ontology Constraint Compliance Evaluator & Unified Guardrail Validation Engine.

Evaluates dissected ``OntologyConstraint`` records against observed ``EntityInstance``
properties (and optional stateful ``RelationLink`` records), computing unit-normalized
safety margins, compliance scores (0-100), and red-line breach/warning alerts.

Also serves as the single source of truth for schema-level property, ``ValueType``,
cardinality, ``LinkType``, and invariant/expression guardrail validation shared by
Kinetic simulation and ontology reasoning.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from doc_tor.models.ontology import (
    ComplianceReport,
    ConstraintCheckResult,
    EntityInstance,
    EvaluationStatus,
    LinkStatus,
    OntologyConstraint,
    RelationLink,
)
from doc_tor.storage.graph import normalize_entity_name, normalize_property_key

_CHINESE_SMALL_NUMS: dict[str, float] = {
    "一": 1.0,
    "二": 2.0,
    "两": 2.0,
    "兩": 2.0,
    "三": 3.0,
    "四": 4.0,
    "五": 5.0,
    "六": 6.0,
    "七": 7.0,
    "八": 8.0,
    "九": 9.0,
    "十": 10.0,
    "十二": 12.0,
    "十八": 18.0,
    "二十四": 24.0,
}

# Unit table: unit_token_lower -> (family, multiplier_to_base, display_label)
_UNIT_SPECS: dict[str, tuple[str, float, str]] = {
    "%": ("ratio", 1.0, "%"),
    "‰": ("ratio", 0.1, "‰"),
    "bps": ("ratio", 0.01, "bps"),
    "個基點": ("ratio", 0.01, "bps"),
    "个基点": ("ratio", 0.01, "bps"),
    "基點": ("ratio", 0.01, "bps"),
    "基点": ("ratio", 0.01, "bps"),
    "ms": ("time", 0.001, "ms"),
    "s": ("time", 1.0, "s"),
    "sec": ("time", 1.0, "s"),
    "second": ("time", 1.0, "s"),
    "seconds": ("time", 1.0, "s"),
    "秒": ("time", 1.0, "秒"),
    "min": ("time", 60.0, "min"),
    "minute": ("time", 60.0, "min"),
    "minutes": ("time", 60.0, "min"),
    "分钟": ("time", 60.0, "分钟"),
    "分鐘": ("time", 60.0, "分鐘"),
    "h": ("time", 3600.0, "h"),
    "hr": ("time", 3600.0, "h"),
    "hour": ("time", 3600.0, "h"),
    "hours": ("time", 3600.0, "h"),
    "小时": ("time", 3600.0, "小时"),
    "小時": ("time", 3600.0, "小時"),
    "d": ("time", 86400.0, "d"),
    "day": ("time", 86400.0, "d"),
    "days": ("time", 86400.0, "d"),
    "天": ("time", 86400.0, "天"),
    "工作日": ("time", 86400.0, "工作日"),
    "个月": ("time", 2592000.0, "个月"),
    "個月": ("time", 2592000.0, "個月"),
    "年": ("time", 31536000.0, "年"),
    "year": ("time", 31536000.0, "year"),
    "years": ("time", 31536000.0, "years"),
    "港元": ("currency_hkd", 1.0, "港元"),
    "hkd": ("currency_hkd", 1.0, "HKD"),
    "萬港元": ("currency_hkd", 1e4, "萬港元"),
    "万港元": ("currency_hkd", 1e4, "万港元"),
    "百萬港元": ("currency_hkd", 1e6, "百萬港元"),
    "百万港元": ("currency_hkd", 1e6, "百万港元"),
    "億港元": ("currency_hkd", 1e8, "億港元"),
    "亿港元": ("currency_hkd", 1e8, "亿港元"),
    "元": ("currency_cny", 1.0, "元"),
    "万元": ("currency_cny", 1e4, "万元"),
    "萬元": ("currency_cny", 1e4, "萬元"),
    "亿元": ("currency_cny", 1e8, "亿元"),
    "億元": ("currency_cny", 1e8, "億元"),
    "万亿元": ("currency_cny", 1e12, "万亿元"),
    "萬億元": ("currency_cny", 1e12, "萬億元"),
    "美元": ("currency_usd", 1.0, "美元"),
    "usd": ("currency_usd", 1.0, "USD"),
    "百萬美元": ("currency_usd", 1e6, "百萬美元"),
    "百万美元": ("currency_usd", 1e6, "百万美元"),
    "億美元": ("currency_usd", 1e8, "億美元"),
    "亿美元": ("currency_usd", 1e8, "亿美元"),
    "bn": ("currency_usd", 1e9, "bn"),
    "次": ("count", 1.0, "次"),
    "位": ("count", 1.0, "位"),
    "个": ("count", 1.0, "个"),
    "個": ("count", 1.0, "個"),
    "条": ("count", 1.0, "条"),
    "條": ("count", 1.0, "條"),
    "qps": ("rate", 1.0, "qps"),
    "tps": ("rate", 1.0, "tps"),
    "req/min": ("rate", 1.0 / 60.0, "req/min"),
    "kb": ("bytes", 1024.0, "KB"),
    "mb": ("bytes", 1024.0**2, "MB"),
    "gb": ("bytes", 1024.0**3, "GB"),
    "tb": ("bytes", 1024.0**4, "TB"),
}

_SORTED_UNIT_PAT = "|".join(
    re.escape(u) for u in sorted(_UNIT_SPECS.keys(), key=len, reverse=True)
)
_QUANTITY_RE = re.compile(
    rf"(?P<num>-?\d+(?:,\d+)*(?:\.\d+)?|{'|'.join(_CHINESE_SMALL_NUMS.keys())})\s*"
    rf"(?P<unit>{_SORTED_UNIT_PAT})?",
    re.IGNORECASE,
)

# Canonical metric alias groups for cross-filing bilingual property matching
_METRIC_ALIAS_GROUPS: dict[str, tuple[str, ...]] = {
    "cet1": (
        "普通股權一級比率",
        "普通股权一级比率",
        "普通股權一級資本比率",
        "普通股权一级资本比率",
        "cet1比率",
        "cet1 capital ratio",
        "cet1",
    ),
    "tier1": (
        "一級比率",
        "一级比率",
        "一級資本比率",
        "一级资本比率",
        "tier 1 ratio",
        "tier 1 capital ratio",
    ),
    "total_capital": (
        "總資本比率",
        "总资本比率",
        "資本充足比率",
        "资本充足比率",
        "total capital ratio",
    ),
    "lcr": (
        "流動性覆蓋比率",
        "流动性覆盖率",
        "流動資金覆蓋比率",
        "liquidity coverage ratio",
        "lcr",
    ),
    "nsfr": (
        "穩定資金淨額比率",
        "稳定资金净额比率",
        "net stable funding ratio",
        "nsfr",
    ),
    "leverage": (
        "槓桿比率",
        "杠杆比率",
        "leverage ratio",
        "lr",
    ),
    "ccyb": (
        "逆周期緩衝資本要求",
        "逆周期缓冲资本要求",
        "司法管轄區逆周期緩衝資本比率",
        "ccyb",
    ),
    "ecl": (
        "預期信貸損失比率",
        "预期信贷损失比率",
        "ecl",
    ),
    "rote": (
        "平均有形股本回報率",
        "平均普通股股東權益回報率",
        "rote",
        "roe",
    ),
    "nim": (
        "淨利息收益率",
        "净利息收益率",
        "nim",
    ),
    "sla": (
        "sla",
        "可用性",
        "availability",
    ),
}

_REQUIREMENT_PROP_CUES = ("最低", "緩衝", "缓冲", "規定", "规定", "要求", "下限", "上限", "minimum")


@dataclass(frozen=True)
class ParsedQuantity:
    """Normalized numeric quantity parsed from free-form Chinese/English text."""

    raw_value: float
    base_value: float
    family: str
    unit: str
    scale: float
    raw: str


def parse_quantity(raw: Any) -> ParsedQuantity | None:
    """Extract the leading numeric value + unit from strings like '135.9%' or '17% [2025:19.1%]'."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return ParsedQuantity(val, val, "scalar", "", 1.0, str(raw))

    text = unicodedata.normalize("NFKC", str(raw)).strip()
    if not text:
        return None
    # Strip trailing historical comparison brackets like "[2025年底為19.1%]" before parsing
    lead = re.split(r"[\[\(（]", text, maxsplit=1)[0].strip() or text
    m = _QUANTITY_RE.search(lead)
    if not m:
        return None
    num_tok = m.group("num")
    if num_tok in _CHINESE_SMALL_NUMS:
        raw_val = _CHINESE_SMALL_NUMS[num_tok]
    else:
        try:
            raw_val = float(num_tok.replace(",", ""))
        except ValueError:
            return None
    unit_tok = (m.group("unit") or "").strip()
    if unit_tok:
        spec = _UNIT_SPECS.get(unit_tok) or _UNIT_SPECS.get(unit_tok.lower())
        if spec:
            fam, scale, disp = spec
            return ParsedQuantity(raw_val, raw_val * scale, fam, disp, scale, text)
    return ParsedQuantity(raw_val, raw_val, "scalar", "", 1.0, text)


def _canonical_metric_key(name: str) -> str:
    norm = normalize_entity_name(unicodedata.normalize("NFKC", name))
    for canonical, aliases in _METRIC_ALIAS_GROUPS.items():
        for alias in aliases:
            a_norm = normalize_entity_name(alias)
            if norm == a_norm or (len(a_norm) >= 3 and a_norm in norm):
                return canonical
    return ""


def _is_requirement_label(label: str) -> bool:
    low = label.lower()
    return any(cue in low for cue in _REQUIREMENT_PROP_CUES)


def _format_margin(margin_in_expected_unit: float, unit: str) -> str:
    sign = "+" if margin_in_expected_unit >= 0 else ""
    if abs(margin_in_expected_unit) >= 100 or margin_in_expected_unit.is_integer():
        num_str = f"{margin_in_expected_unit:.2f}".rstrip("0").rstrip(".")
    else:
        num_str = f"{margin_in_expected_unit:.2f}"
    sep = "" if unit in {"%", "‰", ""} else " "
    return f"{sign}{num_str}{sep}{unit}"


def _score_to_grade(score: float, evaluated: int) -> str:
    if evaluated == 0:
        return "N/A"
    if score >= 90.0:
        return "A"
    if score >= 80.0:
        return "B"
    if score >= 70.0:
        return "C"
    if score >= 60.0:
        return "D"
    return "F"


_MAX_REGEX_PATTERN_LEN = 500
_MAX_REGEX_INPUT_LEN = 4000
_NESTED_QUANTIFIER_RE = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)[+*?{]")


def _safe_regex_search(pattern: str, text: str) -> tuple[bool | None, str]:
    """Safely evaluate regex search with length and catastrophic-backtracking guards."""
    cleaned = (pattern or "").strip()
    if not cleaned:
        return None, "正则表达式为空。"
    if len(cleaned) > _MAX_REGEX_PATTERN_LEN:
        return None, f"正则表达式过长（超过 {_MAX_REGEX_PATTERN_LEN} 字符），已跳过执行。"
    if _NESTED_QUANTIFIER_RE.search(cleaned):
        return None, f"检测到潜在回溯风险的嵌套量词正则 `{cleaned}`，已安全跳过。"
    try:
        compiled = re.compile(cleaned)
    except re.error as exc:
        return None, f"正则表达式 `{cleaned}` 编译失败：{exc}"
    try:
        matched = compiled.search(text[:_MAX_REGEX_INPUT_LEN]) is not None
    except Exception as exc:  # pragma: no cover - defensive runtime guard
        return None, f"正则匹配执行异常：{exc}"
    return matched, ""


class ConstraintEvaluator:
    """Evaluate dissected OntologyConstraints against observed EntityInstance properties."""

    def __init__(self, *, warning_headroom_pct: float = 10.0) -> None:
        self.warning_headroom_pct = max(0.0, warning_headroom_pct)

    def evaluate(
        self,
        *,
        scope: str,
        title: str,
        entities: list[EntityInstance],
        constraints: list[OntologyConstraint],
        links: list[RelationLink] | None = None,
        type_ancestors: dict[str, set[str]] | None = None,
    ) -> ComplianceReport:
        """Evaluate every constraint, compute safety margins, score, and red-line alerts."""
        checks: list[ConstraintCheckResult] = []
        alerts: list[dict[str, Any]] = []
        prohibited_links = [
            lk for lk in (links or []) if lk.status == "prohibited"
        ]

        for cons in constraints:
            check = self._evaluate_one(
                cons,
                entities,
                prohibited_links,
                type_ancestors=type_ancestors,
            )
            checks.append(check)

            if check.status == EvaluationStatus.BREACH.value:
                alerts.append(
                    {
                        "level": "critical",
                        "status": check.status,
                        "severity": check.severity,
                        "entity": check.matched_entity or check.target_entity,
                        "property": check.matched_property or check.target_property,
                        "expression": cons.expression or cons.name,
                        "actual": check.actual_value,
                        "expected": check.expected_value,
                        "margin": check.margin_display,
                        "message": check.explanation,
                    }
                )
            elif check.status == EvaluationStatus.WARNING.value:
                alerts.append(
                    {
                        "level": "warning",
                        "status": check.status,
                        "severity": check.severity,
                        "entity": check.matched_entity or check.target_entity,
                        "property": check.matched_property or check.target_property,
                        "expression": cons.expression or cons.name,
                        "actual": check.actual_value,
                        "expected": check.expected_value,
                        "margin": check.margin_display,
                        "message": check.explanation,
                    }
                )
            elif cons.constraint_type in {"restriction", "prohibition"}:
                alerts.append(
                    {
                        "level": "watch",
                        "status": check.status,
                        "severity": check.severity,
                        "entity": check.matched_entity or check.target_entity,
                        "property": check.target_property,
                        "expression": cons.expression or cons.name,
                        "actual": check.actual_value,
                        "expected": check.expected_value,
                        "margin": "",
                        "message": check.explanation,
                    }
                )

        counts = {
            "total": len(checks),
            "pass": sum(1 for c in checks if c.status == EvaluationStatus.PASS.value),
            "warning": sum(1 for c in checks if c.status == EvaluationStatus.WARNING.value),
            "breach": sum(1 for c in checks if c.status == EvaluationStatus.BREACH.value),
            "missing": sum(1 for c in checks if c.status == EvaluationStatus.MISSING.value),
            "info": sum(1 for c in checks if c.status == EvaluationStatus.INFO.value),
        }
        counts["evaluated"] = counts["pass"] + counts["warning"] + counts["breach"]

        weighted_earned = 0.0
        weighted_total = 0.0
        for c in checks:
            if c.status not in {
                EvaluationStatus.PASS.value,
                EvaluationStatus.WARNING.value,
                EvaluationStatus.BREACH.value,
            }:
                continue
            w = 2.0 if c.severity == "hard" else 1.0
            weighted_total += w
            if c.status == EvaluationStatus.PASS.value:
                weighted_earned += w * 100.0
            elif c.status == EvaluationStatus.WARNING.value:
                weighted_earned += w * 75.0

        score = round(weighted_earned / weighted_total, 1) if weighted_total > 0 else 100.0
        grade = _score_to_grade(score, counts["evaluated"])

        # Per-entity summary rollup
        by_ent: dict[str, dict[str, Any]] = {}
        for c in checks:
            ename = c.matched_entity or c.target_entity or "Unknown"
            entry = by_ent.setdefault(
                ename,
                {"entity": ename, "pass": 0, "warning": 0, "breach": 0, "missing": 0, "info": 0},
            )
            entry[c.status] = entry.get(c.status, 0) + 1

        # Sort alerts: critical -> warning -> watch
        order = {"critical": 0, "warning": 1, "watch": 2}
        alerts.sort(key=lambda a: order.get(a["level"], 9))

        return ComplianceReport(
            scope=scope,
            title=title,
            score=score,
            grade=grade,
            counts=counts,
            checks=checks,
            alerts=alerts,
            entity_summaries=sorted(by_ent.values(), key=lambda x: x["entity"]),
        )

    def _find_observed_property(
        self,
        cons: OntologyConstraint,
        entities: list[EntityInstance],
        *,
        type_ancestors: dict[str, set[str]] | None = None,
    ) -> tuple[EntityInstance | None, str, Any]:
        target_ent_norm = normalize_entity_name(cons.target_entity)
        target_prop_norm = normalize_entity_name(cons.target_property)
        target_canonical = _canonical_metric_key(cons.target_property)
        target_is_req = _is_requirement_label(cons.target_property)

        # Rank entities: matching name/alias -> direct entity_type -> is_a ancestor -> Organization
        def entity_priority(ent: EntityInstance) -> tuple[int, int]:
            names = [
                normalize_entity_name(ent.name),
                *(normalize_entity_name(a) for a in ent.aliases),
            ]
            if target_ent_norm and any(
                n == target_ent_norm or target_ent_norm in n or n in target_ent_norm
                for n in names
                if n
            ):
                return (0, -len(ent.properties))
            ent_type_norm = normalize_entity_name(ent.entity_type)
            if target_ent_norm and ent_type_norm and ent_type_norm == target_ent_norm:
                return (1, -len(ent.properties))
            if target_ent_norm and type_ancestors:
                ancs = type_ancestors.get(ent.entity_type) or type_ancestors.get(ent_type_norm)
                if ancs and any(
                    normalize_entity_name(anc) == target_ent_norm for anc in ancs if anc
                ):
                    return (2, -len(ent.properties))
            if ent.entity_type == "Organization":
                return (3, -len(ent.properties))
            return (4, -len(ent.properties))

        ordered = sorted(
            (e for e in entities if e.properties),
            key=entity_priority,
        )

        # 3-pass property lookup: exact -> canonical alias -> high-overlap fuzzy match
        generic_suffixes = frozenset(
            {
                "比率",
                "比例",
                "金额",
                "金額",
                "数值",
                "數值",
                "值",
                "数量",
                "數量",
                "状态",
                "狀態",
                "rate",
                "ratio",
                "value",
                "amount",
                "status",
            }
        )
        for pass_mode in ("exact", "canonical", "fuzzy"):
            if pass_mode == "fuzzy" and target_canonical:
                # Known canonical metrics must not fall back to unrelated substring matches
                break
            for ent in ordered:
                for pkey, pval in ent.properties.items():
                    if pval is None or str(pval).strip() == "":
                        continue
                    pkey_norm = normalize_entity_name(pkey)
                    if not target_is_req and _is_requirement_label(pkey):
                        continue
                    if pass_mode == "exact" and target_prop_norm and pkey_norm == target_prop_norm:
                        return ent, pkey, pval
                    if (
                        pass_mode == "canonical"
                        and target_canonical
                        and _canonical_metric_key(pkey) == target_canonical
                    ):
                        return ent, pkey, pval
                    if (
                        pass_mode == "fuzzy"
                        and pkey_norm not in generic_suffixes
                        and target_prop_norm not in generic_suffixes
                        and len(target_prop_norm) >= 3
                        and len(pkey_norm) >= 3
                        and (target_prop_norm in pkey_norm or pkey_norm in target_prop_norm)
                    ):
                        shorter = min(len(target_prop_norm), len(pkey_norm))
                        longer = max(len(target_prop_norm), len(pkey_norm))
                        if shorter / longer >= 0.45:
                            return ent, pkey, pval
        return None, "", None

    def _evaluate_one(
        self,
        cons: OntologyConstraint,
        entities: list[EntityInstance],
        prohibited_links: list[RelationLink],
        *,
        type_ancestors: dict[str, set[str]] | None = None,
    ) -> ConstraintCheckResult:
        base_kwargs = {
            "constraint_id": cons.id,
            "constraint_name": cons.name,
            "constraint_type": cons.constraint_type,
            "severity": cons.severity,
            "target_entity": cons.target_entity,
            "target_property": cons.target_property,
            "operator": cons.operator,
            "expected_value": cons.value,
            "evidence_excerpt": cons.evidence_excerpt,
        }

        # Restrictions & prohibitions are red-line watch items
        if cons.constraint_type == "restriction" or cons.operator == "restricted":
            return ConstraintCheckResult(
                **base_kwargs,
                status=EvaluationStatus.INFO.value,
                explanation=f"受限资产/红线监控项：{cons.expression or cons.value}",
            )

        if cons.constraint_type == "prohibition" or cons.operator == "forbidden":
            return ConstraintCheckResult(
                **base_kwargs,
                status=EvaluationStatus.INFO.value,
                explanation=(
                    f"禁止性红线策略（已识别 {len(prohibited_links)} 条 prohibited 关系约束）："
                    f"{cons.value[:100]}"
                ),
            )

        ent, matched_prop, raw_val = self._find_observed_property(
            cons,
            entities,
            type_ancestors=type_ancestors,
        )

        # Required / non-empty check
        if cons.operator == "required" or cons.constraint_type == "required":
            if ent is not None and str(raw_val).strip():
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=str(raw_val),
                    status=EvaluationStatus.PASS.value,
                    explanation=f"必填属性 `{matched_prop}` 已存在且非空。",
                )
            return ConstraintCheckResult(
                **base_kwargs,
                status=EvaluationStatus.MISSING.value,
                explanation=f"文档中未观测到属性 `{cons.target_property}` 的实测值。",
            )

        # Pattern (regex) check
        if cons.constraint_type == "pattern" or cons.operator in {"pattern", "matches", "regex"}:
            if ent is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"未观测到 `{cons.target_property}` 的当前取值，无法校验正则模式。",
                )
            actual_str = str(raw_val).strip()
            matched, err_msg = _safe_regex_search(cons.value, actual_str)
            if matched is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=actual_str,
                    status=EvaluationStatus.INFO.value,
                    explanation=err_msg,
                )
            if matched:
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=actual_str,
                    status=EvaluationStatus.PASS.value,
                    explanation=f"取值 `{actual_str}` 符合正则模式 `/{cons.value}/`。",
                )
            return ConstraintCheckResult(
                **base_kwargs,
                matched_entity=ent.name,
                matched_property=matched_prop,
                actual_value=actual_str,
                status=EvaluationStatus.BREACH.value,
                explanation=f"取值 `{actual_str}` 不符合正则模式 `/{cons.value}/`。",
            )

        # Equality (`==` / `=`) check
        if cons.operator in {"==", "="}:
            if ent is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"未观测到 `{cons.target_property}` 的当前取值。",
                )
            actual_str = str(raw_val).strip()
            exp_q = parse_quantity(cons.value)
            act_q = parse_quantity(raw_val)
            if exp_q is not None and act_q is not None and self._compatible_units(act_q, exp_q):
                act_u = self._to_unit(act_q, exp_q)
                exp_u = exp_q.raw_value
                diff = abs(act_u - exp_u)
                if diff <= 1e-9:
                    return ConstraintCheckResult(
                        **base_kwargs,
                        matched_entity=ent.name,
                        matched_property=matched_prop,
                        actual_value=actual_str,
                        status=EvaluationStatus.PASS.value,
                        margin=0.0,
                        margin_display=_format_margin(0.0, exp_q.unit),
                        explanation=(
                            f"合规通过：`{matched_prop}`={act_u:g}{exp_q.unit} "
                            f"等于目标值 {exp_u:g}{exp_q.unit}。"
                        ),
                    )
                margin_disp = _format_margin(-diff, exp_q.unit)
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=actual_str,
                    status=EvaluationStatus.BREACH.value,
                    margin=round(-diff, 4),
                    margin_display=margin_disp,
                    explanation=(
                        f"触发红线：`{matched_prop}` 实测 {act_u:g}{exp_q.unit} "
                        f"不等于要求值 {exp_u:g}{exp_q.unit}（偏差 {margin_disp}）。"
                    ),
                )
            exp_str = str(cons.value or "").strip()
            is_equal = (
                actual_str.lower() == exp_str.lower()
                or normalize_entity_name(actual_str) == normalize_entity_name(exp_str)
            )
            if is_equal:
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=actual_str,
                    status=EvaluationStatus.PASS.value,
                    explanation=(
                        f"合规通过：`{matched_prop}` 取值 `{actual_str}` 等于 `{exp_str}`。"
                    ),
                )
            return ConstraintCheckResult(
                **base_kwargs,
                matched_entity=ent.name,
                matched_property=matched_prop,
                actual_value=actual_str,
                status=EvaluationStatus.BREACH.value,
                explanation=(
                    f"触发红线：`{matched_prop}` 取值 `{actual_str}` 不等于要求值 `{exp_str}`。"
                ),
            )

        # Enum membership check
        if cons.operator == "in" or cons.constraint_type == "enum":
            if ent is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"未观测到 `{cons.target_property}` 的当前取值。",
                )
            raw_tokens = [tok.strip() for tok in re.split(r"[/、,|，]", cons.value) if tok.strip()]
            allowed = {normalize_entity_name(tok) for tok in raw_tokens}
            allowed_lower = {tok.lower() for tok in raw_tokens}
            actual_str = str(raw_val).strip()
            actual_norm = normalize_entity_name(actual_str)
            if actual_norm in allowed or actual_str.lower() in allowed_lower:
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=actual_str,
                    status=EvaluationStatus.PASS.value,
                    explanation=f"取值 `{actual_str}` 属于允许枚举集合。",
                )
            return ConstraintCheckResult(
                **base_kwargs,
                matched_entity=ent.name,
                matched_property=matched_prop,
                actual_value=actual_str,
                status=EvaluationStatus.BREACH.value,
                explanation=f"取值 `{actual_str}` 不在允许枚举集合 [{cons.value}] 内。",
            )

        # Numeric range ("between") check
        if cons.operator == "between" or cons.constraint_type == "range":
            if ent is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"未找到与 `{cons.target_property}` 对应的观测值用于区间校验。",
                )
            parts = re.split(r"\s*(?:~|至|到|-)\s*", cons.value, maxsplit=1)
            if len(parts) != 2:
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=str(raw_val),
                    status=EvaluationStatus.INFO.value,
                    explanation=f"区间表达式 `{cons.value}` 无法解析为上下界。",
                )
            hi_q = parse_quantity(parts[1])
            lo_q = parse_quantity(parts[0])
            act_q = parse_quantity(raw_val)
            if lo_q is None or hi_q is None or act_q is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=str(raw_val),
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"实测值 `{raw_val}` 无法解析为可比较数值。",
                )
            # Inherit unit from upper bound when lower bound omitted unit (e.g. "8 ~ 32 位")
            if lo_q.family == "scalar" and hi_q.family != "scalar":
                lo_q = ParsedQuantity(
                    lo_q.raw_value,
                    lo_q.raw_value * hi_q.scale,
                    hi_q.family,
                    hi_q.unit,
                    hi_q.scale,
                    lo_q.raw,
                )
            if not self._compatible_units(act_q, hi_q):
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=str(raw_val),
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"单位不兼容：实测 `{act_q.unit}` vs 约束 `{hi_q.unit}`。",
                )
            act_in_unit = self._to_unit(act_q, hi_q)
            lo_in_unit = self._to_unit(lo_q, hi_q)
            hi_in_unit = hi_q.raw_value
            margin = min(act_in_unit - lo_in_unit, hi_in_unit - act_in_unit)
            half_span = max(abs(hi_in_unit - lo_in_unit) / 2.0, 1e-9)
            headroom_pct = round((margin / half_span) * 100.0, 2)
            margin_disp = _format_margin(margin, hi_q.unit)
            if margin < 0:
                status = EvaluationStatus.BREACH.value
                expl = (
                    f"越界预警：`{matched_prop}`={act_in_unit:g}{hi_q.unit} "
                    f"超出区间 [{lo_in_unit:g}, {hi_in_unit:g}]{hi_q.unit}（偏差 {margin_disp}）。"
                )
            elif headroom_pct < self.warning_headroom_pct:
                status = EvaluationStatus.WARNING.value
                expl = (
                    f"临近边界：`{matched_prop}`={act_in_unit:g}{hi_q.unit} "
                    f"位于 [{lo_in_unit:g}, {hi_in_unit:g}]{hi_q.unit} 边缘（余量 {margin_disp}）。"
                )
            else:
                status = EvaluationStatus.PASS.value
                expl = (
                    f"合规通过：`{matched_prop}`={act_in_unit:g}{hi_q.unit} "
                    f"位于 [{lo_in_unit:g}, {hi_in_unit:g}]{hi_q.unit}"
                    f"（安全垫 {margin_disp}）。"
                )
            return ConstraintCheckResult(
                **base_kwargs,
                matched_entity=ent.name,
                matched_property=matched_prop,
                actual_value=str(raw_val),
                status=status,
                margin=round(margin, 4),
                margin_display=margin_disp,
                headroom_pct=headroom_pct,
                explanation=expl,
            )

        # Numeric threshold (<=, <, >=, >, within)
        if cons.operator in {"<=", "<", ">=", ">", "within"}:
            if ent is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"未找到与 `{cons.target_property}` 对应的实测指标。",
                )
            exp_q = parse_quantity(cons.value)
            act_q = parse_quantity(raw_val)
            if exp_q is None or act_q is None:
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=str(raw_val),
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"无法将 `{raw_val}` 与 `{cons.value}` 解析为数值。",
                )
            if not self._compatible_units(act_q, exp_q):
                return ConstraintCheckResult(
                    **base_kwargs,
                    matched_entity=ent.name,
                    matched_property=matched_prop,
                    actual_value=str(raw_val),
                    status=EvaluationStatus.MISSING.value,
                    explanation=f"单位不兼容：实测 `{act_q.unit}` vs 阈值 `{exp_q.unit}`。",
                )
            act_u = self._to_unit(act_q, exp_q)
            exp_u = exp_q.raw_value
            if cons.operator in {">=", ">"}:
                margin = act_u - exp_u
                ok = act_u >= exp_u if cons.operator == ">=" else act_u > exp_u
            else:
                margin = exp_u - act_u
                ok = act_u <= exp_u if cons.operator in {"<=", "within"} else act_u < exp_u

            denom = abs(exp_u) if abs(exp_u) > 1e-9 else 1.0
            headroom_pct = round((margin / denom) * 100.0, 2)
            margin_disp = _format_margin(margin, exp_q.unit)

            if not ok:
                status = EvaluationStatus.BREACH.value
                expl = (
                    f"触发红线：`{matched_prop}` 实测 {act_u:g}{exp_q.unit} "
                    f"违反 {cons.operator} {exp_u:g}{exp_q.unit}（缺口 {margin_disp}）。"
                )
            elif headroom_pct < self.warning_headroom_pct:
                status = EvaluationStatus.WARNING.value
                expl = (
                    f"低安全垫预警：`{matched_prop}`={act_u:g}{exp_q.unit} 虽满足 "
                    f"{cons.operator} {exp_u:g}{exp_q.unit}，"
                    f"但余量仅 {margin_disp} ({headroom_pct:.1f}%)。"
                )
            else:
                status = EvaluationStatus.PASS.value
                expl = (
                    f"合规通过：`{matched_prop}`={act_u:g}{exp_q.unit} 满足 "
                    f"{cons.operator} {exp_u:g}{exp_q.unit}"
                    f"（安全垫 {margin_disp}，余量 +{headroom_pct:.1f}%）。"
                )
            return ConstraintCheckResult(
                **base_kwargs,
                matched_entity=ent.name,
                matched_property=matched_prop,
                actual_value=str(raw_val),
                status=status,
                margin=round(margin, 4),
                margin_display=margin_disp,
                headroom_pct=headroom_pct,
                explanation=expl,
            )

        return ConstraintCheckResult(
            **base_kwargs,
            matched_entity=ent.name if ent else "",
            matched_property=matched_prop,
            actual_value=str(raw_val) if raw_val is not None else "",
            status=EvaluationStatus.INFO.value,
            explanation=f"非数值约束 `{cons.expression or cons.name}` 已记录。",
        )

    @staticmethod
    def _compatible_units(a: ParsedQuantity, b: ParsedQuantity) -> bool:
        if a.family == b.family:
            return True
        return a.family == "scalar" or b.family == "scalar"

    @staticmethod
    def _to_unit(q: ParsedQuantity, target: ParsedQuantity) -> float:
        if q.family == target.family and target.scale > 0:
            return q.base_value / target.scale
        return q.raw_value

    def validate_object_properties(
        self,
        *,
        object_type: str,
        properties: dict[str, Any],
        property_specs: list[dict[str, Any]],
        value_types: dict[str, dict[str, Any]] | None = None,
        ignored_keys: set[str] | frozenset[str] | None = None,
        check_required: bool = True,
        allow_undeclared: bool = False,
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        """Validate Object properties against declared ObjectType & Interface PropertySpecs."""
        violations: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        missing_required_properties: list[str] = []
        checked_properties: list[dict[str, Any]] = []
        checked_violation_keys: set[tuple[str, str]] = set()
        ignored = ignored_keys or frozenset()

        spec_by_name: dict[str, dict[str, Any]] = {str(p["name"]): p for p in property_specs}
        spec_by_norm: dict[str, dict[str, Any]] = {
            normalize_property_key(str(p["name"])): p for p in property_specs
        }
        spec_by_metric: dict[tuple[str, bool], dict[str, Any]] = {}
        for p in property_specs:
            cm = _canonical_metric_key(str(p["name"]))
            if cm:
                spec_by_metric.setdefault((cm, _is_requirement_label(str(p["name"]))), p)

        matched_values: dict[str, Any] = {}
        for raw_k, raw_v in (properties or {}).items():
            key_str = str(raw_k).strip()
            spec = spec_by_name.get(key_str) or spec_by_norm.get(normalize_property_key(key_str))
            if spec is None:
                cm_k = _canonical_metric_key(key_str)
                if cm_k:
                    spec = spec_by_metric.get((cm_k, _is_requirement_label(key_str)))
            if spec is not None:
                matched_values[str(spec["name"])] = raw_v
            elif key_str in ignored:
                continue
            elif property_specs and not allow_undeclared:
                warnings.append(
                    {
                        "code": "undeclared_property",
                        "severity": "warning",
                        "property": key_str,
                        "actual": raw_v,
                        "message": (
                            f"Property '{key_str}' is not declared on ObjectType '{object_type}'"
                            + (" or its implemented Interfaces." if include_inherited else ".")
                        ),
                    }
                )
                checked_properties.append(
                    {
                        "property": key_str,
                        "value": raw_v,
                        "status": "warning",
                        "value_type": None,
                        "inherited_from": None,
                        "issue_codes": ["undeclared_property"],
                    }
                )

        for spec in property_specs:
            pname = str(spec["name"])
            has_val = (
                pname in matched_values
                and matched_values[pname] is not None
                and (
                    not isinstance(matched_values[pname], str)
                    or bool(matched_values[pname].strip())
                )
                and (not isinstance(matched_values[pname], list) or len(matched_values[pname]) > 0)
            )
            if spec.get("required") and not has_val:
                if check_required or pname in matched_values:
                    missing_required_properties.append(pname)
                    checked_violation_keys.add((normalize_property_key(pname), "required"))
                    violations.append(
                        {
                            "code": "missing_required_property",
                            "severity": "hard",
                            "property": pname,
                            "inherited_from": spec.get("inherited_from"),
                            "message": (
                                f"Required property '{pname}' is missing on '{object_type}'."
                            ),
                        }
                    )
                    checked_properties.append(
                        {
                            "property": pname,
                            "value": None,
                            "status": "violation",
                            "value_type": spec.get("value_type_name") or spec.get("value_type"),
                            "inherited_from": spec.get("inherited_from"),
                            "issue_codes": ["missing_required_property"],
                        }
                    )
                continue
            if not has_val:
                continue

            raw_val = matched_values[pname]
            prop_violations: list[dict[str, Any]] = []
            prop_warnings: list[dict[str, Any]] = []
            if isinstance(raw_val, list):
                if not spec.get("multivalued", False):
                    prop_violations.append(
                        {
                            "code": "unexpected_multivalued",
                            "severity": "hard",
                            "property": pname,
                            "actual": raw_val,
                            "message": (
                                f"Property '{pname}' is single-valued but received a list."
                            ),
                        }
                    )
                else:
                    for item_val in raw_val:
                        item_v, item_w = validate_property_value(
                            spec=spec,
                            value=item_val,
                            value_types=value_types,
                            checked_keys=checked_violation_keys,
                        )
                        prop_violations.extend(item_v)
                        prop_warnings.extend(item_w)
            else:
                item_v, item_w = validate_property_value(
                    spec=spec,
                    value=raw_val,
                    value_types=value_types,
                    checked_keys=checked_violation_keys,
                )
                prop_violations.extend(item_v)
                prop_warnings.extend(item_w)

            violations.extend(prop_violations)
            warnings.extend(prop_warnings)
            status = (
                "violation"
                if prop_violations
                else ("warning" if prop_warnings else "pass")
            )
            checked_properties.append(
                {
                    "property": pname,
                    "value": raw_val,
                    "status": status,
                    "value_type": spec.get("value_type_name") or spec.get("value_type"),
                    "inherited_from": spec.get("inherited_from"),
                    "issue_codes": [
                        *(v["code"] for v in prop_violations),
                        *(w["code"] for w in prop_warnings),
                    ],
                }
            )

        return {
            "violations": violations,
            "warnings": warnings,
            "missing_required_properties": missing_required_properties,
            "checked_properties": checked_properties,
            "matched_properties": matched_values,
            "checked_violation_keys": checked_violation_keys,
        }

    def validate_object_links(
        self,
        *,
        object_type: str,
        type_contracts: set[str],
        proposed_links: list[dict[str, Any]],
        link_types: dict[str, dict[str, Any]],
        required_relation_slots: list[dict[str, Any]] | None = None,
        resolve_type_contracts: Callable[[str], set[str]] | None = None,
        relation_property_counts: dict[str, int] | None = None,
        check_required_links: bool = True,
    ) -> dict[str, Any]:
        """Validate proposed links against LinkType endpoint contracts, statuses, & cardinality."""
        violations: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        missing_required_links: list[str] = []
        checked_links: list[dict[str, Any]] = []

        applicable_link_types: list[dict[str, Any]] = []
        for lt in link_types.values():
            out_ok = not lt.get("source_object_types") or bool(
                set(lt["source_object_types"]) & type_contracts
            )
            in_ok = not lt.get("target_object_types") or bool(
                set(lt["target_object_types"]) & type_contracts
            )
            if out_ok or in_ok:
                applicable_link_types.append(
                    {
                        "api_name": lt["api_name"],
                        "property_name": lt.get("property_name") or lt.get("slot_name") or "",
                        "direction": (
                            "both"
                            if (out_ok and in_ok)
                            else ("outgoing" if out_ok else "incoming")
                        ),
                        "source_object_types": list(lt.get("source_object_types") or []),
                        "target_object_types": list(lt.get("target_object_types") or []),
                        "cardinality": lt.get("cardinality") or "MANY_TO_MANY",
                        "allowed_statuses": list(lt.get("allowed_statuses") or []),
                        "required": bool(lt.get("required", False)),
                    }
                )
        applicable_link_types.sort(key=lambda x: x["api_name"])

        outgoing_counts: Counter[str] = Counter(relation_property_counts or {})
        supplied_rel_apis: set[str] = {k for k, v in outgoing_counts.items() if v > 0}

        for lk_idx, raw_lk in enumerate(proposed_links):
            if not isinstance(raw_lk, dict):
                warnings.append(
                    {
                        "code": "malformed_link_entry",
                        "severity": "warning",
                        "property": f"links[{lk_idx}]",
                        "message": f"links[{lk_idx}] must be an object mapping.",
                    }
                )
                continue

            raw_rel = str(
                raw_lk.get("relation_type")
                or raw_lk.get("link_type")
                or raw_lk.get("relation")
                or raw_lk.get("slot")
                or ""
            ).strip()
            if not raw_rel:
                violations.append(
                    {
                        "code": "missing_link_relation_type",
                        "severity": "hard",
                        "property": f"links[{lk_idx}]",
                        "message": f"links[{lk_idx}] is missing 'relation_type' / 'link_type'.",
                    }
                )
                checked_links.append(
                    {
                        "index": lk_idx,
                        "relation_type": "",
                        "direction": str(raw_lk.get("direction") or "outgoing"),
                        "target": str(raw_lk.get("target") or ""),
                        "peer_type": "",
                        "status": str(raw_lk.get("status") or LinkStatus.ACTIVE.value),
                        "result": "violation",
                        "issue_codes": ["missing_link_relation_type"],
                    }
                )
                continue

            rel_api = _normalize_relation_api(raw_rel)
            direction = str(raw_lk.get("direction") or "outgoing").strip().lower()
            lk_status = str(raw_lk.get("status") or LinkStatus.ACTIVE.value).strip().lower()
            raw_peer_type = str(
                raw_lk.get("target_type")
                or raw_lk.get("target_object_type")
                or (
                    raw_lk.get("source_type") or raw_lk.get("source_object_type")
                    if direction == "incoming"
                    else ""
                )
                or ""
            ).strip()
            target_ref = str(raw_lk.get("target") or raw_lk.get("target_entity_id") or "").strip()

            lt = link_types.get(rel_api)
            if lt is None:
                lt = next(
                    (
                        item
                        for item in link_types.values()
                        if (item.get("property_name") or item.get("slot_name") or "").lower()
                        == raw_rel.lower()
                    ),
                    None,
                )
            if lt is None:
                warnings.append(
                    {
                        "code": "unknown_link_type",
                        "severity": "warning",
                        "property": raw_rel,
                        "message": (
                            f"LinkType '{rel_api}' is not registered in the Ontology schema."
                        ),
                    }
                )
                checked_links.append(
                    {
                        "index": lk_idx,
                        "relation_type": rel_api,
                        "direction": direction,
                        "target": target_ref,
                        "peer_type": raw_peer_type,
                        "status": lk_status,
                        "result": "warning",
                        "issue_codes": ["unknown_link_type"],
                    }
                )
                continue

            lk_violations: list[dict[str, Any]] = []
            lk_warnings: list[dict[str, Any]] = []
            supplied_rel_apis.add(lt["api_name"])

            if direction == "outgoing":
                outgoing_counts[lt["api_name"]] += 1
                if lt.get("source_object_types") and not (
                    set(lt["source_object_types"]) & type_contracts
                ):
                    lk_violations.append(
                        {
                            "code": "invalid_link_source_type",
                            "severity": "hard",
                            "property": lt["api_name"],
                            "allowed_source_types": list(lt["source_object_types"]),
                            "message": (
                                f"ObjectType '{object_type}' does not satisfy allowed source "
                                f"contract(s) {lt['source_object_types']} for LinkType "
                                f"'{lt['api_name']}'."
                            ),
                        }
                    )
                if raw_peer_type and lt.get("target_object_types"):
                    peer_contracts = (
                        resolve_type_contracts(raw_peer_type)
                        if resolve_type_contracts is not None
                        else {raw_peer_type}
                    )
                    if not (set(lt["target_object_types"]) & peer_contracts):
                        lk_violations.append(
                            {
                                "code": "invalid_link_target_type",
                                "severity": "hard",
                                "property": lt["api_name"],
                                "target_type": raw_peer_type,
                                "allowed_target_types": list(lt["target_object_types"]),
                                "message": (
                                    f"Target ObjectType '{raw_peer_type}' does not satisfy "
                                    f"allowed target contract(s) {lt['target_object_types']} "
                                    f"for LinkType '{lt['api_name']}'."
                                ),
                            }
                        )
            else:
                if lt.get("target_object_types") and not (
                    set(lt["target_object_types"]) & type_contracts
                ):
                    lk_violations.append(
                        {
                            "code": "invalid_link_target_type",
                            "severity": "hard",
                            "property": lt["api_name"],
                            "allowed_target_types": list(lt["target_object_types"]),
                            "message": (
                                f"ObjectType '{object_type}' does not satisfy allowed target "
                                f"contract(s) {lt['target_object_types']} for incoming LinkType "
                                f"'{lt['api_name']}'."
                            ),
                        }
                    )
                if raw_peer_type and lt.get("source_object_types"):
                    peer_contracts = (
                        resolve_type_contracts(raw_peer_type)
                        if resolve_type_contracts is not None
                        else {raw_peer_type}
                    )
                    if not (set(lt["source_object_types"]) & peer_contracts):
                        lk_violations.append(
                            {
                                "code": "invalid_link_source_type",
                                "severity": "hard",
                                "property": lt["api_name"],
                                "source_type": raw_peer_type,
                                "allowed_source_types": list(lt["source_object_types"]),
                                "message": (
                                    f"Source ObjectType '{raw_peer_type}' does not satisfy "
                                    f"allowed source contract(s) {lt['source_object_types']} "
                                    f"for LinkType '{lt['api_name']}'."
                                ),
                            }
                        )

            if lk_status == LinkStatus.PROHIBITED.value:
                lk_violations.append(
                    {
                        "code": "prohibited_link_status",
                        "severity": "hard",
                        "property": lt["api_name"],
                        "message": f"Proposed link '{lt['api_name']}' carries prohibited status.",
                    }
                )
            elif lt.get("allowed_statuses") and lk_status not in [
                str(s).lower() for s in lt["allowed_statuses"]
            ]:
                lk_warnings.append(
                    {
                        "code": "disallowed_link_status",
                        "severity": "warning",
                        "property": lt["api_name"],
                        "allowed_statuses": list(lt["allowed_statuses"]),
                        "message": (
                            f"Link status '{lk_status}' is not in declared allowed_statuses "
                            f"{lt['allowed_statuses']} for '{lt['api_name']}'."
                        ),
                    }
                )

            violations.extend(lk_violations)
            warnings.extend(lk_warnings)
            checked_links.append(
                {
                    "index": lk_idx,
                    "relation_type": lt["api_name"],
                    "direction": direction,
                    "target": target_ref,
                    "peer_type": raw_peer_type,
                    "status": lk_status,
                    "result": (
                        "violation"
                        if lk_violations
                        else ("warning" if lk_warnings else "pass")
                    ),
                    "issue_codes": [
                        *(v["code"] for v in lk_violations),
                        *(w["code"] for w in lk_warnings),
                    ],
                }
            )

        # Cardinality checks on outgoing links
        for rel_api, cnt in outgoing_counts.items():
            lt = link_types.get(rel_api)
            if lt and lt.get("cardinality") in {"ONE_TO_ONE", "MANY_TO_ONE"} and cnt > 1:
                violations.append(
                    {
                        "code": "cardinality_violation",
                        "severity": "hard",
                        "property": rel_api,
                        "cardinality": lt["cardinality"],
                        "count": cnt,
                        "message": (
                            f"LinkType '{rel_api}' has cardinality {lt['cardinality']} "
                            f"(at most 1 target), but {cnt} outgoing links were provided."
                        ),
                    }
                )

        # Required relation links check
        if check_required_links:
            for rr in required_relation_slots or []:
                rel_api = str(rr.get("relation_type") or "")
                prop_name = str(rr.get("property_name") or rr.get("slot_name") or rel_api)
                if rel_api and rel_api not in supplied_rel_apis:
                    missing_required_links.append(prop_name)
                    violations.append(
                        {
                            "code": "missing_required_link",
                            "severity": "hard",
                            "property": prop_name,
                            "relation_type": rel_api,
                            "target_type": rr.get("target_type") or "",
                            "message": (
                                f"Required link '{prop_name}' "
                                f"(LinkType '{rel_api}' -> '{rr.get('target_type') or ''}') "
                                "is missing."
                            ),
                        }
                    )

        return {
            "violations": violations,
            "warnings": warnings,
            "missing_required_links": missing_required_links,
            "checked_links": checked_links,
            "applicable_link_types": applicable_link_types,
        }

    def evaluate_schema_rules(
        self,
        *,
        schema_rules: list[dict[str, Any]],
        properties: dict[str, Any],
        type_closure_norms: set[str],
        domain: str | None = None,
        already_triggered_names: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Evaluate LinkML schema invariants & preconditions against an object's properties."""
        dom_low = (domain or "").strip().lower()
        triggered_names = set(already_triggered_names or ())
        violations: list[dict[str, Any]] = []
        triggered_rules: list[dict[str, Any]] = []

        for sr in schema_rules:
            sr_cls = str(sr.get("class_name") or "").strip()
            if sr_cls and normalize_entity_name(sr_cls) not in type_closure_norms:
                continue
            if dom_low and sr.get("domains") and dom_low not in [
                str(d).lower() for d in sr["domains"]
            ]:
                continue
            expr = str(sr.get("expression") or "").strip()
            if expr:
                ok_expr, matched_prop, act_val = eval_simple_expression(expr, properties)
                if ok_expr is False:
                    violations.append(
                        {
                            "code": "invariant_violated",
                            "severity": "hard",
                            "property": matched_prop,
                            "expression": expr,
                            "actual": act_val,
                            "message": (
                                f"Ontology invariant '{sr['title']}' violated: "
                                f"expected `{expr}`, got `{matched_prop}={act_val}`."
                            ),
                        }
                    )
            pre = str(sr.get("preconditions") or "").strip()
            if pre:
                pre_ok, matched_prop, act_val = eval_simple_expression(pre, properties)
                if pre_ok is True and sr.get("title") not in triggered_names:
                    title = str(sr.get("title") or "")
                    triggered_names.add(title)
                    entry = {
                        "rule_id": f"schema:{sr.get('schema_name', '')}:{title}",
                        "name": title,
                        "rule_type": sr.get("rule_type") or "business_rule",
                        "modality": sr.get("modality") or "must",
                        "condition": pre,
                        "action": sr.get("postconditions") or sr.get("description") or "",
                        "matched_property": matched_prop,
                        "simulated_value": act_val,
                    }
                    triggered_rules.append(entry)
                    if str(entry["modality"]).lower() == "must_not":
                        violations.append(
                            {
                                "code": "prohibited_rule_triggered",
                                "severity": "hard",
                                "property": matched_prop,
                                "rule_id": entry["rule_id"],
                                "message": (
                                    f"Ontology rule '{entry['name']}' triggered: "
                                    f"{entry['action']}"
                                ),
                            }
                        )
        return violations, triggered_rules


_SIMPLE_EXPR_RE = re.compile(
    r"^\s*(?P<lhs>[A-Za-z_][A-Za-z0-9_.-]*)\s*(?P<op>>=|<=|!=|==|>|<|=)\s*(?P<rhs>.+?)\s*$"
)
_INT_STR_RE = re.compile(r"^[+-]?\d+$")
_BOOL_TRUE = frozenset({"true", "yes", "1", "是"})
_BOOL_FALSE = frozenset({"false", "no", "0", "否"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$"
)


def _normalize_relation_api(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", (raw or "").strip()).strip("_").upper()
    return cleaned or "RELATED_TO"


def eval_simple_expression(expr: str, props: dict[str, Any]) -> tuple[bool | None, str, Any]:
    """Evaluate a simple ``property <op> value`` expression against object properties.

    Returns ``(result_or_None_if_not_evaluable, matched_property, actual_value)``.
    """
    m = _SIMPLE_EXPR_RE.match(expr or "")
    if not m:
        return None, "", None
    lhs = m.group("lhs").strip()
    op = m.group("op").strip()
    rhs = m.group("rhs").strip().strip("'\"`“”‘’")

    lhs_norm = normalize_property_key(lhs)
    matched_key = ""
    actual_val: Any = None
    found = False
    for k, v in (props or {}).items():
        if k == lhs or normalize_property_key(str(k)) == lhs_norm:
            matched_key = str(k)
            actual_val = v
            found = True
            break
    if not found or actual_val is None or str(actual_val).strip() == "":
        return None, "", None

    if op == "=":
        op = "=="

    act_q = parse_quantity(actual_val)
    rhs_q = parse_quantity(rhs)
    if act_q is not None and rhs_q is not None:
        a_num, b_num = act_q.raw_value, rhs_q.raw_value
        if act_q.family == rhs_q.family and rhs_q.scale > 0:
            a_num = act_q.base_value / rhs_q.scale
        if op == ">":
            return a_num > b_num, matched_key, actual_val
        if op == ">=":
            return a_num >= b_num, matched_key, actual_val
        if op == "<":
            return a_num < b_num, matched_key, actual_val
        if op == "<=":
            return a_num <= b_num, matched_key, actual_val
        if op == "==":
            return abs(a_num - b_num) < 1e-9, matched_key, actual_val
        if op == "!=":
            return abs(a_num - b_num) >= 1e-9, matched_key, actual_val

    if op in {"==", "!="}:
        eq = str(actual_val).strip().lower() == rhs.strip().lower()
        return (eq if op == "==" else not eq), matched_key, actual_val

    return None, matched_key, actual_val


def validate_property_value(
    *,
    spec: dict[str, Any],
    value: Any,
    value_types: dict[str, dict[str, Any]] | None = None,
    checked_keys: set[tuple[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate a single property value against type, ValueType, bounds, and regex pattern."""
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    pname = str(spec["name"])
    prop_norm = normalize_property_key(pname)
    raw_vt_name = str(spec.get("value_type_name") or spec.get("enum_name") or "").strip()
    raw_vtype = str(spec.get("value_type") or "string").strip()
    vtype_low = raw_vtype.lower()
    val_str = unicodedata.normalize("NFKC", str(value)).strip()

    # Resolve named ValueType (if referenced by value_type_name / value_type)
    vt_def: dict[str, Any] | None = None
    if value_types:
        if raw_vt_name and raw_vt_name in value_types:
            vt_def = value_types[raw_vt_name]
        elif raw_vtype in value_types:
            vt_def = value_types[raw_vtype]
            raw_vt_name = raw_vtype

    effective_base_type = (
        str(vt_def.get("base_type") or "string").lower() if vt_def is not None else vtype_low
    )

    # 1. Primitive value type check
    numeric_val: float | None = None
    if effective_base_type == "integer":
        if isinstance(value, bool):
            violations.append(
                {
                    "code": "type_mismatch",
                    "severity": "hard",
                    "property": pname,
                    "expected_type": "integer",
                    "actual": value,
                    "message": f"Property '{pname}' expects integer, got boolean {value!r}.",
                }
            )
            return violations, warnings
        if isinstance(value, int):
            numeric_val = float(value)
        elif isinstance(value, float) and value.is_integer():
            numeric_val = value
        elif _INT_STR_RE.match(val_str):
            numeric_val = float(int(val_str))
        else:
            q = parse_quantity(val_str)
            if q is not None and abs(q.raw_value - round(q.raw_value)) < 1e-9:
                numeric_val = q.raw_value
            else:
                violations.append(
                    {
                        "code": "type_mismatch",
                        "severity": "hard",
                        "property": pname,
                        "expected_type": "integer",
                        "actual": value,
                        "message": f"Property '{pname}' expects integer, got {value!r}.",
                    }
                )
                return violations, warnings
    elif effective_base_type in {"float", "double", "decimal"}:
        if isinstance(value, bool):
            violations.append(
                {
                    "code": "type_mismatch",
                    "severity": "hard",
                    "property": pname,
                    "expected_type": "float",
                    "actual": value,
                    "message": f"Property '{pname}' expects float, got boolean {value!r}.",
                }
            )
            return violations, warnings
        q = parse_quantity(value)
        if q is None:
            violations.append(
                {
                    "code": "type_mismatch",
                    "severity": "hard",
                    "property": pname,
                    "expected_type": "float",
                    "actual": value,
                    "message": f"Property '{pname}' expects numeric value, got {value!r}.",
                }
            )
            return violations, warnings
        numeric_val = q.raw_value
    elif effective_base_type == "boolean":
        if not isinstance(value, bool) and val_str.lower() not in (_BOOL_TRUE | _BOOL_FALSE):
            violations.append(
                {
                    "code": "type_mismatch",
                    "severity": "hard",
                    "property": pname,
                    "expected_type": "boolean",
                    "actual": value,
                    "message": f"Property '{pname}' expects boolean, got {value!r}.",
                }
            )
            return violations, warnings
    elif effective_base_type == "date":
        if not _ISO_DATE_RE.match(val_str):
            violations.append(
                {
                    "code": "type_mismatch",
                    "severity": "hard",
                    "property": pname,
                    "expected_type": "date",
                    "actual": value,
                    "message": f"Property '{pname}' expects ISO date (YYYY-MM-DD), got {value!r}.",
                }
            )
            return violations, warnings
    elif effective_base_type == "datetime" and not (
        _ISO_DATETIME_RE.match(val_str) or _ISO_DATE_RE.match(val_str)
    ):
        violations.append(
            {
                "code": "type_mismatch",
                "severity": "hard",
                "property": pname,
                "expected_type": "datetime",
                "actual": value,
                "message": f"Property '{pname}' expects ISO datetime, got {value!r}.",
            }
        )
        return violations, warnings

    # 2. Numeric bounds check
    min_v = spec.get("min_value")
    max_v = spec.get("max_value")
    if (min_v is not None or max_v is not None) and numeric_val is None:
        q = parse_quantity(value)
        if q is not None:
            numeric_val = q.raw_value
    if numeric_val is not None:
        if min_v is not None and numeric_val < float(min_v) - 1e-9:
            if checked_keys is not None:
                checked_keys.add((prop_norm, ">="))
            violations.append(
                {
                    "code": "below_minimum",
                    "severity": "hard",
                    "property": pname,
                    "actual": value,
                    "min_value": min_v,
                    "message": (
                        f"Property '{pname}'={numeric_val:g} is below minimum {min_v:g}."
                    ),
                }
            )
        if max_v is not None and numeric_val > float(max_v) + 1e-9:
            if checked_keys is not None:
                checked_keys.add((prop_norm, "<="))
            violations.append(
                {
                    "code": "above_maximum",
                    "severity": "hard",
                    "property": pname,
                    "actual": value,
                    "max_value": max_v,
                    "message": (
                        f"Property '{pname}'={numeric_val:g} exceeds maximum {max_v:g}."
                    ),
                }
            )

    # 3. ValueType permissible values check
    allowed_vals: list[str] = []
    if vt_def is not None:
        for pv in vt_def.get("permissible_values") or vt_def.get("values") or []:
            if isinstance(pv, dict):
                txt = str(pv.get("value") or pv.get("text") or "").strip()
            else:
                txt = str(pv).strip()
            if txt and txt not in allowed_vals:
                allowed_vals.append(txt)
    for ev in spec.get("permissible_values") or spec.get("enum_values") or []:
        ev_str = str(ev).strip()
        if ev_str and ev_str not in allowed_vals:
            allowed_vals.append(ev_str)

    if allowed_vals:
        allowed_exact = {v.lower() for v in allowed_vals}
        allowed_norm = {normalize_entity_name(v) for v in allowed_vals}
        if (
            val_str.lower() not in allowed_exact
            and normalize_entity_name(val_str) not in allowed_norm
        ):
            if checked_keys is not None:
                checked_keys.add((prop_norm, "in"))
            violations.append(
                {
                    "code": "invalid_value_type",
                    "severity": "hard",
                    "property": pname,
                    "value_type": raw_vt_name,
                    "actual": value,
                    "allowed_values": allowed_vals,
                    "message": (
                        f"Property '{pname}' value {value!r} is not in permissible values "
                        f"{allowed_vals}"
                        + (f" of ValueType '{raw_vt_name}'." if raw_vt_name else ".")
                    ),
                }
            )

    # 4. Regex pattern check
    pat = str(spec.get("pattern") or "").strip()
    if pat:
        matched, err_msg = _safe_regex_search(pat, val_str)
        if matched is False:
            if checked_keys is not None:
                checked_keys.add((prop_norm, "pattern"))
            violations.append(
                {
                    "code": "pattern_mismatch",
                    "severity": "hard",
                    "property": pname,
                    "pattern": pat,
                    "actual": value,
                    "message": (
                        f"Property '{pname}' value {value!r} does not match pattern /{pat}/."
                    ),
                }
            )
        elif matched is None and err_msg:
            warnings.append(
                {
                    "code": "invalid_pattern_definition",
                    "severity": "warning",
                    "property": pname,
                    "pattern": pat,
                    "message": err_msg,
                }
            )

    return violations, warnings


def format_compliance_markdown(report: ComplianceReport) -> str:
    """Render a ComplianceReport into a clean, exportable Markdown scorecard."""
    lines = [
        f"# 本体合规校验与安全垫评估报告：{report.title}",
        "",
        f"- **评估范围**：`{report.scope}`",
        f"- **综合合规得分**：**{report.score:.1f} / 100**（等级：**{report.grade}**）",
        (
            f"- **统计汇总**：总约束 {report.counts.get('total', 0)} 条 | "
            f"可量化评估 {report.counts.get('evaluated', 0)} 条 | "
            f"通过 {report.counts.get('pass', 0)} | "
            f"预警 {report.counts.get('warning', 0)} | "
            f"违约 {report.counts.get('breach', 0)} | "
            f"缺失实测 {report.counts.get('missing', 0)} | "
            f"监控项 {report.counts.get('info', 0)}"
        ),
        "",
    ]
    if report.alerts:
        lines.extend(["## 红线预警与关注清单", ""])
        for idx, alert in enumerate(report.alerts, 1):
            lines.append(
                f"{idx}. **[{alert['level'].upper()}]** `{alert['entity']}.{alert['property']}` — "
                f"{alert['message']}"
            )
        lines.append("")

    lines.extend(
        [
            "## 约束校验明细",
            "",
            "| 状态 | 实体 | 属性 | 规则 | 实测值 | 安全垫余量 | 说明 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for c in report.checks:
        ent = c.matched_entity or c.target_entity or "-"
        prop = c.matched_property or c.target_property or "-"
        rule_txt = f"{c.operator} {c.expected_value}".strip()
        actual = c.actual_value or "-"
        margin = c.margin_display or "-"
        lines.append(
            f"| `{c.status}` | {ent} | {prop} | `{rule_txt}` | "
            f"{actual} | **{margin}** | {c.explanation} |"
        )
    return "\n".join(lines) + "\n"
