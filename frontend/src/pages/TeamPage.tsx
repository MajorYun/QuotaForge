import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  BookOpen,
  Check,
  ChevronDown,
  Clock3,
  Copy,
  Eye,
  History,
  KeyRound,
  Plus,
  RotateCcw,
  Save,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  UserPlus,
  UsersRound,
  Wrench,
} from 'lucide-react'
import {
  useAccounts,
  useProviders,
  useTasks,
  useTeams,
  useTemplates,
} from '../lib/queries'
import { useAppState } from '../lib/store'
import { api, errorMessage } from '../lib/api'
import type { Account, Provider, Role, RoleTemplate, RoleVersion, Task, Team } from '../lib/types'
import { REASONING_LABEL } from '../lib/status'
import {
  Badge,
  EmptyState,
  ErrorState,
  InlineLoading,
  LoadingBlock,
  SectionTitle,
} from '../components/ui/primitives'
import { ConfirmDialog, Modal } from '../components/ui/Modal'
import { RoleGlyph } from '../components/RoleGlyph'
import { RoleDialog, ALL_TOOLS } from '../components/dialogs/RoleDialog'
import { TeamDialog } from '../components/dialogs/TeamDialog'
import { CopyButton } from '../components/CopyButton'
import { formatDateTime, formatRelative } from '../lib/format'

type DetailTab = 'config' | 'prompt' | 'permissions' | 'versions'

const TABS: Array<{ key: DetailTab; label: string; icon: typeof SlidersHorizontal }> = [
  { key: 'config', label: '配置与绑定', icon: SlidersHorizontal },
  { key: 'prompt', label: '系统提示词', icon: Sparkles },
  { key: 'permissions', label: '工具与预算', icon: Shield },
  { key: 'versions', label: '版本历史', icon: History },
]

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

interface RoleDraft {
  name: string
  title: string
  description: string
  system_prompt: string
  provider_id: number | null
  account_id: number | null
  model_id: number | null
  reasoning_level: string
  allowed_tools: string[]
  permissions: Record<string, boolean>
  budget_limit: string
  max_concurrency: string
  note: string
}

function makeDraft(role: Role): RoleDraft {
  return {
    name: role.name,
    title: role.title,
    description: role.description,
    system_prompt: role.system_prompt,
    provider_id: role.provider_id,
    account_id: role.account_id,
    model_id: role.model_id,
    reasoning_level: role.reasoning_level,
    allowed_tools: [...(role.allowed_tools || [])],
    permissions: {
      edit_files: !!role.permissions?.edit_files,
      run_commands: !!role.permissions?.run_commands,
      can_approve: !!role.permissions?.can_approve,
    },
    budget_limit: role.budget_limit === null || role.budget_limit === undefined ? '' : String(role.budget_limit),
    max_concurrency: String(role.max_concurrency ?? 1),
    note: '',
  }
}

function normalizeDraft(draft: RoleDraft) {
  const b = draft.budget_limit.trim()
  return JSON.stringify({
    ...draft,
    budget_limit: b === '' ? '' : String(Number(b)),
    max_concurrency: String(Number(draft.max_concurrency) || 1),
    allowed_tools: [...draft.allowed_tools].sort(),
    note: '',
  })
}

function currentTaskForRole(roleId: number, tasks: Task[]): Task | null {
  const priority = (t: Task) =>
    t.status === 'running' || t.status === 'auditing'
      ? 0
      : t.status === 'awaiting_approval'
        ? 1
        : t.status === 'rework' || t.status === 'pending'
          ? 2
          : t.status === 'blocked' || t.status === 'quota_exceeded' || t.status === 'paused'
            ? 3
            : 9
  return (
    tasks
      .filter((t) => t.role_id === roleId && priority(t) < 9)
      .sort((a, b) => priority(a) - priority(b) || b.id - a.id)[0] ?? null
  )
}

export function TeamPage() {
  const { toast, setSelectedTaskId, setInspectorOpen, selectedProjectId } = useAppState()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const { data: teams = [], isLoading, isError, error, refetch } = useTeams()
  const { data: templates = [] } = useTemplates()
  const { data: providers = [] } = useProviders()
  const { data: accounts = [] } = useAccounts()
  const { data: tasks = [] } = useTasks()

  const [selectedTeamId, setSelectedTeamId] = useState<number | null>(null)
  const [selectedRoleId, setSelectedRoleId] = useState<number | null>(null)
  const [tab, setTab] = useState<DetailTab>('config')
  const [draft, setDraft] = useState<RoleDraft | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [teamDialogOpen, setTeamDialogOpen] = useState(false)
  const [templatesOpen, setTemplatesOpen] = useState(false)
  const [templatePreview, setTemplatePreview] = useState<RoleTemplate | null>(null)
  const [roleDialog, setRoleDialog] = useState<{ open: boolean; templateKey: string | null }>({ open: false, templateKey: null })
  const [deleteTeamOpen, setDeleteTeamOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [restoreVersion, setRestoreVersion] = useState<RoleVersion | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  // URL deep links from the command palette: ?team=..&role=..
  useEffect(() => {
    const tp = Number(searchParams.get('team') || 0)
    const rp = Number(searchParams.get('role') || 0)
    if (tp && teams.some((t) => t.id === tp)) setSelectedTeamId(tp)
    if (rp) {
      const owner = teams.find((t) => t.roles.some((r) => r.id === rp))
      if (owner) {
        setSelectedTeamId(owner.id)
        setSelectedRoleId(rp)
      }
    }
  }, [searchParams, teams])

  const currentTeam: Team | null =
    teams.find((t) => t.id === selectedTeamId) ?? teams[0] ?? null

  const currentRole: Role | null =
    currentTeam?.roles.find((r) => r.id === selectedRoleId) ??
    (currentTeam && currentTeam.roles.some((r) => r.id === selectedRoleId) ? null : currentTeam?.roles[0] ?? null)

  // When teams load or change, default to the first team and first role.
  useEffect(() => {
    if (!teams.length) return
    if (selectedTeamId === null || !teams.some((t) => t.id === selectedTeamId)) {
      setSelectedTeamId(teams[0].id)
    }
  }, [teams, selectedTeamId])

  useEffect(() => {
    if (!currentTeam) return
    if (selectedRoleId === null || !currentTeam.roles.some((r) => r.id === selectedRoleId)) {
      setSelectedRoleId(currentTeam.roles[0]?.id ?? null)
    }
  }, [currentTeam, selectedRoleId])

  // Draft resets whenever a different role (or a new version) becomes active.
  useEffect(() => {
    if (currentRole) {
      setDraft(makeDraft(currentRole))
      setSaveError(null)
    } else {
      setDraft(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentRole?.id, currentRole?.version])

  const dirty = useMemo(() => {
    if (!currentRole || !draft) return false
    return normalizeDraft(draft) !== normalizeDraft(makeDraft(currentRole))
  }, [currentRole, draft])

  const versionsQuery = useQuery({
    queryKey: ['role-versions', currentRole?.id, currentRole?.version],
    queryFn: () => api.roleVersions(currentRole!.id),
    enabled: !!currentRole && tab === 'versions',
  })

  const selectTeam = (teamId: number) => {
    const team = teams.find((t) => t.id === teamId)
    setSelectedTeamId(teamId)
    const firstRole = team?.roles[0]?.id ?? null
    setSelectedRoleId(firstRole)
    setTab('config')
    if (firstRole) setSearchParams({ team: String(teamId), role: String(firstRole) }, { replace: true })
    else setSearchParams({ team: String(teamId) }, { replace: true })
  }

  const selectRole = (roleId: number) => {
    setSelectedRoleId(roleId)
    setTab('config')
    if (currentTeam) setSearchParams({ team: String(currentTeam.id), role: String(roleId) }, { replace: true })
  }

  const templateForRole = currentRole ? templates.find((t) => t.template_key === currentRole.template_key) ?? null : null
  const provider = currentRole ? providers.find((p) => p.id === draft?.provider_id) ?? null : null
  const accountOptions = useMemo(
    () => accounts.filter((a) => (draft?.provider_id ? a.provider_id === draft.provider_id : false)),
    [accounts, draft?.provider_id],
  )

  const patchDraft = (patch: Partial<RoleDraft>) => setDraft((prev) => (prev ? { ...prev, ...patch } : prev))

  const save = async () => {
    if (!currentRole || !draft) return
    setSaveError(null)
    if (!draft.name.trim()) return setSaveError('角色名称不能为空')
    if (!draft.system_prompt.trim()) return setSaveError('系统提示词不能为空')
    const binding = [draft.provider_id, draft.account_id, draft.model_id]
    if (binding.some((v) => v !== null) && binding.some((v) => v === null)) {
      return setSaveError('绑定必须同时指定平台、账号与模型；或点击「清除绑定」全部留空')
    }
    if (draft.budget_limit.trim() !== '' && (!Number.isFinite(Number(draft.budget_limit)) || Number(draft.budget_limit) < 0)) {
      return setSaveError('预算上限必须是非负数字，或留空表示不限制')
    }
    const concurrency = Number(draft.max_concurrency)
    if (!Number.isInteger(concurrency) || concurrency < 1 || concurrency > 16) {
      return setSaveError('最大并发必须是 1–16 的整数')
    }
    setSaving(true)
    try {
      const payload: Record<string, unknown> = {
        name: draft.name.trim(),
        title: draft.title.trim(),
        description: draft.description.trim(),
        system_prompt: draft.system_prompt,
        reasoning_level: draft.reasoning_level,
        allowed_tools: draft.allowed_tools,
        permissions: { ...currentRole.permissions, ...draft.permissions },
        budget_limit: draft.budget_limit.trim() === '' ? null : Number(draft.budget_limit),
        max_concurrency: concurrency,
        note: draft.note.trim() || '通过 AI 团队面板更新角色配置',
      }
      if (binding.every((v) => v === null)) {
        if (currentRole.bound) payload.clear_binding = true
      } else {
        payload.provider_id = draft.provider_id
        payload.account_id = draft.account_id
        payload.model_id = draft.model_id
      }
      const updated = await api.updateRole(currentRole.id, payload)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['teams'] }),
        queryClient.invalidateQueries({ queryKey: ['role-versions', currentRole.id] }),
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      setDraft(makeDraft(updated))
      toast('success', '角色配置已保存', `${updated.name} 更新为 v${updated.version}；历史版本可在「版本历史」恢复。`)
    } catch (err) {
      setSaveError(errorMessage(err))
      toast('error', '角色配置保存失败', errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const copyRole = async () => {
    if (!currentRole || !currentTeam) return
    setBusy('copy')
    try {
      const copied = await api.copyRole(currentRole.id, { team_id: currentTeam.id })
      await queryClient.invalidateQueries({ queryKey: ['teams'] })
      selectRole(copied.id)
      toast('success', '角色副本已创建', `${copied.name} · v${copied.version}`)
    } catch (err) {
      toast('error', '复制角色失败', errorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  const removeTeam = async () => {
    if (!currentTeam) return
    setBusy('delete-team')
    try {
      await api.deleteTeam(currentTeam.id)
      setSelectedTeamId(null)
      setSelectedRoleId(null)
      setSearchParams({}, { replace: true })
      await queryClient.invalidateQueries({ queryKey: ['teams'] })
      toast('success', '团队已删除')
    } catch (err) {
      toast('error', '无法删除团队', errorMessage(err))
    } finally {
      setDeleteTeamOpen(false)
      setBusy(null)
    }
  }

  const removeRole = async () => {
    if (!currentRole || !currentTeam) return
    setBusy('delete')
    try {
      await api.deleteRole(currentRole.id)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['teams'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      const remaining = currentTeam.roles.filter((r) => r.id !== currentRole.id)
      setDeleteOpen(false)
      setSelectedRoleId(remaining[0]?.id ?? null)
      if (remaining[0]) setSearchParams({ team: String(currentTeam.id), role: String(remaining[0].id) }, { replace: true })
      toast('success', '角色已删除', `${currentRole.name} 已从团队中移除。`)
    } catch (err) {
      toast('error', '无法删除角色', errorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  const doRestore = async () => {
    if (!currentRole || !restoreVersion) return
    setBusy('restore')
    try {
      const restored = await api.restoreRoleVersion(currentRole.id, restoreVersion.version)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['teams'] }),
        queryClient.invalidateQueries({ queryKey: ['role-versions', currentRole.id] }),
      ])
      setDraft(makeDraft(restored))
      setRestoreVersion(null)
      toast('success', `已恢复到 v${restoreVersion.version}`, `恢复动作记录为新版本 v${restored.version}，历史不会丢失。`)
    } catch (err) {
      toast('error', '恢复版本失败', errorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  if (isLoading) return <LoadingBlock label="正在读取团队与角色…" rows={6} />
  if (isError) return <ErrorState title="无法读取团队" message={errorMessage(error)} onRetry={() => void refetch()} />

  if (!teams.length) {
    return (
      <div className="flex h-full items-center justify-center">
        <EmptyState
          icon={<UsersRound size={20} />}
          title="还没有 AI 团队"
          description="一个团队包含技术总监、美术总监、开发、测试、审计与发布六个内置角色。你可以分别绑定不同平台、账号和模型，并编辑每个角色的提示词与权限。"
          action={
            <>
              <button type="button" className="btn btn-primary" onClick={() => setTeamDialogOpen(true)}>
                <UserPlus size={14} />
                新建 AI 团队
              </button>
              <button type="button" className="btn" onClick={() => setTemplatesOpen(true)}>
                <BookOpen size={14} />
                预览内置角色模板
              </button>
            </>
          }
          className="max-w-[560px]"
        />
        <TeamCreateBridge open={teamDialogOpen} onClose={() => setTeamDialogOpen(false)} />
        <TemplatesBridge
          open={templatesOpen}
          onClose={() => setTemplatesOpen(false)}
          templates={templates}
          onUse={(tpl) => {
            setTemplatesOpen(false)
            setRoleDialog({ open: true, templateKey: tpl.template_key })
          }}
        />
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3">
        <div>
          <h1 className="text-[18px] font-semibold tracking-[-0.02em] text-text">AI 团队</h1>
          <p className="mt-0.5 text-[12px] text-text-muted">角色列表只呈现职责、绑定与实时状态；点击角色查看并编辑配置。</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn btn-sm" onClick={() => setTemplatesOpen(true)}>
            <BookOpen size={13} />
            角色模板
          </button>
          <div className="relative">
            <select
              className="select h-7 w-[210px] pr-7 text-[12px]"
              value={currentTeam?.id ?? ''}
              onChange={(e) => selectTeam(Number(e.target.value))}
              aria-label="选择团队"
            >
              {teams.map((team) => (
                <option key={team.id} value={team.id}>
                  {team.name}（{team.roles.length} 个角色）
                </option>
              ))}
            </select>
          </div>
          <button type="button" className="btn btn-sm" onClick={() => setTeamDialogOpen(true)}>
            <Plus size={13} />
            新建团队
          </button>
          <button type="button" className="btn btn-sm" disabled={!!busy || !currentTeam}
            onClick={() => setDeleteTeamOpen(true)}>删除团队</button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* role list */}
        <div className="flex w-[292px] shrink-0 flex-col border-r border-border bg-bg-elev">
          <div className="flex h-10 shrink-0 items-center justify-between border-b border-border px-3.5">
            <div className="flex min-w-0 items-center gap-2">
              <span className="truncate text-[12.5px] font-semibold text-text">{currentTeam?.name}</span>
              <span className="badge bg-bg-elev2 text-text-faint">{currentTeam?.roles.length}</span>
            </div>
            <span className="text-[10.5px] text-text-faint">{currentTeam?.roles.filter((r) => r.bound).length ?? 0} 已绑定</span>
          </div>
          <div className="scroll-area min-h-0 flex-1 p-1.5">
            {currentTeam?.roles.map((role) => {
              const task = currentTaskForRole(role.id, tasks)
              const isSelected = role.id === currentRole?.id
              const active = task ? ['running', 'auditing'].includes(task.status) : false
              return (
                <button
                  key={role.id}
                  type="button"
                  onClick={() => selectRole(role.id)}
                  className={clsx(
                    'mb-0.5 flex w-full items-start gap-2.5 rounded-[6px] border px-2.5 py-2 text-left transition-colors duration-150',
                    isSelected ? 'border-accent/40 bg-accent-soft' : 'border-transparent hover:bg-bg-hover',
                  )}
                >
                  <RoleGlyph roleKey={role.template_key} size={16} framed className="mt-0.5" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-[12.5px] font-medium text-text">{role.name}</span>
                      {role.is_builtin ? (
                        <span className="shrink-0 text-[9.5px] uppercase tracking-wider text-text-faint">builtin</span>
                      ) : (
                        <span className="shrink-0 text-[9.5px] uppercase tracking-wider text-accent-strong">custom</span>
                      )}
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-text-faint">{role.title || role.template_key}</div>
                    <div className="mt-1.5 flex items-center gap-1.5 text-[10.5px]">
                      {role.bound ? (
                        <span className="mono truncate text-text-muted" title={`${role.provider_name} / ${role.account_label} / ${role.model_key}`}>
                          {role.model_key}
                        </span>
                      ) : (
                        <span className="text-warn">未绑定模型</span>
                      )}
                      {task && (
                        <span
                          className={clsx(
                            'ml-auto flex shrink-0 items-center gap-1',
                            active ? 'text-accent-strong' : task.status === 'awaiting_approval' ? 'text-warn' : 'text-text-faint',
                          )}
                        >
                          <span className={clsx('h-1.5 w-1.5 rounded-full', active ? 'animate-pulse-dot bg-accent' : task.status === 'awaiting_approval' ? 'bg-warn' : 'bg-text-faint/60')} />
                          {active ? `T-${task.id}` : task.status === 'awaiting_approval' ? `待审批 T-${task.id}` : `排队 T-${task.id}`}
                        </span>
                      )}
                    </div>
                  </div>
                </button>
              )
            })}
          </div>
          <div className="shrink-0 border-t border-border p-2">
            <button type="button" className="btn btn-sm w-full" onClick={() => setRoleDialog({ open: true, templateKey: null })}>
              <Plus size={13} />
              新增角色
            </button>
          </div>
        </div>

        {/* role detail */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          {!currentRole || !draft ? (
            <EmptyState icon={<UsersRound size={18} />} title="这个团队还没有角色" description="新增一个角色，或从内置模板开始。" action={<button type="button" className="btn btn-sm btn-primary" onClick={() => setRoleDialog({ open: true, templateKey: null })}>新增角色</button>} />
          ) : (
            <>
              <div className="shrink-0 border-b border-border px-5 pb-0 pt-3.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="flex min-w-0 items-start gap-3">
                    <RoleGlyph roleKey={currentRole.template_key} size={20} framed className="mt-0.5 !h-9 !w-9" />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="truncate text-[16px] font-semibold tracking-[-0.015em] text-text">{currentRole.name}</h2>
                        <Badge tone="neutral">v{currentRole.version}</Badge>
                        <Badge tone={currentRole.bound ? 'success' : 'warn'}>{currentRole.bound ? '已绑定' : '未绑定'}</Badge>
                        {dirty && <Badge tone="accent">有未保存修改</Badge>}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11.5px] text-text-faint">
                        <span>{currentRole.title || currentRole.template_key}</span>
                        <span>·</span>
                        <span>{currentTeam?.name}</span>
                        <span>·</span>
                        <span>模板 {currentRole.template_key}</span>
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button type="button" className="btn btn-sm" onClick={() => void copyRole()} disabled={busy === 'copy'}>
                      <Copy size={13} />
                      复制角色
                    </button>
                    <button type="button" className="btn btn-sm btn-danger" onClick={() => setDeleteOpen(true)}>
                      <Trash2 size={13} />
                      删除
                    </button>
                    <button type="button" className="btn btn-sm btn-primary" onClick={() => void save()} disabled={!dirty || saving}>
                      {saving ? <InlineLoading label="保存中" /> : (<><Save size={13} />保存修改</>)}
                    </button>
                  </div>
                </div>

                <div className="mt-2.5 flex items-center gap-0.5 overflow-x-auto" role="tablist" aria-label="角色配置视图">
                  {TABS.map((item) => {
                    const Icon = item.icon
                    return (
                      <button
                        key={item.key}
                        type="button"
                        role="tab"
                        aria-selected={tab === item.key}
                        data-active={tab === item.key}
                        onClick={() => setTab(item.key)}
                        className="tab h-9"
                      >
                        <Icon size={13} />
                        {item.label}
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="scroll-area min-h-0 flex-1">
                <div className="mx-auto max-w-[860px] space-y-4 px-5 py-4">
                  {saveError && <ErrorState compact title="无法保存角色" message={saveError} />}

                  {tab === 'config' && (
                    <>
                      <section className="panel overflow-hidden">
                        <div className="panel-head">
                          <h3 className="panel-title">角色身份</h3>
                          <span className="text-[11px] text-text-faint">名称、职责与描述用于在任务与成果中识别角色</span>
                        </div>
                        <div className="grid grid-cols-2 gap-3 px-4 py-4">
                          <div>
                            <label className="label" htmlFor="rd-name">角色名称</label>
                            <input id="rd-name" className="input" value={draft.name} onChange={(e) => patchDraft({ name: e.target.value })} maxLength={120} />
                          </div>
                          <div>
                            <label className="label" htmlFor="rd-title">职责标题</label>
                            <input id="rd-title" className="input" value={draft.title} onChange={(e) => patchDraft({ title: e.target.value })} />
                          </div>
                          <div className="col-span-2">
                            <label className="label" htmlFor="rd-desc">职责说明</label>
                            <textarea id="rd-desc" className="textarea" rows={2} value={draft.description} onChange={(e) => patchDraft({ description: e.target.value })} />
                          </div>
                        </div>
                      </section>

                      <section className="panel overflow-hidden">
                        <div className="panel-head">
                          <h3 className="panel-title">模型与账号绑定</h3>
                          <button
                            type="button"
                            className="btn btn-xs"
                            disabled={!draft.provider_id && !draft.account_id && !draft.model_id}
                            onClick={() => patchDraft({ provider_id: null, account_id: null, model_id: null })}
                          >
                            清除绑定
                          </button>
                        </div>
                        <div className="space-y-3 px-4 py-4">
                          <div className="grid grid-cols-3 gap-3">
                            <div>
                              <label className="label" htmlFor="rd-provider">平台</label>
                              <select
                                id="rd-provider"
                                className="select"
                                value={draft.provider_id ?? ''}
                                onChange={(e) => patchDraft({ provider_id: e.target.value ? Number(e.target.value) : null, account_id: null, model_id: null })}
                              >
                                <option value="">未绑定</option>
                                {providers.map((p) => (
                                  <option key={p.id} value={p.id}>{p.display_name}{p.enabled ? '' : '（已停用）'}</option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <label className="label" htmlFor="rd-account">账号</label>
                              <select
                                id="rd-account"
                                className="select"
                                value={draft.account_id ?? ''}
                                disabled={!draft.provider_id}
                                onChange={(e) => {
                                  const value = e.target.value ? Number(e.target.value) : null
                                  patchDraft({ account_id: value })
                                }}
                              >
                                <option value="">{draft.provider_id ? '选择账号…' : '先选择平台'}</option>
                                {accountOptions.map((a) => (
                                  <option key={a.id} value={a.id}>{a.label} · {a.status}</option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <label className="label" htmlFor="rd-model">模型</label>
                              <select
                                id="rd-model"
                                className="select"
                                value={draft.model_id ?? ''}
                                disabled={!draft.provider_id}
                                onChange={(e) => patchDraft({ model_id: e.target.value ? Number(e.target.value) : null })}
                              >
                                <option value="">{draft.provider_id ? '选择模型…' : '先选择平台'}</option>
                                {(provider?.models || []).map((m) => (
                                  <option key={m.id} value={m.id}>{m.model_key}{m.available ? '' : '（不可用）'}</option>
                                ))}
                              </select>
                            </div>
                          </div>
                          {draft.provider_id && accountOptions.length === 0 && (
                            <div className="rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft px-3 py-2 text-[11.5px] text-warn">
                              该平台还没有账号。请先到「平台与账号」新增账号，或为角色选择其他平台。
                            </div>
                          )}
                          {provider && provider.models.length === 0 && (
                            <div className="rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft px-3 py-2 text-[11.5px] text-warn">
                              该平台还没有模型记录。请先到「平台与账号」刷新模型或手动添加模型。
                            </div>
                          )}
                          <div className="grid grid-cols-2 gap-3">
                            <div>
                              <label className="label" htmlFor="rd-reasoning">推理等级</label>
                              <select id="rd-reasoning" className="select" value={draft.reasoning_level} onChange={(e) => patchDraft({ reasoning_level: e.target.value })}>
                                {Array.from(new Set(['low', 'medium', 'high', ...(provider?.models.find((m) => m.id === draft.model_id)?.reasoning_levels || [])])).map((v) => (
                                  <option key={v} value={v}>{REASONING_LABEL[v] || v}（{v}）</option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <div className="label">绑定状态</div>
                              <div className="flex h-8 items-center gap-2 rounded-[6px] border border-border bg-bg px-2.5 text-[12px] text-text-muted">
                                {currentRole.bound ? (
                                  <>
                                    <span className="h-1.5 w-1.5 rounded-full bg-success" />
                                    <span className="truncate">{currentRole.provider_name} · {currentRole.account_label} · {currentRole.model_key}</span>
                                  </>
                                ) : (
                                  <>
                                    <span className="h-1.5 w-1.5 rounded-full bg-warn" />
                                    未绑定：任务执行前必须完成绑定
                                  </>
                                )}
                              </div>
                            </div>
                          </div>
                        </div>
                      </section>

                      <RoleCurrentTask role={currentRole} tasks={tasks} onOpenTask={(t) => { setSelectedTaskId(t.id); setInspectorOpen(true) }} />
                    </>
                  )}

                  {tab === 'prompt' && (
                    <section className="panel overflow-hidden">
                      <div className="panel-head">
                        <div className="flex items-center gap-2">
                          <h3 className="panel-title">系统提示词</h3>
                          <span className="text-[11px] text-text-faint">每次任务执行时真实发送给模型</span>
                        </div>
                        <div className="flex items-center gap-2">
                          <CopyButton text={draft.system_prompt} label="复制提示词" />
                          {templateForRole && (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => {
                                if (templateForRole.system_prompt === draft.system_prompt) return
                                patchDraft({ system_prompt: templateForRole.system_prompt, note: `恢复为模板 ${templateForRole.template_key} 的提示词` })
                              }}
                              disabled={templateForRole.system_prompt === draft.system_prompt}
                              title="把提示词编辑区恢复为内置模板原文（保存前不会生效）"
                            >
                              <RotateCcw size={12} />
                              恢复模板原文
                            </button>
                          )}
                        </div>
                      </div>
                      <div className="px-4 py-4">
                        <textarea
                          className="textarea mono text-[12px] leading-[1.7]"
                          rows={20}
                          value={draft.system_prompt}
                          onChange={(e) => patchDraft({ system_prompt: e.target.value })}
                          spellCheck={false}
                          aria-label="系统提示词"
                        />
                        <div className="hint flex flex-wrap justify-between gap-2">
                          <span>
                            {draft.system_prompt.length} 字
                            {templateForRole && (
                              <>
                                {' '}· 模板原文 {templateForRole.system_prompt.length} 字 ·{' '}
                                {templateForRole.system_prompt === draft.system_prompt ? '当前与模板一致' : '已自定义（保存后生成新版本）'}
                              </>
                            )}
                          </span>
                          <span>提示词更改会记录到版本历史，可随时恢复旧版本。</span>
                        </div>
                        {templateForRole && (
                          <details className="mt-3 rounded-[6px] border border-border bg-bg px-3 py-2">
                            <summary className="cursor-pointer select-none text-[12px] font-medium text-text-muted hover:text-text">
                              查看内置模板原文（{templateForRole.name}）
                            </summary>
                            <pre className="mt-2 max-h-[260px] overflow-auto whitespace-pre-wrap break-words font-sans text-[12px] leading-relaxed text-text-muted">
                              {templateForRole.system_prompt}
                            </pre>
                          </details>
                        )}
                      </div>
                    </section>
                  )}

                  {tab === 'permissions' && (
                    <>
                      <section className="panel overflow-hidden">
                        <div className="panel-head">
                          <h3 className="panel-title">操作权限</h3>
                          <span className="text-[11px] text-text-faint">控制角色能否改文件、跑命令与审批</span>
                        </div>
                        <div className="grid grid-cols-3 gap-2 px-4 py-4">
                          {[
                            { key: 'edit_files', label: '修改项目文件', desc: '允许在授权路径内写入与修改文件' },
                            { key: 'run_commands', label: '运行命令', desc: '允许执行任务中配置的验证命令' },
                            { key: 'can_approve', label: '审批与裁决', desc: '允许在规划或审计中给出通过/返工结论' },
                          ].map((item) => (
                            <label key={item.key} className={clsx('flex cursor-pointer items-start gap-2 rounded-[6px] border px-3 py-2.5', draft.permissions[item.key] ? 'border-accent/40 bg-accent-soft' : 'border-border bg-bg')}>
                              <input
                                type="checkbox"
                                className="checkbox mt-0.5"
                                checked={!!draft.permissions[item.key]}
                                onChange={(e) => patchDraft({ permissions: { ...draft.permissions, [item.key]: e.target.checked } })}
                              />
                              <span>
                                <span className="block text-[12px] font-medium text-text">{item.label}</span>
                                <span className="mt-0.5 block text-[11px] leading-relaxed text-text-muted">{item.desc}</span>
                                <span className="mono mt-1 block text-[10px] text-text-faint">{item.key}</span>
                              </span>
                            </label>
                          ))}
                        </div>
                      </section>

                      <section className="panel overflow-hidden">
                        <div className="panel-head">
                          <h3 className="panel-title">允许使用的工具</h3>
                          <span className="text-[11px] text-text-faint">{draft.allowed_tools.length} / {ALL_TOOLS.length} 已选择</span>
                        </div>
                        <div className="grid grid-cols-2 gap-x-4 gap-y-2 px-4 py-4 sm:grid-cols-3">
                          {ALL_TOOLS.map((tool) => (
                            <label key={tool} className="flex cursor-pointer items-center gap-2 text-[12px] text-text-muted hover:text-text">
                              <input
                                type="checkbox"
                                className="checkbox"
                                checked={draft.allowed_tools.includes(tool)}
                                onChange={(e) =>
                                  patchDraft({
                                    allowed_tools: e.target.checked
                                      ? Array.from(new Set([...draft.allowed_tools, tool]))
                                      : draft.allowed_tools.filter((t) => t !== tool),
                                  })
                                }
                              />
                              <span className="truncate">{TOOL_LABELS[tool] || tool}</span>
                              <code className="mono ml-auto text-[10px] text-text-faint">{tool}</code>
                            </label>
                          ))}
                        </div>
                      </section>

                      <section className="panel overflow-hidden">
                        <div className="panel-head">
                          <h3 className="panel-title">预算与并发</h3>
                          <span className="text-[11px] text-text-faint">按每次任务执行与调度器并发限制生效</span>
                        </div>
                        <div className="grid grid-cols-2 gap-4 px-4 py-4">
                          <div>
                            <label className="label" htmlFor="rd-budget">单任务预算上限（credits）</label>
                            <input id="rd-budget" className="input" type="number" min={0} step="0.5" value={draft.budget_limit} onChange={(e) => patchDraft({ budget_limit: e.target.value })} placeholder="留空表示不限制" />
                            <p className="hint">任务消耗达到该值会被暂停并标记为「额度不足」，需要你调整预算或分工。</p>
                          </div>
                          <div>
                            <label className="label" htmlFor="rd-concurrency">最大并发任务数</label>
                            <input id="rd-concurrency" className="input" type="number" min={1} max={16} step={1} value={draft.max_concurrency} onChange={(e) => patchDraft({ max_concurrency: e.target.value })} />
                            <p className="hint">同一角色最多同时执行的任务数（1–16）。调度器还会检查账号并发与写入路径冲突。</p>
                          </div>
                        </div>
                      </section>
                    </>
                  )}

                  {tab === 'versions' && (
                    <section className="panel overflow-hidden">
                      <div className="panel-head">
                        <div className="flex items-center gap-2">
                          <h3 className="panel-title">版本历史</h3>
                          <span className="text-[11px] text-text-faint">每次保存、复制与恢复都会生成不可变快照</span>
                        </div>
                        <span className="text-[11px] text-text-faint">当前 v{currentRole.version}</span>
                      </div>
                      {versionsQuery.isLoading ? (
                        <div className="p-4"><InlineLoading label="读取版本历史…" /></div>
                      ) : versionsQuery.isError ? (
                        <div className="p-4"><ErrorState compact title="无法读取版本历史" message={errorMessage(versionsQuery.error)} onRetry={() => void versionsQuery.refetch()} /></div>
                      ) : !versionsQuery.data?.versions.length ? (
                        <div className="px-4 py-6 text-center text-[12px] text-text-faint">尚无历史版本。</div>
                      ) : (
                        <div className="divide-y divide-border">
                          {versionsQuery.data.versions.map((version) => {
                            const snap = version.snapshot || {}
                            const isCurrent = version.version === currentRole.version
                            return (
                              <div key={version.id} className="px-4 py-3">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <div className="flex items-center gap-2">
                                    <span className="mono rounded-[4px] bg-bg-elev2 px-1.5 py-0.5 text-[11px] font-semibold text-text">v{version.version}</span>
                                    {isCurrent && <Badge tone="accent">当前版本</Badge>}
                                    <span className="text-[12px] text-text">{version.note || '未填写说明'}</span>
                                  </div>
                                  <div className="flex items-center gap-2">
                                    <span className="text-[11px] text-text-faint">{formatDateTime(version.created_at)}</span>
                                    {!isCurrent && (
                                      <button type="button" className="btn btn-xs" onClick={() => setRestoreVersion(version)}>
                                        <RotateCcw size={11} />
                                        恢复此版本
                                      </button>
                                    )}
                                  </div>
                                </div>
                                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-faint">
                                  <span>名称：{snap.name}</span>
                                  <span>推理：{snap.reasoning_level}</span>
                                  <span>模型：{snap.model_id ? `#${snap.model_id}` : '未绑定'}</span>
                                  <span>预算：{snap.budget_limit ?? '不限'}</span>
                                  <span>并发：{snap.max_concurrency}</span>
                                </div>
                                <details className="mt-1.5 rounded-[5px] border border-border bg-bg px-2.5 py-1.5">
                                  <summary className="cursor-pointer select-none text-[11.5px] text-text-muted hover:text-text">查看该版本的提示词快照</summary>
                                  <pre className="mt-2 max-h-[220px] overflow-auto whitespace-pre-wrap break-words font-sans text-[11.5px] leading-relaxed text-text-muted">
                                    {snap.system_prompt}
                                  </pre>
                                </details>
                              </div>
                            )
                          })}
                        </div>
                      )}
                    </section>
                  )}

                  {tab !== 'versions' && draft.note !== undefined && (
                    <div className="text-[11px] text-text-faint">
                      保存时会自动记录一个新版本；提示词与绑定会完整进入快照。
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      <TeamCreateBridge open={teamDialogOpen} onClose={() => setTeamDialogOpen(false)} />
      <TemplatesBridge
        open={templatesOpen}
        onClose={() => setTemplatesOpen(false)}
        templates={templates}
        onUse={(tpl) => {
          setTemplatesOpen(false)
          setRoleDialog({ open: true, templateKey: tpl.template_key })
        }}
      />
      <RoleDialog
        open={roleDialog.open}
        onClose={() => setRoleDialog({ open: false, templateKey: null })}
        team={currentTeam}
        templates={templates}
        providers={providers}
        accounts={accounts}
        initialTemplateKey={roleDialog.templateKey}
        onCreated={(role) => {
          void queryClient.invalidateQueries({ queryKey: ['teams'] })
          setSelectedRoleId(role.id)
          if (currentTeam) setSearchParams({ team: String(currentTeam.id), role: String(role.id) }, { replace: true })
          setTab('config')
        }}
      />

      <ConfirmDialog open={deleteTeamOpen} title="删除未使用的团队？"
        description={`将删除「${currentTeam?.name}」及初始角色。项目需先在项目设置迁移。有计划、任务、运行或版本历史的团队会保留。`}
        confirmLabel="删除团队" tone="danger" loading={busy === 'delete-team'}
        onCancel={() => setDeleteTeamOpen(false)} onConfirm={() => void removeTeam()} />
      <ConfirmDialog
        open={deleteOpen}
        title="删除这个角色？"
        description={
          currentRole
            ? `将从「${currentTeam?.name}」中删除角色「${currentRole.name}」，其版本历史也会一并删除。仍被未结束任务使用的角色无法删除；已有历史任务会保留，但会失去角色关联。`
            : ''
        }
        confirmLabel="删除角色"
        tone="danger"
        loading={busy === 'delete'}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => void removeRole()}
      />

      <ConfirmDialog
        open={!!restoreVersion}
        title={restoreVersion ? `恢复到 v${restoreVersion.version}？` : ''}
        description={
          restoreVersion
            ? `当前配置（v${currentRole?.version}）会保留在版本历史中。恢复操作会把名称、提示词、绑定、工具、权限、预算与并发整体回滚到 v${restoreVersion.version}，并记录为一个新版本。`
            : ''
        }
        confirmLabel="恢复并生成新版本"
        loading={busy === 'restore'}
        onCancel={() => setRestoreVersion(null)}
        onConfirm={() => void doRestore()}
      />
    </div>
  )
}

function RoleCurrentTask({ role, tasks, onOpenTask }: { role: Role; tasks: Task[]; onOpenTask: (task: Task) => void }) {
  const task = currentTaskForRole(role.id, tasks)
  const finished = tasks.filter((t) => t.role_id === role.id && t.status === 'done').length
  return (
    <section className="panel overflow-hidden">
      <div className="panel-head">
        <h3 className="panel-title">当前任务与状态</h3>
        <span className="text-[11px] text-text-faint">历史上已完成 {finished} 个任务</span>
      </div>
      {!task ? (
        <div className="px-4 py-4 text-[12px] leading-relaxed text-text-muted">
          {role.bound ? '当前没有分配给该角色的活动任务，处于待命状态。' : '尚未绑定平台、账号和模型。绑定完成前，分配给该角色的任务会在预检阶段失败。'}
        </div>
      ) : (
        <div className="flex items-center gap-3 px-4 py-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="mono text-[11px] text-text-faint">T-{task.id}</span>
              <span className="truncate text-[12.5px] font-medium text-text">{task.title}</span>
            </div>
            <div className="mt-1 line-clamp-1 text-[11.5px] text-text-muted">{task.status_detail || task.goal}</div>
          </div>
          <button type="button" className="btn btn-sm shrink-0" onClick={() => onOpenTask(task)}>
            <Eye size={12} />
            查看任务
          </button>
        </div>
      )}
    </section>
  )
}

function TeamCreateBridge({ open, onClose }: { open: boolean; onClose: () => void }) {
  return <TeamDialog open={open} onClose={onClose} />
}

function TemplatesBridge({
  open,
  onClose,
  templates,
  onUse,
}: {
  open: boolean
  onClose: () => void
  templates: RoleTemplate[]
  onUse: (template: RoleTemplate) => void
}) {
  const [activeKey, setActiveKey] = useState<string | null>(null)
  useEffect(() => {
    if (open) setActiveKey(templates[0]?.template_key ?? null)
  }, [open, templates])
  const active = templates.find((t) => t.template_key === activeKey) ?? templates[0] ?? null
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="内置角色模板"
      description="模板是真实可执行的系统提示词与默认权限。你可以在创建角色时选择模板并继续编辑，所有修改都会进入版本历史。"
      className="max-w-[880px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
          {active && (
            <button type="button" className="btn btn-primary" onClick={() => onUse(active)}>
              <Plus size={13} />
              用「{active.name}」模板新增角色
            </button>
          )}
        </>
      }
    >
      <div className="grid min-h-[420px] grid-cols-[220px_minmax(0,1fr)] gap-4">
        <div className="space-y-1">
          {templates.map((tpl) => (
            <button
              key={tpl.template_key}
              type="button"
              onClick={() => setActiveKey(tpl.template_key)}
              className={clsx(
                'flex w-full items-start gap-2.5 rounded-[6px] border px-2.5 py-2 text-left transition-colors',
                active?.template_key === tpl.template_key ? 'border-accent/40 bg-accent-soft' : 'border-transparent hover:bg-bg-hover',
              )}
            >
              <RoleGlyph roleKey={tpl.template_key} size={15} className="mt-0.5" />
              <span className="min-w-0">
                <span className="block truncate text-[12.5px] font-medium text-text">{tpl.name}</span>
                <span className="mt-0.5 block truncate text-[11px] text-text-faint">{tpl.title}</span>
              </span>
            </button>
          ))}
        </div>
        {active ? (
          <div className="scroll-area max-h-[56vh] rounded-[8px] border border-border bg-bg p-4">
            <div className="flex items-start gap-3">
              <RoleGlyph roleKey={active.template_key} size={18} framed />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-[14px] font-semibold text-text">{active.name}</h3>
                  <span className="mono text-[11px] text-text-faint">{active.template_key}</span>
                </div>
                <p className="mt-1 text-[12px] leading-relaxed text-text-muted">{active.description}</p>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap gap-2 text-[11px]">
              <span className="badge bg-bg-elev2 text-text-muted">推理 {REASONING_LABEL[active.reasoning_level] || active.reasoning_level}</span>
              <span className="badge bg-bg-elev2 text-text-muted">并发 {active.max_concurrency}</span>
              <span className="badge bg-bg-elev2 text-text-muted">预算 {active.budget_limit ?? '不限'}</span>
              {active.allowed_tools.map((tool) => (
                <span key={tool} className="badge bg-bg-elev2 text-text-faint">{TOOL_LABELS[tool] || tool}</span>
              ))}
            </div>
            <div className="mt-4">
              <div className="eyebrow mb-2 flex items-center justify-between">
                <span>系统提示词原文</span>
                <CopyButton text={active.system_prompt} label="复制" className="!h-6 !text-[11px]" />
              </div>
              <pre className="whitespace-pre-wrap break-words rounded-[6px] border border-border bg-bg-elev2 px-3 py-3 font-sans text-[12px] leading-relaxed text-text-muted">
                {active.system_prompt}
              </pre>
            </div>
          </div>
        ) : (
          <div className="flex items-center justify-center text-[12px] text-text-faint">没有可用的角色模板。</div>
        )}
      </div>
    </Modal>
  )
}
