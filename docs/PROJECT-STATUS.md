# QuotaForge 项目开发状态盘点

> 2027-01-02 RC.5 **有限技术候选**：以 [独立审计报告](P01-R1-INDEPENDENT-AUDIT.md) 和 [更新说明](UPDATE-NOTES.md) 为当前状态。历史“已实现”描述不包含本次新发现：真实第三方下载与执行链、普通项目完整 CEO 实时控制、付费 API 委派和实际账号效果未通过发布验收；本候选保留受限订阅小任务试用、真实安全门禁和数据管理。

> 2027-01-01 P0/P1 增量（`QF-110-P01-R1`，B1–B8）见候选分支 `candidate/p0-p1-workbuddy-20270101`：授权/团队/用量账本与硬预算/控制意图与看门狗/Harness/GitHub 导入/托盘与更新门禁已实现并离线验证；真实安装、真实 GitHub OAuth、真实模型实验未运行（`not_run`）。详见 `docs/API.md` 增量章节、`docs/SIGNED-UPDATES.md` 与 `docs/P01-R1-DEVELOPMENT-REPORT.md`。

> 2026-12-30 更新见 [Windows 验收记录](WINDOWS-ACCEPTANCE.md)。下文早期里程碑的完成情况以该记录为准。

## fix/windows-acceptance 当前进展

基线 5df019a。后端 158 项、前端 61 项、浏览器端到端 8 项通过。Codex 与 WorkBuddy 真实账户已验证技能和 MCP 调用。便携版与 NSIS 安装版均通过本机桌面验收，测试副本已卸载。GitHub 匿名请求被限流，真实 OAuth、远程 CI、完整英文界面与签名更新仍待完成。

## 历史快照

> 盘点时间：2026-12-30 13:35（GMT+8）。范围：仓库 `feat/desktop-workbench` 工作区全部后端、前端、桌面壳、测试与文档。
> 本文件是现状快照，后续改动请同步更新；接口细节以 `docs/API.md` 为准，前端细节以 `docs/FRONTEND-DESKTOP.md` 为准。

---

## 1. 原分支历史结论

- **后端**：核心闭环（平台/团队/项目/计划/任务/Worktree/验证/审计/审批合并/额度中心/用量/终端/Git 只读+写/MCP/能力中心/安全中心/托管技能/连接器/扩展目录/调试桥）已全部实现，共 **164 个 REST/WS 路由**、**29 张表**、**6 个 Alembic 迁移版本**、**142 项 pytest**（14 个测试文件）。
- **前端**：**14 个路由页面 + 四区工作台 `/workbench`** 已实现，含 Graphite Forge 深浅主题、Monaco、xterm 终端、统一额度中心、能力中心、安全中心、平台扩展接入、Tauri 2 桌面壳与 Windows 便携版；**6 个 vitest 文件 61 项**、**3 个 Playwright 规格 8 条 E2E**。
- **未完成主线**：真实 Codex/WorkBuddy 平台调用验证、连接器工具注入任务链路、任务级逐工具权限交集强制、签名校验流水线、English 界面、自动更新、托盘/通知、NSIS 安装包。
- **仓库状态**：已整理提交并推送至 `origin/feat/desktop-workbench`（2026-12-30 13:44）：后端 `211c2b0`、前端 `29bf86e`、文档 `924042d`、合并远端快照 `6194c19`（合并提交 `8a91d86`）、测试夹具去重 `0c8b0c4`；工作区干净，`.miora` 按约定不入库（本地 `.git/info/exclude` 排除）。尚未合并 `main`、未创建 PR。

---

## 2. 仓库与规模

| 项 | 数值 |
| --- | --- |
| 分支 | `feat/desktop-workbench`（基线 `main` = `587bb78`） |
| 本地 HEAD | 整理提交链（`211c2b0` 后端 → `29bf86e` 前端 → `924042d` 文档 → `8a91d86` 合并远端 `6194c19` → `0c8b0c4` 测试夹具去重）；已推送 `origin/feat/desktop-workbench` |
| 后端源码 | `backend/app/` 56 个 `.py`，约 17,600 行 |
| 后端测试 | `backend/tests/` 19 个 `.py`，约 4,700 行，142 项 |
| 迁移 | `backend/alembic/versions/` 6 个版本（最新 `9d4e6f8a1b23`） |
| 前端源码 | `frontend/src/` 98 个 `.ts/.tsx`，约 31,700 行 |
| 前端 E2E | `frontend/e2e/` 3 个 spec，约 1,060 行，8 条用例 |
| 桌面壳 | `frontend/src-tauri/` Rust 2 文件 384 行；便携版目录 `frontend/release/QuotaForge-win-x64/`（12-30 12:29 重建） |
| 文档 | 根目录 5 个 `.md` + `docs/` 5 个 `.md`（含本文件）+ `docs/screenshots/` 79 张截图 |

---

## 3. 后端开发情况

### 3.1 已完成（按领域）

| 领域 | 内容 | 主要文件 |
| --- | --- | --- |
| 平台与账号 | `Provider → Account → Model` 三层；Mock、Codex（App Server/CLI）、WorkBuddy/CodeBuddy CLI、OpenAI-compatible 四类适配器；凭据仅存 keyring/vault；连接检查、额度同步、用量补录 | `api/providers.py`(24 路由)、`providers/*`、`secrets_store.py` |
| AI 团队与角色 | 6 个内置角色模板；角色 CRUD/复制/版本快照/恢复；收藏 | `api/teams.py`(13)、`api/capability.py` 专家部分、`services/prompts.py` |
| 项目与任务引擎 | 新建/导入 Git 项目；计划生成/确认；DAG 调度、并行执行、worktree 隔离、验证命令守卫、独立审计、有限返工、审批 `--no-ff` 合并、冲突/脏工作区保护、暂停/恢复/取消/重试、崩溃恢复、额度/预算/授权阻塞、合法同平台重分配、超预算审批（task/account scope） | `api/projects.py`(20)、`api/tasks.py`(15)、`services/engine.py`、`services/planner.py`、`services/worktree.py`、`services/git_ops.py`、`command_guard.py` |
| 成果与用量 | 成果中心与单文件内容（4 MB 上限、路径穿越校验）；用量记录/汇总/Dashboard/设置；WebSocket 实时事件 | `api/usage.py`(8)、`api/ws.py`、`events.py` |
| 统一额度中心 | 统一 `QuotaBlock`/`QuotaSnapshot`（百分比窗口/积分/tokens/金额）；Codex App Server 官方窗口与稀疏推送合并；WorkBuddy 会话积分解析；手动补录；低额度/到期告警；额度中心筛选/明细/快照 | `api/quota.py`(4)、`services/quota_model.py`、`services/quota_service.py`、`providers/codex_appserver.py` |
| 终端与 Git | xterm WebSocket + WinPTY/cmd.exe 终端；Git 只读（log/commit/status/diff）；Git 写（stage/commit/push/PR，`confirm=true` + 审计事件） | `api/terminal.py`(4)、`services/terminal.py`、`api/git_ext.py`(8) |
| 扩展中心（MCP） | stdio MCP 注册/修改/删除；真实握手检查（`initialize → initialized → tools/list`）；保存前试连；配置版本与差异；`config.toml` 导出；密钥 env 入加密存储；角色 `mcp:<server>[:<tool>]` 绑定注入 Codex `config.mcp_servers.<name>` | `api/extensions.py`(20)、`services/mcp_service.py`、`services/mcp_client.py` |
| 能力中心 | 12 个专家分类（无模板分类如实标注）；专家 CRUD/复制/收藏/版本快照；工具词表全覆盖模板；内置技能实时探测只读 + 托管技能全生命周期（安装/zip 导入导出/更新/回滚/卸载/写 SKILL.md 带 sha256/版本 diff/启用范围/专家绑定）；开发工具能力矩阵 | `api/capability.py`(25)、`services/capability.py`、`services/skill_manager.py` |
| 安全中心 | 可信来源 6 态生命周期（登记/更新/审核/停用/撤销/隔离/版本/差异/回滚/文件清单）；SQL 过滤 + `before_id` 分页审计日志；CSV/JSON 脱敏导出；操作审批（创建/列表/决策）；策略执行层（`source.enable` 门禁、精确匹配审批、权限交集纯函数）；MCP `source_id` 来源绑定与注入链路 fail-closed；脱敏扩展（xox/AIza/JWT/私钥/`password=` 等） | `api/security.py`(18)、`services/security_audit.py`、`services/policy.py` |
| 平台扩展 | 连接器（7 类、SecretStore 授权、真实探测、声明工具、撤销）；扩展目录与审核强制安装/卸载；Python pdb 调试桥（start/command/stop/session） | `api/extensions.py`、`api/devtools_ext.py`(4)、`services/connectors.py`、`services/extension_catalog.py`、`services/debug_session.py` |
| 数据模型 | 29 张表（见 `backend/app/models.py`），迁移链 `fcac41c50705 → 0462b9b07f73 → 1494c4b3ba9f → 218ef69601ca → 7c1a9e5d2b04 → 9d4e6f8a1b23`；已验证全新库、回退往返、既有基线库升级 | `models.py`、`alembic/versions/*` |

### 3.2 API 路由统计（共 164 个）

| 模块 | 路由数 | 模块 | 路由数 |
| --- | --- | --- | --- |
| `api/providers.py`（平台/账号/模型/凭据） | 24 | `api/capability.py`（专家/Skills/开发工具） | 25 |
| `api/extensions.py`（MCP/连接器/扩展目录） | 20 | `api/projects.py`（项目/计划/成果/命令） | 20 |
| `api/security.py`（来源/审计/审批） | 18 | `api/tasks.py`（任务/审批/重分配/超预算） | 15 |
| `api/teams.py`（团队/角色/版本） | 13 | `api/git_ext.py`（Git 只读+写） | 8 |
| `api/usage.py`（用量/仪表盘/设置） | 8 | `api/quota.py`（额度中心/筛选/明细/快照） | 4 |
| `api/terminal.py`（终端 WS/会话） | 4 | `api/devtools_ext.py`（pdb 调试桥） | 4 |
| `api/ws.py`（全局事件 WS） | 1 | `main.py`（`/api/health`、静态托管等） | — |

### 3.3 后端测试（142 项，14 个文件）

| 文件 | 项数 | 覆盖 |
| --- | --- | --- |
| `test_units.py` | 36 | 规划器、命令守卫、用量计算、序列化等纯函数 |
| `test_quota_model.py` | 34 | 统一额度模型、窗口/积分/tokens/金额、来源状态、调度评分 |
| `test_security_policy.py` | 12 | 工具词表、专家版本快照、策略纯函数、审批生命周期、MCP 来源门禁、隔离/状态转换、SQL 分页与导出脱敏、技能文件读取 |
| `test_extensions_mcp.py` | 10 | 真实 MCP 握手、配置变更重置、密钥不外显、失败/超时、角色过滤、提示注入、预算 scope |
| `test_platform_ext.py` | 8 | 托管技能全生命周期、zip-slip/Git 安装、连接器、目录安装审核强制、来源版本回滚、MCP 版本差异、Git 写、pdb 调试 |
| `test_workbench_ext.py` | 8 | 额度中心/终端 WS/Git 历史/任务事件等扩展端点 |
| `test_capability_security.py` | 7 | 分类诚实性、专家 CRUD、Skills 清单、devtools 矩阵、来源生命周期、审计脱敏与筛选 |
| `test_engine_control.py` | 6 | 崩溃恢复、脏工作区/合并冲突、手动重试/驳回、并行控制 |
| `test_quota_service.py` | 6 | 额度同步、快照、重分配、预算审批、WS 事件 |
| `test_failure_scenarios.py` | 5 | 验证失败返工、审计驳回返工、额度耗尽暂停恢复、授权过期阻塞 |
| `test_security_api.py` | 4 | 凭据不泄露（DB/Git/事件/API/vault）、成果路径穿越、角色版本、项目导入与设置 |
| `test_integrations.py` | 3 | OpenAI-compatible 真实 HTTP stub（模型发现/连接/401/SSE）、规划师/审计员流程、安全存储 |
| `test_smoke.py` | 2 | 应用启动、健康检查 |
| `test_e2e_flow.py` | 1 | Mock 账号全流程（计划→执行→验证→审计→审批→合并） |

**验证方式说明**：分批运行全部 142 项通过（72 + 20 + 50）。单进程一次全量运行时，`test_platform_ext.py::test_skill_import_zip_slip_and_git_install` 会因本机沙箱的批量删除守卫拦截 `shutil.rmtree`（临时 Git 克隆约 60 个文件）而失败（`SystemExit(1)`，环境限制）；该文件单独运行 8/8 通过。`scripts/e2e_smoke.py`（真实 uvicorn + WebSocket）PASS。

### 3.4 原分支后端缺口（历史）

1. **真实平台验证**：本机无 `codex` CLI；`codebuddy` CLI 存在于本机但未完成登录与真实调用验证；真实 Codex App Server / WorkBuddy 额度同步与任务执行均未实测（OpenAI-compatible 已用本地 HTTP stub 验证）。
2. **连接器工具未进入任务链路**：连接器「声明工具」可查询，但未注入任务执行上下文。
3. **权限交集未在引擎逐工具强制**：`services/policy.py` 已提供 `permission_gaps`/`intersect_permissions` 纯函数，MCP 注入按来源门禁过滤；任务执行时逐工具权限校验尚未接入。
4. **签名校验流水线**：无扩展签名/校验流水线，`signature_state` 恒为 `unknown`（界面显示「未核验」）。
5. **连接器 OAuth 回调**未实现，使用 Token/凭据授权替代。
6. **扩展目录远端下载安装**未实现：`extension`/`plugin` 安装需要服务端可读 `local_dir`。
7. **手动创建任务忽略 `depends_on`**：仅计划生成的任务保留 DAG 依赖；协作台只能创建独立任务并在描述注明来源。
8. **技能/来源不自动执行脚本**：只做登记、文件与版本管理，不执行技能内脚本。
9. **Git 冲突消解**仍需本机 Git 工具；Git 写操作用「显式 `confirm` + 审计」约束，未引入审批令牌。
10. **调试**为真实 `python -m pdb` CLI 桥（非 DAP），仅支持项目内 `.py` 脚本。

---

## 4. 前端开发情况

### 4.1 已完成

| 模块 | 内容 |
| --- | --- |
| 页面与导航（14 路由 + `/workbench`） | 控制中心 `/`、项目 `/projects`、AI 团队 `/team`、平台与账号 `/providers`、任务三视图 `/tasks`、实时协作台 `/collab`、成果 `/artifacts`、用量 `/usage`、设置 `/settings`、统一额度中心 `/quota`（总览/账户/平台/趋势/明细/快照）、扩展中心 `/extensions`、能力中心 `/capabilities`（专家/Skills/插件与连接器/开发工具）、安全中心 `/security`、交付中心 `/delivery`；侧栏/顶栏/命令面板（Ctrl+K，深链） |
| 设计系统与主题 | Graphite Forge 深浅双主题（跟随系统）、无障碍 tabs 模式、错误 `aria-invalid`/`role=alert`、`UnavailableAction`/`NeedBackendBanner` 等诚实标注组件 |
| 四区工作台 `/workbench` | 左：项目/文件树/会话/任务；中：对话 / Monaco 编辑 / 看板 / 预览；右：AI 团队 / 执行计划 / 代码变更（含只读工作区与 Git 写操作）/ 审查结果；底：终端（xterm + 后端 PTY）/ 运行日志 / 测试结果 / 错误诊断 |
| 实时与数据层 | 全局 WebSocket 事件与查询失效合并（420ms）；协作台 90ms 批处理 + 虚拟滚动 + 游标补洞；TanStack Query 查询与失效映射 |
| 额度中心 | 统一额度块视图、来源状态映射、剩余百分比/倒计时、窗口筛选、可用性/权益、趋势 7 天空日虚线基线、禁止不同单位相加 |
| 能力中心 | 专家 12 分类/CRUD/复制/收藏/提示词 Monaco 与 LCS 版本对比/领域工具/技能绑定页签；Skills 只读内置 + 托管技能安装（Git/本地目录）/zip 导入导出/更新/卸载/编辑 SKILL.md（sha256 冲突）/版本差异/回滚/启用范围；MCP 注册/试连/握手/来源绑定/配置版本差异；连接器授权/测试/工具/撤销；扩展目录安装/卸载；开发工具矩阵 + pdb 调试面板 |
| 安全中心 | 6 态来源总览与 honesty 三条说明、异常提醒、来源登记/审核/锁定/紧急停用/撤销/隔离/版本历史与回滚/文件清单、权限清单、操作审批（创建/批准/拒绝/计数）、审计日志（SQL 过滤 + 服务端 CSV 导出 + 本地回退） |
| 桌面壳（Tauri 2） | Rust 启动/复用回环后端边车并托管 SPA；退出清理边车进程树（Job Object + taskkill）；原生文件夹/多文件选择与 `reveal_path`；便携版 `frontend/release/QuotaForge-win-x64/`（12-30 12:29 重建：`QuotaForge.exe` 9.09 MB + `quotaforge-backend.exe` 39.59 MB + `frontend-dist`）；`scripts/desktop-acceptance.py` PASS |
| 前端测试与巡检 | vitest 6 文件 61 项（实测通过）；Playwright 3 规格 8 条（`workbench.spec.ts` 2、`z-capabilities.spec.ts` 3、`z-platform-ext.spec.ts` 3）；`cap-smoke.mjs` 深/浅巡检 0 断言失败、0 控制台错误；截图 79 张归档 `docs/screenshots/` |

### 4.2 原分支前端缺口（历史）

1. **English 界面**未交付（设置中语言项只读并说明原因）。
2. **自动更新通道**未接入（关于页如实标注）。
3. **系统托盘 / 系统通知 / 开机自启**未实现。
4. **NSIS 安装包**未产出：本机下载 NSIS 工具链失败，仅产出便携可执行版（在可访问 GitHub Releases 的环境执行 `npm run desktop:build` 可补齐）；`frontend/release/QuotaForge-0.5.0-win-x64-portable.zip` 为 12-29 14:29 旧版（32.1 MB），未随 12-30 12:29 的目录版重建更新（目录内 `QuotaForge.exe` / `quotaforge-backend.exe` 已更新）。
5. **无障碍与多端验证**：未做屏幕阅读器实测、完整 WAI-ARIA 键盘遍历审计、不同 DPI 缩放像素级对比、macOS/Linux 打包；桌面验收在受控环境使用 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--no-sandbox`。
6. **专家团队分工编辑 / 专家级工作范围 `allowed_paths`** 界面仍为禁用态（无对应接口）。
7. **产品能力边界**：成果单文件预览 4 MB / 4000 行上限、PDF 不内嵌渲染；用量记录最多 500 条、趋势最多 60 天；交付中心仅审批/驳回/合并（打包发布/签名/通知未做）。
8. **文档滞后**：`docs/FRONTEND-DESKTOP.md` §6.6.4 仍列「写入 SKILL.md、技能安装/导入/更新、连接器、扩展安装、Git 写、调试器」为未实现，但 §6.7 已说明这些已由后端补齐并完成前端接入；以 §6.7 为准，§6.6.4 需前端工作流同步改口。

---

## 5. 前后端联调状态

- **已联调**：全部 14 个页面与 `/workbench` 均对接真实后端接口；第三阶段已联调专家 CRUD/收藏/版本快照/提示词与 LCS 对比、Skills 只读 `SKILL.md` 与附件、MCP 注册/试连/握手/来源绑定、操作审批（创建/列表/决策）、来源隔离、服务端 CSV 导出、来源版本/差异/回滚/文件清单、托管技能全生命周期、连接器、扩展目录、Git 写、pdb 调试。
- **仍禁用并标注「需要后端接口」的前端入口**：专家级工作范围（`allowed_paths`）、专家团队分工编辑；开发工具矩阵中 `unavailable` 项按后端 `state` 实时展示（当前 11 项均非 `unavailable`，`git=guarded`、`build=guarded`、其余 `available`）。
- **契约文档**：`docs/API.md` §6.2（MCP + 来源门禁）、§6.3（能力中心）、§6.4（安全中心）、§6.5（第三阶段扩展接口摘要）；前端待同步文案已列出。

---

## 6. 仓库 / 工程整理事项（未做或待处理）

| # | 事项 | 现状 | 建议 |
| --- | --- | --- | --- |
| 1 | 工作区未提交改动 | **已处理**：100 项改动已按归属拆分为后端 `211c2b0`、前端 `29bf86e`、文档/截图 `924042d`，并推送 | 后续改动继续按 conventional commits 拆分提交 |
| 2 | 远端分叉 | **已处理**：已合并 `origin/feat/desktop-workbench`（远端 `6194c19`）生成合并提交 `8a91d86`；合并带入的 `conftest.py` 重复辅助函数已在 `0c8b0c4` 去重 | 后续推送前先 `git fetch` 检查分叉（禁止 `--force`） |
| 3 | 分支合并 | 未合并 `main`，未创建 PR | 在 GitHub 开 PR（`feat/desktop-workbench` → `main`），正文附验证命令与已知限制 |
| 4 | 默认数据库演示数据 | `%USERPROFILE%\.quotaforge\quotaforge.db` 存在（12-30 10:23，含一次未隔离调试写入的来源/审计事件/`fake-tools` MCP 服务器） | 保留或清理由使用方决定；测试/巡检请使用 `QF_DATA_DIR` 隔离目录 |
| 5 | 便携 zip 滞后 | `QuotaForge-0.5.0-win-x64-portable.zip`（12-29 14:29，32.1 MB）早于目录版（文件更新 12-30 12:29） | 从前端工作流重新打包 zip 或删除旧 zip 避免误用 |
| 6 | 沙箱下的全量测试 | 单进程全量 `pytest` 仅 `test_platform_ext.py::test_skill_import_zip_slip_and_git_install` 受沙箱批量删除守卫影响失败；分文件 8/8 通过 | 使用 `--basetemp` 指向仓库外目录并分批/分文件运行；CI 环境无此沙箱限制 |
| 7 | 文档滞后 | `docs/FRONTEND-DESKTOP.md` §6.6.4 旧「未实现」列表；本盘点文档需随进展更新 | 由对应工作流同步；`docs/API.md` 已与后端实现一致 |
| 8 | CI 未远端验证 | `.github/workflows/ci.yml` 已配置 | 推送后观察首次 Actions 运行结果 |
| 9 | 截图未入库 | `docs/screenshots/` 大量第三阶段截图 + 2 个 `.miora` 文件未跟踪 | `.miora` 已按 AGENTS.md 不提交；截图作为文档资产随提交纳入或按需要忽略 |

---

## 7. 未完成事项优先级建议

### P0（项目收口）
1. 整理并提交工作区 100 项改动，处理与 `origin/feat/desktop-workbench`（`6194c19`）的分叉，创建 PR（分支 → `main`）。
2. 重打便携 zip / 视环境补齐 NSIS 安装包；推送后核对 GitHub Actions 结果。

### P1（真实可用性）
3. 在安装 `codex` 与已登录 `codebuddy` 的环境完成真实平台验证（连接检查、额度同步、单任务、取消、恢复），并记录结果。
4. 连接器工具注入任务执行链路 + 任务执行链路逐工具权限交集强制。
5. 来源签名/校验流水线（或明确保持「未核验」并在产品说明中固化）；连接器 OAuth 回调。

### P2（体验与扩展）
6. English 界面、自动更新通道、系统托盘/通知/开机自启。
7. 专家级工作范围 `allowed_paths` 接口与团队分工编辑界面。
8. 扩展目录远端下载安装；手动创建任务支持 `depends_on` 前置依赖。
9. 无障碍与多 DPI / macOS / Linux 打包验证。

---

## 8. 快速验证命令

```bash
# 后端（分文件/分批运行，避免沙箱批量删除守卫）
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_security_policy.py tests/test_capability_security.py tests/test_extensions_mcp.py -q
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_platform_ext.py -q
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_quota_model.py tests/test_units.py tests/test_smoke.py -q
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_e2e_flow.py tests/test_engine_control.py tests/test_failure_scenarios.py tests/test_workbench_ext.py -q

# 真实服务端到端冒烟
.venv/Scripts/python.exe scripts/e2e_smoke.py

# 前端
cd frontend && npx vitest run
cd frontend && npx playwright test
cd frontend && npx tsc -p tsconfig.json --noEmit && npm run build
```
