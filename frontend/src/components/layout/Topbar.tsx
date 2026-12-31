import { DotPanel } from './DotPanel'
import { useLocation, useNavigate } from 'react-router-dom'
import { Activity, ChevronRight, Moon, PanelRight, Search, Sun } from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'
import { useProjects } from '../../lib/queries'
import { Brand } from '../Logo'

const ROUTE_TITLE: Record<string, string> = {
  '/': '控制中心',
  '/projects': '项目工作台',
  '/team': 'AI 团队',
  '/capabilities': '能力中心',
  '/security': '安全中心',
  '/providers': '平台与账号',
  '/tasks': '任务',
  '/collab': '实时协作台',
  '/artifacts': '成果中心',
  '/usage': '用量与资源',
  '/settings': '设置',
  '/quota': '统一额度中心',
  '/extensions': '扩展中心',
  '/delivery': '交付中心',
}

export function Topbar() {
  const {
    sidebarCollapsed,
    resolvedTheme,
    toggleTheme,
    inspectorOpen,
    toggleInspector,
    setCommandOpen,
    selectedProjectId,
    activeTaskIds,
  } = useAppState()
  const { data: projects = [] } = useProjects()
  const location = useLocation()
  const navigate = useNavigate()

  const title = ROUTE_TITLE[location.pathname] ?? 'QuotaForge'
  const inspectorRoute = ['/projects', '/tasks', '/collab', '/artifacts'].includes(location.pathname)
  const project = projects.find((p) => p.id === selectedProjectId)
  const showProjectCrumb = project && ['/projects', '/collab', '/tasks', '/artifacts'].includes(location.pathname) && location.pathname !== '/'

  return (
    <header className="flex h-[46px] shrink-0 items-stretch border-b border-border bg-bg-elev">
      <div
        className={clsx(
          'flex shrink-0 items-center border-r border-border transition-[width] duration-200',
          sidebarCollapsed ? 'w-[54px] justify-center' : 'w-[232px] px-3.5',
        )}
      >
        {sidebarCollapsed ? (
          <button type="button" onClick={() => navigate('/')} className="rounded-[6px]" aria-label="返回控制中心">
            <Brand collapsed />
          </button>
        ) : (
          <button type="button" onClick={() => navigate('/')} className="rounded-[6px] text-left">
            <Brand />
          </button>
        )}
      </div>

      <div className="flex min-w-0 flex-1 items-center gap-2 px-3">
        <button
          type="button"
          onClick={() => navigate('/')}
          className="rounded px-1 py-0.5 text-[12.5px] text-text-muted transition-colors hover:text-text"
        >
          工作台
        </button>
        {showProjectCrumb && (
          <>
            <ChevronRight size={13} className="shrink-0 text-text-faint" />
            <button
              type="button"
              onClick={() => navigate('/projects')}
              className="max-w-[220px] truncate rounded px-1 py-0.5 text-[12.5px] text-text-muted transition-colors hover:text-text"
              title={project?.name}
            >
              {project?.name}
            </button>
          </>
        )}
        <ChevronRight size={13} className="shrink-0 text-text-faint" />
        <span className="truncate text-[12.5px] font-medium text-text" aria-current="page">
          {title}
        </span>
      </div>

      <div className="flex shrink-0 items-center gap-1.5 pr-2.5">
        <button
          type="button"
          onClick={() => setCommandOpen(true)}
          className="group flex h-7 w-[248px] items-center gap-2 rounded-[6px] border border-border bg-bg px-2.5 text-[12px] text-text-faint transition-colors duration-150 hover:border-border-strong hover:text-text-muted"
          aria-label="打开全局搜索与命令面板"
        >
          <Search size={13} className="shrink-0" />
          <span className="flex-1 truncate text-left">搜索项目、任务、命令…</span>
          <span className="flex items-center gap-0.5">
            <kbd className="kbd">Ctrl</kbd>
            <kbd className="kbd">K</kbd>
          </span>
        </button>

        <DotPanel />
        {activeTaskIds.length > 0 && (
          <button
            type="button"
            onClick={() => navigate('/collab')}
            className="hidden h-7 items-center gap-1.5 rounded-[6px] border border-[color-mix(in_srgb,var(--accent)_28%,transparent)] bg-accent-soft px-2 text-[11.5px] font-medium text-accent-strong md:inline-flex"
            title={`${activeTaskIds.length} 个任务正在运行，点击进入协作台`}
          >
            <Activity size={13} className="animate-pulse-dot" />
            <span className="mono">{activeTaskIds.length}</span>
            <span>运行中</span>
          </button>
        )}

        <button
          type="button"
          className="btn btn-icon"
          onClick={toggleTheme}
          aria-label={resolvedTheme === 'dark' ? '切换到浅色主题' : '切换到深色主题'}
          title={resolvedTheme === 'dark' ? '切换到浅色主题' : '切换到深色主题'}
        >
          {resolvedTheme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
        </button>
        {inspectorRoute && (
          <button
            type="button"
            className={clsx('btn btn-icon', inspectorOpen && 'bg-bg-hover text-text')}
            onClick={toggleInspector}
            aria-label={inspectorOpen ? '收起右侧检查器' : '展开右侧检查器'}
            aria-pressed={inspectorOpen}
            title={inspectorOpen ? '收起检查器 (Ctrl+Shift+I)' : '展开检查器 (Ctrl+Shift+I)'}
          >
            <PanelRight size={15} />
          </button>
        )}
      </div>
    </header>
  )
}
