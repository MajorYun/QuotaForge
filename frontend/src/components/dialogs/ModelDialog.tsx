import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Modal } from '../ui/Modal'
import { ErrorState } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import type { Provider } from '../../lib/types'

export function ModelDialog({ open, onClose, provider }: { open: boolean; onClose: () => void; provider: Provider | null }) {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const [modelKey, setModelKey] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [contextWindow, setContextWindow] = useState('')
  const [capabilities, setCapabilities] = useState('chat')
  const [reasoning, setReasoning] = useState('low, medium, high')
  const [supportsTools, setSupportsTools] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setModelKey('')
    setDisplayName('')
    setContextWindow('')
    setCapabilities('chat')
    setReasoning('low, medium, high')
    setSupportsTools(true)
    setSaving(false)
    setError(null)
  }, [open, provider?.id])

  if (!provider) return null

  const submit = async () => {
    setError(null)
    if (!modelKey.trim()) return setError('请填写模型标识（model_key）')
    if (contextWindow.trim() !== '' && (!Number.isInteger(Number(contextWindow)) || Number(contextWindow) <= 0)) return setError('上下文窗口必须是正整数，或留空')
    setSaving(true)
    try {
      const created = await api.addModel(provider.id, {
        model_key: modelKey.trim(),
        display_name: displayName.trim() || modelKey.trim(),
        context_window: contextWindow.trim() === '' ? null : Number(contextWindow),
        reasoning_levels: reasoning.split(',').map((s) => s.trim()).filter(Boolean),
        supports_tools: supportsTools,
        capabilities: capabilities.split(',').map((s) => s.trim()).filter(Boolean),
        available: true,
      })
      await queryClient.invalidateQueries({ queryKey: ['providers'] })
      toast('success', '模型已添加', `${provider.display_name} · ${created.model_key}`)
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
      title={`手动添加模型 · ${provider.display_name}`}
      description="平台不支持自动发现模型，或模型尚未出现在发现结果中时，可手动登记模型标识与能力。"
      className="max-w-[520px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>取消</button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={saving}>{saving ? '添加中…' : '添加模型'}</button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法添加模型" message={error} />}
        <div>
          <label className="label" htmlFor="model-key">模型标识（model_key） <span className="text-danger">*</span></label>
          <input id="model-key" className="input mono text-[12px]" value={modelKey} onChange={(e) => setModelKey(e.target.value)} placeholder="例如：gpt-5-codex 或 claude-sonnet-4" spellCheck={false} autoFocus />
          <p className="hint">必须与平台实际接受的模型标识完全一致；同一平台下不可重复。</p>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="model-name">显示名称</label>
            <input id="model-name" className="input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="留空使用模型标识" />
          </div>
          <div>
            <label className="label" htmlFor="model-ctx">上下文窗口（tokens）</label>
            <input id="model-ctx" className="input" type="number" min={1} step={1} value={contextWindow} onChange={(e) => setContextWindow(e.target.value)} placeholder="可选" />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="model-caps">能力标签（逗号分隔）</label>
            <input id="model-caps" className="input mono text-[12px]" value={capabilities} onChange={(e) => setCapabilities(e.target.value)} placeholder="chat, code, tools" />
          </div>
          <div>
            <label className="label" htmlFor="model-reasoning">推理等级（逗号分隔）</label>
            <input id="model-reasoning" className="input mono text-[12px]" value={reasoning} onChange={(e) => setReasoning(e.target.value)} placeholder="low, medium, high" />
          </div>
        </div>
        <label className="flex cursor-pointer items-center gap-2 text-[12px] text-text-muted">
          <input type="checkbox" className="checkbox" checked={supportsTools} onChange={(e) => setSupportsTools(e.target.checked)} />
          支持工具调用（supports_tools）
        </label>
      </div>
    </Modal>
  )
}
