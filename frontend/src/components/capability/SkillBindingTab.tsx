import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link2, Save, Sparkles } from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useSkills } from '../../lib/queries'
import type { Expert } from '../../lib/types'

/**
 * Bind skills to a custom expert by writing ``skill:<key>`` entries into ``allowed_tools``
 * through ``PUT /api/experts/{id}/skills``. Built-in templates must be duplicated first.
 */
export function SkillBindingTab({ expert, onUpdated }: { expert: Expert; onUpdated: () => void }) {
  const { toast } = useAppState()
  const queryClient = useQueryClient()
  const skillsQuery = useSkills({})
  const skills = skillsQuery.data?.skills ?? []
  const current = useMemo(
    () => expert.allowed_tools.filter((t) => typeof t === 'string' && t.startsWith('skill:')).map((t) => t.slice('skill:'.length)),
    [expert.allowed_tools],
  )
  const [selected, setSelected] = useState<string[]>(current)
  const readOnly = expert.role_id === null || expert.kind === 'template'

  useEffect(() => {
    setSelected(current)
  }, [expert.id, current.join('|')]) // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = selected.slice().sort().join('|') !== current.slice().sort().join('|')

  const mutation = useMutation({
    mutationFn: (keys: string[]) => api.setExpertSkills(expert.id, keys),
    onSuccess: (res) => {
      toast('success', 'Skills 绑定已保存', res.skills.length ? `已绑定 ${res.skills.join('、')}` : '已清空该专家的技能绑定')
      setSelected(res.skills)
      void queryClient.invalidateQueries({ queryKey: ['experts'] })
      void queryClient.invalidateQueries({ queryKey: ['teams'] })
      void queryClient.invalidateQueries({ queryKey: ['skill-scope'] })
      onUpdated()
    },
    onError: (err) => toast('error', '保存 Skills 绑定失败', errorMessage(err)),
  })

  const toggle = (key: string) => {
    setSelected((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]))
  }

  return (
    <div className="space-y-3 p-4">
      <div className="flex items-start gap-2 rounded-[8px] border border-border bg-bg-elev px-3 py-2.5 text-[12px] leading-relaxed text-text">
        <Link2 size={14} className="mt-0.5 shrink-0 text-accent-strong" />
        <div className="min-w-0 flex-1">
          <div className="font-medium">Skills 绑定（写入 allowed_tools 的 skill:&lt;key&gt;）</div>
          <div className="mt-0.5 text-[11.5px] text-text-muted">
            保存时调用 <span className="mono">PUT /api/experts/{'{id}'}/skills</span>，后端会校验技能是否存在并用
            <span className="mono"> skill:&lt;key&gt;</span> 替换现有技能项；其他工具权限保持不变。
          </div>
        </div>
      </div>

      {readOnly && (
        <div className="rounded-[8px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-3 py-2.5 text-[12px] leading-relaxed text-text">
          内置模板不能直接绑定技能（后端返回 400）。请先点击上方「复制」为自定义专家，或在「AI 团队」中创建角色后再绑定。
        </div>
      )}

      {skillsQuery.isLoading ? (
        <div className="text-[12px] text-text-muted">正在读取技能清单…</div>
      ) : skillsQuery.isError ? (
        <div className="text-[12px] text-danger">读取技能清单失败：{errorMessage(skillsQuery.error)}</div>
      ) : skills.length === 0 ? (
        <div className="text-[12px] text-text-muted">后端尚未提供技能清单。</div>
      ) : (
        <div className="grid gap-1.5 sm:grid-cols-2">
          {skills.map((skill) => {
            const checked = selected.includes(skill.key)
            return (
              <label
                key={skill.key}
                className={clsx(
                  'flex cursor-pointer items-start gap-2 rounded-[6px] border px-2.5 py-2 text-[12px] transition-colors',
                  checked ? 'border-[color-mix(in_srgb,var(--accent)_45%,transparent)] bg-accent-soft' : 'border-border bg-bg hover:border-border-strong',
                  readOnly && 'cursor-not-allowed opacity-60',
                )}
              >
                <input
                  type="checkbox"
                  className="checkbox mt-0.5"
                  checked={checked}
                  disabled={readOnly || mutation.isPending}
                  onChange={() => toggle(skill.key)}
                />
                <span className="min-w-0">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <Sparkles size={11} className="text-accent-strong" />
                    <span className="font-medium text-text">{skill.name}</span>
                    <span className="mono text-[10.5px] text-text-faint">{skill.key}</span>
                    {skill.managed && <span className="badge badge-accent">托管</span>}
                  </span>
                  <span className="mt-0.5 line-clamp-2 block text-[11px] leading-relaxed text-text-muted">{skill.summary}</span>
                </span>
              </label>
            )
          })}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="btn btn-sm btn-primary"
          disabled={readOnly || !dirty || mutation.isPending}
          onClick={() => mutation.mutate(selected)}
        >
          <Save size={12} />
          {mutation.isPending ? '保存中…' : '保存 Skills 绑定'}
        </button>
        {dirty && !readOnly && (
          <button type="button" className="btn btn-sm" disabled={mutation.isPending} onClick={() => setSelected(current)}>
            放弃修改
          </button>
        )}
        <span className="ml-auto text-[11px] text-text-faint">
          当前绑定 {current.length} 项{current.length ? `：${current.join('、')}` : ''}
        </span>
      </div>
    </div>
  )
}
