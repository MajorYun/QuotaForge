import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  Cable,
  History,
  Copy,
  KeyRound,
  Plus,
  RefreshCw,
  Server,
  Trash2,
  Wrench,
} from 'lucide-react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useExtensionsSummary, useMcpDiff, useMcpServers, useMcpVersions, useSecuritySources } from '../../lib/queries'
import { formatDateTime, formatRelative } from '../../lib/format'
import { mcpStatusMeta, reviewStateLabel } from '../../lib/capabilityUtils'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { EmptyState, ErrorState, InlineLoading, LoadingBlock } from '../ui/primitives'
import { JsonBlock, ReviewStateBadge, StateBadge } from './common'
import { DiffViewer } from './DiffViewer'
import { ConnectorsPanel } from './ConnectorsPanel'
import { CatalogPanel } from './CatalogPanel'
import type { McpServer, McpTool } from '../../lib/types'


function emptyForm() {
  return {
    name: '',
    label: '',
    description: '',
    command: '',
    args: [''],
    cwd: '',
    env: [{ key: '', value: '' }],
    sourceId: '',
    enabled: true,
  }
}

export function PluginsPanel({ embedded = false }: { embedded?: boolean }) {
  const queryClient = useQueryClient()
  const { toast } = useAppState()
  const summaryQuery = useExtensionsSummary()
  const serversQuery = useMcpServers()
  const sourcesQuery = useSecuritySources()
  const trustedSources = sourcesQuery.data?.sources ?? []
  const summary = summaryQuery.data
  const servers = serversQuery.data?.servers ?? []
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [form, setForm] = useState(emptyForm)
  const [formError, setFormError] = useState('')
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string; tools?: McpTool[] } | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<McpServer | null>(null)
  const [configOpen, setConfigOpen] = useState(false)
  const [configText, setConfigText] = useState('')
  const [categoryFilter, setCategoryFilter] = useState<'all' | 'connected' | 'unknown' | 'error'>('all')
  const [hubOpen, setHubOpen] = useState(false)
  const [mcpCompare, setMcpCompare] = useState<{ from: number; to: number } | null>(null)

  useEffect(() => {
    setMcpCompare(null)
  }, [selectedId])

  const selected = servers.find((s) => s.id === selectedId) ?? null
  const filtered = useMemo(() => {
    if (categoryFilter === 'all') return servers
    if (categoryFilter === 'connected') return servers.filter((s) => s.enabled && s.status === 'connected')
    if (categoryFilter === 'unknown') return servers.filter((s) => s.status === 'unknown')
    return servers.filter((s) => s.status === 'error' || s.status === 'unsupported')
  }, [servers, categoryFilter])

  const openCreate = () => {
    setForm(emptyForm())
    setFormError('')
    setTestResult(null)
    setCreateOpen(true)
    // Trusted sources may have been registered / approved in the security centre since this tab mounted.
    void sourcesQuery.refetch()
  }

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['mcp-servers'] })
    void queryClient.invalidateQueries({ queryKey: ['extensions-summary'] })
    void queryClient.invalidateQueries({ queryKey: ['security-overview'] })
    void queryClient.invalidateQueries({ queryKey: ['devtools'] })
  }

  const buildPayload = () => {
    const cmd = form.command.trim()
    if (!form.label.trim()) throw new Error('请填写显示名称')
    if (!cmd) throw new Error('请填写启动命令（第一个元素为可执行文件）')
    const env: Record<string, string> = {}
    for (const pair of form.env) {
      if (pair.key.trim() && pair.value !== '') env[pair.key.trim()] = pair.value
    }
    return {
      name: form.name.trim() || undefined,
      label: form.label.trim(),
      description: form.description,
      transport: 'stdio',
      command: cmd.split(/\s+/),
      args: form.args.map((a) => a.trim()).filter(Boolean),
      cwd: form.cwd.trim(),
      env: Object.keys(env).length ? env : undefined,
      source_id: form.sourceId ? Number(form.sourceId) : null,
      enabled: form.enabled,
    }
  }

  const createMutation = useMutation({
    mutationFn: () => api.createMcpServer(buildPayload()),
    onSuccess: (created) => {
      setCreateOpen(false)
      setForm(emptyForm())
      setFormError('')
      toast('success', 'MCP 服务器已注册', `${created.name} · 状态 ${mcpStatusMeta(created).label}`)
      invalidate()
      setSelectedId(created.id)
    },
    onError: (err) => {
      const msg = errorMessage(err)
      setFormError(msg)
      toast('error', '注册失败', msg)
    },
  })

  const testMutation = useMutation({
    mutationFn: () => api.testMcpServer((() => {
      const p = buildPayload()
      return { source_id: p.source_id, command: p.command, args: p.args, cwd: p.cwd, env: p.env }
    })()),
    onSuccess: (res) => {
      setTestResult({
        ok: res.status === 'connected',
        text: res.status === 'connected' ? `握手成功 · 协议 ${res.protocol_version || '—'} · 发现 ${res.tools.length} 个工具` : res.error || res.detail || '连接失败',
        tools: res.tools,
      })
    },
    onError: (err) => setTestResult({ ok: false, text: errorMessage(err) }),
  })

  const checkMutation = useMutation({
    mutationFn: (id: number) => api.checkMcpServer(id),
    onSuccess: (res) => {
      if (res.status === 'connected') toast('success', '连接检查通过', `发现 ${res.server.tools.length} 个工具`)
      else toast('error', '连接检查失败', res.error || res.server.status_detail || '状态未知')
      invalidate()
    },
    onError: (err) => toast('error', '连接检查失败', errorMessage(err)),
  })

  const toggleMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) => api.updateMcpServer(id, { enabled }),
    onSuccess: () => invalidate(),
    onError: (err) => toast('error', '更新失败', errorMessage(err)),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => api.deleteMcpServer(id),
    onSuccess: () => {
      setDeleteTarget(null)
      setSelectedId(null)
      toast('success', 'MCP 服务器已删除')
      invalidate()
    },
    onError: (err) => toast('error', '删除失败', errorMessage(err)),
  })

  const configMutation = useMutation({
    mutationFn: (id: number) => api.mcpServerConfig(id),
    onSuccess: (res) => {
      setConfigText(res.codex_toml || JSON.stringify(res, null, 2))
      setConfigOpen(true)
    },
    onError: (err) => toast('error', '导出配置失败', errorMessage(err)),
  })

  return (
    <div className={embedded ? 'min-h-0 lg:grid lg:grid-cols-[300px_minmax(0,1fr)]' : 'flex h-full min-h-0'}>
      {/* left list */}
      <div className={embedded ? 'min-h-[320px] border-b border-border lg:min-h-0 lg:border-b-0 lg:border-r' : 'flex w-[300px] shrink-0 flex-col border-r border-border'}>
        <div className={embedded ? 'flex min-h-0 flex-col lg:w-[300px]' : 'flex min-h-0 flex-1 flex-col'}>
        {/* inner */}
        <div className="shrink-0 space-y-2 border-b border-border p-3">
          <div className="flex items-center gap-1.5">
            <div className="segmented flex-1">
              {(
                [
                  ['all', '全部'],
                  ['connected', '已连接'],
                  ['unknown', '未检查'],
                  ['error', '故障'],
                ] as const
              ).map(([key, label]) => (
                <button key={key} type="button" data-active={categoryFilter === key} onClick={() => setCategoryFilter(key)} className="flex-1 justify-center">
                  {label}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="btn btn-primary h-7 px-2 text-[12px]"
              onClick={openCreate}
            >
              <Plus size={13} />
              注册
            </button>
          </div>
          <div className="segmented w-full">
            <button type="button" data-active={!hubOpen} onClick={() => setHubOpen(false)} className="flex-1 justify-center">
              MCP 服务器
            </button>
            <button type="button" data-active={hubOpen} onClick={() => setHubOpen(true)} className="flex-1 justify-center">
              连接器 · 扩展目录
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5 text-[11px]">
            {summary ? (
              <>
                <StateBadge tone={summary.mcp.state === 'available' ? 'success' : 'neutral'} icon={Server}>
                  MCP {summary.mcp.state === 'available' ? '可用（stdio）' : summary.mcp.state}
                </StateBadge>
                <StateBadge tone={summary.skills.state === 'available' ? 'success' : 'neutral'}>
                  Skills {summary.skills.state === 'available' ? '可用' : '只读清单'}
                </StateBadge>
                <StateBadge tone={summary.connectors.state === 'available' ? 'success' : 'neutral'} icon={Cable}>
                  连接器 {summary.connectors.state === 'available' ? '可用' : '需要后端接口'}
                </StateBadge>
              </>
            ) : summaryQuery.isLoading ? (
              <InlineLoading label="读取扩展能力摘要…" />
            ) : summaryQuery.isError ? (
              <span className="text-danger">读取扩展摘要失败：{errorMessage(summaryQuery.error)}</span>
            ) : null}
          </div>
        </div>

        <div className="scroll-area min-h-0 flex-1 overflow-y-auto p-2">
          {serversQuery.isLoading ? (
            <LoadingBlock label="正在读取 MCP 服务器…" rows={4} />
          ) : serversQuery.isError ? (
            <ErrorState compact title="读取 MCP 服务器失败" message={errorMessage(serversQuery.error)} onRetry={() => void serversQuery.refetch()} />
          ) : filtered.length === 0 ? (
            <EmptyState
              icon={<Server size={18} />}
              title={servers.length === 0 ? '还没有 MCP 服务器' : '没有符合条件的服务器'}
              description={
                servers.length === 0
                  ? '注册 stdio 传输的 MCP 服务器后，点击「连接测试」进行真实握手；未检查前状态保持 unknown，不会显示为已连接。'
                  : '切换上方筛选查看其他状态的服务器。'
              }
              action={
                servers.length === 0 ? (
                  <button type="button" className="btn btn-sm btn-primary" onClick={openCreate}>
                    <Plus size={12} />
                    注册 MCP 服务器
                  </button>
                ) : undefined
              }
              className="!py-8"
            />
          ) : (
            <ul className="space-y-1" aria-label="MCP 服务器列表">
              {filtered.map((server) => {
                const meta = mcpStatusMeta(server)
                const active = server.id === selected?.id
                return (
                  <li key={server.id}>
                    <button
                      type="button"
                      onClick={() => setSelectedId(server.id)}
                      aria-current={active ? 'true' : undefined}
                      className={clsx(
                        'flex w-full flex-col gap-0.5 rounded-[6px] border px-2.5 py-2 text-left transition-colors',
                        active
                          ? 'border-[color-mix(in_srgb,var(--accent)_50%,transparent)] bg-accent-soft'
                          : 'border-transparent hover:border-border hover:bg-bg-hover',
                      )}
                    >
                      <span className="flex items-center gap-1.5">
                        <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-text">{server.label}</span>
                        <StateBadge tone={meta.tone}>{meta.label}</StateBadge>
                      </span>
                      <span className="mono truncate text-[10.5px] text-text-faint">{server.name}</span>
                      <span className="truncate text-[11px] text-text-muted">
                        {server.tools.length > 0 ? `${server.tools.length} 个工具` : server.status_detail || '尚未检查'}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
        <div className="shrink-0 border-t border-border px-3 py-2 text-[11px] text-text-faint">
          共 {servers.length} 个服务器 · 已连接 {servers.filter((s) => s.enabled && s.status === 'connected').length}
        </div>
        </div>
      </div>

      {/* right detail */}
      <div className={hubOpen || !selected ? 'min-w-0 flex-1 overflow-y-auto' : 'scroll-area min-w-0 flex-1 overflow-y-auto'}>
        {hubOpen || !selected ? (
          <div className="mx-auto max-w-[920px] space-y-3 p-4">
            <div className="flex flex-wrap items-center gap-2">
              <Cable size={15} className="text-accent-strong" />
              <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-text">连接器与扩展目录</h2>
              <span className="text-[11.5px] text-text-faint">凭据授权 · 真实连接测试 · 声明工具 · 可信来源安装</span>
              {selected && (
                <button type="button" className="btn btn-sm ml-auto" onClick={() => setHubOpen(false)}>
                  返回 {selected.label}
                </button>
              )}
            </div>
            <ConnectorsPanel />
            <CatalogPanel />
          </div>
        ) : (
          <div className="mx-auto max-w-[880px] space-y-3 p-4">
            <header className="flex flex-wrap items-start gap-2.5">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-text">{selected.label}</h2>
                  <StateBadge tone={mcpStatusMeta(selected).tone}>{mcpStatusMeta(selected).label}</StateBadge>
                  <span className="mono text-[11px] text-text-faint">{selected.name}</span>
                  {!selected.enabled && <StateBadge tone="neutral">已停用</StateBadge>}
                </div>
                <p className="mt-0.5 text-[12px] leading-relaxed text-text-muted">{selected.description || '未填写说明'}</p>
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                <button type="button" className="btn btn-sm" onClick={() => setHubOpen(true)}>
                  <Cable size={12} />
                  连接器 · 目录
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  onClick={() => checkMutation.mutate(selected.id)}
                  disabled={checkMutation.isPending || !selected.enabled}
                  title={!selected.enabled ? '已停用的服务器不会参与连接检查' : '真实启动并完成 MCP 握手，结果会写回服务器状态'}
                >
                  <RefreshCw size={12} className={checkMutation.isPending ? 'animate-spin' : ''} />
                  {checkMutation.isPending ? '检查中…' : '连接测试'}
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => toggleMutation.mutate({ id: selected.id, enabled: !selected.enabled })}
                  disabled={toggleMutation.isPending}
                >
                  {selected.enabled ? '停用' : '启用'}
                </button>
                <button type="button" className="btn btn-sm" onClick={() => configMutation.mutate(selected.id)} disabled={configMutation.isPending}>
                  <Copy size={12} />
                  导出配置
                </button>
                <button type="button" className="btn btn-sm btn-danger" onClick={() => setDeleteTarget(selected)}>
                  <Trash2 size={12} />
                  删除
                </button>
              </div>
            </header>

            <div className="grid gap-3 md:grid-cols-2">
              <section className="rounded-[8px] border border-border bg-bg-elev p-3">
                <h3 className="mb-2 text-[12px] font-medium text-text">协议与状态</h3>
                <dl className="space-y-1.5 text-[12px]">
                  <div className="flex gap-2">
                    <dt className="w-[80px] shrink-0 text-text-faint">传输</dt>
                    <dd className="mono text-text">{selected.transport}</dd>
                  </div>
                  <div className="flex gap-2">
                    <dt className="w-[80px] shrink-0 text-text-faint">协议版本</dt>
                    <dd className="mono text-text">{selected.protocol_version || '—'}</dd>
                  </div>
                  <div className="flex gap-2">
                    <dt className="w-[80px] shrink-0 text-text-faint">最近检查</dt>
                    <dd className="text-text" title={selected.last_checked_at ?? ''}>
                      {selected.last_checked_at ? `${formatRelative(selected.last_checked_at)}（${formatDateTime(selected.last_checked_at)}）` : '尚未检查'}
                    </dd>
                  </div>
                  <div className="flex gap-2">
                    <dt className="w-[80px] shrink-0 text-text-faint">状态说明</dt>
                    <dd className="min-w-0 break-words text-text-muted">{selected.status_detail || selected.last_error || '—'}</dd>
                  </div>
                  <div className="flex gap-2">
                    <dt className="w-[80px] shrink-0 text-text-faint">启动命令</dt>
                    <dd className="mono min-w-0 break-all text-text">{[...selected.command, ...selected.args].join(' ') || '—'}</dd>
                  </div>
                  <div className="flex gap-2">
                    <dt className="w-[80px] shrink-0 text-text-faint">工作目录</dt>
                    <dd className="mono min-w-0 break-all text-text">{selected.cwd || '（默认）'}</dd>
                  </div>
                  <div className="flex gap-2">
                    <dt className="w-[80px] shrink-0 text-text-faint">来源绑定</dt>
                    <dd className="min-w-0 text-text">
                      {selected.source_id ? (
                        <span className="flex flex-wrap items-center gap-1.5">
                          <span className="mono break-all text-text">{selected.source_name || `#${selected.source_id}`}</span>
                          <ReviewStateBadge state={selected.source_state || 'unknown'} />
                          {selected.enabled && !['reviewed', 'trusted_builtin'].includes(selected.source_state || '') && (
                            <span className="text-[11px] text-warn">
                              启用将被后端拒绝，除非有生效的 source.enable 操作审批
                            </span>
                          )}
                        </span>
                      ) : (
                        <span className="text-text-muted">未绑定可信来源，禁止试连与执行</span>
                      )}
                    </dd>
                  </div>
                  {selected.has_env && (
                    <div className="flex gap-2">
                      <dt className="w-[80px] shrink-0 text-text-faint">环境变量</dt>
                      <dd className="flex flex-wrap gap-1">
                        {selected.env_keys.map((k) => (
                          <span key={k} className="badge">
                            <KeyRound size={10} />
                            {k}
                          </span>
                        ))}
                        <span className="text-[10.5px] text-text-faint">仅回显键名，值保存在加密存储</span>
                      </dd>
                    </div>
                  )}
                </dl>
              </section>

              <section className="rounded-[8px] border border-border bg-bg-elev p-3">
                <h3 className="mb-2 text-[12px] font-medium text-text">可用工具（真实握手结果）</h3>
                {selected.tools.length === 0 ? (
                  <div className="rounded-[6px] border border-dashed border-border px-3 py-4 text-[12px] leading-relaxed text-text-muted">
                    {selected.status === 'connected'
                      ? '握手成功但服务器未报告任何工具。'
                      : '尚未获得工具列表：完成一次成功的连接测试后，这里会显示服务器实际报告的 tools/list 结果。'}
                  </div>
                ) : (
                  <ul className="max-h-[260px] space-y-1 overflow-auto">
                    {selected.tools.map((tool) => (
                      <li key={tool.name} className="rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-1.5">
                        <div className="mono text-[12px] text-text">{tool.name}</div>
                        {tool.description && <div className="mt-0.5 text-[11.5px] leading-relaxed text-text-muted">{tool.description}</div>}
                      </li>
                    ))}
                  </ul>
                )}
                {selected.allowed_tools.length > 0 && (
                  <p className="mt-2 text-[11px] text-text-faint">
                    工具过滤：<span className="mono">{selected.allowed_tools.join(', ')}</span>
                  </p>
                )}
              </section>
            </div>

            <section className="rounded-[8px] border border-border bg-bg-elev p-3">
              <h3 className="mb-1.5 text-[12px] font-medium text-text">如何让专家使用这个服务器</h3>
              <p className="text-[12px] leading-relaxed text-text-muted">
                在「能力中心 → 专家」编辑专家，将 <span className="mono">mcp:{selected.name}</span> 或{' '}
                <span className="mono">mcp:{selected.name}:tool*</span> 加入 allowed_tools，并在「AI 团队」中确认该专家角色已绑定。只有已启用且连接检查通过的服务器才会被注入任务（Codex 官方配置）。
              </p>
            </section>

            <McpHistorySection serverId={selected.id} compare={mcpCompare} onCompare={setMcpCompare} />
          </div>
        )}
      </div>

      {/* create dialog */}
      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="注册 MCP 服务器（stdio）"
        description="命令以 argv 数组提交，不经过 shell；环境变量中形如 TOKEN / KEY / SECRET 的值会写入加密存储，接口只回显键名。"
        className="max-w-[640px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setCreateOpen(false)} disabled={createMutation.isPending}>
              取消
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setTestResult(null)
                testMutation.mutate()
              }}
              disabled={testMutation.isPending}
            >
              {testMutation.isPending ? <InlineLoading label="测试中…" /> : '测试连接（不保存）'}
            </button>
            <button type="button" className="btn btn-primary" onClick={() => createMutation.mutate()} disabled={createMutation.isPending}>
              {createMutation.isPending ? <InlineLoading label="注册中…" /> : '注册'}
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
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="label" htmlFor="mcp-label">
                显示名称 <span className="text-danger">*</span>
              </label>
              <input id="mcp-label" className="input" value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} placeholder="例如：本地文件工具" />
            </div>
            <div>
              <label className="label" htmlFor="mcp-name">
                服务器名（可选）
              </label>
              <input
                id="mcp-name"
                className="input mono"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="小写字母、数字、连字符，2–40 位"
              />
            </div>
          </div>
          <div>
            <label className="label" htmlFor="mcp-desc">
              说明
            </label>
            <input id="mcp-desc" className="input" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder="这个服务器提供什么工具" />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="label" htmlFor="mcp-command">
                启动命令 <span className="text-danger">*</span>
              </label>
              <input
                id="mcp-command"
                className="input mono"
                value={form.command}
                onChange={(e) => setForm({ ...form, command: e.target.value })}
                placeholder="python -m my_mcp_server"
                spellCheck={false}
              />
            </div>
            <div>
              <label className="label" htmlFor="mcp-cwd">
                工作目录
              </label>
              <input id="mcp-cwd" className="input mono" value={form.cwd} onChange={(e) => setForm({ ...form, cwd: e.target.value })} placeholder="留空使用用户主目录" />
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="label" htmlFor="mcp-source">
                绑定可信来源（启用和试连时必选）
              </label>
              <select id="mcp-source" className="select" value={form.sourceId} onChange={(e) => setForm({ ...form, sourceId: e.target.value })}>
                <option value="">暂不绑定（仅可禁用保存）</option>
                {trustedSources.map((src) => (
                  <option key={src.id} value={src.id}>
                    {src.name} · {reviewStateLabel(src.review_state)}
                    {src.locked ? ' · 已锁定' : ''}
                  </option>
                ))}
              </select>
              <p className="mt-1 text-[11px] leading-relaxed text-text-faint">
                {trustedSources.length === 0
                  ? '还没有可信来源。请先在「安全中心」登记来源并审核通过（或取得操作审批），再回来绑定。'
                  : '绑定后由后端策略校验：仅「已审核 / 内置可信」的来源，或持有有效 source.enable 审批且未过期的来源才能启用该服务器。'}
              </p>
            </div>
            <div className="flex flex-col justify-center gap-1.5">
              <label className="flex items-center gap-2 text-[12px] text-text" htmlFor="mcp-enabled">
                <input
                  id="mcp-enabled"
                  type="checkbox"
                  className="checkbox"
                  checked={form.enabled}
                  onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
                />
                注册后立即启用
              </label>
              <p className="text-[11px] leading-relaxed text-text-faint">
                取消勾选可先以「已停用」状态登记（例如绑定来源尚待审核时），审核通过后再启用。
              </p>
            </div>
          </div>
          <div>
            <span className="label mb-1.5">额外参数</span>
            <div className="space-y-1.5">
              {form.args.map((arg, i) => (
                <div key={i} className="flex items-center gap-1.5">
                  <input
                    className="input mono h-7 text-[12px]"
                    value={arg}
                    onChange={(e) => {
                      const next = [...form.args]
                      next[i] = e.target.value
                      setForm({ ...form, args: next })
                    }}
                    placeholder={`参数 ${i + 1}`}
                    aria-label={`参数 ${i + 1}`}
                  />
                  <button
                    type="button"
                    className="btn btn-icon h-7 w-7"
                    onClick={() => setForm({ ...form, args: form.args.filter((_, idx) => idx !== i) })}
                    aria-label="移除参数"
                  >
                    ✕
                  </button>
                </div>
              ))}
              <button type="button" className="btn btn-xs" onClick={() => setForm({ ...form, args: [...form.args, ''] })}>
                <Plus size={11} />
                添加参数
              </button>
            </div>
          </div>
          <div>
            <span className="label mb-1.5">环境变量</span>
            <div className="space-y-1.5">
              {form.env.map((pair, i) => (
                <div key={i} className="flex items-center gap-1.5">
                  <input
                    className="input mono h-7 text-[12px]"
                    value={pair.key}
                    onChange={(e) => {
                      const next = [...form.env]
                      next[i] = { ...next[i], key: e.target.value }
                      setForm({ ...form, env: next })
                    }}
                    placeholder="KEY（含 TOKEN/KEY/SECRET 的值会加密存储）"
                    aria-label={`环境变量名 ${i + 1}`}
                  />
                  <input
                    className="input mono h-7 text-[12px]"
                    type="password"
                    value={pair.value}
                    onChange={(e) => {
                      const next = [...form.env]
                      next[i] = { ...next[i], value: e.target.value }
                      setForm({ ...form, env: next })
                    }}
                    placeholder="值（只写不读）"
                    aria-label={`环境变量值 ${i + 1}`}
                    autoComplete="off"
                  />
                  <button
                    type="button"
                    className="btn btn-icon h-7 w-7"
                    onClick={() => setForm({ ...form, env: form.env.filter((_, idx) => idx !== i) })}
                    aria-label="移除环境变量"
                  >
                    ✕
                  </button>
                </div>
              ))}
              <button type="button" className="btn btn-xs" onClick={() => setForm({ ...form, env: [...form.env, { key: '', value: '' }] })}>
                <Plus size={11} />
                添加变量
              </button>
            </div>
          </div>
          {testResult && (
            <div
              role="status"
              className={clsx(
                'rounded-[6px] border px-3 py-2 text-[12px] leading-relaxed',
                testResult.ok
                  ? 'border-[color-mix(in_srgb,var(--success)_35%,transparent)] bg-success-soft text-text'
                  : 'border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft text-text',
              )}
            >
              <div className="flex items-center gap-1.5 font-medium">
                <Wrench size={12} />
                {testResult.ok ? '测试连接成功（未保存）' : '测试连接失败'}
              </div>
              <div className="mt-0.5 text-text-muted">{testResult.text}</div>
              {testResult.tools && testResult.tools.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {testResult.tools.slice(0, 24).map((t) => (
                    <span key={t.name} className="badge mono">
                      {t.name}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </Modal>

      <Modal open={configOpen} onClose={() => setConfigOpen(false)} title="导出 MCP 配置（Codex）" className="max-w-[560px]" footer={
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            void navigator.clipboard.writeText(configText).then(
              () => toast('success', '已复制配置'),
              () => toast('error', '复制失败'),
            )
          }}
        >
          <Copy size={12} />
          复制配置
        </button>
      }>
        <div className="space-y-2">
          <JsonBlock value={configText} className="max-h-[320px]" />
          <p className="text-[11.5px] leading-relaxed text-text-faint">
            配置片段只包含环境变量名，不包含任何值或凭据引用；其他客户端需自行填写。
          </p>
        </div>
      </Modal>

      <ConfirmDialog
        open={!!deleteTarget}
        title={`删除 MCP 服务器「${deleteTarget?.label ?? ''}」？`}
        description="删除后引用它的角色将不再注入该服务器，已保存的加密环境变量也会被清理。"
        confirmLabel="删除"
        tone="danger"
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (deleteTarget) deleteMutation.mutate(deleteTarget.id)
        }}
      />
    </div>
  )
}


function McpHistorySection({
  serverId,
  compare,
  onCompare,
}: {
  serverId: number
  compare: { from: number; to: number } | null
  onCompare: (next: { from: number; to: number } | null) => void
}) {
  const versionsQuery = useMcpVersions(serverId)
  const diffQuery = useMcpDiff(serverId, compare?.from ?? null, compare?.to ?? null)
  const versions = versionsQuery.data?.versions ?? []
  const current = versionsQuery.data?.current_version ?? null
  return (
    <section className="rounded-[8px] border border-border bg-bg-elev">
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
        <History size={13} className="text-text-faint" />
        <span className="text-[12px] font-medium text-text">配置版本与差异</span>
        <span className="mono text-[11px] text-text-faint">共 {versions.length} 个快照</span>
        {versionsQuery.isFetching && <InlineLoading label="读取版本…" />}
        <span className="ml-auto text-[11px] text-text-faint">每次创建 / 更新都会记录配置快照（不含凭据值）</span>
      </div>
      <div className="space-y-2 p-3">
        {versionsQuery.isError ? (
          <div className="text-[12px] text-danger">读取配置版本失败：{errorMessage(versionsQuery.error)}</div>
        ) : versions.length === 0 ? (
          <div className="text-[12px] text-text-muted">暂无配置快照。</div>
        ) : (
          <div className="overflow-hidden rounded-[6px] border border-border">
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
                  const comparing = compare?.from === v.version
                  return (
                    <tr key={v.version} data-selected={comparing}>
                      <td className="mono text-text">
                        v{v.version}
                        {isCurrent && <span className="badge badge-success ml-1.5">当前</span>}
                      </td>
                      <td className="max-w-[200px] truncate text-text-muted" title={v.note}>
                        {v.note || '—'}
                      </td>
                      <td className="whitespace-nowrap text-[11px] text-text-faint">
                        {v.created_at ? new Date(v.created_at).toLocaleString('zh-CN', { hour12: false }) : '—'}
                      </td>
                      <td className="text-right">
                        {!isCurrent && current !== null && (
                          <button
                            type="button"
                            className={clsx('btn btn-xs', comparing && 'btn-primary')}
                            onClick={() => onCompare(comparing ? null : { from: v.version, to: current })}
                          >
                            {comparing ? '取消对比' : '与当前对比'}
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {compare && (
          <DiffViewer
            diff={diffQuery.data}
            loading={diffQuery.isLoading}
            error={diffQuery.isError ? errorMessage(diffQuery.error) : null}
          />
        )}
      </div>
    </section>
  )
}
