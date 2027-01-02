"""GitHub Issue #39 零新增云存储 Cloud Run 可靠性加固离线正负向回归测试。"""

from __future__ import annotations

import gzip
import hashlib
import io
import sqlite3
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.drive.oauth import DriveOAuthManager, DriveServerOAuthDisabledError
from doc_tor.drive.snapshot import (
    SNAPSHOT_HIDDEN_DIR,
    DriveSnapshotService,
)
from doc_tor.mcp.oauth import BoundedSessionRegistry, MCPOAuthServer
from doc_tor.models.document import utc_now
from doc_tor.models.drive import DriveRemoteFile, DriveSyncItem, DriveSyncJob, DriveWatchConfig
from doc_tor.models.retrieval import RAGResponse
from doc_tor.models.wiki import WikiPage, WikiPageType
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.database import SCHEMA_VERSION, Database
from doc_tor.storage.drive_providers import GoogleDriveRestProvider
from doc_tor.wiki.store import WikiStore

DEMO_API_TOKEN = "demo-api-token-issue39"
DEMO_ADMIN_TOKEN = "demo-mcp-admin-token-issue39"
DEMO_SIGNING_KEY = "demo-mcp-signing-key-issue39"
DEMO_CLIENT_ID = "demo-mcp-client"
DEMO_CLIENT_SECRET = "demo-mcp-secret-issue39"
DEMO_DRIVE_TOKEN = "demo-ephemeral-drive-token-issue39"
DEMO_FOLDER_ID = "demoFolderIdIssue390000"
DEMO_REDIRECT_URI = "https://oauth-redirect.googleusercontent.com/r/demo-issue39"


class _FakeDriveProvider:
    """全离线内存假 Google Drive 提供器，模拟 `.doc-tor-system/` 隐藏目录读写。"""

    def __init__(self) -> None:
        self.files: dict[tuple[str, str, str], tuple[bytes, dict[str, Any]]] = {}
        self.calls: list[str] = []
        self._counter = 0

    def close(self) -> None:
        return None

    def upload_file(
        self,
        folder_ref: str,
        filename: str,
        data: bytes,
        *,
        rel_subdir: str = "",
        overwrite_existing: bool = True,
    ) -> DriveRemoteFile:
        self.calls.append(f"upload:{rel_subdir}/{filename}")
        key = (folder_ref, rel_subdir, filename)
        if not overwrite_existing or key not in self.files:
            self._counter += 1
            fid = f"fake-file-{self._counter}"
        else:
            fid = str(self.files[key][1]["file_id"])
        modified = datetime.now(UTC).isoformat()
        meta = {
            "file_id": fid,
            "name": filename,
            "size": len(data),
            "modified_time": modified,
            "head_revision_id": f"rev-{self._counter}",
            "version": str(self._counter),
            "web_view_link": f"https://drive.google.com/file/d/{fid}/view",
            "mime_type": "application/octet-stream",
        }
        self.files[key] = (bytes(data), meta)
        return DriveRemoteFile(
            remote_file_id=fid,
            name=filename,
            rel_path=f"{rel_subdir}/{filename}" if rel_subdir else filename,
            size_bytes=len(data),
            modified_at=modified,
            web_view_link=meta["web_view_link"],
        )

    def find_file_in_subdir(
        self,
        folder_ref: str,
        rel_subdir: str,
        filename: str,
    ) -> dict[str, Any] | None:
        self.calls.append(f"find:{rel_subdir}/{filename}")
        entry = self.files.get((folder_ref, rel_subdir, filename))
        return dict(entry[1]) if entry is not None else None

    def read_file_in_subdir(
        self,
        folder_ref: str,
        rel_subdir: str,
        filename: str,
    ) -> tuple[bytes, dict[str, Any]] | None:
        self.calls.append(f"read:{rel_subdir}/{filename}")
        entry = self.files.get((folder_ref, rel_subdir, filename))
        if entry is None:
            return None
        return entry[0], dict(entry[1])


def _issue_signed_tokens(
    client: TestClient,
    *,
    client_id: str = DEMO_CLIENT_ID,
    client_secret: str = DEMO_CLIENT_SECRET,
) -> tuple[str, str]:
    approved = client.post(
        "/oauth/authorize",
        data={
            "client_id": client_id,
            "redirect_uri": DEMO_REDIRECT_URI,
            "state": "demo-state",
            "decision": "approve",
            "admin_token": DEMO_ADMIN_TOKEN,
        },
        follow_redirects=False,
    )
    assert approved.status_code == 302
    location = approved.headers["location"]
    code = location.split("code=", 1)[1].split("&", 1)[0]
    tok = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": DEMO_REDIRECT_URI,
        },
    )
    assert tok.status_code == 200
    body = tok.json()
    return body["access_token"], body["refresh_token"]


def _create_v13_db(db_path: Path) -> None:
    """创建一个真实的 v13 基线 SQLite 数据库用于测试幂等迁移至 v14。"""
    db = Database(db_path)
    try:
        db.initialize()
        with db.lock, db.conn:
            db.conn.execute("DROP TABLE IF EXISTS mcp_oauth_revoked_tokens")
            db.conn.execute("DROP TABLE IF EXISTS wiki_pages")
            db.conn.execute("PRAGMA user_version = 13;")
        assert db.schema_version() == 13
    finally:
        db.close()


def test_config_effective_modes_local_vs_cloud_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    local_cfg = Settings()
    assert local_cfg.effective_deployment_mode == "local"
    assert local_cfg.effective_mcp_oauth_dcr_enabled is True
    assert local_cfg.effective_drive_server_oauth_enabled is True
    assert local_cfg.effective_drive_auto_poll_enabled is True
    assert local_cfg.effective_wiki_storage == "filesystem"
    assert local_cfg.effective_drive_snapshot_enabled is False

    # 显式 cloud_run 模式下所有默认安全开关自动收敛
    cloud_cfg = Settings(deployment_mode="cloud_run")
    assert cloud_cfg.effective_deployment_mode == "cloud_run"
    assert cloud_cfg.effective_mcp_oauth_dcr_enabled is False
    assert cloud_cfg.effective_drive_server_oauth_enabled is False
    assert cloud_cfg.effective_drive_auto_poll_enabled is False
    assert cloud_cfg.effective_wiki_storage == "sqlite"
    assert cloud_cfg.effective_drive_snapshot_enabled is True

    # auto 模式依据 K_SERVICE 环境变量自动判定
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    auto_cloud = Settings()
    assert auto_cloud.effective_deployment_mode == "cloud_run"
    assert auto_cloud.effective_mcp_oauth_dcr_enabled is False
    assert auto_cloud.effective_drive_auto_poll_enabled is False
    # 显式开启 drive_auto_poll_enabled 时尊重用户设置
    explicit_poll = Settings(drive_auto_poll_enabled=True)
    assert explicit_poll.effective_drive_auto_poll_enabled is True
    # 非法快照文件名应被拒绝
    with pytest.raises(ValueError):
        Settings(drive_snapshot_filename="../evil.db.gz")


def test_schema_v13_to_v14_idempotent_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v13.db"
    _create_v13_db(db_path)

    db = Database(db_path)
    try:
        db.initialize()
        assert db.schema_version() == SCHEMA_VERSION == 14
        # 重复执行 initialize 必须保持完全幂等
        db.initialize()
        assert db.schema_version() == 14
        tables = {
            str(r["name"])
            for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        indexes = {
            str(r["name"])
            for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        assert "mcp_oauth_revoked_tokens" in tables
        assert "wiki_pages" in tables
        assert "idx_mcp_oauth_revoked_expires" in indexes
        assert "idx_wiki_pages_category" in indexes

        # 验证吊销表自动清理过期记录与有效记录保留
        db.revoke_mcp_oauth_token("expired_hash", expires_at=100.0, revoked_at=50.0)
        db.revoke_mcp_oauth_token("active_hash", expires_at=9999999999.0, revoked_at=100.0)
        pruned = db.prune_expired_mcp_oauth_revoked_tokens(now=200.0)
        assert pruned == 1
        assert db.is_mcp_oauth_token_revoked("expired_hash", now=200.0) is False
        assert db.is_mcp_oauth_token_revoked("active_hash", now=200.0) is True
    finally:
        db.close()


def test_revoked_and_rotated_tokens_survive_oauth_json_deletion_via_gzip_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    dir_a = tmp_path / "instance_a"
    dir_b = tmp_path / "instance_b"
    snap_path = tmp_path / "snapshot.db.gz"
    secret_hash = hashlib.sha256(DEMO_CLIENT_SECRET.encode("utf-8")).hexdigest()

    settings_a = Settings(
        data_dir=dir_a,
        api_token=DEMO_API_TOKEN,
        mcp_oauth_enabled=True,
        mcp_oauth_admin_token=DEMO_ADMIN_TOKEN,
        mcp_oauth_signing_key=DEMO_SIGNING_KEY,
        mcp_oauth_client_id=DEMO_CLIENT_ID,
        mcp_oauth_client_secret_sha256=secret_hash,
    )
    with TestClient(create_app(settings_a)) as client_a:
        revoked_access, rotated_refresh = _issue_signed_tokens(client_a)
        # 1. 主动吊销访问令牌
        rev_resp = client_a.post("/oauth/revoke", data={"token": revoked_access})
        assert rev_resp.status_code == 200
        # 2. 刷新令牌轮换：旧 refresh 失效，签发新 access/refresh
        rot_resp = client_a.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rotated_refresh,
                "client_id": DEMO_CLIENT_ID,
                "client_secret": DEMO_CLIENT_SECRET,
            },
        )
        assert rot_resp.status_code == 200
        active_access = rot_resp.json()["access_token"]
        active_refresh = rot_resp.json()["refresh_token"]

        # 导出 gzip 快照并验证元数据
        backup_meta = client_a.app.state.kb.db.backup_to_gzip(snap_path)
        assert backup_meta["schema_version"] == 14
        assert backup_meta["size_bytes"] > 0
        assert len(backup_meta["sha256"]) == 64

        # 模拟容器重启并彻底删除本地 mcp_oauth.json
        oauth_json = dir_a / "mcp_oauth.json"
        if oauth_json.exists():
            oauth_json.unlink()

    # 新建完全空白实例 dir_b，无 mcp_oauth.json，从 gzip 快照恢复
    settings_b = Settings(
        data_dir=dir_b,
        api_token=DEMO_API_TOKEN,
        mcp_oauth_enabled=True,
        mcp_oauth_admin_token=DEMO_ADMIN_TOKEN,
        mcp_oauth_signing_key=DEMO_SIGNING_KEY,
        mcp_oauth_client_id=DEMO_CLIENT_ID,
        mcp_oauth_client_secret_sha256=secret_hash,
    )
    with TestClient(create_app(settings_b)) as client_b:
        assert not (dir_b / "mcp_oauth.json").exists()
        restored = client_b.app.state.kb.db.restore_from_gzip(
            snap_path,
            expected_sha256=backup_meta["sha256"],
        )
        assert restored["sha256"] == backup_meta["sha256"]

        # 已吊销访问令牌仍须返回 401
        r_revoked = client_b.post(
            "/mcp",
            headers={"Authorization": f"Bearer {revoked_access}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert r_revoked.status_code == 401

        # 已轮换旧刷新令牌仍须被拒绝（invalid_grant）
        r_old_refresh = client_b.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rotated_refresh,
                "client_id": DEMO_CLIENT_ID,
                "client_secret": DEMO_CLIENT_SECRET,
            },
        )
        assert r_old_refresh.status_code == 400
        assert r_old_refresh.json()["error"] == "invalid_grant"

        # 未吊销的新访问令牌与刷新令牌依然有效
        r_ok = client_b.post(
            "/mcp",
            headers={"Authorization": f"Bearer {active_access}"},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert r_ok.status_code == 200

        r_ref_ok = client_b.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": active_refresh,
                "client_id": DEMO_CLIENT_ID,
                "client_secret": DEMO_CLIENT_SECRET,
            },
        )
        assert r_ref_ok.status_code == 200


def test_corrupt_snapshot_and_bad_sha256_preserve_original_db(tmp_path: Path) -> None:
    db_dir = tmp_path / "db"
    kb = KnowledgeBase(Settings(data_dir=db_dir, drive_auto_poll_enabled=False))
    kb.initialize()
    try:
        saved_doc = kb.ingest_text("重要原始知识内容", title="原始文档", compile_wiki=False)
        doc_id = saved_doc["document_id"]
        valid_gz = tmp_path / "valid.db.gz"
        info = kb.db.backup_to_gzip(valid_gz)

        # 1. 错误 SHA-256
        with pytest.raises(ValueError, match="SHA-256"):
            kb.db.restore_from_gzip(valid_gz, expected_sha256="0" * 64)

        # 2. 损坏 gzip 内容
        bad_gz = tmp_path / "bad.db.gz"
        bad_gz.write_bytes(b"not-a-gzip-payload")
        with pytest.raises(ValueError, match="gzip"):
            kb.db.restore_from_gzip(bad_gz)

        # 3. 合法 gzip 但非 SQLite 魔数
        not_sqlite_gz = tmp_path / "not_sqlite.db.gz"
        with gzip.open(not_sqlite_gz, "wb") as fh:
            fh.write(b"NOT_SQLITE" * 20)
        with pytest.raises(ValueError, match="魔数"):
            kb.db.restore_from_gzip(not_sqlite_gz)

        # 4. 魔数正确但内部页损坏，无法通过 quick_check
        corrupt_sqlite_gz = tmp_path / "corrupt_sqlite.db.gz"
        with gzip.open(corrupt_sqlite_gz, "wb") as fh:
            fh.write(b"SQLite format 3\x00" + b"\xff" * 4096)
        with pytest.raises(ValueError, match="校验"):
            kb.db.restore_from_gzip(corrupt_sqlite_gz)

        # 校验原库数据完全未受影响且无残留临时文件
        assert kb.db.get_document(doc_id) is not None
        assert info["schema_version"] == 14
        leftover_tmps = list(db_dir.glob("*.restore.*.tmp"))
        assert leftover_tmps == []
    finally:
        kb.close()


def test_backup_to_atomic_and_rejects_same_path(tmp_path: Path) -> None:
    db_path = tmp_path / "active.db"
    db = Database(db_path)
    try:
        db.initialize()
        with pytest.raises(ValueError, match="differ"):
            db.backup_to(db_path)
        out = db.backup_to(tmp_path / "copy.db")
        assert out.is_file()
        check_conn = sqlite3.connect(str(out))
        try:
            assert check_conn.execute("PRAGMA quick_check;").fetchone()[0] == "ok"
        finally:
            check_conn.close()
    finally:
        db.close()


def test_cloud_run_blocks_dcr_missing_signing_key_and_server_drive_oauth(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")

    # 1. 云端开启 MCP OAuth 但无任何稳定签名密钥来源 -> 启动拒绝回退临时随机密钥
    with pytest.raises(ValueError, match="stable signing key"):
        MCPOAuthServer(
            Settings(
                data_dir=tmp_path / "no_key",
                mcp_oauth_enabled=True,
                mcp_oauth_admin_token=DEMO_ADMIN_TOKEN,
            )
        )

    # 2. 云端默认禁用 DCR（POST /oauth/register -> 403 且元数据省略 registration_endpoint）
    #    并默认禁用服务端明文 Drive OAuth 写盘路由（403 + status 标识）
    settings = Settings(
        data_dir=tmp_path / "cloud_app",
        api_token=DEMO_API_TOKEN,
        mcp_oauth_enabled=True,
        mcp_oauth_admin_token=DEMO_ADMIN_TOKEN,
        mcp_oauth_signing_key=DEMO_SIGNING_KEY,
    )
    headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    with TestClient(create_app(settings)) as client:
        meta = client.get("/.well-known/oauth-authorization-server")
        assert meta.status_code == 200
        assert "registration_endpoint" not in meta.json()

        reg = client.post(
            "/oauth/register",
            json={"redirect_uris": [DEMO_REDIRECT_URI], "client_name": "Evil Client"},
        )
        assert reg.status_code == 403

        st = client.get("/api/v1/drive/oauth/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["server_oauth_enabled"] is False
        assert st.json()["connected"] is False
        assert st.json()["authorized"] is False

        for method, path in (
            ("GET", "/api/v1/drive/oauth/start"),
            ("GET", "/api/v1/drive/oauth/callback"),
            ("POST", "/api/v1/drive/oauth/disconnect"),
            ("DELETE", "/api/v1/drive/oauth/disconnect"),
            ("POST", "/api/v1/drive/oauth/config"),
            ("DELETE", "/api/v1/drive/oauth/token"),
        ):
            if method == "POST" and path.endswith("/config"):
                resp = client.request(
                    method,
                    path,
                    headers=headers,
                    json={"client_id": "demo", "client_secret": "demo"},
                )
            else:
                resp = client.request(method, path, headers=headers)
            assert resp.status_code == 403, f"{method} {path}"
            assert resp.json()["detail"]["code"] == "drive_server_oauth_disabled"

        # 底层管理器同样禁止写盘
        mgr = DriveOAuthManager(tmp_path / "cloud_app")
        with pytest.raises(DriveServerOAuthDisabledError):
            mgr.save_config(settings, client_id="demo", client_secret="demo")
        assert not (tmp_path / "cloud_app" / "drive_oauth.json").exists()

        # 云端默认不启动进程内轮询线程
        assert client.app.state.kb.drive._scheduler_thread is None
        doc = client.get("/api/v1/doctor", headers=headers)
        assert doc.status_code == 200
        rel = doc.json()["cloud_reliability"]
        assert rel["deployment_mode"] == "cloud_run"
        assert rel["mcp_oauth_dcr_enabled"] is False
        assert rel["mcp_oauth_has_stable_signing_key"] is True
        assert rel["drive_server_oauth_enabled"] is False
        assert rel["drive_auto_poll_enabled"] is False
        assert rel["drive_scheduler_running"] is False
        assert rel["wiki_storage"] == "sqlite"
        assert rel["schema_version"] == 14


def test_bounded_session_registry_lru_ttl_and_thread_safety() -> None:
    clock_val = [100.0]
    reg = BoundedSessionRegistry(
        max_entries=3,
        ttl_seconds=10.0,
        clock=lambda: clock_val[0],
    )
    reg.add("s1")
    clock_val[0] = 101.0
    reg.add("s2")
    clock_val[0] = 102.0
    reg.add("s3")
    # 刷新 s1 活跃度，使 s2 成为最旧淘汰项
    clock_val[0] = 103.0
    assert reg.touch("s1") is True
    reg.add("s4")
    assert "s2" not in reg
    assert "s1" in reg
    assert "s3" in reg
    assert "s4" in reg
    assert len(reg) == 3

    # 推进时间超过 TTL，所有会话应自动过期
    clock_val[0] = 120.0
    assert len(reg) == 0
    assert "s1" not in reg

    # 并发写入容量上限始终受控
    conc_reg = BoundedSessionRegistry(max_entries=50, ttl_seconds=60.0)

    def _worker(idx: int) -> None:
        for j in range(40):
            sid = f"w-{idx}-{j}"
            conc_reg.add(sid)
            _ = sid in conc_reg

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_worker, range(8)))
    assert len(conc_reg) <= 50


def test_recover_stale_jobs_on_startup(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "stale", drive_auto_poll_enabled=False)
    kb1 = KnowledgeBase(settings)
    kb1.initialize()
    try:
        watch = kb1.db.upsert_drive_watch(
            DriveWatchConfig(
                id="watch-1",
                name="测试目录",
                folder_ref=DEMO_FOLDER_ID,
                provider="drive_api",
            )
        )
        kb1.db.upsert_drive_sync_job(
            DriveSyncJob(
                id="job-running-1",
                watch_id=watch.id,
                trigger="manual",
                status="running",
                current_item_id="item-proc",
                current_item_name="doc.md",
                current_stage="extracting",
            )
        )
        kb1.db.upsert_drive_sync_item(
            DriveSyncItem(
                id="item-proc",
                watch_id=watch.id,
                remote_file_id="rf-1",
                name="proc.md",
                rel_path="proc.md",
                sync_status="processing",
                current_stage="extracting",
            )
        )
        kb1.db.upsert_drive_sync_item(
            DriveSyncItem(
                id="item-queued-new",
                watch_id=watch.id,
                remote_file_id="rf-2",
                name="new.md",
                rel_path="new.md",
                sync_status="queued",
                current_stage="waiting",
            )
        )
        kb1.db.upsert_drive_sync_item(
            DriveSyncItem(
                id="item-queued-upd",
                watch_id=watch.id,
                remote_file_id="rf-3",
                name="upd.md",
                rel_path="upd.md",
                sync_status="queued",
                last_processed_checksum="abc123",
                current_stage="waiting",
            )
        )
    finally:
        kb1.close()

    # 模拟实例重启重新初始化
    kb2 = KnowledgeBase(settings)
    kb2.initialize()
    try:
        assert kb2.last_stale_recovery == {
            "recovered_jobs": 1,
            "recovered_items": 3,
            "recovered_queued_items": 2,
            "recovered_processing_items": 1,
        }
        job = kb2.db.get_drive_sync_job("job-running-1")
        assert job is not None
        assert job.status == "failed"
        assert job.finished_at is not None
        assert "重启" in job.error
        assert kb2.db.get_drive_sync_item("item-proc").sync_status == "failed"  # type: ignore[union-attr]
        assert kb2.db.get_drive_sync_item("item-queued-new").sync_status == "pending_new"  # type: ignore[union-attr]
        assert kb2.db.get_drive_sync_item("item-queued-upd").sync_status == "pending_updated"  # type: ignore[union-attr]
    finally:
        kb2.close()


def test_wikistore_atomic_filesystem_and_sqlite_backend_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. filesystem 模式并发原子写入无撕裂
    fs_store = WikiStore(tmp_path / "fs_wiki", storage_backend="filesystem")
    fs_store.ensure_initialized()
    errors: list[Exception] = []

    def _writer(idx: int) -> None:
        try:
            for k in range(15):
                fs_store.write_page(
                    WikiPage(
                        slug="concepts/concurrent-note",
                        title="并发原子写入测试",
                        page_type=WikiPageType.CONCEPT,
                        frontmatter={"origin": "manual", "sources": []},
                        body=f"# 并发内容\n\nwriter={idx}, step={k}",
                        updated_at=utc_now(),
                    ),
                    change_note=f"write {idx}-{k}",
                    actor=f"worker-{idx}",
                )
                fs_store.append_log("concurrent_write", f"entry {idx}-{k}", actor=f"worker-{idx}")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    final_page = fs_store.read_page("concepts/concurrent-note")
    assert final_page is not None
    assert "writer=" in final_page.body
    log_text = fs_store.read_raw_markdown("log") or ""
    assert log_text.count("`concurrent_write`") == 60

    # 2. sqlite 模式基线导入、手工概念页、RAG 笔记、stamp、log.md 与快照恢复后 ZIP 导出一致
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    seed_dir = tmp_path / "seed_docs"
    (seed_dir / "concepts").mkdir(parents=True)
    (seed_dir / "concepts" / "baseline.md").write_text(
        "---\ntitle: Baseline\ntype: concept\norigin: manual\nsources: []\n---\n\n# Baseline\n",
        encoding="utf-8",
    )
    snap_path = tmp_path / "wiki_snap.db.gz"
    headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}

    settings_a = Settings(
        data_dir=tmp_path / "wiki_a",
        wiki_dir=seed_dir,
        api_token=DEMO_API_TOKEN,
        wiki_storage="sqlite",
    )
    with TestClient(create_app(settings_a)) as client_a:
        kb_a = client_a.app.state.kb
        assert kb_a.wiki_store.read_page("concepts/baseline") is not None

        put_resp = client_a.put(
            "/api/v1/wiki/pages/concepts/manual-guide",
            headers=headers,
            json={
                "title": "手工概念页",
                "body": "# 手工概念页\n\n云端 SQLite 权威持久化。",
                "page_type": "concept",
                "note": "创建手工概念页",
                "sources": [],
            },
        )
        assert put_resp.status_code == 200

        kb_a.wiki.save_rag_note(
            RAGResponse(question="什么是零存储快照？", answer="通过隐藏目录备份 gzip SQLite。"),
            title="RAG 笔记",
        )
        stamped = client_a.post(
            "/api/v1/wiki/stamp",
            headers=headers,
            json={"slug": "concepts/manual-guide", "note": "人工复核盖章", "actor": "reviewer"},
        )
        assert stamped.status_code == 200
        assert stamped.json()["frontmatter"]["revision"] == 2

        zip_a = client_a.get("/api/v1/wiki/export", headers=headers)
        assert zip_a.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_a.content), "r") as zf_a:
            names_a = sorted(zf_a.namelist())
            assert "concepts/manual-guide.md" in names_a
            assert "concepts/rag-笔记.md" in names_a
            assert "log.md" in names_a
            guide_a = zf_a.read("concepts/manual-guide.md").decode("utf-8")
            log_a = zf_a.read("log.md").decode("utf-8")
            assert "人工复核盖章" in log_a

        # 确认并未写入只读 seed_dir
        assert not (seed_dir / "concepts" / "manual-guide.md").exists()
        snap_info = kb_a.db.backup_to_gzip(snap_path)

    empty_docs = tmp_path / "empty_docs"
    settings_b = Settings(
        data_dir=tmp_path / "wiki_b",
        wiki_dir=empty_docs,
        api_token=DEMO_API_TOKEN,
        wiki_storage="sqlite",
    )
    with TestClient(create_app(settings_b)) as client_b:
        kb_b = client_b.app.state.kb
        kb_b.db.restore_from_gzip(snap_path, expected_sha256=snap_info["sha256"])
        zip_b = client_b.get("/api/v1/wiki/export", headers=headers)
        assert zip_b.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_b.content), "r") as zf_b:
            assert zf_b.read("concepts/manual-guide.md").decode("utf-8") == guide_a
            assert "人工复核盖章" in zf_b.read("log.md").decode("utf-8")
            assert "concepts/rag-笔记.md" in zf_b.namelist()
        assert not empty_docs.exists()


def test_drive_snapshot_service_api_and_lifecycle_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_provider = _FakeDriveProvider()
    seen_tokens: list[str | None] = []

    def _factory(token: str | None, _folder_ref: str) -> _FakeDriveProvider:
        seen_tokens.append(token)
        return fake_provider

    # 1. REST 接口受 #40 鉴权保护，且透传端侧短期令牌绝不落盘
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    settings_a = Settings(
        data_dir=tmp_path / "snap_a",
        api_token=DEMO_API_TOKEN,
        wiki_storage="sqlite",
    )
    headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    drive_headers = {
        **headers,
        "X-DocTor-Drive-Token": DEMO_DRIVE_TOKEN,
        "X-DocTor-Drive-Folder-Id": DEMO_FOLDER_ID,
    }
    with TestClient(create_app(settings_a)) as client_a:
        kb_a = client_a.app.state.kb
        kb_a.snapshot = DriveSnapshotService(kb_a, provider_factory=_factory)
        ingested = kb_a.ingest_text("云端隐藏快照验证正文", title="快照文档", compile_wiki=False)
        doc_id = ingested["document_id"]

        assert client_a.get("/api/v1/system/snapshot/status").status_code == 401
        assert client_a.post("/api/v1/system/snapshot/backup").status_code == 401
        assert client_a.post("/api/v1/system/snapshot/restore").status_code == 401

        st0 = client_a.get("/api/v1/system/snapshot/status", headers=drive_headers)
        assert st0.status_code == 200
        assert st0.json()["remote_exists"] is False
        assert st0.json()["hidden_dir"] == SNAPSHOT_HIDDEN_DIR

        bak = client_a.post("/api/v1/system/snapshot/backup", headers=drive_headers)
        assert bak.status_code == 200
        bak_body = bak.json()
        assert bak_body["hidden_dir"] == SNAPSHOT_HIDDEN_DIR
        assert bak_body["schema_version"] == 14
        # 端侧短期令牌不得写入 settings 或磁盘
        assert not settings_a.drive_access_token
        assert not (settings_a.data_dir / "drive_oauth.json").exists()
        assert DEMO_DRIVE_TOKEN in seen_tokens

        st1 = client_a.get("/api/v1/system/snapshot/status", headers=drive_headers)
        assert st1.status_code == 200
        assert st1.json()["remote_exists"] is True
        assert st1.json()["remote_meta"]["sha256"] == bak_body["sha256"]

    # 2. 全新空库实例通过 API 恢复快照
    settings_b = Settings(
        data_dir=tmp_path / "snap_b",
        api_token=DEMO_API_TOKEN,
        wiki_storage="sqlite",
    )
    with TestClient(create_app(settings_b)) as client_b:
        kb_b = client_b.app.state.kb
        kb_b.snapshot = DriveSnapshotService(kb_b, provider_factory=_factory)
        assert kb_b.db.get_document(doc_id) is None
        res = client_b.post("/api/v1/system/snapshot/restore", headers=drive_headers)
        assert res.status_code == 200
        assert res.json()["sha256"] == bak_body["sha256"]
        assert kb_b.db.get_document(doc_id) is not None

        # 错误 expected_sha256 拒绝恢复且原库无损
        bad_res = client_b.post(
            "/api/v1/system/snapshot/restore",
            headers=drive_headers,
            json={"expected_sha256": "f" * 64},
        )
        assert bad_res.status_code == 400
        assert bad_res.json()["detail"]["code"] == "snapshot_invalid"
        assert kb_b.db.get_document(doc_id) is not None

    # 3. 生命周期钩子：含只读镜像 Wiki 基线时仍判空库并自动恢复、停机优雅备份（失败记日志不阻断）
    seed_c_dir = tmp_path / "seed_c_docs"
    (seed_c_dir / "concepts").mkdir(parents=True)
    (seed_c_dir / "concepts" / "baseline-doc.md").write_text(
        "---\ntitle: Baseline Doc\ntype: concept\norigin: manual\nsources: []\n---\n\n# Seed\n",
        encoding="utf-8",
    )
    kb_c = KnowledgeBase(
        Settings(
            data_dir=tmp_path / "snap_c",
            wiki_dir=seed_c_dir,
            drive_folder_ref=DEMO_FOLDER_ID,
            drive_snapshot_enabled=True,
            drive_auto_poll_enabled=False,
            wiki_storage="sqlite",
        )
    )
    kb_c.initialize()
    try:
        assert kb_c.db.get_meta("wiki_seeded_from_fs_only") == "1"
        kb_c.snapshot = DriveSnapshotService(kb_c, provider_factory=_factory)
        assert kb_c.snapshot.is_database_empty() is True
        restored = kb_c.snapshot.restore_on_startup(timeout_seconds=5.0)
        assert restored is not None
        assert kb_c.db.get_document(doc_id) is not None
        assert kb_c.last_stale_recovery == restored["recovered_stale"]
        assert kb_c.snapshot.is_database_empty() is False
        kb_c.ingest_text("停机备份补充内容", title="停机备份文档", compile_wiki=False)
        backed = kb_c.snapshot.backup_on_shutdown(timeout_seconds=5.0)
        assert backed is not None

        # 模拟远端异常：停机备份绝不抛出阻断退出
        def _failing_factory(_tok: str | None, _fld: str) -> Any:
            raise RuntimeError("simulated network outage")

        kb_c.snapshot = DriveSnapshotService(kb_c, provider_factory=_failing_factory)
        assert kb_c.snapshot.backup_on_shutdown(timeout_seconds=2.0) is None
        assert "simulated network outage" in kb_c.snapshot.last_error
    finally:
        kb_c.close()


def test_google_drive_rest_provider_hidden_subdir_read_helpers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/files") and "mimeType" in request.url.params.get("q", ""):
            return httpx.Response(
                200,
                json={"files": [{"id": "hidden-dir-id", "name": ".doc-tor-system"}]},
            )
        if request.url.path.endswith("/files"):
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "snap-file-id",
                            "name": ".doc-tor-snapshot.db.gz",
                            "mimeType": "application/gzip",
                            "size": "12",
                            "modifiedTime": "2027-01-01T00:00:00Z",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/files/snap-file-id"):
            return httpx.Response(200, content=b"gz-test-data")
        return httpx.Response(404, json={"error": {"message": "not found"}})

    prov = GoogleDriveRestProvider(
        access_token=DEMO_DRIVE_TOKEN,
        transport=httpx.MockTransport(handler),
    )
    try:
        found = prov.read_file_in_subdir(
            DEMO_FOLDER_ID,
            SNAPSHOT_HIDDEN_DIR,
            ".doc-tor-snapshot.db.gz",
        )
        assert found is not None
        raw, meta = found
        assert raw == b"gz-test-data"
        assert meta["file_id"] == "snap-file-id"
    finally:
        prov.close()


def test_local_default_mode_zero_regression(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    settings = Settings(
        data_dir=tmp_path / "local_data",
        api_token=DEMO_API_TOKEN,
        mcp_oauth_enabled=True,
        mcp_oauth_admin_token=DEMO_ADMIN_TOKEN,
        drive_auto_poll_enabled=False,
    )
    headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    with TestClient(create_app(settings)) as client:
        meta = client.get("/.well-known/oauth-authorization-server")
        assert meta.status_code == 200
        assert "registration_endpoint" in meta.json()

        drive_status = client.get("/api/v1/drive/oauth/status", headers=headers)
        assert drive_status.status_code == 200
        assert drive_status.json()["server_oauth_enabled"] is True

        doc = client.get("/api/v1/doctor", headers=headers)
        assert doc.status_code == 200
        rel = doc.json()["cloud_reliability"]
        assert rel["deployment_mode"] == "local"
        assert rel["wiki_storage"] == "filesystem"
        assert rel["snapshot"]["enabled"] is False
        assert rel["drive_server_oauth_enabled"] is True
        assert rel["mcp_oauth_dcr_enabled"] is True


def test_p0_1_gzip_bomb_and_remote_compressed_size_caps(
    tmp_path: Path,
) -> None:
    # 1. 高压缩比全零 gzip 炸弹超过 max_decompressed_bytes 时立即中止、无残余临时文件且原库完好
    db_dir = tmp_path / "bomb_db"
    kb = KnowledgeBase(Settings(data_dir=db_dir, drive_auto_poll_enabled=False))
    kb.initialize()
    try:
        saved = kb.ingest_text("保留原库内容", title="防炸弹文档", compile_wiki=False)
        doc_id = saved["document_id"]
        bomb_gz = tmp_path / "bomb.db.gz"
        with gzip.open(bomb_gz, "wb") as fh:
            fh.write(b"\x00" * (2 * 1024 * 1024))
        assert bomb_gz.stat().st_size < 32 * 1024

        with pytest.raises(ValueError, match="解压后大小超过上限"):
            kb.db.restore_from_gzip(bomb_gz, max_decompressed_bytes=128 * 1024)

        assert kb.db.get_document(doc_id) is not None
        assert list(db_dir.glob("*.restore.*.tmp")) == []
        assert list(db_dir.glob("*.rollback.*.tmp")) == []
    finally:
        kb.close()

    # 2. 远端元数据 size 超限 -> 前置拒绝下载（零媒体 GET）
    media_called = [False]

    def meta_big_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/files") and "mimeType" in request.url.params.get("q", ""):
            return httpx.Response(
                200,
                json={"files": [{"id": "hidden-dir", "name": ".doc-tor-system"}]},
            )
        if request.url.path.endswith("/files"):
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "big-snap",
                            "name": ".doc-tor-snapshot.db.gz",
                            "mimeType": "application/gzip",
                            "size": str(4096),
                            "modifiedTime": "2027-01-01T00:00:00Z",
                        }
                    ]
                },
            )
        media_called[0] = True
        return httpx.Response(200, content=b"x" * 4096)

    prov_meta = GoogleDriveRestProvider(
        access_token=DEMO_DRIVE_TOKEN,
        transport=httpx.MockTransport(meta_big_handler),
    )
    dest_meta = tmp_path / "dl_meta.db.gz"
    try:
        with pytest.raises(ValueError, match="超过上限"):
            prov_meta.download_file_in_subdir_to_path(
                DEMO_FOLDER_ID,
                SNAPSHOT_HIDDEN_DIR,
                ".doc-tor-snapshot.db.gz",
                dest_meta,
                max_bytes=1024,
            )
        assert media_called[0] is False
        assert not dest_meta.exists()
        assert list(tmp_path.glob("*.download.tmp")) == []
    finally:
        prov_meta.close()

    # 3. 远端响应头无准确 Content-Length 且流式正文超限 -> 中止清理临时文件
    def stream_big_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/files") and "mimeType" in request.url.params.get("q", ""):
            return httpx.Response(
                200,
                json={"files": [{"id": "hidden-dir", "name": ".doc-tor-system"}]},
            )
        if request.url.path.endswith("/files"):
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "stream-snap",
                            "name": ".doc-tor-snapshot.db.gz",
                            "mimeType": "application/gzip",
                            "size": "100",
                            "modifiedTime": "2027-01-01T00:00:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(200, content=b"z" * 2048)

    prov_stream = GoogleDriveRestProvider(
        access_token=DEMO_DRIVE_TOKEN,
        transport=httpx.MockTransport(stream_big_handler),
    )
    dest_stream = tmp_path / "dl_stream.db.gz"
    try:
        with pytest.raises(ValueError, match="超过上限"):
            prov_stream.download_file_in_subdir_to_path(
                DEMO_FOLDER_ID,
                SNAPSHOT_HIDDEN_DIR,
                ".doc-tor-snapshot.db.gz",
                dest_stream,
                max_bytes=1024,
            )
        assert not dest_stream.exists()
        assert list(tmp_path.glob("*.download.tmp")) == []
    finally:
        prov_stream.close()


def test_p0_2_wiki_sqlite_slug_traversal_and_zip_slip_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    settings = Settings(
        data_dir=tmp_path / "wiki_sec",
        api_token=DEMO_API_TOKEN,
        wiki_storage="sqlite",
    )
    headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    bad_slugs = [
        "../evil",
        "concepts/../../evil",
        "concepts\\evil",
        "/tmp/pwned",
        "C:/evil",
        "concepts/bad\x00name",
        "concepts/./dot",
    ]
    with TestClient(create_app(settings)) as client:
        kb = client.app.state.kb
        for bad_slug in bad_slugs:
            with pytest.raises(ValueError, match="Invalid Wiki slug"):
                kb.wiki_store.write_page(
                    WikiPage(
                        slug=bad_slug,
                        title="bad",
                        page_type=WikiPageType.CONCEPT,
                        body="bad",
                    )
                )
            with pytest.raises(ValueError, match="Invalid Wiki slug"):
                kb.wiki_store.delete_page(bad_slug)
            with pytest.raises(ValueError, match="Invalid Wiki slug"):
                kb.db.upsert_wiki_page(bad_slug, "concept", "bad")
            stamp_resp = client.post(
                "/api/v1/wiki/stamp",
                headers=headers,
                json={"slug": bad_slug, "note": "evil"},
            )
            assert stamp_resp.status_code == 400, f"stamp accepted {bad_slug!r}"

        # 直接向 SQLite 注入恶意 slug 记录，验证 ZIP 导出拒绝防 Zip Slip
        with kb.db.lock, kb.db.conn:
            kb.db.conn.execute(
                """
                INSERT INTO wiki_pages (slug, category, content, sha256, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("../../pwned", "concept", "evil", "0" * 64, "2027-01-01T00:00:00+00:00"),
            )
        export_resp = client.get("/api/v1/wiki/export", headers=headers)
        assert export_resp.status_code == 400


def test_p0_3_snapshot_routes_reject_local_paths_before_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    backup_calls = [0]

    settings_blocked = Settings(
        data_dir=tmp_path / "snap_local_block",
        api_token=DEMO_API_TOKEN,
        allow_local_mirror=False,
        wiki_storage="sqlite",
    )
    with TestClient(create_app(settings_blocked)) as client:
        orig_backup = client.app.state.kb.db.backup_to_gzip

        def _counting_backup(dest_path: Path) -> dict[str, Any]:
            backup_calls[0] += 1
            return orig_backup(dest_path)

        monkeypatch.setattr(client.app.state.kb.db, "backup_to_gzip", _counting_backup)
        for bad_path in ("/etc", "file:///tmp", "C:/temp"):
            r_status_q = client.get(
                "/api/v1/system/snapshot/status",
                headers=headers,
                params={"folder_id": bad_path, "check_remote": "false"},
            )
            assert r_status_q.status_code == 403
            assert r_status_q.json()["detail"]["code"] == "local_mirror_disabled"

            r_status_h = client.get(
                "/api/v1/system/snapshot/status",
                headers={**headers, "X-DocTor-Drive-Folder-Id": bad_path},
                params={"check_remote": "false"},
            )
            assert r_status_h.status_code == 403
            assert r_status_h.json()["detail"]["code"] == "local_mirror_disabled"

            r_backup_b = client.post(
                "/api/v1/system/snapshot/backup",
                headers={**headers, "X-DocTor-Drive-Token": DEMO_DRIVE_TOKEN},
                json={"folder_id": bad_path},
            )
            assert r_backup_b.status_code == 403
            assert r_backup_b.json()["detail"]["code"] == "local_mirror_disabled"

            r_restore_h = client.post(
                "/api/v1/system/snapshot/restore",
                headers={
                    **headers,
                    "X-DocTor-Drive-Token": DEMO_DRIVE_TOKEN,
                    "X-DocTor-Drive-Folder-Id": bad_path,
                },
            )
            assert r_restore_h.status_code == 403
            assert r_restore_h.json()["detail"]["code"] == "local_mirror_disabled"
        assert backup_calls[0] == 0

    # allow_local_mirror=True 时同样在备份前返回 400（不泄露内部 provider 提示）
    monkeypatch.delenv("K_SERVICE", raising=False)
    settings_allowed = Settings(
        data_dir=tmp_path / "snap_local_allow",
        api_token=DEMO_API_TOKEN,
        allow_local_mirror=True,
        drive_auto_poll_enabled=False,
    )
    with TestClient(create_app(settings_allowed)) as client:
        monkeypatch.setattr(client.app.state.kb.db, "backup_to_gzip", _counting_backup)
        r_local = client.post(
            "/api/v1/system/snapshot/backup",
            headers={**headers, "X-DocTor-Drive-Token": DEMO_DRIVE_TOKEN},
            json={"folder_id": "/etc"},
        )
        assert r_local.status_code == 400
        assert "LocalMirrorDriveProvider" not in r_local.text
        assert backup_calls[0] == 0


def test_p1_1_empty_env_vars_do_not_break_settings_or_cloud_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TOR_DRIVE_AUTO_POLL_ENABLED", "")
    monkeypatch.setenv("DOC_TOR_DRIVE_DEFAULT_POLL_SECONDS", "")
    monkeypatch.setenv("DOC_TOR_DRIVE_SNAPSHOT_MAX_COMPRESSED_BYTES", "")
    monkeypatch.setenv("DOC_TOR_DRIVE_SNAPSHOT_MAX_DECOMPRESSED_BYTES", "")

    monkeypatch.delenv("K_SERVICE", raising=False)
    local_cfg = Settings(_env_file=None)
    assert "drive_auto_poll_enabled" not in local_cfg.model_fields_set
    assert local_cfg.effective_drive_auto_poll_enabled is True
    assert local_cfg.drive_default_poll_seconds == 300
    assert local_cfg.drive_snapshot_max_compressed_bytes == 128 * 1024 * 1024
    assert local_cfg.drive_snapshot_max_decompressed_bytes == 512 * 1024 * 1024

    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    cloud_cfg = Settings(_env_file=None)
    assert "drive_auto_poll_enabled" not in cloud_cfg.model_fields_set
    assert cloud_cfg.effective_drive_auto_poll_enabled is False


def test_p1_2_delete_document_syncs_sqlite_wiki_and_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    kb = KnowledgeBase(
        Settings(
            data_dir=tmp_path / "del_sqlite_wiki",
            wiki_dir=tmp_path / "nonexistent_docs",
            wiki_storage="sqlite",
            drive_auto_poll_enabled=False,
        )
    )
    kb.initialize()
    try:
        ing = kb.ingest_text("待删除文档正文内容。", title="待删文档", compile_wiki=True)
        doc_id = ing["document_id"]
        assert kb.wiki_store.page_exists("sources/待删文档") is True

        assert kb.delete_document(doc_id, sync_wiki=True) is True
        assert kb.wiki_store.page_exists("sources/待删文档") is False
        log_md = kb.wiki_store.read_raw_markdown("log") or ""
        assert "delete_document" in log_md
        assert doc_id in log_md
    finally:
        kb.close()


def test_p1_3_startup_restore_timeout_cancels_and_shutdown_backup_nonblocking(
    tmp_path: Path,
) -> None:
    # 1. 准备合法远端快照
    seed_kb = KnowledgeBase(
        Settings(data_dir=tmp_path / "seed_cancel", drive_auto_poll_enabled=False)
    )
    seed_kb.initialize()
    try:
        old_doc = seed_kb.ingest_text("旧快照数据", title="旧文档", compile_wiki=False)
        old_doc_id = old_doc["document_id"]
        gz_file = tmp_path / "seed.db.gz"
        seed_info = seed_kb.db.backup_to_gzip(gz_file)
        seed_bytes = gz_file.read_bytes()
    finally:
        seed_kb.close()

    release_download = threading.Event()
    download_finished = threading.Event()

    class _SlowRestoreProvider:
        def close(self) -> None:
            return None

        def find_file_in_subdir(
            self,
            folder_ref: str,
            rel_subdir: str,
            filename: str,
        ) -> dict[str, Any] | None:
            return {"file_id": "slow-1", "name": filename, "size": len(seed_bytes)}

        def read_file_in_subdir(
            self,
            folder_ref: str,
            rel_subdir: str,
            filename: str,
            *,
            max_bytes: int | None = None,
        ) -> tuple[bytes, dict[str, Any]] | None:
            if filename.endswith(".meta.json"):
                meta_bytes = json_bytes({"sha256": seed_info["sha256"]})
                return meta_bytes, {"file_id": "slow-meta", "name": filename}
            release_download.wait(timeout=5.0)
            download_finished.set()
            return seed_bytes, {"file_id": "slow-1", "name": filename}

    def json_bytes(obj: dict[str, Any]) -> bytes:
        import json as _json

        return _json.dumps(obj).encode("utf-8")

    kb = KnowledgeBase(
        Settings(
            data_dir=tmp_path / "online_kb",
            drive_folder_ref=DEMO_FOLDER_ID,
            drive_snapshot_enabled=True,
            drive_auto_poll_enabled=False,
        )
    )
    kb.initialize()
    try:
        kb.snapshot = DriveSnapshotService(
            kb,
            provider_factory=lambda _tok, _fld: _SlowRestoreProvider(),
        )
        res = kb.snapshot.restore_on_startup(timeout_seconds=0.15)
        assert res is None

        # 应用继续服务，写入新文档并吊销令牌
        live_doc = kb.ingest_text("启动后新增数据", title="在线文档", compile_wiki=False)
        live_doc_id = live_doc["document_id"]
        kb.db.revoke_mcp_oauth_token("live-revoked-hash", expires_at=9999999999.0)

        # 放行慢下载迟到完成，验证取消令牌阻止覆盖在线库
        release_download.set()
        assert download_finished.wait(timeout=2.0) is True
        assert kb.db.get_document(live_doc_id) is not None
        assert kb.db.get_document(old_doc_id) is None
        assert kb.db.is_mcp_oauth_token_revoked("live-revoked-hash", now=100.0) is True

        # 2. 停机备份慢上传超时立即返回，不阻塞 kb.close()
        upload_release = threading.Event()
        upload_done = threading.Event()

        class _SlowUploadProvider:
            def close(self) -> None:
                return None

            def upload_file(self, *args: Any, **kwargs: Any) -> DriveRemoteFile:
                upload_release.wait(timeout=5.0)
                upload_done.set()
                return DriveRemoteFile(
                    remote_file_id="up-1",
                    name="snap",
                    rel_path="snap",
                )

        kb.snapshot = DriveSnapshotService(
            kb,
            provider_factory=lambda _tok, _fld: _SlowUploadProvider(),
        )
        assert kb.snapshot.backup_on_shutdown(timeout_seconds=0.15) is None
        assert "超时" in kb.snapshot.last_error
        upload_release.set()
        upload_done.wait(timeout=2.0)
    finally:
        kb.close()


def test_p1_4_restore_schema_preflight_failure_rolls_back_cleanly(tmp_path: Path) -> None:
    db_dir = tmp_path / "schema_preflight"
    kb = KnowledgeBase(Settings(data_dir=db_dir, drive_auto_poll_enabled=False))
    kb.initialize()
    try:
        saved = kb.ingest_text("原库完整内容", title="原库文档", compile_wiki=False)
        doc_id = saved["document_id"]

        # 构造可通过 PRAGMA quick_check 但含冲突 documents 表结构的恶意/损坏快照
        bad_sqlite = tmp_path / "bad_schema.db"
        conn = sqlite3.connect(str(bad_sqlite))
        try:
            conn.execute("CREATE TABLE documents (wrong_col INTEGER PRIMARY KEY)")
            conn.execute("PRAGMA user_version = 1;")
            conn.commit()
        finally:
            conn.close()

        bad_schema_gz = tmp_path / "bad_schema.db.gz"
        with bad_sqlite.open("rb") as src, gzip.open(bad_schema_gz, "wb") as dst:
            dst.write(src.read())

        with pytest.raises(ValueError, match="Schema 预检失败"):
            kb.db.restore_from_gzip(bad_schema_gz)

        assert kb.db.get_document(doc_id) is not None
        assert list(db_dir.glob("*.rollback.*.tmp")) == []
        assert list(db_dir.glob("*.restore.*.tmp")) == []
    finally:
        kb.close()


def test_p1_6_snapshot_filename_boundaries_and_self_backup_rejected(tmp_path: Path) -> None:
    for bad_name in (".", "..", "D:evil.db.gz", "bad/name.db.gz", "bad\x01name.db.gz"):
        with pytest.raises(ValueError):
            Settings(drive_snapshot_filename=bad_name)

    db_path = tmp_path / "self.db"
    db = Database(db_path)
    try:
        db.initialize()
        with pytest.raises(ValueError, match="differ"):
            db.backup_to_gzip(db_path)
    finally:
        db.close()


def test_p2_1_to_p2_4_throttle_lru_mode_consistency_and_empty_doc_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P2-1: verify_access_token 读路径对 SQLite 清理按 60 秒节流
    monkeypatch.delenv("K_SERVICE", raising=False)
    db = Database(tmp_path / "p2.db")
    db.initialize()
    try:
        prune_calls = [0]
        orig_prune = db.prune_expired_mcp_oauth_revoked_tokens

        def _counting_prune(*, now: float | None = None) -> int:
            prune_calls[0] += 1
            return orig_prune(now=now)

        monkeypatch.setattr(db, "prune_expired_mcp_oauth_revoked_tokens", _counting_prune)
        oauth = MCPOAuthServer(
            Settings(
                data_dir=tmp_path / "p2_oauth",
                mcp_oauth_enabled=True,
                mcp_oauth_admin_token=DEMO_ADMIN_TOKEN,
                mcp_oauth_signing_key=DEMO_SIGNING_KEY,
            ),
            db=db,
        )
        # 初始附着时执行 1 次；连续校验 5 次读路径不得反复触发 DELETE 写事务
        assert prune_calls[0] == 1
        for _ in range(5):
            assert oauth.verify_access_token("mcat_s.invalid.token") is None
        assert prune_calls[0] == 1

        # P2-2: BoundedSessionRegistry 队首有序淘汰
        clock_val = [10.0]
        reg = BoundedSessionRegistry(max_entries=5, ttl_seconds=5.0, clock=lambda: clock_val[0])
        reg.add("a")
        clock_val[0] = 12.0
        reg.add("b")
        clock_val[0] = 16.0
        assert "a" not in reg
        assert "b" in reg

        # P2-3: 显式 deployment_mode="cloud_run"（无 K_SERVICE）同样强制管理员口令
        with pytest.raises(ValueError, match="DOC_TOR_MCP_OAUTH_ADMIN_TOKEN"):
            MCPOAuthServer(
                Settings(
                    data_dir=tmp_path / "p2_cloud_mode",
                    deployment_mode="cloud_run",
                    mcp_oauth_enabled=True,
                    mcp_oauth_signing_key=DEMO_SIGNING_KEY,
                    mcp_oauth_admin_token="",
                )
            )
    finally:
        db.close()

    # P2-4: document_id="" 的 queued 项恢复为 pending_new
    kb = KnowledgeBase(Settings(data_dir=tmp_path / "p2_stale", drive_auto_poll_enabled=False))
    kb.initialize()
    try:
        watch = kb.db.upsert_drive_watch(
            DriveWatchConfig(
                id="watch-empty-doc",
                name="空文档ID测试",
                folder_ref=DEMO_FOLDER_ID,
                provider="drive_api",
            )
        )
        kb.db.upsert_drive_sync_item(
            DriveSyncItem(
                id="item-empty-doc-id",
                watch_id=watch.id,
                remote_file_id="rf-empty",
                name="empty.md",
                rel_path="empty.md",
                sync_status="queued",
                document_id="",
            )
        )
        kb.drive.recover_stale_jobs()
        recovered_item = kb.db.get_drive_sync_item("item-empty-doc-id")
        assert recovered_item is not None
        assert recovered_item.sync_status == "pending_new"
    finally:
        kb.close()

