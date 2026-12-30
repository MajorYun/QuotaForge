# 安全模型与安全实践

> 执行期检查覆盖任务、验证、提交、合并和工具调用。项目脚本、已批准的本地 MCP 进程仍以当前用户运行。仅运行可信代码，详见 [权限边界](docs/WINDOWS-ACCEPTANCE.md)。

QuotaForge 是本地优先的单用户工具：默认仅监听 `127.0.0.1`，数据保存在本机，不提供远程登录与多租户隔离。本文档说明凭据处理、进程与命令边界、Git 安全、数据与日志脱敏、已知限制以及漏洞报告方式。

## 1. 威胁模型（范围内）

| 威胁 | 防护措施 |
| --- | --- |
| 平台令牌/API Key 泄露到 SQLite、仓库、前端存储或日志 | 凭据只写操作系统安全存储（keyring）或 Fernet 加密本地 vault；数据库仅保存不可逆引用 `credential_ref`；API 只返回 `has_credential` 与后端类型；事件/错误消息统一脱敏 |
| 恶意或误生成的任务指令执行危险命令（`rm -rf`、管道、`git push` 等） | 验证命令使用参数数组（`shell=False`）、二进制白名单、危险模式拒绝、`git` 仅只读子命令、超时与进程树清理 |
| 验证命令窃取环境变量里的密钥 | 子进程环境白名单重建（仅 PATH/HOME/SYSTEMROOT 等），不继承 `OPENAI_API_KEY` 等变量；CLI 适配器只按需注入当前账号凭据 |
| 路径穿越 / 越权写入 / 读取内部目录 | 允许路径与交付物统一规范化并拒绝绝对路径与 `..`；执行后按允许路径检查 diff 并回退越权修改；成果内容接口只允许读取相对路径且拒绝 `.git`、`.quotaforge` 与越界路径 |
| 覆盖用户未提交修改 / 污染基准分支 / 自动推送远程 | 合并前检查主工作区必须干净；无 `git push` 代码路径；合并冲突立即 `merge --abort` 并保留工作区供人工处理；`.quotaforge/` 仅写入 `.git/info/exclude` |
| 并行任务互相覆盖文件 | 允许路径重叠的任务不会并行执行；合并阶段冲突被拦截并保留现场 |
| 令牌/密钥通过 WebSocket 或事件历史外泄 | 所有事件在落库与广播前调用 `redact` / `redact_obj`：替换已注册密钥值并匹配常见令牌形态（`sk-*`、`Bearer *`、`ghp_*`、`AKIA*`） |
| 恶意成果文件通过预览执行脚本 | 成果接口返回 `X-Content-Type-Options: nosniff` 与 `Content-Security-Policy: sandbox; default-src 'none'; style-src 'unsafe-inline'`；前端应以 `<img>` 或沙箱 iframe/纯文本展示，不要将用户内容注入 DOM |
| 浏览器跨站调用本地接口 | 默认只监听 `127.0.0.1`；CORS 仅放行 `localhost` / `127.0.0.1` 任意端口的来源 |
| 重复执行同一任务 / 进程风暴 | 调度器单实例 + 任务级活跃表；同一任务同时只允许一个执行协程；取消/暂停会终止子进程树 |
| 应用崩溃丢状态/产生僵尸进程 | 全部状态落库；启动时恢复中断任务；CLI 子进程在 `finally` 中清理进程树（Windows `taskkill /T /F`，POSIX 进程组 `SIGKILL`） |

不在防护范围内：已获得本机同一用户权限的攻击者、被篡改的官方 CLI 二进制、用户主动将端口暴露到公网、平台自身的安全问题。

## 2. 凭据管理

- **存储后端**（`QF_SECRET_BACKEND`）：
  - `keyring`：Windows Credential Manager / macOS Keychain / Linux Secret Service；
  - `vault`：`~/.quotaforge/vault.enc`（Fernet 对称加密），密钥 `~/.quotaforge/vault.key` 独立存放并尽量设置 `0600` 权限；
  - `auto`（默认）：优先 keyring，写入失败时回退 vault。
- 数据库 `accounts.credential_ref` 形如 `keyring:qf-xxxx` / `vault:qf-xxxx`，不包含明文。
- API 永不回显凭据：`POST/PATCH /accounts` 接受一次 `credential` 后立即写入安全存储；响应只有 `has_credential`、`credential_backend`。
- 轮换凭据时先删除旧存储项再写入新值；删除账号时同步删除凭据。
- 已注册的密钥值只保留在进程内存中用于脱敏，不写入磁盘。
- **不要**将 `.env`、`vault.key`、`vault.enc` 或任何平台配置文件提交到 Git（`.gitignore` 已忽略 `.env*`、`*.key` 等）。

### 平台凭据说明

| 平台 | 凭据保存位置 | 说明 |
| --- | --- | --- |
| Mock | 无 | 模拟平台无任何真实凭据 |
| Codex ChatGPT 登录 | 官方 CLI 自己的 `~/.codex/auth.json`（或 `CODEX_HOME` 指定目录） | QuotaForge 不读取、不复制该文件；多账号用不同 `codex_home` 目录分别官方登录 |
| Codex API Key | 安全存储/加密 vault | 仅在执行任务时注入子进程环境变量 `CODEX_API_KEY`，不落日志 |
| WorkBuddy / CodeBuddy | 官方 CLI 自身登录态 | QuotaForge 不接触令牌 |
| OpenAI-compatible | 安全存储/加密 vault | 执行时作为 `Authorization: Bearer …` 请求头发送，不进入请求体、不落库 |

## 3. 验证命令守卫（`app/command_guard.py`）

- 使用 `shlex` 拆分为 argv，`asyncio.create_subprocess_exec(..., shell=False)` 启动；**不接受任何 shell 语法**。
- 元字符拒绝：`; & | \` $ > <`、换行、`$(` 一律拒绝。
- 二进制白名单：`python, python3, node, npm, npx, pnpm, yarn, pytest, vitest, tsc, eslint, ruff, git, make, cargo, go, dotnet, py_compile`。
- 显式拒绝：`rm, del, format, sudo, su, chmod, chown, shutdown, powershell, cmd, bash, sh, zsh, curl, wget, ssh, scp, nc, reg, taskkill, pip, conda, apt, brew, choco, winget` 等（作为命令或参数均拒绝）。
- `git` 仅允许只读子命令：`status, diff, log, show, rev-parse, ls-files, --version`；`git push / reset / config / commit` 等一律拒绝。
- 参数拒绝 `..` 路径段与 `--exec/--eval/--command/--shell` 标志。
- 任务创建（API）与执行（engine）两处都会校验，避免绕过 API 直接写库的脏命令被执行。
- 执行环境：`scrubbed_env()` 白名单重建，不继承任何 `*_KEY/*_TOKEN/*_SECRET*` 环境变量；`stdin=DEVNULL`；输出截断。
- 超时：默认由 `verify_timeout_seconds`（默认 120s，5–3600s 可调）控制；超时后终止整个进程树并返回 `timed_out=true`。
- 命令返回拒绝时不会执行任何进程，`CommandResult.output` 以 `[rejected:<code>]` 开头。

### 验证命令沙箱的边界（如实说明）

验证命令在任务自己的 Git worktree 目录作为工作目录运行，并受上述白名单、元字符拒绝、环境变量清洗、超时与进程树清理约束；但 QuotaForge **没有**在操作系统层面施加文件系统/网络隔离（未使用容器、seccomp、Windows Job Object 等）。因此：

- 允许的 `python` / `node` 等解释器仍具有当前用户权限；请只把**你自己信任的**验证命令写入任务计划（LLM 生成的计划中的命令已经过守卫校验，但守卫只能限制形态，不能审计任意脚本逻辑）。
- 真正执行代码修改的官方 CLI（Codex）建议保持默认 `workspace-write` 沙盒；QuotaForge 不允许配置 `danger-full-access`（会自动回退到 `workspace-write`）。
- 不要把不可信仓库与高价值账号/凭据混用。

## 4. 路径与文件访问

- 任务 `allowed_paths` 与 `deliverables` 通过 `normalize_allowed` / `normalize_rel` 规范化：拒绝绝对路径、盘符路径、`..`、空路径；`allowed_paths` 为空的任务不允许确认或创建。
- 执行结束对比 `base_commit` 的变更文件，凡不在 `allowed_paths` 内的路径被回退（已存在文件 `git checkout base -- path`，新增文件删除并移出索引），并记录 `scope_violation` 警告事件。
- 工作目录固定为任务 worktree（`<project>/.quotaforge/worktrees/task-<id>`），由任务 ID 派生，不接收外部路径。
- 成果内容接口：`safe_join` 规范化 + 解析后校验仍位于根目录内；拒绝 `.git/`、`.quotaforge/` 前缀；不存在的文件（如任务取消清理后）返回 404；超过 4MB 返回 413。
- 项目创建拒绝数据目录内路径与磁盘根目录；新建项目要求空目录，避免误在已有目录初始化并提交文件。

## 5. Git 安全

- 合并前检查主工作区 `git status --porcelain` 为空，否则 409 `dirty_worktree`，不 stash、不覆盖用户文件。
- 只合并到项目声明的 `base_branch`；合并在用户点击「审批」后发生（或在设置中显式关闭 `require_merge_approval` 时自动发生）。
- 合并冲突：`git merge --abort` 恢复干净状态，任务标记 `failed(merge_conflict)`，worktree 与分支保留供人工检查；用户可解决后调用 `/merge` 或取消清理。
- 代码库中**不存在** `git push` 调用；`git remote` 不被修改。
- 用户仓库原有 `.gitignore` 不被改写；隔离目录通过 `.git/info/exclude` 与工作区外路径管理。

## 6. 数据脱敏与日志

- `secrets_store.redact()` / `redact_obj()`：替换进程中已登记的凭据明文，并用正则遮盖 `sk-*`、`Bearer *`、`ghp_/gho_/ghs_/ghu_/ghr_*`、`AKIA*`。
- 所有 `TaskEvent.message` 与 `payload` 在写入数据库和发布到 WebSocket 之前都会脱敏。
- 引擎不打印请求体与凭据；uvicorn 访问日志不包含敏感头。
- 测试 `test_credentials_never_leak_to_db_git_events_or_api` 会扫描 SQLite 文件（含 WAL/SHM）、加密 vault、项目工作树、`.git` 目录、`git log -p`、API 响应与事件流，确认密钥不出现。

## 7. 网络安全

- 默认绑定 `127.0.0.1:8765`（`QF_HOST` 可改，但不建议暴露到公网）。
- CORS：仅允许 `http(s)://localhost` 与 `http(s)://127.0.0.1` 任意端口。
- 成果与上传内容不会被服务端执行；FastAPI 仅提供本地 API 与前端静态文件。
- 平台请求只发往用户配置的 `base_url`（要求 `http://` 或 `https://`）或官方 CLI 自身网络行为。

## 8. 已知限制

- 单用户、无登录鉴权：能访问本机端口的进程即可调用 API。请勿将端口暴露到公网或共享主机。
- 验证命令无 OS 级沙箱（见 §3 边界说明）。
- 官方 CLI 适配器（Codex / WorkBuddy）依赖你本机安装的官方 CLI 及其自身沙盒/权限模型；QuotaForge 仅限制启动参数（不默认跳过权限、不启用全访问沙盒）。
- 未提供密钥轮换自动检测；平台侧吊销令牌后需要你在「平台与账号」更新凭据并重新检查连接。
- 没有内置防病毒或内容安全扫描；成果内容由所使用的模型/平台产生，合并前请按正常代码审查流程验收。

## 9. 漏洞报告

如发现安全问题，请不要在公开 Issue 中披露可利用细节；请通过仓库维护者公开的安全联系渠道私下报告，并提供：影响版本、复现步骤、影响范围与建议修复。我们会尽快确认并在修复后致谢。

## 10. 安全相关测试索引

| 测试 | 覆盖 |
| --- | --- |
| `tests/test_units.py::test_parse_command_*` | 20+ 种危险命令/绕过形态拒绝 |
| `tests/test_units.py::test_run_verify_command_*` | 真实执行、超时终止、环境变量清洗、拒绝态 |
| `tests/test_units.py::test_secret_store_vault_and_redaction` | vault 加密落盘、脱敏 |
| `tests/test_units.py::test_normalize_rel_*` / `test_safe_join_*` | 路径穿越拒绝 |
| `tests/test_security_api.py::test_credentials_never_leak_to_db_git_events_or_api` | 数据库/加密文件/仓库/Git 历史/API/事件全链路不泄露密钥 |
| `tests/test_security_api.py::test_artifact_content_rejects_traversal_and_internal_paths` | 成果越界与内部目录读取拒绝、安全响应头 |
| `tests/test_engine_control.py::test_dirty_worktree_and_merge_conflict_are_handled_safely` | 脏工作区拒绝合并、冲突中止、无远程推送 |
| `tests/test_e2e_flow.py` | 越权路径回退、审计、合并与成果落盘 |
