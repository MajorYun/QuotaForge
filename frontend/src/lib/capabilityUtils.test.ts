import { describe, expect, it } from 'vitest'
import {
  capabilityAvailable,
  diffStats,
  eventsToCsv,
  eventKindLabel,
  lineDiff,
  mcpStatusMeta,
  reviewStateLabel,
  reviewStateTone,
  severityMeta,
  sourceEnableHint,
  toolStateMeta,
} from './capabilityUtils'
import type { SecurityEvent, TrustedSource } from './types'

function source(overrides: Partial<TrustedSource>): TrustedSource {
  return {
    id: 1,
    name: 'acme/plugin',
    kind: 'extension',
    url: '',
    publisher: 'acme',
    version: '1.0.0',
    commit: '',
    checksum: '',
    signature: '',
    signature_state: 'unknown',
    review_state: 'pending',
    reviewed_at: null,
    note: '',
    dependencies: [],
    permissions: [],
    locked: false,
    pinned_version: '',
    scan_state: 'not_run',
    scan_detail: '',
    updated_at: null,
    ...overrides,
  }
}

function event(overrides: Partial<SecurityEvent>): SecurityEvent {
  return {
    id: 1,
    at: '2026-01-02T03:04:05Z',
    kind: 'source',
    severity: 'info',
    actor: 'user',
    subject: 'acme/plugin',
    action: 'source.create',
    detail: '',
    scope: 'global',
    outcome: 'ok',
    extra: '',
    ...overrides,
  }
}

describe('review states', () => {
  it('labels all six states honestly (never "安全")', () => {
    expect(reviewStateLabel('trusted_builtin')).toBe('内置可信')
    expect(reviewStateLabel('reviewed')).toBe('已审核')
    expect(reviewStateLabel('pending')).toBe('待审核')
    expect(reviewStateLabel('disabled')).toBe('已禁用')
    expect(reviewStateLabel('risk')).toBe('风险发现')
    expect(reviewStateLabel('unknown')).toBe('来源未知')
    for (const state of ['trusted_builtin', 'reviewed', 'pending', 'disabled', 'risk', 'unknown']) {
      expect(reviewStateLabel(state)).not.toContain('安全')
    }
    expect(reviewStateTone('risk')).toBe('danger')
    expect(reviewStateTone('pending')).toBe('warn')
    expect(reviewStateTone('reviewed')).toBe('success')
  })

  it('only reviewed / builtin sources are described as enableable', () => {
    expect(sourceEnableHint(source({ review_state: 'reviewed' }))).toContain('可')
    expect(sourceEnableHint(source({ review_state: 'reviewed', locked: true }))).toContain('锁定')
    expect(sourceEnableHint(source({ review_state: 'pending' }))).toContain('不得启用')
    expect(sourceEnableHint(source({ review_state: 'risk' }))).toContain('不可启用')
    expect(sourceEnableHint(source({ review_state: 'disabled' }))).toContain('需重新审核')
    expect(sourceEnableHint(source({ review_state: 'unknown' }))).toContain('不可启用')
    expect(sourceEnableHint(source({ review_state: 'trusted_builtin' }))).toContain('内置可信')
  })
})

describe('tool / mcp / severity maps', () => {
  it('maps development tool states', () => {
    expect(toolStateMeta('available').label).toBe('可用')
    expect(toolStateMeta('readonly').label).toBe('只读')
    expect(toolStateMeta('guarded').label).toBe('受守卫')
    expect(toolStateMeta('unavailable').label).toBe('不可用')
    expect(toolStateMeta('something-else').label).toBe('something-else')
  })

  it('disabled MCP server overrides raw status', () => {
    expect(mcpStatusMeta({ status: 'connected', enabled: false }).label).toBe('已停用')
    expect(mcpStatusMeta({ status: 'unknown', enabled: true }).label).toBe('未检查')
    expect(mcpStatusMeta({ status: 'connected', enabled: true }).label).toBe('已连接')
    expect(mcpStatusMeta({ status: 'error', enabled: true }).tone).toBe('danger')
    expect(mcpStatusMeta({ status: 'unsupported', enabled: true }).label).toBe('不支持')
  })

  it('maps severities and event kinds', () => {
    expect(severityMeta('warning').label).toBe('警告')
    expect(severityMeta('error').tone).toBe('danger')
    expect(severityMeta('critical').tone).toBe('danger')
    expect(severityMeta('info').tone).toBe('info')
    expect(eventKindLabel('source')).toBe('来源')
    expect(eventKindLabel('approval')).toBe('审批')
    expect(eventKindLabel('custom-kind')).toBe('custom-kind')
  })

  it('capabilityAvailable is true only when backend reports available', () => {
    expect(capabilityAvailable({ state: 'available', note: '' })).toBe(true)
    expect(capabilityAvailable({ state: 'unavailable', note: 'no api' })).toBe(false)
    expect(capabilityAvailable(undefined)).toBe(false)
  })
})

describe('lineDiff', () => {
  it('marks unchanged, added and removed lines', () => {
    const lines = lineDiff('a\nb\nc', 'a\nB\nc')
    expect(lines.map((l) => `${l.type[0]}:${l.text}`)).toEqual(['s:a', 'd:b', 'a:B', 's:c'])
    expect(diffStats(lines)).toEqual({ added: 1, removed: 1 })
  })

  it('normalises CRLF and handles empty inputs', () => {
    expect(lineDiff('', '').every((l) => l.type === 'same')).toBe(true)
    const added = lineDiff('', 'x\ny')
    expect(diffStats(added)).toEqual({ added: 2, removed: 0 })
    const removed = lineDiff('a\r\nb', '')
    expect(diffStats(removed)).toEqual({ added: 0, removed: 2 })
  })

  it('falls back to full replacement for very large inputs', () => {
    const big = Array.from({ length: 700 }, (_, i) => `line-${i}`).join('\n')
    const lines = lineDiff(big, big.replace('line-0', 'changed'))
    expect(lines.length).toBe(1400)
    expect(diffStats(lines)).toEqual({ added: 700, removed: 700 })
  })
})

describe('eventsToCsv', () => {
  it('has a BOM, header row and one quoted row per event', () => {
    const csv = eventsToCsv([event({ detail: '登记来源 acme/plugin' })])
    expect(csv.startsWith('\uFEFF')).toBe(true)
    const rows = csv.slice(1).split('\r\n')
    expect(rows).toHaveLength(2)
    expect(rows[0]).toBe('"时间","类型","级别","操作者","对象","动作","详情","范围","结果"')
    expect(rows[1]).toContain('"来源"')
    expect(rows[1]).toContain('"登记来源 acme/plugin"')
  })

  it('escapes double quotes and neutralises spreadsheet formulas', () => {
    const csv = eventsToCsv([
      event({ action: '=cmd|calc', detail: 'a "quoted" value' }),
      event({ id: 2, subject: '+SUM(A1)', detail: '@danger' }),
    ])
    const rows = csv.slice(1).split('\r\n')
    expect(rows[1]).toContain(`"'=cmd|calc"`)
    expect(rows[1]).toContain(`"a ""quoted"" value"`)
    expect(rows[2]).toContain(`"'+SUM(A1)"`)
    expect(rows[2]).toContain(`"'@danger"`)
  })
})
