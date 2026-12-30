# QuotaForge 架构说明

> 2026-12-30 更新见 [Windows 验收记录](docs/WINDOWS-ACCEPTANCE.md)。下文早期里程碑的完成情况以该记录为准。

## 1. 设计目标与约束

QuotaForge 是一个**本地优先的模块化单体**应用：

- 单进程 FastAPI 服务 + 后台 `asyncio` 调度协程 + SQLite（async SQLAlchemy） + 本地 Git；
- 默认只绑定 `127.0.0.1`，不引入消息队列、微服务、容器编排等不必要基础设施；
- 普通程序实现调度与状态机，**不依赖 LLM 做轮询**；模型只在「执行任务 / 独立审计 / 可选规划」时被调用；
- 所有对平台的操作都通过平台官方 CLI / SDK / HTTP 接口，不逆向私有接口，不复制令牌，不做账号轮换规避限额；
- 平台不支持的能力显式标记 `unavailable`，不伪造模型列表、额度或执行结果；
- 凭据只保存在系统安全存储（keyring）或加密本地 vault，数据库中只有引用。

## 2. 总体结构

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 前端工作台（独立前端工作流维护；React + TS + Vite + Tailwind）                 │
│  REST /api/*   +   WebSocket /api/ws（任务事件、状态、用量实时推送）            │
└───────────────────────────────┬──────────────────────────────────────────────┘
                                │ HTTP(JSON) / WS（仅 127.0.0.1）
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ FastAPI 应用层  app/main.py + app/api/*                                      │
│  providers / accounts / models / teams / roles / projects / plans / tasks    │
│  artifacts / usage / dashboard / settings / ws                               │
├──────────────────────────────────────────────────────────────────────────────┤
│ 编排引擎  app/services/engine.py（单例 Engine，进程内 asyncio 循环）           │
│  ├─ 调度循环（0.4s tick + 状态变化即时唤醒）：DAG、并发、路径冲突、额度预检       │
│  ├─ 任务执行：worktree → ProviderAdapter 事件流 → 提交 → 允许路径校验            │
│  ├─ 验证：真实命令（command_guard）+ 交付物检查 + 执行方自检                    │
│  ├─ 审计：reviewer 角色独立模型调用（JSON 结论）→ 通过/返工/人工                │
│  ├─ 合并：脏工作区保护、--no-ff 合并、冲突中止并保留工作区                      │
│  ├─ 恢复：启动时 interrupted run → pending(resume_requested) → resume_task    │
│  └─ 用量：每次事件流中的 usage 落库，按账号/角色/项目/模型聚合                  │
├──────────────────────────────────────────────────────────────────────────────┤
│ 适配器层  app/providers/  （统一 ProviderAdapter 接口）                         │
│  ├─ MockAdapter（离线模拟，全能力，场景注入：test_fail_once 等）                 │
│  ├─ CodexAdapter（官方 codex app-server JSON-RPC + 推送；旧版 exec --json 回退）│
│  ├─ WorkBuddyAdapter（官方 codebuddy CLI：-p --output-format stream-json，解析 sessionCost）│
│  └─ OpenAICompatibleAdapter（/models、/chat/completions SSE 流式）             │
├──────────────────────────────────────────────────────────────────────────────┤
│ 本地资源层                                                                    │
│  ├─ SQLite：providers/accounts/models/teams/roles/role_versions/plans/tasks/  │
│  │           task_runs/task_events/artifacts/usage_records/approvals/settings │
│  ├─ 用户本地 Git 项目 + .quotaforge/worktrees/task-<id>（qf/task-<id> 分支）   │
│  ├─ 密钥存储：OS keyring 或 Fernet 加密 vault（~/.quotaforge/vault.enc）       │
│  └─ Mock 会话检查点：~/.quotaforge/mock_sessions/（仅模拟恢复用）              │
└──────────────────────────────────────────────────────────────────────────────┘
```

## 3. 目录与模块职责

| 模块 | 职责 |
| --- | --- |
| `app/config.py` | `QF_*` 环境变量配置；数据目录、数据库 URL、并发、超时、Mock 步进延迟、CORS、前端 dist 路径 |
| `app/db.py` / `app/models.py` | 异步引擎、会话工厂、ORM 模型（SQLAlchemy 2.0） |
| `app/main.py` | 应用组装、Alembic 迁移、种子数据、Engine 生命周期、异常映射、可选静态托管 `frontend/dist` |
| `app/api/*.py` | 参数校验（Pydantic）、权限/状态校验、调用 Engine、查询与序列化；不直接执行外部进程 |
| `app/services/engine.py` | 调度器、执行/测试/审计/合并状态机、暂停/恢复/取消/重试、重启恢复、用量记账、额度暂停/预算审批/同平台重分配/额度告警 |
| `app/services/quota_service.py` | 官方额度同步（启动/任务后/手动/App Server 推送持久化）、统一额度块写入与快照、`quota_view` |
| `app/services/quota_model.py` | 额度规范化（Codex rateLimits → 百分比窗口/点数/重置权益）、稀疏推送深合并、账号额度视图派生（low/expiring）、调度优先级评分 |
| `app/services/planner.py` | 规则规划（确定性 DAG）、LLM 规划结果校验、DAG 环检测/拓扑排序 |
| `app/services/prompts.py` | 6 个内置角色模板及真实系统提示词、任务状态清单 |
| `app/services/git_ops.py` | Git 子进程封装（参数数组）、仓库初始化/导入、worktree、提交、diff、回退、合并 |
| `app/services/worktree.py` | 纯函数：路径规范化、允许路径匹配、并行路径冲突、交付物检查、成果类型判定 |
| `app/services/usage_calc.py` | 纯函数：账号额度计算（unknown ≠ 0）、用量聚合 |
| `app/command_guard.py` | 验证命令解析/白名单/危险模式拒绝、脱敏环境变量、超时与进程树终止 |
| `app/secrets_store.py` | keyring / 加密 vault、凭据引用、日志与事件脱敏 |
| `app/providers/base.py` | `ProviderAdapter` 抽象接口、`TaskRequest` 任务卡片、能力/连接/用量数据结构 |
| `app/providers/codex.py` / `codex_appserver.py` | Codex App Server 池化会话（JSON-RPC 请求路由、slot 级 `account/rateLimits/updated` 监听、审批 fail-closed）、旧版 `exec --json` 回退 |
| `app/providers/workbuddy.py` / `mock.py` / `openai_compatible.py` / `registry.py` | 其余平台适配器与平台元数据注册 |
| `app/events.py` | 进程内 pub/sub 事件总线（WebSocket 订阅） |

## 4. 数据模型（ER 摘要）

```
Provider 1─* Account
Provider 1─* Model
Team 1─* Role 1─* RoleVersion
Provider/Account/Model 0..1 ← Role（可空绑定，全有或全无）
Project *─1 Team
Project 1─* Plan 1─* Task
Task *─1 Role；Task 自引用多对多 depends_on（JSON 存任务 id 数组）
Task 1─* TaskRun（每次 execute/audit 尝试一行）
Task 1─* TaskEvent（日志/工具/测试/审计/状态等全部事件）
Task 1─* Artifact（按路径版本化的成果文件，含 sha256/size）
Task 1─* Approval（审批/驳回/重分配/超预算审批记录）
UsageRecord *─1 Account/Provider/Model/Role/Task/Project（可空）
QuotaBlock *─1 Account/Provider（统一额度块：percent_window/credits/tokens/money，按 block_key 唯一）
QuotaSnapshot *─1 Account/Provider（额度块历史快照）
MCPServer（stdio MCP 服务器注册表；可选 source_id 绑定可信来源）
TrustedSource（可信来源治理记录：review_state/signature_state/scan_state/permissions）
SecurityAuditEvent（追加写安全审计日志，写入与读取双向脱敏）
SecurityApproval（操作审批授予：action/target/scope/state/expires_at，供策略层校验）
AppSetting（运行时可调设置）
```

关键设计：

- **Task 持久化全部调度状态**：状态、反馈列表、测试报告、审计报告、分支、worktree 路径、会话 id、重试次数、base commit。进程重启不丢任何现场。
- **TaskEvent 追加写**：所有 Agent 事件、状态变更、重试、合并动作都有序落库，并经 WebSocket 广播。
- **Account.quota_\***：`quota_limit`（可为空 = 未知）、`quota_used_manual`、`quota_unit`、`quota_source`；系统实时计算 `used = manual + Σ 记录的用量`（按单位选择 credits / cost_usd / tokens）。第二阶段的 `QuotaBlock`/`QuotaSnapshot` 由 `quota_model.account_quota_view` 汇总为统一 `quota` 对象（`blocks` 优先于旧标量字段；`remaining` 取最紧的百分比窗口）。
- **Role 版本化**：每次 PATCH 自增 `version` 并把完整快照写入 `role_versions`；支持复制与恢复任意历史版本。`/api/experts` 的创建/编辑/复制同样写入 `RoleVersion` 快照。
- **来源启用门禁（策略执行层）**：`services/policy.py` 为纯函数策略层——`trusted_builtin/reviewed` 来源可直接启用；`pending/unknown` 需存在针对该来源的有效 `source.enable` 审批；`disabled/risk` 硬拒绝。MCP 服务器绑定 `source_id` 后，创建/更新启用与引擎注入链路（`context_for` / `usable_servers_for_role` / `codex_mcp_config`）均执行该门禁，失败即不注入（fail-closed）。

## 5. 统一 ProviderAdapter 接口

```python
class ProviderAdapter:
    async def get_capabilities() -> dict[str, "available"|"unavailable"]
    async def discover_models() -> list[ModelInfo]            # 不支持 → CapabilityUnavailable
    async def check_connection() -> ConnectionResult
    def  start_task(request: TaskRequest) -> AsyncIterator[ProviderEvent]
    def  stream_events(session_id) -> AsyncIterator[ProviderEvent]
    def  resume_task(request: TaskRequest) -> AsyncIterator[ProviderEvent]
    async def cancel_task(session_id) -> bool
    async def get_usage(since=None) -> dict
```

- **事件模型**：`ProviderEvent(type, message, data, level)`，核心类型：`session`、`thinking`、`log`、`message`、`tool`、`file_changed`、`test_result`、`usage`、`result`、`error`。错误事件带 `data.code`（`quota_exceeded`/`auth_expired`/`rate_limited`/`timeout`/`provider_crashed`/`provider_error` 等）。
- **任务卡片 `TaskRequest.task_card()`**：只发送任务标题/描述/目标/验收标准/允许路径/交付物/验证命令/工作目录/重试次数/推理等级/可用工具 + 依赖任务摘要 + 上轮反馈（测试失败、审计意见、用户驳回）+（审计时）截断 diff 与测试结果。**不发送整仓与全部历史日志**。
- **能力矩阵（如实）**

| 能力 | mock | codex | workbuddy | openai_compatible |
| --- | --- | --- | --- | --- |
| discover_models | ✅ | ❌ 无官方列表命令，手动添加模型 | ❌ | ✅ `GET /models` |
| check_connection | ✅ | ✅ `--version` + `login status` / 凭据检查 | ✅ `--version`（登录态在首次任务验证） | ✅ `GET /models` |
| start_task / stream_events / cancel_task | ✅ | ✅ | ✅ | ✅（仅文本，不直接改文件） |
| resume_task | ✅ 检查点恢复 | ✅ `codex exec resume <id>` | ✅ `codebuddy -p -r <id>` | ❌ 单次请求 |
| get_usage（余额） | 返回模拟说明 | ❌ 不提供 → 用量取自 `turn.completed` | ❌ → 用量取自 result 事件 + 手动补录 | ❌ → 单次响应 usage |

- **Codex App Server（主路径）**：`codex app-server` 以逐行 JSON-RPC 通信：`initialize`→`initialized`、`account/read`、`account/rateLimits/read`、`model/list`、`thread/start`、`turn/start`、`thread/resume`、`turn/interrupt`；服务端推送 `account/rateLimits/updated`（稀疏更新，`_deep_merge` 合并）、`turn/completed`、`item/*`、`thread/tokenUsage/updated`。审批请求默认 `decline`（fail-closed），`config.approval_policy=accept_in_workspace` 时仅自动批准工作区内命令。宿主按 `host_key(binary, provider, account, CODEX_HOME)` 池化，slot 级监听器只把推送写到对应账号并广播 `quota_update`。旧版 CLI 自动回退 `codex exec --json --sandbox workspace-write -C <worktree> -m <model> -c model_reasoning_effort=<level> <prompt>` / `codex exec resume`（回退模式 `get_usage` 不可用）；`api_key` 模式仅向子进程注入 `CODEX_API_KEY`，订阅登录走 `CODEX_HOME`（多账号隔离通过账号 `config.codex_home` 指定独立目录）。沙盒模式只允许 `workspace-write` / `read-only`。
- **WorkBuddy CLI 调用**：`codebuddy -p --output-format stream-json --model <model> --permission-mode <auto|acceptEdits|dontAsk|default|plan> [--effort <level>] [--add-dir <dir>] --append-system-prompt <角色提示词> <任务卡片>`；续跑 `-r <session-id>`。从 `system`/`usage_update` 的 `_meta.codebuddy.ai/sessionCost` 解析真实会话积分（`credits`/`hasCredits`/`creditStatus`），`result` 解析 `usage`/`modelUsage`/`session_id`/`is_error`；CLI 未上报积分则按未知处理。连接检查做一次非交互登录探测，未登录返回 `auth_expired`。不允许 `bypassPermissions` / `-y`。
- **OpenAI-compatible**：`POST /chat/completions`，`stream: true`（可配），`stream_options.include_usage`；从最后一块读取 `usage`；`pricing` 配置后按百万 token 单价计算 `cost_usd`；401/403 → `auth_expired`，429/5xx/超时可重试。

## 6. 编排流程与状态机

```
需求(自然语言)
  → POST /projects/{id}/plans        [规则规划 或 architect+openai-compatible 的 LLM 规划]
  → Plan.status = draft, Task.status = draft
  → POST /plans/{id}/confirm         校验 DAG/角色/路径 → Task.status = pending
  → Engine 调度（普通程序循环）
       ├─ 选择可运行任务：依赖已满足(done/awaiting_approval)、平台/账号/模型可用、
       │   账号未过期未停用、额度/预算未耗尽、全局/账号/角色并发未满、不与运行中任务路径重叠
       ├─ Task.status = running → 创建/复用 worktree → adapter.start_task / resume_task
       ├─ 事件流 → TaskEvent 落库 + WebSocket 广播 + usage 记录
       ├─ 结束：提交 worktree → diff → 越权路径回退 → 交付物检查 → 真实验证命令
       ├─ 验证失败：retry_count < max_retries → rework（带失败摘要）否则 failed(tests_failed)
       ├─ 验证通过：查找同团队 reviewer 角色 → Task.status = auditing → 独立审计
       │     ├─ verdict=pass → awaiting_approval
       │     ├─ verdict=rework 且可重试 → rework（反馈审计问题）
       │     ├─ verdict=rework 且不可重试 → failed(audit_rejected)
       │     └─ 审计输出无法解析 / 审计调用异常 → awaiting_approval（转人工验收）
       └─ 用户审批 POST /approve → 合并到基准分支 → done（清理 worktree/分支）
```

状态迁移要点：

- `rework` 是**等待被调度再次执行**的中间状态；`retry_count` 限制自动返工次数（初始执行 + 最多 `max_retries` 次重试）。`max_retries` 可被 `PATCH /tasks/{id}` 调整，`POST /retry` 会放宽一次上限。
- `paused`：保留 `session_id`、worktree、事件；恢复时置 `pending` 并标记 `resume_requested`，调度器优先走 `resume_task`（平台不支持则自动回退为新会话）。
- `quota_exceeded` / `blocked`：非终态。额度恢复（补录/调整额度）或重新登录/检查连接后，调用 `/resume` 恢复。前置依赖失败/取消时下游任务转 `blocked(dependency_blocked)`，依赖修复后恢复。
- `awaiting_approval` 视为**依赖已满足**：后续任务无需等待每个前置任务合入即可继续，便于「开发 / 美术并行，随后测试 / 文档」；合并仍逐个需要用户审批，冲突在合并时被安全拦截（`merge_conflict`，工作区保留，可取消或解决后 `/merge`）。
- 终态：`done`、`failed`、`cancelled`。

### 6.1 调度与并发

- 调度循环 tick 0.4s，任何状态变化（API 操作、任务结束）通过 `notify()` 即时唤醒；**不调用任何 LLM**。
- 并发约束：`max_parallel`（全局，默认 2，可运行时修改）、`account.max_concurrency`、`role.max_concurrency`。
- 路径冲突：`paths_overlap(allowed_paths)` 基于目录/文件作用域判断，两个写域重叠的任务不会同时运行（串行化）。
- 预算：任务开始前检查该任务累计 `credits` 是否达到 `budget_limit`，达到则置 `quota_exceeded(budget_exhausted)`。
- 账号级额度：预算前检查 `limit != null && remaining <= 0` 或 `account.status == quota_exceeded`，把该账号下所有未完成任务（含等待依赖的）统一置 `quota_exceeded`，恢复后由用户逐任务 `/resume`。

### 6.2 Worktree 隔离与安全合并

- 每个任务：`<project>/.quotaforge/worktrees/task-<id>`，分支 `qf/task-<id>`，基于 `task.base_commit`（计划确认时基准分支 HEAD，或项目基准提交）。
- `.quotaforge/` 写入 `.git/info/exclude`，不会污染用户仓库的 `.gitignore` 或提交记录。
- 执行结束：`git add -A && git commit`（仅 worktree 分支）→ 计算相对 `base_commit` 的变更文件 → `find_violations` 找出不在 `allowed_paths` 的路径 → `git checkout base -- path`（新文件则删除并移出索引）后追加一次回退提交 → 记录 `scope_violation` 事件。
- 合并（审批后）：要求主工作区**无未提交修改**（否则 409 `dirty_worktree`，不覆盖用户改动）；切到基准分支后 `git merge --no-ff --no-edit -m "qf: merge <title> (#id)"`；失败即 `git merge --abort` 并置 `failed(merge_conflict)`，保留分支与 worktree 供人工检查；成功后更新 `project.base_commit`、清理 worktree 与分支。
- **没有任何 git push 代码路径**；远程推送只能由用户在自己的仓库中手动执行。

### 6.3 重启与异常恢复

- 正常关闭（`Engine.stop()`）：取消活跃任务 → 运行时把 run 标记 `interrupted`、task 置 `pending` 并保留 `session_id` / `resume_requested=True` / worktree / 事件。
- 崩溃后启动（`Engine.recover()`）：把所有 `TaskRun.status == running` 标记 `interrupted`，把 `Task.status in (running, auditing)` 置 `pending` 并写 `recovery` 事件；已有事件、成果文件、分支、检查点都保留。
- 调度器下一轮用**同一 `session_id`** 调 `resume_task`（Mock 从会话检查点续跑；Codex / WorkBuddy 用官方 resume 命令续跑会话）；平台不支持恢复时自动开新会话重新执行，仍受重试上限保护。
- 适配器/CLI 异常映射：`quota_exceeded` → 暂停并标记账号；`auth_expired` → 阻塞并标记账号；超时/限流/崩溃/连接错误 → 有限自动重试；配置错误/能力不支持 → 直接失败并说明原因。

### 6.4 独立审计

- 审计由团队中 `template_key == reviewer` 的角色执行（与执行角色分离；若执行角色本身是审计员则跳过自动审计转人工）。
- 审计请求 `mode="audit"`：系统提示词为审计员角色提示词；用户消息为任务卡片 + 截断 diff（14k 字符）+ 精简测试报告 + 审计轮次 + 既有反馈。
- 审计员必须输出 JSON：`{"verdict":"pass|rework","summary":"…","issues":[{"severity":"critical|major|minor","file":"…","message":"…"}]}`。解析失败不臆断，转人工验收。
- 仅 `critical/major` 问题触发返工，问题清单注入任务 `feedback`，返工后重新执行→验证→审计（轮次递增）。
- 审计消耗记入审计员角色、账号与模型。

## 7. 规划器

- **规则规划（确定性、离线可用）**：生成 5 个任务的 DAG：架构设计（architect，`docs/`）→ 核心实现（developer，`src/`）与视觉素材（art_director，`assets/`）并行 → 自动化测试（qa，`tests/`，依赖实现）与发布文档（release_engineer，`docs/`，依赖实现+素材）。每个任务带验收标准、允许路径、交付物、真实验证命令（`python -m py_compile <deliverable>`）、预算与重试上限。写入路径互不重叠，天然满足并行隔离。
- **LLM 规划**：当 `architect` 角色绑定 `openai_compatible` 平台且账号可用时，用架构师系统提示词调用模型生成任务计划 JSON；服务端严格校验：角色模板合法、允许路径与交付物不含穿越、验证命令通过命令守卫、`depends_on` 为合法下标且构成无环 DAG、`allowed_paths` 非空、团队存在对应角色。任一不满足则回退规则规划并将原因写入 `plan.warnings`。规划消耗记入架构师角色的用量记录。
- 计划确认前可人工编辑任务（标题、描述、允许路径、交付物、验证命令、依赖、角色、预算、重试上限）或追加/删除任务；确认时再次校验 DAG 与角色/路径。

## 8. 额度优化设计

1. **调度器不含 LLM**：轮询、依赖判断、并发控制、路径冲突检查、超时、重试均为普通代码，零额度消耗。
2. **结构化上下文**：执行方只收到任务卡片、依赖摘要、失败/审计反馈；审计方只收到 diff、测试摘要与验收标准；不重发整仓或全量日志。
3. **角色分层**：高推理等级绑定强模型用于架构与审计；实现/测试/文档可绑定更经济的模型或账号（同一团队可按角色混用 Mock、Codex、WorkBuddy、兼容 API）。
4. **模型调用节点收敛**：仅在「任务执行、独立审计、可选规划」调用模型；测试失败返工由确定性规则驱动并受 `max_retries` 限制，不无限循环。
5. **用量可观测**：每次调用记录 tokens / credits / cost / 来源 / 是否估算，可按平台、账号、角色、项目、模型聚合；余额未知保持未知；不承诺固定节省比例。
6. **额度保护与合法调整**：账号额度不足或任务预算耗尽即暂停，不绕过平台限制；耗尽时将同平台其他可用账号作为候选（`account_priority` 评分），用户批准后重新分配；超预算须用户审批（`budget-overrun`）；支持手动补录官方控制台数据（手动块与官方块 `merge` 共存）；低额度/即将到期通过 `quota_alert` 提醒。
7. **额度同步不做高频轮询**：仅启动、任务/审计结束、Codex App Server 推送与手动刷新四个触发点；未知余额保持未知。

## 9. 实时通道

- `EventBus` 进程内发布/订阅；每个 WebSocket 连接一个队列（最大 1000，满则丢弃最旧）；20 秒无消息发 `ping`。
- 事件均先落库再广播（`task_event`、`task_status`、`usage` 等），因此前端可以用 WebSocket 做「变更信号」、用 REST 拉取权威状态，也可以在实时工作台直接按 `event.id` 追加去重。
- 前端由独立工作流实现；后端不依赖前端，静态托管 `frontend/dist` 为可选能力（存在 `index.html` 时启用 SPA 回退）。

## 10. 扩展点

- **新增平台**：在 `app/providers/` 实现 `ProviderAdapter` 子类 → 在 `registry.ADAPTERS` 与 `PROVIDER_KINDS` 注册元数据/配置字段 → 在 `providers.py` 的 `AUTH_MODES_BY_KIND` 添加认证方式。无需改动调度器。
- **新增角色模板**：在 `services/prompts.py` 的 `ROLE_TEMPLATES` 增加条目；`teams.py` 的 `TEMPLATE_PREFS` 可配置模型能力偏好。
- **新增运行时设置**：`services/seed.py` 的 `DEFAULT_SETTINGS` + `schemas.SettingsUpdate` + `engine._setting` 读取。
- **新增 MCP 工具服务**：在「扩展中心」注册 stdio 服务器（或调用 `POST /api/extensions/mcp`）并 `check` 握手；在角色 `allowed_tools` 增加 `mcp:<server>` 或 `mcp:<server>:<tool|prefix*>` 完成绑定。引擎 `_with_mcp_context` 只注入 `enabled` 且 `status=connected` 的服务器；Codex 适配器通过 `thread/start|resume`、`turn/start` 的官方 `config.mcp_servers.<name>` 传递，参数经 `python -m app.services.mcp_client --server <name>` 转发并解析本机加密密钥。
- **数据库变更**：修改 `models.py` 后执行 `alembic revision --autogenerate -m "..."`，应用启动会自动 `upgrade head`。

## 11. 已知限制

- Codex App Server / WorkBuddy 适配器尚未在本机用真实账号验证（CLI 未安装或未登录）；首次真实使用请先执行「检查连接」，并按 `docs/DEPLOYMENT.md` 排错。
- WorkBuddy 多账号只能依赖官方 CLI 自身的登录态（当前按操作系统用户隔离）；Codex 多账号可通过账号 `config.codex_home` 指向不同 `CODEX_HOME` 实现。
- OpenAI-compatible 适配器只能生成文本（规划/审计/文档），不能直接修改仓库文件；若将其绑定到 `developer` 等需要写文件的任务角色，交付物检查会失败并如实报告。
- 验证命令的隔离强度为：参数数组（无 shell）+ 二进制白名单 + 危险模式拒绝 + 脱敏环境变量 + 工作目录 + 超时与进程树清理；Windows / Linux 上未使用容器或 seccomp，不在操作系统层面做文件系统级沙箱（CLI 自身的沙盒由平台提供，如 Codex 的 `workspace-write`）。
- MCP 扩展仅支持 `stdio` 传输（不实现 HTTP/SSE 远程传输）；`skills` / `connectors` 在扩展中心如实标记为 `unavailable`，没有接口。MCP 连接检查会在本机真实启动子进程，等效于执行所注册的命令——只注册可信的服务器。
- 本地单用户应用，没有登录鉴权；请保持仅监听 `127.0.0.1`。
- 依赖项 `awaiting_approval` 视为已满足意味着下游任务基于计划基准提交而不是前置任务的未合并分支执行；跨任务共享文件若发生冲突会在合并阶段被安全拦截，需要人工处理或调整路径规划。
