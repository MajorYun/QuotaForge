import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ExternalLink, FileImage, FileText, Lock, CheckCircle2, XCircle, Info } from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'
import { useProjectArtifacts } from '../../lib/queries'
import { formatBytes, formatRelative } from '../../lib/format'
import { MonacoEditor } from './MonacoEditor'
import { TextArtifactView } from './ArtifactPreview'
import { EmptyState } from '../ui/primitives'
import { isProbablyBinary } from './useArtifactContent'

/**
 * Preview tab: read-only preview of one artifact of the selected project.
 * Text artifacts are rendered with Monaco (syntax highlighted); documents rendered via Markdown;
 * images via the content endpoint. Everything states its real state — no fabricated content.
 */
export function PreviewPanel() {
  const { selectedProjectId, activeArtifactId, setActiveArtifactId } = useAppState()
  const { data: artifacts = [], isLoading, isError, error, refetch } = useProjectArtifacts(selectedProjectId)
  const navigate = useNavigate()

  const selected = useMemo(() => {
    if (!artifacts.length) return null
    if (activeArtifactId !== null) return artifacts.find((a) => a.id === activeArtifactId) ?? null
    return artifacts[0] ?? null
  }, [artifacts, activeArtifactId])

  useEffect(() => {
    if (activeArtifactId !== null && !artifacts.some((a) => a.id === activeArtifactId) && artifacts.length > 0 && !isLoading) {
      setActiveArtifactId(null)
    }
  }, [activeArtifactId, artifacts, isLoading, setActiveArtifactId])

  if (selectedProjectId === null) {
    return <EmptyState icon={<FileText size={20} />} title="尚未选择项目" description="选择项目后可预览其成果文件。" />
  }
  if (isLoading) {
    return <div className="p-5 text-[12px] text-text-muted">正在读取项目成果…</div>
  }
  if (isError) {
    return (
      <div className="p-5 text-[12px] text-danger">
        读取项目成果失败：{error instanceof Error ? error.message : '未知错误'}
        <button type="button" className="btn btn-sm ml-2" onClick={() => void refetch()}>
          重试
        </button>
      </div>
    )
  }
  if (!artifacts.length) {
    return (
      <EmptyState
        icon={<FileText size={20} />}
        title="还没有成果文件"
        description="任务执行后产出的代码、文档与资源会作为项目成果出现在这里，可在此只读预览。"
        action={
          <button type="button" className="btn btn-sm" onClick={() => navigate('/artifacts')}>
            打开成果中心
          </button>
        }
      />
    )
  }

  return (
    <div className="flex h-full min-h-0">
      {/* artifact list */}
      <div className="flex w-[220px] shrink-0 flex-col border-r border-border bg-bg-elev">
        <div className="flex h-[32px] shrink-0 items-center gap-1.5 border-b border-border px-2.5">
          <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">成果文件</span>
          <span className="mono ml-auto text-[10.5px] text-text-faint">{artifacts.length}</span>
        </div>
        <div className="scroll-area min-h-0 flex-1 overflow-y-auto p-1">
          {artifacts.map((a) => (
            <button
              key={a.id}
              type="button"
              onClick={() => setActiveArtifactId(a.id)}
              className={clsx(
                'flex w-full items-center gap-1.5 rounded-[5px] px-2 py-1.5 text-left',
                selected?.id === a.id ? 'bg-bg-active' : 'hover:bg-bg-hover',
              )}
            >
              {isProbablyBinary(a.path) ? (
                <FileImage size={12} className="shrink-0 text-violet" />
              ) : (
                <FileText size={12} className="shrink-0 text-text-faint" />
              )}
              <div className="min-w-0 flex-1">
                <div className="mono truncate text-[11px] text-text" title={a.path}>
                  {a.path}
                </div>
                <div className="flex items-center gap-1 text-[10px] text-text-faint">
                  <span>{a.kind}</span>
                  <span>·</span>
                  <span>{formatBytes(a.size)}</span>
                  {a.merged && (
                    <>
                      <span>·</span>
                      <span className="text-success">已合并</span>
                    </>
                  )}
                </div>
              </div>
              {a.task_status === 'awaiting_approval' && (
                <span title="待审批" className="shrink-0">
                  <Lock size={10} className="text-warn" />
                </span>
              )}
            </button>
          ))}
        </div>
      </div>

      {/* preview */}
      <div className="flex min-w-0 flex-1 flex-col">
        {selected && (
          <div className="flex shrink-0 items-center gap-2 border-b border-border bg-bg-elev px-3 py-1.5">
            <span className="mono min-w-0 flex-1 truncate text-[12px] text-text" title={selected.path}>
              {selected.path}
            </span>
            <span className="badge shrink-0">{selected.kind}</span>
            <span className="shrink-0 text-[10.5px] text-text-faint">{formatBytes(selected.size)}</span>
            <span className="shrink-0 text-[10.5px] text-text-faint">{formatRelative(selected.created_at)}</span>
            {selected.merged ? (
              <span className="badge badge-success shrink-0">
                <CheckCircle2 size={10} />
                已合并
              </span>
            ) : (
              <span className="badge badge-warn shrink-0">
                <XCircle size={10} />
                未合并
              </span>
            )}
            <button
              type="button"
              className="btn btn-icon h-6 w-6 shrink-0"
              title="在成果中心打开"
              aria-label="在成果中心打开"
              onClick={() => navigate(`/artifacts?artifact=${selected.id}`)}
            >
              <ExternalLink size={12} />
            </button>
          </div>
        )}
        <div className="min-h-0 flex-1">
          {!selected ? (
            <div className="p-5 text-[12px] text-text-muted">请在左侧选择一个成果文件。</div>
          ) : isProbablyBinary(selected.path) ? (
            <ImageArtifact artifactId={selected.id} path={selected.path} />
          ) : (
            <TextArtifactView artifact={selected} />
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1.5 border-t border-border bg-bg-elev px-2.5 py-1 text-[10.5px] text-text-faint">
          <Info size={10} />
          只读预览 · 来自后端项目成果，不修改工作区文件
        </div>
      </div>
    </div>
  )
}

function ImageArtifact({ artifactId, path }: { artifactId: number; path: string }) {
  const [url, setUrl] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    let cancelled = false
    let objectUrl: string | null = null
    setUrl(null)
    setErr(null)
    import('../../lib/api')
      .then(({ api }) => api.artifactContent(artifactId))
      .then(({ blob }) => {
        if (cancelled) return
        objectUrl = URL.createObjectURL(blob)
        setUrl(objectUrl)
      })
      .catch((e) => {
        if (!cancelled) setErr(e instanceof Error ? e.message : '读取图片失败')
      })
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [artifactId])

  if (err) return <div className="p-5 text-[12px] text-danger">{err}</div>
  if (!url) return <div className="p-5 text-[12px] text-text-muted">正在加载图片…</div>
  return (
    <div className="flex h-full items-center justify-center overflow-auto bg-bg-elev2 p-4">
      <img src={url} alt={path} className="max-h-full max-w-full rounded-[6px] border border-border object-contain" />
    </div>
  )
}
