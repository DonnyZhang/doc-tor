//! Google OAuth 2.0（Custom Tabs + PKCE S256）与 Android Keystore 凭据管理模块占位。
//!
//! 具体原生实现由后续 Kotlin / Rust 桥接助手填入，当前骨架阶段统一返回未实现结构化错误。

use crate::models::{
    BridgeError, OAuthAccessTokenResult, OAuthGetValidAccessTokenRequest, OAuthSignInRequest,
    OAuthSignInResult, OAuthSignOutResult,
};

/// 发起 Google OAuth PKCE S256 登录流程（占位）。
pub async fn sign_in_google(_request: OAuthSignInRequest) -> Result<OAuthSignInResult, BridgeError> {
    Err(BridgeError::not_implemented(
        "oauth_sign_in_google",
        "待阶段 2 原生 OAuth 与 Keystore 桥接助手实现 Custom Tabs PKCE S256 登录流程。",
    ))
}

/// 读取或静默刷新有效的 Google Drive 访问令牌（占位）。
pub async fn get_valid_access_token(
    _request: OAuthGetValidAccessTokenRequest,
) -> Result<OAuthAccessTokenResult, BridgeError> {
    Err(BridgeError::not_implemented(
        "oauth_get_valid_access_token",
        "待阶段 2 原生 OAuth 与 Keystore 桥接助手实现令牌过期校验与静默续期。",
    ))
}

/// 清除本地 Keystore 与内存缓存中的 Google OAuth 授权凭据（占位）。
pub async fn sign_out_google() -> Result<OAuthSignOutResult, BridgeError> {
    Err(BridgeError::not_implemented(
        "oauth_sign_out_google",
        "待阶段 2 原生 OAuth 与 Keystore 桥接助手实现凭据清理。",
    ))
}
