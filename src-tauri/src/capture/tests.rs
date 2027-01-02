//! 双源采集引擎离线单元测试（基于本机 `tokio::net::TcpListener` Mock HTTP 服务，零外网依赖）。

use std::collections::HashMap;
use std::net::{IpAddr, Ipv4Addr};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};

use super::images::{
    sha256_hex_lower, validate_image_format, MAX_IMAGES_PER_ARTICLE, MAX_IMAGE_BYTES,
};
use super::ssrf::{
    build_http_client, get_with_safe_redirects, is_disallowed_ip, validate_http_url_syntax,
    validate_url_for_fetch, SsrfPolicy,
};
use super::wechat::WECHAT_REFERER;
use super::{capture_and_sync_with_config, CaptureRuntimeConfig};
use crate::models::{
    BridgeError, CaptureAndSyncRequest, CaptureSyncStatus, CaptureWebviewReason,
    CapturedImageMimeType, CapturedPayloadKind,
};

const VALID_PNG: &[u8] = &[
    0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, b'I', b'H', b'D', b'R',
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x02, 0x00, 0x00, 0x00,
];
const VALID_JPEG: &[u8] = &[0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10, b'J', b'F', b'I', b'F', 0x00];
const VALID_GIF: &[u8] = b"GIF89a\x01\x00\x01\x00\x80\x00\x00";
const VALID_WEBP: &[u8] = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00";
const VALID_AVIF: &[u8] = &[
    0x00, 0x00, 0x00, 0x1c, b'f', b't', b'y', b'p', b'm', b'i', b'f', b'1', 0x00, 0x00, 0x00,
    0x00, b'm', b'i', b'f', b'1', b'a', b'v', b'i', b'f', b'm', b'i', b'a', b'f',
];

#[derive(Debug, Clone)]
struct RecordedRequest {
    method: String,
    path: String,
    query: String,
    headers: HashMap<String, String>,
    body: Vec<u8>,
}

#[derive(Debug, Clone)]
struct MockResponse {
    status: u16,
    reason: &'static str,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

impl MockResponse {
    fn json(status: u16, value: Value) -> Self {
        let body = serde_json::to_vec(&value).expect("序列化 Mock JSON 失败");
        Self {
            status,
            reason: status_reason(status),
            headers: vec![("Content-Type".to_string(), "application/json".to_string())],
            body,
        }
    }

    fn html(status: u16, html: &str) -> Self {
        Self {
            status,
            reason: status_reason(status),
            headers: vec![(
                "Content-Type".to_string(),
                "text/html; charset=utf-8".to_string(),
            )],
            body: html.as_bytes().to_vec(),
        }
    }

    fn bytes(status: u16, content_type: &str, body: Vec<u8>) -> Self {
        Self {
            status,
            reason: status_reason(status),
            headers: vec![("Content-Type".to_string(), content_type.to_string())],
            body,
        }
    }

    fn redirect(status: u16, location: &str) -> Self {
        Self {
            status,
            reason: status_reason(status),
            headers: vec![("Location".to_string(), location.to_string())],
            body: Vec::new(),
        }
    }
}

fn status_reason(status: u16) -> &'static str {
    match status {
        200 => "OK",
        201 => "Created",
        301 => "Moved Permanently",
        302 => "Found",
        307 => "Temporary Redirect",
        401 => "Unauthorized",
        403 => "Forbidden",
        404 => "Not Found",
        500 => "Internal Server Error",
        _ => "Status",
    }
}

struct MockServer {
    port: u16,
    origin: String,
    recorded: Arc<Mutex<Vec<RecordedRequest>>>,
    handle: tokio::task::JoinHandle<()>,
}

impl MockServer {
    async fn start<F>(handler: F) -> Self
    where
        F: Fn(&RecordedRequest) -> MockResponse + Send + Sync + 'static,
    {
        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .expect("绑定本机 Mock 端口失败");
        let port = listener.local_addr().expect("读取 Mock 地址失败").port();
        let origin = format!("http://127.0.0.1:{port}");
        let recorded = Arc::new(Mutex::new(Vec::new()));
        let recorded_bg = recorded.clone();
        let handler_arc = Arc::new(handler);

        let handle = tokio::spawn(async move {
            loop {
                let Ok((stream, _)) = listener.accept().await else {
                    break;
                };
                let rec = recorded_bg.clone();
                let h = handler_arc.clone();
                tokio::spawn(async move {
                    let _ = handle_connection(stream, rec, h).await;
                });
            }
        });

        Self {
            port,
            origin,
            recorded,
            handle,
        }
    }

    fn requests(&self) -> Vec<RecordedRequest> {
        self.recorded.lock().expect("读取记录请求失败").clone()
    }
}

impl Drop for MockServer {
    fn drop(&mut self) {
        self.handle.abort();
    }
}

async fn handle_connection<F>(
    mut stream: TcpStream,
    recorded: Arc<Mutex<Vec<RecordedRequest>>>,
    handler: Arc<F>,
) -> std::io::Result<()>
where
    F: Fn(&RecordedRequest) -> MockResponse + Send + Sync + 'static,
{
    let mut buffer = Vec::with_capacity(4096);
    let mut temp = [0u8; 4096];
    let header_end = loop {
        let read = stream.read(&mut temp).await?;
        if read == 0 {
            return Ok(());
        }
        buffer.extend_from_slice(&temp[..read]);
        if let Some(pos) = buffer.windows(4).position(|w| w == b"\r\n\r\n") {
            break pos + 4;
        }
    };

    let head = String::from_utf8_lossy(&buffer[..header_end]);
    let mut lines = head.split("\r\n");
    let request_line = lines.next().unwrap_or("");
    let mut req_parts = request_line.split_whitespace();
    let method = req_parts.next().unwrap_or("GET").to_string();
    let raw_target = req_parts.next().unwrap_or("/");
    let (path, query) = match raw_target.split_once('?') {
        Some((p, q)) => (p.to_string(), q.to_string()),
        None => (raw_target.to_string(), String::new()),
    };

    let mut headers = HashMap::new();
    let mut content_length = 0usize;
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            let key = k.trim().to_ascii_lowercase();
            let val = v.trim().to_string();
            if key == "content-length" {
                content_length = val.parse::<usize>().unwrap_or(0);
            }
            headers.insert(key, val);
        }
    }

    let mut body = buffer[header_end..].to_vec();
    while body.len() < content_length {
        let read = stream.read(&mut temp).await?;
        if read == 0 {
            break;
        }
        body.extend_from_slice(&temp[..read]);
    }
    body.truncate(content_length);

    let req = RecordedRequest {
        method,
        path,
        query,
        headers,
        body,
    };
    recorded.lock().expect("记录请求失败").push(req.clone());

    let resp = handler(&req);
    let mut raw_resp = format!(
        "HTTP/1.1 {} {}\r\nConnection: close\r\nContent-Length: {}\r\n",
        resp.status,
        resp.reason,
        resp.body.len()
    );
    for (k, v) in &resp.headers {
        raw_resp.push_str(&format!("{k}: {v}\r\n"));
    }
    raw_resp.push_str("\r\n");

    stream.write_all(raw_resp.as_bytes()).await?;
    stream.write_all(&resp.body).await?;
    stream.flush().await?;
    Ok(())
}

fn percent_decode(input: &str) -> String {
    let mut out = String::new();
    let bytes = input.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'+' {
            out.push(' ');
            i += 1;
        } else if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let Ok(hex_str) = std::str::from_utf8(&bytes[i + 1..i + 3]) {
                if let Ok(val) = u8::from_str_radix(hex_str, 16) {
                    out.push(val as char);
                    i += 3;
                    continue;
                }
            }
            out.push('%');
            i += 1;
        } else {
            out.push(bytes[i] as char);
            i += 1;
        }
    }
    out
}

fn query_param(query: &str, name: &str) -> Option<String> {
    for pair in query.split('&') {
        let (k, v) = pair.split_once('=')?;
        if k == name {
            return Some(percent_decode(v));
        }
    }
    None
}

fn make_test_config(server: &MockServer) -> CaptureRuntimeConfig {
    let mut policy = SsrfPolicy::default();
    policy.allowed_test_loopback_ports.push(server.port);
    policy
        .mock_dns_overrides
        .push(("x.com".to_string(), IpAddr::V4(Ipv4Addr::new(93, 184, 216, 34))));
    policy.mock_dns_overrides.push((
        "mobile.twitter.com".to_string(),
        IpAddr::V4(Ipv4Addr::new(93, 184, 216, 34)),
    ));
    policy.mock_dns_overrides.push((
        "evil-private.example".to_string(),
        IpAddr::V4(Ipv4Addr::new(10, 0, 0, 8)),
    ));
    policy.mock_dns_overrides.push((
        "fake-ip.example".to_string(),
        IpAddr::V4(Ipv4Addr::new(198, 18, 0, 1)),
    ));

    CaptureRuntimeConfig {
        ssrf_policy: policy,
        fxtwitter_api_base: format!("{}/fx", server.origin),
        vxtwitter_api_base: format!("{}/vx", server.origin),
        drive_api_base: format!("{}/drive/v3", server.origin),
        drive_upload_base: format!("{}/upload/drive/v3", server.origin),
        tco_origin_override: Some(server.origin.clone()),
        wechat_origin_override: Some(server.origin.clone()),
    }
}

fn base_drive_handler(req: &RecordedRequest, assets_exists: bool, existing_image: Option<&str>) -> Option<MockResponse> {
    static NEXT_UPLOAD_ID: AtomicUsize = AtomicUsize::new(1);
    if req.path == "/drive/v3/files" && req.method == "GET" {
        let q = query_param(&req.query, "q").unwrap_or_default();
        if q.contains("name = 'assets'") {
            if assets_exists {
                return Some(MockResponse::json(
                    200,
                    json!({ "files": [{ "id": "assetsFolder0001", "name": "assets", "mimeType": "application/vnd.google-apps.folder" }] }),
                ));
            }
            return Some(MockResponse::json(200, json!({ "files": [] })));
        }
        if let Some(name) = existing_image {
            if q.contains(&format!("name = '{name}'")) {
                return Some(MockResponse::json(
                    200,
                    json!({ "files": [{ "id": "reusedImageFile01", "name": name, "mimeType": "image/png" }] }),
                ));
            }
        }
        return Some(MockResponse::json(200, json!({ "files": [] })));
    }
    if req.path == "/drive/v3/files" && req.method == "POST" {
        return Some(MockResponse::json(
            200,
            json!({ "id": "createdAssetsDir1", "name": "assets" }),
        ));
    }
    if req.path == "/upload/drive/v3/files" && req.method == "POST" {
        let idx = NEXT_UPLOAD_ID.fetch_add(1, Ordering::Relaxed);
        return Some(MockResponse::json(
            200,
            json!({ "id": format!("uploadedImg_{idx:05}"), "name": "uploaded", "mimeType": "image/png" }),
        ));
    }
    None
}

#[tokio::test]
async fn ssrf_blocks_disallowed_schemes_ips_and_dns_private_targets() {
    let bad_urls = [
        "file:///etc/passwd",
        "ftp://example.com/file.txt",
        "javascript:alert(1)",
        "http://127.0.0.1/secret",
        "http://127.1.2.3:8080/x",
        "http://[::1]/secret",
        "http://localhost/admin",
        "http://sub.localhost/admin",
        "http://10.0.0.1/internal",
        "http://172.16.0.1/internal",
        "http://192.168.1.1/router",
        "http://[fc00::1]/ula",
        "http://169.254.169.254/latest/meta-data/",
        "http://[fe80::1]/link-local",
        "http://224.0.0.1/multicast",
        "http://0.0.0.0/unspec",
        "http://[::]/unspec",
        "http://[::ffff:127.0.0.1]/mapped-loopback",
        "http://[::ffff:10.0.0.1]/mapped-private",
        "http://[::ffff:169.254.169.254]/mapped-meta",
    ];

    for bad in bad_urls {
        let err = validate_http_url_syntax(bad);
        assert!(err.is_err(), "应当拦截危险地址：{bad}");
    }

    assert!(is_disallowed_ip("::ffff:127.0.0.1".parse::<IpAddr>().unwrap()));
    assert!(is_disallowed_ip("198.18.0.1".parse::<IpAddr>().unwrap()));
    assert!(!is_disallowed_ip("93.184.216.34".parse::<IpAddr>().unwrap()));

    let mut policy = SsrfPolicy::default();
    policy.mock_dns_overrides.push((
        "evil-private.example".to_string(),
        IpAddr::V4(Ipv4Addr::new(10, 0, 0, 8)),
    ));
    policy.mock_dns_overrides.push((
        "fake-ip.example".to_string(),
        IpAddr::V4(Ipv4Addr::new(198, 18, 0, 1)),
    ));

    for host_url in ["https://evil-private.example/a", "https://fake-ip.example/b"] {
        let parsed = url::Url::parse(host_url).unwrap();
        assert!(
            validate_url_for_fetch(&parsed, &policy).await.is_err(),
            "应当拦截解析到非公网 IP 的域名：{host_url}"
        );
    }
}

#[tokio::test]
async fn ssrf_blocks_redirect_to_private_ip_unlisted_port_and_exceeding_five_hops() {
    let forbidden_target = MockServer::start(|_| MockResponse::html(200, "secret")).await;
    let forbidden_url = format!("{}/secret", forbidden_target.origin);
    let forbidden_url_clone = forbidden_url.clone();

    let redirect_server = MockServer::start(move |req| match req.path.as_str() {
        "/to-private" => MockResponse::redirect(302, "http://10.0.0.1/metadata"),
        "/to-unlisted-port" => MockResponse::redirect(302, &forbidden_url_clone),
        p if p.starts_with("/hop/") => {
            let n: usize = p.trim_start_matches("/hop/").parse().unwrap_or(0);
            MockResponse::redirect(302, &format!("/hop/{}", n + 1))
        }
        _ => MockResponse::html(404, "not found"),
    })
    .await;

    let mut policy = SsrfPolicy::default();
    policy.allowed_test_loopback_ports.push(redirect_server.port);
    let client = build_http_client(&policy).unwrap();
    let headers = reqwest::header::HeaderMap::new();

    let u1 = url::Url::parse(&format!("{}/to-private", redirect_server.origin)).unwrap();
    assert!(get_with_safe_redirects(&client, u1, &headers, &policy).await.is_err());

    let u2 = url::Url::parse(&format!("{}/to-unlisted-port", redirect_server.origin)).unwrap();
    assert!(get_with_safe_redirects(&client, u2, &headers, &policy).await.is_err());
    assert!(
        forbidden_target.requests().is_empty(),
        "未授权本机端口不应收到任何请求"
    );

    let u3 = url::Url::parse(&format!("{}/hop/0", redirect_server.origin)).unwrap();
    let hop_err = get_with_safe_redirects(&client, u3, &headers, &policy)
        .await
        .expect_err("超过 5 跳重定向应失败");
    assert!(matches!(hop_err, BridgeError::Network { .. }));
}

#[tokio::test]
async fn wechat_normal_html_checks_mobile_ua_referer_dedup_and_override() {
    let origin_holder = Arc::new(Mutex::new(String::new()));
    let origin_read = origin_holder.clone();

    let server = MockServer::start(move |req| {
        if let Some(resp) = base_drive_handler(req, false, None) {
            return resp;
        }
        match req.path.as_str() {
            "/s/abc123" => {
                let origin = origin_read.lock().unwrap().clone();
                let html = format!(
                    r#"<html><head><title>测试公众号</title></head><body>
                    <div id="js_content">
                        <p>正文段落</p>
                        <img data-src="{origin}/wx/img1.png" src="data:image/gif;base64,R0lGODlh" />
                        <img src="{origin}/wx/img1.png" />
                        <img src="{origin}/wx/img2.jpg" />
                    </div></body></html>"#
                );
                MockResponse::html(200, &html)
            }
            "/wx/img1.png" => MockResponse::bytes(200, "image/png", VALID_PNG.to_vec()),
            "/wx/img2.jpg" => MockResponse::bytes(200, "image/jpeg", VALID_JPEG.to_vec()),
            _ => MockResponse::html(404, "not found"),
        }
    })
    .await;
    *origin_holder.lock().unwrap() = server.origin.clone();

    let config = make_test_config(&server);
    let result = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/abc123?scene=126".to_string()),
            text: None,
            title: Some("微信".to_string()),
            access_token: "test_secret_token_do_not_leak".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("微信正常文章应采集成功");

    assert_eq!(result.status, CaptureSyncStatus::Ok);
    assert_eq!(
        result.resolved_url.as_deref(),
        Some("https://mp.weixin.qq.com/s/abc123")
    );
    let bundle = result.bundle.expect("应返回打包请求体");
    bundle.validate().expect("打包请求体应通过契约校验");
    assert_eq!(bundle.payload_kind, CapturedPayloadKind::WechatHtml);
    assert!(bundle.title.is_none(), "通用标题 '微信' 不应覆盖文章标题");
    assert_eq!(bundle.image_assets.len(), 2, "重复图片地址应去重");
    assert!(bundle.failed_image_urls.is_empty());

    let reqs = server.requests();
    let page_req = reqs.iter().find(|r| r.path == "/s/abc123").unwrap();
    assert!(
        page_req
            .headers
            .get("user-agent")
            .map(|ua| ua.contains("MicroMessenger"))
            .unwrap_or(false),
        "抓取微信 HTML 应携带移动微信 UA"
    );
    for img_path in ["/wx/img1.png", "/wx/img2.jpg"] {
        let img_req = reqs.iter().find(|r| r.path == img_path).unwrap();
        assert_eq!(
            img_req.headers.get("referer").map(String::as_str),
            Some(WECHAT_REFERER),
            "微信图片下载必须携带 Referer"
        );
    }
    assert!(
        !reqs.iter().any(|r| r.path.contains("/permissions")),
        "严禁调用 permissions 创建公开链接"
    );

    // 验证 webview_html_override 分支不再请求文章页本身。
    let override_count_before = reqs.iter().filter(|r| r.path == "/s/override9").count();
    let override_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/override9".to_string()),
            text: None,
            title: None,
            access_token: "test_secret_token_do_not_leak".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(format!(
                r#"<div id="js_content"><p>来自网页视图</p><img data-src="{}/wx/img1.png"/></div>"#,
                server.origin
            )),
        },
        &config,
    )
    .await
    .expect("override HTML 应采集成功");
    assert_eq!(override_res.status, CaptureSyncStatus::Ok);
    assert_eq!(
        server
            .requests()
            .iter()
            .filter(|r| r.path == "/s/override9")
            .count(),
        override_count_before
    );
}

#[tokio::test]
async fn wechat_detects_captcha_and_deleted_pages() {
    let server = MockServer::start(|req| match req.path.as_str() {
        "/s/captcha_url" => {
            MockResponse::redirect(302, "/mp/wappoc_appmsgcaptcha?poc_token=123")
        }
        "/mp/wappoc_appmsgcaptcha" => MockResponse::html(200, "<html><body>请完成验证</body></html>"),
        "/s/captcha_text" => {
            MockResponse::html(200, "<html><body>当前环境异常，完成验证后即可继续访问</body></html>")
        }
        "/s/captcha_secit" => {
            MockResponse::html(200, "<html><body><script>var u='/secitptpage/verify';</script></body></html>")
        }
        "/s/deleted_1" => MockResponse::html(200, "<html><body>该内容已被发布者删除</body></html>"),
        "/s/deleted_2" => MockResponse::html(200, "<html><body>此内容因违规无法查看</body></html>"),
        _ => MockResponse::html(404, "not found"),
    })
    .await;

    let config = make_test_config(&server);
    for id in ["captcha_url", "captcha_text", "captcha_secit"] {
        let res = capture_and_sync_with_config(
            CaptureAndSyncRequest {
                url: Some(format!("https://mp.weixin.qq.com/s/{id}")),
                text: None,
                title: None,
                access_token: "tok".to_string(),
                folder_id: "fld".to_string(),
                webview_html_override: None,
            },
            &config,
        )
        .await
        .expect("验证码识别应正常返回状态");
        assert_eq!(res.status, CaptureSyncStatus::WebviewRequired, "用例 {id}");
        assert_eq!(
            res.webview_reason,
            Some(CaptureWebviewReason::WechatCaptcha),
            "用例 {id}"
        );
        assert!(res.bundle.is_none());
    }

    for id in ["deleted_1", "deleted_2"] {
        let res = capture_and_sync_with_config(
            CaptureAndSyncRequest {
                url: Some(format!("https://mp.weixin.qq.com/s/{id}")),
                text: None,
                title: None,
                access_token: "tok".to_string(),
                folder_id: "fld".to_string(),
                webview_html_override: None,
            },
            &config,
        )
        .await
        .expect("已删除识别应正常返回状态");
        assert_eq!(res.status, CaptureSyncStatus::Deleted, "用例 {id}");
        assert!(res.bundle.is_none());
    }
}

#[tokio::test]
async fn drive_reuses_existing_assets_and_idempotently_reuses_file_without_upload() {
    let png_sha = sha256_hex_lower(VALID_PNG);
    let expected_name = format!("img_{}.png", &png_sha[..16]);
    let expected_name_clone = expected_name.clone();

    let server = MockServer::start(move |req| {
        if let Some(resp) = base_drive_handler(req, true, Some(&expected_name_clone)) {
            return resp;
        }
        if req.path == "/wx/reuse.png" {
            return MockResponse::bytes(200, "image/png", VALID_PNG.to_vec());
        }
        MockResponse::html(404, "not found")
    })
    .await;

    let config = make_test_config(&server);
    let res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/reuse1".to_string()),
            text: None,
            title: None,
            access_token: "tok_reuse".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(format!(
                r#"<div id="js_content"><p>幂等复用测试</p><img src="{}/wx/reuse.png"/></div>"#,
                server.origin
            )),
        },
        &config,
    )
    .await
    .expect("幂等复用应成功");

    let bundle = res.bundle.unwrap();
    assert_eq!(bundle.image_assets.len(), 1);
    assert_eq!(bundle.image_assets[0].drive_file_id, "reusedImageFile01");
    assert_eq!(
        bundle.image_assets[0].rel_path,
        format!("assets/{expected_name}")
    );
    assert_eq!(
        bundle.image_assets[0].sha256.as_deref(),
        Some(png_sha.as_str())
    );

    let reqs = server.requests();
    assert!(
        !reqs.iter().any(|r| r.method == "POST" && r.path == "/drive/v3/files"),
        "已存在 assets 子目录不应重复创建"
    );
    assert!(
        !reqs.iter().any(|r| r.path == "/upload/drive/v3/files"),
        "同名文件查重命中时不应重复上传"
    );
}

#[tokio::test]
async fn drive_creates_assets_and_uploads_private_multipart() {
    let server = MockServer::start(|req| {
        if let Some(resp) = base_drive_handler(req, false, None) {
            return resp;
        }
        if req.path == "/wx/new.webp" {
            return MockResponse::bytes(200, "image/webp", VALID_WEBP.to_vec());
        }
        MockResponse::html(404, "not found")
    })
    .await;

    let config = make_test_config(&server);
    let res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/newasset".to_string()),
            text: None,
            title: None,
            access_token: "tok_create".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(format!(
                r#"<div id="js_content"><p>新建目录上传测试</p><img src="{}/wx/new.webp"/></div>"#,
                server.origin
            )),
        },
        &config,
    )
    .await
    .expect("新建 assets 与 multipart 上传应成功");

    let bundle = res.bundle.unwrap();
    assert_eq!(bundle.image_assets.len(), 1);
    assert_eq!(bundle.image_assets[0].mime_type, CapturedImageMimeType::Webp);

    let reqs = server.requests();
    assert!(reqs
        .iter()
        .any(|r| r.method == "POST" && r.path == "/drive/v3/files"));
    let upload_req = reqs
        .iter()
        .find(|r| r.method == "POST" && r.path == "/upload/drive/v3/files")
        .expect("应发起 multipart 上传请求");
    assert_eq!(
        query_param(&upload_req.query, "uploadType").as_deref(),
        Some("multipart")
    );
    assert!(upload_req
        .headers
        .get("content-type")
        .map(|ct| ct.starts_with("multipart/related; boundary="))
        .unwrap_or(false));
    assert!(
        upload_req
            .body
            .windows(VALID_WEBP.len())
            .any(|window| window == VALID_WEBP),
        "multipart 上传体应包含原始 WebP 图片字节"
    );
    assert!(
        !String::from_utf8_lossy(&upload_req.body).contains("tok_create"),
        "multipart 上传体不得包含明文访问令牌"
    );
    assert!(!reqs.iter().any(|r| r.path.contains("/permissions")));
}

#[tokio::test]
async fn images_validate_magic_reject_svg_spoof_oversize_and_allow_partial_failure() {
    assert_eq!(
        validate_image_format(Some("image/png; charset=binary"), VALID_PNG).unwrap().0,
        CapturedImageMimeType::Png
    );
    assert_eq!(
        validate_image_format(Some("image/jpeg"), VALID_JPEG).unwrap().0,
        CapturedImageMimeType::Jpeg
    );
    assert_eq!(
        validate_image_format(Some("image/webp"), VALID_WEBP).unwrap().0,
        CapturedImageMimeType::Webp
    );
    assert_eq!(
        validate_image_format(Some("image/gif"), VALID_GIF).unwrap().0,
        CapturedImageMimeType::Gif
    );
    assert_eq!(
        validate_image_format(Some("image/avif"), VALID_AVIF).unwrap().0,
        CapturedImageMimeType::Avif
    );
    assert!(validate_image_format(Some("image/svg+xml"), b"<svg/>").is_err());
    assert!(validate_image_format(Some("image/png"), VALID_JPEG).is_err());
    assert!(validate_image_format(Some("image/jpeg"), b"<svg xmlns='http://www.w3.org/2000/svg'/>").is_err());

    let server = MockServer::start(move |req| {
        if let Some(resp) = base_drive_handler(req, true, None) {
            return resp;
        }
        match req.path.as_str() {
            "/img/good.png" => MockResponse::bytes(200, "image/png", VALID_PNG.to_vec()),
            "/img/svg.svg" => {
                MockResponse::bytes(200, "image/svg+xml", b"<svg/>".to_vec())
            }
            "/img/spoof.png" => MockResponse::bytes(200, "image/png", VALID_JPEG.to_vec()),
            "/img/huge.png" => {
                let mut oversized = VALID_PNG.to_vec();
                oversized.resize(MAX_IMAGE_BYTES + 1, 0);
                MockResponse::bytes(200, "image/png", oversized)
            }
            "/img/fail.png" => MockResponse::html(500, "error"),
            _ => MockResponse::html(404, "not found"),
        }
    })
    .await;

    let origin = &server.origin;
    let html = format!(
        r#"<div id="js_content">
            <p>部分失败不应阻断正文</p>
            <img src="{origin}/img/good.png" />
            <img src="{origin}/img/svg.svg" />
            <img src="{origin}/img/spoof.png" />
            <img src="{origin}/img/huge.png" />
            <img src="{origin}/img/fail.png" />
        </div>"#
    );
    let config = make_test_config(&server);
    let res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/partial1".to_string()),
            text: None,
            title: None,
            access_token: "tok_partial".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(html),
        },
        &config,
    )
    .await
    .expect("部分图片失败不应阻断正文打包");

    assert_eq!(res.status, CaptureSyncStatus::Ok);
    let bundle = res.bundle.unwrap();
    assert_eq!(bundle.image_assets.len(), 1);
    assert_eq!(bundle.failed_image_urls.len(), 4);
    assert!(bundle.failed_image_urls.contains(&format!("{origin}/img/svg.svg")));
    assert!(bundle.failed_image_urls.contains(&format!("{origin}/img/spoof.png")));
    assert!(bundle.failed_image_urls.contains(&format!("{origin}/img/huge.png")));
    assert!(bundle.failed_image_urls.contains(&format!("{origin}/img/fail.png")));
}

#[tokio::test]
async fn images_cap_at_fifty_and_drive_401_hides_token() {
    let server = MockServer::start(|req| {
        if let Some(resp) = base_drive_handler(req, true, None) {
            return resp;
        }
        if req.path.starts_with("/cap/img_") {
            let mut body = VALID_PNG.to_vec();
            body.extend_from_slice(req.path.as_bytes());
            return MockResponse::bytes(200, "image/png", body);
        }
        MockResponse::html(404, "not found")
    })
    .await;

    let mut imgs_html = String::new();
    for i in 0..53 {
        imgs_html.push_str(&format!(r#"<img src="{}/cap/img_{i}.png" />"#, server.origin));
    }
    let config = make_test_config(&server);
    let res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/cap50".to_string()),
            text: None,
            title: None,
            access_token: "tok_cap".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(format!(r#"<div id="js_content">{imgs_html}</div>"#)),
        },
        &config,
    )
    .await
    .expect("超 50 张图片应按上限截断并打包成功");

    let bundle = res.bundle.unwrap();
    assert_eq!(bundle.image_assets.len(), MAX_IMAGES_PER_ARTICLE);
    assert_eq!(bundle.failed_image_urls.len(), 3);

    // 验证 Drive 401 返回 Unauthorized 且绝不泄露令牌明文。
    let secret_token = "ya29.ULTRA_SECRET_TOKEN_98765";
    let server_401 = MockServer::start(|req| {
        if req.path == "/drive/v3/files" {
            return MockResponse::json(401, json!({ "error": { "code": 401 } }));
        }
        if req.path == "/img/one.png" {
            return MockResponse::bytes(200, "image/png", VALID_PNG.to_vec());
        }
        MockResponse::html(404, "not found")
    })
    .await;
    let config_401 = make_test_config(&server_401);
    let err = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/unauth1".to_string()),
            text: None,
            title: None,
            access_token: secret_token.to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(format!(
                r#"<div id="js_content"><img src="{}/img/one.png" /></div>"#,
                server_401.origin
            )),
        },
        &config_401,
    )
    .await
    .expect_err("Drive 401 必须向上抛出 Unauthorized");
    assert!(matches!(err, BridgeError::Unauthorized { .. }));
    assert!(!err.to_string().contains(secret_token));
}

#[tokio::test]
async fn x_fxtwitter_nested_media_vxtwitter_fallback_tco_expand_and_error_cases() {
    let origin_holder = Arc::new(Mutex::new(String::new()));
    let origin_read = origin_holder.clone();

    let server = MockServer::start(move |req| {
        if let Some(resp) = base_drive_handler(req, true, None) {
            return resp;
        }
        let origin = origin_read.lock().unwrap().clone();
        match req.path.as_str() {
            "/go_x" => MockResponse::redirect(302, "https://mobile.twitter.com/alice/status/1001?s=20"),
            "/go_evil" => MockResponse::redirect(302, "http://10.0.0.1/internal"),
            "/fx/2/thread/1001" => MockResponse::json(
                200,
                json!({
                    "code": 200,
                    "thread": [
                        {
                            "id": "1001",
                            "text": "主推文",
                            "article": {
                                "title": "深度长文",
                                "cover_media": { "media_info": { "original_img_url": format!("{origin}/x/cover.jpg") } },
                                "media_entities": [
                                    { "media_id": "m1", "media_info": { "original_img_url": format!("{origin}/x/ent.png") } }
                                ],
                                "content": {
                                    "blocks": [],
                                    "entityMap": [
                                        {
                                            "key": "0",
                                            "value": {
                                                "type": "MEDIA",
                                                "data": { "mediaItems": [{ "url": format!("{origin}/x/atomic.webp") }] }
                                            }
                                        }
                                    ]
                                }
                            },
                            "quote": {
                                "text": "引用推文",
                                "media": { "photos": [{ "url": format!("{origin}/x/quote.gif") }] }
                            }
                        }
                    ]
                }),
            ),
            "/fx/2/thread/2002" | "/fx/bob/status/2002" => MockResponse::json(500, json!({ "code": 500 })),
            "/vx/bob/status/2002" => MockResponse::json(
                200,
                json!({
                    "text": "vx 兜底推文",
                    "user_screen_name": "bob",
                    "media_extended": [
                        { "type": "image", "url": format!("{origin}/x/vx.png") }
                    ]
                }),
            ),
            "/fx/2/thread/3003" | "/fx/carol/status/3003" | "/vx/carol/status/3003" => {
                MockResponse::json(403, json!({ "code": 403, "message": "PRIVATE_TWEET" }))
            }
            "/fx/2/thread/4004" | "/fx/dave/status/4004" | "/vx/dave/status/4004" => {
                MockResponse::json(404, json!({ "code": 404, "message": "NOT_FOUND" }))
            }
            "/x/cover.jpg" => MockResponse::bytes(200, "image/jpeg", VALID_JPEG.to_vec()),
            "/x/ent.png" => MockResponse::bytes(200, "image/png", VALID_PNG.to_vec()),
            "/x/atomic.webp" => MockResponse::bytes(200, "image/webp", VALID_WEBP.to_vec()),
            "/x/quote.gif" => MockResponse::bytes(200, "image/gif", VALID_GIF.to_vec()),
            "/x/vx.png" => MockResponse::bytes(200, "image/png", VALID_PNG.to_vec()),
            _ => MockResponse::html(404, "not found"),
        }
    })
    .await;
    *origin_holder.lock().unwrap() = server.origin.clone();

    let config = make_test_config(&server);

    // 1. t.co 安全展开到 mobile.twitter.com -> FxTwitter JSON（递归全图片提取 + 保留原始 JSON）
    let fx_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://t.co/go_x".to_string()),
            text: None,
            title: None,
            access_token: "tok_x".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("t.co 展开及 FxTwitter 采集应成功");
    assert_eq!(fx_res.status, CaptureSyncStatus::Ok);
    assert_eq!(
        fx_res.resolved_url.as_deref(),
        Some("https://x.com/alice/status/1001")
    );
    let fx_bundle = fx_res.bundle.unwrap();
    fx_bundle.validate().unwrap();
    assert_eq!(fx_bundle.payload_kind, CapturedPayloadKind::XFxtwitterJson);
    assert_eq!(fx_bundle.image_assets.len(), 4);
    assert!(fx_bundle.x_payload.unwrap().contains_key("thread"));

    // 2. t.co 跳转到私网必须拦截
    assert!(capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://t.co/go_evil".to_string()),
            text: None,
            title: None,
            access_token: "tok_x".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .is_err());

    // 3. vxTwitter 兜底
    let vx_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://fxtwitter.com/bob/status/2002".to_string()),
            text: None,
            title: None,
            access_token: "tok_x".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("vxTwitter 兜底应成功");
    let vx_bundle = vx_res.bundle.unwrap();
    vx_bundle.validate().unwrap();
    assert_eq!(vx_bundle.payload_kind, CapturedPayloadKind::XFxtwitterJson);
    assert_eq!(vx_bundle.image_assets.len(), 1);
    assert!(vx_bundle.x_payload.unwrap().contains_key("media_extended"));

    // 4. 401/403 受保护 -> webview_required + x_login_or_article
    let prot_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://x.com/carol/status/3003".to_string()),
            text: None,
            title: None,
            access_token: "tok_x".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .unwrap();
    assert_eq!(prot_res.status, CaptureSyncStatus::WebviewRequired);
    assert_eq!(
        prot_res.webview_reason,
        Some(CaptureWebviewReason::XLoginOrArticle)
    );

    // 5. 404 已删除 -> deleted
    let del_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://vxtwitter.com/dave/status/4004".to_string()),
            text: None,
            title: None,
            access_token: "tok_x".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .unwrap();
    assert_eq!(del_res.status, CaptureSyncStatus::Deleted);

    // 6. 独立长文章 URL 无 override -> webview_required + x_login_or_article
    for art_url in [
        "https://x.com/alice/article/999001",
        "https://m.x.com/i/articles/999002",
    ] {
        let art_res = capture_and_sync_with_config(
            CaptureAndSyncRequest {
                url: Some(art_url.to_string()),
                text: None,
                title: None,
                access_token: "tok_x".to_string(),
                folder_id: "rootFolder00001".to_string(),
                webview_html_override: None,
            },
            &config,
        )
        .await
        .unwrap();
        assert_eq!(art_res.status, CaptureSyncStatus::WebviewRequired);
        assert_eq!(
            art_res.webview_reason,
            Some(CaptureWebviewReason::XLoginOrArticle)
        );
    }

    // 7. x_html 登录墙拦截
    let wall_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://x.com/alice/article/999001".to_string()),
            text: None,
            title: None,
            access_token: "tok_x".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(
                r#"<html><body><form action="/i/flow/login"><input autocomplete="username" />Log in to X</form></body></html>"#
                    .to_string(),
            ),
        },
        &config,
    )
    .await
    .unwrap();
    assert_eq!(wall_res.status, CaptureSyncStatus::WebviewRequired);
    assert_eq!(
        wall_res.webview_reason,
        Some(CaptureWebviewReason::XLoginOrArticle)
    );

    // 8. 正常 x_html 过滤头像与 emoji 噪声并打包
    let x_html = format!(
        r#"<html><body>
            <div data-testid="twitterArticleReadView">
                <div data-testid="twitterArticleCoverImage"><img src="{}/x/cover.jpg" /></div>
                <div data-testid="longformRichTextComponent">
                    <p>长文章正文内容</p>
                    <img src="https://pbs.twimg.com/profile_images/1/avatar.jpg" />
                    <img src="https://abs-0.twimg.com/emoji/v2/svg/1f600.svg" />
                    <img src="{}/x/ent.png" />
                </div>
            </div>
        </body></html>"#,
        server.origin, server.origin
    );
    let xh_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://x.com/alice/article/999001".to_string()),
            text: None,
            title: None,
            access_token: "tok_x".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(x_html),
        },
        &config,
    )
    .await
    .expect("正常 x_html 应采集成功");
    let xh_bundle = xh_res.bundle.unwrap();
    xh_bundle.validate().unwrap();
    assert_eq!(xh_bundle.payload_kind, CapturedPayloadKind::XHtml);
    assert_eq!(xh_bundle.image_assets.len(), 2);
}

#[tokio::test]
async fn long_plain_text_over_3000_chars_is_preserved_without_truncation() {
    let server = MockServer::start(|req| {
        if let Some(resp) = base_drive_handler(req, true, None) {
            return resp;
        }
        if req.path == "/note/chart.png" {
            return MockResponse::bytes(200, "image/png", VALID_PNG.to_vec());
        }
        MockResponse::html(404, "not found")
    })
    .await;

    let mut long_text = "这是一段用于校验端侧纯文本无截断打包的长文本内容。".repeat(160);
    long_text.push_str(&format!("\n\n![示意图]({}/note/chart.png)", server.origin));
    assert!(long_text.chars().count() > 3500);

    let config = make_test_config(&server);
    let res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: None,
            text: Some(long_text.clone()),
            title: Some("超长笔记标题".to_string()),
            access_token: "tok_note".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("超长纯文本应成功打包");

    assert_eq!(res.status, CaptureSyncStatus::Ok);
    let bundle = res.bundle.unwrap();
    bundle.validate().unwrap();
    assert_eq!(bundle.payload_kind, CapturedPayloadKind::Markdown);
    assert_eq!(bundle.markdown.as_deref(), Some(long_text.as_str()));
    assert_eq!(bundle.title.as_deref(), Some("超长笔记标题"));
    assert_eq!(bundle.image_assets.len(), 1);
}

#[tokio::test]
async fn generic_text_with_private_url_is_blocked_under_production_policy() {
    let err = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("http://127.0.0.1:9999/private".to_string()),
            text: Some("附带本机地址".to_string()),
            title: None,
            access_token: String::new(),
            folder_id: String::new(),
            webview_html_override: None,
        },
        &CaptureRuntimeConfig::production(),
    )
    .await
    .expect_err("生产策略必须拦截本机环回地址");
    assert!(matches!(err, BridgeError::InvalidArgument { .. }));
}

#[tokio::test]
async fn wechat_verify_urls_never_downgrade_to_generic_markdown() {
    let server = MockServer::start(|_| MockResponse::html(200, "unexpected")).await;
    let config = make_test_config(&server);

    let verify_urls = [
        "https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=abc",
        "https://mp.weixin.qq.com/mp/secitptpage?foo=1",
    ];
    let overrides: [Option<&str>; 3] = [
        None,
        Some("<html><body>当前环境异常，完成验证后即可继续访问</body></html>"),
        Some(r#"<html><body><div id="js_content">完成验证后即可继续访问</div></body></html>"#),
    ];

    for url in verify_urls {
        for override_html in overrides {
            let res = capture_and_sync_with_config(
                CaptureAndSyncRequest {
                    url: Some(url.to_string()),
                    text: None,
                    title: Some("微信".to_string()),
                    access_token: "tok".to_string(),
                    folder_id: "rootFolder00001".to_string(),
                    webview_html_override: override_html.map(str::to_string),
                },
                &config,
            )
            .await
            .expect("微信验证码地址应返回 WebviewRequired 而非报错或降级");

            assert_eq!(res.status, CaptureSyncStatus::WebviewRequired, "URL={url}");
            assert_eq!(
                res.webview_reason,
                Some(CaptureWebviewReason::WechatCaptcha),
                "URL={url}"
            );
            assert!(res.bundle.is_none(), "严禁返回可入库的 markdown 脏载荷：{url}");
        }
    }

    // 正常文章路径若 override HTML 含验证码标记或短验证提示 #js_content，同样必须拦截。
    let fake_article_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/fake-captcha".to_string()),
            text: None,
            title: None,
            access_token: "tok".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(
                r#"<html><body><div id="js_content">当前环境异常，完成验证后即可继续访问</div></body></html>"#
                    .to_string(),
            ),
        },
        &config,
    )
    .await
    .expect("带短验证提示的微信 override HTML 应识别为验证码页");
    assert_eq!(fake_article_res.status, CaptureSyncStatus::WebviewRequired);
    assert_eq!(
        fake_article_res.webview_reason,
        Some(CaptureWebviewReason::WechatCaptcha)
    );
    assert!(fake_article_res.bundle.is_none());
    assert!(server.requests().is_empty(), "验证码拦截不应触发多余抓取请求");
}

#[tokio::test]
async fn generic_or_text_priority_handles_action_send_links_override_and_long_text() {
    let origin_holder = Arc::new(Mutex::new(String::new()));
    let origin_read = origin_holder.clone();

    let server = MockServer::start(move |req| {
        if let Some(resp) = base_drive_handler(req, true, None) {
            return resp;
        }
        let origin = origin_read.lock().unwrap().clone();
        match req.path.as_str() {
            "/article" => MockResponse::html(
                200,
                &format!(
                    r#"<html><head><title>网页抓取标题</title></head><body><article><p>这是通过安全重定向抓回来的网页正文段落。</p><img src="{origin}/gen/pic.png" /></article></body></html>"#
                ),
            ),
            "/gen/pic.png" => MockResponse::bytes(200, "image/png", VALID_PNG.to_vec()),
            _ => MockResponse::html(404, "not found"),
        }
    })
    .await;
    *origin_holder.lock().unwrap() = server.origin.clone();

    let config = make_test_config(&server);
    let article_url = format!("{}/article", server.origin);

    // 1. Android ACTION_SEND 裸链接：同时填 url 与 text，必须走网页抓取。
    let bare_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some(article_url.clone()),
            text: Some(article_url.clone()),
            title: None,
            access_token: "tok_gen".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("裸链接 ACTION_SEND 应抓取网页");
    let bare_bundle = bare_res.bundle.unwrap();
    assert_eq!(bare_bundle.payload_kind, CapturedPayloadKind::Markdown);
    assert!(bare_bundle.markdown.unwrap().contains("这是通过安全重定向抓回来的网页正文段落"));
    assert_eq!(bare_bundle.title.as_deref(), Some("网页抓取标题"));
    assert_eq!(bare_bundle.image_assets.len(), 1);

    // 2. Android ACTION_SEND「标题 + 链接」（去 URL 标点后 <= 120 字符）：走网页抓取。
    let short_title_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some(article_url.clone()),
            text: Some(format!("好文推荐：{article_url}！")),
            title: None,
            access_token: "tok_gen".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("标题加链接应优先抓取网页");
    assert!(short_title_res
        .bundle
        .unwrap()
        .markdown
        .unwrap()
        .contains("这是通过安全重定向抓回来的网页正文段落"));

    // 3. 同时传 override_html 与 text + url：override_html 优先且不发起网页网络请求。
    let article_hits_before = server.requests().iter().filter(|r| r.path == "/article").count();
    let override_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some(article_url.clone()),
            text: Some(format!("附带说明 {article_url}")),
            title: None,
            access_token: "tok_gen".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(
                "<html><head><title>覆盖标题</title></head><body><article><p>覆盖 HTML 提取正文</p></article></body></html>"
                    .to_string(),
            ),
        },
        &config,
    )
    .await
    .expect("override_html 应优先解析");
    let override_bundle = override_res.bundle.unwrap();
    assert_eq!(override_bundle.title.as_deref(), Some("覆盖标题"));
    assert_eq!(override_bundle.markdown.as_deref(), Some("覆盖 HTML 提取正文"));
    assert_eq!(
        server.requests().iter().filter(|r| r.path == "/article").count(),
        article_hits_before
    );

    // 4. 附带链接但实质正文 > 120 字符：直接作为 markdown 入库，不发起网页请求。
    let long_body = format!("{} {article_url}", "实质长正文片段内容".repeat(20));
    let long_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some(article_url),
            text: Some(long_body.clone()),
            title: Some("长篇附注".to_string()),
            access_token: "tok_gen".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("超过 120 字符的长正文应直存 markdown");
    let long_bundle = long_res.bundle.unwrap();
    assert_eq!(long_bundle.markdown.as_deref(), Some(long_body.as_str()));
    assert_eq!(
        server.requests().iter().filter(|r| r.path == "/article").count(),
        article_hits_before
    );

    // 5. 无链接短文本：直存 markdown。
    let note_res = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: None,
            text: Some("纯文本备忘录".to_string()),
            title: None,
            access_token: "tok_gen".to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: None,
        },
        &config,
    )
    .await
    .expect("无链接短文本应直存 markdown");
    assert_eq!(note_res.bundle.unwrap().markdown.as_deref(), Some("纯文本备忘录"));
}

#[tokio::test]
async fn ssrf_dns_resolver_blocks_private_rebind_and_new_ipv6_reserved_ranges() {
    for reserved_v6 in [
        "64:ff9b:1::1",
        "2002:c000:201::1",
        "2001:0:4136:e378::1",
        "100::1",
        "2001:2::1",
    ] {
        let ip: IpAddr = reserved_v6.parse().unwrap();
        assert!(is_disallowed_ip(ip), "IPv6 保留段应被拦截：{reserved_v6}");
        assert!(
            validate_http_url_syntax(&format!("http://[{reserved_v6}]/")).is_err(),
            "语法校验应拦截 IPv6 保留段：{reserved_v6}"
        );
    }

    for public_v6 in ["2606:2800:220:1:248:1893:25c8:1946", "2001:4860:4860::8888"] {
        let ip: IpAddr = public_v6.parse().unwrap();
        assert!(!is_disallowed_ip(ip), "公网 IPv6 不应被误拦：{public_v6}");
    }

    let server = MockServer::start(|_| MockResponse::html(200, "should-not-reach")).await;
    let mut policy = SsrfPolicy::default();
    policy.allowed_test_loopback_ports.push(server.port);
    policy
        .mock_dns_overrides
        .push(("rebind-loopback.example".to_string(), IpAddr::V4(Ipv4Addr::LOCALHOST)));
    policy
        .mock_dns_overrides
        .push(("rebind-private.example".to_string(), IpAddr::V4(Ipv4Addr::new(10, 0, 0, 8))));
    policy
        .mock_dns_overrides
        .push(("mixed-dns.example".to_string(), IpAddr::V4(Ipv4Addr::new(93, 184, 216, 34))));
    policy
        .mock_dns_overrides
        .push(("mixed-dns.example".to_string(), IpAddr::V4(Ipv4Addr::new(192, 168, 1, 5))));

    let client = build_http_client(&policy).unwrap();
    let headers = reqwest::header::HeaderMap::new();
    for host in [
        "rebind-loopback.example",
        "rebind-private.example",
        "mixed-dns.example",
    ] {
        let target = url::Url::parse(&format!("http://{host}:{}/secret", server.port)).unwrap();
        let err = get_with_safe_redirects(&client, target, &headers, &policy)
            .await
            .expect_err("自定义 DNS 解析器应拦截非公网解析结果");
        assert!(
            matches!(err, BridgeError::InvalidArgument { .. }),
            "期望 InvalidArgument，实际为 {err:?}（主机 {host}）"
        );
    }
    assert!(
        server.requests().is_empty(),
        "DNS 校验拦截后本地 MockServer 不应收到任何请求"
    );
}

#[tokio::test]
async fn html_override_and_bundle_validate_reject_over_16_mib() {
    let oversized_html = "a".repeat(super::ssrf::MAX_HTML_BYTES + 1);
    let config = CaptureRuntimeConfig::production();

    for url in [
        "https://mp.weixin.qq.com/s/too-large",
        "https://example.com/too-large",
    ] {
        let err = capture_and_sync_with_config(
            CaptureAndSyncRequest {
                url: Some(url.to_string()),
                text: None,
                title: None,
                access_token: "tok".to_string(),
                folder_id: "rootFolder00001".to_string(),
                webview_html_override: Some(oversized_html.clone()),
            },
            &config,
        )
        .await
        .expect_err("超过 16 MiB 的 override HTML 必须在入口拒收");
        assert!(matches!(err, BridgeError::InvalidArgument { .. }));
    }

    let oversized_bundle = crate::models::CapturedIngestRequest {
        url: "https://mp.weixin.qq.com/s/too-large".to_string(),
        final_url: None,
        payload_kind: CapturedPayloadKind::WechatHtml,
        html: Some(oversized_html),
        x_payload: None,
        markdown: None,
        title: None,
        author: None,
        published_time: None,
        tags: None,
        metadata: serde_json::Map::new(),
        image_assets: Vec::new(),
        failed_image_urls: Vec::new(),
        compile_wiki: true,
        save_to_drive: None,
        drive_folder_id: None,
        drive_folder_name: None,
        defer_ontology: true,
    };
    assert!(matches!(
        oversized_bundle.validate(),
        Err(BridgeError::InvalidArgument { .. })
    ));
}

#[tokio::test]
async fn images_accept_image_jpg_alias_and_abort_remaining_tasks_on_drive_401() {
    assert_eq!(
        validate_image_format(Some("image/jpg"), VALID_JPEG)
            .expect("image/jpg 配合合法 JPEG 魔数应归一化通过")
            .0,
        CapturedImageMimeType::Jpeg
    );
    assert!(validate_image_format(Some("image/jpg"), VALID_PNG).is_err());
    assert!(validate_image_format(Some("image/jpg"), b"<svg/>").is_err());

    let secret_token = "ya29.ABORT_TEST_SECRET_TOKEN";
    let image_hits = Arc::new(AtomicUsize::new(0));
    let image_hits_bg = image_hits.clone();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let origin = format!("http://127.0.0.1:{port}");
    let handle = tokio::spawn(async move {
        loop {
            let Ok((mut stream, _)) = listener.accept().await else {
                break;
            };
            let hits = image_hits_bg.clone();
            tokio::spawn(async move {
                let mut buf = [0u8; 2048];
                let n = stream.read(&mut buf).await.unwrap_or(0);
                if n == 0 {
                    return;
                }
                let head = String::from_utf8_lossy(&buf[..n]);
                let raw_target = head.split_whitespace().nth(1).unwrap_or("/");
                let (path, query) = match raw_target.split_once('?') {
                    Some((p, q)) => (p, q),
                    None => (raw_target, ""),
                };
                let resp = if path == "/drive/v3/files"
                    && query_param(query, "q")
                        .unwrap_or_default()
                        .contains("name = 'assets'")
                {
                    MockResponse::json(
                        200,
                        json!({ "files": [{ "id": "dirFolder000001", "name": "assets", "mimeType": "application/vnd.google-apps.folder" }] }),
                    )
                } else if path == "/drive/v3/files" || path == "/upload/drive/v3/files" {
                    MockResponse::json(401, json!({ "error": { "code": 401 } }))
                } else if path.starts_with("/slow/") {
                    let count = hits.fetch_add(1, Ordering::Relaxed);
                    if count > 0 {
                        tokio::time::sleep(std::time::Duration::from_millis(250)).await;
                    }
                    let mut body = VALID_JPEG.to_vec();
                    body.extend_from_slice(path.as_bytes());
                    MockResponse::bytes(200, "image/jpg", body)
                } else {
                    MockResponse::html(404, "not found")
                };
                let raw_resp = format!(
                    "HTTP/1.1 {} {}\r\nConnection: close\r\nContent-Length: {}\r\nContent-Type: {}\r\n\r\n",
                    resp.status,
                    resp.reason,
                    resp.body.len(),
                    resp.headers[0].1
                );
                let _ = stream.write_all(raw_resp.as_bytes()).await;
                let _ = stream.write_all(&resp.body).await;
                let _ = stream.flush().await;
            });
        }
    });

    let mut policy = SsrfPolicy::default();
    policy.allowed_test_loopback_ports.push(port);
    let config = CaptureRuntimeConfig {
        ssrf_policy: policy,
        fxtwitter_api_base: format!("{origin}/fx"),
        vxtwitter_api_base: format!("{origin}/vx"),
        drive_api_base: format!("{origin}/drive/v3"),
        drive_upload_base: format!("{origin}/upload/drive/v3"),
        tco_origin_override: Some(origin.clone()),
        wechat_origin_override: Some(origin.clone()),
    };

    let mut imgs_html = String::new();
    for i in 0..12 {
        imgs_html.push_str(&format!(r#"<img src="{origin}/slow/img_{i}.jpg" />"#));
    }
    let err = capture_and_sync_with_config(
        CaptureAndSyncRequest {
            url: Some("https://mp.weixin.qq.com/s/abort-401".to_string()),
            text: None,
            title: None,
            access_token: secret_token.to_string(),
            folder_id: "rootFolder00001".to_string(),
            webview_html_override: Some(format!(r#"<div id="js_content">{imgs_html}</div>"#)),
        },
        &config,
    )
    .await
    .expect_err("Drive 401 必须立即中止其余并发下载并返回 Unauthorized");
    handle.abort();

    assert!(matches!(err, BridgeError::Unauthorized { .. }));
    assert!(!err.to_string().contains(secret_token));
    let downloaded = image_hits.load(Ordering::Relaxed);
    assert!(
        downloaded < 12,
        "遇到 Drive 401 后应中止剩余待执行图片任务（实测下载请求数 {downloaded}）"
    );
}
