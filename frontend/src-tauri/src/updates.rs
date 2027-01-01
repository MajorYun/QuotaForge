use super::*;
use base64::Engine;
use sha2::{Digest, Sha256};
use tauri::Emitter;
use tauri_plugin_updater::UpdaterExt;

const KEY: Option<&str> = option_env!("QF_UPDATER_PUBLIC_KEY");
const RELEASES: &str = "https://github.com/MajorYun/QuotaForge/releases";

#[tauri::command]
pub fn update_channel() -> bool {
    cfg!(all(windows, target_arch = "x86_64"))
        && KEY.is_some_and(|key| !key.trim().is_empty())
        && std::env::current_exe().is_ok_and(|exe| {
            exe.with_file_name("uninstall.exe").is_file()
                && exe.file_name() == Some(std::ffi::OsStr::new("quotaforge-desktop.exe"))
        })
}

async fn feed(preview: bool) -> Result<String, String> {
    if !preview {
        return Ok(format!("{RELEASES}/latest/download/latest.json"));
    }
    let releases: Vec<serde_json::Value> = reqwest::Client::new()
        .get("https://api.github.com/repos/MajorYun/QuotaForge/releases")
        .header("User-Agent", "QuotaForge")
        .timeout(Duration::from_secs(20))
        .send()
        .await
        .map_err(err)?
        .error_for_status()
        .map_err(err)?
        .json()
        .await
        .map_err(err)?;
    let version = releases
        .iter()
        .filter(|r| {
            r["draft"] == false
                && r["assets"]
                    .as_array()
                    .is_some_and(|a| a.iter().any(|x| x["name"] == "latest.json"))
        })
        .filter_map(|r| {
            r["tag_name"]
                .as_str()?
                .strip_prefix('v')?
                .parse::<semver::Version>()
                .ok()
        })
        .max()
        .ok_or("未找到签名更新清单")?;
    Ok(format!("{RELEASES}/download/v{version}/latest.json"))
}

fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

#[derive(serde::Serialize, serde::Deserialize, PartialEq)]
pub struct Offer {
    version: String,
    notes: String,
    sha256: String,
}

impl Offer {
    fn validate(&self, url: &str, signature: &str) -> Result<(), String> {
        let name = format!("QuotaForge_{}_x64-setup.exe", self.version);
        if url != format!("{RELEASES}/download/v{}/{name}", self.version)
            || self.sha256.len() != 64
            || !self.sha256.bytes().all(|b| b.is_ascii_hexdigit())
        {
            return Err("更新来源或摘要无效".into());
        }
        // The Tauri signer authenticates the source filename in its trusted comment.
        // Bind version and architecture even if a feed replays an older signed installer.
        let sig = String::from_utf8(
            base64::engine::general_purpose::STANDARD
                .decode(signature)
                .map_err(err)?,
        )
        .map_err(err)?;
        if sig
            .lines()
            .nth(2)
            .and_then(|s| s.split_once("\tfile:"))
            .map(|(_, f)| f)
            != Some(name.as_str())
        {
            return Err("签名文件名不匹配".into());
        }
        Ok(())
    }
}

fn stop_for_update(state: &BackendState) -> Result<(), String> {
    let mut slot = state.sidecar.lock().unwrap();
    let (child, rx) = slot.as_mut().ok_or("内置后端不可用")?;
    child.write(b"update\n").map_err(err)?;
    match rx.recv_timeout(Duration::from_secs(60)) {
        Ok(BackendEvent::Exit(Some(0))) if !port_open() => {
            slot.take();
            Ok(())
        }
        Ok(BackendEvent::Busy) => Err("仍有任务运行，已取消安装，请等待任务结束".into()),
        _ => Err("无法确认后端退出或备份成功，已取消安装，请重启应用".into()),
    }
}

#[tauri::command]
pub async fn check_update(
    app: tauri::AppHandle,
    preview: bool,
    install: Option<Offer>,
) -> Result<Option<Offer>, String> {
    if !update_channel() {
        return Err("当前安装不支持签名更新".into());
    }
    static LOCK: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
    use std::sync::atomic::Ordering::SeqCst;
    if LOCK.swap(true, SeqCst) {
        return Err("正在更新".into());
    }
    struct Guard;
    impl Drop for Guard {
        fn drop(&mut self) {
            LOCK.store(false, SeqCst);
        }
    }
    let _guard = Guard;
    let updater = app
        .updater_builder()
        .pubkey(KEY.unwrap().trim())
        .endpoints(vec![Url::parse(&feed(preview).await?).map_err(err)?])
        .map_err(err)?
        .version_comparator(move |current, release| {
            release.version.build.is_empty()
                && release.version > current
                && (preview || release.version.pre.is_empty())
        })
        .timeout(Duration::from_secs(120))
        .build()
        .map_err(err)?;
    let Some(update) = updater.check().await.map_err(err)? else {
        return Ok(None);
    };
    let (digest, notes) = update
        .body
        .as_deref()
        .unwrap_or_default()
        .split_once('\n')
        .ok_or("清单缺少摘要")?;
    let offer = Offer {
        version: update.version.clone(),
        notes: notes.into(),
        sha256: digest.into(),
    };
    offer.validate(update.download_url.as_str(), &update.signature)?;
    if let Some(expected) = install {
        if expected != offer {
            return Err("更新内容已变化，请重新检查".into());
        }
        let mut count = 0;
        let bytes = update
            .download(
                |n, total| {
                    count += n;
                    let _ = app.emit(
                        "qf-update",
                        format!(
                            "正在下载 {} / {} KB",
                            count / 1024,
                            total.unwrap_or_default() / 1024
                        ),
                    );
                },
                || {
                    let _ = app.emit("qf-update", "正在验证签名和摘要…");
                },
            )
            .await
            .map_err(err)?;
        if format!("{:x}", Sha256::digest(&bytes)) != offer.sha256 {
            return Err("更新摘要不匹配".into());
        }
        let _ = app.emit("qf-update", "正在检查任务、备份数据库并安装…");
        let handle = app.clone();
        tauri::async_runtime::spawn_blocking(move || {
            stop_for_update(&handle.state::<BackendState>())
        })
        .await
        .map_err(err)??;
        if let Err(e) = update.install(bytes) {
            start_sidecar_backend(&app, &app.state::<BackendState>())?;
            return Err(err(e));
        }
    }
    Ok(Some(offer))
}

pub async fn healthy() -> bool {
    let Ok(client) = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(8))
        .build()
    else {
        return false;
    };
    let Ok(response) = client.get("http://127.0.0.1:8765/api/health").send().await else {
        return false;
    };
    response.status().is_success()
        && response.json::<serde_json::Value>().await.is_ok_and(|v| {
            v["name"] == "QuotaForge"
                && v["status"] == "ok"
                && v["version"] == env!("CARGO_PKG_VERSION")
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn signature_for(file: &str) -> String {
        let raw = format!(
            "untrusted comment: signature from tauri secret key\nRWTESTBASE64\ntrusted comment: timestamp:1700000000\tfile:{file}\nbytes\n"
        );
        base64::engine::general_purpose::STANDARD.encode(raw)
    }

    #[test]
    fn offer_validation_binds_source_url_digest_and_signed_filename() {
        let offer = Offer {
            version: "1.2.0".into(),
            notes: "notes".into(),
            sha256: "a".repeat(64),
        };
        let name = "QuotaForge_1.2.0_x64-setup.exe";
        let url = format!("{RELEASES}/download/v1.2.0/{name}");
        let sig = signature_for(name);
        assert!(offer.validate(&url, &sig).is_ok());
        // A validly signed installer for another version cannot be replayed for this offer.
        let other = signature_for("QuotaForge_1.1.0_x64-setup.exe");
        assert!(offer.validate(&url, &other).is_err());
        // Foreign hosts / mirrors are rejected.
        assert!(offer
            .validate("https://evil.example/download/v1.2.0/QuotaForge_1.2.0_x64-setup.exe", &sig)
            .is_err());
        // Malformed digest is rejected.
        let bad = Offer {
            version: "1.2.0".into(),
            notes: "notes".into(),
            sha256: "not-a-digest".into(),
        };
        assert!(bad.validate(&url, &sig).is_err());
    }

    #[test]
    fn feed_urls_are_pinned_to_the_canonical_repository() {
        assert_eq!(RELEASES, "https://github.com/MajorYun/QuotaForge/releases");
        let stable = tauri::async_runtime::block_on(feed(false)).unwrap();
        assert_eq!(stable, format!("{RELEASES}/latest/download/latest.json"));
    }
}
