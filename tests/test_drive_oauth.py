"""Google Drive OAuth 2.0 刷新令牌持久化与接口测试。"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings
from doc_tor.drive.oauth import (
    DriveOAuthError,
    DriveOAuthManager,
    has_server_drive_credentials,
)


def _mock_oauth_transport(
    *,
    refresh_token: str = "1//test-refresh-token-value",
    email: str = "owner@example.com",
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com" and request.url.path == "/token":
            body = parse_qs(request.content.decode("utf-8"))
            assert body["grant_type"] == ["authorization_code"]
            assert body["code"] == ["auth-code-123"]
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.test-access-token",
                    "refresh_token": refresh_token,
                    "expires_in": 3600,
                    "scope": "https://www.googleapis.com/auth/drive openid email",
                    "token_type": "Bearer",
                },
            )
        if request.url.host == "www.googleapis.com" and request.url.path == "/oauth2/v3/userinfo":
            assert request.headers["Authorization"] == "Bearer ya29.test-access-token"
            return httpx.Response(200, json={"email": email})
        return httpx.Response(404, json={"error": "not_found"})

    return httpx.MockTransport(handler)


def test_oauth_manager_full_lifecycle(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    mgr = DriveOAuthManager(tmp_path, http_transport=_mock_oauth_transport())

    initial = mgr.get_status(settings)
    assert initial["configured"] is False
    assert initial["authorized"] is False
    assert has_server_drive_credentials(settings) is False

    # 保存客户端配置
    saved = mgr.save_config(
        settings,
        client_id="demo-client-id.apps.googleusercontent.com",
        client_secret="GOCSPX-demo-secret-1234",
    )
    assert saved["configured"] is True
    assert saved["authorized"] is False
    assert "demo-secret-1234" not in saved["client_secret_masked"]

    # 留空 secret 保留原密钥
    updated = mgr.save_config(
        settings,
        client_id="demo-client-id.apps.googleusercontent.com",
        client_secret="",
    )
    assert updated["has_client_secret"] is True

    # 生成授权 URL 并校验离线参数
    redirect_uri = "http://127.0.0.1:8000/api/v1/drive/oauth/callback"
    auth_url, state = mgr.build_auth_url(settings, redirect_uri=redirect_uri)
    parsed = urlparse(auth_url)
    qs = parse_qs(parsed.query)
    assert qs["access_type"] == ["offline"]
    assert qs["prompt"] == ["consent"]
    assert qs["redirect_uri"] == [redirect_uri]
    assert qs["state"] == [state]

    # 非法 state 拒绝交换
    with pytest.raises(DriveOAuthError):
        mgr.exchange_code(settings, code="auth-code-123", state="wrong-state")

    # 正常交换并持久化 refresh_token
    auth_status = mgr.exchange_code(settings, code="auth-code-123", state=state)
    assert auth_status["authorized"] is True
    assert auth_status["email"] == "owner@example.com"
    assert auth_status["source"] == "file"
    assert "test-refresh-token-value" not in auth_status["refresh_token_masked"]
    assert has_server_drive_credentials(settings) is True

    # state 一次性消费，重复使用应失败
    with pytest.raises(DriveOAuthError):
        mgr.exchange_code(settings, code="auth-code-123", state=state)

    # 模拟服务重启：全新 Settings 自动加载持久化文件
    restarted_settings = Settings(data_dir=tmp_path)
    assert has_server_drive_credentials(restarted_settings) is False
    mgr.apply_to_settings(restarted_settings)
    assert restarted_settings.drive_refresh_token == "1//test-refresh-token-value"
    assert has_server_drive_credentials(restarted_settings) is True

    # 验证磁盘文件内容
    stored = json.loads((tmp_path / "drive_oauth.json").read_text(encoding="utf-8"))
    assert stored["refresh_token"] == "1//test-refresh-token-value"

    # 撤销刷新令牌后保留 client 配置
    cleared = mgr.clear_token(restarted_settings, clear_client=False)
    assert cleared["authorized"] is False
    assert cleared["configured"] is True
    assert has_server_drive_credentials(restarted_settings) is False


def test_oauth_api_endpoints_and_callback(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, api_token="secret-api-token")
    app = create_app(settings)
    with TestClient(app) as client:
        # 替换注入 mock transport
        app.state.drive_oauth = DriveOAuthManager(
            tmp_path,
            http_transport=_mock_oauth_transport(email="api@example.com"),
        )
        headers = {"Authorization": "Bearer secret-api-token"}

        st0 = client.get("/api/v1/drive/oauth/status", headers=headers)
        assert st0.status_code == 200
        assert st0.json()["authorized"] is False
        assert "/api/v1/drive/oauth/callback" in st0.json()["redirect_uri"]

        cfg = client.post(
            "/api/v1/drive/oauth/config",
            headers=headers,
            json={
                "client_id": "api-client.apps.googleusercontent.com",
                "client_secret": "GOCSPX-api-secret-9999",
            },
        )
        assert cfg.status_code == 200
        assert cfg.json()["configured"] is True

        started = client.get("/api/v1/drive/oauth/start", headers=headers)
        assert started.status_code == 200
        state = started.json()["state"]

        # 回调端点即使启用了 API token 也应允许 Google 浏览器回调进入（由 state 校验安全）
        cb = client.get(
            "/api/v1/drive/oauth/callback",
            params={"code": "auth-code-123", "state": state},
        )
        assert cb.status_code == 200
        assert "长期免页面授权已启用" in cb.text
        assert "api@example.com" in cb.text

        st1 = client.get("/api/v1/drive/oauth/status", headers=headers)
        assert st1.status_code == 200
        assert st1.json()["authorized"] is True
        assert st1.json()["email"] == "api@example.com"

        # 撤销
        deleted = client.delete("/api/v1/drive/oauth/token", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["authorized"] is False
