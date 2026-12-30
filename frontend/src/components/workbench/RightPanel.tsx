import { useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardList,
  FileDiff,
  FolderOpen,
  GitBranch,
  GitPullRequest,
  Info,
  ListTree,
  PanelRightClose,
  RefreshCw,
  ShieldCheck,
  UsersRound,
  XCircle,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useAppState, type RightPanelTab } from '../../lib/store'
import {
  useGitDiff,
  useGitLog,
  useGitStatus,
  useProject,
  useProjectPlans,
  useProjectTasks,
  useTeams,
} from '../../lib/queries'
import { TASK_STATUS_META } from '../../lib/status'
import { formatRelative } from '../../lib/format'
import { DiffView } from '../DiffView'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { api, errorMessage } from '../../lib/api'
import { RoleGlyph } from '../RoleGlyph'
import { EmptyState, TaskStatusBadge } from '../ui/primitives'
import { roleKeyForTask } from '../../lib/taskUtils'
import type { Plan, Task } from '../../lib/types'

const TABS: Array<{ key: RightPanelTab; label: string; icon: typeof UsersRound }> = [
  { key: 'team', label: 'AI 团队', icon: UsersRound },
  { key: 'plan', label: '执行计划', icon: ClipboardList },
  { key: 'changes', label: '代码变更', icon: FileDiff },
  { key: 'review', label: '审查结果', icon: ShieldCheck },
]

/** Small collapsible section inside the right panel. */
function Section({
  title,
  count,
  children,
  defaultOpen = true,
}: {
  title: string
  count?: string
  children: React.ReactNode
  defaultOpen?: boolean
}) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="border-b border-border last:border-b-0">
      <button
        type="button"
        className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint hover:text-text-muted"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        <span className={clsx('transition-transform', open ? 'rotate-90' : '')}>▸</span>
        <span className="flex-1">{title}</span>
        {count && <span className="mono text-[10px] font-normal normal-case text-text-faint">{count}</span>}
      </button>
      {open && <div className="px-2.5 pb-2.5">{children}</div>}
    </div>
  )
}

function UnsupportedNote({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-1.5 rounded-[6px] border border-dashed border-border px-2 py-1.5 text-[11px] leading-relaxed text-text-faint">
      <Info size={11} className="mt-0.5 shrink-0" />
      <span className="min-w-0">{children}</span>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Team tab
// ---------------------------------------------------------------------------
function TeamTab() {
  const { selectedProjectId, selectedTaskId } = useAppState()
  const { data: project } = useProject(selectedProjectId)
  const { data: teams = [] } = useTeams()
  const { data: tasks = [] } = useProjectTasks(selectedProjectId)
  const team = teams.find((t) => t.id === (project?.team_id ?? -1)) ?? null

  if (!project) {
    return <EmptyState icon={<FolderOpen size={18} />} title="尚未选择项目" description="在左侧选择一个项目后查看其 AI 团队协作图。" className="!py-8" />
  }
  if (!team) {
    return (
      <div className="p-2.5">
        <UnsupportedNote>
          项目「{project.name}」还没有绑定 AI 团队。请前往「AI 团队」创建或选择团队，然后在「项目管理」中为项目绑定团队。
        </UnsupportedNote>
      </div>
    )
  }

  const activeTask = tasks.find((t) => t.id === selectedTaskId) ?? null

  return (
    <div className="flex flex-col gap-2 p-2.5">
      <div className="flex items-center gap-2 rounded-[6px] border border-border bg-bg-elev2 px-2 py-1.5">
        <span className="flex h-6 w-6 items-center justify-center rounded-[5px] bg-accent-soft"><ListTree size={13} className="text-accent-strong" /></span>
        <div className="min-w-0 flex-1">
          <div className="truncate text-[12px] font-medium text-text">{project.name}</div>
          <div className="truncate text-[10.5px] text-text-faint">团队：{team.name} · {team.roles.length} 个角色</div>
        </div>
      </div>

      {/* collaboration graph: project -> team -> roles */}
      <svg viewBox="0 0 300 92" className="h-[92px] w-full" role="img" aria-label="项目与角色协作关系">
        <defs>
          <marker id="rp-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0,0 L8,4 L0,8 z" fill="currentColor" className="text-border-strong" />
          </marker>
        </defs>
        {team.roles.slice(0, 6).map((role, i, arr) => {
          const y = arr.length === 1 ? 46 : 10 + (i * 72) / (arr.length - 1)
          return (
            <g key={role.id}>
              <line x1="92" y1="46" x2="204" y2={y} stroke="currentColor" className="text-border-strong" strokeWidth="1" />
              <rect x="206" y={y - 10} width="90" height="20" rx="5" className="fill-bg-elev2 stroke-border" strokeWidth="1" />
              <text x="212" y={y + 3.5} className="fill-text text-[9px]" style={{ fontSize: 9 }}>
                {role.name.slice(0, 6)}
              </text>
              <circle cx="286" cy={y} r="3" className={role.bound ? 'fill-success' : 'fill-text-faint'} />
            </g>
          )
        })}
        <rect x="6" y="34" width="86" height="24" rx="6" className="fill-accent-soft stroke-accent" strokeWidth="1" />
        <text x="14" y="49" className="fill-text" style={{ fontSize: 9.5 }}>{project.name.slice(0, 8)}</text>
        <circle cx="98" cy="46" r="2.5" className="fill-accent" />
      </svg>

      <div className="space-y-1">
        {team.roles.map((role) => {
          const roleTasks = tasks.filter((t) => t.role_id === role.id)
          const activeCount = roleTasks.filter((t) => ['running', 'auditing'].includes(t.status)).length
          const isCurrent = activeTask?.role_id === role.id
          return (
            <div
              key={role.id}
              className={clsx(
                'flex items-center gap-2 rounded-[6px] border px-2 py-1.5',
                isCurrent ? 'border-[color-mix(in_srgb,var(--accent)_50%,transparent)] bg-accent-soft' : 'border-border bg-bg',
              )}
            >
              <RoleGlyph roleKey={role.template_key} size={13} framed />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="truncate text-[12px] font-medium text-text">{role.name}</span>
                  {activeCount > 0 && <span className="badge badge-accent">执行中 {activeCount}</span>}
                </div>
                <div className="truncate text-[10.5px] text-text-faint">
                  {role.bound ? `${role.provider_name ?? role.provider_kind} · ${role.model_key ?? role.model_name}` : '未绑定模型'}
                </div>
              </div>
              <span className="mono shrink-0 text-[10.5px] text-text-faint">{roleTasks.length} 任务</span>
              <span className={clsx('h-1.5 w-1.5 shrink-0 rounded-full', role.bound ? 'bg-success' : 'bg-text-faint')} title={role.bound ? '已绑定模型' : '未绑定模型'} />
            </div>
          )
        })}
      </div>

      {activeTask && (
        <div className="rounded-[6px] border border-border bg-bg px-2 py-1.5 text-[11px] text-text-muted">
          当前任务 <span className="mono text-text">T-{activeTask.id}</span> 由{' '}
          <span className="text-text">{activeTask.role_name || activeTask.role_hint || '未分配'}</span> 执行（{TASK_STATUS_META[activeTask.status]?.label ?? activeTask.status}）
        </div>
      )}
      <UnsupportedNote>
        协作图来自后端真实的团队、角色与项目任务关联；后端未提供 Agent 间的消息路由记录，因此不展示虚构的 Agent 间对话连线。
      </UnsupportedNote>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Plan tab
// ---------------------------------------------------------------------------
function PlanTab() {
  const { selectedProjectId, setSelectedTaskId } = useAppState()
  const { data: plans = [], isLoading } = useProjectPlans(selectedProjectId)
  const { data: tasks = [] } = useProjectTasks(selectedProjectId)
  const navigate = useNavigate()

  if (selectedProjectId === null) {
    return <EmptyState icon={<ClipboardList size={18} />} title="尚未选择项目" description="选择项目后查看执行计划与任务进度。" className="!py-8" />
  }
  if (isLoading) {
    return <div className="p-3 text-[12px] text-text-muted">正在读取执行计划…</div>
  }
  if (!plans.length) {
    return (
      <div className="p-2.5">
        <UnsupportedNote>
          该项目还没有生成任务计划。可以前往「项目管理」为目标生成计划，或由 Agent 对话直接创建任务。
          <button type="button" className="mt-1.5 block text-accent-strong hover:underline" onClick={() => navigate('/projects?plan=1')}>
            去生成任务计划 →
          </button>
        </UnsupportedNote>
      </div>
    )
  }

  const sorted = [...plans].sort((a, b) => b.created_at.localeCompare(a.created_at))
  return (
    <div className="space-y-2 p-2.5">
      {sorted.map((plan) => (
        <PlanCard key={plan.id} plan={plan} tasks={tasks} onSelectTask={(t) => setSelectedTaskId(t.id)} />
      ))}
    </div>
  )
}

function PlanCard({ plan, tasks, onSelectTask }: { plan: Plan; tasks: Task[]; onSelectTask: (task: Task) => void }) {
  const [open, setOpen] = useState(plan.status === 'confirmed')
  const planTasks = tasks.filter((t) => t.plan_id === plan.id)
  const done = planTasks.filter((t) => t.status === 'done').length
  const pct = planTasks.length ? Math.round((done / planTasks.length) * 100) : 0
  const statusTone = plan.status === 'confirmed' ? 'success' : plan.status === 'rejected' ? 'danger' : 'warn'
  return (
    <div className="rounded-[7px] border border-border bg-bg">
      <button type="button" className="flex w-full items-center gap-2 px-2.5 py-2 text-left" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <span className={clsx('text-[10px] text-text-faint transition-transform', open && 'rotate-90')}>▸</span>
        <div className="min-w-0 flex-1">
          <div className="truncate text-[12px] font-medium text-text" title={plan.requirement}>{plan.summary || plan.requirement}</div>
          <div className="mt-0.5 text-[10.5px] text-text-faint">
            {statusTone === 'success' ? '已确认' : statusTone === 'danger' ? '已拒绝' : '草稿'} · {done}/{planTasks.length || plan.task_count || 0} 完成 · {formatRelative(plan.created_at)}
          </div>
        </div>
        <span className="mono shrink-0 text-[10.5px] text-text-muted">{pct}%</span>
      </button>
      <div className="px-2.5 pb-1.5">
        <div className="h-[4px] overflow-hidden rounded-full bg-bg-elev2">
          <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${pct}%` }} />
        </div>
      </div>
      {open && (
        <div className="space-y-1 px-2.5 pb-2.5">
          {planTasks.length === 0 ? (
            <div className="text-[11px] text-text-faint">该计划没有关联任务（可能已被移除或尚未展开）。</div>
          ) : (
            planTasks.map((t) => {
              const meta = TASK_STATUS_META[t.status]
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => onSelectTask(t)}
                  className="flex w-full items-center gap-1.5 rounded-[5px] px-1.5 py-1 text-left hover:bg-bg-hover"
                >
                  <RoleGlyph roleKey={roleKeyForTask(t)} size={12} />
                  <span className="mono shrink-0 text-[10px] text-text-faint">T-{t.id}</span>
                  <span className="min-w-0 flex-1 truncate text-[11.5px] text-text">{t.title}</span>
                  <span className={clsx('shrink-0 text-[10px]', meta?.tone === 'success' ? 'text-success' : meta?.tone === 'danger' ? 'text-danger' : 'text-text-muted')}>
                    {meta?.label ?? t.status}
                  </span>
                </button>
              )
            })
          )}
          {plan.warnings.length > 0 && (
            <div className="mt-1 space-y-1">
              {plan.warnings.map((w, i) => (
                <div key={i} className="flex items-start gap-1 text-[10.5px] text-warn">
                  <AlertTriangle size={10} className="mt-0.5 shrink-0" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Changes tab
// ---------------------------------------------------------------------------
function ChangesTab() {
  const { selectedProjectId, setSelectedTaskId, bumpWorkspaceRefresh, workspaceRefreshTick: _tick, toast } = useAppState()
  const queryClient = useQueryClient()
  const [commitMsg, setCommitMsg] = useState('')
  const [gitBusy, setGitBusy] = useState<string | null>(null)
  const [confirmGit, setConfirmGit] = useState<'commit' | 'push' | null>(null)
  const [prOpen, setPrOpen] = useState(false)
  const [prTitle, setPrTitle] = useState('')
  const [prBody, setPrBody] = useState('')
  const [prBusy, setPrBusy] = useState(false)
  const { data: project } = useProject(selectedProjectId)
  const { data: tasks = [], refetch: refetchTasks, isFetching: tasksFetching } = useProjectTasks(selectedProjectId)
  const [mode, setMode] = useState<'worktree' | 'tasks'>('tasks')
  const status = useGitStatus(selectedProjectId)
  const log = useGitLog(selectedProjectId, 5)
  const [diffPath, setDiffPath] = useState<string | null>(null)
  const diff = useGitDiff(selectedProjectId, mode === 'worktree' && diffPath ? { path: diffPath } : null)

  const changedTasks = useMemo(
    () => tasks.filter((t) => t.merged_at || t.branch || (t.diff_stat && Object.keys(t.diff_stat).length > 0)),
    [tasks],
  )

  if (selectedProjectId === null) {
    return <EmptyState icon={<FileDiff size={18} />} title="尚未选择项目" description="选择项目后查看工作区变更与任务分支。" className="!py-8" />
  }

  const st = status.data
  // The backend returns staged/unstaged/conflicts as {path, code} and untracked as plain paths.
  // Normalize both shapes here so a bare path can never crash the panel.
  const asEntry = (e: { path: string; code?: string } | string): { path: string; code: string } =>
    typeof e === 'string' ? { path: e, code: '??' } : { path: e.path, code: e.code ?? '' }
  const allEntries = st
    ? [...st.conflicts.map(asEntry), ...st.staged.map(asEntry), ...st.unstaged.map(asEntry), ...st.untracked.map(asEntry)]
    : []
  const codeLabel = (code: string) =>
    code.includes('?') ? '未跟踪' : code.includes('U') ? '冲突' : code[0] !== ' ' ? '已暂存' : '已修改'

  return (
    <div className="flex flex-col">
      <div className="flex items-center gap-1 border-b border-border px-2.5 py-2">
        <div className="segmented" role="group" aria-label="变更来源">
          <button type="button" data-active={mode === 'tasks'} aria-pressed={mode === 'tasks'} onClick={() => setMode('tasks')}>
            任务分支
          </button>
          <button type="button" data-active={mode === 'worktree'} aria-pressed={mode === 'worktree'} onClick={() => setMode('worktree')}>
            工作区
          </button>
        </div>
        <button
          type="button"
          className="btn btn-icon ml-auto h-6 w-6"
          title="刷新 Git 状态与任务变更"
          onClick={() => {
            void status.refetch()
            void refetchTasks()
            void log.refetch()
            bumpWorkspaceRefresh()
          }}
        >
          <RefreshCw size={12} className={status.isFetching || tasksFetching ? 'animate-spin' : ''} />
        </button>
      </div>

      {mode === 'tasks' ? (
        <div className="p-2.5">
          {changedTasks.length === 0 ? (
            <div className="text-[11.5px] leading-relaxed text-text-faint">
              还没有产生代码变更的任务。任务执行并生成改动后，其分支与差异会显示在这里。
            </div>
          ) : (
            <div className="space-y-1">
              {changedTasks.map((t) => {
                const stat = t.diff_stat || {}
                const files = typeof stat.files === 'number' ? stat.files : Number(stat.files ?? 0) || null
                const ins = typeof stat.insertions === 'number' ? stat.insertions : null
                const del = typeof stat.deletions === 'number' ? stat.deletions : null
                return (
                  <button
                    key={t.id}
                    type="button"
                    className={clsx(
                      'flex w-full items-center gap-2 rounded-[6px] border px-2 py-1.5 text-left transition-colors',
                      'border-border bg-bg hover:border-border-strong hover:bg-bg-hover',
                    )}
                    onClick={() => setSelectedTaskId(t.id)}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="mono text-[10.5px] text-text-faint">T-{t.id}</span>
                        <span className="min-w-0 flex-1 truncate text-[12px] text-text">{t.title}</span>
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-text-faint">
                        {t.branch && (
                          <span className="mono flex items-center gap-0.5">
                            <GitBranch size={9} />
                            {t.branch}
                          </span>
                        )}
                        {t.merged_at && <span className="badge badge-success">已合并</span>}
                        {files !== null && <span>{files} 文件</span>}
                        {ins !== null && <span className="text-success">+{ins}</span>}
                        {del !== null && <span className="text-danger">−{del}</span>}
                      </div>
                    </div>
                    <TaskStatusBadge status={t.status} />
                  </button>
                )
              })}
            </div>
          )}
        </div>
      ) : (
        <div>
          {status.isLoading ? (
            <div className="p-3 text-[12px] text-text-muted">正在读取 Git 状态…</div>
          ) : status.isError ? (
            <div className="p-2.5 text-[11.5px] text-danger">{status.error instanceof Error ? status.error.message : '读取 Git 状态失败'}</div>
          ) : !st ? null : (
            <>
              <div className="flex flex-wrap items-center gap-2 border-b border-border px-2.5 py-2 text-[11px] text-text-muted">
                <span className="flex items-center gap-1">
                  <GitBranch size={11} className="text-text-faint" />
                  <span className="mono text-text">{st.branch ?? '未知分支'}</span>
                </span>
                {st.upstream && <span className="mono text-[10.5px] text-text-faint">{st.upstream}</span>}
                {(st.ahead > 0 || st.behind > 0) && (
                  <span className="mono text-[10.5px]">
                    ↑{st.ahead} ↓{st.behind}
                  </span>
                )}
                <span className="ml-auto text-[10.5px] text-text-faint">{project?.base_branch ? `基准 ${project.base_branch}` : ''}</span>
              </div>
              {st.clean ? (
                <div className="flex items-center gap-1.5 px-2.5 py-2 text-[11.5px] text-text-muted">
                  <CheckCircle2 size={13} className="text-success" />
                  工作区干净，没有未提交的变更
                </div>
              ) : (
                <div className="max-h-[260px] space-y-0.5 overflow-auto p-1.5">
                  {allEntries.map((entry, i) => (
                    <button
                      key={`${entry.path}-${i}`}
                      type="button"
                      onClick={() => setDiffPath(entry.path)}
                      className={clsx(
                        'flex w-full items-center gap-1.5 rounded-[5px] px-2 py-1 text-left',
                        diffPath === entry.path ? 'bg-bg-active' : 'hover:bg-bg-hover',
                      )}
                    >
                      <span
                        className={clsx(
                          'mono w-[40px] shrink-0 text-center text-[10px]',
                          entry.code.includes('U') ? 'text-danger' : entry.code.includes('?') ? 'text-info' : entry.code[0] !== ' ' ? 'text-success' : 'text-warn',
                        )}
                      >
                        {entry.code.trim() || 'M'}
                      </span>
                      <span className="mono min-w-0 flex-1 truncate text-[11px] text-text">{entry.path}</span>
                      <span className="shrink-0 text-[10px] text-text-faint">{codeLabel(entry.code)}</span>
                    </button>
                  ))}
                </div>
              )}
              {diffPath && (
                <div className="border-t border-border p-2">
                  <div className="mb-1.5 flex items-center gap-2">
                    <span className="mono min-w-0 flex-1 truncate text-[11px] text-text">{diffPath}</span>
                    <button type="button" className="btn btn-ghost btn-xs" onClick={() => setDiffPath(null)}>
                      关闭
                    </button>
                  </div>
                  {diff.isLoading ? (
                    <div className="py-2 text-[11.5px] text-text-muted">正在读取差异…</div>
                  ) : diff.isError ? (
                    <div className="text-[11.5px] text-danger">{diff.error instanceof Error ? diff.error.message : '读取差异失败'}</div>
                  ) : diff.data ? (
                    <>
                      <DiffView diff={diff.data.diff} className="max-h-[320px]" />
                      {diff.data.truncated && <div className="mt-1 text-[10.5px] text-warn">差异过长，已截断显示。</div>}
                    </>
                  ) : null}
                </div>
              )}
              {st.conflicts.length > 0 && (
                <div className="border-t border-border px-2.5 py-2">
                  <div className="mb-1 flex items-center gap-1 text-[11px] font-medium text-danger">
                    <AlertTriangle size={11} />
                    {st.conflicts.length} 个冲突文件
                  </div>
                  <div className="text-[10.5px] leading-relaxed text-text-faint">
                    {st.conflict_support || '后端当前只读展示冲突，不提供冲突解决写操作。'}
                  </div>
                </div>
              )}
              <div className="space-y-2 border-t border-border px-2.5 py-2.5">
                <div className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-text-faint">
                  <GitPullRequest size={10} />
                  写操作（显式确认 + 写入安全审计日志）
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    className="btn btn-xs"
                    disabled={!!gitBusy || allEntries.length === 0}
                    onClick={async () => {
                      if (selectedProjectId === null || allEntries.length === 0) return
                      setGitBusy('stage')
                      try {
                        await api.gitStage(selectedProjectId, allEntries.map((e) => e.path))
                        toast('success', '已暂存全部更改', `${allEntries.length} 个文件`)
                        await status.refetch()
                        void queryClient.invalidateQueries({ queryKey: ['git-log', selectedProjectId] })
                      } catch (err) {
                        toast('error', '暂存失败', errorMessage(err))
                      } finally {
                        setGitBusy(null)
                      }
                    }}
                  >
                    <CheckCircle2 size={11} />
                    {gitBusy === 'stage' ? '暂存中…' : '暂存全部更改'}
                  </button>
                  <button type="button" className="btn btn-xs" disabled={!!gitBusy || !st?.branch || st.branch.startsWith('(')} onClick={() => setConfirmGit('push')}>
                    <GitBranch size={11} />
                    推送
                  </button>
                  <button
                    type="button"
                    className="btn btn-xs"
                    disabled={!!gitBusy}
                    onClick={() => {
                      setPrTitle('')
                      setPrBody('')
                      setPrOpen(true)
                    }}
                  >
                    <GitPullRequest size={11} />
                    创建 PR
                  </button>
                </div>
                <div className="flex gap-1.5">
                  <input
                    className="input h-7 min-w-0 flex-1 text-[11.5px]"
                    placeholder="提交说明（git commit -m）"
                    aria-label="提交说明"
                    value={commitMsg}
                    onChange={(e) => setCommitMsg(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-xs btn-primary"
                    disabled={!commitMsg.trim() || !!gitBusy}
                    onClick={() => setConfirmGit('commit')}
                  >
                    提交
                  </button>
                </div>
                <p className="text-[10.5px] leading-relaxed text-text-faint">
                  暂存 / 提交 / 推送 / PR 由后端要求 confirm=true 并写入安全审计日志（git.stage / git.commit / git.push / git.pr）；推送与 PR 失败时返回真实 Git / GitHub CLI 错误，不会伪称成功。
                </p>
              </div>
              {log.data && (
                <div className="border-t border-border px-2.5 py-2">
                  <div className="mb-1 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-text-faint">最近提交</div>
                  {log.data.commits.length === 0 ? (
                    <div className="text-[11px] text-text-faint">没有提交记录</div>
                  ) : (
                    <div className="space-y-0.5">
                      {log.data.commits.map((c) => (
                        <div key={c.sha} className="flex items-center gap-1.5 text-[11px]">
                          <span className="mono shrink-0 text-text-faint">{c.short}</span>
                          <span className="min-w-0 flex-1 truncate text-text-muted" title={c.subject}>{c.subject}</span>
                          <span className="shrink-0 text-[10px] text-text-faint">{formatRelative(c.date)}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
              <div className="border-t border-border p-2">
                <UnsupportedNote>
                  冲突消解仍需在本机 Git 工具中完成；推送与 PR 的结果取决于本机凭据、远程仓库与 GitHub CLI（gh），失败时界面显示后端返回的真实错误。
                </UnsupportedNote>
              </div>
            </>
          )}
        </div>
      )}

      <ConfirmDialog
        open={confirmGit === 'commit'}
        title="提交工作区更改？"
        description={`将执行 git commit -m "${commitMsg.trim().slice(0, 80)}"；已暂存的更改会写入本地仓库并追加 git.commit 审计日志。`}
        confirmLabel="提交"
        loading={gitBusy === 'commit'}
        onCancel={() => setConfirmGit(null)}
        onConfirm={async () => {
          if (selectedProjectId === null) return
          setConfirmGit(null)
          setGitBusy('commit')
          try {
            const res = await api.gitCreateCommit(selectedProjectId, { message: commitMsg.trim(), confirm: true })
            toast('success', '已提交', `${res.sha} · ${commitMsg.trim().slice(0, 60)}`)
            setCommitMsg('')
            await status.refetch()
            void log.refetch()
            void queryClient.invalidateQueries({ queryKey: ['git-log', selectedProjectId] })
          } catch (err) {
            toast('error', '提交失败', errorMessage(err))
          } finally {
            setGitBusy(null)
          }
        }}
      />
      <ConfirmDialog
        open={confirmGit === 'push'}
        title="推送当前分⽀到远程仓库？"
        description="将执行 git push（默认 origin 与当前分支）；这是对外部仓库的写操作，会追加 git.push 审计日志，失败时返回真实 Git 错误。"
        confirmLabel="推送"
        loading={gitBusy === 'push'}
        onCancel={() => setConfirmGit(null)}
        onConfirm={async () => {
          if (selectedProjectId === null) return
          setConfirmGit(null)
          setGitBusy('push')
          try {
            const branch = st?.branch && !st.branch.startsWith('(') ? st.branch : undefined
            const res = await api.gitPush(selectedProjectId, { branch, confirm: true })
            toast('success', '推送成功', `${res.remote}/${res.branch}`)
            await status.refetch()
            void log.refetch()
          } catch (err) {
            toast('error', '推送失败', errorMessage(err))
          } finally {
            setGitBusy(null)
          }
        }}
      />
      <Modal
        open={prOpen}
        onClose={() => setPrOpen(false)}
        title="创建 Pull Request（GitHub CLI）"
        description="调用本机 gh pr create 在当前项目目录创建 PR；未安装 gh 或未登录时会返回真实错误。"
        className="max-w-[540px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setPrOpen(false)} disabled={prBusy}>
              取消
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={prBusy || !prTitle.trim()}
              onClick={async () => {
                if (selectedProjectId === null) return
                setPrBusy(true)
                try {
                  const res = await api.gitPr(selectedProjectId, {
                    title: prTitle.trim(),
                    body: prBody,
                    base: project?.base_branch ?? undefined,
                    confirm: true,
                  })
                  toast('success', 'PR 已创建', res.output.split('\n')[0] || res.title)
                  setPrOpen(false)
                } catch (err) {
                  toast('error', '创建 PR 失败', errorMessage(err))
                } finally {
                  setPrBusy(false)
                }
              }}
            >
              {prBusy ? '创建中…' : '创建 PR'}
            </button>
          </>
        }
      >
        <div className="space-y-3">
          <div>
            <label className="label" htmlFor="git-pr-title">
              PR 标题 <span className="text-danger">*</span>
            </label>
            <input id="git-pr-title" className="input mt-1" value={prTitle} onChange={(e) => setPrTitle(e.target.value)} placeholder="例如：feat: 状态栏键盘导航" />
          </div>
          <div>
            <label className="label" htmlFor="git-pr-body">
              描述
            </label>
            <textarea id="git-pr-body" className="textarea mt-1 min-h-[80px] text-[12px]" value={prBody} onChange={(e) => setPrBody(e.target.value)} placeholder="变更说明、验证方式…" />
          </div>
          {project?.base_branch && <div className="text-[11px] text-text-faint">目标分支：{project.base_branch}</div>}
        </div>
      </Modal>

    </div>
  )

}

// ---------------------------------------------------------------------------
// Review tab
// ---------------------------------------------------------------------------
function ReviewTab() {
  const { selectedProjectId, selectedTaskId, setSelectedTaskId } = useAppState()
  const { data: tasks = [] } = useProjectTasks(selectedProjectId)

  const reviewed = useMemo(
    () =>
      tasks
        .filter((t) => t.audit_report && (t.audit_report.summary || t.audit_report.verdict || (t.audit_report.issues?.length ?? 0) > 0))
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at)),
    [tasks],
  )
  const pending = tasks.filter((t) => t.status === 'awaiting_approval')

  if (selectedProjectId === null) {
    return <EmptyState icon={<ShieldCheck size={18} />} title="尚未选择项目" description="选择项目后查看 AI 审查与验收结果。" className="!py-8" />
  }
  if (!reviewed.length && !pending.length) {
    return (
      <div className="p-2.5">
        <UnsupportedNote>
          还没有审查结果。任务经过 QA 与审查角色产出审计报告后，结论与问题列表会显示在这里。
        </UnsupportedNote>
      </div>
    )
  }

  return (
    <div className="space-y-2 p-2.5">
      {pending.length > 0 && (
        <Section title="待你审批" count={String(pending.length)}>
          <div className="space-y-1">
            {pending.map((t) => (
              <button
                key={t.id}
                type="button"
                className="flex w-full items-center gap-2 rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-2 py-1.5 text-left"
                onClick={() => setSelectedTaskId(t.id)}
              >
                <span className="mono text-[10.5px] text-warn">T-{t.id}</span>
                <span className="min-w-0 flex-1 truncate text-[12px] text-text">{t.title}</span>
                <span className="shrink-0 text-[10.5px] text-warn">需审批</span>
              </button>
            ))}
          </div>
        </Section>
      )}
      <Section title="审查结论" count={String(reviewed.length)}>
        {reviewed.length === 0 ? (
          <div className="text-[11.5px] text-text-faint">暂无审查记录。</div>
        ) : (
          <div className="space-y-1.5">
            {reviewed.map((t) => {
              const report = t.audit_report
              const issues = report.issues || []
              const verdict = (report.verdict || '').toLowerCase()
              const pass = ['pass', 'approved', 'ok', '通过'].some((k) => verdict.includes(k))
              const fail = ['fail', 'reject', 'needs_rework', '不通过', '未通过'].some((k) => verdict.includes(k))
              const isCurrent = t.id === selectedTaskId
              return (
                <button
                  key={t.id}
                  type="button"
                  className={clsx(
                    'w-full rounded-[6px] border px-2 py-1.5 text-left transition-colors',
                    isCurrent ? 'border-[color-mix(in_srgb,var(--accent)_50%,transparent)] bg-accent-soft' : 'border-border bg-bg hover:bg-bg-hover',
                  )}
                  onClick={() => setSelectedTaskId(t.id)}
                >
                  <div className="flex items-center gap-1.5">
                    {pass ? (
                      <CheckCircle2 size={13} className="shrink-0 text-success" />
                    ) : fail ? (
                      <XCircle size={13} className="shrink-0 text-danger" />
                    ) : (
                      <Info size={13} className="shrink-0 text-warn" />
                    )}
                    <span className="mono shrink-0 text-[10.5px] text-text-faint">T-{t.id}</span>
                    <span className="min-w-0 flex-1 truncate text-[12px] font-medium text-text">{t.title}</span>
                    <span className={clsx('shrink-0 text-[10px]', pass ? 'text-success' : fail ? 'text-danger' : 'text-warn')}>
                      {report.verdict || '已审查'}
                    </span>
                  </div>
                  {report.summary && <div className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-text-muted">{report.summary}</div>}
                  {issues.length > 0 && (
                    <div className="mt-1 space-y-0.5">
                      {issues.slice(0, 3).map((issue, i) => (
                        <div key={i} className="flex items-start gap-1 text-[10.5px]">
                          <span
                            className={clsx(
                              'mt-0.5 shrink-0 rounded-[3px] px-1 text-[9.5px] font-medium',
                              issue.severity === 'critical' ? 'bg-danger-soft text-danger' : issue.severity === 'major' ? 'bg-warn-soft text-warn' : 'bg-bg-elev2 text-text-muted',
                            )}
                          >
                            {issue.severity}
                          </span>
                          <span className="min-w-0 flex-1 break-words text-text-muted">
                            {issue.file ? <span className="mono text-text-faint">{issue.file}：</span> : null}
                            {issue.message}
                          </span>
                        </div>
                      ))}
                      {issues.length > 3 && <div className="text-[10px] text-text-faint">还有 {issues.length - 3} 个问题…</div>}
                    </div>
                  )}
                  <div className="mt-1 flex items-center gap-2 text-[10px] text-text-faint">
                    <span>{report.reviewer_name || report.model_key || '审查角色'}</span>
                    {report.audited_at && <span>{formatRelative(report.audited_at)}</span>}
                    {report.round != null && <span>第 {report.round} 轮</span>}
                  </div>
                </button>
              )
            })}
          </div>
        )}
      </Section>
    </div>
  )
}

export function RightPanel() {
  const { rightPanelTab, setRightPanelTab, toggleRightPanel, rightPanelOpen } = useAppState()
  if (!rightPanelOpen) return null
  return (
    <aside className="flex w-[318px] shrink-0 flex-col border-l border-border bg-bg-elev" aria-label="右侧工作台面板" data-testid="right-panel">
      <div className="flex h-[36px] shrink-0 items-center gap-1 border-b border-border px-1.5">
        <div className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto whitespace-nowrap [scrollbar-width:none]" role="tablist" aria-label="右侧面板">
          {TABS.map((tab) => {
            const Icon = tab.icon
            const active = rightPanelTab === tab.key
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={active}
                data-active={active}
                className={clsx(
                  'relative flex h-[30px] shrink-0 items-center gap-1 whitespace-nowrap rounded-[5px] px-1.5 text-[11px] font-medium transition-colors',
                  active ? 'bg-bg-active text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                )}
                onClick={() => setRightPanelTab(tab.key)}
                title={tab.label}
              >
                <Icon size={12} className={active ? 'text-accent-strong' : 'text-text-faint'} />
                <span>{tab.label}</span>
                {active && <span className="absolute bottom-0 left-2 right-2 h-[2px] rounded-t bg-accent" />}
              </button>
            )
          })}
        </div>
        <button type="button" className="btn btn-icon h-6 w-6 shrink-0" onClick={toggleRightPanel} title="收起右侧面板" aria-label="收起右侧面板">
          <PanelRightClose size={13} />
        </button>
      </div>
      <div className="scroll-area min-h-0 flex-1 overflow-y-auto" role="tabpanel">
        {rightPanelTab === 'team' && <TeamTab />}
        {rightPanelTab === 'plan' && <PlanTab />}
        {rightPanelTab === 'changes' && <ChangesTab />}
        {rightPanelTab === 'review' && <ReviewTab />}
      </div>
    </aside>
  )
}
