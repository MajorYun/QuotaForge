import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import {
  Copy,
  Pencil,
  Plus,
  Search,
  Star,
  Trash2,
  UserRound,
  UsersRound,
} from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useAccounts, useExpertCategories, useExperts, useProviders, useTeams } from '../../lib/queries'
import { ExpertForm, emptyExpertForm, expertPermissions, expertToForm, type ExpertFormValues } from './ExpertForm'
import { DomainTab } from './DomainTab'
import { PromptTab } from './PromptTab'
import { SkillBindingTab } from './SkillBindingTab'
import { CountChip, StateBadge } from './common'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { EmptyState, ErrorState, InlineLoading, LoadingBlock } from '../ui/primitives'
import type { Expert } from '../../lib/types'

type ExpertDetailTab = 'prompt' | 'domain' | 'skills'

const DETAIL_TABS: Array<[ExpertDetailTab, string]> = [
  ['prompt', '系统提示词'],
  ['domain', '领域 · 工具 · 参数'],
  ['skills', 'Skills 绑定'],
]

export function ExpertPanel({
  embedded = false,
  focusTeamId = null,
  focusRoleId = null,
}: { embedded?: boolean; focusTeamId?: number | null; focusRoleId?: number | null } = {}) {
  const { toast } = useAppState()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const categoriesQuery = useExpertCategories()
  const categories = categoriesQuery.data?.categories ?? []
  const toolKeys = categoriesQuery.data?.tools ?? []

  const [category, setCategory] = useState<string>('all')
  const [query, setQuery] = useState('')
  const [favoriteOnly, setFavoriteOnly] = useState(false)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detailTab, setDetailTab] = useState<ExpertDetailTab>('prompt')
  const detailTabRefs = useRef<Partial<Record<ExpertDetailTab, HTMLButtonElement | null>>>({})

  // WAI-ARIA tabs pattern for the detail views (arrow keys move + follow focus).
  const onDetailTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    const index = DETAIL_TABS.findIndex(([key]) => key === detailTab)
    let next: ExpertDetailTab | null = null
    if (event.key === 'ArrowRight') next = DETAIL_TABS[(index + 1) % DETAIL_TABS.length][0]
    else if (event.key === 'ArrowLeft') next = DETAIL_TABS[(index - 1 + DETAIL_TABS.length) % DETAIL_TABS.length][0]
    else if (event.key === 'Home') next = DETAIL_TABS[0][0]
    else if (event.key === 'End') next = DETAIL_TABS[DETAIL_TABS.length - 1][0]
    if (!next) return
    event.preventDefault()
    setDetailTab(next)
    detailTabRefs.current[next]?.focus()
  }

  const expertsQuery = useExperts({
    category: category === 'all' ? undefined : category,
    query: query.trim() || undefined,
    favorite: favoriteOnly || undefined,
  })
  const experts = expertsQuery.data?.experts ?? []
  const selected = experts.find((e) => e.id === selectedId) ?? null

  const teamsQuery = useTeams()
  const accountsQuery = useAccounts()
  const providersQuery = useProviders()
  const allTeams = teamsQuery.data ?? []
  const providers = providersQuery.data ?? []
  const accounts = accountsQuery.data ?? []

  const [createOpen, setCreateOpen] = useState(false)
  const [createForm, setCreateForm] = useState<ExpertFormValues>(emptyExpertForm())
  const [createTeamId, setCreateTeamId] = useState<number | ''>('')
  const [createError, setCreateError] = useState('')

  const [editOpen, setEditOpen] = useState(false)
  const [editForm, setEditForm] = useState<ExpertFormValues | null>(null)
  const [editError, setEditError] = useState('')
  const [deleteOpen, setDeleteOpen] = useState(false)

  // Select the first expert once the list loads (keep selection across filter changes when still visible).
  // Skip while a fetch is in flight: a freshly created/duplicated expert is selected before the
  // list refetch lands, and the stale list must not override that selection back to experts[0].
  useEffect(() => {
    if (expertsQuery.isLoading || expertsQuery.isFetching) return
    if (experts.length === 0) {
      if (selectedId !== null) setSelectedId(null)
      return
    }
    if (!selectedId || !experts.some((e) => e.id === selectedId)) {
      setSelectedId(experts[0].id)
      setDetailTab('prompt')
    }
  }, [experts, expertsQuery.isLoading, expertsQuery.isFetching, selectedId])

  useEffect(() => {
    if (createTeamId === '' && allTeams.length > 0) setCreateTeamId(allTeams[0].id)
  }, [allTeams, createTeamId])

  // Deep link from /team and other pages: /capabilities?tab=experts&team=1&role=2 selects the team role.
  useEffect(() => {
    if (!focusRoleId && !focusTeamId) return
    const target = experts.find(
      (e) => (focusRoleId && e.role_id === focusRoleId) || (!focusRoleId && focusTeamId && e.team_id === focusTeamId),
    )
    if (!target) return
    setCategory('all')
    setQuery('')
    setFavoriteOnly(false)
    setSelectedId(target.id)
  }, [focusTeamId, focusRoleId, experts])

  const invalidateExperts = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['experts'] }),
      queryClient.invalidateQueries({ queryKey: ['teams'] }),
      queryClient.invalidateQueries({ queryKey: ['expert-curated'] }),
    ])

  const favoriteMutation = useMutation({
    mutationFn: ({ roleId, favorite }: { roleId: number; favorite: boolean }) => api.setRoleFavorite(roleId, favorite),
    onSuccess: () => invalidateExperts(),
    onError: (err) => toast('error', '收藏失败', errorMessage(err)),
  })

  const duplicateMutation = useMutation({
    mutationFn: (expert: Expert) => api.duplicateExpert(expert.id),
    onSuccess: async (created) => {
      toast('success', '已复制为自定义专家', `${created.name}（v${created.version}）`)
      // Wait for the list refetch before selecting, so the selection effect sees the new row.
      await invalidateExperts()
      setSelectedId(created.id)
      setDetailTab('prompt')
    },
    onError: (err) => toast('error', '复制失败', errorMessage(err)),
  })

  const createMutation = useMutation({
    mutationFn: (payload: { form: ExpertFormValues; teamId: number | null }) =>
      api.createExpert({
        name: payload.form.name.trim(),
        title: payload.form.title,
        description: payload.form.description,
        category: payload.form.category,
        template_key: 'custom',
        team_id: payload.teamId,
        allowed_tools: payload.form.allowed_tools,
        permissions: expertPermissions(payload.form),
        reasoning_level: payload.form.reasoning_level,
        budget_limit: payload.form.budget_limit,
        max_concurrency: payload.form.max_concurrency,
      }),
    onSuccess: async (created) => {
      setCreateOpen(false)
      setCreateError('')
      setCreateForm(emptyExpertForm())
      toast('success', '专家已创建', `${created.name} 已加入团队`)
      setCategory('all')
      setFavoriteOnly(false)
      setQuery('')
      await invalidateExperts()
      setSelectedId(created.id)
      setDetailTab('prompt')
    },
    onError: (err) => {
      const msg = errorMessage(err)
      setCreateError(msg)
      toast('error', '创建专家失败', msg)
    },
  })

  const editMutation = useMutation({
    mutationFn: (form: ExpertFormValues) =>
      api.updateExpert(selected!.id, {
        name: form.name.trim(),
        title: form.title,
        description: form.description,
        category: form.category,
        allowed_tools: form.allowed_tools,
        permissions: expertPermissions(form),
        reasoning_level: form.reasoning_level,
        budget_limit: form.budget_limit,
        max_concurrency: form.max_concurrency,
      }),
    onSuccess: () => {
      setEditOpen(false)
      setEditError('')
      toast('success', '专家已更新', '新版本号已自增')
      invalidateExperts()
    },
    onError: (err) => {
      const msg = errorMessage(err)
      setEditError(msg)
      toast('error', '更新失败', msg)
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (expert: Expert) => api.deleteExpert(expert.id),
    onSuccess: () => {
      setDeleteOpen(false)
      toast('success', '专家已删除')
      invalidateExperts()
    },
    onError: (err) => toast('error', '删除失败', errorMessage(err)),
  })

  const totalExperts = expertsQuery.data?.templates ?? 0
  const customCount = expertsQuery.data?.custom ?? 0

  const categoryCounts = useMemo(() => {
    const map = new Map<string, number>()
    for (const e of expertsQuery.data?.experts ?? experts) {
      for (const c of e.categories) map.set(c, (map.get(c) ?? 0) + 1)
    }
    return map
  }, [experts, expertsQuery.data])

  const openCreate = () => {
    setCreateForm(emptyExpertForm(category === 'all' ? 'product' : category))
    setCreateTeamId(allTeams[0]?.id ?? '')
    setCreateError('')
    setCreateOpen(true)
  }

  return (
    <div className={embedded ? 'min-h-0 lg:grid lg:grid-cols-[300px_minmax(0,1fr)]' : 'flex h-full min-h-0'}>
      {/* left: category + list */}
      <div className={embedded ? 'border-b border-border lg:border-b-0 lg:border-r' : 'flex w-[300px] shrink-0 flex-col border-r border-border'}>
        <div className="shrink-0 space-y-2 border-b border-border p-3">
          <div className="flex items-center gap-1.5">
            <div className="relative min-w-0 flex-1">
              <Search size={12} className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-text-faint" />
              <input
                className="input h-7 pl-7 text-[12px]"
                placeholder="搜索专家名称、职责、领域…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label="搜索专家"
              />
            </div>
            <button
              type="button"
              className={clsx('btn btn-icon h-7 w-7', favoriteOnly && 'bg-accent-soft text-accent-strong')}
              onClick={() => setFavoriteOnly((v) => !v)}
              aria-pressed={favoriteOnly}
              title="只看收藏"
              aria-label="只看收藏"
            >
              <Star size={13} fill={favoriteOnly ? 'currentColor' : 'none'} />
            </button>
            <button type="button" className="btn btn-primary h-7 px-2 text-[12px]" onClick={openCreate}>
              <Plus size={13} />
              新建
            </button>
          </div>
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              className={clsx(
                'inline-flex h-6 items-center gap-1 rounded-[4px] border px-1.5 text-[11px] transition-colors',
                category === 'all' ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-muted hover:border-border-strong hover:text-text',
              )}
              onClick={() => setCategory('all')}
            >
              全部 <CountChip count={totalExperts + customCount} active={category === 'all'} />
            </button>
            {categories.map((c) => (
              <button
                key={c.key}
                type="button"
                title={c.description + (c.has_template ? '' : '（无内置模板）')}
                className={clsx(
                  'inline-flex h-6 items-center gap-1 rounded-[4px] border px-1.5 text-[11px] transition-colors',
                  category === c.key ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-muted hover:border-border-strong hover:text-text',
                )}
                onClick={() => setCategory(c.key)}
              >
                {c.label}
                <CountChip count={categoryCounts.get(c.key) ?? 0} active={category === c.key} />
              </button>
            ))}
          </div>
        </div>

        <div className="scroll-area min-h-0 flex-1 overflow-y-auto p-2">
          {expertsQuery.isLoading ? (
            <LoadingBlock label="正在读取专家…" rows={5} />
          ) : expertsQuery.isError ? (
            <ErrorState compact title="读取专家失败" message={errorMessage(expertsQuery.error)} onRetry={() => void expertsQuery.refetch()} />
          ) : experts.length === 0 ? (
            <EmptyState
              icon={<UserRound size={18} />}
              title={query || category !== 'all' || favoriteOnly ? '没有匹配的专家' : '还没有专家'}
              description={
                query || category !== 'all' || favoriteOnly
                  ? '调整筛选条件，或新建一个自定义专家。'
                  : '可以从内置角色模板复制一个自定义专家，或直接新建。'
              }
              action={
                <button type="button" className="btn btn-sm btn-primary" onClick={openCreate}>
                  <Plus size={12} />
                  新建专家
                </button>
              }
              className="!py-8"
            />
          ) : (
            <ul className="space-y-1" aria-label="专家列表">
              {experts.map((expert) => {
                const active = expert.id === selected?.id
                return (
                  <li key={expert.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedId(expert.id)
                        setDetailTab('prompt')
                      }}
                      aria-current={active ? 'true' : undefined}
                      className={clsx(
                        'flex w-full flex-col gap-0.5 rounded-[6px] border px-2.5 py-2 text-left transition-colors',
                        active
                          ? 'border-[color-mix(in_srgb,var(--accent)_50%,transparent)] bg-accent-soft'
                          : 'border-transparent hover:border-border hover:bg-bg-hover',
                      )}
                    >
                      <span className="flex items-center gap-1.5">
                        <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-text">{expert.name}</span>
                        {expert.favorite && <Star size={11} className="shrink-0 text-warn" fill="currentColor" />}
                        <StateBadge tone={expert.builtin ? 'info' : 'accent'}>{expert.builtin ? '模板' : '自定义'}</StateBadge>
                      </span>
                      <span className="truncate text-[11.5px] text-text-muted">{expert.title || expert.description || '—'}</span>
                      <span className="flex flex-wrap items-center gap-1">
                        {expert.category_labels.map((label) => (
                          <span key={label} className="rounded-[3px] bg-bg-elev2 px-1 py-px text-[10.5px] text-text-faint">
                            {label}
                          </span>
                        ))}
                        {expert.team_name && <span className="truncate text-[10.5px] text-text-faint">{expert.team_name}</span>}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
        <div className="shrink-0 border-t border-border px-3 py-2 text-[11px] text-text-faint">
          内置模板 {totalExperts} · 自定义 {customCount}
        </div>
      </div>

      {/* right: detail */}
      <div className="flex min-w-0 flex-1 flex-col">
        {!selected ? (
          <EmptyState
            icon={<UserRound size={18} />}
            title="选择一个专家查看详情"
            description="左侧列表来自后端 /api/experts：内置角色模板 + 团队中的真实角色。"
            className="!py-16"
          />
        ) : (
          <>
            <div className="shrink-0 border-b border-border px-4 pb-2 pt-3">
              <div className="flex items-start gap-2.5">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-text">{selected.name}</h2>
                    <StateBadge tone={selected.builtin ? 'info' : 'accent'}>{selected.builtin ? '内置模板' : '自定义专家'}</StateBadge>
                    <span className="mono text-[11px] text-text-faint">v{selected.version}</span>
                    {selected.favorite && (
                      <StateBadge tone="warn" icon={Star}>
                        已收藏
                      </StateBadge>
                    )}
                  </div>
                  <div className="mt-0.5 text-[12px] text-text-muted">
                    {selected.title || '未填写头衔'}
                    {selected.team_name ? ` · 所属团队：${selected.team_name}` : ''}
                    {` · ${selected.builtin ? '模板来源' : '角色来源'}`}
                  </div>
                </div>
                <div className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
                  {!selected.builtin && selected.role_id !== null && (
                    <button
                      type="button"
                      className={clsx('btn btn-sm', selected.favorite && 'btn-primary')}
                      onClick={() => favoriteMutation.mutate({ roleId: selected.role_id as number, favorite: !selected.favorite })}
                      disabled={favoriteMutation.isPending}
                      aria-pressed={selected.favorite}
                    >
                      <Star size={12} fill={selected.favorite ? 'currentColor' : 'none'} />
                      {selected.favorite ? '已收藏' : '收藏'}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => duplicateMutation.mutate(selected)}
                    disabled={duplicateMutation.isPending}
                    title="复制为新的自定义专家（真实创建角色）"
                  >
                    <Copy size={12} />
                    {duplicateMutation.isPending ? '复制中…' : '复制'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setEditForm(expertToForm(selected))
                      setEditError('')
                      setEditOpen(true)
                    }}
                    disabled={selected.builtin}
                    title={selected.builtin ? '内置模板不可直接编辑；请先「复制」为自定义专家，或到 AI 团队中基于模板创建角色' : '编辑名称、分类、工具权限与运行参数'}
                  >
                    <Pencil size={12} />
                    编辑
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    disabled={selected.builtin}
                    title={selected.builtin ? '内置模板不可删除' : '删除这个自定义专家'}
                    onClick={() => setDeleteOpen(true)}
                  >
                    <Trash2 size={12} />
                    删除
                  </button>
                  <span className="hint">工作范围：{Array.isArray(selected.permissions.allowed_paths) && selected.permissions.allowed_paths.length
                    ? selected.permissions.allowed_paths.join('、') : '沿用任务范围'}</span>
                </div>
              </div>

              <div className="mt-2 flex items-center gap-0.5" role="tablist" aria-label="专家配置视图">
                {DETAIL_TABS.map(([key, label]) => (
                  <button
                    key={key}
                    ref={(el) => {
                      detailTabRefs.current[key] = el
                    }}
                    type="button"
                    role="tab"
                    id={`expert-tab-${key}`}
                    aria-selected={detailTab === key}
                    aria-controls={`expert-panel-${key}`}
                    tabIndex={detailTab === key ? 0 : -1}
                    data-active={detailTab === key}
                    className="tab"
                    onClick={() => setDetailTab(key)}
                    onKeyDown={onDetailTabKeyDown}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div
              role="tabpanel"
              id={`expert-panel-${detailTab}`}
              aria-labelledby={`expert-tab-${detailTab}`}
              className="scroll-area min-h-0 flex-1 overflow-y-auto"
            >
              {detailTab === 'prompt' ? (
                <PromptTab expert={selected} onUpdated={invalidateExperts} />
              ) : detailTab === 'domain' ? (
                <DomainTab expert={selected} categories={categories} tools={toolKeys} />
              ) : (
                <SkillBindingTab expert={selected} onUpdated={() => void invalidateExperts()} />
              )}

              {/* model & account binding (readable summary; edit in team page) */}
              <div className="mx-4 mb-4 rounded-[8px] border border-border bg-bg-elev">
                <div className="flex items-center gap-2 border-b border-border px-3 py-2">
                  <span className="text-[12px] font-medium text-text">模型与账户配置</span>
                  <span className="text-[11px] text-text-faint">只读概览 · 在 AI 团队中修改绑定</span>
                </div>
                {selected.builtin ? (
                  <div className="px-3 py-2.5 text-[12px] leading-relaxed text-text-muted">
                    内置模板不绑定具体平台账号；在「AI 团队」中基于此模板创建角色后绑定平台、账号、模型与推理强度。
                  </div>
                ) : (
                  <div className="space-y-2 p-3">
                    <div className="grid gap-2 sm:grid-cols-3">
                      <BindField
                        label="平台 / 账号"
                        value={
                          selected.team_id
                            ? (() => {
                                const teamRole = allTeams.flatMap((t) => t.roles || []).find((r) => r.id === selected.role_id)
                                return teamRole?.bound
                                  ? `${teamRole.provider_name ?? '—'} / ${teamRole.account_label ?? '—'}`
                                  : '未绑定'
                              })()
                            : '未绑定'
                        }
                      />
                      <BindField label="模型" value={allTeams.flatMap((t) => t.roles || []).find((r) => r.id === selected.role_id)?.model_key ?? '未绑定'} />
                      <BindField label="可用账号数" value={String(accounts.length)} />
                    </div>
                    <div className="flex items-center gap-2 text-[11.5px] text-text-faint">
                      <span>平台数 {providers.length}</span>
                      <span>·</span>
                      <span>绑定与模型选择统一在 AI 团队角色配置中完成</span>
                      <button type="button" className="btn btn-xs ml-auto" onClick={() => navigate(`/team?team=${selected.team_id}&role=${selected.role_id ?? ''}`)}>
                        <UsersRound size={11} />
                        编辑团队分工
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </>
        )}
      </div>

      {/* create dialog */}
      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="新建自定义专家"
        description="创建会写入真实角色（roles 表），需要已有 AI 团队；未创建团队时后端会给出明确提示。"
        className="max-w-[620px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setCreateOpen(false)} disabled={createMutation.isPending}>
              取消
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={createMutation.isPending || !createForm.name.trim() || allTeams.length === 0}
              onClick={() => {
                if (!createForm.name.trim()) {
                  setCreateError('请填写专家名称')
                  return
                }
                createMutation.mutate({ form: createForm, teamId: createTeamId === '' ? null : Number(createTeamId) })
              }}
            >
              {createMutation.isPending ? <InlineLoading label="创建中…" /> : '创建'}
            </button>
          </>
        }
      >
        {allTeams.length === 0 ? (
          <div className="mb-3 rounded-[8px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-3 py-2.5 text-[12px] leading-relaxed text-text">
            当前还没有 AI 团队，自定义专家必须归属于一个团队。请先到{' '}
            <button type="button" className="link" onClick={() => navigate('/team')}>
              AI 团队
            </button>{' '}
            创建一个团队。
          </div>
        ) : (
          <div className="mb-3">
            <label className="label" htmlFor="expert-team">
              所属团队
            </label>
            <select
              id="expert-team"
              className="select"
              value={createTeamId}
              onChange={(e) => setCreateTeamId(e.target.value === '' ? '' : Number(e.target.value))}
            >
              {allTeams.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}（{t.role_count ?? t.roles.length} 个角色）
                </option>
              ))}
            </select>
          </div>
        )}
        {createError && (
          <div role="alert" className="mb-3 rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
            {createError}
          </div>
        )}
        <ExpertForm
          values={createForm}
          onChange={setCreateForm}
          categories={categories}
          toolKeys={toolKeys}
          disabled={createMutation.isPending}
          showPromptNote
        />
      </Modal>

      {/* edit dialog */}
      <Modal
        open={editOpen && !!editForm && !!selected && !selected.builtin}
        onClose={() => setEditOpen(false)}
        title={`编辑专家 · ${selected?.name ?? ''}`}
        description="保存会提交到 PATCH /api/experts/{id}，角色版本号自增。"
        className="max-w-[620px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setEditOpen(false)} disabled={editMutation.isPending}>
              取消
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={editMutation.isPending || !editForm?.name.trim()}
              onClick={() => {
                if (!editForm?.name.trim()) return
                editMutation.mutate(editForm)
              }}
            >
              {editMutation.isPending ? <InlineLoading label="保存中…" /> : '保存'}
            </button>
          </>
        }
      >
        {editError && (
          <div role="alert" className="mb-3 rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
            {editError}
          </div>
        )}
        {editForm && (
          <ExpertForm values={editForm} onChange={setEditForm} categories={categories} toolKeys={toolKeys} disabled={editMutation.isPending} />
        )}
      </Modal>

      <ConfirmDialog
        open={deleteOpen}
        title={`删除专家「${selected?.name ?? ''}」？`}
        description="删除后该角色会从团队中移除，正在引用它的任务将不再显示该角色。此操作不可撤销。"
        confirmLabel="删除"
        tone="danger"
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => {
          if (selected) deleteMutation.mutate(selected)
        }}
      />
    </div>
  )
}

function BindField({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-2">
      <div className="text-[10.5px] uppercase tracking-[0.06em] text-text-faint">{label}</div>
      <div className="mt-0.5 truncate text-[12px] font-medium text-text" title={value}>
        {value}
      </div>
    </div>
  )
}
