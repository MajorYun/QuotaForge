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
**成果类型 `artifact.kind`**：`code`、`doc`、`art`。
**质量/事件级别 `level`**：`info`、`warning`、`error`。

**任务事件类型 `event.type`**（WebSocket 与 `/tasks/{id}/events` 相同）：
`session`、`thinking`、`log`、`message`、`tool`、`file_changed`、`test_result`、`usage`、`audit`、`audit_error`、`result`、`error`、`retry`、`recovery`、`scope_violation`、`merge`、`merge_conflict`、`task_status`、`task_update`。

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
| `account_update` | `{account_id, deleted?}` |
| `provider_update` | `{provider_id, deleted?}` |
| `team_update` | `{team_id, deleted?}` |
| `project_update` | `{project_id, deleted?}` |
| `plan_update` | `{plan_id, project_id}` |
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
            "exhausted": false, "unknown": false},
  "max_concurrency": 2, "config": {"scenario": "normal"},
  "created_at": "…", "updated_at": "…"
}
```
> `quota.limit` 为 `null` 时 `quota.remaining` 必为 `null`、`quota.unknown=true`。UI 必须显示「未知」，**不得显示 0**。
> Mock 账号 `config.scenario` 支持：`normal`、`slow`、`test_fail_once`、`audit_fail_once`、`quota_exhausted`、`auth_expired`、`crash_once`。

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
