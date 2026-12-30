# Windows 验收记录

2026-12-30，分支 fix/windows-acceptance，基线 5df019a，版本 0.5.0 x64。下方桌面验收对应首轮构建。此前 PROJECT-STATUS.md 记录的是另一个分支的历史快照。

## 权限边界

- 引擎在执行、提交、验证及合并阶段校验专家归属、写工具、edit_files、allowed_paths 与命令授权。合并前检查实际提交涉及的路径。验证命令需要 run_commands 权限，只有 run_tests 工具时限定测试命令形式。工作树用于隔离变更，无法限制受信任脚本进程的全部系统访问。
- 通过 skill:<key> 绑定专家。加载 SKILL.md 前核对项目、专家、来源和所需权限，附件脚本不自动运行。手动任务支持同项目依赖。协作台可选择等待关联任务。
- 任务工具桥在调用时复查运行状态、角色、工具、来源和审批。审批示例为 tool.run、mcp:demo:echo、task:42。优先选择单任务范围。只记录调用结果等审计元数据。来源隔离后，已启动的桥也会拒绝后续调用。
- HTTP 和 WebSocket 对浏览器 Origin 精确匹配。开发端口通过 QF_CORS_ORIGINS 配置。仅限本机可信单用户环境，本机进程可不带 Origin。
- 远程 ZIP 校验 SHA-256。固定 QF_EXTENSION_PUBLIC_KEY 后强制 Ed25519 验签。本次用测试密钥和模拟下载验证篡改拒绝。Windows 程序本身未签名。

## 平台与连接器

Codex 0.180.0-alpha.5.1 与 CodeBuddy 2.192.0 使用本机登录态，在临时空目录验证短任务、会话续接和取消。Codex 返回两个额度窗口。WorkBuddy 未提供可核验的余额。交互登录使用完整 CodeBuddy CLI，WorkBuddy 自带的 headless 包无法进入 /login。

在 backend 目录使用已安装依赖的 Python 执行 python -m pytest -q。另一次通过 QF_LIVE_TOOLS=1 开启 tests/test_runtime.py 中的实机用例，共 15 项通过，包含在全量测试范围内。两端均收到测试专家指令，按技能指定内容调用本机 demo:echo，断言返回值及新增成功审计记录。此用例会消耗真实账户额度。常规 CI 不开启。

连接器通过 connector:<工具名> 绑定。只读范围包括 GitHub 仓库、议题、拉取请求以及 Figma 文件。文档、搜索和研究服务使用配置的 base_url，通过 GET 传 tool 与 q、id 或 url。响应上限 512000 字节，不跟随重定向。没有开放数据库 SQL、浏览器控制或远程写入。

GitHub OAuth 需 QF_GITHUB_CLIENT_ID 和预置的 QF_GITHUB_CLIENT_SECRET_REF。回调为 http://127.0.0.1:8765/api/connectors/github/oauth/callback，端口随服务配置。接口见 [API](API.md)，流程参考 [GitHub 授权文档](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps)。模拟令牌交换、状态重放拒绝及连接器撤销通过。公开示例仓库的三个匿名 GET 均收到 403 rate limit exceeded。未使用真实 OAuth 应用或其他第三方服务凭据验收。

## 构建与实测

在仓库根目录运行 node scripts/build-sidecar.mjs，在 frontend 运行 npm ci 和 npm run desktop:build，再回根目录运行 python scripts/package-windows.py。需 Rust、Node、Python、PyInstaller、pywinpty 和后端依赖。打包脚本要求 frontend/release/QuotaForge-win-x64 尚不存在，以免混入旧文件。产物及 SHA256SUMS.txt 在 frontend/release。ZIP 已逐项校验，安装版后端与便携版哈希相同。

- 后端全量 158 项通过，耗时 412.12 秒。独立 HTTP/WebSocket 冒烟通过。前端 Vitest 61 项通过，生产构建通过。
- Playwright 创建项目曾在 19.78 秒返回 201，原弹窗断言超时。测试改为先核验接口状态，再检查弹窗关闭。应用请求超时未改动。最终复跑 8 项全部通过，耗时 1.9 分钟。
- python scripts/desktop-acceptance.py 默认启动便携版，可传入已安装 EXE 路径。使用独立数据、工作区及 WebView2 配置，不关闭浏览器沙箱。要求 8765 和 9222 空闲。两版均打开控制中心，后端健康，IPC 拒绝不存在的路径，原生文件夹对话框打开与取消成功。最大化、还原、调整至 1280×760、最小化与恢复通过。桌面进程退出码 0，后端 Job 终止后端口释放，日志中后端退出码为 1，未验证优雅关闭。
- NSIS 使用 /S /NS 安装至唯一临时目录，跳过快捷方式。安装、卸载退出码均为 0。卸载后目录及卸载注册项消失，另有 HKCU\Software\QuotaForge\QuotaForge 默认值保留测试路径。核对安装前状态与路径后已清理该值所在的单值键和空父键，未发现残留应用进程。
- CI 配置覆盖 Windows/Linux 后端、Linux 前端与 Chromium、Windows NSIS 和便携包。远程 Actions 尚未运行。

## 后续代码变更

增加本机首次配置 GitHub OAuth 应用、桌面后端就绪握手和正常退出、NSIS 卸载清理与可选签名更新。构建时配置 QF_UPDATER_PUBLIC_KEY 才启用 GitHub Releases 更新检查。定向测试 16 项通过。临时授权页返回 Denied，未完成真实授权。后续改动未重新进行整套安装验收。

## 尚未验收或交付

完整英文界面、签名更新通道、跨平台安装包、不同 DPI 和屏幕阅读器测试尚未完成。Tauri 构建警告无法写入 __TAURI_BUNDLE_TYPE，更新兼容性未验证。托盘恢复、通知和开机启动已有实现，本次未改动系统启动项或验证系统通知。Git 冲突仍需人工处理。实际账户调用、桌面安装和模拟团队端到端分别验证，未在安装版内运行真实账户的完整交付项目。
