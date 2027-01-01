import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import clsx from 'clsx'
import {
  ArrowUpRight,
  Columns3,
  GitFork,
  List,
  ListFilter,
  Maximize2,
  Minus,
  Plus,
  RotateCcw,
  Search,
  SquareCheckBig,
  X,
} from 'lucide-react'
import { useProjects, useTasks, useTeams } from '../lib/queries'
import { useAppState } from '../lib/store'
import type { Task, TaskStatus } from '../lib/types'
import {
  BOARD_COLUMNS,
  TASK_STATUS_META,
  TASK_STATUS_ORDER,
  type Tone,
} from '../lib/status'
import { layoutDag } from '../lib/taskUtils'
import {
  EmptyState,
  ErrorState,
  LoadingBlock,
  TaskStatusBadge,
} from '../components/ui/primitives'
import { RoleGlyph } from '../components/RoleGlyph'
import { formatNumber, formatRelative } from '../lib/format'

type ViewMode = 'list' | 'board' | 'dag'

const VIEW_OPTIONS: Array<{ key: ViewMode; label: string; icon: typeof List }> = [
  { key: 'list', label: '列表', icon: List },
  { key: 'board', label: '看板', icon: Columns3 },
  { key: 'dag', label: '依赖图', icon: GitFork },
]

const STATUS_FILTERS: Array<{ value: string; label: string }> = [
  { value: 'all', label: '全部状态' },
  { value: 'attention', label: '需要关注（待审批 / 阻塞 / 失败）' },
  { value: 'active', label: '执行 / 审计中' },
  { value: 'queued', label: '等待执行 / 规划 / 返工' },
  { value: 'blocked_or_paused', label: '阻塞 / 额度不足 / 已暂停' },
  ...TASK_STATUS_ORDER.map((s) => ({ value: s, label: `${TASK_STATUS_META[s].label}（${s}）` })),
]

function matchesStatus(task: Task, filter: string): boolean {
  if (filter === 'all') return true
  if (filter === 'attention') return ['awaiting_approval', 'blocked', 'quota_exceeded', 'failed'].includes(task.status)
  if (filter === 'active') return task.status === 'running' || task.status === 'auditing'
  if (filter === 'queued') return task.status === 'pending' || task.status === 'draft' || task.status === 'rework'
  if (filter === 'blocked_or_paused') return task.status === 'blocked' || task.status === 'quota_exceeded' || task.status === 'paused'
  return task.status === filter
}

const DOT_BG: Record<Tone, string> = {
  accent: 'bg-accent',
  success: 'bg-success',
  warn: 'bg-warn',
  danger: 'bg-danger',
  info: 'bg-info',
  violet: 'bg-violet',
  neutral: 'bg-text-faint',
  mock: 'bg-mock',
}

function TaskCard({
  task,
  selected,
  onSelect,
  onOpenCollab,
}: {
  task: Task
  selected: boolean
  onSelect: () => void
  onOpenCollab: () => void
}) {
  const meta = TASK_STATUS_META[task.status]
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onSelect()
        }
      }}
      onDoubleClick={onOpenCollab}
      className={clsx(
        'group cursor-pointer rounded-[6px] border bg-bg-elev px-2.5 py-2 text-left transition-colors duration-150',
        selected ? 'border-accent/60 bg-accent-soft' : 'border-border hover:border-border-strong hover:bg-bg-hover',
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="mono text-[10.5px] text-text-faint">T-{task.id}</span>
        <div className="flex items-center gap-1.5">
          <span className={clsx('h-1.5 w-1.5 rounded-full', DOT_BG[meta?.tone || 'neutral'])} />
          <span className="text-[10.5px] text-text-muted">{meta?.label || task.status}</span>
          <button
            type="button"
            className="rounded p-0.5 text-text-faint opacity-0 transition-opacity hover:bg-bg-elev2 hover:text-text group-hover:opacity-100"
            onClick={(e) => {
              e.stopPropagation()
              onOpenCollab()
            }}
            title="在协作台打开"
            aria-label={`在协作台打开 T-${task.id}`}
          >
            <ArrowUpRight size={11} />
          </button>
        </div>
      </div>
      <div className="mt-1 line-clamp-2 text-[12.5px] font-medium leading-snug text-text">{task.title}</div>
      <div className="mt-2 flex items-center gap-1.5 text-[11px] text-text-faint">
        <RoleGlyph roleKey={task.role_template_key} size={12} />
        <span className="truncate">{task.role_name || task.role_hint || '未分配'}</span>
        {task.project_name && (
          <>
            <span className="text-border-strong">·</span>
            <span className="truncate">{task.project_name}</span>
          </>
        )}
      </div>
      {(task.depends_on.length > 0 || task.budget_limit !== null) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-text-faint">
          {task.depends_on.length > 0 && (
            <span className="inline-flex items-center gap-1">
              <GitFork size={10} />
              {task.depends_on.map((d) => `#${d}`).join(' ')}
            </span>
          )}
          {task.budget_limit !== null && <span className="mono">预算 {formatNumber(task.budget_limit)}</span>}
        </div>
      )}
    </div>
  )
}

export function TasksPage() {
  const { toast, selectedTaskId, setSelectedTaskId, selectedProjectId, setSelectedProjectId, setInspectorOpen, setInspectorTab } = useAppState()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const { data: tasks = [], isLoading, isError, error, refetch } = useTasks()
  const { data: projects = [] } = useProjects()
  const { data: teams = [] } = useTeams()

  const [view, setView] = useState<ViewMode>('list')
  const [query, setQuery] = useState('')
  const [projectFilter, setProjectFilter] = useState<string>(() =>
    selectedProjectId && !searchParams.has('focus') ? String(selectedProjectId) : 'all',
  )
  const [roleFilter, setRoleFilter] = useState<string>('all')
  const [statusFilter, setStatusFilter] = useState<string>('all')
  const [zoom, setZoom] = useState(1)

  useEffect(() => {
    if (searchParams.get('focus') === 'attention') {
      setStatusFilter('attention')
      const next = new URLSearchParams(searchParams)
      next.delete('focus')
      setSearchParams(next, { replace: true })
    }
  }, [searchParams, setSearchParams])

  const allRoles = useMemo(
    () =>
      teams.flatMap((team) =>
        team.roles.map((role) => ({
          id: role.id,
          name: role.name,
          teamName: team.name,
          template_key: role.template_key,
        })),
      ),
    [teams],
  )

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return tasks
      .filter((task) => {
        if (projectFilter !== 'all' && task.project_id !== Number(projectFilter)) return false
        if (roleFilter !== 'all' && task.role_id !== Number(roleFilter)) return false
        if (!matchesStatus(task, statusFilter)) return false
        if (!q) return true
        return `T-${task.id} ${task.id} ${task.title} ${task.goal} ${task.description} ${task.role_name || ''} ${task.project_name || ''} ${task.status_detail}`
          .toLowerCase()
          .includes(q)
      })
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
  }, [tasks, query, projectFilter, roleFilter, statusFilter])

  const hasFilters = query.trim() !== '' || projectFilter !== 'all' || roleFilter !== 'all' || statusFilter !== 'all'
  const resetFilters = () => {
    setQuery('')
    setProjectFilter('all')
    setRoleFilter('all')
    setStatusFilter('all')
  }

  const openTask = (task: Task, tab: 'context' | 'runs' = 'context') => {
    setSelectedTaskId(task.id)
    setInspectorOpen(true)
    setInspectorTab(tab)
  }

  const openCollab = (task: Task) => {
    setSelectedProjectId(task.project_id)
    setSelectedTaskId(task.id)
    setInspectorOpen(true)
    setInspectorTab('context')
    navigate('/collab')
  }

  const dag = useMemo(() => layoutDag(filtered), [filtered])

  const attentionCount = tasks.filter((t) => ['awaiting_approval', 'blocked', 'quota_exceeded', 'failed'].includes(t.status)).length
  const activeCount = tasks.filter((t) => t.status === 'running' || t.status === 'auditing').length

  if (isLoading) return <LoadingBlock label="正在读取任务看板…" rows={6} />
  if (isError) return <ErrorState title="无法读取任务" message={error?.message || '未知错误'} onRetry={() => void refetch()} />

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-border px-5 pb-2.5 pt-3.5">
        <div>
          <h1 className="text-[18px] font-semibold tracking-[-0.02em] text-text">任务</h1>
          <p className="mt-0.5 text-[12px] text-text-muted">
            {tasks.length} 个任务
            <span className="mx-1.5 text-text-faint">·</span>
            <span className={clsx(activeCount > 0 && 'text-accent-strong')}>{activeCount} 个执行中</span>
            <span className="mx-1.5 text-text-faint">·</span>
            <span className={clsx(attentionCount > 0 && 'text-warn')}>{attentionCount} 个需要关注</span>
          </p>
        </div>
        <div className="segmented" role="group" aria-label="任务视图切换">
          {VIEW_OPTIONS.map((option) => {
            const Icon = option.icon
            return (
              <button
                key={option.key}
                type="button"
                data-active={view === option.key}
                aria-pressed={view === option.key}
                onClick={() => setView(option.key)}
              >
                <Icon size={13} />
                {option.label}
              </button>
            )
          })}
        </div>
      </div>

      {/* filters */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-bg-elev/50 px-5 py-2.5">
        <div className="relative w-[230px]">
          <Search size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-faint" />
          <input
            className="input h-7 pl-8 text-[12px]"
            placeholder="搜索任务编号、标题、目标…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="搜索任务"
          />
          {query && (
            <button type="button" className="absolute right-2 top-1/2 -translate-y-1/2 text-text-faint hover:text-text" onClick={() => setQuery('')} aria-label="清空搜索">
              <X size={12} />
            </button>
          )}
        </div>
        <select className="select h-7 w-[170px] text-[12px]" value={projectFilter} onChange={(e) => setProjectFilter(e.target.value)} aria-label="按项目筛选">
          <option value="all">全部项目</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>{p.name}</option>
          ))}
        </select>
        <select className="select h-7 w-[170px] text-[12px]" value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)} aria-label="按角色筛选">
          <option value="all">全部执行角色</option>
          {allRoles.map((role) => (
            <option key={role.id} value={role.id}>{role.name} · {role.teamName}</option>
          ))}
        </select>
        <select className="select h-7 w-[220px] text-[12px]" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="按状态筛选">
          {STATUS_FILTERS.map((item) => (
            <option key={item.value} value={item.value}>{item.label}</option>
          ))}
        </select>
        {hasFilters && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={resetFilters}>
            <RotateCcw size={12} />
            清除筛选
          </button>
        )}
        <span className="ml-auto text-[11.5px] text-text-faint">
          显示 {filtered.length} / {tasks.length} 个任务
        </span>
      </div>

      <div className="min-h-0 flex-1 overflow-hidden">
        {!tasks.length ? (
          <div className="flex h-full items-center justify-center">
            <EmptyState
              icon={<SquareCheckBig size={20} />}
              title="还没有任务"
              description="任务可以由架构师根据目标规划生成，也可以手动创建。确认计划后，任务会进入调度队列并按依赖与并发约束执行。"
              action={
                <>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={!selectedProjectId}
                    onClick={() => navigate('/projects?plan=1')}
                  >
                    去项目生成计划
                  </button>
                  <button type="button" className="btn" onClick={() => navigate('/projects')}>
                    打开项目工作台
                  </button>
                </>
              }
              className="max-w-[520px]"
            />
          </div>
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={<ListFilter size={18} />}
            title="没有符合条件的任务"
            description="当前筛选条件下没有任务。可以清除筛选，或调整项目、角色与状态条件。"
            action={
              <button type="button" className="btn btn-sm" onClick={resetFilters}>
                <RotateCcw size={12} />
                清除筛选
              </button>
            }
          />
        ) : view === 'list' ? (
          <div className="scroll-area h-full">
            <table className="qf-table">
              <thead>
                <tr>
                  <th className="w-[62px]">编号</th>
                  <th>任务</th>
                  <th className="w-[124px]">项目</th>
                  <th className="w-[118px]">执行者</th>
                  <th className="w-[108px]">状态</th>
                  <th className="w-[64px]">依赖</th>
                  <th className="w-[80px]">更新</th>
                  <th className="w-[38px]" />
                </tr>
              </thead>
              <tbody>
                {filtered.map((task) => (
                  <tr key={task.id} data-selected={selectedTaskId === task.id} className="cursor-pointer" onClick={() => openTask(task)} onDoubleClick={() => openCollab(task)}>
                    <td className="mono whitespace-nowrap text-[11.5px] text-text-faint">T-{task.id}</td>
                    <td>
                      <div className="max-w-[420px] truncate font-medium text-text">{task.title}</div>
                      <div className="mt-0.5 max-w-[420px] truncate text-[11px] text-text-faint">{task.status_detail || task.goal}</div>
                    </td>
                    <td className="max-w-[124px] truncate text-[12px] text-text-muted" title={task.project_name || ''}>{task.project_name || `#${task.project_id}`}</td>
                    <td>
                      <div className="flex items-center gap-1.5 text-[12px] text-text-muted">
                        <RoleGlyph roleKey={task.role_template_key} size={12} />
                        <span className="truncate">{task.role_name || task.role_hint || '未分配'}</span>
                      </div>
                    </td>
                    <td><TaskStatusBadge status={task.status} /></td>
                    <td className="mono whitespace-nowrap text-[11px] text-text-faint">{task.depends_on.length ? task.depends_on.map((d) => `#${d}`).join(' ') : '—'}</td>
                    <td className="whitespace-nowrap text-[11.5px] text-text-faint">{formatRelative(task.updated_at)}</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-icon h-6 w-6"
                        title="在协作台打开"
                        aria-label={`在协作台打开 T-${task.id}`}
                        onClick={(e) => {
                          e.stopPropagation()
                          openCollab(task)
                        }}
                      >
                        <ArrowUpRight size={13} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : view === 'board' ? (
          <div className="scroll-area h-full">
            <div className="grid h-full min-w-[800px] grid-cols-5 gap-3 px-5 py-4">
              {BOARD_COLUMNS.map((column) => {
                const columnTasks = filtered.filter((t) => column.statuses.includes(t.status))
                return (
                  <div key={column.key} className="flex h-full min-h-0 flex-col rounded-[8px] border border-border bg-bg-elev/60">
                    <div className="flex shrink-0 items-center gap-1.5 border-b border-border px-2.5 py-2.5">
                      <span className={clsx('h-2 w-2 shrink-0 rounded-full', DOT_BG[column.tone])} />
                      <span className="truncate text-[12px] font-semibold text-text" title={column.label}>{column.label}</span>
                      <span className="mono ml-auto shrink-0 rounded-[4px] bg-bg-elev2 px-1.5 py-0.5 text-[10.5px] text-text-faint">{columnTasks.length}</span>
                    </div>
                    <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-2">
                      {columnTasks.length === 0 ? (
                        <div className="flex flex-1 items-center justify-center rounded-[6px] border border-dashed border-border px-2 py-6 text-center text-[11.5px] text-text-faint">
                          此列暂无任务
                        </div>
                      ) : (
                        columnTasks.map((task) => (
                          <TaskCard
                            key={task.id}
                            task={task}
                            selected={selectedTaskId === task.id}
                            onSelect={() => openTask(task)}
                            onOpenCollab={() => openCollab(task)}
                          />
                        ))
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        ) : (
          <div className="relative flex h-full flex-col">
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-5 py-2 text-[11.5px] text-text-faint">
              <span>每个节点是一个任务，箭头从前置任务指向后续任务。点击查看详情，双击在协作台打开。</span>
              <div className="ml-auto flex items-center gap-1">
                <button type="button" className="btn btn-icon h-6 w-6" onClick={() => setZoom((z) => Math.max(0.6, Number((z - 0.1).toFixed(2))))} aria-label="缩小依赖图">
                  <Minus size={12} />
                </button>
                <span className="mono w-[44px] text-center text-[11px] text-text-muted">{Math.round(zoom * 100)}%</span>
                <button type="button" className="btn btn-icon h-6 w-6" onClick={() => setZoom((z) => Math.min(1.4, Number((z + 0.1).toFixed(2))))} aria-label="放大依赖图">
                  <Plus size={12} />
                </button>
                <button type="button" className="btn btn-icon h-6 w-6" onClick={() => setZoom(1)} aria-label="重置缩放" title="重置缩放">
                  <Maximize2 size={12} />
                </button>
              </div>
            </div>
            <div className="scroll-area min-h-0 flex-1 bg-[radial-gradient(var(--border)_1px,transparent_1px)] [background-size:18px_18px]">
              <div
                className="relative"
                style={{ width: dag.width * zoom, height: dag.height * zoom }}
              >
                <div
                  className="absolute left-0 top-0 origin-top-left"
                  style={{ width: dag.width, height: dag.height, transform: `scale(${zoom})` }}
                >
                  <svg width={dag.width} height={dag.height} className="pointer-events-none absolute inset-0 overflow-visible" aria-hidden="true">
                    <defs>
                      <marker id="dag-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                        <path d="M 0 1 L 9 5 L 0 9 z" fill="var(--border-strong)" />
                      </marker>
                      <marker id="dag-arrow-active" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                        <path d="M 0 1 L 9 5 L 0 9 z" fill="var(--accent)" />
                      </marker>
                    </defs>
                    {dag.edges.map((edge) => {
                      const active = selectedTaskId !== null && (edge.from === String(selectedTaskId) || edge.to === String(selectedTaskId))
                      return (
                        <path
                          key={`${edge.from}-${edge.to}`}
                          d={edge.path}
                          fill="none"
                          stroke={active ? 'var(--accent)' : 'var(--border-strong)'}
                          strokeWidth={active ? 1.8 : 1.2}
                          markerEnd={active ? 'url(#dag-arrow-active)' : 'url(#dag-arrow)'}
                          opacity={active ? 0.95 : 0.7}
                        />
                      )
                    })}
                  </svg>
                  {dag.nodes.map((node) => {
                    const task = node.task
                    const meta = TASK_STATUS_META[task.status]
                    const selected = selectedTaskId === task.id
                    return (
                      <button
                        key={task.id}
                        type="button"
                        onClick={() => openTask(task)}
                        onDoubleClick={() => openCollab(task)}
                        className={clsx(
                          'absolute flex flex-col justify-center rounded-[7px] border px-2.5 text-left shadow-card transition-colors duration-150',
                          selected ? 'border-accent bg-accent-soft' : 'border-border bg-bg-elev hover:border-border-strong hover:bg-bg-hover',
                        )}
                        style={{ left: node.x, top: node.y, width: node.w, height: node.h }}
                        title={`T-${task.id} · ${task.title}\n${meta?.label || task.status} · ${task.role_name || '未分配'}`}
                      >
                        <div className="flex items-center gap-1.5">
                          <span className={clsx('h-1.5 w-1.5 shrink-0 rounded-full', DOT_BG[meta?.tone || 'neutral'], meta?.active && 'animate-pulse-dot')} />
                          <span className="mono text-[10.5px] text-text-faint">T-{task.id}</span>
                          <span className="ml-auto truncate text-[10px] text-text-muted">{meta?.label || task.status}</span>
                        </div>
                        <div className="mt-1 truncate text-[12px] font-medium text-text">{task.title}</div>
                        <div className="mt-0.5 flex items-center gap-1 truncate text-[10.5px] text-text-faint">
                          <RoleGlyph roleKey={task.role_template_key} size={10} />
                          <span className="truncate">{task.role_name || task.role_hint || '未分配'}</span>
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-3 border-t border-border bg-bg-elev px-5 py-2 text-[11px] text-text-muted">
              {TASK_STATUS_ORDER.filter((s) => ['pending', 'running', 'awaiting_approval', 'rework', 'quota_exceeded', 'done', 'failed'].includes(s)).map((status: TaskStatus) => (
                <span key={status} className="inline-flex items-center gap-1.5">
                  <span className={clsx('h-2 w-2 rounded-full', DOT_BG[TASK_STATUS_META[status].tone])} />
                  {TASK_STATUS_META[status].label}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
