import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  Circle,
  CircleAlert,
  Clock3,
  FilePlus2,
  FolderGit2,
  FolderPlus,
  ShieldCheck,
  Sparkles,
  UsersRound,
} from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../lib/store'
import { useAccounts, useDashboard, useProjects, useTeams } from '../lib/queries'
import { api, errorMessage } from '../lib/api'
import { EmptyState, ErrorState, LoadingBlock, TaskStatusBadge } from '../components/ui/primitives'
import { RoleGlyph } from '../components/RoleGlyph'
import { formatRelative } from '../lib/format'
import type { Task } from '../lib/types'

function SetupPanel() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { openGlobalDialog, toast } = useAppState()
  const { data: teams = [] } = useTeams()
  const { data: projects = [] } = useProjects()
  const { data: accounts = [] } = useAccounts()
  const [creating, setCreating] = useState(false)

  const hasTeam = teams.length > 0
  const hasProject = projects.length > 0

  const quickTeam = async () => {
    const mock = accounts.find((a) => a.is_mock && a.status === "active")
    if (!mock) return
    setCreating(true)
    try {
      const roleKeys = ['architect', 'art_director', 'developer', 'qa', 'reviewer', 'release_engineer']
      await api.createTeam({
        name: '默认交付组',
        description: '由模拟账号驱动的初始团队，可离线体验完整交付流程。',
        bindings: roleKeys.map((template_key) => ({
          template_key,
          provider_id: mock.provider_id,
          account_id: mock.id,
        })),
      })
      await queryClient.invalidateQueries({ queryKey: ['teams'] })
      await queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      toast('success', '团队已创建', '六个内置角色已绑定到模拟账号，可在「AI 团队」里继续调整。')
    } catch (err) {
      toast('error', '创建团队失败', errorMessage(err))
    } finally {
      setCreating(false)
    }
  }

  const steps = [
    {
      n: 1,
      title: '组建 AI 团队',
      done: hasTeam,
      icon: UsersRound,
      body: hasTeam ? `${teams.length} 个团队已就绪，${teams[0].roles.length} 个角色可分配。` : '先连接账号，再为每个角色选择平台与模型。',
      action: hasTeam ? (
        <button type="button" className="btn btn-sm" onClick={() => navigate('/team')}>
          查看团队
        </button>
      ) : (
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn btn-sm btn-primary" onClick={() => openGlobalDialog('new-team')}>
            创建团队
          </button>
          <button type="button" className="btn btn-sm" onClick={() => navigate('/providers')}>连接账号</button>
          {accounts.some(a => a.is_mock && a.status === 'active') && (
          <button type="button" className="btn btn-sm" onClick={() => void quickTeam()} disabled={creating}>
            {creating ? '创建中…' : '用模拟账号快速开始'}
          </button>)}
        </div>
      ),
    },
    {
      n: 2,
      title: '接入本地项目',
      done: hasProject,
      icon: FolderGit2,
      body: hasProject ? `已接入 ${projects.length} 个本地仓库，基准分支与工作区已记录。` : '选择一个本地 Git 仓库导入，或新建空目录并初始化 Git。',
      action: hasProject ? (
        <button type="button" className="btn btn-sm" onClick={() => navigate('/projects')}>
          打开项目
        </button>
      ) : (
        <button type="button" className="btn btn-sm btn-primary" onClick={() => openGlobalDialog('new-project')}>
          添加本地项目
        </button>
      ),
    },
    {
      n: 3,
      title: '生成并确认任务计划',
      done: false,
      icon: Sparkles,
      body: hasTeam && hasProject ? '在项目工作台描述目标，架构师会拆分任务并等待你确认后开始执行。' : '完成前两步后，就可以把需求交给团队拆解。',
      action: (
        <button
          type="button"
          className="btn btn-sm"
          disabled={!hasTeam || !hasProject}
          onClick={() => {
            if (projects[0]) {
              navigate(`/projects?plan=1&project=${projects[0].id}`)
            }
          }}
        >
          生成任务计划
        </button>
      ),
    },
  ]

  return (
    <section className="panel overflow-hidden">
      <div className="flex items-center justify-between gap-4 border-b border-border px-5 py-3.5">
        <div>
          <h2 className="text-[14px] font-semibold tracking-[-0.01em] text-text">开始第一次交付</h2>
          <p className="mt-0.5 text-[12px] text-text-muted">三步搭起本地优先的 AI 开发团队。所有数据都保存在这台电脑上。</p>
        </div>
        <span className="eyebrow hidden sm:inline">QUICK START</span>
      </div>
      <div className="grid grid-cols-3 divide-x divide-border">
        {steps.map((step) => {
          const Icon = step.icon
          return (
            <div key={step.n} className="flex min-h-[168px] flex-col px-5 py-4">
              <div className="flex items-center gap-2">
                <span
                  className={clsx(
                    'flex h-6 w-6 items-center justify-center rounded-[6px] border text-[11px] font-semibold',
                    step.done ? 'border-[color-mix(in_srgb,var(--success)_35%,transparent)] bg-success-soft text-success' : 'border-border bg-bg-elev2 text-text-muted',
                  )}
                >
                  {step.done ? <CheckCircle2 size={13} /> : String(step.n).padStart(2, '0')}
                </span>
                <Icon size={14} className="text-text-faint" />
                <span className="text-[12.5px] font-semibold text-text">{step.title}</span>
              </div>
              <p className="mt-2.5 flex-1 text-[12px] leading-relaxed text-text-muted">{step.body}</p>
              <div className="mt-3">{step.action}</div>
            </div>
          )
        })}
      </div>
    </section>
  )
}

function AttentionRow({ task, onOpen }: { task: Task; onOpen: (task: Task) => void }) {
  const isApproval = task.status === 'awaiting_approval'
  return (
    <div className="row-hover flex items-center gap-3 px-4 py-2.5">
      <span
        className={clsx(
          'flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] border',
          isApproval ? 'border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft text-warn' : 'border-[color-mix(in_srgb,var(--danger)_30%,transparent)] bg-danger-soft text-danger',
        )}
      >
        {isApproval ? <ShieldCheck size={13} /> : <CircleAlert size={13} />}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="mono text-[11px] text-text-faint">T-{task.id}</span>
          <span className="truncate text-[12.5px] font-medium text-text">{task.title}</span>
        </div>
        <div className="mt-0.5 truncate text-[11.5px] text-text-muted">{task.status_detail || task.project_name}</div>
      </div>
      <div className="hidden shrink-0 items-center gap-2 md:flex">
        <TaskStatusBadge status={task.status} />
      </div>
      <button type="button" className="btn btn-sm shrink-0" onClick={() => onOpen(task)}>
        {isApproval ? '去审批' : '查看'}
        <ArrowRight size={12} />
      </button>
    </div>
  )
}

export function DashboardPage() {
  const navigate = useNavigate()
  const {
    setSelectedTaskId,
    setSelectedProjectId,
    setInspectorOpen,
    setInspectorTab,
    openGlobalDialog,
    selectedProjectId,
    wsStatus,
  } = useAppState()
  const dashboard = useDashboard()
  const { data: projects = [] } = useProjects()

  const data = dashboard.data
  const openTask = (task: Task, tab: 'context' | 'runs' = 'context') => {
    setSelectedProjectId(task.project_id)
    setSelectedTaskId(task.id)
    setInspectorOpen(true)
    setInspectorTab(task.status === 'awaiting_approval' ? 'runs' : tab)
    navigate('/tasks')
  }

  const currentProject = projects.find((p) => p.id === selectedProjectId) ?? projects[0] ?? null

  if (dashboard.isLoading) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-[1320px] px-6 py-5">
          <LoadingBlock label="正在汇总团队与任务状态…" rows={6} />
        </div>
      </div>
    )
  }

  if (dashboard.isError || !data) {
    return (
      <div className="h-full overflow-y-auto p-6">
        <ErrorState
          title="无法读取控制中心数据"
          message={errorMessage(dashboard.error)}
          onRetry={() => void dashboard.refetch()}
        />
      </div>
    )
  }

  const needsSetup = data.counts.projects === 0
  const attention = data.attention || []
  const recentTasks = data.recent_tasks || []
  const draftPlans = data.draft_plans || []

  return (
    <div className="scroll-area h-full">
      <div className="mx-auto max-w-[1320px] space-y-4 px-5 py-4 lg:px-6 lg:py-5">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-[20px] font-semibold tracking-[-0.025em] text-text">控制中心</h1>
              <span className="badge badge-accent">
                <span className={clsx('h-1.5 w-1.5 rounded-full', wsStatus === 'online' ? 'bg-success' : 'bg-warn')} />
                {wsStatus === 'online' ? '实时同步' : wsStatus === 'connecting' ? '连接中' : '重连中'}
              </span>
            </div>
            <p className="mt-1 text-[12.5px] text-text-muted">
              {currentProject ? (
                <>
                  当前项目 <span className="font-medium text-text">{currentProject.name}</span>
                  <span className="mx-1.5 text-text-faint">/</span>
                  {currentProject.base_branch}
                </>
              ) : (
                '本地优先的 AI 团队工作台'
              )}
              <span className="mx-1.5 text-text-faint">·</span>
              {data.active_runs > 0 ? `${data.active_runs} 个任务正在执行` : '调度器空闲，没有运行中的任务'}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {currentProject && (
              <button type="button" className="btn btn-primary" onClick={() => navigate('/workbench')}>继续开发</button>
            )}
            <button type="button" className="btn" onClick={() => openGlobalDialog('new-task')}>
              <FilePlus2 size={14} />
              新建任务
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!currentProject || !currentProject.team_id}
              title={!currentProject ? '先添加本地项目' : !currentProject.team_id ? '项目尚未关联团队' : '描述目标，让架构师生成任务计划'}
              onClick={() => {
                if (currentProject) {
                  setSelectedProjectId(currentProject.id)
                  navigate('/projects?plan=1')
                }
              }}
            >
              <Sparkles size={14} />
              生成任务计划
            </button>
          </div>
        </div>

        {needsSetup && <SetupPanel />}

        <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-2">
          <div className="min-w-0 space-y-4">
            <section className="panel col-span-12 overflow-hidden lg:col-span-7">
              <div className="panel-head">
                <h2 className="panel-title">最近项目</h2>
                <button type="button" className="flex items-center gap-1 text-[11.5px] text-text-muted hover:text-text" onClick={() => navigate('/projects')}>
                  全部项目
                  <ArrowUpRight size={12} />
                </button>
              </div>
              {projects.length === 0 ? (
                <EmptyState
                  icon={<FolderGit2 size={17} />}
                  title="还没有本地项目"
                  description="导入一个已有 Git 仓库，或新建空目录，QuotaForge 会为每个任务创建隔离工作区。"
                  action={
                    <button type="button" className="btn btn-sm btn-primary" onClick={() => openGlobalDialog('new-project')}>
                      <FolderPlus size={13} />
                      添加本地项目
                    </button>
                  }
                  className="!py-7"
                />
              ) : (
                <div className="overflow-x-auto">
                  <table className="qf-table">
                    <thead>
                      <tr>
                        <th>项目</th>
                        <th>分支</th>
                        <th>任务</th>
                        <th>最近更新</th>
                        <th className="w-8" />
                      </tr>
                    </thead>
                    <tbody>
                      {projects.slice(0, 4).map((project) => {
                        const counts = project.counts || {}
                        return (
                          <tr
                            key={project.id}
                            className="cursor-pointer"
                            onClick={() => {
                              if (project.id !== selectedProjectId) setSelectedTaskId(null)
                              setSelectedProjectId(project.id)
                              navigate('/workbench')
                            }}
                          >
                            <td>
                              <div className="flex items-center gap-2">
                                <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent/80" />
                                <span className="max-w-[200px] truncate font-medium text-text">{project.name}</span>
                                {project.team_name && <span className="hidden truncate text-[11px] text-text-faint xl:inline">{project.team_name}</span>}
                              </div>
                            </td>
                            <td>
                              <span className="mono inline-flex items-center gap-1 text-[11.5px] text-text-muted">
                                <FolderGit2 size={11} className="text-text-faint" />
                                {project.base_branch}
                              </span>
                            </td>
                            <td className="mono text-[11.5px] text-text-muted">
                              {counts.tasks_by_status?.running || counts.tasks_by_status?.auditing ? (
                                <span className="text-accent-strong">{counts.tasks_total ?? 0} 个 · 运行中</span>
                              ) : (
                                `${counts.tasks_total ?? 0} 个`
                              )}
                            </td>
                            <td className="whitespace-nowrap text-[11.5px] text-text-faint">{formatRelative(project.updated_at)}</td>
                            <td className="text-right">
                              <ArrowRight size={13} className="text-text-faint" />
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
          <div className="min-w-0 space-y-4">
            <section className="panel col-span-12 overflow-hidden lg:col-span-7">
              <div className="panel-head">
                <div className="flex items-center gap-2">
                  <h2 className="panel-title">待你处理</h2>
                  {attention.length > 0 && <span className="badge badge-warn">{attention.length}</span>}
                </div>
                <button type="button" className="flex items-center gap-1 text-[11.5px] text-text-muted hover:text-text" onClick={() => navigate('/tasks?focus=attention')}>
                  全部任务
                  <ArrowUpRight size={12} />
                </button>
              </div>
              {attention.length === 0 ? (
                <EmptyState
                  icon={<ShieldCheck size={17} />}
                  title="没有等待你审批或处理的异常"
                  description="需要人工确认的任务、额度不足与阻塞任务会优先出现在这里。"
                  className="!py-8"
                />
              ) : (
                <div className="divide-y divide-border">
                  {attention.slice(0, 5).map((task) => (
                    <AttentionRow key={task.id} task={task} onOpen={(t) => openTask(t)} />
                  ))}
                </div>
              )}
            </section>
          </div>
        </div>
        <details className="mt-4">
          <summary className="cursor-pointer py-2 text-[13px] font-medium text-text-muted">当前任务与待确认计划</summary>
            <section className="panel col-span-12 overflow-hidden lg:col-span-7">
              <div className="panel-head">
                <h2 className="panel-title">当前任务</h2>
                <div className="flex items-center gap-3 text-[11.5px] text-text-muted">
                  {draftPlans.length > 0 && (
                    <button
                      type="button"
                      className="flex items-center gap-1 text-warn hover:text-text"
                      onClick={() => {
                        const plan = draftPlans[0]
                        setSelectedProjectId(plan.project_id)
                        navigate('/projects?plan=review')
                      }}
                    >
                      <CircleAlert size={12} />
                      {draftPlans.length} 份计划待确认
                    </button>
                  )}
                  <button type="button" className="flex items-center gap-1 hover:text-text" onClick={() => navigate('/tasks')}>
                    查看看板
                    <ArrowUpRight size={12} />
                  </button>
                </div>
              </div>
              {recentTasks.length === 0 ? (
                <EmptyState
                  icon={<Activity size={17} />}
                  title="还没有任务"
                  description="生成一份任务计划，或直接新建任务交给团队执行。"
                  action={
                    <button type="button" className="btn btn-sm btn-primary" onClick={() => openGlobalDialog('new-task')}>
                      新建任务
                    </button>
                  }
                  className="!py-7"
                />
              ) : (
                <div className="overflow-x-auto">
                  <table className="qf-table">
                    <thead>
                      <tr>
                        <th className="w-[70px]">编号</th>
                        <th>任务</th>
                        <th>执行者</th>
                        <th>状态</th>
                        <th>更新时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {recentTasks.slice(0, 6).map((task) => (
                        <tr key={task.id} className="cursor-pointer" onClick={() => openTask(task)}>
                          <td className="mono text-[11.5px] text-text-faint">T-{task.id}</td>
                          <td>
                            <div className="max-w-[260px] truncate font-medium text-text">{task.title}</div>
                            <div className="mt-0.5 max-w-[260px] truncate text-[11px] text-text-faint">{task.project_name}</div>
                          </td>
                          <td>
                            <span className="flex items-center gap-1.5 text-[12px] text-text-muted">
                              <RoleGlyph roleKey={task.role_template_key} size={12} />
                              {task.role_name || task.role_hint || '未分配'}
                            </span>
                          </td>
                          <td>
                            <TaskStatusBadge status={task.status} />
                          </td>
                          <td className="whitespace-nowrap">
                            <span className="flex items-center gap-1 text-[11.5px] text-text-faint">
                              <Clock3 size={11} />
                              {formatRelative(task.updated_at)}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
        </details>
      </div>
    </div>
  )
}
