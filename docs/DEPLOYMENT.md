# QuotaForge 中文部署说明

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

### 6.2 OpenAI Codex（官方 CLI）

1. 安装官方 CLI（需 Node.js 18+）：`npm install -g @openai/codex`，确认 `codex --version` 可用。
2. 登录（二选一）：
   - **ChatGPT 订阅**：运行 `codex login` 完成浏览器授权，复用官方登录态（凭据由官方 CLI 存在 `CODEX_HOME`，默认 `~/.codex/auth.json`，QuotaForge 不读取）。
   - **API Key（按 API 计费）**：在 QuotaForge 创建 Codex 账号时选择「API Key（api_key）」，把 Key 粘贴到凭据输入框（只写入 keyring / 加密 vault，执行时仅注入子进程环境变量 `CODEX_API_KEY`）。
3. 在「平台与账号」→ Codex 卡片：
   - 如 CLI 不在 PATH，在配置中填写 `cli_path`（例如 `C:\\Users\\你\\AppData\\Roaming\\npm\\codex.cmd`）；
   - `sandbox_mode` 保持 `workspace-write`（`read-only` 仅用于只读审查；不支持 `danger-full-access`，即使填写也会被回退为 `workspace-write`）；
   - 点击「检查连接」，应显示可用（CLI 缺失时显示 `unavailable` 并说明原因）。
4. 添加模型：Codex CLI **没有**官方模型列表命令，`discover_models` 标记为 `unavailable`；请在 Codex 卡片下手动「新增模型」，填写你账号可用的模型标识（如 `gpt-5-codex`）与 `default_model` 配置。
5. 在团队角色中把需要写代码的角色（如开发工程师、技术总监）绑定到该 Codex 账号与模型。
6. 用量：Codex CLI 不提供实时余额查询（`get_usage` 为 `unavailable`）；QuotaForge 从 `turn.completed` 事件记录 token 用量。API Key 模式可在平台配置中设置 `pricing`（`input_per_mtok` / `output_per_mtok` / `cached_input_per_mtok`）估算 `cost_usd`；订阅额度以 ChatGPT 后台为准，可在账号上手动补录额度与已用量。

**多账号**：每个 Codex 账号可在账号配置 `config.codex_home` 指定独立的 `CODEX_HOME` 目录（如 `C:/Users/me/.codex-work`），并在对应目录环境变量下执行一次 `codex login` / `codex login --with-api-key`；QuotaForge 执行该账号任务时把 `CODEX_HOME` 指向该目录，实现账号、会话、认证状态隔离。也可使用不同 `cli_path` 或系统用户隔离。

### 6.3 WorkBuddy / CodeBuddy（官方 CLI）

1. 安装官方 CLI：`npm install -g @tencent-ai/codebuddy-code`（或官方原生安装器），确认 `codebuddy --version` 可用；按官方文档 `codebuddy` → 选择站点 → 浏览器完成登录。
2. 创建 WorkBuddy 账号（认证方式 `cli_login`，无需在 QuotaForge 填凭据），点击「检查连接」：CLI 存在时返回已安装（登录状态在首次真实任务中由 CLI 验证）。
3. 该平台无官方模型列表与余额查询命令（`discover_models`、`get_usage` 均为 `unavailable`）；请手动添加模型标识（与 `codebuddy --model` 接受的值一致）。
4. 权限模式默认 `auto`（可选 `acceptEdits` / `dontAsk` / `default`）；不使用 `-y` / `bypassPermissions`。
5. 积分消耗请在官方控制台查看，再在「平台与账号」或「用量统计」使用「手动补录」记录积分；QuotaForge 会从 `result` 事件记录 token 用量并标注余额来源为手动。
6. 多账号：当前按操作系统用户复用官方 CLI 登录态；如需多账号，请为不同账号使用不同的系统用户/运行环境（官方 CLI 的多配置目录方式以官方文档为准）。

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

## 8. 排错

| 现象 | 可能原因与处理 |
| --- | --- |
| 启动报端口占用 | 修改 `.env` 的 `QF_PORT` 或 `scripts/start.ps1 -Port 8766` |
| 页面 `/` 返回 JSON 提示未构建前端 | 前端尚未构建；运行 `cd frontend && npm install && npm run build` 后重启后端，或使用 Vite 开发端口 5173 |
| Codex 检查连接提示未找到 CLI | 未安装或不在 PATH：安装 `@openai/codex`，或在平台配置填写 `cli_path`（Windows 通常为 `codex.cmd` 的绝对路径） |
| Codex 提示未登录/授权过期 | 在对应 `CODEX_HOME` 下执行 `codex login`（或更新 API Key 凭据），然后在账号卡片点击「检查连接」，任务点「恢复」 |
| WorkBuddy 首次任务报认证/登录 | 先在终端执行 `codebuddy` 完成官方登录，再重试任务 |
| 任务卡在 `blocked (auth_expired)` | 账号授权过期：更新凭据/重新登录 → 账号卡片「检查连接」→ 任务「恢复」 |
| 任务 `quota_exceeded` | 账号额度用尽或任务预算耗尽：在账号卡片调整额度上限/补录用量，或调整任务预算/角色绑定后「恢复」 |
| 审批返回 409「主工作区存在未提交的修改」 | 在本地项目目录提交或清理未提交改动后重新审批（QuotaForge 不会覆盖用户改动） |
| 审批返回 409 `merge_conflict` | 两个分支修改同一文件：任务转 `failed(merge_conflict)` 且工作区保留。可在本地手动解决后调用 `POST /api/tasks/{id}/merge`，或直接「取消」任务清理工作区；之后调整任务路径/顺序避免重叠 |
| 验证命令被拒绝 | 查看任务事件中的 `[rejected:...]` 原因：仅允许白名单二进制（python/node/npm/pytest/git 只读子命令等），禁止 shell 元字符、`rm`、`pip`、`git push`、`..` 路径等 |
| 凭据保存失败 | `QF_SECRET_BACKEND` 设为 `keyring` 但系统无可用 keyring 服务时会报错；改为 `auto` 或 `vault` |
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
