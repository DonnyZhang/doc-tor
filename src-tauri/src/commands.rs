//! 对前端暴露的全部 5 个强类型 Tauri v2 IPC 命令入口。
//!
//! Tauri v2 默认按 `camelCase` 解析顶层命令参数，因此各命令直接以顶层形参承接规格书定义的字段，
//! 再组装为强类型请求结构转发至对应子模块，确保与 `frontend/src/tauri/bridge.ts` 精确匹配。

use crate::models::{
    BridgeError, CaptureAndSyncRequest, CaptureAndSyncResult, CaptureWebviewReason,
    OAuthAccessTokenResult, OAuthGetValidAccessTokenRequest, OAuthSignInRequest, OAuthSignInResult,
    OAuthSignOutResult, OpenCaptureWebviewRequest, OpenCaptureWebviewResult, PendingSharePayload,
};
use crate::{capture, oauth, share};

/// 唤起系统浏览器 Custom Tabs 完成 Google OAuth PKCE S256 登录。
#[tauri::command]
pub async fn oauth_sign_in_google(
    app: tauri::AppHandle,
    client_id: String,
    scope: String,
) -> Result<OAuthSignInResult, BridgeError> {
    oauth::sign_in_google(&app, OAuthSignInRequest { client_id, scope }).await
}

/// 获取有效访问令牌；临近过期或显式要求强制刷新时静默续期。
#[tauri::command]
pub async fn oauth_get_valid_access_token(
    app: tauri::AppHandle,
    force_refresh: bool,
) -> Result<OAuthAccessTokenResult, BridgeError> {
    oauth::get_valid_access_token(&app, OAuthGetValidAccessTokenRequest { force_refresh }).await
}

/// 清除本地 Android Keystore 与内存中的 Google OAuth 凭据。
#[tauri::command]
pub async fn oauth_sign_out_google(app: tauri::AppHandle) -> Result<OAuthSignOutResult, BridgeError> {
    oauth::sign_out_google(&app).await
}

/// 原子读取并清空原生侧暂存的分享意图载荷。
#[tauri::command]
pub async fn consume_pending_share(
    app: tauri::AppHandle,
) -> Result<Option<PendingSharePayload>, BridgeError> {
    share::consume_pending_share(&app).await
}

/// 拉起原生受控网页视图完成安全验证、登录或正文渲染，并返回抽取结果。
#[tauri::command]
pub async fn open_capture_webview(
    app: tauri::AppHandle,
    url: String,
    reason: CaptureWebviewReason,
) -> Result<OpenCaptureWebviewResult, BridgeError> {
    share::open_capture_webview(&app, OpenCaptureWebviewRequest { url, reason }).await
}

/// 执行双源统一端侧采集与图片转存，输出可直接提交后端的打包入库请求体。
#[tauri::command]
pub async fn capture_and_sync_shared_content(
    url: Option<String>,
    text: Option<String>,
    title: Option<String>,
    access_token: String,
    folder_id: String,
    webview_html_override: Option<String>,
) -> Result<CaptureAndSyncResult, BridgeError> {
    capture::capture_and_sync_shared_content(CaptureAndSyncRequest {
        url,
        text,
        title,
        access_token,
        folder_id,
        webview_html_override,
    })
    .await
}
