import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Modal } from '../ui/Modal'
import { ErrorState, Spinner } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import type { Plan, Project, Team } from '../../lib/types'

export function PlanDialog({
  open,
  onClose,
  project,
  team,
  onGenerated,
}: {
  open: boolean
  onClose: () => void
  project: Project | null
  team: Team | null
  onGenerated?: (plan: Plan) => void
}) {
  const { toast, setSelectedProjectId } = useAppState()
  const queryClient = useQueryClient()
  const [requirement, setRequirement] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setRequirement('')
    setError(null)
    setSubmitting(false)
  }, [open, project?.id])

  if (!project) return null

  const submit = async () => {
    setError(null)
    if (requirement.trim().length < 2) {
      setError('请用至少一句话描述要交付的目标')
      return
    }
    if (!project.team_id) {
      setError('项目尚未关联团队。请先在「项目设置」里选择团队。')
      return
    }
    setSubmitting(true)
    try {
      const plan = await api.generatePlan(project.id, { requirement: requirement.trim(), team_id: project.team_id })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['plans', project.id] }),
        queryClient.invalidateQueries({ queryKey: ['project-tasks', project.id] }),
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['project', project.id] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      setSelectedProjectId(project.id)
      toast(
        'success',
        '任务计划已生成，等待你确认',
        `${plan.tasks.length} 个任务 · ${plan.planner === 'llm' ? '由架构师模型拆解' : '规则规划器拆解'}；确认前不会执行。`,
      )
      onGenerated?.(plan)
      onClose()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={submitting ? () => undefined : onClose}
      title={`为目标生成任务计划 · ${project.name}`}
      description="架构师会结合团队角色拆解任务、依赖、允许路径与验收标准。生成的计划是草稿，确认前不会创建任何工作区或执行任务。"
      className="max-w-[620px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={submitting}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={submitting || !team}>
            {submitting ? (
              <>
                <Spinner size={13} />
                正在拆解任务…
              </>
            ) : (
              '生成计划草稿'
            )}
          </button>
        </>
      }
    >
      <div className="space-y-3">
        {error && <ErrorState compact title="生成计划失败" message={error} />}
        {!team ? (
          <div className="rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft px-3 py-2.5 text-[12px] leading-relaxed text-warn">
            项目「{project.name}」还没有关联团队。请先在项目设置的「基本设置」里选择团队，再回来生成计划。
          </div>
        ) : (
          <div className="flex items-center justify-between rounded-[6px] border border-border bg-bg px-3 py-2 text-[12px]">
            <span className="text-text-muted">执行团队</span>
            <span className="text-text">
              {team.name} · {team.roles.length} 个角色
            </span>
          </div>
        )}
        <div>
          <label className="label" htmlFor="plan-requirement">
            交付目标 <span className="text-danger">*</span>
          </label>
          <textarea
            id="plan-requirement"
            className="textarea"
            rows={7}
            value={requirement}
            onChange={(e) => setRequirement(e.target.value)}
            placeholder={
              '例如：为 QuotaForge 桌面端实现一个可用的任务筛选与依赖视图。\n要求：\n1. 支持按项目、角色、状态筛选；\n2. 提供列表、看板与依赖图；\n3. 保持深色与浅色主题一致。'
            }
            maxLength={8000}
            disabled={submitting}
            autoFocus
          />
          <div className="hint flex justify-between">
            <span>越具体的目标，拆分出的任务越可执行。最多 8000 字。</span>
            <span className="mono">{requirement.length} / 8000</span>
          </div>
        </div>
        {submitting && (
          <div className="rounded-[6px] border border-border bg-bg px-3 py-2.5 text-[12px] leading-relaxed text-text-muted">
            正在调用规划器。如果技术总监绑定了兼容 API 的模型，会先尝试 LLM 规划（最长约 3 分钟）；失败时会自动回退到规则规划。请不要关闭窗口。
          </div>
        )}
      </div>
    </Modal>
  )
}
