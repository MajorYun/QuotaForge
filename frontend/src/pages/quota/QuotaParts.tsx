import clsx from 'clsx'
import { AlertTriangle, CalendarClock, CheckCircle2, Timer } from 'lucide-react'
import { countdownTo, formatPercent, sourceStateLabel, sourceStateTone, windowRemainingPercent, windowKindLabel } from '../../lib/quotaUtils'
import type { QuotaBlock, QuotaFeatureStatus, QuotaWindow } from '../../lib/types'

export function SourceBadge({ state }: { state: string }) {
  return (
    <span className={clsx('badge shrink-0', sourceStateTone(state) !== 'neutral' && `badge-${sourceStateTone(state)}`)} title={state}>
      {sourceStateLabel(state)}
    </span>
  )
}

export function FeatureStatusBadge({ value }: { value: string }) {
  if (value === 'supported') return <span className="badge badge-success">支持</span>
  if (value === 'simulated') return <span className="badge badge-mock">模拟</span>
  return (
    <span className="badge" title="平台不提供该能力的实时查询">
      不支持
    </span>
  )
}

export function WindowCard({ w, now, label }: { w: QuotaWindow | null; now: Date; label: string }) {
  if (!w) {
    return (
      <div className="rounded-[7px] border border-dashed border-border bg-bg p-2.5">
        <div className="text-[11px] text-text-muted">{label}</div>
        <div className="mono mt-1 text-[16px] font-semibold text-text-faint">—</div>
        <div className="mt-1 text-[10.5px] text-text-faint">无窗口数据</div>
      </div>
    )
  }
  const pct = windowRemainingPercent(w)
  const over = w.resets_at ? countdownTo(w.resets_at, now) : ''
  return (
    <div className="rounded-[7px] border border-border bg-bg p-2.5">
      <div className="flex items-center gap-1.5">
        <span className="text-[11px] text-text-muted">{label || windowKindLabel(w)}</span>
        <SourceBadge state={w.source_state ?? (w.reported ? 'official' : 'unknown')} />
      </div>
      <div className={clsx('mono mt-1 text-[18px] font-semibold', pct === null ? 'text-text-faint' : pct <= 0 ? 'text-danger' : pct <= 15 ? 'text-warn' : 'text-text')}>
        {pct !== null ? formatPercent(pct) : w.supported ? '未上报' : '不支持'}
      </div>
      <div className="mt-1.5 h-[5px] overflow-hidden rounded-full bg-bg-elev2">
        {pct !== null ? (
          <div className={clsx('h-full rounded-full', pct <= 0 ? 'bg-danger' : pct <= 15 ? 'bg-warn' : 'bg-accent')} style={{ width: `${Math.max(2, pct)}%` }} />
        ) : (
          <div className="h-full w-full rounded-full border border-dashed border-border-strong" />
        )}
      </div>
      <div className="mt-1.5 flex items-center gap-1 text-[10.5px] text-text-faint">
        <Timer size={10} />
        {w.resets_at ? (over ? `重置 ${over}` : '即将重置') : '重置时间未知'}
      </div>
      {w.note && <div className="mt-1 text-[10.5px] text-text-faint">{w.note}</div>}
    </div>
  )
}

export function BlockCard({ block, now }: { block: QuotaBlock; now: Date }) {
  const pct = block.remaining_percent
  const reset = block.resets_at ? countdownTo(block.resets_at, now) : ''
  const expiry = block.expires_at ? countdownTo(block.expires_at, now) : ''
  const low = block.remaining_percent !== null && block.remaining_percent <= 15
  return (
    <div className={clsx('rounded-[7px] border bg-bg p-2.5', low ? 'border-[color-mix(in_srgb,var(--warn)_40%,transparent)]' : 'border-border')}>
      <div className="flex items-center gap-1.5">
        <span className="min-w-0 flex-1 truncate text-[12px] font-medium text-text">{block.label}</span>
        <SourceBadge state={block.source_state} />
      </div>
      <div className="mono mt-1.5 flex items-baseline gap-1.5 text-[16px] font-semibold text-text">
        {block.remaining_percent !== null ? formatPercent(block.remaining_percent) : block.remaining !== null ? `${block.remaining} ${block.unit}` : '未上报'}
        {block.remaining_percent !== null && block.remaining !== null && (
          <span className="text-[11px] font-normal text-text-faint">（{block.remaining} {block.unit}）</span>
        )}
      </div>
      {block.remaining_percent !== null && (
        <div className="mt-1.5 h-[5px] overflow-hidden rounded-full bg-bg-elev2">
          <div className={clsx('h-full rounded-full', block.remaining_percent <= 0 ? 'bg-danger' : low ? 'bg-warn' : 'bg-accent')} style={{ width: `${Math.max(2, block.remaining_percent)}%` }} />
        </div>
      )}
      {block.limit !== null && block.used !== null && (
        <div className="mt-1 text-[10.5px] text-text-faint">
          已用 {block.used} / {block.limit} {block.unit}
        </div>
      )}
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px] text-text-faint">
        {block.resets_at && (
          <span className="flex items-center gap-1">
            <Timer size={10} />
            {reset ? `${reset} 后重置` : '即将重置'}
          </span>
        )}
        {block.expires_at && (
          <span className={clsx('flex items-center gap-1', !expiry ? 'text-warn' : '')}>
            <CalendarClock size={10} />
            {expiry ? `${expiry} 后到期` : '已到期'}
          </span>
        )}
        {block.reset_credits_available !== null && block.reset_credits_available !== undefined && (
          <span>可用重置权益 {block.reset_credits_available}</span>
        )}
        {block.is_estimated && <span className="text-warn">估算</span>}
        {block.is_simulated && <span className="text-mock">模拟</span>}
        {block.window_minutes !== null && <span>{block.window_minutes >= 10080 ? `${block.window_minutes / 1440} 天窗口` : `${Math.round(block.window_minutes / 60)} 小时窗口`}</span>}
      </div>
      {block.meta && Object.keys(block.meta).length > 0 && (
        <details className="mt-1 text-[10.5px] text-text-faint">
          <summary className="cursor-pointer">原始数据</summary>
          <pre className="mono mt-1 max-h-[120px] overflow-auto whitespace-pre-wrap break-words">{JSON.stringify(block.meta, null, 2)}</pre>
        </details>
      )}
    </div>
  )
}

export function Note({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-1.5 rounded-[6px] border border-dashed border-border px-2.5 py-2 text-[11.5px] leading-relaxed text-text-muted">
      <AlertTriangle size={12} className="mt-0.5 shrink-0 text-text-faint" />
      <span className="min-w-0">{children}</span>
    </div>
  )
}

export function OkRow({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-1.5 text-[11.5px] text-text-muted">
      <CheckCircle2 size={12} className="mt-0.5 shrink-0 text-success" />
      <span className="min-w-0">{children}</span>
    </div>
  )
}
