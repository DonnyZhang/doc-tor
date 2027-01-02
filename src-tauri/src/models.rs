use serde::ser::SerializeStruct;
use serde::{Deserialize, Serialize, Serializer};
use serde_json::{Map, Value};
use thiserror::Error;

/// Tauri 与前端桥接层的结构化错误类型。
///
/// 序列化结果统一为扁平对象 `{ "code": "...", "message": "...", "command"?: "..." }`，
/// 避免使用模糊字符串或伪造成功返回值。
#[derive(Debug, Clone, PartialEq, Eq, Error)]
pub enum BridgeError {
    /// 目标命令尚处于骨架占位阶段，未实现具体业务逻辑。
    #[error("命令 {command} 尚未实现：{detail}")]
    NotImplemented {
        command: &'static str,
        detail: String,
    },
    /// 入参缺失、越界或不满足互斥约束。
    #[error("参数无效：{message}")]
    InvalidArgument { message: String },
    /// 授权凭证无效或已失效。
    #[error("授权无效：{message}")]
    Unauthorized { message: String },
    /// 网络请求失败或超时。
    #[error("网络异常：{message}")]
    Network { message: String },
    /// 原生平台桥接能力在当前运行环境下不可用。
    #[error("原生桥接不可用：{message}")]
    NativeBridgeUnavailable { message: String },
    /// 未分类的内部错误。
    #[error("内部错误：{message}")]
    Internal { message: String },
    /// 当前运行平台不支持该原生能力。
    #[error("当前平台不支持该操作：{message}")]
    UnsupportedPlatform { message: String },
    /// Google OAuth 授权、回调校验或令牌交换失败。
    #[error("授权流程失败：{message}")]
    OAuthError { message: String },
    /// 读取或解析系统分享意图失败。
    #[error("分享意图读取失败：{message}")]
    ShareError { message: String },
    /// 原生受控网页视图采集失败。
    #[error("受控网页采集失败：{message}")]
    WebViewError { message: String },
}

impl BridgeError {
    /// 构造统一的未实现错误。
    pub fn not_implemented(command: &'static str, detail: impl Into<String>) -> Self {
        Self::NotImplemented {
            command,
            detail: detail.into(),
        }
    }

    /// 构造当前平台不支持操作的错误。
    pub fn unsupported_platform(message: impl Into<String>) -> Self {
        Self::UnsupportedPlatform {
            message: message.into(),
        }
    }

    /// 构造 OAuth 授权流程错误。
    pub fn oauth_error(message: impl Into<String>) -> Self {
        Self::OAuthError {
            message: message.into(),
        }
    }

    /// 构造分享意图处理错误。
    pub fn share_error(message: impl Into<String>) -> Self {
        Self::ShareError {
            message: message.into(),
        }
    }

    /// 构造受控网页视图采集错误。
    pub fn webview_error(message: impl Into<String>) -> Self {
        Self::WebViewError {
            message: message.into(),
        }
    }

    /// 返回供前端程序化分支判断的稳定错误码。
    pub fn code(&self) -> &'static str {
        match self {
            Self::NotImplemented { .. } => "not_implemented",
            Self::InvalidArgument { .. } => "invalid_argument",
            Self::Unauthorized { .. } => "unauthorized",
            Self::Network { .. } => "network",
            Self::NativeBridgeUnavailable { .. } => "native_bridge_unavailable",
            Self::Internal { .. } => "internal",
            Self::UnsupportedPlatform { .. } => "unsupported_platform",
            Self::OAuthError { .. } => "oauth_error",
            Self::ShareError { .. } => "share_error",
            Self::WebViewError { .. } => "webview_error",
        }
    }
}

impl Serialize for BridgeError {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        match self {
            Self::NotImplemented { command, .. } => {
                let mut state = serializer.serialize_struct("BridgeError", 3)?;
                state.serialize_field("code", self.code())?;
                state.serialize_field("message", &self.to_string())?;
                state.serialize_field("command", command)?;
                state.end()
            }
            _ => {
                let mut state = serializer.serialize_struct("BridgeError", 2)?;
                state.serialize_field("code", self.code())?;
                state.serialize_field("message", &self.to_string())?;
                state.end()
            }
        }
    }
}

/// Google OAuth 登录命令的强类型入参。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OAuthSignInRequest {
    /// Google OAuth Android/原生客户端标识。
    pub client_id: String,
    /// 请求的授权作用域列表（空格分隔）。
    pub scope: String,
}

/// Google OAuth 登录命令的强类型返回值。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OAuthSignInResult {
    /// 用于访问 Google Drive API 的短期访问令牌。
    pub access_token: String,
    /// 供前端 Firebase 凭证登录使用的身份令牌。
    pub id_token: String,
    /// 访问令牌过期时间戳（毫秒）。
    pub expires_at_ms: u64,
    /// 当前授权账号邮箱地址。
    pub email: String,
}

/// 刷新或读取有效访问令牌命令的强类型入参。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OAuthGetValidAccessTokenRequest {
    /// 为真时强制使用 Keystore 中的 refresh_token 重新换取访问令牌。
    pub force_refresh: bool,
}

/// 获取有效访问令牌命令的强类型返回值。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OAuthAccessTokenResult {
    /// 有效的短期访问令牌。
    pub access_token: String,
    /// 访问令牌过期时间戳（毫秒）。
    pub expires_at_ms: u64,
}

/// 退出 Google OAuth 命令的强类型返回值。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OAuthSignOutResult {
    /// 是否已清除本地 Keystore 与内存中的授权凭据。
    pub cleared: bool,
}

/// 触发分享载荷的 Android Intent 动作来源。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ShareSourceAction {
    /// 对应 `android.intent.action.VIEW`。
    #[serde(rename = "view")]
    View,
    /// 对应 `android.intent.action.SEND`。
    #[serde(rename = "send")]
    Send,
}

/// 待消费的原始分享意图载荷（无长度截断）。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct PendingSharePayload {
    /// 提取或直接传入的分享链接。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    /// 原始分享文本内容。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
    /// 原始分享标题。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    /// 来源 Intent 动作类型。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_action: Option<ShareSourceAction>,
}

/// 双源统一端侧采集与图片转存命令的强类型入参。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct CaptureAndSyncRequest {
    /// 分享链接（可选）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    /// 分享纯文本（可选）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
    /// 分享标题（可选）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    /// 用于幂等直传图片至 Google Drive 的访问令牌。
    pub access_token: String,
    /// 目标 Google Drive 同步根目录标识。
    pub folder_id: String,
    /// 内置受控网页视图回传的完整 DOM HTML（用于验证码或登录态兜底续传）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webview_html_override: Option<String>,
}

/// 双源统一端侧采集结果状态。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum CaptureSyncStatus {
    /// 已成功完成内容获取与图片转存，返回可提交后端的打包请求体。
    #[serde(rename = "ok")]
    Ok,
    /// 需唤起内置受控网页视图完成安全验证、登录或渲染。
    #[serde(rename = "webview_required")]
    WebviewRequired,
    /// 目标文章已删除或不可访问。
    #[serde(rename = "deleted")]
    Deleted,
}

/// 需要内置受控网页视图介入的具体原因。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum CaptureWebviewReason {
    /// 微信公众号命中安全验证码页面。
    #[serde(rename = "wechat_captcha")]
    WechatCaptcha,
    /// X 文章需要登录态或独立页面渲染。
    #[serde(rename = "x_login_or_article")]
    XLoginOrArticle,
}

/// 双源统一端侧采集与图片转存命令的强类型返回值。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct CaptureAndSyncResult {
    /// 当前采集流程状态。
    pub status: CaptureSyncStatus,
    /// 当 `status` 为 `webview_required` 时指示原因。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub webview_reason: Option<CaptureWebviewReason>,
    /// 展开短链及跳转后的规范链接。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolved_url: Option<String>,
    /// 可直接提交给后端 `POST /api/v1/documents/ingest-captured` 的强类型请求体。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bundle: Option<CapturedIngestRequest>,
}

/// 与后端 `CapturedIngestRequest.payload_kind` 严格对应的载荷类型。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum CapturedPayloadKind {
    /// 微信公众号原始 HTML。
    #[serde(rename = "wechat_html")]
    WechatHtml,
    /// X / Twitter 结构化 FxTwitter 或 vxTwitter JSON 对象。
    #[serde(rename = "x_fxtwitter_json")]
    XFxtwitterJson,
    /// X / X Articles 渲染后的 DOM HTML。
    #[serde(rename = "x_html")]
    XHtml,
    /// 已提取的 Markdown 正文或无截断长文本。
    #[serde(rename = "markdown")]
    Markdown,
}

/// 与后端白名单严格对齐的图片 MIME 类型。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum CapturedImageMimeType {
    /// PNG 位图。
    #[serde(rename = "image/png")]
    Png,
    /// JPEG 图片。
    #[serde(rename = "image/jpeg")]
    Jpeg,
    /// WebP 图片。
    #[serde(rename = "image/webp")]
    Webp,
    /// GIF 动图或静态图。
    #[serde(rename = "image/gif")]
    Gif,
    /// AVIF 图片。
    #[serde(rename = "image/avif")]
    Avif,
}

/// 已转存至 Google Drive 的正文图片资源描述。
///
/// 必须保持 `snake_case` 与后端 Pydantic 模型 `CapturedImageAsset` 精确一致；
/// `sha256` 与 `size_bytes` 在为空时必须省略，避免向后端发送 `null`。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapturedImageAsset {
    /// 原始远程图片地址。
    pub original_url: String,
    /// 转存后的 Google Drive 文件标识。
    pub drive_file_id: String,
    /// Google Drive 同步目录下的相对路径（例如 `assets/img_<sha256前16位>.<ext>`）。
    pub rel_path: String,
    /// 经白名单校验的图片 MIME 类型。
    pub mime_type: CapturedImageMimeType,
    /// 图片内容 SHA-256 摘要（可选，后端默认空字符串且不接受 null）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sha256: Option<String>,
    /// 图片字节大小（可选，后端默认 0 且不接受 null）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub size_bytes: Option<u64>,
}

fn default_true() -> bool {
    true
}

/// 与后端 `POST /api/v1/documents/ingest-captured` 严格对齐的统一打包入库请求体。
///
/// 保持精确 `snake_case` 字段名并禁止未知字段与别名归一。
/// 不使用 `#[serde(flatten)]`，避免与 `deny_unknown_fields` 发生序列化冲突。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapturedIngestRequest {
    /// 原始来源地址。
    pub url: String,
    /// 展开短链或重定向后的最终规范地址。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub final_url: Option<String>,
    /// 载荷类型，决定 `html` / `x_payload` / `markdown` 三者之一的互斥有效性。
    pub payload_kind: CapturedPayloadKind,
    /// 当 `payload_kind` 为 `wechat_html` 或 `x_html` 时必填。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub html: Option<String>,
    /// 当 `payload_kind` 为 `x_fxtwitter_json` 时必填。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub x_payload: Option<Map<String, Value>>,
    /// 当 `payload_kind` 为 `markdown` 时必填。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub markdown: Option<String>,
    /// 可选覆盖标题。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    /// 可选作者名称。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub author: Option<String>,
    /// 可选发布时间字符串。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub published_time: Option<String>,
    /// 可选标签集合。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tags: Option<Vec<String>>,
    /// 扩展元数据对象。
    #[serde(default)]
    pub metadata: Map<String, Value>,
    /// 已成功转存至 Google Drive 的图片资源清单。
    #[serde(default)]
    pub image_assets: Vec<CapturedImageAsset>,
    /// 转存失败的图片原始地址清单。
    #[serde(default)]
    pub failed_image_urls: Vec<String>,
    /// 是否编译知识 Wiki。
    #[serde(default = "default_true")]
    pub compile_wiki: bool,
    /// 是否同步保存至 Google Drive。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub save_to_drive: Option<bool>,
    /// 目标 Google Drive 同步目录标识。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drive_folder_id: Option<String>,
    /// 目标 Google Drive 同步目录名称。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drive_folder_name: Option<String>,
    /// 是否延迟执行本体抽取。
    #[serde(default = "default_true")]
    pub defer_ontology: bool,
}

impl CapturedIngestRequest {
    /// 校验 `payload_kind` 与互斥载荷字段的契约完整性。
    ///
    /// 该方法仅做静态契约校验，不发起任何网络请求或正文解析。
    pub fn validate(&self) -> Result<(), BridgeError> {
        if self.url.trim().is_empty() {
            return Err(BridgeError::InvalidArgument {
                message: "来源地址 url 不能为空。".to_string(),
            });
        }

        match self.payload_kind {
            CapturedPayloadKind::WechatHtml | CapturedPayloadKind::XHtml => {
                let html_str = self.html.as_deref().unwrap_or("");
                if html_str.trim().is_empty() {
                    return Err(BridgeError::InvalidArgument {
                        message: "当前载荷类型必须提供非空的 html 内容。".to_string(),
                    });
                }
                if html_str.len() > 16 * 1024 * 1024 {
                    return Err(BridgeError::InvalidArgument {
                        message: "页面 HTML 内容大小超过 16 MiB 上限，无法继续收录。".to_string(),
                    });
                }
                if self.x_payload.is_some() || self.markdown.is_some() {
                    return Err(BridgeError::InvalidArgument {
                        message: "网页载荷类型不得同时携带 x_payload 或 markdown。".to_string(),
                    });
                }
            }
            CapturedPayloadKind::XFxtwitterJson => {
                let payload_valid = self
                    .x_payload
                    .as_ref()
                    .map(|map| !map.is_empty())
                    .unwrap_or(false);
                if !payload_valid {
                    return Err(BridgeError::InvalidArgument {
                        message: "当前载荷类型必须提供非空的 x_payload 对象。".to_string(),
                    });
                }
                if self.html.is_some() || self.markdown.is_some() {
                    return Err(BridgeError::InvalidArgument {
                        message: "结构化载荷类型不得同时携带 html 或 markdown。".to_string(),
                    });
                }
            }
            CapturedPayloadKind::Markdown => {
                let markdown_valid = self
                    .markdown
                    .as_deref()
                    .map(|value| !value.trim().is_empty())
                    .unwrap_or(false);
                if !markdown_valid {
                    return Err(BridgeError::InvalidArgument {
                        message: "当前载荷类型必须提供非空的 markdown 内容。".to_string(),
                    });
                }
                if self.html.is_some() || self.x_payload.is_some() {
                    return Err(BridgeError::InvalidArgument {
                        message: "正文载荷类型不得同时携带 html 或 x_payload。".to_string(),
                    });
                }
            }
        }

        Ok(())
    }
}

/// 拉起原生受控网页视图兜底采集命令的强类型入参。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OpenCaptureWebviewRequest {
    /// 需要在受控网页视图中打开的目标文章地址。
    pub url: String,
    /// 唤起受控网页视图的业务原因。
    pub reason: CaptureWebviewReason,
}

/// 原生受控网页视图兜底采集的结果状态。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum OpenCaptureWebviewStatus {
    /// 已成功抽取渲染后的页面 HTML 与最终地址。
    #[serde(rename = "captured")]
    Captured,
    /// 用户取消或通过返回键关闭了受控网页视图。
    #[serde(rename = "canceled")]
    Canceled,
}

/// 拉起原生受控网页视图兜底采集命令的强类型返回值。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OpenCaptureWebviewResult {
    /// 采集流程状态。
    pub status: OpenCaptureWebviewStatus,
    /// 抽取得到的完整页面 DOM HTML（仅 `captured` 状态携带）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub html: Option<String>,
    /// 抽取时刻页面所在的最终地址（仅 `captured` 状态携带）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub final_url: Option<String>,
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn bridge_error_serializes_not_implemented_flat() {
        let err = BridgeError::not_implemented("oauth_sign_in_google", "等待原生实现");
        let value = serde_json::to_value(&err).expect("序列化错误结构应成功");
        assert_eq!(value["code"], json!("not_implemented"));
        assert_eq!(value["command"], json!("oauth_sign_in_google"));
        assert!(value["message"]
            .as_str()
            .expect("message 应为字符串")
            .contains("oauth_sign_in_google"));
    }

    #[test]
    fn ipc_models_use_camel_case_and_reject_unknown_fields() {
        let sign_in = OAuthSignInResult {
            access_token: "ya29.token".to_string(),
            id_token: "id.token".to_string(),
            expires_at_ms: 1_800_000_000_000,
            email: "user@example.com".to_string(),
        };
        let sign_in_json = serde_json::to_value(&sign_in).expect("OAuth 返回值序列化失败");
        assert_eq!(
            sign_in_json,
            json!({
                "accessToken": "ya29.token",
                "idToken": "id.token",
                "expiresAtMs": 1_800_000_000_000u64,
                "email": "user@example.com"
            })
        );

        let token_res = OAuthAccessTokenResult {
            access_token: "ya29.refreshed".to_string(),
            expires_at_ms: 1_800_000_003_600,
        };
        assert_eq!(
            serde_json::to_value(&token_res).expect("令牌返回值序列化失败"),
            json!({
                "accessToken": "ya29.refreshed",
                "expiresAtMs": 1_800_000_003_600u64
            })
        );

        let share = PendingSharePayload {
            url: Some("https://mp.weixin.qq.com/s/abc".to_string()),
            text: None,
            title: Some("示例标题".to_string()),
            source_action: Some(ShareSourceAction::Send),
        };
        let share_json = serde_json::to_value(&share).expect("分享载荷序列化失败");
        assert_eq!(
            share_json,
            json!({
                "url": "https://mp.weixin.qq.com/s/abc",
                "title": "示例标题",
                "sourceAction": "send"
            })
        );

        let unknown_req = json!({
            "clientId": "cid",
            "scope": "openid",
            "extraUnexpected": true
        });
        assert!(serde_json::from_value::<OAuthSignInRequest>(unknown_req).is_err());

        let unknown_capture = json!({
            "accessToken": "tok",
            "folderId": "fld",
            "extraField": "forbidden"
        });
        assert!(serde_json::from_value::<CaptureAndSyncRequest>(unknown_capture).is_err());
    }

    #[test]
    fn capture_result_and_bundle_preserve_casing_and_mutually_exclusive_fields() {
        let asset = CapturedImageAsset {
            original_url: "https://mmbiz.qpic.cn/example.jpg".to_string(),
            drive_file_id: "1AbCdEfGhIjKlMnOp".to_string(),
            rel_path: "assets/img_a1b2c3d4e5f60718.jpg".to_string(),
            mime_type: CapturedImageMimeType::Jpeg,
            sha256: None,
            size_bytes: None,
        };
        let asset_json = serde_json::to_value(&asset).expect("图片资产序列化失败");
        assert_eq!(
            asset_json,
            json!({
                "original_url": "https://mmbiz.qpic.cn/example.jpg",
                "drive_file_id": "1AbCdEfGhIjKlMnOp",
                "rel_path": "assets/img_a1b2c3d4e5f60718.jpg",
                "mime_type": "image/jpeg"
            })
        );
        assert!(asset_json.get("sha256").is_none());
        assert!(asset_json.get("size_bytes").is_none());

        let bundle = CapturedIngestRequest {
            url: "https://mp.weixin.qq.com/s/demo".to_string(),
            final_url: None,
            payload_kind: CapturedPayloadKind::WechatHtml,
            html: Some("<html><body><p>正文</p></body></html>".to_string()),
            x_payload: None,
            markdown: None,
            title: Some("测试文章".to_string()),
            author: None,
            published_time: None,
            tags: Some(vec!["shared".to_string()]),
            metadata: Map::new(),
            image_assets: vec![asset],
            failed_image_urls: Vec::new(),
            compile_wiki: true,
            save_to_drive: Some(true),
            drive_folder_id: Some("folder_123456".to_string()),
            drive_folder_name: None,
            defer_ontology: true,
        };
        bundle.validate().expect("合法 wechat_html 载荷应通过校验");

        let result = CaptureAndSyncResult {
            status: CaptureSyncStatus::Ok,
            webview_reason: None,
            resolved_url: Some("https://mp.weixin.qq.com/s/demo".to_string()),
            bundle: Some(bundle),
        };
        let json_val = serde_json::to_value(&result).expect("采集结果序列化失败");
        assert_eq!(json_val["status"], json!("ok"));
        assert_eq!(json_val["resolvedUrl"], json!("https://mp.weixin.qq.com/s/demo"));
        assert!(json_val.get("webviewReason").is_none());
        assert_eq!(json_val["bundle"]["payload_kind"], json!("wechat_html"));
        assert!(json_val["bundle"].get("x_payload").is_none());
        assert!(json_val["bundle"].get("markdown").is_none());
        assert!(json_val["bundle"]["image_assets"][0].get("drive_file_id").is_some());
    }

    #[test]
    fn captured_ingest_request_validate_rejects_invalid_combinations() {
        let mut req = CapturedIngestRequest {
            url: "https://x.com/demo/status/1".to_string(),
            final_url: None,
            payload_kind: CapturedPayloadKind::XFxtwitterJson,
            html: Some("<html>conflict</html>".to_string()),
            x_payload: Some(Map::new()),
            markdown: None,
            title: None,
            author: None,
            published_time: None,
            tags: None,
            metadata: Map::new(),
            image_assets: Vec::new(),
            failed_image_urls: Vec::new(),
            compile_wiki: true,
            save_to_drive: None,
            drive_folder_id: None,
            drive_folder_name: None,
            defer_ontology: true,
        };
        assert!(req.validate().is_err(), "空的 x_payload 应校验失败");

        let mut x_map = Map::new();
        x_map.insert("tweet".to_string(), json!({"id": "1"}));
        req.x_payload = Some(x_map);
        assert!(req.validate().is_err(), "同时携带 html 与 x_payload 应校验失败");

        req.html = None;
        assert!(req.validate().is_ok(), "仅携带非空 x_payload 应校验通过");

        let unknown_bundle = json!({
            "url": "https://x.com/demo/status/1",
            "payload_kind": "markdown",
            "markdown": "hello",
            "unexpectedKey": 1
        });
        assert!(serde_json::from_value::<CapturedIngestRequest>(unknown_bundle).is_err());
    }

    #[test]
    fn open_capture_webview_models_serialize_camel_case_and_reject_unknown_fields() {
        let wechat_req = OpenCaptureWebviewRequest {
            url: "https://mp.weixin.qq.com/s/demo".to_string(),
            reason: CaptureWebviewReason::WechatCaptcha,
        };
        assert_eq!(
            serde_json::to_value(&wechat_req).expect("微信受控网页视图请求序列化失败"),
            json!({
                "url": "https://mp.weixin.qq.com/s/demo",
                "reason": "wechat_captcha"
            })
        );

        let x_req_json = json!({
            "url": "https://x.com/demo/article/123",
            "reason": "x_login_or_article"
        });
        let parsed_x: OpenCaptureWebviewRequest =
            serde_json::from_value(x_req_json).expect("X 受控网页视图请求反序列化失败");
        assert_eq!(parsed_x.reason, CaptureWebviewReason::XLoginOrArticle);

        assert!(serde_json::from_value::<OpenCaptureWebviewRequest>(json!({
            "url": "https://x.com/demo/article/123",
            "reason": "x_login_or_article",
            "extra": true
        }))
        .is_err());

        assert!(serde_json::from_value::<OpenCaptureWebviewRequest>(json!({
            "url": "https://x.com/demo/article/123",
            "reason": "unknown_reason"
        }))
        .is_err());

        let captured = OpenCaptureWebviewResult {
            status: OpenCaptureWebviewStatus::Captured,
            html: Some("<html><body><div id=\"js_content\">正文</div></body></html>".to_string()),
            final_url: Some("https://mp.weixin.qq.com/s/final".to_string()),
        };
        assert_eq!(
            serde_json::to_value(&captured).expect("captured 结果序列化失败"),
            json!({
                "status": "captured",
                "html": "<html><body><div id=\"js_content\">正文</div></body></html>",
                "finalUrl": "https://mp.weixin.qq.com/s/final"
            })
        );

        let canceled = OpenCaptureWebviewResult {
            status: OpenCaptureWebviewStatus::Canceled,
            html: None,
            final_url: None,
        };
        let canceled_json = serde_json::to_value(&canceled).expect("canceled 结果序列化失败");
        assert_eq!(canceled_json, json!({ "status": "canceled" }));
        assert!(canceled_json.get("html").is_none());
        assert!(canceled_json.get("finalUrl").is_none());

        assert!(serde_json::from_value::<OpenCaptureWebviewResult>(json!({
            "status": "canceled",
            "unknownField": "nope"
        }))
        .is_err());
    }

    #[test]
    fn bridge_error_new_variants_serialize_flat() {
        let cases = [
            (
                BridgeError::unsupported_platform("仅支持 Android"),
                "unsupported_platform",
            ),
            (BridgeError::oauth_error("授权校验失败"), "oauth_error"),
            (BridgeError::share_error("分享意图异常"), "share_error"),
            (BridgeError::webview_error("受控页面异常"), "webview_error"),
        ];
        for (err, expected_code) in cases {
            let value = serde_json::to_value(&err).expect("错误变体序列化失败");
            assert_eq!(value["code"], json!(expected_code));
            assert!(value["message"]
                .as_str()
                .map(|msg| !msg.is_empty())
                .unwrap_or(false));
            assert!(value.get("command").is_none());
        }
    }
}
