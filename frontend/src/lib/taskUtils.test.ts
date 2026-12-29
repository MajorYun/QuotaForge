import { describe, expect, it } from 'vitest'
import type { Task } from './types'
import {
  BOARD_COLUMNS,
  TASK_STATUS_META,
  TASK_STATUS_ORDER,
} from './status'
import {
  canApproveTask,
  canCancelTask,
  canPauseTask,
  canRejectTask,
  canResumeTask,
  canRetryTask,
  isActiveTask,
  isEditableTask,
  layoutDag,
  taskSection,
} from './taskUtils'

function task(id: number, overrides: Partial<Task> = {}): Task {
  return {
    id,
    key: `T-${id}`,
    project_id: 1,
    project_name: 'Demo',
    team_id: 1,
    plan_id: 1,
    title: `Task ${id}`,
    description: '',
    goal: '',
    acceptance_criteria: [],
    role_id: 1,
    role_hint: 'developer',
    role_name: '开发工程师',
    role_template_key: 'developer',
    role_title: '',
    depends_on: [],
    allowed_paths: ['src/'],
    deliverables: [],
    verify_commands: [],
    budget_limit: null,
    max_retries: 1,
    retry_count: 0,
    status: 'pending',
    status_detail: '',
    error_code: null,
    priority: 0,
    order_index: id,
    assigned_account_id: null,
    assigned_account_label: null,
    assigned_model_id: null,
    assigned_model_key: null,
    base_commit: null,
    branch: null,
    worktree_path: null,
    session_id: null,
    summary: '',
    test_report: {},
    audit_report: {},
    feedback: [],
    diff_stat: {},
    approved_at: null,
    merged_at: null,
    merge_commit: null,
    started_at: null,
    finished_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

describe('task status metadata', () => {
  it('covers every status exactly once across board columns', () => {
    const seen = BOARD_COLUMNS.flatMap((column) => column.statuses)
    expect(new Set(seen).size).toBe(seen.length)
    expect(new Set(seen)).toEqual(new Set(TASK_STATUS_ORDER))
    expect(seen.length).toBe(12)
  })

  it('explicitly labels quota, rework, approval and audit states', () => {
    expect(TASK_STATUS_META.quota_exceeded.label).toBe('额度不足')
    expect(TASK_STATUS_META.rework.label).toBe('返工中')
    expect(TASK_STATUS_META.awaiting_approval.label).toBe('待审批')
    expect(TASK_STATUS_META.auditing.label).toBe('审计中')
    expect(TASK_STATUS_META.done.label).toBe('已完成')
  })
})

describe('task action permissions', () => {
  const t = (status: Task['status'], error_code: string | null = null) => ({ status, error_code })

  it('mirrors backend control rules', () => {
    expect(canPauseTask(t('pending'), false)).toBe(true)
    expect(canPauseTask(t('done'), false)).toBe(false)
    expect(canPauseTask(t('auditing'), true)).toBe(true)
    expect(canResumeTask(t('paused'))).toBe(true)
    expect(canResumeTask(t('quota_exceeded'))).toBe(true)
    expect(canResumeTask(t('blocked'))).toBe(true)
    expect(canResumeTask(t('running'))).toBe(false)
    expect(canRetryTask(t('failed'))).toBe(true)
    expect(canRetryTask(t('cancelled'))).toBe(false)
    expect(canApproveTask(t('awaiting_approval'))).toBe(true)
    expect(canApproveTask(t('failed', 'merge_conflict'))).toBe(true)
    expect(canApproveTask(t('failed', 'tests_failed'))).toBe(false)
    expect(canRejectTask(t('awaiting_approval'))).toBe(true)
    expect(canRejectTask(t('pending'))).toBe(false)
    expect(canCancelTask(t('awaiting_approval'))).toBe(true)
    expect(canCancelTask(t('failed', 'merge_conflict'))).toBe(true)
    expect(canCancelTask(t('failed', 'tests_failed'))).toBe(false)
    expect(canCancelTask(t('done'))).toBe(false)
  })

  it('distinguishes active, editable and terminal states', () => {
    expect(isActiveTask('running')).toBe(true)
    expect(isActiveTask('auditing')).toBe(true)
    expect(isActiveTask('awaiting_approval')).toBe(false)
    expect(isEditableTask('paused')).toBe(true)
    expect(isEditableTask('running')).toBe(false)
    expect(taskSection('awaiting_approval')).toBe('needs_you')
    expect(taskSection('running')).toBe('active')
    expect(taskSection('quota_exceeded')).toBe('blocked')
  })
})

describe('layoutDag', () => {
  it('places dependency layers left-to-right and emits one edge per dependency', () => {
    const tasks = [
      task(1, { status: 'done' }),
      task(2, { depends_on: [1] }),
      task(3, { depends_on: [1] }),
      task(4, { depends_on: [2, 3] }),
    ]
    const layout = layoutDag(tasks)
    expect(layout.nodes).toHaveLength(4)
    expect(layout.edges).toHaveLength(4)
    const byId = new Map(layout.nodes.map((n) => [n.task.id, n]))
    expect(byId.get(1)!.layer).toBe(0)
    expect(byId.get(2)!.layer).toBe(1)
    expect(byId.get(3)!.layer).toBe(1)
    expect(byId.get(4)!.layer).toBe(2)
    expect(byId.get(1)!.x).toBeLessThan(byId.get(2)!.x)
    expect(byId.get(2)!.y).not.toBe(byId.get(3)!.y)
    expect(layout.width).toBeGreaterThan(3 * 180)
    expect(layout.edges.every((edge) => edge.path.startsWith('M '))).toBe(true)
  })

  it('ignores dependencies on tasks outside the current filter', () => {
    const layout = layoutDag([task(5, { depends_on: [99] })])
    expect(layout.nodes).toHaveLength(1)
    expect(layout.edges).toHaveLength(0)
    expect(layout.nodes[0].layer).toBe(0)
  })

  it('degrades gracefully instead of recursing forever on a cycle', () => {
    const layout = layoutDag([task(1, { depends_on: [2] }), task(2, { depends_on: [1] })])
    expect(layout.nodes).toHaveLength(2)
    expect(layout.edges).toHaveLength(2)
  })
})
