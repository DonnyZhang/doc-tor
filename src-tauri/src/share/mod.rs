//! Android 分享意图（`ACTION_VIEW` / `ACTION_SEND`）原子消费与受控网页视图采集桥接模块。

use tauri::AppHandle;
#[cfg(target_os = "android")]
use tauri::Manager as _;
use url::Host;

use crate::models::{
    BridgeError, CaptureWebviewReason, OpenCaptureWebviewRequest, OpenCaptureWebviewResult,
    PendingSharePayload,
};

/// 受控网页视图入口允许的初始目标域名白名单（按唤起原因严格隔离）。
const WECHAT_INITIAL_HOSTS: &[&str] = &["mp.weixin.qq.com"];
const X_INITIAL_HOSTS: &[&str] = &[
    "x.com",
    "www.x.com",
    "m.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "m.twitter.com",
    "mobile.twitter.com",
    "t.co",
];

/// 受控网页视图允许导航的主机白名单（含必要登录/验证关联域名，与 Kotlin 侧严格一致）。
#[cfg(test)]
const WECHAT_NAV_HOSTS: &[&str] = &[
    "mp.weixin.qq.com",
    "weixin110.qq.com",
    "open.weixin.qq.com",
    "support.weixin.qq.com",
    "t.captcha.qq.com",
    "ssl.captcha.qq.com",
];
#[cfg(test)]
const X_NAV_HOSTS: &[&str] = &[
    "x.com",
    "www.x.com",
    "m.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "m.twitter.com",
    "mobile.twitter.com",
    "t.co",
    "abs.twimg.com",
    "accounts.google.com",
    "appleid.apple.com",
];

fn validate_domain_against_allowlist(
    raw_url: &str,
    allowlist: &[&str],
) -> Result<String, BridgeError> {
    let parsed = crate::capture::validate_http_url_syntax(raw_url)?;
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err(BridgeError::InvalidArgument {
            message: "受控网页视图目标地址不得包含内嵌账号凭据。".to_string(),
        });
    }
    let Some(Host::Domain(domain)) = parsed.host() else {
        return Err(BridgeError::InvalidArgument {
            message: "受控网页视图仅允许访问受信任业务域名，已拦截 IP 地址。".to_string(),
        });
    };
    let norm = domain.trim().trim_end_matches('.').to_ascii_lowercase();
    if !allowlist.contains(&norm.as_str()) {
        return Err(BridgeError::InvalidArgument {
            message: format!("受控网页视图目标域名不在允许白名单内：{norm}。"),
        });
    }
    Ok(parsed.to_string())
}

/// 校验受控网页视图入口初始目标地址（禁非 `http(s)`、私网/回环/数字 IP，并按原因收紧目标域）。
pub fn validate_webview_target_url(
    raw_url: &str,
    reason: CaptureWebviewReason,
) -> Result<String, BridgeError> {
    let allowlist = match reason {
        CaptureWebviewReason::WechatCaptcha => WECHAT_INITIAL_HOSTS,
        CaptureWebviewReason::XLoginOrArticle => X_INITIAL_HOSTS,
    };
    validate_domain_against_allowlist(raw_url, allowlist)
}

/// 判断给定链接是否位于指定原因的受控网页视图允许导航白名单内。
#[cfg(test)]
fn is_allowed_webview_navigation_url(raw_url: &str, reason: CaptureWebviewReason) -> bool {
    let allowlist = match reason {
        CaptureWebviewReason::WechatCaptcha => WECHAT_NAV_HOSTS,
        CaptureWebviewReason::XLoginOrArticle => X_NAV_HOSTS,
    };
    validate_domain_against_allowlist(raw_url, allowlist).is_ok()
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
        let safe_url = validate_webview_target_url(&request.url, request.reason)?;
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
    use super::{is_allowed_webview_navigation_url, validate_webview_target_url};
    use crate::models::CaptureWebviewReason;

    #[test]
    fn validates_webview_target_urls_by_reason_and_blocks_private_targets() {
        assert_eq!(
            validate_webview_target_url(
                "https://mp.weixin.qq.com/s/demo",
                CaptureWebviewReason::WechatCaptcha
            )
            .expect("微信 https 链接应通过校验"),
            "https://mp.weixin.qq.com/s/demo"
        );
        for x_url in [
            "https://x.com/user/article/123",
            "https://www.x.com/user/status/1",
            "https://m.x.com/user/status/1",
            "https://mobile.x.com/user/status/1",
            "https://twitter.com/user/status/1",
            "https://www.twitter.com/user/status/1",
            "https://m.twitter.com/user/status/1",
            "https://mobile.twitter.com/user/status/1",
            "http://t.co/abc",
        ] {
            assert!(
                validate_webview_target_url(x_url, CaptureWebviewReason::XLoginOrArticle).is_ok(),
                "合法 X 变体域应放行：{x_url}"
            );
        }

        // 入口校验必须拦截非法协议、私网/回环/数字私网 IP、非白名单公网域与跨 reason 域。
        for invalid in [
            "",
            "   ",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "content://com.doctor.app/secret",
            "not-a-valid-url",
            "http://127.0.0.1/",
            "http://10.0.0.1/secret",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://[::1]/",
            "http://localhost/admin",
            "https://example.com/article",
            "https://x.com/user/status/1",
            "https://t.captcha.qq.com/cap",
            "https://user:pass@mp.weixin.qq.com/s/demo",
        ] {
            assert!(
                validate_webview_target_url(invalid, CaptureWebviewReason::WechatCaptcha).is_err(),
                "微信入口校验应拒绝非法地址：{invalid}"
            );
        }

        for invalid in [
            "https://mp.weixin.qq.com/s/demo",
            "https://accounts.google.com/signin",
            "https://evil.example.com/",
            "http://192.168.1.1/",
        ] {
            assert!(
                validate_webview_target_url(invalid, CaptureWebviewReason::XLoginOrArticle).is_err(),
                "X 入口校验应拒绝非法地址：{invalid}"
            );
        }

        // 导航白名单允许验证/登录必需域名，但拒绝任意非白名单与私网域名。
        for wx_nav in [
            "https://weixin110.qq.com/cgi-bin/mmspamsupport-bin/newredirectconfirmcgi",
            "https://open.weixin.qq.com/connect/oauth2/authorize",
            "https://support.weixin.qq.com/",
            "https://t.captcha.qq.com/",
            "https://ssl.captcha.qq.com/",
        ] {
            assert!(
                is_allowed_webview_navigation_url(wx_nav, CaptureWebviewReason::WechatCaptcha),
                "微信导航应放行：{wx_nav}"
            );
            assert!(
                !is_allowed_webview_navigation_url(wx_nav, CaptureWebviewReason::XLoginOrArticle),
                "X 导航不应放行微信域名：{wx_nav}"
            );
        }
        for x_nav in [
            "https://abs.twimg.com/responsive-web/client-web/main.js",
            "https://accounts.google.com/o/oauth2/auth",
            "https://appleid.apple.com/auth/authorize",
        ] {
            assert!(
                is_allowed_webview_navigation_url(x_nav, CaptureWebviewReason::XLoginOrArticle),
                "X 导航应放行：{x_nav}"
            );
            assert!(
                !is_allowed_webview_navigation_url(x_nav, CaptureWebviewReason::WechatCaptcha),
                "微信导航不应放行 X 登录域名：{x_nav}"
            );
        }
        assert!(!is_allowed_webview_navigation_url(
            "https://phishing.example.com/login",
            CaptureWebviewReason::XLoginOrArticle
        ));
    }
}
