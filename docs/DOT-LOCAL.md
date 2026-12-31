# Windows 本机 Dot 入口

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

draft 只创建包含一个 developer 任务的待确认计划。每次指定一个相对文件名，仅支持 ASCII 字母、数字、下划线、连字符和单一扩展名。请勿在命令行输入密钥或敏感说明。到 QF 项目计划中核对角色、路径、模型、额度和费用后由人确认。review 仅对已完成或待验收任务创建引用原任务编号的 reviewer 报告草稿，不自动附原工作树或 Diff。确认前请补充审核材料。cancel 仅限该项目下 Dot 建立的任务，执行中取消可能清理隔离工作树。超时先查状态，避免重建。status 返回脱敏摘要以及测试、审计报告和改动是否存在，报告存在不代表测试通过。完整证据和验收仍在 QF 查看。

revoke 使本次会话失效，后端继续运行。终端一 Ctrl+C 关闭后端。默认 15 分钟，上限 60 分钟或 4096 次已验证请求。已提交草稿和已启动工作不会因撤销自动取消。随机签名密钥仅驻留进程和 Windows 凭据管理器，按端口隔离，过期或正常退出清除。异常退出时残留密钥不能用于下一次启动。数据目录 dot-audit.log 保存操作、项目和结果，最多两份轮转备份。

边界仅覆盖 POST /api/dot。桥不提供模型凭据、终端、确认计划、批准或合并命令。原桌面 REST/WS 仍依赖可信本机环境，未统一认证。同 Windows 用户下其他进程也可能访问该用户的凭据库或原接口。不要将任意命令执行权限授予不可信代理。该入口不提供远程连接或用户间隔离。
