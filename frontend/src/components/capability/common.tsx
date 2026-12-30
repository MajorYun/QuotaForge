import type { ReactNode } from 'react'
import clsx from 'clsx'
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  CircleDashed,
  Hourglass,
  Info,
  Lock,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  Wrench,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Tone } from '../../lib/status'
import { REVIEW_STATE_META, capabilityAvailable, reviewStateLabel, reviewStateTone } from '../../lib/capabilityUtils'
import type { SkillCapability } from '../../lib/types'

/** A compact status chip with icon; uses semantic Badge tones only. */
export function StateBadge({
  tone = 'neutral',
  icon: Icon,
  children,
  title,
  className,
}: {
  tone?: Tone
  icon?: LucideIcon
  children: ReactNode
  title?: string
  className?: string
}) {
  const toneClass = tone === 'neutral' ? '' : `badge-${tone}`
  return (
    <span className={clsx('badge', toneClass, 'gap-1', className)} title={title}>
      {Icon && <Icon size={11} strokeWidth={2} className="shrink-0" />}
      {children}
    </span>
  )
}

const REVIEW_ICONS: Record<string, LucideIcon> = {
  trusted_builtin: ShieldCheck,
  reviewed: CheckCircle2,
  pending: Hourglass,
  disabled: Ban,
  risk: ShieldAlert,
  unknown: ShieldQuestion,
}

/** Review-state badge for a trusted source (never shows "安全", only the honest state). */
export function ReviewStateBadge({ state, className }: { state: string; className?: string }) {
  const Icon = REVIEW_ICONS[state] ?? CircleDashed
  return (
    <StateBadge tone={reviewStateTone(state)} icon={Icon} title={REVIEW_STATE_META[state]?.hint} className={className}>
      {reviewStateLabel(state)}
    </StateBadge>
  )
}

/** "未核验" marker: signature_state is unknown unless a signing pipeline exists. */
export function SignatureBadge({ state }: { state: string }) {
  const verified = state === 'verified' || state === 'valid'
  return (
    <StateBadge
      tone={verified ? 'success' : 'neutral'}
      icon={verified ? ShieldCheck : ShieldQuestion}
      title={verified ? '签名已核验' : '当前没有扩展签名与校验流水线；未核验不代表安全或已签名'}
    >
      {verified ? '签名已核验' : '未核验'}
    </StateBadge>
  )
}

/** Banner explaining a capability that the backend does not provide yet. */
export function NeedBackendBanner({
  title = '需要后端接口',
  children,
  tone = 'warn',
  className,
}: {
  title?: string
  children: ReactNode
  tone?: 'warn' | 'info' | 'danger'
  className?: string
}) {
  const styles: Record<string, { wrap: string; icon: string }> = {
    warn: {
      wrap: 'border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft',
      icon: 'text-warn',
    },
    info: {
      wrap: 'border-[color-mix(in_srgb,var(--info)_30%,transparent)] bg-info-soft',
      icon: 'text-info',
    },
    danger: {
      wrap: 'border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft',
      icon: 'text-danger',
    },
  }
  const s = styles[tone]
  const Icon = tone === 'danger' ? AlertTriangle : tone === 'info' ? Info : Wrench
  return (
    <div className={clsx('flex items-start gap-2.5 rounded-[8px] border px-3.5 py-2.5', s.wrap, className)}>
      <Icon size={14} className={clsx('mt-0.5 shrink-0', s.icon)} />
      <div className="min-w-0 text-[12px] leading-relaxed text-text">
        <span className="font-medium">{title}</span>
        <span className="text-text-muted"> · {children}</span>
      </div>
    </div>
  )
}

/** Disabled action chip used where an operation has no backend endpoint. */
export function UnavailableAction({
  label,
  note,
  icon: Icon = Lock,
  className,
}: {
  label: string
  note?: string
  icon?: LucideIcon | ReactNode
  className?: string
}) {
  const isComponent =
    typeof Icon === 'function' ||
    (typeof Icon === 'object' &&
      Icon !== null &&
      '$$typeof' in Icon &&
      typeof (Icon as { $$typeof?: unknown }).$$typeof === 'symbol' &&
      (Icon as { $$typeof?: unknown }).$$typeof !== Symbol.for('react.element'))
  const renderIcon = isComponent ? (() => {
    const IconCmp = Icon as unknown as LucideIcon
    return <IconCmp size={12} />
  })() : (Icon as ReactNode)
  return (
    <span
      className={clsx(
        'inline-flex h-7 shrink-0 cursor-not-allowed items-center gap-1.5 rounded-[5px] border border-dashed border-border-strong px-2.5 text-[12px] font-medium text-text-faint',
        className,
      )}
      title={note ?? '后端尚未提供该能力的接口，等待联调'}
      aria-disabled="true"
    >
      {renderIcon}
      {label}
    </span>
  )
}

/** Capability row: shows available / unavailable with the backend's own note. */
export function CapabilityPill({ capKey, cap }: { capKey: string; cap?: SkillCapability }) {
  const available = capabilityAvailable(cap)
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-[4px] border border-border bg-bg-elev2 px-1.5 py-0.5 text-[10.5px] text-text-muted"
      title={cap?.note ?? ''}
    >
      {available ? (
        <CheckCircle2 size={11} className="text-success" />
      ) : (
        <Ban size={11} className="text-text-faint" />
      )}
      <span className="mono">{capKey}</span>
      <span className={available ? 'text-success' : 'text-text-faint'}>{available ? '可用' : '需要后端接口'}</span>
    </span>
  )
}

/** Small count chip for filter bars. */
export function CountChip({ count, active }: { count: number | string; active?: boolean }) {
  return (
    <span
      className={clsx(
        'mono rounded-[4px] px-1 text-[10.5px] tabular-nums',
        active ? 'bg-accent text-accent-ink' : 'bg-bg-elev2 text-text-faint',
      )}
    >
      {count}
    </span>
  )
}

export function JsonBlock({ value, className }: { value: unknown; className?: string }) {
  let text: string
  try {
    text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  } catch {
    text = String(value)
  }
  return (
    <pre className={clsx('mono max-h-[240px] overflow-auto rounded-[6px] border border-border bg-code-bg p-2.5 text-[11px] leading-relaxed text-text-muted', className)}>
      {text}
    </pre>
  )
}
