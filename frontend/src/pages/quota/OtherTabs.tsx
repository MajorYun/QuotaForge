import { useMemo, useRef, useState } from 'react'
import { useVirtualizer } from '@tanstack/react-virtual'
import clsx from 'clsx'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  CalendarClock,
  ChevronDown,
  Clock,
  RefreshCw,
  RotateCcw,
  Search,
  TrendingUp,
  Zap,
} from 'lucide-react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { formatDateTime, formatPercent } from '../../lib/quotaUtils'
import type { QuotaCenterAccount, QuotaDetailRecord, QuotaSnapshot, QuotaTrendPoint } from '../../lib/types'
import { formatCompact, formatCost, formatNumber, formatRelative } from '../../lib/format'
import { EmptyState, ErrorState } from '../../components/ui/primitives'

// ---------------------------------------------------------------------------
// Trend tab
// ---------------------------------------------------------------------------
export function TrendTab({ trend, now }: { trend: QuotaTrendPoint[]; now: Date }) {
  const [metric, setMetric] = useState<'records' | 'credits' | 'cost_usd' | 'tokens'>('credits')
  if (!trend.length) {
    return <EmptyState icon={<TrendingUp size={20} />} title="暂无历史趋势" description="后端还没有用量记录。产生用量后，这里会按天显示记录数、积分与 Token 趋势。" />
  }
  // The backend only returns days that have records. Fill the calendar gaps between the first
  // and last day with explicit zeros so a single day is not stretched across the whole chart.
  const byDate = new Map(trend.map((t) => [t.date, t]))
  const filled: QuotaTrendPoint[] = []
  if (trend.length === 1) {
    // The backend only returns days with records. A single day is padded to a 7-day window so the
    // bar is not stretched across the entire chart and still reads as "one day of data".
    const only = trend[0]
    const end = new Date(`${only.date}T00:00:00Z`)
    const start = new Date(end.getTime() - 6 * 86400000)
    for (let d = new Date(start.getTime()); d.getTime() <= end.getTime(); d.setUTCDate(d.getUTCDate() + 1)) {
      const day = d.toISOString().slice(0, 10)
      filled.push(day === only.date ? only : { date: day, records: 0, credits: 0, cost_usd: null, tokens_total: 0, estimated: 0, simulated: 0 })
    }
  } else {
    const cursor = new Date(`${trend[0].date}T00:00:00Z`)
    const last = new Date(`${trend[trend.length - 1].date}T00:00:00Z`)
    while (cursor.getTime() <= last.getTime() && filled.length < 400) {
      const day = cursor.toISOString().slice(0, 10)
      filled.push(byDate.get(day) ?? { date: day, records: 0, credits: 0, cost_usd: null, tokens_total: 0, estimated: 0, simulated: 0 })
      cursor.setUTCDate(cursor.getUTCDate() + 1)
    }
    for (const t of trend) if (!filled.some((f) => f.date === t.date)) filled.push(t)
  }
  const series = filled.sort((a, b) => a.date.localeCompare(b.date))
  const values = series.map((t) => (metric === 'tokens' ? t.tokens_total : metric === 'cost_usd' ? t.cost_usd ?? 0 : (t[metric] as number)))
  const max = Math.max(1, ...values)
  const total = values.reduce((s, v) => s + v, 0)
  const last7 = values.slice(-7)
  const prev7 = values.slice(-14, -7)
  const avgLast = last7.length ? last7.reduce((s, v) => s + v, 0) / last7.length : 0
  const avgPrev = prev7.length ? prev7.reduce((s, v) => s + v, 0) / prev7.length : 0
  const deltaPct = avgPrev > 0 ? ((avgLast - avgPrev) / avgPrev) * 100 : null

  const metrics: Array<{ key: typeof metric; label: string }> = [
    { key: 'credits', label: '积分' },
    { key: 'tokens', label: 'Token' },
    { key: 'records', label: '记录数' },
    { key: 'cost_usd', label: '美元费用' },
  ]

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="segmented" role="group" aria-label="趋势指标">
          {metrics.map((m) => (
            <button key={m.key} type="button" data-active={metric === m.key} aria-pressed={metric === m.key} onClick={() => setMetric(m.key)}>
              {m.label}
            </button>
          ))}
        </div>
        <span className="ml-auto text-[11px] text-text-faint">按天聚合 · 有记录 {trend.length} 天 / 区间 {series.length} 天 · 当前时间 {now.toLocaleTimeString('zh-CN', { hour12: false })}</span>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-[8px] border border-border bg-bg-elev px-3.5 py-3">
          <div className="text-[11px] text-text-faint">区间合计</div>
          <div className="mono mt-1 text-[19px] font-semibold text-text">
            {metric === 'cost_usd' ? formatCost(total) : formatCompact(total)} {metric === 'tokens' ? 'tokens' : metric === 'records' ? '条' : metric === 'credits' ? '积分' : ''}
          </div>
        </div>
        <div className="rounded-[8px] border border-border bg-bg-elev px-3.5 py-3">
          <div className="text-[11px] text-text-faint">近 7 天日均</div>
          <div className="mono mt-1 text-[19px] font-semibold text-text">{metric === 'cost_usd' ? formatCost(avgLast) : formatCompact(avgLast)}</div>
        </div>
        <div className="rounded-[8px] border border-border bg-bg-elev px-3.5 py-3">
          <div className="text-[11px] text-text-faint">较前 7 天</div>
          <div className={clsx('mono mt-1 flex items-center gap-1 text-[19px] font-semibold', deltaPct === null ? 'text-text-faint' : deltaPct > 0 ? 'text-warn' : 'text-success')}>
            {deltaPct === null ? '—' : (
              <>
                {deltaPct > 0 ? <ArrowUpRight size={16} /> : <ArrowDownRight size={16} />}
                {Math.abs(deltaPct).toFixed(1)}%
              </>
            )}
          </div>
        </div>
      </div>

      <div className="rounded-[9px] border border-border bg-bg-elev p-3.5">
        <div className="flex h-[200px] items-end gap-[3px]" role="img" aria-label="按天趋势柱状图">
          {series.map((t, i) => {
            const v = values[i]
            const empty = t.records === 0
            // A day without records keeps a dashed baseline instead of a fake zero-height bar.
            const h = empty ? 0 : Math.max(4, (v / max) * 100)
            const estimated = t.estimated + t.simulated > t.records * 0.5
            return (
              <div
                key={t.date}
                className="group relative flex h-full min-w-0 flex-1 items-end"
                title={`${t.date}：${metric === 'cost_usd' ? formatCost(v) : formatCompact(v)}（${t.records} 条，估算 ${t.estimated}，模拟 ${t.simulated}）`}
              >
                {empty ? (
                  <div className="w-full border-t border-dashed border-border" />
                ) : (
                  <div
                    className={clsx(
                      'mx-auto w-full max-w-[56px] rounded-t-[2px] transition-opacity',
                      estimated ? 'bg-mock opacity-60 group-hover:opacity-100' : 'bg-accent opacity-70 group-hover:opacity-100',
                    )}
                    style={{ height: `${h}%` }}
                  />
                )}
              </div>
            )
          })}
        </div>
        <div className="mt-1.5 flex items-center justify-between text-[10px] text-text-faint">
          <span>{series[0]?.date}</span>
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-2 w-2 rounded-sm bg-accent opacity-70" /> 实际
            <span className="ml-2 inline-block h-2 w-2 rounded-sm bg-mock opacity-60" /> 估算/模拟为主
            <span className="ml-2 inline-block h-2 w-2 border-t border-dashed border-text-faint" /> 无记录
          </span>
          <span>{series[series.length - 1]?.date}</span>
        </div>
      </div>

      {/* table */}
      <div className="overflow-hidden rounded-[9px] border border-border bg-bg-elev">
        <table className="qf-table">
          <thead>
            <tr>
              <th>日期</th>
              <th className="w-[90px]">记录数</th>
              <th className="w-[100px]">积分</th>
              <th className="w-[110px]">Token</th>
              <th className="w-[100px]">美元</th>
              <th className="w-[90px]">估算</th>
              <th className="w-[90px]">模拟</th>
            </tr>
          </thead>
          <tbody>
            {[...series].reverse().map((t) => (
              <tr key={t.date} className={t.records === 0 ? 'opacity-55' : undefined}>
                <td className="mono">{t.date}</td>
                <td className="mono">{formatNumber(t.records)}</td>
                <td className="mono">{formatCompact(t.credits)}</td>
                <td className="mono">{formatCompact(t.tokens_total)}</td>
                <td className="mono">{t.cost_usd !== null ? formatCost(t.cost_usd) : '—'}</td>
                <td className="mono text-warn">{t.estimated || '—'}</td>
                <td className="mono text-mock">{t.simulated || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Records tab (virtualized, filterable)
// ---------------------------------------------------------------------------
export function RecordsTab({ defaultProjectId }: { defaultProjectId: number | null }) {
  const [platformId, setPlatformId] = useState('')
  const [accountId, setAccountId] = useState('')
  const [modelId, setModelId] = useState('')
  const [agentKey, setAgentKey] = useState('')
  const [projectId, setProjectId] = useState(defaultProjectId ? String(defaultProjectId) : '')
  const [days, setDays] = useState('')
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(300)

  const params = useMemo(
    () => ({
      platform_id: platformId || undefined,
      account_id: accountId || undefined,
      model_id: modelId || undefined,
      agent_key: agentKey || undefined,
      project_id: projectId || undefined,
      days: days || undefined,
      q: query.trim() || undefined,
      limit,
    }),
    [platformId, accountId, modelId, agentKey, projectId, days, query, limit],
  )
  const detail = useQuery({
    queryKey: ['quota-detail', params],
    queryFn: () => api.quotaDetail(params as Record<string, string | number | undefined>),
    staleTime: 5000,
  })
  const filters = detail.data?.filters
  const records = detail.data?.records ?? []
  const scrollRef = useRef<HTMLDivElement>(null)
  const virtualizer = useVirtualizer({
    count: records.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 40,
    overscan: 10,
  })
  const hasFilters = platformId || accountId || modelId || agentKey || projectId || days || query.trim()

  const reset = () => {
    setPlatformId('')
    setAccountId('')
    setModelId('')
    setAgentKey('')
    setProjectId('')
    setDays('')
    setQuery('')
  }

  if (detail.isLoading && !detail.data) return <div className="text-[12px] text-text-muted">正在读取用量明细…</div>
  if (detail.isError) return <ErrorState title="无法读取用量明细" message={errorMessage(detail.error)} onRetry={() => void detail.refetch()} compact />

  return (
    <div className="flex min-h-0 flex-col">
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        <div className="relative">
          <Search size={12} className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-text-faint" />
          <input className="input h-7 w-[200px] pl-7 text-[12px]" placeholder="搜索任务、模型、备注…" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="搜索明细" />
        </div>
        <select className="select h-7 w-[130px] text-[12px]" value={platformId} onChange={(e) => { setPlatformId(e.target.value); setAccountId(''); setModelId('') }} aria-label="按平台筛选">
          <option value="">全部平台</option>
          {filters?.platforms.map((p) => (
            <option key={p.id} value={p.id}>{p.name}</option>
          ))}
        </select>
        <select className="select h-7 w-[150px] text-[12px]" value={accountId} onChange={(e) => setAccountId(e.target.value)} aria-label="按账户筛选">
          <option value="">全部账户</option>
          {filters?.accounts.filter((a) => !platformId || a.provider_id === Number(platformId)).map((a) => (
            <option key={a.id} value={a.id}>{a.label}</option>
          ))}
        </select>
        <select className="select h-7 w-[150px] text-[12px]" value={modelId} onChange={(e) => setModelId(e.target.value)} aria-label="按模型筛选">
          <option value="">全部模型</option>
          {filters?.models.filter((m) => !platformId || m.provider_id === Number(platformId)).map((m) => (
            <option key={m.id} value={m.id}>{m.name || m.key}</option>
          ))}
        </select>
        <select className="select h-7 w-[140px] text-[12px]" value={agentKey} onChange={(e) => setAgentKey(e.target.value)} aria-label="按 Agent 筛选">
          <option value="">全部 Agent</option>
          {filters?.roles.map(([key, label]) => (
            <option key={key} value={key}>{label}</option>
          ))}
        </select>
        <select className="select h-7 w-[130px] text-[12px]" value={projectId} onChange={(e) => setProjectId(e.target.value)} aria-label="按项目筛选">
          <option value="">全部项目</option>
          {filters?.projects.map((p) => (
            <option key={p.id} value={p.id}>{p.name}</option>
          ))}
        </select>
        <select className="select h-7 w-[120px] text-[12px]" value={days} onChange={(e) => setDays(e.target.value)} aria-label="按时间筛选">
          <option value="">全部时间</option>
          <option value="1">最近 1 天</option>
          <option value="7">最近 7 天</option>
          <option value="30">最近 30 天</option>
          <option value="90">最近 90 天</option>
        </select>
        {hasFilters && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={reset}>
            <RotateCcw size={12} />
            清除筛选
          </button>
        )}
        <span className="ml-auto flex items-center gap-1.5 text-[11px] text-text-faint">
          <Clock size={11} />
          匹配 {detail.data?.total_matched ?? 0} 条{detail.data?.truncated ? `，显示前 ${records.length} 条` : ''}
        </span>
      </div>

      {records.length === 0 ? (
        <EmptyState icon={<Search size={18} />} title="没有匹配的用量记录" description="调整筛选条件，或等待任务产生用量。" action={hasFilters ? <button type="button" className="btn btn-sm" onClick={reset}>清除筛选</button> : undefined} className="!py-10" />
      ) : (
        <div ref={scrollRef} className="scroll-area h-[calc(100vh-320px)] min-h-[240px] overflow-auto rounded-[8px] border border-border bg-bg-elev">
          <div className="sticky top-0 z-[2] grid grid-cols-[120px_1.4fr_1fr_1fr_1fr_86px_86px_86px_74px] items-center gap-2 border-b border-border bg-bg-elev2 px-3 py-2 text-[10.5px] font-semibold uppercase tracking-[0.06em] text-text-faint">
            <span>时间</span>
            <span>任务 / 项目</span>
            <span>账户 / 平台</span>
            <span>模型</span>
            <span>Agent</span>
            <span className="text-right">输入</span>
            <span className="text-right">输出</span>
            <span className="text-right">积分/费用</span>
            <span>来源</span>
          </div>
          <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
            {virtualizer.getVirtualItems().map((vi) => {
              const r = records[vi.index]
              return (
                <div
                  key={vi.key}
                  className="absolute left-0 top-0 grid w-full grid-cols-[120px_1.4fr_1fr_1fr_1fr_86px_86px_86px_74px] items-center gap-2 border-b border-border px-3 py-1.5 text-[11.5px] hover:bg-bg-hover"
                  style={{ height: vi.size, transform: `translateY(${vi.start}px)` }}
                >
                  <span className="mono truncate text-[10.5px] text-text-faint" title={r.recorded_at}>{formatRelative(r.recorded_at)}</span>
                  <span className="min-w-0">
                    <span className="block truncate text-text" title={r.task_title ?? ''}>{r.task_title ?? (r.task_id ? `T-${r.task_id}` : '—')}</span>
                    <span className="block truncate text-[10px] text-text-faint">{r.project_name ?? '—'}</span>
                  </span>
                  <span className="min-w-0">
                    <span className="block truncate text-text">{r.account_label ?? (r.account_id ? `#${r.account_id}` : '—')}</span>
                    <span className="block truncate text-[10px] text-text-faint">{r.provider_name ?? ''}{r.is_mock ? ' · 模拟' : ''}</span>
                  </span>
                  <span className="mono min-w-0 truncate text-text-muted" title={r.model_key ?? ''}>{r.model_key ?? '—'}</span>
                  <span className="min-w-0 truncate text-text-muted">{r.agent_name ?? r.agent_key ?? '—'}</span>
                  <span className="mono text-right text-text-muted">{r.tokens_in ? formatCompact(r.tokens_in) : '—'}</span>
                  <span className="mono text-right text-text-muted">{r.tokens_out ? formatCompact(r.tokens_out) : '—'}</span>
                  <span className="mono text-right text-text">
                    {r.credits ? formatCompact(r.credits) : r.cost_usd !== null ? formatCost(r.cost_usd) : '—'}
                    {r.credits > 0 && r.unit && <span className="block text-[10px] text-text-faint">{r.unit}</span>}
                  </span>
                  <span className="flex flex-wrap gap-1">
                    <RecordSource record={r} />
                  </span>
                </div>
              )
            })}
          </div>
        </div>
      )}
      <div className="mt-1.5 text-[10.5px] text-text-faint">
        明细来自后端真实用量记录；每行标注来源：官方上报 / 估算 / 模拟 / 手动。列表采用虚拟滚动，大数据量也保持流畅。
      </div>
    </div>
  )
}

function RecordSource({ record }: { record: QuotaDetailRecord }) {
  const src = record.source
  const label = src === 'simulated' ? '模拟' : src === 'manual' ? '手动' : record.is_estimated || src === 'estimated' ? '估算' : src === 'provider_reported' ? '官方' : src
  const cls = src === 'simulated' ? 'badge-mock' : src === 'manual' ? 'badge-info' : record.is_estimated || src === 'estimated' ? 'badge-warn' : 'badge-success'
  return (
    <span className={clsx('badge', cls)} title={record.note || src}>
      {label}
    </span>
  )
}

// ---------------------------------------------------------------------------
// Snapshots tab
// ---------------------------------------------------------------------------
export function SnapshotsTab({ accounts }: { accounts: QuotaCenterAccount[] }) {
  const queryClient = useQueryClient()
  const { toast } = useAppState()
  const [accountId, setAccountId] = useState<string>('')
  const snapshots = useQuery({
    queryKey: ['quota-snapshots', accountId || 'all'],
    queryFn: () => api.quotaSnapshots(accountId ? { account_id: Number(accountId), limit: 200 } : { limit: 200 }),
    staleTime: 5000,
  })
  const [syncing, setSyncing] = useState(false)

  const resync = async () => {
    setSyncing(true)
    try {
      const res = await api.syncQuotas(accountId ? Number(accountId) : undefined)
      const failed = res.results.filter((r) => !r.ok)
      toast(failed.length ? 'warning' : 'success', failed.length ? `已同步 ${res.results.length - failed.length} 个账号，${failed.length} 个失败` : '已触发额度同步', failed.map((f) => `${f.label ?? f.account_id}：${f.message ?? f.reason ?? ''}`).join('；') || undefined)
      void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
      void queryClient.invalidateQueries({ queryKey: ['quota-snapshots'] })
    } catch (err) {
      toast('error', '同步失败', errorMessage(err))
    } finally {
      setSyncing(false)
    }
  }

  const items = snapshots.data?.items ?? []

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <select className="select h-7 w-[200px] text-[12px]" value={accountId} onChange={(e) => setAccountId(e.target.value)} aria-label="按账户筛选快照">
          <option value="">全部账号</option>
          {accounts.map((a) => (
            <option key={a.account_id} value={a.account_id}>{a.label}</option>
          ))}
        </select>
        <button type="button" className="btn btn-sm" onClick={() => void resync()} disabled={syncing}>
          <RefreshCw size={12} className={syncing ? 'animate-spin' : ''} />
          同步并生成快照
        </button>
        <span className="ml-auto text-[11px] text-text-faint">保留最近 {items.length} 条额度快照 · 快照在每次同步/手动修改额度块时生成</span>
      </div>

      {snapshots.isLoading ? (
        <div className="text-[12px] text-text-muted">正在读取快照…</div>
      ) : snapshots.isError ? (
        <ErrorState title="无法读取额度快照" message={errorMessage(snapshots.error)} onRetry={() => void snapshots.refetch()} compact />
      ) : items.length === 0 ? (
        <EmptyState icon={<Zap size={20} />} title="还没有额度快照" description="每次同步官方额度或手动修改额度块时，后端会保存一份快照用于追溯额度变化。" />
      ) : (
        <div className="space-y-1.5">
          {items.map((s: QuotaSnapshot) => (
            <SnapshotRow key={s.id} snapshot={s} accounts={accounts} />
          ))}
        </div>
      )}
    </div>
  )
}

function SnapshotRow({ snapshot, accounts }: { snapshot: QuotaSnapshot; accounts: QuotaCenterAccount[] }) {
  const [open, setOpen] = useState(false)
  const account = accounts.find((a) => a.account_id === snapshot.account_id)
  const sourceLabel = snapshot.source === 'official' ? '官方' : snapshot.source === 'manual' ? '手动' : snapshot.source === 'estimated' ? '估算' : snapshot.source === 'simulated' ? '模拟' : snapshot.source
  return (
    <div className="rounded-[7px] border border-border bg-bg-elev">
      <button type="button" className="flex w-full items-center gap-2 px-2.5 py-2 text-left" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <CalendarClock size={12} className="shrink-0 text-text-faint" />
        <span className="mono shrink-0 text-[11px] text-text-muted">{formatDateTime(snapshot.captured_at)}</span>
        <span className="min-w-0 flex-1 truncate text-[12px] text-text">{account?.label ?? `账号 #${snapshot.account_id}`}</span>
        {snapshot.block_key && <span className="mono shrink-0 rounded-[3px] bg-bg-elev2 px-1.5 py-[1px] text-[10px] text-text-faint">{snapshot.block_key}</span>}
        <span className={clsx('badge shrink-0', sourceLabel === '官方' ? 'badge-success' : sourceLabel === '手动' ? 'badge-info' : sourceLabel === '模拟' ? 'badge-mock' : 'badge-warn')}>{sourceLabel}</span>
        <ChevronDown size={12} className={clsx('shrink-0 text-text-faint transition-transform', open && 'rotate-180')} />
      </button>
      {open && (
        <pre className="mono max-h-[200px] overflow-auto border-t border-border px-2.5 py-2 text-[10.5px] leading-relaxed text-text-muted">
          {JSON.stringify(snapshot.data, null, 2)}
        </pre>
      )}
    </div>
  )
}

// keep imports referenced
void formatPercent
void AlertTriangle
