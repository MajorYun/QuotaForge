import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Modal } from '../ui/Modal'
import { ErrorState, InlineLoading } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import type { Role, Task } from '../../lib/types'

function linesToList(text: string): string[] {
  return text
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function linesOnly(text: string): string[] {
  return text
    .split('\n')
    .map((s) => s.trim())
    .filter(Boolean)
}

const DEFAULT_PATHS: Record<string, string> = {
  architect: 'docs/',
  art_director: 'assets/',
  developer: 'src/',
  qa: 'tests/',
  reviewer: 'docs/',
  release_engineer: 'docs/',
  custom: 'docs/',
}

const DEFAULT_DELIVERABLES: Record<string, string> = {
  architect: 'docs/architecture.md',
  art_director: 'assets/',
  developer: 'src/',
  qa: 'tests/',
  reviewer: 'docs/review.md',
  release_engineer: 'docs/release.md',
  custom: 'docs/',
}

export function TaskEditDialog({
  open,
  onClose,
  projectId,
  task,
  roles,
  allTasks,
  onSaved,
  initial,
}: {
  open: boolean
  onClose: () => void
  projectId: number | null
  task?: Task | null
  roles: Role[]
  allTasks: Task[]
  onSaved?: (task: Task) => void
  initial?: { title?: string; description?: string; roleId?: number | null; dependsOn?: number[] } | null
}) {
  const queryClient = useQueryClient()
  const { toast, setSelectedTaskId } = useAppState()
  const isEdit = !!task
  const defaultRole = roles.find((r) => r.template_key === 'developer') ?? roles[0]

  const [title, setTitle] = useState('')
  const [goal, setGoal] = useState('')
  const [description, setDescription] = useState('')
  const [roleId, setRoleId] = useState<number | ''>('')
  const [acceptance, setAcceptance] = useState('')
  const [paths, setPaths] = useState('')
  const [deliverables, setDeliverables] = useState('')
  const [verify, setVerify] = useState('')
  const [dependsOn, setDependsOn] = useState<number[]>([])
  const [budget, setBudget] = useState('')
  const [maxRetries, setMaxRetries] = useState('1')
  const [priority, setPriority] = useState('0')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setError(null)
    if (task) {
      setTitle(task.title)
      setGoal(task.goal)
      setDescription(task.description)
      setRoleId(task.role_id ?? '')
      setAcceptance((task.acceptance_criteria || []).join('\n'))
      setPaths((task.allowed_paths || []).join('\n'))
      setDeliverables((task.deliverables || []).join('\n'))
      setVerify((task.verify_commands || []).join('\n'))
      setDependsOn(task.depends_on || [])
      setBudget(task.budget_limit === null || task.budget_limit === undefined ? '' : String(task.budget_limit))
      setMaxRetries(String(task.max_retries))
      setPriority(String(task.priority))
    } else {
      const role = defaultRole
      const key = role?.template_key || 'developer'
      setTitle(initial?.title || '')
      setGoal('')
      setDescription(initial?.description || '')
      setRoleId(initial?.roleId ?? role?.id ?? '')
      setAcceptance('')
      setPaths(DEFAULT_PATHS[key] || 'src/')
      setDeliverables(DEFAULT_DELIVERABLES[key] || 'src/')
      setVerify('')
      setDependsOn(initial?.dependsOn || [])
      setBudget('')
      setMaxRetries('1')
      setPriority('0')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, task?.id, projectId])

  const dependencyCandidates = useMemo(
    () => allTasks.filter((t) => t.id !== task?.id).sort((a, b) => a.id - b.id),
    [allTasks, task?.id],
  )

  const onRoleChange = (nextId: number | '') => {
    setRoleId(nextId)
    if (!isEdit) {
      const role = roles.find((r) => r.id === nextId)
      const key = role?.template_key || 'custom'
      if (!paths.trim()) setPaths(DEFAULT_PATHS[key] || 'docs/')
      if (!deliverables.trim()) setDeliverables(DEFAULT_DELIVERABLES[key] || 'docs/')
    }
  }

  const submit = async () => {
    setError(null)
    if (!projectId) {
      setError('请先选择一个本地项目')
      return
    }
    if (!title.trim()) {
      setError('任务标题不能为空')
      return
    }
    if (!roleId) {
      setError('必须为该任务指定执行角色')
      return
    }
    const allowedPaths = linesToList(paths)
    if (allowedPaths.length === 0) {
      setError('必须指定至少一个允许修改的路径（允许路径），例如 src/ 或 docs/')
      return
    }
    const payload: Record<string, unknown> = {
      title: title.trim(),
      goal: goal.trim() || title.trim(),
      description: description.trim(),
      acceptance_criteria: linesOnly(acceptance),
      allowed_paths: allowedPaths,
      deliverables: linesOnly(deliverables),
      verify_commands: linesOnly(verify),
      depends_on: dependsOn,
      budget_limit: budget.trim() === '' ? null : Number(budget),
      max_retries: Math.min(5, Math.max(0, Number(maxRetries) || 0)),
      priority: Math.round(Number(priority) || 0),
    }
    if (budget.trim() !== '' && (!Number.isFinite(Number(budget)) || Number(budget) < 0)) {
      setError('预算上限必须是非负数字，或留空表示不限制')
      return
    }
    setSaving(true)
    try {
      let saved: Task
      if (task) {
        saved = await api.updateTask(task.id, { ...payload, role_id: roleId })
      } else {
        saved = await api.createProjectTask(projectId, { ...payload, role_id: roleId })
      }
      void queryClient.invalidateQueries({ queryKey: ['tasks'] })
      void queryClient.invalidateQueries({ queryKey: ['project-tasks', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['task', saved.id] })
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      toast('success', task ? '任务定义已更新' : '任务已创建并进入调度队列', task ? `#${task.id} ${saved.title}` : `T-${saved.id} ${saved.title}`)
      if (!task) setSelectedTaskId(saved.id)
      onSaved?.(saved)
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
      title={isEdit ? `编辑任务定义 · T-${task?.id}` : '新建任务'}
      description={
        isEdit
          ? '修改仅会写入任务定义并重新排队，不会清除已有的返工反馈或工作区。'
          : '任务创建后直接进入待执行队列，由调度器按依赖、并发与路径冲突规则执行。'
      }
      className="max-w-[680px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={submit} disabled={saving}>
            {saving ? '保存中…' : isEdit ? '保存任务定义' : '创建任务'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法保存任务" message={error} />}
        {roles.length === 0 && (
          <div className="rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft px-3 py-2 text-[12px] text-warn">
            当前项目尚未关联团队或团队没有角色，请先到「AI 团队」创建角色。
          </div>
        )}

        <div>
          <label className="label" htmlFor="task-title">
            标题 <span className="text-danger">*</span>
          </label>
          <input
            id="task-title"
            className="input"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="例如：实现登录接口的速率限制"
            maxLength={240}
            autoFocus
          />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="task-role">
              执行角色 <span className="text-danger">*</span>
            </label>
            <select id="task-role" className="select" value={roleId} onChange={(e) => onRoleChange(e.target.value ? Number(e.target.value) : '')}>
              <option value="">选择团队角色…</option>
              {roles.map((role) => (
                <option key={role.id} value={role.id}>
                  {role.name} · {role.title || role.template_key}
                  {role.bound ? '' : '（未绑定模型）'}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="task-priority">
              优先级（数字越大越先调度）
            </label>
            <input id="task-priority" className="input" type="number" min={-10} max={10} step={1} value={priority} onChange={(e) => setPriority(e.target.value)} />
          </div>
        </div>

        <div>
          <label className="label" htmlFor="task-goal">
            目标
          </label>
          <input id="task-goal" className="input" value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="一句话说明完成标准；留空则使用标题" />
        </div>

        <div>
          <label className="label" htmlFor="task-desc">
            描述与约束
          </label>
          <textarea id="task-desc" className="textarea" rows={3} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="补充上下文、边界条件与不要做的事…" />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="task-paths">
              允许修改的路径 <span className="text-danger">*</span>
            </label>
            <textarea
              id="task-paths"
              className="textarea mono text-[12px]"
              rows={3}
              value={paths}
              onChange={(e) => setPaths(e.target.value)}
              placeholder={'src/\ntests/'}
            />
            <p className="hint">每行一个相对路径或目录；超出范围的改动会被自动回退。</p>
          </div>
          <div>
            <label className="label" htmlFor="task-deliverables">
              交付物
            </label>
            <textarea
              id="task-deliverables"
              className="textarea mono text-[12px]"
              rows={3}
              value={deliverables}
              onChange={(e) => setDeliverables(e.target.value)}
              placeholder={'src/feature.py\ndocs/notes.md'}
            />
            <p className="hint">目录以 / 结尾；留空时按角色默认交付物检查。</p>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="task-acceptance">
              验收标准
            </label>
            <textarea id="task-acceptance" className="textarea" rows={3} value={acceptance} onChange={(e) => setAcceptance(e.target.value)} placeholder={'登录失败 5 次后返回 429\n所有新增函数有类型标注'} />
          </div>
          <div>
            <label className="label" htmlFor="task-verify">
              验证命令
            </label>
            <textarea
              id="task-verify"
              className="textarea mono text-[12px]"
              rows={3}
              value={verify}
              onChange={(e) => setVerify(e.target.value)}
              placeholder={'python -m pytest tests/'}
            />
            <p className="hint">仅允许后端白名单中的命令；每行一条。</p>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="task-budget">
              预算上限
            </label>
            <input id="task-budget" className="input" type="number" min={0} step="0.01" value={budget} onChange={(e) => setBudget(e.target.value)} placeholder="留空表示不限制" />
          </div>
          <div>
            <label className="label" htmlFor="task-retries">
              最大重试次数
            </label>
            <input id="task-retries" className="input" type="number" min={0} max={5} step={1} value={maxRetries} onChange={(e) => setMaxRetries(e.target.value)} />
          </div>
        </div>

        <div>
          <div className="label mb-1.5">前置任务（依赖）</div>
          {dependencyCandidates.length === 0 ? (
            <p className="text-[12px] text-text-faint">项目中没有其他任务可作为前置任务。</p>
          ) : (
            <div className="scroll-area max-h-[132px] rounded-[6px] border border-border bg-bg p-1.5">
              {dependencyCandidates.map((dep) => {
                const checked = dependsOn.includes(dep.id)
                return (
                  <label
                    key={dep.id}
                    className={clsx(
                      'flex cursor-pointer items-center gap-2 rounded-[4px] px-2 py-1.5 text-[12px] transition-colors',
                      checked ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover',
                    )}
                  >
                    <input
                      type="checkbox"
                      className="checkbox"
                      checked={checked}
                      onChange={(e) => setDependsOn((prev) => (e.target.checked ? [...prev, dep.id] : prev.filter((id) => id !== dep.id)))}
                    />
                    <span className="mono shrink-0 text-[11px] text-text-faint">T-{dep.id}</span>
                    <span className="min-w-0 flex-1 truncate">{dep.title}</span>
                    <span className="shrink-0 text-[11px] text-text-faint">{dep.status}</span>
                  </label>
                )
              })}
            </div>
          )}
          <p className="hint">前置任务在「已完成」或「待审批」时才视为满足；循环依赖会被后端拒绝。</p>
        </div>

        {saving && <InlineLoading label="正在写入本地任务库…" />}
      </div>
    </Modal>
  )
}
