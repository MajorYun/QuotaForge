import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Cable, KeyRound, PlugZap, ShieldQuestion, Wrench } from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useConnectors } from '../../lib/queries'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { EmptyState, ErrorState, InlineLoading } from '../ui/primitives'
import { StateBadge } from './common'
import { ProjectDialog } from '../dialogs/ProjectDialog'
import type { Connector, ConnectorTool, GitHubAccount } from '../../lib/types'

const CONNECTOR_STATUS: Record<string, { label: string; tone: 'success' | 'info' | 'danger' | 'neutral' | 'warn' }> = {
  unauthorized: { label: '未授权', tone: 'neutral' },
  authorized: { label: '已授权 · 未测试', tone: 'info' },
  connected: { label: '已连接', tone: 'success' },
  error: { label: '故障', tone: 'danger' },
  available: { label: '本地可用', tone: 'success' },
  unavailable: { label: '本地不可用', tone: 'neutral' },
}

export function ConnectorsPanel() {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const connectorsQuery = useConnectors()
  const connectors = connectorsQuery.data?.connectors ?? []
  const [authTarget, setAuthTarget] = useState<Connector | null>(null)
  const [token, setToken] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [oauthUrl, setOauthUrl] = useState('')
  const [authError, setAuthError] = useState('')
  const [revokeTarget, setRevokeTarget] = useState<Connector | null>(null)
  const [toolsOpen, setToolsOpen] = useState<string | null>(null)
  const [testing, setTesting] = useState<string | null>(null)
  const [githubImportOpen, setGithubImportOpen] = useState(false)

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['connectors'] })
    void queryClient.invalidateQueries({ queryKey: ['extensions-summary'] })
  }

  const authorizeMutation = useMutation({
    mutationFn: () => {
      if (!authTarget) throw new Error('未选择连接器')
      return api.authorizeConnector(authTarget.kind, {
        token: token.trim() || undefined,
        base_url: baseUrl.trim() || undefined,
      })
    },
    onSuccess: (res) => {
      setAuthTarget(null)
      setToken('')
      setBaseUrl('')
      setAuthError('')
      toast('success', '连接器授权已保存', `${res.label} · 凭据仅保存在本机凭据库`)
      invalidate()
    },
    onError: (err) => setAuthError(errorMessage(err)),
  })

  const testConnector = async (c: Connector) => {
    setTesting(c.kind)
    try {
      const res = await api.testConnector(c.kind)
      toast(res.ok ? 'success' : 'error', res.ok ? '连接测试通过' : '连接测试失败', `${c.label}：${res.message}`)
    } catch (err) {
      toast('error', '连接测试失败', errorMessage(err))
    } finally {
      setTesting(null)
      invalidate()
    }
  }

  const revokeMutation = useMutation({
    mutationFn: (kind: string) => api.revokeConnector(kind),
    onSuccess: (res) => {
      setRevokeTarget(null)
      toast('success', '已撤销连接器授权', `${res.label} · 凭据已删除`)
      invalidate()
    },
    onError: (err) => {
      setRevokeTarget(null)
      toast('error', '撤销授权失败', errorMessage(err))
    },
  })

  return (
    <section className="rounded-[8px] border border-border bg-bg-elev" aria-label="连接器">
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
        <Cable size={13} className="text-accent-strong" />
        <span className="text-[12.5px] font-medium text-text">连接器（凭据授权 · 真实连接测试 · 工具定义）</span>
        <span className="ml-auto text-[11px] text-text-faint">
          {connectorsQuery.data ? `${connectorsQuery.data.connected} / ${connectorsQuery.data.total} 可用或已连接` : ''}
        </span>
      </div>
      {connectorsQuery.isLoading ? (
        <div className="p-3">
          <InlineLoading label="正在读取连接器…" />
        </div>
      ) : connectorsQuery.isError ? (
        <div className="p-3">
          <ErrorState compact title="读取连接器失败" message={errorMessage(connectorsQuery.error)} onRetry={() => void connectorsQuery.refetch()} />
        </div>
      ) : connectors.length === 0 ? (
        <EmptyState title="暂无连接器定义" description="后端未返回任何连接器。" className="!py-8" />
      ) : (
        <ul className="divide-y divide-border">
          {connectors.map((c) => {
            const meta = CONNECTOR_STATUS[c.status] ?? { label: c.status, tone: 'neutral' as const }
            const isLocal = c.auth_mode === 'local'
            const open = toolsOpen === c.kind
            return (
              <li key={c.kind} className="px-3 py-2.5">
                <div className="flex flex-wrap items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[12.5px] font-medium text-text">{c.label}</span>
                      <span className="mono text-[10.5px] text-text-faint">{c.kind}</span>
                      <StateBadge tone={meta.tone}>{meta.label}</StateBadge>
                      {c.has_secret && (
                        <span className="inline-flex items-center gap-1 text-[10.5px] text-text-faint">
                          <KeyRound size={10} />
                          已保存凭据（不回显）
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 text-[11.5px] leading-relaxed text-text-muted">{c.description}</div>
                    {c.base_url && (
                      <div className="mono mt-0.5 truncate text-[10.5px] text-text-faint" title={c.base_url}>
                        base_url: {c.base_url}
                      </div>
                    )}
                    {c.kind === 'github' && (
                      <div className="mt-0.5 text-[10.5px] leading-relaxed text-text-faint">
                        授权范围 scope：<span className="mono">{c.oauth_scope || 'read:user'}</span>
                        （私有仓库需包含 repo，或改用只读 GitHub App）
                      </div>
                    )}
                    {c.kind === 'github' && c.has_secret && (
                      <GitHubAccountLine onImport={() => setGithubImportOpen(true)} />
                    )}
                    {c.last_checked_at && (
                      <div className="mt-0.5 text-[10.5px] text-text-faint">
                        最近测试：{new Date(c.last_checked_at).toLocaleString('zh-CN', { hour12: false })}
                        {c.last_error ? ` · ${c.last_error}` : ''}
                      </div>
                    )}
                    {isLocal && c.last_error && <div className="mt-0.5 text-[10.5px] text-warn">{c.last_error}</div>}
                    {open && (
                      <div className="mt-2 rounded-[6px] border border-border bg-bg p-2">
                        <div className="mb-1 flex items-center gap-1.5 text-[11px] font-medium text-text">
                          <Wrench size={11} className="text-text-faint" />
                          声明的工具（{c.tools.length}）
                        </div>
                        <ToolList tools={c.tools} />
                        <div className="mt-1.5 text-[10.5px] leading-relaxed text-text-faint">{c.note}</div>
                      </div>
                    )}
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                    {!isLocal && (
                      <button
                        type="button"
                        className="btn btn-xs btn-primary"
                        onClick={() => {
                          setOauthUrl('')
                          setClientId('')
                          setClientSecret('')
                          setAuthTarget(c)
                          setToken('')
                          setBaseUrl(c.base_url || '')
                          setAuthError('')
                        }}
                      >
                        {c.has_secret ? '更新授权' : '授权'}
                      </button>
                    )}
                    <button type="button" className="btn btn-xs" onClick={() => void testConnector(c)} disabled={testing === c.kind}>
                      <PlugZap size={11} />
                      {testing === c.kind ? '测试中…' : '连接测试'}
                    </button>
                    <button type="button" className="btn btn-xs" aria-expanded={open} onClick={() => setToolsOpen(open ? null : c.kind)}>
                      工具 {c.tools.length}
                    </button>
                    {!isLocal && c.has_secret && (
                      <button type="button" className="btn btn-xs text-danger" onClick={() => setRevokeTarget(c)}>
                        撤销
                      </button>
                    )}
                  </div>
                </div>
              </li>
            )
          })}
        </ul>
      )}
      <div className="border-t border-border px-3 py-2 text-[11px] leading-relaxed text-text-faint">
        授权令牌写入本机凭据库（SecretStore，仅回显是否已配置）；连接测试执行真实探测（GitHub / Figma 官方 API、服务地址 HTTP、数据库 TCP 连通性、Playwright 本地探测），失败时不会显示为已连接。只读工具需绑定 connector:工具名，并为专家开启网络读取。数据库、浏览器、写操作和 Figma 文件列表暂不执行。
      </div>

      <Modal
        open={!!authTarget}
        onClose={() => setAuthTarget(null)}
        title={authTarget ? `授权连接器 · ${authTarget.label}` : '授权连接器'}
        description="凭据保存在本机凭据库（SecretStore），接口不会回显明文；可随时撤销授权删除凭据。"
        className="max-w-[520px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setAuthTarget(null)} disabled={authorizeMutation.isPending}>
              取消
            </button>
            <button type="button" className="btn btn-primary" onClick={() => authorizeMutation.mutate()} disabled={authorizeMutation.isPending}>
              {authorizeMutation.isPending ? '保存中…' : '保存授权'}
            </button>
          </>
        }
      >
        <div className="space-y-3">
          {authError && (
            <div role="alert" className="rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
              {authError}
            </div>
          )}
          {authTarget?.kind === 'github' && (
            <div className="space-y-2">
              {!authTarget.oauth_available && !oauthUrl && <fieldset className="space-y-2">
                <legend>首次配置 GitHub OAuth 应用</legend>
                <input className="input" aria-label="Client ID" placeholder="Client ID" autoComplete="off"
                  value={clientId} onChange={e => setClientId(e.target.value)} />
                <input className="input" type="password" aria-label="Client Secret" placeholder="Client Secret"
                  autoComplete="new-password" value={clientSecret} onChange={e => setClientSecret(e.target.value)} />
                <p className="hint">应用密钥仅保存到本机凭据存储。也可跳过此步骤，直接填写下方访问令牌。</p>
              </fieldset>}
              <p className="text-[11px] leading-relaxed text-text-muted">
                请求的授权范围（scope）：<span className="mono">{authTarget.oauth_scope || 'read:user'}</span>。
                私有仓库需要 <span className="mono">repo</span> scope（通过环境变量 <span className="mono">QF_GITHUB_OAUTH_SCOPE</span> 配置），更推荐只读 GitHub App；
                应用密钥仅保存在本机后端凭据库，不会下发到前端。未注册 GitHub OAuth 应用时，可在下方直接粘贴访问令牌。
              </p>
              <button type="button" className="btn" onClick={async () => {
                try {
                  setOauthUrl((await api.startGitHubOAuth(clientId, clientSecret)).url)
                  setClientId('')
                  setClientSecret('')
                  setAuthError('')
                  invalidate()
                }
                catch (err) { setAuthError(errorMessage(err)) }
              }}>生成 GitHub 授权链接</button>
              {oauthUrl && <div>
                <a href={oauthUrl} target="_blank" rel="noreferrer" className="text-accent">打开 GitHub 完成授权</a>
                <button type="button" className="btn ml-2" onClick={() => {
                  setOauthUrl('')
                  setAuthTarget(null)
                  invalidate()
                }}>返回并刷新</button>
              </div>}
            </div>
          )}
          {authTarget?.needs_base_url && (
            <div>
              <label className="label" htmlFor="connector-base-url">
                服务地址（base_url） <span className="text-danger">*</span>
              </label>
              <input
                id="connector-base-url"
                className="input mono mt-1"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder={authTarget.kind === 'database' ? '127.0.0.1:5432 或 tcp://host:port' : 'https://api.example.com'}
                autoComplete="off"
              />
            </div>
          )}
          <div>
            <label className="label" htmlFor="connector-token">
              {authTarget?.token_label || '访问令牌'}{' '}
              {authTarget && authTarget.kind !== 'docs' && authTarget.kind !== 'research' && authTarget.kind !== 'database' && authTarget.kind !== 'github' && authTarget.kind !== 'design' ? (
                <span className="text-danger">*</span>
              ) : null}
            </label>
            <input
              id="connector-token"
              type="password"
              className="input mono mt-1"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder={authTarget ? (authTarget.kind === 'github' ? 'ghp_… / github_pat_…' : '留空表示保持现有凭据（如需更换请填写新值）') : ''}
              autoComplete="off"
            />
            <p className="mt-1 text-[11px] text-text-faint">令牌只写不读；更新后会删除旧凭据引用。</p>
          </div>
          <div className="flex items-start gap-1.5 rounded-[6px] border border-border bg-bg px-2.5 py-2 text-[11px] leading-relaxed text-text-faint">
            <ShieldQuestion size={12} className="mt-0.5 shrink-0" />
            授权只代表已保存凭据；是否真的可用取决于连接测试结果（测试失败会显示「故障」）。
          </div>
        </div>
      </Modal>

      <ProjectDialog
        open={githubImportOpen}
        onClose={() => {
          setGithubImportOpen(false)
          invalidate()
        }}
        initialSource="github"
      />

      <ConfirmDialog
        open={!!revokeTarget}
        title={`撤销「${revokeTarget?.label ?? ''}」的授权？`}
        description="会从本机凭据库删除该连接器的令牌并将状态重置为未授权；下次使用需要重新授权。"
        confirmLabel="撤销授权"
        tone="danger"
        loading={revokeMutation.isPending}
        onCancel={() => setRevokeTarget(null)}
        onConfirm={() => {
          if (revokeTarget) revokeMutation.mutate(revokeTarget.kind)
        }}
      />
    </section>
  )
}

function ToolList({ tools }: { tools: ConnectorTool[] }) {
  if (tools.length === 0) return <div className="text-[11px] text-text-faint">该连接器没有声明工具。</div>
  return (
    <ul className="space-y-1">
      {tools.map((t) => (
        <li key={t.name} className="flex flex-wrap items-center gap-1.5 rounded-[5px] border border-border bg-bg-elev2 px-2 py-1">
          <span className="mono text-[11px] text-text">{t.name}</span>
          <span className="min-w-0 flex-1 truncate text-[10.5px] text-text-muted">{t.description}</span>
          <span className={clsx('mono rounded-[3px] px-1 text-[10px]', t.permission.includes('write') ? 'bg-warn-soft text-warn' : 'bg-bg-elev text-text-faint')}>
            {t.permission}
          </span>
        </li>
      ))}
    </ul>
  )
}

function GitHubAccountLine({ onImport }: { onImport: () => void }) {
  const [account, setAccount] = useState<GitHubAccount | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    let alive = true
    setLoading(true)
    api.githubAccount()
      .then((data) => {
        if (!alive) return
        setAccount(data)
        setError(null)
      })
      .catch((err) => {
        if (!alive) return
        setAccount(null)
        setError(errorMessage(err))
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [])
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] leading-relaxed text-text-faint">
      {loading ? (
        <span>正在读取 GitHub 账号…</span>
      ) : account ? (
        <>
          <span className="text-text-muted">
            账号：<span className="mono text-text">{account.login}</span>
            {account.name ? `（${account.name}）` : ''}
          </span>
          <span>
            scope：
            <span className="mono">{account.scopes.length ? account.scopes.join(', ') : '不可用（细粒度令牌或 GitHub App）'}</span>
          </span>
          <span>
            组织 {account.organizations.length}
            {account.organizationsPartial ? '（部分加载）' : ''}
          </span>
        </>
      ) : (
        <span role="alert" className="text-warn">
          {error || '无法读取 GitHub 账号'}
        </span>
      )}
      <button type="button" className="btn btn-xs" onClick={onImport}>
        选择仓库导入
      </button>
    </div>
  )
}
