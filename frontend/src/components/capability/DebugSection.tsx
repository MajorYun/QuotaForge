import { useEffect, useRef, useState } from 'react'
import { Bug, Play, Send, Square } from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useProjects } from '../../lib/queries'
import { StateBadge } from './common'
import type { DebugSessionView } from '../../lib/types'

const STATE_META: Record<string, { label: string; tone: 'success' | 'info' | 'warn' | 'neutral' }> = {
  paused: { label: '已暂停（等待 pdb 命令）', tone: 'info' },
  running: { label: '运行中', tone: 'warn' },
  exited: { label: '已结束', tone: 'neutral' },
}

/**
 * Real ``python -m pdb`` bridge: start a project script under pdb, send pdb commands
 * (n / s / c / b 12 / p expr / q) and read the output produced by the process.
 */
export function DebugSection() {
  const { toast, selectedProjectId } = useAppState()
  const projectsQuery = useProjects()
  const projects = projectsQuery.data ?? []
  const [projectId, setProjectId] = useState<number | ''>('')
  const [script, setScript] = useState('')
  const [args, setArgs] = useState('')
  const [session, setSession] = useState<DebugSessionView | null>(null)
  const [sessionPid, setSessionPid] = useState<number | null>(null)
  const [output, setOutput] = useState('')
  const [command, setCommand] = useState('n')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const outputRef = useRef<HTMLPreElement | null>(null)

  useEffect(() => {
    if (projectId !== '' || projects.length === 0) return
    setProjectId(selectedProjectId !== null && projects.some((p) => p.id === selectedProjectId) ? selectedProjectId : projects[0].id)
  }, [projects, selectedProjectId, projectId])

  useEffect(() => {
    if (outputRef.current) outputRef.current.scrollTop = outputRef.current.scrollHeight
  }, [output])

  const start = async () => {
    if (projectId === '' || !script.trim()) {
      setError('请选择项目并填写项目内的 .py 脚本相对路径')
      return
    }
    setError('')
    setBusy(true)
    try {
      const res = await api.debugStart(projectId, { script: script.trim(), args: args.trim() ? args.trim().split(/\s+/) : [] })
      setSession(res)
      setSessionPid(projectId)
      setOutput(res.output)
      setCommand('n')
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const send = async (cmd?: string) => {
    const text = (cmd ?? command).trim()
    if (!session || sessionPid === null || !text) return
    setError('')
    setBusy(true)
    try {
      const res = await api.debugCommand(sessionPid, { session_id: session.session_id, command: text })
      setOutput((prev) => `${prev}${res.output}`)
      setSession({ ...session, state: res.state, exit_code: res.exit_code })
      if (cmd === undefined) setCommand('')
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const stop = async () => {
    if (!session || sessionPid === null) return
    setBusy(true)
    try {
      await api.debugStop(sessionPid, { session_id: session.session_id })
      setOutput((prev) => `${prev}\n[已结束调试会话]\n`)
      setSession(null)
      setSessionPid(null)
      toast('info', '调试会话已结束', session.script)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const meta = session ? STATE_META[session.state] ?? { label: session.state, tone: 'neutral' as const } : null

  return (
    <section className="rounded-[8px] border border-border bg-bg-elev" aria-label="调试会话">
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
        <Bug size={13} className="text-accent-strong" />
        <span className="text-[12px] font-medium text-text">调试会话（Python pdb 桥接）</span>
        {meta && session && <StateBadge tone={meta.tone}>{meta.label}</StateBadge>}
        {session && session.exit_code !== null && <span className="mono text-[11px] text-text-faint">exit {session.exit_code}</span>}
        <span className="ml-auto text-[11px] text-text-faint">
          POST /api/projects/{'{id}'}/debug/start · /command · /stop
        </span>
      </div>
      <div className="space-y-2.5 p-3">
        <div className="grid gap-2 sm:grid-cols-[minmax(0,160px)_minmax(0,1fr)_minmax(0,160px)_auto]">
          <div>
            <label className="label" htmlFor="debug-project">
              项目
            </label>
            <select
              id="debug-project"
              className="select mt-1 h-8 text-[12px]"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value === '' ? '' : Number(e.target.value))}
              disabled={!!session}
            >
              {projects.length === 0 && <option value="">尚无项目</option>}
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="debug-script">
              脚本（项目内相对路径 .py）
            </label>
            <input
              id="debug-script"
              className="input mono mt-1 h-8 text-[12px]"
              value={script}
              onChange={(e) => setScript(e.target.value)}
              placeholder="例如 calc.py 或 src/main.py"
              disabled={!!session}
            />
          </div>
          <div>
            <label className="label" htmlFor="debug-args">
              参数（空格分隔）
            </label>
            <input
              id="debug-args"
              className="input mono mt-1 h-8 text-[12px]"
              value={args}
              onChange={(e) => setArgs(e.target.value)}
              placeholder="可选"
              disabled={!!session}
            />
          </div>
          <div className="flex items-end">
            {session ? (
              <button type="button" className="btn btn-sm text-danger" disabled={busy} onClick={() => void stop()}>
                <Square size={12} />
                停止
              </button>
            ) : (
              <button type="button" className="btn btn-sm btn-primary" disabled={busy || projectId === '' || !script.trim()} onClick={() => void start()}>
                <Play size={12} />
                {busy ? '启动中…' : '启动调试'}
              </button>
            )}
          </div>
        </div>

        {error && (
          <div role="alert" className="rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
            {error}
          </div>
        )}

        {session && (
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-[180px] flex-1">
              <label className="label" htmlFor="debug-command">
                pdb 命令
              </label>
              <input
                id="debug-command"
                className="input mono mt-1 h-8 text-[12px]"
                value={command}
                onChange={(e) => setCommand(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    void send()
                  }
                }}
                placeholder="n 下一步 / s 进入 / c 继续 / b 12 断点 / p x 打印 / q 退出"
              />
            </div>
            <button type="button" className="btn btn-sm btn-primary" disabled={busy || !command.trim()} onClick={() => void send()}>
              <Send size={12} />
              发送
            </button>
            <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void send('q')} title="发送 q 退出 pdb">
              退出 pdb
            </button>
          </div>
        )}

        <pre
          ref={outputRef}
          aria-label="调试输出"
          className={clsx(
            'mono max-h-[240px] min-h-[96px] overflow-auto rounded-[6px] border border-border bg-code-bg p-2.5 text-[11.5px] leading-relaxed',
            output ? 'text-text' : 'text-text-faint',
          )}
        >
          {output || '尚未启动调试会话。启动后在此显示 pdb 的真实输出。'}
        </pre>
        <p className="text-[11px] leading-relaxed text-text-faint">
          这是真实 <span className="mono">python -m pdb</span> 进程桥接（不是 DAP）：命令语法与 pdb 一致；<span className="mono">c</span> 继续执行后若程序结束，pdb 会回到提示符（可发送 <span className="mono">q</span> 退出）。仅支持项目目录内的 .py 脚本，路径越界会被后端拒绝。
        </p>
      </div>
    </section>
  )
}
