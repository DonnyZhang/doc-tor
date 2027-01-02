//! 双源统一端侧采集与 Google Drive 图片幂等转存引擎。
//!
//! 对外保持与 `commands.rs`、`models.rs` 完全一致的契约函数签名：
//! `capture_and_sync_shared_content(request: CaptureAndSyncRequest) -> Result<CaptureAndSyncResult, BridgeError>`。

mod drive;
mod images;
mod ssrf;
mod wechat;
mod x;

#[cfg(test)]
mod tests;

use dom_query::Document;
use regex::Regex;
use reqwest::header::{HeaderMap, HeaderValue, ACCEPT, USER_AGENT};
use reqwest::Client;
use serde_json::Map;
use url::Url;

use crate::capture::images::{dedup_urls, sync_images_to_drive};
use crate::capture::ssrf::{
    build_http_client, clean_url, expand_tco_url, get_with_safe_redirects, is_http_or_https_url,
    is_tco_url, read_response_bytes_limited, validate_http_url_syntax, validate_url_for_fetch,
    SsrfPolicy, MAX_HTML_BYTES,
};
use crate::models::{
    BridgeError, CaptureAndSyncRequest, CaptureAndSyncResult, CaptureSyncStatus,
    CapturedIngestRequest, CapturedPayloadKind,
};

const SHARED_NOTE_FALLBACK_URL: &str = "https://shared.doc-tor.local/note";
const GENERIC_SHARE_TITLES: &[&str] = &[
    "微信",
    "wechat",
    "weixin",
    "微信公众平台",
    "weixin official accounts platform",
    "x",
    "twitter",
];
const DEFAULT_GENERIC_UA: &str = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36";

/// 采集引擎内部运行时配置。
///
/// 生产路径固定使用官方接口域名与严格 SSRF 策略，不读取任何环境变量逃生开关。
#[derive(Debug, Clone)]
pub(crate) struct CaptureRuntimeConfig {
    pub(crate) ssrf_policy: SsrfPolicy,
    pub(crate) fxtwitter_api_base: String,
    pub(crate) vxtwitter_api_base: String,
    pub(crate) drive_api_base: String,
    pub(crate) drive_upload_base: String,
    #[cfg(test)]
    pub(crate) tco_origin_override: Option<String>,
    #[cfg(test)]
    pub(crate) wechat_origin_override: Option<String>,
}

impl CaptureRuntimeConfig {
    /// 返回生产默认配置。
    pub(crate) fn production() -> Self {
        Self {
            ssrf_policy: SsrfPolicy::default(),
            fxtwitter_api_base: "https://api.fxtwitter.com".to_string(),
            vxtwitter_api_base: "https://api.vxtwitter.com".to_string(),
            drive_api_base: "https://www.googleapis.com/drive/v3".to_string(),
            drive_upload_base: "https://www.googleapis.com/upload/drive/v3".to_string(),
            #[cfg(test)]
            tco_origin_override: None,
            #[cfg(test)]
            wechat_origin_override: None,
        }
    }
}

/// 从分享纯文本中提取首选 `http/https` 链接（多链接时优先微信或 X/`t.co` 链接）。
fn extract_clean_url_from_text(text: &str) -> Option<String> {
    let re = Regex::new(r#"(?i)https?://[^\s"'<>）】》。，、！？；：”’》〉」』]+"#).ok()?;
    let candidates: Vec<String> = re
        .find_iter(text)
        .map(|m| clean_url(m.as_str()))
        .filter(|s| !s.is_empty())
        .collect();
    if candidates.is_empty() {
        return None;
    }

    if let Some(prioritized) = candidates.iter().find(|cand| {
        if wechat::parse_wechat_article_url(cand).is_some() || x::is_x_domain_url(cand) {
            return true;
        }
        Url::parse(cand).map(|u| is_tco_url(&u)).unwrap_or(false)
    }) {
        return Some(prioritized.clone());
    }

    candidates.into_iter().next()
}

/// 从非微信/X 纯文本或 Markdown 中提取可能存在的图片 URL。
fn extract_image_urls_from_text(text: &str) -> Vec<String> {
    let mut urls = Vec::new();
    if let Ok(md_img_re) = Regex::new(r#"!\[[^\]]*\]\(\s*(https?://[^)\s]+)\s*\)"#) {
        for caps in md_img_re.captures_iter(text) {
            if let Some(m) = caps.get(1) {
                let candidate = clean_url(m.as_str());
                if is_http_or_https_url(&candidate) {
                    urls.push(candidate);
                }
            }
        }
    }
    if let Ok(bare_img_re) = Regex::new(
        r#"(?i)https?://[^\s"'<>()]+?\.(?:png|jpe?g|webp|gif|avif)(?:\?[^\s"'<>()]*)?"#,
    ) {
        for m in bare_img_re.find_iter(text) {
            let candidate = clean_url(m.as_str());
            if is_http_or_https_url(&candidate) {
                urls.push(candidate);
            }
        }
    }
    dedup_urls(urls)
}

fn non_generic_share_title(raw: Option<&str>) -> Option<String> {
    let trimmed = raw?.trim();
    if trimmed.is_empty() {
        return None;
    }
    let lowered = trimmed.to_ascii_lowercase();
    if GENERIC_SHARE_TITLES.iter().any(|t| *t == lowered) {
        return None;
    }
    Some(trimmed.to_string())
}

fn derive_title_from_text(text: &str) -> Option<String> {
    let first_line = text.lines().map(str::trim).find(|line| !line.is_empty())?;
    let snippet: String = first_line.chars().take(48).collect();
    let trimmed = snippet.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
    }
}

fn extract_markdown_from_generic_html(html: &str) -> (Option<String>, String, Vec<String>) {
    let doc = Document::from(html);
    let title = {
        let og = doc
            .select(r#"meta[property="og:title"]"#)
            .attr("content")
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());
        og.or_else(|| {
            let t = doc.select("title").text().trim().to_string();
            (!t.is_empty()).then_some(t)
        })
    };

    let mut image_urls = Vec::new();
    for img in doc.select("img").iter() {
        for attr in ["data-src", "src"] {
            if let Some(val) = img.attr(attr) {
                let candidate = clean_url(val.as_ref());
                if is_http_or_https_url(&candidate) {
                    image_urls.push(candidate);
                    break;
                }
            }
        }
    }

    let body_text = if doc.select("article").exists() {
        doc.select("article").text().trim().to_string()
    } else if doc.select("main").exists() {
        doc.select("main").text().trim().to_string()
    } else if doc.select("body").exists() {
        doc.select("body").text().trim().to_string()
    } else {
        doc.select("html").text().trim().to_string()
    };

    let normalized_lines: Vec<&str> = body_text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect();
    let markdown = normalized_lines.join("\n\n");

    (title, markdown, dedup_urls(image_urls))
}

async fn capture_generic_or_text(
    client: &Client,
    request: &CaptureAndSyncRequest,
    resolved_url: Option<&str>,
    config: &CaptureRuntimeConfig,
) -> Result<CaptureAndSyncResult, BridgeError> {
    let raw_text = request
        .text
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let override_html = request
        .webview_html_override
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());

    // 若提供外部 URL，先做语法级 SSRF 校验（防止非 http/https 或私网 IP 绕过）。
    let validated_url = if let Some(u) = resolved_url {
        let parsed = Url::parse(u).map_err(|_| BridgeError::InvalidArgument {
            message: "目标链接格式无效。".to_string(),
        })?;
        // 生产路径必须拒绝非公网 IP 与非法协议；测试模式仅允许显式授权的 Mock 端口。
        #[cfg(not(test))]
        {
            validate_http_url_syntax(parsed.as_str())?;
        }
        #[cfg(test)]
        {
            if config.ssrf_policy.has_test_loopback_ports() {
                validate_url_for_fetch(&parsed, &config.ssrf_policy).await?;
            } else {
                validate_http_url_syntax(parsed.as_str())?;
            }
        }
        Some(parsed)
    } else {
        None
    };

    let (markdown, title, image_urls, final_url_str) = if let Some(text_body) = raw_text {
        // 完整无截断保留纯文本内容（含超过 3000 字符的长文本）。
        let imgs = extract_image_urls_from_text(text_body);
        let title_opt = non_generic_share_title(request.title.as_deref())
            .or_else(|| derive_title_from_text(text_body));
        let final_u = validated_url.as_ref().map(|u| u.to_string());
        (text_body.to_string(), title_opt, imgs, final_u)
    } else if let Some(html) = override_html {
        let (html_title, body_md, imgs) = extract_markdown_from_generic_html(html);
        if body_md.trim().is_empty() {
            return Err(BridgeError::InvalidArgument {
                message: "提供的网页内容为空，无法提取正文。".to_string(),
            });
        }
        let title_opt = non_generic_share_title(request.title.as_deref()).or(html_title);
        let final_u = validated_url.as_ref().map(|u| u.to_string());
        (body_md, title_opt, imgs, final_u)
    } else if let Some(target_url) = validated_url.as_ref() {
        validate_url_for_fetch(target_url, &config.ssrf_policy).await?;
        let mut headers = HeaderMap::new();
        headers.insert(USER_AGENT, HeaderValue::from_static(DEFAULT_GENERIC_UA));
        headers.insert(
            ACCEPT,
            HeaderValue::from_static("text/html,text/plain,text/markdown,*/*;q=0.8"),
        );

        let (final_url, mut resp) =
            get_with_safe_redirects(client, target_url.clone(), &headers, &config.ssrf_policy)
                .await?;
        if !resp.status().is_success() {
            return Err(BridgeError::Network {
                message: format!("抓取目标网页失败（HTTP {}）。", resp.status().as_u16()),
            });
        }
        let bytes = read_response_bytes_limited(&mut resp, MAX_HTML_BYTES).await?;
        let body = String::from_utf8_lossy(&bytes).into_owned();
        let (html_title, body_md, imgs) = extract_markdown_from_generic_html(&body);
        let final_md = if body_md.trim().is_empty() {
            body.trim().to_string()
        } else {
            body_md
        };
        if final_md.is_empty() {
            return Err(BridgeError::InvalidArgument {
                message: "目标网页返回的正文为空。".to_string(),
            });
        }
        let title_opt = non_generic_share_title(request.title.as_deref()).or(html_title);
        (final_md, title_opt, imgs, Some(final_url.to_string()))
    } else {
        return Err(BridgeError::InvalidArgument {
            message: "请至少提供分享链接或正文文本。".to_string(),
        });
    };

    let folder_id_trimmed = request.folder_id.trim();
    let can_sync_images =
        !image_urls.is_empty() && !request.access_token.trim().is_empty() && !folder_id_trimmed.is_empty();

    let (image_assets, failed_image_urls) = if can_sync_images {
        sync_images_to_drive(
            client,
            &config.drive_api_base,
            &config.drive_upload_base,
            &request.access_token,
            &request.folder_id,
            image_urls,
            None,
            &config.ssrf_policy,
        )
        .await?
    } else {
        (Vec::new(), Vec::new())
    };

    let bundle_url = validated_url
        .as_ref()
        .map(|u| u.to_string())
        .unwrap_or_else(|| SHARED_NOTE_FALLBACK_URL.to_string());
    let save_to_drive = !folder_id_trimmed.is_empty();

    let bundle = CapturedIngestRequest {
        url: bundle_url.clone(),
        final_url: final_url_str,
        payload_kind: CapturedPayloadKind::Markdown,
        html: None,
        x_payload: None,
        markdown: Some(markdown),
        title,
        author: None,
        published_time: None,
        tags: Some(vec!["shared".to_string()]),
        metadata: Map::new(),
        image_assets,
        failed_image_urls,
        compile_wiki: true,
        save_to_drive: Some(save_to_drive),
        drive_folder_id: save_to_drive.then(|| folder_id_trimmed.to_string()),
        drive_folder_name: None,
        defer_ontology: true,
    };
    bundle.validate()?;

    Ok(CaptureAndSyncResult {
        status: CaptureSyncStatus::Ok,
        webview_reason: None,
        resolved_url: Some(bundle_url),
        bundle: Some(bundle),
    })
}

/// 内部可注入配置入口，供单元测试使用本机 Mock 服务进行离线全流程核验。
pub(crate) async fn capture_and_sync_with_config(
    request: CaptureAndSyncRequest,
    config: &CaptureRuntimeConfig,
) -> Result<CaptureAndSyncResult, BridgeError> {
    let raw_url = request
        .url
        .as_deref()
        .map(clean_url)
        .filter(|s| !s.is_empty())
        .or_else(|| {
            request
                .text
                .as_deref()
                .and_then(extract_clean_url_from_text)
        });

    let has_text = request
        .text
        .as_deref()
        .map(|s| !s.trim().is_empty())
        .unwrap_or(false);
    let has_override_html = request
        .webview_html_override
        .as_deref()
        .map(|s| !s.trim().is_empty())
        .unwrap_or(false);

    if raw_url.is_none() && !has_text && !has_override_html {
        return Err(BridgeError::InvalidArgument {
            message: "未提供有效的分享链接或文本内容。".to_string(),
        });
    }

    let client = build_http_client(&config.ssrf_policy)?;

    // 若存在 URL，先展开 t.co 短链（并严格执行逐跳 SSRF 校验）。
    let resolved_url = if let Some(candidate) = raw_url {
        let parsed = Url::parse(&candidate).map_err(|_| BridgeError::InvalidArgument {
            message: "目标链接格式无效。".to_string(),
        })?;
        let scheme = parsed.scheme().to_ascii_lowercase();
        if scheme != "http" && scheme != "https" {
            return Err(BridgeError::InvalidArgument {
                message: format!("不支持的链接协议 '{scheme}'，仅允许 http 或 https。"),
            });
        }
        if is_tco_url(&parsed) {
            let expanded = expand_tco_url(
                &client,
                &parsed,
                &config.ssrf_policy,
                #[cfg(test)]
                config.tco_origin_override.as_deref(),
            )
            .await?;
            Some(expanded.to_string())
        } else {
            Some(parsed.to_string())
        }
    } else {
        None
    };

    if let Some(ref url_str) = resolved_url {
        if let Some((fetch_url, canonical_url)) = wechat::parse_wechat_article_url(url_str) {
            return wechat::capture_wechat(
                &client,
                &request,
                url_str,
                &fetch_url,
                &canonical_url,
                config,
            )
            .await;
        }
        if x::is_x_domain_url(url_str) {
            return x::capture_x(&client, &request, url_str, config).await;
        }
    }

    capture_generic_or_text(&client, &request, resolved_url.as_deref(), config).await
}

/// 执行双源内容采集、正文图片幂等直传并组装后端统一打包入库请求体。
pub async fn capture_and_sync_shared_content(
    request: CaptureAndSyncRequest,
) -> Result<CaptureAndSyncResult, BridgeError> {
    capture_and_sync_with_config(request, &CaptureRuntimeConfig::production()).await
}
