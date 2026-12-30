import { useMemo, useState } from 'react'
import { Download, History, Search, X } from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import {
  SECURITY_EVENT_KINDS,
  SECURITY_EVENT_SEVERITIES,
  downloadTextFile,
  eventKindLabel,
  eventsToCsv,
  severityMeta,
} from '../../lib/capabilityUtils'
import { formatDateTime } from '../../lib/format'
import { EmptyState, ErrorState, InlineLoading, LoadingBlock } from '../ui/primitives'
import { StateBadge } from '../capability/common'
import { useSecurityEvents } from '../../lib/queries'
import type { SecurityEvent } from '../../lib/types'

const PAGE_SIZE = 25

function EventRow({ event }: { event: SecurityEvent }) {
  const sev = severityMeta(event.severity)
  return (
    <tr className="row-hover">
      <td className="mono whitespace-nowrap text-[11.5px] text-text-muted">{event.at ? formatDateTime(event.at) : '—'}</td>
      <td>
        <span className="badge">{eventKindLabel(event.kind)}</span>
      </td>
      <td>
        <StateBadge tone={sev.tone}>{sev.label}</StateBadge>
      </td>
      <td className="mono text-[11.5px]">{event.action}</td>
      <td className="max-w-[180px] truncate text-[11.5px] text-text" title={event.subject}>
        {event.subject || '—'}
      </td>
      <td className="max-w-[260px] truncate text-[11.5px] text-text-muted" title={event.detail}>
        {event.detail || '—'}
      </td>
      <td className="whitespace-nowrap text-[11.5px] text-text-faint">{event.actor}</td>
      <td className="whitespace-nowrap text-[11.5px] text-text-faint">{event.scope}</td>
      <td>
        <span
          className={clsx(
            'mono text-[11px]',
            event.outcome === 'ok' || event.outcome === 'success'
              ? 'text-success'
              : event.outcome === 'denied' || event.outcome === 'failed' || event.outcome === 'error'
                ? 'text-danger'
                : 'text-text-muted',
          )}
        >
          {event.outcome || '—'}
        </span>
      </td>
    </tr>
  )
}

export function AuditLog() {
  const [kind, setKind] = useState('')
  const [severity, setSeverity] = useState('')
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [page, setPage] = useState(0)
  const [exportedAt, setExportedAt] = useState<string | null>(null)
  const [exporting, setExporting] = useState(false)
  const { toast } = useAppState()

  const request = useMemo(
    () => ({ kind: kind || undefined, severity: severity || undefined, query: appliedQuery.trim() || undefined, limit: 400 }),
    [kind, severity, appliedQuery],
  )
  const eventsQuery = useSecurityEvents(request)
  const events = eventsQuery.data?.events ?? []
  const total = eventsQuery.data?.total ?? 0
  const pages = Math.max(1, Math.ceil(events.length / PAGE_SIZE))
  const currentPage = Math.min(page, pages - 1)
  const pageEvents = events.slice(currentPage * PAGE_SIZE, currentPage * PAGE_SIZE + PAGE_SIZE)
  const hasFilter = !!(kind || severity || appliedQuery.trim())

  const clearFilters = () => {
    setKind('')
    setSeverity('')
    setQuery('')
    setAppliedQuery('')
    setPage(0)
  }

  const exportCsv = async () => {
    const stamp = new Date().toISOString().replace(/[:.]/g, '-')
    setExporting(true)
    try {
      // Server-side export: the backend applies redaction and writes the UTF-8 BOM + formula-safe cells.
      const body = await api.exportSecurityEventsCsv({
        kind: kind || undefined,
        severity: severity || undefined,
        query: appliedQuery.trim() || undefined,
        limit: 1000,
      })
      // fetch's Response.text() strips a leading UTF-8 BOM, so prepend it again for Excel.
      const csv = body.startsWith('\uFEFF') ? body : `\uFEFF${body}`
      downloadTextFile(`quotaforge-security-audit-${stamp}.csv`, csv, 'text/csv;charset=utf-8')
      setExportedAt(new Date().toLocaleTimeString('zh-CN', { hour12: false }))
      toast('success', '已导出当前筛选结果', '服务端导出 GET /api/security/events/export（后端已脱敏）')
    } catch (err) {
      // Keep an honest local fallback: the rows already on screen came from the redacted list endpoint.
      const csv = eventsToCsv(events)
      downloadTextFile(`quotaforge-security-audit-local-${stamp}.csv`, csv, 'text/csv;charset=utf-8')
      setExportedAt(new Date().toLocaleTimeString('zh-CN', { hour12: false }))
      toast('info', '服务端导出失败，已改用本地导出当前页数据', errorMessage(err))
    } finally {
      setExporting(false)
    }
  }

  return (
    <section className="rounded-[9px] border border-border bg-bg-elev">
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3.5 py-2.5">
        <History size={14} className="text-accent-strong" />
        <h2 className="text-[13px] font-semibold text-text">安全审计日志</h2>
        <span className="text-[11px] text-text-faint">
          共 <span className="mono">{total}</span> 条 · 由后端脱敏（<span className="mono">redact()</span>）后返回
        </span>
        <div className="ml-auto flex items-center gap-1.5">
          {exportedAt && <span className="text-[10.5px] text-text-faint">已导出 {exportedAt}</span>}
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void exportCsv()}
            disabled={events.length === 0 || exporting}
            title="调用 GET /api/security/events/export?format=csv 导出当前筛选结果（后端脱敏、带 BOM、公式字符已转义）；服务端不可用时回退为本地导出当前页数据。"
          >
            <Download size={12} />
            {exporting ? '导出中…' : '导出当前筛选（服务端 CSV）'}
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3.5 py-2">
        <select
          className="select h-7 w-[120px] text-[12px]"
          value={kind}
          onChange={(e) => {
            setKind(e.target.value)
            setPage(0)
          }}
          aria-label="按事件类型筛选"
        >
          <option value="">全部类型</option>
          {SECURITY_EVENT_KINDS.map((k) => (
            <option key={k} value={k}>
              {eventKindLabel(k)}
            </option>
          ))}
        </select>
        <select
          className="select h-7 w-[110px] text-[12px]"
          value={severity}
          onChange={(e) => {
            setSeverity(e.target.value)
            setPage(0)
          }}
          aria-label="按级别筛选"
        >
          <option value="">全部级别</option>
          {SECURITY_EVENT_SEVERITIES.map((s) => (
            <option key={s} value={s}>
              {severityMeta(s).label}
            </option>
          ))}
        </select>
        <div className="relative min-w-[180px] flex-1">
          <Search size={12} className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-text-faint" />
          <input
            className="input h-7 pl-7 text-[12px]"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                setAppliedQuery(query)
                setPage(0)
              }
            }}
            placeholder="搜索对象、动作或详情（回车应用，后端执行过滤）"
            aria-label="搜索审计日志"
          />
          {query && (
            <button type="button" className="absolute right-1.5 top-1/2 -translate-y-1/2 text-text-faint hover:text-text" onClick={() => { setQuery(''); setAppliedQuery('') }} aria-label="清空搜索">
              <X size={12} />
            </button>
          )}
        </div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            setAppliedQuery(query)
            setPage(0)
          }}
        >
          <Search size={12} />
          搜索
        </button>
        {hasFilter && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={clearFilters}>
            清除筛选
          </button>
        )}
        <span className="text-[11px] text-text-faint" title="GET /api/security/events 由后端在 SQL 中按 kind / severity / query 过滤（支持 before_id 分页）；本页一次最多读取最近 400 条并在前端分页展示 25 条。">
          后端 SQL 过滤 · 本页最多读取最近 400 条
        </span>
      </div>

      {eventsQuery.isLoading ? (
        <LoadingBlock label="正在读取安全审计日志…" rows={5} />
      ) : eventsQuery.isError ? (
        <ErrorState
          title="读取审计日志失败"
          message={errorMessage(eventsQuery.error)}
          onRetry={() => void eventsQuery.refetch()}
        />
      ) : events.length === 0 ? (
        <EmptyState
          icon={<History size={18} />}
          title={hasFilter ? '没有符合条件的审计记录' : '还没有审计记录'}
          description={
            hasFilter
              ? '调整筛选条件或清除筛选查看全部记录。'
              : '登记来源、审核、停用、撤销信任、登记审批请求等操作都会由后端追加写入审计日志。'
          }
          className="!py-10"
        />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="qf-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>类型</th>
                  <th>级别</th>
                  <th>动作</th>
                  <th>对象</th>
                  <th>详情</th>
                  <th>操作者</th>
                  <th>范围</th>
                  <th>结果</th>
                </tr>
              </thead>
              <tbody>
                {pageEvents.map((event) => (
                  <EventRow key={event.id} event={event} />
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between border-t border-border px-3.5 py-2 text-[11.5px] text-text-muted">
            <span>
              第 {currentPage + 1} / {pages} 页 · 本页 {pageEvents.length} 条 / 当前结果 {events.length} 条
            </span>
            <span className="flex items-center gap-1.5">
              {eventsQuery.isFetching && <InlineLoading label="更新中…" />}
              <button type="button" className="btn btn-sm" disabled={currentPage <= 0} onClick={() => setPage((p) => Math.max(0, p - 1))}>
                上一页
              </button>
              <button type="button" className="btn btn-sm" disabled={currentPage >= pages - 1} onClick={() => setPage((p) => Math.min(pages - 1, p + 1))}>
                下一页
              </button>
            </span>
          </div>
        </>
      )}
    </section>
  )
}
