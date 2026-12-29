import type { QuotaBlock, QuotaCenterAccount, QuotaSourceState, QuotaWindow } from './types'

export const SOURCE_STATE_META: Record<QuotaSourceState, { label: string; tone: 'success' | 'warn' | 'mock' | 'info' | 'neutral'; hint: string }> = {
  official: { label: '官方', tone: 'success', hint: '来自平台官方上报或手动设置的上限' },
  estimated: { label: '估算', tone: 'warn', hint: '由本地用量推算，仅供参考' },
  cached: { label: '缓存', tone: 'info', hint: '上一次成功同步的缓存结果' },
  simulated: { label: '模拟', tone: 'mock', hint: '模拟平台演示数据，不代表真实额度' },
  unknown: { label: '未知', tone: 'neutral', hint: '后端尚未获得该额度信息' },
  unsupported: { label: '不支持', tone: 'neutral', hint: '平台不提供该额度的实时查询' },
}

export function sourceStateLabel(state: string): string {
  return (SOURCE_STATE_META as Record<string, { label: string }>)[state]?.label ?? state
}

export function sourceStateTone(state: string): 'success' | 'warn' | 'mock' | 'info' | 'neutral' {
  return (SOURCE_STATE_META as Record<string, { tone: 'success' | 'warn' | 'mock' | 'info' | 'neutral' }>)[state]?.tone ?? 'neutral'
}

/** Percent left for a window: prefer reported remaining_percent, else derive from used_percent. */
export function windowRemainingPercent(w: QuotaWindow): number | null {
  if (typeof w.remaining_percent === 'number' && Number.isFinite(w.remaining_percent)) {
    return Math.max(0, Math.min(100, w.remaining_percent))
  }
  if (typeof w.used_percent === 'number' && Number.isFinite(w.used_percent)) {
    return Math.max(0, Math.min(100, 100 - w.used_percent))
  }
  return null
}

/** Human countdown until an ISO timestamp, e.g. "2天 3小时" or "12分钟后". Empty when past/invalid. */
export function countdownTo(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return ''
  const target = new Date(iso).getTime()
  if (!Number.isFinite(target)) return ''
  let diff = target - now.getTime()
  if (diff <= 0) return ''
  const days = Math.floor(diff / 86400000)
  diff -= days * 86400000
  const hours = Math.floor(diff / 3600000)
  diff -= hours * 3600000
  const minutes = Math.floor(diff / 60000)
  if (days > 0) return `${days} 天 ${hours} 小时`
  if (hours > 0) return `${hours} 小时 ${minutes} 分`
  return `${Math.max(1, minutes)} 分钟`
}

export function countdownExpired(iso: string | null | undefined, now: Date = new Date()): boolean {
  if (!iso) return false
  const target = new Date(iso).getTime()
  return Number.isFinite(target) && target <= now.getTime()
}

export function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${Math.round(value * 10) / 10}%`
}

export function windowKindLabel(w: QuotaWindow): string {
  if (w.kind === 'spend_control') return '消费控制'
  if (w.kind === 'primary') return w.window_minutes && w.window_minutes <= 300 ? '短期窗口' : '主窗口'
  if (w.kind === 'secondary') return '长周期窗口'
  return w.label || w.key
}

/** Find the 5h window and the weekly window for a Codex-like account. */
export function findCodexWindows(account: QuotaCenterAccount): { fiveHour: QuotaWindow | null; weekly: QuotaWindow | null } {
  const pct = account.windows.filter((w) => w.source_state !== undefined || w.block_key !== undefined)
  const byKey = (key: string) => pct.find((w) => w.key === key) ?? null
  let fiveHour = byKey('5h')
  let weekly = byKey('weekly')
  if (!fiveHour) {
    fiveHour = pct.find((w) => typeof w.window_minutes === 'number' && w.window_minutes > 0 && w.window_minutes <= 300) ?? null
  }
  if (!weekly) {
    weekly = pct.find((w) => typeof w.window_minutes === 'number' && w.window_minutes >= 10080 && w !== fiveHour) ?? null
  }
  return { fiveHour, weekly }
}

export function blockIsUsable(block: QuotaBlock): boolean {
  return block.remaining !== null || block.remaining_percent !== null
}

/** Requested by the global quota bar: official Codex account display (remaining percentages + countdown). */
export function pickCodexAccount(accounts: QuotaCenterAccount[]): QuotaCenterAccount | null {
  return accounts.find((a) => a.provider_kind === 'codex' && !a.is_mock) ?? null
}

export function pickWorkbuddyAccount(accounts: QuotaCenterAccount[]): QuotaCenterAccount | null {
  return accounts.find((a) => a.provider_kind === 'workbuddy' && !a.is_mock) ?? null
}

/** Credits / balance blocks for an account (e.g. WorkBuddy points, Codex credits). */
export function creditBlocks(account: QuotaCenterAccount): QuotaBlock[] {
  return account.blocks.filter((b) => b.kind === 'credits' || b.kind === 'money')
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (!Number.isFinite(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}
