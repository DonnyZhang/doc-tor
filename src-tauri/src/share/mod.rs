//! Android 分享意图（`ACTION_VIEW` / `ACTION_SEND`）原子消费与受控网页视图采集桥接模块。

use tauri::AppHandle;
#[cfg(target_os = "android")]
use tauri::Manager as _;
use url::Url;

use crate::models::{
    BridgeError, OpenCaptureWebviewRequest, OpenCaptureWebviewResult, PendingSharePayload,
};

/// 校验受控网页视图目标地址是否仅使用安全的 `http` 或 `https` 协议。
pub fn validate_webview_target_url(raw_url: &str) -> Result<String, BridgeError> {
    let trimmed = raw_url.trim();
    if trimmed.is_empty() {
        return Err(BridgeError::InvalidArgument {
            message: "受控网页视图目标地址不能为空。".to_string(),
        });
    }
    let parsed = Url::parse(trimmed).map_err(|_| BridgeError::InvalidArgument {
        message: "受控网页视图目标地址不是合法链接。".to_string(),
    })?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return Err(BridgeError::InvalidArgument {
            message: "受控网页视图仅支持 http 或 https 协议链接。".to_string(),
        });
    }
    Ok(parsed.to_string())
}

/// 原子读取并清空原生侧暂存的完整分享意图载荷（无长度截断）。
pub async fn consume_pending_share(app: &AppHandle) -> Result<Option<PendingSharePayload>, BridgeError> {
    #[cfg(target_os = "android")]
    {
        let bridge = app
            .try_state::<crate::oauth::android::AndroidBridgeHandle>()
            .ok_or_else(|| BridgeError::NativeBridgeUnavailable {
                message: "Android 原生分享意图插件尚未初始化。".to_string(),
            })?;
        bridge.consume_pending_share().await
    }

    #[cfg(not(target_os = "android"))]
    {
        let _ = app;
        Err(BridgeError::unsupported_platform(
            "系统分享意图读取仅支持 Android 移动端。",
        ))
    }
}

/// 拉起原生受控网页视图完成安全验证、登录或正文渲染，并抽取完整页面 DOM。
pub async fn open_capture_webview(
    app: &AppHandle,
    request: OpenCaptureWebviewRequest,
) -> Result<OpenCaptureWebviewResult, BridgeError> {
    #[cfg(target_os = "android")]
    {
        let safe_url = validate_webview_target_url(&request.url)?;
        let bridge = app
            .try_state::<crate::oauth::android::AndroidBridgeHandle>()
            .ok_or_else(|| BridgeError::NativeBridgeUnavailable {
                message: "Android 受控网页视图插件尚未初始化。".to_string(),
            })?;
        bridge
            .open_capture_webview(&OpenCaptureWebviewRequest {
                url: safe_url,
                reason: request.reason,
            })
            .await
    }

    #[cfg(not(target_os = "android"))]
    {
        let _ = (app, request);
        Err(BridgeError::unsupported_platform(
            "原生受控网页采集视图仅支持 Android 移动端。",
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::validate_webview_target_url;

    #[test]
    fn validates_webview_target_urls_strictly() {
        assert_eq!(
            validate_webview_target_url("https://mp.weixin.qq.com/s/demo")
                .expect("微信 https 链接应通过校验"),
            "https://mp.weixin.qq.com/s/demo"
        );
        assert_eq!(
            validate_webview_target_url("https://x.com/user/article/123")
                .expect("X https 链接应通过校验"),
            "https://x.com/user/article/123"
        );
        assert!(validate_webview_target_url("http://t.co/abc").is_ok());

        for invalid in [
            "",
            "   ",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "content://com.doctor.app/secret",
            "not-a-valid-url",
        ] {
            assert!(
                validate_webview_target_url(invalid).is_err(),
                "非法目标地址应被拒绝：{invalid}"
            );
        }
    }
}
