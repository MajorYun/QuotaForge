import { Component, type ErrorInfo, type ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { AppShell } from './components/layout/AppShell'
import { WorkbenchShell } from './components/workbench/WorkbenchShell'
import { QuotaCenterPage } from './pages/quota/QuotaCenterPage'
import { ExtensionsPage } from './pages/ExtensionsPage'
import { DeliveryPage } from './pages/DeliveryPage'
import { CapabilityCenterPage } from './pages/capability/CapabilityCenterPage'
import { SecurityPage } from './pages/SecurityPage'
import { DashboardPage } from './pages/DashboardPage'
import { ProjectsPage } from './pages/ProjectsPage'
import { TeamPage } from './pages/TeamPage'
import { ProvidersPage } from './pages/ProvidersPage'
import { TasksPage } from './pages/TasksPage'
import { CollabPage } from './pages/CollabPage'
import { ArtifactsPage } from './pages/ArtifactsPage'
import { UsagePage } from './pages/UsagePage'
import { SettingsPage } from './pages/SettingsPage'

class AppErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('QuotaForge UI error', error, info)
  }

  render() {
    if (this.state.error) {
      return (
        <div className="flex h-screen items-center justify-center bg-bg p-6 text-text">
          <div className="panel max-w-[520px] p-6">
            <div className="eyebrow mb-2 text-danger">界面渲染异常</div>
            <h1 className="text-[17px] font-semibold tracking-[-0.015em]">这个视图没有正常渲染</h1>
            <p className="mt-2 break-words text-[12.5px] leading-relaxed text-text-muted">{this.state.error.message}</p>
            <p className="mt-1 text-[12px] leading-relaxed text-text-faint">
              你的本地项目和任务数据保存在 QuotaForge 数据目录中，未受影响。可以重新加载界面，或回到控制中心继续。
            </p>
            <div className="mt-4 flex gap-2">
              <button type="button" className="btn btn-primary" onClick={() => window.location.reload()}>
                重新加载
              </button>
              <button type="button" className="btn" onClick={() => { window.location.href = '/' }}>
                回到控制中心
              </button>
            </div>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

export function App() {
  return (
    <AppErrorBoundary>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<DashboardPage />} />
          <Route path="projects" element={<ProjectsPage />} />
          <Route path="team" element={<TeamPage />} />
          <Route path="providers" element={<ProvidersPage />} />
          <Route path="tasks" element={<TasksPage />} />
          <Route path="collab" element={<CollabPage />} />
          <Route path="artifacts" element={<ArtifactsPage />} />
          <Route path="usage" element={<UsagePage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="quota" element={<QuotaCenterPage />} />
          <Route path="extensions" element={<ExtensionsPage />} />
          <Route path="capabilities" element={<CapabilityCenterPage />} />
          <Route path="capability" element={<Navigate to="/capabilities" replace />} />
          <Route path="security" element={<SecurityPage />} />
          <Route path="delivery" element={<DeliveryPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
          <Route path="/workbench" element={<WorkbenchShell />} />
        </Route>
      </Routes>
    </AppErrorBoundary>
  )
}
