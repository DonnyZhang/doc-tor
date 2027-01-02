"""Google Drive watched folder scanner, state diff engine, and automated ontology processor."""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
import unicodedata
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from doc_tor.drive.protocol import (
    TASK_LIST_FILENAMES,
    classify_yaml_artifact,
    extract_linkml_artifact_stem,
    extract_source_stem_for_linkml,
    is_agent_handoff_artifact,
    is_handoff_control_file,
    is_linkml_artifact_kind,
    is_linkml_output_dir,
)
from doc_tor.drive.staging import (
    cleanup_staged_temp_file,
    sanitize_utf8_filename,
    stage_bytes_to_temp_file,
)
from doc_tor.drive.task_list import (
    TaskListEntry,
    match_task_entry,
    normalize_task_path,
    parse_task_list_bytes,
)
from doc_tor.models.document import utc_now
from doc_tor.models.drive import (
    AutoProcessMode,
    DriveItemStatus,
    DriveProviderKind,
    DriveRemoteFile,
    DriveScanResult,
    DriveSyncItem,
    DriveSyncJob,
    DriveWatchConfig,
    LinkMLArtifactRef,
    parse_drive_folder_ref,
)
from doc_tor.ontology.linkml_importer import LinkMLImportError
from doc_tor.storage.gdrive import DriveSyncError

if TYPE_CHECKING:
    from doc_tor.pipeline import KnowledgeBase
    from doc_tor.storage.drive_providers import (
        DriveFolderProvider,
        GoogleDriveRestProvider,
    )

logger = logging.getLogger(__name__)

ProviderResolver = Callable[..., "DriveFolderProvider"]
UserRestProviderFactory = Callable[[str], "GoogleDriveRestProvider"]

_VALID_PROVIDERS = {k.value for k in DriveProviderKind}
_VALID_AUTO_MODES = {m.value for m in AutoProcessMode}


def _dedupe_tags(tags: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in tags:
        cleaned = str(raw or "").strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if low not in seen:
            seen.add(low)
            out.append(cleaned)
    return out


def _detect_format_label(name: str, export_extension: str = "", mime_type: str = "") -> str:
    ext = (export_extension or Path(name).suffix).lower().lstrip(".")
    if ext:
        return ext
    if "document" in mime_type:
        return "gdoc"
    if "spreadsheet" in mime_type:
        return "gsheet"
    if "presentation" in mime_type:
        return "gslides"
    return "file"


def _nfc_lower(value: str) -> str:
    return unicodedata.normalize("NFC", (value or "").strip()).lower()


def _split_rel_path(rel_path: str) -> tuple[list[str], str]:
    """Return ``(dir_segments, filename)`` from a slash-normalized relative path."""
    norm = (rel_path or "").replace("\\", "/").strip("/")
    if not norm:
        return [], ""
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return [], ""
    return parts[:-1], parts[-1]


def _is_yaml_filename(name: str) -> bool:
    low = (name or "").strip().lower()
    return low.endswith((".yaml", ".yml"))


def _artifact_owner_dir(rel_path: str) -> tuple[str | None, bool]:
    """Return ``(normalized_source_dir_key, is_in_linkml_subdir)`` for an artifact path."""
    dir_segs, _ = _split_rel_path(rel_path)
    for idx, seg in enumerate(dir_segs):
        if is_linkml_output_dir(seg):
            owner = "/".join(_nfc_lower(s) for s in dir_segs[:idx])
            return owner, True
    owner = "/".join(_nfc_lower(seg) for seg in dir_segs)
    return owner, False


def _source_dir_key(rel_path: str) -> str:
    dir_segs, _ = _split_rel_path(rel_path)
    return "/".join(_nfc_lower(seg) for seg in dir_segs)


def _merge_unique_str(existing: list[str], additions: list[str]) -> list[str]:
    seen = set(existing)
    out = list(existing)
    for val in additions:
        cleaned = str(val or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _match_artifacts_for_source(
    src_rf: DriveRemoteFile,
    prev_item: DriveSyncItem | None,
    *,
    subdir_art_map: dict[tuple[str, str], list[DriveRemoteFile]],
    flat_art_map: dict[tuple[str, str], list[DriveRemoteFile]],
    stem_sources_in_dir: dict[tuple[str, str], list[DriveRemoteFile]],
) -> tuple[list[DriveRemoteFile], str | None, str]:
    """Match same-dir ``LinkML/`` (or root fallback) and flat handoff artifacts to a source."""
    src_dir = _source_dir_key(src_rf.rel_path)
    full_name_key = _nfc_lower(src_rf.name)
    src_stem = extract_source_stem_for_linkml(src_rf.name)

    def _check_stem_hits(
        stem_hits: list[DriveRemoteFile],
    ) -> tuple[list[DriveRemoteFile], str | None, str]:
        siblings = stem_sources_in_dir.get((src_dir, src_stem), [])
        if len(siblings) > 1:
            sibling_names = ", ".join(sorted(s.name for s in siblings))
            art_names = ", ".join(sorted(a.rel_path for a in stem_hits))
            msg = (
                f"{_AMBIGUITY_ERROR_PREFIX} '{src_stem}'"
                f"（源文件：{sibling_names}），"
                f"且产物 {art_names} 未包含完整原文件名，已暂缓自动配对；"
                "请将产物重命名为包含完整原文件名的形式（例如 "
                f"LinkML/{src_rf.name}.yaml）以消除歧义。"
            )
            return [], None, msg
        return stem_hits, "linkml_subdir", ""

    # 1. Priority: same-dir LinkML/ artifact matching full source filename + extension.
    exact_hits = subdir_art_map.get((src_dir, full_name_key), [])
    if exact_hits:
        return exact_hits, "linkml_subdir", ""

    # 2. Same-dir LinkML/ artifact matching stem (guarded against multi-extension ambiguity).
    if src_stem:
        stem_hits = subdir_art_map.get((src_dir, src_stem), [])
        if stem_hits:
            return _check_stem_hits(stem_hits)

    # 3. Subfolder source fallback to root LinkML/ artifact (full name, then stem),
    # skipped when a root source file already exists for that key.
    if src_dir != "":
        root_siblings = stem_sources_in_dir.get(("", src_stem), []) if src_stem else []
        has_root_exact_owner = any(_nfc_lower(s.name) == full_name_key for s in root_siblings)
        if not has_root_exact_owner:
            root_exact_hits = subdir_art_map.get(("", full_name_key), [])
            if root_exact_hits:
                return root_exact_hits, "linkml_subdir", ""
        if src_stem and not root_siblings:
            root_stem_hits = subdir_art_map.get(("", src_stem), [])
            if root_stem_hits:
                return _check_stem_hits(root_stem_hits)

    # 4. Fallback: flat directory handoff artifacts matching stem or document_id.
    flat_hits: list[DriveRemoteFile] = []
    if src_stem:
        flat_hits.extend(flat_art_map.get((src_dir, src_stem), []))
        if src_dir != "":
            flat_hits.extend(flat_art_map.get(("", src_stem), []))
    if prev_item is not None and prev_item.document_id:
        doc_id_key = _nfc_lower(prev_item.document_id)
        flat_hits.extend(flat_art_map.get(("", doc_id_key), []))
        if src_dir != "":
            flat_hits.extend(flat_art_map.get((src_dir, doc_id_key), []))
    if flat_hits:
        deduped = list({a.remote_file_id: a for a in flat_hits}.values())
        return deduped, "manifest_flat", ""

    return [], None, ""


_AMBIGUITY_ERROR_PREFIX = "检测到同名不同后缀文件共享词干"


def _is_ambiguity_error(msg: str) -> bool:
    return (msg or "").startswith(_AMBIGUITY_ERROR_PREFIX)


def _is_drive_auth_error(exc: Exception) -> bool:
    from doc_tor.storage.drive_providers import DriveAuthError

    if isinstance(exc, DriveAuthError):
        return True
    if isinstance(exc, DriveSyncError):
        msg = str(exc)
        low = msg.lower()
        if any(
            marker in low
            for marker in (
                "only files with binary content",
                "use export with docs editors",
                "filenotdownloadable",
            )
        ):
            return False
        return any(
            marker in msg for marker in ("HTTP 401", "HTTP 403", "Missing Google Drive OAuth")
        )
    return False


def _short_artifact_kind(name: str, raw_kind: str = "") -> str:
    cleaned = (raw_kind or "").strip().lower()
    low_name = (name or "").strip().lower()
    if cleaned == "linkml_schema" or ".schema." in low_name:
        return "schema"
    if cleaned == "linkml_data" or ".data." in low_name:
        return "data"
    return "yaml"


def _build_artifact_ref(rf: DriveRemoteFile, raw_kind: str = "") -> LinkMLArtifactRef:
    return LinkMLArtifactRef(
        remote_file_id=rf.remote_file_id,
        name=rf.name,
        rel_path=rf.rel_path,
        kind=_short_artifact_kind(rf.name, raw_kind),
        web_view_link=rf.web_view_link,
        size_bytes=rf.size_bytes,
        modified_at=rf.modified_at,
    )


def _sort_and_extract_artifacts(
    matched_arts: list[DriveRemoteFile],
    artifact_kind_by_id: dict[str, str],
) -> tuple[list[str], list[str], list[LinkMLArtifactRef]]:
    """Sort matched artifacts ONCE so parallel path/id/ref arrays stay strictly aligned."""
    deduped = list({a.remote_file_id: a for a in matched_arts}.values())
    ordered = sorted(deduped, key=lambda a: (a.rel_path.lower(), a.remote_file_id))
    art_files = [a.rel_path for a in ordered]
    art_ids = [a.remote_file_id for a in ordered]
    art_refs = [
        _build_artifact_ref(a, artifact_kind_by_id.get(a.remote_file_id, ""))
        for a in ordered
    ]
    return art_files, art_ids, art_refs


def _read_task_list(
    prov: DriveFolderProvider,
    folder_ref: str,
) -> tuple[bool, list[TaskListEntry]]:
    """Defensively read ``task-list.json`` / ``task_list.json`` from provider flat root.

    Re-raises auth errors (401/403) so expired OAuth tokens surface cleanly.
    """
    for filename in TASK_LIST_FILENAMES:
        try:
            loaded = prov.read_root_file(folder_ref, filename)
        except NotImplementedError:
            logger.debug(
                "Provider '%s' does not implement read_root_file(); skipping %s.",
                getattr(prov, "provider_name", type(prov).__name__),
                filename,
            )
            return False, []
        except Exception as exc:
            if _is_drive_auth_error(exc):
                raise
            logger.warning("Failed to read '%s' from '%s': %s", filename, folder_ref, exc)
            return False, []

        if loaded is None:
            continue
        raw_bytes, _meta = loaded
        entries = parse_task_list_bytes(raw_bytes)
        if entries is None:
            # File existed but was malformed/corrupt JSON — never crash scan.
            return True, []
        return True, entries
    return False, []


def _resolve_output_files_for_entry(
    entry: TaskListEntry | None,
    *,
    artifact_by_rel: dict[str, DriveRemoteFile],
    artifact_by_name: dict[str, list[DriveRemoteFile]],
) -> list[DriveRemoteFile]:
    if entry is None or not entry.output_files:
        return []
    hits: list[DriveRemoteFile] = []
    seen_ids: set[str] = set()
    for raw_out in entry.output_files:
        norm = normalize_task_path(raw_out).lower()
        if not norm:
            continue
        found = artifact_by_rel.get(norm)
        if found is None and "/" not in norm:
            found = artifact_by_rel.get(f"linkml/{norm}")
        if found is None:
            base_name = _nfc_lower(Path(norm).name)
            name_hits = artifact_by_name.get(base_name, [])
            if len(name_hits) == 1:
                found = name_hits[0]
        if found is not None and found.remote_file_id not in seen_ids:
            seen_ids.add(found.remote_file_id)
            hits.append(found)
    return hits


def _guess_artifact_content_type(filename: str, fallback: str = "") -> str:
    low = (filename or "").strip().lower()
    if low.endswith((".yaml", ".yml")):
        return "text/yaml; charset=utf-8"
    if low.endswith(".json"):
        return "application/json; charset=utf-8"
    if low.endswith(".md"):
        return "text/markdown; charset=utf-8"
    if low.endswith(".txt"):
        return "text/plain; charset=utf-8"
    if fallback and fallback != "application/octet-stream":
        return fallback
    import mimetypes

    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


_BUNDLE_DATA_LIST_KEYS: tuple[str, ...] = (
    "entities",
    "objects",
    "object_instances",
    "stateful_links",
    "links",
    "link_instances",
    "rules",
    "constraints",
    "property_facts",
    "domains",
    "domain_links",
)
_BUNDLE_DATA_META_KEYS: tuple[str, ...] = (
    "schema_id",
    "document_id",
    "document_title",
    "title",
    "business_domain",
    "business_domains",
)


def _compute_artifact_signature(artifacts: list[DriveRemoteFile]) -> str:
    """Build a deterministic SHA-256 signature over matched artifact paths and versions."""
    if not artifacts:
        return ""
    ordered = sorted(artifacts, key=lambda a: (a.rel_path.lower(), a.remote_file_id))
    parts = [
        "|".join(
            [
                normalize_task_path(a.rel_path).lower(),
                a.remote_file_id,
                a.checksum,
                a.modified_at,
                str(a.size_bytes),
            ]
        )
        for a in ordered
    ]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _decode_yaml_bytes(raw_bytes: bytes, filename: str) -> str:
    """Decode YAML bytes using UTF-8 (with BOM) or GB18030 fallback."""
    if not raw_bytes:
        raise LinkMLImportError(f"LinkML YAML 文件为空：{filename}")
    text = ""
    decoded = False
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw_bytes.decode(encoding)
            decoded = True
            break
        except UnicodeDecodeError:
            continue
    if not decoded:
        raise LinkMLImportError(f"无法以 UTF-8/GB18030 解码 LinkML YAML 文件：{filename}")
    if not text.strip():
        raise LinkMLImportError(f"LinkML YAML 文件为空：{filename}")
    return text


def _merge_data_dicts(dicts: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge one or more LinkML data YAML dicts deterministically."""
    merged: dict[str, Any] = {}
    for d in dicts:
        for meta_key in _BUNDLE_DATA_META_KEYS:
            val = d.get(meta_key)
            if meta_key not in merged and val not in (None, ""):
                merged[meta_key] = val
        for list_key in _BUNDLE_DATA_LIST_KEYS:
            val = d.get(list_key)
            if isinstance(val, list):
                existing = merged.setdefault(list_key, [])
                if isinstance(existing, list):
                    existing.extend(val)
        for k, v in d.items():
            if k not in merged and k not in _BUNDLE_DATA_LIST_KEYS:
                merged[k] = v
    return merged


def _assemble_linkml_payload(
    downloaded: list[tuple[DriveRemoteFile, bytes]],
) -> tuple[str, str, dict[str, Any], dict[str, Any], str]:
    """Classify downloaded LinkML YAML artifacts and build ``(schema_yaml, data_yaml, ...)``.

    Returns ``(schema_yaml, data_yaml, schema_dict, data_dict, import_mode)`` where
    ``import_mode`` is one of ``"paired"``, ``"schema_only"``, or ``"bundle"``.
    """
    if not downloaded:
        raise LinkMLImportError("未找到可用的 LinkML YAML 产物文件。")

    ordered = sorted(
        downloaded,
        key=lambda pair: (pair[0].rel_path.lower(), pair[0].remote_file_id),
    )
    schemas: list[tuple[DriveRemoteFile, str, dict[str, Any]]] = []
    datas: list[tuple[DriveRemoteFile, str, dict[str, Any]]] = []
    bundles: list[tuple[DriveRemoteFile, str, dict[str, Any]]] = []
    plains: list[tuple[DriveRemoteFile, str, dict[str, Any]]] = []

    for rf, raw_bytes in ordered:
        text = _decode_yaml_bytes(raw_bytes, rf.name)
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise LinkMLImportError(f"Invalid YAML in '{rf.name}': {exc}") from exc
        if not isinstance(parsed, dict) or not parsed:
            raise LinkMLImportError(f"LinkML YAML '{rf.name}' must parse to a non-empty mapping.")

        dir_segs, _ = _split_rel_path(rf.rel_path)
        parent_dir = dir_segs[-1] if dir_segs else None
        kind = classify_yaml_artifact(
            rf.name,
            raw_bytes=raw_bytes,
            parent_dir_name=parent_dir,
            rel_path=rf.rel_path,
        )
        if kind == "linkml_bundle":
            bundles.append((rf, text, parsed))
        elif kind == "linkml_schema":
            schemas.append((rf, text, parsed))
        elif kind == "linkml_data":
            datas.append((rf, text, parsed))
        else:
            plains.append((rf, text, parsed))

    def _synthesize_schema_only_data(schema_dict: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        # Omit "rules" key so LinkMLImporter._import_rules falls back to classes[*].rules.
        data_dict: dict[str, Any] = {
            "entities": [],
            "stateful_links": [],
        }
        schema_id = str(schema_dict.get("id") or "").strip()
        if schema_id:
            data_dict["schema_id"] = schema_id
        data_yaml = yaml.safe_dump(data_dict, allow_unicode=True, sort_keys=False)
        return data_yaml, data_dict

    if schemas:
        _, schema_yaml, schema_dict = schemas[0]
        if datas:
            if len(datas) == 1:
                _, data_yaml, data_dict = datas[0]
            else:
                data_dict = _merge_data_dicts([d[2] for d in datas])
                data_yaml = yaml.safe_dump(data_dict, allow_unicode=True, sort_keys=False)
            return schema_yaml, data_yaml, schema_dict, data_dict, "paired"
        data_yaml, data_dict = _synthesize_schema_only_data(schema_dict)
        return schema_yaml, data_yaml, schema_dict, data_dict, "schema_only"

    if bundles:
        _, schema_yaml, bundle_dict = bundles[0]
        extracted_data: dict[str, Any] = {}
        for meta_key in _BUNDLE_DATA_META_KEYS:
            if meta_key in bundle_dict and bundle_dict[meta_key] not in (None, ""):
                extracted_data[meta_key] = bundle_dict[meta_key]
        for list_key in _BUNDLE_DATA_LIST_KEYS:
            if list_key in bundle_dict:
                if (
                    list_key == "rules"
                    and isinstance(bundle_dict[list_key], list)
                    and not bundle_dict[list_key]
                ):
                    continue
                extracted_data[list_key] = bundle_dict[list_key]
        if datas:
            extracted_data = _merge_data_dicts([extracted_data, *[d[2] for d in datas]])
        if (
            "entities" not in extracted_data
            and "objects" not in extracted_data
            and "object_instances" not in extracted_data
        ):
            extracted_data["entities"] = []
        if (
            "stateful_links" not in extracted_data
            and "links" not in extracted_data
            and "link_instances" not in extracted_data
        ):
            extracted_data["stateful_links"] = []
        data_yaml = yaml.safe_dump(extracted_data, allow_unicode=True, sort_keys=False)
        return schema_yaml, data_yaml, bundle_dict, extracted_data, "bundle"

    if datas:
        raise LinkMLImportError(
            "仅检测到 LinkML 数据文件（data YAML），缺少对应的 schema 定义文件，"
            "暂无法自动导入本体；请将对应的 schema YAML 放入 Google Drive 同步目录后重新同步。"
        )

    # Plain YAML inside LinkML/ dir: pass through importer validation for an exact error message.
    _, schema_yaml, schema_dict = plains[0]
    data_yaml, data_dict = _synthesize_schema_only_data(schema_dict)
    return schema_yaml, data_yaml, schema_dict, data_dict, "schema_only"


class DriveSyncService:
    """Coordinates watched Google Drive directories, pending discovery, and automated processing."""

    def __init__(
        self,
        kb: KnowledgeBase,
        *,
        provider_resolver: ProviderResolver | None = None,
        user_rest_provider_factory: UserRestProviderFactory | None = None,
    ) -> None:
        self.kb = kb
        self._resolve_provider: ProviderResolver | None = provider_resolver
        self._user_rest_factory: UserRestProviderFactory | None = user_rest_provider_factory
        self._job_lock = threading.RLock()
        self._active_jobs: dict[str, dict[str, Any]] = {}
        self._cancelled_jobs: set[str] = set()
        self._scheduler_stop = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self._yaml_sniff_cache: dict[tuple[str, str, str], str] = {}
        self.last_stale_recovery: dict[str, int] = {
            "recovered_jobs": 0,
            "recovered_items": 0,
            "recovered_queued_items": 0,
            "recovered_processing_items": 0,
        }

    def _cleanup_finished_jobs_unlocked(self) -> None:
        stale_ids: list[str] = []
        for jid, entry in self._active_jobs.items():
            job_obj = self.kb.db.get_drive_sync_job(jid)
            thread: threading.Thread | None = entry.get("thread")
            if (job_obj is None or job_obj.status != "running") and (
                thread is None or not thread.is_alive()
            ):
                stale_ids.append(jid)
        for jid in stale_ids:
            self._active_jobs.pop(jid, None)

    def _is_item_active(self, watch_id: str, item_id: str) -> bool:
        with self._job_lock:
            self._cleanup_finished_jobs_unlocked()
            for entry in self._active_jobs.values():
                entry_watch = entry.get("watch_id")
                entry_items: set[str] = entry.get("item_ids") or set()
                if item_id in entry_items:
                    return True
                if entry_watch is not None and entry_watch == watch_id and not entry_items:
                    return True
            return False

    def _has_any_active_job(self) -> bool:
        with self._job_lock:
            self._cleanup_finished_jobs_unlocked()
            return bool(self._active_jobs)

    def _reserved_item_ids_unlocked(self) -> set[str]:
        self._cleanup_finished_jobs_unlocked()
        reserved: set[str] = set()
        for entry in self._active_jobs.values():
            reserved.update(entry.get("item_ids") or set())
        return reserved

    def _pick_active_job_for_scope_unlocked(
        self,
        *,
        watch_id: str | None = None,
        item_ids: set[str] | None = None,
    ) -> tuple[DriveSyncJob | None, threading.Thread | None]:
        self._cleanup_finished_jobs_unlocked()
        for jid, entry in self._active_jobs.items():
            entry_watch = entry.get("watch_id")
            entry_items: set[str] = entry.get("item_ids") or set()
            overlaps = False
            if item_ids:
                overlaps = bool(item_ids & entry_items)
            elif watch_id is None:
                overlaps = True
            else:
                overlaps = entry_watch is None or entry_watch == watch_id
            if overlaps:
                job_obj = self.kb.db.get_drive_sync_job(jid)
                if job_obj is not None and job_obj.status == "running":
                    return job_obj, entry.get("thread")
        return None, None

    def _reload_persisted_drive_oauth(self) -> None:
        """动态热加载持久化 .doc-tor/drive_oauth.json，使长运行 MCP/CLI 会话免重启感知新授权。"""
        settings = getattr(self.kb, "settings", None)
        data_dir = getattr(settings, "data_dir", None)
        if settings is None or data_dir is None:
            return
        from doc_tor.drive.oauth import DriveOAuthManager

        DriveOAuthManager(Path(data_dir)).apply_to_settings(settings)

    def _ensure_local_mirror_allowed(
        self,
        provider: str | None,
        folder_ref: str | None = None,
    ) -> None:
        from doc_tor.storage.drive_providers import assert_local_mirror_allowed

        assert_local_mirror_allowed(
            self.kb.settings,
            provider=provider,
            folder_ref=folder_ref,
        )

    def _is_local_mirror_disabled_watch(
        self,
        provider: str | None,
        folder_ref: str | None = None,
    ) -> bool:
        from doc_tor.storage.drive_providers import (
            is_local_mirror_allowed,
            is_local_mirror_target,
        )

        return not is_local_mirror_allowed(self.kb.settings) and is_local_mirror_target(
            provider, folder_ref
        )

    def _provider_for(
        self,
        provider: str,
        folder_ref: str,
        *,
        access_token: str | None = None,
    ) -> DriveFolderProvider:
        from doc_tor.storage.drive_providers import resolve_drive_provider

        effective_provider = provider or self.kb.settings.drive_provider or "auto"
        self._ensure_local_mirror_allowed(effective_provider, folder_ref)
        self._reload_persisted_drive_oauth()
        token = (access_token or "").strip() or None
        if self._resolve_provider is None or self._resolve_provider is resolve_drive_provider:
            return resolve_drive_provider(
                effective_provider,
                self.kb.settings,
                folder_ref=folder_ref,
                access_token_override=token,
            )
        return self._resolve_provider(
            effective_provider,
            self.kb.settings,
            folder_ref=folder_ref,
        )

    def _rest_provider_for_token(self, access_token: str) -> GoogleDriveRestProvider:
        from doc_tor.storage.drive_providers import GoogleDriveRestProvider

        cleaned = (access_token or "").strip()
        if not cleaned:
            raise DriveSyncError(
                "Missing Google Drive OAuth access token "
                "(缺少 Google Drive 访问令牌，请先使用 Google 账号登录并授权 Drive 权限)."
            )
        if self._user_rest_factory is not None:
            return self._user_rest_factory(cleaned)
        return GoogleDriveRestProvider(access_token=cleaned)

    # ------------------------------------------------------------------
    # Watch Folder Configuration & Connection Validation
    # ------------------------------------------------------------------

    def ensure_default_watch_from_settings(self) -> DriveWatchConfig | None:
        """Seed a watched Drive directory only when DOC_TOR_DRIVE_FOLDER_REF is explicitly set."""
        folder_ref = (self.kb.settings.drive_folder_ref or "").strip()
        if not folder_ref:
            return None
        self._ensure_local_mirror_allowed(self.kb.settings.drive_provider, folder_ref)
        for existing in self.kb.db.list_drive_watches():
            if existing.folder_ref.strip() == folder_ref:
                self._ensure_local_mirror_allowed(existing.provider, existing.folder_ref)
                return existing
        parsed = parse_drive_folder_ref(folder_ref)
        derived_name = (
            (
                Path(parsed["value"].rstrip("/\\")).name
                if parsed["kind"] == "local_path"
                else parsed["value"]
            )
            or Path(folder_ref.rstrip("/\\")).name
            or folder_ref
        )
        return self.create_watch(
            name=derived_name,
            folder_ref=folder_ref,
            provider=self.kb.settings.drive_provider,
            poll_interval_seconds=self.kb.settings.drive_default_poll_seconds,
        )

    def test_connection(
        self,
        *,
        folder_ref: str,
        provider: str = "auto",
        access_token: str | None = None,
    ) -> dict[str, Any]:
        """Validate a Drive folder URL/ID/local path and preview accessible document count."""
        cleaned_ref = (folder_ref or "").strip()
        if not cleaned_ref:
            return {
                "ok": False,
                "provider": provider or "auto",
                "resolved_folder_id": "",
                "folder_name": "",
                "folder_url": "",
                "sample_file_count": 0,
                "message": "请输入 Google Drive 目录链接、Folder ID 或本地同步目录路径。",
            }
        from doc_tor.storage.drive_providers import LocalMirrorDisabledError

        try:
            prov = self._provider_for(provider, cleaned_ref, access_token=access_token)
            return prov.check_connection(cleaned_ref)
        except LocalMirrorDisabledError:
            raise
        except Exception as exc:
            return {
                "ok": False,
                "provider": provider or "auto",
                "resolved_folder_id": "",
                "folder_name": "",
                "folder_url": "",
                "sample_file_count": 0,
                "message": str(exc),
            }

    def create_watch(
        self,
        *,
        name: str,
        folder_ref: str,
        provider: str = "auto",
        include_subfolders: bool = True,
        allowed_extensions: list[str] | None = None,
        default_domain: str = "",
        default_tags: list[str] | None = None,
        auto_process_mode: str = "manual_confirm",
        poll_interval_seconds: int = 300,
        compile_wiki: bool = True,
        retract_on_remote_delete: bool = False,
        enabled: bool = True,
    ) -> DriveWatchConfig:
        cleaned_ref = (folder_ref or "").strip()
        if not cleaned_ref:
            raise ValueError("folder_ref must not be empty.")
        prov = (provider or "auto").strip().lower()
        if prov not in _VALID_PROVIDERS:
            raise ValueError(f"Unsupported provider '{provider}'.")
        self._ensure_local_mirror_allowed(prov, cleaned_ref)
        mode = (auto_process_mode or "manual_confirm").strip().lower()
        if mode not in _VALID_AUTO_MODES:
            raise ValueError(f"Unsupported auto_process_mode '{auto_process_mode}'.")

        parsed = parse_drive_folder_ref(cleaned_ref)
        resolved_id = parsed["value"] if parsed["kind"] in {"drive_id", "local_path"} else ""
        if resolved_id:
            for existing in self.kb.db.list_drive_watches():
                if existing.resolved_folder_id == resolved_id:
                    return existing
        folder_url = parsed["folder_url"]
        fallback_name = (
            (
                Path(parsed["value"].rstrip("/\\")).name
                if parsed["kind"] == "local_path"
                else parsed["value"]
            )
            or Path(cleaned_ref.rstrip("/\\")).name
            or cleaned_ref
        )
        cleaned_name = (name or "").strip() or fallback_name
        now = utc_now()
        cfg = DriveWatchConfig(
            id=str(uuid.uuid4()),
            name=cleaned_name,
            folder_ref=cleaned_ref,
            resolved_folder_id=resolved_id,
            folder_url=folder_url,
            provider=prov,
            include_subfolders=bool(include_subfolders),
            allowed_extensions=[
                ext.strip() for ext in (allowed_extensions or []) if ext and ext.strip()
            ],
            default_domain=(default_domain or "").strip(),
            default_tags=_dedupe_tags(default_tags or []),
            auto_process_mode=mode,
            poll_interval_seconds=max(10, int(poll_interval_seconds)),
            compile_wiki=bool(compile_wiki),
            retract_on_remote_delete=bool(retract_on_remote_delete),
            enabled=bool(enabled),
            created_at=now,
            updated_at=now,
        )
        try:
            return self.kb.db.upsert_drive_watch(cfg)
        except sqlite3.IntegrityError:
            if resolved_id:
                for existing in self.kb.db.list_drive_watches():
                    if existing.resolved_folder_id == resolved_id:
                        return existing
            raise

    def update_watch(self, watch_id: str, **updates: Any) -> DriveWatchConfig | None:
        existing = self.kb.db.get_drive_watch(watch_id)
        if existing is None:
            return None
        patch: dict[str, Any] = {}
        if "name" in updates and updates["name"] is not None:
            cleaned = str(updates["name"]).strip()
            if not cleaned:
                raise ValueError("Watch name must not be empty.")
            patch["name"] = cleaned
        if "folder_ref" in updates and updates["folder_ref"] is not None:
            cleaned_ref = str(updates["folder_ref"]).strip()
            if not cleaned_ref:
                raise ValueError("folder_ref must not be empty.")
            parsed = parse_drive_folder_ref(cleaned_ref)
            patch["folder_ref"] = cleaned_ref
            patch["resolved_folder_id"] = (
                parsed["value"] if parsed["kind"] in {"drive_id", "local_path"} else ""
            )
            patch["folder_url"] = parsed["folder_url"]
        if "provider" in updates and updates["provider"] is not None:
            prov = str(updates["provider"]).strip().lower()
            if prov not in _VALID_PROVIDERS:
                raise ValueError(f"Unsupported provider '{prov}'.")
            patch["provider"] = prov
        if "auto_process_mode" in updates and updates["auto_process_mode"] is not None:
            mode = str(updates["auto_process_mode"]).strip().lower()
            if mode not in _VALID_AUTO_MODES:
                raise ValueError(f"Unsupported auto_process_mode '{mode}'.")
            patch["auto_process_mode"] = mode
        if "poll_interval_seconds" in updates and updates["poll_interval_seconds"] is not None:
            patch["poll_interval_seconds"] = max(10, int(updates["poll_interval_seconds"]))
        for bool_key in (
            "include_subfolders",
            "compile_wiki",
            "retract_on_remote_delete",
            "enabled",
        ):
            if bool_key in updates and updates[bool_key] is not None:
                patch[bool_key] = bool(updates[bool_key])
        if "default_domain" in updates and updates["default_domain"] is not None:
            patch["default_domain"] = str(updates["default_domain"]).strip()
        if "default_tags" in updates and updates["default_tags"] is not None:
            patch["default_tags"] = _dedupe_tags(list(updates["default_tags"]))
        if "allowed_extensions" in updates and updates["allowed_extensions"] is not None:
            patch["allowed_extensions"] = [
                str(x).strip() for x in updates["allowed_extensions"] if str(x).strip()
            ]
        patch["updated_at"] = utc_now()
        updated = existing.model_copy(update=patch)
        self._ensure_local_mirror_allowed(updated.provider, updated.folder_ref)
        return self.kb.db.upsert_drive_watch(updated)

    def list_watches(self, *, enabled_only: bool = False) -> list[DriveWatchConfig]:
        return self.kb.db.list_drive_watches(enabled_only=enabled_only)

    def get_watch(self, watch_id: str) -> DriveWatchConfig | None:
        return self.kb.db.get_drive_watch(watch_id)

    def delete_watch(self, watch_id: str, *, retract_documents: bool = False) -> bool:
        existing = self.kb.db.get_drive_watch(watch_id)
        if existing is None:
            return False
        if retract_documents:
            items = self.kb.db.list_drive_sync_items(watch_id=watch_id, limit=5000)
            for item in items:
                if item.document_id:
                    self.kb.delete_document(item.document_id)
        return self.kb.db.delete_drive_watch(watch_id)

    def upload_to_watch(
        self,
        watch_id: str,
        *,
        filename: str,
        data: bytes,
        rel_subdir: str = "",
        access_token: str | None = None,
    ) -> DriveRemoteFile:
        watch = self.kb.db.get_drive_watch(watch_id)
        if watch is None:
            raise ValueError(f"Drive watch '{watch_id}' not found.")
        prov = self._provider_for(watch.provider, watch.folder_ref, access_token=access_token)
        return prov.upload_file(watch.folder_ref, filename, data, rel_subdir=rel_subdir)

    # ------------------------------------------------------------------
    # Discovery & 6-State Diff Engine
    # ------------------------------------------------------------------

    def scan(
        self,
        *,
        watch_id: str | None = None,
        trigger: str = "manual",
        auto_process: bool | None = None,
        auto_import_linkml: bool = True,
        wait_auto: bool = False,
        access_token: str | None = None,
    ) -> dict[str, Any]:
        """Scan configured Drive folder(s) and diff remote files against local sync state."""
        if watch_id and watch_id.strip():
            target = self.kb.db.get_drive_watch(watch_id.strip())
            if target is None:
                raise ValueError(f"Drive watch '{watch_id}' not found.")
            watches = [target]
        else:
            watches = self.kb.db.list_drive_watches(enabled_only=True)

        total_discovered = 0
        pending_new = 0
        pending_updated = 0
        unchanged = 0
        missing_remote = 0
        auto_imported_count = 0
        auto_import_failed_count = 0
        errors: list[dict[str, str]] = []
        auto_watch_ids: list[str] = []

        from doc_tor.storage.drive_providers import LocalMirrorDisabledError

        for watch in watches:
            now = utc_now()
            if trigger == "scheduler" and self._is_local_mirror_disabled_watch(
                watch.provider, watch.folder_ref
            ):
                logger.warning(
                    "Skipping disabled local_mirror watch '%s' (%s) during scheduled scan.",
                    watch.name,
                    watch.id,
                )
                continue
            try:
                prov = self._provider_for(
                    watch.provider,
                    watch.folder_ref,
                    access_token=access_token,
                )
                resolved_id, folder_url, remote_files = prov.list_files(
                    watch.folder_ref,
                    include_subfolders=watch.include_subfolders,
                    allowed_extensions=watch.allowed_extensions or None,
                )
                _, task_entries = _read_task_list(prov, watch.folder_ref)
            except LocalMirrorDisabledError:
                raise
            except Exception as exc:
                err_msg = str(exc)
                logger.warning(
                    "Drive scan failed for watch '%s' (%s): %s",
                    watch.name,
                    watch.id,
                    err_msg,
                )
                errors.append({"watch_id": watch.id, "watch_name": watch.name, "error": err_msg})
                self.kb.db.upsert_drive_watch(
                    watch.model_copy(
                        update={
                            "last_scanned_at": now,
                            "last_error": err_msg,
                            "updated_at": now,
                        }
                    )
                )
                continue

            total_discovered += len(remote_files)
            existing_items = {
                it.remote_file_id: it
                for it in self.kb.db.list_drive_sync_items(
                    watch_id=watch.id,
                    include_artifacts=True,
                    limit=10000,
                )
            }
            seen_remote_ids: set[str] = set()
            watch_has_actionable = False
            auto_import_candidates: list[tuple[DriveSyncItem, list[DriveRemoteFile]]] = []

            # Stage 1: Classify LinkML YAML artifacts without queuing or counting as pending.
            artifact_entries: list[tuple[DriveRemoteFile, str]] = []
            artifact_items_by_id: dict[str, DriveSyncItem] = {}
            prefetched_bytes: dict[str, bytes] = {}
            source_candidates: list[DriveRemoteFile] = []

            for rf in remote_files:
                if is_handoff_control_file(rf.rel_path) or is_handoff_control_file(rf.name):
                    continue
                seen_remote_ids.add(rf.remote_file_id)
                prev = existing_items.get(rf.remote_file_id)
                dir_segs, _ = _split_rel_path(rf.rel_path)
                parent_dir_name = dir_segs[-1] if dir_segs else ""
                in_linkml_dir = any(is_linkml_output_dir(seg) for seg in dir_segs)

                artifact_kind: str | None = None
                if _is_yaml_filename(rf.name):
                    if in_linkml_dir or is_agent_handoff_artifact(rf.name):
                        classified = classify_yaml_artifact(
                            rf.name,
                            raw_bytes=None,
                            parent_dir_name=parent_dir_name or None,
                            rel_path=rf.rel_path,
                        )
                        if is_linkml_artifact_kind(classified):
                            artifact_kind = classified
                        else:
                            artifact_kind = (
                                "linkml_data"
                                if ".data." in rf.name.lower()
                                else "linkml_schema"
                            )
                    else:
                        # On-demand sniffing: only download on first discovery or change.
                        unchanged_yaml = (
                            prev is not None
                            and (
                                (rf.checksum and prev.remote_checksum == rf.checksum)
                                or (
                                    not rf.checksum
                                    and rf.modified_at
                                    and prev.remote_modified_at == rf.modified_at
                                )
                            )
                        )
                        if unchanged_yaml and prev is not None:
                            if prev.file_role == "linkml_artifact":
                                artifact_kind = prev.linkml_artifact_kind or "linkml_schema"
                        else:
                            sniff_bytes: bytes | None = None
                            try:
                                raw_b, _ = prov.download_file(rf, folder_ref=watch.folder_ref)
                                sniff_bytes = raw_b
                                prefetched_bytes[rf.remote_file_id] = raw_b
                            except Exception as exc:
                                logger.debug(
                                    "Skipped content sniff for YAML '%s': %s", rf.rel_path, exc
                                )
                            classified = classify_yaml_artifact(
                                rf.name,
                                raw_bytes=sniff_bytes,
                                parent_dir_name=parent_dir_name or None,
                                rel_path=rf.rel_path,
                            )
                            if is_linkml_artifact_kind(classified):
                                artifact_kind = classified

                if artifact_kind is not None:
                    fmt_label = _detect_format_label(rf.name, rf.export_extension, rf.mime_type)
                    if prev is None:
                        art_item = DriveSyncItem(
                            id=str(uuid.uuid4()),
                            watch_id=watch.id,
                            watch_name=watch.name,
                            remote_file_id=rf.remote_file_id,
                            name=rf.name,
                            rel_path=rf.rel_path,
                            mime_type=rf.mime_type,
                            detected_format=fmt_label,
                            size_bytes=rf.size_bytes,
                            remote_checksum=rf.checksum,
                            remote_modified_at=rf.modified_at,
                            remote_version=rf.version,
                            web_view_link=rf.web_view_link,
                            is_google_workspace_doc=rf.is_google_workspace_doc,
                            export_mime_type=rf.export_mime_type,
                            export_extension=rf.export_extension,
                            subfolder_tags=list(rf.subfolder_tags),
                            sync_status=DriveItemStatus.LINKML_ARTIFACT.value,
                            file_role="linkml_artifact",
                            linkml_artifact_detected=False,
                            linkml_artifact_files=[],
                            linkml_artifact_remote_ids=[],
                            linkml_completion_source=None,
                            linkml_artifact_kind=artifact_kind,  # type: ignore[arg-type]
                            current_stage="",
                            last_processed_checksum=rf.checksum,
                            last_processed_modified_at=rf.modified_at,
                            last_error="",
                            discovered_at=now,
                            updated_at=now,
                        )
                    else:
                        unchanged_art = (
                            (rf.checksum and prev.remote_checksum == rf.checksum)
                            or (
                                not rf.checksum
                                and rf.modified_at
                                and prev.remote_modified_at == rf.modified_at
                            )
                        )
                        art_item = prev.model_copy(
                            update={
                                "name": rf.name,
                                "rel_path": rf.rel_path,
                                "mime_type": rf.mime_type,
                                "detected_format": fmt_label,
                                "size_bytes": rf.size_bytes,
                                "remote_checksum": rf.checksum,
                                "remote_modified_at": rf.modified_at,
                                "remote_version": rf.version,
                                "web_view_link": rf.web_view_link,
                                "is_google_workspace_doc": rf.is_google_workspace_doc,
                                "export_mime_type": rf.export_mime_type,
                                "export_extension": rf.export_extension,
                                "subfolder_tags": list(rf.subfolder_tags),
                                "sync_status": DriveItemStatus.LINKML_ARTIFACT.value,
                                "file_role": "linkml_artifact",
                                "linkml_artifact_kind": artifact_kind,
                                "current_stage": "",
                                "last_processed_checksum": (
                                    prev.last_processed_checksum
                                    if prev.extracted_summary.get("standalone_linkml")
                                    else rf.checksum
                                ),
                                "last_processed_modified_at": (
                                    prev.last_processed_modified_at
                                    if prev.extracted_summary.get("standalone_linkml")
                                    else rf.modified_at
                                ),
                                "last_error": prev.last_error if unchanged_art else "",
                                "updated_at": now,
                            }
                        )
                    saved_art = self.kb.db.upsert_drive_sync_item(art_item)
                    artifact_items_by_id[rf.remote_file_id] = saved_art
                    artifact_entries.append((rf, artifact_kind))
                    unchanged += 1
                    continue

                source_candidates.append(rf)

            # Stage 2: Build artifact indexes and match same-dir LinkML/ or flat handoff outputs.
            subdir_art_map: dict[tuple[str, str], list[DriveRemoteFile]] = {}
            flat_art_map: dict[tuple[str, str], list[DriveRemoteFile]] = {}
            artifact_kind_by_id: dict[str, str] = {}
            artifact_by_rel: dict[str, DriveRemoteFile] = {}
            artifact_by_name: dict[str, list[DriveRemoteFile]] = {}
            for art_rf, art_kind in artifact_entries:
                artifact_kind_by_id[art_rf.remote_file_id] = art_kind
                artifact_by_rel[normalize_task_path(art_rf.rel_path).lower()] = art_rf
                artifact_by_name.setdefault(_nfc_lower(art_rf.name), []).append(art_rf)
                owner_dir, in_subdir = _artifact_owner_dir(art_rf.rel_path)
                if owner_dir is None:
                    continue
                art_stem = extract_linkml_artifact_stem(art_rf.name)
                if not art_stem:
                    continue
                if in_subdir:
                    subdir_art_map.setdefault((owner_dir, art_stem), []).append(art_rf)
                elif is_agent_handoff_artifact(art_rf.name):
                    flat_art_map.setdefault((owner_dir, art_stem), []).append(art_rf)

            # Count non-ignored source files sharing the same (dir, stem) for ambiguity guard.
            stem_sources_in_dir: dict[tuple[str, str], list[DriveRemoteFile]] = {}
            for src_rf in source_candidates:
                prev_src = existing_items.get(src_rf.remote_file_id)
                if prev_src is not None and prev_src.sync_status == DriveItemStatus.IGNORED.value:
                    continue
                src_dir = _source_dir_key(src_rf.rel_path)
                src_stem = extract_source_stem_for_linkml(src_rf.name)
                if src_stem:
                    stem_sources_in_dir.setdefault((src_dir, src_stem), []).append(src_rf)

            existing_handed_off_by_rel: dict[str, DriveSyncItem] = {
                it.rel_path.replace("\\", "/").lower(): it
                for it in existing_items.values()
                if it.extracted_summary.get("handed_off_to_agent")
                and it.file_role == "source"
                and it.sync_status == DriveItemStatus.PROCESSED.value
            }

            paired_artifact_ids: set[str] = set()
            ambiguous_stem_keys: set[tuple[str, str]] = set()

            for rf in source_candidates:
                prev = existing_items.get(rf.remote_file_id)
                if prev is None:
                    rel_key = rf.rel_path.replace("\\", "/").lower()
                    matched_handoff = existing_handed_off_by_rel.pop(rel_key, None)
                    if matched_handoff is not None:
                        old_rem_id = matched_handoff.remote_file_id
                        existing_items.pop(old_rem_id, None)
                        with self.kb.db.lock, self.kb.db.conn:
                            self.kb.db.conn.execute(
                                "UPDATE drive_sync_items SET remote_file_id = ? WHERE id = ?",
                                (rf.remote_file_id, matched_handoff.id),
                            )
                        matched_handoff = matched_handoff.model_copy(
                            update={"remote_file_id": rf.remote_file_id}
                        )
                        existing_items[rf.remote_file_id] = matched_handoff
                        prev = matched_handoff
                        seen_remote_ids.add(old_rem_id)
                fmt_label = _detect_format_label(rf.name, rf.export_extension, rf.mime_type)
                matched_arts, completion_source, ambiguity_msg = _match_artifacts_for_source(
                    rf,
                    prev,
                    subdir_art_map=subdir_art_map,
                    flat_art_map=flat_art_map,
                    stem_sources_in_dir=stem_sources_in_dir,
                )
                if ambiguity_msg:
                    amb_dir = _source_dir_key(rf.rel_path)
                    amb_stem = extract_source_stem_for_linkml(rf.name)
                    if amb_stem:
                        ambiguous_stem_keys.add((amb_dir, amb_stem))
                        ambiguous_stem_keys.add(("", amb_stem))
                task_entry = match_task_entry(
                    rf.rel_path,
                    rf.name,
                    rf.remote_file_id,
                    task_entries,
                    document_id=(prev.document_id or "") if prev is not None else "",
                )
                entry_art_hits = _resolve_output_files_for_entry(
                    task_entry,
                    artifact_by_rel=artifact_by_rel,
                    artifact_by_name=artifact_by_name,
                )
                if entry_art_hits:
                    matched_arts = [*matched_arts, *entry_art_hits]
                    if completion_source is None:
                        any_subdir = any(
                            any(is_linkml_output_dir(seg) for seg in _split_rel_path(a.rel_path)[0])
                            for a in entry_art_hits
                        )
                        completion_source = "linkml_subdir" if any_subdir else "manifest_flat"

                deduped_matched_arts = sorted(
                    {a.remote_file_id: a for a in matched_arts}.values(),
                    key=lambda a: (a.rel_path.lower(), a.remote_file_id),
                )
                for matched_art in deduped_matched_arts:
                    paired_artifact_ids.add(matched_art.remote_file_id)
                art_files, art_ids, art_refs = _sort_and_extract_artifacts(
                    deduped_matched_arts,
                    artifact_kind_by_id,
                )
                has_artifacts = bool(art_refs)
                artifact_sig = (
                    _compute_artifact_signature(deduped_matched_arts) if has_artifacts else ""
                )
                tl_status = task_entry.normalized_status if task_entry is not None else ""
                tl_progress = task_entry.progress if task_entry is not None else None
                tl_error = task_entry.error if task_entry is not None else ""
                if task_entry is not None and task_entry.is_completed and not tl_status:
                    tl_status = "completed"

                if prev is None:
                    next_status = (
                        DriveItemStatus.LINKML_COMPLETED.value
                        if has_artifacts
                        else DriveItemStatus.PENDING_NEW.value
                    )
                    is_complete = next_status in {
                        DriveItemStatus.PROCESSED.value,
                        DriveItemStatus.LINKML_COMPLETED.value,
                    }
                    item = DriveSyncItem(
                        id=str(uuid.uuid4()),
                        watch_id=watch.id,
                        watch_name=watch.name,
                        remote_file_id=rf.remote_file_id,
                        name=rf.name,
                        rel_path=rf.rel_path,
                        mime_type=rf.mime_type,
                        detected_format=fmt_label,
                        size_bytes=rf.size_bytes,
                        remote_checksum=rf.checksum,
                        remote_modified_at=rf.modified_at,
                        remote_version=rf.version,
                        web_view_link=rf.web_view_link,
                        is_google_workspace_doc=rf.is_google_workspace_doc,
                        export_mime_type=rf.export_mime_type,
                        export_extension=rf.export_extension,
                        subfolder_tags=list(rf.subfolder_tags),
                        sync_status=next_status,
                        file_role="source",
                        linkml_artifact_detected=has_artifacts,
                        linkml_artifact_files=art_files,
                        linkml_artifact_remote_ids=art_ids,
                        linkml_artifacts=art_refs,
                        linkml_completion_source=completion_source,  # type: ignore[arg-type]
                        linkml_artifact_kind=None,
                        task_list_status=tl_status,
                        task_list_progress=tl_progress,
                        task_list_error=tl_error,
                        is_processed_complete=is_complete,
                        last_error=ambiguity_msg,
                        discovered_at=now,
                        updated_at=now,
                    )
                    saved_item = self.kb.db.upsert_drive_sync_item(item)
                    if next_status == DriveItemStatus.PENDING_NEW.value:
                        pending_new += 1
                        watch_has_actionable = True
                    elif auto_import_linkml and has_artifacts:
                        auto_import_candidates.append((saved_item, deduped_matched_arts))
                    else:
                        unchanged += 1
                    continue

                # Only skip active items actually owned by a running job for this watch/item.
                if prev.sync_status in {
                    DriveItemStatus.QUEUED.value,
                    DriveItemStatus.PROCESSING.value,
                } and self._is_item_active(watch.id, prev.id):
                    unchanged += 1
                    continue

                if prev.sync_status == DriveItemStatus.IGNORED.value:
                    self.kb.db.upsert_drive_sync_item(
                        prev.model_copy(
                            update={
                                "name": rf.name,
                                "rel_path": rf.rel_path,
                                "mime_type": rf.mime_type,
                                "detected_format": fmt_label,
                                "size_bytes": rf.size_bytes,
                                "remote_checksum": rf.checksum,
                                "remote_modified_at": rf.modified_at,
                                "remote_version": rf.version,
                                "web_view_link": rf.web_view_link,
                                "subfolder_tags": list(rf.subfolder_tags),
                                "file_role": "source",
                                "linkml_artifact_detected": (
                                    has_artifacts or prev.linkml_artifact_detected
                                ),
                                "linkml_artifact_files": (
                                    art_files if has_artifacts else prev.linkml_artifact_files
                                ),
                                "linkml_artifact_remote_ids": (
                                    art_ids if has_artifacts else prev.linkml_artifact_remote_ids
                                ),
                                "linkml_artifacts": (
                                    art_refs if has_artifacts else prev.linkml_artifacts
                                ),
                                "linkml_completion_source": (
                                    completion_source or prev.linkml_completion_source
                                ),
                                "linkml_artifact_kind": None,
                                "task_list_status": tl_status,
                                "task_list_progress": tl_progress,
                                "task_list_error": tl_error,
                                "updated_at": now,
                            }
                        )
                    )
                    unchanged += 1
                    continue

                doc_exists = bool(
                    prev.document_id and self.kb.db.get_document(prev.document_id) is not None
                )
                is_agent_handed_off = bool(
                    prev.extracted_summary.get("handed_off_to_agent")
                    and prev.sync_status == DriveItemStatus.PROCESSED.value
                )

                # Clear stale ambiguity error once resolved or unmatched.
                next_error = (
                    ambiguity_msg
                    if ambiguity_msg
                    else ("" if _is_ambiguity_error(prev.last_error) else prev.last_error)
                )

                if has_artifacts:
                    source_changed = False
                    if rf.checksum and prev.last_processed_checksum:
                        source_changed = rf.checksum != prev.last_processed_checksum
                    elif rf.modified_at and prev.last_processed_modified_at:
                        source_changed = rf.modified_at != prev.last_processed_modified_at

                    pending_agent_handoff = is_agent_handed_off or (
                        prev.extracted_summary.get("ontology_status") == "pending_agent"
                    )
                    prev_auto_status = str(prev.extracted_summary.get("auto_import_status") or "")
                    prev_art_sig = str(prev.extracted_summary.get("auto_import_artifact_sig") or "")
                    artifact_changed = bool(prev_art_sig and artifact_sig != prev_art_sig)
                    should_try_auto_import = False

                    missing_linkml_pkg = bool(
                        prev.extracted_summary.get("ontology_status") == "imported_linkml"
                        and prev.document_id
                        and self.kb.db.get_document_linkml_package(prev.document_id) is None
                    )
                    if (
                        prev.sync_status == DriveItemStatus.PROCESSED.value
                        and doc_exists
                        and not source_changed
                        and not pending_agent_handoff
                    ):
                        # Never regress a fully imported/processed item whose source is unchanged.
                        next_status = DriveItemStatus.PROCESSED.value
                        if (
                            auto_import_linkml
                            and prev.extracted_summary.get("ontology_status") == "imported_linkml"
                            and (artifact_changed or missing_linkml_pkg)
                        ):
                            should_try_auto_import = True
                        else:
                            unchanged += 1
                    else:
                        next_status = DriveItemStatus.LINKML_COMPLETED.value
                        if auto_import_linkml:
                            if (
                                trigger == "scheduler"
                                and prev_auto_status == "failed"
                                and prev_art_sig == artifact_sig
                            ):
                                unchanged += 1
                            else:
                                should_try_auto_import = True
                        else:
                            unchanged += 1

                    keep_prev_error = (
                        next_status == DriveItemStatus.LINKML_COMPLETED.value
                        and prev_auto_status == "failed"
                        and prev_art_sig == artifact_sig
                        and not should_try_auto_import
                    )
                    saved_item = self.kb.db.upsert_drive_sync_item(
                        prev.model_copy(
                            update={
                                "name": rf.name,
                                "rel_path": rf.rel_path,
                                "mime_type": rf.mime_type,
                                "detected_format": fmt_label,
                                "size_bytes": rf.size_bytes,
                                "remote_checksum": rf.checksum,
                                "remote_modified_at": rf.modified_at,
                                "remote_version": rf.version,
                                "web_view_link": rf.web_view_link,
                                "is_google_workspace_doc": rf.is_google_workspace_doc,
                                "export_mime_type": rf.export_mime_type,
                                "export_extension": rf.export_extension,
                                "subfolder_tags": list(rf.subfolder_tags),
                                "sync_status": next_status,
                                "file_role": "source",
                                "linkml_artifact_detected": True,
                                "linkml_artifact_files": art_files,
                                "linkml_artifact_remote_ids": art_ids,
                                "linkml_artifacts": art_refs,
                                "linkml_completion_source": completion_source,
                                "linkml_artifact_kind": None,
                                "task_list_status": tl_status,
                                "task_list_progress": tl_progress,
                                "task_list_error": tl_error,
                                "is_processed_complete": True,
                                "current_stage": "",
                                "last_error": (
                                    prev.last_error
                                    if keep_prev_error
                                    else (
                                        ""
                                        if next_status == DriveItemStatus.LINKML_COMPLETED.value
                                        else next_error
                                    )
                                ),
                                "updated_at": now,
                            }
                        )
                    )
                    if should_try_auto_import:
                        auto_import_candidates.append((saved_item, deduped_matched_arts))
                    continue

                if not doc_exists and not is_agent_handed_off:
                    if (
                        prev.sync_status == DriveItemStatus.FAILED.value
                        and rf.checksum == prev.remote_checksum
                    ):
                        next_status = DriveItemStatus.FAILED.value
                        unchanged += 1
                    else:
                        next_status = DriveItemStatus.PENDING_NEW.value
                        pending_new += 1
                        watch_has_actionable = True
                    self.kb.db.upsert_drive_sync_item(
                        prev.model_copy(
                            update={
                                "name": rf.name,
                                "rel_path": rf.rel_path,
                                "mime_type": rf.mime_type,
                                "detected_format": fmt_label,
                                "size_bytes": rf.size_bytes,
                                "remote_checksum": rf.checksum,
                                "remote_modified_at": rf.modified_at,
                                "remote_version": rf.version,
                                "web_view_link": rf.web_view_link,
                                "is_google_workspace_doc": rf.is_google_workspace_doc,
                                "export_mime_type": rf.export_mime_type,
                                "export_extension": rf.export_extension,
                                "subfolder_tags": list(rf.subfolder_tags),
                                "document_id": None,
                                "sync_status": next_status,
                                "file_role": "source",
                                "linkml_artifact_detected": False,
                                "linkml_artifact_files": [],
                                "linkml_artifact_remote_ids": [],
                                "linkml_artifacts": [],
                                "linkml_completion_source": None,
                                "linkml_artifact_kind": None,
                                "task_list_status": tl_status,
                                "task_list_progress": tl_progress,
                                "task_list_error": tl_error,
                                "is_processed_complete": False,
                                "last_error": next_error,
                                "updated_at": now,
                            }
                        )
                    )
                    continue

                # Document exists in KB (or is managed as handed off to offline agent).
                if rf.checksum and prev.last_processed_checksum:
                    changed = rf.checksum != prev.last_processed_checksum
                else:
                    changed = bool(
                        rf.modified_at
                        and prev.last_processed_modified_at
                        and rf.modified_at != prev.last_processed_modified_at
                    )

                if changed:
                    next_status = DriveItemStatus.PENDING_UPDATED.value
                    pending_updated += 1
                    watch_has_actionable = True
                else:
                    next_status = DriveItemStatus.PROCESSED.value
                    unchanged += 1

                self.kb.db.upsert_drive_sync_item(
                    prev.model_copy(
                        update={
                            "remote_file_id": rf.remote_file_id,
                            "name": rf.name,
                            "rel_path": rf.rel_path,
                            "mime_type": rf.mime_type,
                            "detected_format": fmt_label,
                            "size_bytes": rf.size_bytes,
                            "remote_checksum": rf.checksum,
                            "remote_modified_at": rf.modified_at,
                            "remote_version": rf.version,
                            "web_view_link": rf.web_view_link,
                            "is_google_workspace_doc": rf.is_google_workspace_doc,
                            "export_mime_type": rf.export_mime_type,
                            "export_extension": rf.export_extension,
                            "subfolder_tags": list(rf.subfolder_tags),
                            "sync_status": next_status,
                            "file_role": "source",
                            "linkml_artifact_kind": None,
                            "task_list_status": tl_status,
                            "task_list_progress": tl_progress,
                            "task_list_error": tl_error,
                            "is_processed_complete": (
                                next_status == DriveItemStatus.PROCESSED.value
                                and not is_agent_handed_off
                            ),
                            "last_error": next_error,
                            "updated_at": now,
                        }
                    )
                )

            # Check items missing remotely
            for rem_id, prev in existing_items.items():
                if rem_id in seen_remote_ids:
                    continue
                if prev.sync_status == DriveItemStatus.MISSING_REMOTE.value:
                    continue
                missing_remote += 1
                marked = self.kb.db.upsert_drive_sync_item(
                    prev.model_copy(
                        update={
                            "sync_status": DriveItemStatus.MISSING_REMOTE.value,
                            "current_stage": "",
                            "updated_at": now,
                        }
                    )
                )
                if watch.retract_on_remote_delete and marked.document_id:
                    self.retract_item(marked.id, remove_record=True)

            # Stage 3: Automatically import LinkML ontology packages (zero LLM calls),
            # covering both source-paired artifacts and standalone LinkML schemas/bundles.
            if auto_import_linkml:
                auth_aborted = False
                for cand_item, cand_arts in auto_import_candidates:
                    try:
                        self._import_linkml_for_item(
                            watch=watch,
                            item=cand_item,
                            artifacts=cand_arts,
                            prov=prov,
                            trigger="drive_auto_import",
                            prefetched_bytes=prefetched_bytes,
                        )
                        auto_imported_count += 1
                    except Exception as exc:
                        if _is_drive_auth_error(exc):
                            err_msg = str(exc)
                            logger.warning(
                                "Drive auth error during auto-import for watch '%s': %s",
                                watch.name,
                                err_msg,
                            )
                            errors.append(
                                {
                                    "watch_id": watch.id,
                                    "watch_name": watch.name,
                                    "error": err_msg,
                                }
                            )
                            auth_aborted = True
                            break
                        auto_import_failed_count += 1
                        logger.warning(
                            "Auto-import LinkML failed for '%s': %s",
                            cand_item.rel_path,
                            exc,
                        )

                if not auth_aborted and artifact_entries:
                    standalone_groups = self._group_standalone_linkml_artifacts(
                        artifact_entries=artifact_entries,
                        paired_artifact_ids=paired_artifact_ids,
                        ambiguous_stem_keys=ambiguous_stem_keys,
                    )
                    for group_rfs in standalone_groups:
                        kinds_in_group = {
                            artifact_kind_by_id.get(a.remote_file_id, "") for a in group_rfs
                        }
                        if not (kinds_in_group & {"linkml_schema", "linkml_bundle"}):
                            continue
                        primary_rf = self._pick_primary_linkml_artifact(
                            group_rfs, artifact_kind_by_id
                        )
                        primary_item = artifact_items_by_id.get(primary_rf.remote_file_id)
                        group_sig = _compute_artifact_signature(group_rfs)
                        prev_auto_status = (
                            str(primary_item.extracted_summary.get("auto_import_status") or "")
                            if primary_item is not None
                            else ""
                        )
                        prev_art_sig = (
                            str(
                                primary_item.extracted_summary.get("auto_import_artifact_sig")
                                or ""
                            )
                            if primary_item is not None
                            else ""
                        )
                        doc_exists = bool(
                            primary_item is not None
                            and primary_item.document_id
                            and self.kb.db.get_document(primary_item.document_id) is not None
                        )
                        pkg_exists = bool(
                            doc_exists
                            and primary_item is not None
                            and primary_item.document_id
                            and self.kb.db.get_document_linkml_package(primary_item.document_id)
                            is not None
                        )
                        if (
                            prev_auto_status == "imported"
                            and prev_art_sig == group_sig
                            and doc_exists
                            and pkg_exists
                        ):
                            continue
                        if (
                            trigger == "scheduler"
                            and prev_auto_status == "failed"
                            and prev_art_sig == group_sig
                        ):
                            continue
                        try:
                            target_fid = (
                                resolved_id or watch.resolved_folder_id or watch.folder_ref
                            )
                            self._import_standalone_linkml_group(
                                watch=watch,
                                folder_id=target_fid,
                                folder_name=watch.name,
                                artifacts=group_rfs,
                                artifact_kind_by_id=artifact_kind_by_id,
                                prov=prov,
                                trigger="drive_auto_import",
                                prefetched_bytes=prefetched_bytes,
                            )
                            auto_imported_count += 1
                        except Exception as exc:
                            if _is_drive_auth_error(exc):
                                err_msg = str(exc)
                                logger.warning(
                                    "Drive auth error during standalone LinkML auto-import "
                                    "for watch '%s': %s",
                                    watch.name,
                                    err_msg,
                                )
                                errors.append(
                                    {
                                        "watch_id": watch.id,
                                        "watch_name": watch.name,
                                        "error": err_msg,
                                    }
                                )
                                break
                            auto_import_failed_count += 1
                            logger.warning(
                                "Standalone LinkML auto-import failed for '%s': %s",
                                primary_rf.rel_path,
                                exc,
                            )

            self.kb.db.upsert_drive_watch(
                watch.model_copy(
                    update={
                        "resolved_folder_id": resolved_id or watch.resolved_folder_id,
                        "folder_url": folder_url or watch.folder_url,
                        "last_scanned_at": now,
                        "last_error": "",
                        "updated_at": now,
                    }
                )
            )

            should_auto = (
                auto_process
                if auto_process is not None
                else watch.auto_process_mode
                in {
                    AutoProcessMode.AUTO_ON_SCAN.value,
                    AutoProcessMode.SCHEDULED_BACKGROUND.value,
                }
            )
            if should_auto and watch_has_actionable:
                auto_watch_ids.append(watch.id)

        auto_job: DriveSyncJob | None = None
        if auto_watch_ids:
            target_watch = auto_watch_ids[0] if len(auto_watch_ids) == 1 else None
            auto_job = self.start_processing(
                watch_id=target_watch,
                include_updated=True,
                trigger=f"auto_{trigger}",
                wait=wait_auto,
                access_token=access_token,
            )

        return DriveScanResult(
            scanned_watches=len(watches),
            total_discovered=total_discovered,
            pending_new=pending_new,
            pending_updated=pending_updated,
            unchanged=unchanged,
            missing_remote=missing_remote,
            auto_imported_count=auto_imported_count,
            auto_import_failed_count=auto_import_failed_count,
            errors=errors,
            auto_job=auto_job.model_dump(mode="json") if auto_job else None,
            status_counts=self.get_status()["counts"],
        ).model_dump(mode="json")

    # ------------------------------------------------------------------
    # Item Listing, Ignore / Unignore & Ontology Retraction
    # ------------------------------------------------------------------

    def list_items(
        self,
        *,
        watch_id: str | None = None,
        status: str | None = None,
        query: str | None = None,
        include_artifacts: bool = False,
        limit: int = 500,
    ) -> list[DriveSyncItem]:
        statuses: list[str] | None = None
        raw = (status or "").strip().lower()
        effective_include_artifacts = include_artifacts
        if raw:
            if raw == "all":
                statuses = ["all"]
            elif raw == "all_with_artifacts":
                statuses = ["all_with_artifacts"]
                effective_include_artifacts = True
            elif raw == "pending":
                statuses = [
                    DriveItemStatus.PENDING_NEW.value,
                    DriveItemStatus.PENDING_UPDATED.value,
                ]
            elif raw == "active":
                statuses = [
                    DriveItemStatus.QUEUED.value,
                    DriveItemStatus.PROCESSING.value,
                ]
            elif raw == DriveItemStatus.LINKML_ARTIFACT.value:
                statuses = [DriveItemStatus.LINKML_ARTIFACT.value]
                effective_include_artifacts = True
            else:
                statuses = [part.strip() for part in raw.split(",") if part.strip()]
                if DriveItemStatus.LINKML_ARTIFACT.value in statuses:
                    effective_include_artifacts = True
        return self.kb.db.list_drive_sync_items(
            watch_id=watch_id,
            statuses=statuses,
            query=query,
            include_artifacts=effective_include_artifacts,
            limit=limit,
        )

    def set_item_ignored(self, item_id: str, ignored: bool = True) -> DriveSyncItem | None:
        item = self.kb.db.get_drive_sync_item(item_id)
        if item is None:
            return None
        if (
            item.file_role == "linkml_artifact"
            or item.sync_status == DriveItemStatus.LINKML_ARTIFACT.value
        ):
            raise ValueError(
                "检测到 LinkML YAML 产物文件（处理后的文件），不能执行忽略或取消忽略操作。"
            )
        now = utc_now()
        if ignored:
            next_status = DriveItemStatus.IGNORED.value
        else:
            doc_exists = bool(
                item.document_id and self.kb.db.get_document(item.document_id) is not None
            )
            source_unchanged = bool(
                item.remote_checksum
                and item.last_processed_checksum
                and item.remote_checksum == item.last_processed_checksum
            )
            is_pending_agent = bool(
                item.extracted_summary.get("handed_off_to_agent")
                or item.extracted_summary.get("ontology_status") == "pending_agent"
            )
            if doc_exists and source_unchanged and not is_pending_agent:
                next_status = DriveItemStatus.PROCESSED.value
            elif item.linkml_artifact_detected:
                next_status = DriveItemStatus.LINKML_COMPLETED.value
            elif not doc_exists and not is_pending_agent:
                next_status = DriveItemStatus.PENDING_NEW.value
            elif source_unchanged:
                next_status = DriveItemStatus.PROCESSED.value
            else:
                next_status = DriveItemStatus.PENDING_UPDATED.value
        return self.kb.db.upsert_drive_sync_item(
            item.model_copy(
                update={
                    "sync_status": next_status,
                    "current_stage": "",
                    "updated_at": now,
                }
            )
        )

    def retract_item(self, item_id: str, *, remove_record: bool = False) -> dict[str, Any]:
        """Retract a Drive item's ingested document and dynamic ontology facts from the KB."""
        item = self.kb.db.get_drive_sync_item(item_id)
        if item is None:
            raise ValueError(f"Drive sync item '{item_id}' not found.")
        if (
            item.file_role == "linkml_artifact"
            or item.sync_status == DriveItemStatus.LINKML_ARTIFACT.value
        ):
            raise ValueError(
                "检测到 LinkML YAML 产物文件（处理后的文件），不能执行撤回操作。"
            )
        old_doc_id = item.document_id
        if old_doc_id:
            self.kb.delete_document(old_doc_id)

        should_delete_row = remove_record or (
            item.sync_status == DriveItemStatus.MISSING_REMOTE.value
        )
        if should_delete_row:
            with self.kb.db.lock, self.kb.db.conn:
                self.kb.db.conn.execute("DELETE FROM drive_sync_items WHERE id = ?", (item.id,))
        else:
            self.kb.db.upsert_drive_sync_item(
                item.model_copy(
                    update={
                        "sync_status": DriveItemStatus.PENDING_NEW.value,
                        "current_stage": "",
                        "document_id": None,
                        "last_processed_checksum": "",
                        "last_processed_modified_at": "",
                        "last_processed_at": None,
                        "extracted_summary": {},
                        "updated_at": utc_now(),
                    }
                )
            )
        return {
            "item_id": item.id,
            "retracted_document_id": old_doc_id,
            "deleted_item": should_delete_row,
            "ontology_revision": self.kb.graph_store.get_ontology_revision(),
        }

    # ------------------------------------------------------------------
    # Automated Batch Processing Queue & Cancellation
    # ------------------------------------------------------------------

    def start_processing(
        self,
        *,
        watch_id: str | None = None,
        item_ids: list[str] | None = None,
        include_updated: bool = True,
        retry_failed: bool = False,
        trigger: str = "manual",
        wait: bool = False,
        access_token: str | None = None,
    ) -> DriveSyncJob:
        """Launch automated download, ingestion, and dynamic ontology dissection for Drive items."""
        requested_id_set = {rid for rid in (item_ids or []) if rid} if item_ids else None
        blocked_statuses = {
            DriveItemStatus.LINKML_ARTIFACT.value,
            DriveItemStatus.LINKML_COMPLETED.value,
        }

        if watch_id and watch_id.strip():
            scoped_watch = self.kb.db.get_drive_watch(watch_id.strip())
            if scoped_watch is not None:
                self._ensure_local_mirror_allowed(scoped_watch.provider, scoped_watch.folder_ref)

        with self._job_lock:
            active_job, active_thread = self._pick_active_job_for_scope_unlocked(
                watch_id=watch_id,
                item_ids=requested_id_set,
            )
            if active_job is not None and not wait:
                return active_job

        if active_thread is not None and wait:
            active_thread.join(timeout=300.0)

        with self._job_lock:
            reserved_ids = self._reserved_item_ids_unlocked()
            if item_ids:
                targets: list[DriveSyncItem] = []
                seen_ids: set[str] = set()
                for raw_id in item_ids:
                    if not raw_id or raw_id in seen_ids:
                        continue
                    seen_ids.add(raw_id)
                    if raw_id in reserved_ids:
                        continue
                    found = self.kb.db.get_drive_sync_item(raw_id)
                    if found is None or (watch_id and found.watch_id != watch_id):
                        continue
                    item_watch = self.kb.db.get_drive_watch(found.watch_id)
                    if item_watch is not None:
                        self._ensure_local_mirror_allowed(
                            item_watch.provider, item_watch.folder_ref
                        )
                    # Hard guard: never process LinkML artifacts or linkml_completed source items.
                    if (
                        found.file_role == "linkml_artifact"
                        or found.sync_status in blocked_statuses
                    ):
                        continue
                    targets.append(found)
            else:
                target_statuses = [DriveItemStatus.PENDING_NEW.value]
                if include_updated:
                    target_statuses.append(DriveItemStatus.PENDING_UPDATED.value)
                if retry_failed:
                    target_statuses.append(DriveItemStatus.FAILED.value)
                candidates = self.kb.db.list_drive_sync_items(
                    watch_id=watch_id,
                    statuses=target_statuses,
                    include_artifacts=False,
                    limit=1000,
                )
                targets = [
                    it
                    for it in candidates
                    if it.id not in reserved_ids
                    and it.file_role != "linkml_artifact"
                    and it.sync_status not in blocked_statuses
                ]

            checked_watch_ids: set[str] = set()
            for target_item in targets:
                if target_item.watch_id in checked_watch_ids:
                    continue
                checked_watch_ids.add(target_item.watch_id)
                target_watch = self.kb.db.get_drive_watch(target_item.watch_id)
                if target_watch is not None:
                    self._ensure_local_mirror_allowed(
                        target_watch.provider, target_watch.folder_ref
                    )
            if not targets and not watch_id and not item_ids and trigger != "scheduler":
                for enabled_watch in self.kb.db.list_drive_watches(enabled_only=True):
                    self._ensure_local_mirror_allowed(
                        enabled_watch.provider, enabled_watch.folder_ref
                    )

            rev_before = self.kb.graph_store.get_ontology_revision()
            now = utc_now()
            if not targets:
                empty_job = DriveSyncJob(
                    id=str(uuid.uuid4()),
                    watch_id=watch_id,
                    trigger=trigger,
                    status="completed",
                    total_items=0,
                    ontology_revision_before=rev_before,
                    ontology_revision_after=rev_before,
                    started_at=now,
                    finished_at=now,
                )
                return self.kb.db.upsert_drive_sync_job(empty_job)

            job = DriveSyncJob(
                id=str(uuid.uuid4()),
                watch_id=watch_id,
                trigger=trigger,
                status="running",
                total_items=len(targets),
                ontology_revision_before=rev_before,
                ontology_revision_after=rev_before,
                started_at=now,
            )
            self.kb.db.upsert_drive_sync_job(job)

            for item in targets:
                self.kb.db.upsert_drive_sync_item(
                    item.model_copy(
                        update={
                            "sync_status": DriveItemStatus.QUEUED.value,
                            "current_stage": "queued",
                            "updated_at": now,
                        }
                    )
                )

            target_ids = [t.id for t in targets]
            self._active_jobs[job.id] = {
                "watch_id": watch_id,
                "item_ids": set(target_ids),
                "thread": None,
            }

            if wait:
                self._run_job(job.id, target_ids, access_token=access_token)
                return self.kb.db.get_drive_sync_job(job.id) or job

            worker = threading.Thread(
                target=self._run_job,
                args=(job.id, target_ids, access_token),
                name=f"doc-tor-drive-job-{job.id[:8]}",
                daemon=True,
            )
            self._active_jobs[job.id]["thread"] = worker
            worker.start()
            return self.kb.db.get_drive_sync_job(job.id) or job

    def _run_job(
        self,
        job_id: str,
        item_ids: list[str],
        access_token: str | None = None,
    ) -> None:
        completed = 0
        failed = 0
        skipped = 0
        results: list[dict[str, Any]] = []
        touched_watches: set[str] = set()
        cancelled = False

        try:
            for item_id in item_ids:
                with self._job_lock:
                    is_cancelled = job_id in self._cancelled_jobs
                item = self.kb.db.get_drive_sync_item(item_id)
                if item is None:
                    skipped += 1
                    continue

                if is_cancelled:
                    cancelled = True
                    skipped += 1
                    revert_status = (
                        DriveItemStatus.PENDING_UPDATED.value
                        if item.document_id
                        else DriveItemStatus.PENDING_NEW.value
                    )
                    self.kb.db.upsert_drive_sync_item(
                        item.model_copy(
                            update={
                                "sync_status": revert_status,
                                "current_stage": "",
                                "updated_at": utc_now(),
                            }
                        )
                    )
                    continue

                watch = self.kb.db.get_drive_watch(item.watch_id)
                if watch is None:
                    failed += 1
                    self.kb.db.upsert_drive_sync_item(
                        item.model_copy(
                            update={
                                "sync_status": DriveItemStatus.FAILED.value,
                                "current_stage": "",
                                "last_error": "Watch configuration no longer exists.",
                                "retry_count": item.retry_count + 1,
                                "updated_at": utc_now(),
                            }
                        )
                    )
                    continue

                # Stage 1: Downloading / Exporting from Google Drive
                now = utc_now()
                self.kb.db.upsert_drive_sync_item(
                    item.model_copy(
                        update={
                            "sync_status": DriveItemStatus.PROCESSING.value,
                            "current_stage": "downloading",
                            "updated_at": now,
                        }
                    )
                )
                self._update_job_progress(
                    job_id,
                    completed=completed,
                    failed=failed,
                    skipped=skipped,
                    current_item_id=item.id,
                    current_item_name=item.name,
                    current_stage="downloading",
                    item_results=results,
                )

                try:
                    prov = self._provider_for(
                        watch.provider,
                        watch.folder_ref,
                        access_token=access_token,
                    )
                    remote_stub = DriveRemoteFile(
                        remote_file_id=item.remote_file_id,
                        name=item.name,
                        rel_path=item.rel_path,
                        mime_type=item.mime_type,
                        size_bytes=item.size_bytes,
                        checksum=item.remote_checksum,
                        modified_at=item.remote_modified_at,
                        version=item.remote_version,
                        web_view_link=item.web_view_link,
                        is_google_workspace_doc=item.is_google_workspace_doc,
                        export_mime_type=item.export_mime_type,
                        export_extension=item.export_extension,
                        subfolder_tags=list(item.subfolder_tags),
                    )
                    raw_bytes, effective_filename = prov.download_file(
                        remote_stub, folder_ref=watch.folder_ref
                    )
                    if len(raw_bytes) > self.kb.settings.max_upload_bytes:
                        raise ValueError(
                            f"File '{item.name}' ({len(raw_bytes)} bytes) exceeds "
                            f"max_upload_bytes ({self.kb.settings.max_upload_bytes})."
                        )

                    # Stage 2: Ingesting, Embedding & Dynamic Ontology Dissection
                    self.kb.db.upsert_drive_sync_item(
                        item.model_copy(
                            update={
                                "sync_status": DriveItemStatus.PROCESSING.value,
                                "current_stage": "dissecting_ontology",
                                "updated_at": utc_now(),
                            }
                        )
                    )
                    self._update_job_progress(
                        job_id,
                        completed=completed,
                        failed=failed,
                        skipped=skipped,
                        current_item_id=item.id,
                        current_item_name=item.name,
                        current_stage="dissecting_ontology",
                        item_results=results,
                    )

                    merged_tags = _dedupe_tags(
                        [*watch.default_tags, *item.subfolder_tags, "gdrive"]
                    )
                    meta: dict[str, Any] = {
                        "tags": merged_tags,
                        "drive_file_id": item.remote_file_id,
                        "drive_watch_id": watch.id,
                        "drive_watch_name": watch.name,
                        "drive_rel_path": item.rel_path,
                        "drive_web_view_link": item.web_view_link,
                        "drive_checksum": item.remote_checksum,
                        "drive_modified_at": item.remote_modified_at,
                    }
                    if watch.default_domain:
                        meta["domain"] = watch.default_domain

                    stable_source_path = f"gdrive://{watch.id}/{item.remote_file_id}"
                    ingest_res = self.kb.ingest_bytes(
                        data=raw_bytes,
                        filename=effective_filename,
                        compile_wiki=watch.compile_wiki,
                        metadata=meta,
                        source_path=stable_source_path,
                        trigger="drive_sync",
                    )

                    extracted_summary = {
                        "chunks": ingest_res.get("chunks", 0),
                        "entities": ingest_res.get("entities", 0),
                        "links": ingest_res.get("links", 0),
                        "rules": ingest_res.get("rules", 0),
                        "constraints": ingest_res.get("constraints", 0),
                        "domains": ingest_res.get("domains", []),
                        "ontology_revision": ingest_res.get("ontology_revision", 0),
                        "updated": ingest_res.get("updated", False),
                        "deduplicated": ingest_res.get("deduplicated", False),
                    }
                    done_at = utc_now()
                    self.kb.db.upsert_drive_sync_item(
                        item.model_copy(
                            update={
                                "sync_status": DriveItemStatus.PROCESSED.value,
                                "current_stage": "",
                                "document_id": ingest_res["document_id"],
                                "last_run_id": ingest_res.get("run_id"),
                                "last_processed_checksum": item.remote_checksum,
                                "last_processed_modified_at": item.remote_modified_at,
                                "last_processed_at": done_at,
                                "extracted_summary": extracted_summary,
                                "last_error": "",
                                "updated_at": done_at,
                            }
                        )
                    )
                    completed += 1
                    touched_watches.add(watch.id)
                    results.append(
                        {
                            "item_id": item.id,
                            "name": item.name,
                            "status": "processed",
                            "document_id": ingest_res["document_id"],
                            "summary": extracted_summary,
                        }
                    )
                except Exception as exc:
                    logger.warning("Drive auto-processing failed for '%s': %s", item.name, exc)
                    failed += 1
                    err_str = str(exc)
                    self.kb.db.upsert_drive_sync_item(
                        item.model_copy(
                            update={
                                "sync_status": DriveItemStatus.FAILED.value,
                                "current_stage": "",
                                "last_error": err_str,
                                "retry_count": item.retry_count + 1,
                                "updated_at": utc_now(),
                            }
                        )
                    )
                    results.append(
                        {
                            "item_id": item.id,
                            "name": item.name,
                            "status": "failed",
                            "error": err_str,
                        }
                    )

                self._update_job_progress(
                    job_id,
                    completed=completed,
                    failed=failed,
                    skipped=skipped,
                    current_item_id="",
                    current_item_name="",
                    current_stage="",
                    item_results=results,
                )

            # Stamp last_synced_at on touched watches
            finished_at = utc_now()
            for wid in touched_watches:
                w_obj = self.kb.db.get_drive_watch(wid)
                if w_obj is not None:
                    self.kb.db.upsert_drive_watch(
                        w_obj.model_copy(
                            update={"last_synced_at": finished_at, "updated_at": finished_at}
                        )
                    )

            if cancelled:
                final_status = "cancelled"
            elif failed == 0:
                final_status = "completed"
            elif completed > 0:
                final_status = "partial_failed"
            else:
                final_status = "failed"

            job = self.kb.db.get_drive_sync_job(job_id)
            if job is not None:
                self.kb.db.upsert_drive_sync_job(
                    job.model_copy(
                        update={
                            "status": final_status,
                            "completed_items": completed,
                            "failed_items": failed,
                            "skipped_items": skipped,
                            "current_item_id": "",
                            "current_item_name": "",
                            "current_stage": "",
                            "ontology_revision_after": self.kb.graph_store.get_ontology_revision(),
                            "item_results": results,
                            "finished_at": finished_at,
                        }
                    )
                )
        finally:
            with self._job_lock:
                self._cancelled_jobs.discard(job_id)
                self._active_jobs.pop(job_id, None)

    def _update_job_progress(
        self,
        job_id: str,
        *,
        completed: int,
        failed: int,
        skipped: int,
        current_item_id: str,
        current_item_name: str,
        current_stage: str,
        item_results: list[dict[str, Any]],
    ) -> None:
        job = self.kb.db.get_drive_sync_job(job_id)
        if job is None:
            return
        self.kb.db.upsert_drive_sync_job(
            job.model_copy(
                update={
                    "completed_items": completed,
                    "failed_items": failed,
                    "skipped_items": skipped,
                    "current_item_id": current_item_id,
                    "current_item_name": current_item_name,
                    "current_stage": current_stage,
                    "ontology_revision_after": self.kb.graph_store.get_ontology_revision(),
                    "item_results": list(item_results),
                }
            )
        )

    def cancel_job(self, job_id: str) -> DriveSyncJob | None:
        job = self.kb.db.get_drive_sync_job(job_id)
        if job is None:
            return None
        if job.status != "running":
            return job
        with self._job_lock:
            self._cancelled_jobs.add(job_id)
        return self.kb.db.get_drive_sync_job(job_id) or job

    def get_job(self, job_id: str) -> DriveSyncJob | None:
        return self.kb.db.get_drive_sync_job(job_id)

    def list_jobs(
        self,
        *,
        watch_id: str | None = None,
        limit: int = 20,
    ) -> list[DriveSyncJob]:
        return self.kb.db.list_drive_sync_jobs(watch_id=watch_id, limit=limit)

    def get_status(self, *, watch_id: str | None = None) -> dict[str, Any]:
        watches = self.kb.db.list_drive_watches()
        enabled_watches = [w for w in watches if w.enabled]
        counts = self.kb.db.get_drive_sync_counts(watch_id=watch_id)

        recent_jobs = self.kb.db.list_drive_sync_jobs(watch_id=watch_id, limit=1)
        recent_job = recent_jobs[0].model_dump(mode="json") if recent_jobs else None
        active_job: dict[str, Any] | None = None
        with self._job_lock:
            aj, _ = self._pick_active_job_for_scope_unlocked(watch_id=watch_id)
            if aj is not None:
                active_job = aj.model_dump(mode="json")

        return {
            "watches_count": len(watches),
            "enabled_watches_count": len(enabled_watches),
            "counts": counts.model_dump(mode="json"),
            "active_job": active_job,
            "recent_job": recent_job,
            "scheduler_running": bool(
                self._scheduler_thread is not None and self._scheduler_thread.is_alive()
            ),
            "ontology_revision": self.kb.graph_store.get_ontology_revision(),
        }

    # ------------------------------------------------------------------
    # Startup Stale Job Recovery & Background Scheduled Polling Daemon
    # ------------------------------------------------------------------

    def recover_stale_jobs(self) -> dict[str, int]:
        """在启动或快照恢复后收敛遗留的僵尸作业与排队/处理中同步条目。"""
        now_iso = utc_now().isoformat()
        job_reason = "服务实例重启导致运行中的同步作业中断，已自动标记为失败。"
        processing_reason = "服务实例重启导致处理中的同步项中断，请重新触发处理。"
        queued_reason = "服务实例重启导致排队中的同步项中断，已重置为待处理状态。"

        recovered_jobs = 0
        recovered_processing = 0
        recovered_queued = 0

        with self._job_lock:
            alive_job_ids = {
                jid
                for jid, entry in self._active_jobs.items()
                if (thread := entry.get("thread")) is not None and thread.is_alive()
            }
            alive_item_ids: set[str] = set()
            alive_watch_all: set[str] = set()
            for jid in alive_job_ids:
                entry = self._active_jobs[jid]
                item_ids = set(entry.get("item_ids") or ())
                if item_ids:
                    alive_item_ids.update(item_ids)
                elif (wid := entry.get("watch_id")) is not None:
                    alive_watch_all.add(str(wid))

            with self.kb.db.lock, self.kb.db.conn:
                running_rows = self.kb.db.conn.execute(
                    "SELECT id, error FROM drive_sync_jobs WHERE status = 'running'"
                ).fetchall()
                for row in running_rows:
                    jid = str(row["id"])
                    if jid in alive_job_ids:
                        continue
                    prev_error = str(row["error"] or "").strip()
                    new_error = f"{prev_error} | {job_reason}" if prev_error else job_reason
                    self.kb.db.conn.execute(
                        """
                        UPDATE drive_sync_jobs
                        SET status = 'failed',
                            current_item_id = '',
                            current_item_name = '',
                            current_stage = '',
                            error = ?,
                            finished_at = ?
                        WHERE id = ? AND status = 'running'
                        """,
                        (new_error, now_iso, jid),
                    )
                    recovered_jobs += 1

                item_rows = self.kb.db.conn.execute(
                    """
                    SELECT id, watch_id, sync_status, document_id, last_processed_checksum
                    FROM drive_sync_items
                    WHERE sync_status IN ('queued', 'processing')
                    """
                ).fetchall()
                for row in item_rows:
                    item_id = str(row["id"])
                    watch_id = str(row["watch_id"])
                    if item_id in alive_item_ids or watch_id in alive_watch_all:
                        continue
                    status = str(row["sync_status"])
                    if status == "processing":
                        self.kb.db.conn.execute(
                            """
                            UPDATE drive_sync_items
                            SET sync_status = 'failed',
                                current_stage = '',
                                last_error = ?,
                                updated_at = ?
                            WHERE id = ? AND sync_status = 'processing'
                            """,
                            (processing_reason, now_iso, item_id),
                        )
                        recovered_processing += 1
                    else:
                        has_prior = bool(
                            str(row["document_id"] or "").strip()
                            or str(row["last_processed_checksum"] or "").strip()
                        )
                        target_status = "pending_updated" if has_prior else "pending_new"
                        self.kb.db.conn.execute(
                            """
                            UPDATE drive_sync_items
                            SET sync_status = ?,
                                current_stage = '',
                                last_error = ?,
                                updated_at = ?
                            WHERE id = ? AND sync_status = 'queued'
                            """,
                            (target_status, queued_reason, now_iso, item_id),
                        )
                        recovered_queued += 1

        stats = {
            "recovered_jobs": recovered_jobs,
            "recovered_items": recovered_processing + recovered_queued,
            "recovered_queued_items": recovered_queued,
            "recovered_processing_items": recovered_processing,
        }
        self.last_stale_recovery = dict(stats)
        if recovered_jobs or recovered_processing or recovered_queued:
            logger.warning(
                "drive_stale_jobs_recovered jobs=%d processing_items=%d queued_items=%d",
                recovered_jobs,
                recovered_processing,
                recovered_queued,
            )
        return stats

    def start_background_scheduler(self, *, tick_seconds: float = 2.0) -> None:
        """Start daemon watcher polling enabled `scheduled_background` Drive directories."""
        effective_poll = bool(
            getattr(
                self.kb.settings,
                "effective_drive_auto_poll_enabled",
                self.kb.settings.drive_auto_poll_enabled,
            )
        )
        if not effective_poll:
            return
        with self._job_lock:
            if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
                return
            self._scheduler_stop.clear()
            thread = threading.Thread(
                target=self._scheduler_loop,
                args=(max(0.2, float(tick_seconds)),),
                name="doc-tor-drive-scheduler",
                daemon=True,
            )
            self._scheduler_thread = thread
            thread.start()

    def stop_background_scheduler(self, *, timeout: float = 5.0) -> None:
        self._scheduler_stop.set()
        active_threads: list[threading.Thread] = []
        with self._job_lock:
            sched = self._scheduler_thread
            self._scheduler_thread = None
            for jid, entry in self._active_jobs.items():
                self._cancelled_jobs.add(jid)
                thread = entry.get("thread")
                if thread is not None:
                    active_threads.append(thread)
        if sched is not None and sched.is_alive():
            sched.join(timeout=timeout)
        for active in active_threads:
            if active.is_alive():
                active.join(timeout=timeout)

    def _scheduler_loop(self, tick_seconds: float) -> None:
        while not self._scheduler_stop.wait(tick_seconds):
            try:
                if self._has_any_active_job():
                    continue
                now = utc_now()
                watches = self.kb.db.list_drive_watches(enabled_only=True)
                for watch in watches:
                    if self._scheduler_stop.is_set():
                        return
                    if watch.auto_process_mode != AutoProcessMode.SCHEDULED_BACKGROUND.value:
                        continue
                    if not self._is_watch_due(watch, now):
                        continue
                    if self._is_local_mirror_disabled_watch(watch.provider, watch.folder_ref):
                        continue
                    self.scan(
                        watch_id=watch.id,
                        trigger="scheduler",
                        auto_process=True,
                        wait_auto=True,
                    )
            except Exception as exc:  # pragma: no cover - defensive daemon guard
                logger.warning("Drive background scheduler iteration failed: %s", exc)

    @staticmethod
    def _is_watch_due(watch: DriveWatchConfig, now: datetime) -> bool:
        if watch.last_scanned_at is None:
            return True
        elapsed = (now - watch.last_scanned_at).total_seconds()
        return elapsed >= float(watch.poll_interval_seconds)

    # ------------------------------------------------------------------
    # User Google Drive Storage Lifecycle (Drive REST API v3)
    # ------------------------------------------------------------------

    def get_user_storage_about(self, *, access_token: str) -> dict[str, Any]:
        """Return signed-in user's Google Drive info and storage quota."""
        with self._rest_provider_for_token(access_token) as prov:
            return prov.get_about()

    def ensure_watch_for_folder(
        self,
        folder_id: str,
        *,
        folder_name: str = "",
        folder_url: str = "",
        auto_process_mode: str = "manual_confirm",
    ) -> DriveWatchConfig:
        """Find or create a ``drive_api`` watch bound to ``folder_id``."""
        clean_id = (folder_id or "").strip()
        if not clean_id:
            raise ValueError("folder_id must not be empty.")
        for existing in self.kb.db.list_drive_watches():
            if existing.resolved_folder_id == clean_id or existing.folder_ref.strip() == clean_id:
                patch: dict[str, Any] = {}
                if folder_name and existing.name != folder_name:
                    patch["name"] = folder_name
                if folder_url and existing.folder_url != folder_url:
                    patch["folder_url"] = folder_url
                if existing.provider != DriveProviderKind.DRIVE_API.value:
                    patch["provider"] = DriveProviderKind.DRIVE_API.value
                if not existing.enabled:
                    patch["enabled"] = True
                if patch:
                    patch["updated_at"] = utc_now()
                    return self.kb.db.upsert_drive_watch(existing.model_copy(update=patch))
                return existing

        resolved_url = folder_url or f"https://drive.google.com/drive/folders/{clean_id}"
        created = self.create_watch(
            name=(folder_name or "").strip() or clean_id,
            folder_ref=clean_id,
            provider=DriveProviderKind.DRIVE_API.value,
            auto_process_mode=auto_process_mode,
            enabled=True,
        )
        if created.folder_url != resolved_url or created.resolved_folder_id != clean_id:
            created = self.kb.db.upsert_drive_watch(
                created.model_copy(
                    update={
                        "resolved_folder_id": clean_id,
                        "folder_url": resolved_url,
                        "updated_at": utc_now(),
                    }
                )
            )
        return created

    def ensure_watch_from_context(
        self,
        folder_id: str | None,
        *,
        folder_name: str = "",
        folder_url: str = "",
    ) -> DriveWatchConfig | None:
        """Idempotently restore a ``drive_api`` watch from Drive request headers.

        Intended for ephemeral Cloud Run cold starts where SQLite starts empty while the
        frontend still sends ``X-DocTor-Drive-Folder-Id``. Returns ``None`` when no valid
        Google Drive folder ID is supplied.
        """
        import re

        clean_id = (folder_id or "").strip()
        if not clean_id:
            return None
        parsed = parse_drive_folder_ref(clean_id)
        if parsed["kind"] == "local_path":
            return None
        resolved_id = parsed["value"] if parsed["kind"] == "drive_id" else clean_id
        if not resolved_id or not re.fullmatch(r"[A-Za-z0-9_-]+", resolved_id):
            return None
        for existing in self.kb.db.list_drive_watches():
            if (
                existing.resolved_folder_id == resolved_id
                or existing.folder_ref.strip() == resolved_id
            ):
                return existing
        return self.ensure_watch_for_folder(
            resolved_id,
            folder_name=folder_name,
            folder_url=folder_url or parsed.get("folder_url", ""),
        )

    def setup_user_storage(
        self,
        *,
        access_token: str,
        mode: str = "bind",
        folder_name: str = "",
        folder_ref: str = "",
        auto_process_mode: str = "manual_confirm",
    ) -> dict[str, Any]:
        """First-time setup or switch of user's persistent Google Drive storage folder."""
        clean_mode = (mode or "bind").strip().lower()
        if clean_mode not in {"create", "bind"}:
            raise ValueError("mode must be 'create' or 'bind'.")
        clean_folder_name = (folder_name or "").strip()
        if clean_mode == "create" and not clean_folder_name:
            raise ValueError(
                "Google Drive sync folder name is required "
                "(请指定要创建的 Google Drive 同步目录名称)."
            )
        cleaned_ref = (folder_ref or "").strip()
        if clean_mode == "bind" and not cleaned_ref:
            raise ValueError("folder_ref must not be empty when mode='bind'.")

        with self._rest_provider_for_token(access_token) as prov:
            quota_info: dict[str, Any] | None = None
            try:
                quota_info = prov.get_about()
            except DriveSyncError:
                quota_info = None

            if clean_mode == "create":
                folder = prov.ensure_root_folder(clean_folder_name)
                folder_id = folder["folder_id"]
                resolved_name = folder["folder_name"]
                folder_url = folder["folder_url"]
                created = bool(folder["created"])
                _, _, files = prov.list_files(folder_id, include_subfolders=True)
                sample_count = len(files)
            else:
                conn = prov.check_connection(cleaned_ref, raise_on_error=True)
                folder_id = str(conn["resolved_folder_id"])
                resolved_name = str(conn["folder_name"] or folder_id)
                folder_url = str(
                    conn["folder_url"] or f"https://drive.google.com/drive/folders/{folder_id}"
                )
                created = False
                sample_count = int(conn.get("sample_file_count") or 0)

        watch = self.ensure_watch_for_folder(
            folder_id,
            folder_name=resolved_name,
            folder_url=folder_url,
            auto_process_mode=auto_process_mode,
        )
        return {
            "ok": True,
            "folder_id": folder_id,
            "folder_name": resolved_name,
            "folder_url": folder_url,
            "created": created,
            "watch_id": watch.id,
            "existing_file_count": sample_count,
            "about": quota_info,
        }

    def list_user_storage_files(
        self,
        *,
        access_token: str,
        folder_id: str,
    ) -> dict[str, Any]:
        """List source files in user's Drive folder, hiding control files and pairing LinkML."""
        clean_id = (folder_id or "").strip()
        if not clean_id:
            raise ValueError("folder_id must not be empty.")
        with self._rest_provider_for_token(access_token) as prov:
            resolved_id, folder_url, remote_files = prov.list_files(
                clean_id,
                include_subfolders=True,
            )
            task_list_found, task_entries = _read_task_list(prov, clean_id)

        doc_by_drive_id: dict[str, str] = {}
        for doc in self.kb.db.list_documents():
            did = str(doc.metadata.get("drive_file_id") or "").strip()
            if did:
                doc_by_drive_id[did] = doc.id

        # Separate source files from hidden control files and LinkML/ artifact outputs.
        source_files: list[DriveRemoteFile] = []
        artifact_entries: list[tuple[DriveRemoteFile, str]] = []
        for rf in remote_files:
            if is_handoff_control_file(rf.rel_path) or is_handoff_control_file(rf.name):
                continue
            dir_segs, _ = _split_rel_path(rf.rel_path)
            in_linkml_dir = any(is_linkml_output_dir(seg) for seg in dir_segs)
            if in_linkml_dir:
                parent_dir = dir_segs[-1] if dir_segs else ""
                classified = classify_yaml_artifact(
                    rf.name,
                    raw_bytes=None,
                    parent_dir_name=parent_dir or None,
                    rel_path=rf.rel_path,
                )
                art_kind = (
                    classified
                    if is_linkml_artifact_kind(classified)
                    else ("linkml_data" if ".data." in rf.name.lower() else "linkml_schema")
                )
                artifact_entries.append((rf, art_kind))
                continue
            if _is_yaml_filename(rf.name) and is_agent_handoff_artifact(rf.name):
                classified = classify_yaml_artifact(rf.name, raw_bytes=None, rel_path=rf.rel_path)
                artifact_entries.append(
                    (rf, classified if is_linkml_artifact_kind(classified) else "linkml_schema")
                )
                continue
            source_files.append(rf)

        subdir_art_map: dict[tuple[str, str], list[DriveRemoteFile]] = {}
        flat_art_map: dict[tuple[str, str], list[DriveRemoteFile]] = {}
        artifact_kind_by_id: dict[str, str] = {}
        artifact_by_rel: dict[str, DriveRemoteFile] = {}
        artifact_by_name: dict[str, list[DriveRemoteFile]] = {}
        for art_rf, art_kind in artifact_entries:
            artifact_kind_by_id[art_rf.remote_file_id] = art_kind
            artifact_by_rel[normalize_task_path(art_rf.rel_path).lower()] = art_rf
            artifact_by_name.setdefault(_nfc_lower(art_rf.name), []).append(art_rf)
            owner_dir, in_subdir = _artifact_owner_dir(art_rf.rel_path)
            if owner_dir is None:
                continue
            art_stem = extract_linkml_artifact_stem(art_rf.name)
            if not art_stem:
                continue
            if in_subdir:
                subdir_art_map.setdefault((owner_dir, art_stem), []).append(art_rf)
            elif is_agent_handoff_artifact(art_rf.name):
                flat_art_map.setdefault((owner_dir, art_stem), []).append(art_rf)

        stem_sources_in_dir: dict[tuple[str, str], list[DriveRemoteFile]] = {}
        for src_rf in source_files:
            src_dir = _source_dir_key(src_rf.rel_path)
            src_stem = extract_source_stem_for_linkml(src_rf.name)
            if src_stem:
                stem_sources_in_dir.setdefault((src_dir, src_stem), []).append(src_rf)

        files_out: list[dict[str, Any]] = []
        for rf in source_files:
            indexed_doc_id = doc_by_drive_id.get(rf.remote_file_id)
            matched_arts, _, _ = _match_artifacts_for_source(
                rf,
                None,
                subdir_art_map=subdir_art_map,
                flat_art_map=flat_art_map,
                stem_sources_in_dir=stem_sources_in_dir,
            )
            task_entry = match_task_entry(
                rf.rel_path,
                rf.name,
                rf.remote_file_id,
                task_entries,
                document_id=indexed_doc_id or "",
            )
            entry_art_hits = _resolve_output_files_for_entry(
                task_entry,
                artifact_by_rel=artifact_by_rel,
                artifact_by_name=artifact_by_name,
            )
            if entry_art_hits:
                matched_arts = [*matched_arts, *entry_art_hits]
            art_files, art_ids, art_refs = _sort_and_extract_artifacts(
                matched_arts,
                artifact_kind_by_id,
            )
            has_artifacts = bool(art_refs)
            tl_status = task_entry.normalized_status if task_entry is not None else ""
            tl_progress = task_entry.progress if task_entry is not None else None
            tl_error = task_entry.error if task_entry is not None else ""
            if task_entry is not None and task_entry.is_completed and not tl_status:
                tl_status = "completed"

            sync_status = (
                DriveItemStatus.PROCESSED.value
                if indexed_doc_id
                else (DriveItemStatus.LINKML_COMPLETED.value if has_artifacts else "")
            )
            is_complete = bool(indexed_doc_id) or has_artifacts

            files_out.append(
                {
                    **rf.model_dump(mode="json"),
                    "indexed_document_id": indexed_doc_id,
                    "sync_status": sync_status,
                    "linkml_artifacts": [a.model_dump(mode="json") for a in art_refs],
                    "linkml_artifact_files": art_files,
                    "linkml_artifact_remote_ids": art_ids,
                    "task_list_status": tl_status,
                    "task_list_progress": tl_progress,
                    "task_list_error": tl_error,
                    "is_processed_complete": is_complete,
                }
            )
        return {
            "folder_id": resolved_id,
            "folder_url": folder_url,
            "total": len(files_out),
            "indexed_count": sum(1 for f in files_out if f["indexed_document_id"]),
            "task_list_found": task_list_found,
            "task_list_count": len(task_entries),
            "hidden_artifact_count": len(artifact_entries),
            "files": files_out,
        }

    def stage_temp_file_and_upload_to_drive(
        self,
        *,
        access_token: str,
        folder_id: str,
        folder_name: str = "",
        folder_url: str = "",
        filename: str,
        data: bytes,
        rel_subdir: str = "",
        temp_base_dir: Path | None = None,
        on_staged: Callable[[Path], None] | None = None,
    ) -> tuple[DriveRemoteFile, DriveWatchConfig]:
        """Stage ``data`` into a local temp file, upload via Drive REST API v3, and clean up.

        Always removes the staged local temp file and its directory on both upload success
        and failure so local temporary storage never leaks.
        """
        clean_id = (folder_id or "").strip()
        if not clean_id:
            raise ValueError(
                "Google Drive sync folder_id is required "
                "(请先配置 Google Drive 同步目录后再上传文件)."
            )
        clean_name = sanitize_utf8_filename(filename, ext="")
        watch = self.ensure_watch_for_folder(
            clean_id,
            folder_name=folder_name,
            folder_url=folder_url,
        )
        stage_dir, staged_path = stage_bytes_to_temp_file(
            clean_name,
            data,
            temp_base_dir=temp_base_dir,
        )
        try:
            if on_staged is not None:
                on_staged(staged_path)
            with self._rest_provider_for_token(access_token) as prov:
                remote = prov.upload_file_path(
                    clean_id,
                    staged_path,
                    remote_name=clean_name,
                    rel_subdir=rel_subdir,
                )
            if not (remote.remote_file_id or "").strip():
                raise DriveSyncError(
                    f"Google Drive upload for '{clean_name}' did not return a remote_file_id."
                )
            cleanup_staged_temp_file(stage_dir, staged_path)
            return remote, watch
        finally:
            cleanup_staged_temp_file(stage_dir, staged_path)

    def upload_user_file(
        self,
        *,
        access_token: str,
        folder_id: str,
        folder_name: str = "",
        folder_url: str = "",
        filename: str,
        data: bytes,
        rel_subdir: str = "",
        temp_base_dir: Path | None = None,
        on_staged: Callable[[Path], None] | None = None,
    ) -> tuple[DriveRemoteFile, DriveWatchConfig]:
        """Stage file bytes locally, upload to user's Drive folder via REST API v3, and clean up."""
        return self.stage_temp_file_and_upload_to_drive(
            access_token=access_token,
            folder_id=folder_id,
            folder_name=folder_name,
            folder_url=folder_url,
            filename=filename,
            data=data,
            rel_subdir=rel_subdir,
            temp_base_dir=temp_base_dir,
            on_staged=on_staged,
        )

    def mark_uploaded_item_processed(
        self,
        watch: DriveWatchConfig,
        remote: DriveRemoteFile,
        *,
        document_id: str,
        ingest_res: dict[str, Any],
    ) -> DriveSyncItem:
        """Record a directly uploaded Drive file as PROCESSED so future scans never duplicate it."""
        now = utc_now()
        fmt_label = _detect_format_label(remote.name, remote.export_extension, remote.mime_type)
        summary: dict[str, Any] = {
            "chunks": ingest_res.get("chunks", 0),
            "entities": ingest_res.get("entities", 0),
            "links": ingest_res.get("links", 0),
            "rules": ingest_res.get("rules", 0),
            "constraints": ingest_res.get("constraints", 0),
        }
        item = DriveSyncItem(
            id=str(uuid.uuid4()),
            watch_id=watch.id,
            watch_name=watch.name,
            remote_file_id=remote.remote_file_id,
            name=remote.name,
            rel_path=remote.rel_path,
            mime_type=remote.mime_type,
            detected_format=fmt_label,
            size_bytes=remote.size_bytes,
            remote_checksum=remote.checksum,
            remote_modified_at=remote.modified_at,
            remote_version=remote.version,
            web_view_link=remote.web_view_link,
            is_google_workspace_doc=remote.is_google_workspace_doc,
            export_mime_type=remote.export_mime_type,
            export_extension=remote.export_extension,
            subfolder_tags=list(remote.subfolder_tags),
            sync_status=DriveItemStatus.PROCESSED.value,
            file_role="source",
            document_id=document_id,
            last_processed_checksum=remote.checksum,
            last_processed_modified_at=remote.modified_at,
            last_processed_at=now,
            extracted_summary=summary,
            discovered_at=now,
            updated_at=now,
        )
        return self.kb.db.upsert_drive_sync_item(item)

    def mark_agent_queued_item(
        self,
        *,
        doc_id: str,
        drive_file: dict[str, Any] | None = None,
        source_file: str = "",
        folder_id: str = "",
        folder_name: str = "",
        watch_id: str | None = None,
        content_hash: str = "",
    ) -> DriveSyncItem | None:
        """Record an offline-agent handoff ``<doc_id>.md`` as a managed non-pending source item."""
        remote_meta = drive_file or {}
        remote_file_id = str(remote_meta.get("file_id") or "").strip()
        if not remote_file_id:
            return None

        watch: DriveWatchConfig | None = None
        if watch_id and watch_id.strip():
            watch = self.kb.db.get_drive_watch(watch_id.strip())
        if watch is None and folder_id and folder_id.strip():
            clean_fid = folder_id.strip()
            for candidate in self.kb.db.list_drive_watches():
                if (
                    candidate.resolved_folder_id == clean_fid
                    or candidate.folder_ref.strip() == clean_fid
                ):
                    watch = candidate
                    break
        from doc_tor.storage.drive_providers import is_local_mirror_allowed

        if watch is None and is_local_mirror_allowed(self.kb.settings):
            enabled = self.kb.db.list_drive_watches(enabled_only=True)
            local_matches = [
                w
                for w in enabled
                if w.provider == DriveProviderKind.LOCAL_MIRROR.value
                or parse_drive_folder_ref(w.folder_ref).get("kind") == "local_path"
            ]
            if local_matches:
                watch = local_matches[0]
        if watch is None:
            return None

        now = utc_now()
        rel_path = (source_file or str(remote_meta.get("name") or f"{doc_id}.md")).strip()
        name = Path(rel_path).name or f"{doc_id}.md"
        checksum = str(
            remote_meta.get("checksum")
            or remote_meta.get("md5_checksum")
            or content_hash
            or ""
        ).strip()
        modified_at = str(remote_meta.get("modified_time") or "").strip()
        size_bytes = int(remote_meta.get("size_bytes") or remote_meta.get("size") or 0)
        web_link = str(remote_meta.get("web_view_link") or "").strip()

        existing = self.kb.db.get_drive_sync_item_by_remote(watch.id, remote_file_id)
        summary = {
            "handed_off_to_agent": True,
            "ontology_status": "pending_agent",
            "note": "已交接至离线助手等待生成 LinkML 产物。",
        }
        if existing is not None:
            merged_summary = {**existing.extracted_summary, **summary}
            updated = existing.model_copy(
                update={
                    "name": name,
                    "rel_path": rel_path,
                    "size_bytes": size_bytes or existing.size_bytes,
                    "remote_checksum": checksum or existing.remote_checksum,
                    "remote_modified_at": modified_at or existing.remote_modified_at,
                    "web_view_link": web_link or existing.web_view_link,
                    "sync_status": DriveItemStatus.PROCESSED.value,
                    "file_role": "source",
                    "document_id": doc_id,
                    "last_processed_checksum": checksum or existing.remote_checksum,
                    "last_processed_modified_at": modified_at or existing.remote_modified_at,
                    "last_processed_at": now,
                    "extracted_summary": merged_summary,
                    "current_stage": "",
                    "last_error": "",
                    "updated_at": now,
                }
            )
            return self.kb.db.upsert_drive_sync_item(updated)

        new_item = DriveSyncItem(
            id=str(uuid.uuid4()),
            watch_id=watch.id,
            watch_name=folder_name or watch.name,
            remote_file_id=remote_file_id,
            name=name,
            rel_path=rel_path,
            mime_type="text/markdown",
            detected_format="md",
            size_bytes=size_bytes,
            remote_checksum=checksum,
            remote_modified_at=modified_at,
            remote_version=str(remote_meta.get("head_revision_id") or "").strip(),
            web_view_link=web_link,
            sync_status=DriveItemStatus.PROCESSED.value,
            file_role="source",
            document_id=doc_id,
            last_processed_checksum=checksum,
            last_processed_modified_at=modified_at,
            last_processed_at=now,
            extracted_summary=summary,
            discovered_at=now,
            updated_at=now,
        )
        return self.kb.db.upsert_drive_sync_item(new_item)

    def mark_linkml_imported_item(
        self,
        *,
        document_id: str,
        watch_id: str | None = None,
        remote_file_id: str = "",
        source_file: str = "",
        artifact_files: list[str] | None = None,
        artifact_remote_ids: list[str] | None = None,
        artifacts: list[LinkMLArtifactRef] | None = None,
        completion_source: str = "manifest_flat",
        import_result: dict[str, Any] | None = None,
        extra_summary: dict[str, Any] | None = None,
    ) -> int:
        """Backfill matching ``drive_sync_items`` as ``processed`` after LinkML import."""
        now = utc_now()
        matched_items: dict[str, DriveSyncItem] = {}
        all_items = self.kb.db.list_drive_sync_items(
            watch_id=watch_id,
            include_artifacts=False,
            limit=5000,
        )
        clean_doc_id = (document_id or "").strip()
        clean_remote_id = (remote_file_id or "").strip()
        clean_source_rel = (source_file or "").strip().replace("\\", "/")

        for item in all_items:
            if item.file_role == "linkml_artifact":
                continue
            if (
                (clean_doc_id and item.document_id == clean_doc_id)
                or (clean_remote_id and item.remote_file_id == clean_remote_id)
                or (clean_source_rel and item.rel_path.replace("\\", "/") == clean_source_rel)
            ):
                matched_items[item.id] = item

        if not matched_items:
            return 0

        res = import_result or {}
        imp_summary: dict[str, Any] = {
            "entities": res.get("entities_upserted", 0),
            "object_types": res.get("object_types_upserted", 0),
            "link_types": res.get("link_types_upserted", 0),
            "enums": res.get("enums_count", 0),
            "links": res.get("links_upserted", 0),
            "rules": res.get("rules_upserted", 0),
            "constraints": res.get("constraints_upserted", 0),
            "domains": res.get("domains", []),
            "ontology_revision": res.get("ontology_revision", 0),
            "ontology_status": "imported_linkml",
        }
        if extra_summary:
            imp_summary.update(extra_summary)
        updated_count = 0
        # Pre-index watch artifact rows so newly added paths can resolve remote IDs cleanly.
        watch_ids = {it.watch_id for it in matched_items.values()}
        art_rows_by_watch: dict[str, dict[str, DriveSyncItem]] = {}
        for wid in watch_ids:
            by_rel: dict[str, DriveSyncItem] = {}
            for row in self.kb.db.list_drive_sync_items(
                watch_id=wid, include_artifacts=True, limit=5000
            ):
                if row.file_role == "linkml_artifact":
                    by_rel[normalize_task_path(row.rel_path).lower()] = row
            art_rows_by_watch[wid] = by_rel

        provided_files = list(artifact_files or [])
        provided_ids = list(artifact_remote_ids or [])
        provided_refs = {
            normalize_task_path(ref.rel_path).lower(): ref for ref in (artifacts or [])
        }

        for item in matched_items.values():
            by_rel_rows = art_rows_by_watch.get(item.watch_id, {})
            # Build aligned map keyed by normalized rel_path.
            aligned_refs: dict[str, LinkMLArtifactRef] = {}
            for ref in item.linkml_artifacts:
                aligned_refs[normalize_task_path(ref.rel_path).lower()] = ref
            for idx, rel in enumerate(item.linkml_artifact_files):
                norm_key = normalize_task_path(rel).lower()
                if norm_key and norm_key not in aligned_refs:
                    rid = (
                        item.linkml_artifact_remote_ids[idx]
                        if idx < len(item.linkml_artifact_remote_ids)
                        else ""
                    )
                    db_row = by_rel_rows.get(norm_key)
                    aligned_refs[norm_key] = LinkMLArtifactRef(
                        remote_file_id=rid or (db_row.remote_file_id if db_row else ""),
                        name=(
                            db_row.name if db_row else Path(rel.replace("\\", "/")).name
                        ),
                        rel_path=rel,
                        kind=_short_artifact_kind(
                            rel, db_row.linkml_artifact_kind or "" if db_row else ""
                        ),
                        web_view_link=db_row.web_view_link if db_row else "",
                        size_bytes=db_row.size_bytes if db_row else 0,
                        modified_at=db_row.remote_modified_at if db_row else "",
                    )
            for idx, rel in enumerate(provided_files):
                cleaned_rel = str(rel or "").strip()
                if not cleaned_rel:
                    continue
                norm_key = normalize_task_path(cleaned_rel).lower()
                if norm_key in provided_refs:
                    aligned_refs[norm_key] = provided_refs[norm_key]
                    continue
                existing_ref = aligned_refs.get(norm_key)
                rid = provided_ids[idx] if idx < len(provided_ids) else ""
                db_row = by_rel_rows.get(norm_key)
                if existing_ref is not None:
                    if not existing_ref.remote_file_id and (rid or db_row):
                        aligned_refs[norm_key] = existing_ref.model_copy(
                            update={
                                "remote_file_id": rid or (db_row.remote_file_id if db_row else "")
                            }
                        )
                else:
                    aligned_refs[norm_key] = LinkMLArtifactRef(
                        remote_file_id=rid or (db_row.remote_file_id if db_row else ""),
                        name=db_row.name if db_row else Path(cleaned_rel.replace("\\", "/")).name,
                        rel_path=cleaned_rel,
                        kind=_short_artifact_kind(
                            cleaned_rel, db_row.linkml_artifact_kind or "" if db_row else ""
                        ),
                        web_view_link=db_row.web_view_link if db_row else "",
                        size_bytes=db_row.size_bytes if db_row else 0,
                        modified_at=db_row.remote_modified_at if db_row else "",
                    )
            for norm_key, ref in provided_refs.items():
                aligned_refs.setdefault(norm_key, ref)

            sorted_refs = sorted(
                aligned_refs.values(),
                key=lambda a: (a.rel_path.lower(), a.remote_file_id),
            )
            merged_arts = [a.rel_path for a in sorted_refs]
            merged_ids = [a.remote_file_id for a in sorted_refs]
            resolved_source = item.linkml_completion_source or completion_source
            merged_summary = {**item.extracted_summary, **imp_summary}
            merged_summary.pop("handed_off_to_agent", None)
            merged_summary.pop("auto_import_error", None)
            self.kb.db.upsert_drive_sync_item(
                item.model_copy(
                    update={
                        "sync_status": DriveItemStatus.PROCESSED.value,
                        "file_role": "source",
                        "document_id": clean_doc_id or item.document_id,
                        "linkml_artifact_detected": True,
                        "linkml_artifact_files": merged_arts,
                        "linkml_artifact_remote_ids": merged_ids,
                        "linkml_artifacts": sorted_refs,
                        "linkml_completion_source": resolved_source,
                        "is_processed_complete": True,
                        "last_processed_checksum": (
                            item.remote_checksum or item.last_processed_checksum
                        ),
                        "last_processed_modified_at": (
                            item.remote_modified_at or item.last_processed_modified_at
                        ),
                        "last_processed_at": now,
                        "extracted_summary": merged_summary,
                        "current_stage": "",
                        "last_error": "",
                        "updated_at": now,
                    }
                )
            )
            updated_count += 1
        return updated_count

    def _record_auto_import_failure(
        self,
        item: DriveSyncItem,
        *,
        error_message: str,
        artifact_sig: str = "",
    ) -> DriveSyncItem:
        now = utc_now()
        updated_summary = {
            **item.extracted_summary,
            "auto_import_status": "failed",
            "auto_import_error": error_message,
        }
        if artifact_sig:
            updated_summary["auto_import_artifact_sig"] = artifact_sig
        failed_item = item.model_copy(
            update={
                "sync_status": DriveItemStatus.LINKML_COMPLETED.value,
                "is_processed_complete": True,
                "current_stage": "",
                "last_error": error_message,
                "extracted_summary": updated_summary,
                "updated_at": now,
            }
        )
        return self.kb.db.upsert_drive_sync_item(failed_item)

    def _import_linkml_for_item(
        self,
        *,
        watch: DriveWatchConfig,
        item: DriveSyncItem,
        artifacts: list[DriveRemoteFile],
        prov: DriveFolderProvider,
        trigger: str = "drive_auto_import",
        prefetched_bytes: dict[str, bytes] | None = None,
    ) -> tuple[DriveSyncItem, dict[str, Any]]:
        """Download, classify, and deterministically import LinkML YAML(s) for a source item.

        Zero LLM calls. Auth errors (401/403) are re-raised without overwriting item state.
        All other errors record ``auto_import_status="failed"`` on ``item`` and re-raise.
        """
        ordered_arts = sorted(
            {a.remote_file_id or a.rel_path: a for a in artifacts}.values(),
            key=lambda a: (a.rel_path.lower(), a.remote_file_id),
        )
        artifact_sig = _compute_artifact_signature(ordered_arts)
        cache = prefetched_bytes or {}

        try:
            downloaded: list[tuple[DriveRemoteFile, bytes]] = []
            for art_rf in ordered_arts:
                cached = cache.get(art_rf.remote_file_id)
                if cached is not None:
                    raw_bytes = cached
                else:
                    raw_bytes, _eff_name = prov.download_file(art_rf, folder_ref=watch.folder_ref)
                downloaded.append((art_rf, raw_bytes))

            schema_yaml, data_yaml, schema_dict, data_dict, import_mode = (
                _assemble_linkml_payload(downloaded)
            )

            existing_doc_id = (
                item.document_id
                if (item.document_id and self.kb.db.get_document(item.document_id) is not None)
                else None
            )
            yaml_has_title = bool(
                str(
                    data_dict.get("document_title")
                    or data_dict.get("title")
                    or schema_dict.get("title")
                    or ""
                ).strip()
            )
            doc_title = "" if yaml_has_title else (Path(item.name).stem or item.name)
            merged_tags = _dedupe_tags([*watch.default_tags, *item.subfolder_tags, "gdrive"])

            imp_res = self.kb.import_linkml_package(
                schema_yaml=schema_yaml,
                data_yaml=data_yaml,
                document_id=existing_doc_id,
                document_title=doc_title,
                source_url=item.web_view_link,
                tags=merged_tags,
                source_drive_file_id=item.remote_file_id,
                compile_wiki=watch.compile_wiki,
                trigger=trigger,
                import_mode=import_mode,
            )
            if isinstance(schema_dict.get("enums"), dict):
                imp_res.setdefault("enums_count", len(schema_dict["enums"]))

            resolved_doc_id = str(imp_res.get("document_id") or existing_doc_id or "").strip()
            if resolved_doc_id:
                doc = self.kb.db.get_document(resolved_doc_id)
                if doc is not None:
                    updated_meta = dict(doc.metadata)
                    updated_meta.setdefault("drive_file_id", item.remote_file_id)
                    updated_meta["source_drive_file_id"] = item.remote_file_id
                    updated_meta["drive_watch_id"] = watch.id
                    updated_meta["drive_watch_name"] = watch.name
                    updated_meta["drive_rel_path"] = item.rel_path
                    updated_meta["source_name"] = item.name
                    if item.web_view_link:
                        updated_meta["drive_web_view_link"] = item.web_view_link
                    if item.remote_checksum:
                        updated_meta["drive_checksum"] = item.remote_checksum
                    updated_meta["linkml_artifact_files"] = [a.rel_path for a in ordered_arts]
                    updated_meta["linkml_artifact_remote_ids"] = [
                        a.remote_file_id for a in ordered_arts
                    ]
                    updated_meta["linkml_import_mode"] = import_mode
                    self.kb.db.update_document_metadata(resolved_doc_id, metadata=updated_meta)

            self.mark_linkml_imported_item(
                document_id=resolved_doc_id,
                watch_id=watch.id,
                remote_file_id=item.remote_file_id,
                source_file=item.rel_path,
                artifact_files=list(item.linkml_artifact_files),
                artifact_remote_ids=list(item.linkml_artifact_remote_ids),
                artifacts=list(item.linkml_artifacts),
                completion_source=item.linkml_completion_source or "linkml_subdir",
                import_result=imp_res,
                extra_summary={
                    "auto_import_status": "imported",
                    "auto_import_mode": import_mode,
                    "auto_import_artifact_sig": artifact_sig,
                },
            )
            refreshed = self.kb.db.get_drive_sync_item(item.id) or item
            return refreshed, imp_res
        except Exception as exc:
            if _is_drive_auth_error(exc):
                raise
            self._record_auto_import_failure(
                item,
                error_message=str(exc),
                artifact_sig=artifact_sig,
            )
            raise

    def import_item_linkml(
        self,
        item_id: str,
        *,
        access_token: str | None = None,
    ) -> tuple[DriveSyncItem, dict[str, Any]]:
        """Manually trigger or retry deterministic LinkML import for a Drive sync item."""
        item = self.kb.db.get_drive_sync_item(item_id)
        if item is None:
            raise LookupError(f"Drive sync item '{item_id}' not found.")
        if (
            item.file_role == "linkml_artifact"
            or item.sync_status == DriveItemStatus.LINKML_ARTIFACT.value
        ):
            raise ValueError("检测到 LinkML YAML 产物文件本身，请从对应的源文档条目触发导入。")
        watch = self.kb.db.get_drive_watch(item.watch_id)
        if watch is None:
            raise LookupError(f"Drive watch '{item.watch_id}' not found.")

        artifact_stubs = self._build_artifact_remote_files_for_item(watch, item)
        if not artifact_stubs:
            raise ValueError("该文档尚未关联任何 LinkML YAML 产物文件，无法执行导入。")

        prov = self._provider_for_watch(watch, access_token=access_token)
        try:
            return self._import_linkml_for_item(
                watch=watch,
                item=item,
                artifacts=artifact_stubs,
                prov=prov,
                trigger="manual_linkml_retry",
            )
        finally:
            self._close_provider(prov)

    def _build_artifact_remote_files_for_item(
        self,
        watch: DriveWatchConfig,
        item: DriveSyncItem,
    ) -> list[DriveRemoteFile]:
        art_rows = [
            row
            for row in self.kb.db.list_drive_sync_items(
                watch_id=watch.id,
                include_artifacts=True,
                limit=5000,
            )
            if row.file_role == "linkml_artifact"
        ]
        by_id = {row.remote_file_id: row for row in art_rows if row.remote_file_id}
        by_rel = {normalize_task_path(row.rel_path).lower(): row for row in art_rows}

        stubs: list[DriveRemoteFile] = []
        seen: set[str] = set()

        def _append_stub(
            *,
            remote_file_id: str,
            name: str,
            rel_path: str,
            web_view_link: str = "",
            size_bytes: int = 0,
            modified_at: str = "",
        ) -> None:
            row = by_id.get(remote_file_id) or by_rel.get(normalize_task_path(rel_path).lower())
            eff_id = remote_file_id or (row.remote_file_id if row else "")
            eff_rel = rel_path or (row.rel_path if row else "")
            eff_name = (
                name
                or (row.name if row else "")
                or (Path(eff_rel.replace("\\", "/")).name if eff_rel else "")
            )
            key = eff_id or normalize_task_path(eff_rel).lower()
            if not key or key in seen:
                return
            seen.add(key)
            stubs.append(
                DriveRemoteFile(
                    remote_file_id=eff_id,
                    name=eff_name,
                    rel_path=eff_rel or eff_name,
                    mime_type=row.mime_type if row else "",
                    size_bytes=size_bytes or (row.size_bytes if row else 0),
                    checksum=row.remote_checksum if row else "",
                    modified_at=modified_at or (row.remote_modified_at if row else ""),
                    web_view_link=web_view_link or (row.web_view_link if row else ""),
                )
            )

        for ref in item.linkml_artifacts:
            _append_stub(
                remote_file_id=ref.remote_file_id,
                name=ref.name,
                rel_path=ref.rel_path,
                web_view_link=ref.web_view_link,
                size_bytes=ref.size_bytes,
                modified_at=ref.modified_at,
            )
        if not stubs:
            for idx, rel in enumerate(item.linkml_artifact_files):
                rid = (
                    item.linkml_artifact_remote_ids[idx]
                    if idx < len(item.linkml_artifact_remote_ids)
                    else ""
                )
                _append_stub(
                    remote_file_id=rid,
                    name=Path(rel.replace("\\", "/")).name,
                    rel_path=rel,
                )
        return sorted(stubs, key=lambda a: (a.rel_path.lower(), a.remote_file_id))

    def sync_user_storage(
        self,
        *,
        access_token: str,
        folder_id: str,
        folder_name: str = "",
        folder_url: str = "",
        auto_process: bool | None = None,
        auto_import_linkml: bool = True,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Ensure watch for user's Drive storage folder, scan via Drive API, and sync/index."""
        watch = self.ensure_watch_for_folder(
            folder_id,
            folder_name=folder_name,
            folder_url=folder_url,
        )
        result = self.scan(
            watch_id=watch.id,
            trigger="user_storage_sync",
            auto_process=auto_process,
            auto_import_linkml=auto_import_linkml,
            wait_auto=wait,
            access_token=access_token,
        )
        return {
            "watch_id": watch.id,
            "folder_id": watch.resolved_folder_id or folder_id,
            "folder_name": watch.name,
            **result,
        }

    def download_user_storage_file(
        self,
        *,
        access_token: str,
        file_id: str,
    ) -> tuple[bytes, str, str]:
        with self._rest_provider_for_token(access_token) as prov:
            return prov.download_by_id(file_id)

    def read_drive_item_artifact(
        self,
        item_id: str,
        artifact_ref: str,
        *,
        access_token: str | None = None,
    ) -> tuple[str, str, bytes]:
        """Fetch raw bytes for a LinkML artifact strictly owned by ``item_id``.

        Supports ``drive_api``, ``local_mirror``, and ``gdrive_cli`` providers.
        Raises ``LookupError`` if the item doesn't exist, ``PermissionError`` if
        ``artifact_ref`` is not attached to ``item_id`` or attempts path traversal.
        """
        clean_ref = (artifact_ref or "").strip()
        if not clean_ref or "\x00" in clean_ref:
            raise PermissionError("Invalid artifact reference.")
        raw_slash = clean_ref.replace("\\", "/")
        if raw_slash.startswith("/") or any(seg == ".." for seg in raw_slash.split("/")):
            raise PermissionError("Path traversal in artifact reference is forbidden.")

        item = self.kb.db.get_drive_sync_item(item_id)
        if item is None:
            raise LookupError(f"Drive sync item '{item_id}' not found.")
        watch = self.kb.db.get_drive_watch(item.watch_id)
        if watch is None:
            raise LookupError(f"Drive watch '{item.watch_id}' not found.")

        norm_ref = normalize_task_path(raw_slash).lower()
        matched_ref: LinkMLArtifactRef | None = None
        matched_remote_id = ""
        matched_rel_path = ""

        # 1. Strict match against structured linkml_artifacts on THIS item.
        if item.linkml_artifacts:
            for art in item.linkml_artifacts:
                if art.remote_file_id and art.remote_file_id == clean_ref:
                    matched_ref = art
                    break
                if normalize_task_path(art.rel_path).lower() == norm_ref:
                    matched_ref = art
                    break
            if matched_ref is None:
                name_hits = [
                    a for a in item.linkml_artifacts if _nfc_lower(a.name) == _nfc_lower(clean_ref)
                ]
                if len(name_hits) == 1:
                    matched_ref = name_hits[0]

        # 2. Fallback match against parallel arrays on THIS item.
        if matched_ref is None:
            for idx, rid in enumerate(item.linkml_artifact_remote_ids):
                if rid and rid == clean_ref:
                    matched_remote_id = rid
                    if idx < len(item.linkml_artifact_files):
                        matched_rel_path = item.linkml_artifact_files[idx]
                    break
        if matched_ref is None and not matched_remote_id:
            for idx, rel in enumerate(item.linkml_artifact_files):
                if normalize_task_path(rel).lower() == norm_ref:
                    matched_rel_path = rel
                    if idx < len(item.linkml_artifact_remote_ids):
                        matched_remote_id = item.linkml_artifact_remote_ids[idx]
                    break
            if not matched_rel_path:
                base_hits = [
                    (idx, rel)
                    for idx, rel in enumerate(item.linkml_artifact_files)
                    if _nfc_lower(Path(rel.replace("\\", "/")).name) == _nfc_lower(clean_ref)
                ]
                if len(base_hits) == 1:
                    idx, matched_rel_path = base_hits[0]
                    if idx < len(item.linkml_artifact_remote_ids):
                        matched_remote_id = item.linkml_artifact_remote_ids[idx]

        if matched_ref is not None:
            matched_remote_id = matched_ref.remote_file_id
            matched_rel_path = matched_ref.rel_path

        if not matched_remote_id and not matched_rel_path:
            raise PermissionError(
                f"Artifact '{clean_ref}' is not attached to Drive sync item '{item_id}'."
            )

        # Defense-in-depth: also check resolved relative path for traversal.
        if matched_rel_path:
            rel_norm = matched_rel_path.replace("\\", "/")
            if rel_norm.startswith("/") or any(seg == ".." for seg in rel_norm.split("/")):
                raise PermissionError("Invalid artifact relative path.")

        # Enrich stub from DB artifact row if available (strictly scoped to same watch).
        art_db_row: DriveSyncItem | None = None
        if matched_remote_id:
            art_db_row = self.kb.db.get_drive_sync_item_by_remote(watch.id, matched_remote_id)
        if art_db_row is None and matched_rel_path:
            for cand in self.kb.db.list_drive_sync_items(
                watch_id=watch.id, include_artifacts=True, limit=5000
            ):
                if (
                    cand.file_role == "linkml_artifact"
                    and normalize_task_path(cand.rel_path).lower()
                    == normalize_task_path(matched_rel_path).lower()
                ):
                    art_db_row = cand
                    break

        effective_remote_id = matched_remote_id or (
            art_db_row.remote_file_id if art_db_row is not None else ""
        )
        effective_rel_path = matched_rel_path or (
            art_db_row.rel_path if art_db_row is not None else ""
        )
        effective_name = (
            (matched_ref.name if matched_ref is not None else "")
            or (art_db_row.name if art_db_row is not None else "")
            or (Path(effective_rel_path.replace("\\", "/")).name if effective_rel_path else "")
            or clean_ref
        )
        web_view_link = (
            (matched_ref.web_view_link if matched_ref is not None else "")
            or (art_db_row.web_view_link if art_db_row is not None else "")
        )
        mime_hint = art_db_row.mime_type if art_db_row is not None else ""

        stub = DriveRemoteFile(
            remote_file_id=effective_remote_id,
            name=effective_name,
            rel_path=effective_rel_path or effective_name,
            mime_type=mime_hint,
            size_bytes=(
                (matched_ref.size_bytes if matched_ref is not None else 0)
                or (art_db_row.size_bytes if art_db_row is not None else 0)
            ),
            modified_at=(
                (matched_ref.modified_at if matched_ref is not None else "")
                or (art_db_row.remote_modified_at if art_db_row is not None else "")
            ),
            web_view_link=web_view_link,
        )

        prov = self._provider_for_watch(watch, access_token=access_token)
        try:
            data, eff_name = prov.download_file(stub, folder_ref=watch.folder_ref)
        finally:
            self._close_provider(prov)

        out_name = eff_name or effective_name
        content_type = _guess_artifact_content_type(out_name, fallback=mime_hint)
        return out_name, content_type, data

    def rename_user_storage_file(
        self,
        *,
        access_token: str,
        file_id: str,
        new_name: str,
    ) -> dict[str, Any]:
        with self._rest_provider_for_token(access_token) as prov:
            return prov.rename_file(file_id, new_name)

    def trash_user_storage_file(
        self,
        *,
        access_token: str,
        file_id: str,
        permanent: bool = False,
    ) -> dict[str, Any]:
        with self._rest_provider_for_token(access_token) as prov:
            return prov.trash_file(file_id, permanent=permanent)

    # ------------------------------------------------------------------
    # Google Drive API LinkML Pull, Inventory & Standalone Sync
    # ------------------------------------------------------------------

    @staticmethod
    def _group_standalone_linkml_artifacts(
        *,
        artifact_entries: list[tuple[DriveRemoteFile, str]],
        paired_artifact_ids: set[str],
        ambiguous_stem_keys: set[tuple[str, str]] | None = None,
    ) -> list[list[DriveRemoteFile]]:
        """Group unpaired LinkML artifacts deterministically by ``(owner_dir, stem)``."""
        ambiguous = ambiguous_stem_keys or set()
        grouped: dict[tuple[str, str], list[DriveRemoteFile]] = {}
        for art_rf, _art_kind in artifact_entries:
            if art_rf.remote_file_id in paired_artifact_ids:
                continue
            owner_dir, _ = _artifact_owner_dir(art_rf.rel_path)
            norm_owner = owner_dir if owner_dir is not None else ""
            art_stem = (
                extract_linkml_artifact_stem(art_rf.name)
                or _nfc_lower(Path(art_rf.name).stem)
                or art_rf.remote_file_id
            )
            if (norm_owner, art_stem) in ambiguous:
                continue
            grouped.setdefault((norm_owner, art_stem), []).append(art_rf)

        out: list[list[DriveRemoteFile]] = []
        for _key in sorted(grouped.keys()):
            rfs = sorted(
                {a.remote_file_id or a.rel_path: a for a in grouped[_key]}.values(),
                key=lambda a: (a.rel_path.lower(), a.remote_file_id),
            )
            if rfs:
                out.append(rfs)
        return out

    @staticmethod
    def _pick_primary_linkml_artifact(
        artifacts: list[DriveRemoteFile],
        artifact_kind_by_id: dict[str, str],
    ) -> DriveRemoteFile:
        """Select deterministic primary artifact (prefer schema, then bundle, then first)."""
        ordered = sorted(artifacts, key=lambda a: (a.rel_path.lower(), a.remote_file_id))
        for preferred_kind in ("linkml_schema", "linkml_bundle"):
            for rf in ordered:
                if artifact_kind_by_id.get(rf.remote_file_id) == preferred_kind:
                    return rf
        return ordered[0]

    def _upsert_artifact_sync_item(
        self,
        *,
        watch: DriveWatchConfig,
        rf: DriveRemoteFile,
        artifact_kind: str,
        existing: DriveSyncItem | None = None,
    ) -> DriveSyncItem:
        now = utc_now()
        fmt_label = _detect_format_label(rf.name, rf.export_extension, rf.mime_type)
        prev = existing or self.kb.db.get_drive_sync_item_by_remote(watch.id, rf.remote_file_id)
        if prev is None:
            item = DriveSyncItem(
                id=str(uuid.uuid4()),
                watch_id=watch.id,
                watch_name=watch.name,
                remote_file_id=rf.remote_file_id,
                name=rf.name,
                rel_path=rf.rel_path,
                mime_type=rf.mime_type,
                detected_format=fmt_label,
                size_bytes=rf.size_bytes,
                remote_checksum=rf.checksum,
                remote_modified_at=rf.modified_at,
                remote_version=rf.version,
                web_view_link=rf.web_view_link,
                is_google_workspace_doc=rf.is_google_workspace_doc,
                export_mime_type=rf.export_mime_type,
                export_extension=rf.export_extension,
                subfolder_tags=list(rf.subfolder_tags),
                sync_status=DriveItemStatus.LINKML_ARTIFACT.value,
                file_role="linkml_artifact",
                linkml_artifact_detected=False,
                linkml_artifact_files=[],
                linkml_artifact_remote_ids=[],
                linkml_completion_source=None,
                linkml_artifact_kind=artifact_kind,  # type: ignore[arg-type]
                current_stage="",
                last_processed_checksum="",
                last_processed_modified_at="",
                last_error="",
                discovered_at=now,
                updated_at=now,
            )
            return self.kb.db.upsert_drive_sync_item(item)
        updated = prev.model_copy(
            update={
                "name": rf.name,
                "rel_path": rf.rel_path,
                "mime_type": rf.mime_type,
                "detected_format": fmt_label,
                "size_bytes": rf.size_bytes,
                "remote_checksum": rf.checksum,
                "remote_modified_at": rf.modified_at,
                "remote_version": rf.version,
                "web_view_link": rf.web_view_link,
                "is_google_workspace_doc": rf.is_google_workspace_doc,
                "export_mime_type": rf.export_mime_type,
                "export_extension": rf.export_extension,
                "subfolder_tags": list(rf.subfolder_tags),
                "sync_status": DriveItemStatus.LINKML_ARTIFACT.value,
                "file_role": "linkml_artifact",
                "linkml_artifact_kind": artifact_kind,  # type: ignore[arg-type]
                "current_stage": "",
                "updated_at": now,
            }
        )
        return self.kb.db.upsert_drive_sync_item(updated)

    def _import_standalone_linkml_group(
        self,
        *,
        watch: DriveWatchConfig | None,
        folder_id: str,
        folder_name: str,
        artifacts: list[DriveRemoteFile],
        artifact_kind_by_id: dict[str, str],
        prov: DriveFolderProvider,
        trigger: str = "drive_linkml_sync",
        prefetched_bytes: dict[str, bytes] | None = None,
    ) -> tuple[str, str, dict[str, Any]]:
        """Download and deterministically import a standalone LinkML YAML group (zero LLM)."""
        ordered_arts = sorted(
            {a.remote_file_id or a.rel_path: a for a in artifacts}.values(),
            key=lambda a: (a.rel_path.lower(), a.remote_file_id),
        )
        primary_rf = self._pick_primary_linkml_artifact(ordered_arts, artifact_kind_by_id)
        artifact_sig = _compute_artifact_signature(ordered_arts)
        cache = prefetched_bytes or {}
        now = utc_now()

        art_items: dict[str, DriveSyncItem] = {}
        if watch is not None:
            for rf in ordered_arts:
                art_items[rf.remote_file_id] = self._upsert_artifact_sync_item(
                    watch=watch,
                    rf=rf,
                    artifact_kind=artifact_kind_by_id.get(rf.remote_file_id, "linkml_schema"),
                )

        primary_item = art_items.get(primary_rf.remote_file_id)

        try:
            downloaded: list[tuple[DriveRemoteFile, bytes]] = []
            for art_rf in ordered_arts:
                cached = cache.get(art_rf.remote_file_id)
                if cached is not None:
                    raw_bytes = cached
                else:
                    folder_ref = watch.folder_ref if watch is not None else folder_id
                    raw_bytes, _eff_name = prov.download_file(art_rf, folder_ref=folder_ref)
                downloaded.append((art_rf, raw_bytes))

            schema_yaml, data_yaml, schema_dict, data_dict, import_mode = (
                _assemble_linkml_payload(downloaded)
            )

            existing_doc_id = (
                primary_item.document_id
                if (
                    primary_item is not None
                    and primary_item.document_id
                    and self.kb.db.get_document(primary_item.document_id) is not None
                )
                else None
            )
            yaml_has_title = bool(
                str(
                    data_dict.get("document_title")
                    or data_dict.get("title")
                    or schema_dict.get("title")
                    or ""
                ).strip()
            )
            fallback_stem = (
                extract_linkml_artifact_stem(primary_rf.name)
                or Path(primary_rf.name).stem
                or primary_rf.name
            )
            doc_title = "" if yaml_has_title else fallback_stem
            merged_tags = _dedupe_tags(
                [
                    *(watch.default_tags if watch is not None else []),
                    *primary_rf.subfolder_tags,
                    "gdrive",
                    "linkml",
                ]
            )

            imp_res = self.kb.import_linkml_package(
                schema_yaml=schema_yaml,
                data_yaml=data_yaml,
                document_id=existing_doc_id,
                document_title=doc_title,
                source_url=primary_rf.web_view_link,
                tags=merged_tags,
                source_drive_file_id=primary_rf.remote_file_id,
                compile_wiki=watch.compile_wiki if watch is not None else False,
                trigger=trigger,
                import_mode=import_mode,
            )
            if isinstance(schema_dict.get("enums"), dict):
                imp_res.setdefault("enums_count", len(schema_dict["enums"]))

            resolved_doc_id = str(imp_res.get("document_id") or existing_doc_id or "").strip()
            art_files, art_ids, art_refs = _sort_and_extract_artifacts(
                ordered_arts,
                artifact_kind_by_id,
            )

            if resolved_doc_id:
                doc = self.kb.db.get_document(resolved_doc_id)
                if doc is not None:
                    updated_meta = dict(doc.metadata)
                    updated_meta.setdefault("drive_file_id", primary_rf.remote_file_id)
                    updated_meta["source_drive_file_id"] = primary_rf.remote_file_id
                    updated_meta["drive_folder_id"] = folder_id
                    updated_meta["drive_folder_name"] = folder_name
                    if watch is not None:
                        updated_meta["drive_watch_id"] = watch.id
                        updated_meta["drive_watch_name"] = watch.name
                    updated_meta["drive_rel_path"] = primary_rf.rel_path
                    updated_meta["source_name"] = primary_rf.name
                    if primary_rf.web_view_link:
                        updated_meta["drive_web_view_link"] = primary_rf.web_view_link
                    if primary_rf.checksum:
                        updated_meta["drive_checksum"] = primary_rf.checksum
                    updated_meta["linkml_artifact_files"] = art_files
                    updated_meta["linkml_artifact_remote_ids"] = art_ids
                    updated_meta["linkml_import_mode"] = import_mode
                    updated_meta["linkml_standalone"] = True
                    self.kb.db.update_document_metadata(resolved_doc_id, metadata=updated_meta)

            if watch is not None:
                imp_summary: dict[str, Any] = {
                    "entities": imp_res.get("entities_upserted", 0),
                    "object_types": imp_res.get("object_types_upserted", 0),
                    "link_types": imp_res.get("link_types_upserted", 0),
                    "enums": imp_res.get("enums_count", 0),
                    "links": imp_res.get("links_upserted", 0),
                    "rules": imp_res.get("rules_upserted", 0),
                    "constraints": imp_res.get("constraints_upserted", 0),
                    "domains": imp_res.get("domains", []),
                    "ontology_revision": imp_res.get("ontology_revision", 0),
                    "ontology_status": "imported_linkml",
                    "auto_import_status": "imported",
                    "auto_import_mode": import_mode,
                    "auto_import_artifact_sig": artifact_sig,
                    "standalone_linkml": True,
                }
                for rf in ordered_arts:
                    art_item = art_items[rf.remote_file_id]
                    merged_summary = {**art_item.extracted_summary, **imp_summary}
                    merged_summary.pop("auto_import_error", None)
                    self.kb.db.upsert_drive_sync_item(
                        art_item.model_copy(
                            update={
                                "sync_status": DriveItemStatus.LINKML_ARTIFACT.value,
                                "file_role": "linkml_artifact",
                                "document_id": resolved_doc_id or art_item.document_id,
                                "linkml_artifact_detected": True,
                                "linkml_artifact_files": art_files,
                                "linkml_artifact_remote_ids": art_ids,
                                "linkml_artifacts": art_refs,
                                "last_processed_checksum": rf.checksum,
                                "last_processed_modified_at": rf.modified_at,
                                "last_processed_at": now,
                                "extracted_summary": merged_summary,
                                "current_stage": "",
                                "last_error": "",
                                "updated_at": now,
                            }
                        )
                    )

            return resolved_doc_id, import_mode, imp_res
        except Exception as exc:
            if _is_drive_auth_error(exc):
                raise
            if watch is not None:
                err_msg = str(exc)
                for rf in ordered_arts:
                    art_item = art_items.get(rf.remote_file_id)
                    if art_item is None:
                        continue
                    fail_summary = {
                        **art_item.extracted_summary,
                        "auto_import_status": "failed",
                        "auto_import_error": err_msg,
                        "auto_import_artifact_sig": artifact_sig,
                        "standalone_linkml": True,
                    }
                    self.kb.db.upsert_drive_sync_item(
                        art_item.model_copy(
                            update={
                                "sync_status": DriveItemStatus.LINKML_ARTIFACT.value,
                                "file_role": "linkml_artifact",
                                "current_stage": "",
                                "last_error": err_msg,
                                "extracted_summary": fail_summary,
                                "updated_at": utc_now(),
                            }
                        )
                    )
            raise

    def _resolve_linkml_target(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
    ) -> tuple[DriveFolderProvider, str, str, str, DriveWatchConfig | None]:
        """Resolve configured sync target strictly from folder_id > watch_id > single watch."""
        clean_folder_id = (folder_id or "").strip()
        clean_watch_id = (watch_id or "").strip()
        clean_folder_name = (folder_name or "").strip()

        if clean_folder_id:
            from doc_tor.storage.drive_providers import _safe_local_path_exists

            parsed = parse_drive_folder_ref(clean_folder_id)
            if parsed["kind"] == "local_path" or _safe_local_path_exists(clean_folder_id):
                local_path = (
                    parsed["value"] if parsed["kind"] == "local_path" else clean_folder_id
                )
                self._ensure_local_mirror_allowed("local_mirror", local_path)
                matched_watch: DriveWatchConfig | None = None
                for w in self.kb.db.list_drive_watches():
                    if w.resolved_folder_id == local_path or w.folder_ref.strip() in {
                        clean_folder_id,
                        local_path,
                    }:
                        matched_watch = w
                        break
                resolved_name = (
                    clean_folder_name
                    or (matched_watch.name if matched_watch is not None else "")
                    or Path(local_path.rstrip("/\\")).name
                    or local_path
                )
                prov = self._provider_for("local_mirror", local_path, access_token=access_token)
                return prov, local_path, local_path, resolved_name, matched_watch

            resolved_id = parsed["value"] if parsed["kind"] == "drive_id" else clean_folder_id
            watch = self.ensure_watch_for_folder(
                resolved_id,
                folder_name=clean_folder_name,
                folder_url=parsed.get("folder_url", ""),
            )
            prov = self._provider_for_watch(watch, access_token=access_token)
            return prov, watch.folder_ref, resolved_id, watch.name, watch

        if clean_watch_id:
            watch = self.kb.db.get_drive_watch(clean_watch_id)
            if watch is None:
                raise ValueError(f"Drive watch '{clean_watch_id}' not found.")
            prov = self._provider_for_watch(watch, access_token=access_token)
            return (
                prov,
                watch.folder_ref,
                watch.resolved_folder_id or watch.folder_ref,
                watch.name,
                watch,
            )

        enabled = self.kb.db.list_drive_watches(enabled_only=True)
        if len(enabled) == 1:
            watch = enabled[0]
            prov = self._provider_for_watch(watch, access_token=access_token)
            return (
                prov,
                watch.folder_ref,
                watch.resolved_folder_id or watch.folder_ref,
                watch.name,
                watch,
            )
        if len(enabled) > 1:
            raise ValueError(
                "Multiple Drive sync folders are configured; specify folder_id or watch_id "
                "(检测到多个已配置的同步目录，请指定 folder_id 或 watch_id)."
            )
        raise ValueError(
            "Google Drive sync folder is not configured. Please configure a sync folder "
            "or provide folder_id / watch_id "
            "(尚未配置 Google Drive 同步目录，请先配置同步目录后再同步 LinkML)."
        )

    def _discover_drive_linkml_inventory(
        self,
        *,
        prov: DriveFolderProvider,
        folder_ref: str,
        watch: DriveWatchConfig | None,
        include_subfolders: bool = True,
    ) -> dict[str, Any]:
        """List and classify all paired and standalone LinkML YAML files in ``folder_ref``."""
        resolved_id, folder_url, remote_files = prov.list_files(
            folder_ref,
            include_subfolders=include_subfolders,
        )
        _, task_entries = _read_task_list(prov, folder_ref)

        existing_items: dict[str, DriveSyncItem] = {}
        if watch is not None:
            existing_items = {
                it.remote_file_id: it
                for it in self.kb.db.list_drive_sync_items(
                    watch_id=watch.id,
                    include_artifacts=True,
                    limit=10000,
                )
            }

        artifact_entries: list[tuple[DriveRemoteFile, str]] = []
        source_candidates: list[DriveRemoteFile] = []
        prefetched_bytes: dict[str, bytes] = {}

        for rf in remote_files:
            if is_handoff_control_file(rf.rel_path) or is_handoff_control_file(rf.name):
                continue
            prev = existing_items.get(rf.remote_file_id)
            dir_segs, _ = _split_rel_path(rf.rel_path)
            parent_dir_name = dir_segs[-1] if dir_segs else ""
            in_linkml_dir = any(is_linkml_output_dir(seg) for seg in dir_segs)

            artifact_kind: str | None = None
            if _is_yaml_filename(rf.name):
                if in_linkml_dir or is_agent_handoff_artifact(rf.name):
                    classified = classify_yaml_artifact(
                        rf.name,
                        raw_bytes=None,
                        parent_dir_name=parent_dir_name or None,
                        rel_path=rf.rel_path,
                    )
                    if is_linkml_artifact_kind(classified):
                        artifact_kind = classified
                    else:
                        artifact_kind = (
                            "linkml_data" if ".data." in rf.name.lower() else "linkml_schema"
                        )
                else:
                    unchanged_yaml = (
                        prev is not None
                        and (
                            (rf.checksum and prev.remote_checksum == rf.checksum)
                            or (
                                not rf.checksum
                                and rf.modified_at
                                and prev.remote_modified_at == rf.modified_at
                            )
                        )
                    )
                    sniff_cache_key = (
                        rf.remote_file_id,
                        rf.checksum or "",
                        rf.modified_at or "",
                    )
                    if unchanged_yaml and prev is not None:
                        if prev.file_role == "linkml_artifact":
                            artifact_kind = prev.linkml_artifact_kind or "linkml_schema"
                    elif (
                        (rf.checksum or rf.modified_at)
                        and sniff_cache_key in self._yaml_sniff_cache
                    ):
                        cached_kind = self._yaml_sniff_cache[sniff_cache_key]
                        if is_linkml_artifact_kind(cached_kind):
                            artifact_kind = cached_kind
                    else:
                        sniff_bytes: bytes | None = None
                        try:
                            raw_b, _ = prov.download_file(rf, folder_ref=folder_ref)
                            sniff_bytes = raw_b
                            prefetched_bytes[rf.remote_file_id] = raw_b
                        except Exception as exc:
                            if _is_drive_auth_error(exc):
                                raise
                            logger.debug(
                                "Skipped content sniff for YAML '%s': %s", rf.rel_path, exc
                            )
                        classified = classify_yaml_artifact(
                            rf.name,
                            raw_bytes=sniff_bytes,
                            parent_dir_name=parent_dir_name or None,
                            rel_path=rf.rel_path,
                        )
                        if sniff_bytes is not None and (rf.checksum or rf.modified_at):
                            if len(self._yaml_sniff_cache) >= 4096:
                                self._yaml_sniff_cache.clear()
                            self._yaml_sniff_cache[sniff_cache_key] = classified
                        if is_linkml_artifact_kind(classified):
                            artifact_kind = classified

            if artifact_kind is not None:
                artifact_entries.append((rf, artifact_kind))
            else:
                source_candidates.append(rf)

        subdir_art_map: dict[tuple[str, str], list[DriveRemoteFile]] = {}
        flat_art_map: dict[tuple[str, str], list[DriveRemoteFile]] = {}
        artifact_kind_by_id: dict[str, str] = {}
        artifact_by_rel: dict[str, DriveRemoteFile] = {}
        artifact_by_name: dict[str, list[DriveRemoteFile]] = {}
        for art_rf, art_kind in artifact_entries:
            artifact_kind_by_id[art_rf.remote_file_id] = art_kind
            artifact_by_rel[normalize_task_path(art_rf.rel_path).lower()] = art_rf
            artifact_by_name.setdefault(_nfc_lower(art_rf.name), []).append(art_rf)
            owner_dir, in_subdir = _artifact_owner_dir(art_rf.rel_path)
            if owner_dir is None:
                continue
            art_stem = extract_linkml_artifact_stem(art_rf.name)
            if not art_stem:
                continue
            if in_subdir:
                subdir_art_map.setdefault((owner_dir, art_stem), []).append(art_rf)
            elif is_agent_handoff_artifact(art_rf.name):
                flat_art_map.setdefault((owner_dir, art_stem), []).append(art_rf)

        stem_sources_in_dir: dict[tuple[str, str], list[DriveRemoteFile]] = {}
        for src_rf in source_candidates:
            prev_src = existing_items.get(src_rf.remote_file_id)
            if prev_src is not None and prev_src.sync_status == DriveItemStatus.IGNORED.value:
                continue
            src_dir = _source_dir_key(src_rf.rel_path)
            src_stem = extract_source_stem_for_linkml(src_rf.name)
            if src_stem:
                stem_sources_in_dir.setdefault((src_dir, src_stem), []).append(src_rf)

        paired_groups: list[tuple[DriveRemoteFile, list[DriveRemoteFile], str]] = []
        paired_source_by_art_id: dict[str, DriveRemoteFile] = {}
        paired_group_sig_by_art_id: dict[str, str] = {}
        ambiguous_stem_keys: set[tuple[str, str]] = set()

        for src_rf in source_candidates:
            prev = existing_items.get(src_rf.remote_file_id)
            matched_arts, completion_source, ambiguity_msg = _match_artifacts_for_source(
                src_rf,
                prev,
                subdir_art_map=subdir_art_map,
                flat_art_map=flat_art_map,
                stem_sources_in_dir=stem_sources_in_dir,
            )
            if ambiguity_msg:
                amb_dir = _source_dir_key(src_rf.rel_path)
                amb_stem = extract_source_stem_for_linkml(src_rf.name)
                if amb_stem:
                    ambiguous_stem_keys.add((amb_dir, amb_stem))
                    ambiguous_stem_keys.add(("", amb_stem))
            task_entry = match_task_entry(
                src_rf.rel_path,
                src_rf.name,
                src_rf.remote_file_id,
                task_entries,
                document_id=(prev.document_id or "") if prev is not None else "",
            )
            entry_art_hits = _resolve_output_files_for_entry(
                task_entry,
                artifact_by_rel=artifact_by_rel,
                artifact_by_name=artifact_by_name,
            )
            if entry_art_hits:
                matched_arts = [*matched_arts, *entry_art_hits]
                if completion_source is None:
                    any_subdir = any(
                        any(is_linkml_output_dir(seg) for seg in _split_rel_path(a.rel_path)[0])
                        for a in entry_art_hits
                    )
                    completion_source = "linkml_subdir" if any_subdir else "manifest_flat"

            deduped = sorted(
                {a.remote_file_id: a for a in matched_arts}.values(),
                key=lambda a: (a.rel_path.lower(), a.remote_file_id),
            )
            if deduped:
                sig = _compute_artifact_signature(deduped)
                paired_groups.append((src_rf, deduped, completion_source or "linkml_subdir"))
                for art in deduped:
                    paired_source_by_art_id.setdefault(art.remote_file_id, src_rf)
                    paired_group_sig_by_art_id.setdefault(art.remote_file_id, sig)

        standalone_groups = self._group_standalone_linkml_artifacts(
            artifact_entries=artifact_entries,
            paired_artifact_ids=set(paired_source_by_art_id.keys()),
            ambiguous_stem_keys=ambiguous_stem_keys,
        )
        standalone_group_by_art_id: dict[str, list[DriveRemoteFile]] = {}
        standalone_sig_by_art_id: dict[str, str] = {}
        for grp in standalone_groups:
            sig = _compute_artifact_signature(grp)
            for art in grp:
                standalone_group_by_art_id[art.remote_file_id] = grp
                standalone_sig_by_art_id[art.remote_file_id] = sig

        return {
            "resolved_id": resolved_id,
            "folder_url": folder_url,
            "existing_items": existing_items,
            "artifact_entries": sorted(
                artifact_entries,
                key=lambda pair: (pair[0].rel_path.lower(), pair[0].remote_file_id),
            ),
            "artifact_kind_by_id": artifact_kind_by_id,
            "paired_groups": paired_groups,
            "paired_source_by_art_id": paired_source_by_art_id,
            "paired_group_sig_by_art_id": paired_group_sig_by_art_id,
            "standalone_groups": standalone_groups,
            "standalone_group_by_art_id": standalone_group_by_art_id,
            "standalone_sig_by_art_id": standalone_sig_by_art_id,
            "prefetched_bytes": prefetched_bytes,
        }

    def _index_imported_linkml_docs(self) -> dict[str, str]:
        """Map Drive file IDs (source or artifact) to live imported document IDs."""
        by_drive_id: dict[str, str] = {}
        for doc in self.kb.db.list_documents():
            meta = doc.metadata or {}
            if self.kb.db.get_document_linkml_package(doc.id) is None:
                continue
            for key in ("source_drive_file_id", "drive_file_id"):
                val = str(meta.get(key) or "").strip()
                if val:
                    by_drive_id.setdefault(val, doc.id)
            raw_ids = meta.get("linkml_artifact_remote_ids")
            if isinstance(raw_ids, list):
                for rid in raw_ids:
                    cleaned = str(rid or "").strip()
                    if cleaned:
                        by_drive_id.setdefault(cleaned, doc.id)
        return by_drive_id

    def list_drive_linkml_files(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
        include_subfolders: bool = True,
    ) -> dict[str, Any]:
        """List paired and standalone LinkML ``.yaml``/``.yml`` files in the configured folder."""
        prov, folder_ref, resolved_folder_id, resolved_folder_name, watch = (
            self._resolve_linkml_target(
                access_token=access_token,
                folder_id=folder_id,
                folder_name=folder_name,
                watch_id=watch_id,
            )
        )
        try:
            inv = self._discover_drive_linkml_inventory(
                prov=prov,
                folder_ref=folder_ref,
                watch=watch,
                include_subfolders=include_subfolders,
            )
        finally:
            self._close_provider(prov)

        existing_items: dict[str, DriveSyncItem] = inv["existing_items"]
        artifact_entries: list[tuple[DriveRemoteFile, str]] = inv["artifact_entries"]
        artifact_kind_by_id: dict[str, str] = inv["artifact_kind_by_id"]
        paired_source_by_art_id: dict[str, DriveRemoteFile] = inv["paired_source_by_art_id"]
        paired_group_sig_by_art_id: dict[str, str] = inv["paired_group_sig_by_art_id"]
        standalone_group_by_art_id: dict[str, list[DriveRemoteFile]] = inv[
            "standalone_group_by_art_id"
        ]
        standalone_sig_by_art_id: dict[str, str] = inv["standalone_sig_by_art_id"]
        doc_by_drive_id = self._index_imported_linkml_docs()

        files_out: list[dict[str, Any]] = []
        imported_count = 0
        pending_count = 0

        for art_rf, art_kind in artifact_entries:
            paired_src = paired_source_by_art_id.get(art_rf.remote_file_id)
            mode = "paired" if paired_src is not None else "standalone"
            resolved_doc_id: str | None = None
            import_status = "pending"

            if paired_src is not None:
                src_item = existing_items.get(paired_src.remote_file_id)
                cand_doc_id = (
                    (src_item.document_id if src_item is not None else None)
                    or doc_by_drive_id.get(paired_src.remote_file_id)
                    or doc_by_drive_id.get(art_rf.remote_file_id)
                )
                doc_exists = bool(
                    cand_doc_id and self.kb.db.get_document(cand_doc_id) is not None
                )
                pkg_exists = bool(
                    doc_exists
                    and cand_doc_id
                    and self.kb.db.get_document_linkml_package(cand_doc_id) is not None
                )
                if pkg_exists:
                    resolved_doc_id = cand_doc_id
                    current_sig = paired_group_sig_by_art_id.get(art_rf.remote_file_id, "")
                    prev_sig = (
                        str(src_item.extracted_summary.get("auto_import_artifact_sig") or "")
                        if src_item is not None
                        else ""
                    )
                    if prev_sig and current_sig and prev_sig != current_sig:
                        import_status = "updated"
                    else:
                        import_status = "imported"
                elif doc_exists:
                    resolved_doc_id = cand_doc_id
                    import_status = "pending"
            else:
                grp = standalone_group_by_art_id.get(art_rf.remote_file_id) or [art_rf]
                primary_rf = self._pick_primary_linkml_artifact(grp, artifact_kind_by_id)
                art_item = existing_items.get(art_rf.remote_file_id) or existing_items.get(
                    primary_rf.remote_file_id
                )
                cand_doc_id = (
                    (art_item.document_id if art_item is not None else None)
                    or doc_by_drive_id.get(art_rf.remote_file_id)
                    or doc_by_drive_id.get(primary_rf.remote_file_id)
                )
                doc_exists = bool(
                    cand_doc_id and self.kb.db.get_document(cand_doc_id) is not None
                )
                pkg_exists = bool(
                    doc_exists
                    and cand_doc_id
                    and self.kb.db.get_document_linkml_package(cand_doc_id) is not None
                )
                if pkg_exists:
                    resolved_doc_id = cand_doc_id
                    current_sig = standalone_sig_by_art_id.get(art_rf.remote_file_id, "")
                    prev_sig = (
                        str(art_item.extracted_summary.get("auto_import_artifact_sig") or "")
                        if art_item is not None
                        else ""
                    )
                    checksum_changed = bool(
                        art_item is not None
                        and art_rf.checksum
                        and art_item.last_processed_checksum
                        and art_rf.checksum != art_item.last_processed_checksum
                    )
                    if (prev_sig and current_sig and prev_sig != current_sig) or (
                        not prev_sig and checksum_changed
                    ):
                        import_status = "updated"
                    else:
                        import_status = "imported"

            if import_status == "imported":
                imported_count += 1
            else:
                pending_count += 1

            files_out.append(
                {
                    "file_id": art_rf.remote_file_id,
                    "name": art_rf.name,
                    "rel_path": art_rf.rel_path,
                    "kind": art_kind,
                    "mode": mode,
                    "paired_source_name": paired_src.name if paired_src is not None else None,
                    "paired_source_file_id": (
                        paired_src.remote_file_id if paired_src is not None else None
                    ),
                    "import_status": import_status,
                    "document_id": resolved_doc_id,
                    "modified_at": art_rf.modified_at,
                    "size_bytes": art_rf.size_bytes,
                    "web_view_link": art_rf.web_view_link,
                }
            )

        return {
            "folder_id": inv["resolved_id"] or resolved_folder_id,
            "folder_name": resolved_folder_name,
            "watch_id": watch.id if watch is not None else "",
            "total_count": len(files_out),
            "imported_count": imported_count,
            "pending_count": pending_count,
            "files": files_out,
        }

    def sync_linkml_from_drive(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
        file_ids: list[str] | None = None,
        include_subfolders: bool = True,
        force_reimport: bool = False,
    ) -> dict[str, Any]:
        """Pull and deterministically import paired & standalone LinkML YAMLs from Drive API."""
        prov, folder_ref, resolved_folder_id, resolved_folder_name, watch = (
            self._resolve_linkml_target(
                access_token=access_token,
                folder_id=folder_id,
                folder_name=folder_name,
                watch_id=watch_id,
            )
        )
        requested_ids = {
            str(fid).strip() for fid in (file_ids or []) if str(fid).strip()
        }

        imported_count = 0
        unchanged_count = 0
        failed_count = 0
        results: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        try:
            inv = self._discover_drive_linkml_inventory(
                prov=prov,
                folder_ref=folder_ref,
                watch=watch,
                include_subfolders=include_subfolders,
            )
            effective_folder_id = inv["resolved_id"] or resolved_folder_id
            existing_items: dict[str, DriveSyncItem] = inv["existing_items"]
            artifact_entries: list[tuple[DriveRemoteFile, str]] = inv["artifact_entries"]
            artifact_kind_by_id: dict[str, str] = inv["artifact_kind_by_id"]
            paired_groups: list[tuple[DriveRemoteFile, list[DriveRemoteFile], str]] = inv[
                "paired_groups"
            ]
            standalone_groups: list[list[DriveRemoteFile]] = inv["standalone_groups"]
            prefetched_bytes: dict[str, bytes] = inv["prefetched_bytes"]
            doc_by_drive_id = self._index_imported_linkml_docs()

            # Persist artifact rows when a watch is present so future scans/syncs stay consistent.
            if watch is not None:
                for art_rf, art_kind in artifact_entries:
                    existing_items[art_rf.remote_file_id] = self._upsert_artifact_sync_item(
                        watch=watch,
                        rf=art_rf,
                        artifact_kind=art_kind,
                        existing=existing_items.get(art_rf.remote_file_id),
                    )

            selected_paired: list[tuple[DriveRemoteFile, list[DriveRemoteFile], str]] = []
            selected_standalone: list[list[DriveRemoteFile]] = []
            matched_requested_ids: set[str] = set()

            for src_rf, group_arts, completion_source in paired_groups:
                group_ids = {a.remote_file_id for a in group_arts} | {src_rf.remote_file_id}
                if requested_ids and not (group_ids & requested_ids):
                    continue
                matched_requested_ids.update(group_ids & requested_ids)
                selected_paired.append((src_rf, group_arts, completion_source))

            for group_arts in standalone_groups:
                group_ids = {a.remote_file_id for a in group_arts}
                if requested_ids and not (group_ids & requested_ids):
                    continue
                if not requested_ids:
                    kinds = {artifact_kind_by_id.get(a.remote_file_id, "") for a in group_arts}
                    if not (kinds & {"linkml_schema", "linkml_bundle"}):
                        continue
                matched_requested_ids.update(group_ids & requested_ids)
                selected_standalone.append(group_arts)

            discovered_file_ids: set[str] = set()
            for _src_rf, group_arts, _cs in selected_paired:
                discovered_file_ids.update(a.remote_file_id for a in group_arts)
            for group_arts in selected_standalone:
                discovered_file_ids.update(a.remote_file_id for a in group_arts)

            # 1. Process paired source + LinkML artifact groups
            for src_rf, group_arts, completion_source in selected_paired:
                group_sig = _compute_artifact_signature(group_arts)
                src_item = existing_items.get(src_rf.remote_file_id)
                cand_doc_id = (
                    (src_item.document_id if src_item is not None else None)
                    or doc_by_drive_id.get(src_rf.remote_file_id)
                )
                doc_exists = bool(
                    cand_doc_id and self.kb.db.get_document(cand_doc_id) is not None
                )
                pkg_exists = bool(
                    doc_exists
                    and cand_doc_id
                    and self.kb.db.get_document_linkml_package(cand_doc_id) is not None
                )
                prev_sig = (
                    str(src_item.extracted_summary.get("auto_import_artifact_sig") or "")
                    if src_item is not None
                    else ""
                )
                if (
                    not force_reimport
                    and pkg_exists
                    and (prev_sig == group_sig or (not prev_sig and src_item is None))
                ):
                    unchanged_count += 1
                    results.append(
                        {
                            "mode": "paired",
                            "status": "unchanged",
                            "document_id": cand_doc_id,
                            "file_ids": [a.remote_file_id for a in group_arts],
                            "files": [a.rel_path for a in group_arts],
                            "source_name": src_rf.name,
                        }
                    )
                    continue

                try:
                    if watch is not None:
                        art_files, art_ids, art_refs = _sort_and_extract_artifacts(
                            group_arts,
                            artifact_kind_by_id,
                        )
                        now = utc_now()
                        fmt_label = _detect_format_label(
                            src_rf.name, src_rf.export_extension, src_rf.mime_type
                        )
                        if src_item is None:
                            src_item = self.kb.db.upsert_drive_sync_item(
                                DriveSyncItem(
                                    id=str(uuid.uuid4()),
                                    watch_id=watch.id,
                                    watch_name=watch.name,
                                    remote_file_id=src_rf.remote_file_id,
                                    name=src_rf.name,
                                    rel_path=src_rf.rel_path,
                                    mime_type=src_rf.mime_type,
                                    detected_format=fmt_label,
                                    size_bytes=src_rf.size_bytes,
                                    remote_checksum=src_rf.checksum,
                                    remote_modified_at=src_rf.modified_at,
                                    remote_version=src_rf.version,
                                    web_view_link=src_rf.web_view_link,
                                    is_google_workspace_doc=src_rf.is_google_workspace_doc,
                                    export_mime_type=src_rf.export_mime_type,
                                    export_extension=src_rf.export_extension,
                                    subfolder_tags=list(src_rf.subfolder_tags),
                                    sync_status=DriveItemStatus.LINKML_COMPLETED.value,
                                    file_role="source",
                                    linkml_artifact_detected=True,
                                    linkml_artifact_files=art_files,
                                    linkml_artifact_remote_ids=art_ids,
                                    linkml_artifacts=art_refs,
                                    linkml_completion_source=completion_source,  # type: ignore[arg-type]
                                    is_processed_complete=True,
                                    discovered_at=now,
                                    updated_at=now,
                                )
                            )
                        else:
                            src_item = self.kb.db.upsert_drive_sync_item(
                                src_item.model_copy(
                                    update={
                                        "linkml_artifact_detected": True,
                                        "linkml_artifact_files": art_files,
                                        "linkml_artifact_remote_ids": art_ids,
                                        "linkml_artifacts": art_refs,
                                        "linkml_completion_source": (
                                            src_item.linkml_completion_source or completion_source
                                        ),
                                        "updated_at": now,
                                    }
                                )
                            )
                        refreshed, imp_res = self._import_linkml_for_item(
                            watch=watch,
                            item=src_item,
                            artifacts=group_arts,
                            prov=prov,
                            trigger="drive_linkml_sync",
                            prefetched_bytes=prefetched_bytes,
                        )
                        resolved_doc_id = str(
                            imp_res.get("document_id") or refreshed.document_id or ""
                        )
                        import_mode = str(
                            refreshed.extracted_summary.get("auto_import_mode") or "paired"
                        )
                    else:
                        resolved_doc_id, import_mode, imp_res = (
                            self._import_standalone_linkml_group(
                                watch=None,
                                folder_id=effective_folder_id,
                                folder_name=resolved_folder_name,
                                artifacts=group_arts,
                                artifact_kind_by_id=artifact_kind_by_id,
                                prov=prov,
                                trigger="drive_linkml_sync",
                                prefetched_bytes=prefetched_bytes,
                            )
                        )
                    imported_count += 1
                    results.append(
                        {
                            "mode": "paired",
                            "import_mode": import_mode,
                            "status": "imported",
                            "document_id": resolved_doc_id,
                            "file_ids": [a.remote_file_id for a in group_arts],
                            "files": [a.rel_path for a in group_arts],
                            "source_name": src_rf.name,
                            "object_types_upserted": imp_res.get("object_types_upserted", 0),
                            "link_types_upserted": imp_res.get("link_types_upserted", 0),
                            "entities_upserted": imp_res.get("entities_upserted", 0),
                            "links_upserted": imp_res.get("links_upserted", 0),
                            "rules_upserted": imp_res.get("rules_upserted", 0),
                            "constraints_upserted": imp_res.get("constraints_upserted", 0),
                            "domains": imp_res.get("domains", []),
                            "ontology_revision": imp_res.get("ontology_revision", 0),
                        }
                    )
                except Exception as exc:
                    if _is_drive_auth_error(exc):
                        raise
                    failed_count += 1
                    errors.append(
                        {
                            "mode": "paired",
                            "source_name": src_rf.name,
                            "file_ids": [a.remote_file_id for a in group_arts],
                            "files": [a.rel_path for a in group_arts],
                            "error": str(exc),
                        }
                    )

            # 2. Process standalone LinkML groups (schema-only, paired schema+data, or bundle)
            for group_arts in selected_standalone:
                group_sig = _compute_artifact_signature(group_arts)
                primary_rf = self._pick_primary_linkml_artifact(group_arts, artifact_kind_by_id)
                primary_item = existing_items.get(primary_rf.remote_file_id)
                cand_doc_id = (
                    (primary_item.document_id if primary_item is not None else None)
                    or doc_by_drive_id.get(primary_rf.remote_file_id)
                )
                doc_exists = bool(
                    cand_doc_id and self.kb.db.get_document(cand_doc_id) is not None
                )
                pkg_exists = bool(
                    doc_exists
                    and cand_doc_id
                    and self.kb.db.get_document_linkml_package(cand_doc_id) is not None
                )
                prev_auto_status = (
                    str(primary_item.extracted_summary.get("auto_import_status") or "")
                    if primary_item is not None
                    else ""
                )
                prev_sig = (
                    str(primary_item.extracted_summary.get("auto_import_artifact_sig") or "")
                    if primary_item is not None
                    else ""
                )
                if (
                    not force_reimport
                    and pkg_exists
                    and prev_auto_status == "imported"
                    and prev_sig == group_sig
                ):
                    unchanged_count += 1
                    results.append(
                        {
                            "mode": "standalone",
                            "status": "unchanged",
                            "document_id": cand_doc_id,
                            "file_ids": [a.remote_file_id for a in group_arts],
                            "files": [a.rel_path for a in group_arts],
                            "source_name": None,
                        }
                    )
                    continue

                try:
                    resolved_doc_id, import_mode, imp_res = (
                        self._import_standalone_linkml_group(
                            watch=watch,
                            folder_id=effective_folder_id,
                            folder_name=resolved_folder_name,
                            artifacts=group_arts,
                            artifact_kind_by_id=artifact_kind_by_id,
                            prov=prov,
                            trigger="drive_linkml_sync",
                            prefetched_bytes=prefetched_bytes,
                        )
                    )
                    imported_count += 1
                    results.append(
                        {
                            "mode": "standalone",
                            "import_mode": import_mode,
                            "status": "imported",
                            "document_id": resolved_doc_id,
                            "file_ids": [a.remote_file_id for a in group_arts],
                            "files": [a.rel_path for a in group_arts],
                            "source_name": None,
                            "object_types_upserted": imp_res.get("object_types_upserted", 0),
                            "link_types_upserted": imp_res.get("link_types_upserted", 0),
                            "entities_upserted": imp_res.get("entities_upserted", 0),
                            "links_upserted": imp_res.get("links_upserted", 0),
                            "rules_upserted": imp_res.get("rules_upserted", 0),
                            "constraints_upserted": imp_res.get("constraints_upserted", 0),
                            "domains": imp_res.get("domains", []),
                            "ontology_revision": imp_res.get("ontology_revision", 0),
                        }
                    )
                except Exception as exc:
                    if _is_drive_auth_error(exc):
                        raise
                    failed_count += 1
                    errors.append(
                        {
                            "mode": "standalone",
                            "file_ids": [a.remote_file_id for a in group_arts],
                            "files": [a.rel_path for a in group_arts],
                            "error": str(exc),
                        }
                    )

            # 3. Direct Drive file_id fallback for explicit file_ids outside folder listing
            unmatched_ids = sorted(requested_ids - matched_requested_ids)
            download_by_id_fn = getattr(prov, "download_by_id", None)
            if unmatched_ids and callable(download_by_id_fn):
                for req_id in unmatched_ids:
                    try:
                        raw_bytes, eff_name, mime_type = download_by_id_fn(req_id)
                        direct_rf = DriveRemoteFile(
                            remote_file_id=req_id,
                            name=eff_name,
                            rel_path=eff_name,
                            mime_type=mime_type,
                            size_bytes=len(raw_bytes),
                            checksum=hashlib.sha256(raw_bytes).hexdigest(),
                        )
                        direct_kind = classify_yaml_artifact(eff_name, raw_bytes=raw_bytes)
                        if not is_linkml_artifact_kind(direct_kind):
                            raise LinkMLImportError(
                                f"Drive file '{eff_name}' ({req_id}) is not a LinkML YAML file."
                            )
                        discovered_file_ids.add(req_id)
                        resolved_doc_id, import_mode, imp_res = (
                            self._import_standalone_linkml_group(
                                watch=watch,
                                folder_id=effective_folder_id,
                                folder_name=resolved_folder_name,
                                artifacts=[direct_rf],
                                artifact_kind_by_id={req_id: direct_kind},
                                prov=prov,
                                trigger="drive_linkml_sync",
                                prefetched_bytes={req_id: raw_bytes},
                            )
                        )
                        imported_count += 1
                        results.append(
                            {
                                "mode": "standalone",
                                "import_mode": import_mode,
                                "status": "imported",
                                "document_id": resolved_doc_id,
                                "file_ids": [req_id],
                                "files": [eff_name],
                                "source_name": None,
                                "object_types_upserted": imp_res.get("object_types_upserted", 0),
                                "link_types_upserted": imp_res.get("link_types_upserted", 0),
                                "entities_upserted": imp_res.get("entities_upserted", 0),
                                "links_upserted": imp_res.get("links_upserted", 0),
                                "rules_upserted": imp_res.get("rules_upserted", 0),
                                "constraints_upserted": imp_res.get("constraints_upserted", 0),
                                "domains": imp_res.get("domains", []),
                                "ontology_revision": imp_res.get("ontology_revision", 0),
                            }
                        )
                    except Exception as exc:
                        if _is_drive_auth_error(exc):
                            raise
                        failed_count += 1
                        errors.append(
                            {
                                "mode": "standalone",
                                "file_ids": [req_id],
                                "files": [],
                                "error": str(exc),
                            }
                        )

            if watch is not None:
                now = utc_now()
                watch_patch: dict[str, Any] = {
                    "resolved_folder_id": effective_folder_id or watch.resolved_folder_id,
                    "folder_url": inv["folder_url"] or watch.folder_url,
                    "last_scanned_at": now,
                    "last_error": "",
                    "updated_at": now,
                }
                if imported_count > 0:
                    watch_patch["last_synced_at"] = now
                self.kb.db.upsert_drive_watch(watch.model_copy(update=watch_patch))

            return {
                "folder_id": effective_folder_id,
                "folder_name": resolved_folder_name,
                "watch_id": watch.id if watch is not None else "",
                "discovered_count": len(discovered_file_ids),
                "imported_count": imported_count,
                "unchanged_count": unchanged_count,
                "failed_count": failed_count,
                "ontology_revision": self.kb.graph_store.get_ontology_revision(),
                "results": results,
                "errors": errors,
            }
        finally:
            self._close_provider(prov)

    # ------------------------------------------------------------------
    # Offline Agent LinkML Handoff Queue (Flat Drive Root Manifest)
    # ------------------------------------------------------------------

    def _has_configured_drive_credentials(self) -> bool:
        self._reload_persisted_drive_oauth()
        settings = self.kb.settings
        return any(
            bool(getattr(settings, attr, None))
            for attr in (
                "drive_access_token",
                "drive_refresh_token",
                "drive_service_account_file",
                "drive_api_key",
            )
        )

    def _provider_for_watch(
        self,
        watch: DriveWatchConfig,
        *,
        access_token: str | None = None,
    ) -> DriveFolderProvider:
        from doc_tor.storage.drive_providers import resolve_drive_provider

        self._ensure_local_mirror_allowed(watch.provider, watch.folder_ref)
        token = (access_token or "").strip() or None
        parsed = parse_drive_folder_ref(watch.folder_ref)
        is_remote_watch = (
            watch.provider == DriveProviderKind.DRIVE_API.value
            or (
                watch.provider == DriveProviderKind.AUTO.value
                and parsed.get("kind") != "local_path"
            )
        )
        if (
            is_remote_watch
            and token
            and (
                self._user_rest_factory is not None
                or self._resolve_provider is None
                or self._resolve_provider is resolve_drive_provider
            )
        ):
            return self._rest_provider_for_token(token)
        return self._provider_for(watch.provider, watch.folder_ref, access_token=token)

    @staticmethod
    def _close_provider(prov: DriveFolderProvider) -> None:
        close_fn = getattr(prov, "close", None)
        if callable(close_fn):
            close_fn()

