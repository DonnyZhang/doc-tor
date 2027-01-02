//! SSRF 安全校验、URL 清洗、手动安全重定向、`t.co` 短链展开与有界响应体读取。

use std::error::Error as StdError;
use std::fmt;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::sync::Arc;
use std::time::Duration;

use regex::Regex;
use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use reqwest::header::{HeaderMap, AUTHORIZATION, COOKIE, PROXY_AUTHORIZATION};
use reqwest::redirect::Policy;
use reqwest::{Client, Response, StatusCode};
use url::{Host, Url};

use crate::models::BridgeError;

/// 手动重定向最大跳数上限。
pub(crate) const MAX_REDIRECT_HOPS: usize = 5;
/// HTML 响应体最大允许字节数（16 MiB，与后端校验上限对齐）。
pub(crate) const MAX_HTML_BYTES: usize = 16 * 1024 * 1024;
/// JSON 响应体最大允许字节数（16 MiB，与后端校验上限对齐）。
pub(crate) const MAX_JSON_BYTES: usize = 16 * 1024 * 1024;
/// 单次 HTTP 请求总超时时间（秒）。
pub(crate) const HTTP_TIMEOUT_SECS: u64 = 20;
/// 单次 TCP/TLS 连接超时时间（秒）。
pub(crate) const CONNECT_TIMEOUT_SECS: u64 = 10;

const ZERO_WIDTH_CHARS: &[char] = &['\u{200b}', '\u{200c}', '\u{200d}', '\u{2060}', '\u{feff}'];
const LEADING_URL_PUNCT: &str = "\"'“‘([<{（【《〈「『";
const TRAILING_URL_PUNCT: &str = ".,;:!?)]}>）】》。，、！？；：\"'”’》〉」』";

/// SSRF 校验策略。
///
/// 生产构建不含任何放开环回或私网的开关或环境变量；
/// 仅在单元测试编译模式（`#[cfg(test)]`）下可显式登记本机 Mock 端口。
#[derive(Debug, Clone, Default)]
pub(crate) struct SsrfPolicy {
    /// 仅在单元测试模式下允许访问的本机 `127.0.0.1` Mock 端口列表。
    #[cfg(test)]
    pub(crate) allowed_test_loopback_ports: Vec<u16>,
    /// 仅在单元测试模式下使用的离线 DNS 解析结果表（结果仍会执行完整 `is_disallowed_ip` 校验）。
    #[cfg(test)]
    pub(crate) mock_dns_overrides: Vec<(String, IpAddr)>,
}

impl SsrfPolicy {
    /// 判定给定地址与端口是否命中测试模式显式授权的本机 Mock 端点。
    #[cfg(test)]
    fn is_allowed_test_loopback(&self, ip: IpAddr, port: u16) -> bool {
        ip == IpAddr::V4(Ipv4Addr::LOCALHOST) && self.allowed_test_loopback_ports.contains(&port)
    }

    #[cfg(not(test))]
    fn is_allowed_test_loopback(&self, _ip: IpAddr, _port: u16) -> bool {
        false
    }

    #[cfg(test)]
    pub(crate) fn has_test_loopback_ports(&self) -> bool {
        !self.allowed_test_loopback_ports.is_empty()
    }

    #[cfg(not(test))]
    pub(crate) fn has_test_loopback_ports(&self) -> bool {
        false
    }
}

/// 清洗分享文本中包裹的零宽字符、引号、不平衡括号与中英文尾部标点，并还原 `&amp;`。
pub(crate) fn clean_url(raw: &str) -> String {
    let mut cleaned: String = raw
        .chars()
        .filter(|ch| !ZERO_WIDTH_CHARS.contains(ch))
        .collect();
    cleaned = cleaned.trim().to_string();

    while let Some(first) = cleaned.chars().next() {
        if LEADING_URL_PUNCT.contains(first) {
            cleaned = cleaned[first.len_utf8()..].trim().to_string();
        } else {
            break;
        }
    }

    while let Some(last) = cleaned.chars().next_back() {
        let opener = match last {
            ')' => Some('('),
            ']' => Some('['),
            '}' => Some('{'),
            _ => None,
        };
        if let Some(open_ch) = opener {
            let close_count = cleaned.chars().filter(|&c| c == last).count();
            let open_count = cleaned.chars().filter(|&c| c == open_ch).count();
            if close_count > open_count {
                cleaned.pop();
                continue;
            }
            break;
        }
        if TRAILING_URL_PUNCT.contains(last) {
            cleaned.pop();
            continue;
        }
        break;
    }

    cleaned.replace("&amp;", "&")
}

/// 判断 IPv4 地址是否属于应拦截的非公网/特殊用途网段。
fn is_disallowed_ipv4(ip: Ipv4Addr) -> bool {
    let o = ip.octets();
    ip.is_loopback()
        || ip.is_private()
        || ip.is_link_local()
        || ip.is_multicast()
        || ip.is_unspecified()
        || ip.is_broadcast()
        // 0.0.0.0/8 ("this network")
        || o[0] == 0
        // 100.64.0.0/10 (RFC 6598 运营商级 NAT)
        || (o[0] == 100 && (o[1] & 0xc0) == 64)
        // 192.0.0.0/24 (IETF 协议保留)
        || (o[0] == 192 && o[1] == 0 && o[2] == 0)
        // 192.0.2.0/24 (TEST-NET-1)
        || (o[0] == 192 && o[1] == 0 && o[2] == 2)
        // 198.18.0.0/15 (基准测试网段)
        || (o[0] == 198 && (o[1] == 18 || o[1] == 19))
        // 198.51.100.0/24 (TEST-NET-2)
        || (o[0] == 198 && o[1] == 51 && o[2] == 100)
        // 203.0.113.0/24 (TEST-NET-3)
        || (o[0] == 203 && o[1] == 0 && o[2] == 113)
        // 240.0.0.0/4 (保留网段与受限广播)
        || o[0] >= 240
}

/// 判断 IPv6 地址（含内嵌 IPv4 地址）是否属于应拦截的非公网/特殊用途地址。
fn is_disallowed_ipv6(ip: Ipv6Addr) -> bool {
    // 1. IPv4 映射 IPv6（::ffff:a.b.c.d）
    if let Some(mapped) = ip.to_ipv4_mapped() {
        return is_disallowed_ipv4(mapped);
    }

    let seg = ip.segments();

    // 2. IPv4-compatible IPv6（::a.b.c.d，已废弃且均按非公网网段拦截）
    if seg[0] == 0
        && seg[1] == 0
        && seg[2] == 0
        && seg[3] == 0
        && seg[4] == 0
        && seg[5] == 0
    {
        return true;
    }

    // 3. NAT64 熟知前缀（64:ff9b::/96）
    if seg[0] == 0x0064
        && seg[1] == 0xff9b
        && seg[2] == 0
        && seg[3] == 0
        && seg[4] == 0
        && seg[5] == 0
    {
        let embedded = Ipv4Addr::new(
            (seg[6] >> 8) as u8,
            seg[6] as u8,
            (seg[7] >> 8) as u8,
            seg[7] as u8,
        );
        if is_disallowed_ipv4(embedded) {
            return true;
        }
    }

    ip.is_loopback()
        || ip.is_unspecified()
        || ip.is_multicast()
        // NAT64 本地前缀 64:ff9b:1::/48
        || (seg[0] == 0x0064 && seg[1] == 0xff9b && seg[2] == 0x0001)
        // 6to4 2002::/16
        || seg[0] == 0x2002
        // Teredo 2001::/32
        || (seg[0] == 0x2001 && seg[1] == 0x0000)
        // Discard 100::/64
        || (seg[0] == 0x0100 && seg[1] == 0 && seg[2] == 0 && seg[3] == 0)
        // Benchmarking 2001:2::/48
        || (seg[0] == 0x2001 && seg[1] == 0x0002 && seg[2] == 0x0000)
        // ULA 唯一本地地址 fc00::/7
        || (seg[0] & 0xfe00) == 0xfc00
        // 链路本地 fe80::/10
        || (seg[0] & 0xffc0) == 0xfe80
        // 废弃站点本地 fec0::/10
        || (seg[0] & 0xffc0) == 0xfec0
        // 文档保留段 2001:db8::/32
        || (seg[0] == 0x2001 && seg[1] == 0x0db8)
}

/// 判定任意 IP 地址是否应被 SSRF 规则拦截。
pub(crate) fn is_disallowed_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => is_disallowed_ipv4(v4),
        IpAddr::V6(v6) => is_disallowed_ipv6(v6),
    }
}

/// 仅执行协议与字面量主机/IP 语法层 SSRF 校验（不触发 DNS 查询）。
pub(crate) fn validate_http_url_syntax(raw: &str) -> Result<Url, BridgeError> {
    let cleaned = clean_url(raw);
    if cleaned.is_empty() {
        return Err(BridgeError::InvalidArgument {
            message: "目标地址不能为空。".to_string(),
        });
    }
    if cleaned.chars().any(char::is_whitespace) {
        return Err(BridgeError::InvalidArgument {
            message: "目标地址包含非法空白字符。".to_string(),
        });
    }

    let parsed = Url::parse(&cleaned).map_err(|_| BridgeError::InvalidArgument {
        message: "目标地址格式无效。".to_string(),
    })?;

    let scheme = parsed.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return Err(BridgeError::InvalidArgument {
            message: format!("不支持的链接协议 '{scheme}'，仅允许 http 或 https。"),
        });
    }

    match parsed.host() {
        Some(Host::Ipv4(v4)) => {
            if is_disallowed_ipv4(v4) {
                return Err(BridgeError::InvalidArgument {
                    message: format!("出于安全限制，已拦截非公网 IP 地址：{v4}。"),
                });
            }
        }
        Some(Host::Ipv6(v6)) => {
            if is_disallowed_ipv6(v6) {
                return Err(BridgeError::InvalidArgument {
                    message: format!("出于安全限制，已拦截非公网 IPv6 地址：{v6}。"),
                });
            }
        }
        Some(Host::Domain(domain)) => {
            let norm = domain.trim().trim_end_matches('.').to_ascii_lowercase();
            if norm.is_empty() {
                return Err(BridgeError::InvalidArgument {
                    message: "目标地址缺少有效域名。".to_string(),
                });
            }
            if norm == "localhost" || norm.ends_with(".localhost") {
                return Err(BridgeError::InvalidArgument {
                    message: "出于安全限制，已拦截本地环回域名。".to_string(),
                });
            }
            if let Ok(ip) = norm.parse::<IpAddr>() {
                if is_disallowed_ip(ip) {
                    return Err(BridgeError::InvalidArgument {
                        message: format!("出于安全限制，已拦截非公网 IP 地址：{ip}。"),
                    });
                }
            }
        }
        None => {
            return Err(BridgeError::InvalidArgument {
                message: "目标地址缺少主机名。".to_string(),
            });
        }
    }

    Ok(parsed)
}

/// 判断给定 URL 是否为合法的 `http`/`https` 链接（语法检查，不限制私网，供 DOM 属性提取后二次送入 fetch 校验）。
pub(crate) fn is_http_or_https_url(raw: &str) -> bool {
    let cleaned = clean_url(raw);
    if cleaned.is_empty() || cleaned.chars().any(char::is_whitespace) {
        return false;
    }
    match Url::parse(&cleaned) {
        Ok(url) => {
            let scheme = url.scheme().to_ascii_lowercase();
            (scheme == "http" || scheme == "https") && url.host().is_some()
        }
        Err(_) => false,
    }
}

/// 在发起请求或传输层建连时用于标注 SSRF DNS 拦截原因的内部错误类型。
#[derive(Debug)]
struct SsrfDnsBlockedError(String);

impl fmt::Display for SsrfDnsBlockedError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl StdError for SsrfDnsBlockedError {}

/// 将 `reqwest` 发送错误映射为业务错误码；若底层由 `SafeDnsResolver` 拦截，则返回 `InvalidArgument`。
fn map_reqwest_send_error(err: reqwest::Error, context: &str) -> BridgeError {
    let mut source_opt: Option<&(dyn StdError + 'static)> = StdError::source(&err);
    while let Some(source) = source_opt {
        if let Some(blocked) = source.downcast_ref::<SsrfDnsBlockedError>() {
            return BridgeError::InvalidArgument {
                message: blocked.0.clone(),
            };
        }
        source_opt = source.source();
    }
    BridgeError::Network {
        message: format!("{context}：{err}"),
    }
}

/// 绑定至 `reqwest::Client` 的安全 DNS 解析器。
///
/// 在单次 `lookup_host` 解析后立刻对全部返回 IP 执行 `is_disallowed_ip` 校验，
/// 并将已通过校验的 `SocketAddr` 直接交付传输层建连，彻底消除 DNS Rebinding TOCTOU 窗口。
struct SafeDnsResolver {
    #[cfg(test)]
    policy: SsrfPolicy,
}

impl SafeDnsResolver {
    fn new(_policy: SsrfPolicy) -> Self {
        Self {
            #[cfg(test)]
            policy: _policy,
        }
    }
}

impl Resolve for SafeDnsResolver {
    fn resolve(&self, name: Name) -> Resolving {
        #[cfg(test)]
        let policy = self.policy.clone();
        let norm = name.as_str().trim().trim_end_matches('.').to_ascii_lowercase();
        Box::pin(async move {
            if norm.is_empty() || norm == "localhost" || norm.ends_with(".localhost") {
                return Err(Box::new(SsrfDnsBlockedError(
                    "出于安全限制，已拦截本地环回域名。".to_string(),
                )) as Box<dyn StdError + Send + Sync>);
            }

            if let Ok(ip) = norm.parse::<IpAddr>() {
                #[cfg(test)]
                let allowed_test_loopback =
                    ip == IpAddr::V4(Ipv4Addr::LOCALHOST) && policy.has_test_loopback_ports();
                #[cfg(not(test))]
                let allowed_test_loopback = false;

                if !allowed_test_loopback && is_disallowed_ip(ip) {
                    return Err(Box::new(SsrfDnsBlockedError(format!(
                        "出于安全限制，已拦截非公网 IP 地址：{ip}。"
                    ))) as Box<dyn StdError + Send + Sync>);
                }
                let addrs: Addrs = Box::new(std::iter::once(SocketAddr::new(ip, 0)));
                return Ok(addrs);
            }

            #[cfg(test)]
            {
                let mock_ips: Vec<IpAddr> = policy
                    .mock_dns_overrides
                    .iter()
                    .filter(|(host, _)| host.eq_ignore_ascii_case(&norm))
                    .map(|(_, ip)| *ip)
                    .collect();
                if !mock_ips.is_empty() {
                    let mut validated = Vec::with_capacity(mock_ips.len());
                    for mock_ip in mock_ips {
                        if is_disallowed_ip(mock_ip) {
                            return Err(Box::new(SsrfDnsBlockedError(format!(
                                "出于安全限制，域名 {norm} 解析到非公网地址：{mock_ip}。"
                            ))) as Box<dyn StdError + Send + Sync>);
                        }
                        validated.push(SocketAddr::new(mock_ip, 0));
                    }
                    let addrs: Addrs = Box::new(validated.into_iter());
                    return Ok(addrs);
                }
            }

            let resolved = tokio::net::lookup_host((norm.as_str(), 80))
                .await
                .map_err(|err| Box::new(err) as Box<dyn StdError + Send + Sync>)?;
            let addrs_raw: Vec<SocketAddr> = resolved.collect();
            if addrs_raw.is_empty() {
                return Err(Box::new(std::io::Error::new(
                    std::io::ErrorKind::NotFound,
                    format!("域名解析未返回可用地址：{norm}"),
                )) as Box<dyn StdError + Send + Sync>);
            }

            let mut validated = Vec::with_capacity(addrs_raw.len());
            for addr in addrs_raw {
                let ip = addr.ip();
                if is_disallowed_ip(ip) {
                    return Err(Box::new(SsrfDnsBlockedError(format!(
                        "出于安全限制，域名 {norm} 解析到非公网地址：{ip}。"
                    ))) as Box<dyn StdError + Send + Sync>);
                }
                validated.push(SocketAddr::new(ip, 0));
            }
            let addrs: Addrs = Box::new(validated.into_iter());
            Ok(addrs)
        })
    }
}

/// 校验目标 URL 的协议、端口与字面量主机/IP（不触发 DNS 查询，避免与传输层解析形成 TOCTOU）。
fn validate_url_syntax_with_policy(url: &Url, policy: &SsrfPolicy) -> Result<(), BridgeError> {
    let scheme = url.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return Err(BridgeError::InvalidArgument {
            message: format!("不支持的链接协议 '{scheme}'，仅允许 http 或 https。"),
        });
    }

    let port = url
        .port_or_known_default()
        .ok_or_else(|| BridgeError::InvalidArgument {
            message: "无法确定目标链接端口。".to_string(),
        })?;

    match url.host() {
        Some(Host::Ipv4(v4)) => {
            let ip = IpAddr::V4(v4);
            if !policy.is_allowed_test_loopback(ip, port) && is_disallowed_ip(ip) {
                return Err(BridgeError::InvalidArgument {
                    message: format!("出于安全限制，已拦截非公网 IP 地址：{v4}。"),
                });
            }
        }
        Some(Host::Ipv6(v6)) => {
            let ip = IpAddr::V6(v6);
            if !policy.is_allowed_test_loopback(ip, port) && is_disallowed_ip(ip) {
                return Err(BridgeError::InvalidArgument {
                    message: format!("出于安全限制，已拦截非公网 IPv6 地址：{v6}。"),
                });
            }
        }
        Some(Host::Domain(domain)) => {
            let norm = domain.trim().trim_end_matches('.').to_ascii_lowercase();
            if norm.is_empty() {
                return Err(BridgeError::InvalidArgument {
                    message: "目标地址缺少有效域名。".to_string(),
                });
            }
            if norm == "localhost" || norm.ends_with(".localhost") {
                return Err(BridgeError::InvalidArgument {
                    message: "出于安全限制，已拦截本地环回域名。".to_string(),
                });
            }
            if let Ok(ip) = norm.parse::<IpAddr>() {
                if !policy.is_allowed_test_loopback(ip, port) && is_disallowed_ip(ip) {
                    return Err(BridgeError::InvalidArgument {
                        message: format!("出于安全限制，已拦截非公网 IP 地址：{ip}。"),
                    });
                }
            }
        }
        None => {
            return Err(BridgeError::InvalidArgument {
                message: "目标地址缺少主机名。".to_string(),
            });
        }
    }

    Ok(())
}

/// 执行完整 SSRF 校验（协议、主机字面量与全部 DNS 解析结果）。
///
/// 真实网络请求依赖 `SafeDnsResolver` 在建连时完成单次 DNS 解析并校验，
/// 本函数用于不发起实际 HTTP 请求的提前返回目标检查与单元测试校验。
pub(crate) async fn validate_url_for_fetch(url: &Url, policy: &SsrfPolicy) -> Result<(), BridgeError> {
    validate_url_syntax_with_policy(url, policy)?;

    let port = url
        .port_or_known_default()
        .ok_or_else(|| BridgeError::InvalidArgument {
            message: "无法确定目标链接端口。".to_string(),
        })?;

    if let Some(Host::Domain(domain)) = url.host() {
        let norm = domain.trim().trim_end_matches('.').to_ascii_lowercase();
        if norm.parse::<IpAddr>().is_ok() {
            return Ok(());
        }

        #[cfg(test)]
        {
            let mock_ips: Vec<IpAddr> = policy
                .mock_dns_overrides
                .iter()
                .filter(|(host, _)| host.eq_ignore_ascii_case(&norm))
                .map(|(_, ip)| *ip)
                .collect();
            if !mock_ips.is_empty() {
                for mock_ip in mock_ips {
                    if !policy.is_allowed_test_loopback(mock_ip, port) && is_disallowed_ip(mock_ip) {
                        return Err(BridgeError::InvalidArgument {
                            message: format!("出于安全限制，域名 {norm} 解析到非公网地址：{mock_ip}。"),
                        });
                    }
                }
                return Ok(());
            }
        }

        let resolved = tokio::net::lookup_host((norm.as_str(), port))
            .await
            .map_err(|err| BridgeError::Network {
                message: format!("域名解析失败（{norm}）：{err}"),
            })?;

        let addrs: Vec<_> = resolved.collect();
        if addrs.is_empty() {
            return Err(BridgeError::Network {
                message: format!("域名解析未返回可用地址：{norm}"),
            });
        }

        for addr in addrs {
            let ip = addr.ip();
            if !policy.is_allowed_test_loopback(ip, addr.port()) && is_disallowed_ip(ip) {
                return Err(BridgeError::InvalidArgument {
                    message: format!("出于安全限制，域名 {norm} 解析到非公网地址：{ip}。"),
                });
            }
        }
    }

    Ok(())
}

/// 构造强制禁用自动重定向并挂载单次校验 DNS 解析器的安全 HTTP 客户端。
pub(crate) fn build_http_client(policy: &SsrfPolicy) -> Result<Client, BridgeError> {
    let mut builder = Client::builder()
        .redirect(Policy::none())
        .dns_resolver(Arc::new(SafeDnsResolver::new(policy.clone())))
        .connect_timeout(Duration::from_secs(CONNECT_TIMEOUT_SECS))
        .timeout(Duration::from_secs(HTTP_TIMEOUT_SECS));

    // 单元测试直连本机 Mock 服务时绕过系统代理，避免被本机 HTTP 代理拦截。
    if policy.has_test_loopback_ports() {
        builder = builder.no_proxy();
    }

    builder.build().map_err(|err| BridgeError::Internal {
        message: format!("初始化 HTTP 客户端失败：{err}"),
    })
}

fn is_same_origin(a: &Url, b: &Url) -> bool {
    a.scheme().eq_ignore_ascii_case(b.scheme())
        && a.host_str()
            .map(|s| s.to_ascii_lowercase())
            == b.host_str().map(|s| s.to_ascii_lowercase())
        && a.port_or_known_default() == b.port_or_known_default()
}

fn is_redirect_status(status: StatusCode) -> bool {
    matches!(
        status,
        StatusCode::MOVED_PERMANENTLY
            | StatusCode::FOUND
            | StatusCode::SEE_OTHER
            | StatusCode::TEMPORARY_REDIRECT
            | StatusCode::PERMANENT_REDIRECT
    )
}

/// 执行带手动重定向与逐跳 SSRF 校验的 GET 请求（最多 5 跳）。
pub(crate) async fn get_with_safe_redirects(
    client: &Client,
    initial_url: Url,
    headers: &HeaderMap,
    policy: &SsrfPolicy,
) -> Result<(Url, Response), BridgeError> {
    let mut current = initial_url.clone();
    let origin_url = initial_url;

    for hop in 0..=MAX_REDIRECT_HOPS {
        validate_url_syntax_with_policy(&current, policy)?;

        let mut req_headers = headers.clone();
        if !is_same_origin(&origin_url, &current) {
            req_headers.remove(AUTHORIZATION);
            req_headers.remove(COOKIE);
            req_headers.remove(PROXY_AUTHORIZATION);
        }

        let resp = client
            .get(current.clone())
            .headers(req_headers)
            .send()
            .await
            .map_err(|err| {
                map_reqwest_send_error(
                    err,
                    &format!("请求失败（{}）", current.host_str().unwrap_or("unknown")),
                )
            })?;

        if is_redirect_status(resp.status()) {
            if hop == MAX_REDIRECT_HOPS {
                return Err(BridgeError::Network {
                    message: format!("重定向次数超过上限（{MAX_REDIRECT_HOPS} 跳）。"),
                });
            }
            let location = resp
                .headers()
                .get(reqwest::header::LOCATION)
                .and_then(|value| value.to_str().ok())
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .ok_or_else(|| BridgeError::Network {
                    message: "收到重定向响应但缺少有效的 Location 响应头。".to_string(),
                })?;

            let next_url = current.join(location).map_err(|_| BridgeError::InvalidArgument {
                message: "重定向目标地址格式无效。".to_string(),
            })?;
            current = next_url;
            continue;
        }

        return Ok((current, resp));
    }

    Err(BridgeError::Network {
        message: format!("重定向次数超过上限（{MAX_REDIRECT_HOPS} 跳）。"),
    })
}

/// 判断链接是否属于 X 短链域名 `t.co`。
pub(crate) fn is_tco_url(url: &Url) -> bool {
    let host = url
        .host_str()
        .unwrap_or("")
        .trim()
        .trim_end_matches('.')
        .to_ascii_lowercase();
    host == "t.co" || host == "www.t.co"
}

#[cfg(test)]
fn rewrite_url_origin(url: &Url, override_origin: &str) -> Result<Url, BridgeError> {
    let base = Url::parse(override_origin).map_err(|_| BridgeError::InvalidArgument {
        message: "测试覆盖基址格式无效。".to_string(),
    })?;
    let mut path_and_query = url.path().to_string();
    if let Some(q) = url.query() {
        path_and_query.push('?');
        path_and_query.push_str(q);
    }
    base.join(&path_and_query).map_err(|_| BridgeError::InvalidArgument {
        message: "重写测试请求地址失败。".to_string(),
    })
}

fn extract_meta_or_js_redirect(html: &str) -> Option<String> {
    let meta_re = Regex::new(
        r#"(?is)<meta[^>]+http-equiv\s*=\s*["']?refresh["']?[^>]+content\s*=\s*["'][^"']*url\s*=\s*([^"'>\s]+)"#,
    )
    .ok()?;
    if let Some(caps) = meta_re.captures(html) {
        if let Some(m) = caps.get(1) {
            let candidate = clean_url(m.as_str());
            if !candidate.is_empty() {
                return Some(candidate);
            }
        }
    }

    let js_re = Regex::new(
        r#"(?is)(?:window\.)?location\.replace\(\s*["']([^"']+)["']\s*\)"#,
    )
    .ok()?;
    if let Some(caps) = js_re.captures(html) {
        if let Some(m) = caps.get(1) {
            let candidate = clean_url(&m.as_str().replace(r"\/", "/"));
            if !candidate.is_empty() {
                return Some(candidate);
            }
        }
    }

    None
}

/// 安全展开 `t.co` 短链：最多 5 跳，逐跳校验 SSRF，若跳转至微信/X 目标域名则立即停止并返回规范目标。
pub(crate) async fn expand_tco_url(
    client: &Client,
    initial_url: &Url,
    policy: &SsrfPolicy,
    #[cfg(test)] tco_origin_override: Option<&str>,
) -> Result<Url, BridgeError> {
    let mut current = initial_url.clone();

    #[cfg(test)]
    if let Some(origin) = tco_origin_override {
        if is_tco_url(&current) {
            current = rewrite_url_origin(&current, origin)?;
        }
    }

    for hop in 0..=MAX_REDIRECT_HOPS {
        validate_url_syntax_with_policy(&current, policy)?;

        let mut resp = client
            .get(current.clone())
            .header(
                reqwest::header::USER_AGENT,
                "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
            )
            .send()
            .await
            .map_err(|err| map_reqwest_send_error(err, "展开短链失败"))?;

        if is_redirect_status(resp.status()) {
            if hop == MAX_REDIRECT_HOPS {
                return Err(BridgeError::Network {
                    message: format!("短链重定向次数超过上限（{MAX_REDIRECT_HOPS} 跳）。"),
                });
            }
            let location = resp
                .headers()
                .get(reqwest::header::LOCATION)
                .and_then(|value| value.to_str().ok())
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .ok_or_else(|| BridgeError::Network {
                    message: "短链返回重定向状态码但缺少 Location 响应头。".to_string(),
                })?;

            let next_url = current.join(location).map_err(|_| BridgeError::InvalidArgument {
                message: "短链重定向目标格式无效。".to_string(),
            })?;
            // 对每一跳目标立即执行 SSRF 校验（防止跳转到私网/环回后直接返回或继续请求）。
            validate_url_for_fetch(&next_url, policy).await?;

            // 若已经跳出 t.co 域名且目标为微信或 X 链接，直接返回目标地址以避免多余抓取登录页 HTML。
            if !is_tco_url(&next_url)
                && (crate::capture::x::is_x_domain_url(next_url.as_str())
                    || crate::capture::wechat::parse_wechat_article_url(next_url.as_str()).is_some())
            {
                return Ok(next_url);
            }
            current = next_url;
            continue;
        }

        if resp.status().is_success() {
            let body_bytes = read_response_bytes_limited(&mut resp, 64 * 1024).await?;
            let body = String::from_utf8_lossy(&body_bytes);
            if let Some(target_raw) = extract_meta_or_js_redirect(&body) {
                if hop == MAX_REDIRECT_HOPS {
                    return Err(BridgeError::Network {
                        message: format!("短链跳转次数超过上限（{MAX_REDIRECT_HOPS} 跳）。"),
                    });
                }
                let next_url = current
                    .join(&target_raw)
                    .map_err(|_| BridgeError::InvalidArgument {
                        message: "短链页面内跳转目标格式无效。".to_string(),
                    })?;
                validate_url_for_fetch(&next_url, policy).await?;
                if !is_tco_url(&next_url) {
                    return Ok(next_url);
                }
                current = next_url;
                continue;
            }
        }

        return Ok(current);
    }

    Err(BridgeError::Network {
        message: format!("短链重定向次数超过上限（{MAX_REDIRECT_HOPS} 跳）。"),
    })
}

/// 按最大字节数有界读取 HTTP 响应体，防止超限载荷耗尽内存。
pub(crate) async fn read_response_bytes_limited(
    resp: &mut Response,
    max_bytes: usize,
) -> Result<Vec<u8>, BridgeError> {
    if let Some(declared) = resp.content_length() {
        if declared > max_bytes as u64 {
            return Err(BridgeError::InvalidArgument {
                message: format!("响应体大小（{declared} 字节）超过上限（{max_bytes} 字节）。"),
            });
        }
    }

    let mut buffer = Vec::new();
    while let Some(chunk) = resp.chunk().await.map_err(|err| BridgeError::Network {
        message: format!("读取响应体失败：{err}"),
    })? {
        if buffer.len().saturating_add(chunk.len()) > max_bytes {
            return Err(BridgeError::InvalidArgument {
                message: format!("响应体实际大小超过上限（{max_bytes} 字节）。"),
            });
        }
        buffer.extend_from_slice(&chunk);
    }

    Ok(buffer)
}

/// 供微信等分支在测试模式下将公网基址替换为本机 Mock 基址。
#[cfg(test)]
pub(crate) fn rewrite_origin_for_test(url: &Url, override_origin: &str) -> Result<Url, BridgeError> {
    rewrite_url_origin(url, override_origin)
}
