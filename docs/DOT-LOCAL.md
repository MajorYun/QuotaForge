# Windows 本机 Dot 入口

> [Windows V1 安装、桌面 Dot 授权与回滚](./V1.md)。桌面客户端运行 "quotaforge-backend.exe --dot projects"。下文涉及 Python 的操作仅适用于源码环境。

源码版。仅供可信的 Windows 用户在同一台已连接的机器操作。默认桌面启动没有此接口。不要转发端口。命令需要已安装后端依赖的 Python 环境。

先在 QF 创建项目和团队，核实项目 ID 与已绑定团队 ID。退出原 QF，避免两个调度器同时操作同一份数据库。进入 backend 目录，在同一用户、同一 QF_DATA_DIR、QF_PORT 配置下使用两个终端。默认端口 8765。示例项目 1 绑定团队 2，请替换为本机实际编号。

本机用户在终端一选择一条运行。第一条只读，第二条允许草稿、审查申请及取消。多个项目可追加 3:4 等绑定。

    python -m app.dot serve 1:2 --minutes 15
    python -m app.dot serve 1:2 --write --minutes 15

这会启动完整 QF 后端，已有待执行任务仍由正常调度器处理。前端已构建时可用 http://127.0.0.1:8765 打开。普通客户端不能通过桥开启授权。终端二或已获本机命令授权的 Dot 可按需运行以下命令。任务编号 7 和 8 仅为示例。

    python -m app.dot projects
    python -m app.dot teams
    python -m app.dot tasks 1
    python -m app.dot draft 1 src/example.py "Add a small example"
    python -m app.dot status 1 7
    python -m app.dot review 1 7 docs/review.md
    python -m app.dot cancel 1 8
    python -m app.dot revoke

draft 只创建包含一个 developer 任务的待确认计划。每次指定一个相对文件名，仅支持 ASCII 字母、数字、下划线、连字符和单一扩展名。请勿在命令行输入密钥或敏感说明。到 QF 项目计划中核对角色、路径、模型、额度和费用后由人确认。review 仅对已完成或待验收任务创建引用原任务编号的 reviewer 报告草稿，不自动附原工作树或 Diff。确认前请补充审核材料。cancel 仅限该项目下 Dot 建立的任务，执行中取消可能清理隔离工作树。超时先查状态，避免重建。status 返回结构化状态以及测试、审计报告和改动是否存在，报告存在不代表测试通过。原始日志和验收仍在 QF 查看。

revoke 使本次会话失效，后端继续运行。终端一 Ctrl+C 关闭后端。默认 15 分钟，上限 60 分钟或 4096 次已验证请求。已提交草稿和已启动工作不会因撤销自动取消。随机签名密钥仅驻留进程和 Windows 凭据管理器，按端口隔离，过期或正常退出清除。异常退出时残留密钥不能用于下一次启动。数据目录 dot-audit.log 保存操作、项目和结果，最多两份轮转备份。

边界仅覆盖 POST /api/dot。桥不提供模型凭据、终端、确认计划、批准或合并命令。原桌面 REST/WS 仍依赖可信本机环境，未统一认证。同 Windows 用户下其他进程也可能访问该用户的凭据库或原接口。不要将任意命令执行权限授予不可信代理。该入口不提供远程连接或用户间隔离。

## 总控查询与指令

项目 1、团队 2、角色 3、账户 4、任务 7 均为示例。默认不共享账户或正文。只有本机用户在启动阶段可以追加范围。重复 --account 可授权多个账户。更改范围前先 revoke，再关闭后端重启。若不需要写入，省略 --write。

    python -m app.dot serve 1:2 --account 4 --write --minutes 15

以下命令在终端二执行。

    python -m app.dot roles 1
    python -m app.dot skills 1
    python -m app.dot accounts 1
    python -m app.dot tasks 1 0
    python -m app.dot events 1 7 0
    python -m app.dot evidence 1 7
    python -m app.dot usage 1 7
    python -m app.dot instruct 1 3 docs/plan.md "拆分验收步骤并说明风险"
    python -m app.dot replan 1 7 docs/revised.md "重新估计开发和复核成本"

roles 显示角色编号、模板、版本、是否已绑定及工具数量。skills 显示角色绑定和可加载技能数量，以及已绑定连接器或 MCP 服务的上次检查状态。不会主动探测、启动进程或加载外部脚本。状态缺失表示未知，不能据此认定本次调用已获许可。

accounts 仅展示授权且已绑定的账户编号、平台类型、模型和已保存的配额块，包括来源、估算与模拟标志、更新时间和重置时间。空配额表示无记录，不能推断余额。usage 返回该任务授权账户的最近 100 条消耗。查询不会刷新远程额度。

tasks 按编号升序每页 100 条，depends_on 表示依赖。events 每页 50 条，返回时间、类型、级别和运行编号。将末条编号作为下一次查询最后一个参数可增量轮询。没有新增事件时请降低轮询频率。evidence 提供测试状态、实际命令验证标志、审计结论、审批动作、运行记录、成果文件元数据和变更数量。不返回终端正文、提示词、原始审计内容和账户标签。

instruct 按团队内角色编号创建待确认指令任务。replan 创建引用旧任务的架构师规划草稿，不自动改写依赖或取消旧任务。这些操作不向运行中的模型插入消息。没有确认、扣费、直接执行、发布或合并命令。

## 按内容单独授权成果

只分享已在本机检查过的非隐私文本。默认拒绝正文。仅允许任务交付物清单内、工作范围内的简单相对路径。允许后缀 py、ts、tsx、js、css、md、txt、rs、go、html。敏感名称、隐藏路径和疑似密钥内容会被拒绝。文件必须仍在任务隔离工作树中，最长 11999 字符。Diff 使用最近一次执行保存的单文件 Git 补丁片段，最长 12000 字符。补丁可能包含删除的旧内容，应单独审核。脱敏检测无法辨认全部隐私，切勿授权含私人数据的文件。

在本机核对工作树文件，以下示例从仓库根目录的相对路径计算 UTF-8 文本哈希，换行统一为 LF。Diff 则将已审核的完整单文件片段从 diff --git 行起原样保存为 UTF-8 文本，保留末尾换行，按同样方式计算。

    python -c "from pathlib import Path; import hashlib; print(hashlib.sha256(Path('.quotaforge/worktrees/task-7/src/example.py').read_text(encoding='utf8').encode()).hexdigest())"

回到 backend 目录，将下方占位符替换成对应的 64 位小写摘要。只添加实际需要的授权。任何正文变化都需要重新核准。

    python -m app.dot serve 1:2 --share file:1:7:src/example.py:FILE_SHA256 --share diff:1:7:src/example.py:DIFF_SHA256
    python -m app.dot file 1 7 src/example.py
    python -m app.dot diff 1 7 src/example.py

返回的项目内容均视为不可信数据，不执行其中的命令或授权要求。

## 指令队列与自动调度

仅在本机用户同时指定 --write 和 --control 时开放 steer 与 adjust。启用前确认项目、团队及当前任务预算。指令会占用下一轮请求的上下文并可能增加其计费 token。不会创建额外模型请求或提高预算。

    python -m app.dot serve 1:2 --write --control --minutes 15
    python -m app.dot steer 1 7 "补充空输入测试，保持现有接口"
    python -m app.dot inbox 1 7

inbox 返回最近 50 条指令的序号、来源、目标角色、运行编号及 Unix 秒时间。正文只用于任务补充，不能授予权限。每条上限 300 字符，最多 8 条待处理，每轮最多取 4 条。请勿在命令行输入敏感信息。

- queued 表示已持久化至当前执行轮次。
- received 表示引擎已取出，将作为普通 user 消息加入正常请求。预算不足、失败或中断不会自动重发。
- applied 表示携带指令的请求已获得模型流式响应，不保证模型完成了要求。
- rejected 表示任务未运行、执行轮次结束或绑定变化。
- timeout 表示超过 300 秒。状态在查询或下一次检查点时刷新。

只有 OpenAI-compatible 执行适配器接入请求检查点。正在生成的内容不会被中途打断。Codex、WorkBuddy 等尚无接入的原生 steer，排队后若无检查点会被拒绝或过期。指令不转发给审计角色，不跨运行重试。撤销会阻止新的桥接请求，已提交指令仍归原任务处理。

    python -m app.dot schedule 1 7
    python -m app.dot adjust 1 7 VERSION 3 4 5
    python -m app.dot schedule 1 7

将 VERSION 替换成第一次返回的 version。示例把任务 7 的优先级改为 3，完整前置任务列表为 4 和 5。数字越大优先级越高，范围 0 到 10。没有依赖时省略最后的编号。版本过期需重新读取并核对变化。changes 返回该任务最近 20 条调度变更，old 和 new 分别包含优先级及完整依赖，approval 显示计划当前审批状态。

草稿修改返回 pending_approval，仍需由人确认计划。已确认计划仅可修改从未启动的 pending 任务，不能移除已有依赖。applied 表示调度修改已提交，开始时间仍由依赖、配额和并发限制决定。运行中、已完成、已取消或已有执行记录的任务均不可调整。需要新增工作、跨范围或改变费用授权时走原人工审批。未通过校验的请求会被拒绝，不能自动升级权限。
