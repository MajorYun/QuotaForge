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
