import { useMemo, useState } from 'react'
import clsx from 'clsx'
import {
  Ban,
  BookLock,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Fingerprint,
  History,
  Lock,
  Package,
  RotateCcw,
  ShieldCheck,
  ShieldOff,
  Unlock,
} from 'lucide-react'
import { REVIEW_STATE_META, sourceEnableHint } from '../../lib/capabilityUtils'
import { formatDateTime } from '../../lib/format'
import { ReviewStateBadge, SignatureBadge, StateBadge, UnavailableAction } from '../capability/common'
import { Badge, EmptyState } from '../ui/primitives'
import type { TrustedSource } from '../../lib/types'
import { sourceKindLabel } from './SourceForm'

export type SourceAction = 'approve' | 'disable' | 'revoke' | 'lock' | 'unlock' | 'quarantine'

/** A single row's detail panel, collapsible. */
function SourceDetail({
  source,
  onQuarantine,
  onOpenVersions,
  onOpenFiles,
  busy = false,
}: {
  source: TrustedSource
  onQuarantine?: () => void
  onOpenVersions?: () => void
  onOpenFiles?: () => void
  busy?: boolean
}) {
  const rows: Array<[string, string]> = [
    ['来源仓库 / 地址', source.url || '未填写'],
    ['发布者', source.publisher || '未填写'],
    ['版本', source.version || '未填写'],
    ['Commit', source.commit || '未填写'],
    ['校验值', source.checksum || '未提供（不代表安全）'],
    ['签名', source.signature || '未提供'],
    ['签名状态', source.signature_state === 'verified' || source.signature_state === 'valid' ? source.signature_state : `${source.signature_state}（未核验）`],
    ['最近审核时间', source.reviewed_at ? formatDateTime(source.reviewed_at) : '尚未审核'],
    ['最近更新', source.updated_at ? formatDateTime(source.updated_at) : '—'],
    ['版本锁定', source.locked ? '已锁定' : '未锁定'],
    ['pin 的版本', source.pinned_version || '未指定'],
    ['扫描状态', `${source.scan_state}${source.scan_detail ? ` · ${source.scan_detail}` : ''}`],
  ]
  return (
    <div className="space-y-2.5 rounded-[7px] border border-border bg-bg p-3">
      <dl className="grid gap-x-4 gap-y-1.5 sm:grid-cols-2">
        {rows.map(([k, v]) => (
          <div key={k} className="flex items-start gap-2 text-[11.5px]">
            <dt className="w-[92px] shrink-0 text-text-faint">{k}</dt>
            <dd className="mono min-w-0 break-all text-text">{v}</dd>
          </div>
        ))}
      </dl>
      <div className="grid gap-2 sm:grid-cols-2">
        <div className="rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-2">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">
            <Package size={11} />
            依赖列表
          </div>
          {source.dependencies.length === 0 ? (
            <div className="mt-1 text-[11.5px] text-text-faint">未声明依赖</div>
          ) : (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {source.dependencies.map((d) => (
                <span key={d} className="mono rounded-[3px] bg-bg-elev px-1.5 py-px text-[10.5px] text-text-muted">
                  {d}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-2">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">
            <BookLock size={11} />
            声明的权限
          </div>
          {source.permissions.length === 0 ? (
            <div className="mt-1 text-[11.5px] text-text-faint">未声明权限</div>
          ) : (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {source.permissions.map((p) => (
                <span key={p} className="mono rounded-[3px] bg-accent-soft px-1.5 py-px text-[10.5px] text-accent-strong">
                  {p}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-text-muted">
        <span className="text-text-faint">启用判定：</span>
        {sourceEnableHint(source)}
      </div>
      {source.note && (
        <div className="rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-2 text-[11.5px] leading-relaxed text-text-muted">
          <span className="text-text-faint">备注：</span>
          {source.note}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-1.5 border-t border-border pt-2.5">
        {source.review_state === 'trusted_builtin' ? (
          <UnavailableAction label="隔离处置" icon={<ShieldOff size={12} />} note="内置可信来源不可隔离（后端返回 400）" />
        ) : (
          <button
            type="button"
            className="btn btn-sm text-danger"
            disabled={busy}
            onClick={onQuarantine}
            title="隔离处置：立即阻止启用并锁定来源，保留记录作为证据（审计动作 source.quarantine，结果 blocked）；后端 POST /api/security/sources/{id}/quarantine"
          >
            <ShieldOff size={12} />
            隔离处置
          </button>
        )}
        <button
          type="button"
          className="btn btn-sm"
          onClick={onOpenVersions}
          title="查看该来源的元数据版本快照，比较任意两版差异并回滚元数据（GET /api/security/sources/{id}/versions 与 /diff）"
        >
          <History size={12} />
          版本对比与回滚
        </button>
        <button
          type="button"
          className="btn btn-sm"
          onClick={onOpenFiles}
          title="列出本机目录来源（file:// / 本机路径 / 已安装技能目录）的真实文件元数据（GET /api/security/sources/{id}/files）"
        >
          <Fingerprint size={12} />
          来源文件清单
        </button>
      </div>
    </div>
  )
}

export function SourceTable({
  sources,
  pendingActionId,
  onAction,
  onOpenVersions,
  onOpenFiles,
  emptyTitle = '还没有登记可信来源',
  emptyDescription = '登记扩展、Skill、连接器或 MCP 服务器的来源仓库、发布者、版本与 commit，审核通过后才会进入可信来源白名单。',
}: {
  sources: TrustedSource[]
  pendingActionId: number | null
  onAction: (source: TrustedSource, action: SourceAction) => void
  onOpenVersions?: (source: TrustedSource) => void
  onOpenFiles?: (source: TrustedSource) => void
  emptyTitle?: string
  emptyDescription?: string
}) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const [stateFilter, setStateFilter] = useState<string>('all')
  const sorted = useMemo(() => {
    const rank: Record<string, number> = { risk: 0, pending: 1, unknown: 2, disabled: 3, reviewed: 4, trusted_builtin: 5 }
    return [...sources].sort((a, b) => (rank[a.review_state] ?? 9) - (rank[b.review_state] ?? 9) || a.id - b.id)
  }, [sources])
  const states = useMemo(() => Array.from(new Set(sources.map((s) => s.review_state))), [sources])
  const visible = stateFilter === 'all' ? sorted : sorted.filter((s) => s.review_state === stateFilter)

  const toggle = (id: number) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  if (sources.length === 0) {
    return <EmptyState icon={<ShieldCheck size={18} />} title={emptyTitle} description={emptyDescription} className="!py-10" />
  }

  const counts = sources.reduce<Record<string, number>>((acc, s) => {
    acc[s.review_state] = (acc[s.review_state] ?? 0) + 1
    return acc
  }, {})

  return (
    <div>
      {states.length > 1 && (
        <div className="mb-2 flex flex-wrap gap-1">
          <button
            type="button"
            className={clsx(
              'inline-flex h-6 items-center gap-1 rounded-[4px] border px-1.5 text-[11px] transition-colors',
              stateFilter === 'all' ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-muted hover:border-border-strong hover:text-text',
            )}
            onClick={() => setStateFilter('all')}
          >
            全部 <span className="mono text-[10.5px] text-text-faint">{sources.length}</span>
          </button>
          {Object.keys(REVIEW_STATE_META)
            .filter((k) => counts[k])
            .map((k) => (
              <button
                key={k}
                type="button"
                className={clsx(
                  'inline-flex h-6 items-center gap-1 rounded-[4px] border px-1.5 text-[11px] transition-colors',
                  stateFilter === k ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-muted hover:border-border-strong hover:text-text',
                )}
                onClick={() => setStateFilter(k)}
                title={REVIEW_STATE_META[k].hint}
              >
                {REVIEW_STATE_META[k].label} <span className="mono text-[10.5px] text-text-faint">{counts[k]}</span>
              </button>
            ))}
        </div>
      )}

      {visible.length === 0 ? (
        <EmptyState title="没有该状态的来源" description="切换上方状态筛选查看其他来源。" className="!py-8" />
      ) : (
        <div className="space-y-1.5">
          {visible.map((source) => {
            const open = expanded.has(source.id)
            const busy = pendingActionId === source.id
            const isReviewed = source.review_state === 'reviewed'
            const isPending = source.review_state === 'pending'
            const isDisabled = source.review_state === 'disabled'
            const isBuiltin = source.review_state === 'trusted_builtin'
            const isRisk = source.review_state === 'risk'
            const isUnknown = source.review_state === 'unknown'
            // Backend: pending / unknown / risk -> reviewed; disabled must be unlocked first, builtin needs no approval.
            const canApprove = isPending || isRisk || isUnknown
            return (
              <div key={source.id} className="rounded-[8px] border border-border bg-bg-elev">
                <div className="flex items-start gap-2 px-3 py-2.5">
                  <button
                    type="button"
                    className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded text-text-faint hover:bg-bg-hover hover:text-text"
                    onClick={() => toggle(source.id)}
                    aria-expanded={open}
                    aria-label={open ? `收起 ${source.name} 详情` : `展开 ${source.name} 详情`}
                  >
                    {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  </button>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="mono break-all text-[12.5px] font-medium text-text">{source.name}</span>
                      <Badge tone="neutral">{sourceKindLabel(source.kind)}</Badge>
                      <ReviewStateBadge state={source.review_state} />
                      {source.locked && (
                        <StateBadge tone="warn" icon={Lock} title="版本锁定：禁止更新">
                          已锁定
                        </StateBadge>
                      )}
                      <SignatureBadge state={source.signature_state} />
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-text-muted">
                      <span>{source.publisher || '发布者未知'}</span>
                      <span className="text-text-faint">·</span>
                      <span className="mono">{source.version ? `v${source.version}` : '版本未标注'}</span>
                      <span className="text-text-faint">·</span>
                      <span className="mono max-w-[180px] truncate" title={source.commit}>
                        {source.commit ? source.commit.slice(0, 12) : 'commit 未标注'}
                      </span>
                      <span className="text-text-faint">·</span>
                      <span>{source.reviewed_at ? `最近审核 ${formatDateTime(source.reviewed_at)}` : '尚未审核'}</span>
                      <span className="text-text-faint">·</span>
                      <span className="mono max-w-[220px] truncate" title={source.checksum}>
                        校验值 {source.checksum ? source.checksum.slice(0, 16) : '未提供'}
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-text-faint">
                      <span>{sourceEnableHint(source)}</span>
                      {source.scan_state !== 'not_run' && (
                        <>
                          <span>·</span>
                          <span className="mono">scan {source.scan_state}</span>
                        </>
                      )}
                      {source.dependencies.length > 0 && (
                        <>
                          <span>·</span>
                          <span>{source.dependencies.length} 个依赖</span>
                        </>
                      )}
                      {source.permissions.length > 0 && (
                        <>
                          <span>·</span>
                          <span>{source.permissions.length} 项权限</span>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                    {canApprove && (
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={busy}
                        onClick={() => onAction(source, 'approve')}
                        title={`审核通过：${REVIEW_STATE_META[source.review_state]?.label ?? source.review_state} → 已审核（写入审计日志 source.approve）`}
                      >
                        <CheckCircle2 size={12} />
                        审核通过
                      </button>
                    )}
                    {(isRisk || isDisabled) && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy}
                        onClick={() => onAction(source, 'revoke')}
                        title="重置为来源未知（不自动重新信任）"
                      >
                        <RotateCcw size={12} />
                        重置
                      </button>
                    )}
                    {(isReviewed || isRisk || isPending) && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy || isDisabled}
                        onClick={() => onAction(source, source.locked ? 'unlock' : 'lock')}
                        title={source.locked ? '解除锁定：允许后续更新' : '锁定：禁止任何更新（仅写入来源记录，无更新写入接口）'}
                      >
                        {source.locked ? <Unlock size={12} /> : <Lock size={12} />}
                        {source.locked ? '解锁' : '锁定'}
                      </button>
                    )}
                    {!isDisabled && !isBuiltin && (
                      <button
                        type="button"
                        className="btn btn-sm text-danger"
                        disabled={busy}
                        onClick={() => onAction(source, 'disable')}
                        title="紧急停用：状态变为已禁用并锁定，需重新审核（写入审计日志 source.disable）"
                      >
                        <Ban size={12} />
                        紧急停用
                      </button>
                    )}
                    {(isReviewed || isBuiltin) && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy}
                        onClick={() => onAction(source, 'revoke')}
                        title="撤销信任：状态回到来源未知，将阻止后续启用"
                      >
                        <ShieldOff size={12} />
                        撤销信任
                      </button>
                    )}
                    {isBuiltin && <span className="text-[11px] text-text-faint">仓库自带</span>}
                  </div>
                </div>
                {open && (
                  <div className="border-t border-border px-3 py-3">
                    <SourceDetail
                      source={source}
                      onQuarantine={() => onAction(source, 'quarantine')}
                      onOpenVersions={() => onOpenVersions?.(source)}
                      onOpenFiles={() => onOpenFiles?.(source)}
                      busy={busy}
                    />
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

/** Compact alert cards on the overview. */
export function SourceAlertList({
  title,
  tone,
  icon,
  sourceList,
  emptyText,
}: {
  title: string
  tone: 'warn' | 'danger' | 'violet'
  icon: React.ReactNode
  sourceList: TrustedSource[]
  emptyText: string
}) {
  const wrap =
    tone === 'danger'
      ? 'border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft'
      : tone === 'warn'
        ? 'border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft'
        : 'border-[color-mix(in_srgb,var(--violet)_32%,transparent)] bg-violet-soft'
  return (
    <div className={clsx('rounded-[8px] border px-3 py-2.5', wrap)}>
      <div className="flex items-center gap-1.5 text-[12px] font-medium text-text">
        {icon}
        {title}
        <span className="mono text-[11px] text-text-muted">{sourceList.length}</span>
      </div>
      {sourceList.length === 0 ? (
        <div className="mt-1 text-[11.5px] text-text-muted">{emptyText}</div>
      ) : (
        <ul className="mt-1.5 space-y-1">
          {sourceList.map((s) => (
            <li key={s.id} className="flex items-center gap-1.5 text-[11.5px] text-text">
              <span className="mono min-w-0 flex-1 truncate">{s.name}</span>
              <span className="text-text-faint">{s.publisher || '发布者未知'}</span>
              <SignatureBadge state={s.signature_state} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
