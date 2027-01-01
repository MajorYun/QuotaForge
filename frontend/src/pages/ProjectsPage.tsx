import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Check,
  Clock3,
  Eye,
  FileCode2,
  FileDiff,
  FilePlus2,
  FolderGit2,
  FolderOpen,
  FolderPlus,
  GitBranch,
  GitCommitHorizontal,
  History,
  Layers,
  Pencil,
  Plus,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  UsersRound,
  X,
} from 'lucide-react'
import clsx from 'clsx'
import {
  useProject,
  useProjectPlans,
  useProjectTasks,
  useProjects,
  useTasks,
  useTeams,
} from '../lib/queries'
import { useAppState } from '../lib/store'
import { api, errorMessage } from '../lib/api'
import { isDesktop, revealPath } from '../lib/desktop'
import type { Plan, Project, ProjectDetail as ProjectDetailType, Task } from '../lib/types'
import {
  EmptyState,
  ErrorState,
  InlineLoading,
  LoadingBlock,
  TaskStatusBadge,
  Badge,
} from '../components/ui/primitives'
import { ConfirmDialog, Modal } from '../components/ui/Modal'
import { TaskEditDialog } from '../components/dialogs/TaskEditDialog'
import { PlanDialog } from '../components/dialogs/PlanDialog'
import { RoleGlyph } from '../components/RoleGlyph'
import { CopyButton } from '../components/CopyButton'
import { DiffStatBar, diffSummary } from '../components/DiffView'
import {
  artifactKindLabel,
  basename,
  dirname,
  formatBytes,
  formatDateTime,
  formatRelative,
  middleTruncate,
  shortSha,
} from '../lib/format'
import { isActiveTask, isEditableTask } from '../lib/taskUtils'

import { ProjectRules } from './ProjectRules'

type TabKey = 'overview' | 'tasks' | 'plans' | 'settings'

const TABS: Array<{ key: TabKey; label: string; icon: typeof Eye }> = [
  { key: 'overview', label: '概览', icon: Eye },
  { key: 'tasks', label: '任务', icon: Layers },
  { key: 'plans', label: '计划与交付', icon: History },
  { key: 'settings', label: '项目设置', icon: Settings2 },
]

function PlanTaskRow({
  task,
  onOpen,
  onEdit,
}: {
  task: Task
  onOpen: () => void
  onEdit: () => void
}) {
  return (
    <div className="row-hover flex items-start gap-3 px-4 py-2.5">
      <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-[5px] border border-border bg-bg-elev2">
        <RoleGlyph roleKey={task.role_template_key} size={13} />
      </div>
      <div className="min-w-0 flex-1">
        <button type="button" className="block w-full text-left" onClick={onOpen}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="mono text-[11px] text-text-faint">T-{task.id}</span>
            <span className="text-[12.5px] font-medium text-text">{task.title}</span>
            <TaskStatusBadge status={task.status} />
          </div>
          <p className="mt-0.5 line-clamp-2 text-[11.5px] leading-relaxed text-text-muted">{task.goal || task.description || '未填写目标'}</p>
        </button>
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-text-faint">
          <span>{task.role_name || task.role_hint || '未分配角色'}</span>
          {task.depends_on.length > 0 && <span>· 依赖 {task.depends_on.map((d) => `T-${d}`).join('、')}</span>}
          {task.allowed_paths.map((p) => (
            <code key={p} className="inline-code text-[10.5px]">
              {p}
            </code>
          ))}
          {task.budget_limit !== null && task.budget_limit !== undefined && <span>· 预算 {task.budget_limit}</span>}
        </div>
      </div>
      <button type="button" className="btn btn-sm shrink-0" onClick={onEdit} title="修改任务定义">
        <Pencil size={12} />
        编辑
      </button>
    </div>
  )
}

export function ProjectsPage() {
  const {
    selectedProjectId,
    setSelectedProjectId,
    selectedTaskId,
    setSelectedTaskId,
    setInspectorOpen,
    setInspectorTab,
    openGlobalDialog,
    toast,
  } = useAppState()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const { data: projects = [], isLoading: projectsLoading } = useProjects()
  const { data: teams = [] } = useTeams()
  const { data: allProjectTasks = [] } = useTasks()

  const projectId = selectedProjectId
  const projectQuery = useProject(projectId)
  const { data: projectTasks = [] } = useProjectTasks(projectId)
  const { data: plans = [] } = useProjectPlans(projectId)

  const [tab, setTab] = useState<TabKey>('overview')
  const [planOpen, setPlanOpen] = useState(false)
  const [selectedPlanId, setSelectedPlanId] = useState<number | null>(null)
  const [taskQuery, setTaskQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [taskDialog, setTaskDialog] = useState<{ task: Task | null; afterPlanTask?: boolean } | null>(null)
  const [confirmPlan, setConfirmPlan] = useState<Plan | null>(null)
  const [rejectPlan, setRejectPlan] = useState<Plan | null>(null)
  const [planBusy, setPlanBusy] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const handledParams = useRef(new Set<string>())
  const project = projectQuery.data ?? null

  const team = project?.team_id ? teams.find((t) => t.id === project.team_id) ?? null : null

  // URL deep-links: ?project=ID, ?plan=1 (open generator), ?plan=review (open plan tab)
  useEffect(() => {
    const pid = Number(searchParams.get('project') || 0)
    if (pid && pid !== selectedProjectId) setSelectedProjectId(pid)
  }, [searchParams, selectedProjectId, setSelectedProjectId])

  useEffect(() => {
    if (!project) return
    const planParam = searchParams.get('plan')
    if (!planParam) return
    if (planParam === '1' && !handledParams.current.has(`plan:${project.id}`)) {
      handledParams.current.add(`plan:${project.id}`)
      setPlanOpen(true)
      const next = new URLSearchParams(searchParams)
      next.delete('plan')
      setSearchParams(next, { replace: true })
    } else if (planParam === 'review' && !handledParams.current.has(`review:${project.id}`)) {
      handledParams.current.add(`review:${project.id}`)
      setTab('plans')
      const next = new URLSearchParams(searchParams)
      next.delete('plan')
      setSearchParams(next, { replace: true })
    }
  }, [project, searchParams, setSearchParams])

  // Keep the plan selection valid as plans are added or refreshed.
  useEffect(() => {
    if (!plans.length) {
      setSelectedPlanId(null)
      return
    }
    if (selectedPlanId === null || !plans.some((p) => p.id === selectedPlanId)) {
      setSelectedPlanId((plans.find((p) => p.status === 'draft') ?? plans[0]).id)
    }
  }, [plans, selectedPlanId])

  const selectedPlan = plans.find((p) => p.id === selectedPlanId) ?? plans[0] ?? null
  const draftPlans = plans.filter((p) => p.status === 'draft')
  const mergedHistory = useMemo(
    () => projectTasks.filter((t) => t.merged_at).sort((a, b) => (b.merged_at || '').localeCompare(a.merged_at || '')),
    [projectTasks],
  )
  const activeTasks = useMemo(
    () => projectTasks.filter((t) => isActiveTask(t.status) || ['awaiting_approval', 'blocked', 'quota_exceeded', 'rework', 'paused'].includes(t.status)),
    [projectTasks],
  )

  const filteredTasks = useMemo(() => {
    const q = taskQuery.trim().toLowerCase()
    return projectTasks.filter((task) => {
      if (statusFilter !== 'all') {
        if (statusFilter === 'active' && !['running', 'auditing'].includes(task.status)) return false
        else if (statusFilter === 'attention' && !['awaiting_approval', 'blocked', 'quota_exceeded', 'failed'].includes(task.status)) return false
        else if (!['active', 'attention'].includes(statusFilter) && task.status !== statusFilter) return false
      }
      if (!q) return true
      return `${task.id} ${task.title} ${task.goal} ${task.role_name || ''} ${task.status}`.toLowerCase().includes(q)
    })
  }, [projectTasks, taskQuery, statusFilter])

  const invalidateProject = async (id: number) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['project', id] }),
      queryClient.invalidateQueries({ queryKey: ['projects'] }),
      queryClient.invalidateQueries({ queryKey: ['project-tasks', id] }),
      queryClient.invalidateQueries({ queryKey: ['plans', id] }),
      queryClient.invalidateQueries({ queryKey: ['tasks'] }),
      queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      queryClient.invalidateQueries({ queryKey: ['artifacts', id] }),
    ])
  }

  const openTask = (task: Task, tabKey: 'context' | 'runs' | 'outputs' = 'context') => {
    setSelectedTaskId(task.id)
    setInspectorOpen(true)
    setInspectorTab(tabKey)
  }

  const openInCollab = (task: Task) => {
    setSelectedTaskId(task.id)
    setInspectorOpen(true)
    navigate('/collab')
  }

  const handleOpenFolder = async () => {
    if (!project) return
    const ok = await revealPath(project.path)
    if (!ok) {
      toast(
        'info',
        isDesktop ? '无法打开资源管理器' : '请在桌面应用中打开本地文件夹',
        isDesktop ? '系统未能启动资源管理器，可复制项目路径手动打开。' : '浏览器预览无法访问本地文件系统，路径已可复制；打包后的桌面端会调用原生资源管理器。',
      )
    }
  }

  const runPlanDecision = async (decision: 'confirm' | 'reject') => {
    const target = decision === 'confirm' ? confirmPlan : rejectPlan
    if (!target || !project) return
    setPlanBusy(true)
    try {
      const updated = decision === 'confirm' ? await api.confirmPlan(target.id) : await api.rejectPlan(target.id)
      await invalidateProject(project.id)
      setSelectedPlanId(updated.id)
      if (decision === 'confirm') {
        toast('success', '计划已确认，任务进入调度队列', `${updated.tasks.length} 个任务已转为待执行；可在「任务」或「协作台」观察执行。`)
      } else {
        toast('info', '计划已驳回', '对应草稿任务已取消，未执行任何改动。')
      }
      setConfirmPlan(null)
      setRejectPlan(null)
    } catch (err) {
      toast('error', decision === 'confirm' ? '确认计划失败' : '驳回计划失败', errorMessage(err))
    } finally {
      setPlanBusy(false)
    }
  }

  const handleDelete = async () => {
    if (!project) return
    setDeleting(true)
    try {
      const id = project.id
      await api.deleteProject(id)
      await queryClient.invalidateQueries({ queryKey: ['projects'] })
      await queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      const next = projects.find((p) => p.id !== id)
      setSelectedProjectId(next?.id ?? null)
      setDeleteOpen(false)
      toast('success', '项目记录已移除', '本地代码与 Git 仓库未被删除。')
      if (!next) navigate('/projects')
    } catch (err) {
      toast('error', '无法移除项目', errorMessage(err))
    } finally {
      setDeleting(false)
    }
  }

  if (projectsLoading) {
    return <LoadingBlock label="正在读取本地项目…" rows={6} />
  }

  if (!projects.length) {
    return (
      <div className="flex h-full items-center justify-center">
        <EmptyState
          icon={<FolderGit2 size={20} />}
          title="还没有本地项目"
          description="选择一个本地 Git 仓库导入，或新建空目录并初始化 Git。QuotaForge 会记录基准分支，为每个任务创建隔离 worktree，只有经你批准才合并回基准分支。"
          action={
            <>
              <button type="button" className="btn btn-primary" onClick={() => openGlobalDialog('new-project')}>
                <FolderPlus size={14} />
                添加本地项目
              </button>
              <button type="button" className="btn" onClick={() => navigate('/team')}>
                先配置 AI 团队
              </button>
            </>
          }
          className="max-w-[560px]"
        />
      </div>
    )
  }

  if (projectQuery.isLoading) {
    return (
      <div className="flex h-full flex-col">
        <div className="flex h-[52px] shrink-0 items-center gap-2 border-b border-border px-5">
          <InlineLoading label="读取项目详情…" />
        </div>
        <LoadingBlock rows={6} />
      </div>
    )
  }

  if (projectQuery.isError || !project) {
    return <ErrorState title="无法读取项目" message={errorMessage(projectQuery.error)} onRetry={() => void projectQuery.refetch()} />
  }

  const git = project.git || {}
  const counts = project.counts || {}
  const byStatus = counts.tasks_by_status || {}

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* project header */}
      <div className="shrink-0 border-b border-border bg-bg px-5 pt-3.5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-[18px] font-semibold tracking-[-0.02em] text-text">{project.name}</h1>
              <Badge tone={project.source === 'import' ? 'info' : 'accent'}>{project.source === 'import' ? '本地仓库' : '新建仓库'}</Badge>
              {project.status === 'archived' && <Badge tone="neutral">已归档</Badge>}
              {project.team_name ? (
                <button type="button" className="badge badge-violet hover:brightness-110" onClick={() => navigate(`/team?team=${project.team_id}`)}>
                  <UsersRound size={11} />
                  {project.team_name}
                </button>
              ) : (
                <button type="button" className="badge badge-warn" onClick={() => setTab('settings')}>
                  未关联团队
                </button>
              )}
            </div>
            <div className="mt-1.5 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-text-muted">
              <span className="mono inline-flex min-w-0 items-center gap-1.5 text-[11.5px]" title={project.path}>
                <FolderGit2 size={12} className="shrink-0 text-text-faint" />
                <span className="max-w-[360px] truncate">{project.path}</span>
              </span>
              <button type="button" className="inline-flex items-center gap-1 text-[11.5px] text-text-muted hover:text-text" onClick={() => void handleOpenFolder()} title={isDesktop ? '在资源管理器中打开' : '桌面端可打开系统资源管理器'}>
                <FolderOpen size={12} />
                打开文件夹
              </button>
              <CopyButton text={project.path} iconOnly label="复制项目路径" onResult={(ok) => ok && toast('success', '项目路径已复制')} />
            </div>
          </div>
          <div className="flex flex-wrap shrink-0 items-center gap-2">
            <button type="button" className="btn btn-sm" onClick={() => setTaskDialog({ task: null })}>
              <FilePlus2 size={13} />
              新建任务
            </button>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setPlanOpen(true)} title={!project.team_id ? '请先为项目关联团队' : '生成任务计划'}>
              <Sparkles size={13} />
              生成任务计划
            </button>
          </div>
        </div>

        <div className="mt-2.5 flex items-center gap-0.5 overflow-x-auto" role="tablist" aria-label="项目视图">
          {TABS.map((item) => {
            const Icon = item.icon
            const count = item.key === 'tasks' ? projectTasks.length : item.key === 'plans' ? draftPlans.length : 0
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
                {item.key === 'tasks' && <span className="mono text-[10.5px] text-text-faint">{count}</span>}
                {item.key === 'plans' && count > 0 && <span className="badge badge-warn h-[17px] px-1.5 text-[10px]">{count} 待确认</span>}
              </button>
            )
          })}
        </div>
      </div>

      {/* project body */}
      <div className={tab === 'settings' ? 'scroll-area min-h-0 flex-1' : 'min-h-0 flex-1 overflow-hidden'}>
        {tab === 'overview' && (
          <div className="scroll-area h-full">
            <div className="mx-auto max-w-[1220px] space-y-4 px-5 py-4">
              {/* git status strip */}
              <section className="panel overflow-hidden">
                <div className="grid grid-cols-2 divide-x divide-border lg:grid-cols-4">
                  <div className="px-4 py-3">
                    <div className="eyebrow flex items-center gap-1.5"><GitBranch size={11} /> 当前分支</div>
                    <div className="mono mt-1.5 truncate text-[13.5px] font-medium text-text">{git.branch || '—'}</div>
                    <div className="mt-0.5 text-[11px] text-text-faint">基准分支 {project.base_branch}</div>
                  </div>
                  <div className="px-4 py-3">
                    <div className="eyebrow flex items-center gap-1.5"><GitCommitHorizontal size={11} /> HEAD 提交</div>
                    <div className="mono mt-1.5 truncate text-[13.5px] font-medium text-text">{shortSha(git.commit)}</div>
                    <div className="mt-0.5 text-[11px] text-text-faint">
                      {git.dirty ? '工作区有未提交改动' : '工作区干净'} · {git.branches?.length ?? project.branches.length} 个分支
                    </div>
                  </div>
                  <div className="px-4 py-3">
                    <div className="eyebrow">任务概况</div>
                    <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[12.5px] text-text">
                      <span className="mono font-medium">{counts.tasks_total ?? projectTasks.length}</span> 个任务
                      <span className="text-text-faint">·</span>
                      <span className={clsx((byStatus.running || 0) + (byStatus.auditing || 0) > 0 && 'text-accent-strong')}>
                        {(byStatus.running || 0) + (byStatus.auditing || 0)} 运行中
                      </span>
                      <span className="text-text-faint">·</span>
                      <span className={clsx((byStatus.awaiting_approval || 0) > 0 && 'text-warn')}>{byStatus.awaiting_approval || 0} 待审批</span>
                    </div>
                    <div className="mt-0.5 text-[11px] text-text-faint">
                      完成 {byStatus.done || 0} · 阻塞 / 额度不足 {(byStatus.blocked || 0) + (byStatus.quota_exceeded || 0)}
                    </div>
                  </div>
                  <div className="px-4 py-3">
                    <div className="eyebrow">隔离工作区</div>
                    <div className="mt-1.5 text-[12.5px] text-text">
                      <span className="mono font-medium">{project.worktrees.length}</span> 个 worktree
                    </div>
                    <button type="button" className="mt-0.5 text-left text-[11px] text-text-faint hover:text-text" onClick={() => setTab('tasks')}>
                      成果 {counts.artifacts ?? 0} 项 · 查看任务列表 →
                    </button>
                  </div>
                </div>
                {git.error && <div className="border-t border-border bg-danger-soft px-4 py-2 text-[11.5px] text-danger">Git 状态读取失败：{git.error}</div>}
              </section>

              {draftPlans.length > 0 && (
                <section className="flex flex-wrap items-center gap-3 rounded-[8px] border border-[color-mix(in_srgb,var(--warn)_34%,transparent)] bg-warn-soft px-4 py-3">
                  <Sparkles size={15} className="shrink-0 text-warn" />
                  <div className="min-w-0 flex-1">
                    <div className="text-[12.5px] font-semibold text-text">{draftPlans.length} 份任务计划等待你确认</div>
                    <div className="mt-0.5 line-clamp-1 text-[11.5px] text-text-muted">
                      {draftPlans[0].summary || draftPlans[0].requirement}
                    </div>
                  </div>
                  <button type="button" className="btn btn-sm shrink-0" onClick={() => { setSelectedPlanId(draftPlans[0].id); setTab('plans') }}>
                    审阅计划
                    <ArrowRight size={12} />
                  </button>
                </section>
              )}

              <div className="grid grid-cols-12 gap-4">
                <section className="panel col-span-12 overflow-hidden xl:col-span-7">
                  <div className="panel-head">
                    <h2 className="panel-title">当前工作</h2>
                    <span className="text-[11px] text-text-faint">执行中、待审批与阻塞</span>
                  </div>
                  {activeTasks.length === 0 ? (
                    <EmptyState
                      icon={<Activity size={17} />}
                      title="当前没有进行中的工作"
                      description="确认任务计划或新建任务后，调度器会自动开始执行，进度会出现在这里。"
                      action={
                        <button type="button" className="btn btn-sm" onClick={() => setTab('tasks')}>
                          查看全部任务
                        </button>
                      }
                      className="!py-7"
                    />
                  ) : (
                    <div className="divide-y divide-border">
                      {activeTasks.slice(0, 6).map((task) => (
                        <div key={task.id} className="row-hover flex items-center gap-3 px-4 py-2.5">
                          <button type="button" className="flex min-w-0 flex-1 items-center gap-2.5 text-left" onClick={() => openTask(task, task.status === 'awaiting_approval' ? 'runs' : 'context')}>
                            <RoleGlyph roleKey={task.role_template_key} size={15} />
                            <span className="min-w-0 flex-1">
                              <span className="flex items-center gap-2">
                                <span className="mono text-[11px] text-text-faint">T-{task.id}</span>
                                <span className="truncate text-[12.5px] font-medium text-text">{task.title}</span>
                              </span>
                              <span className="mt-0.5 block truncate text-[11.5px] text-text-muted">{task.status_detail || task.goal}</span>
                            </span>
                          </button>
                          <TaskStatusBadge status={task.status} />
                          <button type="button" className="btn btn-icon shrink-0" onClick={() => openInCollab(task)} title="在协作台打开">
                            <ArrowUpRight size={14} />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </section>

                <section className="panel col-span-12 overflow-hidden xl:col-span-5">
                  <div className="panel-head">
                    <h2 className="panel-title">最近成果</h2>
                    <button type="button" className="text-[11.5px] text-text-muted hover:text-text" onClick={() => navigate('/artifacts')}>
                      成果中心 →
                    </button>
                  </div>
                  <ProjectArtifactsPreview projectId={project.id} onOpen={(id) => navigate(`/artifacts?artifact=${id}`)} />
                </section>
              </div>

              <div className="grid grid-cols-12 gap-4">
                <section className="panel col-span-12 overflow-hidden xl:col-span-7">
                  <div className="panel-head">
                    <h2 className="panel-title">历史交付</h2>
                    <span className="text-[11px] text-text-faint">已批准并合并到 {project.base_branch}</span>
                  </div>
                  {mergedHistory.length === 0 ? (
                    <div className="px-4 py-6 text-center text-[12px] text-text-faint">
                      还没有已合并的交付。任务需要依次通过验证、审计与人工批准。
                    </div>
                  ) : (
                    <div className="divide-y divide-border/70">
                      {mergedHistory.slice(0, 8).map((task) => (
                        <button
                          key={task.id}
                          type="button"
                          className="row-hover flex w-full items-center gap-2.5 px-4 py-2.5 text-left"
                          onClick={() => openTask(task, 'outputs')}
                        >
                          <TaskStatusBadge status={task.status} />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-[12.5px] font-medium text-text" title={task.title}>{task.title}</span>
                            <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[10.5px] text-text-faint">
                              <span className="mono">T-{task.id}</span>
                              <span>{task.role_name || task.role_hint || '未分配'}</span>
                              <span>· 合并提交 <span className="mono">{shortSha(task.merge_commit)}</span></span>
                              <span>· {formatDateTime(task.merged_at)}</span>
                            </span>
                          </span>
                          <ArrowRight size={12} className="shrink-0 text-text-faint" />
                        </button>
                      ))}
                    </div>
                  )}
                </section>

                <section className="panel col-span-12 overflow-hidden xl:col-span-5">
                  <div className="panel-head">
                    <h2 className="panel-title">隔离工作区</h2>
                    <span className="text-[11px] text-text-faint">每个运行任务独立 worktree</span>
                  </div>
                  {project.worktrees.length === 0 ? (
                    <div className="px-4 py-6 text-center text-[12px] leading-relaxed text-text-faint">
                      还没有任务工作区。任务开始执行时会自动在 <code className="inline-code">.quotaforge/worktrees/</code> 下创建隔离分支。
                    </div>
                  ) : (
                    <div className="max-h-[236px] divide-y divide-border/70 overflow-y-auto">
                      {project.worktrees.slice(0, 8).map((wt, i) => (
                        <div key={`${wt.path || wt.worktree || i}`} className="flex items-center gap-2.5 px-4 py-2">
                          <GitBranch size={12} className="shrink-0 text-text-faint" />
                          <span className="min-w-0 flex-1">
                            <span className="mono block truncate text-[11.5px] text-text">{wt.branch || '(detached)'}</span>
                            <span className="mono block truncate text-[10.5px] text-text-faint">{wt.path || wt.worktree || '—'}</span>
                          </span>
                          <span className="mono shrink-0 text-[10.5px] text-text-faint">{shortSha(wt.HEAD || wt.head)}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </section>
              </div>
            </div>
          </div>
        )}

        {tab === 'tasks' && (
          <div className="flex h-full flex-col">
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-5 py-2.5">
              <input
                className="input h-7 w-[240px] text-[12px]"
                placeholder="搜索任务标题、编号或执行角色…"
                value={taskQuery}
                onChange={(e) => setTaskQuery(e.target.value)}
                aria-label="搜索项目任务"
              />
              <select className="select h-7 w-[150px] text-[12px]" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="按状态筛选">
                <option value="all">全部状态</option>
                <option value="active">执行 / 审计中</option>
                <option value="attention">待审批 / 阻塞 / 失败</option>
                <option value="pending">等待执行</option>
                <option value="draft">待规划</option>
                <option value="rework">返工中</option>
                <option value="awaiting_approval">待审批</option>
                <option value="done">已完成</option>
                <option value="failed">失败</option>
                <option value="cancelled">已取消</option>
              </select>
              <span className="text-[11.5px] text-text-faint">
                {filteredTasks.length} / {projectTasks.length} 个任务
              </span>
              <div className="ml-auto flex items-center gap-2">
                <button type="button" className="btn btn-sm" onClick={() => navigate('/tasks')}>
                  看板与依赖图
                </button>
                <button type="button" className="btn btn-sm btn-primary" onClick={() => setTaskDialog({ task: null })}>
                  <Plus size={13} />
                  新建任务
                </button>
              </div>
            </div>
            <div className="scroll-area min-h-0 flex-1">
              {projectTasks.length === 0 ? (
                <EmptyState
                  icon={<Layers size={18} />}
                  title="项目中还没有任务"
                  description="先生成一份任务计划，或手动创建任务。每张任务卡片都会定义执行者、允许路径、验收标准和预算。"
                  action={
                    <>
                      <button type="button" className="btn btn-sm btn-primary" onClick={() => setPlanOpen(true)}>
                        <Sparkles size={13} />
                        生成任务计划
                      </button>
                      <button type="button" className="btn btn-sm" onClick={() => setTaskDialog({ task: null })}>
                        手动新建任务
                      </button>
                    </>
                  }
                />
              ) : filteredTasks.length === 0 ? (
                <EmptyState icon={<Layers size={18} />} title="没有匹配的任务" description="调整搜索词或状态筛选后再试。" />
              ) : (
                <table className="qf-table">
                  <thead>
                    <tr>
                      <th className="w-[58px]">编号</th>
                      <th>任务</th>
                      <th className="w-[120px]">执行角色</th>
                      <th className="w-[108px]">状态</th>
                      <th className="w-[70px]">依赖</th>
                      <th className="w-[58px]">重试</th>
                      <th className="w-[88px]">更新时间</th>
                      <th className="w-[68px]" />
                    </tr>
                  </thead>
                  <tbody>
                    {filteredTasks.map((task) => (
                      <tr key={task.id} data-selected={selectedTaskId === task.id} className="cursor-pointer" onClick={() => openTask(task)}>
                        <td className="mono whitespace-nowrap text-[11.5px] text-text-faint">T-{task.id}</td>
                        <td>
                          <div className="max-w-[420px] truncate font-medium text-text">{task.title}</div>
                          <div className="mt-0.5 max-w-[420px] truncate text-[11px] text-text-faint">{task.status_detail || task.goal}</div>
                        </td>
                        <td>
                          <div className="flex items-center gap-1.5 text-[12px] text-text-muted">
                            <RoleGlyph roleKey={task.role_template_key} size={12} />
                            <span className="truncate">{task.role_name || task.role_hint || '未分配'}</span>
                          </div>
                        </td>
                        <td><TaskStatusBadge status={task.status} /></td>
                        <td className="mono whitespace-nowrap text-[11px] text-text-faint">{task.depends_on.length ? task.depends_on.map((d) => `#${d}`).join(' ') : '—'}</td>
                        <td className="mono whitespace-nowrap text-[11.5px] text-text-muted">{task.retry_count} / {task.max_retries}</td>
                        <td className="whitespace-nowrap text-[11.5px] text-text-faint">{formatRelative(task.updated_at)}</td>
                        <td>
                          <div className="flex items-center justify-end gap-1" onClick={(e) => e.stopPropagation()}>
                            <button type="button" className="btn btn-icon h-6 w-6" title="在协作台打开" onClick={() => openInCollab(task)}>
                              <ArrowUpRight size={13} />
                            </button>
                            <button
                              type="button"
                              className="btn btn-icon h-6 w-6"
                              disabled={!isEditableTask(task.status)}
                              title={isEditableTask(task.status) ? '编辑任务定义或重新分配角色' : '当前状态不可编辑任务定义（仅待规划、待执行、返工、暂停、阻塞或失败状态可编辑）'}
                              onClick={() => setTaskDialog({ task })}
                            >
                              <Pencil size={12} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        )}

        {tab === 'plans' && (
          <div className="scroll-area h-full">
            <div className="mx-auto max-w-[1220px] space-y-4 px-5 py-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-[14px] font-semibold tracking-[-0.01em] text-text">任务计划</h2>
                  <p className="mt-0.5 text-[12px] text-text-muted">计划必须经你确认后才会把任务交给调度器；草稿任务不会执行，也不占用工作区。</p>
                </div>
                <button type="button" className="btn btn-sm btn-primary" onClick={() => setPlanOpen(true)}>
                  <Sparkles size={13} />
                  生成新计划
                </button>
              </div>

              {plans.length === 0 ? (
                <div className="panel">
                  <EmptyState
                    icon={<Sparkles size={18} />}
                    title="还没有任务计划"
                    description={
                      project.team_id
                        ? '用一句话描述要交付的目标，架构师会结合团队角色拆出任务、依赖、交付物和验收标准。'
                        : '项目尚未关联团队。请先到「项目设置」选择团队，再生成任务计划。'
                    }
                    action={
                      <button type="button" className="btn btn-sm btn-primary" onClick={() => setPlanOpen(true)} disabled={!project.team_id}>
                        生成任务计划
                      </button>
                    }
                  />
                </div>
              ) : (
                <div className="grid grid-cols-12 gap-4">
                  <aside className="col-span-12 space-y-2 lg:col-span-4 xl:col-span-3">
                    {plans.map((plan) => (
                      <button
                        key={plan.id}
                        type="button"
                        onClick={() => setSelectedPlanId(plan.id)}
                        className={clsx(
                          'block w-full rounded-[7px] border px-3 py-2.5 text-left transition-colors',
                          selectedPlan?.id === plan.id ? 'border-accent bg-accent-soft' : 'border-border bg-bg-elev hover:border-border-strong',
                        )}
                      >
                        <div className="flex items-center gap-2">
                          <span className="mono text-[11px] text-text-faint">计划 #{plan.id}</span>
                          <Badge tone={plan.status === 'draft' ? 'warn' : plan.status === 'confirmed' ? 'success' : 'neutral'}>
                            {plan.status === 'draft' ? '待确认' : plan.status === 'confirmed' ? '已确认' : '已驳回'}
                          </Badge>
                        </div>
                        <div className="mt-1 line-clamp-2 text-[12px] font-medium leading-snug text-text">{plan.requirement}</div>
                        <div className="mt-1.5 flex items-center gap-2 text-[11px] text-text-faint">
                          <span>{plan.tasks.length} 个任务</span>
                          <span>·</span>
                          <span>{plan.planner === 'llm' ? '模型规划' : '规则规划'}</span>
                          <span>·</span>
                          <span>{formatRelative(plan.created_at)}</span>
                        </div>
                      </button>
                    ))}
                  </aside>

                  {selectedPlan && (
                    <div className="col-span-12 space-y-4 lg:col-span-8 xl:col-span-9">
                      <section className="panel overflow-hidden">
                        <div className="panel-head">
                          <div className="flex min-w-0 items-center gap-2">
                            <h3 className="panel-title">计划 #{selectedPlan.id}</h3>
                            <Badge tone={selectedPlan.status === 'draft' ? 'warn' : selectedPlan.status === 'confirmed' ? 'success' : 'neutral'}>
                              {selectedPlan.status === 'draft' ? '等待确认' : selectedPlan.status === 'confirmed' ? '已确认并进入调度' : '已驳回'}
                            </Badge>
                            <span className="text-[11px] text-text-faint">
                              {selectedPlan.planner === 'llm' ? '由技术总监模型规划' : '由规则规划器生成'} · {formatDateTime(selectedPlan.created_at)}
                            </span>
                          </div>
                          {selectedPlan.status === 'draft' && (
                            <div className="flex shrink-0 gap-2">
                              <button type="button" className="btn btn-sm" onClick={() => setRejectPlan(selectedPlan)}>
                                <X size={13} />
                                驳回计划
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm btn-primary"
                                onClick={() => setConfirmPlan(selectedPlan)}
                                disabled={selectedPlan.tasks.length === 0}
                              >
                                <Check size={13} />
                                确认并开始执行
                              </button>
                            </div>
                          )}
                        </div>
                        <div className="space-y-3 px-4 py-3">
                          <div>
                            <div className="eyebrow mb-1">目标描述</div>
                            <p className="whitespace-pre-wrap break-words text-[12.5px] leading-relaxed text-text">{selectedPlan.requirement}</p>
                          </div>
                          {selectedPlan.summary && (
                            <div>
                              <div className="eyebrow mb-1">规划摘要</div>
                              <p className="whitespace-pre-wrap break-words text-[12px] leading-relaxed text-text-muted">{selectedPlan.summary}</p>
                            </div>
                          )}
                          {selectedPlan.warnings.length > 0 && (
                            <div className="rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft px-3 py-2 text-[11.5px] leading-relaxed text-warn">
                              {selectedPlan.warnings.map((w, i) => (
                                <div key={i}>· {w}</div>
                              ))}
                            </div>
                          )}
                          {selectedPlan.status === 'draft' && (
                            <p className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[11.5px] leading-relaxed text-text-muted">
                              确认前可以先「编辑」任意任务的角色、路径、验收标准与依赖。确认后，草稿任务会变为待执行，调度器按依赖、并发与路径冲突规则开始运行；未经你批准不会合并到 {project.base_branch}。
                            </p>
                          )}
                        </div>
                      </section>

                      <section className="panel overflow-hidden">
                        <div className="panel-head">
                          <h3 className="panel-title">任务分解</h3>
                          <span className="text-[11px] text-text-faint">{selectedPlan.tasks.length} 个任务 · 点击任意行在检查器查看</span>
                        </div>
                        {selectedPlan.tasks.length === 0 ? (
                          <div className="px-4 py-6 text-center text-[12px] text-text-faint">这份计划没有任务，无法确认。</div>
                        ) : (
                          <div className="divide-y divide-border">
                            {selectedPlan.tasks.map((task) => (
                              <PlanTaskRow
                                key={task.id}
                                task={task}
                                onOpen={() => openTask(task)}
                                onEdit={() => setTaskDialog({ task, afterPlanTask: true })}
                              />
                            ))}
                          </div>
                        )}
                      </section>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {tab === 'settings' && (
          <section className="panel mb-4 p-4">
            <h2 className="panel-title mb-3">项目规则</h2>
            <ProjectRules />
          </section>
        )}
        {tab === 'settings' && (
          <ProjectSettings
            project={project}
            teams={teams}
            onSaved={() => void invalidateProject(project.id)}
            onRequestDelete={() => setDeleteOpen(true)}
            toast={toast}
          />
        )}
      </div>

      <PlanDialog open={planOpen} onClose={() => setPlanOpen(false)} project={project} team={team} onGenerated={(plan) => { setSelectedPlanId(plan.id); setTab('plans') }} />

      <TaskEditDialog
        open={!!taskDialog}
        onClose={() => setTaskDialog(null)}
        projectId={project.id}
        task={taskDialog?.task ?? null}
        roles={team?.roles ?? []}
        allTasks={projectTasks}
        onSaved={(saved) => {
          void invalidateProject(project.id)
          if (taskDialog?.afterPlanTask) {
            setSelectedPlanId(saved.plan_id ?? selectedPlanId)
            setTab('plans')
          }
        }}
      />

      <ConfirmDialog
        open={!!confirmPlan}
        title="确认计划并开始执行"
        description={
          confirmPlan
            ? `将把 ${confirmPlan.tasks.length} 个草稿任务转为待执行，调度器会立即开始分配智能体。所有代码改动先进入隔离 worktree，只有经你批准才会合并到 ${project.base_branch}。`
            : ''
        }
        details={
          confirmPlan ? (
            <div className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[12px] text-text-muted">
              <div className="line-clamp-2 text-text">{confirmPlan.requirement}</div>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {Object.entries(
                  confirmPlan.tasks.reduce<Record<string, number>>((acc, t) => {
                    const key = t.role_name || t.role_hint || '未分配'
                    acc[key] = (acc[key] || 0) + 1
                    return acc
                  }, {}),
                ).map(([role, n]) => (
                  <span key={role} className="badge bg-bg-elev2 text-text-muted">
                    {role} × {n}
                  </span>
                ))}
              </div>
            </div>
          ) : undefined
        }
        confirmLabel="确认并开始执行"
        loading={planBusy}
        onCancel={() => setConfirmPlan(null)}
        onConfirm={() => void runPlanDecision('confirm')}
      />

      <ConfirmDialog
        open={!!rejectPlan}
        title="驳回这份计划？"
        description="驳回后，该计划下的草稿任务会被取消，不会执行任何任务或改动仓库。之后可以重新生成计划。"
        confirmLabel="驳回计划"
        tone="danger"
        loading={planBusy}
        onCancel={() => setRejectPlan(null)}
        onConfirm={() => void runPlanDecision('reject')}
      />

      <ConfirmDialog
        open={deleteOpen}
        title="从 QuotaForge 移除项目？"
        description={`将移除项目「${project.name}」在 QuotaForge 中的记录。本地文件与 Git 仓库不会被删除；如果项目仍有未结束的任务，后端会拒绝此操作。`}
        confirmLabel="移除项目记录"
        tone="danger"
        loading={deleting}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => void handleDelete()}
      />
    </div>
  )
}

function ProjectArtifactsPreview({ projectId, onOpen }: { projectId: number; onOpen: (id: number) => void }) {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [items, setItems] = useState<Array<{ id: number; path: string; kind: string; version: number; size: number; created_at: string }>>([])

  useEffect(() => {
    let active = true
    setLoading(true)
    api
      .projectArtifacts(projectId)
      .then((res) => {
        if (active) setItems(res.artifacts.slice(0, 5))
      })
      .catch((err) => {
        if (active) setError(errorMessage(err))
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [projectId])

  if (loading) return <div className="px-4 py-4"><InlineLoading label="读取成果…" /></div>
  if (error) return <div className="px-4 py-3 text-[11.5px] text-danger">读取成果失败：{error}</div>
  if (!items.length) {
    return <div className="px-4 py-6 text-center text-[12px] leading-relaxed text-text-faint">还没有成果产物。任务通过验证后，代码、文档与资源会登记在这里。</div>
  }
  return (
    <div className="divide-y divide-border/70">
      {items.map((art) => (
        <button key={art.id} type="button" className="row-hover flex w-full items-center gap-2.5 px-4 py-2 text-left" onClick={() => onOpen(art.id)}>
          {art.kind === 'art' ? <FileCode2 size={13} className="shrink-0 text-violet" /> : <FileDiff size={13} className="shrink-0 text-accent-strong" />}
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[12px] text-text" title={art.path}>{basename(art.path)}</span>
            <span className="mono block truncate text-[10.5px] text-text-faint">{dirname(art.path) || '根目录'} · v{art.version} · {formatBytes(art.size)}</span>
          </span>
          <span className="shrink-0 text-[10.5px] text-text-faint">{formatRelative(art.created_at)}</span>
        </button>
      ))}
    </div>
  )
}

function ProjectSettings({
  project,
  teams,
  onSaved,
  onRequestDelete,
  toast,
}: {
  project: ProjectDetailType
  teams: Array<{ id: number; name: string; roles: Array<{ id: number }> }>
  onSaved: () => void
  onRequestDelete: () => void
  toast: (kind: 'info' | 'success' | 'error' | 'warning', title: string, description?: string) => void
}) {
  const [name, setName] = useState(project.name)
  const [description, setDescription] = useState(project.description)
  const [teamId, setTeamId] = useState<number | ''>(project.team_id ?? '')
  const [baseBranch, setBaseBranch] = useState(project.base_branch)
  const [codeDir, setCodeDir] = useState(project.code_dir)
  const [artDir, setArtDir] = useState(project.art_dir)
  const [testCommand, setTestCommand] = useState(project.test_command || '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [statusBusy, setStatusBusy] = useState(false)

  useEffect(() => {
    setName(project.name)
    setDescription(project.description)
    setTeamId(project.team_id ?? '')
    setBaseBranch(project.base_branch)
    setCodeDir(project.code_dir)
    setArtDir(project.art_dir)
    setTestCommand(project.test_command || '')
    setError(null)
  }, [project.id, project.name, project.description, project.team_id, project.base_branch, project.code_dir, project.art_dir, project.test_command])

  const save = async () => {
    setError(null)
    if (!name.trim()) return setError('项目名称不能为空')
    if (codeDir.trim() === artDir.trim()) return setError('代码目录与美术资源目录不能相同')
    setSaving(true)
    try {
      await api.updateProject(project.id, {
        name: name.trim(),
        description: description.trim(),
        team_id: teamId || null,
        base_branch: baseBranch,
        code_dir: codeDir.trim() || 'src',
        art_dir: artDir.trim() || 'assets',
        test_command: testCommand.trim() || null,
      })
      onSaved()
      toast('success', '项目设置已保存', baseBranch !== project.base_branch ? `基准分支已切换为 ${baseBranch}` : undefined)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const toggleArchive = async () => {
    setStatusBusy(true)
    try {
      const next = project.status === 'archived' ? 'active' : 'archived'
      await api.updateProject(project.id, { status: next })
      onSaved()
      toast('success', next === 'archived' ? '项目已归档' : '项目已恢复为活跃', next === 'archived' ? '归档项目不会调度新任务。' : undefined)
    } catch (err) {
      toast('error', '更新项目状态失败', errorMessage(err))
    } finally {
      setStatusBusy(false)
    }
  }

  return (
    <div>
      <div className="mx-auto max-w-[820px] space-y-4 px-5 py-4">
        <section className="panel overflow-hidden">
          <div className="panel-head">
            <h2 className="panel-title">项目配置</h2>
            <span className="mono text-[11px] text-text-faint">{middleTruncate(project.path, 46)}</span>
          </div>
          <div className="space-y-4 px-4 py-4">
            {error && <ErrorState compact title="无法保存项目设置" message={error} />}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="label" htmlFor="ps-name">项目名称</label>
                <input id="ps-name" className="input" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
              </div>
              <div>
                <label className="label" htmlFor="ps-team">关联 AI 团队</label>
                <select id="ps-team" className="select" value={teamId} onChange={(e) => setTeamId(e.target.value ? Number(e.target.value) : '')}>
                  <option value="">不关联团队</option>
                  {teams.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}（{t.roles.length} 个角色）</option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className="label" htmlFor="ps-desc">项目说明</label>
              <textarea id="ps-desc" className="textarea" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className="label" htmlFor="ps-branch">基准分支</label>
                <input id="ps-branch" className="input mono text-[12px]" value={baseBranch} onChange={(e) => setBaseBranch(e.target.value)} list="ps-branches" spellCheck={false} />
                <datalist id="ps-branches">
                  {project.branches.map((b) => <option key={b} value={b} />)}
                </datalist>
              </div>
              <div>
                <label className="label" htmlFor="ps-code">代码目录</label>
                <input id="ps-code" className="input mono text-[12px]" value={codeDir} onChange={(e) => setCodeDir(e.target.value)} />
              </div>
              <div>
                <label className="label" htmlFor="ps-art">美术资源目录</label>
                <input id="ps-art" className="input mono text-[12px]" value={artDir} onChange={(e) => setArtDir(e.target.value)} />
              </div>
            </div>
            <div>
              <label className="label" htmlFor="ps-test">默认测试命令</label>
              <input id="ps-test" className="input mono text-[12px]" value={testCommand} onChange={(e) => setTestCommand(e.target.value)} placeholder="可选；仅作为项目默认值记录，不在此处执行" spellCheck={false} />
              <p className="hint">基准分支必须已存在于本地仓库；切换后会影响之后确认的计划与任务合并目标。</p>
            </div>
            <div className="flex justify-end">
              <button type="button" className="btn btn-primary" onClick={() => void save()} disabled={saving}>
                {saving ? '保存中…' : '保存项目设置'}
              </button>
            </div>
          </div>
        </section>

        <section className="panel overflow-hidden">
          <div className="panel-head">
            <h2 className="panel-title">状态与危险操作</h2>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
            <div>
              <div className="text-[12.5px] font-medium text-text">{project.status === 'archived' ? '项目已归档' : '项目处于活跃状态'}</div>
              <div className="mt-0.5 text-[11.5px] text-text-muted">归档后调度器不会再为该项目启动新任务；已有工作区与成果保留。</div>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => void toggleArchive()} disabled={statusBusy}>
              {project.status === 'archived' ? '恢复为活跃' : '归档项目'}
            </button>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            <div>
              <div className="text-[12.5px] font-medium text-danger">从 QuotaForge 移除项目记录</div>
              <div className="mt-0.5 text-[11.5px] text-text-muted">只删除应用内的项目记录；本地目录与 Git 仓库保持原样。存在未结束任务时后端会拒绝。</div>
            </div>
            <button type="button" className="btn btn-sm btn-danger" onClick={onRequestDelete}>
              <Trash2 size={13} />
              移除项目
            </button>
          </div>
        </section>
      </div>
    </div>
  )
}
