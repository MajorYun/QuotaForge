import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Modal } from '../ui/Modal'
import { ErrorState } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import type { Account, Provider, Role, RoleTemplate, Team } from '../../lib/types'
import { REASONING_LABEL } from '../../lib/status'

const TOOL_LABELS: Record<string, string> = {
  read_files: '读取文件',
  write_files: '写入文件',
  write_docs: '写入文档',
  write_assets: '写入美术资源',
  write_tests: '编写测试',
  run_tests: '运行测试',
  inspect_diff: '检查 Diff',
  propose_plan: '提出计划',
  review: '评审',
  report_findings: '报告问题',
  image_generation: '图像生成',
  changelog: '维护变更日志',
}

export const ALL_TOOLS = Object.keys(TOOL_LABELS)

export function RoleDialog({
  open,
  onClose,
  team,
  templates,
  providers,
  accounts,
  initialTemplateKey,
  onCreated,
}: {
  open: boolean
  onClose: () => void
  team: Team | null
  templates: RoleTemplate[]
  providers: Provider[]
  accounts: Account[]
  initialTemplateKey?: string | null
  onCreated?: (role: Role) => void
}) {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const defaultTemplate = templates.find((t) => t.template_key === (initialTemplateKey || 'custom')) ?? templates[0]

  const [templateKey, setTemplateKey] = useState('custom')
  const [name, setName] = useState('')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [systemPrompt, setSystemPrompt] = useState('')
  const [providerId, setProviderId] = useState<number | ''>('')
  const [accountId, setAccountId] = useState<number | ''>('')
  const [modelId, setModelId] = useState<number | ''>('')
  const [reasoning, setReasoning] = useState('medium')
  const [allowedTools, setAllowedTools] = useState<string[]>([])
  const [permissions, setPermissions] = useState<Record<string, boolean>>({ edit_files: false, run_commands: false, can_approve: false })
  const [budget, setBudget] = useState('')
  const [concurrency, setConcurrency] = useState('1')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open || !team) return
    const tpl = templates.find((t) => t.template_key === (initialTemplateKey || 'custom')) ?? defaultTemplate
    setError(null)
    setSaving(false)
    setTemplateKey(tpl?.template_key || 'custom')
    setName(tpl?.name || '自定义角色')
    setTitle(tpl?.title || 'Custom Role')
    setDescription(tpl?.description || '')
    setSystemPrompt(tpl?.system_prompt || '')
    setReasoning(tpl?.reasoning_level || 'medium')
    setAllowedTools(tpl?.allowed_tools || [])
    setPermissions({
      edit_files: !!tpl?.permissions?.edit_files,
      run_commands: !!tpl?.permissions?.run_commands,
      can_approve: !!tpl?.permissions?.can_approve,
    })
    setBudget(tpl?.budget_limit !== null && tpl?.budget_limit !== undefined ? String(tpl.budget_limit) : '')
    setConcurrency(String(tpl?.max_concurrency ?? 1))
    const inherited = team.roles.find((r) => r.bound)
    setProviderId(inherited?.provider_id ?? '')
    setAccountId(inherited?.account_id ?? '')
    setModelId(inherited?.model_id ?? '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialTemplateKey, team?.id])

  const applyTemplate = (key: string) => {
    setTemplateKey(key)
    const tpl = templates.find((t) => t.template_key === key)
    if (!tpl) return
    setName(tpl.template_key === 'custom' ? '自定义角色' : tpl.name)
    setTitle(tpl.title)
    setDescription(tpl.description)
    setSystemPrompt(tpl.system_prompt)
    setReasoning(tpl.reasoning_level)
    setAllowedTools(tpl.allowed_tools)
    setPermissions({
      edit_files: !!tpl.permissions?.edit_files,
      run_commands: !!tpl.permissions?.run_commands,
      can_approve: !!tpl.permissions?.can_approve,
    })
    setBudget(tpl.budget_limit !== null && tpl.budget_limit !== undefined ? String(tpl.budget_limit) : '')
    setConcurrency(String(tpl.max_concurrency ?? 1))
  }

  const providerAccounts = useMemo(() => accounts.filter((a) => a.provider_id === providerId), [accounts, providerId])
  const provider = providers.find((p) => p.id === providerId) ?? null
  const model = provider?.models.find((m) => m.id === modelId) ?? null

  const onProviderChange = (value: number | '') => {
    setProviderId(value)
    setAccountId('')
    setModelId('')
  }
  const onAccountChange = (value: number | '') => {
    setAccountId(value)
    const acc = accounts.find((a) => a.id === value)
    if (acc && acc.provider_id !== providerId) {
      setProviderId(acc.provider_id)
      const models = providers.find((p) => p.id === acc.provider_id)?.models ?? []
      setModelId(models.find((m) => m.available)?.id ?? '')
    }
  }

  const submit = async () => {
    if (!team) return
    setError(null)
    if (!name.trim()) return setError('角色名称不能为空')
    if (!systemPrompt.trim()) return setError('系统提示词不能为空；它会真实发送给执行模型')
    const bindingVals = [providerId, accountId, modelId]
    if (bindingVals.some((v) => v !== '') && bindingVals.some((v) => v === '')) {
      return setError('如需绑定执行资源，必须同时选择平台、账号和模型；或全部留空表示暂不绑定')
    }
    if (budget.trim() !== '' && (!Number.isFinite(Number(budget)) || Number(budget) < 0)) return setError('预算上限必须是非负数字或留空')
    setSaving(true)
    try {
      const payload: Record<string, unknown> = {
        name: name.trim(),
        template_key: templateKey,
        title: title.trim(),
        description: description.trim(),
        system_prompt: systemPrompt,
        provider_id: providerId || null,
        account_id: accountId || null,
        model_id: modelId || null,
        reasoning_level: reasoning,
        allowed_tools: allowedTools,
        permissions,
        budget_limit: budget.trim() === '' ? null : Number(budget),
        max_concurrency: Math.min(16, Math.max(1, Number(concurrency) || 1)),
      }
      const created = await api.createRole(team.id, payload)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['teams'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
      ])
      toast('success', '角色已创建', `${created.name} · v${created.version}`)
      onCreated?.(created)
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
      title={`新增角色${team ? ` · ${team.name}` : ''}`}
      description="从一个内置模板开始，或选择「自定义角色」。创建后仍可修改绑定、提示词、工具权限与预算。"
      className="max-w-[700px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={saving || !team}>
            {saving ? '创建中…' : '创建角色'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法创建角色" message={error} />}

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="role-tpl">起始模板</label>
            <select id="role-tpl" className="select" value={templateKey} onChange={(e) => applyTemplate(e.target.value)}>
              {templates.map((tpl) => (
                <option key={tpl.template_key} value={tpl.template_key}>
                  {tpl.name} · {tpl.title}
                </option>
              ))}
              <option value="custom">自定义角色（空白提示词）</option>
            </select>
          </div>
          <div>
            <label className="label" htmlFor="role-name">角色名称 <span className="text-danger">*</span></label>
            <input id="role-name" className="input" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="role-title">职责标题</label>
            <input id="role-title" className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例如：Frontend Developer" />
          </div>
          <div>
            <label className="label" htmlFor="role-reasoning">推理等级</label>
            <select id="role-reasoning" className="select" value={reasoning} onChange={(e) => setReasoning(e.target.value)}>
              {Array.from(new Set(['low', 'medium', 'high', ...(model?.reasoning_levels || [])])).map((level) => (
                <option key={level} value={level}>
                  {REASONING_LABEL[level] || level}（{level}）
                </option>
              ))}
            </select>
          </div>
        </div>

        <div>
          <label className="label" htmlFor="role-desc">职责说明</label>
          <textarea id="role-desc" className="textarea" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>

        <div>
          <label className="label" htmlFor="role-prompt">系统提示词 <span className="text-danger">*</span></label>
          <textarea id="role-prompt" className="textarea mono text-[11.5px] leading-relaxed" rows={7} value={systemPrompt} onChange={(e) => setSystemPrompt(e.target.value)} placeholder="描述角色职责、约束与输出格式…" />
          <div className="hint flex justify-between">
            <span>会真实发送给执行模型，请只写可执行、可验证的要求。</span>
            <span className="mono">{systemPrompt.length} 字</span>
          </div>
        </div>

        <div className="rounded-[6px] border border-border bg-bg p-3">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[12px] font-medium text-text">执行资源绑定</span>
            <span className="text-[11px] text-text-faint">全部留空表示暂不绑定</span>
          </div>
          <div className="grid grid-cols-3 gap-2.5">
            <div>
              <label className="label" htmlFor="role-provider">平台</label>
              <select id="role-provider" className="select" value={providerId} onChange={(e) => onProviderChange(e.target.value ? Number(e.target.value) : '')}>
                <option value="">未绑定</option>
                {providers.map((p) => (
                  <option key={p.id} value={p.id}>{p.display_name}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="role-account">账号</label>
              <select id="role-account" className="select" value={accountId} onChange={(e) => onAccountChange(e.target.value ? Number(e.target.value) : '')} disabled={!providerId}>
                <option value="">{providerId ? '选择账号…' : '先选平台'}</option>
                {providerAccounts.map((a) => (
                  <option key={a.id} value={a.id}>{a.label}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="role-model">模型</label>
              <select id="role-model" className="select" value={modelId} onChange={(e) => setModelId(e.target.value ? Number(e.target.value) : '')} disabled={!providerId}>
                <option value="">{providerId ? '选择模型…' : '先选平台'}</option>
                {(provider?.models || []).map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.model_key}{m.available ? '' : '（不可用）'}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {provider && provider.models.length === 0 && <p className="hint text-warn">该平台还没有模型记录。请先到「平台与账号」刷新模型或手动添加模型。</p>}
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="role-budget">预算上限（credits）</label>
            <input id="role-budget" className="input" type="number" min={0} step="0.5" value={budget} onChange={(e) => setBudget(e.target.value)} placeholder="留空表示不限制" />
          </div>
          <div>
            <label className="label" htmlFor="role-concurrency">最大并发任务</label>
            <input id="role-concurrency" className="input" type="number" min={1} max={16} step={1} value={concurrency} onChange={(e) => setConcurrency(e.target.value)} />
          </div>
        </div>

        <div>
          <div className="label mb-1.5">工具权限</div>
          <div className="grid grid-cols-3 gap-1.5">
            {ALL_TOOLS.map((tool) => (
              <label key={tool} className="flex cursor-pointer items-center gap-1.5 text-[11.5px] text-text-muted">
                <input
                  type="checkbox"
                  className="checkbox"
                  checked={allowedTools.includes(tool)}
                  onChange={(e) => setAllowedTools((prev) => (e.target.checked ? [...prev, tool] : prev.filter((t) => t !== tool)))}
                />
                <span>{TOOL_LABELS[tool]}</span>
                <span className="mono text-[10px] text-text-faint">{tool}</span>
              </label>
            ))}
          </div>
        </div>
      </div>
    </Modal>
  )
}
