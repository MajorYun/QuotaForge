import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { Modal } from '../ui/Modal'
import { ErrorState } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useAccounts, useTemplates } from '../../lib/queries'

export function TeamDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { toast } = useAppState()
  const { data: accounts = [] } = useAccounts()
  const { data: templates = [] } = useTemplates()
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [accountId, setAccountId] = useState<number | ''>('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setName('')
    setDescription('')
    const preferred = accounts.find((a) => a.is_mock) ?? accounts.find((a) => a.status === 'active') ?? accounts[0]
    setAccountId(preferred?.id ?? '')
    setSaving(false)
    setError(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const submit = async () => {
    setError(null)
    if (!name.trim()) {
      setError('请为团队填写名称')
      return
    }
    setSaving(true)
    try {
      const created = await api.createTeam({
        name: name.trim(),
        description: description.trim(),
        account_id: accountId || null,
        bindings: [],
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['teams'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      toast('success', 'AI 团队已创建', `${created.name} · ${created.roles.length} 个内置角色`)
      onClose()
      navigate(`/team?team=${created.id}`)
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
      title="新建 AI 团队"
      description="内置技术总监、美术总监、开发、测试、审计与发布六个角色；创建后可逐个调整模型、提示词与权限。"
      className="max-w-[520px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={saving}>
            {saving ? '正在创建…' : '创建团队'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法创建团队" message={error} />}
        <div>
          <label className="label" htmlFor="team-name">
            团队名称 <span className="text-danger">*</span>
          </label>
          <input id="team-name" className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：桌面端交付组" maxLength={120} autoFocus />
        </div>
        <div>
          <label className="label" htmlFor="team-desc">
            团队职责
          </label>
          <textarea id="team-desc" className="textarea" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="这个团队主要负责什么类型的交付？" />
        </div>
        <div>
          <label className="label" htmlFor="team-account">
            默认绑定账号
          </label>
          <select id="team-account" className="select" value={accountId} onChange={(e) => setAccountId(e.target.value ? Number(e.target.value) : '')}>
            <option value="">暂不绑定（角色保持未绑定，执行前需手动配置）</option>
            {accounts.map((acc) => (
              <option key={acc.id} value={acc.id}>
                {acc.label} · {acc.provider_name} · {acc.is_mock ? '模拟（不访问真实服务）' : acc.status}
              </option>
            ))}
          </select>
          <p className="hint">绑定后，后端会按角色能力为每个模板挑选同平台下最合适的可用模型。模拟账号适合离线验证完整流程。</p>
        </div>
        <div className="rounded-[6px] border border-border bg-bg px-3 py-2.5">
          <div className="eyebrow mb-2">将创建的模板</div>
          <div className="flex flex-wrap gap-1.5">
            {templates.map((tpl) => (
              <span key={tpl.template_key} className="badge bg-bg-elev2 text-text-muted">
                {tpl.name}
              </span>
            ))}
          </div>
        </div>
      </div>
    </Modal>
  )
}
