//! Google OAuth 2.0 PKCE（S256）、反转客户端 ID 回调推导、回调校验与 `id_token` 显示字段解码。

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine as _;
use rand::rngs::SysRng;
use rand::TryRng as _;
use serde_json::Value;
use sha2::{Digest, Sha256};
use url::Url;

use crate::models::BridgeError;

const GOOGLE_AUTHORIZE_ENDPOINT: &str = "https://accounts.google.com/o/oauth2/v2/auth";
const GOOGLE_CLIENT_ID_SUFFIX: &str = ".apps.googleusercontent.com";
pub const OAUTH_REDIRECT_PATH: &str = "/oauth2redirect";

/// PKCE（S256）校验码与挑战值配对。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PkcePair {
    /// 客户端本地随机生成的原始校验码（仅在换取令牌时发送至令牌端点）。
    pub code_verifier: String,
    /// 使用 SHA-256 与无填充 Base64URL 计算得到的挑战值。
    pub code_challenge: String,
}

impl PkcePair {
    /// 使用系统密码学随机源生成符合 RFC 7636 规范的 32 字节（43 字符）PKCE S256 配对。
    pub fn generate() -> Result<Self, BridgeError> {
        let code_verifier = generate_random_url_safe_token(32)?;
        let code_challenge = compute_pkce_s256_challenge(&code_verifier)?;
        Ok(Self {
            code_verifier,
            code_challenge,
        })
    }
}

/// Google 原生 Android 反转客户端 ID 回调描述。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReversedClientRedirect {
    /// 反转后的自定义协议名（例如 `com.googleusercontent.apps.12345`）。
    pub scheme: String,
    /// 固定回调路径（`/oauth2redirect`）。
    pub path: String,
    /// 完整单斜杠回调地址（例如 `com.googleusercontent.apps.12345:/oauth2redirect`）。
    pub redirect_uri: String,
}

/// 使用系统密码学安全随机源生成无填充 Base64URL 随机串。
pub fn generate_random_url_safe_token(num_bytes: usize) -> Result<String, BridgeError> {
    if num_bytes < 16 {
        return Err(BridgeError::InvalidArgument {
            message: "随机令牌长度不得少于 16 字节。".to_string(),
        });
    }
    let mut buffer = vec![0u8; num_bytes];
    let mut rng = SysRng;
    rng.try_fill_bytes(&mut buffer)
        .map_err(|_| BridgeError::oauth_error("无法从系统安全随机源生成随机字节。"))?;
    Ok(URL_SAFE_NO_PAD.encode(buffer))
}

/// 生成用于防止跨站请求伪造的随机 `state` 参数。
pub fn generate_oauth_state() -> Result<String, BridgeError> {
    generate_random_url_safe_token(32)
}

/// 校验 `code_verifier` 是否符合 RFC 7636 长度（43..=128）与无保留字符集要求。
pub fn validate_pkce_verifier(verifier: &str) -> Result<(), BridgeError> {
    let len = verifier.len();
    if !(43..=128).contains(&len) {
        return Err(BridgeError::InvalidArgument {
            message: "PKCE 校验码长度必须位于 43 至 128 个字符之间。".to_string(),
        });
    }
    let all_valid = verifier
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~'));
    if !all_valid {
        return Err(BridgeError::InvalidArgument {
            message: "PKCE 校验码包含 RFC 7636 未允许的字符。".to_string(),
        });
    }
    Ok(())
}

/// 按 RFC 7636 计算 PKCE S256 `code_challenge`。
pub fn compute_pkce_s256_challenge(code_verifier: &str) -> Result<String, BridgeError> {
    validate_pkce_verifier(code_verifier)?;
    let digest = Sha256::digest(code_verifier.as_bytes());
    Ok(URL_SAFE_NO_PAD.encode(digest))
}

/// 以常量时间比较两个字节切片，避免时序侧信道。
pub fn constant_time_eq(left: &[u8], right: &[u8]) -> bool {
    if left.len() != right.len() {
        return false;
    }
    let mut diff = 0u8;
    for (a, b) in left.iter().zip(right.iter()) {
        diff |= a ^ b;
    }
    diff == 0
}

/// 校验 `code_verifier` 对应的 S256 摘要是否与预期 `code_challenge` 一致。
pub fn verify_pkce_s256(code_verifier: &str, expected_challenge: &str) -> bool {
    match compute_pkce_s256_challenge(code_verifier) {
        Ok(actual) => constant_time_eq(actual.as_bytes(), expected_challenge.as_bytes()),
        Err(_) => false,
    }
}

/// 根据 Google OAuth 客户端 ID 推导官方反转客户端 ID 回调地址。
///
/// 例如 `12345.apps.googleusercontent.com` 将推导为
/// `com.googleusercontent.apps.12345:/oauth2redirect`。
pub fn derive_reversed_client_redirect(client_id: &str) -> Result<ReversedClientRedirect, BridgeError> {
    let trimmed = client_id.trim();
    if trimmed.is_empty() {
        return Err(BridgeError::InvalidArgument {
            message: "Google 客户端 ID 不能为空。".to_string(),
        });
    }
    if trimmed.len() <= GOOGLE_CLIENT_ID_SUFFIX.len() {
        return Err(BridgeError::InvalidArgument {
            message: "Google 客户端 ID 格式无效，必须以 .apps.googleusercontent.com 结尾。"
                .to_string(),
        });
    }

    let suffix_start = trimmed.len() - GOOGLE_CLIENT_ID_SUFFIX.len();
    if !trimmed.is_char_boundary(suffix_start)
        || !trimmed[suffix_start..].eq_ignore_ascii_case(GOOGLE_CLIENT_ID_SUFFIX)
    {
        return Err(BridgeError::InvalidArgument {
            message: "Google 客户端 ID 格式无效，必须以 .apps.googleusercontent.com 结尾。"
                .to_string(),
        });
    }

    let prefix = &trimmed[..suffix_start];
    if prefix.is_empty()
        || prefix
            .chars()
            .any(|ch| ch.is_whitespace() || matches!(ch, '/' | '?' | '#' | ':'))
    {
        return Err(BridgeError::InvalidArgument {
            message: "Google 客户端 ID 前缀包含非法字符。".to_string(),
        });
    }

    let segments: Vec<&str> = trimmed.split('.').collect();
    if segments.iter().any(|seg| {
        seg.is_empty()
            || !seg
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-')
    }) {
        return Err(BridgeError::InvalidArgument {
            message: "Google 客户端 ID 域名分段格式无效。".to_string(),
        });
    }

    let reversed: Vec<String> = segments
        .into_iter()
        .rev()
        .map(|seg| seg.to_ascii_lowercase())
        .collect();
    let scheme = reversed.join(".");
    let path = OAUTH_REDIRECT_PATH.to_string();
    let redirect_uri = format!("{scheme}:{path}");
    Ok(ReversedClientRedirect {
        scheme,
        path,
        redirect_uri,
    })
}

/// 构造 Google OAuth 2.0 授权页面地址（PKCE S256、离线续期）。
pub fn build_google_authorize_url(
    client_id: &str,
    scope: &str,
    redirect_uri: &str,
    code_challenge: &str,
    state: &str,
) -> Result<String, BridgeError> {
    let client_id = client_id.trim();
    let scope = scope.trim();
    let redirect_uri = redirect_uri.trim();
    let code_challenge = code_challenge.trim();
    let state = state.trim();

    if client_id.is_empty()
        || scope.is_empty()
        || redirect_uri.is_empty()
        || code_challenge.is_empty()
        || state.is_empty()
    {
        return Err(BridgeError::InvalidArgument {
            message: "构造授权地址所需的参数不得为空。".to_string(),
        });
    }

    let mut url = Url::parse(GOOGLE_AUTHORIZE_ENDPOINT)
        .map_err(|_| BridgeError::oauth_error("内置 Google 授权地址解析失败。"))?;
    url.query_pairs_mut()
        .append_pair("client_id", client_id)
        .append_pair("redirect_uri", redirect_uri)
        .append_pair("response_type", "code")
        .append_pair("scope", scope)
        .append_pair("code_challenge", code_challenge)
        .append_pair("code_challenge_method", "S256")
        .append_pair("state", state)
        .append_pair("access_type", "offline")
        .append_pair("prompt", "consent");

    Ok(url.to_string())
}

/// 清理外部授权错误描述，防止控制字符或过长文本污染错误消息。
fn sanitize_error_text(raw: &str) -> String {
    raw.chars()
        .filter(|ch| !ch.is_control())
        .take(160)
        .collect::<String>()
        .trim()
        .to_string()
}

/// 校验 OAuth 回调地址、`scheme`、`path`、`error` 与 `state`，并提取一次性授权码。
pub fn validate_and_extract_auth_code(
    callback_uri: &str,
    expected_redirect_uri: &str,
    expected_state: &str,
) -> Result<String, BridgeError> {
    if expected_state.trim().is_empty() {
        return Err(BridgeError::InvalidArgument {
            message: "预期 state 参数不能为空。".to_string(),
        });
    }

    let expected = Url::parse(expected_redirect_uri.trim())
        .map_err(|_| BridgeError::InvalidArgument {
            message: "预期回调地址格式无效。".to_string(),
        })?;
    let actual = Url::parse(callback_uri.trim())
        .map_err(|_| BridgeError::oauth_error("授权回调地址格式无效。"))?;

    if !actual.scheme().eq_ignore_ascii_case(expected.scheme()) {
        return Err(BridgeError::oauth_error("授权回调协议与预期客户端不匹配。"));
    }
    if actual.path() != OAUTH_REDIRECT_PATH || actual.path() != expected.path() {
        return Err(BridgeError::oauth_error("授权回调路径不合法。"));
    }

    let mut error_code: Option<String> = None;
    let mut error_desc: Option<String> = None;
    let mut state: Option<String> = None;
    let mut code: Option<String> = None;

    for (key, value) in actual.query_pairs() {
        match key.as_ref() {
            "error" if !value.trim().is_empty() => error_code = Some(value.into_owned()),
            "error_description" if !value.trim().is_empty() => {
                error_desc = Some(value.into_owned());
            }
            "state" if !value.is_empty() => state = Some(value.into_owned()),
            "code" if !value.is_empty() => code = Some(value.into_owned()),
            _ => {}
        }
    }

    if let Some(err) = error_code {
        let safe_code = sanitize_error_text(&err);
        let detail = error_desc
            .as_deref()
            .map(sanitize_error_text)
            .filter(|text| !text.is_empty());
        let message = match detail {
            Some(desc) => format!("Google 授权返回错误（{safe_code}）：{desc}"),
            None => format!("Google 授权返回错误（{safe_code}）。"),
        };
        return Err(BridgeError::oauth_error(message));
    }

    let received_state = state.ok_or_else(|| BridgeError::oauth_error("授权回调缺少 state 参数。"))?;
    if !constant_time_eq(received_state.as_bytes(), expected_state.as_bytes()) {
        return Err(BridgeError::oauth_error(
            "授权回调 state 校验未通过，已拒绝此次登录结果。",
        ));
    }

    let auth_code = code
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
        .ok_or_else(|| BridgeError::oauth_error("授权回调缺少有效的授权码。"))?;

    Ok(auth_code)
}

/// 从刚经 HTTPS 从 Google 令牌端点取得的 `id_token` JWT 载荷中安全解码显示邮箱。
///
/// 注意：本函数仅用于提取界面显示字段 `email`，不执行签名校验，也不得用于服务端或本地鉴权判断。
pub fn extract_email_from_id_token(id_token: &str) -> Result<String, BridgeError> {
    let trimmed = id_token.trim();
    if trimmed.is_empty() {
        return Err(BridgeError::oauth_error("身份令牌为空，无法解析账号邮箱。"));
    }

    let parts: Vec<&str> = trimmed.split('.').collect();
    if parts.len() != 3 || parts.iter().any(|segment| segment.is_empty()) {
        return Err(BridgeError::oauth_error("身份令牌结构无效，必须包含三段非空 JWT 片段。"));
    }

    let header_bytes = URL_SAFE_NO_PAD
        .decode(parts[0])
        .map_err(|_| BridgeError::oauth_error("身份令牌头部 Base64URL 解码失败。"))?;
    let header_json: Value = serde_json::from_slice(&header_bytes)
        .map_err(|_| BridgeError::oauth_error("身份令牌头部不是合法 JSON 对象。"))?;
    let header_obj = header_json
        .as_object()
        .ok_or_else(|| BridgeError::oauth_error("身份令牌头部必须为 JSON 对象。"))?;
    let alg = header_obj
        .get("alg")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|v| !v.is_empty())
        .ok_or_else(|| BridgeError::oauth_error("身份令牌头部缺少有效的算法字段。"))?;
    if alg.eq_ignore_ascii_case("none") {
        return Err(BridgeError::oauth_error("已拒绝算法为 none 的身份令牌。"));
    }

    let payload_bytes = URL_SAFE_NO_PAD
        .decode(parts[1])
        .map_err(|_| BridgeError::oauth_error("身份令牌载荷 Base64URL 解码失败。"))?;
    let payload_str = std::str::from_utf8(&payload_bytes)
        .map_err(|_| BridgeError::oauth_error("身份令牌载荷不是有效的 UTF-8 文本。"))?;
    let payload_json: Value = serde_json::from_str(payload_str)
        .map_err(|_| BridgeError::oauth_error("身份令牌载荷不是合法 JSON 对象。"))?;
    let payload_obj = payload_json
        .as_object()
        .ok_or_else(|| BridgeError::oauth_error("身份令牌载荷必须为 JSON 对象。"))?;

    let email = payload_obj
        .get("email")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| BridgeError::oauth_error("身份令牌载荷缺少账号邮箱字段。"))?;

    if email.chars().any(|ch| ch.is_whitespace() || ch.is_control()) {
        return Err(BridgeError::oauth_error("身份令牌中的邮箱字段包含非法字符。"));
    }
    let email_parts: Vec<&str> = email.split('@').collect();
    if email_parts.len() != 2 || email_parts[0].is_empty() || email_parts[1].is_empty() {
        return Err(BridgeError::oauth_error("身份令牌中的邮箱字段格式无效。"));
    }

    Ok(email.to_string())
}
