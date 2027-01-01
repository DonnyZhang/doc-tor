"""LinkML paired-package importer (`schema.linkml.yaml` + `data.yaml`).

Validates and idempotently merges external LinkML YAML definitions synced from Google Drive
into ``OntologyGraphStore``.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any

import yaml
from pydantic import BaseModel, Field

from doc_tor.models.document import Document, DocumentFormat
from doc_tor.models.ontology import (
    BusinessDomain,
    DocumentDomainLink,
    DomainLink,
    EntityInstance,
    LinkStatus,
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
    ValueTypeOption,
)
from doc_tor.ontology.linkml import validate_linkml_schema
from doc_tor.storage.graph import (
    OntologyGraphStore,
    normalize_entity_name,
    normalize_property_key,
)

FORBIDDEN_DOMAIN_NAMES: frozenset[str] = frozenset(
    {
        "gdrive",
        "drive",
        "drive_sync",
        "google_drive",
        "google-drive",
        "google_drive_rest",
        "x_post",
        "x-post",
        "x_article",
        "x-article",
        "wechat",
        "wechat_article",
        "wechat-article",
        "weixin",
        "shared",
        "inbox",
        "imported",
        "sync",
        "file",
        "web",
        "markdown",
        "text",
        "auto",
        "general",
        "document",
        "unknown",
        "pdf",
        "md",
        "txt",
        "html",
        "docx",
        "url",
        "upload",
    }
)

_HELPER_CLASS_NAMES: frozenset[str] = frozenset(
    {
        "Dataset",
        "KnowledgeGraph",
        "DocumentContainer",
        "DocumentOntologyModel",
        "OntologyEntity",
        "StatefulRelation",
        "StatefulLink",
        "OntologyRule",
        "OntologyConstraint",
        "NamedEntity",
    }
)

_ENTITY_META_SLOTS: frozenset[str] = frozenset(
    {
        "id",
        "primary_key",
        "primary_key_value",
        "type",
        "entity_type",
        "object_type",
        "class",
        "name",
        "title",
        "display_name",
        "aliases",
        "summary",
        "source_document_id",
        "source_doc_id",
        "source_doc_ids",
        "properties",
        "property_facts",
        "canonical_key",
        "scope",
        "created_at",
        "updated_at",
        "domain",
        "domains",
    }
)

_RANGE_TO_VALUE_TYPE: dict[str, str] = {
    "string": "string",
    "integer": "integer",
    "float": "float",
    "double": "float",
    "decimal": "float",
    "boolean": "boolean",
    "date": "date",
    "datetime": "datetime",
    "date_or_datetime": "datetime",
    "time": "time",
    "uri": "string",
    "uriorcurie": "string",
    "curie": "string",
    "ncname": "string",
    "objectidentifier": "string",
    "nodeidentifier": "string",
}

_VALID_LINK_STATUSES: frozenset[str] = frozenset(s.value for s in LinkStatus)

_VALID_RULE_MODALITIES: frozenset[str] = frozenset(
    {"must", "must_not", "should", "may", "if_then", "state_transition"}
)
_MODALITY_SYNONYMS: dict[str, str] = {
    "must not": "must_not",
    "must-not": "must_not",
    "mustnot": "must_not",
    "shall_not": "must_not",
    "shall not": "must_not",
    "forbidden": "must_not",
    "prohibited": "must_not",
    "shall": "must",
    "required": "must",
    "if-then": "if_then",
    "if then": "if_then",
    "state-transition": "state_transition",
    "state transition": "state_transition",
}

_VALID_RULE_STATUSES: frozenset[str] = frozenset(
    {"active", "conditional", "deprecated", "draft", "planned"}
)

_VALID_CONSTRAINT_OPERATORS: frozenset[str] = frozenset(
    {
        "<=",
        ">=",
        "<",
        ">",
        "==",
        "between",
        "within",
        "unique",
        "required",
        "in",
        "forbidden",
    }
)
_OPERATOR_SYNONYMS: dict[str, str] = {
    "=": "==",
    "eq": "==",
    "equals": "==",
    "lte": "<=",
    "le": "<=",
    "max": "<=",
    "gte": ">=",
    "ge": ">=",
    "min": ">=",
    "lt": "<",
    "gt": ">",
    "prohibited": "forbidden",
    "not_in": "forbidden",
    "not in": "forbidden",
}

_VALID_CONSTRAINT_SEVERITIES: frozenset[str] = frozenset({"hard", "soft", "warning"})
_SEVERITY_SYNONYMS: dict[str, str] = {
    "critical": "hard",
    "error": "hard",
    "mandatory": "hard",
    "info": "warning",
    "warn": "warning",
    "advisory": "soft",
}


class LinkMLImportError(ValueError):
    """Raised when a LinkML paired package fails YAML parsing or schema validation."""


class LinkMLImportResult(BaseModel):
    """Structured summary returned after importing a LinkML schema + data package."""

    document_id: str
    schema_id: str
    schema_name: str
    domains: list[str] = Field(default_factory=list)
    domains_created: int = 0
    domain_links_upserted: int = 0
    object_types_upserted: int = 0
    interfaces_upserted: int = 0
    value_types_upserted: int = 0
    link_types_upserted: int = 0
    action_types_upserted: int = 0
    functions_upserted: int = 0
    entities_upserted: int = 0
    entities_merged: int = 0
    property_facts_recorded: int = 0
    links_upserted: int = 0
    rules_upserted: int = 0
    constraints_upserted: int = 0
    object_tables_synced: int = 0
    link_tables_synced: int = 0
    ontology_revision: int = 0
    validation_warnings: list[str] = Field(default_factory=list)
    event_ids: list[str] = Field(default_factory=list)


def _sanitize_yaml_value(val: Any) -> Any:
    """Convert YAML-native types (e.g., date/datetime) into JSON-serializable primitives."""
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, dict):
        return {str(k): _sanitize_yaml_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_sanitize_yaml_value(v) for v in val]
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    return str(val)


def _is_non_empty_value(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, bool):
        return True
    if isinstance(val, (int, float)):
        return True
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, (list, dict, tuple, set)):
        return len(val) > 0
    return True


def _is_scalar_value(val: Any) -> bool:
    if isinstance(val, bool):
        return True
    if isinstance(val, (int, float)):
        return True
    if isinstance(val, str):
        return bool(val.strip())
    return False


def _to_optional_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str) and val.strip():
        try:
            return float(val.strip())
        except ValueError:
            return None
    return None


def _clamp_confidence(val: Any, default: float = 0.85) -> float:
    parsed = _to_optional_float(val)
    if parsed is None:
        return default
    return max(0.0, min(1.0, parsed))


def _merge_unique(existing: list[str], additions: list[str]) -> list[str]:
    seen = set(existing)
    merged = list(existing)
    for item in additions:
        if item and item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


def _merge_aliases(existing: list[str], additions: list[str], canonical_name: str) -> list[str]:
    canon_norm = normalize_entity_name(canonical_name)
    seen_norms: set[str] = {canon_norm} if canon_norm else set()
    merged: list[str] = []
    for raw in [*existing, *additions]:
        cleaned = unicodedata.normalize("NFKC", str(raw or "")).strip()
        if not cleaned:
            continue
        norm = normalize_entity_name(cleaned)
        if norm and norm not in seen_norms:
            seen_norms.add(norm)
            merged.append(cleaned)
    return merged


def _dedup_warnings(warnings: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for w in warnings:
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    return out


_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

_ZH_DOMAIN_SEGMENT_GLOSSARY: tuple[tuple[str, str], ...] = (
    ("自主智能体软件工厂", "autonomous_ai_software_factory"),
    ("智能体工程平台", "ai_agent_engineering_platform"),
    ("企业架构", "enterprise_architecture"),
    ("系统架构", "system_architecture"),
    ("软件架构", "software_architecture"),
    ("技术架构", "technical_architecture"),
    ("数据架构", "data_architecture"),
    ("本体工程", "ontology_engineering"),
    ("本体建模", "ontology_modeling"),
    ("开发者工具", "developer_tooling"),
    ("知识图谱", "knowledge_graph"),
    ("图数据库", "graph_database"),
    ("关系型数据库", "relational_database"),
    ("向量数据库", "vector_database"),
    ("时序数据库", "timeseries_database"),
    ("分布式存储", "distributed_storage"),
    ("存储技术", "storage_technology"),
    ("大数据", "big_data"),
    ("数据治理", "data_governance"),
    ("数据工程", "data_engineering"),
    ("数据仓库", "data_warehouse"),
    ("数据湖", "data_lake"),
    ("数据库", "database"),
    ("人工智能", "artificial_intelligence"),
    ("大语言模型", "llm"),
    ("机器学习", "machine_learning"),
    ("深度学习", "deep_learning"),
    ("智能体", "ai_agent"),
    ("软件工程", "software_engineering"),
    ("云计算", "cloud_computing"),
    ("云原生", "cloud_native"),
    ("网络安全", "cybersecurity"),
    ("信息安全", "information_security"),
    ("区块链", "blockchain"),
    ("物联网", "iot"),
    ("嵌入式", "embedded_systems"),
    ("操作系统", "operating_system"),
    ("中间件", "middleware"),
    ("微服务", "microservices"),
    ("信息技术", "it_technology"),
    ("金融监管", "financial_regulation"),
    ("银行监管", "banking_regulation"),
    ("金融财报", "financial_reporting"),
    ("供应链", "supply_chain"),
    ("医疗健康", "healthcare"),
    ("生物医药", "biopharma"),
    ("新能源", "clean_energy"),
    ("半导体", "semiconductor"),
    ("智能制造", "smart_manufacturing"),
    ("企业治理", "enterprise_governance"),
    ("合规风控", "compliance_risk"),
    ("法律合规", "legal_compliance"),
    ("本体", "ontology"),
    ("架构", "architecture"),
    ("治理", "governance"),
    ("工程", "engineering"),
    ("平台", "platform"),
    ("技术", "technology"),
    ("存储", "storage"),
    ("计算", "computing"),
    ("网络", "network"),
    ("安全", "security"),
    ("运维", "operations"),
    ("监控", "observability"),
    ("数据", "data"),
    ("服务", "service"),
    ("金融", "finance"),
    ("合规", "compliance"),
)


def _has_cjk(text: str) -> bool:
    return bool(_CJK_CHAR_RE.search(text or ""))


def _normalize_domain_slug(raw: str) -> str:
    """将业务域名称（支持英文、纯中文或中英混合）规范化为可读且稳定的 snake_case 标识。"""
    cleaned = unicodedata.normalize("NFKC", str(raw or "")).strip()
    if not cleaned:
        return ""
    if not _has_cjk(cleaned):
        return re.sub(r"[^a-z0-9]+", "_", cleaned.lower()).strip("_")[:64]

    # 对包含中文的业务域分段，先按长词优先替换常见领域术语，再合并英文缩写/数字
    work = cleaned
    for zh_term, en_token in _ZH_DOMAIN_SEGMENT_GLOSSARY:
        if zh_term in work:
            work = work.replace(zh_term, f" {en_token} ")
    remaining_cjk = _CJK_CHAR_RE.findall(work)
    ascii_tokens = re.findall(r"[A-Za-z0-9]+", work)
    if ascii_tokens:
        dedup: list[str] = []
        for tok in ascii_tokens:
            low = tok.lower()
            if low and (not dedup or dedup[-1] != low):
                dedup.append(low)
        slug = "_".join(dedup)
        slug = re.sub(r"[^a-z0-9]+", "_", slug).strip("_")
        if slug:
            if len(remaining_cjk) >= 2:
                from doc_tor.ontology.evolution import _build_clean_domain_slug

                tail = _build_clean_domain_slug("".join(remaining_cjk))
                if tail and tail != "general":
                    slug = f"{slug}_{tail}"
            if slug[0].isdigit():
                slug = f"domain_{slug}"
            return slug[:64]

    # 未命中词典的纯中文段回退至确定性无哈希音节编码
    from doc_tor.ontology.evolution import _build_clean_domain_slug

    fallback = _build_clean_domain_slug(cleaned)
    return "" if fallback == "general" else fallback[:64]


def _split_bilingual_domain_label(text: str) -> tuple[str, str] | None:
    """识别形如 'English Domain Name / 中文业务域名' 或 'Database / 数据库' 的双语单域标签。"""
    if "/" not in text:
        return None
    if re.search(r"(?:->|=>|::|——|—|>)", text):
        return None
    parts = [p.strip() for p in text.split("/") if p.strip()]
    if len(parts) != 2:
        return None
    left, right = parts
    left_cjk = _has_cjk(left)
    right_cjk = _has_cjk(right)
    if left_cjk == right_cjk:
        return None
    # 若含中文的一侧本身带连字符多级路径，则视为多级路径而非双语单域标签
    if ("-" in left and left_cjk) or ("-" in right and right_cjk):
        return None
    ascii_side = left if not left_cjk else right
    if not re.findall(r"[A-Za-z0-9]+", ascii_side):
        return None
    return ascii_side, text.strip()


def _split_domain_hierarchy_segments(
    raw_text: str,
    *,
    explicit_path: bool = False,
) -> list[tuple[str, str]]:
    """将业务域字符串拆分为有序层级列表 ``[(slug_source, display_name), ...]``。"""
    cleaned = unicodedata.normalize("NFKC", str(raw_text or "")).strip()
    if not cleaned:
        return []

    # 1. 优先识别双语单域标签（如 'AI Agent Platform / 智能体工程平台'、'Database / 数据库'）
    bilingual = _split_bilingual_domain_label(cleaned)
    if bilingual is not None and not explicit_path:
        return [bilingual]

    # 2. 明确层级分隔符：->, =>, >, ::, ——, —
    if re.search(r"(?:->|=>|::|——|—|>)", cleaned):
        raw_parts = [
            p.strip()
            for p in re.split(r"\s*(?:->|=>|::|——|—|>)\s*", cleaned)
            if p.strip()
        ]
        if len(raw_parts) >= 2:
            return [(p, p) for p in raw_parts]

    # 3. 连字符多级路径优先于 '/'（避免破坏 'IT技术-DevOps-CI/CD-流水线' 或
    #    'IT技术-大数据-OLAP/OLTP-存储引擎' 中段内斜杠术语）；
    #    纯英文连字符如 'Banking-Regulation' 保持单域
    if "-" in cleaned and (explicit_path or " - " in cleaned or _has_cjk(cleaned)):
        raw_parts = [p.strip() for p in cleaned.split("-") if p.strip()]
        if len(raw_parts) >= 2:
            return [(p, p) for p in raw_parts]

    # 4. 斜杠多级路径（非双语单域标签且非连字符中文层级时）
    if "/" in cleaned:
        raw_parts = [p.strip() for p in cleaned.split("/") if p.strip()]
        if len(raw_parts) >= 2:
            return [(p, p) for p in raw_parts]

    return [(cleaned, cleaned)]


def _is_forbidden_domain(raw: str, slug: str) -> bool:
    raw_low = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    return (not slug) or (raw_low in FORBIDDEN_DOMAIN_NAMES) or (slug in FORBIDDEN_DOMAIN_NAMES)


def _normalize_relation_type(raw: Any) -> str:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip()
    if not text:
        return "RELATES_TO"
    if text.isascii():
        slug = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()
        return slug or "RELATES_TO"
    slug = re.sub(r"[\s\-]+", "_", text).strip("_").upper()
    return slug or "RELATES_TO"


def _normalize_snake_label(raw: Any, default: str) -> str:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    if not text:
        return default
    slug = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return slug or default


def _normalize_link_status(raw: Any) -> tuple[str, str | None]:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    if not text:
        return LinkStatus.ACTIVE.value, None
    if text in _VALID_LINK_STATUSES:
        return text, None
    return (
        LinkStatus.ACTIVE.value,
        f"Unknown LinkStatus {raw!r} normalized to '{LinkStatus.ACTIVE.value}'.",
    )


def _normalize_rule_modality(raw: Any) -> tuple[str, str | None]:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    if not text:
        return "must", None
    if text in _VALID_RULE_MODALITIES:
        return text, None
    if text in _MODALITY_SYNONYMS:
        mapped = _MODALITY_SYNONYMS[text]
        return mapped, f"Rule modality {raw!r} normalized to '{mapped}'."
    return "must", f"Unknown rule modality {raw!r} normalized to 'must'."


def _normalize_rule_status(raw: Any) -> tuple[str, str | None]:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    if not text:
        return "active", None
    if text in _VALID_RULE_STATUSES:
        return text, None
    return "active", f"Unknown status {raw!r} normalized to 'active'."


def _normalize_constraint_operator(raw: Any) -> tuple[str, str | None]:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    if not text:
        return "", None
    if text in _VALID_CONSTRAINT_OPERATORS:
        return text, None
    if text in _OPERATOR_SYNONYMS:
        mapped = _OPERATOR_SYNONYMS[text]
        return mapped, f"Constraint operator {raw!r} normalized to '{mapped}'."
    return "", f"Unknown constraint operator {raw!r} normalized to ''."


def _normalize_constraint_severity(raw: Any) -> tuple[str, str | None]:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    if not text:
        return "hard", None
    if text in _VALID_CONSTRAINT_SEVERITIES:
        return text, None
    if text in _SEVERITY_SYNONYMS:
        mapped = _SEVERITY_SYNONYMS[text]
        return mapped, f"Constraint severity {raw!r} normalized to '{mapped}'."
    return "hard", f"Unknown constraint severity {raw!r} normalized to 'hard'."


def _extract_unit_from_defs(slot_def: dict[str, Any], usage_def: dict[str, Any]) -> str:
    for container in (usage_def, slot_def):
        ann = container.get("annotations")
        if isinstance(ann, dict):
            for key in ("unit", "display_unit"):
                val = ann.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        unit_obj = container.get("unit")
        if isinstance(unit_obj, str) and unit_obj.strip():
            return unit_obj.strip()
        if isinstance(unit_obj, dict):
            for key in ("ucum_code", "symbol", "abbreviation", "descriptive_name"):
                val = unit_obj.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return ""


def _extract_enum_values(enum_def: Any) -> list[str]:
    if not isinstance(enum_def, dict):
        return []
    pv = enum_def.get("permissible_values")
    if isinstance(pv, dict):
        return [str(k).strip() for k in pv if str(k).strip()]
    if isinstance(pv, list):
        return [str(v).strip() for v in pv if str(v).strip()]
    return []


def _parse_domain_entries(raw: Any) -> list[dict[str, Any]]:
    """Coerce flexible domain declarations (list/dict/str/paths) into normalized dicts."""
    if raw is None:
        return []
    entries: list[dict[str, Any]] = []

    def _from_dict(d: dict[str, Any], fallback_key: str = "") -> dict[str, Any] | None:
        path_val = str(
            d.get("path") or d.get("hierarchy_path") or d.get("domain_path") or ""
        ).strip()
        raw_name = str(d.get("api_name") or d.get("name") or fallback_key or "").strip()
        if not raw_name and not path_val:
            return None
        raw_api_path = d.get("api_path") or d.get("path_api_names")
        api_path: list[str] = (
            [str(x).strip() for x in raw_api_path if str(x or "").strip()]
            if isinstance(raw_api_path, list)
            else []
        )
        raw_links = d.get("related_domains") or d.get("links") or d.get("domain_links") or []
        raw_subs = d.get("sub_domains") or d.get("children") or []
        return {
            "raw_name": raw_name,
            "path": path_val,
            "api_path": api_path,
            "parent": str(d.get("parent_api_name") or d.get("parent") or "").strip(),
            "display_name": str(d.get("display_name") or "").strip(),
            "description": str(d.get("description") or "").strip(),
            "keywords": d.get("keywords") or [],
            "confidence": d.get("confidence"),
            "related_domains": raw_links if isinstance(raw_links, list) else [],
            "sub_domains": raw_subs if isinstance(raw_subs, list) else [],
        }

    if isinstance(raw, str):
        for part in re.split(r"[,;；]+", raw):
            cleaned = part.strip()
            if cleaned:
                entries.append({"raw_name": cleaned})
    elif isinstance(raw, dict):
        if any(k in raw for k in ("api_name", "name", "path", "hierarchy_path", "domain_path")):
            parsed = _from_dict(raw)
            if parsed is not None:
                entries.append(parsed)
        else:
            for k, v in raw.items():
                if isinstance(v, dict):
                    parsed = _from_dict(v, fallback_key=str(k).strip())
                    if parsed is not None:
                        entries.append(parsed)
                else:
                    entries.append({"raw_name": str(k).strip(), "display_name": str(v or "")})
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned:
                    entries.append({"raw_name": cleaned})
            elif isinstance(item, dict):
                parsed = _from_dict(item)
                if parsed is not None:
                    entries.append(parsed)
    return entries


def _extract_entity_type(ent: dict[str, Any]) -> str:
    for key in ("entity_type", "object_type", "type", "class"):
        val = ent.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "Concept"


def _extract_entity_name(ent: dict[str, Any]) -> str:
    for key in ("name", "title", "display_name"):
        val = ent.get(key)
        if isinstance(val, str) and val.strip():
            return unicodedata.normalize("NFKC", val).strip()
    return ""


def _extract_data_entities(data_dict: dict[str, Any]) -> Any:
    for key in ("entities", "objects", "object_instances"):
        val = data_dict.get(key)
        if val is not None and not (isinstance(val, list) and len(val) == 0):
            return val
    return data_dict.get("entities")


def _extract_data_links(data_dict: dict[str, Any]) -> Any:
    for key in ("stateful_links", "links", "link_instances"):
        val = data_dict.get(key)
        if val is not None and not (isinstance(val, list) and len(val) == 0):
            return val
    return data_dict.get("stateful_links")


def _extract_link_endpoints(lk: dict[str, Any]) -> tuple[str, str]:
    src = str(
        lk.get("source_entity")
        or lk.get("source_object")
        or lk.get("source")
        or lk.get("source_entity_id")
        or lk.get("source_object_id")
        or lk.get("from")
        or ""
    ).strip()
    tgt = str(
        lk.get("target_entity")
        or lk.get("target_object")
        or lk.get("target")
        or lk.get("target_entity_id")
        or lk.get("target_object_id")
        or lk.get("to")
        or ""
    ).strip()
    return src, tgt


def _extract_string_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        cleaned = raw.strip()
        return [cleaned] if cleaned else []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x or "").strip()]
    return []


def _extract_examples(slot_def: dict[str, Any], usage_def: dict[str, Any]) -> list[str]:
    """Extract LinkML slot example values from either string lists or `{value: ...}` mappings."""
    for container in (usage_def, slot_def):
        raw = container.get("examples")
        if not isinstance(raw, list) or not raw:
            continue
        out: list[str] = []
        for item in raw:
            if isinstance(item, dict):
                val = item.get("value")
                if val is not None and str(val).strip():
                    text = str(val).strip()
                    if text not in out:
                        out.append(text)
            elif item is not None and str(item).strip():
                text = str(item).strip()
                if text not in out:
                    out.append(text)
        if out:
            return out
    return []


def _normalize_constraint_dedup_value(operator: str, raw_value: str) -> str:
    """Normalize numeric/enum constraint values so `9.88` matches `9.88%` during deduplication."""
    cleaned = unicodedata.normalize("NFKC", str(raw_value or "")).strip()
    if not cleaned:
        return ""
    if operator in {">=", "<=", ">", "<", "=="}:
        num_candidate = cleaned.rstrip("%").strip()
        try:
            return f"{float(num_candidate):g}"
        except ValueError:
            return cleaned.lower()
    if operator == "in":
        parts = [p.strip().lower() for p in cleaned.split(",") if p.strip()]
        return ",".join(sorted(set(parts)))
    return cleaned.lower()


def _format_rule_condition_text(raw: Any) -> str:
    """Extract readable description or expression text from a LinkML rule pre/post/else clause."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        for key in ("description", "expression", "title"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        slot_conds = raw.get("slot_conditions")
        if isinstance(slot_conds, dict) and slot_conds:
            parts: list[str] = []
            for sk, sv in slot_conds.items():
                if isinstance(sv, dict):
                    desc = str(sv.get("description") or "").strip()
                    parts.append(f"{sk}: {desc}" if desc else f"{sk}={_sanitize_yaml_value(sv)}")
                else:
                    parts.append(f"{sk}={sv}")
            return "; ".join(parts)
        return str(_sanitize_yaml_value(raw))
    if isinstance(raw, list):
        return "; ".join(filter(None, (_format_rule_condition_text(x) for x in raw)))
    return str(raw).strip()


def extract_schema_enums(schema_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse LinkML `enums` mapping into structured dicts with permissible value descriptions."""
    enums_dict = schema_dict.get("enums")
    if not isinstance(enums_dict, dict):
        return []
    result: list[dict[str, Any]] = []
    for enum_name, enum_def in enums_dict.items():
        name_str = str(enum_name).strip()
        if not name_str:
            continue
        def_map = enum_def if isinstance(enum_def, dict) else {}
        desc = str(def_map.get("description") or def_map.get("title") or "").strip()
        pv = def_map.get("permissible_values")
        values: list[dict[str, Any]] = []
        if isinstance(pv, dict):
            for val_key, val_def in pv.items():
                text = str(val_key).strip()
                if not text:
                    continue
                vmap = val_def if isinstance(val_def, dict) else {}
                values.append(
                    {
                        "text": text,
                        "description": str(
                            vmap.get("description") or vmap.get("title") or ""
                        ).strip(),
                        "meaning": str(vmap.get("meaning") or "").strip(),
                    }
                )
        elif isinstance(pv, list):
            for item in pv:
                text = str(item).strip()
                if text:
                    values.append({"text": text, "description": "", "meaning": ""})
        result.append(
            {
                "name": name_str,
                "description": desc,
                "values": values,
            }
        )
    return result


def _infer_rule_modality_from_text(text: str) -> str:
    low = (text or "").lower()
    forbid_tokens = (
        "禁止",
        "不得",
        "严禁",
        "不允许",
        "不可",
        "must not",
        "forbidden",
        "prohibited",
    )
    if any(tok in low for tok in forbid_tokens):
        return "must_not"
    if any(tok in low for tok in ("应当", "建议", "宜", "should")):
        return "should"
    if any(tok in low for tok in ("若", "如果", "当", "if ")) and any(
        tok in low for tok in ("则", "那么", "then")
    ):
        return "if_then"
    return "must"


def extract_schema_rules(schema_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract structured rules & invariants declared inside LinkML schema YAML."""
    rules_out: list[dict[str, Any]] = []

    def _from_rule_dict(
        r: dict[str, Any],
        *,
        class_name: str,
        fallback_title: str = "",
        source: str,
    ) -> dict[str, Any]:
        r_ann = r.get("annotations") if isinstance(r.get("annotations"), dict) else {}
        pre_txt = _format_rule_condition_text(r.get("preconditions"))
        post_txt = _format_rule_condition_text(r.get("postconditions"))
        else_txt = _format_rule_condition_text(r.get("elseconditions"))
        desc = str(r.get("description") or "").strip()
        title = str(
            r.get("title") or r.get("name") or r.get("id") or fallback_title or ""
        ).strip()
        if not title:
            title = (desc or post_txt or pre_txt)[:80].strip()
        explicit_modality = str(
            r.get("modality") or r_ann.get("modality") or r_ann.get("deontic") or ""
        ).strip()
        modality = (
            explicit_modality
            if explicit_modality
            else _infer_rule_modality_from_text(desc or post_txt)
        )
        status = str(r.get("status") or r_ann.get("status") or "active").strip()
        rule_type = str(r.get("rule_type") or r_ann.get("rule_type") or "business_rule").strip()
        evidence = str(
            r.get("evidence_excerpt") or r.get("evidence") or r_ann.get("evidence_excerpt") or ""
        ).strip()
        expr_raw = r.get("expression")
        expression = (
            str(expr_raw).strip()
            if isinstance(expr_raw, (str, int, float))
            else (
                str(expr_raw.get("expression") or "").strip()
                if isinstance(expr_raw, dict)
                else ""
            )
        )
        subjects = _extract_string_list(r.get("subject_entities") or r.get("subjects"))
        if class_name and class_name not in subjects:
            subjects.append(class_name)
        return {
            "class_name": class_name,
            "subject_entities": subjects,
            "title": title,
            "description": desc,
            "expression": expression,
            "preconditions": pre_txt or str(r.get("condition") or "").strip(),
            "postconditions": post_txt or str(r.get("action") or "").strip() or desc,
            "elseconditions": else_txt,
            "modality": modality,
            "status": status,
            "rule_type": rule_type,
            "evidence_excerpt": evidence,
            "source": source,
        }

    # 1. Top-level schema_dict["rules"] (list or dict)
    top_rules = schema_dict.get("rules")
    if isinstance(top_rules, list):
        for r in top_rules:
            if isinstance(r, dict):
                rules_out.append(_from_rule_dict(r, class_name="", source="schema_rules"))
    elif isinstance(top_rules, dict):
        for r_key, r_val in top_rules.items():
            if isinstance(r_val, dict):
                rules_out.append(
                    _from_rule_dict(
                        r_val,
                        class_name="",
                        fallback_title=str(r_key).strip(),
                        source="schema_rules",
                    )
                )
            elif isinstance(r_val, str) and r_val.strip():
                rules_out.append(
                    {
                        "class_name": "",
                        "title": str(r_key).strip(),
                        "description": r_val.strip(),
                        "expression": "",
                        "preconditions": "",
                        "postconditions": r_val.strip(),
                        "elseconditions": "",
                        "modality": "must",
                        "status": "active",
                        "rule_type": "business_rule",
                        "evidence_excerpt": "",
                        "source": "schema_rules",
                    }
                )

    # 2. Class-level classes[*].rules and classes[*].invariants
    classes = schema_dict.get("classes")
    if isinstance(classes, dict):
        for cls_name, cls_def in classes.items():
            if not isinstance(cls_def, dict):
                continue
            cls_key = str(cls_name).strip()
            cls_rules = cls_def.get("rules")
            if isinstance(cls_rules, list):
                for r in cls_rules:
                    if isinstance(r, dict):
                        rules_out.append(
                            _from_rule_dict(r, class_name=cls_key, source="class_rules")
                        )
            elif isinstance(cls_rules, dict):
                for r_key, r_val in cls_rules.items():
                    if isinstance(r_val, dict):
                        rules_out.append(
                            _from_rule_dict(
                                r_val,
                                class_name=cls_key,
                                fallback_title=str(r_key).strip(),
                                source="class_rules",
                            )
                        )
            invariants = cls_def.get("invariants")
            if isinstance(invariants, list):
                for inv in invariants:
                    if isinstance(inv, dict):
                        rules_out.append(
                            _from_rule_dict(inv, class_name=cls_key, source="class_invariants")
                        )
                    elif isinstance(inv, str) and inv.strip():
                        text = inv.strip()
                        rules_out.append(
                            {
                                "class_name": cls_key,
                                "title": f"{cls_key} invariant",
                                "description": text,
                                "expression": text,
                                "preconditions": "",
                                "postconditions": text,
                                "elseconditions": "",
                                "modality": "must",
                                "status": "active",
                                "rule_type": "invariant",
                                "evidence_excerpt": "",
                                "source": "class_invariants",
                            }
                        )
            elif isinstance(invariants, dict):
                for inv_key, inv_val in invariants.items():
                    if isinstance(inv_val, dict):
                        rules_out.append(
                            _from_rule_dict(
                                inv_val,
                                class_name=cls_key,
                                fallback_title=str(inv_key).strip(),
                                source="class_invariants",
                            )
                        )
                    elif isinstance(inv_val, str) and inv_val.strip():
                        text = inv_val.strip()
                        rules_out.append(
                            {
                                "class_name": cls_key,
                                "title": str(inv_key).strip(),
                                "description": text,
                                "expression": text,
                                "preconditions": "",
                                "postconditions": text,
                                "elseconditions": "",
                                "modality": "must",
                                "status": "active",
                                "rule_type": "invariant",
                                "evidence_excerpt": "",
                                "source": "class_invariants",
                            }
                        )

    # 3. Top-level annotations.ontology_rules / annotations.rules (compat with external Agent YAMLs)
    ann = schema_dict.get("annotations")
    if isinstance(ann, dict):
        for ann_key in ("ontology_rules", "rules"):
            ann_rules = ann.get(ann_key)
            if isinstance(ann_rules, list):
                for r in ann_rules:
                    if isinstance(r, dict):
                        rules_out.append(
                            _from_rule_dict(r, class_name="", source=f"annotations.{ann_key}")
                        )
                    elif isinstance(r, str) and r.strip():
                        text = r.strip()
                        rules_out.append(
                            {
                                "class_name": "",
                                "subject_entities": [],
                                "title": text[:80],
                                "description": text,
                                "expression": "",
                                "preconditions": "",
                                "postconditions": text,
                                "elseconditions": "",
                                "modality": _infer_rule_modality_from_text(text),
                                "status": "active",
                                "rule_type": "business_rule",
                                "evidence_excerpt": "",
                                "source": f"annotations.{ann_key}",
                            }
                        )
            elif isinstance(ann_rules, dict):
                for rk, rv in ann_rules.items():
                    if isinstance(rv, dict):
                        rules_out.append(
                            _from_rule_dict(
                                rv,
                                class_name="",
                                fallback_title=str(rk).strip(),
                                source=f"annotations.{ann_key}",
                            )
                        )
                    elif isinstance(rv, str) and rv.strip():
                        text = rv.strip()
                        rules_out.append(
                            {
                                "class_name": "",
                                "subject_entities": [],
                                "title": str(rk).strip(),
                                "description": text,
                                "expression": "",
                                "preconditions": "",
                                "postconditions": text,
                                "elseconditions": "",
                                "modality": _infer_rule_modality_from_text(text),
                                "status": "active",
                                "rule_type": "business_rule",
                                "evidence_excerpt": "",
                                "source": f"annotations.{ann_key}",
                            }
                        )

    return rules_out


def _collect_schema_slot_defs(
    cls_name: str,
    classes_dict: dict[str, Any],
    slots_dict: dict[str, Any],
) -> tuple[list[str], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Walk `is_a` and `mixins` chains (keeping abstract base domain classes, skipping helpers)."""
    chain: list[dict[str, Any]] = []
    visited: set[str] = set()

    def _collect_ancestors(target: str) -> None:
        if not target or target in visited:
            return
        cdef = classes_dict.get(target)
        if not isinstance(cdef, dict):
            return
        visited.add(target)
        parent = cdef.get("is_a")
        if isinstance(parent, str) and parent.strip():
            _collect_ancestors(parent.strip())
        raw_mixins = cdef.get("mixins")
        if isinstance(raw_mixins, list):
            for mx in raw_mixins:
                mx_name = str(mx or "").strip()
                if mx_name:
                    _collect_ancestors(mx_name)
        elif isinstance(raw_mixins, str) and raw_mixins.strip():
            _collect_ancestors(raw_mixins.strip())
        if target == cls_name or target not in _HELPER_CLASS_NAMES:
            chain.append(cdef)

    _collect_ancestors(cls_name)

    ordered_slot_names: list[str] = []
    merged_usage: dict[str, dict[str, Any]] = {}
    inline_attributes: dict[str, dict[str, Any]] = {}

    for cdef in chain:
        for s_name in cdef.get("slots") or []:
            s_str = str(s_name).strip()
            if s_str and s_str not in ordered_slot_names:
                ordered_slot_names.append(s_str)
        slot_usage = cdef.get("slot_usage")
        if isinstance(slot_usage, dict):
            for u_name, u_def in slot_usage.items():
                u_str = str(u_name).strip()
                if not u_str:
                    continue
                if u_str not in ordered_slot_names:
                    ordered_slot_names.append(u_str)
                if isinstance(u_def, dict):
                    merged_usage[u_str] = {**merged_usage.get(u_str, {}), **u_def}
        attrs = cdef.get("attributes")
        if isinstance(attrs, dict):
            for a_name, a_def in attrs.items():
                a_str = str(a_name).strip()
                if not a_str:
                    continue
                if a_str not in ordered_slot_names:
                    ordered_slot_names.append(a_str)
                if isinstance(a_def, dict):
                    inline_attributes[a_str] = {**inline_attributes.get(a_str, {}), **a_def}

    return ordered_slot_names, merged_usage, inline_attributes


def _is_interface_class(cls_name: str, cls_def: Any) -> bool:
    """Return True when a LinkML class represents a Palantir Interface (abstract or mixin)."""
    if not cls_name or cls_name in _HELPER_CLASS_NAMES:
        return False
    if not isinstance(cls_def, dict):
        return False
    if bool(cls_def.get("tree_root")):
        return False
    return bool(cls_def.get("abstract")) or bool(cls_def.get("mixin"))


def _collect_direct_slot_defs(
    cls_name: str,
    classes_dict: dict[str, Any],
) -> tuple[list[str], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Collect slots, slot_usage, and inline attributes declared directly on ``cls_name``."""
    cdef = classes_dict.get(cls_name)
    if not isinstance(cdef, dict):
        return [], {}, {}

    ordered_slot_names: list[str] = []
    merged_usage: dict[str, dict[str, Any]] = {}
    inline_attributes: dict[str, dict[str, Any]] = {}

    for s_name in cdef.get("slots") or []:
        s_str = str(s_name).strip()
        if s_str and s_str not in ordered_slot_names:
            ordered_slot_names.append(s_str)
    slot_usage = cdef.get("slot_usage")
    if isinstance(slot_usage, dict):
        for u_name, u_def in slot_usage.items():
            u_str = str(u_name).strip()
            if not u_str:
                continue
            if u_str not in ordered_slot_names:
                ordered_slot_names.append(u_str)
            if isinstance(u_def, dict):
                merged_usage[u_str] = dict(u_def)
    attrs = cdef.get("attributes")
    if isinstance(attrs, dict):
        for a_name, a_def in attrs.items():
            a_str = str(a_name).strip()
            if not a_str:
                continue
            if a_str not in ordered_slot_names:
                ordered_slot_names.append(a_str)
            if isinstance(a_def, dict):
                inline_attributes[a_str] = dict(a_def)

    return ordered_slot_names, merged_usage, inline_attributes


def _resolve_interface_extends(
    cls_name: str,
    classes_dict: dict[str, Any],
    interface_class_names: set[str],
) -> list[str]:
    """Return direct parent interface names declared via ``is_a`` or ``mixins``."""
    cdef = classes_dict.get(cls_name)
    if not isinstance(cdef, dict):
        return []
    extends: list[str] = []
    parent = cdef.get("is_a")
    if isinstance(parent, str):
        p_name = parent.strip()
        if (
            p_name
            and p_name != cls_name
            and p_name not in _HELPER_CLASS_NAMES
            and (p_name in interface_class_names or isinstance(classes_dict.get(p_name), dict))
        ):
            extends.append(p_name)
    raw_mixins = cdef.get("mixins")
    mixin_candidates: list[str] = []
    if isinstance(raw_mixins, list):
        mixin_candidates = [str(m or "").strip() for m in raw_mixins]
    elif isinstance(raw_mixins, str):
        mixin_candidates = [raw_mixins.strip()]
    for mx_name in mixin_candidates:
        if (
            mx_name
            and mx_name != cls_name
            and mx_name not in _HELPER_CLASS_NAMES
            and mx_name not in extends
        ):
            extends.append(mx_name)
    return extends


def _resolve_class_hierarchy(
    cls_name: str,
    classes_dict: dict[str, Any],
    interface_class_names: set[str],
) -> tuple[list[str], str | None]:
    """Resolve ``(implements, parent_type)`` for a concrete LinkML class.

    ``parent_type`` is set when ``is_a`` points to another concrete (non-abstract, non-mixin,
    non-helper) LinkML class. ``implements`` collects all Interface names inherited directly or
    transitively through ``is_a`` and ``mixins`` in deterministic direct-first order.
    """
    cdef = classes_dict.get(cls_name)
    if not isinstance(cdef, dict):
        return [], None

    parent_type: str | None = None
    raw_is_a = cdef.get("is_a")
    if isinstance(raw_is_a, str):
        p_name = raw_is_a.strip()
        if (
            p_name
            and p_name != cls_name
            and p_name not in _HELPER_CLASS_NAMES
            and p_name not in interface_class_names
        ):
            p_def = classes_dict.get(p_name)
            if not (isinstance(p_def, dict) and bool(p_def.get("tree_root"))):
                parent_type = p_name

    implements: list[str] = []
    visited: set[str] = {cls_name}
    queue: list[tuple[str, bool]] = []

    def _enqueue_parents(target: str) -> None:
        tdef = classes_dict.get(target)
        if not isinstance(tdef, dict):
            return
        t_is_a = tdef.get("is_a")
        if isinstance(t_is_a, str) and t_is_a.strip():
            queue.append((t_is_a.strip(), False))
        t_mixins = tdef.get("mixins")
        if isinstance(t_mixins, list):
            for mx in t_mixins:
                mx_name = str(mx or "").strip()
                if mx_name:
                    queue.append((mx_name, True))
        elif isinstance(t_mixins, str) and t_mixins.strip():
            queue.append((t_mixins.strip(), True))

    _enqueue_parents(cls_name)
    while queue:
        anc_name, from_mixin = queue.pop(0)
        if not anc_name or anc_name in visited or anc_name in _HELPER_CLASS_NAMES:
            continue
        visited.add(anc_name)
        if (anc_name in interface_class_names or from_mixin) and anc_name not in implements:
            implements.append(anc_name)
        _enqueue_parents(anc_name)

    return implements, parent_type


_EMBEDDED_BUNDLE_META_KEYS: tuple[str, ...] = (
    "document_id",
    "document_title",
    "schema_id",
    "domain",
    "domains",
    "business_domain",
    "business_domains",
    "domain_links",
)
_EMBEDDED_BUNDLE_DATA_KEYS: tuple[str, ...] = (
    "entities",
    "objects",
    "object_instances",
    "stateful_links",
    "links",
    "link_instances",
    "constraints",
    "property_facts",
)


def _extract_or_synthesize_data_dict(schema_obj: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Extract embedded bundle data keys from schema_obj or synthesize minimal schema-only data."""
    data_obj: dict[str, Any] = {}
    has_bundle = False

    for meta_key in _EMBEDDED_BUNDLE_META_KEYS:
        if meta_key in schema_obj and schema_obj[meta_key] not in (None, ""):
            data_obj[meta_key] = schema_obj[meta_key]

    for list_key in _EMBEDDED_BUNDLE_DATA_KEYS:
        if list_key in schema_obj:
            has_bundle = True
            data_obj[list_key] = schema_obj[list_key]

    # Only copy top-level `rules` into data_obj when they are non-empty data-format rules
    # (having condition/action rather than LinkML schema preconditions/postconditions).
    # Omitting `rules` ensures LinkMLImporter._import_rules still processes schema/class rules.
    raw_rules = schema_obj.get("rules")
    if isinstance(raw_rules, list) and raw_rules:
        data_style_rules = [
            r
            for r in raw_rules
            if isinstance(r, dict)
            and ("action" in r or "condition" in r)
            and "preconditions" not in r
            and "postconditions" not in r
        ]
        if data_style_rules:
            has_bundle = True
            data_obj["rules"] = data_style_rules

    if "entities" not in data_obj:
        data_obj["entities"] = []
    if "stateful_links" not in data_obj and "links" not in data_obj:
        data_obj["stateful_links"] = []

    schema_id = str(schema_obj.get("id") or "").strip()
    if schema_id and "schema_id" not in data_obj:
        data_obj["schema_id"] = schema_id

    return data_obj, has_bundle


class LinkMLImporter:
    """Validate and idempotently merge paired LinkML YAML packages into OntologyGraphStore."""

    def __init__(self, graph_store: OntologyGraphStore) -> None:
        self.graph_store = graph_store

    def parse_yaml_pair(
        self, schema_yaml: str, data_yaml: str = ""
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Parse LinkML schema YAML and optional data YAML strings into Python dicts.

        When ``data_yaml`` is blank, automatically extracts embedded bundle keys
        (``entities`` / ``stateful_links`` / ``links`` / ``constraints`` / data-style ``rules``)
        if present in ``schema_yaml``, otherwise synthesizes minimal
        ``{"entities": [], "stateful_links": []}`` (omitting ``rules`` so schema/class rules
        still run cleanly).
        """
        if not isinstance(schema_yaml, str) or not schema_yaml.strip():
            raise LinkMLImportError("Schema YAML is empty.")

        try:
            schema_obj = yaml.safe_load(schema_yaml)
        except yaml.YAMLError as exc:
            raise LinkMLImportError(f"Invalid schema YAML: {exc}") from exc

        if not isinstance(schema_obj, dict) or not schema_obj:
            raise LinkMLImportError("Schema YAML must parse to a non-empty YAML mapping.")

        if data_yaml is None or (isinstance(data_yaml, str) and not data_yaml.strip()):
            data_obj, _ = _extract_or_synthesize_data_dict(schema_obj)
            return schema_obj, data_obj

        if not isinstance(data_yaml, str):
            raise LinkMLImportError("Data YAML must be a YAML string.")

        try:
            data_obj = yaml.safe_load(data_yaml)
        except yaml.YAMLError as exc:
            raise LinkMLImportError(f"Invalid data YAML: {exc}") from exc

        if not isinstance(data_obj, dict):
            raise LinkMLImportError("Data YAML must parse to a YAML mapping.")

        return schema_obj, data_obj

    def validate_package(
        self, schema_dict: dict[str, Any], data_dict: dict[str, Any]
    ) -> list[str]:
        """Validate schema structural invariants (fatal) and collect non-fatal warnings."""
        if not isinstance(schema_dict, dict) or not schema_dict:
            raise LinkMLImportError("Schema definition must be a non-empty mapping.")
        if not isinstance(data_dict, dict):
            raise LinkMLImportError("Data payload must be a mapping.")

        issues = validate_linkml_schema(schema_dict)
        errors = [issue for issue in issues if issue.severity == "error"]
        if errors:
            details = "; ".join(f"{e.path}: {e.message}" for e in errors)
            raise LinkMLImportError(f"LinkML schema validation failed: {details}")

        warnings: list[str] = []
        for issue in issues:
            if issue.severity != "error":
                warnings.append(f"schema:{issue.path}: {issue.message}")

        # Validate domain candidates for forbidden names
        _, _, _, _, domain_warnings = self._collect_domain_graph(schema_dict, data_dict)
        warnings.extend(domain_warnings)

        # Build candidate entity keys from data_dict + existing graph store for link checks
        known_entity_keys: set[str] = set()
        raw_entities = _extract_data_entities(data_dict)
        if raw_entities is not None and not isinstance(raw_entities, list):
            warnings.append("data.entities is not a list; entity import will be skipped.")
            raw_entities = []
        for idx, ent in enumerate(raw_entities or []):
            if not isinstance(ent, dict):
                warnings.append(f"data.entities[{idx}] is not a mapping and will be skipped.")
                continue
            name = _extract_entity_name(ent)
            if not name:
                warnings.append(f"data.entities[{idx}] is missing a non-empty 'name'.")
                continue
            known_entity_keys.add(name)
            known_entity_keys.add(normalize_entity_name(name))
            raw_id = str(
                ent.get("id") or ent.get("primary_key_value") or ent.get("primary_key") or ""
            ).strip()
            if raw_id:
                known_entity_keys.add(raw_id)
                known_entity_keys.add(raw_id.lower())
            for alias in _extract_string_list(ent.get("aliases")):
                known_entity_keys.add(alias)
                known_entity_keys.add(normalize_entity_name(alias))

        for existing_ent in self.graph_store.list_entities():
            known_entity_keys.add(existing_ent.id)
            known_entity_keys.add(existing_ent.name)
            known_entity_keys.add(normalize_entity_name(existing_ent.name))
            for alias in existing_ent.aliases:
                known_entity_keys.add(alias)
                known_entity_keys.add(normalize_entity_name(alias))

        # Validate stateful_links / links / link_instances
        raw_links = _extract_data_links(data_dict)
        if raw_links is not None and not isinstance(raw_links, list):
            warnings.append("data.stateful_links is not a list; link import will be skipped.")
            raw_links = []
        for idx, lk in enumerate(raw_links or []):
            if not isinstance(lk, dict):
                warnings.append(f"Link entry [{idx}] is not a mapping and will be skipped.")
                continue
            src_ref, tgt_ref = _extract_link_endpoints(lk)
            if not src_ref or not tgt_ref:
                warnings.append(f"Link [{idx}] missing source or target endpoint.")
            else:
                if src_ref == tgt_ref or normalize_entity_name(src_ref) == normalize_entity_name(
                    tgt_ref
                ):
                    warnings.append(f"Self-loop link skipped for endpoint {src_ref!r}.")
                if (
                    src_ref not in known_entity_keys
                    and src_ref.lower() not in known_entity_keys
                    and normalize_entity_name(src_ref) not in known_entity_keys
                ):
                    warnings.append(f"Link [{idx}] references unknown source entity {src_ref!r}.")
                if (
                    tgt_ref not in known_entity_keys
                    and tgt_ref.lower() not in known_entity_keys
                    and normalize_entity_name(tgt_ref) not in known_entity_keys
                ):
                    warnings.append(f"Link [{idx}] references unknown target entity {tgt_ref!r}.")
            raw_status = lk.get("link_status")
            if raw_status is None:
                raw_status = lk.get("status")
            _, status_warn = _normalize_link_status(raw_status)
            if status_warn:
                warnings.append(status_warn)

        # Validate rules (data_dict + schema_dict top-level rules and classes[*].rules)
        raw_rules = data_dict.get("rules")
        if raw_rules is not None and not isinstance(raw_rules, list):
            warnings.append("data.rules is not a list; rule import will be skipped.")
            raw_rules = []
        for idx, rule in enumerate(raw_rules or []):
            if not isinstance(rule, dict):
                warnings.append(f"Rule entry [{idx}] is not a mapping and will be skipped.")
                continue
            _, mod_warn = _normalize_rule_modality(rule.get("modality"))
            if mod_warn:
                warnings.append(mod_warn)
            _, st_warn = _normalize_rule_status(rule.get("status"))
            if st_warn:
                warnings.append(st_warn)
        for s_rule in extract_schema_rules(schema_dict):
            _, mod_warn = _normalize_rule_modality(s_rule.get("modality"))
            if mod_warn:
                warnings.append(mod_warn)
            _, st_warn = _normalize_rule_status(s_rule.get("status"))
            if st_warn:
                warnings.append(st_warn)

        # Validate constraints
        raw_constraints = data_dict.get("constraints")
        if raw_constraints is not None and not isinstance(raw_constraints, list):
            warnings.append("data.constraints is not a list; constraint import will be skipped.")
            raw_constraints = []
        for idx, con in enumerate(raw_constraints or []):
            if not isinstance(con, dict):
                warnings.append(f"Constraint entry [{idx}] is not a mapping and will be skipped.")
                continue
            _, op_warn = _normalize_constraint_operator(con.get("operator"))
            if op_warn:
                warnings.append(op_warn)
            _, sev_warn = _normalize_constraint_severity(con.get("severity"))
            if sev_warn:
                warnings.append(sev_warn)
            _, st_warn = _normalize_rule_status(con.get("status"))
            if st_warn:
                warnings.append(st_warn)

        return _dedup_warnings(warnings)

    def import_package(
        self,
        *,
        schema_yaml: str,
        data_yaml: str = "",
        document_id: str | None = None,
        document_title: str = "",
        source_url: str = "",
        trigger: str = "linkml_import",
        import_mode: str = "",
        parsed_schema: dict[str, Any] | None = None,
        parsed_data: dict[str, Any] | None = None,
        validation_result: list[str] | None = None,
    ) -> LinkMLImportResult:
        """Validate and idempotently merge a LinkML schema + optional data YAML into graph store."""
        if parsed_schema is not None and parsed_data is not None:
            schema_dict, data_dict = parsed_schema, parsed_data
        else:
            schema_dict, data_dict = self.parse_yaml_pair(schema_yaml, data_yaml)

        if validation_result is not None:
            warnings = list(validation_result)
        else:
            warnings = self.validate_package(schema_dict, data_dict)

        raw_data_yaml = data_yaml if isinstance(data_yaml, str) else ""
        if raw_data_yaml.strip():
            effective_data_yaml = raw_data_yaml
            effective_import_mode = import_mode
        else:
            effective_data_yaml = yaml.safe_dump(
                data_dict, allow_unicode=True, sort_keys=False
            )
            has_bundle = any(k in schema_dict for k in _EMBEDDED_BUNDLE_DATA_KEYS)
            effective_import_mode = import_mode or ("bundle" if has_bundle else "schema_only")

        schema_id = str(schema_dict.get("id") or "").strip()
        schema_name = str(schema_dict.get("name") or "").strip()
        schema_title = str(schema_dict.get("title") or "").strip()
        classes_dict = (
            schema_dict.get("classes") if isinstance(schema_dict.get("classes"), dict) else {}
        )
        slots_dict = schema_dict.get("slots") if isinstance(schema_dict.get("slots"), dict) else {}
        enums_dict = schema_dict.get("enums") if isinstance(schema_dict.get("enums"), dict) else {}
        default_range = str(schema_dict.get("default_range") or "string").strip() or "string"

        doc_id = self._resolve_document_id(
            explicit_document_id=document_id,
            schema_dict=schema_dict,
            data_dict=data_dict,
            schema_id=schema_id,
            schema_name=schema_name,
        )
        resolved_title = (
            (document_title or "").strip()
            or str(data_dict.get("document_title") or data_dict.get("title") or "").strip()
            or schema_title
            or schema_name
            or doc_id
        )

        # Capture content snapshot before mutation so pure no-op reimports avoid
        # bumping ontology_revision or emitting duplicate evolution events.
        snapshot_before = self._capture_import_snapshot(doc_id)

        # Ensure provenance Document exists so SQLite FKs on document_domains/rules/constraints hold
        self._ensure_provenance_document(
            doc_id=doc_id,
            title=resolved_title,
            source_url=source_url,
            schema_id=schema_id,
            schema_name=schema_name,
            schema_description=str(schema_dict.get("description") or "").strip(),
            schema_yaml=schema_yaml,
            data_yaml=effective_data_yaml,
        )
        self.graph_store.db.upsert_document_linkml_package(
            doc_id,
            schema_yaml=schema_yaml,
            data_yaml=effective_data_yaml,
            schema_id=schema_id,
            schema_name=schema_name,
            import_mode=effective_import_mode,
        )

        # 1. Domains (collect multi-level hierarchy + domain links, ensure base rows exist)
        (
            domain_candidates,
            assigned_domain_names,
            class_domain_map,
            planned_domain_links,
            dom_warnings,
        ) = self._collect_domain_graph(schema_dict, data_dict)
        warnings.extend(dom_warnings)
        all_domain_api_names = list(domain_candidates.keys())
        domain_api_names = list(assigned_domain_names)

        existing_domains_before: dict[str, BusinessDomain | None] = {}
        domains_created = 0
        # 按层级由浅到深先行建表/建行，确保后续 domain_links 外键有效
        ordered_domains = sorted(
            all_domain_api_names,
            key=lambda k: (int(domain_candidates[k].get("level", 0)), k),
        )
        for api_name in ordered_domains:
            cand = domain_candidates[api_name]
            existing_dom = self.graph_store.get_domain(api_name)
            existing_domains_before[api_name] = existing_dom
            if existing_dom is None:
                dom = BusinessDomain(
                    api_name=api_name,
                    display_name=cand["display_name"],
                    description=cand["description"],
                    parent_api_name=cand.get("parent_api_name", ""),
                    hierarchy_path=cand.get("hierarchy_path", cand["display_name"]),
                    path_api_names=list(cand.get("path_api_names") or [api_name]),
                    level=int(cand.get("level", 0)),
                    keywords=cand["keywords"][:24],
                    source_doc_ids=[doc_id] if api_name in domain_api_names else [],
                    object_types=[],
                    link_types=[],
                    locked=False,
                    version=1,
                )
                self.graph_store.upsert_domain(dom)
                domains_created += 1

        domain_links_upserted = 0
        for dlink in planned_domain_links:
            src_d = str(dlink.get("source") or "").strip()
            tgt_d = str(dlink.get("target") or "").strip()
            rel_d = str(dlink.get("relation_type") or "SUB_DOMAIN_OF").strip().upper()
            if not src_d or not tgt_d or src_d == tgt_d:
                continue
            src_dom_obj = self.graph_store.get_domain(src_d)
            tgt_dom_obj = self.graph_store.get_domain(tgt_d)
            if src_dom_obj is None or tgt_dom_obj is None:
                continue
            # 防止 SUB_DOMAIN_OF 与既有库中上下级边形成环路
            if rel_d == "SUB_DOMAIN_OF":
                tgt_ancestors = {
                    a.lower()
                    for a in self.graph_store.get_domain_ancestors(tgt_d, include_self=True)
                }
                if src_d.lower() in tgt_ancestors:
                    warnings.append(
                        f"Cyclic SUB_DOMAIN_OF domain link skipped: '{src_d}' -> '{tgt_d}'."
                    )
                    continue
            self.graph_store.upsert_domain_link(
                DomainLink(
                    source_domain_api_name=src_d,
                    relation_type=rel_d,
                    target_domain_api_name=tgt_d,
                    description=str(dlink.get("description") or "").strip(),
                    source_doc_ids=[doc_id],
                )
            )
            # 若通过 domain_links 声明了无环 SUB_DOMAIN_OF，同步补齐子域的父域/路径/层级元数据
            if rel_d == "SUB_DOMAIN_OF" and not src_dom_obj.parent_api_name:
                tgt_path = list(tgt_dom_obj.path_api_names or [tgt_d])
                new_path = [*tgt_path, src_d] if src_d not in tgt_path else list(tgt_path)
                new_hpath = (
                    f"{tgt_dom_obj.hierarchy_path or tgt_dom_obj.display_name}-"
                    f"{src_dom_obj.display_name}"
                )
                new_level = max(0, len(new_path) - 1)
                self.graph_store.upsert_domain(
                    src_dom_obj.model_copy(
                        update={
                            "parent_api_name": tgt_d,
                            "path_api_names": new_path,
                            "hierarchy_path": new_hpath,
                            "level": new_level,
                        }
                    )
                )
                if src_d in domain_candidates:
                    domain_candidates[src_d]["parent_api_name"] = tgt_d
                    domain_candidates[src_d]["path_api_names"] = new_path
                    domain_candidates[src_d]["hierarchy_path"] = new_hpath
                    domain_candidates[src_d]["level"] = new_level
            domain_links_upserted += 1

        if domain_api_names:
            doc_domain_links = [
                DocumentDomainLink(
                    document_id=doc_id,
                    domain_api_name=api_name,
                    confidence=domain_candidates[api_name]["confidence"],
                    assigned_by="external_agent_linkml",
                    locked=False,
                )
                for api_name in domain_api_names
            ]
            self.graph_store.set_document_domains(
                doc_id, doc_domain_links, replace_unlocked_only=True
            )

        # Pre-scan raw entities/objects to discover instantiated classes and property observations
        raw_entities = _extract_data_entities(data_dict)
        entities_list: list[dict[str, Any]] = (
            [e for e in raw_entities if isinstance(e, dict)]
            if isinstance(raw_entities, list)
            else []
        )
        instantiated_types: set[str] = set()
        for ent in entities_list:
            if _extract_entity_name(ent):
                instantiated_types.add(_extract_entity_type(ent))

        # Identify relation slots declared in schema (slot range is a LinkML class)
        relation_slot_names: set[str] = set()
        for s_name, s_def in slots_dict.items():
            if not isinstance(s_def, dict):
                continue
            rng = str(s_def.get("range") or default_range).strip()
            if rng in classes_dict and rng not in enums_dict:
                relation_slot_names.add(str(s_name))

        # Count observed property values per (class, normalized_prop_name)
        observed_prop_counts: dict[tuple[str, str], int] = {}
        for ent in entities_list:
            if not _extract_entity_name(ent):
                continue
            e_type = _extract_entity_type(ent)
            ent_props = self._extract_entity_properties(ent, relation_slot_names)
            for prop_k, prop_v in ent_props.items():
                if _is_non_empty_value(prop_v):
                    nk = normalize_property_key(prop_k)
                    observed_prop_counts[(e_type, nk)] = (
                        observed_prop_counts.get((e_type, nk), 0) + 1
                    )

        # 2. ValueTypes (OntologyValueType), Interfaces (OntologyInterface), & ObjectTypes
        value_types_upserted = 0
        for parsed_enum in extract_schema_enums(schema_dict):
            vt_name = str(parsed_enum.get("name") or "").strip()
            if not vt_name:
                continue
            incoming_opts = [
                ValueTypeOption(
                    value=str(v.get("text") or "").strip(),
                    description=str(v.get("description") or "").strip(),
                    meaning=str(v.get("meaning") or "").strip(),
                )
                for v in parsed_enum.get("values") or []
                if str(v.get("text") or "").strip()
            ]
            existing_vt = self.graph_store.get_value_type(vt_name)
            merged_vt = self._merge_ontology_value_type(
                vt_name=vt_name,
                incoming_description=str(parsed_enum.get("description") or "").strip(),
                incoming_options=incoming_opts,
                target_domains=list(domain_api_names),
                doc_id=doc_id,
                existing_vt=existing_vt,
            )
            self.graph_store.upsert_value_type(merged_vt)
            value_types_upserted += 1

        object_types_upserted = 0
        interfaces_upserted = 0
        imported_object_types: list[str] = []
        type_domains_map: dict[str, list[str]] = {}
        slot_units_by_class: dict[tuple[str, str], str] = {}
        type_initial_existing: dict[str, OntologyType | None] = {}
        schema_link_types_meta: dict[str, dict[str, Any]] = {}

        interface_class_names: set[str] = {
            str(cls_name).strip()
            for cls_name, cls_def in classes_dict.items()
            if _is_interface_class(str(cls_name).strip(), cls_def)
        }

        for cls_name, cls_def in classes_dict.items():
            iface_key = str(cls_name).strip()
            if not iface_key or iface_key not in interface_class_names:
                continue
            iface_mapping = cls_def if isinstance(cls_def, dict) else {}
            iface_ann = (
                iface_mapping.get("annotations")
                if isinstance(iface_mapping.get("annotations"), dict)
                else {}
            )
            iface_domains = class_domain_map.get(iface_key) or list(domain_api_names)
            iface_specs, iface_rel_names, iface_rel_defs = (
                self._build_property_specs_and_relations_for_class(
                    cls_name=iface_key,
                    classes_dict=classes_dict,
                    slots_dict=slots_dict,
                    enums_dict=enums_dict,
                    default_range=default_range,
                    observed_prop_counts=observed_prop_counts,
                    direct_only=True,
                )
            )
            for rel_def in iface_rel_defs:
                rel_api = rel_def["api_name"]
                entry = schema_link_types_meta.setdefault(
                    rel_api,
                    {
                        "src_types": set(),
                        "tgt_types": set(),
                        "statuses": {LinkStatus.ACTIVE.value},
                        "descriptions": [],
                        "display_names": [],
                        "cardinalities": set(),
                        "domains": set(),
                    },
                )
                entry["src_types"].add(iface_key)
                entry["tgt_types"].add(rel_def["target_class"])
                entry["cardinalities"].add(rel_def["cardinality"])
                entry["domains"].update(iface_domains)
                if rel_def["description"]:
                    entry["descriptions"].append(rel_def["description"])
                if rel_def["display_name"]:
                    entry["display_names"].append(rel_def["display_name"])

            iface_extends = _resolve_interface_extends(
                iface_key, classes_dict, interface_class_names
            )
            existing_iface = self.graph_store.get_interface(iface_key)
            iface_display = (
                str(
                    iface_ann.get("doc_tor_display_name") or iface_mapping.get("title") or ""
                ).strip()
                or (existing_iface.display_name if existing_iface else iface_key)
            )
            merged_iface = self._merge_ontology_interface(
                iface_name=iface_key,
                display_name=iface_display,
                incoming_description=str(iface_mapping.get("description") or "").strip(),
                incoming_specs=iface_specs,
                incoming_relations=iface_rel_names,
                incoming_extends=iface_extends,
                target_domains=iface_domains,
                doc_id=doc_id,
                existing_iface=existing_iface,
            )
            self.graph_store.upsert_interface(merged_iface)
            interfaces_upserted += 1

        # Determine all concrete ObjectType classes + any undeclared instantiated entity types
        candidate_class_names: list[str] = []
        for cls_name, cls_def in classes_dict.items():
            cls_key = str(cls_name).strip()
            if not cls_key:
                continue
            cls_mapping = cls_def if isinstance(cls_def, dict) else {}
            is_helper_or_interface = (
                cls_key in _HELPER_CLASS_NAMES
                or bool(cls_mapping.get("tree_root"))
                or bool(cls_mapping.get("abstract"))
                or bool(cls_mapping.get("mixin"))
            )
            if is_helper_or_interface and cls_key not in instantiated_types:
                continue
            candidate_class_names.append(cls_key)

        for inst_type in sorted(instantiated_types):
            if inst_type not in candidate_class_names:
                candidate_class_names.append(inst_type)

        for cls_name in candidate_class_names:
            cls_def = (
                classes_dict.get(cls_name)
                if isinstance(classes_dict.get(cls_name), dict)
                else {}
            )
            cls_ann = (
                cls_def.get("annotations") if isinstance(cls_def.get("annotations"), dict) else {}
            )
            cls_domains = class_domain_map.get(cls_name) or list(domain_api_names)
            type_domains_map[cls_name] = list(cls_domains)

            incoming_specs, schema_rel_names, schema_rel_defs, explicit_prop_fields = (
                self._build_property_specs_relations_and_explicit_fields(
                    cls_name=cls_name,
                    classes_dict=classes_dict,
                    slots_dict=slots_dict,
                    enums_dict=enums_dict,
                    default_range=default_range,
                    observed_prop_counts=observed_prop_counts,
                )
            )
            for rel_def in schema_rel_defs:
                rel_api = rel_def["api_name"]
                entry = schema_link_types_meta.setdefault(
                    rel_api,
                    {
                        "src_types": set(),
                        "tgt_types": set(),
                        "statuses": {LinkStatus.ACTIVE.value},
                        "descriptions": [],
                        "display_names": [],
                        "cardinalities": set(),
                        "domains": set(),
                    },
                )
                entry["src_types"].add(cls_name)
                entry["tgt_types"].add(rel_def["target_class"])
                entry["cardinalities"].add(rel_def["cardinality"])
                entry["domains"].update(cls_domains)
                if rel_def["description"]:
                    entry["descriptions"].append(rel_def["description"])
                if rel_def["display_name"]:
                    entry["display_names"].append(rel_def["display_name"])

            for spec in incoming_specs:
                if spec.unit:
                    slot_units_by_class[(cls_name, normalize_property_key(spec.name))] = spec.unit

            incoming_implements, incoming_parent_type = _resolve_class_hierarchy(
                cls_name, classes_dict, interface_class_names
            )

            existing_type = self.graph_store.get_type(cls_name)
            type_initial_existing[cls_name] = existing_type
            display_name = (
                str(cls_ann.get("doc_tor_display_name") or cls_def.get("title") or "").strip()
                or (existing_type.display_name if existing_type else cls_name)
            )
            incoming_desc = str(cls_def.get("description") or "").strip()

            # 解析 Palantir 主键列、标题列与版本演进状态
            ordered_s_names, merged_u, inline_a = _collect_schema_slot_defs(
                cls_name, classes_dict, slots_dict
            )
            inferred_pk = str(cls_ann.get("primary_key") or "").strip()
            if not inferred_pk:
                for sn in ordered_s_names:
                    s_top = slots_dict.get(sn) if isinstance(slots_dict.get(sn), dict) else {}
                    s_in = inline_a.get(sn) if isinstance(inline_a.get(sn), dict) else {}
                    s_use = merged_u.get(sn) if isinstance(merged_u.get(sn), dict) else {}
                    if bool(
                        s_use.get("identifier")
                        if s_use.get("identifier") is not None
                        else (
                            s_in.get("identifier")
                            if s_in.get("identifier") is not None
                            else s_top.get("identifier", False)
                        )
                    ):
                        inferred_pk = sn
                        break
            inferred_title = str(cls_ann.get("title_property") or "").strip()
            inferred_status = str(cls_ann.get("status") or "").strip().lower()
            if inferred_status not in {"active", "experimental", "deprecated"}:
                inferred_status = ""
            evo_action = str(
                cls_ann.get("evolution_action") or cls_ann.get("schema_evolution") or ""
            ).strip().lower()
            wants_modify = evo_action in {"modify", "update", "evolve"}
            if wants_modify and existing_type is not None and existing_type.locked:
                warnings.append(
                    f"ObjectType '{cls_name}' is locked; evolution_action='{evo_action}' "
                    "metadata and existing property modifications were skipped."
                )

            merged_type = self._merge_ontology_type(
                cls_name=cls_name,
                display_name=display_name,
                incoming_description=incoming_desc,
                incoming_specs=incoming_specs,
                incoming_relations=schema_rel_names,
                incoming_implements=incoming_implements,
                incoming_parent_type=incoming_parent_type,
                target_domains=cls_domains,
                doc_id=doc_id,
                existing_type=existing_type,
                incoming_primary_key=inferred_pk or None,
                incoming_title_property=inferred_title or None,
                incoming_status=inferred_status or None,
                allow_overwrite_metadata=wants_modify,
                explicit_prop_fields=explicit_prop_fields,
            )
            self.graph_store.upsert_type(merged_type)
            object_types_upserted += 1
            imported_object_types.append(cls_name)

        # 2b. Parse top-level annotations.ontology_relationships / relationships / link_types
        ann_rels_by_src: dict[str, set[str]] = {}
        schema_ann = (
            schema_dict.get("annotations")
            if isinstance(schema_dict.get("annotations"), dict)
            else {}
        )
        for rel_key in ("ontology_relationships", "relationships", "link_types"):
            raw_ann_rels = schema_ann.get(rel_key)
            if not isinstance(raw_ann_rels, list):
                continue
            for rel_item in raw_ann_rels:
                if not isinstance(rel_item, dict):
                    continue
                pred_raw = (
                    rel_item.get("predicate")
                    or rel_item.get("relation_type")
                    or rel_item.get("relation")
                    or rel_item.get("api_name")
                    or rel_item.get("name")
                )
                if not pred_raw:
                    continue
                rel_api = _normalize_relation_type(pred_raw)
                subj = str(
                    rel_item.get("subject")
                    or rel_item.get("source")
                    or rel_item.get("source_type")
                    or rel_item.get("from")
                    or ""
                ).strip()
                obj = str(
                    rel_item.get("object")
                    or rel_item.get("target")
                    or rel_item.get("target_type")
                    or rel_item.get("to")
                    or ""
                ).strip()
                rel_desc = str(rel_item.get("description") or "").strip()
                rel_disp = str(rel_item.get("display_name") or rel_item.get("title") or "").strip()
                rel_card = str(rel_item.get("cardinality") or "").strip().upper()
                rel_statuses = _extract_string_list(rel_item.get("allowed_statuses"))

                entry = schema_link_types_meta.setdefault(
                    rel_api,
                    {
                        "src_types": set(),
                        "tgt_types": set(),
                        "statuses": {LinkStatus.ACTIVE.value},
                        "descriptions": [],
                        "display_names": [],
                        "cardinalities": set(),
                        "domains": set(),
                    },
                )
                if subj:
                    entry["src_types"].add(subj)
                    ann_rels_by_src.setdefault(subj, set()).add(rel_api)
                if obj:
                    entry["tgt_types"].add(obj)
                if rel_card in {"ONE_TO_ONE", "ONE_TO_MANY", "MANY_TO_ONE", "MANY_TO_MANY"}:
                    entry["cardinalities"].add(rel_card)
                for st in rel_statuses:
                    norm_st, _ = _normalize_link_status(st)
                    entry["statuses"].add(norm_st)
                entry["domains"].update(domain_api_names)
                if rel_desc:
                    entry["descriptions"].append(rel_desc)
                if rel_disp:
                    entry["display_names"].append(rel_disp)

        # 3. Entities (EntityInstance) & PropertyFacts
        entities_upserted = 0
        entities_merged = 0
        entity_lookup: dict[str, EntityInstance] = {}
        existing_alias_index: dict[str, EntityInstance] = {}
        for ex in self.graph_store.list_entities():
            self._index_entity_lookup(existing_alias_index, ex)

        facts_to_record: list[PropertyFact] = []
        for ent in entities_list:
            raw_name = _extract_entity_name(ent)
            if not raw_name:
                continue
            explicit_raw_id = str(ent.get("id") or "").strip()
            raw_pk_val = str(
                ent.get("primary_key_value") or ent.get("primary_key") or ""
            ).strip()
            raw_id = explicit_raw_id or raw_pk_val
            e_type = _extract_entity_type(ent)
            incoming_aliases = _extract_string_list(ent.get("aliases"))
            incoming_summary = unicodedata.normalize("NFKC", str(ent.get("summary") or "")).strip()
            incoming_props = self._extract_entity_properties(ent, relation_slot_names)
            raw_explicit_facts = (
                ent.get("property_facts") if isinstance(ent.get("property_facts"), list) else []
            )

            # 若顶层显式提供了 primary_key_value，且目标 ObjectType 声明了业务主键属性，
            # 自动补齐至对应属性列（避免被 _ENTITY_META_SLOTS 剥离而丢失业务主键）
            target_ot = self.graph_store.get_type(e_type)
            pk_prop_name = (
                target_ot.primary_key
                if (
                    target_ot is not None
                    and target_ot.primary_key
                    and target_ot.primary_key not in {"id", "object_id"}
                )
                else ""
            )
            if pk_prop_name:
                if raw_pk_val and not _is_non_empty_value(incoming_props.get(pk_prop_name)):
                    incoming_props[pk_prop_name] = raw_pk_val
            elif raw_pk_val and not _is_non_empty_value(incoming_props.get("primary_key_value")):
                incoming_props["primary_key_value"] = raw_pk_val

            # Project explicit property_facts (sorted chronologically) into properties if non-empty
            parsed_explicit_facts: list[dict[str, Any]] = []
            for raw_fact in raw_explicit_facts:
                if not isinstance(raw_fact, dict):
                    continue
                fkey = str(raw_fact.get("property_key") or raw_fact.get("key") or "").strip()
                if not fkey:
                    continue
                fval = _sanitize_yaml_value(raw_fact.get("value"))
                if fval is None and raw_fact.get("text_value") not in (None, ""):
                    fval = _sanitize_yaml_value(raw_fact.get("text_value"))
                elif fval is None and raw_fact.get("num_value") is not None:
                    fval = _to_optional_float(raw_fact.get("num_value"))
                parsed_explicit_facts.append(
                    {
                        "property_key": fkey,
                        "value": fval,
                        "text_value": str(raw_fact.get("text_value") or "").strip(),
                        "num_value": _to_optional_float(raw_fact.get("num_value")),
                        "unit": str(raw_fact.get("unit") or "").strip(),
                        "effective_period": str(raw_fact.get("effective_period") or "").strip(),
                        "as_of": str(_sanitize_yaml_value(raw_fact.get("as_of")) or "").strip(),
                        "confidence": _clamp_confidence(raw_fact.get("confidence"), default=0.85),
                        "canonical_metric": str(raw_fact.get("canonical_metric") or "").strip(),
                    }
                )
            parsed_explicit_facts.sort(
                key=lambda item: (item["effective_period"], item["as_of"], item["confidence"])
            )
            for pf in parsed_explicit_facts:
                if _is_non_empty_value(pf["value"]) and pf["property_key"] not in incoming_props:
                    incoming_props[pf["property_key"]] = pf["value"]

            effective_pk_val = (
                str(incoming_props.get(pk_prop_name) or "").strip()
                if pk_prop_name
                else ""
            ) or raw_pk_val

            # 依次按既有 MCP ID、(ObjectType, primary_key_value)、规范名称与别名匹配对象
            existing_ent = self._find_existing_entity(
                name=raw_name,
                entity_type=e_type,
                aliases=incoming_aliases,
                alias_index=existing_alias_index,
                raw_id=explicit_raw_id,
                primary_key_value=effective_pk_val,
            )

            if existing_ent is not None:
                merged_props = dict(existing_ent.properties)
                for k, v in incoming_props.items():
                    if _is_non_empty_value(v):
                        merged_props[k] = v
                extra_aliases = list(incoming_aliases)
                if normalize_entity_name(raw_name) != normalize_entity_name(existing_ent.name):
                    extra_aliases.append(raw_name)
                merged_aliases = _merge_aliases(
                    existing_ent.aliases, extra_aliases, existing_ent.name
                )
                merged_docs = _merge_unique(existing_ent.source_doc_ids, [doc_id])
                merged_summary = (
                    incoming_summary
                    if len(incoming_summary) > len(existing_ent.summary)
                    else existing_ent.summary
                )
                persisted = self.graph_store.upsert_entity(
                    existing_ent.model_copy(
                        update={
                            "aliases": merged_aliases,
                            "properties": merged_props,
                            "summary": merged_summary,
                            "source_doc_ids": merged_docs,
                        }
                    )
                )
                entities_merged += 1
            else:
                clean_props = {k: v for k, v in incoming_props.items() if _is_non_empty_value(v)}
                clean_aliases = _merge_aliases([], incoming_aliases, raw_name)
                new_ent = EntityInstance(
                    id=str(uuid.uuid4()),
                    name=raw_name,
                    entity_type=e_type,
                    canonical_key=normalize_entity_name(raw_name),
                    aliases=clean_aliases,
                    properties=clean_props,
                    summary=incoming_summary,
                    source_doc_ids=[doc_id],
                )
                persisted = self.graph_store.upsert_entity(new_ent)

            entities_upserted += 1
            self._index_entity_lookup(
                entity_lookup,
                persisted,
                extra_keys=[raw_id, raw_name, *incoming_aliases],
            )
            self._index_entity_lookup(
                existing_alias_index,
                persisted,
                extra_keys=[raw_id, raw_name, *incoming_aliases],
            )

            # Build PropertyFacts for explicit items first, then uncovered scalar properties
            covered_norm_keys: set[str] = set()
            for pf in parsed_explicit_facts:
                norm_fk = normalize_property_key(pf["property_key"])
                if not norm_fk:
                    continue
                covered_norm_keys.add(norm_fk)
                unit_val = pf["unit"] or slot_units_by_class.get(
                    (persisted.entity_type, norm_fk), ""
                )
                facts_to_record.append(
                    PropertyFact(
                        id="",
                        entity_id=persisted.id,
                        property_key=pf["property_key"],
                        normalized_key=norm_fk,
                        canonical_metric=pf["canonical_metric"],
                        value=pf["value"],
                        text_value=pf["text_value"],
                        num_value=pf["num_value"],
                        unit=unit_val,
                        effective_period=pf["effective_period"],
                        as_of=pf["as_of"],
                        confidence=pf["confidence"],
                        source_doc_id=doc_id,
                    )
                )

            for prop_k, prop_v in incoming_props.items():
                if not _is_scalar_value(prop_v):
                    continue
                norm_fk = normalize_property_key(prop_k)
                if not norm_fk or norm_fk in covered_norm_keys:
                    continue
                unit_val = slot_units_by_class.get((persisted.entity_type, norm_fk), "")
                facts_to_record.append(
                    PropertyFact(
                        id="",
                        entity_id=persisted.id,
                        property_key=prop_k,
                        normalized_key=norm_fk,
                        value=prop_v,
                        unit=unit_val,
                        source_doc_id=doc_id,
                    )
                )

        # Also support optional top-level data_dict["property_facts"]
        top_facts = data_dict.get("property_facts")
        if isinstance(top_facts, list):
            for raw_fact in top_facts:
                if not isinstance(raw_fact, dict):
                    continue
                ent_ref = str(
                    raw_fact.get("entity_id")
                    or raw_fact.get("entity")
                    or raw_fact.get("entity_name")
                    or ""
                ).strip()
                fkey = str(raw_fact.get("property_key") or raw_fact.get("key") or "").strip()
                if not ent_ref or not fkey:
                    continue
                target_ent = self._resolve_entity_ref(ent_ref, entity_lookup, existing_alias_index)
                if target_ent is None:
                    warnings.append(
                        f"Top-level property_fact references unknown entity {ent_ref!r}; skipped."
                    )
                    continue
                norm_fk = normalize_property_key(fkey)
                fval = _sanitize_yaml_value(raw_fact.get("value"))
                unit_val = str(raw_fact.get("unit") or "").strip() or slot_units_by_class.get(
                    (target_ent.entity_type, norm_fk), ""
                )
                facts_to_record.append(
                    PropertyFact(
                        id="",
                        entity_id=target_ent.id,
                        property_key=fkey,
                        normalized_key=norm_fk,
                        canonical_metric=str(raw_fact.get("canonical_metric") or "").strip(),
                        value=fval,
                        text_value=str(raw_fact.get("text_value") or "").strip(),
                        num_value=_to_optional_float(raw_fact.get("num_value")),
                        unit=unit_val,
                        effective_period=str(raw_fact.get("effective_period") or "").strip(),
                        as_of=str(_sanitize_yaml_value(raw_fact.get("as_of")) or "").strip(),
                        confidence=_clamp_confidence(raw_fact.get("confidence"), default=0.85),
                        source_doc_id=doc_id,
                    )
                )

        # Record property facts without overwriting complemented entity.properties
        property_facts_recorded = self.graph_store.record_property_facts(
            facts_to_record, rematerialize=False
        )

        # 4. Stateful Links (RelationLink) & LinkTypeDefinitions
        raw_links = _extract_data_links(data_dict)
        links_list = (
            [lk for lk in raw_links if isinstance(lk, dict)] if isinstance(raw_links, list) else []
        )

        links_upserted = 0
        link_types_meta: dict[str, dict[str, set[str]]] = {}
        outgoing_rels_by_src_type: dict[str, set[str]] = {
            k: set(v) for k, v in ann_rels_by_src.items()
        }

        for lk in links_list:
            src_ref, tgt_ref = _extract_link_endpoints(lk)
            if not src_ref or not tgt_ref:
                warnings.append("Skipped link with missing source or target endpoint.")
                continue

            src_ent = self._resolve_entity_ref(src_ref, entity_lookup, existing_alias_index)
            tgt_ent = self._resolve_entity_ref(tgt_ref, entity_lookup, existing_alias_index)
            if src_ent is None or tgt_ent is None:
                missing = src_ref if src_ent is None else tgt_ref
                warnings.append(f"Skipped link referencing unresolvable entity {missing!r}.")
                continue
            if src_ent.id == tgt_ent.id:
                warnings.append(f"Self-loop link skipped for endpoint {src_ref!r}.")
                continue

            rel_type = _normalize_relation_type(
                lk.get("relation_type")
                or lk.get("link_type")
                or lk.get("predicate")
                or lk.get("relation")
            )
            raw_status = lk.get("link_status")
            if raw_status is None:
                raw_status = lk.get("status")
            status, status_warn = _normalize_link_status(raw_status)
            if status_warn:
                warnings.append(status_warn)

            condition = unicodedata.normalize("NFKC", str(lk.get("condition") or "")).strip()
            evidence_excerpt = unicodedata.normalize(
                "NFKC",
                str(lk.get("evidence_excerpt") or lk.get("evidence") or ""),
            ).strip()[:200]
            lk_props = (
                _sanitize_yaml_value(lk.get("properties"))
                if isinstance(lk.get("properties"), dict)
                else {}
            )
            weight_val = _to_optional_float(lk.get("weight"))
            weight = weight_val if weight_val is not None and weight_val > 0 else 1.0

            self.graph_store.add_link(
                RelationLink(
                    id="",
                    source_entity_id=src_ent.id,
                    relation_type=rel_type,
                    target_entity_id=tgt_ent.id,
                    status=status,
                    condition=condition,
                    evidence_excerpt=evidence_excerpt,
                    properties=lk_props,
                    weight=weight,
                    source_doc_id=doc_id,
                )
            )
            links_upserted += 1

            meta = link_types_meta.setdefault(
                rel_type,
                {"src_types": set(), "tgt_types": set(), "statuses": set()},
            )
            meta["src_types"].add(src_ent.entity_type)
            meta["tgt_types"].add(tgt_ent.entity_type)
            meta["statuses"].add(status)
            outgoing_rels_by_src_type.setdefault(src_ent.entity_type, set()).add(rel_type)

        # Merge schema-declared class-to-class relation slots with instance-level stateful_links
        merged_link_types_meta: dict[str, dict[str, Any]] = {}
        for rel_type, s_meta in schema_link_types_meta.items():
            merged_link_types_meta[rel_type] = {
                "src_types": set(s_meta["src_types"]),
                "tgt_types": set(s_meta["tgt_types"]),
                "statuses": set(s_meta["statuses"]),
                "descriptions": list(s_meta["descriptions"]),
                "display_names": list(s_meta["display_names"]),
                "cardinalities": set(s_meta["cardinalities"]),
                "domains": set(s_meta["domains"]),
                "has_instance": False,
            }
        for rel_type, i_meta in link_types_meta.items():
            entry = merged_link_types_meta.setdefault(
                rel_type,
                {
                    "src_types": set(),
                    "tgt_types": set(),
                    "statuses": set(),
                    "descriptions": [],
                    "display_names": [],
                    "cardinalities": set(),
                    "domains": set(),
                    "has_instance": False,
                },
            )
            entry["src_types"].update(i_meta["src_types"])
            entry["tgt_types"].update(i_meta["tgt_types"])
            entry["statuses"].update(i_meta["statuses"])
            entry["has_instance"] = True

        link_types_upserted = 0
        imported_link_types = sorted(merged_link_types_meta.keys())
        for rel_type in imported_link_types:
            meta = merged_link_types_meta[rel_type]
            existing_lt = self.graph_store.get_link_type(rel_type)
            src_types = sorted(
                _merge_unique(
                    existing_lt.source_object_types if existing_lt else [],
                    sorted(meta["src_types"]),
                )
            )
            tgt_types = sorted(
                _merge_unique(
                    existing_lt.target_object_types if existing_lt else [],
                    sorted(meta["tgt_types"]),
                )
            )
            allowed_statuses = sorted(
                _merge_unique(
                    existing_lt.allowed_statuses if existing_lt else [],
                    sorted(meta["statuses"]),
                )
            ) or [LinkStatus.ACTIVE.value]
            lt_domains = sorted(
                _merge_unique(
                    existing_lt.domain_api_names if existing_lt else [],
                    sorted(set(domain_api_names) | meta["domains"]),
                )
            )
            lt_docs = _merge_unique(existing_lt.source_doc_ids if existing_lt else [], [doc_id])

            default_desc = f"Imported LinkML relation type {rel_type}."
            schema_desc = max(meta["descriptions"], key=len, default="")
            schema_display = next((d for d in meta["display_names"] if d), "")
            schema_cards: set[str] = meta["cardinalities"]
            if schema_cards:
                if "MANY_TO_MANY" in schema_cards or (
                    "ONE_TO_MANY" in schema_cards and "ONE_TO_ONE" in schema_cards
                ):
                    derived_card = "MANY_TO_MANY"
                elif "ONE_TO_MANY" in schema_cards:
                    derived_card = "ONE_TO_MANY"
                elif "MANY_TO_ONE" in schema_cards:
                    derived_card = "MANY_TO_ONE"
                else:
                    derived_card = "ONE_TO_ONE"
            else:
                derived_card = "MANY_TO_MANY"

            if existing_lt is None:
                lt = LinkTypeDefinition(
                    api_name=rel_type,
                    display_name=schema_display or rel_type.replace("_", " ").title(),
                    description=schema_desc or default_desc,
                    source_object_types=src_types,
                    target_object_types=tgt_types,
                    cardinality=derived_card,
                    allowed_statuses=allowed_statuses,
                    domain_api_names=lt_domains,
                    source_doc_ids=lt_docs,
                    locked=False,
                    version=1,
                )
            else:
                new_desc = existing_lt.description
                existing_is_generic = (
                    not existing_lt.description
                    or existing_lt.description.startswith("Imported LinkML relation type ")
                )
                if not existing_lt.locked and schema_desc and (
                    existing_is_generic or len(schema_desc) > len(existing_lt.description)
                ):
                    new_desc = schema_desc
                new_display = existing_lt.display_name
                if (
                    not existing_lt.locked
                    and schema_display
                    and (
                        not existing_lt.display_name
                        or existing_lt.display_name == rel_type.replace("_", " ").title()
                    )
                ):
                    new_display = schema_display
                new_card = existing_lt.cardinality
                if (
                    not existing_lt.locked
                    and schema_cards
                    and existing_lt.cardinality == "MANY_TO_MANY"
                    and not meta["has_instance"]
                ):
                    new_card = derived_card
                lt_changed = (
                    src_types != existing_lt.source_object_types
                    or tgt_types != existing_lt.target_object_types
                    or allowed_statuses != existing_lt.allowed_statuses
                    or lt_domains != existing_lt.domain_api_names
                    or lt_docs != existing_lt.source_doc_ids
                    or new_desc != existing_lt.description
                    or new_display != existing_lt.display_name
                    or new_card != existing_lt.cardinality
                )
                lt = existing_lt.model_copy(
                    update={
                        "display_name": new_display,
                        "description": new_desc,
                        "source_object_types": src_types,
                        "target_object_types": tgt_types,
                        "cardinality": new_card,
                        "allowed_statuses": allowed_statuses,
                        "domain_api_names": lt_domains,
                        "source_doc_ids": lt_docs,
                        "version": existing_lt.version + (1 if lt_changed else 0),
                    }
                )
            self.graph_store.upsert_link_type(lt)
            link_types_upserted += 1

        # Attach observed outgoing relation_types onto source OntologyType.allowed_relations
        for src_type_name, rels in outgoing_rels_by_src_type.items():
            current_otype = self.graph_store.get_type(src_type_name)
            if current_otype is None:
                continue
            merged_rels = sorted(_merge_unique(current_otype.allowed_relations, sorted(rels)))
            if merged_rels != current_otype.allowed_relations:
                initial_before = type_initial_existing.get(src_type_name)
                target_version = current_otype.version
                if initial_before is not None and current_otype.version == initial_before.version:
                    target_version = initial_before.version + 1
                self.graph_store.upsert_type(
                    current_otype.model_copy(
                        update={
                            "allowed_relations": merged_rels,
                            "version": target_version,
                        }
                    )
                )

        # Finalize BusinessDomain upserts (including hierarchy ancestors and leaf domains)
        for api_name in ordered_domains:
            cand = domain_candidates[api_name]
            is_assigned_leaf = api_name in domain_api_names
            dom_otypes = (
                sorted(
                    {
                        ot
                        for ot in imported_object_types
                        if api_name in (type_domains_map.get(ot) or domain_api_names)
                    }
                )
                if is_assigned_leaf
                else []
            )
            dom_ltypes = imported_link_types if is_assigned_leaf else []
            existing_before = existing_domains_before[api_name]
            current_dom = self.graph_store.get_domain(api_name)
            if current_dom is None:
                continue
            if existing_before is None:
                updated_dom = current_dom.model_copy(
                    update={
                        "object_types": dom_otypes,
                        "link_types": dom_ltypes,
                    }
                )
                self.graph_store.upsert_domain(updated_dom)
            else:
                merged_kw = _merge_unique(existing_before.keywords, cand["keywords"])[:24]
                merged_docs = (
                    _merge_unique(existing_before.source_doc_ids, [doc_id])
                    if is_assigned_leaf
                    else list(existing_before.source_doc_ids)
                )
                merged_otypes = sorted(_merge_unique(existing_before.object_types, dom_otypes))
                merged_ltypes = sorted(_merge_unique(existing_before.link_types, dom_ltypes))
                new_display = existing_before.display_name
                new_desc = existing_before.description
                new_parent = existing_before.parent_api_name or cand.get("parent_api_name", "")
                new_hpath = (
                    cand.get("hierarchy_path", "")
                    if len(cand.get("hierarchy_path", "")) > len(existing_before.hierarchy_path)
                    else existing_before.hierarchy_path
                )
                new_path_names = (
                    list(cand.get("path_api_names") or [])
                    if len(cand.get("path_api_names") or []) > len(existing_before.path_api_names)
                    else list(existing_before.path_api_names)
                )
                new_level = max(int(existing_before.level), int(cand.get("level", 0)))
                if not existing_before.locked:
                    if (
                        cand["display_name"]
                        and cand["display_name"] != api_name
                        and (
                            not existing_before.display_name
                            or existing_before.display_name == api_name
                        )
                    ):
                        new_display = cand["display_name"]
                    if cand["description"] and len(cand["description"]) > len(
                        existing_before.description
                    ):
                        new_desc = cand["description"]
                dom_changed = (
                    merged_kw != existing_before.keywords
                    or merged_docs != existing_before.source_doc_ids
                    or merged_otypes != existing_before.object_types
                    or merged_ltypes != existing_before.link_types
                    or new_display != existing_before.display_name
                    or new_desc != existing_before.description
                    or new_parent != existing_before.parent_api_name
                    or new_hpath != existing_before.hierarchy_path
                    or new_path_names != existing_before.path_api_names
                    or new_level != existing_before.level
                )
                updated_dom = existing_before.model_copy(
                    update={
                        "display_name": new_display,
                        "description": new_desc,
                        "parent_api_name": new_parent,
                        "hierarchy_path": new_hpath,
                        "path_api_names": new_path_names,
                        "level": new_level,
                        "keywords": merged_kw,
                        "source_doc_ids": merged_docs,
                        "object_types": merged_otypes,
                        "link_types": merged_ltypes,
                        "version": existing_before.version + (1 if dom_changed else 0),
                    }
                )
                self.graph_store.upsert_domain(updated_dom)

        # 5. Rules (OntologyRule)
        rules_upserted, rule_warnings = self._import_rules(
            doc_id=doc_id,
            schema_dict=schema_dict,
            data_dict=data_dict,
        )
        warnings.extend(rule_warnings)

        # 6. Constraints (OntologyConstraint)
        constraints_upserted, cons_warnings = self._import_constraints(
            doc_id=doc_id,
            schema_dict=schema_dict,
            data_dict=data_dict,
        )
        warnings.extend(cons_warnings)

        # 6b. Palantir Kinetic Layer: ActionTypes & Functions
        action_types_upserted, functions_upserted = self._import_actions_and_functions(
            doc_id=doc_id,
            schema_dict=schema_dict,
            data_dict=data_dict,
            domain_api_names=domain_api_names,
        )

        # 6c. Ensure backing relational tables (obj_* / lnk_*) reflect final entity/link state
        object_tables_synced = len(self.graph_store.relational.list_object_tables())
        link_tables_synced = len(self.graph_store.relational.list_link_tables())

        final_warnings = _dedup_warnings(warnings)

        # 7. Revision bump & immutable OntologyEvolutionEvent (skip if no semantic change)
        snapshot_after = self._capture_import_snapshot(doc_id)
        has_changes = snapshot_after != snapshot_before

        event_ids: list[str] = []
        if has_changes:
            rev = self.graph_store.bump_ontology_revision()
            event_id = str(uuid.uuid4())
            event = OntologyEvolutionEvent(
                id=event_id,
                schema_version=rev,
                trigger=trigger,
                document_id=doc_id,
                document_title=(document_title or "").strip() or schema_title,
                domain_api_name=domain_api_names[0] if domain_api_names else "",
                event_type="linkml_package_imported",
                target_api_name=schema_name,
                summary=(
                    f"Imported LinkML package '{schema_name}' ({len(domain_api_names)} domain(s), "
                    f"{object_types_upserted} object type(s), {interfaces_upserted} interface(s), "
                    f"{value_types_upserted} value type(s), {action_types_upserted} action(s), "
                    f"{functions_upserted} function(s), {entities_upserted} entity(ies), "
                    f"{links_upserted} link(s), {rules_upserted} rule(s), "
                    f"{constraints_upserted} constraint(s))."
                ),
                diff={
                    "schema_id": schema_id,
                    "schema_name": schema_name,
                    "domains": domain_api_names,
                    "domains_created": domains_created,
                    "domain_links_upserted": domain_links_upserted,
                    "object_types_upserted": object_types_upserted,
                    "interfaces_upserted": interfaces_upserted,
                    "value_types_upserted": value_types_upserted,
                    "link_types_upserted": link_types_upserted,
                    "action_types_upserted": action_types_upserted,
                    "functions_upserted": functions_upserted,
                    "entities_upserted": entities_upserted,
                    "entities_merged": entities_merged,
                    "property_facts_recorded": property_facts_recorded,
                    "links_upserted": links_upserted,
                    "rules_upserted": rules_upserted,
                    "constraints_upserted": constraints_upserted,
                    "object_tables_synced": object_tables_synced,
                    "link_tables_synced": link_tables_synced,
                    "warnings_count": len(final_warnings),
                },
            )
            self.graph_store.record_evolution_event(event)
            event_ids.append(event_id)
        else:
            rev = self.graph_store.get_ontology_revision()

        return LinkMLImportResult(
            document_id=doc_id,
            schema_id=schema_id,
            schema_name=schema_name,
            domains=domain_api_names,
            domains_created=domains_created,
            domain_links_upserted=domain_links_upserted,
            object_types_upserted=object_types_upserted,
            interfaces_upserted=interfaces_upserted,
            value_types_upserted=value_types_upserted,
            link_types_upserted=link_types_upserted,
            action_types_upserted=action_types_upserted,
            functions_upserted=functions_upserted,
            entities_upserted=entities_upserted,
            entities_merged=entities_merged,
            property_facts_recorded=property_facts_recorded,
            links_upserted=links_upserted,
            rules_upserted=rules_upserted,
            constraints_upserted=constraints_upserted,
            object_tables_synced=object_tables_synced,
            link_tables_synced=link_tables_synced,
            ontology_revision=rev,
            validation_warnings=final_warnings,
            event_ids=event_ids,
        )

    # -- Internal Helpers --

    def _capture_import_snapshot(self, doc_id: str) -> str:
        """Build a canonical fingerprint of graph state relevant to idempotent LinkML imports."""
        import json as _json

        doc_exists = self.graph_store.db.get_document(doc_id) is not None
        doc_domains = sorted(
            (d.domain_api_name, round(float(d.confidence), 6), d.assigned_by, bool(d.locked))
            for d in self.graph_store.get_document_domains(doc_id)
        )
        domains = sorted(
            (
                d.api_name,
                d.display_name,
                d.description,
                d.parent_api_name,
                d.hierarchy_path,
                list(d.path_api_names),
                int(d.level),
                sorted(d.keywords),
                sorted(d.source_doc_ids),
                sorted(d.object_types),
                sorted(d.link_types),
            )
            for d in self.graph_store.list_domains()
        )
        domain_links = sorted(
            (
                dl.source_domain_api_name,
                dl.relation_type,
                dl.target_domain_api_name,
                dl.description,
                sorted(dl.source_doc_ids),
            )
            for dl in self.graph_store.list_domain_links()
        )
        action_types = sorted(
            (
                at.name,
                at.display_name,
                at.description,
                sorted(at.target_object_types),
                at.effect,
                sorted(
                    (p.name, p.value_type, p.description, bool(p.required), p.unit)
                    for p in at.parameters
                ),
                sorted(at.domain_api_names),
                sorted(at.source_doc_ids),
            )
            for at in self.graph_store.list_action_types()
        )
        functions = sorted(
            (
                fn.name,
                fn.display_name,
                fn.description,
                list(fn.input_types),
                fn.output_type,
                sorted(fn.domain_api_names),
                sorted(fn.source_doc_ids),
            )
            for fn in self.graph_store.list_functions()
        )
        types = sorted(
            (
                t.name,
                t.display_name,
                t.description,
                t.primary_key,
                t.title_property,
                t.status,
                sorted(t.allowed_relations),
                list(t.implements),
                t.parent_type or "",
                sorted(t.domain_api_names),
                sorted(t.source_doc_ids),
                sorted(
                    (
                        p.name,
                        p.value_type,
                        p.value_type_name or "",
                        p.description,
                        bool(p.required),
                        p.unit,
                        p.min_value,
                        p.max_value,
                        sorted(p.enum_values),
                        int(p.observed_count),
                        p.pattern,
                        bool(p.multivalued),
                        list(p.examples),
                    )
                    for p in t.properties
                ),
            )
            for t in self.graph_store.list_types()
        )
        interfaces = sorted(
            (
                iface.name,
                iface.display_name,
                iface.domain,
                sorted(iface.domain_api_names),
                iface.description,
                sorted(iface.allowed_relations),
                list(iface.extends),
                sorted(iface.source_document_ids),
                sorted(
                    (
                        p.name,
                        p.value_type,
                        p.value_type_name or "",
                        p.description,
                        bool(p.required),
                        p.unit,
                        p.min_value,
                        p.max_value,
                        sorted(p.enum_values),
                        p.pattern,
                        bool(p.multivalued),
                        list(p.examples),
                    )
                    for p in iface.properties
                ),
            )
            for iface in self.graph_store.list_interfaces()
        )
        value_types = sorted(
            (
                vt.name,
                vt.display_name,
                vt.domain,
                sorted(vt.domain_api_names),
                vt.description,
                vt.base_type,
                sorted(
                    (opt.value, opt.description, opt.meaning)
                    for opt in vt.permissible_values
                ),
                sorted(vt.source_document_ids),
            )
            for vt in self.graph_store.list_value_types()
        )
        link_types = sorted(
            (
                lt.api_name,
                lt.display_name,
                lt.description,
                lt.cardinality,
                sorted(lt.source_object_types),
                sorted(lt.target_object_types),
                sorted(lt.allowed_statuses),
                sorted(lt.domain_api_names),
                sorted(lt.source_doc_ids),
            )
            for lt in self.graph_store.list_link_types()
        )
        entities = sorted(
            (
                e.id,
                e.name,
                e.entity_type,
                sorted(e.aliases),
                e.summary,
                sorted(e.source_doc_ids),
                _json.dumps(e.properties, sort_keys=True, ensure_ascii=False, default=str),
            )
            for e in self.graph_store.list_entities()
        )
        links = sorted(
            (
                lk.source_entity_id,
                lk.relation_type,
                lk.target_entity_id,
                lk.status,
                lk.condition,
                lk.evidence_excerpt,
                float(lk.weight),
                lk.source_doc_id,
                _json.dumps(lk.properties, sort_keys=True, ensure_ascii=False, default=str),
            )
            for lk in self.graph_store.list_links()
        )
        facts = sorted(
            (
                f.entity_id,
                f.normalized_key,
                f.source_doc_id,
                f.effective_period,
                f.as_of,
                _json.dumps(f.value, sort_keys=True, ensure_ascii=False, default=str),
                f.unit,
                round(float(f.confidence), 6),
                f.canonical_metric,
            )
            for f in self.graph_store.list_property_facts(source_doc_id=doc_id)
        )
        rules = sorted(
            (
                r.name,
                r.rule_type,
                r.modality,
                r.status,
                r.condition,
                r.action,
                sorted(r.subject_entities),
                r.evidence_excerpt,
                round(float(r.confidence), 6),
            )
            for r in self.graph_store.list_rules(document_id=doc_id)
        )
        constraints = sorted(
            (
                c.name,
                c.constraint_type,
                c.target_entity,
                c.target_property,
                c.operator,
                c.value,
                c.expression,
                c.severity,
                c.status,
                c.evidence_excerpt,
                round(float(c.confidence), 6),
            )
            for c in self.graph_store.list_constraints(document_id=doc_id)
        )
        blob = _json.dumps(
            {
                "doc_exists": doc_exists,
                "doc_domains": doc_domains,
                "domains": domains,
                "domain_links": domain_links,
                "types": types,
                "interfaces": interfaces,
                "value_types": value_types,
                "link_types": link_types,
                "action_types": action_types,
                "functions": functions,
                "entities": entities,
                "links": links,
                "facts": facts,
                "rules": rules,
                "constraints": constraints,
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()

    @staticmethod
    def _resolve_document_id(
        *,
        explicit_document_id: str | None,
        schema_dict: dict[str, Any],
        data_dict: dict[str, Any],
        schema_id: str,
        schema_name: str,
    ) -> str:
        if explicit_document_id and explicit_document_id.strip():
            return explicit_document_id.strip()

        data_doc_id = data_dict.get("document_id")
        if isinstance(data_doc_id, str) and data_doc_id.strip():
            return data_doc_id.strip()

        annotations = schema_dict.get("annotations")
        if isinstance(annotations, dict):
            ann_doc_id = annotations.get("doc_tor_document_id")
            if isinstance(ann_doc_id, str) and ann_doc_id.strip():
                return ann_doc_id.strip()

        # 兼容外部 LinkML 包的 DocumentOntologyModel 根类来源注解
        classes = schema_dict.get("classes")
        if isinstance(classes, dict):
            root_cls = classes.get("DocumentOntologyModel")
            if isinstance(root_cls, dict):
                root_ann = root_cls.get("annotations")
                if isinstance(root_ann, dict):
                    src_id = root_ann.get("source_document_id")
                    if isinstance(src_id, str) and src_id.strip():
                        return src_id.strip()

        seed = schema_id or schema_name or "linkml-package"
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"doc-tor:linkml:{seed}"))

    def _ensure_provenance_document(
        self,
        *,
        doc_id: str,
        title: str,
        source_url: str,
        schema_id: str,
        schema_name: str,
        schema_description: str,
        schema_yaml: str,
        data_yaml: str,
    ) -> None:
        if self.graph_store.db.get_document(doc_id) is not None:
            return
        content_hash = hashlib.sha256(
            f"{schema_yaml}\n---\n{data_yaml}".encode()
        ).hexdigest()
        metadata: dict[str, Any] = {
            "imported_from": "linkml_package",
            "schema_id": schema_id,
            "schema_name": schema_name,
        }
        if source_url and source_url.strip():
            metadata["source_url"] = source_url.strip()
        placeholder = Document(
            id=doc_id,
            title=title,
            source_path=(source_url or "").strip() or schema_id or None,
            format=DocumentFormat.MARKDOWN,
            content_hash=content_hash,
            markdown=(
                schema_description
                or f"# {title}\n\nImported from LinkML package `{schema_name}`."
            ),
            metadata=metadata,
        )
        self.graph_store.db.upsert_document(placeholder)

    @classmethod
    def _collect_domain_graph(
        cls,
        schema_dict: dict[str, Any],
        data_dict: dict[str, Any],
    ) -> tuple[
        dict[str, dict[str, Any]],
        list[str],
        dict[str, list[str]],
        list[dict[str, str]],
        list[str],
    ]:
        """解析单级与多级多结果业务域及域间关系（SUB_DOMAIN_OF / RELATED_DOMAIN）。"""
        candidates: dict[str, dict[str, Any]] = {}
        assigned_domains: list[str] = []
        class_domains: dict[str, list[str]] = {}
        domain_links: list[dict[str, str]] = []
        seen_links: set[tuple[str, str, str]] = set()
        warnings: list[str] = []

        annotations = (
            schema_dict.get("annotations")
            if isinstance(schema_dict.get("annotations"), dict)
            else {}
        )
        fallback_boundary_desc = str(annotations.get("domain_boundaries") or "").strip()

        sub_parents: dict[str, set[str]] = {}

        def _creates_sub_cycle(src: str, tgt: str) -> bool:
            visited: set[str] = set()
            stack: list[str] = [tgt]
            while stack:
                curr = stack.pop()
                if curr == src:
                    return True
                if curr in visited:
                    continue
                visited.add(curr)
                stack.extend(sub_parents.get(curr, set()))
            return False

        def _add_link(src: str, rel: str, tgt: str, desc: str = "") -> bool:
            if not src or not tgt or src == tgt:
                return False
            rel_norm = _normalize_relation_type(rel or "SUB_DOMAIN_OF")
            if rel_norm == "SUB_DOMAIN_OF":
                if _creates_sub_cycle(src, tgt):
                    warnings.append(
                        f"Cyclic SUB_DOMAIN_OF domain link skipped: '{src}' -> '{tgt}'."
                    )
                    return False
                sub_parents.setdefault(src, set()).add(tgt)
            key = (src, rel_norm, tgt)
            if key not in seen_links:
                seen_links.add(key)
                domain_links.append(
                    {
                        "source": src,
                        "relation_type": rel_norm,
                        "target": tgt,
                        "description": desc,
                    }
                )
            return True

        def _upsert_candidate(
            *,
            slug: str,
            display: str,
            desc: str,
            keywords: list[str],
            conf: float,
            parent_api_name: str = "",
            hierarchy_path: str = "",
            path_api_names: list[str] | None = None,
            level: int = 0,
        ) -> None:
            eff_path_names = list(path_api_names or [slug])
            eff_hpath = hierarchy_path or display or slug
            existing = candidates.get(slug)
            if existing is None:
                candidates[slug] = {
                    "api_name": slug,
                    "display_name": display or slug.replace("_", " ").title(),
                    "description": desc,
                    "parent_api_name": parent_api_name,
                    "hierarchy_path": eff_hpath,
                    "path_api_names": eff_path_names,
                    "level": int(level),
                    "keywords": _merge_unique([], keywords),
                    "confidence": conf,
                }
            else:
                if display and display != slug and existing["display_name"] in {
                    slug,
                    slug.replace("_", " ").title(),
                }:
                    existing["display_name"] = display
                if desc and len(desc) > len(existing["description"]):
                    existing["description"] = desc
                if parent_api_name and not existing["parent_api_name"]:
                    existing["parent_api_name"] = parent_api_name
                if len(eff_path_names) > len(existing["path_api_names"]):
                    existing["path_api_names"] = eff_path_names
                    existing["hierarchy_path"] = eff_hpath
                    existing["level"] = int(level)
                existing["keywords"] = _merge_unique(existing["keywords"], keywords)
                existing["confidence"] = max(existing["confidence"], conf)

        def _register_entry(
            entry: dict[str, Any],
            cls_name: str | None = None,
            *,
            parent_override: str = "",
            parent_path_names: list[str] | None = None,
            parent_display_parts: list[str] | None = None,
            assign_to_doc: bool = True,
        ) -> str | None:
            explicit_path = str(entry.get("path") or "").strip()
            raw_name = str(entry.get("raw_name") or "").strip()
            api_path_override = list(entry.get("api_path") or [])
            display_override = str(entry.get("display_name") or "").strip()
            desc = str(entry.get("description") or "").strip()
            raw_kw = _extract_string_list(entry.get("keywords"))
            clean_kw = [
                k for k in raw_kw if not _is_forbidden_domain(k, _normalize_domain_slug(k))
            ]
            conf = _clamp_confidence(entry.get("confidence"), default=0.9)

            if explicit_path:
                segments = _split_domain_hierarchy_segments(explicit_path, explicit_path=True)
            elif raw_name:
                segments = _split_domain_hierarchy_segments(raw_name, explicit_path=False)
            else:
                return None

            if not segments:
                return None

            # 检查显式 parent（单级或路径）
            explicit_parent = str(entry.get("parent") or parent_override or "").strip()
            prefix_api_names = list(parent_path_names or [])
            prefix_displays = list(parent_display_parts or [])
            if explicit_parent and not prefix_api_names:
                p_segs = _split_domain_hierarchy_segments(explicit_parent, explicit_path=False)
                for p_src, p_disp in p_segs:
                    p_slug = _normalize_domain_slug(p_src)
                    if _is_forbidden_domain(p_src, p_slug):
                        continue
                    prev_p = prefix_api_names[-1] if prefix_api_names else ""
                    prefix_api_names.append(p_slug)
                    prefix_displays.append(p_disp)
                    _upsert_candidate(
                        slug=p_slug,
                        display=p_disp,
                        desc="",
                        keywords=[],
                        conf=conf,
                        parent_api_name=prev_p,
                        hierarchy_path="-".join(prefix_displays),
                        path_api_names=list(prefix_api_names),
                        level=len(prefix_api_names) - 1,
                    )
                    if prev_p:
                        _add_link(p_slug, "SUB_DOMAIN_OF", prev_p)

            chain_api_names = list(prefix_api_names)
            chain_displays = list(prefix_displays)
            leaf_slug: str | None = None

            for idx, (seg_src, seg_disp) in enumerate(segments):
                is_leaf = idx == len(segments) - 1
                if idx < len(api_path_override) and api_path_override[idx]:
                    seg_slug = _normalize_domain_slug(api_path_override[idx])
                elif is_leaf and raw_name and explicit_path:
                    seg_slug = _normalize_domain_slug(raw_name)
                else:
                    seg_slug = _normalize_domain_slug(seg_src)

                if _is_forbidden_domain(seg_src, seg_slug):
                    warnings.append(f"Forbidden domain name skipped: {seg_src!r}.")
                    return None

                prev_parent = chain_api_names[-1] if chain_api_names else ""
                eff_display = (
                    display_override
                    if (is_leaf and display_override)
                    else (
                        seg_disp
                        if (_has_cjk(seg_disp) or seg_disp != seg_src)
                        else seg_slug.replace("_", " ").title()
                    )
                )
                chain_api_names.append(seg_slug)
                chain_displays.append(eff_display if is_leaf else seg_disp)

                seg_desc = (
                    desc or (fallback_boundary_desc if (is_leaf and not cls_name) else "")
                )
                _upsert_candidate(
                    slug=seg_slug,
                    display=eff_display,
                    desc=seg_desc,
                    keywords=clean_kw if is_leaf else [],
                    conf=conf,
                    parent_api_name=prev_parent,
                    hierarchy_path="-".join(chain_displays),
                    path_api_names=list(chain_api_names),
                    level=len(chain_api_names) - 1,
                )
                if prev_parent:
                    _add_link(seg_slug, "SUB_DOMAIN_OF", prev_parent)
                leaf_slug = seg_slug

            if not leaf_slug:
                return None

            if assign_to_doc and leaf_slug not in assigned_domains:
                assigned_domains.append(leaf_slug)
            if cls_name:
                cls_list = class_domains.setdefault(cls_name, [])
                if leaf_slug not in cls_list:
                    cls_list.append(leaf_slug)

            # 解析嵌套子域（sub_domains / children）
            for sub_raw in entry.get("sub_domains") or []:
                for sub_entry in _parse_domain_entries(sub_raw):
                    _register_entry(
                        sub_entry,
                        cls_name=cls_name,
                        parent_override=leaf_slug,
                        parent_path_names=list(chain_api_names),
                        parent_display_parts=list(chain_displays),
                        assign_to_doc=assign_to_doc,
                    )

            # 解析关联业务域（related_domains / links）——不污染当前文档的 assigned_domains
            for rel_raw in entry.get("related_domains") or []:
                if isinstance(rel_raw, str):
                    tgt_segs = _split_domain_hierarchy_segments(rel_raw, explicit_path=False)
                    if tgt_segs:
                        tgt_leaf = _register_entry(
                            {"raw_name": rel_raw}, assign_to_doc=False
                        )
                        if tgt_leaf and tgt_leaf != leaf_slug:
                            _add_link(leaf_slug, "RELATED_DOMAIN", tgt_leaf)
                elif isinstance(rel_raw, dict):
                    tgt_raw = str(
                        rel_raw.get("target")
                        or rel_raw.get("target_domain")
                        or rel_raw.get("api_name")
                        or rel_raw.get("path")
                        or ""
                    ).strip()
                    rel_type = str(
                        rel_raw.get("relation_type")
                        or rel_raw.get("relation")
                        or rel_raw.get("type")
                        or "RELATED_DOMAIN"
                    ).strip()
                    rel_desc = str(rel_raw.get("description") or "").strip()
                    if tgt_raw:
                        tgt_leaf = _register_entry(
                            {"path": tgt_raw} if rel_raw.get("path") else {"raw_name": tgt_raw},
                            assign_to_doc=False,
                        )
                        if tgt_leaf and tgt_leaf != leaf_slug:
                            _add_link(leaf_slug, rel_type, tgt_leaf, desc=rel_desc)

            return leaf_slug

        # 1. Schema top-level annotations（兼容 doc_tor_domains 与外部 Agent 的 business_domain 等）
        for key in (
            "doc_tor_domains",
            "doc_tor_domain",
            "business_domains",
            "business_domain",
            "domains",
            "domain",
            "domain_hierarchy",
            "domain_paths",
        ):
            for entry in _parse_domain_entries(annotations.get(key)):
                _register_entry(entry)

        # 2. Data-level domains / business_domain
        for key in ("domains", "domain", "business_domains", "business_domain"):
            for entry in _parse_domain_entries(data_dict.get(key)):
                _register_entry(entry)

        # 3. Class-level domain annotations
        classes = schema_dict.get("classes")
        if isinstance(classes, dict):
            for cls_name, cls_def in classes.items():
                if not isinstance(cls_def, dict):
                    continue
                cls_ann = cls_def.get("annotations")
                if not isinstance(cls_ann, dict):
                    continue
                for key in (
                    "doc_tor_domain",
                    "doc_tor_domains",
                    "business_domain",
                    "business_domains",
                    "domain",
                    "domains",
                ):
                    for entry in _parse_domain_entries(cls_ann.get(key)):
                        _register_entry(entry, cls_name=str(cls_name))

        def _resolve_link_endpoint(raw_endpoint: str) -> str | None:
            low = raw_endpoint.strip().lower()
            for slug_k, cand in candidates.items():
                disp_low = str(cand.get("display_name") or "").strip().lower()
                if slug_k.lower() == low or disp_low == low:
                    return slug_k
            return _register_entry({"raw_name": raw_endpoint}, assign_to_doc=False)

        # 4. Top-level explicit domain_links (annotations.domain_links / data_dict.domain_links)
        for container in (annotations, data_dict):
            raw_dlinks = container.get("domain_links") if isinstance(container, dict) else None
            if not isinstance(raw_dlinks, list):
                continue
            for item in raw_dlinks:
                if not isinstance(item, dict):
                    continue
                src_raw = str(
                    item.get("source")
                    or item.get("source_domain")
                    or item.get("from")
                    or ""
                ).strip()
                tgt_raw = str(
                    item.get("target")
                    or item.get("target_domain")
                    or item.get("to")
                    or ""
                ).strip()
                rel_t = str(
                    item.get("relation_type")
                    or item.get("relation")
                    or item.get("type")
                    or "RELATED_DOMAIN"
                ).strip()
                d_desc = str(item.get("description") or "").strip()
                if not src_raw or not tgt_raw:
                    continue
                src_slug = _resolve_link_endpoint(src_raw)
                tgt_slug = _resolve_link_endpoint(tgt_raw)
                if src_slug and tgt_slug and src_slug != tgt_slug:
                    added = _add_link(src_slug, rel_t, tgt_slug, desc=d_desc)
                    if added and _normalize_relation_type(rel_t) == "SUB_DOMAIN_OF":
                        src_c = candidates.get(src_slug)
                        tgt_c = candidates.get(tgt_slug)
                        if src_c and tgt_c and not src_c.get("parent_api_name"):
                            tgt_path = list(tgt_c.get("path_api_names") or [tgt_slug])
                            new_path = (
                                [*tgt_path, src_slug]
                                if src_slug not in tgt_path
                                else list(tgt_path)
                            )
                            src_c["parent_api_name"] = tgt_slug
                            src_c["path_api_names"] = new_path
                            src_c["hierarchy_path"] = (
                                f"{tgt_c.get('hierarchy_path') or tgt_c.get('display_name')}-"
                                f"{src_c.get('display_name')}"
                            )
                            src_c["level"] = max(0, len(new_path) - 1)

        return (
            candidates,
            assigned_domains,
            class_domains,
            domain_links,
            _dedup_warnings(warnings),
        )

    @classmethod
    def _collect_domain_candidates(
        cls,
        schema_dict: dict[str, Any],
        data_dict: dict[str, Any],
    ) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]], list[str]]:
        candidates, _, class_domains, _, warnings = cls._collect_domain_graph(
            schema_dict, data_dict
        )
        return candidates, class_domains, warnings

    @staticmethod
    def _build_property_specs_relations_and_explicit_fields(
        *,
        cls_name: str,
        classes_dict: dict[str, Any],
        slots_dict: dict[str, Any],
        enums_dict: dict[str, Any],
        default_range: str,
        observed_prop_counts: dict[tuple[str, str], int],
        direct_only: bool = False,
    ) -> tuple[list[PropertySpec], list[str], list[dict[str, Any]], dict[str, set[str]]]:
        if direct_only:
            ordered_slot_names, merged_usage, inline_attributes = _collect_direct_slot_defs(
                cls_name, classes_dict
            )
        else:
            ordered_slot_names, merged_usage, inline_attributes = _collect_schema_slot_defs(
                cls_name, classes_dict, slots_dict
            )

        specs: list[PropertySpec] = []
        schema_relations: list[str] = []
        relation_defs: list[dict[str, Any]] = []
        explicit_fields: dict[str, set[str]] = {}

        for slot_name in ordered_slot_names:
            if slot_name in _ENTITY_META_SLOTS:
                continue
            top_def = slots_dict.get(slot_name)
            slot_def = dict(top_def) if isinstance(top_def, dict) else {}
            if slot_name in inline_attributes:
                slot_def = {**slot_def, **inline_attributes[slot_name]}
            usage_def = merged_usage.get(slot_name, {})

            slot_explicit: set[str] = set()
            if usage_def.get("range") is not None or slot_def.get("range") is not None:
                slot_explicit.add("range")
            if usage_def.get("required") is not None or slot_def.get("required") is not None:
                slot_explicit.add("required")
            if usage_def.get("pattern") is not None or slot_def.get("pattern") is not None:
                slot_explicit.add("pattern")
            if (
                usage_def.get("unit") is not None
                or slot_def.get("unit") is not None
                or (
                    isinstance(usage_def.get("annotations"), dict)
                    and any(k in usage_def["annotations"] for k in ("unit", "display_unit"))
                )
                or (
                    isinstance(slot_def.get("annotations"), dict)
                    and any(k in slot_def["annotations"] for k in ("unit", "display_unit"))
                )
            ):
                slot_explicit.add("unit")

            multivalued = bool(
                usage_def["multivalued"]
                if usage_def.get("multivalued") is not None
                else slot_def.get("multivalued", False)
            )
            required = bool(
                usage_def["required"]
                if usage_def.get("required") is not None
                else slot_def.get("required", False)
            )
            description = str(
                usage_def.get("description")
                or slot_def.get("description")
                or slot_def.get("title")
                or ""
            ).strip()

            rng = str(usage_def.get("range") or slot_def.get("range") or default_range).strip()
            if rng in classes_dict and rng not in enums_dict:
                rel_label = _normalize_relation_type(slot_def.get("title") or slot_name)
                if rel_label not in schema_relations:
                    schema_relations.append(rel_label)
                target_raw = classes_dict.get(rng)
                target_def = target_raw if isinstance(target_raw, dict) else {}
                if (
                    cls_name not in _HELPER_CLASS_NAMES
                    and rng not in _HELPER_CLASS_NAMES
                    and not bool(target_def.get("tree_root"))
                ):
                    relation_defs.append(
                        {
                            "api_name": rel_label,
                            "slot_name": slot_name,
                            "display_name": str(slot_def.get("title") or "").strip()
                            or rel_label.replace("_", " ").title(),
                            "description": description,
                            "source_class": cls_name,
                            "target_class": rng,
                            "multivalued": multivalued,
                            "required": required,
                            "cardinality": "ONE_TO_MANY" if multivalued else "ONE_TO_ONE",
                        }
                    )
                continue

            enum_values: list[str] = []
            value_type_name: str | None = None
            if rng in enums_dict:
                enum_values = _extract_enum_values(enums_dict.get(rng))
                value_type = "enum"
                value_type_name = rng
            else:
                value_type = _RANGE_TO_VALUE_TYPE.get(rng.lower(), rng or "string")

            unit = _extract_unit_from_defs(slot_def, usage_def)
            min_val = _to_optional_float(
                usage_def["minimum_value"]
                if usage_def.get("minimum_value") is not None
                else slot_def.get("minimum_value")
            )
            max_val = _to_optional_float(
                usage_def["maximum_value"]
                if usage_def.get("maximum_value") is not None
                else slot_def.get("maximum_value")
            )
            pattern = str(usage_def.get("pattern") or slot_def.get("pattern") or "").strip()
            examples = _extract_examples(slot_def, usage_def)
            obs_count = observed_prop_counts.get((cls_name, normalize_property_key(slot_name)), 0)
            explicit_fields[normalize_property_key(slot_name)] = slot_explicit

            specs.append(
                PropertySpec(
                    name=slot_name,
                    value_type=value_type,
                    value_type_name=value_type_name,
                    description=description,
                    required=required,
                    unit=unit,
                    min_value=min_val,
                    max_value=max_val,
                    enum_values=enum_values,
                    observed_count=obs_count,
                    pattern=pattern,
                    multivalued=multivalued,
                    examples=examples,
                )
            )

        return specs, schema_relations, relation_defs, explicit_fields

    @classmethod
    def _build_property_specs_and_relations_for_class(
        cls,
        *,
        cls_name: str,
        classes_dict: dict[str, Any],
        slots_dict: dict[str, Any],
        enums_dict: dict[str, Any],
        default_range: str,
        observed_prop_counts: dict[tuple[str, str], int],
        direct_only: bool = False,
    ) -> tuple[list[PropertySpec], list[str], list[dict[str, Any]]]:
        specs, schema_relations, relation_defs, _ = (
            cls._build_property_specs_relations_and_explicit_fields(
                cls_name=cls_name,
                classes_dict=classes_dict,
                slots_dict=slots_dict,
                enums_dict=enums_dict,
                default_range=default_range,
                observed_prop_counts=observed_prop_counts,
                direct_only=direct_only,
            )
        )
        return specs, schema_relations, relation_defs

    @classmethod
    def _build_property_specs_for_class(
        cls,
        *,
        cls_name: str,
        classes_dict: dict[str, Any],
        slots_dict: dict[str, Any],
        enums_dict: dict[str, Any],
        default_range: str,
        observed_prop_counts: dict[tuple[str, str], int],
    ) -> tuple[list[PropertySpec], list[str]]:
        specs, schema_relations, _ = cls._build_property_specs_and_relations_for_class(
            cls_name=cls_name,
            classes_dict=classes_dict,
            slots_dict=slots_dict,
            enums_dict=enums_dict,
            default_range=default_range,
            observed_prop_counts=observed_prop_counts,
        )
        return specs, schema_relations

    @staticmethod
    def _merge_property_spec_lists(
        existing_props: list[PropertySpec],
        incoming_specs: list[PropertySpec],
        *,
        already_from_doc: bool,
        allow_overwrite: bool = False,
        explicit_fields_by_prop: dict[str, set[str]] | None = None,
    ) -> tuple[list[PropertySpec], bool]:
        merged_props_map: dict[str, PropertySpec] = {
            normalize_property_key(p.name): p for p in existing_props
        }
        props_changed = False

        for inc in incoming_specs:
            nk = normalize_property_key(inc.name)
            prev = merged_props_map.get(nk)
            if prev is None:
                merged_props_map[nk] = inc
                props_changed = True
            else:
                if allow_overwrite:
                    explicit_set = (
                        explicit_fields_by_prop.get(nk)
                        if explicit_fields_by_prop is not None
                        else None
                    )
                    range_explicit = (
                        ("range" in explicit_set)
                        if explicit_set is not None
                        else (inc.value_type != "string")
                    )
                    req_explicit = (
                        ("required" in explicit_set)
                        if explicit_set is not None
                        else False
                    )
                    unit_explicit = (
                        ("unit" in explicit_set) if explicit_set is not None else bool(inc.unit)
                    )
                    pattern_explicit = (
                        ("pattern" in explicit_set)
                        if explicit_set is not None
                        else bool(inc.pattern)
                    )
                    new_vtype = (
                        (inc.value_type or prev.value_type)
                        if range_explicit
                        else prev.value_type
                    )
                    new_vtype_name = (
                        inc.value_type_name
                        if range_explicit
                        else (inc.value_type_name or prev.value_type_name)
                    )
                    new_desc = inc.description or prev.description
                    new_req = inc.required if req_explicit else (prev.required or inc.required)
                    new_unit = inc.unit if (unit_explicit or inc.unit) else prev.unit
                    new_pattern = (
                        inc.pattern if (pattern_explicit or inc.pattern) else prev.pattern
                    )
                else:
                    new_vtype = (
                        inc.value_type
                        if (prev.value_type == "string" and inc.value_type != "string")
                        else prev.value_type
                    )
                    new_vtype_name = prev.value_type_name or inc.value_type_name
                    new_desc = prev.description or inc.description
                    new_req = prev.required or inc.required
                    new_unit = prev.unit or inc.unit
                    new_pattern = prev.pattern or inc.pattern
                new_min = inc.min_value if inc.min_value is not None else prev.min_value
                new_max = inc.max_value if inc.max_value is not None else prev.max_value
                new_enum = _merge_unique(prev.enum_values, inc.enum_values)
                new_multivalued = prev.multivalued or inc.multivalued
                new_examples = _merge_unique(prev.examples, inc.examples)
                new_obs = (
                    max(prev.observed_count, inc.observed_count)
                    if already_from_doc
                    else prev.observed_count + inc.observed_count
                )
                updated_spec = prev.model_copy(
                    update={
                        "value_type": new_vtype,
                        "value_type_name": new_vtype_name,
                        "description": new_desc,
                        "required": new_req,
                        "unit": new_unit,
                        "min_value": new_min,
                        "max_value": new_max,
                        "enum_values": new_enum,
                        "observed_count": new_obs,
                        "pattern": new_pattern,
                        "multivalued": new_multivalued,
                        "examples": new_examples,
                    }
                )
                if updated_spec != prev:
                    props_changed = True
                merged_props_map[nk] = updated_spec

        return sorted(merged_props_map.values(), key=lambda p: p.name.lower()), props_changed

    @classmethod
    def _merge_ontology_type(
        cls,
        *,
        cls_name: str,
        display_name: str,
        incoming_description: str,
        incoming_specs: list[PropertySpec],
        incoming_relations: list[str],
        target_domains: list[str],
        doc_id: str,
        existing_type: OntologyType | None,
        incoming_implements: list[str] | None = None,
        incoming_parent_type: str | None = None,
        incoming_primary_key: str | None = None,
        incoming_title_property: str | None = None,
        incoming_status: str | None = None,
        allow_overwrite_metadata: bool = False,
        explicit_prop_fields: dict[str, set[str]] | None = None,
    ) -> OntologyType:
        clean_implements = _merge_unique([], incoming_implements or [])
        clean_parent = (incoming_parent_type or "").strip() or None
        clean_pk = (incoming_primary_key or "").strip() or "id"
        clean_title_prop = (incoming_title_property or "").strip() or "name"
        clean_status = (
            incoming_status
            if incoming_status in {"active", "experimental", "deprecated"}
            else "active"
        )
        if existing_type is None:
            return OntologyType(
                name=cls_name,
                api_name=cls_name,
                display_name=display_name or cls_name,
                description=incoming_description,
                primary_key=clean_pk,
                title_property=clean_title_prop,
                properties=sorted(incoming_specs, key=lambda p: p.name.lower()),
                allowed_relations=sorted(set(incoming_relations)),
                implements=clean_implements,
                parent_type=clean_parent,
                domain_api_names=sorted(set(target_domains)),
                source_doc_ids=[doc_id],
                status=clean_status,
                locked=False,
                version=1,
            )

        already_from_doc = doc_id in existing_type.source_doc_ids
        merged_props, props_changed = cls._merge_property_spec_lists(
            existing_type.properties,
            incoming_specs,
            already_from_doc=already_from_doc,
            allow_overwrite=bool(allow_overwrite_metadata and not existing_type.locked),
            explicit_fields_by_prop=explicit_prop_fields,
        )
        merged_rels = sorted(_merge_unique(existing_type.allowed_relations, incoming_relations))
        merged_implements = _merge_unique(existing_type.implements, clean_implements)
        new_parent_type = existing_type.parent_type or clean_parent
        merged_domains = sorted(_merge_unique(existing_type.domain_api_names, target_domains))
        merged_docs = _merge_unique(existing_type.source_doc_ids, [doc_id])

        new_display = existing_type.display_name
        new_desc = existing_type.description
        new_pk = existing_type.primary_key
        new_title_prop = existing_type.title_property
        new_status = existing_type.status
        if not existing_type.locked:
            if display_name and display_name != cls_name and (
                allow_overwrite_metadata
                or not existing_type.display_name
                or existing_type.display_name == cls_name
            ):
                new_display = display_name
            if incoming_description and (
                allow_overwrite_metadata or not existing_type.description
            ):
                new_desc = incoming_description
            if incoming_primary_key and (
                allow_overwrite_metadata or existing_type.primary_key in {"", "id"}
            ):
                new_pk = clean_pk
            if incoming_title_property and (
                allow_overwrite_metadata or existing_type.title_property in {"", "name"}
            ):
                new_title_prop = clean_title_prop
            if incoming_status and (
                allow_overwrite_metadata or incoming_status == "deprecated"
            ):
                new_status = clean_status

        changed = (
            props_changed
            or merged_rels != existing_type.allowed_relations
            or merged_implements != existing_type.implements
            or new_parent_type != existing_type.parent_type
            or merged_domains != existing_type.domain_api_names
            or merged_docs != existing_type.source_doc_ids
            or new_display != existing_type.display_name
            or new_desc != existing_type.description
            or new_pk != existing_type.primary_key
            or new_title_prop != existing_type.title_property
            or new_status != existing_type.status
        )
        return existing_type.model_copy(
            update={
                "display_name": new_display,
                "description": new_desc,
                "primary_key": new_pk,
                "title_property": new_title_prop,
                "properties": merged_props,
                "allowed_relations": merged_rels,
                "implements": merged_implements,
                "parent_type": new_parent_type,
                "domain_api_names": merged_domains,
                "source_doc_ids": merged_docs,
                "status": new_status,
                "version": existing_type.version + (1 if changed else 0),
            }
        )

    @classmethod
    def _merge_ontology_interface(
        cls,
        *,
        iface_name: str,
        display_name: str,
        incoming_description: str,
        incoming_specs: list[PropertySpec],
        incoming_relations: list[str],
        incoming_extends: list[str],
        target_domains: list[str],
        doc_id: str,
        existing_iface: OntologyInterface | None,
    ) -> OntologyInterface:
        sorted_domains = sorted(set(target_domains))
        clean_extends = _merge_unique([], incoming_extends)
        if existing_iface is None:
            return OntologyInterface(
                id=iface_name,
                name=iface_name,
                api_name=iface_name,
                display_name=display_name or iface_name,
                domain=sorted_domains[0] if sorted_domains else "",
                domain_api_names=sorted_domains,
                description=incoming_description,
                properties=sorted(incoming_specs, key=lambda p: p.name.lower()),
                allowed_relations=sorted(set(incoming_relations)),
                extends=clean_extends,
                source_document_ids=[doc_id],
                version=1,
            )

        already_from_doc = doc_id in existing_iface.source_document_ids
        merged_props, props_changed = cls._merge_property_spec_lists(
            existing_iface.properties,
            incoming_specs,
            already_from_doc=already_from_doc,
        )
        merged_rels = sorted(_merge_unique(existing_iface.allowed_relations, incoming_relations))
        merged_extends = _merge_unique(existing_iface.extends, clean_extends)
        merged_domains = sorted(_merge_unique(existing_iface.domain_api_names, sorted_domains))
        merged_domain = existing_iface.domain or (merged_domains[0] if merged_domains else "")
        merged_docs = _merge_unique(existing_iface.source_document_ids, [doc_id])

        new_display = existing_iface.display_name
        if display_name and display_name != iface_name and (
            not existing_iface.display_name or existing_iface.display_name == iface_name
        ):
            new_display = display_name
        new_desc = existing_iface.description
        if incoming_description and (
            not existing_iface.description
            or len(incoming_description) > len(existing_iface.description)
        ):
            new_desc = incoming_description

        changed = (
            props_changed
            or merged_rels != existing_iface.allowed_relations
            or merged_extends != existing_iface.extends
            or merged_domains != existing_iface.domain_api_names
            or merged_domain != existing_iface.domain
            or merged_docs != existing_iface.source_document_ids
            or new_display != existing_iface.display_name
            or new_desc != existing_iface.description
        )
        return existing_iface.model_copy(
            update={
                "display_name": new_display,
                "domain": merged_domain,
                "domain_api_names": merged_domains,
                "description": new_desc,
                "properties": merged_props,
                "allowed_relations": merged_rels,
                "extends": merged_extends,
                "source_document_ids": merged_docs,
                "version": existing_iface.version + (1 if changed else 0),
            }
        )

    @staticmethod
    def _merge_ontology_value_type(
        *,
        vt_name: str,
        incoming_description: str,
        incoming_options: list[ValueTypeOption],
        target_domains: list[str],
        doc_id: str,
        existing_vt: OntologyValueType | None,
    ) -> OntologyValueType:
        sorted_domains = sorted(set(target_domains))
        if existing_vt is None:
            return OntologyValueType(
                id=vt_name,
                name=vt_name,
                api_name=vt_name,
                display_name=vt_name,
                domain=sorted_domains[0] if sorted_domains else "",
                domain_api_names=sorted_domains,
                description=incoming_description,
                base_type="string",
                permissible_values=list(incoming_options),
                source_document_ids=[doc_id],
                version=1,
            )

        opts_by_val: dict[str, ValueTypeOption] = {
            opt.value: opt for opt in existing_vt.permissible_values
        }
        opts_order = [opt.value for opt in existing_vt.permissible_values]
        opts_changed = False
        for inc in incoming_options:
            prev = opts_by_val.get(inc.value)
            if prev is None:
                opts_by_val[inc.value] = inc
                opts_order.append(inc.value)
                opts_changed = True
            else:
                new_desc = prev.description or inc.description
                new_meaning = prev.meaning or inc.meaning
                updated_opt = prev.model_copy(
                    update={"description": new_desc, "meaning": new_meaning}
                )
                if updated_opt != prev:
                    opts_changed = True
                opts_by_val[inc.value] = updated_opt

        merged_opts = [opts_by_val[val] for val in opts_order]
        merged_domains = sorted(_merge_unique(existing_vt.domain_api_names, sorted_domains))
        merged_domain = existing_vt.domain or (merged_domains[0] if merged_domains else "")
        merged_docs = _merge_unique(existing_vt.source_document_ids, [doc_id])
        new_desc = existing_vt.description
        if incoming_description and (
            not existing_vt.description
            or len(incoming_description) > len(existing_vt.description)
        ):
            new_desc = incoming_description

        changed = (
            opts_changed
            or merged_domains != existing_vt.domain_api_names
            or merged_domain != existing_vt.domain
            or merged_docs != existing_vt.source_document_ids
            or new_desc != existing_vt.description
        )
        return existing_vt.model_copy(
            update={
                "domain": merged_domain,
                "domain_api_names": merged_domains,
                "description": new_desc,
                "permissible_values": merged_opts,
                "source_document_ids": merged_docs,
                "version": existing_vt.version + (1 if changed else 0),
            }
        )

    @staticmethod
    def _extract_entity_properties(
        ent: dict[str, Any], relation_slot_names: set[str]
    ) -> dict[str, Any]:
        """Support both nested `properties: {...}` and flattened LinkML slots."""
        props: dict[str, Any] = {}
        nested = ent.get("properties")
        if isinstance(nested, dict):
            for k, v in nested.items():
                key = str(k).strip()
                if key:
                    props[key] = _sanitize_yaml_value(v)

        for k, v in ent.items():
            key = str(k).strip()
            if not key or key in _ENTITY_META_SLOTS or key in relation_slot_names:
                continue
            if key not in props:
                props[key] = _sanitize_yaml_value(v)
        return props

    def _find_existing_entity(
        self,
        *,
        name: str,
        entity_type: str,
        aliases: list[str],
        alias_index: dict[str, EntityInstance],
        raw_id: str = "",
        primary_key_value: str = "",
    ) -> EntityInstance | None:
        # 1. 显式传入既有 MCP 持久化实体 ID 时优先直接定位
        if raw_id:
            found_by_id = self.graph_store.get_entity(raw_id)
            if found_by_id is not None:
                return found_by_id

        # 2. 按 Palantir 范式的 `(ObjectType, primary_key_value)` 在物理实体表中定位
        if primary_key_value and entity_type:
            pk_ent_id = self.graph_store.relational.find_entity_id_by_primary_key(
                entity_type, primary_key_value
            )
            if pk_ent_id:
                found_by_pk = self.graph_store.get_entity(pk_ent_id)
                if found_by_pk is not None:
                    return found_by_pk

        # 3. Exact store lookup by name (+ type first, then any type)
        found = self.graph_store.get_entity_by_name(name, entity_type=entity_type)
        if found is not None:
            return found
        found = self.graph_store.get_entity_by_name(name)
        if found is not None:
            return found

        # 4. Normalized name against existing alias index
        norm_name = normalize_entity_name(name)
        if norm_name in alias_index:
            return alias_index[norm_name]

        # 5. Incoming aliases against store & alias index
        for alias in aliases:
            found = self.graph_store.get_entity_by_name(alias)
            if found is not None:
                return found
            norm_alias = normalize_entity_name(alias)
            if norm_alias in alias_index:
                return alias_index[norm_alias]

        return None

    @staticmethod
    def _index_entity_lookup(
        lookup: dict[str, EntityInstance],
        entity: EntityInstance,
        extra_keys: list[str] | None = None,
    ) -> None:
        candidates = [entity.id, entity.name, *entity.aliases, *(extra_keys or [])]
        for raw_key in candidates:
            cleaned = str(raw_key or "").strip()
            if not cleaned:
                continue
            lookup[cleaned] = entity
            lookup[cleaned.lower()] = entity
            norm = normalize_entity_name(cleaned)
            if norm:
                lookup[norm] = entity

    def _resolve_entity_ref(
        self,
        ref: str,
        entity_lookup: dict[str, EntityInstance],
        existing_alias_index: dict[str, EntityInstance],
    ) -> EntityInstance | None:
        cleaned = ref.strip()
        if not cleaned:
            return None
        norm = normalize_entity_name(cleaned)
        for key in (cleaned, cleaned.lower(), norm):
            if key in entity_lookup:
                return entity_lookup[key]
        found = self.graph_store.get_entity(cleaned)
        if found is not None:
            return found
        found = self.graph_store.get_entity_by_name(cleaned)
        if found is not None:
            return found
        for key in (cleaned, cleaned.lower(), norm):
            if key in existing_alias_index:
                return existing_alias_index[key]
        return None

    def _import_rules(
        self,
        *,
        doc_id: str,
        schema_dict: dict[str, Any],
        data_dict: dict[str, Any],
    ) -> tuple[int, list[str]]:
        warnings: list[str] = []
        raw_rules: list[dict[str, Any]] = []
        seen_rule_keys: set[str] = set()

        data_rules = data_dict.get("rules")
        has_data_rules = isinstance(data_rules, list) and any(
            isinstance(r, dict) for r in data_rules
        )
        if has_data_rules:
            for r in data_rules:
                if not isinstance(r, dict):
                    continue
                raw_rules.append(r)
                r_key = normalize_entity_name(str(r.get("name") or r.get("title") or ""))
                if r_key:
                    seen_rule_keys.add(r_key)

        for s_rule in extract_schema_rules(schema_dict):
            r_title = str(s_rule.get("title") or s_rule.get("description") or "").strip()
            r_key = normalize_entity_name(r_title)
            if r_key and r_key in seen_rule_keys:
                continue
            if r_key:
                seen_rule_keys.add(r_key)
            condition_parts = [s_rule.get("preconditions", "")]
            action_text = s_rule.get("postconditions") or s_rule.get("description") or ""
            if s_rule.get("elseconditions"):
                action_text = (
                    f"{action_text} (else: {s_rule['elseconditions']})"
                    if action_text
                    else f"else: {s_rule['elseconditions']}"
                )
            cls_name = str(s_rule.get("class_name") or "").strip()
            s_subjects = _extract_string_list(s_rule.get("subject_entities"))
            if cls_name and cls_name not in s_subjects:
                s_subjects.append(cls_name)
            raw_rules.append(
                {
                    "name": r_title,
                    "rule_type": s_rule.get("rule_type") or "business_rule",
                    "modality": s_rule.get("modality") or "must",
                    "status": s_rule.get("status") or "active",
                    "condition": "; ".join(p for p in condition_parts if p),
                    "action": action_text,
                    "subject_entities": s_subjects,
                    "evidence_excerpt": s_rule.get("evidence_excerpt") or "",
                }
            )

        if not raw_rules:
            return 0, warnings

        existing_rules = self.graph_store.list_rules(document_id=doc_id)
        merged_by_name: dict[str, OntologyRule] = {}
        for r in existing_rules:
            key = normalize_entity_name(r.name)
            if key:
                merged_by_name[key] = r

        upserted = 0
        for raw in raw_rules:
            action = unicodedata.normalize("NFKC", str(raw.get("action") or "")).strip()
            name = unicodedata.normalize(
                "NFKC", str(raw.get("name") or raw.get("title") or "")
            ).strip()
            if not name:
                name = action[:60].strip()
            if not name:
                warnings.append("Skipped rule with empty name and action.")
                continue

            modality, mod_warn = _normalize_rule_modality(raw.get("modality"))
            if mod_warn:
                warnings.append(mod_warn)
            status, st_warn = _normalize_rule_status(raw.get("status"))
            if st_warn:
                warnings.append(st_warn)
            rule_type = _normalize_snake_label(raw.get("rule_type"), "business_rule")
            condition = unicodedata.normalize("NFKC", str(raw.get("condition") or "")).strip()
            subjects = _extract_string_list(raw.get("subject_entities"))
            evidence = unicodedata.normalize(
                "NFKC", str(raw.get("evidence_excerpt") or raw.get("evidence") or "")
            ).strip()[:200]
            confidence = _clamp_confidence(raw.get("confidence"), default=0.8)

            norm_key = normalize_entity_name(name)
            prev = merged_by_name.get(norm_key)
            if prev is not None:
                merged_by_name[norm_key] = prev.model_copy(
                    update={
                        "rule_type": rule_type or prev.rule_type,
                        "modality": modality,
                        "status": status,
                        "condition": condition or prev.condition,
                        "action": action or prev.action,
                        "subject_entities": _merge_unique(prev.subject_entities, subjects),
                        "evidence_excerpt": evidence or prev.evidence_excerpt,
                        "confidence": max(prev.confidence, confidence),
                    }
                )
            else:
                merged_by_name[norm_key] = OntologyRule(
                    id=str(raw.get("id") or "").strip() or str(uuid.uuid4()),
                    document_id=doc_id,
                    name=name,
                    rule_type=rule_type,
                    modality=modality,
                    status=status,
                    condition=condition,
                    action=action,
                    subject_entities=subjects,
                    evidence_excerpt=evidence,
                    confidence=confidence,
                )
            upserted += 1

        if upserted > 0:
            self.graph_store.replace_document_rules(doc_id, list(merged_by_name.values()))
        return upserted, warnings

    def _import_constraints(
        self,
        *,
        doc_id: str,
        data_dict: dict[str, Any],
        schema_dict: dict[str, Any] | None = None,
    ) -> tuple[int, list[str]]:
        warnings: list[str] = []
        raw_explicit = data_dict.get("constraints")
        raw_constraints: list[dict[str, Any]] = (
            [c for c in raw_explicit if isinstance(c, dict)]
            if isinstance(raw_explicit, list)
            else []
        )

        # 兼容解析 schema annotations.ontology_constraints / annotations.constraints
        if isinstance(schema_dict, dict):
            s_ann = (
                schema_dict.get("annotations")
                if isinstance(schema_dict.get("annotations"), dict)
                else {}
            )
            for ann_ckey in ("ontology_constraints", "constraints"):
                ann_cons = s_ann.get(ann_ckey)
                if isinstance(ann_cons, list):
                    for item in ann_cons:
                        if isinstance(item, dict):
                            desc_txt = str(item.get("description") or "").strip()
                            cname = str(
                                item.get("name") or item.get("title") or item.get("id") or ""
                            ).strip()
                            raw_constraints.append(
                                {
                                    **item,
                                    "name": cname or desc_txt[:60],
                                    "constraint_type": item.get("constraint_type") or "policy",
                                    "expression": str(item.get("expression") or desc_txt).strip(),
                                    "evidence_excerpt": str(
                                        item.get("evidence_excerpt") or desc_txt
                                    ).strip(),
                                    "severity": item.get("severity") or "hard",
                                    "status": item.get("status") or "active",
                                }
                            )
                        elif isinstance(item, str) and item.strip():
                            text = item.strip()
                            raw_constraints.append(
                                {
                                    "name": text[:60],
                                    "constraint_type": "policy",
                                    "expression": text,
                                    "evidence_excerpt": text,
                                    "severity": "hard",
                                    "status": "active",
                                }
                            )

        # Build entity -> class lookup from data_dict + graph store so explicit instance constraints
        # deduplicate cleanly against their class's schema-derived constraints.
        entity_to_class: dict[str, str] = {}
        raw_entities = _extract_data_entities(data_dict)
        if isinstance(raw_entities, list):
            for ent in raw_entities:
                if not isinstance(ent, dict):
                    continue
                e_type = _extract_entity_type(ent)
                for key_cand in (
                    _extract_entity_name(ent),
                    ent.get("id"),
                    *_extract_string_list(ent.get("aliases")),
                ):
                    norm_k = normalize_entity_name(str(key_cand or ""))
                    if norm_k:
                        entity_to_class[norm_k] = e_type
        for existing_ent in self.graph_store.list_entities():
            for key_cand in (existing_ent.name, existing_ent.id, *existing_ent.aliases):
                norm_k = normalize_entity_name(str(key_cand or ""))
                if norm_k and norm_k not in entity_to_class:
                    entity_to_class[norm_k] = existing_ent.entity_type

        existing_constraints = self.graph_store.list_constraints(document_id=doc_id)
        merged_by_name: dict[str, OntologyConstraint] = {}
        for c in existing_constraints:
            key = normalize_entity_name(c.name)
            if key:
                merged_by_name[key] = c

        explicit_semantic_keys: set[tuple[str, str, str, str]] = set()
        explicit_expr_keys: set[tuple[str, str]] = set()
        explicit_names: set[str] = set()

        def _process_raw_constraint(
            raw: dict[str, Any], *, is_derived: bool = False
        ) -> bool:
            target_entity = unicodedata.normalize(
                "NFKC", str(raw.get("target_entity") or raw.get("entity") or "")
            ).strip()
            target_property = unicodedata.normalize(
                "NFKC",
                str(raw.get("target_property") or raw.get("property") or raw.get("slot") or ""),
            ).strip()
            operator, op_warn = _normalize_constraint_operator(raw.get("operator"))
            if op_warn and not is_derived:
                warnings.append(op_warn)
            severity, sev_warn = _normalize_constraint_severity(raw.get("severity"))
            if sev_warn and not is_derived:
                warnings.append(sev_warn)
            status, st_warn = _normalize_rule_status(raw.get("status"))
            if st_warn and not is_derived:
                warnings.append(st_warn)
            constraint_type = _normalize_snake_label(raw.get("constraint_type"), "threshold")

            raw_val = _sanitize_yaml_value(raw.get("value"))
            if isinstance(raw_val, list):
                value_str = ", ".join(str(x).strip() for x in raw_val if str(x or "").strip())
            elif raw_val is None:
                value_str = ""
            else:
                value_str = unicodedata.normalize("NFKC", str(raw_val)).strip()

            expression = unicodedata.normalize("NFKC", str(raw.get("expression") or "")).strip()
            if not expression and (target_property or operator or value_str):
                expression = " ".join(p for p in (target_property, operator, value_str) if p)

            name = unicodedata.normalize(
                "NFKC", str(raw.get("name") or raw.get("title") or "")
            ).strip()
            if not name:
                name = " ".join(
                    p for p in (target_entity, target_property, operator, value_str) if p
                ).strip() or expression[:60]
            if not name:
                if not is_derived:
                    warnings.append("Skipped constraint with empty name and expression.")
                return False

            norm_name = normalize_entity_name(name)
            norm_ent = normalize_entity_name(target_entity)
            class_scope = entity_to_class.get(norm_ent, target_entity)
            norm_cls = normalize_entity_name(class_scope)
            norm_prop = normalize_property_key(target_property)
            norm_val = _normalize_constraint_dedup_value(operator, value_str)
            sem_key = (norm_cls, norm_prop, operator, norm_val)
            expr_key = (norm_cls, normalize_entity_name(expression))

            if is_derived:
                if norm_name in explicit_names or sem_key in explicit_semantic_keys:
                    return False
                if expression and expr_key in explicit_expr_keys:
                    return False
            else:
                if norm_name:
                    explicit_names.add(norm_name)
                if norm_prop and (operator or norm_val):
                    explicit_semantic_keys.add(sem_key)
                if expression:
                    explicit_expr_keys.add(expr_key)

            evidence = unicodedata.normalize(
                "NFKC", str(raw.get("evidence_excerpt") or raw.get("evidence") or "")
            ).strip()[:200]
            confidence = _clamp_confidence(
                raw.get("confidence"), default=0.75 if is_derived else 0.8
            )

            prev = merged_by_name.get(norm_name)
            if prev is not None:
                merged_by_name[norm_name] = prev.model_copy(
                    update={
                        "constraint_type": constraint_type or prev.constraint_type,
                        "target_entity": target_entity or prev.target_entity,
                        "target_property": target_property or prev.target_property,
                        "operator": operator or prev.operator,
                        "value": value_str or prev.value,
                        "expression": expression or prev.expression,
                        "severity": severity,
                        "status": status,
                        "evidence_excerpt": evidence or prev.evidence_excerpt,
                        "confidence": max(prev.confidence, confidence),
                    }
                )
            else:
                merged_by_name[norm_name] = OntologyConstraint(
                    id=str(raw.get("id") or "").strip() or str(uuid.uuid4()),
                    document_id=doc_id,
                    name=name,
                    constraint_type=constraint_type,
                    target_entity=target_entity,
                    target_property=target_property,
                    operator=operator,
                    value=value_str,
                    expression=expression,
                    severity=severity,
                    status=status,
                    evidence_excerpt=evidence,
                    confidence=confidence,
                )
            return True

        upserted = 0
        for raw in raw_constraints:
            if _process_raw_constraint(raw, is_derived=False):
                upserted += 1

        if isinstance(schema_dict, dict):
            classes_dict = (
                schema_dict.get("classes") if isinstance(schema_dict.get("classes"), dict) else {}
            )
            slots_dict = (
                schema_dict.get("slots") if isinstance(schema_dict.get("slots"), dict) else {}
            )
            enums_dict = (
                schema_dict.get("enums") if isinstance(schema_dict.get("enums"), dict) else {}
            )
            default_range = str(schema_dict.get("default_range") or "string").strip() or "string"

            for cls_name, cls_def in classes_dict.items():
                cls_key = str(cls_name).strip()
                if not cls_key or cls_key in _HELPER_CLASS_NAMES:
                    continue
                cls_mapping = cls_def if isinstance(cls_def, dict) else {}
                if (
                    bool(cls_mapping.get("tree_root"))
                    or bool(cls_mapping.get("abstract"))
                    or bool(cls_mapping.get("mixin"))
                ):
                    continue

                ordered_slot_names, merged_usage, inline_attributes = _collect_schema_slot_defs(
                    cls_key, classes_dict, slots_dict
                )
                for slot_name in ordered_slot_names:
                    if slot_name in _ENTITY_META_SLOTS:
                        continue
                    top_def = slots_dict.get(slot_name)
                    slot_def = dict(top_def) if isinstance(top_def, dict) else {}
                    if slot_name in inline_attributes:
                        slot_def = {**slot_def, **inline_attributes[slot_name]}
                    usage_def = merged_usage.get(slot_name, {})

                    rng = str(
                        usage_def.get("range") or slot_def.get("range") or default_range
                    ).strip()
                    if rng in classes_dict and rng not in enums_dict:
                        continue

                    min_val = _to_optional_float(
                        usage_def["minimum_value"]
                        if usage_def.get("minimum_value") is not None
                        else slot_def.get("minimum_value")
                    )
                    max_val = _to_optional_float(
                        usage_def["maximum_value"]
                        if usage_def.get("maximum_value") is not None
                        else slot_def.get("maximum_value")
                    )
                    required = bool(
                        usage_def["required"]
                        if usage_def.get("required") is not None
                        else slot_def.get("required", False)
                    )
                    pattern = str(usage_def.get("pattern") or slot_def.get("pattern") or "").strip()

                    derived_items: list[dict[str, Any]] = []
                    if min_val is not None:
                        derived_items.append(
                            {
                                "name": f"{cls_key}.{slot_name} >= {min_val:g}",
                                "constraint_type": "threshold",
                                "target_entity": cls_key,
                                "target_property": slot_name,
                                "operator": ">=",
                                "value": f"{min_val:g}",
                                "expression": f"{slot_name} >= {min_val:g}",
                                "severity": "hard",
                                "status": "active",
                            }
                        )
                    if max_val is not None:
                        derived_items.append(
                            {
                                "name": f"{cls_key}.{slot_name} <= {max_val:g}",
                                "constraint_type": "threshold",
                                "target_entity": cls_key,
                                "target_property": slot_name,
                                "operator": "<=",
                                "value": f"{max_val:g}",
                                "expression": f"{slot_name} <= {max_val:g}",
                                "severity": "hard",
                                "status": "active",
                            }
                        )
                    if required:
                        derived_items.append(
                            {
                                "name": f"{cls_key}.{slot_name} required",
                                "constraint_type": "required",
                                "target_entity": cls_key,
                                "target_property": slot_name,
                                "operator": "required",
                                "value": "true",
                                "expression": f"{slot_name} is required",
                                "severity": "hard",
                                "status": "active",
                            }
                        )
                    if pattern:
                        derived_items.append(
                            {
                                "name": f"{cls_key}.{slot_name} pattern",
                                "constraint_type": "pattern",
                                "target_entity": cls_key,
                                "target_property": slot_name,
                                "operator": "",
                                "value": pattern,
                                "expression": f"{slot_name} matches /{pattern}/",
                                "severity": "hard",
                                "status": "active",
                            }
                        )
                    if rng in enums_dict:
                        enum_vals = _extract_enum_values(enums_dict.get(rng))
                        if enum_vals:
                            derived_items.append(
                                {
                                    "name": f"{cls_key}.{slot_name} in {rng}",
                                    "constraint_type": "enum",
                                    "target_entity": cls_key,
                                    "target_property": slot_name,
                                    "operator": "in",
                                    "value": enum_vals,
                                    "expression": f"{slot_name} in [{', '.join(enum_vals)}]",
                                    "severity": "soft",
                                    "status": "active",
                                }
                            )

                    # Round-trip doc-tor's own annotations.constraint_expressions
                    seen_ann_exprs: set[str] = set()
                    for container in (usage_def, slot_def):
                        ann = container.get("annotations")
                        if not isinstance(ann, dict):
                            continue
                        ann_exprs = ann.get("constraint_expressions")
                        if isinstance(ann_exprs, list):
                            for expr_item in ann_exprs:
                                expr_str = str(expr_item or "").strip()
                                if not expr_str or expr_str in seen_ann_exprs:
                                    continue
                                seen_ann_exprs.add(expr_str)
                                derived_items.append(
                                    {
                                        "name": f"{cls_key}.{slot_name}: {expr_str[:60]}",
                                        "constraint_type": "expression",
                                        "target_entity": cls_key,
                                        "target_property": slot_name,
                                        "operator": "",
                                        "value": "",
                                        "expression": expr_str,
                                        "severity": "hard",
                                        "status": "active",
                                    }
                                )
                        elif isinstance(ann_exprs, dict):
                            for ek, ev in ann_exprs.items():
                                expr_str = str(ev or ek or "").strip()
                                if not expr_str or expr_str in seen_ann_exprs:
                                    continue
                                seen_ann_exprs.add(expr_str)
                                derived_items.append(
                                    {
                                        "name": str(ek or expr_str[:60]).strip(),
                                        "constraint_type": "expression",
                                        "target_entity": cls_key,
                                        "target_property": slot_name,
                                        "operator": "",
                                        "value": "",
                                        "expression": expr_str,
                                        "severity": "hard",
                                        "status": "active",
                                    }
                                )

                    for item in derived_items:
                        if _process_raw_constraint(item, is_derived=True):
                            upserted += 1

        if upserted > 0:
            self.graph_store.replace_document_constraints(doc_id, list(merged_by_name.values()))
        return upserted, warnings

    def _import_actions_and_functions(
        self,
        *,
        doc_id: str,
        schema_dict: dict[str, Any],
        data_dict: dict[str, Any],
        domain_api_names: list[str],
    ) -> tuple[int, int]:
        """解析并持久化 Palantir 动力学层的 ActionTypes 与 Functions 定义。"""
        s_ann = (
            schema_dict.get("annotations")
            if isinstance(schema_dict.get("annotations"), dict)
            else {}
        )
        raw_actions: list[dict[str, Any]] = []
        for container, keys in (
            (s_ann, ("ontology_actions", "actions", "action_types")),
            (schema_dict, ("actions", "action_types")),
            (data_dict, ("actions", "action_types")),
        ):
            if not isinstance(container, dict):
                continue
            for key in keys:
                val = container.get(key)
                if isinstance(val, list):
                    raw_actions.extend(x for x in val if isinstance(x, dict))

        def _parse_action_parameters(raw_params: Any) -> list[PropertySpec]:
            parsed: list[PropertySpec] = []
            if isinstance(raw_params, list):
                for p in raw_params:
                    if isinstance(p, str) and p.strip():
                        parsed.append(PropertySpec(name=p.strip(), value_type="string"))
                    elif isinstance(p, dict):
                        p_name = str(p.get("name") or p.get("key") or "").strip()
                        if not p_name:
                            continue
                        raw_vt = str(
                            p.get("value_type") or p.get("type") or p.get("range") or "string"
                        ).strip()
                        vt = _RANGE_TO_VALUE_TYPE.get(raw_vt.lower(), raw_vt or "string")
                        parsed.append(
                            PropertySpec(
                                name=p_name,
                                value_type=vt,
                                description=str(p.get("description") or "").strip(),
                                required=bool(p.get("required", False)),
                                unit=str(p.get("unit") or "").strip(),
                                pattern=str(p.get("pattern") or "").strip(),
                                multivalued=bool(p.get("multivalued", False)),
                                enum_values=_extract_string_list(p.get("enum_values")),
                            )
                        )
            elif isinstance(raw_params, dict):
                for p_name, p_val in raw_params.items():
                    clean_name = str(p_name).strip()
                    if not clean_name:
                        continue
                    if isinstance(p_val, dict):
                        raw_vt = str(
                            p_val.get("value_type")
                            or p_val.get("type")
                            or p_val.get("range")
                            or "string"
                        ).strip()
                        vt = _RANGE_TO_VALUE_TYPE.get(raw_vt.lower(), raw_vt or "string")
                        parsed.append(
                            PropertySpec(
                                name=clean_name,
                                value_type=vt,
                                description=str(p_val.get("description") or "").strip(),
                                required=bool(p_val.get("required", False)),
                                unit=str(p_val.get("unit") or "").strip(),
                            )
                        )
                    else:
                        raw_vt = str(p_val or "string").strip()
                        vt = _RANGE_TO_VALUE_TYPE.get(raw_vt.lower(), raw_vt or "string")
                        parsed.append(PropertySpec(name=clean_name, value_type=vt))
            return sorted(parsed, key=lambda ps: ps.name.lower())

        actions_upserted = 0
        for item in raw_actions:
            name = str(item.get("name") or item.get("api_name") or item.get("id") or "").strip()
            if not name:
                continue
            targets = _extract_string_list(
                item.get("target_object_types") or item.get("targets") or item.get("target")
            )
            effect = str(item.get("effect") or "").strip()
            desc = str(item.get("description") or effect).strip()
            disp = str(item.get("display_name") or item.get("title") or name).strip()
            incoming_params = _parse_action_parameters(item.get("parameters"))
            existing = self.graph_store.get_action_type(name)
            if existing is None:
                act = OntologyActionType(
                    name=name,
                    api_name=name,
                    display_name=disp,
                    description=desc,
                    target_object_types=sorted(set(targets)),
                    effect=effect,
                    parameters=incoming_params,
                    domain_api_names=sorted(set(domain_api_names)),
                    source_doc_ids=[doc_id],
                    version=1,
                )
            else:
                merged_targets = sorted(_merge_unique(existing.target_object_types, targets))
                merged_domains = sorted(_merge_unique(existing.domain_api_names, domain_api_names))
                merged_docs = _merge_unique(existing.source_doc_ids, [doc_id])
                merged_params, params_changed = self._merge_property_spec_lists(
                    existing.parameters,
                    incoming_params,
                    already_from_doc=(doc_id in existing.source_doc_ids),
                    allow_overwrite=False,
                )
                new_desc = (
                    desc if len(desc) > len(existing.description) else existing.description
                )
                new_effect = effect if len(effect) > len(existing.effect) else existing.effect
                changed = (
                    params_changed
                    or merged_targets != existing.target_object_types
                    or merged_domains != existing.domain_api_names
                    or merged_docs != existing.source_doc_ids
                    or new_desc != existing.description
                    or new_effect != existing.effect
                )
                act = existing.model_copy(
                    update={
                        "description": new_desc,
                        "effect": new_effect,
                        "target_object_types": merged_targets,
                        "parameters": merged_params,
                        "domain_api_names": merged_domains,
                        "source_doc_ids": merged_docs,
                        "version": existing.version + (1 if changed else 0),
                    }
                )
            self.graph_store.upsert_action_type(act)
            actions_upserted += 1

        raw_funcs: list[dict[str, Any]] = []
        for container, keys in (
            (s_ann, ("ontology_functions", "functions")),
            (schema_dict, ("functions",)),
            (data_dict, ("functions",)),
        ):
            if not isinstance(container, dict):
                continue
            for key in keys:
                val = container.get(key)
                if isinstance(val, list):
                    raw_funcs.extend(x for x in val if isinstance(x, dict))

        funcs_upserted = 0
        for item in raw_funcs:
            name = str(item.get("name") or item.get("api_name") or item.get("id") or "").strip()
            if not name:
                continue
            inputs = _extract_string_list(
                item.get("input_types") or item.get("inputs") or item.get("input")
            )
            output_t = str(item.get("output_type") or item.get("output") or "").strip()
            desc = str(item.get("description") or "").strip()
            disp = str(item.get("display_name") or item.get("title") or name).strip()
            existing_fn = self.graph_store.get_function(name)
            if existing_fn is None:
                fn = OntologyFunction(
                    name=name,
                    api_name=name,
                    display_name=disp,
                    description=desc,
                    input_types=inputs,
                    output_type=output_t,
                    domain_api_names=sorted(set(domain_api_names)),
                    source_doc_ids=[doc_id],
                    version=1,
                )
            else:
                merged_inputs = _merge_unique(existing_fn.input_types, inputs)
                merged_domains = sorted(
                    _merge_unique(existing_fn.domain_api_names, domain_api_names)
                )
                merged_docs = _merge_unique(existing_fn.source_doc_ids, [doc_id])
                new_desc = (
                    desc if len(desc) > len(existing_fn.description) else existing_fn.description
                )
                new_output = output_t or existing_fn.output_type
                changed = (
                    merged_inputs != existing_fn.input_types
                    or new_output != existing_fn.output_type
                    or merged_domains != existing_fn.domain_api_names
                    or merged_docs != existing_fn.source_doc_ids
                    or new_desc != existing_fn.description
                )
                fn = existing_fn.model_copy(
                    update={
                        "description": new_desc,
                        "input_types": merged_inputs,
                        "output_type": new_output,
                        "domain_api_names": merged_domains,
                        "source_doc_ids": merged_docs,
                        "version": existing_fn.version + (1 if changed else 0),
                    }
                )
            self.graph_store.upsert_function(fn)
            funcs_upserted += 1

        return actions_upserted, funcs_upserted
