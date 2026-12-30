import clsx from 'clsx'
import type { VersionDiff } from '../../lib/types'

/**
 * Shared renderer for backend version diffs (skills / MCP servers / trusted sources).
 * Shape: { summary, code_diff: [{path, added, removed, lines}], dependency_diff, permission_diff }.
 */
export function DiffViewer({
  diff,
  loading,
  error,
  fromLabel,
  toLabel,
}: {
  diff?: VersionDiff | null
  loading?: boolean
  error?: string | null
  fromLabel?: string
  toLabel?: string
}) {
  if (loading) {
    return <div className="rounded-[7px] border border-border bg-bg p-3 text-[12px] text-text-muted">正在比较版本差异…</div>
  }
  if (error) {
    return (
      <div role="alert" className="rounded-[7px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft p-3 text-[12px] text-danger">
        读取版本差异失败：{error}
      </div>
    )
  }
  if (!diff) return null
  const noChanges =
    diff.code_diff.length === 0 && diff.dependency_diff.added.length === 0 && diff.dependency_diff.removed.length === 0 &&
    diff.permission_diff.added.length === 0 && diff.permission_diff.removed.length === 0
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 rounded-[7px] border border-border bg-bg-elev px-3 py-2 text-[11.5px] text-text-muted">
        <span className="font-medium text-text">
          对比：v{diff.from_version} → v{diff.to_version}
          {fromLabel || toLabel ? <span className="ml-1 text-text-faint">（{fromLabel} → {toLabel}）</span> : null}
        </span>
        <span className="text-success">+{diff.summary.lines_added}</span>
        <span className="text-danger">-{diff.summary.lines_removed}</span>
        {diff.note && <span className="ml-auto text-[10.5px] text-text-faint">{diff.note}</span>}
      </div>
      {noChanges && (
        <div className="rounded-[7px] border border-dashed border-border px-3 py-2.5 text-[12px] text-text-muted">
          两个版本在元数据、文件内容、依赖与权限上均无差异。
        </div>
      )}
      {diff.code_diff.length > 0 && (
        <div className="overflow-hidden rounded-[7px] border border-border">
          <div className="border-b border-border bg-bg-elev px-3 py-1.5 text-[11.5px] font-medium text-text">
            代码 / 内容差异（{diff.code_diff.length} 项）
          </div>
          <div className="max-h-[300px] space-y-2 overflow-auto p-2">
            {diff.code_diff.map((entry, idx) => (
              <div key={`${entry.path}-${idx}`} className="overflow-hidden rounded-[6px] border border-border">
                <div className="flex items-center gap-2 bg-bg-elev px-2.5 py-1 text-[11.5px]">
                  <span className="mono min-w-0 flex-1 truncate text-text">{entry.path}</span>
                  <span className="rounded-[3px] bg-bg-elev2 px-1 text-[10px] text-text-faint">{entry.status}</span>
                  <span className="text-success">+{entry.added}</span>
                  <span className="text-danger">-{entry.removed}</span>
                </div>
                {entry.binary ? (
                  <div className="px-2.5 py-1.5 text-[11px] text-text-faint">二进制文件或超过预览上限，仅比较哈希。</div>
                ) : entry.lines.length === 0 ? (
                  <div className="px-2.5 py-1.5 text-[11px] text-text-faint">内容变化（无行级 diff 可展示）</div>
                ) : (
                  <div className="mono max-h-[200px] overflow-auto text-[11.5px] leading-relaxed">
                    {entry.lines.map((line, i) => (
                      <div
                        key={i}
                        className={clsx(
                          'whitespace-pre-wrap break-words px-2.5',
                          line.type === 'add' ? 'bg-success-soft text-success' : 'bg-danger-soft text-danger',
                        )}
                      >
                        <span className="mr-2 inline-block w-3 select-none opacity-70">{line.type === 'add' ? '+' : '-'}</span>
                        {line.text || ' '}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
      {(diff.dependency_diff.added.length > 0 || diff.dependency_diff.removed.length > 0) && (
        <div className="rounded-[7px] border border-border bg-bg p-2.5">
          <div className="mb-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-text-faint">依赖变化</div>
          <div className="flex flex-wrap gap-1">
            {diff.dependency_diff.added.map((d) => (
              <span key={`a-${d}`} className="mono rounded-[3px] bg-success-soft px-1.5 py-px text-[10.5px] text-success">+ {d}</span>
            ))}
            {diff.dependency_diff.removed.map((d) => (
              <span key={`r-${d}`} className="mono rounded-[3px] bg-danger-soft px-1.5 py-px text-[10.5px] text-danger">- {d}</span>
            ))}
          </div>
        </div>
      )}
      {(diff.permission_diff.added.length > 0 ||
        diff.permission_diff.removed.length > 0 ||
        (diff.permission_diff.source_before !== undefined && diff.permission_diff.source_before !== diff.permission_diff.source_after)) && (
        <div className="rounded-[7px] border border-border bg-bg p-2.5">
          <div className="mb-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-text-faint">权限变化</div>
          <div className="flex flex-wrap gap-1">
            {diff.permission_diff.added.map((d) => (
              <span key={`pa-${d}`} className="mono rounded-[3px] bg-success-soft px-1.5 py-px text-[10.5px] text-success">+ {d}</span>
            ))}
            {diff.permission_diff.removed.map((d) => (
              <span key={`pr-${d}`} className="mono rounded-[3px] bg-danger-soft px-1.5 py-px text-[10.5px] text-danger">- {d}</span>
            ))}
            {diff.permission_diff.source_before !== undefined &&
              diff.permission_diff.source_before !== diff.permission_diff.source_after && (
                <span className="mono rounded-[3px] bg-warn-soft px-1.5 py-px text-[10.5px] text-warn">
                  来源绑定：#{diff.permission_diff.source_before ?? '无'} → #{diff.permission_diff.source_after ?? '无'}
                </span>
              )}
          </div>
        </div>
      )}
    </div>
  )
}
