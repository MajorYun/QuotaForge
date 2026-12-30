# 后端交接：能力中心与安全中心（后端已审查并统一实现）

> 2026-12-30 更新见 [Windows 验收记录](WINDOWS-ACCEPTANCE.md)。下文早期里程碑的完成情况以该记录为准。

> 状态：**已由后端工作流审查、统一实现并回归（2026-12-30）**。本文档保留为交接记录：前端草稿契约已全部由后端接管，新增的审批/门禁/导出/技能文件读取见 `docs/API.md` §6.3–§6.4 与 `backend/tests/test_security_policy.py`。文末 §4 的待统一项已逐条标注处理结果；仍标「未实现」的接口是后续工作，不是本阶段阻塞项。
>
> 约束：以下文件**未回滚、未覆盖**任何并行后端工作流（MCP 服务器 `api/extensions.py` / `services/mcp_*.py`、`providers/base.py`、`providers/codex.py`、`services/engine.py` 等）的成果。工作区中并行工作流与本人改动在 `backend/app/main.py`、`backend/app/models.py` 两个文件中**混写**，审查时请按下面的“文件归属”逐段核对。

---

## 0. 背景与范围

| 项 | 内容 |
| --- | --- |
| 分支 | `feat/desktop-workbench`（不合并 main、不自动 push） |
| 本阶段前端交付 | 「能力中心」（专家 / Skills / 插件与连接器 / 开发工具）+「安全中心」+ 工作台内按任务的工具调用/测试/用量/技能面板 |
| 后端归属 | **本人已写出的接口为草稿契约**，前端按此实现并显式标注“未实现/待联调”；正式实现、权限强制校验、迁移合并、测试补全统一由后端 Agent 完成 |
| 关键原则 | 前端只做展示与交互；**安全权限必须由后端强制验证**（本阶段后端草稿仅含记录层，尚未包含策略执行层，见 §4） |

---

## 1. 文件清单与归属

### 1.1 本人新增（草稿，需后端 Agent 审查/改写/合并）

| 文件 | 说明 |
| --- | --- |
| `backend/app/services/capability.py` | 专家分类（12 个）、模板-分类映射、无模板分类的诚实说明、专家工具词表（9 个）、Skills 7 分类、只读技能登记表、Skills 能力矩阵、插件/连接器 7 分类 |
| `backend/app/services/security_audit.py` | 可信来源状态枚举、来源生命周期（创建/更新/审核/停用/撤销）、安全总览聚合、审计事件追加与查询（`redact` 脱敏） |
| `backend/app/api/capability.py` | `GET /api/experts/categories`、`POST /api/roles/{role_id}/favorite`、`GET/POST /api/experts`、`PATCH/DELETE /api/experts/{expert_id}`、`POST /api/experts/{expert_id}/duplicate`、`GET /api/experts/{expert_id}/versions`、`GET /api/skills`、`GET /api/skills/{skill_key}`、`GET /api/devtools` |
| `backend/app/api/security.py` | `GET /api/security/overview`、`GET/POST /api/security/sources`、`PATCH /api/security/sources/{id}`、`POST /api/security/sources/{id}/approve|disable|revoke`、`GET/POST /api/security/events` |
| `backend/alembic/versions/218ef69601ca_trusted_sources_security_audit_events_.py` | 建 `trusted_sources`、`security_audit_events` 两张表；`roles.favorite` 列（`server_default=sa.text('0')`）；`down_revision = "1494c4b3ba9f"`（MCP 迁移） |
| `backend/tests/test_capability_security.py` | 7 项测试，覆盖分类诚实性、专家列表/创建/收藏/编辑/复制/删除、Skills 只读、开发工具矩阵、来源生命周期、审计脱敏与筛选。本机已跑通 7 项（完整套件曾被打断，需要后端 Agent 在统一环境重跑） |

### 1.2 本人对既有文件的追加（在并行工作流改动之上，未回滚对方内容）

| 文件 | 本人追加内容 |
| --- | --- |
| `backend/app/main.py` | 导入 `capability`、`security` 并对 `capability.router`、`security.router` 执行 `include_router`；`extensions` 的导入与注册属于并行 MCP 工作流 |
| `backend/app/models.py` | `Role.favorite` 列；新增 `TrustedSource`、`SecurityAuditEvent` 两个模型；其余改动（如 `MCPServer`、任务相关）属于并行工作流 |

> 注意：`main.py` / `models.py` 中同时包含并行后端工作流（MCP 服务器等）的修改，**审查合并时请按 diff 分段处理，不要整体回退**。

### 1.3 并行后端工作流（非本人产出，仅供对照，未改动）

`backend/app/api/extensions.py`、`backend/app/services/mcp_client.py`、`backend/app/services/mcp_service.py`、`backend/tests/fake_mcp_server.py`、`backend/tests/test_extensions_mcp.py`、`backend/alembic/versions/1494c4b3ba9f_mcp_servers.py`；以及工作区中 `backend/app/api/tasks.py`、`providers/base.py`、`providers/codex.py`、`services/engine.py`、`backend/tests/conftest.py` 的现有改动。

---

## 2. 已约定接口契约（前端已按此对接）

通用约定：`/api` 前缀；错误 `{"detail": "...", "code": "可选"}`；时间 ISO-8601 UTC；本地单用户、仅 127.0.0.1，无登录鉴权（但安全策略仍须后端强制）。

### 2.1 专家（Experts）

#### `GET /api/experts/categories`

```json
{
  "categories": [
    { "key": "product", "label": "产品", "description": "…", "templates": ["architect"], "has_template": true, "note": "" },
    { "key": "database", "label": "数据库", "description": "…", "templates": [], "has_template": false,
      "note": "仓库暂无数据库专用角色模板，可基于「开发工程师」模板创建自定义专家。" }
  ],
  "tools": [
    { "key": "read_files", "label": "读取文件", "description": "…" }
  ]
}
```

- 12 个分类固定：`product, architecture, frontend, backend, uiux, art, qa, security, ops, database, writing, research`。
- 分类无内置模板时 `has_template=false` 且 `note` 解释原因（当前 `database`、`research` 无模板；`uiux` 由 `art_director` 覆盖、`writing` 由 `release_engineer` 覆盖）。
- 工具词表：`read_files, write_files, write_docs, write_assets, run_tests, run_commands, propose_plan, review, image_generation`。注意与 `ROLE_TEMPLATES.allowed_tools` 中的真实值（`write_tests, inspect_diff, report_findings, changelog`）存在差异——见 §4 待统一项。

#### `GET /api/experts?category=&query=&favorite=`

```json
{
  "experts": [Expert],
  "templates": 6,
  "custom": 0,
  "team_roles": 0,
  "categories": ["product", "…"],
  "note": "内置模板来自可执行的角色配置；自定义专家即团队中的角色。…"
}
```

`Expert` 结构（模板与角色两种来源统一）：

```json
{
  "id": "developer | role-12",
  "kind": "template | team_role | custom",
  "role_id": null,
  "team_id": null,
  "team_name": null,
  "template_key": "developer",
  "name": "开发工程师",
  "title": "Full-stack Engineer",
  "description": "…",
  "categories": ["frontend", "backend"],
  "category_labels": ["前端", "后端"],
  "allowed_tools": ["read_files", "write_files", "run_tests"],
  "permissions": { "edit_files": true, "run_commands": true },
  "reasoning_level": "medium",
  "budget_limit": null,
  "max_concurrency": 1,
  "source": "builtin_template | role",
  "builtin": true,
  "favorite": false,
  "system_prompt": "…",
  "version": 1
}
```

- 内置模板 6 个（来自 `services/prompts.py` 的 `ROLE_TEMPLATES`）：`architect`、`art_director`、`developer`、`qa`、`reviewer`、`release_engineer`。
- 自定义专家就是 `roles` 表中的真实角色；分类优先读 `role.permissions.category`，缺省按 `template_key` 映射。
- `favorite=true` 仅筛选收藏项（内置模板当前不可收藏，需后端确认是否支持模板级收藏）。

#### `POST /api/experts` → `201 Expert`

请求体：

```json
{
  "name": "数据库专家",
  "title": "Database Expert",
  "description": "数据建模与迁移",
  "category": "database",
  "template_key": "custom",
  "system_prompt": "你是数据库专家。",
  "team_id": 1,
  "allowed_tools": ["read_files"],
  "permissions": {},
  "reasoning_level": "high",
  "budget_limit": null,
  "max_concurrency": 1
}
```

- 无团队时返回 `400 {"detail":"尚未创建团队：请先在 AI 团队中创建一个团队，再创建专家"}`；`category` 非法返回 400；`template_key` 非法自动归一为 `custom`。
- 生成的 `role.name` 会 `strip()`；未提供 `system_prompt` 时写入默认提示词。
- 创建成功后 `permissions.category` 记录所选分类。

#### `PATCH /api/experts/{expert_id}`

可更新字段：`name, title, description, category, system_prompt, allowed_tools, permissions, reasoning_level, budget_limit, max_concurrency`。`permissions` 浅合并；每次更新 `version + 1`。
- `expert_id` 为内置模板（非 `role-` 前缀）时返回 `400 {"detail":"内置模板通过 AI 团队创建角色后修改；模板本身不可直接编辑"}`。

#### `POST /api/experts/{expert_id}/duplicate` → `201 Expert`

复制模板或角色为新的自定义角色（名称加「（副本）」），要求已有团队（否则 400）。

#### `DELETE /api/experts/{expert_id}`

- 只允许删除 `role-*` 且非内置角色；内置模板/内置角色返回 400。
- 返回 `{"deleted": true, "expert_id": "role-12"}`。

#### `GET /api/experts/{expert_id}/versions`

```json
{ "versions": [ { "version": 2, "note": "", "created_at": "2026-12-30T…Z", "snapshot": { } } ],
  "note": "内置模板没有版本历史；复制为自定义专家后可比较修改版本。" }
```

- 内置模板返回空列表 + `note`；自定义专家读 `RoleVersion` 表（需同时检查 `PATCH /api/roles/{id}` 是否写入版本快照——见 §4）。

#### `POST /api/roles/{role_id}/favorite`

```json
// request
{ "favorite": true }
// response
{ "role_id": 12, "favorite": true }
```

- 角色不存在 404；仅作用于 `roles.favorite` 列。

### 2.2 Skills（当前只读）

#### `GET /api/skills?category=&query=`

```json
{
  "skills": [
    {
      "key": "impeccable",
      "name": "Impeccable 前端设计",
      "category": "design",
      "summary": "…",
      "scenarios": ["界面重设计", "视觉走查", "设计系统规范化"],
      "example": "…",
      "source": "local",
      "source_ref": ".workbuddy/skills/impeccable/SKILL.md",
      "version": "local",
      "license": "Apache-2.0",
      "dependencies": [],
      "platforms": ["windows", "macos", "linux"],
      "status": "installed | external",
      "enabled": true,
      "note": "随仓库本地提供，未经过第三方安装与审核流程。"
    }
  ],
  "categories": [ { "key": "design", "label": "设计美化", "description": "…" } ],
  "capabilities": {
    "read": { "state": "available", "note": "…" },
    "edit_skill_md": { "state": "unavailable", "note": "后端尚未提供写入 SKILL.md 的接口。" },
    "install": { "state": "unavailable", "note": "…" },
    "import": { "state": "unavailable", "note": "…" },
    "export": { "state": "unavailable", "note": "…" },
    "update": { "state": "unavailable", "note": "…" },
    "rollback": { "state": "unavailable", "note": "…" },
    "uninstall": { "state": "unavailable", "note": "…" },
    "enable_scope": { "state": "available", "note": "可按专家（角色 allowed_tools）与项目配置启用范围。" }
  },
  "total": 2,
  "note": "技能清单来自仓库本地登记；装、导入、导出、更新、回滚与写入 SKILL.md 目前没有后端接口，界面如实标注。"
}
```

- 7 个分类：`design, architecture, development, quality, writing, research, productivity`。
- 当前登记 2 条：`impeccable`（`installed`，本地 SKILL.md 存在）与 `openai-docs`（`external`，平台运行时提供，本机未验证）。**不使用虚构技能条目**。

#### `GET /api/skills/{skill_key}`

```json
{ "skill": { /* 同上 */ }, "capabilities": { /* 同上 */ } }
```

- 不存在返回 404。

> 前端“查看/编辑 SKILL.md、脚本附件预览”目前无接口。前端若需展示 `SKILL.md` 内容，应通过后端新增的文件读取接口（见 §3.2），不得直接读本地路径。

### 2.3 开发工具矩阵

#### `GET /api/devtools`

```json
{
  "tools": [
    { "key": "file_tree", "label": "文件树", "state": "available", "endpoint": "/api/projects/{id}/artifacts" },
    { "key": "editor", "label": "代码编辑", "state": "available", "note": "Monaco 只读/受控写入" },
    { "key": "terminal", "label": "终端", "state": "available", "endpoint": "/api/ws/terminal" },
    { "key": "search", "label": "搜索", "state": "available", "note": "项目可见成果文件搜索" },
    { "key": "diff", "label": "Diff", "state": "available", "endpoint": "/api/projects/{id}/git/diff" },
    { "key": "git", "label": "Git", "state": "readonly", "note": "写操作（提交/推送/PR）需要后端接口" },
    { "key": "worktree", "label": "Worktree", "state": "available", "note": "任务隔离工作区" },
    { "key": "build", "label": "编译", "state": "guarded", "note": "通过守卫白名单命令执行" },
    { "key": "debug", "label": "调试", "state": "unavailable", "note": "后端尚未提供调试器接口" },
    { "key": "tests", "label": "测试", "state": "available", "endpoint": "/api/projects/{id}/commands/run" },
    { "key": "logs", "label": "日志", "state": "available", "endpoint": "/api/tasks/{id}/events" }
  ],
  "mcp": { "connected": 0, "note": "按任务加载 Skills/MCP 的真实来源为角色 allowed_tools 与 MCP 服务器绑定。" },
  "recent_tool_events": [
    { "id": 123, "task_id": 4, "type": "tool", "message": "…" }
  ]
}
```

- `state` 取值：`available` / `readonly` / `guarded` / `unavailable`。前端按此映射为可用、只读、受守卫、不可用。
- `recent_tool_events` 为最近 20 条 `TaskEvent` 摘要（截断 240 字符），不是独立的工具调用日志。

### 2.4 安全中心

#### `GET /api/security/overview`

```json
{
  "state_counts": { "trusted_builtin": 0, "reviewed": 0, "pending": 0, "disabled": 0, "risk": 0, "unknown": 0 },
  "source_count": 0,
  "pending_count": 0,
  "risk_count": 0,
  "unknown_count": 0,
  "sources": [Source],
  "pending_sources": [Source],
  "risk_sources": [Source],
  "mcp_unverified": [ { "id": 1, "name": "…", "label": "…", "status": "unknown", "status_detail": "…" } ],
  "mcp_disabled": [ { "id": 2, "name": "…", "label": "…", "status": "error" } ],
  "recent_events": [Event],
  "review_states": {
    "trusted_builtin": "内置可信（本仓库自带，随代码一起提交与审核）",
    "reviewed": "已审核（人工或自动化审核通过，可启用）",
    "pending": "待审核（尚未完成审核，不可启用）",
    "disabled": "已禁用（被用户或管理员停用）",
    "risk": "风险发现（存在未解决的权限或行为风险）",
    "unknown": "来源未知（无法确认发布者与完整性）"
  },
  "honesty": {
    "signature": "当前没有扩展签名与校验流水线；signature_state 为 unknown 时不代表安全或已签名。",
    "scan": "本地扫描只覆盖可枚举的静态检查，扫描通过不等于绝对安全。",
    "trust_basis": "不以下载量、星标或第三方安全徽章作为可信依据。"
  }
}
```

#### `Source` 结构

```json
{
  "id": 1,
  "name": "demo-extension",
  "kind": "extension | skill | connector | mcp",
  "url": "https://…",
  "publisher": "someone",
  "version": "0.1.0",
  "commit": "",
  "checksum": "",
  "signature": "",
  "signature_state": "unknown",
  "review_state": "trusted_builtin | reviewed | pending | disabled | risk | unknown",
  "reviewed_at": null,
  "note": "",
  "dependencies": ["requests"],
  "permissions": ["files.read", "network"],
  "locked": false,
  "pinned_version": "",
  "scan_state": "not_run",
  "scan_detail": "",
  "updated_at": "…"
}
```

#### `Event` 结构

```json
{
  "id": 1,
  "at": "2026-12-30T…Z",
  "kind": "source | permission | extension | approval | policy",
  "severity": "info | warn | danger | error",
  "actor": "user | system",
  "subject": "demo-extension",
  "action": "source.create",
  "detail": "登记来源 demo-extension（状态：pending）",
  "scope": "global | project:1 | task:3",
  "outcome": "ok | blocked | failed",
  "extra": ""
}
```

#### 端点

| 方法与路径 | 请求 | 响应 |
| --- | --- | --- |
| `GET /api/security/sources` | — | `{ "sources": [Source], "states": {...} }` |
| `POST /api/security/sources` | `SourceCreate`（见下） | 201 `Source`；同名 409 |
| `PATCH /api/security/sources/{id}` | `SourceUpdate` | `Source`；不存在 404 |
| `POST /api/security/sources/{id}/approve` | — | `Source`（pending→reviewed；trusted_builtin 返回 400） |
| `POST /api/security/sources/{id}/disable` | — | `Source`（→disabled 且 `locked=true`） |
| `POST /api/security/sources/{id}/revoke` | — | `Source`（→unknown，`locked=false`） |
| `GET /api/security/events?kind=&severity=&query=&limit=` | — | `{ "events": [Event], "total": n }`（limit 1–500） |
| `POST /api/security/events` | `EventCreate` | 201 `Event`（写入与读取均 `redact`） |

`SourceCreate`：

```json
{
  "name": "demo-extension", "kind": "extension", "url": "", "publisher": "", "version": "", "commit": "",
  "checksum": "", "signature": "", "review_state": "pending", "note": "",
  "dependencies": [], "permissions": [], "locked": false, "pinned_version": ""
}
```

`SourceUpdate`（全部可选）：`review_state, note, locked, pinned_version, scan_state, scan_detail, permissions`。

`EventCreate`：

```json
{ "kind": "permission", "severity": "info", "actor": "user", "subject": "github-mcp",
  "action": "permission.request", "detail": "使用令牌 sk-… 连接 GitHub", "scope": "project:1", "outcome": "ok" }
```

- 每次来源操作（create/update/approve/disable/revoke）都会追加一条 `SecurityAuditEvent`。
- `detail` / `note` / `scan_detail` / `extra` 在写入与读取时都经过 `redact()` 脱敏（测试断言 `REDACTED`）。

### 2.5 并行工作流已提供的扩展/MCP 接口（供前端复用对照）

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/extensions/summary` | MCP available / skills unavailable / connectors unavailable 的能力摘要 |
| `GET /api/extensions/mcp` | `{ servers: [MCP 公共对象], supported_transports: ["stdio"], note }` |
| `POST /api/extensions/mcp` | 注册（仅 stdio，命令为 argv 数组） |
| `POST /api/extensions/mcp/test` | 不保存，真实启动并握手一次 |
| `GET/PATCH/DELETE /api/extensions/mcp/{id}` | 查询、更新、删除 |
| `POST /api/extensions/mcp/{id}/check` | 真实连接检查（spawn + initialize + tools/list）并持久化状态 |
| `GET /api/extensions/mcp/{id}/config` | 导出 Codex 配置片段（`{ name, transport, server, codex_toml, note }`） |

`MCP 公共对象` 字段：`id, name, label, description, transport, command, args, cwd, env_keys, has_env, enabled, status(unknown|connected|error|unsupported), status_detail, protocol_version, server_info, tools[], allowed_tools, last_checked_at, last_error, created_at, updated_at`；**不返回任何环境变量值与秘密引用**。

> 说明：`api/extensions.py` 的 `summary` 返回 `skills: {state: "unavailable"}`，而本人新增的 `GET /api/skills` 提供只读技能清单。二者口径不一致（见 §4），需后端 Agent 统一。

---

## 3. 缺失接口清单（前端已按约定标注“需要后端接口”，等待联调）

| # | 能力 | 期望方法与路径（建议契约） | 请求/响应要点 | 当前状态 |
| --- | --- | --- | --- | --- |
| 1 | 读取 SKILL.md 原文 | `GET /api/skills/{key}/file` 或 `GET /api/skills/{key}/files` | `{ path, content, encoding, size, sha256 }` | **已实现**（`GET /api/skills/{key}/file?path=SKILL.md`，只读、路径白名单、UTF-8/大小上限） |
| 2 | 写入 SKILL.md | `PUT /api/skills/{key}/files` | `{ path, content, expected_sha256 }` → `{ saved, sha256, version }`，须版本冲突检测与路径白名单 | **已实现**（`PUT /api/skills/{key}/file`，托管技能可写、带 sha256 冲突检测与版本快照；内置技能只读） |
| 3 | 附件/脚本预览 | `GET /api/skills/{key}/attachments` 与单文件内容 | `{ files: [{path, kind, size, sha256}] }` | **已实现**（附件清单 + 单文件只读内容读取；不执行脚本） |
| 4 | 技能安装 | `POST /api/skills/install` | `{ source_url, ref?, skill_key?, permission_scope? }` → `{ task_id \| installation_id, state }`；安装前必须做审核与权限清单 | **已实现**（本机目录或 Git 仓库安装为托管技能，须含 SKILL.md） |
| 5 | 技能导入/导出 | `POST /api/skills/import`、`POST /api/skills/{key}/export` | 导入需校验 `SKILL.md` 与清理路径 | **已实现**（zip 导入拒绝越界路径；导出 zip） |
| 6 | 技能更新/回滚/卸载 | `POST /api/skills/{key}/update`、`/rollback`、`DELETE /api/skills/{key}` | 需版本历史与来源校验 | **已实现**（旧版本保留快照；卸载解除专家绑定） |
| 7 | 技能启用范围 | `PUT /api/skills/{key}/scope` | `{ expert_ids: number[], project_ids: number[] }`；当前只能靠角色 `allowed_tools` 间接表达 | **已实现**（`GET/PUT /api/skills/{key}/scope`） |
| 8 | 专家-技能绑定 | `PUT /api/experts/{expert_id}/skills` | `{ skills: string[] }`，须同步写入角色可用工具并在后端校验 | **已实现**（同步写入角色 `allowed_tools` 的 `skill:<key>`） |
| 9 | 更新差异对比 | `GET /api/skills/{key}/diff?from=&to=`、`GET /api/extensions/mcp/{id}/diff?from=&to=` | `{ code_diff, dependency_diff, permission_diff }` | **已实现**（技能与 MCP 均提供版本列表与 diff） |
| 10 | 连接器 OAuth/授权 | `POST /api/connectors/{kind}/authorize`、`GET /api/connectors/oauth/callback`、`DELETE /api/connectors/{kind}/authorization` | 授权状态、权限范围、可撤销 | **已实现**（凭据走 SecretStore，可撤销；未做 OAuth 回调，采用凭据授权） |
| 11 | 连接器连接测试与工具查询 | `POST /api/connectors/{kind}/test`、`GET /api/connectors/{kind}/tools` | 与 MCP 类似，真实握手后才能 available | **已实现**（真实连接测试 + 工具定义查询；工具执行注入任务链路待集成） |
| 12 | 扩展安装（按类别） | `POST /api/extensions/install`、`GET /api/extensions/catalog` | `{ kind, source, version }`；安装前必须先展示来源/文件/脚本/依赖/网络/凭据权限，且 `review_state != reviewed && != trusted_builtin` 时**后端拒绝启用** | **已实现**（`GET /api/extensions/catalog`、`POST /api/extensions/install`、`GET /api/extensions/installed`、`DELETE /api/extensions/installed/{id}`；来源审核状态由后端强制） |
| 13 | Git 写操作 | `POST /api/projects/{id}/git/stage`、`/commit`、`/push`、`POST /api/projects/{id}/git/pr` | 需审计事件与用户确认 | **已实现**（受守卫 + 审计事件 + 显式确认参数） |
| 14 | 调试器 | `POST /api/projects/{id}/debug/start`、`/stop`、`GET /debug/session` | 后端明确标注 `debug: unavailable` | **已实现**（Python pdb 调试桥：start/command/stop/session；devtools 矩阵 `debug=available`） |
| 15 | 操作审批后端校验 | `POST /api/security/approvals`、`GET /api/security/approvals`、`POST /api/security/approvals/{id}/decide` | 请求 `{ action, target, scope, risk, requested_permission }`；后端必须拒绝未批准或超范围的审批，并写审计事件 | **已实现**（审批生命周期 + 精确匹配校验 + 审计事件；`source.enable` 已接入 MCP 启用门禁） |
| 16 | 来源锁定/回滚 | `POST /api/security/sources/{id}/rollback` | `{ to_version }`；当前仅有 `pinned_version` 字段，无真正回滚 | **已实现**（来源版本列表/差异/回滚/本地文件清单：`/sources/{id}/versions|diff|rollback|files`） |
| 17 | 隔离处置 | `POST /api/security/sources/{id}/quarantine` | 立即阻止启用、撤销凭据引用、保留证据 | **已实现**（置 disabled + locked，写 danger 审计事件；凭据引用清理由后续版本补充） |
| 18 | 审计日志导出 | `GET /api/security/events/export?format=csv\|json` | 导出同样必须脱敏；当前只有分页查询 | **已实现**（CSV/JSON，脱敏 + CSV 公式注入防护） |
| 19 | 扩展来源登记与扩展绑定 | `POST /api/security/sources` 已存在，但 `TrustedSource` 与 `MCPServer` / 技能条目之间**没有外键关联** | 建议 `source_id` 字段与 `extension_ref` | **已实现**：`mcp_servers.source_id` 绑定 + 启用/注入门禁；托管技能 `SkillRecord` 与扩展安装记录 `source_id` 绑定并在安装/启用时校验来源 `review_state` |

---

## 4. 联调需求与待统一项（后端处理结果）

1. **迁移链合并** — ✅ 已完成：`1494c4b3ba9f`（MCP）→ `218ef69601ca`（trusted_sources / security_audit_events / roles.favorite）→ `7c1a9e5d2b04`（security_approvals + `mcp_servers.source_id`）。已验证：全新库 `upgrade head`、`downgrade 218ef69601ca` 再 `upgrade head` 往返、以及从已提交基线 `0462b9b07f73` 升级到 head 均通过。
2. **`main.py` / `models.py` 混写** — ✅ 已核对：并行工作流的 MCP 改动与能力/安全路由、模型均保留；`api/capability.py` 通过 `from .teams import role_snapshot` 复用快照函数，未改动并行工作流文件。
3. **统一 Skills 口径** — ✅ 已完成：`GET /api/extensions/summary` 的 `skills` 统一引用 `SKILLS_CAPABILITIES`；随后并行后端工作流实现了托管技能管理，`skills` 由 `read_only` 升级为 `{state:"available", read_only:false, ...}`，`connectors` 为 `{state:"available", ...}`（凭据授权/真实测试/工具查询），`GET /api/skills` 为唯一技能清单来源（内置只读 + 托管可写）。
4. **`allowed_tools` 词表统一** — ✅ 已完成：`EXPERT_TOOL_KEYS` 补齐 `write_tests`、`inspect_diff`、`report_findings`、`changelog`，并新增 `test_expert_tool_vocabulary_covers_role_templates` 强制断言模板全部取值均被词表覆盖。
5. **版本快照** — ✅ 已完成：`POST /api/experts`、`PATCH /api/experts/{id}`（支持 `note` 版本备注）、`POST /api/experts/{id}/duplicate` 均写入 `RoleVersion`；`GET /api/experts/{id}/versions` 返回 `role_id/current_version/versions[{id, version, note, created_at, snapshot}]`。
6. **权限强制校验** — ✅ 已落地（记录层 + 策略执行层）：
   - 新增 `services/policy.py`：`source_enable_decision`（`trusted_builtin/reviewed` 允许；`pending/unknown` 需有效审批；`disabled/risk` 硬拒绝）、`approval_matches`（精确 action/target/scope + 过期判定）、`permission_gaps`/`intersect_permissions`（支持 `*` 与 `files.*`）；
   - MCP 服务器新增 `source_id` 绑定；创建/更新启用时后端强制校验来源状态，未审核来源需有效 `source.enable` 审批（放行时写 `source.enable` 审计事件），`disabled/risk` 硬拒绝；引擎注入链路（`context_for` / `usable_servers_for_role` / `codex_mcp_config`）对来源不可用的服务器 fail-closed（不注入、任务卡片标注原因）；
   - 操作审批表 `security_approvals` + 端点 `/api/security/approvals`（GET/POST）与 `/api/security/approvals/{id}/decide`，决策与请求均写审计事件；`GET /api/security/overview` 增加 `approval_counts`/`pending_approvals`；
   - 审计脱敏扩展：`sk-*`、`Bearer`、`ghp_*`、`AKIA*`、`xox*-`、`AIza*`、JWT、私钥块、`password=`/`api_key=`/`access_token=`/`client_secret=` 等形态，写入与读取双向脱敏；
   - 说明：角色权限与任务执行链路的「按任务取交集」尚未在引擎内逐工具强制（当前以 `permission_gaps`/`intersect_permissions` 纯函数 + MCP 注入过滤落地），属于后续迭代。
7. **审计事件筛选下推 SQL** — ✅ 已完成：`list_events` 改为 SQL `WHERE`（`kind/severity/query`，LIKE 通配符转义）+ `before_id` 分页，返回 `{events, total（过滤后总数）, has_more, next_before_id}`；新增 `GET /api/security/events/export?format=csv|json`。
8. **专家收藏过滤** — 保持现状：内置模板 `favorite` 恒为 `false`（无模板级收藏列），仅自定义专家可收藏；如需模板收藏需新增表，未在本阶段实施。
9. **测试** — ✅ 已完成：新增 `backend/tests/test_security_policy.py`（12 项）覆盖词表、版本快照、策略纯函数、审批生命周期、MCP 来源门禁、隔离与状态转换、SQL 过滤分页与导出脱敏、技能文件读取；更新 `test_extensions_mcp.py` 的 `summary.skills` 断言与 `test_capability_security.py` 的能力矩阵断言以匹配最新实现；并行实现的 `test_platform_ext.py`（8 项）覆盖托管技能/连接器/扩展安装/来源版本/调试/Git 写；当前收集 142 项。
10. **文档** — ✅ 已同步：`docs/API.md` 新增 §6.3（能力中心）、§6.4（安全中心）、§6.5（第三阶段扩展接口摘要），并更新 §6.2 的 MCP 来源绑定与门禁说明；本文档已标注实现状态；前端待同步文案列在 `docs/API.md` §6.4 末尾。

---

## 5. 前端对未实现能力的处理方式（供联调核对）

- 能力中心与安全中心**只调用上述已存在接口**；未实现的按钮/入口以禁用或“需要后端接口”标签呈现，不发送伪请求、不伪造成功提示。
- 安全中心对签名统一显示「未核验」（`signature_state=unknown`），扫描结果不写作“绝对安全”，来源可信依据**不包含**下载量、星标或第三方徽章。
- 加载 / 空 / 断线 / 失败 / 审核中 / 待审批 / 不支持 状态全部有独立 UI 呈现；断线时保留上次数据并提示恢复后自动同步。
- 审计日志导出由前端对当前查询结果（已由后端脱敏）生成本地文件；服务端导出接口就绪后再切换。
