import { Fragment } from 'react'
import clsx from 'clsx'
import { FileDiff } from 'lucide-react'

interface DiffLine {
  kind: 'add' | 'del' | 'ctx' | 'hunk' | 'meta'
  oldNo?: number
  newNo?: number
  text: string
}

interface DiffFile {
  path: string
  lines: DiffLine[]
  additions: number
  deletions: number
}

export function parseUnifiedDiff(diff: string): DiffFile[] {
  if (!diff || !diff.trim()) return []
  const files: DiffFile[] = []
  let current: DiffFile | null = null
  let oldNo = 0
  let newNo = 0
  for (const raw of diff.replace(/\r\n/g, '\n').split('\n')) {
    if (raw.startsWith('diff --git ')) {
      const match = /^diff --git a\/(.+?) b\/(.+)$/.exec(raw)
      current = { path: match ? match[2] : raw.replace('diff --git ', ''), lines: [], additions: 0, deletions: 0 }
      files.push(current)
      oldNo = 0
      newNo = 0
      continue
    }
    if (!current) {
      current = { path: 'diff', lines: [], additions: 0, deletions: 0 }
      files.push(current)
    }
    if (raw.startsWith('@@')) {
      const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$/.exec(raw)
      if (m) {
        oldNo = Number(m[1])
        newNo = Number(m[2])
      }
      current.lines.push({ kind: 'hunk', text: raw })
      continue
    }
    if (
      raw.startsWith('index ') ||
      raw.startsWith('--- ') ||
      raw.startsWith('+++ ') ||
      raw.startsWith('new file mode') ||
      raw.startsWith('deleted file mode') ||
      raw.startsWith('similarity index') ||
      raw.startsWith('rename from') ||
      raw.startsWith('rename to') ||
      raw.startsWith('old mode') ||
      raw.startsWith('new mode')
    ) {
      current.lines.push({ kind: 'meta', text: raw })
      continue
    }
    if (raw.startsWith('+')) {
      current.lines.push({ kind: 'add', oldNo: undefined, newNo: newNo++, text: raw.slice(1) })
      current.additions += 1
    } else if (raw.startsWith('-')) {
      current.lines.push({ kind: 'del', oldNo: oldNo++, newNo: undefined, text: raw.slice(1) })
      current.deletions += 1
    } else if (raw.startsWith('\\')) {
      current.lines.push({ kind: 'meta', text: raw })
    } else {
      current.lines.push({ kind: 'ctx', oldNo: oldNo++, newNo: newNo++, text: raw.slice(1) })
    }
  }
  return files
}

export function DiffStatBar({ additions, deletions }: { additions: number; deletions: number }) {
  const total = additions + deletions
  if (total === 0) return null
  const addWidth = Math.max(6, Math.round((additions / total) * 100))
  return (
    <span className="inline-flex h-[5px] w-16 gap-px overflow-hidden rounded-full" aria-hidden="true">
      <span className="h-full rounded-full bg-success/70" style={{ width: `${addWidth}%` }} />
      <span className="h-full flex-1 rounded-full bg-danger/70" />
    </span>
  )
}

export function DiffView({ diff, className }: { diff: string; className?: string }) {
  const files = parseUnifiedDiff(diff)
  if (!files.length) {
    return (
      <div className={clsx('flex items-center gap-2 px-4 py-6 text-[12px] text-text-faint', className)}>
        <FileDiff size={14} />
        没有可显示的差异（任务尚未执行，或本次运行未产生文件变更）
      </div>
    )
  }
  return (
    <div className={clsx('overflow-auto rounded-[6px] border bg-[var(--code-bg)]', className)} style={{ borderColor: 'var(--border)' }}>
      {files.map((file, fi) => (
        <div key={`${file.path}-${fi}`} className={clsx(fi > 0 && 'border-t', 'border-border')}>
          <div className="sticky top-0 z-[2] flex items-center gap-2 border-b border-border bg-bg-elev2 px-3 py-2">
            <FileDiff size={13} className="shrink-0 text-text-faint" />
            <span className="mono min-w-0 flex-1 truncate text-[11.5px] text-text">{file.path}</span>
            <span className="mono text-[11px] text-success">+{file.additions}</span>
            <span className="mono text-[11px] text-danger">−{file.deletions}</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse font-mono text-[11.5px] leading-[1.65]">
              <tbody>
                {file.lines.map((line, li) => (
                  <tr
                    key={li}
                    className={clsx(
                      line.kind === 'add' && 'bg-[var(--inser-bg)] text-[var(--inser-fg)]',
                      line.kind === 'del' && 'bg-[var(--delete-bg)] text-[var(--delete-fg)]',
                      line.kind === 'hunk' && 'bg-accent-soft text-accent-strong',
                      line.kind === 'meta' && 'text-text-faint',
                    )}
                  >
                    {line.kind === 'hunk' || line.kind === 'meta' ? (
                      <td colSpan={3} className="whitespace-pre px-3 py-0.5">
                        {line.text}
                      </td>
                    ) : (
                      <Fragment>
                        <td className="w-[42px] select-none border-r border-border/60 px-2 text-right align-top text-text-faint">
                          {line.oldNo ?? ''}
                        </td>
                        <td className="w-[42px] select-none border-r border-border/60 px-2 text-right align-top text-text-faint">
                          {line.newNo ?? ''}
                        </td>
                        <td className="whitespace-pre px-3 align-top">
                          <span className="mr-1.5 inline-block w-2 select-none opacity-70">
                            {line.kind === 'add' ? '+' : line.kind === 'del' ? '−' : ' '}
                          </span>
                          {line.text}
                        </td>
                      </Fragment>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  )
}

export function diffSummary(diff: string): { files: number; additions: number; deletions: number } {
  const files = parseUnifiedDiff(diff)
  return {
    files: files.length,
    additions: files.reduce((sum, f) => sum + f.additions, 0),
    deletions: files.reduce((sum, f) => sum + f.deletions, 0),
  }
}
