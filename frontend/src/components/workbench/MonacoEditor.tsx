import { useEffect, useMemo, useRef, useState } from 'react'
import Editor, { DiffEditor, loader } from '@monaco-editor/react'
import type { editor as MonacoNs } from 'monaco-editor'
import { api } from '../../lib/api'
import { Check, Copy, FileCode2, Search } from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'
import { useProjectArtifacts } from '../../lib/queries'
import { isProbablyBinary, TEXT_ARTIFACT_RE, useArtifactContent } from './useArtifactContent'

// Serve Monaco from the local AMD bundle under public/monaco/vs (no CDN at runtime).
loader.config({ paths: { vs: '/monaco/vs' } })

let configured = false

/**
 * Configure Monaco once (workers + custom themes). Safe to call repeatedly.
 * Monaco is loaded at runtime from the local AMD bundle under public/monaco/vs, so the
 * `m` passed here is the runtime monaco namespace (not a bundler import).
 */
function configureMonaco(m: typeof MonacoNs & { editor: typeof MonacoNs } | Record<string, unknown>) {
  if (configured) return
  configured = true
  const win = window as unknown as {
    MonacoEnvironment?: { getWorkerUrl: (moduleId: string, label: string) => string }
  }
  if (!win.MonacoEnvironment) {
    // AMD build: worker URLs point at the local AMD bundle under public/monaco/vs and
    // the bundle's own loader (require) creates the Worker. No bundler import of monaco-editor,
    // so no multi-megabyte worker chunks are emitted into the Vite output.
    win.MonacoEnvironment = {
      getWorkerUrl(_moduleId: string, label: string) {
        const file =
          label === 'json'
            ? 'language/json/json.worker.js'
            : label === 'css' || label === 'scss' || label === 'less'
              ? 'language/css/css.worker.js'
              : label === 'html' || label === 'handlebars' || label === 'razor'
                ? 'language/html/html.worker.js'
                : label === 'typescript' || label === 'javascript'
                  ? 'language/typescript/ts.worker.js'
                  : 'editor/editor.worker.js'
        return `/monaco/vs/${file}`
      },
    }
  }
  const editorNs = (m as { editor?: typeof MonacoNs }).editor
  if (!editorNs || typeof editorNs.defineTheme !== 'function') return
  try {
    editorNs.defineTheme('qf-dark', {
      base: 'vs-dark',
      inherit: true,
      rules: [
        { token: 'comment', foreground: '6b7585', fontStyle: 'italic' },
        { token: 'keyword', foreground: 'a7adf5' },
        { token: 'string', foreground: '8fd3b1' },
        { token: 'number', foreground: 'e6c48c' },
        { token: 'type', foreground: '9fc4e8' },
      ],
      colors: {
        'editor.background': '#0f1115',
        'editor.lineHighlightBackground': '#161a22',
        'editorLineNumber.foreground': '#4d5566',
        'editorLineNumber.activeForeground': '#a7adf5',
        'editor.selectionBackground': '#3a4a74',
        'editorGutter.background': '#0f1115',
        'editorWidget.background': '#15181e',
        'editorWidget.border': '#272c36',
        'input.background': '#10131a',
        'scrollbarSlider.background': '#333a4780',
      },
    })
    editorNs.defineTheme('qf-light', {
      base: 'vs',
      inherit: true,
      rules: [
        { token: 'comment', foreground: '888e99', fontStyle: 'italic' },
        { token: 'keyword', foreground: '3f47a6' },
        { token: 'string', foreground: '2e7c5a' },
      ],
      colors: {
        'editor.background': '#faf9f6',
        'editor.lineHighlightBackground': '#f1f0ec',
        'editorLineNumber.foreground': '#a5a198',
        'editorLineNumber.activeForeground': '#3f47a6',
        'editor.selectionBackground': '#c9cdf0',
        'editorGutter.background': '#faf9f6',
      },
    })
  } catch {
    /* theme already defined */
  }
}

export function languageForPath(path: string | null): string {
  if (!path) return 'plaintext'
  const lower = path.toLowerCase()
  const ext = lower.includes('.') ? lower.slice(lower.lastIndexOf('.')) : ''
  const map: Record<string, string> = {
    '.ts': 'typescript',
    '.tsx': 'typescript',
    '.js': 'javascript',
    '.jsx': 'javascript',
    '.mjs': 'javascript',
    '.cjs': 'javascript',
    '.json': 'json',
    '.py': 'python',
    '.rs': 'rust',
    '.go': 'go',
    '.java': 'java',
    '.c': 'c',
    '.h': 'c',
    '.cpp': 'cpp',
    '.hpp': 'cpp',
    '.cs': 'csharp',
    '.css': 'css',
    '.scss': 'scss',
    '.less': 'less',
    '.html': 'html',
    '.htm': 'html',
    '.md': 'markdown',
    '.markdown': 'markdown',
    '.yml': 'yaml',
    '.yaml': 'yaml',
    '.toml': 'ini',
    '.ini': 'ini',
    '.cfg': 'ini',
    '.sql': 'sql',
    '.sh': 'shell',
    '.bash': 'shell',
    '.ps1': 'powershell',
    '.xml': 'xml',
    '.txt': 'plaintext',
    '.lock': 'plaintext',
    '.gitignore': 'plaintext',
  }
  return map[ext] ?? 'plaintext'
}

function basename(path: string): string {
  const parts = path.split(/[\\/]/)
  return parts[parts.length - 1] || path
}

/**
 * Code workspace: Monaco editor (read-only preview) + Diff editor + file search.
 * Files come from the backend's artifacts for the selected project; when a path is not among
 * the artifacts the editor states that plainly (no fake file-tree backend, no fake content).
 *
 * When `mode === 'diff'`, shows a diff editor between two contents (used by the Git/Review panels).
 */
export function MonacoEditor({
  path,
  content,
  original,
  modified,
  mode = 'edit',
  readOnly = true,
  height = '100%',
  emptyHint,
  footer,
  onPathChange,
  history,
}: {
  path: string | null
  content?: string
  original?: string
  modified?: string
  mode?: 'edit' | 'diff'
  readOnly?: boolean
  height?: string | number
  emptyHint?: string
  footer?: React.ReactNode
  onPathChange?: (path: string | null) => void
  history?: string[]
}) {
  const { resolvedTheme, activeFilePath, setActiveFilePath, selectedProjectId, toast } = useAppState()
  const projectId = selectedProjectId
  const artifactsQuery = useProjectArtifacts(projectId)
  const artifacts = artifactsQuery.data ?? []
  const [editor, setEditor] = useState<MonacoNs.IStandaloneCodeEditor | null>(null)
  const monacoRef = useRef<typeof MonacoNs & { KeyMod: { CtrlCmd: number }; KeyCode: { KeyF: number } } | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchText, setSearchText] = useState('')
  const [matches, setMatches] = useState<Array<{ path: string; line: number; text: string }>>([])
  const [searching, setSearching] = useState(false)
  const [copied, setCopied] = useState(false)
  const searchInputRef = useRef<HTMLInputElement>(null)

  const activePath = path ?? activeFilePath

  // Resolve the artifact matching the active path (artifact paths are relative to the project).
  const activeArtifact = useMemo(() => {
    if (!activePath) return null
    const normalized = activePath.replace(/\\/g, '/').replace(/^\.\//, '')
    return (
      artifacts.find((a) => a.path.replace(/\\/g, '/') === normalized) ??
      artifacts.find((a) => a.path.replace(/\\/g, '/').endsWith(`/${normalized}`)) ??
      null
    )
  }, [artifacts, activePath])

  const loaded = useArtifactContent(mode === 'edit' && content === undefined ? activeArtifact : null)

  const effectiveContent = content !== undefined ? content : activeArtifact ? loaded.text : ''

  const contentState: 'loading' | 'error' | 'missing' | 'ready' =
    content !== undefined
      ? 'ready'
      : !activePath
        ? 'missing'
        : artifactsQuery.isLoading
          ? 'loading'
          : !activeArtifact
            ? 'missing'
            : loaded.loading
              ? 'loading'
              : loaded.error
                ? 'error'
                : 'ready'

  const selectPath = (next: string) => {
    if (onPathChange) onPathChange(next)
    else setActiveFilePath(next, projectId)
  }

  // Worker setup: configure before first mount via loader.
  const handleBeforeMount = (m: unknown) => {
    configureMonaco(m as Parameters<typeof configureMonaco>[0])
    monacoRef.current = m as typeof monacoRef.current
  }

  const handleMount = (ed: MonacoNs.IStandaloneCodeEditor) => {
    setEditor(ed)
    ed.addAction({
      id: 'qf-find',
      label: '查找',
      keybindings: [
        (monacoRef.current?.KeyMod.CtrlCmd ?? 2048) | (monacoRef.current?.KeyCode.KeyF ?? 36),
      ],
      run: () => {
        setSearchOpen(true)
        window.setTimeout(() => searchInputRef.current?.focus(), 20)
      },
    })
  }

  // Search inside the current document via Monaco find, plus a bounded scan over project artifacts.
  const runFileSearch = async () => {
    const q = searchText.trim()
    if (!q) {
      setMatches([])
      return
    }
    // Apply the query to Monaco's own find widget (rather than leaving it empty) so
    // in-document matches are highlighted, then scan the project's text artifacts.
    if (editor) {
      const findController = editor.getContribution('editor.contrib.findController') as
        | { setSearchString?: (text: string) => void }
        | null
      try {
        findController?.setSearchString?.(q)
      } catch {
        /* find controller shape varies between Monaco builds */
      }
    }
    const candidates = artifacts.filter((a) => TEXT_ARTIFACT_RE.test(a.path) || a.kind === 'code' || a.kind === 'doc')
    if (!candidates.length) {
      setMatches([])
      return
    }
    setSearching(true)
    try {
      const results: Array<{ path: string; line: number; text: string }> = []
      for (const a of candidates.slice(0, 24)) {
        if (results.length >= 50) break
        try {
          const { blob } = await api.artifactContent(a.id)
          if (blob.size > 400_000) continue
          const text = await blob.text()
          const lines = text.split(/\r?\n/)
          for (let i = 0; i < lines.length && results.length < 50; i += 1) {
            if (lines[i].toLowerCase().includes(q.toLowerCase())) {
              results.push({ path: a.path, line: i + 1, text: lines[i].trim().slice(0, 160) })
            }
          }
        } catch {
          /* unreadable artifact — skip */
        }
      }
      setMatches(results)
    } finally {
      setSearching(false)
    }
  }

  const copyContent = async () => {
    try {
      await navigator.clipboard.writeText(mode === 'diff' ? `${modified ?? ''}` : effectiveContent)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1400)
    } catch {
      toast('error', '复制失败', '当前环境不允许访问剪贴板')
    }
  }

  const fileOptions = useMemo(
    () => artifacts.filter((a) => !isProbablyBinary(a.path)).slice(0, 200),
    [artifacts],
  )

  const monacoTheme = resolvedTheme === 'dark' ? 'qf-dark' : 'qf-light'

  return (
    <div className="flex h-full min-h-0 flex-col bg-bg">
      <div className="flex h-[34px] shrink-0 items-center gap-2 border-b border-border bg-bg-elev px-2.5">
        <FileCode2 size={13} className="shrink-0 text-accent-strong" />
        <span className="mono min-w-0 flex-1 truncate text-[12px] text-text" title={activePath ?? ''}>
          {activePath ?? '未选择文件'}
        </span>
        {activePath && <span className="badge shrink-0">{languageForPath(activePath)}</span>}
        <span className="badge shrink-0" title="编辑器为只读预览，修改文件请通过后端的受控写入接口">
          只读
        </span>
        <button
          type="button"
          className={clsx('btn btn-icon h-[24px] w-[24px]', searchOpen && 'bg-bg-hover text-text')}
          onClick={() => {
            setSearchOpen((v) => !v)
            window.setTimeout(() => searchInputRef.current?.focus(), 30)
          }}
          title="在文件中查找 (Ctrl+F)"
          aria-label="打开文件内搜索"
        >
          <Search size={13} />
        </button>
        {mode === 'edit' && (
          <button
            type="button"
            className="btn btn-icon h-[24px] w-[24px]"
            onClick={() => void copyContent()}
            title="复制当前内容"
            aria-label="复制内容"
          >
            {copied ? <Check size={13} className="text-success" /> : <Copy size={13} />}
          </button>
        )}
      </div>

      {searchOpen && (
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-bg-elev px-2.5 py-1.5">
          <div className="flex min-w-0 flex-1 items-center gap-1.5">
            <Search size={12} className="text-text-faint" />
            <input
              ref={searchInputRef}
              className="input h-[26px] min-w-0 flex-1 text-[12px]"
              placeholder="在当前文件中查找（Ctrl+F），或回车同时在项目可见成果文件中搜索…"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  void runFileSearch()
                } else if (e.key === 'Escape') {
                  setSearchOpen(false)
                }
              }}
              aria-label="文件内搜索关键词"
            />
            <button type="button" className="btn btn-sm" onClick={() => void runFileSearch()} disabled={searching || !searchText.trim()}>
              {searching ? '搜索中…' : '搜索'}
            </button>
            <button
              type="button"
              className="btn btn-icon h-[26px] w-[26px]"
              onClick={() => {
                setSearchOpen(false)
                setMatches([])
                setSearchText('')
              }}
              aria-label="关闭搜索"
            >
              ✕
            </button>
          </div>
          {editor && (
            <span className="text-[11px] text-text-faint">
              当前文件内查找：
              <button type="button" className="text-accent-strong hover:underline" onClick={() => editor.getAction('actions.find')?.run()}>
                打开 Monaco 查找
              </button>
            </span>
          )}
          {matches.length > 0 && (
            <ul className="max-h-[120px] w-full overflow-auto rounded-[6px] border border-border bg-bg">
              {matches.map((m, i) => (
                <li key={i}>
                  <button
                    type="button"
                    className="flex w-full items-center gap-2 px-2 py-1 text-left text-[11px] hover:bg-bg-hover"
                    onClick={() => selectPath(m.path)}
                  >
                    <span className="mono w-[120px] shrink-0 truncate text-text-faint">
                      {m.path}:{m.line}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-text-muted">{m.text}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="relative min-h-0 flex-1">
        {mode === 'diff' ? (
          <DiffEditor
            height={height}
            theme={monacoTheme}
            original={original ?? ''}
            modified={modified ?? ''}
            language={languageForPath(activePath)}
            beforeMount={handleBeforeMount}
            options={{
              readOnly: true,
              renderSideBySide: true,
              minimap: { enabled: false },
              fontSize: 12,
              fontFamily: 'Geist Mono Variable, Cascadia Code, Consolas, monospace',
              renderOverviewRuler: false,
              scrollBeyondLastLine: false,
              automaticLayout: true,
            }}
            loading={<div className="flex h-full items-center justify-center text-[12px] text-text-muted">正在加载编辑器…</div>}
          />
        ) : activePath && contentState === 'loading' ? (
          <div className="flex h-full items-center justify-center text-[12px] text-text-muted" role="status">
            <span className="mr-2 inline-block h-3 w-3 animate-spin rounded-full border-2 border-border-strong border-t-accent" />
            正在加载文件内容…
          </div>
        ) : activePath && contentState === 'error' ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
            <FileCode2 size={22} className="text-danger" />
            <div className="text-[13px] font-medium text-text">无法读取文件内容</div>
            <p className="max-w-[380px] break-words text-[12px] leading-relaxed text-text-muted">{loaded.error}</p>
            <button type="button" className="btn btn-sm" onClick={() => selectPath(activePath)}>
              重试
            </button>
          </div>
        ) : activePath && contentState === 'missing' ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
            <FileCode2 size={22} className="text-text-faint" />
            <div className="text-[13px] font-medium text-text">该文件不在项目成果中</div>
            <p className="max-w-[420px] text-[12px] leading-relaxed text-text-muted">
              <span className="mono">{activePath}</span> 不是 QuotaForge 记录的项目成果，后端目前没有任意工作区文件的读取接口，因此无法展示其内容。你可以在下方终端查看文件，或切换到项目成果中的文件。
            </p>
          </div>
        ) : activePath && contentState === 'ready' ? (
          <Editor
            height={height}
            theme={monacoTheme}
            path={activePath}
            language={languageForPath(activePath)}
            value={effectiveContent}
            beforeMount={handleBeforeMount}
            onMount={handleMount}
            options={{
              readOnly,
              minimap: { enabled: false },
              fontSize: 12.5,
              lineHeight: 20,
              fontFamily: 'Geist Mono Variable, Cascadia Code, Consolas, monospace',
              fontLigatures: true,
              scrollBeyondLastLine: false,
              automaticLayout: true,
              tabSize: 2,
              smoothScrolling: true,
              renderWhitespace: 'selection',
              padding: { top: 10 },
              wordWrap: 'off',
            }}
            loading={<div className="flex h-full items-center justify-center text-[12px] text-text-muted">正在加载 Monaco 编辑器…</div>}
          />
        ) : (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
            <FileCode2 size={22} className="text-text-faint" />
            <div className="text-[13px] font-medium text-text">打开文件预览</div>
            <p className="max-w-[380px] text-[12px] leading-relaxed text-text-muted">
              {emptyHint ??
                '从左侧文件树选择文件，或从下方项目成果中选择一个文件，在 Monaco 中查看语法高亮、执行文件内搜索。只读预览，不修改文件。'}
            </p>
            {fileOptions.length > 0 ? (
              <div className="mt-2 flex max-h-[160px] max-w-[420px] flex-wrap justify-center gap-1.5 overflow-auto">
                {fileOptions.map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    className="mono max-w-[220px] truncate rounded-[4px] border border-border bg-bg-elev2 px-2 py-1 text-[11px] text-text-muted hover:border-border-strong hover:text-text"
                    onClick={() => selectPath(a.path)}
                    title={a.path}
                  >
                    {basename(a.path)}
                  </button>
                ))}
              </div>
            ) : !projectId ? (
              <span className="text-[11px] text-text-faint">尚未选择项目</span>
            ) : !artifactsQuery.isLoading ? (
              <span className="text-[11px] text-text-faint">项目还没有可预览的成果文件</span>
            ) : null}
          </div>
        )}
      </div>

      {footer && <div className="shrink-0 border-t border-border bg-bg-elev px-2.5 py-1.5">{footer}</div>}
      {history && history.length > 0 && (
        <div className="flex shrink-0 items-center gap-1 overflow-x-auto border-t border-border bg-bg-elev px-2.5 py-1">
          <span className="shrink-0 text-[10.5px] text-text-faint">最近：</span>
          {history.map((h) => (
            <button
              key={h}
              type="button"
              className={clsx(
                'mono shrink-0 rounded-[4px] px-1.5 py-0.5 text-[10.5px]',
                h === activePath ? 'bg-bg-active text-text' : 'text-text-muted hover:text-text',
              )}
              onClick={() => selectPath(h)}
            >
              {basename(h)}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
