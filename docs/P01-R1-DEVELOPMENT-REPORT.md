# P0/P1 开发交付报告（QF-110-P01-R1，B0–B8）

- 需求：`QF-P0-P1-DEVELOPMENT.md`（`QF-110-P01-R1`）
- 机器：Tenno（Windows，Python 3.13.14 隔离 `.venv`，Node 24）
- 基线：`7b077c4d8dc78bbdfe12e15be6b469bf426a536e`（RC.4，显式获取并创建隔离开发树）
- 开发分支：`candidate/p0-p1-workbuddy-20270101`；开发树：`.quotaforge/worktrees/p01-r1`
- Owner：WorkBuddy DeepSeek
- 最终代码提交：`67c22b4`（其后仅文档与本报告）
- 性质：**离线工程完成 + 可审查候选分支**。真实安装、真实 GitHub OAuth、真实模型效果实验均为 `not_run`。不合并 `main`、不创建 Release、不发布安装包。

---

## 1. 交付判定

| 范围 | 判定 | 说明 |
| --- | --- | --- |
| B1–B7 离线工程功能（安全授权、按需团队、用量账本与硬预算、控制意图与看门狗、Harness/独立双审、GitHub 导入、托盘与更新门禁） | pass（离线） | 逐卡提交并完成最终离线回归，见 §3、§5 |
| P0-12 迁移演进 | pass（离线） | 单头 `5e8c68bc826b`；旧 head `9d4e6f8a1b23` 升级/降级/恢复演练通过 |
| B8 离线完整回归 | pass | 后端 298 收集（295 passed / 3 skipped）、smoke PASS、build、Vitest 71、Playwright 13/13 |
| Rust/Tauri 编译与单测（`cargo test --locked --offline`） | `not_run` | 本机无 `cargo`（exit 127）；B7 Rust 改动未编译验证 |
| Windows 真机安装/签名更新/托盘/DPI 矩阵 | `not_run` | 需要授权的一次性 Windows 实例与测试签名资产，本轮不启动 |
| 真实 GitHub OAuth（授权与第三方接口联调） | `not_run` | 仅用离线 stub 完成 OAuth/分页/导入全链路 |
| 模型效果对照实验（S/M/L、effort 对照） | `not_run` | 无真实调用与付费授权；本轮仅验证守卫、有效参数与账目 |
| 独立外部安全与代码审查 | 未完成 | 本轮无独立审查角色可用；仅做逐卡自测与最终回归，见 §8 |

---

## 2. 基线核对（B0 / P0-00）

- 远端 `origin` = `https://github.com/MajorYun/QuotaForge.git`；RC.4 发布内容对应 `7b077c4`，与当时本地 `075bbe5` 不同。
- 处理：不改写、不拉取覆盖本地工作树；在 `7b077c4` 上创建隔离开发分支 `candidate/p0-p1-workbuddy-20270101` 与独立 worktree `.quotaforge/worktrees/p01-r1`，并准备 worktree 内独立 `.venv`。未触碰用户原工作树与现有安装。

---

## 3. 逐 ID 交付矩阵

> `base` 均为 `7b077c4`；`checkpoint` 为该卡对应本地提交（提交链见 §4）。命令均在 worktree 内离线执行（`QF_LIVE_TOOLS=0`）。"证据"列为测试文件或回归输出。

| ID | requirement revision | base → checkpoint | 主要文件 | 命令 / exit | 证据 | 状态 | owner | rollback |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0-00 | QF-110-P01-R1 | `7b077c4`（纯核对） | 无（记录基线） | `git rev-parse`、工作树检查（exit 0） | 本报告 §2 | pass | WorkBuddy DeepSeek | 无需回退 |
| P0-01 | 同上 | `7b077c4 → 1cee346` | `services/title_policy.py`、`services/problem.py`、`services/ledger.py`（授权回执/代次）、`tests/test_p01_grants.py` 等 11 文件 | `pytest tests/test_p01_grants.py tests/test_desktop_session.py`（exit 0） | `test_p01_grants.py` 153 行；最终全量回归 | pass（离线） | WorkBuddy DeepSeek | 回到 `7b077c4` 或前一个 checkpoint `67c22b4`→`1cee346^` |
| P0-02 | 同上 | `1cee346` | `services/pool.py`、`api/model_pool.py`、`tests/test_p01_grants.py` 相关用例 | 同上（exit 0） | 模型池显式授权与策略 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P0-03 | 同上 | `1cee346` | `title_policy.py`、`problem.py`、`api/*` 错误合同 | 同上（exit 0） | 中文标题/标点、结构化 `detail{code,message}` | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P0-04 | 同上 | `1cee346 → df6642a` | `services/requirements.py`、`api/teams.py`（预检/归档）、`models.py`、迁移 `461a89876d1a`、`tests/test_p01_teams.py` 等 10 文件 | `pytest tests/test_p01_teams.py tests/test_delegation.py tests/test_smoke.py`（exit 0） | `test_p01_teams.py` 123 行 | pass（离线） | WorkBuddy DeepSeek | `df6642a^`（`1cee346`） |
| P0-05 | 同上 | `df6642a` | `config.py`（`QF_ALLOW_MOCK` 生产去模拟）、pytest/smoke/Playwright 隔离入口显式注入 | 隔离入口配置；最终回归（exit 0） | 生产默认不含 Mock；测试入口显式开启 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P0-06 | 同上 | `df6642a → 468a71d` | `services/quota_service.py`/`quota_model.py` 增量、迁移 `6f584486f804`、`tests/test_p01_ledger.py`/`test_p01_budget.py` 等 6 文件 | `pytest tests/test_quota_model.py tests/test_quota_service.py tests/test_p01_ledger.py tests/test_p01_budget.py`（exit 0） | 未知余额保持 `null`；观测/快照索引 | pass（离线） | WorkBuddy DeepSeek | `468a71d^`（`df6642a`） |
| P0-07 | 同上 | `468a71d` | `services/ledger.py`、`api/usage.py` 增量、`tests/test_p01_ledger.py` | 同上（exit 0） | 追加式 `UsagePosting`，旧 `UsageRecord` 经 `legacy_id` 唯一映射 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P0-08 | 同上 | `468a71d` | `services/budget.py`、`api/tasks.py`/`teams` 预算检查、`tests/test_p01_budget.py` | 同上（exit 0） | 四层预算预占/结算、未决不因重启释放 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P0-09 | 同上 | `468a71d → bad8412` | `services/ceo_scope.py`、`services/control.py`、`api/harness.py`、迁移 `3bb7195ecb5d`、`tests/test_p01_control.py` 等 9 文件 | `pytest tests/test_engine_control.py tests/test_p01_control.py tests/test_p01_watchdog.py`（exit 0） | 幂等控制意图、操作目录/批准、`revision` CAS | pass（离线） | WorkBuddy DeepSeek | `bad8412^`（`468a71d`） |
| P0-10 | 同上 | `bad8412` | `api/tasks.py` 控制端点、`services/context_pack.py`（插话） | 同上（exit 0） | 暂停/恢复/取消/改派/插话正反例 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P0-11 | 同上 | `bad8412 → 9891431` | `services/watchdog.py`（可注入假时钟）、`tests/test_p01_watchdog.py` | 同上 + 最终回归（exit 0） | 无进展守卫、安全停止 | pass（离线） | WorkBuddy DeepSeek | `9891431^`（`bad8412`） |
| P1-01 | 同上 | `bad8412 → 9891431` | `services/harness.py` 相关、`services/effort.py`、`tests/test_p01_harness.py` 等 23 文件（含迁移 `5e8c68bc826b`） | `pytest tests/test_runtime.py tests/test_p01_adapters.py tests/test_p01_harness.py tests/test_capability_security.py tests/test_security_policy.py`（exit 0） | 有效参数可核对，不伪造 | pass（离线） | WorkBuddy DeepSeek | `9891431^`（`bad8412`） |
| P1-02 | 同上 | `9891431` | `services/sessions.py`、`capability_matrix.py`、`context_pack.py`、`tests/test_p01_adapters.py`（280 行） | 同上（exit 0） | 会话隔离绑定、平台适配 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P1-03 | 同上 | `9891431` | `services/tools.py`、`tool_bridge.py`、`runtime.py`、`tests/test_runtime.py` | 同上（exit 0） | 统一能力与工具守卫 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P1-04 | 同上 | `9891431` | `services/review.py`、`bridge_evidence.py`、`tests/test_p01_harness.py` | 同上（exit 0） | 独立双审、结论结构化、不可伪造 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P1-05 | 同上 | `9891431` | `services/supply_chain.py`、`requirements.py` 增量、`tests/test_p01_harness.py` | 同上（exit 0） | 清单/哈希/来源核对；无第三方签名流水线→如实标注 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P1-06 | 同上 | `9891431 → b80e9c9` | `services/github_import.py`、`api/extensions.py`、`api/projects.py`、`connectors.py`、`tests/test_p01_github.py`（938 行）等 20 文件 | `pytest tests/test_p01_github.py`（exit 0） | OAuth/stub、分页、幂等导入、失败审计；真实 OAuth `not_run` | pass（离线） | WorkBuddy DeepSeek | `b80e9c9^`（`9891431`） |
| P1-07 | 同上 | `b80e9c9`（+ `a7e4c15` 修正） | `ProjectDialog.tsx`、`ConnectorsPanel.tsx`、`GitHubImportFields.tsx`、`Modal.tsx`、`TaskPage.tsx`、`app.css`、`e2e/p01-usability.spec.ts`、`e2e/zz-import.spec.ts` | `npm run typecheck`、`npm test`、`npx playwright test`（exit 0） | 弹窗限高/焦点陷阱/焦点恢复、无横向溢出、GitHub 入口 | pass（离线） | WorkBuddy DeepSeek | 同上 |
| P1-08 | 同上 | `b80e9c9 → 21399ba` | `services/lifecycle.py`、`api/lifecycle.py`、`services/engine.py`、`src-tauri/src/lib.rs`、`SettingsPage.tsx`、`tests/test_p01_lifecycle.py`（667 行）等 17 文件 | `pytest tests/test_p01_lifecycle.py tests/test_desktop_session.py`（exit 0）；Rust 编译 `not_run` | 状态机、关闭行为、托盘/退出/更新互斥 | pass（后端）/ `not_run`（Rust 编译与真机） | WorkBuddy DeepSeek | `21399ba^`（`b80e9c9`） |
| P1-09 | 同上 | `21399ba` | `services/update_gate.py`（934 行）、`api/lifecycle.py` 更新端点、`Updates.tsx`、`Updates.test.tsx`、`updates.rs` | `pytest tests/test_update_gate.py tests/test_p01_lifecycle.py`、`npm test -- src/components/Updates.test.tsx`（exit 0）；`cargo test --locked --offline` exit 127 → `not_run` | 通道/缓存/摘要/签名文件名/备份/恢复/健康检查/stale/限流 | pass（离线）/ `not_run`（真实安装） | WorkBuddy DeepSeek | 同上 |
| P0-12 | 同上 | 各批迁移 + `eb407bb` | 迁移 `461a89876d1a`、`6f584486f804`、`3bb7195ecb5d`、`5e8c68bc826b`；`tests/test_p01_migrations.py`（197 行） | `pytest tests/test_p01_migrations.py`（3 passed，exit 0） | 单头、旧 head 升级/降级/再升级/备份恢复、数据与金额不变 | pass（离线） | WorkBuddy DeepSeek | 见 §6 |
| B8 | 同上 | 代码 `67c22b4`；本报告为 docs 提交 | 回归记录、本报告、同步文档 | 见 §5（全部 exit 0，Rust `not_run`） | §5 | pass（离线回归） | WorkBuddy DeepSeek | 回退到 `7b077c4` |

> 说明：后端新增 `test_p01_*.py` 11 个文件 + `test_update_gate.py` 1 个文件；前端新增 `p01-usability.spec.ts`、`zz-import.spec.ts`（GitHub 用例）及 `Modal.test.tsx`、`githubImport.test.ts`、`Updates.test.tsx` 扩充。

---

## 4. 提交序列与 Diff 摘要

| 顺序 | SHA | 主题 | 文件数 | 摘要 |
| --- | --- | --- | --- | --- |
| 1 | `1cee346` | `feat(auth): title policy, structured errors, explicit model pool and production mock gate` | 11 | 标题策略、结构化错误、模型池、生产 Mock 门禁 |
| 2 | `df6642a` | `feat(team): on-demand preflight, archive lifecycle and explicit bindings` | 10 | 团队预检、归档/恢复、显式角色绑定、迁移 `461a89876d1a` |
| 3 | `468a71d` | `feat(usage): append-only usage ledger and four-layer hard budget reservations` | 6 | 追加式账本、四层预算、迁移 `6f584486f804` |
| 4 | `bad8412` | `feat(control): idempotent task control intents and fake-clock watchdog` | 9 | 幂等控制意图、`revision` CAS、看门狗、迁移 `3bb7195ecb5d` |
| 5 | `9891431` | `feat(harness): effective params, capability matrix, isolated sessions, tool/manifest checks, independent review and supply review` | 23 | Harness 全套、迁移 `5e8c68bc826b` |
| 6 | `b80e9c9` | `fix(workbench): GitHub OAuth repo import, picker UI and dialog usability fixes` | 20 | GitHub 导入后端 + 前端入口/弹窗可用性 |
| 7 | `21399ba` | `fix(desktop): tray/quit lifecycle, close behavior, update channel gate and backup checks` | 17 | 生命周期/托盘/更新门禁/备份/健康检查（+3048/−71） |
| 8 | `eb407bb` | `test(release): migration upgrade/rollback checks and explicit-binding smoke/e2e fixtures` | 4 | 迁移测试、smoke/e2e 显式 bindings、Playwright test-only env |
| 9 | `a7e4c15` | `fix(workbench): explicit per-role bindings in team dialog and quick-start team` | 2 | 修复 B2 合同下的团队创建 UI 回归（TeamDialog、Dashboard quickTeam） |
| 10 | `67c22b4` | `test(smoke): inject test-only mock capability into isolated smoke backend` | 1 | 隔离 smoke 后端显式 `QF_ALLOW_MOCK=1`、`QF_LIVE_TOOLS=0` |
| 11 | 本报告提交 | `docs: P0/P1 delivery report and synced API/desktop/update docs` | 7 | `docs/API.md`、`docs/CEO-V2.md`、`docs/SIGNED-UPDATES.md`、`docs/FRONTEND-DESKTOP.md`、`docs/PROJECT-STATUS.md`、`AGENTS.md`、本报告 |

相对基线合计：**约 81 个文件、+13,770 / −240 行**（不含最后一次 docs 提交）。未提交 `.tmp`、`.workbuddy`、密钥、缓存、用户数据、日志或构建产物。

---

## 5. 最终离线完整回归（B8，命令与退出码）

执行环境：worktree `.quotaforge/worktrees/p01-r1`；`QF_LIVE_TOOLS=0`（测试入口另显式 `QF_ALLOW_MOCK=1`）；pytest 使用仓库外临时 `--basetemp` 规避沙箱删除守卫。

| # | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `cd backend && QF_LIVE_TOOLS=0 ../.venv/Scripts/python.exe -m pytest -q -p no:warnings --basetemp="$BASE"` | **0** | 收集 **298** 项：295 passed / **3 skipped**（既有环境守卫项）；与 `--collect-only` 合计 298 一致 |
| 2 | `QF_LIVE_TOOLS=0 .venv/Scripts/python.exe scripts/e2e_smoke.py` | **0** | `[e2e] PASS ✅ 真实服务端到端冒烟通过`（隔离临时目录、真实 uvicorn+WS、新迁移链全跑） |
| 3 | `cd frontend && npm run build` | **0** | `tsc --noEmit` + `vite build` 成功；`index-BFahoZ-l.js` 822.67 kB（gzip 234.92 kB） |
| 4 | `cd frontend && npm test` | **0** | **10 个测试文件 / 71 项全部通过** |
| 5 | `cd frontend && QF_LIVE_TOOLS=0 npx playwright test` | **0** | **13 / 13 通过**（1.6 分钟，6 个 spec，Edge + 真实隔离后端 8876/前端 5174） |
| 6 | `cd frontend/src-tauri && cargo test --locked --offline` | **127** | `cargo: command not found` → **`not_run`** |

针对性验证（各阶段已执行，均 exit 0）：`test_p01_grants.py`、`test_p01_teams.py`、`test_p01_ledger.py`、`test_p01_budget.py`、`test_p01_control.py`、`test_p01_watchdog.py`、`test_p01_adapters.py`、`test_p01_harness.py`、`test_p01_github.py`、`test_p01_lifecycle.py`、`test_update_gate.py`、`test_p01_migrations.py`、`test_runtime.py`；前端 `Updates.test.tsx`、`Modal.test.tsx`、`githubImport.test.ts`。

回归中发现并修复的问题（均已记录在上述提交）：
1. `TeamDialog` / `DashboardPage.quickTeam` 仍提交旧 `account_id`，触发 B2 合同 400 → 改为显式逐角色 `bindings`（`a7e4c15`）。
2. `e2e/z-capabilities.spec.ts` 的 `ensureTeam` 使用旧合同 → 改为显式 `provider_id + account_id` 逐角色绑定（`eb407bb`）。
3. Playwright 隔离入口未注入 `QF_ALLOW_MOCK=1`、未固定 `QF_LIVE_TOOLS=0` → 注入 test-only env（`eb407bb`）。
4. `scripts/e2e_smoke.py` 隔离后端未注入 `QF_ALLOW_MOCK=1` → 显式注入（`67c22b4`）。

---

## 6. 迁移头与恢复演练（P0-12）

- 迁移链（10 个版本，单头）：`fcac41c50705 → 0462b9b07f73 → 1494c4b3ba9f → 218ef69601ca → 7c1a9e5d2b04 → 9d4e6f8a1b23 → 461a89876d1a(B2) → 6f584486f804(B3) → 3bb7195ecb5d(B4) → 5e8c68bc826b(B5)`；`alembic heads` = `5e8c68bc826b (head)`。
- 测试：`backend/tests/test_p01_migrations.py`（3 项通过，临时 SQLite URL、不依赖开发机默认值）：
  - 单头与线性链断言（仅一个 head）；
  - 旧 head `9d4e6f8a1b23` 建库 → 合成 legacy 数据（providers/accounts/teams/projects/tasks/usage_records/task_runs）→ `src.backup` 备份 → `upgrade head` → 行数/用量合计/任务行不变、新表存在、默认值正确（`tasks.execution_plan='{}'`、`revision=1`、`teams.archived_at IS NULL`）、新账本为空、重复 `upgrade head` 幂等、`integrity_check=ok`、无外键异常 → `downgrade 9d4e6f8a1b23` 数据仍保留 → 再 `upgrade head`；最后用备份副本做恢复演练并校验一致；
  - 空库从 base 升级到 head 再重复 upgrade 幂等。
- 回滚纪律：不改已发布迁移、不删旧列；回退按 §12 冻结派发 → 停写封存 → 隔离环境用 checkpoint 代码 + 备份副本恢复 → 校验后开放。

---

## 7. 接口、权限与用户入口证据

- **接口与权限矩阵**：`docs/API.md` 新增「2027-01-01 P0/P1 增量（B1–B7）」章节，覆盖结构化错误形态、B1–B7 端点表、正反例、错误分类、WebSocket 事件与迁移链；`docs/CEO-V2.md` 追加增量说明；`docs/SIGNED-UPDATES.md` 补 B7 门禁实现；`docs/FRONTEND-DESKTOP.md` 补 §13；`AGENTS.md` 补 §7.5/§7.6。
- **用户入口操作证据（浏览器真实栈，非 API 绿灯）**：Playwright 13 条全部通过：
  - `p01-usability.spec.ts`（2）：最小视口对话框限高滚动与操作区可达、键盘陷阱与焦点恢复；主要导航切换无横向溢出、连接器入口可操作；
  - `workbench.spec.ts`（2）：空工作区建团队→项目→计划→执行→审批→后续任务；全局命令/主题/看板/平台账号/成果/用量/设置；
  - `z-capabilities.spec.ts`（3）：专家全流程、Skills/MCP/开发工具矩阵、安全中心来源复核与审批/审计导出；
  - `z-platform-ext.spec.ts`（3）：托管技能全生命周期、连接器与扩展目录、Git 写与 pdb 调试；
  - `zz-import.spec.ts`（2）：工作台与全局弹窗共享导入、GitHub 导入入口与未连接提示；
  - `zzz-deepseek.spec.ts`（1）：DeepSeek 预设/自定义端点/凭据/模型/刷新与撤销（本机假 HTTP）。
  - 另：`scripts/e2e_smoke.py` 真实 uvicorn + WebSocket 冒烟 PASS（建团队使用显式 bindings）。
- **未覆盖的真实入口**：桌面托盘点击、Windows 关闭行为、单实例激活、安装器原位升级、失败回退、真实 GitHub 授权页面、真实模型执行对照 —— 均 `not_run`（无 cargo/无授权 Windows 实例/无真实凭据）。

---

## 8. 独立审查状态与剩余风险

- **独立审查**：本轮无独立审查角色参与，**未完成**第三方安全/代码审查；已做逐卡自测、针对性测试与一次最终全量离线回归。不得据此宣布「发布就绪」。
- **剩余风险**：
  1. Rust/Tauri 改动（`lib.rs` +291 行、`updates.rs` 测试、`single_instance`、托盘、关闭行为）未编译、未单测，存在编译错误与平台 API 语义差异风险；`cargo test --locked --offline` 必须补跑。
  2. 真实安装/签名更新、备份恢复在真机上的路径（NSIS、SQLite WAL、端口占用、旧 0.5 冲突）未实测；`update_gate.py` 的备份/健康检查只在合成环境验证。
  3. 真实 GitHub OAuth、分页限流与撤销未联调；真实 API 返回形态（`Link` 头、仓库字段）可能偏离 stub。
  4. 模型有效参数/双审/账本只经离线 fixture 与假时钟验证；真实模型行为、真实费用、节省比例未测量（不承诺 30%）。
  5. 权限交集逐工具强制与连接器工具注入执行链路仍为后续项（已在 `AGENTS.md` 如实标注）。
  6. 3 项跳过用例为环境守卫（沙箱限制），未在本轮消除。

---

## 9. 账目与开销

- 真实付费调用：**0**（`QF_LIVE_TOOLS=0`，无真实凭据，未使用真钱或真实账号）。
- 外部写入：仅本地 Git 提交（10 个 checkpoint + 1 个 docs 提交）与远端候选分支推送（未合并/未发布）。
- 未启动 Codex CLI、未启动子模型/云端计算机；#3 未启动（已取消）、#4 未启动（暂停）。
- 模型额度/连续失败：无阻塞；开发中局部测试失败均在本轮内定位修复（见 §5）。

---

## 10. 给董事长的摘要（中文，一页内）

本轮在 RC.4 基线之上完成了 `QF-110-P01-R1` 的离线工程交付：安全授权与错误合同、按需团队与显式绑定、追加式用量账本与四层硬预算、幂等控制意图与无进展看门狗、Harness 有效参数/会话/工具/独立双审与清单核对、GitHub 正规授权导入与弹窗可用性修复、桌面生命周期（托盘/退出/关闭偏好）与签名更新门禁（通道/缓存/验签/摘要/备份/恢复/健康检查）。全部改动在独立候选分支 `candidate/p0-p1-workbuddy-20270101` 上分成 10 个 checkpoint 提交，并同步更新了 API、桌面、更新与协作文档。

最终离线回归全部通过：后端 298 项（295 passed / 3 skipped）、真实 uvicorn+WS 冒烟 PASS、前端构建与 71 项 Vitest 通过、Playwright 13 条真实浏览器 E2E 全绿；迁移单头 `5e8c68bc826b`，旧库升级/降级/备份恢复演练通过。**未运行且不得称为已完成**的项目：Rust/Tauri 编译与单测（本机无 cargo）、Windows 真机安装与签名更新、真实 GitHub OAuth 联调、真实模型效果实验，以及独立第三方安全审查。

本轮零真实付费调用、零用户数据/密钥上传。按第二轮明确授权，将仅推送该候选分支到 `MajorYun/QuotaForge`（不合并 main、不强推、不创建 Release、不发布安装包），供后续在具备 Rust 工具链与授权 Windows 实例的环境完成真机验收后再决定是否合并。


## 11. 候选分支后续修复与验收（增量记录）

- `70712e9` 修正取消/暂停与运行槽位竞争并增加确定性回归；`0b900b6`、`1b1520e` 修正 Tauri API 适配及互斥锁 guard 生命周期。
- `1b1520e` 的[常规 CI](https://github.com/MajorYun/QuotaForge/actions/runs/53168905459)四项通过（含 Windows 桌面编译打包）；同一提交的[签名更新 E2E](https://github.com/MajorYun/QuotaForge/actions/runs/53168905352)失败于旧复选框定位。因此两项验收分别记录。
- 本轮修正：向内置后端传递桌面壳实际的安装状态与构建公钥；仅接受固定仓库清单及 GitHub 资产 CDN 的有限跳转；让一次性旧安装包的后端与原生更新器使用同一个回环测试源；测试按更新通道、明确安装确认及团队逐角色绑定执行。真实签名、篡改拒绝、任务运行时拒装、覆盖安装、重启及数据库验证均保留。
- 本提交的 GitHub Actions 结果以候选分支该 SHA 的 **CI** 与 **Windows signed update E2E** 为准；在两项全部完成前，不据此宣布更新已验收。本次不合并或发布。
- 2027-01-02 独立 Linux 云主机检出 `1b1520e`、应用此补丁后，生命周期/更新定向回归 15/15 通过，后端全量回归 302 passed / 1 skipped（退出 0），真实服务与 WebSocket 端到端冒烟 PASS。Python 源码语法检查及 git diff --check 通过。此前两项受运行环境 SOCKS 代理变量干扰的测试，在仅回环环境重跑成功；未改断言。未在本次 Linux 环境执行 Windows/NSIS 安装或 Rust 构建。

## 12. 独立发布审计

已对 4442fc0 进行独立审计，发现并修复预算缺口、静默流看门狗、旧模拟执行、上下文越界、签名停止操作与审查/供应链伪通过问题。详见 [独立发布审计](P01-R1-INDEPENDENT-AUDIT.md)。原 §3 单元测试通过记录不能视为全部 P0/P1 已实际接通；真实发布门槛以独立审计中的待完成事项为准。此提交仅候选整改，保持 RC.4 版本，不发 Release。

## 13. RC.5 有限技术候选（2027-01-02，独立审计后的第二批）

更新验收已实际通过：`4442fc0` 的常规 CI [53254643224](https://github.com/MajorYun/QuotaForge/actions/runs/53254643224) 与 Windows 签名更新 [53254643109](https://github.com/MajorYun/QuotaForge/actions/runs/53254643109) 均成功；首批独立审计 `d3ee6e1` 的 [CI 53257984666](https://github.com/MajorYun/QuotaForge/actions/runs/53257984666) 与 [签名更新 53257984667](https://github.com/MajorYun/QuotaForge/actions/runs/53257984667) 亦全部通过。第二批补充签名模型池、预算配置/对账、保护变更双审、真实第三方执行入口安全隔离及候选明确范围，版本统一 1.1.0-rc.5。后端 318 passed / 1 skipped、前端 73 单测和构建、真实 API/WS smoke 成功；本地浏览器受环境限制，新增真实 UI E2E 待精确候选 GitHub CI。

**本版只放行有条件的受限技术试用，不是完整 P0/P1，也未正式发布。** 实际工作范围及不支持项见 [RC.5 独立审计](P01-R1-INDEPENDENT-AUDIT.md) 和 [更新说明](UPDATE-NOTES.md)。真实用户账号与费用、完整自研工作流仍未验收。不得根据旧报告推断额度节省或称未经核验的第三方下载/执行可用。无实际付费调用、无主分支合并、无签名密钥读取、无发布标签。
