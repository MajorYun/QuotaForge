# 奶龙日常授权 v3（RC.5 基线开发候选）

本轮在签名 RC.5 (`5fa87fd81bdb22664a114341417fefca707e48a0`) 上开发。新版由设备身份和日常授权范围组成。设备身份只表示已信任的签名公钥，不等于开放接口。旧版 v2 验证过、持久化的公钥可迁移，旧授权本身不会继承。

## 董事长使用流程

1. 奶龙用已有私有签名端发起申请；QF 显示待确认。旧版已信任设备无需再次输入配对码。首次新设备须核对完整指纹。
2. 核对默认选择的已导入项目根与账户组，点击一次允许。已绑定账号组内可用模型由奶龙选择；无需每个模型、每个任务、每个普通文件反复批准。
3. 可设持续至主动撤销，或按时长；并明确本次授权任务次数，并发任务仍须走 QF 调度/配额/预算检查。每项任务预留开发、安全审查、代码审查三次订阅调用。次数限制并非金额或供应商额度硬上限。
4. 指定的固定项目测试默认关闭。可勾选已审查、提交且摘要锁定的 `tests/qf_verify.py`；它以本机用户权限运行，**不是系统沙箱**，应先审查脚本及其执行/导入的代码。其他命令不开放。
5. 随时撤销日常授权（设备仍信任），或取消设备信任（授权同时撤销）。过期/撤销后签名调用拒绝；正在执行的租约取消，重启不恢复旧任务执行权。
6. 新授权取代旧单项目 v2 和旧 Dot 临时授权，禁止多套授权并存；旧 UI 保留在高级设置。

项目根必须由用户导入、确认为可信的独立 Git 仓库。每项任务由奶龙选定最多八个具体普通文本路径（已有或新建均可，无需逐个审批）。根目录、Git 当前分支与提交、已有源码摘要、指定测试脚本摘要须一致。源码在隔离 worktree 上修改，基线保留原样，人工验收后才合并。拒绝越界、链接/重解析点/硬链接、敏感或信任边界文件。受限执行没有供应商模型的文件/终端/MCP 工具许可。内部 Git 显式禁用 hooks、fsmonitor 和外部 diff；拒绝仓库配置内附带的过滤器或配置引用。用户仍需信任已批准 Git 根与本机全局 Git 环境。该路径不声称具有操作系统沙箱级隔离。

## 签名转发（仅 本机 127.0.0.1）

私钥始终留在原有签名端、仓库外 0700 目录；不复制到目标桌面。示例中目标端口应使用实际 QF 端口。已有身份使用同一旧签名文件。首次创建/核对使用旧有 `init` 工具。

- `python -I scripts/ceo-sign.py pair-request /private/ceo/key`，stdin `{"target":"127.0.0.1:8765"}`。
- 将输出的签名信封交给**目标设备**上的 `quotaforge-backend.exe --ceo-forward` 标准输入。等待 QF 所有者确认。
- `pair-status` 同样只需要 target。确认后返回 grant ID，不能自行放权。
- `routine` stdin 示例 `{"target":"127.0.0.1:8765","grant":"当前授权编号","op":"project.list","args":{}}`。通过同一固定 relay 转发。无任意 URL 或 HTTP 代理。
- 失败返回非零退出码及结构化安全错误（v3）；不要原样转发密钥、原始模型思考、私密日志。每个签名信封只使用一次。

签名域分别绑定 pair 和 routine 路径，拒绝过期、重放、错误目标、错误签名、浏览器 Origin。设备与授权状态由 QF 独立的 Windows Credential Manager 摘要固定；使用旧签名身份也必须获得新主人授权。持久授权仅恢复已批准的管理范围，不恢复进程内执行租约。

## 真实能力目录及暂未开放内容

| 例行操作 | 当前范围 |
|---|---|
| 项目 | `project.list/get/bind` 已批准根，不能任意导入或创建任意路径 |
| 团队 | `team.list/create/update/archive`，保留历史；其他未批准项目有引用的团队不开放修改 |
| 角色/模型 | `role.list/create/update`，允许内置可信角色、提示词、版本校验、获准账户组模型绑定 |
| 模型池 | `model.list`，动态获取同一已批准账号组内可用模型，密钥账号仅绑定不执行 |
| 任务 | `task.card/list/status/schedule/execute/reassign/adjust/pause/resume/stop`，限定已批准项目、锁定版本；写控制限本次授权创建的任务；暂停/恢复限未开始排队任务；无运行中插话或无限自动返工 |
| 结果 | `task.events/usage/evidence/result/diff`，脱敏、限定项目和成果路径、分页；私密原始思考/凭据不开放 |
| 预算 | `budget.list/lower`，只读和收紧项目/任务预算，不允许自行增加权限、金额或人工账目修正 |
| 能力 | `capabilities`，已知能力/连接器/技能安全状态元数据；第三方安装、联网执行、任意命令未授权 |
| 合并/发布 | 独立人工验收，CEO 不可签名、自动发布或合并 |
| 官方付费 API | 可管理和绑定，当前受限执行链尚未验证可强制计费，不开放运行 |

开发、安全审查、代码审查三个角色只在真实执行任务时做预检，其他管理操作不要求团队配置齐全。当前受限流水线每种角色须唯一、绑定可用官方订阅账号。已有可用模型在账号组范围内动态选择，配置/身份变化需新的范围确认。八文件限制、单文件 32 KiB、已有源码上下文总量约 24,000 字符、完整审查差异上限 14,000 字符、保护路径及 CLI 单行 64 KiB 限制仍然存在，不是通用自由编码环境。

## 交付协议

单文件与多文件都使用**唯一最终 JSON 对象**，键为任务精确路径、值为完整 UTF-8 文件文本。例如：

```json
{"src/a.py":"value = 1\n","src/b.py":"value = 2\n"}
```

只有独立最终事件才可交付，聊天、思考、工具调用与完整文件分开。不接受 DSML/full-width 模型标记、错误或重复路径、无效编码、语法、多个/缺失最终对象；所有对象校验后才写文件，不静默清洗、不自动重试。状态含明确 `delivery_*` 错误码。审查结论亦要求独立 JSON，不从正文中截取一个看似通过的对象。真实模型服务效果仍需主人批准后的真机限额验收。

## 操作参数快速索引

每次签名 `routine` 接收 `{"target","grant","op","args"}`，由签名器补充 nonce/time。下面只列 `args`，ID/版本采用实际查询结果，绝不猜测。

| op | args |
|---|---|
| project.list / team.list / model.list / capabilities | `{}` |
| project.get | `{"project":1}` |
| team.create | `{"name":"小型开发团队"}` |
| team.update / team.archive | `{"team":2,"revision":1,"name":"新名称"}`（归档不带 name） |
| project.bind | `{"project":1,"team":2}`（解绑 team 为 null） |
| role.list | `{"team":2}` |
| role.create | `{"team":2,"template":"developer","account":3,"model":5}`（可选 name、prompt、reasoning） |
| role.update | `{"role":4,"version":1,"account":3,"model":5}`（可选 name、prompt、reasoning；清除绑定 account 与 model 均为 null） |
| task.card | 见下方完整任务卡 |
| task.list | `{"project":1,"cursor":0}`（最多 50 条；cursor 取末条任务 ID） |
| task.status / task.schedule | `{"task":6}` |
| task.execute | `{"task":6,"version":"task.schedule 返回的精确版本"}` |
| task.reassign / task.adjust | `{"task":6,"version":"编排版本","role":4}`；调整优先级使用 priority 0–10 替代 role |
| task.stop / task.pause / task.resume | `{"task":6}`（停止请求未确认终止时继续读取状态） |
| task.events | `{"task":6,"cursor":0}`（最多 50 条；末条事件 ID 用于续页） |
| task.evidence / task.usage | `{"task":6}` |
| task.result / task.diff | `{"task":6,"path":"src/feature.py","cursor":0}`（仅可信交付，校验文件摘要、当前提交；最多 4,000 字符每页，使用 next 续页） |
| budget.list | `{"project":1}`（可选 task ID） |
| budget.lower | `{"project":1,"unit":"tokens","window":"total","cap":10000,"revision":0}`（可选 task ID，已有策略用实际 revision；只允许新增有限上限或降低） |

任务卡示例：

```json
{
  "project": 1, "role": 4, "title": "补充业务模块",
  "goal": "Implement the agreed input contract",
  "plan": "Update the existing parser and add the small helper. Preserve the API contract.",
  "nonGoals": "Do not change authorization, dependencies or build settings.",
  "tests": ["Existing return values are preserved", "Invalid input is rejected"],
  "files": ["src/parser.py", "src/helper.py"],
  "dependencies": [], "verify": false
}
```

`verify:true` 仅在该根的固定测试已获主人许可并摘要一致时允许。文件范围/字段不符合、角色不具备执行能力、账户或基线改变时返回明确拒绝，不启动模型。失败后的修复须新建明确任务，不由接口自动重试。

## 2027-01-02 本轮隔离验收

代码冻结提交：`00f45dbacbf97fb1e9e1076cb8431c5ab3b6e9aa`（后续仅补本文与契约文档）。基线为签名 RC.5 `5fa87fd81bdb22664a114341417fefca707e48a0`。运行环境为独立 Linux Dot 云电脑，没有启动原生/本地/云端 Codex 会话，不接触 Tenno 安装配置及真实模型账号。

| 检查 | 证据 |
|---|---|
| 后端全量 pytest | **348 passed / 1 skipped / 0 failed**，退出码 0，274.13 秒 |
| 前端全量 Vitest | **12 files / 78 tests passed**，退出码 0 |
| TypeScript + Vite | 正式生产构建成功 |
| 回环签名 | 临时实际 Ed25519 signer → sidecar CLI 转发 → Uvicorn HTTP，仅隔离凭据库与测试项目；设备信任、重启、重放拒绝、单次范围批准、新版取代旧版授权及撤销全部通过 |
| 任务链 | 使用合成 WorkBuddy/Codex 事件，实际 Git worktree 和 SQLite；一次授权、两个项目、已有及新文件、固定项目测试、独立安全和代码审查、可读结果/diff、失败交付全拒且不自动重试；源项目不被覆盖 |
| 真实服务冒烟 | Uvicorn + WebSocket，真实 5 项测试任务全部进入审批与合并，实时 131 条消息，Git 原工作区干净；仅隔离测试模拟账号 |
| GUI Playwright | **未完成页面验收**：测试服务成功启动，Linux Chromium 启动脚本无实际二进制，官方测试浏览器下载 403。9 项因浏览器未启动失败、另 5 项未执行，未发生页面级断言；需后续真实 Windows/CI 回归 |
| Rust / Tauri / Windows 安装及签名自动更新 | 本轮未执行、未改 Rust；需候选 CI 与 Windows 真机验证 |
| 真实订阅模型效果、实际消耗及付费路由 | 未运行；禁止从合成用量推算真实额度或承诺实际模型完成率 |

首次完整回归曾在新增可信成果校验发现 Artifact 导入遗漏及隔离测试状态串扰；已修复后定向验证并重新运行最终全量，零失败。现存 pytest 警告包含已有预算 UTC API 弃用和 P01 控制测试未 await 的警告，本轮未将其解释为新功能通过证据。

本轮不修改正式发布版本、不建立标签、不推送、不签名、不安装。恢复包仅包含 Git 源码增量；正式发布必须经过所有者授权、Windows CI/签名更新验证及候选版本一致性检查。
