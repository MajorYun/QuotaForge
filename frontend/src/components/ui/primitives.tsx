import type { ReactNode } from 'react'
import clsx from 'clsx'
import { AlertTriangle, Inbox, Loader2, RefreshCw, WifiOff } from 'lucide-react'
import type { AccountStatus, Quota, TaskStatus } from '../../lib/types'
import { ACCOUNT_STATUS_META, TASK_STATUS_META, type Tone } from '../../lib/status'
import { formatQuotaLimit, formatQuotaRemaining, quotaSourceLabel } from '../../lib/format'

export function Badge({ tone = 'neutral', children, className }: { tone?: Tone; children: ReactNode; className?: string }) {
  const toneClass = tone === 'neutral' ? '' : `badge-${tone}`
  return <span className={clsx('badge', toneClass, className)}>{children}</span>
}

export function TaskStatusBadge({ status, className }: { status: TaskStatus; className?: string }) {
  const meta = TASK_STATUS_META[status] ?? { label: status, tone: 'neutral' as Tone, hint: '' }
  const dotColor: Record<string, string> = {
    accent: 'bg-accent',
    success: 'bg-success',
    warn: 'bg-warn',
    danger: 'bg-danger',
    info: 'bg-info',
    violet: 'bg-violet',
    neutral: 'bg-text-faint',
    mock: 'bg-mock',
  }
  return (
    <span className={clsx('badge', meta.tone !== 'neutral' && `badge-${meta.tone}`, 'gap-1.5', className)} title={meta.hint}>
      <span
        className={clsx('inline-block h-[5px] w-[5px] rounded-full', dotColor[meta.tone], meta.active && 'animate-pulse-dot')}
      />
      {meta.label}
    </span>
  )
}

export function AccountStatusBadge({ status }: { status: AccountStatus | string }) {
  const meta = ACCOUNT_STATUS_META[status] ?? { label: status, tone: 'neutral' as Tone, hint: '' }
  return (
    <span className={clsx('badge', meta.tone !== 'neutral' && `badge-${meta.tone}`)} title={meta.hint}>
      <span className="mr-0.5 inline-block h-[5px] w-[5px] rounded-full bg-current" />
      {meta.label}
    </span>
  )
}

export function QuotaBar({
  quota,
  compact = false,
  unsupportedRealtime = false,
}: {
  quota: Quota
  compact?: boolean
  unsupportedRealtime?: boolean
}) {
  const hasLimit = quota.limit !== null && quota.limit !== undefined && quota.limit > 0
  const ratio = hasLimit ? Math.min(1, Math.max(0, quota.used / (quota.limit as number))) : 0
  const remainingRatio = hasLimit ? Math.max(0, 1 - ratio) : 0
  const low = hasLimit && remainingRatio <= 0.15
  const barColor = low || quota.exhausted ? 'bg-danger' : remainingRatio <= 0.35 ? 'bg-warn' : 'bg-accent'

  if (compact) {
    return (
      <div className="min-w-0">
        <div className="flex items-baseline justify-between gap-3 text-[11.5px]">
          <span className="truncate text-text-muted">{quota.unknown ? '额度' : `剩余 ${formatQuotaRemaining(quota.remaining, quota.unit)}`}</span>
          <span className="mono shrink-0 text-[11px] text-text-faint">{quota.unit}</span>
        </div>
        <div className="mt-1.5 h-[5px] overflow-hidden rounded-full bg-bg-elev2">
          {hasLimit ? (
            <div className={clsx('h-full rounded-full transition-[width] duration-300', barColor)} style={{ width: `${Math.max(2, remainingRatio * 100)}%` }} />
          ) : (
            <div className="h-full w-full rounded-full border border-dashed border-border-strong" />
          )}
        </div>
      </div>
    )
  }

  return (
    <div>
      <div className="flex items-baseline justify-between gap-3">
        <div className="flex items-baseline gap-1.5">
          <span className="mono text-[15px] font-semibold tracking-[-0.02em] text-text">
            {quota.unknown ? '未知' : formatQuotaRemaining(quota.remaining, quota.unit)}
          </span>
          <span className="text-[11px] text-text-faint">{quota.unknown ? '' : `剩余 / ${formatQuotaLimit(quota.limit, quota.unit)}`}</span>
        </div>
        <span className="mono text-[11px] text-text-muted">{quota.unit}</span>
      </div>
      <div className="mt-2 h-[6px] overflow-hidden rounded-full bg-bg-elev2">
        {hasLimit ? (
          <div className={clsx('h-full rounded-full transition-[width] duration-300', barColor)} style={{ width: `${Math.max(1.5, remainingRatio * 100)}%` }} />
        ) : (
          <div className="h-full w-full rounded-full border border-dashed border-border-strong" />
        )}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-text-faint">
        {quota.unknown ? (
          <span>{unsupportedRealtime ? '平台不支持实时查询，额度需以官方控制台为准' : '额度未知，未设置为 0'}</span>
        ) : (
          <span>已用 {formatQuotaRemaining(quota.used, quota.unit)}</span>
        )}
        <span className="text-border-strong">·</span>
        <span>{quotaSourceLabel(quota.source)}</span>
        {quota.is_estimated && (
          <>
            <span className="text-border-strong">·</span>
            <span className="text-mock">估算值</span>
          </>
        )}
        {quota.updated_at && (
          <>
            <span className="text-border-strong">·</span>
            <span>更新于 {new Date(quota.updated_at).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}</span>
          </>
        )}
      </div>
    </div>
  )
}

export function Spinner({ size = 14, className }: { size?: number; className?: string }) {
  return <Loader2 size={size} className={clsx('animate-spin', className)} />
}

export function LoadingBlock({ label = '正在读取本地数据…', rows = 4 }: { label?: string; rows?: number }) {
  return (
    <div className="space-y-3 p-5" role="status" aria-live="polite">
      <div className="flex items-center gap-2 text-[12px] text-text-muted">
        <Spinner />
        {label}
      </div>
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="skeleton h-9" style={{ width: `${92 - index * 9}%` }} />
      ))}
    </div>
  )
}

export function InlineLoading({ label = '加载中…' }: { label?: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-[12px] text-text-muted">
      <Spinner size={13} />
      {label}
    </span>
  )
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: {
  icon?: ReactNode
  title: string
  description?: ReactNode
  action?: ReactNode
  className?: string
}) {
  return (
    <div className={clsx('flex flex-col items-center justify-center px-6 py-12 text-center', className)}>
      <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-[8px] border border-border bg-bg-elev2 text-text-faint">
        {icon ?? <Inbox size={18} />}
      </div>
      <h3 className="text-[13.5px] font-semibold text-text">{title}</h3>
      {description && <div className="mt-1.5 max-w-[420px] text-[12.5px] leading-relaxed text-text-muted">{description}</div>}
      {action && <div className="mt-4 flex flex-wrap items-center justify-center gap-2">{action}</div>}
    </div>
  )
}

export function ErrorState({
  title = '读取失败',
  message,
  onRetry,
  compact = false,
}: {
  title?: string
  message: string
  onRetry?: () => void
  compact?: boolean
}) {
  return (
    <div
      role="alert"
      className={clsx(
        'flex items-start gap-3 rounded-[8px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft',
        compact ? 'px-3 py-2.5' : 'm-5 px-4 py-4',
      )}
    >
      <AlertTriangle size={15} className="mt-0.5 shrink-0 text-danger" />
      <div className="min-w-0 flex-1">
        <div className="text-[12.5px] font-semibold text-text">{title}</div>
        <div className="mt-0.5 break-words text-[12px] leading-relaxed text-text-muted">{message}</div>
      </div>
      {onRetry && (
        <button type="button" className="btn btn-sm shrink-0" onClick={onRetry}>
          <RefreshCw size={12} />
          重试
        </button>
      )}
    </div>
  )
}

export function OfflineBanner({ onRetry }: { onRetry?: () => void }) {
  return (
    <div className="flex items-center gap-2 border-b border-[color-mix(in_srgb,var(--danger)_30%,transparent)] bg-danger-soft px-5 py-2 text-[12px] text-danger">
      <WifiOff size={14} />
      <span className="flex-1">与本地后端的连接已中断。界面保留上次数据，恢复连接后会自动同步。</span>
      {onRetry && (
        <button type="button" className="btn btn-xs" onClick={onRetry}>
          立即重连
        </button>
      )}
    </div>
  )
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>
}

export function SectionTitle({
  title,
  description,
  action,
  className,
}: {
  title: ReactNode
  description?: ReactNode
  action?: ReactNode
  className?: string
}) {
  return (
    <div className={clsx('flex items-end justify-between gap-4', className)}>
      <div className="min-w-0">
        <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-text">{title}</h2>
        {description && <p className="mt-0.5 text-[12px] text-text-muted">{description}</p>}
      </div>
      {action && <div className="flex shrink-0 items-center gap-2">{action}</div>}
    </div>
  )
}
