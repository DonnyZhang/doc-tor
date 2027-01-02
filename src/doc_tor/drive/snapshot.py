"""Google Drive 隐藏目录（.doc-tor-system/）SQLite gzip 快照备份与恢复服务。"""

from __future__ import annotations

import contextlib
import json
import logging
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import TYPE_CHECKING, Any

from doc_tor.drive.oauth import DriveOAuthManager, has_server_drive_credentials
from doc_tor.storage.drive_providers import (
    DriveAuthError,
    GoogleDriveRestProvider,
    is_local_mirror_target,
    resolve_drive_provider,
)
from doc_tor.storage.gdrive import DriveSyncError

if TYPE_CHECKING:
    from doc_tor.pipeline import KnowledgeBase

logger = logging.getLogger("uvicorn.error")

SNAPSHOT_HIDDEN_DIR = ".doc-tor-system"
SNAPSHOT_META_SUFFIX = ".meta.json"
DEFAULT_SNAPSHOT_FILENAME = ".doc-tor-snapshot.db.gz"
_DEFAULT_WIKI_SLUGS: frozenset[str] = frozenset({"index", "schema", "log"})

SnapshotProviderFactory = Callable[[str | None, str], Any]


class SnapshotConfigurationError(ValueError):
    """快照备份或恢复缺少必要的 Google Drive 目录或凭据配置。"""


def _validate_snapshot_filename(raw: str) -> str:
    cleaned = (raw or "").strip() or DEFAULT_SNAPSHOT_FILENAME
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned:
        raise ValueError(f"非法快照文件名：{raw!r}")
    return cleaned


class DriveSnapshotService:
    """依托用户 Google Drive 隐藏目录管理 `.doc-tor-snapshot.db.gz` 快照。"""

    def __init__(
        self,
        kb: KnowledgeBase,
        *,
        provider_factory: SnapshotProviderFactory | None = None,
    ) -> None:
        self.kb = kb
        self._provider_factory = provider_factory
        self._lock = threading.RLock()
        self.last_backup: dict[str, Any] | None = None
        self.last_restore: dict[str, Any] | None = None
        self.last_error: str = ""

    @property
    def enabled(self) -> bool:
        return bool(
            getattr(
                self.kb.settings,
                "effective_drive_snapshot_enabled",
                False,
            )
        )

    @property
    def filename(self) -> str:
        raw = str(
            getattr(self.kb.settings, "drive_snapshot_filename", DEFAULT_SNAPSHOT_FILENAME)
            or DEFAULT_SNAPSHOT_FILENAME
        )
        return _validate_snapshot_filename(raw)

    @property
    def meta_filename(self) -> str:
        return f"{self.filename}{SNAPSHOT_META_SUFFIX}"

    def _resolve_folder_ref(self, explicit_folder_id: str | None = None) -> str:
        cleaned = (explicit_folder_id or "").strip()
        if cleaned:
            return cleaned
        settings_ref = (getattr(self.kb.settings, "drive_folder_ref", None) or "").strip()
        if settings_ref and not is_local_mirror_target(
            getattr(self.kb.settings, "drive_provider", None), settings_ref
        ):
            return settings_ref
        for watch in self.kb.db.list_drive_watches(enabled_only=True):
            if is_local_mirror_target(watch.provider, watch.folder_ref):
                continue
            target = (watch.resolved_folder_id or watch.folder_ref or "").strip()
            if target:
                return target
        return ""

    def has_configured_folder(self, explicit_folder_id: str | None = None) -> bool:
        return bool(self._resolve_folder_ref(explicit_folder_id))

    def has_server_credentials(self) -> bool:
        settings = self.kb.settings
        if getattr(settings, "effective_drive_server_oauth_enabled", True):
            DriveOAuthManager(settings.data_dir).apply_to_settings(settings)
        return has_server_drive_credentials(settings)

    def _can_run_auto_lifecycle(self) -> bool:
        return (
            self.enabled
            and (self._provider_factory is not None or self.has_server_credentials())
            and self.has_configured_folder()
        )

    def _open_provider(
        self,
        *,
        access_token: str | None,
        folder_ref: str,
    ) -> tuple[Any, bool]:
        """构建 Drive Provider（透传端侧短期令牌时严禁写入磁盘或修改 settings）。"""
        clean_token = (access_token or "").strip() or None
        if self._provider_factory is not None:
            return self._provider_factory(clean_token, folder_ref), True
        if clean_token:
            return GoogleDriveRestProvider(access_token=clean_token), True
        if not self.has_server_credentials():
            raise DriveAuthError(
                "缺少 Google Drive 凭据：请透传 X-DocTor-Drive-Token 或配置服务端 Drive 凭据。"
            )
        prov = resolve_drive_provider(
            "drive_api",
            self.kb.settings,
            folder_ref=folder_ref,
        )
        return prov, True

    @staticmethod
    def _close_provider(prov: Any, should_close: bool) -> None:
        if should_close and hasattr(prov, "close"):
            with contextlib.suppress(Exception):
                prov.close()

    def _require_folder_ref(self, explicit_folder_id: str | None = None) -> str:
        folder_ref = self._resolve_folder_ref(explicit_folder_id)
        if not folder_ref:
            raise SnapshotConfigurationError(
                "尚未配置 Google Drive 快照目录，请传入 X-DocTor-Drive-Folder-Id 或设置 "
                "DOC_TOR_DRIVE_FOLDER_REF。"
            )
        return folder_ref

    def is_database_empty(self) -> bool:
        """判定当前本地数据库是否为空库（用于云端冷启动自动恢复判断）。"""
        with self.kb.db.lock:
            for table in (
                "documents",
                "entities",
                "conversations",
                "mcp_oauth_revoked_tokens",
            ):
                row = self.kb.db.conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
                if row and int(row["cnt"]) > 0:
                    return False
            seeded_only = self.kb.db.get_meta("wiki_seeded_from_fs_only") == "1"
            if not seeded_only:
                wiki_rows = self.kb.db.conn.execute("SELECT slug FROM wiki_pages").fetchall()
                for row in wiki_rows:
                    slug = str(row["slug"]).removesuffix(".md").strip("/")
                    if slug not in _DEFAULT_WIKI_SLUGS:
                        return False
        return True

    def _read_remote_meta(self, prov: Any, folder_ref: str) -> dict[str, Any] | None:
        found = prov.read_file_in_subdir(folder_ref, SNAPSHOT_HIDDEN_DIR, self.meta_filename)
        if found is None:
            return None
        raw_bytes, _ = found
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def status(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        check_remote: bool = True,
    ) -> dict[str, Any]:
        """返回快照功能状态、最近备份/恢复信息以及可选的远端快照探测结果。"""
        folder_ref = self._resolve_folder_ref(folder_id)
        has_token = bool((access_token or "").strip())
        has_server_creds = self.has_server_credentials()
        base: dict[str, Any] = {
            "enabled": self.enabled,
            "hidden_dir": SNAPSHOT_HIDDEN_DIR,
            "filename": self.filename,
            "folder_configured": bool(folder_ref),
            "folder_ref": folder_ref if folder_ref else "",
            "has_server_credentials": has_server_creds,
            "has_request_token": has_token,
            "remote_exists": None,
            "remote_file": None,
            "remote_meta": None,
            "last_backup": self.last_backup,
            "last_restore": self.last_restore,
            "last_error": self.last_error,
        }
        if not check_remote or not folder_ref:
            return base
        if not has_token and not has_server_creds and self._provider_factory is None:
            return base

        prov, should_close = self._open_provider(access_token=access_token, folder_ref=folder_ref)
        try:
            file_meta = prov.find_file_in_subdir(folder_ref, SNAPSHOT_HIDDEN_DIR, self.filename)
            if file_meta is None:
                base["remote_exists"] = False
                return base
            base["remote_exists"] = True
            base["remote_file"] = {
                "file_id": str(file_meta.get("file_id") or ""),
                "name": str(file_meta.get("name") or self.filename),
                "size": file_meta.get("size"),
                "modified_time": str(file_meta.get("modified_time") or ""),
                "web_view_link": str(file_meta.get("web_view_link") or ""),
            }
            base["remote_meta"] = self._read_remote_meta(prov, folder_ref)
            return base
        finally:
            self._close_provider(prov, should_close)

    def backup(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
    ) -> dict[str, Any]:
        """执行 SQLite 在线 gzip 备份并上传至 Google Drive `.doc-tor-system/` 隐藏目录。"""
        folder_ref = self._require_folder_ref(folder_id)
        prov, should_close = self._open_provider(access_token=access_token, folder_ref=folder_ref)
        try:
            with self._lock, tempfile.TemporaryDirectory(prefix="doc-tor-snapshot-bak-") as tmp_dir:
                gz_path = Path(tmp_dir) / self.filename
                info = self.kb.db.backup_to_gzip(gz_path)
                gz_bytes = gz_path.read_bytes()

                uploaded = prov.upload_file(
                    folder_ref,
                    self.filename,
                    gz_bytes,
                    rel_subdir=SNAPSHOT_HIDDEN_DIR,
                    overwrite_existing=True,
                )
                meta_payload = {
                    "filename": self.filename,
                    "hidden_dir": SNAPSHOT_HIDDEN_DIR,
                    "sha256": info["sha256"],
                    "size_bytes": info["size_bytes"],
                    "schema_version": info["schema_version"],
                    "created_at": info["created_at"],
                    "remote_file_id": uploaded.remote_file_id,
                }
                prov.upload_file(
                    folder_ref,
                    self.meta_filename,
                    json.dumps(meta_payload, ensure_ascii=False, indent=2).encode("utf-8"),
                    rel_subdir=SNAPSHOT_HIDDEN_DIR,
                    overwrite_existing=True,
                )
                result = {
                    **meta_payload,
                    "modified_at": uploaded.modified_at,
                    "web_view_link": uploaded.web_view_link,
                }
                self.last_backup = result
                self.last_error = ""
                return result
        except Exception as exc:
            self.last_error = str(exc)
            raise
        finally:
            self._close_provider(prov, should_close)

    def restore(
        self,
        *,
        access_token: str | None = None,
        folder_id: str | None = None,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        """从 Google Drive 隐藏目录下载快照，校验并原子替换恢复当前 SQLite 数据库。"""
        folder_ref = self._require_folder_ref(folder_id)
        prov, should_close = self._open_provider(access_token=access_token, folder_ref=folder_ref)
        try:
            with self._lock:
                downloaded = prov.read_file_in_subdir(
                    folder_ref, SNAPSHOT_HIDDEN_DIR, self.filename
                )
                if downloaded is None:
                    raise FileNotFoundError(
                        f"远端隐藏目录 {SNAPSHOT_HIDDEN_DIR}/ 中未找到快照文件 {self.filename}。"
                    )
                gz_bytes, file_meta = downloaded
                remote_meta = self._read_remote_meta(prov, folder_ref)
                effective_sha256 = (expected_sha256 or "").strip() or (
                    str(remote_meta.get("sha256") or "").strip() if remote_meta else ""
                )
                with tempfile.TemporaryDirectory(prefix="doc-tor-snapshot-res-") as tmp_dir:
                    gz_path = Path(tmp_dir) / self.filename
                    gz_path.write_bytes(gz_bytes)
                    restored = self.kb.db.restore_from_gzip(
                        gz_path,
                        expected_sha256=effective_sha256 or None,
                    )
                self.kb.invalidate_runtime_caches()
                recovered = self.kb.drive.recover_stale_jobs()
                self.kb.last_stale_recovery = dict(recovered)
                self.kb.wiki_store.ensure_initialized()
                result = {
                    "filename": self.filename,
                    "hidden_dir": SNAPSHOT_HIDDEN_DIR,
                    "remote_file_id": str(file_meta.get("file_id") or ""),
                    "sha256": restored["sha256"],
                    "size_bytes": restored["size_bytes"],
                    "source_schema_version": restored["source_schema_version"],
                    "schema_version": restored["schema_version"],
                    "restored_at": restored["restored_at"],
                    "recovered_stale": recovered,
                }
                self.last_restore = result
                self.last_error = ""
                return result
        except Exception as exc:
            self.last_error = str(exc)
            raise
        finally:
            self._close_provider(prov, should_close)

    def _run_with_timeout(
        self,
        func: Callable[[], dict[str, Any]],
        *,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="doc-tor-snapshot")
        future = executor.submit(func)
        try:
            return future.result(timeout=max(0.1, float(timeout_seconds)))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def restore_on_startup(self, *, timeout_seconds: float = 10.0) -> dict[str, Any] | None:
        """云端启动且空库时自动尝试从 Drive 恢复快照；任何失败仅记告警日志不阻断启动。"""
        if not self._can_run_auto_lifecycle():
            return None
        if not self.is_database_empty():
            return None
        try:
            return self._run_with_timeout(self.restore, timeout_seconds=timeout_seconds)
        except FileNotFoundError:
            logger.info(
                "drive_snapshot_startup_skip: remote snapshot '%s/%s' not found.",
                SNAPSHOT_HIDDEN_DIR,
                self.filename,
            )
            return None
        except FutureTimeoutError:
            self.last_error = f"启动自动恢复快照超时（{timeout_seconds}s）。"
            logger.warning("drive_snapshot_startup_timeout timeout=%.1fs", timeout_seconds)
            return None
        except (DriveSyncError, ValueError, OSError) as exc:
            self.last_error = str(exc)
            logger.warning("drive_snapshot_startup_failed: %s", exc)
            return None
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("drive_snapshot_startup_error: %s", exc)
            return None

    def backup_on_shutdown(self, *, timeout_seconds: float = 5.0) -> dict[str, Any] | None:
        """停机前限时优雅备份至 Drive；任何失败仅记告警日志绝不阻断退出。"""
        if not self._can_run_auto_lifecycle():
            return None
        try:
            return self._run_with_timeout(self.backup, timeout_seconds=timeout_seconds)
        except FutureTimeoutError:
            self.last_error = f"停机自动备份快照超时（{timeout_seconds}s）。"
            logger.warning("drive_snapshot_shutdown_timeout timeout=%.1fs", timeout_seconds)
            return None
        except (DriveSyncError, ValueError, OSError) as exc:
            self.last_error = str(exc)
            logger.warning("drive_snapshot_shutdown_failed: %s", exc)
            return None
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("drive_snapshot_shutdown_error: %s", exc)
            return None
