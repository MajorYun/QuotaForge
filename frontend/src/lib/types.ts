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
  permissions: Record<string, boolean | string | number | string[]>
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
  verification_kind?: string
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
  close_behavior?: 'exit' | 'tray'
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

// ---------------------------------------------------------------------------
// Phase 3: capability centre (experts, skills, plugins, devtools) + security
// ---------------------------------------------------------------------------

export type ExpertCategoryKey =
  | 'product'
  | 'architecture'
  | 'frontend'
  | 'backend'
  | 'uiux'
  | 'art'
  | 'qa'
  | 'security'
  | 'ops'
  | 'database'
  | 'writing'
  | 'research'

export interface ExpertCategory {
  key: string
  label: string
  description: string
  templates: string[]
  has_template: boolean
  note: string
}

export interface ExpertToolKey {
  key: string
  label: string
  description: string
}

export interface ExpertCategoriesResponse {
  categories: ExpertCategory[]
  tools: ExpertToolKey[]
}

export interface Expert {
  id: string
  kind: 'template' | 'team_role' | 'custom'
  role_id: number | null
  team_id: number | null
  team_name: string | null
  template_key: string
  name: string
  title: string
  description: string
  categories: string[]
  category_labels: string[]
  allowed_tools: string[]
  permissions: Record<string, unknown>
  reasoning_level: string
  budget_limit: number | null
  max_concurrency: number
  source: 'builtin_template' | 'role'
  builtin: boolean
  favorite: boolean
  system_prompt: string
  version: number
  mcp_servers?: string[]
}

export interface ExpertsResponse {
  experts: Expert[]
  templates: number
  custom: number
  team_roles: number
  categories: string[]
  note: string
}

export interface ExpertCreatePayload {
  name: string
  title?: string
  description?: string
  category: string
  template_key?: string
  system_prompt?: string
  team_id?: number | null
  allowed_tools?: string[]
  permissions?: Record<string, unknown>
  reasoning_level?: string
  budget_limit?: number | null
  max_concurrency?: number
}

export interface ExpertVersion {
  version: number
  note: string
  created_at: string | null
  snapshot: Record<string, unknown>
}

export interface ExpertVersionsResponse {
  versions: ExpertVersion[]
  note?: string
}

export interface SkillCategory {
  key: string
  label: string
  description: string
}

export interface SkillCapability {
  state: 'available' | 'unavailable' | string
  note: string
}

export interface Skill {
  key: string
  name: string
  category: string
  summary: string
  scenarios: string[]
  example: string
  source: string
  source_ref: string
  version: string
  license: string
  dependencies: string[]
  platforms: string[]
  status: 'installed' | 'external' | string
  enabled: boolean
  note: string
  /** True for installed/imported managed skills (``<data_dir>/skills/<key>``); bundled skills stay read-only. */
  managed?: boolean
  writable?: boolean
  current_version?: number | null
}

export interface SkillVersion {
  version: number
  note: string
  created_at: string | null
  files_count?: number
  total_bytes?: number
}

export interface SkillVersionsResponse {
  skill_key: string
  managed: boolean
  current_version: number | null
  versions: SkillVersion[]
  note?: string
}

export interface DiffLine {
  type: 'add' | 'del' | 'same'
  text: string
}

export interface DiffEntry {
  path: string
  field?: string
  status: string
  binary?: boolean
  added: number
  removed: number
  lines: DiffLine[]
}

export interface VersionDiff {
  from_version: number
  to_version: number
  summary: { files_changed?: number; fields_changed?: number; lines_added: number; lines_removed: number }
  code_diff: DiffEntry[]
  dependency_diff: { added: string[]; removed: string[] }
  permission_diff: { added: string[]; removed: string[]; source_before?: number | null; source_after?: number | null }
  note?: string
}

export interface SkillsResponse {
  skills: Skill[]
  categories: SkillCategory[]
  capabilities: Record<string, SkillCapability>
  total: number
  note: string
}

/** GET /api/skills/{key}/file — read-only text file from the real local skill directory. */
export interface SkillFileResponse {
  path: string
  content: string
  encoding: string
  size: number
  sha256: string
}

export interface SkillAttachment {
  path: string
  kind: 'skill_md' | 'script' | 'doc' | 'config' | 'asset' | string
  size: number
  sha256: string
}

/** GET /api/skills/{key}/attachments — metadata only, never file contents. */
export interface SkillAttachmentsResponse {
  skill_key: string
  files: SkillAttachment[]
  total: number
  note: string
}

export interface DevToolRow {
  key: string
  label: string
  state: 'available' | 'readonly' | 'guarded' | 'unavailable' | string
  endpoint?: string
  note?: string
}

export interface DevToolsResponse {
  tools: DevToolRow[]
  mcp: { connected: number; note: string }
  recent_tool_events: Array<{ id: number; task_id: number | null; type: string; message: string }>
}

export type SourceReviewState =
  | 'trusted_builtin'
  | 'reviewed'
  | 'pending'
  | 'disabled'
  | 'risk'
  | 'unknown'

export interface TrustedSource {
  id: number
  name: string
  kind: string
  url: string
  publisher: string
  version: string
  commit: string
  checksum: string
  signature: string
  signature_state: string
  review_state: SourceReviewState | string
  reviewed_at: string | null
  note: string
  dependencies: string[]
  permissions: string[]
  locked: boolean
  pinned_version: string
  scan_state: string
  scan_detail: string
  updated_at: string | null
}

export interface SecurityEvent {
  id: number
  at: string | null
  kind: string
  severity: string
  actor: string
  subject: string
  action: string
  detail: string
  scope: string
  outcome: string
  extra: string
}

export type ApprovalState = 'pending' | 'approved' | 'rejected' | 'expired' | string

/** Operation approval grant; backend enforces exact (action, target, scope) matches. */
export interface SecurityApproval {
  id: number
  action: string
  target: string
  scope: string
  risk: string
  requested_permission: string
  reason: string
  state: ApprovalState
  decided_by: string
  decided_at: string | null
  note: string
  expires_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface SecurityApprovalsResponse {
  approvals: SecurityApproval[]
  total: number
  actions: string[]
  states: string[]
}

export interface SecurityApprovalCreate {
  action: string
  target: string
  scope?: string
  risk?: string
  requested_permission?: string
  reason?: string
  expires_at?: string | null
}

export interface SecurityApprovalDecide {
  approved: boolean
  note?: string
  decided_by?: string
}

export interface SecurityOverview {
  state_counts: Record<string, number>
  source_count: number
  pending_count: number
  risk_count: number
  unknown_count: number
  sources: TrustedSource[]
  pending_sources: TrustedSource[]
  risk_sources: TrustedSource[]
  mcp_unverified: Array<{ id: number; name: string; label: string; status: string; status_detail: string }>
  mcp_disabled: Array<{ id: number; name: string; label: string; status: string }>
  approval_counts?: Record<string, number>
  pending_approvals?: SecurityApproval[]
  recent_events: SecurityEvent[]
  review_states: Record<string, string>
  honesty: { signature: string; scan: string; trust_basis: string }
}

export interface SecuritySourceCreate {
  name: string
  kind?: string
  url?: string
  publisher?: string
  version?: string
  commit?: string
  checksum?: string
  signature?: string
  review_state?: string
  note?: string
  dependencies?: string[]
  permissions?: string[]
  locked?: boolean
  pinned_version?: string
}

export interface SecuritySourceUpdate {
  review_state?: string
  note?: string
  locked?: boolean
  pinned_version?: string
  scan_state?: string
  scan_detail?: string
  permissions?: string[]
}

export interface SecurityEventsResponse {
  events: SecurityEvent[]
  total: number
}

export interface ExtensionSummary {
  mcp: { state: string; supported_transports: string[]; server_count: number; connected_count: number; note: string }
  skills: { state: string; note: string; read_only?: boolean; capabilities?: Record<string, SkillCapability> }
  connectors: { state: string; note: string }
}

export interface McpTool {
  name: string
  description: string
  input_schema?: unknown
}

export interface McpServer {
  id: number
  name: string
  label: string
  description: string
  transport: string
  command: string[]
  args: string[]
  cwd: string
  env_keys: string[]
  has_env: boolean
  enabled: boolean
  status: 'unknown' | 'connected' | 'error' | 'unsupported' | string
  status_detail: string
  protocol_version: string
  server_info: Record<string, unknown>
  tools: McpTool[]
  allowed_tools: string[]
  source_id: number | null
  /** Live fields attached by the backend's list/detail endpoints (empty when unbound). */
  source_name?: string
  source_state?: string
  last_checked_at: string | null
  last_error: string
  created_at: string
  updated_at: string
}

export interface McpServerCreate {
  name?: string
  label: string
  description?: string
  transport?: string
  command: string[]
  args?: string[]
  cwd?: string
  env?: Record<string, string>
  allowed_tools?: string[]
  enabled?: boolean
  source_id?: number | null
}

export interface McpTestResult {
  status: string
  protocol_version: string
  server_info: Record<string, unknown>
  tools: McpTool[]
  error: string
  detail: string
  note: string
}


// ---------------------------------------------------------------------------
// Phase 3 extension (2026-12-30): skill management, connectors, catalog, git/debug
// ---------------------------------------------------------------------------
export interface SkillInstallPayload {
  source_dir?: string
  url?: string
  ref?: string
  key?: string
  name?: string
  category?: string
  license?: string
  dependencies?: string[]
  permissions?: string[]
  note?: string
}

export interface SkillScope {
  skill_key: string
  expert_ids: number[]
  project_ids: number[]
  effective_expert_ids: number[]
  updated_at: string | null
}

export interface McpVersion {
  version: number
  note: string
  created_at: string | null
  snapshot: Record<string, unknown>
}

export interface McpVersionsResponse {
  server_id: number
  current_version: number
  versions: McpVersion[]
}

export interface SourceVersion {
  version: number
  note: string
  created_at: string | null
  snapshot: Record<string, unknown>
}

export interface SourceVersionsResponse {
  source_id: number
  current_version: number
  versions: SourceVersion[]
}

export interface SourceFilesResponse {
  source_id: number
  name: string
  root: string
  files: SkillAttachment[]
  total: number
  note: string
}

export interface ConnectorTool {
  name: string
  description: string
  permission: string
}

export interface Connector {
  kind: string
  label: string
  category: string
  description: string
  auth_mode: string
  status: string
  authorized: boolean
  oauth_available?: boolean
  oauth_scope?: string
  needs_base_url: boolean
  base_url: string
  has_secret: boolean
  token_label: string
  last_checked_at: string | null
  last_error: string
  tools: ConnectorTool[]
  note: string
}

export interface ConnectorsResponse {
  connectors: Connector[]
  total: number
  connected: number
  note: string
}

export interface ConnectorTestResult {
  kind: string
  ok: boolean
  status: string
  message: string
  checked_at: string | null
}

export interface GitHubOrganization {
  login: string
  id: number | null
}

export interface GitHubAccount {
  connected: boolean
  login: string
  id: number | null
  name: string
  avatarUrl: string
  scopes: string[]
  scopeSource: string
  organizations: GitHubOrganization[]
  organizationsPartial: boolean
  organizationsError: { code: string; message: string } | null
  observedAt: string
  verification?: { verifiedOn: string; docs: string[]; notes: string }
  note: string
}

export interface GitHubRepositoryItem {
  repositoryId: number
  fullName: string
  visibility: string
  defaultBranch: string
  canRead: boolean
  archived: boolean
  owner: string
}

export interface GitHubRepositoryError {
  code: string
  message: string
  retryAfter?: number
}

export interface GitHubRepositoriesResponse {
  items: GitHubRepositoryItem[]
  nextCursor: string | null
  partial: boolean
  error: GitHubRepositoryError | null
  observedAt: string
  query: { q: string; owner: string }
  searchScope: string
  note: string
  verification?: { verifiedOn: string }
}

export interface GitHubImportResponse {
  project: Project
  import: {
    repositoryId: number
    fullName: string
    ref: string
    requestedRef: string | null
    headSha: string
    path: string
    projectId: number
    webUrl: string
    importedAt: string
  }
  idempotent: boolean
}

export type UpdateChannel = 'stable' | 'preview'

export interface UpdateOffer {
  version: string
  notes: string
  sha256: string
  url?: string
  signature?: string
  channel?: string
  arch?: string
}

export interface UpdateInstallCapability {
  supported: boolean
  publicKeyConfigured: boolean
  installed: boolean
  arch: string
  reason: string
  releasePage: string
  installAllowed?: boolean
}

export type UpdateNetworkMode = 'direct' | 'system'

export interface UpdateCheckResult {
  network?: {
    mode: UpdateNetworkMode
    deadlineSeconds: number
    attempts: Array<{ stage: string; attempt: number; route: string; result: string; status?: number; phase?: string; elapsedMs: number }>
  }
  state: string
  channel: UpdateChannel
  arch: string
  currentVersion: string
  offer: UpdateOffer | null
  error: { code: string; message: string; retryAfter?: number; retryAt?: string } | null
  cache: {
    etag?: string | null
    checkedAt?: string | null
    notModified?: boolean
    stale?: boolean
    cachedVersion?: string
  }
  source: { repository: string; manifestUrl: string }
  observedAt: string
  install: UpdateInstallCapability
  notice?: string
}

export interface UpdateStatus {
  state: string
  channels: UpdateChannel[]
  repository: string
  releasePage: string
  version: string
  install: UpdateInstallCapability
  cache: Record<string, unknown>
}

export interface UpdateConfirmResult {
  confirmation: { confirmationId: string; digest: string; offer: UpdateOffer; confirmedAt: string }
  state: string
}

export interface LifecycleState {
  phase: 'visible' | 'tray' | 'draining' | 'exited'
  trayVisible: boolean
  trayAvailable: boolean
  trayStatus: 'idle' | 'running' | 'paused' | 'error'
  trayLabel: string
  closeBehavior: 'exit' | 'tray'
  engineState: 'idle' | 'running' | 'frozen'
  activeTaskIds: number[]
  activeTasks: Array<{ id: number; title: string; status: string }>
  pendingReservations: number
  quitMode: string | null
  quitConfirmed: boolean
  updateReserved: boolean
}

export interface ExtensionCatalogItem {
  source_id: number
  name: string
  kind: string
  url: string
  publisher: string
  version: string
  commit: string
  checksum: string
  review_state: string
  installable: boolean
  dependencies: string[]
  permissions: string[]
  signature_state: string
  installs: number
  note: string
}

export interface ExtensionCatalogResponse {
  items: ExtensionCatalogItem[]
  total: number
  installable_count: number
  supported_kinds: string[]
  kinds: Array<{ key: string; label: string; hint: string }>
  note: string
}

export interface ExtensionInstallRecord {
  id: number
  name: string
  kind: string
  source_id: number | null
  source_name: string
  version: string
  status: string
  local_dir: string
  files: Array<{ path: string; size: number }>
  installed_at: string | null
  note: string
}

export interface GitStageResult {
  staged: boolean
  paths: string[]
}

export interface GitCommitResult {
  committed: boolean
  sha: string
  message: string
  output: string
}

export interface GitPushResult {
  pushed: boolean
  remote: string
  branch: string
  output: string
}

export interface GitPrResult {
  created: boolean
  title: string
  output: string
}

export interface DebugSessionView {
  session_id: string
  project_id: number
  script: string
  args: string[]
  state: 'paused' | 'running' | 'exited' | string
  exit_code: number | null
  started_at: number
  output: string
}

export interface DebugCommandResult {
  session_id: string
  command: string
  output: string
  state: string
  exit_code: number | null
  prompt: string
}

export type BudgetUnit = 'tokens' | 'credits' | 'usd'
export interface BudgetOverview {
  policies: { id: number; scope: string; scopeId: string; unit: BudgetUnit; currency: string | null; window: string; cap: number | null; revision: number; frozen: boolean }[]
  pending: { callId: string; unit: BudgetUnit; state: string; reserved: number; reported: number; scopes: string[] }[]
  bounds: Record<string, Partial<Record<BudgetUnit, number>>>
  externalHardCap: false
}
