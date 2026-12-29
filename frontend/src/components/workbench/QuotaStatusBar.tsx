import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ChevronDown,
  Coins,
  Gauge,
  RefreshCw,
  Sparkles,
  Timer,
  TrendingDown,
} from 'lucide-react'
import clsx from 'clsx'
import { useQuotaCenter, useSyncQuotas } from '../../lib/queries'
import { errorMessage, api } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useNow } from '../../lib/hooks'
import {
  countdownTo,
  creditBlocks,
  findCodexWindows,
  formatDateTime,
  formatPercent,
  pickCodexAccount,
  pickWorkbuddyAccount,
  windowRemainingPercent,
} from '../../lib/quotaUtils'
import { InlineLoading } from '../ui/primitives'

/**
 * Global quota bar: always visible above the status bar.
 * Shows Codex 5h/weekly remaining percentage, WorkBuddy remaining credits, and quota alerts from the
 * backend's unified quota center. Clicking a chip opens the Quota Center detail route.
 * Missing data is shown as "未接入 / 未知" — never invented numbers.
 */
export function QuotaStatusBar() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { toast } = useAppState()
  const now = useNow(15000)
  const [expanded, setExpanded] = useState(false)
  const center = useQuotaCenter()
  const sync = useSyncQuotas()

  const data = center.data
  const codex = useMemo(() => (data ? pickCodexAccount(data.accounts) : null), [data])
  const workbuddy = useMemo(() => (data ? pickWorkbuddyAccount(data.accounts) : null), [data])
  const codexWindows = codex ? findCodexWindows(codex) : { fiveHour: null, weekly: null }
  const wbCredits = workbuddy ? creditBlocks(workbuddy) : []
  const alerts = data?.alerts ?? []
  const dangerCount = alerts.filter((a) => a.level === 'danger').length
  const warnCount = alerts.filter((a) => a.level === 'warn').length

  const refresh = async () => {
    try {
      const result = await sync.mutateAsync(undefined)
      const failed = result.results.filter((r) => !r.ok)
      const okCount = result.results.length - failed.length
      toast(
        failed.length ? 'warning' : 'success',
        failed.length ? `已同步 ${okCount} 个账号，${failed.length} 个未能同步` : `已刷新额度（同步 ${okCount} 个账号）`,
        failed.length ? failed.map((f) => `${f.label ?? f.account_id}：${f.message ?? f.reason ?? ''}`).join('；') : undefined,
      )
      void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
    } catch (error) {
      toast('error', '刷新额度失败', errorMessage(error))
      void api.quotaCenter().catch(() => undefined)
    }
  }

  const syncTime = data?.generated_at

  return (
    <div data-testid="quota-status-bar" className="relative z-20 flex h-[30px] shrink-0 items-center gap-1 border-t border-border bg-bg-elev px-2.5 text-[11.5px]">
      <div className="flex shrink-0 items-center gap-1.5 pr-2 text-text-muted">
        <Gauge size={13} className="text-accent-strong" />
        <span className="font-medium text-text">额度</span>
      </div>

      {center.isLoading && (
        <span className="flex items-center gap-1.5 text-text-faint">
          <InlineLoading label="读取额度中心…" />
        </span>
      )}

      {center.isError && (
        <button
          type="button"
          onClick={() => void center.refetch()}
          className="flex items-center gap-1.5 rounded px-1.5 py-0.5 text-danger hover:bg-danger-soft"
          title={errorMessage(center.error)}
        >
          <AlertTriangle size={12} />
          额度中心读取失败（点击重试）
        </button>
      )}

      {data && (
        <>
          {/* ---- Codex subscription windows ---- */}
          <button
            type="button"
            onClick={() => navigate('/quota')}
            className="group flex h-[22px] shrink-0 items-center gap-1.5 rounded-[5px] border border-border bg-bg px-2 text-text-muted transition-colors hover:border-border-strong hover:text-text"
            title={
              codex
                ? `Codex · ${codex.label}：五小时 / 每周窗口（${codex.source_detail}）`
                : '尚未添加 Codex 账号（点击进入统一额度中心）'
            }
          >
            <Sparkles size={11} className="text-violet" />
            <span className="font-medium text-text">Codex</span>
            {!codex ? (
              <span className="text-text-faint">未接入</span>
            ) : (
              <>
                {(['fiveHour', 'weekly'] as const).map((slot) => {
                  const w = codexWindows[slot]
                  const label = slot === 'fiveHour' ? '5h' : '周'
                  const pct = w ? windowRemainingPercent(w) : null
                  return (
                    <span key={slot} className="flex items-center gap-1">
                      <span className="text-text-faint">{label}</span>
                      <span
                        className={clsx(
                          'mono text-[11px] font-semibold',
                          pct === null
                            ? 'text-text-faint'
                            : pct <= 0
                              ? 'text-danger'
                              : pct <= 15
                                ? 'text-warn'
                                : 'text-text',
                        )}
                      >
                        {pct === null ? '—' : formatPercent(pct)}
                      </span>
                    </span>
                  )
                })}
                {(codexWindows.fiveHour?.resets_at || codexWindows.weekly?.resets_at) && (
                  <span className="flex items-center gap-1 text-text-faint">
                    <Timer size={10} />
                    <span className="mono">
                      {countdownTo(
                        codexWindows.fiveHour?.resets_at ?? codexWindows.weekly?.resets_at,
                        now,
                      ) || '即将重置'}
                    </span>
                  </span>
                )}
              </>
            )}
          </button>

          {/* ---- WorkBuddy credits ---- */}
          <button
            type="button"
            onClick={() => navigate('/quota')}
            className="group flex h-[22px] shrink-0 items-center gap-1.5 rounded-[5px] border border-border bg-bg px-2 text-text-muted transition-colors hover:border-border-strong hover:text-text"
            title={
              workbuddy
                ? `WorkBuddy · ${workbuddy.label}：积分余额（${workbuddy.source_detail}）`
                : '尚未添加 WorkBuddy 账号（点击进入统一额度中心）'
            }
          >
            <Coins size={11} className="text-warn" />
            <span className="font-medium text-text">WorkBuddy</span>
            {!workbuddy ? (
              <span className="text-text-faint">未接入</span>
            ) : wbCredits.length === 0 ? (
              <span className="text-text-faint">余额未知</span>
            ) : (
              <span className="mono text-[11px] font-semibold text-text">
                {wbCredits
                  .map((b) => (b.remaining !== null ? `${b.remaining} ${b.unit}` : '未知'))
                  .join(' + ')}
              </span>
            )}
          </button>

          {/* ---- alerts ---- */}
          {(dangerCount > 0 || warnCount > 0) && (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              className={clsx(
                'flex h-[22px] shrink-0 items-center gap-1.5 rounded-[5px] border px-2 transition-colors',
                dangerCount > 0
                  ? 'border-[color-mix(in_srgb,var(--danger)_35%,transparent)] bg-danger-soft text-danger'
                  : 'border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft text-warn',
              )}
              aria-expanded={expanded}
              title="查看额度异常提醒"
            >
              <AlertTriangle size={11} />
              <span>
                {dangerCount > 0 ? `${dangerCount} 项额度异常` : `${warnCount} 项额度提醒`}
              </span>
              <ChevronDown size={11} className={clsx('transition-transform', expanded && 'rotate-180')} />
            </button>
          )}
          {alerts.length > 0 && dangerCount === 0 && warnCount === 0 && (
            <button
              type="button"
              onClick={() => navigate('/quota')}
              className="hidden h-[22px] shrink-0 items-center gap-1 rounded-[5px] px-1.5 text-text-faint hover:text-text lg:flex"
              title={alerts.map((a) => `${a.title}：${a.detail}`).join('\n')}
            >
              <TrendingDown size={11} />
              {alerts.length} 条提示
            </button>
          )}

          <span className="ml-auto hidden shrink-0 items-center gap-2 text-[10.5px] text-text-faint md:flex">
            {syncTime && <span title="额度中心生成时间">更新于 {formatDateTime(syncTime)}</span>}
            <button
              type="button"
              onClick={() => void refresh()}
              disabled={sync.isPending}
              className="btn btn-icon h-[22px] w-[22px]"
              aria-label="刷新额度"
              title="刷新额度（调用 /api/quota/sync 同步官方额度）"
            >
              <RefreshCw size={11} className={sync.isPending ? 'animate-spin' : ''} />
            </button>
            <button
              type="button"
              onClick={() => navigate('/quota')}
              className="text-text-faint underline-offset-2 hover:text-text hover:underline"
            >
              额度中心
            </button>
          </span>
        </>
      )}

      {expanded && data && (
        <div className="absolute bottom-full left-2.5 z-50 mb-1 w-[420px] rounded-[8px] border border-border bg-bg-elev2 p-2 shadow-pop">
          <div className="mb-1 flex items-center justify-between px-1">
            <span className="eyebrow">额度提醒</span>
            <button
              type="button"
              className="text-[11px] text-text-faint hover:text-text"
              onClick={() => {
                setExpanded(false)
                navigate('/quota')
              }}
            >
              打开额度中心
            </button>
          </div>
          <ul className="max-h-[240px] space-y-1 overflow-auto">
            {alerts.map((a, i) => (
              <li key={`${a.account_id}-${i}`} className="flex gap-2 rounded-[6px] bg-bg px-2 py-1.5">
                <span
                  className={clsx(
                    'mt-[5px] h-[6px] w-[6px] shrink-0 rounded-full',
                    a.level === 'danger' ? 'bg-danger' : a.level === 'warn' ? 'bg-warn' : 'bg-info',
                  )}
                />
                <div className="min-w-0">
                  <div className="text-[12px] font-medium text-text">{a.title}</div>
                  <div className="text-[11px] leading-relaxed text-text-muted">{a.detail}</div>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
