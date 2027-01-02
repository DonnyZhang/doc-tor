//! OAuth 2.0 令牌交换、内存缓存、提前 60 秒续期、单飞并发刷新锁与退出清理核心服务。

use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use reqwest::header::CONTENT_TYPE;
use reqwest::redirect::Policy;
use reqwest::Client;
use serde::Deserialize;
use tokio::sync::{Mutex, RwLock};
use url::form_urlencoded;

use crate::models::{BridgeError, OAuthAccessTokenResult, OAuthSignInResult, OAuthSignOutResult};
use crate::oauth::pkce::{extract_email_from_id_token, validate_and_extract_auth_code};

/// Google 官方 OAuth 2.0 令牌端点。
pub const GOOGLE_TOKEN_ENDPOINT: &str = "https://oauth2.googleapis.com/token";
/// 访问令牌过期前主动静默续期的提前量（60 秒）。
pub const REFRESH_LEEWAY_MS: u64 = 60_000;

/// 装箱异步返回值类型别名，避免引入额外过程宏依赖。
pub type BoxFuture<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

/// 经 Android Keystore 加密持久化的 OAuth 会话信息（严禁明文落盘或打印日志）。
#[derive(Clone, PartialEq, Eq)]
pub struct StoredOAuthSession {
    pub refresh_token: String,
    pub client_id: String,
    pub email: String,
}

impl std::fmt::Debug for StoredOAuthSession {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("StoredOAuthSession")
            .field("refresh_token", &"<redacted>")
            .field("client_id", &self.client_id)
            .field("email", &self.email)
            .finish()
    }
}

/// 可注入时钟抽象，便于离线单测精确验证提前 60 秒续期边界。
pub trait Clock: Send + Sync {
    fn now_ms(&self) -> u64;
}

/// 基于系统墙钟的默认时钟实现。
#[derive(Debug, Default)]
pub struct SystemClock;

impl Clock for SystemClock {
    fn now_ms(&self) -> u64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_millis() as u64)
            .unwrap_or(0)
    }
}

/// 持久化 `refresh_token` 的异步存储抽象（Android 端委托给 Keystore，单测端使用内存实现）。
pub trait RefreshTokenStore: Send + Sync {
    fn save_session(&self, session: StoredOAuthSession) -> BoxFuture<'_, Result<(), BridgeError>>;
    fn load_session(&self) -> BoxFuture<'_, Result<Option<StoredOAuthSession>, BridgeError>>;
    fn clear_session(&self) -> BoxFuture<'_, Result<(), BridgeError>>;
}

#[derive(Clone)]
struct CachedAccessToken {
    access_token: String,
    expires_at_ms: u64,
}

#[derive(Default)]
struct CacheState {
    token: Option<CachedAccessToken>,
    generation: u64,
}

#[derive(Deserialize)]
struct TokenEndpointSuccessResponse {
    access_token: Option<String>,
    expires_in: Option<u64>,
    id_token: Option<String>,
    refresh_token: Option<String>,
}

#[derive(Deserialize)]
struct TokenEndpointErrorResponse {
    error: Option<String>,
    error_description: Option<String>,
}

fn sanitize_remote_error(raw: &str) -> String {
    raw.chars()
        .filter(|ch| !ch.is_control())
        .take(160)
        .collect::<String>()
        .trim()
        .to_string()
}

fn is_token_fresh(token: &CachedAccessToken, now_ms: u64) -> bool {
    token.expires_at_ms > now_ms.saturating_add(REFRESH_LEEWAY_MS)
}

/// 负责管理 Google OAuth 内存访问令牌缓存与单飞并发刷新的线程安全管理器。
pub struct OAuthTokenManager {
    http: Client,
    token_endpoint: String,
    clock: Arc<dyn Clock>,
    cache: RwLock<CacheState>,
    refresh_lock: Mutex<()>,
}

impl OAuthTokenManager {
    /// 创建指向 Google 官方令牌端点的默认管理器。
    pub fn new_default() -> Result<Self, BridgeError> {
        Self::new(GOOGLE_TOKEN_ENDPOINT.to_string(), Arc::new(SystemClock))
    }

    /// 使用指定令牌端点与时钟创建管理器（便于本地 Mock 服务离线单测）。
    pub fn new(token_endpoint: String, clock: Arc<dyn Clock>) -> Result<Self, BridgeError> {
        let http = Client::builder()
            .connect_timeout(Duration::from_secs(10))
            .timeout(Duration::from_secs(20))
            .redirect(Policy::none())
            .build()
            .map_err(|_| BridgeError::oauth_error("初始化 OAuth HTTP 客户端失败。"))?;
        Ok(Self {
            http,
            token_endpoint,
            clock,
            cache: RwLock::new(CacheState::default()),
            refresh_lock: Mutex::new(()),
        })
    }

    /// 完整串联回调校验（含 `state` 防 CSRF 校验）与授权码交换流程。
    pub async fn complete_sign_in_with_callback<S: RefreshTokenStore>(
        &self,
        store: &S,
        client_id: &str,
        callback_uri: &str,
        expected_redirect_uri: &str,
        expected_state: &str,
        code_verifier: &str,
    ) -> Result<OAuthSignInResult, BridgeError> {
        let auth_code =
            validate_and_extract_auth_code(callback_uri, expected_redirect_uri, expected_state)?;
        self.exchange_authorization_code(
            store,
            client_id,
            &auth_code,
            code_verifier,
            expected_redirect_uri,
        )
        .await
    }

    /// 使用 PKCE `code_verifier` 向令牌端点交换访问令牌与长期 `refresh_token`（无 `client_secret`）。
    pub async fn exchange_authorization_code<S: RefreshTokenStore>(
        &self,
        store: &S,
        client_id: &str,
        code: &str,
        code_verifier: &str,
        redirect_uri: &str,
    ) -> Result<OAuthSignInResult, BridgeError> {
        let form_body = form_urlencoded::Serializer::new(String::new())
            .append_pair("grant_type", "authorization_code")
            .append_pair("client_id", client_id.trim())
            .append_pair("code", code.trim())
            .append_pair("code_verifier", code_verifier.trim())
            .append_pair("redirect_uri", redirect_uri.trim())
            .finish();

        let response = self
            .http
            .post(&self.token_endpoint)
            .header(CONTENT_TYPE, "application/x-www-form-urlencoded")
            .body(form_body)
            .send()
            .await
            .map_err(|err| {
                if err.is_timeout() {
                    BridgeError::Network {
                        message: "请求 Google 授权令牌端点超时。".to_string(),
                    }
                } else {
                    BridgeError::Network {
                        message: "连接 Google 授权令牌端点失败。".to_string(),
                    }
                }
            })?;

        let status = response.status();
        if !status.is_success() {
            let err_payload = response.json::<TokenEndpointErrorResponse>().await.ok();
            let err_code = err_payload
                .as_ref()
                .and_then(|p| p.error.as_deref())
                .map(sanitize_remote_error)
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| format!("http_{}", status.as_u16()));
            let err_desc = err_payload
                .as_ref()
                .and_then(|p| p.error_description.as_deref())
                .map(sanitize_remote_error)
                .filter(|s| !s.is_empty());
            let message = match err_desc {
                Some(desc) => format!("授权码换取令牌失败（{err_code}）：{desc}"),
                None => format!("授权码换取令牌失败（{err_code}）。"),
            };
            return Err(BridgeError::oauth_error(message));
        }

        let payload: TokenEndpointSuccessResponse = response
            .json()
            .await
            .map_err(|_| BridgeError::oauth_error("解析 Google 授权令牌响应失败。"))?;

        let access_token = payload
            .access_token
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty())
            .ok_or_else(|| BridgeError::oauth_error("令牌响应缺少有效的 access_token。"))?;
        let expires_in = payload
            .expires_in
            .filter(|seconds| *seconds > 0)
            .ok_or_else(|| BridgeError::oauth_error("令牌响应缺少有效的 expires_in。"))?;
        let id_token = payload
            .id_token
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty())
            .ok_or_else(|| BridgeError::oauth_error("令牌响应缺少有效的 id_token。"))?;

        let email = extract_email_from_id_token(&id_token)?;
        let refresh_token_from_resp = payload
            .refresh_token
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty());

        let effective_refresh_token = match refresh_token_from_resp {
            Some(token) => token,
            None => {
                let existing = store.load_session().await?;
                match existing {
                    Some(session)
                        if session.client_id == client_id.trim()
                            && !session.refresh_token.trim().is_empty() =>
                    {
                        session.refresh_token
                    }
                    _ => {
                        return Err(BridgeError::oauth_error(
                            "Google 未返回 refresh_token 且本地无可用会话，请重新授权。",
                        ));
                    }
                }
            }
        };

        store
            .save_session(StoredOAuthSession {
                refresh_token: effective_refresh_token,
                client_id: client_id.trim().to_string(),
                email: email.clone(),
            })
            .await?;

        let expires_at_ms = self
            .clock
            .now_ms()
            .saturating_add(expires_in.saturating_mul(1_000));

        let _guard = self.refresh_lock.lock().await;
        {
            let mut state = self.cache.write().await;
            state.generation = state.generation.saturating_add(1);
            state.token = Some(CachedAccessToken {
                access_token: access_token.clone(),
                expires_at_ms,
            });
        }

        Ok(OAuthSignInResult {
            access_token,
            id_token,
            expires_at_ms,
            email,
        })
    }

    /// 获取有效访问令牌；过期前 60 秒或 `force_refresh=true` 时通过单飞锁静默续期。
    pub async fn get_valid_access_token<S: RefreshTokenStore>(
        &self,
        store: &S,
        force_refresh: bool,
    ) -> Result<OAuthAccessTokenResult, BridgeError> {
        let now_ms = self.clock.now_ms();
        let observed_generation = {
            let state = self.cache.read().await;
            if !force_refresh {
                if let Some(cached) = &state.token {
                    if is_token_fresh(cached, now_ms) {
                        return Ok(OAuthAccessTokenResult {
                            access_token: cached.access_token.clone(),
                            expires_at_ms: cached.expires_at_ms,
                        });
                    }
                }
            }
            state.generation
        };

        let _guard = self.refresh_lock.lock().await;
        let now_after_lock = self.clock.now_ms();
        {
            let state = self.cache.read().await;
            if let Some(cached) = &state.token {
                let already_refreshed = state.generation > observed_generation;
                if is_token_fresh(cached, now_after_lock) && (!force_refresh || already_refreshed) {
                    return Ok(OAuthAccessTokenResult {
                        access_token: cached.access_token.clone(),
                        expires_at_ms: cached.expires_at_ms,
                    });
                }
            }
        }

        let stored = store.load_session().await?.ok_or_else(|| BridgeError::Unauthorized {
            message: "尚未登录或本地授权会话已被清除，请重新登录 Google 账号。".to_string(),
        })?;
        if stored.refresh_token.trim().is_empty() || stored.client_id.trim().is_empty() {
            return Err(BridgeError::Unauthorized {
                message: "本地保存的授权会话不完整，请重新登录 Google 账号。".to_string(),
            });
        }

        let form_body = form_urlencoded::Serializer::new(String::new())
            .append_pair("grant_type", "refresh_token")
            .append_pair("client_id", stored.client_id.trim())
            .append_pair("refresh_token", stored.refresh_token.trim())
            .finish();

        let response = self
            .http
            .post(&self.token_endpoint)
            .header(CONTENT_TYPE, "application/x-www-form-urlencoded")
            .body(form_body)
            .send()
            .await
            .map_err(|err| {
                if err.is_timeout() {
                    BridgeError::Network {
                        message: "续期 Google 访问令牌请求超时。".to_string(),
                    }
                } else {
                    BridgeError::Network {
                        message: "连接 Google 令牌续期端点失败。".to_string(),
                    }
                }
            })?;

        let status = response.status();
        if !status.is_success() {
            let err_payload = response.json::<TokenEndpointErrorResponse>().await.ok();
            let err_code = err_payload
                .as_ref()
                .and_then(|p| p.error.as_deref())
                .map(sanitize_remote_error)
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| format!("http_{}", status.as_u16()));
            let err_desc = err_payload
                .as_ref()
                .and_then(|p| p.error_description.as_deref())
                .map(sanitize_remote_error)
                .filter(|s| !s.is_empty());

            if err_code.eq_ignore_ascii_case("invalid_grant") {
                let mut state = self.cache.write().await;
                state.generation = state.generation.saturating_add(1);
                state.token = None;
                let message = match err_desc {
                    Some(desc) => format!("Google 账号授权已失效，请重新登录（{desc}）。"),
                    None => "Google 账号授权已失效，请重新登录。".to_string(),
                };
                return Err(BridgeError::Unauthorized { message });
            }

            let message = match err_desc {
                Some(desc) => format!("续期访问令牌失败（{err_code}）：{desc}"),
                None => format!("续期访问令牌失败（{err_code}）。"),
            };
            return Err(BridgeError::oauth_error(message));
        }

        let payload: TokenEndpointSuccessResponse = response
            .json()
            .await
            .map_err(|_| BridgeError::oauth_error("解析 Google 续期令牌响应失败。"))?;
        let access_token = payload
            .access_token
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty())
            .ok_or_else(|| BridgeError::oauth_error("续期响应缺少有效的 access_token。"))?;
        let expires_in = payload
            .expires_in
            .filter(|seconds| *seconds > 0)
            .ok_or_else(|| BridgeError::oauth_error("续期响应缺少有效的 expires_in。"))?;

        if let Some(rotated_refresh_token) = payload
            .refresh_token
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty())
        {
            store
                .save_session(StoredOAuthSession {
                    refresh_token: rotated_refresh_token,
                    client_id: stored.client_id,
                    email: stored.email,
                })
                .await?;
        }

        let expires_at_ms = self
            .clock
            .now_ms()
            .saturating_add(expires_in.saturating_mul(1_000));
        {
            let mut state = self.cache.write().await;
            state.generation = state.generation.saturating_add(1);
            state.token = Some(CachedAccessToken {
                access_token: access_token.clone(),
                expires_at_ms,
            });
        }

        Ok(OAuthAccessTokenResult {
            access_token,
            expires_at_ms,
        })
    }

    /// 清理内存缓存并清空持久化 `refresh_token`。
    pub async fn sign_out<S: RefreshTokenStore>(
        &self,
        store: &S,
    ) -> Result<OAuthSignOutResult, BridgeError> {
        let _guard = self.refresh_lock.lock().await;
        {
            let mut state = self.cache.write().await;
            state.generation = state.generation.saturating_add(1);
            state.token = None;
        }
        store.clear_session().await?;
        Ok(OAuthSignOutResult { cleared: true })
    }
}
