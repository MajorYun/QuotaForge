import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, PackagePlus, ShieldAlert, Trash2 } from 'lucide-react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useExtensionCatalog, useInstalledExtensions } from '../../lib/queries'
import { reviewStateLabel, reviewStateTone } from '../../lib/capabilityUtils'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { EmptyState, ErrorState, InlineLoading } from '../ui/primitives'
import { ReviewStateBadge, StateBadge } from './common'
import type { ExtensionCatalogItem, ExtensionInstallRecord } from '../../lib/types'

function splitWords(value: string): string[] {
  return value.trim() ? value.trim().split(/\s+/) : []
}

export function CatalogPanel() {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const catalogQuery = useExtensionCatalog()
  const installedQuery = useInstalledExtensions()
  const catalog = catalogQuery.data
  const items = catalog?.items ?? []
  const installed = installedQuery.data?.installed ?? []

  const [installTarget, setInstallTarget] = useState<ExtensionCatalogItem | null>(null)
  const [kind, setKind] = useState('extension')
  const [localDir, setLocalDir] = useState('')
  const [name, setName] = useState('')
  const [mcpLabel, setMcpLabel] = useState('')
  const [mcpCommand, setMcpCommand] = useState('')
  const [mcpArgs, setMcpArgs] = useState('')
  const [formError, setFormError] = useState('')
  const [uninstallTarget, setUninstallTarget] = useState<ExtensionInstallRecord | null>(null)

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['extension-catalog'] })
    void queryClient.invalidateQueries({ queryKey: ['extensions-installed'] })
    void queryClient.invalidateQueries({ queryKey: ['skills'] })
    void queryClient.invalidateQueries({ queryKey: ['mcp-servers'] })
    void queryClient.invalidateQueries({ queryKey: ['extensions-summary'] })
    void queryClient.invalidateQueries({ queryKey: ['security-overview'] })
  }

  const openInstall = (item: ExtensionCatalogItem) => {
    setInstallTarget(item)
    const supported = catalog?.supported_kinds ?? ['skill', 'mcp', 'extension', 'plugin']
    setKind(supported.includes(item.kind) ? item.kind : 'extension')
    setLocalDir('')
    setName(item.name.split('/').pop() ?? '')
    setMcpLabel('')
    setMcpCommand('')
    setMcpArgs('')
    setFormError('')
  }

  const installMutation = useMutation({
    mutationFn: () => {
      if (!installTarget) throw new Error('未选择目录条目')
      if (kind === 'mcp') {
        if (!mcpLabel.trim() || !mcpCommand.trim()) throw new Error('MCP 服务器需要填写显示名称与启动命令')
        return api.installExtension({
          source: installTarget.name,
          kind: 'mcp',
          mcp: { label: mcpLabel.trim(), command: splitWords(mcpCommand), args: splitWords(mcpArgs) },
        })
      }
      if (kind === 'skill' && !localDir.trim()) throw new Error('该类别需要填写本机目录路径（服务端可读的绝对路径）')
      return api.installExtension({
        source: installTarget.name,
        kind,
        local_dir: localDir.trim(),
        name: name.trim() || undefined,
      })
    },
    onSuccess: (res) => {
      setInstallTarget(null)
      setFormError('')
      toast('success', res.record.status === 'quarantined' ? '已登记，等待工件与权限核验' : '已从来源导入', `${res.record.name} · ${res.kind}`)
      invalidate()
    },
    onError: (err) => setFormError(errorMessage(err)),
  })

  const uninstallMutation = useMutation({
    mutationFn: (id: number) => api.uninstallExtension(id),
    onSuccess: () => {
      setUninstallTarget(null)
      toast('success', '已卸载扩展', '安装记录与托管文件已清理')
      invalidate()
    },
    onError: (err) => {
      setUninstallTarget(null)
      toast('error', '卸载失败', errorMessage(err))
    },
  })

  return (
    <div className="space-y-3">
      <section className="rounded-[8px] border border-border bg-bg-elev" aria-label="扩展目录">
        <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
          <PackagePlus size={13} className="text-accent-strong" />
          <span className="text-[12.5px] font-medium text-text">扩展目录（来自可信来源白名单）</span>
          <span className="text-[11px] text-text-faint">仅「已审核 / 内置可信」来源可安装，其余由后端拒绝（403）</span>
          <span className="ml-auto text-[11px] text-text-faint">
            {catalog ? `可安装 ${catalog.installable_count} / ${catalog.total}` : ''}
          </span>
        </div>
        {catalogQuery.isLoading ? (
          <div className="p-3">
            <InlineLoading label="正在读取扩展目录…" />
          </div>
        ) : catalogQuery.isError ? (
          <div className="p-3">
            <ErrorState compact title="读取扩展目录失败" message={errorMessage(catalogQuery.error)} onRetry={() => void catalogQuery.refetch()} />
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<PackagePlus size={18} />}
            title="扩展目录为空"
            description="目录由可信来源白名单生成：请先在安全中心登记来源并审核通过。"
            className="!py-8"
          />
        ) : (
          <ul className="divide-y divide-border">
            {items.map((item) => (
              <li key={`${item.source_id}-${item.name}`} className="px-3 py-2.5">
                <div className="flex flex-wrap items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="mono break-all text-[12px] font-medium text-text">{item.name}</span>
                      <span className="badge">{item.kind}</span>
                      <ReviewStateBadge state={item.review_state} />
                      {item.installable ? (
                        <StateBadge tone="success" icon={CheckCircle2}>
                          可安装
                        </StateBadge>
                      ) : (
                        <StateBadge tone="warn" icon={ShieldAlert}>
                          禁止安装
                        </StateBadge>
                      )}
                      {item.installs > 0 && <span className="text-[10.5px] text-text-faint">已安装 {item.installs} 次</span>}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-text-muted">
                      <span>{item.publisher || '发布者未知'}</span>
                      <span>·</span>
                      <span className="mono">{item.version ? `v${item.version}` : '版本未标注'}</span>
                      {item.dependencies.length > 0 && <span>· 依赖 {item.dependencies.length} 项</span>}
                      {item.permissions.length > 0 && <span>· 权限 {item.permissions.length} 项</span>}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {item.dependencies.slice(0, 8).map((d) => (
                        <span key={d} className="mono rounded-[3px] bg-bg-elev2 px-1.5 py-px text-[10.5px] text-text-muted">
                          {d}
                        </span>
                      ))}
                      {item.permissions.slice(0, 8).map((p) => (
                        <span key={p} className="mono rounded-[3px] bg-accent-soft px-1.5 py-px text-[10.5px] text-accent-strong">
                          {p}
                        </span>
                      ))}
                    </div>
                    {item.note && <div className="mt-1 text-[11px] leading-relaxed text-warn">{item.note}</div>}
                  </div>
                  <button type="button" className="btn btn-sm btn-primary shrink-0" disabled={!item.installable} onClick={() => openInstall(item)}>
                    <PackagePlus size={12} />
                    安装
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {catalog && (
          <div className="border-t border-border px-3 py-2 text-[11px] leading-relaxed text-text-faint">{catalog.note}</div>
        )}
      </section>

      <section className="rounded-[8px] border border-border bg-bg-elev" aria-label="已安装扩展">
        <div className="flex items-center gap-2 border-b border-border px-3 py-2">
          <span className="text-[12px] font-medium text-text">已安装扩展</span>
          <span className="mono text-[11px] text-text-faint">{installed.length}</span>
          {installedQuery.isFetching && <InlineLoading label="刷新中…" />}
        </div>
        {installedQuery.isLoading ? (
          <div className="p-3">
            <InlineLoading label="读取已安装扩展…" />
          </div>
        ) : installedQuery.isError ? (
          <div className="p-3 text-[12px] text-danger">读取已安装扩展失败：{errorMessage(installedQuery.error)}</div>
        ) : installed.length === 0 ? (
          <div className="px-3 py-3 text-[11.5px] text-text-muted">尚未从目录安装任何扩展。</div>
        ) : (
          <ul className="divide-y divide-border">
            {installed.map((rec) => (
              <li key={rec.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                <span className="mono min-w-0 flex-1 truncate text-[12px] text-text">{rec.name}</span>
                <span className="badge">{rec.kind}</span>
                {rec.status === 'quarantined' && <span className="badge badge-warn">待核验 · 未启用</span>}
                <span className="min-w-0 truncate text-[11px] text-text-faint" title={rec.source_name}>
                  {rec.source_name}
                </span>
                {rec.files.length > 0 && <span className="text-[10.5px] text-text-faint">{rec.files.length} 个文件</span>}
                <button type="button" className="btn btn-xs text-danger" onClick={() => setUninstallTarget(rec)}>
                  <Trash2 size={11} />
                  卸载
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <Modal
        open={!!installTarget}
        onClose={() => setInstallTarget(null)}
        title={installTarget ? `从目录安装 · ${installTarget.name}` : '安装扩展'}
        description="已审核来源可导入本地文件或登记配置。当前生产第三方工件与权限核验链未完成，登记不等于可执行。"
        className="max-w-[560px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setInstallTarget(null)} disabled={installMutation.isPending}>
              取消
            </button>
            <button type="button" className="btn btn-primary" onClick={() => installMutation.mutate()} disabled={installMutation.isPending}>
              {installMutation.isPending ? '安装中…' : '安装'}
            </button>
          </>
        }
      >
        <div className="space-y-3">
          {formError && (
            <div role="alert" className="rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
              {formError}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-1.5 text-[11.5px] text-text-muted">
            <span>来源状态：</span>
            <span className="badge" title={reviewStateLabel(installTarget?.review_state ?? '')}>
              {reviewStateLabel(installTarget?.review_state ?? '')}
            </span>
            <span className="text-[10.5px] text-text-faint">（{reviewStateTone(installTarget?.review_state ?? 'unknown')}）</span>
          </div>
          <div>
            <label className="label" htmlFor="catalog-kind">
              安装类别
            </label>
            <select id="catalog-kind" className="select mt-1" value={kind} onChange={(e) => setKind(e.target.value)}>
              {(catalog?.kinds ?? []).map((k) => (
                <option key={k.key} value={k.key}>
                  {k.label}
                </option>
              ))}
            </select>
            <p className="mt-1 text-[11px] text-text-faint">{catalog?.kinds.find((k) => k.key === kind)?.hint}</p>
          </div>
          {kind === 'mcp' ? (
            <div className="space-y-3">
              <div>
                <label className="label" htmlFor="catalog-mcp-label">
                  显示名称 <span className="text-danger">*</span>
                </label>
                <input id="catalog-mcp-label" className="input mt-1" value={mcpLabel} onChange={(e) => setMcpLabel(e.target.value)} placeholder="例如：本地文件工具" />
              </div>
              <div>
                <label className="label" htmlFor="catalog-mcp-command">
                  启动命令（argv 首段，空格分隔） <span className="text-danger">*</span>
                </label>
                <input
                  id="catalog-mcp-command"
                  className="input mono mt-1"
                  value={mcpCommand}
                  onChange={(e) => setMcpCommand(e.target.value)}
                  placeholder="python tests/fake_mcp_server.py"
                />
              </div>
              <div>
                <label className="label" htmlFor="catalog-mcp-args">
                  额外参数（可选，空格分隔）
                </label>
                <input id="catalog-mcp-args" className="input mono mt-1" value={mcpArgs} onChange={(e) => setMcpArgs(e.target.value)} placeholder="ok" />
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <div>
                <label className="label" htmlFor="catalog-local-dir">
                  本机目录 {kind === 'skill' ? '（必填）' : '（留空下载该来源的 HTTPS ZIP，须登记 SHA-256）'}
                </label>
                <input
                  id="catalog-local-dir"
                  className="input mono mt-1"
                  value={localDir}
                  onChange={(e) => setLocalDir(e.target.value)}
                  placeholder={kind === 'skill' ? 'D:/skills/my-skill（含 SKILL.md）' : 'D:/extensions/my-plugin'}
                />
                <p className="mt-1 text-[11px] leading-relaxed text-text-faint">
                  {kind === 'skill'
                    ? '技能目录会被复制为托管技能（含版本、回滚、启用范围）。'
                    : '目录会复制到数据目录 extensions/ 下并登记文件清单（最多 200 个文件 / 5MB）。'}
                </p>
              </div>
              <div>
                <label className="label" htmlFor="catalog-name">
                  安装名称（可选）
                </label>
                <input id="catalog-name" className="input mono mt-1" value={name} onChange={(e) => setName(e.target.value)} />
              </div>
            </div>
          )}
        </div>
      </Modal>

      <ConfirmDialog
        open={!!uninstallTarget}
        title={`卸载「${uninstallTarget?.name ?? ''}」？`}
        description="会删除该安装记录及其托管文件（技能类会同时清理版本与绑定关系；MCP 类会删除对应服务器记录）。"
        confirmLabel="卸载"
        tone="danger"
        loading={uninstallMutation.isPending}
        onCancel={() => setUninstallTarget(null)}
        onConfirm={() => {
          if (uninstallTarget) uninstallMutation.mutate(uninstallTarget.id)
        }}
      />
    </div>
  )
}
