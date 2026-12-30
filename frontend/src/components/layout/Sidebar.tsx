import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import {
  Activity,
  Blocks,
  Boxes,
  Cable,
  FolderKanban,
  FolderPlus,
  Gauge,
  LayoutDashboard,
  MessagesSquare,
  PackageCheck,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Puzzle,
  Settings,
  ShieldCheck,
  SquareCheckBig,
  UsersRound,
  type LucideIcon,
} from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'
import { useProjects, useTasks } from '../../lib/queries'
import { taskActiveStatus } from '../../lib/taskUtils'

interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  end?: boolean
}

const WORKSPACE_NAV: NavItem[] = [
  { to: '/', label: '控制中心', icon: LayoutDashboard, end: true },
  { to: '/projects', label: '项目', icon: FolderKanban },
  { to: '/tasks', label: '任务', icon: SquareCheckBig },
  { to: '/collab', label: '协作台', icon: MessagesSquare },
  { to: '/artifacts', label: '成果', icon: Boxes },
]

const RESOURCE_NAV: NavItem[] = [
  { to: '/team', label: 'AI 团队', icon: UsersRound },
  { to: '/capabilities', label: '能力中心', icon: Blocks },
  { to: '/security', label: '安全中心', icon: ShieldCheck },
  { to: '/providers', label: '平台与账号', icon: Cable },
  { to: '/quota', label: '额度中心', icon: Gauge },
  { to: '/usage', label: '用量与资源', icon: Gauge },
  { to: '/extensions', label: '扩展中心', icon: Puzzle },
  { to: '/delivery', label: '交付中心', icon: PackageCheck },
]

export function Sidebar() {
  const { sidebarCollapsed, toggleSidebar, selectedProjectId, setSelectedProjectId, wsStatus, openGlobalDialog } = useAppState()
  const { data: projects = [] } = useProjects()
  const { data: tasks = [] } = useTasks()
  const navigate = useNavigate()
  const location = useLocation()

  const activeIds = new Set(tasks.filter((t) => taskActiveStatus(t.status)).map((t) => t.project_id))

  const renderLink = (item: NavItem) => {
    const Icon = item.icon
    return (
      <NavLink
        key={item.to}
        to={item.to}
        end={item.end}
        title={sidebarCollapsed ? item.label : undefined}
        className={({ isActive }) =>
          clsx(
            'group relative flex h-[30px] items-center gap-2.5 rounded-[6px] text-[12.5px] font-medium transition-colors duration-150',
            sidebarCollapsed ? 'justify-center px-0' : 'px-2.5',
            isActive ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
          )
        }
      >
        {({ isActive }) => (
          <>
            {isActive && <span className="absolute left-0 top-1/2 h-[14px] w-[2px] -translate-y-1/2 rounded-r bg-accent" />}
            <Icon size={16} strokeWidth={1.85} className={clsx('shrink-0', isActive ? 'text-accent-strong' : 'text-text-faint group-hover:text-text-muted')} />
            {!sidebarCollapsed && <span className="truncate">{item.label}</span>}
            {!sidebarCollapsed && item.to === '/collab' && wsStatus === 'online' && (
              <span className="ml-auto h-[5px] w-[5px] rounded-full bg-success opacity-80" aria-label="实时连接在线" />
            )}
          </>
        )}
      </NavLink>
    )
  }

  return (
    <aside
      className={clsx(
        'flex shrink-0 flex-col border-r border-border bg-bg-elev transition-[width] duration-200',
        sidebarCollapsed ? 'w-[54px]' : 'w-[232px]',
      )}
      aria-label="主导航"
    >
      <nav className="flex-1 overflow-y-auto overflow-x-hidden px-2 pb-3 pt-3">
        <NavLink
          to="/workbench"
          title={sidebarCollapsed ? '四区工作台' : undefined}
          className={clsx(
            'mb-2 flex h-[32px] items-center gap-2.5 rounded-[6px] border border-[color-mix(in_srgb,var(--accent)_30%,transparent)] bg-accent-soft text-[12.5px] font-medium text-accent-strong transition-colors hover:border-accent',
            sidebarCollapsed ? 'justify-center px-0' : 'px-2.5',
          )}
        >
          <MessagesSquare size={15} strokeWidth={1.9} className="shrink-0" />
          {!sidebarCollapsed && (
            <>
              <span className="truncate">四区工作台</span>
              <span className="ml-auto text-[10px] font-normal text-text-faint">对话 · 代码 · 终端</span>
            </>
          )}
        </NavLink>
        {!sidebarCollapsed && <div className="mb-1.5 px-2.5 text-[10.5px] font-semibold uppercase tracking-[0.1em] text-text-faint">工作区</div>}
        <div className="space-y-0.5">{WORKSPACE_NAV.map(renderLink)}</div>

        <div className="my-3 h-px bg-border" />

        {!sidebarCollapsed && <div className="mb-1.5 px-2.5 text-[10.5px] font-semibold uppercase tracking-[0.1em] text-text-faint">配置与资源</div>}
        <div className="space-y-0.5">{RESOURCE_NAV.map(renderLink)}</div>

        {!sidebarCollapsed && (
          <>
            <div className="my-3 flex items-center justify-between pl-2.5 pr-1">
              <span className="text-[10.5px] font-semibold uppercase tracking-[0.1em] text-text-faint">本地项目</span>
              <button
                type="button"
                className="flex h-5 w-5 items-center justify-center rounded-[4px] text-text-faint transition-colors hover:bg-bg-hover hover:text-text"
                onClick={() => openGlobalDialog('new-project')}
                aria-label="添加本地项目"
                title="添加本地项目"
              >
                <Plus size={13} />
              </button>
            </div>
            {projects.length === 0 ? (
              <button
                type="button"
                onClick={() => openGlobalDialog('new-project')}
                className="mx-1 flex w-[calc(100%-8px)] items-center gap-2 rounded-[6px] border border-dashed border-border px-2.5 py-2 text-left text-[11.5px] text-text-faint transition-colors hover:border-border-strong hover:text-text-muted"
              >
                <FolderPlus size={13} />
                还没有项目，点击添加
              </button>
            ) : (
              <div className="space-y-0.5">
                {projects.map((project) => {
                  const selected = selectedProjectId === project.id && location.pathname === '/projects'
                  const running = activeIds.has(project.id)
                  return (
                    <button
                      key={project.id}
                      type="button"
                      onClick={() => {
                        setSelectedProjectId(project.id)
                        navigate('/projects')
                      }}
                      className={clsx(
                        'group flex h-[28px] w-full items-center gap-2 rounded-[5px] px-2.5 text-left text-[12px] transition-colors duration-150',
                        selected ? 'bg-bg-active text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                      )}
                      title={`${project.name} · ${project.path}`}
                    >
                      <span className={clsx('h-[5px] w-[5px] shrink-0 rounded-full', running ? 'bg-accent' : 'bg-text-faint opacity-50')} />
                      <span className="min-w-0 flex-1 truncate">{project.name}</span>
                      {running && <Activity size={11} className="shrink-0 text-accent-strong" aria-label="有任务在运行" />}
                    </button>
                  )
                })}
              </div>
            )}
          </>
        )}
      </nav>

      <div className={clsx('border-t border-border px-2 py-2', sidebarCollapsed && 'flex flex-col items-center gap-1')}>
        {sidebarCollapsed ? (
          <>
            <NavLink
              to="/settings"
              title="设置"
              className={({ isActive }) =>
                clsx(
                  'flex h-8 w-8 items-center justify-center rounded-[6px] transition-colors',
                  isActive ? 'bg-accent-soft text-accent-strong' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                )
              }
            >
              <Settings size={16} strokeWidth={1.85} />
            </NavLink>
            <button type="button" className="btn btn-icon h-8 w-8" onClick={toggleSidebar} aria-label="展开侧栏" title="展开侧栏 (Ctrl+B)">
              <PanelLeftOpen size={16} />
            </button>
          </>
        ) : (
          <>
            <NavLink
              to="/settings"
              className={({ isActive }) =>
                clsx(
                  'flex h-[30px] items-center gap-2.5 rounded-[6px] px-2.5 text-[12.5px] font-medium transition-colors',
                  isActive ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                )
              }
            >
              <Settings size={16} strokeWidth={1.85} className="text-text-faint" />
              设置
            </NavLink>
            <button
              type="button"
              onClick={toggleSidebar}
              className="mt-0.5 flex h-[28px] w-full items-center gap-2.5 rounded-[6px] px-2.5 text-[12px] text-text-faint transition-colors hover:bg-bg-hover hover:text-text-muted"
              title="折叠侧栏 (Ctrl+B)"
            >
              <PanelLeftClose size={15} />
              折叠侧栏
              <span className="ml-auto flex items-center gap-0.5">
                <kbd className="kbd">Ctrl</kbd>
                <kbd className="kbd">B</kbd>
              </span>
            </button>
          </>
        )}
      </div>
    </aside>
  )
}
