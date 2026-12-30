import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { PanelRight, PanelRightOpen, Search } from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'
import { useHealth, useProjects, useTasks } from '../../lib/queries'
import { useProjectArtifacts } from '../../lib/queries'
import { BottomPanel } from './BottomPanel'
import { LeftWorkbench } from './LeftWorkbench'
import { QuotaStatusBar } from './QuotaStatusBar'
import { RightPanel } from './RightPanel'
import { WorkbenchTabs } from './WorkbenchTabs'
import { StatusBar } from '../layout/StatusBar'
import { OfflineBanner } from '../ui/primitives'
import { Toaster } from '../ui/Toaster'

/** Quick-open (Ctrl+P / Ctrl+Shift+O) inside the workbench: jump to a task session or an artifact file. */
function QuickOpen({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { selectedProjectId, setSelectedTaskId, setActiveFilePath, setActiveArtifactId, openWorkbenchTab } = useAppState()
  const { data: tasks = [] } = useTasks()
  const { data: artifacts = [] } = useProjectArtifacts(selectedProjectId)
  const [query, setQuery] = useState('')

  const items = useMemo(() => {
    const q = query.trim().toLowerCase()
    const list: Array<{ id: string; group: string; label: string; hint: string; run: () => void }> = []
    for (const t of tasks.slice(0, 200)) {
      if (q && !`t-${t.id} ${t.title} ${t.role_name ?? ''} ${t.status}`.toLowerCase().includes(q)) continue
      list.push({
        id: `t-${t.id}`,
        group: '任务 / 会话',
        label: `T-${t.id} · ${t.title}`,
        hint: `${t.role_name || t.role_hint || '未分配'} · ${t.status}`,
        run: () => {
          setSelectedTaskId(t.id)
          openWorkbenchTab({ id: `chat-task-${t.id}`, kind: 'chat', title: `对话 · T-${t.id}`, taskId: t.id })
        },
      })
    }
    for (const a of artifacts.slice(0, 300)) {
      if (q && !`${a.path} ${a.kind} ${a.task_title ?? ''}`.toLowerCase().includes(q)) continue
      list.push({
        id: `a-${a.id}`,
        group: '文件',
        label: a.path,
        hint: `${a.kind} · ${a.task_title ?? `项目 #${a.project_id}`}`,
        run: () => {
          setActiveArtifactId(a.id)
          openWorkbenchTab({ id: 'preview', kind: 'preview', title: '文件预览', artifactId: a.id })
          setActiveFilePath(a.path, a.project_id)
        },
      })
    }
    return list.slice(0, 60)
  }, [tasks, artifacts, query, setSelectedTaskId, setActiveFilePath, setActiveArtifactId, openWorkbenchTab])

  useEffect(() => {
    if (!open) setQuery('')
  }, [open])
  if (!open) return null
  return (
    <div
      className="fixed inset-0 z-[80] flex items-start justify-center bg-black/40 pt-[12vh]"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      role="dialog"
      aria-label="快速打开"
    >
      <div className="w-[560px] max-w-[92vw] overflow-hidden rounded-[10px] border border-border bg-bg-elev2 shadow-pop">
        <div className="flex h-[42px] items-center gap-2 border-b border-border px-3">
          <Search size={14} className="text-text-faint" />
          <input
            autoFocus
            className="h-full min-w-0 flex-1 bg-transparent text-[13px] text-text outline-none placeholder:text-text-faint"
            placeholder="搜索任务会话或成果文件…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault()
                onClose()
              } else if (e.key === 'Enter' && items[0]) {
                e.preventDefault()
                items[0].run()
                onClose()
              }
            }}
            aria-label="快速打开搜索"
          />
          <kbd className="kbd">Esc</kbd>
        </div>
        <div className="max-h-[52vh] overflow-auto p-1.5">
          {items.length === 0 ? (
            <div className="px-4 py-8 text-center text-[12px] text-text-muted">没有匹配的任务或文件</div>
          ) : (
            items.map((item) => (
              <button
                key={item.id}
                type="button"
                className="flex w-full items-center gap-2 rounded-[6px] px-2 py-1.5 text-left text-[12.5px] text-text-muted hover:bg-accent-soft hover:text-text"
                onClick={() => {
                  item.run()
                  onClose()
                }}
              >
                <span className="shrink-0 rounded-[3px] bg-bg-elev px-1.5 py-[1px] text-[10px] text-text-faint">{item.group}</span>
                <span className="min-w-0 flex-1 truncate font-medium text-text">{item.label}</span>
                <span className="hidden max-w-[200px] shrink-0 truncate text-[11px] text-text-faint sm:inline">{item.hint}</span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  )
}

/**
 * Four-zone workbench shell (route `/workbench`):
 *   left   — project switcher, file tree, session history, task list, navigation
 *   center — multi-tab area (Agent chat, code editor, board, file preview)
 *   right  — AI team, plan, code changes, review results (collapsible)
 *   bottom — terminal / logs / tests / diagnostics (collapsible, rendered by BottomPanel)
 * plus the global quota bar above the status bar.
 */
export function WorkbenchShell() {
  const {
    toggleRightPanel,
    rightPanelOpen,
    toggleBottomPanel,
    bottomPanelOpen,
    selectedProjectId,
    setSelectedProjectId,
  } = useAppState()
  const { data: projects = [] } = useProjects()
  const health = useHealth()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [quickOpen, setQuickOpen] = useState(false)

  useEffect(() => {
    if (!projects.length) return
    if (selectedProjectId === null || !projects.some((p) => p.id === selectedProjectId)) {
      setSelectedProjectId(projects[0].id)
    }
  }, [projects, selectedProjectId, setSelectedProjectId])

  // Ctrl+P / Ctrl+Shift+O: quick open; Ctrl+J: bottom panel; Ctrl+` : terminal.
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const mod = event.ctrlKey || event.metaKey
      if (mod && !event.shiftKey && event.key.toLowerCase() === 'p') {
        event.preventDefault()
        setQuickOpen(true)
      } else if (mod && event.shiftKey && event.key.toLowerCase() === 'o') {
        event.preventDefault()
        setQuickOpen(true)
      } else if (mod && !event.shiftKey && event.key.toLowerCase() === 'j') {
        event.preventDefault()
        toggleBottomPanel()
      } else if (mod && !event.shiftKey && event.key.toLowerCase() === '`') {
        event.preventDefault()
        toggleBottomPanel()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [toggleBottomPanel])

  const backendOffline = health.isError && !health.isLoading

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="workbench-shell">
      {/* workbench mini topbar */}
      <div className="flex h-[36px] shrink-0 items-center gap-2 border-b border-border bg-bg-elev px-2.5">
        <button
          type="button"
          onClick={() => navigate('/')}
          className="rounded px-1 py-0.5 text-[12px] text-text-muted transition-colors hover:text-text"
          title="返回控制中心"
        >
          控制中心
        </button>
        <span className="text-text-faint">/</span>
        <span className="text-[12px] font-medium text-text">项目工作台</span>
        <span className="hidden rounded-[4px] border border-border px-1.5 py-[1px] text-[10px] font-medium uppercase tracking-[0.08em] text-text-faint md:inline">
          四区工作台
        </span>
        <button
          type="button"
          className="ml-2 flex h-[24px] items-center gap-1.5 rounded-[5px] border border-border bg-bg px-2 text-[11.5px] text-text-faint transition-colors hover:border-border-strong hover:text-text-muted"
          onClick={() => setQuickOpen(true)}
          title="快速打开任务或文件 (Ctrl+P)"
        >
          <Search size={11} />
          <span className="hidden sm:inline">快速打开…</span>
          <span className="flex items-center gap-0.5">
            <kbd className="kbd">Ctrl</kbd>
            <kbd className="kbd">P</kbd>
          </span>
        </button>
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            className={clsx('btn btn-icon h-6 w-6', bottomPanelOpen && 'bg-bg-hover text-text')}
            onClick={toggleBottomPanel}
            title={bottomPanelOpen ? '收起底部面板 (Ctrl+J)' : '展开底部面板 (Ctrl+J)'}
            aria-label={bottomPanelOpen ? '收起底部面板' : '展开底部面板'}
            aria-pressed={bottomPanelOpen}
          >
            <PanelRightOpen size={13} className="rotate-90" />
          </button>
          <button
            type="button"
            className={clsx('btn btn-icon h-6 w-6', rightPanelOpen && 'bg-bg-hover text-text')}
            onClick={toggleRightPanel}
            title={rightPanelOpen ? '收起右侧面板' : '展开右侧面板'}
            aria-label={rightPanelOpen ? '收起右侧面板' : '展开右侧面板'}
            aria-pressed={rightPanelOpen}
          >
            <PanelRight size={13} />
          </button>
        </div>
      </div>

      {backendOffline && (
        <OfflineBanner
          onRetry={() => {
            void health.refetch()
            void queryClient.invalidateQueries()
          }}
        />
      )}

      {/* four zones */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <LeftWorkbench />
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <div className="min-h-0 flex-1 overflow-hidden">
            <WorkbenchTabs />
          </div>
          <BottomPanel />
        </div>
        <RightPanel />
      </div>

      <QuotaStatusBar />

      {/* status bar (reuse the layout StatusBar) */}
      <StatusBar />

      <QuickOpen open={quickOpen} onClose={() => setQuickOpen(false)} />
      <Toaster />
    </div>
  )
}
