import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { History, RotateCcw } from 'lucide-react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useSourceDiff, useSourceVersions } from '../../lib/queries'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { DiffViewer } from '../capability/DiffViewer'
import type { TrustedSource } from '../../lib/types'

/**
 * Source metadata versions: compare any two snapshots and roll back metadata.
 * Rollback never changes review_state / locked (the backend refuses to re-trust via rollback).
 */
export function SourceHistoryDialog({ source, onClose }: { source: TrustedSource | null; onClose: () => void }) {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const versionsQuery = useSourceVersions(source?.id ?? null)
  const versions = versionsQuery.data?.versions ?? []
  const current = versionsQuery.data?.current_version ?? null
  const [from, setFrom] = useState<number | null>(null)
  const [to, setTo] = useState<number | null>(null)
  const [rollbackTarget, setRollbackTarget] = useState<number | null>(null)

  useEffect(() => {
    if (versions.length === 0) {
      setFrom(null)
      setTo(null)
      return
    }
    const latest = versions[0]?.version ?? null
    const previous = versions[1]?.version ?? null
    setTo(latest)
    setFrom(previous)
  }, [source?.id, versionsQuery.data?.current_version, versions.length])

  const diffQuery = useSourceDiff(source?.id ?? null, from, to)

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['source-versions', source?.id ?? null] })
    void queryClient.invalidateQueries({ queryKey: ['source-diff'] })
    void queryClient.invalidateQueries({ queryKey: ['security-overview'] })
    void queryClient.invalidateQueries({ queryKey: ['security-sources'] })
    void queryClient.invalidateQueries({ queryKey: ['security-events'] })
  }

  const rollbackMutation = useMutation({
    mutationFn: (toVersion: number) => api.rollbackSource(source?.id as number, toVersion),
    onSuccess: (updated) => {
      setRollbackTarget(null)
      toast('success', '来源元数据已回滚', `${updated.name} 已恢复历史元数据（审核状态与锁定状态保持不变）`)
      invalidate()
    },
    onError: (err) => {
      setRollbackTarget(null)
      toast('error', '回滚来源失败', errorMessage(err))
    },
  })

  return (
    <>
      <Modal
        open={!!source}
        onClose={onClose}
        title={`来源版本、差异与回滚 · ${source?.name ?? ''}`}
        description="每次登记 / 更新 / 审核 / 停用 / 隔离 / 撤销都会记录元数据快照（不含凭据）。回滚只恢复仓库、发布者、版本、校验值、备注、依赖与声明权限，不改变审核状态与锁定状态。"
        className="max-w-[820px]"
        footer={
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            关闭
          </button>
        }
      >
        <div className="space-y-3">
          {versionsQuery.isLoading ? (
            <div className="text-[12px] text-text-muted">正在读取版本快照…</div>
          ) : versionsQuery.isError ? (
            <div className="text-[12px] text-danger">读取版本失败：{errorMessage(versionsQuery.error)}</div>
          ) : versions.length === 0 ? (
            <div className="text-[12px] text-text-muted">该来源还没有版本快照。</div>
          ) : (
            <>
              <div className="flex flex-wrap items-end gap-3 rounded-[7px] border border-border bg-bg-elev p-2.5">
                <div>
                  <label className="label" htmlFor="src-diff-from">
                    基准版本
                  </label>
                  <select
                    id="src-diff-from"
                    className="select mt-1 h-7 text-[12px]"
                    value={from ?? ''}
                    onChange={(e) => setFrom(e.target.value ? Number(e.target.value) : null)}
                  >
                    <option value="">选择基准版本</option>
                    {versions.map((v) => (
                      <option key={v.version} value={v.version}>
                        v{v.version} · {v.note || '—'}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="label" htmlFor="src-diff-to">
                    目标版本
                  </label>
                  <select
                    id="src-diff-to"
                    className="select mt-1 h-7 text-[12px]"
                    value={to ?? ''}
                    onChange={(e) => setTo(e.target.value ? Number(e.target.value) : null)}
                  >
                    <option value="">选择目标版本</option>
                    {versions.map((v) => (
                      <option key={v.version} value={v.version}>
                        v{v.version}
                        {v.version === current ? '（当前）' : ''}
                      </option>
                    ))}
                  </select>
                </div>
                <span className="ml-auto text-[11px] text-text-faint">当前 v{current ?? '—'} · 共 {versions.length} 个快照</span>
              </div>

              {from !== null && to !== null && from !== to ? (
                <DiffViewer
                  diff={diffQuery.data}
                  loading={diffQuery.isLoading}
                  error={diffQuery.isError ? errorMessage(diffQuery.error) : null}
                />
              ) : (
                <div className="rounded-[7px] border border-dashed border-border px-3 py-2 text-[11.5px] text-text-faint">
                  选择两个不同的版本查看差异（默认对比上一版本与当前版本）。
                </div>
              )}

              <div className="overflow-hidden rounded-[7px] border border-border">
                <table className="qf-table">
                  <thead>
                    <tr>
                      <th>版本</th>
                      <th>说明</th>
                      <th>时间</th>
                      <th className="text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {versions.map((v) => {
                      const isCurrent = v.version === current
                      return (
                        <tr key={v.version}>
                          <td className="mono text-text">
                            <span className="inline-flex items-center gap-1">
                              <History size={11} className="text-text-faint" />v{v.version}
                            </span>
                            {isCurrent && <span className="badge badge-success ml-1.5">当前</span>}
                          </td>
                          <td className="max-w-[220px] truncate text-text-muted" title={v.note}>
                            {v.note || '—'}
                          </td>
                          <td className="whitespace-nowrap text-[11px] text-text-faint">
                            {v.created_at ? new Date(v.created_at).toLocaleString('zh-CN', { hour12: false }) : '—'}
                          </td>
                          <td className="text-right">
                            <div className="flex justify-end gap-1">
                              {!isCurrent && (
                                <button type="button" className="btn btn-xs" onClick={() => { setFrom(v.version); setTo(current) }}>
                                  与当前对比
                                </button>
                              )}
                              {!isCurrent && (
                                <button type="button" className="btn btn-xs" onClick={() => setRollbackTarget(v.version)}>
                                  <RotateCcw size={10} />
                                  回滚到此版本
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </Modal>

      <ConfirmDialog
        open={rollbackTarget !== null}
        title={`回滚「${source?.name ?? ''}」元数据到 v${rollbackTarget ?? ''}？`}
        description="会恢复该版本的仓库地址、发布者、版本、commit、校验值、签名、锁定版本号、备注、依赖与声明权限，并写入一条 source.rollback 审计事件；审核状态与锁定状态保持不变，因此不会把已禁用 / 有风险的来源重新变成已审核。"
        confirmLabel="回滚元数据"
        tone="danger"
        loading={rollbackMutation.isPending}
        onCancel={() => setRollbackTarget(null)}
        onConfirm={() => {
          if (rollbackTarget !== null) rollbackMutation.mutate(rollbackTarget)
        }}
      />
    </>
  )
}
