"""Multi-period Ontology Diff Engine.

Compares per-document dissected snapshots (entities + properties, stateful links,
business rules, and constraints) across two periods/versions, computing quantitative
property deltas, link status transitions, rule/constraint changes, and downward
risk trend alerts.
"""

from __future__ import annotations

import re
from typing import Any

from doc_tor.models.ontology import (
    ConstraintChange,
    ExtractionResult,
    LinkStateChange,
    OntologyDiffReport,
    PropertyDelta,
    RuleChange,
)
from doc_tor.ontology.evaluator import _canonical_metric_key, parse_quantity
from doc_tor.storage.graph import normalize_entity_name

# Metrics where a material decline should raise a downward risk/prudential alert
_PRUDENTIAL_HIGHER_IS_BETTER = frozenset(
    {"cet1", "tier1", "total_capital", "lcr", "nsfr", "leverage", "rote", "nim", "sla"}
)
_HIGHER_IS_BETTER_KEYWORDS = (
    "回報率",
    "回报率",
    "收益率",
    "利潤",
    "利润",
    "資本",
    "资本",
    "覆蓋",
    "覆盖",
    "槓桿",
    "杠杆",
    "穩定資金",
    "稳定资金",
    "吸收虧損",
    "吸收亏损",
    "sla",
)
# Metrics where an increase is adverse (cost/loss/credit-impairment ratios)
_LOWER_IS_BETTER_KEYWORDS = (
    "成本效益",
    "預期信貸損失",
    "预期信贷损失",
    "信貸損失",
    "信贷损失",
    "佔客戶貸款總額",
    "占客户贷款总额",
    "不良",
    "虧損",
    "亏损",
    "延迟",
    "延遲",
)
_DOC_META_SKIP_KEYS = frozenset({"format", "source", "電話", "电话", "傳真", "传真"})
_PERIOD_SUFFIX_RE = re.compile(
    r"(?:\s*[-–—]?\s*(?:(?:fy|q[1-4]|h[12]|v)\s*\d+(?:\.\d+)*|(?:19|20)\d{2}(?:年[^\s]*)?)).*$",
    re.IGNORECASE,
)


def _fmt_delta(delta: float, unit: str) -> str:
    sign = "+" if delta >= 0 else ""
    num = f"{delta:.2f}".rstrip("0").rstrip(".") if abs(delta) >= 100 else f"{delta:.2f}"
    sep = "" if unit in {"%", "‰", ""} else " "
    return f"{sign}{num}{sep}{unit}"


_SUBMETRIC_QUALIFIERS = ("緩衝", "缓冲", "可用", "特定", "sft", "吸收虧損", "吸收亏损")


def _prop_match_key(raw_key: str) -> str:
    lowered = raw_key.lower()
    if any(q in lowered for q in _SUBMETRIC_QUALIFIERS):
        return f"raw:{normalize_entity_name(raw_key)}"
    canon = _canonical_metric_key(raw_key)
    return f"canon:{canon}" if canon else f"raw:{normalize_entity_name(raw_key)}"


def _entity_match_key(raw_name: str) -> str:
    """Normalize entity names while ignoring trailing period/version tags like '2025年中期業績'."""
    stripped = _PERIOD_SUFFIX_RE.sub("", raw_name).strip()
    candidate = stripped if len(stripped) >= 2 else raw_name
    return normalize_entity_name(candidate)


class OntologyDiffEngine:
    """Compare two isolated ExtractionResult snapshots across periods or revisions."""

    def diff(
        self,
        *,
        base_doc_id: str,
        base_title: str,
        base_result: ExtractionResult,
        target_doc_id: str,
        target_title: str,
        target_result: ExtractionResult,
    ) -> OntologyDiffReport:
        property_deltas, trend_alerts = self._diff_properties(base_result, target_result)
        link_changes, link_alerts = self._diff_links(base_result, target_result)
        rule_changes = self._diff_rules(base_result, target_result)
        constraint_changes = self._diff_constraints(base_result, target_result)
        trend_alerts.extend(link_alerts)

        summary = {
            "properties_changed": sum(1 for d in property_deltas if d.change_type == "changed"),
            "properties_added": sum(1 for d in property_deltas if d.change_type == "added"),
            "properties_removed": sum(1 for d in property_deltas if d.change_type == "removed"),
            "links_status_changed": sum(
                1 for lc in link_changes if lc.change_type == "status_changed"
            ),
            "links_added": sum(1 for lc in link_changes if lc.change_type == "added"),
            "links_removed": sum(1 for lc in link_changes if lc.change_type == "removed"),
            "rules_added": sum(1 for rc in rule_changes if rc.change_type == "added"),
            "rules_removed": sum(1 for rc in rule_changes if rc.change_type == "removed"),
            "constraints_modified": sum(
                1 for cc in constraint_changes if cc.change_type == "modified"
            ),
            "constraints_added": sum(1 for cc in constraint_changes if cc.change_type == "added"),
            "constraints_removed": sum(
                1 for cc in constraint_changes if cc.change_type == "removed"
            ),
            "trend_alerts": len(trend_alerts),
        }

        return OntologyDiffReport(
            base_document_id=base_doc_id,
            base_title=base_title,
            target_document_id=target_doc_id,
            target_title=target_title,
            summary=summary,
            property_deltas=property_deltas,
            link_changes=link_changes,
            rule_changes=rule_changes,
            constraint_changes=constraint_changes,
            trend_alerts=trend_alerts,
        )

    @staticmethod
    def _extract_doc_quant_props(result: ExtractionResult) -> dict[str, tuple[str, str]]:
        """Collect quantitative KPI properties attached to Document-level entities."""
        out: dict[str, tuple[str, str]] = {}
        for ent in result.entities:
            if ent.entity_type != "Document":
                continue
            for k, v in ent.properties.items():
                if k in _DOC_META_SKIP_KEYS or k.startswith("表"):
                    continue
                sval = str(v).strip()
                if not sval or len(sval) > 64:
                    continue
                if parse_quantity(sval) is None:
                    continue
                mk = _prop_match_key(k)
                # Prefer longer/more descriptive key name if canonical key collides (e.g. LCR)
                if mk not in out or len(k) > len(out[mk][0]):
                    out[mk] = (k, sval)
        return out

    def _diff_properties(
        self,
        base_result: ExtractionResult,
        target_result: ExtractionResult,
    ) -> tuple[list[PropertyDelta], list[dict[str, Any]]]:
        base_ents = {
            _entity_match_key(e.name): e
            for e in base_result.entities
            if e.entity_type != "Document" and e.properties
        }
        target_ents = {
            _entity_match_key(e.name): e
            for e in target_result.entities
            if e.entity_type != "Document" and e.properties
        }
        all_ent_keys = sorted(set(base_ents) | set(target_ents))
        deltas: list[PropertyDelta] = []
        alerts: list[dict[str, Any]] = []

        entity_pairs: list[tuple[str, dict[str, tuple[str, str]], dict[str, tuple[str, str]]]] = []
        for ekey in all_ent_keys:
            b_ent = base_ents.get(ekey)
            t_ent = target_ents.get(ekey)
            raw_name = (t_ent or b_ent).name  # type: ignore[union-attr]
            if b_ent and t_ent and b_ent.name != t_ent.name:
                stripped = _PERIOD_SUFFIX_RE.sub("", raw_name).strip()
                ent_name = stripped if len(stripped) >= 2 else raw_name
            else:
                ent_name = raw_name
            b_props = (
                {_prop_match_key(k): (k, str(v)) for k, v in b_ent.properties.items()}
                if b_ent
                else {}
            )
            t_props = (
                {_prop_match_key(k): (k, str(v)) for k, v in t_ent.properties.items()}
                if t_ent
                else {}
            )
            entity_pairs.append((ent_name, b_props, t_props))

        # Also compare aligned Document-level quantitative KPIs (e.g., Pillar 3 KM1 tables)
        b_doc_props = self._extract_doc_quant_props(base_result)
        t_doc_props = self._extract_doc_quant_props(target_result)
        if b_doc_props or t_doc_props:
            entity_pairs.append(("文档关键指标", b_doc_props, t_doc_props))

        for ent_name, b_props, t_props in entity_pairs:
            for pk in sorted(set(b_props) | set(t_props)):
                if pk in b_props and pk not in t_props:
                    orig_k, b_val = b_props[pk]
                    deltas.append(
                        PropertyDelta(
                            entity_name=ent_name,
                            property_key=orig_k,
                            change_type="removed",
                            base_value=b_val,
                        )
                    )
                    continue
                if pk in t_props and pk not in b_props:
                    orig_k, t_val = t_props[pk]
                    deltas.append(
                        PropertyDelta(
                            entity_name=ent_name,
                            property_key=orig_k,
                            change_type="added",
                            target_value=t_val,
                        )
                    )
                    continue

                b_key, b_val = b_props[pk]
                t_key, t_val = t_props[pk]
                if b_val.strip() == t_val.strip():
                    continue

                b_q = parse_quantity(b_val)
                t_q = parse_quantity(t_val)
                num_delta: float | None = None
                delta_disp = ""
                pct_change: float | None = None
                trend = ""
                alert_msg = ""

                if (
                    b_q
                    and t_q
                    and (b_q.family == t_q.family or "scalar" in {b_q.family, t_q.family})
                ):
                    scale = t_q.scale if t_q.scale > 0 else 1.0
                    b_norm = b_q.base_value / scale if b_q.family == t_q.family else b_q.raw_value
                    t_norm = t_q.raw_value
                    num_delta = round(t_norm - b_norm, 4)
                    if abs(num_delta) < 1e-9:
                        trend = "flat"
                        continue
                    trend = "up" if num_delta > 0 else "down"
                    delta_disp = _fmt_delta(num_delta, t_q.unit)
                    if abs(b_norm) > 1e-9:
                        pct_change = round((num_delta / abs(b_norm)) * 100.0, 2)

                    canon = _canonical_metric_key(t_key)
                    metric_context = f"{ent_name} {t_key}"
                    is_lower_better = any(k in metric_context for k in _LOWER_IS_BETTER_KEYWORDS)
                    is_higher_better = (
                        canon in _PRUDENTIAL_HIGHER_IS_BETTER
                        or (
                            not is_lower_better
                            and any(k in metric_context for k in _HIGHER_IS_BETTER_KEYWORDS)
                        )
                    )
                    if is_higher_better and trend == "down" and (
                        (pct_change is not None and pct_change <= -5.0)
                        or (t_q.unit == "%" and num_delta <= -0.5)
                    ):
                        alert_msg = (
                            f"下行预警：`{ent_name}.{t_key}` 由 {b_norm:g}{t_q.unit} "
                            f"下降至 {t_norm:g}{t_q.unit}（变化 {delta_disp}"
                            + (f"，{pct_change:+.1f}%" if pct_change is not None else "")
                            + "）"
                        )
                    elif is_lower_better and trend == "up" and (
                        (pct_change is not None and pct_change >= 10.0)
                        or (t_q.unit == "%" and num_delta >= 0.5)
                    ):
                        alert_msg = (
                            f"风险上升预警：`{ent_name}.{t_key}` 由 {b_norm:g}{t_q.unit} "
                            f"上升至 {t_norm:g}{t_q.unit}（变化 {delta_disp}）"
                        )

                    if alert_msg:
                        alerts.append(
                            {
                                "level": "warning",
                                "category": "property_trend",
                                "entity": ent_name,
                                "property": t_key,
                                "delta": delta_disp,
                                "message": alert_msg,
                            }
                        )

                deltas.append(
                    PropertyDelta(
                        entity_name=ent_name,
                        property_key=t_key or b_key,
                        change_type="changed",
                        base_value=b_val,
                        target_value=t_val,
                        numeric_delta=num_delta,
                        delta_display=delta_disp,
                        pct_change=pct_change,
                        trend=trend,
                        alert=alert_msg,
                    )
                )

        # Put numeric changed items first so key KPI movements surface immediately
        order = {"changed": 0, "added": 1, "removed": 2}
        deltas.sort(key=lambda d: (order.get(d.change_type, 9), 0 if d.alert else 1, d.entity_name))
        return deltas, alerts

    def _diff_links(
        self,
        base_result: ExtractionResult,
        target_result: ExtractionResult,
    ) -> tuple[list[LinkStateChange], list[dict[str, Any]]]:
        b_names = {e.id: e.name for e in base_result.entities}
        t_names = {e.id: e.name for e in target_result.entities}

        def build_map(
            res: ExtractionResult, names: dict[str, str]
        ) -> dict[tuple[str, str, str], Any]:
            out: dict[tuple[str, str, str], Any] = {}
            for lk in res.links:
                src = names.get(lk.source_entity_id, lk.source_entity_id)
                tgt = names.get(lk.target_entity_id, lk.target_entity_id)
                sig = (
                    normalize_entity_name(src),
                    lk.relation_type,
                    normalize_entity_name(tgt),
                )
                out[sig] = (src, lk.relation_type, tgt, lk)
            return out

        b_map = build_map(base_result, b_names)
        t_map = build_map(target_result, t_names)
        changes: list[LinkStateChange] = []
        alerts: list[dict[str, Any]] = []

        for sig in sorted(set(b_map) | set(t_map)):
            if sig in b_map and sig not in t_map:
                src, rel, tgt, lk = b_map[sig]
                changes.append(
                    LinkStateChange(
                        source=src,
                        relation_type=rel,
                        target=tgt,
                        change_type="removed",
                        base_status=lk.status,
                        base_condition=lk.condition,
                    )
                )
            elif sig in t_map and sig not in b_map:
                src, rel, tgt, lk = t_map[sig]
                changes.append(
                    LinkStateChange(
                        source=src,
                        relation_type=rel,
                        target=tgt,
                        change_type="added",
                        target_status=lk.status,
                        target_condition=lk.condition,
                    )
                )
            else:
                _, _, _, b_lk = b_map[sig]
                src, rel, tgt, t_lk = t_map[sig]
                if b_lk.status != t_lk.status or b_lk.condition != t_lk.condition:
                    changes.append(
                        LinkStateChange(
                            source=src,
                            relation_type=rel,
                            target=tgt,
                            change_type="status_changed",
                            base_status=b_lk.status,
                            target_status=t_lk.status,
                            base_condition=b_lk.condition,
                            target_condition=t_lk.condition,
                        )
                    )
                    alerts.append(
                        {
                            "level": "warning",
                            "category": "link_transition",
                            "entity": src,
                            "property": rel,
                            "delta": f"{b_lk.status} -> {t_lk.status}",
                            "message": (
                                f"关系状态跃迁：`{src}` --[{rel}]--> `{tgt}` "
                                f"由 `{b_lk.status}` 变更为 `{t_lk.status}`"
                            ),
                        }
                    )
        return changes, alerts

    def _diff_rules(
        self,
        base_result: ExtractionResult,
        target_result: ExtractionResult,
    ) -> list[RuleChange]:
        b_map = {
            normalize_entity_name(f"{r.condition}|{r.action}")[:100]: r
            for r in base_result.rules
        }
        t_map = {
            normalize_entity_name(f"{r.condition}|{r.action}")[:100]: r
            for r in target_result.rules
        }
        changes: list[RuleChange] = []
        for key in sorted(set(t_map) - set(b_map)):
            r = t_map[key]
            changes.append(
                RuleChange(
                    change_type="added",
                    name=r.name,
                    rule_type=r.rule_type,
                    modality=r.modality,
                    target_summary=(
                        f"IF ({r.condition}) => {r.action}" if r.condition else r.action
                    ),
                )
            )
        for key in sorted(set(b_map) - set(t_map)):
            r = b_map[key]
            changes.append(
                RuleChange(
                    change_type="removed",
                    name=r.name,
                    rule_type=r.rule_type,
                    modality=r.modality,
                    base_summary=(f"IF ({r.condition}) => {r.action}" if r.condition else r.action),
                )
            )
        return changes

    def _diff_constraints(
        self,
        base_result: ExtractionResult,
        target_result: ExtractionResult,
    ) -> list[ConstraintChange]:
        def sig(c: Any) -> tuple[str, str, str]:
            return (
                _entity_match_key(c.target_entity),
                _prop_match_key(c.target_property),
                c.operator,
            )

        b_map = {sig(c): c for c in base_result.constraints}
        t_map = {sig(c): c for c in target_result.constraints}
        changes: list[ConstraintChange] = []
        for s in sorted(set(b_map) | set(t_map)):
            if s in b_map and s not in t_map:
                c = b_map[s]
                changes.append(
                    ConstraintChange(
                        change_type="removed",
                        entity=c.target_entity,
                        property_name=c.target_property,
                        operator=c.operator,
                        base_value=c.value,
                        expression=c.expression,
                    )
                )
            elif s in t_map and s not in b_map:
                c = t_map[s]
                changes.append(
                    ConstraintChange(
                        change_type="added",
                        entity=c.target_entity,
                        property_name=c.target_property,
                        operator=c.operator,
                        target_value=c.value,
                        expression=c.expression,
                    )
                )
            else:
                bc, tc = b_map[s], t_map[s]
                if bc.value.strip() != tc.value.strip():
                    changes.append(
                        ConstraintChange(
                            change_type="modified",
                            entity=tc.target_entity,
                            property_name=tc.target_property,
                            operator=tc.operator,
                            base_value=bc.value,
                            target_value=tc.value,
                            expression=f"{bc.value} -> {tc.value}",
                        )
                    )
        return changes


def format_diff_markdown(report: OntologyDiffReport) -> str:
    """Render an OntologyDiffReport into an exportable Markdown comparison report."""
    s = report.summary
    lines = [
        f"# 跨期本体 Diff 对比报告：{report.base_title} → {report.target_title}",
        "",
        (
            f"- **属性变化**：变更 {s.get('properties_changed', 0)} | "
            f"新增 {s.get('properties_added', 0)} | 移除 {s.get('properties_removed', 0)}"
        ),
        (
            f"- **Link 状态变化**：跃迁 {s.get('links_status_changed', 0)} | "
            f"新增 {s.get('links_added', 0)} | 移除 {s.get('links_removed', 0)}"
        ),
        (
            f"- **规则与约束变化**：规则 +{s.get('rules_added', 0)} / "
            f"-{s.get('rules_removed', 0)} | "
            f"约束 变更 {s.get('constraints_modified', 0)} / "
            f"+{s.get('constraints_added', 0)} / -{s.get('constraints_removed', 0)}"
        ),
        "",
    ]
    if report.trend_alerts:
        lines.extend(["## 趋势预警与状态跃迁", ""])
        for idx, al in enumerate(report.trend_alerts, 1):
            lines.append(f"{idx}. **[{al['level'].upper()}]** {al['message']}")
        lines.append("")

    if report.property_deltas:
        lines.extend(
            [
                "## 实体属性跨期变化",
                "",
                "| 类型 | 实体 | 属性 | 基期值 | 当期值 | 变动 / 趋势 |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for d in report.property_deltas:
            delta_txt = d.delta_display or "-"
            if d.pct_change is not None:
                delta_txt = f"{delta_txt} ({d.pct_change:+.1f}%)"
            lines.append(
                f"| `{d.change_type}` | {d.entity_name} | {d.property_key} | "
                f"{d.base_value or '-'} | {d.target_value or '-'} | **{delta_txt}** |"
            )
        lines.append("")

    if report.link_changes:
        lines.extend(["## Link 状态变化", ""])
        for lc in report.link_changes:
            st = (
                f"`{lc.base_status}` → `{lc.target_status}`"
                if lc.change_type == "status_changed"
                else f"`{lc.target_status or lc.base_status}`"
            )
            lines.append(
                f"- `[{lc.change_type}]` {lc.source} --[{lc.relation_type}]--> {lc.target} ({st})"
            )
        lines.append("")

    if report.constraint_changes:
        lines.extend(["## 约束条件变化", ""])
        for cc in report.constraint_changes:
            lines.append(
                f"- `[{cc.change_type}]` {cc.entity}.{cc.property_name} `{cc.operator}` "
                f"({cc.base_value or '-'} → {cc.target_value or '-'})"
            )
    return "\n".join(lines) + "\n"
