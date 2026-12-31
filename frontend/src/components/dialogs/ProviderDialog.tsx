import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Modal } from '../ui/Modal'
import { ErrorState } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import type { Provider, ProviderKindSpec } from '../../lib/types'
import { AUTH_MODE_LABEL } from '../../lib/status'

export function ProviderDialog({
  open,
  onClose,
  provider,
  kinds,
}: {
  open: boolean
  onClose: () => void
  provider?: Provider | null
  kinds: ProviderKindSpec[]
}) {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const isEdit = !!provider
  const [kind, setKind] = useState('openai_compatible')
  const [displayName, setDisplayName] = useState('')
  const [name, setName] = useState('')
  const [config, setConfig] = useState<Record<string, unknown>>({})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const spec = useMemo(() => kinds.find((k) => k.kind === (provider?.kind ?? kind)) ?? null, [kinds, provider?.kind, kind])

  useEffect(() => {
    if (!open) return
    setError(null)
    setSaving(false)
    if (provider) {
      setKind(provider.kind)
      setDisplayName(provider.display_name)
      setName(provider.name)
      setConfig({ ...(provider.config || {}) })
    } else {
      const preferred = kinds.find((k) => k.kind === 'openai_compatible') ?? kinds[0]
      const initialKind = preferred?.kind ?? 'openai_compatible'
      setKind(initialKind)
      setDisplayName(preferred?.display_name ?? '')
      setName('')
      setConfig({ ...(preferred?.default_config || {}) })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, provider?.id])

  const chooseKind = (nextKind: string) => {
    setKind(nextKind)
    const nextSpec = kinds.find((k) => k.kind === nextKind)
    if (nextSpec) {
      setDisplayName(nextSpec.display_name)
      setConfig({ ...nextSpec.default_config })
      setName('')
    }
  }

  const setConfigField = (key: string, value: unknown) => setConfig((prev) => ({ ...prev, [key]: value }))

  const submit = async () => {
    setError(null)
    if (!displayName.trim()) return setError('请填写平台显示名称')
    if (!spec) return setError('未知的平台类型')
    const cleaned: Record<string, unknown> = { ...config }
    for (const field of spec.config_fields || []) {
      const value = cleaned[field.key]
      if (field.type === 'number' && value !== '' && value !== undefined && value !== null) {
        const n = Number(value)
        if (!Number.isFinite(n) || n < 0) return setError(`「${field.label}」必须是非负数字`)
        cleaned[field.key] = n
      }
    }
    if (spec.kind === 'openai_compatible') {
      const base = String(cleaned.base_url || '').trim()
      if (base && !/^https?:\/\//i.test(base)) return setError('Base URL 必须以 http:// 或 https:// 开头，并包含 /v1（如适用）')
      cleaned.base_url = base
      if (cleaned.timeout_seconds === '') cleaned.timeout_seconds = null
      if (cleaned.workspace_tools && !cleaned.token_budget) return setError('启用前请设置单次运行 token 预算')
    }
    setSaving(true)
    try {
      if (provider) {
        await api.updateProvider(provider.id, { display_name: displayName.trim(), config: cleaned })
        toast('success', '平台配置已更新', provider.display_name)
      } else {
        const created = await api.createProvider({
          kind: spec.kind,
          name: name.trim() || undefined,
          display_name: displayName.trim(),
          enabled: true,
          config: cleaned,
        })
        toast('success', '平台已添加', `${created.display_name} · 请添加账号并检查连接。`)
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['providers'] }),
        queryClient.invalidateQueries({ queryKey: ['accounts'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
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
      title={isEdit ? `配置平台 · ${provider?.display_name}` : '添加平台'}
      description={
        isEdit
          ? '配置只影响之后发起的连接检查与任务调用；已保存到安全存储的凭据不会在这里显示。'
          : 'QuotaForge 通过官方 CLI 或兼容 API 接入模型，不代理、不转发也不收集账号凭据。'
      }
      className="max-w-[600px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={saving}>
            {saving ? '保存中…' : isEdit ? '保存配置' : '添加平台'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法保存平台配置" message={error} />}

        {!isEdit && (
          <div>
            <label className="label" htmlFor="prov-kind">平台类型</label>
            <select id="prov-kind" className="select" value={kind} onChange={(e) => chooseKind(e.target.value)}>
              {kinds.map((k) => (
                <option key={k.kind} value={k.kind}>
                  {k.display_name}{k.is_mock ? '（离线模拟）' : ''}
                </option>
              ))}
            </select>
            {spec && <p className="hint">{spec.description}</p>}
          </div>
        )}

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="prov-display">显示名称 <span className="text-danger">*</span></label>
            <input id="prov-display" className="input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} maxLength={120} />
          </div>
          {!isEdit && (
            <div>
              <label className="label" htmlFor="prov-name">平台标识（可选）</label>
              <input id="prov-name" className="input mono text-[12px]" value={name} onChange={(e) => setName(e.target.value)} placeholder={kind === 'openai_compatible' ? '例如 company-gateway' : `留空默认为 ${kind}`} spellCheck={false} />
            </div>
          )}
          {isEdit && spec && (
            <div>
              <div className="label">认证方式</div>
              <div className="flex h-8 flex-wrap items-center gap-1.5">
                {spec.auth_modes.map((mode) => (
                  <span key={mode} className="badge bg-bg-elev2 text-text-muted">{AUTH_MODE_LABEL[mode] || mode}</span>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="space-y-3 rounded-[6px] border border-border bg-bg p-3">
          <div className="text-[12px] font-medium text-text">连接配置</div>
          {(spec?.config_fields || []).length === 0 && <div className="text-[11.5px] text-text-faint">该平台没有额外配置项。</div>}
          {spec?.kind === 'openai_compatible' && (
            <div className="space-y-2 rounded-md border border-border p-3">
              <button type="button" className="btn btn-sm" onClick={() => {
                if (!provider) { setName('deepseek'); setDisplayName('DeepSeek API') }
                setConfig({ base_url: 'https://api.deepseek.com', default_model: 'deepseek-flash',
                  thinking: 'disabled', max_tokens: 2048, token_budget: 32000, workspace_tools: false, include_usage: true })
              }}>使用 DeepSeek 官方预设</button>
              <p className="hint">Chat Completions · deepseek-flash / deepseek-v4-pro。保存后添加账号，在密码框填写 API Key。可刷新模型或手动添加模型 ID，再逐角色绑定。实际费用与余额以服务商为准。</p>
              <div className="grid grid-cols-3 gap-2">
                <label className="label">思考模式
                  <select className="select" value={String(config.thinking ?? '')} onChange={e => setConfigField('thinking', e.target.value)}>
                    <option value="">服务商默认</option><option value="enabled">开启</option><option value="disabled">关闭</option>
                  </select>
                </label>
                <label className="label">单轮输出上限
                  <input className="input" type="number" min={1} max={8192} value={String(config.max_tokens ?? 2048)}
                    onChange={e => setConfigField('max_tokens', Number(e.target.value))} />
                </label>
                <label className="label">单次运行 token 预算
                  <input className="input" type="number" min={1} max={100000} value={String(config.token_budget ?? 32000)}
                    onChange={e => setConfigField('token_budget', Number(e.target.value))} />
                </label>
              </div>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={config.workspace_tools === true} onChange={e => setConfig(prev => ({
                  ...prev, workspace_tools: e.target.checked, token_budget: prev.token_budget ?? 32000,
                }))} />授权此平台按任务和角色范围读写工作树、查看差异和检查语法
              </label>
              <p className="hint">启用后允许将授权文件内容发给该端点。最多六轮，不允许模型直接执行 shell。预算按单次运行计算，重试和审计另计。更换端点前先移除密钥。</p>
            </div>
          )}
          {(spec?.config_fields || []).map((field) => (
            <div key={field.key} className="grid grid-cols-[190px_minmax(0,1fr)] items-center gap-3">
              <label className="text-[12px] text-text-muted" htmlFor={`prov-cfg-${field.key}`}>
                {field.label}
                <span className="mono ml-1.5 text-[10px] text-text-faint">{field.key}</span>
              </label>
              {field.type === 'select' ? (
                <select
                  id={`prov-cfg-${field.key}`}
                  className="select"
                  value={String(config[field.key] ?? '')}
                  onChange={(e) => setConfigField(field.key, e.target.value)}
                >
                  {(field.options || []).map((opt) => (
                    <option key={opt} value={opt}>{opt}</option>
                  ))}
                </select>
              ) : (
                <input
                  id={`prov-cfg-${field.key}`}
                  className="input mono text-[12px]"
                  type={field.type === 'number' ? 'number' : 'text'}
                  value={config[field.key] === undefined || config[field.key] === null ? '' : String(config[field.key])}
                  onChange={(e) => setConfigField(field.key, e.target.value)}
                  placeholder={field.key === 'base_url' ? 'https://api.example.com/v1' : ''}
                  spellCheck={false}
                />
              )}
            </div>
          ))}
          {spec?.kind === 'openai_compatible' && (
            <p className="text-[11.5px] leading-relaxed text-text-faint">
              兼容 Chat Completions 的官方接口。保存后请添加账号并填写 API Key；模型列表通常需要手动添加模型标识。
            </p>
          )}
          {spec?.kind === 'codex' && (
            <p className="text-[11.5px] leading-relaxed text-text-faint">
              通过本机 codex CLI 调用。CLI 路径可填绝对路径或命令名；沙盒模式与默认模型会作为调用参数使用。
            </p>
          )}
          {spec?.kind === 'workbuddy' && (
            <p className="text-[11.5px] leading-relaxed text-text-faint">
              通过本机 codebuddy CLI 调用。先在本机完成 CLI 安装与官方登录，再在账号上点击「检查连接」。
            </p>
          )}
        </div>
      </div>
    </Modal>
  )
}
