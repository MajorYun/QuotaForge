import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  ArrowUpRight,
  Boxes,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Code2,
  Eye,
  FileCode2,
  FileDiff,
  FileText,
  Folder,
  FolderOpen,
  Image as ImageIcon,
  Info,
  ListChecks,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react'
import { useAllArtifacts, useProjects, useTask } from '../lib/queries'
import { useAppState } from '../lib/store'
import { api, errorMessage } from '../lib/api'
import type { Artifact } from '../lib/types'
import {
  EmptyState,
  ErrorState,
  InlineLoading,
  LoadingBlock,
  TaskStatusBadge,
} from '../components/ui/primitives'
import { CopyButton } from '../components/CopyButton'
import { MarkdownView } from '../components/MarkdownView'
import {
  artifactKindLabel,
  basename,
  dirname,
  formatBytes,
  formatDateTime,
  formatRelative,
  isImageArtifact,
  isTextArtifact,
  shortSha,
} from '../lib/format'

type PreviewMode = 'preview' | 'source'

interface TreeNode {
  name: string
  key: string
  folders: Map<string, TreeNode>
  files: Artifact[]
}

function buildTree(artifacts: Artifact[]): TreeNode[] {
  const roots = new Map<string, TreeNode>()
  for (const art of artifacts) {
    const projectKey = `p:${art.project_id}`
    const projectName = art.project_name || `项目 #${art.project_id}`
    if (!roots.has(projectKey)) roots.set(projectKey, { name: projectName, key: projectKey, folders: new Map(), files: [] })
    let node = roots.get(projectKey) as TreeNode
    const parts = art.path.replace(/\\/g, '/').split('/').filter(Boolean)
    for (let i = 0; i < parts.length - 1; i += 1) {
      const segment = parts[i]
      const key = `${node.key}/${segment}`
      if (!node.folders.has(segment)) node.folders.set(segment, { name: segment, key, folders: new Map(), files: [] })
      node = node.folders.get(segment) as TreeNode
    }
    node.files.push(art)
  }
  const sortNode = (node: TreeNode) => {
    node.files.sort((a, b) => a.path.localeCompare(b.path))
    node.folders.forEach(sortNode)
  }
  const list = Array.from(roots.values()).sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
  list.forEach(sortNode)
  return list
}

function countFiles(node: TreeNode): number {
  let n = node.files.length
  node.folders.forEach((child) => {
    n += countFiles(child)
  })
  return n
}

function kindIcon(kind: string, size = 13) {
  if (kind === 'art') return <ImageIcon size={size} className="text-violet" />
  if (kind === 'doc') return <FileText size={size} className="text-info" />
  return <FileCode2 size={size} className="text-accent-strong" />
}

function languageLabel(path: string): string {
  const ext = path.split('.').pop()?.toLowerCase() || ''
  const map: Record<string, string> = {
    ts: 'TypeScript', tsx: 'TSX', js: 'JavaScript', jsx: 'JSX', py: 'Python', md: 'Markdown', json: 'JSON',
    css: 'CSS', scss: 'SCSS', html: 'HTML', svg: 'SVG', yml: 'YAML', yaml: 'YAML', toml: 'TOML', rs: 'Rust',
    go: 'Go', sh: 'Shell', ps1: 'PowerShell', sql: 'SQL', txt: 'Text', diff: 'Diff', vue: 'Vue', svelte: 'Svelte',
  }
  return map[ext] || (ext ? ext.toUpperCase() : 'Text')
}

function CodeText({ text, maxLines = 4000 }: { text: string; maxLines?: number }) {
  const lines = useMemo(() => text.replace(/\r\n/g, '\n').split('\n'), [text])
  const shown = lines.slice(0, maxLines)
  const truncated = lines.length > maxLines
  return (
    <div className="font-mono text-[12px] leading-[1.65]">
      <div className="min-w-max">
        {shown.map((line, i) => (
          <div key={i} className="flex hover:bg-bg-hover/40">
            <span className="w-[48px] shrink-0 select-none border-r border-border/60 px-2 text-right text-[10.5px] text-text-faint">{i + 1}</span>
            <span className="whitespace-pre px-3 text-text">{line || ' '}</span>
          </div>
        ))}
      </div>
      {truncated && (
        <div className="mt-2 border-t border-border px-3 py-2 font-sans text-[11.5px] text-warn">
          仅预览前 {maxLines} 行，共 {lines.length} 行。其余内容未在界面中渲染，避免大文件造成卡顿；可使用「复制内容」获取完整文本。
        </div>
      )}
    </div>
  )
}

function TreeBranch({
  node,
  depth,
  collapsed,
  onToggle,
  selectedId,
  onSelect,
}: {
  node: TreeNode
  depth: number
  collapsed: Set<string>
  onToggle: (key: string) => void
  selectedId: number | null
  onSelect: (art: Artifact) => void
}) {
  const isCollapsed = collapsed.has(node.key)
  const pad = 6 + depth * 12
  return (
    <div>
      <button
        type="button"
        className="row-hover flex h-[26px] w-full items-center gap-1.5 rounded-[4px] pr-2 text-left text-[11.5px] text-text-muted"
        style={{ paddingLeft: pad }}
        onClick={() => onToggle(node.key)}
        aria-expanded={!isCollapsed}
      >
        {isCollapsed ? <ChevronRight size={11} className="shrink-0 text-text-faint" /> : <ChevronDown size={11} className="shrink-0 text-text-faint" />}
        {isCollapsed ? <Folder size={12} className="shrink-0 text-text-faint" /> : <FolderOpen size={12} className="shrink-0 text-text-faint" />}
        <span className="min-w-0 flex-1 truncate font-medium">{node.name}</span>
        <span className="mono shrink-0 text-[10px] text-text-faint">{countFiles(node)}</span>
      </button>
      {!isCollapsed && (
        <div>
          {Array.from(node.folders.values()).map((child) => (
            <TreeBranch key={child.key} node={child} depth={depth + 1} collapsed={collapsed} onToggle={onToggle} selectedId={selectedId} onSelect={onSelect} />
          ))}
          {node.files.map((art) => {
            const selected = art.id === selectedId
            return (
              <button
                key={art.id}
                type="button"
                onClick={() => onSelect(art)}
                className={clsx(
                  'flex h-[27px] w-full items-center gap-1.5 rounded-[4px] pr-2 text-left text-[11.5px] transition-colors',
                  selected ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                )}
                style={{ paddingLeft: pad + 17 }}
                title={`${art.path}\nv${art.version} · ${formatDateTime(art.created_at)}`}
              >
                {kindIcon(art.kind, 12)}
                <span className="min-w-0 flex-1 truncate">{basename(art.path)}</span>
                <span className="mono shrink-0 rounded-[3px] bg-bg-elev2 px-1 text-[9.5px] text-text-faint">v{art.version}</span>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

export function ArtifactsPage() {
  const { selectedProjectId, setSelectedProjectId, setSelectedTaskId, setInspectorOpen, setInspectorTab, toast } = useAppState()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const { data: artifacts = [], isLoading, isError, error, refetch, isFetching } = useAllArtifacts()
  const { data: projects = [] } = useProjects()

  const [selectedId, setSelectedId] = useState<number | null>(() => Number(searchParams.get('artifact')) || null)
  const [kindFilter, setKindFilter] = useState('all')
  const [projectFilter, setProjectFilter] = useState<string>(() => selectedProjectId && !searchParams.has('artifact') ? String(selectedProjectId) : 'all')
  const [search, setSearch] = useState('')
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [previewMode, setPreviewMode] = useState<PreviewMode>('preview')

  const paramId = Number(searchParams.get('artifact') || 0)

  useEffect(() => {
    if (paramId) setSelectedId(paramId)
  }, [paramId])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return artifacts.filter((art) => {
      if (kindFilter !== 'all' && art.kind !== kindFilter) return false
      if (projectFilter !== 'all' && art.project_id !== Number(projectFilter)) return false
      if (q && !`${art.path} ${art.task_title || ''} ${art.project_name || ''} ${art.kind}`.toLowerCase().includes(q)) return false
      return true
    })
  }, [artifacts, kindFilter, projectFilter, search])

  const tree = useMemo(() => buildTree(filtered), [filtered])

  const selected = useMemo(
    () => artifacts.find((a) => a.id === selectedId) ?? null,
    [artifacts, selectedId],
  )

  // Keep the task-aware inspector in sync with the artifact being previewed.
  useEffect(() => {
    if (!selected?.task_id) return
    setSelectedProjectId(selected.project_id)
    setSelectedTaskId(selected.task_id)
    setInspectorTab('outputs')
  }, [selected?.id, selected?.task_id, selected?.project_id, setSelectedProjectId, setSelectedTaskId, setInspectorTab])

  // Keep a valid selection as filters/artifacts change. Prefer the current selection if visible.
  useEffect(() => {
    if (isLoading) return
    if (selected && filtered.some((a) => a.id === selected.id)) return
    if (filtered.length) {
      if (selectedId !== filtered[0].id) setSelectedId(filtered[0].id)
    } else if (selectedId !== null) {
      setSelectedId(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filtered, selectedId, isLoading])

  const artifactQuery = useQuery({
    queryKey: ['artifact', selectedId],
    queryFn: () => api.artifact(selectedId as number),
    enabled: selectedId !== null,
  })
  const detail = artifactQuery.data ?? null
  const taskQuery = useTask(detail?.task_id ?? null)

  const contentQuery = useQuery({
    queryKey: ['artifact-content', selectedId, detail?.sha256],
    queryFn: async () => {
      const { blob, contentType } = await api.artifactContent(selectedId as number)
      const path = detail?.path || ''
      const svg = contentType.includes('svg') || /\.svg$/i.test(path)
      const md = /\.(md|markdown)$/i.test(path)
      const image = !svg && isImageArtifact(path, contentType)
      let text: string | null = null
      if (!image) {
        try {
          text = await blob.text()
        } catch {
          text = null
        }
      }
      return { blob, contentType, svg, md, image, text }
    },
    enabled: selectedId !== null && !!detail,
    staleTime: 30000,
  })

  // Object URL for raster and SVG previews.
  const [objectUrl, setObjectUrl] = useState<string | null>(null)
  useEffect(() => {
    const data = contentQuery.data
    if (!data || !(data.image || data.svg)) {
      setObjectUrl(null)
      return
    }
    const url = URL.createObjectURL(data.blob)
    setObjectUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [contentQuery.data])

  useEffect(() => {
    setPreviewMode('preview')
  }, [selectedId])

  const selectArtifact = (art: Artifact) => {
    setSelectedId(art.id)
    setSearchParams({ artifact: String(art.id) }, { replace: true })
  }

  const toggleFolder = (key: string) => {
    setCollapsed((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const openTask = (tab: 'runs' | 'context' | 'outputs' = 'outputs') => {
    if (!detail?.task_id) return
    setSelectedProjectId(detail.project_id)
    setSelectedTaskId(detail.task_id)
    setInspectorOpen(true)
    setInspectorTab(tab)
  }

  const samePathVersions = useMemo(() => {
    if (!selected) return []
    return artifacts
      .filter((a) => a.id !== selected.id && a.project_id === selected.project_id && a.path === selected.path)
      .sort((a, b) => b.version - a.version)
  }, [artifacts, selected])

  const fullText = contentQuery.data?.text ?? ''
  const isJson = /\.json$/i.test(detail?.path || '') || contentQuery.data?.contentType.includes('json')
  const displayText = useMemo(() => {
    if (!isJson || !fullText) return fullText
    try {
      return JSON.stringify(JSON.parse(fullText), null, 2)
    } catch {
      return fullText
    }
  }, [fullText, isJson])

  const testReport = taskQuery.data?.test_report || null
  const hasTestReport = !!testReport && Object.keys(testReport).length > 0

  if (isLoading) return <LoadingBlock label="正在读取成果中心…" rows={6} />
  if (isError) return <ErrorState title="无法读取成果" message={errorMessage(error)} onRetry={() => void refetch()} />

  if (!artifacts.length) {
    return (
      <div className="flex h-full items-center justify-center">
        <EmptyState
          icon={<Boxes size={20} />}
          title="还没有成果产物"
          description="任务通过验证后，变更的代码、文档与美术资源会被登记到这里，并保留版本、校验值与关联任务。未经你批准，成果不会合并到基准分支或覆盖已有文件。"
          action={
            <>
              <button type="button" className="btn btn-primary" onClick={() => navigate(selectedProjectId ? '/collab' : '/projects')}>
                {selectedProjectId ? '前往协作台' : '前往项目工作台'}
              </button>
              <button type="button" className="btn" onClick={() => navigate('/tasks')}>
                查看任务
              </button>
            </>
          }
          className="max-w-[560px]"
        />
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3">
        <div>
          <h1 className="text-[18px] font-semibold tracking-[-0.02em] text-text">成果中心</h1>
          <p className="mt-0.5 text-[12px] text-text-muted">
            {artifacts.length} 项成果
            <span className="mx-1.5 text-text-faint">·</span>
            预览代码、文档、图片与测试报告；未获批准前不会合并或覆盖已有文件
          </p>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            void refetch()
            if (selectedId) void queryClient.invalidateQueries({ queryKey: ['artifact', selectedId] })
            void queryClient.invalidateQueries({ queryKey: ['artifact-content'] })
          }}
        >
          <RefreshCw size={12} className={clsx(isFetching && 'animate-spin')} />
          刷新成果
        </button>
      </div>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* browser */}
        <aside className="flex w-[304px] shrink-0 flex-col border-r border-border bg-bg-elev">
          <div className="shrink-0 space-y-2 border-b border-border p-3">
            <div className="relative">
              <Search size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-faint" />
              <input
                className="input h-7 pl-8 pr-6 text-[12px]"
                placeholder="搜索路径、任务或项目…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                aria-label="搜索成果"
              />
              {search && (
                <button type="button" className="absolute right-2 top-1/2 -translate-y-1/2 text-text-faint hover:text-text" onClick={() => setSearch('')} aria-label="清空成果搜索">
                  <X size={11} />
                </button>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2">
              <select className="select h-7 text-[11.5px]" value={projectFilter} onChange={(e) => setProjectFilter(e.target.value)} aria-label="按项目筛选成果">
                <option value="all">全部项目</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
              <select className="select h-7 text-[11.5px]" value={kindFilter} onChange={(e) => setKindFilter(e.target.value)} aria-label="按类型筛选成果">
                <option value="all">全部类型</option>
                <option value="code">代码</option>
                <option value="doc">文档</option>
                <option value="art">美术资源</option>
              </select>
            </div>
            <div className="flex items-center justify-between text-[11px] text-text-faint">
              <span>目录结构 · {filtered.length} 项</span>
              {collapsed.size > 0 && (
                <button type="button" className="hover:text-text" onClick={() => setCollapsed(new Set())}>全部展开</button>
              )}
            </div>
          </div>
          <div className="scroll-area min-h-0 flex-1 px-2 py-2" aria-label="成果目录树">
            {tree.length === 0 ? (
              <div className="px-2 py-6 text-center text-[12px] leading-relaxed text-text-faint">
                没有符合筛选条件的成果。调整搜索词、项目或类型后再试。
              </div>
            ) : (
              tree.map((root) => (
                <TreeBranch key={root.key} node={root} depth={0} collapsed={collapsed} onToggle={toggleFolder} selectedId={selectedId} onSelect={selectArtifact} />
              ))
            )}
          </div>
          <div className="shrink-0 border-t border-border px-3 py-2 text-[10.5px] leading-relaxed text-text-faint">
            目录树按项目路径自动分组；同一路径的多次产出会以不同版本并列保留。
          </div>
        </aside>

        {/* detail */}
        <section className="flex min-w-0 flex-1 flex-col overflow-hidden bg-bg">
          {!selected ? (
            <EmptyState
              icon={<Boxes size={19} />}
              title="选择一个成果进行预览"
              description="从左侧目录树选择代码、文档或美术资源。成果只读预览，不会修改项目文件。"
            />
          ) : (
            <>
              {/* artifact header */}
              <div className="shrink-0 border-b border-border px-5 py-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      {kindIcon(selected.kind, 15)}
                      <h2 className="mono break-all text-[14px] font-semibold tracking-[-0.01em] text-text">{detail?.path || selected.path}</h2>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-text-muted">
                      <span className="badge bg-bg-elev2 text-text-muted">{artifactKindLabel(selected.kind)}</span>
                      <span className="mono">v{selected.version}</span>
                      <span>{formatBytes(selected.size)}</span>
                      <span>SHA-256 <span className="mono">{shortSha(selected.sha256)}</span></span>
                      <span>{formatDateTime(selected.created_at)}</span>
                      <span>{selected.project_name || `项目 #${selected.project_id}`}</span>
                    </div>
                  </div>
                  <div className="flex flex-wrap shrink-0 items-center gap-1.5">
                    {(contentQuery.data?.md || contentQuery.data?.svg) && (
                      <div className="segmented">
                        <button type="button" data-active={previewMode === 'preview'} onClick={() => setPreviewMode('preview')}>
                          <Eye size={12} />
                          预览
                        </button>
                        <button type="button" data-active={previewMode === 'source'} onClick={() => setPreviewMode('source')}>
                          <Code2 size={12} />
                          源码
                        </button>
                      </div>
                    )}
                    <CopyButton text={displayText || ''} label="复制内容" />
                    <CopyButton text={selected.path} label="复制路径" />
                  </div>
                </div>

                {/* linked task + merge status */}
                <div className="mt-2.5 flex flex-wrap items-center gap-2">
                  {selected.task_id ? (
                    <>
                      <button
                        type="button"
                        onClick={() => openTask('outputs')}
                        className="inline-flex h-7 max-w-full items-center gap-2 rounded-[5px] border border-border bg-bg-elev px-2 text-[11.5px] text-text-muted transition-colors hover:border-border-strong hover:text-text"
                        title="在检查器中查看关联任务"
                      >
                        <span className="mono text-[10.5px] text-text-faint">T-{selected.task_id}</span>
                        <span className="min-w-0 max-w-[260px] truncate">{detail?.task_title || selected.task_title || '关联任务'}</span>
                        {taskQuery.data && <TaskStatusBadge status={taskQuery.data.status} />}
                      </button>
                      {taskQuery.data?.role_name && (
                        <span className="text-[11.5px] text-text-faint">
                          生成角色：<span className="text-text-muted">{taskQuery.data.role_name}</span>
                          {taskQuery.data.assigned_model_key ? ` · ${taskQuery.data.assigned_model_key}` : ''}
                        </span>
                      )}
                    </>
                  ) : (
                    <span className="text-[11.5px] text-text-faint">该成果未关联具体任务（可能来自手动登记或历史版本）。</span>
                  )}

                  {detail?.merged ? (
                    <span className="badge badge-success"><CheckCircle2 size={11} />已随任务合并到基准分支</span>
                  ) : detail?.task_status === 'awaiting_approval' ? (
                    <span className="inline-flex items-center gap-1.5">
                      <span className="badge badge-warn"><ShieldAlert size={11} />任务待审批 · 尚未合并</span>
                      <button type="button" className="btn btn-xs" onClick={() => openTask('runs')}>
                        去审批
                        <ArrowUpRight size={11} />
                      </button>
                    </span>
                  ) : (
                    <span className="badge bg-bg-elev2 text-text-muted">
                      <ShieldCheck size={11} />
                      {detail?.task_status ? '未合并：仅存于隔离工作区或尚未通过验收' : '未关联任务审批状态'}
                    </span>
                  )}
                </div>
                {samePathVersions.length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-text-faint">
                    <span>同路径其他版本：</span>
                    {samePathVersions.slice(0, 6).map((v) => (
                      <button key={v.id} type="button" className="inline-code text-[10.5px] text-text-muted hover:border-accent" onClick={() => selectArtifact(v)}>
                        v{v.version} · {formatRelative(v.created_at)}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* preview body */}
              <div className="min-h-0 flex-1 overflow-auto bg-bg">
                {contentQuery.isLoading || artifactQuery.isLoading ? (
                  <div className="p-5"><InlineLoading label="读取成果内容…" /></div>
                ) : contentQuery.isError ? (
                  <div className="p-4">
                    <ErrorState
                      title="无法预览成果内容"
                      message={errorMessage(contentQuery.error)}
                      onRetry={() => void contentQuery.refetch()}
                    />
                    <p className="mt-2 px-1 text-[11.5px] leading-relaxed text-text-faint">
                      常见原因：成果文件过大（超过 4 MB）、临时工作区已随任务取消而被清理、或任务尚未合并导致文件已不存在。
                    </p>
                  </div>
                ) : contentQuery.data ? (
                  (() => {
                    const data = contentQuery.data
                    if (data.image || (data.svg && previewMode === 'preview')) {
                      return (
                        <div className="flex min-h-full items-center justify-center bg-[repeating-conic-gradient(var(--bg-elev)_0%_25%,var(--bg)_0%_50%)] [background-size:18px_18px] p-8">
                          {objectUrl ? (
                            <figure className="max-h-full max-w-[720px]">
                              <img
                                src={objectUrl}
                                alt={basename(selected.path)}
                                className="max-h-[56vh] max-w-full rounded-[6px] border border-border bg-bg-elev object-contain"
                              />
                              <figcaption className="mt-2 text-center text-[11px] text-text-faint">
                                美术资源 · {basename(selected.path)} · v{selected.version} · {formatBytes(selected.size)}
                              </figcaption>
                            </figure>
                          ) : (
                            <InlineLoading label="准备图片预览…" />
                          )}
                        </div>
                      )
                    }
                    if (data.text === null) {
                      return (
                        <EmptyState
                          icon={<Info size={18} />}
                          title="这种文件类型不支持在界面中预览"
                          description={`文件 ${selected.path} 是二进制或未知格式。已保留校验值与元数据；可以使用「复制路径」在本地用合适的工具打开。`}
                        />
                      )
                    }
                    const isMarkdown = data.md
                    if (isMarkdown && previewMode === 'preview') {
                      return (
                        <div className="mx-auto max-w-[900px] px-6 py-5">
                          <div className="panel px-6 py-5">
                            <MarkdownView content={data.text} />
                          </div>
                        </div>
                      )
                    }
                    const textLabel = isJson ? 'JSON' : languageLabel(selected.path)
                    return (
                      <div className="min-h-full">
                        <div className="flex items-center justify-between border-b border-border bg-bg-elev/50 px-4 py-1.5 text-[10.5px] text-text-faint">
                          <span className="mono">{textLabel} · {formatBytes(selected.size)} · 只读预览</span>
                          {data.svg && <span>SVG 源码（切换到「预览」以图像方式呈现，脚本不会执行）</span>}
                        </div>
                        <div className="overflow-x-auto py-2">
                          <CodeText text={displayText} />
                        </div>
                      </div>
                    )
                  })()
                ) : null}
              </div>

              {/* linked task verification report */}
              {selected.task_id && (
                <div className="max-h-[220px] shrink-0 overflow-y-auto border-t border-border bg-bg-elev px-4 py-3">
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <ListChecks size={13} className="text-text-faint" />
                      <span className="text-[12px] font-semibold text-text">关联任务的验证报告</span>
                      {hasTestReport && (
                        <span className={clsx('badge', testReport?.passed ? 'badge-success' : 'badge-danger')}>
                          {testReport?.passed ? '验证通过' : '验证未通过'}
                        </span>
                      )}
                      {taskQuery.data?.audit_report?.verdict && (
                        <span className={clsx('badge', taskQuery.data.audit_report.verdict === 'pass' ? 'badge-success' : taskQuery.data.audit_report.verdict === 'rework' ? 'badge-warn' : 'bg-bg-elev2')}>
                          审计：{taskQuery.data.audit_report.verdict === 'pass' ? '通过' : taskQuery.data.audit_report.verdict === 'rework' ? '需返工' : taskQuery.data.audit_report.verdict}
                        </span>
                      )}
                    </div>
                    <button type="button" className="flex items-center gap-1 text-[11.5px] text-text-muted hover:text-text" onClick={() => openTask('runs')}>
                      在检查器查看完整运行记录
                      <ArrowUpRight size={12} />
                    </button>
                  </div>
                  {!taskQuery.data ? (
                    <InlineLoading label="读取任务验证记录…" />
                  ) : !hasTestReport ? (
                    <div className="text-[11.5px] leading-relaxed text-text-faint">
                      关联任务还没有验证报告（尚未完成执行，或当前运行尚未产出验证结果）。成果不会在未验证的情况下被自动合并。
                    </div>
                  ) : (
                    <div className="space-y-1.5">
                      {(testReport?.commands || []).map((cmd, i) => (
                        <div key={i} className="rounded-[5px] border border-border bg-bg">
                          <div className="flex items-center gap-2 px-2.5 py-1.5">
                            <span className={clsx('mono text-[10.5px] font-semibold', cmd.passed ? 'text-success' : 'text-danger')}>
                              {cmd.passed ? 'PASS' : `EXIT ${cmd.exit_code ?? '?'}`}
                            </span>
                            <code className="mono min-w-0 flex-1 truncate text-[11px] text-text-muted" title={cmd.command}>{cmd.command}</code>
                          </div>
                          {cmd.output && (
                            <pre className="max-h-[90px] overflow-auto whitespace-pre-wrap break-all border-t border-border px-2.5 py-1.5 text-[10.5px] leading-relaxed text-text-faint">{cmd.output}</pre>
                          )}
                        </div>
                      ))}
                      {testReport?.deliverables && (
                        <div className="text-[11.5px] text-text-muted">
                          交付物检查：<span className={testReport.deliverables.ok ? 'text-success' : 'text-warn'}>{testReport.deliverables.ok ? '全部满足' : `缺少 ${testReport.deliverables.missing?.join('、') || '未知'}`}</span>
                          <span className="ml-3 text-text-faint">真实命令：{testReport.verified_real_commands ? '已执行' : '未执行，仅检查了交付物与自检'}</span>
                        </div>
                      )}
                      {testReport?.checked_at && <div className="text-[10.5px] text-text-faint">检查时间：{formatDateTime(testReport.checked_at)}</div>}
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  )
}
