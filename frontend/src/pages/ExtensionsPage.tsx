import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, Blocks, Cable, FileCode2, Info, Puzzle, ShieldCheck, Sparkles, Wrench } from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../lib/store'
import { useProject, useTeams } from '../lib/queries'
import { EmptyState, SectionTitle } from '../components/ui/primitives'

interface ExtensionSlot {
  key: string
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
    title: 'MCP 服务器',
    description: '为 Agent 接入外部工具与数据源（Model Context Protocol）。',
    icon: Blocks,
    backend: '后端尚未提供 MCP 服务器注册与连接接口（无 /api/mcp 等路由）。',
    note: '前端不提供“添加 MCP 服务器”的假按钮，也不展示虚构的已连接服务器。',
    whatYouCanDo: '在「AI 团队」中为角色配置允许使用的工具（allowed_tools）；MCP 接入需等待后端接口。',
    link: '/team',
    linkLabel: '前往 AI 团队',
  },
  {
    key: 'skills',
    title: 'Skills 技能包',
    description: '可复用的角色技能与提示词模板，供 Agent 按需调用。',
    icon: Sparkles,
    backend: '后端尚未提供 Skill 安装、发现或执行接口。',
    note: '当前与技能最接近的真实能力是「角色模板」与角色的系统提示词，可在 AI 团队中查看与编辑。',
    whatYouCanDo: '在「AI 团队」中基于角色模板创建角色并配置系统提示词、推理强度与权限。',
    link: '/team',
    linkLabel: '查看角色模板',
  },
  {
    key: 'connectors',
    title: '连接器',
    description: '连接代码托管、工单或其他外部服务的能力。',
    icon: Cable,
    backend: '后端尚未提供连接器授权与 OAuth 回调接口；平台账号接入在「平台与账号」中完成。',
    note: '现有真实集成仅为平台账号（Codex / WorkBuddy / OpenAI 兼容 / 模拟平台），不伪造第三方连接器。',
    whatYouCanDo: '在「平台与账号」中添加或检查平台账号与凭据。',
    link: '/providers',
    linkLabel: '前往平台与账号',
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
          MCP、Skills、连接器与项目规则。前端只接入后端真实存在的接口；尚未提供接口的能力会如实标注「需要后端接口」，不展示假开关或假数据。
        </p>
      </div>

      <div className="scroll-area min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div className="mx-auto max-w-[1100px] space-y-4">
          {/* 需要后端接口横幅 */}
          <div className="flex items-start gap-2.5 rounded-[8px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-3.5 py-3">
            <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" />
            <div className="min-w-0 text-[12px] leading-relaxed text-text">
              <div className="font-medium text-text">扩展能力需要后端接口</div>
              <div className="mt-0.5 text-text-muted">
                MCP 服务器管理、Skills 安装与执行、连接器授权都需要后端提供对应的 API、存储与权限模型。目前后端没有这些接口，因此本页只展示能力说明与当前可用的替代入口，不提供任何无法生效的操作。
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
                    <span className="ml-auto rounded-[4px] border border-dashed border-border-strong px-1.5 py-[1px] text-[10px] text-text-faint">需要后端接口</span>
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
                  <span className="rounded-[4px] border border-dashed border-border-strong px-1.5 py-[1px] text-[10px] text-text-faint">需要后端接口</span>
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
