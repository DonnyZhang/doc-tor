"""MCP OAuth 2.1（PKCE S256）、CORS 预检、HEAD 探活及 RFC 9728/8414/7591 端点测试。"""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.config import Settings

FORWARDED_HEADERS = {
    "X-Forwarded-Proto": "https",
    "X-Forwarded-Host": "doc-tor-kb.cloud.run",
}


def _s256_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _extract_redirect_params(location: str) -> dict[str, str]:
    parsed = urlparse(location)
    return {k: v[0] for k, v in parse_qs(parsed.query).items()}


def test_mcp_oauth_disabled_keeps_mcp_open_and_supports_cors_head(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", mcp_oauth_enabled=False)
    with TestClient(create_app(settings)) as client:
        preflight = client.options(
            "/mcp",
            headers={
                "Origin": "https://gemini.google.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,authorization,mcp-session-id",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "*"

        head_resp = client.head("/mcp", headers={"Origin": "https://gemini.google.com"})
        assert head_resp.status_code == 200

        init_resp = client.post(
            "/mcp",
            headers={"Origin": "https://gemini.google.com"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert init_resp.status_code == 200
        assert init_resp.json()["result"]["protocolVersion"]
        expose = init_resp.headers.get("access-control-expose-headers", "").lower()
        assert "mcp-session-id" in expose
        assert "www-authenticate" in expose

        meta_resp = client.get("/.well-known/oauth-protected-resource/mcp")
        assert meta_resp.status_code == 404


def test_mcp_oauth_metadata_and_pkce_full_flow(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        mcp_oauth_enabled=True,
        mcp_oauth_admin_token="admin-pass-123",
    )
    redirect_uri = "https://oauth-redirect.googleusercontent.com/r/gemini-doc-tor"
    verifier = "verifier-abcdefghijklmnopqrstuvwxyz-0123456789"
    challenge = _s256_challenge(verifier)

    with TestClient(create_app(settings)) as client:
        # 1. CORS 预检在开启 OAuth 时仍须放行
        preflight = client.options(
            "/mcp",
            headers={
                "Origin": "https://gemini.google.com",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "*"

        # 2. 未鉴权访问 HEAD/POST /mcp 返回 401 与 RFC 9728 WWW-Authenticate
        unauth_head = client.head("/mcp", headers=FORWARDED_HEADERS)
        assert unauth_head.status_code == 401
        assert "resource_metadata=" in unauth_head.headers.get("www-authenticate", "")
        assert (
            "https://doc-tor-kb.cloud.run/.well-known/oauth-protected-resource/mcp"
            in unauth_head.headers["www-authenticate"]
        )

        unauth_post = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            headers={**FORWARDED_HEADERS, "Origin": "https://gemini.google.com"},
        )
        assert unauth_post.status_code == 401
        assert unauth_post.headers.get("access-control-allow-origin") == "*"

        # 3. RFC 9728 / RFC 8414 元数据校验（精确匹配反向代理后的 resource URL）
        for path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            r = client.get(path, headers=FORWARDED_HEADERS)
            assert r.status_code == 200
            data = r.json()
            assert data["resource"] == "https://doc-tor-kb.cloud.run/mcp"
            assert data["authorization_servers"] == ["https://doc-tor-kb.cloud.run"]

        for path in (
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-authorization-server/mcp",
            "/.well-known/openid-configuration",
        ):
            r = client.get(path, headers=FORWARDED_HEADERS)
            assert r.status_code == 200
            data = r.json()
            assert data["issuer"] == "https://doc-tor-kb.cloud.run"
            assert data["code_challenge_methods_supported"] == ["S256"]
            assert data["registration_endpoint"] == "https://doc-tor-kb.cloud.run/oauth/register"

        # 4. RFC 7591 动态客户端注册校验白名单
        bad_reg = client.post(
            "/oauth/register",
            json={"redirect_uris": ["http://evil.example/cb"], "client_name": "Evil"},
        )
        assert bad_reg.status_code == 400
        assert bad_reg.json()["error"] == "invalid_redirect_uri"

        reg = client.post(
            "/oauth/register",
            json={
                "redirect_uris": [redirect_uri],
                "client_name": "Gemini Web App",
                "token_endpoint_auth_method": "none",
            },
        )
        assert reg.status_code == 201
        client_id = reg.json()["client_id"]

        # 5. 强制要求 PKCE S256（拒绝缺失或 plain）
        missing_pkce = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
            },
        )
        assert missing_pkce.status_code == 400

        plain_pkce = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": verifier,
                "code_challenge_method": "plain",
            },
        )
        assert plain_pkce.status_code == 400

        # 6. 合法授权确认页渲染
        consent_page = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "xyz-state",
                "scope": "mcp:read mcp:write",
            },
        )
        assert consent_page.status_code == 200
        assert "Gemini Web App" in consent_page.text
        assert "admin_token" in consent_page.text

        base_form = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz-state",
            "scope": "mcp:read mcp:write",
        }

        # 7. 用户拒绝授权
        denied = client.post(
            "/oauth/authorize",
            data={**base_form, "decision": "deny"},
            follow_redirects=False,
        )
        assert denied.status_code == 302
        denied_params = _extract_redirect_params(denied.headers["location"])
        assert denied_params["error"] == "access_denied"
        assert denied_params["state"] == "xyz-state"

        # 8. 管理员口令错误拒绝签发授权码
        bad_admin = client.post(
            "/oauth/authorize",
            data={**base_form, "decision": "approve", "admin_token": "wrong"},
            follow_redirects=False,
        )
        assert bad_admin.status_code == 403

        # 9. 错误 code_verifier 兑换失败且消费一次性授权码
        approved1 = client.post(
            "/oauth/authorize",
            data={**base_form, "decision": "approve", "admin_token": "admin-pass-123"},
            follow_redirects=False,
        )
        assert approved1.status_code == 302
        code1 = _extract_redirect_params(approved1.headers["location"])["code"]
        bad_exchange = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code1,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": "wrong-verifier",
            },
        )
        assert bad_exchange.status_code == 400
        assert bad_exchange.json()["error"] == "invalid_grant"

        # 10. 正确 code_verifier 兑换令牌并防止授权码复用
        approved2 = client.post(
            "/oauth/authorize",
            data={**base_form, "decision": "approve", "admin_token": "admin-pass-123"},
            follow_redirects=False,
        )
        code2 = _extract_redirect_params(approved2.headers["location"])["code"]
        token_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code2,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert token_resp.status_code == 200
        assert token_resp.headers.get("cache-control") == "no-store"
        tokens = token_resp.json()
        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]

        reuse_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code2,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert reuse_resp.status_code == 400

        # 11. 携带 Bearer 令牌调用 MCP initialize 与 tools/list
        auth_headers = {"Authorization": f"Bearer {access_token}"}
        init_ok = client.post(
            "/mcp",
            headers=auth_headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert init_ok.status_code == 200
        tools_ok = client.post(
            "/mcp",
            headers=auth_headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert tools_ok.status_code == 200
        assert tools_ok.json()["result"]["tools"]

        # 12. 刷新令牌轮换并使旧刷新令牌失效
        refreshed = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
            },
        )
        assert refreshed.status_code == 200
        new_tokens = refreshed.json()
        assert new_tokens["refresh_token"] != refresh_token

        old_refresh_retry = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
            },
        )
        assert old_refresh_retry.status_code == 400

        # 13. 撤销新访问令牌后 /mcp 返回 401
        revoke_resp = client.post("/oauth/revoke", json={"token": new_tokens["access_token"]})
        assert revoke_resp.status_code == 200
        after_revoke = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {new_tokens['access_token']}"},
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        )
        assert after_revoke.status_code == 401


def test_mcp_oauth_configured_confidential_client_and_static_api_token(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        api_token="static-api-secret",
        mcp_oauth_enabled=True,
        mcp_oauth_client_id="gemini-client-id",
        mcp_oauth_client_secret="gemini-client-secret",
        mcp_oauth_public_base_url="https://doc-tor-kb.cloud.run",
        mcp_oauth_allowed_redirect_uris="https://example.custom/callback",
    )
    redirect_uri = "https://example.custom/callback"
    verifier = "conf-verifier-abcdefghijklmnopqrstuvwxyz-123456"
    challenge = _s256_challenge(verifier)

    with TestClient(create_app(settings)) as client:
        # 静态 api_token 依然可用于 /mcp 和 /api/v1/doctor
        assert client.get("/api/v1/doctor").status_code == 401
        assert (
            client.get(
                "/api/v1/doctor",
                headers={"Authorization": "Bearer static-api-secret"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/mcp",
                headers={"Authorization": "Bearer static-api-secret"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            ).status_code
            == 200
        )

        # 未显式设置 admin_token 时回退使用 api_token
        denied_admin = client.post(
            "/oauth/authorize",
            data={
                "client_id": "gemini-client-id",
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read",
                "decision": "approve",
                "admin_token": "not-the-token",
            },
            follow_redirects=False,
        )
        assert denied_admin.status_code == 403

        approved = client.post(
            "/oauth/authorize",
            data={
                "client_id": "gemini-client-id",
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read",
                "decision": "approve",
                "admin_token": "static-api-secret",
            },
            follow_redirects=False,
        )
        assert approved.status_code == 302
        code = _extract_redirect_params(approved.headers["location"])["code"]

        bad_basic = base64.b64encode(b"gemini-client-id:wrong-secret").decode("ascii")
        bad_token = client.post(
            "/oauth/token",
            headers={"Authorization": f"Basic {bad_basic}"},
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert bad_token.status_code == 401
        assert bad_token.json()["error"] == "invalid_client"
        assert bad_token.headers.get("www-authenticate", "").startswith("Basic ")

        good_basic = base64.b64encode(b"gemini-client-id:gemini-client-secret").decode("ascii")
        ok_token = client.post(
            "/oauth/token",
            headers={"Authorization": f"Basic {good_basic}"},
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert ok_token.status_code == 200
        assert ok_token.json()["access_token"].startswith("mcat_")


def test_gemini_mcp_streamable_http_handshake_and_session_delete(tmp_path: Path) -> None:
    """Verify Gemini Desktop / Connected Apps MCP Streamable HTTP handshake after OAuth."""
    settings = Settings(
        data_dir=tmp_path / "data",
        mcp_oauth_enabled=True,
        mcp_oauth_allow_dcr=True,
    )
    redirect_uri = "https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-test"
    verifier = "gemini-verifier-abcdefghijklmnopqrstuvwxyz-0123456789"
    challenge = _s256_challenge(verifier)

    with TestClient(create_app(settings)) as client:
        reg = client.post(
            "/oauth/register",
            json={
                "redirect_uris": [redirect_uri],
                "client_name": "Gemini",
                "token_endpoint_auth_method": "none",
            },
        )
        assert reg.status_code == 201
        client_id = reg.json()["client_id"]

        approved = client.post(
            "/oauth/authorize",
            data={
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read mcp:write",
                "decision": "approve",
            },
            follow_redirects=False,
        )
        assert approved.status_code == 302
        code = _extract_redirect_params(approved.headers["location"])["code"]

        token_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert token_resp.status_code == 200
        access_token = token_resp.json()["access_token"]
        auth_headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json, text/event-stream",
        }

        # 1. initialize with MCP 2025-11-25
        init_resp = client.post(
            "/mcp",
            headers=auth_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "Gemini", "version": "1.29.3"},
                },
            },
        )
        assert init_resp.status_code == 200
        init_result = init_resp.json()["result"]
        assert init_result["protocolVersion"] == "2025-11-25"
        assert init_result.get("instructions")
        session_id = init_resp.headers["mcp-session-id"]
        assert init_resp.headers.get("mcp-protocol-version") == "2025-11-25"

        # 2. notifications/initialized -> 202 Accepted (MCP Streamable HTTP spec)
        notif_resp = client.post(
            "/mcp",
            headers={**auth_headers, "Mcp-Session-Id": session_id},
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert notif_resp.status_code == 202

        # 3. GET /mcp -> 405 Method Not Allowed (spec-compliant stateless Streamable HTTP)
        get_resp = client.get(
            "/mcp",
            headers={**auth_headers, "Mcp-Session-Id": session_id},
        )
        assert get_resp.status_code == 405
        assert "POST" in (get_resp.headers.get("allow") or "")

        # 4. tools/list returns annotations on every tool
        tools_resp = client.post(
            "/mcp",
            headers={**auth_headers, "Mcp-Session-Id": session_id},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert tools_resp.status_code == 200
        tools = tools_resp.json()["result"]["tools"]
        assert len(tools) >= 20
        assert all(isinstance(t.get("annotations"), dict) for t in tools)
        query_tool = next(t for t in tools if t["name"] == "ontology_query_objects")
        assert query_tool["annotations"]["readOnlyHint"] is True
        assert query_tool["annotations"]["destructiveHint"] is False

        # 5. DELETE /mcp with active Mcp-Session-Id succeeds without Authorization header
        del_resp = client.delete("/mcp", headers={"Mcp-Session-Id": session_id})
        assert del_resp.status_code == 204

        # 6. DELETE /mcp without valid session or Bearer token still returns 401
        del_again = client.delete("/mcp", headers={"Mcp-Session-Id": session_id})
        assert del_again.status_code == 401


def test_mcp_oauth_client_secret_sha256_confidential_flow(tmp_path: Path) -> None:
    """Verify SHA-256 hashed client_secret works for both PKCE and standard confidential OAuth."""
    raw_secret = "mcss_test_hashed_secret_1234567890"
    secret_sha256 = hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()
    settings = Settings(
        data_dir=tmp_path / "data",
        mcp_oauth_enabled=True,
        mcp_oauth_client_id="doc-tor-gemini-mcp",
        mcp_oauth_client_secret_sha256=secret_sha256,
        mcp_oauth_allow_dcr=True,
    )
    redirect_uri = "https://oauth-redirect.googleusercontent.com/r/gemini-manual"
    with TestClient(create_app(settings)) as client:
        # Confidential client without PKCE (standard OAuth 2.0 manual Client ID + Secret)
        consent = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": "doc-tor-gemini-mcp",
                "redirect_uri": redirect_uri,
                "state": "manual-state",
            },
        )
        assert consent.status_code == 200
        approved = client.post(
            "/oauth/authorize",
            data={
                "client_id": "doc-tor-gemini-mcp",
                "redirect_uri": redirect_uri,
                "state": "manual-state",
                "decision": "approve",
            },
            follow_redirects=False,
        )
        assert approved.status_code == 302
        code = _extract_redirect_params(approved.headers["location"])["code"]

        bad = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": "doc-tor-gemini-mcp",
                "client_secret": "wrong-secret",
                "redirect_uri": redirect_uri,
            },
        )
        assert bad.status_code == 401

        good = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": "doc-tor-gemini-mcp",
                "client_secret": raw_secret,
                "redirect_uri": redirect_uri,
            },
        )
        assert good.status_code == 200
        assert good.json()["access_token"].startswith("mcat_")


def test_mcp_oauth_tokens_survive_ephemeral_cold_start(tmp_path: Path) -> None:
    """Verify signed access & refresh tokens remain valid after Cloud Run restarts empty /tmp."""
    raw_secret = "mcss_cold_start_test_secret_123456"
    secret_sha256 = hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()
    redirect_uri = "https://oauth-redirect.googleusercontent.com/r/gemini-coldstart"

    settings_a = Settings(
        data_dir=tmp_path / "instance_a",
        mcp_oauth_enabled=True,
        mcp_oauth_client_id="doc-tor-gemini-mcp",
        mcp_oauth_client_secret_sha256=secret_sha256,
        mcp_oauth_allow_dcr=True,
    )
    with TestClient(create_app(settings_a)) as client_a:
        approved = client_a.post(
            "/oauth/authorize",
            data={
                "client_id": "doc-tor-gemini-mcp",
                "redirect_uri": redirect_uri,
                "state": "cs-state",
                "decision": "approve",
            },
            follow_redirects=False,
        )
        assert approved.status_code == 302
        code = _extract_redirect_params(approved.headers["location"])["code"]
        tok = client_a.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": "doc-tor-gemini-mcp",
                "client_secret": raw_secret,
                "redirect_uri": redirect_uri,
            },
        )
        assert tok.status_code == 200
        access_token = tok.json()["access_token"]
        refresh_token = tok.json()["refresh_token"]
        assert access_token.startswith("mcat_s.")
        assert refresh_token.startswith("mcrt_s.")

    # Simulate fresh Cloud Run container with completely empty /tmp data_dir
    settings_b = Settings(
        data_dir=tmp_path / "instance_b_empty",
        mcp_oauth_enabled=True,
        mcp_oauth_client_id="doc-tor-gemini-mcp",
        mcp_oauth_client_secret_sha256=secret_sha256,
        mcp_oauth_allow_dcr=True,
    )
    with TestClient(create_app(settings_b)) as client_b:
        # 1. Existing access_token works on fresh instance
        tools_resp = client_b.post(
            "/mcp",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert tools_resp.status_code == 200
        assert len(tools_resp.json()["result"]["tools"]) == 20

        # 2. Tampered token is rejected
        tampered = access_token[:-2] + ("AA" if not access_token.endswith("AA") else "BB")
        bad_resp = client_b.post(
            "/mcp",
            headers={"Authorization": f"Bearer {tampered}"},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert bad_resp.status_code == 401

        # 3. Existing refresh_token rotates successfully on fresh instance
        refreshed = client_b.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": "doc-tor-gemini-mcp",
                "client_secret": raw_secret,
            },
        )
        assert refreshed.status_code == 200
        assert refreshed.json()["access_token"].startswith("mcat_s.")
        assert refreshed.json()["refresh_token"] != refresh_token



