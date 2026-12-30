"""Flat Google Drive single-manifest handoff queue with optimistic locking.

Coordinates source Markdown uploads and paired LinkML result imports between ``doc-tor`` and an
external offline Agent using a single flat root ``manifest.json`` and ``AGENT_PROTOCOL.md``.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from doc_tor.drive.protocol import (
    AGENT_PROTOCOL_FILENAME,
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    render_agent_protocol_markdown,
)
from doc_tor.storage.drive_providers import DriveFolderProvider
from doc_tor.storage.gdrive import DriveSyncError

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _clean_doc_id(doc_id: str) -> str:
    cleaned = (doc_id or "").strip()
    if not cleaned or cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned:
        raise DriveSyncError(f"Invalid document ID for flat Drive manifest queue: '{doc_id}'")
    return cleaned


def _dedupe_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    seen: set[str] = set()
    cleaned_list: list[str] = []
    for raw in tags:
        tag = str(raw or "").strip()
        if not tag:
            continue
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            cleaned_list.append(tag)
    return cleaned_list


def _version_token(meta: dict[str, Any] | None) -> str:
    if not meta:
        return ""
    return str(
        meta.get("head_revision_id")
        or meta.get("modified_time")
        or meta.get("version")
        or ""
    ).strip()


class ManifestItemStatus(StrEnum):
    """Lifecycle states of an item in the flat Drive ``manifest.json`` handoff queue."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    IMPORTED = "imported"
    FAILED = "failed"


class ManifestResultFiles(BaseModel):
    """Paired LinkML output filenames produced by an external offline Agent."""

    model_config = ConfigDict(populate_by_name=True)

    schema_file: str = Field(default="", alias="schema")
    data_file: str = Field(default="", alias="data")


class ManifestItem(BaseModel):
    """Single document handoff entry tracked inside ``manifest.json``."""

    model_config = ConfigDict(populate_by_name=True)

    doc_id: str
    title: str
    source_type: str = "document"
    source_url: str = ""
    source_file: str
    source_drive_file_id: str = ""
    content_hash: str = ""
    tags: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=_utc_now_iso)
    status: str = ManifestItemStatus.PENDING.value
    result_files: ManifestResultFiles | None = None
    agent_model: str = ""
    processed_at: str | None = None
    imported_at: str | None = None
    ontology_revision: int | None = None
    error: str | None = None


class AgentManifest(BaseModel):
    """Root schema of the flat Drive ``manifest.json`` handoff queue."""

    version: str = MANIFEST_VERSION
    updated_at: str = Field(default_factory=_utc_now_iso)
    items: list[ManifestItem] = Field(default_factory=list)

    def counts(self) -> dict[str, int]:
        """Return item counts grouped by lifecycle status plus ``total``."""
        summary = {
            ManifestItemStatus.PENDING.value: 0,
            ManifestItemStatus.PROCESSING.value: 0,
            ManifestItemStatus.COMPLETED.value: 0,
            ManifestItemStatus.IMPORTED.value: 0,
            ManifestItemStatus.FAILED.value: 0,
            "total": len(self.items),
        }
        for item in self.items:
            key = (item.status or "").strip().lower()
            if key in summary and key != "total":
                summary[key] += 1
        return summary

    def get_item(self, doc_id: str) -> ManifestItem | None:
        """Return the ``ManifestItem`` matching ``doc_id``, or ``None``."""
        for item in self.items:
            if item.doc_id == doc_id:
                return item
        return None


class ManifestConflictError(DriveSyncError):
    """Raised when optimistic locking on ``manifest.json`` fails after exhausting retries."""


class DriveManifestManager:
    """Manages flat-root ``manifest.json`` optimistic updates, protocol docs, and result imports."""

    def read_manifest(
        self,
        provider: DriveFolderProvider,
        folder_ref: str,
    ) -> tuple[AgentManifest, dict[str, Any] | None]:
        """Load and validate ``manifest.json`` from the flat Drive root.

        Returns an empty ``AgentManifest`` and ``None`` metadata if the file does not exist yet.
        """
        loaded = provider.read_root_file(folder_ref, MANIFEST_FILENAME)
        if loaded is None:
            empty = AgentManifest(version=MANIFEST_VERSION, updated_at=_utc_now_iso(), items=[])
            return empty, None

        raw_bytes, meta = loaded
        if not raw_bytes.strip():
            empty = AgentManifest(version=MANIFEST_VERSION, updated_at=_utc_now_iso(), items=[])
            return empty, meta

        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise DriveSyncError(f"Failed to parse {MANIFEST_FILENAME}: {exc}") from exc

        if not isinstance(payload, dict):
            raise DriveSyncError(
                f"Invalid {MANIFEST_FILENAME}: expected a JSON object at top level."
            )

        try:
            manifest = AgentManifest.model_validate(payload)
        except ValidationError as exc:
            raise DriveSyncError(f"Invalid {MANIFEST_FILENAME} schema: {exc}") from exc

        return manifest, meta

    def update_manifest_optimistic(
        self,
        provider: DriveFolderProvider,
        folder_ref: str,
        mutator: Callable[[AgentManifest], None],
        *,
        max_retries: int = 4,
    ) -> tuple[AgentManifest, dict[str, Any]]:
        """Atomically read-modify-write ``manifest.json`` with optimistic version checking.

        Re-checks ``head_revision_id`` / ``modified_time`` / ``version`` right before writing.
        On conflict, re-reads the latest remote manifest and re-applies ``mutator`` so concurrent
        external Agent edits on other items or fields are preserved cleanly.
        """
        attempts = max(1, max_retries)
        for _ in range(attempts):
            manifest, existing_meta = self.read_manifest(provider, folder_ref)
            expected_exists = existing_meta is not None
            expected_token = _version_token(existing_meta)
            expected_file_id = (
                str(existing_meta.get("file_id") or "").strip() if existing_meta else ""
            )

            mutator(manifest)
            manifest.version = manifest.version or MANIFEST_VERSION
            manifest.updated_at = _utc_now_iso()

            current_meta = provider.find_root_file(folder_ref, MANIFEST_FILENAME)
            if not expected_exists:
                if current_meta is not None:
                    continue
            else:
                if current_meta is None:
                    continue
                current_token = _version_token(current_meta)
                current_file_id = str(current_meta.get("file_id") or "").strip()
                if current_token != expected_token:
                    continue
                if expected_file_id and current_file_id and current_file_id != expected_file_id:
                    continue

            payload_dict = manifest.model_dump(mode="json", by_alias=True)
            payload_bytes = (
                json.dumps(payload_dict, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8")
            saved_meta = provider.upsert_root_file(
                folder_ref,
                MANIFEST_FILENAME,
                payload_bytes,
                content_type="application/json; charset=utf-8",
                file_id=expected_file_id or None,
            )
            return manifest, saved_meta

        raise ManifestConflictError(
            f"Optimistic lock conflict persisted while updating {MANIFEST_FILENAME} "
            f"after {attempts} attempt(s)."
        )

    def ensure_protocol_doc(
        self,
        provider: DriveFolderProvider,
        folder_ref: str,
        *,
        folder_name: str = "",
    ) -> dict[str, Any]:
        """Ensure ``AGENT_PROTOCOL.md`` exists and is up to date in the flat Drive root."""
        rendered = render_agent_protocol_markdown(folder_name=folder_name)
        desired_bytes = rendered.encode("utf-8")

        existing = provider.read_root_file(folder_ref, AGENT_PROTOCOL_FILENAME)
        if existing is not None:
            existing_bytes, existing_meta = existing
            if existing_bytes == desired_bytes:
                return {
                    **existing_meta,
                    "filename": AGENT_PROTOCOL_FILENAME,
                    "unchanged": True,
                }
            saved_meta = provider.upsert_root_file(
                folder_ref,
                AGENT_PROTOCOL_FILENAME,
                desired_bytes,
                content_type="text/markdown; charset=utf-8",
                file_id=str(existing_meta.get("file_id") or "").strip() or None,
            )
            return {
                **saved_meta,
                "filename": AGENT_PROTOCOL_FILENAME,
                "unchanged": False,
            }

        saved_meta = provider.upsert_root_file(
            folder_ref,
            AGENT_PROTOCOL_FILENAME,
            desired_bytes,
            content_type="text/markdown; charset=utf-8",
        )
        return {
            **saved_meta,
            "filename": AGENT_PROTOCOL_FILENAME,
            "unchanged": False,
        }

    def enqueue_source_document(
        self,
        provider: DriveFolderProvider,
        folder_ref: str,
        *,
        doc_id: str,
        title: str,
        markdown: str,
        source_type: str = "document",
        source_url: str = "",
        content_hash: str = "",
        tags: list[str] | None = None,
        folder_name: str = "",
        ensure_protocol: bool = True,
    ) -> dict[str, Any]:
        """Upload ``<doc_id>.md`` to the flat Drive root and enqueue it in ``manifest.json``."""
        clean_id = _clean_doc_id(doc_id)
        clean_title = (title or clean_id).strip()
        clean_source_type = (source_type or "document").strip()
        clean_source_url = (source_url or "").strip()
        clean_tags = _dedupe_tags(tags)

        source_file = f"{clean_id}.md"
        markdown_bytes = (markdown or "").encode("utf-8")
        effective_hash = (content_hash or "").strip()
        if not effective_hash:
            effective_hash = f"sha256:{hashlib.sha256(markdown_bytes).hexdigest()}"

        drive_file = provider.upsert_root_file(
            folder_ref,
            source_file,
            markdown_bytes,
            content_type="text/markdown; charset=utf-8",
        )
        drive_file_id = str(drive_file.get("file_id") or "").strip()

        def _upsert_item(manifest: AgentManifest) -> None:
            existing = manifest.get_item(clean_id)
            if existing is not None:
                preserved_done = (
                    existing.content_hash == effective_hash
                    and existing.status
                    in {
                        ManifestItemStatus.COMPLETED.value,
                        ManifestItemStatus.IMPORTED.value,
                    }
                )
                hash_changed = existing.content_hash != effective_hash
                existing.title = clean_title
                existing.source_type = clean_source_type
                existing.source_url = clean_source_url
                existing.source_file = source_file
                existing.source_drive_file_id = drive_file_id
                existing.tags = list(clean_tags)
                if not preserved_done:
                    existing.content_hash = effective_hash
                    existing.status = ManifestItemStatus.PENDING.value
                    existing.error = None
                    if hash_changed:
                        existing.result_files = None
                        existing.processed_at = None
                        existing.imported_at = None
                return

            manifest.items.append(
                ManifestItem(
                    doc_id=clean_id,
                    title=clean_title,
                    source_type=clean_source_type,
                    source_url=clean_source_url,
                    source_file=source_file,
                    source_drive_file_id=drive_file_id,
                    content_hash=effective_hash,
                    tags=list(clean_tags),
                    created_at=_utc_now_iso(),
                    status=ManifestItemStatus.PENDING.value,
                    error=None,
                )
            )

        updated_manifest, _ = self.update_manifest_optimistic(provider, folder_ref, _upsert_item)

        protocol_synced = False
        if ensure_protocol:
            try:
                self.ensure_protocol_doc(provider, folder_ref, folder_name=folder_name)
                protocol_synced = True
            except Exception as exc:
                logger.warning(
                    "Best-effort sync of %s failed for folder '%s': %s",
                    AGENT_PROTOCOL_FILENAME,
                    folder_ref,
                    exc,
                )

        final_item = updated_manifest.get_item(clean_id)
        assert final_item is not None
        return {
            "source_file": source_file,
            "drive_file": drive_file,
            "manifest_item": final_item.model_dump(mode="json", by_alias=True),
            "manifest_counts": updated_manifest.counts(),
            "protocol_synced": protocol_synced,
        }

    def scan_and_import_completed(
        self,
        provider: DriveFolderProvider,
        folder_ref: str,
        *,
        import_fn: Callable[..., dict[str, Any]],
        doc_ids: list[str] | None = None,
        force_reimport: bool = False,
    ) -> dict[str, Any]:
        """Scan ``manifest.json`` for completed or paired LinkML packages and import them."""
        manifest, _ = self.read_manifest(provider, folder_ref)
        filter_ids = {d.strip() for d in doc_ids if d and d.strip()} if doc_ids else None

        scanned = len(manifest.items)
        eligible_entries: list[tuple[ManifestItem, str, str]] = []
        skipped_count = 0

        for item in manifest.items:
            if filter_ids is not None and item.doc_id not in filter_ids:
                skipped_count += 1
                continue

            default_schema = f"{item.doc_id}.schema.linkml.yaml"
            default_data = f"{item.doc_id}.data.yaml"
            schema_name = (
                item.result_files.schema_file.strip()
                if item.result_files and item.result_files.schema_file
                else ""
            ) or default_schema
            data_name = (
                item.result_files.data_file.strip()
                if item.result_files and item.result_files.data_file
                else ""
            ) or default_data

            status = (item.status or "").strip().lower()
            if status == ManifestItemStatus.COMPLETED.value or (
                force_reimport and status == ManifestItemStatus.IMPORTED.value
            ):
                eligible_entries.append((item, schema_name, data_name))
            elif status in {
                ManifestItemStatus.PENDING.value,
                ManifestItemStatus.PROCESSING.value,
            }:
                if (
                    provider.find_root_file(folder_ref, schema_name) is not None
                    and provider.find_root_file(folder_ref, data_name) is not None
                ):
                    eligible_entries.append((item, schema_name, data_name))
                else:
                    skipped_count += 1
            else:
                skipped_count += 1

        imported_count = 0
        failed_count = 0
        results: list[dict[str, Any]] = []

        for item, schema_name, data_name in eligible_entries:
            try:
                schema_loaded = provider.read_root_file(folder_ref, schema_name)
                if schema_loaded is None:
                    raise DriveSyncError(
                        f"Missing LinkML schema file '{schema_name}' in Drive root."
                    )
                data_loaded = provider.read_root_file(folder_ref, data_name)
                if data_loaded is None:
                    raise DriveSyncError(
                        f"Missing LinkML data file '{data_name}' in Drive root."
                    )

                schema_yaml = schema_loaded[0].decode("utf-8")
                data_yaml = data_loaded[0].decode("utf-8")

                source_markdown = ""
                source_filename = (item.source_file or f"{item.doc_id}.md").strip()
                if source_filename:
                    src_loaded = provider.read_root_file(folder_ref, source_filename)
                    if src_loaded is not None:
                        source_markdown = src_loaded[0].decode("utf-8", errors="replace")

                raw_res = import_fn(
                    schema_yaml=schema_yaml,
                    data_yaml=data_yaml,
                    document_id=item.doc_id,
                    document_title=item.title,
                    source_url=item.source_url,
                    source_markdown=source_markdown,
                    source_type=item.source_type,
                    tags=list(item.tags),
                    source_drive_file_id=item.source_drive_file_id,
                )
                if hasattr(raw_res, "model_dump"):
                    res_dict = raw_res.model_dump(mode="json")
                elif isinstance(raw_res, dict):
                    res_dict = dict(raw_res)
                else:
                    res_dict = {}

                raw_rev = res_dict.get("ontology_revision")
                ontology_revision = int(raw_rev) if raw_rev is not None else None
                imported_at = _utc_now_iso()

                def _mark_imported(
                    m: AgentManifest,
                    *,
                    _doc_id: str = item.doc_id,
                    _imported_at: str = imported_at,
                    _rev: int | None = ontology_revision,
                    _schema_name: str = schema_name,
                    _data_name: str = data_name,
                ) -> None:
                    target = m.get_item(_doc_id)
                    if target is not None:
                        target.status = ManifestItemStatus.IMPORTED.value
                        target.imported_at = _imported_at
                        target.ontology_revision = _rev
                        target.result_files = ManifestResultFiles(
                            schema=_schema_name,
                            data=_data_name,
                        )
                        target.error = None

                self.update_manifest_optimistic(provider, folder_ref, _mark_imported)
                imported_count += 1
                results.append(
                    {
                        "doc_id": item.doc_id,
                        "title": item.title,
                        "status": ManifestItemStatus.IMPORTED.value,
                        "schema_file": schema_name,
                        "data_file": data_name,
                        "ontology_revision": ontology_revision,
                        "import_result": res_dict,
                        "error": None,
                    }
                )
            except Exception as exc:
                err_msg = str(exc).strip()[:500] or type(exc).__name__

                def _mark_failed(
                    m: AgentManifest,
                    *,
                    _doc_id: str = item.doc_id,
                    _err_msg: str = err_msg,
                ) -> None:
                    target = m.get_item(_doc_id)
                    if target is not None:
                        target.status = ManifestItemStatus.FAILED.value
                        target.error = _err_msg

                self.update_manifest_optimistic(provider, folder_ref, _mark_failed)
                failed_count += 1
                results.append(
                    {
                        "doc_id": item.doc_id,
                        "title": item.title,
                        "status": ManifestItemStatus.FAILED.value,
                        "schema_file": schema_name,
                        "data_file": data_name,
                        "ontology_revision": None,
                        "import_result": None,
                        "error": err_msg,
                    }
                )

        final_manifest, _ = self.read_manifest(provider, folder_ref)
        return {
            "scanned": scanned,
            "eligible": len(eligible_entries),
            "imported_count": imported_count,
            "failed_count": failed_count,
            "skipped_count": skipped_count,
            "results": results,
            "counts": final_manifest.counts(),
            "manifest": final_manifest.model_dump(mode="json", by_alias=True),
        }
