//! Android 端 Tauri 插件桥接层，封装对 `GoogleOAuthPlugin` 的强类型异步调用。

use serde::{Deserialize, Serialize};
use tauri::plugin::mobile::PluginInvokeError;
use tauri::plugin::PluginHandle;
use tauri::{Runtime, Wry};

use crate::models::{
    BridgeError, CaptureWebviewReason, OpenCaptureWebviewRequest, OpenCaptureWebviewResult,
    PendingSharePayload, ShareSourceAction,
};
use crate::oauth::service::{BoxFuture, RefreshTokenStore, StoredOAuthSession};

/// 持有 Android 原生插件句柄的受管状态对象。
pub struct AndroidBridgeHandle<R: Runtime = Wry>(pub PluginHandle<R>);

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct LaunchCustomTabArgs<'a> {
    auth_url: &'a str,
    expected_scheme: &'a str,
    expected_path: &'a str,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct LaunchCustomTabResponse {
    callback_uri: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct StoreRefreshTokenArgs<'a> {
    refresh_token: &'a str,
    client_id: &'a str,
    email: &'a str,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct StoreRefreshTokenResponse {
    stored: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct LoadRefreshTokenResponse {
    has_token: bool,
    refresh_token: Option<String>,
    client_id: Option<String>,
    email: Option<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ClearRefreshTokenResponse {
    cleared: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ConsumePendingShareResponse {
    has_share: bool,
    url: Option<String>,
    text: Option<String>,
    title: Option<String>,
    source_action: Option<ShareSourceAction>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct OpenCaptureWebviewArgs<'a> {
    url: &'a str,
    reason: CaptureWebviewReason,
}

fn map_oauth_plugin_error(err: PluginInvokeError) -> BridgeError {
    match err {
        PluginInvokeError::InvokeRejected(resp) => {
            let safe_msg = resp
                .message
                .filter(|msg| !msg.trim().is_empty())
                .unwrap_or_else(|| "原生授权插件调用被拒绝。".to_string());
            BridgeError::oauth_error(safe_msg)
        }
        _ => BridgeError::oauth_error("调用 Android 原生授权插件失败。"),
    }
}

fn map_share_plugin_error(err: PluginInvokeError) -> BridgeError {
    match err {
        PluginInvokeError::InvokeRejected(resp) => {
            let safe_msg = resp
                .message
                .filter(|msg| !msg.trim().is_empty())
                .unwrap_or_else(|| "原生分享意图读取被拒绝。".to_string());
            BridgeError::share_error(safe_msg)
        }
        _ => BridgeError::share_error("调用 Android 原生分享意图桥接失败。"),
    }
}

fn map_webview_plugin_error(err: PluginInvokeError) -> BridgeError {
    match err {
        PluginInvokeError::InvokeRejected(resp) => {
            let safe_msg = resp
                .message
                .filter(|msg| !msg.trim().is_empty())
                .unwrap_or_else(|| "原生受控网页视图调用被拒绝。".to_string());
            BridgeError::webview_error(safe_msg)
        }
        _ => BridgeError::webview_error("调用 Android 受控网页视图插件失败。"),
    }
}

impl<R: Runtime> AndroidBridgeHandle<R> {
    /// 拉起 Custom Tabs 打开 Google OAuth 授权页并等待单次回调 URI。
    pub async fn launch_custom_tab(
        &self,
        auth_url: &str,
        expected_scheme: &str,
        expected_path: &str,
    ) -> Result<String, BridgeError> {
        let response: LaunchCustomTabResponse = self
            .0
            .run_mobile_plugin_async(
                "launchCustomTab",
                LaunchCustomTabArgs {
                    auth_url,
                    expected_scheme,
                    expected_path,
                },
            )
            .await
            .map_err(map_oauth_plugin_error)?;
        let callback = response.callback_uri.trim().to_string();
        if callback.is_empty() {
            return Err(BridgeError::oauth_error("原生授权插件返回了空回调地址。"));
        }
        Ok(callback)
    }

    /// 调用 Android Keystore 插件加密保存 `refresh_token` 与会话元数据。
    pub async fn store_refresh_token(
        &self,
        session: StoredOAuthSession,
    ) -> Result<(), BridgeError> {
        let response: StoreRefreshTokenResponse = self
            .0
            .run_mobile_plugin_async(
                "storeRefreshToken",
                StoreRefreshTokenArgs {
                    refresh_token: &session.refresh_token,
                    client_id: &session.client_id,
                    email: &session.email,
                },
            )
            .await
            .map_err(map_oauth_plugin_error)?;
        if !response.stored {
            return Err(BridgeError::oauth_error(
                "Android Keystore 未能完成凭据加密保存。",
            ));
        }
        Ok(())
    }

    /// 从 Android Keystore 插件读取并解密 `refresh_token` 会话。
    pub async fn load_refresh_token(&self) -> Result<Option<StoredOAuthSession>, BridgeError> {
        let response: LoadRefreshTokenResponse = self
            .0
            .run_mobile_plugin_async("loadRefreshToken", serde_json::json!({}))
            .await
            .map_err(map_oauth_plugin_error)?;
        if !response.has_token {
            return Ok(None);
        }
        let refresh_token = response
            .refresh_token
            .filter(|v| !v.trim().is_empty())
            .ok_or_else(|| BridgeError::oauth_error("Keystore 返回了不完整的 refresh_token。"))?;
        let client_id = response
            .client_id
            .filter(|v| !v.trim().is_empty())
            .ok_or_else(|| BridgeError::oauth_error("Keystore 返回了不完整的 clientId。"))?;
        let email = response.email.unwrap_or_default();
        Ok(Some(StoredOAuthSession {
            refresh_token,
            client_id,
            email,
        }))
    }

    /// 清空 Android Keystore 插件中的加密凭据。
    pub async fn clear_refresh_token(&self) -> Result<bool, BridgeError> {
        let response: ClearRefreshTokenResponse = self
            .0
            .run_mobile_plugin_async("clearRefreshToken", serde_json::json!({}))
            .await
            .map_err(map_oauth_plugin_error)?;
        Ok(response.cleared)
    }

    /// 原子消费原生侧暂存的完整分享意图载荷（无截断）。
    pub async fn consume_pending_share(&self) -> Result<Option<PendingSharePayload>, BridgeError> {
        let response: ConsumePendingShareResponse = self
            .0
            .run_mobile_plugin_async("consumePendingShare", serde_json::json!({}))
            .await
            .map_err(map_share_plugin_error)?;
        if !response.has_share {
            return Ok(None);
        }
        Ok(Some(PendingSharePayload {
            url: response.url,
            text: response.text,
            title: response.title,
            source_action: response.source_action,
        }))
    }

    /// 拉起原生受控 `CaptureWebViewActivity` 兜底采集页面 DOM。
    pub async fn open_capture_webview(
        &self,
        request: &OpenCaptureWebviewRequest,
    ) -> Result<OpenCaptureWebviewResult, BridgeError> {
        self.0
            .run_mobile_plugin_async(
                "openCaptureWebview",
                OpenCaptureWebviewArgs {
                    url: &request.url,
                    reason: request.reason,
                },
            )
            .await
            .map_err(map_webview_plugin_error)
    }
}

/// 将 `AndroidBridgeHandle` 适配为 `RefreshTokenStore` 供 `OAuthTokenManager` 复用。
pub struct AndroidKeystoreTokenStore<'a, R: Runtime = Wry> {
    handle: &'a AndroidBridgeHandle<R>,
}

impl<'a, R: Runtime> AndroidKeystoreTokenStore<'a, R> {
    pub fn new(handle: &'a AndroidBridgeHandle<R>) -> Self {
        Self { handle }
    }
}

impl<R: Runtime> RefreshTokenStore for AndroidKeystoreTokenStore<'_, R> {
    fn save_session(&self, session: StoredOAuthSession) -> BoxFuture<'_, Result<(), BridgeError>> {
        Box::pin(async move { self.handle.store_refresh_token(session).await })
    }

    fn load_session(&self) -> BoxFuture<'_, Result<Option<StoredOAuthSession>, BridgeError>> {
        Box::pin(async move { self.handle.load_refresh_token().await })
    }

    fn clear_session(&self) -> BoxFuture<'_, Result<(), BridgeError>> {
        Box::pin(async move { self.handle.clear_refresh_token().await.map(|_| ()) })
    }
}
