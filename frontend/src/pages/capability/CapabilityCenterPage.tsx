import { useMemo, useRef, type KeyboardEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Blocks,
  BrainCircuit,
  Puzzle,
  ShieldQuestion,
  Sparkles,
  Wrench,
  type LucideIcon,
} from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'
import { useDevtools, useExtensionsSummary, useExperts, useSecurityOverview, useSkills } from '../../lib/queries'
import { ExpertPanel } from '../../components/capability/ExpertPanel'
import { SkillsPanel } from '../../components/capability/SkillsPanel'
import { PluginsPanel } from '../../components/capability/PluginsPanel'
import { DevToolsPanel } from '../../components/capability/DevToolsPanel'
import { StateBadge } from '../../components/capability/common'

type CapTab = 'experts' | 'skills' | 'plugins' | 'devtools'

interface TabDef {
  key: CapTab
  label: string
  icon: LucideIcon
  hint: string
  title: string
  description: string
}

const TABS: TabDef[] = [
  {
    key: 'experts',
    label: '专家管理',
    icon: BrainCircuit,
    hint: '专家、分类、提示词、版本、工具权限',
    title: '专家管理',
    description:
      '12 个领域分类（产品、架构、前端、后端、UI/UX、美术、测试、安全、运维、数据库、写作、学术科研）下的内置模板与团队角色。可创建、编辑、复制、删除、收藏，用 Monaco 编辑系统提示词并对比版本，配置模型与账户、工具权限与运行参数。',
  },
  {
    key: 'skills',
    label: 'Skills',
    icon: Sparkles,
    hint: '技能清单、SKILL.md、启用范围',
    title: 'Skills 技能包',
    description:
      '按 7 个分类浏览技能：说明、适用场景、示例、来源、版本、许可证、依赖与支持平台。SKILL.md 原文与附件清单读取本机技能目录；托管技能支持安装（本机目录 / Git）、zip 导入导出、更新、回滚、卸载、写入 SKILL.md（sha256 冲突检测 + 版本快照 + 版本差异）与按专家 / 项目的启用范围。内置只读技能导出后可重新导入为托管技能再编辑。',
  },
  {
    key: 'plugins',
    label: '插件与连接器',
    icon: Puzzle,
    hint: 'MCP 服务器、连接器分类、授权与工具',
    title: '插件与连接器',
    description:
      'MCP 服务器（stdio）支持注册、绑定可信来源（source_id，由后端按来源审核状态与操作审批校验启用）、真实握手检查（initialize / tools/list）、启停、可用工具查询、配置版本与差异、导出 Codex 配置。连接器（GitHub / 文档 / 搜索 / 科研数据 / 设计 / 数据库 / Playwright）支持凭据授权（SecretStore）、真实连接测试与声明工具查询；扩展目录按可信来源审核状态强制校验安装，并登记托管文件。',
  },
  {
    key: 'devtools',
    label: '开发工具',
    icon: Wrench,
    hint: '工具能力矩阵、按任务加载能力、用量与测试结果',
    title: '开发工具',
    description:
      '文件树、代码编辑、终端、搜索、Diff、Git、Worktree、编译、调试、测试与日志的真实能力状态。Git 写操作（暂存 / 提交 / 推送 / PR）需显式确认并写审计日志；调试为真实 Python pdb 会话桥接（启动 / 发送命令 / 停止）。选中任务后可查看本次调用加载的工具、MCP 关联、资源消耗与测试结果，以及 Agent 工作台产生的真实工具事件。',
  },
]

function isCapTab(value: string | null): value is CapTab {
  return value === 'experts' || value === 'skills' || value === 'plugins' || value === 'devtools'
}

const TAB_ORDER: CapTab[] = ['experts', 'skills', 'plugins', 'devtools']

export function CapabilityCenterPage() {
  const { wsStatus } = useAppState()
  const [searchParams, setSearchParams] = useSearchParams()
  const rawTab = searchParams.get('tab')
  const tab: CapTab = isCapTab(rawTab) ? rawTab : 'experts'
  const activeTab = TABS.find((t) => t.key === tab) as TabDef

  const focusTeamId = Number(searchParams.get('team') || 0) || null
  const focusRoleId = Number(searchParams.get('role') || 0) || null

  const expertsQuery = useExperts()
  const skillsQuery = useSkills()
  const summaryQuery = useExtensionsSummary()
  const devtoolsQuery = useDevtools()
  const securityQuery = useSecurityOverview()

  const counts = useMemo<Record<CapTab, string>>(() => {
    const experts = expertsQuery.data ? `${expertsQuery.data.experts.length}` : '·'
    const skills = skillsQuery.data ? `${skillsQuery.data.total}` : '·'
    const mcp = summaryQuery.data ? `${summaryQuery.data.mcp.server_count}` : '·'
    const tools = devtoolsQuery.data ? `${devtoolsQuery.data.tools.filter((t) => t.state !== 'unavailable').length}/${devtoolsQuery.data.tools.length}` : '·'
    return { experts, skills, plugins: mcp, devtools: tools }
  }, [expertsQuery.data, skillsQuery.data, summaryQuery.data, devtoolsQuery.data])

  const tabRefs = useRef<Partial<Record<CapTab, HTMLButtonElement | null>>>({})

  const setTab = (next: CapTab) => {
    const params = new URLSearchParams(searchParams)
    params.set('tab', next)
    params.delete('team')
    params.delete('role')
    setSearchParams(params, { replace: true })
  }

  // WAI-ARIA tabs pattern: arrow keys move between tabs and follow focus (roving tabindex).
  const onTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    const index = TAB_ORDER.indexOf(tab)
    let next: CapTab | null = null
    if (event.key === 'ArrowRight') next = TAB_ORDER[(index + 1) % TAB_ORDER.length]
    else if (event.key === 'ArrowLeft') next = TAB_ORDER[(index - 1 + TAB_ORDER.length) % TAB_ORDER.length]
    else if (event.key === 'Home') next = TAB_ORDER[0]
    else if (event.key === 'End') next = TAB_ORDER[TAB_ORDER.length - 1]
    if (!next) return
    event.preventDefault()
    setTab(next)
    tabRefs.current[next]?.focus()
  }

  // The overview endpoint is not required for the capability centre; it only feeds the honesty strip.
  const pendingSources = securityQuery.data?.pending_count ?? 0
  const riskSources = securityQuery.data?.risk_count ?? 0

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* header: title + 4 module tabs */}
      <div className="shrink-0 border-b border-border bg-bg-elev/40 px-4 pt-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h1 className="flex items-center gap-2 text-[17px] font-semibold tracking-[-0.02em] text-text">
            <Blocks size={17} className="text-accent-strong" />
            能力中心
          </h1>
          <span className="text-[11.5px] text-text-faint">专家 · Skills · 插件 · 开发工具，同一入口按模块切换</span>
          <div className="ml-auto flex items-center gap-1.5">
            {(pendingSources > 0 || riskSources > 0) && (
              <span
                className="badge badge-warn gap-1"
                title="可信来源中仍有待审核或风险发现项，详见安全中心"
              >
                <ShieldQuestion size={11} />
                来源待审核 {pendingSources}
                {riskSources > 0 ? ` · 风险 ${riskSources}` : ''}
              </span>
            )}
            <StateBadge tone={wsStatus === 'online' ? 'success' : 'neutral'}>
              后端 {wsStatus === 'online' ? '实时在线' : wsStatus === 'connecting' ? '连接中' : '离线'}
            </StateBadge>
          </div>
        </div>
        <div className="scroll-area mt-2 flex items-stretch gap-0.5 overflow-x-auto" role="tablist" aria-label="能力中心模块">
          {TABS.map((t) => {
            const Icon = t.icon
            const active = t.key === tab
            return (
              <button
                key={t.key}
                ref={(el) => {
                  tabRefs.current[t.key] = el
                }}
                type="button"
                role="tab"
                id={`cap-tab-${t.key}`}
                aria-selected={active}
                aria-controls={`cap-panel-${t.key}`}
                tabIndex={active ? 0 : -1}
                title={t.hint}
                data-active={active}
                onClick={() => setTab(t.key)}
                onKeyDown={onTabKeyDown}
                className={clsx(
                  'relative flex shrink-0 items-center gap-1.5 px-3 pb-2 pt-1.5 text-[12.5px] font-medium transition-colors',
                  active ? 'text-text' : 'text-text-muted hover:text-text',
                )}
              >
                <Icon size={14} strokeWidth={1.9} className={active ? 'text-accent-strong' : 'text-text-faint'} />
                {t.label}
                <span
                  className={clsx(
                    'mono rounded-[4px] px-1 text-[10.5px] tabular-nums',
                    active ? 'bg-accent-soft text-accent-strong' : 'bg-bg-elev2 text-text-faint',
                  )}
                >
                  {counts[t.key]}
                </span>
                {active && <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-accent" />}
              </button>
            )
          })}
        </div>
      </div>

      {/* module description strip */}
      <div className="shrink-0 border-b border-border bg-bg px-4 py-2">
        <p className="max-w-[1180px] text-[11.5px] leading-relaxed text-text-muted">
          <span className="font-medium text-text">{activeTab.title}</span>
          <span className="text-text-faint"> · </span>
          {activeTab.description}
        </p>
      </div>

      {/* module body */}
      <div
        role="tabpanel"
        id={`cap-panel-${tab}`}
        aria-labelledby={`cap-tab-${tab}`}
        className="min-h-0 flex-1 overflow-hidden"
      >
        {tab === 'experts' && (
          <div className="h-full min-h-0 overflow-y-auto">
            <ExpertPanel embedded focusTeamId={focusTeamId} focusRoleId={focusRoleId} />
          </div>
        )}
        {tab === 'skills' && (
          <div className="h-full min-h-0 overflow-y-auto">
            <SkillsPanel embedded />
          </div>
        )}
        {tab === 'plugins' && (
          <div className="h-full min-h-0 overflow-y-auto">
            <PluginsPanel embedded />
          </div>
        )}
        {tab === 'devtools' && (
          <div className="h-full min-h-0 overflow-y-auto">
            <DevToolsPanel />
          </div>
        )}
      </div>
    </div>
  )
}
