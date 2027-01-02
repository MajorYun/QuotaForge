use std::fs::OpenOptions;
use std::io::Write;
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::{Emitter, Manager, RunEvent, Url};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

const BACKEND_HOST: &str = "127.0.0.1";
const BACKEND_PORT: u16 = 8765;

/// Windows Job Object with KILL_ON_JOB_CLOSE semantics. PyInstaller `--onefile` runs a bootloader
/// which spawns the real Python server as a grandchild; killing only the direct child leaves the
/// server alive and holding the port. Assigning the sidecar to a job lets us terminate the whole
/// tree deterministically when the desktop process exits.
#[cfg(target_os = "windows")]
mod winjob {
    use std::ffi::c_void;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE};

    pub struct Job {
        handle: HANDLE,
    }

    // A job handle is a kernel object handle and may be used from any thread.
    unsafe impl Send for Job {}
    unsafe impl Sync for Job {}

    impl Job {
        pub fn new() -> Option<Job> {
            unsafe {
                let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if handle.is_null() {
                    return None;
                }
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let ok = SetInformationJobObject(
                    handle,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const c_void,
                    std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                );
                if ok == 0 {
                    CloseHandle(handle);
                    None
                } else {
                    Some(Job { handle })
                }
            }
        }

        pub fn assign_pid(&self, pid: u32) -> bool {
            unsafe {
                let process = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid);
                if process.is_null() {
                    return false;
                }
                let ok = AssignProcessToJobObject(self.handle, process);
                CloseHandle(process);
                ok != 0
            }
        }

        pub fn terminate(&self) {
            unsafe {
                TerminateJobObject(self.handle, 1);
            }
        }
    }

    impl Drop for Job {
        fn drop(&mut self) {
            unsafe {
                CloseHandle(self.handle);
            }
        }
    }
}

#[cfg(target_os = "windows")]
mod single_instance {
    use super::*;
    use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, ERROR_ALREADY_EXISTS};
    use windows_sys::Win32::System::Threading::CreateMutexW;

    pub struct InstanceGuard(usize);

    impl InstanceGuard {
        pub fn acquire() -> Option<Self> {
            unsafe {
                let name: Vec<u16> = "Local\\QuotaForge.Desktop.SingleInstance.V1"
                    .encode_utf16()
                    .chain(std::iter::once(0))
                    .collect();
                let handle = CreateMutexW(std::ptr::null(), 0, name.as_ptr());
                if handle.is_null() {
                    // Cannot create the mutex (very unusual): continue and let the port check guard.
                    return Some(Self(0));
                }
                if GetLastError() == ERROR_ALREADY_EXISTS {
                    CloseHandle(handle);
                    None
                } else {
                    Some(Self(handle as usize))
                }
            }
        }
    }

    impl Drop for InstanceGuard {
        fn drop(&mut self) {
            if self.0 != 0 {
                unsafe {
                    CloseHandle(self.0 as _);
                }
            }
        }
    }

    #[link(name = "user32")]
    extern "system" {
        fn FindWindowW(class: *const u16, title: *const u16) -> *mut std::ffi::c_void;
        fn ShowWindow(hwnd: *mut std::ffi::c_void, cmd: i32) -> i32;
        fn SetForegroundWindow(hwnd: *mut std::ffi::c_void) -> i32;
    }

    /// Bring the already running main window to the foreground (second launch activates it).
    pub fn activate_existing() {
        const SW_RESTORE: i32 = 9;
        let title: Vec<u16> = "QuotaForge".encode_utf16().chain(std::iter::once(0)).collect();
        unsafe {
            let hwnd = FindWindowW(std::ptr::null(), title.as_ptr());
            if !hwnd.is_null() {
                ShowWindow(hwnd, SW_RESTORE);
                SetForegroundWindow(hwnd);
            }
        }
    }
}

fn show_main_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

const LIFECYCLE_URL: &str = "http://127.0.0.1:8765/api/lifecycle";

async fn lifecycle_get(session: &str) -> Option<serde_json::Value> {
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(2))
        .build()
        .ok()?;
    let mut request = client.get(format!("{LIFECYCLE_URL}/state"));
    if !session.is_empty() {
        request = request.header("x-qf-desktop", session);
    }
    let response = request.send().await.ok()?;
    if !response.status().is_success() {
        return None;
    }
    response.json::<serde_json::Value>().await.ok()
}

async fn lifecycle_post(session: &str, path: &str, body: serde_json::Value) -> Option<serde_json::Value> {
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10))
        .build()
        .ok()?;
    let mut request = client.post(format!("{LIFECYCLE_URL}/{path}")).json(&body);
    if !session.is_empty() {
        request = request.header("x-qf-desktop", session);
    }
    let response = request.send().await.ok()?;
    response.json::<serde_json::Value>().await.ok()
}

#[derive(Clone)]
struct UiSnapshot {
    close_behavior: String,
    tray_available: bool,
    phase: String,
    tray_label: String,
}

impl Default for UiSnapshot {
    fn default() -> Self {
        // Default behavior stays "exit on close"; hiding to tray requires an explicit user choice.
        Self { close_behavior: "exit".into(), tray_available: false, phase: "visible".into(), tray_label: "空闲".into() }
    }
}

enum BackendEvent { Busy, Exit(Option<i32>) }

#[derive(Default)]
struct BackendState {
    session: Mutex<String>,
    sidecar: Mutex<Option<(CommandChild, mpsc::Receiver<BackendEvent>)>>,
    dev_process: Mutex<Option<Child>>,
    ui: Mutex<UiSnapshot>,
    #[cfg(target_os = "windows")]
    job: Mutex<Option<winjob::Job>>,
    #[cfg(target_os = "windows")]
    instance: Mutex<Option<single_instance::InstanceGuard>>,
}

fn log_path(_app: &tauri::AppHandle) -> Option<PathBuf> {
    // Keep diagnostics in a predictable, always-writable location on every Windows account.
    let dir = std::env::temp_dir().join("QuotaForge");
    std::fs::create_dir_all(&dir).ok()?;
    Some(dir.join("desktop.log"))
}

fn log_line(app: &tauri::AppHandle, message: &str) {
    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let line = format!("[{ts}] {message}\n");
    eprintln!("[quotaforge-desktop] {message}");
    if let Some(path) = log_path(app) {
        if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
            let _ = file.write_all(line.as_bytes());
        }
    }
}

fn append_log(path: &Option<PathBuf>, message: &str) {
    if let Some(path) = path {
        if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
            let _ = file.write_all(message.as_bytes());
        }
    }
}

fn port_open() -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], BACKEND_PORT));
    TcpStream::connect_timeout(&addr, Duration::from_millis(280)).is_ok()
}

fn wait_for_backend(timeout: Duration) -> bool {
    let started = Instant::now();
    while started.elapsed() < timeout {
        if port_open() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(160));
    }
    port_open()
}

fn frontend_dist_dir(app: &tauri::AppHandle) -> Option<PathBuf> {
    if let Ok(resource_dir) = app.path().resource_dir() {
        let bundled = resource_dir.join("frontend-dist");
        if bundled.join("index.html").is_file() {
            return Some(bundled);
        }
        log_line(
            app,
            &format!(
                "frontend-dist not found at {} (resource_dir={})",
                bundled.display(),
                resource_dir.display()
            ),
        );
    }
    None
}

fn start_dev_backend(app: &tauri::AppHandle, state: &BackendState) -> Result<(), String> {
    // frontend/src-tauri -> repository root
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo_root = manifest_dir
        .parent()
        .and_then(|p| p.parent())
        .ok_or_else(|| "无法定位仓库根目录".to_string())?
        .to_path_buf();
    let python = repo_root.join(".venv").join("Scripts").join("python.exe");
    let backend_dir = repo_root.join("backend");
    if !python.is_file() {
        return Err(format!("未找到本地后端解释器：{}", python.display()));
    }
    let mut command = Command::new(&python);
    command
        .args(["-m", "uvicorn", "app.main:app", "--host", BACKEND_HOST, "--port", "8765", "--log-level", "warning"])
        .current_dir(&backend_dir)
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    if let Some(dist) = frontend_dist_dir(app) {
        command.env("QF_FRONTEND_DIST", dist);
    }
    let child = command.spawn().map_err(|e| format!("启动本地后端失败：{e}"))?;
    log_line(app, &format!("dev backend spawned (pid={})", child.id()));
    state.dev_process.lock().unwrap().replace(child);
    Ok(())
}

fn start_sidecar_backend(app: &tauri::AppHandle, state: &BackendState) -> Result<(), String> {
    log_line(
        app,
        &format!("starting sidecar; current_exe={:?}", std::env::current_exe()),
    );
    let mut sidecar = app
        .shell()
        .sidecar("quotaforge-backend")
        .map_err(|e| format!("无法定位内置后端：{e}"))?
        .args(["--desktop"])
        .env("QF_HOST", BACKEND_HOST)
        .env("QF_PORT", BACKEND_PORT.to_string())
        // The packaged shell is authoritative; do not rely on the user's environment.
        .env("QF_UPDATE_INSTALLED", if updates::update_channel() { "1" } else { "0" })
        .env("QF_UPDATER_PUBLIC_KEY", option_env!("QF_UPDATER_PUBLIC_KEY").unwrap_or(""));
    if let Some(dist) = frontend_dist_dir(app) {
        sidecar = sidecar.env("QF_FRONTEND_DIST", &dist);
        log_line(app, &format!("using frontend dist {}", dist.display()));
    } else {
        log_line(app, "no bundled frontend-dist directory was found next to the executable");
    }
    let (mut rx, mut child) = sidecar.spawn().map_err(|e| format!("启动内置后端失败：{e}"))?;
    let log_file = log_path(app);
    let secret = format!("{}{}", uuid::Uuid::new_v4().simple(), uuid::Uuid::new_v4().simple());
    child.write(format!("{secret}\n").as_bytes()).map_err(|e| e.to_string())?;
    *state.session.lock().unwrap() = secret;
    let pid = child.pid();
    log_line(app, &format!("sidecar spawned (pid={pid})"));
    #[cfg(target_os = "windows")]
    {
        match winjob::Job::new() {
            Some(job) => {
                let assigned = job.assign_pid(pid);
                log_line(app, &format!("sidecar assigned to job object: {assigned}"));
                if assigned {
                    state.job.lock().unwrap().replace(job);
                }
            }
            None => log_line(app, "could not create job object for sidecar; falling back to taskkill"),
        }
    }
    let (ready_tx, ready_rx) = mpsc::channel();
    let (exit_tx, exit_rx) = mpsc::channel();
    tauri::async_runtime::spawn(async move {
        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stdout(line) if String::from_utf8_lossy(&line).trim() == "QF_SIDECAR_READY" => {
                    let _ = ready_tx.send(());
                }
                CommandEvent::Stdout(line) if String::from_utf8_lossy(&line).trim() == "QF_UPDATE_BUSY" => {
                    let _ = exit_tx.send(BackendEvent::Busy);
                }
                CommandEvent::Stdout(line) | CommandEvent::Stderr(line) => {
                    append_log(&log_file, &format!("[backend] {}\n", String::from_utf8_lossy(&line)));
                }
                CommandEvent::Error(err) => {
                    append_log(&log_file, &format!("[backend] error: {err}\n"));
                }
                CommandEvent::Terminated(payload) => {
                    let _ = exit_tx.send(BackendEvent::Exit(payload.code));
                    append_log(&log_file, &format!("[backend] exited: {:?}\n", payload.code));
                }
                _ => {}
            }
        }
    });
    state.sidecar.lock().unwrap().replace((child, exit_rx));
    ready_rx.recv_timeout(Duration::from_secs(45)).map_err(|_| "内置后端未确认启动".into())
}

fn shutdown_backend(app: &tauri::AppHandle, state: &BackendState) {
    if let Some((mut child, exit_rx)) = state.sidecar.lock().unwrap().take() {
        log_line(app, "stopping bundled backend");
        if child.write(b"shutdown\n").is_ok()
            && matches!(exit_rx.recv_timeout(Duration::from_secs(7)), Ok(BackendEvent::Exit(Some(0))))
        {
            log_line(app, "sidecar graceful shutdown");
            return;
        }
        #[cfg(target_os = "windows")]
        {
            // Primary path: terminate every process in the job (bootloader + extracted Python server).
            let killed_job = match state.job.lock().unwrap().take() {
                Some(job) => {
                    job.terminate();
                    true
                }
                None => false,
            };
            log_line(app, &format!("sidecar job terminated: {killed_job}"));
            if !killed_job {
                use std::os::windows::process::CommandExt;
                let _ = Command::new("taskkill")
                    .args(["/PID", &child.pid().to_string(), "/T", "/F"])
                    .creation_flags(0x0800_0000)
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
                let _ = child.kill();
            }
        }
        #[cfg(not(target_os = "windows"))]
        {
            let _ = child.kill();
        }
    }
    if let Some(mut child) = state.dev_process.lock().unwrap().take() {
        log_line(app, "stopping dev backend");
        let _ = child.kill();
        let _ = child.wait();
    }
}

#[tauri::command]
fn reveal_path(path: String) -> Result<(), String> {
    let target = Path::new(&path);
    if !target.exists() {
        return Err(format!("路径不存在：{path}"));
    }
    // For files, open the containing folder; for folders, open the folder itself.
    let directory = if target.is_dir() {
        target.to_path_buf()
    } else {
        target
            .parent()
            .map(|p| p.to_path_buf())
            .ok_or_else(|| "无法确定所在目录".to_string())?
    };
    #[cfg(target_os = "windows")]
    {
        Command::new("explorer")
            .arg(&directory)
            .spawn()
            .map_err(|e| format!("无法打开资源管理器：{e}"))?;
        Ok(())
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open")
            .arg(&directory)
            .spawn()
            .map_err(|e| format!("无法打开 Finder：{e}"))?;
        Ok(())
    }
    #[cfg(all(not(target_os = "windows"), not(target_os = "macos")))]
    {
        Command::new("xdg-open")
            .arg(&directory)
            .spawn()
            .map_err(|e| format!("无法打开文件管理器：{e}"))?;
        Ok(())
    }
}

#[tauri::command]
fn startup_enabled(enabled: Option<bool>) -> Result<bool, String> {
    #[cfg(windows)]
    {
        use winreg::{enums::*, RegKey};
        let key = RegKey::predef(HKEY_CURRENT_USER)
            .open_subkey_with_flags(r"Software\Microsoft\Windows\CurrentVersion\Run", KEY_READ | KEY_SET_VALUE)
            .map_err(|e| e.to_string())?;
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let command = format!("\"{}\"", exe.display());
        let current: String = key.get_value("QuotaForge").unwrap_or_default();
        match enabled {
            Some(true) if !current.is_empty() && current != command => return Err("已有其他 QuotaForge 启动项".into()),
            Some(true) => key.set_value("QuotaForge", &command).map_err(|e| e.to_string())?,
            Some(false) if current == command => key.delete_value("QuotaForge").map_err(|e| e.to_string())?,
            _ => return Ok(current == command),
        }
        Ok(enabled == Some(true))
    }
    #[cfg(not(windows))]
    Err("仅支持 Windows".into())
}

fn spawn_lifecycle_poll(app: tauri::AppHandle) {
    std::thread::spawn(move || loop {
        let session = {
            let state = app.state::<BackendState>();
            state.session.lock().map(|s| s.clone()).unwrap_or_default()
        };
        if let Some(value) = tauri::async_runtime::block_on(lifecycle_get(&session)) {
            let behavior = value["closeBehavior"].as_str().unwrap_or("exit").to_string();
            let phase = value["phase"].as_str().unwrap_or("visible").to_string();
            let label = value["trayLabel"].as_str().unwrap_or("空闲").to_string();
            let active = value["activeTaskIds"].as_array().map(|a| a.len()).unwrap_or(0);
            let tooltip = format!("QuotaForge · {label}（活动任务 {active}）");
            {
                let state = app.state::<BackendState>();
                // Bind the guard before matching: `if let` keeps scrutinee temporaries alive
                // until the end of the block, which would outlive `state` (E0597).
                let locked = state.ui.lock();
                if let Ok(mut ui) = locked {
                    ui.close_behavior = behavior;
                    ui.phase = phase.clone();
                    ui.tray_label = label;
                }
            }
            if let Some(tray) = app.tray_by_id("main-tray") {
                let _ = tray.set_tooltip(Some(tooltip.as_str()));
            }
            if phase == "exited" {
                app.exit(0);
                break;
            }
        }
        std::thread::sleep(Duration::from_secs(2));
    });
}

mod updates;
use updates::*;

pub fn run() {
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init());
    let builder = if update_channel() {
        builder.plugin(tauri_plugin_updater::Builder::new().build())
    } else {
        builder
    };
    let app = builder
        .manage(BackendState::default())
        .invoke_handler(tauri::generate_handler![reveal_path, startup_enabled, updates::update_channel, updates::check_update])
        .setup(|app| {
            let handle = app.handle().clone();
            #[cfg(target_os = "windows")]
            {
                let state = app.state::<BackendState>();
                match single_instance::InstanceGuard::acquire() {
                    Some(guard) => {
                        *state.instance.lock().unwrap() = Some(guard);
                    }
                    None => {
                        single_instance::activate_existing();
                        return Err("QuotaForge 已在运行，已激活现有窗口".into());
                    }
                }
            }
            if let Some(icon) = app.default_window_icon() {
                use tauri::menu::{Menu, MenuItem};
                use tauri::tray::{MouseButton, MouseButtonState, TrayIconEvent};
                let restore_item = MenuItem::with_id(app, "qf-restore", "恢复窗口", true, None::<&str>)?;
                let tasks_item = MenuItem::with_id(app, "qf-tasks", "查看任务", true, None::<&str>)?;
                let quit_item = MenuItem::with_id(app, "qf-quit", "显式退出", true, None::<&str>)?;
                let menu = Menu::with_items(app, &[&restore_item, &tasks_item, &quit_item])?;
                let built = tauri::tray::TrayIconBuilder::with_id("main-tray")
                    .icon(icon.clone())
                    .tooltip("QuotaForge · 空闲")
                    .menu(&menu)
                    // Tauri 2.1.1 API name; false keeps left-click for our restore handler.
                    .menu_on_left_click(false)
                    .on_menu_event(|app_handle, event| match event.id().as_ref() {
                        "qf-restore" => {
                            show_main_window(app_handle);
                            let state = app_handle.state::<BackendState>();
                            let session = state.session.lock().unwrap().clone();
                            tauri::async_runtime::spawn(async move {
                                let _ = lifecycle_post(&session, "tray", serde_json::json!({"action": "restore", "trayAvailable": true})).await;
                            });
                        }
                        "qf-tasks" => {
                            show_main_window(app_handle);
                            if let Some(window) = app_handle.get_webview_window("main") {
                                let _ = window.eval("window.location.assign('/tasks')");
                            }
                            let state = app_handle.state::<BackendState>();
                            let session = state.session.lock().unwrap().clone();
                            tauri::async_runtime::spawn(async move {
                                let _ = lifecycle_post(&session, "tray", serde_json::json!({"action": "restore", "trayAvailable": true})).await;
                            });
                        }
                        "qf-quit" => {
                            let app_handle = app_handle.clone();
                            let state = app_handle.state::<BackendState>();
                            let session = state.session.lock().unwrap().clone();
                            tauri::async_runtime::spawn(async move {
                                let result = lifecycle_post(
                                    &session,
                                    "quit",
                                    serde_json::json!({"mode": "stop", "waitSeconds": 5}),
                                )
                                .await;
                                let confirmed = result
                                    .as_ref()
                                    .and_then(|v| v.get("confirmed"))
                                    .and_then(|v| v.as_bool())
                                    .unwrap_or(false);
                                if confirmed {
                                    app_handle.exit(0);
                                } else {
                                    show_main_window(&app_handle);
                                    let message = result
                                        .as_ref()
                                        .and_then(|v| v.get("message"))
                                        .and_then(|v| v.as_str())
                                        .unwrap_or("无法确认安全退出：后端未响应，请检查后重试")
                                        .to_string();
                                    let _ = app_handle.emit("qf-lifecycle-notice", message);
                                }
                            });
                        }
                        _ => {}
                    })
                    .on_tray_icon_event(|tray, event| {
                        if let TrayIconEvent::Click {
                            button: MouseButton::Left, button_state: MouseButtonState::Up, ..
                        } = event {
                            let app_handle = tray.app_handle();
                            show_main_window(app_handle);
                            let state = app_handle.state::<BackendState>();
                            let session = state.session.lock().unwrap().clone();
                            tauri::async_runtime::spawn(async move {
                                let _ = lifecycle_post(&session, "tray", serde_json::json!({"action": "restore", "trayAvailable": true})).await;
                            });
                        }
                    })
                    .build(app);
                match built {
                    Ok(_) => {
                        app.state::<BackendState>().ui.lock().unwrap().tray_available = true;
                    }
                    Err(err) => {
                        // Tray creation failed: never hide the window to an unrecoverable state.
                        log_line(&handle, &format!("tray creation failed: {err}"));
                    }
                }
            }
            let state = app.state::<BackendState>();

            // Only development builds may reuse a separately launched backend.
            let already_running = port_open();
            log_line(&handle, &format!("setup: backend port open before start = {already_running}"));
            if already_running && !cfg!(debug_assertions) {
                return Err("端口 8765 已占用，请关闭其他实例后重试".into());
            }
            if !already_running {
                let result = if cfg!(debug_assertions) {
                    start_dev_backend(&handle, &state).or_else(|err| {
                        log_line(&handle, &format!("dev backend failed ({err}), falling back to sidecar"));
                        start_sidecar_backend(&handle, &state)
                    })
                } else {
                    start_sidecar_backend(&handle, &state)
                };
                if let Err(err) = result {
                    log_line(&handle, &format!("backend start error: {err}"));
                    shutdown_backend(&handle, &state);
                    return Err(err.into());
                }
            }

            let ready = wait_for_backend(Duration::from_secs(45));
            log_line(&handle, &format!("setup: backend ready = {ready}"));
            if !cfg!(debug_assertions) && (!ready || !tauri::async_runtime::block_on(updates::healthy())) {
                shutdown_backend(&handle, &state);
                return Err("QuotaForge 后端健康检查失败，请确认前后端版本一致".into());
            }
            if let Some(mut window) = app.get_webview_window("main") {
                if !cfg!(debug_assertions) {
                    // Production loads the SPA from the loopback backend so API + WebSocket are same-origin.
                    if ready {
                        let url = format!("http://{BACKEND_HOST}:{BACKEND_PORT}/?boot={}#qf={}", uuid::Uuid::new_v4().simple(), state.session.lock().unwrap());
                        if let Ok(parsed) = Url::parse(&url) {
                            match window.navigate(parsed) {
                                Ok(_) => log_line(&handle, "window navigated to loopback SPA"),
                                Err(err) => log_line(&handle, &format!("window navigate failed: {err}")),
                            }
                        }
                    }
                }
                let _ = window.show();
                let close_handle = app.handle().clone();
                window.on_window_event(move |event| {
                    if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                        let state = close_handle.state::<BackendState>();
                        let (behavior, available, phase) = {
                            let ui = state.ui.lock().unwrap();
                            (ui.close_behavior.clone(), ui.tray_available, ui.phase.clone())
                        };
                        // Hide to tray only when the user explicitly enabled it, the tray exists,
                        // and no quit/update drain is in progress. Otherwise close exits normally.
                        if behavior == "tray" && available && phase != "draining" && phase != "exited" {
                            api.prevent_close();
                            if let Some(win) = close_handle.get_webview_window("main") {
                                let _ = win.hide();
                            }
                            let session = state.session.lock().unwrap().clone();
                            let handle = close_handle.clone();
                            tauri::async_runtime::spawn(async move {
                                let result = lifecycle_post(
                                    &session,
                                    "tray",
                                    serde_json::json!({"action": "hide", "trayAvailable": true}),
                                )
                                .await;
                                if result.is_none() {
                                    // Backend unreachable: bring the window back instead of hiding.
                                    show_main_window(&handle);
                                } else {
                                    let state = handle.state::<BackendState>();
                                    // Same E0597 guard: bind the lock result before `if let`.
                                    let locked = state.ui.lock();
                                    if let Ok(mut ui) = locked {
                                        ui.phase = "tray".into();
                                    }
                                }
                                let _ = handle.emit("qf-lifecycle", "tray");
                            });
                        }
                    }
                });
            }
            spawn_lifecycle_poll(handle.clone());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building QuotaForge desktop shell");

    app.run(|app_handle, event| match event {
        RunEvent::ExitRequested { .. } | RunEvent::Exit => {
            let state = app_handle.state::<BackendState>();
            shutdown_backend(app_handle, &state);
        }
        _ => {}
    });
}
