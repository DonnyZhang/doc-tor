"""Google Drive watched folder scanner, state diff engine, and automated ontology processor."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from doc_tor.drive.manifest import DriveManifestManager
from doc_tor.drive.protocol import AGENT_PROTOCOL_FILENAME
from doc_tor.models.document import utc_now
from doc_tor.models.drive import (
    AutoProcessMode,
    DriveItemStatus,
    DriveProviderKind,
    DriveRemoteFile,
    DriveSyncItem,
    DriveSyncJob,
    DriveWatchConfig,
    parse_drive_folder_ref,
)
from doc_tor.storage.drive_providers import (
    DriveFolderProvider,
    GoogleDriveRestProvider,
    resolve_drive_provider,
)
from doc_tor.storage.gdrive import DriveSyncError

if TYPE_CHECKING:
    from doc_tor.pipeline import KnowledgeBase

logger = logging.getLogger(__name__)

ProviderResolver = Callable[..., DriveFolderProvider]
UserRestProviderFactory = Callable[[str], GoogleDriveRestProvider]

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
        self._resolve_provider: ProviderResolver = provider_resolver or resolve_drive_provider
        self._user_rest_factory: UserRestProviderFactory = (
            user_rest_provider_factory or (lambda tok: GoogleDriveRestProvider(access_token=tok))
        )
        self._job_lock = threading.RLock()
        self._active_job_id: str | None = None
        self._active_thread: threading.Thread | None = None
        self._cancelled_jobs: set[str] = set()
        self._scheduler_stop = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self.manifest_manager = DriveManifestManager()

    def _provider_for(
        self,
        provider: str,
        folder_ref: str,
        *,
        access_token: str | None = None,
    ) -> DriveFolderProvider:
        token = (access_token or "").strip() or None
        if self._resolve_provider is resolve_drive_provider:
            return resolve_drive_provider(
                provider or "auto",
                self.kb.settings,
                folder_ref=folder_ref,
                access_token_override=token,
            )
        return self._resolve_provider(
            provider or "auto",
            self.kb.settings,
            folder_ref=folder_ref,
        )

    def _rest_provider_for_token(self, access_token: str) -> GoogleDriveRestProvider:
        cleaned = (access_token or "").strip()
        if not cleaned:
            raise DriveSyncError(
                "Missing Google Drive OAuth access token "
                "(缺少 Google Drive 访问令牌，请先使用 Google 账号登录并授权 Drive 权限)."
            )
        return self._user_rest_factory(cleaned)

    # ------------------------------------------------------------------
    # Watch Folder Configuration & Connection Validation
    # ------------------------------------------------------------------

    def ensure_default_watch_from_settings(self) -> DriveWatchConfig | None:
        """Seed a default watched Drive directory if DOC_TOR_DRIVE_FOLDER_REF is configured."""
        folder_ref = (self.kb.settings.drive_folder_ref or "").strip()
        if not folder_ref:
            return None
        for existing in self.kb.db.list_drive_watches():
            if existing.folder_ref.strip() == folder_ref:
                return existing
        return self.create_watch(
            name="Google Drive 默认同步目录",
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
        try:
            prov = self._provider_for(provider, cleaned_ref, access_token=access_token)
            return prov.check_connection(cleaned_ref)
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
        mode = (auto_process_mode or "manual_confirm").strip().lower()
        if mode not in _VALID_AUTO_MODES:
            raise ValueError(f"Unsupported auto_process_mode '{auto_process_mode}'.")

        parsed = parse_drive_folder_ref(cleaned_ref)
        resolved_id = parsed["value"] if parsed["kind"] in {"drive_id", "local_path"} else ""
        folder_url = parsed["folder_url"]
        cleaned_name = (name or "").strip() or Path(cleaned_ref.rstrip("/")).name or "Drive Sync"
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
        return self.kb.db.upsert_drive_watch(cfg)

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
        errors: list[dict[str, str]] = []
        auto_watch_ids: list[str] = []

        for watch in watches:
            now = utc_now()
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
            except Exception as exc:
                err_msg = str(exc)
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
                for it in self.kb.db.list_drive_sync_items(watch_id=watch.id, limit=10000)
            }
            seen_remote_ids: set[str] = set()
            watch_has_actionable = False

            for rf in remote_files:
                seen_remote_ids.add(rf.remote_file_id)
                prev = existing_items.get(rf.remote_file_id)
                fmt_label = _detect_format_label(rf.name, rf.export_extension, rf.mime_type)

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
                        sync_status=DriveItemStatus.PENDING_NEW.value,
                        discovered_at=now,
                        updated_at=now,
                    )
                    self.kb.db.upsert_drive_sync_item(item)
                    pending_new += 1
                    watch_has_actionable = True
                    continue

                if prev.sync_status in {
                    DriveItemStatus.QUEUED.value,
                    DriveItemStatus.PROCESSING.value,
                } and self._active_job_id is not None:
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
                                "updated_at": now,
                            }
                        )
                    )
                    unchanged += 1
                    continue

                doc_exists = bool(
                    prev.document_id and self.kb.db.get_document(prev.document_id) is not None
                )
                if not doc_exists:
                    next_status = (
                        DriveItemStatus.FAILED.value
                        if prev.sync_status == DriveItemStatus.FAILED.value
                        and rf.checksum == prev.remote_checksum
                        else DriveItemStatus.PENDING_NEW.value
                    )
                    if next_status == DriveItemStatus.PENDING_NEW.value:
                        pending_new += 1
                        watch_has_actionable = True
                    else:
                        unchanged += 1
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
                                "updated_at": now,
                            }
                        )
                    )
                    continue

                # Document exists in KB: check if remote checksum or modified_at changed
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

        return {
            "scanned_watches": len(watches),
            "total_discovered": total_discovered,
            "pending_new": pending_new,
            "pending_updated": pending_updated,
            "unchanged": unchanged,
            "missing_remote": missing_remote,
            "errors": errors,
            "auto_job": auto_job.model_dump(mode="json") if auto_job else None,
            "status_counts": self.get_status()["counts"],
        }

    # ------------------------------------------------------------------
    # Item Listing, Ignore / Unignore & Ontology Retraction
    # ------------------------------------------------------------------

    def list_items(
        self,
        *,
        watch_id: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int = 500,
    ) -> list[DriveSyncItem]:
        statuses: list[str] | None = None
        raw = (status or "").strip().lower()
        if raw and raw != "all":
            if raw == "pending":
                statuses = [
                    DriveItemStatus.PENDING_NEW.value,
                    DriveItemStatus.PENDING_UPDATED.value,
                ]
            elif raw == "active":
                statuses = [
                    DriveItemStatus.QUEUED.value,
                    DriveItemStatus.PROCESSING.value,
                ]
            else:
                statuses = [part.strip() for part in raw.split(",") if part.strip()]
        return self.kb.db.list_drive_sync_items(
            watch_id=watch_id,
            statuses=statuses,
            query=query,
            limit=limit,
        )

    def set_item_ignored(self, item_id: str, ignored: bool = True) -> DriveSyncItem | None:
        item = self.kb.db.get_drive_sync_item(item_id)
        if item is None:
            return None
        now = utc_now()
        if ignored:
            next_status = DriveItemStatus.IGNORED.value
        else:
            doc_exists = bool(
                item.document_id and self.kb.db.get_document(item.document_id) is not None
            )
            if not doc_exists:
                next_status = DriveItemStatus.PENDING_NEW.value
            elif (
                item.remote_checksum
                and item.last_processed_checksum
                and item.remote_checksum == item.last_processed_checksum
            ):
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
        with self._job_lock:
            if self._active_job_id is not None:
                active = self.kb.db.get_drive_sync_job(self._active_job_id)
                thread = self._active_thread
                if active is not None and active.status == "running":
                    if not wait:
                        return active
                else:
                    self._active_job_id = None
                    thread = None
            else:
                thread = None

        if thread is not None and wait:
            thread.join(timeout=300.0)

        with self._job_lock:
            if item_ids:
                targets: list[DriveSyncItem] = []
                seen_ids: set[str] = set()
                for raw_id in item_ids:
                    if not raw_id or raw_id in seen_ids:
                        continue
                    seen_ids.add(raw_id)
                    found = self.kb.db.get_drive_sync_item(raw_id)
                    if found is not None and (not watch_id or found.watch_id == watch_id):
                        targets.append(found)
            else:
                target_statuses = [DriveItemStatus.PENDING_NEW.value]
                if include_updated:
                    target_statuses.append(DriveItemStatus.PENDING_UPDATED.value)
                if retry_failed:
                    target_statuses.append(DriveItemStatus.FAILED.value)
                targets = self.kb.db.list_drive_sync_items(
                    watch_id=watch_id,
                    statuses=target_statuses,
                    limit=1000,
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
            self._active_job_id = job.id

            if wait:
                self._run_job(job.id, target_ids, access_token=access_token)
                return self.kb.db.get_drive_sync_job(job.id) or job

            worker = threading.Thread(
                target=self._run_job,
                args=(job.id, target_ids, access_token),
                name=f"doc-tor-drive-job-{job.id[:8]}",
                daemon=True,
            )
            self._active_thread = worker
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
                if self._active_job_id == job_id:
                    self._active_job_id = None
                    self._active_thread = None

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
        raw_counts = self.kb.db.count_drive_sync_items_by_status(watch_id=watch_id)
        pending_new = raw_counts.get(DriveItemStatus.PENDING_NEW.value, 0)
        pending_updated = raw_counts.get(DriveItemStatus.PENDING_UPDATED.value, 0)
        queued = raw_counts.get(DriveItemStatus.QUEUED.value, 0)
        processing = raw_counts.get(DriveItemStatus.PROCESSING.value, 0)
        processed = raw_counts.get(DriveItemStatus.PROCESSED.value, 0)
        failed = raw_counts.get(DriveItemStatus.FAILED.value, 0)
        ignored = raw_counts.get(DriveItemStatus.IGNORED.value, 0)
        missing_remote = raw_counts.get(DriveItemStatus.MISSING_REMOTE.value, 0)
        total = sum(raw_counts.values())

        recent_jobs = self.kb.db.list_drive_sync_jobs(watch_id=watch_id, limit=1)
        recent_job = recent_jobs[0].model_dump(mode="json") if recent_jobs else None
        active_job: dict[str, Any] | None = None
        with self._job_lock:
            if self._active_job_id:
                aj = self.kb.db.get_drive_sync_job(self._active_job_id)
                if aj is not None and aj.status == "running":
                    active_job = aj.model_dump(mode="json")

        return {
            "watches_count": len(watches),
            "enabled_watches_count": len(enabled_watches),
            "counts": {
                "pending_new": pending_new,
                "pending_updated": pending_updated,
                "pending_total": pending_new + pending_updated,
                "queued": queued,
                "processing": processing,
                "processed": processed,
                "failed": failed,
                "ignored": ignored,
                "missing_remote": missing_remote,
                "total": total,
            },
            "active_job": active_job,
            "recent_job": recent_job,
            "scheduler_running": bool(
                self._scheduler_thread is not None and self._scheduler_thread.is_alive()
            ),
            "ontology_revision": self.kb.graph_store.get_ontology_revision(),
        }

    # ------------------------------------------------------------------
    # Background Scheduled Polling Daemon
    # ------------------------------------------------------------------

    def start_background_scheduler(self, *, tick_seconds: float = 2.0) -> None:
        """Start daemon watcher polling enabled `scheduled_background` Drive directories."""
        if not self.kb.settings.drive_auto_poll_enabled:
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
        with self._job_lock:
            sched = self._scheduler_thread
            self._scheduler_thread = None
            active = self._active_thread
            if self._active_job_id:
                self._cancelled_jobs.add(self._active_job_id)
        if sched is not None and sched.is_alive():
            sched.join(timeout=timeout)
        if active is not None and active.is_alive():
            active.join(timeout=timeout)

    def _scheduler_loop(self, tick_seconds: float) -> None:
        while not self._scheduler_stop.wait(tick_seconds):
            try:
                with self._job_lock:
                    if self._active_job_id is not None:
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
            name=(folder_name or "doc-tor-storage").strip(),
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

    def setup_user_storage(
        self,
        *,
        access_token: str,
        mode: str = "create",
        folder_name: str = "doc-tor-storage",
        folder_ref: str = "",
        auto_process_mode: str = "manual_confirm",
    ) -> dict[str, Any]:
        """First-time setup or switch of user's persistent Google Drive storage folder."""
        clean_mode = (mode or "create").strip().lower()
        if clean_mode not in {"create", "bind"}:
            raise ValueError("mode must be 'create' or 'bind'.")

        with self._rest_provider_for_token(access_token) as prov:
            quota_info: dict[str, Any] | None = None
            try:
                quota_info = prov.get_about()
            except DriveSyncError:
                quota_info = None

            if clean_mode == "create":
                folder = prov.ensure_root_folder(folder_name or "doc-tor-storage")
                folder_id = folder["folder_id"]
                resolved_name = folder["folder_name"]
                folder_url = folder["folder_url"]
                created = bool(folder["created"])
                _, _, files = prov.list_files(folder_id, include_subfolders=True)
                sample_count = len(files)
            else:
                cleaned_ref = (folder_ref or "").strip()
                if not cleaned_ref:
                    raise ValueError("folder_ref must not be empty when mode='bind'.")
                conn = prov.check_connection(cleaned_ref, raise_on_error=True)
                folder_id = str(conn["resolved_folder_id"])
                resolved_name = str(conn["folder_name"] or folder_id)
                folder_url = str(
                    conn["folder_url"] or f"https://drive.google.com/drive/folders/{folder_id}"
                )
                created = False
                sample_count = int(conn.get("sample_file_count") or 0)

            try:
                self.manifest_manager.ensure_protocol_doc(
                    prov,
                    folder_id,
                    folder_name=resolved_name,
                )
            except Exception as exc:
                logger.warning(
                    "Best-effort sync of %s during storage setup failed for folder '%s': %s",
                    AGENT_PROTOCOL_FILENAME,
                    folder_id,
                    exc,
                )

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
        """List files stored in user's Google Drive folder and map indexed KB documents."""
        clean_id = (folder_id or "").strip()
        if not clean_id:
            raise ValueError("folder_id must not be empty.")
        with self._rest_provider_for_token(access_token) as prov:
            resolved_id, folder_url, remote_files = prov.list_files(
                clean_id,
                include_subfolders=True,
            )

        doc_by_drive_id: dict[str, str] = {}
        for doc in self.kb.db.list_documents():
            did = str(doc.metadata.get("drive_file_id") or "").strip()
            if did:
                doc_by_drive_id[did] = doc.id

        files_out: list[dict[str, Any]] = []
        for rf in remote_files:
            files_out.append(
                {
                    **rf.model_dump(mode="json"),
                    "indexed_document_id": doc_by_drive_id.get(rf.remote_file_id),
                }
            )
        return {
            "folder_id": resolved_id,
            "folder_url": folder_url,
            "total": len(files_out),
            "indexed_count": sum(1 for f in files_out if f["indexed_document_id"]),
            "files": files_out,
        }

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
    ) -> tuple[DriveRemoteFile, DriveWatchConfig]:
        """Upload raw file bytes directly into user's bound Google Drive folder via REST API v3."""
        clean_id = (folder_id or "").strip()
        if not clean_id:
            raise ValueError("folder_id must not be empty.")
        watch = self.ensure_watch_for_folder(
            clean_id,
            folder_name=folder_name,
            folder_url=folder_url,
        )
        with self._rest_provider_for_token(access_token) as prov:
            remote = prov.upload_file(clean_id, filename, data, rel_subdir=rel_subdir)
        return remote, watch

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
            document_id=document_id,
            last_processed_checksum=remote.checksum,
            last_processed_modified_at=remote.modified_at,
            last_processed_at=now,
            extracted_summary=summary,
            discovered_at=now,
            updated_at=now,
        )
        return self.kb.db.upsert_drive_sync_item(item)

    def sync_user_storage(
        self,
        *,
        access_token: str,
        folder_id: str,
        folder_name: str = "",
        folder_url: str = "",
        auto_process: bool = True,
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
    # Offline Agent LinkML Handoff Queue (Flat Drive Root Manifest)
    # ------------------------------------------------------------------

    def _has_configured_drive_credentials(self) -> bool:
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
        token = (access_token or "").strip() or None
        if (
            watch.provider == DriveProviderKind.DRIVE_API.value
            and token
            and self._resolve_provider is resolve_drive_provider
        ):
            return self._rest_provider_for_token(token)
        return self._provider_for(watch.provider, watch.folder_ref, access_token=token)

    @staticmethod
    def _close_provider(prov: DriveFolderProvider) -> None:
        close_fn = getattr(prov, "close", None)
        if callable(close_fn):
            close_fn()

    def _resolve_manifest_context(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
    ) -> tuple[DriveFolderProvider, str, str]:
        """Resolve (provider, folder_ref_or_id, folder_name) for flat Drive manifest operations."""
        clean_token = (access_token or "").strip() or None
        clean_folder_id = (folder_id or "").strip()
        clean_folder_name = (folder_name or "").strip()
        clean_watch_id = (watch_id or "").strip()

        if clean_watch_id:
            watch = self.kb.db.get_drive_watch(clean_watch_id)
            if watch is None:
                raise ValueError(f"Drive watch '{clean_watch_id}' not found.")
            prov = self._provider_for_watch(watch, access_token=clean_token)
            resolved_ref = watch.resolved_folder_id or watch.folder_ref
            return prov, resolved_ref, clean_folder_name or watch.name

        if clean_token and clean_folder_id:
            prov = self._rest_provider_for_token(clean_token)
            return prov, clean_folder_id, clean_folder_name or clean_folder_id

        enabled_watches = self.kb.db.list_drive_watches(enabled_only=True)
        matched_watch: DriveWatchConfig | None = None
        if clean_folder_id:
            for watch in enabled_watches:
                if (
                    watch.resolved_folder_id == clean_folder_id
                    or watch.folder_ref.strip() == clean_folder_id
                ):
                    matched_watch = watch
                    break

        if matched_watch is None and enabled_watches:
            local_watches = [
                w
                for w in enabled_watches
                if w.provider == DriveProviderKind.LOCAL_MIRROR.value
                or parse_drive_folder_ref(w.folder_ref).get("kind") == "local_path"
            ]
            if local_watches:
                matched_watch = local_watches[0]
            elif clean_token or self._has_configured_drive_credentials():
                matched_watch = enabled_watches[0]

        if matched_watch is not None:
            prov = self._provider_for_watch(matched_watch, access_token=clean_token)
            resolved_ref = matched_watch.resolved_folder_id or matched_watch.folder_ref
            return prov, resolved_ref, clean_folder_name or matched_watch.name

        raise DriveSyncError(
            "Missing Google Drive OAuth token/folder_id or watch_id "
            "(缺少 Google Drive 访问令牌、目录 ID 或已启用的同步目录配置，"
            "请先登录并绑定 Google Drive 目录)."
        )

    def enqueue_agent_document(
        self,
        *,
        doc_id: str,
        title: str,
        markdown: str,
        source_type: str = "document",
        source_url: str = "",
        content_hash: str = "",
        tags: list[str] | None = None,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
        ensure_protocol: bool = True,
    ) -> dict[str, Any]:
        """Write ``<doc_id>.md`` to the flat Drive root and enqueue it as pending for Agents."""
        prov, resolved_folder_id, resolved_folder_name = self._resolve_manifest_context(
            access_token=access_token,
            folder_id=folder_id,
            folder_name=folder_name,
            watch_id=watch_id,
        )
        try:
            res = self.manifest_manager.enqueue_source_document(
                prov,
                resolved_folder_id,
                doc_id=doc_id,
                title=title,
                markdown=markdown,
                source_type=source_type,
                source_url=source_url,
                content_hash=content_hash,
                tags=tags,
                folder_name=resolved_folder_name,
                ensure_protocol=ensure_protocol,
            )
            return {
                **res,
                "folder_id": resolved_folder_id,
                "folder_name": resolved_folder_name,
            }
        finally:
            self._close_provider(prov)

    def get_agent_manifest(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
    ) -> dict[str, Any]:
        """Read ``manifest.json`` and ``AGENT_PROTOCOL.md`` status from the flat Drive root."""
        prov, resolved_folder_id, resolved_folder_name = self._resolve_manifest_context(
            access_token=access_token,
            folder_id=folder_id,
            folder_name=folder_name,
            watch_id=watch_id,
        )
        try:
            manifest, manifest_meta = self.manifest_manager.read_manifest(
                prov, resolved_folder_id
            )
            protocol_meta = prov.find_root_file(resolved_folder_id, AGENT_PROTOCOL_FILENAME)
            return {
                "folder_id": resolved_folder_id,
                "folder_name": resolved_folder_name,
                "manifest_exists": manifest_meta is not None,
                "protocol_exists": protocol_meta is not None,
                "version": manifest.version,
                "updated_at": manifest.updated_at,
                "counts": manifest.counts(),
                "items": [
                    item.model_dump(mode="json", by_alias=True)
                    for item in manifest.items
                ],
            }
        finally:
            self._close_provider(prov)

    def sync_agent_protocol(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
    ) -> dict[str, Any]:
        """Ensure ``AGENT_PROTOCOL.md`` exists and matches the current protocol spec in Drive."""
        prov, resolved_folder_id, resolved_folder_name = self._resolve_manifest_context(
            access_token=access_token,
            folder_id=folder_id,
            folder_name=folder_name,
            watch_id=watch_id,
        )
        try:
            res = self.manifest_manager.ensure_protocol_doc(
                prov,
                resolved_folder_id,
                folder_name=resolved_folder_name,
            )
            return {
                "ok": True,
                "filename": AGENT_PROTOCOL_FILENAME,
                "folder_id": resolved_folder_id,
                "unchanged": bool(res.get("unchanged", False)),
                "file_id": str(res.get("file_id") or ""),
                "web_view_link": str(res.get("web_view_link") or ""),
            }
        finally:
            self._close_provider(prov)

    def import_agent_linkml_results(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        folder_name: str = "",
        watch_id: str | None = None,
        doc_ids: list[str] | None = None,
        force_reimport: bool = False,
    ) -> dict[str, Any]:
        """Scan ``manifest.json`` for completed LinkML outputs and import them into the KB."""
        prov, resolved_folder_id, _ = self._resolve_manifest_context(
            access_token=access_token,
            folder_id=folder_id,
            folder_name=folder_name,
            watch_id=watch_id,
        )
        try:
            summary = self.manifest_manager.scan_and_import_completed(
                prov,
                resolved_folder_id,
                import_fn=self.kb.import_linkml_package,
                doc_ids=doc_ids,
                force_reimport=force_reimport,
            )
            enriched_results: list[dict[str, Any]] = []
            for entry in summary["results"]:
                item_out = dict(entry)
                imp_res = entry.get("import_result")
                if isinstance(imp_res, dict):
                    for key in (
                        "entities_upserted",
                        "links_upserted",
                        "rules_upserted",
                        "constraints_upserted",
                        "domains",
                        "validation_warnings",
                        "document_restored",
                    ):
                        if key in imp_res:
                            item_out.setdefault(key, imp_res[key])
                enriched_results.append(item_out)
            return {
                "folder_id": resolved_folder_id,
                "scanned": int(summary["scanned"]),
                "eligible": int(summary["eligible"]),
                "imported_count": int(summary["imported_count"]),
                "failed_count": int(summary["failed_count"]),
                "skipped_count": int(summary["skipped_count"]),
                "results": enriched_results,
                "counts": summary["counts"],
            }
        finally:
            self._close_provider(prov)

