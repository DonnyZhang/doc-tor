"""Authentication boundaries for REST gateway, loopback checks, and Firebase ID tokens."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
import jwt
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Request

from doc_tor.config import Settings, is_cloud_run_env

logger = logging.getLogger("uvicorn.error")

AUTH_ERROR_HEADER = "X-DocTor-Auth-Error"
ERR_API_AUTH_REQUIRED = "api_auth_required"
ERR_FIREBASE_TOKEN_EXPIRED = "firebase_token_expired"
ERR_FIREBASE_USER_FORBIDDEN = "firebase_user_forbidden"
ERR_DRIVE_AUTH_REQUIRED = "drive_auth_required"

GOOGLE_FIREBASE_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
)
DEFAULT_CLOCK_SKEW_SECONDS = 60
DEFAULT_CERT_REFRESH_COOLDOWN_SECONDS = 60.0
DEFAULT_CERT_CACHE_TTL_SECONDS = 300.0
MAX_CERT_CACHE_TTL_SECONDS = 86400.0
MAX_FIREBASE_SUB_LENGTH = 128

_PROXY_FORWARD_HEADERS: tuple[str, ...] = (
    "x-forwarded-for",
    "x-forwarded-host",
    "x-real-ip",
    "forwarded",
)
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_LOOPBACK_CLIENT_HOSTS: frozenset[str] = frozenset(
    {"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"}
)
_MAX_AGE_RE = re.compile(r"(?:^|,)\s*max-age\s*=\s*(\d+)\s*(?:,|$)", re.IGNORECASE)

AuthMode = Literal["open_local", "api_token", "firebase_id_token"]


@dataclass(frozen=True, slots=True)
class AuthResult:
    """Outcome of a gateway authentication check."""

    ok: bool
    mode: AuthMode
    status_code: int = 200
    detail: str = ""
    error_code: str = ""
    uid: str = ""
    email: str = ""
    claims: dict[str, Any] = field(default_factory=dict)


def resolve_effective_auth_mode(settings: Settings) -> AuthMode:
    """Resolve effective REST gateway auth mode with Cloud Run fail-closed guards."""
    in_cloud_run = is_cloud_run_env()
    explicit_mode = settings.auth_mode
    api_token = (settings.api_token or "").strip()
    firebase_project_id = (settings.firebase_project_id or "").strip()
    allowed_emails = settings.firebase_allowed_email_set

    if explicit_mode is not None:
        if explicit_mode == "open_local":
            if in_cloud_run:
                raise ValueError(
                    "Cloud Run environment (K_SERVICE) forbids DOC_TOR_AUTH_MODE=open_local; "
                    "configure firebase_id_token or api_token."
                )
            return "open_local"
        if explicit_mode == "api_token":
            if not api_token:
                raise ValueError(
                    "DOC_TOR_AUTH_MODE=api_token requires a non-empty DOC_TOR_API_TOKEN."
                )
            return "api_token"
        if explicit_mode == "firebase_id_token":
            if not firebase_project_id:
                raise ValueError(
                    "DOC_TOR_AUTH_MODE=firebase_id_token requires "
                    "DOC_TOR_FIREBASE_PROJECT_ID."
                )
            if not allowed_emails:
                raise ValueError(
                    "DOC_TOR_AUTH_MODE=firebase_id_token requires a non-empty "
                    "DOC_TOR_FIREBASE_ALLOWED_EMAILS allowlist."
                )
            return "firebase_id_token"
        raise ValueError(f"Unsupported DOC_TOR_AUTH_MODE: {explicit_mode!r}")

    if in_cloud_run:
        if firebase_project_id:
            if not allowed_emails:
                raise ValueError(
                    "Cloud Run Firebase auth requires a non-empty "
                    "DOC_TOR_FIREBASE_ALLOWED_EMAILS allowlist."
                )
            return "firebase_id_token"
        if allowed_emails:
            raise ValueError(
                "DOC_TOR_FIREBASE_ALLOWED_EMAILS is set without DOC_TOR_FIREBASE_PROJECT_ID."
            )
        if api_token:
            return "api_token"
        raise ValueError(
            "Cloud Run environment (K_SERVICE) requires authentication configuration "
            "(DOC_TOR_FIREBASE_PROJECT_ID + DOC_TOR_FIREBASE_ALLOWED_EMAILS or "
            "DOC_TOR_API_TOKEN); refusing to start unauthenticated."
        )

    if firebase_project_id:
        if not allowed_emails:
            raise ValueError(
                "DOC_TOR_FIREBASE_PROJECT_ID requires a non-empty "
                "DOC_TOR_FIREBASE_ALLOWED_EMAILS allowlist."
            )
        return "firebase_id_token"
    if allowed_emails:
        raise ValueError(
            "DOC_TOR_FIREBASE_ALLOWED_EMAILS is set without DOC_TOR_FIREBASE_PROJECT_ID."
        )
    if api_token:
        return "api_token"
    return "open_local"


def build_auth_status_payload(auth_mode: AuthMode) -> dict[str, Any]:
    """Build public read-only auth status payload without secrets, emails, or paths."""
    if auth_mode == "open_local":
        return {"auth_mode": "open_local", "auth_required": False, "methods": []}
    return {
        "auth_mode": auth_mode,
        "auth_required": True,
        "methods": [auth_mode],
    }


def _extract_host_without_port(raw_host: str) -> str:
    """Parse an HTTP Host header strictly into a lowercase hostname without port."""
    cleaned = (raw_host or "").strip().lower()
    if not cleaned:
        return ""
    if any(ch in cleaned for ch in (" ", "\t", ",", "@", "/", "\\", "?", "#")):
        return ""
    if cleaned.startswith("["):
        end_bracket = cleaned.find("]")
        if end_bracket <= 1:
            return ""
        host = cleaned[1:end_bracket]
        remainder = cleaned[end_bracket + 1 :]
        if remainder:
            if not remainder.startswith(":"):
                return ""
            port = remainder[1:]
            if not port.isdigit() or not (1 <= int(port) <= 65535):
                return ""
        return host
    if cleaned.count(":") == 1:
        host, port = cleaned.split(":", 1)
        if not host or not port.isdigit() or not (1 <= int(port) <= 65535):
            return ""
        return host
    if cleaned.count(":") > 1:
        # Bare IPv6 literal without brackets (e.g. "::1")
        return cleaned
    return cleaned


def is_strict_loopback_request(request: Request) -> bool:
    """Allow open_local traffic only for direct loopback requests without proxy headers."""
    if is_cloud_run_env():
        return False
    for header_name in _PROXY_FORWARD_HEADERS:
        if request.headers.get(header_name) is not None:
            return False

    host = _extract_host_without_port(request.headers.get("host", ""))
    if not host:
        return False

    client_host = (request.client.host if request.client else "").strip().lower()
    if client_host == "testclient":
        return host in _LOOPBACK_HOSTS or host == "testserver"
    return client_host in _LOOPBACK_CLIENT_HOSTS and host in _LOOPBACK_HOSTS


def _parse_cache_max_age(
    cache_control: str | None,
    fallback_seconds: float,
    *,
    max_ttl_seconds: float = MAX_CERT_CACHE_TTL_SECONDS,
) -> float:
    safe_fallback = min(max(0.0, float(fallback_seconds)), max_ttl_seconds)
    if not cache_control:
        return safe_fallback
    match = _MAX_AGE_RE.search(cache_control)
    if not match:
        return safe_fallback
    try:
        max_age = int(match.group(1))
    except ValueError:
        return safe_fallback
    if max_age == 0:
        return 0.0
    if max_age < 0:
        return safe_fallback
    return float(min(max_age, int(max_ttl_seconds)))


def _load_rsa_public_key_from_pem(pem_text: str) -> rsa.RSAPublicKey | None:
    if not isinstance(pem_text, str):
        return None
    pem_bytes = pem_text.strip().encode("utf-8")
    if not pem_bytes:
        return None
    try:
        cert = x509.load_pem_x509_certificate(pem_bytes)
        key = cert.public_key()
        return key if isinstance(key, rsa.RSAPublicKey) else None
    except (ValueError, TypeError, UnsupportedAlgorithm):
        pass
    try:
        key = serialization.load_pem_public_key(pem_bytes)
        return key if isinstance(key, rsa.RSAPublicKey) else None
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return None


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


@dataclass
class _InFlightRefresh:
    """单飞公钥刷新状态对象，用于在锁外协调并发刷新请求。"""

    event: threading.Event = field(default_factory=threading.Event)
    certs: dict[str, rsa.RSAPublicKey] | None = None


class FirebaseIDTokenVerifier:
    """Verify Firebase RS256 ID tokens against Google public X.509 certificates."""

    def __init__(
        self,
        *,
        project_id: str,
        allowed_emails: Iterable[str],
        certs_url: str = GOOGLE_FIREBASE_CERTS_URL,
        transport: httpx.BaseTransport | None = None,
        http_client: httpx.Client | None = None,
        clock: Callable[[], float] | None = None,
        leeway_seconds: int = DEFAULT_CLOCK_SKEW_SECONDS,
        refresh_cooldown_seconds: float = DEFAULT_CERT_REFRESH_COOLDOWN_SECONDS,
        default_cache_ttl_seconds: float = DEFAULT_CERT_CACHE_TTL_SECONDS,
        timeout: float = 10.0,
    ) -> None:
        cleaned_project = (project_id or "").strip()
        if not cleaned_project:
            raise ValueError("Firebase project_id must not be empty.")
        normalized_emails = frozenset(
            str(email).strip().lower() for email in allowed_emails if str(email).strip()
        )
        if not normalized_emails:
            raise ValueError("Firebase allowed_emails must not be empty.")

        self.project_id = cleaned_project
        self.expected_issuer = f"https://securetoken.google.com/{cleaned_project}"
        self.allowed_emails = normalized_emails
        self.certs_url = certs_url
        self._transport = transport
        self._http_client = http_client
        self._clock = clock or time.monotonic
        self.leeway_seconds = max(0, int(leeway_seconds))
        self.refresh_cooldown_seconds = max(0.0, float(refresh_cooldown_seconds))
        self.default_cache_ttl_seconds = max(1.0, float(default_cache_ttl_seconds))
        self.timeout = timeout

        self._lock = threading.Lock()
        self._certs: dict[str, rsa.RSAPublicKey] = {}
        self._expires_at: float = 0.0
        self._last_successful_fetch_at: float | None = None
        self._last_unknown_kid_refresh_at: float | None = None
        self._inflight_refresh: _InFlightRefresh | None = None

    def _fetch_certs(self) -> tuple[dict[str, rsa.RSAPublicKey], float] | None:
        try:
            if self._http_client is not None:
                resp = self._http_client.get(self.certs_url, timeout=self.timeout)
            else:
                client_kwargs: dict[str, Any] = {"timeout": self.timeout}
                if self._transport is not None:
                    client_kwargs["transport"] = self._transport
                with httpx.Client(**client_kwargs) as client:
                    resp = client.get(self.certs_url)
            if resp.status_code != 200:
                logger.warning("firebase_certs_fetch_failed status=%d", resp.status_code)
                return None
            payload = resp.json()
            if not isinstance(payload, dict):
                logger.warning("firebase_certs_invalid_payload type=%s", type(payload).__name__)
                return None
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("firebase_certs_fetch_error error=%s", type(exc).__name__)
            return None

        parsed: dict[str, rsa.RSAPublicKey] = {}
        for kid, pem in payload.items():
            if not isinstance(kid, str) or not kid.strip() or not isinstance(pem, str):
                continue
            key = _load_rsa_public_key_from_pem(pem)
            if key is not None:
                parsed[kid.strip()] = key
        if not parsed:
            logger.warning("firebase_certs_empty_after_parse")
            return None

        ttl = _parse_cache_max_age(
            resp.headers.get("cache-control"),
            self.default_cache_ttl_seconds,
        )
        return parsed, ttl

    def _can_force_refresh_unknown_kid_unlocked(self, now: float) -> bool:
        """仅针对有效缓存内未知 kid 强制刷新施加冷却，不阻断正常 max-age 到期刷新。"""
        candidates = [
            ts
            for ts in (self._last_successful_fetch_at, self._last_unknown_kid_refresh_at)
            if ts is not None
        ]
        if not candidates:
            return True
        return (now - max(candidates)) >= self.refresh_cooldown_seconds

    def _get_public_key(self, kid: str) -> rsa.RSAPublicKey | None:
        now = self._clock()
        inflight: _InFlightRefresh | None = None
        is_leader = False
        refresh_reason_expired = False

        # 短锁读取缓存或认领单飞刷新任务，确保缓存命中请求不被慢网络刷新阻塞。
        with self._lock:
            cache_valid = bool(self._certs) and now < self._expires_at
            if cache_valid:
                cached = self._certs.get(kid)
                if cached is not None:
                    return cached
                if self._inflight_refresh is not None:
                    inflight = self._inflight_refresh
                else:
                    if not self._can_force_refresh_unknown_kid_unlocked(now):
                        return None
                    self._last_unknown_kid_refresh_at = now
                    inflight = _InFlightRefresh()
                    self._inflight_refresh = inflight
                    is_leader = True
                    refresh_reason_expired = False
            else:
                if self._inflight_refresh is not None:
                    inflight = self._inflight_refresh
                else:
                    inflight = _InFlightRefresh()
                    self._inflight_refresh = inflight
                    is_leader = True
                    refresh_reason_expired = True

        assert inflight is not None
        if is_leader:
            fetched: tuple[dict[str, rsa.RSAPublicKey], float] | None = None
            try:
                fetched = self._fetch_certs()
            finally:
                completed_at = self._clock()
                with self._lock:
                    if fetched is not None:
                        certs, ttl = fetched
                        self._certs = certs
                        self._expires_at = completed_at + ttl
                        self._last_successful_fetch_at = completed_at
                        inflight.certs = certs
                    else:
                        if refresh_reason_expired or completed_at >= self._expires_at:
                            # 过期或初始拉取失败时严格清空旧缓存，确保默认拒绝（Fail-Closed）。
                            self._certs = {}
                            self._expires_at = 0.0
                        inflight.certs = None
                    if self._inflight_refresh is inflight:
                        self._inflight_refresh = None
                    inflight.event.set()
            return inflight.certs.get(kid) if inflight.certs else None

        wait_timeout = max(1.0, float(self.timeout) + 1.0)
        if not inflight.event.wait(timeout=wait_timeout):
            return None
        return inflight.certs.get(kid) if inflight.certs else None

    @staticmethod
    def _unauthorized(error_code: str = ERR_API_AUTH_REQUIRED) -> AuthResult:
        return AuthResult(
            ok=False,
            mode="firebase_id_token",
            status_code=401,
            detail="Unauthorized",
            error_code=error_code,
        )

    @staticmethod
    def _forbidden() -> AuthResult:
        return AuthResult(
            ok=False,
            mode="firebase_id_token",
            status_code=403,
            detail="Forbidden",
            error_code=ERR_FIREBASE_USER_FORBIDDEN,
        )

    def verify(self, token: str) -> AuthResult:
        """Validate a Firebase ID Token strictly with RS256 and verified email allowlist."""
        raw = (token or "").strip()
        if not raw or raw.count(".") != 2:
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        try:
            header = jwt.get_unverified_header(raw)
        except jwt.PyJWTError:
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        if header.get("alg") != "RS256":
            return self._unauthorized(ERR_API_AUTH_REQUIRED)
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid.strip():
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        public_key = self._get_public_key(kid.strip())
        if public_key is None:
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        try:
            claims = jwt.decode(
                raw,
                key=public_key,
                algorithms=["RS256"],
                audience=self.project_id,
                issuer=self.expected_issuer,
                leeway=self.leeway_seconds,
                options={
                    "require": ["exp", "iat", "sub", "aud", "iss"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iat": True,
                    "verify_aud": True,
                    "verify_iss": True,
                },
            )
        except jwt.ExpiredSignatureError:
            try:
                unverified_claims = jwt.decode(raw, options={"verify_signature": False})
                raw_exp = (
                    unverified_claims.get("exp") if isinstance(unverified_claims, dict) else None
                )
            except jwt.PyJWTError:
                return self._unauthorized(ERR_API_AUTH_REQUIRED)
            if not _is_positive_int(raw_exp):
                return self._unauthorized(ERR_API_AUTH_REQUIRED)
            return self._unauthorized(ERR_FIREBASE_TOKEN_EXPIRED)
        except jwt.PyJWTError:
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        if claims.get("aud") != self.project_id or claims.get("iss") != self.expected_issuer:
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        exp = claims.get("exp")
        if not _is_positive_int(exp):
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        sub = claims.get("sub")
        if (
            not isinstance(sub, str)
            or not sub
            or any(ch.isspace() for ch in sub)
            or len(sub) > MAX_FIREBASE_SUB_LENGTH
        ):
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        wall_now = time.time()
        iat = claims.get("iat")
        if not _is_positive_int(iat) or iat > wall_now + self.leeway_seconds:
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        auth_time = claims.get("auth_time")
        if not _is_positive_int(auth_time) or auth_time > wall_now + self.leeway_seconds:
            return self._unauthorized(ERR_API_AUTH_REQUIRED)

        email_verified = claims.get("email_verified")
        raw_email = claims.get("email")
        if email_verified is not True or not isinstance(raw_email, str):
            return self._forbidden()
        normalized_email = raw_email.strip().lower()
        if not normalized_email or normalized_email not in self.allowed_emails:
            return self._forbidden()

        return AuthResult(
            ok=True,
            mode="firebase_id_token",
            status_code=200,
            uid=sub,
            email=normalized_email,
            claims=dict(claims),
        )
