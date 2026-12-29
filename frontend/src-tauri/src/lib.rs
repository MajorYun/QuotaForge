use std::fs::OpenOptions;
use std::io::Write;
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::{Manager, RunEvent, Url};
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

#[derive(Default)]
struct BackendState {
    sidecar: Mutex<Option<CommandChild>>,
    dev_process: Mutex<Option<Child>>,
    #[cfg(target_os = "windows")]
    job: Mutex<Option<winjob::Job>>,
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
        .env("QF_HOST", BACKEND_HOST)
        .env("QF_PORT", BACKEND_PORT.to_string());
    if let Some(dist) = frontend_dist_dir(app) {
        sidecar = sidecar.env("QF_FRONTEND_DIST", &dist);
        log_line(app, &format!("using frontend dist {}", dist.display()));
    } else {
        log_line(app, "no bundled frontend-dist directory was found next to the executable");
    }
    let (mut rx, child) = sidecar.spawn().map_err(|e| format!("启动内置后端失败：{e}"))?;
    let log_file = log_path(app);
    let pid = child.pid();
    log_line(app, &format!("sidecar spawned (pid={pid})"));
    #[cfg(target_os = "windows")]
    {
        match winjob::Job::new() {
            Some(job) => {
                let assigned = job.assign_pid(pid);
                log_line(app, &format!("sidecar assigned to job object: {assigned}"));
                state.job.lock().unwrap().replace(job);
            }
            None => log_line(app, "could not create job object for sidecar; falling back to taskkill"),
        }
    }
    tauri::async_runtime::spawn(async move {
        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stdout(line) | CommandEvent::Stderr(line) => {
                    append_log(&log_file, &format!("[backend] {}\n", String::from_utf8_lossy(&line)));
                }
                CommandEvent::Error(err) => {
                    append_log(&log_file, &format!("[backend] error: {err}\n"));
                }
                CommandEvent::Terminated(payload) => {
                    append_log(&log_file, &format!("[backend] exited: {:?}\n", payload.code));
                }
                _ => {}
            }
        }
    });
    state.sidecar.lock().unwrap().replace(child);
    Ok(())
}

fn shutdown_backend(app: &tauri::AppHandle, state: &BackendState) {
    if let Some(child) = state.sidecar.lock().unwrap().take() {
        log_line(app, "stopping bundled backend");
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
            let _ = child.kill();
            // Safety net for the rare case where the bootloader spawned its child before job
            // assignment completed: sweep any remaining sidecar process with the same image name.
            // This branch only runs when this app instance actually started the sidecar itself.
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            let _ = Command::new("taskkill")
                .args(["/IM", "quotaforge-backend.exe", "/T", "/F"])
                .creation_flags(CREATE_NO_WINDOW)
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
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

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(BackendState::default())
        .invoke_handler(tauri::generate_handler![reveal_path])
        .setup(|app| {
            let handle = app.handle().clone();
            let state = app.state::<BackendState>();

            // Reuse a backend the user is already running on the loopback port; otherwise start one.
            let already_running = port_open();
            log_line(&handle, &format!("setup: backend port open before start = {already_running}"));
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
                }
            }

            let ready = wait_for_backend(Duration::from_secs(45));
            log_line(&handle, &format!("setup: backend ready = {ready}"));
            if let Some(mut window) = app.get_webview_window("main") {
                if !cfg!(debug_assertions) {
                    // Production loads the SPA from the loopback backend so API + WebSocket are same-origin.
                    if ready {
                        let url = format!("http://{BACKEND_HOST}:{BACKEND_PORT}/");
                        if let Ok(parsed) = Url::parse(&url) {
                            match window.navigate(parsed) {
                                Ok(_) => log_line(&handle, "window navigated to loopback SPA"),
                                Err(err) => log_line(&handle, &format!("window navigate failed: {err}")),
                            }
                        }
                    }
                }
                let _ = window.show();
            }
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
