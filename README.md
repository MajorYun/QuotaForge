# QuotaForge

> [Windows V1 安装、桌面 Dot 授权与回滚](./docs/V1.md)。桌面客户端运行 "quotaforge-backend.exe --dot projects"。下文涉及 Python 的操作仅适用于源码环境。

> 2026-12-30 更新见 [Windows 验收记录](docs/WINDOWS-ACCEPTANCE.md)。下文早期里程碑的完成情况以该记录为准。

> 开源、本地优先、多平台、多账号、多模型的 AI 团队协作与开发调度平台。

QuotaForge 把用户**合法取得**的不同平台订阅额度、赠送积分与 API 资源统一纳入本地任务调度：为不同模型/账号配置角色，组成可复用的 AI 开发团队；用普通程序实现的 DAG 调度器驱动任务，把高价值决策交给强模型、把重复实现与测试交给性价比更高的模型，并让所有代码、美术资源、文档与构建产物最终落回用户指定的本地 Git 项目。

- **本地优先**：默认仅监听 `127.0.0.1`，数据保存在本机 SQLite，无需云服务器。
- **额度节省靠编排**：规则调度器不消耗任何模型额度；只在任务执行、审计与（可选）规划时调用模型，只传递任务卡片、diff、测试结果与失败摘要，不反复发送整仓与全量日志。
- **诚实的能力边界**：不伪造模型列表、额度或执行结果；平台不支持的能力标记为 `unavailable`；Mock 平台明确标注为「模拟」；余额未知显示为未知，绝不当成 0。
- **合规**：不复制/暴露账号令牌、不逆向私有接口、不做账号共享/自动注册/轮换规避限额；不保证固定节省比例；未经用户确认不推送远程、不覆盖未提交修改。

> 前端工作台（React + TypeScript + Vite + Tailwind）由独立的前端工作流维护；本仓库后端提供完整的 REST API、WebSocket 实时事件、OpenAPI 文档（`/docs`）以及前端构建产物托管（`frontend/dist`）。接口契约见 [docs/API.md](docs/API.md)。

---

## 当前状态（如实记录）

| 里程碑 | 范围 | 状态 | 真实验证情况 |
| --- | --- | --- | --- |
| M0 | 工程框架、SQLite + SQLAlchemy + Alembic、基础 API、本地启动、Mock Provider | ✅ 完成 | pytest 含迁移、种子；真实 uvicorn 启动冒烟通过 |
| M1 | Provider / Account / Model / Team / Role 管理、6 个内置角色提示词、版本化 | ✅ 完成 | API 与集成测试覆盖绑定校验、复制、版本回滚 |
| M2 | Codex App Server / CLI、WorkBuddy CLI、OpenAI-compatible 适配器、事件流、取消、用量记录 | ✅ 代码完成 / ⚠️ 真实 CLI 未验证 | OpenAI-compatible 已对本地真实 HTTP stub 验证（含流式 SSE、用量、401）；**本机未安装 `codex` / `codebuddy` CLI，Codex App Server 与 WorkBuddy 适配器仅按官方文档/schema 实现，未做真实账号调用验证** |
| M3 | DAG 调度、任务持久化、人工审批、Git Worktree 隔离、重启恢复 | ✅ 完成 | 并行执行、路径冲突拦截、审阅合并、冲突/脏工作区保护、模拟崩溃恢复均有自动化测试 |
| M4 | 成果交付、自动测试、审计返工、用量统计 | ✅ 完成 | 端到端流程 + 失败/返工/额度不足/授权过期场景测试通过 |
| M5 | 安全加固、自动化测试、部署文档、CI | ✅ 后端完成 | 凭据不落库/不落 Git/不进日志测试通过；真实服务 + WebSocket 端到端冒烟通过；GitHub Actions 见 `.github/workflows/ci.yml` |
| M6（第二阶段） | 统一额度中心、Codex 官方额度（App Server 窗口/推送）、WorkBuddy 积分解析、预算与合法同平台重分配、额度告警、四区工作台/终端/额度中心前端 | ✅ 后端完成；前端由独立工作流完成 | 统一额度块/快照、稀疏推送合并、预算暂停与超预算审批、重分配拒绝跨平台、`quota_update`/`quota_alert` 事件、额度中心/筛选/明细/快照端点均有测试；**真实 Codex / WorkBuddy 账号仍未在本机验证** |

**自动化验证结果（本机 Windows 11 / Python 3.13.14 / Git 2.55.0）**

- 后端测试：`cd backend && python -m pytest -q` → 以实际运行为准（当前收集 142 项：原 57 项 + 第二阶段额度/工作台扩展 48 项 + MCP 扩展中心 10 项 + 能力/安全 7 项 + 安全策略/审批/导出/技能文件 12 项 + 平台扩展（托管技能/连接器/扩展安装/调试/Git 写）8 项）
- 真实服务端到端冒烟：`python scripts/e2e_smoke.py` → 启动真实 `uvicorn`、真实 WebSocket 客户端收到 131 条消息、5 个任务全部完成审计并合入本地项目、主工作区干净、未配置远程 → **PASS**
- 真实平台调用：**未验证**（环境未安装 `codex` / `codebuddy` CLI，也未配置真实第三方 API Key）。接入步骤见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)，连接检查会在「平台与账号」返回真实状态。

---

## 功能一览

- **平台与账号**：`Provider → Account → Model` 三层模型。内置 Mock、OpenAI Codex、WorkBuddy/CodeBuddy、OpenAI-compatible 四类适配器；支持同一平台配置多个账号（如多个 ChatGPT 账号），各自隔离绑定、状态与用量。
- **AI 团队与角色**：内置技术总监 / 美术总监 / 开发工程师 / 测试工程师 / 代码审计员 / 文档与发布工程师六个可编辑、可复制、可版本化（含历史快照与恢复）的角色模板；提示词会真实作为系统提示词发送给执行角色。
- **任务编排**：自然语言需求 → 技术总监生成结构化 DAG 计划（支持 OpenAI-compatible 模型规划，失败回退确定性规则规划）→ 用户确认 → 并行执行 → 真实命令验证 → 独立审计 → 有限返工 → 用户验收 → 合并。任务状态：`draft` 待规划、`pending` 待执行、`running` 运行中、`auditing` 待审计、`awaiting_approval` 待审批、`rework` 返工中、`quota_exceeded` 额度不足、`blocked` 阻塞（授权过期等）、`paused` 已暂停、`done` 已完成、`failed` 失败、`cancelled` 取消。
- **额度优化与实时监督**：普通程序调度循环（无 LLM 轮询）；WebSocket 推送任务事件、状态、用量与额度同步/告警（`quota_update`、`quota_alert`）；统一额度中心（百分比窗口 / 积分 / tokens / 金额额度块 + 历史快照，Codex App Server 官方窗口与推送、WorkBuddy 会话积分解析与手动补录）；余额未知不显示为 0；Mock 与估算数据显式标记来源。
- **合规重新分配与预算保护**：账号额度耗尽时同平台其他可用账号按 `account_priority` 给出候选，经用户批准后重新分配（禁止跨平台绕过）；任务/账号预算耗尽须用户批准超预算才能继续，审批需声明 `scope`：`task` 只解除该任务预算，`account` 才解除账号预算开关。
- **扩展中心（MCP）**：`/api/extensions/*` 注册/启停 stdio MCP 服务器、真实握手（`initialize → initialized → tools/list`）列出工具、保存前试连、配置版本与差异、公开 `config.toml` 片段；密钥类 env 写入加密存储且接口只回变量名；角色 `allowed_tools` 用 `mcp:<server>[:<tool|prefix*>]` 声明绑定，只有 `enabled`、`connected` 且来源门禁通过的服务器才会在任务执行时注入（Codex 经 `config.mcp_servers.<name>` 官方字段）；扩展目录与安装按来源审核状态强制门禁；连接器支持凭据授权（SecretStore）、真实连接测试与工具查询。
- **能力中心与安全中心**：专家分类 12 个（无模板分类如实标注）、自定义专家创建/编辑/复制/收藏与版本快照；内置技能实时探测只读 + 托管技能安装/导入/导出/更新/回滚/卸载/写入 SKILL.md/版本差异/启用范围/专家绑定；开发工具真实能力矩阵；可信来源生命周期（登记/审核/停用/撤销/隔离/版本与回滚/文件清单）、SQL 过滤与 `before_id` 分页的审计日志、CSV/JSON 脱敏导出、操作审批（`/api/security/approvals`）与来源启用门禁（`pending/unknown` 需有效审批、`disabled/risk` 硬拒绝；MCP `source_id` 绑定在启用与注入链路 fail-closed）。
- **受守卫的平台扩展**：Git 写操作（stage/commit/push/PR，需显式确认并写审计日志）与 Python pdb 调试桥（start/command/stop/session）。
- **本地项目与成果**：新建 Git 仓库或导入已有本地仓库；每个可写任务使用独立 `git worktree` + 分支 `qf/task-<id>`；允许路径校验与越权回退；并行路径冲突检测；审批后 `--no-ff` 合入基准分支；冲突时中止合并并保留工作区；禁止自动 `git push`。
- **安全**：凭据写入系统安全存储（keyring）或 Fernet 加密本地 vault，数据库仅保存引用；验证命令使用参数数组（无 shell）、二进制白名单、去除密钥的环境变量、超时与进程树清理；日志/事件/错误统一脱敏。

---

### Windows WebView2 兼容性

桌面启动时仅为当前进程设置 `--disable-gpu` 以规避部分驱动崩溃。已有 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` 时保留原值，设置 `QF_ENABLE_GPU=1` 可退出此规避。此设置不会修改系统配置。

## 快速开始（Windows 优先）

前置：Python 3.11+、Git、Node.js 20+（仅构建/开发前端时需要）。

```powershell
# 在仓库根目录执行（PowerShell）
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

脚本会：检查 Python / Git → 创建 `.venv` 并安装 `backend/requirements.txt` → 如存在 `frontend/dist` 则直接托管；否则尝试构建前端；最后启动 `http://127.0.0.1:8765`（仅本机监听）并打开浏览器。

Linux / macOS：

```bash
bash scripts/start.sh
```

手动启动后端（任意平台）：

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

- API 根地址：`http://127.0.0.1:8765/api`
- Swagger 文档：`http://127.0.0.1:8765/docs`
- 未构建前端时访问 `/` 会返回后端信息；前端开发模式见 `frontend/`（Vite 代理 `/api` 到 `127.0.0.1:8765`）。

### 5 分钟体验完整闭环（Mock 模拟平台）

1. 打开工作台 → 「AI 团队」新建团队：选择默认账号「模拟账号（离线演示）」，系统自动创建并绑定 6 个角色。
2. 「项目」新建项目：填写名称与一个**空目录的绝对路径**，选择团队。
3. 进入项目 → 「生成任务计划」，输入需求（例如「实现一个待办事项模块 Todo，支持新增、完成与列表」）→ 生成 5 个任务的 DAG 草案。
4. 确认计划：技术总监任务先执行；随后「核心功能实现」（`src/`）与「视觉素材」（`assets/`）并行执行；真实执行 `python -m py_compile` 验证；审计角色独立复核；全部进入「待审批」。
5. 「实时工作台」查看每个 Agent 的会话、工具事件、测试结果与审计结论；「成果中心」预览代码 diff、文档与 SVG 素材。
6. 审批通过 → 合并到 `main` → 在本地项目目录中可以看到真实文件与合并提交。
7. 在「平台与账号」把模拟账号的场景切到 `test_fail_once` / `audit_fail_once` / `quota_exhausted` / `auth_expired` 再跑一轮，可观察自动返工、额度不足暂停与恢复、授权过期阻塞与恢复。

---

## 目录结构

```
QuotaForge/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 入口、生命周期、静态托管
│   │   ├── config.py            # QF_* 环境变量配置
│   │   ├── models.py            # SQLAlchemy ORM 模型
│   │   ├── serializers.py       # 对外序列化（不暴露凭据）
│   │   ├── schemas.py           # 请求体校验
│   │   ├── command_guard.py     # 验证命令白名单/脱敏环境/进程树清理
│   │   ├── secrets_store.py     # keyring / 加密 vault + 脱敏
│   │   ├── events.py            # 进程内事件总线（WebSocket）
│   │   ├── providers/           # 统一 ProviderAdapter 与 4 个适配器
│   │   ├── services/            # engine（调度/审计/合并）、quota_service、quota_model、git_ops、worktree、planner、prompts、usage_calc、seed、terminal
│   │   └── api/                 # providers / teams / projects / tasks / usage / quota / git_ext / terminal / ws 路由
│   ├── alembic/                 # 数据库迁移（初始 schema + quota_blocks_and_snapshots）
│   ├── tests/                   # pytest 105 项左右（单元/集成/E2E；收集数以实际运行输出为准）
│   ├── requirements.txt
│   └── pyproject.toml
├── docs/                        # API.md / DEPLOYMENT.md / FRONTEND-DESKTOP.md / BACKEND-HANDOFF / PROJECT-STATUS.md
├── scripts/                     # start.ps1 / start.sh / dev.ps1 / dev.sh / e2e_smoke.py
├── examples/                    # 示例 Provider / Account JSON
├── .github/workflows/ci.yml     # GitHub Actions（后端测试矩阵 + 前端构建/测试）
├── frontend/                    # 前端工作台（由独立前端工作流维护）
├── ARCHITECTURE.md
├── SECURITY.md
├── ROADMAP.md
├── .env.example
└── LICENSE (MIT)
```

---

## 真实平台接入（摘要）

| 平台 | 接入方式 | 登录 / 凭据 | 能力边界（如实） |
| --- | --- | --- | --- |
| Mock | 内置模拟器 | 无需凭据 | 全能力可用；所有用量与额度为模拟值（`source=simulated`，`is_estimated=true`） |
| OpenAI Codex | 官方 `codex app-server`（持久化 JSON-RPC：`account/rateLimits/read`、`account/rateLimits/updated` 推送、`model/list`、`thread/start`+`turn/start`、`turn/interrupt`、`thread/resume`；审批默认 `decline`，可选 `accept_in_workspace`）；旧版 CLI 自动回退 `codex exec --json` | ChatGPT 官方登录（`codex login`，按账号 `config.codex_home` 隔离 `CODEX_HOME`）或 API Key（仅注入子进程环境变量 `CODEX_API_KEY`） | App Server 模式下 `get_usage` 可用：读取官方五小时/周窗口、剩余百分比、重置时间、点数与重置权益，套餐以官方 `planType` 为准不硬编码；回退模式无额度查询 → `unavailable`；token 用量取自 `turn/completed`；订阅与 API 计费分开记录 |
| WorkBuddy / CodeBuddy | 官方 `codebuddy` CLI：`-p --output-format stream-json --permission-mode auto`，`-r <session-id>` 恢复；解析 `_meta.codebuddy.ai/sessionCost` 会话积分与 `result` 用量 | 官方 CLI 登录（`/login`）；未登录连接检查返回 `auth_expired` | `discover_models` 使用本机 ACP 临时会话（stdio、无提示词、不保存），来源 `cli_acp`。本地可连接不保证云端配额可用。`get_usage` 仍为 `unavailable`；会话积分来自 CLI 上报（未上报则按未知处理）；积分余额请从官方控制台查看并经 `PUT /api/accounts/{id}/quota/blocks` 手动补录；不默认跳过权限 |
| DeepSeek / OpenAI-compatible API | 可选 GET /models，POST /chat/completions（SSE） | API Key（系统凭据库或加密 vault） | 默认仅文本，显式开启受限文件工具后可开发；没有通用 shell。详见 [接入说明](docs/DEEPSEEK.md)。 |

详细配置步骤、多账号隔离说明与排错见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

---

## 测试

```bash
# 后端测试（单元 + 集成 + 端到端；当前收集 142 项）
cd backend
python -m pytest -q

# 真实服务 + WebSocket 端到端冒烟（临时数据目录，不污染本机数据）
python ../scripts/e2e_smoke.py
```

测试覆盖要点：

- **单元**：命令白名单（拒绝 `rm`/管道/`git push`/`..` 路径等 20+ 种危险命令）、脱敏环境变量、超时终止、路径归属与冲突检测、额度/用量纯函数（未知余额 ≠ 0）、Codex 额度规范化/稀疏推送合并/错误分类、调度优先级评分、DAG 环检测、LLM 计划校验、审计 JSON 解析、vault 加密与脱敏。
- **集成**：真实 HTTP stub 验证 OpenAI-compatible 的模型发现、连接检查、401 处理、SSE 流式、用量与费用；OpenAI-compatible 作为审计员 / 规划师的完整流程；安全存储、凭据不落库/不落 Git/不进日志；成果内容接口拒绝目录穿越与内部目录；角色版本化；已有仓库导入。
- **端到端**：团队/项目/计划/确认/并行执行/真实 `py_compile` 验证/审计/审批/合并/成果落盘/用量统计；`test_fail_once` 自动返工；`audit_fail_once` 审计驳回后返工；`quota_exhausted` 暂停与恢复；`auth_expired` 阻塞与恢复；模拟崩溃重启用 `recovery` 事件与会话恢复；脏工作区拒绝合并；合并冲突保护；暂停/恢复/取消；手动重试与用户驳回；额度块同步与快照、手动额度块补录、任务结束后同步、同平台重分配与拒绝跨平台、超预算审批、`quota_update`/`quota_alert` 事件、额度中心/明细/筛选/快照端点、终端 WS 协议与 Git 历史只读接口。

---

## 文档

- [ARCHITECTURE.md](ARCHITECTURE.md) — 架构、数据模型、调度状态机与关键设计
- [SECURITY.md](SECURITY.md) — 安全模型、凭据处理、验证命令沙箱边界与漏洞报告
- [ROADMAP.md](ROADMAP.md) — 里程碑完成情况、真实接入验证状态与后续计划
- [docs/API.md](docs/API.md) — REST / WebSocket 接口契约（前端对接以此为准）
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) — 中文部署说明、环境变量、平台接入与排错
- [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) — 项目开发状态盘点（后端/前端已做与未做、仓库整理事项、优先级建议）
- [.env.example](.env.example) — 示例配置
- [examples/](examples/) — 示例 Provider / Account 配置

## 许可证

[MIT](LICENSE)
