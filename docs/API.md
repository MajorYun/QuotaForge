# QuotaForge API 契约

- Base URL：`http://127.0.0.1:8765`
- 所有接口前缀：`/api`
- OpenAPI / Swagger UI：`GET /docs`，OpenAPI JSON：`GET /openapi.json`
- 请求/响应均为 `application/json; charset=utf-8`（成果原始内容接口除外）
- 错误响应统一为：`{"detail": "中文错误说明", "code": "可选错误码"}`；HTTP 状态码：`400` 参数/业务错误、`404` 不存在、`409` 状态冲突（如合并冲突、脏工作区）、`422` 请求体校验失败
- 时间格式：ISO-8601 UTC，带 `Z` 后缀（例如 `2026-12-29T04:10:00Z`）
- 鉴权：本地单用户应用，仅监听 `127.0.0.1`，不提供登录鉴权；不要将端口暴露到公网

## 枚举

**任务状态 `task.status`**

| 值 | 中文 | 列组（看板建议） |
| --- | --- | --- |
| `draft` | 待规划 | 待规划 |
| `pending` | 待执行 | 待执行 |
| `running` | 运行中 | 进行中 |
| `auditing` | 待审计 | 进行中 |
| `rework` | 返工中 | 进行中 |
| `paused` | 已暂停 | 进行中 |
| `awaiting_approval` | 待审批 | 待审批 |
| `quota_exceeded` | 额度不足 | 异常 |
| `blocked` | 阻塞 | 异常 |
| `failed` | 失败 | 异常 |
| `done` | 已完成 | 已结束 |
| `cancelled` | 取消 | 已结束 |

**角色模板 `role.template_key`**：`architect`（技术总监）、`art_director`（美术总监）、`developer`（开发工程师）、`qa`（测试工程师）、`reviewer`（代码审计员）、`release_engineer`（文档与发布工程师）、`custom`（自定义）。

**平台类型 `provider.kind`**：`mock`、`codex`、`workbuddy`、`openai_compatible`。
**平台能力 `capabilities`**：`discover_models`、`check_connection`、`start_task`、`stream_events`、`resume_task`、`cancel_task`、`get_usage`、`get_capabilities`（另附加 `repo_edit`、`code_execution`、`chat`）。取值仅 `available` / `unavailable`。
**账号状态 `account.status`**：`active`、`unknown`、`auth_expired`、`quota_exceeded`、`unavailable`、`disabled`。
**用量来源 `usage.source`**：`provider_reported`（平台返回）、`simulated`（Mock 模拟）、`manual`（手动补录）、`estimated`（估算）。`is_estimated` 为布尔值。
**额度块类型 `block.kind`**：`percent_window`（百分比窗口，如 Codex 5 小时/周窗口）、`credits`（积分/点数余额）、`tokens`（token 额度）、`money`（金额预算，如美元）。
**额度块来源 `block.source`**：仅允许 `provider_reported`（适配器从官方接口/App Server/CLI 读取）、`manual`（用户补录）、`estimated`（估算）、`simulated`（仅 Mock 平台）。手动接口只能写入 `manual` 或 `estimated`；不能伪造官方来源。
**额度状态 `source_state`**（额度中心派生）：`official`（官方或手动补录）、`estimated`、`simulated`、`unknown`、`unsupported`（平台不提供余额接口）。
**任务错误码 `task.error_code`**（节选）：`auth_expired`、`quota_exceeded`、`budget_exhausted`、`account_budget_exhausted`、`merge_conflict`、`dependency_blocked`、`role_unbound`。
**成果类型 `artifact.kind`**：`code`、`doc`、`art`。
**质量/事件级别 `level`**：`info`、`warning`、`error`。

**任务事件类型 `event.type`**（WebSocket 与 `/tasks/{id}/events` 相同）：
`session`、`thinking`、`log`、`message`、`tool`、`file_changed`、`test_result`、`usage`、`audit`、`audit_error`、`result`、`error`、`retry`、`recovery`、`scope_violation`、`merge`、`merge_conflict`、`task_status`、`task_update`。第二阶段新增：`reassign`（同平台账号重新分配，payload `{from_account_id, to_account_id, actor, note}`）、`budget_overrun`（超预算审批，payload `{approved, actor, note}`）。

---

## 实时通道 WebSocket

`GET ws://127.0.0.1:8765/api/ws`

服务端每条消息为 `{"type": string, "data": object}`：

| type | data 摘要 |
| --- | --- |
| `hello` | `{message:"connected", active_tasks:number[]}` |
| `ping` | `{}`（约 20 秒无消息时保活） |
| `task_event` | `{task_id, project_id, event: TaskEvent}` —— 单个 Agent 事件（日志/工具/测试/审计等） |
| `task_status` | `{task_id, project_id, from?, status, detail?, error_code?}` |
| `usage` | `{record: UsageRecord, account_id, project_id}` |
| `quota_update` | `{account_id, source?, reason?}` —— 官方额度同步（`POST /api/quota/sync`、`POST /api/accounts/{id}/quota/sync`、启动/任务结束后的 `sync_after_run`、Codex App Server `account/rateLimits/updated` 推送）或手动额度块写入后发布；`source` 为 `provider_reported` / `manual` / `estimated`，`reason="after_run"` 表示任务结束后的自动刷新 |
| `quota_alert` | 低额度/即将到期告警（同一状态只发布一次）：`{level:"warning", kind:"low_quota", account_id, label, message, quota:{blocks, remaining, unit, next_reset_at}}` 或 `{level:"warning", kind:"expiring", account_id, label, message, blocks:[block_key], next_expiry_at}` |
| `account_update` | `{account_id, deleted?}` |
| `provider_update` | `{provider_id, deleted?}` |
| `team_update` | `{team_id, deleted?}` |
| `project_update` | `{project_id, deleted?}` |
| `plan_update` | `{plan_id, project_id}` |
| `mcp_update` | `{server_id, name, status}` —— MCP 服务器注册/更新/删除/连接检查结果变化后发布；`status` 为 `unknown\|connected\|error\|unsupported\|deleted` |
| `artifact` | `{artifact: Artifact}` |
| `settings_update` | `{runtime}` |

`TaskEvent`：`{id, task_id, project_id, run_id, ts, type, level, message, payload}`。

推荐前端策略：用 WebSocket 触发列表/详情重新拉取（节流），「实时工作台」直接追加 `task_event` 并用 `event.id` 去重。

---

## 1. 平台、模型与账号

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/health` | 健康检查：`{status, name, version, providers, mock_providers, bind}` |
| `GET /api/providers/kinds` | 平台类型元数据（表单字段、认证方式、默认配置） |
| `GET /api/providers` | `{providers: Provider[]}`，含 `capabilities`、`models`、`account_count` |
| `POST /api/providers` | `{kind, name?, display_name?, enabled?, config?}` → 201 `Provider` |
| `PATCH /api/providers/{id}` | `{display_name?, enabled?, config?}`（`config` 浅合并） |
| `DELETE /api/providers/{id}` | 删除平台及其账号/模型（默认 Mock 平台不可删） |
| `POST /api/providers/{id}/check` | `{ok, status, message, details}`，更新 `provider.status`；使用该平台首个账号 |
| `POST /api/providers/{id}/discover-models?account_id=` | 发现并 upsert 模型 → `{created, updated, models}`；能力不支持返回 400 |
| `GET /api/providers/{id}/models` | `{models: Model[]}` |
| `POST /api/providers/{id}/models` | `{model_key, display_name?, context_window?, reasoning_levels?, supports_tools?, capabilities?, available?}` → 201 `Model` |
| `PATCH /api/models/{id}` | 可更新 `display_name/available/context_window/capabilities/supports_tools/reasoning_levels` |
| `DELETE /api/models/{id}` | 删除模型 |
| `GET /api/accounts` | `{accounts: Account[]}`，每个含 `quota` 与只读 `has_credential`（永不返回凭据） |
| `POST /api/accounts` | `{provider_id, label, auth_mode, credential?, external_id?, quota_type?, quota_unit?, quota_limit?, quota_used_manual?, max_concurrency?, config?}` → 201 |
| `PATCH /api/accounts/{id}` | 同上可选字段（`credential` 若提供则写入安全存储并替换旧凭据） |
| `DELETE /api/accounts/{id}` | 删除账号并清理凭据、解绑引用它的角色 |
| `POST /api/accounts/{id}/credential` | `{credential}` 新增/轮换凭据（仅写安全存储） |
| `DELETE /api/accounts/{id}/credential` | 移除凭据 |
| `POST /api/accounts/{id}/check` | `{ok, status, message, details, account}`；更新账号/平台状态 |
| `POST /api/accounts/{id}/quota/sync` | 手动刷新该账号的官方额度：`{ok, reason, message, blocks, account}`；模拟平台返回 400；真实平台按平台能力读取（Codex 走 App Server `account/rateLimits/read`，WorkBuddy 无余额接口返回 `unavailable`） |
| `GET /api/accounts/{id}/quota` | 统一额度块视图与快照历史：`{account, quota, snapshots}` |
| `PUT /api/accounts/{id}/quota/blocks` | 手动补录/覆盖额度块（如 WorkBuddy 积分余额与到期时间）：`{blocks:[{block_key, kind, label?, unit?, limit?, used?, remaining?, remaining_percent?, window_minutes?, resets_at?, expires_at?, source?, is_estimated?, meta?}], source:"manual"\|"estimated", is_estimated?, mode:"replace"\|"merge"}` → `{account, quota, blocks[]}`。`mode:"merge"` 仅更新本次提交的块并保留其他（如官方）块；`source` 仅允许 `manual`/`estimated`；模拟平台返回 400；若账号原为 `quota_exceeded` 且更新后不再耗尽，自动恢复 `active` |
| `POST /api/accounts/{id}/status` | `{status, detail?}` 手动标记账号状态（用于演示/应急） |
| `GET /api/accounts/{id}/usage` | `{account, records[]}`（最近 200 条） |

各平台 `auth_mode` 允许值：`mock: none`；`codex: chatgpt_login | api_key`；`workbuddy: cli_login`；`openai_compatible: api_key | none`。`api_key` 模式创建账号时必须提供 `credential`。

**Provider 对象（摘要）**
```json
{
  "id": 2, "kind": "codex", "name": "codex", "display_name": "OpenAI Codex",
  "enabled": true, "is_mock": false,
  "config": {"cli_path": "codex", "sandbox_mode": "workspace-write", "scenario": "normal"},
  "status": "available|unavailable|unknown|error|auth_expired",
  "status_detail": "说明文本",
  "capabilities": {"discover_models": "unavailable", "start_task": "available", "...": "..."},
  "models": [{"id": 1, "provider_id": 2, "model_key": "gpt-5-codex", "display_name": "...", "context_window": 200000,
              "reasoning_levels": ["low","medium","high"], "supports_tools": true, "capabilities": ["code"], "available": true, "source": "manual"}],
  "account_count": 1
}
```

**Account 对象（摘要）**
```json
{
  "id": 1, "provider_id": 1, "provider_name": "Mock（模拟平台）", "provider_kind": "mock", "is_mock": true,
  "label": "模拟账号（离线演示）", "external_id": "mock-default", "auth_mode": "none",
  "has_credential": false, "credential_backend": null,
  "status": "active", "status_detail": "…",
  "quota_type": "simulated",
  "quota": {"limit": 1000.0, "used": 0.0, "remaining": 1000.0, "unit": "credits",
            "source": "simulated", "is_estimated": true, "updated_at": "2026-12-29T04:00:00Z",
            "exhausted": false, "unknown": false,
            "blocks": [{"block_key": "codex:primary", "kind": "percent_window", "label": "5小时窗口",
                        "unit": "percent", "limit": 100.0, "used": 30.0, "remaining": 70.0,
                        "remaining_percent": 70.0, "window_minutes": 300,
                        "resets_at": "2026-12-29T09:00:00Z", "expires_at": null,
                        "reset_credits_available": 2, "source": "provider_reported",
                        "is_estimated": false, "is_simulated": false, "meta": {"kind": "primary"}}],
            "low": false, "expiring": false, "expiring_blocks": [],
            "next_reset_at": "2026-12-29T09:00:00Z", "next_expiry_at": null},
  "max_concurrency": 2, "config": {"scenario": "normal"},
  "created_at": "…", "updated_at": "…"
}
```
> `quota.limit` 为 `null` 时 `quota.remaining` 必为 `null`、`quota.unknown=true`。UI 必须显示「未知」，**不得显示 0**。
> `quota.blocks` 仅在存在额度块或调用额度中心/账号额度接口时出现；`low/expiring/expiring_blocks/next_reset_at/next_expiry_at` 由统一额度视图派生（≤15% 视为低额度；14 天内到期视为即将到期，仅针对带 `expires_at` 的块）。
> Mock 账号 `config.scenario` 支持：`normal`、`slow`、`test_fail_once`、`audit_fail_once`、`quota_exhausted`、`auth_expired`、`crash_once`。
> Codex 账号 `config` 可含 `cli_path`、`sandbox_mode`（`workspace-write`/`read-only`）、`approval_policy`（默认 `decline`；`accept_in_workspace` 仅自动批准工作区内命令）、`codex_home`（多账号隔离的官方登录目录）；WorkBuddy 账号 `config` 可含 `cli_path`、`permission_mode`、`effort`、`probe_timeout_seconds`。平台级默认配置见 `GET /api/providers/kinds`。

---

## 2. 团队与角色

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/role-templates` | `{templates: RoleTemplate[]}`（6 个内置模板：`template_key, name, title, description, system_prompt, allowed_tools, permissions, reasoning_level, max_concurrency, budget_limit`） |
| `GET /api/teams` | `{teams: Team[]}`（每个含 `roles`） |
| `POST /api/teams` | `{name, description?, account_id?, bindings?: [{template_key, provider_id?, account_id?, model_id?}]}` → 201 `Team`；按模板创建 6 个角色；提供 `account_id` 时按模型能力自动为每个模板挑选模型并绑定 |
| `GET /api/teams/{id}` | `Team` |
| `PATCH /api/teams/{id}` | `{name?, description?}` |
| `DELETE /api/teams/{id}` | 仅当无进行中任务 |
| `POST /api/teams/{id}/roles` | 自定义/复制新角色：`{name, template_key?, title?, description?, system_prompt, provider_id?, account_id?, model_id?, reasoning_level?, allowed_tools?, permissions?, budget_limit?, max_concurrency?}` → 201 `Role` |
| `GET /api/roles/{id}` | `Role` |
| `PATCH /api/roles/{id}` | 更新任意字段；可传 `clear_binding: true` 清除绑定；绑定必须「平台 + 账号 + 模型」三者齐全且相互匹配；每次更新 `version + 1` 并写入版本历史；`note` 写入本次版本说明 |
| `POST /api/roles/{id}/copy` | `{team_id?, name?}` → 201 新角色（version=1，独立副本） |
| `DELETE /api/roles/{id}` | 仅当未被进行中任务使用 |
| `GET /api/roles/{id}/versions` | `{role_id, current_version, versions: [{id, version, note, created_at, snapshot}]}` |
| `POST /api/roles/{id}/versions/{version}/restore` | 以旧快照恢复，版本号继续 +1 |

**Role 对象（摘要）**
```json
{
  "id": 3, "team_id": 1, "template_key": "developer", "name": "开发工程师", "title": "Developer / 开发",
  "description": "…", "system_prompt": "你是 QuotaForge 团队的开发工程师…",
  "provider_id": 1, "account_id": 1, "model_id": 2,
  "provider_name": "Mock（模拟平台）", "provider_kind": "mock", "is_mock": true,
  "account_label": "模拟账号（离线演示）", "account_status": "active",
  "model_key": "mock-dev-fast", "model_name": "Mock 开发 Fast（模拟）",
  "reasoning_level": "medium", "allowed_tools": ["read_files", "write_files", "run_tests"],
  "permissions": {"edit_files": true, "run_commands": true},
  "budget_limit": 40.0, "max_concurrency": 2, "is_builtin": true, "version": 1,
  "bound": true, "created_at": "…", "updated_at": "…"
}
```

---

## 3. 项目、计划与任务

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/projects` | `{projects: Project[]}`（含 `counts: {tasks_total, tasks_by_status, artifacts}`） |
| `POST /api/projects` | `{name, path, source: "new"\|"import", description?, base_branch?, base_commit?, team_id?, code_dir?, art_dir?, test_command?}` → 201 |
| `GET /api/projects/{id}` | `Project` + `git`（当前分支/HEAD/分支列表/是否脏/remotes）+ `worktrees[]` + `branches[]` |
| `PATCH /api/projects/{id}` | `{name?, description?, team_id?, base_branch?, code_dir?, art_dir?, test_command?, status?}` |
| `DELETE /api/projects/{id}` | 仅移除 QuotaForge 记录，不删除本地文件；有未结束任务时 409 |
| `GET /api/projects/{id}/tasks?status=a,b` | `{tasks: Task[]}` |
| `GET /api/projects/{id}/plans` | `{plans: Plan[]}`（含 `tasks`） |
| `POST /api/projects/{id}/plans` | `{requirement, team_id?}` → 201 `Plan`（`status: "draft"`，任务均为 `draft`） |
| `POST /api/projects/{id}/tasks` | 直接创建待执行任务：`{title, role_id?\|role_key?, description?, goal?, acceptance_criteria?, allowed_paths(必填), deliverables?, verify_commands?, budget_limit?, max_retries?, priority?}` → 201 |
| `GET /api/projects/{id}/artifacts` | `{artifacts: Artifact[]}` |
| `GET /api/projects/{id}/git` | git 信息 + `worktrees` |
| `GET /api/plans/{id}` | `Plan` |
| `POST /api/plans/{id}/confirm` | 校验 DAG/角色/允许路径 → 任务 `draft → pending`，记录基准提交，加入调度 |
| `POST /api/plans/{id}/reject` | 草案计划驳回，任务置为 `cancelled` |
| `POST /api/plans/{id}/tasks` | 仅草案计划：追加任务 `{...TaskCreate, depends_on: 同计划任务 id[]}` → 201 |
| `PATCH /api/tasks/{id}` | 可编辑状态（`draft/pending/rework/paused/quota_exceeded/blocked/failed`）下修改定义：`title, description, goal, acceptance_criteria, role_id, depends_on, allowed_paths, deliverables, verify_commands, budget_limit, max_retries, priority` |
| `DELETE /api/tasks/{id}` | 仅 `draft` 或 `cancelled` |

**Project 创建规则**：`new` 要求路径为空目录或不存在（自动 `git init -b main` 并创建初始提交，写入 `.gitignore`）；`import` 要求是已有 Git 仓库，`base_branch` 必须存在。路径不能位于 QuotaForge 数据目录内或磁盘根目录。`allowed_paths` 与 `deliverables` 拒绝绝对路径与 `..`；`verify_commands` 必须通过命令守卫校验。

**Plan 对象**
```json
{
  "id": 1, "project_id": 1, "project_name": "alpha", "team_id": 1,
  "requirement": "实现一个待办事项模块", "summary": "针对需求…生成 5 个任务…",
  "status": "draft|confirmed|rejected", "planner": "rule_based|llm", "warnings": ["…"],
  "tasks": [Task...], "task_count": 5, "confirmed_at": null, "created_at": "…", "updated_at": "…"
}
```
> `planner="llm"` 表示由绑定到 `architect` 角色的 OpenAI-compatible 模型生成并已通过结构校验；失败或校验不通过时回退 `rule_based`，原因写入 `warnings`。

**手工创建 Task 请求示例（API 测试/自定义任务常用）**
```json
{
  "title": "实现订单导出",
  "role_id": 3,
  "allowed_paths": ["src/"],
  "deliverables": ["src/export.py"],
  "verify_commands": ["python -m py_compile src/export.py"],
  "max_retries": 1,
  "acceptance_criteria": ["可编译", "不修改授权路径之外的文件"],
  "budget_limit": 20
}
```

---

## 4. 任务详情、事件与人工操作

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/tasks?project_id=&status=a,b` | `{tasks: Task[]}`（按项目、order_index 排序，最多 500） |
| `GET /api/tasks/{id}` | `Task` + `runs[]`（最近 20 次执行/审计）+ `events[]`（最近 200 条，时间正序）+ `artifacts[]` + `active`(bool) |
| `GET /api/tasks/{id}/events?after_id=0&limit=200` | `{events: TaskEvent[], last_id}`（增量拉取） |
| `GET /api/tasks/{id}/runs` | `{runs: Run[]}`（`diff` 截断 20000 字符） |
| `GET /api/tasks/{id}/diff` | `{task_id, diff, stat, branch, merged, merge_commit}` |
| `POST /api/tasks/{id}/pause` | 暂停运行中任务（中断当前运行、保留会话与工作区）→ `Task`；仅 `running/auditing/pending/rework` 可暂停 |
| `POST /api/tasks/{id}/resume` | 恢复 `paused/quota_exceeded/blocked` 任务 → `pending`；账号仍授权过期/额度不足时返回 409 |
| `POST /api/tasks/{id}/cancel` | 取消（运行中会终止子进程并清理 worktree/分支；`failed+merge_conflict` 也可取消以清理） |
| `POST /api/tasks/{id}/retry` | 仅 `failed`（`merge_conflict` 除外）：放宽一次重试上限并置为 `rework` |
| `POST /api/tasks/{id}/approve` | `{note?}` 仅 `awaiting_approval`（或 `failed+merge_conflict` 重试合并走 `/merge`）：合并分支到基准分支，任务 → `done`；脏主工作区返回 409 `dirty_worktree`；冲突返回 409 `merge_conflict` 且任务转 `failed`（worktree 保留） |
| `POST /api/tasks/{id}/merge` | 冲突处理后重试合并 |
| `POST /api/tasks/{id}/reject` | `{note}` 用户验收驳回：还有重试次数 → `rework`（反馈写入任务），否则 `cancelled` 并清理工作区 |
| `GET /api/tasks/{id}/reassign-candidates` | 合法重新分配候选：`{task_id, task_status, error_code, candidates:[{account_id, label, status, remaining, unit, quota_source, next_reset_at, expiring, used_before, score, reason, status_detail}], note}`。**仅列出同一平台下其他 `active/unknown` 且未耗尽的账号**，按 `account_priority` 评分排序；不会跨平台，也不会绕过平台额度限制 |
| `POST /api/tasks/{id}/reassign` | `{account_id, note?}` 用户批准的同平台重新分配：仅当任务处于 `quota_exceeded/blocked/pending/paused` 时可调用；目标账号必须在同一平台、状态可用且未耗尽，否则 409（跨平台返回 409 `invalid_account`；绑定平台已禁用返回 409 `provider_disabled`）；成功后角色账号切换、写入 `Approval(action="reassign")` 与 `reassign` 任务事件并重新排队 → `Task` |
| `POST /api/tasks/{id}/budget-overrun` | `{approved: bool, note?, scope?: "task"\|"account"}`（默认 `task`）超预算审批：记录 `Approval(action="overrun_approve"\|"overrun_reject")`（账号范围时 action 追加 `_account` 后缀），写入 `task.audit_report.budget_overrun_approved` / `budget_overrun_scope`；仅 `scope="account"` 时才写账号 `config.budget_overrun_approved`（影响绑定该账号的其它任务）。`approved=true` 且任务因 `budget_exhausted`/`account_budget_exhausted` 暂停时恢复为 `pending`，由调度器在下一拍按剩余阻塞（任务预算或账号预算）重新判定；写入带 `scope` 的 `budget_overrun` 任务事件 → `Task`；非法 `scope` 返回 400 |

**Task 对象（核心字段）**
```json
{
  "id": 12, "key": "T-12", "project_id": 1, "project_name": "alpha", "team_id": 1, "plan_id": 1,
  "title": "核心功能实现", "description": "…", "goal": "…",
  "acceptance_criteria": ["…"], "role_id": 3, "role_hint": "developer",
  "role_name": "开发工程师", "role_template_key": "developer", "role_title": "Developer / 开发",
  "depends_on": [10], "allowed_paths": ["src/"], "deliverables": ["src/todo-ab12.py"],
  "verify_commands": ["python -m py_compile src/todo-ab12.py"],
  "budget_limit": 40.0, "max_retries": 2, "retry_count": 0,
  "status": "awaiting_approval", "status_detail": "审计通过，等待用户验收后合并", "error_code": null,
  "priority": 8, "order_index": 1,
  "assigned_account_id": 1, "assigned_account_label": "模拟账号（离线演示）",
  "assigned_model_id": 2, "assigned_model_key": "mock-dev-fast",
  "base_commit": "…", "branch": "qf/task-12", "worktree_path": "…/alpha/.quotaforge/worktrees/task-12",
  "session_id": "mock-…", "summary": "…",
  "test_report": {"passed": true, "commands": [{"command": "…", "exit_code": 0, "passed": true, "output": "…", "duration_ms": 80, "timed_out": false}],
                  "deliverables": {"expected": ["…"], "missing": [], "ok": true},
                  "adapter_selfcheck": {"passed": true}, "verified_real_commands": true, "checked_at": "…"},
  "audit_report": {"round": 1, "verdict": "pass|rework|unknown|unavailable", "summary": "…",
                   "issues": [{"severity": "critical|major|minor", "file": "…", "message": "…"}],
                   "raw_text": "…", "audited_at": "…", "model_key": "mock-reviewer-pro", "reviewer_role_id": 8, "reviewer_name": "代码审计员"},
  "feedback": ["…"], "diff_stat": {"files": 1, "insertions": 20, "deletions": 0, "summary": "1 file changed, …"},
  "approved_at": null, "merged_at": null, "merge_commit": null,
  "started_at": "…", "finished_at": null, "created_at": "…", "updated_at": "…"
}
```
`test_report.commands` 为真实执行的验证命令结果；`adapter_selfcheck` 为执行方自报（Mock 才会提供，可能为空）。只有 `verified_real_commands=true` 才代表跑过真实命令。

**Run 对象**：`{id, task_id, attempt, phase: "execute"|"audit", status: "running|succeeded|failed|cancelled|interrupted", role_id, account_id, model_id, session_id, branch, started_at, finished_at, summary, error, error_code, usage: {tokens_in, tokens_out, credits, cost_usd?, unit, is_estimated}, tests, audit, diff}`。

**审批合并返回**：成功返回更新后的 `Task`（`status="done"`、`merged_at`、`merge_commit`）；失败返回对应 4xx 与 `code`。

---

## 5. 成果中心

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/artifacts?project_id=&task_id=&kind=` | `{artifacts: Artifact[]}` |
| `GET /api/artifacts/{id}` | `Artifact` + `task_title, task_status, merged, project_name` |
| `GET /api/artifacts/{id}/content` | 原始内容。`text/*`、`image/svg+xml`、`image/png` 等按类型返回；带 `X-Content-Type-Options: nosniff` 与 `Content-Security-Policy: sandbox; default-src 'none'; style-src 'unsafe-inline'` |

**Artifact 对象**：`{id, project_id, task_id, kind, path, sha256, size, version, meta: {branch, worktree}, created_at}`。
未合并任务的成果从 worktree 读取；合并后从项目目录读取；越出根目录或 `.git` / `.quotaforge` 内部路径一律拒绝（400/404）。取消/清理后文件不存在时返回 404。

---

## 6. 用量统计、Dashboard 与设置

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/usage/summary?project_id=` | `{totals, groups, accounts, records_with_estimates, note}`；`groups` 固定包含 `provider/account/role/project/model` 五组，每组 `{group, items: [{key, label, records, tokens_in, tokens_out, tokens_total, credits, cost_usd, is_estimated}]}`；`accounts[]` 为各账号额度（含 `source/is_estimated/updated_at/unknown/exhausted`） |
| `GET /api/usage/records?limit=100&project_id=&account_id=` | `{records: UsageRecord[]}`，附 `task_title, role_name, account_label, project_name` |
| `POST /api/usage/records` | 手动补录：`{account_id?, project_id?, role_id?, task_id?, credits?, cost_usd?, tokens_in?, tokens_out?, unit?, note?}`（`source="manual"`，`is_estimated=false`）；`account_id` 与 `project_id` 至少填一个 |
| `GET /api/dashboard` | 总览聚合：`{version, active_runs, counts:{projects, teams, tasks_total, tasks_by_status, providers_enabled, providers_total, accounts_total, accounts_by_status, plans_draft}, quotas[], recent_tasks[], recent_artifacts[], draft_plans[], attention[], usage:{totals, mock_records, by_provider[]}}` |
| `GET /api/settings` | `{runtime: {max_parallel, require_merge_approval, verify_timeout_seconds, log_level, theme, language}, static: {host, port, data_dir, workspace_dir, version, secret_backend, default_*, command_allowlist}}` |
| `PATCH /api/settings` | 可更新 `max_parallel (1..8)`、`require_merge_approval`、`verify_timeout_seconds (5..3600)`、`log_level`、`theme (dark|light)`、`language (zh|en)` → 返回同 GET；修改立即生效并通知实时连接 |

**UsageRecord**：`{id, project_id, task_id, run_id, provider_id, account_id, model_id, role_id, tokens_in, tokens_out, credits, cost_usd, unit, source, is_estimated, note, recorded_at}`。

**`cost_usd`/`credits` 口径**：额度单位 `credits` 的账号按 `credits` 汇总；`usd` 账号按 `cost_usd` 汇总；`tokens` 账号按 tokens 汇总。Mock 用量为模拟估算；OpenAI-compatible 仅在配置了 `pricing` 时按单价估算 `cost_usd`（否则为 `null`，不编造费用）。

---

## 6.1 统一额度中心（第二阶段）

统一额度模型：每个账号的额度由若干 **额度块 `QuotaBlock`** 组成（百分比窗口 / 积分 / tokens / 金额），每次同步/写入同时记录一条 **`QuotaSnapshot`** 快照。账号级 `quota` 对象保留旧字段（`limit/used/remaining/unit/source/is_estimated/updated_at/exhausted/unknown`）并新增：

- `blocks[]`：额度块列表（`block_key, kind, label, unit, limit, used, remaining, remaining_percent, window_minutes, resets_at, expires_at, reset_credits_available, source, is_estimated, is_simulated, updated_at, meta`）；
- `low`（存在 ≤15% 的窗口或剩余 ≤15）、`expiring`、`expiring_blocks[]`、`next_reset_at`、`next_expiry_at`。

**未知即 `null`**：没有官方数据且未手动补录时 `remaining=null`、`unknown=true`，前端必须显示「未知/未接入」而不得显示 0。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/quota/center` | 额度中心总览：`{generated_at, accounts[], platforms[], trend[], alerts[], totals, record_count, record_with_estimates, note}`。`accounts[]` 含 `account_id, label, provider_id, provider_name, provider_kind, is_mock, status, status_detail, quota_type, auth_mode, limit, used, remaining, unit, source, is_estimated, exhausted, unknown, updated_at, last_sync_at, last_sync_error, source_state, source_detail, low, expiring, expiring_blocks, next_reset_at, next_expiry_at, get_usage_supported, blocks[], windows[], models[], recent_records`；`platforms[]` 含 `id, kind, name, display_name, is_mock, enabled, status, status_detail, capabilities, get_usage_supported, account_count, windows[], feature_status{windows, credit_balance, reset_rights, credit_packs, credit_expiry, free_model_quota, subscription_tier: supported\|unsupported\|simulated}, feature_note, plan_type, last_sync_at, records_total, total_recent_records`；`trend[]` 为近 30 天按日聚合 `{date, records, credits, cost_usd, tokens_total, simulated, estimated}`；`alerts[]` 为 `{level: danger\|warn\|info, account_id, title, detail}` |
| `GET /api/quota/filters` | 筛选元数据：`{platforms[], accounts[], models[], agents[], projects[]}` |
| `GET /api/quota/detail?limit=300&platform=&account=&model=&role=&project=&agent=&from=&to=` | 用量明细（最多 2000 行扫描）：`{records[], total_matched, truncated, filters{platforms, accounts, models, roles, projects}}`；`platform` 可传平台 id 或 `kind`，`agent` 为角色 `template_key`，`from/to` 为 ISO 日期或时间 |
| `GET /api/quota/snapshots?account_id=&block_key=&limit=120` | 额度块历史快照（按 `captured_at` 升序）：`{items:[{id, account_id, provider_id, block_key, captured_at, source, data}], count}` |
| `POST /api/quota/sync?account_id=` | 全量（或单账号）手动刷新官方额度：`{results:[{account_id, label, ok, reason, message, blocks?}]}`；模拟平台被跳过（`reason:"skipped"`）；`ok=true` 时发布 `quota_update` |
| `GET /api/quota/blocks` | 按账号分组的额度块：`{accounts:[{account_id, account_label, provider_id, provider_kind, provider_name, is_mock, quota}]}` |

### 额度同步触发点（不做高频轮询）

1. 服务启动：`lifespan` 调用 `quota_service.bootstrap(session_factory, bus)` 后后台执行一次 `sync_in_background`；
2. 任务/审计结束：`engine` 调用 `quota_service.sync_after_run`（仅真实平台且 `get_usage=available`，Mock 跳过）；
3. Codex App Server 推送：`account/rateLimits/updated` 经池化 slot 监听器合并后由 `persist_rate_limits_push` 落库并发布 `quota_update`；
4. 手动刷新：`POST /api/quota/sync`、`POST /api/accounts/{id}/quota/sync` 或前端额度条「刷新」。

### 调度与预算相关约束

- 调度前按 `account_priority`（`services/quota_model.py`）对可用账号评分；账号额度耗尽时该账号下所有未完成任务暂停为 `quota_exceeded`，不会跨平台绕过，只能通过 `GET /tasks/{id}/reassign-candidates` + `POST /tasks/{id}/reassign` 在同一平台其他可用账号间合法重新分配。
- 任务预算耗尽（`task.budget_limit`）暂停为 `quota_exceeded`（`error_code=budget_exhausted`），账号预算耗尽（`account.config.budget_limit`）暂停为 `account_budget_exhausted`。两者独立：任务范围审批（`scope=task`）只解除任务预算，账号预算必须用 `scope=account` 审批，不会因任务审批被绕过。预算暂停不会把账号本身标成 `quota_exceeded`，也不会伪造官方额度状态。
- 低额度（≤15%）与额度块 14 天内到期通过 `quota_alert` 推送；同一状态只推一次。

## 6.2 扩展中心：MCP 服务器（真实握手，不做假连接）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/extensions/summary` | 扩展能力如实汇总：`{mcp:{state:"available", supported_transports:["stdio"], server_count, connected_count, note}, skills:{state:"unavailable", note}, connectors:{state:"unavailable", note}}`。`skills`/`connectors` 目前明确标记为未实现，不伪造可用状态 |
| `GET /api/extensions/mcp` | `{servers: MCPServer[], supported_transports:["stdio"], note}` |
| `POST /api/extensions/mcp` | 201，注册服务器：`{name?, label, description?, transport:"stdio", command:[argv...], args?[], cwd?, env?:{KEY:值}, allowed_tools?[], enabled?}`。`name` 缺省由 label 生成（`^[a-z0-9][a-z0-9_-]{1,39}$`，重复 409）；`command` 必须是 argv 数组（不接受 shell 字符串）。名称匹配 `TOKEN\|KEY\|SECRET\|PASSWORD\|PASSWD\|CREDENTIAL\|AUTH` 的 env 值写入本机加密 `SecretStore`，接口只回 `env_keys`，从不回显值或引用。新注册状态为 `unknown`，**不会自动连接** |
| `POST /api/extensions/mcp/test` | 保存前试连：`{command, args?, cwd?, env?}` → 真实启动一次并完成 MCP 握手，返回 `{status, protocol_version, server_info, tools[], error, detail, note}`，不保存配置 |
| `GET /api/extensions/mcp/{id}` | `MCPServer` 公共视图（同 `public_server`） |
| `PATCH /api/extensions/mcp/{id}` | 更新 `label/description/command/args/cwd/env/allowed_tools/enabled` 中任意字段（`env` 整体替换，传 `null`/空对象清空）；修改命令/env 后状态重置为 `unknown`，需重新 `check` |
| `DELETE /api/extensions/mcp/{id}` | 删除服务器并清理其 secret 引用 → `{deleted:true, server_id, name}` |
| `POST /api/extensions/mcp/{id}/check` | 真实连接检查：spawn → `initialize` → `notifications/initialized` → `tools/list`；成功落库 `status="connected"`、`protocol_version`、`server_info`、`tools[]`；失败落库 `status="error"`、`last_error`（脱敏）并清空 `tools`；非 stdio 传输返回 `status="unsupported"`。返回 `{server, status, checked, error}` |
| `GET /api/extensions/mcp/{id}/config` | 公开配置片段（不含密钥值）：`{name, transport, server:{command,args,cwd?,env?:[变量名]}, codex_toml, note}`，`codex_toml` 为 `[mcp_servers.<name>]` 的 Codex `config.toml` 片段（`env` 仅列变量名） |

**MCPServer 公共视图**：`{id, name, label, description, transport, command, args, cwd, env_keys[], allowed_tools[], enabled, status: unknown|connected|error|unsupported, status_detail, protocol_version, server_info, tools:[{name, description, schema?}], last_checked_at, last_error, created_at, updated_at}`。

**角色绑定与 Codex 注入**

- 角色 `allowed_tools` 中写 `mcp:<server>` 或 `mcp:<server>:<tool>` / `mcp:<server>:<prefix*>` 即声明使用该服务器；只有 `enabled=true` 且 `status="connected"` 的服务器才会被注入。
- 引擎 `_with_mcp_context(role, context)` 在每次执行前把 `mcp_servers` 说明写入任务卡片（只列可用/状态），并把 `mcp_names` 与 `mcp_config{name:{command,args,cwd,env,filtered_tools}}` 放入 `TaskRequest.context`；Codex 适配器在 `thread/start`、`thread/resume`、`turn/start` 的官方 `config` 字段里注入 `mcp_servers.<name>`（`command = 当前 Python`，`args = ["-m","app.services.mcp_client","--server",<name>]`，经 `mcp_client --server` 转发到真实服务器并解析本机密钥）。
- 未检查/已禁用/连接失败的服务器只在任务卡片里标注状态，不会被注入；其它平台适配器只在任务卡片做如实文字说明，不伪造调用能力。
- 发送给 Codex 的 `env` 仅在引擎自有的数据库连接上解析本机密钥；公开 API / 序列化对象不解析。

---

## 7. 请求示例

```bash
# 查看平台与账号
curl http://127.0.0.1:8765/api/providers
curl http://127.0.0.1:8765/api/accounts

# 用模拟账号创建团队
curl -X POST http://127.0.0.1:8765/api/teams -H "Content-Type: application/json" \
  -d '{"name":"我的团队","account_id":1}'

# 新建项目（空目录）
curl -X POST http://127.0.0.1:8765/api/projects -H "Content-Type: application/json" \
  -d '{"name":"demo","path":"C:/Users/me/QuotaForgeProjects/demo","source":"new","team_id":1}'

# 生成并确认计划
curl -X POST http://127.0.0.1:8765/api/projects/1/plans -H "Content-Type: application/json" \
  -d '{"requirement":"实现一个待办事项模块"}'
curl -X POST http://127.0.0.1:8765/api/plans/1/confirm

# 审批合并
curl -X POST http://127.0.0.1:8765/api/tasks/1/approve -H "Content-Type: application/json" -d '{"note":"验收通过"}'
```
