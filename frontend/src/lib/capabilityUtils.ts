import type {
  Expert,
  ExpertCategory,
  McpServer,
  SecurityEvent,
  Skill,
  SkillCapability,
  TrustedSource,
} from './types'

// ---------------------------------------------------------------------------
// Honest status maps for the capability centre + security centre
// ---------------------------------------------------------------------------

/** Labels for the 6 review states returned by `GET /api/security/overview`. */
export const REVIEW_STATE_META: Record<string, { label: string; tone: 'neutral' | 'accent' | 'success' | 'danger' | 'warn' | 'info' | 'violet'; hint: string }> = {
  trusted_builtin: { label: '内置可信', tone: 'accent', hint: '本仓库自带，随代码一起提交与审核' },
  reviewed: { label: '已审核', tone: 'success', hint: '人工或自动化审核通过，可启用' },
  pending: { label: '待审核', tone: 'warn', hint: '尚未完成审核，不可启用' },
  disabled: { label: '已禁用', tone: 'neutral', hint: '被用户或管理员停用' },
  risk: { label: '风险发现', tone: 'danger', hint: '存在未解决的权限或行为风险' },
  unknown: { label: '来源未知', tone: 'violet', hint: '无法确认发布者与完整性' },
}

export function reviewStateLabel(state: string): string {
  return REVIEW_STATE_META[state]?.label ?? state
}

export function reviewStateTone(state: string): 'neutral' | 'accent' | 'success' | 'danger' | 'warn' | 'info' | 'violet' {
  return REVIEW_STATE_META[state]?.tone ?? 'neutral'
}

/** A source may only be enabled when the backend marked it reviewed or builtin. */
export function sourceEnableHint(source: TrustedSource): string {
  if (source.review_state === 'trusted_builtin') return '内置可信来源，随仓库一同审核'
  if (source.review_state === 'reviewed') return source.locked ? '已审核但被锁定，需先解锁并移出锁定状态' : '已审核，可在权限范围内启用'
  if (source.review_state === 'pending') return '待审核：未经审核不得启用（由后端强制拒绝）'
  if (source.review_state === 'risk') return '风险发现：修复风险并通过审核前不可启用'
  if (source.review_state === 'disabled') return '已禁用并锁定，需重新审核后才可启用'
  return '来源未知：无法确认发布者与完整性，不可启用'
}

export const TOOL_STATE_META: Record<string, { label: string; tone: 'success' | 'warn' | 'neutral' | 'danger' | 'info'; hint: string }> = {
  available: { label: '可用', tone: 'success', hint: '后端已提供真实接口' },
  readonly: { label: '只读', tone: 'warn', hint: '当前只能读取，写操作需要后端接口' },
  guarded: { label: '受守卫', tone: 'info', hint: '通过白名单命令守卫执行，不是任意命令' },
  unavailable: { label: '不可用', tone: 'neutral', hint: '后端尚未提供该能力接口' },
}

export function toolStateMeta(state: string) {
  return TOOL_STATE_META[state] ?? { label: state, tone: 'neutral' as const, hint: '' }
}

export const SEVERITY_META: Record<string, { label: string; tone: 'neutral' | 'accent' | 'success' | 'danger' | 'warn' | 'info' | 'violet' }> = {
  info: { label: '信息', tone: 'info' },
  warn: { label: '警告', tone: 'warn' },
  warning: { label: '警告', tone: 'warn' },
  danger: { label: '严重', tone: 'danger' },
  error: { label: '错误', tone: 'danger' },
  critical: { label: '严重', tone: 'danger' },
}

export function severityMeta(sev: string) {
  return SEVERITY_META[sev] ?? { label: sev || '信息', tone: 'neutral' as const }
}

export const EVENT_KIND_LABEL: Record<string, string> = {
  source: '来源',
  permission: '权限',
  extension: '扩展',
  approval: '审批',
  policy: '策略',
  task: '任务',
}

export function eventKindLabel(kind: string): string {
  return EVENT_KIND_LABEL[kind] ?? kind
}

export const SECURITY_EVENT_KINDS = ['source', 'permission', 'extension', 'approval', 'policy']
export const SECURITY_EVENT_SEVERITIES = ['info', 'warn', 'danger', 'error']

export const MCP_STATUS_META: Record<string, { label: string; tone: 'neutral' | 'success' | 'danger' | 'warn' | 'info'; hint: string }> = {
  unknown: { label: '未检查', tone: 'neutral', hint: '尚未完成连接检查，状态保持 unknown' },
  connected: { label: '已连接', tone: 'success', hint: '真实握手与 tools/list 成功' },
  error: { label: '故障', tone: 'danger', hint: '真实启动或握手失败' },
  unsupported: { label: '不支持', tone: 'warn', hint: '不支持的传输类型' },
  disabled: { label: '已停用', tone: 'neutral', hint: '服务器已停用' },
}

export function mcpStatusMeta(server: Pick<McpServer, 'status' | 'enabled'>) {
  if (!server.enabled) return MCP_STATUS_META.disabled
  return MCP_STATUS_META[server.status] ?? { label: server.status, tone: 'neutral' as const, hint: '' }
}

/** Unavailable skill operations are reported by the backend with a note; never fake success. */
export function capabilityAvailable(cap: SkillCapability | undefined): boolean {
  return !!cap && cap.state === 'available'
}

export function expertSourceLabel(expert: Pick<Expert, 'builtin' | 'source'>): string {
  return expert.builtin ? '内置模板' : '自定义专家'
}

export function expertSearchText(expert: Expert): string {
  return [expert.name, expert.title, expert.description, expert.template_key, ...(expert.category_labels || [])]
    .join(' ')
    .toLowerCase()
}

export function skillSearchText(skill: Skill): string {
  return [skill.name, skill.summary, skill.category, skill.key, ...(skill.scenarios || [])].join(' ').toLowerCase()
}

export function categoryLabel(categories: ExpertCategory[], key: string): string {
  return categories.find((c) => c.key === key)?.label ?? key
}

// ---------------------------------------------------------------------------
// Safe local export helpers (CSV escapes formulas to avoid spreadsheet injection)
// ---------------------------------------------------------------------------
function csvCell(value: unknown): string {
  const text = value === null || value === undefined ? '' : String(value)
  const safe = /^[=+\-@\t\r]/.test(text) ? `'${text}` : text
  return `"${safe.replace(/"/g, '""')}"`
}

export function eventsToCsv(events: SecurityEvent[]): string {
  const header = ['时间', '类型', '级别', '操作者', '对象', '动作', '详情', '范围', '结果']
  const rows = events.map((e) => [
    e.at ?? '',
    eventKindLabel(e.kind),
    severityMeta(e.severity).label,
    e.actor,
    e.subject,
    e.action,
    e.detail,
    e.scope,
    e.outcome,
  ])
  return '\uFEFF' + [header, ...rows].map((row) => row.map(csvCell).join(',')).join('\r\n')
}

export function downloadTextFile(filename: string, content: string, mime = 'text/plain;charset=utf-8') {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

// ---------------------------------------------------------------------------
// Simple line diff for prompt version comparison (LCS based, bounded input)
// ---------------------------------------------------------------------------
export interface DiffLine {
  type: 'same' | 'add' | 'del'
  text: string
}

export function lineDiff(before: string, after: string): DiffLine[] {
  // An empty side has zero lines (not one empty line), so adding to an empty prompt is +N, not -1 +N.
  const split = (text: string) => (text === '' ? [] : text.replace(/\r\n/g, '\n').split('\n'))
  const a = split(before ?? '')
  const b = split(after ?? '')
  // Guard against pathological sizes: fall back to a naive full replacement view.
  if (a.length * b.length > 400_000) {
    return [
      ...a.map((text) => ({ type: 'del' as const, text })),
      ...b.map((text) => ({ type: 'add' as const, text })),
    ]
  }
  const dp: Uint32Array[] = Array.from({ length: a.length + 1 }, () => new Uint32Array(b.length + 1))
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  const out: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ type: 'same', text: a[i] })
      i += 1
      j += 1
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      out.push({ type: 'del', text: a[i] })
      i += 1
    } else {
      out.push({ type: 'add', text: b[j] })
      j += 1
    }
  }
  while (i < a.length) out.push({ type: 'del', text: a[i++] })
  while (j < b.length) out.push({ type: 'add', text: b[j++] })
  return out
}

export function diffStats(lines: DiffLine[]): { added: number; removed: number } {
  let added = 0
  let removed = 0
  for (const l of lines) {
    if (l.type === 'add') added += 1
    else if (l.type === 'del') removed += 1
  }
  return { added, removed }
}
