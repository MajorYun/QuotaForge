import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Save, UsersRound } from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useExperts, useProjects, useSkillScope } from '../../lib/queries'
import { StateBadge } from './common'

/**
 * Editable enable scope for one skill (``GET/PUT /api/skills/{key}/scope``).
 * Selecting experts syncs ``skill:<key>`` into their role ``allowed_tools`` on the backend;
 * project ids are stored as the declared project scope.
 */
export function SkillScope({ skillKey }: { skillKey: string }) {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const scopeQuery = useSkillScope(skillKey)
  const expertsQuery = useExperts({})
  const projectsQuery = useProjects()
  const scope = scopeQuery.data

  const experts = useMemo(() => (expertsQuery.data?.experts ?? []).filter((e) => e.role_id !== null), [expertsQuery.data])
  const projects = projectsQuery.data ?? []

  const [expertIds, setExpertIds] = useState<number[]>([])
  const [projectIds, setProjectIds] = useState<number[]>([])
  const [initialized, setInitialized] = useState(false)

  useEffect(() => {
    setInitialized(false)
  }, [skillKey])

  useEffect(() => {
    if (!scope || initialized) return
    setExpertIds(scope.expert_ids ?? scope.effective_expert_ids ?? [])
    setProjectIds(scope.project_ids ?? [])
    setInitialized(true)
  }, [scope, initialized])

  const dirty =
    initialized &&
    scope !== undefined &&
    (expertIds.slice().sort().join(',') !== (scope.expert_ids ?? []).slice().sort().join(',') ||
      projectIds.slice().sort().join(',') !== (scope.project_ids ?? []).slice().sort().join(','))

  const mutation = useMutation({
    mutationFn: () => api.setSkillScope(skillKey, { expert_ids: expertIds, project_ids: projectIds }),
    onSuccess: (data) => {
      toast('success', '启用范围已保存', `专家 ${data.effective_expert_ids.length} 个 · 项目 ${data.project_ids.length} 个`)
      void queryClient.invalidateQueries({ queryKey: ['skill-scope', skillKey] })
      void queryClient.invalidateQueries({ queryKey: ['experts'] })
      void queryClient.invalidateQueries({ queryKey: ['teams'] })
    },
    onError: (err) => toast('error', '保存启用范围失败', errorMessage(err)),
  })

  const toggle = (list: number[], id: number) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id])

  return (
    <section className="rounded-[8px] border border-border bg-bg-elev p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[12px] font-medium text-text">启用范围（按专家 / 项目）</span>
        <StateBadge tone="success">可编辑 · PUT /api/skills/{'{key}'}/scope</StateBadge>
        {scopeQuery.isFetching && <span className="text-[11px] text-text-faint">读取中…</span>}
        <span className="ml-auto text-[11px] text-text-faint">当前生效专家 {scope?.effective_expert_ids.length ?? 0} 个</span>
      </div>

      {scopeQuery.isLoading ? (
        <div className="mt-2 text-[12px] text-text-muted">正在读取启用范围…</div>
      ) : scopeQuery.isError ? (
        <div className="mt-2 text-[12px] text-danger">读取启用范围失败：{errorMessage(scopeQuery.error)}</div>
      ) : (
        <div className="mt-2.5 space-y-3">
          <div>
            <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-text-faint">
              <UsersRound size={11} />
              专家（角色）
            </div>
            {experts.length === 0 ? (
              <div className="text-[11.5px] text-text-muted">尚无可用专家（需要 AI 团队中的角色或自定义专家）。</div>
            ) : (
              <div className="grid gap-1.5 sm:grid-cols-2">
                {experts.map((e) => {
                  const id = e.role_id as number
                  const checked = expertIds.includes(id)
                  return (
                    <label
                      key={e.id}
                      className={clsx(
                        'flex cursor-pointer items-start gap-2 rounded-[6px] border px-2.5 py-1.5 text-[12px] transition-colors',
                        checked
                          ? 'border-[color-mix(in_srgb,var(--accent)_45%,transparent)] bg-accent-soft'
                          : 'border-border bg-bg hover:border-border-strong',
                      )}
                    >
                      <input
                        type="checkbox"
                        className="checkbox mt-0.5"
                        checked={checked}
                        disabled={mutation.isPending}
                        onChange={() => setExpertIds((prev) => toggle(prev, id))}
                      />
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-text">{e.name}</span>
                        <span className="block truncate text-[10.5px] text-text-faint">
                          {e.title || e.category_labels.join(' / ') || '—'}
                          {e.team_name ? ` · ${e.team_name}` : ''}
                        </span>
                      </span>
                    </label>
                  )
                })}
              </div>
            )}
          </div>

          <div>
            <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-text-faint">项目</div>
            {projects.length === 0 ? (
              <div className="text-[11.5px] text-text-muted">尚无项目；项目级范围会在登记项目后可配置。</div>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {projects.map((p) => {
                  const checked = projectIds.includes(p.id)
                  return (
                    <label
                      key={p.id}
                      className={clsx(
                        'flex cursor-pointer items-center gap-1.5 rounded-[5px] border px-2 py-1 text-[11.5px] transition-colors',
                        checked
                          ? 'border-accent bg-accent-soft text-text'
                          : 'border-border text-text-muted hover:border-border-strong hover:text-text',
                      )}
                    >
                      <input
                        type="checkbox"
                        className="checkbox"
                        checked={checked}
                        disabled={mutation.isPending}
                        onChange={() => setProjectIds((prev) => toggle(prev, p.id))}
                      />
                      <span className="max-w-[220px] truncate">{p.name}</span>
                    </label>
                  )
                })}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn btn-sm btn-primary" disabled={!dirty || mutation.isPending} onClick={() => mutation.mutate()}>
              <Save size={12} />
              {mutation.isPending ? '保存中…' : '保存启用范围'}
            </button>
            {dirty && (
              <button
                type="button"
                className="btn btn-sm"
                disabled={mutation.isPending}
                onClick={() => {
                  setExpertIds(scope?.expert_ids ?? [])
                  setProjectIds(scope?.project_ids ?? [])
                }}
              >
                放弃修改
              </button>
            )}
            <span className="text-[11px] text-text-faint">
              勾选的专家会在后端写入 <span className="mono">skill:{skillKey}</span> 到角色 allowed_tools。
            </span>
          </div>
        </div>
      )}
    </section>
  )
}
