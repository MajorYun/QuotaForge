import { useState } from 'react'
import clsx from 'clsx'
import type { Expert, ExpertCategory } from '../../lib/types'

export interface ExpertFormValues {
  name: string
  title: string
  description: string
  category: string
  allowed_tools: string[]
  paths: string
  edit_files: boolean
  run_commands: boolean
  network_read: boolean
  reasoning_level: string
  budget_limit: number | null
  max_concurrency: number
}

export function expertToForm(expert: Expert): ExpertFormValues {
  return {
    name: expert.name,
    title: expert.title,
    description: expert.description,
    category: expert.categories[0] ?? 'product',
    paths: Array.isArray(expert.permissions.allowed_paths) ? expert.permissions.allowed_paths.join('\n') : '',
    edit_files: expert.permissions.edit_files === true,
    run_commands: expert.permissions.run_commands === true,
    network_read: expert.permissions['network.read'] === true,
    allowed_tools: [...(expert.allowed_tools || [])],
    reasoning_level: expert.reasoning_level || 'medium',
    budget_limit: expert.budget_limit,
    max_concurrency: expert.max_concurrency || 1,
  }
}

export function emptyExpertForm(category = 'product'): ExpertFormValues {
  return {
    name: '',
    title: '',
    description: '',
    category,
    allowed_tools: ['read_files'],
    paths: '',
    edit_files: false,
    run_commands: false,
    network_read: false,
    reasoning_level: 'medium',
    budget_limit: null,
    max_concurrency: 1,
  }
}

export function expertPermissions(form: ExpertFormValues) {
  return {
    allowed_paths: form.paths.split('\n').map((p) => p.trim()).filter(Boolean),
    edit_files: form.edit_files,
    run_commands: form.run_commands,
    'network.read': form.network_read,
  }
}

export function ExpertForm({
  values,
  onChange,
  categories,
  toolKeys,
  disabled = false,
  showPromptNote = false,
}: {
  values: ExpertFormValues
  onChange: (next: ExpertFormValues) => void
  categories: ExpertCategory[]
  toolKeys: Array<{ key: string; label: string; description: string }>
  disabled?: boolean
  showPromptNote?: boolean
}) {
  const [customTool, setCustomTool] = useState('')
  // A required name is invalid as soon as it is empty, so the error is visible without waiting for blur.
  const nameError = values.name.trim() ? '' : '请填写专家名称'

  const set = <K extends keyof ExpertFormValues>(key: K, value: ExpertFormValues[K]) => onChange({ ...values, [key]: value })

  const toggleTool = (key: string) => {
    const current = values.allowed_tools
    set('allowed_tools', current.includes(key) ? current.filter((t) => t !== key) : [...current, key])
  }

  const addCustomTool = () => {
    const t = customTool.trim()
    if (!t || values.allowed_tools.includes(t)) {
      setCustomTool('')
      return
    }
    set('allowed_tools', [...values.allowed_tools, t])
    setCustomTool('')
  }

  const knownKeys = new Set(toolKeys.map((t) => t.key))
  // Custom entries (including `mcp:` / `skill:` references typed in the input below) must stay
  // visible and removable; hiding them made "添加" look like a no-op.
  const extraTools = values.allowed_tools.filter((t) => !knownKeys.has(t))

  return (
    <div className="space-y-3">
      <div>
        <label className="label" htmlFor="expert-name">
          名称 <span className="text-danger">*</span>
        </label>
        <input
          id="expert-name"
          className={clsx('input', nameError && 'border-danger')}
          value={values.name}
          disabled={disabled}
          onChange={(e) => set('name', e.target.value)}
          placeholder="例如：数据库专家"
          aria-invalid={!!nameError}
          aria-describedby={nameError ? 'expert-name-error' : undefined}
        />
        {nameError && (
          <div id="expert-name-error" role="alert" className="mt-1 text-[11.5px] text-danger">
            {nameError}
          </div>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label className="label" htmlFor="expert-title">
            头衔 / 职责标签
          </label>
          <input
            id="expert-title"
            className="input"
            value={values.title}
            disabled={disabled}
            onChange={(e) => set('title', e.target.value)}
            placeholder="例如：Database Engineer"
          />
        </div>
        <div>
          <label className="label" htmlFor="expert-category">
            领域分类
          </label>
          <select
            id="expert-category"
            className="select"
            value={values.category}
            disabled={disabled}
            onChange={(e) => set('category', e.target.value)}
          >
            {categories.map((c) => (
              <option key={c.key} value={c.key}>
                {c.label}
                {c.has_template ? '' : '（无内置模板）'}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div>
        <label className="label" htmlFor="expert-desc">
          职责说明
        </label>
        <textarea
          id="expert-desc"
          className="textarea"
          rows={2}
          value={values.description}
          disabled={disabled}
          onChange={(e) => set('description', e.target.value)}
          placeholder="这个专家负责什么、在什么阶段产出什么"
        />
      </div>

      <div>
        <label className="label" htmlFor="expert-paths">工作范围（每行一个相对路径，留空沿用任务范围）</label>
        <textarea id="expert-paths" className="textarea" rows={2} placeholder="src/" value={values.paths}
          disabled={disabled} onChange={(e) => set('paths', e.target.value)} />
        <div className="my-2 flex flex-wrap gap-3 text-xs">
          {([['edit_files', '修改文件'], ['run_commands', '执行验证命令'], ['network_read', '网络读取']] as const).map(([key, label]) => (
            <label key={key}><input type="checkbox" checked={values[key]} disabled={disabled}
              onChange={(e) => set(key, e.target.checked)} /> {label}</label>
          ))}
        </div>
        <p className="hint">还需勾选对应工具。例如 connector:github.repo.get。MCP 与连接器还需在安全中心批准对应工具的 tool.run 操作。</p>
        <span className="label mb-1.5">工具权限</span>
        <div className="grid gap-1.5 sm:grid-cols-2">
          {toolKeys.map((t) => {
            const checked = values.allowed_tools.includes(t.key)
            return (
              <label
                key={t.key}
                className={clsx(
                  'flex cursor-pointer items-start gap-2 rounded-[6px] border px-2.5 py-1.5 text-[12px] transition-colors',
                  checked
                    ? 'border-[color-mix(in_srgb,var(--accent)_45%,transparent)] bg-accent-soft'
                    : 'border-border bg-bg hover:border-border-strong',
                  disabled && 'cursor-not-allowed opacity-60',
                )}
                title={t.description}
              >
                <input
                  type="checkbox"
                  className="checkbox mt-0.5"
                  checked={checked}
                  disabled={disabled}
                  onChange={() => toggleTool(t.key)}
                />
                <span className="min-w-0">
                  <span className="block font-medium text-text">{t.label}</span>
                  <span className="mono block truncate text-[10.5px] text-text-faint">{t.key}</span>
                </span>
              </label>
            )
          })}
        </div>
        {extraTools.length > 0 && (
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-text-faint">来自角色模板 / 现有的工具：</span>
            {extraTools.map((t) => (
              <button
                key={t}
                type="button"
                className="badge badge-accent cursor-pointer"
                disabled={disabled}
                onClick={() => toggleTool(t)}
                title="点击移除"
              >
                {t} ✕
              </button>
            ))}
          </div>
        )}
        <div className="mt-1.5 flex items-center gap-1.5">
          <input
            className="input h-7 max-w-[220px] text-[12px]"
            value={customTool}
            disabled={disabled}
            onChange={(e) => setCustomTool(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                addCustomTool()
              }
            }}
            placeholder="自定义工具名，如 mcp:server:tool*"
            aria-label="自定义工具名"
          />
          <button type="button" className="btn btn-sm" disabled={disabled || !customTool.trim()} onClick={addCustomTool}>
            添加
          </button>
        </div>
        <p className="hint">工具权限由后端在任务执行时强制校验；前端只提交角色配置，不会绕过白名单。</p>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label className="label" htmlFor="expert-reasoning">
            推理强度
          </label>
          <select
            id="expert-reasoning"
            className="select"
            value={values.reasoning_level}
            disabled={disabled}
            onChange={(e) => set('reasoning_level', e.target.value)}
          >
            {['low', 'medium', 'high', 'minimal'].map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="expert-budget">
            预算上限
          </label>
          <input
            id="expert-budget"
            type="number"
            min={0}
            step={0.01}
            className="input"
            value={values.budget_limit ?? ''}
            disabled={disabled}
            onChange={(e) => set('budget_limit', e.target.value === '' ? null : Number(e.target.value))}
            placeholder="不限制"
          />
        </div>
        <div>
          <label className="label" htmlFor="expert-concurrency">
            最大并发
          </label>
          <input
            id="expert-concurrency"
            type="number"
            min={1}
            max={16}
            className="input"
            value={values.max_concurrency}
            disabled={disabled}
            onChange={(e) => set('max_concurrency', Math.min(16, Math.max(1, Number(e.target.value) || 1)))}
          />
        </div>
      </div>

      {showPromptNote && (
        <div className="rounded-[6px] border border-dashed border-border px-3 py-2 text-[11.5px] leading-relaxed text-text-faint">
          系统提示词在「提示词」标签页使用 Monaco 编辑，保存时会写入角色版本快照并 +1 版本号。
        </div>
      )}
    </div>
  )
}
