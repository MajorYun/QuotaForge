import type { Task, TaskStatus } from './types'

export const ACTIVE_STATUSES: TaskStatus[] = ['running', 'auditing']
export const EDITABLE_STATUSES: TaskStatus[] = ['draft', 'pending', 'rework', 'paused', 'quota_exceeded', 'blocked', 'failed']
export const OPEN_STATUSES: TaskStatus[] = [
  'draft',
  'pending',
  'running',
  'auditing',
  'awaiting_approval',
  'rework',
  'quota_exceeded',
  'blocked',
  'paused',
]

export function isActiveTask(status: TaskStatus | string): boolean {
  return ACTIVE_STATUSES.includes(status as TaskStatus)
}

export function taskActiveStatus(status: TaskStatus | string): boolean {
  return isActiveTask(status)
}

export function isEditableTask(status: TaskStatus | string): boolean {
  return EDITABLE_STATUSES.includes(status as TaskStatus)
}

export function isTerminalTask(status: TaskStatus | string): boolean {
  return status === 'done' || status === 'failed' || status === 'cancelled'
}

export function taskActions(status: TaskStatus): {
  pause: boolean
  resume: boolean
  cancel: boolean
  retry: boolean
  approve: boolean
  reject: boolean
  edit: boolean
  reassign: boolean
} {
  const edit = isEditableTask(status)
  return {
    pause: status === 'pending' || status === 'rework' || status === 'running' || status === 'auditing',
    resume: status === 'paused' || status === 'quota_exceeded' || status === 'blocked',
    cancel: status !== 'done' && status !== 'cancelled' && status !== 'failed',
    retry: status === 'failed',
    approve: status === 'awaiting_approval' || (status === 'failed' && false),
    reject: status === 'awaiting_approval',
    edit,
    reassign: edit,
  }
}

/** Cancel is allowed for everything except done/cancelled, and for failed tasks only when retrying merge makes sense.
 *  The engine rejects cancelling ordinary failed tasks, so we only expose it for non-failed states. */
export function canCancelTask(task: Pick<Task, 'status' | 'error_code'>): boolean {
  if (task.status === 'done' || task.status === 'cancelled') return false
  if (task.status === 'failed') return task.error_code === 'merge_conflict'
  return true
}

export function canRetryTask(task: Pick<Task, 'status' | 'error_code'>): boolean {
  return task.status === 'failed'
}

export function canApproveTask(task: Pick<Task, 'status' | 'error_code'>): boolean {
  return task.status === 'awaiting_approval' || (task.status === 'failed' && task.error_code === 'merge_conflict')
}

export function canRejectTask(task: Pick<Task, 'status'>): boolean {
  return task.status === 'awaiting_approval'
}

export function canPauseTask(task: Pick<Task, 'status'>, active: boolean): boolean {
  if (active) return true
  return task.status === 'pending' || task.status === 'rework'
}

export function canResumeTask(task: Pick<Task, 'status'>): boolean {
  return task.status === 'paused' || task.status === 'quota_exceeded' || task.status === 'blocked'
}

export type SectionKey = 'needs_you' | 'active' | 'queued' | 'blocked' | 'closed'

export function taskSection(status: TaskStatus): SectionKey {
  if (status === 'awaiting_approval') return 'needs_you'
  if (status === 'running' || status === 'auditing') return 'active'
  if (status === 'pending' || status === 'draft' || status === 'rework') return 'queued'
  if (status === 'blocked' || status === 'paused' || status === 'quota_exceeded' || status === 'failed') return 'blocked'
  return 'closed'
}

export const SECTION_LABEL: Record<SectionKey, string> = {
  needs_you: '待你审批',
  active: '正在执行',
  queued: '排队与规划',
  blocked: '中止与阻塞',
  closed: '已结束',
}

export function roleKeyForTask(task: Task): string {
  return task.role_template_key || task.role_hint || 'custom'
}

export interface DagNode {
  task: Task
  x: number
  y: number
  w: number
  h: number
  layer: number
  row: number
}

export interface DagEdge {
  from: string
  to: string
  path: string
}

export interface DagLayout {
  nodes: DagNode[]
  edges: DagEdge[]
  width: number
  height: number
}

/** Layered DAG layout. Unknown dependency ids are ignored; cycles (impossible via API) degrade gracefully. */
export function layoutDag(tasks: Task[]): DagLayout {
  const NODE_W = 180
  const NODE_H = 56
  const COL_GAP = 64
  const ROW_GAP = 18
  const PAD = 28

  const ids = new Set(tasks.map((t) => t.id))
  const byId = new Map(tasks.map((t) => [t.id, t]))
  const memo = new Map<number, number>()
  const visiting = new Set<number>()

  const depthOf = (id: number): number => {
    if (memo.has(id)) return memo.get(id) as number
    if (visiting.has(id)) return 0
    visiting.add(id)
    const task = byId.get(id)
    const deps = (task?.depends_on || []).filter((d) => ids.has(d))
    const depth = deps.length ? Math.max(...deps.map((d) => depthOf(d) + 1)) : 0
    visiting.delete(id)
    memo.set(id, depth)
    return depth
  }

  const layers = new Map<number, Task[]>()
  for (const task of tasks) {
    const layer = depthOf(task.id)
    if (!layers.has(layer)) layers.set(layer, [])
    ;(layers.get(layer) as Task[]).push(task)
  }
  const orderedLayers = Array.from(layers.keys()).sort((a, b) => a - b)
  const maxLayer = orderedLayers.length ? orderedLayers[orderedLayers.length - 1] : 0
  const maxRows = Math.max(1, ...orderedLayers.map((layer) => (layers.get(layer) as Task[]).length))
  // Center shorter layers vertically relative to the tallest layer.
  const contentHeight = maxRows * NODE_H + (maxRows - 1) * ROW_GAP

  const nodes: DagNode[] = []
  const pos = new Map<number, DagNode>()
  for (const layer of orderedLayers) {
    const rowTasks = (layers.get(layer) as Task[]).slice().sort((a, b) => a.order_index - b.order_index || a.id - b.id)
    const layerHeight = rowTasks.length * NODE_H + (rowTasks.length - 1) * ROW_GAP
    const offsetY = PAD + (contentHeight - layerHeight) / 2
    rowTasks.forEach((task, row) => {
      const node: DagNode = {
        task,
        x: PAD + layer * (NODE_W + COL_GAP),
        y: offsetY + row * (NODE_H + ROW_GAP),
        w: NODE_W,
        h: NODE_H,
        layer,
        row,
      }
      nodes.push(node)
      pos.set(task.id, node)
    })
  }

  const edges: DagEdge[] = []
  for (const task of tasks) {
    const to = pos.get(task.id)
    if (!to) continue
    for (const depId of task.depends_on || []) {
      const from = pos.get(depId)
      if (!from) continue
      const x1 = from.x + from.w
      const y1 = from.y + from.h / 2
      const x2 = to.x
      const y2 = to.y + to.h / 2
      const bend = Math.max(28, (x2 - x1) / 2)
      edges.push({
        from: String(depId),
        to: String(task.id),
        path: `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`,
      })
    }
  }

  return {
    nodes,
    edges,
    width: PAD * 2 + (maxLayer + 1) * NODE_W + maxLayer * COL_GAP,
    height: PAD * 2 + contentHeight,
  }
}

export function sortTasksForBoard(tasks: Task[]): Task[] {
  return tasks.slice().sort((a, b) => b.priority - a.priority || a.order_index - b.order_index || a.id - b.id)
}
