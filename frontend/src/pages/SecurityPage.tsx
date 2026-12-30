import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import clsx from 'clsx'
import {
  AlertTriangle,
  CheckCircle2,
  Fingerprint,
  Info,
  KeyRound,
  ListChecks,
  Plus,
  RefreshCw,
  Server,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  Siren,
  UserCheck,
  Wrench,
  X,
} from 'lucide-react'
import { api, errorMessage } from '../lib/api'
import { useAppState } from '../lib/store'
import { useSecurityApprovals, useSecurityOverview, useSecuritySources } from '../lib/queries'
import { REVIEW_STATE_META, reviewStateLabel } from '../lib/capabilityUtils'
import { ReviewStateBadge, StateBadge } from '../components/capability/common'
import { SourceTable, SourceAlertList, type SourceAction } from '../components/security/SourceTable'
import { SourceForm, emptySourceForm, toSourcePayload, type SourceFormValues } from '../components/security/SourceForm'
import { AuditLog } from '../components/security/AuditLog'
import { SourceHistoryDialog } from '../components/security/SourceHistoryDialog'
import { SourceFilesDialog } from '../components/security/SourceFilesDialog'
import { ApprovalDialog } from '../components/security/ApprovalDialog'
import { ConfirmDialog, Modal } from '../components/ui/Modal'
import { ErrorState, LoadingBlock } from '../components/ui/primitives'
import type { SecurityApproval, SecurityApprovalCreate, TrustedSource } from '../lib/types'

const REVIEW_ORDER = ['trusted_builtin', 'reviewed', 'pending', 'risk', 'unknown', 'disabled']

export function SecurityPage() {
  const { toast, selectedTaskId } = useAppState()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const overviewQuery = useSecurityOverview()
  const sourcesQuery = useSecuritySources()
  const pendingApprovalsQuery = useSecurityApprovals({ state: 'pending', limit: 50 })
  const overview = overviewQuery.data
  const sources = sourcesQuery.data?.sources ?? overview?.sources ?? []
  const pendingApprovals = pendingApprovalsQuery.data?.approvals ?? overview?.pending_approvals ?? []
  const approvalActions = pendingApprovalsQuery.data?.actions ?? []

  const [createOpen, setCreateOpen] = useState(false)
  const [form, setForm] = useState<SourceFormValues>(emptySourceForm)
  const [formError, setFormError] = useState('')
  const [confirm, setConfirm] = useState<{ source: TrustedSource; action: 'disable' | 'revoke' | 'quarantine' } | null>(null)
  const [approvalOpen, setApprovalOpen] = useState(false)
  const [decision, setDecision] = useState<{ approval: SecurityApproval; approved: boolean } | null>(null)
  const [versionsSource, setVersionsSource] = useState<TrustedSource | null>(null)
  const [filesSource, setFilesSource] = useState<TrustedSource | null>(null)

  const invalidateSecurity = () => {
    void queryClient.invalidateQueries({ queryKey: ['security-overview'] })
    void queryClient.invalidateQueries({ queryKey: ['security-sources'] })
    void queryClient.invalidateQueries({ queryKey: ['security-events'] })
    void queryClient.invalidateQueries({ queryKey: ['security-approvals'] })
  }

  const createMutation = useMutation({
    mutationFn: () => api.createSecuritySource(toSourcePayload(form)),
    onSuccess: (created) => {
      setCreateOpen(false)
      setForm(emptySourceForm())
      setFormError('')
      toast('success', '来源已登记', `${created.name} 处于「${reviewStateLabel(created.review_state)}」，审核通过前不可启用`)
      invalidateSecurity()
    },
    onError: (err) => {
      const msg = errorMessage(err)
      setFormError(msg)
      toast('error', '登记来源失败', msg)
    },
  })

  const approveMutation = useMutation({
    mutationFn: (id: number) => api.approveSecuritySource(id),
    onSuccess: (updated) => {
      toast('success', '已审核通过', `${updated.name} → ${reviewStateLabel(updated.review_state)}`)
      invalidateSecurity()
    },
    onError: (err) => toast('error', '审核失败', errorMessage(err)),
  })

  const patchMutation = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: Record<string, unknown> }) => api.updateSecuritySource(id, payload),
    onSuccess: (updated) => {
      toast('success', '来源已更新', updated.name)
      invalidateSecurity()
    },
    onError: (err) => toast('error', '更新来源失败', errorMessage(err)),
  })

  const disableMutation = useMutation({
    mutationFn: (id: number) => api.disableSecuritySource(id),
    onSuccess: (updated) => {
      toast('success', '已紧急停用', `${updated.name} → ${reviewStateLabel(updated.review_state)}（已锁定）`)
      invalidateSecurity()
    },
    onError: (err) => toast('error', '紧急停用失败', errorMessage(err)),
  })

  const revokeMutation = useMutation({
    mutationFn: (id: number) => api.revokeSecuritySource(id),
    onSuccess: (updated) => {
      toast('success', '已撤销信任', `${updated.name} → ${reviewStateLabel(updated.review_state)}`)
      invalidateSecurity()
    },
    onError: (err) => toast('error', '撤销信任失败', errorMessage(err)),
  })

  const quarantineMutation = useMutation({
    mutationFn: (id: number) => api.quarantineSecuritySource(id),
    onSuccess: (updated) => {
      toast('success', '已隔离处置', `${updated.name} → ${reviewStateLabel(updated.review_state)}（已锁定，记录保留为证据）`)
      invalidateSecurity()
    },
    onError: (err) => toast('error', '隔离处置失败', errorMessage(err)),
  })

  const approvalCreateMutation = useMutation({
    mutationFn: (payload: SecurityApprovalCreate) => api.createSecurityApproval(payload),
    onSuccess: (created) => {
      setApprovalOpen(false)
      toast('success', '审批申请已提交', `${created.action} · ${created.target} 处于「待批准」，批准前不会放行`)
      invalidateSecurity()
    },
    onError: (err) => toast('error', '提交审批申请失败', errorMessage(err)),
  })

  const decisionMutation = useMutation({
    mutationFn: ({ id, approved }: { id: number; approved: boolean }) =>
      api.decideSecurityApproval(id, {
        approved,
        note: approved ? '安全中心人工批准' : '安全中心人工拒绝',
        decided_by: 'user',
      }),
    onSuccess: (updated) => {
      setDecision(null)
      toast(
        updated.state === 'approved' ? 'success' : 'info',
        updated.state === 'approved' ? '已批准审批' : '已拒绝审批',
        `${updated.action} · ${updated.target}`,
      )
      invalidateSecurity()
    },
    onError: (err) => {
      setDecision(null)
      toast('error', '审批决策失败', errorMessage(err))
    },
  })

  const sourceAction = (source: TrustedSource, action: SourceAction) => {
    if (action === 'approve') approveMutation.mutate(source.id)
    else if (action === 'disable' || action === 'revoke' || action === 'quarantine') setConfirm({ source, action })
    else if (action === 'lock') patchMutation.mutate({ id: source.id, payload: { locked: true } })
    else if (action === 'unlock') patchMutation.mutate({ id: source.id, payload: { locked: false } })
  }

  const pendingActionId =
    (approveMutation.isPending ? approveMutation.variables : undefined) ??
    (disableMutation.isPending ? disableMutation.variables : undefined) ??
    (revokeMutation.isPending ? revokeMutation.variables : undefined) ??
    (quarantineMutation.isPending ? quarantineMutation.variables : undefined) ??
    (patchMutation.isPending ? patchMutation.variables?.id : undefined) ??
    null

  const approvalCounts = overview?.approval_counts ?? {}
  const decisionBusy = decisionMutation.isPending

  if (overviewQuery.isLoading && !overview) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-[1180px] p-5">
          <LoadingBlock label="正在读取安全中心总览…" rows={6} />
        </div>
      </div>
    )
  }

  if (overviewQuery.isError && !overview) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-[1180px] p-5">
          <ErrorState
            title="读取安全中心失败"
            message={errorMessage(overviewQuery.error)}
            onRetry={() => void overviewQuery.refetch()}
          />
        </div>
      </div>
    )
  }

  const stateCounts = overview?.state_counts ?? {}
  const pendingCount = overview?.pending_count ?? 0
  const riskCount = overview?.risk_count ?? 0
  const unknownCount = overview?.unknown_count ?? 0
  const eventTotal = overview?.recent_events.length ?? 0
  const alertCount = pendingCount + riskCount + unknownCount + (overview?.mcp_unverified.length ?? 0)

  const summaryStats: Array<{ key: string; label: string; value: number; tone?: 'warn' | 'danger' | 'success' | 'accent' }> = REVIEW_ORDER.map((key) => ({
    key,
    label: REVIEW_STATE_META[key]?.label ?? key,
    value: stateCounts[key] ?? 0,
    tone: key === 'risk' ? 'danger' : key === 'pending' ? 'warn' : key === 'reviewed' ? 'success' : key === 'trusted_builtin' ? 'accent' : undefined,
  }))

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-[1180px] space-y-4 p-5 pb-10">
        {/* header */}
        <header className="flex flex-wrap items-start gap-x-3 gap-y-2">
          <div className="min-w-0 flex-1">
            <h1 className="flex items-center gap-2 text-[18px] font-semibold tracking-[-0.02em] text-text">
              <ShieldCheck size={18} className="text-accent-strong" />
              安全中心
            </h1>
            <p className="mt-1 max-w-[860px] text-[12px] leading-relaxed text-text-muted">
              扩展安全总览、可信来源白名单、权限清单、审核记录与异常提醒。安全边界的强制校验由后端完成（命令守卫、路径白名单、凭据保险箱、审批流程），前端只展示与交互；本页不以下载量、星标或第三方安全徽章作为可信依据，也不把扫描通过显示为「绝对安全」。
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                invalidateSecurity()
                void overviewQuery.refetch()
                void sourcesQuery.refetch()
              }}
              title="重新读取总览、来源与审计日志"
            >
              <RefreshCw size={12} className={clsx(overviewQuery.isFetching && 'animate-spin')} />
              刷新
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setApprovalOpen(true)}
              title="打开操作审批弹窗（仅记录审批请求，后端审批执行层未实现）"
            >
              <UserCheck size={12} />
              操作审批
            </button>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => {
                setForm(emptySourceForm())
                setFormError('')
                setCreateOpen(true)
              }}
            >
              <Plus size={12} />
              登记来源
            </button>
          </div>
        </header>

        {overviewQuery.isError && overview && (
          <ErrorState
            compact
            title="安全总览刷新失败（保留上次数据）"
            message={errorMessage(overviewQuery.error)}
            onRetry={() => void overviewQuery.refetch()}
          />
        )}

        {/* honesty strip: backend-provided statements, displayed verbatim */}
        {overview && (
          <div className="grid gap-2 md:grid-cols-3">
            {(
              [
                ['signature', '签名状态说明', overview.honesty.signature, <Fingerprint key="i" size={12} />],
                ['scan', '扫描能力说明', overview.honesty.scan, <ListChecks key="i" size={12} />],
                ['trust_basis', '可信依据说明', overview.honesty.trust_basis, <Info key="i" size={12} />],
              ] as const
            ).map(([key, title, text, icon]) => (
              <div key={key} className="rounded-[8px] border border-border bg-bg-elev px-3 py-2.5">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-text-faint">
                  <span className="text-info">{icon}</span>
                  {title}
                </div>
                <p className="mt-1 text-[11.5px] leading-relaxed text-text-muted">{text}</p>
              </div>
            ))}
          </div>
        )}

        {/* state statistics */}
        <section className="rounded-[9px] border border-border bg-bg-elev p-3.5" aria-label="可信来源状态统计">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-[13px] font-semibold text-text">来源状态总览</h2>
            <span className="text-[11px] text-text-faint">
              已登记来源 <span className="mono">{overview?.source_count ?? 0}</span> 个
            </span>
            <span className="ml-auto flex flex-wrap items-center gap-1.5 text-[11px]">
              <StateBadge tone={alertCount > 0 ? 'warn' : 'success'} icon={alertCount > 0 ? Siren : CheckCircle2}>
                {alertCount > 0 ? `异常提醒 ${alertCount}` : '当前无异常提醒'}
              </StateBadge>
              <StateBadge tone={(overview?.mcp_unverified.length ?? 0) > 0 ? 'warn' : 'neutral'} icon={Server}>
                未验证 MCP {overview?.mcp_unverified.length ?? 0}
              </StateBadge>
              <span className="text-text-faint">近期审计事件 {eventTotal} 条</span>
            </span>
          </div>
          <div className="mt-2.5 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {summaryStats.map((s) => (
              <div
                key={s.key}
                title={REVIEW_STATE_META[s.key]?.hint}
                className={clsx(
                  'rounded-[7px] border px-2.5 py-2',
                  s.tone === 'danger' && s.value > 0
                    ? 'border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft'
                    : s.tone === 'warn' && s.value > 0
                      ? 'border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft'
                      : 'border-border bg-bg',
                )}
              >
                <div className="text-[11px] text-text-muted">{s.label}</div>
                <div className="mt-0.5 flex items-baseline gap-1">
                  <span className="mono text-[18px] font-semibold tracking-[-0.02em] text-text">{s.value}</span>
                  <span className="text-[10.5px] text-text-faint">个来源</span>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* alerts */}
        <section className="grid gap-2 lg:grid-cols-3" aria-label="异常提醒">
          <SourceAlertList
            title="待审核来源"
            tone="warn"
            icon={<ShieldQuestion size={13} className="text-warn" />}
            sourceList={overview?.pending_sources ?? []}
            emptyText="没有等待审核的来源。"
          />
          <SourceAlertList
            title="风险发现"
            tone="danger"
            icon={<ShieldAlert size={13} className="text-danger" />}
            sourceList={overview?.risk_sources ?? []}
            emptyText="没有标记为风险发现的来源。"
          />
          <div className="space-y-2">
            <SourceAlertList
              title="来源未知"
              tone="violet"
              icon={<ShieldQuestion size={13} className="text-violet" />}
              sourceList={sources.filter((s) => s.review_state === 'unknown')}
              emptyText="没有来源未知的记录。"
            />
            {(overview?.mcp_unverified.length ?? 0) > 0 || (overview?.mcp_disabled.length ?? 0) > 0 ? (
              <div className="rounded-[8px] border border-border bg-bg-elev px-3 py-2.5">
                <div className="flex items-center gap-1.5 text-[12px] font-medium text-text">
                  <Server size={13} className="text-accent-strong" />
                  MCP 服务器
                </div>
                {overview?.mcp_unverified.map((m) => (
                  <div key={m.id} className="mt-1 flex items-center gap-1.5 text-[11.5px] text-text">
                    <span className="mono min-w-0 flex-1 truncate">{m.label}</span>
                    <StateBadge tone="warn">已启用 · 未验证</StateBadge>
                    <button type="button" className="link text-[11px]" onClick={() => navigate('/capabilities?tab=plugins')}>
                      去检查
                    </button>
                  </div>
                ))}
                {overview?.mcp_disabled.map((m) => (
                  <div key={m.id} className="mt-1 flex items-center gap-1.5 text-[11.5px] text-text-muted">
                    <span className="mono min-w-0 flex-1 truncate">{m.label}</span>
                    <StateBadge tone="neutral">已停用</StateBadge>
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        </section>

        {/* trusted sources list */}
        <section className="space-y-2" aria-label="可信来源白名单">
          <div className="flex flex-wrap items-end gap-2">
            <div>
              <h2 className="flex items-center gap-1.5 text-[13.5px] font-semibold tracking-[-0.01em] text-text">
                <ShieldCheck size={14} className="text-accent-strong" />
                可信来源白名单
                <span className="mono text-[11px] text-text-faint">/api/security/sources</span>
              </h2>
              <p className="mt-0.5 text-[11.5px] text-text-muted">
                每条记录包含来源仓库、发布者、版本或 commit、校验值、签名状态、最近审核时间、依赖列表与声明权限。仅「已审核 / 内置可信」状态可在后端允许启用；待审核、风险与未知来源不得启用（由后端强制拒绝）。
              </p>
            </div>
            <span className="ml-auto text-[11px] text-text-faint">
              {sourcesQuery.isFetching && <span className="mr-1">同步中…</span>}
              展示 {sources.length} / {overview?.source_count ?? sources.length} 条
            </span>
          </div>
          {sourcesQuery.isError && !sources.length ? (
            <ErrorState
              compact
              title="读取可信来源失败"
              message={errorMessage(sourcesQuery.error)}
              onRetry={() => void sourcesQuery.refetch()}
            />
          ) : (
            <SourceTable
              sources={sources}
              pendingActionId={pendingActionId}
              onAction={sourceAction}
              onOpenVersions={(src) => setVersionsSource(src)}
              onOpenFiles={(src) => setFilesSource(src)}
            />
          )}
          {sourcesQuery.isError && sources.length > 0 && (
            <ErrorState
              compact
              title="来源列表刷新失败（显示上次数据）"
              message={errorMessage(sourcesQuery.error)}
              onRetry={() => void sourcesQuery.refetch()}
            />
          )}
        </section>

        {/* permission inventory + approval */}
        <section className="grid gap-3 lg:grid-cols-2" aria-label="权限管理">
          <div className="rounded-[9px] border border-border bg-bg-elev p-3.5">
            <h2 className="flex items-center gap-1.5 text-[13px] font-semibold text-text">
              <KeyRound size={14} className="text-accent-strong" />
              权限清单
            </h2>
            <p className="mt-0.5 text-[11.5px] leading-relaxed text-text-muted">
              来源声明的权限（只读展示，来源于可信来源记录与角色 allowed_tools）。权限的强制校验由后端执行，前端不提供越权开关。
            </p>
            {sources.length === 0 ? (
              <div className="mt-2 text-[11.5px] text-text-faint">尚无来源声明权限。</div>
            ) : (
              <ul className="mt-2 space-y-1.5">
                {sources
                  .filter((s) => s.permissions.length > 0)
                  .map((s) => (
                    <li key={s.id} className="rounded-[6px] border border-border bg-bg px-2.5 py-2">
                      <div className="flex items-center gap-1.5">
                        <span className="mono min-w-0 flex-1 truncate text-[11.5px] text-text">{s.name}</span>
                        <ReviewStateBadge state={s.review_state} />
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1">
                        {s.permissions.map((p) => (
                          <span key={p} className="mono rounded-[3px] bg-accent-soft px-1.5 py-px text-[10.5px] text-accent-strong">
                            {p}
                          </span>
                        ))}
                      </div>
                    </li>
                  ))}
              </ul>
            )}
            <div className="mt-3 border-t border-border pt-2.5">
              <div className="flex items-center gap-1.5 text-[11.5px] font-medium text-text">
                <Wrench size={12} className="text-text-faint" />
                按类别
              </div>
              <div className="mt-1.5 grid gap-1 sm:grid-cols-2">
                {(
                  [
                    ['文件', 'files.read / files.write · allowed_paths 约束', 'available'],
                    ['网络', 'network.read / network.write · 由连接器授权与后端策略约束', 'unavailable'],
                    ['命令', 'commands.run · 只读守卫白名单，禁止 shell 元字符', 'guarded'],
                    ['外部连接器', 'connectors.use · 连接器执行接口尚未提供', 'unavailable'],
                    ['项目范围', 'project.scope · 绑定任务与项目 allowed_paths', 'available'],
                    ['敏感操作', 'sensitive.approve · 后端审批按 (action, target, scope) 精确匹配', 'available'],
                  ] as const
                ).map(([label, hint, state]) => (
                  <div key={label} className="flex items-start gap-2 rounded-[6px] border border-border bg-bg px-2 py-1.5">
                    <div className="min-w-0 flex-1">
                      <div className="text-[11.5px] font-medium text-text">{label}</div>
                      <div className="text-[10.5px] leading-relaxed text-text-faint">{hint}</div>
                    </div>
                    <StateBadge
                      tone={state === 'available' ? 'success' : state === 'guarded' ? 'info' : 'neutral'}
                      className="shrink-0"
                    >
                      {state === 'available' ? '后端强制' : state === 'guarded' ? '受守卫' : '需要后端'}
                    </StateBadge>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="rounded-[9px] border border-border bg-bg-elev p-3.5">
            <h2 className="flex items-center gap-1.5 text-[13px] font-semibold text-text">
              <UserCheck size={14} className="text-accent-strong" />
              操作审批与异常处置
            </h2>
            <p className="mt-0.5 text-[11.5px] leading-relaxed text-text-muted">
              审批由后端策略判定：只有 <span className="mono">approved</span> 且未过期、且
              <span className="mono"> (action, target, scope) </span>完全匹配的审批才会在启用来源 / MCP 服务器等动作中放行。
              前端只负责发起申请、展示与批准 / 拒绝交互，不自行放行任何操作。
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <button type="button" className="btn btn-sm btn-primary" onClick={() => setApprovalOpen(true)}>
                <UserCheck size={12} />
                打开审批弹窗
              </button>
              <span className="text-[11px] text-text-faint">提交后为 pending；批准 / 拒绝在下方待处理列表操作，全部写入审计日志</span>
            </div>

            <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
              {(
                [
                  ['pending', '待批准', 'warn'],
                  ['approved', '已批准', 'success'],
                  ['rejected', '已拒绝', 'neutral'],
                  ['expired', '已过期', 'neutral'],
                ] as const
              ).map(([key, label, tone]) => (
                <StateBadge key={key} tone={tone}>
                  {label} {approvalCounts[key] ?? 0}
                </StateBadge>
              ))}
            </div>

            <div className="mt-3 border-t border-border pt-2.5">
              <div className="flex items-center gap-1.5 text-[11.5px] font-medium text-text">
                <ListChecks size={12} className="text-text-faint" />
                待处理审批
                <span className="mono text-[11px] text-text-faint">{pendingApprovals.length}</span>
              </div>
              {pendingApprovalsQuery.isError && pendingApprovals.length === 0 ? (
                <div className="mt-1.5 text-[11.5px] text-danger">读取待处理审批失败：{errorMessage(pendingApprovalsQuery.error)}</div>
              ) : pendingApprovals.length === 0 ? (
                <div className="mt-1.5 text-[11.5px] text-text-faint">没有等待批准的审批申请。</div>
              ) : (
                <ul className="mt-1.5 space-y-1.5" aria-label="待处理审批列表">
                  {pendingApprovals.map((ap) => (
                    <li key={ap.id} className="rounded-[7px] border border-border bg-bg px-2.5 py-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="mono text-[11.5px] text-text">{ap.action}</span>
                        <span className="mono min-w-0 flex-1 truncate text-[11.5px] text-text-muted" title={ap.target}>
                          {ap.target || '—'}
                        </span>
                        <StateBadge tone={ap.risk === 'high' ? 'danger' : ap.risk === 'medium' ? 'warn' : 'neutral'}>
                          风险 {ap.risk}
                        </StateBadge>
                        <StateBadge tone="warn">待批准</StateBadge>
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-text-faint">
                        <span>范围 {ap.scope}</span>
                        {ap.requested_permission && <span>申请权限：{ap.requested_permission}</span>}
                        {ap.reason && (
                          <span className="min-w-0 truncate" title={ap.reason}>
                            原因：{ap.reason}
                          </span>
                        )}
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          className="btn btn-xs btn-primary"
                          disabled={decisionBusy}
                          onClick={() => setDecision({ approval: ap, approved: true })}
                        >
                          <CheckCircle2 size={11} />
                          批准
                        </button>
                        <button
                          type="button"
                          className="btn btn-xs"
                          disabled={decisionBusy}
                          onClick={() => setDecision({ approval: ap, approved: false })}
                        >
                          <X size={11} />
                          拒绝
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>


            <div className="mt-3 rounded-[7px] border border-border bg-bg px-2.5 py-2 text-[11.5px] leading-relaxed text-text-muted">
              <div className="mb-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-text-faint">异常处置指引</div>
              <ol className="list-decimal space-y-1 pl-4">
                <li>
                  发现异常来源（风险 / 未知 / 非预期变更）：在来源列表点击 <span className="font-medium text-text">紧急停用</span> 或展开详情点击{' '}
                  <span className="font-medium text-text">隔离处置</span>，来源立即变为「已禁用」并锁定。
                </li>
                <li>核对发布者、版本、commit、校验值与签名状态；签名状态为 <span className="mono">unknown</span> 时按「未核验」处理，不要视为安全。</li>
                <li>
                  对相关扩展 / 连接器：在「能力中心 → 插件与连接器」停用或删除对应 MCP 服务器，必要时撤销凭据（平台与账号）。
                </li>
                <li>在安全审计日志中按时间与对象筛选，导出当前结果留档；如发现凭据泄露，立即轮换账号凭据。</li>
                <li>确认修复后重新登记或重新走审核；未经审核的来源需先审核通过或取得有效审批，否则后端拒绝启用。</li>
              </ol>
            </div>
          </div>
        </section>

        {/* audit log */}
        <AuditLog />

        <footer className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border pt-3 text-[11px] text-text-faint">
          <span>状态口径：{REVIEW_ORDER.map((k) => `${REVIEW_STATE_META[k]?.label ?? k}`).join(' / ')}</span>
          <span>·</span>
          <span>接口：/api/security/overview · /sources（含 versions / diff / rollback / files / quarantine）· /approvals · /events（含服务端导出），响应均由后端脱敏</span>
          <span>·</span>
          <span>来源版本回滚只恢复元数据（不改审核 / 锁定状态）；审批由后端按 (action, target, scope) 精确匹配强制校验</span>
        </footer>
      </div>

      {/* create source modal */}
      <Modal
        open={createOpen}
        onClose={createMutation.isPending ? () => undefined : () => setCreateOpen(false)}
        title="登记可信来源"
        description="登记扩展 / Skill / 连接器 / MCP 服务器的来源信息。新来源固定为「待审核」，审核通过前不可启用。"
        className="max-w-[620px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setCreateOpen(false)} disabled={createMutation.isPending}>
              取消
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                if (!form.name.trim()) {
                  setFormError('请填写来源名称')
                  return
                }
                setFormError('')
                createMutation.mutate()
              }}
              disabled={createMutation.isPending}
            >
              {createMutation.isPending ? '登记中…' : '登记为待审核'}
            </button>
          </>
        }
      >
        <SourceForm values={form} onChange={setForm} disabled={createMutation.isPending} />
        {formError && (
          <div role="alert" className="mt-3 flex items-start gap-1.5 rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-2.5 py-2 text-[11.5px] text-danger">
            <AlertTriangle size={12} className="mt-0.5 shrink-0" />
            {formError}
          </div>
        )}
      </Modal>

      {/* confirm quarantine / disable / revoke */}
      <ConfirmDialog
        open={!!confirm}
        title={
          confirm?.action === 'quarantine'
            ? `隔离处置「${confirm?.source.name ?? ''}」？`
            : confirm?.action === 'disable'
              ? `紧急停用「${confirm?.source.name ?? ''}」？`
              : `撤销对「${confirm?.source.name ?? ''}」的信任？`
        }
        description={
          confirm?.action === 'quarantine'
            ? '隔离处置会立即阻止该来源启用并锁定，记录保留为证据（审计动作 source.quarantine，结果 blocked）。'
            : confirm?.action === 'disable'
              ? '来源会被标记为「已禁用」并锁定，无法在未经重新审核的情况下启用。该操作会写入安全审计日志。'
              : '来源状态会回到「来源未知」，后续启用将被拒绝。该操作会写入安全审计日志。'
        }
        confirmLabel={confirm?.action === 'quarantine' ? '隔离处置' : confirm?.action === 'disable' ? '紧急停用' : '撤销信任'}
        tone="danger"
        loading={disableMutation.isPending || revokeMutation.isPending || quarantineMutation.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (!confirm) return
          const { source, action } = confirm
          const done = () => setConfirm(null)
          if (action === 'quarantine') quarantineMutation.mutate(source.id, { onSettled: done })
          else if (action === 'disable') disableMutation.mutate(source.id, { onSettled: done })
          else revokeMutation.mutate(source.id, { onSettled: done })
        }}
      />

      {/* confirm approve / reject a pending operation approval */}
      <ConfirmDialog
        open={!!decision}
        title={
          decision
            ? decision.approved
              ? `批准操作审批「${decision.approval.target || decision.approval.action}」？`
              : `拒绝操作审批「${decision.approval.target || decision.approval.action}」？`
            : ''
        }
        description={
          decision
            ? decision.approved
              ? `后端将对 (${decision.approval.action}, ${decision.approval.target}, ${decision.approval.scope}) 精确匹配放行；请确认风险（${decision.approval.risk}）与申请权限（${decision.approval.requested_permission || '未填写'}）可控。决策会写入审计日志 approval.approve。`
              : '拒绝后该审批标记为 rejected，不会放行任何操作，后端写入审计日志 approval.reject。'
            : ''
        }
        confirmLabel={decision?.approved ? '批准' : '拒绝'}
        tone={decision?.approved ? 'primary' : 'danger'}
        loading={decisionBusy}
        onCancel={() => setDecision(null)}
        onConfirm={() => {
          if (!decision) return
          decisionMutation.mutate({ id: decision.approval.id, approved: decision.approved })
        }}
      />

      <ApprovalDialog
        open={approvalOpen}
        onClose={() => setApprovalOpen(false)}
        onSubmit={(payload) => approvalCreateMutation.mutate(payload)}
        submitting={approvalCreateMutation.isPending}
        actions={approvalActions}
        currentTaskId={selectedTaskId}
      />

      <SourceHistoryDialog source={versionsSource} onClose={() => setVersionsSource(null)} />
      <SourceFilesDialog source={filesSource} onClose={() => setFilesSource(null)} />
    </div>
  )
}
