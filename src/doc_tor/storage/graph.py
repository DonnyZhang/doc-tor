"""SQLite-persisted ontology graph store with NetworkX traversal."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime
from typing import Any

import networkx as nx
import numpy as np

from doc_tor.models.document import utc_now
from doc_tor.models.ontology import (
    BusinessDomain,
    ConstraintCheckResult,
    DocumentDomainLink,
    DomainLink,
    EntityInstance,
    LinkTypeDefinition,
    OntologyActionType,
    OntologyConstraint,
    OntologyEvolutionEvent,
    OntologyFunction,
    OntologyInterface,
    OntologyRule,
    OntologyType,
    OntologyValueType,
    PropertyFact,
    PropertySpec,
    RelationLink,
)
from doc_tor.storage.database import Database
from doc_tor.storage.fts import build_fts_query, segment_for_fts
from doc_tor.storage.relational import OntologyRelationalStore

_UNICODE_WORD_RE = re.compile(r"\w+", re.UNICODE)
_FACT_UNIT_TOKENS = (
    "萬億元",
    "万亿元",
    "百萬港元",
    "百万港元",
    "百萬美元",
    "百万美元",
    "萬港元",
    "万港元",
    "億港元",
    "亿港元",
    "億美元",
    "亿美元",
    "工作日",
    "req/min",
    "seconds",
    "minutes",
    "second",
    "minute",
    "hours",
    "years",
    "港元",
    "萬元",
    "万元",
    "億元",
    "亿元",
    "美元",
    "分钟",
    "分鐘",
    "小时",
    "小時",
    "个月",
    "個月",
    "days",
    "hour",
    "year",
    "hkd",
    "usd",
    "bps",
    "sec",
    "min",
    "qps",
    "tps",
    "day",
    "ms",
    "hr",
    "bn",
    "kb",
    "mb",
    "gb",
    "tb",
    "%",
    "‰",
    "s",
    "h",
    "d",
    "秒",
    "天",
    "年",
    "元",
    "次",
    "位",
    "个",
    "個",
    "条",
    "條",
)
_FACT_NUMERIC_RE = re.compile(
    r"^\s*(?P<num>[+-]?\d+(?:,\d+)*(?:\.\d+)?)\s*"
    rf"(?P<unit>{'|'.join(re.escape(u) for u in _FACT_UNIT_TOKENS)})?\s*$",
    re.IGNORECASE,
)
_METRIC_ALIAS_GROUPS: dict[str, tuple[str, ...]] = {
    "cet1": (
        "普通股權一級比率",
        "普通股权一级比率",
        "普通股權一級資本比率",
        "普通股权一级资本比率",
        "cet1比率",
        "cet1 capital ratio",
        "cet1 ratio",
        "cet1",
    ),
    "tier1": (
        "一級比率",
        "一级比率",
        "一級資本比率",
        "一级资本比率",
        "tier 1 ratio",
        "tier 1 capital ratio",
        "tier1 ratio",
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
    "latency": (
        "延迟",
        "延遲",
        "支付延迟",
        "响应延迟",
        "latency",
    ),
}


def normalize_entity_name(name: str) -> str:
    """Normalize an entity name for deduplication and matching."""
    return " ".join(name.strip().lower().split())


def normalize_property_key(key: str) -> str:
    """Normalize a property key for fact deduplication and SQL pushdown lookups."""
    return normalize_entity_name(unicodedata.normalize("NFKC", key))


def _derive_source_doc_id(source_doc_id: str, evidence_chunk_id: str | None) -> str:
    cleaned = (source_doc_id or "").strip()
    if cleaned:
        return cleaned
    if evidence_chunk_id and ":chunk:" in evidence_chunk_id:
        return evidence_chunk_id.split(":chunk:", 1)[0]
    return ""


def _infer_canonical_metric(key: str) -> str:
    norm = normalize_property_key(key).replace("_", " ").replace("-", " ")
    norm = " ".join(norm.split())
    if not norm:
        return ""
    for canonical, aliases in _METRIC_ALIAS_GROUPS.items():
        for alias in aliases:
            a_norm = normalize_entity_name(alias)
            if norm == a_norm or (len(a_norm) >= 3 and a_norm in norm):
                return canonical
    return ""


def _parse_fact_numeric(raw: Any) -> tuple[float | None, str]:
    if raw is None or isinstance(raw, bool):
        return None, ""
    if isinstance(raw, (int, float)):
        return float(raw), ""
    text = unicodedata.normalize("NFKC", str(raw)).strip()
    if not text:
        return None, ""
    lead = re.split(r"[\[\(（]", text, maxsplit=1)[0].strip() or text
    match = _FACT_NUMERIC_RE.match(lead)
    if not match:
        return None, ""
    try:
        num = float(match.group("num").replace(",", ""))
    except ValueError:
        return None, ""
    unit = (match.group("unit") or "").strip()
    return num, unit


def _fts_text(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return ""
    segmented = segment_for_fts(cleaned, split_identifiers=True)
    return f"{cleaned} {segmented}".strip() if segmented else cleaned


def _build_entity_fts_query(query: str) -> str:
    fts_query = build_fts_query(query)
    if fts_query:
        return fts_query
    words = [w.lower() for w in _UNICODE_WORD_RE.findall(query) if w.strip()]
    if not words:
        return ""
    unique = list(dict.fromkeys(words))
    return " OR ".join('"' + tok.replace('"', '""') + '"' for tok in unique)


def _merge_unique(existing: list[str], additions: list[str]) -> list[str]:
    seen = set(existing)
    merged = list(existing)
    for item in additions:
        if item and item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


def _row_to_type(row: sqlite3.Row) -> OntologyType:
    keys = row.keys()
    props = [PropertySpec.model_validate(p) for p in json.loads(row["properties_json"])]
    name = str(row["name"])
    api_name = str(row["api_name"]) if "api_name" in keys and row["api_name"] else name
    display_name = (
        str(row["display_name"]) if "display_name" in keys and row["display_name"] else name
    )
    updated_raw = str(row["updated_at"]) if "updated_at" in keys and row["updated_at"] else ""
    return OntologyType(
        name=name,
        api_name=api_name,
        display_name=display_name,
        description=row["description"],
        primary_key=(
            str(row["primary_key"]) if "primary_key" in keys and row["primary_key"] else "id"
        ),
        title_property=(
            str(row["title_property"])
            if "title_property" in keys and row["title_property"]
            else "name"
        ),
        properties=props,
        allowed_relations=json.loads(row["allowed_relations_json"]),
        implements=(
            json.loads(row["implements_json"])
            if "implements_json" in keys and row["implements_json"]
            else []
        ),
        parent_type=(
            str(row["parent_type"])
            if "parent_type" in keys and row["parent_type"]
            else None
        ),
        domain_api_names=(
            json.loads(row["domain_api_names_json"])
            if "domain_api_names_json" in keys and row["domain_api_names_json"]
            else []
        ),
        source_doc_ids=(
            json.loads(row["source_doc_ids_json"])
            if "source_doc_ids_json" in keys and row["source_doc_ids_json"]
            else []
        ),
        status=str(row["status"]) if "status" in keys and row["status"] else "active",
        locked=bool(row["locked"]) if "locked" in keys else False,
        version=int(row["version"]) if "version" in keys and row["version"] else 1,
        updated_at=datetime.fromisoformat(updated_raw) if updated_raw else utc_now(),
    )


def _row_to_domain(row: sqlite3.Row) -> BusinessDomain:
    keys = row.keys()
    path_api_names = (
        json.loads(row["path_api_names_json"])
        if "path_api_names_json" in keys and row["path_api_names_json"]
        else []
    )
    return BusinessDomain(
        api_name=row["api_name"],
        display_name=row["display_name"],
        description=row["description"],
        parent_api_name=(
            str(row["parent_api_name"])
            if "parent_api_name" in keys and row["parent_api_name"]
            else ""
        ),
        hierarchy_path=(
            str(row["hierarchy_path"]) if "hierarchy_path" in keys and row["hierarchy_path"] else ""
        ),
        path_api_names=list(path_api_names),
        level=int(row["level"]) if "level" in keys and row["level"] is not None else 0,
        keywords=json.loads(row["keywords_json"]),
        source_doc_ids=json.loads(row["source_doc_ids_json"]),
        object_types=json.loads(row["object_types_json"]),
        link_types=json.loads(row["link_types_json"]),
        locked=bool(row["locked"]),
        version=int(row["version"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_document_domain(row: sqlite3.Row) -> DocumentDomainLink:
    return DocumentDomainLink(
        document_id=row["document_id"],
        domain_api_name=row["domain_api_name"],
        confidence=float(row["confidence"]),
        assigned_by=row["assigned_by"],
        locked=bool(row["locked"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_link_type(row: sqlite3.Row) -> LinkTypeDefinition:
    return LinkTypeDefinition(
        api_name=row["api_name"],
        display_name=row["display_name"] or row["api_name"],
        description=row["description"],
        source_object_types=json.loads(row["source_object_types_json"]),
        target_object_types=json.loads(row["target_object_types_json"]),
        cardinality=row["cardinality"] or "MANY_TO_MANY",
        allowed_statuses=json.loads(row["allowed_statuses_json"]),
        domain_api_names=json.loads(row["domain_api_names_json"]),
        source_doc_ids=json.loads(row["source_doc_ids_json"]),
        locked=bool(row["locked"]),
        version=int(row["version"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_evolution_event(row: sqlite3.Row) -> OntologyEvolutionEvent:
    return OntologyEvolutionEvent(
        id=row["id"],
        schema_version=int(row["schema_version"]),
        trigger=row["trigger"],
        document_id=row["document_id"],
        document_title=row["document_title"],
        domain_api_name=row["domain_api_name"],
        event_type=row["event_type"],
        target_api_name=row["target_api_name"],
        summary=row["summary"],
        diff=json.loads(row["diff_json"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _row_to_entity(row: sqlite3.Row) -> EntityInstance:
    keys = row.keys()
    canonical = (
        str(row["canonical_key"])
        if "canonical_key" in keys and row["canonical_key"]
        else str(row["normalized_name"])
    )
    scope = str(row["scope"]) if "scope" in keys and row["scope"] else "global"
    return EntityInstance(
        id=row["id"],
        name=row["name"],
        entity_type=row["entity_type"],
        canonical_key=canonical,
        scope=scope,
        aliases=json.loads(row["aliases_json"]),
        properties=json.loads(row["properties_json"]),
        summary=row["summary"],
        source_doc_ids=json.loads(row["source_doc_ids_json"]),
        source_chunk_ids=json.loads(row["source_chunk_ids_json"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _row_to_property_fact(row: sqlite3.Row) -> PropertyFact:
    return PropertyFact(
        id=str(row["id"]),
        entity_id=str(row["entity_id"]),
        property_key=str(row["property_key"]),
        normalized_key=str(row["normalized_key"]),
        canonical_metric=str(row["canonical_metric"]),
        value=json.loads(row["raw_value_json"]),
        text_value=str(row["text_value"]),
        num_value=float(row["num_value"]) if row["num_value"] is not None else None,
        unit=str(row["unit"]),
        effective_period=str(row["effective_period"]),
        as_of=str(row["as_of"]),
        confidence=float(row["confidence"]),
        source_doc_id=str(row["source_doc_id"]),
        source_chunk_id=str(row["source_chunk_id"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _row_to_link(row: sqlite3.Row) -> RelationLink:
    keys = row.keys()
    status = str(row["status"]) if "status" in keys and row["status"] else "active"
    condition = str(row["condition"]) if "condition" in keys and row["condition"] else ""
    excerpt = (
        str(row["evidence_excerpt"])
        if "evidence_excerpt" in keys and row["evidence_excerpt"]
        else ""
    )
    raw_source_doc = (
        str(row["source_doc_id"]) if "source_doc_id" in keys and row["source_doc_id"] else ""
    )
    evidence_chunk_id = row["evidence_chunk_id"]
    return RelationLink(
        id=row["id"],
        source_entity_id=row["source_entity_id"],
        relation_type=row["relation_type"],
        target_entity_id=row["target_entity_id"],
        status=status,
        condition=condition,
        evidence_excerpt=excerpt,
        properties=json.loads(row["properties_json"]),
        weight=float(row["weight"]),
        source_doc_id=_derive_source_doc_id(raw_source_doc, evidence_chunk_id),
        evidence_chunk_id=evidence_chunk_id,
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _row_to_rule(row: sqlite3.Row) -> OntologyRule:
    return OntologyRule(
        id=row["id"],
        document_id=row["document_id"],
        name=row["name"],
        rule_type=row["rule_type"],
        modality=row["modality"],
        status=row["status"],
        condition=row["condition"],
        action=row["action"],
        subject_entities=json.loads(row["subject_entities_json"]),
        evidence_chunk_id=row["evidence_chunk_id"],
        evidence_excerpt=row["evidence_excerpt"],
        confidence=float(row["confidence"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _row_to_constraint(row: sqlite3.Row) -> OntologyConstraint:
    return OntologyConstraint(
        id=row["id"],
        document_id=row["document_id"],
        name=row["name"],
        constraint_type=row["constraint_type"],
        target_entity=row["target_entity"],
        target_property=row["target_property"],
        operator=row["operator"],
        value=row["value"],
        expression=row["expression"],
        severity=row["severity"],
        status=row["status"],
        evidence_chunk_id=row["evidence_chunk_id"],
        evidence_excerpt=row["evidence_excerpt"],
        confidence=float(row["confidence"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


class OntologyGraphStore:
    """Persistent ontology schema, entity instances, and directed typed relation links."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.relational = OntologyRelationalStore(db)
        self._cached_graph: nx.MultiDiGraph | None = None
        self._cached_undirected: nx.Graph | None = None
        self._cached_entities: list[EntityInstance] | None = None
        self._cache_version: int = 0
        self._graph_rebuilds: int = 0

    @property
    def cache_version(self) -> int:
        with self.db.lock:
            return self._cache_version

    @property
    def graph_rebuilds(self) -> int:
        with self.db.lock:
            return self._graph_rebuilds

    def _invalidate_cache(self) -> None:
        self._cached_graph = None
        self._cached_undirected = None
        self._cached_entities = None
        self._cache_version += 1

    def _ensure_graph_cache(
        self,
    ) -> tuple[nx.MultiDiGraph, nx.Graph, list[EntityInstance]]:
        if (
            self._cached_graph is None
            or self._cached_undirected is None
            or self._cached_entities is None
        ):
            entities = self.list_entities()
            links = self.list_links()
            graph = nx.MultiDiGraph()
            undirected = nx.Graph()
            for entity in entities:
                graph.add_node(entity.id, entity=entity)
                undirected.add_node(entity.id)
            for link in links:
                graph.add_edge(
                    link.source_entity_id,
                    link.target_entity_id,
                    key=link.relation_type,
                    link=link,
                    relation_type=link.relation_type,
                    weight=link.weight,
                )
                undirected.add_edge(link.source_entity_id, link.target_entity_id)
            self._cached_entities = entities
            self._cached_graph = graph
            self._cached_undirected = undirected
            self._graph_rebuilds += 1
        return self._cached_graph, self._cached_undirected, self._cached_entities

    # -- Ontology Types --

    def upsert_type(self, ontology_type: OntologyType) -> OntologyType:
        now = utc_now()
        normalized = ontology_type.model_copy(
            update={
                "api_name": ontology_type.api_name or ontology_type.name,
                "display_name": ontology_type.display_name or ontology_type.name,
                "updated_at": now,
            }
        )
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_types (
                    name, api_name, display_name, description, primary_key, title_property,
                    properties_json, allowed_relations_json, implements_json, parent_type,
                    domain_api_names_json, source_doc_ids_json, status, locked, version, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    api_name=excluded.api_name,
                    display_name=excluded.display_name,
                    description=excluded.description,
                    primary_key=excluded.primary_key,
                    title_property=excluded.title_property,
                    properties_json=excluded.properties_json,
                    allowed_relations_json=excluded.allowed_relations_json,
                    implements_json=excluded.implements_json,
                    parent_type=excluded.parent_type,
                    domain_api_names_json=excluded.domain_api_names_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    status=excluded.status,
                    locked=excluded.locked,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    normalized.name,
                    normalized.api_name,
                    normalized.display_name,
                    normalized.description,
                    normalized.primary_key,
                    normalized.title_property,
                    json.dumps(
                        [p.model_dump() for p in normalized.properties], ensure_ascii=False
                    ),
                    json.dumps(normalized.allowed_relations, ensure_ascii=False),
                    json.dumps(normalized.implements, ensure_ascii=False),
                    normalized.parent_type,
                    json.dumps(normalized.domain_api_names, ensure_ascii=False),
                    json.dumps(normalized.source_doc_ids, ensure_ascii=False),
                    normalized.status,
                    1 if normalized.locked else 0,
                    int(normalized.version),
                    normalized.updated_at.isoformat(),
                ),
            )
            self.relational.ensure_object_table_unlocked(self.db.conn, normalized)
            self.relational.sync_descendant_object_tables_unlocked(
                self.db.conn, parent_type_name=normalized.name
            )
            self._invalidate_cache()
        return normalized

    def get_type(self, name: str) -> OntologyType | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM ontology_types WHERE name = ? OR api_name = ?",
                (name, name),
            ).fetchone()
        return _row_to_type(row) if row else None

    def list_types(self, domain: str | None = None) -> list[OntologyType]:
        with self.db.lock:
            rows = self.db.conn.execute("SELECT * FROM ontology_types ORDER BY name ASC").fetchall()
        types = [_row_to_type(r) for r in rows]
        if domain:
            return [t for t in types if domain in t.domain_api_names]
        return types

    # -- Palantir Ontology Interfaces --

    def upsert_interface(self, interface: OntologyInterface) -> OntologyInterface:
        persisted = self.db.upsert_interface(interface)
        with self.db.lock, self.db.conn:
            self.relational.sync_descendant_object_tables_unlocked(
                self.db.conn, interface_name=persisted.name
            )
            self._invalidate_cache()
        return persisted

    def get_interface(self, name: str) -> OntologyInterface | None:
        return self.db.get_interface(name)

    def list_interfaces(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyInterface]:
        return self.db.list_interfaces(domain=domain, document_id=document_id)

    def delete_interface(self, name: str) -> bool:
        deleted = self.db.delete_interface(name)
        if deleted:
            with self.db.lock:
                self._invalidate_cache()
        return deleted

    # -- Palantir Ontology ValueTypes --

    def upsert_value_type(self, value_type: OntologyValueType) -> OntologyValueType:
        persisted = self.db.upsert_value_type(value_type)
        with self.db.lock:
            self._invalidate_cache()
        return persisted

    def get_value_type(self, name: str) -> OntologyValueType | None:
        return self.db.get_value_type(name)

    def list_value_types(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyValueType]:
        return self.db.list_value_types(domain=domain, document_id=document_id)

    def delete_value_type(self, name: str) -> bool:
        deleted = self.db.delete_value_type(name)
        if deleted:
            with self.db.lock:
                self._invalidate_cache()
        return deleted

    # -- Dynamic Business Domains --

    def upsert_domain(self, domain: BusinessDomain) -> BusinessDomain:
        now = utc_now()
        path_names = list(domain.path_api_names)
        if not path_names and domain.api_name:
            path_names = [domain.api_name]
        hierarchy_path = domain.hierarchy_path or domain.display_name or domain.api_name
        updated = domain.model_copy(
            update={
                "path_api_names": path_names,
                "hierarchy_path": hierarchy_path,
                "updated_at": now,
            }
        )
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_domains (
                    api_name, display_name, description,
                    parent_api_name, hierarchy_path, path_api_names_json, level,
                    keywords_json, source_doc_ids_json, object_types_json, link_types_json,
                    locked, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(api_name) DO UPDATE SET
                    display_name=excluded.display_name,
                    description=excluded.description,
                    parent_api_name=excluded.parent_api_name,
                    hierarchy_path=excluded.hierarchy_path,
                    path_api_names_json=excluded.path_api_names_json,
                    level=excluded.level,
                    keywords_json=excluded.keywords_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    object_types_json=excluded.object_types_json,
                    link_types_json=excluded.link_types_json,
                    locked=excluded.locked,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    updated.api_name,
                    updated.display_name,
                    updated.description,
                    updated.parent_api_name,
                    updated.hierarchy_path,
                    json.dumps(updated.path_api_names, ensure_ascii=False),
                    int(updated.level),
                    json.dumps(updated.keywords, ensure_ascii=False),
                    json.dumps(updated.source_doc_ids, ensure_ascii=False),
                    json.dumps(updated.object_types, ensure_ascii=False),
                    json.dumps(updated.link_types, ensure_ascii=False),
                    1 if updated.locked else 0,
                    int(updated.version),
                    updated.created_at.isoformat(),
                    updated.updated_at.isoformat(),
                ),
            )
            self._invalidate_cache()
        return updated

    def get_domain(self, api_name: str) -> BusinessDomain | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM ontology_domains WHERE api_name = ?", (api_name,)
            ).fetchone()
        return _row_to_domain(row) if row else None

    def list_domains(self) -> list[BusinessDomain]:
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM ontology_domains ORDER BY api_name ASC"
            ).fetchall()
        return [_row_to_domain(r) for r in rows]

    def delete_domain(self, api_name: str) -> bool:
        with self.db.lock, self.db.conn:
            parent_row = self.db.conn.execute(
                "SELECT parent_api_name FROM ontology_domains WHERE api_name = ?",
                (api_name,),
            ).fetchone()
            grandparent = (
                str(parent_row["parent_api_name"])
                if parent_row is not None and parent_row["parent_api_name"]
                else ""
            )
            if grandparent == api_name:
                grandparent = ""
            # 清理直接子域指向已删除域的悬挂 parent_api_name，并同步修正 path_api_names/level
            child_rows = self.db.conn.execute(
                "SELECT api_name, path_api_names_json, hierarchy_path "
                "FROM ontology_domains WHERE parent_api_name = ?",
                (api_name,),
            ).fetchall()
            now_iso = utc_now().isoformat()
            for crow in child_rows:
                old_path = list(json.loads(crow["path_api_names_json"] or "[]"))
                new_path = [p for p in old_path if p != api_name] or [str(crow["api_name"])]
                new_level = max(0, len(new_path) - 1)
                self.db.conn.execute(
                    """
                    UPDATE ontology_domains
                    SET parent_api_name = ?, path_api_names_json = ?, level = ?, updated_at = ?
                    WHERE api_name = ?
                    """,
                    (
                        grandparent,
                        json.dumps(new_path, ensure_ascii=False),
                        new_level,
                        now_iso,
                        str(crow["api_name"]),
                    ),
                )
            cur = self.db.conn.execute(
                "DELETE FROM ontology_domains WHERE api_name = ?", (api_name,)
            )
            deleted = cur.rowcount > 0
            if deleted:
                self._invalidate_cache()
        return deleted

    # -- 多级多结果业务域关系（SUB_DOMAIN_OF / RELATED_DOMAIN） --

    def upsert_domain_link(self, link: DomainLink) -> DomainLink:
        persisted = self.db.upsert_domain_link(link)
        with self.db.lock:
            self._invalidate_cache()
        return persisted

    def list_domain_links(
        self,
        *,
        domain_api_name: str | None = None,
        relation_type: str | None = None,
    ) -> list[DomainLink]:
        return self.db.list_domain_links(
            domain_api_name=domain_api_name,
            relation_type=relation_type,
        )

    def delete_domain_link(self, link_id: str) -> bool:
        deleted = self.db.delete_domain_link(link_id)
        if deleted:
            with self.db.lock:
                self._invalidate_cache()
        return deleted

    def get_domain_descendants(
        self, api_name: str, *, include_self: bool = True
    ) -> set[str]:
        """沿 SUB_DOMAIN_OF 边与 parent_api_name 字段向下展开全部子业务域。"""
        root = (api_name or "").strip().lower()
        if not root:
            return set()
        domains = self.list_domains()
        links = self.list_domain_links(relation_type="SUB_DOMAIN_OF")
        children_map: dict[str, set[str]] = {}
        canonical_by_low = {d.api_name.lower(): d.api_name for d in domains}
        for d in domains:
            if d.parent_api_name:
                children_map.setdefault(d.parent_api_name.lower(), set()).add(d.api_name)
        for lk in links:
            children_map.setdefault(lk.target_domain_api_name.lower(), set()).add(
                lk.source_domain_api_name
            )

        visited: set[str] = set()
        queue: list[str] = [canonical_by_low.get(root, api_name.strip())]
        while queue:
            curr = queue.pop(0)
            curr_low = curr.lower()
            if curr_low in visited:
                continue
            visited.add(curr_low)
            for child in children_map.get(curr_low, set()):
                if child.lower() not in visited:
                    queue.append(child)

        out = {canonical_by_low.get(v, v) for v in visited}
        if not include_self:
            out = {d for d in out if d.lower() != root}
        return out

    def get_domain_ancestors(
        self, api_name: str, *, include_self: bool = False
    ) -> list[str]:
        """沿 SUB_DOMAIN_OF 边与 parent_api_name 向上追溯全部父级/祖先业务域。"""
        start = (api_name or "").strip().lower()
        if not start:
            return []
        domains = self.list_domains()
        links = self.list_domain_links(relation_type="SUB_DOMAIN_OF")
        parents_map: dict[str, list[str]] = {}
        canonical_by_low = {d.api_name.lower(): d.api_name for d in domains}
        for d in domains:
            if d.parent_api_name:
                parents_map.setdefault(d.api_name.lower(), []).append(d.parent_api_name)
        for lk in links:
            lst = parents_map.setdefault(lk.source_domain_api_name.lower(), [])
            if lk.target_domain_api_name not in lst:
                lst.append(lk.target_domain_api_name)

        ordered: list[str] = []
        visited: set[str] = {start}
        queue = list(parents_map.get(start, []))
        while queue:
            curr = queue.pop(0)
            low = curr.lower()
            if low in visited:
                continue
            visited.add(low)
            ordered.append(canonical_by_low.get(low, curr))
            for nxt in parents_map.get(low, []):
                if nxt.lower() not in visited:
                    queue.append(nxt)
        if include_self:
            ordered.insert(0, canonical_by_low.get(start, api_name.strip()))
        return ordered

    # -- Palantir ActionTypes & Functions --

    def upsert_action_type(self, action_type: OntologyActionType) -> OntologyActionType:
        persisted = self.db.upsert_action_type(action_type)
        with self.db.lock:
            self._invalidate_cache()
        return persisted

    def get_action_type(self, name: str) -> OntologyActionType | None:
        return self.db.get_action_type(name)

    def list_action_types(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyActionType]:
        return self.db.list_action_types(domain=domain, document_id=document_id)

    def upsert_function(self, func: OntologyFunction) -> OntologyFunction:
        persisted = self.db.upsert_function(func)
        with self.db.lock:
            self._invalidate_cache()
        return persisted

    def get_function(self, name: str) -> OntologyFunction | None:
        return self.db.get_function(name)

    def list_functions(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
    ) -> list[OntologyFunction]:
        return self.db.list_functions(domain=domain, document_id=document_id)

    # -- Document <-> Domain Assignments --

    def set_document_domains(
        self,
        document_id: str,
        assignments: list[DocumentDomainLink],
        *,
        replace_unlocked_only: bool = True,
    ) -> list[DocumentDomainLink]:
        now = utc_now()
        with self.db.lock, self.db.conn:
            if replace_unlocked_only:
                self.db.conn.execute(
                    "DELETE FROM document_domains WHERE document_id = ? AND locked = 0",
                    (document_id,),
                )
            else:
                self.db.conn.execute(
                    "DELETE FROM document_domains WHERE document_id = ?",
                    (document_id,),
                )
            for item in assignments:
                self.db.conn.execute(
                    """
                    INSERT INTO document_domains (
                        document_id, domain_api_name, confidence, assigned_by,
                        locked, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(document_id, domain_api_name) DO UPDATE SET
                        confidence=excluded.confidence,
                        assigned_by=excluded.assigned_by,
                        locked=excluded.locked,
                        updated_at=excluded.updated_at
                    """,
                    (
                        document_id,
                        item.domain_api_name,
                        float(item.confidence),
                        item.assigned_by,
                        1 if item.locked else 0,
                        item.created_at.isoformat(),
                        now.isoformat(),
                    ),
                )
            self.relational.refresh_object_domains_for_documents_unlocked(
                self.db.conn, [document_id]
            )
            self._invalidate_cache()
        return self.get_document_domains(document_id)

    def get_document_domains(self, document_id: str) -> list[DocumentDomainLink]:
        with self.db.lock:
            rows = self.db.conn.execute(
                """
                SELECT * FROM document_domains
                WHERE document_id = ?
                ORDER BY confidence DESC, domain_api_name ASC
                """,
                (document_id,),
            ).fetchall()
        return [_row_to_document_domain(r) for r in rows]

    def list_all_document_domains(self) -> list[DocumentDomainLink]:
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM document_domains ORDER BY document_id ASC, confidence DESC"
            ).fetchall()
        return [_row_to_document_domain(r) for r in rows]

    def list_domain_document_ids(self, domain_api_name: str) -> list[str]:
        with self.db.lock:
            rows = self.db.conn.execute(
                """
                SELECT document_id FROM document_domains
                WHERE domain_api_name = ?
                ORDER BY confidence DESC, document_id ASC
                """,
                (domain_api_name,),
            ).fetchall()
        return [str(r["document_id"]) for r in rows]

    def reassign_domain_documents(self, source_domain: str, target_domain: str) -> int:
        """Move all document assignments from source_domain into target_domain."""
        now = utc_now().isoformat()
        with self.db.lock, self.db.conn:
            rows = self.db.conn.execute(
                "SELECT * FROM document_domains WHERE domain_api_name = ?",
                (source_domain,),
            ).fetchall()
            for r in rows:
                self.db.conn.execute(
                    """
                    INSERT INTO document_domains (
                        document_id, domain_api_name, confidence, assigned_by,
                        locked, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(document_id, domain_api_name) DO UPDATE SET
                        confidence=MAX(document_domains.confidence, excluded.confidence),
                        locked=MAX(document_domains.locked, excluded.locked),
                        updated_at=excluded.updated_at
                    """,
                    (
                        r["document_id"],
                        target_domain,
                        float(r["confidence"]),
                        r["assigned_by"],
                        int(r["locked"]),
                        r["created_at"],
                        now,
                    ),
                )
            self.db.conn.execute(
                "DELETE FROM document_domains WHERE domain_api_name = ?",
                (source_domain,),
            )
            moved_doc_ids = [str(r["document_id"]) for r in rows]
            if moved_doc_ids:
                self.relational.refresh_object_domains_for_documents_unlocked(
                    self.db.conn, moved_doc_ids
                )
            self._invalidate_cache()
        return len(rows)

    # -- Dynamic Link Types --

    def upsert_link_type(self, link_type: LinkTypeDefinition) -> LinkTypeDefinition:
        now = utc_now()
        updated = link_type.model_copy(
            update={
                "display_name": link_type.display_name or link_type.api_name,
                "updated_at": now,
            }
        )
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_link_types (
                    api_name, display_name, description,
                    source_object_types_json, target_object_types_json,
                    cardinality, allowed_statuses_json, domain_api_names_json,
                    source_doc_ids_json, locked, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(api_name) DO UPDATE SET
                    display_name=excluded.display_name,
                    description=excluded.description,
                    source_object_types_json=excluded.source_object_types_json,
                    target_object_types_json=excluded.target_object_types_json,
                    cardinality=excluded.cardinality,
                    allowed_statuses_json=excluded.allowed_statuses_json,
                    domain_api_names_json=excluded.domain_api_names_json,
                    source_doc_ids_json=excluded.source_doc_ids_json,
                    locked=excluded.locked,
                    version=excluded.version,
                    updated_at=excluded.updated_at
                """,
                (
                    updated.api_name,
                    updated.display_name,
                    updated.description,
                    json.dumps(updated.source_object_types, ensure_ascii=False),
                    json.dumps(updated.target_object_types, ensure_ascii=False),
                    updated.cardinality,
                    json.dumps(updated.allowed_statuses, ensure_ascii=False),
                    json.dumps(updated.domain_api_names, ensure_ascii=False),
                    json.dumps(updated.source_doc_ids, ensure_ascii=False),
                    1 if updated.locked else 0,
                    int(updated.version),
                    updated.created_at.isoformat(),
                    updated.updated_at.isoformat(),
                ),
            )
            self.relational.ensure_link_table_unlocked(self.db.conn, updated)
            self._invalidate_cache()
        return updated

    def get_link_type(self, api_name: str) -> LinkTypeDefinition | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM ontology_link_types WHERE api_name = ?",
                (api_name.strip().upper(),),
            ).fetchone()
        return _row_to_link_type(row) if row else None

    def list_link_types(
        self,
        *,
        domain: str | None = None,
        source_type: str | None = None,
        target_type: str | None = None,
    ) -> list[LinkTypeDefinition]:
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM ontology_link_types ORDER BY api_name ASC"
            ).fetchall()
        items = [_row_to_link_type(r) for r in rows]
        if domain:
            items = [lt for lt in items if domain in lt.domain_api_names]
        if source_type:
            items = [lt for lt in items if source_type in lt.source_object_types]
        if target_type:
            items = [lt for lt in items if target_type in lt.target_object_types]
        return items

    def delete_link_type(self, api_name: str) -> bool:
        with self.db.lock, self.db.conn:
            cur = self.db.conn.execute(
                "DELETE FROM ontology_link_types WHERE api_name = ?", (api_name,)
            )
            deleted = cur.rowcount > 0
            if deleted:
                self._invalidate_cache()
            return deleted

    # -- Dynamic Ontology Evolution Log & Revision Counter --

    def get_ontology_revision(self) -> int:
        raw = self.db.get_meta("ontology_revision")
        try:
            return int(raw) if raw is not None else 0
        except ValueError:
            return 0

    def bump_ontology_revision(self) -> int:
        with self.db.lock:
            rev = self.get_ontology_revision() + 1
            self.db.set_meta("ontology_revision", str(rev))
            return rev

    def record_evolution_event(self, event: OntologyEvolutionEvent) -> OntologyEvolutionEvent:
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                """
                INSERT INTO ontology_evolution_events (
                    id, schema_version, trigger, document_id, document_title,
                    domain_api_name, event_type, target_api_name, summary,
                    diff_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    int(event.schema_version),
                    event.trigger,
                    event.document_id,
                    event.document_title,
                    event.domain_api_name,
                    event.event_type,
                    event.target_api_name,
                    event.summary,
                    json.dumps(event.diff, ensure_ascii=False),
                    event.created_at.isoformat(),
                ),
            )
        return event

    def list_evolution_events(
        self,
        *,
        domain: str | None = None,
        document_id: str | None = None,
        limit: int = 50,
    ) -> list[OntologyEvolutionEvent]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain:
            clauses.append("domain_api_name = ?")
            params.append(domain)
        if document_id:
            clauses.append("document_id = ?")
            params.append(document_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self.db.lock:
            rows = self.db.conn.execute(
                f"""
                SELECT * FROM ontology_evolution_events
                {where}
                ORDER BY schema_version DESC, created_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [_row_to_evolution_event(r) for r in rows]

    # -- Entity Instances & Entity FTS5 / Vector Indexes --

    def _sync_entity_fts_unlocked(self, entity: EntityInstance) -> None:
        props_text = " ".join(f"{k} {v}" for k, v in entity.properties.items())
        self.db.conn.execute("DELETE FROM entities_fts WHERE entity_id = ?", (entity.id,))
        self.db.conn.execute(
            """
            INSERT INTO entities_fts (
                entity_id, name, entity_type, aliases, summary, properties_text
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                entity.id,
                _fts_text(f"{entity.name} {entity.canonical_key}"),
                _fts_text(entity.entity_type),
                _fts_text(" ".join(entity.aliases)),
                _fts_text(entity.summary),
                _fts_text(props_text),
            ),
        )

    def ensure_entities_fts_synced(self) -> int:
        """Lazily backfill or reconcile entities_fts against the entities table."""
        with self.db.lock, self.db.conn:
            ent_count = int(
                self.db.conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
            )
            fts_count = int(
                self.db.conn.execute("SELECT COUNT(*) FROM entities_fts").fetchone()[0]
            )
            needs_rebuild = ent_count != fts_count
            if not needs_rebuild and ent_count > 0:
                missing = self.db.conn.execute(
                    """
                    SELECT 1 FROM entities e
                    LEFT JOIN entities_fts f ON f.entity_id = e.id
                    WHERE f.entity_id IS NULL
                    LIMIT 1
                    """
                ).fetchone()
                needs_rebuild = missing is not None
            if not needs_rebuild:
                return 0
            rows = self.db.conn.execute("SELECT * FROM entities").fetchall()
            self.db.conn.execute("DELETE FROM entities_fts")
            for row in rows:
                self._sync_entity_fts_unlocked(_row_to_entity(row))
            return len(rows)

    def search_entities_fts(self, query: str, limit: int = 50) -> list[tuple[str, float]]:
        """Search entities via FTS5 BM25 with safe token quoting for punctuation & CJK."""
        if limit <= 0 or not query or not query.strip():
            return []
        fts_query = _build_entity_fts_query(query)
        if not fts_query:
            return []
        self.ensure_entities_fts_synced()
        with self.db.lock:
            try:
                rows = self.db.conn.execute(
                    """
                    SELECT entity_id,
                           bm25(entities_fts, 0.0, 5.0, 2.0, 4.0, 1.5, 2.0) AS rank
                    FROM entities_fts
                    WHERE entities_fts MATCH ?
                    ORDER BY rank ASC
                    LIMIT ?
                    """,
                    (fts_query, int(limit)),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
        if not rows:
            return []
        raw_scores = [max(1e-6, -float(r["rank"])) for r in rows]
        max_score = max(raw_scores) if raw_scores else 1.0
        return [
            (str(r["entity_id"]), score / max_score if max_score > 0 else 1.0)
            for r, score in zip(rows, raw_scores, strict=True)
        ]

    def upsert_entity_vectors(self, items: list[tuple[str, list[float]]]) -> None:
        """Persist binary float32 embedding vectors for entity instances."""
        if not items:
            return
        now = utc_now().isoformat()
        rows: list[tuple[str, int, bytes, str]] = []
        for entity_id, vec in items:
            arr = np.asarray(vec, dtype=np.float32)
            if arr.ndim != 1 or arr.size == 0:
                continue
            rows.append((entity_id, int(arr.size), arr.tobytes(), now))
        if not rows:
            return
        with self.db.lock, self.db.conn:
            self.db.conn.executemany(
                """
                INSERT INTO entity_vectors (entity_id, dim, vector, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(entity_id) DO UPDATE SET
                    dim=excluded.dim,
                    vector=excluded.vector,
                    updated_at=excluded.updated_at
                """,
                rows,
            )

    def search_entity_vectors(
        self, query_vector: list[float], limit: int = 50
    ) -> list[tuple[str, float]]:
        """Return top-(entity_id, cosine_similarity) matches sorted descending."""
        if limit <= 0 or not query_vector:
            return []
        q = np.asarray(query_vector, dtype=np.float32)
        if q.ndim != 1 or q.size == 0:
            return []
        q_norm = float(np.linalg.norm(q))
        if q_norm == 0.0:
            return []
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT entity_id, vector FROM entity_vectors WHERE dim = ?",
                (int(q.size),),
            ).fetchall()
        if not rows:
            return []
        entity_ids = [str(r["entity_id"]) for r in rows]
        matrix = np.vstack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows])
        norms = np.linalg.norm(matrix, axis=1)
        denom = np.where(norms > 0.0, norms * q_norm, 1.0)
        sims = (matrix @ q) / denom
        sims = np.where(norms > 0.0, sims, 0.0)

        top_indices = np.argsort(-sims)[:limit]
        results: list[tuple[str, float]] = []
        for idx in top_indices:
            score = float(sims[idx])
            if score > 0.0:
                results.append((entity_ids[int(idx)], score))
        return results

    def upsert_entity(self, entity: EntityInstance) -> EntityInstance:
        """Insert entity or merge aliases/properties/sources by (canonical_key, type)."""
        norm = normalize_entity_name(entity.name)
        canonical = normalize_entity_name(entity.canonical_key) if entity.canonical_key else norm
        scope = (entity.scope or "global").strip() or "global"
        now = utc_now()
        with self.db.lock, self.db.conn:
            existing_row = self.db.conn.execute(
                "SELECT * FROM entities WHERE canonical_key = ? AND entity_type = ?",
                (canonical, entity.entity_type),
            ).fetchone()

            if existing_row:
                existing = _row_to_entity(existing_row)
                merged_props = {**existing.properties, **entity.properties}
                merged = existing.model_copy(
                    update={
                        "name": existing.name or entity.name,
                        "canonical_key": canonical,
                        "scope": scope if scope != "global" else existing.scope,
                        "aliases": _merge_unique(existing.aliases, entity.aliases),
                        "properties": merged_props,
                        "summary": entity.summary or existing.summary,
                        "source_doc_ids": _merge_unique(
                            existing.source_doc_ids, entity.source_doc_ids
                        ),
                        "source_chunk_ids": _merge_unique(
                            existing.source_chunk_ids, entity.source_chunk_ids
                        ),
                        "updated_at": now,
                    }
                )
                self.db.conn.execute(
                    """
                    UPDATE entities SET
                        name = ?,
                        normalized_name = ?,
                        scope = ?,
                        aliases_json = ?,
                        properties_json = ?,
                        summary = ?,
                        source_doc_ids_json = ?,
                        source_chunk_ids_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        merged.name,
                        normalize_entity_name(merged.name),
                        merged.scope,
                        json.dumps(merged.aliases, ensure_ascii=False),
                        json.dumps(merged.properties, ensure_ascii=False),
                        merged.summary,
                        json.dumps(merged.source_doc_ids, ensure_ascii=False),
                        json.dumps(merged.source_chunk_ids, ensure_ascii=False),
                        merged.updated_at.isoformat(),
                        merged.id,
                    ),
                )
                self._sync_entity_fts_unlocked(merged)
                self.relational.upsert_object_row_unlocked(self.db.conn, merged)
                self._invalidate_cache()
                return merged

            to_insert = entity.model_copy(
                update={
                    "id": entity.id or str(uuid.uuid4()),
                    "canonical_key": canonical,
                    "scope": scope,
                    "updated_at": now,
                }
            )
            self.db.conn.execute(
                """
                INSERT INTO entities (
                    id, name, normalized_name, canonical_key, scope, entity_type, aliases_json,
                    properties_json, summary, source_doc_ids_json, source_chunk_ids_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    to_insert.id,
                    to_insert.name,
                    norm,
                    canonical,
                    scope,
                    to_insert.entity_type,
                    json.dumps(to_insert.aliases, ensure_ascii=False),
                    json.dumps(to_insert.properties, ensure_ascii=False),
                    to_insert.summary,
                    json.dumps(to_insert.source_doc_ids, ensure_ascii=False),
                    json.dumps(to_insert.source_chunk_ids, ensure_ascii=False),
                    to_insert.created_at.isoformat(),
                    to_insert.updated_at.isoformat(),
                ),
            )
            self._sync_entity_fts_unlocked(to_insert)
            self.relational.upsert_object_row_unlocked(self.db.conn, to_insert)
            self._invalidate_cache()
            return to_insert

    def get_entity(self, entity_id: str) -> EntityInstance | None:
        with self.db.lock:
            row = self.db.conn.execute(
                "SELECT * FROM entities WHERE id = ?", (entity_id,)
            ).fetchone()
        return _row_to_entity(row) if row else None

    def get_entity_by_canonical_key(
        self, canonical_key: str, entity_type: str | None = None
    ) -> EntityInstance | None:
        key = normalize_entity_name(canonical_key)
        with self.db.lock:
            if entity_type:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE canonical_key = ? AND entity_type = ?",
                    (key, entity_type),
                ).fetchone()
            else:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE canonical_key = ? "
                    "ORDER BY updated_at DESC LIMIT 1",
                    (key,),
                ).fetchone()
        return _row_to_entity(row) if row else None

    def get_entity_by_name(
        self, name: str, entity_type: str | None = None
    ) -> EntityInstance | None:
        norm = normalize_entity_name(name)
        with self.db.lock:
            if entity_type:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE (canonical_key = ? OR normalized_name = ?) "
                    "AND entity_type = ? ORDER BY updated_at DESC LIMIT 1",
                    (norm, norm, entity_type),
                ).fetchone()
            else:
                row = self.db.conn.execute(
                    "SELECT * FROM entities WHERE canonical_key = ? OR normalized_name = ? "
                    "ORDER BY updated_at DESC LIMIT 1",
                    (norm, norm),
                ).fetchone()
        return _row_to_entity(row) if row else None

    def list_entities(
        self, entity_type: str | None = None, *, scope: str | None = None
    ) -> list[EntityInstance]:
        clauses: list[str] = []
        params: list[object] = []
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type)
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        sql = "SELECT * FROM entities"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY name ASC"
        with self.db.lock:
            rows = self.db.conn.execute(sql, tuple(params)).fetchall()
        return [_row_to_entity(r) for r in rows]

    def update_entity(
        self,
        entity_id: str,
        *,
        name: str | None = None,
        entity_type: str | None = None,
        aliases: list[str] | None = None,
        properties: dict[str, Any] | None = None,
        summary: str | None = None,
    ) -> EntityInstance | None:
        """Update fields on an entity by ID; raises ValueError on duplicate canonical+type."""
        with self.db.lock, self.db.conn:
            row = self.db.conn.execute(
                "SELECT * FROM entities WHERE id = ?", (entity_id,)
            ).fetchone()
            if row is None:
                return None
            existing = _row_to_entity(row)
            new_name = existing.name if name is None else name.strip()
            if not new_name:
                raise ValueError("Entity name must not be empty")
            new_type = (
                existing.entity_type
                if entity_type is None
                else (entity_type.strip() or existing.entity_type)
            )
            new_norm = normalize_entity_name(new_name)
            old_norm = normalize_entity_name(existing.name)
            new_canonical = (
                new_norm if existing.canonical_key == old_norm else existing.canonical_key
            )
            new_aliases = existing.aliases if aliases is None else list(aliases)
            new_props = existing.properties if properties is None else dict(properties)
            new_summary = existing.summary if summary is None else summary
            updated_at = utc_now()
            try:
                self.db.conn.execute(
                    """
                    UPDATE entities SET
                        name = ?,
                        normalized_name = ?,
                        canonical_key = ?,
                        entity_type = ?,
                        aliases_json = ?,
                        properties_json = ?,
                        summary = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_name,
                        new_norm,
                        new_canonical,
                        new_type,
                        json.dumps(new_aliases, ensure_ascii=False),
                        json.dumps(new_props, ensure_ascii=False),
                        new_summary,
                        updated_at.isoformat(),
                        entity_id,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(
                    f"Entity {new_name!r} of type {new_type!r} already exists"
                ) from exc
            updated_entity = existing.model_copy(
                update={
                    "name": new_name,
                    "canonical_key": new_canonical,
                    "entity_type": new_type,
                    "aliases": new_aliases,
                    "properties": new_props,
                    "summary": new_summary,
                    "updated_at": updated_at,
                }
            )
            self._sync_entity_fts_unlocked(updated_entity)
            if new_type != existing.entity_type:
                self.relational.delete_object_row_unlocked(
                    self.db.conn, entity_id, entity_type=existing.entity_type
                )
            self.relational.upsert_object_row_unlocked(self.db.conn, updated_entity)
            if new_type != existing.entity_type:
                self.relational.refresh_links_for_entity_unlocked(self.db.conn, entity_id)
            self._invalidate_cache()
            return updated_entity

    def delete_entity(self, entity_id: str) -> bool:
        with self.db.lock, self.db.conn:
            self.db.conn.execute("DELETE FROM entities_fts WHERE entity_id = ?", (entity_id,))
            cur = self.db.conn.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
            deleted = cur.rowcount > 0
            if deleted:
                self.relational.refresh_all_row_counts_unlocked(self.db.conn)
                self._invalidate_cache()
        return deleted

    def delete_entities_by_scope(self, scope: str) -> int:
        """Delete all entities belonging to a repository scope (cascades links)."""
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                "DELETE FROM entities_fts WHERE entity_id IN "
                "(SELECT id FROM entities WHERE scope = ?)",
                (scope,),
            )
            cur = self.db.conn.execute("DELETE FROM entities WHERE scope = ?", (scope,))
            deleted = cur.rowcount
            if deleted:
                self.relational.refresh_all_row_counts_unlocked(self.db.conn)
                self._invalidate_cache()
        return deleted

    # -- Multi-Period Property Fact Ledger & SQL Pushdown --

    def _prepare_property_fact(self, fact: PropertyFact) -> PropertyFact:
        prop_key = fact.property_key.strip()
        norm_key = normalize_property_key(fact.normalized_key or prop_key)
        metric = (
            fact.canonical_metric.strip().lower()
            if fact.canonical_metric and fact.canonical_metric.strip()
            else (_infer_canonical_metric(prop_key) or _infer_canonical_metric(norm_key))
        )
        raw_val: Any
        if fact.value is not None:
            raw_val = fact.value
        elif fact.text_value != "":
            raw_val = fact.text_value
        elif fact.num_value is not None:
            raw_val = fact.num_value
        else:
            raw_val = None

        if fact.text_value != "":
            text_val = fact.text_value
        elif raw_val is None:
            text_val = ""
        elif isinstance(raw_val, (dict, list)):
            text_val = json.dumps(raw_val, ensure_ascii=False)
        else:
            text_val = str(raw_val)

        if fact.num_value is not None:
            num_val: float | None = float(fact.num_value)
            unit_val = fact.unit
        else:
            parsed_num, parsed_unit = _parse_fact_numeric(raw_val)
            num_val = parsed_num
            unit_val = fact.unit or parsed_unit

        source_doc_id = _derive_source_doc_id(
            fact.source_doc_id, fact.source_chunk_id or None
        )
        return fact.model_copy(
            update={
                "id": fact.id or str(uuid.uuid4()),
                "property_key": prop_key,
                "normalized_key": norm_key,
                "canonical_metric": metric,
                "value": raw_val,
                "text_value": text_val,
                "num_value": num_val,
                "unit": unit_val,
                "effective_period": fact.effective_period.strip(),
                "as_of": fact.as_of.strip(),
                "source_doc_id": source_doc_id,
            }
        )

    def _rematerialize_entity_properties_unlocked(
        self,
        entity_id: str,
        *,
        retracted_norm_keys: set[str] | None = None,
    ) -> dict[str, Any]:
        ent_row = self.db.conn.execute(
            "SELECT * FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        if ent_row is None:
            return {}
        entity = _row_to_entity(ent_row)
        fact_rows = self.db.conn.execute(
            "SELECT * FROM entity_property_facts WHERE entity_id = ?",
            (entity_id,),
        ).fetchall()
        facts = [_row_to_property_fact(r) for r in fact_rows]
        facts.sort(
            key=lambda f: (
                f.effective_period,
                f.as_of,
                f.created_at.isoformat(),
                f.confidence,
            )
        )

        materialized: dict[str, Any] = {}
        norm_to_display: dict[str, str] = {}
        keep_manual = (len(entity.source_doc_ids) == 0) or any(
            f.source_doc_id == "manual" for f in facts
        )
        excluded_norms = retracted_norm_keys or set()
        if keep_manual:
            for k, v in entity.properties.items():
                nk = normalize_property_key(k)
                if nk and nk not in excluded_norms:
                    materialized[k] = v
                    norm_to_display[nk] = k

        for fact in facts:
            prev_key = norm_to_display.get(fact.normalized_key)
            if prev_key and prev_key != fact.property_key:
                materialized.pop(prev_key, None)
            materialized[fact.property_key] = fact.value
            norm_to_display[fact.normalized_key] = fact.property_key

        now_dt = utc_now()
        self.db.conn.execute(
            "UPDATE entities SET properties_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(materialized, ensure_ascii=False), now_dt.isoformat(), entity_id),
        )
        updated_entity = entity.model_copy(
            update={"properties": materialized, "updated_at": now_dt}
        )
        self._sync_entity_fts_unlocked(updated_entity)
        self.relational.upsert_object_row_unlocked(self.db.conn, updated_entity)
        return materialized

    def rematerialize_entity_properties(self, entity_id: str) -> dict[str, Any]:
        """Re-aggregate surviving property facts for entity_id so newest period/timestamp wins."""
        with self.db.lock, self.db.conn:
            materialized = self._rematerialize_entity_properties_unlocked(entity_id)
            self._invalidate_cache()
        return materialized

    def record_property_facts(
        self, facts: list[PropertyFact], *, rematerialize: bool = True
    ) -> int:
        """Upsert property facts deduplicated by (entity_id, normalized_key, doc, period)."""
        if not facts:
            return 0
        dedup_map: dict[tuple[str, str, str, str], PropertyFact] = {}
        for raw_fact in facts:
            prepared = self._prepare_property_fact(raw_fact)
            if not prepared.entity_id or not prepared.normalized_key:
                continue
            dedup_key = (
                prepared.entity_id,
                prepared.normalized_key,
                prepared.source_doc_id,
                prepared.effective_period,
            )
            prev = dedup_map.get(dedup_key)
            if prev is None or (
                prepared.as_of,
                prepared.created_at.isoformat(),
                prepared.confidence,
            ) >= (
                prev.as_of,
                prev.created_at.isoformat(),
                prev.confidence,
            ):
                dedup_map[dedup_key] = prepared

        if not dedup_map:
            return 0

        affected_entities: list[str] = []
        seen_entities: set[str] = set()
        with self.db.lock, self.db.conn:
            for dedup_key, item in dedup_map.items():
                ent_id, norm_key, src_doc, period = dedup_key
                existing_rows = self.db.conn.execute(
                    """
                    SELECT id FROM entity_property_facts
                    WHERE entity_id = ?
                      AND normalized_key = ?
                      AND source_doc_id = ?
                      AND effective_period = ?
                    """,
                    (ent_id, norm_key, src_doc, period),
                ).fetchall()
                target_id = item.id
                if existing_rows:
                    existing_ids = [str(r["id"]) for r in existing_rows]
                    target_id = item.id if item.id in existing_ids else existing_ids[0]
                    extra_ids = [eid for eid in existing_ids if eid != target_id]
                    if extra_ids:
                        placeholders = ",".join("?" for _ in extra_ids)
                        self.db.conn.execute(
                            f"DELETE FROM entity_property_facts WHERE id IN ({placeholders})",
                            tuple(extra_ids),
                        )
                self.db.conn.execute(
                    """
                    INSERT INTO entity_property_facts (
                        id, entity_id, property_key, normalized_key, canonical_metric,
                        raw_value_json, text_value, num_value, unit,
                        effective_period, as_of, confidence,
                        source_doc_id, source_chunk_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        entity_id=excluded.entity_id,
                        property_key=excluded.property_key,
                        normalized_key=excluded.normalized_key,
                        canonical_metric=excluded.canonical_metric,
                        raw_value_json=excluded.raw_value_json,
                        text_value=excluded.text_value,
                        num_value=excluded.num_value,
                        unit=excluded.unit,
                        effective_period=excluded.effective_period,
                        as_of=excluded.as_of,
                        confidence=excluded.confidence,
                        source_doc_id=excluded.source_doc_id,
                        source_chunk_id=excluded.source_chunk_id,
                        created_at=excluded.created_at
                    """,
                    (
                        target_id,
                        item.entity_id,
                        item.property_key,
                        item.normalized_key,
                        item.canonical_metric,
                        json.dumps(item.value, ensure_ascii=False),
                        item.text_value,
                        item.num_value,
                        item.unit,
                        item.effective_period,
                        item.as_of,
                        float(item.confidence),
                        item.source_doc_id,
                        item.source_chunk_id,
                        item.created_at.isoformat(),
                    ),
                )
                if ent_id not in seen_entities:
                    seen_entities.add(ent_id)
                    affected_entities.append(ent_id)

            if rematerialize:
                for eid in affected_entities:
                    self._rematerialize_entity_properties_unlocked(eid)
            self._invalidate_cache()
        return len(dedup_map)

    def list_property_facts(
        self,
        *,
        entity_id: str | None = None,
        property_key: str | None = None,
        canonical_metric: str | None = None,
        source_doc_id: str | None = None,
        effective_period: str | None = None,
    ) -> list[PropertyFact]:
        """List property facts filtered by entity/key/metric/doc/period chronologically."""
        clauses: list[str] = []
        params: list[Any] = []
        if entity_id is not None and entity_id != "":
            clauses.append("entity_id = ?")
            params.append(entity_id)
        if property_key is not None and property_key.strip():
            norm_key = normalize_property_key(property_key)
            clauses.append("(normalized_key = ? OR property_key = ?)")
            params.extend([norm_key, property_key.strip()])
        if canonical_metric is not None and canonical_metric.strip():
            clauses.append("canonical_metric = ?")
            params.append(canonical_metric.strip().lower())
        if source_doc_id is not None and source_doc_id != "":
            clauses.append("source_doc_id = ?")
            params.append(source_doc_id)
        if effective_period is not None and effective_period != "":
            clauses.append("effective_period = ?")
            params.append(effective_period)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.lock:
            rows = self.db.conn.execute(
                f"""
                SELECT * FROM entity_property_facts
                {where_sql}
                ORDER BY CASE WHEN effective_period = '' THEN 1 ELSE 0 END ASC,
                         effective_period ASC, as_of ASC, created_at ASC, confidence ASC
                """,
                tuple(params),
            ).fetchall()
        return [_row_to_property_fact(r) for r in rows]

    def query_entity_ids_by_fact_sql(
        self,
        *,
        normalized_key: str | None = None,
        canonical_metric: str | None = None,
        op: str = "eq",
        num_value: float | None = None,
        num_value_hi: float | None = None,
        text_value: str | None = None,
        effective_period: str | None = None,
    ) -> set[str]:
        """Push down numeric/text/existence predicates against indexed entity_property_facts."""
        clauses: list[str] = []
        params: list[Any] = []

        norm_k = normalize_property_key(normalized_key) if normalized_key else ""
        metric_k = canonical_metric.strip().lower() if canonical_metric else ""
        if norm_k and metric_k:
            clauses.append("(normalized_key = ? OR canonical_metric = ?)")
            params.extend([norm_k, metric_k])
        elif norm_k:
            clauses.append("normalized_key = ?")
            params.append(norm_k)
        elif metric_k:
            clauses.append("canonical_metric = ?")
            params.append(metric_k)

        if effective_period is not None and effective_period != "":
            clauses.append("effective_period = ?")
            params.append(effective_period)

        op_norm = op.strip().lower()
        if op_norm in {"=", "==", "eq"}:
            if num_value is not None:
                clauses.append("num_value = ?")
                params.append(float(num_value))
            elif text_value is not None:
                clauses.append("LOWER(text_value) = ?")
                params.append(text_value.strip().lower())
            else:
                return set()
        elif op_norm in {"!=", "<>", "neq", "ne"}:
            if num_value is not None:
                clauses.append("(num_value IS NOT NULL AND num_value != ?)")
                params.append(float(num_value))
            elif text_value is not None:
                clauses.append("LOWER(text_value) != ?")
                params.append(text_value.strip().lower())
            else:
                return set()
        elif op_norm in {">", "gt"}:
            if num_value is None:
                return set()
            clauses.append("num_value > ?")
            params.append(float(num_value))
        elif op_norm in {">=", "gte"}:
            if num_value is None:
                return set()
            clauses.append("num_value >= ?")
            params.append(float(num_value))
        elif op_norm in {"<", "lt"}:
            if num_value is None:
                return set()
            clauses.append("num_value < ?")
            params.append(float(num_value))
        elif op_norm in {"<=", "lte"}:
            if num_value is None:
                return set()
            clauses.append("num_value <= ?")
            params.append(float(num_value))
        elif op_norm == "between":
            if num_value is None or num_value_hi is None:
                return set()
            lo, hi = float(num_value), float(num_value_hi)
            if lo > hi:
                lo, hi = hi, lo
            clauses.append("num_value BETWEEN ? AND ?")
            params.extend([lo, hi])
        elif op_norm in {"contains", "starts_with"}:
            needle = (
                text_value
                if text_value is not None
                else (str(num_value) if num_value is not None else "")
            )
            if not needle:
                return set()
            escaped = (
                needle.lower()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            pattern = f"%{escaped}%" if op_norm == "contains" else f"{escaped}%"
            clauses.append("LOWER(text_value) LIKE ? ESCAPE '\\'")
            params.append(pattern)
        elif op_norm == "exists":
            clauses.append("(text_value != '' OR num_value IS NOT NULL)")
        else:
            raise ValueError(f"Unsupported fact SQL operator: {op!r}")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT DISTINCT entity_id FROM entity_property_facts {where_sql}",
                tuple(params),
            ).fetchall()
        return {str(r["entity_id"]) for r in rows}

    # -- Relation Links --

    def add_link(self, link: RelationLink) -> RelationLink:
        """Add or update a directed typed link between two existing entities."""
        derived_doc_id = _derive_source_doc_id(link.source_doc_id, link.evidence_chunk_id)
        with self.db.lock, self.db.conn:
            existing = self.db.conn.execute(
                """
                SELECT * FROM entity_links
                WHERE source_entity_id = ? AND relation_type = ? AND target_entity_id = ?
                """,
                (link.source_entity_id, link.relation_type, link.target_entity_id),
            ).fetchone()

            if existing:
                prev = _row_to_link(existing)
                merged_props = {**prev.properties, **link.properties}
                new_weight = max(prev.weight, link.weight)
                new_evidence = link.evidence_chunk_id or prev.evidence_chunk_id
                new_source_doc_id = (
                    derived_doc_id
                    or prev.source_doc_id
                    or _derive_source_doc_id("", new_evidence)
                )
                new_status = (
                    link.status
                    if (link.status and link.status != "active")
                    else (prev.status or link.status or "active")
                )
                new_condition = link.condition or prev.condition
                new_excerpt = link.evidence_excerpt or prev.evidence_excerpt
                self.db.conn.execute(
                    """
                    UPDATE entity_links
                    SET status = ?, condition = ?, evidence_excerpt = ?,
                        properties_json = ?, weight = ?, source_doc_id = ?, evidence_chunk_id = ?
                    WHERE id = ?
                    """,
                    (
                        new_status,
                        new_condition,
                        new_excerpt,
                        json.dumps(merged_props, ensure_ascii=False),
                        new_weight,
                        new_source_doc_id,
                        new_evidence,
                        prev.id,
                    ),
                )
                updated_link = prev.model_copy(
                    update={
                        "status": new_status,
                        "condition": new_condition,
                        "evidence_excerpt": new_excerpt,
                        "properties": merged_props,
                        "weight": new_weight,
                        "source_doc_id": new_source_doc_id,
                        "evidence_chunk_id": new_evidence,
                    }
                )
                self.relational.upsert_link_row_unlocked(self.db.conn, updated_link)
                self._invalidate_cache()
                return updated_link

            to_insert = link.model_copy(
                update={
                    "id": link.id or str(uuid.uuid4()),
                    "source_doc_id": derived_doc_id,
                }
            )
            self.db.conn.execute(
                """
                INSERT INTO entity_links (
                    id, source_entity_id, relation_type, target_entity_id,
                    status, condition, evidence_excerpt,
                    properties_json, weight, source_doc_id, evidence_chunk_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    to_insert.id,
                    to_insert.source_entity_id,
                    to_insert.relation_type,
                    to_insert.target_entity_id,
                    to_insert.status or "active",
                    to_insert.condition or "",
                    to_insert.evidence_excerpt or "",
                    json.dumps(to_insert.properties, ensure_ascii=False),
                    to_insert.weight,
                    to_insert.source_doc_id,
                    to_insert.evidence_chunk_id,
                    to_insert.created_at.isoformat(),
                ),
            )
            self.relational.upsert_link_row_unlocked(self.db.conn, to_insert)
            self._invalidate_cache()
            return to_insert

    # -- Ontology Rules & Constraints --

    def replace_document_rules(
        self, document_id: str, rules: list[OntologyRule]
    ) -> list[OntologyRule]:
        """Atomically replace all extracted rules for a document."""
        stored: list[OntologyRule] = []
        with self.db.lock, self.db.conn:
            self.db.conn.execute("DELETE FROM ontology_rules WHERE document_id = ?", (document_id,))
            for rule in rules:
                item = rule.model_copy(
                    update={"id": rule.id or str(uuid.uuid4()), "document_id": document_id}
                )
                self.db.conn.execute(
                    """
                    INSERT INTO ontology_rules (
                        id, document_id, name, rule_type, modality, status,
                        condition, action, subject_entities_json,
                        evidence_chunk_id, evidence_excerpt, confidence, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        item.document_id,
                        item.name,
                        item.rule_type,
                        item.modality,
                        item.status,
                        item.condition,
                        item.action,
                        json.dumps(item.subject_entities, ensure_ascii=False),
                        item.evidence_chunk_id,
                        item.evidence_excerpt,
                        item.confidence,
                        item.created_at.isoformat(),
                    ),
                )
                stored.append(item)
        return stored

    def list_rules(
        self, document_id: str | None = None, *, status: str | None = None
    ) -> list[OntologyRule]:
        clauses: list[str] = []
        params: list[Any] = []
        if document_id:
            clauses.append("document_id = ?")
            params.append(document_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT * FROM ontology_rules {where} ORDER BY created_at ASC",
                tuple(params),
            ).fetchall()
        return [_row_to_rule(r) for r in rows]

    def replace_document_constraints(
        self, document_id: str, constraints: list[OntologyConstraint]
    ) -> list[OntologyConstraint]:
        """Atomically replace all extracted constraints for a document."""
        stored: list[OntologyConstraint] = []
        with self.db.lock, self.db.conn:
            self.db.conn.execute(
                "DELETE FROM ontology_constraints WHERE document_id = ?", (document_id,)
            )
            for cons in constraints:
                item = cons.model_copy(
                    update={"id": cons.id or str(uuid.uuid4()), "document_id": document_id}
                )
                self.db.conn.execute(
                    """
                    INSERT INTO ontology_constraints (
                        id, document_id, name, constraint_type, target_entity,
                        target_property, operator, value, expression,
                        severity, status, evidence_chunk_id, evidence_excerpt,
                        confidence, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        item.document_id,
                        item.name,
                        item.constraint_type,
                        item.target_entity,
                        item.target_property,
                        item.operator,
                        item.value,
                        item.expression,
                        item.severity,
                        item.status,
                        item.evidence_chunk_id,
                        item.evidence_excerpt,
                        item.confidence,
                        item.created_at.isoformat(),
                    ),
                )
                stored.append(item)
        return stored

    def list_constraints(
        self, document_id: str | None = None, *, severity: str | None = None
    ) -> list[OntologyConstraint]:
        clauses: list[str] = []
        params: list[Any] = []
        if document_id:
            clauses.append("document_id = ?")
            params.append(document_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.lock:
            rows = self.db.conn.execute(
                f"SELECT * FROM ontology_constraints {where} ORDER BY created_at ASC",
                tuple(params),
            ).fetchall()
        return [_row_to_constraint(r) for r in rows]

    def save_constraint_evaluations(
        self,
        ontology_revision: int,
        checks: list[tuple[str, ConstraintCheckResult]],
    ) -> None:
        """Persist evaluated constraint check results keyed by ontology_revision."""
        now = utc_now().isoformat()
        rev = int(ontology_revision)
        with self.db.lock, self.db.conn:
            self.db.conn.execute("DELETE FROM constraint_evaluations")
            if not checks:
                return
            cons_doc_rows = self.db.conn.execute(
                "SELECT id, document_id FROM ontology_constraints"
            ).fetchall()
            cons_doc_map = {str(r["id"]): str(r["document_id"]) for r in cons_doc_rows}
            rows: list[tuple[Any, ...]] = []
            for first_str, chk in checks:
                if chk.constraint_id not in cons_doc_map:
                    continue
                doc_id = (
                    cons_doc_map[chk.constraint_id]
                    if (not first_str or first_str == chk.constraint_id)
                    else first_str
                )
                rows.append(
                    (
                        chk.constraint_id,
                        doc_id,
                        rev,
                        chk.status,
                        chk.actual_value,
                        chk.margin,
                        chk.margin_display,
                        chk.headroom_pct,
                        chk.matched_entity,
                        chk.matched_property,
                        chk.explanation,
                        now,
                    )
                )
            if rows:
                self.db.conn.executemany(
                    """
                    INSERT INTO constraint_evaluations (
                        constraint_id, document_id, ontology_revision, status,
                        actual_value, margin, margin_display, headroom_pct,
                        matched_entity, matched_property, explanation, evaluated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(constraint_id) DO UPDATE SET
                        document_id=excluded.document_id,
                        ontology_revision=excluded.ontology_revision,
                        status=excluded.status,
                        actual_value=excluded.actual_value,
                        margin=excluded.margin,
                        margin_display=excluded.margin_display,
                        headroom_pct=excluded.headroom_pct,
                        matched_entity=excluded.matched_entity,
                        matched_property=excluded.matched_property,
                        explanation=excluded.explanation,
                        evaluated_at=excluded.evaluated_at
                    """,
                    rows,
                )

    def get_cached_constraint_evaluations(
        self, ontology_revision: int
    ) -> dict[str, ConstraintCheckResult] | None:
        """Return cached constraint check results when matching ontology_revision, else None."""
        rev = int(ontology_revision)
        with self.db.lock:
            rows = self.db.conn.execute(
                """
                SELECT
                    ce.constraint_id,
                    ce.status,
                    ce.actual_value,
                    ce.margin,
                    ce.margin_display,
                    ce.headroom_pct,
                    ce.matched_entity,
                    ce.matched_property,
                    ce.explanation,
                    oc.name AS constraint_name,
                    oc.constraint_type AS constraint_type,
                    oc.severity AS severity,
                    oc.target_entity AS target_entity,
                    oc.target_property AS target_property,
                    oc.operator AS operator,
                    oc.value AS expected_value,
                    oc.evidence_excerpt AS evidence_excerpt
                FROM constraint_evaluations ce
                JOIN ontology_constraints oc ON oc.id = ce.constraint_id
                WHERE ce.ontology_revision = ?
                """,
                (rev,),
            ).fetchall()
            if not rows:
                return None
            total_row = self.db.conn.execute(
                "SELECT COUNT(*) AS cnt FROM ontology_constraints"
            ).fetchone()
            total_constraints = int(total_row["cnt"]) if total_row else 0
            if len(rows) < total_constraints:
                return None
        return {
            str(r["constraint_id"]): ConstraintCheckResult(
                constraint_id=str(r["constraint_id"]),
                constraint_name=str(r["constraint_name"]),
                constraint_type=str(r["constraint_type"]),
                severity=str(r["severity"]),
                target_entity=str(r["target_entity"]),
                matched_entity=str(r["matched_entity"]),
                target_property=str(r["target_property"]),
                matched_property=str(r["matched_property"]),
                operator=str(r["operator"]),
                expected_value=str(r["expected_value"]),
                actual_value=str(r["actual_value"]),
                status=str(r["status"]),
                margin=float(r["margin"]) if r["margin"] is not None else None,
                margin_display=str(r["margin_display"]),
                headroom_pct=(
                    float(r["headroom_pct"]) if r["headroom_pct"] is not None else None
                ),
                explanation=str(r["explanation"]),
                evidence_excerpt=str(r["evidence_excerpt"]),
            )
            for r in rows
        }

    def delete_link(self, link_id: str) -> bool:
        with self.db.lock, self.db.conn:
            cur = self.db.conn.execute("DELETE FROM entity_links WHERE id = ?", (link_id,))
            deleted = cur.rowcount > 0
            if deleted:
                self.relational.refresh_all_row_counts_unlocked(self.db.conn)
                self._invalidate_cache()
        return deleted

    def list_links(self, entity_id: str | None = None) -> list[RelationLink]:
        with self.db.lock:
            if entity_id:
                rows = self.db.conn.execute(
                    """
                    SELECT * FROM entity_links
                    WHERE source_entity_id = ? OR target_entity_id = ?
                    ORDER BY created_at ASC
                    """,
                    (entity_id, entity_id),
                ).fetchall()
            else:
                rows = self.db.conn.execute(
                    "SELECT * FROM entity_links ORDER BY created_at ASC"
                ).fetchall()
        return [_row_to_link(r) for r in rows]

    # -- Graph Queries --

    def build_networkx_graph(self) -> nx.MultiDiGraph:
        """Return the cached ontology instance graph as a NetworkX MultiDiGraph."""
        with self.db.lock:
            graph, _, _ = self._ensure_graph_cache()
            return graph

    def get_neighbors(
        self, entity_id: str, depth: int = 1
    ) -> tuple[list[EntityInstance], list[RelationLink]]:
        """Traverse both outgoing and incoming edges up to ``depth`` hops."""
        if depth < 1:
            depth = 1
        with self.db.lock:
            graph, undirected, _ = self._ensure_graph_cache()
            if entity_id not in graph:
                return [], []

            lengths = nx.single_source_shortest_path_length(undirected, entity_id, cutoff=depth)
            neighbor_ids = set(lengths.keys())

            entities = [
                graph.nodes[nid]["entity"]
                for nid in neighbor_ids
                if nid != entity_id and "entity" in graph.nodes[nid]
            ]
            links: list[RelationLink] = []
            for u, v, data in graph.edges(data=True):
                if u in neighbor_ids and v in neighbor_ids and "link" in data:
                    links.append(data["link"])
        return entities, links

    def find_matching_entities(self, query: str, limit: int = 10) -> list[EntityInstance]:
        """Match entities against query by name, canonical_key, alias, summary, or properties."""
        q_lower = query.strip().lower()
        if not q_lower:
            return []
        q_terms = [t for t in q_lower.split() if len(t) >= 2] or [q_lower]

        with self.db.lock:
            _, _, cached_entities = self._ensure_graph_cache()

        scored: list[tuple[float, EntityInstance]] = []
        for entity in cached_entities:
            name_lower = entity.name.lower()
            canonical_lower = entity.canonical_key.lower()
            aliases_lower = [a.lower() for a in entity.aliases]
            props_str = " ".join(f"{k} {v}" for k, v in entity.properties.items()).lower()
            summary_lower = entity.summary.lower()

            score = 0.0
            if name_lower == q_lower or canonical_lower == q_lower:
                score += 5.0
            elif len(name_lower) >= 2 and name_lower in q_lower:
                score += 3.5
            elif len(q_lower) >= 2 and (q_lower in name_lower or q_lower in canonical_lower):
                score += 3.0

            for alias in aliases_lower:
                if alias and (alias in q_lower or q_lower in alias):
                    score += 2.0
                    break

            for term in q_terms:
                if term in name_lower or term in canonical_lower:
                    score += 1.5
                elif term in props_str:
                    score += 0.8
                elif term in summary_lower:
                    score += 0.5

            if score > 0.0:
                scored.append((score, entity))

        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [entity for _, entity in scored[:limit]]

    def remove_document_references(self, doc_id: str) -> dict[str, int]:
        """Retract facts, links, and entity provenance for doc_id; GC orphans and rematerialize."""
        chunk_like = f"{doc_id}:chunk:%"
        chunk_prefix = f"{doc_id}:chunk:"
        deleted_entities = 0
        updated_entities = 0

        with self.db.lock, self.db.conn:
            retracted_rows = self.db.conn.execute(
                """
                SELECT entity_id, normalized_key
                FROM entity_property_facts
                WHERE source_doc_id = ? OR source_chunk_id LIKE ?
                """,
                (doc_id, chunk_like),
            ).fetchall()
            retracted_keys_by_entity: dict[str, set[str]] = {}
            for rr in retracted_rows:
                retracted_keys_by_entity.setdefault(str(rr["entity_id"]), set()).add(
                    str(rr["normalized_key"])
                )

            cur_facts = self.db.conn.execute(
                "DELETE FROM entity_property_facts "
                "WHERE source_doc_id = ? OR source_chunk_id LIKE ?",
                (doc_id, chunk_like),
            )
            deleted_facts = cur_facts.rowcount

            cur_links = self.db.conn.execute(
                "DELETE FROM entity_links WHERE source_doc_id = ? OR evidence_chunk_id LIKE ?",
                (doc_id, chunk_like),
            )
            deleted_links = cur_links.rowcount

            handled_entities: set[str] = set()
            rows = self.db.conn.execute("SELECT * FROM entities").fetchall()
            for row in rows:
                ent_id = str(row["id"])
                doc_ids: list[str] = json.loads(row["source_doc_ids_json"])
                chunk_ids: list[str] = json.loads(row["source_chunk_ids_json"])
                has_doc = doc_id in doc_ids
                has_chunk = any(c.startswith(chunk_prefix) for c in chunk_ids)
                if not has_doc and not has_chunk:
                    continue

                handled_entities.add(ent_id)
                updated_docs = [d for d in doc_ids if d != doc_id]
                updated_chunks = [c for c in chunk_ids if not c.startswith(chunk_prefix)]

                if not updated_docs:
                    incident_links_row = self.db.conn.execute(
                        """
                        SELECT COUNT(*) AS cnt FROM entity_links
                        WHERE source_entity_id = ? OR target_entity_id = ?
                        """,
                        (ent_id, ent_id),
                    ).fetchone()
                    deleted_links += int(incident_links_row["cnt"]) if incident_links_row else 0
                    self.db.conn.execute(
                        "DELETE FROM entities_fts WHERE entity_id = ?", (ent_id,)
                    )
                    self.db.conn.execute("DELETE FROM entities WHERE id = ?", (ent_id,))
                    deleted_entities += 1
                else:
                    self.db.conn.execute(
                        """
                        UPDATE entities
                        SET source_doc_ids_json = ?, source_chunk_ids_json = ?
                        WHERE id = ?
                        """,
                        (
                            json.dumps(updated_docs, ensure_ascii=False),
                            json.dumps(updated_chunks, ensure_ascii=False),
                            ent_id,
                        ),
                    )
                    self._rematerialize_entity_properties_unlocked(
                        ent_id,
                        retracted_norm_keys=retracted_keys_by_entity.get(ent_id),
                    )
                    updated_entities += 1

            for ent_id, retracted_keys in retracted_keys_by_entity.items():
                if ent_id in handled_entities:
                    continue
                exists = self.db.conn.execute(
                    "SELECT 1 FROM entities WHERE id = ?", (ent_id,)
                ).fetchone()
                if exists is not None:
                    self._rematerialize_entity_properties_unlocked(
                        ent_id,
                        retracted_norm_keys=retracted_keys,
                    )
                    updated_entities += 1

            iface_cleanup = self.db._cleanup_interfaces_for_document_unlocked(doc_id)
            vt_cleanup = self.db._cleanup_value_types_for_document_unlocked(doc_id)
            act_cleanup = self.db._cleanup_action_types_for_document_unlocked(doc_id)
            fn_cleanup = self.db._cleanup_functions_for_document_unlocked(doc_id)
            dl_cleanup = self.db._cleanup_domain_links_for_document_unlocked(doc_id)

            if deleted_links or deleted_entities or updated_entities:
                self.relational.refresh_all_row_counts_unlocked(self.db.conn)

            if (
                deleted_facts
                or deleted_links
                or deleted_entities
                or updated_entities
                or iface_cleanup["deleted"]
                or iface_cleanup["updated"]
                or vt_cleanup["deleted"]
                or vt_cleanup["updated"]
                or act_cleanup["deleted"]
                or act_cleanup["updated"]
                or fn_cleanup["deleted"]
                or fn_cleanup["updated"]
                or dl_cleanup["deleted"]
                or dl_cleanup["updated"]
            ):
                self._invalidate_cache()

        stats: dict[str, int] = {
            "deleted_facts": deleted_facts,
            "deleted_links": deleted_links,
            "deleted_entities": deleted_entities,
            "updated_entities": updated_entities,
            "deleted_interfaces": iface_cleanup["deleted"],
            "updated_interfaces": iface_cleanup["updated"],
            "deleted_value_types": vt_cleanup["deleted"],
            "updated_value_types": vt_cleanup["updated"],
        }
        if (
            act_cleanup["deleted"]
            or act_cleanup["updated"]
            or fn_cleanup["deleted"]
            or fn_cleanup["updated"]
        ):
            stats["deleted_action_types"] = act_cleanup["deleted"]
            stats["updated_action_types"] = act_cleanup["updated"]
            stats["deleted_functions"] = fn_cleanup["deleted"]
            stats["updated_functions"] = fn_cleanup["updated"]
        return stats

    def export_graph_dict(self, scope: str | None = None) -> dict[str, Any]:
        """Export ontology schema, entities, and links as a JSON-serializable snapshot dict."""
        types = self.list_types()
        entities = self.list_entities(scope=scope)
        ent_ids = {e.id for e in entities}
        all_links = self.list_links()
        links = (
            [
                lk
                for lk in all_links
                if lk.source_entity_id in ent_ids or lk.target_entity_id in ent_ids
            ]
            if scope
            else all_links
        )
        return {
            "exported_at": utc_now().isoformat(),
            "scope": scope or "all",
            "counts": {
                "types": len(types),
                "entities": len(entities),
                "links": len(links),
            },
            "types": [t.model_dump(mode="json") for t in types],
            "entities": [e.model_dump(mode="json") for e in entities],
            "links": [lk.model_dump(mode="json") for lk in links],
        }

    def raw_count(self, table: str) -> int:
        allowed_tables = {
            "documents",
            "chunks",
            "entities",
            "entity_links",
            "ontology_types",
            "ontology_interfaces",
            "ontology_value_types",
            "entity_property_facts",
            "entities_fts",
            "entity_vectors",
            "constraint_evaluations",
            "ontology_rules",
            "ontology_constraints",
            "ontology_domains",
            "ontology_domain_links",
            "document_domains",
            "ontology_link_types",
            "ontology_object_tables",
            "ontology_link_tables",
            "ontology_action_types",
            "ontology_functions",
            "ontology_evolution_events",
        }
        if table not in allowed_tables:
            raise ValueError(f"Unsupported table: {table}")
        with self.db.lock:
            row = self.db.conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
        return int(row["cnt"]) if row else 0

    def as_dict(self) -> dict[str, Any]:
        with self.db.lock:
            return {
                "types": len(self.list_types()),
                "entities": len(self.list_entities()),
                "links": len(self.list_links()),
            }
