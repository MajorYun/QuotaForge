# QuotaForge 中文部署说明

> 2026-12-30 更新见 [Windows 验收记录](WINDOWS-ACCEPTANCE.md)。下文早期里程碑的完成情况以该记录为准。

QuotaForge 是本地优先应用：**不需要云服务器**，默认只监听 `127.0.0.1`，数据保存在本机用户目录（默认 `~/.quotaforge`）。本文档覆盖环境要求、一键启动、手动启动、环境变量、真实平台接入、数据备份与排错。

## 1. 环境要求

| 组件 | 版本 | 说明 |
| --- | --- | --- |
| Python | 3.11+（开发验证使用 3.13.14） | 后端运行时 |
| Git | 2.30+（验证使用 2.55.0） | 本地项目、worktree、合并 |
| Node.js | 20+ / npm 10+ | 仅构建或开发前端工作台时需要 |
| 操作系统 | Windows 10/11 优先，兼容 Linux / macOS | 进程树清理在 Windows 使用 `taskkill /T /F`，POSIX 使用进程组信号 |

## 2. 一键启动

### Windows（推荐 PowerShell）

```powershell
# 在仓库根目录
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

脚本行为：
1. 检查 Python 与 Git；
2. 如不存在 `.venv` 则创建并安装 `backend\requirements.txt`；
3. 若 `frontend\dist\index.html` 存在则直接由后端托管；否则若 `frontend\package.json` 存在则尝试 `npm install` + `npm run build`（失败时给出提示并继续以 API-only 模式启动）；
4. 启动 `http://127.0.0.1:8765`（仅本机），并尝试打开默认浏览器。

可选参数：`-Port 8765`、`-NoBrowser`、`-SkipFrontendBuild`、`-InstallOnly`（只装依赖不启动）、`-Reinstall`（强制重装依赖）。

### Linux / macOS

```bash
bash scripts/start.sh            # 等价：创建 .venv、安装依赖、构建可用前端、启动服务
bash scripts/start.sh --no-build # 不构建前端
```

### 开发模式（后端热重载 + 前端 Vite）

```powershell
# 终端 1：后端 127.0.0.1:8765（--reload）
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
# 终端 2（前端目录）
cd frontend
npm install
npm run dev        # http://127.0.0.1:5173，/api 与 /api/ws 代理到 127.0.0.1:8765
```

```bash
# Linux / macOS
bash scripts/dev.sh
```

## 3. 手动启动后端

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate     Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

首次启动会自动：创建数据目录 → 执行 Alembic 迁移 → 写入默认平台（Mock、Codex、WorkBuddy、OpenAI-compatible 占位，后三者初始未配置/未检查）与模拟账号 → 启动调度器。

- API 根路径：`http://127.0.0.1:8765/api`
- Swagger UI：`http://127.0.0.1:8765/docs`
- 健康检查：`http://127.0.0.1:8765/api/health`

## 4. 环境变量

可写入仓库根目录 `.env`（已被 `.gitignore` 忽略，可复制 `.env.example`）；`pydantic-settings` 使用 `QF_` 前缀。已在进程环境变量中设置的 `QF_*` 优先级高于 `.env`。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `QF_HOST` | `127.0.0.1` | 监听地址；**不建议改为 `0.0.0.0`**（无登录鉴权） |
| `QF_PORT` | `8765` | 监听端口 |
| `QF_DATA_DIR` | `~/.quotaforge` | SQLite、vault、Mock 会话检查点所在目录 |
| `QF_WORKSPACE_DIR` | `~/QuotaForgeProjects` | 新建项目使用相对路径时的基准目录 |
| `QF_DATABASE_URL` | `sqlite+aiosqlite:///<data_dir>/quotaforge.db` | 自定义数据库连接串 |
| `QF_SECRET_BACKEND` | `auto` | `auto`（keyring 优先，失败回退 vault）/ `keyring` / `vault` |
| `QF_MAX_PARALLEL` | `2` | 全局并行任务上限默认值（运行时可在设置页修改，范围 1–8） |
| `QF_REQUIRE_MERGE_APPROVAL` | `true` | 合并前是否需要用户审批（运行时可在设置页修改） |
| `QF_VERIFY_TIMEOUT_SECONDS` | `120` | 单条验证命令超时 |
| `QF_PROVIDER_TIMEOUT_SECONDS` | `1800` | 单个 CLI / API 任务执行超时 |
| `QF_MOCK_STEP_DELAY` | `0.12` | Mock 每步模拟延迟（秒）；测试中设为 0.01 |
| `QF_CORS_ORIGINS` | `http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:4173` | 额外允许的前端来源（另有 localhost/127.0.0.1 任意端口正则） |
| `QF_FRONTEND_DIST` | `frontend/dist` | 自定义前端构建产物目录（存在 `index.html` 时启用托管） |
| `QF_LOG_LEVEL` | `INFO` | 日志级别 |

运行时设置（`max_parallel`、`require_merge_approval`、`verify_timeout_seconds`、`theme`、`language`、`log_level`）保存在数据库 `app_settings` 表中，通过「设置」页面或 `PATCH /api/settings` 修改，立即生效。

## 5. 数据目录与备份

默认 `~/.quotaforge/`：

| 文件 | 内容 |
| --- | --- |
| `quotaforge.db` | SQLite 数据库（任务、事件、用量、设置等） |
| `vault.enc` / `vault.key` | 加密的凭据 vault 与密钥（`QF_SECRET_BACKEND` 使用 vault 或回退时存在） |
| `mock_sessions/` | Mock 会话检查点（用于崩溃恢复演示，可删除） |

- **备份**：停止服务后复制整个 `~/.quotaforge/` 目录即可；`vault.key` 与 `vault.enc` 必须一起备份，否则无法解密 API Key。
- **迁移到另一台机器**：复制数据目录后安装依赖启动即可；项目本身在用户选择的本地路径，不在数据目录内，需要单独复制/克隆。
- **重置**：停止服务后删除 `~/.quotaforge/`（会丢失所有任务、事件与凭据，请谨慎）。
- 删除 QuotaForge 中的项目记录**不会**删除本地项目文件。

## 6. 真实平台接入

> 真实接入前请先确认已阅读对应平台的服务条款与官方文档。QuotaForge 只通过官方 CLI / SDK / API 工作，不复制令牌、不逆向私有接口、不做账号轮换规避限额。

### 6.1 Mock（默认可用）

- 默认已创建「Mock（模拟平台）」与「模拟账号（离线演示）」；6 个模拟模型已预置。
- 模拟账号额度为 1000 credits，消耗按模拟规则计算并标记 `source=simulated` / `is_estimated=true`。**所有模拟数据仅用于开发、测试与演示，不代表任何真实平台能力或额度。**
- 模拟场景：在「平台与账号」的 Mock 账号卡片中选择，或 `PATCH /api/accounts/{id}` `{"config": {"scenario": "..."}}`：
  - `normal`：正常完成
  - `slow`：每步延迟 ×4
  - `test_fail_once`：首次尝试写入语法错误的 Python 文件，验证命令失败并触发返工
  - `audit_fail_once`：首次审计返回 `rework`，触发返工后重新审计通过
  - `quota_exhausted`：执行中返回额度不足 → 任务进入 `quota_exceeded`
  - `auth_expired`：执行中返回授权过期 → 任务进入 `blocked`
  - `crash_once`：首次执行在写出前崩溃 → 自动重试并恢复会话
- 也可以在 Provider 配置里设置 `step_delay`（秒）控制速度。

### 6.2 OpenAI Codex（官方 App Server / 兼容旧版 CLI）

1. 安装官方 CLI（需 Node.js 18+）：`npm install -g @openai/codex`，确认 `codex --version` 可用。QuotaForge 优先使用官方 **Codex App Server**（`codex app-server`，持久化 JSON-RPC 会话）；旧的 `codex exec --json` 仅在 `app-server` 不可用时自动回退，回退模式下 `get_usage` 为 `unavailable`。
2. 登录（二选一）：
   - **ChatGPT 订阅**：在对应 `CODEX_HOME` 下运行 `codex login` 完成浏览器授权，复用官方登录态（凭据由官方 CLI 保存，QuotaForge 不读取、不复制）。
   - **API Key（按 API 计费）**：在 QuotaForge 创建 Codex 账号时选择「API Key（api_key）」，把 Key 粘贴到凭据输入框（只写入 keyring / 加密 vault，执行时仅注入子进程环境变量 `CODEX_API_KEY`）。
3. 在「平台与账号」→ Codex 卡片：
   - 如 CLI 不在 PATH，在配置中填写 `cli_path`（例如 `C:\\Users\\你\\AppData\\Roaming\\npm\\codex.cmd`）；
   - `sandbox_mode` 保持 `workspace-write`（`read-only` 仅用于只读审查；不支持 `danger-full-access`，即使填写也会被回退为 `workspace-write`）；
   - `approval_policy`：默认 `decline`（App Server 发起的命令/文件变更审批一律拒绝，fail-closed）；仅可选 `accept_in_workspace` 自动批准工作区内的命令，工作区外仍拒绝；
   - 点击「检查连接」，应显示可用（CLI 缺失时显示 `unavailable` 并说明原因）。
4. 模型：App Server 可用时通过官方 `model/list` 读取该账号实际可用模型与推理强度；旧版 CLI 回退模式无模型列表命令，请手动「新增模型」并设置 `default_model`。
5. 在团队角色中把需要写代码的角色（如开发工程师、技术总监）绑定到该 Codex 账号与模型。
6. **官方额度（真实数据）**：Codex 适配器通过 App Server 的 `account/rateLimits/read` 读取官方五小时/每周窗口、剩余百分比、重置时间、点数余额与重置权益（`reset_credits_available`），并监听 `account/rateLimits/updated` 稀疏推送（深合并后落库并广播 `quota_update`，不做高频轮询）。套餐类型以官方返回的 `planType` 为准，**不硬编码套餐**。授权后服务启动、任务结束与点击「刷新额度」都会自动同步；失败原因在额度中心 `last_sync_error` 中如实显示，不编造数字。
7. 用量：订阅模式记录 `turn/completed` 的 token 用量；API Key 模式可在平台配置中设置 `pricing`（`input_per_mtok` / `output_per_mtok` / `cached_input_per_mtok`）估算 `cost_usd`。

**多账号**：每个 Codex 账号可在账号配置 `config.codex_home` 指定独立的 `CODEX_HOME` 目录（如 `C:/Users/me/.codex-work`），并在对应目录环境变量下执行一次 `codex login`；QuotaForge 按账号隔离 App Server 宿主进程（`host_key` 含 binary、provider、account、CODEX_HOME），池化 slot 的额度推送只绑定到对应账号。也可使用不同 `cli_path` 或系统用户隔离。

### 6.3 WorkBuddy / CodeBuddy（官方 CLI）

1. 安装官方 CLI：`npm install -g @tencent-ai/codebuddy-code`（或官方原生安装器），确认 `codebuddy --version` 可用；按官方文档 `codebuddy` → 选择站点 → 浏览器完成登录（或在 CLI 内执行 `/login`）。
2. 创建 WorkBuddy 账号（认证方式 `cli_login`，无需在 QuotaForge 填凭据），点击「检查连接」：CLI 存在时执行一次非交互登录探测；未登录返回 `auth_expired` 并提示先完成 `/login`，登录可用时返回 `available`。
3. 该平台**没有**官方模型列表与余额查询命令（`discover_models`、`get_usage` 均为 `unavailable`）；请手动添加模型标识（与 `codebuddy --model` 接受的值一致）。
4. 权限模式默认 `auto`（可选 `acceptEdits` / `dontAsk` / `default` / `plan`），推理强度可通过 `effort` 配置；不使用 `-y` / `bypassPermissions`。
5. **积分消耗（真实数据）**：从 CLI 流式 JSON 的 `system`/`usage_update` 事件 `_meta.codebuddy.ai/sessionCost` 解析真实会话积分（`credits`、`hasCredits`、`creditStatus`），并在 `result` 事件记录 token、`modelUsage`、`session_id` 与 `is_error`；CLI 未上报积分时按未知处理（`credits_reported=false`），不编造。
6. **积分余额（未知 + 手动补录）**：CLI 不提供积分余额、到期时间、积分包或免费模型额度查询，额度中心如实标注为 `unsupported`。请从 WorkBuddy 官方控制台查看后，在「额度中心 → 账户与额度」或调用 `PUT /api/accounts/{id}/quota/blocks` 补录（`source` 仅可为 `manual` 或 `estimated`，可带 `expires_at` 触发到期提醒）；手动块与官方块通过 `mode:"merge"` 共存。
7. 多账号：当前按操作系统用户复用官方 CLI 登录态；如需多账号，请为不同账号使用不同的系统用户/运行环境（官方 CLI 的多配置目录方式以官方文档为准）。

### 6.4 OpenAI-compatible API

1. 在「平台与账号」找到默认的 `openai-compatible` 平台（初始为禁用/未配置），编辑配置：
   - `base_url`：需包含版本前缀，例如 `https://api.example.com/v1`；
   - `default_model`（可选）；
   - `pricing`（可选，按百万 token 单价，用于费用估算；不填则费用记为未知 `null`）；
   - `include_usage`（默认 `true`，要求服务端支持 `stream_options.include_usage`）。
2. 启用平台并创建账号：认证方式 `api_key`，输入 API Key（安全存储），设置额度单位（`usd` / `credits`）与上限（可留空 = 未知）。
3. 点击「发现模型」调用 `GET /models` 自动写入模型列表；点击「检查连接」验证凭据。
4. 适用场景：文本规划、独立审计、文档。**不能直接修改仓库文件**（`repo_edit` / `code_execution` 标记为 `unavailable`）；若团队 `architect` 绑定该平台，生成计划时会用架构师角色提示词通过该接口产出 JSON 计划；`reviewer` 绑定该平台时审计由该模型执行。任务执行（写文件）请绑定到 Mock、Codex 或 WorkBuddy。
5. 系统提示词按角色真实发送，任务卡片、diff 与测试结果作为用户消息发送；密钥仅出现在 `Authorization` 头，不进入消息体。

## 7. 真实平台接入验证清单（首次使用必做）

- [ ] 「平台与账号」→ 对应平台「检查连接」成功（或如实显示需登录/未安装）
- [ ] 发现/添加至少一个可用模型
- [ ] 创建团队，为开发/审计等角色分别绑定正确账号与模型
- [ ] 新建项目 → 生成计划 → 确认 → 观察实时工作台出现真实事件（工具调用、文件变更、用量）
- [ ] 任务进入待审批后检查成果中心 diff 与文件，审批合并后在项目目录确认文件与提交
- [ ] 若失败：查看任务事件与 `codex` / `codebuddy` 的 stderr 日志事件，按 §8 排错

## 7.5 扩展中心（MCP 服务器）

扩展中心目前只支持 **stdio** 传输的 MCP 服务器，`skills` 与 `connectors` 如实标记为 `unavailable`。

1. 在「扩展中心」点击新增，或调用 `POST /api/extensions/mcp`：`{label, command:["npx","-y","@modelcontextprotocol/server-filesystem","/path"], args?:[], cwd?, env?:{KEY:值}, allowed_tools?:[]}`。`command` 必须是 argv 数组，不接受 shell 字符串。
2. 保存前可用 `POST /api/extensions/mcp/test` 试连；保存后必须 `check` 完成真实握手（`initialize` → `notifications/initialized` → `tools/list`），成功才会显示工具列表并被注入任务。
3. 名称匹配 `TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH` 的 env 值写入 `SecretStore`（keyring / vault），任何接口只返回变量名；`GET /api/extensions/mcp/{id}/config` 只导出 `codex_toml` 片段与变量名，不含值。
4. 角色绑定：在角色 `allowed_tools` 中添加 `mcp:<server>`（全部工具）、`mcp:<server>:<tool>`（单个）或 `mcp:<server>:<prefix*>`（前缀）。引擎只注入 `enabled` + `connected` 的服务器：任务卡片附说明行，Codex 适配器在 `thread/start`、`thread/resume`、`turn/start` 的 `config.mcp_servers.<name>` 中注入（经 `python -m app.services.mcp_client --server <name>` 转发并解析本机密钥）。
5. 修改 command/args/cwd/env 后状态重置为 `unknown`、工具清空，需重新 `check`；`POST /api/extensions/mcp/{id}/check` 会在本机真实启动子进程，等效执行注册的命令——只注册可信服务器。
6. 其他客户端使用：把 `GET /api/extensions/mcp/{id}/config` 返回的 `codex_toml` 粘贴进自己的 `~/.codex/config.toml`（注意把 `args` 中的包装器替换为真实命令，并自行填写环境变量值）。

## 8. 排错

| 现象 | 可能原因与处理 |
| --- | --- |
| 启动报端口占用 | 修改 `.env` 的 `QF_PORT` 或 `scripts/start.ps1 -Port 8766` |
| 页面 `/` 返回 JSON 提示未构建前端 | 前端尚未构建；运行 `cd frontend && npm install && npm run build` 后重启后端，或使用 Vite 开发端口 5173 |
| Codex 检查连接提示未找到 CLI | 未安装或不在 PATH：安装 `@openai/codex`，或在平台配置填写 `cli_path`（Windows 通常为 `codex.cmd` 的绝对路径） |
| Codex 提示未登录/授权过期 | 在对应 `CODEX_HOME` 下执行 `codex login`（或更新 API Key 凭据），然后在账号卡片点击「检查连接」，任务点「恢复」 |
| WorkBuddy 首次任务报认证/登录 | 先在终端执行 `codebuddy` 完成官方登录，再重试任务 |
| 任务卡在 `blocked (auth_expired)` | 账号授权过期：更新凭据/重新登录 → 账号卡片「检查连接」→ 任务「恢复」 |
| 任务 `quota_exceeded` | 账号额度用尽或任务预算耗尽：账号额度用尽时到「额度中心」刷新官方额度或补录手动额度块，或在任务上执行同平台「重新分配」（`GET /api/tasks/{id}/reassign-candidates` → `POST /api/tasks/{id}/reassign`）；预算耗尽（`budget_exhausted` / `account_budget_exhausted`）需提交超预算审批 `POST /api/tasks/{id}/budget-overrun`：默认 `scope=task` 只解除该任务预算，账号预算（`account_budget_exhausted`）必须传 `scope=account` 才会设置账号开关；非法 scope 返回 400 |
| 额度中心显示「不支持 / 未知」 | 如实状态：WorkBuddy CLI 无余额查询需手动补录；Codex 需通过 App Server 读取窗口（检查登录与 `codex app-server` 可用），失败原因见 `last_sync_error` |
| Codex 额度同步失败 | 查看 `GET /api/accounts/{id}/quota` 或额度中心 `last_sync_error`：确认 `codex` 版本支持 `app-server`、对应 `CODEX_HOME` 已登录；权限类错误（401/403）会标记账号 `auth_expired` |
| 审批返回 409「主工作区存在未提交的修改」 | 在本地项目目录提交或清理未提交改动后重新审批（QuotaForge 不会覆盖用户改动） |
| 审批返回 409 `merge_conflict` | 两个分支修改同一文件：任务转 `failed(merge_conflict)` 且工作区保留。可在本地手动解决后调用 `POST /api/tasks/{id}/merge`，或直接「取消」任务清理工作区；之后调整任务路径/顺序避免重叠 |
| 验证命令被拒绝 | 查看任务事件中的 `[rejected:...]` 原因：仅允许白名单二进制（python/node/npm/pytest/git 只读子命令等），禁止 shell 元字符、`rm`、`pip`、`git push`、`..` 路径等 |
| 凭据保存失败 | `QF_SECRET_BACKEND` 设为 `keyring` 但系统无可用 keyring 服务时会报错；改为 `auto` 或 `vault` |
| 扩展中心 MCP 服务器状态 `unknown` / `error` | `unknown` 表示注册或修改配置后尚未握手，点击「检查连接」或 `POST /api/extensions/mcp/{id}/check`；`error` 看 `last_error`（如找不到可执行文件、进程退出、握手超时 30s）。修改 command/args/cwd/env 会重置为 `unknown` 并清空工具列表，需要重新检查 |
| MCP 检查时命令无输出/卡住 | 检查 `command` 是否为 argv 数组且首项可执行；服务需在 stdio 上按 newline-delimited JSON-RPC 响应 `initialize` 与 `tools/list`；当前仅支持 stdio 传输（http/sse 会返回 422 或 `unsupported`） |
| 角色绑定了 MCP 但任务未注入 | 只有 `enabled=true` 且 `status=connected` 的服务器会被注入；确认角色 `allowed_tools` 含 `mcp:<server>` 或 `mcp:<server>:<tool|prefix*>`，且服务器名称一致 |
| 任务一直待执行 | 检查：依赖是否未完成、账号/角色并发是否已满、是否存在路径重叠的运行中任务、账号是否过期/额度不足、团队角色是否完整绑定 |
| 重启后任务恢复但重复执行 | 预期：中断的运行会从会话恢复（Mock 从检查点；Codex/WorkBuddy 使用官方 resume）。若平台不支持恢复则自动新开会话重试，受 `max_retries` 限制 |
| Windows 下虚拟环境激活脚本被阻止 | 直接使用 `.venv\Scripts\python.exe`（启动脚本已这样做），无需激活 |

查看日志：后端前台输出 + 任务详情事件（`GET /api/tasks/{id}/events`，也可在「实时工作台」查看）。

## 9. 升级

1. 拉取新代码；
2. 重新安装依赖：`.venv` 下 `pip install -r backend/requirements.txt`；
3. 启动时自动执行 `alembic upgrade head`（也可手动：`cd backend && alembic upgrade head`，注意需设置 `QF_DATA_DIR` 或 `QF_DATABASE_URL` 指向你的数据目录）；
4. 如前端有更新，重新 `npm run build`。

## 10. GitHub Actions CI

`.github/workflows/ci.yml` 定义：

- **backend**：Ubuntu 与 Windows 矩阵，Python 3.12，安装 `backend/requirements.txt` 后在 `backend/` 下运行 `python -m pytest -q`；
- **frontend**：Ubuntu，Node 22；若存在 `frontend/package.json`，执行 `npm ci || npm install`、`npm run build --if-present`、`npm test --if-present`。

本地复现 CI：在 `backend/` 下运行 `python -m pytest -q` 即可（测试自带隔离数据目录，不会触碰真实 `~/.quotaforge`）。
