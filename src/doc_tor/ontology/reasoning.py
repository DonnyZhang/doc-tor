"""LinkML TBox Ontology Schema Indexer, Reasoner, Validator, and Diagnostics Engine.

Provides deterministic, zero-LLM TBox analysis and reasoning over imported LinkML schemas
(``document_linkml_packages``) merged with ``OntologyType``, ``LinkTypeDefinition``,
``OntologyRule``, ``OntologyConstraint``, and ``BusinessDomain`` records.

Designed to work identically whether ABox instance counts are zero (schema-only LinkML
imports) or richly populated.
"""

from __future__ import annotations

import hashlib
import re
import threading
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any

import yaml
from pydantic import BaseModel, Field

from doc_tor.models.ontology import (
    BusinessDomain,
    EntityInstance,
    EvaluationStatus,
    LinkStatus,
    OntologyConstraint,
    OntologyRule,
)
from doc_tor.ontology.evaluator import ConstraintEvaluator, _safe_regex_search, parse_quantity
from doc_tor.ontology.linkml import (
    _ISO_DATE_RE,
    _ISO_DATETIME_RE,
    _LINKML_BUILTIN_TYPES,
    _NCNAME_RE,
    LinkMLBuildResult,
    _to_pascal_case,
    _to_snake_case,
    render_linkml_yaml,
    validate_linkml_schema,
)
from doc_tor.ontology.linkml_importer import (
    _ENTITY_META_SLOTS,
    _HELPER_CLASS_NAMES,
    _RANGE_TO_VALUE_TYPE,
    _extract_examples,
    _extract_unit_from_defs,
    _normalize_relation_type,
    _sanitize_yaml_value,
    _to_optional_float,
    extract_schema_enums,
    extract_schema_rules,
)
from doc_tor.ontology.manager import DEFAULT_ONTOLOGY_TYPES
from doc_tor.ontology.resolution import fold_cjk_variants
from doc_tor.storage.database import Database
from doc_tor.storage.graph import (
    OntologyGraphStore,
    normalize_entity_name,
    normalize_property_key,
)

_DEFAULT_SEED_TYPE_NAMES: frozenset[str] = frozenset(t.name for t in DEFAULT_ONTOLOGY_TYPES)

_RESERVED_BASE_SLOTS: frozenset[str] = frozenset(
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

_SIMPLE_EXPR_RE = re.compile(
    r"^\s*(?P<lhs>[A-Za-z_][A-Za-z0-9_.-]*)\s*(?P<op>>=|<=|!=|==|>|<|=)\s*(?P<rhs>.+?)\s*$"
)
_INT_STR_RE = re.compile(r"^[+-]?\d+$")
_BOOL_TRUE = frozenset({"true", "yes", "1", "是"})
_BOOL_FALSE = frozenset({"false", "no", "0", "否"})


# ---------------------------------------------------------------------------
# Request Schemas (shared by REST API v2 and MCP Server)
# ---------------------------------------------------------------------------


class SchemaQueryRequest(BaseModel):
    """Query filter payload for TBox schema exploration."""

    domain: str | None = None
    document_id: str | None = None
    object_type: str | None = None
    query: str | None = None
    kind: str = "all"
    include_inherited: bool = True


class SchemaPathRequest(BaseModel):
    """Multi-hop TBox reasoning request between two ObjectTypes."""

    source_type: str
    target_type: str
    include_inheritance: bool = True
    directed: bool = False
    max_depth: int = Field(default=5, ge=1, le=10)
    max_paths: int = Field(default=10, ge=1, le=50)
    domain: str | None = None


class ImpactAnalysisRequest(BaseModel):
    """Blast-radius and dependency impact analysis request."""

    target: str
    target_kind: str = "auto"  # auto | object_type | link_type | slot | enum
    domain: str | None = None
    max_depth: int = Field(default=3, ge=1, le=8)


class CandidateValidationRequest(BaseModel):
    """Zero-ABox candidate object + links validation request against TBox/Constraints/Rules."""

    object_type: str
    properties: dict[str, Any] = Field(default_factory=dict)
    links: list[dict[str, Any]] = Field(default_factory=list)
    domain: str | None = None
    include_inherited: bool = True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _merge_unique(base: list[str], additions: list[str]) -> list[str]:
    seen = set(base)
    out = list(base)
    for item in additions:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _invert_cardinality(card: str) -> str:
    upper = (card or "MANY_TO_MANY").upper()
    if upper == "ONE_TO_MANY":
        return "MANY_TO_ONE"
    if upper == "MANY_TO_ONE":
        return "ONE_TO_MANY"
    return upper


def _compose_cardinality(cards: list[str]) -> str:
    """Compose edge cardinalities along a multi-hop path."""
    if not cards:
        return "ONE_TO_ONE"
    can_have_many_targets = False
    can_have_many_sources = False
    for raw in cards:
        c = (raw or "MANY_TO_MANY").upper()
        if c in {"ONE_TO_MANY", "MANY_TO_MANY"}:
            can_have_many_targets = True
        if c in {"MANY_TO_ONE", "MANY_TO_MANY"}:
            can_have_many_sources = True
    if can_have_many_sources and can_have_many_targets:
        return "MANY_TO_MANY"
    if can_have_many_targets:
        return "ONE_TO_MANY"
    if can_have_many_sources:
        return "MANY_TO_ONE"
    return "ONE_TO_ONE"


def _eval_simple_expression(expr: str, props: dict[str, Any]) -> tuple[bool | None, str, Any]:
    """Evaluate a simple ``slot <op> value`` expression against candidate properties.

    Returns ``(result_or_None_if_not_evaluable, matched_slot, actual_value)``.
    """
    m = _SIMPLE_EXPR_RE.match(expr or "")
    if not m:
        return None, "", None
    lhs = m.group("lhs").strip()
    op = m.group("op").strip()
    rhs = m.group("rhs").strip().strip("'\"`“”‘’")

    # Match lhs against candidate props (exact or normalized)
    lhs_norm = normalize_property_key(lhs)
    matched_key = ""
    actual_val: Any = None
    found = False
    for k, v in props.items():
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


# ---------------------------------------------------------------------------
# Internal Cached TBox Index Data Structures
# ---------------------------------------------------------------------------


@dataclass
class _TBoxClass:
    name: str
    api_name: str
    display_name: str
    description: str = ""
    is_a: str = ""
    mixins: list[str] = field(default_factory=list)
    abstract: bool = False
    tree_root: bool = False
    is_default_seed: bool = False
    from_linkml_package: bool = False
    identifier_slots: list[str] = field(default_factory=list)
    own_slots: dict[str, dict[str, Any]] = field(default_factory=dict)
    slot_usage_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    own_properties: list[dict[str, Any]] = field(default_factory=list)
    effective_properties: list[dict[str, Any]] = field(default_factory=list)
    own_relations: list[str] = field(default_factory=list)
    effective_relations: list[str] = field(default_factory=list)
    required_relation_slots: list[dict[str, Any]] = field(default_factory=list)
    ancestors: list[str] = field(default_factory=list)
    descendants: list[str] = field(default_factory=list)
    direct_children: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    source_doc_ids: list[str] = field(default_factory=list)
    package_names: list[str] = field(default_factory=list)
    instance_count: int = 0


@dataclass
class _TBoxIndex:
    revision: int
    classes: dict[str, _TBoxClass]
    link_types: dict[str, dict[str, Any]]
    enums: dict[str, dict[str, Any]]
    slots: dict[str, dict[str, Any]]
    packages: list[dict[str, Any]]
    raw_schemas: dict[str, dict[str, Any]]
    domains: dict[str, BusinessDomain]
    doc_to_domains: dict[str, list[str]]
    domain_to_docs: dict[str, set[str]]
    doc_titles: dict[str, str]
    rules: list[OntologyRule]
    schema_rules: list[dict[str, Any]]
    constraints: list[OntologyConstraint]
    entities: list[EntityInstance]
    abox_links: list[Any]
    conflicts: list[dict[str, Any]]
    dangling_references: list[dict[str, Any]]
    type_ancestors_map: dict[str, set[str]]
    has_non_seed_classes: bool


# ---------------------------------------------------------------------------
# OntologySchemaReasoner
# ---------------------------------------------------------------------------


class OntologySchemaReasoner:
    """Cached TBox index & deterministic ontology reasoning engine."""

    def __init__(
        self,
        db: Database,
        graph_store: OntologyGraphStore,
        *,
        evaluator: ConstraintEvaluator | None = None,
    ) -> None:
        self.db = db
        self.graph_store = graph_store
        self.evaluator = evaluator or ConstraintEvaluator()
        self._lock = threading.RLock()
        self._cache_key: tuple[Any, ...] | None = None
        self._cached_index: _TBoxIndex | None = None

    # -- Cache & Index Building --

    def _compute_cache_key(
        self,
    ) -> tuple[int, tuple[tuple[str, str, str, str], ...], list[dict[str, Any]]]:
        rev = self.graph_store.get_ontology_revision()
        pkgs = self.db.list_document_linkml_packages()
        fp = tuple(
            (
                p["document_id"],
                p["updated_at"],
                p["schema_id"],
                hashlib.sha1(p["schema_yaml"].encode("utf-8")).hexdigest()[:12],
            )
            for p in pkgs
        )
        return rev, fp, pkgs

    def _get_index(self) -> _TBoxIndex:
        with self._lock:
            rev, fp, pkgs = self._compute_cache_key()
            key = (rev, fp)
            if self._cache_key == key and self._cached_index is not None:
                return self._cached_index
            idx = self._build_index(rev, pkgs)
            self._cache_key = key
            self._cached_index = idx
            return idx

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cache_key = None
            self._cached_index = None

    def get_type_ancestors_map(self) -> dict[str, set[str]]:
        """Return ``{class_name: {ancestor_class_names...}}`` for inheritance-aware matching."""
        return self._get_index().type_ancestors_map

    def has_tbox_schema(self, *, domain: str | None = None) -> bool:
        """Return True when imported LinkML packages or non-seed TBox schema definitions exist."""
        idx = self._get_index()
        if domain and domain.strip():
            dom_low = domain.strip().lower()
            has_pkg = any(dom_low in [d.lower() for d in p["domains"]] for p in idx.packages)
            if has_pkg:
                return True
            has_cls = any(
                not c.is_default_seed and dom_low in [d.lower() for d in c.domains]
                for c in idx.classes.values()
            )
            has_lt = any(
                dom_low in [d.lower() for d in lt["domains"]] for lt in idx.link_types.values()
            )
            return has_cls or has_lt
        if idx.packages or idx.link_types:
            return True
        return idx.has_non_seed_classes

    def _build_index(self, rev: int, pkgs: list[dict[str, Any]]) -> _TBoxIndex:
        docs = self.db.list_documents()
        doc_titles = {d.id: d.title for d in docs}
        domains_list = self.graph_store.list_domains()
        domains_map = {d.api_name: d for d in domains_list}

        doc_to_domains: dict[str, list[str]] = {}
        domain_to_docs: dict[str, set[str]] = {}
        for link in self.graph_store.list_all_document_domains():
            doc_to_domains.setdefault(link.document_id, []).append(link.domain_api_name)
            domain_to_docs.setdefault(link.domain_api_name, set()).add(link.document_id)
        for dom in domains_list:
            for did in dom.source_doc_ids:
                if did in doc_titles:
                    domain_to_docs.setdefault(dom.api_name, set()).add(did)
                    if dom.api_name not in doc_to_domains.get(did, []):
                        doc_to_domains.setdefault(did, []).append(dom.api_name)

        entities = self.graph_store.list_entities()
        abox_links = self.graph_store.list_links()
        rules = self.graph_store.list_rules()
        constraints = self.graph_store.list_constraints()
        stored_otypes = self.graph_store.list_types()
        stored_ltypes = self.graph_store.list_link_types()

        inst_counts: Counter[str] = Counter(e.entity_type for e in entities)
        link_counts: Counter[str] = Counter(lk.relation_type.upper() for lk in abox_links)

        classes: dict[str, _TBoxClass] = {}
        slots_catalog: dict[str, dict[str, Any]] = {}
        enums_catalog: dict[str, dict[str, Any]] = {}
        link_types_catalog: dict[str, dict[str, Any]] = {}
        packages_out: list[dict[str, Any]] = []
        raw_schemas: dict[str, dict[str, Any]] = {}
        schema_rules_all: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        dangling_refs: list[dict[str, Any]] = []

        # Track per-package definitions to detect cross-package conflicts
        slot_origin_types: dict[
            tuple[str, str], list[tuple[str, str, float | None, float | None]]
        ] = {}
        class_origin_isa: dict[str, list[tuple[str, str]]] = {}
        enum_origin_vals: dict[str, list[tuple[str, set[str]]]] = {}

        # 1. Seed LinkTypes from SQLite OntologyGraphStore
        for lt in stored_ltypes:
            api = lt.api_name.strip().upper()
            link_types_catalog[api] = {
                "api_name": api,
                "display_name": lt.display_name or api.replace("_", " ").title(),
                "description": lt.description,
                "source_object_types": list(lt.source_object_types),
                "target_object_types": list(lt.target_object_types),
                "declared_source_types": [],
                "declared_target_types": [],
                "cardinality": lt.cardinality,
                "allowed_statuses": list(lt.allowed_statuses) or [LinkStatus.ACTIVE.value],
                "domains": list(lt.domain_api_names),
                "source_doc_ids": list(lt.source_doc_ids),
                "link_count": link_counts.get(api, 0),
                "slot_name": "",
                "required": False,
                "multivalued": lt.cardinality not in {"ONE_TO_ONE", "MANY_TO_ONE"},
            }

        # 2. Parse all persisted document_linkml_packages (oldest -> newest so latest enriches)
        for pkg in reversed(pkgs):
            doc_id = pkg["document_id"]
            raw_yaml = pkg["schema_yaml"]
            if not raw_yaml.strip():
                continue
            try:
                parsed = yaml.safe_load(raw_yaml)
            except yaml.YAMLError:
                continue
            if not isinstance(parsed, dict) or not parsed:
                continue

            raw_schemas[doc_id] = parsed
            pkg_domains = list(doc_to_domains.get(doc_id, []))
            schema_id = str(pkg["schema_id"] or parsed.get("id") or "").strip()
            schema_name = str(pkg["schema_name"] or parsed.get("name") or doc_id).strip()
            default_range = str(parsed.get("default_range") or "string").strip() or "string"

            classes_dict = parsed.get("classes") if isinstance(parsed.get("classes"), dict) else {}
            slots_dict = parsed.get("slots") if isinstance(parsed.get("slots"), dict) else {}
            enums_dict = parsed.get("enums") if isinstance(parsed.get("enums"), dict) else {}

            # 2a. Enums
            pkg_enums = extract_schema_enums(parsed)
            pkg_enum_names: list[str] = []
            for en in pkg_enums:
                ename = en["name"]
                pkg_enum_names.append(ename)
                val_texts = {v["text"] for v in en["values"]}
                enum_origin_vals.setdefault(ename, []).append((schema_name, val_texts))
                existing_en = enums_catalog.get(ename)
                if existing_en is None:
                    enums_catalog[ename] = {
                        "name": ename,
                        "description": en["description"],
                        "values": list(en["values"]),
                        "value_count": len(en["values"]),
                        "used_by_slots": [],
                        "used_by_classes": [],
                        "domains": list(pkg_domains),
                        "source_doc_ids": [doc_id],
                    }
                else:
                    if en["description"] and not existing_en["description"]:
                        existing_en["description"] = en["description"]
                    existing_by_text = {v["text"]: v for v in existing_en["values"]}
                    for v in en["values"]:
                        if v["text"] not in existing_by_text:
                            existing_en["values"].append(v)
                        else:
                            prev_v = existing_by_text[v["text"]]
                            if v["description"] and not prev_v["description"]:
                                prev_v["description"] = v["description"]
                            if v["meaning"] and not prev_v["meaning"]:
                                prev_v["meaning"] = v["meaning"]
                    existing_en["value_count"] = len(existing_en["values"])
                    existing_en["domains"] = _merge_unique(existing_en["domains"], pkg_domains)
                    existing_en["source_doc_ids"] = _merge_unique(
                        existing_en["source_doc_ids"], [doc_id]
                    )

            # 2b. Schema-level & class-level rules
            pkg_rules = extract_schema_rules(parsed)
            for sr in pkg_rules:
                schema_rules_all.append(
                    {
                        **sr,
                        "document_id": doc_id,
                        "schema_name": schema_name,
                        "domains": list(pkg_domains),
                    }
                )

            # 2c. Top-level slots
            for s_name, s_raw in slots_dict.items():
                s_key = str(s_name).strip()
                if not s_key:
                    continue
                s_def = s_raw if isinstance(s_raw, dict) else {}
                rng = str(s_def.get("range") or default_range).strip() or "string"
                is_rel = (
                    rng in classes_dict and rng not in enums_dict and rng not in _HELPER_CLASS_NAMES
                )
                enum_name = rng if rng in enums_dict else ""
                enum_vals = (
                    [v["text"] for v in enums_catalog[enum_name]["values"]]
                    if enum_name and enum_name in enums_catalog
                    else []
                )
                vtype = (
                    "enum"
                    if enum_name
                    else (rng if is_rel else _RANGE_TO_VALUE_TYPE.get(rng.lower(), "string"))
                )
                min_v = _to_optional_float(s_def.get("minimum_value"))
                max_v = _to_optional_float(s_def.get("maximum_value"))
                slot_entry = {
                    "name": s_key,
                    "title": str(s_def.get("title") or "").strip(),
                    "description": str(s_def.get("description") or "").strip(),
                    "range": rng,
                    "value_type": vtype,
                    "required": bool(s_def.get("required", False)),
                    "identifier": bool(s_def.get("identifier", False)),
                    "multivalued": bool(s_def.get("multivalued", False)),
                    "min_value": min_v,
                    "max_value": max_v,
                    "pattern": str(s_def.get("pattern") or "").strip(),
                    "unit": _extract_unit_from_defs(s_def, {}),
                    "enum_name": enum_name,
                    "enum_values": enum_vals,
                    "examples": _extract_examples(s_def, {}),
                    "is_relation": is_rel,
                    "used_by_classes": [],
                    "domains": list(pkg_domains),
                    "source_doc_ids": [doc_id],
                }
                if enum_name and enum_name in enums_catalog:
                    enums_catalog[enum_name]["used_by_slots"] = _merge_unique(
                        enums_catalog[enum_name]["used_by_slots"], [s_key]
                    )
                if s_key not in slots_catalog:
                    slots_catalog[s_key] = slot_entry
                else:
                    prev_s = slots_catalog[s_key]
                    if slot_entry["description"] and not prev_s["description"]:
                        prev_s["description"] = slot_entry["description"]
                    if slot_entry["title"] and not prev_s["title"]:
                        prev_s["title"] = slot_entry["title"]
                    if prev_s["range"] == "string" and slot_entry["range"] != "string":
                        prev_s["range"] = slot_entry["range"]
                        prev_s["value_type"] = slot_entry["value_type"]
                    prev_s["required"] = prev_s["required"] or slot_entry["required"]
                    prev_s["identifier"] = prev_s["identifier"] or slot_entry["identifier"]
                    prev_s["multivalued"] = prev_s["multivalued"] or slot_entry["multivalued"]
                    if slot_entry["min_value"] is not None:
                        prev_s["min_value"] = slot_entry["min_value"]
                    if slot_entry["max_value"] is not None:
                        prev_s["max_value"] = slot_entry["max_value"]
                    if slot_entry["pattern"] and not prev_s["pattern"]:
                        prev_s["pattern"] = slot_entry["pattern"]
                    if slot_entry["unit"] and not prev_s["unit"]:
                        prev_s["unit"] = slot_entry["unit"]
                    if slot_entry["enum_name"] and not prev_s["enum_name"]:
                        prev_s["enum_name"] = slot_entry["enum_name"]
                    prev_s["enum_values"] = _merge_unique(
                        prev_s["enum_values"], slot_entry["enum_values"]
                    )
                    prev_s["examples"] = _merge_unique(prev_s["examples"], slot_entry["examples"])
                    prev_s["is_relation"] = prev_s["is_relation"] or slot_entry["is_relation"]
                    prev_s["domains"] = _merge_unique(prev_s["domains"], pkg_domains)
                    prev_s["source_doc_ids"] = _merge_unique(prev_s["source_doc_ids"], [doc_id])

            # 2d. Classes (including abstract domain classes, skipping pure helper containers)
            pkg_class_names: list[str] = []
            for cls_name, cls_raw in classes_dict.items():
                cls_key = str(cls_name).strip()
                if not cls_key:
                    continue
                cls_def = cls_raw if isinstance(cls_raw, dict) else {}
                is_helper = cls_key in _HELPER_CLASS_NAMES or (
                    bool(cls_def.get("tree_root")) and cls_key in _HELPER_CLASS_NAMES
                )
                if is_helper and inst_counts.get(cls_key, 0) == 0:
                    continue
                pkg_class_names.append(cls_key)

                cls_ann = (
                    cls_def.get("annotations")
                    if isinstance(cls_def.get("annotations"), dict)
                    else {}
                )
                raw_is_a = str(cls_def.get("is_a") or "").strip()
                eff_is_a = "" if raw_is_a in _HELPER_CLASS_NAMES else raw_is_a
                if eff_is_a:
                    class_origin_isa.setdefault(cls_key, []).append((schema_name, eff_is_a))

                raw_mixins = cls_def.get("mixins")
                mixins_list: list[str] = []
                if isinstance(raw_mixins, list):
                    mixins_list = [
                        str(m).strip()
                        for m in raw_mixins
                        if str(m or "").strip() and str(m).strip() not in _HELPER_CLASS_NAMES
                    ]
                elif (
                    isinstance(raw_mixins, str)
                    and raw_mixins.strip()
                    and raw_mixins.strip() not in _HELPER_CLASS_NAMES
                ):
                    mixins_list = [raw_mixins.strip()]

                display_name = str(
                    cls_ann.get("doc_tor_display_name") or cls_def.get("title") or cls_key
                ).strip()
                desc = str(cls_def.get("description") or "").strip()
                is_abs = bool(cls_def.get("abstract", False))
                is_root = bool(cls_def.get("tree_root", False))

                tcls = classes.get(cls_key)
                if tcls is None:
                    tcls = _TBoxClass(
                        name=cls_key,
                        api_name=cls_key,
                        display_name=display_name or cls_key,
                        description=desc,
                        is_a=eff_is_a,
                        mixins=mixins_list,
                        abstract=is_abs,
                        tree_root=is_root,
                        is_default_seed=False,
                        from_linkml_package=True,
                        domains=list(pkg_domains),
                        source_doc_ids=[doc_id],
                        package_names=[schema_name],
                        instance_count=inst_counts.get(cls_key, 0),
                    )
                    classes[cls_key] = tcls
                else:
                    tcls.from_linkml_package = True
                    tcls.is_default_seed = False
                    if desc and not tcls.description:
                        tcls.description = desc
                    if display_name and display_name != cls_key and tcls.display_name == cls_key:
                        tcls.display_name = display_name
                    if eff_is_a and not tcls.is_a:
                        tcls.is_a = eff_is_a
                    tcls.mixins = _merge_unique(tcls.mixins, mixins_list)
                    tcls.abstract = tcls.abstract or is_abs
                    tcls.tree_root = tcls.tree_root or is_root
                    tcls.domains = _merge_unique(tcls.domains, pkg_domains)
                    tcls.source_doc_ids = _merge_unique(tcls.source_doc_ids, [doc_id])
                    tcls.package_names = _merge_unique(tcls.package_names, [schema_name])

                # Collect own slots + inline attributes + slot_usage overrides
                direct_slot_names: list[str] = []
                for s_item in cls_def.get("slots") or []:
                    s_str = str(s_item or "").strip()
                    if s_str and s_str not in direct_slot_names:
                        direct_slot_names.append(s_str)

                inline_attrs = (
                    cls_def.get("attributes") if isinstance(cls_def.get("attributes"), dict) else {}
                )
                for a_name in inline_attrs:
                    a_str = str(a_name).strip()
                    if a_str and a_str not in direct_slot_names:
                        direct_slot_names.append(a_str)

                slot_usage = (
                    cls_def.get("slot_usage") if isinstance(cls_def.get("slot_usage"), dict) else {}
                )
                for u_name, u_val in slot_usage.items():
                    u_str = str(u_name).strip()
                    if u_str and isinstance(u_val, dict):
                        tcls.slot_usage_overrides[u_str] = {
                            **tcls.slot_usage_overrides.get(u_str, {}),
                            **u_val,
                        }

                for s_name in direct_slot_names:
                    top_s = slots_dict.get(s_name)
                    s_def = dict(top_s) if isinstance(top_s, dict) else {}
                    if s_name in inline_attrs and isinstance(inline_attrs[s_name], dict):
                        s_def = {**s_def, **inline_attrs[s_name]}
                    u_def = (
                        slot_usage.get(s_name) if isinstance(slot_usage.get(s_name), dict) else {}
                    )

                    rng = (
                        str(u_def.get("range") or s_def.get("range") or default_range).strip()
                        or "string"
                    )
                    is_id = bool(
                        u_def["identifier"]
                        if u_def.get("identifier") is not None
                        else s_def.get("identifier", False)
                    )
                    if is_id and s_name not in tcls.identifier_slots:
                        tcls.identifier_slots.append(s_name)

                    is_req = bool(
                        u_def["required"]
                        if u_def.get("required") is not None
                        else s_def.get("required", False)
                    )
                    is_mv = bool(
                        u_def["multivalued"]
                        if u_def.get("multivalued") is not None
                        else s_def.get("multivalued", False)
                    )
                    min_v = _to_optional_float(
                        u_def["minimum_value"]
                        if u_def.get("minimum_value") is not None
                        else s_def.get("minimum_value")
                    )
                    max_v = _to_optional_float(
                        u_def["maximum_value"]
                        if u_def.get("maximum_value") is not None
                        else s_def.get("maximum_value")
                    )
                    pat = str(u_def.get("pattern") or s_def.get("pattern") or "").strip()
                    unit_str = _extract_unit_from_defs(s_def, u_def)
                    examples = _extract_examples(s_def, u_def)
                    s_desc = str(
                        u_def.get("description")
                        or s_def.get("description")
                        or u_def.get("title")
                        or s_def.get("title")
                        or ""
                    ).strip()

                    is_rel_slot = (
                        rng in classes_dict
                        and rng not in enums_dict
                        and rng not in _HELPER_CLASS_NAMES
                    )
                    enum_name = rng if rng in enums_dict else ""
                    enum_vals = (
                        [v["text"] for v in enums_catalog[enum_name]["values"]]
                        if enum_name and enum_name in enums_catalog
                        else []
                    )
                    vtype = (
                        "enum"
                        if enum_name
                        else (
                            rng if is_rel_slot else _RANGE_TO_VALUE_TYPE.get(rng.lower(), "string")
                        )
                    )

                    slot_origin_types.setdefault((cls_key, s_name), []).append(
                        (schema_name, rng, min_v, max_v)
                    )

                    # Register/update in global slots catalog (for inline attributes too)
                    if s_name not in slots_catalog:
                        slots_catalog[s_name] = {
                            "name": s_name,
                            "title": str(s_def.get("title") or "").strip(),
                            "description": s_desc,
                            "range": rng,
                            "value_type": vtype,
                            "required": is_req,
                            "identifier": is_id,
                            "multivalued": is_mv,
                            "min_value": min_v,
                            "max_value": max_v,
                            "pattern": pat,
                            "unit": unit_str,
                            "enum_name": enum_name,
                            "enum_values": enum_vals,
                            "examples": examples,
                            "is_relation": is_rel_slot,
                            "used_by_classes": [cls_key],
                            "domains": list(pkg_domains),
                            "source_doc_ids": [doc_id],
                        }
                    else:
                        slots_catalog[s_name]["used_by_classes"] = _merge_unique(
                            slots_catalog[s_name]["used_by_classes"], [cls_key]
                        )

                    if enum_name and enum_name in enums_catalog:
                        enums_catalog[enum_name]["used_by_slots"] = _merge_unique(
                            enums_catalog[enum_name]["used_by_slots"], [s_name]
                        )
                        enums_catalog[enum_name]["used_by_classes"] = _merge_unique(
                            enums_catalog[enum_name]["used_by_classes"], [cls_key]
                        )

                    if is_rel_slot:
                        rel_api = _normalize_relation_type(s_def.get("title") or s_name)
                        tcls.own_relations = _merge_unique(tcls.own_relations, [rel_api])
                        if is_req:
                            tcls.required_relation_slots.append(
                                {
                                    "slot_name": s_name,
                                    "relation_type": rel_api,
                                    "target_type": rng,
                                    "multivalued": is_mv,
                                }
                            )
                        card = "ONE_TO_MANY" if is_mv else "ONE_TO_ONE"
                        if rel_api not in link_types_catalog:
                            link_types_catalog[rel_api] = {
                                "api_name": rel_api,
                                "display_name": str(s_def.get("title") or "").strip()
                                or rel_api.replace("_", " ").title(),
                                "description": s_desc,
                                "source_object_types": [cls_key],
                                "target_object_types": [rng],
                                "declared_source_types": [cls_key],
                                "declared_target_types": [rng],
                                "cardinality": card,
                                "allowed_statuses": [LinkStatus.ACTIVE.value],
                                "domains": list(pkg_domains),
                                "source_doc_ids": [doc_id],
                                "link_count": link_counts.get(rel_api, 0),
                                "slot_name": s_name,
                                "required": is_req,
                                "multivalued": is_mv,
                            }
                        else:
                            lt_entry = link_types_catalog[rel_api]
                            lt_entry["source_object_types"] = _merge_unique(
                                lt_entry["source_object_types"], [cls_key]
                            )
                            lt_entry["target_object_types"] = _merge_unique(
                                lt_entry["target_object_types"], [rng]
                            )
                            lt_entry["declared_source_types"] = _merge_unique(
                                lt_entry["declared_source_types"], [cls_key]
                            )
                            lt_entry["declared_target_types"] = _merge_unique(
                                lt_entry["declared_target_types"], [rng]
                            )
                            lt_entry["domains"] = _merge_unique(lt_entry["domains"], pkg_domains)
                            lt_entry["source_doc_ids"] = _merge_unique(
                                lt_entry["source_doc_ids"], [doc_id]
                            )
                            if not lt_entry["slot_name"]:
                                lt_entry["slot_name"] = s_name
                            if s_desc and not lt_entry["description"]:
                                lt_entry["description"] = s_desc
                            lt_entry["required"] = lt_entry["required"] or is_req
                            lt_entry["multivalued"] = lt_entry["multivalued"] or is_mv
                    elif s_name not in _ENTITY_META_SLOTS:
                        tcls.own_slots[s_name] = {
                            "name": s_name,
                            "value_type": vtype,
                            "range": rng,
                            "description": s_desc,
                            "required": is_req,
                            "identifier": is_id,
                            "unit": unit_str,
                            "min_value": min_v,
                            "max_value": max_v,
                            "enum_name": enum_name,
                            "enum_values": enum_vals,
                            "pattern": pat,
                            "multivalued": is_mv,
                            "examples": examples,
                            "inherited_from": None,
                        }

            packages_out.append(
                {
                    "document_id": doc_id,
                    "document_title": doc_titles.get(doc_id, doc_id),
                    "schema_id": schema_id,
                    "schema_name": schema_name,
                    "title": str(parsed.get("title") or "").strip(),
                    "description": str(parsed.get("description") or "").strip(),
                    "version": str(parsed.get("version") or "").strip(),
                    "import_mode": pkg["import_mode"],
                    "domains": pkg_domains,
                    "updated_at": pkg["updated_at"],
                    "class_count": len(pkg_class_names),
                    "slot_count": len(slots_dict),
                    "enum_count": len(pkg_enum_names),
                    "schema_rule_count": len(pkg_rules),
                    "classes": pkg_class_names,
                    "enums": pkg_enum_names,
                }
            )

        # Keep packages ordered newest-first (matching list_document_linkml_packages)
        packages_out.reverse()

        # 3. Merge SQLite OntologyTypes into TBox classes
        for ot in stored_otypes:
            cls_key = ot.name.strip()
            if not cls_key:
                continue
            is_seed = (
                cls_key in _DEFAULT_SEED_TYPE_NAMES
                and not ot.source_doc_ids
                and not ot.domain_api_names
                and inst_counts.get(cls_key, 0) == 0
                and cls_key not in classes
            )
            tcls = classes.get(cls_key)
            if tcls is None:
                tcls = _TBoxClass(
                    name=cls_key,
                    api_name=ot.api_name or cls_key,
                    display_name=ot.display_name or cls_key,
                    description=ot.description,
                    is_default_seed=is_seed,
                    from_linkml_package=False,
                    domains=list(ot.domain_api_names),
                    source_doc_ids=list(ot.source_doc_ids),
                    instance_count=inst_counts.get(cls_key, 0),
                )
                classes[cls_key] = tcls
            else:
                if ot.description and not tcls.description:
                    tcls.description = ot.description
                if ot.display_name and ot.display_name != cls_key and tcls.display_name == cls_key:
                    tcls.display_name = ot.display_name
                tcls.domains = _merge_unique(tcls.domains, list(ot.domain_api_names))
                tcls.source_doc_ids = _merge_unique(tcls.source_doc_ids, list(ot.source_doc_ids))
                tcls.instance_count = inst_counts.get(cls_key, 0)

            tcls.own_relations = _merge_unique(tcls.own_relations, list(ot.allowed_relations))

            # Merge PropertySpecs not already populated from LinkML package
            for prop in ot.properties:
                if prop.name in _ENTITY_META_SLOTS:
                    continue
                if prop.name not in tcls.own_slots and not tcls.from_linkml_package:
                    tcls.own_slots[prop.name] = {
                        "name": prop.name,
                        "value_type": prop.value_type,
                        "range": prop.value_type,
                        "description": prop.description,
                        "required": prop.required,
                        "identifier": False,
                        "unit": prop.unit,
                        "min_value": prop.min_value,
                        "max_value": prop.max_value,
                        "enum_name": "",
                        "enum_values": list(prop.enum_values),
                        "pattern": prop.pattern,
                        "multivalued": prop.multivalued,
                        "examples": list(prop.examples),
                        "inherited_from": None,
                    }
                    if not is_seed and prop.name not in slots_catalog:
                        slots_catalog[prop.name] = {
                            "name": prop.name,
                            "title": "",
                            "description": prop.description,
                            "range": prop.value_type,
                            "value_type": prop.value_type,
                            "required": prop.required,
                            "identifier": False,
                            "multivalued": prop.multivalued,
                            "min_value": prop.min_value,
                            "max_value": prop.max_value,
                            "pattern": prop.pattern,
                            "unit": prop.unit,
                            "enum_name": "",
                            "enum_values": list(prop.enum_values),
                            "examples": list(prop.examples),
                            "is_relation": False,
                            "used_by_classes": [cls_key],
                            "domains": list(ot.domain_api_names),
                            "source_doc_ids": list(ot.source_doc_ids),
                        }
                    elif not is_seed and prop.name in slots_catalog:
                        slots_catalog[prop.name]["used_by_classes"] = _merge_unique(
                            slots_catalog[prop.name]["used_by_classes"], [cls_key]
                        )

        # 4. Resolve inheritance graph (ancestors, descendants, direct_children) + effective slots
        def _resolve_ancestors(cls_name: str) -> list[str]:
            ordered: list[str] = []
            visited: set[str] = {cls_name}
            queue: deque[str] = deque()
            node = classes.get(cls_name)
            if node is None:
                return []
            if node.is_a:
                queue.append(node.is_a)
            for mx in node.mixins:
                queue.append(mx)
            while queue:
                curr = queue.popleft()
                if not curr or curr in visited or curr in _HELPER_CLASS_NAMES:
                    continue
                visited.add(curr)
                ordered.append(curr)
                parent_node = classes.get(curr)
                if parent_node is not None:
                    if parent_node.is_a:
                        queue.append(parent_node.is_a)
                    for pmx in parent_node.mixins:
                        queue.append(pmx)
            return ordered

        type_ancestors_map: dict[str, set[str]] = {}
        for cls_name, tcls in classes.items():
            ancs = _resolve_ancestors(cls_name)
            tcls.ancestors = ancs
            if ancs:
                type_ancestors_map[cls_name] = set(ancs)
                type_ancestors_map[normalize_entity_name(cls_name)] = set(ancs)
            if tcls.is_a and tcls.is_a in classes:
                parent_cls = classes[tcls.is_a]
                if cls_name not in parent_cls.direct_children:
                    parent_cls.direct_children.append(cls_name)
            for anc in ancs:
                if anc in classes and cls_name not in classes[anc].descendants:
                    classes[anc].descendants.append(cls_name)

        for tcls in classes.values():
            tcls.direct_children.sort()
            tcls.descendants.sort()

        # Compute own_properties, effective_properties (applying slot_usage overrides),
        # effective_relations, and inherited identifier_slots for every class
        for cls_name, tcls in classes.items():
            tcls.own_properties = sorted(
                tcls.own_slots.values(), key=lambda p: str(p["name"]).lower()
            )
            eff_map: dict[str, dict[str, Any]] = {}
            eff_rels: list[str] = []
            eff_id_slots: list[str] = []
            eff_req_rels: list[dict[str, Any]] = []

            # Walk ancestors farthest -> closest so closer ancestors override farther ones
            for anc_name in reversed(tcls.ancestors):
                anc_cls = classes.get(anc_name)
                if anc_cls is None:
                    continue
                for id_s in anc_cls.identifier_slots:
                    if id_s not in eff_id_slots:
                        eff_id_slots.append(id_s)
                for p in anc_cls.own_properties:
                    copied = dict(p)
                    copied["inherited_from"] = anc_name
                    eff_map[p["name"]] = copied
                for u_name, u_def in anc_cls.slot_usage_overrides.items():
                    if u_name in eff_map:
                        eff_map[u_name] = self._apply_slot_usage_override(
                            eff_map[u_name], u_def, enums_catalog
                        )
                eff_rels = _merge_unique(eff_rels, anc_cls.own_relations)
                eff_req_rels.extend(anc_cls.required_relation_slots)

            # Own slots override inherited ones
            for id_s in tcls.identifier_slots:
                if id_s not in eff_id_slots:
                    eff_id_slots.append(id_s)
            for p in tcls.own_properties:
                eff_map[p["name"]] = dict(p)
            for u_name, u_def in tcls.slot_usage_overrides.items():
                if u_name in eff_map:
                    eff_map[u_name] = self._apply_slot_usage_override(
                        eff_map[u_name], u_def, enums_catalog
                    )
            eff_rels = _merge_unique(eff_rels, tcls.own_relations)
            eff_req_rels.extend(tcls.required_relation_slots)

            # Also include any LinkType declaring cls_name or an ancestor as source
            cls_and_ancs = {cls_name, *tcls.ancestors}
            for lt_api, lt_def in link_types_catalog.items():
                if any(st in cls_and_ancs for st in lt_def["source_object_types"]):
                    eff_rels = _merge_unique(eff_rels, [lt_api])

            tcls.identifier_slots = eff_id_slots
            tcls.effective_properties = sorted(
                eff_map.values(), key=lambda p: str(p["name"]).lower()
            )
            tcls.effective_relations = sorted(eff_rels)
            # Deduplicate required_relation_slots
            seen_req_rels: set[str] = set()
            dedup_req_rels: list[dict[str, Any]] = []
            for rr in eff_req_rels:
                if rr["relation_type"] not in seen_req_rels:
                    seen_req_rels.add(rr["relation_type"])
                    dedup_req_rels.append(rr)
            tcls.required_relation_slots = dedup_req_rels

        # 5. Detect cross-package conflicts & dangling references
        for cls_key, entries in class_origin_isa.items():
            distinct_parents = {p for _, p in entries if p}
            if len(distinct_parents) > 1:
                conflicts.append(
                    {
                        "kind": "conflicting_is_a",
                        "target": cls_key,
                        "details": [
                            {"package": pkg_n, "is_a": parent} for pkg_n, parent in entries
                        ],
                        "message": (
                            f"Class '{cls_key}' declares conflicting is_a superclasses "
                            f"{sorted(distinct_parents)} across imported LinkML packages."
                        ),
                    }
                )

        for (cls_key, s_name), entries in slot_origin_types.items():
            if len(entries) <= 1:
                continue
            ranges = {r for _, r, _, _ in entries if r}
            if len(ranges) > 1:
                conflicts.append(
                    {
                        "kind": "slot_range_conflict",
                        "target": f"{cls_key}.{s_name}",
                        "details": [{"package": pkg_n, "range": r} for pkg_n, r, _, _ in entries],
                        "message": (
                            f"Slot '{cls_key}.{s_name}' declares conflicting ranges "
                            f"{sorted(ranges)} across packages."
                        ),
                    }
                )
            mins = [lo for _, _, lo, _ in entries if lo is not None]
            maxs = [hi for _, _, _, hi in entries if hi is not None]
            if mins and maxs and max(mins) > min(maxs):
                conflicts.append(
                    {
                        "kind": "incompatible_numeric_bounds",
                        "target": f"{cls_key}.{s_name}",
                        "details": [
                            {"package": pkg_n, "min_value": lo, "max_value": hi}
                            for pkg_n, _, lo, hi in entries
                        ],
                        "message": (
                            f"Slot '{cls_key}.{s_name}' has incompatible bounds across packages: "
                            f"max(minimum_value)={max(mins):g} > min(maximum_value)={min(maxs):g}."
                        ),
                    }
                )
            elif (len(set(mins)) > 1) or (len(set(maxs)) > 1):
                conflicts.append(
                    {
                        "kind": "divergent_numeric_bounds",
                        "target": f"{cls_key}.{s_name}",
                        "details": [
                            {"package": pkg_n, "min_value": lo, "max_value": hi}
                            for pkg_n, _, lo, hi in entries
                        ],
                        "message": (
                            f"Slot '{cls_key}.{s_name}' specifies different numeric bounds "
                            "across imported LinkML packages."
                        ),
                    }
                )

        for ename, entries in enum_origin_vals.items():
            if len(entries) <= 1:
                continue
            first_set = entries[0][1]
            if any(val_set != first_set for _, val_set in entries[1:]):
                conflicts.append(
                    {
                        "kind": "enum_value_divergence",
                        "target": ename,
                        "details": [
                            {"package": pkg_n, "values": sorted(vs)} for pkg_n, vs in entries
                        ],
                        "message": (
                            f"Enum '{ename}' defines divergent permissible_values across packages."
                        ),
                    }
                )

        for cls_key, tcls in classes.items():
            if tcls.is_a and tcls.is_a not in classes and tcls.is_a not in _HELPER_CLASS_NAMES:
                dangling_refs.append(
                    {
                        "kind": "undefined_is_a",
                        "source": cls_key,
                        "target": tcls.is_a,
                        "message": (
                            f"Class '{cls_key}' inherits from undefined class '{tcls.is_a}'."
                        ),
                    }
                )
            for mx in tcls.mixins:
                if mx not in classes and mx not in _HELPER_CLASS_NAMES:
                    dangling_refs.append(
                        {
                            "kind": "undefined_mixin",
                            "source": cls_key,
                            "target": mx,
                            "message": f"Class '{cls_key}' uses undefined mixin '{mx}'.",
                        }
                    )

        for s_name, s_def in slots_catalog.items():
            rng = s_def["range"]
            if (
                rng
                and rng.lower() not in _LINKML_BUILTIN_TYPES
                and rng not in classes
                and rng not in enums_catalog
                and rng not in _HELPER_CLASS_NAMES
            ):
                dangling_refs.append(
                    {
                        "kind": "undefined_slot_range",
                        "source": s_name,
                        "target": rng,
                        "message": f"Slot '{s_name}' references undefined range '{rng}'.",
                    }
                )

        has_non_seed = any(not c.is_default_seed for c in classes.values())

        return _TBoxIndex(
            revision=rev,
            classes=classes,
            link_types=link_types_catalog,
            enums=enums_catalog,
            slots=slots_catalog,
            packages=packages_out,
            raw_schemas=raw_schemas,
            domains=domains_map,
            doc_to_domains=doc_to_domains,
            domain_to_docs=domain_to_docs,
            doc_titles=doc_titles,
            rules=rules,
            schema_rules=schema_rules_all,
            constraints=constraints,
            entities=entities,
            abox_links=abox_links,
            conflicts=conflicts,
            dangling_references=dangling_refs,
            type_ancestors_map=type_ancestors_map,
            has_non_seed_classes=has_non_seed,
        )

    @staticmethod
    def _apply_slot_usage_override(
        prop: dict[str, Any],
        u_def: dict[str, Any],
        enums_catalog: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        updated = dict(prop)
        if u_def.get("required") is not None:
            updated["required"] = bool(u_def["required"])
        if u_def.get("multivalued") is not None:
            updated["multivalued"] = bool(u_def["multivalued"])
        if u_def.get("minimum_value") is not None:
            updated["min_value"] = _to_optional_float(u_def["minimum_value"])
        if u_def.get("maximum_value") is not None:
            updated["max_value"] = _to_optional_float(u_def["maximum_value"])
        if u_def.get("pattern"):
            updated["pattern"] = str(u_def["pattern"]).strip()
        if u_def.get("description"):
            updated["description"] = str(u_def["description"]).strip()
        if u_def.get("range"):
            rng = str(u_def["range"]).strip()
            updated["range"] = rng
            if rng in enums_catalog:
                updated["enum_name"] = rng
                updated["enum_values"] = [v["text"] for v in enums_catalog[rng]["values"]]
                updated["value_type"] = "enum"
            else:
                updated["value_type"] = _RANGE_TO_VALUE_TYPE.get(rng.lower(), rng)
        return updated

    @staticmethod
    def _resolve_class_name(idx: _TBoxIndex, raw_name: str) -> str | None:
        cleaned = (raw_name or "").strip()
        if not cleaned:
            return None
        if cleaned in idx.classes:
            return cleaned
        low = cleaned.lower()
        norm = normalize_entity_name(cleaned)
        for cname, tcls in idx.classes.items():
            if cname.lower() == low or tcls.api_name.lower() == low:
                return cname
        for cname, tcls in idx.classes.items():
            if (
                normalize_entity_name(cname) == norm
                or normalize_entity_name(tcls.display_name) == norm
            ):
                return cname
        return None

    def _active_classes(
        self,
        idx: _TBoxIndex,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        include_seed_defaults: bool = False,
    ) -> dict[str, _TBoxClass]:
        dom_low = (domain or "").strip().lower()
        doc_clean = (document_id or "").strip()
        out: dict[str, _TBoxClass] = {}
        for cname, tcls in idx.classes.items():
            if (
                not include_seed_defaults
                and tcls.is_default_seed
                and (idx.has_non_seed_classes or dom_low or doc_clean)
            ):
                continue
            if dom_low and dom_low not in [d.lower() for d in tcls.domains]:
                continue
            if doc_clean and doc_clean not in tcls.source_doc_ids:
                continue
            out[cname] = tcls
        return out

    def _serialize_class(
        self,
        idx: _TBoxIndex,
        tcls: _TBoxClass,
        *,
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        cls_and_ancs = {normalize_entity_name(tcls.name)}
        if include_inherited:
            cls_and_ancs |= {normalize_entity_name(a) for a in tcls.ancestors}
        rule_count = sum(
            1
            for r in idx.rules
            if any(normalize_entity_name(s) in cls_and_ancs for s in r.subject_entities)
        )
        constraint_count = sum(
            1 for c in idx.constraints if normalize_entity_name(c.target_entity) in cls_and_ancs
        )
        props = tcls.effective_properties if include_inherited else tcls.own_properties
        return {
            "rid": f"ri.doc-tor.object-type.{tcls.api_name or tcls.name}",
            "name": tcls.name,
            "api_name": tcls.api_name,
            "display_name": tcls.display_name,
            "description": tcls.description,
            "is_a": tcls.is_a,
            "mixins": list(tcls.mixins),
            "abstract": tcls.abstract,
            "tree_root": tcls.tree_root,
            "ancestors": list(tcls.ancestors),
            "descendants": list(tcls.descendants),
            "direct_children": list(tcls.direct_children),
            "identifier_slots": list(tcls.identifier_slots),
            "own_properties": list(tcls.own_properties),
            "effective_properties": list(tcls.effective_properties),
            "properties": list(props),
            "allowed_relations": list(tcls.own_relations),
            "effective_relations": list(tcls.effective_relations),
            "domains": list(tcls.domains),
            "source_doc_ids": list(tcls.source_doc_ids),
            "package_names": list(tcls.package_names),
            "instance_count": tcls.instance_count,
            "rule_count": rule_count,
            "constraint_count": constraint_count,
        }

    # -----------------------------------------------------------------------
    # 1. TBox Schema Query + Convenience Enum / Package Catalogs
    # -----------------------------------------------------------------------

    def query_schema(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        object_type: str | None = None,
        query: str | None = None,
        kind: str = "all",
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        """Query the merged LinkML TBox across classes, link types, enums, slots, and packages."""
        idx = self._get_index()
        dom_low = (domain or "").strip().lower()
        doc_clean = (document_id or "").strip()
        q_folded = fold_cjk_variants((query or "").strip()).lower()
        norm_kind = (kind or "all").strip().lower()
        if norm_kind == "classes":
            norm_kind = "object_types"

        # Resolve optional object_type focus (allowing even default seed if explicitly named)
        focus_cls_name: str | None = None
        if object_type and object_type.strip():
            focus_cls_name = self._resolve_class_name(idx, object_type)

        scoped_classes = self._active_classes(
            idx,
            domain=domain,
            document_id=document_id,
            include_seed_defaults=bool(
                focus_cls_name and idx.classes[focus_cls_name].is_default_seed
            ),
        )
        if object_type and object_type.strip():
            if focus_cls_name and focus_cls_name in scoped_classes:
                scoped_classes = {focus_cls_name: scoped_classes[focus_cls_name]}
            elif focus_cls_name and focus_cls_name in idx.classes and not dom_low and not doc_clean:
                scoped_classes = {focus_cls_name: idx.classes[focus_cls_name]}
            else:
                scoped_classes = {}

        focus_type_closure: set[str] = set()
        if focus_cls_name and focus_cls_name in idx.classes:
            focus_type_closure.add(focus_cls_name)
            if include_inherited:
                focus_type_closure.update(idx.classes[focus_cls_name].ancestors)

        # ObjectTypes
        object_types_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "object_types"}:
            for tcls in scoped_classes.values():
                rec = self._serialize_class(idx, tcls, include_inherited=include_inherited)
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                rec["name"],
                                rec["display_name"],
                                rec["description"],
                                rec["is_a"],
                                " ".join(p["name"] for p in rec["properties"]),
                                " ".join(rec["effective_relations"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                object_types_out.append(rec)
            object_types_out.sort(key=lambda x: (x["abstract"], -x["instance_count"], x["name"]))

        # LinkTypes
        link_types_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "link_types"}:
            for lt in idx.link_types.values():
                if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                    continue
                if doc_clean and doc_clean not in lt["source_doc_ids"]:
                    continue
                if object_type and object_type.strip():
                    if not focus_type_closure:
                        continue
                    endpoints = set(lt["source_object_types"]) | set(lt["target_object_types"])
                    if not (endpoints & focus_type_closure):
                        continue
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                lt["api_name"],
                                lt["display_name"],
                                lt["description"],
                                lt["slot_name"],
                                " ".join(lt["source_object_types"]),
                                " ".join(lt["target_object_types"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                link_types_out.append({**lt, "rid": f"ri.doc-tor.link-type.{lt['api_name']}"})
            link_types_out.sort(key=lambda x: (-x["link_count"], x["api_name"]))

        # Enums
        enums_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "enums"}:
            for en in idx.enums.values():
                if dom_low and dom_low not in [d.lower() for d in en["domains"]]:
                    continue
                if doc_clean and doc_clean not in en["source_doc_ids"]:
                    continue
                if object_type and object_type.strip():
                    if not focus_type_closure:
                        continue
                    if not (set(en["used_by_classes"]) & focus_type_closure):
                        continue
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                en["name"],
                                en["description"],
                                " ".join(v["text"] for v in en["values"]),
                                " ".join(v["description"] for v in en["values"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                enums_out.append(dict(en))
            enums_out.sort(key=lambda x: x["name"])

        # Slots
        slots_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "slots"}:
            for s in idx.slots.values():
                if dom_low and dom_low not in [d.lower() for d in s["domains"]]:
                    continue
                if doc_clean and doc_clean not in s["source_doc_ids"]:
                    continue
                if object_type and object_type.strip():
                    if not focus_type_closure:
                        continue
                    if not (set(s["used_by_classes"]) & focus_type_closure):
                        continue
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                s["name"],
                                s["title"],
                                s["description"],
                                s["range"],
                                " ".join(s["used_by_classes"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                slots_out.append(dict(s))
            slots_out.sort(key=lambda x: x["name"])

        # Packages
        packages_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "packages"}:
            for pkg in idx.packages:
                if dom_low and dom_low not in [d.lower() for d in pkg["domains"]]:
                    continue
                if doc_clean and pkg["document_id"] != doc_clean:
                    continue
                if object_type and object_type.strip():
                    if not focus_type_closure:
                        continue
                    if not (set(pkg["classes"]) & focus_type_closure):
                        continue
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                pkg["document_id"],
                                pkg["document_title"],
                                pkg["schema_id"],
                                pkg["schema_name"],
                                pkg["title"],
                                pkg["description"],
                                " ".join(pkg["classes"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                packages_out.append(dict(pkg))

        return {
            "ontology_revision": idx.revision,
            "kind": norm_kind,
            "filters": {
                "domain": domain,
                "document_id": document_id,
                "object_type": object_type,
                "query": query,
                "include_inherited": include_inherited,
            },
            "counts": {
                "object_types": len(object_types_out),
                "link_types": len(link_types_out),
                "enums": len(enums_out),
                "slots": len(slots_out),
                "packages": len(packages_out),
            },
            "object_types": object_types_out,
            "link_types": link_types_out,
            "enums": enums_out,
            "slots": slots_out,
            "packages": packages_out,
        }

    def list_enums(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        res = self.query_schema(
            domain=domain,
            document_id=document_id,
            query=query,
            kind="enums",
        )
        return {
            "ontology_revision": res["ontology_revision"],
            "total_count": len(res["enums"]),
            "data": res["enums"],
        }

    def list_packages(
        self,
        *,
        document_id: str | None = None,
        domain: str | None = None,
    ) -> dict[str, Any]:
        res = self.query_schema(
            domain=domain,
            document_id=document_id,
            kind="packages",
        )
        return {
            "ontology_revision": res["ontology_revision"],
            "total_count": len(res["packages"]),
            "data": res["packages"],
        }

    # -----------------------------------------------------------------------
    # 2. Multi-Hop Schema Path Reasoning (LinkTypes + is_a / Inherited Edges)
    # -----------------------------------------------------------------------

    def reason_schema_paths(
        self,
        *,
        source_type: str,
        target_type: str,
        include_inheritance: bool = True,
        directed: bool = False,
        max_depth: int = 5,
        max_paths: int = 10,
        domain: str | None = None,
    ) -> dict[str, Any]:
        """Find multi-hop TBox reasoning paths between two ObjectTypes via LinkTypes + is_a."""
        idx = self._get_index()
        src_cls = self._resolve_class_name(idx, source_type)
        tgt_cls = self._resolve_class_name(idx, target_type)
        if src_cls is None or tgt_cls is None:
            missing = []
            if src_cls is None:
                missing.append(f"source_type '{source_type}'")
            if tgt_cls is None:
                missing.append(f"target_type '{target_type}'")
            return {
                "ontology_revision": idx.revision,
                "found": False,
                "source_type": src_cls or source_type,
                "target_type": tgt_cls or target_type,
                "include_inheritance": include_inheritance,
                "directed": directed,
                "max_depth": max_depth,
                "path_count": 0,
                "paths": [],
                "error": f"Unknown ObjectType(s) in TBox: {', '.join(missing)}.",
            }

        dom_low = (domain or "").strip().lower()
        scoped_class_names = set(
            self._active_classes(idx, domain=domain, include_seed_defaults=True).keys()
        )
        # Always include endpoints and their ancestors so inheritance bridges remain traversable
        scoped_class_names.update({src_cls, tgt_cls})
        if include_inheritance:
            scoped_class_names.update(idx.classes[src_cls].ancestors)
            scoped_class_names.update(idx.classes[tgt_cls].ancestors)

        # Build TBox adjacency multigraph
        # Edge dict: {to, edge_kind, relation_type, direction, cardinality,
        #             inherited_from, slot_name, required, description, priority}
        adj: dict[str, list[dict[str, Any]]] = {}
        seen_edge_sigs: set[tuple[str, str, str, str, str]] = set()

        def _add_edge(frm: str, edge: dict[str, Any]) -> None:
            sig = (
                frm,
                edge["to"],
                edge["edge_kind"],
                edge["relation_type"],
                edge["direction"],
            )
            if sig in seen_edge_sigs:
                return
            seen_edge_sigs.add(sig)
            adj.setdefault(frm, []).append(edge)

        # 2a. LinkType edges (direct + inherited from superclasses)
        for lt in idx.link_types.values():
            if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                continue
            direct_srcs = lt["declared_source_types"] or lt["source_object_types"]
            direct_tgts = lt["declared_target_types"] or lt["target_object_types"]
            for raw_src in direct_srcs:
                if raw_src not in idx.classes:
                    continue
                for raw_tgt in direct_tgts:
                    if raw_tgt not in idx.classes:
                        continue
                    # Direct edge
                    if raw_src in scoped_class_names and raw_tgt in scoped_class_names:
                        _add_edge(
                            raw_src,
                            {
                                "to": raw_tgt,
                                "edge_kind": "link_type",
                                "relation_type": lt["api_name"],
                                "direction": "outgoing",
                                "cardinality": lt["cardinality"],
                                "inherited_from": None,
                                "slot_name": lt["slot_name"],
                                "required": lt["required"],
                                "description": lt["description"],
                                "priority": 0,
                            },
                        )
                        if not directed:
                            _add_edge(
                                raw_tgt,
                                {
                                    "to": raw_src,
                                    "edge_kind": "link_type",
                                    "relation_type": lt["api_name"],
                                    "direction": "incoming",
                                    "cardinality": _invert_cardinality(lt["cardinality"]),
                                    "inherited_from": None,
                                    "slot_name": lt["slot_name"],
                                    "required": lt["required"],
                                    "description": lt["description"],
                                    "priority": 0,
                                },
                            )
                    # Inherited polymorphic edges for subclasses of raw_src / raw_tgt
                    if include_inheritance:
                        src_variants = [raw_src, *idx.classes[raw_src].descendants]
                        tgt_variants = [raw_tgt, *idx.classes[raw_tgt].descendants]
                        for sv in src_variants:
                            if sv not in scoped_class_names:
                                continue
                            for tv in tgt_variants:
                                if tv not in scoped_class_names:
                                    continue
                                if sv == raw_src and tv == raw_tgt:
                                    continue
                                inh_from = raw_src if sv != raw_src else raw_tgt
                                _add_edge(
                                    sv,
                                    {
                                        "to": tv,
                                        "edge_kind": "inherited_link_type",
                                        "relation_type": lt["api_name"],
                                        "direction": "outgoing",
                                        "cardinality": lt["cardinality"],
                                        "inherited_from": inh_from,
                                        "slot_name": lt["slot_name"],
                                        "required": lt["required"],
                                        "description": lt["description"],
                                        "priority": 1,
                                    },
                                )
                                if not directed:
                                    _add_edge(
                                        tv,
                                        {
                                            "to": sv,
                                            "edge_kind": "inherited_link_type",
                                            "relation_type": lt["api_name"],
                                            "direction": "incoming",
                                            "cardinality": _invert_cardinality(lt["cardinality"]),
                                            "inherited_from": inh_from,
                                            "slot_name": lt["slot_name"],
                                            "required": lt["required"],
                                            "description": lt["description"],
                                            "priority": 1,
                                        },
                                    )

        # 2b. Explicit is_a & mixin edges
        if include_inheritance:
            for cname in scoped_class_names:
                tcls = idx.classes.get(cname)
                if tcls is None:
                    continue
                if tcls.is_a and tcls.is_a in scoped_class_names:
                    _add_edge(
                        cname,
                        {
                            "to": tcls.is_a,
                            "edge_kind": "is_a",
                            "relation_type": "IS_A",
                            "direction": "outgoing",
                            "cardinality": "MANY_TO_ONE",
                            "inherited_from": None,
                            "slot_name": "is_a",
                            "required": True,
                            "description": f"{cname} inherits from {tcls.is_a}.",
                            "priority": 2,
                        },
                    )
                    if not directed:
                        _add_edge(
                            tcls.is_a,
                            {
                                "to": cname,
                                "edge_kind": "is_a",
                                "relation_type": "HAS_SUBCLASS",
                                "direction": "incoming",
                                "cardinality": "ONE_TO_MANY",
                                "inherited_from": None,
                                "slot_name": "is_a",
                                "required": False,
                                "description": f"{tcls.is_a} is specialized by subclass {cname}.",
                                "priority": 2,
                            },
                        )
                for mx in tcls.mixins:
                    if mx in scoped_class_names:
                        _add_edge(
                            cname,
                            {
                                "to": mx,
                                "edge_kind": "mixin",
                                "relation_type": "USES_MIXIN",
                                "direction": "outgoing",
                                "cardinality": "MANY_TO_ONE",
                                "inherited_from": None,
                                "slot_name": "mixins",
                                "required": False,
                                "description": f"{cname} mixes in {mx}.",
                                "priority": 2,
                            },
                        )
                        if not directed:
                            _add_edge(
                                mx,
                                {
                                    "to": cname,
                                    "edge_kind": "mixin",
                                    "relation_type": "MIXED_INTO",
                                    "direction": "incoming",
                                    "cardinality": "ONE_TO_MANY",
                                    "inherited_from": None,
                                    "slot_name": "mixins",
                                    "required": False,
                                    "description": f"Mixin {mx} is used by {cname}.",
                                    "priority": 2,
                                },
                            )

        for edges in adj.values():
            edges.sort(key=lambda e: (e["priority"], e["relation_type"], e["to"], e["direction"]))

        # Bounded BFS collecting simple paths ordered by fewest hops then edge priority
        raw_paths: list[tuple[list[str], list[dict[str, Any]]]] = []
        if src_cls == tgt_cls:
            # Check for 1-hop self-referential LinkTypes first
            for edge in adj.get(src_cls, []):
                if edge["to"] == tgt_cls:
                    raw_paths.append(([src_cls, tgt_cls], [edge]))
            if not raw_paths:
                raw_paths.append(([src_cls], []))
        else:
            queue: deque[tuple[str, list[str], list[dict[str, Any]]]] = deque(
                [(src_cls, [src_cls], [])]
            )
            max_expansions = 4000
            expansions = 0
            while queue and len(raw_paths) < max_paths * 3 and expansions < max_expansions:
                curr, nodes, steps = queue.popleft()
                if len(steps) >= max_depth:
                    continue
                expansions += 1
                for edge in adj.get(curr, []):
                    nxt = edge["to"]
                    if nxt in nodes:
                        continue
                    next_nodes = [*nodes, nxt]
                    next_steps = [*steps, {**edge, "from_type": curr, "to_type": nxt}]
                    if nxt == tgt_cls:
                        raw_paths.append((next_nodes, next_steps))
                    elif len(next_steps) < max_depth:
                        queue.append((nxt, next_nodes, next_steps))

        # Sort: fewest hops -> lower priority sum (prefer direct link_types) -> deterministic label
        def _path_sort_key(item: tuple[list[str], list[dict[str, Any]]]) -> tuple[int, int, str]:
            _, stps = item
            prio = sum(int(s.get("priority", 0)) for s in stps)
            sig = "->".join(f"{s['relation_type']}:{s['to_type']}" for s in stps)
            return (len(stps), prio, sig)

        raw_paths.sort(key=_path_sort_key)
        raw_paths = raw_paths[:max_paths]

        formatted_paths: list[dict[str, Any]] = []
        for nodes, steps in raw_paths:
            clean_steps: list[dict[str, Any]] = []
            explain_parts: list[str] = [nodes[0]]
            cards: list[str] = []
            uses_inheritance = False
            for st in steps:
                cards.append(st["cardinality"])
                if st["edge_kind"] in {"is_a", "mixin", "inherited_link_type"}:
                    uses_inheritance = True
                slot_note = f", slot='{st['slot_name']}'" if st.get("slot_name") else ""
                inh_note = (
                    f", inherited_from={st['inherited_from']}" if st.get("inherited_from") else ""
                )
                if st["direction"] == "outgoing":
                    explain_parts.append(
                        f"-[{st['relation_type']} ({st['cardinality']}{slot_note}{inh_note})]-> "
                        f"{st['to_type']}"
                    )
                else:
                    explain_parts.append(
                        f"<-[{st['relation_type']} ({st['cardinality']}{slot_note}{inh_note})]- "
                        f"{st['to_type']}"
                    )
                clean_steps.append(
                    {
                        "from_type": st["from_type"],
                        "to_type": st["to_type"],
                        "edge_kind": st["edge_kind"],
                        "relation_type": st["relation_type"],
                        "direction": st["direction"],
                        "cardinality": st["cardinality"],
                        "inherited_from": st["inherited_from"],
                        "slot_name": st["slot_name"],
                        "required": st["required"],
                        "description": st["description"],
                    }
                )
            formatted_paths.append(
                {
                    "hop_count": len(clean_steps),
                    "nodes": nodes,
                    "steps": clean_steps,
                    "effective_cardinality": _compose_cardinality(cards),
                    "uses_inheritance": uses_inheritance,
                    "join_explanation": " ".join(explain_parts),
                }
            )

        return {
            "ontology_revision": idx.revision,
            "found": bool(formatted_paths),
            "source_type": src_cls,
            "target_type": tgt_cls,
            "include_inheritance": include_inheritance,
            "directed": directed,
            "max_depth": max_depth,
            "path_count": len(formatted_paths),
            "paths": formatted_paths,
        }

    # -----------------------------------------------------------------------
    # 3. Type Hierarchy & Effective Inheritance Analysis
    # -----------------------------------------------------------------------

    def analyze_type_hierarchy(
        self,
        *,
        object_type: str | None = None,
        domain: str | None = None,
    ) -> dict[str, Any]:
        """Return taxonomy tree, abstract roots, and per-type effective schema/rules/constraints."""
        idx = self._get_index()
        focus_cls: str | None = None
        if object_type and object_type.strip():
            focus_cls = self._resolve_class_name(idx, object_type)
            if focus_cls is None:
                return {
                    "ontology_revision": idx.revision,
                    "found": False,
                    "object_type": object_type,
                    "error": f"ObjectType '{object_type}' not found in TBox.",
                    "roots": [],
                    "abstract_roots": [],
                    "tree": [],
                    "types": [],
                }

        scoped = self._active_classes(
            idx,
            domain=domain,
            include_seed_defaults=bool(focus_cls and idx.classes[focus_cls].is_default_seed),
        )
        if focus_cls and focus_cls not in scoped:
            scoped[focus_cls] = idx.classes[focus_cls]
            for anc in idx.classes[focus_cls].ancestors:
                if anc in idx.classes:
                    scoped[anc] = idx.classes[anc]

        def _type_detail(tcls: _TBoxClass) -> dict[str, Any]:
            own_names = {p["name"] for p in tcls.own_properties}
            inherited_props = [
                p for p in tcls.effective_properties if p.get("inherited_from") is not None
            ]
            # LinkTypes (own vs inherited)
            own_ltypes: list[dict[str, Any]] = []
            inherited_ltypes: list[dict[str, Any]] = []
            anc_set = set(tcls.ancestors)
            for lt in idx.link_types.values():
                lt_srcs = lt["declared_source_types"] or lt["source_object_types"]
                lt_tgts = lt["declared_target_types"] or lt["target_object_types"]
                direct_out = tcls.name in lt_srcs
                direct_in = tcls.name in lt_tgts
                inh_out = [a for a in tcls.ancestors if a in lt_srcs]
                inh_in = [a for a in tcls.ancestors if a in lt_tgts]
                if direct_out or direct_in:
                    own_ltypes.append(
                        {
                            "api_name": lt["api_name"],
                            "role": (
                                "both"
                                if (direct_out and direct_in)
                                else ("outgoing" if direct_out else "incoming")
                            ),
                            "source_object_types": lt["source_object_types"],
                            "target_object_types": lt["target_object_types"],
                            "cardinality": lt["cardinality"],
                            "slot_name": lt["slot_name"],
                        }
                    )
                elif inh_out or inh_in:
                    inherited_ltypes.append(
                        {
                            "api_name": lt["api_name"],
                            "role": (
                                "both"
                                if (inh_out and inh_in)
                                else ("outgoing" if inh_out else "incoming")
                            ),
                            "inherited_from": inh_out[0] if inh_out else inh_in[0],
                            "source_object_types": lt["source_object_types"],
                            "target_object_types": lt["target_object_types"],
                            "cardinality": lt["cardinality"],
                            "slot_name": lt["slot_name"],
                        }
                    )

            # Effective rules & constraints (own + inherited from ancestors)
            self_norm = normalize_entity_name(tcls.name)
            anc_norms = {normalize_entity_name(a): a for a in anc_set}
            eff_rules: list[dict[str, Any]] = []
            for r in idx.rules:
                matched_anc: str | None = None
                is_direct = False
                for subj in r.subject_entities:
                    sn = normalize_entity_name(subj)
                    if sn == self_norm:
                        is_direct = True
                        break
                    if sn in anc_norms:
                        matched_anc = anc_norms[sn]
                if is_direct or matched_anc:
                    eff_rules.append(
                        {
                            "id": r.id,
                            "name": r.name,
                            "rule_type": r.rule_type,
                            "modality": r.modality,
                            "status": r.status,
                            "condition": r.condition,
                            "action": r.action,
                            "inherited_from": None if is_direct else matched_anc,
                        }
                    )

            eff_constraints: list[dict[str, Any]] = []
            for c in idx.constraints:
                cn = normalize_entity_name(c.target_entity)
                if cn == self_norm:
                    eff_constraints.append(
                        {
                            "id": c.id,
                            "name": c.name,
                            "constraint_type": c.constraint_type,
                            "target_property": c.target_property,
                            "operator": c.operator,
                            "value": c.value,
                            "expression": c.expression,
                            "severity": c.severity,
                            "inherited_from": None,
                        }
                    )
                elif cn in anc_norms:
                    eff_constraints.append(
                        {
                            "id": c.id,
                            "name": c.name,
                            "constraint_type": c.constraint_type,
                            "target_property": c.target_property,
                            "operator": c.operator,
                            "value": c.value,
                            "expression": c.expression,
                            "severity": c.severity,
                            "inherited_from": anc_norms[cn],
                        }
                    )

            ref_enums = sorted(
                {p["enum_name"] for p in tcls.effective_properties if p.get("enum_name")}
            )
            return {
                "name": tcls.name,
                "display_name": tcls.display_name,
                "description": tcls.description,
                "is_a": tcls.is_a,
                "mixins": list(tcls.mixins),
                "abstract": tcls.abstract,
                "tree_root": tcls.tree_root,
                "ancestors": list(tcls.ancestors),
                "descendants": list(tcls.descendants),
                "direct_children": list(tcls.direct_children),
                "identifier_slots": list(tcls.identifier_slots),
                "own_properties": list(tcls.own_properties),
                "inherited_properties": inherited_props,
                "effective_properties": list(tcls.effective_properties),
                "own_property_count": len(own_names),
                "effective_property_count": len(tcls.effective_properties),
                "own_link_types": own_ltypes,
                "inherited_link_types": inherited_ltypes,
                "effective_link_types": [*own_ltypes, *inherited_ltypes],
                "effective_rules": eff_rules,
                "effective_constraints": eff_constraints,
                "referenced_enums": ref_enums,
                "domains": list(tcls.domains),
                "source_doc_ids": list(tcls.source_doc_ids),
                "instance_count": tcls.instance_count,
            }

        roots = sorted(
            cname for cname, tcls in scoped.items() if not tcls.is_a or tcls.is_a not in scoped
        )
        abstract_roots = [r for r in roots if scoped[r].abstract]

        def _build_tree_node(cname: str, seen: set[str]) -> dict[str, Any]:
            tcls = scoped[cname]
            children_nodes: list[dict[str, Any]] = []
            for ch in tcls.direct_children:
                if ch in scoped and ch not in seen:
                    children_nodes.append(_build_tree_node(ch, seen | {ch}))
            return {
                "name": tcls.name,
                "display_name": tcls.display_name,
                "abstract": tcls.abstract,
                "tree_root": tcls.tree_root,
                "is_a": tcls.is_a,
                "mixins": list(tcls.mixins),
                "instance_count": tcls.instance_count,
                "own_property_count": len(tcls.own_properties),
                "effective_property_count": len(tcls.effective_properties),
                "children": children_nodes,
            }

        tree = [_build_tree_node(r, {r}) for r in roots]

        if focus_cls:
            detail = _type_detail(idx.classes[focus_cls])
            return {
                "ontology_revision": idx.revision,
                "found": True,
                "object_type": focus_cls,
                "focus_type": detail,
                "roots": roots,
                "abstract_roots": abstract_roots,
                "tree": tree,
                "types": [detail],
            }

        all_details = [_type_detail(scoped[cname]) for cname in sorted(scoped)]
        return {
            "ontology_revision": idx.revision,
            "found": True,
            "object_type": None,
            "focus_type": None,
            "total_types": len(all_details),
            "roots": roots,
            "abstract_roots": abstract_roots,
            "tree": tree,
            "types": all_details,
        }

    # -----------------------------------------------------------------------
    # 4. Impact & Blast-Radius Analysis
    # -----------------------------------------------------------------------

    def analyze_impact(
        self,
        *,
        target: str,
        target_kind: str = "auto",
        domain: str | None = None,
        max_depth: int = 3,
    ) -> dict[str, Any]:
        """Compute schema, rule, constraint & ABox blast-radius for a TBox element."""
        idx = self._get_index()
        raw_target = (target or "").strip()
        req_kind = (target_kind or "auto").strip().lower()
        if not raw_target:
            return {
                "ontology_revision": idx.revision,
                "found": False,
                "target": raw_target,
                "target_kind": req_kind,
                "error": "Target identifier is required.",
            }

        resolved_kind = ""
        resolved_name = ""

        def _try_object_type() -> str | None:
            return self._resolve_class_name(idx, raw_target)

        def _try_link_type() -> str | None:
            up = _normalize_relation_type(raw_target)
            if up in idx.link_types:
                return up
            low = raw_target.lower()
            for api, lt in idx.link_types.items():
                if api.lower() == low or lt["slot_name"].lower() == low:
                    return api
            return None

        def _try_enum() -> str | None:
            if raw_target in idx.enums:
                return raw_target
            low = raw_target.lower()
            for en in idx.enums:
                if en.lower() == low:
                    return en
            return None

        def _try_slot() -> str | None:
            if raw_target in idx.slots:
                return raw_target
            low = raw_target.lower()
            norm = normalize_property_key(raw_target)
            for sn in idx.slots:
                if sn.lower() == low or normalize_property_key(sn) == norm:
                    return sn
            return None

        resolvers = {
            "object_type": _try_object_type,
            "class": _try_object_type,
            "link_type": _try_link_type,
            "enum": _try_enum,
            "slot": _try_slot,
            "property": _try_slot,
        }

        if req_kind == "auto":
            for cand_kind in ("object_type", "link_type", "enum", "slot"):
                hit = resolvers[cand_kind]()
                if hit is not None:
                    resolved_kind = cand_kind
                    resolved_name = hit
                    break
        elif req_kind in resolvers:
            canonical_kind = {
                "class": "object_type",
                "property": "slot",
            }.get(req_kind, req_kind)
            hit = resolvers[req_kind]()
            if hit is not None:
                resolved_kind = canonical_kind
                resolved_name = hit
        else:
            return {
                "ontology_revision": idx.revision,
                "found": False,
                "target": raw_target,
                "target_kind": req_kind,
                "error": (
                    f"Unsupported target_kind '{target_kind}'. "
                    "Use auto, object_type, link_type, slot, or enum."
                ),
            }

        if not resolved_kind:
            return {
                "ontology_revision": idx.revision,
                "found": False,
                "target": raw_target,
                "target_kind": req_kind,
                "error": f"Target '{raw_target}' not found in ontology TBox.",
            }

        dom_low = (domain or "").strip().lower()
        pkg_by_doc = {p["document_id"]: p for p in idx.packages}
        ent_by_id = {e.id: e for e in idx.entities}

        def _packages_for_docs(doc_ids: list[str]) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for did in doc_ids:
                p = pkg_by_doc.get(did)
                if p:
                    out.append(
                        {
                            "document_id": p["document_id"],
                            "document_title": p["document_title"],
                            "schema_id": p["schema_id"],
                            "schema_name": p["schema_name"],
                        }
                    )
                else:
                    out.append(
                        {
                            "document_id": did,
                            "document_title": idx.doc_titles.get(did, did),
                            "schema_id": "",
                            "schema_name": "",
                        }
                    )
            return out

        def _domain_ok(doc_id: str) -> bool:
            if not dom_low:
                return True
            return dom_low in [d.lower() for d in idx.doc_to_domains.get(doc_id, [])]

        dependent_classes: list[dict[str, Any]] = []
        referencing_link_types: list[dict[str, Any]] = []
        using_slots: list[str] = []
        used_enums: list[str] = []
        governing_rules: list[dict[str, Any]] = []
        governing_constraints: list[dict[str, Any]] = []
        provenance_docs: list[str] = []
        affected_abox: dict[str, int] = {}
        direct_subclasses: list[str] = []
        transitive_subclasses: list[str] = []
        upstream_ancestors: list[str] = []

        if resolved_kind == "object_type":
            tcls = idx.classes[resolved_name]
            direct_subclasses = list(tcls.direct_children)
            transitive_subclasses = list(tcls.descendants)
            upstream_ancestors = list(tcls.ancestors)
            provenance_docs = list(tcls.source_doc_ids)
            using_slots = [p["name"] for p in tcls.effective_properties]
            used_enums = sorted(
                {p["enum_name"] for p in tcls.effective_properties if p.get("enum_name")}
            )

            # BFS downstream blast radius across subclasses & referencing LinkTypes up to max_depth
            visited_dist: dict[str, tuple[int, str]] = {resolved_name: (0, "target")}
            q: deque[tuple[str, int]] = deque([(resolved_name, 0)])
            while q:
                curr, dist = q.popleft()
                if dist >= max_depth:
                    continue
                curr_cls = idx.classes.get(curr)
                if curr_cls:
                    for ch in curr_cls.direct_children:
                        if ch not in visited_dist:
                            visited_dist[ch] = (dist + 1, f"subclass_of:{curr}")
                            q.append((ch, dist + 1))
                for lt in idx.link_types.values():
                    if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                        continue
                    if curr in lt["source_object_types"]:
                        for tgt in lt["target_object_types"]:
                            if tgt not in visited_dist and tgt in idx.classes:
                                visited_dist[tgt] = (dist + 1, f"outgoing_link:{lt['api_name']}")
                                q.append((tgt, dist + 1))
                    if curr in lt["target_object_types"]:
                        for src in lt["source_object_types"]:
                            if src not in visited_dist and src in idx.classes:
                                visited_dist[src] = (dist + 1, f"incoming_link:{lt['api_name']}")
                                q.append((src, dist + 1))

            for cname, (dist, reason) in sorted(
                visited_dist.items(), key=lambda x: (x[1][0], x[0])
            ):
                if cname == resolved_name:
                    continue
                dependent_classes.append(
                    {
                        "object_type": cname,
                        "distance": dist,
                        "reason": reason,
                        "instance_count": idx.classes[cname].instance_count,
                    }
                )

            closure_for_links = {resolved_name, *transitive_subclasses}
            for lt in idx.link_types.values():
                if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                    continue
                as_src = bool(set(lt["source_object_types"]) & closure_for_links)
                as_tgt = bool(set(lt["target_object_types"]) & closure_for_links)
                if as_src or as_tgt:
                    referencing_link_types.append(
                        {
                            "api_name": lt["api_name"],
                            "role": "both"
                            if (as_src and as_tgt)
                            else ("source" if as_src else "target"),
                            "source_object_types": lt["source_object_types"],
                            "target_object_types": lt["target_object_types"],
                            "cardinality": lt["cardinality"],
                            "link_count": lt["link_count"],
                        }
                    )

            scope_norms = {
                normalize_entity_name(n)
                for n in (resolved_name, *upstream_ancestors, *transitive_subclasses)
            }
            for r in idx.rules:
                if not _domain_ok(r.document_id):
                    continue
                if any(normalize_entity_name(s) in scope_norms for s in r.subject_entities):
                    governing_rules.append(
                        {
                            "id": r.id,
                            "name": r.name,
                            "modality": r.modality,
                            "condition": r.condition,
                            "action": r.action,
                            "subject_entities": r.subject_entities,
                        }
                    )
            for c in idx.constraints:
                if not _domain_ok(c.document_id):
                    continue
                if normalize_entity_name(c.target_entity) in scope_norms:
                    governing_constraints.append(
                        {
                            "id": c.id,
                            "name": c.name,
                            "target_entity": c.target_entity,
                            "target_property": c.target_property,
                            "operator": c.operator,
                            "value": c.value,
                            "severity": c.severity,
                        }
                    )

            direct_ents = [e for e in idx.entities if e.entity_type == resolved_name]
            desc_ents = [e for e in idx.entities if e.entity_type in transitive_subclasses]
            all_ent_ids = {e.id for e in (*direct_ents, *desc_ents)}
            out_lk_cnt = sum(1 for lk in idx.abox_links if lk.source_entity_id in all_ent_ids)
            in_lk_cnt = sum(1 for lk in idx.abox_links if lk.target_entity_id in all_ent_ids)
            affected_abox = {
                "entity_count": len(direct_ents),
                "descendant_entity_count": len(desc_ents),
                "outgoing_link_count": out_lk_cnt,
                "incoming_link_count": in_lk_cnt,
            }

        elif resolved_kind == "link_type":
            lt = idx.link_types[resolved_name]
            provenance_docs = list(lt["source_doc_ids"])
            referencing_link_types = [
                {
                    "api_name": lt["api_name"],
                    "role": "self",
                    "source_object_types": lt["source_object_types"],
                    "target_object_types": lt["target_object_types"],
                    "cardinality": lt["cardinality"],
                    "link_count": lt["link_count"],
                }
            ]
            if lt["slot_name"]:
                using_slots = [lt["slot_name"]]

            seen_dep: set[str] = set()
            for role_lbl, endpoint_list in (
                ("source_object_type", lt["source_object_types"]),
                ("target_object_type", lt["target_object_types"]),
            ):
                for ep in endpoint_list:
                    if ep in idx.classes and ep not in seen_dep:
                        seen_dep.add(ep)
                        dependent_classes.append(
                            {
                                "object_type": ep,
                                "distance": 1,
                                "reason": role_lbl,
                                "instance_count": idx.classes[ep].instance_count,
                            }
                        )
                        for sub in idx.classes[ep].descendants:
                            if sub not in seen_dep:
                                seen_dep.add(sub)
                                dependent_classes.append(
                                    {
                                        "object_type": sub,
                                        "distance": 2,
                                        "reason": f"subclass_of:{ep}",
                                        "instance_count": idx.classes[sub].instance_count,
                                    }
                                )

            lt_low = resolved_name.lower()
            slot_low = (lt["slot_name"] or "").lower()
            for r in idx.rules:
                if not _domain_ok(r.document_id):
                    continue
                blob = f"{r.name} {r.condition} {r.action} {' '.join(r.subject_entities)}".lower()
                if lt_low in blob or (slot_low and slot_low in blob):
                    governing_rules.append(
                        {
                            "id": r.id,
                            "name": r.name,
                            "modality": r.modality,
                            "condition": r.condition,
                            "action": r.action,
                        }
                    )
            for c in idx.constraints:
                if not _domain_ok(c.document_id):
                    continue
                blob = f"{c.name} {c.target_property} {c.expression}".lower()
                if lt_low in blob or (slot_low and slot_low in blob):
                    governing_constraints.append(
                        {
                            "id": c.id,
                            "name": c.name,
                            "target_entity": c.target_entity,
                            "target_property": c.target_property,
                            "operator": c.operator,
                            "value": c.value,
                            "severity": c.severity,
                        }
                    )

            matching_links = [
                lk for lk in idx.abox_links if lk.relation_type.upper() == resolved_name
            ]
            touched_ents = {
                eid
                for lk in matching_links
                for eid in (lk.source_entity_id, lk.target_entity_id)
                if eid in ent_by_id
            }
            affected_abox = {
                "link_count": len(matching_links),
                "affected_entity_count": len(touched_ents),
            }

        elif resolved_kind == "slot":
            s_def = idx.slots[resolved_name]
            provenance_docs = list(s_def["source_doc_ids"])
            using_slots = [resolved_name]
            if s_def["enum_name"]:
                used_enums = [s_def["enum_name"]]

            seen_dep = set()
            for cls_name in s_def["used_by_classes"]:
                if cls_name in idx.classes and cls_name not in seen_dep:
                    seen_dep.add(cls_name)
                    dependent_classes.append(
                        {
                            "object_type": cls_name,
                            "distance": 1,
                            "reason": "declares_slot",
                            "instance_count": idx.classes[cls_name].instance_count,
                        }
                    )
                    for sub in idx.classes[cls_name].descendants:
                        if sub not in seen_dep:
                            seen_dep.add(sub)
                            dependent_classes.append(
                                {
                                    "object_type": sub,
                                    "distance": 2,
                                    "reason": f"inherits_slot_from:{cls_name}",
                                    "instance_count": idx.classes[sub].instance_count,
                                }
                            )

            for lt in idx.link_types.values():
                if lt["slot_name"] == resolved_name or lt["api_name"] == _normalize_relation_type(
                    resolved_name
                ):
                    referencing_link_types.append(
                        {
                            "api_name": lt["api_name"],
                            "role": "backed_by_slot",
                            "source_object_types": lt["source_object_types"],
                            "target_object_types": lt["target_object_types"],
                            "cardinality": lt["cardinality"],
                            "link_count": lt["link_count"],
                        }
                    )

            slot_norm = normalize_property_key(resolved_name)
            for r in idx.rules:
                if not _domain_ok(r.document_id):
                    continue
                if resolved_name.lower() in f"{r.name} {r.condition} {r.action}".lower():
                    governing_rules.append(
                        {
                            "id": r.id,
                            "name": r.name,
                            "modality": r.modality,
                            "condition": r.condition,
                            "action": r.action,
                        }
                    )
            for c in idx.constraints:
                if not _domain_ok(c.document_id):
                    continue
                if (
                    normalize_property_key(c.target_property) == slot_norm
                    or resolved_name.lower() in (c.expression or "").lower()
                ):
                    governing_constraints.append(
                        {
                            "id": c.id,
                            "name": c.name,
                            "target_entity": c.target_entity,
                            "target_property": c.target_property,
                            "operator": c.operator,
                            "value": c.value,
                            "severity": c.severity,
                        }
                    )

            ent_with_prop = sum(
                1
                for e in idx.entities
                if any(normalize_property_key(str(k)) == slot_norm for k in (e.properties or {}))
            )
            fact_cnt = sum(
                1 for f in self.graph_store.list_property_facts() if f.normalized_key == slot_norm
            )
            affected_abox = {
                "entity_count_with_property": ent_with_prop,
                "property_fact_count": fact_cnt,
            }

        elif resolved_kind == "enum":
            en = idx.enums[resolved_name]
            provenance_docs = list(en["source_doc_ids"])
            used_enums = [resolved_name]
            using_slots = list(en["used_by_slots"])

            seen_dep = set()
            for cls_name in en["used_by_classes"]:
                if cls_name in idx.classes and cls_name not in seen_dep:
                    seen_dep.add(cls_name)
                    dependent_classes.append(
                        {
                            "object_type": cls_name,
                            "distance": 1,
                            "reason": "uses_enum_slot",
                            "instance_count": idx.classes[cls_name].instance_count,
                        }
                    )
                    for sub in idx.classes[cls_name].descendants:
                        if sub not in seen_dep:
                            seen_dep.add(sub)
                            dependent_classes.append(
                                {
                                    "object_type": sub,
                                    "distance": 2,
                                    "reason": f"inherits_enum_slot_from:{cls_name}",
                                    "instance_count": idx.classes[sub].instance_count,
                                }
                            )

            slot_norms = {normalize_property_key(s) for s in using_slots}
            for c in idx.constraints:
                if not _domain_ok(c.document_id):
                    continue
                if (
                    resolved_name.lower() in c.name.lower()
                    or normalize_property_key(c.target_property) in slot_norms
                ):
                    governing_constraints.append(
                        {
                            "id": c.id,
                            "name": c.name,
                            "target_entity": c.target_entity,
                            "target_property": c.target_property,
                            "operator": c.operator,
                            "value": c.value,
                            "severity": c.severity,
                        }
                    )
            for r in idx.rules:
                if not _domain_ok(r.document_id):
                    continue
                blob = f"{r.name} {r.condition} {r.action}".lower()
                if resolved_name.lower() in blob or any(s.lower() in blob for s in using_slots):
                    governing_rules.append(
                        {
                            "id": r.id,
                            "name": r.name,
                            "modality": r.modality,
                            "condition": r.condition,
                            "action": r.action,
                        }
                    )

            ent_using = sum(
                1
                for e in idx.entities
                if any(normalize_property_key(str(k)) in slot_norms for k in (e.properties or {}))
            )
            affected_abox = {
                "entity_count_referencing_enum_slots": ent_using,
                "permissible_value_count": en["value_count"],
            }

        blast_score = (
            len(dependent_classes) * 2
            + len(referencing_link_types) * 2
            + len(governing_rules)
            + len(governing_constraints)
            + sum(affected_abox.values())
        )
        risk_level = "high" if blast_score >= 10 else ("medium" if blast_score >= 4 else "low")
        provenance_packages = _packages_for_docs(provenance_docs)

        return {
            "ontology_revision": idx.revision,
            "found": True,
            "target": resolved_name,
            "target_kind": resolved_kind,
            "risk_level": risk_level,
            "direct_subclasses": direct_subclasses,
            "transitive_subclasses": transitive_subclasses,
            "upstream_ancestors": upstream_ancestors,
            "dependent_object_types": dependent_classes,
            "referencing_link_types": referencing_link_types,
            "using_slots": using_slots,
            "used_enums": used_enums,
            "governing_rules": governing_rules,
            "governing_constraints": governing_constraints,
            "provenance_packages": provenance_packages,
            "affected_abox": affected_abox,
            "blast_radius_summary": {
                "dependent_object_type_count": len(dependent_classes),
                "subclass_count": len(transitive_subclasses),
                "referencing_link_type_count": len(referencing_link_types),
                "slot_count": len(using_slots),
                "governing_rule_count": len(governing_rules),
                "governing_constraint_count": len(governing_constraints),
                "provenance_package_count": len(provenance_packages),
            },
            "summary": (
                f"Impact analysis for {resolved_kind} '{resolved_name}' ({risk_level} risk): "
                f"{len(dependent_classes)} dependent ObjectType(s), "
                f"{len(referencing_link_types)} referencing LinkType(s), "
                f"{len(governing_rules)} rule(s), {len(governing_constraints)} constraint(s)."
            ),
        }

    # -----------------------------------------------------------------------
    # 5. Zero-ABox Candidate Validation & Rule/Constraint Reasoning
    # -----------------------------------------------------------------------

    def reason_validate_candidate(
        self,
        *,
        object_type: str,
        properties: dict[str, Any] | None = None,
        links: list[dict[str, Any]] | None = None,
        domain: str | None = None,
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        """Validate a candidate object against TBox slots, LinkTypes, Constraints, and Rules."""
        idx = self._get_index()
        candidate_props = dict(properties or {})
        candidate_links = list(links or [])

        resolved_cls = self._resolve_class_name(idx, object_type)
        if resolved_cls is None:
            active_names = sorted(self._active_classes(idx, domain=domain).keys())
            return {
                "ontology_revision": idx.revision,
                "object_type": object_type,
                "verdict": "invalid",
                "valid": False,
                "inferred_superclasses": [],
                "missing_required_slots": [],
                "violations": [
                    {
                        "code": "unknown_object_type",
                        "severity": "hard",
                        "slot": None,
                        "message": (
                            f"ObjectType '{object_type}' is not declared in the imported ontology."
                        ),
                    }
                ],
                "warnings": [],
                "triggered_rules": [],
                "applicable_rules": [],
                "constraint_checks": [],
                "applicable_link_types": [],
                "suggested_types": active_names[:20],
                "summary": f"INVALID candidate: unknown ObjectType '{object_type}'.",
            }

        tcls = idx.classes[resolved_cls]
        inferred_superclasses = list(tcls.ancestors) if include_inherited else []
        type_closure = {resolved_cls, *inferred_superclasses}
        eff_props = tcls.effective_properties if include_inherited else tcls.own_properties

        violations: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        missing_required_slots: list[str] = []

        if tcls.abstract:
            concrete_subs = [
                d for d in tcls.descendants if d in idx.classes and not idx.classes[d].abstract
            ]
            warnings.append(
                {
                    "code": "abstract_class_instantiation",
                    "severity": "warning",
                    "slot": None,
                    "concrete_subclasses": concrete_subs,
                    "message": (
                        f"Class '{resolved_cls}' is declared abstract in LinkML schema; "
                        "prefer instantiating a concrete subclass."
                    ),
                }
            )

        # Build slot lookup maps
        spec_by_name: dict[str, dict[str, Any]] = {p["name"]: p for p in eff_props}
        spec_by_norm: dict[str, dict[str, Any]] = {
            normalize_property_key(p["name"]): p for p in eff_props
        }

        # Map incoming properties to declared slots
        matched_slot_values: dict[str, Any] = {}
        relation_slot_names = {
            lt["slot_name"]
            for lt in idx.link_types.values()
            if lt.get("slot_name") and (set(lt["source_object_types"]) & type_closure)
        }

        for raw_k, raw_v in candidate_props.items():
            key_str = str(raw_k).strip()
            spec = spec_by_name.get(key_str) or spec_by_norm.get(normalize_property_key(key_str))
            if spec is not None:
                matched_slot_values[spec["name"]] = raw_v
            elif key_str in _ENTITY_META_SLOTS or key_str in relation_slot_names:
                continue
            else:
                warnings.append(
                    {
                        "code": "undeclared_property",
                        "severity": "warning",
                        "slot": key_str,
                        "actual": raw_v,
                        "message": (
                            f"Property '{key_str}' is not declared on '{resolved_cls}'"
                            + (" or its superclasses." if include_inherited else ".")
                        ),
                    }
                )

        # 1. Validate required slots + typed slot specs
        checked_slot_violation_keys: set[tuple[str, str]] = set()
        for spec in eff_props:
            sname = spec["name"]
            has_val = (
                sname in matched_slot_values
                and matched_slot_values[sname] is not None
                and (
                    not isinstance(matched_slot_values[sname], str)
                    or bool(matched_slot_values[sname].strip())
                )
                and (
                    not isinstance(matched_slot_values[sname], list)
                    or len(matched_slot_values[sname]) > 0
                )
            )
            if spec["required"] and not has_val:
                missing_required_slots.append(sname)
                checked_slot_violation_keys.add((normalize_property_key(sname), "required"))
                violations.append(
                    {
                        "code": "missing_required_slot",
                        "severity": "hard",
                        "slot": sname,
                        "inherited_from": spec.get("inherited_from"),
                        "message": f"Required slot '{sname}' is missing on '{resolved_cls}'.",
                    }
                )
                continue
            if not has_val:
                continue

            raw_val = matched_slot_values[sname]
            if isinstance(raw_val, list):
                if not spec.get("multivalued", False):
                    violations.append(
                        {
                            "code": "unexpected_multivalued",
                            "severity": "hard",
                            "slot": sname,
                            "actual": raw_val,
                            "message": f"Slot '{sname}' is single-valued but received a list.",
                        }
                    )
                    continue
                items_to_check = raw_val
            else:
                items_to_check = [raw_val]

            for item_val in items_to_check:
                self._validate_single_slot_value(
                    spec=spec,
                    val=item_val,
                    violations=violations,
                    checked_keys=checked_slot_violation_keys,
                )

        # 2. Validate proposed links against applicable LinkTypes (is_a polymorphism + cardinality)
        applicable_link_types: list[dict[str, Any]] = []
        applicable_lt_by_api: dict[str, dict[str, Any]] = {}
        for lt in idx.link_types.values():
            out_ok = not lt["source_object_types"] or bool(
                set(lt["source_object_types"]) & type_closure
            )
            in_ok = not lt["target_object_types"] or bool(
                set(lt["target_object_types"]) & type_closure
            )
            if out_ok or in_ok:
                applicable_lt_by_api[lt["api_name"]] = lt
                applicable_link_types.append(
                    {
                        "api_name": lt["api_name"],
                        "slot_name": lt["slot_name"],
                        "direction": "both"
                        if (out_ok and in_ok)
                        else ("outgoing" if out_ok else "incoming"),
                        "source_object_types": lt["source_object_types"],
                        "target_object_types": lt["target_object_types"],
                        "cardinality": lt["cardinality"],
                        "allowed_statuses": lt["allowed_statuses"],
                        "required": lt["required"],
                    }
                )
        applicable_link_types.sort(key=lambda x: x["api_name"])

        outgoing_counts: Counter[str] = Counter()
        supplied_rel_apis: set[str] = set()
        for prop_k, prop_v in candidate_props.items():
            if prop_k in relation_slot_names and prop_v not in (None, "", []):
                rel_from_slot = _normalize_relation_type(prop_k)
                supplied_rel_apis.add(rel_from_slot)
                if isinstance(prop_v, list):
                    outgoing_counts[rel_from_slot] += len(prop_v)
                else:
                    outgoing_counts[rel_from_slot] += 1

        for lk_idx, raw_lk in enumerate(candidate_links):
            if not isinstance(raw_lk, dict):
                warnings.append(
                    {
                        "code": "malformed_link_entry",
                        "severity": "warning",
                        "slot": f"links[{lk_idx}]",
                        "message": f"links[{lk_idx}] must be an object mapping.",
                    }
                )
                continue
            raw_rel = str(
                raw_lk.get("relation_type") or raw_lk.get("link_type") or raw_lk.get("slot") or ""
            ).strip()
            if not raw_rel:
                violations.append(
                    {
                        "code": "missing_link_relation_type",
                        "severity": "hard",
                        "slot": f"links[{lk_idx}]",
                        "message": f"links[{lk_idx}] is missing 'relation_type' / 'link_type'.",
                    }
                )
                continue
            rel_api = _normalize_relation_type(raw_rel)
            direction = str(raw_lk.get("direction") or "outgoing").strip().lower()
            lk_status = str(raw_lk.get("status") or LinkStatus.ACTIVE.value).strip().lower()
            raw_peer_type = str(
                raw_lk.get("target_type")
                or raw_lk.get("target_object_type")
                or (raw_lk.get("source_type") if direction == "incoming" else "")
                or ""
            ).strip()

            lt = idx.link_types.get(rel_api)
            if lt is None:
                # Try matching by slot_name
                lt = next(
                    (
                        item
                        for item in idx.link_types.values()
                        if item["slot_name"] and item["slot_name"].lower() == raw_rel.lower()
                    ),
                    None,
                )
            if lt is None:
                warnings.append(
                    {
                        "code": "unknown_link_type",
                        "severity": "warning",
                        "slot": raw_rel,
                        "message": (
                            f"LinkType '{rel_api}' is not declared in the imported ontology."
                        ),
                    }
                )
                continue

            supplied_rel_apis.add(lt["api_name"])
            if direction == "outgoing":
                outgoing_counts[lt["api_name"]] += 1
                if lt["source_object_types"] and not (
                    set(lt["source_object_types"]) & type_closure
                ):
                    violations.append(
                        {
                            "code": "invalid_link_source_type",
                            "severity": "hard",
                            "slot": lt["api_name"],
                            "allowed_source_types": lt["source_object_types"],
                            "message": (
                                f"ObjectType '{resolved_cls}' (superclasses: "
                                f"{inferred_superclasses}) is not an allowed source for "
                                f"LinkType '{lt['api_name']}' "
                                f"(allowed: {lt['source_object_types']})."
                            ),
                        }
                    )
                if raw_peer_type and lt["target_object_types"]:
                    peer_cls = self._resolve_class_name(idx, raw_peer_type)
                    peer_closure = (
                        {peer_cls, *idx.classes[peer_cls].ancestors}
                        if peer_cls is not None
                        else {raw_peer_type}
                    )
                    if not (set(lt["target_object_types"]) & peer_closure):
                        violations.append(
                            {
                                "code": "invalid_link_target_type",
                                "severity": "hard",
                                "slot": lt["api_name"],
                                "target_type": raw_peer_type,
                                "allowed_target_types": lt["target_object_types"],
                                "message": (
                                    f"Target ObjectType '{raw_peer_type}' is not valid for "
                                    f"LinkType '{lt['api_name']}' "
                                    f"(allowed: {lt['target_object_types']})."
                                ),
                            }
                        )
            else:
                if lt["target_object_types"] and not (
                    set(lt["target_object_types"]) & type_closure
                ):
                    violations.append(
                        {
                            "code": "invalid_link_target_type",
                            "severity": "hard",
                            "slot": lt["api_name"],
                            "allowed_target_types": lt["target_object_types"],
                            "message": (
                                f"ObjectType '{resolved_cls}' is not an allowed target for "
                                f"incoming LinkType '{lt['api_name']}' "
                                f"(allowed: {lt['target_object_types']})."
                            ),
                        }
                    )
                if raw_peer_type and lt["source_object_types"]:
                    peer_cls = self._resolve_class_name(idx, raw_peer_type)
                    peer_closure = (
                        {peer_cls, *idx.classes[peer_cls].ancestors}
                        if peer_cls is not None
                        else {raw_peer_type}
                    )
                    if not (set(lt["source_object_types"]) & peer_closure):
                        violations.append(
                            {
                                "code": "invalid_link_source_type",
                                "severity": "hard",
                                "slot": lt["api_name"],
                                "source_type": raw_peer_type,
                                "allowed_source_types": lt["source_object_types"],
                                "message": (
                                    f"Source ObjectType '{raw_peer_type}' is not valid for "
                                    f"LinkType '{lt['api_name']}' "
                                    f"(allowed: {lt['source_object_types']})."
                                ),
                            }
                        )

            if lk_status == LinkStatus.PROHIBITED.value:
                violations.append(
                    {
                        "code": "prohibited_link_status",
                        "severity": "hard",
                        "slot": lt["api_name"],
                        "message": f"Proposed link '{lt['api_name']}' carries prohibited status.",
                    }
                )
            elif lt["allowed_statuses"] and lk_status not in [
                s.lower() for s in lt["allowed_statuses"]
            ]:
                warnings.append(
                    {
                        "code": "disallowed_link_status",
                        "severity": "warning",
                        "slot": lt["api_name"],
                        "allowed_statuses": lt["allowed_statuses"],
                        "message": (
                            f"Link status '{lk_status}' is not in declared allowed_statuses "
                            f"{lt['allowed_statuses']} for '{lt['api_name']}'."
                        ),
                    }
                )

        # Cardinality checks on outgoing links
        for rel_api, cnt in outgoing_counts.items():
            lt = idx.link_types.get(rel_api)
            if lt and lt["cardinality"] in {"ONE_TO_ONE", "MANY_TO_ONE"} and cnt > 1:
                violations.append(
                    {
                        "code": "cardinality_violation",
                        "severity": "hard",
                        "slot": rel_api,
                        "cardinality": lt["cardinality"],
                        "count": cnt,
                        "message": (
                            f"LinkType '{rel_api}' has cardinality {lt['cardinality']} "
                            f"(at most 1 target), but {cnt} outgoing links were provided."
                        ),
                    }
                )

        # Required relation slots check
        req_rels = (
            tcls.required_relation_slots
            if include_inherited
            else [
                rr
                for rr in tcls.required_relation_slots
                if rr["relation_type"] in tcls.own_relations
            ]
        )
        for rr in req_rels:
            if rr["relation_type"] not in supplied_rel_apis:
                missing_required_slots.append(rr["slot_name"])
                violations.append(
                    {
                        "code": "missing_required_link",
                        "severity": "hard",
                        "slot": rr["slot_name"],
                        "relation_type": rr["relation_type"],
                        "target_type": rr["target_type"],
                        "message": (
                            f"Required relation slot '{rr['slot_name']}' "
                            f"(LinkType '{rr['relation_type']}' -> '{rr['target_type']}') "
                            "is missing."
                        ),
                    }
                )

        # 3. Evaluate inherited OntologyConstraints via ConstraintEvaluator
        dom_low = (domain or "").strip().lower()
        closure_norms = {normalize_entity_name(n) for n in type_closure}
        applicable_constraints = [
            c
            for c in idx.constraints
            if (normalize_entity_name(c.target_entity) in closure_norms)
            and (
                not dom_low
                or dom_low in [d.lower() for d in idx.doc_to_domains.get(c.document_id, [])]
            )
        ]
        synthetic_ent = EntityInstance(
            id="candidate:0",
            name=str(candidate_props.get("name") or f"Candidate {resolved_cls}"),
            entity_type=resolved_cls,
            properties=candidate_props,
        )
        eval_report = self.evaluator.evaluate(
            scope=f"candidate:{resolved_cls}",
            title=f"Candidate {resolved_cls}",
            entities=[synthetic_ent],
            constraints=applicable_constraints,
            type_ancestors=idx.type_ancestors_map if include_inherited else {},
        )
        for chk in eval_report.checks:
            prop_norm = normalize_property_key(chk.target_property)
            op_key = chk.operator or chk.constraint_type
            if chk.status == EvaluationStatus.BREACH.value:
                if (prop_norm, op_key) not in checked_slot_violation_keys:
                    checked_slot_violation_keys.add((prop_norm, op_key))
                    target_bucket = (
                        warnings if chk.severity.lower() in {"soft", "warning"} else violations
                    )
                    target_bucket.append(
                        {
                            "code": "constraint_breach",
                            "severity": chk.severity,
                            "constraint_id": chk.constraint_id,
                            "constraint_name": chk.constraint_name,
                            "slot": chk.matched_property or chk.target_property,
                            "actual": chk.actual_value,
                            "expected": f"{chk.operator} {chk.expected_value}".strip(),
                            "margin": chk.margin_display,
                            "message": chk.explanation,
                        }
                    )
            elif chk.status == EvaluationStatus.WARNING.value:
                warnings.append(
                    {
                        "code": "constraint_low_headroom",
                        "severity": "warning",
                        "constraint_id": chk.constraint_id,
                        "constraint_name": chk.constraint_name,
                        "slot": chk.matched_property or chk.target_property,
                        "actual": chk.actual_value,
                        "margin": chk.margin_display,
                        "message": chk.explanation,
                    }
                )

        # 4. Evaluate matching OntologyRules & LinkML schema invariants
        applicable_rules_objs = [
            r
            for r in idx.rules
            if (
                not r.subject_entities
                or any(normalize_entity_name(s) in closure_norms for s in r.subject_entities)
            )
            and (
                not dom_low
                or dom_low in [d.lower() for d in idx.doc_to_domains.get(r.document_id, [])]
            )
        ]
        from doc_tor.ontology.kinetic import _evaluate_conditional_rules

        triggered_rules = _evaluate_conditional_rules(
            applicable_rules_objs,
            target_ent=synthetic_ent,
            set_properties=candidate_props,
            all_entities=[synthetic_ent],
            type_ancestors=idx.type_ancestors_map if include_inherited else {},
        )
        triggered_ids = {tr["rule_id"] for tr in triggered_rules}

        # Check simple expression conditions on rules + LinkML schema invariants
        for tr in triggered_rules:
            if str(tr.get("modality", "")).lower() == "must_not":
                violations.append(
                    {
                        "code": "prohibited_rule_triggered",
                        "severity": "hard",
                        "rule_id": tr["rule_id"],
                        "slot": tr.get("matched_property"),
                        "message": (
                            f"Prohibited rule '{tr['name']}' triggered: "
                            f"IF {tr['condition']} -> {tr['action']}"
                        ),
                    }
                )

        for sr in idx.schema_rules:
            sr_cls = str(sr.get("class_name") or "").strip()
            if sr_cls and normalize_entity_name(sr_cls) not in closure_norms:
                continue
            if dom_low and sr.get("domains") and dom_low not in [d.lower() for d in sr["domains"]]:
                continue
            expr = str(sr.get("expression") or "").strip()
            if expr:
                ok_expr, matched_slot, act_val = _eval_simple_expression(expr, candidate_props)
                if ok_expr is False:
                    violations.append(
                        {
                            "code": "invariant_violated",
                            "severity": "hard",
                            "slot": matched_slot,
                            "expression": expr,
                            "actual": act_val,
                            "message": (
                                f"Schema invariant '{sr['title']}' violated: "
                                f"expected `{expr}`, got `{matched_slot}={act_val}`."
                            ),
                        }
                    )
            pre = str(sr.get("preconditions") or "").strip()
            if pre:
                pre_ok, matched_slot, act_val = _eval_simple_expression(pre, candidate_props)
                if pre_ok is True and sr["title"] not in {t["name"] for t in triggered_rules}:
                    entry = {
                        "rule_id": f"schema:{sr['schema_name']}:{sr['title']}",
                        "name": sr["title"],
                        "rule_type": sr.get("rule_type") or "business_rule",
                        "modality": sr.get("modality") or "must",
                        "condition": pre,
                        "action": sr.get("postconditions") or sr.get("description") or "",
                        "matched_property": matched_slot,
                        "simulated_value": act_val,
                    }
                    triggered_rules.append(entry)
                    if str(entry["modality"]).lower() == "must_not":
                        violations.append(
                            {
                                "code": "prohibited_rule_triggered",
                                "severity": "hard",
                                "slot": matched_slot,
                                "message": (
                                    f"Schema rule '{entry['name']}' triggered: "
                                    f"{entry['action']}"
                                ),
                            }
                        )

        applicable_rules_out = [
            {
                "id": r.id,
                "name": r.name,
                "rule_type": r.rule_type,
                "modality": r.modality,
                "status": r.status,
                "condition": r.condition,
                "action": r.action,
                "subject_entities": r.subject_entities,
                "triggered": r.id in triggered_ids,
            }
            for r in applicable_rules_objs
        ]

        if violations:
            verdict = "invalid"
        elif warnings or triggered_rules:
            verdict = "warn"
        else:
            verdict = "valid"

        summary = (
            f"Candidate '{resolved_cls}' verdict={verdict.upper()}: "
            f"{len(violations)} violation(s), {len(warnings)} warning(s), "
            f"{len(triggered_rules)} triggered rule(s), "
            f"{len(missing_required_slots)} missing required slot(s)."
        )
        return {
            "ontology_revision": idx.revision,
            "object_type": resolved_cls,
            "verdict": verdict,
            "valid": verdict != "invalid",
            "inferred_superclasses": inferred_superclasses,
            "missing_required_slots": missing_required_slots,
            "violations": violations,
            "warnings": warnings,
            "triggered_rules": triggered_rules,
            "applicable_rules": applicable_rules_out,
            "constraint_checks": [chk.model_dump(mode="json") for chk in eval_report.checks],
            "applicable_link_types": applicable_link_types,
            "summary": summary,
        }

    @staticmethod
    def _validate_single_slot_value(
        *,
        spec: dict[str, Any],
        val: Any,
        violations: list[dict[str, Any]],
        checked_keys: set[tuple[str, str]],
    ) -> None:
        sname = spec["name"]
        prop_norm = normalize_property_key(sname)
        vtype = str(spec.get("value_type") or "string").lower()
        val_str = unicodedata.normalize("NFKC", str(val)).strip()

        # Value type check
        numeric_val: float | None = None
        if vtype == "integer":
            if isinstance(val, bool):
                violations.append(
                    {
                        "code": "type_mismatch",
                        "severity": "hard",
                        "slot": sname,
                        "expected_type": "integer",
                        "actual": val,
                        "message": f"Slot '{sname}' expects integer, got boolean {val!r}.",
                    }
                )
                return
            if isinstance(val, int):
                numeric_val = float(val)
            elif isinstance(val, float) and val.is_integer():
                numeric_val = val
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
                            "slot": sname,
                            "expected_type": "integer",
                            "actual": val,
                            "message": f"Slot '{sname}' expects integer, got {val!r}.",
                        }
                    )
                    return
        elif vtype in {"float", "double", "decimal"}:
            if isinstance(val, bool):
                violations.append(
                    {
                        "code": "type_mismatch",
                        "severity": "hard",
                        "slot": sname,
                        "expected_type": "float",
                        "actual": val,
                        "message": f"Slot '{sname}' expects float, got boolean {val!r}.",
                    }
                )
                return
            q = parse_quantity(val)
            if q is None:
                violations.append(
                    {
                        "code": "type_mismatch",
                        "severity": "hard",
                        "slot": sname,
                        "expected_type": "float",
                        "actual": val,
                        "message": f"Slot '{sname}' expects numeric value, got {val!r}.",
                    }
                )
                return
            numeric_val = q.raw_value
        elif vtype == "boolean":
            if not isinstance(val, bool) and val_str.lower() not in (_BOOL_TRUE | _BOOL_FALSE):
                violations.append(
                    {
                        "code": "type_mismatch",
                        "severity": "hard",
                        "slot": sname,
                        "expected_type": "boolean",
                        "actual": val,
                        "message": f"Slot '{sname}' expects boolean, got {val!r}.",
                    }
                )
                return
        elif vtype == "date":
            if not _ISO_DATE_RE.match(val_str):
                violations.append(
                    {
                        "code": "type_mismatch",
                        "severity": "hard",
                        "slot": sname,
                        "expected_type": "date",
                        "actual": val,
                        "message": f"Slot '{sname}' expects ISO date (YYYY-MM-DD), got {val!r}.",
                    }
                )
                return
        elif vtype == "datetime" and not (
            _ISO_DATETIME_RE.match(val_str) or _ISO_DATE_RE.match(val_str)
        ):
            violations.append(
                {
                    "code": "type_mismatch",
                    "severity": "hard",
                    "slot": sname,
                    "expected_type": "datetime",
                    "actual": val,
                    "message": f"Slot '{sname}' expects ISO datetime, got {val!r}.",
                }
            )
            return

        # Numeric bounds check (also runs if numeric bounds declared on a string-typed slot)
        min_v = spec.get("min_value")
        max_v = spec.get("max_value")
        if (min_v is not None or max_v is not None) and numeric_val is None:
            q = parse_quantity(val)
            if q is not None:
                numeric_val = q.raw_value
        if numeric_val is not None:
            if min_v is not None and numeric_val < float(min_v) - 1e-9:
                checked_keys.add((prop_norm, ">="))
                violations.append(
                    {
                        "code": "below_minimum",
                        "severity": "hard",
                        "slot": sname,
                        "actual": val,
                        "min_value": min_v,
                        "message": (
                            f"Slot '{sname}'={numeric_val:g} is below minimum_value {min_v:g}."
                        ),
                    }
                )
            if max_v is not None and numeric_val > float(max_v) + 1e-9:
                checked_keys.add((prop_norm, "<="))
                violations.append(
                    {
                        "code": "above_maximum",
                        "severity": "hard",
                        "slot": sname,
                        "actual": val,
                        "max_value": max_v,
                        "message": (
                            f"Slot '{sname}'={numeric_val:g} exceeds maximum_value {max_v:g}."
                        ),
                    }
                )

        # Enum membership check
        enum_vals = spec.get("enum_values") or []
        if enum_vals:
            allowed_exact = {str(v).strip().lower() for v in enum_vals}
            allowed_norm = {normalize_entity_name(str(v)) for v in enum_vals}
            if (
                val_str.lower() not in allowed_exact
                and normalize_entity_name(val_str) not in allowed_norm
            ):
                checked_keys.add((prop_norm, "in"))
                violations.append(
                    {
                        "code": "invalid_enum_value",
                        "severity": "hard",
                        "slot": sname,
                        "enum_name": spec.get("enum_name") or "",
                        "actual": val,
                        "allowed_values": list(enum_vals),
                        "message": (
                            f"Slot '{sname}' value {val!r} is not in allowed enum values "
                            f"{list(enum_vals)}."
                        ),
                    }
                )

        # Pattern check
        pat = str(spec.get("pattern") or "").strip()
        if pat:
            matched, err_msg = _safe_regex_search(pat, val_str)
            if matched is False:
                checked_keys.add((prop_norm, "pattern"))
                violations.append(
                    {
                        "code": "pattern_mismatch",
                        "severity": "hard",
                        "slot": sname,
                        "pattern": pat,
                        "actual": val,
                        "message": f"Slot '{sname}' value {val!r} does not match pattern /{pat}/.",
                    }
                )
            elif matched is None and err_msg:
                violations.append(
                    {
                        "code": "invalid_pattern_definition",
                        "severity": "warning",
                        "slot": sname,
                        "pattern": pat,
                        "message": err_msg,
                    }
                )

    # -----------------------------------------------------------------------
    # 6. Ontology Schema Diagnostics & Coverage Health
    # -----------------------------------------------------------------------

    def diagnose_ontology(self, *, domain: str | None = None) -> dict[str, Any]:
        """Return schema health, TBox vs ABox counts, orphans, unused enums, and conflicts."""
        idx = self._get_index()
        dom_low = (domain or "").strip().lower()

        scoped_classes = self._active_classes(idx, domain=domain, include_seed_defaults=False)
        scoped_link_types = {
            api: lt
            for api, lt in idx.link_types.items()
            if not dom_low or dom_low in [d.lower() for d in lt["domains"]]
        }
        scoped_enums = {
            en_name: en
            for en_name, en in idx.enums.items()
            if not dom_low or dom_low in [d.lower() for d in en["domains"]]
        }
        scoped_slots = {
            sn: s
            for sn, s in idx.slots.items()
            if not dom_low or dom_low in [d.lower() for d in s["domains"]]
        }
        scoped_pkgs = [
            p for p in idx.packages if not dom_low or dom_low in [d.lower() for d in p["domains"]]
        ]
        scoped_doc_ids = (
            set(idx.domain_to_docs.get(domain.strip(), set()))
            if domain and domain.strip()
            else set(idx.doc_titles.keys())
        )
        scoped_rules = [
            r
            for r in idx.rules
            if not dom_low
            or dom_low in [d.lower() for d in idx.doc_to_domains.get(r.document_id, [])]
        ]
        scoped_schema_rules = [
            sr
            for sr in idx.schema_rules
            if not dom_low or dom_low in [d.lower() for d in sr.get("domains", [])]
        ]
        scoped_constraints = [
            c
            for c in idx.constraints
            if not dom_low
            or dom_low in [d.lower() for d in idx.doc_to_domains.get(c.document_id, [])]
        ]
        scoped_entities = [
            e
            for e in idx.entities
            if not dom_low
            or any(
                dom_low == d.lower()
                for did in e.source_doc_ids
                for d in idx.doc_to_domains.get(did, [])
            )
        ]
        scoped_ent_ids = {e.id for e in scoped_entities}
        scoped_abox_links = [
            lk
            for lk in idx.abox_links
            if not dom_low
            or lk.source_entity_id in scoped_ent_ids
            or lk.target_entity_id in scoped_ent_ids
        ]

        # Connected classes via LinkTypes (including inherited endpoints)
        connected_via_links: set[str] = set()
        for lt in scoped_link_types.values():
            for ep in (*lt["source_object_types"], *lt["target_object_types"]):
                connected_via_links.add(ep)
                if ep in idx.classes:
                    connected_via_links.update(idx.classes[ep].descendants)

        orphan_classes: list[str] = []
        uninstantiated_classes: list[str] = []
        missing_desc_classes: list[str] = []
        abstract_count = 0
        concrete_count = 0

        for cname, tcls in sorted(scoped_classes.items()):
            if tcls.abstract:
                abstract_count += 1
            else:
                concrete_count += 1
                if tcls.instance_count == 0:
                    uninstantiated_classes.append(cname)
                has_hierarchy = bool(tcls.is_a or tcls.mixins or tcls.direct_children)
                if not has_hierarchy and cname not in connected_via_links:
                    orphan_classes.append(cname)
            if not tcls.description.strip():
                missing_desc_classes.append(cname)

        undeclared_entity_types = sorted(
            {
                e.entity_type
                for e in scoped_entities
                if e.entity_type not in idx.classes or idx.classes[e.entity_type].is_default_seed
            }
            - set(scoped_classes.keys())
        )

        unused_enums = sorted(
            ename for ename, en in scoped_enums.items() if not en["used_by_slots"]
        )
        missing_desc_ltypes = sorted(
            api for api, lt in scoped_link_types.items() if not (lt["description"] or "").strip()
        )
        missing_desc_enums = sorted(
            ename for ename, en in scoped_enums.items() if not (en["description"] or "").strip()
        )
        missing_desc_slots = sorted(
            sn for sn, s in scoped_slots.items() if not (s["description"] or "").strip()
        )

        # Domain coverage breakdown
        domain_coverage: list[dict[str, Any]] = []
        target_domains = [
            d for d in idx.domains.values() if not dom_low or d.api_name.lower() == dom_low
        ]
        for dom in sorted(target_domains, key=lambda d: d.api_name):
            d_api = dom.api_name
            d_low = d_api.lower()
            d_docs = idx.domain_to_docs.get(d_api, set())
            d_pkgs = [p for p in idx.packages if d_low in [x.lower() for x in p["domains"]]]
            d_otypes = [
                c
                for c in idx.classes.values()
                if not c.is_default_seed and d_low in [x.lower() for x in c.domains]
            ]
            d_ltypes = [
                lt for lt in idx.link_types.values() if d_low in [x.lower() for x in lt["domains"]]
            ]
            d_enums = [
                en for en in idx.enums.values() if d_low in [x.lower() for x in en["domains"]]
            ]
            d_rules = [r for r in idx.rules if r.document_id in d_docs]
            d_cons = [c for c in idx.constraints if c.document_id in d_docs]
            d_ents = [e for e in idx.entities if any(did in d_docs for did in e.source_doc_ids)]
            d_ent_ids = {e.id for e in d_ents}
            d_links = [
                lk
                for lk in idx.abox_links
                if lk.source_entity_id in d_ent_ids or lk.target_entity_id in d_ent_ids
            ]
            domain_coverage.append(
                {
                    "api_name": d_api,
                    "display_name": dom.display_name,
                    "document_count": len(d_docs),
                    "package_count": len(d_pkgs),
                    "object_type_count": len(d_otypes),
                    "link_type_count": len(d_ltypes),
                    "enum_count": len(d_enums),
                    "rule_count": len(d_rules),
                    "constraint_count": len(d_cons),
                    "entity_count": len(d_ents),
                    "link_count": len(d_links),
                    "has_tbox": bool(d_pkgs or d_otypes or d_ltypes),
                    "has_abox": bool(d_ents or d_links),
                }
            )

        scoped_conflicts = [
            cf
            for cf in idx.conflicts
            if not dom_low
            or any(
                cf["target"].startswith(cname) or cf["target"] == cname for cname in scoped_classes
            )
            or cf["target"] in scoped_enums
        ]
        scoped_dangling = [
            dr
            for dr in idx.dangling_references
            if not dom_low or dr["source"] in scoped_classes or dr["source"] in scoped_slots
        ]

        # Deterministic health score (0-100)
        penalty = (
            len(scoped_conflicts) * 15.0
            + len(scoped_dangling) * 12.0
            + min(len(orphan_classes), 5) * 3.0
            + min(len(unused_enums), 5) * 2.0
            + min(len(missing_desc_classes), 10) * 1.0
        )
        health_score = round(max(0.0, 100.0 - penalty), 1)
        if health_score >= 90:
            health_grade = "A"
        elif health_score >= 80:
            health_grade = "B"
        elif health_score >= 70:
            health_grade = "C"
        elif health_score >= 60:
            health_grade = "D"
        else:
            health_grade = "F"

        recommendations: list[str] = []
        if scoped_conflicts:
            recommendations.append(
                f"Resolve {len(scoped_conflicts)} cross-package schema conflict(s) "
                "(e.g. slot range/bound or enum divergence)."
            )
        if scoped_dangling:
            recommendations.append(
                f"Fix {len(scoped_dangling)} dangling TBox reference(s) to undefined "
                "classes/ranges."
            )
        if orphan_classes:
            recommendations.append(
                f"Connect {len(orphan_classes)} orphan class(es) via LinkTypes or is_a hierarchy: "
                f"{', '.join(orphan_classes[:5])}."
            )
        if unused_enums:
            recommendations.append(
                f"Review {len(unused_enums)} unused enum(s) not bound to any slot: "
                f"{', '.join(unused_enums[:5])}."
            )
        if uninstantiated_classes and len(scoped_entities) == 0:
            recommendations.append(
                f"Ontology is currently TBox-only ({len(uninstantiated_classes)} schema class(es), "
                "0 ABox entities); use TBox reasoning/validation tools or ingest data YAML."
            )

        return {
            "ontology_revision": idx.revision,
            "domain": domain,
            "health_score": health_score,
            "health_grade": health_grade,
            "tbox_counts": {
                "object_types": len(scoped_classes),
                "abstract_classes": abstract_count,
                "concrete_classes": concrete_count,
                "link_types": len(scoped_link_types),
                "slots": len(scoped_slots),
                "enums": len(scoped_enums),
                "rules": len(scoped_rules),
                "schema_rules": len(scoped_schema_rules),
                "constraints": len(scoped_constraints),
                "packages": len(scoped_pkgs),
                "domains": len(domain_coverage),
            },
            "abox_counts": {
                "documents": len(scoped_doc_ids),
                "entities": len(scoped_entities),
                "links": len(scoped_abox_links),
            },
            "packages": scoped_pkgs,
            "domain_coverage": domain_coverage,
            "orphan_classes": orphan_classes,
            "uninstantiated_classes": uninstantiated_classes,
            "undeclared_entity_types": undeclared_entity_types,
            "unused_enums": unused_enums,
            "missing_descriptions": {
                "classes": missing_desc_classes,
                "link_types": missing_desc_ltypes,
                "enums": missing_desc_enums,
                "slots": missing_desc_slots,
            },
            "dangling_references": scoped_dangling,
            "conflicts": scoped_conflicts,
            "recommendations": recommendations,
        }

    # -----------------------------------------------------------------------
    # 7. Zero-ABox / Merged TBox LinkML Export
    # -----------------------------------------------------------------------

    def export_merged_linkml(
        self,
        *,
        domain: str | None = None,
        title: str | None = None,
        source_id: str = "knowledge_base",
    ) -> LinkMLBuildResult:
        """Export a standards-compliant merged LinkML schema from TBox packages/types/links."""
        idx = self._get_index()
        dom_low = (domain or "").strip().lower()

        scoped_pkgs = [
            p for p in idx.packages if not dom_low or dom_low in [d.lower() for d in p["domains"]]
        ]
        scoped_classes = self._active_classes(idx, domain=domain, include_seed_defaults=False)
        scoped_ltypes = {
            api: lt
            for api, lt in idx.link_types.items()
            if not dom_low or dom_low in [d.lower() for d in lt["domains"]]
        }
        scoped_enums = {
            en_name: en
            for en_name, en in idx.enums.items()
            if not dom_low or dom_low in [d.lower() for d in en["domains"]]
        }
        scoped_rules = [
            r
            for r in idx.rules
            if not dom_low
            or dom_low in [d.lower() for d in idx.doc_to_domains.get(r.document_id, [])]
        ]
        scoped_constraints = [
            c
            for c in idx.constraints
            if not dom_low
            or dom_low in [d.lower() for d in idx.doc_to_domains.get(c.document_id, [])]
        ]

        resolved_title = (title or "").strip() or (
            scoped_pkgs[0]["title"] or scoped_pkgs[0]["schema_name"]
            if len(scoped_pkgs) == 1
            else (f"doc-tor Domain Ontology: {domain}" if domain else "doc-tor Merged LinkML TBox")
        )
        schema_name = (
            scoped_pkgs[0]["schema_name"]
            if len(scoped_pkgs) == 1 and _NCNAME_RE.match(scoped_pkgs[0]["schema_name"])
            else _to_snake_case(resolved_title, prefix="ontology")
        )
        schema_id = (
            scoped_pkgs[0]["schema_id"]
            if len(scoped_pkgs) == 1 and scoped_pkgs[0]["schema_id"]
            else f"https://doc-tor.local/schemas/{schema_name}"
        )

        # Merge prefixes
        prefixes: dict[str, str] = {
            "linkml": "https://w3id.org/linkml/",
            "doc_tor": "https://doc-tor.local/ontology/",
            "schema": "http://schema.org/",
            "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        }
        for p in reversed(scoped_pkgs):
            raw_s = idx.raw_schemas.get(p["document_id"]) or {}
            raw_p = raw_s.get("prefixes")
            if isinstance(raw_p, dict):
                for pk, pv in raw_p.items():
                    if str(pk).strip() and str(pv or "").strip():
                        prefixes[str(pk).strip()] = str(pv).strip()

        # Merge enums
        enums_dict: dict[str, dict[str, Any]] = {}
        for ename, en in sorted(scoped_enums.items()):
            safe_ename = (
                ename if _NCNAME_RE.match(ename) else _to_pascal_case(ename, fallback="Enum")
            )
            pv_map: dict[str, dict[str, Any]] = {}
            for v in en["values"]:
                entry: dict[str, Any] = {}
                if v.get("description"):
                    entry["description"] = v["description"]
                if v.get("meaning"):
                    entry["meaning"] = v["meaning"]
                pv_map[v["text"]] = entry
            en_obj: dict[str, Any] = {"permissible_values": pv_map}
            if en.get("description"):
                en_obj["description"] = en["description"]
            enums_dict[safe_ename] = en_obj

        # Merge classes & slots from raw LinkML packages first (highest fidelity!)
        classes_dict: dict[str, dict[str, Any]] = {
            "DocumentOntologyModel": {
                "tree_root": True,
                "description": f"Root ontology container for '{resolved_title}'.",
                "slots": ["entities", "stateful_links"],
                "annotations": {"source_id": source_id},
            },
            "OntologyEntity": {
                "abstract": True,
                "description": "Base class for modeled ontology entities.",
                "slots": ["id", "type", "name", "aliases", "summary", "source_document_id"],
            },
            "StatefulRelation": {
                "description": "Reified ontology relationship.",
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
        slots_dict: dict[str, dict[str, Any]] = {
            "id": {"identifier": True, "range": "string", "required": True},
            "type": {"designates_type": True, "range": "string"},
            "name": {"range": "string", "required": True},
            "aliases": {"range": "string", "multivalued": True},
            "summary": {"range": "string"},
            "source_document_id": {"range": "string"},
            "source_entity": {"range": "OntologyEntity", "required": True},
            "target_entity": {"range": "OntologyEntity", "required": True},
            "relation_type": {"range": "string", "required": True},
            "link_status": {"range": "string", "required": True},
            "condition": {"range": "string"},
            "evidence_excerpt": {"range": "string"},
            "entities": {
                "range": "OntologyEntity",
                "multivalued": True,
                "inlined_as_list": True,
            },
            "stateful_links": {
                "range": "StatefulRelation",
                "multivalued": True,
                "inlined_as_list": True,
            },
        }

        top_rules: list[dict[str, Any]] = []
        seen_top_rule_titles: set[str] = set()

        for p in reversed(scoped_pkgs):
            raw_s = idx.raw_schemas.get(p["document_id"]) or {}
            raw_slots = raw_s.get("slots")
            if isinstance(raw_slots, dict):
                for sn, sdef in raw_slots.items():
                    s_key = str(sn).strip()
                    if not s_key or not _NCNAME_RE.match(s_key):
                        continue
                    if s_key in _RESERVED_BASE_SLOTS and s_key in slots_dict:
                        continue
                    slots_dict[s_key] = _sanitize_yaml_value(sdef) if isinstance(sdef, dict) else {}

            raw_classes = raw_s.get("classes")
            if isinstance(raw_classes, dict):
                for cn, cdef in raw_classes.items():
                    c_key = str(cn).strip()
                    if not c_key or not _NCNAME_RE.match(c_key):
                        continue
                    if c_key in {"DocumentOntologyModel", "OntologyEntity", "StatefulRelation"}:
                        continue
                    if isinstance(cdef, dict):
                        cleaned_cdef = _sanitize_yaml_value(cdef)
                        if c_key not in classes_dict:
                            classes_dict[c_key] = cleaned_cdef
                        else:
                            existing_c = classes_dict[c_key]
                            existing_c["slots"] = _merge_unique(
                                list(existing_c.get("slots") or []),
                                list(cleaned_cdef.get("slots") or []),
                            )
                            if cleaned_cdef.get("description") and not existing_c.get(
                                "description"
                            ):
                                existing_c["description"] = cleaned_cdef["description"]
                            if cleaned_cdef.get("attributes"):
                                existing_c.setdefault("attributes", {}).update(
                                    cleaned_cdef["attributes"]
                                )
                            if cleaned_cdef.get("slot_usage"):
                                existing_c.setdefault("slot_usage", {}).update(
                                    cleaned_cdef["slot_usage"]
                                )
                            if cleaned_cdef.get("rules"):
                                existing_c.setdefault("rules", []).extend(cleaned_cdef["rules"])

            raw_top_rules = raw_s.get("rules")
            if isinstance(raw_top_rules, list):
                for rr in raw_top_rules:
                    if isinstance(rr, dict):
                        rtitle = str(rr.get("title") or rr.get("name") or "").strip()
                        if rtitle and rtitle not in seen_top_rule_titles:
                            seen_top_rule_titles.add(rtitle)
                            top_rules.append(_sanitize_yaml_value(rr))

        # Add any OntologyTypes not already present from raw LinkML packages
        for cname, tcls in sorted(scoped_classes.items()):
            safe_cname = cname if _NCNAME_RE.match(cname) else _to_pascal_case(cname)
            if safe_cname in classes_dict:
                continue
            cls_slots: list[str] = []
            for prop in tcls.own_properties:
                s_key = (
                    prop["name"]
                    if _NCNAME_RE.match(prop["name"]) and prop["name"] not in _RESERVED_BASE_SLOTS
                    else _to_snake_case(prop["name"], prefix="prop")
                )
                if s_key in _RESERVED_BASE_SLOTS:
                    s_key = f"attr_{s_key}"
                if s_key not in slots_dict:
                    s_rng = prop.get("enum_name") or prop.get("value_type") or "string"
                    if s_rng == "enum" and prop.get("enum_values"):
                        en_n = f"{_to_pascal_case(s_key, fallback='Allowed')}Enum"
                        enums_dict.setdefault(
                            en_n,
                            {"permissible_values": {str(v): {} for v in prop["enum_values"]}},
                        )
                        s_rng = en_n
                    elif s_rng not in _LINKML_BUILTIN_TYPES and s_rng not in enums_dict:
                        s_rng = "string"
                    s_obj: dict[str, Any] = {"range": s_rng}
                    if prop.get("description"):
                        s_obj["description"] = prop["description"]
                    if prop.get("required"):
                        s_obj["required"] = True
                    if prop.get("multivalued"):
                        s_obj["multivalued"] = True
                    if prop.get("min_value") is not None:
                        s_obj["minimum_value"] = prop["min_value"]
                    if prop.get("max_value") is not None:
                        s_obj["maximum_value"] = prop["max_value"]
                    if prop.get("pattern"):
                        s_obj["pattern"] = prop["pattern"]
                    slots_dict[s_key] = s_obj
                if s_key not in cls_slots:
                    cls_slots.append(s_key)

            c_obj: dict[str, Any] = {
                "is_a": (
                    tcls.is_a if tcls.is_a and tcls.is_a in classes_dict else "OntologyEntity"
                ),
                "description": tcls.description or f"Modeled {safe_cname} class.",
            }
            if tcls.abstract:
                c_obj["abstract"] = True
            if cls_slots:
                c_obj["slots"] = cls_slots
            classes_dict[safe_cname] = c_obj

        # Ensure LinkTypes not already present as relation slots are represented on source classes
        for lt_api, lt in sorted(scoped_ltypes.items()):
            s_key = lt.get("slot_name") or _to_snake_case(lt_api, prefix="rel")
            if not _NCNAME_RE.match(s_key):
                s_key = _to_snake_case(lt_api, prefix="rel")
            if s_key in _RESERVED_BASE_SLOTS:
                s_key = f"rel_{s_key}"
            targets = [t for t in lt["target_object_types"] if t in classes_dict]
            rng = targets[0] if len(targets) == 1 else "OntologyEntity"
            if s_key not in slots_dict:
                slots_dict[s_key] = {
                    "title": lt["display_name"],
                    "range": rng,
                    "multivalued": lt["cardinality"] not in {"ONE_TO_ONE", "MANY_TO_ONE"},
                    "description": lt["description"] or f"Ontology relation {lt_api}.",
                }
            for src in lt["source_object_types"]:
                if src in classes_dict:
                    c_slots = list(classes_dict[src].get("slots") or [])
                    if s_key not in c_slots and s_key not in (
                        classes_dict[src].get("attributes") or {}
                    ):
                        c_slots.append(s_key)
                        classes_dict[src]["slots"] = c_slots

        # Sanitize all references so validate_linkml_schema passes cleanly
        valid_ranges = _LINKML_BUILTIN_TYPES | set(classes_dict.keys()) | set(enums_dict.keys())
        for s_key, s_def in slots_dict.items():
            if not isinstance(s_def, dict):
                slots_dict[s_key] = {"range": "string"}
                continue
            rng = str(s_def.get("range") or "string")
            if rng not in valid_ranges:
                s_def["range"] = "string"

        for _c_key, c_def in classes_dict.items():
            if not isinstance(c_def, dict):
                continue
            parent = c_def.get("is_a")
            if parent and parent not in classes_dict:
                c_def["is_a"] = "OntologyEntity"
            if isinstance(c_def.get("slots"), list):
                cleaned_slots = []
                for s_ref in c_def["slots"]:
                    if s_ref not in slots_dict:
                        slots_dict[s_ref] = {"range": "string"}
                    cleaned_slots.append(s_ref)
                c_def["slots"] = cleaned_slots
            if isinstance(c_def.get("slot_usage"), dict):
                for u_name, u_def in list(c_def["slot_usage"].items()):
                    if u_name not in slots_dict:
                        slots_dict[u_name] = {"range": "string"}
                    if isinstance(u_def, dict):
                        u_rng = u_def.get("range")
                        if u_rng and str(u_rng) not in valid_ranges:
                            u_def["range"] = "string"

        domain_classes = [
            cn
            for cn, cd in classes_dict.items()
            if cn not in _HELPER_CLASS_NAMES
            and not bool((cd or {}).get("tree_root"))
            and not bool((cd or {}).get("abstract"))
        ]

        schema_dict: dict[str, Any] = {
            "id": schema_id,
            "name": schema_name,
            "title": resolved_title,
            "description": (
                f"Merged LinkML TBox ontology schema for '{resolved_title}' "
                f"({len(domain_classes)} concrete domain classes, {len(slots_dict)} slots, "
                f"{len(enums_dict)} enums, {len(scoped_ltypes)} link types)."
            ),
            "version": "1.0.0",
            "prefixes": prefixes,
            "default_prefix": "doc_tor",
            "default_range": "string",
            "imports": ["linkml:types"],
            "classes": classes_dict,
            "slots": slots_dict,
            "enums": enums_dict,
        }
        if top_rules:
            schema_dict["rules"] = top_rules

        data_model: dict[str, Any] = {"entities": [], "stateful_links": []}
        issues = validate_linkml_schema(schema_dict)
        yaml_text = render_linkml_yaml(schema_dict)
        data_yaml_text = render_linkml_yaml(data_model)

        class_rule_count = sum(
            len(cd.get("rules") or []) + len(cd.get("invariants") or [])
            for cd in classes_dict.values()
            if isinstance(cd, dict)
        )
        stats = {
            "classes": len(classes_dict),
            "domain_classes": len(domain_classes),
            "slots": len(slots_dict),
            "enums": len(enums_dict),
            "link_types": len(scoped_ltypes),
            "rules": max(len(scoped_rules), len(top_rules) + class_rule_count),
            "constraints": len(scoped_constraints),
            "entities_modeled": 0,
            "links_modeled": 0,
            "data_instances": 0,
        }

        return LinkMLBuildResult(
            schema_id=schema_id,
            schema_name=schema_name,
            title=resolved_title,
            yaml_text=yaml_text,
            schema_dict=schema_dict,
            data_instances=[],
            data_model=data_model,
            data_yaml_text=data_yaml_text,
            stats=stats,
            valid=not any(i.severity == "error" for i in issues),
            validation_issues=issues,
            schema_source="imported" if scoped_pkgs else "merged_tbox",
        )
