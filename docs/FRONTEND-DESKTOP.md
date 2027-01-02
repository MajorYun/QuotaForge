# QuotaForge 桌面端前端：设计、开发与打包说明

> 2026-12-30 更新见 [Windows 验收记录](WINDOWS-ACCEPTANCE.md)。下文早期里程碑的完成情况以该记录为准。

> 分支：`feat/desktop-workbench`（基于现有后端基线提交 `587bb78` 创建；第一阶段只修改 `frontend/`、`docs/screenshots/`、`docs/FRONTEND-DESKTOP.md`、`scripts/seed-demo.mjs`、`scripts/build-sidecar.mjs` 与 `.gitignore`。第二阶段（见 §6.5）在此基础上新增四区工作台、统一额度中心、扩展中心、交付中心，并只新增/修改本人负责的后端接口 `api/terminal.py`、`services/terminal.py`、`api/git_ext.py`、`api/quota.py`、`tests/test_workbench_ext.py`；其余后端文件由并行后端工作流维护。第三阶段（见 §6.6）新增「能力中心」（专家 / Skills / 插件与连接器 / 开发工具）与「安全中心」；随后按用户要求补齐剩余后端接口并完成前端接入（见 §6.7）：托管技能全生命周期、连接器授权与测试、扩展目录与安装、Git 写操作、Python pdb 调试桥、来源版本差异 / 回滚 / 文件清单；并重建桌面便携版使其包含全部页面。）

---

## 1. 交付概览

| 项目 | 结果 |
| --- | --- |
| 前端技术栈 | React 18 + TypeScript 5.6 + Vite 5 + Tailwind CSS 3.4 + TanStack Query / Virtual + Monaco Editor + xterm.js |
| 设计系统 | 「Graphite Forge」深色默认 + 完整浅色 + 跟随系统；统一 token、组件与状态样式 |
| 页面 | 控制中心、项目工作台、AI 团队、平台与账号、任务（列表/看板/依赖图）、实时协作台、成果中心、用量与资源、设置、四区工作台（`/workbench`）、统一额度中心（`/quota`）、扩展中心（`/extensions`）、交付中心（`/delivery`）、能力中心（`/capabilities`，四模块：专家 / Skills / 插件与连接器 / 开发工具）、安全中心（`/security`） |
| 实时数据 | REST + 单条全局 WebSocket（`/api/ws`）+ 终端 WebSocket（`/api/ws/terminal`）；事件批处理、查询失效合并、断线重连与游标补洞 |
| 桌面容器 | Tauri 2（原生窗口、WebView2、内置后端边车、原生文件夹/多文件选择、退出时结束后端进程） |
| 可运行版本 | `frontend/release/QuotaForge-win-x64/` 便携版（`QuotaForge.exe` + 新后端边车 + 新前端资源，已含能力中心 / 安全中心 / 技能管理 / 连接器 / 扩展目录 / Git 写操作 / 调试） |
| 自动化测试 | 类型检查通过；构建通过；vitest 61 项通过（6 个文件）；Playwright 端到端 8 条通过（工作台 2 + 能力中心/安全中心 3 + 平台扩展 3）；后端 pytest 全量 142 项（单进程 140 通过；2 项受沙箱批量删除守卫与 basetemp 路径假设影响，分文件单跑通过，见 §6.7.4）；运行时巡检（`cap-smoke.mjs`，深/浅）零错误 |
| 真实截图 | `docs/screenshots/` 共 80 张（深色、浅色、交互态、实时捕获、四区工作台、统一额度中心、扩展与交付、能力中心、安全中心、连接器与扩展目录、来源版本历史，以及桌面原生窗口；全部由真实前端 + 真实本地后端运行产生） |
| 后端交接 | `docs/BACKEND-HANDOFF-capability-security.md`（后端工作流已审查并统一实现）；新增接口契约见 `docs/API.md` §6.5 |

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

## 6.6 第三阶段：能力中心与安全中心

第三阶段在既有桌面程序上新增一级导航「能力中心」（`/capabilities`，含专家 / Skills / 插件与连接器 / 开发工具四个模块）与「安全中心」（`/security`）。**本阶段之后已按用户要求暂停所有后端开发**：前端只调用已约定接口，未实现能力一律标注「需要后端接口」，不发送伪请求、不伪造成功状态。后端草稿文件、缺失接口与联调需求见 `docs/BACKEND-HANDOFF-capability-security.md`。

### 6.6.1 导航与入口

- 侧栏「配置与资源」分组：`AI 团队 → 能力中心 → 安全中心`（`Blocks` / `ShieldCheck` 图标）；顶栏 `ROUTE_TITLE` 收录 `/capabilities`、`/security`；`/capability` 旧路径重定向到 `/capabilities`。
- 命令面板新增「能力中心 · 专家管理」「能力中心 · 开发工具」「安全中心」，支持深链查询串（`/capabilities?tab=plugins` 等）。
- 能力中心支持深链：`?tab=experts|skills|plugins|devtools`、`?team=&role=`（跳转并选中对应专家）。
- 路由：`frontend/src/App.tsx`；页面：`pages/capability/CapabilityCenterPage.tsx`、`pages/SecurityPage.tsx`。

### 6.6.2 能力中心 `/capabilities`

四个 `role=tab` 标签页带计数（专家数 / Skills 总数 / MCP 服务器数 / 开发工具 可用·总数），右上角展示 `来源待审核 N · 风险 M`（来自 `GET /api/security/overview`）与后端 `实时在线 / 连接中 / 离线` 状态。

**专家管理**（`components/capability/ExpertPanel.tsx` + `ExpertForm.tsx`、`PromptTab.tsx`、`SkillScope.tsx`）

- 12 个分类（产品、架构、前端、后端、UI/UX、美术、测试、安全、运维、数据库、写作、学术科研；从 `GET /api/experts/categories` 读取，无内置模板的分类标注「无内置模板」）；搜索、收藏筛选。
- 专家列表当前由后端 6 条内置模板构成（`team_roles` 为 0）；支持新建 / 编辑 / 复制 / 删除（`POST/PATCH/DELETE /api/experts`、`POST /api/experts/{id}/duplicate`）、收藏（`POST /api/roles/{id}/favorite`）；名称必填错误即刻内联显示（`aria-invalid` + `role=alert`）。
- 详情页签：配置（领域分类、模型与账户、工具权限复选 + 自定义工具、推理强度、预算上限、最大并发 1–16）、提示词（Monaco 编辑 + 保存生成新版本 + 版本对比：`lineDiff` LCS 行级差异，空提示词为 0 行，正确给出 `+N/-0`）、领域 · 工具 · 参数（`DomainTab`）。内置模板的「编辑」按钮禁用并说明原因，需先复制为自定义专家或到 AI 团队创建角色；自定义工具（含 `mcp:` / `skill:` 引用）以可移除 chip 显示（修复了此前 `mcp:` 前缀被过滤导致「添加」看似无效的问题）。
- 选中逻辑：新建 / 复制成功后等待列表刷新再选中新专家（修复了旧列表触发选中重置、详情停留在第一个模板的竞态）。
- 版本快照与对比：`PATCH /api/experts/{id}` 现在会写入 `RoleVersion` 快照，提示词页可展开版本表并「与最新对比」（E2E 验证 v1 → v3 差异）。
- 未实现：专家-技能绑定写入、团队分工编辑、版本回滚 —— `UnavailableAction` 禁用态 + 「需要后端接口」提示；草稿编辑不伪造保存。

**Skills**（`SkillsPanel.tsx`）

- 7 个分类（从清单数据归类），只读清单来自 `GET /api/skills`（当前 `impeccable`、`openai-docs`），展示说明 / 场景 / 示例 / 来源 / 版本 / 许可证 / 依赖 / 支持平台，以及后端 `capabilities` 能力矩阵（`read`、`read_file`、`attachments`、`enable_scope` 可用；写入与安装/导入/导出/更新/回滚/卸载为 `unavailable`）。
- **SKILL.md 原文与附件（已联调）**：`GET /api/skills/{key}/file?path=` 读取本机真实技能目录（仓库或用户技能目录）内的 UTF-8 文本文件，Monaco 只读预览并显示大小与 `sha256` 前缀；`GET /api/skills/{key}/attachments` 列出目录内真实文件元数据（`skill_md / script / doc / config / asset`、大小、sha256），点击附件切换预览。本机未安装该技能时后端返回 404，界面如实显示「无法读取 SKILL.md 原文 + 后端原因」，不展示占位原文。
- 「启用范围」面板按专家只读展示当前绑定（来自专家 `allowed_tools` 中的 `skill:`），写入 `PUT /api/skills/{key}/scope` 仍未提供；编辑 SKILL.md、安装 / 导入 / 导出 / 更新 / 回滚 / 卸载以禁用 chip 呈现，不发送请求。

**插件与连接器**（`PluginsPanel.tsx`）

- MCP 服务器列表（`GET /api/extensions/mcp`，含 `status`：未安装 / 未授权 / 已连接 / 故障 / 不支持 / 未知），支持注册（`POST /api/extensions/mcp`）、修改、删除、真实握手测试（`POST /api/extensions/mcp/{id}/check`，返回协议版本与工具清单，已用 `tests/fake_mcp_server.py` 实测 `echo/add`、`2025-06-18`）。
- **绑定可信来源（`source_id`，已联调）**：注册表单可选「绑定可信来源」（打开表单时重新读取来源列表；无来源时提示先到安全中心登记），并可取消「注册后立即启用」以「已停用」状态登记待审核来源。详情展示绑定的来源名称与实时 `source_state`；启用未审核来源会被后端拒绝并弹出后端原因（除非存在有效 `source.enable` 审批）。
- 连接器（GitHub、Playwright、官方文档、数据库、浏览器、设计工具、搜索、科研数据等分类）当前 `extensions/summary.connectors = unavailable`，全部标注「需要后端接口」「未安装 · 未授权」，无启用开关。
- 状态区分：未安装 / 未授权 / 已连接 / 故障 / 不支持；MCP 已启用但未验证在安全中心「异常提醒」中单列并可跳转检查。

**开发工具**（`DevToolsPanel.tsx`）

- 能力矩阵来自 `GET /api/devtools`（11 项：`git readonly`、`build guarded`、`debug unavailable`，其余 available）：文件树、代码编辑、终端、搜索、Diff、Git、Worktree、编译、调试、测试、日志；不可用项显示「不可用」与原因。
- `Agent 工作台` 区块展示实际调用工具、状态、退出码、用量、测试结果；`本次调用能力` 与 `资源消耗与测试结果` 区块汇总按任务加载的 Skills 与资源消耗；断线时顶部横幅提示（保留上次数据）。
- 调试（`debug: unavailable`）与 Git 写操作以禁用态标注，不伪造结果。

### 6.6.3 安全中心 `/security`

数据来自 `GET /api/security/overview`、`/api/security/sources`、`/api/security/events`；**安全权限的强制校验由后端负责，前端只做展示与交互**（页面与交接文档均明示）。

- **扩展安全总览**：6 态来源计数（内置可信 `trusted_builtin` / 已审核 `reviewed` / 待审核 `pending` / 风险发现 `risk` / 来源未知 `unknown` / 已禁用 `disabled`），`honesty` 三条说明原样展示——签名「未核验不代表安全或已签名」；扫描「扫描通过不等于绝对安全」；可信依据「不以下载量、星标或第三方安全徽章作为可信依据」。全站不出现脱离否定的「绝对安全」表述。
- **异常提醒**：待审核 / 风险 / 来源未知来源列表 + 未验证 MCP（已启用但未验证，可跳转能力中心检查）与已停用 MCP。
- **可信来源白名单**：`SourceTable` 支持状态筛选与按风险排序；每行展示来源仓库、发布者、版本 / commit、校验值、签名状态（`signature_state=unknown` 统一显示「未核验」）、最近审核时间、版本锁定、依赖列表、声明权限。提供 审核通过（待审核 / 风险发现 / 来源未知，对应后端 `pending/unknown/risk → reviewed`；已禁用需先重置）/ 重置 / 锁定 / 解锁 / 紧急停用 / 撤销信任，以及展开详情内的 **隔离处置**（`POST /api/security/sources/{id}/quarantine`，立即阻止启用并锁定、审计 `source.quarantine`/`blocked`）操作，确认弹窗二次确认；后端自带 `trusted_builtin` 标注「仓库自带」，不可停用/隔离。
- **来源登记**（`SourceForm`）：名称 / 类型（extension / skill / connector / mcp / plugin）/ 仓库 / 发布者 / 版本 / commit / 校验值 / 签名 / 依赖 / 备注 / 版本锁定；权限预设 9 项（文件读写、网络读写、命令执行、连接器、凭据读取、项目范围、敏感操作）+ 自定义权限键；提交 `POST /api/security/sources`，新来源固定进入「待审核」（`signature_state=unknown`、`scan_state=not_run`），空名内联报错。
- **权限清单**：汇总各来源声明权限；按类别列出 6 类权限的当前执行口径（文件 后端强制 / 网络 需要后端 / 命令 受守卫 / 外部连接器 需要后端 / 项目范围 后端强制 / 敏感操作 后端审批 `(action, target, scope)` 精确匹配）。
- **操作审批（已联调为真实审批）**：`ApprovalDialog` 提交 `POST /api/security/approvals` 创建 `pending` 审批；动作下拉来自后端 `GET /api/security/approvals` 的 `actions`（`source.enable / mcp.enable / extension.install / tool.run`），字段为 `target`（必填，空则内联 `role=alert` 报错）、`scope`（global / project / task）、`risk`（low / medium / high）、`requested_permission`、`reason`。页面展示 `approval_counts`（待批准 / 已批准 / 已拒绝 / 已过期）与「待处理审批」列表（显示 `reason` 由后端脱敏后的 `***REDACTED***`），支持 **批准 / 拒绝**（`POST /api/security/approvals/{id}/decide`，二次确认，写入审计 `approval.approve` / `approval.reject`）。
- **审计导出（服务端）**：`AuditLog` 的「导出当前筛选（服务端 CSV）」调用 `GET /api/security/events/export?format=csv&kind&severity&query&limit=1000`；因 `fetch().text()` 会剥离 UTF-8 BOM，前端在下载前补回 BOM；后端不可用时回退为本地导出当前页（已脱敏数据 + 公式注入转义）。
- **仍未提供后端接口**：更新差异对比（`GET /api/security/sources/{id}/diff`）、来源版本回滚、来源文件清单 —— `UnavailableAction` 标注「需要后端接口」；页面提供 5 步异常处置有序指引（含隔离处置与紧急停用）。
- **审计日志与刷新**：`紧急停用 / 撤销信任 / 隔离处置 / 审批决策 / 提交审批` 成功后会失效并重新拉取安全总览、可信来源、审计日志与审批查询；`AuditLog` 支持按事件类型 / 级别 / 关键字筛选（后端 SQL 过滤，列表最多读取最近 400 条），分页 25 条；列：时间 / 类型 / 级别 / 动作 / 对象 / 详情 / 操作者 / 范围 / 结果；展示「由后端脱敏（`redact()`）」说明，敏感值如 `sk-live-…` 已为 `***REDACTED***`。
- 加载 / 空 / 失败后保留上次数据 / 断线 / 审核 / 审批 / 不支持 状态均有独立呈现；`overviewQuery.isError && overview` 时提示「安全总览刷新失败（保留上次数据）」。

### 6.6.4 诚实标注规范与未实现能力

- 统一组件 `components/capability/common.tsx`：`ReviewStateBadge`（6 态 + 未知态回退）、`SignatureBadge`（未核验 / 签名已核验）、`UnavailableAction`（`aria-disabled="true"`、`title` 含原因说明、不可聚焦触发、渲染为非 `<button>`，支持图标组件与图标元素）、`StateBadge`、`NeedBackendBanner`、`CapabilityPill` 等。
- 视觉 token 沿用「Graphite Forge」：`bg-success-soft / bg-danger-soft / bg-warn-soft / bg-info-soft / bg-violet-soft / bg-accent-soft`、`text-success/danger/warn/info/violet/mock`；嵌入模式两栏 `lg:grid-cols-[300px_minmax(0,1fr)]`。
- 无障碍：能力中心模块标签与专家详情标签遵循 WAI-ARIA tabs 模式（`role=tablist/tab/tabpanel`、`aria-controls/aria-labelledby`、roving `tabIndex`、`←/→/Home/End` 键盘切换并跟随焦点）；专家表单错误以 `aria-invalid` + `aria-describedby` + `role=alert` 即时提示。
- **原交接文档 §3 的 19 项缺失能力中已有 6 项由后端实现并完成前端联调**：SKILL.md 原文读取（只读，`/file`）、附件清单（`/attachments`）、操作审批后端策略（`/approvals` 创建 / 列表 / 决策，含 `source.enable` 在 MCP 启用处的强制校验）、来源隔离处置（`/quarantine`）、服务端审计导出（`/events/export`）、MCP 绑定可信来源（`source_id` + `source_state`）；另有 §4 的专家版本快照（`PATCH /api/experts` 写 `RoleVersion`）也已实现并接入。

### 6.6.5 第三阶段验证记录

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `cd frontend && npx tsc -p tsconfig.json --noEmit` | 通过（0 error）；`--noUnusedLocals` 检查第三阶段文件无未使用项 |
| 生产构建 | `cd frontend && npm run build` | 通过；`index` 727.77 kB（gzip 204.59 kB），`editor` 14.92 kB，无 7MB worker chunk |
| 单元测试 | `cd frontend && npm test` | **6 个文件，61 项全部通过**（`lib/capabilityUtils.test.ts` 11 项、`components/capability/common.test.tsx` 15 项，新增自定义工具 chip 用例） |
| 运行时巡检 | `node frontend/scripts/cap-smoke.mjs`（`QF_THEME=dark` 与 `light`，隔离后端 8877 + Vite 5175） | 深/浅均 `RESULT: PASS (0 failed assertions, 0 errors)`；断言 50+ 项，各产出 16 张截图（`requestfailed` 忽略路由切换取消的 `net::ERR_ABORTED` 分块请求） |
| 端到端测试 | `cd frontend && npx playwright test` | **5 / 5 通过**（约 1.5 分钟；工作台 2 条 + 第三阶段 3 条，见 §9.1） |

第三阶段 E2E（`frontend/e2e/z-capabilities.spec.ts`，隔离后端 8876 + Vite 5174 + 全新数据目录）：
- 专家：模块标签键盘导航 → 新建校验（空名即时 `aria-invalid` + alert）→ 创建自定义专家（分类 / 工具 / 自定义 `mcp:` 工具 / 并发 / 预算）→ API 校验落库 → 编辑并自增版本 → 详情标签键盘导航 → Monaco 编辑提示词并保存 → 版本快照表与 `v1 → v3` 差异对比 → 复制 → 确认删除 → 收藏与「只看收藏」筛选。
- Skills / 插件 / 开发工具：只读清单与禁用能力 chip、真实 `SKILL.md` 预览（`sha256` 前缀 + 附件列表含 `SKILL.md`）、本机未安装技能时的诚实 404 提示、启用范围面板；`fake_mcp_server.py` 注册 MCP（绑定已审核来源 `source_id`、勾选立即启用）→ 测试连接（协议 `2025-06-18`、工具 `echo`/`add`）→ 保存 → 详情显示来源绑定与 `已审核` → 连接测试 → 停用后检查禁用 → 启用 → 删除；开发工具矩阵「不可用 / 需要后端接口」。
- 安全中心：honesty 三条原句、6 态计数、登记来源（空名内联 + 表单报错双 alert）、待审核行（未核验 / 校验值 / 依赖 / 权限）→ 展开详情（依赖、权限、`更新差异对比` 禁用）→ 审核通过 → 锁定 / 解锁 → 详情内 **隔离处置** 确认 → 已禁用并锁定 → 重置为来源未知 → 对未知来源再次审核通过 → 紧急停用确认 → 重置；**操作审批** 提交 `source.enable`（`reason` 含 `sk-live-…`，待处理列表与接口回读均为 `***REDACTED***`）→ 批准（后端 `state=approved`）→ 再提交 `mcp.enable` 并拒绝（`state=rejected`）；通过 API 写入含令牌的审计事件 → 审计日志筛选 `approval` 看到 `approval.approve` / `approval.probe` 与 `***REDACTED***` → **服务端 CSV 导出**（BOM、后端表头 `id,at,kind,…`、`approval.approve`、无明文令牌）→ 服务端搜索 → 命令面板深链回安全中心。

> 规格文件按 `z-capabilities.spec.ts` 命名：同一次 Playwright 运行共享一个隔离后端，`workbench.spec.ts` 先以空工作区运行（断言首次引导与「6 个角色」），第三阶段规格随后在同一数据上运行；它也可单独运行（无团队时通过 API 创建）。规格不删除共享团队（后端 SQLite 未启用外键级联，删除团队会遗留孤儿角色并被重建团队复用 id），仅清理自己创建的 MCP 服务器与自定义专家。

巡检脚本 `frontend/scripts/cap-smoke.mjs` 环境变量：`QF_BASE`（默认 5175）、`QF_API`（8877）、`QF_OUT`（默认 `../.tmp/cap-shots`）、`QF_THEME`（`dark` / `light`）、`QF_SHOTS`（是否截图）。巡检流程：能力中心 4 标签与专家详情、Skills 只读与启用范围、MCP 列表/详情/注册与测试连接、开发工具能力矩阵；安全中心总览与 honesty 原句、来源展开与权限/依赖、空名校验、来源登记 → 待审核 → 审核通过、审批弹窗校验 → 提交真实审批并在待处理列表批准（回读 `GET /api/security/approvals?state=approved` 校验）、审计日志筛选与服务端 CSV 导出（`***REDACTED***`、无明文 `sk-live-`）、扩展中心迁移说明与命令面板深链。

> 隔离数据写入提示：第三阶段一次调试中，未显式设置 `QF_DATA_DIR` 启动的后端把演示数据写入了默认 `%USERPROFILE%\.quotaforge\quotaforge.db`（新增 9 条 `trusted_sources`、20 条 `security_audit_events`、1 个 `mcp_server` `fake-tools`，**未删除任何既有数据**）。此后所有巡检与截图均使用隔离目录 `.tmp/cap-data`。如需清理该默认库中的演示记录，可由用户或后端 Agent 自行处理。

---

## 6.7 平台扩展补齐：托管技能、连接器、扩展目录、Git 写操作与调试（2026-12-30）

用户要求把「便携版重建」与「剩余未提供后端接口」两件事一起执行：后端按 `docs/API.md` §6.5 补齐缺失接口（迁移 `9d4e6f8a1b23`），前端完成对应界面与联调，随后重建桌面便携版。

### 6.7.1 后端新增（本人本轮实现）

- 新服务：`services/skill_manager.py`（托管技能安装 / zip 导入导出 / 更新 / 回滚 / 卸载 / 写文件（sha256 冲突检测 + 版本快照）/ 版本差异 / 启用范围 / 专家技能绑定）、`services/connectors.py`（7 类连接器目录、SecretStore 授权、真实探测、声明工具）、`services/extension_catalog.py`（可信来源目录 + 审核状态强制的安装与卸载）、`services/debug_session.py`（真实 `python -m pdb` 子进程桥接，atexit 清理）。
- 新路由：`api/devtools_ext.py`（调试 start / command / stop / session）；扩展 `api/capability.py`（`/api/skills/{key}/file|versions|diff|update|rollback|scope|export`、`/api/skills/install|import`、`DELETE /api/skills/{key}`、`PUT /api/experts/{id}/skills`）、`api/extensions.py`（MCP 版本 / 差异、catalog / install / installed、connectors 授权 / 测试 / 工具 / 撤销）、`api/security.py`（来源 versions / diff / rollback / files）、`api/git_ext.py`（stage / commit / push / pr，全部要求 `confirm=true` 并写审计）。
- 新表：`skill_records`、`skill_versions`、`skill_scopes`、`mcp_versions`、`trusted_source_versions`、`connectors`、`extension_installs`；`PATCH /api/security/sources/{id}` 扩展可编辑来源元数据；`devtools` 中 `debug` → `available`、`git` → `guarded`；`extensions/summary.connectors` → `available`。
- 测试：`backend/tests/test_platform_ext.py` 8 项（托管技能全生命周期、zip-slip / Git 安装、连接器、目录安装与审核强制、来源版本回滚、MCP 版本差异、Git 写、pdb 调试）；全量 `pytest` 共 142 项，单进程 140 通过，2 项为沙箱环境因素（见 §6.7.4），分文件运行均通过。

### 6.7.2 前端接入

- **Skills**（`SkillsPanel.tsx` 重写 + `SkillScope.tsx` 可编辑 + `DiffViewer.tsx` + `SkillBindingTab.tsx`）：安装（Git / 本机目录）、zip 导入 / 导出、更新、卸载、Monaco 编辑 SKILL.md 并保存（`expected_sha256` 冲突检测 + 版本快照）、版本历史与差异（vN → 当前）、回滚（确认弹窗）、可编辑启用范围（勾选专家 / 项目并保存，后端同步 `skill:<key>` 到角色 `allowed_tools`）；内置只读技能导出后可重新导入为托管技能再编辑。
- **专家**：`ExpertPanel` 新增第三页签「Skills 绑定」（`PUT /api/experts/{id}/skills`；模板需先复制）；修复新建 / 导入后选中被旧列表覆盖的竞态。
- **插件与连接器**（`PluginsPanel.tsx` + `ConnectorsPanel.tsx` + `CatalogPanel.tsx`）：新增「MCP 服务器 / 连接器 · 扩展目录」切换；连接器列表（授权弹窗、真实连接测试、工具展开、撤销授权、状态徽章）；扩展目录（仅 `reviewed / trusted_builtin` 可安装，安装弹窗按 `skill / mcp / extension / plugin` 分支）与已安装列表（卸载）；MCP 详情新增「配置版本与差异」。
- **安全中心**：`SourceTable` 详情内「版本对比与回滚」「来源文件清单」改为真实按钮；新增 `SourceHistoryDialog`（版本快照、双版本差异、回滚元数据（不改审核 / 锁定状态）、审计 `source.rollback`）与 `SourceFilesDialog`；移除已不存在的「仍未提供后端接口」列表。
- **Git 写操作**（`RightPanel.tsx` ChangesTab）：工作区视图新增「暂存全部更改」、提交说明 + 提交（确认弹窗）、推送（确认弹窗）、创建 PR（标题 / 描述弹窗，调用 `gh`）；全部带真实错误提示；`WorkbenchShell` 补挂 `Toaster`（修复工作台内 toast 不显示的问题）。
- **调试**（`DebugSection.tsx` 接入 `DevToolsPanel`）：选择项目与 `.py` 相对路径启动真实 pdb 会话，发送命令（n / s / c / b / p / q 或按钮）、查看输出、退出 / 停止；`python -m pdb` 程序结束回到提示符的行为如实说明。
- 文案同步：`ExtensionsPage`、`CapabilityCenterPage` 与 `SecurityPage` footer 的过时「需要后端接口」表述全部更新；`AuditLog` 提示改为后端 SQL 过滤。

### 6.7.3 便携版重建

- 边车：`QF_TARGET_TRIPLE=x86_64-pc-windows-gnu node scripts/build-sidecar.mjs` → 新 `quotaforge-backend-x86_64-pc-windows-gnu.exe`（含迁移 `9d4e6f8a1b23` 与全部新路由）。
- 桌面壳：在纯 ASCII 镜像 `C://qf-build//frontend` 同步最新 `frontend/` 后执行 `npx tauri build --no-bundle`（Rust 1.88 GNU 工具链 `C://qf-toolchain`，`CARGO_HOME=C://qf-cargo-home`），产出新 `quotaforge-desktop.exe`、内置边车与 `frontend-dist`，复制到 `frontend/release/QuotaForge-win-x64/`。
- 验收：对发布目录运行 `scripts/desktop-acceptance.py`（真实启动、边车就绪、窗口导航、关闭清理）——**PASS**：新边车日志显示迁移 `7c1a9e5d2b04 -> 9d4e6f8a1b23` 已执行，`backend ready = true`，`window navigated to loopback SPA`，关闭后 `sidecar job terminated: true`、8765 端口释放、无残留进程；发布目录中 `QuotaForge.exe` 9,089,024 字节（12-30 12:29）、`quotaforge-backend.exe` 39,587,617 字节（12-30 12:29）、`frontend-dist/assets/index-Dl_A9H0i.js`（790.60 kB）。桌面窗口截图已更新为 `docs/screenshots/desktop-window.png`。

### 6.7.4 本轮验证记录

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| TypeScript | `cd frontend && npx tsc -p tsconfig.json --noEmit` | 通过（0 error）；`--noUnusedLocals` 检查修改文件无未使用项 |
| 生产构建 | `cd frontend && npm run build` | 通过；`index` 790.60 kB（gzip 220.55 kB） |
| 单元测试 | `cd frontend && npm test` | **6 个文件，61 项通过** |
| 端到端测试 | `cd frontend && npx playwright test` | **8 / 8 通过**（约 2.2 分钟；新增 `e2e/z-platform-ext.spec.ts` 3 条，见 §9.1） |
| 后端测试 | `cd backend && ../.venv/Scripts/python.exe -m pytest -q` | 全量 **142 项**：单进程 140 通过；2 项失败均为环境因素 —— ① `test_platform_ext.py::test_skill_import_zip_slip_and_git_install` 在 `install_from_git` 清理含 `.git` 的临时克隆（61 文件）时触发沙箱批量删除守卫（阈值 50，`SystemExit(1)`，`ignore_errors=True` 不捕获）；② `test_security_policy.py::test_skill_files_are_read_only_and_path_jailed` 因该轮把 `--basetemp` 设到仓库与主目录之外的 `C:/qf-pytest-tmp`，`_display_path` 回退为文件名，不满足测试的路径前缀假设。分文件以默认 basetemp 单跑：`test_platform_ext.py` **8 / 8 通过**、`test_security_policy.py` **12 / 12 通过** |
| 运行时巡检 | `node frontend/scripts/cap-smoke.mjs`（`QF_THEME=dark` 与 `light`） | 深 / 浅均 `RESULT: PASS (0 failed assertions, 0 errors)`，各产出 18 张截图 |
| 桌面便携版 | 重建后运行 `scripts/desktop-acceptance.py` | 见 §9.2 |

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

- 运行脚本：`npm run typecheck`、`npm run build`、`npm test`（vitest，jsdom）、`npm run test:e2e`（Playwright，自行启动隔离后端 8876 + Vite 5174 + Edge，不触碰现有数据；包含 `e2e/workbench.spec.ts` 2 条与 `e2e/z-capabilities.spec.ts` 3 条，按文件名顺序共享同一隔离后端）、`node scripts/shots.mjs`（需 8765 后端与 5173 Vite 在运行）。
- 第三阶段巡检：`node scripts/cap-smoke.mjs`（需隔离后端 8877 与 Vite 5175 在运行；`QF_THEME=dark|light`、`QF_OUT`、`QF_SHOTS`；深/浅各 16 张截图）。截图与巡检使用隔离数据 `.tmp/cap-data`、`.tmp/cap-ws`（**请勿对默认 `%USERPROFILE%\.quotaforge` 运行演示播种**）。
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
| 生产构建 | `cd frontend && npm run build` | 通过；`index` 790.60 kB（gzip 220.55 kB） |
| 单元/组件测试 | `cd frontend && npm test` | **6 个文件，61 项全部通过**（见 §6.6.5） |
| 端到端测试 | `cd frontend && npx playwright test` | **8 / 8 通过**（约 2.2 分钟，含真实后端 + Edge；全新迁移链 `initial → … → security approvals / mcp source binding → skill management / version snapshots / connectors / extension installs` 通过） |
| 第三阶段单元测试 | `cd frontend && npm test` | **6 个文件，61 项通过**（见 §6.6.5） |
| 第三阶段端到端 | `cd frontend && npx playwright test z-capabilities.spec.ts z-platform-ext.spec.ts` | **6 / 6 通过**；与工作台规格同跑 **8 / 8**（见 §9.1） |
| 后端测试 | `cd backend && ../.venv/Scripts/python.exe -m pytest -q` | 全量 **142 项**（单进程 140 通过，2 项为沙箱守卫 / basetemp 路径假设所致，见 §6.7.4） |
| 第三阶段巡检 | `node frontend/scripts/cap-smoke.mjs`（深/浅） | `RESULT: PASS (0 failed assertions, 0 errors)` × 2（见 §6.6.5） |
| 截图 | `cd frontend && node scripts/shots.mjs`（可选 `QF_SHOTS_LIVE=1`） | 脚本共可产出 23 张：默认 22 张，`QF_SHOTS_LIVE=1` 增加 1 张实时运行捕获；控制台零错误。另有 1 张桌面窗口实拍（由验收脚本生成） |
| 边车冒烟 | 运行 `node scripts/build-sidecar.mjs` 生成边车 + 独立启动 | 脚本成功生成 35.5 MB 边车；另对发布目录内的 29 MB 边车实测 `/api/health`、`/`（SPA HTML）、`/api/providers` 均正常 |
| 桌面便携版 | 运行 `.venv\Scripts\python.exe scripts\desktop-acceptance.py` 对 `frontend/release/QuotaForge-win-x64/` 做真实启动验收 | **PASS**（12-29 首次；12-30 12:31 对重建后的新包复跑仍 **PASS**，边车日志含新迁移 `9d4e6f8a1b23`），详见 §9.2 |

### 9.1 Playwright 端到端覆盖

1. **从空工作区到交付**：一键模拟团队 → 原生表单式新建本地 Git 项目 → 生成并确认任务计划 → 轮询真实任务全部落至待审批 → 协作台加载真实事件流 → 事件类型筛选/搜索/重置 → 检查器批准合并（含确认弹窗、校验 `done + merged_at`）→ 底部输入创建后续任务（校验落库字段与来源说明）。
2. **全局交互**：`Ctrl+K` 命令面板导航与主题命令（深/浅切换）→ 任务看板与依赖图渲染 → 协作台多会话标签页与自动滚动开关 → 平台添加 Codex 账号并验证「未知 / 平台不支持实时查询」→ 成果树预览 Markdown / SVG 图片 / 代码 → 用量单位隔离与 UI 补录 → 设置关闭人工审批弹出二次确认并可取消、恢复保存 → 校验后端运行时设置。
3. **能力中心与安全中心**（`z-capabilities.spec.ts`，3 条）：专家新建（含即时校验）→ 编辑 → Monaco 提示词保存 → 版本快照对比 → 复制 → 删除 → 收藏筛选，以及模块/详情标签键盘导航；Skills 真实 SKILL.md 预览与未安装提示、可编辑启用范围；MCP 绑定已审核来源注册 → 真实握手（`fake_mcp_server.py`，协议 `2025-06-18`、工具 `echo`/`add`）→ 连接测试 → 停用/启用 → 删除；开发工具能力矩阵与调试会话；安全中心登记来源（空名校验）→ 待审核 → 展开详情 → 版本历史弹窗 → 审核通过 → 锁定/解锁 → 隔离处置 → 重置为来源未知 → 再次审核通过 → 紧急停用 → 审批申请（`reason` 含令牌被后端脱敏）→ 批准 / 拒绝 → 审计日志筛选/搜索/服务端 CSV 导出 → 命令面板深链。
4. **平台扩展**（`z-platform-ext.spec.ts`，3 条）：托管技能安装（本机目录）→ Monaco 编辑 SKILL.md 保存（v2）→ 版本差异 `v1 → v2` → 回滚（v3）→ 勾选专家保存启用范围 → 卸载；连接器 GitHub 授权（SecretStore）→ 已授权状态与工具 4 项 → 撤销；扩展目录从已审核来源安装 MCP（`cat-fake-*`）→ 已安装列表卸载；工作台「代码变更 · 工作区」暂存全部更改 → 提交（确认弹窗 + 审计，校验 `git log`）→ 本地 `.py` 脚本启动 pdb 调试 → 发送 `p 1 + 1` 输出 `2` → 退出 → 停止。

### 9.2 桌面便携版实测结果

对最终发布目录 `frontend/release/QuotaForge-win-x64/` 的真实启动验收（**2026-12-30 12:31 对重建后的新包复跑，RESULT: PASS**；`QuotaForge.exe` 为 Rust 发布构建，边车为包含迁移 `9d4e6f8a1b23` 与全部新路由的 PyInstaller 单文件，`frontend-dist` 使用新前端构建 `index-Dl_A9H0i.js`）：

- **启动与生命周期**：`QuotaForge.exe` 启动后自动拉起 `quotaforge-backend.exe`（Python 边车），`GET /api/health` 返回 `status: ok / version 0.5.0 / bind 127.0.0.1:8765`；窗口导航到 `http://127.0.0.1:8765/`（同源 SPA），`desktop.log` 记录 `backend ready = true` 与 `window navigated to loopback SPA`。
- **真实界面**：原生 Windows 标题栏（应用图标 + `QuotaForge` + 最小化/最大化/关闭）内渲染出控制中心，见 `docs/screenshots/desktop-window.png`（屏幕截图按窗口矩形裁剪，无后期合成）。
- **远程来源 IPC 与原生文件夹选择**：通过 WebView2 DevTools 协议检查运行中的窗口页面：`document.title = QuotaForge · AI 团队开发调度台`、`h1 = 控制中心`、`window.__TAURI_INTERNALS__` 可用；调用 `reveal_path` 对不存在路径返回真实错误「路径不存在：Z:\definitely-missing-qf-path」；调用 `plugin:dialog|open` 后系统真实弹出标题为「选择本地文件夹」的 `#32770` 原生对话框，关闭对话框后 Promise 以 `null` 正常结束（无权限拒绝）。
- **窗口行为**：初始外框 1456×939（客户区 1440×900）；最大化后铺满 1920×1080 屏幕工作区；还原后恢复 1456×939；`MoveWindow` 到 1280×760 后外框为 1280×760；最小化 `IsIconic = true`、还原后可见；以上均通过 Win32 API 对真实窗口实测。
- **关闭清理**：发送 `WM_CLOSE`（与点击标题栏关闭等价）后，`QuotaForge.exe`、`quotaforge-backend.exe`、`msedgewebview2.exe` 全部退出，8765 端口关闭；日志显示 `sidecar job terminated: true`、`[backend] exited: Some(1)`。
- **环境说明**：当前受控自动化环境会阻止 WebView2 自带沙箱启动（会产生 Crashpad minidump），因此验收启动时传入 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--no-sandbox` 并使用独立 `WEBVIEW2_USER_DATA_FOLDER`；该参数仅用于本次沙箱环境验收，**没有写入应用默认配置**，正常桌面环境应保留 WebView2 沙箱。构建产物未做代码签名。

---

## 10. 未完成功能与已知限制

1. **English 界面**：未交付。设置中的语言项为只读并明确说明原因，不做半翻译切换。
2. **自动更新**：B7（见 §13）已接入更新通道状态展示与确认门禁（`stable/preview`），但真实安装与签名验证仍未在本机运行（`not_run`）；无受信公钥/非安装版时只展示原因与可信 Release 页面，不提供假「检查更新」。
3. **后续任务的真实前置依赖**：现有手动创建任务接口会忽略 `depends_on`（仅计划生成的任务保留 DAG 依赖）。协作台输入区因此创建**独立任务**，并在描述中写入「来源任务：T-x」，界面不宣称存在后端未落库的依赖。需要真实依赖时，请先通过计划生成任务，或在计划草稿中编辑依赖。该限制属于后端接口约定，本工作流未修改后端。
4. **重新分配角色**：仅在任务状态允许编辑时可用（待规划、待执行、返工、暂停、额度不足、阻塞、失败）；执行中/审计中/待审批任务需先暂停或取消，按钮禁用并说明原因。
5. **Git 基线与并行后端提交**：本工作区初始没有 `.git`，由本工作流初始化本地仓库：先在 `main` 上提交既有文件基线 `587bb78`，再切出 `feat/desktop-workbench`。并行工作的后端对话随后在同一分支上提交了 `8464dbf feat(backend): orchestration engine, ...`；本工作流的前端提交位于其之上，未改写或回退该后端提交，也未修改其任何 `backend/` 文件。审计时可用 `git log --oneline main..feat/desktop-workbench` 分别查看两个提交。
6. **真实平台**：本机没有 `codex` / `codebuddy` CLI 与真实 API Key；真实平台的连接、额度与执行未验证，界面按后端能力标记显示为未知/不支持实时查询。演示与截图全部使用 Mock 平台。
7. **成果预览**：后端单文件上限 4 MB；界面最多渲染 4000 行（超出截断并提示可复制完整内容）；二进制文件显示不支持预览；PDF 等不提供内嵌渲染。
8. **用量范围**：`/api/usage/records` 最多返回 500 条；「全部记录」仅指这 500 条中未按时间截断的部分，趋势图最多回溯 60 天；页面已明示。
9. **通知/系统托盘**：B7（见 §13）已加入托盘与关闭行为：默认关闭即退出，可在「设置 → 关于」切换为最小化到托盘；托盘菜单含恢复/查看任务/显式退出，tooltip 显示状态与活动任务数。系统通知与开机自启仍未实现。
10. **NSIS 安装包**：配置（`targets: ["nsis"]`、`currentUser` 安装模式、简中/英文语言）已就绪，但本机下载 `nsis-3.13.zip` 中断导致 `tauri build` 的打包阶段失败；已通过 `tauri build --no-bundle`（并验证等价的 `cargo build --release`）产出便携可执行版并在 `frontend/release/QuotaForge-win-x64/` 验证通过。在可访问 GitHub Releases 的环境执行 `npm run desktop:build` 即可补齐安装包。
11. **桌面 IPC 远程来源**：已验证生产页面在 `http://127.0.0.1:8765` 时 `window.__TAURI_INTERNALS__` 可用、原生文件夹对话框与 `reveal_path` 可调用；若后续修改后端端口，需要同步更新 `capabilities/default.json` 的 `remote.urls` 与 `src-tauri/src/lib.rs` 中的端口常量。
12. **未做的测试**：未做屏幕阅读器实测、完整 WAI-ARIA 键盘遍历审计、不同 DPI 缩放（125% / 150% / 200%）的像素级对比、macOS/Linux 打包、NSIS 安装/卸载流程测试；桌面验收在受控环境的 WebView2 沙箱限制下使用了启动参数 `--no-sandbox`（见 §9.2），未在普通用户桌面环境再次双击验证。
13. **仍然缺失 / 受限的能力**：连接器 OAuth 浏览器回调未实现（使用 Token 授权）；连接器「声明工具」可查询，但注入任务执行链路尚未集成；扩展目录的 `extension` / `plugin` 安装需要服务端可读的 `local_dir`（未实现远端下载安装）；Git 冲突消解仍需本机 Git 工具；调试为真实 `python -m pdb` CLI 桥接（非 DAP，仅支持项目内 `.py` 脚本）；Git 写操作用「显式确认 + 审计日志」约束，未引入审批令牌；技能 / 来源的能力仍然只是登记与文件管理，不会自动执行技能内脚本。上述限制均在界面文案与 API 文档中如实说明。
14. **后端文件归属（本轮变更）**：前一轮按用户要求仅做前端；本轮用户明确要求同时补齐剩余后端接口与重建便携版，因此本工作流新增/修改了：`backend/app/services/{skill_manager,connectors,extension_catalog,debug_session}.py`（新增）、`backend/app/services/{capability,mcp_service,security_audit}.py`、`backend/app/api/{capability,extensions,security,git_ext}.py`、`backend/app/api/devtools_ext.py`（新增）、`backend/app/models.py`、`backend/app/main.py`、迁移 `backend/alembic/versions/9d4e6f8a1b23_*.py`（新增）与 `backend/tests/test_platform_ext.py`（新增）。并行后端工作流此前的草稿文件与迁移保持不动、未回滚。
15. **默认数据库演示数据**：调试期间一次未隔离的启动把演示数据写入了 `%USERPROFILE%\.quotaforge\quotaforge.db`（9 条来源、20 条审计事件、1 个 `fake-tools` MCP 服务器；未删除既有数据），详见 §6.6.5 提示。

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
- `backend/` 在第三阶段由并行后端工作流实现（见 `docs/BACKEND-HANDOFF-capability-security.md` 与 `docs/API.md` §6.3–§6.4）；本轮按用户「两个一起执行」的要求，本工作流补齐了 §6.7.1 列出的后端接口与迁移 `9d4e6f8a1b23`，并同步更新 `docs/API.md` §6.5。
- **第三阶段工作区现状（未提交）**：`frontend/` 新增 `components/capability/`、`components/security/`、`pages/capability/`、`pages/SecurityPage.tsx`、`lib/capabilityUtils.ts(+test)`、`scripts/cap-smoke.mjs`，修改 `App.tsx / CommandPalette.tsx / Sidebar.tsx / Topbar.tsx / ExtensionsPage.tsx / lib/{api,queries,store,types}.ts`；`docs/` 新增本文件 §6.6 与 `BACKEND-HANDOFF-capability-security.md`、32 张截图；`backend/` 下有本工作流第三阶段的草稿文件与并行后端工作流的未提交改动（`api/tasks.py`、`api/extensions.py`、`api/capability.py`、`api/security.py`、`services/*`、`tests/*`、`alembic/versions/*` 等），**按用户要求暂停后端开发、不改动、不回滚、不提交其他 Agent 的成果**，交由后端 Agent 审查与统一实现。前端分支保持 `feat/desktop-workbench`，未合并 `main`、未 push。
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
| `extensions.png` | 扩展中心（第二阶段截图，页面文案此后已迁移至能力中心，最新见 `extensions-updated.png`） |
| `delivery.png` | 交付中心：待审批/已交付/待合并/成果统计与真实任务操作 |

### 12.1 第三阶段截图（能力中心与安全中心）

深色为 `xxx.png`，浅色为 `light-xxx.png`（各 16 张，均由隔离后端 `.tmp/cap-data` + Vite 5175 的真实运行产出）。

| 文件 | 说明 |
| --- | --- |
| `capabilities-experts.png` / `light-capabilities-experts.png` | 能力中心 · 专家管理：12 分类、内置模板列表与专家配置详情 |
| `capabilities-experts-domain.png` / `light-capabilities-experts-domain.png` | 专家详情 · 领域分类与工具权限（后端校验说明、无内置模板分类） |
| `capabilities-skills.png` / `light-capabilities-skills.png` | 能力中心 · Skills：7 分类、说明/场景/许可/依赖/能力矩阵，只读且未实现动作禁用 |
| `capabilities-skills-scope.png` / `light-capabilities-skills-scope.png` | Skills · 启用范围展开（只读展示，写入需后端接口） |
| `capabilities-plugins.png` / `light-capabilities-plugins.png` | 能力中心 · 插件与连接器：MCP 列表与未安装/未授权连接器（需要后端接口） |
| `capabilities-plugins-detail.png` / `light-capabilities-plugins-detail.png` | MCP 服务器详情：真实握手状态、协议版本与可用工具（`fake-tools`） |
| `capabilities-plugins-register.png` / `light-capabilities-plugins-register.png` | MCP 注册表单与「测试连接（不保存）」 |
| `capabilities-devtools.png` / `light-capabilities-devtools.png` | 能力中心 · 开发工具：能力矩阵（不可用项）、本次调用能力、资源消耗与测试结果 |
| `security-overview.png` / `light-security-overview.png` | 安全中心总览：6 态来源计数、honesty 三条说明、异常提醒、权限清单 |
| `security-source-detail.png` / `light-security-source-detail.png` | 可信来源白名单：来源行展开（依赖、声明权限、签名未核验、未实现动作标注） |
| `security-source-form.png` / `light-security-source-form.png` | 登记来源表单：权限预设、待审核说明、空名内联校验 |
| `security-approval-dialog.png` / `light-security-approval-dialog.png` | 操作审批弹窗：影响范围、风险、可选权限范围、「审批尚不可在后端强制执行」警告 |
| `security-overview-after-approval.png` / `light-security-overview-after-approval.png` | 审批请求（仅记录审计）提交后的总览状态 |
| `security-audit.png` / `light-security-audit.png` | 安全审计日志：筛选、分页、后端脱敏说明、本地 CSV 导出 |
| `extensions-updated.png` / `light-extensions-updated.png` | 扩展中心：能力迁移到能力中心的说明与部分可用状态 |
| `command-palette-security.png` / `light-command-palette-security.png` | `Ctrl+K` 命令面板搜索「安全中心」并深链跳转 |
| `capabilities-connectors.png` / `light-capabilities-connectors.png` | **本轮新增**：插件与连接器页「连接器 · 扩展目录」视图：真实连接器状态（GitHub / 文档 / 搜索 / 科研数据 / Figma / 数据库 / Playwright 本地探测）、扩展目录（可安装 / 禁止安装）与已安装列表 |
| `security-source-history.png` / `light-security-source-history.png` | **本轮新增**：来源版本、差异与回滚弹窗（版本快照表、双版本选择与差异） |

更新机制与安装迁移以 [签名更新候选说明](SIGNED-UPDATES.md) 为准。

---

## 13. P0/P1 增量（2027-01-01，B6–B7）

> 对应 `QF-110-P01-R1` B6/B7。以下内容为候选分支 `candidate/p0-p1-workbuddy-20270101` 上的增量；整体视觉与设计系统未改动，仅补必要操作与可用性修复。

### 13.1 界面与可用性（B6）

- **GitHub 导入入口**：`ConnectorsPanel` 展示 GitHub 账号/组织/授权 scope 与「选择仓库导入」；`ProjectDialog` 支持 `import | new | github` 三来源；`GitHubImportFields` 提供仓库搜索、分页与结构化错误提示（`githubErrorHint`）。`lib/githubImport.ts` 负责幂等键生成。
- **对话框可用性**：`Modal` 焦点陷阱与关闭后焦点恢复；`styles/app.css` 的 `.dialog-head/body/foot` 使用弹性布局与 `dvh` 限高，操作区在小视口下可滚动可达；`TasksPage` 空任务时保留筛选栏。
- **错误解包**：`lib/api.ts` 将后端 `detail: {code, message}` 结构化展示；`githubAccount/githubRepositories/importGitHubProject` 已接入。
- **团队创建**：`TeamDialog` 与 `DashboardPage.quickTeam` 改为显式逐角色 `bindings`（不再传 `account_id`），与 B2 后端合同一致。

### 13.2 桌面生命周期与更新界面（B7）

- **设置 → 关于**：桌面端新增「关闭窗口行为」（退出 / 最小化到托盘，`close_behavior`）；`Updates` 面板显示版本、通道（`stable/preview`，localStorage `qf.updateChannel` 兼容旧 `qf.preview`）、来源 `MajorYun/QuotaForge`、可用版本/变更、缓存是否过期、错误码与 `retryAt`、304 复用徽标；仅能力允许时可确认更新。
- **Tauri 壳**（`src-tauri/src/lib.rs`，未在本机编译，见下）：单实例互斥（`Local\QuotaForge.Desktop.SingleInstance.V1`，二次启动激活已有窗口）；托盘 `main-tray`（恢复/查看任务/显式退出，tooltip 含状态与活动任务数）；`CloseRequested` 仅在 `close_behavior=tray` 且托盘可用且非 `draining/exited` 时隐藏；托盘创建失败不隐藏窗口；每 2 秒轮询 `/api/lifecycle/state` 同步状态，`phase=exited` 才 `app.exit(0)`；退出/更新互斥由后端 `reserve_update` 保证。
- **验证**：`frontend/src/components/Updates.test.tsx` 4 项通过；TypeScript 编译通过；Vitest 全部通过；Playwright 6 spec / 13 条 E2E 全部通过。`cargo test --locked --offline` 因本机无 `cargo` 记 `not_run`；Windows 真机安装、托盘、DPIU 与签名更新验收为后续实测项（见 `docs/SIGNED-UPDATES.md`）。


## 奶龙日常授权 v3（开发候选）

顶部「奶龙授权」可显示待确认申请；首次设备核对完整签名指纹，已经信任的设备只需一次确认当前项目根和账号组。项目内的普通新增/已有文件及组内可用模型由奶龙按任务选择，不要求主人逐个勾选文件或模型。范围变化不会自动扩大旧申请；授权额度包含任务次数及可选结束时间，固定项目测试默认关闭。撤销日常授权与取消设备信任分别操作，旧版入口折叠，状态错误不得降级为不受限权限。完整约束见 [CEO-V3](CEO-V3.md)。
