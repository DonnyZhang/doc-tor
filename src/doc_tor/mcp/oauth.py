"""MCP 远程服务 OAuth 2.1（强制 PKCE S256）授权与 RFC 9728 / RFC 8414 元数据模块。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from doc_tor.config import is_cloud_run_env

if TYPE_CHECKING:
    from doc_tor.storage.database import Database

OAUTH_STORE_FILENAME = "mcp_oauth.json"
DEFAULT_SCOPES: tuple[str, ...] = ("mcp:read", "mcp:write")
AUTH_CODE_TTL_SECONDS = 300.0
DB_REVOKE_PRUNE_INTERVAL_SECONDS = 60.0
_SIGNING_KEY_ATTRS: tuple[str, ...] = (
    "mcp_oauth_signing_key",
    "mcp_oauth_client_secret",
    "mcp_oauth_client_secret_sha256",
    "api_token",
)


def has_stable_mcp_signing_key(settings: Any) -> bool:
    """判断配置中是否存在可用于签名 MCP OAuth 令牌的稳定密钥来源。"""
    if settings is None:
        return False
    return any((getattr(settings, attr, None) or "").strip() for attr in _SIGNING_KEY_ATTRS)


def _is_cloud_run_mode(settings: Any) -> bool:
    eff = getattr(settings, "effective_deployment_mode", None)
    if eff in ("local", "cloud_run"):
        return eff == "cloud_run"
    return is_cloud_run_env()


class BoundedSessionRegistry:
    """线程安全、支持 TTL 过期与 LRU 容量上限淘汰的 MCP 会话注册表。"""

    def __init__(
        self,
        *,
        max_entries: int = 10000,
        ttl_seconds: float = 3600.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(1.0, float(ttl_seconds))
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, float] = OrderedDict()

    def _prune_unlocked(self, now: float) -> None:
        cutoff = now - self.ttl_seconds
        while self._entries:
            _, oldest_seen = next(iter(self._entries.items()))
            if oldest_seen > cutoff:
                break
            self._entries.popitem(last=False)

    def add(self, session_id: str) -> None:
        sid = (session_id or "").strip()
        if not sid:
            return
        now = float(self._clock())
        with self._lock:
            self._prune_unlocked(now)
            if sid in self._entries:
                self._entries.move_to_end(sid)
            self._entries[sid] = now
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def touch(self, session_id: str) -> bool:
        """若会话仍有效则刷新活跃时间戳并移至 LRU 末尾。"""
        sid = (session_id or "").strip()
        if not sid:
            return False
        now = float(self._clock())
        with self._lock:
            self._prune_unlocked(now)
            if sid not in self._entries:
                return False
            self._entries[sid] = now
            self._entries.move_to_end(sid)
            return True

    def discard(self, session_id: str) -> None:
        sid = (session_id or "").strip()
        if not sid:
            return
        with self._lock:
            self._entries.pop(sid, None)

    def remove(self, session_id: str) -> None:
        sid = (session_id or "").strip()
        with self._lock:
            self._prune_unlocked(float(self._clock()))
            self._entries.pop(sid)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __contains__(self, session_id: object) -> bool:
        if not isinstance(session_id, str):
            return False
        sid = session_id.strip()
        if not sid:
            return False
        now = float(self._clock())
        with self._lock:
            self._prune_unlocked(now)
            return sid in self._entries

    def __len__(self) -> int:
        now = float(self._clock())
        with self._lock:
            self._prune_unlocked(now)
            return len(self._entries)

    def __iter__(self) -> Iterator[str]:
        now = float(self._clock())
        with self._lock:
            self._prune_unlocked(now)
            snapshot = list(self._entries.keys())
        return iter(snapshot)


class MCPOAuthError(RuntimeError):
    """OAuth 2.1 标准错误（包含 error 代码、描述与 HTTP 状态码）。"""

    def __init__(self, error: str, description: str, *, status_code: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status_code = status_code


def _pkce_s256_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalize_base_url(raw: str) -> str:
    return (raw or "").strip().rstrip("/")


def _is_valid_redirect_uri(uri: str, extra_allowed: list[str]) -> bool:
    """校验回调地址是否属于安全白名单（防范开放重定向攻击）。"""
    cleaned = (uri or "").strip()
    if not cleaned:
        return False
    if cleaned in extra_allowed:
        return True
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    scheme = (parsed.scheme or "").lower()
    if not host:
        return False
    # 支持自定义白名单前缀匹配（以 * 结尾）
    for pattern in extra_allowed:
        pat = pattern.strip()
        if pat.endswith("*") and cleaned.startswith(pat[:-1]):
            return True
    # 本地回环地址允许 http/https（便于本地调试与 CLI 客户端）
    if host in {"127.0.0.1", "localhost", "::1"} and scheme in {"http", "https"}:
        return True
    # 生产环境仅允许 https，且放行 Google / Gemini 官方 OAuth 回调域名
    if scheme != "https":
        return False
    if host == "gemini.google.com":
        return True
    if host.endswith(".googleusercontent.com") and "oauth" in host:
        return True
    return host == "oauth-redirect.googleusercontent.com"


class MCPOAuthServer:
    """轻量、零额外依赖的 OAuth 2.1（PKCE S256）授权服务器与令牌验证器。"""

    def __init__(self, settings: Any, *, db: Database | None = None) -> None:
        self.settings = settings
        self.data_dir = Path(getattr(settings, "data_dir", Path(".doc-tor")))
        self.store_path = self.data_dir / OAUTH_STORE_FILENAME
        self._lock = threading.RLock()
        self._codes: dict[str, dict[str, Any]] = {}
        self._ephemeral_key = secrets.token_bytes(32)
        self._db: Database | None = db
        self._last_db_prune_at: float = 0.0
        self._state = self._load_store()
        if self.enabled and _is_cloud_run_mode(self.settings):
            explicit_admin = (getattr(self.settings, "mcp_oauth_admin_token", None) or "").strip()
            if not explicit_admin:
                raise ValueError(
                    "Cloud Run environment (K_SERVICE) with mcp_oauth_enabled=true requires "
                    "an explicit non-empty DOC_TOR_MCP_OAUTH_ADMIN_TOKEN."
                )
        if self.enabled and _is_cloud_run_mode(self.settings) and not has_stable_mcp_signing_key(
            self.settings
        ):
            raise ValueError(
                "Cloud Run mode with mcp_oauth_enabled=true requires a stable signing key "
                "(DOC_TOR_MCP_OAUTH_SIGNING_KEY, DOC_TOR_MCP_OAUTH_CLIENT_SECRET, "
                "DOC_TOR_MCP_OAUTH_CLIENT_SECRET_SHA256, or DOC_TOR_API_TOKEN); "
                "refusing ephemeral random key fallback."
            )
        if self._db is not None:
            self._sync_memory_revocations_to_db_unlocked(time.time())

    def attach_database(self, db: Database | None) -> None:
        """在应用生命周期就绪后附着 SQLite 数据库作为吊销黑名单权威源。"""
        with self._lock:
            self._db = db
            if self._db is not None:
                self._sync_memory_revocations_to_db_unlocked(time.time())

    def _sync_memory_revocations_to_db_unlocked(self, now: float) -> None:
        if self._db is None:
            return
        revoked = self._state.get("revoked_tokens", {})
        if not isinstance(revoked, dict):
            return
        for token_hash, exp in revoked.items():
            exp_val = float(exp)
            if exp_val > now:
                self._db.revoke_mcp_oauth_token(str(token_hash), exp_val, revoked_at=now)
        self._db.prune_expired_mcp_oauth_revoked_tokens(now=now)
        self._last_db_prune_at = now

    def _is_token_revoked_unlocked(self, token_hash: str, now: float) -> bool:
        if self._db is not None:
            return self._db.is_mcp_oauth_token_revoked(token_hash, now=now)
        exp = self._state.get("revoked_tokens", {}).get(token_hash)
        if exp is None:
            return False
        return float(exp) > now

    def _record_revoked_token_unlocked(
        self,
        token_hash: str,
        expires_at: float,
        now: float,
    ) -> None:
        if self._db is not None:
            self._db.revoke_mcp_oauth_token(token_hash, expires_at, revoked_at=now)
            return
        self._state.setdefault("revoked_tokens", {})[token_hash] = float(expires_at)

    def _default_state(self) -> dict[str, Any]:
        return {
            "clients": {},
            "access_tokens": {},
            "refresh_tokens": {},
            "revoked_tokens": {},
        }

    def _load_store(self) -> dict[str, Any]:
        if not self.store_path.is_file():
            return self._default_state()
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return self._default_state()
            return {
                "clients": raw.get("clients") if isinstance(raw.get("clients"), dict) else {},
                "access_tokens": (
                    raw.get("access_tokens") if isinstance(raw.get("access_tokens"), dict) else {}
                ),
                "refresh_tokens": (
                    raw.get("refresh_tokens") if isinstance(raw.get("refresh_tokens"), dict) else {}
                ),
                "revoked_tokens": (
                    raw.get("revoked_tokens") if isinstance(raw.get("revoked_tokens"), dict) else {}
                ),
            }
        except (OSError, ValueError):
            return self._default_state()

    def _persist_unlocked(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.store_path)

    def _prune_unlocked(self, now: float, *, force_db_prune: bool = False) -> None:
        expired_codes = [k for k, v in self._codes.items() if now >= float(v.get("exp", 0))]
        for k in expired_codes:
            self._codes.pop(k, None)
        changed = False
        for bucket in ("access_tokens", "refresh_tokens"):
            table = self._state[bucket]
            expired = [k for k, v in table.items() if now >= float(v.get("exp", 0))]
            for k in expired:
                table.pop(k, None)
                changed = True
        revoked = self._state.setdefault("revoked_tokens", {})
        expired_rev = [k for k, exp in revoked.items() if now >= float(exp)]
        for k in expired_rev:
            revoked.pop(k, None)
            changed = True
        if self._db is not None and (
            force_db_prune or (now - self._last_db_prune_at) >= DB_REVOKE_PRUNE_INTERVAL_SECONDS
        ):
            self._db.prune_expired_mcp_oauth_revoked_tokens(now=now)
            self._last_db_prune_at = now
        if changed:
            self._persist_unlocked()

    def _signing_key(self) -> bytes:
        """Derive a stable HMAC signing key so tokens survive Cloud Run cold starts."""
        for attr in _SIGNING_KEY_ATTRS:
            val = (getattr(self.settings, attr, None) or "").strip()
            if val:
                return hashlib.sha256(f"doc-tor-mcp-oauth-v1:{attr}:{val}".encode()).digest()
        return self._ephemeral_key

    def _sign_token(
        self,
        *,
        prefix: str,
        typ: str,
        client_id: str,
        scope: str,
        resource: str,
        now: float,
        ttl: int,
    ) -> str:
        payload = {
            "typ": typ,
            "cid": client_id,
            "scp": scope,
            "res": resource,
            "iat": int(now),
            "exp": int(now + ttl),
            "jti": secrets.token_urlsafe(12),
        }
        body = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).rstrip(b"=")
        sig = base64.urlsafe_b64encode(
            hmac.new(self._signing_key(), body, hashlib.sha256).digest()
        ).rstrip(b"=")
        return f"{prefix}.{body.decode('ascii')}.{sig.decode('ascii')}"

    def _verify_signed_token(self, token: str, *, expected_typ: str) -> dict[str, Any] | None:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        prefix, body_b64, sig_b64 = parts
        expected_prefix = "mcat_s" if expected_typ == "access" else "mcrt_s"
        if prefix != expected_prefix:
            return None
        try:
            expected_sig = base64.urlsafe_b64encode(
                hmac.new(self._signing_key(), body_b64.encode("ascii"), hashlib.sha256).digest()
            ).rstrip(b"=").decode("ascii")
        except UnicodeEncodeError:
            return None
        if not hmac.compare_digest(sig_b64, expected_sig):
            return None
        padded = body_b64 + "=" * (-len(body_b64) % 4)
        try:
            raw = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(raw, dict) or raw.get("typ") != expected_typ:
            return None
        exp = float(raw.get("exp") or 0)
        if time.time() >= exp:
            return None
        return {
            "client_id": str(raw.get("cid") or ""),
            "scope": str(raw.get("scp") or ""),
            "resource": str(raw.get("res") or ""),
            "exp": exp,
            "jti": str(raw.get("jti") or ""),
        }

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "mcp_oauth_enabled", False))

    @property
    def allow_dcr(self) -> bool:
        eff = getattr(self.settings, "effective_mcp_oauth_dcr_enabled", None)
        if eff is not None:
            return bool(eff)
        explicit = getattr(self.settings, "mcp_oauth_dcr_enabled", None)
        if explicit is not None:
            return bool(explicit)
        return bool(getattr(self.settings, "mcp_oauth_allow_dcr", True))

    @property
    def _api_docs_enabled(self) -> bool:
        eff = getattr(self.settings, "effective_enable_api_docs", None)
        if eff is not None:
            return bool(eff)
        explicit = getattr(self.settings, "enable_api_docs", None)
        if explicit is not None:
            return bool(explicit)
        return not is_cloud_run_env()

    @property
    def admin_token(self) -> str:
        explicit = (getattr(self.settings, "mcp_oauth_admin_token", None) or "").strip()
        if explicit:
            return explicit
        if _is_cloud_run_mode(self.settings):
            return ""
        return (getattr(self.settings, "api_token", None) or "").strip()

    def _extra_redirect_uris(self) -> list[str]:
        raw = str(getattr(self.settings, "mcp_oauth_allowed_redirect_uris", "") or "")
        return [item.strip() for item in raw.split(",") if item.strip()]

    def _configured_client(self) -> tuple[str, str]:
        cid = (getattr(self.settings, "mcp_oauth_client_id", None) or "").strip()
        csec = (getattr(self.settings, "mcp_oauth_client_secret", None) or "").strip()
        if csec:
            return cid, _sha256_hex(csec)
        csec_sha256 = (
            (getattr(self.settings, "mcp_oauth_client_secret_sha256", None) or "").strip().lower()
        )
        return cid, csec_sha256

    def _token_ttl(self) -> int:
        return max(60, int(getattr(self.settings, "mcp_oauth_token_ttl_seconds", 3600)))

    def _refresh_ttl(self) -> int:
        return max(300, int(getattr(self.settings, "mcp_oauth_refresh_ttl_seconds", 30 * 86400)))

    def resolve_base_url(
        self,
        *,
        request_base_url: str,
        forwarded_proto: str = "",
        forwarded_host: str = "",
    ) -> str:
        explicit = _normalize_base_url(
            getattr(self.settings, "mcp_oauth_public_base_url", None) or ""
        )
        if explicit:
            return explicit
        proto = forwarded_proto.split(",", 1)[0].strip().lower()
        host = forwarded_host.split(",", 1)[0].strip()
        if proto and host:
            return _normalize_base_url(f"{proto}://{host}")
        return _normalize_base_url(request_base_url)

    def protected_resource_metadata(
        self,
        base_url: str,
        resource_path: str = "/mcp",
    ) -> dict[str, Any]:
        """构建符合 RFC 9728 的受保护资源元数据文档。"""
        base = _normalize_base_url(base_url)
        clean_path = "/" + resource_path.strip("/") if resource_path.strip("/") else ""
        meta: dict[str, Any] = {
            "resource": f"{base}{clean_path}",
            "authorization_servers": [base],
            "bearer_methods_supported": ["header"],
            "scopes_supported": list(DEFAULT_SCOPES),
        }
        if self._api_docs_enabled:
            meta["resource_documentation"] = f"{base}/docs"
        return meta

    def authorization_server_metadata(self, base_url: str) -> dict[str, Any]:
        """构建符合 RFC 8414 的授权服务器元数据文档。"""
        base = _normalize_base_url(base_url)
        meta: dict[str, Any] = {
            "issuer": base,
            "authorization_endpoint": f"{base}/oauth/authorize",
            "token_endpoint": f"{base}/oauth/token",
            "revocation_endpoint": f"{base}/oauth/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": [
                "client_secret_post",
                "client_secret_basic",
                "none",
            ],
            "scopes_supported": list(DEFAULT_SCOPES),
        }
        if self._api_docs_enabled:
            meta["service_documentation"] = f"{base}/docs"
        if self.allow_dcr:
            meta["registration_endpoint"] = f"{base}/oauth/register"
        return meta

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        cid = (client_id or "").strip()
        if not cid:
            return None
        conf_id, conf_secret_hash = self._configured_client()
        if conf_id and hmac.compare_digest(cid, conf_id):
            return {
                "client_id": conf_id,
                "client_secret_hash": conf_secret_hash,
                "client_name": "doc-tor Configured MCP Client",
                "redirect_uris": self._extra_redirect_uris(),
                "token_endpoint_auth_method": "client_secret_post" if conf_secret_hash else "none",
                "is_configured": True,
            }
        with self._lock:
            rec = self._state["clients"].get(cid)
            return dict(rec) if isinstance(rec, dict) else None

    def register_client(self, payload: dict[str, Any]) -> dict[str, Any]:
        """执行 RFC 7591 动态客户端注册。"""
        if not self.allow_dcr:
            raise MCPOAuthError(
                "invalid_request",
                "当前服务已禁用动态客户端注册。",
                status_code=403,
            )
        raw_uris = payload.get("redirect_uris")
        if not isinstance(raw_uris, list) or not raw_uris:
            raise MCPOAuthError(
                "invalid_redirect_uri",
                "必须提供至少一个合法的 redirect_uris。",
            )
        extra = self._extra_redirect_uris()
        clean_uris: list[str] = []
        for item in raw_uris:
            uri = str(item or "").strip()
            if not _is_valid_redirect_uri(uri, extra):
                raise MCPOAuthError(
                    "invalid_redirect_uri",
                    f"回调地址不在允许的白名单范围内：{uri}",
                )
            if uri not in clean_uris:
                clean_uris.append(uri)

        auth_method = str(payload.get("token_endpoint_auth_method") or "none").strip()
        if auth_method not in {"none", "client_secret_post", "client_secret_basic"}:
            auth_method = "none"

        client_id = f"mcp_{secrets.token_urlsafe(16)}"
        client_secret = ""
        secret_hash = ""
        if auth_method != "none":
            client_secret = f"mcss_{secrets.token_urlsafe(24)}"
            secret_hash = _sha256_hex(client_secret)

        now = int(time.time())
        record: dict[str, Any] = {
            "client_id": client_id,
            "client_secret_hash": secret_hash,
            "client_name": str(payload.get("client_name") or "MCP Client").strip()[:120],
            "redirect_uris": clean_uris,
            "token_endpoint_auth_method": auth_method,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "created_at": now,
        }
        with self._lock:
            self._state["clients"][client_id] = record
            self._persist_unlocked()

        resp: dict[str, Any] = {
            "client_id": client_id,
            "client_id_issued_at": now,
            "client_name": record["client_name"],
            "redirect_uris": clean_uris,
            "token_endpoint_auth_method": auth_method,
            "grant_types": record["grant_types"],
            "response_types": record["response_types"],
        }
        if client_secret:
            resp["client_secret"] = client_secret
            resp["client_secret_expires_at"] = 0
        return resp

    def validate_authorization_request(
        self,
        *,
        response_type: str,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        code_challenge_method: str,
        scope: str = "",
    ) -> dict[str, Any]:
        """校验 OAuth 2.1 授权请求参数（强制要求 PKCE S256）。"""
        if (response_type or "").strip() != "code":
            raise MCPOAuthError(
                "unsupported_response_type",
                "仅支持 response_type=code（OAuth 2.1 授权码模式）。",
            )
        client = self.get_client(client_id)
        if client is None:
            raise MCPOAuthError("invalid_client", "未识别的 client_id。", status_code=400)

        clean_redirect = (redirect_uri or "").strip()
        extra = self._extra_redirect_uris()
        if not clean_redirect:
            registered = list(client.get("redirect_uris") or [])
            if len(registered) == 1:
                clean_redirect = registered[0]
            else:
                raise MCPOAuthError("invalid_request", "缺少 redirect_uri 参数。")

        registered_uris = list(client.get("redirect_uris") or [])
        if client.get("is_configured"):
            if not _is_valid_redirect_uri(clean_redirect, extra):
                raise MCPOAuthError(
                    "invalid_request",
                    f"回调地址不在允许的白名单内：{clean_redirect}",
                )
        elif clean_redirect not in registered_uris:
            raise MCPOAuthError(
                "invalid_request",
                "redirect_uri 与客户端注册时登记的地址不匹配。",
            )

        clean_challenge = (code_challenge or "").strip()
        clean_method = (code_challenge_method or "").strip()
        is_confidential = bool(client.get("client_secret_hash"))
        if clean_challenge or not is_confidential:
            if not clean_challenge or clean_method != "S256":
                raise MCPOAuthError(
                    "invalid_request",
                    "OAuth 2.1 强制要求 PKCE，必须传入 code_challenge 且 "
                    "code_challenge_method=S256。",
                )
        elif clean_method:
            raise MCPOAuthError(
                "invalid_request",
                "提供 code_challenge_method 时必须同时提供 code_challenge。",
            )

        requested_scopes = [s for s in (scope or "").split() if s]
        effective_scopes = [s for s in requested_scopes if s in DEFAULT_SCOPES] or list(
            DEFAULT_SCOPES
        )
        return {
            "client_id": client_id,
            "redirect_uri": clean_redirect,
            "code_challenge": clean_challenge,
            "code_challenge_method": "S256" if clean_challenge else "",
            "scope": " ".join(effective_scopes),
            "client_name": client.get("client_name") or client_id,
            "client": client,
        }

    def issue_authorization_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        scope: str,
        resource: str = "",
        provided_admin_token: str = "",
    ) -> str:
        """校验管理员授权口令（云端强制必填，禁止免口令签发授权码）。"""
        expected_admin = self.admin_token
        if _is_cloud_run_mode(self.settings) and not expected_admin:
            raise MCPOAuthError(
                "access_denied",
                "云端环境禁止在未配置 DOC_TOR_MCP_OAUTH_ADMIN_TOKEN 时签发授权码。",
                status_code=403,
            )
        if expected_admin and not hmac.compare_digest(
            (provided_admin_token or "").strip(),
            expected_admin,
        ):
            raise MCPOAuthError(
                "access_denied",
                "管理员授权口令不正确，拒绝签发授权码。",
                status_code=403,
            )

        code = f"mcac_{secrets.token_urlsafe(32)}"
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            self._codes[_sha256_hex(code)] = {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": code_challenge,
                "scope": scope,
                "resource": resource,
                "exp": now + AUTH_CODE_TTL_SECONDS,
            }
        return code

    def _authenticate_client(self, client_id: str, client_secret: str) -> dict[str, Any]:
        client = self.get_client(client_id)
        if client is None:
            raise MCPOAuthError("invalid_client", "未识别的 client_id。", status_code=401)
        secret_hash = str(client.get("client_secret_hash") or "")
        if secret_hash:
            provided_hash = _sha256_hex((client_secret or "").strip())
            if not client_secret or not hmac.compare_digest(provided_hash, secret_hash):
                raise MCPOAuthError(
                    "invalid_client",
                    "client_secret 验证失败。",
                    status_code=401,
                )
        return client

    def _mint_token_pair_unlocked(
        self,
        *,
        client_id: str,
        scope: str,
        resource: str,
    ) -> dict[str, Any]:
        now = time.time()
        access_ttl = self._token_ttl()
        refresh_ttl = self._refresh_ttl()
        access_token = self._sign_token(
            prefix="mcat_s",
            typ="access",
            client_id=client_id,
            scope=scope,
            resource=resource,
            now=now,
            ttl=access_ttl,
        )
        refresh_token = self._sign_token(
            prefix="mcrt_s",
            typ="refresh",
            client_id=client_id,
            scope=scope,
            resource=resource,
            now=now,
            ttl=refresh_ttl,
        )
        self._state["access_tokens"][_sha256_hex(access_token)] = {
            "client_id": client_id,
            "scope": scope,
            "resource": resource,
            "exp": now + access_ttl,
        }
        self._state["refresh_tokens"][_sha256_hex(refresh_token)] = {
            "client_id": client_id,
            "scope": scope,
            "resource": resource,
            "exp": now + refresh_ttl,
        }
        self._persist_unlocked()
        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": access_ttl,
            "refresh_token": refresh_token,
            "scope": scope,
        }

    def exchange_code_for_tokens(
        self,
        *,
        code: str,
        client_id: str,
        client_secret: str = "",
        redirect_uri: str = "",
        code_verifier: str = "",
    ) -> dict[str, Any]:
        """校验授权码、客户端凭据与 PKCE code_verifier 后签发令牌对。"""
        clean_code = (code or "").strip()
        if not clean_code:
            raise MCPOAuthError("invalid_request", "缺少 code 参数。")
        clean_verifier = (code_verifier or "").strip()

        client = self._authenticate_client(client_id, client_secret)
        is_confidential = bool(client.get("client_secret_hash"))
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            rec = self._codes.pop(_sha256_hex(clean_code), None)
        if rec is None:
            raise MCPOAuthError("invalid_grant", "授权码无效、已过期或已被使用。")
        if rec["client_id"] != client["client_id"]:
            raise MCPOAuthError("invalid_grant", "授权码与 client_id 不匹配。")
        if redirect_uri and rec["redirect_uri"] != redirect_uri.strip():
            raise MCPOAuthError("invalid_grant", "redirect_uri 与授权请求不一致。")

        expected_challenge = str(rec.get("code_challenge") or "").strip()
        if expected_challenge or not is_confidential:
            if not clean_verifier:
                raise MCPOAuthError("invalid_request", "缺少 PKCE code_verifier 参数。")
            try:
                computed = _pkce_s256_challenge(clean_verifier)
            except UnicodeEncodeError as exc:
                raise MCPOAuthError("invalid_grant", "code_verifier 必须为 ASCII 字符串。") from exc
            if not hmac.compare_digest(computed, expected_challenge):
                raise MCPOAuthError("invalid_grant", "PKCE code_verifier 校验失败。")

        with self._lock:
            return self._mint_token_pair_unlocked(
                client_id=client["client_id"],
                scope=rec["scope"],
                resource=rec.get("resource") or "",
            )

    def refresh_access_token(
        self,
        *,
        refresh_token: str,
        client_id: str,
        client_secret: str = "",
        scope: str = "",
    ) -> dict[str, Any]:
        """使用刷新令牌轮换签发新的访问令牌与刷新令牌（兼容无状态签名令牌跨冷启动刷新）。"""
        clean_rt = (refresh_token or "").strip()
        if not clean_rt:
            raise MCPOAuthError("invalid_request", "缺少 refresh_token 参数。")

        client = self._authenticate_client(client_id, client_secret)
        now = time.time()
        hashed = _sha256_hex(clean_rt)
        with self._lock:
            self._prune_unlocked(now, force_db_prune=True)
            if self._is_token_revoked_unlocked(hashed, now):
                raise MCPOAuthError("invalid_grant", "refresh_token 无效、已过期或已撤销。")
            rec = self._state["refresh_tokens"].pop(hashed, None)
            is_signed = False
            if rec is None:
                signed = self._verify_signed_token(clean_rt, expected_typ="refresh")
                if signed is not None:
                    rec = signed
                    is_signed = True
            if rec is None:
                self._persist_unlocked()
                raise MCPOAuthError("invalid_grant", "refresh_token 无效、已过期或已撤销。")
            if rec["client_id"] != client["client_id"]:
                if not is_signed:
                    self._state["refresh_tokens"][hashed] = rec
                raise MCPOAuthError("invalid_grant", "refresh_token 与 client_id 不匹配。")
            effective_scope = rec["scope"]
            if scope.strip():
                req = set(scope.split())
                granted = set(rec["scope"].split())
                if not req.issubset(granted):
                    if not is_signed:
                        self._state["refresh_tokens"][hashed] = rec
                    raise MCPOAuthError("invalid_scope", "请求范围超出原授权范围。")
                effective_scope = " ".join(sorted(req))
            if clean_rt.startswith("mcrt_s."):
                self._record_revoked_token_unlocked(
                    hashed,
                    float(rec.get("exp") or (now + self._refresh_ttl())),
                    now,
                )
            return self._mint_token_pair_unlocked(
                client_id=client["client_id"],
                scope=effective_scope,
                resource=rec.get("resource") or "",
            )

    def verify_access_token(self, token: str) -> dict[str, Any] | None:
        """校验 Bearer 访问令牌是否有效（支持无状态签名令牌、本地存储令牌与静态 API Token）。"""
        clean = (token or "").strip()
        if not clean:
            return None
        static_api = (getattr(self.settings, "api_token", None) or "").strip()
        if static_api and hmac.compare_digest(clean, static_api):
            return {"client_id": "static_api_token", "scope": " ".join(DEFAULT_SCOPES)}
        now = time.time()
        hashed = _sha256_hex(clean)
        with self._lock:
            self._prune_unlocked(now)
            if self._is_token_revoked_unlocked(hashed, now):
                return None
            rec = self._state["access_tokens"].get(hashed)
            if isinstance(rec, dict):
                return dict(rec)
        return self._verify_signed_token(clean, expected_typ="access")

    def revoke_token(self, token: str) -> bool:
        """撤销指定的访问令牌或刷新令牌（同时写入吊销黑名单以覆盖无状态签名令牌）。"""
        clean = (token or "").strip()
        if not clean:
            return False
        hashed = _sha256_hex(clean)
        now = time.time()
        with self._lock:
            self._prune_unlocked(now, force_db_prune=True)
            removed_a = self._state["access_tokens"].pop(hashed, None) is not None
            removed_r = self._state["refresh_tokens"].pop(hashed, None) is not None
            revoked_signed = False
            for typ in ("access", "refresh"):
                signed = self._verify_signed_token(clean, expected_typ=typ)
                if signed is not None:
                    self._record_revoked_token_unlocked(
                        hashed,
                        float(signed.get("exp") or (now + self._refresh_ttl())),
                        now,
                    )
                    revoked_signed = True
                    break
            if removed_a or removed_r or revoked_signed:
                if removed_a or removed_r or self._db is None:
                    self._persist_unlocked()
                return True
        return False
