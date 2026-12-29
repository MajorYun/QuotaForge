import { useEffect } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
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
import { useHealth, useProjects } from '../../lib/queries'

export function AppShell() {
  const { setCommandOpen, toggleSidebar, toggleInspector, selectedProjectId, setSelectedProjectId } = useAppState()
  const { data: projects = [] } = useProjects()
  const health = useHealth()
  const queryClient = useQueryClient()
  const location = useLocation()
  // The inspector is a task-aware panel: it is only shown on workbench routes where a task context exists.
  const inspectorRoute = ['/projects', '/tasks', '/collab', '/artifacts'].includes(location.pathname)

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
