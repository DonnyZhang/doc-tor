"""LinkML Ontology Schema Generator & Validator.

Transforms any document's dissected ontology (entities + properties, stateful links,
business rules, and quantitative/enum/policy constraints) into a standards-compliant
LinkML YAML schema (https://w3id.org/linkml/meta) usable with linkml-validate,
gen-pydantic, gen-json-schema, gen-owl, and gen-typescript.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

import yaml
from pydantic import BaseModel, Field

from doc_tor.models.ontology import (
    DocumentDissection,
    EntityInstance,
    ExtractionResult,
    LinkStatus,
    OntologyInterface,
    OntologyType,
    OntologyValueType,
    PropertySpec,
    RelationLink,
)
from doc_tor.ontology.evaluator import _canonical_metric_key, parse_quantity
from doc_tor.storage.graph import normalize_entity_name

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
    """Single validation diagnostic on a generated LinkML schema."""

    severity: str = "error"  # error | warning
    path: str
    message: str


class LinkMLBuildResult(BaseModel):
    """Structured output returned by LinkMLSchemaBuilder."""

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
    schema_source: str = "generated"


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


def _coerce_value_for_range(raw: Any, target_range: str) -> Any:
    """Coerce a raw extracted property value to match the inferred LinkML slot range."""
    if raw is None:
        return None
    sval = unicodedata.normalize("NFKC", str(raw)).strip()
    if target_range == "boolean":
        low = sval.lower()
        if low in {"true", "yes", "是"}:
            return True
        if low in {"false", "no", "否"}:
            return False
        return sval
    if target_range == "integer":
        if _INT_RE.match(sval):
            return int(sval)
        q = parse_quantity(sval)
        if q is not None:
            return int(round(q.raw_value))
        return sval
    if target_range in {"float", "double", "decimal"}:
        q = parse_quantity(sval)
        if q is not None:
            return q.raw_value
        return sval
    return sval


def _safe_linkml_id(raw: str, fallback: str = "DomainEntity") -> str:
    """Preserve valid LinkML NCNames verbatim; otherwise convert to PascalCase."""
    cleaned = unicodedata.normalize("NFKC", raw or "").strip()
    if cleaned and _NCNAME_RE.match(cleaned):
        return cleaned
    return _to_pascal_case(cleaned, fallback=fallback)


_RESERVED_BASE_SLOTS = frozenset(
    {
        "id",
        "type",
        "name",
        "aliases",
        "summary",
        "source_document_id",
        "source_entity",
        "target_entity",
        "relation_type",
        "link_status",
        "condition",
        "evidence_excerpt",
        "entities",
        "stateful_links",
    }
)


class LinkMLSchemaBuilder:
    """Build a valid, rich LinkML YAML schema from any dissected document or KB snapshot."""

    def build_from_dissection(
        self,
        dissection: DocumentDissection,
        *,
        schema_id_base: str = "https://doc-tor.local/schemas",
        version: str = "1.0.0",
        object_types: list[OntologyType] | None = None,
        interfaces: list[OntologyInterface] | None = None,
        value_types: list[OntologyValueType] | None = None,
    ) -> LinkMLBuildResult:
        """Compile a DocumentDissection into a LinkML schema + validation report."""
        norm_entities: list[EntityInstance] = []
        for raw_e in dissection.entities:
            if isinstance(raw_e, EntityInstance):
                norm_entities.append(raw_e)
            elif isinstance(raw_e, dict):
                norm_entities.append(
                    EntityInstance(
                        id=str(raw_e.get("id") or _short_hash(str(raw_e.get("name") or ""))),
                        name=str(raw_e.get("name") or ""),
                        entity_type=str(raw_e.get("entity_type") or "Concept"),
                        aliases=list(raw_e.get("aliases") or []),
                        summary=str(raw_e.get("summary") or ""),
                        properties=dict(raw_e.get("properties") or {}),
                        source_doc_ids=list(
                            raw_e.get("source_doc_ids") or [dissection.document_id]
                        ),
                    )
                )

        norm_links: list[RelationLink] = []
        for raw_lk in dissection.links:
            if isinstance(raw_lk, RelationLink):
                norm_links.append(raw_lk)
            elif isinstance(raw_lk, dict):
                src_id = str(raw_lk.get("source_entity_id") or raw_lk.get("source_id") or "")
                tgt_id = str(raw_lk.get("target_entity_id") or raw_lk.get("target_id") or "")
                if not src_id or not tgt_id:
                    continue
                norm_links.append(
                    RelationLink(
                        id=str(raw_lk.get("id") or _short_hash(f"{src_id}-{tgt_id}")),
                        source_entity_id=src_id,
                        target_entity_id=tgt_id,
                        relation_type=str(raw_lk.get("relation_type") or "RELATES_TO"),
                        status=str(raw_lk.get("status") or LinkStatus.ACTIVE.value),
                        condition=str(raw_lk.get("condition") or ""),
                        evidence_excerpt=str(raw_lk.get("evidence_excerpt") or ""),
                        properties=dict(raw_lk.get("properties") or {}),
                    )
                )

        extraction = ExtractionResult(
            entities=norm_entities,
            links=norm_links,
            rules=dissection.rules,
            constraints=dissection.constraints,
        )
        return self.build(
            title=dissection.title,
            source_id=dissection.document_id,
            extraction=extraction,
            schema_id_base=schema_id_base,
            version=version,
            object_types=object_types,
            interfaces=interfaces,
            value_types=value_types,
        )

    def build(
        self,
        *,
        title: str,
        source_id: str,
        extraction: ExtractionResult,
        schema_id_base: str = "https://doc-tor.local/schemas",
        version: str = "1.0.0",
        object_types: list[OntologyType] | None = None,
        interfaces: list[OntologyInterface] | None = None,
        value_types: list[OntologyValueType] | None = None,
    ) -> LinkMLBuildResult:
        """Compile an ExtractionResult (+ optional stored Palantir schema) into LinkML YAML."""
        norm_title = unicodedata.normalize("NFKC", title or "Untitled").strip()
        schema_name = _to_snake_case(norm_title, prefix="doc_ontology")
        schema_id = f"{schema_id_base.rstrip('/')}/{schema_name}"

        entities = extraction.entities
        links = extraction.links
        rules = extraction.rules
        constraints = extraction.constraints

        entity_by_id: dict[str, EntityInstance] = {e.id: e for e in entities}
        entity_by_norm: dict[str, EntityInstance] = {
            normalize_entity_name(e.name): e for e in entities
        }

        # Group entities into LinkML classes by entity_type
        entities_by_class: dict[str, list[EntityInstance]] = {}
        for ent in entities:
            cls_name = _to_pascal_case(ent.entity_type or "Concept", fallback="Concept")
            entities_by_class.setdefault(cls_name, []).append(ent)

        # Register stored Palantir ObjectTypes (including schema-only types with 0 instances)
        stored_otypes_by_cls: dict[str, OntologyType] = {}
        for ot in object_types or []:
            ot_cls = _safe_linkml_id(ot.name, fallback="Concept")
            stored_otypes_by_cls[ot_cls] = ot
            entities_by_class.setdefault(ot_cls, [])

        if not entities_by_class:
            entities_by_class["Document"] = []

        # Base LinkML slots (shared across OntologyEntity & StatefulRelation)
        slots: dict[str, dict[str, Any]] = {
            "id": {
                "identifier": True,
                "range": "string",
                "required": True,
                "description": "Unique identifier of the modeled ontology element.",
            },
            "name": {
                "range": "string",
                "required": True,
                "description": "Human-readable canonical name extracted from source document.",
            },
            "aliases": {
                "range": "string",
                "multivalued": True,
                "description": "Alternative names or abbreviations observed in text.",
            },
            "summary": {
                "range": "string",
                "description": "Short textual description or contextual summary.",
            },
            "source_document_id": {
                "range": "string",
                "description": "Provenance document identifier in doc-tor.",
            },
            "source_entity": {
                "range": "OntologyEntity",
                "required": True,
                "description": "Subject entity of a stateful ontology link.",
            },
            "target_entity": {
                "range": "OntologyEntity",
                "required": True,
                "description": "Object entity of a stateful ontology link.",
            },
            "relation_type": {
                "range": "string",
                "required": True,
                "description": "Predicate / relationship verb connecting two entities.",
            },
            "link_status": {
                "range": "LinkStatusEnum",
                "required": True,
                "description": "Lifecycle or deontic status of the relationship.",
            },
            "condition": {
                "range": "string",
                "description": "Trigger or precondition governing a conditional link.",
            },
            "evidence_excerpt": {
                "range": "string",
                "description": "Verbatim source excerpt grounding this ontology element.",
            },
            "entities": {
                "range": "OntologyEntity",
                "multivalued": True,
                "inlined_as_list": True,
                "description": "All modeled entity instances extracted from the document.",
            },
            "stateful_links": {
                "range": "StatefulRelation",
                "multivalued": True,
                "inlined_as_list": True,
                "description": "Reified relationships carrying lifecycle status and conditions.",
            },
        }

        enums: dict[str, dict[str, Any]] = {
            "LinkStatusEnum": {
                "description": "Lifecycle and deontic states of extracted ontology links.",
                "permissible_values": {
                    status.value: {"description": f"Link status: {status.value}"}
                    for status in LinkStatus
                },
            },
            "RuleModalityEnum": {
                "description": "Deontic modality of extracted business/regulatory rules.",
                "permissible_values": {
                    "MUST": {"description": "Mandatory obligation"},
                    "SHOULD": {"description": "Recommended guideline"},
                    "MAY": {"description": "Permitted optional behavior"},
                    "FORBIDDEN": {"description": "Strict prohibition"},
                },
            },
        }

        stored_vt_name_map: dict[str, str] = {}
        for vt in value_types or []:
            vt_id = _safe_linkml_id(vt.name, fallback="ValueType")
            stored_vt_name_map[vt.name] = vt_id
            pv_map: dict[str, dict[str, Any]] = {}
            for opt in vt.permissible_values:
                opt_entry: dict[str, Any] = {}
                if opt.description:
                    opt_entry["description"] = opt.description
                if opt.meaning:
                    opt_entry["meaning"] = opt.meaning
                pv_map[opt.value] = opt_entry
            vt_def: dict[str, Any] = {
                "description": vt.description or f"ValueType '{vt_id}'.",
            }
            if pv_map:
                vt_def["permissible_values"] = pv_map
            enums[vt_id] = vt_def

        # Map (class_name, raw_prop_key) -> slot_name, and track observed values per slot
        slot_values: dict[str, list[str]] = {}
        slot_meta: dict[str, dict[str, Any]] = {}
        class_slots: dict[str, list[str]] = {cls: [] for cls in entities_by_class}
        raw_prop_to_slot: dict[str, str] = {}

        def register_property_slot(
            cls_name: str, raw_key: str, sample_value: Any | None = None
        ) -> str:
            norm_key = unicodedata.normalize("NFKC", raw_key).strip()
            base_slot = _to_snake_case(norm_key, prefix="prop")
            # Avoid colliding with reserved base slots unless exact match
            if base_slot in {
                "id",
                "name",
                "aliases",
                "summary",
                "source_document_id",
                "source_entity",
                "target_entity",
                "relation_type",
                "link_status",
                "condition",
                "evidence_excerpt",
                "entities",
                "stateful_links",
            }:
                base_slot = f"attr_{base_slot}"

            slot_name = base_slot
            # If two distinct raw keys collide onto the same slot, keep canonical matches merged
            existing_meta = slot_meta.get(slot_name)
            if existing_meta is not None:
                aliases_set: set[str] = existing_meta["aliases"]
                if norm_key and norm_key != existing_meta["title"]:
                    aliases_set.add(norm_key)
            else:
                slot_meta[slot_name] = {"title": norm_key, "aliases": set()}

            raw_prop_to_slot[normalize_entity_name(norm_key)] = slot_name
            if sample_value is not None and str(sample_value).strip():
                slot_values.setdefault(slot_name, []).append(str(sample_value).strip())
            if slot_name not in class_slots.setdefault(cls_name, []):
                class_slots[cls_name].append(slot_name)
            return slot_name

        for cls_name, cls_entities in entities_by_class.items():
            for ent in cls_entities:
                for k, v in (ent.properties or {}).items():
                    if _is_meaningful_property_name(str(k)):
                        register_property_slot(cls_name, str(k), v)

        # Register relation links as typed object-property slots on source classes
        link_slot_targets: dict[str, set[str]] = {}
        for lk in links:
            src_ent = entity_by_id.get(lk.source_entity_id)
            tgt_ent = entity_by_id.get(lk.target_entity_id)
            src_cls = (
                _to_pascal_case(src_ent.entity_type, fallback="Concept")
                if src_ent
                else next(iter(entities_by_class))
            )
            tgt_cls = (
                _to_pascal_case(tgt_ent.entity_type, fallback="OntologyEntity")
                if tgt_ent
                else "OntologyEntity"
            )
            rel_slot = _to_snake_case(lk.relation_type or "relates_to", prefix="rel")
            if rel_slot in slots:
                rel_slot = f"rel_{rel_slot}"
            link_slot_targets.setdefault(rel_slot, set()).add(tgt_cls)
            if rel_slot not in class_slots.setdefault(src_cls, []):
                class_slots[src_cls].append(rel_slot)
            slot_meta.setdefault(
                rel_slot,
                {
                    "title": lk.relation_type,
                    "aliases": set(),
                    "is_relation": True,
                },
            )

        # Finalize typed property slots
        for slot_name, meta in sorted(slot_meta.items()):
            if meta.get("is_relation"):
                targets = link_slot_targets.get(slot_name, set())
                slot_range = next(iter(targets)) if len(targets) == 1 else "OntologyEntity"
                slots[slot_name] = {
                    "title": meta["title"],
                    "range": slot_range,
                    "multivalued": True,
                    "inlined": False,
                    "description": f"Typed ontology relationship: {meta['title']}.",
                }
                continue

            inferred_range, ucum, display_unit = _infer_slot_range_and_unit(
                slot_values.get(slot_name, [])
            )
            slot_def: dict[str, Any] = {
                "title": meta["title"],
                "range": inferred_range,
                "description": f"Extracted property '{meta['title']}'.",
            }
            if meta["aliases"]:
                slot_def["aliases"] = sorted(meta["aliases"])
            if ucum:
                slot_def["unit"] = {"ucum_code": ucum}
            elif display_unit:
                slot_def["annotations"] = {"display_unit": display_unit}
            slots[slot_name] = slot_def

        # Map constraints -> class slot_usage (minimum_value, maximum_value, required, enums)
        class_slot_usage: dict[str, dict[str, dict[str, Any]]] = {}
        for con in constraints:
            target_cls = self._resolve_class_for_entity(
                con.target_entity, entity_by_norm, entities_by_class
            )
            prop_key = con.target_property or con.name or "constraint_metric"
            if not _is_meaningful_property_name(prop_key):
                continue
            slot_name = raw_prop_to_slot.get(normalize_entity_name(prop_key))
            if not slot_name:
                slot_name = register_property_slot(target_cls, prop_key)
                if slot_name not in slots:
                    slots[slot_name] = {
                        "title": prop_key,
                        "range": "string",
                        "description": f"Constrained property '{prop_key}'.",
                    }
            elif slot_name not in class_slots.setdefault(target_cls, []):
                class_slots[target_cls].append(slot_name)

            usage = class_slot_usage.setdefault(target_cls, {}).setdefault(slot_name, {})
            op = (con.operator or "").strip().lower()

            if op == "required":
                usage["required"] = True
            elif op == "in":
                enum_vals = _parse_enum_values(con.value)
                if enum_vals:
                    enum_name = f"{_to_pascal_case(slot_name, fallback='Allowed')}Enum"
                    enums[enum_name] = {
                        "description": f"Permissible values for {prop_key} extracted from text.",
                        "permissible_values": {
                            val: {"description": f"Allowed value '{val}'"} for val in enum_vals
                        },
                    }
                    usage["range"] = enum_name
                    if slot_name in slots:
                        slots[slot_name]["range"] = enum_name
            else:
                lo, hi = _parse_numeric_bounds(op, con.value)
                if lo is not None or hi is not None:
                    if slot_name in slots and slots[slot_name].get("range") == "string":
                        slots[slot_name]["range"] = "float"
                    if lo is not None:
                        prev_lo = usage.get("minimum_value")
                        usage["minimum_value"] = max(prev_lo, lo) if prev_lo is not None else lo
                    if hi is not None:
                        prev_hi = usage.get("maximum_value")
                        usage["maximum_value"] = min(prev_hi, hi) if prev_hi is not None else hi
                    # Ensure valid bounds ordering when multiple constraints target same slot
                    if (
                        "minimum_value" in usage
                        and "maximum_value" in usage
                        and usage["minimum_value"] > usage["maximum_value"]
                    ):
                        usage["minimum_value"], usage["maximum_value"] = (
                            usage["maximum_value"],
                            usage["minimum_value"],
                        )

            ann = usage.setdefault("annotations", {})
            ann.setdefault("constraint_expressions", [])
            expr_str = con.expression or f"{prop_key} {con.operator} {con.value}".strip()
            if expr_str not in ann["constraint_expressions"]:
                ann["constraint_expressions"].append(expr_str)
            ann["severity"] = con.severity or "hard"
            if con.evidence_excerpt and "evidence_excerpt" not in ann:
                ann["evidence_excerpt"] = con.evidence_excerpt[:200]

        # Map business/regulatory rules -> LinkML class-level rules
        class_rules: dict[str, list[dict[str, Any]]] = {}
        for rule in rules:
            subj = rule.subject_entities[0] if rule.subject_entities else ""
            target_cls = self._resolve_class_for_entity(subj, entity_by_norm, entities_by_class)
            rule_entry: dict[str, Any] = {
                "title": unicodedata.normalize("NFKC", rule.name or rule.action[:48]).strip(),
                "description": (
                    f"IF ({rule.condition}) => [{rule.modality.upper()}] {rule.action}"
                    if rule.condition
                    else f"[{rule.modality.upper()}] {rule.action}"
                ),
                "annotations": {
                    "rule_type": rule.rule_type,
                    "modality": rule.modality.upper(),
                    "status": rule.status,
                },
            }
            if rule.condition:
                rule_entry["preconditions"] = {
                    "description": unicodedata.normalize("NFKC", rule.condition).strip()
                }
            if rule.action:
                rule_entry["postconditions"] = {
                    "description": unicodedata.normalize("NFKC", rule.action).strip()
                }
            if rule.evidence_excerpt:
                rule_entry["annotations"]["evidence_excerpt"] = rule.evidence_excerpt[:200]
            class_rules.setdefault(target_cls, []).append(rule_entry)

        def register_stored_property_spec(
            target_cls_name: str,
            spec: PropertySpec,
            *,
            attach_to_class: bool = True,
        ) -> str:
            raw_slot = unicodedata.normalize("NFKC", spec.name or "").strip()
            if raw_slot and _NCNAME_RE.match(raw_slot) and raw_slot not in _RESERVED_BASE_SLOTS:
                slot_name = raw_slot
            else:
                slot_name = _to_snake_case(raw_slot or "prop", prefix="prop")
                if slot_name in _RESERVED_BASE_SLOTS:
                    slot_name = f"attr_{slot_name}"

            # Resolve slot range: ValueType enum > builtin > inline enum > string
            slot_range = "string"
            if spec.value_type_name:
                vt_target = stored_vt_name_map.get(
                    spec.value_type_name,
                    _safe_linkml_id(spec.value_type_name, fallback="ValueType"),
                )
                if vt_target in enums:
                    slot_range = vt_target
            if slot_range == "string":
                if spec.value_type in _LINKML_BUILTIN_TYPES or spec.value_type in enums:
                    slot_range = spec.value_type
                elif spec.enum_values:
                    enum_id = f"{_to_pascal_case(slot_name, fallback='Allowed')}Enum"
                    if enum_id not in enums:
                        enums[enum_id] = {
                            "description": (
                                spec.description or f"Permissible values for {slot_name}."
                            ),
                            "permissible_values": {
                                v: {"description": f"Allowed value '{v}'"} for v in spec.enum_values
                            },
                        }
                    slot_range = enum_id

            slot_def: dict[str, Any] = {
                "range": slot_range,
                "description": spec.description or f"Property '{spec.name}'.",
            }
            if spec.required:
                slot_def["required"] = True
            if spec.multivalued:
                slot_def["multivalued"] = True
            if spec.min_value is not None:
                slot_def["minimum_value"] = spec.min_value
            if spec.max_value is not None:
                slot_def["maximum_value"] = spec.max_value
            if spec.pattern:
                slot_def["pattern"] = spec.pattern
            if spec.unit:
                if spec.unit in {"%", "ms", "s"}:
                    slot_def["unit"] = {"ucum_code": spec.unit}
                else:
                    slot_def["annotations"] = {"unit": spec.unit}
            if spec.examples:
                slot_def["examples"] = [{"value": ex} for ex in spec.examples]

            if slot_name not in slots:
                slots[slot_name] = slot_def
            else:
                existing_slot = slots[slot_name]
                if existing_slot.get("range") == "string" and slot_range != "string":
                    existing_slot["range"] = slot_range
                if spec.description and existing_slot.get("description", "").startswith(
                    "Extracted property "
                ):
                    existing_slot["description"] = spec.description
                if spec.pattern and "pattern" not in existing_slot:
                    existing_slot["pattern"] = spec.pattern
                if spec.multivalued and not existing_slot.get("multivalued"):
                    existing_slot["multivalued"] = True
                if spec.examples and "examples" not in existing_slot:
                    existing_slot["examples"] = [{"value": ex} for ex in spec.examples]
                if spec.unit and "unit" not in existing_slot:
                    if spec.unit in {"%", "ms", "s"}:
                        existing_slot["unit"] = {"ucum_code": spec.unit}
                    else:
                        existing_slot.setdefault("annotations", {})["unit"] = spec.unit

            raw_prop_to_slot.setdefault(normalize_entity_name(spec.name), slot_name)
            if attach_to_class and slot_name not in class_slots.setdefault(target_cls_name, []):
                class_slots[target_cls_name].append(slot_name)
            return slot_name

        # Assemble LinkML classes section
        classes: dict[str, dict[str, Any]] = {
            "DocumentOntologyModel": {
                "tree_root": True,
                "description": f"Root ontology container modeled from '{norm_title}'.",
                "slots": ["entities", "stateful_links"],
                "annotations": {
                    "source_document_id": source_id,
                    "source_title": norm_title,
                },
            },
            "OntologyEntity": {
                "abstract": True,
                "description": "Base class for all modeled entities extracted from documents.",
                "slots": ["id", "name", "aliases", "summary", "source_document_id"],
            },
            "StatefulRelation": {
                "description": (
                    "Reified ontology relationship preserving lifecycle status, "
                    "preconditions, and verbatim textual provenance."
                ),
                "slots": [
                    "source_entity",
                    "relation_type",
                    "target_entity",
                    "link_status",
                    "condition",
                    "evidence_excerpt",
                ],
            },
        }

        # Emit stored Palantir Interfaces as abstract/mixin LinkML classes
        interface_id_map: dict[str, str] = {}
        for iface in interfaces or []:
            iface_id = _safe_linkml_id(iface.name, fallback="OntologyInterface")
            interface_id_map[iface.name] = iface_id

        emitted_interface_ids: set[str] = set()
        for iface in interfaces or []:
            iface_id = interface_id_map[iface.name]
            if iface_id in classes:
                continue
            iface_slot_names: list[str] = []
            for spec in iface.properties:
                s_name = register_stored_property_spec(
                    iface_id, spec, attach_to_class=False
                )
                if s_name not in iface_slot_names:
                    iface_slot_names.append(s_name)
            iface_def: dict[str, Any] = {
                "abstract": True,
                "mixin": True,
                "description": iface.description
                or f"Shared Palantir Ontology Interface '{iface_id}'.",
            }
            resolved_extends: list[str] = []
            for ext in iface.extends:
                ext_id = interface_id_map.get(ext, _safe_linkml_id(ext, fallback="Interface"))
                if (
                    ext_id != iface_id
                    and (ext_id in interface_id_map.values() or ext_id in classes)
                    and ext_id not in resolved_extends
                ):
                    resolved_extends.append(ext_id)
            if len(resolved_extends) == 1:
                iface_def["is_a"] = resolved_extends[0]
            elif len(resolved_extends) > 1:
                iface_def["mixins"] = resolved_extends
            if iface_slot_names:
                iface_def["slots"] = sorted(set(iface_slot_names))
            classes[iface_id] = iface_def
            emitted_interface_ids.add(iface_id)

        # Register stored ObjectType PropertySpecs before building concrete class definitions
        for cls_name, ot in stored_otypes_by_cls.items():
            for spec in ot.properties:
                register_stored_property_spec(cls_name, spec, attach_to_class=True)

        for cls_name in sorted(entities_by_class):
            cls_entities = entities_by_class[cls_name]
            stored_ot = stored_otypes_by_cls.get(cls_name)
            parent_cls = "OntologyEntity"
            if stored_ot and stored_ot.parent_type:
                cand_parent = _safe_linkml_id(stored_ot.parent_type, fallback="Concept")
                if cand_parent in entities_by_class and cand_parent != cls_name:
                    parent_cls = cand_parent

            cls_def: dict[str, Any] = {
                "is_a": parent_cls,
                "description": (
                    stored_ot.description
                    if stored_ot and stored_ot.description
                    else (
                        f"Modeled {cls_name} entity class ({len(cls_entities)} observed "
                        f"instance(s) in '{norm_title}')."
                    )
                ),
            }
            if stored_ot and stored_ot.implements:
                impl_mixins: list[str] = []
                for impl in stored_ot.implements:
                    impl_id = interface_id_map.get(
                        impl, _safe_linkml_id(impl, fallback="Interface")
                    )
                    if (
                        impl_id in emitted_interface_ids
                        and impl_id != cls_name
                        and impl_id != parent_cls
                        and impl_id not in impl_mixins
                    ):
                        impl_mixins.append(impl_id)
                if impl_mixins:
                    cls_def["mixins"] = impl_mixins

            cls_slot_list = sorted(set(class_slots.get(cls_name, [])))
            if cls_slot_list:
                cls_def["slots"] = cls_slot_list
            if cls_name in class_slot_usage:
                cls_def["slot_usage"] = class_slot_usage[cls_name]
            if cls_name in class_rules:
                cls_def["rules"] = class_rules[cls_name]
            if cls_entities:
                cls_def["annotations"] = {
                    "observed_instances": [e.name for e in cls_entities[:25]],
                    "instance_count": len(cls_entities),
                }
            classes[cls_name] = cls_def

        slots["type"] = {
            "designates_type": True,
            "range": "string",
            "description": "Concrete LinkML class name for polymorphic entity instances.",
        }
        if "type" not in classes["OntologyEntity"]["slots"]:
            classes["OntologyEntity"]["slots"].insert(1, "type")

        # Build LinkML-conforming data instances list (objects + stateful_links)
        entity_id_map: dict[str, str] = {}
        used_ids: set[str] = set()
        for ent in entities:
            cls_name = _to_pascal_case(ent.entity_type or "Concept", fallback="Concept")
            slug = _to_snake_case(ent.name, prefix=cls_name.lower())
            base_curie = f"doc_tor:{slug}"
            curie = base_curie
            suffix = 2
            while curie in used_ids:
                curie = f"{base_curie}_{suffix}"
                suffix += 1
            used_ids.add(curie)
            entity_id_map[ent.id] = curie

        outgoing_rel_map: dict[str, dict[str, list[str]]] = {}
        for lk in links:
            rel_slot = _to_snake_case(lk.relation_type or "relates_to", prefix="rel")
            if rel_slot in {
                "id",
                "type",
                "name",
                "aliases",
                "summary",
                "source_document_id",
                "source_entity",
                "target_entity",
                "relation_type",
                "link_status",
                "condition",
                "evidence_excerpt",
                "entities",
                "stateful_links",
            }:
                rel_slot = f"rel_{rel_slot}"
            tgt_curie = entity_id_map.get(lk.target_entity_id, lk.target_entity_id)
            rel_list = outgoing_rel_map.setdefault(lk.source_entity_id, {}).setdefault(rel_slot, [])
            if tgt_curie not in rel_list:
                rel_list.append(tgt_curie)

        data_instances: list[dict[str, Any]] = []
        for ent in entities:
            cls_name = _to_pascal_case(ent.entity_type or "Concept", fallback="Concept")
            record: dict[str, Any] = {
                "id": entity_id_map[ent.id],
                "type": cls_name,
                "name": unicodedata.normalize("NFKC", ent.name).strip(),
                "source_document_id": source_id,
            }
            if ent.aliases:
                record["aliases"] = [unicodedata.normalize("NFKC", a).strip() for a in ent.aliases]
            if ent.summary:
                record["summary"] = unicodedata.normalize("NFKC", ent.summary).strip()

            for raw_k, raw_v in (ent.properties or {}).items():
                slot_name = raw_prop_to_slot.get(
                    normalize_entity_name(unicodedata.normalize("NFKC", str(raw_k)).strip())
                )
                if not slot_name or slot_name not in slots:
                    continue
                target_range = str(slots[slot_name].get("range") or "string")
                record[slot_name] = _coerce_value_for_range(raw_v, target_range)

            for rel_slot, targets in sorted(outgoing_rel_map.get(ent.id, {}).items()):
                if rel_slot in slots:
                    record[rel_slot] = targets

            data_instances.append(record)

        stateful_link_records: list[dict[str, Any]] = []
        for lk in links:
            link_rec: dict[str, Any] = {
                "source_entity": entity_id_map.get(lk.source_entity_id, lk.source_entity_id),
                "relation_type": lk.relation_type,
                "target_entity": entity_id_map.get(lk.target_entity_id, lk.target_entity_id),
                "link_status": lk.status or LinkStatus.ACTIVE.value,
            }
            if lk.condition:
                link_rec["condition"] = unicodedata.normalize("NFKC", lk.condition).strip()
            if lk.evidence_excerpt:
                link_rec["evidence_excerpt"] = unicodedata.normalize(
                    "NFKC", lk.evidence_excerpt
                ).strip()[:200]
            stateful_link_records.append(link_rec)

        data_model: dict[str, Any] = {
            "entities": data_instances,
            "stateful_links": stateful_link_records,
        }
        data_yaml_text = render_linkml_yaml(data_model)

        schema_dict: dict[str, Any] = {
            "id": schema_id,
            "name": schema_name,
            "title": norm_title,
            "description": (
                f"Auto-modeled LinkML ontology schema generated by doc-tor from '{norm_title}' "
                f"({len(entities_by_class)} domain classes, {len(slots)} slots, "
                f"{len(rules)} rules, {len(constraints)} constraints)."
            ),
            "version": version,
            "prefixes": {
                "linkml": "https://w3id.org/linkml/",
                "doc_tor": "https://doc-tor.local/ontology/",
                "schema": "http://schema.org/",
                "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
            },
            "default_prefix": "doc_tor",
            "default_range": "string",
            "imports": ["linkml:types"],
            "classes": classes,
            "slots": slots,
            "enums": enums,
        }

        issues = validate_linkml_schema(schema_dict)
        yaml_text = render_linkml_yaml(schema_dict)
        stats = {
            "classes": len(classes),
            "domain_classes": len(entities_by_class),
            "interfaces": len(emitted_interface_ids),
            "slots": len(slots),
            "enums": len(enums),
            "value_types": len(enums),
            "rules": sum(len(v) for v in class_rules.values()),
            "constraints": len(constraints),
            "entities_modeled": len(entities),
            "links_modeled": len(links),
            "data_instances": len(data_instances),
        }

        return LinkMLBuildResult(
            schema_id=schema_id,
            schema_name=schema_name,
            title=norm_title,
            yaml_text=yaml_text,
            schema_dict=schema_dict,
            data_instances=data_instances,
            data_model=data_model,
            data_yaml_text=data_yaml_text,
            stats=stats,
            valid=not any(i.severity == "error" for i in issues),
            validation_issues=issues,
        )

    @staticmethod
    def _resolve_class_for_entity(
        raw_entity_name: str,
        entity_by_norm: dict[str, EntityInstance],
        entities_by_class: dict[str, list[EntityInstance]],
    ) -> str:
        norm = normalize_entity_name(raw_entity_name or "")
        if norm and norm in entity_by_norm:
            return _to_pascal_case(entity_by_norm[norm].entity_type, fallback="Concept")
        # Prefer primary Organization or Document class if entity wasn't directly matched
        for preferred in ("Organization", "Service", "System", "Document"):
            if preferred in entities_by_class:
                return preferred
        return next(iter(entities_by_class))


def render_linkml_yaml(schema_dict: dict[str, Any]) -> str:
    """Serialize a LinkML schema dict to clean, readable UTF-8 YAML."""
    return yaml.safe_dump(
        schema_dict,
        allow_unicode=True,
        sort_keys=False,
        width=100,
        default_flow_style=False,
    )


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
