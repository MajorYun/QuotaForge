import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  Check,
  ChevronRight,
  CircleSlash,
  Clock3,
  FileCode2,
  FileDiff,
  FileText,
  GitMerge,
  Image as ImageIcon,
  ListChecks,
  Pause,
  Pencil,
  Play,
  RotateCcw,
  ShieldAlert,
  Square,
  TerminalSquare,
  X,
} from 'lucide-react'
import { useAppState, type InspectorTab } from '../../lib/store'
import { useTask, useTasks, useTeams } from '../../lib/queries'
import { api, errorMessage } from '../../lib/api'
import {
  ACCOUNT_STATUS_META,
  AUTH_MODE_LABEL,
  REASONING_LABEL,
  TASK_STATUS_META,
} from '../../lib/status'
import {
  artifactKindLabel,
  formatAmount,
  formatBytes,
  formatDateTime,
  formatDuration,
  formatRelative,
  formatTime,
  shortSha,
} from '../../lib/format'
import {
  canApproveTask,
  canCancelTask,
  canPauseTask,
  canRejectTask,
  canResumeTask,
  canRetryTask,
  isEditableTask,
} from '../../lib/taskUtils'
import type { Task, TaskDetail, TaskRun } from '../../lib/types'
import { TaskStatusBadge, ErrorState, EmptyState, InlineLoading, LoadingBlock, Spinner } from '../ui/primitives'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { DiffView } from '../DiffView'
import { TaskEditDialog } from '../dialogs/TaskEditDialog'
import { RoleGlyph } from '../RoleGlyph'

const TABS: Array<{ key: InspectorTab; label: string }> = [
  { key: 'context', label: '上下文' },
  { key: 'runs', label: '运行' },
  { key: 'outputs', label: '产出' },
]

function InfoRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[72px_minmax(0,1fr)] gap-2 py-1.5 text-[12px]">
      <div className="text-text-faint">{label}</div>
      <div className="min-w-0 text-text">{children}</div>
    </div>
  )
}

function CodeList({ items, empty = '未设置' }: { items: string[]; empty?: string }) {
  if (!items.length) return <span className="text-[12px] text-text-faint">{empty}</span>
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((item) => (
        <code key={item} className="inline-code max-w-full truncate text-[11px] text-text-muted">
          {item}
        </code>
      ))}
    </div>
  )
}

function RunCard({ run }: { run: TaskRun }) {
  const [open, setOpen] = useState(false)
  const statusTone =
    run.status === 'succeeded'
      ? 'text-success'
      : run.status === 'running'
        ? 'text-accent-strong'
        : run.status === 'interrupted' || run.status === 'cancelled'
          ? 'text-warn'
          : 'text-danger'
  return (
    <div className="rounded-[6px] border border-border bg-bg">
      <button type="button" className="flex w-full items-center gap-2 px-3 py-2 text-left" onClick={() => setOpen((v) => !v)}>
        <ChevronRight size={12} className={clsx('shrink-0 text-text-faint transition-transform', open && 'rotate-90')} />
        <span className="mono text-[11.5px] text-text-muted">#{run.id}</span>
        <span className="text-[12px] text-text">
          第 {run.attempt} 次 · {run.phase === 'audit' ? '审计' : '执行'}
        </span>
        <span className={clsx('ml-auto text-[11.5px] font-medium', statusTone)}>{run.status}</span>
      </button>
      <div className="flex flex-wrap gap-x-3 gap-y-1 border-t border-border px-3 py-1.5 text-[11px] text-text-faint">
        <span>{formatDateTime(run.started_at)}</span>
        <span>耗时 {formatDuration(run.started_at, run.finished_at)}</span>
        {run.usage?.credits !== undefined && <span className="mono">{formatAmount(run.usage.credits, run.usage.unit || 'credits')}</span>}
        {(run.usage?.tokens_in || run.usage?.tokens_out) && (
          <span className="mono">
            {run.usage.tokens_in ?? 0} in / {run.usage.tokens_out ?? 0} out
          </span>
        )}
      </div>
      {open && (
        <div className="space-y-2 border-t border-border px-3 py-2.5 text-[12px]">
          {run.error && (
            <div className="rounded-[4px] bg-danger-soft px-2 py-1.5 text-danger">
              <span className="mono mr-1.5 text-[11px]">{run.error_code || 'error'}</span>
              {run.error}
            </div>
          )}
          {run.summary && <div className="whitespace-pre-wrap break-words leading-relaxed text-text-muted">{run.summary}</div>}
          {run.tests?.commands && run.tests.commands.length > 0 && (
            <div className="space-y-1">
              <div className="eyebrow">验证命令</div>
              {run.tests.commands.map((cmd, i) => (
                <div key={i} className="rounded-[4px] bg-bg-elev2 px-2 py-1.5">
                  <div className="flex items-center gap-2">
                    <span className={clsx('mono text-[10.5px]', cmd.passed ? 'text-success' : 'text-danger')}>
                      {cmd.passed ? 'PASS' : `EXIT ${cmd.exit_code ?? '?'}`}
                    </span>
                    <code className="min-w-0 flex-1 truncate text-[11px] text-text-muted">{cmd.command}</code>
                  </div>
                  {cmd.output && <pre className="mt-1 max-h-28 overflow-auto whitespace-pre-wrap break-all text-[10.5px] text-text-faint">{cmd.output}</pre>}
                </div>
              ))}
            </div>
          )}
          {run.audit?.summary && (
            <div className="rounded-[4px] bg-bg-elev2 px-2 py-1.5">
              <div className="eyebrow mb-1">审计结论 · {run.audit.verdict}</div>
              <div className="text-text-muted">{run.audit.summary}</div>
            </div>
          )}
          {!run.error && !run.summary && !run.tests?.commands?.length && <div className="text-text-faint">这次运行没有更多可展示的细节。</div>}
        </div>
      )}
    </div>
  )
}

function ContextTab({ task }: { task: TaskDetail }) {
  const { setSelectedTaskId } = useAppState()
  return (
    <div className="space-y-4 p-3.5">
      {task.status_detail && (
        <div className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[12px] leading-relaxed text-text-muted">{task.status_detail}</div>
      )}
      <div className="rounded-[6px] border border-border bg-bg px-2.5 py-1 divide-y divide-border/70">
        <InfoRow label="执行者">
          <div className="flex items-center gap-1.5">
            <RoleGlyph roleKey={task.role_template_key} size={13} />
            <span className="truncate">{task.role_name || '未分配角色'}</span>
          </div>
          <div className="mt-0.5 text-[11px] text-text-faint">{task.role_title || task.role_hint || '—'}</div>
        </InfoRow>
        <InfoRow label="项目">
          <span className="block truncate">{task.project_name || `#${task.project_id}`}</span>
        </InfoRow>
        <InfoRow label="账号 / 模型">
          <div className="truncate text-[12px]">{task.assigned_account_label || '尚未分配'}</div>
          <div className="mono mt-0.5 truncate text-[11px] text-text-faint">{task.assigned_model_key || '等待调度时确定模型'}</div>
        </InfoRow>
        <InfoRow label="前置任务">
          {task.depends_on.length === 0 ? (
            <span className="text-text-faint">无</span>
          ) : (
            <div className="flex flex-wrap gap-1">
              {task.depends_on.map((dep) => (
                <button
                  key={dep}
                  type="button"
                  className="inline-code text-[11px] text-accent-strong hover:border-accent"
                  onClick={() => setSelectedTaskId(dep)}
                >
                  T-{dep}
                </button>
              ))}
            </div>
          )}
        </InfoRow>
        <InfoRow label="重试">
          <span className="mono">
            {task.retry_count} / {task.max_retries}
          </span>
          {task.error_code && <span className="mono ml-2 text-[11px] text-danger">{task.error_code}</span>}
        </InfoRow>
        <InfoRow label="预算上限">
          {task.budget_limit === null || task.budget_limit === undefined ? (
            <span className="text-text-faint">不限制</span>
          ) : (
            <span className="mono">{formatAmount(task.budget_limit, 'credits')}</span>
          )}
        </InfoRow>
        <InfoRow label="隔离分支">
          <span className="mono block truncate text-[11.5px]" title={task.branch || ''}>
            {task.branch || '尚未创建'}
          </span>
          {task.worktree_path && (
            <span className="mono mt-0.5 block truncate text-[10.5px] text-text-faint" title={task.worktree_path}>
              {task.worktree_path}
            </span>
          )}
        </InfoRow>
      </div>

      <section>
        <div className="eyebrow mb-1.5">目标</div>
        <p className="whitespace-pre-wrap break-words text-[12.5px] leading-relaxed text-text">{task.goal || '未填写目标'}</p>
      </section>

      {task.description && (
        <section>
          <div className="eyebrow mb-1.5">描述与约束</div>
          <p className="whitespace-pre-wrap break-words text-[12px] leading-relaxed text-text-muted">{task.description}</p>
        </section>
      )}

      <section>
        <div className="eyebrow mb-1.5">验收标准</div>
        {task.acceptance_criteria.length === 0 ? (
          <p className="text-[12px] text-text-faint">未填写验收标准</p>
        ) : (
          <ul className="space-y-1.5">
            {task.acceptance_criteria.map((item, i) => (
              <li key={i} className="flex gap-2 text-[12px] leading-relaxed text-text-muted">
                <span className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-text-faint" />
                <span className="min-w-0 break-words">{item}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <div className="eyebrow mb-1.5">允许修改的路径</div>
        <CodeList items={task.allowed_paths} empty="未设置，任务将无法通过校验" />
      </section>

      <section>
        <div className="eyebrow mb-1.5">交付物</div>
        <CodeList items={task.deliverables} empty="按角色默认交付物检查" />
      </section>

      <section>
        <div className="eyebrow mb-1.5">验证命令</div>
        <CodeList items={task.verify_commands} empty="没有配置验证命令" />
      </section>

      {task.feedback.length > 0 && (
        <section>
          <div className="eyebrow mb-1.5">返工反馈</div>
          <div className="space-y-1.5">
            {task.feedback.map((item, i) => (
              <div key={i} className="rounded-[6px] border border-border bg-bg px-2.5 py-2 text-[11.5px] leading-relaxed text-text-muted">
                {item}
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

function TestsSummary({ task }: { task: TaskDetail }) {
  const report = task.test_report || {}
  if (!report || Object.keys(report).length === 0) return null
  const passed = report.passed === true
  const failed = report.passed === false
  return (
    <div className="rounded-[6px] border border-border bg-bg px-3 py-2.5">
      <div className="flex items-center gap-2">
        <ListChecks size={13} className={passed ? 'text-success' : failed ? 'text-danger' : 'text-text-faint'} />
        <span className="text-[12px] font-medium text-text">验证结果</span>
        <span className={clsx('ml-auto text-[11.5px] font-medium', passed ? 'text-success' : failed ? 'text-danger' : 'text-text-faint')}>
          {passed ? '全部通过' : failed ? '未通过' : '尚未验证'}
        </span>
      </div>
      {report.commands && report.commands.length > 0 && (
        <div className="mt-2 space-y-1">
          {report.commands.map((cmd, i) => (
            <div key={i} className="rounded-[4px] bg-bg-elev2 px-2 py-1.5">
              <div className="flex items-center gap-2">
                <span className={clsx('mono text-[10.5px] font-semibold', cmd.passed ? 'text-success' : 'text-danger')}>
                  {cmd.passed ? 'PASS' : `EXIT ${cmd.exit_code ?? '?'}`}
                </span>
                <code className="min-w-0 flex-1 truncate text-[11px] text-text-muted" title={cmd.command}>
                  {cmd.command}
                </code>
              </div>
              {cmd.output && (
                <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all text-[10.5px] leading-relaxed text-text-faint">{cmd.output}</pre>
              )}
            </div>
          ))}
        </div>
      )}
      {report.deliverables && (
        <div className="mt-2 text-[11.5px] text-text-muted">
          交付物：{report.deliverables.ok ? '已满足' : `缺少 ${report.deliverables.missing?.join('、') || '未知'}`}
        </div>
      )}
      {!report.verified_real_commands && report.passed && (
        <div className="mt-1 text-[11px] text-text-faint">本次验收未执行真实命令，仅检查了交付物与执行方自检。</div>
      )}
    </div>
  )
}

function RunsTab({ task }: { task: TaskDetail }) {
  const audit = task.audit_report || {}
  return (
    <div className="space-y-4 p-3.5">
      <TestsSummary task={task} />
      {audit.verdict && (
        <div className="rounded-[6px] border border-border bg-bg px-3 py-2.5">
          <div className="flex items-center gap-2">
            <ShieldAlert size={13} className={audit.verdict === 'pass' ? 'text-success' : audit.verdict === 'rework' ? 'text-warn' : 'text-text-faint'} />
            <span className="text-[12px] font-medium text-text">审计结论</span>
            <span className="ml-auto text-[11.5px] text-text-muted">
              {audit.verdict === 'pass' ? '通过' : audit.verdict === 'rework' ? '需要返工' : audit.verdict} · 第 {audit.round ?? 1} 轮
            </span>
          </div>
          {audit.summary && <p className="mt-1.5 text-[12px] leading-relaxed text-text-muted">{audit.summary}</p>}
          {audit.reviewer_name && (
            <div className="mt-1.5 text-[11px] text-text-faint">
              {audit.reviewer_name} · {audit.model_key || '未知模型'} · {audit.audited_at ? formatRelative(audit.audited_at) : '—'}
            </div>
          )}
          {audit.issues && audit.issues.length > 0 && (
            <div className="mt-2 space-y-1.5">
              {audit.issues.map((issue, i) => (
                <div key={i} className="rounded-[4px] bg-bg-elev2 px-2 py-1.5 text-[11.5px]">
                  <span
                    className={clsx(
                      'mono mr-1.5 text-[10.5px] font-semibold uppercase',
                      issue.severity === 'critical' ? 'text-danger' : issue.severity === 'major' ? 'text-warn' : 'text-text-faint',
                    )}
                  >
                    {issue.severity}
                  </span>
                  {issue.file && <code className="mr-1.5 text-[10.5px] text-text-muted">{issue.file}</code>}
                  <span className="text-text-muted">{issue.message}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      <section>
        <div className="mb-1.5 flex items-center justify-between">
          <div className="eyebrow">执行记录</div>
          <span className="text-[11px] text-text-faint">{task.runs.length} 次运行</span>
        </div>
        {task.runs.length === 0 ? (
          <div className="rounded-[6px] border border-dashed border-border px-3 py-4 text-center text-[12px] text-text-faint">
            该任务尚未开始执行，暂无运行记录或事件流。
          </div>
        ) : (
          <div className="space-y-2">
            {task.runs.map((run) => (
              <RunCard key={run.id} run={run} />
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

function fileIcon(kind: string) {
  if (kind === 'art') return <ImageIcon size={13} className="text-violet" />
  if (kind === 'doc') return <FileText size={13} className="text-info" />
  return <FileCode2 size={13} className="text-accent-strong" />
}

function OutputsTab({ task }: { task: TaskDetail }) {
  const navigate = useNavigate()
  return (
    <div className="space-y-4 p-3.5">
      <div
        className={clsx(
          'rounded-[6px] border px-3 py-2.5 text-[12px] leading-relaxed',
          task.merged_at
            ? 'border-[color-mix(in_srgb,var(--success)_30%,transparent)] bg-success-soft text-success'
            : task.status === 'awaiting_approval'
              ? 'border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft text-warn'
              : 'border-border bg-bg text-text-muted',
        )}
      >
        {task.merged_at ? (
          <>
            <div className="font-medium">已合并到基准分支</div>
            <div className="mt-1 text-[11.5px] opacity-90">
              提交 <span className="mono">{shortSha(task.merge_commit)}</span> · {formatDateTime(task.merged_at)}
            </div>
          </>
        ) : task.status === 'awaiting_approval' ? (
          <>
            <div className="font-medium">尚未合并，等待你的批准</div>
            <div className="mt-1 text-[11.5px] opacity-90">成果仅存在于隔离分支 {task.branch || '—'}，批准前不会改动基准分支。</div>
          </>
        ) : (
          <>
            <div className="font-medium">未合并</div>
            <div className="mt-1 text-[11.5px] opacity-90">只有通过测试与审计、并经你批准的任务才会合并到基准分支。</div>
          </>
        )}
      </div>

      <section>
        <div className="mb-1.5 flex items-center justify-between">
          <div className="eyebrow">成果产物</div>
          <span className="text-[11px] text-text-faint">{task.artifacts.length} 项</span>
        </div>
        {task.artifacts.length === 0 ? (
          <div className="rounded-[6px] border border-dashed border-border px-3 py-4 text-center text-[12px] text-text-faint">
            还没有记录到成果文件。任务通过验证后，变更文件会自动登记到这里。
          </div>
        ) : (
          <div className="space-y-1">
            {task.artifacts.map((art) => (
              <button
                key={art.id}
                type="button"
                onClick={() => navigate(`/artifacts?artifact=${art.id}`)}
                className="row-hover flex w-full items-center gap-2 rounded-[5px] border border-transparent px-2 py-1.5 text-left"
              >
                {fileIcon(art.kind)}
                <span className="min-w-0 flex-1">
                  <span className="mono block truncate text-[11.5px] text-text">{art.path}</span>
                  <span className="block text-[10.5px] text-text-faint">
                    {artifactKindLabel(art.kind)} · v{art.version} · {formatBytes(art.size)}
                  </span>
                </span>
                <ArrowUpRight size={12} className="shrink-0 text-text-faint" />
              </button>
            ))}
          </div>
        )}
      </section>

      {task.summary && (
        <section>
          <div className="eyebrow mb-1.5">执行摘要</div>
          <p className="whitespace-pre-wrap break-words rounded-[6px] border border-border bg-bg px-3 py-2 text-[12px] leading-relaxed text-text-muted">
            {task.summary}
          </p>
        </section>
      )}
    </div>
  )
}

function ActionButton({
  children,
  onClick,
  variant = 'default',
  loading,
  disabled,
  title,
}: {
  children: React.ReactNode
  onClick: () => void
  variant?: 'default' | 'primary' | 'ghost' | 'danger'
  loading?: boolean
  disabled?: boolean
  title?: string
}) {
  return (
    <button
      type="button"
      title={title}
      disabled={disabled || loading}
      onClick={onClick}
      className={clsx(
        'btn btn-sm flex-1 px-2',
        variant === 'primary' && 'btn-primary',
        variant === 'ghost' && 'btn-ghost',
        variant === 'danger' && 'btn-danger',
      )}
    >
      {loading ? <Spinner size={12} /> : children}
    </button>
  )
}

function EmptyInspector() {
  const { setSelectedTaskId, setInspectorTab } = useAppState()
  const { data: tasks = [], isLoading } = useTasks()
  const candidates = useMemo(
    () =>
      tasks
        .filter((t) => ['running', 'auditing', 'awaiting_approval', 'blocked', 'quota_exceeded', 'pending', 'rework', 'paused'].includes(t.status))
        .sort((a, b) => {
          const order = (s: string) => (['awaiting_approval'].includes(s) ? 0 : ['running', 'auditing'].includes(s) ? 1 : 2)
          return order(a.status) - order(b.status)
        })
        .slice(0, 12),
    [tasks],
  )
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="border-b border-border px-4 py-3.5">
        <div className="text-[12.5px] font-medium text-text">尚未选择任务</div>
        <p className="mt-1 text-[11.5px] leading-relaxed text-text-muted">
          选择任意任务后，这里会显示它的目标、执行记录、成果与审批入口。右侧检查器会跟随整个工作台的选择。
        </p>
      </div>
      {isLoading ? (
        <LoadingBlock rows={3} />
      ) : candidates.length === 0 ? (
        <EmptyState
          icon={<Activity size={17} />}
          title="没有进行中的任务"
          description="创建任务或确认一份任务计划后，活动的任务会出现在这里。"
        />
      ) : (
        <div className="p-2">
          <div className="eyebrow px-2 py-1.5">活动任务</div>
          {candidates.map((task) => (
            <button
              key={task.id}
              type="button"
              onClick={() => {
                setSelectedTaskId(task.id)
                setInspectorTab('context')
              }}
              className="row-hover flex w-full items-start gap-2 rounded-[6px] px-2 py-2 text-left"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="mono text-[10.5px] text-text-faint">T-{task.id}</span>
                  <span className="truncate text-[12px] text-text">{task.title}</span>
                </div>
                <div className="mt-1 flex items-center gap-2">
                  <TaskStatusBadge status={task.status} />
                  <span className="truncate text-[10.5px] text-text-faint">{task.role_name || task.role_hint}</span>
                </div>
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export function Inspector() {
  const {
    inspectorOpen,
    inspectorTab,
    setInspectorTab,
    selectedTaskId,
    setSelectedTaskId,
    setInspectorOpen,
    toast,
    setSelectedProjectId,
  } = useAppState()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const taskQuery = useTask(selectedTaskId)
  const { data: teams = [] } = useTeams()
  const { data: allTasks = [] } = useTasks()

  const [busy, setBusy] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [editOpen, setEditOpen] = useState(false)
  const [approveOpen, setApproveOpen] = useState(false)
  const [rejectOpen, setRejectOpen] = useState(false)
  const [rejectNote, setRejectNote] = useState('')
  const [rejectError, setRejectError] = useState<string | null>(null)
  const [approveError, setApproveError] = useState<string | null>(null)
  const [diffOpen, setDiffOpen] = useState(false)
  const [diff, setDiff] = useState<string | null>(null)
  const [diffLoading, setDiffLoading] = useState(false)
  const [diffError, setDiffError] = useState<string | null>(null)

  const task = taskQuery.data

  useEffect(() => {
    setActionError(null)
    setApproveOpen(false)
    setRejectOpen(false)
    setDiffOpen(false)
  }, [selectedTaskId])

  const invalidate = (id: number) => {
    void queryClient.invalidateQueries({ queryKey: ['task', id] })
    void queryClient.invalidateQueries({ queryKey: ['tasks'] })
    void queryClient.invalidateQueries({ queryKey: ['project-tasks'] })
    void queryClient.invalidateQueries({ queryKey: ['projects'] })
    void queryClient.invalidateQueries({ queryKey: ['project'] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    void queryClient.invalidateQueries({ queryKey: ['artifacts'] })
    void queryClient.invalidateQueries({ queryKey: ['plans'] })
  }

  const runAction = async (action: 'pause' | 'resume' | 'cancel' | 'retry') => {
    if (!task) return
    setActionError(null)
    setBusy(action)
    try {
      await api.taskAction(task.id, action)
      const labels: Record<string, string> = { pause: '已请求暂停', resume: '已恢复到调度队列', cancel: '任务已取消', retry: '已重新加入返工队列' }
      toast('success', labels[action], `T-${task.id} ${task.title}`)
      invalidate(task.id)
    } catch (err) {
      const message = errorMessage(err)
      setActionError(message)
      toast('error', '操作未完成', message)
    } finally {
      setBusy(null)
    }
  }

  const openDiff = async () => {
    if (!task) return
    setDiffOpen(true)
    if (diff !== null) return
    setDiffLoading(true)
    setDiffError(null)
    try {
      const data = await api.taskDiff(task.id)
      setDiff(data.diff || '')
    } catch (err) {
      setDiffError(errorMessage(err))
    } finally {
      setDiffLoading(false)
    }
  }

  const submitApprove = async () => {
    if (!task) return
    setApproveError(null)
    setBusy('approve')
    try {
      await api.taskAction(task.id, task.status === 'awaiting_approval' ? 'approve' : 'merge', { note: '用户在桌面端批准合并' })
      toast('success', '已批准并合并', `T-${task.id} 已合并到基准分支，未推送到远程`)
      setApproveOpen(false)
      invalidate(task.id)
    } catch (err) {
      setApproveError(errorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  const submitReject = async () => {
    if (!task) return
    if (!rejectNote.trim()) {
      setRejectError('请填写驳回原因，执行角色会在返工时看到这条反馈。')
      return
    }
    setRejectError(null)
    setBusy('reject')
    try {
      await api.taskAction(task.id, 'reject', { note: rejectNote.trim() })
      toast('success', '已驳回并退回返工', `T-${task.id} 已携带反馈重新排队`)
      setRejectOpen(false)
      setRejectNote('')
      invalidate(task.id)
    } catch (err) {
      setRejectError(errorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  const teamsForTask = useMemo(() => {
    if (!task) return []
    const team = teams.find((t) => t.id === task.team_id) ?? teams[0]
    return team?.roles ?? []
  }, [teams, task])

  const editFocusTask: Task | null = task ?? null

  return (
    <aside
      className={clsx(
        'z-20 flex h-full w-[336px] shrink-0 flex-col border-l border-border bg-bg-elev max-[1180px]:absolute max-[1180px]:bottom-0 max-[1180px]:right-0 max-[1180px]:top-0 max-[1180px]:shadow-inspector',
        !inspectorOpen && 'hidden',
      )}
      aria-label="右侧检查器"
      data-testid="inspector"
    >
      <div className="flex h-[42px] shrink-0 items-center justify-between border-b border-border pl-3.5 pr-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-[12.5px] font-semibold text-text">检查器</span>
          {task && <span className="mono rounded-[4px] bg-bg-elev2 px-1.5 py-0.5 text-[10.5px] text-text-muted">T-{task.id}</span>}
        </div>
        <button type="button" className="btn btn-icon" onClick={() => setInspectorOpen(false)} aria-label="收起检查器" title="收起检查器">
          <X size={14} />
        </button>
      </div>

      {task && (
        <div className="border-b border-border px-3.5 pb-3 pt-3">
          <div className="flex items-start justify-between gap-2">
            <h3 className="text-[13px] font-semibold leading-snug tracking-[-0.01em] text-text">{task.title}</h3>
            <TaskStatusBadge status={task.status} className="mt-0.5 shrink-0" />
          </div>
          <div className="mt-1.5 flex items-center gap-2 text-[11.5px] text-text-faint">
            <span className="truncate">{task.project_name || `项目 #${task.project_id}`}</span>
            <span>·</span>
            <span className="truncate">{task.role_name || '未分配角色'}</span>
          </div>
          {TASK_STATUS_META[task.status] && (
            <p className="mt-2 text-[11.5px] leading-relaxed text-text-muted">{task.status_detail || TASK_STATUS_META[task.status].hint}</p>
          )}
        </div>
      )}

      {task && (
        <div className="flex shrink-0 items-center gap-0.5 border-b border-border px-2" role="tablist" aria-label="检查器视图">
          {TABS.map((tab) => (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={inspectorTab === tab.key}
              data-active={inspectorTab === tab.key}
              className="tab h-8 px-2.5 text-[12px]"
              onClick={() => setInspectorTab(tab.key)}
            >
              {tab.label}
              {tab.key === 'outputs' && task.artifacts.length > 0 && (
                <span className="mono text-[10px] text-text-faint">{task.artifacts.length}</span>
              )}
            </button>
          ))}
          <button
            type="button"
            className="ml-auto mr-1 flex h-7 items-center gap-1 rounded-[5px] px-2 text-[11.5px] text-text-muted transition-colors hover:bg-bg-hover hover:text-text"
            onClick={() => {
              setSelectedProjectId(task.project_id)
              navigate('/collab')
            }}
            title="在实时协作台中打开此任务"
          >
            协作台
            <ArrowUpRight size={12} />
          </button>
        </div>
      )}

      {!selectedTaskId ? (
        <EmptyInspector />
      ) : taskQuery.isLoading ? (
        <LoadingBlock label="正在读取任务详情…" rows={5} />
      ) : taskQuery.isError || !task ? (
        <div className="p-3.5">
          <ErrorState
            title="无法读取任务"
            message={errorMessage(taskQuery.error)}
            onRetry={() => void taskQuery.refetch()}
            compact
          />
        </div>
      ) : (
        <>
          <div className="flex-1 overflow-y-auto">
            {actionError && (
              <div className="px-3.5 pt-3">
                <ErrorState compact title="操作失败" message={actionError} />
              </div>
            )}
            {inspectorTab === 'context' && <ContextTab task={task} />}
            {inspectorTab === 'runs' && <RunsTab task={task} />}
            {inspectorTab === 'outputs' && <OutputsTab task={task} />}
          </div>

          <div className="shrink-0 space-y-2 border-t border-border bg-bg-elev px-3 py-2.5">
            {task.status === 'awaiting_approval' && (
              <div className="flex gap-2">
                <ActionButton variant="primary" onClick={() => { setApproveError(null); setApproveOpen(true) }}>
                  <Check size={13} />
                  批准合并
                </ActionButton>
                <ActionButton variant="danger" onClick={() => { setRejectNote(''); setRejectError(null); setRejectOpen(true) }}>
                  <CircleSlash size={13} />
                  驳回返工
                </ActionButton>
              </div>
            )}

            <div className="flex flex-wrap gap-1.5">
              {canPauseTask(task, task.active) && (
                <ActionButton onClick={() => void runAction('pause')} loading={busy === 'pause'} title="暂停任务并保留工作区">
                  <Pause size={12} />
                  暂停
                </ActionButton>
              )}
              {canResumeTask(task) && (
                <ActionButton variant="primary" onClick={() => void runAction('resume')} loading={busy === 'resume'} title="恢复任务到调度队列">
                  <Play size={12} />
                  恢复
                </ActionButton>
              )}
              {canRetryTask(task) && task.error_code !== 'merge_conflict' && (
                <ActionButton variant="primary" onClick={() => void runAction('retry')} loading={busy === 'retry'} title="重试失败任务">
                  <RotateCcw size={12} />
                  重试
                </ActionButton>
              )}
              {task.error_code === 'merge_conflict' && (
                <ActionButton variant="primary" onClick={() => { setApproveError(null); setApproveOpen(true) }}>
                  <GitMerge size={12} />
                  重试合并
                </ActionButton>
              )}
              {canCancelTask(task) && (
                <ActionButton onClick={() => void runAction('cancel')} loading={busy === 'cancel'} title="取消任务并清理隔离工作区">
                  <Square size={11} />
                  取消
                </ActionButton>
              )}
              {isEditableTask(task.status) && (
                <ActionButton onClick={() => setEditOpen(true)} title="修改任务定义或重新分配执行角色">
                  <Pencil size={12} />
                  修改
                </ActionButton>
              )}
              <ActionButton onClick={() => void openDiff()} title="查看任务 diff">
                <FileDiff size={12} />
                差异
              </ActionButton>
            </div>
            {task.status === 'awaiting_approval' && (
              <p className="flex items-start gap-1.5 text-[11px] leading-relaxed text-text-faint">
                <AlertTriangle size={12} className="mt-0.5 shrink-0 text-warn" />
                批准会将隔离分支合并到基准分支，且不会自动推送远程。请先查看「差异」与「运行」结果。
              </p>
            )}
            {!['awaiting_approval'].includes(task.status) && (
              <div className="flex items-center gap-1.5 text-[10.5px] text-text-faint">
                <Clock3 size={11} />
                更新于 {formatRelative(task.updated_at)}
                {task.active && <span className="ml-auto flex items-center gap-1 text-accent-strong"><Spinner size={10} /> 实时执行中</span>}
              </div>
            )}
          </div>
        </>
      )}

      <TaskEditDialog
        open={editOpen}
        onClose={() => setEditOpen(false)}
        projectId={task?.project_id ?? null}
        task={editFocusTask}
        roles={teamsForTask}
        allTasks={allTasks.filter((t) => t.project_id === task?.project_id)}
      />

      <Modal
        open={approveOpen}
        onClose={() => (busy === 'approve' ? undefined : setApproveOpen(false))}
        title={task?.error_code === 'merge_conflict' ? '重试合并' : '批准并合并成果'}
        description="请确认差异与验证结果已检查完毕。此操作会更新本地仓库的基准分支，不会推送到远程。"
        className="max-w-[480px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setApproveOpen(false)} disabled={busy === 'approve'}>
              取消
            </button>
            <button type="button" className="btn btn-primary" onClick={() => void submitApprove()} disabled={busy === 'approve'}>
              {busy === 'approve' ? '合并中…' : task?.error_code === 'merge_conflict' ? '重试合并' : '批准并合并'}
            </button>
          </>
        }
      >
        {approveError && <ErrorState compact title="合并未完成" message={approveError} />}
        {task && (
          <div className="mt-1 space-y-2 rounded-[6px] border border-border bg-bg px-3 py-2.5 text-[12px]">
            <div className="flex justify-between gap-3">
              <span className="text-text-faint">任务</span>
              <span className="min-w-0 truncate text-right text-text">T-{task.id} · {task.title}</span>
            </div>
            <div className="flex justify-between gap-3">
              <span className="text-text-faint">来源分支</span>
              <code className="mono truncate text-[11px] text-text-muted">{task.branch || '—'}</code>
            </div>
            <div className="flex justify-between gap-3">
              <span className="text-text-faint">所属项目</span>
              <span className="min-w-0 truncate text-right text-text">{task.project_name || `项目 #${task.project_id}`}</span>
            </div>
            <div className="flex justify-between gap-3">
              <span className="text-text-faint">合并提交</span>
              <span className="text-text-muted">批准后由引擎生成，仅在本地</span>
            </div>
          </div>
        )}
        {approveError && (
          <p className="mt-3 text-[11.5px] leading-relaxed text-text-faint">
            若提示合并冲突，隔离工作区与分支会被保留。解决冲突后，可在检查器中再次点击「重试合并」。
          </p>
        )}
      </Modal>

      <Modal
        open={rejectOpen}
        onClose={() => (busy === 'reject' ? undefined : setRejectOpen(false))}
        title="驳回并退回返工"
        description="执行角色会带着这条反馈重新执行。如果重试次数已用尽，任务会被取消。"
        className="max-w-[480px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setRejectOpen(false)} disabled={busy === 'reject'}>
              取消
            </button>
            <button type="button" className="btn btn-danger" onClick={() => void submitReject()} disabled={busy === 'reject'}>
              {busy === 'reject' ? '提交中…' : '确认驳回'}
            </button>
          </>
        }
      >
        {rejectError && <div className="mb-3"><ErrorState compact title="无法驳回" message={rejectError} /></div>}
        <label className="label" htmlFor="reject-note">
          驳回原因 <span className="text-danger">*</span>
        </label>
        <textarea
          id="reject-note"
          className="textarea"
          rows={4}
          value={rejectNote}
          onChange={(e) => setRejectNote(e.target.value)}
          placeholder="例如：缺少边界条件测试，请补充后重新提交。"
          autoFocus
        />
        <p className="hint">反馈会写入任务的返工上下文，并在下一次执行时发送给执行角色。</p>
      </Modal>

      <Modal
        open={diffOpen}
        onClose={() => setDiffOpen(false)}
        title={`任务差异${task ? ` · T-${task.id}` : ''}`}
        description={task?.branch ? `分支 ${task.branch} 相对基准提交的变更` : '任务隔离分支的变更'}
        className="max-w-[920px]"
      >
        {diffLoading ? (
          <InlineLoading label="正在读取 diff…" />
        ) : diffError ? (
          <ErrorState compact title="无法读取差异" message={diffError} />
        ) : (
          <DiffView diff={diff || ''} className="max-h-[62vh]" />
        )}
      </Modal>
    </aside>
  )
}
