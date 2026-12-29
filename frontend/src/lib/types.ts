export type TaskStatus =
  | 'draft'
  | 'pending'
  | 'running'
  | 'auditing'
  | 'awaiting_approval'
  | 'rework'
  | 'quota_exceeded'
  | 'blocked'
  | 'paused'
  | 'done'
  | 'failed'
  | 'cancelled'

export type AccountStatus = 'active' | 'unknown' | 'auth_expired' | 'quota_exceeded' | 'unavailable' | 'disabled'
export type ProviderKind = 'mock' | 'codex' | 'workbuddy' | 'openai_compatible'

export interface Quota {
  limit: number | null
  used: number
  remaining: number | null
  unit: string
  source: string
  is_estimated: boolean
  updated_at: string | null
  exhausted: boolean
  unknown: boolean
}

export interface ModelInfo {
  id: number
  provider_id: number
  model_key: string
  display_name: string
  context_window: number | null
  reasoning_levels: string[]
  supports_tools: boolean
  capabilities: string[]
  available: boolean
  source: string
  discovered_at: string
}

export interface Provider {
  id: number
  kind: ProviderKind | string
  name: string
  display_name: string
  enabled: boolean
  is_mock: boolean
  config: Record<string, unknown>
  status: string
  status_detail: string
  capabilities: Record<string, string>
  models: ModelInfo[]
  account_count: number
  created_at: string
  updated_at: string
}

export interface ProviderKindSpec {
  kind: ProviderKind | string
  display_name: string
  is_mock: boolean
  description: string
  auth_modes: string[]
  default_config: Record<string, unknown>
  config_fields: Array<{
    key: string
    label: string
    type: 'text' | 'number' | 'select' | string
    options?: string[]
  }>
}

export interface Account {
  id: number
  provider_id: number
  provider_name: string | null
  provider_kind: string | null
  is_mock: boolean
  label: string
  external_id: string
  auth_mode: string
  has_credential: boolean
  credential_backend: string | null
  status: AccountStatus | string
  status_detail: string
  quota_type: string
  quota: Quota
  max_concurrency: number
  config: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface Role {
  id: number
  team_id: number
  template_key: string
  name: string
  title: string
  description: string
  system_prompt: string
  provider_id: number | null
  account_id: number | null
  model_id: number | null
  provider_name: string | null
  provider_kind: string | null
  is_mock: boolean
  account_label: string | null
  account_status: string | null
  model_key: string | null
  model_name: string | null
  reasoning_level: string
  allowed_tools: string[]
  permissions: Record<string, boolean | string | number>
  budget_limit: number | null
  max_concurrency: number
  is_builtin: boolean
  version: number
  bound: boolean
  created_at: string
  updated_at: string
}

export interface Team {
  id: number
  name: string
  description: string
  roles: Role[]
  role_count: number | null
  created_at: string
  updated_at: string
}

export interface RoleTemplate {
  template_key: string
  name: string
  title: string
  description: string
  allowed_tools: string[]
  permissions: Record<string, boolean>
  reasoning_level: string
  max_concurrency: number
  budget_limit: number | null
  system_prompt: string
}

export interface RoleVersion {
  id: number
  version: number
  note: string
  created_at: string
  snapshot: Partial<Role>
}

export interface ProjectCounts {
  tasks_total?: number
  tasks_by_status?: Record<string, number>
  artifacts?: number
}

export interface Project {
  id: number
  name: string
  path: string
  description: string
  base_branch: string
  base_commit: string
  team_id: number | null
  team_name: string | null
  source: string
  code_dir: string
  art_dir: string
  test_command: string | null
  status: string
  counts: ProjectCounts
  created_at: string
  updated_at: string
}

export interface GitWorktree {
  path?: string
  worktree?: string
  branch?: string
  HEAD?: string
  head?: string
  bare?: boolean
  detached?: boolean
  locked?: string
  prunable?: string
}

export interface GitInfo {
  error?: string
  branch?: string
  commit?: string
  branches?: string[]
  dirty?: boolean
  remotes?: string
}

export interface ProjectDetail extends Project {
  git: GitInfo
  worktrees: GitWorktree[]
  branches: string[]
}

export interface Task {
  id: number
  key: string
  project_id: number
  project_name: string | null
  team_id: number | null
  plan_id: number | null
  title: string
  description: string
  goal: string
  acceptance_criteria: string[]
  role_id: number | null
  role_hint: string
  role_name: string | null
  role_template_key: string | null
  role_title: string | null
  depends_on: number[]
  allowed_paths: string[]
  deliverables: string[]
  verify_commands: string[]
  budget_limit: number | null
  max_retries: number
  retry_count: number
  status: TaskStatus
  status_detail: string
  error_code: string | null
  priority: number
  order_index: number
  assigned_account_id: number | null
  assigned_account_label: string | null
  assigned_model_id: number | null
  assigned_model_key: string | null
  base_commit: string | null
  branch: string | null
  worktree_path: string | null
  session_id: string | null
  summary: string
  test_report: TestReport
  audit_report: AuditReport
  feedback: string[]
  diff_stat: DiffStat
  approved_at: string | null
  merged_at: string | null
  merge_commit: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
}

export interface DiffStat {
  files?: number | string
  insertions?: number
  deletions?: number
  changed?: number
  [key: string]: unknown
}

export interface CommandResult {
  command: string
  exit_code?: number | null
  passed?: boolean
  output?: string
  duration_ms?: number
}

export interface TestReport {
  passed?: boolean
  commands?: CommandResult[]
  deliverables?: { expected?: string[]; missing?: string[]; ok?: boolean }
  adapter_selfcheck?: { passed?: boolean; failures?: string[] } | null
  verified_real_commands?: boolean
  checked_at?: string
}

export interface AuditIssue {
  severity: 'critical' | 'major' | 'minor' | string
  file: string
  message: string
}

export interface AuditReport {
  round?: number
  verdict?: string
  summary?: string
  issues?: AuditIssue[]
  raw_text?: string
  audited_at?: string
  model_key?: string
  reviewer_name?: string
}

export interface TaskRun {
  id: number
  task_id: number
  attempt: number
  phase: string
  status: string
  role_id: number | null
  account_id: number | null
  model_id: number | null
  session_id: string | null
  branch: string | null
  started_at: string
  finished_at: string | null
  summary: string
  error: string
  error_code: string | null
  usage: { tokens_in?: number; tokens_out?: number; credits?: number; cost_usd?: number; unit?: string; is_estimated?: boolean }
  tests: TestReport
  audit: AuditReport
  diff?: string
}

export interface TaskEvent {
  id: number
  task_id: number | null
  project_id: number | null
  run_id: number | null
  ts: string
  type: string
  level: string
  message: string
  payload: Record<string, any>
}

export interface TaskDetail extends Task {
  runs: TaskRun[]
  events: TaskEvent[]
  artifacts: Artifact[]
  active: boolean
}

export interface Artifact {
  id: number
  project_id: number
  task_id: number | null
  kind: 'code' | 'doc' | 'art' | string
  path: string
  sha256: string
  size: number
  version: number
  meta: Record<string, unknown>
  created_at: string
  task_title?: string | null
  task_status?: TaskStatus | null
  merged?: boolean
  project_name?: string | null
}

export interface Plan {
  id: number
  project_id: number
  project_name: string | null
  team_id: number | null
  requirement: string
  summary: string
  status: 'draft' | 'confirmed' | 'rejected' | string
  planner: string
  warnings: string[]
  tasks: Task[]
  task_count: number | null
  confirmed_at: string | null
  created_at: string
  updated_at: string
}

export interface UsageTotals {
  records: number
  tokens_in: number
  tokens_out: number
  tokens_total: number
  credits: number
  cost_usd: number | null
}

export interface UsageGroupItem extends UsageTotals {
  key: number | string | null
  label: string
  is_estimated?: boolean
}

export interface UsageSummary {
  totals: UsageTotals
  groups: Array<{ group: string; items: UsageGroupItem[] }>
  accounts: Array<{
    account_id: number
    label: string
    provider: string | null
    is_mock: boolean
    status: string
    quota: Pick<Quota, 'limit' | 'used' | 'remaining' | 'unit' | 'source' | 'is_estimated' | 'updated_at' | 'unknown' | 'exhausted'>
  }>
  records_with_estimates: number
  note: string
}

export interface UsageRecord {
  id: number
  project_id: number | null
  task_id: number | null
  run_id: number | null
  provider_id: number | null
  account_id: number | null
  model_id: number | null
  role_id: number | null
  tokens_in: number
  tokens_out: number
  credits: number
  cost_usd: number | null
  unit: string
  source: string
  is_estimated: boolean
  note: string
  recorded_at: string
  task_title?: string | null
  role_name?: string | null
  account_label?: string | null
  project_name?: string | null
}

export interface DashboardData {
  version: string
  active_runs: number
  counts: {
    projects: number
    teams: number
    tasks_total: number
    tasks_by_status: Record<string, number>
    providers_enabled: number
    providers_total: number
    accounts_total: number
    accounts_by_status: Record<string, number>
    plans_draft: number
  }
  quotas: Array<{
    account_id: number
    label: string
    status: string
    provider: string | null
    is_mock: boolean
    limit: number | null
    used: number
    remaining: number | null
    unit: string
    source: string
    is_estimated: boolean
    unknown: boolean
    updated_at: string | null
  }>
  recent_tasks: Task[]
  recent_artifacts: Artifact[]
  draft_plans: Array<{ id: number; project_id: number; requirement: string; summary: string; created_at: string }>
  attention: Task[]
  usage: {
    totals: UsageTotals
    mock_records: number
    by_provider: UsageGroupItem[]
  }
}

export interface RuntimeSettings {
  max_parallel: number
  require_merge_approval: boolean
  verify_timeout_seconds: number
  log_level: string
  theme: 'dark' | 'light'
  language: string
  [key: string]: unknown
}

export interface StaticSettings {
  host: string
  port: number
  data_dir: string
  workspace_dir: string
  version: string
  secret_backend: string
  default_max_parallel: number
  default_require_merge_approval: boolean
  default_verify_timeout_seconds: number
  command_allowlist: string[]
}

export interface SettingsResponse {
  runtime: RuntimeSettings
  static: StaticSettings
}

export interface HealthInfo {
  status: string
  name: string
  version: string
  providers: number
  mock_providers: number
  bind: string
}

export interface WsMessage {
  type: string
  data: Record<string, any>
}

export interface AccountUsageResponse {
  account: Account
  records: Array<{
    id: number
    task_id: number | null
    project_id: number | null
    credits: number
    cost_usd: number | null
    tokens_in: number
    tokens_out: number
    unit: string
    source: string
    is_estimated: boolean
    note: string
    recorded_at: string
  }>
}

// ---------------------------------------------------------------------------
// Phase 2: unified quota, git history, guarded commands, terminal, files
// ---------------------------------------------------------------------------

export type QuotaSourceState = 'official' | 'estimated' | 'cached' | 'simulated' | 'unknown' | 'unsupported'

export interface QuotaBlock {
  block_key: string
  kind: 'percent_window' | 'credits' | 'tokens' | 'money' | string
  label: string
  unit: string
  limit: number | null
  used: number | null
  remaining: number | null
  remaining_percent: number | null
  window_minutes: number | null
  resets_at: string | null
  expires_at: string | null
  reset_credits_available: number | null
  source: string
  is_estimated: boolean
  is_simulated: boolean
  source_state: QuotaSourceState
  meta: Record<string, unknown>
  updated_at?: string | null
}

export interface QuotaWindow {
  key: string
  block_key?: string
  label: string
  kind?: string
  supported: boolean
  reported: boolean
  remaining_percent: number | null
  used_percent?: number | null
  window_minutes?: number | null
  resets_at: string | null
  reset_credits_available?: number | null
  source_state?: QuotaSourceState
  limit_id?: string | null
  note?: string | null
}

export interface QuotaCenterAccount {
  account_id: number
  label: string
  provider_id: number
  provider_name: string | null
  provider_kind: string | null
  is_mock: boolean
  status: string
  status_detail: string
  quota_type: string
  auth_mode: string
  limit: number | null
  used: number
  remaining: number | null
  unit: string
  source: string
  is_estimated: boolean
  exhausted: boolean
  unknown: boolean
  updated_at: string | null
  last_sync_at: string | null
  last_sync_error?: string | null
  source_state: QuotaSourceState
  source_detail: string
  low: boolean
  expiring: boolean
  expiring_blocks: string[]
  next_reset_at: string | null
  next_expiry_at: string | null
  get_usage_supported: boolean
  blocks: QuotaBlock[]
  windows: QuotaWindow[]
  models: Array<{ id: number; model_key: string; display_name: string }>
  recent_records: number
}

export interface QuotaFeatureStatus {
  windows: 'supported' | 'unsupported' | 'simulated'
  credit_balance: 'supported' | 'unsupported' | 'simulated'
  reset_rights: 'supported' | 'unsupported' | 'simulated'
  credit_packs: 'supported' | 'unsupported' | 'simulated'
  credit_expiry: 'supported' | 'unsupported' | 'simulated'
  free_model_quota: 'supported' | 'unsupported' | 'simulated'
  subscription_tier: 'supported' | 'unsupported' | 'simulated'
}

export interface QuotaPlatformSummary {
  id: number
  kind: string
  name: string
  display_name: string
  is_mock: boolean
  enabled: boolean
  status: string
  status_detail: string
  capabilities: Record<string, string>
  get_usage_supported: boolean
  account_count: number
  windows: QuotaWindow[]
  feature_status: QuotaFeatureStatus
  feature_note: string
  plan_type: string | null
  last_sync_at: string | null
  records_total: number
  total_recent_records: number
}

export interface QuotaTrendPoint {
  date: string
  records: number
  credits: number
  cost_usd: number | null
  tokens_total: number
  simulated: number
  estimated: number
}

export interface QuotaAlert {
  level: 'danger' | 'warn' | 'info' | string
  account_id: number | null
  title: string
  detail: string
}

export interface QuotaCenterData {
  generated_at: string
  accounts: QuotaCenterAccount[]
  platforms: QuotaPlatformSummary[]
  trend: QuotaTrendPoint[]
  alerts: QuotaAlert[]
  totals: UsageTotals
  record_count: number
  record_with_estimates: number
  note: string
}

export interface QuotaDetailRecord {
  id: number
  recorded_at: string
  project_id: number | null
  project_name: string | null
  task_id: number | null
  task_title: string | null
  agent_key: string | null
  agent_name: string | null
  account_id: number | null
  account_label: string | null
  provider_id: number | null
  provider_name: string | null
  provider_kind: string | null
  is_mock: boolean
  model_id: number | null
  model_key: string | null
  model_name: string | null
  tokens_in: number
  tokens_out: number
  credits: number
  cost_usd: number | null
  unit: string
  source: string
  is_estimated: boolean
  note: string
}

export interface QuotaDetailFilters {
  platforms: Array<{ id: number; kind: string; name: string }>
  accounts: Array<{ id: number; label: string; provider_id: number }>
  models: Array<{ id: number; key: string; name: string; provider_id: number }>
  roles: Array<[string, string]>
  projects: Array<{ id: number; name: string }>
}

export interface QuotaDetailData {
  records: QuotaDetailRecord[]
  total_matched: number
  truncated: boolean
  filters: QuotaDetailFilters
}

export interface QuotaSnapshot {
  id: number
  account_id: number
  provider_id: number | null
  block_key: string | null
  captured_at: string
  source: string
  data: Record<string, unknown>
}

export interface QuotaSyncResultItem {
  account_id: number
  label?: string
  ok: boolean
  reason?: string
  message?: string
  blocks?: QuotaBlock[]
}

export interface GitCommit {
  sha: string
  short: string
  is_head: boolean
  branch: string | null
  parents: string[]
  author: string
  email: string
  date: string
  subject: string
  refs: string[]
  is_merge: boolean
}

export interface GitBranchInfo {
  name: string
  commit: string
  upstream: string | null
  track: string | null
  subject: string
  current: boolean
}

export interface GitRemoteInfo {
  name: string
  url: string
}

export interface GitLogData {
  commits: GitCommit[]
  branches: GitBranchInfo[]
  current_branch: string | null
  remotes: GitRemoteInfo[]
  worktrees: Array<Record<string, unknown>>
  error: string | null
}

export interface GitCommitDetail {
  sha: string
  short: string
  author: string
  email: string
  date: string
  subject: string
  body: string
  diff: string
  truncated: boolean
  files: Array<{ path: string; additions: number | null; deletions: number | null }>
}

export interface GitFileEntry {
  path: string
  code: string
}

export interface GitStatusData {
  branch: string | null
  upstream: string | null
  ahead: number
  behind: number
  staged: GitFileEntry[]
  unstaged: GitFileEntry[]
  /** Backend returns {path, code}; plain strings are tolerated for older responses. */
  untracked: Array<GitFileEntry | string>
  conflicts: GitFileEntry[]
  clean: boolean
  summary: string
  conflict_support: string
}

export interface GitDiffData {
  diff: string
  truncated: boolean
  path: string | null
  staged: boolean
}

export interface CommandValidateResult {
  ok: boolean
  code: string | null
  message: string
  argv: string[] | null
}

export interface CommandRunResult {
  passed: boolean
  exit_code: number | null
  output: string
  duration_ms: number
  command: string
  argv?: string[] | null
  timed_out?: boolean
  cwd?: string
  verified_real_commands?: boolean
  reported?: Record<string, unknown> | null
}

export interface TerminalInfo {
  backend: {
    pty: 'winpty' | 'posix-pty' | 'unavailable' | string
    shell: string
    platform: string
  }
  desktop_native: string
  guard: string
}

export interface TerminalWsFrame {
  type: 'ready' | 'data' | 'exit' | 'error' | 'pong'
  data?: string
  code?: number | null
  message?: string
  backend?: string
  shell?: string
  cwd?: string
  project?: string
  shell_path?: string
}
