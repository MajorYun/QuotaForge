import { useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  FlaskConical,
  ListChecks,
  Play,
  ScrollText,
  SquareTerminal,
  X,
} from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useProjectTasks, useRunCommand, useTasks } from '../../lib/queries'
import { useAppState, type BottomPanelTab } from '../../lib/store'
import { Spinner, EmptyState } from '../ui/primitives'
import { TerminalView } from './TerminalView'
import type { CommandRunResult, Task } from '../../lib/types'

const TABS: Array<{ key: BottomPanelTab; label: string; icon: typeof SquareTerminal }> = [
  { key: 'terminal', label: '终端', icon: SquareTerminal },
  { key: 'logs', label: '运行日志', icon: ScrollText },
  { key: 'tests', label: '测试结果', icon: FlaskConical },
  { key: 'diagnostics', label: '错误诊断', icon: AlertTriangle },
]

interface DiagnosticLine {
  taskId: number
  taskTitle: string
  source: 'verify' | 'event'
  line: string
  hint: string
}

const ERROR_HINTS: Array<{ pattern: RegExp; hint: string }> = [
  { pattern: /ModuleNotFoundError|No module named/, hint: '缺少 Python 依赖：检查虚拟环境并安装缺失模块' },
  { pattern: /SyntaxError|IndentationError/, hint: 'Python 语法错误：根据行列号定位源码文件' },
  { pattern: /是[^ ]*命令|not recognized|command not found|无法将.*识别/, hint: '命令不在 PATH 或不在只读守卫白名单中' },
  { pattern: /AssertionError|assert /, hint: '断言失败：检查被测逻辑与预期值' },
  { pattern: /EACCES|Permission denied|访问被拒绝/, hint: '权限不足：检查文件权限或被占用情况' },
  { pattern: /timed out|timeout|超时/, hint: '命令超时：缩短任务或调整验证超时设置' },
  { pattern: /\[rejected:/, hint: '命令被只读守卫拒绝：仅允许白名单程序且禁止 shell 元字符' },
  { pattern: /error TS\d+|tsc.*error/, hint: 'TypeScript 编译错误：按 TS 错误码定位' },
  { pattern: /failed|FAIL|Error:/, hint: '验证失败：查看上方输出中的首个错误行' },
]

function diagnose(line: string): string {
  for (const { pattern, hint } of ERROR_HINTS) {
    if (pattern.test(line)) return hint
  }
  return '检查该任务的工作树/日志以获取完整上下文'
}

function extractErrorLines(output: string): string[] {
  return output
    .split(/\r?\n/)
    .map((l) => l.replace(/\x1b\[[0-9;]*m/g, '').trimEnd())
    .filter((l) => l.trim().length > 0 && /(error|Error|ERROR|traceback|Traceback|failed|FAIL|失败|Exception|rejected)/.test(l))
    .slice(0, 12)
}

function fromCommandResult(result: CommandRunResult, title: string): DiagnosticLine[] {
  const lines = extractErrorLines(result.output)
  const picked = lines.length ? lines : result.passed ? [] : [result.output.trim().split(/\r?\n/).pop() ?? '命令执行失败']
  return picked.map((line) => ({ taskId: 0, taskTitle: title, source: 'verify' as const, line, hint: diagnose(line) }))
}

export function BottomPanel() {
  const {
    bottomPanelOpen,
    setBottomPanelOpen,
    bottomPanelTab,
    setBottomPanelTab,
    bottomPanelHeight,
    setBottomPanelHeight,
    selectedProjectId,
    selectedTaskId,
    setSelectedTaskId,
    lastCommandResult,
    setLastCommandResult,
    toast,
    bumpWorkspaceRefresh,
  } = useAppState()
  const projectId = selectedProjectId
  const { data: projectTasks = [] } = useProjectTasks(projectId)
  const { data: allTasks = [] } = useTasks()
  const runCommand = useRunCommand(projectId)
  const dragRef = useRef<{ startY: number; startH: number } | null>(null)

  const [command, setCommand] = useState('')
  const [validateMsg, setValidateMsg] = useState<{ ok: boolean; message: string } | null>(null)
  const [validating, setValidating] = useState(false)
  const [logTaskId, setLogTaskId] = useState<number | null>(selectedTaskId)

  const logTask: Task | null = logTaskId
    ? allTasks.find((t) => t.id === logTaskId) ?? null
    : selectedTaskId
      ? allTasks.find((t) => t.id === selectedTaskId) ?? null
      : null

  const scrollRef = useRef<HTMLDivElement>(null)

  // ---- tests: runnable verification commands of project tasks ----
  const verifyTargets = useMemo(
    () =>
      projectTasks
        .filter((t) => (t.verify_commands?.length ?? 0) > 0)
        .slice(0, 12),
    [projectTasks],
  )

  const runVerify = async (cmd: string) => {
    if (projectId === null) return
    try {
      const result = await runCommand.mutateAsync({ command: cmd })
      setLastCommandResult({
        command: cmd,
        passed: result.passed,
        exit_code: result.exit_code,
        output: result.output,
        duration_ms: result.duration_ms,
        at: new Date().toISOString(),
        verified: result.verified_real_commands,
      })
      bumpWorkspaceRefresh()
      setBottomPanelTab('tests')
    } catch (error) {
      setLastCommandResult({
        command: cmd,
        passed: false,
        exit_code: -1,
        output: errorMessage(error),
        duration_ms: 0,
        at: new Date().toISOString(),
      })
      toast('error', '命令执行失败', errorMessage(error))
    }
  }

  const validate = async () => {
    if (projectId === null || !command.trim()) return
    setValidating(true)
    setValidateMsg(null)
    try {
      const result = await api.validateCommand(projectId, command.trim())
      setValidateMsg({ ok: result.ok, message: result.message })
    } catch (error) {
      setValidateMsg({ ok: false, message: errorMessage(error) })
    } finally {
      setValidating(false)
    }
  }

  const runCustom = async () => {
    if (!command.trim()) return
    await runVerify(command.trim())
  }

  // ---- logs: events of the focused task ----
  const logQuery = useQuery({
    queryKey: ['task-events', logTask?.id ?? null],
    queryFn: () => api.taskEvents((logTask as Task).id),
    enabled: logTask !== null,
    refetchInterval: 3000,
  })
  const events = logQuery.data?.events ?? []
  const eventsLoading = logQuery.isLoading
  const eventsError = logQuery.error

  // ---- diagnostics ----
  const diagnostics = useMemo<DiagnosticLine[]>(() => {
    const out: DiagnosticLine[] = []
    if (lastCommandResult && !lastCommandResult.passed) {
      const result: CommandRunResult = {
        passed: false,
        exit_code: lastCommandResult.exit_code,
        output: lastCommandResult.output,
        duration_ms: lastCommandResult.duration_ms,
        command: lastCommandResult.command,
      }
      out.push(...fromCommandResult(result, `测试命令 · ${lastCommandResult.command}`))
    }
    for (const t of projectTasks) {
      if (!['failed', 'rework', 'blocked', 'quota_exceeded'].includes(t.status)) continue
      const report = t.test_report
      const commands = report?.commands ?? []
      for (const cmd of commands) {
        if (cmd.passed === false) {
          const errorLines = extractErrorLines(cmd.output ?? '')
          const lines = errorLines.length ? errorLines.slice(0, 4) : [`$ ${cmd.command} 失败（退出码 ${cmd.exit_code ?? '—'}）`]
          for (const line of lines) {
            out.push({ taskId: t.id, taskTitle: t.title, source: 'verify', line, hint: diagnose(line) })
          }
        }
      }
      const selfFailures = report?.adapter_selfcheck?.failures ?? []
      for (const line of selfFailures.slice(0, 3)) {
        out.push({ taskId: t.id, taskTitle: t.title, source: 'verify', line, hint: '适配器自检失败：检查模型输出格式与凭据配置' })
      }
      if (t.status_detail) {
        out.push({ taskId: t.id, taskTitle: t.title, source: 'event', line: t.status_detail, hint: diagnose(t.status_detail) })
      }
      if (out.length >= 30) break
    }
    return out.slice(0, 40)
  }, [lastCommandResult, projectTasks])

  const failedCount = projectTasks.filter((t) => ['failed', 'rework', 'blocked', 'quota_exceeded'].includes(t.status)).length

  if (projectId === null) return null

  return (
    <section
      className="relative flex shrink-0 flex-col border-t border-border bg-bg-elev"
      style={{ height: bottomPanelOpen ? bottomPanelHeight : 30 }}
      aria-label="底部面板"
      data-testid="bottom-panel"
    >
      {bottomPanelOpen && (
        <div
          role="separator"
          aria-orientation="horizontal"
          className="absolute -top-[3px] left-0 right-0 z-10 h-[6px] cursor-row-resize"
          onMouseDown={(e) => {
            dragRef.current = { startY: e.clientY, startH: bottomPanelHeight }
            const move = (ev: MouseEvent) => {
              if (!dragRef.current) return
              setBottomPanelHeight(dragRef.current.startH - (ev.clientY - dragRef.current.startY))
            }
            const up = () => {
              dragRef.current = null
              window.removeEventListener('mousemove', move)
              window.removeEventListener('mouseup', up)
            }
            window.addEventListener('mousemove', move)
            window.addEventListener('mouseup', up)
          }}
        />
      )}
      <div className="flex h-[30px] shrink-0 items-center gap-0.5 border-b border-border px-1.5">
        {TABS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            data-active={bottomPanelTab === key ? 'true' : undefined}
            onClick={() => {
              setBottomPanelTab(key)
              if (!bottomPanelOpen) setBottomPanelOpen(true)
            }}
            className={clsx(
              'inline-flex h-[24px] items-center gap-1.5 rounded-[5px] px-2 text-[11.5px] font-medium transition-colors',
              bottomPanelOpen && bottomPanelTab === key ? 'bg-bg-active text-text' : 'text-text-muted hover:text-text',
            )}
          >
            <Icon size={12} />
            {label}
            {key === 'diagnostics' && (failedCount > 0 || (lastCommandResult && !lastCommandResult.passed)) && (
              <span className="badge badge-danger h-[16px] px-1 text-[10px]">{failedCount || 1}</span>
            )}
          </button>
        ))}
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            className="btn btn-icon h-[24px] w-[24px]"
            onClick={() => setBottomPanelOpen(!bottomPanelOpen)}
            title={bottomPanelOpen ? '收起底部面板' : '展开底部面板'}
            aria-label={bottomPanelOpen ? '收起底部面板' : '展开底部面板'}
          >
            {bottomPanelOpen ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
          </button>
          {bottomPanelOpen && (
            <button
              type="button"
              className="btn btn-icon h-[24px] w-[24px]"
              onClick={() => setBottomPanelOpen(false)}
              aria-label="关闭底部面板"
              title="关闭"
            >
              <X size={13} />
            </button>
          )}
        </div>
      </div>

      {bottomPanelOpen && (
        <div className="min-h-0 flex-1 overflow-hidden">
          {bottomPanelTab === 'terminal' && (
            <TerminalView projectId={projectId} cwd={undefined} />
          )}

          {bottomPanelTab === 'tests' && (
            <div className="flex h-full min-h-0 flex-col">
              <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-border px-2.5 py-1.5">
                <form
                  className="flex min-w-0 flex-1 items-center gap-1.5"
                  onSubmit={(e) => {
                    e.preventDefault()
                    void runCustom()
                  }}
                >
                  <span className="mono shrink-0 text-[11px] text-text-faint">$</span>
                  <input
                    className="input h-[26px] min-w-0 flex-1 text-[12px]"
                    placeholder="输入测试命令（只读守卫白名单内），如 python -m pytest -q"
                    value={command}
                    onChange={(e) => {
                      setCommand(e.target.value)
                      setValidateMsg(null)
                    }}
                    aria-label="自定义测试命令"
                  />
                  <button type="button" className="btn btn-sm" onClick={() => void validate()} disabled={!command.trim() || validating}>
                    {validating ? <Spinner size={11} /> : null}
                    校验
                  </button>
                  <button type="submit" className="btn btn-primary btn-sm" disabled={!command.trim() || runCommand.isPending}>
                    {runCommand.isPending ? <Spinner size={11} /> : <Play size={11} />}
                    运行
                  </button>
                </form>
                {validateMsg && (
                  <span
                    className={clsx(
                      'w-full truncate text-[11px]',
                      validateMsg.ok ? 'text-success' : 'text-danger',
                    )}
                    title={validateMsg.message}
                  >
                    {validateMsg.ok ? '✓ ' : '✗ '}
                    {validateMsg.message}
                  </span>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-border px-2.5 py-1.5">
                <span className="shrink-0 text-[11px] text-text-faint">任务验证命令：</span>
                {verifyTargets.length === 0 && (
                  <span className="text-[11px] text-text-faint">当前项目任务未配置 verify_commands</span>
                )}
                {verifyTargets.map((t) => (
                  <span key={t.id} className="flex shrink-0 items-center gap-1">
                    {(t.verify_commands ?? []).map((cmd, idx) => (
                      <button
                        key={`${t.id}-${idx}`}
                        type="button"
                        className="mono inline-flex h-[22px] max-w-[260px] items-center gap-1 truncate rounded-[4px] border border-border bg-bg px-1.5 text-[10.5px] text-text-muted hover:border-border-strong hover:text-text"
                        onClick={() => void runVerify(cmd)}
                        disabled={runCommand.isPending}
                        title={`任务 #${t.id} ${t.title} · 点击运行`}
                      >
                        <Play size={9} className="shrink-0" />
                        <span className="truncate">{cmd}</span>
                      </button>
                    ))}
                  </span>
                ))}
              </div>
              <div className="min-h-0 flex-1 overflow-auto p-2.5">
                {runCommand.isPending && (
                  <div className="mb-2 flex items-center gap-2 text-[11.5px] text-text-muted">
                    <Spinner size={12} /> 正在运行守卫命令…
                  </div>
                )}
                {!lastCommandResult && !runCommand.isPending && (
                  <EmptyState
                    icon={<FlaskConical size={18} />}
                    title="尚未运行测试或验证命令"
                    description="选择任务验证命令或输入只读守卫白名单内的命令（如 python -m pytest -q）运行，结果、退出码与耗时显示在这里。"
                  />
                )}
                {lastCommandResult && (
                  <div>
                    <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[11.5px]">
                      <span
                        className={clsx(
                          'badge',
                          lastCommandResult.passed ? 'badge-success' : 'badge-danger',
                        )}
                      >
                        {lastCommandResult.passed ? '通过' : '失败'}
                      </span>
                      <span className="mono text-text-faint">退出码 {lastCommandResult.exit_code ?? '—'}</span>
                      <span className="mono text-text-faint">{lastCommandResult.duration_ms} ms</span>
                      {lastCommandResult.verified && <span className="badge badge-info">真实命令回执</span>}
                      <span className="mono min-w-0 flex-1 truncate text-text-muted" title={lastCommandResult.command}>
                        $ {lastCommandResult.command}
                      </span>
                    </div>
                    <pre className="mono max-h-[300px] overflow-auto whitespace-pre-wrap break-words rounded-[6px] border border-border bg-code-bg p-2 text-[11px] leading-relaxed text-text">
                      {lastCommandResult.output || '（无输出）'}
                    </pre>
                  </div>
                )}
              </div>
            </div>
          )}

          {bottomPanelTab === 'logs' && (
            <div className="flex h-full min-h-0 flex-col">
              <div className="flex shrink-0 items-center gap-2 border-b border-border px-2.5 py-1.5">
                <span className="text-[11px] text-text-faint">任务</span>
                <select
                  className="select h-[24px] max-w-[320px] text-[11.5px]"
                  value={logTask?.id ?? ''}
                  onChange={(e) => setLogTaskId(e.target.value ? Number(e.target.value) : null)}
                  aria-label="选择要查看日志的任务"
                >
                  <option value="">未选择任务</option>
                  {projectTasks.map((t) => (
                    <option key={t.id} value={t.id}>
                      #{t.id} {t.title}
                    </option>
                  ))}
                </select>
                {logTask && (
                  <button
                    type="button"
                    className="btn btn-xs"
                    onClick={() => {
                      setSelectedTaskId(logTask.id)
                    }}
                    title="在任务与协作台中定位该任务"
                  >
                    <ListChecks size={11} />
                    定位任务
                  </button>
                )}
                <span className="ml-auto text-[11px] text-text-faint">{events.length} 条事件</span>
              </div>
              <div
                ref={scrollRef}
                className="min-h-0 flex-1 overflow-auto"
              >
                {!logTask && (
                  <EmptyState
                    icon={<ScrollText size={18} />}
                    title="选择任务查看运行日志"
                    description="运行日志来自后端任务事件流（task events）；选择项目中的任务即可实时查看。"
                  />
                )}
                {logTask && eventsLoading && (
                  <div className="flex items-center gap-2 p-3 text-[12px] text-text-muted">
                    <Spinner size={12} /> 正在加载事件…
                  </div>
                )}
                {logTask && eventsError && (
                  <div className="p-3 text-[12px] text-danger">{errorMessage(eventsError)}</div>
                )}
                {logTask && !eventsLoading && !eventsError && events.length === 0 && (
                  <EmptyState
                    icon={<ScrollText size={18} />}
                    title="该任务还没有事件"
                    description="任务开始执行后，事件会实时出现在这里。"
                  />
                )}
                <div className="divide-y divide-border">
                  {events.map((ev) => {
                    const payload = (ev.payload ?? {}) as Record<string, unknown>
                    const text =
                      typeof payload.text === 'string'
                        ? payload.text
                        : typeof payload.message === 'string'
                          ? payload.message
                          : typeof payload.summary === 'string'
                            ? payload.summary
                            : JSON.stringify(payload)
                    return (
                      <div key={ev.id} className="flex items-start gap-2 px-3 py-1.5 text-[11.5px]">
                        <span className="mono w-[84px] shrink-0 text-[10.5px] text-text-faint">
                          {new Date(ev.ts).toLocaleTimeString('zh-CN', { hour12: false })}
                        </span>
                        <span className="badge shrink-0">{ev.type}</span>
                        <span className="mono min-w-0 flex-1 whitespace-pre-wrap break-words text-text-muted">
                          {text.length > 500 ? `${text.slice(0, 500)}…` : text}
                        </span>
                      </div>
                    )
                  })}
                </div>
              </div>
            </div>
          )}

          {bottomPanelTab === 'diagnostics' && (
            <div className="h-full overflow-auto p-2.5">
              {diagnostics.length === 0 ? (
                <EmptyState
                  icon={<AlertTriangle size={18} />}
                  title="当前没有可诊断的错误"
                  description="任务失败、验证命令失败或守卫拒绝时，这里会列出错误行、来源与定位提示。"
                />
              ) : (
                <ul className="space-y-1.5">
                  {diagnostics.map((d, i) => (
                    <li key={i} className="rounded-[6px] border border-border bg-bg px-2.5 py-1.5">
                      <div className="flex items-start gap-2">
                        <AlertTriangle size={12} className="mt-[3px] shrink-0 text-danger" />
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-text-faint">
                            <span>{d.source === 'verify' ? '验证输出' : '任务错误'}</span>
                            <span className="text-border-strong">·</span>
                            {d.taskId > 0 ? (
                              <button
                                type="button"
                                className="truncate text-accent-strong hover:underline"
                                onClick={() => setSelectedTaskId(d.taskId)}
                              >
                                #{d.taskId} {d.taskTitle}
                              </button>
                            ) : (
                              <span className="truncate">{d.taskTitle}</span>
                            )}
                          </div>
                          <div className="mono mt-0.5 whitespace-pre-wrap break-words text-[11.5px] text-danger">{d.line}</div>
                          <div className="mt-0.5 text-[11px] text-text-muted">{d.hint}</div>
                        </div>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
