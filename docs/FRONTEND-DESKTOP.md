# QuotaForge 桌面端前端：设计、开发与打包说明

> 分支：`feat/desktop-workbench`（基于现有后端基线提交 `587bb78` 创建；第一阶段只修改 `frontend/`、`docs/screenshots/`、`docs/FRONTEND-DESKTOP.md`、`scripts/seed-demo.mjs`、`scripts/build-sidecar.mjs` 与 `.gitignore`。第二阶段（见 §6.5）在此基础上新增四区工作台、统一额度中心、扩展中心、交付中心，并只新增/修改本人负责的后端接口 `api/terminal.py`、`services/terminal.py`、`api/git_ext.py`、`api/quota.py`、`tests/test_workbench_ext.py`；其余后端文件由并行后端工作流维护。）

---

## 1. 交付概览

| 项目 | 结果 |
| --- | --- |
| 前端技术栈 | React 18 + TypeScript 5.6 + Vite 5 + Tailwind CSS 3.4 + TanStack Query / Virtual + Monaco Editor + xterm.js |
| 设计系统 | 「Graphite Forge」深色默认 + 完整浅色 + 跟随系统；统一 token、组件与状态样式 |
| 页面 | 控制中心、项目工作台、AI 团队、平台与账号、任务（列表/看板/依赖图）、实时协作台、成果中心、用量与资源、设置、四区工作台（`/workbench`）、统一额度中心（`/quota`）、扩展中心（`/extensions`）、交付中心（`/delivery`） |
| 实时数据 | REST + 单条全局 WebSocket（`/api/ws`）+ 终端 WebSocket（`/api/ws/terminal`）；事件批处理、查询失效合并、断线重连与游标补洞 |
| 桌面容器 | Tauri 2（原生窗口、WebView2、内置后端边车、原生文件夹/多文件选择、退出时结束后端进程） |
| 可运行版本 | `frontend/release/QuotaForge-win-x64/` 便携版（`QuotaForge.exe` + 后端边车 + 前端资源） |
| 自动化测试 | 类型检查通过；构建通过；vitest 35 项通过；Playwright 端到端 2 条完整流程通过；后端工作台测试 8 项通过；运行时巡检（深/浅）零错误 |
| 真实截图 | `docs/screenshots/` 共 44 张（深色、浅色、交互态、实时捕获、四区工作台、统一额度中心、扩展与交付，以及桌面原生窗口；全部由真实前端 + 真实本地后端 + Mock 账号运行产生） |

> 截图中的演示数据来自真实本地后端和 Mock 模拟平台（界面均有「模拟 / 估算」标记）。它不代表真实 ChatGPT / WorkBuddy 额度或真实模型调用结果；后端真实 CLI 的验证状态请以仓库根 `README.md` 为准。

---

## 2. 设计系统 · Graphite Forge

**气质**：专业工程工具，而不是营销落地页。石墨灰表面 + 1px 边框分区 + 低饱和蓝紫强调色；克制圆角（4/6/8/10px）；无渐变背景、无光晕、无巨型标题、无满屏大卡片。

- **Token**：`frontend/src/styles/tokens.css`
  - 深色：`--bg #0f1115`、`--bg-elev #15181e`、`--bg-elev2 #1b1f27`、`--border #272c36`、`--text #e7e9ee`、`--accent #8c93e8`
  - 浅色：`--bg #f1f0ec`、`--bg-elev #faf9f6`、`--bg-elev2 #ffffff`、`--border #dcd9d1`、`--text #1e2128`、`--accent #545cba`
  - 状态色：`success / warn / danger / info / violet / mock` 及各自 `-soft` 背景；所有颜色通过变量提供，无硬编码主题色。
- **字体**：Geist Variable（UI）+ Geist Mono Variable（代码、ID、数字）；中文回退到 `Microsoft YaHei UI / PingFang SC / Noto Sans SC`。数字统一 `tabular-nums`。
- **基础组件**：`frontend/src/components/ui/`（Button 样式类、Badge、TaskStatusBadge、AccountStatusBadge、QuotaBar、Modal/ConfirmDialog 原生 `<dialog>`、EmptyState、ErrorState、LoadingBlock、OfflineBanner、Toaster、CopyButton、DiffView、MarkdownView）。
- **动效**：仅状态变化与弹窗入场，120–200ms、`cubic-bezier(.22,.61,.36,1)`，无回弹；尊重 `prefers-reduced-motion`，并在设置中提供「减少动态效果」开关（`data-motion="reduced"`）。
- **品牌标识**：`frontend/public/favicon.svg` 与 `frontend/src/components/Logo.tsx` 使用同一几何「Q + 斜切锻造尾笔」标识，蓝紫尾笔与白色环形成识别点；已生成 Tauri 全套图标（ico/icns/png）。
- **图标**：全站 Lucide，不使用 emoji 代替功能图标。

---

## 3. 桌面窗口与三栏工作台

- **原生窗口**：Tauri 2 原生标题栏与窗口按钮（最小化/最大化/关闭）；窗口可拖拽、可调整；默认 1440×900，最小 1080×680；`tauri-plugin-window` 不参与，高 DPI 由 WebView2 原生处理。
- **顶栏**：品牌、面包屑、全局搜索（`Ctrl+K`）、运行中任务指示、主题切换、检查器开关。检查器按钮只在任务相关页面出现。
- **左栏**：固定主导航（工作区 / 配置与资源）+ 本地项目列表；可折叠为 54px 图标栏（`Ctrl+B`），窄窗口默认折叠（<1320px）。
- **中栏**：当前页面；宽窗口下与检查器共同构成三栏。
- **右栏检查器**：仅在 `/projects`、`/tasks`、`/collab`、`/artifacts` 显示，可收起（`Ctrl+Shift+I`），切换「上下文 / 运行 / 产出」；底部动作区按状态给出暂停、恢复、取消、重试、批准合并、驳回返工、修改/重新分配、查看差异。宽度 <1180px 时改为覆盖式抽屉，不挤压主内容。
- **底部状态栏**：后端连接、当前工作目录、Git 基准分支、账号异常数、运行任务数、事件流状态、版本。

---

## 4. 核心页面

| 页面 | 关键能力 | 源码 |
| --- | --- | --- |
| 控制中心 `/` | 待你处理（审批/阻塞/额度不足/失败）、当前任务、最近项目、团队在线（角色/模型/实时状态）、分账号额度条、最近交付；空库时三步引导（可用模拟账号一键建团队） | `pages/DashboardPage.tsx` |
| 项目工作台 `/projects` | 项目概览（Git 分支/HEAD/脏状态/worktree）、当前工作、最近成果、历史交付、隔离工作区；任务列表；计划与交付（生成、审阅、编辑草稿任务、确认/驳回）；项目设置（团队、基准分支、代码/资源目录、归档、移除记录） | `pages/ProjectsPage.tsx` + `dialogs/PlanDialog.tsx` |
| AI 团队 `/team` | 团队切换/新建；角色列表（职责、绑定、当前任务状态，不是宣传卡片）；配置与绑定、系统提示词（含模板原文对照/恢复）、工具与预算、版本历史（快照、恢复）；复制/删除角色；模板预览/用模板新增 | `pages/TeamPage.tsx` + `dialogs/RoleDialog.tsx` + `dialogs/TeamDialog.tsx` |
| 平台与账号 `/providers` | 按平台分组；真实连接状态、能力矩阵（模型发现/实时额度/启动/取消/恢复）；开关启用；检查连接；刷新/手动添加模型；模型可用性；新增/编辑账号（凭据只写不读，回显 `has_credential`）；额度未知/不支持实时查询；官方授权说明；断开/删除确认 | `pages/ProvidersPage.tsx` + `dialogs/AccountDialog.tsx` `ProviderDialog.tsx` `ModelDialog.tsx` `AuthGuideDialog.tsx` |
| 任务 `/tasks` | 列表 / 看板 / 依赖图三视图；项目、角色、状态、关键字筛选；看板 5 列（待规划·待执行 / 执行·审计 / 待审批 / 返工与阻塞 / 已结束），卡片显示真实状态；依赖图分层自动布局、缩放、选中高亮、双击进协作台 | `pages/TasksPage.tsx` + `lib/taskUtils.ts`（`layoutDag`） |
| 实时协作台 `/collab` | 左：项目切换、任务树（待审批/执行/排队/阻塞/结束分组、可折叠）、智能体状态；中：多会话标签页、真实事件流（虚拟滚动、类型筛选、搜索、自动滚动、复制、断线游标补洞）、底部后续任务输入/本地附件/暂停恢复取消/重新分配；事件分类型渲染（消息、Markdown、代码块、工具调用、文件变更、测试结果、审计结论、错误、用量、状态变更、合并） | `pages/CollabPage.tsx` + `components/EventItem.tsx` |
| 成果中心 `/artifacts` | 项目路径目录树 + 搜索 + 项目/类型筛选；预览 Markdown（渲染/源码）、SVG/位图、代码（行号、JSON 格式化、大文件截断）、二进制不支持提示；关联任务与生成角色、版本、SHA-256；同路径历史版本跳转；合并/待审批/未合并状态横幅；关联任务验证报告（真实命令输出）；只读预览，不提供未经审批的合并按钮 | `pages/ArtifactsPage.tsx` + `MarkdownView.tsx` `DiffView.tsx` |
| 用量与资源 `/usage` | 资源台账按 ChatGPT 订阅 / WorkBuddy 积分 / API 计费 / 模拟积分分类，额度未知显示「未知 / 不支持实时查询」；分单位汇总（积分、美元、Token 分列，不相加）；按日趋势（实际 vs 估算/模拟）；按项目/账号/角色表格与明细；补录用量 | `pages/UsagePage.tsx` |
| 设置 `/settings` | 分类侧栏：外观（主题、减少动效、语言说明）、调度与审批（并发、验证超时、合并审批）、工作区（只读目录/参数）、日志与诊断（日志级别、运行状态）、连接与安全、关于与更新；关闭人工审批、DEBUG 日志均需二次确认；危险操作与未实现能力如实说明 | `pages/SettingsPage.tsx` |

---

## 5. 数据层与实时机制

- `src/lib/api.ts`：统一 fetch 封装、超时、`ApiError(detail, code)`、全部 REST 契约（与 `docs/API.md` 对齐）；开发态 Vite 代理 `/api`（HTTP + WebSocket）。
- `src/lib/store.tsx`：
  - 主题 / 减少动效 / 侧栏 / 检查器 / 当前项目 / 当前任务持久化在 `localStorage`。
  - **单条全局 WebSocket**：断线后指数退避重连（上限 10s），重连成功（非首次 `hello`）后统一失效受影响的查询。
  - **查询失效合并**：`task_event` 不触发全局重新拉取，仅通过订阅者直达协作台；`task_status` / `usage` / `account_update` 等按 420ms 合并批量失效，避免事件风暴导致整页重渲染。
  - **事件批处理**：协作台把实时 `task_event` 以 90ms 窗口合并后再 `setEvents`，按事件 `id` 去重排序，上限保留最近 3000 条。
  - **断线补洞**：WebSocket 从离线恢复为在线时，用最后事件 id 调 `GET /api/tasks/{id}/events?after_id=` 拉取缺口。
  - 离线时顶部 `OfflineBanner` 保留旧数据并提供重试。
- 全局快捷键：`Ctrl+K` 命令面板（页面/项目/任务/角色/成果/操作，键盘上下选择、Enter 执行、Esc 关闭）、`Ctrl+B` 折叠侧栏、`Ctrl+Shift+I` 检查器；弹窗使用原生 `<dialog>`，自带焦点约束与 Esc 关闭。
- 搜索与命令面板索引来自真实查询结果，不写死演示条目。

---

## 6. 状态处理

| 状态 | 处理方式 |
| --- | --- |
| 空状态 | 每个页面与关键子区域（任务树、成果、用量、历史交付、工作区等）提供带下一步动作的空状态；空库首页提供三步引导与「用模拟账号快速开始」 |
| 加载状态 | 页面级 `LoadingBlock` 骨架、面板级 `InlineLoading`、按钮内 spinner；避免整页闪烁 |
| 错误状态 | 请求失败显示后端 `detail` 并提供重试；保存/操作失败同时写入 Toast 与就地错误条 |
| 失去连接 | 全局离线横幅 + 状态栏「后端未连接 / 事件流重连中」+ 协作台局部重连提示；重连后自动同步 |
| 权限不足 | 账号授权过期/凭据问题通过真实 `status_detail` 展示并引导到平台与账号；未绑定角色在角色列表与任务执行处明确提示；不伪造授权弹窗 |
| 额度不足 | 任务状态 `quota_exceeded` 在列表、看板、依赖图、检查器、协作台使用危险色与专门筛选；账号额度条耗尽变红；恢复动作由后端校验 |
| 未实现能力 | 语言（English 未交付）、更新通道、手动任务前置依赖等明确标注为未实现，不提供假开关/假按钮 |

---

## 6.5 第二阶段：四区工作台与统一额度中心

第二阶段在保留第一阶段全部页面与交互的前提下，新增「四区工作台」（`/workbench`）、「统一额度中心」（`/quota`）、「扩展中心」（`/extensions`）、「交付中心」（`/delivery`），并把 Monaco、xterm 与只读 Git 面板接入真实后端。

### 6.5.1 布局与入口

- 入口：侧栏顶部「四区工作台 · 对话 / 代码 / 终端」；`/workbench` 使用独立外壳 `WorkbenchShell`（自带 `QuotaStatusBar` + `StatusBar`，不嵌套经典外壳，避免双状态栏）。
- **左侧 `LeftWorkbench`**：项目切换下拉、文件树（双击 `.py/.ts` 等在中间打开 Monaco 标签，单击在右侧/标签预览）、会话历史、任务列表、返回经典导航。
- **中间 `WorkbenchTabs`**：多标签区域，按标签 `kind` 渲染 `AgentChatPanel`（对话）/ `MonacoEditor`（代码）/ `ProjectBoard`（看板）/ `PreviewPanel`（文件预览）；标签栏带 `+` 新建 Agent 对话、看板、文件预览。
- **右侧 `RightPanel`**：四个标签 `AI 团队 / 执行计划 / 代码变更 / 审查结果`；标签栏 `whitespace-nowrap + shrink-0 + overflow-x-auto`，四个中文标签不再被挤成竖排。
- **底部 `BottomPanel`**：可折叠（`Ctrl+J`、拖拽分隔条调整高度），四个标签 `终端 / 运行日志 / 测试结果 / 错误诊断`。
- 顶栏 `Topbar`、侧栏 `Sidebar`、命令面板 `CommandPalette` 均已收录新页面路由（`/quota`、`/extensions`、`/delivery`）；经典页面底部同样渲染全局 `quota-status-bar`。

### 6.5.2 统一额度中心 `/quota`

六个标签：`总览 / 账户与额度 / 平台能力 / 历史趋势 / 明细 / 快照`，数据来自新增只读接口（`/api/quota/center|filters|detail|snapshots`，见 `backend/app/api/quota.py`）。

- **口径**：所有额度显示都区分 `官方 / 估算 / 缓存 / 未知 / 不支持`；`source_state` 标签由 `lib/quotaUtils.ts` 的 `SOURCE_STATE_META` 统一映射。未上报显示「未知，未设置为 0」，模拟数据带「模拟」标记，**绝不相加不同单位**。
- **Codex**：读取 5 小时 / 周窗口 `remaining_percent`（优先）或回退 `used_percent` 换算剩余百分比，并显示重置倒计时（`countdownTo`）、订阅档位、可用重置权益（`blockIsUsable`/`creditBlocks`）；新账号未同步时如实显示未知。
- **WorkBuddy**：显示积分与到期时间，按实际计量与到期提醒。
- **筛选**：按平台、账户、模型、Agent、项目与时间筛选，返回历史趋势。
- **历史趋势**：按天聚合；单日数据补 7 天窗口，多日按首末日期补齐空日为 `records:0, cost_usd:null`（上限 400 天），空日以虚线基线渲染，不制造假柱子。
- **刷新**：`POST /api/quota/sync` 触发同步，显示最近同步时间；低额与到期提醒汇总在 `QuotaStatusBar` 与页面头部。
- **不造假**：没有后端能力的平台显示「不支持实时查询 / 需要后端接口」，不给 0% 或假数值。

### 6.5.3 Monaco Editor（真实本地运行时）

- 不再 `import * as monaco from 'monaco-editor'`（运行时由 `@monaco-editor/react` 从 `/monaco/vs` 本地 AMD bundle 加载）；`MonacoEnvironment.getWorkerUrl()` 按 label 返回 `/monaco/vs/language/{json,css,html,typescript}/*.worker.js` 或 `/monaco/vs/editor/editor.worker.js`。
- `vite.config.ts` 的 `manualChunks.editor` 只包含 `['@monaco-editor/react']`，构建不再产出 7MB 的 `ts.worker` chunk（`dist` 约 19M）。
- 自定义 `qf-dark / qf-light` 主题；`Ctrl+F` 打开查找；编辑器内搜索栏支持项目内可见成果文件搜索（最多扫描 24 个文本成果、≤400KB、命中 ≤50 条；实测 `describe` 命中 6 条）。
- 源码：`frontend/src/components/workbench/MonacoEditor.tsx`。

### 6.5.4 真实交互式终端（xterm + 后端 PTY + WebSocket）

- 协议：`/api/ws/terminal?project_id=`，帧 `{type: ready|data|exit|error|pong}`；前端 xterm 使用 `atob/btoa`，**前后端统一 base64 编解码**（`backend/app/api/terminal.py` 输出 `base64.b64encode`，输入 `base64.b64decode(..., validate=True)` 失败回退 UTF-8）。
- 后端 `services/terminal.py` 使用 `winpty` 启动真实 `cmd.exe`（Windows），输出经 WebSocket 实时推送；实测发送 `echo QF_TERM_OK` 可在 `data` 帧中解码到真实回显。
- 「测试结果」标签可在只读守卫白名单内运行命令（例如 `python -c "print(40+2)"`），真实输出 `42`；不在白名单的命令被拒绝执行并给出原因。
- 边界：终端只用于本地项目工作区，命令执行受后端白名单约束；不提供任意 shell 写操作绕过。

### 6.5.5 Git 只读与诚实标注

- 「代码变更」支持「工作区」视图（对应 `GET /api/git/ext` 扩展状态、分支、提交、diff）；`untracked` 统一为 `{path, code:'??'}`，前端 `asEntry()` 兼容字符串与对象两种形态。
- 该视图**只读**，不提供提交/推送/PR 按钮，并在面板内明确标注「只读」；写操作需要后端接口，不伪造按钮。
- **扩展中心**：MCP 服务器 / Skills / 连接器当前均标注「需要后端接口」，页面说明「当前仅接入后端真实存在的接口；尚未提供接口的能力会如实标注需要后端接口，不展示假开关或假数据」，无伪造的启用按钮。
- **交付中心**：审批/驳回/查看差异/打开对话均走真实任务接口；交付列表与统计来自真实任务与成果，不编造已交付数据。

### 6.5.6 状态与边界

- 覆盖登录/空/加载/失败/断线/审批/同步失败/未支持：登录与授权引导沿用平台与账号页；各面板使用 `LoadingBlock / InlineLoading / ErrorState / EmptyState`；断线时 `OfflineBanner` + 状态栏提示；审批与合并走确认弹窗；同步失败显示后端错误并可重试；未支持能力明确文案。
- 长列表：事件流、明细记录使用虚拟滚动/分页；趋势日期最多补 400 天，避免无限渲染。
- 未提前实现没有后端接口的功能（终端写操作之外的 Git 写、PR、扩展安装/启用等），统一标注「需要后端接口」。

### 6.5.7 第二阶段验证记录

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `cd frontend && npx tsc --noEmit` | 通过（0 error） |
| 生产构建 | `cd frontend && npm run build` | 通过；`dist` 约 19M，无 7MB worker chunk |
| 单元测试 | `cd frontend && npx vitest run` | **4 个文件，35 项全部通过**（新增 `lib/quotaUtils.test.ts` 11 项） |
| 端到端测试 | `cd frontend && npx playwright test` | **2 / 2 通过**（含平台账号未知态断言更新） |
| 后端工作台测试 | `cd backend && pytest tests/test_workbench_ext.py` | **8 项通过**（含 `test_terminal_ws_base64_roundtrip`） |
| 运行时巡检 | `node frontend/scripts/wb-smoke.mjs`（深/浅主题） | 控制台/页面错误 **0**；验证四区布局、右侧 4 标签与工作区只读、Monaco 语法高亮与项目搜索 6 命中、终端真实回显、测试面板输出 42、新建对话建任务、额度中心 6 标签、扩展/交付页、命令面板与额度状态栏 |

巡检脚本的通用说明：`Ctrl+F` 在无头浏览器中会被浏览器层拦截，Monaco 查找窗口不会打开，因此脚本只记录为 note；终端回显由独立 WebSocket 探针验证真实存在（`ready` 帧 `backend=winpty, shell=cmd.exe`，`data` 帧解码含 `QF_TERM_OK`）。`scripts/wb-smoke.mjs` 的环境变量：`QF_BASE / QF_API / QF_OUT / QF_THEME`，需要运行中的后端（隔离数据）与 Vite 开发服务器。

> 并行后端说明：本阶段新增/修改的后端文件仅限我负责的 `api/terminal.py`、`services/terminal.py`、`api/git_ext.py`、`api/quota.py`、`tests/test_workbench_ext.py`。并行后端工作流的 `backend/app/services/quota_service.py` 曾出现一处并发写入导致的缩进语法错误（`try/except` 块错位），我做了最小缩进修复使其可导入，**未改动其逻辑**，请后端工作流核对。

---

## 7. 本地开发

```powershell
# 1) 后端（Python 3.11+；本仓库使用 .venv）
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765   # 在 backend/ 目录执行
# 2) 前端
cd frontend
npm install
npm run dev          # http://127.0.0.1:5173 ，Vite 代理 /api -> 127.0.0.1:8765
```

- 运行脚本：`npm run typecheck`、`npm run build`、`npm test`（vitest，jsdom）、`npm run test:e2e`（Playwright，自行启动隔离后端 8876 + Vite 5174 + Edge，不触碰现有数据）、`node scripts/shots.mjs`（需 8765 后端与 5173 Vite 在运行）。
- 演示数据：`node scripts/seed-demo.mjs`（需后端使用隔离的 `QF_DATA_DIR` 与位于仓库外的 `QF_WORKSPACE_DIR`；会真实创建团队、项目、计划、任务、审批与手动用量）。
- Vite 环境变量：`QF_VITE_PORT`、`QF_API_TARGET`、可选 `VITE_API_BASE`。

---

## 8. 桌面容器与后端生命周期（Tauri 2）

**关键代码**：`frontend/src-tauri/`（`Cargo.toml`、`src/lib.rs`、`tauri.conf.json`、`capabilities/default.json`、`icons/`）；前端桥接在 `src/lib/desktop.ts`。

### 8.1 运行流程

1. 启动时先探测 `127.0.0.1:8765`：
   - 已可连接：复用用户已启动的后端，不重复拉起，退出时也不结束它；
   - 未运行：**Release** 通过 `tauri-plugin-shell` 启动内置边车 `quotaforge-backend.exe`；**Debug** 优先使用仓库 `.venv` 的 Python 启动 `uvicorn`（便于开发迭代），失败才回退边车。
2. 边车是 PyInstaller 单文件可执行程序（`frontend/desktop/backend_entry.py` + 当前 `backend/` 快照），仅绑定 `127.0.0.1:8765`，携带 `backend/alembic.ini`、`backend/alembic/` 迁移脚本与依赖；启动时自动执行 Alembic 迁移。
3. 生产模式把 `frontend/dist` 作为 Tauri 资源 `frontend-dist/` 随应用分发，并通过 `QF_FRONTEND_DIST` 交给边车；边车同源托管 SPA、REST 与 WebSocket。WebView 在边车就绪后导航到 `http://127.0.0.1:8765`，因此 **无需修改后端 CORS**，前端也不暴露或持有任何凭据。
4. 窗口就绪后才显示（`visible: false` -> `show()`），等待最长 45 秒；启动与退出诊断写入 `%TEMP%\QuotaForge\desktop.log`。
5. 退出时（`ExitRequested`/`Exit`）结束由应用启动的边车子进程：Windows 上把边车放入带 `KILL_ON_JOB_CLOSE` 的 **Job Object**，退出时 `TerminateJobObject` 连同 PyInstaller 引导进程派生的真实 Python 进程一起结束，并用 `taskkill /IM quotaforge-backend.exe /T /F` 兜底；实测退出后无残留 `QuotaForge.exe` / `quotaforge-backend.exe` / `msedgewebview2.exe`，8765 端口释放。复用的外部后端不受影响。边车只监听回环地址，不监听局域网/公网。
6. 原生能力：`@tauri-apps/plugin-dialog` 提供文件夹/多文件选择；Rust 命令 `reveal_path` 调用资源管理器打开项目或工作区目录。生产页面位于 `http://127.0.0.1:8765` 时通过 capability 的 `remote.urls` 允许这些 IPC；浏览器预览环境自动回退为手动路径输入（并明确提示）。

### 8.2 版本与构建注意

- `Cargo.toml` 将 `tauri` 固定为 `2.1.1`、`tauri-build 2.1.0`、`tauri-plugin-shell 2.0.1`、`tauri-plugin-dialog 2.0.1`，并固定 `tauri-utils 2.3.0`、`tauri-runtime/runtime-wry 2.2.0`；`Cargo.lock` 已提交。JS 侧 `@tauri-apps/api 2.1.1` 与 `@tauri-apps/plugin-dialog 2.0.1` 精确对齐，满足 Tauri CLI 的版本检查。
- 选择这组版本是因为本机可用工具链为 **Rust 1.88**；最新 Tauri 2.13 需要 Rust ≥1.92。若使用标准 rustup 最新稳定版（≥1.92），可整体升级 Tauri 与 JS 包后删除相关 pin，但需要重新做完整回归。
- Tauri 配置的打包目标是 **NSIS**（`installMode: currentUser`）；同时支持 `tauri build --no-bundle` 产出便携可执行目录。
- **路径提示**：本工作区的仓库路径包含中文；MinGW GNU `ld.exe` 无法正确处理非 ASCII 参数，因此本机使用纯 ASCII 的隔离构建目录（`C:\qf-build`）与 ASCII 工具链（`C:\qf-toolchain`、`C:\qf-cargo-home`）完成构建。正常在纯 ASCII 路径下使用 rustup MSVC 工具链不需要该处理。

### 8.3 打包步骤（标准环境）

```powershell
# 0) 依赖：Rust（rustup，推荐 MSVC 工具链；或 MinGW-w64 GCC）、Node 20+、Python 3.11+
#    Python 额外安装 PyInstaller（仅打包需要）
.\.venv\Scripts\python.exe -m pip install pyinstaller

# 1) 构建后端边车（自动识别 rustc host triple，输出到 frontend/src-tauri/binaries/）
node scripts\build-sidecar.mjs

# 2) 前端检查 + 桌面构建（前端构建由 Tauri beforeBuildCommand 自动执行）
cd frontend
npm install
npm run desktop:build      # 等价于 npx tauri build
# 产物：src-tauri/target/release/quotaforge-desktop.exe
#       src-tauri/target/release/bundle/nsis/QuotaForge_0.5.0_x64-setup.exe
```

- 本机交付的便携版位于 `frontend/release/QuotaForge-win-x64/`：`QuotaForge.exe`、`quotaforge-backend.exe`、`frontend-dist/`、`WebView2Loader.dll`。直接双击 `QuotaForge.exe` 即可运行（需要系统已安装 WebView2 Runtime，Windows 11 默认自带）。
- **NSIS 安装包**：本机网络无法完整下载 NSIS 工具链（`nsis-3.13.zip` 下载中断），所以未能在本机产出安装包；Tauri 可执行文件与全部打包配置已经就绪，在可访问 GitHub Releases 的环境执行 `npm run desktop:build` 即可生成安装包。

---

## 9. 验证记录

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `cd frontend && npx tsc --noEmit -p tsconfig.json` | 通过（0 error） |
| 生产构建 | `cd frontend && npm run build` | 通过；`dist/` 产出 |
| 单元/组件测试 | `cd frontend && npm test` | **3 个文件，24 项全部通过** |
| 端到端测试 | `cd frontend && npx playwright test` | **2 / 2 通过**（约 40s，含真实后端 + Edge） |
| 截图 | `cd frontend && node scripts/shots.mjs`（可选 `QF_SHOTS_LIVE=1`） | 脚本共可产出 23 张：默认 22 张，`QF_SHOTS_LIVE=1` 增加 1 张实时运行捕获；控制台零错误。另有 1 张桌面窗口实拍（由验收脚本生成） |
| 边车冒烟 | 运行 `node scripts/build-sidecar.mjs` 生成边车 + 独立启动 | 脚本成功生成 35.5 MB 边车；另对发布目录内的 29 MB 边车实测 `/api/health`、`/`（SPA HTML）、`/api/providers` 均正常 |
| 桌面便携版 | 运行 `.venv\Scripts\python.exe scripts\desktop-acceptance.py` 对 `frontend/release/QuotaForge-win-x64/` 做真实启动验收 | **PASS**，详见 §9.2 |

### 9.1 Playwright 端到端覆盖

1. **从空工作区到交付**：一键模拟团队 → 原生表单式新建本地 Git 项目 → 生成并确认任务计划 → 轮询真实任务全部落至待审批 → 协作台加载真实事件流 → 事件类型筛选/搜索/重置 → 检查器批准合并（含确认弹窗、校验 `done + merged_at`）→ 底部输入创建后续任务（校验落库字段与来源说明）。
2. **全局交互**：`Ctrl+K` 命令面板导航与主题命令（深/浅切换）→ 任务看板与依赖图渲染 → 协作台多会话标签页与自动滚动开关 → 平台添加 Codex 账号并验证「未知 / 平台不支持实时查询」→ 成果树预览 Markdown / SVG 图片 / 代码 → 用量单位隔离与 UI 补录 → 设置关闭人工审批弹出二次确认并可取消、恢复保存 → 校验后端运行时设置。

### 9.2 桌面便携版实测结果

对最终发布目录 `frontend/release/QuotaForge-win-x64/` 的真实启动验收（`QuotaForge.exe` 为最终 Rust 发布构建，边车为 PyInstaller 打包的当前后端快照）：

- **启动与生命周期**：`QuotaForge.exe` 启动后自动拉起 `quotaforge-backend.exe`（Python 边车），`GET /api/health` 返回 `status: ok / version 0.5.0 / bind 127.0.0.1:8765`；窗口导航到 `http://127.0.0.1:8765/`（同源 SPA），`desktop.log` 记录 `backend ready = true` 与 `window navigated to loopback SPA`。
- **真实界面**：原生 Windows 标题栏（应用图标 + `QuotaForge` + 最小化/最大化/关闭）内渲染出控制中心，见 `docs/screenshots/desktop-window.png`（屏幕截图按窗口矩形裁剪，无后期合成）。
- **远程来源 IPC 与原生文件夹选择**：通过 WebView2 DevTools 协议检查运行中的窗口页面：`document.title = QuotaForge · AI 团队开发调度台`、`h1 = 控制中心`、`window.__TAURI_INTERNALS__` 可用；调用 `reveal_path` 对不存在路径返回真实错误「路径不存在：Z:\definitely-missing-qf-path」；调用 `plugin:dialog|open` 后系统真实弹出标题为「选择本地文件夹」的 `#32770` 原生对话框，关闭对话框后 Promise 以 `null` 正常结束（无权限拒绝）。
- **窗口行为**：初始外框 1456×939（客户区 1440×900）；最大化后铺满 1920×1080 屏幕工作区；还原后恢复 1456×939；`MoveWindow` 到 1280×760 后外框为 1280×760；最小化 `IsIconic = true`、还原后可见；以上均通过 Win32 API 对真实窗口实测。
- **关闭清理**：发送 `WM_CLOSE`（与点击标题栏关闭等价）后，`QuotaForge.exe`、`quotaforge-backend.exe`、`msedgewebview2.exe` 全部退出，8765 端口关闭；日志显示 `sidecar job terminated: true`、`[backend] exited: Some(1)`。
- **环境说明**：当前受控自动化环境会阻止 WebView2 自带沙箱启动（会产生 Crashpad minidump），因此验收启动时传入 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--no-sandbox` 并使用独立 `WEBVIEW2_USER_DATA_FOLDER`；该参数仅用于本次沙箱环境验收，**没有写入应用默认配置**，正常桌面环境应保留 WebView2 沙箱。构建产物未做代码签名。

---

## 10. 未完成功能与已知限制

1. **English 界面**：未交付。设置中的语言项为只读并明确说明原因，不做半翻译切换。
2. **自动更新**：未接入更新通道；关于页明确标注，不提供假「检查更新」按钮。
3. **后续任务的真实前置依赖**：现有手动创建任务接口会忽略 `depends_on`（仅计划生成的任务保留 DAG 依赖）。协作台输入区因此创建**独立任务**，并在描述中写入「来源任务：T-x」，界面不宣称存在后端未落库的依赖。需要真实依赖时，请先通过计划生成任务，或在计划草稿中编辑依赖。该限制属于后端接口约定，本工作流未修改后端。
4. **重新分配角色**：仅在任务状态允许编辑时可用（待规划、待执行、返工、暂停、额度不足、阻塞、失败）；执行中/审计中/待审批任务需先暂停或取消，按钮禁用并说明原因。
5. **Git 基线与并行后端提交**：本工作区初始没有 `.git`，由本工作流初始化本地仓库：先在 `main` 上提交既有文件基线 `587bb78`，再切出 `feat/desktop-workbench`。并行工作的后端对话随后在同一分支上提交了 `8464dbf feat(backend): orchestration engine, ...`；本工作流的前端提交位于其之上，未改写或回退该后端提交，也未修改其任何 `backend/` 文件。审计时可用 `git log --oneline main..feat/desktop-workbench` 分别查看两个提交。
6. **真实平台**：本机没有 `codex` / `codebuddy` CLI 与真实 API Key；真实平台的连接、额度与执行未验证，界面按后端能力标记显示为未知/不支持实时查询。演示与截图全部使用 Mock 平台。
7. **成果预览**：后端单文件上限 4 MB；界面最多渲染 4000 行（超出截断并提示可复制完整内容）；二进制文件显示不支持预览；PDF 等不提供内嵌渲染。
8. **用量范围**：`/api/usage/records` 最多返回 500 条；「全部记录」仅指这 500 条中未按时间截断的部分，趋势图最多回溯 60 天；页面已明示。
9. **通知/系统托盘**：未实现托盘常驻、系统通知或开机自启。
10. **NSIS 安装包**：配置（`targets: ["nsis"]`、`currentUser` 安装模式、简中/英文语言）已就绪，但本机下载 `nsis-3.13.zip` 中断导致 `tauri build` 的打包阶段失败；已通过 `tauri build --no-bundle`（并验证等价的 `cargo build --release`）产出便携可执行版并在 `frontend/release/QuotaForge-win-x64/` 验证通过。在可访问 GitHub Releases 的环境执行 `npm run desktop:build` 即可补齐安装包。
11. **桌面 IPC 远程来源**：已验证生产页面在 `http://127.0.0.1:8765` 时 `window.__TAURI_INTERNALS__` 可用、原生文件夹对话框与 `reveal_path` 可调用；若后续修改后端端口，需要同步更新 `capabilities/default.json` 的 `remote.urls` 与 `src-tauri/src/lib.rs` 中的端口常量。
12. **未做的测试**：未做屏幕阅读器实测、完整 WAI-ARIA 键盘遍历审计、不同 DPI 缩放（125% / 150% / 200%）的像素级对比、macOS/Linux 打包、NSIS 安装/卸载流程测试；桌面验收在受控环境的 WebView2 沙箱限制下使用了启动参数 `--no-sandbox`（见 §9.2），未在普通用户桌面环境再次双击验证。

---

## 11. 分支与差异

- 基线：`main` = `587bb78 chore: capture existing backend baseline`（本地初始化仓库时记录的原仓库文件）。
- `feat/desktop-workbench` 上已有并行后端工作流的提交 `8464dbf feat(backend): orchestration engine, provider adapters, security hardening, tests and docs`（本工作流未改动其内容）。
- 本工作流的前端提交位于 `8464dbf` 之后，改动范围：
  - `frontend/`（前端源码、测试、桌面 Tauri 工程、构建配置；`frontend/release/` 与 `src-tauri/binaries/*.exe` 被忽略，构建产物保留在本地磁盘）
  - `docs/FRONTEND-DESKTOP.md`
  - `docs/screenshots/`（24 张真实截图，含 Tauri 原生窗口实拍）
  - `scripts/seed-demo.mjs`、`scripts/build-sidecar.mjs`
  - `.gitignore`（忽略依赖、构建产物、边车二进制与发布目录）
- 未修改 `backend/`（其 `requirements.txt`、`pyproject.toml` 的 `greenlet` 增补来自后端工作流，并已包含在 `8464dbf` 中）。
- 审计与合并建议：`git diff main...feat/desktop-workbench --stat`；本分支等待用户审计与确认后再合并，未自动合并 `main`，未推送远程。

---

## 12. 截图索引（`docs/screenshots/`）

| 文件 | 说明 |
| --- | --- |
| `dashboard.png` / `light-dashboard.png` | 控制中心（深 / 浅） |
| `projects.png` | 项目工作台：Git 状态、当前工作、最近成果、历史交付、隔离工作区 |
| `team.png` / `team-templates.png` / `team-prompt.png` / `team-versions.png` | AI 团队：角色列表与配置、模板预览、提示词、版本历史 |
| `providers.png` | 平台与账号：能力矩阵、额度未知/模拟标记、凭据安全提示 |
| `tasks.png` / `tasks-board.png` / `tasks-dag.png` | 任务列表、五列看板、依赖图 |
| `collab.png` / `collab-live.png` / `light-collab.png` | 协作台：事件流、运行中实时捕获、浅色 |
| `artifacts.png` / `artifacts-art.png` / `artifacts-code.png` | 成果中心：Markdown、SVG 美术资源、代码与验证报告 |
| `usage.png` / `light-usage.png` | 用量与资源：分单位汇总、趋势、台账 |
| `settings.png` / `light-settings.png` | 设置：分类与主题 |
| `light-tasks.png` / `light-team.png` | 浅色任务列表与 AI 团队 |
| `desktop-window.png` | **Tauri 2 原生 Windows 窗口实拍**：便携版 `QuotaForge.exe` 启动后加载的空白控制中心（原生标题栏与窗口按钮可见） |
| `workbench.png` / `light-workbench.png` | **四区工作台**：左侧项目/文件树/会话、中间多标签、右侧 AI 团队、底部终端标签（深 / 浅） |
| `workbench-monaco.png` / `light-workbench-monaco.png` | Monaco 代码编辑：Python 语法高亮与 `qf-dark/qf-light` 主题 |
| `workbench-changes.png` | 右侧「代码变更 · 工作区」只读视图（分支、提交、diff、只读说明） |
| `workbench-terminal.png` / `light-workbench-terminal.png` | 底部真实交互式终端（xterm + 后端 PTY，WinPTY / cmd.exe） |
| `workbench-tests.png` | 「测试结果」标签在守卫白名单内运行真实命令并输出结果 |
| `workbench-right-review.png` | 右侧「审查结果」：真实验证报告与结论 |
| `quota-center.png` / `light-quota-center.png` | 统一额度中心 · 总览 |
| `quota-accounts.png` / `quota-platforms.png` | 账户与额度（Codex 窗口 / WorkBuddy 积分 / 来源状态）、平台能力 |
| `quota-trend.png` / `light-quota-trend.png` | 历史趋势：按天聚合、7 天窗口补空日、估算/模拟图例 |
| `quota-records.png` / `quota-snapshots.png` | 明细记录与快照 |
| `extensions.png` | 扩展中心：MCP / Skills / 连接器均诚实标注「需要后端接口」 |
| `delivery.png` | 交付中心：待审批/已交付/待合并/成果统计与真实任务操作 |
