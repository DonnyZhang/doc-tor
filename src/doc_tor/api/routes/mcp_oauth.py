"""MCP OAuth 2.1（PKCE S256）授权端点与 RFC 9728 / RFC 8414 / RFC 7591 发现路由。"""

from __future__ import annotations

import base64
import html
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from doc_tor.mcp.oauth import MCPOAuthError, MCPOAuthServer

router = APIRouter(tags=["mcp-oauth"])

_NO_STORE_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
}
_CONSENT_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https: http:"
    ),
}


def _get_oauth_server(request: Request) -> MCPOAuthServer:
    return request.app.state.mcp_oauth


def _disabled_response() -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "error": "not_found",
            "error_description": (
                "MCP OAuth 2.1 尚未启用，请在环境变量中设置 DOC_TOR_MCP_OAUTH_ENABLED=true。"
            ),
        },
        headers=_NO_STORE_HEADERS,
    )


def _resolve_request_base_url(request: Request, server: MCPOAuthServer) -> str:
    fwd_proto = request.headers.get("x-forwarded-proto", "")
    fwd_host = request.headers.get("x-forwarded-host", "")
    if fwd_proto and not fwd_host:
        fwd_host = request.headers.get("host", "")
    return server.resolve_base_url(
        request_base_url=str(request.base_url),
        forwarded_proto=fwd_proto,
        forwarded_host=fwd_host,
    )


def _oauth_error_response(
    err: MCPOAuthError,
    *,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    headers = dict(_NO_STORE_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    return JSONResponse(
        status_code=err.status_code,
        content={
            "error": err.error,
            "error_description": err.description,
        },
        headers=headers,
    )


def _prefers_json(request: Request) -> bool:
    accept = (request.headers.get("accept") or "").lower()
    return "application/json" in accept and "text/html" not in accept


def _append_query_params(url: str, params: dict[str, str]) -> str:
    parts = urlsplit(url)
    existing = parse_qsl(parts.query, keep_blank_values=True)
    merged = [(k, v) for k, v in existing if k not in params]
    for key, value in params.items():
        if value != "":
            merged.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(merged), parts.fragment))


async def _read_payload(request: Request) -> dict[str, Any]:
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    form = await request.form()
    return {str(k): str(v) for k, v in form.multi_items()}


def _extract_basic_client_credentials(request: Request) -> tuple[str, str, bool]:
    """解析 HTTP Basic 客户端凭据，返回 (client_id, client_secret, used_basic)。"""
    auth = request.headers.get("authorization") or ""
    scheme, _, encoded = auth.partition(" ")
    if scheme.lower() != "basic" or not encoded.strip():
        return "", "", False
    try:
        raw = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise MCPOAuthError(
            "invalid_client",
            "Authorization Basic 凭据格式无效。",
            status_code=401,
        ) from exc
    if ":" not in raw:
        raise MCPOAuthError(
            "invalid_client",
            "Authorization Basic 凭据缺少分隔符。",
            status_code=401,
        )
    cid_raw, csec_raw = raw.split(":", 1)
    return unquote_plus(cid_raw), unquote_plus(csec_raw), True


def _render_error_html(title: str, error_code: str, description: str) -> str:
    safe_title = html.escape(title)
    safe_code = html.escape(error_code)
    safe_desc = html.escape(description)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title} - doc-tor MCP</title>
  <style>
    :root {{ color-scheme: light dark; }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 20px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif;
      background:
        radial-gradient(600px 420px at 15% 15%, rgba(66,133,244,0.22), transparent 65%),
        radial-gradient(560px 400px at 85% 85%, rgba(161,66,244,0.18), transparent 65%),
        #f4f7fb;
      color: #162033;
    }}
    @media (prefers-color-scheme: dark) {{
      body {{ background:
        radial-gradient(600px 420px at 15% 15%, rgba(66,133,244,0.26), transparent 65%),
        radial-gradient(560px 400px at 85% 85%, rgba(161,66,244,0.22), transparent 65%),
        #0f141e; color: #edf2ff; }}
      .card {{
        background: rgba(24,31,46,0.78) !important;
        border-color: rgba(255,255,255,0.12) !important;
      }}
      .code {{ background: rgba(255,255,255,0.08) !important; }}
    }}
    .card {{
      width: 100%; max-width: 440px; padding: 28px; border-radius: 20px;
      background: rgba(255,255,255,0.78); backdrop-filter: blur(20px);
      border: 1px solid rgba(15,23,42,0.09); box-shadow: 0 20px 50px rgba(15,23,42,0.10);
    }}
    h1 {{ margin: 0 0 12px; font-size: 20px; }}
    p {{ margin: 0 0 14px; font-size: 14px; line-height: 1.6; opacity: 0.9; }}
    .code {{
      display: inline-block; padding: 4px 10px; border-radius: 8px;
      background: rgba(220,38,38,0.10); color: #dc2626; font-size: 13px;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    }}
  </style>
</head>
<body>
  <main class="card">
    <h1>{safe_title}</h1>
    <p>{safe_desc}</p>
    <span class="code">{safe_code}</span>
  </main>
</body>
</html>"""


def _render_consent_html(
    *,
    client_name: str,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    code_challenge_method: str,
    scope: str,
    state: str,
    resource: str,
    require_admin_token: bool,
    error_message: str = "",
) -> str:
    safe_name = html.escape(client_name, quote=True)
    safe_redirect = html.escape(redirect_uri, quote=True)
    scopes = [s for s in scope.split() if s]
    scope_items = "".join(f"<li><code>{html.escape(s)}</code></li>" for s in scopes)
    error_block = (
        f'<div class="alert">{html.escape(error_message)}</div>' if error_message else ""
    )
    admin_block = (
        """
        <div class="field">
          <label for="admin_token">管理员授权口令</label>
          <input id="admin_token" name="admin_token" type="password"
                 autocomplete="current-password" placeholder="请输入服务管理员口令" required />
        </div>
        """
        if require_admin_token
        else ""
    )
    hidden = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "scope": scope,
        "state": state,
        "resource": resource,
    }
    hidden_inputs = "\n".join(
        f'<input type="hidden" name="{html.escape(k, quote=True)}" '
        f'value="{html.escape(v, quote=True)}" />'
        for k, v in hidden.items()
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>授权访问 doc-tor MCP</title>
  <style>
    :root {{ color-scheme: light dark; }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 20px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif;
      background:
        radial-gradient(640px 440px at 14% 12%, rgba(66,133,244,0.24), transparent 65%),
        radial-gradient(580px 420px at 88% 82%, rgba(161,66,244,0.20), transparent 65%),
        radial-gradient(520px 380px at 55% 20%, rgba(14,165,233,0.16), transparent 68%),
        #f4f7fb;
      color: #162033;
    }}
    @media (prefers-color-scheme: dark) {{
      body {{
        background:
          radial-gradient(640px 440px at 14% 12%, rgba(66,133,244,0.28), transparent 65%),
          radial-gradient(580px 420px at 88% 82%, rgba(161,66,244,0.24), transparent 65%),
          #0f141e;
        color: #edf2ff;
      }}
      .card {{
        background: rgba(24,31,46,0.80) !important;
        border-color: rgba(255,255,255,0.12) !important;
      }}
      .meta {{ background: rgba(255,255,255,0.06) !important; }}
      input[type="password"] {{
        background: rgba(15,23,42,0.55) !important; color: #f8fafc !important;
        border-color: rgba(255,255,255,0.18) !important;
      }}
      .btn-deny {{
        background: rgba(255,255,255,0.08) !important; color: #e2e8f0 !important;
        border-color: rgba(255,255,255,0.14) !important;
      }}
    }}
    .card {{
      width: 100%; max-width: 460px; padding: 28px; border-radius: 22px;
      background: rgba(255,255,255,0.80); backdrop-filter: blur(22px);
      border: 1px solid rgba(15,23,42,0.09); box-shadow: 0 22px 54px rgba(15,23,42,0.12);
    }}
    .badge {{
      display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 12px;
      font-weight: 600; background: rgba(37,99,235,0.12); color: #2563eb; margin-bottom: 12px;
    }}
    h1 {{ margin: 0 0 8px; font-size: 21px; font-weight: 700; }}
    .sub {{ margin: 0 0 18px; font-size: 14px; line-height: 1.55; opacity: 0.85; }}
    .meta {{
      padding: 14px 16px; border-radius: 14px; background: rgba(15,23,42,0.04);
      margin-bottom: 18px; font-size: 13px; line-height: 1.6;
    }}
    .meta ul {{ margin: 6px 0 10px 18px; padding: 0; }}
    .redirect {{ word-break: break-all; opacity: 0.78; font-size: 12px; }}
    .alert {{
      padding: 10px 12px; border-radius: 10px; margin-bottom: 14px;
      background: rgba(220,38,38,0.12); color: #dc2626; font-size: 13px;
    }}
    .field {{ margin-bottom: 18px; }}
    label {{ display: block; font-size: 13px; font-weight: 600; margin-bottom: 6px; }}
    input[type="password"] {{
      width: 100%; padding: 11px 13px; border-radius: 12px; font-size: 14px;
      border: 1px solid rgba(15,23,42,0.16); background: rgba(255,255,255,0.9); outline: none;
    }}
    input[type="password"]:focus {{
      border-color: #2563eb; box-shadow: 0 0 0 3px rgba(37,99,235,0.18);
    }}
    .actions {{ display: flex; gap: 10px; }}
    button {{
      flex: 1; padding: 11px 14px; border-radius: 12px; font-size: 14px;
      font-weight: 600; cursor: pointer; border: 1px solid transparent;
    }}
    .btn-approve {{ background: #2563eb; color: #fff; }}
    .btn-deny {{
      background: rgba(15,23,42,0.06);
      color: #1e293b;
      border-color: rgba(15,23,42,0.10);
    }}
  </style>
</head>
<body>
  <main class="card">
    <span class="badge">OAuth 2.1 · PKCE S256</span>
    <h1>授权访问 doc-tor MCP</h1>
    <p class="sub">客户端 <strong>{safe_name}</strong> 请求访问您的动态本体知识库 MCP 服务。</p>
    {error_block}
    <div class="meta">
      <div><strong>申请权限范围：</strong></div>
      <ul>{scope_items}</ul>
      <div><strong>回调地址：</strong></div>
      <div class="redirect">{safe_redirect}</div>
    </div>
    <form method="post" action="/oauth/authorize">
      {hidden_inputs}
      {admin_block}
      <div class="actions">
        <button class="btn-deny" type="submit" name="decision" value="deny" formnovalidate>
          拒绝
        </button>
        <button class="btn-approve" type="submit" name="decision" value="approve">
          同意授权
        </button>
      </div>
    </form>
  </main>
</body>
</html>"""


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def oauth_protected_resource_metadata(request: Request) -> Response:
    """RFC 9728 受保护资源元数据发现端点。"""
    server = _get_oauth_server(request)
    if not server.enabled:
        return _disabled_response()
    base_url = _resolve_request_base_url(request, server)
    return JSONResponse(
        content=server.protected_resource_metadata(base_url, "/mcp"),
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/oauth-authorization-server/mcp")
@router.get("/.well-known/openid-configuration")
def oauth_authorization_server_metadata(request: Request) -> Response:
    """RFC 8414 授权服务器元数据发现端点。"""
    server = _get_oauth_server(request)
    if not server.enabled:
        return _disabled_response()
    base_url = _resolve_request_base_url(request, server)
    return JSONResponse(
        content=server.authorization_server_metadata(base_url),
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/oauth/register")
async def oauth_register_client(request: Request) -> Response:
    """RFC 7591 动态客户端注册端点。"""
    server = _get_oauth_server(request)
    if not server.enabled:
        return _disabled_response()
    try:
        payload = await request.json()
    except Exception:
        return _oauth_error_response(MCPOAuthError("invalid_request", "请求体不是合法的 JSON。"))
    if not isinstance(payload, dict):
        return _oauth_error_response(MCPOAuthError("invalid_request", "请求体必须为 JSON 对象。"))
    try:
        registered = server.register_client(payload)
    except MCPOAuthError as exc:
        return _oauth_error_response(exc)
    return JSONResponse(status_code=201, content=registered, headers=_NO_STORE_HEADERS)


@router.get("/oauth/authorize")
def oauth_authorize_get(
    request: Request,
    response_type: str = "",
    client_id: str = "",
    redirect_uri: str = "",
    code_challenge: str = "",
    code_challenge_method: str = "",
    scope: str = "",
    state: str = "",
    resource: str = "",
) -> Response:
    """OAuth 2.1 授权确认页（强制校验 PKCE S256 参数）。"""
    server = _get_oauth_server(request)
    if not server.enabled:
        return _disabled_response()
    try:
        validated = server.validate_authorization_request(
            response_type=response_type,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            scope=scope,
        )
    except MCPOAuthError as exc:
        if _prefers_json(request):
            return _oauth_error_response(exc)
        return HTMLResponse(
            content=_render_error_html("授权请求无效", exc.error, exc.description),
            status_code=exc.status_code,
            headers=_CONSENT_SECURITY_HEADERS,
        )

    base_url = _resolve_request_base_url(request, server)
    resolved_resource = resource.strip() or f"{base_url}/mcp"
    return HTMLResponse(
        content=_render_consent_html(
            client_name=validated["client_name"],
            client_id=validated["client_id"],
            redirect_uri=validated["redirect_uri"],
            code_challenge=validated["code_challenge"],
            code_challenge_method=validated["code_challenge_method"],
            scope=validated["scope"],
            state=state,
            resource=resolved_resource,
            require_admin_token=bool(server.admin_token),
        ),
        headers=_CONSENT_SECURITY_HEADERS,
    )


@router.post("/oauth/authorize")
async def oauth_authorize_post(request: Request) -> Response:
    """处理用户同意或拒绝授权的表单提交。"""
    server = _get_oauth_server(request)
    if not server.enabled:
        return _disabled_response()
    payload = await _read_payload(request)
    client_id = str(payload.get("client_id") or "")
    redirect_uri = str(payload.get("redirect_uri") or "")
    code_challenge = str(payload.get("code_challenge") or "")
    code_challenge_method = str(payload.get("code_challenge_method") or "")
    scope = str(payload.get("scope") or "")
    state = str(payload.get("state") or "")
    resource = str(payload.get("resource") or "")
    decision = str(payload.get("decision") or "approve").strip().lower()
    provided_admin = str(payload.get("admin_token") or "")

    try:
        validated = server.validate_authorization_request(
            response_type="code",
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            scope=scope,
        )
    except MCPOAuthError as exc:
        if _prefers_json(request):
            return _oauth_error_response(exc)
        return HTMLResponse(
            content=_render_error_html("授权请求无效", exc.error, exc.description),
            status_code=exc.status_code,
            headers=_CONSENT_SECURITY_HEADERS,
        )

    if decision == "deny":
        target = _append_query_params(
            validated["redirect_uri"],
            {
                "error": "access_denied",
                "error_description": "用户已拒绝本次授权请求。",
                "state": state,
            },
        )
        return RedirectResponse(url=target, status_code=302, headers=_NO_STORE_HEADERS)

    base_url = _resolve_request_base_url(request, server)
    resolved_resource = resource.strip() or f"{base_url}/mcp"
    try:
        code = server.issue_authorization_code(
            client_id=validated["client_id"],
            redirect_uri=validated["redirect_uri"],
            code_challenge=validated["code_challenge"],
            scope=validated["scope"],
            resource=resolved_resource,
            provided_admin_token=provided_admin,
        )
    except MCPOAuthError as exc:
        if _prefers_json(request):
            return _oauth_error_response(exc)
        return HTMLResponse(
            content=_render_consent_html(
                client_name=validated["client_name"],
                client_id=validated["client_id"],
                redirect_uri=validated["redirect_uri"],
                code_challenge=validated["code_challenge"],
                code_challenge_method=validated["code_challenge_method"],
                scope=validated["scope"],
                state=state,
                resource=resolved_resource,
                require_admin_token=bool(server.admin_token),
                error_message=exc.description,
            ),
            status_code=exc.status_code,
            headers=_CONSENT_SECURITY_HEADERS,
        )

    target = _append_query_params(validated["redirect_uri"], {"code": code, "state": state})
    return RedirectResponse(url=target, status_code=302, headers=_NO_STORE_HEADERS)


@router.post("/oauth/token")
async def oauth_token_endpoint(request: Request) -> Response:
    """OAuth 2.1 令牌兑换与刷新轮换端点。"""
    server = _get_oauth_server(request)
    if not server.enabled:
        return _disabled_response()
    try:
        payload = await _read_payload(request)
    except Exception:
        return _oauth_error_response(MCPOAuthError("invalid_request", "无法解析令牌请求体。"))

    used_basic = False
    try:
        basic_id, basic_secret, used_basic = _extract_basic_client_credentials(request)
    except MCPOAuthError as exc:
        return _oauth_error_response(
            exc,
            extra_headers={"WWW-Authenticate": 'Basic realm="doc-tor-oauth"'},
        )

    body_id = str(payload.get("client_id") or "").strip()
    body_secret = str(payload.get("client_secret") or "")
    if used_basic and body_id and body_id != basic_id:
        return _oauth_error_response(
            MCPOAuthError("invalid_request", "请求头与请求体中的 client_id 不一致。")
        )
    client_id = basic_id if used_basic else body_id
    client_secret = basic_secret if used_basic else body_secret
    grant_type = str(payload.get("grant_type") or "").strip()

    try:
        if grant_type == "authorization_code":
            token_data = server.exchange_code_for_tokens(
                code=str(payload.get("code") or ""),
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=str(payload.get("redirect_uri") or ""),
                code_verifier=str(payload.get("code_verifier") or ""),
            )
        elif grant_type == "refresh_token":
            token_data = server.refresh_access_token(
                refresh_token=str(payload.get("refresh_token") or ""),
                client_id=client_id,
                client_secret=client_secret,
                scope=str(payload.get("scope") or ""),
            )
        else:
            raise MCPOAuthError(
                "unsupported_grant_type",
                "仅支持 grant_type=authorization_code 或 refresh_token。",
            )
    except MCPOAuthError as exc:
        extra = (
            {"WWW-Authenticate": 'Basic realm="doc-tor-oauth"'}
            if exc.status_code == 401 and used_basic
            else None
        )
        return _oauth_error_response(exc, extra_headers=extra)

    return JSONResponse(status_code=200, content=token_data, headers=_NO_STORE_HEADERS)


@router.post("/oauth/revoke")
async def oauth_revoke_endpoint(request: Request) -> Response:
    """RFC 7009 令牌撤销端点。"""
    server = _get_oauth_server(request)
    if not server.enabled:
        return _disabled_response()
    try:
        payload = await _read_payload(request)
    except Exception:
        return _oauth_error_response(MCPOAuthError("invalid_request", "无法解析撤销请求体。"))
    token = str(payload.get("token") or "")
    server.revoke_token(token)
    return JSONResponse(status_code=200, content={}, headers=_NO_STORE_HEADERS)
