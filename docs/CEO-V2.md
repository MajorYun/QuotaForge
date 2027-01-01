# 桌面 CEO v2 候选

## 使用与信任边界

仅在带桌面会话守卫的现有 IPv4 回环服务中注册。没有新增监听器。Dot 面板内展开独立配对，先核对客户端 Ed25519 公钥和项目。默认仅开放任务、计划、角色和脱敏证据。选中的账号和模型限定用量与绑定。管理、草稿、执行分别授权，执行包含草稿管理。原 Dot 授权单独撤销。仅允许一个临时配对，最长 31 天，重启不恢复。撤销立即关闭新请求准入，未提交的处理在返回前复查，活动执行请求中断。已经发送给提供方的信息、已消耗额度和已经提交的操作无法追回。配对、调用结果和撤销写入本地日志。

客户端必须在独立于 QF 的受保护环境生成并保管私钥，通过可信通道核对公钥与本机目标。勿把私钥放进应用、共享目录、日志或参数。本候选只提供测试客户端，尚未对接正式客户端、操作系统私钥保管或跨机传输。签名只认证请求，客户端必须另行确认真实服务端。不能防御已控制桌面进程或数据库的本地恶意程序。

## 协议

桌面会话 POST `/api/desktop/ceo` 支持 action 为 status、revoke 或 pair。pair 还需 project、team、public（小写 64 位十六进制）、minutes、ops、pairs（账号和模型整数 ID 二元组列表）。execute 另需 taskLimit、requestLimit，每个任务预留三次 CLI 启动。订阅额度或积分可能消耗，启动次数不是金额保证。限制不接受 API 密钥账号。公钥指纹为 SHA256。

客户端向 `/api/ceo/v2` POST，无查询、Origin 或分块传输。最多 8192 字节，JSON 对象仅含 grant（配对返回的 id）、target（127.0.0.1 加冒号及实际端口）、project、team、time（整数 Unix 秒，允许偏差 15 秒）、nonce（16 随机字节的小写十六进制，单次，最多 4096 次）、op、args（字符串数组）。使用 Python json.dumps 的 sort_keys=True、ensure_ascii=False、separators=(',',':') 编码 UTF-8。对 ASCII 前缀 `QuotaForge.CEO.v2\nPOST\n/api/ceo/v2\n` 加原始请求体做 Ed25519 签名，在 X-QF-CEO 中发送小写十六进制。可运行示例见 tests/test_ceo_v2.py 的 paired。

| 操作 | 参数与限制 |
|---|---|
| roles、models、tasks | 前两项无参数，任务可传游标 |
| status、schedule、evidence、usage、events | 任务 ID，events 可再传游标。仅当前项目和团队。未知用量不推算，thread_total 是线程累计，不能按事件累加。历史数据可能缺少缓存、上下文和积分信息 |
| team_create | 名称。仅建未绑定团队，由主人绑定后重新配对 |
| bind、prompt | 角色 ID、当前版本、账号 ID 和模型 ID 或新提示词。仅独占且空闲团队，保留版本。角色改变会影响后续原生任务 |
| draft | 角色 ID、中文标题、原文指令、1 至 8 个文件。每参数最多 1024 字符 |
| card | 单个 JSON 字符串最多 6000 字符，含 role 整数、title、goal、plan、nonGoals、tests 字符串列表、files 路径列表、dependencies 整数列表。只接受同项目团队已合并的前置任务，在计划中保留。tests 为验收要求，不执行任意输入 |
| adjust、reassign | 草稿任务 ID 加计划版本和优先级，或草稿任务 ID 加新角色 ID |
| execute | 任务 ID、计划 ID、schedule 返回的版本。仅本次授权所建单节点计划，核对角色、预算和配额，限 developer，禁止命令、模型工具、自动重试、自动合并和发布 |
| pause、stop | 任务 ID。限非运行中的排队任务，stop 也可停止草稿或已暂停任务。运行中使用原生控制或撤销 |
| repair | 本授权已执行且失败的任务 ID、定向修正说明。一次关联新草稿，保留原任务和证据，重新生成和双审，须显式 execute 并占用新额度。没有自动循环 |

## 验收边界

在团队页从模板增加安全工程师，绑定 WorkBuddy DeepSeek，开发绑定 WorkBuddy，审计绑定受支持的独立审计角色。现有六角色不会自动增加调用。CEO 执行只新增 src、docs、tests 下一级规定文件，文件清单同时限定修改范围和交付物。真实命令仅固定 git diff --check，报告退出码。Python 另做进程内编译检查。功能测试未运行，需由主人另行验证。完整差异超过 14000 字符或存在二进制差异时停止。安全预审通过才进入下一审计，合并需原生人工批准并匹配已审提交。不允许通过此接口读取凭据、原始工具输入输出、会话正文或文件。脱敏自由文本仍需信任审计者，无法保证识别无标记秘密。

仅新建的一次性 Codex 审计在本地 schema 明确支持时设置 ephemeral，其他情况记录回退提示，继续工作保留会话。不会删除已有聊天。参考 [Codex SDK API](https://github.com/openai/codex/blob/main/sdk/python/docs/api-reference.md)。

在 backend 运行 `python -m pytest tests/test_ceo_v2.py tests/test_delegation.py tests/test_desktop_session.py`。测试使用隔离数据库、临时 Git、内存密钥和模拟模型。仍需在 Windows 验证桌面交互、客户端身份和实际 CLI 能力。本次无数据库结构变更。回滚前撤销两类授权、停止任务并备份数据，再还原候选代码。已提交的业务数据和角色版本不会随代码回滚而清除。
