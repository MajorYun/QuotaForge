import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  CircleDot,
  PackageCheck,
  RefreshCw,
  Rocket,
  ShieldCheck,
  XCircle,
} from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../lib/api'
import { useAppState } from '../lib/store'
import { useProjectArtifacts, useProjectTasks, useProjects, useTasks } from '../lib/queries'
import { TASK_STATUS_META } from '../lib/status'
import { formatDateTime, formatRelative } from '../lib/format'
import type { Task } from '../lib/types'
import { Badge, EmptyState, ErrorState, LoadingBlock, TaskStatusBadge } from '../components/ui/primitives'

function deliverableProgress(task: Task): { expected: number; missing: number; ok: boolean | null } {
  const d = task.test_report?.deliverables
  if (!d) return { expected: 0, missing: 0, ok: null }
  return { expected: d.expected?.length ?? 0, missing: d.missing?.length ?? 0, ok: d.ok ?? null }
}

export function DeliveryPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { toast, selectedProjectId, setSelectedProjectId, setSelectedTaskId } = useAppState()
  const { data: projects = [], isLoading: projectsLoading } = useProjects()
  const { data: tasks = [], isLoading: tasksLoading, isError, error, refetch, isFetching } = useTasks()
  const projectId = selectedProjectId

  // If no project is selected default to the first with deliverable-ready tasks.
  const effectiveProjectId = projectId ?? projects.find((p) => p.counts?.tasks_total)?.id ?? projects[0]?.id ?? null
  const { data: projectTasks = [] } = useProjectTasks(effectiveProjectId)
  const { data: artifacts = [] } = useProjectArtifacts(effectiveProjectId)
  const [pendingAction, setPendingAction] = useState<{ taskId: number; action: 'approve' | 'reject' | 'merge' } | null>(null)

  const deliverableTasks = useMemo(
    () =>
      projectTasks
        .filter((t) => t.status === 'awaiting_approval' || t.status === 'done' || t.status === 'failed' || t.status === 'cancelled' || t.merged_at || t.test_report?.passed !== undefined || t.deliverables?.length > 0)
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at)),
    [projectTasks],
  )
  const approved = deliverableTasks.filter((t) => t.status === 'done' || t.status === 'awaiting_approval')
  const doneCount = deliverableTasks.filter((t) => t.status === 'done' || t.merged_at).length
  const pendingApproval = deliverableTasks.filter((t) => t.status === 'awaiting_approval')
  const mergedCount = deliverableTasks.filter((t) => t.merged_at).length

  const runAction = async (task: Task, action: 'approve' | 'reject' | 'merge') => {
    setPendingAction({ taskId: task.id, action })
    try {
      await api.taskAction(task.id, action)
      const labels = { approve: '已批准任务', reject: '已驳回任务（需要返工）', merge: '已合并分支' }
      toast('success', labels[action], `T-${task.id} · ${task.title}`)
      void queryClient.invalidateQueries({ queryKey: ['project-tasks', task.project_id] })
      void queryClient.invalidateQueries({ queryKey: ['tasks'] })
      void queryClient.invalidateQueries({ queryKey: ['task', task.id] })
    } catch (err) {
      toast('error', '操作未完成', errorMessage(err))
    } finally {
      setPendingAction(null)
    }
  }

  if (projectsLoading || tasksLoading) return <LoadingBlock label="正在读取交付状态…" rows={5} />
  if (isError) return <ErrorState title="无法读取交付数据" message={errorMessage(error)} onRetry={() => void refetch()} />

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 border-b border-border px-5 pb-3 pt-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-[18px] font-semibold tracking-[-0.02em] text-text">
              <PackageCheck size={18} className="text-accent-strong" />
              交付中心
            </h1>
            <p className="mt-1 max-w-[820px] text-[12px] leading-relaxed text-text-muted">
              汇总待审批、已通过、已合并与交付物验证结果。审批、驳回、合并调用后端真实任务动作接口；没有后端支持的交付动作不会被伪造。
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <select
              className="select h-7 w-[200px] text-[12px]"
              value={effectiveProjectId ?? ''}
              onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : null)}
              aria-label="选择项目"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <button type="button" className="btn btn-sm" onClick={() => void refetch()} title="刷新交付状态">
              <RefreshCw size={12} className={isFetching ? 'animate-spin' : ''} />
              刷新
            </button>
          </div>
        </div>
      </div>

      <div className="scroll-area min-h-0 flex-1 overflow-y-auto px-5 py-4">
        {projects.length === 0 ? (
          <EmptyState
            icon={<Rocket size={20} />}
            title="还没有本地项目"
            description="先在项目管理中添加本地项目并生成任务，任务完成后会进入交付中心。"
            action={
              <button type="button" className="btn btn-primary btn-sm" onClick={() => navigate('/projects')}>
                前往项目管理
              </button>
            }
          />
        ) : projectTasks.length === 0 ? (
          <EmptyState
            icon={<Rocket size={20} />}
            title="这个项目还没有任务"
            description="在 Agent 工作台或项目管理中创建任务，产生成果后可在此审批与交付。"
            action={
              <button type="button" className="btn btn-primary btn-sm" onClick={() => navigate('/workbench')}>
                前往 Agent 工作台
              </button>
            }
          />
        ) : (
          <div className="space-y-4">
            {/* summary tiles */}
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <Tile label="已交付任务" value={String(doneCount)} icon={CheckCircle2} tone="success" hint="状态为已完成或已合并" />
              <Tile label="待审批" value={String(pendingApproval.length)} icon={CircleDot} tone="warn" hint="任务已完成执行，等待人工审批" />
              <Tile label="待合并" value={String(deliverableTasks.filter((t) => t.status === 'done' && !t.merged_at).length)} icon={Rocket} tone="accent" hint="已批准但尚未合并到基准分支" />
              <Tile label="成果文件" value={String(artifacts.length)} icon={PackageCheck} tone="neutral" hint="当前项目的项目成果" />
            </div>

            {/* pending approvals */}
            {pendingApproval.length > 0 && (
              <section>
                <h2 className="mb-2 text-[12px] font-semibold uppercase tracking-[0.08em] text-text-faint">待你审批</h2>
                <div className="space-y-2">
                  {pendingApproval.map((t) => (
                    <ApprovalCard key={t.id} task={t} busy={pendingAction?.taskId === t.id ? pendingAction.action : null} onAction={(action) => void runAction(t, action)} onOpen={() => { setSelectedTaskId(t.id); navigate('/workbench') }} onReview={() => { setSelectedTaskId(t.id); setSelectedProjectId(t.project_id); navigate('/workbench') }} />
                  ))}
                </div>
              </section>
            )}

            {/* all deliverable tasks */}
            <section>
              <h2 className="mb-2 text-[12px] font-semibold uppercase tracking-[0.08em] text-text-faint">交付记录</h2>
              {deliverableTasks.length === 0 ? (
                <EmptyState icon={<PackageCheck size={18} />} title="还没有交付记录" description="任务完成执行后，其验证命令结果、交付物完整性与合并状态会出现在这里。" className="!py-8" />
              ) : (
                <div className="overflow-hidden rounded-[9px] border border-border bg-bg-elev">
                  <table className="qf-table">
                    <thead>
                      <tr>
                        <th className="w-[70px]">编号</th>
                        <th>任务</th>
                        <th className="w-[110px]">状态</th>
                        <th className="w-[150px]">验证</th>
                        <th className="w-[150px]">交付物</th>
                        <th className="w-[90px]">合并</th>
                        <th className="w-[100px]">更新时间</th>
                        <th className="w-[60px]" />
                      </tr>
                    </thead>
                    <tbody>
                      {deliverableTasks.map((t) => {
                        const dv = deliverableProgress(t)
                        const passed = t.test_report?.passed
                        return (
                          <tr key={t.id} className="cursor-pointer" onClick={() => { setSelectedTaskId(t.id); navigate('/workbench') }}>
                            <td className="mono text-text-faint">T-{t.id}</td>
                            <td>
                              <div className="truncate text-[12.5px] font-medium text-text">{t.title}</div>
                              <div className="truncate text-[11px] text-text-faint">{t.role_name || t.role_hint || '未分配'}{t.branch ? ` · ${t.branch}` : ''}</div>
                            </td>
                            <td><TaskStatusBadge status={t.status} /></td>
                            <td>
                              {passed === true ? (
                                <span className="flex items-center gap-1 text-[11.5px] text-success"><CheckCircle2 size={12} />{t.test_report?.verification_kind === 'diff_check' ? '差异检查通过，未跑功能测试' : t.test_report?.verified_real_commands ? '命令通过' : '交付检查通过，未跑命令'}</span>
                              ) : passed === false ? (
                                <span className="flex items-center gap-1 text-[11.5px] text-danger"><XCircle size={12} />验证未通过</span>
                              ) : (
                                <span className="text-[11.5px] text-text-faint">未验证</span>
                              )}
                              {t.test_report?.verified_real_commands && <span className="ml-1 text-[10px] text-text-faint">真实回执</span>}
                            </td>
                            <td>
                              {dv.ok === true ? (
                                <span className="flex items-center gap-1 text-[11.5px] text-success"><CheckCircle2 size={12} />完整 {dv.expected}/{dv.expected}</span>
                              ) : dv.ok === false ? (
                                <span className="flex items-center gap-1 text-[11.5px] text-warn" title={(t.test_report?.deliverables?.missing || []).join('\n')}><AlertTriangle size={12} />缺少 {dv.missing}</span>
                              ) : (
                                <span className="text-[11.5px] text-text-faint">—</span>
                              )}
                            </td>
                            <td>
                              {t.merged_at ? (
                                <span className="badge badge-success">已合并</span>
                              ) : t.status === 'done' ? (
                                <span className="badge badge-warn">待合并</span>
                              ) : (
                                <span className="text-[11px] text-text-faint">—</span>
                              )}
                            </td>
                            <td className="text-[11px] text-text-faint">{formatRelative(t.updated_at)}</td>
                            <td>
                              <span className="flex items-center justify-end text-text-faint">
                                <ChevronRight size={13} />
                              </span>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-[8px] border border-dashed border-border px-3 py-2 text-[11px] text-text-faint">
              <ShieldCheck size={12} />
              <span>交付动作仅包含后端真实支持的能力：审批（approve）、驳回（reject）、合并（merge）。打包发布、签名、通知等动作需要后端接口，前端不做伪造。</span>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

function Tile({ label, value, icon: Icon, tone, hint }: { label: string; value: string; icon: typeof CheckCircle2; tone: 'success' | 'warn' | 'accent' | 'neutral'; hint: string }) {
  const toneCls = tone === 'success' ? 'text-success' : tone === 'warn' ? 'text-warn' : tone === 'accent' ? 'text-accent-strong' : 'text-text-muted'
  return (
    <div className="rounded-[8px] border border-border bg-bg-elev px-3.5 py-3">
      <div className={clsx('flex items-center gap-1.5 text-[11px]', toneCls)}>
        <Icon size={12} />
        {label}
      </div>
      <div className="mono mt-1.5 text-[20px] font-semibold text-text">{value}</div>
      <div className="mt-0.5 text-[10.5px] text-text-faint">{hint}</div>
    </div>
  )
}

function ApprovalCard({
  task,
  busy,
  onAction,
  onOpen,
  onReview,
}: {
  task: Task
  busy: 'approve' | 'reject' | 'merge' | null
  onAction: (action: 'approve' | 'reject' | 'merge') => void
  onOpen: () => void
  onReview: () => void
}) {
  const report = task.test_report
  const audit = task.audit_report
  const dv = deliverableProgress(task)
  const meta = TASK_STATUS_META[task.status]
  return (
    <div className="rounded-[9px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-bg-elev p-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="warn">待审批</Badge>
        <span className="mono text-[11px] text-text-faint">T-{task.id}</span>
        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-text">{task.title}</span>
        <span className="text-[11px] text-text-faint">{meta?.label ?? task.status}</span>
      </div>
      {task.summary && <p className="mt-2 line-clamp-2 text-[12px] leading-relaxed text-text-muted">{task.summary}</p>}
      <div className="mt-2.5 grid gap-2 sm:grid-cols-3">
        <div className="rounded-[6px] border border-border bg-bg px-2.5 py-2">
          <div className="text-[10.5px] text-text-faint">验证结果</div>
          <div className={clsx('mt-0.5 text-[12px]', report?.passed === true ? 'text-success' : report?.passed === false ? 'text-danger' : 'text-text-muted')}>
            {report?.passed === true ? (report.verification_kind === 'diff_check' ? '差异检查通过，未跑功能测试' : report.verified_real_commands ? '命令通过' : '交付检查通过，未跑命令') : report?.passed === false ? '存在失败' : '尚未验证'}
            {report?.verified_real_commands && <span className="ml-1 text-[10px] text-text-faint">· 真实命令回执</span>}
          </div>
        </div>
        <div className="rounded-[6px] border border-border bg-bg px-2.5 py-2">
          <div className="text-[10.5px] text-text-faint">交付物</div>
          <div className={clsx('mt-0.5 text-[12px]', dv.ok === true ? 'text-success' : dv.ok === false ? 'text-warn' : 'text-text-muted')}>
            {dv.ok === true ? `完整（${dv.expected} 项）` : dv.ok === false ? `缺少 ${dv.missing} 项` : '未检查'}
          </div>
        </div>
        <div className="rounded-[6px] border border-border bg-bg px-2.5 py-2">
          <div className="text-[10.5px] text-text-faint">审查结论</div>
          <div className="mt-0.5 truncate text-[12px] text-text-muted" title={audit?.summary ?? ''}>
            {audit?.verdict || '无审查报告'} {audit?.issues?.length ? `· ${audit.issues.length} 个问题` : ''}
          </div>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button type="button" className="btn btn-primary btn-sm" disabled={busy !== null} onClick={() => onAction('approve')}>
          {busy === 'approve' ? '提交中…' : '批准'}
        </button>
        <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => onAction('reject')}>
          {busy === 'reject' ? '提交中…' : '驳回返工'}
        </button>
        {task.status === 'done' && !task.merged_at && (
          <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => onAction('merge')}>
            {busy === 'merge' ? '合并中…' : '合并分支'}
          </button>
        )}
        <button type="button" className="btn btn-ghost btn-sm" onClick={onReview}>
          查看审查与变更
        </button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={onOpen}>
          打开对话
        </button>
        <span className="ml-auto text-[10.5px] text-text-faint">更新于 {formatDateTime(task.updated_at)}</span>
      </div>
    </div>
  )
}
