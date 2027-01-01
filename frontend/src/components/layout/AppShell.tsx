import { useEffect } from 'react'
import { Outlet, Link, useLocation } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { Topbar } from './Topbar'
import { Sidebar } from './Sidebar'
import { StatusBar } from './StatusBar'
import { Inspector } from './Inspector'
import { CommandPalette } from '../CommandPalette'
import { GlobalDialogs } from '../dialogs/GlobalDialogs'
import { Toaster } from '../ui/Toaster'
import { OfflineBanner } from '../ui/primitives'
import { QuotaStatusBar } from '../workbench/QuotaStatusBar'
import { useAppState } from '../../lib/store'
import { isDesktop } from '../../lib/desktop'
import { useHealth, useProjects } from '../../lib/queries'

const accountPages = [
  ['/providers', '账户与模型'], ['/quota', '余额与重置'], ['/usage', '用量历史'],
]
const projectPages = [
  ['/workbench', '工作台'], ['/projects', '计划与设置'], ['/tasks', '任务与依赖'],
  ['/collab', '实时协作'], ['/artifacts', '成果与验收'],
]

function SectionNav({ path }: { path: string }) {
  const account = accountPages.some(([url]) => url === path)
  const review = ['/artifacts', '/delivery'].includes(path)
  if (!account && !review && !projectPages.some(([url]) => url === path)) return null
  const link = ([url, label]: string[]) => {
    const active = path === url || (url === '/artifacts' && review && label === '成果与验收')
    return (
      <Link key={url} to={url} aria-current={active ? 'page' : undefined}
        className={active ? 'btn btn-sm bg-accent-soft text-accent-strong' : 'btn btn-sm text-text-muted'}>
        {label}
      </Link>
    )
  }
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-4 py-1.5">
      <nav aria-label={account ? '账户与用量' : '项目阶段'} className="flex flex-wrap gap-1">
        {(account ? accountPages : projectPages).map(link)}
      </nav>
      {review && (
        <nav aria-label="成果与验收" className="ml-auto flex gap-1 border-l border-border pl-2">
          {link(['/artifacts', '成果与版本'])}
          {link(['/delivery', '审批与交付'])}
        </nav>
      )}
    </div>
  )
}

export function AppShell() {
  const { setCommandOpen, toggleSidebar, toggleInspector, selectedProjectId, setSelectedProjectId, toast } = useAppState()
  const { data: projects = [] } = useProjects()
  const health = useHealth()
  const queryClient = useQueryClient()
  const location = useLocation()
  // The inspector is a task-aware panel: it is only shown on workbench routes where a task context exists.
  const inspectorRoute = ['/projects', '/tasks', '/collab', '/artifacts'].includes(location.pathname)

  useEffect(() => {
    if (!isDesktop) return
    let off: (() => void) | undefined
    void import('@tauri-apps/api/event')
      .then(({ listen }) => listen<string>('qf-lifecycle-notice', (event) => toast('error', '无法确认安全退出', event.payload)))
      .then((fn) => { off = fn })
      .catch(() => { /* browser preview has no desktop events */ })
    return () => { off?.() }
  }, [toast])

  // Keep the selected project valid as projects are created or removed.
  useEffect(() => {
    if (!projects.length) return
    if (selectedProjectId === null || !projects.some((p) => p.id === selectedProjectId)) {
      setSelectedProjectId(projects[0].id)
    }
  }, [projects, selectedProjectId, setSelectedProjectId])

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const mod = event.ctrlKey || event.metaKey
      if (mod && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setCommandOpen(true)
      } else if (mod && !event.shiftKey && event.key.toLowerCase() === 'b') {
        event.preventDefault()
        toggleSidebar()
      } else if (mod && event.shiftKey && event.key.toLowerCase() === 'i') {
        event.preventDefault()
        toggleInspector()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [setCommandOpen, toggleSidebar, toggleInspector])

  const backendOffline = health.isError && !health.isLoading

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-bg text-text">
      <Topbar />
      <div className="relative flex min-h-0 flex-1">
        <Sidebar />
        <div className="relative flex min-w-0 flex-1">
          <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
            <SectionNav path={location.pathname} />
            {backendOffline && (
              <OfflineBanner
                onRetry={() => {
                  void health.refetch()
                  void queryClient.invalidateQueries()
                }}
              />
            )}
            <div className="min-h-0 flex-1 overflow-hidden">
              <Outlet />
            </div>
          </main>
          {inspectorRoute && <Inspector />}
        </div>
      </div>
      <QuotaStatusBar />
      <StatusBar />
      <CommandPalette />
      <GlobalDialogs />
      <Toaster />
    </div>
  )
}
