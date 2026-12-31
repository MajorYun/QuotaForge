# Windows x64 签名更新候选

基线为 v1.1.0-rc.1 的 7da79bd65d3adc6319388e281de3c7f3fd9b4692。rc.2 仅作候选编号，未发布。旧版没有可信公钥。请等首次正式签名的安装包通过 Windows 验收后再手动安装一次。不要提前清除数据。

## 保留与回滚

完全退出应用，确认 8765 释放。先备份整个 %USERPROFILE%\.quotaforge（如有 QF_DATA_DIR 则用实际目录）、外部工作区和配置，保留原安装包与 SHA256。保留 Windows 凭据和 WebView 数据。正常卸载不要勾选删除数据。覆盖安装沿用原目录。卸载后注册表路径会消失，重装时需重新选择原目录。显示名称统一为 QuotaForge，内部仍使用 com.quotaforge.desktop.v1 和原 QuotaForge 1 注册表键。遇到同名快捷方式指向其他应用时安装中止，保留原文件。

更新时等待活动任务结束。确认后下载并校验，调度器仅在空闲时接受停机，退出后保存 pre-update-*.db 到数据目录。此快照只包含 SQLite。安装失败或重启健康检查失败时先退出，保留失败现场，卸载新版本且保留数据，重装上一个已核验版本，恢复完整备份。单独恢复 SQLite 时移走现有 db、wal 和 shm，再将快照副本恢复为 quotaforge.db。切勿混用新旧 WAL。没有自动回滚。

## 发布门槛

1. 仅在所有者控制的受保护发布环境中保管 Tauri 私钥及密码。构建时给 cargo 提供 QF_UPDATER_PUBLIC_KEY（signer 生成的 .pub 文本），保持相同公钥。普通分支 CI 不取生产私钥。当前候选没有配置生产签名。空公钥和便携包禁用更新。
2. 用锁定依赖构建 sidecar 及 Windows NSIS，运行 scripts/package-windows.py。仅在可信发布步骤用 Tauri CLI signer sign 签最终 QuotaForge_<版本>_x64-setup.exe，使用受保护的 TAURI_SIGNING_PRIVATE_KEY 与 TAURI_SIGNING_PRIVATE_KEY_PASSWORD 环境变量。不得重命名签名文件对应的安装包。运行 python scripts/update-manifest.py 发布说明.txt。latest.json 的 notes 首行为 SHA256，其后是正文。签名保护安装包和文件名，说明本身依赖 GitHub HTTPS。
3. 在隔离 Windows 以专用测试公钥和相同流程验证两个不同版本。通过设置检查、确认下载，验证验签、原位安装、自动重启、健康版本、配置、唯一快捷方式和唯一监听。测试篡改、降级、忙碌和中断。scripts/rc-upgrade.ps1 仅在 GitHub 托管 Windows CI 演练手动覆盖和卸载，不能替代应用内更新验收。Tauri 2.0.2 在 Windows 启动安装器后退出，无法向旧进程报告安装器后续失败。
4. 全部通过才在未占用的 v<版本> 发布独立资产 EXE、.exe.sig、latest.json、SHA256SUMS.txt，回下载并复验。预发布不得标为 latest。稳定通道只使用 GitHub latest，预发布通道取最近一页包含清单的最高版本，包含稳定版。拒绝相同或更低版本。
5. installer.nsi 基于 tauri-cli-v2.13.1 官方模板，保留原键并增加路径保护。升级 CLI 时重新审计模板与 hooks。
