import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { useVirtualizer } from '@tanstack/react-virtual'
import clsx from 'clsx'
import {
  ArrowDown,
  ChevronDown,
  ChevronRight,
  CircleSlash,
  Copy,
  FolderGit2,
  GitBranch,
  MessagesSquare,
  Pause,
  Paperclip,
  Play,
  Plus,
  Search,
  Send,
  Square,
  UserCog,
  WifiOff,
  X,
} from 'lucide-react'
import {
  useProject,
  useProjectTasks,
  useProjects,
  useTask,
  useTasks,
  useTeams,
} from '../lib/queries'
import { useAppState } from '../lib/store'
import { api, errorMessage } from '../lib/api'
import { isDesktop, pickFiles } from '../lib/desktop'
import {
  SECTION_LABEL,
  canCancelTask,
  canPauseTask,
  canResumeTask,
  isActiveTask,
  isEditableTask,
  taskSection,
  type SectionKey,
} from '../lib/taskUtils'
import { TASK_STATUS_META, type Tone } from '../lib/status'
import { basename, formatClock, formatDuration, formatRelative, middleTruncate } from '../lib/format'
import type { Task, TaskDetail, TaskEvent } from '../lib/types'
import {
  EmptyState,
  ErrorState,
  InlineLoading,
  Spinner,
  TaskStatusBadge,
} from '../components/ui/primitives'
import { Modal } from '../components/ui/Modal'
import { RoleGlyph } from '../components/RoleGlyph'
import { EventItem } from '../components/EventItem'
import { CopyButton, copyText } from '../components/CopyButton'

const EVENT_FILTERS: Array<{ value: string; label: string }> = [
  { value: 'all', label: '全部事件' },
  { value: 'conversation', label: '消息与思考' },
  { value: 'tools', label: '工具调用' },
  { value: 'tests', label: '测试与审计' },
  { value: 'system', label: '状态与系统' },
  { value: 'alerts', label: '异常与告警' },
]

const SECTION_ORDER: SectionKey[] = ['needs_you', 'active', 'queued', 'blocked', 'closed']

const DOT_BG: Record<Tone, string> = {
  accent: 'bg-accent',
  success: 'bg-success',
  warn: 'bg-warn',
  danger: 'bg-danger',
  info: 'bg-info',
  violet: 'bg-violet',
  neutral: 'bg-text-faint',
  mock: 'bg-mock',
}

const ROLE_PATHS: Record<string, string[]> = {
  architect: ['docs/'],
  art_director: ['assets/'],
  developer: ['src/'],
  qa: ['tests/'],
  reviewer: ['docs/'],
  release_engineer: ['docs/'],
  custom: ['docs/'],
}

const ROLE_DELIVERABLES: Record<string, string[]> = {
  architect: ['docs/architecture.md'],
  art_director: ['assets/'],
  developer: ['src/'],
  qa: ['tests/'],
  reviewer: ['docs/review.md'],
  release_engineer: ['docs/release.md'],
  custom: ['docs/'],
}

const SYSTEM_TYPES = new Set([
  'task_status',
  'session',
  'log',
  'usage',
  'retry',
  'recovery',
  'scope_violation',
  'merge',
  'merge_conflict',
  'final',
  'approval',
  'approval_request',
])

function mergeEvents(prev: TaskEvent[], incoming: TaskEvent[]): TaskEvent[] {
  if (!incoming.length) return prev
  const map = new Map<number, TaskEvent>()
  for (const event of prev) map.set(event.id, event)
  let changed = false
  for (const event of incoming) {
    if (!map.has(event.id)) {
      map.set(event.id, event)
      changed = true
    }
  }
  if (!changed) return prev
  const merged = Array.from(map.values()).sort((a, b) => a.id - b.id)
  return merged.length > 3000 ? merged.slice(-3000) : merged
}

function eventCategory(event: TaskEvent): string {
  if (event.type === 'result' || event.type === 'thinking') return 'conversation'
  if (event.type === 'tool' || event.type === 'file_changed') return 'tools'
  if (event.type === 'test_result' || event.type === 'audit' || event.type === 'audit_error') return 'tests'
  if (SYSTEM_TYPES.has(event.type)) return 'system'
  return 'conversation'
}

function matchesEvent(event: TaskEvent, filter: string, query: string): boolean {
  if (filter === 'alerts') {
    if (!(event.level === 'error' || event.level === 'warning' || ['error', 'audit_error', 'merge_conflict', 'scope_violation'].includes(event.type))) return false
  } else if (filter !== 'all' && eventCategory(event) !== filter) {
    return false
  }
  const q = query.trim().toLowerCase()
  if (!q) return true
  const haystack = `${event.type} ${event.level} ${event.message} ${JSON.stringify(event.payload || {})}`.toLowerCase()
  return haystack.includes(q)
}

function pickDefaultTask(tasks: Task[]): Task | null {
  if (!tasks.length) return null
  const rank = (s: string) =>
    s === 'awaiting_approval' ? 0 : s === 'running' || s === 'auditing' ? 1 : s === 'blocked' || s === 'quota_exceeded' ? 2 : s === 'rework' || s === 'pending' ? 3 : s === 'paused' ? 4 : s === 'draft' ? 5 : 6
  return tasks.slice().sort((a, b) => rank(a.status) - rank(b.status) || b.updated_at.localeCompare(a.updated_at))[0]
}

export function CollabPage() {
  const {
    selectedProjectId,
    setSelectedProjectId,
    selectedTaskId,
    setSelectedTaskId,
    setInspectorOpen,
    toast,
    wsStatus,
    subscribeWs,
    activeTaskIds,
  } = useAppState()
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const { data: projects = [] } = useProjects()
  const projectQuery = useProject(selectedProjectId)
  const { data: projectTasks = [], isLoading: tasksLoading } = useProjectTasks(selectedProjectId)
  const { data: allTasks = [] } = useTasks()
  const { data: teams = [] } = useTeams()
  const taskQuery = useTask(selectedTaskId)

  const project = projectQuery.data ?? null
  const currentTask: TaskDetail | null = taskQuery.data ?? null
  const team = project?.team_id ? teams.find((t) => t.id === project.team_id) ?? null : null
  const projectMeta = projects.find((p) => p.id === selectedProjectId) ?? null

  const allTaskMap = useMemo(() => new Map(allTasks.map((t) => [t.id, t])), [allTasks])
  const selectedTaskProjectId = selectedTaskId !== null ? allTaskMap.get(selectedTaskId)?.project_id ?? null : null
  // Primitive signature so tab bookkeeping never loops on array/object identity changes.
  const projectMembershipSignature = useMemo(
    () => allTasks.map((t) => `${t.id}:${t.project_id}`).sort().join('|'),
    [allTasks],
  )

  const [openTaskIds, setOpenTaskIds] = useState<number[]>([])
  const [events, setEvents] = useState<TaskEvent[]>([])
  const [eventFilter, setEventFilter] = useState('all')
  const [eventSearch, setEventSearch] = useState('')
  const [autoScroll, setAutoScroll] = useState(() => {
    try {
      return localStorage.getItem('qf.collab.autoscroll') !== 'off'
    } catch {
      return true
    }
  })
  const [atBottom, setAtBottom] = useState(true)
  const [collapsed, setCollapsed] = useState<Set<SectionKey>>(() => new Set<SectionKey>(['closed']))
  const [composer, setComposer] = useState('')
  const [attachments, setAttachments] = useState<string[]>([])
  const [sending, setSending] = useState(false)
  const [composerError, setComposerError] = useState<string | null>(null)
  const [actionBusy, setActionBusy] = useState<string | null>(null)
  const [reassignOpen, setReassignOpen] = useState(false)
  const [reassignRoleId, setReassignRoleId] = useState<number | ''>('')
  const [reassignBusy, setReassignBusy] = useState(false)
  const [reassignError, setReassignError] = useState<string | null>(null)

  const parentRef = useRef<HTMLDivElement>(null)
  const eventsTaskIdRef = useRef<number | null>(null)
  const lastEventIdRef = useRef(0)
  const bufferRef = useRef<TaskEvent[]>([])
  const flushTimerRef = useRef<number | null>(null)
  const autoScrollRef = useRef(autoScroll)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const manualClosedRef = useRef(false)
  const prevWsStatusRef = useRef(wsStatus)
  const initializedProjectRef = useRef<number | null>(null)

  autoScrollRef.current = autoScroll

  // Default project.
  useEffect(() => {
    if (selectedProjectId === null && projects.length) setSelectedProjectId(projects[0].id)
  }, [projects, selectedProjectId, setSelectedProjectId])

  // If a task from another project becomes active (e.g. command palette), follow it.
  useEffect(() => {
    const projectId = currentTask?.project_id
    if (projectId && selectedProjectId !== null && projectId !== selectedProjectId) {
      setSelectedProjectId(projectId)
    }
  }, [currentTask?.project_id, selectedProjectId, setSelectedProjectId])

  // When switching project, reset tabs and selection if the current task isn't in the new project.
  useEffect(() => {
    if (initializedProjectRef.current === selectedProjectId) return
    const first = initializedProjectRef.current === null
    initializedProjectRef.current = selectedProjectId
    if (first) return
    manualClosedRef.current = false
    const selected = selectedTaskId !== null ? allTaskMap.get(selectedTaskId) : null
    if (selected && selected.project_id === selectedProjectId) return
    setOpenTaskIds([])
    setSelectedTaskId(null)
    setEvents([])
    eventsTaskIdRef.current = null
    setEventSearch('')
    setEventFilter('all')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedProjectId])

  // Auto-pick the most relevant task once per project when nothing is selected.
  useEffect(() => {
    if (selectedProjectId === null || selectedTaskId !== null || manualClosedRef.current) return
    if (tasksLoading) return
    const picked = pickDefaultTask(projectTasks)
    if (picked) setSelectedTaskId(picked.id)
  }, [projectTasks, tasksLoading, selectedTaskId, selectedProjectId, setSelectedTaskId])

  // Open tabs follow selection and project scope (primitive dependencies only).
  useEffect(() => {
    if (!selectedTaskId) return
    if (selectedTaskProjectId === null || selectedTaskProjectId !== selectedProjectId) return
    manualClosedRef.current = false
    setOpenTaskIds((prev) => (prev.includes(selectedTaskId) ? prev : [...prev, selectedTaskId]))
  }, [selectedTaskId, selectedTaskProjectId, selectedProjectId])

  useEffect(() => {
    if (!projectMembershipSignature && selectedProjectId === null) return
    setOpenTaskIds((prev) => {
      const next = prev.filter((id) => allTaskMap.get(id)?.project_id === selectedProjectId)
      return next.length === prev.length && next.every((v, i) => v === prev[i]) ? prev : next
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedProjectId, projectMembershipSignature])

  // Merge initial/cached task detail events and live events into one ordered list.
  useEffect(() => {
    if (!currentTask) {
      setEvents([])
      eventsTaskIdRef.current = null
      lastEventIdRef.current = 0
      return
    }
    if (eventsTaskIdRef.current !== currentTask.id) {
      eventsTaskIdRef.current = currentTask.id
      bufferRef.current = []
      setEvents(currentTask.events || [])
    } else {
      setEvents((prev) => mergeEvents(prev, currentTask.events || []))
    }
  }, [currentTask?.id, currentTask?.events])

  useEffect(() => {
    const list = events
    lastEventIdRef.current = list.length ? list[list.length - 1].id : 0
  }, [events])

  // Live event stream subscription. Incoming events are batched (~90ms) so bursts never thrash React.
  useEffect(() => {
    if (!selectedTaskId) return
    const unsubscribe = subscribeWs((message) => {
      if (message.type !== 'task_event') return
      const data = message.data || {}
      if (Number(data.task_id) !== selectedTaskId) return
      const event = data.event as TaskEvent | undefined
      if (!event) return
      bufferRef.current.push(event)
      if (flushTimerRef.current !== null) return
      flushTimerRef.current = window.setTimeout(() => {
        flushTimerRef.current = null
        const batch = bufferRef.current.splice(0)
        if (!batch.length) return
        if (eventsTaskIdRef.current === selectedTaskId) {
          setEvents((prev) => mergeEvents(prev, batch))
        }
      }, 90)
    })
    return () => {
      unsubscribe()
      if (flushTimerRef.current !== null) {
        window.clearTimeout(flushTimerRef.current)
        flushTimerRef.current = null
      }
      bufferRef.current = []
    }
  }, [selectedTaskId, subscribeWs])

  // After an offline gap, fetch missed events by cursor so the transcript has no holes.
  useEffect(() => {
    const previous = prevWsStatusRef.current
    prevWsStatusRef.current = wsStatus
    if (wsStatus !== 'online' || previous === 'online' || !selectedTaskId) return
    api
      .taskEvents(selectedTaskId, lastEventIdRef.current, 500)
      .then((res) => {
        if (eventsTaskIdRef.current === selectedTaskId && res.events.length) {
          setEvents((prev) => mergeEvents(prev, res.events))
        }
      })
      .catch(() => {
        /* the detail query invalidation will resync on reconnect */
      })
  }, [wsStatus, selectedTaskId])

  // Persist auto-scroll preference.
  useEffect(() => {
    try {
      localStorage.setItem('qf.collab.autoscroll', autoScroll ? 'on' : 'off')
    } catch {
      /* ignore quota errors */
    }
  }, [autoScroll])

  const visibleEvents = useMemo(
    () => events.filter((event) => matchesEvent(event, eventFilter, eventSearch)),
    [events, eventFilter, eventSearch],
  )

  const virtualizer = useVirtualizer({
    count: visibleEvents.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 86,
    overscan: 8,
    getItemKey: (index) => visibleEvents[index]?.id ?? index,
  })

  // Follow the tail when auto-scroll is on.
  useEffect(() => {
    if (!autoScroll || !visibleEvents.length) return
    const scroll = () => {
      try {
        virtualizer.scrollToIndex(visibleEvents.length - 1, { align: 'end' })
      } catch {
        /* virtualizer not ready */
      }
    }
    const raf = window.requestAnimationFrame(scroll)
    const timer = window.setTimeout(scroll, 120)
    return () => {
      window.cancelAnimationFrame(raf)
      window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleEvents.length, autoScroll, eventFilter, eventSearch, events])

  // Jump to the top when filtering changes while auto-scroll is off.
  useEffect(() => {
    if (!autoScroll) parentRef.current?.scrollTo({ top: 0 })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eventFilter, eventSearch])

  const jumpToBottom = useCallback(() => {
    setAutoScroll(true)
    window.requestAnimationFrame(() => {
      try {
        virtualizer.scrollToIndex(Math.max(0, visibleEvents.length - 1), { align: 'end' })
      } catch {
        /* ignore */
      }
    })
  }, [virtualizer, visibleEvents.length])

  const invalidateTask = (taskId: number) => {
    void queryClient.invalidateQueries({ queryKey: ['task', taskId] })
    void queryClient.invalidateQueries({ queryKey: ['tasks'] })
    void queryClient.invalidateQueries({ queryKey: ['project-tasks'] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    void queryClient.invalidateQueries({ queryKey: ['artifacts'] })
  }

  const selectTask = (task: Task | number) => {
    const id = typeof task === 'number' ? task : task.id
    manualClosedRef.current = false
    setSelectedTaskId(id)
  }

  const selectProject = (id: number) => {
    if (id === selectedProjectId) return
    manualClosedRef.current = false
    setOpenTaskIds([])
    setSelectedTaskId(null)
    setEvents([])
    eventsTaskIdRef.current = null
    setSelectedProjectId(id)
  }

  const closeTab = (id: number, event: React.MouseEvent) => {
    event.stopPropagation()
    const index = openTaskIds.indexOf(id)
    const remaining = openTaskIds.filter((x) => x !== id)
    setOpenTaskIds(remaining)
    if (selectedTaskId === id) {
      eventsTaskIdRef.current = null
      setEvents([])
      if (remaining.length) {
        const nextId = remaining[Math.min(index, remaining.length - 1)]
        setSelectedTaskId(nextId)
      } else {
        manualClosedRef.current = true
        setSelectedTaskId(null)
      }
    }
  }

  const runTaskAction = async (action: 'pause' | 'resume' | 'cancel') => {
    if (!currentTask) return
    setActionBusy(action)
    try {
      await api.taskAction(currentTask.id, action)
      const labels = { pause: '已请求暂停任务', resume: '任务已恢复到调度队列', cancel: '任务已取消并清理工作区' }
      toast('success', labels[action], `T-${currentTask.id} · ${currentTask.title}`)
      invalidateTask(currentTask.id)
    } catch (err) {
      toast('error', '操作未完成', errorMessage(err))
    } finally {
      setActionBusy(null)
    }
  }

  const addAttachments = async () => {
    if (!currentTask) return
    if (isDesktop) {
      const picked = await pickFiles()
      if (picked.length) {
        setAttachments((prev) => Array.from(new Set([...prev, ...picked])))
      }
    } else {
      fileInputRef.current?.click()
    }
  }

  const submitFollowUp = async () => {
    if (!currentTask || sending) return
    setComposerError(null)
    const text = composer.trim()
    if (!text) {
      setComposerError('请先描述要交给团队的后续任务。')
      return
    }
    const roles = team?.roles ?? []
    const roleId = currentTask.role_id ?? roles.find((r) => r.template_key === 'developer')?.id ?? roles[0]?.id ?? null
    if (!roleId) {
      setComposerError('当前项目团队没有可用角色，请先在「AI 团队」中配置角色。')
      return
    }
    const roleObj = roles.find((r) => r.id === roleId)
    const key = roleObj?.template_key || currentTask.role_template_key || 'custom'
    const firstLine = text.split('\n')[0].trim()
    const title = (firstLine.length > 118 ? `${firstLine.slice(0, 117)}…` : firstLine) || `跟进任务 ${currentTask.title}`
    let description = text
    description += `\n\n---\n来源任务：T-${currentTask.id} · ${currentTask.title}`
    if (attachments.length) {
      description += `\n附件（仅本地路径引用，不会上传或读取文件内容）：\n${attachments.map((a) => `- ${a}`).join('\n')}`
    }
    if (text.length > 4000) {
      setComposerError('任务描述最多 4000 字。')
      return
    }
    setSending(true)
    try {
      // Note: the manual task-creation endpoint currently ignores depends_on, so this is an
      // independent follow-up task that records its source explicitly in the description.
      // We do not claim a dependency the backend would silently drop.
      const created = await api.createProjectTask(currentTask.project_id, {
        title,
        goal: firstLine || title,
        description,
        role_id: roleId,
        allowed_paths: ROLE_PATHS[key] || ROLE_PATHS.custom,
        deliverables: ROLE_DELIVERABLES[key] || ROLE_DELIVERABLES.custom,
        acceptance_criteria: [],
        verify_commands: [],
        max_retries: 1,
        priority: 0,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        queryClient.invalidateQueries({ queryKey: ['project-tasks', currentTask.project_id] }),
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      setComposer('')
      setAttachments([])
      manualClosedRef.current = false
      setSelectedTaskId(created.id)
      toast(
        'success',
        '后续任务已创建',
        `T-${created.id} 已作为独立任务进入队列，说明中记录了来源 T-${currentTask.id}；手动创建暂不支持设置前置依赖。`,
      )
    } catch (err) {
      setComposerError(errorMessage(err))
    } finally {
      setSending(false)
    }
  }

  const openReassign = () => {
    if (!currentTask) return
    setReassignRoleId(currentTask.role_id ?? team?.roles[0]?.id ?? '')
    setReassignError(null)
    setReassignOpen(true)
  }

  const submitReassign = async () => {
    if (!currentTask || !reassignRoleId) return
    if (reassignRoleId === currentTask.role_id) {
      setReassignOpen(false)
      return
    }
    setReassignBusy(true)
    setReassignError(null)
    try {
      await api.updateTask(currentTask.id, { role_id: reassignRoleId })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['task', currentTask.id] }),
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        queryClient.invalidateQueries({ queryKey: ['project-tasks', currentTask.project_id] }),
        queryClient.invalidateQueries({ queryKey: ['teams'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      const nextRole = team?.roles.find((r) => r.id === reassignRoleId)
      setReassignOpen(false)
      toast(
        'success',
        '任务已重新分配',
        nextRole
          ? `新的执行角色：${nextRole.name}${currentTask.status === 'paused' || currentTask.status === 'blocked' || currentTask.status === 'quota_exceeded' ? '；任务处于暂停/阻塞状态，请点击「恢复」后才会重新调度。' : '；调度器会按新角色重新准备执行。'}`
          : undefined,
      )
    } catch (err) {
      setReassignError(errorMessage(err))
    } finally {
      setReassignBusy(false)
    }
  }

  // Group tasks for the left task tree.
  const groupedTasks = useMemo(() => {
    const groups = new Map<SectionKey, Task[]>()
    for (const section of SECTION_ORDER) groups.set(section, [])
    for (const task of projectTasks) {
      groups.get(taskSection(task.status))?.push(task)
    }
    for (const section of SECTION_ORDER) {
      groups.get(section)?.sort((a, b) => {
        if (section === 'active' || section === 'needs_you') return b.updated_at.localeCompare(a.updated_at)
        return a.order_index - b.order_index || a.id - b.id
      })
    }
    return groups
  }, [projectTasks])

  const agentStates = useMemo(() => {
    const map = new Map<number, { label: string; tone: 'accent' | 'warn' | 'muted' | 'danger' | 'muted2' }>()
    for (const task of projectTasks) {
      if (!task.role_id) continue
      if (isActiveTask(task.status)) map.set(task.role_id, { label: `T-${task.id} · ${task.status === 'auditing' ? '审计中' : '执行中'}`, tone: 'accent' })
      else if (task.status === 'awaiting_approval' && !map.has(task.role_id)) map.set(task.role_id, { label: `T-${task.id} · 待审批`, tone: 'warn' })
      else if ((task.status === 'pending' || task.status === 'rework') && !map.has(task.role_id)) map.set(task.role_id, { label: `T-${task.id} · 排队`, tone: 'muted' })
    }
    return map
  }, [projectTasks])

  const transcriptText = useMemo(
    () =>
      visibleEvents
        .map((event) => `[${formatClock(event.ts)}] [${event.type}${event.level !== 'info' ? `/${event.level}` : ''}] ${event.message || ''}`)
        .join('\n'),
    [visibleEvents],
  )

  const openTabs = useMemo(
    () =>
      openTaskIds
        .map((id) => allTaskMap.get(id) ?? (currentTask?.id === id ? currentTask : null))
        .filter((t): t is Task => !!t && t.project_id === selectedProjectId),
    [openTaskIds, allTaskMap, selectedProjectId, currentTask],
  )

  const hasProject = !!selectedTaskId || projectTasks.length > 0 || !!projectMeta
  const canReassign = currentTask ? isEditableTask(currentTask.status) : false
  const reassignDisabledReason = !currentTask
    ? ''
    : '仅待规划、待执行、返工、暂停、额度不足、阻塞或失败状态支持重新分配；执行中或待审批任务请先暂停或取消。'

  return (
    <div className="flex h-full min-h-0 overflow-hidden">
      {/* left: task tree + agents */}
      <aside className="flex w-[258px] shrink-0 flex-col border-r border-border bg-bg-elev" aria-label="任务树与智能体">
        <div className="shrink-0 border-b border-border px-3 py-2.5">
          <div className="flex items-center gap-2">
            <FolderGit2 size={14} className="shrink-0 text-text-faint" />
            <select
              className="select h-7 min-w-0 flex-1 border-transparent bg-transparent px-1 pr-6 text-[12.5px] font-semibold hover:border-border"
              value={selectedProjectId ?? ''}
              onChange={(e) => selectProject(Number(e.target.value))}
              aria-label="选择项目"
            >
              {projects.length === 0 && <option value="">没有项目</option>}
              {projects.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>
          <div className="mt-1.5 flex items-center gap-2 pl-0.5 text-[11px] text-text-faint">
            <GitBranch size={11} />
            <span className="mono">{projectMeta?.base_branch ?? '—'}</span>
            <span>·</span>
            <span>{projectTasks.length} 个任务</span>
            {activeTaskIds.length > 0 && (
              <>
                <span>·</span>
                <span className="text-accent-strong">{activeTaskIds.length} 运行中</span>
              </>
            )}
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
          {projects.length === 0 ? (
            <EmptyState
              icon={<FolderGit2 size={17} />}
              title="还没有本地项目"
              description="先在「项目」中添加本地仓库，再回到协作台。"
              action={<button type="button" className="btn btn-sm" onClick={() => navigate('/projects')}>打开项目</button>}
              className="!px-3 !py-6"
            />
          ) : tasksLoading ? (
            <div className="p-3"><InlineLoading label="读取任务树…" /></div>
          ) : projectTasks.length === 0 ? (
            <div className="px-3 py-5 text-center">
              <div className="text-[12px] font-medium text-text">这个项目还没有任务</div>
              <p className="mt-1 text-[11.5px] leading-relaxed text-text-muted">生成计划或手动新建任务后，执行会话会出现在这里。</p>
              <button type="button" className="btn btn-sm mt-3" onClick={() => navigate('/projects?plan=1')}>去生成任务计划</button>
            </div>
          ) : (
            SECTION_ORDER.map((section) => {
              const list = groupedTasks.get(section) ?? []
              if (!list.length) return null
              const isCollapsed = collapsed.has(section)
              return (
                <div key={section} className="mb-1">
                  <button
                    type="button"
                    className="flex h-7 w-full items-center gap-1.5 rounded-[5px] px-1.5 text-left text-[10.5px] font-semibold uppercase tracking-[0.08em] text-text-faint hover:bg-bg-hover hover:text-text-muted"
                    onClick={() =>
                      setCollapsed((prev) => {
                        const next = new Set(prev)
                        if (next.has(section)) next.delete(section)
                        else next.add(section)
                        return next
                      })
                    }
                    aria-expanded={!isCollapsed}
                  >
                    {isCollapsed ? <ChevronRight size={11} /> : <ChevronDown size={11} />}
                    <span className={clsx(section === 'needs_you' && 'text-warn', section === 'active' && 'text-accent-strong')}>{SECTION_LABEL[section]}</span>
                    <span className="mono ml-auto rounded-[4px] bg-bg-elev2 px-1.5 py-0.5 text-[10px] font-medium normal-case tracking-normal text-text-muted">{list.length}</span>
                  </button>
                  {!isCollapsed && (
                    <div className="mt-0.5 space-y-0.5">
                      {list.map((task) => {
                        const meta = TASK_STATUS_META[task.status]
                        const selected = task.id === selectedTaskId
                        return (
                          <button
                            key={task.id}
                            type="button"
                            onClick={() => selectTask(task)}
                            title={`T-${task.id} · ${meta?.label || task.status}\n${task.status_detail || task.goal}`}
                            className={clsx(
                              'flex h-[30px] w-full items-center gap-2 rounded-[5px] px-2 text-left text-[12px] transition-colors duration-150',
                              selected ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                            )}
                          >
                            <span className={clsx('h-1.5 w-1.5 shrink-0 rounded-full', DOT_BG[meta?.tone || 'neutral'], meta?.active && 'animate-pulse-dot')} />
                            <span className="mono w-[30px] shrink-0 text-[10.5px] text-text-faint">T-{task.id}</span>
                            <span className="min-w-0 flex-1 truncate">{task.title}</span>
                            {task.status === 'quota_exceeded' && <span className="shrink-0 text-[10px] font-medium text-danger">额度</span>}
                            {task.retry_count > 0 && task.status === 'rework' && <span className="mono shrink-0 text-[10px] text-warn">↻{task.retry_count}</span>}
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>
              )
            })
          )}
        </div>

        {/* agents status */}
        <div className="flex max-h-[196px] shrink-0 flex-col border-t border-border">
          <div className="flex h-8 shrink-0 items-center justify-between px-3">
            <span className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-text-faint">智能体状态</span>
            <button type="button" className="text-[10.5px] text-text-faint hover:text-text" onClick={() => navigate('/team')}>
              {projectQuery.isLoading && !project ? '读取团队状态…' : team ? `${team.name} · 管理` : '去配置团队'}
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            {projectQuery.isLoading && !project ? (
              <div className="px-1.5 py-2"><InlineLoading label="读取智能体状态…" /></div>
            ) : !team ? (
              <div className="rounded-[5px] border border-dashed border-border px-2.5 py-2 text-[11px] leading-relaxed text-text-faint">
                当前项目未关联团队，无法显示智能体状态。
              </div>
            ) : team.roles.length === 0 ? (
              <div className="px-2 py-1 text-[11px] text-text-faint">团队还没有角色。</div>
            ) : (
              team.roles.map((role) => {
                const state = agentStates.get(role.id)
                const live = state?.tone === 'accent'
                return (
                  <button
                    key={role.id}
                    type="button"
                    onClick={() => navigate(`/team?team=${team.id}&role=${role.id}`)}
                    className="row-hover flex h-[27px] w-full items-center gap-2 rounded-[4px] px-1.5 text-left"
                    title={`${role.name} · ${role.model_key || '未绑定模型'}`}
                  >
                    <span className={clsx('h-1.5 w-1.5 shrink-0 rounded-full', !role.bound ? 'bg-text-faint/50' : live ? 'animate-pulse-dot bg-accent' : state?.tone === 'warn' ? 'bg-warn' : 'bg-success/70')} />
                    <RoleGlyph roleKey={role.template_key} size={11} />
                    <span className="w-[58px] shrink-0 truncate text-[11.5px] text-text">{role.name}</span>
                    <span className={clsx('min-w-0 flex-1 truncate text-right text-[10.5px]', live ? 'text-accent-strong' : state?.tone === 'warn' ? 'text-warn' : 'text-text-faint')}>
                      {!role.bound ? '未绑定' : state ? state.label : '待命'}
                    </span>
                  </button>
                )
              })
            )}
          </div>
        </div>
      </aside>

      {/* center workspace */}
      <section className="flex min-w-0 flex-1 flex-col bg-bg">
        {/* session tabs */}
        <div className="flex h-[36px] shrink-0 items-end gap-0.5 overflow-x-auto border-b border-border bg-bg-elev px-2 pt-1" role="tablist" aria-label="执行会话">
          {openTabs.length === 0 ? (
            <div className="flex h-full items-center px-2 text-[11.5px] text-text-faint">没有打开的会话</div>
          ) : (
            openTabs.map((task) => {
              const active = task.id === selectedTaskId
              const meta = TASK_STATUS_META[task.status]
              return (
                <div
                  key={task.id}
                  role="tab"
                  aria-selected={active}
                  tabIndex={0}
                  onClick={() => selectTask(task)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      selectTask(task)
                    }
                  }}
                  className={clsx(
                    'group flex h-[28px] min-w-[128px] max-w-[220px] shrink-0 cursor-pointer items-center gap-1.5 rounded-t-[6px] border border-b-0 px-2.5 text-[11.5px] transition-colors',
                    active
                      ? 'border-border bg-bg text-text'
                      : 'border-transparent bg-transparent text-text-faint hover:bg-bg-hover hover:text-text-muted',
                  )}
                  title={`T-${task.id} · ${task.title}`}
                >
                  <span className={clsx('h-1.5 w-1.5 shrink-0 rounded-full', DOT_BG[meta?.tone || 'neutral'], meta?.active && 'animate-pulse-dot')} />
                  <span className="mono shrink-0 text-[10.5px] text-text-faint">T-{task.id}</span>
                  <span className="min-w-0 flex-1 truncate">{task.title}</span>
                  <button
                    type="button"
                    className="shrink-0 rounded p-0.5 text-text-faint opacity-60 hover:bg-bg-hover hover:text-text group-hover:opacity-100"
                    onClick={(e) => closeTab(task.id, e)}
                    aria-label={`关闭会话 T-${task.id}`}
                  >
                    <X size={11} />
                  </button>
                </div>
              )
            })
          )}
        </div>

        {selectedTaskId && !currentTask && taskQuery.isError ? (
          <div className="flex flex-1 items-center justify-center p-4">
            <ErrorState title="无法读取执行会话" message={errorMessage(taskQuery.error)} onRetry={() => void taskQuery.refetch()} />
          </div>
        ) : selectedTaskId && !currentTask && taskQuery.isLoading ? (
          <div className="flex flex-1 items-center justify-center">
            <InlineLoading label="读取执行会话…" />
          </div>
        ) : currentTask ? (
          <>
            {/* context strip */}
            <div className="flex h-[30px] shrink-0 items-center gap-2 overflow-hidden border-b border-border bg-bg-elev/40 px-3 text-[11.5px]">
              <RoleGlyph roleKey={currentTask.role_template_key} size={12} />
              <span className="shrink-0 font-medium text-text-muted">{currentTask.role_name || '未分配角色'}</span>
              <span className="text-border-strong">/</span>
              <span className="mono shrink-0 text-[10.5px] text-text-faint">{currentTask.assigned_model_key || '等待模型'}</span>
              <span className="text-border-strong">/</span>
              <span className="mono shrink-0 text-[10.5px] text-text-faint">{currentTask.branch ? middleTruncate(currentTask.branch, 30) : '未创建工作区'}</span>
              <span className="ml-auto flex min-w-0 items-center gap-2">
                <span className="hidden truncate text-[11px] text-text-faint sm:inline" title={currentTask.status_detail}>{currentTask.status_detail}</span>
                <TaskStatusBadge status={currentTask.status} />
              </span>
            </div>

            {/* toolbar */}
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-3 py-2">
              <select
                className="select h-7 w-[126px] text-[11.5px]"
                value={eventFilter}
                onChange={(e) => setEventFilter(e.target.value)}
                aria-label="筛选事件类型"
              >
                {EVENT_FILTERS.map((f) => (
                  <option key={f.value} value={f.value}>{f.label}</option>
                ))}
              </select>
              <div className="relative w-[190px] flex-1 sm:max-w-[240px]">
                <Search size={12} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-faint" />
                <input
                  className="input h-7 pl-7 pr-6 text-[11.5px]"
                  placeholder="搜索日志、工具、消息…"
                  value={eventSearch}
                  onChange={(e) => setEventSearch(e.target.value)}
                  aria-label="搜索事件"
                />
                {eventSearch && (
                  <button type="button" className="absolute right-2 top-1/2 -translate-y-1/2 text-text-faint hover:text-text" onClick={() => setEventSearch('')} aria-label="清空事件搜索">
                    <X size={11} />
                  </button>
                )}
              </div>
              <span className="mono hidden shrink-0 text-[10.5px] text-text-faint md:inline">
                {visibleEvents.length === events.length ? `${events.length} 条` : `${visibleEvents.length}/${events.length} 条`}
              </span>
              <div className="ml-auto flex shrink-0 items-center gap-1.5">
                <button
                  type="button"
                  role="switch"
                  aria-checked={autoScroll}
                  onClick={() => {
                    if (autoScroll) setAutoScroll(false)
                    else jumpToBottom()
                  }}
                  className={clsx(
                    'inline-flex h-7 items-center gap-1.5 rounded-[6px] border px-2 text-[11.5px] font-medium transition-colors',
                    autoScroll ? 'border-[color-mix(in_srgb,var(--success)_28%,transparent)] bg-success-soft text-success' : 'border-border bg-bg-elev2 text-text-muted hover:text-text',
                  )}
                  title={autoScroll ? '自动滚动已开启：新事件到达时跟随到底部' : '自动滚动已关闭：保持当前阅读位置'}
                >
                  <span className={clsx('h-3.5 w-6 rounded-full p-0.5 transition-colors', autoScroll ? 'bg-success/70' : 'bg-border-strong')}>
                    <span className={clsx('block h-2.5 w-2.5 rounded-full bg-bg-elev transition-transform', autoScroll && 'translate-x-2.5')} />
                  </span>
                  自动滚动
                </button>
                <CopyButton
                  text={transcriptText}
                  iconOnly
                  label="复制当前事件流"
                  className="!h-7 !w-7"
                  onResult={(ok) => toast(ok ? 'success' : 'error', ok ? '当前事件流已复制' : '复制失败', ok ? `${visibleEvents.length} 条可见事件` : '剪贴板不可用')}
                />
                <button
                  type="button"
                  className="btn btn-sm !h-7 !px-2"
                  onClick={openReassign}
                  disabled={!canReassign}
                  title={canReassign ? '重新分配任务的执行角色' : reassignDisabledReason}
                >
                  <UserCog size={12} />
                  重新分配
                </button>
              </div>
            </div>

            {/* transcript */}
            <div className="relative min-h-0 flex-1">
              {taskQuery.isLoading && !currentTask ? (
                <div className="flex h-full items-center justify-center"><InlineLoading label="读取会话事件…" /></div>
              ) : taskQuery.isError ? (
                <div className="p-4"><ErrorState title="无法读取会话" message={errorMessage(taskQuery.error)} onRetry={() => void taskQuery.refetch()} /></div>
              ) : events.length === 0 ? (
                <div className="flex h-full items-center justify-center p-4">
                  {isActiveTask(currentTask.status) ? (
                    <div className="text-center">
                      <Spinner size={18} className="mx-auto text-accent" />
                      <div className="mt-2 text-[12.5px] font-medium text-text">任务已启动，等待第一个事件…</div>
                      <p className="mt-1 max-w-[360px] text-[11.5px] leading-relaxed text-text-muted">事件来自本地引擎的真实运行记录，不会用模拟进度条替代。</p>
                    </div>
                  ) : (
                    <EmptyState
                      icon={<MessagesSquare size={18} />}
                      title={currentTask.status === 'draft' ? '计划尚未确认，会话还没有开始' : currentTask.status === 'pending' ? '任务正在排队，尚未开始执行' : '这个任务还没有事件记录'}
                      description={currentTask.goal || currentTask.status_detail || '当调度器开始执行该任务后，智能体消息、工具调用、测试结果与审批事件会实时出现在这里。'}
                      action={
                        <button type="button" className="btn btn-sm" onClick={() => setInspectorOpen(true)}>
                          在检查器中查看任务上下文
                        </button>
                      }
                    />
                  )}
                </div>
              ) : visibleEvents.length === 0 ? (
                <EmptyState
                  icon={<Search size={18} />}
                  title="没有符合筛选条件的事件"
                  description="整个会话共有真实事件，但当前过滤条件没有匹配项。清空搜索词或切换筛选类型后再试。"
                  action={
                    <button type="button" className="btn btn-sm" onClick={() => { setEventSearch(''); setEventFilter('all') }}>
                      重置事件筛选
                    </button>
                  }
                />
              ) : (
                <div
                  ref={parentRef}
                  className="scroll-area h-full"
                  onScroll={(e) => {
                    const el = e.currentTarget
                    setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 56)
                  }}
                  aria-label="任务事件流"
                  data-testid="event-stream"
                >
                  <div className="relative mx-auto w-full max-w-[980px]" style={{ height: virtualizer.getTotalSize() }}>
                    {virtualizer.getVirtualItems().map((virtualRow) => {
                      const event = visibleEvents[virtualRow.index]
                      return (
                        <div
                          key={virtualRow.key}
                          data-index={virtualRow.index}
                          ref={virtualizer.measureElement}
                          style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${virtualRow.start}px)` }}
                          className="px-4 py-1.5"
                        >
                          <EventItem event={event} task={currentTask} />
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}

              {!atBottom && visibleEvents.length > 0 && (
                <button
                  type="button"
                  onClick={jumpToBottom}
                  className="absolute bottom-3 right-4 z-10 inline-flex h-7 items-center gap-1.5 rounded-full border border-border-strong bg-bg-elev2 px-3 text-[11.5px] font-medium text-text shadow-pop hover:bg-bg-hover"
                >
                  {autoScroll ? <ArrowDown size={12} /> : <Play size={11} />}
                  {autoScroll ? '回到底部' : '开启自动滚动并回到底部'}
                </button>
              )}

              {wsStatus !== 'online' && (
                <div className="absolute left-1/2 top-2 z-10 flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-bg-elev2 px-3 py-1 text-[11px] text-warn shadow-pop">
                  {wsStatus === 'offline' ? <WifiOff size={12} /> : <Spinner size={11} />}
                  {wsStatus === 'offline' ? '实时事件流已断开，正在自动重连…' : '正在连接实时事件流…'}
                </div>
              )}
            </div>

            {/* composer */}
            <div className="shrink-0 border-t border-border bg-bg-elev px-3 pb-2.5 pt-2">
              {composerError && <div className="mb-1.5 text-[11.5px] text-danger">{composerError}</div>}
              <div className="rounded-[8px] border border-border bg-bg px-2 pb-1.5 pt-1 transition-colors focus-within:border-accent">
                {attachments.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 px-1 pb-1 pt-1">
                    {attachments.map((att) => (
                      <span key={att} className="inline-flex max-w-[240px] items-center gap-1 rounded-[5px] border border-border bg-bg-elev2 px-1.5 py-0.5 text-[11px] text-text-muted" title={att}>
                        <Paperclip size={10} className="shrink-0 text-text-faint" />
                        <span className="truncate">{basename(att)}</span>
                        <button type="button" className="shrink-0 text-text-faint hover:text-danger" onClick={() => setAttachments((prev) => prev.filter((x) => x !== att))} aria-label={`移除附件 ${basename(att)}`}>
                          <X size={10} />
                        </button>
                      </span>
                    ))}
                  </div>
                )}
                <textarea
                  className="block max-h-[140px] min-h-[48px] w-full resize-none border-0 bg-transparent px-1.5 py-1.5 text-[12.5px] leading-relaxed text-text outline-none placeholder:text-text-faint"
                  rows={2}
                  value={composer}
                  onChange={(e) => setComposer(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault()
                      void submitFollowUp()
                    }
                  }}
                  placeholder={`描述要交给团队的后续任务，将作为独立任务创建并注明来源 T-${currentTask.id}…`}
                  aria-label="后续任务描述"
                  disabled={sending}
                  maxLength={4000}
                />
                <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                      const names = Array.from(e.target.files || []).map((f) => f.name)
                      if (names.length) setAttachments((prev) => Array.from(new Set([...prev, ...names])))
                      e.target.value = ''
                    }}
                  />
                  <button type="button" className="btn btn-sm !h-7 !px-2" onClick={() => void addAttachments()} title="添加附件引用；不会上传文件内容">
                    <Paperclip size={12} />
                    添加附件
                  </button>
                  <span className="hidden text-[10.5px] text-text-faint lg:inline">
                    {isDesktop ? '附件仅记录本地路径，不会上传' : '浏览器预览仅记录文件名；桌面端记录本地路径'}
                  </span>
                  <div className="ml-auto flex items-center gap-1">
                    <button
                      type="button"
                      className="btn btn-sm !h-7 !px-2"
                      onClick={() => void runTaskAction('pause')}
                      disabled={!canPauseTask(currentTask, currentTask.active) || actionBusy !== null}
                      title={canPauseTask(currentTask, currentTask.active) ? '暂停任务并保留会话与工作区' : '当前状态不能暂停'}
                    >
                      {actionBusy === 'pause' ? <Spinner size={11} /> : <Pause size={12} />}
                      暂停
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm !h-7 !px-2"
                      onClick={() => void runTaskAction('resume')}
                      disabled={!canResumeTask(currentTask) || actionBusy !== null}
                      title={canResumeTask(currentTask) ? '恢复任务到调度队列' : '仅暂停、阻塞或额度不足的任务可以恢复'}
                    >
                      {actionBusy === 'resume' ? <Spinner size={11} /> : <Play size={12} />}
                      恢复
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm !h-7 !px-2 text-text-muted hover:!text-danger"
                      onClick={() => void runTaskAction('cancel')}
                      disabled={!canCancelTask(currentTask) || actionBusy !== null}
                      title={canCancelTask(currentTask) ? '取消任务并清理隔离工作区' : '当前状态不能取消任务'}
                    >
                      {actionBusy === 'cancel' ? <Spinner size={11} /> : <Square size={11} />}
                      取消
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary !h-7 !px-2.5"
                      onClick={() => void submitFollowUp()}
                      disabled={sending || !composer.trim()}
                      title="创建新的独立任务并在说明中注明来源任务（不会向运行中的模型注入消息；手动创建接口暂不支持设置前置依赖）"
                    >
                      {sending ? <Spinner size={11} /> : <Send size={12} />}
                      创建后续任务
                    </button>
                  </div>
                </div>
              </div>
              <div className="mt-1 flex items-center justify-between gap-3 px-1 text-[10.5px] text-text-faint">
                <span className="truncate">
                  Enter 创建 · Shift+Enter 换行 · 作为独立任务入队并注明来源 T-{currentTask.id}；既有接口不会把消息注入运行中的模型，手动创建暂不支持前置依赖。
                </span>
                <span className="mono shrink-0">{composer.length} / 4000</span>
              </div>
            </div>
          </>
        ) : (
          <div className="flex flex-1 items-center justify-center">
            {!hasProject ? (
              <EmptyState
                icon={<MessagesSquare size={20} />}
                title="打开一个执行会话"
                description="在左侧选择一个项目与任务，实时查看智能体消息、工具调用、测试结果与审批事件。"
                action={<button type="button" className="btn btn-sm btn-primary" onClick={() => navigate('/projects')}>前往项目工作台</button>}
              />
            ) : tasksLoading ? (
              <InlineLoading label="读取任务…" />
            ) : projectTasks.length === 0 ? (
              <EmptyState
                icon={<MessagesSquare size={20} />}
                title="还没有可协作的任务"
                description="生成一份任务计划并确认，或手动新建任务。任务开始执行后，这里会实时显示事件流。"
                action={<button type="button" className="btn btn-sm btn-primary" onClick={() => navigate('/projects?plan=1')}>生成任务计划</button>}
              />
            ) : (
              <EmptyState
                icon={<MessagesSquare size={20} />}
                title="选择左侧任务打开会话"
                description="你可以同时打开多个执行会话标签页，并在它们之间切换；每个会话的事件都来自真实运行记录。"
                action={
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      const picked = pickDefaultTask(projectTasks)
                      if (picked) selectTask(picked)
                    }}
                  >
                    打开最近的活动任务
                  </button>
                }
              />
            )}
          </div>
        )}
      </section>

      {/* reassign dialog */}
      <Modal
        open={reassignOpen}
        onClose={reassignBusy ? () => undefined : () => setReassignOpen(false)}
        title={currentTask ? `重新分配 · T-${currentTask.id}` : '重新分配'}
        description="把任务交给团队中的另一个角色执行。任务定义、预算、依赖与验收标准保持不变；已有的隔离工作区会在新角色执行时复用。"
        className="max-w-[480px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setReassignOpen(false)} disabled={reassignBusy}>取消</button>
            <button type="button" className="btn btn-primary" onClick={() => void submitReassign()} disabled={reassignBusy || !reassignRoleId || reassignRoleId === currentTask?.role_id}>
              {reassignBusy ? '分配中…' : '确认重新分配'}
            </button>
          </>
        }
      >
        {reassignError && <div className="mb-3"><ErrorState compact title="重新分配失败" message={reassignError} /></div>}
        {!team || team.roles.length === 0 ? (
          <p className="text-[12.5px] leading-relaxed text-text-muted">当前项目未关联团队或团队没有角色，无法重新分配。</p>
        ) : (
          <div className="space-y-3">
            <div>
              <label className="label" htmlFor="reassign-role">新的执行角色</label>
              <select id="reassign-role" className="select" value={reassignRoleId} onChange={(e) => setReassignRoleId(e.target.value ? Number(e.target.value) : '')}>
                <option value="">选择角色…</option>
                {team.roles.map((role) => (
                  <option key={role.id} value={role.id}>
                    {role.name} · {role.bound ? `${role.model_key}` : '未绑定模型'}
                  </option>
                ))}
              </select>
            </div>
            {currentTask && (
              <div className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[11.5px] leading-relaxed text-text-muted">
                当前：{currentTask.role_name || '未分配角色'} · 状态 {TASK_STATUS_META[currentTask.status]?.label || currentTask.status}
                {(currentTask.status === 'paused' || currentTask.status === 'blocked' || currentTask.status === 'quota_exceeded') && (
                  <span className="mt-1 block text-warn">任务当前不会自动调度；确认分配后请点击「恢复」重新入队。</span>
                )}
              </div>
            )}
            {(() => {
              const selectedRole = team.roles.find((r) => r.id === reassignRoleId)
              if (selectedRole && !selectedRole.bound) {
                return (
                  <div className="rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_30%,transparent)] bg-warn-soft px-3 py-2 text-[11.5px] leading-relaxed text-warn">
                    目标角色尚未绑定平台、账号与模型，分配后任务会在预检阶段失败。建议先到「AI 团队」完成绑定。
                  </div>
                )
              }
              return null
            })()}
          </div>
        )}
      </Modal>
    </div>
  )
}
