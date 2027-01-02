pub mod capture;
pub mod commands;
pub mod models;
pub mod oauth;
pub mod share;

/// 构建并运行 Doc-Tor Tauri v2 应用实例（同时兼容桌面端与 Android 移动端入口）。
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(oauth::init_plugin())
        .invoke_handler(tauri::generate_handler![
            commands::oauth_sign_in_google,
            commands::oauth_get_valid_access_token,
            commands::oauth_sign_out_google,
            commands::consume_pending_share,
            commands::capture_and_sync_shared_content,
            commands::open_capture_webview,
        ])
        .run(tauri::generate_context!())
        .expect("启动 Doc-Tor Tauri 应用失败");
}
