import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowUpCircle,
  CalendarClock,
  CheckCircle2,
  Clock,
  Coins,
  Gauge,
  Info,
  RefreshCw,
  ShieldQuestion,
  Sparkles,
  Timer,
  TrendingDown,
  TrendingUp,
  XCircle,
  Zap,
  type LucideIcon,
} from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useQuotaCenter, useQuotaDetail, useQuotaSnapshots, useSyncQuotas } from '../../lib/queries'
import { useNow } from '../../lib/hooks'
import {
  countdownTo,
  creditBlocks,
  findCodexWindows,
  formatDateTime,
  formatPercent,
  windowRemainingPercent,
} from '../../lib/quotaUtils'
import type { QuotaAlert, QuotaCenterAccount } from '../../lib/types'
import { ErrorState, InlineLoading, LoadingBlock } from '../../components/ui/primitives'
import { formatNumber, formatCost } from '../../lib/format'
import { SourceBadge } from './QuotaParts'
import { AccountsTab } from './AccountsTab'
import { PlatformsTab } from './PlatformsTab'
import { RecordsTab, SnapshotsTab, TrendTab } from './OtherTabs'

const TABS = [
  { key: 'overview', label: '总览', icon: Gauge },
  { key: 'accounts', label: '账户与额度', icon: Coins },
  { key: 'platforms', label: '平台能力', icon: ShieldQuestion },
  { key: 'trend', label: '历史趋势', icon: TrendingUp },
  { key: 'records', label: '明细', icon: CalendarClock },
  { key: 'snapshots', label: '快照', icon: Zap },
] as const

type TabKey = (typeof TABS)[number]['key']

export function QuotaCenterPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { toast, selectedProjectId } = useAppState()
  const center = useQuotaCenter()
  const sync = useSyncQuotas()
  const now = useNow(15000)
  const [tab, setTab] = useState<TabKey>('overview')
  const [selectedAccount, setSelectedAccount] = useState<number | null>(null)

  const data = center.data
  const accounts = data?.accounts ?? []
  const codex = useMemo(() => accounts.find((a) => a.provider_kind === 'codex' && !a.is_mock) ?? null, [accounts])
  const workbuddy = useMemo(() => accounts.find((a) => a.provider_kind === 'workbuddy' && !a.is_mock) ?? null, [accounts])

  const refresh = useCallback(async () => {
    try {
      const result = await sync.mutateAsync(undefined)
      const failed = result.results.filter((r) => !r.ok)
      const okCount = result.results.length - failed.length
      toast(
        failed.length ? 'warning' : 'success',
        failed.length ? `已同步 ${okCount} 个账号，${failed.length} 个未能同步` : `额度已刷新（同步 ${okCount} 个账号）`,
        failed.length ? failed.map((f) => `${f.label ?? f.account_id}：${f.message ?? f.reason ?? ''}`).join('；') : undefined,
      )
      void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
    } catch (err) {
      toast('error', '刷新额度失败', errorMessage(err))
    }
  }, [sync, toast, queryClient])

  // Preselect the first account that is relevant (Codex / WorkBuddy first).
  useEffect(() => {
    if (selectedAccount === null && accounts.length > 0) {
      setSelectedAccount((codex ?? workbuddy ?? accounts[0]).account_id)
    }
  }, [accounts, codex, workbuddy, selectedAccount])

  if (center.isLoading) return <LoadingBlock label="正在读取统一额度中心…" rows={6} />
  if (center.isError) {
    return (
      <ErrorState
        title="无法读取统一额度中心"
        message={errorMessage(center.error)}
        onRetry={() => void center.refetch()}
      />
    )
  }
  if (!data) return null

  const alerts = data.alerts ?? []
  const dangerAlerts = alerts.filter((a) => a.level === 'danger')
  const warnAlerts = alerts.filter((a) => a.level === 'warn')
  const infoAlerts = alerts.filter((a) => a.level !== 'danger' && a.level !== 'warn')

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* header */}
      <div className="shrink-0 border-b border-border px-5 pb-3 pt-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-[18px] font-semibold tracking-[-0.02em] text-text">
              <Gauge size={18} className="text-accent-strong" />
              统一额度中心
            </h1>
            <p className="mt-1 max-w-[820px] text-[12px] leading-relaxed text-text-muted">
              {data.note || '按平台汇总 Codex 订阅窗口、WorkBuddy 积分与其他平台的实际计量；每项数据都标注来源状态，缺失或未上报的数据不会被补成 0。'}
            </p>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-faint">
              <span className="flex items-center gap-1">
                <Clock size={11} />
                生成于 {formatDateTime(data.generated_at)}
              </span>
              <span className="flex items-center gap-1">
                <CalendarClock size={11} />
                {data.record_count} 条用量记录（{data.record_with_estimates} 条含估算/模拟）
              </span>
              {sync.isPending && <InlineLoading label="正在同步官方额度…" />}
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            <button type="button" className="btn btn-primary" onClick={() => void refresh()} disabled={sync.isPending} title="调用后端同步各平台的官方额度">
              <RefreshCw size={13} className={sync.isPending ? 'animate-spin' : ''} />
              刷新额度
            </button>
            <button type="button" className="btn" onClick={() => navigate('/providers')}>
              平台与账号
            </button>
            <button type="button" className="btn" onClick={() => navigate('/usage')}>
              用量与资源
            </button>
          </div>
        </div>
      </div>

      {/* tabs */}
      <div className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-border px-5">
        {TABS.map((t) => {
          const Icon = t.icon
          return (
            <button
              key={t.key}
              type="button"
              data-active={tab === t.key}
              className="tab flex items-center gap-1.5"
              onClick={() => setTab(t.key)}
              aria-pressed={tab === t.key}
            >
              <Icon size={13} />
              {t.label}
            </button>
          )
        })}
      </div>

      <div className="scroll-area min-h-0 flex-1 overflow-y-auto px-5 py-4">
        {tab === 'overview' && (
          <div className="space-y-4">
            {/* alerts */}
            {alerts.length > 0 && (
              <section className="space-y-1.5" aria-label="额度提醒">
                {alerts.map((alert, i) => (
                  <AlertRow key={`${alert.account_id}-${i}`} alert={alert} onClick={() => {
                    if (alert.account_id) {
                      setTab('accounts')
                      setSelectedAccount(alert.account_id)
                    }
                  }} />
                ))}
              </section>
            )}

            {/* codex + workbuddy + other cards */}
            <div className="grid gap-3 lg:grid-cols-2 2xl:grid-cols-3">
              <CodexCard account={codex} now={now} onOpen={() => {
                if (codex) {
                  setTab('accounts')
                  setSelectedAccount(codex.account_id)
                }
              }} />
              <WorkbuddyCard account={workbuddy} onOpen={() => {
                if (workbuddy) {
                  setTab('accounts')
                  setSelectedAccount(workbuddy.account_id)
                }
              }} />
              <OtherPlatformsCard accounts={accounts} now={now} onOpen={() => setTab('accounts')} />
            </div>

            {/* totals */}
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <StatCard label="记录数" value={formatNumber(data.totals.records)} icon={TrendingUp} hint="后端记录的用量条目" />
              <StatCard label="输入 Token" value={formatNumber(data.totals.tokens_in)} icon={ArrowUpCircle} hint="全部平台合计" />
              <StatCard label="输出 Token" value={formatNumber(data.totals.tokens_out)} icon={ArrowUpCircle} hint="全部平台合计" />
              <StatCard
                label="积分合计"
                value={formatNumber(data.totals.credits)}
                icon={Coins}
                hint={data.totals.cost_usd !== null ? `折合 ${formatCost(data.totals.cost_usd)}` : '未产生美元费用'}
              />
            </div>

            <div className="rounded-[8px] border border-border bg-bg-elev px-3.5 py-3 text-[11.5px] leading-relaxed text-text-muted">
              <div className="mb-1 flex items-center gap-1.5 font-medium text-text">
                <Info size={13} className="text-info" />
                数据口径
              </div>
              {data.note}
            </div>
          </div>
        )}
        {tab === 'accounts' && (
          <AccountsTab
            accounts={accounts}
            selectedAccount={selectedAccount}
            setSelectedAccount={setSelectedAccount}
            now={now}
          />
        )}
        {tab === 'platforms' && <PlatformsTab platforms={data.platforms} />}
        {tab === 'trend' && <TrendTab trend={data.trend} now={now} />}
        {tab === 'records' && <RecordsTab defaultProjectId={selectedProjectId} />}
        {tab === 'snapshots' && <SnapshotsTab accounts={accounts} />}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Overview pieces
// ---------------------------------------------------------------------------
function AlertRow({ alert, onClick }: { alert: QuotaAlert; onClick: () => void }) {
  const isDanger = alert.level === 'danger'
  const isWarn = alert.level === 'warn'
  return (
    <button
      type="button"
      onClick={onClick}
      className={clsx(
        'flex w-full items-start gap-2 rounded-[7px] border px-3 py-2 text-left transition-colors',
        isDanger
          ? 'border-[color-mix(in_srgb,var(--danger)_35%,transparent)] bg-danger-soft hover:border-danger'
          : isWarn
            ? 'border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft hover:border-warn'
            : 'border-border bg-bg-elev hover:border-border-strong',
      )}
    >
      {isDanger ? (
        <AlertTriangle size={14} className="mt-0.5 shrink-0 text-danger" />
      ) : isWarn ? (
        <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" />
      ) : (
        <Info size={14} className="mt-0.5 shrink-0 text-info" />
      )}
      <div className="min-w-0 flex-1">
        <div className={clsx('text-[12.5px] font-medium', isDanger ? 'text-danger' : isWarn ? 'text-warn' : 'text-text')}>{alert.title}</div>
        <div className="text-[11.5px] leading-relaxed text-text-muted">{alert.detail}</div>
      </div>
      <span className="shrink-0 text-[10.5px] text-text-faint">查看账户 →</span>
    </button>
  )
}

function StatCard({ label, value, icon: Icon, hint }: { label: string; value: string; icon: LucideIcon; hint: string }) {
  return (
    <div className="rounded-[8px] border border-border bg-bg-elev px-3.5 py-3">
      <div className="flex items-center gap-1.5 text-[11px] text-text-faint">
        <Icon size={12} />
        {label}
      </div>
      <div className="mono mt-1.5 text-[20px] font-semibold tracking-[-0.02em] text-text">{value}</div>
      <div className="mt-0.5 text-[10.5px] text-text-faint">{hint}</div>
    </div>
  )
}

function CodexCard({ account, now, onOpen }: { account: QuotaCenterAccount | null; now: Date; onOpen: () => void }) {
  if (!account) {
    return (
      <div className="rounded-[9px] border border-border bg-bg-elev p-3.5">
        <div className="flex items-center gap-2">
          <Sparkles size={15} className="text-violet" />
          <span className="text-[13px] font-semibold text-text">Codex 订阅</span>
        </div>
        <div className="mt-3 text-[12px] text-text-muted">尚未接入 Codex 账号。接入后此处显示 5 小时窗口 / 每周窗口的剩余百分比与重置倒计时。</div>
        <button type="button" className="btn btn-sm mt-3" onClick={onOpen}>
          查看账户
        </button>
      </div>
    )
  }
  const { fiveHour, weekly } = findCodexWindows(account)
  const credit = creditBlocks(account)[0] ?? null
  return (
    <div className="flex flex-col rounded-[9px] border border-border bg-bg-elev p-3.5">
      <div className="flex items-center gap-2">
        <Sparkles size={15} className="shrink-0 text-violet" />
        <div className="min-w-0 flex-1">
          <div className="truncate text-[13px] font-semibold text-text">Codex 订阅 · {account.label}</div>
          <div className="truncate text-[10.5px] text-text-faint">{account.provider_name} · {account.status_detail || account.status}</div>
        </div>
        <SourceBadge state={account.source_state} />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2">
        <div className="rounded-[7px] border border-border bg-bg p-2.5">
          <div className="flex items-center gap-1 text-[11px] text-text-muted">
            <Timer size={11} />5 小时窗口
          </div>
          <div className={clsx('mono mt-1 text-[18px] font-semibold', pctClass(windowRemainingPercent(fiveHour ?? { key: '5h', label: '', supported: false, reported: false, remaining_percent: null, resets_at: null })))}>
            {fiveHour && windowRemainingPercent(fiveHour) !== null ? formatPercent(windowRemainingPercent(fiveHour)) : '未上报'}
          </div>
          <div className="mt-1 text-[10.5px] text-text-faint">
            {fiveHour?.resets_at ? `重置 ${countdownTo(fiveHour.resets_at, now) || '即将'}` : '重置时间未知'}
          </div>
        </div>
        <div className="rounded-[7px] border border-border bg-bg p-2.5">
          <div className="flex items-center gap-1 text-[11px] text-text-muted">
            <CalendarClock size={11} />每周窗口
          </div>
          <div className="mono mt-1 text-[18px] font-semibold text-text">
            {weekly && windowRemainingPercent(weekly) !== null ? formatPercent(windowRemainingPercent(weekly)) : '未上报'}
          </div>
          <div className="mt-1 text-[10.5px] text-text-faint">
            {weekly?.resets_at ? `重置 ${countdownTo(weekly.resets_at, now) || '即将'}` : '重置时间未知'}
          </div>
        </div>
      </div>
      <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-faint">
        {credit?.remaining !== null && credit?.remaining !== undefined && (
          <span className="text-text-muted">
            可用重置权益 <span className="mono text-text">{credit.reset_credits_available ?? credit.remaining} 次</span>
          </span>
        )}
        {account.limit !== null && account.remaining !== null && (
          <span>最近同步窗口：{formatNumber(account.remaining)} / {formatNumber(account.limit)} {account.unit}</span>
        )}
        {account.last_sync_at && <span>最后同步 {formatDateTime(account.last_sync_at)}</span>}
      </div>
      {account.last_sync_error && <div className="mt-1.5 text-[11px] text-warn">最近同步失败：{account.last_sync_error}</div>}
      <div className="mt-3 flex items-center justify-between">
        <span className="text-[11px] text-text-faint">{account.source_detail}</span>
        <button type="button" className="btn btn-sm" onClick={onOpen}>
          查看详情
        </button>
      </div>
    </div>
  )
}

function pctClass(pct: number | null): string {
  if (pct === null) return 'text-text-faint'
  if (pct <= 0) return 'text-danger'
  if (pct <= 15) return 'text-warn'
  return 'text-text'
}

function WorkbuddyCard({ account, onOpen }: { account: QuotaCenterAccount | null; onOpen: () => void }) {
  if (!account) {
    return (
      <div className="rounded-[9px] border border-border bg-bg-elev p-3.5">
        <div className="flex items-center gap-2">
          <Coins size={15} className="text-warn" />
          <span className="text-[13px] font-semibold text-text">WorkBuddy 积分</span>
        </div>
        <div className="mt-3 text-[12px] text-text-muted">尚未接入 WorkBuddy 账号。接入后将显示剩余与已消耗积分、积分包、赠送与到期情况。</div>
        <button type="button" className="btn btn-sm mt-3" onClick={onOpen}>
          查看账户
        </button>
      </div>
    )
  }
  const credits = creditBlocks(account)
  const hasBalance = account.remaining !== null
  return (
    <div className="flex flex-col rounded-[9px] border border-border bg-bg-elev p-3.5">
      <div className="flex items-center gap-2">
        <Coins size={15} className="shrink-0 text-warn" />
        <div className="min-w-0 flex-1">
          <div className="truncate text-[13px] font-semibold text-text">WorkBuddy 积分 · {account.label}</div>
          <div className="truncate text-[10.5px] text-text-faint">{account.provider_name} · {account.status_detail || account.status}</div>
        </div>
        <SourceBadge state={account.source_state} />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2">
        <div className="rounded-[7px] border border-border bg-bg p-2.5">
          <div className="text-[11px] text-text-muted">剩余积分</div>
          <div className="mono mt-1 text-[18px] font-semibold text-text">{hasBalance ? formatNumber(account.remaining) : '未知'}</div>
        </div>
        <div className="rounded-[7px] border border-border bg-bg p-2.5">
          <div className="text-[11px] text-text-muted">已消耗积分</div>
          <div className="mono mt-1 text-[18px] font-semibold text-text">{formatNumber(account.used)}</div>
        </div>
      </div>
      {account.limit !== null && (
        <div className="mt-2">
          <div className="flex items-center justify-between text-[11px] text-text-faint">
            <span>套餐额度上限</span>
            <span className="mono">{formatNumber(account.limit)} {account.unit}</span>
          </div>
          <QuotaProgress ratio={account.limit > 0 ? Math.max(0, Math.min(1, (account.remaining ?? 0) / account.limit)) : 0} />
        </div>
      )}
      {credits.length > 0 && (
        <div className="mt-2.5 space-y-1">
          {credits.map((b) => (
            <div key={b.block_key} className="flex items-center gap-2 text-[11px]">
              <span className="text-text-muted">{b.label}</span>
              <span className="mono text-text">
                {b.remaining !== null ? `${formatNumber(b.remaining)} ${b.unit}` : '未知'}
              </span>
              {b.expires_at && (
                <span className="ml-auto flex items-center gap-1 text-warn">
                  <CalendarClock size={10} />
                  到期 {countdownTo(b.expires_at) || '已到期'}
                </span>
              )}
              <SourceBadge state={b.source_state} />
            </div>
          ))}
        </div>
      )}
      <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-text-faint">
        <span>积分包 / 赠送 / 免费模型额度：{account.windows.length === 0 && !account.get_usage_supported ? '平台不支持实时查询' : '按平台实际能力显示'}</span>
        {account.last_sync_at && <span>最后同步 {formatDateTime(account.last_sync_at)}</span>}
      </div>
      {account.last_sync_error && <div className="mt-1.5 text-[11px] text-warn">最近同步失败：{account.last_sync_error}</div>}
      <div className="mt-3 flex items-center justify-between">
        <span className="text-[11px] text-text-faint">{account.source_detail}</span>
        <button type="button" className="btn btn-sm" onClick={onOpen}>
          查看详情
        </button>
      </div>
    </div>
  )
}

function OtherPlatformsCard({ accounts, now, onOpen }: { accounts: QuotaCenterAccount[]; now: Date; onOpen: () => void }) {
  const others = accounts.filter((a) => a.provider_kind !== 'codex' && a.provider_kind !== 'workbuddy')
  return (
    <div className="flex flex-col rounded-[9px] border border-border bg-bg-elev p-3.5">
      <div className="flex items-center gap-2">
        <Gauge size={15} className="shrink-0 text-info" />
        <div className="min-w-0 flex-1">
          <div className="text-[13px] font-semibold text-text">其他平台</div>
          <div className="text-[10.5px] text-text-faint">按平台实际计量方式显示；未提供实时查询的平台明确标注</div>
        </div>
        <span className="mono text-[11px] text-text-faint">{others.length} 个账号</span>
      </div>
      {others.length === 0 ? (
        <div className="mt-3 text-[12px] text-text-muted">没有其他平台账号。</div>
      ) : (
        <div className="mt-2.5 space-y-1.5">
          {others.slice(0, 5).map((a) => (
            <div key={a.account_id} className="flex items-center gap-2 rounded-[6px] border border-border bg-bg px-2 py-1.5">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: a.is_mock ? 'var(--mock)' : 'var(--accent)' }} />
              <span className="min-w-0 flex-1 truncate text-[12px] text-text">{a.label}</span>
              <span className="shrink-0 text-[10.5px] text-text-faint">{a.provider_name}</span>
              <SourceBadge state={a.source_state} />
              <span className="mono shrink-0 text-[11px] text-text-muted">
                {a.unknown ? '未知' : a.remaining !== null ? `${formatNumber(a.remaining)} ${a.unit}` : '—'}
              </span>
            </div>
          ))}
          {others.length > 5 && <div className="text-[10.5px] text-text-faint">还有 {others.length - 5} 个账号…</div>}
        </div>
      )}
      <div className="mt-3 flex items-center justify-between">
        <span className="text-[11px] text-text-faint">{now.toLocaleTimeString('zh-CN', { hour12: false })} 更新</span>
        <button type="button" className="btn btn-sm" onClick={onOpen}>
          查看全部
        </button>
      </div>
    </div>
  )
}

function QuotaProgress({ ratio }: { ratio: number }) {
  return (
    <div className="mt-1.5 h-[5px] overflow-hidden rounded-full bg-bg-elev2">
      <div className={clsx('h-full rounded-full', ratio <= 0.15 ? 'bg-danger' : ratio <= 0.35 ? 'bg-warn' : 'bg-accent')} style={{ width: `${Math.max(2, ratio * 100)}%` }} />
    </div>
  )
}
