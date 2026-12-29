import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Bot,
  Check,
  CirclePause,
  CirclePlay,
  CircleStop,
  Clock,
  MessageSquareText,
  RefreshCw,
  Send,
  Terminal,
  Wrench,
} from 'lucide-react'
import clsx from 'clsx'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useProject, useProjectTasks, useTeams } from '../../lib/queries'
import { TASK_STATUS_META, type Tone } from '../../lib/status'
import { canCancelTask, canPauseTask, canResumeTask, isActiveTask, roleKeyForTask, taskActions } from '../../lib/taskUtils'
import { formatClock, formatRelative } from '../../lib/format'
import type { TaskDetail, TaskEvent } from '../../lib/types'
import { MessageInput } from './MessageInput'
import { RoleGlyph } from '../RoleGlyph'
import { TaskStatusBadge, EmptyState, Spinner, ErrorState } from '../ui/primitives'
import { eventText, mergeTaskEvents, pickDefaultRole, ROLE_DELIVERABLES, ROLE_PATHS } from './workbenchUtils'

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

type TimelineItem =
  | { kind: 'event'; id: number; event: TaskEvent }
  | { kind: 'instruction'; id: string; text: string; title: string; taskId: number; at: string }

const TOOL_EVENT_RE = /^(tool|command|verify|test|run|build|search|read|write)/i

function isToolEvent(event: TaskEvent): boolean {
  const type = (event.type || '').toLowerCase()
  return TOOL_EVENT_RE.test(type) || type === 'tool_call' || type === 'tool_result'
}

function EventRow({ event, selected, onClick }: { event: TaskEvent; selected: boolean; onClick: () => void }) {
  const type = (event.type || '').toLowerCase()
  const isError = type.includes('error') || type.includes('fail') || type === 'blocked' || event.level === 'error'
  const isTool = isToolEvent(event)
  const isStatus = type === 'task_status'
  const isChat = type === 'chat' || type === 'message' || type === 'assistant' || type === 'user'
  const text = eventText(event)
  return (
    <button
      type="button"
      onClick={onClick}
      className={clsx(
        'group flex w-full items-start gap-2.5 rounded-[6px] px-2 py-1.5 text-left transition-colors',
        selected ? 'bg-bg-active' : 'hover:bg-bg-hover',
      )}
      title={event.message}
    >
      <span className="mt-[7px] shrink-0">
        {isTool ? (
          <Wrench size={12} className="text-violet" />
        ) : isError ? (
          <AlertTriangle size={12} className="text-danger" />
        ) : isStatus ? (
          <Clock size={12} className="text-text-faint" />
        ) : isChat ? (
          <MessageSquareText size={12} className="text-accent-strong" />
        ) : (
          <Bot size={12} className="text-info" />
        )}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          <span className="mono text-[10.5px] text-text-faint">{formatClock(event.ts)}</span>
          <span
            className={clsx(
              'shrink-0 rounded-[3px] px-1 py-[1px] text-[10px] font-medium',
              isError ? 'bg-danger-soft text-danger' : isTool ? 'bg-violet-soft text-violet' : isChat ? 'bg-accent-soft text-accent-strong' : 'bg-bg-elev2 text-text-muted',
            )}
          >
            {isTool ? '工具调用' : isChat ? '对话' : isStatus ? '状态' : event.type}
          </span>
          {event.level === 'error' && <span className="text-[10px] text-danger">error</span>}
        </div>
        <div className={clsx('mt-0.5 whitespace-pre-wrap break-words text-[12px] leading-relaxed', isError ? 'text-danger' : 'text-text')}>
          {text || event.message || '（无内容）'}
        </div>
        {isTool && event.payload && (event.payload.command || event.payload.tool || event.payload.name || event.payload.arguments) && (
          <code className="mono mt-1 block truncate rounded-[4px] bg-bg-elev2 px-1.5 py-0.5 text-[10.5px] text-text-muted">
            {String(event.payload.tool ?? event.payload.name ?? '')}{' '}
            {String(event.payload.command ?? JSON.stringify(event.payload.arguments ?? event.payload.input ?? '')).slice(0, 140)}
          </code>
        )}
      </div>
    </button>
  )
}

/**
 * Agent workbench: real-time conversation for the selected task.
 * - Shows the task's server event stream (polled + WebSocket-pushed) as a timeline.
 * - Sends follow-up instructions by creating a real follow-up task through
 *   POST /api/projects/{id}/tasks (same contract as the collaboration workbench).
 * - Pause / resume / cancel call the real task action endpoints.
 * No fake streaming and no fabricated assistant messages: the agent's own events come from the backend.
 */
export function AgentChatPanel() {
  const { selectedProjectId, selectedTaskId, setSelectedTaskId, subscribeWs, toast } = useAppState()
  const queryClient = useQueryClient()
  const projectId = selectedProjectId
  const { data: project } = useProject(projectId)
  const { data: projectTasks = [] } = useProjectTasks(projectId)
  const { data: teams = [] } = useTeams()
  const taskId = selectedTaskId
  const [events, setEvents] = useState<TaskEvent[]>([])
  const [expanded, setExpanded] = useState<number | null>(null)
  const [composer, setComposer] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busyAction, setBusyAction] = useState<'pause' | 'resume' | 'cancel' | null>(null)
  const [sentInstructions, setSentInstructions] = useState<Array<{ id: string; text: string; title: string; taskId: number; at: string }>>([])
  const bufferRef = useRef<TaskEvent[]>([])
  const flushTimerRef = useRef<number | null>(null)
  const lastEventIdRef = useRef(0)
  const eventsTaskIdRef = useRef<number | null>(null)
  const listRef = useRef<HTMLDivElement>(null)

  const taskQuery = useQuery({
    queryKey: ['task', taskId],
    queryFn: () => api.task(taskId as number),
    enabled: taskId !== null,
    refetchInterval: taskId !== null ? 5000 : false,
  })
  const task: TaskDetail | null = taskQuery.data ?? null
  const active = task ? isActiveTask(task.status) : false

  const team = teams.find((t) => t.id === (project?.team_id ?? task?.team_id ?? -1)) ?? null

  // Sync events from task detail when the task changes.
  useEffect(() => {
    if (!task) {
      setEvents([])
      lastEventIdRef.current = 0
      eventsTaskIdRef.current = null
      return
    }
    if (eventsTaskIdRef.current !== task.id) {
      eventsTaskIdRef.current = task.id
      const initial = task.events || []
      lastEventIdRef.current = initial.reduce((m, e) => Math.max(m, e.id), 0)
      setEvents(initial)
    } else {
      setEvents((prev) => mergeTaskEvents(prev, task.events || []))
      lastEventIdRef.current = (task.events || []).reduce((m, e) => Math.max(m, e.id), lastEventIdRef.current)
    }
  }, [task])

  // Live events from the shared WebSocket.
  useEffect(() => {
    if (taskId === null) return
    const unsubscribe = subscribeWs((message) => {
      if (message.type !== 'task_event') return
      const data = message.data || {}
      if (Number(data.task_id) !== taskId) return
      const event = data.event as TaskEvent | undefined
      if (!event) return
      bufferRef.current.push(event)
      if (flushTimerRef.current !== null) return
      flushTimerRef.current = window.setTimeout(() => {
        flushTimerRef.current = null
        const batch = bufferRef.current.splice(0)
        if (!batch.length) return
        if (eventsTaskIdRef.current === taskId) {
          setEvents((prev) => mergeTaskEvents(prev, batch))
          lastEventIdRef.current = Math.max(lastEventIdRef.current, ...batch.map((e) => e.id))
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
  }, [taskId, subscribeWs])

  // Incremental polling between task refetches (cheaper than full task detail).
  useEffect(() => {
    if (taskId === null) return
    let cancelled = false
    const timer = window.setInterval(async () => {
      if (document.hidden) return
      try {
        const res = await api.taskEvents(taskId, lastEventIdRef.current, 300)
        if (cancelled || !res.events.length) return
        lastEventIdRef.current = Math.max(lastEventIdRef.current, res.last_id ?? 0, ...res.events.map((e) => e.id))
        if (eventsTaskIdRef.current === taskId) setEvents((prev) => mergeTaskEvents(prev, res.events))
      } catch {
        /* transient poll failure — next tick retries */
      }
    }, 4000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [taskId])

  // Auto-scroll to the bottom when new events arrive.
  useEffect(() => {
    const el = listRef.current
    if (!el) return
    el.scrollTop = el.scrollHeight
  }, [events.length, sentInstructions.length])

  const timeline = useMemo<TimelineItem[]>(() => {
    const items: TimelineItem[] = events.map((e) => ({ kind: 'event' as const, id: e.id, event: e }))
    for (const ins of sentInstructions) {
      items.push({ kind: 'instruction', id: ins.id, text: ins.text, title: ins.title, taskId: ins.taskId, at: ins.at })
    }
    return items
  }, [events, sentInstructions])

  const permissions = task ? taskActions(task.status) : null
  const canPause = task ? canPauseTask(task, active) && permissions?.pause !== false : false
  const canResume = task ? canResumeTask(task) : false
  const canCancel = task ? canCancelTask(task) : false

  const runAction = async (action: 'pause' | 'resume' | 'cancel') => {
    if (!task) return
    setBusyAction(action)
    try {
      await api.taskAction(task.id, action)
      const labels = { pause: '已请求暂停任务', resume: '任务已恢复到调度队列', cancel: '任务已取消并清理工作区' }
      toast('success', labels[action], `T-${task.id} · ${task.title}`)
      void queryClient.invalidateQueries({ queryKey: ['task', task.id] })
      void queryClient.invalidateQueries({ queryKey: ['project-tasks', task.project_id] })
      void queryClient.invalidateQueries({ queryKey: ['tasks'] })
    } catch (err) {
      toast('error', '操作未完成', errorMessage(err))
    } finally {
      setBusyAction(null)
    }
  }

  const sendInstruction = async () => {
    const text = composer.trim()
    if (!text || sending) return
    if (!projectId && !task) {
      setError('请先选择项目并创建或选中一个任务。')
      return
    }
    const targetProjectId = task?.project_id ?? projectId
    if (!targetProjectId) {
      setError('请先选择项目。')
      return
    }
    const role = pickDefaultRole(team, task)
    if (!role) {
      setError('该项目还没有绑定 AI 团队或团队没有可用角色，请先在「AI 团队」中配置角色。')
      return
    }
    const key = role.template_key || task?.role_template_key || 'custom'
    const firstLine = text.split('\n')[0].trim()
    const title = (firstLine.length > 118 ? `${firstLine.slice(0, 117)}…` : firstLine) || `追加指令 ${task?.title ?? ''}`.trim()
    let description = text
    if (task) description += `\n\n---\n来源任务：T-${task.id} · ${task.title}`
    if (text.length > 4000) {
      setError('指令内容最多 4000 字。')
      return
    }
    setSending(true)
    setError(null)
    try {
      // The manual task-creation endpoint ignores depends_on; this is an independent
      // follow-up task that records its source explicitly in the description.
      const created = await api.createProjectTask(targetProjectId, {
        title,
        goal: firstLine || title,
        description,
        role_id: role.id,
        allowed_paths: ROLE_PATHS[key] || ROLE_PATHS.custom,
        deliverables: ROLE_DELIVERABLES[key] || ROLE_DELIVERABLES.custom,
        acceptance_criteria: [],
        verify_commands: [],
        max_retries: 1,
        priority: 0,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        queryClient.invalidateQueries({ queryKey: ['project-tasks', targetProjectId] }),
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      setSentInstructions((prev) => [
        ...prev,
        { id: `ins-${created.id}-${Date.now()}`, text, title: `T-${created.id} · ${created.title}`, taskId: created.id, at: new Date().toISOString() },
      ])
      setComposer('')
      setSelectedTaskId(created.id)
      toast('success', '已作为新任务提交', `T-${created.id} 已进入任务队列；来源${task ? ` T-${task.id}` : '当前会话'}。`)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSending(false)
    }
  }

  if (projectId === null && taskId === null) {
    return (
      <EmptyState
        icon={<Bot size={20} />}
        title="还没有选择项目"
        description="在左侧选择一个本地项目后，就可以查看该项目的任务并给 Agent 下达指令。"
      />
    )
  }

  const statusMeta = task ? TASK_STATUS_META[task.status] : null

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* header: task switcher + controls */}
      <div className="flex shrink-0 items-center gap-2 border-b border-border bg-bg-elev px-2.5 py-1.5">
        <Bot size={14} className="shrink-0 text-accent-strong" />
        <select
          className="select h-7 min-w-0 max-w-[340px] flex-1 text-[12px]"
          value={taskId ?? ''}
          onChange={(e) => setSelectedTaskId(e.target.value ? Number(e.target.value) : null)}
          aria-label="选择会话任务"
        >
          <option value="">未选择任务（新建对话）</option>
          {projectTasks.map((t) => (
            <option key={t.id} value={t.id}>
              T-{t.id} · {t.title} · {TASK_STATUS_META[t.status]?.label ?? t.status}
            </option>
          ))}
        </select>
        {task && (
          <button
            type="button"
            className="btn btn-icon h-7 w-7"
            title="刷新任务状态与事件"
            onClick={() => void taskQuery.refetch()}
          >
            <RefreshCw size={13} className={taskQuery.isFetching ? 'animate-spin' : ''} />
          </button>
        )}
        {task && canPause && (
          <button type="button" className="btn btn-sm" disabled={busyAction !== null} onClick={() => void runAction('pause')} title="暂停任务">
            {busyAction === 'pause' ? <Spinner size={11} /> : <CirclePause size={12} />}
            暂停
          </button>
        )}
        {task && canResume && (
          <button type="button" className="btn btn-sm" disabled={busyAction !== null} onClick={() => void runAction('resume')} title="恢复任务">
            {busyAction === 'resume' ? <Spinner size={11} /> : <CirclePlay size={12} />}
            恢复
          </button>
        )}
        {task && canCancel && (
          <button type="button" className="btn btn-sm btn-danger" disabled={busyAction !== null} onClick={() => void runAction('cancel')} title="取消任务">
            {busyAction === 'cancel' ? <Spinner size={11} /> : <CircleStop size={12} />}
            取消
          </button>
        )}
      </div>

      {/* task summary bar */}
      {task && (
        <div className="shrink-0 border-b border-border bg-bg px-3 py-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="mono text-[11px] text-text-faint">T-{task.id}</span>
            <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-text" title={task.title}>
              {task.title}
            </span>
            <TaskStatusBadge status={task.status} />
            {statusMeta?.active && <span className="h-1.5 w-1.5 animate-pulse-dot rounded-full bg-accent" />}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-text-faint">
            <span className="flex items-center gap-1">
              <RoleGlyph roleKey={roleKeyForTask(task)} size={12} />
              {task.role_name || task.role_hint || '未分配'}
            </span>
            {task.assigned_model_key && <span className="mono">{task.assigned_model_key}</span>}
            {task.assigned_account_label && <span>{task.assigned_account_label}</span>}
            {task.branch && <span className="mono">分支 {task.branch}</span>}
            <span>更新于 {formatRelative(task.updated_at)}</span>
            {task.status_detail && <span className="text-text-muted">{task.status_detail}</span>}
          </div>
        </div>
      )}

      {taskQuery.isError && (
        <div className="p-2.5">
          <ErrorState title="无法读取任务详情" message={errorMessage(taskQuery.error)} onRetry={() => void taskQuery.refetch()} compact />
        </div>
      )}

      {/* timeline */}
      <div ref={listRef} className="scroll-area min-h-0 flex-1 overflow-y-auto px-2 py-2">
        {!task ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
            <MessageSquareText size={22} className="text-text-faint" />
            <div className="text-[13px] font-medium text-text">
              {projectTasks.length ? '新建一次 Agent 对话' : '这个项目还没有任务'}
            </div>
            <p className="max-w-[420px] text-[12px] leading-relaxed text-text-muted">
              {projectTasks.length
                ? '在下方输入目标或指令并发送，QuotaForge 会把它创建为一个真实任务交给项目团队执行；也可以在上方选择已有任务继续查看。'
                : '在下方输入目标并发送会创建第一个任务；也可以前往「项目管理」先生成任务计划并确认。'}
            </p>
          </div>
        ) : timeline.length === 0 && !taskQuery.isLoading ? (
          <div className="flex h-full flex-col items-center justify-center gap-1.5 px-6 text-center text-[12px] text-text-muted">
            <Spinner size={13} />
            该任务尚无事件。任务开始执行后，Agent 的工具调用、进度与消息会实时显示在这里。
          </div>
        ) : (
          <div className="space-y-0.5">
            {timeline.map((item, idx) => {
              if (item.kind === 'instruction') {
                return (
                  <div key={item.id} className="my-1 flex justify-end">
                    <div className="max-w-[85%] rounded-[8px] border border-[color-mix(in_srgb,var(--accent)_30%,transparent)] bg-accent-soft px-2.5 py-1.5">
                      <div className="mb-0.5 flex items-center gap-1.5 text-[10.5px] text-accent-strong">
                        <Send size={10} />
                        <span>{item.title}</span>
                        <span className="text-text-faint">{formatClock(item.at)}</span>
                      </div>
                      <div className="whitespace-pre-wrap break-words text-[12px] leading-relaxed text-text">{item.text}</div>
                    </div>
                  </div>
                )
              }
              const ev = item.event
              return (
                <div key={`e-${ev.id}`}>
                  <EventRow event={ev} selected={expanded === ev.id} onClick={() => setExpanded((cur) => (cur === ev.id ? null : ev.id))} />
                  {expanded === ev.id && (
                    <div className="mb-1.5 ml-7 rounded-[6px] border border-border bg-bg px-2.5 py-2 text-[11px]">
                      <div className="mb-1 flex items-center gap-2 text-text-faint">
                        <span className="mono">事件 #{ev.id}</span>
                        <span>{ev.type}</span>
                        <span>{formatRelative(ev.ts)}</span>
                      </div>
                      <pre className="mono max-h-[220px] overflow-auto whitespace-pre-wrap break-words text-[10.5px] leading-relaxed text-text-muted">
                        {JSON.stringify(ev.payload ?? {}, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )
            })}
            {active && (
              <div className="flex items-center gap-1.5 px-2 py-1.5 text-[11px] text-text-faint">
                <Spinner size={11} />
                Agent 正在执行，等待后端事件…
              </div>
            )}
          </div>
        )}
      </div>

      {/* composer */}
      <div className="shrink-0 border-t border-border bg-bg-elev p-2.5">
        {error && (
          <div className="mb-2 flex items-start gap-2 rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-2.5 py-1.5 text-[11.5px] text-danger">
            <AlertTriangle size={12} className="mt-0.5 shrink-0" />
            <span className="min-w-0 flex-1 break-words">{error}</span>
            <button type="button" className="shrink-0 text-text-muted hover:text-text" onClick={() => setError(null)}>
              ✕
            </button>
          </div>
        )}
        <MessageInput
          value={composer}
          onChange={setComposer}
          onSend={() => void sendInstruction()}
          busy={sending}
          disabled={sending}
          placeholder={
            projectTasks.length
              ? '输入目标或追加指令，Enter 发送（创建为新任务交给团队执行），Shift+Enter 换行…'
              : '输入第一个任务的目标，Enter 发送…'
          }
          hint={
            <span className="flex items-center gap-1.5">
              {task ? `追加指令将作为新任务创建（来源 T-${task.id}）` : '提交后会在当前项目中创建任务'}
            </span>
          }
        />
      </div>
    </div>
  )
}
