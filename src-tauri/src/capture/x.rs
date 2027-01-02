//! X / Twitter（推文、Thread 串推、X Articles 长文章）双模式端侧采集分支。

use dom_query::Document;
use regex::Regex;
use reqwest::header::{HeaderMap, HeaderValue, ACCEPT, USER_AGENT};
use reqwest::{Client, StatusCode};
use serde_json::{Map, Value};
use url::Url;

use crate::capture::images::{dedup_urls, sync_images_to_drive};
use crate::capture::ssrf::{
    clean_url, get_with_safe_redirects, is_http_or_https_url, read_response_bytes_limited,
    MAX_JSON_BYTES,
};
use crate::capture::CaptureRuntimeConfig;
use crate::models::{
    BridgeError, CaptureAndSyncRequest, CaptureAndSyncResult, CaptureSyncStatus,
    CaptureWebviewReason, CapturedIngestRequest, CapturedPayloadKind,
};

const X_HOSTS: &[&str] = &[
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "m.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "m.twitter.com",
    "fxtwitter.com",
    "www.fxtwitter.com",
    "fixupx.com",
    "www.fixupx.com",
    "vxtwitter.com",
    "www.vxtwitter.com",
    "twittpr.com",
];

const X_BLOCKED_URL_MARKERS: &[&str] = &["/i/flow/login", "/login", "/account/access"];
const X_BLOCKED_TEXT_MARKERS: &[&str] = &[
    "log in to x",
    "sign in to x",
    "don't miss what's happening",
    "don’t miss what’s happening",
    "people on x are the first to know",
    "javascript is not available",
    "we’ve detected that javascript is disabled",
    "we've detected that javascript is disabled",
    "something went wrong. try reloading",
    "this page doesn’t exist",
    "this page doesn't exist",
    "登录 x",
    "立即登录",
    "不要错过正在发生的事",
];
const X_GENERIC_TITLES: &[&str] = &["x", "twitter"];
const X_NOISE_IMG_MARKERS: &[&str] = &[
    "pbs.twimg.com/profile_images/",
    "pbs.twimg.com/profile_banners/",
    "abs-0.twimg.com/emoji/",
    "abs.twimg.com/emoji/",
];
const X_SUBSTANTIVE_BODY_MIN_LEN: usize = 600;
const X_API_UA: &str = "doc-tor/0.5.2 (+https://github.com/DonnyZhang/doc-tor)";

fn is_x_host(host: &str) -> bool {
    let norm = host.trim().trim_end_matches('.').to_ascii_lowercase();
    X_HOSTS.contains(&norm.as_str())
        || norm.ends_with(".x.com")
        || norm.ends_with(".twitter.com")
}

/// 判断链接是否属于 X / Twitter 及其常见镜像域名。
pub(crate) fn is_x_domain_url(raw: &str) -> bool {
    let cleaned = clean_url(raw);
    let parsed = match Url::parse(&cleaned) {
        Ok(u) => u,
        Err(_) => return false,
    };
    let scheme = parsed.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return false;
    }
    parsed.host_str().map(is_x_host).unwrap_or(false)
}

/// 解析 X 推文状态链接，返回 `(handle, status_id, canonical_url)`。
pub(crate) fn parse_x_status_url(raw: &str) -> Option<(String, String, String)> {
    let cleaned = clean_url(raw);
    let parsed = Url::parse(&cleaned).ok()?;
    if !is_x_host(parsed.host_str()?) {
        return None;
    }
    let path = parsed.path();
    let re = Regex::new(r"(?i)^/(?:i/web|[A-Za-z0-9_]{1,32})/status(?:es)?/(\d+)(?:/|$)").ok()?;
    let caps = re.captures(path)?;
    let status_id = caps[1].to_string();
    let first_seg = path
        .split('/')
        .find(|seg| !seg.is_empty())
        .unwrap_or("i");
    let handle = if first_seg.eq_ignore_ascii_case("i") {
        "i".to_string()
    } else {
        first_seg.to_string()
    };
    let canonical = if handle == "i" {
        format!("https://x.com/i/web/status/{status_id}")
    } else {
        format!("https://x.com/{handle}/status/{status_id}")
    };
    Some((handle, status_id, canonical))
}

/// 判断链接是否为独立 X Articles 长文章地址（`/<user>/article/<id>` 或 `/i/article(s)/<id>`）。
pub(crate) fn is_x_article_url(raw: &str) -> bool {
    let cleaned = clean_url(raw);
    let parsed = match Url::parse(&cleaned) {
        Ok(u) => u,
        Err(_) => return false,
    };
    if !parsed.host_str().map(is_x_host).unwrap_or(false) {
        return false;
    }
    Regex::new(r"(?i)^/(i|[A-Za-z0-9_]{1,32})/articles?/(\d+)(?:/|$)")
        .ok()
        .map(|re| re.is_match(parsed.path()))
        .unwrap_or(false)
}

/// 将 X / Twitter 状态或文章链接规范化为不含追踪参数的标准 `x.com` 地址。
pub(crate) fn canonicalize_x_url(raw: &str) -> String {
    let cleaned = clean_url(raw);
    if let Some((_, _, canonical)) = parse_x_status_url(&cleaned) {
        return canonical;
    }
    if let Ok(parsed) = Url::parse(&cleaned) {
        if parsed.host_str().map(is_x_host).unwrap_or(false) {
            if let Ok(re) = Regex::new(r"(?i)^/(i|[A-Za-z0-9_]{1,32})/articles?/(\d+)(?:/|$)") {
                if let Some(caps) = re.captures(parsed.path()) {
                    let scope = &caps[1];
                    let article_id = &caps[2];
                    return if scope.eq_ignore_ascii_case("i") {
                        format!("https://x.com/i/article/{article_id}")
                    } else {
                        format!("https://x.com/{scope}/article/{article_id}")
                    };
                }
            }
        }
    }
    cleaned
}

fn is_x_noise_img(url: &str) -> bool {
    let lowered = url.to_ascii_lowercase();
    X_NOISE_IMG_MARKERS.iter().any(|m| lowered.contains(m))
}

fn normalize_x_img_url(raw: &str) -> Option<String> {
    let cleaned = clean_url(raw);
    if cleaned.is_empty() || cleaned.to_ascii_lowercase().starts_with("data:") {
        return None;
    }
    let candidate = if cleaned.starts_with("//") {
        format!("https:{cleaned}")
    } else {
        cleaned
    };
    if is_http_or_https_url(&candidate) && !is_x_noise_img(&candidate) {
        Some(candidate)
    } else {
        None
    }
}

fn extract_media_url(obj: &Map<String, Value>) -> Option<String> {
    if let Some(media_info) = obj.get("media_info").and_then(Value::as_object) {
        for key in ["original_img_url", "url"] {
            if let Some(raw) = media_info.get(key).and_then(Value::as_str) {
                if let Some(url) = normalize_x_img_url(raw) {
                    return Some(url);
                }
            }
        }
    }
    for key in [
        "original_img_url",
        "url",
        "media_url_https",
        "media_url",
        "src",
    ] {
        if let Some(raw) = obj.get(key).and_then(Value::as_str) {
            if let Some(url) = normalize_x_img_url(raw) {
                return Some(url);
            }
        }
    }
    None
}

fn collect_entity_map_images(entity_map: &Value, out: &mut Vec<String>) {
    let visit_entity = |entity: &Value, acc: &mut Vec<String>| {
        let Some(obj) = entity.as_object() else {
            return;
        };
        let etype = obj
            .get("type")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_ascii_uppercase();
        if etype != "MEDIA" && etype != "IMAGE" {
            return;
        }
        let Some(data) = obj.get("data").and_then(Value::as_object) else {
            return;
        };
        if let Some(items) = data.get("mediaItems").and_then(Value::as_array) {
            for item in items {
                if let Some(item_obj) = item.as_object() {
                    if let Some(url) = extract_media_url(item_obj) {
                        acc.push(url);
                    }
                }
            }
        }
        if let Some(url) = extract_media_url(data) {
            acc.push(url);
        }
    };

    match entity_map {
        Value::Object(map) => {
            for val in map.values() {
                visit_entity(val, out);
            }
        }
        Value::Array(arr) => {
            for item in arr {
                if let Some(val) = item.get("value") {
                    visit_entity(val, out);
                }
            }
        }
        _ => {}
    }
}

fn collect_article_images(article: &Map<String, Value>, out: &mut Vec<String>) {
    if let Some(cover) = article.get("cover_media").and_then(Value::as_object) {
        if let Some(url) = extract_media_url(cover) {
            out.push(url);
        }
    }

    if let Some(entities) = article.get("media_entities") {
        match entities {
            Value::Array(arr) => {
                for entry in arr {
                    if let Some(obj) = entry.as_object() {
                        if let Some(url) = extract_media_url(obj) {
                            out.push(url);
                        }
                    }
                }
            }
            Value::Object(map) => {
                for entry in map.values() {
                    if let Some(obj) = entry.as_object() {
                        if let Some(url) = extract_media_url(obj) {
                            out.push(url);
                        }
                    }
                }
            }
            _ => {}
        }
    }

    for key in ["content", "content_state"] {
        if let Some(content) = article.get(key).and_then(Value::as_object) {
            if let Some(entity_map) = content.get("entityMap") {
                collect_entity_map_images(entity_map, out);
            }
        }
    }
}

fn collect_tweet_images(tweet: &Map<String, Value>, depth: usize, out: &mut Vec<String>) {
    if depth > 4 {
        return;
    }

    if let Some(article) = tweet.get("article").and_then(Value::as_object) {
        collect_article_images(article, out);
    }

    if let Some(media) = tweet.get("media").and_then(Value::as_object) {
        if let Some(photos) = media.get("photos").and_then(Value::as_array) {
            for photo in photos {
                if let Some(obj) = photo.as_object() {
                    if let Some(url) = extract_media_url(obj) {
                        out.push(url);
                    }
                }
            }
        }
        if let Some(all) = media.get("all").and_then(Value::as_array) {
            for item in all {
                if let Some(obj) = item.as_object() {
                    let kind = obj
                        .get("type")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_ascii_lowercase();
                    if kind == "photo" || kind == "image" {
                        if let Some(url) = extract_media_url(obj) {
                            out.push(url);
                        }
                    }
                }
            }
        }
    }

    if let Some(quote) = tweet.get("quote").and_then(Value::as_object) {
        collect_tweet_images(quote, depth + 1, out);
    }
}

/// 递归提取 FxTwitter / vxTwitter JSON 载荷中全部正文与引用图片地址。
pub(crate) fn extract_x_payload_image_urls(payload: &Map<String, Value>) -> Vec<String> {
    let mut urls = Vec::new();

    if let Some(thread) = payload.get("thread").and_then(Value::as_array) {
        for item in thread {
            if let Some(tweet) = item.as_object() {
                collect_tweet_images(tweet, 0, &mut urls);
            }
        }
    }

    if let Some(tweet) = payload.get("tweet").and_then(Value::as_object) {
        collect_tweet_images(tweet, 0, &mut urls);
    }

    // 兼容直接传入单推对象的载荷形态。
    if payload.contains_key("article")
        || payload.contains_key("media")
        || payload.contains_key("quote")
    {
        collect_tweet_images(payload, 0, &mut urls);
    }

    // 兼容 vxTwitter 的 media_extended 与 mediaURLs 结构。
    if let Some(media_ext) = payload.get("media_extended").and_then(Value::as_array) {
        for item in media_ext {
            if let Some(obj) = item.as_object() {
                let kind = obj
                    .get("type")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_ascii_lowercase();
                if kind == "image" || kind == "photo" {
                    if let Some(url) = extract_media_url(obj) {
                        urls.push(url);
                    }
                }
            }
        }
    } else if let Some(media_urls) = payload.get("mediaURLs").and_then(Value::as_array) {
        for item in media_urls {
            if let Some(raw) = item.as_str() {
                let lowered = raw.to_ascii_lowercase();
                if lowered.contains(".mp4") || lowered.contains("video.twimg.com") {
                    continue;
                }
                if let Some(url) = normalize_x_img_url(raw) {
                    urls.push(url);
                }
            }
        }
    }

    dedup_urls(urls)
}

fn validate_and_extract_x_html_images(html: &str, canonical_url: &str) -> Option<Vec<String>> {
    let lowered_url = canonical_url.to_ascii_lowercase();
    if X_BLOCKED_URL_MARKERS.iter().any(|m| lowered_url.contains(m)) {
        return None;
    }

    let doc = Document::from(html);
    let article_probe = doc.select(
        r#"[data-testid="twitterArticleReadView"], [data-testid="longformRichTextComponent"]"#,
    );
    let has_login_form = doc
        .select(r#"input[autocomplete="username"], form[action*="login"]"#)
        .exists();
    if has_login_form && !article_probe.exists() {
        return None;
    }

    let container = if article_probe.exists() {
        let rich = doc.select(r#"[data-testid="longformRichTextComponent"]"#);
        if rich.exists() {
            rich
        } else {
            article_probe
        }
    } else {
        let tweets = doc.select(r#"article[data-testid="tweet"]"#);
        if tweets.exists() {
            tweets
        } else {
            let main_article = doc.select("main article");
            if main_article.exists() {
                main_article
            } else {
                doc.select("article")
            }
        }
    };

    if !container.exists() {
        return None;
    }

    let body_text = container.text().to_string();
    let trimmed_body = body_text.trim();
    if trimmed_body.is_empty() {
        return None;
    }
    let lowered_body = trimmed_body.to_ascii_lowercase();
    if trimmed_body.len() < X_SUBSTANTIVE_BODY_MIN_LEN
        && (X_BLOCKED_TEXT_MARKERS
            .iter()
            .any(|marker| lowered_body.contains(marker))
            || X_BLOCKED_URL_MARKERS
                .iter()
                .any(|marker| lowered_body.contains(marker)))
    {
        return None;
    }

    let mut urls = Vec::new();
    for img in doc
        .select(r#"[data-testid="twitterArticleCoverImage"] img"#)
        .iter()
    {
        for attr in ["data-src", "src"] {
            if let Some(val) = img.attr(attr) {
                if let Some(url) = normalize_x_img_url(val.as_ref()) {
                    urls.push(url);
                    break;
                }
            }
        }
    }
    let had_cover = !urls.is_empty();

    for img in container.select("img").iter() {
        for attr in ["data-src", "src"] {
            if let Some(val) = img.attr(attr) {
                if let Some(url) = normalize_x_img_url(val.as_ref()) {
                    urls.push(url);
                    break;
                }
            }
        }
    }

    if !had_cover {
        for meta in doc.select(r#"meta[property="og:image"]"#).iter() {
            if let Some(content) = meta.attr("content") {
                if let Some(url) = normalize_x_img_url(content.as_ref()) {
                    urls.push(url);
                    break;
                }
            }
        }
    }

    Some(dedup_urls(urls))
}

fn non_generic_x_title(raw: Option<&str>) -> Option<String> {
    let trimmed = raw?.trim();
    if trimmed.is_empty() {
        return None;
    }
    let lowered = trimmed.to_ascii_lowercase();
    if X_GENERIC_TITLES.iter().any(|t| *t == lowered) {
        return None;
    }
    Some(trimmed.to_string())
}

fn has_usable_x_payload(map: &Map<String, Value>) -> bool {
    if let Some(code) = map.get("code").and_then(Value::as_i64) {
        if code >= 400 {
            return false;
        }
    }
    if map
        .get("thread")
        .and_then(Value::as_array)
        .map(|arr| !arr.is_empty())
        .unwrap_or(false)
    {
        return true;
    }
    if map.get("tweet").and_then(Value::as_object).is_some() {
        return true;
    }
    if map
        .get("text")
        .and_then(Value::as_str)
        .map(|s| !s.trim().is_empty())
        .unwrap_or(false)
    {
        return true;
    }
    map.get("article").and_then(Value::as_object).is_some()
}

fn payload_indicates_protected(map: &Map<String, Value>) -> bool {
    if matches!(map.get("code").and_then(Value::as_i64), Some(401 | 403)) {
        return true;
    }
    let msg = map
        .get("message")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_uppercase();
    msg.contains("PRIVATE") || msg.contains("PROTECTED") || msg.contains("UNAUTHORIZED")
}

fn payload_indicates_deleted(map: &Map<String, Value>) -> bool {
    if matches!(map.get("code").and_then(Value::as_i64), Some(404 | 410)) {
        return true;
    }
    let msg = map
        .get("message")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_ascii_uppercase();
    msg.contains("NOT_FOUND") || msg.contains("DELETED")
}

/// 执行 X / Twitter 内容采集（支持 `webview_html_override`、独立长文兜底及 FxTwitter/vxTwitter 双接口回退）。
pub(crate) async fn capture_x(
    client: &Client,
    request: &CaptureAndSyncRequest,
    resolved_url: &str,
    config: &CaptureRuntimeConfig,
) -> Result<CaptureAndSyncResult, BridgeError> {
    let canonical_url = canonicalize_x_url(resolved_url);
    let override_html = request
        .webview_html_override
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());

    let source_url = if is_http_or_https_url(resolved_url) {
        resolved_url.to_string()
    } else {
        canonical_url.clone()
    };
    let folder_id_trimmed = request.folder_id.trim();
    let save_to_drive = !folder_id_trimmed.is_empty();

    // 分支 A：接收内置受控网页视图回传的完整 DOM HTML。
    if let Some(html) = override_html {
        let Some(image_urls) = validate_and_extract_x_html_images(html, &canonical_url) else {
            return Ok(CaptureAndSyncResult {
                status: CaptureSyncStatus::WebviewRequired,
                webview_reason: Some(CaptureWebviewReason::XLoginOrArticle),
                resolved_url: Some(canonical_url),
                bundle: None,
            });
        };

        let (image_assets, failed_image_urls) = sync_images_to_drive(
            client,
            &config.drive_api_base,
            &config.drive_upload_base,
            &request.access_token,
            &request.folder_id,
            image_urls,
            None,
            &config.ssrf_policy,
        )
        .await?;

        let bundle = CapturedIngestRequest {
            url: source_url,
            final_url: Some(canonical_url.clone()),
            payload_kind: CapturedPayloadKind::XHtml,
            html: Some(html.to_string()),
            x_payload: None,
            markdown: None,
            title: non_generic_x_title(request.title.as_deref()),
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

        return Ok(CaptureAndSyncResult {
            status: CaptureSyncStatus::Ok,
            webview_reason: None,
            resolved_url: Some(canonical_url),
            bundle: Some(bundle),
        });
    }

    // 分支 B：独立长文章 URL 或非推文状态链接在无网页 HTML 时直接要求内置网页视图介入。
    if is_x_article_url(&canonical_url) {
        return Ok(CaptureAndSyncResult {
            status: CaptureSyncStatus::WebviewRequired,
            webview_reason: Some(CaptureWebviewReason::XLoginOrArticle),
            resolved_url: Some(canonical_url),
            bundle: None,
        });
    }

    let Some((handle, status_id, status_canonical)) = parse_x_status_url(&canonical_url) else {
        return Ok(CaptureAndSyncResult {
            status: CaptureSyncStatus::WebviewRequired,
            webview_reason: Some(CaptureWebviewReason::XLoginOrArticle),
            resolved_url: Some(canonical_url),
            bundle: None,
        });
    };

    // 分支 C：普通推文/串推优先请求 FxTwitter JSON，失败时兜底 vxTwitter JSON。
    let fx_base = config.fxtwitter_api_base.trim_end_matches('/');
    let vx_base = config.vxtwitter_api_base.trim_end_matches('/');
    let endpoints = [
        format!("{fx_base}/2/thread/{status_id}"),
        format!("{fx_base}/{handle}/status/{status_id}"),
        format!("{vx_base}/{handle}/status/{status_id}"),
    ];

    let mut headers = HeaderMap::new();
    headers.insert(USER_AGENT, HeaderValue::from_static(X_API_UA));
    headers.insert(ACCEPT, HeaderValue::from_static("application/json"));

    let mut saw_protected = false;
    let mut saw_deleted = false;
    let mut last_error: Option<BridgeError> = None;
    let mut selected_payload: Option<Map<String, Value>> = None;

    for endpoint in endpoints {
        let Ok(url) = Url::parse(&endpoint) else {
            continue;
        };
        let (_, mut resp) = match get_with_safe_redirects(client, url, &headers, &config.ssrf_policy).await {
            Ok(pair) => pair,
            Err(err) => {
                last_error = Some(err);
                continue;
            }
        };

        let status = resp.status();
        if matches!(status, StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN) {
            saw_protected = true;
            continue;
        }
        if matches!(status, StatusCode::NOT_FOUND | StatusCode::GONE) {
            saw_deleted = true;
            continue;
        }
        if !status.is_success() {
            last_error = Some(BridgeError::Network {
                message: format!("获取 X 结构化数据失败（HTTP {}）。", status.as_u16()),
            });
            continue;
        }

        let bytes = match read_response_bytes_limited(&mut resp, MAX_JSON_BYTES).await {
            Ok(b) => b,
            Err(err) => {
                last_error = Some(err);
                continue;
            }
        };
        let parsed: Value = match serde_json::from_slice(&bytes) {
            Ok(val) => val,
            Err(_) => {
                last_error = Some(BridgeError::Network {
                    message: "X 结构化接口返回的 JSON 格式无效。".to_string(),
                });
                continue;
            }
        };
        let Some(map) = parsed.as_object() else {
            continue;
        };

        if has_usable_x_payload(map) {
            selected_payload = Some(map.clone());
            break;
        }
        if payload_indicates_protected(map) {
            saw_protected = true;
        } else if payload_indicates_deleted(map) {
            saw_deleted = true;
        }
    }

    let Some(x_payload) = selected_payload else {
        if saw_protected {
            return Ok(CaptureAndSyncResult {
                status: CaptureSyncStatus::WebviewRequired,
                webview_reason: Some(CaptureWebviewReason::XLoginOrArticle),
                resolved_url: Some(status_canonical),
                bundle: None,
            });
        }
        if saw_deleted {
            return Ok(CaptureAndSyncResult {
                status: CaptureSyncStatus::Deleted,
                webview_reason: None,
                resolved_url: Some(status_canonical),
                bundle: None,
            });
        }
        return Err(last_error.unwrap_or_else(|| BridgeError::Network {
            message: "无法获取该 X 推文的结构化内容。".to_string(),
        }));
    };

    let image_urls = extract_x_payload_image_urls(&x_payload);
    let (image_assets, failed_image_urls) = sync_images_to_drive(
        client,
        &config.drive_api_base,
        &config.drive_upload_base,
        &request.access_token,
        &request.folder_id,
        image_urls,
        None,
        &config.ssrf_policy,
    )
    .await?;

    let bundle = CapturedIngestRequest {
        url: source_url,
        final_url: Some(status_canonical.clone()),
        payload_kind: CapturedPayloadKind::XFxtwitterJson,
        html: None,
        x_payload: Some(x_payload),
        markdown: None,
        title: non_generic_x_title(request.title.as_deref()),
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
        resolved_url: Some(status_canonical),
        bundle: Some(bundle),
    })
}
