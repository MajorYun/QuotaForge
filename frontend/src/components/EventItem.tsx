import {
  AlertTriangle,
  ArrowRight,
  Brain,
  CheckCircle2,
  CircleDot,
  FilePlus2,
  FlaskConical,
  GitMerge,
  Gauge,
  Info,
  Link2,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  Wrench,
  XCircle,
} from 'lucide-react'
import clsx from 'clsx'
import type { TaskDetail, TaskEvent } from '../lib/types'
import { TASK_STATUS_META, type Tone } from '../lib/status'
import { formatAmount, formatClock, formatDateTime, sourceLabel } from '../lib/format'
import { MarkdownView } from './MarkdownView'
import { RoleGlyph } from './RoleGlyph'
import { TaskStatusBadge } from './ui/primitives'

function isJsonText(text: string): boolean {
  const trimmed = text.trim()
  if (!trimmed.startsWith('{') || !trimmed.endsWith('}')) return false
  try {
    JSON.parse(trimmed)
    return true
  } catch {
    return false
  }
}

function toneText(tone: Tone): string {
  return {
    accent: 'text-accent-strong',
    success: 'text-success',
    warn: 'text-warn',
    danger: 'text-danger',
    info: 'text-info',
    violet: 'text-violet',
    neutral: 'text-text-muted',
    mock: 'text-mock',
  }[tone]
}

function EventTime({ ts }: { ts: string }) {
  return (
    <span className="mono shrink-0 text-[10.5px] tabular-nums text-text-faint" title={formatDateTime(ts)}>
      {formatClock(ts)}
    </span>
  )
}

function TestResultCard({ event }: { event: TaskEvent }) {
  const p = event.payload || {}
  const passed = p.passed === true
  const failed = p.passed === false
  const commands = Array.isArray(p.commands) ? p.commands : []
  const failures = Array.isArray(p.failures) ? p.failures : []
  return (
    <div className="ml-[34px] rounded-[7px] border border-border bg-bg-elev px-3 py-2.5">
      <div className="flex items-center gap-2">
        <FlaskConical size={14} className={passed ? 'text-success' : failed ? 'text-danger' : 'text-text-faint'} />
        <span className="text-[12px] font-semibold text-text">测试与验证结果</span>
        <span className={clsx('badge', passed ? 'badge-success' : failed ? 'badge-danger' : '')}>
          {passed ? '通过' : failed ? '未通过' : '未知'}
        </span>
        {p.simulated && <span className="badge badge-mock">模拟</span>}
        <span className="ml-auto"><EventTime ts={event.ts} /></span>
      </div>
      {event.message && <div className="mt-1.5 text-[12px] leading-relaxed text-text-muted">{event.message}</div>}
      {failures.length > 0 && (
        <ul className="mt-1.5 space-y-1">
          {failures.map((f: string, i: number) => (
            <li key={i} className="flex items-start gap-1.5 text-[11.5px] text-danger"><XCircle size={12} className="mt-0.5 shrink-0" />{f}</li>
          ))}
        </ul>
      )}
      {commands.length > 0 && (
        <div className="mt-2 space-y-1.5">
          {commands.map((cmd: any, i: number) => (
            <div key={i} className="rounded-[5px] border border-border bg-bg">
              <div className="flex items-center gap-2 px-2.5 py-1.5">
                <span className={clsx('mono text-[10.5px] font-semibold', cmd.passed ? 'text-success' : 'text-danger')}>
                  {cmd.passed ? 'PASS' : `EXIT ${cmd.exit_code ?? '?'}`}
                </span>
                <code className="min-w-0 flex-1 truncate text-[11.5px] text-text-muted" title={cmd.command}>{cmd.command}</code>
              </div>
              {cmd.output && (
                <pre className="max-h-[180px] overflow-auto whitespace-pre-wrap break-all border-t border-border px-2.5 py-1.5 text-[10.5px] leading-relaxed text-text-faint">{cmd.output}</pre>
              )}
            </div>
          ))}
        </div>
      )}
      {p.deliverables && (
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-faint">
          <span>交付物：<span className={p.deliverables.ok ? 'text-success' : 'text-warn'}>{p.deliverables.ok ? '全部满足' : '存在缺失'}</span></span>
          {Array.isArray(p.deliverables.missing) && p.deliverables.missing.length > 0 && (
            <span className="mono text-warn">{p.deliverables.missing.join(', ')}</span>
          )}
        </div>
      )}
    </div>
  )
}

function AuditCard({ event }: { event: TaskEvent }) {
  const p = event.payload || {}
  const verdict = p.verdict || 'unknown'
  const tone: Tone = verdict === 'pass' ? 'success' : verdict === 'rework' ? 'warn' : 'neutral'
  const issues: any[] = Array.isArray(p.issues) ? p.issues : []
  return (
    <div className="ml-[34px] rounded-[7px] border border-border bg-bg-elev px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <ShieldCheck size={14} className={toneText(tone)} />
        <span className="text-[12px] font-semibold text-text">代码审计</span>
        <span className={clsx('badge', tone !== 'neutral' && `badge-${tone}`)}>
          {verdict === 'pass' ? '通过' : verdict === 'rework' ? '需要返工' : '结论未知'}
        </span>
        {p.round !== undefined && <span className="text-[11px] text-text-faint">第 {p.round} 轮</span>}
        {p.model_key && <span className="mono text-[10.5px] text-text-faint">{p.model_key}</span>}
        <span className="ml-auto"><EventTime ts={event.ts} /></span>
      </div>
      {(p.summary || event.message) && <p className="mt-1.5 text-[12px] leading-relaxed text-text-muted">{p.summary || event.message}</p>}
      {issues.length > 0 && (
        <div className="mt-2 space-y-1">
          {issues.map((issue, i) => (
            <div key={i} className="rounded-[5px] bg-bg px-2.5 py-1.5 text-[11.5px] leading-relaxed">
              <span
                className={clsx(
                  'mono mr-1.5 text-[10px] font-semibold uppercase',
                  issue.severity === 'critical' ? 'text-danger' : issue.severity === 'major' ? 'text-warn' : 'text-text-faint',
                )}
              >
                {issue.severity}
              </span>
              {issue.file && <code className="mr-1.5 text-[10.5px] text-text-muted">{issue.file}</code>}
              <span className="text-text-muted">{issue.message}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function Notice({
  icon,
  label,
  tone = 'neutral',
  ts,
  children,
}: {
  icon: React.ReactNode
  label: string
  tone?: Tone
  ts: string
  children?: React.ReactNode
}) {
  return (
    <div className="flex items-start gap-2 py-0.5 pl-[2px]">
      <span className={clsx('mt-[1px] shrink-0', toneText(tone))}>{icon}</span>
      <div className="min-w-0 flex-1 text-[11.5px] leading-relaxed">
        <span className={clsx('font-medium', toneText(tone))}>{label}</span>
        {children && <span className="text-text-muted"> {children}</span>}
      </div>
      <EventTime ts={ts} />
    </div>
  )
}

export function EventItem({ event, task }: { event: TaskEvent; task: TaskDetail }) {
  const p = event.payload || {}
  const type = event.type

  if (type === 'result') {
    const verdict = p.verdict
    const rawText = typeof p.text === 'string' ? p.text : ''
    const textIsJson = rawText ? isJsonText(rawText) : false
    const content = rawText && !textIsJson ? rawText : event.message
    return (
      <div className="flex items-start gap-2.5">
        <RoleGlyph roleKey={task.role_template_key} size={15} framed className="mt-0.5 !h-7 !w-7" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[12px] font-semibold text-text">{task.role_name || '智能体'} {verdict ? '审计结果' : '执行结果'}</span>
            {verdict && (
              <span className={clsx('badge', verdict === 'pass' ? 'badge-success' : verdict === 'rework' ? 'badge-warn' : '')}>
                {verdict === 'pass' ? '通过' : verdict === 'rework' ? '需要返工' : verdict}
              </span>
            )}
            {p.is_mock && <span className="badge badge-mock">模拟</span>}
            <span className="ml-auto"><EventTime ts={event.ts} /></span>
          </div>
          <div className="mt-1.5 rounded-[8px] border border-border bg-bg-elev2 px-3.5 py-3">
            {verdict ? (
              <>
                <p className="text-[12.5px] leading-relaxed text-text">{event.message || content}</p>
              </>
            ) : (
              <MarkdownView content={content} />
            )}
          </div>
        </div>
      </div>
    )
  }

  if (type === 'thinking') {
    return (
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] border border-border bg-bg-elev text-text-faint">
          <Brain size={14} />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="text-[11.5px] font-medium text-text-muted">思考与规划</span>
            {p.is_mock && <span className="badge badge-mock">模拟</span>}
            <span className="ml-auto"><EventTime ts={event.ts} /></span>
          </div>
          <p className="mt-0.5 whitespace-pre-wrap break-words text-[12px] leading-relaxed text-text-muted">{event.message}</p>
        </div>
      </div>
    )
  }

  if (type === 'tool' || type === 'file_changed') {
    const Icon = type === 'file_changed' ? FilePlus2 : Wrench
    const tool = p.tool || (type === 'file_changed' ? 'write_file' : 'tool')
    const path = p.path || ''
    const tone = type === 'file_changed' ? 'text-success' : 'text-info'
    return (
      <div className="flex items-start gap-2.5">
        <span className={clsx('mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-[5px] border border-border bg-bg-elev', tone)}>
          <Icon size={12} />
        </span>
        <div className="min-w-0 flex-1 rounded-[6px] border border-border/80 bg-bg-elev px-2.5 py-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="mono rounded-[4px] bg-bg-elev2 px-1.5 py-0.5 text-[10.5px] font-medium text-text-muted">{tool}</span>
            {path && <span className="mono min-w-0 flex-1 truncate text-[11.5px] text-text" title={path}>{path}</span>}
            {typeof p.bytes === 'number' && <span className="mono text-[10.5px] text-text-faint">{p.bytes} B</span>}
            {p.is_mock && <span className="badge badge-mock">模拟</span>}
            <span className="ml-auto"><EventTime ts={event.ts} /></span>
          </div>
          {event.message && <div className="mt-1 break-words text-[11.5px] leading-relaxed text-text-muted">{event.message}</div>}
        </div>
      </div>
    )
  }

  if (type === 'test_result') return <TestResultCard event={event} />
  if (type === 'audit' || type === 'audit_error') return <AuditCard event={event} />

  if (type === 'error') {
    return (
      <div className="ml-[34px] rounded-[7px] border border-[color-mix(in_srgb,var(--danger)_34%,transparent)] bg-danger-soft px-3 py-2.5">
        <div className="flex items-center gap-2">
          <AlertTriangle size={14} className="text-danger" />
          <span className="text-[12px] font-semibold text-danger">执行异常</span>
          {p.code && <span className="mono rounded-[4px] bg-bg/40 px-1.5 py-0.5 text-[10.5px] text-danger">{p.code}</span>}
          <span className="ml-auto"><EventTime ts={event.ts} /></span>
        </div>
        <div className="mt-1 whitespace-pre-wrap break-words text-[12px] leading-relaxed text-text">{event.message}</div>
      </div>
    )
  }

  if (type === 'usage') {
    const tokensIn = Number(p.tokens_in || 0)
    const tokensOut = Number(p.tokens_out || 0)
    const credits = p.credits !== undefined && p.credits !== null ? Number(p.credits) : null
    const cost = p.cost_usd !== undefined && p.cost_usd !== null ? Number(p.cost_usd) : null
    return (
      <Notice icon={<Gauge size={13} />} label="用量记录" ts={event.ts}>
        {credits !== null && <span className="mono text-text">{formatAmount(credits, p.unit || 'credits')}</span>}
        {(tokensIn > 0 || tokensOut > 0) && (
          <span className="mono"> · {tokensIn + tokensOut} tokens（入 {tokensIn} / 出 {tokensOut}）</span>
        )}
        {cost !== null && <span className="mono"> · ${cost.toFixed(4)}</span>}
        <span className={clsx('badge ml-2', p.source === 'simulated' ? 'badge-mock' : 'bg-bg-elev2')}>{sourceLabel(p.source)}</span>
        {p.is_estimated && <span className="badge badge-warn ml-1">估算</span>}
        {p.note && <span className="ml-2 text-text-faint">{p.note}</span>}
      </Notice>
    )
  }

  if (type === 'task_status') {
    const from = typeof p.from === 'string' ? (p.from as keyof typeof TASK_STATUS_META) : null
    const to = typeof p.to === 'string' ? (p.to as keyof typeof TASK_STATUS_META) : null
    return (
      <div className="flex items-center gap-2 py-1">
        <div className="h-px flex-1 bg-border/80" />
        <div className="flex max-w-[86%] flex-wrap items-center justify-center gap-1.5 rounded-full border border-border bg-bg-elev px-3 py-1 text-[11px] text-text-muted">
          <CircleDot size={11} className="text-accent" />
          {from && TASK_STATUS_META[from] ? <TaskStatusBadge status={from} className="!h-[18px] !bg-transparent !px-0" /> : <span>状态变更</span>}
          <ArrowRight size={11} className="text-text-faint" />
          {to && TASK_STATUS_META[to] ? <TaskStatusBadge status={to} className="!h-[18px] !px-1.5" /> : <span>{p.to || '—'}</span>}
          {p.detail && <span className="max-w-[340px] truncate text-text-faint" title={p.detail}>· {p.detail}</span>}
          <EventTime ts={event.ts} />
        </div>
        <div className="h-px flex-1 bg-border/80" />
      </div>
    )
  }

  if (type === 'retry') {
    return (
      <Notice icon={<RotateCcw size={13} />} label="自动重试" tone="warn" ts={event.ts}>
        {event.message}
      </Notice>
    )
  }

  if (type === 'recovery') {
    return (
      <Notice icon={<Info size={13} />} label="恢复" tone="info" ts={event.ts}>
        {event.message}
      </Notice>
    )
  }

  if (type === 'scope_violation') {
    return (
      <Notice icon={<TriangleAlert size={13} />} label="越权修改已回退" tone="warn" ts={event.ts}>
        {event.message}
      </Notice>
    )
  }

  if (type === 'merge' || type === 'merge_conflict') {
    return (
      <Notice
        icon={type === 'merge' ? <GitMerge size={13} /> : <AlertTriangle size={13} />}
        label={type === 'merge' ? '已合并到基准分支' : '合并冲突'}
        tone={type === 'merge' ? 'success' : 'danger'}
        ts={event.ts}
      >
        {event.message}
      </Notice>
    )
  }

  if (type === 'session') {
    return (
      <Notice icon={<Link2 size={13} />} label="会话" tone="info" ts={event.ts}>
        {event.message}
        {p.session_id && <code className="mono ml-2 text-[10.5px] text-text-faint">{String(p.session_id)}</code>}
      </Notice>
    )
  }

  if (type === 'log') {
    return (
      <div className="flex items-start gap-2 py-0.5">
        <span className="mono mt-[3px] shrink-0 text-[10px] text-text-faint">LOG</span>
        <span className="min-w-0 flex-1 whitespace-pre-wrap break-words font-mono text-[11.5px] leading-relaxed text-text-muted">{event.message}</span>
        <EventTime ts={event.ts} />
      </div>
    )
  }

  if (type === 'final' || type === 'approval') {
    return (
      <Notice icon={<CheckCircle2 size={13} />} label={type === 'final' ? '最终交付' : '人工操作'} tone="success" ts={event.ts}>
        {event.message}
      </Notice>
    )
  }

  return (
    <div className="flex items-start gap-2 py-0.5">
      <Sparkles size={12} className="mt-0.5 shrink-0 text-text-faint" />
      <div className="min-w-0 flex-1 whitespace-pre-wrap break-words text-[11.5px] leading-relaxed text-text-muted">
        <span className="mono mr-2 text-[10.5px] text-text-faint">{type}</span>
        {event.message}
      </div>
      <EventTime ts={event.ts} />
    </div>
  )
}
