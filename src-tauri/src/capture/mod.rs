//! 双源统一端侧采集与 Google Drive 图片转存引擎模块占位。
//!
//! 具体微信公众号 HTML、X JSON / DOM 抓取及 `assets/` 图片幂等直传由后续采集引擎助手填入，
//! 当前骨架阶段统一返回未实现结构化错误。

use crate::models::{BridgeError, CaptureAndSyncRequest, CaptureAndSyncResult};

/// 执行双源内容采集、正文图片转存并组装后端统一打包请求体（占位）。
pub async fn capture_and_sync_shared_content(
    _request: CaptureAndSyncRequest,
) -> Result<CaptureAndSyncResult, BridgeError> {
    Err(BridgeError::not_implemented(
        "capture_and_sync_shared_content",
        "待阶段 2 Rust 采集引擎助手实现双源抓取、图片并发转存与载荷组装。",
    ))
}
