"""Palantir Ontology Schema Indexer, Path Reasoner, Impact Analyzer & Diagnostics Engine.

Reads materialized ``OntologyType`` (ObjectTypes), ``OntologyInterface`` (Interfaces),
``OntologyValueType`` (ValueTypes), ``LinkTypeDefinition`` (LinkTypes), ``OntologyRule``,
``OntologyConstraint``, ``EntityInstance`` (Objects), ``RelationLink`` (Links), and
``BusinessDomain`` records directly from the unified SQLite Ontology Store, with graceful
fallback to ``document_linkml_packages`` YAML for legacy rows imported prior to v12.

Validation logic is converged in ``doc_tor.ontology.evaluator`` and
``doc_tor.ontology.kinetic`` (single source of truth).
"""

from __future__ import annotations

import hashlib
import threading
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any

import yaml
from pydantic import BaseModel, Field

from doc_tor.models.ontology import (
    BusinessDomain,
    EntityInstance,
    LinkStatus,
    OntologyConstraint,
    OntologyRule,
    PropertySpec,
)
from doc_tor.ontology.evaluator import ConstraintEvaluator
from doc_tor.ontology.linkml import (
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


# ---------------------------------------------------------------------------
# Request Schemas (shared by REST API v2 and MCP Server)
# ---------------------------------------------------------------------------


class SchemaQueryRequest(BaseModel):
    """Unified Palantir Ontology schema inspection request."""

    domain: str | None = None
    document_id: str | None = None
    object_type: str | None = None
    interface: str | None = None
    value_type: str | None = None
    link_type: str | None = None
    search: str | None = None
    query: str | None = None  # backward-compatible alias for `search`
    kind: str = "all"
    include_inherited: bool = True
    include_rules: bool = False
    include_constraints: bool = False


class SchemaPathRequest(BaseModel):
    """Multi-hop LinkType path reasoning request between ObjectTypes / Interfaces."""

    source_type: str
    target_type: str
    polymorphic: bool = True
    include_interface_bindings: bool = True
    include_inheritance: bool | None = None  # backward-compatible alias for `polymorphic`
    directed: bool = False
    max_depth: int = Field(default=5, ge=1, le=10)
    max_paths: int = Field(default=10, ge=1, le=50)
    domain: str | None = None


class ImpactAnalysisRequest(BaseModel):
    """Blast-radius and dependency impact analysis request."""

    target: str
    target_kind: str = "auto"  # auto | object_type | interface | link_type | value_type | property
    domain: str | None = None
    max_depth: int = Field(default=3, ge=1, le=8)


class CandidateValidationRequest(BaseModel):
    """Candidate new-Object pre-validation payload (delegates to Kinetic simulation)."""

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


def _prop_spec_to_dict(
    prop: PropertySpec,
    value_types_catalog: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    vt_name = (prop.value_type_name or "").strip()
    if not vt_name and prop.value_type in value_types_catalog:
        vt_name = prop.value_type
    permissible: list[str] = []
    if vt_name and vt_name in value_types_catalog:
        permissible = [v["value"] for v in value_types_catalog[vt_name]["permissible_values"]]
    for ev in prop.enum_values:
        if ev and ev not in permissible:
            permissible.append(ev)
    return {
        "name": prop.name,
        "value_type": vt_name or prop.value_type or "string",
        "value_type_name": vt_name or None,
        "base_type": (
            value_types_catalog[vt_name]["base_type"]
            if vt_name and vt_name in value_types_catalog
            else (prop.value_type or "string")
        ),
        "description": prop.description,
        "required": prop.required,
        "identifier": False,
        "unit": prop.unit,
        "min_value": prop.min_value,
        "max_value": prop.max_value,
        "permissible_values": permissible,
        "pattern": prop.pattern,
        "multivalued": prop.multivalued,
        "examples": list(prop.examples),
        "inherited_from": None,
    }


# ---------------------------------------------------------------------------
# Internal Cached Palantir Ontology Schema Index Data Structures
# ---------------------------------------------------------------------------


@dataclass
class _SchemaInterface:
    name: str
    api_name: str
    display_name: str
    description: str = ""
    extends: list[str] = field(default_factory=list)
    all_extends: list[str] = field(default_factory=list)
    direct_implementing_object_types: list[str] = field(default_factory=list)
    implementing_object_types: list[str] = field(default_factory=list)
    child_interfaces: list[str] = field(default_factory=list)
    from_linkml_package: bool = False
    identifier_slots: list[str] = field(default_factory=list)
    own_slots: dict[str, dict[str, Any]] = field(default_factory=dict)
    slot_usage_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    own_properties: list[dict[str, Any]] = field(default_factory=list)
    inherited_properties: list[dict[str, Any]] = field(default_factory=list)
    effective_properties: list[dict[str, Any]] = field(default_factory=list)
    own_relations: list[str] = field(default_factory=list)
    effective_relations: list[str] = field(default_factory=list)
    required_relation_slots: list[dict[str, Any]] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    source_doc_ids: list[str] = field(default_factory=list)
    package_names: list[str] = field(default_factory=list)


@dataclass
class _SchemaObjectType:
    name: str
    api_name: str
    display_name: str
    description: str = ""
    implements: list[str] = field(default_factory=list)
    effective_interfaces: list[str] = field(default_factory=list)
    parent_type: str | None = None
    parent_chain: list[str] = field(default_factory=list)
    child_object_types: list[str] = field(default_factory=list)
    descendant_object_types: list[str] = field(default_factory=list)
    primary_key: str = "id"
    title_property: str = "name"
    is_default_seed: bool = False
    from_linkml_package: bool = False
    identifier_slots: list[str] = field(default_factory=list)
    own_slots: dict[str, dict[str, Any]] = field(default_factory=dict)
    slot_usage_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    own_properties: list[dict[str, Any]] = field(default_factory=list)
    inherited_properties: list[dict[str, Any]] = field(default_factory=list)
    effective_properties: list[dict[str, Any]] = field(default_factory=list)
    own_relations: list[str] = field(default_factory=list)
    effective_relations: list[str] = field(default_factory=list)
    required_relation_slots: list[dict[str, Any]] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    source_doc_ids: list[str] = field(default_factory=list)
    package_names: list[str] = field(default_factory=list)
    object_count: int = 0


@dataclass
class _SchemaIndex:
    revision: int
    object_types: dict[str, _SchemaObjectType]
    interfaces: dict[str, _SchemaInterface]
    link_types: dict[str, dict[str, Any]]
    value_types: dict[str, dict[str, Any]]
    properties: dict[str, dict[str, Any]]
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
    instance_links: list[Any]
    conflicts: list[dict[str, Any]]
    dangling_references: list[dict[str, Any]]
    type_ancestors_map: dict[str, set[str]]
    has_non_seed_types: bool


# ---------------------------------------------------------------------------
# OntologySchemaReasoner
# ---------------------------------------------------------------------------


class OntologySchemaReasoner:
    """Cached Palantir Ontology schema index & deterministic reasoning engine."""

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
        self._cached_index: _SchemaIndex | None = None

    # -- Cache & Index Building --

    def _compute_cache_key(
        self,
    ) -> tuple[int, int, tuple[tuple[str, str, str, str], ...], list[dict[str, Any]]]:
        rev = self.graph_store.get_ontology_revision()
        cache_ver = int(getattr(self.graph_store, "cache_version", 0))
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
        return rev, cache_ver, fp, pkgs

    def _get_index(self) -> _SchemaIndex:
        with self._lock:
            rev, cache_ver, fp, pkgs = self._compute_cache_key()
            key = (rev, cache_ver, fp)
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
        """Return ``{type_name: {parent_types..., implemented_interfaces...}}`` for matching."""
        return self._get_index().type_ancestors_map

    def has_ontology_schema(self, *, domain: str | None = None) -> bool:
        """Return True when registered ObjectTypes, Interfaces, LinkTypes, or packages exist."""
        idx = self._get_index()
        if domain and domain.strip():
            dom_low = domain.strip().lower()
            if any(dom_low in [d.lower() for d in p["domains"]] for p in idx.packages):
                return True
            if any(
                not ot.is_default_seed and dom_low in [d.lower() for d in ot.domains]
                for ot in idx.object_types.values()
            ):
                return True
            if any(
                dom_low in [d.lower() for d in iface.domains]
                for iface in idx.interfaces.values()
            ):
                return True
            return any(
                dom_low in [d.lower() for d in lt["domains"]] for lt in idx.link_types.values()
            )
        if idx.packages or idx.link_types or idx.interfaces or idx.value_types:
            return True
        return idx.has_non_seed_types

    def _build_index(self, rev: int, pkgs: list[dict[str, Any]]) -> _SchemaIndex:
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

        # 1. Read materialized first-class Palantir Ontology records directly from SQLite
        entities = self.graph_store.list_entities()
        instance_links = self.graph_store.list_links()
        rules = self.graph_store.list_rules()
        constraints = self.graph_store.list_constraints()
        stored_otypes = self.graph_store.list_types()
        stored_ltypes = self.graph_store.list_link_types()
        stored_interfaces = (
            self.graph_store.list_interfaces()
            if hasattr(self.graph_store, "list_interfaces")
            else []
        )
        stored_value_types = (
            self.graph_store.list_value_types()
            if hasattr(self.graph_store, "list_value_types")
            else []
        )

        inst_counts: Counter[str] = Counter(e.entity_type for e in entities)
        link_counts: Counter[str] = Counter(lk.relation_type.upper() for lk in instance_links)

        object_types: dict[str, _SchemaObjectType] = {}
        interfaces: dict[str, _SchemaInterface] = {}
        value_types_catalog: dict[str, dict[str, Any]] = {}
        link_types_catalog: dict[str, dict[str, Any]] = {}
        properties_catalog: dict[str, dict[str, Any]] = {}
        packages_out: list[dict[str, Any]] = []
        raw_schemas: dict[str, dict[str, Any]] = {}
        schema_rules_all: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        dangling_refs: list[dict[str, Any]] = []

        # 1a. Seed materialized ValueTypes from SQLite
        for vt in stored_value_types:
            vt_name = vt.name.strip()
            if not vt_name:
                continue
            vt_doms = list(vt.domain_api_names)
            if vt.domain and vt.domain not in vt_doms:
                vt_doms.append(vt.domain)
            pvals = [
                {
                    "value": opt.value,
                    "description": opt.description,
                    "meaning": opt.meaning,
                }
                for opt in vt.permissible_values
            ]
            value_types_catalog[vt_name] = {
                "rid": f"ri.doc-tor.value-type.{vt.api_name or vt_name}",
                "id": vt.id,
                "name": vt_name,
                "api_name": vt.api_name or vt_name,
                "display_name": vt.display_name or vt_name,
                "description": vt.description,
                "base_type": vt.base_type or "string",
                "permissible_values": pvals,
                "value_count": len(pvals),
                "used_by_properties": [],
                "used_by_object_types": [],
                "used_by_interfaces": [],
                "domains": vt_doms,
                "source_doc_ids": list(vt.source_document_ids),
            }

        # 1b. Seed materialized Interfaces from SQLite
        for iface in stored_interfaces:
            iname = iface.name.strip()
            if not iname:
                continue
            iface_doms = list(iface.domain_api_names)
            if iface.domain and iface.domain not in iface_doms:
                iface_doms.append(iface.domain)
            s_iface = _SchemaInterface(
                name=iname,
                api_name=iface.api_name or iname,
                display_name=iface.display_name or iname,
                description=iface.description,
                extends=[e for e in iface.extends if e and e not in _HELPER_CLASS_NAMES],
                own_relations=list(iface.allowed_relations),
                domains=iface_doms,
                source_doc_ids=list(iface.source_document_ids),
            )
            for prop in iface.properties:
                if prop.name in _ENTITY_META_SLOTS:
                    continue
                s_iface.own_slots[prop.name] = _prop_spec_to_dict(prop, value_types_catalog)
            interfaces[iname] = s_iface

        # 1c. Seed materialized ObjectTypes from SQLite
        for ot in stored_otypes:
            ot_name = ot.name.strip()
            if not ot_name or ot_name in interfaces:
                continue
            is_seed = (
                ot_name in _DEFAULT_SEED_TYPE_NAMES
                and not ot.source_doc_ids
                and not ot.domain_api_names
                and not ot.implements
                and not ot.parent_type
                and inst_counts.get(ot_name, 0) == 0
            )
            s_ot = _SchemaObjectType(
                name=ot_name,
                api_name=ot.api_name or ot_name,
                display_name=ot.display_name or ot_name,
                description=ot.description,
                implements=[i for i in ot.implements if i and i not in _HELPER_CLASS_NAMES],
                parent_type=(
                    ot.parent_type
                    if ot.parent_type and ot.parent_type not in _HELPER_CLASS_NAMES
                    else None
                ),
                primary_key=ot.primary_key or "id",
                title_property=ot.title_property or "name",
                is_default_seed=is_seed,
                own_relations=list(ot.allowed_relations),
                domains=list(ot.domain_api_names),
                source_doc_ids=list(ot.source_doc_ids),
                object_count=inst_counts.get(ot_name, 0),
            )
            for prop in ot.properties:
                if prop.name in _ENTITY_META_SLOTS:
                    continue
                s_ot.own_slots[prop.name] = _prop_spec_to_dict(prop, value_types_catalog)
            object_types[ot_name] = s_ot

        # 1d. Seed materialized LinkTypes from SQLite
        for lt in stored_ltypes:
            api = lt.api_name.strip().upper()
            link_types_catalog[api] = {
                "rid": f"ri.doc-tor.link-type.{api}",
                "api_name": api,
                "display_name": lt.display_name or api.replace("_", " ").title(),
                "description": lt.description,
                "source_object_types": list(lt.source_object_types),
                "target_object_types": list(lt.target_object_types),
                "declared_source_types": [],
                "declared_target_types": [],
                "resolved_source_object_types": [],
                "resolved_target_object_types": [],
                "cardinality": lt.cardinality,
                "allowed_statuses": list(lt.allowed_statuses) or [LinkStatus.ACTIVE.value],
                "domains": list(lt.domain_api_names),
                "source_doc_ids": list(lt.source_doc_ids),
                "link_count": link_counts.get(api, 0),
                "property_name": "",
                "required": False,
                "multivalued": lt.cardinality not in {"ONE_TO_ONE", "MANY_TO_ONE"},
            }

        # 2. Enrich with persisted LinkML packages (provenance, schema rules, conflicts,
        #    slot_usage/identifier metadata, and graceful fallback for pre-v12 legacy rows)
        slot_origin_types: dict[
            tuple[str, str], list[tuple[str, str, float | None, float | None]]
        ] = {}
        class_origin_isa: dict[str, list[tuple[str, str]]] = {}
        vt_origin_vals: dict[str, list[tuple[str, set[str]]]] = {}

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

            # 2a. ValueTypes (conflict tracking + legacy fallback if not materialized in SQLite)
            pkg_enums = extract_schema_enums(parsed)
            pkg_vt_names: list[str] = []
            for en in pkg_enums:
                ename = en["name"]
                pkg_vt_names.append(ename)
                val_texts = {v["text"] for v in en["values"]}
                vt_origin_vals.setdefault(ename, []).append((schema_name, val_texts))
                if ename not in value_types_catalog:
                    pvals = [
                        {
                            "value": v["text"],
                            "description": v.get("description") or "",
                            "meaning": v.get("meaning") or "",
                        }
                        for v in en["values"]
                    ]
                    value_types_catalog[ename] = {
                        "rid": f"ri.doc-tor.value-type.{ename}",
                        "id": "",
                        "name": ename,
                        "api_name": ename,
                        "display_name": ename,
                        "description": en.get("description") or "",
                        "base_type": "string",
                        "permissible_values": pvals,
                        "value_count": len(pvals),
                        "used_by_properties": [],
                        "used_by_object_types": [],
                        "used_by_interfaces": [],
                        "domains": list(pkg_domains),
                        "source_doc_ids": [doc_id],
                    }
                else:
                    existing_vt = value_types_catalog[ename]
                    existing_vt["domains"] = _merge_unique(existing_vt["domains"], pkg_domains)
                    existing_vt["source_doc_ids"] = _merge_unique(
                        existing_vt["source_doc_ids"], [doc_id]
                    )

            # 2b. Schema-level & class-level rules / invariants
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

            # Identify abstract / mixin classes in this YAML package
            pkg_interface_names: set[str] = set()
            for cn, craw in classes_dict.items():
                ck = str(cn).strip()
                if not ck or ck in _HELPER_CLASS_NAMES:
                    continue
                cdef = craw if isinstance(craw, dict) else {}
                if bool(cdef.get("abstract")) or bool(cdef.get("mixin")):
                    pkg_interface_names.add(ck)

            # 2c. Classes -> enrich materialized Interfaces & ObjectTypes (+ legacy fallback)
            pkg_ot_names: list[str] = []
            pkg_iface_list: list[str] = []
            for cls_name, cls_raw in classes_dict.items():
                cls_key = str(cls_name).strip()
                if not cls_key:
                    continue
                cls_def = cls_raw if isinstance(cls_raw, dict) else {}
                if cls_key in _HELPER_CLASS_NAMES and inst_counts.get(cls_key, 0) == 0:
                    continue

                is_iface = (
                    cls_key in interfaces
                    or cls_key in pkg_interface_names
                    or bool(cls_def.get("abstract"))
                    or bool(cls_def.get("mixin"))
                )
                if is_iface:
                    pkg_iface_list.append(cls_key)
                else:
                    pkg_ot_names.append(cls_key)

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

                target_node: _SchemaInterface | _SchemaObjectType
                if is_iface:
                    s_iface = interfaces.get(cls_key)
                    if s_iface is None:
                        s_iface = _SchemaInterface(
                            name=cls_key,
                            api_name=cls_key,
                            display_name=display_name or cls_key,
                            description=desc,
                            extends=_merge_unique(
                                [eff_is_a] if eff_is_a else [],
                                mixins_list,
                            ),
                            from_linkml_package=True,
                            domains=list(pkg_domains),
                            source_doc_ids=[doc_id],
                            package_names=[schema_name],
                        )
                        interfaces[cls_key] = s_iface
                    else:
                        s_iface.from_linkml_package = True
                        if desc and not s_iface.description:
                            s_iface.description = desc
                        if eff_is_a:
                            s_iface.extends = _merge_unique(s_iface.extends, [eff_is_a])
                        s_iface.extends = _merge_unique(s_iface.extends, mixins_list)
                        s_iface.domains = _merge_unique(s_iface.domains, pkg_domains)
                        s_iface.source_doc_ids = _merge_unique(s_iface.source_doc_ids, [doc_id])
                        s_iface.package_names = _merge_unique(
                            s_iface.package_names, [schema_name]
                        )
                    target_node = s_iface
                else:
                    s_ot = object_types.get(cls_key)
                    if s_ot is None:
                        impls = list(mixins_list)
                        parent_t: str | None = None
                        if eff_is_a:
                            if eff_is_a in interfaces or eff_is_a in pkg_interface_names:
                                impls = _merge_unique([eff_is_a], impls)
                            else:
                                parent_t = eff_is_a
                        s_ot = _SchemaObjectType(
                            name=cls_key,
                            api_name=cls_key,
                            display_name=display_name or cls_key,
                            description=desc,
                            implements=impls,
                            parent_type=parent_t,
                            is_default_seed=False,
                            from_linkml_package=True,
                            domains=list(pkg_domains),
                            source_doc_ids=[doc_id],
                            package_names=[schema_name],
                            object_count=inst_counts.get(cls_key, 0),
                        )
                        object_types[cls_key] = s_ot
                    else:
                        s_ot.from_linkml_package = True
                        s_ot.is_default_seed = False
                        if desc and not s_ot.description:
                            s_ot.description = desc
                        if eff_is_a:
                            if eff_is_a in interfaces or eff_is_a in pkg_interface_names:
                                s_ot.implements = _merge_unique(s_ot.implements, [eff_is_a])
                            elif not s_ot.parent_type:
                                s_ot.parent_type = eff_is_a
                        s_ot.implements = _merge_unique(s_ot.implements, mixins_list)
                        s_ot.domains = _merge_unique(s_ot.domains, pkg_domains)
                        s_ot.source_doc_ids = _merge_unique(s_ot.source_doc_ids, [doc_id])
                        s_ot.package_names = _merge_unique(s_ot.package_names, [schema_name])
                    target_node = s_ot

                # Enrich slots / inline attributes / slot_usage overrides / required relations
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
                        target_node.slot_usage_overrides[u_str] = {
                            **target_node.slot_usage_overrides.get(u_str, {}),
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
                    if is_id and s_name not in target_node.identifier_slots:
                        target_node.identifier_slots.append(s_name)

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
                    vt_name = rng if rng in value_types_catalog or rng in enums_dict else ""
                    pvals = (
                        [v["value"] for v in value_types_catalog[vt_name]["permissible_values"]]
                        if vt_name and vt_name in value_types_catalog
                        else []
                    )
                    base_type = (
                        value_types_catalog[vt_name]["base_type"]
                        if vt_name and vt_name in value_types_catalog
                        else (
                            rng if is_rel_slot else _RANGE_TO_VALUE_TYPE.get(rng.lower(), "string")
                        )
                    )

                    slot_origin_types.setdefault((cls_key, s_name), []).append(
                        (schema_name, rng, min_v, max_v)
                    )

                    if is_rel_slot:
                        rel_api = _normalize_relation_type(s_def.get("title") or s_name)
                        target_node.own_relations = _merge_unique(
                            target_node.own_relations, [rel_api]
                        )
                        if is_req:
                            target_node.required_relation_slots.append(
                                {
                                    "property_name": s_name,
                                    "relation_type": rel_api,
                                    "target_type": rng,
                                    "multivalued": is_mv,
                                }
                            )
                        card = "ONE_TO_MANY" if is_mv else "ONE_TO_ONE"
                        if rel_api not in link_types_catalog:
                            link_types_catalog[rel_api] = {
                                "rid": f"ri.doc-tor.link-type.{rel_api}",
                                "api_name": rel_api,
                                "display_name": str(s_def.get("title") or "").strip()
                                or rel_api.replace("_", " ").title(),
                                "description": s_desc,
                                "source_object_types": [cls_key],
                                "target_object_types": [rng],
                                "declared_source_types": [cls_key],
                                "declared_target_types": [rng],
                                "resolved_source_object_types": [],
                                "resolved_target_object_types": [],
                                "cardinality": card,
                                "allowed_statuses": [LinkStatus.ACTIVE.value],
                                "domains": list(pkg_domains),
                                "source_doc_ids": [doc_id],
                                "link_count": link_counts.get(rel_api, 0),
                                "property_name": s_name,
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
                            if not lt_entry["property_name"]:
                                lt_entry["property_name"] = s_name
                            if s_desc and not lt_entry["description"]:
                                lt_entry["description"] = s_desc
                            lt_entry["required"] = lt_entry["required"] or is_req
                            lt_entry["multivalued"] = lt_entry["multivalued"] or is_mv
                    elif s_name not in _ENTITY_META_SLOTS:
                        existing_prop = target_node.own_slots.get(s_name)
                        if existing_prop is None:
                            target_node.own_slots[s_name] = {
                                "name": s_name,
                                "value_type": vt_name or base_type,
                                "value_type_name": vt_name or None,
                                "base_type": base_type,
                                "description": s_desc,
                                "required": is_req,
                                "identifier": is_id,
                                "unit": unit_str,
                                "min_value": min_v,
                                "max_value": max_v,
                                "permissible_values": pvals,
                                "pattern": pat,
                                "multivalued": is_mv,
                                "examples": examples,
                                "inherited_from": None,
                            }
                        else:
                            existing_prop["identifier"] = existing_prop["identifier"] or is_id
                            if vt_name and not existing_prop.get("value_type_name"):
                                existing_prop["value_type_name"] = vt_name
                                existing_prop["value_type"] = vt_name
                                existing_prop["permissible_values"] = pvals
                            if not existing_prop.get("description") and s_desc:
                                existing_prop["description"] = s_desc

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
                    "object_type_count": len(pkg_ot_names),
                    "interface_count": len(pkg_iface_list),
                    "value_type_count": len(pkg_vt_names),
                    "schema_rule_count": len(pkg_rules),
                    "object_types": pkg_ot_names,
                    "interfaces": pkg_iface_list,
                    "value_types": pkg_vt_names,
                }
            )

        packages_out.reverse()

        # 3. Resolve Interface extension hierarchy & ObjectType implementation/parent graph
        def _resolve_interface_extends(iname: str) -> list[str]:
            ordered: list[str] = []
            visited: set[str] = {iname}
            q: deque[str] = deque(interfaces[iname].extends if iname in interfaces else [])
            while q:
                curr = q.popleft()
                if not curr or curr in visited or curr in _HELPER_CLASS_NAMES:
                    continue
                visited.add(curr)
                ordered.append(curr)
                if curr in interfaces:
                    for nxt in interfaces[curr].extends:
                        if nxt not in visited:
                            q.append(nxt)
            return ordered

        for iname, iface in interfaces.items():
            iface.all_extends = _resolve_interface_extends(iname)
            for parent_i in iface.extends:
                if parent_i in interfaces and iname not in interfaces[parent_i].child_interfaces:
                    interfaces[parent_i].child_interfaces.append(iname)

        for iface in interfaces.values():
            iface.child_interfaces.sort()

        type_ancestors_map: dict[str, set[str]] = {}
        for iname, iface in interfaces.items():
            if iface.all_extends:
                type_ancestors_map[iname] = set(iface.all_extends)
                type_ancestors_map[normalize_entity_name(iname)] = set(iface.all_extends)

        # Clean up any ObjectType whose parent_type is actually an Interface
        for ot in object_types.values():
            if ot.parent_type and ot.parent_type in interfaces:
                ot.implements = _merge_unique([ot.parent_type], ot.implements)
                ot.parent_type = None

        # Resolve parent_chain and effective_interfaces for every ObjectType
        for ot_name, ot in object_types.items():
            p_chain: list[str] = []
            seen_p: set[str] = {ot_name}
            curr_p = ot.parent_type
            while curr_p and curr_p not in seen_p and curr_p not in _HELPER_CLASS_NAMES:
                seen_p.add(curr_p)
                p_chain.append(curr_p)
                parent_ot = object_types.get(curr_p)
                curr_p = parent_ot.parent_type if parent_ot is not None else None
            ot.parent_chain = p_chain

            if (
                ot.parent_type
                and ot.parent_type in object_types
                and ot_name not in object_types[ot.parent_type].child_object_types
            ):
                object_types[ot.parent_type].child_object_types.append(ot_name)
            for anc_p in p_chain:
                if (
                    anc_p in object_types
                    and ot_name not in object_types[anc_p].descendant_object_types
                ):
                    object_types[anc_p].descendant_object_types.append(ot_name)

        # Direct & effective Interfaces implemented by each ObjectType
        for ot_name, ot in object_types.items():
            eff_ifaces: list[str] = []
            # Walk own implements, then parent_chain implements, expanding Interface.all_extends
            seed_ifaces = list(ot.implements)
            for anc_p in ot.parent_chain:
                if anc_p in object_types:
                    seed_ifaces = _merge_unique(seed_ifaces, object_types[anc_p].implements)
            for iname in seed_ifaces:
                if iname not in eff_ifaces:
                    eff_ifaces.append(iname)
                if iname in interfaces:
                    for ext_i in interfaces[iname].all_extends:
                        if ext_i not in eff_ifaces:
                            eff_ifaces.append(ext_i)
            ot.effective_interfaces = eff_ifaces

            # Register ObjectType on every implemented Interface
            for direct_i in ot.implements:
                if direct_i in interfaces and (
                    ot_name not in interfaces[direct_i].direct_implementing_object_types
                ):
                    interfaces[direct_i].direct_implementing_object_types.append(ot_name)
            for eff_i in eff_ifaces:
                if eff_i in interfaces and (
                    ot_name not in interfaces[eff_i].implementing_object_types
                ):
                    interfaces[eff_i].implementing_object_types.append(ot_name)

            contracts = set(ot.parent_chain) | set(ot.effective_interfaces)
            if contracts:
                type_ancestors_map[ot_name] = contracts
                type_ancestors_map[normalize_entity_name(ot_name)] = contracts

        for iface in interfaces.values():
            iface.direct_implementing_object_types.sort()
            iface.implementing_object_types.sort()
        for ot in object_types.values():
            ot.child_object_types.sort()
            ot.descendant_object_types.sort()

        def _prune_inherited_endpoints(ep_list: list[str]) -> list[str]:
            ep_set = set(ep_list)
            pruned: list[str] = []
            for ep in ep_list:
                if ep in object_types:
                    ot_obj = object_types[ep]
                    ancs = set(ot_obj.parent_chain) | set(ot_obj.effective_interfaces)
                    if ancs & ep_set:
                        continue
                elif ep in interfaces and (set(interfaces[ep].all_extends) & ep_set):
                    continue
                if ep not in pruned:
                    pruned.append(ep)
            return pruned

        for lt_def in link_types_catalog.values():
            if not lt_def["declared_source_types"] and lt_def["source_object_types"]:
                lt_def["declared_source_types"] = _prune_inherited_endpoints(
                    lt_def["source_object_types"]
                )
            if not lt_def["declared_target_types"] and lt_def["target_object_types"]:
                lt_def["declared_target_types"] = _prune_inherited_endpoints(
                    lt_def["target_object_types"]
                )

        # 4. Compute own vs inherited vs effective properties & relations
        for iname, iface in interfaces.items():
            iface.own_properties = sorted(
                iface.own_slots.values(), key=lambda p: str(p["name"]).lower()
            )
            eff_map: dict[str, dict[str, Any]] = {}
            eff_rels: list[str] = []
            eff_ids: list[str] = []
            eff_req_rels: list[dict[str, Any]] = []

            for ext_name in reversed(iface.all_extends):
                ext_iface = interfaces.get(ext_name)
                if ext_iface is None:
                    continue
                eff_ids = _merge_unique(eff_ids, ext_iface.identifier_slots)
                for p in ext_iface.own_slots.values():
                    copied = dict(p)
                    copied["inherited_from"] = ext_name
                    eff_map[p["name"]] = copied
                for u_name, u_def in ext_iface.slot_usage_overrides.items():
                    if u_name in eff_map:
                        eff_map[u_name] = self._apply_slot_usage_override(
                            eff_map[u_name], u_def, value_types_catalog
                        )
                eff_rels = _merge_unique(eff_rels, ext_iface.own_relations)
                eff_req_rels.extend(ext_iface.required_relation_slots)

            eff_ids = _merge_unique(eff_ids, iface.identifier_slots)
            for p in iface.own_properties:
                eff_map[p["name"]] = dict(p)
            for u_name, u_def in iface.slot_usage_overrides.items():
                if u_name in eff_map:
                    eff_map[u_name] = self._apply_slot_usage_override(
                        eff_map[u_name], u_def, value_types_catalog
                    )
            eff_rels = _merge_unique(eff_rels, iface.own_relations)
            eff_req_rels.extend(iface.required_relation_slots)

            iface_contracts = {iname, *iface.all_extends}
            for lt_api, lt_def in link_types_catalog.items():
                if any(st in iface_contracts for st in lt_def["source_object_types"]):
                    eff_rels = _merge_unique(eff_rels, [lt_api])

            iface.identifier_slots = eff_ids
            iface.effective_properties = sorted(
                eff_map.values(), key=lambda p: str(p["name"]).lower()
            )
            iface.inherited_properties = [
                p for p in iface.effective_properties if p.get("inherited_from") is not None
            ]
            iface.effective_relations = sorted(eff_rels)
            iface.required_relation_slots = _dedup_required_relations(eff_req_rels)

        for ot_name, ot in object_types.items():
            # Filter out properties that belong purely to parent/interface unless overridden
            ot.own_properties = sorted(
                ot.own_slots.values(), key=lambda p: str(p["name"]).lower()
            )
            eff_map = {}
            eff_rels = []
            eff_ids = []
            eff_req_rels = []

            # Walk implemented Interfaces first (farthest -> closest), then parent ObjectTypes
            for iname in reversed(ot.effective_interfaces):
                iface = interfaces.get(iname)
                if iface is None:
                    continue
                eff_ids = _merge_unique(eff_ids, iface.identifier_slots)
                for p in iface.own_properties:
                    copied = dict(p)
                    copied["inherited_from"] = iname
                    eff_map[p["name"]] = copied
                for u_name, u_def in iface.slot_usage_overrides.items():
                    if u_name in eff_map:
                        eff_map[u_name] = self._apply_slot_usage_override(
                            eff_map[u_name], u_def, value_types_catalog
                        )
                eff_rels = _merge_unique(eff_rels, iface.own_relations)
                eff_req_rels.extend(iface.required_relation_slots)

            for p_name in reversed(ot.parent_chain):
                parent_ot = object_types.get(p_name)
                if parent_ot is None:
                    continue
                eff_ids = _merge_unique(eff_ids, parent_ot.identifier_slots)
                for p in parent_ot.own_properties:
                    copied = dict(p)
                    copied["inherited_from"] = p_name
                    eff_map[p["name"]] = copied
                for u_name, u_def in parent_ot.slot_usage_overrides.items():
                    if u_name in eff_map:
                        eff_map[u_name] = self._apply_slot_usage_override(
                            eff_map[u_name], u_def, value_types_catalog
                        )
                eff_rels = _merge_unique(eff_rels, parent_ot.own_relations)
                eff_req_rels.extend(parent_ot.required_relation_slots)

            eff_ids = _merge_unique(eff_ids, ot.identifier_slots)
            # Mark materialized properties that came solely from an Interface/parent as inherited
            own_cleaned: list[dict[str, Any]] = []
            for p in ot.own_properties:
                prev_inh = eff_map.get(p["name"])
                if (
                    prev_inh is not None
                    and p["name"] not in ot.slot_usage_overrides
                    and p.get("value_type") == prev_inh.get("value_type")
                    and p.get("min_value") == prev_inh.get("min_value")
                    and p.get("max_value") == prev_inh.get("max_value")
                    and p.get("pattern") == prev_inh.get("pattern")
                    and p.get("required") == prev_inh.get("required")
                ):
                    continue
                eff_map[p["name"]] = dict(p)
                own_cleaned.append(dict(p))

            for u_name, u_def in ot.slot_usage_overrides.items():
                if u_name in eff_map:
                    eff_map[u_name] = self._apply_slot_usage_override(
                        eff_map[u_name], u_def, value_types_catalog
                    )

            eff_rels = _merge_unique(eff_rels, ot.own_relations)
            eff_req_rels.extend(ot.required_relation_slots)

            ot_contracts = {ot_name, *ot.parent_chain, *ot.effective_interfaces}
            for lt_api, lt_def in link_types_catalog.items():
                if any(st in ot_contracts for st in lt_def["source_object_types"]):
                    eff_rels = _merge_unique(eff_rels, [lt_api])

            ot.own_properties = own_cleaned
            ot.identifier_slots = eff_ids
            ot.effective_properties = sorted(
                eff_map.values(), key=lambda p: str(p["name"]).lower()
            )
            ot.inherited_properties = [
                p for p in ot.effective_properties if p.get("inherited_from") is not None
            ]
            ot.effective_relations = sorted(eff_rels)
            ot.required_relation_slots = _dedup_required_relations(eff_req_rels)

        # 5. Populate properties_catalog, ValueType usage back-references, & LinkType resolutions
        def _register_property(
            prop: dict[str, Any],
            *,
            owner_name: str,
            owner_kind: str,
            owner_domains: list[str],
            owner_docs: list[str],
        ) -> None:
            pname = str(prop["name"])
            vt_name = str(prop.get("value_type_name") or "").strip()
            if vt_name and vt_name in value_types_catalog:
                vt_rec = value_types_catalog[vt_name]
                vt_rec["used_by_properties"] = _merge_unique(
                    vt_rec["used_by_properties"], [pname]
                )
                if owner_kind == "object_type":
                    vt_rec["used_by_object_types"] = _merge_unique(
                        vt_rec["used_by_object_types"], [owner_name]
                    )
                else:
                    vt_rec["used_by_interfaces"] = _merge_unique(
                        vt_rec["used_by_interfaces"], [owner_name]
                    )
            if pname not in properties_catalog:
                properties_catalog[pname] = {
                    "name": pname,
                    "description": prop.get("description") or "",
                    "value_type": prop.get("value_type") or "string",
                    "value_type_name": vt_name or None,
                    "base_type": prop.get("base_type") or prop.get("value_type") or "string",
                    "required": bool(prop.get("required", False)),
                    "identifier": bool(prop.get("identifier", False)),
                    "multivalued": bool(prop.get("multivalued", False)),
                    "min_value": prop.get("min_value"),
                    "max_value": prop.get("max_value"),
                    "pattern": prop.get("pattern") or "",
                    "unit": prop.get("unit") or "",
                    "permissible_values": list(prop.get("permissible_values") or []),
                    "examples": list(prop.get("examples") or []),
                    "used_by_object_types": [owner_name] if owner_kind == "object_type" else [],
                    "used_by_interfaces": [owner_name] if owner_kind == "interface" else [],
                    "domains": list(owner_domains),
                    "source_doc_ids": list(owner_docs),
                }
            else:
                prev = properties_catalog[pname]
                if not prev["description"] and prop.get("description"):
                    prev["description"] = prop["description"]
                if vt_name and not prev["value_type_name"]:
                    prev["value_type_name"] = vt_name
                    prev["value_type"] = vt_name
                prev["permissible_values"] = _merge_unique(
                    prev["permissible_values"], list(prop.get("permissible_values") or [])
                )
                if owner_kind == "object_type":
                    prev["used_by_object_types"] = _merge_unique(
                        prev["used_by_object_types"], [owner_name]
                    )
                else:
                    prev["used_by_interfaces"] = _merge_unique(
                        prev["used_by_interfaces"], [owner_name]
                    )
                prev["domains"] = _merge_unique(prev["domains"], owner_domains)
                prev["source_doc_ids"] = _merge_unique(prev["source_doc_ids"], owner_docs)

        for iname, iface in interfaces.items():
            for prop in iface.own_properties:
                _register_property(
                    prop,
                    owner_name=iname,
                    owner_kind="interface",
                    owner_domains=iface.domains,
                    owner_docs=iface.source_doc_ids,
                )

        for ot_name, ot in object_types.items():
            if ot.is_default_seed:
                continue
            for prop in ot.effective_properties:
                _register_property(
                    prop,
                    owner_name=ot_name,
                    owner_kind="object_type",
                    owner_domains=ot.domains,
                    owner_docs=ot.source_doc_ids,
                )

        def _expand_concrete_endpoints(ep_list: list[str]) -> list[str]:
            out: list[str] = []
            for ep in ep_list:
                if ep in interfaces:
                    out = _merge_unique(out, interfaces[ep].implementing_object_types)
                elif ep in object_types:
                    out = _merge_unique(out, [ep, *object_types[ep].descendant_object_types])
            return sorted(out)

        for lt in link_types_catalog.values():
            lt["resolved_source_object_types"] = _expand_concrete_endpoints(
                lt["source_object_types"]
            )
            lt["resolved_target_object_types"] = _expand_concrete_endpoints(
                lt["target_object_types"]
            )

        # 6. Detect cross-package conflicts & dangling references
        for cls_key, entries in class_origin_isa.items():
            distinct_parents = {p for _, p in entries if p}
            if len(distinct_parents) > 1:
                conflicts.append(
                    {
                        "kind": "conflicting_parent_type",
                        "target": cls_key,
                        "details": [
                            {"package": pkg_n, "parent_type": parent}
                            for pkg_n, parent in entries
                        ],
                        "message": (
                            f"Type '{cls_key}' declares conflicting parent/interface contracts "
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
                        "kind": "property_range_conflict",
                        "target": f"{cls_key}.{s_name}",
                        "details": [{"package": pkg_n, "range": r} for pkg_n, r, _, _ in entries],
                        "message": (
                            f"Property '{cls_key}.{s_name}' declares conflicting value types "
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
                            f"Property '{cls_key}.{s_name}' has incompatible bounds across "
                            f"packages: max(min_value)={max(mins):g} > "
                            f"min(max_value)={min(maxs):g}."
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
                            f"Property '{cls_key}.{s_name}' specifies divergent numeric bounds "
                            "across imported LinkML packages."
                        ),
                    }
                )

        for vt_name, entries in vt_origin_vals.items():
            if len(entries) <= 1:
                continue
            first_set = entries[0][1]
            if any(val_set != first_set for _, val_set in entries[1:]):
                conflicts.append(
                    {
                        "kind": "value_type_divergence",
                        "target": vt_name,
                        "details": [
                            {"package": pkg_n, "permissible_values": sorted(vs)}
                            for pkg_n, vs in entries
                        ],
                        "message": (
                            f"ValueType '{vt_name}' defines divergent permissible_values "
                            "across imported LinkML packages."
                        ),
                    }
                )

        all_known_types = set(object_types.keys()) | set(interfaces.keys()) | _HELPER_CLASS_NAMES
        for ot_name, ot in object_types.items():
            if ot.parent_type and ot.parent_type not in all_known_types:
                dangling_refs.append(
                    {
                        "kind": "undefined_parent_type",
                        "source": ot_name,
                        "target": ot.parent_type,
                        "message": (
                            f"ObjectType '{ot_name}' references undefined parent_type "
                            f"'{ot.parent_type}'."
                        ),
                    }
                )
            for impl in ot.implements:
                if impl not in all_known_types:
                    dangling_refs.append(
                        {
                            "kind": "undefined_interface",
                            "source": ot_name,
                            "target": impl,
                            "message": (
                                f"ObjectType '{ot_name}' implements undefined Interface '{impl}'."
                            ),
                        }
                    )

        for iname, iface in interfaces.items():
            for ext in iface.extends:
                if ext not in all_known_types:
                    dangling_refs.append(
                        {
                            "kind": "undefined_interface",
                            "source": iname,
                            "target": ext,
                            "message": (
                                f"Interface '{iname}' extends undefined Interface '{ext}'."
                            ),
                        }
                    )

        builtin_vtypes = {"enum", "string", "integer", "float", "boolean", "date", "datetime"}
        for pname, p_def in properties_catalog.items():
            vt_ref = str(p_def.get("value_type") or "")
            if (
                vt_ref
                and vt_ref.lower() not in _LINKML_BUILTIN_TYPES
                and vt_ref.lower() not in builtin_vtypes
                and vt_ref not in all_known_types
                and vt_ref not in value_types_catalog
            ):
                dangling_refs.append(
                    {
                        "kind": "undefined_property_range",
                        "source": pname,
                        "target": vt_ref,
                        "message": (
                            f"Property '{pname}' references undefined ValueType/type '{vt_ref}'."
                        ),
                    }
                )

        has_non_seed = bool(
            interfaces
            or value_types_catalog
            or any(not ot.is_default_seed for ot in object_types.values())
        )

        return _SchemaIndex(
            revision=rev,
            object_types=object_types,
            interfaces=interfaces,
            link_types=link_types_catalog,
            value_types=value_types_catalog,
            properties=properties_catalog,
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
            instance_links=instance_links,
            conflicts=conflicts,
            dangling_references=dangling_refs,
            type_ancestors_map=type_ancestors_map,
            has_non_seed_types=has_non_seed,
        )

    @staticmethod
    def _apply_slot_usage_override(
        prop: dict[str, Any],
        u_def: dict[str, Any],
        value_types_catalog: dict[str, dict[str, Any]],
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
            if rng in value_types_catalog:
                updated["value_type_name"] = rng
                updated["value_type"] = rng
                updated["base_type"] = value_types_catalog[rng]["base_type"]
                updated["permissible_values"] = [
                    v["value"] for v in value_types_catalog[rng]["permissible_values"]
                ]
            else:
                updated["value_type"] = _RANGE_TO_VALUE_TYPE.get(rng.lower(), rng)
                updated["base_type"] = updated["value_type"]
        return updated

    # -- Type Resolution Helpers --

    @staticmethod
    def _resolve_object_type_name(idx: _SchemaIndex, raw_name: str) -> str | None:
        cleaned = (raw_name or "").strip()
        if not cleaned:
            return None
        if cleaned in idx.object_types:
            return cleaned
        low = cleaned.lower()
        norm = normalize_entity_name(cleaned)
        for name, ot in idx.object_types.items():
            if name.lower() == low or ot.api_name.lower() == low:
                return name
        for name, ot in idx.object_types.items():
            if (
                normalize_entity_name(name) == norm
                or normalize_entity_name(ot.display_name) == norm
            ):
                return name
        return None

    @staticmethod
    def _resolve_interface_name(idx: _SchemaIndex, raw_name: str) -> str | None:
        cleaned = (raw_name or "").strip()
        if not cleaned:
            return None
        if cleaned in idx.interfaces:
            return cleaned
        low = cleaned.lower()
        norm = normalize_entity_name(cleaned)
        for name, iface in idx.interfaces.items():
            if name.lower() == low or iface.api_name.lower() == low:
                return name
        for name, iface in idx.interfaces.items():
            if (
                normalize_entity_name(name) == norm
                or normalize_entity_name(iface.display_name) == norm
            ):
                return name
        return None

    @staticmethod
    def _resolve_value_type_name(idx: _SchemaIndex, raw_name: str) -> str | None:
        cleaned = (raw_name or "").strip()
        if not cleaned:
            return None
        if cleaned in idx.value_types:
            return cleaned
        low = cleaned.lower()
        for name, vt in idx.value_types.items():
            if name.lower() == low or str(vt.get("api_name", "")).lower() == low:
                return name
        return None

    @staticmethod
    def _resolve_link_type_name(idx: _SchemaIndex, raw_name: str) -> str | None:
        cleaned = (raw_name or "").strip()
        if not cleaned:
            return None
        up = _normalize_relation_type(cleaned)
        if up in idx.link_types:
            return up
        low = cleaned.lower()
        for api, lt in idx.link_types.items():
            if api.lower() == low or str(lt.get("property_name", "")).lower() == low:
                return api
        return None

    def _resolve_any_type(self, idx: _SchemaIndex, raw_name: str) -> tuple[str, str] | None:
        ot = self._resolve_object_type_name(idx, raw_name)
        if ot is not None:
            return "object_type", ot
        iface = self._resolve_interface_name(idx, raw_name)
        if iface is not None:
            return "interface", iface
        return None

    def _type_contracts(self, idx: _SchemaIndex, raw_name: str) -> set[str]:
        found = self._resolve_any_type(idx, raw_name)
        if found is None:
            return {raw_name} if raw_name else set()
        kind, name = found
        if kind == "object_type":
            ot = idx.object_types[name]
            return {name, *ot.parent_chain, *ot.effective_interfaces}
        iface = idx.interfaces[name]
        return {name, *iface.all_extends}

    def _active_object_types(
        self,
        idx: _SchemaIndex,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        include_seed_defaults: bool = False,
    ) -> dict[str, _SchemaObjectType]:
        dom_low = (domain or "").strip().lower()
        doc_clean = (document_id or "").strip()
        out: dict[str, _SchemaObjectType] = {}
        for name, ot in idx.object_types.items():
            if (
                not include_seed_defaults
                and ot.is_default_seed
                and (idx.has_non_seed_types or dom_low or doc_clean)
            ):
                continue
            if dom_low and dom_low not in [d.lower() for d in ot.domains]:
                continue
            if doc_clean and doc_clean not in ot.source_doc_ids:
                continue
            out[name] = ot
        return out

    def _active_interfaces(
        self,
        idx: _SchemaIndex,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> dict[str, _SchemaInterface]:
        dom_low = (domain or "").strip().lower()
        doc_clean = (document_id or "").strip()
        out: dict[str, _SchemaInterface] = {}
        for name, iface in idx.interfaces.items():
            if dom_low and dom_low not in [d.lower() for d in iface.domains]:
                continue
            if doc_clean and doc_clean not in iface.source_doc_ids:
                continue
            out[name] = iface
        return out

    # -- Validation Context Provider (consumed by `kinetic.py` single source of truth) --

    def get_validation_context(
        self,
        type_name: str,
        *,
        domain: str | None = None,
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        """Return resolved ObjectType/Interface contracts, properties, ValueTypes & LinkTypes."""
        idx = self._get_index()
        suggested = sorted(self._active_object_types(idx, domain=domain).keys())[:20]
        resolved = self._resolve_any_type(idx, type_name)
        if resolved is None:
            return {
                "found": False,
                "kind": "unknown",
                "name": type_name,
                "is_default_seed": False,
                "strict_schema": False,
                "implements": [],
                "effective_interfaces": [],
                "parent_type": None,
                "parent_chain": [],
                "implementing_object_types": [],
                "type_contracts": set(),
                "property_specs": [],
                "value_types": idx.value_types,
                "link_types": idx.link_types,
                "required_relation_slots": [],
                "relation_slot_names": set(),
                "schema_rules": idx.schema_rules,
                "suggested_types": suggested,
                "resolve_type_contracts": lambda t: self._type_contracts(idx, t),
                "has_non_seed_schema": idx.has_non_seed_types,
            }

        kind, name = resolved
        if kind == "object_type":
            ot = idx.object_types[name]
            contracts = (
                {name, *ot.parent_chain, *ot.effective_interfaces}
                if include_inherited
                else {name}
            )
            prop_specs = ot.effective_properties if include_inherited else ot.own_properties
            req_rels = (
                ot.required_relation_slots
                if include_inherited
                else [
                    rr
                    for rr in ot.required_relation_slots
                    if rr["relation_type"] in ot.own_relations
                ]
            )
            rel_slot_names = {
                str(lt.get("property_name") or "")
                for lt in idx.link_types.values()
                if lt.get("property_name") and (set(lt["source_object_types"]) & contracts)
            }
            return {
                "found": True,
                "kind": "object_type",
                "name": name,
                "is_default_seed": ot.is_default_seed,
                "strict_schema": ot.from_linkml_package or bool(ot.implements),
                "implements": list(ot.implements),
                "effective_interfaces": list(ot.effective_interfaces) if include_inherited else [],
                "parent_type": ot.parent_type,
                "parent_chain": list(ot.parent_chain) if include_inherited else [],
                "implementing_object_types": [],
                "type_contracts": contracts,
                "property_specs": list(prop_specs),
                "value_types": idx.value_types,
                "link_types": idx.link_types,
                "required_relation_slots": list(req_rels),
                "relation_slot_names": rel_slot_names,
                "schema_rules": idx.schema_rules,
                "suggested_types": suggested,
                "resolve_type_contracts": lambda t: self._type_contracts(idx, t),
                "has_non_seed_schema": idx.has_non_seed_types,
            }

        iface = idx.interfaces[name]
        contracts = {name, *iface.all_extends} if include_inherited else {name}
        prop_specs = iface.effective_properties if include_inherited else iface.own_properties
        req_rels = (
            iface.required_relation_slots
            if include_inherited
            else [
                rr
                for rr in iface.required_relation_slots
                if rr["relation_type"] in iface.own_relations
            ]
        )
        rel_slot_names = {
            str(lt.get("property_name") or "")
            for lt in idx.link_types.values()
            if lt.get("property_name") and (set(lt["source_object_types"]) & contracts)
        }
        return {
            "found": True,
            "kind": "interface",
            "name": name,
            "is_default_seed": False,
            "strict_schema": True,
            "implements": list(iface.extends),
            "effective_interfaces": list(iface.all_extends) if include_inherited else [],
            "parent_type": None,
            "parent_chain": [],
            "implementing_object_types": list(iface.implementing_object_types),
            "type_contracts": contracts,
            "property_specs": list(prop_specs),
            "value_types": idx.value_types,
            "link_types": idx.link_types,
            "required_relation_slots": list(req_rels),
            "relation_slot_names": rel_slot_names,
            "schema_rules": idx.schema_rules,
            "suggested_types": suggested,
            "resolve_type_contracts": lambda t: self._type_contracts(idx, t),
            "has_non_seed_schema": idx.has_non_seed_types,
        }

    # -- Serialization Helpers --

    def _serialize_object_type(
        self,
        idx: _SchemaIndex,
        ot: _SchemaObjectType,
        *,
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        contracts = {normalize_entity_name(ot.name)}
        if include_inherited:
            contracts |= {
                normalize_entity_name(c) for c in (*ot.parent_chain, *ot.effective_interfaces)
            }
        rule_count = sum(
            1
            for r in idx.rules
            if any(normalize_entity_name(s) in contracts for s in r.subject_entities)
        )
        constraint_count = sum(
            1 for c in idx.constraints if normalize_entity_name(c.target_entity) in contracts
        )
        props = ot.effective_properties if include_inherited else ot.own_properties
        return {
            "rid": f"ri.doc-tor.object-type.{ot.api_name or ot.name}",
            "name": ot.name,
            "api_name": ot.api_name,
            "display_name": ot.display_name,
            "description": ot.description,
            "primary_key": ot.primary_key,
            "title_property": ot.title_property,
            "implements": list(ot.implements),
            "effective_interfaces": list(ot.effective_interfaces),
            "parent_type": ot.parent_type,
            "parent_chain": list(ot.parent_chain),
            "child_object_types": list(ot.child_object_types),
            "identifier_slots": list(ot.identifier_slots),
            "own_properties": list(ot.own_properties),
            "inherited_properties": list(ot.inherited_properties),
            "effective_properties": list(ot.effective_properties),
            "properties": list(props),
            "allowed_relations": list(ot.own_relations),
            "effective_relations": list(ot.effective_relations),
            "domains": list(ot.domains),
            "source_doc_ids": list(ot.source_doc_ids),
            "package_names": list(ot.package_names),
            "object_count": ot.object_count,
            "rule_count": rule_count,
            "constraint_count": constraint_count,
        }

    def _serialize_interface(
        self,
        idx: _SchemaIndex,
        iface: _SchemaInterface,
        *,
        include_inherited: bool = True,
    ) -> dict[str, Any]:
        contracts = {normalize_entity_name(iface.name)}
        if include_inherited:
            contracts |= {normalize_entity_name(e) for e in iface.all_extends}
        rule_count = sum(
            1
            for r in idx.rules
            if any(normalize_entity_name(s) in contracts for s in r.subject_entities)
        )
        constraint_count = sum(
            1 for c in idx.constraints if normalize_entity_name(c.target_entity) in contracts
        )
        props = iface.effective_properties if include_inherited else iface.own_properties
        return {
            "rid": f"ri.doc-tor.interface.{iface.api_name or iface.name}",
            "name": iface.name,
            "api_name": iface.api_name,
            "display_name": iface.display_name,
            "description": iface.description,
            "extends": list(iface.extends),
            "all_extends": list(iface.all_extends),
            "child_interfaces": list(iface.child_interfaces),
            "direct_implementing_object_types": list(iface.direct_implementing_object_types),
            "implementing_object_types": list(iface.implementing_object_types),
            "identifier_slots": list(iface.identifier_slots),
            "own_properties": list(iface.own_properties),
            "inherited_properties": list(iface.inherited_properties),
            "effective_properties": list(iface.effective_properties),
            "properties": list(props),
            "allowed_relations": list(iface.own_relations),
            "effective_relations": list(iface.effective_relations),
            "domains": list(iface.domains),
            "source_doc_ids": list(iface.source_doc_ids),
            "package_names": list(iface.package_names),
            "rule_count": rule_count,
            "constraint_count": constraint_count,
        }

    # -----------------------------------------------------------------------
    # 1. Unified Palantir Ontology Schema Inspection (`query_schema` / `get_schema`)
    # -----------------------------------------------------------------------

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
        """Query unified Palantir Ontology schema (ObjectTypes, Interfaces, ValueTypes, etc.)."""
        idx = self._get_index()
        dom_low = (domain or "").strip().lower()
        doc_clean = (document_id or "").strip()
        effective_search = (search if search is not None else query) or ""
        q_folded = fold_cjk_variants(effective_search.strip()).lower()

        norm_kind = (kind or "all").strip().lower()
        kind_aliases = {
            "classes": "object_types",
            "enums": "value_types",
            "slots": "properties",
            "linkml_packages": "packages",
        }
        norm_kind = kind_aliases.get(norm_kind, norm_kind)

        # Resolve focus filters
        focus_ot_name = (
            self._resolve_object_type_name(idx, object_type)
            if object_type and object_type.strip()
            else None
        )
        focus_iface_name = (
            self._resolve_interface_name(idx, interface)
            if interface and interface.strip()
            else None
        )
        # Allow passing an Interface name in `object_type` gracefully if not found as ObjectType
        if (
            object_type
            and object_type.strip()
            and focus_ot_name is None
            and focus_iface_name is None
        ):
            maybe_iface = self._resolve_interface_name(idx, object_type)
            if maybe_iface is not None:
                focus_iface_name = maybe_iface

        focus_vt_name = (
            self._resolve_value_type_name(idx, value_type)
            if value_type and value_type.strip()
            else None
        )
        focus_lt_name = (
            self._resolve_link_type_name(idx, link_type)
            if link_type and link_type.strip()
            else None
        )

        # Compute focus contract closures
        focus_contracts: set[str] = set()
        if focus_ot_name and focus_ot_name in idx.object_types:
            ot_obj = idx.object_types[focus_ot_name]
            focus_contracts.add(focus_ot_name)
            if include_inherited:
                focus_contracts.update(ot_obj.parent_chain)
                focus_contracts.update(ot_obj.effective_interfaces)
        if focus_iface_name and focus_iface_name in idx.interfaces:
            iface_obj = idx.interfaces[focus_iface_name]
            focus_contracts.add(focus_iface_name)
            if include_inherited:
                focus_contracts.update(iface_obj.all_extends)
                focus_contracts.update(iface_obj.implementing_object_types)

        # Scoped ObjectTypes
        scoped_ots = self._active_object_types(
            idx,
            domain=domain,
            document_id=document_id,
            include_seed_defaults=bool(
                focus_ot_name and idx.object_types[focus_ot_name].is_default_seed
            ),
        )
        if object_type and object_type.strip() and not (
            focus_ot_name is None and focus_iface_name is not None
        ):
            if focus_ot_name and focus_ot_name in scoped_ots:
                scoped_ots = {focus_ot_name: scoped_ots[focus_ot_name]}
            elif (
                focus_ot_name
                and focus_ot_name in idx.object_types
                and not dom_low
                and not doc_clean
            ):
                scoped_ots = {focus_ot_name: idx.object_types[focus_ot_name]}
            else:
                scoped_ots = {}
        if interface and interface.strip():
            if focus_iface_name and focus_iface_name in idx.interfaces:
                impl_set = set(idx.interfaces[focus_iface_name].implementing_object_types)
                scoped_ots = {k: v for k, v in scoped_ots.items() if k in impl_set}
            else:
                scoped_ots = {}
        if value_type and value_type.strip():
            if focus_vt_name and focus_vt_name in idx.value_types:
                vt_ots = set(idx.value_types[focus_vt_name]["used_by_object_types"])
                scoped_ots = {k: v for k, v in scoped_ots.items() if k in vt_ots}
            else:
                scoped_ots = {}
        if link_type and link_type.strip():
            if focus_lt_name and focus_lt_name in idx.link_types:
                lt_obj = idx.link_types[focus_lt_name]
                ep_ots = (
                    set(lt_obj["source_object_types"])
                    | set(lt_obj["target_object_types"])
                    | set(lt_obj["resolved_source_object_types"])
                    | set(lt_obj["resolved_target_object_types"])
                )
                scoped_ots = {k: v for k, v in scoped_ots.items() if k in ep_ots}
            else:
                scoped_ots = {}

        # Scoped Interfaces
        scoped_ifaces = self._active_interfaces(idx, domain=domain, document_id=document_id)
        if interface and interface.strip():
            if focus_iface_name and focus_iface_name in scoped_ifaces:
                scoped_ifaces = {focus_iface_name: scoped_ifaces[focus_iface_name]}
            elif (
                focus_iface_name
                and focus_iface_name in idx.interfaces
                and not dom_low
                and not doc_clean
            ):
                scoped_ifaces = {focus_iface_name: idx.interfaces[focus_iface_name]}
            else:
                scoped_ifaces = {}
        elif focus_ot_name and focus_ot_name in idx.object_types:
            ot_ifaces = set(
                idx.object_types[focus_ot_name].effective_interfaces
                if include_inherited
                else idx.object_types[focus_ot_name].implements
            )
            scoped_ifaces = {k: v for k, v in scoped_ifaces.items() if k in ot_ifaces}
        elif object_type and object_type.strip():
            if focus_iface_name and focus_iface_name in scoped_ifaces:
                scoped_ifaces = {focus_iface_name: scoped_ifaces[focus_iface_name]}
            else:
                scoped_ifaces = {}
        if value_type and value_type.strip():
            if focus_vt_name and focus_vt_name in idx.value_types:
                vt_ifaces = set(idx.value_types[focus_vt_name]["used_by_interfaces"])
                scoped_ifaces = {k: v for k, v in scoped_ifaces.items() if k in vt_ifaces}
            else:
                scoped_ifaces = {}
        if link_type and link_type.strip():
            if focus_lt_name and focus_lt_name in idx.link_types:
                lt_obj = idx.link_types[focus_lt_name]
                ep_set = set(lt_obj["source_object_types"]) | set(lt_obj["target_object_types"])
                scoped_ifaces = {k: v for k, v in scoped_ifaces.items() if k in ep_set}
            else:
                scoped_ifaces = {}

        # 1a. ObjectTypes
        object_types_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "object_types"}:
            for ot in scoped_ots.values():
                rec = self._serialize_object_type(idx, ot, include_inherited=include_inherited)
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                rec["name"],
                                rec["display_name"],
                                rec["description"],
                                rec["parent_type"] or "",
                                " ".join(rec["implements"]),
                                " ".join(p["name"] for p in rec["properties"]),
                                " ".join(rec["effective_relations"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                object_types_out.append(rec)
            object_types_out.sort(key=lambda x: (-x["object_count"], x["name"]))

        # 1b. Interfaces
        interfaces_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "interfaces"}:
            for iface in scoped_ifaces.values():
                rec = self._serialize_interface(idx, iface, include_inherited=include_inherited)
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                rec["name"],
                                rec["display_name"],
                                rec["description"],
                                " ".join(rec["extends"]),
                                " ".join(rec["implementing_object_types"]),
                                " ".join(p["name"] for p in rec["properties"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                interfaces_out.append(rec)
            interfaces_out.sort(key=lambda x: (-len(x["implementing_object_types"]), x["name"]))

        # 1c. LinkTypes
        link_types_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "link_types"}:
            for lt in idx.link_types.values():
                if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                    continue
                if doc_clean and doc_clean not in lt["source_doc_ids"]:
                    continue
                if link_type and link_type.strip() and lt["api_name"] != focus_lt_name:
                    continue
                if (object_type and object_type.strip()) or (interface and interface.strip()):
                    if not focus_contracts:
                        continue
                    endpoints = (
                        set(lt["source_object_types"])
                        | set(lt["target_object_types"])
                        | set(lt["resolved_source_object_types"])
                        | set(lt["resolved_target_object_types"])
                    )
                    if not (endpoints & focus_contracts):
                        continue
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                lt["api_name"],
                                lt["display_name"],
                                lt["description"],
                                lt["property_name"],
                                " ".join(lt["source_object_types"]),
                                " ".join(lt["target_object_types"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                link_types_out.append(dict(lt))
            link_types_out.sort(key=lambda x: (-x["link_count"], x["api_name"]))

        # 1d. ValueTypes
        value_types_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "value_types"}:
            for vt in idx.value_types.values():
                if dom_low and dom_low not in [d.lower() for d in vt["domains"]]:
                    continue
                if doc_clean and doc_clean not in vt["source_doc_ids"]:
                    continue
                if value_type and value_type.strip() and vt["name"] != focus_vt_name:
                    continue
                if (object_type and object_type.strip()) or (interface and interface.strip()):
                    if not focus_contracts:
                        continue
                    vt_users = set(vt["used_by_object_types"]) | set(vt["used_by_interfaces"])
                    if not (vt_users & focus_contracts):
                        continue
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                vt["name"],
                                vt["display_name"],
                                vt["description"],
                                " ".join(v["value"] for v in vt["permissible_values"]),
                                " ".join(v["description"] for v in vt["permissible_values"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                value_types_out.append(dict(vt))
            value_types_out.sort(key=lambda x: x["name"])

        # 1e. Properties
        properties_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "properties"}:
            for prop in idx.properties.values():
                if dom_low and dom_low not in [d.lower() for d in prop["domains"]]:
                    continue
                if doc_clean and doc_clean not in prop["source_doc_ids"]:
                    continue
                if (
                    value_type
                    and value_type.strip()
                    and prop.get("value_type_name") != focus_vt_name
                ):
                    continue
                if (object_type and object_type.strip()) or (interface and interface.strip()):
                    if not focus_contracts:
                        continue
                    prop_users = set(prop["used_by_object_types"]) | set(prop["used_by_interfaces"])
                    if not (prop_users & focus_contracts):
                        continue
                if q_folded:
                    blob = fold_cjk_variants(
                        " ".join(
                            [
                                prop["name"],
                                prop["description"],
                                str(prop["value_type"]),
                                " ".join(prop["used_by_object_types"]),
                                " ".join(prop["used_by_interfaces"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                properties_out.append(dict(prop))
            properties_out.sort(key=lambda x: x["name"])

        # 1f. LinkML Packages (interchange provenance)
        packages_out: list[dict[str, Any]] = []
        if norm_kind in {"all", "packages"}:
            for pkg in idx.packages:
                if dom_low and dom_low not in [d.lower() for d in pkg["domains"]]:
                    continue
                if doc_clean and pkg["document_id"] != doc_clean:
                    continue
                if (object_type and object_type.strip()) or (interface and interface.strip()):
                    if not focus_contracts:
                        continue
                    pkg_types = set(pkg["object_types"]) | set(pkg["interfaces"])
                    if not (pkg_types & focus_contracts):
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
                                " ".join(pkg["object_types"]),
                                " ".join(pkg["interfaces"]),
                            ]
                        )
                    ).lower()
                    if q_folded not in blob:
                        continue
                packages_out.append(dict(pkg))

        # 1g. Optional Rules & Constraints
        focus_norms = {normalize_entity_name(c) for c in focus_contracts}
        rules_out: list[dict[str, Any]] | None = None
        if include_rules or norm_kind == "rules":
            rules_out = []
            for r in idx.rules:
                r_doms = idx.doc_to_domains.get(r.document_id, [])
                if dom_low and dom_low not in [d.lower() for d in r_doms]:
                    continue
                if doc_clean and r.document_id != doc_clean:
                    continue
                if focus_norms and not any(
                    normalize_entity_name(s) in focus_norms for s in r.subject_entities
                ):
                    continue
                if q_folded:
                    blob = fold_cjk_variants(
                        f"{r.name} {r.condition} {r.action} {' '.join(r.subject_entities)}"
                    ).lower()
                    if q_folded not in blob:
                        continue
                dumped_r = r.model_dump(mode="json")
                dumped_r["rid"] = f"ri.doc-tor.rule.{r.id}"
                dumped_r["domains"] = r_doms
                rules_out.append(dumped_r)

        constraints_out: list[dict[str, Any]] | None = None
        if include_constraints or norm_kind == "constraints":
            constraints_out = []
            for c in idx.constraints:
                c_doms = idx.doc_to_domains.get(c.document_id, [])
                if dom_low and dom_low not in [d.lower() for d in c_doms]:
                    continue
                if doc_clean and c.document_id != doc_clean:
                    continue
                if focus_norms and normalize_entity_name(c.target_entity) not in focus_norms:
                    continue
                if q_folded:
                    blob = fold_cjk_variants(
                        f"{c.name} {c.target_entity} {c.target_property} {c.expression}"
                    ).lower()
                    if q_folded not in blob:
                        continue
                dumped_c = c.model_dump(mode="json")
                dumped_c["rid"] = f"ri.doc-tor.constraint.{c.id}"
                dumped_c["domains"] = c_doms
                constraints_out.append(dumped_c)

        counts: dict[str, int] = {
            "object_types": len(object_types_out),
            "interfaces": len(interfaces_out),
            "link_types": len(link_types_out),
            "value_types": len(value_types_out),
            "properties": len(properties_out),
            "linkml_packages": len(packages_out),
        }
        if rules_out is not None:
            counts["rules"] = len(rules_out)
        if constraints_out is not None:
            counts["constraints"] = len(constraints_out)

        result: dict[str, Any] = {
            "ontology_revision": idx.revision,
            "kind": norm_kind,
            "filters": {
                "domain": domain,
                "document_id": document_id,
                "object_type": object_type,
                "interface": interface,
                "value_type": value_type,
                "link_type": link_type,
                "search": effective_search or None,
                "include_inherited": include_inherited,
                "include_rules": include_rules,
                "include_constraints": include_constraints,
            },
            "counts": counts,
            "object_types": object_types_out,
            "interfaces": interfaces_out,
            "link_types": link_types_out,
            "value_types": value_types_out,
            "properties": properties_out,
            "linkml_packages": packages_out,
        }
        if rules_out is not None:
            result["rules"] = rules_out
        if constraints_out is not None:
            result["constraints"] = constraints_out
        return result

    get_schema = query_schema

    def list_interfaces(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        search: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        res = self.query_schema(
            domain=domain,
            document_id=document_id,
            search=search if search is not None else query,
            kind="interfaces",
        )
        return {
            "ontology_revision": res["ontology_revision"],
            "total_count": len(res["interfaces"]),
            "data": res["interfaces"],
        }

    def list_value_types(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        search: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        res = self.query_schema(
            domain=domain,
            document_id=document_id,
            search=search if search is not None else query,
            kind="value_types",
        )
        return {
            "ontology_revision": res["ontology_revision"],
            "total_count": len(res["value_types"]),
            "data": res["value_types"],
        }

    list_enums = list_value_types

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
            "total_count": len(res["linkml_packages"]),
            "data": res["linkml_packages"],
        }

    # -----------------------------------------------------------------------
    # 2. Multi-Hop LinkType Path Reasoning (Polymorphic Interface Endpoints)
    # -----------------------------------------------------------------------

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
        """Find multi-hop business LinkType paths resolving polymorphic Interface endpoints.

        Separates Interface polymorphism from LinkType graph traversal: edges in the search
        graph are strictly business ``LinkType``s (never raw ``is_a`` / ``mixin`` hops).
        When ``polymorphic=True``, LinkTypes targeting or originating from an Interface
        (or parent ObjectType) resolve polymorphically to implementing/child ObjectTypes,
        recording the enabling Interface/contract binding on each hop.
        """
        idx = self._get_index()
        use_poly = polymorphic if include_inheritance is None else bool(include_inheritance)
        src_resolved = self._resolve_any_type(idx, source_type)
        tgt_resolved = self._resolve_any_type(idx, target_type)
        if src_resolved is None or tgt_resolved is None:
            missing = []
            if src_resolved is None:
                missing.append(f"source_type '{source_type}'")
            if tgt_resolved is None:
                missing.append(f"target_type '{target_type}'")
            return {
                "ontology_revision": idx.revision,
                "found": False,
                "source_type": src_resolved[1] if src_resolved else source_type,
                "target_type": tgt_resolved[1] if tgt_resolved else target_type,
                "polymorphic": use_poly,
                "include_interface_bindings": include_interface_bindings,
                "directed": directed,
                "max_depth": max_depth,
                "path_count": 0,
                "paths": [],
                "error": (
                    "Unknown ObjectType or Interface in Ontology schema: "
                    f"{', '.join(missing)}."
                ),
            }

        src_kind, src_name = src_resolved
        tgt_kind, tgt_name = tgt_resolved
        dom_low = (domain or "").strip().lower()

        scoped_nodes = set(
            self._active_object_types(idx, domain=domain, include_seed_defaults=True).keys()
        ) | set(self._active_interfaces(idx, domain=domain).keys())
        scoped_nodes.update({src_name, tgt_name})

        def _expand_endpoint_variants(raw_ep: str) -> list[str]:
            if raw_ep in idx.interfaces:
                return _merge_unique([raw_ep], idx.interfaces[raw_ep].implementing_object_types)
            if raw_ep in idx.object_types:
                return _merge_unique([raw_ep], idx.object_types[raw_ep].descendant_object_types)
            return [raw_ep]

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

        for lt in idx.link_types.values():
            if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                continue
            direct_srcs = lt["declared_source_types"] or lt["source_object_types"]
            direct_tgts = lt["declared_target_types"] or lt["target_object_types"]
            for raw_src in direct_srcs:
                if raw_src not in idx.object_types and raw_src not in idx.interfaces:
                    continue
                for raw_tgt in direct_tgts:
                    if raw_tgt not in idx.object_types and raw_tgt not in idx.interfaces:
                        continue

                    # Direct business LinkType edge
                    if raw_src in scoped_nodes and raw_tgt in scoped_nodes:
                        _add_edge(
                            raw_src,
                            {
                                "to": raw_tgt,
                                "edge_kind": "link_type",
                                "relation_type": lt["api_name"],
                                "direction": "outgoing",
                                "cardinality": lt["cardinality"],
                                "via_source_contract": None,
                                "via_target_contract": None,
                                "interface_bindings": {},
                                "property_name": lt["property_name"],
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
                                    "via_source_contract": None,
                                    "via_target_contract": None,
                                    "interface_bindings": {},
                                    "property_name": lt["property_name"],
                                    "required": lt["required"],
                                    "description": lt["description"],
                                    "priority": 0,
                                },
                            )

                    # Polymorphic LinkType resolution via Interface implementations & parent types
                    if use_poly:
                        src_variants = _expand_endpoint_variants(raw_src)
                        tgt_variants = _expand_endpoint_variants(raw_tgt)
                        for sv in src_variants:
                            if sv not in scoped_nodes:
                                continue
                            for tv in tgt_variants:
                                if tv not in scoped_nodes or (sv == raw_src and tv == raw_tgt):
                                    continue
                                via_src = raw_src if sv != raw_src else None
                                via_tgt = raw_tgt if tv != raw_tgt else None
                                bindings: dict[str, Any] = {}
                                if via_src:
                                    k_src = (
                                        "source_interface"
                                        if via_src in idx.interfaces
                                        else "source_parent_type"
                                    )
                                    bindings[k_src] = via_src
                                if via_tgt:
                                    k_tgt = (
                                        "target_interface"
                                        if via_tgt in idx.interfaces
                                        else "target_parent_type"
                                    )
                                    bindings[k_tgt] = via_tgt
                                _add_edge(
                                    sv,
                                    {
                                        "to": tv,
                                        "edge_kind": "polymorphic_link_type",
                                        "relation_type": lt["api_name"],
                                        "direction": "outgoing",
                                        "cardinality": lt["cardinality"],
                                        "via_source_contract": via_src,
                                        "via_target_contract": via_tgt,
                                        "interface_bindings": bindings,
                                        "property_name": lt["property_name"],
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
                                            "edge_kind": "polymorphic_link_type",
                                            "relation_type": lt["api_name"],
                                            "direction": "incoming",
                                            "cardinality": _invert_cardinality(lt["cardinality"]),
                                            "via_source_contract": via_src,
                                            "via_target_contract": via_tgt,
                                            "interface_bindings": bindings,
                                            "property_name": lt["property_name"],
                                            "required": lt["required"],
                                            "description": lt["description"],
                                            "priority": 1,
                                        },
                                    )

        for edges in adj.values():
            edges.sort(key=lambda e: (e["priority"], e["relation_type"], e["to"], e["direction"]))

        raw_paths: list[tuple[list[str], list[dict[str, Any]]]] = []
        if src_name == tgt_name:
            for edge in adj.get(src_name, []):
                if edge["to"] == tgt_name:
                    raw_paths.append(([src_name, tgt_name], [edge]))
            if not raw_paths:
                raw_paths.append(([src_name], []))
        else:
            queue: deque[tuple[str, list[str], list[dict[str, Any]]]] = deque(
                [(src_name, [src_name], [])]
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
                    if nxt == tgt_name:
                        raw_paths.append((next_nodes, next_steps))
                    elif len(next_steps) < max_depth:
                        queue.append((nxt, next_nodes, next_steps))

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
            uses_polymorphism = False
            via_interfaces: list[str] = []
            for st in steps:
                cards.append(st["cardinality"])
                if st["edge_kind"] == "polymorphic_link_type":
                    uses_polymorphism = True
                bindings = dict(st.get("interface_bindings") or {})
                for bk in ("source_interface", "target_interface"):
                    if bk in bindings and bindings[bk] not in via_interfaces:
                        via_interfaces.append(bindings[bk])
                prop_note = f", property='{st['property_name']}'" if st.get("property_name") else ""
                via_notes: list[str] = []
                if include_interface_bindings:
                    if st.get("via_source_contract"):
                        via_notes.append(f"via {st['via_source_contract']}")
                    if st.get("via_target_contract"):
                        via_notes.append(f"-> {st['via_target_contract']}")
                via_str = f", {' '.join(via_notes)}" if via_notes else ""
                if st["direction"] == "outgoing":
                    explain_parts.append(
                        f"-[{st['relation_type']} ({st['cardinality']}{prop_note}{via_str})]-> "
                        f"{st['to_type']}"
                    )
                else:
                    explain_parts.append(
                        f"<-[{st['relation_type']} ({st['cardinality']}{prop_note}{via_str})]- "
                        f"{st['to_type']}"
                    )
                step_entry: dict[str, Any] = {
                    "from_type": st["from_type"],
                    "to_type": st["to_type"],
                    "edge_kind": st["edge_kind"],
                    "relation_type": st["relation_type"],
                    "direction": st["direction"],
                    "cardinality": st["cardinality"],
                    "property_name": st["property_name"],
                    "required": st["required"],
                    "description": st["description"],
                }
                if include_interface_bindings:
                    step_entry["via_source_contract"] = st.get("via_source_contract")
                    step_entry["via_target_contract"] = st.get("via_target_contract")
                    step_entry["interface_bindings"] = bindings
                clean_steps.append(step_entry)
            if include_interface_bindings:
                for mid in nodes[1:-1]:
                    if mid in idx.interfaces and mid not in via_interfaces:
                        via_interfaces.append(mid)
            formatted_paths.append(
                {
                    "hop_count": len(clean_steps),
                    "nodes": nodes,
                    "steps": clean_steps,
                    "effective_cardinality": _compose_cardinality(cards),
                    "uses_polymorphism": uses_polymorphism,
                    "via_interfaces": via_interfaces if include_interface_bindings else [],
                    "join_explanation": " ".join(explain_parts),
                }
            )

        return {
            "ontology_revision": idx.revision,
            "found": bool(formatted_paths),
            "source_type": src_name,
            "source_kind": src_kind,
            "target_type": tgt_name,
            "target_kind": tgt_kind,
            "polymorphic": use_poly,
            "include_interface_bindings": include_interface_bindings,
            "directed": directed,
            "max_depth": max_depth,
            "path_count": len(formatted_paths),
            "paths": formatted_paths,
        }

    reason_schema_paths = reason_paths

    # -----------------------------------------------------------------------
    # 3. ObjectType & Interface Contract Hierarchy Analysis
    # -----------------------------------------------------------------------

    def analyze_type_hierarchy(
        self,
        *,
        object_type: str | None = None,
        interface: str | None = None,
        domain: str | None = None,
    ) -> dict[str, Any]:
        """Return ObjectType hierarchy, Interface contracts, bindings, and effective schemas."""
        idx = self._get_index()
        focus_kind: str | None = None
        focus_name: str | None = None
        focus_query = (object_type or interface or "").strip()
        if focus_query:
            resolved = (
                ("interface", self._resolve_interface_name(idx, interface))
                if interface and interface.strip()
                else self._resolve_any_type(idx, focus_query)
            )
            if resolved is None or resolved[1] is None:
                return {
                    "ontology_revision": idx.revision,
                    "found": False,
                    "object_type": object_type,
                    "interface": interface,
                    "error": f"Type '{focus_query}' not found in Ontology schema.",
                    "roots": [],
                    "interface_roots": [],
                    "interface_bindings": {},
                    "tree": [],
                    "interface_tree": [],
                    "object_types": [],
                    "interfaces": [],
                }
            focus_kind, focus_name = resolved

        scoped_ots = self._active_object_types(
            idx,
            domain=domain,
            include_seed_defaults=bool(
                focus_kind == "object_type"
                and focus_name
                and idx.object_types[focus_name].is_default_seed
            ),
        )
        scoped_ifaces = self._active_interfaces(idx, domain=domain)

        if focus_kind == "object_type" and focus_name and focus_name not in scoped_ots:
            scoped_ots[focus_name] = idx.object_types[focus_name]
            for anc in idx.object_types[focus_name].parent_chain:
                if anc in idx.object_types:
                    scoped_ots[anc] = idx.object_types[anc]
            for iname in idx.object_types[focus_name].effective_interfaces:
                if iname in idx.interfaces:
                    scoped_ifaces[iname] = idx.interfaces[iname]
        elif focus_kind == "interface" and focus_name and focus_name not in scoped_ifaces:
            scoped_ifaces[focus_name] = idx.interfaces[focus_name]
            for ext in idx.interfaces[focus_name].all_extends:
                if ext in idx.interfaces:
                    scoped_ifaces[ext] = idx.interfaces[ext]

        def _collect_effective_logic(
            name: str, contracts_ordered: list[str]
        ) -> tuple[
            list[dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
        ]:
            own_ltypes: list[dict[str, Any]] = []
            inherited_ltypes: list[dict[str, Any]] = []
            for lt in idx.link_types.values():
                lt_srcs = lt["declared_source_types"] or lt["source_object_types"]
                lt_tgts = lt["declared_target_types"] or lt["target_object_types"]
                direct_out = name in lt_srcs
                direct_in = name in lt_tgts
                inh_out = [c for c in contracts_ordered if c in lt_srcs]
                inh_in = [c for c in contracts_ordered if c in lt_tgts]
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
                            "property_name": lt["property_name"],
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
                            "property_name": lt["property_name"],
                        }
                    )

            self_norm = normalize_entity_name(name)
            contract_norms = {normalize_entity_name(c): c for c in contracts_ordered}
            eff_rules: list[dict[str, Any]] = []
            for r in idx.rules:
                matched_c: str | None = None
                is_direct = False
                for subj in r.subject_entities:
                    sn = normalize_entity_name(subj)
                    if sn == self_norm:
                        is_direct = True
                        break
                    if sn in contract_norms:
                        matched_c = contract_norms[sn]
                if is_direct or matched_c:
                    eff_rules.append(
                        {
                            "id": r.id,
                            "name": r.name,
                            "rule_type": r.rule_type,
                            "modality": r.modality,
                            "status": r.status,
                            "condition": r.condition,
                            "action": r.action,
                            "inherited_from": None if is_direct else matched_c,
                        }
                    )

            eff_constraints: list[dict[str, Any]] = []
            for c in idx.constraints:
                cn = normalize_entity_name(c.target_entity)
                if cn == self_norm or cn in contract_norms:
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
                            "inherited_from": None if cn == self_norm else contract_norms[cn],
                        }
                    )
            return own_ltypes, inherited_ltypes, eff_rules, eff_constraints

        def _ot_detail(ot: _SchemaObjectType) -> dict[str, Any]:
            contracts = [*ot.parent_chain, *ot.effective_interfaces]
            own_lt, inh_lt, eff_r, eff_c = _collect_effective_logic(ot.name, contracts)
            ref_vts = sorted(
                {
                    str(p["value_type_name"])
                    for p in ot.effective_properties
                    if p.get("value_type_name")
                }
            )
            return {
                "kind": "object_type",
                "name": ot.name,
                "display_name": ot.display_name,
                "description": ot.description,
                "implements": list(ot.implements),
                "effective_interfaces": list(ot.effective_interfaces),
                "parent_type": ot.parent_type,
                "parent_chain": list(ot.parent_chain),
                "child_object_types": list(ot.child_object_types),
                "descendant_object_types": list(ot.descendant_object_types),
                "identifier_slots": list(ot.identifier_slots),
                "own_properties": list(ot.own_properties),
                "inherited_properties": list(ot.inherited_properties),
                "effective_properties": list(ot.effective_properties),
                "own_property_count": len(ot.own_properties),
                "effective_property_count": len(ot.effective_properties),
                "own_link_types": own_lt,
                "inherited_link_types": inh_lt,
                "effective_link_types": [*own_lt, *inh_lt],
                "effective_rules": eff_r,
                "effective_constraints": eff_c,
                "referenced_value_types": ref_vts,
                "domains": list(ot.domains),
                "source_doc_ids": list(ot.source_doc_ids),
                "object_count": ot.object_count,
            }

        def _iface_detail(iface: _SchemaInterface) -> dict[str, Any]:
            own_lt, inh_lt, eff_r, eff_c = _collect_effective_logic(iface.name, iface.all_extends)
            ref_vts = sorted(
                {
                    str(p["value_type_name"])
                    for p in iface.effective_properties
                    if p.get("value_type_name")
                }
            )
            return {
                "kind": "interface",
                "name": iface.name,
                "display_name": iface.display_name,
                "description": iface.description,
                "extends": list(iface.extends),
                "all_extends": list(iface.all_extends),
                "child_interfaces": list(iface.child_interfaces),
                "direct_implementing_object_types": list(iface.direct_implementing_object_types),
                "implementing_object_types": list(iface.implementing_object_types),
                "identifier_slots": list(iface.identifier_slots),
                "own_properties": list(iface.own_properties),
                "inherited_properties": list(iface.inherited_properties),
                "effective_properties": list(iface.effective_properties),
                "own_property_count": len(iface.own_properties),
                "effective_property_count": len(iface.effective_properties),
                "own_link_types": own_lt,
                "inherited_link_types": inh_lt,
                "effective_link_types": [*own_lt, *inh_lt],
                "effective_rules": eff_r,
                "effective_constraints": eff_c,
                "referenced_value_types": ref_vts,
                "domains": list(iface.domains),
                "source_doc_ids": list(iface.source_doc_ids),
            }

        roots = sorted(
            name
            for name, ot in scoped_ots.items()
            if not ot.parent_type or ot.parent_type not in scoped_ots
        )
        interface_roots = sorted(
            name
            for name, iface in scoped_ifaces.items()
            if not any(ext in scoped_ifaces for ext in iface.extends)
        )
        interface_bindings = {
            name: list(iface.implementing_object_types)
            for name, iface in sorted(scoped_ifaces.items())
        }

        def _build_ot_tree(name: str, seen: set[str]) -> dict[str, Any]:
            ot = scoped_ots[name]
            children = [
                _build_ot_tree(ch, seen | {ch})
                for ch in ot.child_object_types
                if ch in scoped_ots and ch not in seen
            ]
            return {
                "name": ot.name,
                "display_name": ot.display_name,
                "parent_type": ot.parent_type,
                "implements": list(ot.implements),
                "object_count": ot.object_count,
                "own_property_count": len(ot.own_properties),
                "effective_property_count": len(ot.effective_properties),
                "children": children,
            }

        def _build_iface_tree(name: str, seen: set[str]) -> dict[str, Any]:
            iface = scoped_ifaces[name]
            children = [
                _build_iface_tree(ch, seen | {ch})
                for ch in iface.child_interfaces
                if ch in scoped_ifaces and ch not in seen
            ]
            return {
                "name": iface.name,
                "display_name": iface.display_name,
                "extends": list(iface.extends),
                "implementing_object_types": list(iface.implementing_object_types),
                "own_property_count": len(iface.own_properties),
                "effective_property_count": len(iface.effective_properties),
                "children": children,
            }

        tree = [_build_ot_tree(r, {r}) for r in roots]
        interface_tree = [_build_iface_tree(r, {r}) for r in interface_roots]

        if focus_kind == "object_type" and focus_name:
            detail = _ot_detail(idx.object_types[focus_name])
            return {
                "ontology_revision": idx.revision,
                "found": True,
                "object_type": focus_name,
                "interface": None,
                "focus_type": detail,
                "roots": roots,
                "interface_roots": interface_roots,
                "interface_bindings": interface_bindings,
                "tree": tree,
                "interface_tree": interface_tree,
                "object_types": [detail],
                "interfaces": [
                    _iface_detail(idx.interfaces[i])
                    for i in idx.object_types[focus_name].effective_interfaces
                    if i in idx.interfaces
                ],
            }

        if focus_kind == "interface" and focus_name:
            detail = _iface_detail(idx.interfaces[focus_name])
            return {
                "ontology_revision": idx.revision,
                "found": True,
                "object_type": None,
                "interface": focus_name,
                "focus_type": detail,
                "roots": roots,
                "interface_roots": interface_roots,
                "interface_bindings": interface_bindings,
                "tree": tree,
                "interface_tree": interface_tree,
                "object_types": [
                    _ot_detail(idx.object_types[o])
                    for o in idx.interfaces[focus_name].implementing_object_types
                    if o in idx.object_types
                ],
                "interfaces": [detail],
            }

        all_ot_details = [_ot_detail(scoped_ots[n]) for n in sorted(scoped_ots)]
        all_iface_details = [_iface_detail(scoped_ifaces[n]) for n in sorted(scoped_ifaces)]
        return {
            "ontology_revision": idx.revision,
            "found": True,
            "object_type": None,
            "interface": None,
            "focus_type": None,
            "total_object_types": len(all_ot_details),
            "total_interfaces": len(all_iface_details),
            "roots": roots,
            "interface_roots": interface_roots,
            "interface_bindings": interface_bindings,
            "tree": tree,
            "interface_tree": interface_tree,
            "object_types": all_ot_details,
            "interfaces": all_iface_details,
        }

    # -----------------------------------------------------------------------
    # 4. Impact & Blast-Radius Analysis (Palantir Ontology Semantics)
    # -----------------------------------------------------------------------

    def analyze_impact(
        self,
        *,
        target: str,
        target_kind: str = "auto",
        domain: str | None = None,
        max_depth: int = 3,
    ) -> dict[str, Any]:
        """Compute schema, rule, constraint, and Object blast-radius for an Ontology element."""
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

        def _try_property() -> str | None:
            if raw_target in idx.properties:
                return raw_target
            low = raw_target.lower()
            norm = normalize_property_key(raw_target)
            for pn in idx.properties:
                if pn.lower() == low or normalize_property_key(pn) == norm:
                    return pn
            return None

        resolvers = {
            "object_type": lambda: self._resolve_object_type_name(idx, raw_target),
            "class": lambda: self._resolve_object_type_name(idx, raw_target),
            "interface": lambda: self._resolve_interface_name(idx, raw_target),
            "link_type": lambda: self._resolve_link_type_name(idx, raw_target),
            "value_type": lambda: self._resolve_value_type_name(idx, raw_target),
            "enum": lambda: self._resolve_value_type_name(idx, raw_target),
            "property": _try_property,
            "slot": _try_property,
        }
        canonical_map = {
            "class": "object_type",
            "enum": "value_type",
            "slot": "property",
        }

        resolved_kind = ""
        resolved_name = ""
        if req_kind == "auto":
            for cand_kind in ("object_type", "interface", "link_type", "value_type", "property"):
                hit = resolvers[cand_kind]()
                if hit is not None:
                    resolved_kind = cand_kind
                    resolved_name = hit
                    break
        elif req_kind in resolvers:
            hit = resolvers[req_kind]()
            if hit is not None:
                resolved_kind = canonical_map.get(req_kind, req_kind)
                resolved_name = hit
        else:
            return {
                "ontology_revision": idx.revision,
                "found": False,
                "target": raw_target,
                "target_kind": req_kind,
                "error": (
                    f"Unsupported target_kind '{target_kind}'. "
                    "Use auto, object_type, interface, link_type, value_type, or property."
                ),
            }

        if not resolved_kind:
            return {
                "ontology_revision": idx.revision,
                "found": False,
                "target": raw_target,
                "target_kind": req_kind,
                "error": f"Target '{raw_target}' not found in the Ontology schema.",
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

        dependent_object_types: list[dict[str, Any]] = []
        dependent_interfaces: list[dict[str, Any]] = []
        referencing_link_types: list[dict[str, Any]] = []
        using_properties: list[str] = []
        used_value_types: list[str] = []
        governing_rules: list[dict[str, Any]] = []
        governing_constraints: list[dict[str, Any]] = []
        provenance_docs: list[str] = []
        affected_objects: dict[str, int] = {}
        implementing_object_types: list[str] = []
        child_object_types: list[str] = []
        implemented_interfaces: list[str] = []
        parent_chain: list[str] = []

        if resolved_kind in {"object_type", "interface"}:
            if resolved_kind == "object_type":
                ot = idx.object_types[resolved_name]
                child_object_types = list(ot.child_object_types)
                implementing_object_types = list(ot.descendant_object_types)
                implemented_interfaces = list(ot.effective_interfaces)
                parent_chain = list(ot.parent_chain)
                provenance_docs = list(ot.source_doc_ids)
                using_properties = [p["name"] for p in ot.effective_properties]
                used_value_types = sorted(
                    {
                        str(p["value_type_name"])
                        for p in ot.effective_properties
                        if p.get("value_type_name")
                    }
                )
                seed_down = {resolved_name, *ot.descendant_object_types}
                scope_names = {
                    resolved_name,
                    *ot.parent_chain,
                    *ot.effective_interfaces,
                    *ot.descendant_object_types,
                }
            else:
                iface = idx.interfaces[resolved_name]
                implementing_object_types = list(iface.implementing_object_types)
                implemented_interfaces = list(iface.all_extends)
                provenance_docs = list(iface.source_doc_ids)
                using_properties = [p["name"] for p in iface.effective_properties]
                used_value_types = sorted(
                    {
                        str(p["value_type_name"])
                        for p in iface.effective_properties
                        if p.get("value_type_name")
                    }
                )
                seed_down = {
                    resolved_name,
                    *iface.child_interfaces,
                    *iface.implementing_object_types,
                }
                scope_names = {
                    resolved_name,
                    *iface.all_extends,
                    *iface.child_interfaces,
                    *iface.implementing_object_types,
                }
                for ch_i in iface.child_interfaces:
                    dependent_interfaces.append(
                        {"interface": ch_i, "distance": 1, "reason": f"extends:{resolved_name}"}
                    )

            # BFS downstream blast radius across implementing ObjectTypes, child types & LinkTypes
            visited_dist: dict[str, tuple[int, str]] = {resolved_name: (0, "target")}
            q: deque[tuple[str, int]] = deque([(resolved_name, 0)])
            while q:
                curr, dist = q.popleft()
                if dist >= max_depth:
                    continue
                if curr in idx.interfaces:
                    for impl_ot in idx.interfaces[curr].implementing_object_types:
                        if impl_ot not in visited_dist:
                            visited_dist[impl_ot] = (dist + 1, f"implements:{curr}")
                            q.append((impl_ot, dist + 1))
                    for ch_i in idx.interfaces[curr].child_interfaces:
                        if ch_i not in visited_dist:
                            visited_dist[ch_i] = (dist + 1, f"extends:{curr}")
                            q.append((ch_i, dist + 1))
                elif curr in idx.object_types:
                    for ch_ot in idx.object_types[curr].child_object_types:
                        if ch_ot not in visited_dist:
                            visited_dist[ch_ot] = (dist + 1, f"parent_type:{curr}")
                            q.append((ch_ot, dist + 1))

                for lt in idx.link_types.values():
                    if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                        continue
                    if curr in lt["source_object_types"]:
                        for tgt in _merge_unique(
                            lt["target_object_types"], lt["resolved_target_object_types"]
                        ):
                            if tgt not in visited_dist and (
                                tgt in idx.object_types or tgt in idx.interfaces
                            ):
                                visited_dist[tgt] = (dist + 1, f"outgoing_link:{lt['api_name']}")
                                q.append((tgt, dist + 1))
                    if curr in lt["target_object_types"]:
                        for src in _merge_unique(
                            lt["source_object_types"], lt["resolved_source_object_types"]
                        ):
                            if src not in visited_dist and (
                                src in idx.object_types or src in idx.interfaces
                            ):
                                visited_dist[src] = (dist + 1, f"incoming_link:{lt['api_name']}")
                                q.append((src, dist + 1))

            for cname, (dist, reason) in sorted(
                visited_dist.items(), key=lambda x: (x[1][0], x[0])
            ):
                if cname == resolved_name:
                    continue
                if cname in idx.object_types:
                    dependent_object_types.append(
                        {
                            "object_type": cname,
                            "distance": dist,
                            "reason": reason,
                            "object_count": idx.object_types[cname].object_count,
                        }
                    )
                elif cname in idx.interfaces and not any(
                    d["interface"] == cname for d in dependent_interfaces
                ):
                    dependent_interfaces.append(
                        {"interface": cname, "distance": dist, "reason": reason}
                    )

            for lt in idx.link_types.values():
                if dom_low and dom_low not in [d.lower() for d in lt["domains"]]:
                    continue
                as_src = bool(
                    (set(lt["source_object_types"]) | set(lt["resolved_source_object_types"]))
                    & seed_down
                )
                as_tgt = bool(
                    (set(lt["target_object_types"]) | set(lt["resolved_target_object_types"]))
                    & seed_down
                )
                if as_src or as_tgt:
                    referencing_link_types.append(
                        {
                            "api_name": lt["api_name"],
                            "role": (
                                "both"
                                if (as_src and as_tgt)
                                else ("source" if as_src else "target")
                            ),
                            "source_object_types": lt["source_object_types"],
                            "target_object_types": lt["target_object_types"],
                            "cardinality": lt["cardinality"],
                            "link_count": lt["link_count"],
                        }
                    )

            scope_norms = {normalize_entity_name(n) for n in scope_names}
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
            impl_ents = [e for e in idx.entities if e.entity_type in implementing_object_types]
            all_ent_ids = {e.id for e in (*direct_ents, *impl_ents)}
            out_lk_cnt = sum(1 for lk in idx.instance_links if lk.source_entity_id in all_ent_ids)
            in_lk_cnt = sum(1 for lk in idx.instance_links if lk.target_entity_id in all_ent_ids)
            affected_objects = {
                "object_count": len(direct_ents),
                "implementing_object_count": len(impl_ents),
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
            if lt["property_name"]:
                using_properties = [lt["property_name"]]

            seen_dep_ot: set[str] = set()
            seen_dep_if: set[str] = set()
            for role_lbl, endpoint_list in (
                ("source_contract", lt["source_object_types"]),
                ("target_contract", lt["target_object_types"]),
            ):
                for ep in endpoint_list:
                    if ep in idx.interfaces:
                        if ep not in seen_dep_if:
                            seen_dep_if.add(ep)
                            dependent_interfaces.append(
                                {"interface": ep, "distance": 1, "reason": role_lbl}
                            )
                        for impl_ot in idx.interfaces[ep].implementing_object_types:
                            if impl_ot not in seen_dep_ot and impl_ot in idx.object_types:
                                seen_dep_ot.add(impl_ot)
                                dependent_object_types.append(
                                    {
                                        "object_type": impl_ot,
                                        "distance": 2,
                                        "reason": f"implements:{ep}",
                                        "object_count": idx.object_types[impl_ot].object_count,
                                    }
                                )
                    elif ep in idx.object_types and ep not in seen_dep_ot:
                        seen_dep_ot.add(ep)
                        dependent_object_types.append(
                            {
                                "object_type": ep,
                                "distance": 1,
                                "reason": role_lbl,
                                "object_count": idx.object_types[ep].object_count,
                            }
                        )
                        for sub in idx.object_types[ep].descendant_object_types:
                            if sub not in seen_dep_ot and sub in idx.object_types:
                                seen_dep_ot.add(sub)
                                dependent_object_types.append(
                                    {
                                        "object_type": sub,
                                        "distance": 2,
                                        "reason": f"parent_type:{ep}",
                                        "object_count": idx.object_types[sub].object_count,
                                    }
                                )

            lt_low = resolved_name.lower()
            prop_low = (lt["property_name"] or "").lower()
            for r in idx.rules:
                if not _domain_ok(r.document_id):
                    continue
                blob = f"{r.name} {r.condition} {r.action} {' '.join(r.subject_entities)}".lower()
                if lt_low in blob or (prop_low and prop_low in blob):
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
                if lt_low in blob or (prop_low and prop_low in blob):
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
                lk for lk in idx.instance_links if lk.relation_type.upper() == resolved_name
            ]
            touched_ents = {
                eid
                for lk in matching_links
                for eid in (lk.source_entity_id, lk.target_entity_id)
                if eid in ent_by_id
            }
            affected_objects = {
                "link_count": len(matching_links),
                "affected_object_count": len(touched_ents),
            }

        elif resolved_kind == "property":
            p_def = idx.properties[resolved_name]
            provenance_docs = list(p_def["source_doc_ids"])
            using_properties = [resolved_name]
            if p_def.get("value_type_name"):
                used_value_types = [str(p_def["value_type_name"])]

            seen_dep_ot = set()
            for iname in p_def["used_by_interfaces"]:
                dependent_interfaces.append(
                    {"interface": iname, "distance": 1, "reason": "declares_property"}
                )
                if iname in idx.interfaces:
                    for impl_ot in idx.interfaces[iname].implementing_object_types:
                        if impl_ot not in seen_dep_ot and impl_ot in idx.object_types:
                            seen_dep_ot.add(impl_ot)
                            dependent_object_types.append(
                                {
                                    "object_type": impl_ot,
                                    "distance": 2,
                                    "reason": f"inherits_property_from_interface:{iname}",
                                    "object_count": idx.object_types[impl_ot].object_count,
                                }
                            )
            for ot_name in p_def["used_by_object_types"]:
                if ot_name in idx.object_types and ot_name not in seen_dep_ot:
                    seen_dep_ot.add(ot_name)
                    dependent_object_types.append(
                        {
                            "object_type": ot_name,
                            "distance": 1,
                            "reason": "declares_property",
                            "object_count": idx.object_types[ot_name].object_count,
                        }
                    )

            norm_rel = _normalize_relation_type(resolved_name)
            for lt in idx.link_types.values():
                if lt["property_name"] == resolved_name or lt["api_name"] == norm_rel:
                    referencing_link_types.append(
                        {
                            "api_name": lt["api_name"],
                            "role": "backed_by_property",
                            "source_object_types": lt["source_object_types"],
                            "target_object_types": lt["target_object_types"],
                            "cardinality": lt["cardinality"],
                            "link_count": lt["link_count"],
                        }
                    )

            prop_norm = normalize_property_key(resolved_name)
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
                    normalize_property_key(c.target_property) == prop_norm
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

            obj_with_prop = sum(
                1
                for e in idx.entities
                if any(normalize_property_key(str(k)) == prop_norm for k in (e.properties or {}))
            )
            fact_cnt = sum(
                1 for f in self.graph_store.list_property_facts() if f.normalized_key == prop_norm
            )
            affected_objects = {
                "object_count_with_property": obj_with_prop,
                "property_fact_count": fact_cnt,
            }

        elif resolved_kind == "value_type":
            vt = idx.value_types[resolved_name]
            provenance_docs = list(vt["source_doc_ids"])
            used_value_types = [resolved_name]
            using_properties = list(vt["used_by_properties"])

            seen_dep_ot = set()
            for iname in vt["used_by_interfaces"]:
                dependent_interfaces.append(
                    {"interface": iname, "distance": 1, "reason": "uses_value_type"}
                )
                if iname in idx.interfaces:
                    for impl_ot in idx.interfaces[iname].implementing_object_types:
                        if impl_ot not in seen_dep_ot and impl_ot in idx.object_types:
                            seen_dep_ot.add(impl_ot)
                            dependent_object_types.append(
                                {
                                    "object_type": impl_ot,
                                    "distance": 2,
                                    "reason": f"inherits_value_type_from_interface:{iname}",
                                    "object_count": idx.object_types[impl_ot].object_count,
                                }
                            )
            for ot_name in vt["used_by_object_types"]:
                if ot_name in idx.object_types and ot_name not in seen_dep_ot:
                    seen_dep_ot.add(ot_name)
                    dependent_object_types.append(
                        {
                            "object_type": ot_name,
                            "distance": 1,
                            "reason": "uses_value_type",
                            "object_count": idx.object_types[ot_name].object_count,
                        }
                    )

            prop_norms = {normalize_property_key(p) for p in using_properties}
            for c in idx.constraints:
                if not _domain_ok(c.document_id):
                    continue
                if (
                    resolved_name.lower() in c.name.lower()
                    or normalize_property_key(c.target_property) in prop_norms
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
                if resolved_name.lower() in blob or any(
                    p.lower() in blob for p in using_properties
                ):
                    governing_rules.append(
                        {
                            "id": r.id,
                            "name": r.name,
                            "modality": r.modality,
                            "condition": r.condition,
                            "action": r.action,
                        }
                    )

            obj_using = sum(
                1
                for e in idx.entities
                if any(normalize_property_key(str(k)) in prop_norms for k in (e.properties or {}))
            )
            affected_objects = {
                "object_count_referencing_value_type": obj_using,
                "permissible_value_count": vt["value_count"],
            }

        blast_score = (
            len(dependent_object_types) * 2
            + len(dependent_interfaces) * 2
            + len(referencing_link_types) * 2
            + len(governing_rules)
            + len(governing_constraints)
            + sum(affected_objects.values())
        )
        risk_level = "high" if blast_score >= 10 else ("medium" if blast_score >= 4 else "low")
        provenance_packages = _packages_for_docs(provenance_docs)

        return {
            "ontology_revision": idx.revision,
            "found": True,
            "target": resolved_name,
            "target_kind": resolved_kind,
            "risk_level": risk_level,
            "implementing_object_types": implementing_object_types,
            "child_object_types": child_object_types,
            "implemented_interfaces": implemented_interfaces,
            "parent_chain": parent_chain,
            "dependent_object_types": dependent_object_types,
            "dependent_interfaces": dependent_interfaces,
            "referencing_link_types": referencing_link_types,
            "using_properties": using_properties,
            "used_value_types": used_value_types,
            "governing_rules": governing_rules,
            "governing_constraints": governing_constraints,
            "provenance_packages": provenance_packages,
            "affected_objects": affected_objects,
            "blast_radius_summary": {
                "dependent_object_type_count": len(dependent_object_types),
                "dependent_interface_count": len(dependent_interfaces),
                "implementing_object_type_count": len(implementing_object_types),
                "referencing_link_type_count": len(referencing_link_types),
                "property_count": len(using_properties),
                "governing_rule_count": len(governing_rules),
                "governing_constraint_count": len(governing_constraints),
                "provenance_package_count": len(provenance_packages),
            },
            "summary": (
                f"Impact analysis for {resolved_kind} '{resolved_name}' ({risk_level} risk): "
                f"{len(dependent_object_types)} dependent ObjectType(s), "
                f"{len(referencing_link_types)} referencing LinkType(s), "
                f"{len(governing_rules)} rule(s), {len(governing_constraints)} constraint(s)."
            ),
        }

    # -----------------------------------------------------------------------
    # 5. Palantir Ontology Manager Diagnostics & Health
    # -----------------------------------------------------------------------

    def diagnose_ontology(self, *, domain: str | None = None) -> dict[str, Any]:
        """Return Palantir Ontology Manager health, coverage, links, ValueTypes, and conflicts."""
        idx = self._get_index()
        dom_low = (domain or "").strip().lower()

        scoped_ots = self._active_object_types(idx, domain=domain, include_seed_defaults=False)
        scoped_ifaces = self._active_interfaces(idx, domain=domain)
        scoped_link_types = {
            api: lt
            for api, lt in idx.link_types.items()
            if not dom_low or dom_low in [d.lower() for d in lt["domains"]]
        }
        scoped_value_types = {
            vt_name: vt
            for vt_name, vt in idx.value_types.items()
            if not dom_low or dom_low in [d.lower() for d in vt["domains"]]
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
        scoped_instance_links = [
            lk
            for lk in idx.instance_links
            if not dom_low
            or lk.source_entity_id in scoped_ent_ids
            or lk.target_entity_id in scoped_ent_ids
        ]

        # ObjectTypes participating in LinkTypes (directly or via Interface / parent_type)
        connected_via_links: set[str] = set()
        for lt in scoped_link_types.values():
            connected_via_links.update(lt["source_object_types"])
            connected_via_links.update(lt["target_object_types"])
            connected_via_links.update(lt["resolved_source_object_types"])
            connected_via_links.update(lt["resolved_target_object_types"])

        unlinked_object_types: list[str] = []
        unpopulated_object_types: list[str] = []
        missing_desc_ots: list[str] = []
        for ot_name, ot in sorted(scoped_ots.items()):
            if ot.object_count == 0:
                unpopulated_object_types.append(ot_name)
            has_contract = bool(
                ot.implements or ot.parent_type or ot.child_object_types
            )
            if not has_contract and ot_name not in connected_via_links:
                unlinked_object_types.append(ot_name)
            if not ot.description.strip():
                missing_desc_ots.append(ot_name)

        unregistered_object_types = sorted(
            {
                e.entity_type
                for e in scoped_entities
                if e.entity_type not in idx.object_types
                or idx.object_types[e.entity_type].is_default_seed
            }
            - set(scoped_ots.keys())
        )

        unused_value_types = sorted(
            vt_name
            for vt_name, vt in scoped_value_types.items()
            if not vt["used_by_properties"]
        )
        missing_desc_ifaces = sorted(
            iname for iname, iface in scoped_ifaces.items() if not iface.description.strip()
        )
        missing_desc_ltypes = sorted(
            api for api, lt in scoped_link_types.items() if not (lt["description"] or "").strip()
        )
        missing_desc_vts = sorted(
            vt_name
            for vt_name, vt in scoped_value_types.items()
            if not (vt["description"] or "").strip()
        )

        # Domain coverage breakdown (unified flat counts)
        domain_coverage: list[dict[str, Any]] = []
        target_domains = [
            d for d in idx.domains.values() if not dom_low or d.api_name.lower() == dom_low
        ]
        for dom in sorted(target_domains, key=lambda d: d.api_name):
            d_api = dom.api_name
            d_low = d_api.lower()
            d_docs = idx.domain_to_docs.get(d_api, set())
            d_pkgs = [p for p in idx.packages if d_low in [x.lower() for x in p["domains"]]]
            d_ots = [
                ot
                for ot in idx.object_types.values()
                if not ot.is_default_seed and d_low in [x.lower() for x in ot.domains]
            ]
            d_ifaces = [
                iface
                for iface in idx.interfaces.values()
                if d_low in [x.lower() for x in iface.domains]
            ]
            d_ltypes = [
                lt for lt in idx.link_types.values() if d_low in [x.lower() for x in lt["domains"]]
            ]
            d_vts = [
                vt for vt in idx.value_types.values() if d_low in [x.lower() for x in vt["domains"]]
            ]
            d_rules = [r for r in idx.rules if r.document_id in d_docs]
            d_cons = [c for c in idx.constraints if c.document_id in d_docs]
            d_ents = [e for e in idx.entities if any(did in d_docs for did in e.source_doc_ids)]
            d_ent_ids = {e.id for e in d_ents}
            d_links = [
                lk
                for lk in idx.instance_links
                if lk.source_entity_id in d_ent_ids or lk.target_entity_id in d_ent_ids
            ]
            domain_coverage.append(
                {
                    "api_name": d_api,
                    "display_name": dom.display_name,
                    "document_count": len(d_docs),
                    "linkml_package_count": len(d_pkgs),
                    "object_type_count": len(d_ots),
                    "interface_count": len(d_ifaces),
                    "link_type_count": len(d_ltypes),
                    "value_type_count": len(d_vts),
                    "rule_count": len(d_rules),
                    "constraint_count": len(d_cons),
                    "object_count": len(d_ents),
                    "link_count": len(d_links),
                }
            )

        scoped_type_names = set(scoped_ots.keys()) | set(scoped_ifaces.keys())
        scoped_conflicts = [
            cf
            for cf in idx.conflicts
            if not dom_low
            or any(
                cf["target"].startswith(tn) or cf["target"] == tn for tn in scoped_type_names
            )
            or cf["target"] in scoped_value_types
        ]
        scoped_dangling = [
            dr
            for dr in idx.dangling_references
            if not dom_low or dr["source"] in scoped_type_names
        ]

        # Deterministic Ontology Manager health score (0-100)
        penalty = (
            len(scoped_conflicts) * 15.0
            + len(scoped_dangling) * 12.0
            + min(len(unlinked_object_types), 5) * 3.0
            + min(len(unused_value_types), 5) * 2.0
            + min(len(missing_desc_ots), 10) * 1.0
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
                "(e.g. property range, numeric bound, or ValueType divergence)."
            )
        if scoped_dangling:
            recommendations.append(
                f"Fix {len(scoped_dangling)} dangling reference(s) to undefined "
                "Interfaces, parent ObjectTypes, or ValueTypes."
            )
        if unlinked_object_types:
            recommendations.append(
                f"Consider connecting {len(unlinked_object_types)} unlinked ObjectType(s) "
                f"via LinkTypes or shared Interfaces: {', '.join(unlinked_object_types[:5])}."
            )
        if unused_value_types:
            recommendations.append(
                f"Review {len(unused_value_types)} unused ValueType(s) not bound to any "
                f"property: {', '.join(unused_value_types[:5])}."
            )
        if unregistered_object_types:
            recommendations.append(
                f"Register {len(unregistered_object_types)} ObjectType(s) observed on stored "
                f"Objects: {', '.join(unregistered_object_types[:5])}."
            )
        if len(scoped_ots) > 0 and len(scoped_entities) == 0:
            recommendations.append(
                "Ontology schema is ready for OSDK schema queries, LinkType path reasoning, "
                "impact analysis, and Kinetic What-If simulation; populate Objects by ingesting "
                "documents or LinkML data payloads when ready."
            )

        counts = {
            "object_types": len(scoped_ots),
            "link_types": len(scoped_link_types),
            "interfaces": len(scoped_ifaces),
            "value_types": len(scoped_value_types),
            "rules": len(scoped_rules),
            "constraints": len(scoped_constraints),
            "objects": len(scoped_entities),
            "links": len(scoped_instance_links),
            "domains": len(domain_coverage),
            "linkml_packages": len(scoped_pkgs),
            "documents": len(scoped_doc_ids),
        }

        if len(scoped_ots) == 0 and len(scoped_ifaces) == 0:
            summary = (
                "Ontology Manager initialized with 0 registered ObjectTypes; "
                "ingest documents or import a LinkML schema to define ObjectTypes and LinkTypes."
            )
        elif len(scoped_entities) == 0:
            summary = (
                f"Ontology Manager grade {health_grade} ({health_score}/100): "
                f"{counts['object_types']} ObjectType(s), {counts['interfaces']} Interface(s), "
                f"{counts['link_types']} LinkType(s), and {counts['value_types']} ValueType(s) "
                "are active and ready for OSDK queries and Kinetic What-If simulation "
                "(0 Objects populated yet)."
            )
        else:
            summary = (
                f"Ontology Manager grade {health_grade} ({health_score}/100): "
                f"{counts['object_types']} ObjectType(s), {counts['interfaces']} Interface(s), "
                f"{counts['link_types']} LinkType(s), {counts['value_types']} ValueType(s), "
                f"{counts['objects']} Object(s), and {counts['links']} Link(s)."
            )

        return {
            "ontology_revision": idx.revision,
            "domain": domain,
            "health_score": health_score,
            "health_grade": health_grade,
            "summary": summary,
            "counts": counts,
            "linkml_packages": scoped_pkgs,
            "domain_coverage": domain_coverage,
            "unpopulated_object_types": unpopulated_object_types,
            "unlinked_object_types": unlinked_object_types,
            "unregistered_object_types": unregistered_object_types,
            "unused_value_types": unused_value_types,
            "missing_descriptions": {
                "object_types": missing_desc_ots,
                "interfaces": missing_desc_ifaces,
                "link_types": missing_desc_ltypes,
                "value_types": missing_desc_vts,
            },
            "dangling_references": scoped_dangling,
            "conflicts": scoped_conflicts,
            "recommendations": recommendations,
        }

    # -----------------------------------------------------------------------
    # 6. Merged LinkML Interchange Export
    # -----------------------------------------------------------------------

    def export_merged_linkml(
        self,
        *,
        domain: str | None = None,
        title: str | None = None,
        source_id: str = "knowledge_base",
    ) -> LinkMLBuildResult:
        """Export a merged LinkML YAML schema from materialized Ontology Store & packages."""
        idx = self._get_index()
        dom_low = (domain or "").strip().lower()

        scoped_pkgs = [
            p for p in idx.packages if not dom_low or dom_low in [d.lower() for d in p["domains"]]
        ]
        scoped_ots = self._active_object_types(idx, domain=domain, include_seed_defaults=False)
        scoped_ifaces = self._active_interfaces(idx, domain=domain)
        scoped_ltypes = {
            api: lt
            for api, lt in idx.link_types.items()
            if not dom_low or dom_low in [d.lower() for d in lt["domains"]]
        }
        scoped_vts = {
            vt_name: vt
            for vt_name, vt in idx.value_types.items()
            if not dom_low or dom_low in [d.lower() for d in vt["domains"]]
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
            else (f"doc-tor Domain: {domain}" if domain else "doc-tor Merged LinkML Schema")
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

        # Emit ValueTypes as LinkML enums
        enums_dict: dict[str, dict[str, Any]] = {}
        for vt_name, vt in sorted(scoped_vts.items()):
            safe_ename = (
                vt_name
                if _NCNAME_RE.match(vt_name)
                else _to_pascal_case(vt_name, fallback="ValueType")
            )
            pv_map: dict[str, dict[str, Any]] = {}
            for v in vt["permissible_values"]:
                entry: dict[str, Any] = {}
                if v.get("description"):
                    entry["description"] = v["description"]
                if v.get("meaning"):
                    entry["meaning"] = v["meaning"]
                pv_map[v["value"]] = entry
            en_obj: dict[str, Any] = {"permissible_values": pv_map}
            if vt.get("description"):
                en_obj["description"] = vt["description"]
            enums_dict[safe_ename] = en_obj

        classes_dict: dict[str, dict[str, Any]] = {
            "DocumentOntologyModel": {
                "tree_root": True,
                "description": f"Root ontology container for '{resolved_title}'.",
                "slots": ["entities", "stateful_links"],
                "annotations": {"source_id": source_id},
            },
            "OntologyEntity": {
                "abstract": True,
                "description": "Base contract for modeled ontology objects.",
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

        def _ensure_prop_slot(prop: dict[str, Any]) -> str:
            pname = str(prop["name"])
            s_key = (
                pname
                if _NCNAME_RE.match(pname) and pname not in _RESERVED_BASE_SLOTS
                else _to_snake_case(pname, prefix="prop")
            )
            if s_key in _RESERVED_BASE_SLOTS:
                s_key = f"attr_{s_key}"
            if s_key not in slots_dict:
                s_rng = str(prop.get("value_type_name") or prop.get("value_type") or "string")
                if s_rng not in _LINKML_BUILTIN_TYPES and s_rng not in enums_dict:
                    if prop.get("permissible_values"):
                        en_n = f"{_to_pascal_case(s_key, fallback='Allowed')}Enum"
                        pvals_map = {str(v): {} for v in prop["permissible_values"]}
                        enums_dict.setdefault(en_n, {"permissible_values": pvals_map})
                        s_rng = en_n
                    else:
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
            return s_key

        # Emit materialized Interfaces not already present from raw packages
        for iname, iface in sorted(scoped_ifaces.items()):
            safe_iname = iname if _NCNAME_RE.match(iname) else _to_pascal_case(iname)
            if safe_iname in classes_dict:
                continue
            cls_slots = _merge_unique([], [_ensure_prop_slot(p) for p in iface.own_properties])
            i_obj: dict[str, Any] = {
                "abstract": True,
                "mixin": True,
                "description": iface.description or f"Ontology Interface {safe_iname}.",
            }
            if iface.extends:
                i_obj["mixins"] = list(iface.extends)
            if cls_slots:
                i_obj["slots"] = cls_slots
            classes_dict[safe_iname] = i_obj

        # Emit materialized ObjectTypes not already present from raw packages
        for ot_name, ot in sorted(scoped_ots.items()):
            safe_cname = ot_name if _NCNAME_RE.match(ot_name) else _to_pascal_case(ot_name)
            if safe_cname in classes_dict:
                continue
            cls_slots = _merge_unique([], [_ensure_prop_slot(p) for p in ot.own_properties])
            c_obj: dict[str, Any] = {
                "is_a": (
                    ot.parent_type
                    if ot.parent_type and ot.parent_type in classes_dict
                    else "OntologyEntity"
                ),
                "description": ot.description or f"Modeled {safe_cname} ObjectType.",
            }
            if ot.implements:
                c_obj["mixins"] = [m for m in ot.implements if m in classes_dict]
            if cls_slots:
                c_obj["slots"] = cls_slots
            classes_dict[safe_cname] = c_obj

        # Represent LinkTypes as relation slots on source types
        for lt_api, lt in sorted(scoped_ltypes.items()):
            s_key = lt.get("property_name") or _to_snake_case(lt_api, prefix="rel")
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
            if isinstance(c_def.get("mixins"), list):
                c_def["mixins"] = [m for m in c_def["mixins"] if m in classes_dict]
                if not c_def["mixins"]:
                    c_def.pop("mixins", None)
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
                f"Merged LinkML Ontology schema for '{resolved_title}' "
                f"({len(domain_classes)} ObjectTypes, {len(scoped_ifaces)} Interfaces, "
                f"{len(slots_dict)} slots, {len(enums_dict)} ValueTypes, "
                f"{len(scoped_ltypes)} LinkTypes)."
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
            "interfaces": len(scoped_ifaces),
            "slots": len(slots_dict),
            "enums": len(enums_dict),
            "value_types": len(enums_dict),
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
            schema_source="imported" if scoped_pkgs else "merged_schema",
        )


def _dedup_required_relations(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        rel = str(item.get("relation_type") or "")
        if rel and rel not in seen:
            seen.add(rel)
            out.append(item)
    return out
