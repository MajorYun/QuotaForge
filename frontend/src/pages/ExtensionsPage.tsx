import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, Blocks, Cable, FileCode2, Info, Puzzle, ShieldCheck, Sparkles, Wrench } from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../lib/store'
import { useProject, useTeams } from '../lib/queries'
import { EmptyState, SectionTitle } from '../components/ui/primitives'

interface ExtensionSlot {
  key: string
  implemented?: boolean
  title: string
  description: string
  icon: typeof Blocks
  backend: string
  note: string
  whatYouCanDo: string
  link: string
  linkLabel: string
}

const SLOTS: ExtensionSlot[] = [
  {
    key: 'mcp',
    implemented: true,
    title: 'MCP 服务器',
    description: '为 Agent 接入外部工具与数据源（Model Context Protocol）。',
    icon: Blocks,
    backend: 'MCP 服务器（stdio）已由后端提供：注册、真实握手检查、启用/停用、可用工具与导出配置（/api/extensions/mcp）。',
    note: '未检查前状态保持 unknown，不显示为已连接；HTTP/SSE 传输不支持。',
    whatYouCanDo: '在「能力中心 → 插件与连接器」注册并检查 MCP 服务器，再在专家 allowed_tools 中加入 mcp:<name> 或 mcp:<name>:tool*。',
    link: '/capabilities?tab=plugins',
    linkLabel: '前往能力中心 · 插件',
  },
  {
    key: 'skills',
    implemented: true,
    title: 'Skills 技能包',
    description: '可复用的角色技能与提示词模板，供 Agent 按需调用。',
    icon: Sparkles,
    backend: 'Skills 清单、SKILL.md 原文与附件只读可用；托管技能支持安装（本机目录 / Git）、zip 导入导出、更新、回滚、卸载、写入 SKILL.md（带 sha256 冲突检测与版本快照）与启用范围（/api/skills/...）。',
    note: '仓库 / 用户目录的内置技能保持只读，导出后可重新导入为托管技能再编辑；写入前请核对来源与脚本内容。',
    whatYouCanDo: '在「能力中心 → Skills」安装 / 导入托管技能、编辑 SKILL.md、比较版本差异与回滚、配置按专家 / 项目的启用范围。',
    link: '/capabilities?tab=skills',
    linkLabel: '前往能力中心 · Skills',
  },
  {
    key: 'connectors',
    implemented: true,
    title: '连接器',
    description: '连接代码托管、工单或其他外部服务的能力（GitHub / 文档 / 搜索 / 科研数据 / 设计 / 数据库 / Playwright）。',
    icon: Cable,
    backend: '连接器支持凭据授权（SecretStore）、真实连接测试与声明工具查询（/api/connectors）；OAuth 浏览器回调仍未实现，使用 Token 授权。',
    note: '连接测试执行真实探测（官方 API / HTTP / TCP / 本地运行时）；失败时显示「故障」，不伪称已连接。工具定义可查询，实际注入任务执行链路仍需集成。',
    whatYouCanDo: '在「能力中心 → 插件与连接器 → 连接器 · 扩展目录」授权、连接测试、查看工具并撤销凭据。',
    link: '/capabilities?tab=plugins',
    linkLabel: '前往能力中心 · 连接器',
  },
]

function ProjectRules() {
  const { selectedProjectId } = useAppState()
  const { data: project, isLoading } = useProject(selectedProjectId)
  const { data: teams = [] } = useTeams()
  const team = teams.find((t) => t.id === (project?.team_id ?? -1)) ?? null
  if (selectedProjectId === null) {
    return <EmptyState icon={<FileCode2 size={19} />} title="尚未选择项目" description="在左侧选择一个本地项目后可查看项目规则。" className="!py-6" />
  }
  if (isLoading) return <div className="text-[12px] text-text-muted">正在读取项目信息…</div>
  if (!project) return <div className="text-[12px] text-text-muted">项目不存在或已被移除。</div>
  const rows: Array<[string, string]> = [
    ['项目路径', project.path],
    ['基准分支', `${project.base_branch} @ ${project.base_commit.slice(0, 10)}`],
    ['代码目录', project.code_dir],
    ['资源目录', project.art_dir],
    ['测试命令', project.test_command || '未配置'],
    ['绑定团队', team ? `${team.name}（${team.roles.length} 个角色）` : project.team_name ?? '未绑定'],
    ['允许写入的路径', '由每个任务的 allowed_paths 约束（创建/编辑任务时设置）'],
    ['命令执行', '受只读守卫白名单约束：仅允许白名单程序且禁止 shell 元字符，由后端强制执行'],
  ]
  return (
    <div className="overflow-hidden rounded-[8px] border border-border bg-bg-elev">
      <table className="qf-table">
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k}>
              <td className="w-[150px] text-text-muted">{k}</td>
              <td className="mono break-all text-text">{v}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function ExtensionsPage() {
  const navigate = useNavigate()
  const [active, setActive] = useState('mcp')

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 border-b border-border px-5 pb-3 pt-4">
        <h1 className="flex items-center gap-2 text-[18px] font-semibold tracking-[-0.02em] text-text">
          <Puzzle size={18} className="text-accent-strong" />
          扩展中心
        </h1>
        <p className="mt-1 max-w-[820px] text-[12px] leading-relaxed text-text-muted">
          扩展能力总览与项目规则。MCP 服务器、Skills、插件与开发工具的完整交互已迁入「能力中心」；前端只接入后端真实存在的接口，尚未提供接口的能力如实标注「需要后端接口」，不展示假开关或假数据。
        </p>
      </div>

      <div className="scroll-area min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div className="mx-auto max-w-[1100px] space-y-4">
          {/* 需要后端接口横幅 */}
          <div className="flex items-start gap-2.5 rounded-[8px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-3.5 py-3">
            <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" />
            <div className="min-w-0 text-[12px] leading-relaxed text-text">
              <div className="font-medium text-text">扩展能力已迁移到「能力中心」，本页保留为扩展总览与项目规则入口</div>
              <div className="mt-0.5 text-text-muted">
                MCP 服务器（stdio，含来源绑定与配置版本差异）、Skills（托管技能安装 / 导入导出 / 更新回滚 / SKILL.md 编辑 / 启用范围）、连接器（凭据授权 / 连接测试 / 工具查询）、扩展目录安装、Git 写操作（暂存 / 提交 / 推送 / PR）与 Python pdb 调试会话均已由后端提供；OAuth 浏览器回调仍未实现，连接器使用 Token 授权。详情见能力中心与安全中心。
              </div>
            </div>
          </div>

          {/* slot cards */}
          <div className="grid gap-3 lg:grid-cols-3">
            {SLOTS.map((slot) => {
              const Icon = slot.icon
              const isActive = active === slot.key
              return (
                <button
                  key={slot.key}
                  type="button"
                  onClick={() => setActive(slot.key)}
                  className={clsx(
                    'flex flex-col gap-1.5 rounded-[9px] border px-3.5 py-3 text-left transition-colors',
                    isActive ? 'border-[color-mix(in_srgb,var(--accent)_60%,transparent)] bg-accent-soft' : 'border-border bg-bg-elev hover:border-border-strong hover:bg-bg-hover',
                  )}
                  aria-pressed={isActive}
                >
                  <div className="flex items-center gap-2">
                    <Icon size={15} className={isActive ? 'text-accent-strong' : 'text-text-faint'} />
                    <span className="text-[13px] font-semibold text-text">{slot.title}</span>
                    <span className={clsx('ml-auto rounded-[4px] border px-1.5 py-[1px] text-[10px]', slot.implemented ? 'border-[color-mix(in_srgb,var(--success)_40%,transparent)] text-success' : 'border-dashed border-border-strong text-text-faint')}>{slot.implemented ? '能力中心可用（部分）' : '需要后端接口'}</span>
                  </div>
                  <div className="text-[11.5px] leading-relaxed text-text-muted">{slot.description}</div>
                </button>
              )
            })}
          </div>

          {/* detail */}
          {SLOTS.map((slot) => {
            if (slot.key !== active) return null
            const Icon = slot.icon
            return (
              <section key={slot.key} className="rounded-[9px] border border-border bg-bg-elev p-4">
                <div className="flex items-center gap-2">
                  <Icon size={16} className="text-accent-strong" />
                  <h2 className="text-[14px] font-semibold text-text">{slot.title}</h2>
                  <span className={clsx('rounded-[4px] border px-1.5 py-[1px] text-[10px]', slot.implemented ? 'border-[color-mix(in_srgb,var(--success)_40%,transparent)] text-success' : 'border-dashed border-border-strong text-text-faint')}>{slot.implemented ? '部分可用' : '需要后端接口'}</span>
                </div>
                <div className="mt-2.5 grid gap-2.5 md:grid-cols-3">
                  <div className="rounded-[7px] border border-border bg-bg p-3">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">
                      <Info size={11} />
                      当前状态
                    </div>
                    <div className="mt-1.5 text-[12px] leading-relaxed text-text-muted">{slot.backend}</div>
                    <div className="mt-2 text-[11.5px] leading-relaxed text-text-faint">{slot.note}</div>
                  </div>
                  <div className="rounded-[7px] border border-border bg-bg p-3">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">
                      <Wrench size={11} />
                      现在可以做什么
                    </div>
                    <div className="mt-1.5 text-[12px] leading-relaxed text-text-muted">{slot.whatYouCanDo}</div>
                    <button type="button" className="btn btn-sm mt-2.5" onClick={() => navigate(slot.link)}>
                      {slot.linkLabel}
                    </button>
                  </div>
                  <div className="rounded-[7px] border border-dashed border-border bg-bg p-3">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">
                      <ShieldCheck size={11} />
                      安全边界
                    </div>
                    <div className="mt-1.5 text-[12px] leading-relaxed text-text-muted">
                      扩展能力接入后端后，必须遵循与现有任务相同的边界：只读守卫白名单执行命令、按任务 allowed_paths 限制写入、所有操作写入审计事件。
                    </div>
                  </div>
                </div>
              </section>
            )
          })}

          {/* project rules */}
          <section className="space-y-2">
            <SectionTitle
              title="项目规则"
              description="来自后端真实项目配置：路径、分支、目录、测试命令与团队绑定"
              className="!items-end"
            />
            <ProjectRules />
          </section>
        </div>
      </div>
    </div>
  )
}
