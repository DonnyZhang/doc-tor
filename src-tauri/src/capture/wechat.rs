//! 微信公众号文章端侧采集分支。

use dom_query::Document;
use regex::Regex;
use reqwest::header::{HeaderMap, HeaderValue, ACCEPT, ACCEPT_LANGUAGE, USER_AGENT};
use reqwest::{Client, StatusCode};
use serde_json::Map;
use url::{form_urlencoded, Url};

use crate::capture::images::{dedup_urls, sync_images_to_drive};
use crate::capture::ssrf::{
    clean_url, get_with_safe_redirects, is_http_or_https_url, read_response_bytes_limited,
    MAX_HTML_BYTES,
};
use crate::capture::CaptureRuntimeConfig;
use crate::models::{
    BridgeError, CaptureAndSyncRequest, CaptureAndSyncResult, CaptureSyncStatus,
    CaptureWebviewReason, CapturedIngestRequest, CapturedPayloadKind,
};

pub(crate) const WECHAT_REFERER: &str = "https://mp.weixin.qq.com/";
pub(crate) const WECHAT_MOBILE_UA: &str = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36 MicroMessenger/8.0.50.2701(0x28003253) NetType/WIFI Language/zh_CN";

const WECHAT_TRACKING_QUERY_KEYS: &[&str] = &[
    "mpshare",
    "scene",
    "srcid",
    "sharer_shareinfo",
    "sharer_shareinfo_first",
    "poc_token",
    "exportkey",
    "pass_ticket",
    "wx_header",
    "subscene",
    "clicktime",
    "enterid",
    "ascene",
    "devicetype",
    "version",
    "lang",
    "nettype",
    "fontscale",
    "abtest_cookie",
    "from",
    "isappinstalled",
];
const WECHAT_CORE_QUERY_KEYS: &[&str] = &["__biz", "mid", "idx", "sn"];
const WECHAT_VERIFY_URL_MARKERS: &[&str] =
    &["wappoc_appmsgcaptcha", "secitptpage", "appmsgcaptcha"];
const WECHAT_VERIFY_TEXT_MARKERS: &[&str] = &[
    "环境异常",
    "当前环境异常",
    "完成验证后即可继续访问",
    "去验证",
];
const WECHAT_DELETED_TEXT_MARKERS: &[&str] = &[
    "该内容已被发布者删除",
    "此内容因违规无法查看",
    "此内容已被投诉",
    "该公众号已被封禁",
    "该内容暂时无法查看",
];
const WECHAT_GENERIC_TITLES: &[&str] = &[
    "微信",
    "wechat",
    "weixin",
    "微信公众平台",
    "weixin official accounts platform",
];

const WECHAT_VERIFY_HOSTS: &[&str] = &[
    "mp.weixin.qq.com",
    "weixin110.qq.com",
    "open.weixin.qq.com",
    "support.weixin.qq.com",
    "t.captcha.qq.com",
    "ssl.captcha.qq.com",
];

/// 判断 URL 是否属于微信安全验证页面（严禁降级为通用 Markdown 正文入库）。
pub(crate) fn is_wechat_verify_url(raw: &str) -> bool {
    let cleaned = clean_url(raw);
    let Ok(parsed) = Url::parse(&cleaned) else {
        return false;
    };
    let scheme = parsed.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return false;
    }
    let Some(host) = parsed.host_str() else {
        return false;
    };
    let norm_host = host.trim().trim_end_matches('.').to_ascii_lowercase();
    if !WECHAT_VERIFY_HOSTS.contains(&norm_host.as_str()) {
        return false;
    }
    let lowered_url = cleaned.to_ascii_lowercase();
    WECHAT_VERIFY_URL_MARKERS
        .iter()
        .any(|marker| lowered_url.contains(marker))
}

/// 解析微信公众号文章地址，返回 `(fetch_url, canonical_url)`。
pub(crate) fn parse_wechat_article_url(raw: &str) -> Option<(String, String)> {
    let cleaned = clean_url(raw);
    let parsed = Url::parse(&cleaned).ok()?;
    let scheme = parsed.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return None;
    }
    let host = parsed
        .host_str()?
        .trim()
        .trim_end_matches('.')
        .to_ascii_lowercase();
    if host != "mp.weixin.qq.com" {
        return None;
    }

    let path = parsed.path();
    let short_re = Regex::new(r"^/s/([A-Za-z0-9_-]+)(?:/|$)").ok()?;
    if let Some(caps) = short_re.captures(path) {
        let short_url = format!("https://mp.weixin.qq.com/s/{}", &caps[1]);
        return Some((short_url.clone(), short_url));
    }

    if path == "/s" || path == "/s/" || path.starts_with("/mp/appmsg/show") {
        let fetch_pairs: Vec<(String, String)> = parsed
            .query_pairs()
            .filter(|(k, v)| {
                !v.is_empty()
                    && !WECHAT_TRACKING_QUERY_KEYS
                        .iter()
                        .any(|drop_key| k.eq_ignore_ascii_case(drop_key))
            })
            .map(|(k, v)| (k.into_owned(), v.into_owned()))
            .collect();

        let norm_path = if path == "/s/" { "/s" } else { path };
        let mut fetch_url = format!("https://mp.weixin.qq.com{norm_path}");
        if !fetch_pairs.is_empty() {
            let mut ser = form_urlencoded::Serializer::new(String::new());
            for (k, v) in &fetch_pairs {
                ser.append_pair(k, v);
            }
            fetch_url.push('?');
            fetch_url.push_str(&ser.finish());
        }

        let has_biz = fetch_pairs.iter().any(|(k, _)| k == "__biz");
        let has_mid = fetch_pairs.iter().any(|(k, _)| k == "mid");
        let canonical_url = if has_biz && has_mid {
            let mut ser = form_urlencoded::Serializer::new(String::new());
            for core_key in WECHAT_CORE_QUERY_KEYS {
                if let Some((_, v)) = fetch_pairs.iter().find(|(k, _)| k == core_key) {
                    ser.append_pair(core_key, v);
                }
            }
            format!("https://mp.weixin.qq.com/s?{}", ser.finish())
        } else {
            fetch_url.clone()
        };

        return Some((fetch_url, canonical_url));
    }

    None
}

fn normalize_wechat_img_url(raw: &str) -> Option<String> {
    let cleaned = clean_url(raw);
    if cleaned.is_empty() {
        return None;
    }
    let lowered = cleaned.to_ascii_lowercase();
    if lowered.starts_with("data:") {
        return None;
    }
    let candidate = if cleaned.starts_with("//") {
        format!("https:{cleaned}")
    } else {
        cleaned
    };
    if is_http_or_https_url(&candidate) {
        Some(candidate)
    } else {
        None
    }
}

/// 从微信 HTML 文档中提取去重保序的正文图片地址（优先 `#js_content`）。
pub(crate) fn extract_wechat_image_urls(doc: &Document) -> Vec<String> {
    let mut urls = Vec::new();
    let attrs = ["data-src", "data-original", "data-actualsrc", "src"];

    for img in doc.select("#js_content img").iter() {
        for attr in attrs {
            if let Some(val) = img.attr(attr) {
                if let Some(normalized) = normalize_wechat_img_url(val.as_ref()) {
                    urls.push(normalized);
                    break;
                }
            }
        }
    }

    if urls.is_empty() {
        for img in doc.select("#js_image_desc img").iter() {
            for attr in attrs {
                if let Some(val) = img.attr(attr) {
                    if let Some(normalized) = normalize_wechat_img_url(val.as_ref()) {
                        urls.push(normalized);
                        break;
                    }
                }
            }
        }
    }

    if urls.is_empty() {
        for meta in doc.select(r#"meta[property="og:image"]"#).iter() {
            if let Some(content) = meta.attr("content") {
                if let Some(normalized) = normalize_wechat_img_url(content.as_ref()) {
                    urls.push(normalized);
                    break;
                }
            }
        }
    }

    dedup_urls(urls)
}

enum WechatPageClassification {
    Valid,
    Captcha,
    Deleted,
}

fn classify_wechat_page(
    doc: &Document,
    html: &str,
    resolved_url: &str,
    final_url: &str,
) -> WechatPageClassification {
    let lowered_resolved = resolved_url.to_ascii_lowercase();
    let lowered_final = final_url.to_ascii_lowercase();
    if WECHAT_VERIFY_URL_MARKERS
        .iter()
        .any(|marker| lowered_resolved.contains(marker) || lowered_final.contains(marker))
    {
        return WechatPageClassification::Captcha;
    }

    let lowered_html = html.to_ascii_lowercase();
    if WECHAT_VERIFY_URL_MARKERS
        .iter()
        .any(|marker| lowered_html.contains(marker))
    {
        return WechatPageClassification::Captcha;
    }

    let content_sel = doc.select("#js_content");
    let has_content_img = doc.select("#js_content img").exists();
    let content_text = if content_sel.exists() {
        content_sel.text().trim().to_string()
    } else {
        String::new()
    };
    if !content_text.is_empty() && !has_content_img && content_text.chars().count() < 200 {
        if WECHAT_VERIFY_TEXT_MARKERS
            .iter()
            .any(|marker| content_text.contains(marker))
        {
            return WechatPageClassification::Captcha;
        }
        if WECHAT_DELETED_TEXT_MARKERS
            .iter()
            .any(|marker| content_text.contains(marker))
        {
            return WechatPageClassification::Deleted;
        }
    }

    let has_js_content = content_sel.exists() && (!content_text.is_empty() || has_content_img);
    let desc_sel = doc.select("#js_image_desc");
    let has_image_desc = desc_sel.exists() && !desc_sel.text().trim().is_empty();

    if has_js_content || has_image_desc {
        return WechatPageClassification::Valid;
    }

    let body_text = if doc.select("body").exists() {
        doc.select("body").text().to_string()
    } else {
        doc.select("html").text().to_string()
    };
    if WECHAT_DELETED_TEXT_MARKERS
        .iter()
        .any(|marker| body_text.contains(marker))
    {
        return WechatPageClassification::Deleted;
    }

    if WECHAT_VERIFY_TEXT_MARKERS
        .iter()
        .any(|marker| body_text.contains(marker))
    {
        return WechatPageClassification::Captcha;
    }

    // 未命中已删除文案但缺乏正文容器时，交由内置网页视图加载，避免向后端投递空壳页触发 422。
    WechatPageClassification::Captcha
}

fn non_generic_title(raw: Option<&str>) -> Option<String> {
    let trimmed = raw?.trim();
    if trimmed.is_empty() {
        return None;
    }
    let lowered = trimmed.to_ascii_lowercase();
    if WECHAT_GENERIC_TITLES.iter().any(|t| *t == lowered) {
        return None;
    }
    Some(trimmed.to_string())
}

/// 执行微信公众号文章抓取、异常页识别、图片转存与打包。
pub(crate) async fn capture_wechat(
    client: &Client,
    request: &CaptureAndSyncRequest,
    resolved_url: &str,
    fetch_url: &str,
    canonical_url: &str,
    config: &CaptureRuntimeConfig,
) -> Result<CaptureAndSyncResult, BridgeError> {
    let override_html = request
        .webview_html_override
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());

    let (html, final_url_str) = if let Some(provided) = override_html {
        (provided.to_string(), canonical_url.to_string())
    } else {
        let target = Url::parse(fetch_url).map_err(|_| BridgeError::InvalidArgument {
            message: "微信公众号文章地址格式无效。".to_string(),
        })?;
        #[cfg(test)]
        let target = if let Some(origin) = config.wechat_origin_override.as_deref() {
            crate::capture::ssrf::rewrite_origin_for_test(&target, origin)?
        } else {
            target
        };

        let mut headers = HeaderMap::new();
        headers.insert(USER_AGENT, HeaderValue::from_static(WECHAT_MOBILE_UA));
        headers.insert(
            ACCEPT,
            HeaderValue::from_static(
                "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            ),
        );
        headers.insert(
            ACCEPT_LANGUAGE,
            HeaderValue::from_static("zh-CN,zh;q=0.9,en;q=0.8"),
        );

        let (final_url, mut resp) =
            get_with_safe_redirects(client, target, &headers, &config.ssrf_policy).await?;

        if matches!(resp.status(), StatusCode::NOT_FOUND | StatusCode::GONE) {
            return Ok(CaptureAndSyncResult {
                status: CaptureSyncStatus::Deleted,
                webview_reason: None,
                resolved_url: Some(canonical_url.to_string()),
                bundle: None,
            });
        }
        if !resp.status().is_success() {
            return Err(BridgeError::Network {
                message: format!(
                    "获取微信公众号文章失败（HTTP {}）。",
                    resp.status().as_u16()
                ),
            });
        }

        let body_bytes = read_response_bytes_limited(&mut resp, MAX_HTML_BYTES).await?;
        let html_text = String::from_utf8_lossy(&body_bytes).into_owned();
        (html_text, final_url.to_string())
    };

    let (classification, image_urls) = {
        let doc = Document::from(html.as_str());
        let cls = classify_wechat_page(&doc, &html, resolved_url, &final_url_str);
        let imgs = match cls {
            WechatPageClassification::Valid => extract_wechat_image_urls(&doc),
            _ => Vec::new(),
        };
        (cls, imgs)
    };

    match classification {
        WechatPageClassification::Captcha => {
            return Ok(CaptureAndSyncResult {
                status: CaptureSyncStatus::WebviewRequired,
                webview_reason: Some(CaptureWebviewReason::WechatCaptcha),
                resolved_url: Some(canonical_url.to_string()),
                bundle: None,
            });
        }
        WechatPageClassification::Deleted => {
            return Ok(CaptureAndSyncResult {
                status: CaptureSyncStatus::Deleted,
                webview_reason: None,
                resolved_url: Some(canonical_url.to_string()),
                bundle: None,
            });
        }
        WechatPageClassification::Valid => {}
    }

    let (image_assets, failed_image_urls) = sync_images_to_drive(
        client,
        &config.drive_api_base,
        &config.drive_upload_base,
        &request.access_token,
        &request.folder_id,
        image_urls,
        Some(WECHAT_REFERER),
        &config.ssrf_policy,
    )
    .await?;

    let folder_id_trimmed = request.folder_id.trim();
    let save_to_drive = !folder_id_trimmed.is_empty();
    let source_url = if is_http_or_https_url(resolved_url) {
        resolved_url.to_string()
    } else {
        canonical_url.to_string()
    };

    let bundle = CapturedIngestRequest {
        url: source_url,
        final_url: Some(canonical_url.to_string()),
        payload_kind: CapturedPayloadKind::WechatHtml,
        html: Some(html),
        x_payload: None,
        markdown: None,
        title: non_generic_title(request.title.as_deref()),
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
        resolved_url: Some(canonical_url.to_string()),
        bundle: Some(bundle),
    })
}
