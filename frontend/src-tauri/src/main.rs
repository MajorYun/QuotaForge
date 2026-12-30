// Prevents an additional console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // Process-local workaround for the WebView2 GPU crash on affected Windows hosts.
    // Respect explicit browser flags and allow hardware acceleration to be restored.
    #[cfg(target_os = "windows")]
    if std::env::var_os("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS").is_none()
        && std::env::var_os("QF_ENABLE_GPU").is_none()
    {
        std::env::set_var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--disable-gpu");
    }
    quotaforge_desktop_lib::run()
}
