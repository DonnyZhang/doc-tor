"""Offline tests for Issue #40 layered authentication and security baselines."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

from doc_tor.api.app import create_app
from doc_tor.api.auth import (
    AUTH_ERROR_HEADER,
    ERR_API_AUTH_REQUIRED,
    ERR_DRIVE_AUTH_REQUIRED,
    ERR_FIREBASE_TOKEN_EXPIRED,
    ERR_FIREBASE_USER_FORBIDDEN,
    GOOGLE_FIREBASE_CERTS_URL,
    FirebaseIDTokenVerifier,
    _load_rsa_public_key_from_pem,
    _parse_cache_max_age,
    is_strict_loopback_request,
)
from doc_tor.config import Settings
from doc_tor.mcp.oauth import MCPOAuthError, MCPOAuthServer
from doc_tor.models.document import Document, DocumentFormat, utc_now
from doc_tor.models.drive import DriveItemStatus, DriveSyncItem, DriveWatchConfig
from doc_tor.storage.drive_providers import (
    GoogleDriveRestProvider,
    LocalMirrorDisabledError,
    resolve_drive_provider,
)

DEMO_PROJECT_ID = "demo-firebase-project"
DEMO_ISSUER = f"https://securetoken.google.com/{DEMO_PROJECT_ID}"
DEMO_OWNER_EMAIL = "owner@example.com"
DEMO_OTHER_EMAIL = "other@example.com"
DEMO_API_TOKEN = "<demo-api-token>"
DEMO_ADMIN_TOKEN = "<demo-admin-token>"
DEMO_DRIVE_TOKEN = "<demo-drive-token>"


def _generate_rsa_cert_pair(kid: str) -> tuple[rsa.RSAPrivateKey, str, str]:
    """Generate a temporary RSA keypair and self-signed X.509 certificate PEM."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, kid)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(private_key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    return private_key, cert_pem, kid


def _sign_firebase_token(
    private_key: rsa.RSAPrivateKey,
    kid: str,
    *,
    project_id: str = DEMO_PROJECT_ID,
    issuer: str | None = None,
    audience: Any = None,
    sub: Any = "uid-owner-001",
    email: Any = DEMO_OWNER_EMAIL,
    email_verified: Any = True,
    exp_offset: int = 3600,
    iat_offset: int = -10,
    auth_time_offset: int | None = -20,
    include_auth_time: bool = True,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "iss": issuer if issuer is not None else f"https://securetoken.google.com/{project_id}",
        "aud": audience if audience is not None else project_id,
        "sub": sub,
        "iat": now + iat_offset,
        "exp": now + exp_offset,
        "email": email,
        "email_verified": email_verified,
    }
    if include_auth_time and auth_time_offset is not None:
        payload["auth_time"] = now + auth_time_offset
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": kid})


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _make_alg_none_token(kid: str = "kid-1") -> str:
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "none", "typ": "JWT", "kid": kid}).encode("utf-8"))
    payload = _b64url(
        json.dumps(
            {
                "iss": DEMO_ISSUER,
                "aud": DEMO_PROJECT_ID,
                "sub": "uid-owner-001",
                "iat": now - 10,
                "exp": now + 3600,
                "auth_time": now - 20,
                "email": DEMO_OWNER_EMAIL,
                "email_verified": True,
            }
        ).encode("utf-8")
    )
    return f"{header}.{payload}."


def _make_hs256_confused_token(cert_pem: str, kid: str = "kid-1") -> str:
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode("utf-8"))
    payload = _b64url(
        json.dumps(
            {
                "iss": DEMO_ISSUER,
                "aud": DEMO_PROJECT_ID,
                "sub": "uid-owner-001",
                "iat": now - 10,
                "exp": now + 3600,
                "auth_time": now - 20,
                "email": DEMO_OWNER_EMAIL,
                "email_verified": True,
            }
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(cert_pem.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url(sig)}"


def _build_request(
    *,
    client_host: str,
    host_header: str,
    extra_headers: dict[str, str] | None = None,
) -> Request:
    headers = [(b"host", host_header.encode("latin-1"))]
    for k, v in (extra_headers or {}).items():
        headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/documents",
        "raw_path": b"/api/v1/documents",
        "query_string": b"",
        "headers": headers,
        "client": (client_host, 54321),
        "server": ("127.0.0.1", 8000),
        "scheme": "http",
    }
    return Request(scope)


def _mock_verifier_bundle(
    *,
    certs_map: dict[str, str],
    allowed_emails: list[str] | tuple[str, ...] = (DEMO_OWNER_EMAIL,),
    max_age: int = 120,
    clock_box: list[float] | None = None,
) -> tuple[FirebaseIDTokenVerifier, list[int]]:
    calls = [0]
    clock_state = clock_box if clock_box is not None else [1000.0]

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == GOOGLE_FIREBASE_CERTS_URL
        calls[0] += 1
        return httpx.Response(
            200,
            json=dict(certs_map),
            headers={"Cache-Control": f"public, max-age={max_age}, must-revalidate"},
        )

    verifier = FirebaseIDTokenVerifier(
        project_id=DEMO_PROJECT_ID,
        allowed_emails=allowed_emails,
        transport=httpx.MockTransport(handler),
        clock=lambda: clock_state[0],
        refresh_cooldown_seconds=60.0,
    )
    return verifier, calls


def _mock_drive_downloads(
    monkeypatch: pytest.MonkeyPatch,
    *,
    file_specs: dict[str, dict[str, Any]],
    stream_calls: list[str] | None = None,
) -> None:
    recorded_streams = stream_calls if stream_calls is not None else []

    def handler(request: httpx.Request) -> httpx.Response:
        parsed = urlparse(str(request.url))
        qs = parse_qs(parsed.query)
        if request.headers.get("authorization") != f"Bearer {DEMO_DRIVE_TOKEN}":
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})
        if request.method == "GET" and parsed.path.startswith("/drive/v3/files/"):
            fid = parsed.path.rsplit("/", 1)[-1]
            spec = file_specs.get(fid)
            if spec is None:
                return httpx.Response(404, json={"error": {"message": "Not found"}})
            if qs.get("alt") == ["media"]:
                recorded_streams.append(fid)
                resp_headers = {"content-type": spec["mime_type"]}
                if "content_length_header" in spec:
                    resp_headers["content-length"] = str(spec["content_length_header"])
                if spec.get("stream_chunks"):
                    chunks = spec["stream_chunks"]

                    class _ChunkStream(httpx.SyncByteStream):
                        def __iter__(self):
                            yield from chunks

                    return httpx.Response(200, stream=_ChunkStream(), headers=resp_headers)
                return httpx.Response(200, content=spec["content"], headers=resp_headers)
            meta = {
                "id": fid,
                "name": spec["name"],
                "mimeType": spec["mime_type"],
            }
            if "meta_size" in spec:
                meta["size"] = str(spec["meta_size"])
            return httpx.Response(200, json=meta)
        return httpx.Response(404, json={"error": {"message": "Unhandled"}})

    orig_init = GoogleDriveRestProvider.__init__

    def _patched_init(self: GoogleDriveRestProvider, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handler)
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(GoogleDriveRestProvider, "__init__", _patched_init)


def test_settings_rejects_hybrid_and_normalizes_blank_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    with pytest.raises(ValidationError):
        Settings(data_dir=tmp_path / "bad", auth_mode="hybrid")  # type: ignore[arg-type]

    blank = Settings(
        data_dir=tmp_path / "blank",
        auth_mode="",  # type: ignore[arg-type]
        firebase_project_id="   ",
        firebase_allowed_emails=" Owner@Example.com , , second@example.com ",
        cors_allow_origins="  ",
        allow_local_mirror="",  # type: ignore[arg-type]
        enable_api_docs="",  # type: ignore[arg-type]
    )
    assert blank.auth_mode is None
    assert blank.firebase_project_id is None
    assert blank.firebase_allowed_email_set == frozenset(
        {"owner@example.com", "second@example.com"}
    )
    assert blank.cors_allow_origin_list == ["*"]
    assert blank.effective_allow_local_mirror is True
    assert blank.effective_enable_api_docs is True
    assert blank.max_proxy_download_bytes == 25 * 1024 * 1024

    monkeypatch.setenv("K_SERVICE", "demo-service")
    assert blank.effective_allow_local_mirror is False
    assert blank.effective_enable_api_docs is False


def test_open_local_loopback_proxy_headers_and_cloud_run_fail_closed(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/api/v1/documents").status_code == 200
        for host in ("127.0.0.1:8000", "localhost:8000", "[::1]:8000"):
            assert client.get("/api/v1/documents", headers={"Host": host}).status_code == 200

        for proxy_header in (
            {"X-Forwarded-For": "203.0.113.10"},
            {"X-Forwarded-Host": "public.example.com"},
            {"X-Real-IP": "198.51.100.2"},
            {"Forwarded": "for=203.0.113.10"},
        ):
            r = client.get("/api/v1/documents", headers=proxy_header)
            assert r.status_code == 401
            assert r.json()["code"] == ERR_API_AUTH_REQUIRED
            assert r.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

        for evil_host in ("evil.example.com", "127.0.0.1.evil.com", "localhost:bad"):
            r = client.get("/api/v1/documents", headers={"Host": evil_host})
            assert r.status_code == 401
            assert r.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

    # Direct unit checks for real TCP clients vs TestClient
    assert is_strict_loopback_request(
        _build_request(client_host="127.0.0.1", host_header="127.0.0.1:8000")
    )
    assert is_strict_loopback_request(
        _build_request(client_host="::1", host_header="[::1]:8000")
    )
    assert not is_strict_loopback_request(
        _build_request(client_host="127.0.0.1", host_header="testserver")
    )
    assert not is_strict_loopback_request(
        _build_request(client_host="203.0.113.99", host_header="127.0.0.1:8000")
    )
    assert is_strict_loopback_request(
        _build_request(client_host="testclient", host_header="testserver")
    )
    assert not is_strict_loopback_request(
        _build_request(
            client_host="testclient",
            host_header="testserver",
            extra_headers={"X-Forwarded-For": "1.2.3.4"},
        )
    )

    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    assert not is_strict_loopback_request(
        _build_request(client_host="127.0.0.1", host_header="127.0.0.1:8000")
    )
    with pytest.raises(ValueError, match="K_SERVICE"):
        create_app(settings)
    with pytest.raises(ValueError, match="open_local"):
        create_app(settings.model_copy(update={"auth_mode": "open_local"}))


def test_api_token_mode_guards_ingest_captured_and_v2_routes(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    with pytest.raises(ValueError, match="DOC_TOR_API_TOKEN"):
        create_app(settings.model_copy(update={"auth_mode": "api_token", "api_token": ""}))

    app = create_app(settings.model_copy(update={"api_token": DEMO_API_TOKEN}))
    with TestClient(app) as client:
        for bad_headers in (
            {},
            {"Authorization": "Bearer wrong-token"},
            {"Authorization": f"Basic {DEMO_API_TOKEN}"},
        ):
            r1 = client.get("/api/v1/documents", headers=bad_headers)
            assert r1.status_code == 401
            assert r1.json() == {"detail": "Unauthorized", "code": ERR_API_AUTH_REQUIRED}
            assert r1.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

            r2 = client.get("/api/v2/ontologies/summary", headers=bad_headers)
            assert r2.status_code == 401
            assert r2.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

        r_head = client.head("/api/v1/documents")
        assert r_head.status_code == 401
        assert r_head.content == b""
        assert r_head.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

        payload = {
            "url": "https://example.com/notes/auth-check",
            "payload_kind": "markdown",
            "title": "Auth Check Note",
            "markdown": "# Auth Check\n\nProtected ingest payload.",
            "compile_wiki": False,
            "save_to_drive": False,
            "defer_ontology": True,
        }
        assert client.post("/api/v1/documents/ingest-captured", json=payload).status_code == 401

        auth_headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
        ok = client.post("/api/v1/documents/ingest-captured", headers=auth_headers, json=payload)
        assert ok.status_code == 200, ok.text
        assert client.get("/api/v2/ontologies/summary", headers=auth_headers).status_code == 200


def test_firebase_id_token_verification_fail_closed_and_strict_claims(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv1, cert1, kid1 = _generate_rsa_cert_pair("kid-1")
    priv_other, _, _ = _generate_rsa_cert_pair("kid-other")
    certs_map = {kid1: cert1}
    verifier, _ = _mock_verifier_bundle(
        certs_map=certs_map,
        allowed_emails=[f"  {DEMO_OWNER_EMAIL.upper()}  "],
    )

    # Startup fail-closed when project_id or allowed_emails is missing
    with pytest.raises(ValueError, match="DOC_TOR_FIREBASE_PROJECT_ID"):
        create_app(
            settings.model_copy(
                update={
                    "auth_mode": "firebase_id_token",
                    "firebase_project_id": "",
                    "firebase_allowed_emails": DEMO_OWNER_EMAIL,
                }
            )
        )
    with pytest.raises(ValueError, match="DOC_TOR_FIREBASE_ALLOWED_EMAILS"):
        create_app(
            settings.model_copy(
                update={
                    "auth_mode": "firebase_id_token",
                    "firebase_project_id": DEMO_PROJECT_ID,
                    "firebase_allowed_emails": " , ",
                }
            )
        )

    # Cloud Run with both Firebase project ID and api_token MUST stay pure firebase_id_token
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    fb_settings = settings.model_copy(
        update={
            "firebase_project_id": DEMO_PROJECT_ID,
            "firebase_allowed_emails": f" {DEMO_OWNER_EMAIL.upper()} ",
            "api_token": DEMO_API_TOKEN,
        }
    )
    app = create_app(fb_settings, firebase_verifier=verifier)
    assert app.state.auth_mode == "firebase_id_token"

    with TestClient(app) as client:
        # Missing / static api_token / malformed
        for headers in (
            {},
            {"Authorization": f"Bearer {DEMO_API_TOKEN}"},
            {"Authorization": "Bearer not-a-jwt"},
            {"Authorization": f"Bearer {_make_alg_none_token(kid1)}"},
            {"Authorization": f"Bearer {_make_hs256_confused_token(cert1, kid1)}"},
        ):
            r = client.get("/api/v1/documents", headers=headers)
            assert r.status_code == 401
            assert r.json()["code"] == ERR_API_AUTH_REQUIRED
            assert r.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

        # Tampered signature (signed with wrong RSA key)
        wrong_sig = _sign_firebase_token(priv_other, kid1)
        r_sig = client.get("/api/v1/documents", headers={"Authorization": f"Bearer {wrong_sig}"})
        assert r_sig.status_code == 401
        assert r_sig.json()["code"] == ERR_API_AUTH_REQUIRED

        # Expired token -> firebase_token_expired
        expired = _sign_firebase_token(priv1, kid1, exp_offset=-120, iat_offset=-300)
        r_exp = client.get("/api/v1/documents", headers={"Authorization": f"Bearer {expired}"})
        assert r_exp.status_code == 401
        assert r_exp.json()["code"] == ERR_FIREBASE_TOKEN_EXPIRED
        assert r_exp.headers.get(AUTH_ERROR_HEADER) == ERR_FIREBASE_TOKEN_EXPIRED

        # Wrong aud (including list aud), wrong iss, future iat/auth_time, missing/bad claims
        bad_tokens = [
            _sign_firebase_token(priv1, kid1, audience="other-project"),
            _sign_firebase_token(priv1, kid1, audience=[DEMO_PROJECT_ID]),
            _sign_firebase_token(priv1, kid1, issuer="https://securetoken.google.com/other-project"),
            _sign_firebase_token(priv1, kid1, iat_offset=180),
            _sign_firebase_token(priv1, kid1, auth_time_offset=180),
            _sign_firebase_token(priv1, kid1, include_auth_time=False),
            _sign_firebase_token(priv1, kid1, sub=""),
            _sign_firebase_token(priv1, kid1, sub="u" * 129),
            _sign_firebase_token(priv1, kid1, sub=" uid-space "),
        ]
        for bad_tok in bad_tokens:
            r_bad = client.get("/api/v1/documents", headers={"Authorization": f"Bearer {bad_tok}"})
            assert r_bad.status_code == 401
            assert r_bad.json()["code"] == ERR_API_AUTH_REQUIRED

        # Verified email not in allowlist -> 403
        other_tok = _sign_firebase_token(priv1, kid1, email=DEMO_OTHER_EMAIL, email_verified=True)
        r_other = client.get("/api/v1/documents", headers={"Authorization": f"Bearer {other_tok}"})
        assert r_other.status_code == 403
        assert r_other.json() == {"detail": "Forbidden", "code": ERR_FIREBASE_USER_FORBIDDEN}
        assert r_other.headers.get(AUTH_ERROR_HEADER) == ERR_FIREBASE_USER_FORBIDDEN

        # Allowlisted email but unverified or non-boolean -> 403
        for verified_val in (False, "true", 1, None):
            unverified_tok = _sign_firebase_token(
                priv1, kid1, email=DEMO_OWNER_EMAIL, email_verified=verified_val
            )
            r_unv = client.get(
                "/api/v1/documents", headers={"Authorization": f"Bearer {unverified_tok}"}
            )
            assert r_unv.status_code == 403
            assert r_unv.json()["code"] == ERR_FIREBASE_USER_FORBIDDEN

        # Valid verified allowlisted email with mixed case -> 200
        good_tok = _sign_firebase_token(
            priv1,
            kid1,
            email="  OWNER@Example.COM ",
            email_verified=True,
        )
        r_ok = client.get("/api/v1/documents", headers={"Authorization": f"Bearer {good_tok}"})
        assert r_ok.status_code == 200


def test_firebase_cert_caching_and_kid_rotation_cooldown() -> None:
    priv1, cert1, kid1 = _generate_rsa_cert_pair("kid-1")
    priv2, cert2, kid2 = _generate_rsa_cert_pair("kid-2")
    certs_map = {kid1: cert1}
    clock_box = [1000.0]
    verifier, calls = _mock_verifier_bundle(
        certs_map=certs_map,
        allowed_emails=[DEMO_OWNER_EMAIL],
        max_age=300,
        clock_box=clock_box,
    )

    tok1 = _sign_firebase_token(priv1, kid1)
    tok2 = _sign_firebase_token(priv2, kid2)

    # First verify fetches certs once; second hits cache
    assert verifier.verify(tok1).ok is True
    assert verifier.verify(tok1).ok is True
    assert calls[0] == 1

    # Rotate server cert to kid-2, still inside 60s refresh cooldown -> must not refetch
    certs_map[kid2] = cert2
    clock_box[0] = 1030.0
    res_cooldown = verifier.verify(tok2)
    assert res_cooldown.ok is False
    assert res_cooldown.status_code == 401
    assert calls[0] == 1

    # Advance past 60s cooldown -> single forced refresh discovers kid-2 and succeeds
    clock_box[0] = 1061.0
    res_rotated = verifier.verify(tok2)
    assert res_rotated.ok is True
    assert res_rotated.email == DEMO_OWNER_EMAIL
    assert calls[0] == 2


def test_dual_layer_401_headers_public_routes_and_docs_switch(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)

    # open_local auth status
    with TestClient(create_app(settings)) as client:
        st = client.get("/api/v1/auth/status")
        assert st.status_code == 200
        assert st.json() == {"auth_mode": "open_local", "auth_required": False, "methods": []}

    # api_token auth status + dual-layer 401 distinction
    token_settings = settings.model_copy(update={"api_token": DEMO_API_TOKEN})
    with TestClient(create_app(token_settings)) as client:
        st = client.get("/api/v1/auth/status")
        assert st.status_code == 200
        assert st.json() == {
            "auth_mode": "api_token",
            "auth_required": True,
            "methods": ["api_token"],
        }
        gw_401 = client.get("/api/v1/drive/storage/about")
        assert gw_401.status_code == 401
        assert gw_401.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED
        assert gw_401.json()["code"] == ERR_API_AUTH_REQUIRED

        drv_401 = client.get(
            "/api/v1/drive/storage/about",
            headers={"Authorization": f"Bearer {DEMO_API_TOKEN}"},
        )
        assert drv_401.status_code == 401
        assert drv_401.headers.get(AUTH_ERROR_HEADER) == ERR_DRIVE_AUTH_REQUIRED
        assert drv_401.json()["detail"]["code"] == ERR_DRIVE_AUTH_REQUIRED

    # Upstream Drive 401 mapped via map_drive_http_error keeps drive_auth_required header
    _mock_drive_downloads(
        monkeypatch,
        file_specs={"1File_01": {"name": "a.txt", "mime_type": "text/plain", "content": b"hi"}},
    )
    with TestClient(create_app(token_settings)) as client:
        upstream_401 = client.get(
            "/api/v1/drive/storage/files/1File_01/download",
            headers={
                "Authorization": f"Bearer {DEMO_API_TOKEN}",
                "X-DocTor-Drive-Token": "expired-drive-token",
            },
        )
        assert upstream_401.status_code == 401
        assert upstream_401.headers.get(AUTH_ERROR_HEADER) == ERR_DRIVE_AUTH_REQUIRED
        assert upstream_401.json()["detail"]["code"] == ERR_DRIVE_AUTH_REQUIRED

    # firebase_id_token mode: public routes stay open; docs disabled on Cloud Run
    _, cert1, kid1 = _generate_rsa_cert_pair("kid-1")
    verifier, _ = _mock_verifier_bundle(certs_map={kid1: cert1})
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    fb_app = create_app(
        settings.model_copy(
            update={
                "firebase_project_id": DEMO_PROJECT_ID,
                "firebase_allowed_emails": DEMO_OWNER_EMAIL,
            }
        ),
        firebase_verifier=verifier,
    )
    with TestClient(fb_app) as client:
        st = client.get("/api/v1/auth/status")
        assert st.status_code == 200
        assert st.json() == {
            "auth_mode": "firebase_id_token",
            "auth_required": True,
            "methods": ["firebase_id_token"],
        }
        assert DEMO_OWNER_EMAIL not in st.text
        assert DEMO_PROJECT_ID not in st.text

        for pub_path in ("/health", "/", "/manifest.webmanifest", "/sw.js"):
            assert client.get(pub_path).status_code == 200, pub_path
        assert client.get("/share", follow_redirects=False).status_code == 302
        assert (
            client.options(
                "/api/v1/documents",
                headers={
                    "Origin": "https://tauri.localhost",
                    "Access-Control-Request-Method": "GET",
                },
            ).status_code
            == 200
        )
        cb_resp = client.get("/api/v1/drive/oauth/callback", params={"error": "access_denied"})
        assert cb_resp.status_code == 403
        assert cb_resp.json()["detail"]["code"] == "drive_server_oauth_disabled"

        for docs_path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(docs_path).status_code == 404, docs_path


def test_local_mirror_disabled_proxy_size_cap_and_exact_cors(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    local_dir = tmp_path / "mirror"
    local_dir.mkdir()
    allowed_origin = "https://app.example.com"
    blocked_origin = "https://evil.example.com"

    stream_calls: list[str] = []
    _mock_drive_downloads(
        monkeypatch,
        file_specs={
            "1OkFile": {
                "name": "ok.png",
                "mime_type": "image/png",
                "meta_size": 512,
                "content": b"\x89PNG" + b"0" * 508,
            },
            "1MetaBig": {
                "name": "big.bin",
                "mime_type": "application/octet-stream",
                "meta_size": 2048,
                "content": b"x" * 2048,
            },
            "1HeaderBig": {
                "name": "hdr.bin",
                "mime_type": "application/octet-stream",
                "content_length_header": 2048,
                "content": b"y" * 2048,
            },
            "1StreamBig": {
                "name": "stream.bin",
                "mime_type": "application/octet-stream",
                "stream_chunks": [b"a" * 600, b"b" * 600],
            },
        },
        stream_calls=stream_calls,
    )

    sec_settings = settings.model_copy(
        update={
            "api_token": DEMO_API_TOKEN,
            "allow_local_mirror": False,
            "enable_api_docs": False,
            "max_proxy_download_bytes": 1024,
            "cors_allow_origins": f"{allowed_origin}, https://tauri.localhost/",
        }
    )
    app = create_app(sec_settings)
    auth_headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    drv_headers = {**auth_headers, "X-DocTor-Drive-Token": DEMO_DRIVE_TOKEN}

    with TestClient(app) as client:
        # local_mirror blocked across test-connection, create_watch, and update_watch
        r_tc = client.post(
            "/api/v1/drive/test-connection",
            headers=auth_headers,
            json={"folder_ref": str(local_dir), "provider": "local_mirror"},
        )
        assert r_tc.status_code == 403
        r_tc_auto = client.post(
            "/api/v1/drive/test-connection",
            headers=auth_headers,
            json={"folder_ref": str(local_dir), "provider": "auto"},
        )
        assert r_tc_auto.status_code == 403
        r_cw = client.post(
            "/api/v1/drive/watches",
            headers=auth_headers,
            json={"name": "m", "folder_ref": str(local_dir), "provider": "local_mirror"},
        )
        assert r_cw.status_code == 403

        # Create valid remote watch, then attempt PATCH to local_mirror -> 403
        r_remote = client.post(
            "/api/v1/drive/watches",
            headers=auth_headers,
            json={"name": "r", "folder_ref": "1RemoteFolderId_0001", "provider": "drive_api"},
        )
        assert r_remote.status_code == 200
        wid = r_remote.json()["id"]
        r_patch = client.patch(
            f"/api/v1/drive/watches/{wid}",
            headers=auth_headers,
            json={"provider": "local_mirror", "folder_ref": str(local_dir)},
        )
        assert r_patch.status_code == 403

        # Proxy download cap enforcement
        r_ok = client.get(
            "/api/v1/drive/storage/files/1OkFile/download?inline=true",
            headers=drv_headers,
        )
        assert r_ok.status_code == 200
        assert r_ok.headers.get("x-content-type-options") == "nosniff"
        assert r_ok.headers.get("cache-control") == "private, max-age=3600"
        assert r_ok.headers.get("content-disposition", "").startswith("inline;")

        r_meta_big = client.get(
            "/api/v1/drive/storage/files/1MetaBig/download",
            headers=drv_headers,
        )
        assert r_meta_big.status_code == 413
        assert "1MetaBig" not in stream_calls

        r_hdr_big = client.get(
            "/api/v1/drive/storage/files/1HeaderBig/download",
            headers=drv_headers,
        )
        assert r_hdr_big.status_code == 413

        r_stream_big = client.get(
            "/api/v1/drive/storage/files/1StreamBig/download",
            headers=drv_headers,
        )
        assert r_stream_big.status_code == 413

        # Exact CORS allowlist & exposed X-DocTor-Auth-Error header on 200 and 401
        r_allow = client.get("/api/v1/auth/status", headers={"Origin": allowed_origin})
        assert r_allow.status_code == 200
        assert r_allow.headers.get("access-control-allow-origin") == allowed_origin
        assert AUTH_ERROR_HEADER.lower() in (
            r_allow.headers.get("access-control-expose-headers", "").lower()
        )

        r_allow_401 = client.get("/api/v1/documents", headers={"Origin": allowed_origin})
        assert r_allow_401.status_code == 401
        assert r_allow_401.headers.get("access-control-allow-origin") == allowed_origin
        assert r_allow_401.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

        r_deny = client.get("/api/v1/auth/status", headers={"Origin": blocked_origin})
        assert r_deny.status_code == 200
        assert r_deny.headers.get("access-control-allow-origin") is None


def test_mcp_rejects_firebase_token_and_cloud_run_requires_admin_token(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv1, cert1, kid1 = _generate_rsa_cert_pair("kid-1")
    verifier, _ = _mock_verifier_bundle(certs_map={kid1: cert1})
    fb_token = _sign_firebase_token(priv1, kid1)

    # 1. MCP without OAuth in firebase_id_token mode MUST reject Firebase ID token
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    fb_settings = settings.model_copy(
        update={
            "firebase_project_id": DEMO_PROJECT_ID,
            "firebase_allowed_emails": DEMO_OWNER_EMAIL,
            "mcp_oauth_enabled": False,
        }
    )
    with TestClient(create_app(fb_settings, firebase_verifier=verifier)) as client:
        r_mcp = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {fb_token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert r_mcp.status_code == 401
        assert r_mcp.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED

    # 2. Cloud Run with mcp_oauth_enabled=true and no explicit admin_token MUST fail startup
    with pytest.raises(ValueError, match="DOC_TOR_MCP_OAUTH_ADMIN_TOKEN"):
        create_app(
            settings.model_copy(
                update={
                    "firebase_project_id": DEMO_PROJECT_ID,
                    "firebase_allowed_emails": DEMO_OWNER_EMAIL,
                    "api_token": DEMO_API_TOKEN,
                    "mcp_oauth_enabled": True,
                    "mcp_oauth_admin_token": "",
                }
            ),
            firebase_verifier=verifier,
        )

    # 3. Runtime guard on issue_authorization_code also rejects empty admin_token in Cloud Run
    monkeypatch.delenv("K_SERVICE", raising=False)
    oauth_server = MCPOAuthServer(
        settings.model_copy(update={"mcp_oauth_enabled": True, "mcp_oauth_admin_token": ""})
    )
    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    assert oauth_server.admin_token == ""
    with pytest.raises(MCPOAuthError) as exc_info:
        oauth_server.issue_authorization_code(
            client_id="demo-client",
            redirect_uri="http://127.0.0.1:9999/cb",
            code_challenge="challenge",
            scope="mcp:read",
            provided_admin_token="",
        )
    assert exc_info.value.status_code == 403

    # 4. Cloud Run with explicit admin_token + MCP OAuth still rejects Firebase ID token on /mcp
    oauth_fb_app = create_app(
        settings.model_copy(
            update={
                "firebase_project_id": DEMO_PROJECT_ID,
                "firebase_allowed_emails": DEMO_OWNER_EMAIL,
                "mcp_oauth_enabled": True,
                "mcp_oauth_admin_token": DEMO_ADMIN_TOKEN,
                "mcp_oauth_signing_key": "demo-mcp-signing-key-0000",
            }
        ),
        firebase_verifier=verifier,
    )
    with TestClient(oauth_fb_app) as client:
        r_mcp_oauth = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {fb_token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert r_mcp_oauth.status_code == 401
        assert "resource_metadata=" in r_mcp_oauth.headers.get("www-authenticate", "")
        assert r_mcp_oauth.headers.get(AUTH_ERROR_HEADER) == ERR_API_AUTH_REQUIRED


def test_p0_1_local_mirror_disabled_full_stack_enforcement(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    local_dir = tmp_path / "blocked_mirror"
    local_dir.mkdir()
    (local_dir / "sample.linkml.yaml").write_text("id: demo\nname: demo\n", encoding="utf-8")

    sec_settings = settings.model_copy(
        update={
            "api_token": DEMO_API_TOKEN,
            "allow_local_mirror": False,
        }
    )

    # 1. 底层工厂 resolve_drive_provider 拦截显式禁用与云端无 settings 兜底
    with pytest.raises(LocalMirrorDisabledError):
        resolve_drive_provider("local_mirror", sec_settings, folder_ref=str(local_dir))
    with pytest.raises(LocalMirrorDisabledError):
        resolve_drive_provider("auto", sec_settings, folder_ref=str(local_dir))
    with monkeypatch.context() as mp:
        mp.setenv("K_SERVICE", "demo-cloud-service")
        with pytest.raises(LocalMirrorDisabledError):
            resolve_drive_provider("local_mirror", None, folder_ref=str(local_dir))
        with pytest.raises(LocalMirrorDisabledError):
            resolve_drive_provider("auto", None, folder_ref=str(local_dir))

    # 2. ensure_default_watch_from_settings 拦截本地目录启动注入
    app = create_app(sec_settings)
    auth_headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    with TestClient(app) as client:
        kb = app.state.kb
        orig_ref = kb.settings.drive_folder_ref
        kb.settings.drive_folder_ref = str(local_dir)
        try:
            with pytest.raises(LocalMirrorDisabledError):
                kb.drive.ensure_default_watch_from_settings()
        finally:
            kb.settings.drive_folder_ref = orig_ref

        # 3. LinkML 列举与同步接口均返回 403 local_mirror_disabled
        r_list = client.get(
            "/api/v1/drive/linkml/files",
            headers=auth_headers,
            params={"folder_id": str(local_dir)},
        )
        assert r_list.status_code == 403
        assert r_list.json()["detail"]["code"] == "local_mirror_disabled"

        r_sync = client.post(
            "/api/v1/drive/linkml/sync",
            headers=auth_headers,
            json={"folder_id": str(local_dir)},
        )
        assert r_sync.status_code == 403
        assert r_sync.json()["detail"]["code"] == "local_mirror_disabled"

        # 4. 预置既有 local_mirror watch 与待处理条目，验证 PATCH/scan/process/upload 全阻断
        now = utc_now()
        watch = DriveWatchConfig(
            id="watch-local-preexisting",
            name="preexisting-local",
            folder_ref=str(local_dir),
            resolved_folder_id=str(local_dir.resolve()),
            folder_url=local_dir.resolve().as_uri(),
            provider="local_mirror",
            enabled=False,
            created_at=now,
            updated_at=now,
        )
        kb.db.upsert_drive_watch(watch)
        item = DriveSyncItem(
            id="item-local-preexisting",
            watch_id=watch.id,
            watch_name=watch.name,
            remote_file_id="local:demo:sample.md",
            name="sample.md",
            rel_path="sample.md",
            sync_status=DriveItemStatus.PENDING_NEW.value,
            discovered_at=now,
            updated_at=now,
        )
        kb.db.upsert_drive_sync_item(item)

        r_patch_enable = client.patch(
            f"/api/v1/drive/watches/{watch.id}",
            headers=auth_headers,
            json={"enabled": True},
        )
        assert r_patch_enable.status_code == 403
        assert r_patch_enable.json()["detail"]["code"] == "local_mirror_disabled"

        r_scan = client.post(
            "/api/v1/drive/scan",
            headers=auth_headers,
            json={"watch_id": watch.id},
        )
        assert r_scan.status_code == 403
        assert r_scan.json()["detail"]["code"] == "local_mirror_disabled"

        r_proc_watch = client.post(
            "/api/v1/drive/process",
            headers=auth_headers,
            json={"watch_id": watch.id},
        )
        assert r_proc_watch.status_code == 403
        assert r_proc_watch.json()["detail"]["code"] == "local_mirror_disabled"

        r_proc_item = client.post(
            "/api/v1/drive/process",
            headers=auth_headers,
            json={"item_ids": [item.id]},
        )
        assert r_proc_item.status_code == 403
        assert r_proc_item.json()["detail"]["code"] == "local_mirror_disabled"

        r_upload = client.post(
            f"/api/v1/drive/watches/{watch.id}/upload",
            headers=auth_headers,
            files={"file": ("note.md", b"# Note", "text/markdown")},
        )
        assert r_upload.status_code == 403
        assert r_upload.json()["detail"]["code"] == "local_mirror_disabled"

        # 5. MCP 工具 drive_scan_pending / drive_process_pending / drive_sync_linkml 同样被阻断
        mcp = app.state.mcp
        for tool_name, arguments in (
            ("drive_scan_pending", {"watch_id": watch.id}),
            ("drive_process_pending", {"watch_id": watch.id}),
            ("drive_sync_linkml", {"action": "list", "folder_id": str(local_dir)}),
            ("drive_sync_linkml", {"action": "sync", "folder_id": str(local_dir)}),
        ):
            rpc = mcp.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": arguments},
                }
            )
            assert rpc is not None
            assert "error" in rpc
            assert "local_mirror" in rpc["error"]["message"]


def test_p0_2_oauth_callback_escapes_script_json_and_sets_security_headers(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    app = create_app(settings.model_copy(update={"api_token": DEMO_API_TOKEN}))
    evil_desc = "</script><img/src=x>&\u2028\u2029"
    with TestClient(app) as client:
        resp = client.get(
            "/api/v1/drive/oauth/callback",
            params={"error": "x", "error_description": evil_desc},
        )
        assert resp.status_code == 400
        body = resp.text
        assert "</script><img/src=x>" not in body
        assert body.lower().count("</script>") == 1
        assert "\\u003c/script\\u003e\\u003cimg/src=x\\u003e\\u0026" in body
        assert "\u2028" not in body
        assert "\u2029" not in body
        assert resp.headers.get("cache-control") == "no-store"
        assert resp.headers.get("referrer-policy") == "no-referrer"
        assert resp.headers.get("x-frame-options") == "DENY"
        csp = resp.headers.get("content-security-policy", "")
        assert "default-src 'none'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "script-src 'nonce-" in csp
        nonce_match = re.search(r"script-src 'nonce-([^']+)'", csp)
        assert nonce_match is not None
        assert f'<script nonce="{nonce_match.group(1)}">' in body
        assert "window.opener.postMessage(data, window.location.origin)" in body
        assert 'postMessage(data, "*")' not in body
        assert 'onclick="' not in body


def test_p0_3_firebase_cert_cache_fail_closed_independent_cooldown_and_nonblocking() -> None:
    priv1, cert1, kid1 = _generate_rsa_cert_pair("kid-1")
    priv2, cert2, kid2 = _generate_rsa_cert_pair("kid-2")
    tok1 = _sign_firebase_token(priv1, kid1)
    tok2 = _sign_firebase_token(priv2, kid2)

    # 1. max-age=30 到期刷新不被 60s 未知 kid 冷却阻断；断网时严格清空缓存 Fail-Closed
    state: dict[str, Any] = {
        "certs": {kid1: cert1},
        "fail": False,
        "calls": 0,
    }
    clock_box = [1000.0]

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"] += 1
        if state["fail"]:
            raise httpx.ConnectError("network down", request=request)
        return httpx.Response(
            200,
            json=dict(state["certs"]),
            headers={"Cache-Control": "public, max-age=30"},
        )

    verifier = FirebaseIDTokenVerifier(
        project_id=DEMO_PROJECT_ID,
        allowed_emails=[DEMO_OWNER_EMAIL],
        transport=httpx.MockTransport(handler),
        clock=lambda: clock_box[0],
        refresh_cooldown_seconds=60.0,
    )

    assert verifier.verify(tok1).ok is True
    assert state["calls"] == 1

    # 仅过 35s（小于 60s 冷却），但 max-age=30 已到期，必须正常刷新拿到 kid-2
    state["certs"] = {kid1: cert1, kid2: cert2}
    clock_box[0] = 1035.0
    assert verifier.verify(tok2).ok is True
    assert state["calls"] == 2

    # 再次到期且模拟断网 -> 严格返回 401 Fail-Closed，严禁沿用旧公钥
    state["fail"] = True
    clock_box[0] = 1070.0
    res_fail = verifier.verify(tok1)
    assert res_fail.ok is False
    assert res_fail.status_code == 401
    assert res_fail.error_code == ERR_API_AUTH_REQUIRED
    assert state["calls"] == 3

    # 2. 锁外单飞慢刷新期间，已缓存 kid 的并发请求不被阻塞且正常通过
    slow_started = threading.Event()
    slow_release = threading.Event()
    slow_calls = [0]
    slow_clock = [2000.0]

    def slow_handler(request: httpx.Request) -> httpx.Response:
        slow_calls[0] += 1
        if slow_calls[0] >= 2:
            slow_started.set()
            assert slow_release.wait(timeout=5.0)
        return httpx.Response(
            200,
            json={kid1: cert1},
            headers={"Cache-Control": "public, max-age=300"},
        )

    slow_verifier = FirebaseIDTokenVerifier(
        project_id=DEMO_PROJECT_ID,
        allowed_emails=[DEMO_OWNER_EMAIL],
        transport=httpx.MockTransport(slow_handler),
        clock=lambda: slow_clock[0],
        refresh_cooldown_seconds=60.0,
    )
    assert slow_verifier.verify(tok1).ok is True
    assert slow_calls[0] == 1

    # 推进至冷却外但缓存仍有效，后台线程用未知 kid 触发慢刷新
    slow_clock[0] = 2070.0
    unknown_tok = _sign_firebase_token(priv2, "kid-unknown")
    bg_result: list[Any] = []
    bg_thread = threading.Thread(
        target=lambda: bg_result.append(slow_verifier.verify(unknown_tok)),
        daemon=True,
    )
    bg_thread.start()
    assert slow_started.wait(timeout=2.0)

    # 在网络刷新仍阻塞时，已缓存 kid-1 必须立即完成验签而不阻塞
    start_t = time.monotonic()
    hit_res = slow_verifier.verify(tok1)
    elapsed = time.monotonic() - start_t
    assert hit_res.ok is True
    assert elapsed < 0.5

    slow_release.set()
    bg_thread.join(timeout=2.0)
    assert len(bg_result) == 1
    assert bg_result[0].ok is False
    assert slow_calls[0] == 2


def test_p1_1_firebase_strict_positive_int_timestamps_and_sub_whitespace() -> None:
    priv1, cert1, kid1 = _generate_rsa_cert_pair("kid-1")
    verifier, _ = _mock_verifier_bundle(certs_map={kid1: cert1})
    now = int(time.time())

    def _encode(overrides: dict[str, Any]) -> str:
        payload: dict[str, Any] = {
            "iss": DEMO_ISSUER,
            "aud": DEMO_PROJECT_ID,
            "sub": "uid-owner-001",
            "iat": now - 10,
            "exp": now + 3600,
            "auth_time": now - 20,
            "email": DEMO_OWNER_EMAIL,
            "email_verified": True,
        }
        payload.update(overrides)
        return jwt.encode(payload, priv1, algorithm="RS256", headers={"kid": kid1})

    malformed_cases: list[dict[str, Any]] = [
        {"exp": float(now + 3600) + 0.5},
        {"exp": str(now + 3600)},
        {"exp": 0},
        {"exp": -10},
        {"exp": float("nan")},
        {"exp": float("-inf")},
        {"iat": float(now - 10) + 0.5},
        {"iat": str(now - 10)},
        {"iat": 0},
        {"iat": -10},
        {"iat": float("nan")},
        {"iat": float("-inf")},
        {"auth_time": float(now - 20) + 0.5},
        {"auth_time": str(now - 20)},
        {"auth_time": 0},
        {"auth_time": -10},
        {"auth_time": float("nan")},
        {"auth_time": float("-inf")},
        {"sub": "uid 123"},
        {"sub": "uid\t123"},
        {"sub": "uid\n123"},
    ]
    for overrides in malformed_cases:
        tok = _encode(overrides)
        res = verifier.verify(tok)
        assert res.ok is False, overrides
        assert res.status_code == 401, overrides
        assert res.error_code == ERR_API_AUTH_REQUIRED, overrides


def test_p1_2_and_p1_3_documents_drive_401_contract_and_bounded_streaming(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    err_bytes_read = [0]

    class _LargeErrorStream(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(50):
                chunk = b"E" * 1024
                err_bytes_read[0] += len(chunk)
                yield chunk

    class _ChunkedOkStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"hello-"
            yield b"stream"

    def handler(request: httpx.Request) -> httpx.Response:
        parsed = urlparse(str(request.url))
        qs = parse_qs(parsed.query)
        if request.headers.get("authorization") != f"Bearer {DEMO_DRIVE_TOKEN}":
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})
        if parsed.path == "/drive/v3/files/1DocOk":
            if qs.get("alt") == ["media"]:
                return httpx.Response(
                    200,
                    stream=_ChunkedOkStream(),
                    headers={"content-type": "text/plain"},
                )
            return httpx.Response(
                200,
                json={"id": "1DocOk", "name": "ok.txt", "mimeType": "text/plain", "size": "12"},
            )
        if parsed.path == "/drive/v3/files/1DocBig":
            return httpx.Response(
                200,
                json={
                    "id": "1DocBig",
                    "name": "big.bin",
                    "mimeType": "application/octet-stream",
                    "size": "4096",
                },
            )
        if parsed.path == "/drive/v3/files/1BigErr":
            if qs.get("alt") == ["media"]:
                return httpx.Response(500, stream=_LargeErrorStream())
            return httpx.Response(
                200,
                json={"id": "1BigErr", "name": "err.txt", "mimeType": "text/plain"},
            )
        if parsed.path == "/drive/v3/files/1GDocFallback":
            return httpx.Response(
                200,
                json={
                    "id": "1GDocFallback",
                    "name": "Board Memo",
                    "mimeType": "application/vnd.google-apps.document",
                },
            )
        if parsed.path == "/drive/v3/files/1GDocFallback/export":
            if qs.get("mimeType") == ["text/markdown"]:
                return httpx.Response(400, json={"error": {"message": "Markdown disabled"}})
            if qs.get("mimeType") == ["text/plain"]:
                return httpx.Response(200, content=b"Plain fallback body")
        if parsed.path == "/drive/v3/files/1SvgUnsafe":
            if qs.get("alt") == ["media"]:
                return httpx.Response(
                    200,
                    content=b"<svg><script>alert(1)</script></svg>",
                    headers={"content-type": "image/svg+xml"},
                )
            return httpx.Response(
                200,
                json={
                    "id": "1SvgUnsafe",
                    "name": "bad.svg",
                    "mimeType": "image/svg+xml",
                    "size": "36",
                },
            )
        return httpx.Response(404, json={"error": {"message": "Not found"}})

    orig_init = GoogleDriveRestProvider.__init__

    def _patched_init(self: GoogleDriveRestProvider, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handler)
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(GoogleDriveRestProvider, "__init__", _patched_init)

    app = create_app(
        settings.model_copy(
            update={
                "api_token": DEMO_API_TOKEN,
                "max_proxy_download_bytes": 1024,
            }
        )
    )
    auth_headers = {"Authorization": f"Bearer {DEMO_API_TOKEN}"}
    drv_headers = {**auth_headers, "X-DocTor-Drive-Token": DEMO_DRIVE_TOKEN}

    with TestClient(app) as client:
        kb = app.state.kb
        now = utc_now()
        doc_ok = Document(
            id="doc-drive-ok",
            title="Drive Ok",
            source_path="gdrive://w/1DocOk",
            format=DocumentFormat.TEXT,
            markdown="hello-stream",
            content_hash="h-ok",
            char_count=12,
            metadata={"drive_file_id": "1DocOk"},
            created_at=now,
            updated_at=now,
        )
        doc_big = Document(
            id="doc-drive-big",
            title="Drive Big",
            source_path="gdrive://w/1DocBig",
            format=DocumentFormat.TEXT,
            markdown="big-content",
            content_hash="h-big",
            char_count=11,
            metadata={"drive_file_id": "1DocBig"},
            created_at=now,
            updated_at=now,
        )
        kb.db.upsert_document(doc_ok)
        kb.db.upsert_document(doc_big)

        # P1-2: 两处缺失 Drive 令牌均统一返回 drive_auth_required 与响应头
        r_dl_401 = client.get(f"/api/v1/documents/{doc_ok.id}/drive-download", headers=auth_headers)
        assert r_dl_401.status_code == 401
        assert r_dl_401.headers.get(AUTH_ERROR_HEADER) == ERR_DRIVE_AUTH_REQUIRED
        assert r_dl_401.json()["detail"]["code"] == ERR_DRIVE_AUTH_REQUIRED

        r_del_401 = client.delete(
            f"/api/v1/documents/{doc_ok.id}",
            headers=auth_headers,
            params={"delete_from_drive": "true"},
        )
        assert r_del_401.status_code == 401
        assert r_del_401.headers.get(AUTH_ERROR_HEADER) == ERR_DRIVE_AUTH_REQUIRED
        assert r_del_401.json()["detail"]["code"] == ERR_DRIVE_AUTH_REQUIRED

        # P1-2: drive-download 正常下载补齐 nosniff/private 且超限返回 413
        r_dl_ok = client.get(f"/api/v1/documents/{doc_ok.id}/drive-download", headers=drv_headers)
        assert r_dl_ok.status_code == 200
        assert r_dl_ok.content == b"hello-stream"
        assert r_dl_ok.headers.get("x-content-type-options") == "nosniff"
        assert r_dl_ok.headers.get("cache-control") == "private"
        assert r_dl_ok.headers.get("content-disposition", "").startswith("attachment;")

        r_dl_413 = client.get(f"/api/v1/documents/{doc_big.id}/drive-download", headers=drv_headers)
        assert r_dl_413.status_code == 413

        # P1-3: 非 200 大错误体截断在 <= 4096 字节
        r_err = client.get("/api/v1/drive/storage/files/1BigErr/download", headers=drv_headers)
        assert r_err.status_code == 502
        assert err_bytes_read[0] <= 4096

        # P1-3: Google Workspace 导出回退返回实际 fallback MIME 与 .txt 扩展名
        r_fb = client.get(
            "/api/v1/drive/storage/files/1GDocFallback/download",
            headers=drv_headers,
        )
        assert r_fb.status_code == 200
        assert r_fb.content == b"Plain fallback body"
        assert r_fb.headers.get("content-type", "").startswith("text/plain")
        assert "Board_Memo.txt" in r_fb.headers.get("content-disposition", "")

        # P1-3: 高危 SVG inline=true 仍强制降级 attachment 并保留缓存/nosniff 头
        r_svg = client.get(
            "/api/v1/drive/storage/files/1SvgUnsafe/download?inline=true",
            headers=drv_headers,
        )
        assert r_svg.status_code == 200
        assert r_svg.headers.get("content-disposition", "").startswith("attachment;")
        assert r_svg.headers.get("x-content-type-options") == "nosniff"
        assert r_svg.headers.get("cache-control") == "private, max-age=3600"


def test_p2_1_to_p2_4_config_cache_cors_and_oauth_docs_hygiene(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # P2-1: 非 Cloud Run 环境下仅配置邮箱白名单而缺项目 ID 同样拒绝启动
    monkeypatch.delenv("K_SERVICE", raising=False)
    with pytest.raises(ValueError, match="DOC_TOR_FIREBASE_PROJECT_ID"):
        create_app(
            settings.model_copy(
                update={
                    "firebase_project_id": "",
                    "firebase_allowed_emails": DEMO_OWNER_EMAIL,
                }
            )
        )

    # P2-2: max-age=0 不回退 300s，超大 TTL 收敛至 86400s，UnsupportedAlgorithm/TypeError 返回 None
    assert _parse_cache_max_age("public, max-age=0", 300.0) == 0.0
    assert _parse_cache_max_age("public, max-age=999999", 300.0) == 86400.0
    assert _parse_cache_max_age(None, 300.0) == 300.0

    priv1, cert1, kid1 = _generate_rsa_cert_pair("kid-1")
    tok1 = _sign_firebase_token(priv1, kid1)
    fetch_count = [0]

    def zero_ttl_handler(request: httpx.Request) -> httpx.Response:
        fetch_count[0] += 1
        return httpx.Response(
            200,
            json={kid1: cert1},
            headers={"Cache-Control": "public, max-age=0"},
        )

    zero_verifier = FirebaseIDTokenVerifier(
        project_id=DEMO_PROJECT_ID,
        allowed_emails=[DEMO_OWNER_EMAIL],
        transport=httpx.MockTransport(zero_ttl_handler),
        clock=lambda: 1000.0,
    )
    assert zero_verifier.verify(tok1).ok is True
    assert zero_verifier.verify(tok1).ok is True
    assert fetch_count[0] == 2

    def _raise_unsupported(_data: bytes) -> Any:
        raise UnsupportedAlgorithm("unsupported")

    monkeypatch.setattr(x509, "load_pem_x509_certificate", _raise_unsupported)
    monkeypatch.setattr(serialization, "load_pem_public_key", _raise_unsupported)
    assert _load_rsa_public_key_from_pem("dummy") is None

    def _raise_type_error(_data: bytes) -> Any:
        raise TypeError("bad type")

    monkeypatch.setattr(x509, "load_pem_x509_certificate", _raise_type_error)
    monkeypatch.setattr(serialization, "load_pem_public_key", _raise_type_error)
    assert _load_rsa_public_key_from_pem("dummy") is None

    # P2-3: CORS 来源协议/主机名小写归一化去重，Cloud Run 通配符告警
    cors_settings = settings.model_copy(
        update={
            "cors_allow_origins": (
                "HTTPS://App.Example.COM:8443/, https://app.example.com:8443, TAURI://LocalHost/"
            )
        }
    )
    assert cors_settings.cors_allow_origin_list == [
        "https://app.example.com:8443",
        "tauri://localhost",
    ]

    monkeypatch.setenv("K_SERVICE", "demo-cloud-service")
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        create_app(
            settings.model_copy(
                update={
                    "api_token": DEMO_API_TOKEN,
                    "cors_allow_origins": "*",
                }
            )
        )
    assert any("cors_wildcard_in_cloud_run" in rec.message for rec in caplog.records)

    # P2-4: 关闭 API 文档时 OAuth 元数据省略 *_documentation，开启时保留
    monkeypatch.delenv("K_SERVICE", raising=False)
    docs_off_app = create_app(
        settings.model_copy(
            update={
                "mcp_oauth_enabled": True,
                "enable_api_docs": False,
            }
        )
    )
    with TestClient(docs_off_app) as client:
        pr = client.get("/.well-known/oauth-protected-resource/mcp")
        assert pr.status_code == 200
        assert "resource_documentation" not in pr.json()
        az = client.get("/.well-known/oauth-authorization-server")
        assert az.status_code == 200
        assert "service_documentation" not in az.json()

    docs_on_app = create_app(
        settings.model_copy(
            update={
                "mcp_oauth_enabled": True,
                "enable_api_docs": True,
            }
        )
    )
    with TestClient(docs_on_app) as client:
        pr_on = client.get("/.well-known/oauth-protected-resource/mcp")
        assert pr_on.status_code == 200
        assert pr_on.json()["resource_documentation"].endswith("/docs")
        az_on = client.get("/.well-known/oauth-authorization-server")
        assert az_on.status_code == 200
        assert az_on.json()["service_documentation"].endswith("/docs")
