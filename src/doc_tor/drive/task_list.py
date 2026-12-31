"""Defensive parser and source-file matcher for Google Drive ``task-list.json`` files."""

from __future__ import annotations

import json
import logging
import unicodedata
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from doc_tor.drive.protocol import extract_source_stem_for_linkml

logger = logging.getLogger(__name__)

NormalizedTaskStatus = Literal["completed", "in_progress", "pending", "failed", ""]

_COMPLETED_STATUSES: frozenset[str] = frozenset(
    {
        "done",
        "completed",
        "processed",
        "succeeded",
        "success",
        "ok",
        "finished",
        "imported",
        "已处理",
        "已完成",
        "处理完",
        "完成",
        "处理完成",
        "已生成",
    }
)
_IN_PROGRESS_STATUSES: frozenset[str] = frozenset(
    {
        "processing",
        "in_progress",
        "in-progress",
        "running",
        "working",
        "queued",
        "started",
        "处理中",
        "进行中",
        "排队中",
    }
)
_FAILED_STATUSES: frozenset[str] = frozenset(
    {
        "failed",
        "error",
        "errored",
        "timeout",
        "aborted",
        "cancelled",
        "canceled",
        "失败",
        "出错",
    }
)
_PENDING_STATUSES: frozenset[str] = frozenset(
    {
        "pending",
        "todo",
        "waiting",
        "unprocessed",
        "new",
        "not_started",
        "待处理",
        "未处理",
    }
)

_CONTAINER_KEYS: tuple[str, ...] = ("tasks", "items", "documents", "files", "entries")
_PATH_KEYS: tuple[str, ...] = (
    "rel_path",
    "path",
    "relative_path",
    "source_path",
    "file_path",
    "source_file",
    "file",
    "filename",
    "basename",
    "name",
    "document",
    "title",
)
_FILENAME_KEYS: tuple[str, ...] = (
    "filename",
    "file_name",
    "basename",
    "name",
    "source_file",
    "file",
)
_DOC_ID_KEYS: tuple[str, ...] = (
    "doc_id",
    "document_id",
    "remote_file_id",
    "drive_file_id",
    "source_drive_file_id",
    "file_id",
    "task_id",
    "id",
)
_STATUS_KEYS: tuple[str, ...] = ("status", "state", "task_status", "result")
_PROGRESS_KEYS: tuple[str, ...] = ("progress", "percent", "percentage", "completion")
_ERROR_KEYS: tuple[str, ...] = ("error", "error_message", "last_error", "failure_reason", "message")
_UPDATED_KEYS: tuple[str, ...] = ("updated_at", "processed_at", "completed_at", "finished_at", "ts")
_OUTPUT_COLLECTION_KEYS: tuple[str, ...] = (
    "linkml_files",
    "output_files",
    "outputs",
    "artifacts",
    "result_files",
    "linkml_artifacts",
)
_OUTPUT_SINGLE_KEYS: tuple[str, ...] = (
    "schema_file",
    "data_file",
    "linkml_schema",
    "linkml_data",
    "schema",
    "data",
)


class TaskListEntry(BaseModel):
    """Normalized task entry loaded from ``task-list.json`` / ``task_list.json``."""

    source_key: str = ""
    rel_path: str = ""
    filename: str = ""
    stem: str = ""
    source_stem: str = ""
    doc_id: str = ""
    status_raw: str = ""
    normalized_status: NormalizedTaskStatus = ""
    is_completed: bool = False
    progress: float | None = None
    error: str = ""
    output_files: list[str] = Field(default_factory=list)
    updated_at: str = ""


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", (value or "").strip())


def normalize_task_path(raw: str) -> str:
    """Normalize a relative path (slashes, leading ``./``, NFC Unicode)."""
    cleaned = _nfc(raw).replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.strip("/")
    parts = [p for p in cleaned.split("/") if p and p != "."]
    return "/".join(parts)


def _normalize_key(raw: str) -> str:
    return normalize_task_path(raw).lower()


def _normalize_status(raw_status: str) -> NormalizedTaskStatus:
    cleaned = _nfc(raw_status).lower()
    if not cleaned:
        return ""
    if cleaned in _COMPLETED_STATUSES:
        return "completed"
    if cleaned in _IN_PROGRESS_STATUSES:
        return "in_progress"
    if cleaned in _FAILED_STATUSES:
        return "failed"
    if cleaned in _PENDING_STATUSES:
        return "pending"
    return ""


def _parse_progress(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("%"):
            text = text[:-1].strip()
        try:
            num = float(text)
        except ValueError:
            return None
    else:
        return None
    if num != num:  # NaN guard
        return None
    return max(0.0, min(100.0, num))


def _first_str(mapping: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_output_files(mapping: dict[str, Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw_item: Any) -> None:
        if isinstance(raw_item, str):
            norm = normalize_task_path(raw_item)
            if norm and norm.lower() not in seen:
                seen.add(norm.lower())
                out.append(norm)
        elif isinstance(raw_item, dict):
            for key in ("rel_path", "path", "file", "filename", "name"):
                cand = raw_item.get(key)
                if isinstance(cand, str) and cand.strip():
                    _add(cand)
                    break

    for key in _OUTPUT_COLLECTION_KEYS:
        val = mapping.get(key)
        if isinstance(val, list):
            for item in val:
                _add(item)
        elif isinstance(val, dict):
            for sub_val in val.values():
                _add(sub_val)
        elif isinstance(val, str):
            _add(val)

    for key in _OUTPUT_SINGLE_KEYS:
        val = mapping.get(key)
        if isinstance(val, str):
            _add(val)

    return out


def _build_entry(
    raw_value: Any,
    *,
    source_key: str = "",
) -> TaskListEntry | None:
    clean_key = _nfc(source_key)

    if isinstance(raw_value, str):
        status_raw = raw_value.strip()
        norm_status = _normalize_status(status_raw)
        is_completed = norm_status == "completed"
        rel_path = normalize_task_path(clean_key)
        filename = Path(rel_path).name if rel_path else ""
        stem = extract_source_stem_for_linkml(filename or rel_path)
        return TaskListEntry(
            source_key=clean_key,
            rel_path=rel_path,
            filename=filename,
            stem=stem,
            status_raw=status_raw,
            normalized_status=norm_status,
            is_completed=is_completed,
        )

    if isinstance(raw_value, bool):
        return TaskListEntry(
            source_key=clean_key,
            rel_path=normalize_task_path(clean_key),
            filename=Path(normalize_task_path(clean_key)).name if clean_key else "",
            stem=extract_source_stem_for_linkml(clean_key),
            status_raw="done" if raw_value else "pending",
            normalized_status="completed" if raw_value else "pending",
            is_completed=raw_value,
        )

    if not isinstance(raw_value, dict):
        return None

    raw_source = raw_value.get("source")
    source_tail = ""
    if isinstance(raw_source, str) and raw_source.strip():
        cleaned_source = raw_source.strip().replace("\\", "/")
        if "/" in cleaned_source:
            source_tail = cleaned_source.rsplit("/", 1)[-1].strip()
    source_stem = extract_source_stem_for_linkml(source_tail) if source_tail else ""

    raw_path = _first_str(raw_value, _PATH_KEYS)
    raw_filename = _first_str(raw_value, _FILENAME_KEYS)
    candidate_path = raw_path or raw_filename or source_tail or clean_key
    rel_path = normalize_task_path(candidate_path)
    filename = _nfc(Path(raw_filename.replace("\\", "/")).name) if raw_filename else (
        Path(rel_path).name if rel_path else ""
    )
    stem = extract_source_stem_for_linkml(filename or rel_path or source_tail or clean_key)
    doc_id = _first_str(raw_value, _DOC_ID_KEYS)

    status_raw = _first_str(raw_value, _STATUS_KEYS)
    norm_status = _normalize_status(status_raw)
    bool_done = raw_value.get("completed") is True or raw_value.get("done") is True
    is_completed = norm_status == "completed" or bool_done
    if is_completed and not norm_status:
        norm_status = "completed"
        if not status_raw:
            status_raw = "completed"

    progress: float | None = None
    for pkey in _PROGRESS_KEYS:
        if pkey in raw_value:
            progress = _parse_progress(raw_value.get(pkey))
            if progress is not None:
                break

    error_val = raw_value.get("error")
    if isinstance(error_val, str) and error_val.strip():
        error = error_val.strip()
    elif isinstance(error_val, dict):
        error = _first_str(error_val, ("message", "detail", "reason"))
    else:
        error = _first_str(raw_value, _ERROR_KEYS)
    # Never treat status == failed without error as non-empty; clear error if completed.
    if is_completed and norm_status == "completed":
        error = ""

    output_files = _extract_output_files(raw_value)
    updated_at = _first_str(raw_value, _UPDATED_KEYS)

    return TaskListEntry(
        source_key=clean_key or rel_path or filename or doc_id,
        rel_path=rel_path,
        filename=filename,
        stem=stem,
        source_stem=source_stem,
        doc_id=doc_id,
        status_raw=status_raw,
        normalized_status=norm_status,
        is_completed=is_completed,
        progress=progress,
        error=error[:500] if error else "",
        output_files=output_files,
        updated_at=updated_at,
    )


def parse_task_list_data(payload: Any) -> list[TaskListEntry] | None:
    """Parse decoded JSON payload from ``task-list.json`` into normalized entries.

    Returns ``None`` if the payload shape is unrecognized; returns ``[]`` for empty containers.
    """
    if isinstance(payload, list):
        entries: list[TaskListEntry] = []
        for item in payload:
            built = _build_entry(item)
            if built is not None:
                entries.append(built)
        return entries

    if not isinstance(payload, dict):
        return None

    for key in _CONTAINER_KEYS:
        if key not in payload:
            continue
        container = payload.get(key)
        if isinstance(container, list):
            return [
                built
                for item in container
                if (built := _build_entry(item)) is not None
            ]
        if isinstance(container, dict):
            return [
                built
                for k, v in container.items()
                if (built := _build_entry(v, source_key=str(k))) is not None
            ]

    # Bare dict mapping filename/path -> status string or entry dict.
    entries = []
    _metadata_keys = {"version", "updated_at", "schema_version", "generated_at", "folder", "root"}
    for k, v in payload.items():
        if str(k).strip().lower() in _metadata_keys and not isinstance(v, dict):
            continue
        built = _build_entry(v, source_key=str(k))
        if built is not None:
            entries.append(built)
    return entries


def parse_task_list_bytes(raw: bytes | None) -> list[TaskListEntry] | None:
    """Defensively decode and parse ``task-list.json`` bytes (handles UTF-8 BOM).

    Returns ``None`` on missing bytes or invalid JSON (logs a warning, never raises).
    """
    if raw is None:
        return None
    if not raw.strip():
        return []
    text = ""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if not text.strip():
        return []
    try:
        payload = json.loads(text)
    except ValueError as exc:
        # Fallback for Google Docs plain-text exports (fenced code blocks, NBSP, smart quotes).
        cleaned = text.strip().replace("\u00a0", " ")
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if len(lines) >= 2 and lines[-1].strip().startswith("```"):
                cleaned = "\n".join(lines[1:-1]).strip()
        cleaned = (
            cleaned.replace("\u201c", '"')
            .replace("\u201d", '"')
            .replace("\u2018", "'")
            .replace("\u2019", "'")
        )
        try:
            payload = json.loads(cleaned)
        except ValueError:
            logger.warning("Failed to parse task-list.json as JSON: %s", exc)
            return None
    entries = parse_task_list_data(payload)
    if entries is None:
        logger.warning(
            "Unrecognized top-level structure in task-list.json: %s",
            type(payload).__name__,
        )
    return entries


def match_task_entry(
    rel_path: str,
    name: str,
    remote_file_id: str,
    entries: list[TaskListEntry] | None,
    *,
    document_id: str = "",
) -> TaskListEntry | None:
    """Match a source Drive file to the best ``TaskListEntry``.

    Priority:
      1. Exact normalized ``rel_path``
      2. Exact normalized ``filename`` (same directory preferred if multiple)
      3. Exact ``remote_file_id`` or ``document_id`` matching ``doc_id`` / ``source_key``
      4. Unambiguous normalized ``stem``
    """
    if not entries:
        return None

    norm_rel = _normalize_key(rel_path)
    norm_name = _nfc(Path((name or rel_path).replace("\\", "/")).name).lower()
    src_dir = norm_rel.rsplit("/", 1)[0] if "/" in norm_rel else ""
    src_stem = extract_source_stem_for_linkml(name or rel_path)
    clean_remote_id = (remote_file_id or "").strip()
    clean_doc_id = (document_id or "").strip()

    # 1. Exact normalized rel_path
    if norm_rel:
        for entry in entries:
            entry_rel = _normalize_key(entry.rel_path)
            entry_key = _normalize_key(entry.source_key)
            if (entry_rel and entry_rel == norm_rel) or (entry_key and entry_key == norm_rel):
                return entry

    # 2. Exact normalized filename
    if norm_name:
        filename_hits: list[TaskListEntry] = []
        for entry in entries:
            entry_file = _nfc(entry.filename).lower()
            entry_rel_file = (
                _nfc(Path(entry.rel_path).name).lower() if entry.rel_path else ""
            )
            if entry_file == norm_name or entry_rel_file == norm_name:
                filename_hits.append(entry)
        if len(filename_hits) == 1:
            return filename_hits[0]
        if len(filename_hits) > 1:
            same_dir_hits = [
                e
                for e in filename_hits
                if (
                    _normalize_key(e.rel_path).rsplit("/", 1)[0]
                    if "/" in _normalize_key(e.rel_path)
                    else ""
                )
                == src_dir
            ]
            if len(same_dir_hits) == 1:
                return same_dir_hits[0]

    # 3. Exact remote_file_id / document_id
    id_candidates = {x for x in (clean_remote_id, clean_doc_id) if x}
    if id_candidates:
        for entry in entries:
            if entry.doc_id and entry.doc_id in id_candidates:
                return entry
            if entry.source_key and entry.source_key in id_candidates:
                return entry

    # 4. Unambiguous normalized stem match
    if src_stem:
        stem_hits: list[TaskListEntry] = []
        for entry in entries:
            entry_stem = entry.stem or extract_source_stem_for_linkml(
                entry.filename or entry.rel_path or entry.source_key
            )
            if entry_stem and entry_stem == src_stem:
                stem_hits.append(entry)
        if not stem_hits:
            for entry in entries:
                if entry.source_stem and entry.source_stem == src_stem:
                    stem_hits.append(entry)
        if len(stem_hits) == 1:
            return stem_hits[0]
        if len(stem_hits) > 1 and src_dir:
            same_dir_stems = [
                e
                for e in stem_hits
                if (
                    _normalize_key(e.rel_path).rsplit("/", 1)[0]
                    if "/" in _normalize_key(e.rel_path)
                    else ""
                )
                == src_dir
            ]
            if len(same_dir_stems) == 1:
                return same_dir_stems[0]

    return None
