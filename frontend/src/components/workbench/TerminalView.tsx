import { localSocket } from '../../lib/desktopSession'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import { WebLinksAddon } from '@xterm/addon-web-links'
import { RefreshCw, RotateCcw, WifiOff } from 'lucide-react'
import clsx from 'clsx'
import '@xterm/xterm/css/xterm.css'
import { terminalWsUrl, errorMessage } from '../../lib/api'
import { useTerminalInfo } from '../../lib/queries'
import { Spinner } from '../ui/primitives'
import type { TerminalWsFrame } from '../../lib/types'

type TermStatus = 'idle' | 'connecting' | 'ready' | 'closed' | 'error'

const THEME = {
  background: '#0c0e12',
  foreground: '#d9dde8',
  cursor: '#8c93e8',
  cursorAccent: '#0c0e12',
  selectionBackground: 'rgba(140,147,232,0.32)',
  black: '#16181f',
  red: '#e28181',
  green: '#66b992',
  yellow: '#d7ad68',
  blue: '#77acd9',
  magenta: '#b49adf',
  cyan: '#78c6c0',
  white: '#d9dde8',
  brightBlack: '#5a6272',
  brightRed: '#f0a1a1',
  brightGreen: '#8fd3b1',
  brightYellow: '#e6c48c',
  brightBlue: '#9fc4e8',
  brightMagenta: '#cbb7ee',
  brightCyan: '#9adcd7',
  brightWhite: '#f4f5fb',
}

function decodeBase64(data: string): Uint8Array {
  const binary = atob(data)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
  return bytes
}

function encodeUtf8(data: string): string {
  const bytes = new TextEncoder().encode(data)
  let binary = ''
  for (let i = 0; i < bytes.length; i += 1) binary += String.fromCharCode(bytes[i])
  return btoa(binary)
}

/**
 * xterm.js terminal wired to the backend PTY bridge (WS /api/ws/terminal?project_id=).
 * The backend reports the real PTY backend (winpty on Windows, posix-pty elsewhere);
 * when no PTY is available the panel says so instead of faking a shell.
 */
export function TerminalView({ projectId, projectName, cwd }: { projectId: number; projectName?: string; cwd?: string }) {
  const hostRef = useRef<HTMLDivElement>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const [status, setStatus] = useState<TermStatus>('idle')
  const [error, setError] = useState<string | null>(null)
  const [info, setInfo] = useState<{ backend?: string; shell?: string; cwd?: string } | null>(null)
  const [nonce, setNonce] = useState(0)
  const infoQuery = useTerminalInfo()

  const sendResize = useCallback(() => {
    const ws = wsRef.current
    const term = termRef.current
    if (!ws || !term || ws.readyState !== WebSocket.OPEN) return
    ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
  }, [])

  useEffect(() => {
    const host = hostRef.current
    if (!host) return
    let disposed = false
    const term = new Terminal({
      fontFamily: 'Geist Mono Variable, Cascadia Code, Consolas, monospace',
      fontSize: 12,
      lineHeight: 1.25,
      cursorBlink: true,
      convertEol: false,
      scrollback: 4000,
      theme: THEME,
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    try {
      term.loadAddon(new WebLinksAddon())
    } catch {
      /* links addon is optional */
    }
    term.open(host)
    termRef.current = term
    fitRef.current = fit
    requestAnimationFrame(() => {
      try {
        fit.fit()
      } catch {
        /* host not laid out yet */
      }
    })

    const projectIdNum = projectId
    let closedByUs = false
    setStatus('connecting')
    setError(null)
    term.writeln(`\x1b[38;5;247m正在连接终端（项目 #${projectIdNum}）…\x1b[0m`)

    let ws: WebSocket
    try {
      ws = localSocket(terminalWsUrl(projectIdNum))
    } catch (err) {
      setStatus('error')
      setError(errorMessage(err))
      return () => term.dispose()
    }
    wsRef.current = ws
    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      if (disposed) return
      try {
        fit.fit()
      } catch {
        /* ignore */
      }
      ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
    }
    ws.onmessage = (event) => {
      if (disposed) return
      let frame: TerminalWsFrame
      try {
        frame = JSON.parse(String(event.data)) as TerminalWsFrame
      } catch {
        term.write(String(event.data))
        return
      }
      if (frame.type === 'data' && typeof frame.data === 'string') {
        term.write(decodeBase64(frame.data))
      } else if (frame.type === 'ready') {
        setStatus('ready')
        setInfo({ backend: frame.backend, shell: frame.shell, cwd: frame.cwd })
        term.writeln(
          `\x1b[38;5;247m终端已就绪 · ${frame.backend ?? ''} · ${frame.shell ?? ''} · ${frame.cwd ?? ''}\x1b[0m`,
        )
        sendResize()
      } else if (frame.type === 'exit') {
        setStatus('closed')
        term.writeln(`\r\n\x1b[38;5;247m[终端进程已退出，退出码 ${frame.code ?? '?'}]\x1b[0m`)
      } else if (frame.type === 'error') {
        setStatus('error')
        setError(frame.message ?? '终端连接出错')
        term.writeln(`\r\n\x1b[31m[终端错误] ${frame.message ?? '未知错误'}\x1b[0m`)
      }
    }
    ws.onerror = () => {
      if (disposed) return
      setStatus('error')
      setError('终端 WebSocket 连接失败（本地后端可能未启动或 PTY 不可用）')
    }
    ws.onclose = () => {
      if (disposed || closedByUs) return
      setStatus((prev) => (prev === 'error' ? 'error' : 'closed'))
    }

    const inputDisposable = term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'input', data: encodeUtf8(data) }))
      }
    })

    const resizeObserver = new ResizeObserver(() => {
      try {
        fit.fit()
        sendResize()
      } catch {
        /* ignore */
      }
    })
    resizeObserver.observe(host)

    return () => {
      disposed = true
      closedByUs = true
      resizeObserver.disconnect()
      inputDisposable.dispose()
      try {
        ws.close()
      } catch {
        /* ignore */
      }
      term.dispose()
      termRef.current = null
      fitRef.current = null
      wsRef.current = null
    }
  }, [projectId, nonce, sendResize])

  const reconnect = () => setNonce((n) => n + 1)

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#0c0e12] text-[11.5px]">
      <div className="flex h-[30px] shrink-0 items-center gap-2 border-b border-border bg-bg-elev px-2.5">
        <span
          className={clsx(
            'h-[7px] w-[7px] rounded-full',
            status === 'ready' ? 'bg-success' : status === 'connecting' ? 'animate-pulse-dot bg-warn' : 'bg-danger',
          )}
        />
        <span className="truncate text-text-muted">
          {status === 'ready'
            ? `PTY · ${info?.backend ?? '—'} · ${info?.shell ?? '—'}`
            : status === 'connecting'
              ? '正在连接 PTY…'
              : status === 'error'
                ? '终端不可用'
                : '终端已断开'}
        </span>
        <span className="truncate text-[10.5px] text-text-faint" title={info?.cwd ?? cwd}>
          {projectName ? `${projectName} · ` : ''}
          {info?.cwd ?? cwd ?? ''}
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          {infoQuery.data && (
            <span className="hidden text-[10.5px] text-text-faint lg:inline">
              {infoQuery.data.desktop_native}
            </span>
          )}
          <button type="button" className="btn btn-icon h-[22px] w-[22px]" onClick={reconnect} title="重新连接终端">
            <RotateCcw size={12} />
          </button>
        </div>
      </div>
      {error && (
        <div className="flex shrink-0 items-center gap-2 border-b border-border bg-danger-soft px-2.5 py-1.5 text-[11px] text-danger">
          <WifiOff size={12} className="shrink-0" />
          <span className="min-w-0 flex-1 truncate" title={error}>
            {error}
          </span>
          <button type="button" className="btn btn-xs" onClick={reconnect}>
            <RefreshCw size={10} />
            重试
          </button>
        </div>
      )}
      {status === 'connecting' && (
        <div className="flex items-center gap-2 px-2.5 py-1 text-[11px] text-text-faint">
          <Spinner size={11} /> 正在启动交互式终端…
        </div>
      )}
      <div ref={hostRef} className="min-h-0 flex-1 overflow-hidden px-1 pt-1" data-testid="terminal-host" />
    </div>
  )
}
