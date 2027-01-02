//! 正文图片白名单校验、文件头魔数核验、SHA-256 哈希命名与受限并发同步管线。

use std::collections::HashSet;
use std::sync::Arc;

use reqwest::header::{HeaderMap, HeaderValue, ACCEPT, CONTENT_TYPE, REFERER, USER_AGENT};
use reqwest::Client;
use sha2::{Digest, Sha256};
use tokio::sync::Semaphore;
use tokio::task::JoinSet;
use url::Url;

use crate::capture::drive::DriveClient;
use crate::capture::ssrf::{get_with_safe_redirects, read_response_bytes_limited, SsrfPolicy};
use crate::models::{BridgeError, CapturedImageAsset, CapturedImageMimeType};

/// 单张图片允许的最大字节数（10 MiB）。
pub(crate) const MAX_IMAGE_BYTES: usize = 10 * 1024 * 1024;
/// 单篇文章允许转存的最大图片数量。
pub(crate) const MAX_IMAGES_PER_ARTICLE: usize = 50;
/// 单篇文章图片下载与上传的并发上限。
pub(crate) const IMAGE_CONCURRENCY: usize = 4;

const PNG_MAGIC: &[u8; 8] = &[0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
const JPEG_MAGIC: &[u8; 3] = &[0xFF, 0xD8, 0xFF];
const GIF87A_MAGIC: &[u8; 6] = b"GIF87a";
const GIF89A_MAGIC: &[u8; 6] = b"GIF89a";

const DEFAULT_IMAGE_UA: &str =
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36";

/// 将字节切片编码为小写十六进制字符串。
pub(crate) fn encode_hex_lower(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

/// 计算完整字节内容的 SHA-256 小写十六进制摘要。
pub(crate) fn sha256_hex_lower(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    encode_hex_lower(digest.as_ref())
}

/// 仅接受白名单内的 5 种静态/动态栅格图片 MIME 类型（严禁 SVG）。
pub(crate) fn parse_whitelisted_mime(content_type_header: &str) -> Option<CapturedImageMimeType> {
    let base = content_type_header
        .split(';')
        .next()?
        .trim()
        .to_ascii_lowercase();
    match base.as_str() {
        "image/png" => Some(CapturedImageMimeType::Png),
        "image/jpeg" | "image/jpg" => Some(CapturedImageMimeType::Jpeg),
        "image/webp" => Some(CapturedImageMimeType::Webp),
        "image/gif" => Some(CapturedImageMimeType::Gif),
        "image/avif" => Some(CapturedImageMimeType::Avif),
        _ => None,
    }
}

fn mime_metadata(mime: CapturedImageMimeType) -> (&'static str, &'static str) {
    match mime {
        CapturedImageMimeType::Png => ("image/png", "png"),
        CapturedImageMimeType::Jpeg => ("image/jpeg", "jpg"),
        CapturedImageMimeType::Webp => ("image/webp", "webp"),
        CapturedImageMimeType::Gif => ("image/gif", "gif"),
        CapturedImageMimeType::Avif => ("image/avif", "avif"),
    }
}

/// 根据真实文件头魔数嗅探白名单图片格式。
pub(crate) fn sniff_image_magic(bytes: &[u8]) -> Option<CapturedImageMimeType> {
    if bytes.starts_with(PNG_MAGIC) {
        return Some(CapturedImageMimeType::Png);
    }
    if bytes.starts_with(JPEG_MAGIC) {
        return Some(CapturedImageMimeType::Jpeg);
    }
    if bytes.starts_with(GIF87A_MAGIC) || bytes.starts_with(GIF89A_MAGIC) {
        return Some(CapturedImageMimeType::Gif);
    }
    if bytes.len() >= 12 && &bytes[0..4] == b"RIFF" && &bytes[8..12] == b"WEBP" {
        return Some(CapturedImageMimeType::Webp);
    }
    if bytes.len() >= 12 && &bytes[4..8] == b"ftyp" {
        let major_brand = &bytes[8..12];
        if major_brand == b"avif" || major_brand == b"avis" {
            return Some(CapturedImageMimeType::Avif);
        }
        let box_size = u32::from_be_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]) as usize;
        let scan_end = if box_size >= 16 {
            box_size.min(bytes.len()).min(128)
        } else {
            bytes.len().min(128)
        };
        let mut offset = 16usize;
        while offset + 4 <= scan_end {
            let brand = &bytes[offset..offset + 4];
            if brand == b"avif" || brand == b"avis" {
                return Some(CapturedImageMimeType::Avif);
            }
            offset += 4;
        }
    }
    None
}

/// 严格校验响应头 `Content-Type` 在白名单内，且真实字节文件头魔数与之完全一致。
pub(crate) fn validate_image_format(
    content_type: Option<&str>,
    bytes: &[u8],
) -> Result<(CapturedImageMimeType, &'static str, &'static str), BridgeError> {
    if bytes.is_empty() {
        return Err(BridgeError::InvalidArgument {
            message: "图片响应体为空。".to_string(),
        });
    }
    let ct = content_type.ok_or_else(|| BridgeError::InvalidArgument {
        message: "图片响应缺少 Content-Type 响应头。".to_string(),
    })?;
    let declared = parse_whitelisted_mime(ct).ok_or_else(|| BridgeError::InvalidArgument {
        message: format!("图片 MIME 类型不在允许白名单内：{ct}。"),
    })?;
    let sniffed = sniff_image_magic(bytes).ok_or_else(|| BridgeError::InvalidArgument {
        message: "无法识别为合法的 PNG、JPEG、WebP、GIF 或 AVIF 图片文件头。".to_string(),
    })?;
    if declared != sniffed {
        return Err(BridgeError::InvalidArgument {
            message: "图片声明的 MIME 类型与真实文件头魔数不一致。".to_string(),
        });
    }
    let (mime_str, ext) = mime_metadata(declared);
    Ok((declared, mime_str, ext))
}

/// 按顺序去重图片 URL 列表。
pub(crate) fn dedup_urls(urls: Vec<String>) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for url in urls {
        let trimmed = url.trim();
        if !trimmed.is_empty() && seen.insert(trimmed.to_string()) {
            out.push(trimmed.to_string());
        }
    }
    out
}

enum SingleImageOutcome {
    Saved { index: usize, asset: CapturedImageAsset },
    Failed { index: usize, url: String },
    Unauthorized(BridgeError),
}

async fn download_and_upload_one(
    index: usize,
    original_url: String,
    client: Client,
    drive: Arc<DriveClient>,
    assets_folder_id: String,
    referer: Option<String>,
    policy: SsrfPolicy,
) -> SingleImageOutcome {
    let parsed_url = match Url::parse(&original_url) {
        Ok(u) => u,
        Err(_) => {
            return SingleImageOutcome::Failed {
                index,
                url: original_url,
            };
        }
    };

    let mut headers = HeaderMap::new();
    headers.insert(USER_AGENT, HeaderValue::from_static(DEFAULT_IMAGE_UA));
    headers.insert(
        ACCEPT,
        HeaderValue::from_static("image/avif,image/webp,image/png,image/jpeg,image/gif,*/*;q=0.5"),
    );
    if let Some(ref ref_str) = referer {
        if let Ok(val) = HeaderValue::from_str(ref_str) {
            headers.insert(REFERER, val);
        }
    }

    let (_, mut resp) = match get_with_safe_redirects(&client, parsed_url, &headers, &policy).await {
        Ok(pair) => pair,
        Err(_) => {
            return SingleImageOutcome::Failed {
                index,
                url: original_url,
            };
        }
    };

    if !resp.status().is_success() {
        return SingleImageOutcome::Failed {
            index,
            url: original_url,
        };
    }

    let content_type_owned = resp
        .headers()
        .get(CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .map(str::to_string);

    // 读取字节前先检查声明的 MIME 白名单，尽快拒收 SVG/HTML 等非法资源。
    if content_type_owned
        .as_deref()
        .and_then(parse_whitelisted_mime)
        .is_none()
    {
        return SingleImageOutcome::Failed {
            index,
            url: original_url,
        };
    }

    let bytes = match read_response_bytes_limited(&mut resp, MAX_IMAGE_BYTES).await {
        Ok(b) => b,
        Err(_) => {
            return SingleImageOutcome::Failed {
                index,
                url: original_url,
            };
        }
    };

    let (mime_enum, mime_str, ext) =
        match validate_image_format(content_type_owned.as_deref(), &bytes) {
            Ok(info) => info,
            Err(_) => {
                return SingleImageOutcome::Failed {
                    index,
                    url: original_url,
                };
            }
        };

    let sha256 = sha256_hex_lower(&bytes);
    let filename = format!("img_{}.{}", &sha256[..16], ext);
    let rel_path = format!("assets/{filename}");

    match drive
        .upload_or_reuse_image(&assets_folder_id, &filename, mime_str, &sha256, &bytes)
        .await
    {
        Ok(drive_file_id) => SingleImageOutcome::Saved {
            index,
            asset: CapturedImageAsset {
                original_url,
                drive_file_id,
                rel_path,
                mime_type: mime_enum,
                sha256: Some(sha256),
                size_bytes: Some(bytes.len() as u64),
            },
        },
        Err(err @ BridgeError::Unauthorized { .. }) => SingleImageOutcome::Unauthorized(err),
        Err(_) => SingleImageOutcome::Failed {
            index,
            url: original_url,
        },
    }
}

/// 并发下载并幂等转存正文图片至用户 Google Drive 的 `assets/` 子目录。
///
/// - 图片为空时直接返回空结果，不发起任何 Drive 请求；
/// - Drive 授权失效（HTTP 401）会立即向上返回 `BridgeError::Unauthorized`；
/// - 单张图片失败仅写入 `failed_image_urls`，不阻断正文打包；
/// - 超出 50 张上限的图片直接记录到 `failed_image_urls`。
pub(crate) async fn sync_images_to_drive(
    client: &Client,
    drive_api_base: &str,
    drive_upload_base: &str,
    access_token: &str,
    folder_id: &str,
    image_urls: Vec<String>,
    referer: Option<&str>,
    policy: &SsrfPolicy,
) -> Result<(Vec<CapturedImageAsset>, Vec<String>), BridgeError> {
    let unique_urls = dedup_urls(image_urls);
    if unique_urls.is_empty() {
        return Ok((Vec::new(), Vec::new()));
    }

    let drive = Arc::new(DriveClient::new(
        client.clone(),
        drive_api_base,
        drive_upload_base,
        access_token,
    )?);

    let active_limit = unique_urls.len().min(MAX_IMAGES_PER_ARTICLE);
    let (active_urls, overflow_urls) = unique_urls.split_at(active_limit);

    let assets_folder_id = match drive.ensure_assets_folder(folder_id).await {
        Ok(id) => id,
        Err(err @ BridgeError::Unauthorized { .. }) => return Err(err),
        Err(err @ BridgeError::InvalidArgument { .. }) => return Err(err),
        Err(_) => {
            // 目录查询或创建出现非授权网络波动时，不阻断正文入库。
            return Ok((Vec::new(), unique_urls));
        }
    };

    let semaphore = Arc::new(Semaphore::new(IMAGE_CONCURRENCY));
    let mut join_set = JoinSet::new();
    let referer_owned = referer.map(str::to_string);

    for (index, url) in active_urls.iter().cloned().enumerate() {
        let sem = semaphore.clone();
        let client_clone = client.clone();
        let drive_clone = drive.clone();
        let folder_clone = assets_folder_id.clone();
        let referer_clone = referer_owned.clone();
        let policy_clone = policy.clone();

        join_set.spawn(async move {
            let _permit = match sem.acquire_owned().await {
                Ok(p) => p,
                Err(_) => {
                    return SingleImageOutcome::Failed { index, url };
                }
            };
            download_and_upload_one(
                index,
                url,
                client_clone,
                drive_clone,
                folder_clone,
                referer_clone,
                policy_clone,
            )
            .await
        });
    }

    let mut saved: Vec<(usize, CapturedImageAsset)> = Vec::new();
    let mut failed: Vec<(usize, String)> = Vec::new();
    let mut completed_indices: HashSet<usize> = HashSet::with_capacity(active_urls.len());

    while let Some(res) = join_set.join_next().await {
        match res {
            Ok(SingleImageOutcome::Saved { index, asset }) => {
                completed_indices.insert(index);
                saved.push((index, asset));
            }
            Ok(SingleImageOutcome::Failed { index, url }) => {
                completed_indices.insert(index);
                failed.push((index, url));
            }
            Ok(SingleImageOutcome::Unauthorized(err)) => {
                join_set.abort_all();
                return Err(err);
            }
            Err(_) => {
                // 个别任务异常中止不应拖垮整个采集流程，缺失索引将在循环后兜底记录为失败。
            }
        }
    }

    for (index, url) in active_urls.iter().enumerate() {
        if !completed_indices.contains(&index) {
            failed.push((index, url.clone()));
        }
    }

    saved.sort_by_key(|(idx, _)| *idx);
    failed.sort_by_key(|(idx, _)| *idx);

    let assets = saved.into_iter().map(|(_, asset)| asset).collect();
    let mut failed_urls: Vec<String> = failed.into_iter().map(|(_, url)| url).collect();
    failed_urls.extend(overflow_urls.iter().cloned());

    Ok((assets, failed_urls))
}
