import type { QuotaDetailFilters } from './types'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './api'

export function useHealth() {
  return useQuery({ queryKey: ['health'], queryFn: api.health, retry: false, refetchInterval: 15000, staleTime: 5000 })
}

export function useDashboard() {
  return useQuery({ queryKey: ['dashboard'], queryFn: api.dashboard, staleTime: 8000 })
}

export function useProjects() {
  return useQuery({ queryKey: ['projects'], queryFn: api.projects, select: (d) => d.projects })
}

export function useProject(id: number | null) {
  return useQuery({
    queryKey: ['project', id],
    queryFn: () => api.project(id as number),
    enabled: id !== null,
  })
}

export function useProjectTasks(id: number | null) {
  return useQuery({
    queryKey: ['project-tasks', id],
    queryFn: () => api.projectTasks(id as number),
    select: (d) => d.tasks,
    enabled: id !== null,
  })
}

export function useProjectPlans(id: number | null) {
  return useQuery({
    queryKey: ['plans', id],
    queryFn: () => api.projectPlans(id as number),
    select: (d) => d.plans,
    enabled: id !== null,
  })
}

export function useTeams() {
  return useQuery({ queryKey: ['teams'], queryFn: api.teams, select: (d) => d.teams })
}

export function useTemplates() {
  return useQuery({ queryKey: ['templates'], queryFn: api.roleTemplates, select: (d) => d.templates, staleTime: 60000 })
}

export function useProviders() {
  return useQuery({ queryKey: ['providers'], queryFn: api.providers, select: (d) => d.providers })
}

export function useAccounts() {
  return useQuery({ queryKey: ['accounts'], queryFn: api.accounts, select: (d) => d.accounts })
}

export function useTasks() {
  return useQuery({ queryKey: ['tasks'], queryFn: () => api.tasks(), select: (d) => d.tasks, staleTime: 5000 })
}

export function useTask(id: number | null) {
  return useQuery({
    queryKey: ['task', id],
    queryFn: () => api.task(id as number),
    enabled: id !== null,
  })
}

export function useArtifacts(filters: { project_id?: number; task_id?: number; kind?: string } = {}) {
  return useQuery({
    queryKey: ['artifacts', filters.project_id ?? null, filters.task_id ?? null, filters.kind ?? null],
    queryFn: () => api.artifacts(filters),
    select: (d) => d.artifacts,
    staleTime: 5000,
  })
}

export function useAllArtifacts() {
  return useQuery({
    queryKey: ['artifacts', null, null, null],
    queryFn: () => api.artifacts({}),
    select: (d) => d.artifacts,
    staleTime: 5000,
  })
}

export function useUsageSummary() {
  return useQuery({ queryKey: ['usage-summary'], queryFn: api.usageSummary, staleTime: 8000 })
}

export function useUsageRecords(limit = 500) {
  return useQuery({
    queryKey: ['usage-records', limit],
    queryFn: () => api.usageRecords(limit),
    select: (d) => d.records,
    staleTime: 8000,
  })
}

export function useSettings() {
  return useQuery({ queryKey: ['settings'], queryFn: api.settings, staleTime: 30000 })
}

export function useUpdateSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: Record<string, unknown>) => api.updateSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(['settings'], data)
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })
}

// ---------------------------------------------------------------------------
// Phase 2 queries: quota center, git history, terminals, guarded commands
// ---------------------------------------------------------------------------
export function useQuotaCenter() {
  return useQuery({ queryKey: ['quota-center'], queryFn: api.quotaCenter, staleTime: 8000, refetchOnWindowFocus: true })
}

export function useQuotaDetail(params: Record<string, string | number | boolean | undefined | null>) {
  return useQuery({
    queryKey: ['quota-detail', params],
    queryFn: () => api.quotaDetail(params),
    staleTime: 5000,
  })
}

export function useQuotaSnapshots(accountId: number | null) {
  return useQuery({
    queryKey: ['quota-snapshots', accountId],
    queryFn: () => api.quotaSnapshots(accountId ? { account_id: accountId, limit: 200 } : { limit: 200 }),
    enabled: true,
    staleTime: 5000,
  })
}

export function useSyncQuotas() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (accountId?: number) => api.syncQuotas(accountId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
      void queryClient.invalidateQueries({ queryKey: ['quota-detail'] })
      void queryClient.invalidateQueries({ queryKey: ['accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })
}

export function useGitLog(projectId: number | null, limit = 40) {
  return useQuery({
    queryKey: ['git-log', projectId, limit],
    queryFn: () => api.gitLog(projectId as number, limit),
    enabled: projectId !== null,
    staleTime: 4000,
  })
}

export function useGitCommit(projectId: number | null, rev: string | null) {
  return useQuery({
    queryKey: ['git-commit', projectId, rev],
    queryFn: () => api.gitCommit(projectId as number, rev as string),
    enabled: projectId !== null && !!rev,
    staleTime: 30000,
  })
}

export function useGitStatus(projectId: number | null) {
  return useQuery({
    queryKey: ['git-status', projectId],
    queryFn: () => api.gitStatus(projectId as number),
    enabled: projectId !== null,
    staleTime: 3000,
  })
}

export function useGitDiff(projectId: number | null, params: { path?: string; staged?: boolean } | null) {
  return useQuery({
    queryKey: ['git-diff', projectId, params?.path ?? null, !!params?.staged],
    queryFn: () => api.gitDiff(projectId as number, params ?? {}),
    enabled: projectId !== null && params !== null,
    staleTime: 3000,
  })
}

export function useTerminalInfo() {
  return useQuery({ queryKey: ['terminal-info'], queryFn: api.terminalInfo, staleTime: 60000 })
}

export function useRunCommand(projectId: number | null) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { command: string; cwd?: string | null; timeout?: number }) =>
      api.runCommand(projectId as number, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['git-status', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['git-log', projectId] })
    },
  })
}

export type { QuotaDetailFilters }

export function useProjectArtifacts(projectId: number | null) {
  return useQuery({
    queryKey: ['project-artifacts', projectId],
    queryFn: () => api.projectArtifacts(projectId as number),
    select: (d) => d.artifacts,
    enabled: projectId !== null,
    staleTime: 5000,
  })
}

/** Lightweight task list query for the workbench left column / board tab. */
export function useProjectTaskList(projectId: number | null) {
  return useQuery({
    queryKey: ['project-tasks', projectId],
    queryFn: () => api.projectTasks(projectId as number),
    select: (d) => d.tasks,
    enabled: projectId !== null,
    staleTime: 3000,
  })
}
