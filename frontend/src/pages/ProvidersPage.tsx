import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  Cable,
  Check,
  ChevronDown,
  Cpu,
  FlaskConical,
  KeyRound,
  Minus,
  Pencil,
  PlugZap,
  Plus,
  RefreshCw,
  Settings2,
  ShieldAlert,
  TerminalSquare,
  Trash2,
} from 'lucide-react'
import { useAccounts, useProviders } from '../lib/queries'
import { useAppState } from '../lib/store'
import { api, errorMessage } from '../lib/api'
import type { Account, ModelInfo, Provider, ProviderKindSpec } from '../lib/types'
import {
  ACCOUNT_QUOTA_TYPE_LABEL,
  AUTH_MODE_LABEL,
  PROVIDER_STATUS_LABEL,
  type Tone,
} from '../lib/status'
import {
  AccountStatusBadge,
  Badge,
  EmptyState,
  ErrorState,
  LoadingBlock,
  QuotaBar,
} from '../components/ui/primitives'
import { ConfirmDialog } from '../components/ui/Modal'
import { AccountDialog } from '../components/dialogs/AccountDialog'
import { ProviderDialog } from '../components/dialogs/ProviderDialog'
import { ModelDialog } from '../components/dialogs/ModelDialog'
import { AuthGuideDialog } from '../components/dialogs/AuthGuideDialog'
import { CopyButton } from '../components/CopyButton'
import { formatBytes, formatDateTime, formatRelative } from '../lib/format'

function providerTone(status: string): Tone {
  if (status === 'available') return 'success'
  if (status === 'auth_expired' || status === 'unavailable' || status === 'error') return 'danger'
  if (status === 'disabled') return 'neutral'
  return 'neutral'
}

function ProviderIcon({ kind }: { kind: string }) {
  const map: Record<string, typeof Cable> = {
    mock: FlaskConical,
    codex: TerminalSquare,
    workbuddy: Cpu,
    openai_compatible: PlugZap,
  }
  const Icon = map[kind] || Cable
  return (
    <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[7px] border border-border bg-bg-elev2 text-text-muted">
      <Icon size={16} strokeWidth={1.8} />
    </span>
  )
}

const CAP_LABELS: Record<string, string> = {
  discover_models: '模型发现',
  get_usage: '实时额度',
  start_task: '启动任务',
  cancel_task: '取消任务',
  resume_task: '会话恢复',
  check_connection: '连接检查',
  stream_events: '事件流',
}

type ConfirmTarget =
  | { type: 'account'; account: Account }
  | { type: 'provider'; provider: Provider }
  | { type: 'model'; provider: Provider; model: ModelInfo }
  | null

export function ProvidersPage() {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const providersQuery = useProviders()
  const accountsQuery = useAccounts()
  const kindsQuery = useQuery({ queryKey: ['provider-kinds'], queryFn: api.providerKinds, select: (d) => d.kinds, staleTime: 60000 })

  const providers = providersQuery.data ?? []
  const accounts = accountsQuery.data ?? []
  const kinds: ProviderKindSpec[] = kindsQuery.data ?? []

  const [expandedModels, setExpandedModels] = useState<Set<number>>(new Set())
  const [providerDialog, setProviderDialog] = useState<{ open: boolean; provider: Provider | null }>({ open: false, provider: null })
  const [accountDialog, setAccountDialog] = useState<{ open: boolean; provider: Provider | null; account: Account | null }>({ open: false, provider: null, account: null })
  const [modelDialog, setModelDialog] = useState<{ open: boolean; provider: Provider | null }>({ open: false, provider: null })
  const [showDemo, setShowDemo] = useState(false)
  const [guideProvider, setGuideProvider] = useState<Provider | null>(null)
  const [confirm, setConfirm] = useState<ConfirmTarget>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)

  const summary = useMemo(() => {
    const problems = accounts.filter((a) => ['auth_expired', 'quota_exceeded', 'unavailable'].includes(a.status))
    const unboundMock = providers.filter((p) => p.is_mock).length
    return {
      accounts: accounts.length,
      problems: problems.length,
      enabled: providers.filter((p) => p.enabled).length,
      mock: unboundMock,
    }
  }, [accounts, providers])

  const invalidateAll = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['providers'] }),
      queryClient.invalidateQueries({ queryKey: ['accounts'] }),
      queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      queryClient.invalidateQueries({ queryKey: ['usage-summary'] }),
      queryClient.invalidateQueries({ queryKey: ['teams'] }),
      queryClient.invalidateQueries({ queryKey: ['tasks'] }),
    ])
  }

  const toggleModels = (id: number) => {
    setExpandedModels((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const run = async (key: string, action: () => Promise<void>) => {
    setBusyKey(key)
    try {
      await action()
    } finally {
      setBusyKey(null)
    }
  }

  const checkProvider = (provider: Provider) =>
    run(`check-provider:${provider.id}`, async () => {
      try {
        const result = await api.checkProvider(provider.id)
        await invalidateAll()
        toast(result.ok ? 'success' : 'warning', result.ok ? `${provider.display_name} 连接正常` : `${provider.display_name} 连接异常`, result.message)
      } catch (err) {
        toast('error', '检查平台连接失败', errorMessage(err))
      }
    })

  const toggleProvider = (provider: Provider) =>
    run(`toggle-provider:${provider.id}`, async () => {
      try {
        await api.updateProvider(provider.id, { enabled: !provider.enabled })
        await invalidateAll()
        toast('success', provider.enabled ? `${provider.display_name} 已停用` : `${provider.display_name} 已启用`, provider.enabled ? '停用后调度器不会再向其派发任务。' : undefined)
      } catch (err) {
        toast('error', '更新平台状态失败', errorMessage(err))
      }
    })

  const checkAccount = (account: Account) =>
    run(`check-account:${account.id}`, async () => {
      try {
        const result = await api.checkAccount(account.id)
        await invalidateAll()
        toast(result.ok ? 'success' : 'warning', result.ok ? `${account.label} 连接正常` : `${account.label} 连接异常`, result.message)
      } catch (err) {
        toast('error', '检查账号连接失败', errorMessage(err))
      }
    })

  const discoverModels = (provider: Provider) =>
    run(`discover:${provider.id}`, async () => {
      try {
        const firstAccount = accounts.find((a) => a.provider_id === provider.id)
        const result = await api.discoverModels(provider.id, firstAccount?.id)
        await invalidateAll()
        setExpandedModels((prev) => new Set(prev).add(provider.id))
        toast('success', '模型列表已刷新', `${provider.display_name}：新增 ${result.created} 个，更新 ${result.updated} 个。`)
      } catch (err) {
        toast('error', '刷新模型失败', errorMessage(err))
      }
    })

  const toggleModelAvailable = (provider: Provider, model: ModelInfo) =>
    run(`model-toggle:${model.id}`, async () => {
      try {
        await api.updateModel(model.id, { available: !model.available })
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['providers'] }),
          queryClient.invalidateQueries({ queryKey: ['teams'] }),
        ])
        toast('success', model.available ? '模型已标记为不可用' : '模型已标记为可用', `${model.model_key}`)
      } catch (err) {
        toast('error', '更新模型失败', errorMessage(err))
      }
    })

  const executeDelete = async () => {
    if (!confirm) return
    setDeleting(true)
    try {
      if (confirm.type === 'account') {
        await api.deleteAccount(confirm.account.id)
        toast('success', '账号已断开并移除', `${confirm.account.label} 的凭据已从安全存储删除，绑定它的角色已解除绑定。`)
      } else if (confirm.type === 'provider') {
        await api.deleteProvider(confirm.provider.id)
        toast('success', '平台已移除', `${confirm.provider.display_name} 及其账号、模型与凭据已删除。`)
      } else {
        await api.deleteModel(confirm.model.id)
        toast('success', '模型已移除', confirm.model.model_key)
      }
      await invalidateAll()
      setConfirm(null)
    } catch (err) {
      toast('error', '删除未完成', errorMessage(err))
    } finally {
      setDeleting(false)
    }
  }

  if (providersQuery.isLoading || accountsQuery.isLoading) {
    return <LoadingBlock label="正在读取平台、账号与模型…" rows={6} />
  }

  if (providersQuery.isError || accountsQuery.isError) {
    return (
      <div className="h-full overflow-y-auto">
        <ErrorState
          title="无法读取平台与账号"
          message={errorMessage(providersQuery.error || accountsQuery.error)}
          onRetry={() => {
            void providersQuery.refetch()
            void accountsQuery.refetch()
          }}
        />
      </div>
    )
  }

  return (
    <div className="scroll-area h-full">
      <div className="mx-auto max-w-[1220px] space-y-4 px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-[18px] font-semibold tracking-[-0.02em] text-text">平台与账号</h1>
            <p className="mt-0.5 text-[12px] text-text-muted">
              {summary.enabled} 个平台启用<span className="mx-1.5 text-text-faint">·</span>
              {summary.accounts} 个账号
              {summary.problems > 0 && (
                <>
                  <span className="mx-1.5 text-text-faint">·</span>
                  <span className="text-warn">{summary.problems} 个账号需要处理</span>
                </>
              )}
              <span className="mx-1.5 text-text-faint">·</span>
              凭据只保存在系统安全存储，界面永不回显
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              className="btn btn-icon"
              onClick={() => {
                void invalidateAll()
                void kindsQuery.refetch()
              }}
              title="刷新平台、账号与模型"
              aria-label="刷新平台、账号与模型"
            >
              <RefreshCw size={14} className={clsx(busyKey === 'refresh' && 'animate-spin')} />
            </button>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setProviderDialog({ open: true, provider: null })}>
              <Plus size={13} />
              添加平台
            </button>
          </div>
        </div>

        {providers.length === 0 ? (
          <div className="panel">
            <EmptyState
              icon={<Cable size={18} />}
              title="还没有配置任何平台"
              description="添加官方 CLI（Codex、WorkBuddy）或兼容 API 平台，然后为平台添加独立账号与凭据。"
              action={<button type="button" className="btn btn-sm btn-primary" onClick={() => setProviderDialog({ open: true, provider: null })}>添加平台</button>}
            />
          </div>
        ) : (
          <div className="space-y-3">
            {providers.some(p => p.is_mock) && (
              <button type="button" className="btn btn-sm" aria-expanded={showDemo} onClick={() => setShowDemo(!showDemo)}>
                {showDemo ? '收起离线演示' : '显示离线演示'}
              </button>
            )}
            {providers.filter(p => showDemo || !p.is_mock).map((provider) => {
              const pAccounts = accounts.filter((a) => a.provider_id === provider.id)
              const caps = provider.capabilities || {}
              const usageUnsupported = caps.get_usage === 'unavailable'
              const discoverUnsupported = caps.discover_models === 'unavailable'
              const modelsOpen = expandedModels.has(provider.id)

              return (
                <section key={provider.id} className={clsx('panel overflow-hidden', !provider.enabled && 'opacity-[0.86]')}>
                  {/* provider header */}
                  <div className="flex flex-wrap items-start gap-3 px-4 py-3">
                    <ProviderIcon kind={provider.kind} />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <h2 className="text-[13.5px] font-semibold tracking-[-0.005em] text-text">{provider.display_name}</h2>
                        <span className="mono text-[10.5px] text-text-faint">{provider.name}</span>
                        {provider.is_mock && <Badge tone="mock">离线模拟</Badge>}
                        {!provider.enabled && <Badge tone="neutral">已停用</Badge>}
                        <Badge tone={providerTone(provider.status)}>{PROVIDER_STATUS_LABEL[provider.status] || provider.status}</Badge>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-text-muted">
                        <span className="line-clamp-1">{provider.status_detail || '尚未检查连接'}</span>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        role="switch"
                        aria-checked={provider.enabled}
                        aria-label={provider.enabled ? `停用 ${provider.display_name}` : `启用 ${provider.display_name}`}
                        onClick={() => void toggleProvider(provider)}
                        disabled={busyKey === `toggle-provider:${provider.id}`}
                        className={clsx(
                          'inline-flex h-7 items-center gap-1.5 rounded-[6px] border px-2 text-[11.5px] font-medium transition-colors',
                          provider.enabled
                            ? 'border-[color-mix(in_srgb,var(--success)_30%,transparent)] bg-success-soft text-success'
                            : 'border-border bg-bg text-text-faint',
                        )}
                        title={provider.enabled ? '点击停用平台' : '点击启用平台'}
                      >
                        <span className={clsx('h-3.5 w-6 rounded-full p-0.5 transition-colors', provider.enabled ? 'bg-success/70' : 'bg-border-strong')}>
                          <span className={clsx('block h-2.5 w-2.5 rounded-full bg-bg-elev transition-transform', provider.enabled && 'translate-x-2.5')} />
                        </span>
                        {provider.enabled ? '启用' : '停用'}
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => void checkProvider(provider)} disabled={busyKey === `check-provider:${provider.id}`}>
                        <RefreshCw size={12} className={clsx(busyKey === `check-provider:${provider.id}` && 'animate-spin')} />
                        检查连接
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => setGuideProvider(provider)} title="查看该平台的官方授权与配置说明">
                        <ShieldAlert size={12} />
                        授权说明
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void discoverModels(provider)}
                        disabled={discoverUnsupported || busyKey === `discover:${provider.id}`}
                        title={discoverUnsupported ? '该平台不支持自动发现模型，请展开模型列表手动添加' : '调用平台能力刷新模型列表'}
                      >
                        <RefreshCw size={12} className={clsx(busyKey === `discover:${provider.id}` && 'animate-spin')} />
                        刷新模型
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => setProviderDialog({ open: true, provider })} title="编辑平台连接配置">
                        <Settings2 size={12} />
                        配置
                      </button>
                      <button type="button" className="btn btn-sm btn-primary" onClick={() => setAccountDialog({ open: true, provider, account: null })}>
                        <Plus size={12} />
                        新增账号
                      </button>
                    </div>
                  </div>

                  {/* accounts */}
                  {pAccounts.length === 0 ? (
                    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border bg-bg/30 px-4 py-3 text-[12px] text-text-faint">
                      <span>还没有账号。添加独立账号后，才能为角色绑定模型并执行任务。</span>
                      <button type="button" className="btn btn-xs" onClick={() => setAccountDialog({ open: true, provider, account: null })}>
                        <Plus size={11} />
                        添加第一个账号
                      </button>
                    </div>
                  ) : (
                    <div className="border-t border-border">
                      {pAccounts.map((account, index) => (
                        <div
                          key={account.id}
                          className={clsx('flex flex-wrap items-start gap-x-4 gap-y-3 px-4 py-3', index > 0 && 'border-t border-border/70')}
                        >
                          <div className="min-w-[200px] flex-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="truncate text-[12.5px] font-medium text-text">{account.label}</span>
                              {account.is_mock && <Badge tone="mock">模拟</Badge>}
                              <AccountStatusBadge status={account.status} />
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-text-faint">
                              <span>{AUTH_MODE_LABEL[account.auth_mode] || account.auth_mode}</span>
                              <span>·</span>
                              <span>{ACCOUNT_QUOTA_TYPE_LABEL[account.quota_type] || account.quota_type}</span>
                              <span>·</span>
                              <span>并发 {account.max_concurrency}</span>
                              {account.has_credential ? (
                                <>
                                  <span>·</span>
                                  <span className="inline-flex items-center gap-1 text-text-muted">
                                    <KeyRound size={10} />
                                    凭据已加密保存{account.credential_backend ? `（${account.credential_backend}）` : ''}
                                  </span>
                                </>
                              ) : account.auth_mode !== 'none' ? (
                                <>
                                  <span>·</span>
                                  <span className="text-warn">尚无凭据</span>
                                </>
                              ) : null}
                            </div>
                            {account.status_detail && (
                              <div
                                className={clsx(
                                  'mt-1 line-clamp-2 text-[11px] leading-relaxed',
                                  ['auth_expired', 'unavailable', 'quota_exceeded'].includes(account.status) ? 'text-warn' : 'text-text-muted',
                                )}
                                title={account.status_detail}
                              >
                                {account.status_detail}
                              </div>
                            )}
                            {account.external_id && <div className="mono mt-0.5 truncate text-[10.5px] text-text-faint">ID {account.external_id}</div>}
                          </div>

                          <div className="min-w-[230px] flex-1 xl:max-w-[330px]">
                            <QuotaBar quota={account.quota} unsupportedRealtime={usageUnsupported} />
                          </div>

                          <div className="flex shrink-0 items-center gap-1.5">
                            <button type="button" className="btn btn-sm" onClick={() => void checkAccount(account)} disabled={busyKey === `check-account:${account.id}`}>
                              <RefreshCw size={12} className={clsx(busyKey === `check-account:${account.id}` && 'animate-spin')} />
                              检查连接
                            </button>
                            <button type="button" className="btn btn-sm" onClick={() => setAccountDialog({ open: true, provider, account })}>
                              <Pencil size={12} />
                              编辑
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm btn-ghost !px-2 text-text-faint hover:!text-danger"
                              onClick={() => setConfirm({ type: 'account', account })}
                              title="断开连接并删除账号"
                              aria-label={`删除账号 ${account.label}`}
                            >
                              <Trash2 size={13} />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  {/* capabilities + models bar */}
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-border bg-bg/40 px-4 py-2 text-[11px]">
                    {(['discover_models', 'get_usage', 'start_task', 'resume_task', 'cancel_task'] as const).map((cap) => {
                      const ok = caps[cap] === 'available'
                      return (
                        <span key={cap} className={clsx('inline-flex items-center gap-1', ok ? 'text-text-muted' : 'text-text-faint')} title={`平台能力：${cap} = ${caps[cap] || '未知'}`}>
                          {ok ? <Check size={11} className="text-success" /> : <Minus size={11} />}
                          {CAP_LABELS[cap]}
                          {!ok && cap === 'get_usage' && <span className="text-text-faint">（未知）</span>}
                        </span>
                      )
                    })}
                    <div className="ml-auto flex items-center gap-1.5">
                      <button
                        type="button"
                        className="inline-flex h-6 items-center gap-1 rounded-[5px] px-2 text-[11.5px] font-medium text-text-muted hover:bg-bg-hover hover:text-text"
                        onClick={() => toggleModels(provider.id)}
                        aria-expanded={modelsOpen}
                      >
                        <ChevronDown size={12} className={clsx('transition-transform', modelsOpen && 'rotate-180')} />
                        模型列表
                        <span className="mono text-[10.5px] text-text-faint">{provider.models.length}</span>
                      </button>
                      <button type="button" className="btn btn-xs" onClick={() => setModelDialog({ open: true, provider })}>
                        <Plus size={11} />
                        手动添加模型
                      </button>

                        <button
                          type="button"
                          className="inline-flex h-6 items-center gap-1 rounded-[5px] px-1.5 text-[11px] text-text-faint hover:bg-danger-soft hover:text-danger"
                          onClick={() => setConfirm({ type: 'provider', provider })}
                          title="删除平台及其账号与模型"
                        >
                          <Trash2 size={11} />
                          删除平台
                        </button>
                    </div>
                  </div>

                  {modelsOpen && (
                    <div className="border-t border-border">
                      {provider.models.length === 0 ? (
                        <div className="px-4 py-4 text-center text-[11.5px] text-text-faint">
                          还没有模型记录。{discoverUnsupported ? '该平台不支持自动发现，请手动添加模型标识。' : '点击「刷新模型」尝试从平台获取，或手动添加。'}
                        </div>
                      ) : (
                        <div className="overflow-x-auto">
                          <table className="qf-table">
                            <thead>
                              <tr>
                                <th>模型标识</th>
                                <th>显示名称</th>
                                <th>能力</th>
                                <th>推理等级</th>
                                <th>上下文</th>
                                <th>可用</th>
                                <th className="w-10" />
                              </tr>
                            </thead>
                            <tbody>
                              {provider.models.map((model) => (
                                <tr key={model.id}>
                                  <td className="mono text-[11.5px] text-text">{model.model_key}</td>
                                  <td className="text-[12px] text-text-muted">{model.display_name}</td>
                                  <td>
                                    <div className="flex flex-wrap gap-1">
                                      {(model.capabilities || []).slice(0, 4).map((cap) => (
                                        <span key={cap} className="badge bg-bg-elev2 text-[10px] text-text-faint">{cap}</span>
                                      ))}
                                    </div>
                                  </td>
                                  <td className="mono text-[11px] text-text-muted">{(model.reasoning_levels || []).join(' / ') || '—'}</td>
                                  <td className="mono text-[11px] text-text-muted">{model.context_window ? formatBytes(model.context_window).replace('B', 'B') : '—'}</td>
                                  <td>
                                    <button
                                      type="button"
                                      role="switch"
                                      aria-checked={model.available}
                                      onClick={() => void toggleModelAvailable(provider, model)}
                                      disabled={busyKey === `model-toggle:${model.id}`}
                                      className={clsx(
                                        'inline-flex h-6 items-center gap-1.5 rounded-[5px] border px-1.5 text-[11px] font-medium',
                                        model.available ? 'border-[color-mix(in_srgb,var(--success)_28%,transparent)] bg-success-soft text-success' : 'border-border bg-bg text-text-faint',
                                      )}
                                      title={model.available ? '点击标记为不可用' : '点击标记为可用'}
                                    >
                                      <span className={clsx('h-2.5 w-2.5 rounded-full', model.available ? 'bg-success' : 'bg-text-faint/60')} />
                                      {model.available ? '可用' : '不可用'}
                                    </button>
                                  </td>
                                  <td>
                                    <button
                                      type="button"
                                      className="btn btn-icon h-6 w-6 text-text-faint hover:!text-danger"
                                      onClick={() => setConfirm({ type: 'model', provider, model })}
                                      title="删除模型"
                                      aria-label={`删除模型 ${model.model_key}`}
                                    >
                                      <Trash2 size={12} />
                                    </button>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  )}
                </section>
              )
            })}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2 rounded-[7px] border border-border bg-bg-elev px-4 py-2.5 text-[11.5px] leading-relaxed text-text-faint">
          <FlaskConical size={13} className="shrink-0 text-mock" />
          <span>
            「离线模拟」平台不访问任何真实服务，适合验证完整流程与故障路径。真实平台无法读取的额度始终显示为「未知」，模拟与估算数据均带来源标记。
          </span>
        </div>
      </div>

      <ProviderDialog open={providerDialog.open} onClose={() => setProviderDialog({ open: false, provider: null })} provider={providerDialog.provider} kinds={kinds} />
      <AccountDialog
        open={accountDialog.open}
        onClose={() => setAccountDialog({ open: false, provider: null, account: null })}
        provider={accountDialog.provider}
        account={accountDialog.account}
        kinds={kinds}
      />
      <ModelDialog open={modelDialog.open} onClose={() => setModelDialog({ open: false, provider: null })} provider={modelDialog.provider} />
      <AuthGuideDialog open={!!guideProvider} onClose={() => setGuideProvider(null)} provider={guideProvider} />

      <ConfirmDialog
        open={!!confirm}
        title={
          confirm?.type === 'account'
            ? `断开并移除账号「${confirm.account.label}」？`
            : confirm?.type === 'provider'
              ? `删除平台「${confirm.provider.display_name}」？`
              : confirm?.type === 'model'
                ? `删除模型「${confirm.model.model_key}」？`
                : ''
        }
        description={
          confirm?.type === 'account'
            ? '账号的登录凭据或 API Key 会从系统安全存储中删除，绑定该账号的角色会被解除绑定；正在使用该账号的任务会在下一次调度时阻塞。此操作不可撤销。'
            : confirm?.type === 'provider'
              ? '平台、其下所有账号与模型记录都会被删除，相关凭据会从系统安全存储中移除。绑定这些账号的角色会被解除绑定。此操作不可撤销。'
              : confirm?.type === 'model'
                ? '该模型会从平台模型中移除，绑定它的角色会变为未绑定。已有任务记录不受影响。此操作不可撤销。'
                : ''
        }
        details={
          confirm?.type === 'account' ? (
            <div className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[12px] text-text-muted">
              <div className="flex justify-between gap-3"><span className="text-text-faint">账号</span><span className="text-text">{confirm.account.label}</span></div>
              <div className="mt-1 flex justify-between gap-3"><span className="text-text-faint">平台</span><span>{confirm.account.provider_name}</span></div>
              <div className="mt-1 flex justify-between gap-3"><span className="text-text-faint">凭据</span><span>{confirm.account.has_credential ? '已保存，将被删除' : '当前未保存'}</span></div>
            </div>
          ) : undefined
        }
        confirmLabel={confirm?.type === 'account' ? '断开并移除账号' : confirm?.type === 'provider' ? '删除平台' : '删除模型'}
        tone="danger"
        loading={deleting}
        onCancel={() => setConfirm(null)}
        onConfirm={() => void executeDelete()}
      />
    </div>
  )
}
