import { AlertTriangle, FileText } from 'lucide-react'
import { errorMessage } from '../../lib/api'
import { useSourceFiles } from '../../lib/queries'
import { Modal } from '../ui/Modal'
import { StateBadge } from '../capability/common'
import type { TrustedSource } from '../../lib/types'

const KIND_LABEL: Record<string, { label: string; tone: 'success' | 'info' | 'warn' | 'neutral' }> = {
  skill_md: { label: 'SKILL.md', tone: 'success' },
  script: { label: '脚本', tone: 'warn' },
  doc: { label: '文档', tone: 'info' },
  config: { label: '配置', tone: 'neutral' },
  asset: { label: '资源', tone: 'neutral' },
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

/** File inventory for local-directory sources (file:// / absolute path / installed skill directory). */
export function SourceFilesDialog({ source, onClose }: { source: TrustedSource | null; onClose: () => void }) {
  const filesQuery = useSourceFiles(source?.id ?? null)
  const data = filesQuery.data
  return (
    <Modal
      open={!!source}
      onClose={onClose}
      title={`来源文件清单 · ${source?.name ?? ''}`}
      description="仅支持本机目录（file:// 或本机绝对路径）或已安装技能目录对应的来源；列出真实文件元数据，不执行、不加载任何脚本。"
      className="max-w-[720px]"
      footer={
        <button type="button" className="btn btn-ghost" onClick={onClose}>
          关闭
        </button>
      }
    >
      <div className="space-y-2">
        {filesQuery.isLoading ? (
          <div className="text-[12px] text-text-muted">正在读取文件清单…</div>
        ) : filesQuery.isError ? (
          <div role="alert" className="flex items-start gap-2 rounded-[7px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-3 py-2.5 text-[12px] leading-relaxed text-text">
            <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" />
            <div>
              <div className="font-medium">无法列出该来源的文件清单</div>
              <div className="mt-0.5 text-text-muted">{errorMessage(filesQuery.error)}</div>
            </div>
          </div>
        ) : data ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-text-muted">
              <FileText size={12} className="text-text-faint" />
              <span className="mono min-w-0 flex-1 truncate" title={data.root}>
                {data.root}
              </span>
              <span className="mono">共 {data.total} 个文件</span>
            </div>
            {data.files.length === 0 ? (
              <div className="text-[12px] text-text-muted">目录为空。</div>
            ) : (
              <ul className="max-h-[360px] space-y-1 overflow-auto">
                {data.files.map((f) => {
                  const meta = KIND_LABEL[f.kind] ?? { label: f.kind, tone: 'neutral' as const }
                  return (
                    <li key={f.path} className="flex flex-wrap items-center gap-2 rounded-[6px] border border-border bg-bg px-2.5 py-1.5">
                      <span className="mono min-w-0 flex-1 truncate text-[11.5px] text-text" title={f.path}>
                        {f.path}
                      </span>
                      <StateBadge tone={meta.tone}>{meta.label}</StateBadge>
                      <span className="text-[10.5px] text-text-faint">{formatBytes(f.size)}</span>
                      <span className="mono text-[10px] text-text-faint" title={f.sha256}>
                        {f.sha256 ? `sha256 ${f.sha256.slice(0, 10)}…` : '未计算'}
                      </span>
                    </li>
                  )
                })}
              </ul>
            )}
            <div className="text-[11px] leading-relaxed text-text-faint">{data.note}</div>
          </>
        ) : null}
      </div>
    </Modal>
  )
}
