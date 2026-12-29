import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { AccountStatusBadge, QuotaBar, TaskStatusBadge } from './ui/primitives'
import { EventItem } from './EventItem'
import { parseUnifiedDiff, diffSummary } from './DiffView'
import type { Quota, TaskDetail, TaskEvent } from '../lib/types'

const unknownQuota: Quota = {
  limit: null,
  used: 0,
  remaining: null,
  unit: 'credits',
  source: 'unknown',
  is_estimated: false,
  updated_at: null,
  exhausted: false,
  unknown: true,
}

const knownQuota: Quota = {
  limit: 1000,
  used: 200,
  remaining: 800,
  unit: 'credits',
  source: 'manual',
  is_estimated: false,
  updated_at: null,
  exhausted: false,
  unknown: false,
}

describe('QuotaBar', () => {
  it('shows 未知 for an unknown balance instead of inventing zero', () => {
    const { container } = render(<QuotaBar quota={unknownQuota} unsupportedRealtime />)
    expect(container.textContent).toContain('未知')
    expect(container.textContent).toContain('平台不支持实时查询')
    expect(container.textContent).not.toContain('剩余 0')
  })

  it('renders known remaining amounts and source labels', () => {
    const { container } = render(<QuotaBar quota={knownQuota} />)
    expect(container.textContent).toContain('800')
    expect(container.textContent).toContain('剩余 / 1,000')
    expect(container.textContent).toContain('手动补录')
  })

  it('uses compact density for dashboard strips', () => {
    const { container } = render(<QuotaBar quota={knownQuota} compact />)
    expect(container.textContent).toContain('剩余 800')
    expect(container.textContent).not.toContain('已用')
  })
})

describe('status badges', () => {
  it('labels quota_exceeded, awaiting approval and account problems explicitly', () => {
    const { rerender } = render(<TaskStatusBadge status="quota_exceeded" />)
    expect(screen.getByText('额度不足')).toBeInTheDocument()
    rerender(<TaskStatusBadge status="awaiting_approval" />)
    expect(screen.getByText('待审批')).toBeInTheDocument()
    rerender(<AccountStatusBadge status="auth_expired" />)
    expect(screen.getByText('授权过期')).toBeInTheDocument()
  })
})

const baseTask = {
  id: 7,
  role_name: '开发工程师',
  role_template_key: 'developer',
} as unknown as TaskDetail

function event(type: string, message: string, payload: Record<string, any> = {}, level = 'info'): TaskEvent {
  return { id: 1, task_id: 7, project_id: 1, run_id: 1, ts: '2026-12-29T04:00:00Z', type, level, message, payload }
}

describe('EventItem', () => {
  it('renders real result messages as assistant output', () => {
    const { container } = render(
      <EventItem task={baseTask} event={event('result', '已交付 1 个文件', { text: '## 实现说明\n\n- 已完成状态栏组件', is_mock: true })} />,
    )
    expect(container.textContent).toContain('执行结果')
    expect(container.textContent).toContain('实现说明')
    expect(container.textContent).toContain('模拟')
  })

  it('renders tool calls with tool name and path', () => {
    const { container } = render(
      <EventItem task={baseTask} event={event('tool', '写入 src/status.py', { tool: 'write_file', path: 'src/status.py' })} />,
    )
    expect(container.textContent).toContain('write_file')
    expect(container.textContent).toContain('src/status.py')
  })

  it('renders test failures with command output and failure reasons', () => {
    const { container } = render(
      <EventItem
        task={baseTask}
        event={event('test_result', '验证未通过', {
          passed: false,
          failures: ['缺少边界条件测试'],
          commands: [{ command: 'pytest tests/', passed: false, exit_code: 1, output: '1 failed' }],
        })}
      />,
    )
    expect(container.textContent).toContain('测试与验证结果')
    expect(container.textContent).toContain('未通过')
    expect(container.textContent).toContain('pytest tests/')
    expect(container.textContent).toContain('缺少边界条件测试')
  })

  it('renders provider errors with error code and message', () => {
    const { container } = render(
      <EventItem task={baseTask} event={event('error', '工作目录不存在', { code: 'worktree_missing' }, 'error')} />,
    )
    expect(container.textContent).toContain('执行异常')
    expect(container.textContent).toContain('worktree_missing')
    expect(container.textContent).toContain('工作目录不存在')
  })

  it('renders usage events with unit and simulated badges', () => {
    const { container } = render(
      <EventItem
        task={baseTask}
        event={event('usage', '', { credits: 1.5, unit: 'credits', tokens_in: 800, tokens_out: 400, source: 'simulated', is_estimated: true })}
      />,
    )
    expect(container.textContent).toContain('1.5 credits')
    expect(container.textContent).toContain('1200 tokens')
    expect(container.textContent).toContain('模拟')
  })
})

describe('unified diff parsing', () => {
  it('counts additions and deletions per file and handles multiple files', () => {
    const diff = [
      'diff --git a/src/a.py b/src/a.py',
      'index 111..222 100644',
      '--- a/src/a.py',
      '+++ b/src/a.py',
      '@@ -1,2 +1,3 @@',
      ' line one',
      '-old line',
      '+new line',
      '+another line',
      'diff --git a/docs/b.md b/docs/b.md',
      'new file mode 100644',
      '--- /dev/null',
      '+++ b/docs/b.md',
      '@@ -0,0 +1,1 @@',
      '+# Title',
    ].join('\n')
    const files = parseUnifiedDiff(diff)
    expect(files).toHaveLength(2)
    expect(files[0].path).toBe('src/a.py')
    expect(files[0].additions).toBe(2)
    expect(files[0].deletions).toBe(1)
    expect(files[1].path).toBe('docs/b.md')
    expect(diffSummary(diff)).toEqual({ files: 2, additions: 3, deletions: 1 })
  })

  it('returns an empty list for empty input', () => {
    expect(parseUnifiedDiff('')).toEqual([])
  })
})
