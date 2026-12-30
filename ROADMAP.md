# QuotaForge 开发路线图与真实验证记录

> 2026-12-30 更新见 [Windows 验收记录](docs/WINDOWS-ACCEPTANCE.md)。下文早期里程碑的完成情况以该记录为准。

更新时间：2026-12-29

## 里程碑状态

### M0 工程框架、数据库、本地启动与 Mock Provider — ✅ 完成

- [x] 模块化单体 FastAPI 后端、`QF_*` 环境变量配置、默认仅监听 `127.0.0.1:8765`
- [x] SQLite + SQLAlchemy 2.0 异步 ORM + Alembic 初始迁移（应用启动自动 `upgrade head`）
- [x] 统一响应/错误模型、中文错误信息、CORS 限制本地来源
- [x] Mock Provider（6 个模拟模型、模拟额度账号、明确「模拟」标识、场景注入）
- [x] WebSocket 事件总线 + REST 事件查询
- [x] 真实服务端到端冒烟脚本 `scripts/e2e_smoke.py`
- 验证：`pytest` 冒烟测试通过；`scripts/e2e_smoke.py` 启动真实 uvicorn 与真实 WebSocket 客户端跑通完整流程

### M1 平台、账号、模型、角色管理及内置提示词 — ✅ 完成

- [x] Provider / Account / Model 三层模型与 CRUD；多账号隔离绑定
- [x] 凭据仅存 keyring / 加密 vault；API 永不回显
- [x] 6 个内置角色模板（技术总监、美术总监、开发、测试、审计、文档与发布），真实系统提示词
- [x] 角色绑定（平台+账号+模型 三者齐全校验）、预算、并发、工具与权限字段
- [x] 角色编辑 / 复制 / 版本历史 / 版本恢复 / 自定义角色
- [x] 团队创建时按模型能力自动绑定
- 验证：`tests/test_security_api.py`（版本化、复制、恢复、绑定校验）、`tests/test_smoke.py`

### M2 Codex 与 WorkBuddy 官方接入、事件流、任务取消及真实用量记录 — ✅ 代码完成 / ⚠️ 真实账号未验证

> 第二阶段更新：Codex 主路径改为官方 App Server JSON-RPC（`account/rateLimits/read` + `account/rateLimits/updated` 推送、`model/list`、`thread/start`+`turn/start`、`turn/interrupt`、`thread/resume`，审批默认 `decline`），旧版 `codex exec --json` 自动回退；WorkBuddy 解析 CLI 上报的 `sessionCost` 会话积分与 `result` 用量，登录探测未登录返回 `auth_expired`。

- [x] `ProviderAdapter` 8 个统一方法与能力矩阵
- [x] Codex 适配器：`codex exec --json --sandbox workspace-write`、`codex exec resume <session>`、`login status`、ChatGPT 登录与 API Key 两种认证分离、token 用量来自 `turn.completed`、会话恢复、取消（进程树终止）
- [x] WorkBuddy / CodeBuddy 适配器：`codebuddy -p --output-format stream-json --permission-mode auto`、`-r <session-id>` 恢复、result 事件用量
- [x] OpenAI-compatible 适配器：`/models` 发现、连接检查、SSE 流式 `/chat/completions`、401/429/5xx 映射、费用估算
- [x] 取消/暂停通过进程注册表与 asyncio 取消；Mock 取消标记与恢复检查点
- [x] 用量记录表（来源、是否估算、unit、credits、cost_usd、tokens）
- ⚠️ **真实接入验证状态**：当前开发环境未安装 `codex` / `codebuddy` CLI，也未配置真实第三方 API Key。两个 CLI 适配器依据官方文档实现，连接检查在 CLI 缺失时如实返回 `unavailable`；OpenAI-compatible 已对本地真实 HTTP stub 完整验证（流式、用量、鉴权失败）。**首次真实使用前必须在目标机器上完成连接检查与一次小任务验证。**
- 验证：`tests/test_integrations.py`（stub HTTP 真实调用 + CLI 诚实降级）

### M3 DAG 调度、任务持久化、人工审批、Git Worktree 隔离 — ✅ 完成

- [x] 自然语言需求 → 规则 DAG 计划 / LLM 规划（带严格校验与回退）
- [x] 计划草案任务编辑、追加、删除、确认、驳回
- [x] 12 个任务状态、条件边、依赖、有限重试、预算、优先级
- [x] 普通程序 asyncio 调度器（无 LLM 轮询）、全局/账号/角色并发、路径冲突串行化
- [x] 任务级 Git Worktree + `qf/task-<id>` 分支 + 基准提交；`.git/info/exclude` 隔离
- [x] 审批后 `--no-ff` 合并；脏工作区拒绝；冲突中止并保留现场；无远程推送
- [x] 暂停/恢复/取消/重试/驳回/重新合并
- [x] 进程内崩溃与重启恢复（`recovery` 事件、会话恢复、工作区与事件保留）
- 验证：`tests/test_e2e_flow.py`、`tests/test_engine_control.py`、`tests/test_failure_scenarios.py`

### M4 美术及代码成果交付、自动测试、审计返工及用量统计 — ✅ 完成

- [x] 允许路径校验与越权回退、交付物存在性检查、真实验证命令执行（`py_compile` 等）
- [x] 独立审计（reviewer 角色、独立提示词、JSON 结论）、按严重程度返工、重试上限
- [x] 成果记录（路径、sha256、大小、版本、类型）与内容读取（SVG/文本/代码预览、安全响应头）
- [x] 用量按平台/账号/角色/项目/模型聚合；手动补录；未知余额不显示 0
- [x] 额度不足/预算耗尽暂停；授权过期阻塞；账号状态检查
- 验证：`tests/test_e2e_flow.py`（SVG/代码/文档真实落盘 + 合并）、`test_failure_scenarios.py`（测试失败返工、审计驳回返工、额度不足恢复、授权过期恢复、预算拦截）、`test_usage_*` 单元测试

### M5 完整 UI 优化、安全加固、自动化测试与发布文档 — 后端 ✅ / 前端由独立工作流负责

- [x] 安全加固（凭据、命令守卫、路径穿越、脱敏、安全合并、CSP sandbox、nosniff）
- [x] pytest 单元 + 集成 + 端到端全部通过（M0–M5 基线 57 项；第二阶段新增额度模型/服务/工作台扩展后收集约 105 项；MCP 扩展中心 10 项 + 能力/安全 7 项 + 安全策略/审批/导出/技能文件 12 项 + 平台扩展 8 项，当前收集 142 项）
- [x] 真实 uvicorn + WebSocket 端到端冒烟通过
- [x] README / ARCHITECTURE / SECURITY / ROADMAP / 中文部署说明 / API 契约 / 示例配置 / MIT LICENSE
- [x] GitHub Actions CI（后端测试矩阵 + 前端构建/测试）
- [ ] 前端工作台（React + TypeScript + Vite + Tailwind 的九大页面、深浅主题、中英文）— **由独立前端工作流实现**；后端已提供完整 REST/WS 契约与 `frontend/dist` 静态托管
- [ ] 真实 Codex / WorkBuddy 账号实测（待具备 CLI 与授权账号的环境）
- [ ] 远程 GitHub 推送（由用户确认后执行）

### M6（第二阶段）统一额度中心、真实额度同步、预算与合法重分配 — ✅ 后端完成 / ⚠️ 真实账号未验证

- [x] 统一额度模型 `QuotaBlock`/`QuotaSnapshot`（`percent_window` / `credits` / `tokens` / `money`），未知保持 `null`，Mock 显式 `simulated`
- [x] Codex 官方额度：App Server `account/rateLimits/read`、`account/rateLimits/updated` 稀疏推送深合并并落库广播、5 小时/周窗口与重置时间、点数与重置权益，套餐以官方 `planType` 为准不硬编码
- [x] WorkBuddy 积分：解析 `_meta.codebuddy.ai/sessionCost` 会话积分；余额无官方接口 → 未知 + 手动补录（`PUT /api/accounts/{id}/quota/blocks`）
- [x] 同步触发点：启动、任务/审计结束、App Server 推送、手动刷新（`POST /api/quota/sync`、`POST /api/accounts/{id}/quota/sync`）；不做高频轮询
- [x] 调度与预算：按 `account_priority` 评分；账号/任务预算耗尽暂停（`quota_exceeded`）；超预算须用户批准（`POST /api/tasks/{id}/budget-overrun`，`scope=task|account` 区分任务/账号预算，账号预算只能由 `scope=account` 解除）
- [x] 合法重新分配：`GET /api/tasks/{id}/reassign-candidates` + `POST /api/tasks/{id}/reassign`，仅同平台、目标账号可用且未耗尽，拒绝跨平台
- [x] 低额度/即将到期提醒：`quota_alert`（同一状态只推一次）；`quota_update` 同步事件
- [x] 额度中心 API：`GET /api/quota/center|filters|detail|snapshots`、`GET /api/quota/blocks`；额度中心/四区工作台/扩展/交付前端页面与终端 WS、Git 历史只读接口
- [x] 测试：额度模型纯函数、额度服务同步/快照/重分配/超预算审批、额度 WS 事件、工作台扩展端点
- 验证：`tests/test_quota_model.py`、`tests/test_quota_service.py`、`tests/test_workbench_ext.py` 等通过；真实 Codex / WorkBuddy 账号本机未登录/未安装 CLI，未做真实验证

### M6.1 扩展中心：MCP 服务器注册与真实握手 — ✅ 后端完成

- [x] `/api/extensions/summary|mcp|mcp/test|mcp/{id}|mcp/{id}/check|mcp/{id}/config`；`mcp_update` WS 事件
- [x] 真实 stdio JSON-RPC 握手（`initialize` → `notifications/initialized` → `tools/list`），失败如实报错并清空工具列表；注册状态初始 `unknown`，不乐观标记
- [x] 密钥类 env（TOKEN/KEY/SECRET/PASSWORD/CREDENTIAL/AUTH）写入加密存储，接口只回 `env_keys`；公开配置只给 `codex_toml` 与变量名
- [x] 角色 `allowed_tools` 的 `mcp:<server>[:<tool|prefix*>]` 绑定；仅 `enabled` + `connected` 注入任务卡片与 Codex `config.mcp_servers.<name>`
- [x] `skills` / `connectors` 如实标记能力：`skills` 为 `read_only`（只读清单/SKILL.md 可用，安装/更新不可用），`connectors` 为 `unavailable`，不伪造
- 验证：`tests/test_extensions_mcp.py`（10 项：真实握手、配置变更重置、密钥不外显、失败/超时、角色过滤、提示注入、预算 scope）通过

### M6.2 能力中心与安全中心（后端统一实现） — ✅ 后端完成

- [x] 能力中心：专家分类 12 个（无模板分类如实标注）、专家 CRUD/复制/收藏/版本快照、`allowed_tools` 词表与 `ROLE_TEMPLATES` 全覆盖、Skills 只读清单 + 本机实时探测 + `SKILL.md`/附件只读读取、开发工具真实能力矩阵
- [x] 安全中心：可信来源生命周期（登记/更新/审核/停用/撤销/隔离）、SQL 过滤与 `before_id` 分页的审计日志、CSV/JSON 脱敏导出、操作审批（`/api/security/approvals` + `/decide`）、来源启用门禁（`pending/unknown` 需审批，`disabled/risk` 硬拒绝）、MCP `source_id` 绑定与注入链路 fail-closed、审计脱敏扩展（xox/AIza/JWT/私钥/`password=` 等）
- [x] 迁移：`7c1a9e5d2b04`（`security_approvals` + `mcp_servers.source_id`），已验证全新库、回退往返与既有基线库升级
- 验证：`tests/test_security_policy.py`（12 项）、`tests/test_capability_security.py`（7 项）、`tests/test_extensions_mcp.py`（10 项）通过；真实 Codex/WorkBuddy 调用仍未验证
- 并行后端工作流已实现剩余接口（`tests/test_platform_ext.py` 8 项）：托管技能安装/导入/导出/更新/回滚/卸载/写入/版本 diff/启用范围/专家绑定、连接器凭据授权与真实测试、扩展目录与按来源门禁安装、来源版本/diff/回滚/文件清单、MCP 配置版本与 diff、受守卫 Git 写操作、Python pdb 调试桥
- 仍未实现（后续）：连接器工具执行注入任务链路、任务执行链路逐工具权限交集强制、来源签名校验流水线

## 后续计划（M6+ 候选）

| 方向 | 说明 |
| --- | --- |
| 真实平台验证 | 在安装了 `@openai/codex` / `@tencent-ai/codebuddy-code` 的环境完成登录、连接检查、单任务、取消、恢复全流程并记录结果 |
| 验证命令 OS 级沙箱 | Windows Job Object / Linux cgroup 或容器化 runner 的可选适配 |
| 图像生成工具 | 美术总监在配置了图像生成能力的平台上调用正式工具产出位图资源并登记版本 |
| 多用户与鉴权 | 如需局域网共享，增加访问令牌、RBAC 与审计日志（当前仅本地单用户） |
| 更多适配器 | 其他提供官方 CLI/SDK 的平台按同一 `ProviderAdapter` 接入，能力如实声明 |
| 计划与审计增强 | 架构师模型规划的结构化输出校验细化、审计问题行级定位、自动修复建议跟踪 |
| 发布候选 | 打包脚本、版本迁移说明、桌面壳（由前端/桌面工作流推进） |
