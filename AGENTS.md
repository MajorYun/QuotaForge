# AGENTS.md — QuotaForge 协作指南

> 变更执行权限或工具桥时运行 backend/tests/test_runtime.py。真实账户测试需显式开启 QF_LIVE_TOOLS=1，会消耗额度。详见 [Windows 验收记录](docs/WINDOWS-ACCEPTANCE.md)。

> 面向在本仓库工作的 AI 编码代理（Codex / Claude Code / Cursor / WorkBuddy 等）。
> 仓库：`MajorYun/QuotaForge`，本地优先的桌面 AI 开发工作台：FastAPI + SQLite + 本地 Git 编排后端，React + Vite + Tauri 2 前端。
> **本文件只描述流程与约束；准确的接口/命令/状态以当前代码与 `docs/API.md` 为准，改动后请同步更新本文件与文档。**

---

## 1. 分工边界（先读）

| 路径 | 负责人 | 代理可以做什么 |
| --- | --- | --- |
| `backend/` | 后端工作流 | 自由修改；改 API/模型/引擎时补充对应测试 |
| `frontend/`（含 `src-tauri/`、`e2e/`） | **独立前端工作流** | **不要主动修改**，除非用户明确要求前端改动；联调优先改后端接口 |
| `docs/` | 共享 | `docs/API.md` 是前后端契约，与后端一起改；`docs/FRONTEND-DESKTOP.md` 归前端 |
| `README.md`、`ARCHITECTURE.md`、`ROADMAP.md`、`AGENTS.md` | 共享 | 随后端/里程碑变化更新 |
| `scripts/` | 共享 | 启动/冒烟/桌面验收脚本 |
| `.tmp/`、`.workbuddy/`、`frontend/node_modules/`、`frontend/dist/`、`frontend/release/` | 本地产物 | 不入库（见 `.gitignore`），不要删除 `.workbuddy/` |

**前端工作流负责**：前端页面、组件、TypeScript 客户端、Tauri 壳、Playwright E2E。
**后端工作流负责**：Provider 适配器、额度模型、调度引擎、REST/WS、迁移、后端测试与文档。

---

## 2. 仓库结构

```
backend/
  app/
    main.py            # FastAPI 入口、lifespan（迁移 → 种子 → 引擎 → 额度 bootstrap → 静态托管）
    config.py          # QF_* 环境变量（pydantic-settings）
    models.py          # SQLAlchemy 2 ORM
    schemas.py         # Pydantic 请求体
    serializers.py     # 对外序列化（凭据永不外泄）
    command_guard.py   # 验证命令白名单 / 脱敏环境 / 进程树清理
    secrets_store.py   # keyring / Fernet vault
    events.py          # 进程内事件总线（WebSocket）
    api/               # providers, teams, projects, tasks, usage, quota, extensions, git_ext, terminal, ws, capability, security
    providers/         # base.py、registry.py、mock.py、codex.py、codex_appserver.py、workbuddy.py、openai_compatible.py、_codex_core.py
    services/          # engine、quota_service、quota_model、mcp_service、mcp_client、worktree、git_ops、planner、prompts、usage_calc、seed、terminal、capability、security_audit
  alembic/             # 迁移（当前 4 个版本：初始 schema → quota_blocks_and_snapshots → mcp_servers(1494c4b3ba9f) → trusted_sources_security_audit_events(218ef69601ca)）
  tests/               # pytest 122 项（收集数，含参数化）
frontend/              # 独立前端工作流维护（React 18 + TS + Vite + Tailwind + Tauri 2）
docs/                  # API.md / DEPLOYMENT.md / FRONTEND-DESKTOP.md / screenshots/
scripts/               # start.ps1|sh、dev.ps1|sh、e2e_smoke.py、seed-demo.mjs、build-sidecar.mjs、desktop-acceptance.py、desktop-dialog-helper.py
```

---

## 3. 常用命令

> 虚拟环境在仓库根：Windows `..\.venv\Scripts\python.exe`（bash 写 `.venv/Scripts/python.exe`），POSIX `../.venv/bin/python`。CI 使用 Python 3.12，本机 3.13.14。

```bash
# 后端测试（在 backend/ 下）
cd backend && ../.venv/Scripts/python.exe -m pytest -q

# 单文件 / 单用例
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_quota_service.py -q
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_e2e_flow.py -q

# 模块导入与语法自检
cd backend && ../.venv/Scripts/python.exe -m py_compile app/main.py app/services/engine.py app/services/quota_service.py app/providers/codex_appserver.py

# 真实 uvicorn + WebSocket 端到端冒烟（临时目录，不污染本机数据）
python scripts/e2e_smoke.py

# 启动（在仓库根）
powershell -ExecutionPolicy Bypass -File scripts\start.ps1          # Windows
bash scripts/start.sh                                               # Linux/macOS
# 启动后：API http://127.0.0.1:8765/api，Swagger http://127.0.0.1:8765/docs

# 前端（仅前端工作流或用户要求时；目录 frontend/）
npm ci && npm run build        # tsc --noEmit + vite build
npm test                       # vitest
npx playwright test            # 2 条 E2E，自启隔离后端
```

---

## 4. 工程约定

### 4.1 诚实性（最高优先级）
- 不伪造模型列表、额度、余额、用量、执行结果；平台不支持 → 能力标记为 `unavailable`。
- 未知余额必须为 `null`，**绝不显示为 0**；Mock 数据显式 `source="simulated"`、`is_estimated=true`。
- 不承诺固定节省比例；不复制/暴露令牌；不逆向私有接口；不做账号共享、自动注册、账号轮换规避限额。
- 未完成/未验证的事项在 `README.md`/`ROADMAP.md` 中如实标注。

### 4.2 代码风格与架构约定
- 后端：`from __future__ import annotations`；异步 SQLAlchemy（`AsyncSession`）；API 层只做参数校验与调度，不直接执行外部进程。
- `ProviderAdapter` 统一接口见 `app/providers/base.py`；新增平台 = 适配器子类 + 在 `registry.ADAPTERS`/`PROVIDER_KINDS` 注册 + 在 `providers.py` 的 `AUTH_MODES_BY_KIND` 加认证方式。
- 事件先落库再经 `EventBus` 广播；WebSocket 只是变更信号，REST 拉取权威状态。
- 外部命令一律参数数组、无 shell；验证命令必须通过 `command_guard`。
- 凭据只写 keyring/vault，DB 只存 `credential_ref`；日志、事件、错误统一脱敏。
- 不自动 `git push`；合并前检查脏工作区；冲突时中止并保留 worktree。
- 数据库变更：改 `app/models.py` → `alembic revision --autogenerate -m "..."`；不要手改已提交迁移。
- 测试：`conftest.py` 设置 `QF_DATA_DIR=\.tmp\pytest-data\data`、`QF_SECRET_BACKEND=vault`、`QF_MOCK_STEP_DELAY=0.01`；E2E 用 Mock 账号场景注入。
- 注释/文档/错误信息以中文为主；提交信息采用 conventional commits（见 §5）。

### 4.3 不要做的事
- 不修改 `frontend/`（除非用户明确要求）；不要提交 `node_modules/`、`dist/`、`.venv/`、`.tmp/`、`.workbuddy/`。
- 不提交真实密钥/令牌到 `.env`、示例或测试；不修改已发布迁移。
- 不伪造测试通过：改完必须实际运行对应测试并贴出结果。
- 不把 `docs/screenshots/*.miora` 或根目录 `查看项目配额信息.miora` 这类未跟踪物料当代码提交（当前未跟踪）。

---

## 5. Git 与 PR 流程

- 分支：`main`（基线 `587bb78`）；工作分支 `feat/desktop-workbench`（当前，已跟踪 `origin/feat/desktop-workbench`）。
- 提交前：`git status` 检查只包含预期文件；不提交 `.tmp`、`.workbuddy`、`.miora`、本地产物。
- 提交格式：`fix(backend): …` / `feat(backend): …` / `test(workbench): …` / `chore: …` / `docs: …`。
- 推送前确认用户意图；**不执行 `git push --force`**。远端 `origin` = `https://github.com/MajorYun/QuotaForge.git`。
- PR：分支 → `main`，正文写清变更摘要、验证命令与结果、已知限制（如真实 CLI 未验证）。
- 注意：GitHub 仓库对象格式不可更改；若远端是 SHA-256 仓库无法推送本地 SHA-1 历史，只能新建 SHA-1 仓库（已处理：用户新建了 SHA-1 仓库）。

---

## 6. 验证清单（交付前）

1. `cd backend && python -m pytest -q` → 全绿（当前基线 **142 collected**，以实际运行结果为准；若本机安全沙箱拦截 `wmic`/`reg` 或批量删除临时文件，可分模块运行，或加 `--basetemp="$TEMP/qf-basetemp"` 指向仓库外固定目录）。测试项目目录位于系统临时目录（不在仓库内），避免继承本仓库 `.git` 导致提交穿透。
2. 改动涉及引擎/额度/适配器时，跑 `test_quota_service.py`、`test_quota_model.py`、`test_e2e_flow.py`、`test_failure_scenarios.py`、`test_workbench_ext.py` 中相关项；改动能力/安全中心时跑 `test_capability_security.py`、`test_extensions_mcp.py`、`test_security_policy.py`。
3. 修改端点/序列化/WS 后：同步更新 `docs/API.md`（端点表、枚举、对象字段、WS type）。
4. 修改启动/环境变量/依赖：同步 `.env.example`、`README.md`、`docs/DEPLOYMENT.md`、`backend/requirements.txt`。
5. 交付说明：列出变更文件、命令结果、已知限制。

---

## 7. 关键业务规则（改动前必看）

### 7.1 额度与预算
- 统一额度模型：`QuotaBlock` / `QuotaSnapshot`（`services/quota_model.py`）；`quota_source` 仅允许 `provider_reported`、`manual`、`estimated`、`simulated`。
- Codex：官方 App Server JSON-RPC（`codex app-server`）→ `initialize`、`initialized`、`account/read`、`account/rateLimits/read`，监听 `account/rateLimits/updated`（稀疏推送用 `_deep_merge` 合并）；5h/周窗口由官方返回，不硬编码套餐；审批默认 `decline`（`config.approval_policy` 可调，fail-closed 不自动放行）。
- WorkBuddy：`codebuddy -p --output-format stream-json`，`_meta.codebuddy.ai/sessionCost` 解析真实积分；没有官方余额查询接口 → 余额未知/手动补录，绝不编造。
- Mock 平台不参与官方同步；账号级预算/额度耗尽暂停（`quota_exceeded`），用户批准后 `POST /tasks/{id}/budget-overrun` 才可继续。预算审批带 `scope`：`task`（默认）只解除该任务预算、绝不写账号开关；`account` 才写入 `account.config.budget_overrun_approved` 并解除账号预算；非法 scope 返回 400；账号预算检查在 `engine._budget_block`，任务/账号预算独立。
- **禁止跨平台绕过限额**；耗尽后只能在同一平台内做合法重新分配：`GET /tasks/{id}/reassign-candidates` → `POST /tasks/{id}/reassign`。
- 调度前按 `account_priority` 评分；同步触发点：启动（lifespan `quota_service.bootstrap`）、任务结束（`sync_after_run`）、App Server 推送（`persist_rate_limits_push`）、手动刷新（`POST /accounts/{id}/quota/sync`）。不做高频轮询。
- 新增端点（已实现，详见 `docs/API.md` 需同步）：`GET /api/quota/center|filters|detail|snapshots`、`GET/PUT /api/accounts/{id}/quota[/blocks]`、`POST /api/accounts/{id}/quota/sync`、`POST /api/tasks/{id}/reassign`、`GET /api/tasks/{id}/reassign-candidates`、`POST /api/tasks/{id}/budget-overrun`；WS 事件 `quota_update`、`quota_alert`。

### 7.2 引擎与 Git
- 任务状态：`draft/pending/running/auditing/awaiting_approval/rework/quota_exceeded/blocked/paused/done/failed/cancelled`。
- 每个可写任务使用独立 worktree（`<project>/.quotaforge/worktrees/task-<id>`）与分支 `qf/task-<id>`；路径越权回退；审批后 `--no-ff` 合并；冲突/脏工作区返回 409 并保留现场。
- 重启恢复：`running/auditing` → `pending` 并写 `recovery` 事件，优先 `resume_task`（Mock 检查点 / Codex `turn/resume` / WorkBuddy `-r`）。
- 审计：`reviewer` 角色独立调用，要求 JSON 结论；解析失败转人工验收，不臆断。
- 未知/未验证能力：本机未登录 WorkBuddy 时返回 `auth_expired`；Codex 真实验证依赖本机登录与 `codex` CLI。

### 7.3 扩展中心（MCP）
- `/api/extensions/*` 只支持 stdio MCP；注册状态初始 `unknown`（不乐观），必须 `POST /api/extensions/mcp/{id}/check` 真实握手通过（`status=connected`）才会被注入。
- 密钥类 env 走 `SecretStore`，任何接口不得回显值或引用（只回 `env_keys`）；`config` 导出只给 `codex_toml` 与变量名。
- 角色 `allowed_tools` 用 `mcp:<server>` / `mcp:<server>:<tool>` / `mcp:<server>:<prefix*>` 声明；只有 `enabled` + `connected` + 来源门禁通过才注入任务卡片与 Codex `config.mcp_servers.<name>`。
- 修改 command/args/cwd/env 必须把状态重置为 `unknown` 并清空 `tools`；`skills` 在 `extensions/summary` 如实报告 `read_only`（只读清单可用、安装/更新不可用），`connectors` 如实 `unavailable`。
- 连接检查会在本机真实启动子进程（等效执行注册命令）：测试只用 `tests/fake_mcp_server.py`，不要注册/运行不可信命令。

### 7.4 能力中心与安全中心
- 专家 = `ROLE_TEMPLATES` 6 个内置模板 + `roles` 表真实角色；创建/编辑/复制专家均写 `RoleVersion` 快照（`PATCH /api/experts/{id}` 支持 `note`）；无模板分类如实标注 `has_template=false` 与原因。
- 工具词表 `EXPERT_TOOL_KEYS` 必须覆盖 `ROLE_TEMPLATES.allowed_tools` 全部真实取值（`test_expert_tool_vocabulary_covers_role_templates` 强制校验）。
- Skills 只读：`GET /api/skills/{key}/file` 与 `/attachments` 仅限本机真实技能目录内（仓库 `.workbuddy/skills` 或 `~/.workbuddy/skills`），路径白名单 + UTF-8 + 1MB 上限；`status` 每次实时探测，未找到文件不得报 `installed`。
- 来源启用门禁（`services/policy.py` 纯函数，后端强制）：`trusted_builtin/reviewed` 允许；`pending/unknown` 需有效 `source.enable` 审批（`target=来源名`、`state=approved`、未过期），放行时写 `source.enable` 审计事件；`disabled/risk` 硬拒绝。`MCP` 服务器通过 `source_id` 绑定来源，创建/更新启用与引擎注入链路均执行该门禁（fail-closed）。
- 操作审批：`/api/security/approvals`（GET/POST）+ `/approvals/{id}/decide`；仅 `pending` 可决策，已处理/过期 409；`action` 仅允许 `source.enable|mcp.enable|extension.install|tool.run`。
- 审计事件：`GET /api/security/events` 为 SQL 过滤 + `before_id` 分页（`total` 是过滤后总数，`query` 为字面 LIKE、通配符已转义）；`GET /api/security/events/export?format=csv|json` 导出同样脱敏，CSV 防公式注入；`POST /api/security/sources/{id}/quarantine` 立即 disabled+locked 并写 danger 审计事件。
- 权限交集：`policy.permission_gaps(granted, required)` / `intersect_permissions`（支持 `*`、`files.*`）为纯函数；任务执行链路的逐工具强制尚未接入，属后续迭代。

- 技能管理：内置技能（仓库/用户目录）只读，`status` 每次实时探测；托管技能（`SkillRecord`，`services/skill_manager.py`）支持安装/导入/导出/更新/回滚/卸载/写入 SKILL.md/版本 diff/启用范围/专家绑定（`skill:<key>`），写入带 sha256 冲突检测与版本快照。
- 受守卫的平台扩展（`tests/test_platform_ext.py`）：扩展目录/安装按来源 `review_state` 门禁；连接器凭据走 SecretStore（工具执行注入尚未接入任务链路）；Git 写操作（stage/commit/push/PR）需显式确认并写审计日志；Python pdb 调试桥（start/command/stop/session）；来源版本/diff/回滚/文件清单；MCP 配置版本与 diff。

### 7.5 当前已知限制
- 真实 Codex/WorkBuddy 调用需在装有 CLI 且已登录的机器上验证；WorkBuddy 无官方余额 API。
- NSIS 安装包未产出（便携版可用，见 `docs/FRONTEND-DESKTOP.md`）。
- MCP 仅支持 stdio，不支持 HTTP/SSE 远程传输。
- 本地单用户、无鉴权，仅监听 `127.0.0.1`；不可暴露公网。
- 真实 Codex MCP 注入依赖 `codex` CLI 的 `mcp_servers` 配置字段；本机未安装 `codex`，仅通过配置结构断言验证，未做真实 Codex 调用。
- 连接器工具执行注入任务链路、任务执行链路逐工具权限交集强制、来源签名校验流水线尚未实现；内置技能保持只读（托管技能可写）。

---

## 8. 重要文档索引

- `README.md` — 项目概览、快速开始、真实平台接入、测试
- `ARCHITECTURE.md` — 架构、数据模型、状态机
- `docs/API.md` — REST/WS 契约（前端对接以它为准）
- `docs/DEPLOYMENT.md` — 中文部署、环境变量、真实平台接入与排错
- `docs/FRONTEND-DESKTOP.md` — 前端与 Tauri 桌面端说明
- `docs/PROJECT-STATUS.md` — 项目开发状态盘点（后端/前端已做与未做、仓库整理事项、优先级建议）
- `ROADMAP.md`、`SECURITY.md`、`.env.example`、`examples/`


## Dot RC1

Delegated execution changes require test_delegation.py alongside runtime and desktop bridge tests. Never exercise this path against a live profile.

Windows 签名更新候选的部署和验收见 [SIGNED-UPDATES](docs/SIGNED-UPDATES.md)。

CEO v2 的授权、撤销、双审和配对测试见 [CEO-V2](docs/CEO-V2.md) 与 backend/tests/test_ceo_v2.py。仅用临时密钥、隔离 Git 和模拟提供方。
