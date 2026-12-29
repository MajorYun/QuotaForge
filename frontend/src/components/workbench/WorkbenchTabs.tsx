import { useMemo } from 'react'
import { Bot, Code2, FileImage, LayoutGrid, Plus, X } from 'lucide-react'
import clsx from 'clsx'
import { useAppState, type WorkbenchTab } from '../../lib/store'
import { useProjectArtifacts, useProjectTasks } from '../../lib/queries'
import { TASK_STATUS_META } from '../../lib/status'
import { roleKeyForTask } from '../../lib/taskUtils'
import { RoleGlyph } from '../RoleGlyph'
import { AgentChatPanel } from './AgentChatPanel'
import { MonacoEditor } from './MonacoEditor'
import { PreviewPanel } from './PreviewPanel'
import { EmptyState } from '../ui/primitives'

function tabIcon(kind: WorkbenchTab['kind']) {
  if (kind === 'chat') return Bot
  if (kind === 'editor') return Code2
  if (kind === 'board') return LayoutGrid
  return FileImage
}

function tabLabel(tab: WorkbenchTab): string {
  if (tab.kind === 'editor') return (tab.path ?? '').split(/[\\/]/).pop() || '编辑器'
  return tab.title
}

/** Board view embedded in a workbench tab: project tasks grouped by board column. */
function ProjectBoard({ projectId }: { projectId: number | null }) {
  const { setSelectedTaskId, setSelectedProjectId, openWorkbenchTab, rightPanelTab } = useAppState()
  const { data: tasks = [], isLoading, isError, error, refetch } = useProjectTasks(projectId)
  const columns: Array<{ key: string; label: string; statuses: string[]; tone: string }> = [
    { key: 'queued', label: '待规划 · 待执行', statuses: ['draft', 'pending'], tone: 'bg-info' },
    { key: 'running', label: '执行 / 审计', statuses: ['running', 'auditing'], tone: 'bg-accent' },
    { key: 'approval', label: '待审批', statuses: ['awaiting_approval'], tone: 'bg-warn' },
    { key: 'rework', label: '返工与阻塞', statuses: ['rework', 'blocked', 'paused', 'quota_exceeded'], tone: 'bg-danger' },
    { key: 'closed', label: '已结束', statuses: ['done', 'failed', 'cancelled'], tone: 'bg-text-faint' },
  ]
  if (projectId === null) {
    return <EmptyState icon={<LayoutGrid size={20} />} title="尚未选择项目" description="选择项目后查看其任务看板。" />
  }
  if (isLoading) return <div className="p-5 text-[12px] text-text-muted">正在读取任务看板…</div>
  if (isError) {
    return (
      <div className="p-5 text-[12px] text-danger">
        读取任务看板失败：{error instanceof Error ? error.message : '未知错误'}
        <button type="button" className="btn btn-sm ml-2" onClick={() => void refetch()}>
          重试
        </button>
      </div>
    )
  }
  if (!tasks.length) {
    return <EmptyState icon={<LayoutGrid size={20} />} title="这个项目还没有任务" description="在 Agent 对话中发送目标，或前往项目管理生成任务计划。" />
  }
  return (
    <div className="scroll-area h-full overflow-auto p-3">
      <div className="flex min-w-max gap-3">
        {columns.map((col) => {
          const list = tasks.filter((t) => col.statuses.includes(t.status))
          return (
            <div key={col.key} className="flex w-[240px] shrink-0 flex-col rounded-[8px] border border-border bg-bg-elev">
              <div className="flex items-center gap-1.5 border-b border-border px-2.5 py-2">
                <span className={clsx('h-1.5 w-1.5 rounded-full', col.tone)} />
                <span className="text-[12px] font-medium text-text">{col.label}</span>
                <span className="mono ml-auto text-[10.5px] text-text-faint">{list.length}</span>
              </div>
              <div className="flex-1 space-y-1.5 p-1.5">
                {list.length === 0 ? (
                  <div className="px-1 py-2 text-[11px] text-text-faint">暂无任务</div>
                ) : (
                  list.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      className="w-full rounded-[6px] border border-border bg-bg px-2 py-1.5 text-left transition-colors hover:border-border-strong hover:bg-bg-hover"
                      onClick={() => {
                        setSelectedProjectId(t.project_id)
                        setSelectedTaskId(t.id)
                        openWorkbenchTab({ id: `chat-task-${t.id}`, kind: 'chat', title: `对话 · T-${t.id}`, taskId: t.id })
                      }}
                    >
                      <div className="flex items-center gap-1.5">
                        <span className="mono text-[10px] text-text-faint">T-{t.id}</span>
                        <span className="ml-auto text-[10px] text-text-muted">{TASK_STATUS_META[t.status]?.label ?? t.status}</span>
                      </div>
                      <div className="mt-0.5 line-clamp-2 text-[12px] font-medium leading-snug text-text">{t.title}</div>
                      <div className="mt-1 flex items-center gap-1 text-[10.5px] text-text-faint">
                        <RoleGlyph roleKey={roleKeyForTask(t)} size={11} />
                        <span className="truncate">{t.role_name || t.role_hint || '未分配'}</span>
                      </div>
                    </button>
                  ))
                )}
              </div>
            </div>
          )
        })}
      </div>
      <div className="mt-2 text-[10.5px] text-text-faint">
        点击卡片打开该任务的 Agent 对话；右侧面板的「{rightPanelTab === 'team' ? 'AI 团队' : '执行计划'}」可查看协作与计划。
      </div>
    </div>
  )
}

export function WorkbenchTabs() {
  const {
    workbenchTabs,
    activeWorkbenchTabId,
    setActiveWorkbenchTab,
    closeWorkbenchTab,
    openWorkbenchTab,
    selectedProjectId,
  } = useAppState()
  const { data: artifacts = [] } = useProjectArtifacts(selectedProjectId)
  const activeTab = useMemo(
    () => workbenchTabs.find((t) => t.id === activeWorkbenchTabId) ?? workbenchTabs[0],
    [workbenchTabs, activeWorkbenchTabId],
  )

  const historyPaths = useMemo(
    () => workbenchTabs.filter((t): t is Extract<WorkbenchTab, { kind: 'editor' }> => t.kind === 'editor' && !!t.path).map((t) => t.path as string),
    [workbenchTabs],
  )

  return (
    <div className="flex h-full min-h-0 flex-col bg-bg" data-testid="workbench-tabs">
      {/* tab strip */}
      <div className="flex h-[36px] shrink-0 items-stretch border-b border-border bg-bg-elev">
        <div className="flex min-w-0 flex-1 items-stretch overflow-x-auto" role="tablist" aria-label="工作区标签">
          {workbenchTabs.map((tab) => {
            const Icon = tabIcon(tab.kind)
            const active = tab.id === activeWorkbenchTabId
            return (
              <div
                key={tab.id}
                className={clsx(
                  'group relative flex max-w-[220px] shrink-0 items-center gap-1.5 border-r border-border pl-2.5 pr-1 text-[12px] transition-colors',
                  active ? 'bg-bg text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                )}
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={active}
                  className="flex min-w-0 flex-1 items-center gap-1.5 py-2 text-left"
                  onClick={() => setActiveWorkbenchTab(tab.id)}
                  title={tab.kind === 'editor' ? (tab.path ?? tab.title) : tab.title}
                >
                  <Icon size={13} className={clsx('shrink-0', active ? 'text-accent-strong' : 'text-text-faint')} />
                  <span className="truncate">{tabLabel(tab)}</span>
                </button>
                <button
                  type="button"
                  className="flex h-5 w-5 shrink-0 items-center justify-center rounded-[4px] text-text-faint opacity-0 transition-opacity hover:bg-bg-elev2 hover:text-text group-hover:opacity-100 focus:opacity-100"
                  onClick={(e) => {
                    e.stopPropagation()
                    closeWorkbenchTab(tab.id)
                  }}
                  aria-label={`关闭 ${tabLabel(tab)}`}
                  title="关闭标签"
                >
                  <X size={11} />
                </button>
                {active && <span className="absolute bottom-0 left-0 right-0 h-[2px] bg-accent" />}
              </div>
            )
          })}
          <div className="flex items-center gap-0.5 px-1.5">
            <button
              type="button"
              className="flex h-6 w-6 items-center justify-center rounded-[5px] text-text-faint hover:bg-bg-hover hover:text-text"
              title="新建 Agent 对话"
              aria-label="新建 Agent 对话"
              onClick={() => openWorkbenchTab({ id: `chat-${Date.now()}`, kind: 'chat', title: 'Agent 对话', taskId: null })}
            >
              <Plus size={13} />
            </button>
            <button
              type="button"
              className="flex h-6 w-6 items-center justify-center rounded-[5px] text-text-faint hover:bg-bg-hover hover:text-text"
              title="打开任务看板"
              aria-label="打开任务看板"
              onClick={() => openWorkbenchTab({ id: 'board', kind: 'board', title: '任务看板' })}
            >
              <LayoutGrid size={13} />
            </button>
            <button
              type="button"
              className="flex h-6 w-6 items-center justify-center rounded-[5px] text-text-faint hover:bg-bg-hover hover:text-text"
              title="打开文件预览"
              aria-label="打开文件预览"
              onClick={() => openWorkbenchTab({ id: 'preview', kind: 'preview', title: '文件预览', artifactId: artifacts[0]?.id ?? null })}
            >
              <FileImage size={13} />
            </button>
          </div>
        </div>
      </div>

      {/* active tab content */}
      <div className="min-h-0 flex-1 overflow-hidden" role="tabpanel">
        {!activeTab ? null : activeTab.kind === 'chat' ? (
          <AgentChatPanel />
        ) : activeTab.kind === 'editor' ? (
          <MonacoEditor path={activeTab.path} history={historyPaths.length > 1 ? historyPaths : undefined} onPathChange={(p) => p && setActiveWorkbenchTab(`editor:${activeTab.projectId}:${p}`)} />
        ) : activeTab.kind === 'board' ? (
          <ProjectBoard projectId={selectedProjectId} />
        ) : (
          <PreviewPanel />
        )}
      </div>
    </div>
  )
}
