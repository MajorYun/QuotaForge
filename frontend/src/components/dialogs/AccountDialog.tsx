import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { KeyRound, ShieldCheck } from 'lucide-react'
import { Modal } from '../ui/Modal'
import { ErrorState } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import type { Account, Provider, ProviderKindSpec } from '../../lib/types'
import { ACCOUNT_QUOTA_TYPE_LABEL, AUTH_MODE_LABEL } from '../../lib/status'

const MOCK_SCENARIOS = ['normal', 'slow', 'test_fail_once', 'audit_fail_once', 'quota_exhausted', 'auth_expired', 'crash_once']

function authHint(kind: string, mode: string): string {
  if (mode === 'chatgpt_login') {
    return '使用本机 Codex CLI 的 ChatGPT 官方登录态：请先在终端运行 `codex login` 完成登录，再回到这里点击「检查连接」。QuotaForge 不保存 ChatGPT 密码，订阅额度无法实时读取时以未知展示。'
  }
  if (mode === 'cli_login') {
    return '复用本机 WorkBuddy / CodeBuddy CLI 的官方登录态：请先在本机完成 CLI 登录，再回到这里点击「检查连接」。积分余额不支持实时查询时显示为未知，可在账号额度中手动维护或补录用量。'
  }
  if (mode === 'api_key') {
    return 'API Key 只写入系统安全存储（Windows 凭据管理器或本地加密库），不会写入数据库、日志或返回给界面。留空表示继续使用已保存的凭据。'
  }
  if (kind === 'mock') return '模拟平台不访问任何真实服务，仅用于离线演示与测试。所有额度与用量都会标注为模拟数据。'
  return '该认证方式不需要凭据。'
}

export function AccountDialog({
  open,
  onClose,
  provider,
  account,
  kinds,
}: {
  open: boolean
  onClose: () => void
  provider: Provider | null
  account?: Account | null
  kinds: ProviderKindSpec[]
}) {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const spec = useMemo(() => kinds.find((k) => k.kind === provider?.kind) ?? null, [kinds, provider?.kind])
  const authModes = spec?.auth_modes ?? ['none']

  const [label, setLabel] = useState('')
  const [authMode, setAuthMode] = useState('none')
  const [externalId, setExternalId] = useState('')
  const [credential, setCredential] = useState('')
  const [quotaType, setQuotaType] = useState('unknown')
  const [quotaUnit, setQuotaUnit] = useState('credits')
  const [quotaLimit, setQuotaLimit] = useState('')
  const [quotaUsed, setQuotaUsed] = useState('')
  const [concurrency, setConcurrency] = useState('2')
  const [scenario, setScenario] = useState('normal')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open || !provider) { setCredential(''); return }
    setError(null)
    setSaving(false)
    setCredential('')
    if (account) {
      setLabel(account.label)
      setAuthMode(account.auth_mode)
      setExternalId(account.external_id || '')
      setQuotaType(account.quota_type || 'unknown')
      setQuotaUnit(account.quota.unit || 'credits')
      setQuotaLimit(account.quota.limit === null || account.quota.limit === undefined ? '' : String(account.quota.limit))
      setQuotaUsed('')
      setConcurrency(String(account.max_concurrency ?? 2))
      setScenario(String((account.config?.scenario as string) || 'normal'))
    } else {
      const kind = provider.kind
      const mode = authModes[0] || 'none'
      setLabel('')
      setAuthMode(mode)
      setExternalId('')
      setQuotaType(kind === 'mock' ? 'simulated' : kind === 'openai_compatible' ? 'api_billing' : kind === 'codex' ? (mode === 'api_key' ? 'api_billing' : 'subscription_credits') : 'unknown')
      setQuotaUnit(kind === 'openai_compatible' ? 'usd' : 'credits')
      setQuotaLimit(kind === 'mock' ? '1000' : '')
      setQuotaUsed('')
      setConcurrency('2')
      setScenario(String(provider.config?.scenario || 'normal'))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, provider?.id, account?.id])

  if (!provider) return null

  const submit = async () => {
    setError(null)
    if (!label.trim()) return setError('请填写账号名称，用于在角色绑定与用量记录中区分账号')
    if (!account && authMode === 'api_key' && !credential.trim()) return setError('API Key 认证方式必须填写凭据')
    if (quotaLimit.trim() !== '' && (!Number.isFinite(Number(quotaLimit)) || Number(quotaLimit) < 0)) return setError('额度上限必须是非负数字，或留空表示未知')
    if (quotaUsed.trim() !== '' && (!Number.isFinite(Number(quotaUsed)) || Number(quotaUsed) < 0)) return setError('已用手动额度必须是非负数字，或留空')
    const conc = Number(concurrency)
    if (!Number.isInteger(conc) || conc < 1 || conc > 16) return setError('最大并发必须是 1–16 的整数')

    const payload: Record<string, unknown> = {
      label: label.trim(),
      external_id: externalId.trim(),
      auth_mode: authMode,
      quota_type: quotaType,
      quota_unit: quotaUnit,
      quota_limit: quotaLimit.trim() === '' ? null : Number(quotaLimit),
      max_concurrency: conc,
      config: { ...(account?.config || {}), ...(provider.kind === 'mock' ? { scenario } : {}) },
    }
    if (!account || quotaUsed.trim() !== '') {
      payload.quota_used_manual = quotaUsed.trim() === '' ? null : Number(quotaUsed)
    }
    if (credential.trim()) payload.credential = credential.trim()

    setSaving(true)
    try {
      let saved: Account
      if (account) {
        saved = await api.updateAccount(account.id, payload)
      } else {
        saved = await api.createAccount({ ...payload, provider_id: provider.id })
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['accounts'] }),
        queryClient.invalidateQueries({ queryKey: ['providers'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
        queryClient.invalidateQueries({ queryKey: ['usage-summary'] }),
      ])
      toast('success', account ? '账号已更新' : '账号已添加', `${saved.label} · ${provider.display_name}${credential ? '（凭据已写入安全存储）' : ''}`)
      setCredential('')
      onClose()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      title={account ? `编辑账号 · ${account.label}` : `新增账号 · ${provider.display_name}`}
      description={
        account
          ? '修改账号标签、认证方式、手动额度或并发。凭据字段留空表示保持不变；保存后请重新点击「检查连接」。'
          : '账号与平台绑定；每个账号可以有独立额度、并发上限与登录态。凭据不会回显给界面。'
      }
      className="max-w-[620px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={saving}>
            {saving ? '保存中…' : account ? '保存账号' : '添加账号'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法保存账号" message={error} />}

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="acc-label">账号名称 <span className="text-danger">*</span></label>
            <input id="acc-label" className="input" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="例如：主账号 / 团队订阅" maxLength={120} autoFocus />
          </div>
          <div>
            <label className="label" htmlFor="acc-ext">平台侧账号标识（可选）</label>
            <input id="acc-ext" className="input mono text-[12px]" value={externalId} onChange={(e) => setExternalId(e.target.value)} placeholder="邮箱、组织 ID 或备注标识" />
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="acc-auth">认证方式</label>
            <select id="acc-auth" className="select" value={authMode} onChange={(e) => setAuthMode(e.target.value)}>
              {authModes.map((mode) => (
                <option key={mode} value={mode}>{AUTH_MODE_LABEL[mode] || mode}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="acc-concurrency">最大并发任务数</label>
            <input id="acc-concurrency" className="input" type="number" min={1} max={16} step={1} value={concurrency} onChange={(e) => setConcurrency(e.target.value)} />
          </div>
        </div>

        <div className="rounded-[6px] border border-border bg-bg px-3 py-2.5 text-[11.5px] leading-relaxed text-text-muted">
          <div className="flex items-start gap-2">
            <ShieldCheck size={13} className="mt-0.5 shrink-0 text-text-faint" />
            <span>{authHint(provider.kind, authMode)}</span>
          </div>
        </div>

        {authMode !== 'none' && (
          <div>
            {account?.has_credential && (
              <button type="button" className="btn btn-sm" disabled={saving} onClick={async () => {
                if (!window.confirm('移除此账号保存在本机的密钥？服务商端的密钥仍需在官方控制台撤销。')) return
                setSaving(true)
                try {
                  await api.deleteCredential(account.id)
                  setCredential('')
                  await queryClient.invalidateQueries({ queryKey: ['accounts'] })
                  onClose()
                } catch (err) { setError(errorMessage(err)) } finally { setSaving(false) }
              }}>移除本机密钥</button>
            )}
            <label className="label" htmlFor="acc-credential">
              {authMode === 'api_key' ? 'API Key' : '登录凭据 / Token'} {authMode === 'api_key' && !account && <span className="text-danger">*</span>}
            </label>
            <div className="relative">
              <KeyRound size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-faint" />
              <input
                id="acc-credential"
                className="input mono pl-8 text-[12px]"
                type="password"
                value={credential}
                onChange={(e) => setCredential(e.target.value)}
                placeholder={account?.has_credential ? '已保存凭据；留空保持不变' : authMode === 'api_key' ? '粘贴 API Key（只保存到系统安全存储）' : '如平台需要额外凭据，可在此填写（可选）'}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <p className="hint">
              {account?.has_credential
                ? `当前已保存凭据（${account.credential_backend || '安全存储'}）。界面不会读取或显示明文；输入新值会覆盖旧凭据并重置连接状态。`
                : '凭据仅写入系统安全存储；接口只返回 has_credential 标记，永远不会回传明文。'}
            </p>
          </div>
        )}

        {provider.kind === 'mock' && (
          <div>
            <label className="label" htmlFor="acc-scenario">模拟场景</label>
            <select id="acc-scenario" className="select" value={scenario} onChange={(e) => setScenario(e.target.value)}>
              {MOCK_SCENARIOS.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
            <p className="hint">模拟场景用于在离线环境验证完整流程：normal 正常、slow 慢速、test_fail_once 首次测试失败、audit_fail_once 首次审计驳回、quota_exhausted 额度用尽、auth_expired 授权过期、crash_once 首次崩溃恢复。</p>
          </div>
        )}

        <div className="rounded-[6px] border border-border bg-bg p-3">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[12px] font-medium text-text">额度计量</span>
            <span className="text-[11px] text-text-faint">无法实时读取时必须展示为「未知」，不得填 0 冒充</span>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="label" htmlFor="acc-qtype">额度类型</label>
              <select id="acc-qtype" className="select" value={quotaType} onChange={(e) => setQuotaType(e.target.value)}>
                {Object.entries(ACCOUNT_QUOTA_TYPE_LABEL).map(([value, text]) => (
                  <option key={value} value={value}>{text}（{value}）</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="acc-unit">计量单位</label>
              <select id="acc-unit" className="select" value={quotaUnit} onChange={(e) => setQuotaUnit(e.target.value)}>
                <option value="credits">credits（积分）</option>
                <option value="usd">usd（美元）</option>
                <option value="tokens">tokens</option>
                <option value="requests">requests（次）</option>
              </select>
            </div>
            <div>
              <label className="label" htmlFor="acc-limit">额度上限</label>
              <input id="acc-limit" className="input" type="number" min={0} step="0.01" value={quotaLimit} onChange={(e) => setQuotaLimit(e.target.value)} placeholder="留空表示未知 / 不支持实时查询" />
            </div>
            <div>
              <label className="label" htmlFor="acc-used">{account ? '追加手动已用量（留空保持不变）' : '手动已用量（可选）'}</label>
              <input id="acc-used" className="input" type="number" min={0} step="0.01" value={quotaUsed} onChange={(e) => setQuotaUsed(e.target.value)} placeholder={account ? '留空则不修改已有的手动基数' : '例如从官方控制台抄录的已用量'} />
            </div>
          </div>
          <p className="hint">只有你明确填写上限，QuotaForge 才会计算剩余量；否则显示为未知。其余用量可从任务运行记录中自动累计，二者单位必须一致。</p>
        </div>
      </div>
    </Modal>
  )
}
