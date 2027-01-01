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

## P0/P1（B7）更新门禁与生命周期实现（2027-01-01）

代码：`backend/app/services/update_gate.py`、`backend/app/services/lifecycle.py`、`backend/app/api/lifecycle.py`、`frontend/src/components/Updates.tsx`、`frontend/src-tauri/src/lib.rs`。测试：`backend/tests/test_update_gate.py`、`tests/test_p01_lifecycle.py`、`frontend/src/components/Updates.test.tsx`、`tests/test_p01_migrations.py`。

- **通道**：固定 `MajorYun/QuotaForge`。`stable` 只读 `releases/latest/download/latest.json`；`preview` 分页读 Releases API（仅跟随同仓库 API 前缀的受信 `Link rel=next`，最多 5 页），过滤 draft、缺 `latest.json` 或缺安装包资产的发布，取最高 SemVer。stable 404 固定提示「当前没有可用的正式版清单」，不会误报最新或自动切到预发布。
- **校验**：SemVer 2.0 解析；禁止降级/同版本、跨仓库 URL、非 `MajorYun/QuotaForge` 下载源；安装包名必须匹配 `QuotaForge_<version>_<arch>-setup.exe` 且签名第 3 行 `trusted comment` 绑定同一文件名；`latest.json` notes 首行 `sha256` 与签名文本都要通过 `validate_offer` / `validate_signature`。
- **能力门禁**：仅 `update_installed=true` + 非空 `updater_public_key` + 受支持架构（`windows-x86_64`/`windows-aarch64`）才允许安装；否则只返回原因和可信 Release 页面（`channel_capability`）。
- **缓存**：`update_cache_v1` 按 `MajorYun/QuotaForge:{channel}:{arch}` 存 ETag/版本/摘要/同步时间；请求带 `If-None-Match`，304 复用缓存；离线或失败标 `stale=true` 并只展示缓存版本，`installAllowed=false`。
- **错误分类**：404 stable → `stable_manifest_missing`；403/429 且 `x-ratelimit-remaining=0` → `rate_limited`（附 `retryAt`/`retryAfter`，优先 `Retry-After` 再 `X-RateLimit-Reset`）；403 → `forbidden`；401 → `unauthorized`；5xx → `server_error`；超时/DNS/TLS/网络分别归类。
- **状态机**：`idle → checking → available|current|error → confirmed → downloading → verified → draining → backed_up → installing → health_check → ready|recovery`；`POST /api/updates/confirm` 需缓存一致、6 小时内有效且能力受支持；`POST /api/updates/verify-install` 安装前二次复核确认 ID、摘要与缓存；`POST /api/updates/backup` 仅 `confirmed` 可进入（`available` → 409 `not_confirmed`，并发 → 409 `update_busy`），冻结调度后 `reserve_update`，失败 `abort_update()` 恢复调度。
- **备份与恢复**：`backend_before_update` 用 SQLite `backup()` 写 `data_dir/backups/pre-update-<tag>.db` + `.json` 清单（实体计数、授权面摘要、账本合计），`quick_check` 通过才落盘；`POST /api/updates/verify-restore` 用 `verify_restore()` 校验 `integrity_check`/`foreign_key_check`/计数；`POST /api/updates/health-check` 返回版本、数据库完整性、项目/团队/任务/授权保留、账本不丢、授权未扩张、单端口。
- **生命周期**：`GET /api/lifecycle/state`；`POST /api/lifecycle/tray`（`hide|restore|probe`，无托盘时 409 `tray_unavailable` 且保持可见）；`POST /api/lifecycle/quit`（`wait|stop|cancel`，活动任务或未决 reservation 未确认时返回 `confirmed:false`，绝不假退出；更新中 409 `update_in_progress`；`cancel` 仅 `draining` 可用）；与更新互斥。
- **桌面行为**：关闭窗口默认退出，可在「设置 → 关于 → 关闭窗口行为」切换为最小化到托盘（仅桌面端显示，仅托盘可用且非 `draining/exited` 时隐藏）；托盘菜单恢复/查看任务/显式退出，tooltip 显示运行/暂停/错误与活动任务数；托盘创建失败仅日志，不隐藏窗口；单实例互斥（Windows `Local\QuotaForge.Desktop.SingleInstance.V1`）二次启动激活已有窗口。
- **验证状态**：后端离线测试、前端 Vitest、Playwright 均已通过；`cargo test --locked --offline` 本机无 cargo 记 `not_run`；真实安装、真实签名与 Windows 真机验收见第 12.2 节，均 `not_run`。
