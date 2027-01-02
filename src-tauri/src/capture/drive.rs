//! Google Drive v3 API 私有上传与 `assets/` 子目录幂等查重客户端。
//!
//! 严格保持图片私有权限，绝不调用 `/permissions` 接口创建公开链接，
//! 也不在任何日志或报错信息中输出 `access_token` 明文。

use std::collections::HashMap;
use std::fmt;
use std::sync::Arc;

use reqwest::header::{AUTHORIZATION, CONTENT_TYPE};
use reqwest::{Client, StatusCode};
use serde_json::{json, Value};
use tokio::sync::Mutex;

use crate::models::BridgeError;

const FOLDER_MIME: &str = "application/vnd.google-apps.folder";
const ASSETS_FOLDER_NAME: &str = "assets";

/// 脱敏包装后的 Google Drive 访问令牌，禁止通过 `Debug` 泄露明文。
#[derive(Clone)]
struct RedactedToken(String);

impl RedactedToken {
    fn as_bearer(&self) -> String {
        format!("Bearer {}", self.0)
    }
}

impl fmt::Debug for RedactedToken {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("[REDACTED]")
    }
}

/// 校验 Google Drive 文件/目录 ID 是否符合后端 `^[A-Za-z0-9_-]{8,128}$` 规则。
pub(crate) fn is_valid_drive_file_id(id: &str) -> bool {
    let len = id.len();
    (8..=128).contains(&len)
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

/// 转义 Google Drive `q` 查询表达式中的反斜杠与单引号。
pub(crate) fn escape_drive_query_literal(value: &str) -> String {
    value.replace('\\', "\\\\").replace('\'', "\\'")
}

/// 面向单次采集任务的 Google Drive v3 轻量客户端。
pub(crate) struct DriveClient {
    client: Client,
    api_base: String,
    upload_base: String,
    token: RedactedToken,
    /// 按目标文件名串行化查重与上传，消除并发下载相同哈希图片时的重复上传竞态。
    filename_locks: Mutex<HashMap<String, Arc<Mutex<Option<String>>>>>,
}

impl DriveClient {
    /// 创建 Google Drive 客户端实例。
    pub(crate) fn new(
        client: Client,
        api_base: &str,
        upload_base: &str,
        access_token: &str,
    ) -> Result<Self, BridgeError> {
        let trimmed = access_token.trim();
        if trimmed.is_empty() {
            return Err(BridgeError::Unauthorized {
                message: "缺少有效的 Google Drive 访问令牌，请重新授权。".to_string(),
            });
        }
        Ok(Self {
            client,
            api_base: api_base.trim_end_matches('/').to_string(),
            upload_base: upload_base.trim_end_matches('/').to_string(),
            token: RedactedToken(trimmed.to_string()),
            filename_locks: Mutex::new(HashMap::new()),
        })
    }

    async fn acquire_filename_lock(&self, key: &str) -> Arc<Mutex<Option<String>>> {
        let mut map = self.filename_locks.lock().await;
        map.entry(key.to_string())
            .or_insert_with(|| Arc::new(Mutex::new(None)))
            .clone()
    }

    /// 在用户指定的根同步目录下查找或创建可见子目录 `assets`。
    pub(crate) async fn ensure_assets_folder(
        &self,
        parent_folder_id: &str,
    ) -> Result<String, BridgeError> {
        let parent = parent_folder_id.trim();
        if parent.is_empty() {
            return Err(BridgeError::InvalidArgument {
                message: "未提供有效的 Google Drive 目标同步目录标识。".to_string(),
            });
        }

        let escaped_parent = escape_drive_query_literal(parent);
        let q = format!(
            "'{escaped_parent}' in parents and name = '{ASSETS_FOLDER_NAME}' and mimeType = '{FOLDER_MIME}' and trashed = false"
        );
        let list_url = format!("{}/files", self.api_base);

        let resp = self
            .client
            .get(&list_url)
            .header(AUTHORIZATION, self.token.as_bearer())
            .query(&[
                ("q", q.as_str()),
                ("fields", "files(id,name,mimeType)"),
                ("pageSize", "5"),
                ("supportsAllDrives", "true"),
                ("includeItemsFromAllDrives", "true"),
            ])
            .send()
            .await
            .map_err(|err| BridgeError::Network {
                message: format!("查询 Google Drive assets 子目录失败：{err}"),
            })?;

        if resp.status() == StatusCode::UNAUTHORIZED {
            return Err(BridgeError::Unauthorized {
                message: "Google Drive 访问令牌已失效，请刷新授权后重试。".to_string(),
            });
        }
        if !resp.status().is_success() {
            return Err(BridgeError::Network {
                message: format!(
                    "查询 Google Drive assets 子目录失败（HTTP {}）。",
                    resp.status().as_u16()
                ),
            });
        }

        let body: Value = resp.json().await.map_err(|err| BridgeError::Network {
            message: format!("解析 Google Drive 目录查询响应失败：{err}"),
        })?;
        if let Some(files) = body.get("files").and_then(Value::as_array) {
            for item in files {
                if let Some(id) = item.get("id").and_then(Value::as_str).map(str::trim) {
                    if is_valid_drive_file_id(id) {
                        return Ok(id.to_string());
                    }
                }
            }
        }

        let create_payload = json!({
            "name": ASSETS_FOLDER_NAME,
            "mimeType": FOLDER_MIME,
            "parents": [parent],
        });
        let create_resp = self
            .client
            .post(&list_url)
            .header(AUTHORIZATION, self.token.as_bearer())
            .query(&[("supportsAllDrives", "true"), ("fields", "id,name")])
            .json(&create_payload)
            .send()
            .await
            .map_err(|err| BridgeError::Network {
                message: format!("创建 Google Drive assets 子目录失败：{err}"),
            })?;

        if create_resp.status() == StatusCode::UNAUTHORIZED {
            return Err(BridgeError::Unauthorized {
                message: "Google Drive 访问令牌已失效，请刷新授权后重试。".to_string(),
            });
        }
        if !create_resp.status().is_success() {
            return Err(BridgeError::Network {
                message: format!(
                    "创建 Google Drive assets 子目录失败（HTTP {}）。",
                    create_resp.status().as_u16()
                ),
            });
        }

        let created: Value = create_resp.json().await.map_err(|err| BridgeError::Network {
            message: format!("解析 Google Drive 创建目录响应失败：{err}"),
        })?;
        let created_id = created
            .get("id")
            .and_then(Value::as_str)
            .map(str::trim)
            .unwrap_or("");
        if !is_valid_drive_file_id(created_id) {
            return Err(BridgeError::Network {
                message: "Google Drive 创建 assets 子目录未返回有效的文件标识。".to_string(),
            });
        }

        Ok(created_id.to_string())
    }

    /// 在 `assets` 子目录中按文件名幂等查重；命中即复用 `drive_file_id`，未命中则私有 multipart 上传。
    pub(crate) async fn upload_or_reuse_image(
        &self,
        assets_folder_id: &str,
        filename: &str,
        mime_type: &str,
        sha256: &str,
        bytes: &[u8],
    ) -> Result<String, BridgeError> {
        let lock_arc = self.acquire_filename_lock(filename).await;
        let mut cached = lock_arc.lock().await;
        if let Some(existing_id) = cached.as_ref() {
            return Ok(existing_id.clone());
        }

        if let Some(found_id) = self.find_existing_file(assets_folder_id, filename).await? {
            *cached = Some(found_id.clone());
            return Ok(found_id);
        }

        let uploaded_id = self
            .upload_multipart_private(assets_folder_id, filename, mime_type, sha256, bytes)
            .await?;
        *cached = Some(uploaded_id.clone());
        Ok(uploaded_id)
    }

    async fn find_existing_file(
        &self,
        assets_folder_id: &str,
        filename: &str,
    ) -> Result<Option<String>, BridgeError> {
        let escaped_parent = escape_drive_query_literal(assets_folder_id);
        let escaped_name = escape_drive_query_literal(filename);
        let q = format!(
            "'{escaped_parent}' in parents and name = '{escaped_name}' and trashed = false"
        );
        let list_url = format!("{}/files", self.api_base);

        let resp = self
            .client
            .get(&list_url)
            .header(AUTHORIZATION, self.token.as_bearer())
            .query(&[
                ("q", q.as_str()),
                ("fields", "files(id,name,mimeType)"),
                ("pageSize", "5"),
                ("supportsAllDrives", "true"),
                ("includeItemsFromAllDrives", "true"),
            ])
            .send()
            .await
            .map_err(|err| BridgeError::Network {
                message: format!("查询 Google Drive 同名图片失败：{err}"),
            })?;

        if resp.status() == StatusCode::UNAUTHORIZED {
            return Err(BridgeError::Unauthorized {
                message: "Google Drive 访问令牌已失效，请刷新授权后重试。".to_string(),
            });
        }
        if !resp.status().is_success() {
            return Err(BridgeError::Network {
                message: format!(
                    "查询 Google Drive 同名图片失败（HTTP {}）。",
                    resp.status().as_u16()
                ),
            });
        }

        let body: Value = resp.json().await.map_err(|err| BridgeError::Network {
            message: format!("解析 Google Drive 图片查重响应失败：{err}"),
        })?;
        if let Some(files) = body.get("files").and_then(Value::as_array) {
            for item in files {
                let mime = item.get("mimeType").and_then(Value::as_str).unwrap_or("");
                if mime == FOLDER_MIME {
                    continue;
                }
                if let Some(id) = item.get("id").and_then(Value::as_str).map(str::trim) {
                    if is_valid_drive_file_id(id) {
                        return Ok(Some(id.to_string()));
                    }
                }
            }
        }

        Ok(None)
    }

    async fn upload_multipart_private(
        &self,
        assets_folder_id: &str,
        filename: &str,
        mime_type: &str,
        sha256: &str,
        bytes: &[u8],
    ) -> Result<String, BridgeError> {
        let boundary_suffix = if sha256.len() >= 24 {
            &sha256[..24]
        } else {
            sha256
        };
        let boundary = format!("doc-tor-drive-{boundary_suffix}");
        let metadata_json = serde_json::to_vec(&json!({
            "name": filename,
            "parents": [assets_folder_id],
            "mimeType": mime_type,
        }))
        .map_err(|err| BridgeError::Internal {
            message: format!("序列化图片元数据失败：{err}"),
        })?;

        let mut body = Vec::with_capacity(metadata_json.len() + bytes.len() + 256);
        body.extend_from_slice(
            format!("--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n")
                .as_bytes(),
        );
        body.extend_from_slice(&metadata_json);
        body.extend_from_slice(
            format!("\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n").as_bytes(),
        );
        body.extend_from_slice(bytes);
        body.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());

        let upload_url = format!("{}/files", self.upload_base);
        let content_type_header = format!("multipart/related; boundary={boundary}");

        let resp = self
            .client
            .post(&upload_url)
            .header(AUTHORIZATION, self.token.as_bearer())
            .header(CONTENT_TYPE, content_type_header)
            .query(&[
                ("uploadType", "multipart"),
                ("supportsAllDrives", "true"),
                ("fields", "id,name,mimeType"),
            ])
            .body(body)
            .send()
            .await
            .map_err(|err| BridgeError::Network {
                message: format!("上传图片至 Google Drive 失败：{err}"),
            })?;

        if resp.status() == StatusCode::UNAUTHORIZED {
            return Err(BridgeError::Unauthorized {
                message: "Google Drive 访问令牌已失效，请刷新授权后重试。".to_string(),
            });
        }
        if !resp.status().is_success() {
            return Err(BridgeError::Network {
                message: format!(
                    "上传图片至 Google Drive 失败（HTTP {}）。",
                    resp.status().as_u16()
                ),
            });
        }

        let created: Value = resp.json().await.map_err(|err| BridgeError::Network {
            message: format!("解析 Google Drive 图片上传响应失败：{err}"),
        })?;
        let file_id = created
            .get("id")
            .and_then(Value::as_str)
            .map(str::trim)
            .unwrap_or("");
        if !is_valid_drive_file_id(file_id) {
            return Err(BridgeError::Network {
                message: "Google Drive 图片上传未返回有效的文件标识。".to_string(),
            });
        }

        Ok(file_id.to_string())
    }
}
