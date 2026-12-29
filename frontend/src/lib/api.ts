import type {
  Account,
  AccountUsageResponse,
  Artifact,
  CommandRunResult,
  CommandValidateResult,
  DashboardData,
  GitCommitDetail,
  GitDiffData,
  GitLogData,
  GitStatusData,
  HealthInfo,
  ModelInfo,
  Plan,
  Project,
  ProjectDetail,
  Provider,
  ProviderKindSpec,
  QuotaCenterData,
  QuotaDetailData,
  QuotaSnapshot,
  QuotaSyncResultItem,
  Role,
  RoleTemplate,
  RoleVersion,
  SettingsResponse,
  Task,
  TaskDetail,
  TaskEvent,
  TaskRun,
  Team,
  TerminalInfo,
  UsageRecord,
  UsageSummary,
} from './types'

export const API_BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/$/, '')

export class ApiError extends Error {
  status: number
  code?: string
  detail: string

  constructor(status: number, detail: string, code?: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.code = code
  }
}

type QueryValue = string | number | boolean | null | undefined

function withQuery(path: string, query?: Record<string, QueryValue>): string {
  if (!query) return path
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  }
  const qs = params.toString()
  return qs ? `${path}?${qs}` : path
}

async function request<T>(method: string, path: string, body?: unknown, timeoutMs = 20000): Promise<T> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      method,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    })
    const text = await response.text()
    let data: any = null
    if (text) {
      try {
        data = JSON.parse(text)
      } catch {
        data = text
      }
    }
    if (!response.ok) {
      const detail =
        (data && typeof data === 'object' && (data.detail || data.message)) ||
        (typeof data === 'string' && data) ||
        `请求失败（HTTP ${response.status}）`
      const code = data && typeof data === 'object' ? data.code : undefined
      throw new ApiError(response.status, typeof detail === 'string' ? detail : JSON.stringify(detail), code)
    }
    return data as T
  } catch (error) {
    if (error instanceof ApiError) throw error
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiError(408, '请求超时，本地后端未在规定时间内响应')
    }
    throw new ApiError(0, '无法连接本地后端服务（127.0.0.1:8765），请确认后端已启动')
  } finally {
    window.clearTimeout(timer)
  }
}

export function wsUrl(): string {
  if (API_BASE) {
    const base = API_BASE.replace(/^http/, 'ws')
    return `${base}/api/ws`
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}/api/ws`
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  if (error instanceof Error) return error.message
  return String(error)
}

export const api = {
  health: () => request<HealthInfo>('GET', '/api/health', undefined, 5000),

  // ---- dashboard ----
  dashboard: () => request<DashboardData>('GET', '/api/dashboard'),

  // ---- providers / models / accounts ----
  providerKinds: () => request<{ kinds: ProviderKindSpec[] }>('GET', '/api/providers/kinds'),
  providers: () => request<{ providers: Provider[] }>('GET', '/api/providers'),
  createProvider: (payload: Record<string, unknown>) => request<Provider>('POST', '/api/providers', payload),
  updateProvider: (id: number, payload: Record<string, unknown>) => request<Provider>('PATCH', `/api/providers/${id}`, payload),
  deleteProvider: (id: number) => request<{ ok: boolean }>('DELETE', `/api/providers/${id}`),
  checkProvider: (id: number) =>
    request<{ ok: boolean; status: string; message: string; details?: unknown }>('POST', `/api/providers/${id}/check`),
  discoverModels: (id: number, accountId?: number) =>
    request<{ created: number; updated: number; models: ModelInfo[] }>(
      'POST',
      withQuery(`/api/providers/${id}/discover-models`, { account_id: accountId }),
    ),
  addModel: (providerId: number, payload: Record<string, unknown>) =>
    request<ModelInfo>('POST', `/api/providers/${providerId}/models`, payload),
  updateModel: (modelId: number, payload: Record<string, unknown>) =>
    request<ModelInfo>('PATCH', `/api/models/${modelId}`, payload),
  deleteModel: (modelId: number) => request<{ ok: boolean }>('DELETE', `/api/models/${modelId}`),

  accounts: () => request<{ accounts: Account[] }>('GET', '/api/accounts'),
  createAccount: (payload: Record<string, unknown>) => request<Account>('POST', '/api/accounts', payload),
  updateAccount: (id: number, payload: Record<string, unknown>) => request<Account>('PATCH', `/api/accounts/${id}`, payload),
  deleteAccount: (id: number) => request<{ ok: boolean }>('DELETE', `/api/accounts/${id}`),
  setCredential: (id: number, credential: string) =>
    request<Account>('POST', `/api/accounts/${id}/credential`, { credential }),
  deleteCredential: (id: number) => request<Account>('DELETE', `/api/accounts/${id}/credential`),
  checkAccount: (id: number) =>
    request<{ ok: boolean; status: string; message: string; details?: unknown; account: Account }>(
      'POST',
      `/api/accounts/${id}/check`,
    ),
  setAccountStatus: (id: number, status: string, detail = '') =>
    request<Account>('POST', `/api/accounts/${id}/status`, { status, detail }),
  accountUsage: (id: number) => request<AccountUsageResponse>('GET', `/api/accounts/${id}/usage`),

  // ---- teams / roles ----
  roleTemplates: () => request<{ templates: RoleTemplate[] }>('GET', '/api/role-templates'),
  teams: () => request<{ teams: Team[] }>('GET', '/api/teams'),
  createTeam: (payload: Record<string, unknown>) => request<Team>('POST', '/api/teams', payload),
  updateTeam: (id: number, payload: Record<string, unknown>) => request<Team>('PATCH', `/api/teams/${id}`, payload),
  deleteTeam: (id: number) => request<{ ok: boolean }>('DELETE', `/api/teams/${id}`),
  createRole: (teamId: number, payload: Record<string, unknown>) => request<Role>('POST', `/api/teams/${teamId}/roles`, payload),
  updateRole: (id: number, payload: Record<string, unknown>) => request<Role>('PATCH', `/api/roles/${id}`, payload),
  copyRole: (id: number, payload: Record<string, unknown> = {}) => request<Role>('POST', `/api/roles/${id}/copy`, payload),
  deleteRole: (id: number) => request<{ ok: boolean }>('DELETE', `/api/roles/${id}`),
  roleVersions: (id: number) =>
    request<{ role_id: number; current_version: number; versions: RoleVersion[] }>('GET', `/api/roles/${id}/versions`),
  restoreRoleVersion: (id: number, version: number) =>
    request<Role>('POST', `/api/roles/${id}/versions/${version}/restore`),

  // ---- projects / plans / tasks ----
  projects: () => request<{ projects: Project[] }>('GET', '/api/projects'),
  project: (id: number) => request<ProjectDetail>('GET', `/api/projects/${id}`),
  createProject: (payload: Record<string, unknown>) => request<Project>('POST', '/api/projects', payload, 30000),
  updateProject: (id: number, payload: Record<string, unknown>) => request<Project>('PATCH', `/api/projects/${id}`, payload),
  deleteProject: (id: number) => request<{ ok: boolean; note?: string }>('DELETE', `/api/projects/${id}`),
  projectTasks: (id: number, status?: string) =>
    request<{ tasks: Task[] }>('GET', withQuery(`/api/projects/${id}/tasks`, { status })),
  projectPlans: (id: number) => request<{ plans: Plan[] }>('GET', `/api/projects/${id}/plans`),
  generatePlan: (projectId: number, payload: { requirement: string; team_id?: number | null }) =>
    request<Plan>('POST', `/api/projects/${projectId}/plans`, payload, 180000),
  confirmPlan: (planId: number) => request<Plan>('POST', `/api/plans/${planId}/confirm`),
  rejectPlan: (planId: number) => request<Plan>('POST', `/api/plans/${planId}/reject`),
  addPlanTask: (planId: number, payload: Record<string, unknown>) => request<Task>('POST', `/api/plans/${planId}/tasks`, payload),
  createProjectTask: (projectId: number, payload: Record<string, unknown>) =>
    request<Task>('POST', `/api/projects/${projectId}/tasks`, payload),
  updateTask: (taskId: number, payload: Record<string, unknown>) => request<Task>('PATCH', `/api/tasks/${taskId}`, payload),
  deleteTask: (taskId: number) => request<{ ok: boolean }>('DELETE', `/api/tasks/${taskId}`),
  projectArtifacts: (projectId: number) => request<{ artifacts: Artifact[] }>('GET', `/api/projects/${projectId}/artifacts`),

  tasks: (query?: { project_id?: number; status?: string }) =>
    request<{ tasks: Task[] }>('GET', withQuery('/api/tasks', query)),
  task: (taskId: number) => request<TaskDetail>('GET', `/api/tasks/${taskId}`),
  taskEvents: (taskId: number, afterId = 0, limit = 300) =>
    request<{ events: TaskEvent[]; last_id: number }>(
      'GET',
      withQuery(`/api/tasks/${taskId}/events`, { after_id: afterId, limit }),
    ),
  taskRuns: (taskId: number) => request<{ runs: TaskRun[] }>('GET', `/api/tasks/${taskId}/runs`),
  taskDiff: (taskId: number) =>
    request<{ task_id: number; diff: string; stat: Record<string, unknown>; branch: string | null; merged: boolean; merge_commit: string | null }>(
      'GET',
      `/api/tasks/${taskId}/diff`,
    ),
  taskAction: (taskId: number, action: 'pause' | 'resume' | 'cancel' | 'retry' | 'approve' | 'merge' | 'reject', body?: { note?: string }) =>
    request<Task>('POST', `/api/tasks/${taskId}/${action}`, body ?? {}),

  // ---- artifacts ----
  artifacts: (query?: { project_id?: number; task_id?: number; kind?: string }) =>
    request<{ artifacts: Artifact[] }>('GET', withQuery('/api/artifacts', query)),
  artifact: (id: number) => request<Artifact>('GET', `/api/artifacts/${id}`),
  artifactContent: async (id: number): Promise<{ blob: Blob; contentType: string }> => {
    let response: Response
    try {
      response = await fetch(`${API_BASE}/api/artifacts/${id}/content`)
    } catch {
      throw new ApiError(0, '无法连接本地后端，读取成果内容失败')
    }
    if (!response.ok) {
      let detail = `无法读取成果内容（HTTP ${response.status}）`
      try {
        const data = await response.json()
        if (data?.detail) detail = data.detail
      } catch {
        /* ignore */
      }
      throw new ApiError(response.status, detail)
    }
    return { blob: await response.blob(), contentType: response.headers.get('content-type') || 'application/octet-stream' }
  },

  // ---- usage ----
  usageSummary: () => request<UsageSummary>('GET', '/api/usage/summary'),
  usageRecords: (limit = 500) => request<{ records: UsageRecord[] }>('GET', withQuery('/api/usage/records', { limit })),
  addManualUsage: (payload: Record<string, unknown>) => request<UsageRecord>('POST', '/api/usage/records', payload),

  // ---- unified quota center ----
  quotaCenter: () => request<QuotaCenterData>('GET', '/api/quota/center'),
  quotaDetail: (query: Record<string, QueryValue> = {}) =>
    request<QuotaDetailData>('GET', withQuery('/api/quota/detail', query), undefined, 30000),
  quotaSnapshots: (query: { account_id?: number; block_key?: string; limit?: number } = {}) =>
    request<{ items: QuotaSnapshot[]; count: number }>('GET', withQuery('/api/quota/snapshots', query)),
  syncQuotas: (accountId?: number) =>
    request<{ results: QuotaSyncResultItem[] }>('POST', withQuery('/api/quota/sync', { account_id: accountId }), {}, 90000),
  updateQuotaBlocks: (accountId: number, payload: { blocks: Array<Record<string, unknown>>; source?: string; is_estimated?: boolean; mode?: 'replace' | 'merge' }) =>
    request<{ ok: boolean; account?: Account; blocks?: unknown[] }>('PUT', `/api/accounts/${accountId}/quota/blocks`, payload),
  syncAccountQuota: (accountId: number) =>
    request<{ ok: boolean; reason?: string; message?: string; blocks?: unknown[]; account?: Account }>(
      'POST',
      `/api/accounts/${accountId}/quota/sync`,
      {},
      90000,
    ),

  // ---- git (read-only) ----
  gitLog: (projectId: number, limit = 40) =>
    request<GitLogData>('GET', withQuery(`/api/projects/${projectId}/git/log`, { limit }), undefined, 30000),
  gitCommit: (projectId: number, rev: string) =>
    request<GitCommitDetail>('GET', `/api/projects/${projectId}/git/commit/${encodeURIComponent(rev)}`, undefined, 30000),
  gitStatus: (projectId: number) => request<GitStatusData>('GET', `/api/projects/${projectId}/git/status`, undefined, 30000),
  gitDiff: (projectId: number, params: { path?: string; staged?: boolean } = {}) =>
    request<GitDiffData>('GET', withQuery(`/api/projects/${projectId}/git/diff`, params), undefined, 30000),

  // ---- guarded commands & terminal ----
  validateCommand: (projectId: number, command: string) =>
    request<CommandValidateResult>('POST', `/api/projects/${projectId}/commands/validate`, { command }, 8000),
  runCommand: (projectId: number, payload: { command: string; cwd?: string | null; timeout?: number }) =>
    request<CommandRunResult>('POST', `/api/projects/${projectId}/commands/run`, payload, 190000),
  terminalInfo: () => request<TerminalInfo>('GET', '/api/terminal/info'),

  // ---- settings ----
  settings: () => request<SettingsResponse>('GET', '/api/settings'),
  updateSettings: (payload: Record<string, unknown>) => request<SettingsResponse>('PATCH', '/api/settings', payload),
}

/** WebSocket URL for the PTY terminal bridge of one project. */
export function terminalWsUrl(projectId: number): string {
  const base = wsUrl()
  const sep = base.includes('?') ? '&' : '?'
  return `${base.replace(/\/api\/ws$/, '/api/ws/terminal')}${sep}project_id=${encodeURIComponent(String(projectId))}`
}
