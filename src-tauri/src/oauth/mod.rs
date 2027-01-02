//! Google OAuth 2.0（Custom Tabs + PKCE S256）与 Android Keystore 凭据管理模块。

#[cfg(target_os = "android")]
pub mod android;
pub mod pkce;
pub mod service;

use std::sync::Arc;

use tauri::plugin::{Builder as PluginBuilder, TauriPlugin};
use tauri::{AppHandle, Manager as _, Runtime};

use crate::models::{
    BridgeError, OAuthAccessTokenResult, OAuthGetValidAccessTokenRequest, OAuthSignInRequest,
    OAuthSignInResult, OAuthSignOutResult,
};
use crate::oauth::service::OAuthTokenManager;

/// 挂载在 Tauri 应用状态上的 OAuth 令牌管理器。
#[cfg_attr(not(target_os = "android"), allow(dead_code))]
pub struct OAuthManagerState(pub Arc<OAuthTokenManager>);

/// 初始化 `google-oauth` Tauri 插件；Android 端注册原生 Kotlin `GoogleOAuthPlugin`。
pub fn init_plugin<R: Runtime>() -> TauriPlugin<R> {
    PluginBuilder::<R, ()>::new("google-oauth")
        .setup(|app, api| {
            let manager = OAuthTokenManager::new_default()?;
            app.manage(OAuthManagerState(Arc::new(manager)));

            #[cfg(target_os = "android")]
            {
                let handle = api.register_android_plugin("com.doctor.app", "GoogleOAuthPlugin")?;
                app.manage(android::AndroidBridgeHandle(handle));
            }
            #[cfg(not(target_os = "android"))]
            {
                let _ = api;
            }

            Ok(())
        })
        .build()
}

/// 发起 Google OAuth PKCE S256 登录流程。
pub async fn sign_in_google(
    app: &AppHandle,
    request: OAuthSignInRequest,
) -> Result<OAuthSignInResult, BridgeError> {
    #[cfg(target_os = "android")]
    {
        let client_id = request.client_id.trim();
        let scope = request.scope.trim();
        if client_id.is_empty() || scope.is_empty() {
            return Err(BridgeError::InvalidArgument {
                message: "Google 登录参数 clientId 与 scope 不得为空。".to_string(),
            });
        }

        let bridge = app
            .try_state::<android::AndroidBridgeHandle>()
            .ok_or_else(|| BridgeError::NativeBridgeUnavailable {
                message: "Android 原生授权插件尚未初始化。".to_string(),
            })?;
        let manager = app
            .try_state::<OAuthManagerState>()
            .ok_or_else(|| BridgeError::Internal {
                message: "OAuth 令牌管理器尚未初始化。".to_string(),
            })?;

        let redirect = pkce::derive_reversed_client_redirect(client_id)?;
        let pkce_pair = pkce::PkcePair::generate()?;
        let state = pkce::generate_oauth_state()?;
        let authorize_url = pkce::build_google_authorize_url(
            client_id,
            scope,
            &redirect.redirect_uri,
            &pkce_pair.code_challenge,
            &state,
        )?;

        let callback_uri = bridge
            .launch_custom_tab(&authorize_url, &redirect.scheme, &redirect.path)
            .await?;

        let store = android::AndroidKeystoreTokenStore::new(&bridge);
        manager
            .0
            .complete_sign_in_with_callback(
                &store,
                client_id,
                &callback_uri,
                &redirect.redirect_uri,
                &state,
                &pkce_pair.code_verifier,
            )
            .await
    }

    #[cfg(not(target_os = "android"))]
    {
        let _ = (app, request);
        Err(BridgeError::unsupported_platform(
            "Google Custom Tabs PKCE 登录仅支持 Android 移动端。",
        ))
    }
}

/// 读取或静默刷新有效的 Google Drive 访问令牌。
pub async fn get_valid_access_token(
    app: &AppHandle,
    request: OAuthGetValidAccessTokenRequest,
) -> Result<OAuthAccessTokenResult, BridgeError> {
    #[cfg(target_os = "android")]
    {
        let bridge = app
            .try_state::<android::AndroidBridgeHandle>()
            .ok_or_else(|| BridgeError::NativeBridgeUnavailable {
                message: "Android 原生授权插件尚未初始化。".to_string(),
            })?;
        let manager = app
            .try_state::<OAuthManagerState>()
            .ok_or_else(|| BridgeError::Internal {
                message: "OAuth 令牌管理器尚未初始化。".to_string(),
            })?;

        let store = android::AndroidKeystoreTokenStore::new(&bridge);
        manager
            .0
            .get_valid_access_token(&store, request.force_refresh)
            .await
    }

    #[cfg(not(target_os = "android"))]
    {
        let _ = (app, request);
        Err(BridgeError::unsupported_platform(
            "Android Keystore 令牌续期仅支持 Android 移动端。",
        ))
    }
}

/// 清除本地 Android Keystore 与内存缓存中的 Google OAuth 授权凭据。
pub async fn sign_out_google(app: &AppHandle) -> Result<OAuthSignOutResult, BridgeError> {
    #[cfg(target_os = "android")]
    {
        let bridge = app
            .try_state::<android::AndroidBridgeHandle>()
            .ok_or_else(|| BridgeError::NativeBridgeUnavailable {
                message: "Android 原生授权插件尚未初始化。".to_string(),
            })?;
        let manager = app
            .try_state::<OAuthManagerState>()
            .ok_or_else(|| BridgeError::Internal {
                message: "OAuth 令牌管理器尚未初始化。".to_string(),
            })?;

        let store = android::AndroidKeystoreTokenStore::new(&bridge);
        manager.0.sign_out(&store).await
    }

    #[cfg(not(target_os = "android"))]
    {
        let _ = app;
        Err(BridgeError::unsupported_platform(
            "Android Keystore 凭据清理仅支持 Android 移动端。",
        ))
    }
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
    use std::sync::Arc;

    use base64::engine::general_purpose::URL_SAFE_NO_PAD;
    use base64::Engine as _;
    use serde_json::json;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;
    use tokio::sync::{Barrier, Mutex};
    use url::form_urlencoded;

    use super::pkce::*;
    use super::service::*;
    use crate::models::BridgeError;

    struct FakeClock(AtomicU64);

    impl FakeClock {
        fn new(initial_ms: u64) -> Self {
            Self(AtomicU64::new(initial_ms))
        }

        fn advance_ms(&self, delta_ms: u64) {
            self.0.fetch_add(delta_ms, Ordering::SeqCst);
        }
    }

    impl Clock for FakeClock {
        fn now_ms(&self) -> u64 {
            self.0.load(Ordering::SeqCst)
        }
    }

    #[derive(Default)]
    struct InMemoryTokenStore {
        session: Mutex<Option<StoredOAuthSession>>,
        clear_count: AtomicUsize,
        save_count: AtomicUsize,
    }

    impl RefreshTokenStore for InMemoryTokenStore {
        fn save_session(
            &self,
            session: StoredOAuthSession,
        ) -> BoxFuture<'_, Result<(), BridgeError>> {
            Box::pin(async move {
                self.save_count.fetch_add(1, Ordering::SeqCst);
                *self.session.lock().await = Some(session);
                Ok(())
            })
        }

        fn load_session(&self) -> BoxFuture<'_, Result<Option<StoredOAuthSession>, BridgeError>> {
            Box::pin(async move { Ok(self.session.lock().await.clone()) })
        }

        fn clear_session(&self) -> BoxFuture<'_, Result<(), BridgeError>> {
            Box::pin(async move {
                self.clear_count.fetch_add(1, Ordering::SeqCst);
                *self.session.lock().await = None;
                Ok(())
            })
        }
    }

    fn build_fake_jwt(header_json: &str, payload_json: &str) -> String {
        let h = URL_SAFE_NO_PAD.encode(header_json.as_bytes());
        let p = URL_SAFE_NO_PAD.encode(payload_json.as_bytes());
        let s = URL_SAFE_NO_PAD.encode(b"mock-signature");
        format!("{h}.{p}.{s}")
    }

    async fn read_http_request_body(socket: &mut tokio::net::TcpStream) -> String {
        let mut buf = Vec::with_capacity(2048);
        let mut chunk = [0u8; 1024];
        let header_end = loop {
            let n = socket.read(&mut chunk).await.expect("读取 Mock HTTP 请求头失败");
            if n == 0 {
                break None;
            }
            buf.extend_from_slice(&chunk[..n]);
            if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                break Some(pos + 4);
            }
        }
        .expect("未检测到 HTTP 请求头结束边界");

        let headers = String::from_utf8_lossy(&buf[..header_end]);
        let content_length = headers
            .lines()
            .find_map(|line| {
                let (k, v) = line.split_once(':')?;
                if k.eq_ignore_ascii_case("content-length") {
                    v.trim().parse::<usize>().ok()
                } else {
                    None
                }
            })
            .unwrap_or(0);

        while buf.len() - header_end < content_length {
            let n = socket.read(&mut chunk).await.expect("读取 Mock HTTP 请求体失败");
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&chunk[..n]);
        }

        String::from_utf8_lossy(&buf[header_end..]).into_owned()
    }

    async fn spawn_mock_token_server<F>(handler: F) -> (String, tokio::task::JoinHandle<()>)
    where
        F: Fn(usize, String) -> (u16, String) + Send + Sync + 'static,
    {
        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .expect("绑定本地 Mock TcpListener 失败");
        let addr = listener.local_addr().expect("读取本地监听地址失败");
        let endpoint = format!("http://{addr}/token");
        let counter = Arc::new(AtomicUsize::new(0));
        let handler = Arc::new(handler);

        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    break;
                };
                let seq = counter.fetch_add(1, Ordering::SeqCst) + 1;
                let handler = Arc::clone(&handler);
                tokio::spawn(async move {
                    let body = read_http_request_body(&mut socket).await;
                    let (status, resp_json) = handler(seq, body);
                    let status_text = match status {
                        200 => "OK",
                        400 => "Bad Request",
                        _ => "Internal Server Error",
                    };
                    let response = format!(
                        "HTTP/1.1 {status} {status_text}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{resp_json}",
                        resp_json.len()
                    );
                    let _ = socket.write_all(response.as_bytes()).await;
                    let _ = socket.shutdown().await;
                });
            }
        });

        (endpoint, task)
    }

    #[test]
    fn pkce_s256_matches_rfc7636_vector_and_generates_valid_pairs() {
        // RFC 7636 附录 B 标准测试向量。
        let rfc_verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk";
        let rfc_expected_challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM";
        assert_eq!(
            compute_pkce_s256_challenge(rfc_verifier).expect("RFC 向量计算失败"),
            rfc_expected_challenge
        );
        assert!(verify_pkce_s256(rfc_verifier, rfc_expected_challenge));
        assert!(!verify_pkce_s256(rfc_verifier, "wrong_challenge"));

        let generated = PkcePair::generate().expect("生成随机 PKCE 配对失败");
        assert_eq!(generated.code_verifier.len(), 43);
        assert!(verify_pkce_s256(
            &generated.code_verifier,
            &generated.code_challenge
        ));
        assert!(validate_pkce_verifier("too-short").is_err());
        assert!(validate_pkce_verifier(&"a".repeat(129)).is_err());
        assert!(validate_pkce_verifier(&format!("{} space", "a".repeat(40))).is_err());
    }

    #[test]
    fn derives_reversed_client_id_redirect_uri_and_rejects_invalid_ids() {
        let redirect = derive_reversed_client_redirect("123456-abcdef.apps.googleusercontent.com")
            .expect("推导合法客户端 ID 回调失败");
        assert_eq!(redirect.scheme, "com.googleusercontent.apps.123456-abcdef");
        assert_eq!(redirect.path, "/oauth2redirect");
        assert_eq!(
            redirect.redirect_uri,
            "com.googleusercontent.apps.123456-abcdef:/oauth2redirect"
        );

        for invalid in [
            "",
            ".apps.googleusercontent.com",
            "12345.example.com",
            "12345/bad.apps.googleusercontent.com",
            "12345 bad.apps.googleusercontent.com",
            "12345..678.apps.googleusercontent.com",
        ] {
            assert!(
                derive_reversed_client_redirect(invalid).is_err(),
                "非法客户端 ID 应被拒绝：{invalid}"
            );
        }
    }

    #[test]
    fn callback_validation_accepts_matching_state_and_rejects_mismatch_or_error() {
        let expected_redirect = "com.googleusercontent.apps.12345:/oauth2redirect";
        let expected_state = "state_value_0123456789abcdef";

        let valid_cb =
            "com.googleusercontent.apps.12345:/oauth2redirect?state=state_value_0123456789abcdef&code=auth_code_xyz";
        let code = validate_and_extract_auth_code(valid_cb, expected_redirect, expected_state)
            .expect("合法回调应提取授权码");
        assert_eq!(code, "auth_code_xyz");

        let mismatched_state =
            "com.googleusercontent.apps.12345:/oauth2redirect?state=tampered_state&code=auth_code_xyz";
        assert!(validate_and_extract_auth_code(
            mismatched_state,
            expected_redirect,
            expected_state
        )
        .is_err());

        let missing_state =
            "com.googleusercontent.apps.12345:/oauth2redirect?code=auth_code_xyz";
        assert!(
            validate_and_extract_auth_code(missing_state, expected_redirect, expected_state)
                .is_err()
        );

        let error_cb =
            "com.googleusercontent.apps.12345:/oauth2redirect?error=access_denied&error_description=User%20canceled&state=state_value_0123456789abcdef";
        let err = validate_and_extract_auth_code(error_cb, expected_redirect, expected_state)
            .expect_err("error 参数应被拒绝");
        assert!(err.to_string().contains("access_denied"));

        let wrong_scheme =
            "com.evil.app:/oauth2redirect?state=state_value_0123456789abcdef&code=auth_code_xyz";
        assert!(
            validate_and_extract_auth_code(wrong_scheme, expected_redirect, expected_state)
                .is_err()
        );
    }

    #[test]
    fn extract_email_from_id_token_handles_valid_and_malformed_jwts() {
        let valid_jwt = build_fake_jwt(
            r#"{"alg":"RS256","typ":"JWT"}"#,
            r#"{"sub":"12345","email":"alice@example.com"}"#,
        );
        assert_eq!(
            extract_email_from_id_token(&valid_jwt).expect("合法 JWT 应提取邮箱"),
            "alice@example.com"
        );

        let none_alg = build_fake_jwt(r#"{"alg":"none"}"#, r#"{"email":"alice@example.com"}"#);
        let missing_email = build_fake_jwt(r#"{"alg":"RS256"}"#, r#"{"sub":"12345"}"#);
        let bad_email = build_fake_jwt(r#"{"alg":"RS256"}"#, r#"{"email":"not-an-email"}"#);
        let bad_payload_b64 = "eyJhbGciOiJSUzI1NiJ9.!!!invalid!!!.c2ln";

        for malformed in [
            "",
            "only-one-part",
            "a.b",
            "a.b.",
            "a.b.c.d",
            none_alg.as_str(),
            missing_email.as_str(),
            bad_email.as_str(),
            bad_payload_b64,
        ] {
            assert!(
                extract_email_from_id_token(malformed).is_err(),
                "畸形 JWT 应被拒绝：{malformed}"
            );
        }
    }

    #[tokio::test]
    async fn token_manager_refreshes_60s_early_supports_force_refresh_and_omits_client_secret() {
        let captured_bodies = Arc::new(std::sync::Mutex::new(Vec::<String>::new()));
        let captured_clone = Arc::clone(&captured_bodies);
        let fake_id_token = build_fake_jwt(
            r#"{"alg":"RS256"}"#,
            r#"{"email":"owner@example.com"}"#,
        );
        let id_token_clone = fake_id_token.clone();

        let (endpoint, server_task) = spawn_mock_token_server(move |seq, body| {
            captured_clone
                .lock()
                .expect("记录 Mock 请求体失败")
                .push(body);
            if seq == 1 {
                (
                    200,
                    json!({
                        "access_token": "tok_initial",
                        "expires_in": 3600,
                        "refresh_token": "ref_initial",
                        "id_token": id_token_clone
                    })
                    .to_string(),
                )
            } else if seq == 2 {
                (
                    200,
                    json!({
                        "access_token": "tok_early_refresh",
                        "expires_in": 3600
                    })
                    .to_string(),
                )
            } else {
                (
                    200,
                    json!({
                        "access_token": "tok_forced_refresh",
                        "expires_in": 3600,
                        "refresh_token": "ref_rotated"
                    })
                    .to_string(),
                )
            }
        })
        .await;

        let clock = Arc::new(FakeClock::new(1_000_000));
        let manager =
            OAuthTokenManager::new(endpoint, clock.clone()).expect("创建令牌管理器失败");
        let store = InMemoryTokenStore::default();

        let sign_in = manager
            .exchange_authorization_code(
                &store,
                "12345.apps.googleusercontent.com",
                "code_abc",
                "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
                "com.googleusercontent.apps.12345:/oauth2redirect",
            )
            .await
            .expect("授权码换取应成功");
        assert_eq!(sign_in.access_token, "tok_initial");
        assert_eq!(sign_in.email, "owner@example.com");
        assert_eq!(sign_in.expires_at_ms, 1_000_000 + 3_600_000);

        // 距离过期还有 61 秒：应直接命中内存缓存。
        clock.advance_ms(3_539_000);
        let cached = manager
            .get_valid_access_token(&store, false)
            .await
            .expect("未进入 60 秒窗口应命中缓存");
        assert_eq!(cached.access_token, "tok_initial");

        // 距离过期恰为 60 秒：应主动触发提前静默续期。
        clock.advance_ms(1_000);
        let refreshed = manager
            .get_valid_access_token(&store, false)
            .await
            .expect("进入 60 秒窗口应主动续期");
        assert_eq!(refreshed.access_token, "tok_early_refresh");

        // 显式 force_refresh=true：即使未过期也必须强制刷新并保存轮换后的 refresh_token。
        let forced = manager
            .get_valid_access_token(&store, true)
            .await
            .expect("force_refresh 应强制续期");
        assert_eq!(forced.access_token, "tok_forced_refresh");
        assert_eq!(
            store
                .load_session()
                .await
                .expect("读取测试存储失败")
                .expect("应存在会话")
                .refresh_token,
            "ref_rotated"
        );

        // 退出登录应清空内存与持久化存储。
        let sign_out = manager.sign_out(&store).await.expect("退出登录应成功");
        assert!(sign_out.cleared);
        assert!(store.load_session().await.expect("读取测试存储失败").is_none());
        assert!(manager.get_valid_access_token(&store, false).await.is_err());

        let bodies = captured_bodies.lock().expect("读取 Mock 请求体失败");
        assert_eq!(bodies.len(), 3, "共应发起 3 次令牌端点请求");
        for body in bodies.iter() {
            let pairs: Vec<(String, String)> = form_urlencoded::parse(body.as_bytes())
                .map(|(k, v)| (k.into_owned(), v.into_owned()))
                .collect();
            assert!(
                !pairs.iter().any(|(k, _)| k == "client_secret"),
                "公共 Android 客户端请求不得携带 client_secret"
            );
        }
        drop(bodies);

        server_task.abort();
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn single_flight_refresh_lock_issues_only_one_remote_request() {
        let remote_hits = Arc::new(AtomicUsize::new(0));
        let hits_clone = Arc::clone(&remote_hits);

        let (endpoint, server_task) = spawn_mock_token_server(move |_seq, _body| {
            hits_clone.fetch_add(1, Ordering::SeqCst);
            std::thread::sleep(std::time::Duration::from_millis(80));
            (
                200,
                json!({
                    "access_token": "tok_single_flight",
                    "expires_in": 3600
                })
                .to_string(),
            )
        })
        .await;

        let clock = Arc::new(FakeClock::new(2_000_000));
        let manager =
            Arc::new(OAuthTokenManager::new(endpoint, clock).expect("创建令牌管理器失败"));
        let store = Arc::new(InMemoryTokenStore::default());
        store
            .save_session(StoredOAuthSession {
                refresh_token: "ref_seed".to_string(),
                client_id: "12345.apps.googleusercontent.com".to_string(),
                email: "user@example.com".to_string(),
            })
            .await
            .expect("写入初始测试会话失败");

        let barrier = Arc::new(Barrier::new(8));
        let mut handles = Vec::new();
        for _ in 0..8 {
            let m = Arc::clone(&manager);
            let s = Arc::clone(&store);
            let b = Arc::clone(&barrier);
            handles.push(tokio::spawn(async move {
                b.wait().await;
                m.get_valid_access_token(&*s, false).await
            }));
        }

        for handle in handles {
            let res = handle
                .await
                .expect("并发任务不应 panic")
                .expect("并发刷新应全部成功");
            assert_eq!(res.access_token, "tok_single_flight");
        }
        assert_eq!(
            remote_hits.load(Ordering::SeqCst),
            1,
            "8 个并发刷新请求只允许发出 1 次远端续期请求"
        );

        server_task.abort();
    }
}
