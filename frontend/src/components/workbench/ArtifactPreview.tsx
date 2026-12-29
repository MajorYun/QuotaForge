import { useMemo } from 'react'
import type { Artifact } from '../../lib/types'
import { isProbablyBinary, useArtifactContent } from './useArtifactContent'
import { MonacoEditor } from './MonacoEditor'
import { MarkdownView } from '../MarkdownView'
import { CopyButton } from '../CopyButton'

/**
 * Read-only preview of a text artifact:
 * - Markdown documents are rendered (toggle to source); other text files use Monaco with syntax highlighting.
 */
export function TextArtifactView({ artifact, height = '100%' }: { artifact: Artifact; height?: string | number }) {
  const loaded = useArtifactContent(artifact)
  const isMarkdown = /\.(md|markdown)$/i.test(artifact.path)

  if (isProbablyBinary(artifact.path)) {
    return <div className="p-5 text-[12.5px] text-text-muted">二进制文件不支持文本预览。</div>
  }
  if (loaded.loading) {
    return (
      <div className="flex h-full items-center justify-center text-[12px] text-text-muted" role="status">
        <span className="mr-2 inline-block h-3 w-3 animate-spin rounded-full border-2 border-border-strong border-t-accent" />
        正在读取成果内容…
      </div>
    )
  }
  if (loaded.error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-1.5 px-6 text-center">
        <div className="text-[13px] font-medium text-text">无法读取成果内容</div>
        <div className="max-w-[380px] break-words text-[12px] text-danger">{loaded.error}</div>
      </div>
    )
  }
  if (isMarkdown) {
    return (
      <div className="scroll-area h-full overflow-auto">
        <div className="mx-auto max-w-[820px] px-5 py-4">
          <MarkdownView content={loaded.text} />
        </div>
      </div>
    )
  }
  return (
    <MonacoEditor
      path={artifact.path}
      content={loaded.text}
      height={height}
      readOnly
      footer={
        <div className="flex items-center gap-2 text-[10.5px] text-text-faint">
          <span className="mono">sha256 {artifact.sha256.slice(0, 12)}…</span>
          <CopyButton text={loaded.text} label="复制全文" />
        </div>
      }
    />
  )
}
