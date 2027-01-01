# 桌面 CEO v2 候选

## 使用与信任边界

仅在带桌面会话守卫的现有 IPv4 回环服务中注册。没有新增监听器。使用「奶龙授权」主入口，旧 Dot 授权独立折叠显示。默认只读、持续到主人撤销。管理与规划可调整空闲团队和草稿；管理与执行开发同时允许运行受限任务、调整团队。角色版本仍固定，改变后原执行任务安全停止。仅允许一个配对。可选最长 31 天或持续至撤销。跨重启模式以 Windows 凭据管理器中的摘要校验本机公开授权状态，保留期限、剩余启动次数与防重放记录。重启不恢复正在执行的任务或未启动草稿的执行权。基线、身份或存储校验失败须重新配对。撤销立即关闭新请求准入，未提交的处理在返回前复查，活动执行请求中断。已经发送给提供方的信息、已消耗额度和已经提交的操作无法追回。配对、调用结果和撤销写入本地日志。

客户端必须在独立于 QF 的受保护环境生成并保管私钥，通过可信通道核对公钥与本机目标。勿把私钥放进应用、共享目录、日志或参数。客户端使用专属 POSIX 文件，跨机传递需要已有的可信通道。签名只认证请求，客户端必须另行确认真实服务端。不能防御已控制同用户会话、凭据管理器、桌面进程或客户端的恶意程序。

1. 云端安装 Python cryptography，在仓库外创建专用 0700 目录。执行 `python -I scripts/ceo-sign.py init /private/ceo/key`。示例路径须换成绝对私有路径。仅输出公钥和指纹。
2. 桌面生成挑战，在 180 秒内将挑战 JSON 经标准输入交给同一命令的 `proof` 子命令。将输出粘贴回桌面，对照 init 指纹，选择项目、模型、已有路径、验证和期限后确认。
3. 云端用 `sign` 子命令从标准输入接收请求，如 `{"target":"127.0.0.1:8765","grant":"替换为授权编号","project":1,"team":3,"op":"roles","args":[]}`。仅将输出信封送到目标桌面的 `quotaforge-backend.exe --ceo-forward` 标准输入并关闭输入。返回 JSON，拒绝时进程非零退出。不要把密钥复制到桌面。

## 协议

桌面会话 POST `/api/desktop/ceo` 支持 action 为 status、revoke、challenge、preflight 或 pair。preflight 接收 pair 的范围但不含证明、公钥或指纹，返回 {ready:true,models:[{label,execution_error}]}，或安全中文错误。不启动模型、不签发授权、不消耗挑战。先检查范围再生成配对码；范围问题可在有效期内修正。当前仍需一次手工复制证明来回，不提供自动配对。pair 还需 proof、fingerprint、persistent、edits、profiles、 project、team、public（小写 64 位十六进制）、minutes、ops、pairs（账号和模型整数 ID 二元组列表）。execute 另需 taskLimit、requestLimit，每个任务预留三次 CLI 启动。订阅额度或积分可能消耗，启动次数不是金额保证。限制不接受 API 密钥账号。公钥指纹为 SHA256。模型的能力、来源或可用性改变会固定新身份；同样信息刷新不会改变授权。旧版带模型的持续授权需重新配对。受限执行仅使用项目目录之外官方启动器，Codex 只读且拒绝审批，WorkBuddy plan 且无模型工具，Windows npm 启动器仍需真机验证。

客户端向 `/api/ceo/v2` POST，无查询、Origin 或分块传输。最多 8192 字节，JSON 对象仅含 grant（配对返回的 id）、target（127.0.0.1 加冒号及实际端口）、project、team、time（整数 Unix 秒，过去 120 秒至未来 10 秒）、nonce（16 随机字节的小写十六进制，单次，最多 4096 次）、op、args（字符串数组）。使用 Python json.dumps 的 sort_keys=True、ensure_ascii=False、separators=(',',':') 编码 UTF-8。对 ASCII 前缀 `QuotaForge.CEO.v2\nPOST\n/api/ceo/v2\n` 加原始请求体做 Ed25519 签名，在 X-QF-CEO 中发送小写十六进制。可运行示例见 tests/test_ceo_v2.py 的 paired。

| 操作 | 参数与限制 |
|---|---|
| roles、models、tasks | 前两项无参数，任务可传游标 |
| status、schedule、evidence、usage、events | 任务 ID，events 可再传游标。仅当前项目和团队。未知用量不推算，thread_total 是线程累计，不能按事件累加。历史数据可能缺少缓存、上下文和积分信息 |
| team_create | 名称。仅建未绑定团队，由主人绑定后重新配对 |
| bind、prompt | 角色 ID、当前版本、账号 ID 和模型 ID 或新提示词。仅独占且空闲团队，保留版本。角色改变会影响后续原生任务 |
| draft | 角色 ID、中文标题、原文指令、1 至 8 个文件。每参数最多 1024 字符 |
| card | 单个 JSON 字符串最多 6000 字符，含 role 整数、title、goal、plan、nonGoals、tests 字符串列表、files 路径列表、dependencies 整数列表。只接受同项目团队已合并的前置任务，在计划中保留。tests 为验收要求。edit 是 files 中已存在的授权子集，其余必须是新文件。verify 必须匹配授权的 profiles，空数组或只含 python-project |
| adjust、reassign | 草稿任务 ID 加计划版本和优先级，或草稿任务 ID 加新角色 ID |
| execute | 任务 ID、计划 ID、schedule 返回的版本。仅本次授权所建单节点计划，核对角色、预算和配额，限 developer，禁止自定义命令、模型工具、自动重试、自动合并和发布 |
| pause、stop | 任务 ID。限非运行中的排队任务，stop 也可停止草稿或已暂停任务。运行中使用原生控制或撤销 |
| repair | 本授权已执行且失败的任务 ID、定向修正说明。一次关联新草稿，保留原任务和证据，重新生成和双审，须显式 execute 并占用新额度。没有自动循环 |

## 验收边界

在团队页从模板增加安全工程师，绑定 WorkBuddy DeepSeek，开发绑定 WorkBuddy，审计绑定受支持的独立审计角色。现有六角色不会自动增加调用。CEO 执行限定 backend、frontend、src、docs、tests 下 1 至 8 个明确目标，所有目标必须有差异。已有文件限单个 32 KiB、合计 24000 字符，原文仅发给已授权模型。执行固定 git diff --check。启用 python-project 前，主人须审查并提交 tests/qf_verify.py，在桌面 PATH 提供可信 python。固定执行 python -I -B -S tests/qf_verify.py，30 秒超时，退出码决定成败。该脚本与依赖以用户权限运行，Git 工作树不隔离系统权限，勿加载未经信任的代码。未启用或未启动则功能测试标为 not_run。完整差异超过 14000 字符或存在二进制差异时停止。安全预审通过才进入下一审计，合并需原生人工批准并匹配已审提交。不允许通过此接口读取凭据、原始工具输入输出、会话正文或文件。脱敏自由文本仍需信任审计者，无法保证识别无标记秘密。

仅新建的一次性 Codex 审计在本地 schema 明确支持时设置 ephemeral，其他情况记录回退提示，继续工作保留会话。不会删除已有聊天。参考 [Codex SDK API](https://github.com/openai/codex/blob/main/sdk/python/docs/api-reference.md)。

在 backend 运行 `python -m pytest tests/test_ceo_transport.py tests/test_ceo_v2.py tests/test_delegation.py tests/test_desktop_session.py`。测试使用隔离数据库、临时 Git、内存密钥和模拟模型。仍需在 Windows 验证桌面交互、客户端身份和实际 CLI 能力。本次无数据库结构变更。回滚前撤销两类授权、停止任务并备份数据，再还原候选代码。已提交的业务数据和角色版本不会随代码回滚而清除。

## 2027-01-01 增量说明（B1–B7）

CEO v2 传输与授权协议不变（仍是独立签名信封、单连接、桌面会话守卫保护的回环端口）。新增 P0/P1 能力不改变既有 CEO 授权范围：控制意图幂等、硬预算预留、有效参数与工具白名单、独立双审、GitHub 导入和签名更新均沿既有权限边界运行，执行入口仍不得扩大授权或跳过人工闸门。迁移新增表与列（head `5e8c68bc826b`）对旧 v2 授权无新增授权，旧授权保持原范围。回归：`backend/tests/test_ceo_v2.py`、`test_ceo_transport.py`、`test_desktop_session.py`、`test_p01_*.py`；真实 Windows 交互与实机 CLI 仍标 `not_run`。详见 [API 契约](API.md) 的 2027-01-01 增量章节。
