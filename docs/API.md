# QuotaForge API 契约

## 2026-12-30 接口增量

- 专家 permissions.allowed_paths 为相对路径字符串数组。手动任务 depends_on 只接受同项目的任务 ID。
- 工具审批 action 为 tool.run，target 为 mcp:<服务名>:<工具名> 或 connector:<工具名>，scope 为 task:<任务 ID> 或 global。角色工具列表、权限和来源限制仍生效。
- GitHub 连接器 oauth_available 为真时，POST /api/connectors/github/oauth/start 返回 {"url": "..."}。浏览器授权后 GET /api/connectors/github/oauth/callback?state=...&code=... 完成交换。state 在本进程内一次有效，超时 600 秒。未配置应用返回 409，状态无效返回 400，交换服务异常返回 502。采用 PKCE S256，申请 read:user，不请求私有仓库权限。
- 远程扩展 HTTPS ZIP 须有 checksum（SHA-256 十六进制）。配置 QF_EXTENSION_PUBLIC_KEY 时必须提供 signature（原始 ZIP 字节的 Ed25519 签名，Base64）。哈希匹配本身不证明发布者身份。

- Base URL：`http://127.0.0.1:8765`
- 所有接口前缀：`/api`
- OpenAPI / Swagger UI：`GET /docs`，OpenAPI JSON：`GET /openapi.json`
- 请求/响应均为 `application/json; charset=utf-8`（成果原始内容接口除外）
- 错误响应统一为：`{"detail": "中文错误说明", "code": "可选错误码"}`；HTTP 状态码：`400` 参数/业务错误、`404` 不存在、`409` 状态冲突（如合并冲突、脏工作区）、`422` 请求体校验失败
- 时间格式：ISO-8601 UTC，带 `Z` 后缀（例如 `2026-12-29T04:10:00Z`）
- 鉴权：本地单用户应用，仅监听 `127.0.0.1`，不提供登录鉴权；不要将端口暴露到公网

## 奶龙日常授权 v3（开发候选）

新签名协议为固定回环接口，不是通用 REST 转发。桌面登录会话的拥有者才可通过 `POST /api/desktop/ceo-v3` 执行 `status | allow | deny | revoke | forget`。签名设备通过 `POST /api/ceo/v3/pair` 发起或查询申请，通过 `POST /api/ceo/v3` 使用获批日常操作。签名申请明确项目/账号组/固定测试/期限/任务次数/操作 ID/预算，可附单独初始化与维护清单；主人只确认冻结预览摘要或拒绝，不在界面逐个授权。签名域、nonce、有效时长、项目根及账户组身份、精确任务文件与 Git 基线分别校验。RC.6 旧授权不自动继承，设备信任继续有效。已信任签名设备不须反复挑战、逐模型或逐文件审批；未批准的项目、付费执行、第三方安装、任意命令、自动合并与发布仍不开放。单次明确批准可从官方 GitHub 初始化候选项目或制作小型保护文件草稿；原固定功能测试与独立安全审查通过且成果未变的技术失败可独立请求代码重审。

完整字段、使用示例、能力目录与当前限制参见 [CEO v3 日常授权](CEO-V3.md)。v2 和旧 Dot 接口仅供旧工作流，新授权替代旧授权，不允许多套授权并存。

## 桌面 CEO 授权

桌面守卫保护的 POST /api/desktop/ceo 新增 action: preflight，与 pair 发送同样的授权范围但不发送公钥、证明、指纹。预检仅检查权限和执行兼容性，不运行模型、不发放权限、不消耗挑战。返回 {ready:true,models:[{label,execution_error}]} 或中文 {error}。模型 discovered_at 为首次加入或安全元数据改变时间，相同发现结果刷新不会改变。详情见 [CEO 桌面授权](CEO-V2.md)。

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
| `GET /api/extensions/summary` | 扩展能力如实汇总：`{mcp:{state:"available", supported_transports:["stdio"], server_count, connected_count, note}, skills:{state:"available", read_only:false, note, capabilities:{...}}, connectors:{state:"available", note, kinds}}`。`skills` 报告内置技能只读可读 + 托管技能支持安装/导入/导出/更新/回滚/卸载/写入/启用范围；`connectors` 报告凭据授权、真实连接测试与工具查询（工具执行注入尚未接入任务链路） |
| `GET /api/extensions/mcp` | `{servers: MCPServer[], supported_transports:["stdio"], note}`；每个服务器附加 `source_name`/`source_state`（未绑定来源时为空字符串） |
| `POST /api/extensions/mcp` | 201，注册服务器：`{name?, label, description?, transport:"stdio", command:[argv...], args?[], cwd?, env?:{KEY:值}, allowed_tools?[], enabled?, source_id?}`。`name` 缺省由 label 生成（`^[a-z0-9][a-z0-9_-]{1,39}$`，重复 409）；`command` 必须是 argv 数组（不接受 shell 字符串）。名称匹配 `TOKEN\|KEY\|SECRET\|PASSWORD\|PASSWD\|CREDENTIAL\|AUTH` 的 env 值写入本机加密 `SecretStore`，接口只回 `env_keys`，从不回显值或引用。新注册状态为 `unknown`，**不会自动连接**。启用、试连与检查必须绑定 `source_id`（缺失返回 403，未绑定只可禁用保存）。启用时由后端执行来源启用门禁（见 §6.4）：未审核来源返回 400（`detail` 说明原因；取得有效 `source.enable` 审批后放行并写审计事件），`disabled`/`risk` 来源硬拒绝 |
| `POST /api/extensions/mcp/test` | 保存前试连：`{source_id, command, args?, cwd?, env?}` → 真实启动一次并完成 MCP 握手，返回 `{status, protocol_version, server_info, tools[], error, detail, note}`，不保存配置 |
| `GET /api/extensions/mcp/{id}` | `MCPServer` 公共视图（同 `public_server`，附加 `source_name`/`source_state`） |
| `PATCH /api/extensions/mcp/{id}` | 更新 `label/description/command/args/cwd/env/allowed_tools/enabled/source_id` 中任意字段（`env` 整体替换，传 `null`/空对象清空；`source_id=null` 解除绑定）；修改命令、环境、来源或工具权限后状态重置为 `unknown`，需重新 `check`；启用（或绑定来源后保持启用）时同样执行来源启用门禁，被拒返回 400 |
| `DELETE /api/extensions/mcp/{id}` | 删除服务器并清理其 secret 引用 → `{deleted:true, server_id, name}` |
| `POST /api/extensions/mcp/{id}/check` | 真实连接检查：spawn → `initialize` → `notifications/initialized` → `tools/list`；成功落库 `status="connected"`、`protocol_version`、`server_info`、`tools[]`；失败落库 `status="error"`、`last_error`（脱敏）并清空 `tools`；非 stdio 传输返回 `status="unsupported"`。返回 `{server, status, checked, error}` |
| `GET /api/extensions/mcp/{id}/config` | 公开配置片段（不含密钥值）：`{name, transport, server:{command,args,cwd?,env?:[变量名]}, codex_toml, note}`，`codex_toml` 为 `[mcp_servers.<name>]` 的 Codex `config.toml` 片段（`env` 仅列变量名） |

**MCPServer 公共视图**：`{id, name, label, description, transport, command, args, cwd, env_keys[], allowed_tools[], enabled, status: unknown|connected|error|unsupported, status_detail, protocol_version, server_info, tools:[{name, description, schema?}], source_id: int|null, last_checked_at, last_error, created_at, updated_at}`。

**角色绑定与 Codex 注入**

- 角色 `allowed_tools` 中写 `mcp:<server>` 或 `mcp:<server>:<tool>` / `mcp:<server>:<prefix*>` 即声明使用该服务器；只有 `enabled=true`、`status="connected"` 且来源门禁通过（未绑定来源，或绑定来源为 `trusted_builtin`/`reviewed`，或处于可审批状态且存在有效 `source.enable` 审批）的服务器才会被注入。
- 引擎 `_with_mcp_context(role, context)` 在每次执行前把 `mcp_servers` 说明写入任务卡片（只列可用/状态），并把 `mcp_names` 与 `mcp_config{name:{command,args,cwd,env,filtered_tools}}` 放入 `TaskRequest.context`；Codex 适配器在 `thread/start`、`thread/resume`、`turn/start` 的官方 `config` 字段里注入 `mcp_servers.<name>`（`command = 当前 Python`，`args = ["-m","app.services.mcp_client","--server",<name>]`，经 `mcp_client --server` 转发到真实服务器并解析本机密钥）。
- 未检查/已禁用/连接失败/来源未审核或已停用的服务器只在任务卡片里标注状态，不会被注入（`context_for` 输出「来源未审核或已停用，暂不可用」）；其它平台适配器只在任务卡片做如实文字说明，不伪造调用能力。
- 发送给 Codex 的 `env` 仅在引擎自有的数据库连接上解析本机密钥；公开 API / 序列化对象不解析。

## 6.3 能力中心：专家、Skills 与开发工具

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/experts/categories` | 12 个专家分类（`key,label,description,templates[],has_template,note`）+ 工具词表 `tools[]`。无模板分类 `has_template=false` 并在 `note` 说明原因 |
| `GET /api/experts?category=&query=&favorite=` | `{experts[], templates, custom, team_roles, categories[], note}`。内置模板 6 个（`ROLE_TEMPLATES`），自定义专家即 `roles` 表真实角色；`Expert` 字段：`id, kind: template\|team_role\|custom, role_id, team_id, team_name, template_key, name, title, description, categories[], category_labels[], allowed_tools[], permissions, reasoning_level, budget_limit, max_concurrency, source: builtin_template\|role, builtin, favorite, mcp_servers[], system_prompt, version` |
| `POST /api/experts` | 201 创建自定义专家（真实 `Role` 行 + 写入 v1 `RoleVersion` 快照）。无团队时 400；`category` 非法 400；`template_key` 非法归一为 `custom` |
| `PATCH /api/experts/{expert_id}` | 更新 `name/title/description/category/system_prompt/allowed_tools/permissions/reasoning_level/budget_limit/max_concurrency`，可选 `note` 作为版本备注；`permissions` 浅合并；`version+1` 并写入 `RoleVersion` 快照。内置模板（非 `role-` 前缀）400 |
| `POST /api/experts/{expert_id}/duplicate` | 201 复制模板或角色为新的自定义角色（名称加「（副本）」，写入 v1 `RoleVersion`），无团队 400 |
| `DELETE /api/experts/{expert_id}` | 仅允许删除非内置 `role-*` → `{deleted:true, expert_id}`；模板/内置角色 400 |
| `GET /api/experts/{expert_id}/versions` | `{role_id, current_version, versions:[{id, version, note, created_at, snapshot}]}`（内置模板返回空列表 + `note`） |
| `POST /api/roles/{role_id}/favorite` | `{favorite:bool}` → `{role_id, favorite}`（仅 `roles.favorite` 列；内置模板不可收藏） |
| `GET /api/skills?category=&query=` | `{skills[], categories[]（7 类）, capabilities{...}, total, note}`。清单 = 内置本地技能（`managed=false, writable=false`，`status` 每次请求实时探测本机真实 `SKILL.md`：找到才 `installed`，否则 `external` 并说明未找到）+ 托管技能（`managed=true`，可写，带版本快照）。`note` 说明内置只读、托管可管理 |
| `GET /api/skills/{skill_key}` | `{skill, capabilities}`，不存在 404 |
| `GET /api/skills/{skill_key}/file?path=SKILL.md` | 只读读取技能目录内 UTF-8 文本文件：`{path, content, encoding:"utf-8", size, sha256}`。路径限制在技能目录内（穿越/绝对路径 400），非 UTF-8 或超过 1,000,000 字节 400，文件不存在 404，技能未安装 404 |
| `GET /api/skills/{skill_key}/attachments` | `{skill_key, files:[{path, kind: skill_md\|script\|doc\|config\|asset, size, sha256}], total, note}`；仅列真实文件元数据，不执行脚本；技能未安装 404 |
| `PUT /api/skills/{skill_key}/file` | 写入托管技能目录内文本文件（含 `SKILL.md`），请求 `{path, content, expected_sha256?}`；带 sha256 冲突检测与版本快照；内置/仓库/用户目录技能保持只读（不可写） |
| `GET /api/skills/{skill_key}/versions` | 托管技能版本快照列表 |
| `GET /api/skills/{skill_key}/diff?from=&to=` | 版本间差异（代码 / 依赖 / 权限） |
| `POST /api/skills/install` | 201 从本机目录或 Git 仓库安装为托管技能（需含 `SKILL.md`） |
| `POST /api/skills/import` | 201 上传 zip 导入为托管技能（拒绝越界路径） |
| `GET /api/skills/{skill_key}/export` | 导出技能目录与元数据为 zip |
| `POST /api/skills/{skill_key}/update` | 用新 zip 包或本机目录更新托管技能，旧版本保留快照 |
| `POST /api/skills/{skill_key}/rollback` | 回滚到历史版本快照 |
| `DELETE /api/skills/{skill_key}` | 卸载托管技能并解除专家启用绑定 |
| `GET/PUT /api/skills/{skill_key}/scope` | 读取/设置技能启用范围 `{expert_ids[], project_ids[]}` |
| `PUT /api/experts/{expert_id}/skills` | 专家-技能绑定 `{skills: string[]}`（同步写入角色 `allowed_tools` 的 `skill:<key>`） |
| `GET /api/devtools` | 开发工具真实能力矩阵：`tools[]`（`state: available\|readonly\|guarded\|unavailable`，含 `endpoint`/`note`）、`mcp:{connected, note}`、`recent_tool_events[]`。当前 Git 写操作为 `guarded`、Python pdb 调试为 `available` |

**工具词表（`GET /api/experts/categories` 的 `tools`）**：`read_files, write_files, write_docs, write_assets, run_tests, run_commands, propose_plan, review, image_generation, write_tests, inspect_diff, report_findings, changelog`。覆盖 `ROLE_TEMPLATES.allowed_tools` 中全部真实取值（测试强制校验），并保留 MCP 命名空间 `mcp:<server>[:<tool>]` 与技能绑定 `skill:<key>`。

**Skills 能力矩阵（`capabilities`）**：`read`、`read_file`、`attachments`、`edit_skill_md`、`install`、`import`、`export`、`update`、`rollback`、`uninstall`、`enable_scope` 均为 `available`（写入与管理仅作用于托管技能；内置/仓库/用户目录技能保持只读）。实现见 `services/skill_manager.py`，测试见 `tests/test_platform_ext.py` 与 `tests/test_security_policy.py`。

## 6.5 第三阶段扩展接口（并行后端实现，摘要）

以下接口由并行后端工作流实现并由 `backend/tests/test_platform_ext.py` 覆盖，详细字段以路由实现为准：

- **扩展目录与安装**：`GET /api/extensions/catalog`、`POST /api/extensions/install`、`GET /api/extensions/installed`、`DELETE /api/extensions/installed/{id}`；安装前校验来源 `review_state`（未审核/风险来源拒绝启用，策略见 §6.4）。
- **MCP 配置版本**：`GET /api/extensions/mcp/{id}/versions`、`GET /api/extensions/mcp/{id}/diff?from=&to=`。
- **连接器**：`GET /api/connectors`、`POST /api/connectors/{kind}/authorize`、`POST /api/connectors/{kind}/test`、`GET /api/connectors/{kind}/tools`、`DELETE /api/connectors/{kind}/authorization`；凭据经 `SecretStore`，连接测试真实发起，工具执行注入尚未接入任务链路。
- **来源版本与文件清单**：`GET /api/security/sources/{id}/versions`、`GET /api/security/sources/{id}/diff`、`POST /api/security/sources/{id}/rollback`、`GET /api/security/sources/{id}/files`。
- **Git 写操作（受守卫，写审计日志）**：`POST /api/projects/{id}/git/stage`、`/commit`、`/push`、`/pr`。
- **Python pdb 调试桥**：`POST /api/projects/{id}/debug/start`、`/debug/command`、`/debug/stop`、`GET /api/projects/{id}/debug/session`。

## 6.4 安全中心：可信来源、审计日志与操作审批

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/security/overview` | 安全总览：`state_counts{trusted_builtin, reviewed, pending, disabled, risk, unknown}`、`source_count/pending_count/risk_count/unknown_count`、`sources/pending_sources/risk_sources[]`、`mcp_unverified[]`、`mcp_disabled[]`、`approval_counts{pending, approved, rejected, expired}`、`pending_approvals[]`、`recent_events[]`（最近 50 条）、`review_states`、`honesty{signature, scan, trust_basis}` |
| `GET /api/security/sources` | `{sources[], states}` |
| `POST /api/security/sources` | 201 登记来源（默认 `review_state=pending`、`signature_state=unknown`、`scan_state=not_run`）；同名 409；非法状态 400 |
| `PATCH /api/security/sources/{id}` | 更新 `review_state/note/locked/pinned_version/scan_state/scan_detail/permissions`；非法状态 400；写审计事件 |
| `POST /api/security/sources/{id}/approve` | `pending/unknown/risk → reviewed` 并更新 `reviewed_at`；`trusted_builtin`、已 `reviewed`、`disabled`（已锁定）均返回 400 并说明原因 |
| `POST /api/security/sources/{id}/disable` | 紧急停用：`review_state=disabled` 且 `locked=true` |
| `POST /api/security/sources/{id}/revoke` | 撤销信任：`review_state=unknown`、`locked=false` |
| `POST /api/security/sources/{id}/quarantine` | 隔离处置：立即置 `disabled` + `locked=true`，写 `severity=danger` 审计事件；`trusted_builtin` 400 |
| `GET /api/security/events?kind=&severity=&query=&limit=&before_id=` | SQL 侧过滤与分页：`{events[], total（过滤后总数）, has_more, next_before_id}`；`limit` 1–500；`query` 对 `subject/action/detail` 做字面 LIKE 匹配（`%`/`_` 已转义） |
| `GET /api/security/events/export?format=csv\|json&kind=&severity=&query=&limit=` | 导出过滤后的审计事件（已脱敏）：`format=json`（默认）返回 `{exported_at, count, events[]}`；`format=csv` 返回带 BOM 的 CSV（列：`id,at,kind,severity,actor,subject,action,detail,scope,outcome,extra`，对 `= + - @` 开头单元格加 `'` 前缀防公式注入）。其他 `format` 400 |
| `POST /api/security/events` | 201 追加审计事件；`detail` 在写入与读取时均经 `redact` 脱敏（`sk-*`、`Bearer`、`ghp_*`、`AKIA*`、`xox*-`、`AIza*`、JWT、私钥块、`password=`/`api_key=` 等） |
| `GET /api/security/approvals?state=&action=&limit=` | `{approvals[], total, actions[], states[]}`；`state` 支持 `pending/approved/rejected/expired`（已过期的 approved 显示为 `expired`） |
| `POST /api/security/approvals` | 201 发起操作审批：`{action, target, scope?, risk?, requested_permission?, reason?, expires_at?}`。`action` 取值 `source.enable\|mcp.enable\|extension.install\|tool.run`；`target` 必填；`risk` 取值 `low\|medium\|high`；`expires_at` 必须晚于当前时间；非法参数 400。写 `approval.request` 审计事件 |
| `POST /api/security/approvals/{id}/decide` | 决策：`{approved: bool, note?, decided_by?}` → `state=approved\|rejected`；已处理 409；已过期 409 并置 `expired`；写 `approval.approve`/`approval.reject` 审计事件 |

**来源启用门禁（后端强制，`services/policy.py`）**

- `trusted_builtin` / `reviewed`：允许启用；
- `pending` / `unknown`：默认拒绝（400，`code=approval_required`）；仅当存在针对该来源的**有效** `source.enable` 审批（`state=approved`、`target` 等于来源名、`scope=global` 或匹配、未过期）时放行，并写一条 `source.enable` 审计事件记录所用审批编号；
- `disabled` / `risk`：硬拒绝（即使有审批也不放行），需先解除锁定/解决风险并重新审核。
- 审批匹配、权限交集 `permission_gaps(granted, required)` / `intersect_permissions(granted, requested)`（支持 `*` 与 `files.*` 通配）均为纯函数，见 `services/policy.py` 与 `backend/tests/test_security_policy.py`。

**前端待同步文案（前端工作流处理）**：`AuditLog.tsx` 中「过滤在 Python 侧执行 · 最多读取最近 400 条」已过时（现为 SQL 过滤 + `before_id` 分页）；`SkillsPanel.tsx` 的 SKILL.md 预览可改为调用 `GET /api/skills/{key}/file`；`ApprovalDialog.tsx` 可改为调用 `/api/security/approvals`；`SourceTable.tsx` 可增加「隔离」按钮（`POST /api/security/sources/{id}/quarantine`）。

---

## 6.5 平台扩展：托管技能、连接器、扩展目录、Git 写操作与调试

> 2026-12-30 补齐。数据目录结构：`<QF_DATA_DIR>/skills/<key>/`（托管技能）、`skill_history/<key>/v<n>-<id>/`（版本快照）、`extensions/<name>/`（托管扩展）、`tmp/`（安装/导入临时目录）。新增表：`skill_records`、`skill_versions`、`skill_scopes`、`mcp_versions`、`trusted_source_versions`、`connectors`、`extension_installs`。

### 6.5.1 托管技能（/api/skills）

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/skills/install` | 201 安装托管技能：`{source_dir?, url?, ref?, key?, name?, category?, license?, dependencies?, permissions?, note?}`（`source_dir` 与 `url` 二选一；url 支持 http(s)/ssh/git@/file，`git clone --depth 1`）。目录必须含 `SKILL.md`；`key` 默认取 `SKILL.md` front matter 的 `name` / `skill.json` / 目录名 slug；与内置或已有托管技能重名 409。写 v1 快照 |
| `POST /api/skills/import?key=&name=&note=` | 201 以原始 zip 字节（`Content-Type: application/zip`）导入；拒绝绝对路径/`..`/多根目录（400），最大 10MB、≤250 文件；写 v1 快照 |
| `PUT /api/skills/{key}/file` | 写入托管技能内文本文件：`{path, content, expected_sha256?}` → `{saved, path, sha256, size, version}`。仅托管技能可写（内置/用户目录 403）；`expected_sha256` 不一致或文件消失 409；路径隐藏/越界 400；写后自动生成新版本快照 |
| `GET /api/skills/{key}/versions` | `{skill_key, managed, current_version, versions:[{version, note, created_at, files_count, total_bytes}], note?}` |
| `GET /api/skills/{key}/diff?from_version=&to_version=` | 版本差异：`{from_version, to_version, summary, code_diff:[{path,status,binary,added,removed,lines}], dependency_diff:{added,removed}, permission_diff:{added,removed}}` |
| `POST /api/skills/{key}/update?note=` | 以原始 zip 字节更新托管技能：替换文件、`version+1`、记录快照（旧版本保留）；元数据（name/dependencies/permissions）来自新包 `SKILL.md`/`skill.json` |
| `POST /api/skills/{key}/rollback` | `{to_version}` → 恢复该版本快照内容并记录为新版本（`version+1`，note=`回滚到 vN`） |
| `DELETE /api/skills/{key}` | 卸载托管技能：删除目录、版本记录、范围记录并移除所有角色 `allowed_tools` 中的 `skill:<key>` |
| `GET /api/skills/{key}/export` | 下载 zip（`<key>/...` + `<key>/skill-meta.json`）；内置技能同样可导出 |
| `GET /api/skills/{key}/scope` | `{skill_key, expert_ids, project_ids, effective_expert_ids, updated_at}` |
| `PUT /api/skills/{key}/scope` | `{expert_ids, project_ids}` → 校验角色/项目存在，按勾选同步各角色 `allowed_tools` 中的 `skill:<key>` 并存储项目范围 |
| `PUT /api/experts/{expert_id}/skills` | `{skills:[key]}` → 仅 `role-*` 专家；校验技能存在；用 `skill:<key>` 替换 `allowed_tools` 中既有 `skill:*` 项，其他工具保持不变 |

`GET /api/skills` 现在合并内置只读技能与托管技能（托管项带 `managed:true, writable:true, current_version`）。`SKILLS_CAPABILITIES` 全部为 `available`；内置 / 用户目录技能仍为只读（`PUT .../file` 返回 403，提示先导出后导入为托管技能）。

### 6.5.2 连接器（/api/connectors）

支持 7 类连接器：`github`、`docs`、`search`、`research`、`design`（Figma）、`database`、`playwright`。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/connectors` | `{connectors:[{kind,label,category,description,auth_mode,status,authorized,needs_base_url,base_url,has_secret,token_label,last_checked_at,last_error,tools:[{name,description,permission}],note}], total, connected, note}` |
| `POST /api/connectors/{kind}/authorize` | `{token?, base_url?}`：令牌写入 SecretStore（只保存引用）；`github/design/search` 需要 token；`docs/research/database` 允许无 token；local 类型（playwright）400 |
| `POST /api/connectors/{kind}/test` | 真实探测：github → `GET https://api.github.com/user`；design → `GET https://api.figma.com/v1/me`；docs/search/research → `GET base_url`（可选 Bearer）；database → TCP 连通性（`host:port`，不执行 SQL）；playwright → 本地 Python 包/CLI 探测。返回 `{kind, ok, status: connected|error|available|unavailable, message, checked_at}` 并写 `connector.test` 审计事件 |
| `GET /api/connectors/{kind}/tools` | `{kind, status, connected, tools:[...], note}`（工具为声明定义，未连接也可查看） |
| `DELETE /api/connectors/{kind}/authorization` | 删除凭据并重置为 `unauthorized` |

`extensions/summary.connectors` 为 `{state:"available", kinds:[...], note}`。

### 6.5.3 扩展目录与安装（/api/extensions）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/extensions/catalog` | 目录来自可信来源：`{items:[{source_id,name,kind,url,publisher,version,...,review_state,installable,dependencies,permissions,installs,note}], total, installable_count, supported_kinds:["skill","mcp","extension","plugin"], kinds:[{key,label,hint}], note}`。仅 `reviewed` / `trusted_builtin` 为 `installable` |
| `POST /api/extensions/install` | `{source, kind?, local_dir?, name?, mcp?}`：来源非 reviewed/trusted_builtin 一律 **403**；`skill` 需 `local_dir`（含 SKILL.md，转为托管技能并绑定 source_id）；`mcp` 需 `mcp:{label,command:[...],args?,cwd?,description?}`（注册并绑定 source_id）；`extension/plugin` 需 `local_dir`（复制到 `<data_dir>/extensions/<name>/`，≤200 文件 / 5MB） |
| `GET /api/extensions/installed` | `{installed:[{id,name,kind,source_id,source_name,version,status,local_dir,files,installed_at,note}], total}` |
| `DELETE /api/extensions/installed/{id}` | 卸载：技能类卸载托管技能、MCP 类删除服务器、扩展类删除托管目录与记录 |
| `GET /api/extensions/mcp/{id}/versions` | MCP 配置快照（创建/更新时写入）：`{server_id, current_version, versions:[{version,note,created_at,snapshot}]}`（快照不含凭据值） |
| `GET /api/extensions/mcp/{id}/diff?from_version=&to_version=` | 配置差异：`{from_version, to_version, summary, code_diff:[{path,field,status,added,removed,lines}], dependency_diff（工具列表变化）, permission_diff（allowed_tools 与来源绑定变化）}` |

### 6.5.4 可信来源版本 / 回滚 / 本地文件清单（/api/security）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/security/sources/{id}/versions` | `{source_id, current_version, versions:[{version,note,created_at,snapshot}]}`；登记/更新/审核/停用/撤销/隔离/回滚都会写快照 |
| `GET /api/security/sources/{id}/diff?from_version=&to_version=` | 元数据 / 依赖 / 声明权限差异（同 VersionDiff 结构） |
| `POST /api/security/sources/{id}/rollback` | `{to_version}` → 仅恢复 `url/publisher/version/commit/checksum/signature/pinned_version/note/dependencies/permissions/scan_state/scan_detail`；**不改变 `review_state` / `locked`**（防止回滚绕过审核），写 `source.rollback` 审计事件 |
| `GET /api/security/sources/{id}/files` | 本地目录来源（`file://`、本机绝对路径）或 `kind=skill` 且名称/地址对应已安装技能目录时列出文件元数据（≤200 个）；其他来源 400 并说明原因 |

`PATCH /api/security/sources/{id}` 扩展可编辑 `url/publisher/version/commit/checksum/signature/dependencies`（便于元数据更新、差异比较与回滚）。

### 6.5.5 Git 写操作（/api/projects/{id}/git）

所有写操作均需 `confirm: true`（缺失返回 400 并要求确认），执行后写入安全审计日志（`git.stage` / `git.commit` / `git.push` / `git.pr`）；失败写入 `outcome=failed` 并返回真实 Git/gh 错误。

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/projects/{id}/git/stage` | `{paths:[相对路径]}` → `git add -- <paths>`；绝对路径/`..`/盘符 400 |
| `POST /api/projects/{id}/git/commit` | `{message, paths?, confirm}` → 可选先暂存 `paths`；无已暂存更改 400；返回 `{committed, sha, message, output}` |
| `POST /api/projects/{id}/git/push` | `{remote?="origin", branch?, confirm}` → `git push remote branch`（180s 超时）；返回 `{pushed, remote, branch, output}` |
| `POST /api/projects/{id}/git/pr` | `{title, body?, base?, head?, confirm}` → 调用本机 `gh pr create`；未安装 gh 或未登录返回 400 真实原因 |

### 6.5.6 Python pdb 调试桥（/api/projects/{id}/debug）

真实 `python -I -m pdb <script> [args]` 子进程（非 DAP）；脚本必须是项目目录内相对路径的 `.py` 文件；每个项目只保留最近一个会话（最多 4 个全局会话）。

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/projects/{id}/debug/start` | `{script, args?}` → `{session_id, script, args, state: paused|running|exited, exit_code, output}` |
| `POST /api/projects/{id}/debug/command` | `{session_id, command}` → 写入 pdb stdin 并等待提示符（≤4s）→ `{session_id, command, output, state, exit_code, prompt}` |
| `POST /api/projects/{id}/debug/stop` | `{session_id?}` → 终止会话并返回 `{stopped}` |
| `GET /api/projects/{id}/debug/session` | `{active, session|null}` |

`GET /api/devtools` 中 `debug` 变为 `available`（note：Python pdb 调试会话），`git` 变为 `guarded`（写操作需确认并写审计）。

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


## Dot RC1

Desktop candidate only. Owner selects a time window (1–44640 minutes or timezone-aware start/end, maximum 31 days), project/team and accounts. Execution requires a separate opt-in on write/control. Use signed draft PROJECT src/new.py TITLE, schedule PROJECT TASK, then execute PROJECT TASK PLAN VERSION with that exact version. One new file per fresh draft. Two CLI launches reserved per task, no monetary guarantee. No merge, release, shell, MCP or paid API authority. Restart/revocation invalidates execution. Pending Windows isolation and provider enforcement validation. Do not use on production data.

桌面端的独立签名业务接口、权限边界和验收步骤见 [CEO v2](CEO-V2.md)。

## 2027-01-01 P0/P1 增量（B1–B7）

> 对应 `QF-110-P01-R1` B1–B7。新增接口统一返回 `{"detail": {"code": "...", "message": "..."}}` 或成功 JSON；下表未列出字段以实际响应为准。所有接口仍只监听 `127.0.0.1`。

### 错误形态与新增枚举

- 结构化错误：`{"detail": {"code": "string", "message": "中文说明", ...}}`；HTTP 400（参数/业务）、403（工具/权限拒绝）、404、409（状态冲突/重放/过期）、422（Schema 校验）。
- `control_intent.action`：`pause` / `resume` / `cancel` / `steer`；状态 `accepted` / `completed` / `failed` / `stop_unconfirmed`。
- `close_behavior`：`exit`（默认，关闭即退出） / `tray`（最小化到托盘，仅在用户显式选择且托盘可用时生效）。
- 生命周期 `lifecycle.phase`：`visible` / `tray` / `draining` / `exited`；`trayStatus`：`idle` / `running` / `paused` / `error`；退出 `mode`：`wait` / `stop` / `cancel`。
- 更新通道 `channel`：`stable` / `preview`；架构 `arch`：`x64` / `arm64`；状态：`idle → checking → available/current/error → confirmed → downloading → verified → draining → backed_up → installing → health_check → ready/recovery`。
- 审查角色 `review_role`：`code_review` / `security_review`；结论 `verdict`：`pass` / `changes_requested` / `blocked`；`review_decision.kind`：`code_review` / `security_review`。
- 供应链审查状态：`discovered → quarantined → reviewed → approved → enabled`，分支 `blocked` / `revoked`。
- `quota_source` 仍仅允许 `provider_reported` / `manual` / `estimated` / `simulated`；未知余额保持 `null`，不显示为 0。

### 1. 问题分类、统一标题与全局约束（B1）

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/tasks` / `PATCH /api/tasks/{id}` | 新增 `execution_plan`（允许字段 `tier`/`effort`/`timeoutSeconds`/`extensionSeconds`/`taskType`/`risk`/`callUpperBound`），非法返回 400；显式 `null` 表示删除该字段。`title` 经 `services/title_policy.py` 规范化与长度限制。 |

示例（成功）：

```json
POST /api/tasks {"title":" 修复 登录  超时 ","role_id":2,"execution_plan":{"tier":"M","effort":"high","timeoutSeconds":300}}
→ 201 {"task":{"execution_plan":{"tier":"M","effort":"high","timeoutSeconds":300}, ...}}
```

反例：`{"execution_plan":{"effort":"extreme"}}` → `400 {"detail":{"code":"invalid_execution_plan","message":"..."}}`；`{"execution_plan":{"callUpperBound":-1}}` → 400（错误已脱敏，不回显敏感值）。

### 2. 按需团队、预检与归档（B2）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/teams/{id}/impact` | 归档/修改影响面（引用该团队的项目与任务计数）。 |
| `GET /api/teams/{id}/preflight` | 绑定完整性、模型能力、账号可用性与缺失项清单。 |
| `POST /api/teams/{id}/archive` / `restore` | 归档保留历史（`archived_at`）与恢复；`revision` 递增。 |
| `POST /api/teams` | 角色绑定不再接受 `model_id` 以外的隐式回退；给出 `account_id` 且非空时返回 400（改为显式绑定）。 |
| `GET/POST /api/model-pool/...`（`/api/model-pool/rules` 等） | 授权池配对、批选与范围期限；策略只作用于后续新任务，不追溯已运行任务。 |
| `GET /api/teams/{id}/expected-revision` / `empty_roles` | 并发修改基于 `revision` 的 CAS 校验；空角色列表。 |

示例：`POST /api/teams/1/archive` → 200 `{"team": {"archived_at": "2027-01-01T12:00:00Z", "revision": 3, ...}}`。
反例：对已归档团队创建任务 → `409 {"detail":{"code":"team_archived","message":"团队已归档..."}}`。

### 3. 幂等账本、四层硬预算与额度（B3）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/usage/ledger` | 只读查询 `usage_observations` / `usage_postings`（支持按任务、账号、provider 过滤）；未知值保持 `null`。 |
| `POST /api/usage/ledger/observations` | 追加观测（`basis`: `delta`/`request_total`/`session_total`/`thread_total`/`balance_snapshot`；无稳定 `event_key` 的 `delta` 仅待复核，不计入确认合计）。 |
| `GET/PUT /api/budget/policies` | 预算策略（scope: `task`/`account`/`project`/`global`；unit: `tokens`/`credits`/`usd`；window）。 |
| `POST /api/budgets/reservations/{call_id}` (`reserve`/`settle` 流程由引擎内部调用) | 预留上限不直接释放；`settle` 以实际消耗结算并把差额退回。 |

示例：预留 0.50 后实际结算 0.20 → 预算占用 0.20；同一 `call_id` + `policy_id` 重放返回原记录（不重复扣减）。
反例：`cap=0` 或已用+未决 ≥ cap → 调度前 `409 budget_exceeded` / `budget_zero_cap` / `budget_frozen`，任务不派发。累计计数乱序或重复值以高水位处理（delta=0），不重复计费。

### 4. 控制意图、假时钟看门狗（B4）

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/tasks/{id}/control` | 请求体 `{commandId, action, expectedRevision?, runId?, payload?}`；`commandId` 幂等：相同内容返回 `duplicate:true`，不同内容 409 `command_conflict`；过期 `expectedRevision` → 409 `stale_revision`；终态写控制 → 409 `terminal_state`；取消优先于其他控制；无法确认停止返回 `status:"stop_unconfirmed"`（显式，不假装已停止）。 |
| `GET /api/tasks/{id}/control/{commandId}` | 查询某控制令状态与结果。 |
| `POST /api/tasks/{id}/control/watchdog`（或引擎内部 tick） | 假时钟驱动的超时/无进展守卫：超时由任务 `execution_plan` 与档位共同决定，先安全停止并保留证据，不静默续跑。 |

示例：相同 `commandId=cmd-1` + `{"action":"steer","payload":{"message":"优先修复测试"}}` 两次 → 第二次 `duplicate:true` 且 `operationId` 相同。
反例：`{"action":"steer","payload":{"message":" "}}` → 422；对已取消任务再次 pause → `409 {"detail":{"code":"terminal_state",...}}`。

### 5. 有效参数、能力矩阵、会话隔离、工具面、清单与独立双审（B5）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/capabilities/matrix?kind=&provider_id=&account_id=` | 平台能力矩阵（session/effort/tools/streaming 等状态 `supported/unsupported/unknown/conditional`），`evidenceAt`/`contractErrors`。 |
| `GET /api/tools/catalog?project_id=&task_id=&role_id=&provider_id=&platform_kind=&scope=&allow_write=&allow_commands=&allow_network=&allow_browser=` | 统一 15 个工具按平台通道（native/bridge/unsupported）、项目策略、角色、权限和 grant 裁剪后的可用目录。 |
| `POST /api/tools/authorize` | 服务端在真实调用时复检；拒绝返回 403 `{"detail":{"code":"path_outside|sensitive_path|command_denied|platform_unsupported|...","message":"...","tool":"..."}}`。 |
| `GET /api/tasks/{id}/evidence?kind=&limit=` | 任务证据（file/test/review/guard/manifest/params），payload 已脱敏。 |
| `GET /api/tasks/{id}/reviews` | 该任务分类 `classification`、`dualReviewRequired`、最新 code/security 审查与决定（`review_decisions`）。 |
| `GET /api/tasks/{id}/snapshot?run_id=&phase=` | 运行快照（`run_snapshots`），包含有效 effort/超时/预算预留、上下文包与工具范围。 |
| `GET /api/tasks/{id}/sessions` | 会话绑定（`session_bindings`）视图：`resolve_binding`/隔离原因（如 `changed:model`、`sensitive_review_isolated`、`worktree_base_changed`）。 |
| `GET /api/supply/reviews` / `POST /api/supply/reviews` | 第三方组件审查登记（201）；未知字段或类型错误 400。 |
| `GET /api/supply/reviews/{id}` | 单条审查详情（静态检查项与状态）。 |
| `POST /api/supply/reviews/{id}/approve` / `enable` / `revoke` | 状态迁移；`enable` 需通过 grant、摘要与审查校验。 |
| `POST /api/supply/check-enable` | 启用前复检：`not_reviewed`/`revoked`/`blocked`/`not_approved`/`digest_mismatch`/`grant_denied`。 |
| `POST /api/supply/check-url` | URL 与重定向白名单校验：仅 `https`、禁止凭据@与控制字符、本机地址拒绝 `url_host_local`，非法 `url_host_invalid`。 |
| `GET /api/harness/status` | B5 harness 汇总（各子能力与已配置项）。 |

示例：`POST /api/supply/reviews` 提交 `{itemKey:"skill:foo", ...}` → 201 `{review:{id, state:"discovered", ...}}`；经 `approve` 后 `{state:"approved"}`。
反例：`POST /api/supply/check-url {"url":"http://example.com/a"}` → 400 `url_invalid`；`{"url":"https://localhost/a"}` → 400 `url_host_local`；未审查直接 `enable` → 409 `not_reviewed`。

### 6. GitHub 正规授权与仓库导入（B6）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/connectors/github/account` | 当前授权账号别名、scope 来源（`scopeSource`，细粒度令牌/App 不可得时为空数组）、组织（`organizationsPartial` 部分失败标示）与验证说明。 |
| `GET /api/connectors/github/repositories?cursor=&q=&owner=` | 分页列出可访问仓库：`items[{repositoryId, fullName, visibility, defaultBranch, canRead, archived}]`, `nextCursor`, `partial`, `error`, `observedAt`。游标绑定账号与查询；只跟随受信 `Link rel=next` 且限定同仓库 API；按 repositoryId 去重；`partial=true` 不冒充全量；撤销授权清空游标与受保护缓存。 |
| `POST /api/projects/import/github` | 请求体 `{repositoryId, ref?, path, idempotencyKey, name?, description?, teamId?, codeDir?, artDir?}`；返回 `{project, import:{repositoryId, fullName, ref, requestedRef, headSha, path, projectId, webUrl, importedAt}, idempotent}`。服务端复验权限、官方地址与 ref；已有非空目录拒绝（409 `github_target_not_empty`）；隔离临时目录克隆，不执行钩子、子模块、外部过滤器或仓库脚本；成功核对 HEAD 并写项目；幂等键重放返回 200 与相同结果；失败仅回收本次创建的安全临时项。 |
| `POST /api/connectors/github/oauth/start` | 返回 `{url, scope, redirect_uri, expires_in:600}`；PKCE S256 + 一次性 state；`QF_GITHUB_OAUTH_SCOPE` 可配置（默认 `read:user`；私有仓库需 `repo` 或只读 GitHub App）；未注册应用 409 `github_app_missing`。 |
| `GET /api/connectors/github/oauth/callback?state=&code=&error=` | 成功后保存凭据并清空缓存；用户取消 `github_oauth_cancelled`，过期/状态不匹配 `github_oauth_state_invalid`（400）。 |
| `DELETE /api/connectors/github/authorization` | 撤销并清空仓库缓存/游标。 |

示例：`GET /api/connectors/github/repositories?q=quota` → 200 `{"items":[...],"nextCursor":"...","partial":false,"observedAt":"..."}`。
反例：未连接 → 409 `github_not_connected`；401 `github_unauthorized`；403 限流 `github_rate_limited`（带 `retryAt`）/权限 `github_forbidden`；404 `github_not_found`；429 `github_rate_limited`；网络失败 `github_network_error`；非官方地址/跨仓库拒绝 `github_untrusted_source`。

### 7. 生命周期、托盘、退出与签名更新门禁（B7）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/lifecycle/state` | 返回 `{phase, trayVisible, trayAvailable, trayStatus, trayLabel, closeBehavior, engineState, activeTaskIds, activeTasks, pendingReservations, quitMode, quitConfirmed, updateReserved, lastError, lastReceipt}`。 |
| `POST /api/lifecycle/tray` | `{action:"hide"|"restore"|"probe", trayAvailable:bool}`；托盘不可用 `hide` 返回 409 `tray_unavailable` 且窗口保持可见；draining/已退出拒绝隐藏。 |
| `POST /api/lifecycle/quit` | `{mode:"wait"|"stop"|"cancel", waitSeconds?:0..120}`。`wait`/`stop` 先冻结新调度；活动任务未确认停止返回 `confirmed:false, phase:"draining", reason:"active_tasks", activeTaskIds:[...]`（可重试或 `cancel`）；历史未决预算预留返回 `reason:"pending_writes"`；全部确认后 `phase:"exited", confirmed:true` 并停止调度，重复退出幂等返回 `alreadyExited:true`。`cancel` 仅在 draining 可用（409 `not_draining`），恢复调度。更新进行中退出/退出中更新均返回 409 `update_in_progress` / `update_busy`。 |
| `PATCH /api/settings` | 新增 `close_behavior: "exit"|"tray"`（默认 `exit`）；非法值 422。桌面壳仅当 `close_behavior=="tray"` 且托盘可用且非 draining 时隐藏窗口，否则关闭窗口即退出；托盘左键恢复、菜单提供恢复窗口/查看任务/显式退出，tooltip 展示运行/暂停/错误与活动任务数。 |
| `GET /api/updates/status` | 更新门禁当前状态、历史迁移、通道、仓库、安装能力（`supported`, `publicKeyConfigured`, `installed`, `reason`, `releasePage`）、缓存与确认记录。 |
| `POST /api/updates/check` | `{channel:"stable"|"preview", arch?, currentVersion?, networkMode?:"direct"|"system"}`。固定仓库 `MajorYun/QuotaForge`：stable 仅读 `releases/latest/download/latest.json`（404 → `stable_manifest_missing`「当前没有可用的正式版清单」，不切 RC）；preview 分页读取 releases（过滤 draft/缺资产/低版本，跟随受信 Link）。返回 `{state, channel, arch, currentVersion, offer, error, cache{etag, checkedAt, notModified, stale, cachedVersion}, source, observedAt, install{..., installAllowed}}`。ETag 合并/304 复用；网络 36 秒整体期限、单次 12 秒、暂时错误最多重试一次，`network.attempts` 提供不含凭据的阶段、路由、次数、耗时、HTTP状态与失败类别；并发检查 409 `update_check_busy`。离线失败仅展示过期缓存、在线证明失效且 `installAllowed:false`。原生安装器传输独立。见 [更新网络](RC7-UPDATE-NETWORK.md)。 |
| `POST /api/updates/confirm` | `{channel, offer, arch?, currentVersion?}` 需先检查且能力受支持；报价/摘要/来源变化返回 409 `offer_changed`，过期 `offer_stale`，不支持 `install_unsupported`。返回 `{confirmation:{confirmationId,digest,offer,confirmedAt}, state:"confirmed"}`。 |
| `POST /api/updates/verify-install` | `{channel, offer, confirmationId, arch?, currentVersion?}` 安装前复验；拒绝 `not_confirmed`/`offer_changed`/`offer_stale`/`downgrade_blocked`/`signature_mismatch`/`install_unsupported`。 |
| `POST /api/updates/transition` | `{event, detail?}` 状态机迁移；非法迁移 409 `invalid_transition`。 |
| `POST /api/updates/backup` | 仅 `confirmed` 状态可执行；预留更新互斥（活动任务/退出中 409 `update_busy`），冻结调度，推进 `downloading → verified → draining`，以 SQLite backup API 生成一致备份 `data_dir/backups/pre-update-<tag>.db` + 清单 JSON（完整性/外键/计数/授权面/账本摘要），推进到 `backed_up`；失败释放预留并恢复调度。 |
| `POST /api/updates/verify-restore?backupPath=&manifestPath=` | 校验备份可恢复：`integrity_check`、`foreign_key_check`、项目/团队/任务计数与清单一致。 |
| `POST /api/updates/health-check` | 安装后健康检查：版本匹配、数据库完整性、项目/团队/任务/账本不减少、授权面未扩张（`no_grant_expansion`）、唯一监听端口。 |

错误分类（更新检查）：`stable_manifest_missing`、`rate_limited`（401/403/429 等区分；带 `retryAfter`/`retryAt`，来源 `Retry-After` 与 `X-RateLimit-Reset`）、`forbidden`、`unauthorized`、`not_found`、`server_error`、`timeout`、`dns_error`、`tls_error`、`network_error`、`manifest_untrusted`、`signature_invalid`、`signature_mismatch`、`downgrade_blocked`、`cache_missing`。不会借用用户 GitHub 登录绕过限流。

### 新增 WebSocket / 事件

- `lifecycle`：`{phase, mode?, trayVisible?, confirmed?, ...}`（托盘切换、draining、exited、cancel）。
- `settings_update`：运行时设置变更（含 `close_behavior`）。
- 既有 `quota_update`、`quota_alert`、`task_status`、`task_event`、`control` 等保持；所有事件仍仅为变更信号，权威状态经 REST 拉取。

### 迁移与兼容

- 当前 Alembic 单头：`5e8c68bc826b`（链：`fcac41c50705 → 0462b9b07f73 → 1494c4b3ba9f → 218ef69601ca → 7c1a9e5d2b04 → 9d4e6f8a1b23 → 461a89876d1a → 6f584486f804 → 3bb7195ecb5d → 5e8c68bc826b`）。
- 新表：`budget_policies`、`budget_reservations`、`usage_observations`、`usage_postings`、`usage_session_aliases`、`control_intents`、`run_snapshots`、`session_bindings`、`evidence`、`review_decisions`、`supply_reviews`；`tasks` 新增 `execution_plan`（默认 `{}`）与 `revision` 等，`teams` 新增 `archived_at`/`revision`。
- 旧 `usage_records` 保持不动；新账本表初始为空（不重复计量）。旧任务可查询，旧授权不扩张、未决运行重启后恢复为 interrupted/pending 并写恢复事件。

### 独立审计修订（候选）

- CEO v2 的签名 stop 对已授权且正在执行的本 grant 任务可返回 status=stop_requested、confirmed=false；调用方须继续查 status 及真实运行终态，不提前显示已停止。模型 bind/prompt 逐项校对选中账号与模型指纹。
- tools/authorize 的 previewOnly=true 表示预检结果，非所有原生 CLI 工具调用的强制授权。
- supply/reviews 记录的 metadataOnly=true 表示仅元数据静态审查；自报 signatureState=verified 不认可为验签，缺 actualDigest 不得启用，旧策略版本须重新审核。摘要匹配不等于软件来源签名已验证。
- 配置硬预算的调用缺对应单位预占上界会以 budget_bound_unknown 停止派发；不把未报量自动结算为零。外部 CLI 声明上界不是服务商保证的硬消费限制。
