"""Flat Google Drive offline-agent LinkML handoff protocol constants and specification renderer."""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Any, Literal

import yaml

TASK_LIST_FILENAME = "task-list.json"
TASK_LIST_FILENAMES: tuple[str, ...] = ("task-list.json", "task_list.json")
LINKML_ARTIFACT_REJECT_MESSAGE = (
    "检测到 LinkML YAML 格式文件，该文件属于本体模型定义文件，"
    "不能作为待处理原文档上传或处理；请将其放入 Google Drive 同步目录"
    "并执行「同步 LinkML」导入本地数据库。"
)

YamlArtifactKind = Literal[
    "linkml_schema",
    "linkml_data",
    "linkml_bundle",
    "plain_yaml",
    "not_yaml",
]
LINKML_ARTIFACT_KINDS: frozenset[str] = frozenset(
    {"linkml_schema", "linkml_data", "linkml_bundle"}
)
_LINKML_OUTPUT_DIR_NAMES: frozenset[str] = frozenset({"linkml", "linklm"})

_EXACT_HANDOFF_FILENAMES: frozenset[str] = frozenset(
    {
        "manifest.json",
        "agent_protocol.md",
        "task-list.json",
        "task_list.json",
    }
)
_LINKML_SCHEMA_SUFFIXES: tuple[str, ...] = (
    ".schema.linkml.yaml",
    ".schema.linkml.yml",
)
_LINKML_GENERIC_SUFFIXES: tuple[str, ...] = (
    ".linkml.yaml",
    ".linkml.yml",
)
_LINKML_DATA_SUFFIXES: tuple[str, ...] = (
    ".data.yaml",
    ".data.yml",
)
_HANDOFF_SUFFIXES: tuple[str, ...] = (
    *_LINKML_SCHEMA_SUFFIXES,
    *_LINKML_GENERIC_SUFFIXES,
    *_LINKML_DATA_SUFFIXES,
)
_EXTRA_LINKML_STRIP_SUFFIXES: tuple[str, ...] = (
    ".schema.yaml",
    ".schema.yml",
    "_schema.yaml",
    "_schema.yml",
    "-schema.yaml",
    "-schema.yml",
    "_linkml.yaml",
    "_linkml.yml",
    "_data.yaml",
    "_data.yml",
)
_YAML_EXTENSIONS: tuple[str, ...] = (".yaml", ".yml")
_LINKML_STRIP_SUFFIXES: tuple[str, ...] = tuple(
    sorted(
        (*_HANDOFF_SUFFIXES, *_EXTRA_LINKML_STRIP_SUFFIXES, *_YAML_EXTENSIONS),
        key=len,
        reverse=True,
    )
)
_MAX_YAML_SNIFF_BYTES = 256 * 1024
_SCHEMA_INDICATOR_KEYS: frozenset[str] = frozenset(
    {"id", "prefixes", "slots", "enums", "default_prefix", "imports"}
)
_DATA_PRIMARY_KEYS: tuple[str, ...] = (
    "entities",
    "objects",
    "object_instances",
    "stateful_links",
    "links",
    "link_instances",
    "rules",
    "constraints",
)
_DATA_META_KEYS: frozenset[str] = frozenset(
    {"schema_id", "document_id", "source_document", "title"}
)
_DATA_ITEM_HINT_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "primary_key",
        "primary_key_value",
        "name",
        "title",
        "type",
        "entity_type",
        "object_type",
        "source_entity",
        "source_object",
        "target_entity",
        "target_object",
        "relation_type",
        "link_type",
        "rule_type",
        "modality",
        "constraint_type",
        "operator",
        "expression",
    }
)


def is_task_list_file(name_or_path: str) -> bool:
    """Return True if ``name_or_path`` denotes ``task-list.json`` or ``task_list.json``."""
    raw = (name_or_path or "").strip().replace("\\", "/")
    if not raw:
        return False
    base = Path(raw).name.strip().lower()
    return base in TASK_LIST_FILENAMES


def is_handoff_control_file(name: str) -> bool:
    """Return True if ``name`` is a Drive handoff control file (manifest, protocol, task list)."""
    raw = (name or "").strip().replace("\\", "/")
    if not raw:
        return False
    base = Path(raw).name.strip().lower()
    return base in _EXACT_HANDOFF_FILENAMES


def is_linkml_output_dir(name: str) -> bool:
    """Return True if ``name`` (or its final path segment) denotes a ``LinkML``/``LinkLM`` dir."""
    raw = (name or "").strip().replace("\\", "/").strip("/")
    if not raw:
        return False
    tail = raw.rsplit("/", 1)[-1].strip().lower()
    return tail in _LINKML_OUTPUT_DIR_NAMES


def is_linkml_artifact_kind(kind: str) -> bool:
    """Return True if ``kind`` represents a LinkML schema, data, or bundle artifact."""
    return (kind or "").strip().lower() in LINKML_ARTIFACT_KINDS


def normalize_content_hash(value: str | None) -> str:
    """Normalize a content hash by stripping whitespace/case and any ``sha256:`` prefix."""
    cleaned = (value or "").strip().lower()
    if cleaned.startswith("sha256:"):
        return cleaned[len("sha256:") :].strip()
    return cleaned


def extract_source_stem_for_linkml(filename: str) -> str:
    """Extract normalized NFC lowercase stem from a source filename for LinkML matching.

    Preserves Chinese characters, spaces, and multiple dots (e.g. ``2026.01.报告.pdf`` ->
    ``2026.01.报告``).
    """
    raw = (filename or "").strip().replace("\\", "/")
    if not raw:
        return ""
    base = unicodedata.normalize("NFC", Path(raw).name).strip()
    if not base:
        return ""
    stem = Path(base).stem if Path(base).suffix else base
    return stem.strip().lower()


def extract_linkml_artifact_stem(filename: str) -> str:
    """Extract normalized NFC lowercase stem from a LinkML YAML artifact filename."""
    raw = (filename or "").strip().replace("\\", "/")
    if not raw:
        return ""
    base = unicodedata.normalize("NFC", Path(raw).name).strip()
    if not base:
        return ""
    lowered = base.lower()
    for suffix in _LINKML_STRIP_SUFFIXES:
        if lowered.endswith(suffix) and len(base) > len(suffix):
            return base[: -len(suffix)].strip().lower()
    return lowered


def _in_linkml_subdir(parent_dir_name: str | None, rel_path: str | None) -> bool:
    if parent_dir_name and is_linkml_output_dir(parent_dir_name):
        return True
    if rel_path:
        parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
        for seg in parts[:-1]:
            if is_linkml_output_dir(seg):
                return True
    return False


def _sniff_yaml_mapping(raw_bytes: bytes) -> dict[str, Any] | None:
    if not raw_bytes:
        return None
    truncated = len(raw_bytes) > _MAX_YAML_SNIFF_BYTES
    sample = raw_bytes[:_MAX_YAML_SNIFF_BYTES]
    text = ""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = sample.decode(encoding, errors="ignore" if truncated else "strict")
            break
        except UnicodeDecodeError:
            continue
    if not text.strip():
        return None
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        if not truncated or "\n" not in text:
            return None
        trimmed = text.rsplit("\n", 1)[0]
        try:
            loaded = yaml.safe_load(trimmed)
        except yaml.YAMLError:
            return None
    return loaded if isinstance(loaded, dict) else None


def _has_linkml_data_structure(payload: dict[str, Any]) -> bool:
    present_keys = [k for k in _DATA_PRIMARY_KEYS if k in payload]
    if not present_keys:
        return False
    if any(k in payload and payload.get(k) not in (None, "") for k in _DATA_META_KEYS):
        return True
    for key in present_keys:
        val = payload.get(key)
        if not isinstance(val, list) or not val:
            continue
        if any(
            isinstance(item, dict) and any(hk in item for hk in _DATA_ITEM_HINT_KEYS)
            for item in val
        ):
            return True
    return False


def _classify_yaml_mapping(
    payload: dict[str, Any],
) -> Literal["linkml_schema", "linkml_data", "linkml_bundle", "plain_yaml"]:
    is_schema = isinstance(payload.get("classes"), dict) and any(
        key in payload for key in _SCHEMA_INDICATOR_KEYS
    )
    is_data = _has_linkml_data_structure(payload)
    if is_schema and is_data:
        return "linkml_bundle"
    if is_schema:
        return "linkml_schema"
    if is_data:
        return "linkml_data"
    return "plain_yaml"


def classify_yaml_artifact(
    filename: str,
    raw_bytes: bytes | None = None,
    *,
    parent_dir_name: str | None = None,
    rel_path: str | None = None,
) -> YamlArtifactKind:
    """Classify a filename (and optional raw YAML bytes) as LinkML schema/data/bundle or plain.

    Returns one of ``linkml_schema``, ``linkml_data``, ``linkml_bundle``, ``plain_yaml``, or
    ``not_yaml``.
    """
    raw = (filename or "").strip().replace("\\", "/")
    base = Path(raw).name.strip().lower() if raw else ""
    if not base or not any(base.endswith(ext) for ext in _YAML_EXTENSIONS):
        return "not_yaml"

    in_linkml_dir = _in_linkml_subdir(parent_dir_name, rel_path)
    sniffed: Literal["linkml_schema", "linkml_data", "linkml_bundle", "plain_yaml"] | None = None
    if raw_bytes is not None:
        mapping = _sniff_yaml_mapping(raw_bytes)
        if mapping is not None:
            sniffed = _classify_yaml_mapping(mapping)

    if any(base.endswith(s) for s in _LINKML_SCHEMA_SUFFIXES):
        return "linkml_bundle" if sniffed == "linkml_bundle" else "linkml_schema"
    if any(base.endswith(s) for s in _LINKML_DATA_SUFFIXES):
        return "linkml_bundle" if sniffed == "linkml_bundle" else "linkml_data"
    if any(base.endswith(s) for s in _LINKML_GENERIC_SUFFIXES):
        if sniffed in {"linkml_bundle", "linkml_data"}:
            return sniffed
        return "linkml_schema"

    if sniffed is not None:
        return sniffed

    if in_linkml_dir:
        return "linkml_data" if ".data." in base else "linkml_schema"
    return "plain_yaml"


def is_agent_handoff_artifact(name: str) -> bool:
    """Return True if ``name`` is a Drive handoff control file or LinkML result artifact.

    Case-insensitive check covering ``manifest.json``, ``AGENT_PROTOCOL.md``, and files ending
    with ``.schema.linkml.(yaml|yml)``, ``.linkml.(yaml|yml)``, or ``.data.(yaml|yml)``.
    """
    raw = (name or "").strip().replace("\\", "/")
    if not raw:
        return False
    base = Path(raw).name.strip().lower()
    if not base:
        return False
    if base in _EXACT_HANDOFF_FILENAMES:
        return True
    return any(base.endswith(suffix) for suffix in _HANDOFF_SUFFIXES)
