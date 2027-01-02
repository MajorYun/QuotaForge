import type {
  Account,
  BudgetOverview,
  BudgetUnit,
  AccountUsageResponse,
  Artifact,
  CommandRunResult,
  CommandValidateResult,
  DashboardData,
  DevToolsResponse,
  Expert,
  ExpertCategoriesResponse,
  ExpertCreatePayload,
  ExpertsResponse,
  ExpertVersion,
  ExtensionSummary,
  GitCommitDetail,
  GitDiffData,
  GitLogData,
  GitStatusData,
  HealthInfo,
  Connector,
  ConnectorTestResult,
  ConnectorsResponse,
  DebugCommandResult,
  DebugSessionView,
  ExtensionCatalogResponse,
  ExtensionInstallRecord,
  GitCommitResult,
  GitPrResult,
  GitPushResult,
  GitStageResult,
  GitHubAccount,
  GitHubImportResponse,
  GitHubRepositoriesResponse,
  McpServer,
  McpServerCreate,
  McpTestResult,
  McpVersionsResponse,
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
  SecurityApproval,
  SecurityApprovalCreate,
  SecurityApprovalDecide,
  SecurityApprovalsResponse,
  SecurityEvent,
  SecurityEventsResponse,
  SecurityOverview,
  SecuritySourceCreate,
  SecuritySourceUpdate,
  SettingsResponse,
  LifecycleState,
  UpdateChannel,
  UpdateCheckResult,
  UpdateNetworkMode,
  UpdateConfirmResult,
  UpdateOffer,
  UpdateStatus,
  Skill,
  SkillAttachmentsResponse,
  SkillFileResponse,
  SkillInstallPayload,
  SkillScope,
  SkillsResponse,
  SkillVersionsResponse,
  SourceFilesResponse,
  SourceVersionsResponse,
  VersionDiff,
  Task,
  TaskDetail,
  TaskEvent,
  TaskRun,
  Team,
  TerminalInfo,
  TrustedSource,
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
      const raw =
        (data && typeof data === 'object' && (data.detail ?? data.message)) ||
        (typeof data === 'string' && data) ||
        `请求失败（HTTP ${response.status}）`
      let code: string | undefined = data && typeof data === 'object' && typeof data.code === 'string' ? data.code : undefined
      let detail: string
      if (raw && typeof raw === 'object') {
        const obj = raw as Record<string, unknown>
        if (typeof obj.code === 'string') code = obj.code as string
        detail = typeof obj.message === 'string' ? (obj.message as string) : JSON.stringify(raw)
      } else {
        detail = typeof raw === 'string' ? raw : JSON.stringify(raw)
      }
      throw new ApiError(response.status, detail, code)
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

async function requestRawJson<T>(path: string, init: RequestInit, timeoutMs = 30000): Promise<T> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`${API_BASE}${path}`, { ...init, signal: controller.signal })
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
      throw new ApiError(response.status, typeof detail === 'string' ? detail : JSON.stringify(detail))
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

async function downloadBinary(path: string, timeoutMs = 30000): Promise<{ blob: Blob; filename: string | null }> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`${API_BASE}${path}`, { signal: controller.signal })
    if (!response.ok) {
      let detail = `下载失败（HTTP ${response.status}）`
      try {
        const data = await response.json()
        if (data?.detail) detail = data.detail
      } catch {
        /* ignore */
      }
      throw new ApiError(response.status, detail)
    }
    const cd = response.headers.get('content-disposition') || ''
    const match = /filename="?([^";]+)"?/i.exec(cd)
    return { blob: await response.blob(), filename: match ? match[1] : null }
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
  budgets: () => request<BudgetOverview>('GET', '/api/budgets'),
  setBudgetPolicy: (payload: {scope:string;scopeId:number|null;unit:BudgetUnit;window:string;cap:number|null;confirmed:boolean}) =>
    request('PUT','/api/budgets/policies',payload),
  setBudgetBounds: (payload: {providerId:number;bounds:Partial<Record<BudgetUnit,number>>;confirmed:boolean}) =>
    request('PUT','/api/budgets/bounds',payload),
  reconcileBudget: (payload:{callId:string;actual:number;evidence:string;confirmed:boolean}) =>
    request('POST','/api/budgets/reconcile',payload),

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
  lifecycleState: () => request<LifecycleState>('GET', '/api/lifecycle/state'),
  updatesStatus: () => request<UpdateStatus>('GET', '/api/updates/status'),
  checkUpdates: (payload: { channel: UpdateChannel; arch?: string; networkMode?: UpdateNetworkMode }) =>
    request<UpdateCheckResult>('POST', '/api/updates/check', payload, 45000),
  confirmUpdate: (payload: { channel: UpdateChannel; offer: UpdateOffer; arch?: string }) =>
    request<UpdateConfirmResult>('POST', '/api/updates/confirm', payload),
  verifyUpdateInstall: (payload: {
    channel: UpdateChannel
    offer: UpdateOffer
    confirmationId: string
    arch?: string
  }) =>
    request<{ allowed: boolean; code?: string; message: string }>('POST', '/api/updates/verify-install', payload),

  // ---- phase 3: capability centre (experts / skills / devtools) ----
  expertCategories: () => request<ExpertCategoriesResponse>('GET', '/api/experts/categories'),
  experts: (query: { category?: string; query?: string; favorite?: boolean } = {}) =>
    request<ExpertsResponse>('GET', withQuery('/api/experts', query)),
  createExpert: (payload: ExpertCreatePayload) => request<Expert>('POST', '/api/experts', payload),
  updateExpert: (expertId: string, payload: Record<string, unknown>) =>
    request<Expert>('PATCH', `/api/experts/${encodeURIComponent(expertId)}`, payload),
  duplicateExpert: (expertId: string) =>
    request<Expert>('POST', `/api/experts/${encodeURIComponent(expertId)}/duplicate`, {}),
  deleteExpert: (expertId: string) =>
    request<{ deleted: boolean; expert_id: string }>('DELETE', `/api/experts/${encodeURIComponent(expertId)}`),
  expertVersions: (expertId: string) =>
    request<{ versions: ExpertVersion[]; note?: string }>('GET', `/api/experts/${encodeURIComponent(expertId)}/versions`),
  setRoleFavorite: (roleId: number, favorite: boolean) =>
    request<{ role_id: number; favorite: boolean }>('POST', `/api/roles/${roleId}/favorite`, { favorite }),

  skills: (query: { category?: string; query?: string } = {}) =>
    request<SkillsResponse>('GET', withQuery('/api/skills', query)),
  skill: (skillKey: string) => request<{ skill: Skill; capabilities: SkillsResponse['capabilities'] }>('GET', `/api/skills/${encodeURIComponent(skillKey)}`),
  skillFile: (skillKey: string, path = 'SKILL.md') =>
    request<SkillFileResponse>('GET', withQuery(`/api/skills/${encodeURIComponent(skillKey)}/file`, { path })),
  skillAttachments: (skillKey: string) =>
    request<SkillAttachmentsResponse>('GET', `/api/skills/${encodeURIComponent(skillKey)}/attachments`),
  devtools: () => request<DevToolsResponse>('GET', '/api/devtools'),

  // ---- phase 3: security centre ----
  securityOverview: () => request<SecurityOverview>('GET', '/api/security/overview'),
  securitySources: () => request<{ sources: TrustedSource[]; states: Record<string, string> }>('GET', '/api/security/sources'),
  createSecuritySource: (payload: SecuritySourceCreate) => request<TrustedSource>('POST', '/api/security/sources', payload),
  updateSecuritySource: (sourceId: number, payload: SecuritySourceUpdate) =>
    request<TrustedSource>('PATCH', `/api/security/sources/${sourceId}`, payload),
  approveSecuritySource: (sourceId: number) => request<TrustedSource>('POST', `/api/security/sources/${sourceId}/approve`, {}),
  disableSecuritySource: (sourceId: number) => request<TrustedSource>('POST', `/api/security/sources/${sourceId}/disable`, {}),
  revokeSecuritySource: (sourceId: number) => request<TrustedSource>('POST', `/api/security/sources/${sourceId}/revoke`, {}),
  quarantineSecuritySource: (sourceId: number) =>
    request<TrustedSource>('POST', `/api/security/sources/${sourceId}/quarantine`, {}),
  securityEvents: (query: { kind?: string; severity?: string; query?: string; limit?: number; before_id?: number } = {}) =>
    request<SecurityEventsResponse>('GET', withQuery('/api/security/events', query)),
  /** Server-side CSV export; the response body already carries the UTF-8 BOM produced by the backend. */
  exportSecurityEventsCsv: (query: { kind?: string; severity?: string; query?: string; limit?: number } = {}) =>
    request<string>('GET', withQuery('/api/security/events/export', { ...query, format: 'csv' }), undefined, 30000),
  appendSecurityEvent: (payload: Record<string, unknown>) => request<SecurityEvent>('POST', '/api/security/events', payload),
  securityApprovals: (query: { state?: string; action?: string; limit?: number } = {}) =>
    request<SecurityApprovalsResponse>('GET', withQuery('/api/security/approvals', query)),
  createSecurityApproval: (payload: SecurityApprovalCreate) =>
    request<SecurityApproval>('POST', '/api/security/approvals', payload),
  decideSecurityApproval: (approvalId: number, payload: SecurityApprovalDecide) =>
    request<SecurityApproval>('POST', `/api/security/approvals/${approvalId}/decide`, payload),

  // ---- phase 3: extensions / MCP (provided by the parallel backend workflow) ----
  extensionsSummary: () => request<ExtensionSummary>('GET', '/api/extensions/summary'),
  mcpServers: () => request<{ servers: McpServer[]; supported_transports: string[]; note: string }>('GET', '/api/extensions/mcp'),
  createMcpServer: (payload: McpServerCreate) => request<McpServer>('POST', '/api/extensions/mcp', payload),
  updateMcpServer: (serverId: number, payload: Record<string, unknown>) =>
    request<McpServer>('PATCH', `/api/extensions/mcp/${serverId}`, payload),
  deleteMcpServer: (serverId: number) =>
    request<{ deleted: boolean; server_id: number; name: string }>('DELETE', `/api/extensions/mcp/${serverId}`),
  testMcpServer: (payload: { source_id: number | null; command: string[]; args?: string[]; cwd?: string; env?: Record<string, string>; allowed_tools?: string[] }) =>
    request<McpTestResult>('POST', '/api/extensions/mcp/test', payload, 90000),
  checkMcpServer: (serverId: number) =>
    request<{ server: McpServer; status: string; checked: boolean; error: string | null }>(
      'POST',
      `/api/extensions/mcp/${serverId}/check`,
      {},
      90000,
    ),
  mcpServerConfig: (serverId: number) =>
    request<{ name: string; transport: string; server: Record<string, unknown>; codex_toml: string; note: string }>(
      'GET',
      `/api/extensions/mcp/${serverId}/config`,
    ),
  mcpVersions: (serverId: number) => request<McpVersionsResponse>('GET', `/api/extensions/mcp/${serverId}/versions`),
  mcpDiff: (serverId: number, from: number, to: number) =>
    request<VersionDiff>('GET', withQuery(`/api/extensions/mcp/${serverId}/diff`, { from_version: from, to_version: to })),

  // ---- phase 3 extension: skill management / versions / diff / scope ----
  skillVersions: (skillKey: string) =>
    request<SkillVersionsResponse>('GET', `/api/skills/${encodeURIComponent(skillKey)}/versions`),
  skillDiff: (skillKey: string, from: number, to: number) =>
    request<VersionDiff>('GET', withQuery(`/api/skills/${encodeURIComponent(skillKey)}/diff`, { from_version: from, to_version: to })),
  writeSkillFile: (skillKey: string, payload: { path: string; content: string; expected_sha256?: string | null }) =>
    request<{ saved: boolean; path: string; sha256: string; size: number; version: number }>(
      'PUT',
      `/api/skills/${encodeURIComponent(skillKey)}/file`,
      payload,
    ),
  installSkill: (payload: SkillInstallPayload) => request<Skill>('POST', '/api/skills/install', payload, 130000),
  importSkillZip: (data: ArrayBuffer, params: { key?: string; name?: string; note?: string } = {}) =>
    requestRawJson<Skill>(withQuery('/api/skills/import', { key: params.key, name: params.name, note: params.note }), {
      method: 'POST',
      headers: { 'Content-Type': 'application/zip' },
      body: data,
    }, 60000),
  exportSkillZip: (skillKey: string) => downloadBinary(`/api/skills/${encodeURIComponent(skillKey)}/export`),
  updateSkillZip: (skillKey: string, data: ArrayBuffer, note?: string) =>
    requestRawJson<Skill>(withQuery(`/api/skills/${encodeURIComponent(skillKey)}/update`, { note }), {
      method: 'POST',
      headers: { 'Content-Type': 'application/zip' },
      body: data,
    }, 60000),
  rollbackSkill: (skillKey: string, toVersion: number) =>
    request<Skill>('POST', `/api/skills/${encodeURIComponent(skillKey)}/rollback`, { to_version: toVersion }),
  uninstallSkill: (skillKey: string) =>
    request<{ uninstalled: boolean; skill_key: string }>('DELETE', `/api/skills/${encodeURIComponent(skillKey)}`),
  skillScope: (skillKey: string) => request<SkillScope>('GET', `/api/skills/${encodeURIComponent(skillKey)}/scope`),
  setSkillScope: (skillKey: string, payload: { expert_ids: number[]; project_ids: number[] }) =>
    request<SkillScope>('PUT', `/api/skills/${encodeURIComponent(skillKey)}/scope`, payload),
  setExpertSkills: (expertId: string, skills: string[]) =>
    request<{ expert_id: string; skills: string[]; allowed_tools: string[] }>(
      'PUT',
      `/api/experts/${encodeURIComponent(expertId)}/skills`,
      { skills },
    ),

  // ---- phase 3 extension: extension catalog / guarded install ----
  extensionCatalog: () => request<ExtensionCatalogResponse>('GET', '/api/extensions/catalog'),
  installExtension: (payload: { source: string; kind?: string; local_dir?: string; name?: string; mcp?: Record<string, unknown> }) =>
    request<{ installed: boolean; kind: string; record: ExtensionInstallRecord }>('POST', '/api/extensions/install', payload, 60000),
  installedExtensions: () => request<{ installed: ExtensionInstallRecord[]; total: number }>('GET', '/api/extensions/installed'),
  uninstallExtension: (installId: number) =>
    request<{ uninstalled: boolean; id: number }>('DELETE', `/api/extensions/installed/${installId}`),

  // ---- phase 3 extension: connectors ----
  connectors: () => request<ConnectorsResponse>('GET', '/api/connectors'),
  startGitHubOAuth: (client_id = '', client_secret = '') => request<{ url: string }>('POST', '/api/connectors/github/oauth/start', { client_id, client_secret }),
  authorizeConnector: (kind: string, payload: { token?: string; base_url?: string }) =>
    request<Connector>('POST', `/api/connectors/${encodeURIComponent(kind)}/authorize`, payload),
  testConnector: (kind: string) => request<ConnectorTestResult>('POST', `/api/connectors/${encodeURIComponent(kind)}/test`, {}, 30000),
  connectorTools: (kind: string) =>
    request<{ kind: string; status: string; connected: boolean; tools: Array<{ name: string; description: string; permission: string }>; note: string }>(
      'GET',
      `/api/connectors/${encodeURIComponent(kind)}/tools`,
    ),
  revokeConnector: (kind: string) => request<Connector>('DELETE', `/api/connectors/${encodeURIComponent(kind)}/authorization`),
  githubAccount: () => request<GitHubAccount>('GET', '/api/connectors/github/account'),
  githubRepositories: (params: { cursor?: string; q?: string; owner?: string } = {}) =>
    request<GitHubRepositoriesResponse>('GET', withQuery('/api/connectors/github/repositories', params)),
  importGitHubProject: (payload: {
    repositoryId: number
    ref?: string | null
    path: string
    idempotencyKey: string
    name?: string | null
    description?: string
    teamId?: number | null
    codeDir?: string
    artDir?: string
  }) => request<GitHubImportResponse>('POST', '/api/projects/import/github', payload, 180000),

  // ---- phase 3 extension: source versions / rollback / local file inventory ----
  sourceVersions: (sourceId: number) => request<SourceVersionsResponse>('GET', `/api/security/sources/${sourceId}/versions`),
  sourceDiff: (sourceId: number, from: number, to: number) =>
    request<VersionDiff>('GET', withQuery(`/api/security/sources/${sourceId}/diff`, { from_version: from, to_version: to })),
  rollbackSource: (sourceId: number, toVersion: number) =>
    request<TrustedSource>('POST', `/api/security/sources/${sourceId}/rollback`, { to_version: toVersion }),
  sourceFiles: (sourceId: number) => request<SourceFilesResponse>('GET', `/api/security/sources/${sourceId}/files`),

  // ---- phase 3 extension: guarded git writes ----
  gitStage: (projectId: number, paths: string[]) => request<GitStageResult>('POST', `/api/projects/${projectId}/git/stage`, { paths }),
  gitCreateCommit: (projectId: number, payload: { message: string; paths?: string[]; confirm: boolean }) =>
    request<GitCommitResult>('POST', `/api/projects/${projectId}/git/commit`, payload, 130000),
  gitPush: (projectId: number, payload: { remote?: string; branch?: string; confirm: boolean }) =>
    request<GitPushResult>('POST', `/api/projects/${projectId}/git/push`, payload, 190000),
  gitPr: (projectId: number, payload: { title: string; body?: string; base?: string; head?: string; confirm: boolean }) =>
    request<GitPrResult>('POST', `/api/projects/${projectId}/git/pr`, payload, 130000),

  // ---- phase 3 extension: Python pdb debug bridge ----
  debugStart: (projectId: number, payload: { script: string; args?: string[] }) =>
    request<DebugSessionView>('POST', `/api/projects/${projectId}/debug/start`, payload, 30000),
  debugCommand: (projectId: number, payload: { session_id: string; command: string }) =>
    request<DebugCommandResult>('POST', `/api/projects/${projectId}/debug/command`, payload, 30000),
  debugStop: (projectId: number, payload: { session_id?: string }) =>
    request<{ stopped: number }>('POST', `/api/projects/${projectId}/debug/stop`, payload),
  debugSession: (projectId: number) =>
    request<{ active: boolean; session: DebugSessionView | null }>('GET', `/api/projects/${projectId}/debug/session`),
}

/** WebSocket URL for the PTY terminal bridge of one project. */
export function terminalWsUrl(projectId: number): string {
  const base = wsUrl()
  const sep = base.includes('?') ? '&' : '?'
  return `${base.replace(/\/api\/ws$/, '/api/ws/terminal')}${sep}project_id=${encodeURIComponent(String(projectId))}`
}
