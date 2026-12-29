import { useNavigate } from 'react-router-dom'
import { Activity, AlertTriangle, CheckCircle2, CircleDot, GitBranch, RefreshCw, Wifi, WifiOff } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useAppState } from '../../lib/store'
import { useAccounts, useHealth, useProjects, useSettings, useTasks } from '../../lib/queries'
import { isActiveTask } from '../../lib/taskUtils'
import { middleTruncate } from '../../lib/format'

export function StatusBar() {
  const { wsStatus, selectedProjectId, activeTaskIds } = useAppState()
  const health = useHealth()
  const { data: tasks = [] } = useTasks()
  const { data: projects = [] } = useProjects()
  const { data: accounts = [] } = useAccounts()
  const { data: settings } = useSettings()
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const backendOnline = !!health.data && !health.isError
  const project = projects.find((p) => p.id === selectedProjectId) ?? null
  const runningFromTasks = tasks.filter((t) => isActiveTask(t.status)).length
  const runningCount = Math.max(runningFromTasks, activeTaskIds.length)
  const anomalies = accounts.filter((a) => ['auth_expired', 'quota_exceeded', 'unavailable'].includes(a.status))
  const workspace = settings?.static.workspace_dir ?? ''
  const version = health.data?.version ?? settings?.static.version ?? '—'

  const reconnect = () => {
    void health.refetch()
    void queryClient.invalidateQueries()
  }

  return (
    <footer className="flex h-[26px] shrink-0 items-center justify-between gap-4 border-t border-border bg-bg-elev px-3 text-[11px] text-text-muted">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={reconnect}
          className="flex shrink-0 items-center gap-1.5 rounded px-0.5 transition-colors hover:text-text"
          title={backendOnline ? `本地后端 ${health.data?.bind} · 点击刷新` : '本地后端未连接 — 点击重试'}
        >
          {backendOnline ? <CheckCircle2 size={12} className="text-success" /> : <span className="h-2 w-2 rounded-full bg-danger" />}
          <span>{backendOnline ? '后端已连接' : health.isLoading ? '正在连接后端…' : '后端未连接'}</span>
          {!backendOnline && !health.isLoading && <RefreshCw size={10} />}
        </button>

        <span className="hidden h-3 w-px bg-border lg:block" />
        <span className="hidden min-w-0 items-center gap-1.5 lg:flex" title={workspace || '项目目录'}>
          <span className="text-text-faint">目录</span>
          <span className="mono truncate text-[10.5px] text-text-muted" title={project?.path ?? workspace}>
            {project ? middleTruncate(project.path, 46) : workspace ? middleTruncate(workspace, 46) : '—'}
          </span>
        </span>

        <span className="hidden h-3 w-px bg-border md:block" />
        <button
          type="button"
          className="hidden shrink-0 items-center gap-1.5 rounded px-0.5 transition-colors hover:text-text md:flex"
          onClick={() => navigate('/projects')}
          title={project ? `项目基准分支 · ${project.base_branch}` : '尚未选择项目'}
        >
          <GitBranch size={12} className="text-text-faint" />
          <span className="mono text-[10.5px]">{project?.base_branch ?? '无项目'}</span>
        </button>
      </div>

      <div className="flex shrink-0 items-center gap-3">
        {anomalies.length > 0 && (
          <button
            type="button"
            onClick={() => navigate('/providers')}
            className="flex items-center gap-1.5 rounded px-0.5 text-warn transition-colors hover:text-text"
            title={anomalies.map((a) => `${a.label}：${a.status_detail || a.status}`).join('\n')}
          >
            <AlertTriangle size={12} />
            <span>{anomalies.length} 个账号异常</span>
          </button>
        )}
        <button
          type="button"
          onClick={() => navigate('/collab')}
          className="flex items-center gap-1.5 rounded px-0.5 transition-colors hover:text-text"
          title="当前运行中的任务"
        >
          <Activity size={12} className={runningCount > 0 ? 'text-accent-strong' : 'text-text-faint'} />
          <span>
            {runningCount > 0 ? `${runningCount} 个任务运行中` : '没有运行中的任务'}
          </span>
        </button>
        <span className="h-3 w-px bg-border" />
        <span
          className="flex items-center gap-1.5"
          title={
            wsStatus === 'online'
              ? '实时事件流已连接'
              : wsStatus === 'connecting'
                ? '正在连接实时事件流'
                : '实时事件流已断开，正在自动重连'
          }
        >
          {wsStatus === 'online' ? (
            <Wifi size={12} className="text-success" />
          ) : wsStatus === 'connecting' ? (
            <CircleDot size={12} className="text-warn" />
          ) : (
            <WifiOff size={12} className="text-danger" />
          )}
          <span className={wsStatus === 'offline' ? 'text-danger' : ''}>
            {wsStatus === 'online' ? '事件流在线' : wsStatus === 'connecting' ? '事件流连接中' : '事件流重连中'}
          </span>
        </span>
        <span className="hidden h-3 w-px bg-border xl:block" />
        <span className="mono hidden text-[10.5px] text-text-faint xl:inline">v{version}</span>
      </div>
    </footer>
  )
}
