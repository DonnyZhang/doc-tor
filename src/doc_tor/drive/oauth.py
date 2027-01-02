"""Google Drive OAuth 2.0 刷新令牌管理模块（首次授权一次，后续免页面自动续期）。"""

from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

GOOGLE_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_OAUTH_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
DEFAULT_DRIVE_OAUTH_SCOPE = "https://www.googleapis.com/auth/drive openid email"
OAUTH_STATE_TTL_SECONDS = 600.0
OAUTH_FILENAME = "drive_oauth.json"


class DriveOAuthError(RuntimeError):
    """Google Drive OAuth 2.0 配置或授权流程异常。"""


class DriveServerOAuthDisabledError(DriveOAuthError):
    """当前运行模式已禁用服务端明文 Google Drive OAuth 写盘能力。"""


def is_server_drive_oauth_enabled(settings: Any) -> bool:
    """判断当前运行配置是否允许服务端明文持久化 Google Drive OAuth 凭据。"""
    if settings is None:
        return True
    eff = getattr(settings, "effective_drive_server_oauth_enabled", None)
    if eff is not None:
        return bool(eff)
    explicit = getattr(settings, "drive_server_oauth_enabled", None)
    if explicit is not None:
        return bool(explicit)
    return True


def _mask_secret(value: str | None) -> str:
    """对敏感字符串做脱敏展示，避免向前端或日志泄露完整凭据。"""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "****"
    return f"{cleaned[:4]}****{cleaned[-4:]}"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def has_server_drive_credentials(settings: Any) -> bool:
    """判断服务端是否已配置无需前端请求头的 Google Drive 凭据。"""
    if settings is None:
        return False
    return bool(
        (getattr(settings, "drive_refresh_token", None) or "").strip()
        or (getattr(settings, "drive_access_token", None) or "").strip()
        or getattr(settings, "drive_service_account_file", None) is not None
    )


class DriveOAuthManager:
    """管理 Google Drive OAuth 2.0 客户端配置与持久化刷新令牌。"""

    def __init__(
        self,
        data_dir: Path,
        *,
        http_transport: httpx.BaseTransport | None = None,
        token_url: str = GOOGLE_OAUTH_TOKEN_URL,
        auth_url: str = GOOGLE_OAUTH_AUTH_URL,
        userinfo_url: str = GOOGLE_OAUTH_USERINFO_URL,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.store_path = self.data_dir / OAUTH_FILENAME
        self._http_transport = http_transport
        self.token_url = token_url
        self.auth_url = auth_url
        self.userinfo_url = userinfo_url
        self._lock = threading.Lock()
        self._pending_states: dict[str, tuple[str, float]] = {}

    def _read_store(self) -> dict[str, Any]:
        if not self.store_path.is_file():
            return {}
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_store(self, data: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.store_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(self.store_path)

    def _prune_expired_states(self, now: float) -> None:
        expired = [
            key
            for key, (_, created_at) in self._pending_states.items()
            if now - created_at > OAUTH_STATE_TTL_SECONDS
        ]
        for key in expired:
            self._pending_states.pop(key, None)

    def apply_to_settings(self, settings: Any, *, override: bool = False) -> None:
        """将持久化文件中的 OAuth 凭据加载到运行时 Settings 对象。"""
        if settings is None or not is_server_drive_oauth_enabled(settings):
            return
        data = self._read_store()
        mapping = (
            ("client_id", "drive_client_id"),
            ("client_secret", "drive_client_secret"),
            ("refresh_token", "drive_refresh_token"),
        )
        for store_key, attr in mapping:
            value = str(data.get(store_key) or "").strip()
            if not value:
                continue
            current = (getattr(settings, attr, None) or "").strip()
            if override or not current:
                setattr(settings, attr, value)

    def save_config(
        self,
        settings: Any,
        *,
        client_id: str,
        client_secret: str | None = None,
    ) -> dict[str, Any]:
        """保存 Google OAuth 2.0 客户端 ID 与密钥并即时同步至运行时配置。"""
        if not is_server_drive_oauth_enabled(settings):
            raise DriveServerOAuthDisabledError(
                "当前运行模式已禁用服务端 Google Drive OAuth 配置写入。"
            )
        clean_id = (client_id or "").strip()
        if not clean_id:
            raise DriveOAuthError("请填写有效的 Google OAuth Client ID。")

        with self._lock:
            data = self._read_store()
            existing_secret = str(data.get("client_secret") or "").strip()
            env_secret = (getattr(settings, "drive_client_secret", None) or "").strip()
            clean_secret = (client_secret or "").strip() or existing_secret or env_secret
            if not clean_secret:
                raise DriveOAuthError("请填写 Google OAuth Client Secret。")

            data["client_id"] = clean_id
            data["client_secret"] = clean_secret
            data["updated_at"] = _utc_now_iso()
            self._write_store(data)

        if settings is not None:
            settings.drive_client_id = clean_id
            settings.drive_client_secret = clean_secret
        return self.get_status(settings)

    def build_auth_url(
        self,
        settings: Any,
        *,
        redirect_uri: str,
        scope: str = DEFAULT_DRIVE_OAUTH_SCOPE,
    ) -> tuple[str, str]:
        """生成带离线访问与强制同意参数的 Google OAuth 2.0 授权地址。"""
        if not is_server_drive_oauth_enabled(settings):
            raise DriveServerOAuthDisabledError(
                "当前运行模式已禁用服务端 Google Drive OAuth 授权流程。"
            )
        self.apply_to_settings(settings)
        data = self._read_store()
        client_id = (
            (getattr(settings, "drive_client_id", None) or "").strip()
            or str(data.get("client_id") or "").strip()
        )
        client_secret = (
            (getattr(settings, "drive_client_secret", None) or "").strip()
            or str(data.get("client_secret") or "").strip()
        )
        if not client_id or not client_secret:
            raise DriveOAuthError(
                "尚未配置 Google OAuth Client ID 或 Client Secret，请先保存配置后再发起授权。"
            )

        clean_redirect = (redirect_uri or "").strip()
        if not clean_redirect:
            raise DriveOAuthError("回调地址（redirect_uri）不能为空。")

        state = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self._lock:
            self._prune_expired_states(now)
            self._pending_states[state] = (clean_redirect, now)

        params = {
            "client_id": client_id,
            "redirect_uri": clean_redirect,
            "response_type": "code",
            "scope": (scope or DEFAULT_DRIVE_OAUTH_SCOPE).strip(),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        return f"{self.auth_url}?{urlencode(params)}", state

    def _fetch_user_email(self, client: httpx.Client, access_token: str) -> str:
        if not access_token:
            return ""
        try:
            resp = client.get(
                self.userinfo_url,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10.0,
            )
            if resp.status_code == 200:
                payload = resp.json()
                return str(payload.get("email") or "").strip()
        except (httpx.HTTPError, ValueError):
            return ""
        return ""

    def exchange_code(
        self,
        settings: Any,
        *,
        code: str,
        state: str,
        redirect_uri: str | None = None,
    ) -> dict[str, Any]:
        """校验 state 并用授权码换取长期有效的 refresh_token。"""
        if not is_server_drive_oauth_enabled(settings):
            raise DriveServerOAuthDisabledError(
                "当前运行模式已禁用服务端 Google Drive OAuth 回调处理。"
            )
        clean_code = (code or "").strip()
        clean_state = (state or "").strip()
        if not clean_code:
            raise DriveOAuthError("未收到 Google 返回的授权码（code）。")

        now = time.monotonic()
        with self._lock:
            self._prune_expired_states(now)
            pending = self._pending_states.pop(clean_state, None)
        if pending is None:
            raise DriveOAuthError("授权校验参数（state）无效或已过期，请重新发起授权。")
        expected_redirect, _ = pending
        effective_redirect = expected_redirect or (redirect_uri or "").strip()

        self.apply_to_settings(settings)
        data = self._read_store()
        client_id = (
            (getattr(settings, "drive_client_id", None) or "").strip()
            or str(data.get("client_id") or "").strip()
        )
        client_secret = (
            (getattr(settings, "drive_client_secret", None) or "").strip()
            or str(data.get("client_secret") or "").strip()
        )
        if not client_id or not client_secret:
            raise DriveOAuthError("缺少 OAuth Client ID 或 Client Secret，无法完成令牌交换。")

        client_kwargs: dict[str, Any] = {"timeout": 20.0}
        if self._http_transport is not None:
            client_kwargs["transport"] = self._http_transport

        with httpx.Client(**client_kwargs) as client:
            try:
                resp = client.post(
                    self.token_url,
                    data={
                        "code": clean_code,
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "redirect_uri": effective_redirect,
                        "grant_type": "authorization_code",
                    },
                )
            except httpx.HTTPError as exc:
                raise DriveOAuthError(f"请求 Google 令牌接口失败：{exc}") from exc

            if resp.status_code != 200:
                detail = resp.text[:300]
                try:
                    err_json = resp.json()
                    detail = str(
                        err_json.get("error_description")
                        or err_json.get("error")
                        or detail
                    )
                except ValueError:
                    pass
                raise DriveOAuthError(f"Google 令牌交换失败：{detail}")

            payload = resp.json()
            access_token = str(payload.get("access_token") or "").strip()
            refresh_token = str(payload.get("refresh_token") or "").strip()
            granted_scope = str(payload.get("scope") or DEFAULT_DRIVE_OAUTH_SCOPE).strip()

            if not refresh_token:
                existing_refresh = str(data.get("refresh_token") or "").strip()
                if existing_refresh:
                    refresh_token = existing_refresh
                else:
                    raise DriveOAuthError(
                        "Google 未返回 refresh_token。请确认授权时已同意离线访问，"
                        "或在 Google 账号安全性设置中移除旧授权后重试。"
                    )

            email = self._fetch_user_email(client, access_token)

        with self._lock:
            latest = self._read_store()
            latest["client_id"] = client_id
            latest["client_secret"] = client_secret
            latest["refresh_token"] = refresh_token
            latest["scope"] = granted_scope
            if email:
                latest["email"] = email
            latest["authorized_at"] = _utc_now_iso()
            latest["updated_at"] = latest["authorized_at"]
            self._write_store(latest)

        if settings is not None:
            settings.drive_client_id = client_id
            settings.drive_client_secret = client_secret
            settings.drive_refresh_token = refresh_token

        return self.get_status(settings, redirect_uri=effective_redirect)

    def clear_token(
        self,
        settings: Any,
        *,
        clear_client: bool = False,
    ) -> dict[str, Any]:
        """清除已保存的刷新令牌；可选一并清除客户端 ID 与密钥。"""
        if not is_server_drive_oauth_enabled(settings):
            raise DriveServerOAuthDisabledError(
                "当前运行模式已禁用服务端 Google Drive OAuth 断开与写盘操作。"
            )
        with self._lock:
            data = self._read_store()
            if clear_client:
                if self.store_path.exists():
                    self.store_path.unlink(missing_ok=True)
            else:
                for key in ("refresh_token", "email", "authorized_at", "scope"):
                    data.pop(key, None)
                data["updated_at"] = _utc_now_iso()
                self._write_store(data)

        if settings is not None:
            settings.drive_refresh_token = None
            if clear_client:
                settings.drive_client_id = None
                settings.drive_client_secret = None
        return self.get_status(settings)

    def get_status(
        self,
        settings: Any,
        *,
        redirect_uri: str = "",
    ) -> dict[str, Any]:
        """返回脱敏后的长期 OAuth 授权状态。"""
        if not is_server_drive_oauth_enabled(settings):
            return {
                "server_oauth_enabled": False,
                "connected": False,
                "configured": False,
                "authorized": False,
                "has_client_id": False,
                "has_client_secret": False,
                "has_refresh_token": False,
                "client_id": "",
                "client_secret_masked": "",
                "refresh_token_masked": "",
                "email": "",
                "scope": DEFAULT_DRIVE_OAUTH_SCOPE,
                "source": "disabled",
                "authorized_at": "",
                "redirect_uri": redirect_uri,
                "store_path": "",
            }
        data = self._read_store()
        client_id = (
            (getattr(settings, "drive_client_id", None) or "").strip()
            or str(data.get("client_id") or "").strip()
        )
        client_secret = (
            (getattr(settings, "drive_client_secret", None) or "").strip()
            or str(data.get("client_secret") or "").strip()
        )
        refresh_token = (
            (getattr(settings, "drive_refresh_token", None) or "").strip()
            or str(data.get("refresh_token") or "").strip()
        )
        source = "none"
        if refresh_token:
            source = (
                "file"
                if str(data.get("refresh_token") or "").strip() == refresh_token
                else "env"
            )
        authorized = bool(client_id and client_secret and refresh_token)
        return {
            "server_oauth_enabled": True,
            "connected": authorized,
            "configured": bool(client_id and client_secret),
            "authorized": authorized,
            "has_client_id": bool(client_id),
            "has_client_secret": bool(client_secret),
            "has_refresh_token": bool(refresh_token),
            "client_id": client_id,
            "client_secret_masked": _mask_secret(client_secret),
            "refresh_token_masked": _mask_secret(refresh_token),
            "email": str(data.get("email") or "").strip(),
            "scope": str(data.get("scope") or DEFAULT_DRIVE_OAUTH_SCOPE).strip(),
            "source": source,
            "authorized_at": str(data.get("authorized_at") or "").strip(),
            "redirect_uri": redirect_uri,
            "store_path": str(self.store_path),
        }
