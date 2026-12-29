import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  Bot,
  Cable,
  Calculator,
  CheckCircle2,
  FlaskConical,
  Gauge,
  KeyRound,
  Plus,
  RefreshCw,
  RotateCcw,
  TrendingUp,
  X,
  Zap,
} from 'lucide-react'
import { useAccounts, useProjects, useProviders, useTeams, useUsageRecords, useUsageSummary } from '../lib/queries'
import { useAppState } from '../lib/store'
import { api, errorMessage } from '../lib/api'
import type { Account, UsageRecord } from '../lib/types'
import {
  ACCOUNT_QUOTA_TYPE_LABEL,
  REASONING_LABEL,
} from '../lib/status'
import {
  AccountStatusBadge,
  Badge,
  EmptyState,
  ErrorState,
  InlineLoading,
  LoadingBlock,
  QuotaBar,
} from '../components/ui/primitives'
import { Modal } from '../components/ui/Modal'
import {
  formatAmount,
  formatDateTime,
  formatNumber,
  formatQuotaLimit,
  formatRelative,
  quotaSourceLabel,
  sourceLabel,
  unitLabel,
  unitShort,
} from '../lib/format'

type RangeKey = '7d' | '30d' | 'all'
type TableTab = 'project' | 'account' | 'role' | 'records'
type CategoryKey = 'chatgpt' | 'workbuddy' | 'api' | 'mock' | 'other'

const RANGES: Array<{ key: RangeKey; label: string; days: number | null }> = [
  { key: '7d', label: '近 7 天', days: 7 },
  { key: '30d', label: '近 30 天', days: 30 },
  { key: 'all', label: '全部记录', days: null },
]

const CATEGORY_META: Record<CategoryKey, { label: string; description: string; icon: typeof Bot }> = {
  chatgpt: {
    label: 'ChatGPT 订阅额度',
    description: 'Codex 官方登录态下的订阅额度，通常不支持实时查询；未知时不会显示为 0。',
    icon: Bot,
  },
  workbuddy: {
    label: 'WorkBuddy 积分',
    description: 'WorkBuddy / CodeBuddy CLI 官方登录；积分余额以官方控制台为准，可手动维护或补录。',
    icon: Zap,
  },
  api: {
    label: 'API 计费',
    description: 'API Key 计费（Codex API 或兼容接口）；按美元与 Token 分别统计，不与积分相加。',
    icon: KeyRound,
  },
  mock: {
    label: '离线模拟积分',
    description: 'Mock 平台的模拟额度与用量，仅用于离线演示与测试，不代表真实扣费。',
    icon: FlaskConical,
  },
  other: {
    label: '其他平台资源',
    description: '未归入以上类别的平台账号。',
    icon: Cable,
  },
}

const CATEGORY_ORDER: CategoryKey[] = ['chatgpt', 'workbuddy', 'api', 'mock', 'other']

function categoryOf(account: Account): CategoryKey {
  if (account.is_mock || account.provider_kind === 'mock') return 'mock'
  if (account.provider_kind === 'codex') return account.auth_mode === 'chatgpt_login' ? 'chatgpt' : 'api'
  if (account.provider_kind === 'workbuddy') return 'workbuddy'
  if (account.provider_kind === 'openai_compatible') return 'api'
  return 'other'
}

interface UnitBucket {
  unit: string
  records: number
  credits: number
  costSum: number
  hasCost: boolean
  tokensIn: number
  tokensOut: number
  tokensTotal: number
  estimated: number
  simulated: number
  manual: number
  reported: number
  latest: string
}

function emptyBucket(unit: string): UnitBucket {
  return { unit, records: 0, credits: 0, costSum: 0, hasCost: false, tokensIn: 0, tokensOut: 0, tokensTotal: 0, estimated: 0, simulated: 0, manual: 0, reported: 0, latest: '' }
}

function addRecord(bucket: UnitBucket, record: UsageRecord) {
  bucket.records += 1
  bucket.credits += Number(record.credits || 0)
  if (record.cost_usd !== null && record.cost_usd !== undefined) {
    bucket.hasCost = true
    bucket.costSum += Number(record.cost_usd)
  }
  bucket.tokensIn += record.tokens_in
  bucket.tokensOut += record.tokens_out
  bucket.tokensTotal += record.tokens_in + record.tokens_out
  if (record.is_estimated) bucket.estimated += 1
  if (record.source === 'simulated') bucket.simulated += 1
  if (record.source === 'manual') bucket.manual += 1
  if (record.source === 'provider_reported') bucket.reported += 1
  if (record.recorded_at > bucket.latest) bucket.latest = record.recorded_at
}

function primaryValue(bucket: UnitBucket): number | null {
  const unit = bucket.unit.toLowerCase()
  if (unit === 'usd') return bucket.hasCost ? bucket.costSum : null
  if (unit === 'tokens' || unit === 'token') return bucket.tokensTotal
  return bucket.credits
}

function primaryText(bucket: UnitBucket): string {
  const unit = bucket.unit.toLowerCase()
  const value = primaryValue(bucket)
  if (value === null) return '未记录金额'
  if (unit === 'usd') return `$${value.toFixed(4)}`
  if (unit === 'tokens' || unit === 'token') return `${formatNumber(value)} tokens`
  return `${formatNumber(Number(value.toFixed(4)))} ${unitShort(bucket.unit)}`
}

function compactValue(value: number): string {
  if (Math.abs(value) >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`
  if (Math.abs(value) >= 1_000) return `${(value / 1_000).toFixed(1)}k`
  if (Math.abs(value) >= 10) return value.toFixed(0)
  return value.toFixed(2).replace(/\.?0+$/, '') || '0'
}

function dayKey(date: Date): string {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function startOfDay(date: Date): Date {
  const d = new Date(date)
  d.setHours(0, 0, 0, 0)
  return d
}

interface TrendDay {
  key: string
  label: string
  actual: number
  estimated: number
}

function buildTrend(unitRecords: UsageRecord[], range: RangeKey, allRecords: UsageRecord[], unit: string): { days: TrendDay[]; max: number; totalActual: number; totalEstimated: number } {
  const now = new Date()
  const today = startOfDay(now)
  let numDays = range === '7d' ? 7 : 30
  let start = new Date(today)
  start.setDate(start.getDate() - (numDays - 1))
  if (range === 'all') {
    const timestamps = allRecords.map((r) => new Date(r.recorded_at).getTime()).filter((n) => Number.isFinite(n))
    const earliest = timestamps.length ? new Date(Math.min(...timestamps)) : today
    const diffDays = Math.floor((today.getTime() - startOfDay(earliest).getTime()) / 86_400_000) + 1
    numDays = Math.max(7, Math.min(60, diffDays))
    start = new Date(today)
    start.setDate(start.getDate() - (numDays - 1))
  }
  const days: TrendDay[] = []
  const index = new Map<string, TrendDay>()
  for (let i = 0; i < numDays; i += 1) {
    const date = new Date(start)
    date.setDate(start.getDate() + i)
    const key = dayKey(date)
    const day: TrendDay = { key, label: `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`, actual: 0, estimated: 0 }
    days.push(day)
    index.set(key, day)
  }
  let totalActual = 0
  let totalEstimated = 0
  for (const record of unitRecords) {
    const date = new Date(record.recorded_at)
    if (Number.isNaN(date.getTime())) continue
    const day = index.get(dayKey(date))
    if (!day) continue
    const u = unit.toLowerCase()
    const value = u === 'usd' ? Number(record.cost_usd || 0) : u === 'tokens' || u === 'token' ? record.tokens_in + record.tokens_out : Number(record.credits || 0)
    if (record.is_estimated || record.source === 'simulated') {
      day.estimated += value
      totalEstimated += value
    } else {
      day.actual += value
      totalActual += value
    }
  }
  const max = Math.max(0, ...days.map((d) => d.actual + d.estimated))
  return { days, max, totalActual, totalEstimated }
}

function TrendChart({ trend, unit }: { trend: ReturnType<typeof buildTrend>; unit: string }) {
  const W = 820
  const H = 208
  const padL = 56
  const padR = 14
  const padT = 14
  const padB = 28
  const plotW = W - padL - padR
  const plotH = H - padT - padB
  const maxValue = Math.max(trend.max, 1e-9)
  const niceMax = maxValue * 1.15
  const days = trend.days
  const gap = days.length > 0 ? plotW / days.length : plotW
  const barW = Math.max(3, Math.min(30, gap * 0.56))
  const gridLines = [0, 0.5, 1]
  const labelEvery = Math.max(1, Math.ceil(days.length / 7))
  const unitText = unit.toLowerCase() === 'usd' ? 'USD' : unitShort(unit)

  return (
    <div className="w-full overflow-hidden">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label={`按日用量趋势（${unitText}）`}>
        {gridLines.map((ratio) => {
          const y = padT + plotH * (1 - ratio)
          return (
            <g key={ratio}>
              <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="var(--border)" strokeWidth="1" strokeDasharray={ratio === 0 ? undefined : '3 4'} />
              <text x={padL - 8} y={y + 3.5} textAnchor="end" fontSize="10" fill="var(--text-faint)" fontFamily="Geist Mono Variable, monospace">
                {compactValue(niceMax * ratio)}
              </text>
            </g>
          )
        })}
        {days.map((day, i) => {
          const total = day.actual + day.estimated
          const x = padL + gap * i + (gap - barW) / 2
          const actualH = (day.actual / niceMax) * plotH
          const estimatedH = (day.estimated / niceMax) * plotH
          const actualY = padT + plotH - actualH
          const estY = actualY - estimatedH
          return (
            <g key={day.key}>
              {total > 0 && (
                <title>
                  {day.label} · {unitText}
                  {'\n'}实际 {compactValue(day.actual)} · 估算/模拟 {compactValue(day.estimated)} · 合计 {compactValue(total)}
                </title>
              )}
              {day.actual > 0 && <rect x={x} y={actualY} width={barW} height={Math.max(1, actualH)} rx={Math.min(2.5, barW / 3)} fill="var(--accent)" opacity="0.9" />}
              {day.estimated > 0 && <rect x={x} y={estY} width={barW} height={Math.max(1, estimatedH)} rx={Math.min(2.5, barW / 3)} fill="var(--warn)" opacity="0.82" />}
              {(i % labelEvery === 0 || i === days.length - 1) && (
                <text x={x + barW / 2} y={H - 8} textAnchor="middle" fontSize="10" fill="var(--text-faint)" fontFamily="Geist Mono Variable, monospace">
                  {day.label}
                </text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function groupRecords(records: UsageRecord[], key: 'project' | 'account' | 'role') {
  const groups = new Map<string, { label: string; records: UsageRecord[] }>()
  for (const record of records) {
    let id: string | number | null = null
    let label = '未归属'
    if (key === 'project') {
      id = record.project_id
      label = record.project_name || (record.project_id ? `项目 #${record.project_id}` : '未归属项目')
    } else if (key === 'account') {
      id = record.account_id
      label = record.account_label || (record.account_id ? `账号 #${record.account_id}` : '未归属账号')
    } else {
      id = record.role_id
      label = record.role_name || (record.role_id ? `角色 #${record.role_id}` : '未归属角色')
    }
    const mapKey = id === null || id === undefined ? '__none__' : String(id)
    if (!groups.has(mapKey)) groups.set(mapKey, { label, records: [] })
    ;(groups.get(mapKey) as { label: string; records: UsageRecord[] }).records.push(record)
  }
  return Array.from(groups.values()).sort((a, b) => b.records.length - a.records.length)
}

export function UsagePage() {
  const { toast, selectedProjectId, setSelectedProjectId, setSelectedTaskId, setInspectorOpen, setInspectorTab } = useAppState()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const summaryQuery = useUsageSummary()
  const recordsQuery = useUsageRecords(500)
  const accountsQuery = useAccounts()
  const providersQuery = useProviders()
  const { data: projects = [] } = useProjects()
  const { data: teams = [] } = useTeams()

  const [range, setRange] = useState<RangeKey>('30d')
  const [projectFilter, setProjectFilter] = useState<string>('all')
  const [accountFilter, setAccountFilter] = useState('all')
  const [roleFilter, setRoleFilter] = useState('all')
  const [tableTab, setTableTab] = useState<TableTab>('project')
  const [selectedUnit, setSelectedUnit] = useState<string>('credits')
  const [manualOpen, setManualOpen] = useState(false)

  const accounts = accountsQuery.data ?? []
  const providers = providersQuery.data ?? []
  const records = recordsQuery.data ?? []

  const roleOptions = useMemo(
    () => teams.flatMap((team) => team.roles.map((role) => ({ id: role.id, label: `${role.name} · ${team.name}` }))),
    [teams],
  )

  const cutoff = useMemo(() => {
    const spec = RANGES.find((r) => r.key === range)
    return spec?.days ? Date.now() - spec.days * 86_400_000 : null
  }, [range])

  const filteredRecords = useMemo(() => {
    return records.filter((r) => {
      if (cutoff !== null && new Date(r.recorded_at).getTime() < cutoff) return false
      if (projectFilter !== 'all' && r.project_id !== Number(projectFilter)) return false
      if (accountFilter !== 'all' && r.account_id !== Number(accountFilter)) return false
      if (roleFilter !== 'all' && r.role_id !== Number(roleFilter)) return false
      return true
    })
  }, [records, cutoff, projectFilter, accountFilter, roleFilter])

  const buckets = useMemo(() => {
    const map = new Map<string, UnitBucket>()
    for (const record of filteredRecords) {
      const unit = (record.unit || 'credits').toLowerCase()
      if (!map.has(unit)) map.set(unit, emptyBucket(unit))
      addRecord(map.get(unit) as UnitBucket, record)
    }
    const order = ['credits', 'usd', 'tokens', 'requests']
    return Array.from(map.values()).sort((a, b) => {
      const ia = order.indexOf(a.unit)
      const ib = order.indexOf(b.unit)
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib)
    })
  }, [filteredRecords])

  const availableUnits = useMemo(() => Array.from(new Set(records.map((r) => (r.unit || 'credits').toLowerCase()))), [records])
  const unitChoices = availableUnits.length ? availableUnits : ['credits']

  useEffect(() => {
    if (!unitChoices.includes(selectedUnit)) setSelectedUnit(unitChoices[0])
  }, [unitChoices, selectedUnit])

  const unitRecords = useMemo(() => filteredRecords.filter((r) => (r.unit || 'credits').toLowerCase() === selectedUnit), [filteredRecords, selectedUnit])

  const trend = useMemo(() => buildTrend(unitRecords, range, filteredRecords, selectedUnit), [unitRecords, range, filteredRecords, selectedUnit])
  const activeBucket = buckets.find((b) => b.unit === selectedUnit) ?? null

  const groupedAccounts = useMemo(() => {
    const groups = new Map<CategoryKey, Account[]>()
    for (const key of CATEGORY_ORDER) groups.set(key, [])
    for (const account of accounts) groups.get(categoryOf(account))?.push(account)
    return groups
  }, [accounts])

  const hasFilters = projectFilter !== 'all' || accountFilter !== 'all' || roleFilter !== 'all'
  const resetFilters = () => {
    setProjectFilter('all')
    setAccountFilter('all')
    setRoleFilter('all')
  }

  const refreshAll = () => {
    void summaryQuery.refetch()
    void recordsQuery.refetch()
    void accountsQuery.refetch()
    void providersQuery.refetch()
  }

  const providerById = useMemo(() => new Map(providers.map((p) => [p.id, p])), [providers])
  const tableGroups = useMemo(() => {
    if (tableTab === 'project') return groupRecords(filteredRecords, 'project')
    if (tableTab === 'account') return groupRecords(filteredRecords, 'account')
    if (tableTab === 'role') return groupRecords(filteredRecords, 'role')
    return []
  }, [filteredRecords, tableTab])

  if (summaryQuery.isLoading || recordsQuery.isLoading || accountsQuery.isLoading) {
    return <LoadingBlock label="正在读取额度、账号与用量记录…" rows={6} />
  }

  if (summaryQuery.isError || recordsQuery.isError || accountsQuery.isError) {
    return (
      <div className="h-full overflow-y-auto">
        <ErrorState
          title="无法读取用量与资源数据"
          message={errorMessage(summaryQuery.error || recordsQuery.error || accountsQuery.error)}
          onRetry={refreshAll}
        />
      </div>
    )
  }

  const totalRecords = filteredRecords.length

  return (
    <div className="scroll-area h-full">
      <div className="mx-auto max-w-[1260px] space-y-4 px-5 py-4">
        {/* header */}
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-[18px] font-semibold tracking-[-0.02em] text-text">用量与资源</h1>
            <p className="mt-0.5 text-[12px] text-text-muted">
              不同计量单位（积分 / 美元 / Token）分别统计，绝不相加；未知额度显示为未知，模拟与估算数据带明确来源标记。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" className="btn btn-sm" onClick={refreshAll}>
              <RefreshCw size={12} />
              刷新
            </button>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setManualOpen(true)}>
              <Plus size={13} />
              补录用量
            </button>
          </div>
        </div>

        {/* filters */}
        <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-border bg-bg-elev px-3 py-2.5">
          <div className="segmented" role="group" aria-label="时间范围">
            {RANGES.map((r) => (
              <button key={r.key} type="button" data-active={range === r.key} onClick={() => setRange(r.key)}>
                {r.label}
              </button>
            ))}
          </div>
          <span className="mx-1 hidden h-4 w-px bg-border sm:block" />
          <select className="select h-7 w-[150px] text-[12px]" value={projectFilter} onChange={(e) => setProjectFilter(e.target.value)} aria-label="按项目筛选用量">
            <option value="all">全部项目</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </select>
          <select className="select h-7 w-[170px] text-[12px]" value={accountFilter} onChange={(e) => setAccountFilter(e.target.value)} aria-label="按账号筛选用量">
            <option value="all">全部账号</option>
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>{a.label} · {a.provider_name}</option>
            ))}
          </select>
          <select className="select h-7 w-[170px] text-[12px]" value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)} aria-label="按角色筛选用量">
            <option value="all">全部角色</option>
            {roleOptions.map((r) => (
              <option key={r.id} value={r.id}>{r.label}</option>
            ))}
          </select>
          {hasFilters && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={resetFilters}>
              <RotateCcw size={12} />
              清除筛选
            </button>
          )}
          <span className="ml-auto text-[11px] text-text-faint">
            最近 {records.length} 条明细中匹配 {totalRecords} 条
          </span>
        </div>

        {/* resource categories */}
        <section>
          <div className="mb-2 flex items-end justify-between gap-3">
            <div>
              <h2 className="text-[14px] font-semibold tracking-[-0.01em] text-text">资源台账</h2>
              <p className="mt-0.5 text-[11.5px] text-text-muted">按平台与账号类型分组；额度状态来自本地记录，未设置上限或平台不支持查询时如实显示为未知。</p>
            </div>
            <button type="button" className="text-[11.5px] text-text-muted hover:text-text" onClick={() => navigate('/providers')}>
              管理平台与账号 →
            </button>
          </div>
          {accounts.length === 0 ? (
            <div className="panel">
              <EmptyState
                icon={<Gauge size={18} />}
                title="还没有可统计的账号"
                description="在「平台与账号」中添加独立账号后，这里会按 ChatGPT 订阅额度、WorkBuddy 积分、API 计费与模拟积分分类展示。"
                action={<button type="button" className="btn btn-sm btn-primary" onClick={() => navigate('/providers')}>前往平台与账号</button>}
              />
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {CATEGORY_ORDER.map((category) => {
                const list = groupedAccounts.get(category) ?? []
                if (category === 'other' && list.length === 0) return null
                const meta = CATEGORY_META[category]
                const Icon = meta.icon
                return (
                  <section key={category} className="panel overflow-hidden">
                    <div className="flex items-start gap-2.5 border-b border-border px-4 py-3">
                      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] border border-border bg-bg-elev2 text-text-muted">
                        <Icon size={14} strokeWidth={1.85} />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <h3 className="text-[12.5px] font-semibold text-text">{meta.label}</h3>
                          <span className="mono text-[10.5px] text-text-faint">{list.length} 个账号</span>
                        </div>
                        <p className="mt-0.5 text-[11px] leading-relaxed text-text-muted">{meta.description}</p>
                      </div>
                    </div>
                    {list.length === 0 ? (
                      <div className="px-4 py-4 text-[11.5px] text-text-faint">尚未配置此类账号。</div>
                    ) : (
                      <div className="divide-y divide-border/70">
                        {list.map((account) => {
                          const provider = providerById.get(account.provider_id)
                          const unsupported = provider?.capabilities?.get_usage === 'unavailable'
                          return (
                            <div key={account.id} className="px-4 py-3">
                              <div className="mb-2 flex flex-wrap items-center gap-1.5">
                                <span className="text-[12px] font-medium text-text">{account.label}</span>
                                {account.is_mock && <Badge tone="mock">模拟</Badge>}
                                <AccountStatusBadge status={account.status} />
                                <span className="ml-auto text-[10.5px] text-text-faint">
                                  {ACCOUNT_QUOTA_TYPE_LABEL[account.quota_type] || account.quota_type}
                                  {' · '}
                                  {unsupported ? '不支持实时查询' : '可查询/手动维护'}
                                </span>
                              </div>
                              <QuotaBar quota={account.quota} unsupportedRealtime={unsupported} />
                              {account.status_detail && (
                                <div className={clsx('mt-1.5 line-clamp-2 text-[11px] leading-relaxed', ['auth_expired', 'quota_exceeded', 'unavailable'].includes(account.status) ? 'text-warn' : 'text-text-faint')} title={account.status_detail}>
                                  {account.status_detail}
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </section>
                )
              })}
            </div>
          )}
        </section>

        {/* usage buckets + trend */}
        <section className="grid grid-cols-12 gap-4">
          <div className="col-span-12 overflow-hidden rounded-[8px] border border-border bg-bg-elev xl:col-span-5">
            <div className="panel-head">
              <div className="flex items-center gap-2">
                <h2 className="panel-title">用量分单位汇总</h2>
                <span className="text-[11px] text-text-faint">所选范围</span>
              </div>
              <span className="text-[10.5px] text-text-faint">不同单位不做合计</span>
            </div>
            {buckets.length === 0 ? (
              <EmptyState
                icon={<Calculator size={18} />}
                title="所选范围内没有用量记录"
                description="任务运行产生用量，或在上方切换时间范围 / 清除筛选。你也可以手动补录来自官方控制台的用量。"
                action={<button type="button" className="btn btn-sm" onClick={() => setManualOpen(true)}><Plus size={12} />补录用量</button>}
                className="!py-8"
              />
            ) : (
              <div className="grid grid-cols-1 divide-y divide-border sm:grid-cols-2 sm:divide-x sm:divide-y-0">
                {buckets.map((bucket) => {
                  const selected = bucket.unit === selectedUnit
                  const unit = bucket.unit.toLowerCase()
                  return (
                    <button
                      key={bucket.unit}
                      type="button"
                      onClick={() => setSelectedUnit(bucket.unit)}
                      className={clsx(
                        'relative px-4 py-3 text-left transition-colors hover:bg-bg-hover',
                        selected && 'bg-accent-soft/60',
                      )}
                      title={`查看 ${unitShort(bucket.unit)} 的日趋势`}
                    >
                      {selected && <span className="absolute left-0 top-0 h-full w-[2px] bg-accent" />}
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11.5px] font-medium text-text-muted">{unitLabel(bucket.unit)} <span className="mono text-[10px] text-text-faint">({bucket.unit})</span></span>
                        <span className="mono text-[10.5px] text-text-faint">{bucket.records} 条</span>
                      </div>
                      <div className="mono mt-1.5 text-[19px] font-semibold tracking-[-0.03em] text-text">{primaryText(bucket)}</div>
                      {unit !== 'usd' && bucket.hasCost && (
                        <div className="mono mt-0.5 text-[11px] text-text-muted">API 成本 ${bucket.costSum.toFixed(4)} · 单独列示，不并入积分</div>
                      )}
                      {unit === 'usd' && (
                        <div className="mt-0.5 text-[11px] text-text-muted">按美元计费；credits 列 {formatNumber(Number(bucket.credits.toFixed(4)))} 不参与求和</div>
                      )}
                      {(unit !== 'tokens' && unit !== 'token') && (
                        <div className="mono mt-1 text-[11px] text-text-faint">{formatNumber(bucket.tokensTotal)} tokens（入 {formatNumber(bucket.tokensIn)} / 出 {formatNumber(bucket.tokensOut)}）</div>
                      )}
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {bucket.reported > 0 && <span className="badge badge-success">实际 {bucket.reported}</span>}
                        {bucket.manual > 0 && <span className="badge badge-info">手动 {bucket.manual}</span>}
                        {bucket.simulated > 0 && <span className="badge badge-mock">模拟 {bucket.simulated}</span>}
                        {bucket.estimated > 0 && <span className="badge badge-warn">估算 {bucket.estimated}</span>}
                        {bucket.latest && <span className="ml-auto text-[10.5px] text-text-faint">最近 {formatRelative(bucket.latest)}</span>}
                      </div>
                    </button>
                  )
                })}
              </div>
            )}
            {buckets.length > 0 && (
              <div className="border-t border-border px-4 py-2 text-[11px] leading-relaxed text-text-faint">
                {buckets.length > 1
                  ? `当前范围包含 ${buckets.length} 种计量单位（${buckets.map((b) => unitShort(b.unit)).join('、')}），分别展示，不合并为单一总数。`
                  : '汇总基于当前筛选条件下的明细记录；已按单位分别聚合。'}
              </div>
            )}
          </div>

          <div className="col-span-12 overflow-hidden rounded-[8px] border border-border bg-bg-elev xl:col-span-7">
            <div className="panel-head">
              <div className="flex items-center gap-2">
                <TrendingUp size={14} className="text-text-faint" />
                <h2 className="panel-title">按日趋势</h2>
                <span className="text-[11px] text-text-faint">{unitLabel(selectedUnit)} · {RANGES.find((r) => r.key === range)?.label}</span>
              </div>
              <div className="flex items-center gap-2">
                <div className="hidden items-center gap-3 text-[10.5px] text-text-faint sm:flex">
                  <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-[2px] bg-accent" />实际 / 平台上报</span>
                  <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-[2px] bg-warn" />估算 / 模拟</span>
                </div>
                <select className="select h-7 w-[108px] text-[11.5px]" value={selectedUnit} onChange={(e) => setSelectedUnit(e.target.value)} aria-label="趋势图计量单位">
                  {unitChoices.map((unit) => (
                    <option key={unit} value={unit}>{unitShort(unit)}</option>
                  ))}
                </select>
              </div>
            </div>
            {unitRecords.length === 0 ? (
              <EmptyState
                icon={<TrendingUp size={18} />}
                title={`所选范围内没有 ${unitShort(selectedUnit)} 的用量记录`}
                description="切换统计单位或时间范围后再试；不同单位的用量不会被折算或混合进同一张趋势图。"
                className="!py-9"
              />
            ) : (
              <div className="px-3 pb-3 pt-3">
                <TrendChart trend={trend} unit={selectedUnit} />
                <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border px-2 pt-2 text-[11px] text-text-muted">
                  <span>实际合计 <span className="mono text-text">{compactValue(trend.totalActual)} {unitShort(selectedUnit)}</span></span>
                  <span>估算/模拟合计 <span className="mono text-warn">{compactValue(trend.totalEstimated)} {unitShort(selectedUnit)}</span></span>
                  <span className="text-text-faint">
                    {range === 'all' ? '全部记录按日展示，最多回溯 60 天' : '按本地日期分组，零用量日期补 0'}
                    {activeBucket && ` · 共 ${activeBucket.records} 条记录`}
                  </span>
                </div>
              </div>
            )}
          </div>
        </section>

        {/* tables */}
        <section className="panel overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 pt-2">
            <div className="flex items-center gap-0.5" role="tablist" aria-label="用量明细视图">
              {([
                ['project', '按项目'],
                ['account', '按账号'],
                ['role', '按角色'],
                ['records', '明细记录'],
              ] as Array<[TableTab, string]>).map(([key, label]) => (
                <button key={key} type="button" role="tab" aria-selected={tableTab === key} data-active={tableTab === key} className="tab" onClick={() => setTableTab(key)}>
                  {label}
                </button>
              ))}
            </div>
            <span className="pb-1 text-[11px] text-text-faint">统计范围：{RANGES.find((r) => r.key === range)?.label} · {totalRecords} 条记录</span>
          </div>

          {tableTab === 'records' ? (
            totalRecords === 0 ? (
              <EmptyState icon={<Gauge size={17} />} title="没有用量明细" description="所选筛选条件下没有记录。" className="!py-8" />
            ) : (
              <div className="overflow-x-auto">
                <table className="qf-table">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>账号 / 角色</th>
                      <th>项目 / 任务</th>
                      <th>用量与单位</th>
                      <th>Tokens</th>
                      <th>来源</th>
                      <th>备注</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRecords
                      .slice()
                      .sort((a, b) => b.recorded_at.localeCompare(a.recorded_at))
                      .slice(0, 100)
                      .map((record) => (
                        <tr key={record.id}>
                          <td className="whitespace-nowrap text-[11.5px] text-text-faint">{formatDateTime(record.recorded_at)}</td>
                          <td>
                            <div className="text-[12px] text-text">{record.account_label || '未归属账号'}</div>
                            <div className="mt-0.5 text-[11px] text-text-faint">{record.role_name || '未归属角色'}</div>
                          </td>
                          <td>
                            <div className="max-w-[170px] truncate text-[12px] text-text-muted">{record.project_name || '未归属项目'}</div>
                            {record.task_id ? (
                              <button
                                type="button"
                                className="mono mt-0.5 text-[11px] text-accent-strong hover:underline"
                                onClick={() => {
                                  if (record.project_id) setSelectedProjectId(record.project_id)
                                  if (record.task_id) {
                                    setSelectedTaskId(record.task_id)
                                    setInspectorOpen(true)
                                    setInspectorTab('runs')
                                  }
                                }}
                              >
                                T-{record.task_id} {record.task_title ? `· ${record.task_title}` : ''}
                              </button>
                            ) : (
                              <span className="text-[11px] text-text-faint">无关联任务</span>
                            )}
                          </td>
                          <td className="mono whitespace-nowrap text-[11.5px] text-text">
                            {record.unit.toLowerCase() === 'usd'
                              ? record.cost_usd !== null
                                ? `$${Number(record.cost_usd).toFixed(4)}`
                                : '未记录金额'
                              : formatAmount(record.credits, record.unit)}
                            {record.unit.toLowerCase() !== 'usd' && record.cost_usd !== null && (
                              <div className="text-[10.5px] text-text-faint">成本 ${Number(record.cost_usd).toFixed(4)}</div>
                            )}
                          </td>
                          <td className="mono whitespace-nowrap text-[11px] text-text-muted">
                            {record.tokens_in} / {record.tokens_out}
                          </td>
                          <td>
                            <div className="flex flex-wrap gap-1">
                              <span className={clsx('badge', record.source === 'simulated' ? 'badge-mock' : record.source === 'manual' ? 'badge-info' : 'badge-success')}>
                                {sourceLabel(record.source)}
                              </span>
                              {record.is_estimated && <span className="badge badge-warn">估算</span>}
                            </div>
                          </td>
                          <td className="max-w-[180px] truncate text-[11.5px] text-text-faint" title={record.note}>{record.note || '—'}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
                {filteredRecords.length > 100 && (
                  <div className="border-t border-border px-4 py-2 text-[11px] text-text-faint">
                    仅展示最近 100 条明细（共 {filteredRecords.length} 条匹配）；表格按时间倒序排列。
                  </div>
                )}
              </div>
            )
          ) : tableGroups.length === 0 ? (
            <EmptyState
              icon={<Gauge size={17} />}
              title="没有可聚合的用量记录"
              description="所选时间范围与筛选条件下没有用量记录。确认任务已运行并产生用量，或切换时间范围。"
              action={<button type="button" className="btn btn-sm" onClick={() => setManualOpen(true)}><Plus size={12} />补录用量</button>}
              className="!py-8"
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="qf-table">
                <thead>
                  <tr>
                    <th>{tableTab === 'project' ? '项目' : tableTab === 'account' ? '账号' : '角色'}</th>
                    <th className="w-[80px]">记录数</th>
                    <th>用量（按单位分列，不合并）</th>
                    <th>Tokens</th>
                    <th>数据性质</th>
                    <th className="w-[120px]">最近记录</th>
                  </tr>
                </thead>
                <tbody>
                  {tableGroups.map((group, index) => {
                    const unitBuckets = new Map<string, UnitBucket>()
                    for (const r of group.records) {
                      const unit = (r.unit || 'credits').toLowerCase()
                      if (!unitBuckets.has(unit)) unitBuckets.set(unit, emptyBucket(unit))
                      addRecord(unitBuckets.get(unit) as UnitBucket, r)
                    }
                    const list = Array.from(unitBuckets.values())
                    const estimated = group.records.filter((r) => r.is_estimated).length
                    const simulated = group.records.filter((r) => r.source === 'simulated').length
                    const tokens = group.records.reduce((sum, r) => sum + r.tokens_in + r.tokens_out, 0)
                    const latest = group.records.reduce((a, r) => (r.recorded_at > a ? r.recorded_at : a), '')
                    return (
                      <tr key={index}>
                        <td className="text-[12.5px] font-medium text-text">{group.label}</td>
                        <td className="mono text-[11.5px] text-text-muted">{group.records.length}</td>
                        <td>
                          <div className="flex flex-wrap gap-1.5">
                            {list.map((bucket) => (
                              <span key={bucket.unit} className="inline-flex items-center gap-1 rounded-[4px] border border-border bg-bg px-1.5 py-0.5 text-[11.5px]">
                                <span className="mono text-text">{primaryText(bucket)}</span>
                                <span className="text-[10.5px] text-text-faint">{unitShort(bucket.unit)}</span>
                              </span>
                            ))}
                          </div>
                        </td>
                        <td className="mono text-[11.5px] text-text-muted">{formatNumber(tokens)}</td>
                        <td>
                          <div className="flex flex-wrap gap-1">
                            {simulated === group.records.length ? (
                              <span className="badge badge-mock">全部模拟</span>
                            ) : estimated > 0 ? (
                              <span className="badge badge-warn">{estimated} 条估算</span>
                            ) : (
                              <span className="badge badge-success">实际记录</span>
                            )}
                            {simulated > 0 && simulated < group.records.length && <span className="badge badge-mock">{simulated} 条模拟</span>}
                          </div>
                        </td>
                        <td className="whitespace-nowrap text-[11.5px] text-text-faint">{latest ? formatRelative(latest) : '—'}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <div className="flex items-start gap-2 rounded-[7px] border border-border bg-bg-elev px-4 py-2.5 text-[11.5px] leading-relaxed text-text-faint">
          <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-text-faint" />
          <span>
            {summaryQuery.data?.note || '余额未知时显示为未知，不以 0 代替；模拟与估算数据均有来源标记。'}
            {' '}
            本页统计来自最近最多 500 条用量记录；“全部记录”表示这 500 条中未按时间截断的部分。
            {summaryQuery.data && summaryQuery.data.records_with_estimates > 0 && ` 当前数据库中另有 ${summaryQuery.data.records_with_estimates} 条记录包含估算或模拟数值。`}
          </span>
        </div>
      </div>

      <ManualUsageDialog
        open={manualOpen}
        onClose={() => setManualOpen(false)}
        accounts={accounts}
        projects={projects}
        roleOptions={roleOptions}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ['usage-summary'] })
          void queryClient.invalidateQueries({ queryKey: ['usage-records'] })
          void queryClient.invalidateQueries({ queryKey: ['accounts'] })
          void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
          toast('success', '用量已补录', '补录记录标记为「手动 / 实际记录」，并立即计入对应账号与项目的统计。')
        }}
      />
    </div>
  )
}

function ManualUsageDialog({
  open,
  onClose,
  accounts,
  projects,
  roleOptions,
  onSaved,
}: {
  open: boolean
  onClose: () => void
  accounts: Account[]
  projects: Array<{ id: number; name: string }>
  roleOptions: Array<{ id: number; label: string }>
  onSaved: () => void
}) {
  const [accountId, setAccountId] = useState<number | ''>('')
  const [projectId, setProjectId] = useState<number | ''>('')
  const [roleId, setRoleId] = useState<number | ''>('')
  const [taskId, setTaskId] = useState('')
  const [unit, setUnit] = useState('credits')
  const [credits, setCredits] = useState('')
  const [costUsd, setCostUsd] = useState('')
  const [tokensIn, setTokensIn] = useState('')
  const [tokensOut, setTokensOut] = useState('')
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setAccountId('')
    setProjectId('')
    setRoleId('')
    setTaskId('')
    setUnit('credits')
    setCredits('')
    setCostUsd('')
    setTokensIn('')
    setTokensOut('')
    setNote('')
    setError(null)
    setSaving(false)
  }, [open])

  const selectedAccount = accounts.find((a) => a.id === accountId) ?? null

  const submit = async () => {
    setError(null)
    if (!accountId && !projectId) return setError('手动用量必须至少关联一个账号或项目')
    if (credits.trim() !== '' && (!Number.isFinite(Number(credits)) || Number(credits) < 0)) return setError('用量数值必须是非负数字')
    if (costUsd.trim() !== '' && (!Number.isFinite(Number(costUsd)) || Number(costUsd) < 0)) return setError('美元成本必须是非负数字')
    if ((tokensIn.trim() !== '' && (!Number.isInteger(Number(tokensIn)) || Number(tokensIn) < 0)) || (tokensOut.trim() !== '' && (!Number.isInteger(Number(tokensOut)) || Number(tokensOut) < 0))) {
      return setError('Token 数量必须是非负整数')
    }
    if (taskId.trim() !== '' && (!Number.isInteger(Number(taskId)) || Number(taskId) <= 0)) return setError('关联任务编号必须是正整数，或留空')
    setSaving(true)
    try {
      await api.addManualUsage({
        account_id: accountId || null,
        project_id: projectId || null,
        role_id: roleId || null,
        task_id: taskId.trim() === '' ? null : Number(taskId),
        credits: credits.trim() === '' ? 0 : Number(credits),
        cost_usd: costUsd.trim() === '' ? null : Number(costUsd),
        tokens_in: tokensIn.trim() === '' ? 0 : Number(tokensIn),
        tokens_out: tokensOut.trim() === '' ? 0 : Number(tokensOut),
        unit,
        note: note.trim(),
      })
      onSaved()
      onClose()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      title="补录用量"
      description="用于把官方控制台看到的真实用量记入本地账本（例如 WorkBuddy 积分或 ChatGPT 订阅用量）。补录记录标记为「手动」，不会被当作平台实时返回。"
      className="max-w-[620px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>取消</button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={saving}>{saving ? '保存中…' : '保存补录记录'}</button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法保存补录记录" message={error} />}
        <div className="grid grid-cols-3 gap-3">
          <div>
            <label className="label" htmlFor="mu-account">关联账号</label>
            <select
              id="mu-account"
              className="select"
              value={accountId}
              onChange={(e) => {
                const value = e.target.value ? Number(e.target.value) : ''
                setAccountId(value)
                const acc = accounts.find((a) => a.id === value)
                if (acc) setUnit(acc.quota.unit || 'credits')
              }}
            >
              <option value="">不关联</option>
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>{a.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="mu-project">关联项目</label>
            <select id="mu-project" className="select" value={projectId} onChange={(e) => setProjectId(e.target.value ? Number(e.target.value) : '')}>
              <option value="">不关联</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="mu-role">关联角色</label>
            <select id="mu-role" className="select" value={roleId} onChange={(e) => setRoleId(e.target.value ? Number(e.target.value) : '')}>
              <option value="">不关联</option>
              {roleOptions.map((r) => (
                <option key={r.id} value={r.id}>{r.label}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-[150px_1fr_1fr] gap-3">
          <div>
            <label className="label" htmlFor="mu-unit">计量单位</label>
            <select id="mu-unit" className="select" value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="credits">credits（积分）</option>
              <option value="usd">usd（美元）</option>
              <option value="tokens">tokens</option>
              <option value="requests">requests（次）</option>
            </select>
          </div>
          <div>
            <label className="label" htmlFor="mu-credits">用量数值</label>
            <input id="mu-credits" className="input" type="number" min={0} step="0.0001" value={credits} onChange={(e) => setCredits(e.target.value)} placeholder="按所选单位填写" />
          </div>
          <div>
            <label className="label" htmlFor="mu-cost">美元成本（可选）</label>
            <input id="mu-cost" className="input" type="number" min={0} step="0.0001" value={costUsd} onChange={(e) => setCostUsd(e.target.value)} placeholder="单独记录，不并入积分" />
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="mu-in">输入 Tokens（可选）</label>
            <input id="mu-in" className="input" type="number" min={0} step={1} value={tokensIn} onChange={(e) => setTokensIn(e.target.value)} placeholder="0" />
          </div>
          <div>
            <label className="label" htmlFor="mu-out">输出 Tokens（可选）</label>
            <input id="mu-out" className="input" type="number" min={0} step={1} value={tokensOut} onChange={(e) => setTokensOut(e.target.value)} placeholder="0" />
          </div>
        </div>

        <div className="grid grid-cols-[160px_1fr] gap-3">
          <div>
            <label className="label" htmlFor="mu-task">关联任务编号（可选）</label>
            <input id="mu-task" className="input mono text-[12px]" type="number" min={1} step={1} value={taskId} onChange={(e) => setTaskId(e.target.value)} placeholder="例如 12" />
          </div>
          <div>
            <label className="label" htmlFor="mu-note">备注</label>
            <input id="mu-note" className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：从官方控制台抄录 12 月用量" maxLength={380} />
          </div>
        </div>

        <p className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[11.5px] leading-relaxed text-text-faint">
          {selectedAccount
            ? `将计入账号「${selectedAccount.label}」的用量；若该账号额度上限已设置，剩余额度会随补录减少，额度不足状态可能自动恢复或触发。`
            : '未选择账号时，记录只计入所选项目 / 角色的统计，不影响任何账号的剩余额度。'}
        </p>
      </div>
    </Modal>
  )
}
