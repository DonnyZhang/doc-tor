//! Android 分享意图（`ACTION_VIEW` / `ACTION_SEND`）原子消费模块占位。
//!
//! 具体原生意图桥接由后续 Kotlin 原生桥接助手填入，当前骨架阶段统一返回未实现结构化错误。

use crate::models::{BridgeError, PendingSharePayload};

/// 原子读取并清空原生侧暂存的完整分享意图载荷（占位）。
pub async fn consume_pending_share() -> Result<Option<PendingSharePayload>, BridgeError> {
    Err(BridgeError::not_implemented(
        "consume_pending_share",
        "待阶段 2 原生桥接助手实现 Android Intent 无截断读取与原子清空。",
    ))
}
