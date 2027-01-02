// 在 Windows 发布构建下隐藏附加控制台窗口。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    doc_tor_lib::run();
}
